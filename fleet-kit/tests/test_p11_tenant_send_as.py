"""Q1 (P1-1a): a tenant key may only send as an agent listed in
AI_FLEET_TENANT_SEND_AS for its tenant.

Fail-closed: a tenant absent from the map, or no map at all, means the
tenant key may send as no agent. Agent credentials are unchanged (send as
self only). Operator credentials are not restricted.

Run: python -m pytest tests/test_p11_tenant_send_as.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

os.environ["AI_FLEET_DB"] = "sqlite:////tmp/ai_fleet_p11_send_as.db"

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-agent-1": {"agent_id": "agent-1", "tenant_id": "tenant-a"},
    "key-agent-2": {"agent_id": "agent-2", "tenant_id": "tenant-a"},
    "key-agent-3": {"agent_id": "agent-3", "tenant_id": "tenant-a"},
}
HEADERS_A = {"X-API-Key": "key-a"}
HEADERS_AGENT_1 = {"X-API-Key": "key-agent-1"}
HEADERS_AGENT_2 = {"X-API-Key": "key-agent-2"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "p11_send_as.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    return TestClient(app)


def _make_agent(client, agent_id, headers=HEADERS_A):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id, "endpoint": f"http://{agent_id}.local"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/agents/{agent_id}/approve", headers=headers)
    assert r.json()["status"] == "Active"


def _setup_task(client, assignee="agent-2"):
    _make_agent(client, "agent-1")
    _make_agent(client, "agent-2")
    _make_agent(client, "agent-3")
    r = client.post("/tasks", json={"agent_id": assignee, "title": "p11"}, headers=HEADERS_A)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _send(client, task_id, sender, recipient, headers):
    return client.post(
        f"/tasks/{task_id}/messages",
        json={"sender_agent_id": sender, "recipient_agent_id": recipient,
              "event_type": "note", "payload": {}},
        headers=headers,
    )


class TestCanSendAsHelper:
    def test_allowed(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1", "agent-2"]})
        )
        from app import orchestration

        assert orchestration.can_send_as("tenant-a", "agent-1") is True

    def test_agent_not_in_list_denied(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1"]})
        )
        from app import orchestration

        assert orchestration.can_send_as("tenant-a", "agent-9") is False

    def test_tenant_absent_denies_all(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1"]})
        )
        from app import orchestration

        assert orchestration.can_send_as("tenant-b", "agent-1") is False

    def test_no_config_denies_everything(self, monkeypatch):
        monkeypatch.delenv("AI_FLEET_TENANT_SEND_AS", raising=False)
        from app import orchestration

        assert orchestration.can_send_as("tenant-a", "agent-1") is False

    def test_malformed_json_denies(self, monkeypatch):
        monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS", "{not json")
        from app import orchestration

        assert orchestration.can_send_as("tenant-a", "agent-1") is False


class TestSendMessageEndpoint:
    def test_tenant_allowed_when_sender_whitelisted(self, monkeypatch, client):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1"]})
        )
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-1", "agent-2", HEADERS_A)
        assert r.status_code == 200, r.text

    def test_tenant_denied_when_sender_not_whitelisted(self, monkeypatch, client):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1"]})
        )
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-3", "agent-2", HEADERS_A)
        assert r.status_code == 403, r.text

    def test_tenant_denied_when_no_config(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TENANT_SEND_AS", raising=False)
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-1", "agent-2", HEADERS_A)
        assert r.status_code == 403, r.text

    def test_agent_self_send_unchanged(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TENANT_SEND_AS", raising=False)
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-1", "agent-2", HEADERS_AGENT_1)
        assert r.status_code == 200, r.text

    def test_agent_cannot_impersonate_other_unchanged(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TENANT_SEND_AS", raising=False)
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-2", "agent-1", HEADERS_AGENT_1)
        assert r.status_code == 403, r.text

    def test_send_as_recorded_in_audit(self, monkeypatch, client):
        monkeypatch.setenv(
            "AI_FLEET_TENANT_SEND_AS", json.dumps({"tenant-a": ["agent-1"]})
        )
        task_id = _setup_task(client)
        r = _send(client, task_id, "agent-1", "agent-2", HEADERS_A)
        assert r.status_code == 200, r.text
        # The message.send audit entry names who sent as whom.
        r = client.get("/audit", headers=HEADERS_A)
        assert r.status_code == 200, r.text
        sends = [e for e in r.json() if e.get("action") == "message.send"]
        assert sends, "no message.send audit entry"
        detail = sends[0]["detail"]  # list_audit is newest first
        assert detail["principal"]["kind"] == "tenant"
        assert detail["send_as_sender_agent_id"] == "agent-1"
        assert detail["sender_agent_id"] == "agent-1"
