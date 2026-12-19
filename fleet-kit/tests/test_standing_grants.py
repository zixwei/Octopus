"""Standing "always allow" grants: service, gate, and route behavior.

A grant pre-authorizes one exact requester for one routine CONFIRM
operation (rest./mcp. send_task, group_send, post_blackboard,
update_task_status). It never applies to action cards, budget or
workflow operations, or the DENY blacklist, and revoking it restores
per-effect human approval.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import approvals as approvals_service
from app import config, policy_gate, storage
from app.identity.keyhash import hash_key_map

ADMIN = {"X-API-Key": "tkey-a"}
TENANT = "tenant-a"
AGENT = "agent-1"
OTHER_AGENT = "agent-2"


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "standing_grants.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"tkey-a": TENANT})))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    with TestClient(app) as client:
        yield client


def _enforce(operation, requested_by=AGENT, target="t1", approval_id=None):
    return policy_gate.enforce_confirm(
        tenant_id=TENANT, requested_by=requested_by, tool="test.tool",
        operation=operation, target=target, reason="test",
        approval_id=approval_id)


def test_grant_auto_approves_enforce_confirm(hub):
    with pytest.raises(policy_gate.PolicyRefusal) as exc:
        _enforce("mcp.send_task")
    assert exc.value.payload["error"] == "approval_required"

    grant = approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.send_task", created_by=TENANT)
    assert grant["requested_by"] == AGENT
    assert grant["operation"] == "mcp.send_task"

    approval_id = _enforce("mcp.send_task")
    row = approvals_service.get_approval(approval_id, tenant_id=TENANT)
    assert row["status"] == "granted"
    assert row["used"]
    assert row["decided_by"] == f"standing-grant:{grant['grant_id']}"
    # Reusable for the next identical-class effect.
    assert _enforce("mcp.send_task")


def test_revoke_restores_approval_required(hub):
    grant = approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.post_blackboard", created_by=TENANT)
    assert approvals_service.revoke_standing_grant(TENANT, grant["grant_id"])
    assert approvals_service.revoke_standing_grant(
        TENANT, grant["grant_id"]) is False
    with pytest.raises(policy_gate.PolicyRefusal):
        _enforce("mcp.post_blackboard")


def test_ineligible_operations_cannot_create_grants(hub):
    for op in ("fleet.action_card", "budget.limit.set",
               "workflow.step.review", "password_reset",
               "rest.delete_account"):
        with pytest.raises(ValueError):
            approvals_service.create_standing_grant(
                TENANT, AGENT, op, created_by=TENANT)
        assert approvals_service.standing_grant_for(
            TENANT, AGENT, op) is None


def test_grant_for_other_agent_does_not_apply(hub):
    approvals_service.create_standing_grant(
        TENANT, OTHER_AGENT, "mcp.send_task", created_by=TENANT)
    with pytest.raises(policy_gate.PolicyRefusal):
        _enforce("mcp.send_task", requested_by=AGENT)
    assert _enforce("mcp.send_task", requested_by=OTHER_AGENT)


def test_try_consume_confirm_uses_grant(hub):
    approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.update_task_status", created_by=TENANT)
    approval_id, pending_id = policy_gate.try_consume_confirm(
        tenant_id=TENANT, requested_by=AGENT, tool="test.tool",
        operation="mcp.update_task_status", target="t1", reason="test",
        approval_id=None)
    assert approval_id is not None
    assert pending_id is None


def test_always_allow_route_and_lifecycle(hub):
    pending = approvals_service.request_approval(
        TENANT, "rest.send_task", "t2", AGENT, reason="r")
    r = hub.post(f"/approvals/{pending['approval_id']}/always-allow",
                 headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["approval"]["status"] == "granted"
    assert body["grant"]["operation"] == "rest.send_task"
    assert body["grant"]["requested_by"] == AGENT

    r = hub.get("/approval-grants", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert any(g["operation"] == "rest.send_task"
               for g in r.json()["grants"])

    grant_id = body["grant"]["grant_id"]
    assert hub.delete(f"/approval-grants/{grant_id}",
                      headers=ADMIN).status_code == 200
    assert hub.delete(f"/approval-grants/{grant_id}",
                      headers=ADMIN).status_code == 404


def test_always_allow_route_rejects_ineligible(hub):
    pending = approvals_service.request_approval(
        TENANT, "fleet.action_card", "card-1", AGENT, reason="r")
    r = hub.post(f"/approvals/{pending['approval_id']}/always-allow",
                 headers=ADMIN)
    assert r.status_code == 400, r.text
    # The card approval itself is untouched (still pending).
    row = approvals_service.get_approval(
        pending["approval_id"], tenant_id=TENANT)
    assert row["status"] == "pending"
