"""Regression matrix for the PR #298 re-review FAIL items G1-G4.

G1 in-text @全体 (Chinese @all alias) must not bypass the mention
   CONFIRM gate on any surface (MCP/REST blackboard/group).
G2 a consumed grant is never refunded after a handler failure that
   may have landed a partial effect; one grant cannot produce
   duplicate urgent effects on retry.
G3 blacklist filler-word / joined / fullwidth / homoglyph variants
   are DENY and never approvable; benign names stay ALLOW.
G4 blacklist gerund/past forms (terminating_user, purging_data,
   paid_invoice) and their joined spellings (closingaccount,
   purgedata, chargecustomer, wipeout) are DENY; joined matching is
   symmetric truncated-stem in both directions plus single-token
   substrings, with benign guards keeping repayment_report and
   charge_calculator ALLOW.
Minors: reserved-operation check is normalization-insensitive, and a
   blackboard duplicate (stored=false) refunds the grant.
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


def test_g1_mcp_blackboard_at_all_cn_downgrades(hub):
    err, payload = _call(hub, "post_blackboard", {
        "content": "@全体 紧急开会", "title": "notice", "kind": "fact"})
    assert err is False, payload
    data = payload["data"]
    assert data["policy_downgraded_to"] == "normal"
    assert data["dispatched_tasks"], data
    for task in data["dispatched_tasks"]:
        deliveries = [d for d in storage.watch_deliveries(
            "tenant-a", task["agent_id"], since=0, limit=50)
            if d.get("task_id") == task["task_id"]]
        assert deliveries and all(
            d["level"] == "normal" for d in deliveries)
    # Granted retry dispatches urgent.
    _grant(hub, data["approval_id"])
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "@全体 紧急开会", "title": "notice", "kind": "fact",
        "approval_id": data["approval_id"],
        "client_idempotency_key": "g1-bb-urgent"})
    assert err2 is False, payload2
    assert "policy_downgraded_to" not in payload2["data"]
    task2 = payload2["data"]["dispatched_tasks"][0]
    deliveries2 = [d for d in storage.watch_deliveries(
        "tenant-a", task2["agent_id"], since=0, limit=50)
        if d.get("task_id") == task2["task_id"]]
    assert deliveries2 and all(d["level"] == "urgent" for d in deliveries2)


def test_g1_mcp_group_at_all_cn_downgrades(hub):
    chat_id = _group_chat(hub, "gc-g1-1")
    err, payload = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "@全体 紧急处理"})
    assert err is False, payload
    data = payload["data"]
    assert data["policy_downgraded_to"] == "normal"
    delivery = next(d for d in data["deliveries"]
                    if d["agent_id"] == "wuse")
    assert delivery["level"] == "normal"
    _grant(hub, data["approval_id"])
    err2, payload2 = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "@全体 紧急处理",
        "approval_id": data["approval_id"]})
    assert err2 is False, payload2
    delivery2 = next(d for d in payload2["data"]["deliveries"]
                     if d["agent_id"] == "wuse")
    assert delivery2["level"] == "urgent"


def test_g1_rest_blackboard_and_group_at_all_cn_downgrade(hub):
    r = hub.post("/blackboard", headers=MUSE_REST, json={
        "content": "@全体 紧急开会", "title": "t", "kind": "fact"})
    assert r.status_code == 200, r.text
    assert r.json()["policy_downgraded_to"] == "normal"
    assert r.json()["approval_id"]
    chat_id = _group_chat(hub, "gc-g1-rest")
    r2 = hub.post(f"/group-chats/{chat_id}/messages", headers=MUSE_REST,
                  json={"text": "@全体 紧急处理",
                        "client_idempotency_key": "gc-g1-rest-msg"})
    assert r2.status_code == 200, r2.text
    assert r2.json()["policy_downgraded_to"] == "normal"
    deliveries = r2.json().get("deliveries") or []
    assert deliveries and all(
        d["level"] == "normal" for d in deliveries
        if d["agent_id"] == "wuse")


# --- G2: no refund after partial effect --------------------------------------

def test_g2_send_task_wake_failure_burns_grant(hub, monkeypatch):
    err, payload = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "g2 urgent", "level": "urgent"})
    assert err is True and payload["error"] == "approval_required"
    approval_id = payload["approval_id"]
    _grant(hub, approval_id)

    from app import remote_mcp as remote_mcp_module

    def boom(*args, **kwargs):
        raise RuntimeError("wake exploded")

    original_notify = remote_mcp_module.wake_notify.notify
    monkeypatch.setattr(remote_mcp_module.wake_notify, "notify", boom)
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "send_task", "arguments": {
            "agent_id": "wuse", "title": "g2 urgent", "level": "urgent",
            "approval_id": approval_id}}})
    assert r.status_code == 500, r.text
    # The task landed before the wake failure; the grant stays spent.
    assert _task_titles(hub).count("g2 urgent") == 1
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(
        remote_mcp_module.wake_notify, "notify", original_notify)
    # Retry with the same grant cannot duplicate the urgent effect.
    err2, payload2 = _call(hub, "send_task", {
        "agent_id": "wuse", "title": "g2 urgent", "level": "urgent",
        "approval_id": approval_id})
    assert err2 is True and payload2["error"] == "approval_required"
    assert _task_titles(hub).count("g2 urgent") == 1


def test_g2_rest_batch_partial_failure_burns_grant(hub, monkeypatch):
    body = {"tasks": [
        {"agent_id": "wuse", "title": "g2 batch one", "level": "urgent"},
        {"agent_id": "wuse", "title": "g2 batch two", "level": "urgent"},
    ]}
    r = hub.post("/tasks/batch", headers=MUSE_REST, json=body)
    assert r.status_code == 403, r.text
    approval_id = r.json()["detail"]["approval_id"]
    _grant(hub, approval_id)

    from app import main as main_module
    original = main_module.orchestration.create_task
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("second subtask exploded")
        return original(*args, **kwargs)

    monkeypatch.setattr(main_module.orchestration, "create_task", flaky)
    r2 = hub.post("/tasks/batch", headers=MUSE_REST,
                  json={**body, "approval_id": approval_id})
    assert r2.status_code == 400, r2.text
    assert _task_titles(hub).count("g2 batch one") == 1
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(main_module.orchestration, "create_task", original)
    r3 = hub.post("/tasks/batch", headers=MUSE_REST,
                  json={**body, "approval_id": approval_id})
    assert r3.status_code == 403, r3.text
    assert _task_titles(hub).count("g2 batch one") == 1
    assert "g2 batch two" not in _task_titles(hub)


def test_g2_blackboard_partial_failure_burns_grant(hub, monkeypatch):
    err, payload = _call(hub, "post_blackboard", {
        "content": "g2 board", "title": "t", "kind": "fact",
        "mentions": ["wuse"]})
    assert err is False, payload
    approval_id = payload["data"]["approval_id"]
    _grant(hub, approval_id)

    from app import remote_mcp as remote_mcp_module
    original = remote_mcp_module.blackboard_service.post_to_blackboard

    def flaky(*args, **kwargs):
        original(*args, **kwargs)  # effect lands, then failure
        raise RuntimeError("post-dispatch exploded")

    monkeypatch.setattr(
        remote_mcp_module.blackboard_service, "post_to_blackboard", flaky)
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "post_blackboard", "arguments": {
            "content": "g2 board", "title": "t", "kind": "fact",
            "mentions": ["wuse"], "approval_id": approval_id,
            "client_idempotency_key": "g2-bb-1"}}})
    assert r.status_code == 500, r.text
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(
        remote_mcp_module.blackboard_service, "post_to_blackboard",
        original)
    # Same grant no longer buys urgent: retry downgrades to normal.
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "g2 board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "approval_id": approval_id,
        "client_idempotency_key": "g2-bb-2"})
    assert err2 is False, payload2
    assert payload2["data"]["policy_downgraded_to"] == "normal"


def test_g2_group_partial_failure_burns_grant(hub, monkeypatch):
    chat_id = _group_chat(hub, "gc-g2-1")
    err, payload = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "g2 group", "mentions": ["wuse"]})
    assert err is False, payload
    approval_id = payload["data"]["approval_id"]
    _grant(hub, approval_id)

    from app import remote_mcp as remote_mcp_module
    original = remote_mcp_module.group_chat_service.send_message

    def flaky(*args, **kwargs):
        original(*args, **kwargs)  # message + deliveries land first
        raise RuntimeError("post-delivery exploded")

    monkeypatch.setattr(
        remote_mcp_module.group_chat_service, "send_message", flaky)
    r = hub.post("/mcp", headers=MUSE, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "group_send", "arguments": {
            "chat_id": chat_id, "text": "g2 group", "mentions": ["wuse"],
            "approval_id": approval_id}}})
    assert r.status_code == 500, r.text
    assert _approval(hub, approval_id)["used"] == 1
    monkeypatch.setattr(
        remote_mcp_module.group_chat_service, "send_message", original)
    err2, payload2 = _call(hub, "group_send", {
        "chat_id": chat_id, "text": "g2 group", "mentions": ["wuse"],
        "approval_id": approval_id})
    assert err2 is False, payload2
    assert payload2["data"]["policy_downgraded_to"] == "normal"
    delivery = next(d for d in payload2["data"]["deliveries"]
                    if d["agent_id"] == "wuse")
    assert delivery["level"] == "normal"


# --- minor: duplicate blackboard post refunds the grant ----------------------

def test_minor_blackboard_duplicate_refunds_grant(hub):
    err, payload = _call(hub, "post_blackboard", {
        "content": "dup board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "client_idempotency_key": "dup-bb-1"})
    assert err is False, payload
    approval_id = payload["data"]["approval_id"]
    _grant(hub, approval_id)
    # Approved retry with the SAME idempotency key folds into the
    # existing post (stored=false, no dispatch): grant refunded.
    err2, payload2 = _call(hub, "post_blackboard", {
        "content": "dup board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "approval_id": approval_id,
        "client_idempotency_key": "dup-bb-1"})
    assert err2 is False, payload2
    assert payload2["data"]["stored"] is False
    assert _approval(hub, approval_id)["used"] == 0
    # Retry with a new key spends it on the urgent dispatch.
    err3, payload3 = _call(hub, "post_blackboard", {
        "content": "dup board", "title": "t", "kind": "fact",
        "mentions": ["wuse"], "approval_id": approval_id,
        "client_idempotency_key": "dup-bb-2"})
    assert err3 is False, payload3
    assert "policy_downgraded_to" not in payload3["data"]
    assert _approval(hub, approval_id)["used"] == 1
