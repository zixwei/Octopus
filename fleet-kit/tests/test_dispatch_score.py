"""Dispatch score ledger: auto-record, score, recommend (no auto-dispatch)."""
import json
import os
from datetime import datetime, timedelta, timezone
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, dispatch_score, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-fast": {"agent_id": "fast", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}
AGENT = {"X-API-Key": "key-fast"}
ADMIN_B = {"X-API-Key": "key-b"}


def _recent(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "dispatch_score.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("fast", "slow"):
        r = c.post("/agents", json={"agent_id": agent_id,
                                    "name": agent_id,
                                    "endpoint": f"http://{agent_id}"},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"ds-{agent_id}")
    return c


def _run_task(client, agent_id, outcome):
    r = client.post("/tasks", json={"agent_id": agent_id, "title": "t"},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    for status in ("working", outcome):
        r = client.post(f"/tasks/{tid}/status",
                        json={"status": status}, headers=ADMIN)
        assert r.status_code == 200, r.text
    return tid


def test_ledger_auto_records_and_scores(client):
    for _ in range(3):
        _run_task(client, "fast", "completed")
    _run_task(client, "slow", "failed")
    r = client.get("/dispatch/scores?window_days=7", headers=ADMIN)
    assert r.status_code == 200, r.text
    by_agent = {s["agent_id"]: s for s in r.json()["scores"]}
    assert by_agent["fast"]["dispatched"] == 3
    assert by_agent["fast"]["completed"] == 3
    assert by_agent["fast"]["success_rate"] == 1.0
    assert by_agent["fast"]["enough_sample"] is True
    assert by_agent["fast"]["score"] is not None
    # Sample of 1: shown, never hard-ranked.
    assert by_agent["slow"]["sample"] == 1
    assert by_agent["slow"]["score"] is None


def test_dispatch_quota_and_score_reads_require_tenant_auth(client):
    paths = (
        "/dispatch/quota",
        "/dispatch/quota/pick",
        "/dispatch/scores",
        "/dispatch/recommend",
    )
    for path in paths:
        denied = client.get(path, headers=AGENT)
        assert denied.status_code in (401, 403), (path, denied.status_code, denied.text)
        tenant = client.get(path, headers=ADMIN)
        assert tenant.status_code == 200, (path, tenant.status_code, tenant.text)

    # This is the separate, documented dispatch view in costs.py; M-3 must
    # not accidentally tighten it while protecting /dispatch/quota snapshots.
    assert client.get("/quota", headers=AGENT).status_code == 200


def test_recommend_only_no_auto_dispatch(client):
    for _ in range(3):
        _run_task(client, "fast", "completed")
    r = client.get("/dispatch/recommend?task_type=REQUIRED", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["auto_dispatch"] is False
    assert body["recommendations"][0]["agent_id"] == "fast"
    # Tenant isolation.
    r = client.get("/dispatch/scores", headers=ADMIN_B)
    assert r.json()["scores"] == []


def test_rework_recorded(client):
    tid = _run_task(client, "fast", "failed")
    r = client.post(f"/tasks/{tid}/status",
                    json={"status": "submitted"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    table = dispatch_score.scores("tenant-a", window_days=7)
    fast = [s for s in table["scores"] if s["agent_id"] == "fast"][0]
    assert fast["rework"] == 1
    assert fast["failed"] == 1


def test_import_history_dedup_source_and_unknown(client):
    rows = [
        {"source": "crosswalk", "external_id": "c1", "agent_id": "fast",
         "task_type": "unclassified", "event": "completed", "verified": True,
         "created_at": _recent(3), "duration_s": 600},
        {"source": "notion", "verified": True, "task_type": "unclassified", "external_id": "n1", "agent_id": "fast",
         "event": "completed", "created_at": _recent(2)},
        {"source": "feishu", "verified": True, "task_type": "unclassified", "external_id": "f1", "agent_id": "fast",
         "event": "completed", "created_at": _recent(1)},
        {"source": "google-drive", "verified": True, "task_type": "unclassified", "external_id": "g1", "agent_id": "fast",
         "event": "failed", "created_at": _recent(0)},
        {"source": "notion", "external_id": "n2", "agent_id": "fast",
         "event": "unknown", "created_at": _recent(0)},
        {"source": "telegram", "verified": True, "external_id": "tg848", "agent_id": "wuse",
         "task_type": "telegram-review", "event": "completed",
         "created_at": _recent(1)},
        {"source": "crosswalk", "external_id": "c3", "agent_id": "fast",
         "task_type": "unclassified", "event": "completed",
         "created_at": _recent(0)},
        {"source": "crosswalk", "external_id": "c2",
         "event": "completed", "created_at": _recent(0)},
    ]
    r = client.post("/dispatch/import-history", json={"rows": rows},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 5 and len(body["rejected"]) == 3
    assert any("unverified" in x["reason"] for x in body["rejected"])
    # Re-import same rows: all deduped, no double count.
    r = client.post("/dispatch/import-history", json={"rows": rows},
                    headers=ADMIN)
    assert r.json()["imported"] == 0 and r.json()["deduped"] == 5


def _good_row(**over):
    row = {"source": "crosswalk", "external_id": "x1",
           "agent_id": "fast", "task_type": "unclassified",
           "event": "completed", "verified": True,
           "created_at": _recent(0)}
    row.update(over)
    return row


def test_import_shape_matrix_never_500(client):
    bad = ["x", 42, ["a"], None,
           _good_row(external_id="b1", rework_count="abc"),
           _good_row(external_id="b2", rework_count=float("nan")),
           _good_row(external_id="b3", rework_count=10 ** 30),
           _good_row(external_id="b4", rework_count={"n": 1}),
           _good_row(external_id="b5", rework_count=-1),
           _good_row(external_id="b6", duration_s={"s": 1}),
           _good_row(external_id="b7", duration_s="abc"),
           _good_row(external_id="b8", duration_s=float("inf")),
           _good_row(external_id="b9", duration_s=-50),
           _good_row(external_id="b10", agent_id={"id": "fast"}),
           _good_row(external_id={"id": 1}),
           _good_row(external_id="b12", task_type={"t": 1}),
           _good_row(external_id="b13", source="evil-board"),
           _good_row(external_id="b14", source="hub"),
           _good_row(external_id="b15", source={"s": "hub"}),
           _good_row(external_id="b16", duration_s=10 ** 400)]
    body = dispatch_score.import_history("tenant-a", bad)
    assert body["imported"] == 0
    assert len(body["rejected"]) == len(bad)
    for rows in ({"a": 1}, "rows", 42):
        body = dispatch_score.import_history("tenant-a", rows)
        assert body["imported"] == 0 and body["rejected"]
    # Good row still imports after the bad batch; scores read back.
    body = dispatch_score.import_history(
        "tenant-a", [_good_row(duration_s=60)])
    assert body["imported"] == 1
    # Fixed created_at (2026-12-13) ages out of the default 7d window;
    # read back over 365d like the sibling tests.
    assert dispatch_score.scores("tenant-a", window_days=365)["scores"]


def test_poisoned_duration_readback(client):
    with storage.connect() as conn:
        dispatch_score.ensure_table(conn)
        conn.execute(
            "INSERT INTO dispatch_ledger (tenant_id, task_id,"
            " agent_id, task_type, event, duration_s, rework_count,"
            " source, external_id, verified, created_at) VALUES"
            " ('tenant-a','p1','fast','unclassified','completed',"
            " 'abc',0,'crosswalk','p1',1,"
            " '2026-12-13T00:00:00+00:00')")
        conn.commit()
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["median_duration_s"] is None


def test_record_task_event_fail_safe(client):
    dispatch_score.record_task_event(None, "completed")
    dispatch_score.record_task_event({}, "completed")
    dispatch_score.record_task_event(
        {"tenant_id": "tenant-a"}, "completed")
    dispatch_score.record_task_event("x", "completed")


def test_weights_reject_non_finite(client, monkeypatch):
    monkeypatch.setenv("OCTOPUS_DISPATCH_W_SUCCESS", "nan")
    monkeypatch.setenv("OCTOPUS_DISPATCH_W_SPEED", "inf")
    w_ok, w_speed, _ = dispatch_score._weights()
    assert w_ok == 0.7 and w_speed == 0.3


def test_verified_column_migration(client):
    # Simulate a DB from this PR's earlier heads: no verified column.
    with storage.connect() as conn:
        conn.execute("DROP TABLE IF EXISTS dispatch_ledger")
        conn.execute(
            "CREATE TABLE dispatch_ledger ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tenant_id TEXT NOT NULL, task_id TEXT NOT NULL,"
            " agent_id TEXT NOT NULL,"
            " task_type TEXT NOT NULL DEFAULT 'REQUIRED',"
            " event TEXT NOT NULL, duration_s REAL,"
            " rework_count INTEGER NOT NULL DEFAULT 0,"
            " source TEXT NOT NULL DEFAULT 'hub',"
            " external_id TEXT NOT NULL DEFAULT '',"
            " created_at TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO dispatch_ledger (tenant_id, task_id,"
            " agent_id, task_type, event, created_at) VALUES"
            " ('tenant-a','old1','fast','unclassified','completed',"
            " '2026-12-13T00:00:00+00:00')")
        conn.commit()
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["completed"] == 1
    body = dispatch_score.import_history("tenant-a", [_good_row()])
    assert body["imported"] == 1


def test_huge_int_duration_rejected_not_500(client):
    # B1: math.isfinite(10**400) raises OverflowError; magnitude must
    # be bounded first, on import and on stored readback.
    assert dispatch_score._duration_ok(10 ** 400) is False
    assert dispatch_score._duration_ok(float("nan")) is False
    assert dispatch_score._duration_ok(60) is True
    r = client.post(
        "/dispatch/import-history",
        json={"rows": [_good_row(duration_s=10 ** 400)]},
        headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 0 and len(r.json()["rejected"]) == 1
    with storage.connect() as conn:
        dispatch_score.ensure_table(conn)
        conn.execute(
            "INSERT INTO dispatch_ledger (tenant_id, task_id,"
            " agent_id, task_type, event, duration_s, rework_count,"
            " source, external_id, verified, created_at) VALUES"
            " ('tenant-a','p2','fast','unclassified','completed',"
            " 1e308,0,'crosswalk','p2',1,"
            " '2026-12-13T00:00:00+00:00')")
        conn.commit()
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["median_duration_s"] is None


def test_agent_key_cannot_import_history(client):
    # B2: imported rows are verified and rank; agent keys get 403
    # and forged rows never reach recommend. Tenant admin still can.
    rows = [_good_row(external_id=f"forge{i}", agent_id="fast")
            for i in range(3)]
    r = client.post("/dispatch/import-history", json={"rows": rows},
                    headers=AGENT)
    assert r.status_code == 403, r.text
    r = client.get("/dispatch/recommend?task_type=unclassified",
                   headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["recommendations"] == []
    r = client.post("/dispatch/import-history", json={"rows": rows},
                    headers=ADMIN)
    assert r.status_code == 200 and r.json()["imported"] == 3


def test_weights_huge_finite_clamped(client, monkeypatch):
    # M1: 1e308 weights must not sum to inf / 500 the scores route.
    for name in ("OCTOPUS_DISPATCH_W_SUCCESS",
                 "OCTOPUS_DISPATCH_W_SPEED",
                 "OCTOPUS_DISPATCH_W_REWORK"):
        monkeypatch.setenv(name, "1e308")
    assert all(abs(w) <= 10 for w in dispatch_score._weights())
    rows = [_good_row(external_id=f"w{i}") for i in range(3)]
    assert dispatch_score.import_history(
        "tenant-a", rows)["imported"] == 3
    r = client.get("/dispatch/scores?window_days=365", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["scores"][0]["score"] is not None


def test_migration_missing_columns_and_duplicates(client):
    # M2: schema missing task_type/duration_s/rework_count/... .
    with storage.connect() as conn:
        conn.execute("DROP TABLE IF EXISTS dispatch_ledger")
        conn.execute(
            "CREATE TABLE dispatch_ledger ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tenant_id TEXT, agent_id TEXT, event TEXT,"
            " created_at TEXT)")
        conn.execute(
            "INSERT INTO dispatch_ledger (tenant_id, agent_id,"
            " event, created_at) VALUES ('tenant-a','fast',"
            " 'completed','2026-12-13T00:00:00+00:00')")
        conn.commit()
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["completed"] == 1
    # M3: duplicate dedup keys, no unique index yet.
    with storage.connect() as conn:
        conn.execute("DROP TABLE IF EXISTS dispatch_ledger")
        conn.execute(
            "CREATE TABLE dispatch_ledger ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tenant_id TEXT, task_id TEXT, agent_id TEXT,"
            " task_type TEXT, event TEXT, duration_s REAL,"
            " rework_count INTEGER, source TEXT, external_id TEXT,"
            " verified INTEGER, created_at TEXT)")
        for _ in range(2):
            conn.execute(
                "INSERT INTO dispatch_ledger (tenant_id, task_id,"
                " agent_id, task_type, event, source, external_id,"
                " verified, created_at) VALUES ('tenant-a','d1',"
                " 'fast','unclassified','completed','crosswalk',"
                " 'd1',1,'2026-12-13T00:00:00+00:00')")
        conn.commit()
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["completed"] == 1
    # Idempotent: second ensure/scores does not crash or recount.
    table = dispatch_score.scores("tenant-a", window_days=365)
    assert table["scores"][0]["completed"] == 1
