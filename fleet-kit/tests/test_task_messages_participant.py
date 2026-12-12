"""GET /tasks/{id}/messages participant check (#99 review, TG #619).

Real TestClient, three connect-code agents A/B/C in one tenant: A DMs B
(>80 chars), B replies. A (creator) and B (assignee) read the full
thread; C (same tenant, not a participant) gets 403 with no message
text; the tenant key still reads everything. The same holds after the
task completes, and the error paths (unknown task, cross-tenant,
no key) stay 404/404/401.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "participant.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT = {"X-API-Key": "key-a"}
TENANT_B = {"X-API-Key": "key-b"}


def _connect(client, agent_id, tenant=TENANT):
    code = client.post("/connect-codes", headers=tenant, json={
        "agent_id": agent_id, "name": agent_id, "vendor": "Muse",
    }).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    return {"X-API-Key": resp.json()["agent_key"]}


def _texts(resp):
    return [m["payload"]["text"] for m in resp.json()
            if isinstance(m.get("payload"), dict) and "text" in m["payload"]]


@pytest.fixture
def thread(client):
    ha = _connect(client, "agent-a")
    hb = _connect(client, "agent-b")
    hc = _connect(client, "agent-c")
    long_dm = "please review the full plan: " + "x" * 120
    long_reply = "reviewed, here is the whole answer: " + "y" * 120
    task = client.post("/tasks", headers=ha, json={
        "agent_id": "agent-b", "title": long_dm[:80], "body": long_dm,
        "client_idempotency_key": "dm-abc-1"})
    assert task.status_code == 200, task.text
    tid = task.json()["task_id"]
    reply = client.post(f"/tasks/{tid}/messages", headers=hb, json={
        "sender_agent_id": "agent-b", "recipient_agent_id": "agent-a",
        "event_type": "task.message", "payload": {"text": long_reply},
        "idempotency_key": "reply-abc-1"})
    assert reply.status_code == 200, reply.text
    return tid, ha, hb, hc, long_dm, long_reply


def test_participants_read_full_thread_nonparticipant_403(client, thread):
    tid, ha, hb, hc, long_dm, long_reply = thread
    for headers in (ha, hb, TENANT):
        resp = client.get(f"/tasks/{tid}/messages", headers=headers)
        assert resp.status_code == 200, resp.text
        assert _texts(resp) == [long_dm, long_reply]
    denied = client.get(f"/tasks/{tid}/messages", headers=hc)
    assert denied.status_code == 403, denied.text
    assert long_dm not in denied.text and long_reply not in denied.text


def test_completed_task_messages_still_participant_only(client, thread):
    tid, ha, hb, hc, long_dm, long_reply = thread
    for status in ("working", "completed"):
        resp = client.post(f"/tasks/{tid}/status", headers=hb,
                           json={"status": status})
        assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
    for headers in (ha, hb):
        resp = client.get(f"/tasks/{tid}/messages", headers=headers)
        assert resp.status_code == 200, resp.text
        assert _texts(resp) == [long_dm, long_reply]
    assert client.get(f"/tasks/{tid}/messages",
                      headers=hc).status_code == 403


def test_messages_error_paths(client, thread):
    tid, ha, hb, hc, long_dm, long_reply = thread
    # Unknown task: 404 for participant and non-participant alike.
    assert client.get("/tasks/no-such-task/messages",
                      headers=ha).status_code == 404
    assert client.get("/tasks/no-such-task/messages",
                      headers=hc).status_code == 404
    # Cross-tenant agent: 404, existence not leaked.
    hd = _connect(client, "agent-d", tenant=TENANT_B)
    denied = client.get(f"/tasks/{tid}/messages", headers=hd)
    assert denied.status_code == 404, denied.text
    assert long_dm not in denied.text
    # No credential at all: 401.
    assert client.get(f"/tasks/{tid}/messages").status_code == 401
