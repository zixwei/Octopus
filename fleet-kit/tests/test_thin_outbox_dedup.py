"""#3 thin-client B1: desktop offline-outbox replay dedup (design v3 A6)."""
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
REPLAY = {"X-Octopus-Offline-Replay": "1"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "thin_outbox.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


@pytest.fixture()
def client():
    from app.main import app
    with TestClient(app) as c:
        for headers, key, agent in ((ADMIN, "key-a", "worker-a"),
                                    (ADMIN_B, "key-b", "worker-b")):
            r = c.post("/agents", headers=headers, json={
                "agent_id": agent, "name": agent.upper(),
                "endpoint": f"http://{agent}"})
            assert r.status_code == 200, r.text
            admit_agent(c, key, agent, account_ref=f"thin3-{key}")
        yield c


def _post(c, key, title="hello", headers=ADMIN, extra=None):
    agent = "worker-b" if headers is ADMIN_B else "worker-a"
    body = {"agent_id": agent, "title": title,
            "client_idempotency_key": key}
    if extra:
        body.update(extra)
    return c.post("/tasks", json=body, headers={**headers, **REPLAY})


def test_same_key_replay_returns_original_task(client):
    key = str(uuid.uuid4())
    r1 = _post(client, key)
    assert r1.status_code == 200, r1.text
    r2 = _post(client, key)
    assert r2.status_code == 200, r2.text
    assert r2.json()["task_id"] == r1.json()["task_id"]
    assert r2.json()["stored"] is False


def test_same_key_different_tenant_is_new(client):
    key = str(uuid.uuid4())
    r1 = _post(client, key)
    r2 = _post(client, key, headers=ADMIN_B)
    assert r2.status_code == 200, r2.text
    assert r2.json()["task_id"] != r1.json()["task_id"]


def test_non_uuid_key_rejected_400(client):
    r = _post(client, "adapter-reply:not-a-uuid")
    assert r.status_code == 400
    # Internal (non-replay) derived keys are unaffected.
    r2 = client.post("/tasks", headers=ADMIN, json={
        "agent_id": "worker-a", "title": "internal",
        "client_idempotency_key": "adapter-reply:abc"})
    assert r2.status_code == 200, r2.text


def test_client_reported_tenant_ignored(client):
    key = str(uuid.uuid4())
    r = _post(client, key, extra={"tenant_id": "tenant-b"})
    assert r.status_code == 200, r.text
    assert r.json()["tenant_id"] == "tenant-a"


def test_same_key_different_body_goes_to_failure_zone(client):
    key = str(uuid.uuid4())
    assert _post(client, key, title="one").status_code == 200
    r = _post(client, key, title="two")
    assert r.status_code == 409
    assert "outbox_key_content_conflict" in r.text
