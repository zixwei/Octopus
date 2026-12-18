"""MCP three-tier approval policy: ALLOW / CONFIRM / DENY + emergency stop."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, mcp_policy, storage
from app.identity.keyhash import hash_key_map

ADMIN = {"X-API-Key": "tkey-a"}
MUSE = {"Authorization": "Bearer muse-key"}
MUSE_REST = {"X-API-Key": "muse-key"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp_tiers.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"tkey-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(
        {"muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"}})))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    monkeypatch.delenv("AI_FLEET_ADAPTER_AUTO_WAKE", raising=False)
    storage.init_db()
    from app.main import app
    with TestClient(app) as client:
        for aid in ("console", "muse", "wuse"):
            if aid == "console":
                # Reserved system sender (PR310 F1r): seeded directly,
                # POST /agents refuses reserved ids.
                from app.messaging import now_iso
                storage.insert_agent(aid, "tenant-a", aid,
                                     f"http://{aid}", [], "Pending",
                                     now_iso())
            else:
                r = client.post("/agents", headers=ADMIN, json={
                    "agent_id": aid, "name": aid, "endpoint": f"http://{aid}"})
                assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"tier-{aid}")
        yield client


def _call(client, name, arguments=None, headers=None):
    r = client.post("/mcp", headers=headers or MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    return result["isError"], json.loads(result["content"][0]["text"])


# --- pure policy table -------------------------------------------------

def test_blacklist_token_matching():
    for op in ("delete_account", "account.delete", "cancelSubscription",
               "process_payment", "payment.create", "change_password",
               "credential_export", "export_secret", "tenant_purge"):
        assert mcp_policy.is_blacklisted(op), op
    for op in ("repayment_report", "budget.limit.set", "agent.admit",
               "send_task", "workflow.step.review", "fleet.action_card"):
        assert not mcp_policy.is_blacklisted(op), op


def test_classify_tiers(monkeypatch):
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    assert mcp_policy.classify("get_task", {}, read_only=True,
                               known=True)[0] == "allow"
    assert mcp_policy.classify("send_task", {"level": "normal"},
                               read_only=False, known=True)[0] == "allow"
    tier, op, target = mcp_policy.classify(
        "send_task", {"level": "urgent", "agent_id": "wuse",
                      "title": "x"},
        read_only=False, known=True)
    assert (tier, op) == ("confirm", "mcp.send_task")
    # Target binds the exact payload (full SHA-256), not just the agent.
    assert target.startswith("task:") and len(target) == len("task:") + 64
    _, _, other = mcp_policy.classify(
        "send_task", {"level": "urgent", "agent_id": "wuse",
                      "title": "swapped"},
        read_only=False, known=True)
    assert other != target
    assert mcp_policy.classify("delete_account", {}, read_only=False,
                               known=False)[0] == "deny"
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    assert mcp_policy.classify("send_task", {}, read_only=False,
                               known=True)[0] == "deny"
    assert mcp_policy.classify("get_task", {}, read_only=True,
                               known=True)[0] == "allow"


# --- end to end through /mcp -------------------------------------------

def test_confirm_urgent_dispatch_needs_granted_single_use_approval(hub):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "urgent thing", "level": "urgent"})
    assert err is True
    assert payload["error"] == "approval_required"
    assert payload["tier"] == "confirm"
    approval_id = payload["approval_id"]
    # Nothing was dispatched while pending, and a retry reuses the
    # same pending approval instead of flooding the table.
    err2, payload2 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "urgent thing", "level": "urgent"})
    assert err2 is True and payload2["approval_id"] == approval_id
    # Agent cannot approve its own request; tenant (human) can.
    assert hub.post(f"/approvals/{approval_id}/approve",
                    headers=MUSE_REST, json={}).status_code == 403
    r = hub.post(f"/approvals/{approval_id}/approve", headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    err3, payload3 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "urgent thing", "level": "urgent",
        "approval_id": approval_id})
    assert err3 is False, payload3
    # Single use: replaying the spent approval is refused.
    err4, payload4 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "again", "level": "urgent",
        "approval_id": approval_id})
    assert err4 is True and payload4["error"] == "approval_required"
    assert payload4["approval_id"] != approval_id


def test_confirm_approval_is_bound_to_target(hub):
    _, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "x", "level": "urgent"})
    approval_id = payload["approval_id"]
    hub.post(f"/approvals/{approval_id}/approve", headers=ADMIN, json={})
    # Grant was for wuse; spending it on another agent must not execute.
    err, payload2 = _call(hub, "send_task", {
        "agent_id": "muse", "title": "x", "level": "urgent",
        "approval_id": approval_id})
    assert err is True and payload2["error"] == "approval_required"


def test_allow_normal_dispatch_unchanged(hub):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "normal thing"})
    assert err is False, payload


def test_emergency_stop_blocks_writes_allows_reads(hub, monkeypatch):
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "true")
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "normal thing"})
    assert err is True
    assert payload["error"] == "policy_denied"
    assert payload["reason"] == "emergency_stop"
    err2, payload2 = _call(hub, "list_agents")
    assert err2 is False, payload2
    info = hub.get("/mcp", headers=MUSE)
    assert info.json()["emergency_stop"] is True


def test_blacklisted_operation_cannot_be_approved(hub):
    for op in ("delete_account", "payment.create", "change_password"):
        r = hub.post("/approvals", headers=MUSE_REST,
                     json={"operation": op, "target": "x"})
        assert r.status_code == 403, (op, r.text)
        assert r.json()["detail"] == "operation_blacklisted"


def test_tools_list_advertises_tier(hub):
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tiers = {t["name"]: t["_meta"]["octopus/approvalTier"]
             for t in r.json()["result"]["tools"]}
    assert tiers["get_task"] == "allow"
    assert tiers["send_task"] == "confirm"
    assert tiers["update_task_status"] == "confirm"
    assert tiers["post_blackboard"] == "confirm"
    assert tiers["group_send"] == "confirm"
