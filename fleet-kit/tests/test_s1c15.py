"""Stage 1 item 15: human approval for sensitive operations (Hub side).

An agent may request an approval but can never grant it; only a tenant
admin or the operator decides. Changing the budget limit requires a
granted, unused approval for "budget.limit.set" on that tenant (the
operator keeps direct access, per the T10 acceptance "operator can").
A granted approval is single-use: it authorizes exactly one limit change.
"""
import json

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.main import app
import app.config as config
import app.storage as db
from app.identity.keyhash import hash_key, hash_key_map


def _tenant_headers():
    return {"X-API-Key": "key-a"}


def _tenant_b_headers():
    return {"X-API-Key": "key-b"}


def _agent_headers(agent):
    return {"X-API-Key": f"agent-key-{agent}"}


def _operator_headers():
    return {"X-API-Key": "op-key-s1c15-0123456789abcdef"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {
                    "agent-key-orch": {"agent_id": "orch", "tenant_id": "tenant-a"},
                    "agent-key-worker-a": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
                    "agent-key-helper": {"agent_id": "helper", "tenant_id": "tenant-a"},
                }
            )
        ),
    )
    monkeypatch.setenv(
        "AI_FLEET_OPERATOR_API_KEY",
        hash_key("op-key-s1c15-0123456789abcdef"),
    )
    config.DATABASE_PATH = str(tmp_path / "test.db")
    db.init_db()
    yield TestClient(app)


def _register_agent(client, agent_id):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id, "endpoint": "https://example.invalid/x"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    admit_agent(client, "key-a", agent_id, account_ref=f"test-subscription-{agent_id}")


def _request_approval(client, headers, operation="budget.limit.set", target="tenant-a"):
    r = client.post(
        "/approvals",
        json={"operation": operation, "target": target},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _approve(client, approval_id, headers):
    r = client.post(f"/approvals/{approval_id}/approve", json={}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _audit_actions():
    # list_audit is newest-first; the fixture DB is fresh per test.
    return [e["action"] for e in db.list_audit(limit=200)]


def _limit_set_approval_ids():
    return [
        e["detail"].get("approval_id")
        for e in db.list_audit(limit=200)
        if e["action"] == "budget.limit.set"
    ]


def test_request_creates_pending(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))
    assert approval["status"] == "pending"
    assert approval["approval_id"]
    assert approval["operation"] == "budget.limit.set"
    assert approval["target"] == "tenant-a"

    r = client.get(f"/approvals/{approval['approval_id']}", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert r.json()["approval_id"] == approval["approval_id"]

    r = client.get("/approvals", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert any(a["approval_id"] == approval["approval_id"] for a in r.json())

    assert "approval.request" in _audit_actions()


def test_agent_cannot_approve(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))

    r = client.post(
        f"/approvals/{approval['approval_id']}/approve",
        json={},
        headers=_agent_headers("worker-a"),
    )
    assert r.status_code == 403, r.text

    r = client.get(f"/approvals/{approval['approval_id']}", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"


def test_tenant_approves_and_deny_paths(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))

    approved = _approve(client, approval["approval_id"], _tenant_headers())
    assert approved["status"] == "granted"
    assert "approval.grant" in _audit_actions()

    r = client.post(
        f"/approvals/{approval['approval_id']}/approve",
        json={},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text

    denied = _request_approval(client, _agent_headers("worker-a"))
    r = client.post(
        f"/approvals/{denied['approval_id']}/deny",
        json={},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "denied"
    assert "approval.deny" in _audit_actions()

    r = client.post(
        f"/approvals/{denied['approval_id']}/approve",
        json={},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text


def test_approve_unknown_and_cross_tenant(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))

    r = client.post(
        "/approvals/does-not-exist/approve", json={}, headers=_tenant_headers()
    )
    assert r.status_code == 404, r.text

    r = client.post(
        f"/approvals/{approval['approval_id']}/approve",
        json={},
        headers=_tenant_b_headers(),
    )
    assert r.status_code == 404, r.text

    granted = _approve(client, approval["approval_id"], _operator_headers())
    assert granted["status"] == "granted"


def test_limit_change_requires_approval(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")

    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000},
        headers=_tenant_headers(),
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "approval_required"

    r = client.get("/budgets/tenant-a", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert r.json().get("limit_cents") is None

    pending = _request_approval(client, _agent_headers("worker-a"))
    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": pending["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 403, r.text

    denied = _request_approval(client, _agent_headers("worker-a"))
    r = client.post(
        f"/approvals/{denied['approval_id']}/deny", json={}, headers=_tenant_headers()
    )
    assert r.status_code == 200, r.text
    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": denied["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 403, r.text

    other = _request_approval(
        client, _agent_headers("worker-a"), operation="something.else", target="tenant-a"
    )
    _approve(client, other["approval_id"], _tenant_headers())
    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": other["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 403, r.text

    foreign = _request_approval(
        client, _tenant_b_headers(), operation="budget.limit.set", target="tenant-b"
    )
    _approve(client, foreign["approval_id"], _tenant_b_headers())
    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": foreign["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 404, r.text


def test_granted_approval_allows_one_change(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))
    _approve(client, approval["approval_id"], _tenant_headers())

    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": approval["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["limit_cents"] == 5000

    r = client.get("/budgets/tenant-a", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert r.json()["limit_cents"] == 5000

    r = client.get(f"/approvals/{approval['approval_id']}", headers=_tenant_headers())
    assert r.status_code == 200, r.text
    assert r.json()["used"] == 1

    assert approval["approval_id"] in _limit_set_approval_ids()

    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 6000, "approval_id": approval["approval_id"]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 403, r.text


def test_operator_approves_and_keeps_direct_access(fresh_db):
    # The operator may approve others' requests, and keeps direct access
    # to the limit route (T10 acceptance: "operator can"). The gate binds
    # tenant keys; the operator is the platform's human authority.
    client = fresh_db
    _register_agent(client, "worker-a")
    approval = _request_approval(client, _agent_headers("worker-a"))
    granted = _approve(client, approval["approval_id"], _operator_headers())
    assert granted["status"] == "granted"

    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 5000, "approval_id": approval["approval_id"]},
        headers=_operator_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["limit_cents"] == 5000

    r = client.put(
        "/budgets/tenant-a/limit",
        json={"limit_cents": 6000},
        headers=_operator_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["limit_cents"] == 6000
