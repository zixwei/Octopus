"""Q2 (P1-1b) helper + #qsbm6z dispatch policy.

The can_delegate_task whitelist helper keeps its fail-closed semantics
(unit tests below), but since #qsbm6z (owner order 2026-12-15) it no
longer gates same-tenant dispatch: same-tenant agents dispatch by
default, gated by the owner's can_dispatch switch. Route tests assert
the new policy; denial coverage lives in
tests/test_qsbm6z_agent_dispatch.py.

Run: python -m pytest tests/test_p11_task_delegation.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map

os.environ["AI_FLEET_DB"] = "sqlite:////tmp/ai_fleet_p11_delegation.db"

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-agent-1": {"agent_id": "agent-1", "tenant_id": "tenant-a"},
    "key-agent-2": {"agent_id": "agent-2", "tenant_id": "tenant-a"},
    "key-agent-3": {"agent_id": "agent-3", "tenant_id": "tenant-a"},
}
OPERATOR_KEY = "op-key-0123456789abcdef-xyz"
OP = {"X-API-Key": OPERATOR_KEY}
HEADERS_A = {"X-API-Key": "key-a"}
HEADERS_B = {"X-API-Key": "key-b"}
HEADERS_AGENT_1 = {"X-API-Key": "key-agent-1"}
HEADERS_AGENT_2 = {"X-API-Key": "key-agent-2"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "p11_delegation.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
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
    assert admit_agent(client, headers["X-API-Key"], agent_id, account_ref=f"test-subscription-{agent_id}")["status"] == "Active"


def _setup_agents(client):
    _make_agent(client, "agent-1")
    _make_agent(client, "agent-2")
    _make_agent(client, "agent-3")


def _create(client, assignee, headers):
    return client.post("/tasks", json={"agent_id": assignee, "title": "p11"}, headers=headers)


class TestCanDelegateTaskHelper:
    def test_allowed_pair(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-2") is True

    def test_pair_not_in_whitelist_denied(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-3") is False

    def test_self_assignment_denied_when_not_listed(self, monkeypatch):
        # Owner decision: "self -> self" is NOT implicitly allowed.
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-1") is False

    def test_self_assignment_allowed_when_explicitly_listed(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-1"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-1") is True

    def test_creator_absent_denied(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-9", "agent-2") is False

    def test_no_config_denies_everything(self, monkeypatch):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-2") is False
        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-1") is False

    def test_other_tenant_unaffected(self, monkeypatch):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-b", "agent-1", "agent-2") is False

    def test_malformed_json_denies(self, monkeypatch):
        monkeypatch.setenv("AI_FLEET_TASK_DELEGATION", "{not json")
        from app import orchestration

        assert orchestration.can_delegate_task("tenant-a", "agent-1", "agent-2") is False


class TestCreateTaskEndpoint:
    def test_agent_allowed_when_pair_whitelisted(self, monkeypatch, client):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        _setup_agents(client)
        r = _create(client, "agent-2", HEADERS_AGENT_1)
        assert r.status_code == 200, r.text

    def test_agent_allowed_same_tenant_without_whitelist(self, monkeypatch, client):
        # #qsbm6z: whitelist absence no longer denies same-tenant pairs.
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        _setup_agents(client)
        r = _create(client, "agent-3", HEADERS_AGENT_1)
        assert r.status_code == 200, r.text

    def test_agent_allowed_when_no_config(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        _setup_agents(client)
        r = _create(client, "agent-1", HEADERS_AGENT_1)
        assert r.status_code == 200, r.text

    def test_tenant_key_not_subject_to_whitelist(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        _setup_agents(client)
        r = _create(client, "agent-1", HEADERS_A)
        assert r.status_code == 200, r.text

    def test_operator_key_not_subject_to_delegation_whitelist(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        _setup_agents(client)
        r = _create(client, "agent-2", OP)
        assert r.status_code == 200, r.text
        assert r.json()["agent_id"] == "agent-2"

    def test_operator_create_lands_in_assignee_tenant(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        _make_agent(client, "agent-b1", HEADERS_B)
        r = _create(client, "agent-b1", OP)
        assert r.status_code == 200, r.text
        assert r.json()["agent_id"] == "agent-b1"
        assert r.json()["tenant_id"] == "tenant-b"

    def test_operator_bypasses_explicit_deny_whitelist(self, monkeypatch, client):
        monkeypatch.setenv(
            "AI_FLEET_TASK_DELEGATION",
            json.dumps({"tenant-a": {"agent-1": ["agent-2"]}}),
        )
        _setup_agents(client)
        r = _create(client, "agent-3", HEADERS_AGENT_1)
        assert r.status_code == 200, r.text  # #qsbm6z same-tenant open
        r = _create(client, "agent-3", OP)
        assert r.status_code == 200, r.text
        assert r.json()["agent_id"] == "agent-3"

    def test_operator_create_unknown_agent_400(self, monkeypatch, client):
        monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)
        r = _create(client, "agent-nope", OP)
        assert r.status_code == 400, r.text

    def test_bad_key_counted_once_in_client_realm(self, monkeypatch, client):
        # A bad key presented to the operator-capable endpoint is counted
        # once, in the shared "client" realm: 3 failures do not trip the
        # 5-failure backoff, and once tripped the same key is backed off
        # on the plain require_api_key endpoint too.
        bad = {"X-API-Key": "wrong-key-guess-0001"}
        for _ in range(5):
            r = client.post(
                "/tasks", json={"agent_id": "agent-1", "title": "x"}, headers=bad
            )
            assert r.status_code == 401, r.text
        r = client.post(
            "/tasks", json={"agent_id": "agent-1", "title": "x"}, headers=bad
        )
        assert r.status_code == 429, r.text
        r = client.get("/tasks", headers=bad)
        assert r.status_code == 429, r.text

    def test_denial_recorded_in_audit(self, monkeypatch, client):
        # #qsbm6z: denial now comes from can_dispatch being off.
        _setup_agents(client)
        r = client.patch("/agents/agent-1", headers=HEADERS_A,
                         json={"can_dispatch": False})
        assert r.status_code == 200, r.text
        r = _create(client, "agent-3", HEADERS_AGENT_1)
        assert r.status_code == 403, r.text
        assert "can_dispatch" in r.json()["detail"]
        r = client.get("/audit", headers=HEADERS_A)
        assert r.status_code == 200, r.text
        denied = [e for e in r.json() if e.get("action") == "request.denied"]
        assert denied, "no request.denied audit entry"
        detail = denied[0]["detail"]  # list_audit is newest first
        assert detail["status"] == 403
        assert "agent-3" in detail["reason"]
        assert detail["principal"]["kind"] == "agent"
        assert detail["principal"]["agent_id"] == "agent-1"
