"""Dispatch score ledger: auto-record, score, recommend (no auto-dispatch)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, dispatch_score, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "dispatch_score.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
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
         "created_at": "2026-12-10T00:00:00+00:00", "duration_s": 600},
        {"source": "notion", "verified": True, "task_type": "unclassified", "external_id": "n1", "agent_id": "fast",
         "event": "completed", "created_at": "2026-12-11T00:00:00+00:00"},
        {"source": "feishu", "verified": True, "task_type": "unclassified", "external_id": "f1", "agent_id": "fast",
         "event": "completed", "created_at": "2026-12-12T00:00:00+00:00"},
        {"source": "google-drive", "verified": True, "task_type": "unclassified", "external_id": "g1", "agent_id": "fast",
         "event": "failed", "created_at": "2026-12-13T00:00:00+00:00"},
        {"source": "notion", "external_id": "n2", "agent_id": "fast",
         "event": "unknown", "created_at": "2026-12-13T00:00:00+00:00"},
        {"source": "telegram", "verified": True, "external_id": "tg848", "agent_id": "wuse",
         "task_type": "telegram-review", "event": "completed",
         "created_at": "2026-12-12T23:39:44+00:00"},
        {"source": "crosswalk", "external_id": "c3", "agent_id": "fast",
         "task_type": "unclassified", "event": "completed",
         "created_at": "2026-12-13T00:00:00+00:00"},
        {"source": "crosswalk", "external_id": "c2",
         "event": "completed", "created_at": "2026-12-13T00:00:00+00:00"},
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
