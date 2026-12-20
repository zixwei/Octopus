"""#c98gun subscription admission, Hub side (brief §5.8.1, acceptance
A1-A14). Fixture shape copied from tests/test_yrqyzz_events_stream.py
(appendix I: hashed key maps via environment, fresh tmp DB per test).

The review is exercised by calling subscriptions.review_once(now=...)
directly with an injected clock; nothing here waits 24h. A13 (full-suite
regression) is not in this file: it is the whole suite run on the
machine. A14 drives the storage functions from two threads, because that
is where approve and revoke/verify actually race.
"""
import hashlib
import json
import re
import threading

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app import subscriptions
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from app.messaging import now_iso


TENANT = "tenant-a"
DEMO_TENANT = "demo-tenant"
TENANT_KEY = "c98gun-tenant-key-plaintext"
DEMO_KEY = "c98gun-demo-tenant-key-plaintext"
WORKER_KEY = "c98gun-worker-agent-key-plaintext"
WORKER2_KEY = "c98gun-worker2-agent-key-plaintext"
OPERATOR_KEY = "c98gun-operator-key-plaintext"
FUTURE = "2030-01-01T00:00:00Z"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    tenant_keys = hash_key_map({TENANT_KEY: TENANT, DEMO_KEY: DEMO_TENANT})
    agent_keys = hash_key_map({
        WORKER_KEY: {"agent_id": "worker-a", "tenant_id": TENANT},
        WORKER2_KEY: {"agent_id": "worker2", "tenant_id": TENANT},
    })
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(tenant_keys))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(agent_keys))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    monkeypatch.setenv("AI_FLEET_TENANT_SEND_AS", json.dumps({TENANT: ["worker-a"]}))
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({TENANT: {"worker-a": ["worker-a"], "worker2": ["worker2"]}}),
    )
    monkeypatch.setattr(config, "SUBSCRIPTION_ENFORCE_UNRECORDED", False)
    yield


@pytest.fixture
def client():
    return TestClient(app)


# Copied verbatim from brief §5.8.2 (tests/conftest.py admit_agent), kept
# local so this file does not depend on the conftest change.
def admit_agent(client, tenant_key, agent_id, vendor="muse",
                plan_label="Muse Pro",
                account_ref="test-subscription-account"):
    """Full admission flow for tests: attach a subscription declaration,
    verify it, request + grant an agent.admit confirmation, then approve.
    Every step asserts, so a setup failure is loud, not silent.
    Pass a different account_ref when two members in one test need
    distinct subscriptions (same account_ref => same subscription)."""
    account_ref_hash = hashlib.sha256(account_ref.encode()).hexdigest()
    r = client.post(
        f"/agents/{agent_id}/subscription",
        json={
            "vendor": vendor,
            "plan_label": plan_label,
            "account_ref_hash": account_ref_hash,
            "reference": "test-receipt-001",
            "expires_at": "2030-01-01T00:00:00Z",
            "notes": "test",
        },
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": agent_id, "reason": "test"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(
        f"/approvals/{approval_id}/approve",
        json={"reason": "test"},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/approve",
        json={"approval_id": approval_id},
        headers={"X-API-Key": tenant_key},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _h(key):
    return {"X-API-Key": key}


def _register(client, agent_id, key=TENANT_KEY):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id,
              "endpoint": f"http://{agent_id}.invalid"},
        headers=_h(key),
    )
    assert r.status_code == 200, r.text


def _attach(client, agent_id, account_ref="acct-default", expires_at=FUTURE):
    return client.post(
        f"/agents/{agent_id}/subscription",
        json={"vendor": "muse", "plan_label": "Muse Pro",
              "account_ref_hash": hashlib.sha256(account_ref.encode()).hexdigest(),
              "reference": "test-receipt-001", "expires_at": expires_at,
              "notes": "test"},
        headers=_h(TENANT_KEY),
    )


def _verify(client, agent_id):
    return client.post(
        f"/agents/{agent_id}/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers=_h(TENANT_KEY),
    )


def _confirm(client, agent_id):
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": agent_id, "reason": "test"},
        headers=_h(TENANT_KEY),
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(f"/approvals/{approval_id}/approve", json={"reason": "test"},
                    headers=_h(TENANT_KEY))
    assert r.status_code == 200, r.text
    return approval_id


def _approve(client, agent_id, approval_id=None):
    body = {"approval_id": approval_id} if approval_id is not None else None
    return client.post(f"/agents/{agent_id}/approve", json=body, headers=_h(TENANT_KEY))


def _status(agent_id):
    return db.get_agent(agent_id)["status"]


def _audit(tenant=TENANT):
    return db.list_audit(limit=10000, actor=tenant)


def _actions(tenant=TENANT):
    return [e["action"] for e in _audit(tenant)]


def _task_with_key(client, key, agent_id):
    return client.post("/tasks", json={"agent_id": agent_id, "title": "t"},
                       headers=_h(key))


def _expire_valid_row_in_db(agent_id, expires_at):
    """Test-only: back-date the member's valid row (the API never accepts
    an approval on an expired subscription, so this state can only be
    reached through time passing)."""
    with db.connect() as conn:
        conn.execute(
            "UPDATE subscriptions SET expires_at = ? "
            "WHERE tenant_id = ? AND agent_id = ? AND status = 'valid'",
            (expires_at, TENANT, agent_id),
        )
        conn.commit()


def test_a1_approve_without_subscription_403(client):
    _register(client, "worker-a")
    r = _approve(client, "worker-a")
    assert r.status_code == 403
    assert r.json()["detail"] == "subscription_missing"
    assert _status("worker-a") == "Pending"
    denied = [e for e in _audit() if e["action"] == "agent.admit_denied"]
    assert denied and denied[-1]["detail"]["reason"] == "subscription_missing"


def test_a2_unverified_declaration_403_and_confirmation_not_burned(client):
    _register(client, "worker-a")
    assert _attach(client, "worker-a").status_code == 200
    approval_id = _confirm(client, "worker-a")
    r = _approve(client, "worker-a", approval_id)
    assert r.status_code == 403
    assert r.json()["detail"] == "subscription_missing"
    assert _status("worker-a") == "Pending"
    assert db.get_approval(approval_id)["used"] == 0


def test_a3_full_flow_admits_and_agent_key_works(client):
    _register(client, "worker-a")
    agent = admit_agent(client, TENANT_KEY, "worker-a")
    assert agent["status"] == "Active"
    assert agent["subscription_status"] == "valid"
    assert agent["is_demo"] is False
    assert _task_with_key(client, WORKER_KEY, "worker-a").status_code == 200


def test_a3_confirmation_rules(client):
    _register(client, "worker-a")
    assert _attach(client, "worker-a").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    # No body / no approval_id -> 403, not 422.
    r = _approve(client, "worker-a")
    assert r.status_code == 403 and r.json()["detail"] == "admission_not_confirmed"
    # Granted, but for another operation -> 403.
    r = client.post("/approvals", json={"operation": "budget.limit.set",
                                        "target": "worker-a"}, headers=_h(TENANT_KEY))
    other_id = r.json()["approval_id"]
    client.post(f"/approvals/{other_id}/approve", json={}, headers=_h(TENANT_KEY))
    r = _approve(client, "worker-a", other_id)
    assert r.status_code == 403 and r.json()["detail"] == "admission_not_confirmed"
    # Unknown approval id -> 404 not_found.
    r = _approve(client, "worker-a", "no-such-approval")
    assert r.status_code == 404 and r.json()["detail"] == "not_found"
    # Agent key cannot grant a confirmation (existing rule).
    _register(client, "worker2")
    admit_agent(client, TENANT_KEY, "worker2", account_ref="acct-w2")
    r = client.post("/approvals", json={"operation": "agent.admit",
                                        "target": "worker-a"}, headers=_h(TENANT_KEY))
    pending_id = r.json()["approval_id"]
    r = client.post(f"/approvals/{pending_id}/approve", json={}, headers=_h(WORKER2_KEY))
    assert r.status_code == 403
    # Single use: a consumed confirmation does not admit a second time.
    approval_id = _confirm(client, "worker-a")
    assert _approve(client, "worker-a", approval_id).status_code == 200
    assert db.get_approval(approval_id)["used"] == 1
    # Already Active: returns the member and consumes the presented
    # confirmation (Codex P2, PR #50 round 2: leaving it live would let
    # a later admission reuse it without fresh owner approval).
    again = _confirm(client, "worker-a")
    r = _approve(client, "worker-a", again)
    assert r.status_code == 200 and r.json()["status"] == "Active"
    assert db.get_approval(again)["used"] == 1


def test_attach_validates_hash_and_expiry(client):
    _register(client, "worker-a")
    r = client.post("/agents/worker-a/subscription", json={
        "vendor": "muse", "plan_label": "Muse Pro",
        "account_ref_hash": "ABC", "expires_at": FUTURE}, headers=_h(TENANT_KEY))
    assert r.status_code == 400
    assert r.json()["detail"] == "account_ref_hash must be 64 lowercase hex"
    r = client.post("/agents/worker-a/subscription", json={
        "vendor": "muse", "plan_label": "Muse Pro",
        "account_ref_hash": "a" * 64, "expires_at": "next tuesday"},
        headers=_h(TENANT_KEY))
    assert r.status_code == 400
    assert r.json()["detail"] == "expires_at must be ISO-8601"
    # Agent key may not attach (tenant admin only; a Pending agent's key
    # is already 401 before the admin gate).
    r = client.post("/agents/worker-a/subscription", json={
        "vendor": "muse", "plan_label": "Muse Pro",
        "account_ref_hash": "a" * 64, "expires_at": FUTURE}, headers=_h(WORKER_KEY))
    assert r.status_code in (401, 403)


def test_get_subscription_access_rules(client):
    _register(client, "worker-a")
    r = client.get("/agents/worker-a/subscription", headers=_h(TENANT_KEY))
    assert r.status_code == 200
    assert r.json()["subscription"] is None
    assert r.json()["subscription_status"] == "missing"
    admit_agent(client, TENANT_KEY, "worker-a")
    _register(client, "worker2")
    admit_agent(client, TENANT_KEY, "worker2", account_ref="acct-w2")
    assert client.get("/agents/worker-a/subscription", headers=_h(WORKER_KEY)).status_code == 200
    r = client.get("/agents/worker-a/subscription", headers=_h(WORKER2_KEY))
    assert r.status_code == 403
    assert r.json()["detail"] == "tenant admin credential required"
    r = client.get("/agents/worker-a/subscription", headers=_h(DEMO_KEY))
    assert r.status_code == 404 and r.json()["detail"] == "not_found"


def test_a4_same_subscription_cannot_bind_a_second_member(client):
    _register(client, "worker-a")
    _register(client, "worker2")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="shared-seat")
    assert _attach(client, "worker2", account_ref="shared-seat").status_code == 200
    r = _verify(client, "worker2")
    assert r.status_code == 403
    assert r.json()["detail"] == "subscription_bound"
    assert db.get_subscription(TENANT, "worker2")["status"] == "pending_verification"
    r = _approve(client, "worker2", _confirm(client, "worker2"))
    assert r.status_code == 403
    assert _status("worker-a") == "Active"
    assert _status("worker2") == "Pending"


def test_a5_expired_past_grace_suspends(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    # FUTURE + 4 days: past the 3-day grace.
    subscriptions.review_once(now="2030-01-05T00:00:01+00:00")
    assert _status("worker-a") == "Suspended"
    assert db.get_subscription(TENANT, "worker-a")["status"] == "expired"
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 401
    events = client.get("/events?since=0&limit=500", headers=_h(TENANT_KEY)).json()["events"]
    assert any(
        e["event_type"] == "agent.status.changed"
        and e["envelope"]["payload"] == {"agent_id": "worker-a", "from": "Active", "to": "Suspended"}
        for e in events
    )
    expired = [e for e in _audit() if e["action"] == "subscription.expired"]
    assert len(expired) == 1
    assert expired[0]["detail"]["agent_id"] == "worker-a"
    assert expired[0]["detail"]["agent_suspended"] is True


def test_a5b_inside_grace_only_reminds(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    # 1 day after expiry: inside the grace.
    subscriptions.review_once(now="2030-01-02T00:00:00+00:00")
    assert _status("worker-a") == "Active"
    assert db.get_subscription(TENANT, "worker-a")["status"] == "valid"
    assert "subscription.expired" not in _actions()
    # 4 days before expiry: reminder only.
    subscriptions.review_once(now="2029-12-28T00:00:00+00:00")
    soon = [e for e in _audit() if e["action"] == "subscription.expiring_soon"]
    assert soon and soon[-1]["detail"]["days_left"] == 4
    assert _status("worker-a") == "Active"


def test_a6_resubscribe_and_reapprove_restores(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    subscriptions.review_once(now="2030-01-05T00:00:01+00:00")
    assert _status("worker-a") == "Suspended"
    agent = admit_agent(client, TENANT_KEY, "worker-a", account_ref="acct-renewed")
    assert agent["status"] == "Active"
    assert _task_with_key(client, WORKER_KEY, "worker-a").status_code == 200


def test_a7_revoke_suspends_and_kills_key(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    r = client.post("/agents/worker-a/subscription/revoke", json={"notes": "refund"},
                    headers=_h(TENANT_KEY))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agent_suspended"] is True
    assert body["subscription"]["status"] == "revoked"
    assert body["agent"]["status"] == "Suspended"
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 401
    assert "subscription.revoked" in _actions()
    # Codex P2-4 (PR #50 round 1): the submitted revocation notes must
    # reach the audit record.
    revoked = [e for e in _audit() if e["action"] == "subscription.revoked"]
    assert revoked and revoked[-1]["detail"]["notes"] == "refund"
    # Second revoke: nothing in force any more.
    r = client.post("/agents/worker-a/subscription/revoke", json={}, headers=_h(TENANT_KEY))
    assert r.status_code == 409 and r.json()["detail"] == "subscription_not_active"


def test_a8_suspend_releases_subscription_for_a_new_member(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="seat-1")
    r = client.post("/agents/worker-a/suspend", headers=_h(TENANT_KEY))
    assert r.status_code == 200 and r.json()["status"] == "Suspended"
    assert db.get_subscription(TENANT, "worker-a")["status"] == "released"
    assert "subscription.released" in _actions()
    _register(client, "worker2")
    agent = admit_agent(client, TENANT_KEY, "worker2", account_ref="seat-1")
    assert agent["status"] == "Active"


def test_a8_suspend_pending_member_with_valid_subscription(client):
    _register(client, "worker-a")
    assert _attach(client, "worker-a").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    r = client.post("/agents/worker-a/suspend", headers=_h(TENANT_KEY))
    assert r.status_code == 200 and r.json()["status"] == "Suspended"
    assert db.get_subscription(TENANT, "worker-a")["status"] == "released"


def test_a8_suspend_without_subscription_still_works(client):
    _register(client, "worker-a")
    r = client.post("/agents/worker-a/suspend", headers=_h(TENANT_KEY))
    assert r.status_code == 200 and r.json()["status"] == "Suspended"


def test_a9_member_count_matches_subscription_status(client):
    _register(client, "p1")                      # Pending, no record
    _register(client, "a1")
    admit_agent(client, TENANT_KEY, "a1", account_ref="a9-a1")
    _register(client, "s1")
    admit_agent(client, TENANT_KEY, "s1", account_ref="a9-s1")
    client.post("/agents/s1/subscription/revoke", json={}, headers=_h(TENANT_KEY))
    _register(client, "p2")
    assert _attach(client, "p2", account_ref="a9-p2").status_code == 200
    rows = {r["agent_id"]: r for r in client.get("/agents", headers=_h(TENANT_KEY)).json()}
    assert {k: v["subscription_status"] for k, v in rows.items()} == {
        "p1": "missing", "a1": "valid", "s1": "revoked", "p2": "pending_verification",
    }
    members = sum(1 for r in rows.values()
                  if r["status"] == "Active" and r["subscription_status"] == "valid")
    assert members == 1


def test_a9_pending_redeclaration_keeps_binding_visible(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="old-seat")
    assert _attach(client, "worker-a", account_ref="new-seat").status_code == 200
    row = client.get("/agents/worker-a", headers=_h(TENANT_KEY)).json()
    assert row["status"] == "Active"
    assert row["subscription_status"] == "valid"
    r = _verify(client, "worker-a")
    assert r.status_code == 200
    assert "subscription.superseded" in _actions()
    statuses = sorted(s["status"] for s in db.list_subscriptions(TENANT))
    assert statuses == ["superseded", "valid"]
    assert _status("worker-a") == "Active"


def test_ruling2_approve_judges_effective_row_not_pending_redeclaration(client):
    _register(client, "worker-a")
    assert _attach(client, "worker-a", account_ref="seat-old").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    assert _attach(client, "worker-a", account_ref="seat-new").status_code == 200
    assert db.get_subscription(TENANT, "worker-a")["status"] == "pending_verification"
    r = _approve(client, "worker-a", _confirm(client, "worker-a"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "Active"
    assert r.json()["subscription_status"] == "valid"


def test_ruling2_expired_valid_row_falls_back_to_latest_and_still_expires(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="seat-old")
    assert _attach(client, "worker-a", account_ref="seat-new").status_code == 200
    _expire_valid_row_in_db("worker-a", "2020-01-01T00:00:00Z")
    # No effective row any more: status is judged on the latest row.
    row = client.get("/agents/worker-a", headers=_h(TENANT_KEY)).json()
    assert row["status"] == "Active"
    assert row["subscription_status"] == "pending_verification"
    # The old valid row still follows the normal expiry path (brief §4.2).
    subscriptions.review_once()
    assert _status("worker-a") == "Suspended"
    statuses = sorted(s["status"] for s in db.list_subscriptions(TENANT))
    assert statuses == ["expired", "pending_verification"]
    assert "subscription.expired" in _actions()


def test_ruling3_naive_expires_at_is_utc_and_stored_verbatim(client):
    _register(client, "worker-a")
    assert _attach(client, "worker-a", expires_at="2030-01-01T00:00:00").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    assert _approve(client, "worker-a", _confirm(client, "worker-a")).status_code == 200
    assert db.get_subscription(TENANT, "worker-a")["expires_at"] == "2030-01-01T00:00:00"
    row = client.get("/agents/worker-a", headers=_h(TENANT_KEY)).json()
    assert row["subscription_status"] == "valid"
    subscriptions.review_once(now="2030-01-02T00:00:00+00:00")
    assert _status("worker-a") == "Active"
    subscriptions.review_once(now="2030-01-05T00:00:01+00:00")
    assert _status("worker-a") == "Suspended"


def test_a10_audit_trail_is_complete(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="a10-w1")        # attached, verified
    client.post("/agents/worker-a/subscription/revoke", json={}, headers=_h(TENANT_KEY))
    _register(client, "worker2")
    admit_agent(client, TENANT_KEY, "worker2", account_ref="a10-w2")
    subscriptions.review_once(now="2030-01-05T00:00:01+00:00")           # expired
    _register(client, "worker3")
    assert _approve(client, "worker3").status_code == 403                 # admit_denied
    entries = _audit()
    for action in ("subscription.attached", "subscription.verified",
                   "subscription.revoked", "subscription.expired",
                   "agent.admit_denied"):
        found = [e for e in entries if e["action"] == action]
        assert found, action
        assert all(e["detail"].get("agent_id") for e in found), action
    # Operator recorded on every human-initiated action. subscription.expired
    # is the review's own action; §5.4 defines no operator field for it.
    for action in ("subscription.attached", "subscription.verified",
                   "subscription.revoked", "agent.admit_denied"):
        assert all("principal" in e["detail"]
                   for e in entries if e["action"] == action), action


def test_a11_no_raw_identifier_stored(client):
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="alice@example.com")
    _register(client, "worker2")
    assert _attach(client, "worker2", account_ref="bob@example.com").status_code == 200
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM subscriptions").fetchall()]
    assert rows
    for row in rows:
        assert re.fullmatch(r"[0-9a-f]{64}", row["account_ref_hash"])
    dump = json.dumps(rows) + json.dumps(db.list_audit(limit=10000))
    assert "alice@example.com" not in dump
    assert "bob@example.com" not in dump


def test_a12_demo_tenant_is_exempt(client):
    db.insert_agent("demo-seed", DEMO_TENANT, "demo-seed",
                    "http://127.0.0.1:9/demo-seed", [], "Active", now_iso())
    subscriptions.review_once()
    assert _status("demo-seed") == "Active"
    assert "subscription.missing" not in _actions(DEMO_TENANT)
    row = client.get("/agents/demo-seed", headers=_h(DEMO_KEY)).json()
    assert row["is_demo"] is True


def test_a12_unrecorded_member_reported_not_suspended_by_default(client):
    db.insert_agent("legacy", TENANT, "legacy", "http://legacy.invalid", [],
                    "Active", now_iso())
    db.insert_agent("console", TENANT, "console", "http://console.invalid", [],
                    "Active", now_iso())
    subscriptions.review_once()
    assert _status("legacy") == "Active"
    missing = [e for e in _audit() if e["action"] == "subscription.missing"]
    assert [e["detail"]["agent_id"] for e in missing] == ["legacy"]  # D7: not console


def test_a12_enforcement_switch_suspends_unrecorded(client, monkeypatch):
    monkeypatch.setattr(config, "SUBSCRIPTION_ENFORCE_UNRECORDED", True)
    db.insert_agent("legacy", TENANT, "legacy", "http://legacy.invalid", [],
                    "Active", now_iso())
    subscriptions.review_once()
    assert _status("legacy") == "Suspended"
    suspends = [e for e in _audit() if e["action"] == "agent.suspend"]
    assert suspends[-1]["detail"]["reason"] == "subscription_missing_enforced"


def test_review_defaults():
    assert config.SUBSCRIPTION_REVIEW_INTERVAL_HOURS == 24
    assert config.SUBSCRIPTION_GRACE_DAYS == 3
    assert config.SUBSCRIPTION_ENFORCE_UNRECORDED is False


def test_a14_approve_vs_revoke_stays_consistent(client):
    for i in range(20):
        agent_id = f"race{i}"
        _register(client, agent_id)
        assert _attach(client, agent_id, account_ref=f"race-acct-{i}").status_code == 200
        assert _verify(client, agent_id).status_code == 200
        barrier = threading.Barrier(2)
        results = {}

        def do_approve(aid=agent_id):
            barrier.wait()
            results["approve"] = db.approve_agent_with_subscription(TENANT, aid)[0]

        def do_revoke(aid=agent_id):
            barrier.wait()
            results["revoke"] = db.transition_subscription_status(TENANT, aid, "revoked")[2]

        threads = [threading.Thread(target=do_approve), threading.Thread(target=do_revoke)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status = _status(agent_id)
        sub = db.get_subscription(TENANT, agent_id)
        assert results["revoke"] == "ok"
        assert sub["status"] == "revoked"
        # Never Active on a revoked subscription.
        assert status != "Active"
        if results["approve"] == "ok":
            assert status == "Suspended"      # approved first, then revoked
        else:
            assert results["approve"] == "subscription_missing"
            assert status == "Pending"        # revoked first, approve refused


def test_a14_concurrent_verify_binds_exactly_once(client):
    for i in range(10):
        a, b = f"va{i}", f"vb{i}"
        _register(client, a)
        _register(client, b)
        assert _attach(client, a, account_ref=f"shared-{i}").status_code == 200
        assert _attach(client, b, account_ref=f"shared-{i}").status_code == 200
        barrier = threading.Barrier(2)
        results = []

        def do_verify(aid):
            barrier.wait()
            try:
                db.verify_subscription(TENANT, aid, "test-admin", "")
                results.append("ok")
            except ValueError as e:
                results.append(str(e))

        threads = [threading.Thread(target=do_verify, args=(x,)) for x in (a, b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(results) == ["ok", "subscription_bound"]
        valid = [s for s in db.list_subscriptions(TENANT)
                 if s["account_ref_hash"] == hashlib.sha256(f"shared-{i}".encode()).hexdigest()
                 and s["status"] == "valid"]
        assert len(valid) == 1


# --- Codex P2 regressions, round 1 (PR #50 re-review, 2026-12-08 02:12 ET) ---


def test_codex1_admission_consumes_confirmation_atomically(client):
    # Codex P2-1: the owner confirmation must be consumed in the same
    # transaction as the status change. A confirmation already used when
    # admission runs (concurrent request, or a crash-retry after the
    # first admission committed but before its separate consume) must
    # admit nothing.
    _register(client, "worker-a")
    assert _attach(client, "worker-a").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    approval_id = _confirm(client, "worker-a")
    assert db.consume_approval(approval_id) is True
    outcome, _row = db.approve_agent_with_subscription(
        TENANT, "worker-a", consume_approval_id=approval_id
    )
    assert outcome == "confirmation_consumed"
    assert _status("worker-a") == "Pending"
    # Fresh confirmation: admission and consume commit together.
    approval_id = _confirm(client, "worker-a")
    outcome, _row = db.approve_agent_with_subscription(
        TENANT, "worker-a", consume_approval_id=approval_id
    )
    assert outcome == "ok"
    assert _status("worker-a") == "Active"
    assert db.consume_approval(approval_id) is False  # already used


def test_codex1_expire_only_the_observed_row(client):
    # Codex P2-2: a renewal verified after the review observed the old
    # row must not be expired in the old row's place.
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="seat-1")
    old_id = db.get_subscription(TENANT, "worker-a")["subscription_id"]
    _expire_valid_row_in_db("worker-a", "2020-01-01T00:00:00Z")
    assert _attach(client, "worker-a", account_ref="seat-2").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    row, suspended, outcome = db.transition_subscription_status(
        TENANT, "worker-a", "expired", subscription_id=old_id
    )
    assert outcome == "not_flippable"
    assert suspended is False
    assert db.get_subscription(TENANT, "worker-a")["status"] == "valid"
    assert _status("worker-a") == "Active"
    # The observed row, still valid and overdue, does expire.
    _register(client, "worker2")
    admit_agent(client, TENANT_KEY, "worker2", account_ref="seat-3")
    row2_id = db.get_subscription(TENANT, "worker2")["subscription_id"]
    _expire_valid_row_in_db("worker2", "2020-01-01T00:00:00Z")
    row, suspended, outcome = db.transition_subscription_status(
        TENANT, "worker2", "expired", subscription_id=row2_id
    )
    assert outcome == "ok" and suspended is True
    assert row["status"] == "expired"
    assert _status("worker2") == "Suspended"


def test_codex1_review_expiry_race_with_renewal(client, monkeypatch):
    # Codex P2-2 at review level: the renewal lands between the scan
    # (which observed the overdue row) and the expiry transaction.
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="seat-1")
    _expire_valid_row_in_db("worker-a", "2020-01-01T00:00:00Z")
    real_transition = db.transition_subscription_status

    def _renew_then_transition(*args, **kwargs):
        assert _attach(client, "worker-a", account_ref="seat-2").status_code == 200
        assert _verify(client, "worker-a").status_code == 200
        return real_transition(*args, **kwargs)

    monkeypatch.setattr(db, "transition_subscription_status", _renew_then_transition)
    subscriptions.review_once(now="2020-01-10T00:00:00+00:00")
    assert _status("worker-a") == "Active"
    assert db.get_subscription(TENANT, "worker-a")["status"] == "valid"
    assert "subscription.expired" not in _actions()


def test_codex1_unrecorded_suspend_rechecks_atomically(client, monkeypatch):
    # Codex P2-3: enforcement must not suspend a member whose record
    # appeared after the review's read.
    db.insert_agent("legacy", TENANT, "legacy", "http://legacy.invalid", [],
                    "Active", now_iso())
    assert db.suspend_agent_if_unrecorded(TENANT, "legacy") is True
    assert _status("legacy") == "Suspended"
    # A record of any status counts as recorded: this member was revoked,
    # then re-admitted on a new subscription.
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    assert client.post("/agents/worker-a/subscription/revoke", json={},
                       headers=_h(TENANT_KEY)).status_code == 200
    assert _attach(client, "worker-a", account_ref="seat-2").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    approval_id = _confirm(client, "worker-a")
    assert _approve(client, "worker-a", approval_id).status_code == 200
    assert _status("worker-a") == "Active"
    assert db.suspend_agent_if_unrecorded(TENANT, "worker-a") is False
    assert _status("worker-a") == "Active"
    # Review level, enforcement on: the member is not suspended either.
    monkeypatch.setattr(config, "SUBSCRIPTION_ENFORCE_UNRECORDED", True)
    subscriptions.review_once()
    assert _status("worker-a") == "Active"


# --- Codex P2 regressions, round 2 (PR #50 re-review, 2026-12-08 02:27 ET) ---


def test_codex2_already_active_consumes_confirmation(client):
    # Codex P2-1: a confirmation presented to an already-Active member
    # must not stay live for a later admission.
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a")
    again = _confirm(client, "worker-a")
    r = _approve(client, "worker-a", again)
    assert r.status_code == 200 and r.json()["status"] == "Active"
    assert db.get_approval(again)["used"] == 1
    # Suspend, re-subscribe, and try the same confirmation again: it is
    # spent, so admission needs a fresh owner confirmation.
    assert client.post("/agents/worker-a/suspend", headers=_h(TENANT_KEY)).status_code == 200
    assert _attach(client, "worker-a", account_ref="seat-2").status_code == 200
    assert _verify(client, "worker-a").status_code == 200
    r = _approve(client, "worker-a", again)
    assert r.status_code == 403 and r.json()["detail"] == "admission_not_confirmed"


def test_codex2_subscription_binding_is_global(client):
    # Codex P2-2: one paid subscription backs at most one Active member
    # in the whole Hub, not one per tenant.
    _register(client, "worker-a")
    admit_agent(client, TENANT_KEY, "worker-a", account_ref="shared-acct")
    shared_hash = hashlib.sha256(b"shared-acct").hexdigest()
    # Same account hash in another tenant: verification must refuse.
    # (agent_id is globally unique, so the other tenant's member is a
    # different id; the binding under test is the account hash.)
    r = client.post(
        "/agents",
        json={"agent_id": "worker-x", "name": "worker-x",
              "endpoint": "http://worker-x.invalid"},
        headers=_h(DEMO_KEY),
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/agents/worker-x/subscription",
        json={"vendor": "muse", "plan_label": "Muse Pro",
              "account_ref_hash": shared_hash,
              "reference": "test-receipt-001", "expires_at": FUTURE,
              "notes": "test"},
        headers=_h(DEMO_KEY),
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/agents/worker-x/subscription/verify",
        json={"verified_by": "test-admin", "notes": "test verify"},
        headers=_h(DEMO_KEY),
    )
    assert r.status_code == 403 and r.json()["detail"] == "subscription_bound"
    assert db.get_subscription(DEMO_TENANT, "worker-x")["status"] == "pending_verification"
    # And admission in the other tenant refuses the same way.
    r = client.post(
        "/approvals",
        json={"operation": "agent.admit", "target": "worker-x", "reason": "test"},
        headers=_h(DEMO_KEY),
    )
    assert r.status_code == 200, r.text
    approval_id = r.json()["approval_id"]
    r = client.post(f"/approvals/{approval_id}/approve", json={"reason": "test"},
                    headers=_h(DEMO_KEY))
    assert r.status_code == 200, r.text
    r = client.post("/agents/worker-x/approve", json={"approval_id": approval_id},
                    headers=_h(DEMO_KEY))
    assert r.status_code == 403 and r.json()["detail"] == "subscription_missing"
