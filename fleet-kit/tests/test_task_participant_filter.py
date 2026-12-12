"""Task participant isolation (#qela9z + #axb1ea).

Real TestClient, three connect-code agents A/B/C in one tenant: A DMs B.
A (creator) and B (assignee) list and read the task; C (same tenant,
not a participant) does not see it in GET /tasks, gets 404 on the
detail and on correlation (no title/status/count leak) and 403
posting a message. The tenant key still
sees everything. A message-only participant (recipient of a message on
a task they neither created nor are assigned) also sees the task.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "participant-filter.db"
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


def _connect(client, agent_id):
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": agent_id, "name": agent_id, "vendor": "Muse",
    }).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    return {"X-API-Key": resp.json()["agent_key"]}


@pytest.fixture
def thread(client):
    ha = _connect(client, "agent-a")
    hb = _connect(client, "agent-b")
    hc = _connect(client, "agent-c")
    secret_title = "confidential plan " + "x" * 60
    task = client.post("/tasks", headers=ha, json={
        "agent_id": "agent-b", "title": secret_title[:80],
        "body": secret_title, "client_idempotency_key": "dm-filter-1"})
    assert task.status_code == 200, task.text
    return task.json()["task_id"], ha, hb, hc, secret_title


def _listed_ids(client, headers):
    resp = client.get("/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    return [t["task_id"] for t in resp.json()]


def test_list_only_participants(client, thread):
    tid, ha, hb, hc, secret = thread
    assert tid in _listed_ids(client, ha)
    assert tid in _listed_ids(client, hb)
    assert tid in _listed_ids(client, TENANT)
    assert tid not in _listed_ids(client, hc)
    listed_c = client.get("/tasks", headers=hc)
    assert secret not in listed_c.text


def test_detail_nonparticipant_404_no_leak(client, thread):
    tid, ha, hb, hc, secret = thread
    for headers in (ha, hb, TENANT):
        resp = client.get(f"/tasks/{tid}", headers=headers)
        assert resp.status_code == 200, resp.text
    denied = client.get(f"/tasks/{tid}", headers=hc)
    assert denied.status_code == 404, denied.text
    assert secret not in denied.text


def test_send_message_nonparticipant_403(client, thread):
    tid, ha, hb, hc, secret = thread
    denied = client.post(f"/tasks/{tid}/messages", headers=hc, json={
        "sender_agent_id": "agent-c", "recipient_agent_id": "agent-b",
        "event_type": "task.message", "payload": {"text": "intruding"},
        "idempotency_key": "intrude-1"})
    assert denied.status_code == 403, denied.text
    # Nothing was stored.
    msgs = client.get(f"/tasks/{tid}/messages", headers=ha).json()
    assert all(m["sender_agent_id"] != "agent-c" for m in msgs)
    # Participants can still post.
    ok = client.post(f"/tasks/{tid}/messages", headers=hb, json={
        "sender_agent_id": "agent-b", "recipient_agent_id": "agent-a",
        "event_type": "task.message", "payload": {"text": "reply"},
        "idempotency_key": "reply-filter-1"})
    assert ok.status_code == 200, ok.text


def test_message_only_participant_sees_task(client, thread):
    tid, ha, hb, hc, secret = thread
    # B messages C on the task: C becomes a message participant.
    sent = client.post(f"/tasks/{tid}/messages", headers=hb, json={
        "sender_agent_id": "agent-b", "recipient_agent_id": "agent-c",
        "event_type": "task.message", "payload": {"text": "looping you in"},
        "idempotency_key": "loop-in-1"})
    assert sent.status_code == 200, sent.text
    assert tid in _listed_ids(client, hc)
    assert client.get(f"/tasks/{tid}", headers=hc).status_code == 200
    ok = client.post(f"/tasks/{tid}/messages", headers=hc, json={
        "sender_agent_id": "agent-c", "recipient_agent_id": "agent-b",
        "event_type": "task.message", "payload": {"text": "thanks"},
        "idempotency_key": "thanks-1"})
    assert ok.status_code == 200, ok.text


def test_correlation_nonparticipant_404_no_status_or_counts(client, thread):
    tid, ha, hb, hc, secret = thread
    for headers in (ha, hb, TENANT):
        resp = client.get(f"/tasks/{tid}/correlation", headers=headers)
        assert resp.status_code == 200, resp.text
        assert "status" in resp.json()
    denied = client.get(f"/tasks/{tid}/correlation", headers=hc)
    assert denied.status_code == 404, denied.text
    for leaked in ("status", "messages_total", "receipts_total", secret):
        assert leaked not in denied.text
