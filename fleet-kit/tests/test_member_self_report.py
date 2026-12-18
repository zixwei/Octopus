"""Member self-report on heartbeat (2026-12-18 merged nav).

Octopus supports no model itself; runtime location and the member's
own model are display attributes the member reports on heartbeat.
Additive: heartbeats without the fields keep working and never clear
a prior report; invalid runtime values are ignored.
"""
import json

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "self-report.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tenant-key-a": "tenant-a"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(
            {"key-worker": {"agent_id": "worker-a",
                            "tenant_id": "tenant-a"}})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield


def _member(client):
    r = client.get("/agents", headers={"X-API-Key": "tenant-key-a"})
    assert r.status_code == 200
    rows = [a for a in r.json() if a["agent_id"] == "worker-a"]
    assert len(rows) == 1
    return rows[0]


def test_heartbeat_self_report_round_trip():
    client = TestClient(app)
    tenant = {"X-API-Key": "tenant-key-a"}
    worker = {"X-API-Key": "key-worker"}
    assert client.post("/agents", json={
        "agent_id": "worker-a", "name": "worker-a",
        "endpoint": "http://worker.local"}, headers=tenant).status_code == 200
    admit_agent(client, "tenant-key-a", "worker-a",
                account_ref="test-subscription-worker")

    # Not reported yet: empty, never guessed.
    row = _member(client)
    assert row["runtime_location"] == ""
    assert row["model_name"] == ""
    assert row["model_provider"] == ""

    r = client.post("/agents/worker-a/heartbeat", json={
        "runtime_location": "cloud",
        "model_name": "Muse Spark",
        "model_provider": "Meta",
    }, headers=worker)
    assert r.status_code == 200
    row = _member(client)
    assert row["runtime_location"] == "cloud"
    assert row["model_name"] == "Muse Spark"
    assert row["model_provider"] == "Meta"

    # Plain heartbeat (old client) does not clear the report.
    assert client.post("/agents/worker-a/heartbeat", json={},
                       headers=worker).status_code == 200
    row = _member(client)
    assert row["runtime_location"] == "cloud"
    assert row["model_name"] == "Muse Spark"

    # Invalid runtime is ignored; a real local report lands.
    assert client.post("/agents/worker-a/heartbeat", json={
        "runtime_location": "moon"}, headers=worker).status_code == 200
    assert _member(client)["runtime_location"] == "cloud"
    assert client.post("/agents/worker-a/heartbeat", json={
        "runtime_location": "local"}, headers=worker).status_code == 200
    assert _member(client)["runtime_location"] == "local"
