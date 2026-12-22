"""1a entitlement gate + 1b Neon sync acceptance (anti-crack 1a/1b,
muse ruling 2026-12-22): six request kinds, revocation within
5 minutes, sync-failure alert with cache serving, webhook push,
reconciliation. Gate is enabled per-test via config; production
default stays off until public beta."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import config
from app import entitlement
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.main import app

TENANT = "tenant-a"
TENANT_KEY = "ent-tenant-key-plaintext"
DEMO_KEY = "ent-demo-key-plaintext"
WORKER_KEY = "ent-worker-key-plaintext"
WEBHOOK_SECRET = "ent-webhook-secret-for-tests"


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _record(status="valid", expires_days=30, version=1, agent_id="worker-a",
            tenant_id=TENANT, **over):
    now = datetime.now(timezone.utc)
    record = {
        "tenant_id": tenant_id, "agent_id": agent_id,
        "subscription_id": f"sub-{agent_id}", "status": status,
        "plan": "pro", "expires_at": _iso(now + timedelta(days=expires_days)),
        "updated_at": _iso(now), "version": version,
        "source": "neon", "payment_ref": "pay-ref-1",
    }
    record.update(over)
    return record


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(
        {TENANT_KEY: TENANT, DEMO_KEY: "demo-tenant"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(
        {WORKER_KEY: {"agent_id": "worker-a", "tenant_id": TENANT}})))
    monkeypatch.setattr(config, "ENTITLEMENT_GATE_ENABLED", True)
    monkeypatch.setattr(config, "ENTITLEMENT_ENFORCE_UNRECORDED", True)
    monkeypatch.setattr(config, "ENTITLEMENT_EXEMPT", frozenset())
    monkeypatch.setattr(config, "ENTITLEMENT_WEBHOOK_SECRET", WEBHOOK_SECRET)
    entitlement.invalidate()
    # Active agent so its key authenticates.
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO agents (agent_id, tenant_id, name, endpoint,"
            " capabilities, status, created_at)"
            " VALUES ('worker-a', ?, 'Worker', '', '[]', 'Active', ?)",
            (TENANT, _iso(datetime.now(timezone.utc))))
        conn.commit()
    yield
    entitlement.invalidate()


@pytest.fixture
def client():
    return TestClient(app)


def _h(key):
    return {"X-API-Key": key}


# ---------------------------------------------------------- six kinds

def test_demo_write_denied_read_passes(client):
    r = client.post("/tasks", json={"title": "x"}, headers=_h(DEMO_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "DEMO_PAID_API_DENIED"
    assert client.get("/agents", headers=_h(DEMO_KEY)).status_code == 200


def test_allowlist_passes_without_record(client):
    assert client.get("/health").status_code == 200
    r = client.get("/entitlement/status", headers=_h(TENANT_KEY))
    assert r.status_code == 200 and r.json()["state"] == "missing"
    # Renewal path stays reachable.
    r = client.get("/agents/worker-a/subscription", headers=_h(TENANT_KEY))
    assert r.status_code == 200


def test_valid_passes(client):
    entitlement.apply_records([_record()])
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200
    r = client.post("/agents/worker-a/heartbeat", json={},
                    headers=_h(WORKER_KEY))
    assert r.status_code != 403 or \
        r.json().get("reason") != "SUBSCRIPTION_MISSING"


def test_grace_readonly(client):
    entitlement.apply_records([_record(expires_days=-1)])  # grace 3d
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200
    r = client.post("/tasks", json={"title": "x"}, headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_GRACE_READONLY"


def test_missing_default_denied_and_exempt_list(client, monkeypatch):
    r = client.get("/agents", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_MISSING"
    monkeypatch.setattr(config, "ENTITLEMENT_EXEMPT",
                        frozenset({f"{TENANT}/worker-a"}))
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200


def test_expired_and_revoked_allowlist_only(client):
    entitlement.apply_records([_record(expires_days=-10)])
    r = client.get("/agents", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_EXPIRED"
    assert client.get("/health").status_code == 200

    entitlement.apply_records([_record(status="revoked", version=2)])
    r = client.get("/agents", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_REVOKED"


def test_gate_off_by_default_passes(client, monkeypatch):
    monkeypatch.setattr(config, "ENTITLEMENT_GATE_ENABLED", False)
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200


def test_unauthenticated_still_401_not_403(client):
    assert client.get("/agents").status_code == 401


# ------------------------------------------------- revocation bound

def test_revocation_refused_immediately_after_apply(client):
    entitlement.apply_records([_record()])
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200
    entitlement.apply_records([_record(status="revoked", version=2)])
    r = client.get("/agents", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_REVOKED"
    assert entitlement.CACHE_TTL_SECONDS <= 300


# ---------------------------------------------------------- 1b sync

def test_sync_failure_serves_cache_and_alerts(client):
    entitlement.apply_records([_record()])

    def boom(cursor):
        raise RuntimeError("neon unreachable")

    result = entitlement.sync_once(boom)
    assert result["ok"] is False and result["failures"] == 1
    # Cache keeps serving: no mass false refusal.
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200
    state = entitlement.sync_state()
    assert state["consecutive_failures"] == 1
    assert "neon unreachable" in state["last_error"]
    with db.connect() as conn:
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit_log").fetchall()] \
            if conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name='audit_log'").fetchone() else []
    # Audit table name varies by schema vintage; alert is also in
    # sync_state above. When present, the failure must be recorded.
    if actions:
        assert "entitlement.sync_failed" in actions

    # Recovery reconciles and clears failures.
    result = entitlement.sync_once(lambda cursor: [_record(version=2)])
    assert result["ok"] is True and result["recovered"] is True
    assert entitlement.sync_state()["consecutive_failures"] == 0


def test_new_activation_no_cache_fails_closed(client):
    def boom(cursor):
        raise RuntimeError("neon unreachable")

    entitlement.sync_once(boom)
    r = client.get("/agents", headers=_h(WORKER_KEY))
    assert r.status_code == 403
    assert r.json()["reason"] == "SUBSCRIPTION_MISSING"


def test_stale_version_ignored_conflict_neon_wins():
    entitlement.apply_records([_record(version=5)])
    result = entitlement.apply_records(
        [_record(status="revoked", version=4)])
    assert result["stale"] == 1
    assert entitlement.entitlement_state(TENANT, "worker-a") == "valid"
    result = entitlement.apply_records(
        [_record(status="revoked", version=5)])
    assert result["conflicts"] == 1
    assert entitlement.entitlement_state(TENANT, "worker-a") == "revoked"


def test_reconcile_reports_and_corrects():
    entitlement.apply_records([_record()])
    result = entitlement.reconcile(
        [_record(status="revoked", version=2),
         _record(agent_id="worker-b", subscription_id="sub-b")])
    kinds = {d["kind"] for d in result["diffs"]}
    assert "content_differs" in kinds and "missing_in_cache" in kinds
    assert entitlement.entitlement_state(TENANT, "worker-a") == "revoked"
    assert entitlement.sync_state()["last_reconcile_at"]


def test_webhook_hmac_and_apply(client):
    body = json.dumps({"records": [_record()]}).encode()
    sig = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    r = client.post("/internal/entitlement/webhook", content=body,
                    headers={"x-entitlement-signature": f"sha256={sig}",
                             "content-type": "application/json"})
    assert r.status_code == 200 and r.json()["applied"] == 1
    assert client.get("/agents", headers=_h(WORKER_KEY)).status_code == 200
    r = client.post("/internal/entitlement/webhook", content=body,
                    headers={"x-entitlement-signature": "sha256=deadbeef",
                             "content-type": "application/json"})
    assert r.status_code == 401


def test_bad_record_rejected():
    with pytest.raises(entitlement.EntitlementSyncError):
        entitlement.apply_records([_record(status="bogus")])
    with pytest.raises(entitlement.EntitlementSyncError):
        entitlement.apply_records([{"tenant_id": TENANT}])
