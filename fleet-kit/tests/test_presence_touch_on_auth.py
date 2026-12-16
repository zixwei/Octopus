"""Presence touch on agent auth (2026-12-15).

last_seen_at was only refreshed by heartbeat / fleet calls, so a member
actively using the API still showed offline after 60s (Cue never
heartbeats; xuse/muse went stale while working). Any successful
agent-key authentication now refreshes last_seen_at (throttled).

Run: python -m pytest tests/test_presence_touch_on_auth.py -q
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "presence.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a"})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    from app import identity

    identity._presence_touched_at.clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def test_agent_api_call_marks_online_without_heartbeat(client):
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "cue", "name": "Cue", "vendor": "Cue",
    }).json()["code"]
    data = client.post("/connect/redeem", json={"code": code}).json()
    headers = {"X-API-Key": data["agent_key"]}

    # Never heartbeated: offline before any authenticated call.
    agents = client.get("/agents", headers=TENANT).json()
    cue = [a for a in agents if a["agent_id"] == "cue"][0]
    assert cue["presence"] == "offline"
    assert not cue["last_seen_at"]

    # An ordinary authenticated API call is proof of life.
    assert client.get("/tasks", headers=headers).status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    cue = [a for a in agents if a["agent_id"] == "cue"][0]
    assert cue["presence"] == "online"
    assert cue["last_seen_at"]


def test_minutes_scale_loop_stays_online(client):
    """2026-12-16 muse/guse: minutes-scale patrol loops must not show
    offline between touches (guse measured 109s old -> offline at the
    old 60s threshold). Within 360s online; past it offline."""
    from datetime import datetime, timedelta, timezone

    from app import storage as db
    from app.registry import ONLINE_THRESHOLD_SECONDS

    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "guse", "name": "guse", "vendor": "Muse",
    }).json()["code"]
    client.post("/connect/redeem", json={"code": code})

    for age, expected in [(109, "online"), (300, "online"),
                          (ONLINE_THRESHOLD_SECONDS + 61, "offline")]:
        seen = (datetime.now(timezone.utc)
                - timedelta(seconds=age)).isoformat()
        db.set_agent_last_seen("guse", seen, tenant_id="tenant-a")
        agents = client.get("/agents", headers=TENANT).json()
        guse = [a for a in agents if a["agent_id"] == "guse"][0]
        assert guse["presence"] == expected, (age, guse)


def test_long_poll_watch_renews_presence(client):
    """A hanging /deliveries/watch connection renews last_seen, so its
    owner does not flicker offline while connected."""
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "muse", "name": "muse", "vendor": "Muse",
    }).json()["code"]
    data = client.post("/connect/redeem", json={"code": code}).json()
    headers = {"X-API-Key": data["agent_key"]}

    from app import identity

    identity._presence_touched_at.clear()
    resp = client.get("/deliveries/watch?wait=0", headers=headers)
    assert resp.status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    muse = [a for a in agents if a["agent_id"] == "muse"][0]
    assert muse["presence"] == "online"
    assert muse["last_seen_at"]
