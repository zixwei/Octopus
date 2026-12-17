"""Auto-reconnect + heartbeat keepalive (2026-12-17).

Server: a recovery heartbeat (reconnected=True) increments the
connection ledger exactly once and records reason/time; plain
heartbeats never increment. Client: --loop caps each long-poll
segment at HEARTBEAT_INTERVAL_SECONDS whatever --wait was asked, and
the first heartbeat after a disconnect reports the recovery.
"""
import json
import os
import sys
from types import SimpleNamespace

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import agent_connect as ac  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "reconnect.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tenant-key-a": "tenant-a"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(
            {"key-worker": {"agent_id": "worker", "tenant_id": "tenant-a"}})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield


def test_recovery_heartbeat_records_ledger_once():
    client = TestClient(app)
    tenant = {"X-API-Key": "tenant-key-a"}
    worker = {"X-API-Key": "key-worker"}
    assert client.post("/agents", json={
        "agent_id": "worker", "name": "worker",
        "endpoint": "http://worker.local"}, headers=tenant).status_code == 200
    admit_agent(client, "tenant-key-a", "worker",
                account_ref="test-subscription-worker")

    r = client.post("/agents/worker/heartbeat", json={
        "reconnected": True,
        "disconnect_reason": "watch_status_502: bad gateway",
        "reconnect_event_id": "evt-1",
    }, headers=worker)
    assert r.status_code == 200
    conn = r.json()["connection"]
    assert conn["reconnect_count"] == 1
    assert conn["last_disconnect_reason"] == "watch_status_502: bad gateway"
    assert conn["last_reconnect_at"] == conn["last_heartbeat_at"]
    assert conn["heartbeat_interval_seconds"] == 30
    assert conn["online_threshold_seconds"] == 360
    assert r.json()["presence"] == "online"

    # Plain keepalive heartbeats (and a bodyless one) never increment.
    for body in ({}, {"reconnected": False}):
        r = client.post("/agents/worker/heartbeat", json=body,
                        headers=worker)
        assert r.json()["connection"]["reconnect_count"] == 1
    r = client.post("/agents/worker/heartbeat", headers=worker)
    assert r.status_code == 200
    assert r.json()["connection"]["reconnect_count"] == 1

    # Retrying the same event id never double-counts (F1).
    r = client.post("/agents/worker/heartbeat", json={
        "reconnected": True, "reconnect_event_id": "evt-1",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 1
    assert (r.json()["connection"]["last_disconnect_reason"]
            == "watch_status_502: bad gateway")
    # A new disconnect event counts again.
    r = client.post("/agents/worker/heartbeat", json={
        "reconnected": True, "disconnect_reason": "watch_status_0",
        "reconnect_event_id": "evt-2",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 2

    # Legacy no-id recovery reports still count after id events.
    r = client.post("/agents/worker/heartbeat", json={
        "reconnected": True, "disconnect_reason": "legacy",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 3

    # Ledger is queryable on the agents list too.
    rows = client.get("/agents", headers=tenant).json()
    row = [a for a in rows if a["agent_id"] == "worker"][0]
    assert row["connection"]["reconnect_count"] == 3


def test_watch_loop_caps_segment_and_reports_recovery(monkeypatch):
    calls = []
    responses = iter([
        (502, {"detail": "bad gateway"}),
        (200, {"events": [], "next_cursor": 7}),
        (200, {"ok": True}),   # recovery heartbeat
        (401, {"detail": "revoked"}),
    ])

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path, body))
        return next(responses)

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", lambda s: None)
    monkeypatch.setattr(ac, "AGENT_ID", "guse")
    args = SimpleNamespace(wait=300, since=5, limit=50, ack=False,
                           loop=True, mark_working=False)
    assert ac.cmd_watch(args) == 1
    watch = [p for m, p, _ in calls if m == "GET"]
    # Segment capped at heartbeat interval; cursor never rewound.
    assert all("wait=30" in p for p in watch)
    assert "since=5" in watch[0] and "since=7" in watch[-1]
    hb = [b for m, p, b in calls if p == "/agents/guse/heartbeat"]
    assert len(hb) == 1 and hb[0]["reconnected"] is True
    assert hb[0]["disconnect_reason"] == "watch_status_502: bad gateway"
    assert hb[0]["reconnect_event_id"]


def test_recovery_report_retried_until_it_lands(monkeypatch):
    # F1: first recovery heartbeat fails transiently; the report is
    # retained and retried next cycle with the same event id.
    calls = []
    responses = iter([
        (502, {"detail": "bad gateway"}),
        (200, {"events": [], "next_cursor": 1}),
        (503, {"detail": "heartbeat path down"}),
        (200, {"events": [], "next_cursor": 2}),
        (200, {"ok": True}),
        (401, {"detail": "revoked"}),
    ])

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path, body))
        return next(responses)

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", lambda s: None)
    monkeypatch.setattr(ac, "AGENT_ID", "guse")
    args = SimpleNamespace(wait=25, since=0, limit=50, ack=False,
                           loop=True, mark_working=False)
    assert ac.cmd_watch(args) == 1
    hb = [b for m, p, b in calls if p == "/agents/guse/heartbeat"]
    assert len(hb) == 2
    assert hb[0]["reconnect_event_id"] == hb[1]["reconnect_event_id"]


def test_two_disconnects_undelivered_reports_both_queued(monkeypatch):
    # F1-residual(a): second disconnect must not overwrite the first
    # undelivered recovery report; both land, in order, distinct ids.
    calls = []
    responses = iter([
        (502, {"detail": "down-1"}),
        (200, {"events": [], "next_cursor": 1}),
        (503, {"detail": "hb down"}),          # report 1 fails
        (502, {"detail": "down-2"}),           # second disconnect
        (200, {"events": [], "next_cursor": 2}),
        (200, {"ok": True}),                   # report 1 lands
        (200, {"ok": True}),                   # report 2 lands
        (401, {"detail": "revoked"}),
    ])

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path, body))
        return next(responses)

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", lambda s: None)
    monkeypatch.setattr(ac, "AGENT_ID", "guse")
    args = SimpleNamespace(wait=25, since=0, limit=50, ack=False,
                           loop=True, mark_working=False)
    assert ac.cmd_watch(args) == 1
    hb = [b for m, p, b in calls if p == "/agents/guse/heartbeat"]
    assert len(hb) == 3
    assert hb[0]["reconnect_event_id"] == hb[1]["reconnect_event_id"]
    assert hb[2]["reconnect_event_id"] != hb[0]["reconnect_event_id"]
    assert "down-2" in hb[2]["disconnect_reason"]
