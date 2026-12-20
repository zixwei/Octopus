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


def test_enforce_confirm_uses_grant_on_cancel_gate(hub):
    # #345 B-CI-R2: try_consume_confirm was deleted with the internal-
    # comms gates; the standing-grant mechanic survives on the cancel
    # gate (mcp.update_task_status) via enforce_confirm/_try_standing_grant.
    # Without a grant: PolicyRefusal with a pending approval created.
    with pytest.raises(policy_gate.PolicyRefusal) as exc:
        _enforce("mcp.update_task_status")
    assert exc.value.payload["error"] == "approval_required"
    pending_id = exc.value.payload["approval_id"]
    row = approvals_service.get_approval(pending_id, tenant_id=TENANT)
    assert row["status"] == "pending"
    assert row["operation"] == "mcp.update_task_status"
    assert row["requested_by"] == AGENT

    # With a standing grant: returns an approval id, no PolicyRefusal.
    grant = approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.update_task_status", created_by=TENANT)
    approval_id = _enforce("mcp.update_task_status")
    assert approval_id
    row = approvals_service.get_approval(approval_id, tenant_id=TENANT)
    assert row["status"] == "granted"
    assert row["used"]
    assert row["decided_by"] == f"standing-grant:{grant['grant_id']}"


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


# --- #339 rework: M1/M4 variant matrix ---

ADMIN_B = {"X-API-Key": "tkey-b"}
AGENT_HDR = {"X-API-Key": "agent-key"}
OPERATOR_HDR = {"X-API-Key": "operator-key"}


@pytest.fixture()
def hub2(tmp_path, monkeypatch):
    from app.identity.keyhash import hash_key
    db_path = tmp_path / "standing_grants2.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(
        {"tkey-a": TENANT, "tkey-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(
        {"agent-key": {"agent_id": AGENT, "tenant_id": TENANT}})))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app
    with TestClient(app) as client:
        # Register + admit agent-1 so its key resolves as agent auth
        # (unadmitted agent keys 401 before reaching the route).
        from conftest import admit_agent
        r = client.post("/agents", headers=ADMIN, json={
            "agent_id": AGENT, "name": AGENT,
            "endpoint": f"http://{AGENT}"})
        assert r.status_code == 200, r.text
        admit_agent(client, "tkey-a", AGENT, account_ref="grant-agent")
        yield client


def test_m1_non_pending_always_allow_409_no_grant(hub2):
    for decide in (True, False):
        pending = approvals_service.request_approval(
            TENANT, "rest.send_task", "t", AGENT, reason="r")
        approvals_service.decide_approval(
            TENANT, pending["approval_id"], decide, decided_by=TENANT)
        r = hub2.post(
            f"/approvals/{pending['approval_id']}/always-allow",
            headers=ADMIN)
        assert r.status_code == 409, r.text
    assert approvals_service.list_standing_grants(TENANT) == []


def test_m4_cross_tenant_404(hub2):
    pending = approvals_service.request_approval(
        TENANT, "rest.send_task", "t", AGENT, reason="r")
    r = hub2.post(f"/approvals/{pending['approval_id']}/always-allow",
                  headers=ADMIN_B)
    assert r.status_code == 404, r.text
    grant = approvals_service.create_standing_grant(
        TENANT, AGENT, "rest.send_task", created_by=TENANT)
    assert hub2.get("/approval-grants", headers=ADMIN_B).json()["grants"] == []
    assert hub2.delete(f"/approval-grants/{grant['grant_id']}",
                       headers=ADMIN_B).status_code == 404
    assert approvals_service.standing_grant_for(
        TENANT, AGENT, "rest.send_task") is not None


def test_m4_agent_and_operator_403(hub2):
    pending = approvals_service.request_approval(
        TENANT, "rest.send_task", "t", AGENT, reason="r")
    # Agent: resolves, route rejects 403. Operator: resolves on the
    # task-auth route (403 there); require_api_key routes refuse the
    # operator key with 401 by design. Either way: denied, no grant.
    for hdr, list_code in ((AGENT_HDR, 403), (OPERATOR_HDR, 401)):
        assert hub2.post(
            f"/approvals/{pending['approval_id']}/always-allow",
            headers=hdr).status_code == 403
        assert hub2.get("/approval-grants",
                        headers=hdr).status_code == list_code
        assert hub2.delete("/approval-grants/x",
                           headers=hdr).status_code == list_code
    assert approvals_service.list_standing_grants(TENANT) == []


def test_m4_malformed_operations_and_requester(hub2):
    for op in (None, 123, ["mcp.send_task"], {"op": "mcp.send_task"}, ""):
        assert approvals_service.always_allow_eligible(op) is False
        with pytest.raises(ValueError):
            approvals_service.create_standing_grant(
                TENANT, AGENT, op, created_by=TENANT)
        assert approvals_service.standing_grant_for(TENANT, AGENT, op) is None
    for bad in (None, 123, "", "   "):
        with pytest.raises(ValueError):
            approvals_service.create_standing_grant(
                TENANT, bad, "mcp.send_task", created_by=TENANT)
        assert approvals_service.standing_grant_for(
            TENANT, bad, "mcp.send_task") is None


def test_m4_duplicate_create_idempotent(hub2):
    g1 = approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.send_task", created_by=TENANT)
    g2 = approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.send_task", created_by=TENANT)
    assert g1["grant_id"] == g2["grant_id"]
    assert len(approvals_service.list_standing_grants(TENANT)) == 1


def test_m4_normalization_variants(hub2):
    assert approvals_service.always_allow_eligible("MCP.SEND_TASK")
    grant = approvals_service.create_standing_grant(
        TENANT, AGENT, "MCP.SEND_TASK", created_by=TENANT)
    assert grant["operation"] == "mcp.send_task"
    for op in ("mcp.send_tasks", "rest.send_task.extra", "mcp.send-task"):
        assert approvals_service.always_allow_eligible(op) is False
        with pytest.raises(ValueError):
            approvals_service.create_standing_grant(
                TENANT, AGENT, op, created_by=TENANT)


def test_m4_emergency_stop_grant_does_not_auto_allow(hub2, monkeypatch):
    from app import mcp_policy
    approvals_service.create_standing_grant(
        TENANT, AGENT, "mcp.send_task", created_by=TENANT)
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "true")
    # MCP classify DENY precedes CONFIRM/grant consumption.
    tier, _, _ = mcp_policy.classify(
        "send_task", {"agent_id": "wuse", "title": "x"},
        read_only=False, known=True, caller_agent=AGENT)
    assert tier == mcp_policy.DENY


def test_m8_surrogate_requester_matches_own_grant(hub2):
    weird = "agent-\ud800x"
    approvals_service.create_standing_grant(
        TENANT, weird, "mcp.send_task", created_by=TENANT)
    assert approvals_service.standing_grant_for(
        TENANT, weird, "mcp.send_task") is not None
