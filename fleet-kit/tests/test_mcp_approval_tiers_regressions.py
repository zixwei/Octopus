"""Regression matrix for the PR #298 independent-review FAIL items F1-F8.

F1 payload-bound urgent approval (no bait-and-switch, reason shows title)
F2 mention-driven urgent dispatch downgrades to normal unless approved
F3 agent-credential REST parity + emergency stop covers REST agent writes
F4 blacklist variant matrix + decide-time re-check
F5 emergency stop fails closed on unrecognized values
F6 exact-requester spend (no tenant bearer) + grant TTL
F7 effective-level gating (omitted level resolving urgent is CONFIRM)
F8 blackboard payload binding, agent rule refused at policy time,
   invalid calls never burn a grant
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, mcp_policy, storage
from app.identity.keyhash import hash_key_map

ADMIN = {"X-API-Key": "tkey-a"}
TENANT_MCP = {"Authorization": "Bearer tkey-a"}
MUSE = {"Authorization": "Bearer muse-key"}
WUSE = {"Authorization": "Bearer wuse-key"}
MUSE_REST = {"X-API-Key": "muse-key"}
WUSE_REST = {"X-API-Key": "wuse-key"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp_tiers_regressions.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"tkey-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({
        "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
        "wuse-key": {"agent_id": "wuse", "tenant_id": "tenant-a"},
    })))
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


def _grant(client, approval_id):
    r = client.post(f"/approvals/{approval_id}/approve",
                    headers=ADMIN, json={})
    assert r.status_code == 200, r.text


def _approval(client, approval_id):
    r = client.get(f"/approvals/{approval_id}", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _task_titles(client):
    r = client.get("/tasks", headers=ADMIN)
    assert r.status_code == 200, r.text
    return [t["title"] for t in r.json()]


# --- F4 / F5: pure policy matrix ---------------------------------------

def test_f4_blacklist_variant_matrix():
    for op in ("password_reset", "passwordReset", "reset_password",
               "export_credentials", "credentials_export",
               "secrets_export", "export_secrets", "delete_users",
               "delete_accounts", "subscription_cancellation",
               "account_deletion", "charge", "charge_customer",
               "refund_payment", "remove_account", "close_account",
               "destroy_tenant", "terminate_user", "passwordreset",
               "account_closure", "user_removal"):
        assert mcp_policy.is_blacklisted(op), op
    for op in ("repayment_report", "budget.limit.set", "agent.admit",
               "send_task", "workflow.step.review", "fleet.action_card",
               "mcp.send_task", "rest.send_task", "task.cancel",
               "subscription.renew", "user.create", "account.read"):
        assert not mcp_policy.is_blacklisted(op), op


def test_f5_emergency_stop_value_matrix(monkeypatch):
    for value in ("1", "true", "yes", "on", "enabled", "2", "ture",
                  "stop", "active", "TRUE", " please "):
        monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", value)
        assert mcp_policy.emergency_stop_active() is True, value
    for value in ("0", "false", "no", "off", "", " OFF "):
        monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", value)
        assert mcp_policy.emergency_stop_active() is False, value
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    assert mcp_policy.emergency_stop_active() is False


def test_f6_approval_ttl_unit():
    now = datetime.now(timezone.utc)
    fresh = {"decided_at": now.isoformat()}
    stale = {"decided_at": (now - timedelta(hours=2)).isoformat()}
    assert mcp_policy.approval_expired(fresh, now=now) is False
    assert mcp_policy.approval_expired(stale, now=now) is True
    assert mcp_policy.approval_expired({}, now=now) is True
    assert mcp_policy.approval_expired(
        {"decided_at": "not-a-date"}, now=now) is True


def test_classify_non_dict_args_fail_closed(monkeypatch):
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP", raising=False)
    for args in (None, [], "x", 1):
        assert mcp_policy.classify(
            "send_task", args, read_only=False, known=True)[0] == "deny"


# --- F1: payload binding ------------------------------------------------

@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f1_urgent_approval_bound_to_payload(hub):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "benign title", "body": "benign body",
        "level": "urgent"})
    assert err is True and payload["error"] == "approval_required"
    approval_id = payload["approval_id"]
    # The human sees what they are granting.
    assert "benign title" in _approval(hub, approval_id)["reason"]
    # Pending reuse keys on the payload: a different title is a
    # different pending approval, not the same one.
    _, other = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "other title", "level": "urgent"})
    assert other["approval_id"] != approval_id
    _grant(hub, approval_id)
    # Bait-and-switch: swapped title/body cannot spend the grant.
    err2, payload2 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "MALICIOUS swapped title",
        "body": "swapped body", "level": "urgent",
        "approval_id": approval_id})
    assert err2 is True and payload2["error"] == "approval_required"
    assert "MALICIOUS swapped title" not in _task_titles(hub)
    # The exact granted payload executes.
    err3, payload3 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "benign title", "body": "benign body",
        "level": "urgent", "approval_id": approval_id})
    assert err3 is False, payload3
    assert "benign title" in _task_titles(hub)


# --- F7: effective level -------------------------------------------------

@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f7_omitted_level_gated_for_tenant_and_console(hub):
    # Tenant caller, omitted level resolves urgent: CONFIRM, not ALLOW.
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "implicit urgent"}, headers=TENANT_MCP)
    assert err is True and payload["error"] == "approval_required"
    assert "implicit urgent" not in _task_titles(hub)
    # Explicit normal from the same caller stays ALLOW.
    err2, _ = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "explicit normal", "level": "normal"},
        headers=TENANT_MCP)
    assert err2 is False
    # Agent caller, omitted level resolves normal: ALLOW unchanged.
    err3, _ = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "agent implicit normal"})
    assert err3 is False


# --- F6: exact requester + expiry ----------------------------------------

@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f6_tenant_requested_approval_not_spendable_by_agent(hub):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "tenant urgent", "level": "urgent"},
        headers=TENANT_MCP)
    assert err is True
    approval_id = payload["approval_id"]
    assert _approval(hub, approval_id)["requested_by"] == "tenant-a"
    _grant(hub, approval_id)
    for headers in (MUSE, WUSE):
        err2, payload2 = _call(hub, "send_task", {
            "agent_id": "wuse", "title": "tenant urgent",
            "level": "urgent", "approval_id": approval_id},
            headers=headers)
        assert err2 is True and payload2["error"] == "approval_required"
    assert "tenant urgent" not in _task_titles(hub)
    # The exact requester (tenant) can spend it.
    err3, _ = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "tenant urgent", "level": "urgent",
        "approval_id": approval_id}, headers=TENANT_MCP)
    assert err3 is False


@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f6_expired_grant_refused(hub):
    _, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "stale urgent", "level": "urgent"})
    approval_id = payload["approval_id"]
    _grant(hub, approval_id)
    stale = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with storage.connect() as conn:
        conn.execute("UPDATE approvals SET decided_at=? WHERE approval_id=?",
                     (stale, approval_id))
        conn.commit()
    err, payload2 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "stale urgent", "level": "urgent",
        "approval_id": approval_id})
    assert err is True and payload2["error"] == "approval_required"
    assert "stale urgent" not in _task_titles(hub)


# --- F2: mention downgrade ------------------------------------------------

@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f2_blackboard_mention_downgrades_unless_approved(hub):
    err, payload = _call(hub, "post_blackboard", {
        "content": "please look", "title": "notice", "kind": "fact",
        "mentions": ["wuse"]})
    assert err is False, payload
    data = payload["data"]
    assert data["policy_downgraded_to"] == "normal"
    assert data["dispatched_tasks"], data
    task_id = data["dispatched_tasks"][0]["task_id"]
    deliveries = [d for d in storage.watch_deliveries(
        "tenant-a", "wuse", since=0, limit=50)
        if d.get("task_id") == task_id]
    assert deliveries and all(d["level"] == "normal" for d in deliveries)
    # Grant the urgent variant; the identical post now dispatches urgent.
    _grant(hub, data["approval_id"])
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "please look", "title": "notice", "kind": "fact",
        "mentions": ["wuse"], "approval_id": data["approval_id"]})
    assert err2 is False, payload2
    assert "policy_downgraded_to" not in payload2["data"]
    task_id2 = payload2["data"]["dispatched_tasks"][0]["task_id"]
    deliveries2 = [d for d in storage.watch_deliveries(
        "tenant-a", "wuse", since=0, limit=50)
        if d.get("task_id") == task_id2]
    assert deliveries2 and all(d["level"] == "urgent" for d in deliveries2)


@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f2_group_mention_downgrades_unless_approved(hub):
    gc = hub.post("/group-chats", headers=ADMIN, json={
        "name": "policy-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-policy-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    err, payload = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "hi there", "mentions": ["wuse"]})
    assert err is False, payload
    data = payload["data"]
    assert data["policy_downgraded_to"] == "normal"
    delivery = next(d for d in data["deliveries"]
                    if d["agent_id"] == "wuse")
    assert delivery["level"] == "normal"
    _grant(hub, data["approval_id"])
    err2, payload2 = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "hi there", "mentions": ["wuse"],
        "approval_id": data["approval_id"]})
    assert err2 is False, payload2
    delivery2 = next(d for d in payload2["data"]["deliveries"]
                     if d["agent_id"] == "wuse")
    assert delivery2["level"] == "urgent"


# --- F3: REST parity -------------------------------------------------------

@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f3_rest_agent_urgent_and_cancel_gated(hub):
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "rest urgent", "level": "urgent"})
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "approval_required"
    assert "rest urgent" not in _task_titles(hub)
    _grant(hub, detail["approval_id"])
    r2 = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "rest urgent", "level": "urgent",
        "approval_id": detail["approval_id"]})
    assert r2.status_code == 200, r2.text
    task_id = r2.json()["task_id"]
    # Creator cancel via REST is CONFIRM too.
    r3 = hub.post(f"/tasks/{task_id}/status", headers=MUSE_REST,
                  json={"status": "cancelled"})
    assert r3.status_code == 403, r3.text
    cancel_approval = r3.json()["detail"]["approval_id"]
    assert hub.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] \
        != "cancelled"
    _grant(hub, cancel_approval)
    r4 = hub.post(f"/tasks/{task_id}/status", headers=MUSE_REST, json={
        "status": "cancelled", "approval_id": cancel_approval})
    assert r4.status_code == 200, r4.text
    assert r4.json()["status"] == "cancelled"
    # Normal agent dispatch and tenant urgent dispatch are unchanged.
    assert hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "rest normal"}).status_code == 200
    assert hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "wuse", "title": "owner urgent",
        "level": "urgent"}).status_code == 200


def test_f3_rest_blackboard_mention_downgrades(hub):
    r = hub.post("/blackboard", headers=MUSE_REST, json={
        "content": "rest mention", "title": "t", "kind": "fact",
        "mentions": ["wuse"]})
    assert r.status_code == 200, r.text
    assert r.json()["policy_downgraded_to"] == "normal"
    assert r.json()["approval_id"]


def test_f3_f5_emergency_stop_covers_rest_agent_writes(hub, monkeypatch):
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "enabled")
    # MCP write denied, read allowed, tools/list shows deny.
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "during stop"})
    assert err is True and payload["reason"] == "emergency_stop"
    err2, _ = _call(hub, "list_agents")
    assert err2 is False
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tiers = {t["name"]: t["_meta"]["octopus/approvalTier"]
             for t in r.json()["result"]["tools"]}
    assert tiers["send_task"] == "deny"
    assert tiers["get_task"] == "allow"
    # REST agent write denied; agent read and tenant write still work.
    r2 = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "rest during stop"})
    assert r2.status_code == 403, r2.text
    assert r2.json()["detail"] == "emergency_stop"
    assert hub.get("/tasks", headers=MUSE_REST).status_code == 200
    assert hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "wuse", "title": "owner during stop"}
    ).status_code == 200


# --- F4: approvals surface --------------------------------------------------

def test_f4_blacklisted_approvals_refused_and_ungrantable(hub):
    for op in ("password_reset", "export_credentials", "charge",
               "delete_users", "close_account"):
        r = hub.post("/approvals", headers=MUSE_REST,
                     json={"operation": op, "target": "x"})
        assert r.status_code == 403, (op, r.text)
        assert r.json()["detail"] == "operation_blacklisted"
    # Hand-made policy approvals are reserved (gate creates them).
    r = hub.post("/approvals", headers=MUSE_REST, json={
        "operation": "mcp.send_task", "target": "task:deadbeef"})
    assert r.status_code == 400, r.text
    # A pre-existing pending blacklisted row cannot be granted.
    storage.insert_approval(
        "blacklist-row-1", "tenant-a", "password_reset", "x", "muse",
        "seeded", "pending", datetime.now(timezone.utc).isoformat())
    r2 = hub.post("/approvals/blacklist-row-1/approve",
                  headers=ADMIN, json={})
    assert r2.status_code == 403, r2.text
    assert _approval(hub, "blacklist-row-1")["status"] == "pending"


# --- F8: blackboard binding, agent rule, no burned grants -------------------

def test_f8_pinned_rule_binding_and_agent_refusal(hub):
    # Agent rule post is refused at policy time; no pending is created.
    before = len(hub.get("/approvals", headers=ADMIN).json())
    err, payload = _call(hub, "post_blackboard", {
        "content": "agent rule", "title": "r", "kind": "rule",
        "pinned": True})
    assert err is True and payload["error"] == "policy_denied"
    assert payload["reason"] == "owner_only_rule"
    assert len(hub.get("/approvals", headers=ADMIN).json()) == before
    # Tenant pinned rule: CONFIRM bound to title+mentions+content.
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "fleet rule body", "title": "rule title",
        "kind": "rule", "pinned": True, "mentions": []},
        headers=TENANT_MCP)
    assert err2 is True and payload2["error"] == "approval_required"
    approval_id = payload2["approval_id"]
    assert "rule title" in _approval(hub, approval_id)["reason"]
    _grant(hub, approval_id)
    # Swapped mentions/title cannot spend it.
    err3, payload3 = _call(hub, "post_blackboard", {
        "content": "fleet rule body", "title": "swapped title",
        "kind": "rule", "pinned": True, "mentions": ["wuse"],
        "approval_id": approval_id}, headers=TENANT_MCP)
    assert err3 is True and payload3["error"] == "approval_required"
    # Exact payload executes and the grant is spent exactly once.
    err4, _ = _call(hub, "post_blackboard", {
        "content": "fleet rule body", "title": "rule title",
        "kind": "rule", "pinned": True, "mentions": [],
        "approval_id": approval_id}, headers=TENANT_MCP)
    assert err4 is False
    assert _approval(hub, approval_id)["used"] == 1


def test_f8_invalid_status_never_burns_grant(hub):
    # Normal task muse -> wuse; muse (creator) requests cancel approval.
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "cancel me"})
    assert err is False, payload
    task_id = payload["data"]["task_id"]
    err2, payload2 = _call(hub, "update_task_status", {
        "task_id": task_id, "status": "cancelled"})
    assert err2 is True and payload2["error"] == "approval_required"
    approval_id = payload2["approval_id"]
    _grant(hub, approval_id)
    # Misspelled status is rejected by validation; grant stays unspent.
    err3, _ = _call(hub, "update_task_status", {
        "task_id": task_id, "status": "Cancelled",
        "approval_id": approval_id})
    assert err3 is True
    assert _approval(hub, approval_id)["used"] == 0
    # The exact granted cancel still executes afterwards.
    err4, _ = _call(hub, "update_task_status", {
        "task_id": task_id, "status": "cancelled",
        "approval_id": approval_id})
    assert err4 is False
    assert _approval(hub, approval_id)["used"] == 1


@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f6r_surrogate_approval_payloads_never_500(hub):
    # F6r (PR310 round 6): a lone surrogate reaching payload_target's
    # strict UTF-8 encode crashed approval-gated REST calls with an
    # untyped 500. Cleaning inside payload_target (U+FFFD, matching
    # stored-state degradation) answers the typed 403 instead, and
    # clean-payload binding is unchanged.
    import hashlib

    lone = "\ud800"
    clean = {"title": "t", "deliverables": ["PR"]}
    canonical = json.dumps(clean, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    assert mcp_policy.payload_target("fleet", clean) == \
        "fleet:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert mcp_policy.payload_target("fleet", {"x": f"a{lone}b"}) == \
        mcp_policy.payload_target("fleet", {"x": "a\ufffdb"})
    assert mcp_policy.payload_target("fleet", {"x": f"a{lone}b"}) != \
        mcp_policy.payload_target("fleet", {"x": "a?b"})

    def raw_post(path, headers, payload):
        return hub.post(path, headers={**headers,
                                       "Content-Type": "application/json"},
                        content=json.dumps(payload).encode("utf-8"))

    six = {
        "instruction": {"text": "do it", "kind": "relay", "source": "muse"},
        "deliverables": ["PR"],
        "acceptance_criteria": [{"text": "CI", "check": "gh"}],
        "non_goals": [{"text": "no", "judge": "diff"}],
    }
    for i, poison in enumerate([
            {"deliverables": [f"PR{lone}"]},
            {"depends_on": [f"T-0{lone}"]},
            {"unresolved": [f"wait{lone}"]},
            {"hub_task_id": f"hub{lone}"}]):
        r = raw_post("/fleet/tasks", MUSE_REST, {
            "task_id": f"T-F6R-{i}", "title": "urgent fleet",
            "level": "urgent", **six, **poison})
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["error"] == "approval_required"

    # Urgent send_message with surrogate payload text: 403, not 500.
    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "muse", "title": "f6r host", "level": "normal"})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST, {
        "sender_agent_id": "muse", "recipient_agent_id": "wuse",
        "event_type": "reply", "level": "urgent",
        "payload": {"text": f"hi{lone}there"}})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["error"] == "approval_required"

    # Agent cancel with surrogate reason: 403, not 500.
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "f6r cancel host"})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{task_id}/status", MUSE_REST, {
        "status": "cancelled", "reason": f"stop{lone}now"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["error"] == "approval_required"


@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f6r_residual_granted_spends_surrogate_payloads(hub):
    # F6r-residual (PR310 round 7): the ungranted step answered 403,
    # but granted spends then persisted/returned the raw surrogate:
    # urgent send_message 500d and poisoned GET messages, agent and
    # tenant cancel 400d on the codec (grant burned, task unmoved),
    # return 500d. Cleaning at the persistence boundary must make
    # every granted spend execute, with binding unchanged (a mutated
    # spend is still refused and does not consume the grant).
    lone = "\ud800"
    fffd = "\ufffd"

    def raw_post(path, headers, payload):
        return hub.post(path, headers={**headers,
                                       "Content-Type": "application/json"},
                        content=json.dumps(payload).encode("utf-8"))

    # Urgent send_message granted spend: 200, degraded text, list 200.
    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "muse", "title": "f6r-residual host",
        "level": "normal"})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    msg = {"sender_agent_id": "muse", "recipient_agent_id": "wuse",
           "event_type": "reply", "level": "urgent",
           "payload": {"text": f"hi{lone}there",
                       "nested": {f"k{lone}": [f"v{lone}"]}}}
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST, msg)
    assert r.status_code == 403, r.text
    approval_id = r.json()["detail"]["approval_id"]
    _grant(hub, approval_id)
    # Binding unchanged: mutated payload spend refused, grant intact.
    mutated = {**msg, "payload": {"text": "different"},
               "approval_id": approval_id}
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST, mutated)
    assert r.status_code == 403, r.text
    assert _approval(hub, approval_id)["used"] == 0
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST,
                 {**msg, "approval_id": approval_id})
    assert r.status_code == 200, r.text
    assert r.json()["message"]["payload"]["text"] == f"hi{fffd}there"
    assert _approval(hub, approval_id)["used"] == 1
    r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text
    texts = [m["payload"].get("text") for m in r.json()]
    assert f"hi{fffd}there" in texts

    # Normal-level send with surrogate payload: 200 + list still 200.
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST, {
        "sender_agent_id": "muse", "recipient_agent_id": "wuse",
        "event_type": "reply", "level": "normal",
        "payload": {"text": f"plain{lone}note"}})
    assert r.status_code == 200, r.text
    r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text

    # Already-stored poison (pre-fix row) must not poison the list:
    # insert a raw surrogate payload row directly, then list.
    from app.messaging import build_envelope, now_iso
    env = build_envelope(
        tenant_id="tenant-a", sender_agent_id="muse",
        recipient_agent_id="wuse", task_id=task_id,
        event_type="reply", payload={"text": "seed"})
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO messages (idempotency_key, message_id, "
            "event_id, task_id, tenant_id, sender_agent_id, "
            "recipient_agent_id, event_type, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (env["idempotency_key"] + ":poison", "poison-msg-1",
             env["event_id"], task_id, "tenant-a", "muse", "wuse",
             "reply", json.dumps({"text": f"old{lone}poison"}),
             now_iso()))
        conn.commit()
    r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text
    texts = [m["payload"].get("text") for m in r.json()]
    assert f"old{fffd}poison" in texts

    # Agent cancel granted spend: 200 + cancelled (grant not burned
    # by a codec 400).
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "f6r-residual cancel host"})
    assert r.status_code == 200, r.text
    cancel_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{cancel_id}/status", MUSE_REST, {
        "status": "cancelled", "reason": f"stop{lone}now"})
    assert r.status_code == 403, r.text
    approval_id = r.json()["detail"]["approval_id"]
    _grant(hub, approval_id)
    r = raw_post(f"/tasks/{cancel_id}/status", MUSE_REST, {
        "status": "cancelled", "reason": f"stop{lone}now",
        "approval_id": approval_id})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["failure_reason"] == f"stop{fffd}now"
    assert _approval(hub, approval_id)["used"] == 1

    # Tenant cancel with surrogate reason: 200 + cancelled.
    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "wuse", "title": "f6r-residual tenant cancel",
        "level": "normal"})
    assert r.status_code == 200, r.text
    tenant_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{tenant_id}/status", ADMIN, {
        "status": "cancelled", "reason": f"halt{lone}here"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["failure_reason"] == f"halt{fffd}here"

    # Return with surrogate reason: not 500, lands cancelled.
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "f6r-residual return host"})
    assert r.status_code == 200, r.text
    return_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{return_id}/return", WUSE_REST, {
        "reason": f"cannot{lone}do"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["failure_reason"] == f"cannot{fffd}do"

    # Constrained-field surrogates answer a typed 422, never a 500
    # from rendering the echoed validation input.
    r = raw_post(f"/tasks/{tenant_id}/status", ADMIN, {
        "status": f"cancelled{lone}", "reason": "x"})
    assert r.status_code == 422, r.text
    r = raw_post(f"/tasks/{task_id}/messages", MUSE_REST, {
        "sender_agent_id": "muse", "recipient_agent_id": "wuse",
        "event_type": f"reply{lone}", "level": "normal",
        "payload": {"text": "x"}})
    assert r.status_code == 422, r.text


def test_f6r_residual_surrogate_variant_matrix(hub):
    # Sibling variants of F6r-residual: every envelope field, direct
    # bus/storage entry (remote-MCP recipient, republish), group-chat
    # text, MCP status reason, stored group poison. None may 500 or
    # persist a raw lone surrogate; degradation is U+FFFD, valid
    # pairs combine.
    lone, low, fffd = "\ud800", "\udc00", "\ufffd"
    pair = "\ud83d\ude00"  # valid pair -> U+1F600

    def raw_post(path, headers, payload):
        return hub.post(path, headers={**headers,
                                       "Content-Type": "application/json"},
                        content=json.dumps(payload).encode("utf-8"))

    # Envelope normalization: all string fields, not just payload.
    from app.messaging import build_envelope
    env = build_envelope(
        tenant_id=f"t{lone}", sender_agent_id=f"s{lone}",
        recipient_agent_id=f"r{low}", task_id=f"k{lone}",
        event_type=f"e{lone}", payload={"text": f"a{pair}b{lone}"},
        context_id=f"c{lone}", correlation_id=f"co{lone}",
        protocol=f"p{lone}", protocol_version=f"v{lone}",
        client_idempotency_key=f"i{lone}", trace_id=f"tr{lone}",
        level=f"normal{lone}")
    blob = json.dumps(env, ensure_ascii=False).encode("utf-8")
    assert fffd.encode("utf-8") in blob
    assert env["payload"]["text"] == "a\U0001f600b" + fffd
    for field in ("tenant_id", "sender_agent_id", "recipient_agent_id",
                  "task_id", "event_type", "context_id", "protocol",
                  "level"):
        assert lone not in env[field] and low not in env[field], field

    # Direct storage entry with a poisoned envelope (republish /
    # remote-MCP recipient shape): stored degraded, reads clean.
    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "muse", "title": "f6r variant host", "level": "normal"})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    poison = build_envelope(
        tenant_id="tenant-a", sender_agent_id="muse",
        recipient_agent_id="wuse", task_id=task_id,
        event_type="reply", payload={"text": "seed"})
    poison.update({
        "sender_agent_id": f"muse{lone}",
        "recipient_agent_id": f"wuse{low}",
        "event_type": f"reply{lone}",
        "payload": {"text": f"direct{lone}poison",
                    f"k{lone}": [f"v{low}"]},
        "idempotency_key": f"direct{lone}key",
    })
    assert storage.insert_message(poison) is True
    assert lone not in poison["sender_agent_id"]  # caller dict cleaned
    listed = storage.list_messages(task_id)
    texts = [m["payload"].get("text") for m in listed]
    assert f"direct{fffd}poison" in texts
    r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text

    def raw_call(name, arguments):
        r = hub.post("/mcp", headers={**MUSE,
                                     "Content-Type": "application/json"},
                     content=json.dumps({
                         "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name,
                                    "arguments": arguments}}).encode())
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    # Remote-MCP send_message: surrogate text/event/recipient.
    err, payload = raw_call("send_message", {
        "recipient_agent_id": f"wuse{lone}", "task_id": task_id,
        "text": f"mcp{lone}text", "event_type": f"reply{low}"})
    assert err is False, payload
    assert payload["data"]["message"]["payload"]["text"] == f"mcp{fffd}text"
    r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text

    # Remote-MCP update_task_status: surrogate reason on cancel.
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "muse", "title": "f6r variant mcp cancel"})
    assert r.status_code == 200, r.text
    mcp_cancel_id = r.json()["task_id"]
    err, payload = raw_call("update_task_status", {
        "task_id": mcp_cancel_id, "status": "cancelled",
        "reason": f"mcp{lone}stop"})
    # CONFIRM tier may refuse ungranted; either way never a codec error.
    if err:
        assert "surrogate" not in json.dumps(payload).lower(), payload
    else:
        assert payload["data"]["task"]["failure_reason"] == f"mcp{fffd}stop"

    # Failed (not just cancelled) status reason, tenant key.
    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "wuse", "title": "f6r variant failed",
        "level": "normal"})
    assert r.status_code == 200, r.text
    failed_id = r.json()["task_id"]
    r = raw_post(f"/tasks/{failed_id}/status", ADMIN, {
        "status": "working"})
    assert r.status_code == 200, r.text
    r = raw_post(f"/tasks/{failed_id}/status", ADMIN, {
        "status": "failed", "reason": f"boom{low}here"})
    assert r.status_code == 200, r.text
    assert r.json()["failure_reason"] == f"boom{fffd}here"

    # Group-chat message text + mention surrogate: stored degraded,
    # timeline/read paths stay 200. Stored poison row also tolerated.
    gc = hub.post("/group-chats", headers=ADMIN, json={
        "name": "f6r-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-f6r-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    r = raw_post(f"/group-chats/{chat_id}/messages", ADMIN, {
        "text": f"group{lone}hi", "mentions": ["wuse"],
        "client_idempotency_key": "gm-f6r-1"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == f"group{fffd}hi"
    # Pattern-constrained client key: typed 422, never 500.
    r = raw_post(f"/group-chats/{chat_id}/messages", ADMIN, {
        "text": "x", "mentions": ["wuse"],
        "client_idempotency_key": f"gm{lone}2"})
    assert r.status_code == 422, r.text
    # Stored poison in the JSON columns (mentions/deliveries carry
    # ASCII-escaped surrogates that json.loads revives) is tolerated.
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_messages SET mentions = ?, deliveries = ? "
            "WHERE chat_id = ?",
            (json.dumps([f"wuse{lone}"]),
             json.dumps([{"agent_id": f"wuse{low}",
                          "reason": f"old{lone}plan"}]),
             chat_id))
        conn.commit()
    rows = storage.list_group_messages(chat_id)
    blob = json.dumps(rows, ensure_ascii=False).encode("utf-8")
    assert fffd.encode("utf-8") in blob


@pytest.mark.skip(reason="owner 2026-12-19: internal comms/dispatch no longer approval-gated")
def test_f6r_phase2_storage_boundary_variant_matrix(hub):
    # F6r-residual phase 2 (PR310 round 8): the task-creation storage
    # boundary was still raw -- MCP send_task surrogate title/body
    # crashed the sqlite bind AND burned the spent grant,
    # orchestration.create_task title/criteria crashed, group
    # create/rename name crashed, MCP post_blackboard crashed,
    # stored-poison reads 500d, audit detail crashed. One pool-layer
    # TEXT-bind sanitizer + tolerant text_factory must cover every
    # sibling: no codec error, no grant burn, degraded U+FFFD.
    lone, low, fffd = "\ud800", "\udc00", "\ufffd"

    def raw_post(path, headers, payload):
        return hub.post(path, headers={**headers,
                                       "Content-Type": "application/json"},
                        content=json.dumps(payload).encode("utf-8"))

    def raw_call(name, arguments, headers=None):
        r = hub.post("/mcp", headers={**(headers or MUSE),
                                      "Content-Type": "application/json"},
                     content=json.dumps({
                         "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name,
                                    "arguments": arguments}}).encode())
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    # 1. MCP send_task urgent granted spend, surrogate title/body/
    # criteria: executes once, task created degraded, grant spent
    # exactly once (not burned by a codec crash + retry refused).
    args = {"agent_id": "wuse", "title": f"phase2{lone}task",
            "body": f"body{low}text", "level": "urgent",
            "acceptance_criteria": f"crit{lone}eria"}
    err, payload = raw_call("send_task", args)
    assert err is True and payload["error"] == "approval_required", payload
    approval_id = payload["approval_id"]
    _grant(hub, approval_id)
    err, payload = raw_call("send_task", {**args, "approval_id": approval_id})
    assert err is False, payload
    assert _approval(hub, approval_id)["used"] == 1
    assert f"phase2{fffd}task" in _task_titles(hub)
    r = hub.get("/tasks", headers=ADMIN)
    assert r.status_code == 200, r.text
    created = [t for t in r.json() if t["title"] == f"phase2{fffd}task"]
    assert created and created[0]["acceptance_criteria"] == f"crit{fffd}eria"

    # 2. orchestration.create_task + direct storage.insert_task.
    from app import orchestration
    from app.messaging import now_iso
    task = orchestration.create_task(
        "tenant-a", "wuse", f"orch{lone}title",
        acceptance_criteria=f"orch{low}crit", body=f"orch{lone}body")
    assert task["title"] == f"orch{fffd}title"
    assert task["acceptance_criteria"] == f"orch{fffd}crit"
    tid, stored = storage.insert_task(
        f"direct{lone}id", "tenant-a", "wuse", f"direct{low}title",
        "submitted", now_iso(), now_iso(),
        acceptance_criteria=f"direct{lone}crit")
    assert stored is True
    got = storage.get_task(tid)
    assert got is not None and got["title"] == f"direct{fffd}title"
    assert got["acceptance_criteria"] == f"direct{fffd}crit"
    json.dumps(got, ensure_ascii=False).encode("utf-8")

    # 3. Group create + rename surrogate name.
    gc = raw_post("/group-chats", ADMIN, {
        "name": f"room{lone}one", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-phase2-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    assert gc.json()["name"] == f"room{fffd}one"
    rn = raw_post(f"/group-chats/{chat_id}/rename", ADMIN,
                  {"name": f"room{low}two"})
    assert rn.status_code == 200, rn.text
    assert rn.json()["name"] == f"room{fffd}two"
    r = hub.get("/group-chats", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert f"room{fffd}two" in [c["name"] for c in r.json()]

    # 4. MCP post_blackboard surrogate content/title + REST sibling.
    err, payload = raw_call("post_blackboard", {
        "content": f"board{lone}fact", "title": f"bt{low}itle",
        "kind": "fact"})
    assert err is False, payload
    # REST sibling: pydantic-constrained fields answer a typed 422
    # (never a codec 500); MCP path above is the degraded-200 path.
    r = raw_post("/blackboard", ADMIN, {
        "content": f"rest{lone}board", "title": "phase2", "kind": "fact"})
    assert r.status_code in (200, 422), r.text
    r = hub.get("/blackboard", headers=ADMIN)
    assert r.status_code == 200, r.text
    contents = [p["content"] for p in r.json()["posts"]] \
        if isinstance(r.json(), dict) else [p["content"] for p in r.json()]
    assert f"board{fffd}fact" in contents

    # 5. Audit detail with surrogate hub_task_id/target/detail.
    from app import observability as audit
    entry = audit.record("tenant-a", "task.create", f"hub{lone}task",
                         {"hub_task_id": f"hub{low}task",
                          "note": f"audit{lone}note"})
    assert entry["target"] == f"hub{fffd}task"
    rows = storage.list_audit(limit=50, actor="tenant-a")
    blob = json.dumps(rows, ensure_ascii=False).encode("utf-8")
    assert f"hub{fffd}task".encode("utf-8") in blob

    # 6. Stored-poison reads: CESU-8 bytes in TEXT columns (the
    # pre-fix poison shape) degrade on every read path, never 500.
    poison = b"bad\xed\xa0\x80poison"
    with storage.connect() as conn:
        conn.execute("UPDATE tasks SET title = CAST(? AS TEXT), "
                     "failure_reason = CAST(? AS TEXT) WHERE task_id = ?",
                     (poison, poison, task["task_id"]))
        conn.execute("UPDATE group_chats SET name = CAST(? AS TEXT) "
                     "WHERE chat_id = ?", (poison, chat_id))
        conn.execute("UPDATE blackboard_posts SET content = "
                     "CAST(? AS TEXT) WHERE tenant_id = 'tenant-a'",
                     (poison,))
        conn.commit()
    got = storage.get_task(task["task_id"])
    assert got["title"] == f"bad{fffd}poison"
    assert got["failure_reason"] == f"bad{fffd}poison"
    assert storage.list_tasks(tenant_id="tenant-a")
    r = hub.get(f"/tasks/{task['task_id']}", headers=ADMIN)
    assert r.status_code == 200, r.text
    r = hub.get("/tasks", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert storage.get_group_chat(chat_id)["name"] == f"bad{fffd}poison"
    assert storage.list_group_chats("tenant-a")
    r = hub.get("/group-chats", headers=ADMIN)
    assert r.status_code == 200, r.text
    r = hub.get(f"/group-chats/{chat_id}/timeline", headers=ADMIN)
    assert r.status_code == 200, r.text
    posts = storage.list_blackboard_posts("tenant-a")
    assert posts and all(p["content"] == f"bad{fffd}poison" for p in posts)
    r = hub.get("/blackboard", headers=ADMIN)
    assert r.status_code == 200, r.text


def test_f6r_round9_blob_storage_class_variant_matrix(hub):
    # PR310 round 9: TEXT columns holding BLOB storage-class values
    # (raw sqlite write / bytes bind) read back as bytes --
    # text_factory never fires -- and 500d tasks/group/blackboard/
    # messages reads. Field-aware coercion at the pool row factory
    # + clean_surrogates_deep + tolerant stored-JSON loads must
    # cover every sibling, while the one legitimate BLOB column
    # (artifact_chunks.data) keeps its exact bytes.
    fffd = "�"
    # (blob bytes, expected degraded text)
    text_variants = [
        (b"\xff\xfe", fffd + fffd),                    # invalid UTF-8
        (b"bad\xed\xa0\x80poison", f"bad{fffd}poison"),  # CESU-8 lone
        ("héllo".encode("utf-8"), "héllo"),             # valid UTF-8
        (b"\xed\xa0\xbd\xed\xb8\x80", "\U0001f600"),    # CESU pair
        (b"", ""),                                      # empty blob
    ]

    r = hub.post("/tasks", headers=ADMIN, json={
        "agent_id": "muse", "title": "blob host", "level": "normal"})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    r = hub.post(f"/tasks/{task_id}/messages", headers=MUSE_REST, json={
        "sender_agent_id": "muse", "recipient_agent_id": "wuse",
        "event_type": "reply", "level": "normal",
        "payload": {"text": "blob msg host"}})
    assert r.status_code == 200, r.text
    gc = hub.post("/group-chats", headers=ADMIN, json={
        "name": "blob-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-blob-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    r = hub.post(f"/group-chats/{chat_id}/messages", headers=ADMIN, json={
        "text": "blob group host", "mentions": ["wuse"],
        "client_idempotency_key": "gm-blob-1"})
    assert r.status_code == 200, r.text
    r = hub.post("/blackboard", headers=MUSE_REST, json={
        "content": "blob board host", "title": "bt", "kind": "fact",
        "mentions": []})
    assert r.status_code == 200, r.text
    storage.insert_approval(
        "blob-approval-1", "tenant-a", "mcp.send_task", "task:x",
        "muse", "seeded", "pending",
        datetime.now(timezone.utc).isoformat())

    for blob, expected in text_variants:
        with storage.connect() as conn:
            # No CAST: bytes bind stores BLOB class in TEXT columns.
            conn.execute(
                "UPDATE tasks SET title = ?, failure_reason = ? "
                "WHERE task_id = ?", (blob, blob, task_id))
            conn.execute("UPDATE group_chats SET name = ? "
                         "WHERE chat_id = ?", (blob, chat_id))
            conn.execute("UPDATE blackboard_posts SET content = ?, "
                         "title = ? WHERE tenant_id = 'tenant-a'",
                         (blob, blob))
            conn.execute("UPDATE group_messages SET text = ? "
                         "WHERE chat_id = ?", (blob, chat_id))
            conn.execute("UPDATE approvals SET reason = ?, target = ? "
                         "WHERE approval_id = 'blob-approval-1'",
                         (blob, blob))
            conn.commit()
            kind = conn.execute(
                "SELECT typeof(title) FROM tasks WHERE task_id = ?",
                (task_id,)).fetchone()[0]
        assert kind == "blob", kind
        got = storage.get_task(task_id)
        assert got["title"] == expected, (blob, got["title"])
        assert got["failure_reason"] == expected
        assert storage.list_tasks(tenant_id="tenant-a")
        for path in (f"/tasks/{task_id}", "/tasks", "/group-chats",
                     f"/group-chats/{chat_id}/timeline", "/blackboard",
                     "/approvals", "/approvals/blob-approval-1",
                     f"/tasks/{task_id}/ledger",
                     f"/tasks/{task_id}/timeline"):
            r = hub.get(path, headers=ADMIN)
            assert r.status_code == 200, (blob, path, r.text)
        assert storage.get_group_chat(chat_id)["name"] == expected
        posts = storage.list_blackboard_posts("tenant-a")
        assert posts and all(p["content"] == expected for p in posts)
        rows = storage.list_group_messages(chat_id)
        assert rows and rows[0]["text"] == expected
        json.dumps(got, ensure_ascii=False).encode("utf-8")

    # JSON columns, BLOB class: invalid bytes, CESU bytes, valid
    # JSON bytes, and JSON-escape surrogate poison as bytes.
    json_variants = [
        (b"\xff\xfe", None),                       # unparseable
        (b"bad\xed\xa0\x80poison", None),          # unparseable
        (b'{"text": "blob json ok"}', "blob json ok"),
        (json.dumps({"text": "esc\ud800ape"}).encode(), f"esc{fffd}ape"),
        (b'{"text": "caf\xc3\xa9"}', "café"),
    ]
    for blob, text in json_variants:
        with storage.connect() as conn:
            conn.execute("UPDATE messages SET payload = ? "
                         "WHERE task_id = ?", (blob, task_id))
            conn.execute("UPDATE group_messages SET mentions = ?, "
                         "deliveries = ? WHERE chat_id = ?",
                         (blob, blob, chat_id))
            conn.execute("UPDATE blackboard_posts SET mentions_json = ? "
                         "WHERE tenant_id = 'tenant-a'", (blob,))
            conn.execute("UPDATE task_ledger SET detail_json = ? "
                         "WHERE task_id = ?", (blob, task_id))
            conn.execute("UPDATE hub_events SET envelope_json = ? "
                         "WHERE tenant_id = 'tenant-a'", (blob,))
            conn.commit()
        msgs = storage.list_messages(task_id)
        assert msgs, blob
        if text is None:
            assert msgs[0]["payload"] == {"_unparseable_payload": True}
        else:
            assert msgs[0]["payload"]["text"] == text, msgs[0]["payload"]
        r = hub.get(f"/tasks/{task_id}/messages", headers=ADMIN)
        assert r.status_code == 200, (blob, r.text)
        r = hub.get(f"/tasks/{task_id}/ledger", headers=ADMIN)
        assert r.status_code == 200, (blob, r.text)
        r = hub.get("/blackboard", headers=ADMIN)
        assert r.status_code == 200, (blob, r.text)
        r = hub.get(f"/group-chats/{chat_id}/timeline", headers=ADMIN)
        assert r.status_code == 200, (blob, r.text)
        rows = storage.list_group_messages(chat_id)
        json.dumps(rows, ensure_ascii=False).encode("utf-8")
        ledger = storage.list_task_ledger("tenant-a", task_id)
        json.dumps(ledger, ensure_ascii=False).encode("utf-8")

    # Legitimate BLOB column: artifact chunk bytes roundtrip exact,
    # including invalid-UTF-8 binary (never text-coerced).
    from app.messaging import now_iso
    raw = bytes(range(256)) + b"\xff\xfe\xed\xa0\x80"
    storage.insert_artifact("blob-art-1", task_id, "tenant-a",
                            "application/octet-stream", len(raw), None)
    storage.insert_artifact_chunk(
        "blob-chunk-1", "blob-art-1", task_id, "tenant-a", 0,
        "0" * 64, len(raw), "application/octet-stream", True, raw)
    chunks = storage.list_artifact_chunks("blob-art-1")
    assert chunks[0]["data"] == raw
    assert isinstance(chunks[0]["data"], bytes)

    # Unit matrix: clean/deep/loads over bytes shapes.
    from app.messaging import (clean_surrogates, clean_surrogates_deep,
                               loads_stored_json)
    assert clean_surrogates(b"\xff") == fffd
    assert clean_surrogates(bytearray(b"ok")) == "ok"
    assert clean_surrogates(memoryview(b"ok")) == "ok"
    assert clean_surrogates(None) is None
    assert clean_surrogates(7) == 7
    assert clean_surrogates_deep({b"k\xff": [b"v\xfe"]}) == \
        {f"k{fffd}": [f"v{fffd}"]}
    assert loads_stored_json(b'{"a": 1}', {}) == {"a": 1}
    assert loads_stored_json(b"\xff\xfe", {"m": 1}) == {"m": 1}
    assert loads_stored_json("not json", []) == []
    assert loads_stored_json(None, []) == []
    assert loads_stored_json("", {}) == {}
    assert loads_stored_json({"a": 1}, {}) == {"a": 1}
    _ = now_iso


def test_round10_stored_json_escape_element_fleet_matrix(hub):
    # PR310 round 10 (wuse B1-B3): JSON-escape lone surrogates revive
    # on loads -- cleaning must live in loads_stored_json itself, not
    # with callers; list columns need element-type filtering
    # (mentions list[str], deliveries list[dict]); fleet state_json
    # invalid JSON must degrade to an empty board, never 500.
    from app.messaging import loads_stored_json
    fffd = "�"
    esc = "\\ud800"  # literal escape in stored JSON text

    # --- loader unit matrix: escape poison, keys, nesting, bytes,
    # already-parsed, element types, wrong shapes, defaults.
    for raw in (f'{{"a{esc}b": ["x{esc}y", {{"k": "v{esc}"}}]}}',
                f'{{"a{esc}b": ["x{esc}y", {{"k": "v{esc}"}}]}}'.encode()):
        got = loads_stored_json(raw, {})
        assert got == {f"a{fffd}b": [f"x{fffd}y", {"k": f"v{fffd}"}]}, got
        json.dumps(got, ensure_ascii=False).encode("utf-8")
    assert loads_stored_json({"a": "x\ud800y"}, {}) == {"a": f"x{fffd}y"}
    assert loads_stored_json(["x\ud800y"], []) == [f"x{fffd}y"]
    assert loads_stored_json("not json", {"m": "x\ud800y"}) == \
        {"m": f"x{fffd}y"}
    for raw, expected in (
            ('[1, 2]', []), ('[null]', []), ('[true]', []),
            ('[{"x": 1}]', []), ('[["a"]]', []), ('[1.5]', []),
            ('["wuse", 1, null, {"x": 1}, ["a"], true, "muse"]',
             ["wuse", "muse"]),
            (f'["a{esc}b"]', [f"a{fffd}b"]),
            ('{"a": 1}', []), ('"str"', []), ('7', []), ('null', [])):
        assert loads_stored_json(raw, [], str) == expected, raw
        assert loads_stored_json(raw.encode(), [], str) == expected, raw
    for raw, expected in (
            ('["wuse"]', []), ('[1, 2]', []), ('[null]', []),
            ('[{"agent_id": "wuse"}, "x", 1, null]',
             [{"agent_id": "wuse"}]),
            (f'[{{"agent_id": "a{esc}b"}}]', [{"agent_id": f"a{fffd}b"}]),
            ('{"a": 1}', [])):
        assert loads_stored_json(raw, [], dict) == expected, raw
    # mentions None-default shape: empty stays None, wrong shape and
    # non-str elements degrade, never a join-crashing list.
    assert loads_stored_json(None, None, str) is None
    assert loads_stored_json("", None, str) is None
    assert loads_stored_json('{"a": 1}', None, str) is None
    assert loads_stored_json('[1, "wuse"]', None, str) == ["wuse"]
    # Deeply nested stored JSON: parser/cleaner recursion degrades
    # to the empty shape instead of RecursionError 500.
    deep = '{"a":' + "[" * 2000 + "]" * 2000 + "}"
    assert loads_stored_json(deep, {}) == {}
    assert loads_stored_json(deep.encode(), {}) == {}
    # Legacy plaintext message payload keeps its report text.
    from app.group_collab import _stored_payload
    assert _stored_payload("plain report") == "plain report"
    assert _stored_payload('{"text": "hi"}') == {"text": "hi"}
    assert _stored_payload(b"plain \xff") == "plain \ufffd"

    # --- seed one host row per named B1 site.
    now = datetime.now(timezone.utc).isoformat()
    gc = hub.post("/group-chats", headers=ADMIN, json={
        "name": "r10-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-r10-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    r = hub.post(f"/group-chats/{chat_id}/messages", headers=ADMIN, json={
        "text": "r10 host", "mentions": ["wuse"],
        "client_idempotency_key": "gm-r10-1"})
    assert r.status_code == 200, r.text
    r = hub.post("/blackboard", headers=MUSE_REST, json={
        "content": "r10 board host", "title": "bt", "kind": "fact",
        "mentions": []})
    assert r.status_code == 200, r.text
    # group_collab tables are created lazily on first read.
    for path in (f"/group-chats/{chat_id}/shared-context",
                 f"/group-chats/{chat_id}/collab-runs"):
        r = hub.get(path, headers=ADMIN)
        assert r.status_code == 200, (path, r.text)
    from app.storage import job_queue as _jq
    with storage.connect() as conn:
        conn.executescript(_jq.SCHEMA)  # hub_jobs is created lazily
        conn.execute(
            "INSERT INTO budget_events (id, tenant_id, event_type, "
            "detail, created_at) VALUES ('r10-budget', 'tenant-a', "
            "'cost', '{}', ?)", (now,))
        conn.execute(
            "INSERT INTO agent_cards (agent_id, tenant_id, card_json, "
            "verification_state, created_at, updated_at) VALUES "
            "('muse', 'tenant-a', '{}', 'VERIFIED', ?, ?)", (now, now))
        conn.execute(
            "INSERT INTO task_handoffs (handoff_id, tenant_id, task_id, "
            "agent_id, artifacts_json, created_at) VALUES "
            "('r10-handoff', 'tenant-a', 't-r10', 'muse', '[]', ?)",
            (now,))
        conn.execute(
            "INSERT INTO group_shared_context (chat_id, tenant_id, "
            "version, entries_json, updated_at) VALUES "
            "(?, 'tenant-a', 1, '[]', ?)", (chat_id, now))
        conn.execute(
            "INSERT INTO group_collab_runs (run_id, chat_id, tenant_id, "
            "mode, status, goal, plan_json, client_idempotency_key, "
            "created_at, updated_at) VALUES ('r10-run', ?, 'tenant-a', "
            "'parallel', 'done', 'g', '[]', 'r10-run-key', ?, ?)",
            (chat_id, now, now))
        conn.execute(
            "INSERT INTO hub_jobs (job_id, kind, payload, run_after, "
            "created_at, updated_at) VALUES ('r10-job', 'k', '{}', "
            "?, ?, ?)", (now, now, now))
        conn.execute(
            "INSERT INTO webhook_keys (kid, tenant_id, alg, "
            "public_key_jwk, status, valid_from, valid_until, "
            "created_at) VALUES ('r10-kid', 'tenant-a', 'EdDSA', '{}', "
            "'ACTIVE', ?, ?, ?)", (now, now, now))
        conn.execute(
            "INSERT INTO adapter_runs (run_id, tenant_id, agent_id, "
            "response_tier, prompt, status, usage, identity_memory_ids, "
            "created_at, updated_at) VALUES ('r10-adapter', 'tenant-a', "
            "'muse', 'realtime', 'p', 'done', '{}', '[]', ?, ?)",
            (now, now))
        conn.commit()

    # B1: escape poison in every named site, TEXT and BLOB class.
    dict_poison = f'{{"note": "x{esc}y"}}'
    list_poison = f'[{{"note": "x{esc}y"}}]'
    ids_poison = f'["a{esc}b"]'
    for wrap in (lambda s: s, lambda s: s.encode()):
        with storage.connect() as conn:
            conn.execute("UPDATE budget_events SET detail = ? "
                         "WHERE id = 'r10-budget'", (wrap(dict_poison),))
            conn.execute("UPDATE agent_cards SET card_json = ? "
                         "WHERE agent_id = 'muse'", (wrap(dict_poison),))
            conn.execute("UPDATE task_handoffs SET artifacts_json = ? "
                         "WHERE handoff_id = 'r10-handoff'",
                         (wrap(ids_poison),))
            conn.execute("UPDATE group_shared_context SET "
                         "entries_json = ? WHERE chat_id = ?",
                         (wrap(f'[{{"text": "x{esc}y"}}]'), chat_id))
            conn.execute("UPDATE group_collab_runs SET plan_json = ? "
                         "WHERE run_id = 'r10-run'", (wrap(dict_poison),))
            conn.execute("UPDATE hub_jobs SET payload = ? "
                         "WHERE job_id = 'r10-job'", (wrap(dict_poison),))
            conn.execute("UPDATE webhook_keys SET public_key_jwk = ? "
                         "WHERE kid = 'r10-kid'", (wrap(dict_poison),))
            conn.execute("UPDATE adapter_runs SET usage = ?, "
                         "identity_memory_ids = ? "
                         "WHERE run_id = 'r10-adapter'",
                         (wrap(dict_poison), wrap(ids_poison)))
            conn.commit()
        for path in ("/budgets/tenant-a/events",
                     "/agents/muse/card/verification",
                     "/agents/muse/handoff/latest",
                     f"/group-chats/{chat_id}/shared-context",
                     f"/group-chats/{chat_id}/collab-runs"):
            r = hub.get(path, headers=ADMIN)
            assert r.status_code == 200, (path, r.text)
            assert fffd in r.text, (path, r.text)
        r = hub.get(f"/group-chats/{chat_id}/collab-runs", headers=ADMIN)
        assert r.json()["runs"][0]["plan"] == {"note": f"x{fffd}y"}, r.text
        # Function-level sites (job / webhook / adapter render).
        from app import api_adapter
        from app.storage import job_queue
        job = job_queue.get("r10-job")
        assert job["payload"] == {"note": f"x{fffd}y"}, job
        key = storage.get_webhook_key("r10-kid")
        assert key["public_key_jwk"] == {"note": f"x{fffd}y"}, key
        with storage.connect() as conn:
            row = conn.execute(
                "SELECT * FROM adapter_runs WHERE run_id = 'r10-adapter'"
            ).fetchone()
        view = api_adapter._public_run(row)
        assert view["usage"] == {"note": f"x{fffd}y"}, view
        assert view["identity_memory_ids"] == [f"a{fffd}b"], view
        json.dumps(view, ensure_ascii=False).encode("utf-8")

    # B3: element-type poison, TEXT and BLOB class.
    element_variants = ['[1, 2]', '[null]', '[true]', '[{"x": 1}]',
                        '[["a"]]', '[1.5]', '["wuse", 1, null]']
    for raw in element_variants:
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE blackboard_posts SET mentions_json = ? "
                    "WHERE tenant_id = 'tenant-a'", (wrap(raw),))
                conn.execute(
                    "UPDATE group_messages SET mentions = ?, "
                    "deliveries = ? WHERE chat_id = ?",
                    (wrap(raw), wrap(raw), chat_id))
                conn.commit()
            for path in ("/classroom/brief", "/blackboard",
                         f"/group-chats/{chat_id}/timeline"):
                r = hub.get(path, headers=ADMIN)
                assert r.status_code == 200, (raw, path, r.text)
            posts = storage.list_blackboard_posts("tenant-a")
            assert all(isinstance(m, str)
                       for p in posts for m in p["mentions"]), posts
            rows = storage.list_group_messages(chat_id)
            assert all(isinstance(m, str)
                       for row in rows for m in (row["mentions"] or []))
            assert all(isinstance(d, dict)
                       for row in rows for d in row["deliveries"]), rows
    # Valid mixed deliveries keep dict entries (escape-cleaned).
    with storage.connect() as conn:
        conn.execute(
            "UPDATE group_messages SET deliveries = ? WHERE chat_id = ?",
            (f'[{{"agent_id": "a{esc}b"}}, "wuse", 1]', chat_id))
        conn.commit()
    rows = storage.list_group_messages(chat_id)
    assert rows[0]["deliveries"] == [{"agent_id": f"a{fffd}b"}], rows
    r = hub.get(f"/group-chats/{chat_id}/timeline", headers=ADMIN)
    assert r.status_code == 200, r.text

    # B3 key-shape: dict elements missing consumer-indexed keys.
    for raw in ('[{"note": "x"}]', '[{"text": 7}]', '[{"text": null}]',
                '[{"text": "ok"}, {"note": 1}, "x"]'):
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE group_shared_context SET entries_json = ? "
                    "WHERE chat_id = ?", (wrap(raw), chat_id))
                conn.commit()
            r = hub.get(f"/group-chats/{chat_id}/shared-context",
                        headers=ADMIN)
            assert r.status_code == 200, (raw, r.text)
            assert all(isinstance(e.get("text"), str)
                       for e in r.json()["entries"]), r.text
    from app.workflows import _loads, _is_artifact
    good = {"artifact_id": "a1", "link": "/x", "sha256": "s",
            "content_type": "text/plain", "total_size": 3}
    assert _loads(json.dumps([good, {"artifact_id": "a2"}, "x", 1]),
                  [], _is_artifact) == [good]
    assert _loads('[{"artifact_id": "a2"}]', [], _is_artifact) == []

    # B2: fleet state_json invalid / wrong-shape, TEXT and BLOB.
    for raw in ("not json", "{bad", "", "[1, 2]", "7", '"str"', "null",
                b"not json", b"\xff\xfe", b"[1, 2]", b""):
        with storage.connect() as conn:
            conn.execute(
                "INSERT INTO fleet_boards (tenant_id, version, "
                "state_json, updated_at) VALUES ('tenant-a', 1, ?, ?) "
                "ON CONFLICT(tenant_id) DO UPDATE SET state_json = "
                "excluded.state_json", (raw, now))
            conn.commit()
        r = hub.get("/fleet/board", headers=ADMIN)
        assert r.status_code == 200, (raw, r.text)
        assert r.json()["tasks"] == [], (raw, r.text)


def test_round11_nonfinite_inner_poison_workflow_matrix(hub):
    # PR310 round 11 (wuse B1-R1/B3-R1/B3-R2): non-finite numerics
    # must degrade in the loader pipeline (render 500 class);
    # acceptance.artifact_shas inner list[str]; workflow definition
    # snapshot inner shape validated/normalized with template
    # fallback + degraded view. Legitimate baseline zero false blocks.
    import copy
    import math

    from app import workflows as wf
    from app.messaging import clean_surrogates_deep, loads_stored_json

    def renderable(value):
        # Starlette JSONResponse uses allow_nan=False.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value

    # --- B1-R1 loader unit: literals, overflow, nesting, bytes,
    # already-parsed, poisoned default, top-level, element lists.
    for raw, expected in (
            ('{"a": NaN}', {"a": None}),
            ('{"a": Infinity}', {"a": None}),
            ('{"a": -Infinity}', {"a": None}),
            ('{"a": 1e999}', {"a": None}),
            ('{"a": -1e999}', {"a": None}),
            ('{"a": {"b": -Infinity}}', {"a": {"b": None}}),
            ('{"a": [1, NaN, {"b": Infinity}]}',
             {"a": [1, None, {"b": None}]})):
        assert renderable(loads_stored_json(raw, {})) == expected, raw
        assert renderable(loads_stored_json(raw.encode(), {})) == expected, raw
    for raw in ('[NaN]', '[Infinity, 1]', '[1e999]'):
        got = renderable(loads_stored_json(raw, []))
        assert got[0] is None, raw
        assert renderable(loads_stored_json(raw.encode(), []))[0] is None, raw
    assert loads_stored_json('NaN', None) is None
    assert loads_stored_json('Infinity', {}) == {}
    assert loads_stored_json({"a": float("nan")}, {}) == {"a": None}
    assert loads_stored_json([float("inf"), 1], []) == [None, 1]
    assert loads_stored_json("not json", {"a": float("-inf")}) == {"a": None}
    assert clean_surrogates_deep({"a": [float("nan")]}) == {"a": [None]}
    # Finite baseline untouched (incl. extremes and -0.0 sign).
    baseline = {"a": 1e308, "b": -0.0, "c": 7, "d": "中文", "e": [1.5, True, None]}
    got = loads_stored_json(json.dumps(baseline), {})
    assert got == baseline and math.copysign(1, got["b"]) == -1, got
    assert loads_stored_json(baseline, {}) == baseline
    # Same-class copies: mcp_policy + octopus fleet models pipelines.
    assert mcp_policy.clean_surrogates_deep({"a": float("nan")}) == {"a": None}
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from octopus.fleet.models import clean_surrogates_deep as fleet_clean
    assert fleet_clean({"a": [float("inf")]}) == {"a": [None]}
    assert fleet_clean(baseline) == baseline

    # --- B1-R1 endpoint-confirmed sites, TEXT + BLOB.
    now = datetime.now(timezone.utc).isoformat()
    gc = hub.post("/group-chats", headers=ADMIN, json={
        "name": "r11-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": "gc-r11-1"})
    assert gc.status_code == 200, gc.text
    chat_id = gc.json()["chat_id"]
    r = hub.get(f"/group-chats/{chat_id}/collab-runs", headers=ADMIN)
    assert r.status_code == 200, r.text  # lazily creates collab tables
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO agent_cards (agent_id, tenant_id, card_json, "
            "verification_state, created_at, updated_at) VALUES "
            "('muse', 'tenant-a', '{}', 'VERIFIED', ?, ?)", (now, now))
        conn.execute(
            "INSERT INTO group_collab_runs (run_id, chat_id, tenant_id, "
            "mode, status, goal, plan_json, client_idempotency_key, "
            "created_at, updated_at) VALUES ('r11-run', ?, 'tenant-a', "
            "'parallel', 'done', 'g', '{}', 'r11-run-key', ?, ?)",
            (chat_id, now, now))
        conn.commit()
    for raw in ('{"note": NaN}', '{"n": Infinity}', '{"n": 1e999}',
                '{"a": {"b": -Infinity}}'):
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute("UPDATE agent_cards SET card_json = ? "
                             "WHERE agent_id = 'muse'", (wrap(raw),))
                conn.execute("UPDATE group_collab_runs SET plan_json = ? "
                             "WHERE run_id = 'r11-run'", (wrap(raw),))
                conn.commit()
            for path in ("/agents/muse/card/verification",
                         f"/group-chats/{chat_id}/collab-runs"):
                r = hub.get(path, headers=ADMIN)
                assert r.status_code == 200, (raw, path, r.text)
                renderable(r.json())
    # Fleet board inner non-finite (state_json dict-inner sibling).
    for raw in ('{"tasks": [], "seq": NaN}', '{"tasks": [{"id": "t", "priority": Infinity}]}'):
        with storage.connect() as conn:
            conn.execute(
                "INSERT INTO fleet_boards (tenant_id, version, "
                "state_json, updated_at) VALUES ('tenant-a', 1, ?, ?) "
                "ON CONFLICT(tenant_id) DO UPDATE SET state_json = "
                "excluded.state_json", (raw, now))
            conn.commit()
        r = hub.get("/fleet/board", headers=ADMIN)
        assert r.status_code == 200, (raw, r.text)
        renderable(r.json())

    # --- B3-R1 acceptance inner artifact_shas (+ siblings).
    for raw, expected in (
            ('{"artifact_shas": 123}', []),
            ('{"artifact_shas": [1, "a"]}', ["a"]),
            ('{"artifact_shas": "abc"}', []),
            ('{"artifact_shas": {"a": 1}}', []),
            ('{"artifact_shas": [["a"], null, true, "b"]}', ["b"]),
            ('{"artifact_shas": ["a", "b"]}', ["a", "b"]),
            ('{}', []), ('{"artifact_shas": null}', [])):
        assert wf._loads_acceptance(raw)["artifact_shas"] == expected, raw
        assert wf._loads_acceptance(raw.encode())["artifact_shas"] == expected, raw
    poisoned = wf._loads_acceptance(
        '{"artifact_shas": 123, "problems": 7, "checklist": "x", "review": [1]}')
    assert poisoned["problems"] == [] and poisoned["checklist"] == []
    assert poisoned["review"] == {}
    # _evaluate path (attempt>1, verified artifacts): poisoned
    # previous shas must not TypeError in sorted(previous).
    step_def = wf._normalize_workflow(copy.deepcopy(wf.TEMPLATES[0]))["steps"][0]
    for raw in ('{"artifact_shas": 123}', '{"artifact_shas": [1, "a"]}',
                '{"artifact_shas": "abc"}', '{"artifact_shas": {"x": 1}}'):
        step = {"attempt": 2, "acceptance": raw}
        task = {"task_id": "t-r11", "agent_id": "muse",
                "report_message_id": None}
        result, verified = wf._evaluate(step, step_def, task)
        assert isinstance(result["artifact_shas"], list), raw
        renderable(result)

    # --- B3-R2 workflow definition snapshot inner shape.
    good_step = {"order": 1, "name": "s", "role": "researcher",
                 "input_from": "user_input",
                 "prompt_template": "目标：{user_input}",
                 "acceptance": {"artifact_required": True,
                                "checklist": ["c"], "reviewer": "reviewer"},
                 "retry_max": 1,
                 "budget_guard": {"task_class": "NON_ESSENTIAL",
                                  "cost_cents": 0, "paid": False},
                 "on_fail": "retry"}
    def snap(**step_over):
        step = copy.deepcopy(good_step)
        step.update(step_over)
        return {"id": "pilot-research-produce", "name": "snap",
                "version": 1, "steps": [step]}

    # Structural poison -> None (fallback), field poison -> repaired.
    assert wf._normalize_workflow({"steps": "abc"}) is None
    assert wf._normalize_workflow({"steps": []}) is None
    assert wf._normalize_workflow({"steps": ["abc"]}) is None
    assert wf._normalize_workflow({"steps": [dict(good_step, role=None)]}) is None
    for missing in ("role", "prompt_template"):
        step = {k: v for k, v in good_step.items() if k != missing}
        assert wf._normalize_workflow({"steps": [step]}) is None, missing
    for missing in ("on_fail", "input_from", "retry_max", "acceptance",
                    "budget_guard", "name", "order"):
        step = {k: v for k, v in good_step.items() if k != missing}
        normalized = wf._normalize_workflow({"steps": [step]})
        assert normalized is not None, missing
        assert wf._max_attempts(normalized["steps"][0]) >= 1
        assert wf._roles(normalized), missing
    for retry, expected_max in (("x", 2), (-3, 1), (1.9, 2), (99, 2),
                                (None, 2), (True, 2), ({"a": 1}, 2), ("0", 1)):
        normalized = wf._normalize_workflow(snap(retry_max=retry))
        assert wf._max_attempts(normalized["steps"][0]) == expected_max, retry
    for acceptance in ("x", [1], 123, {"checklist": "abc", "reviewer": 7},
                       {"checklist": [1, "ok"], "reviewer": None}):
        normalized = wf._normalize_workflow(snap(acceptance=acceptance))
        assert normalized is not None, acceptance
        wf._reviewer_role(normalized["steps"][0])  # never raises
    assert wf._reviewer_role({"acceptance": "x"}) is None
    assert wf._max_attempts({"on_fail": "retry", "retry_max": "x"}) == 2
    assert wf._max_attempts(None) == 1 and wf._roles(None) == []
    # Legitimate templates: normalized steps keep role/prompt/checklist.
    for template in wf.TEMPLATES:
        normalized = wf._normalize_workflow(copy.deepcopy(template))
        assert [s["role"] for s in normalized["steps"]] == \
            [s["role"] for s in template["steps"]]
        assert [s["acceptance"]["checklist"] for s in normalized["steps"]] == \
            [s["acceptance"]["checklist"] for s in template["steps"]]

    # Run view: poisoned snapshot falls back to built-in template;
    # unknown workflow + empty-steps snapshot degrades, never 500.
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO workflow_runs (run_id, tenant_id, workflow_id, "
            "workflow_version, goal, bindings, status, current_step_index, "
            "created_by, client_idempotency_key, created_at, updated_at, "
            "definition) VALUES ('r11-wf', 'tenant-a', "
            "'pilot-research-produce', 1, 'g', '{}', 'failed', 0, '', "
            "'r11-wf-key', ?, ?, '{}')", (now, now))
        conn.execute(
            "INSERT INTO workflow_steps (run_id, step_order, name, role, "
            "agent_id, status, attempt, acceptance, artifacts, updated_at) "
            "VALUES ('r11-wf', 1, '研究', 'researcher', 'muse', 'failed', "
            "2, '{}', '[]', ?)", (now,))
        conn.commit()
    definitions = [
        '{"steps": "abc"}',
        '{"steps": []}',
        json.dumps({"steps": [{k: v for k, v in good_step.items()
                               if k != "role"}]}),
        json.dumps(snap(retry_max="x")),
        json.dumps(snap(retry_max=-1)),
        json.dumps(snap(acceptance="poison")),
        '{"steps": [{"role": "researcher", "prompt_template": "p", "retry_max": NaN}]}',
    ]
    for definition in definitions:
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute("UPDATE workflow_runs SET definition = ?, "
                             "bindings = ? WHERE run_id = 'r11-wf'",
                             (wrap(definition),
                              '{"researcher": {"x": 1}, "reviewer": "wuse"}'))
                conn.execute("UPDATE workflow_steps SET acceptance = ? "
                             "WHERE run_id = 'r11-wf'",
                             ('{"artifact_shas": [1, "a"], "problems": 7}',))
                conn.commit()
            r = hub.get("/workflow-runs/r11-wf", headers=ADMIN)
            assert r.status_code == 200, (definition, r.text)
            body = renderable(r.json())
            assert body["steps"][0]["acceptance"]["artifact_shas"] == ["a"], body
            assert body["agents"] == {"reviewer": "wuse"}, body
            r = hub.get("/workflow-runs", headers=ADMIN)
            assert r.status_code == 200, r.text
            renderable(r.json())
    # Unknown workflow, no template to fall back to: degraded view.
    with storage.connect() as conn:
        conn.execute("UPDATE workflow_runs SET workflow_id = 'gone', "
                     "definition = ? WHERE run_id = 'r11-wf'",
                     ('{"steps": []}',))
        conn.commit()
    r = hub.get("/workflow-runs/r11-wf", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["steps"][0]["max_attempts"] >= 1, r.text
    # advance/reconcile on poisoned definition: no-op, never 500.
    r = hub.post("/workflow-runs/r11-wf/reconcile", headers=ADMIN, json={})
    assert r.status_code == 200, r.text
    # Poisoned stored template: not listed, get -> 404, list renders.
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO workflow_templates (template_id, tenant_id, name, "
            "definition, created_by, created_at, updated_at) VALUES "
            "('r11-bad', 'tenant-a', 'bad', ?, '', ?, ?)",
            ('{"id": "r11-bad", "name": "bad", "steps": "abc"}', now, now))
        conn.commit()
    r = hub.get("/workflows", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert all(t.get("id") != "r11-bad" for t in r.json()), r.text
    renderable(r.json())
    r = hub.get("/workflows/r11-bad", headers=ADMIN)
    assert r.status_code == 404, r.text
    r = hub.get("/workflows/pilot-research-produce", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["steps"][0]["role"] == "researcher", r.text


def test_round12_artifact_numeric_bound_matrix(hub):
    # PR310 round 12 (wuse B1-R2): _is_artifact called
    # math.isfinite on an int total_size; a 401-digit int raised
    # OverflowError inside the loader predicate and
    # GET /workflow-runs/{id} 500ed. Magnitude bound (0..10**18)
    # now precedes isfinite (dispatch_score._duration_ok paradigm)
    # and the loader predicate fails closed. B1-R1/B3 keep-items
    # regressed below; legitimate baseline zero false blocks.
    import copy
    import math

    from app import workflows as wf
    from app.dispatch_score import _duration_ok
    from app.messaging import loads_stored_json

    def artifact(size, **over):
        item = {"artifact_id": "a1", "link": "/x", "sha256": "s",
                "content_type": "text/plain", "total_size": size}
        item.update(over)
        return item

    good = artifact(3)
    # Legitimate sizes keep (incl. both bounds and -0.0).
    for size in (0, 3, 10 ** 18, 1e18, 0.0, -0.0, 1.5):
        assert wf._is_artifact(artifact(size)), size
    # Poison sizes drop: huge int (401-digit / 10**400), negative,
    # finite-but-over-bound float, non-finite, str/bool/null/shape.
    bad_sizes = (int("9" * 401), 10 ** 400, -(10 ** 400), -1, -0.5,
                 10 ** 18 + 1, 1e308, 1e19, float("nan"), float("inf"),
                 float("-inf"), "3", True, False, None, [], {})
    for size in bad_sizes:
        assert not wf._is_artifact(artifact(size)), repr(size)[:40]
        # TEXT + BLOB + already-parsed: bad element dropped, the
        # legitimate sibling survives, never raises.
        raw = json.dumps([good, artifact(size)])
        assert wf._loads(raw, [], wf._is_artifact) == [good], raw[:80]
        assert wf._loads(raw.encode(), [], wf._is_artifact) == [good]
        assert wf._loads([good, artifact(size)], [],
                         wf._is_artifact) == [good]
    # Sibling string fields stay type-checked (B3-R1 keep-item).
    for over in ({"link": {"x": 1}}, {"sha256": 7},
                 {"artifact_id": None}, {"content_type": ["t"]}):
        assert not wf._is_artifact(artifact(3, **over)), over
    assert not wf._is_artifact({"artifact_id": "a2"})
    assert not wf._is_artifact("x") and not wf._is_artifact(None)

    # Loader predicate fail-closed: a raising predicate drops that
    # element only; an always-raising predicate drops all; TEXT,
    # BLOB and already-parsed forms alike.
    def flaky(item):
        if item == 2:
            raise OverflowError("int too large to convert to float")
        return True

    def always(item):
        raise ValueError("poison")

    for value in ("[1, 2, 3]", b"[1, 2, 3]", [1, 2, 3]):
        assert loads_stored_json(value, [], flaky) == [1, 3], value
        assert loads_stored_json(value, [], always) == [], value

    # Sibling numeric fields / isfinite call-site audit outcomes:
    # every other site is float-only or magnitude-bounded first.
    assert wf._safe_int(10 ** 400, 7, 0, 10 ** 9) == 10 ** 9
    assert wf._safe_int(-(10 ** 400), 7, 0, 10 ** 9) == 0
    assert wf._safe_int("9" * 401, 7, 0, 10 ** 9) == 10 ** 9
    assert wf._safe_int("9" * 5000, 7, 0, 10 ** 9) == 7
    assert wf._safe_int(float("nan"), 7) == 7
    assert wf._safe_int(float("inf"), 7) == 7
    assert wf._max_attempts({"on_fail": "retry",
                             "retry_max": 10 ** 400}) >= 1
    assert not _duration_ok(10 ** 400) and not _duration_ok(1e308)
    assert not _duration_ok(-1) and not _duration_ok(float("nan"))
    assert _duration_ok(0) and _duration_ok(60)

    # B1-R1 keep-item: generic loader still degrades non-finite
    # floats and leaves a finite 1e308 baseline untouched (the
    # 10**18 bound is artifact-specific, not loader-wide).
    assert loads_stored_json('{"a": NaN}', {}) == {"a": None}
    assert loads_stored_json(b'{"a": Infinity}', {}) == {"a": None}
    assert loads_stored_json({"a": 1e308}, {}) == {"a": 1e308}
    # B3 keep-items: acceptance single gate + definition single gate.
    assert wf._loads_acceptance(
        '{"artifact_shas": [1, "a"]}')["artifact_shas"] == ["a"]
    assert wf._loads_acceptance(
        b'{"artifact_shas": 123}')["artifact_shas"] == []
    assert wf._normalize_workflow({"steps": "abc"}) is None
    normalized = wf._normalize_workflow(copy.deepcopy(wf.TEMPLATES[0]))
    assert [s["role"] for s in normalized["steps"]] == \
        [s["role"] for s in wf.TEMPLATES[0]["steps"]]

    # _render_body previous-artifacts path (same loader+predicate).
    poisoned_prev = json.dumps([good, artifact(int("9" * 401),
                                               link="/bad")])
    body = wf._render_body(
        {"goal": "g", "run_id": "r12"}, {"name": "wf"},
        [{"artifacts": poisoned_prev},
         {"artifacts": "[]", "step_order": 2, "failure_reason": None}],
        {"step_order": 2, "name": "s2", "failure_reason": None},
        {"input_from": "previous_artifact",
         "prompt_template": "{previous_artifacts}",
         "on_fail": "retry", "retry_max": 1},
        1)
    assert "/x" in body and "/bad" not in body, body

    # Endpoint: run view + list render 200 with poisoned artifacts
    # column, TEXT and BLOB storage class; good artifact survives.
    now = datetime.now(timezone.utc).isoformat()
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO workflow_runs (run_id, tenant_id, workflow_id, "
            "workflow_version, goal, bindings, status, "
            "current_step_index, created_by, client_idempotency_key, "
            "created_at, updated_at, definition) VALUES ('r12-wf', "
            "'tenant-a', 'pilot-research-produce', 1, 'g', '{}', "
            "'failed', 0, '', 'r12-wf-key', ?, ?, '{}')", (now, now))
        conn.execute(
            "INSERT INTO workflow_steps (run_id, step_order, name, "
            "role, agent_id, status, attempt, acceptance, artifacts, "
            "updated_at) VALUES ('r12-wf', 1, '研究', 'researcher', "
            "'muse', 'failed', 2, '{}', '[]', ?)", (now,))
        conn.commit()
    for size in (int("9" * 401), 10 ** 400, -1, 1e308):
        raw = json.dumps([good, artifact(size, link="/bad")])
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE workflow_steps SET artifacts = ? "
                    "WHERE run_id = 'r12-wf'", (wrap(raw),))
                conn.commit()
            r = hub.get("/workflow-runs/r12-wf", headers=ADMIN)
            assert r.status_code == 200, (size, r.text)
            assert r.json()["steps"][0]["artifacts"] == [good], r.text
            r = hub.get("/workflow-runs", headers=ADMIN)
            assert r.status_code == 200, r.text
    # NaN/Infinity literals in the artifacts column (B1-R1 shape).
    for literal in ("NaN", "Infinity", "-Infinity", "1e999"):
        raw = ('[{"artifact_id": "a1", "link": "/x", "sha256": "s", '
               '"content_type": "text/plain", "total_size": 3}, '
               '{"artifact_id": "a2", "link": "/bad", "sha256": "s", '
               '"content_type": "text/plain", "total_size": '
               + literal + '}]')
        for wrap in (lambda s: s, lambda s: s.encode()):
            with storage.connect() as conn:
                conn.execute(
                    "UPDATE workflow_steps SET artifacts = ? "
                    "WHERE run_id = 'r12-wf'", (wrap(raw),))
                conn.commit()
            r = hub.get("/workflow-runs/r12-wf", headers=ADMIN)
            assert r.status_code == 200, (literal, r.text)
            assert r.json()["steps"][0]["artifacts"] == [good], r.text
