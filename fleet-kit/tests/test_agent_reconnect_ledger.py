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
            {"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}})),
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
        "agent_id": "worker-a", "name": "worker-a",
        "endpoint": "http://worker.local"}, headers=tenant).status_code == 200
    admit_agent(client, "tenant-key-a", "worker-a",
                account_ref="test-subscription-worker")

    r = client.post("/agents/worker-a/heartbeat", json={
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
        r = client.post("/agents/worker-a/heartbeat", json=body,
                        headers=worker)
        assert r.json()["connection"]["reconnect_count"] == 1
    r = client.post("/agents/worker-a/heartbeat", headers=worker)
    assert r.status_code == 200
    assert r.json()["connection"]["reconnect_count"] == 1

    # Retrying the same event id never double-counts (F1).
    r = client.post("/agents/worker-a/heartbeat", json={
        "reconnected": True, "reconnect_event_id": "evt-1",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 1
    assert (r.json()["connection"]["last_disconnect_reason"]
            == "watch_status_502: bad gateway")
    # A new disconnect event counts again.
    r = client.post("/agents/worker-a/heartbeat", json={
        "reconnected": True, "disconnect_reason": "watch_status_0",
        "reconnect_event_id": "evt-2",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 2

    # A retry of the OLDER episode after a newer one counted still
    # dedupes (per-episode table, not just last-event column).
    r = client.post("/agents/worker-a/heartbeat", json={
        "reconnected": True, "reconnect_event_id": "evt-1",
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 2
    # Legacy report with no event id still counts (cannot dedupe),
    # and disconnect_reason=None preserves the previous reason (M4).
    r = client.post("/agents/worker-a/heartbeat", json={
        "reconnected": True,
    }, headers=worker)
    assert r.json()["connection"]["reconnect_count"] == 3
    assert (r.json()["connection"]["last_disconnect_reason"]
            == "watch_status_0")
    # C1 controls are stripped from the reason (M4).
    r = client.post("/agents/worker-a/heartbeat", json={
        "reconnected": True,
        "disconnect_reason": "watch_status_502\x9b[31m red\x85",
        "reconnect_event_id": "evt-3",
    }, headers=worker)
    assert (r.json()["connection"]["last_disconnect_reason"]
            == "watch_status_502[31m red")

    # Ledger is queryable on the agents list too.
    rows = client.get("/agents", headers=tenant).json()
    row = [a for a in rows if a["agent_id"] == "worker-a"][0]
    assert row["connection"]["reconnect_count"] == 4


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
        (204, {}),   # any 2xx acks the pending report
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


def _run_watch(monkeypatch, responses, sleep=None):
    calls = []
    it = iter(responses)

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path, body))
        return next(it)

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", sleep or (lambda s: None))
    monkeypatch.setattr(ac, "AGENT_ID", "guse")
    args = SimpleNamespace(wait=25, since=0, limit=50, ack=False,
                           loop=True, mark_working=False)
    rc = ac.cmd_watch(args)
    hb = [b for m, p, b in calls if p == "/agents/guse/heartbeat"]
    return rc, calls, hb


def test_pending_recovery_survives_second_disconnect(monkeypatch):
    # F1 queue: first report unacked (503), watch drops again, the
    # transient cycle retries the pending report (503 again), then
    # recovery #2 queues behind it -- both land, in order, same ids.
    rc, calls, hb = _run_watch(monkeypatch, [
        (502, {"detail": "a"}),
        (200, {"events": [], "next_cursor": 1}),
        (503, {}),                       # report A fails
        (502, {"detail": "b"}),          # drops again
        (503, {}),                       # transient retry of A fails
        (200, {"events": [], "next_cursor": 2}),
        (200, {}),                       # A lands
        (200, {}),                       # B lands
        (401, {"detail": "revoked"}),
    ])
    assert rc == 1
    assert [b["disconnect_reason"] for b in hb] == [
        "watch_status_502: a"] * 3 + ["watch_status_502: b"]
    ids = [b["reconnect_event_id"] for b in hb]
    assert ids[0] == ids[1] == ids[2] != ids[3]


def test_transient_watch_failure_still_heartbeats(monkeypatch):
    # F2: watch 502s repeatedly; once the keepalive cadence elapses a
    # plain heartbeat is attempted even though watch never succeeds.
    clock = {"t": 0.0}
    monkeypatch.setattr(ac.time, "monotonic", lambda: clock["t"])

    def sleep(s):
        clock["t"] += s

    rc, calls, hb = _run_watch(monkeypatch, [
        (502, {"detail": "bad gateway"}),
        (502, {"detail": "bad gateway"}),
        (502, {"detail": "bad gateway"}),
        (502, {"detail": "bad gateway"}),
        (502, {"detail": "bad gateway"}),
        (502, {"detail": "bad gateway"}),   # t=31: cadence elapsed
        (200, {"ok": True}),                # keepalive heartbeat
        (401, {"detail": "revoked"}),
    ], sleep=sleep)
    assert rc == 1
    assert hb == [{}]


def test_non_dict_200_watch_body_is_transient(monkeypatch):
    # M2: degraded 200 with a list body must not crash the watcher.
    rc, calls, hb = _run_watch(monkeypatch, [
        (200, ["not", "a", "dict"]),
        (200, {"events": [], "next_cursor": 3}),
        (200, {"ok": True}),
        (401, {"detail": "revoked"}),
    ])
    assert rc == 1
    assert len(hb) == 1 and hb[0]["reconnected"] is True
    assert hb[0]["disconnect_reason"] == "watch_status_200: non_dict_body"


def test_enrich_connection_tolerates_inf_count():
    # M1: a stored REAL Inf must not 500 get/list.
    from app.registry import _enrich_connection
    row = _enrich_connection({"reconnect_count": float("inf")})
    assert row["connection"]["reconnect_count"] == 0


def test_record_heartbeat_tenant_none_counts_reconnect():
    # M3: tenant_id=None scopes by agent_id (PK), never silent no-op.
    from app import storage as db
    db.insert_agent("solo", "tenant-a", "solo", "http://solo.local",
                    [], "Active", "2026-12-17T00:00:00Z")
    assert db.record_agent_heartbeat(
        "solo", "2026-12-17T00:00:00Z", tenant_id=None,
        reconnected=True, disconnect_reason="watch_status_0",
        reconnect_event_id="evt-solo")
    row = db.get_agent("solo", tenant_id="tenant-a")
    assert row["reconnect_count"] == 1


def test_ack_failure_disconnect_still_heartbeats(monkeypatch):
    # F2-residual: disconnect entered via ack transient failure must
    # initialise the keepalive clock; watch 502s afterwards still get
    # plain heartbeat attempts at cadence.
    calls = []
    clock = [1000.0]
    responses = iter([
        (200, {"events": [{"delivery_id": "d1", "task_id": "t1"}],
               "next_cursor": 1}),
        (200, {"ok": True}),        # cycle heartbeat flush (plain)
        (502, {"detail": "ack down"}),
        (502, {"detail": "watch down"}),
        (200, {"ok": True}),        # keepalive heartbeat
        (401, {"detail": "revoked"}),
    ])

    def fake_request(method, path, body=None, hub=None, key=None, timeout=30):
        calls.append((method, path, body))
        return next(responses)

    def fake_sleep(seconds):
        clock[0] += 31.0

    monkeypatch.setattr(ac, "request", fake_request)
    monkeypatch.setattr(ac, "_watch_sleep", fake_sleep)
    monkeypatch.setattr(ac.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ac, "AGENT_ID", "guse")
    args = SimpleNamespace(wait=25, since=0, limit=50, ack=True,
                           loop=True, mark_working=False)
    assert ac.cmd_watch(args) == 1
    hb = [b for m, p, b in calls if p == "/agents/guse/heartbeat"]
    assert len(hb) >= 2  # cycle flush + keepalive during disconnect
