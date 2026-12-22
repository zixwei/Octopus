"""Anti-crack 4a device limit: limit, confirmation, unbind, anomaly
gradient, suspend/unfreeze, concurrency, forged runner_id."""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {"muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "tkey-a"}
MUSE = {"X-API-Key": "muse-key"}


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "device4a.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr(config, "DEVICE_LIMIT_ENABLED", True)
    monkeypatch.setattr(config, "DEVICE_LIMIT_MAX", 3)
    monkeypatch.setattr(config, "DEVICE_ANOMALY_WARN_24H", 2)
    monkeypatch.setattr(config, "DEVICE_ANOMALY_LIMIT_24H", 3)
    storage.init_db()
    from app.main import app
    with TestClient(app) as client:
        r = client.post("/agents", headers=ADMIN, json={
            "agent_id": "muse", "name": "Muse",
            "endpoint": "http://muse"})
        assert r.status_code == 200, r.text
        admit_agent(client, "tkey-a", "muse")
        yield client


def _register(client, rid, headers=MUSE, **kw):
    body = {"runner_id": rid, "device_name": rid}
    body.update(kw)
    return client.post("/runners/register", json=body, headers=headers)


def _confirm_admin(client, rid):
    # Account confirmation: tenant-admin credential confirms a device
    # first seen as pending, or registers it confirmed directly.
    r = _register(client, rid, headers=ADMIN, agent_id="muse")
    assert r.status_code == 200, r.text
    return r.json()


def test_pending_then_confirm_then_limit_refuses_fourth(hub, monkeypatch):
    # Isolate the device limit from the anomaly gradient.
    monkeypatch.setattr(config, "DEVICE_ANOMALY_LIMIT_24H", 99)
    # New device with agent credential alone: pending, not counted.
    r = _register(hub, "dev-1")
    assert r.status_code == 200
    assert r.json()["device_decision"] == "pending"
    assert r.json()["reason_code"] == "DEVICE_CONFIRMATION_REQUIRED"
    tokens = {}
    for rid in ("dev-1", "dev-2", "dev-3"):
        out = _confirm_admin(hub, rid)
        assert out["device_decision"] == "allowed"
        tokens[rid] = out["device_token"]
    # 4th confirmed device refused, old three unaffected.
    r = _register(hub, "dev-4", headers=ADMIN, agent_id="muse")
    assert r.status_code == 403
    assert "DEVICE_LIMIT_EXCEEDED" in r.text
    for rid in ("dev-1", "dev-2", "dev-3"):
        r = _register(hub, rid, device_token=tokens[rid])
        assert r.status_code == 200, r.text
    # Unbind frees a slot; the new device can then enter.
    r = hub.post("/runners/dev-3/unbind",
                 json={"agent_id": "muse"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    out = _confirm_admin(hub, "dev-4")
    assert out["device_decision"] == "allowed"


def test_forged_runner_id_without_token_refused(hub):
    out = _confirm_admin(hub, "dev-1")
    token = out["device_token"]
    # Forged: same runner_id, no/wrong token cannot take over.
    assert _register(hub, "dev-1").status_code == 403
    r = _register(hub, "dev-1", device_token="forged")
    assert r.status_code == 403
    assert "DEVICE_TOKEN_INVALID" in r.text
    # Real token passes; sibling confirmation via old device works.
    assert _register(hub, "dev-1", device_token=token).status_code == 200
    r = _register(hub, "dev-2", confirm_with_runner_id="dev-1",
                  confirm_with_token=token)
    assert r.status_code == 200
    assert r.json()["device_decision"] == "allowed"
    # Forged sibling token cannot confirm a new device.
    r = _register(hub, "dev-3", confirm_with_runner_id="dev-1",
                  confirm_with_token="forged")
    assert r.json()["device_decision"] == "pending"


def test_anomaly_warn_and_limit(hub):
    # >2 new devices in 24h warns; >3 refuses new registrations.
    outs = [_confirm_admin(hub, f"dev-{i}") for i in (1, 2)]
    assert outs[1]["reason_code"] == ""
    r = _register(hub, "dev-3", headers=ADMIN, agent_id="muse")
    assert r.status_code == 200
    assert r.json()["reason_code"] == "DEVICE_ANOMALY_WARN"
    r = _register(hub, "dev-4", headers=ADMIN, agent_id="muse")
    assert r.status_code == 403
    assert "DEVICE_ANOMALY_LIMITED" in r.text


def test_suspend_and_unfreeze_admin_only(hub):
    out = _confirm_admin(hub, "dev-1")
    token = out["device_token"]
    # Agent credential cannot suspend/unfreeze.
    r = hub.post("/runners/dev-1/suspend", json={}, headers=MUSE)
    assert r.status_code == 403
    r = hub.post("/runners/dev-1/suspend",
                 json={"agent_id": "muse"}, headers=ADMIN)
    assert r.status_code == 200
    assert _register(hub, "dev-1", device_token=token).status_code == 403
    r = hub.post("/runners/dev-1/unfreeze",
                 json={"agent_id": "muse"}, headers=ADMIN)
    assert r.status_code == 200
    assert _register(hub, "dev-1", device_token=token).status_code == 200
    status = hub.get("/runners/devices/status?agent_id=muse",
                     headers=ADMIN).json()
    events = [e["event"] for e in status["events"]]
    assert "suspended" in events and "unfrozen" in events


def test_concurrent_registrations_cannot_exceed_limit(hub):
    _confirm_admin(hub, "dev-1")
    _confirm_admin(hub, "dev-2")
    results = []

    def attempt(rid):
        r = _register(hub, rid, headers=ADMIN, agent_id="muse")
        results.append(r.status_code)

    threads = [threading.Thread(target=attempt, args=(f"race-{i}",))
               for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Exactly one wins the last slot (anomaly limit may also refuse).
    assert results.count(200) == 1, results
    status = hub.get("/runners/devices/status?agent_id=muse",
                     headers=ADMIN).json()
    assert status["confirmed"] == 3


def test_quota_shared_across_agents_same_account(hub, monkeypatch):
    monkeypatch.setattr(config, "DEVICE_ANOMALY_LIMIT_24H", 99)
    r = hub.post("/agents", headers=ADMIN, json={
        "agent_id": "wuse", "name": "Wuse", "endpoint": "http://wuse"})
    assert r.status_code == 200, r.text
    admit_agent(hub, "tkey-a", "wuse", account_ref="other-account")
    for rid in ("dev-1", "dev-2", "dev-3"):
        _confirm_admin(hub, rid)
    # Same account, different agent: quota already full.
    r = _register(hub, "dev-w1", headers=ADMIN, agent_id="wuse")
    assert r.status_code == 403
    assert "DEVICE_LIMIT_EXCEEDED" in r.text


def test_inactive_90d_released_and_legacy_expiry(hub, monkeypatch):
    monkeypatch.setattr(config, "DEVICE_ANOMALY_LIMIT_24H", 99)
    monkeypatch.setattr(config, "DEVICE_INACTIVE_RELEASE_DAYS", 90)
    for rid in ("dev-1", "dev-2", "dev-3"):
        _confirm_admin(hub, rid)
    with storage.connect() as conn:
        conn.execute(
            "UPDATE agent_runners SET last_seen_at="
            "'2026-01-01T00:00:00+00:00' WHERE runner_id='dev-1'")
        conn.commit()
    out = _confirm_admin(hub, "dev-4")  # dev-1 released, slot free
    assert out["device_decision"] == "allowed"
    # Tokenless confirmed row not on explicit list: exemption lapses.
    with storage.connect() as conn:
        conn.execute(
            "UPDATE agent_runners SET device_token_hash='' "
            "WHERE runner_id='dev-2'")
        conn.commit()
    monkeypatch.setattr(config, "DEVICE_LEGACY_EXEMPT_RUNNERS", ())
    r = _register(hub, "dev-2")
    assert r.json()["device_decision"] == "pending"


def test_unfreeze_appeal_sla_escalation(hub, monkeypatch):
    monkeypatch.setattr(config, "DEVICE_UNFREEZE_SLA_HOURS", 24)
    _confirm_admin(hub, "dev-1")
    hub.post("/runners/dev-1/suspend",
             json={"agent_id": "muse"}, headers=ADMIN)
    r = hub.post("/runners/dev-1/unfreeze-request",
                 json={"agent_id": "muse"}, headers=MUSE)
    assert r.status_code == 200, r.text
    status = hub.get("/runners/devices/status?agent_id=muse",
                     headers=ADMIN).json()
    assert status["unfreeze_appeals"][0]["escalated_to_admin"] is False
    with storage.connect() as conn:
        conn.execute(
            "UPDATE device_events SET created_at="
            "'2026-01-01T00:00:00+00:00' "
            "WHERE event='unfreeze_requested'")
        conn.commit()
    status = hub.get("/runners/devices/status?agent_id=muse",
                     headers=ADMIN).json()
    assert status["unfreeze_appeals"][0]["escalated_to_admin"] is True
