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


def _fail(c, task_id, agent_id):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/status",
                  json={"status": "working"}, headers=h).status_code == 200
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
                      "assignments": [{"agent_id": "g1", "instruction": "x"}],
                      "client_idempotency_key": "run-m0"})
    assert r.status_code == 400, r.text  # commander cannot be an assignee

    run = _run(client, {"mode": "commander", "goal": "ship", "commander": "g3",
                        "assignments": [
                            {"agent_id": "g1", "instruction": "frontend"},
                            {"agent_id": "g2", "instruction": "backend"}],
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
