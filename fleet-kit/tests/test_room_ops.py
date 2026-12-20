import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

from conftest import admit_agent

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    f"key-{a}": {"agent_id": a, "tenant_id": "tenant-a"}
    for a in ("g1", "g2", "g3", "gx")
}
ADMIN = {"X-API-Key": "key-a"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "g3", "gx")}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    from app import config

    db_path = str(tmp_path / "fleet-test.db")
    monkeypatch.setenv("AI_FLEET_DB", db_path)
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS))
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS))
    )
    monkeypatch.setattr(config, "DATABASE_PATH", db_path)
    storage.init_db()
    yield db_path


@pytest.fixture()
def client(fresh_db):
    from app.messaging import now_iso

    from app.main import app

    c = TestClient(app)
    storage.insert_agent(
        "console", "tenant-a", "CONSOLE", "http://console", [], "Pending", now_iso()
    )
    agents = ["console", "g1", "g2", "g3", "gx"]
    for a in ("g1", "g2", "g3", "gx"):
        r = c.post(
            "/agents",
            headers=ADMIN,
            json={
                "agent_id": a,
                "name": a,
                "endpoint": "http://" + a,
                "capabilities": [],
                "status": "Pending",
            },
        )
        assert r.status_code in (200, 201), r.text
    for a in agents:
        admit_agent(c, "key-a", agent_id=a, account_ref="room-" + a)
    r = c.post(
        "/group-chats",
        headers=ADMIN,
        json={
            "name": "room",
            "agent_ids": ["g1", "g2", "g3"],
            "client_idempotency_key": "chat-1",
        },
    )
    assert r.status_code in (200, 201), r.text
    c.chat_id = r.json()["chat_id"]
    return c


def _relay(c, key="r1", chain=("g1", "g2")):
    return c.post(
        f"/group-chats/{c.chat_id}/collab-runs",
        headers=ADMIN,
        json={
            "mode": "relay",
            "goal": "g",
            "chain": list(chain),
            "client_idempotency_key": key,
        },
    )


def _seed_delivery(delivery_id, status, recipient="g1", attempts=5):
    conn = storage.connect()
    now = storage.now_iso()
    acked = now if status == "acked" else None
    try:
        with conn:
            conn.execute(
                "INSERT INTO deliveries (delivery_id, tenant_id, task_id,"
                " recipient_agent_id, kind, ref_id, level, status, attempts,"
                " max_attempts, next_retry_at, last_attempt_at, acked_at,"
                " created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    delivery_id,
                    "tenant-a",
                    "task-x",
                    recipient,
                    "wake",
                    delivery_id,
                    "normal",
                    status,
                    attempts,
                    5,
                    None,
                    now,
                    acked,
                    now,
                    now,
                ),
            )
    finally:
        conn.close()


def _needs_you(c, headers=ADMIN):
    r = c.get("/needs-you", headers=headers)
    assert r.status_code == 200, r.text
    d = r.json()
    if isinstance(d, dict) and "items" in d:
        return d["items"]
    if isinstance(d, dict) and "needs" in d:
        return d["needs"]
    return d


def _member_states(strip):
    members = strip.get("members") or []
    out = {}
    for m in members:
        aid = m.get("agent_id") or m.get("id")
        out[aid] = m.get("state") or m.get("status")
    return out


def _row_id(row):
    return row.get("delivery_id") or row.get("id")


def test_needs_you_kinds_and_auth(client):
    c = client
    r = c.post(
        "/approvals",
        headers=ADMIN,
        json={"operation": "deploy", "target": "prod", "reason": "ship"},
    )
    assert r.status_code == 200, r.text
    _seed_delivery("d-fail", "undelivered")
    r = c.post(
        "/group-chats/%s/final" % c.chat_id,
        headers=ADMIN,
        json={"text": "[FINAL] done"},
    )
    assert r.status_code == 200, r.text
    items = _needs_you(c)
    kinds = [i.get("kind") for i in items]
    assert kinds == ["approval", "delivery_failed", "final"], json.dumps(items)
    assert kinds.count("approval") == 1
    assert kinds.count("delivery_failed") == 1
    assert kinds.count("final") == 1
    r = c.get("/needs-you", headers=KEYS["g1"])
    assert r.status_code in (401, 403), r.text


def test_goal_and_room_strip(client):
    c = client
    r = c.post(
        "/group-chats/%s/goal" % c.chat_id,
        headers=ADMIN,
        json={"goal": "ship v1"},
    )
    assert r.status_code == 200, r.text
    r = c.get("/group-chats/%s/room-strip" % c.chat_id, headers=ADMIN)
    assert r.status_code == 200, r.text
    strip = r.json()
    assert strip.get("goal") == "ship v1", r.text
    states = _member_states(strip)
    for a in ("g1", "g2", "g3"):
        assert states.get(a) == "idle", r.text
    assert strip.get("artifacts") == [], r.text
    r = c.post(
        "/group-chats/%s/goal" % c.chat_id, headers=ADMIN, json={"goal": ""}
    )
    assert r.status_code == 400, r.text
    r = c.get(
        "/group-chats/%s/room-strip" % c.chat_id, headers=KEYS["gx"]
    )
    assert r.status_code == 404, r.text


def test_final_seal_ack_unseal_export(client):
    c = client
    cid = c.chat_id
    r = c.post(
        "/group-chats/%s/final" % cid, headers=ADMIN, json={"text": "[FINAL] agreed"}
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("stored") is True, r.text
    assert d.get("text") == "agreed", r.text
    r = c.post(
        "/group-chats/%s/final" % cid, headers=ADMIN, json={"text": "[final] agreed"}
    )
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is False, r.text
    r = c.post(
        "/group-chats/%s/final" % cid, headers=ADMIN, json={"text": "[FINAL] other"}
    )
    assert r.status_code == 409, r.text
    r = c.get("/group-chats/%s/final" % cid, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("text") == "agreed", r.text
    r = c.get("/group-chats/%s/final/export" % cid, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "agreed" in r.text, r.text
    assert "FINAL" in r.text, r.text
    r = c.post("/group-chats/%s/final/ack" % cid, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is True, r.text
    r = c.post("/group-chats/%s/final/ack" % cid, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is False, r.text
    items = _needs_you(c)
    kinds = [i.get("kind") for i in items]
    assert kinds.count("final") == 0, json.dumps(items)
    r = c.post("/group-chats/%s/final/unseal" % cid, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("unsealed") is True, r.text
    r = c.post(
        "/group-chats/%s/final" % cid, headers=ADMIN, json={"text": "new plan"}
    )
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is True, r.text


def test_relay_policy_round_caps(client):
    c = client
    cid = c.chat_id

    def policy(payload):
        return c.post(
            "/group-chats/%s/relay-policy" % cid, headers=ADMIN, json=payload
        )

    r = policy({"max_rounds": 1, "stopped": False})
    assert r.status_code == 200, r.text
    r = _relay(c)
    assert r.status_code == 400, r.text
    r = policy({"max_rounds": 2, "stopped": False})
    assert r.status_code == 200, r.text
    r = _relay(c)
    assert r.status_code == 200, r.text
    assert r.json().get("run_id"), r.text
    r = policy({"max_rounds": 0, "stopped": False})
    assert r.status_code == 400, r.text
    r = policy({"max_rounds": 51, "stopped": False})
    assert r.status_code == 400, r.text
    r = policy({"max_rounds": True, "stopped": False})
    assert r.status_code in (400, 422), r.text


def test_stop_run_and_idempotent_retry(client):
    c = client
    r = _relay(c)
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    r = c.post("/group-chats/%s/collab-runs/%s/stop" % (c.chat_id, run_id), headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("status") == "stopped", r.text
    r = c.get("/group-chats/%s/collab-runs/%s" % (c.chat_id, run_id), headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("status") == "stopped", r.text
    steps = d.get("steps") or []
    assert len(steps) >= 2, r.text
    assert not steps[1].get("task_id"), r.text
    r = _relay(c, key="r2")
    assert r.status_code == 409, r.text
    r = _relay(c, key="r1")
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is False, r.text
    r = c.post(
        "/group-chats/%s/relay-policy" % c.chat_id,
        headers=ADMIN,
        json={"max_rounds": None, "stopped": False},
    )
    assert r.status_code == 200, r.text
    r = _relay(c, key="r3")
    assert r.status_code == 200, r.text
    r = c.post("/group-chats/%s/collab-runs/run-nope/stop" % c.chat_id, headers=ADMIN)
    assert r.status_code == 404, r.text


def test_deliveries_mine_resend_ack(client):
    c = client
    _seed_delivery("d-pend", "pending", attempts=1)
    _seed_delivery("d-fail2", "undelivered")
    _seed_delivery("d-ack", "acked")
    r = c.get("/deliveries/mine", headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    rows = r.json()
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("deliveries") or rows.get("rows") or []
    smap = {_row_id(row): row.get("send_state") for row in rows}
    assert smap.get("d-pend") == "sending", r.text
    assert smap.get("d-fail2") == "failed", r.text
    assert smap.get("d-ack") == "accepted", r.text
    r = c.post("/deliveries/d-fail2/resend", headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("stored") is True, r.text
    dv = d.get("delivery") or {}
    assert dv.get("status") == "pending", r.text
    assert dv.get("send_state") == "sending", r.text
    assert dv.get("attempts") == 1, r.text
    r = c.post("/deliveries/d-fail2/resend", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json().get("stored") is False, r.text
    r = c.post("/deliveries/d-ack/resend", headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("stored") is False, r.text
    assert (d.get("delivery") or {}).get("send_state") == "accepted", r.text
    r = c.post("/deliveries/nope/resend", headers=ADMIN)
    assert r.status_code == 404, r.text
    r = c.post("/deliveries/d-pend/resend", headers=KEYS["g1"])
    assert r.status_code in (401, 403), r.text
    r = c.post("/deliveries/d-pend/ack", headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d.get("delivery") or {}).get("send_state") == "accepted", r.text


def test_room_strip_state_after_relay(client):
    c = client
    r = _relay(c, key="s1")
    assert r.status_code == 200, r.text
    r = c.get("/group-chats/%s/room-strip" % c.chat_id, headers=ADMIN)
    assert r.status_code == 200, r.text
    strip = r.json()
    states = _member_states(strip)
    assert states.get("g1") in ("working", "queued"), r.text
    assert states.get("g3") == "idle", r.text
    members = strip.get("members") or []
    assert len(members) == 3, r.text
    counts = strip.get("counts") or {}
    if isinstance(counts, dict) and "members" in counts:
        assert counts.get("members") == 3, r.text

# --- variant matrix (guse, pre-push) -------------------------------------

def test_variant_cross_tenant_isolation(client):
    c = client
    other = {"X-API-Key": "key-b"}
    assert c.post(f"/group-chats/{c.chat_id}/final", headers=ADMIN,
                  json={"text": "sealed"}).status_code == 200
    r = c.get("/needs-you", headers=other)
    assert r.status_code == 200 and r.json()["counts"]["final"] == 0
    assert c.get(f"/group-chats/{c.chat_id}/room-strip",
                 headers=other).status_code == 404
    assert c.post("/deliveries/d-x/resend", headers=other).status_code == 404


def test_variant_member_seal_and_goal(client):
    c = client
    r = c.post(f"/group-chats/{c.chat_id}/goal", headers=KEYS["g1"],
               json={"goal": "member goal"})
    assert r.status_code == 200, r.text
    r = c.post(f"/group-chats/{c.chat_id}/final", headers=KEYS["g2"],
               json={"text": "[FINAL] member consensus"})
    assert r.status_code == 200 and r.json()["sealed_by"] == "g2", r.text
    # ack/unseal/policy/stop stay tenant-only
    for path in ("final/ack", "final/unseal", "relay-policy"):
        r = c.post(f"/group-chats/{c.chat_id}/{path}", headers=KEYS["g1"],
                   json={"max_rounds": 2, "stopped": False})
        assert r.status_code in (401, 403), (path, r.text)


def test_variant_final_edges(client):
    c = client
    assert c.get(f"/group-chats/{c.chat_id}/final/export",
                 headers=ADMIN).status_code == 404
    assert c.post(f"/group-chats/{c.chat_id}/final/ack",
                  headers=ADMIN).status_code == 404
    for bad in ("", "   ", "[FINAL]", "[final]  "):
        r = c.post(f"/group-chats/{c.chat_id}/final", headers=ADMIN,
                   json={"text": bad})
        assert r.status_code == 400, (bad, r.text)
    r = c.post(f"/group-chats/{c.chat_id}/goal", headers=ADMIN,
               json={"goal": "x" * 401})
    assert r.status_code == 400, r.text


def test_variant_policy_and_limit_edges(client):
    c = client
    for bad in (2.5, "3", -1):
        r = c.post(f"/group-chats/{c.chat_id}/relay-policy", headers=ADMIN,
                   json={"max_rounds": bad, "stopped": False})
        assert r.status_code in (400, 422), (bad, r.text)
    r = c.get("/needs-you?limit=1", headers=ADMIN)
    assert r.status_code == 200 and len(r.json()["items"]) <= 1
    from app.room_ops import send_state
    assert send_state("pending") == "sending"
    assert send_state("acked") == "accepted"
    assert send_state("undelivered") == "failed"
    assert send_state("notice") == "accepted"
    assert send_state(None) == "failed"
    assert send_state("bogus") == "failed"


def test_variant_strip_blocked_member(client):
    c = client
    r = _relay(c, key="rb")
    assert r.status_code == 200, r.text
    task_id = r.json()["steps"][0]["task_id"]
    _seed_delivery("d-block", "undelivered", recipient="g2")
    with storage.connect() as conn:
        conn.execute("UPDATE deliveries SET task_id = ? "
                     "WHERE delivery_id = 'd-block'", (task_id,))
        conn.commit()
    strip = c.get(f"/group-chats/{c.chat_id}/room-strip",
                  headers=ADMIN).json()
    states = {m["agent_id"]: m["state"] for m in strip["members"]}
    assert states["g2"] == "blocked", states
    assert strip["counts"]["blocked"] == 1

# --- wuse FAIL rework matrix (PR #332 review 6422331566, B1/B2/B3) ---

def _bulk_deliveries(n, status="undelivered", recipient="g1",
                     task_id="task-x", created_at=None, prefix="bulk"):
    conn = storage.connect()
    now = created_at or storage.now_iso()
    try:
        with conn:
            conn.executemany(
                "INSERT INTO deliveries (delivery_id, tenant_id, task_id,"
                " recipient_agent_id, kind, ref_id, level, status, attempts,"
                " max_attempts, next_retry_at, last_attempt_at, acked_at,"
                " created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(f"{prefix}-{i}", "tenant-a", task_id, recipient, "wake",
                  f"{prefix}-{i}", "normal", status, 5, 5, None, now,
                  None, now, now) for i in range(n)],
            )
    finally:
        conn.close()


def _run_row(run_id):
    with storage.connect() as conn:
        row = conn.execute(
            "SELECT * FROM group_collab_runs WHERE run_id = ?",
            (run_id,)).fetchone()
        steps = conn.execute(
            "SELECT * FROM group_collab_steps WHERE run_id = ? "
            "ORDER BY step_index", (run_id,)).fetchall()
    return dict(row), [dict(s) for s in steps]


def test_b1_stale_reconcile_after_stop_dispatches_nothing(client):
    c = client
    r = _relay(c, key="b1-stale")
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    stale_run, _ = _run_row(run_id)
    assert stale_run["status"] == "running"
    r = c.post(f"/group-chats/{c.chat_id}/collab-runs/{run_id}/stop",
               headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
    # Reconcile with the pre-stop snapshot (status still "running" in
    # the dict): fresh reload + cancelled steps must dispatch zero.
    from app import group_collab, group_chats
    chat = group_chats._get_chat_or_404("tenant-a", c.chat_id)
    view, dispatched = group_collab._reconcile(
        "tenant-a", chat, stale_run, {"tenant_id": "tenant-a"})
    assert dispatched == [], view
    assert view["status"] == "stopped", view
    _, steps = _run_row(run_id)
    assert steps[1]["task_id"] is None and steps[1]["status"] == "cancelled"
    # Idempotent retry of the same run key also dispatches nothing.
    r = _relay(c, key="b1-stale")
    assert r.status_code == 200, r.text
    assert not r.json()["steps"][1].get("task_id"), r.text


def test_b1_due_steps_never_include_cancelled_or_claimed(client):
    from app.group_collab import _due_steps

    def step(i, status, task_id=None, task_status=None):
        return {"step_index": i, "status": status, "task_id": task_id,
                "task_status": task_status}

    # parallel: only the pending step is due.
    steps = [step(0, "cancelled"), step(1, "dispatching"),
             step(2, "pending")]
    assert _due_steps("parallel", steps) == ([2], None)
    # review/commander: cancelled worker blocks the closer.
    steps = [step(0, "cancelled"), step(1, "pending")]
    assert _due_steps("review", steps) == ([], None)
    assert _due_steps("commander", steps) == ([], None)
    # relay: cancelled link stops the chain even after completion.
    steps = [step(0, "dispatched", "t0", "completed"),
             step(1, "cancelled"), step(2, "pending")]
    assert _due_steps("relay", steps) == ([], None)
    # Legal baseline: normal relay/review progression unchanged.
    steps = [step(0, "dispatched", "t0", "completed"),
             step(1, "pending")]
    assert _due_steps("relay", steps) == ([1], None)
    steps = [step(0, "dispatched", "t0", "completed"),
             step(1, "pending")]
    assert _due_steps("review", steps) == ([1], None)


def test_b1_claim_and_finalize_cas_lose_to_stop(client):
    c = client
    r = _relay(c, key="b1-cas", chain=("g1", "g2", "g3"))
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    from app import group_collab
    # Claim step 1 as an in-flight reconcile would, then stop: stop
    # cancels the claim, finalize must refuse, claim must refuse.
    assert group_collab._claim_step(run_id, 1) is True
    assert group_collab._claim_step(run_id, 1) is False  # already owned
    r = c.post(f"/group-chats/{c.chat_id}/collab-runs/{run_id}/stop",
               headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
    assert group_collab._finalize_step(run_id, 1, "task-orphan") is False
    assert group_collab._claim_step(run_id, 2) is False  # run stopped
    _, steps = _run_row(run_id)
    assert steps[1]["status"] == "cancelled" and steps[1]["task_id"] is None
    assert steps[2]["status"] == "cancelled" and steps[2]["task_id"] is None


def test_b1_stop_after_concurrent_completion_reports_actual(client):
    c = client
    r = _relay(c, key="b1-done")
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_runs SET status = 'completed' "
            "WHERE run_id = ?", (run_id,))
        conn.commit()
    r = c.post(f"/group-chats/{c.chat_id}/collab-runs/{run_id}/stop",
               headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed", r.text
    assert r.json()["stopped_steps"] == 0, r.text
    _, steps = _run_row(run_id)
    assert steps[1]["status"] == "pending"  # not cancelled by the loser


def test_b1_normal_relay_still_advances(client):
    c = client
    r = _relay(c, key="b1-ok")
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    first_task = r.json()["steps"][0]["task_id"]
    with storage.connect() as conn:
        conn.execute("UPDATE tasks SET status = 'completed' "
                     "WHERE task_id = ?", (first_task,))
        conn.commit()
    r = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
              headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["steps"][1]["task_id"], r.text
    assert r.json()["steps"][1]["status"] == "dispatched", r.text


def test_b2_relay_policy_partial_update_and_shapes(client):
    c = client
    cid = c.chat_id

    def policy(payload):
        return c.post(f"/group-chats/{cid}/relay-policy",
                      headers=ADMIN, json=payload)

    r = policy({"max_rounds": 5, "stopped": True})
    assert r.status_code == 200, r.text
    assert r.json() == {"chat_id": cid, "max_rounds": 5,
                        "stopped": True}, r.text
    # Missing field keeps its current value, both directions.
    r = policy({"max_rounds": 3})
    assert r.json()["max_rounds"] == 3 and r.json()["stopped"] is True
    r = policy({"stopped": False})
    assert r.json()["max_rounds"] == 3 and r.json()["stopped"] is False
    r = policy({"stopped": True})
    assert r.json()["max_rounds"] == 3 and r.json()["stopped"] is True
    # Explicit null clears only the cap.
    r = policy({"max_rounds": None})
    assert r.json()["max_rounds"] is None and r.json()["stopped"] is True
    r = policy({"max_rounds": 5, "stopped": False})
    assert r.json()["max_rounds"] == 5 and r.json()["stopped"] is False
    # Illegal stopped shapes: rejected, policy unchanged.
    for bad in ("yes", 1, "true", None, [True], {"x": 1}):
        r = policy({"stopped": bad})
        assert r.status_code in (400, 422), (bad, r.text)
        r = policy({})
        assert r.json()["max_rounds"] == 5, (bad, r.text)
        assert r.json()["stopped"] is False, (bad, r.text)
    # Illegal max_rounds shapes: rejected, policy unchanged.
    for bad in ("3", 2.5, True, [3], {"x": 1}, 0, 51, -1):
        r = policy({"max_rounds": bad})
        assert r.status_code in (400, 422), (bad, r.text)
        r = policy({})
        assert r.json()["max_rounds"] == 5, (bad, r.text)
        assert r.json()["stopped"] is False, (bad, r.text)
    # Legal baseline still applies cleanly.
    for payload, want in (({"max_rounds": 1}, (1, False)),
                          ({"max_rounds": 50}, (50, False)),
                          ({"stopped": True}, (50, True)),
                          ({"max_rounds": None, "stopped": False},
                           (None, False))):
        r = policy(payload)
        assert r.status_code == 200, (payload, r.text)
        assert (r.json()["max_rounds"], r.json()["stopped"]) == want


def test_b3_needs_you_counts_exact_beyond_1000(client):
    c = client
    _bulk_deliveries(1006)
    r = c.get("/needs-you?limit=5", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["counts"]["delivery_failed"] == 1006, r.text
    assert r.json()["counts"]["total"] == 1006, r.text
    assert len(r.json()["items"]) == 5, r.text
    # limit truncation never changes counts.
    r = c.get("/needs-you?limit=200", headers=ADMIN)
    assert r.json()["counts"]["delivery_failed"] == 1006, r.text
    assert len(r.json()["items"]) == 200, r.text


def test_b3_room_strip_blocked_beyond_200_old_undelivered(client):
    c = client
    r = _relay(c, key="b3-blocked")
    assert r.status_code == 200, r.text
    task_id = r.json()["steps"][0]["task_id"]
    # 250 older undelivered rows that must not crowd out the blocker.
    _bulk_deliveries(250, recipient="g2", task_id="task-other",
                     created_at="2020-01-01T00:00:00+00:00",
                     prefix="old")
    _seed_delivery("d-block-late", "undelivered", recipient="g2")
    with storage.connect() as conn:
        conn.execute("UPDATE deliveries SET task_id = ? "
                     "WHERE delivery_id = 'd-block-late'", (task_id,))
        conn.commit()
    strip = c.get(f"/group-chats/{c.chat_id}/room-strip",
                  headers=ADMIN).json()
    states = {m["agent_id"]: m["state"] for m in strip["members"]}
    assert states["g2"] == "blocked", states
    assert strip["counts"]["blocked"] == 1, strip


def test_minor_unknown_delivery_status_display_vs_resend(client):
    c = client
    _seed_delivery("d-weird", "weird-status")
    r = c.post("/deliveries/d-weird/resend", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False, r.text
    assert r.json()["delivery"]["send_state"] == "failed", r.text
    assert r.json()["delivery"]["status"] == "weird-status", r.text
def test_b1_stale_reconcile_after_stop(client):
    c = client
    r = _relay(c)
    assert r.status_code == 200
    run_id = r.json()["run_id"]

    stop = c.post(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}/stop",
        headers=ADMIN,
    )
    assert stop.status_code == 200
    body = stop.json()
    assert body["status"] == "stopped"
    got0 = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
                 headers=ADMIN).json()
    assert got0["steps"][1]["task_id"] is None
    assert got0["steps"][1]["status"] == "cancelled"

    from app import group_collab
    group_collab._reconcile(
        "tenant-a",
        {"chat_id": c.chat_id},
        {"run_id": run_id, "status": "running"},
        {"tenant_id": "tenant-a", "agent_id": None, "role": "tenant"},
    )

    got = c.get(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
        headers=ADMIN,
    )
    assert got.status_code == 200
    got_body = got.json()
    assert got_body["status"] == "stopped"
    assert got_body["steps"][1]["task_id"] is None
    assert got_body["steps"][1]["status"] == "cancelled"

    policy = c.post(
        f"/group-chats/{c.chat_id}/relay-policy",
        json={"stopped": False},
        headers=ADMIN,
    )
    assert policy.status_code == 200

    r2 = _relay(c, key="r2")
    assert r2.status_code == 200
    assert r2.json()["steps"][0]["task_id"]


def test_b1_stop_completed_run_reports_real_status(client):
    c = client
    r = _relay(c)
    assert r.status_code == 200
    run_id = r.json()["run_id"]

    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_runs SET status='completed' WHERE run_id=?",
            (run_id,),
        )
        conn.commit()

    stop = c.post(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}/stop",
        headers=ADMIN,
    )
    assert stop.status_code == 200
    body = stop.json()
    assert body["status"] == "completed"
    got = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
                headers=ADMIN).json()
    assert got["steps"][1]["status"] != "cancelled"


def test_b2_partial_update_and_degraded_shapes(client):
    c = client
    url = f"/group-chats/{c.chat_id}/relay-policy"

    p = c.post(url, json={"max_rounds": 5, "stopped": True}, headers=ADMIN)
    assert p.status_code == 200
    b = p.json()
    assert b["max_rounds"] == 5
    assert b["stopped"] is True

    p = c.post(url, json={"max_rounds": 7}, headers=ADMIN)
    assert p.status_code == 200
    b = p.json()
    assert b["max_rounds"] == 7
    assert b["stopped"] is True

    p = c.post(url, json={"stopped": False}, headers=ADMIN)
    assert p.status_code == 200
    b = p.json()
    assert b["max_rounds"] == 7
    assert b["stopped"] is False

    p = c.post(url, json={"max_rounds": None}, headers=ADMIN)
    assert p.status_code == 200
    b = p.json()
    assert b["max_rounds"] is None
    assert b["stopped"] is False

    p = c.post(url, json={"max_rounds": 5, "stopped": True}, headers=ADMIN)
    assert p.status_code == 200
    b = p.json()
    assert b["max_rounds"] == 5
    assert b["stopped"] is True

    invalid_payloads = [
        {"stopped": "yes"},
        {"stopped": 1},
        {"stopped": "true"},
        {"stopped": None},
        {"max_rounds": "3"},
        {"max_rounds": 2.5},
        {"max_rounds": True},
        {"max_rounds": [5]},
        {"max_rounds": 0},
        {"max_rounds": 51},
    ]
    for payload in invalid_payloads:
        bad = c.post(url, json=payload, headers=ADMIN)
        assert bad.status_code in (400, 422)

        noop = c.post(url, json={}, headers=ADMIN)
        assert noop.status_code == 200
        nb = noop.json()
        assert nb["max_rounds"] == 5
        assert nb["stopped"] is True


def _bulk_undelivered(n, prefix, recipient, task_id):
    now = storage.now_iso()
    rows = [
        (
            f"{prefix}{i}",
            "tenant-a",
            task_id,
            recipient,
            "wake",
            f"{prefix}{i}",
            "normal",
            "undelivered",
            5,
            5,
            None,
            now,
            None,
            now,
            now,
        )
        for i in range(n)
    ]
    with storage.connect() as conn:
        conn.executemany(
            "INSERT INTO deliveries (delivery_id, tenant_id, task_id, recipient_agent_id,"
            " kind, ref_id, level, status, attempts, max_attempts, next_retry_at,"
            " last_attempt_at, acked_at, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()


def test_b3_needs_you_counts_exact_over_1000(client):
    c = client
    _bulk_undelivered(1006, "ny-", "g1", "task-x")
    r = c.get("/needs-you?limit=5", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    counts = body["counts"]
    assert counts["delivery_failed"] == 1006
    assert len(body["items"]) <= 5
    assert counts["total"] >= 1006


def test_b3_strip_blocked_beyond_200_old(client):
    c = client
    r = _relay(c)
    mapped = r.json()["steps"][0]["task_id"]
    _bulk_undelivered(250, "st-", "g3", "task-unmapped")
    _bulk_undelivered(1, "blk-", "g2", mapped)
    resp = c.get(f"/group-chats/{c.chat_id}/room-strip", headers=ADMIN)
    assert resp.status_code == 200
    data = resp.json()
    states = {m["agent_id"]: m["state"] for m in data["members"]}
    assert states["g2"] == "blocked"
    assert data["counts"]["blocked"] >= 1


def test_b11_observer_settles_dispatching_step(client):
    c = client
    import time
    from datetime import datetime, timezone
    from threading import Thread

    data = _relay(c, key="r1", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]

    now = datetime.now(timezone.utc).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_steps SET status='dispatching', "
            "dispatch_claimed_at=? WHERE run_id=? AND step_index=1",
            (now, run_id),
        )

    def finish():
        time.sleep(0.3)
        with storage.connect() as conn:
            conn.execute(
                "UPDATE group_collab_steps SET status='dispatched', task_id=?, "
                "dispatch_claimed_at=NULL WHERE run_id=? AND step_index=1",
                (t0, run_id),
            )

    th = Thread(target=finish)
    th.start()
    r = c.get(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}", headers=ADMIN
    )
    r.raise_for_status()
    steps = r.json()["steps"]
    assert steps[1]["task_id"] == t0
    th.join()


# B-TEST-R3 matrix: the "new dispatching step appears after settle"
# family. Each shape claims a step only once the first settle round
# ends, inside the observer's re-read window; the observer must loop
# (re-read -> recompute settle set -> wait again) and return the same
# task_id the concurrent winner sees, never dispatching/task_id=None.
def _set_step(run_id, index, status, task_id="keep", stamp="keep"):
    sets = ["status=?"]
    params = [status]
    if task_id != "keep":
        sets.append("task_id=?")
        params.append(task_id)
    if stamp != "keep":
        sets.append("dispatch_claimed_at=?")
        params.append(stamp)
    with storage.connect() as conn:
        conn.execute(
            f"UPDATE group_collab_steps SET {', '.join(sets)} "
            "WHERE run_id=? AND step_index=?",
            (*params, run_id, index),
        )


def _claim_step(run_id, index):
    from datetime import datetime, timezone

    _set_step(run_id, index, "dispatching", task_id=None,
              stamp=datetime.now(timezone.utc).isoformat())


def _bind_step(run_id, index, task_id):
    _set_step(run_id, index, "dispatched", task_id=task_id, stamp=None)


def test_b11r3_relay_next_step_claimed_after_settle(client):
    # Relay shape: step2 is pending/not-due in the observer's initial
    # view; step1 binding (ending round one) and step2 being claimed
    # commit atomically, so the re-read window deterministically
    # contains step2 dispatching-unbound.
    c = client
    import time
    from threading import Thread

    data = _relay(c, key="rr3a", chain=("g1", "g2", "g3")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]
    _claim_step(run_id, 1)

    def interleave():
        time.sleep(0.3)
        with storage.connect() as conn:
            conn.execute(
                "UPDATE group_collab_steps SET status='dispatched', "
                "task_id=?, dispatch_claimed_at=NULL "
                "WHERE run_id=? AND step_index=1", (t0, run_id))
            conn.execute(
                "UPDATE group_collab_steps SET status='dispatching', "
                "task_id=NULL, dispatch_claimed_at=? "
                "WHERE run_id=? AND step_index=2",
                (storage.now_iso(), run_id))
        time.sleep(0.4)
        _bind_step(run_id, 2, t0)

    th = Thread(target=interleave)
    th.start()
    r = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
              headers=ADMIN)
    r.raise_for_status()
    steps = r.json()["steps"]
    assert steps[1]["task_id"] == t0
    assert steps[2]["status"] == "dispatched"
    assert steps[2]["task_id"] == t0
    th.join()


def test_b11r3_new_due_step_claimed_after_settle(client):
    # New-due shape: step1 only becomes due once step0 binds; a
    # concurrent reconcile claims it in the same commit that ends
    # the observer's first settle round.
    c = client
    import time
    from threading import Thread

    data = _relay(c, key="rr3b", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]
    _claim_step(run_id, 0)

    def interleave():
        time.sleep(0.3)
        with storage.connect() as conn:
            conn.execute(
                "UPDATE group_collab_steps SET status='dispatched', "
                "task_id=?, dispatch_claimed_at=NULL "
                "WHERE run_id=? AND step_index=0", (t0, run_id))
            conn.execute(
                "UPDATE group_collab_steps SET status='dispatching', "
                "task_id=NULL, dispatch_claimed_at=? "
                "WHERE run_id=? AND step_index=1",
                (storage.now_iso(), run_id))
        time.sleep(0.4)
        _bind_step(run_id, 1, t0)

    th = Thread(target=interleave)
    th.start()
    r = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
              headers=ADMIN)
    r.raise_for_status()
    steps = r.json()["steps"]
    assert steps[0]["task_id"] == t0
    assert steps[1]["status"] == "dispatched"
    assert steps[1]["task_id"] == t0
    th.join()


def test_b11r3_released_then_reclaimed_after_settle(client, monkeypatch):
    # Released-then-reclaimed shape: recovery releases the claim
    # (settle round one ends clean), then a redispatch re-claims the
    # same step inside the re-read window. Injected at the settle
    # boundary so the interleave is deterministic, not timed.
    c = client
    import time
    from threading import Thread
    from app import group_collab

    data = _relay(c, key="rr3c", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]
    _claim_step(run_id, 1)

    def release():
        time.sleep(0.2)
        _set_step(run_id, 1, "pending", task_id=None, stamp=None)

    original = group_collab._await_dispatch_settle
    injected = []

    def settle_then_reclaim(rid, indexes, deadline=None):
        ok = original(rid, indexes, deadline=deadline)
        if ok and not injected:
            injected.append(True)
            _claim_step(run_id, 1)
            Thread(target=lambda: (time.sleep(0.4),
                                   _bind_step(run_id, 1, t0))).start()
        return ok

    monkeypatch.setattr(
        group_collab, "_await_dispatch_settle", settle_then_reclaim)
    th = Thread(target=release)
    th.start()
    r = c.get(f"/group-chats/{c.chat_id}/collab-runs/{run_id}",
              headers=ADMIN)
    r.raise_for_status()
    steps = r.json()["steps"]
    assert injected, "settle boundary was never reached"
    assert steps[1]["status"] == "dispatched"
    assert steps[1]["task_id"] == t0
    th.join()


def test_b12_stale_claim_recovery_surfaces(client):
    c = client
    from datetime import datetime, timedelta, timezone
    from app import group_collab, orchestration

    data = _relay(c, key="rb12", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    chat_id = c.chat_id
    step_key = group_collab._step_key(chat_id, "rb12", 1)
    task = orchestration.create_task(
        "tenant-a", "g2", "b12 task", client_idempotency_key=step_key
    )
    created = task["task_id"]

    stale = (
        datetime.now(timezone.utc) - timedelta(seconds=3600)
    ).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_steps SET status='dispatching', "
            "dispatch_claimed_at=? WHERE run_id=? AND step_index=1",
            (stale, run_id),
        )
        conn.execute(
            "DELETE FROM group_chat_tasks WHERE task_id=?", (created,)
        )

    r = c.get(f"/group-chats/{chat_id}/collab-runs/{run_id}", headers=ADMIN)
    r.raise_for_status()
    steps = r.json()["steps"]
    assert steps[1]["task_id"] == created
    assert steps[1]["status"] == "dispatched"

    with storage.connect() as conn:
        rows = conn.execute(
            "SELECT task_id FROM group_chat_tasks WHERE task_id=?",
            (created,),
        ).fetchall()
    assert len(rows) == 1

    rs = c.get(f"/group-chats/{chat_id}/room-strip", headers=ADMIN)
    rs.raise_for_status()
    members = rs.json()["members"]
    g2 = [m for m in members if m["agent_id"] == "g2"][0]
    assert created in g2["open_task_ids"]

    r2 = c.get(f"/group-chats/{chat_id}/collab-runs/{run_id}", headers=ADMIN)
    r2.raise_for_status()
    assert r2.json()["steps"][1]["task_id"] == created
    with storage.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM group_chat_tasks WHERE task_id=?",
            (created,),
        ).fetchone()[0]
    assert n == 1


def test_b12_dispatched_unmapped_repaired(client):
    c = client
    data = _relay(c, key="r1", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]

    with storage.connect() as conn:
        conn.execute("DELETE FROM group_chat_tasks WHERE task_id=?", (t0,))

    r = c.get(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}", headers=ADMIN
    )
    r.raise_for_status()

    with storage.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM group_chat_tasks WHERE task_id=?", (t0,)
        ).fetchone()[0]
    assert n == 1


def test_b13_finalize_loser_does_not_kill_bound_task(client):
    c = client
    from app import group_collab

    data = _relay(c, key="r1", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    t0 = data["steps"][0]["task_id"]
    role0 = data["steps"][0]["role"]

    ok = group_collab._finalize_and_surface(
        "tenant-a",
        {"chat_id": c.chat_id, "name": "room"},
        {
            "run_id": run_id,
            "chat_id": c.chat_id,
            "mode": "relay",
            "goal": "g",
            "client_idempotency_key": "r1",
        },
        {"step_index": 0, "agent_id": "g1", "role": role0},
        t0,
        {"tenant_id": "tenant-a", "agent_id": None, "role": "tenant"},
        [],
    )
    assert ok is True

    with storage.connect() as conn:
        status = conn.execute(
            "SELECT status FROM tasks WHERE task_id=?", (t0,)
        ).fetchone()[0]
    assert status != "cancelled"


def test_b14_crash_then_stop_disposes_task(client):
    c = client
    from datetime import datetime, timezone
    from app import group_collab, orchestration

    data = _relay(c, key="rb14", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    chat_id = c.chat_id
    step_key = group_collab._step_key(chat_id, "rb14", 1)
    task = orchestration.create_task(
        "tenant-a", "g2", "b14 task", client_idempotency_key=step_key
    )
    created = task["task_id"]

    now = datetime.now(timezone.utc).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_steps SET status='dispatching', "
            "dispatch_claimed_at=? WHERE run_id=? AND step_index=1",
            (now, run_id),
        )

    r = c.post(
        f"/group-chats/{chat_id}/collab-runs/{run_id}/stop", headers=ADMIN
    )
    assert r.status_code == 200
    assert r.json()["status"] == "stopped"

    with storage.connect() as conn:
        tstatus = conn.execute(
            "SELECT status FROM tasks WHERE task_id=?", (created,)
        ).fetchone()[0]
    assert tstatus == "cancelled"

    rr = c.get(f"/group-chats/{chat_id}/collab-runs/{run_id}", headers=ADMIN)
    rr.raise_for_status()
    step1 = rr.json()["steps"][1]
    assert step1["status"] == "cancelled"
    assert step1["task_id"] is None


def test_b14_cancelled_marker_recovery_disposes(client):
    c = client
    from datetime import datetime, timedelta, timezone
    from app import group_collab, orchestration

    data = _relay(c, key="rb14b", chain=("g1", "g2")).json()
    run_id = data["run_id"]
    chat_id = c.chat_id
    step_key = group_collab._step_key(chat_id, "rb14b", 1)
    task = orchestration.create_task(
        "tenant-a", "g2", "b14b task", client_idempotency_key=step_key
    )
    created = task["task_id"]

    stale = (
        datetime.now(timezone.utc) - timedelta(seconds=3600)
    ).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_steps SET status='cancelled', "
            "dispatch_claimed_at=? WHERE run_id=? AND step_index=1",
            (stale, run_id),
        )

    r = c.get(f"/group-chats/{chat_id}/collab-runs/{run_id}", headers=ADMIN)
    r.raise_for_status()

    with storage.connect() as conn:
        tstatus = conn.execute(
            "SELECT status FROM tasks WHERE task_id=?", (created,)
        ).fetchone()[0]
        stamp = conn.execute(
            "SELECT dispatch_claimed_at FROM group_collab_steps "
            "WHERE run_id=? AND step_index=1",
            (run_id,),
        ).fetchone()[0]
    assert tstatus == "cancelled"
    assert stamp is None


def test_b11_future_stamp_is_stale(client):
    c = client
    from datetime import datetime, timedelta, timezone

    data = _relay(c, key="rfut", chain=("g1", "g2")).json()
    run_id = data["run_id"]

    future = (
        datetime.now(timezone.utc) + timedelta(seconds=3600)
    ).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_collab_steps SET status='dispatching', "
            "dispatch_claimed_at=? WHERE run_id=? AND step_index=1",
            (future, run_id),
        )

    r = c.get(
        f"/group-chats/{c.chat_id}/collab-runs/{run_id}", headers=ADMIN
    )
    r.raise_for_status()
    step1 = r.json()["steps"][1]
    assert step1["status"] == "pending"
    assert step1["task_id"] is None
