"""Stage 1 capability 1: Agent registration and identity — capability acceptance tests.

End-to-end through the real FastAPI app (TestClient). No new dependencies, no network.
Covers POST /agents, GET /agents, POST /agents/{agent_id}/approve,
POST /agents/{agent_id}/suspend, and the T13 card gating on approve.

Setup mirrors tests/test_t13_agent_card.py (frozen spec): per-test tmp DB via
config.DATABASE_PATH override + db.init_db(); tenant keys via hash_key_map
({plaintext key: tenant} -> {hash: tenant}); limiters reset by conftest.py
autouse fixtures. Does NOT re-test T13 card verification itself, only the
approve gate: a card that exists but is not VERIFIED blocks approval.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "s1c01.db"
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


HEADERS_A = {"X-API-Key": "key-a"}
HEADERS_B = {"X-API-Key": "key-b"}
HEADERS_WRONG = {"X-API-Key": "wrong-key"}


def _register(client, agent_id, headers=HEADERS_A, name=None, endpoint=None,
              capabilities=None):
    """Register an agent, return the raw response."""
    return client.post(
        "/agents",
        json={
            "agent_id": agent_id,
            "name": name or f"{agent_id}-name",
            "endpoint": endpoint or f"https://example.invalid/agents/{agent_id}",
            "capabilities": capabilities if capabilities is not None else ["echo"],
        },
        headers=headers,
    )


def _list_agents(client, headers=HEADERS_A):
    """GET /agents, return the agent list."""
    resp = client.get("/agents", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    if isinstance(data, dict):
        return data.get("agents", data.get("items", []))
    return data


def _find_agent(agents, agent_id):
    for agent in agents:
        if agent.get("agent_id") == agent_id:
            return agent
    return None


def _get_agent(client, agent_id, headers=HEADERS_A):
    return _find_agent(_list_agents(client, headers), agent_id)


def _approve(client, agent_id, headers=HEADERS_A):
    return client.post(f"/agents/{agent_id}/approve", headers=headers)


def _admit(client, agent_id, headers=HEADERS_A):
    """#c98gun: full admission via the 5-step flow (subscription +
    verification + agent.admit confirmation + approve); returns the final
    approve response, like _approve did before subscriptions were required.
    Only the two success tests use this; the 404/403 tests keep _approve."""
    import hashlib

    account_ref_hash = hashlib.sha256(
        f"test-subscription-{agent_id}".encode()
    ).hexdigest()
    r = client.post(
        f"/agents/{agent_id}/subscription",
        json={
            "vendor": "muse",
            "plan_label": "Muse Pro",
            "account_ref_hash": account_ref_hash,
            "reference": "test-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "test",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": agent_id, "reason": "test"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(
        f"/approvals/{approval_id}/approve",
        json={"reason": "test"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return client.post(
        f"/agents/{agent_id}/approve",
        json={"approval_id": approval_id},
        headers=headers,
    )


def _suspend(client, agent_id, headers=HEADERS_A):
    return client.post(f"/agents/{agent_id}/suspend", headers=headers)


def test_register_returns_pending(client):
    agent_id = "test_register_returns_pending-agent-1"
    resp = _register(
        client,
        agent_id,
        name="test_register_returns_pending-name",
        endpoint="https://example.invalid/agents/test_register_returns_pending-agent-1",
        capabilities=["echo", "ping"],
    )
    assert resp.status_code in (200, 201), resp.text
    body = resp.json()
    assert body["agent_id"] == agent_id
    assert body["name"] == "test_register_returns_pending-name"
    assert body["endpoint"] == "https://example.invalid/agents/test_register_returns_pending-agent-1"
    assert body["capabilities"] == ["echo", "ping"]
    assert body["status"] == "Pending"
    if "tenant_id" in body:
        assert body["tenant_id"] == "tenant-a"

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Pending"
    assert stored["capabilities"] == ["echo", "ping"]


def test_register_duplicate_409(client):
    agent_id = "test_register_duplicate_409-agent-1"
    first = _register(client, agent_id)
    assert first.status_code in (200, 201), first.text

    second = _register(client, agent_id)
    assert second.status_code == 409, second.text

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Pending"
    assert len([a for a in _list_agents(client, HEADERS_A)
                if a.get("agent_id") == agent_id]) == 1


def test_list_is_tenant_scoped(client):
    agent_id = "test_list_is_tenant_scoped-agent-1"
    resp = _register(client, agent_id, headers=HEADERS_A)
    assert resp.status_code in (200, 201), resp.text

    assert _find_agent(_list_agents(client, HEADERS_A), agent_id) is not None
    assert _find_agent(_list_agents(client, HEADERS_B), agent_id) is None


def test_approve_pending_to_active(client):
    agent_id = "test_approve_pending_to_active-agent-1"
    resp = _register(client, agent_id)
    assert resp.status_code in (200, 201), resp.text

    approved = _admit(client, agent_id, HEADERS_A)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "Active"
    assert approved.json()["agent_id"] == agent_id

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Active"


def test_approve_missing_404(client):
    agent_id = "test_approve_missing_404-never-registered"
    resp = _approve(client, agent_id, HEADERS_A)
    assert resp.status_code == 404, resp.text


def test_approve_cross_tenant_404(client):
    agent_id = "test_approve_cross_tenant_404-agent-1"
    resp = _register(client, agent_id, headers=HEADERS_A)
    assert resp.status_code in (200, 201), resp.text

    # Cross-tenant approve is 404 here, never 403.
    cross = _approve(client, agent_id, HEADERS_B)
    assert cross.status_code == 404, cross.text

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Pending"


def test_suspend_active_to_suspended(client):
    agent_id = "test_suspend_active_to_suspended-agent-1"
    resp = _register(client, agent_id)
    assert resp.status_code in (200, 201), resp.text

    approved = _admit(client, agent_id, HEADERS_A)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "Active"

    suspended = _suspend(client, agent_id, HEADERS_A)
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["status"] == "Suspended"
    assert suspended.json()["agent_id"] == agent_id

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Suspended"


def test_suspend_missing_404(client):
    agent_id = "test_suspend_missing_404-never-registered"
    resp = _suspend(client, agent_id, HEADERS_A)
    assert resp.status_code == 404, resp.text


def test_suspend_cross_tenant_404(client):
    agent_id = "test_suspend_cross_tenant_404-agent-1"
    resp = _register(client, agent_id, headers=HEADERS_A)
    assert resp.status_code in (200, 201), resp.text

    # Cross-tenant suspend is 404 here, never 403.
    cross = _suspend(client, agent_id, HEADERS_B)
    assert cross.status_code == 404, cross.text

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Pending"


def test_approve_blocked_by_unverified_card_403(client):
    agent_id = "test_approve_blocked_by_unverified_card_403-agent-1"
    resp = _register(client, agent_id)
    assert resp.status_code in (200, 201), resp.text

    # Submit a card WITHOUT a signature: T13 rule makes it UNVERIFIED.
    # This case does not re-test card verification, only its gate on approve.
    card = client.post(
        f"/agents/{agent_id}/card",
        json={"agent_id": agent_id, "tenant_id": "tenant-a"},
        headers=HEADERS_A,
    )
    assert card.status_code in (200, 201), card.text

    blocked = _approve(client, agent_id, HEADERS_A)
    assert blocked.status_code == 403, blocked.text
    assert "card_not_verified" in json.dumps(blocked.json()), blocked.text

    stored = _get_agent(client, agent_id, HEADERS_A)
    assert stored is not None
    assert stored["status"] == "Pending"


def test_register_requires_auth_401(client):
    agent_id_no_key = "test_register_requires_auth_401-no-key"
    resp = client.post(
        "/agents",
        json={
            "agent_id": agent_id_no_key,
            "name": "no-key",
            "endpoint": "https://example.invalid/agents/no-key",
            "capabilities": [],
        },
    )
    assert resp.status_code == 401, resp.text

    agent_id_wrong_key = "test_register_requires_auth_401-wrong-key"
    resp_wrong = client.post(
        "/agents",
        json={
            "agent_id": agent_id_wrong_key,
            "name": "wrong-key",
            "endpoint": "https://example.invalid/agents/wrong-key",
            "capabilities": [],
        },
        headers=HEADERS_WRONG,
    )
    assert resp_wrong.status_code == 401, resp_wrong.text

    # Unauthenticated registration must not create any agent.
    assert _find_agent(_list_agents(client, HEADERS_A), agent_id_no_key) is None
    assert _find_agent(_list_agents(client, HEADERS_A), agent_id_wrong_key) is None


def test_list_requires_auth_401(client):
    resp = client.get("/agents")
    assert resp.status_code == 401, resp.text

    resp_wrong = client.get("/agents", headers=HEADERS_WRONG)
    assert resp_wrong.status_code == 401, resp_wrong.text


def test_register_without_endpoint_connect_flow(client):
    """连接流程先挂名后连上: endpoint 可省略/可空, 中文显示名可注册。

    回归: 桌面端表单传 endpoint="" 被 min_length=1 拦下 422
    "String should have at least 1 character", 添加成员每次都失败。
    """
    resp = client.post(
        "/agents",
        json={"agent_id": "xuse", "name": "xuse", "capabilities": ["execute"]},
        headers=HEADERS_A,
    )
    assert resp.status_code in (200, 201), resp.text
    assert resp.json()["endpoint"] == ""

    resp_empty = client.post(
        "/agents",
        json={
            "agent_id": "agent-abc123",
            "name": "测试",
            "endpoint": "",
            "capabilities": ["execute"],
        },
        headers=HEADERS_A,
    )
    assert resp_empty.status_code in (200, 201), resp_empty.text
    stored = _get_agent(client, "agent-abc123", HEADERS_A)
    assert stored is not None
    assert stored["name"] == "测试"
