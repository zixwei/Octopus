"""#k0v13z async dispatch (whitepaper v1.1 §7.3) -- Hub-side acceptance.

Covers design §5.1 D1-D10, D13, D14 against the in-process app (TestClient).
D11/D12 are source-level checks on mcp_server.py and the two clients and
are covered by test_d11_* below for the MCP facade only; the clients and
the end-to-end run (§5.2) need a real Hub + real clients.

Run:  python -m pytest tests/test_k0v13z_async_dispatch.py -q
"""
import json
import os
import pathlib
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-orch": {"agent_id": "orch", "tenant_id": "tenant-a"},
    "key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
    "key-other": {"agent_id": "other", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
ORCH = {"X-API-Key": "key-orch"}
WORKER = {"X-API-Key": "key-worker"}
OTHER = {"X-API-Key": "key-other"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "k0v13z.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({"tenant-a": {"orch": ["worker-a", "other"]}}),
    )
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("orch", "worker-a", "other"):
        r = c.post(
            "/agents",
            json={"agent_id": agent_id, "name": agent_id, "endpoint": f"http://{agent_id}"},
            headers=ADMIN,
        )
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"k0v13z-{agent_id}")
    r = c.post(
        "/agents",
        json={"agent_id": "worker-b", "name": "worker-b", "endpoint": "http://worker-b"},
        headers=ADMIN_B,
    )
    assert r.status_code == 200, r.text
    admit_agent(c, "key-b", "worker-b", account_ref="k0v13z-worker-b")
    return c


def _dispatch(client, headers=ORCH, **extra):
    body = {"agent_id": "worker-a", "title": "dispatch"}
    body.update(extra)
    return client.post("/tasks", json=body, headers=headers)


def _events(client, task_id=None, since=0, headers=ADMIN):
    params = {"since": since, "limit": 500}
    if task_id:
        params["tasks"] = task_id
    r = client.get("/events", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["events"]


def _messages(client, task_id):
    r = client.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _status(client, task_id, status, headers=WORKER, reason=None):
    body = {"status": status}
    if reason is not None:
        body["reason"] = reason
    return client.post(f"/tasks/{task_id}/status", json=body, headers=headers)


def _reply(client, task_id, text):
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={"sender_agent_id": "worker-a", "recipient_agent_id": "orch",
              "event_type": "reply", "payload": {"text": text}},
        headers=WORKER,
    )
    assert r.status_code == 200, r.text
    return r.json()["message"]


def test_d1_dispatch_returns_immediately_as_submitted(client):
    t0 = time.perf_counter()
    r = _dispatch(client, body="do it", client_idempotency_key="d1-key")
    elapsed = time.perf_counter() - t0
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["status"] == "submitted"
    assert task["task_id"] and task["trace_id"]
    # Recorded, not thresholded (§9.3): print for the acceptance log.
    print(f"D1 POST /tasks elapsed: {elapsed * 1000:.1f} ms")


def test_d2_dispatcher_can_dispatch_again_without_waiting(client):
    a = _dispatch(client, agent_id="worker-a", title="A").json()
    b = _dispatch(client, agent_id="other", title="B")
    assert b.status_code == 200, b.text
    b = b.json()
    assert client.get(f"/tasks/{a['task_id']}", headers=ADMIN).json()["status"] == "submitted"
    assert a["trace_id"] != b["trace_id"]


def test_d3_completion_push_carries_report_message_id(client):
    task = _dispatch(client).json()
    tid = task["task_id"]
    assert _status(client, tid, "working").status_code == 200
    report = _reply(client, tid, "result")
    assert _status(client, tid, "completed").status_code == 200
    done = [e for e in _events(client, tid)
            if e["event_type"] == "task.status.changed"
            and e["envelope"]["payload"]["to"] == "completed"]
    assert len(done) == 1
    assert done[0]["envelope"]["payload"]["report_message_id"] == report["message_id"]


def test_d3_session_end_push_carries_report_message_id(client):
    tid = _dispatch(client).json()["task_id"]
    assert client.post(f"/tasks/{tid}/session/started", headers=WORKER).status_code == 200
    report = _reply(client, tid, "result")
    r = client.post(f"/tasks/{tid}/session/ended", json={"outcome": "normal"}, headers=WORKER)
    assert r.status_code == 200, r.text
    done = [e for e in _events(client, tid)
            if e["event_type"] == "task.status.changed"
            and e["envelope"]["payload"]["to"] == "completed"]
    assert len(done) == 1
    assert done[0]["envelope"]["payload"]["report_message_id"] == report["message_id"]


def test_d3_completed_without_messages_omits_report_field(client):
    tid = _dispatch(client).json()["task_id"]
    assert _status(client, tid, "working").status_code == 200
    assert _status(client, tid, "completed").status_code == 200
    done = [e for e in _events(client, tid)
            if e["event_type"] == "task.status.changed"
            and e["envelope"]["payload"]["to"] == "completed"]
    assert "report_message_id" not in done[0]["envelope"]["payload"]


def test_d4_failure_push_carries_reason(client):
    tid = _dispatch(client).json()["task_id"]
    assert _status(client, tid, "working").status_code == 200
    r = _status(client, tid, "failed", reason="downstream timeout")
    assert r.status_code == 200, r.text
    assert r.json()["failure_reason"] == "downstream timeout"
    failed = [e for e in _events(client, tid)
              if e["event_type"] == "task.status.changed"
              and e["envelope"]["payload"]["to"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["envelope"]["payload"]["reason"] == "downstream timeout"
    working = [e for e in _events(client, tid)
               if e["event_type"] == "task.status.changed"
               and e["envelope"]["payload"]["to"] == "working"]
    assert "reason" not in working[0]["envelope"]["payload"]


def test_d5_progress_message_push_matches_stored_envelope(client):
    tid = _dispatch(client).json()["task_id"]
    msg = _reply(client, tid, "progress")
    pushed = [e for e in _events(client, tid) if e["event_type"] == "task.message"]
    assert len(pushed) == 1
    stored = [m for m in _messages(client, tid) if m["message_id"] == msg["message_id"]][0]
    for field in ("message_id", "task_id", "sender_agent_id", "event_type", "payload", "trace_id"):
        assert pushed[0]["envelope"][field] == stored[field]


def test_d6_body_lands_atomically_with_task_created_first(client):
    r = _dispatch(client, body="the body", client_idempotency_key="d6")
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    bodies = [m for m in _messages(client, tid) if m["event_type"] == "task.body"]
    assert len(bodies) == 1
    assert bodies[0]["payload"] == {"text": "the body"}
    assert bodies[0]["sender_agent_id"] == "orch"
    evs = _events(client, tid)
    kinds = [e["event_type"] for e in evs]
    assert kinds.count("task.created") == 1 and kinds.count("task.message") == 1
    assert kinds.index("task.created") < kinds.index("task.message")


def test_d6_tenant_key_body_sender_is_console_without_send_as(client, monkeypatch):
    # The inline body does not go through the send-as whitelist.
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS", json.dumps({}))
    r = _dispatch(client, headers=ADMIN, body="from console")
    assert r.status_code == 200, r.text
    bodies = [m for m in _messages(client, r.json()["task_id"]) if m["event_type"] == "task.body"]
    assert len(bodies) == 1 and bodies[0]["sender_agent_id"] == "console"


def test_d6_failed_body_write_rolls_back_the_task(client, monkeypatch):
    from app import storage as db

    before = len(client.get("/tasks", headers=ADMIN).json())

    def boom(conn, envelope):
        raise RuntimeError("simulated body write failure")

    # NOTE (xuse verification fix): monkeypatch.undo() here would also undo
    # the fresh_db fixture's setenv (same monkeypatch instance), so the
    # follow-up GET /tasks would 401. Scope the stub with patch.object.
    from unittest.mock import patch

    with patch.object(db, "_insert_message_row", boom):
        with pytest.raises(RuntimeError):
            _dispatch(client, body="x", client_idempotency_key="d6-rollback")
    assert len(client.get("/tasks", headers=ADMIN).json()) == before
    assert db.get_dispatch_task_id("tenant-a", "d6-rollback") is None


def test_d7_retry_with_same_key_returns_same_task(client):
    first = _dispatch(client, body="once", client_idempotency_key="d7")
    second = _dispatch(client, body="once", client_idempotency_key="d7")
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["task_id"] == second.json()["task_id"]
    assert first.json()["stored"] is True
    assert second.json()["stored"] is False
    tid = first.json()["task_id"]
    tasks = [t for t in client.get("/tasks", headers=ADMIN).json() if t["title"] == "dispatch"]
    assert len(tasks) == 1
    assert len([m for m in _messages(client, tid) if m["event_type"] == "task.body"]) == 1
    assert [e["event_type"] for e in _events(client, tid)].count("task.created") == 1


def test_d8_same_key_in_another_tenant_is_a_new_task(client):
    a = _dispatch(client, headers=ADMIN, client_idempotency_key="shared-key")
    assert a.status_code == 200, a.text
    b = _dispatch(client, headers=ADMIN_B, agent_id="worker-b",
                  client_idempotency_key="shared-key")
    assert b.status_code == 200, b.text
    assert b.json()["task_id"] != a.json()["task_id"]
    assert b.json()["stored"] is True
    assert all(e["envelope"]["tenant_id"] == "tenant-b" for e in _events(client, headers=ADMIN_B))
    assert all(e["envelope"]["tenant_id"] == "tenant-a" for e in _events(client, headers=ADMIN))


def test_d9_completion_while_disconnected_is_caught_up_once(client):
    tid = _dispatch(client).json()["task_id"]
    cursor = client.get("/events", params={"since": 0, "limit": 500}, headers=ADMIN).json()["latest_seq"]
    assert _status(client, tid, "working").status_code == 200
    report = _reply(client, tid, "done")
    assert _status(client, tid, "completed").status_code == 200
    caught = _events(client, tid, since=cursor)
    done = [e for e in caught if e["event_type"] == "task.status.changed"
            and e["envelope"]["payload"]["to"] == "completed"]
    assert len(done) == 1
    assert done[0]["envelope"]["payload"]["report_message_id"] == report["message_id"]
    keys = [e["envelope"]["idempotency_key"] for e in caught]
    assert len(keys) == len(set(keys))


def test_d10_redispatch_reuses_task_and_old_key_returns_original(client):
    # Default chosen per design §2.6: the SAME task goes failed -> submitted.
    first = _dispatch(client, client_idempotency_key="d10-old").json()
    tid = first["task_id"]
    assert _status(client, tid, "working").status_code == 200
    assert _status(client, tid, "failed", reason="broken").status_code == 200
    r = _status(client, tid, "submitted")
    assert r.status_code == 200, r.text
    assert r.json()["attempt_count"] == 1
    assert r.json()["failure_reason"] is None
    again = _dispatch(client, client_idempotency_key="d10-old").json()
    assert again["task_id"] == tid and again["stored"] is False
    assert again["status"] == "submitted"


def test_d13_legacy_two_step_dispatch_unchanged(client):
    r = _dispatch(client, headers=ADMIN)
    assert r.status_code == 200, r.text
    task = r.json()
    assert "stored" not in task
    m = client.post(
        f"/tasks/{task['task_id']}/messages",
        json={"sender_agent_id": "orch", "event_type": "task.body", "payload": {"text": "b"}},
        headers=ADMIN,
    )
    assert m.status_code == 200, m.text
    assert len(_messages(client, task["task_id"])) == 1


def _row_counts():
    from app import storage as db

    with db.connect() as conn:
        return tuple(
            conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("tasks", "messages", "hub_events", "task_dispatch_keys")
        )


def test_d14_delegation_gate_not_bypassed(client, monkeypatch):
    # #qsbm6z: the dispatch gate is can_dispatch now, not the whitelist.
    r = client.patch("/agents/orch", headers=ADMIN,
                     json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    before = _row_counts()
    r = _dispatch(client, body="x", client_idempotency_key="d14-deleg")
    assert r.status_code == 403
    assert _row_counts() == before


def test_d14_delegation_gate_checked_before_key_lookup(client, monkeypatch):
    ok = _dispatch(client, client_idempotency_key="d14-replay")
    assert ok.status_code == 200
    r = client.patch("/agents/orch", headers=ADMIN,
                     json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    r = _dispatch(client, client_idempotency_key="d14-replay")
    assert r.status_code == 403


def test_d14_budget_gate_not_bypassed(client):
    from app import budgets as budget_service

    # Force the refusal path (budget limits themselves are covered by
    # test_t10_budget); the point here is "no side effect on refusal".
    orig = budget_service.is_allowed
    budget_service.is_allowed = lambda *a, **k: False
    try:
        before = _row_counts()
        r = _dispatch(client, body="x", client_idempotency_key="d14-budget")
        assert r.status_code == 403
        assert r.json()["detail"] == "budget_exceeded"
        after = _row_counts()
        # PR #51 P2-1: the pause record the refusal already writes is now
        # also projected as one budget.pause hub event, so hub_events grows
        # by exactly 1. The gate itself is unchanged: no task, no message,
        # no dispatch key.
        assert after[:2] == before[:2] and after[3] == before[3]
        assert after[2] == before[2] + 1
        from app import storage as db

        with db.connect() as conn:
            row = conn.execute(
                "SELECT event_type, task_id FROM hub_events ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        assert row[0] == "budget.pause"
        assert row[1] == "budget:tenant-a"
    finally:
        budget_service.is_allowed = orig


def test_d11_mcp_facade_does_not_poll():
    src = (pathlib.Path(__file__).resolve().parent.parent / "mcp_server.py").read_text()
    assert "short poll" not in src
    assert "def wait" not in src and "wait_for_completion" not in src
    body = src.split("def get_events", 1)[1].split("@mcp.", 1)[0]
    assert "while " not in body and "for " not in body.split('"""', 2)[2]
    assert "sleep" not in body
