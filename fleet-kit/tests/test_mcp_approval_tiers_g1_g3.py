"""Regression matrix for the PR #298 re-review FAIL items G1-G4,
migrated to the owner decision 2026-12-19 (PR #345): internal
communication never needs human approval.

G1 in-text @全体/@all/@所有人/@member mention dispatch is ALLOW
   urgent on every surface (MCP/REST blackboard/group): no
   downgrade, no pending approval.
G2 grant-burn semantics repointed to the surviving CONFIRM gates
   (cancel / pinned rule): a consumed grant is never refunded
   after a handler failure that may have landed a partial effect.
G3 blacklist filler-word / joined / fullwidth / homoglyph variants
   are DENY and never approvable; benign names stay ALLOW.
G4 blacklist gerund/past forms (terminating_user, purging_data,
   paid_invoice) and their joined spellings (closingaccount,
   purgedata, chargecustomer, wipeout) are DENY; joined matching is
   symmetric truncated-stem in both directions plus single-token
   substrings, with benign guards keeping repayment_report and
   charge_calculator ALLOW.
Minors: reserved-operation check is normalization-insensitive, and a
   blackboard duplicate (stored=false) creates no approval.
B3 (#345): MCP cancel classification uses the handler normalization
   pipeline; kind/pinned variant matrix.
"""
import json
import os
import sys
from datetime import datetime, timezone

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
    db_path = tmp_path / "mcp_tiers_g1_g3.db"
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
    with TestClient(app, raise_server_exceptions=False) as client:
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


def _group_chat(client, key):
    gc = client.post("/group-chats", headers=ADMIN, json={
        "name": "g1-room", "agent_ids": ["muse", "wuse"],
        "client_idempotency_key": key})
    assert gc.status_code == 200, gc.text
    return gc.json()["chat_id"]


# --- G3: pure blacklist matrix ----------------------------------------------

def test_g3_blacklist_filler_joined_and_homoglyph_variants():
    for op in ("reset_my_password", "export_all_credentials",
               "delete_the_account", "cancel_my_subscription",
               "passwordresetrequest", "deleteaccountnow",
               "accountdeletion", "chargeback", "payout", "pwd_reset",
               "passwd_reset", "charge_back", "pay_out",
               "ｐassword_reset", "passwоrd_reset", "delete_usеrs",
               "exportcredentialsnow", "subscriptioncancellationrequest",
               "please_delete_this_user", "credentials_export_all",
               "resetmypassword", "exportallcredentials",
               "deletetheaccount", "cancelmysubscription",
               "passwordresetrequest"):
        assert mcp_policy.is_blacklisted(op), op
    for op in ("repayment_report", "charge_calculator", "budget.limit.set",
               "agent.admit", "send_task", "workflow.step.review",
               "fleet.action_card", "mcp.send_task", "rest.send_task",
               "task.cancel", "subscription.renew", "user.create",
               "account.read", "password_policy_read", "credential_list",
               "export_report", "delete_task"):
        assert not mcp_policy.is_blacklisted(op), op


# --- G4: gerund/past + joined single-token matrix ----------------------------

def test_g4_blacklist_gerund_past_and_joined_variants():
    # Separated gerund/past forms of every class verb.
    for op in ("terminating_user", "purging_data", "wiping_database",
               "paying_invoice", "paid_invoice",
               "destroying_account", "terminated_tenant",
               "closed_account", "removed_user", "deleting_user",
               "cancelling_subscription", "cancelled_subscription",
               "changing_password", "resetting_password",
               "exporting_credential", "exported_secret",
               "charging_back", "paying_out", "paid_out",
               "purged_data", "wiped_database", "refunded_payment"):
        assert mcp_policy.is_blacklisted(op), op
    # Joined spellings: truncated stems both directions for pair
    # classes, single-token substrings for purge/wipe/pay/charge/
    # refund/checkout classes.
    for op in ("terminatinguser", "closingaccount", "removingusers",
               "purgedata", "chargecustomer", "refundingpayment",
               "wipeout",
               "destroyingaccount", "deletinguser",
               "cancellingsubscription", "subscriptioncancelling",
               "changingpassword", "passwordchanging",
               "resettingpassword", "passwordresetting",
               "exportingcredentials", "credentialsexporting",
               "chargingback", "chargedback", "backcharging",
               "payingout", "paidout", "outpaying",
               "purgingdata", "wipingdatabase",
               "paidinvoice", "payinginvoice",
               "checkoutorder", "checkingout", "checkedout", "payback",
               "terminationuser", "destructionaccount",
               "accounttermination", "accountdestruction",
               "userremoval", "removaluser",
               "closureaccount", "accountclosure",
               "refundreport", "paymentreport", "repaymentpayment",
               "chargebackreport"):
        assert mcp_policy.is_blacklisted(op), op
    # Benign guards: re-pay family, bare-charge read/calculate
    # contexts, and names merely containing a stem (payload/payroll/
    # display contain "pay", swipe contains "wip", charger/discharge
    # contain "charg") stay ALLOW, separated and joined.
    for op in ("repayment_report", "charge_calculator",
               "repaymentreport", "chargecalculator",
               "charge_report", "chargereport",
               "repayment_plan", "repay_invoice", "repaid_invoice",
               "payroll_report", "payrollreport",
               "payload_read", "payloadread",
               "display_report", "displayreport",
               "swipe_card", "swipecard",
               "charger_report", "chargerreport", "discharge_report",
               "password_policy_read", "credential_list",
               "export_report", "delete_task", "subscription_renew",
               "account_read", "task_cancel"):
        assert not mcp_policy.is_blacklisted(op), op


def test_g4_blacklisted_variants_never_approvable(hub):
    for op in ("terminating_user", "purging_data", "paid_invoice",
               "closingaccount", "purgedata", "chargecustomer",
               "wipeout"):
        r = hub.post("/approvals", headers=MUSE_REST,
                     json={"operation": op, "target": "x"})
        assert r.status_code == 403, (op, r.text)
        assert r.json()["detail"] == "operation_blacklisted"


def test_g3_blacklisted_variants_never_approvable(hub):
    for op in ("reset_my_password", "export_all_credentials",
               "delete_the_account", "cancel_my_subscription",
               "passwordresetrequest", "deleteaccountnow",
               "accountdeletion", "chargeback", "payout", "pwd_reset",
               "ｐassword_reset", "passwоrd_reset"):
        r = hub.post("/approvals", headers=MUSE_REST,
                     json={"operation": op, "target": "x"})
        assert r.status_code == 403, (op, r.text)
        assert r.json()["detail"] == "operation_blacklisted"
    # Decide-time recheck covers a pre-existing filler-variant row.
    storage.insert_approval(
        "g3-row-1", "tenant-a", "reset_my_password", "x", "muse",
        "seeded", "pending", datetime.now(timezone.utc).isoformat())
    r = hub.post("/approvals/g3-row-1/approve", headers=ADMIN, json={})
    assert r.status_code == 403, r.text
    assert _approval(hub, "g3-row-1")["status"] == "pending"


def test_minor_reserved_operation_normalized(hub):
    for op in ("MCP.send_task", "Mcp.send_task", " mcp.send_task",
               "REST.send_task", "Fleet.Action_Card"):
        r = hub.post("/approvals", headers=MUSE_REST,
                     json={"operation": op, "target": "x"})
        assert r.status_code == 400, (op, r.text)
        assert "reserved" in r.json()["detail"]


# --- G1: @全体 mention parity ------------------------------------------------

def test_g1_has_mentions_parser_parity():
    assert mcp_policy.has_mentions(
        {"content": "@全体 紧急开会"}, text_key="content")
    assert mcp_policy.has_mentions(
        {"content": "@all please"}, text_key="content")
    assert mcp_policy.has_mentions(
        {"mentions": ["全体"], "content": "hi"}, text_key="content")
    # Code spans / URLs / emails never count, same as the services.
    assert not mcp_policy.has_mentions(
        {"content": "`@全体` in code"}, text_key="content")
    assert not mcp_policy.has_mentions(
        {"content": "see https://example.com/@all"}, text_key="content")
    assert not mcp_policy.has_mentions(
        {"content": "mail a@all.example.com"}, text_key="content")
    assert not mcp_policy.has_mentions(
        {"content": "plain text"}, text_key="content")



def _pending_approvals():
    from app import approvals as approvals_service
    return [a for a in approvals_service.list_approvals("tenant-a")
            if a.get("status") == "pending"]


def _delivery_levels(task_id, agent_id):
    return [d["level"] for d in storage.watch_deliveries(
        "tenant-a", agent_id, since=0, limit=50)
        if d.get("task_id") == task_id]


def test_g1_mcp_blackboard_mentions_urgent_no_approval(hub):
    for i, content in enumerate(
            ("@全体 紧急开会", "@all please", "@所有人 紧急", "@wuse 紧急")):
        err, payload = _call(hub, "post_blackboard", {
            "content": content, "title": "notice", "kind": "fact",
            "client_idempotency_key": f"g1-bb-{i}"})
        assert err is False, payload
        data = payload["data"]
        assert "policy_downgraded_to" not in data, data
        assert "approval_id" not in data, data
        assert data["dispatched_tasks"], data
        for task in data["dispatched_tasks"]:
            levels = _delivery_levels(task["task_id"], task["agent_id"])
            assert levels and all(l == "urgent" for l in levels), levels
    assert _pending_approvals() == []


def test_g1_mcp_group_mentions_urgent_no_approval(hub):
    chat_id = _group_chat(hub, "gc-g1-1")
    for text, mentions in (("@全体 紧急处理", []), ("@all urgent", []),
                           ("@所有人 紧急", []), ("@wuse 紧急", ["wuse"])):
        err, payload = _call(hub, "group_send", {
            "chat_id": chat_id, "text": text, "mentions": mentions})
        assert err is False, payload
        data = payload["data"]
        assert "policy_downgraded_to" not in data, data
        delivery = next(d for d in data["deliveries"]
                        if d["agent_id"] == "wuse")
        assert delivery["level"] == "urgent", delivery
    assert _pending_approvals() == []


def test_g1_rest_blackboard_and_group_mentions_urgent(hub):
    for i, content in enumerate(
            ("@全体 紧急开会", "@all please", "@所有人 紧急", "@wuse 紧急")):
        r = hub.post("/blackboard", headers=MUSE_REST, json={
            "content": content, "title": "t", "kind": "fact",
            "client_idempotency_key": f"g1-rest-bb-{i}"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert "policy_downgraded_to" not in body, body
        assert "approval_id" not in body, body
        assert body["dispatched_tasks"], body
        for task in body["dispatched_tasks"]:
            levels = _delivery_levels(task["task_id"], task["agent_id"])
            assert levels and all(l == "urgent" for l in levels), levels
    chat_id = _group_chat(hub, "gc-g1-rest")
    r2 = hub.post(f"/group-chats/{chat_id}/messages", headers=MUSE_REST,
                  json={"text": "@全体 紧急处理",
                        "client_idempotency_key": "gc-g1-rest-msg"})
    assert r2.status_code == 200, r2.text
    assert "policy_downgraded_to" not in r2.json(), r2.json()
    deliveries = r2.json().get("deliveries") or []
    assert deliveries and all(
        d["level"] == "urgent" for d in deliveries
        if d["agent_id"] == "wuse")
    assert _pending_approvals() == []


# --- G2: grant burn on surviving CONFIRM gates (cancel / pinned rule) -------

def _mcp_cancel_grant(hub, title):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": title, "level": "urgent"})
    assert err is False, payload  # dispatch itself needs no approval
    task_id = payload["data"]["task_id"]
    err, payload = _call(hub, "update_task_status", {
        "task_id": task_id, "status": "cancelled"})
    assert err is True and payload["error"] == "approval_required", payload
    _grant(hub, payload["approval_id"])
    return task_id, payload["approval_id"]


def test_g2_cancel_handler_failure_burns_grant(hub, monkeypatch):
    task_id, approval_id = _mcp_cancel_grant(hub, "g2 cancel host")
    from app import remote_mcp as remote_mcp_module
    original = remote_mcp_module.orchestrator.transition

    def flaky(*args, **kwargs):
        original(*args, **kwargs)  # cancel lands, then failure
        raise RuntimeError("post-cancel exploded")

    monkeypatch.setattr(remote_mcp_module.orchestrator, "transition", flaky)
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "update_task_status", "arguments": {
            "task_id": task_id, "status": "cancelled",
            "approval_id": approval_id}}})
    assert r.status_code == 500, r.text
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(
        remote_mcp_module.orchestrator, "transition", original)
    # Same grant cannot be spent again (validation refuses the
    # already-cancelled transition before any second spend).
    err, payload = _call(hub, "update_task_status", {
        "task_id": task_id, "status": "cancelled",
        "approval_id": approval_id})
    assert err is True, payload
    assert _approval(hub, approval_id)["used"] == 1


def test_g2_rest_cancel_partial_failure_burns_grant(hub, monkeypatch):
    r = hub.post("/tasks", headers=MUSE_REST, json={
        "agent_id": "wuse", "title": "g2 rest cancel", "level": "urgent"})
    assert r.status_code == 200, r.text  # urgent dispatch: no approval
    task_id = r.json()["task_id"]
    r = hub.post(f"/tasks/{task_id}/status", headers=MUSE_REST,
                 json={"status": "cancelled"})
    assert r.status_code == 403, r.text
    approval_id = r.json()["detail"]["approval_id"]
    _grant(hub, approval_id)
    from app import main as main_module
    original = main_module.orchestration.transition

    def flaky(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("post-cancel exploded")

    monkeypatch.setattr(main_module.orchestration, "transition", flaky)
    r2 = hub.post(f"/tasks/{task_id}/status", headers=MUSE_REST, json={
        "status": "cancelled", "approval_id": approval_id})
    assert r2.status_code == 500, r2.text
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(main_module.orchestration, "transition", original)
    r3 = hub.post(f"/tasks/{task_id}/status", headers=MUSE_REST, json={
        "status": "cancelled", "approval_id": approval_id})
    assert r3.status_code in (400, 403), r3.text
    assert _approval(hub, approval_id)["used"] == 1


def test_g2_pinned_rule_partial_failure_burns_grant(hub, monkeypatch):
    # Pinned rule via tenant MCP credential is a surviving CONFIRM.
    err, payload = _call(hub, "post_blackboard", {
        "content": "g2 pinned rule", "title": "t", "kind": "rule",
        "pinned": True}, headers=ADMIN)
    assert err is True and payload["error"] == "approval_required", payload
    approval_id = payload["approval_id"]
    _grant(hub, approval_id)
    from app import remote_mcp as remote_mcp_module
    original = remote_mcp_module.blackboard_service.post_to_blackboard

    def flaky(*args, **kwargs):
        original(*args, **kwargs)  # post lands, then failure
        raise RuntimeError("post-pin exploded")

    monkeypatch.setattr(
        remote_mcp_module.blackboard_service, "post_to_blackboard", flaky)
    r = hub.post("/mcp", headers=ADMIN, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "post_blackboard", "arguments": {
            "content": "g2 pinned rule", "title": "t", "kind": "rule",
            "pinned": True, "approval_id": approval_id,
            "client_idempotency_key": "g2-pin-1"}}})
    assert r.status_code == 500, r.text
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(
        remote_mcp_module.blackboard_service, "post_to_blackboard",
        original)
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "g2 pinned rule", "title": "t", "kind": "rule",
        "pinned": True, "approval_id": approval_id,
        "client_idempotency_key": "g2-pin-2"}, headers=ADMIN)
    assert err2 is True and payload2["error"] == "approval_required", payload2
    assert _approval(hub, approval_id)["used"] == 1


def test_g2_internal_comms_failure_creates_no_approval(hub, monkeypatch):
    # Abolished gates: a failing urgent dispatch / group send burns
    # nothing and creates no pending approval; retry just works.
    from app import remote_mcp as remote_mcp_module
    original_notify = remote_mcp_module.wake_notify.notify

    def boom(*args, **kwargs):
        raise RuntimeError("wake exploded")

    monkeypatch.setattr(remote_mcp_module.wake_notify, "notify", boom)
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "send_task", "arguments": {
            "agent_id": "wuse", "title": "g2 urgent free",
            "level": "urgent"}}})
    assert r.status_code in (200, 500), r.text
    monkeypatch.setattr(
        remote_mcp_module.wake_notify, "notify", original_notify)
    assert _pending_approvals() == []
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "g2 urgent free retry",
        "level": "urgent"})
    assert err is False, payload
    assert _pending_approvals() == []


# --- B3: cancel / kind / pinned normalization matrix -------------------------

def test_b3_cancel_status_normalization_matrix():
    for status in ("cancelled", " cancelled ", "cancelled\n",
                   "\tcancelled\t"):
        tier, _, _ = mcp_policy.classify(
            "update_task_status", {"task_id": "t", "status": status},
            read_only=False, known=True, caller_agent="muse")
        assert tier == mcp_policy.CONFIRM, status
    for status in ("Cancelled", "CANCELLED", "cancel", "working",
                   "", None, 1, {"s": "cancelled"}, ["cancelled"]):
        tier, _, _ = mcp_policy.classify(
            "update_task_status", {"task_id": "t", "status": status},
            read_only=False, known=True, caller_agent="muse")
        assert tier == mcp_policy.ALLOW, status
    tier, _, _ = mcp_policy.classify(
        "update_task_status", {"task_id": "t"},
        read_only=False, known=True, caller_agent="muse")
    assert tier == mcp_policy.ALLOW


def test_b3_kind_pinned_normalization_matrix():
    def tier_of(args):
        return mcp_policy.classify(
            "post_blackboard", args, read_only=False, known=True,
            caller_agent=None)[0]
    assert tier_of({"kind": "rule", "pinned": True}) == mcp_policy.CONFIRM
    assert tier_of({"kind": " rule ", "pinned": True}) == mcp_policy.CONFIRM
    for args in ({"kind": "Rule", "pinned": True},
                 {"kind": "rule", "pinned": 1},
                 {"kind": "rule", "pinned": "true"},
                 {"kind": "rule"},
                 {"kind": "fact", "pinned": True},
                 {"kind": 1, "pinned": True},
                 {"pinned": True}):
        assert tier_of(args) == mcp_policy.ALLOW, args


def test_b3_mcp_whitespace_cancel_gated_end_to_end(hub):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "b3 host", "level": "urgent"})
    assert err is False, payload
    task_id = payload["data"]["task_id"]
    # Whitespace spelling executes in the handler, so it must gate.
    err, payload = _call(hub, "update_task_status", {
        "task_id": task_id, "status": " cancelled "})
    assert err is True and payload["error"] == "approval_required", payload
    assert hub.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] \
        != "cancelled"
    _grant(hub, payload["approval_id"])
    err, payload = _call(hub, "update_task_status", {
        "task_id": task_id, "status": " cancelled ",
        "approval_id": payload["approval_id"]})
    assert err is False, payload
    assert hub.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] \
        == "cancelled"
    # Case variant: handler rejects, no gate, no pending approval.
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "b3 host 2"})
    task2 = payload["data"]["task_id"]
    err, payload = _call(hub, "update_task_status", {
        "task_id": task2, "status": "Cancelled"})
    assert err is True and payload.get("error") != "approval_required", payload
    assert _pending_approvals() == []


# --- minor: duplicate blackboard post, no approval involved ------------------

def test_minor_blackboard_duplicate_no_approval(hub):
    err, payload = _call(hub, "post_blackboard", {
        "content": "dup board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "client_idempotency_key": "dup-bb-1"})
    assert err is False, payload
    assert "policy_downgraded_to" not in payload["data"]
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "dup board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "client_idempotency_key": "dup-bb-1"})
    assert err2 is False, payload2
    assert payload2["data"]["stored"] is False
    assert _pending_approvals() == []
