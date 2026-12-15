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
