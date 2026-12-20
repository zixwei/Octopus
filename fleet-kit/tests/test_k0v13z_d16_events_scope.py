"""#k0v13z D16: GET /events scoped to an agent credential's own tasks.

- agent key + its own task in `tasks` -> 200, only that task's events
- agent key + someone else's task -> 400
- agent key without `tasks` -> 400
- agent key + a cross-tenant task -> 400
- agent key on GET /events/stream -> still 401 (#yrqyzz A3)
- tenant key without `tasks` -> still 200, whole tenant

Run:  python -m pytest tests/test_k0v13z_d16_events_scope.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-orch": {"agent_id": "orch", "tenant_id": "tenant-a"},
    "key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
    "key-other": {"agent_id": "other", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
ORCH = {"X-API-Key": "key-orch"}
WORKER = {"X-API-Key": "key-worker"}
OTHER = {"X-API-Key": "key-other"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "k0v13z_d16.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({"tenant-a": {"orch": ["worker-a", "other"]}}),
    )
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("orch", "worker-a", "other"):
        r = c.post(
            "/agents",
            json={"agent_id": agent_id, "name": agent_id, "endpoint": f"http://{agent_id}"},
            headers=ADMIN,
        )
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"d16-{agent_id}")
    r = c.post(
        "/agents",
        json={"agent_id": "worker-b", "name": "worker-b", "endpoint": "http://worker-b"},
        headers=ADMIN_B,
    )
    assert r.status_code == 200, r.text
    admit_agent(c, "key-b", "worker-b", account_ref="d16-worker-b")
    return c


def _dispatch(client, headers=ORCH, **extra):
    body = {"agent_id": "worker-a", "title": "d16"}
    body.update(extra)
    r = client.post("/tasks", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def test_agent_own_task_is_200_and_only_that_task(client):
    mine = _dispatch(client)                       # orch creates, worker assigned
    others = _dispatch(client, agent_id="other")   # orch creates, other assigned
    for headers in (ORCH, WORKER):                 # creator and assignee
        r = client.get("/events", params={"tasks": mine}, headers=headers)
        assert r.status_code == 200, r.text
        events = r.json()["events"]
        assert events
        assert {e["envelope"]["task_id"] for e in events} == {mine}
    assert others != mine


def test_agent_someone_elses_task_is_400(client):
    not_mine = _dispatch(client, agent_id="other")  # worker is neither side
    r = client.get("/events", params={"tasks": not_mine}, headers=WORKER)
    assert r.status_code == 400, r.text
    assert "unknown task" in r.json()["detail"]


def test_agent_without_tasks_is_400(client):
    _dispatch(client)
    assert client.get("/events", headers=WORKER).status_code == 400
    assert client.get("/events", params={"tasks": ""}, headers=WORKER).status_code == 400


def test_agent_cross_tenant_task_is_400(client):
    foreign = _dispatch(client, headers=ADMIN_B, agent_id="worker-b")
    r = client.get("/events", params={"tasks": foreign}, headers=ORCH)
    assert r.status_code == 400, r.text
    assert "unknown task" in r.json()["detail"]


def test_agent_stream_is_still_401(client):
    mine = _dispatch(client)
    r = client.get("/events/stream", params={"tasks": mine}, headers=WORKER)
    assert r.status_code == 401, r.text


def test_tenant_without_tasks_still_reads_whole_tenant(client):
    a = _dispatch(client)
    b = _dispatch(client, agent_id="other")
    r = client.get("/events", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    seen = {e["envelope"]["task_id"] for e in body["events"]}
    assert {a, b} <= seen
    assert body["resync"] is False
