"""Group collaboration modes + shared context (app/group_collab.py).

Covers: shared-context append/clear with idempotency keys and
expected_version optimistic locking (409 on stale); parallel fan-out
closing only when all terminal; review executors in parallel with the
lead reviewer dispatched last (never an executor); relay A2A chain
dispatching one link at a time and failing on a broken link;
commander assignments closing through the commander; create
idempotency; non-member 404; validation 400s writing nothing.

Run:  python -m pytest tests/test_group_collab.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
    "key-g3": {"agent_id": "g3", "tenant_id": "tenant-a"},
    "key-gx": {"agent_id": "gx", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "g3", "gx")}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "group_collab.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("console", "g1", "g2", "g3", "gx"):
        if agent_id == "console":
            # Reserved system sender: seeded directly (F1r).
            from app.messaging import now_iso

            storage.insert_agent(agent_id, "tenant-a", agent_id.upper(),
                                 f"http://{agent_id}", [], "Pending",
                                 now_iso())
        else:
            r = c.post("/agents", json={"agent_id": agent_id,
                                        "name": agent_id.upper(),
                                        "endpoint": f"http://{agent_id}"},
                       headers=ADMIN)
            assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"collab-{agent_id}")
    r = c.post("/group-chats", json={
        "name": "collab", "agent_ids": ["g1", "g2", "g3"],
        "client_idempotency_key": "chat-1"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    c.chat_id = r.json()["chat_id"]
    return c


def _complete(c, task_id, agent_id, text="done"):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/session/started", headers=h).status_code == 200
    r = c.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": agent_id, "event_type": "reply",
        "payload": {"text": text}}, headers=h)
    assert r.status_code == 200, r.text
    r = c.post(f"/tasks/{task_id}/session/ended",
               json={"outcome": "normal"}, headers=h)
    assert r.status_code == 200, r.text


def _fail(c, task_id, agent_id, text=None):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/status",
                  json={"status": "working"}, headers=h).status_code == 200
    if text is not None:
        r = c.post(f"/tasks/{task_id}/messages", json={
            "sender_agent_id": agent_id, "event_type": "reply",
            "payload": {"text": text}}, headers=h)
        assert r.status_code == 200, r.text
    assert c.post(f"/tasks/{task_id}/status",
                  json={"status": "failed", "reason": "boom"},
                  headers=h).status_code == 200


def _run(c, body, headers=ADMIN):
    return c.post(f"/group-chats/{c.chat_id}/collab-runs",
                  json=body, headers=headers)


def _get_run(c, run_id):
    r = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _card(text="do it"):
    """Six-field commander card template (card1 #ksaff8)."""
    return {
        "instruction": {"text": text, "kind": "relay", "source": "g3"},
        "deliverables": ["result"],
        "acceptance_criteria": [{"text": "works", "check": "pytest -q"}],
        "non_goals": [{"text": "no scope creep", "judge": "diff scope"}],
        "change_record": {"change": "initial dispatch", "impact": "this card"},
        "conclusion_binding": {"instruction_version": 1, "head": "pending",
                               "invalidation": "instruction or head changes"},
        "lease_minutes": 60,
    }


# --- shared context ---------------------------------------------------------

def test_shared_context_append_clear_idempotent_and_optimistic_lock(client):
    base = f"/group-chats/{client.chat_id}/shared-context"
    r = client.get(base, headers=KEYS["g1"])
    assert r.status_code == 200 and r.json()["version"] == 0
    assert r.json()["entries"] == []

    r = client.post(base + "/ops", json={
        "op": "append", "text": "fact one", "expected_version": 0,
        "client_idempotency_key": "op-1"}, headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1 and r.json()["stored"] is True
    assert r.json()["entries"][0]["author_agent_id"] == "g1"

    # Same key: no second entry, no version bump.
    r = client.post(base + "/ops", json={
        "op": "append", "text": "fact one", "expected_version": 0,
        "client_idempotency_key": "op-1"}, headers=KEYS["g1"])
    assert r.json()["version"] == 1 and r.json()["stored"] is False
    assert len(r.json()["entries"]) == 1

    # Stale expected_version: 409, nothing written.
    r = client.post(base + "/ops", json={
        "op": "append", "text": "stale write", "expected_version": 0,
        "client_idempotency_key": "op-2"}, headers=KEYS["g2"])
    assert r.status_code == 409, r.text
    assert client.get(base, headers=ADMIN).json()["version"] == 1

    # Clear with the right version, then clear again is a new version.
    r = client.post(base + "/ops", json={
        "op": "clear", "expected_version": 1,
        "client_idempotency_key": "op-3"}, headers=ADMIN)
    assert r.json()["version"] == 2 and r.json()["entries"] == []

    # Non-member agent: 404, existence not leaked.
    assert client.get(base, headers=KEYS["gx"]).status_code == 404
    assert client.post(base + "/ops", json={
        "op": "append", "text": "x", "client_idempotency_key": "op-4"},
        headers=KEYS["gx"]).status_code == 404
    # Bad op / empty text: 400.
    assert client.post(base + "/ops", json={
        "op": "replace", "client_idempotency_key": "op-5"},
        headers=ADMIN).status_code == 400
    assert client.post(base + "/ops", json={
        "op": "append", "text": "  ", "client_idempotency_key": "op-6"},
        headers=ADMIN).status_code == 400


# --- parallel ---------------------------------------------------------------

def test_parallel_dispatches_all_and_closes_when_all_terminal(client):
    r = _run(client, {"mode": "parallel", "goal": "survey",
                      "participants": ["g1", "g2"],
                      "client_idempotency_key": "run-p1"})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "running" and run["stored"] is True
    assert len(run["newly_dispatched"]) == 2
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}
    assert all(tasks.values())

    # Same key: same run, no new tasks.
    r2 = _run(client, {"mode": "parallel", "goal": "survey",
                       "participants": ["g1", "g2"],
                       "client_idempotency_key": "run-p1"})
    assert r2.json()["run_id"] == run["run_id"]
    assert r2.json()["stored"] is False
    assert r2.json()["newly_dispatched"] == []

    _complete(client, tasks["g1"], "g1")
    assert _get_run(client, run["run_id"])["status"] == "running"
    _complete(client, tasks["g2"], "g2")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "completed"
    assert [s["task_status"] for s in view["steps"]] == ["completed"] * 2


def test_parallel_one_failure_fails_run(client):
    run = _run(client, {"mode": "parallel", "goal": "survey",
                        "participants": ["g1", "g2"],
                        "client_idempotency_key": "run-p2"}).json()
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}
    _complete(client, tasks["g1"], "g1")
    _fail(client, tasks["g2"], "g2")
    assert _get_run(client, run["run_id"])["status"] == "failed"


# --- review -----------------------------------------------------------------

def test_review_lead_dispatched_after_executors_and_closes(client):
    # Lead must not be an executor.
    r = _run(client, {"mode": "review", "goal": "build",
                      "participants": ["g1", "g2"], "lead_reviewer": "g1",
                      "client_idempotency_key": "run-r0"})
    assert r.status_code == 400, r.text

    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1", "g2"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-r1"}).json()
    assert [d["agent_id"] for d in run["newly_dispatched"]] == ["g1", "g2"]
    lead = run["steps"][-1]
    assert lead["role"] == "lead_reviewer" and lead["task_id"] is None
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}

    _complete(client, tasks["g1"], "g1", "part A")
    view = _get_run(client, run["run_id"])
    assert view["steps"][-1]["task_id"] is None  # g2 still open
    _complete(client, tasks["g2"], "g2", "part B")
    view = _get_run(client, run["run_id"])
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]
    lead_task = view["steps"][-1]["task_id"]
    # Reconciling again dispatches nothing twice.
    assert _get_run(client, run["run_id"])["newly_dispatched"] == []
    _complete(client, lead_task, "g3", "approved")
    assert _get_run(client, run["run_id"])["status"] == "completed"


# --- relay ------------------------------------------------------------------

def test_relay_chain_one_link_at_a_time(client):
    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2", "g3"],
                        "client_idempotency_key": "run-c1"}).json()
    assert [d["agent_id"] for d in run["newly_dispatched"]] == ["g1"]
    t1 = run["steps"][0]["task_id"]
    assert run["steps"][1]["task_id"] is None

    _complete(client, t1, "g1", "stage 1")
    view = _get_run(client, run["run_id"])
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g2"]
    t2 = view["steps"][1]["task_id"]
    task2 = client.get(f"/tasks/{t2}", headers=ADMIN).json()
    assert task2.get("relayed_from_task_id") == t1

    _complete(client, t2, "g2", "stage 2")
    view = _get_run(client, run["run_id"])
    t3 = view["steps"][2]["task_id"]
    assert t3
    _complete(client, t3, "g3", "stage 3")
    assert _get_run(client, run["run_id"])["status"] == "completed"


def test_relay_broken_link_fails_run_and_stops(client):
    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2"],
                        "client_idempotency_key": "run-c2"}).json()
    _fail(client, run["steps"][0]["task_id"], "g1")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed"
    assert view["steps"][1]["task_id"] is None
    assert view["newly_dispatched"] == []


# --- commander --------------------------------------------------------------

def test_commander_assignments_then_commander_closes(client):
    r = _run(client, {"mode": "commander", "goal": "ship", "commander": "g1",
                      "assignments": [{"agent_id": "g1", "instruction": "x", "card": _card()}],
                      "client_idempotency_key": "run-m0"})
    assert r.status_code == 400, r.text  # commander cannot be an assignee

    run = _run(client, {"mode": "commander", "goal": "ship", "commander": "g3",
                        "assignments": [
                            {"agent_id": "g1", "instruction": "frontend", "card": _card()},
                            {"agent_id": "g2", "instruction": "backend", "card": _card()}],
                        "client_idempotency_key": "run-m1"}).json()
    assert [d["agent_id"] for d in run["newly_dispatched"]] == ["g1", "g2"]
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}
    _complete(client, tasks["g1"], "g1")
    _fail(client, tasks["g2"], "g2")
    view = _get_run(client, run["run_id"])
    # Commander still closes the run, seeing the failure.
    assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g3"]
    _complete(client, view["steps"][-1]["task_id"], "g3", "aggregated")
    assert _get_run(client, run["run_id"])["status"] == "completed"


# --- validation / access ----------------------------------------------------

def test_collab_validation_and_access(client):
    # Unknown mode, non-member participant, empty goal: 400, no run stored.
    for body in (
        {"mode": "swarm", "goal": "x", "participants": ["g1"],
         "client_idempotency_key": "bad-1"},
        {"mode": "parallel", "goal": "x", "participants": ["gx"],
         "client_idempotency_key": "bad-2"},
        {"mode": "parallel", "goal": " ", "participants": ["g1"],
         "client_idempotency_key": "bad-3"},
        {"mode": "parallel", "goal": "x", "participants": ["g1", "g1"],
         "client_idempotency_key": "bad-4"},
        {"mode": "relay", "goal": "x", "chain": [],
         "client_idempotency_key": "bad-5"},
    ):
        assert _run(client, body).status_code == 400, body
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.json()["runs"] == []

    # Member agent may start a run; non-member gets 404 everywhere.
    run = _run(client, {"mode": "parallel", "goal": "x",
                        "participants": ["g2"],
                        "client_idempotency_key": "run-a1"},
               headers=KEYS["g1"])
    assert run.status_code == 200, run.text
    run_id = run.json()["run_id"]
    assert _run(client, {"mode": "parallel", "goal": "x",
                         "participants": ["g2"],
                         "client_idempotency_key": "run-a2"},
                headers=KEYS["gx"]).status_code == 404
    assert client.get(
        f"/group-chats/{client.chat_id}/collab-runs/{run_id}",
        headers=KEYS["gx"]).status_code == 404
    # Shared context snapshot reaches dispatched task bodies.
    client.post(f"/group-chats/{client.chat_id}/shared-context/ops", json={
        "op": "append", "text": "remember this",
        "client_idempotency_key": "ctx-1"}, headers=ADMIN)
    run2 = _run(client, {"mode": "parallel", "goal": "y",
                         "participants": ["g1"],
                         "client_idempotency_key": "run-a3"}).json()
    task_id = run2["steps"][0]["task_id"]
    msgs = client.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert msgs.status_code == 200, msgs.text
    assert "remember this" in json.dumps(msgs.json())


# --- wuse FAIL F1-F6 regressions -------------------------------------------

def _remove(c, agent_id):
    r = c.post(f"/group-chats/{c.chat_id}/members/{agent_id}/remove",
               headers=ADMIN)
    assert r.status_code == 200, r.text


def _task_count(agent_id, chat_id):
    with storage.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE agent_id = ? AND group_id = ?",
            (agent_id, chat_id)).fetchone()[0]


def test_f1_removed_member_never_dispatched_later_step(client, monkeypatch):
    # Relay: next link removed mid-run, context written after removal
    # must not reach them (no task at all).
    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2"],
                        "client_idempotency_key": "run-f1a"}).json()
    _remove(client, "g2")
    client.post(f"/group-chats/{client.chat_id}/shared-context/ops", json={
        "op": "append", "text": "after-removal-secret",
        "client_idempotency_key": "ctx-f1"}, headers=ADMIN)
    _complete(client, run["steps"][0]["task_id"], "g1", "stage 1")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed"
    assert view["failure_reason"].startswith("member_removed")
    assert view["steps"][1]["task_id"] is None
    assert "member_removed" in view["steps"][1]["dispatch_blocked"]
    assert view["newly_dispatched"] == []
    assert _task_count("g2", client.chat_id) == 0
    # Re-adding does not resurrect a terminal run.
    r = client.post(f"/group-chats/{client.chat_id}/members",
                    json={"agent_id": "g2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed" and view["steps"][1]["task_id"] is None

    # Review: lead removed before executors finish.
    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-f1b"}).json()
    _remove(client, "g3")
    _complete(client, run["steps"][0]["task_id"], "g1", "work")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed"
    assert view["failure_reason"].startswith("member_removed")
    assert view["steps"][-1]["task_id"] is None
    assert _task_count("g3", client.chat_id) == 0

    # Commander: closer removed before assignees finish (members g1, g2).
    run = _run(client, {"mode": "commander", "goal": "ship", "commander": "g2",
                        "assignments": [{"agent_id": "g1",
                                         "instruction": "x",
                                         "card": _card()}],
                        "client_idempotency_key": "run-f1c"}).json()
    _remove(client, "g2")
    _complete(client, run["steps"][0]["task_id"], "g1", "work")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed"
    assert view["failure_reason"].startswith("member_removed")
    assert view["steps"][-1]["task_id"] is None

    # Removal landing while the dispatch body / context snapshot is
    # being built: the last-moment re-check must still stop dispatch.
    import app.group_collab as collab_module

    r = client.post(f"/group-chats/{client.chat_id}/members",
                    json={"agent_id": "g2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2"],
                        "client_idempotency_key": "run-f1d"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "stage 1")
    original_body = collab_module._dispatch_body

    def body_then_remove(chat, run_, step, steps):
        body = original_body(chat, run_, step, steps)
        with storage.connect() as conn:
            conn.execute(
                "UPDATE group_chat_members SET status = 'removed' "
                "WHERE chat_id = ? AND agent_id = 'g2'", (client.chat_id,))
            conn.commit()
        return body

    monkeypatch.setattr(collab_module, "_dispatch_body", body_then_remove)
    view = _get_run(client, run["run_id"])
    assert view["status"] == "failed"
    assert view["failure_reason"].startswith("member_removed")
    assert view["steps"][1]["task_id"] is None
    assert view["newly_dispatched"] == []


def _body_text(c, task_id):
    r = c.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text
    return json.dumps(r.json(), ensure_ascii=False)


def test_f2_closer_and_relay_bodies_embed_outcomes(client):
    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1", "g2"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-f2a"}).json()
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO artifacts (artifact_id, task_id, tenant_id, "
            "content_type, total_size, status, created_at, updated_at) "
            "VALUES ('art-f2', ?, 'tenant-a', 'text/plain', 12, 'COMPLETED', "
            "'2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z')",
            (tasks["g1"],))
        conn.commit()
    _complete(client, tasks["g1"], "g1", "executor-one-report-xyz")
    # Failed after replying: report_message_id is only written on
    # completion, so the partial report must still reach the lead.
    _fail(client, tasks["g2"], "g2", text="executor-two-partial-xyz")
    view = _get_run(client, run["run_id"])
    lead_task = view["steps"][-1]["task_id"]
    body = _body_text(client, lead_task)
    assert "executor-one-report-xyz" in body
    assert "executor-two-partial-xyz" in body
    assert "failure_reason: boom" in body
    assert "art-f2" in body

    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2"],
                        "client_idempotency_key": "run-f2b"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "relay-stage-one-abc")
    view = _get_run(client, run["run_id"])
    assert "relay-stage-one-abc" in _body_text(
        client, view["steps"][1]["task_id"])

    # Commander closer gets the same embedded outcomes.
    run = _run(client, {"mode": "commander", "goal": "ship",
                        "commander": "g3",
                        "assignments": [{"agent_id": "g1",
                                         "instruction": "x",
                                         "card": _card()}],
                        "client_idempotency_key": "run-f2c"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "commander-input-abc")
    view = _get_run(client, run["run_id"])
    assert "commander-input-abc" in _body_text(
        client, view["steps"][-1]["task_id"])


def test_f3_list_dispatch_wakes(client, monkeypatch):
    import app.main as main_module

    wakes, invokes = [], []
    monkeypatch.setattr(main_module.wake_notify, "notify",
                        lambda *a, **k: wakes.append((a, k)))
    monkeypatch.setattr(main_module.adapter_service, "maybe_auto_invoke",
                        lambda *a, **k: invokes.append((a, k)))
    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-f3"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "work")
    wakes.clear()
    invokes.clear()
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.status_code == 200, r.text
    listed = {v["run_id"]: v for v in r.json()["runs"]}
    assert listed[run["run_id"]]["steps"][-1]["task_id"]
    assert [d["agent_id"] for d in r.json()["newly_dispatched"]] == ["g3"]
    assert len(wakes) == 1 and wakes[0][0][1] == "g3"
    assert len(invokes) == 1 and invokes[0][0][1] == "g3"
    # Second list: nothing new dispatched, nobody woken again.
    client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert len(wakes) == 1 and len(invokes) == 1

    # Two runs becoming due together: one list wakes both closers.
    runs = []
    for key, executor in (("run-f3b", "g1"), ("run-f3c", "g2")):
        r_ = _run(client, {"mode": "review", "goal": "build",
                           "participants": [executor],
                           "lead_reviewer": "g3",
                           "client_idempotency_key": key}).json()
        _complete(client, r_["steps"][0]["task_id"], executor, "work")
        runs.append(r_)
    wakes.clear()
    invokes.clear()
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(r.json()["newly_dispatched"]) == 2
    assert len(wakes) == 2 and len(invokes) == 2


def test_f4_review_requires_participants(client):
    for body in (
        {"mode": "review", "goal": "x", "participants": [],
         "lead_reviewer": "g3", "client_idempotency_key": "run-f4a"},
        {"mode": "review", "goal": "x",
         "lead_reviewer": "g3", "client_idempotency_key": "run-f4b"},
        {"mode": "review", "goal": "x", "participants": None,
         "lead_reviewer": "g3", "client_idempotency_key": "run-f4c"},
    ):
        assert _run(client, body).status_code == 400, body
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.json()["runs"] == []


def _set_budget_limit(c, limit_cents):
    r = c.post("/approvals", json={"operation": "budget.limit.set",
                                   "target": "tenant-a"}, headers=ADMIN)
    approval_id = r.json()["approval_id"]
    assert c.post(f"/approvals/{approval_id}/approve",
                  json={"reason": "ok"}, headers=ADMIN).status_code == 200
    r = c.put("/budgets/tenant-a/limit",
              json={"limit_cents": limit_cents, "approval_id": approval_id},
              headers=ADMIN)
    assert r.status_code == 200, r.text


def test_f5_budget_and_suspended_block_dispatch_not_reads(client):
    healthy = _run(client, {"mode": "parallel", "goal": "ok",
                            "participants": ["g1"],
                            "client_idempotency_key": "run-f5h"}).json()
    _complete(client, healthy["steps"][0]["task_id"], "g1")
    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-f5a"}).json()
    _complete(client, run["steps"][0]["task_id"], "g1", "work")
    _set_budget_limit(client, 1000)
    storage.record_metering("tenant-a", 1000, task_id="seed-f5")
    # GET run and GET list stay readable; lead pending + blocked reason;
    # the healthy run is still visible in the list.
    view = _get_run(client, run["run_id"])
    assert view["status"] == "running"
    assert view["steps"][-1]["task_id"] is None
    assert view["steps"][-1]["dispatch_blocked"] == "budget_exceeded"
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert {v["run_id"] for v in r.json()["runs"]} == {
        healthy["run_id"], run["run_id"]}
    # Creating under an exhausted budget also stays readable: the run
    # is stored, its step pending + blocked, nothing dispatched.
    r = _run(client, {"mode": "parallel", "goal": "later",
                      "participants": ["g2"],
                      "client_idempotency_key": "run-f5c"})
    assert r.status_code == 200, r.text
    blocked_create = r.json()
    assert blocked_create["steps"][0]["task_id"] is None
    assert blocked_create["steps"][0]["dispatch_blocked"] == "budget_exceeded"
    assert blocked_create["newly_dispatched"] == []
    # Budget restored: next read dispatches the lead.
    _set_budget_limit(client, 100000)
    view = _get_run(client, run["run_id"])
    assert view["steps"][-1]["task_id"]
    assert view["steps"][-1]["dispatch_blocked"] is None
    view = _get_run(client, blocked_create["run_id"])
    assert view["steps"][0]["task_id"]

    # Suspended next relay link: same isolation, then recovery.
    run = _run(client, {"mode": "relay", "goal": "pipeline",
                        "chain": ["g1", "g2"],
                        "client_idempotency_key": "run-f5b"}).json()
    assert client.post("/agents/g2/suspend", headers=ADMIN).status_code == 200
    _complete(client, run["steps"][0]["task_id"], "g1", "stage 1")
    view = _get_run(client, run["run_id"])
    assert view["status"] == "running"
    assert view["steps"][1]["task_id"] is None
    assert "not Active" in view["steps"][1]["dispatch_blocked"]
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs", headers=ADMIN)
    assert r.status_code == 200, r.text
    storage.set_agent_status("g2", "Active", tenant_id="tenant-a")
    view = _get_run(client, run["run_id"])
    assert view["steps"][1]["task_id"]


def test_f6_concurrent_get_run_all_200_exactly_once(client):
    import threading

    from app.main import app

    run = _run(client, {"mode": "review", "goal": "build",
                        "participants": ["g1", "g2"], "lead_reviewer": "g3",
                        "client_idempotency_key": "run-f6"}).json()
    tasks = {s["agent_id"]: s["task_id"] for s in run["steps"]}
    _complete(client, tasks["g1"], "g1", "a")
    _complete(client, tasks["g2"], "g2", "b")
    url = f"/group-chats/{client.chat_id}/collab-runs/{run['run_id']}"

    def burst(method="GET", target=None, json_body=None):
        codes, bodies = [], []
        lock = threading.Lock()

        def worker():
            c = TestClient(app)
            r = c.request(method, target or url, json=json_body,
                          headers=ADMIN)
            with lock:
                codes.append(r.status_code)
                if r.status_code == 200:
                    bodies.append(r.json())

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        return codes, bodies

    codes, bodies = burst()  # lead due: dispatch under contention
    assert codes == [200] * 12, codes
    lead_tasks = [b["steps"][-1]["task_id"] for b in bodies]
    assert len(set(lead_tasks)) == 1 and lead_tasks[0]
    codes, _ = burst()  # steady state polling
    assert codes == [200] * 12, codes
    # The other reconcile-on-read paths under the same contention:
    # list, advance, and idempotent create retry (the retry used to
    # reconcile inside a held pooled connection -- nested borrow).
    codes, _ = burst(target=f"/group-chats/{client.chat_id}/collab-runs")
    assert codes == [200] * 12, codes
    codes, _ = burst(method="POST", target=url + "/advance")
    assert codes == [200] * 12, codes
    codes, bodies = burst(
        method="POST",
        target=f"/group-chats/{client.chat_id}/collab-runs",
        json_body={"mode": "review", "goal": "build",
                   "participants": ["g1", "g2"], "lead_reviewer": "g3",
                   "client_idempotency_key": "run-f6"})
    assert codes == [200] * 12, codes
    assert {b["run_id"] for b in bodies} == {run["run_id"]}
    assert all(b["stored"] is False for b in bodies)
    assert {b["steps"][-1]["task_id"] for b in bodies} == set(lead_tasks)


# --- F7: group_collab wake/auto-invoke must actually fire ------------------
# End-to-end, no stubbing of notify / maybe_auto_invoke: real wake_notify,
# real adapter auto-invoke, only the provider transport is faked, and the
# client runs with lifespan so the durable job queue is open. The F3 test
# above monkeypatched both wake functions and so could not see that
# reason="group_collab" was in no allowed set (notify -> "ignored",
# auto-invoke -> False, transport never called).

def _configure_near_realtime(c, monkeypatch, agent_id):
    env_var = f"OCTOPUS_AGENT_KEY_{agent_id.upper()}"
    monkeypatch.setenv(env_var, f"fake-{agent_id}-key")
    r = c.put(f"/agents/{agent_id}/adapter", headers=ADMIN, json={
        "response_tier": "near_realtime", "provider": "google",
        "model": "gemini-2.5-flash",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_source": "env", "env_var": env_var,
        "instructions": f"你是 {agent_id} 协作助手"})
    assert r.status_code == 200, r.text
    assert r.json()["configured"] is True


def test_f7_group_collab_wake_end_to_end(client, monkeypatch):
    import time

    from app import api_adapter, codex_runner, vendor_runners, wake_notify
    from app.main import app

    # The reason is registered in every validation set it flows through.
    assert "group_collab" in wake_notify.REASONS
    assert "group_collab" in codex_runner._ALLOWED_REASONS
    assert "group_collab" in vendor_runners._ALLOWED_REASONS
    # Real notify: group_collab batches like task_assigned, junk ignored.
    assert wake_notify.notify(
        "tenant-a", "gx", "group_collab", task_id="t-f7",
        group_chat_id=client.chat_id, level="normal") == "batched"
    assert wake_notify.notify(
        "tenant-a", "gx", "not_a_reason", level="normal") == "ignored"

    monkeypatch.setenv("AI_FLEET_ADAPTER_AUTO_WAKE", "1")
    calls = []

    def fake_transport(base_url, model, secret, system_prompt, prompt,
                       max_tokens=4096):
        calls.append(prompt)
        return {"choices": [{"message": {"content": f"ack: {prompt}"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    monkeypatch.setattr(api_adapter, "transport", fake_transport)

    def wait_calls(n):
        deadline = time.time() + 10.0
        while len(calls) < n and time.time() < deadline:
            time.sleep(0.05)
        assert len(calls) >= n, calls

    with TestClient(app) as c:  # lifespan: job queue worker open
        for agent_id in ("g1", "g2", "g3"):
            _configure_near_realtime(c, monkeypatch, agent_id)
        chat = client.chat_id
        c.chat_id = chat  # _get_run reads it off the client

        # Control: POST /tasks (reason task_assigned) reaches transport.
        r = c.post("/tasks", headers=ADMIN, json={
            "agent_id": "g1", "title": "control",
            "body": "control-task-assigned"})
        assert r.status_code == 200, r.text
        wait_calls(1)

        # Create path: relay head dispatched -> group_collab wake fires.
        r = c.post(f"/group-chats/{chat}/collab-runs", headers=ADMIN, json={
            "mode": "relay", "goal": "collab-create-goal",
            "chain": ["g1", "g2"], "client_idempotency_key": "run-f7a"})
        assert r.status_code == 200, r.text
        run = r.json()
        assert [d["agent_id"] for d in run["newly_dispatched"]] == ["g1"]
        wait_calls(2)
        batched = wake_notify.peek_batched("tenant-a", "g1")
        assert batched and "group_collab" in batched["reasons"], batched
        assert run["steps"][0]["task_id"] in batched["task_ids"]

        # GET-run path: completing link 1 dispatches link 2 on read.
        _complete(c, run["steps"][0]["task_id"], "g1", "stage 1")
        view = _get_run(c, run["run_id"])
        assert [d["agent_id"] for d in view["newly_dispatched"]] == ["g2"]
        wait_calls(3)
        batched_g2 = wake_notify.peek_batched("tenant-a", "g2")
        assert batched_g2 and "group_collab" in batched_g2["reasons"]

        # List path: review lead dispatched by GET list, and woken.
        r = c.post(f"/group-chats/{chat}/collab-runs", headers=ADMIN, json={
            "mode": "review", "goal": "collab-list-goal",
            "participants": ["g1"], "lead_reviewer": "g3",
            "client_idempotency_key": "run-f7b"})
        assert r.status_code == 200, r.text
        review = r.json()
        wait_calls(4)  # executor g1 on create
        _complete(c, review["steps"][0]["task_id"], "g1", "work")
        r = c.get(f"/group-chats/{chat}/collab-runs", headers=ADMIN)
        assert r.status_code == 200, r.text
        assert [d["agent_id"] for d in r.json()["newly_dispatched"]] == ["g3"]
        wait_calls(5)
        batched_g3 = wake_notify.peek_batched("tenant-a", "g3")
        assert batched_g3 and "group_collab" in batched_g3["reasons"]

    assert calls == ["control-task-assigned", "collab-create-goal",
                     "collab-create-goal", "collab-list-goal",
                     "collab-list-goal"], calls


def test_m2_collab_wake_failure_does_not_fail_dispatch(client, monkeypatch):
    import app.main as main_module

    invokes = []

    def boom(*a, **k):
        raise RuntimeError("wake exploded")

    monkeypatch.setattr(main_module.wake_notify, "notify", boom)
    monkeypatch.setattr(main_module.adapter_service, "maybe_auto_invoke",
                        lambda *a, **k: invokes.append((a, k)))
    r = _run(client, {"mode": "parallel", "goal": "m2",
                      "participants": ["g1"],
                      "client_idempotency_key": "run-m2"})
    assert r.status_code == 200, r.text
    assert r.json()["steps"][0]["task_id"]
    # notify raised, auto-invoke still attempted for the same step.
    assert len(invokes) == 1 and invokes[0][1]["reason"] == "group_collab"


def test_m3_create_task_failure_isolated_per_step(client, monkeypatch):
    import app.group_collab as collab_module

    def boom(*a, **k):
        raise RuntimeError("create exploded")

    monkeypatch.setattr(collab_module.orchestration, "create_task", boom)
    r = _run(client, {"mode": "parallel", "goal": "m3",
                      "participants": ["g1"],
                      "client_idempotency_key": "run-m3"})
    assert r.status_code == 200, r.text
    step = r.json()["steps"][0]
    assert step["task_id"] is None
    assert step["dispatch_blocked"] == "dispatch_failed: RuntimeError"
    r = client.get(f"/group-chats/{client.chat_id}/collab-runs",
                   headers=ADMIN)
    assert r.status_code == 200, r.text
