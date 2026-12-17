"""Quota sync + smart switch: fresh quota lifts recommendation,
exhausted blocks, stale/unknown stay neutral and labelled."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, dispatch_score, quota_sync, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-fast": {"agent_id": "fast", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
AGENT = {"X-API-Key": "key-fast"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "quota_sync.db"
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
        admit_agent(c, "key-a", agent_id, account_ref=f"qs-{agent_id}")
    return c


def _now():
    return datetime.now(timezone.utc)


def _row(agent_id, ratio, hours_ago=0, **kw):
    row = {"agent_id": agent_id, "account_ref": f"acc-{agent_id}",
           "provider": "example", "source": "official_api",
           "remaining_ratio": ratio,
           "observed_at": (_now() - timedelta(hours=hours_ago)).isoformat()}
    row.update(kw)
    return row


def _complete(client, agent_id, n=3):
    for _ in range(n):
        r = client.post("/tasks", json={"agent_id": agent_id,
                                        "title": "t"}, headers=ADMIN)
        tid = r.json()["task_id"]
        for status in ("working", "completed"):
            r = client.post(f"/tasks/{tid}/status",
                            json={"status": status}, headers=ADMIN)
            assert r.status_code == 200, r.text


def test_sync_pick_highest_remaining(client):
    r = client.post("/dispatch/quota-sync", headers=ADMIN, json={"rows": [
        _row("fast", 0.2),
        _row("slow", 0.9),
        _row("slow", 0.5, account_ref="acc-slow-2"),
    ]})
    assert r.status_code == 200, r.text
    assert r.json() == {"synced": 3, "stale_ignored": 0, "rejected": []}
    pick = client.get("/dispatch/quota/pick", headers=ADMIN).json()
    assert pick["auto_switch"] is False
    assert pick["pick"]["agent_id"] == "slow"
    assert pick["pick"]["remaining_ratio"] == 0.9
    # Within one agent: its fullest account wins.
    pick = client.get("/dispatch/quota/pick?agent_id=slow",
                      headers=ADMIN).json()
    assert pick["pick"]["account_ref"] == "acc-slow"


def test_quota_bonus_reorders_and_exhausted_blocks(client):
    _complete(client, "fast")
    _complete(client, "slow")
    base = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert {e["agent_id"] for e in base["recommendations"]} == {
        "fast", "slow"}
    assert all(e["quota"]["status"] == "unknown"
               for e in base["recommendations"])
    # slow has far more quota: bonus lifts it above fast.
    quota_sync.sync("tenant-a", [_row("fast", 0.1), _row("slow", 1.0)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert rec["recommendations"][0]["agent_id"] == "slow"
    top = rec["recommendations"][0]
    assert top["quota_bonus"] == 0.2
    assert top["combined_score"] == round(top["score"] + 0.2, 4)
    # fast runs dry: smart switch away, visible in blocked list.
    quota_sync.sync("tenant-a", [_row("fast", 0.0)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    assert [e["agent_id"] for e in rec["recommendations"]] == ["slow"]
    assert [e["agent_id"] for e in rec["blocked_by_quota"]] == ["fast"]


def test_stale_and_reset_passed_are_neutral(client):
    _complete(client, "fast")
    quota_sync.sync("tenant-a", [_row("fast", 0.0, hours_ago=48)])
    rec = dispatch_score.recommend("tenant-a", "REQUIRED")
    entry = rec["recommendations"][0]  # stale zero does not block
    assert entry["quota"]["status"] == "stale"
    assert entry["quota"]["remaining_ratio"] is None
    assert entry["quota"]["last_remaining_ratio"] == 0.0
    assert entry["quota_bonus"] == 0.0
    # Fresh reading whose reset has since passed: remainder unknown.
    quota_sync.sync("tenant-a", [_row(
        "fast", 0.0, hours_ago=2,
        reset_at=(_now() - timedelta(hours=1)).isoformat())])
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["status"] == "stale"
    assert quota_sync.pick_account("tenant-a")["pick"] is None


def test_sync_rejects_unofficial_secret_and_bad_rows(client):
    rows = [
        _row("fast", 0.5, source="reverse_engineered"),
        _row("fast", 0.5, api_key="should-not-be-here"),
        _row("ghost", 0.5),
        _row("fast", 1.5),
        _row("fast", None, remaining=10, limit=5, unit="points"),
        {"agent_id": "fast", "account_ref": "a",
         "source": "official_api",
         "observed_at": _now().isoformat()},  # no quota numbers
        _row("fast", 0.5, observed_at=(_now()
                                       + timedelta(hours=1)).isoformat()),
    ]
    out = quota_sync.sync("tenant-a", rows)
    assert out["synced"] == 0
    assert len(out["rejected"]) == len(rows)


def test_out_of_order_sync_does_not_rewind(client):
    quota_sync.sync("tenant-a", [_row("fast", 0.8, hours_ago=1)])
    out = quota_sync.sync("tenant-a", [_row("fast", 0.1, hours_ago=5)])
    assert out["stale_ignored"] == 1
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["remaining_ratio"] == 0.8


def test_amounts_derive_ratio_and_tenant_isolation(client):
    out = quota_sync.sync("tenant-a", [_row(
        "fast", None, remaining=30, limit=40, unit="points")])
    assert out["synced"] == 1
    snap = quota_sync.snapshots("tenant-a")["snapshots"][0]
    assert snap["remaining_ratio"] == 0.75
    assert quota_sync.snapshots("tenant-b")["snapshots"] == []
    r = client.get("/dispatch/quota", headers=ADMIN_B)
    assert r.json()["snapshots"] == []


def test_agent_key_cannot_sync_quota(client):
    r = client.post("/dispatch/quota-sync", headers=AGENT,
                    json={"rows": [_row("fast", 1.0)]})
    assert r.status_code == 403, r.text
