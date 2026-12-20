"""T11 A2A push notification (POST /a2a/push/{task_id}).

Covers the 7 fixture cases of t11_a2a_push.json (2 positive + 5 negative)
plus a scheme-mismatch case. Negative cases verify no side effects: the
task is unchanged and no a2a.push.accepted audit event exists. All tokens
are test tokens ("bearer-token-1", "user:pass"), never the fixture
placeholder strings.

Push auth is the per-task config's Authorization scheme (Bearer/Basic),
NOT X-API-Key, and no JWS is required. The push config is seeded directly
through storage (there is no public register endpoint in the frozen spec);
credentials are stored only as keyhash hashes.

Run:  python -m pytest tests/test_t11_a2a_push.py -q
"""
import base64
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key, hash_key_map

OPERATOR_KEY = "op-key-t11-0123456789abcdef"
TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "key-a"}

BEARER_TOKEN = "bearer-token-1"
BASIC_CREDENTIAL = "user:pass"
BASIC_TOKEN = base64.b64encode(BASIC_CREDENTIAL.encode()).decode()
PUSH_URL = "https://push.example.test/a2a/callback"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t11.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield db_path


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    r = c.post("/agents", json={"agent_id": "worker-a", "name": "w", "endpoint": "http://w"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admit_agent(c, "key-a", "worker-a")
    return c


def _make_task(c):
    r = c.post("/tasks", json={"agent_id": "worker-a", "title": "t"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _register_push_config(task_id, tenant_id="tenant-a", scheme="Bearer",
                          credential=BEARER_TOKEN, url=PUSH_URL):
    return storage.insert_push_config(
        task_id, tenant_id, url, scheme, hash_key(credential)
    )


def _accepted_events(task_id, tenant_id="tenant-a"):
    return [e for e in storage.list_audit_for_target(tenant_id, task_id)
            if e["action"] == "a2a.push.accepted"]


def _rejected_events(task_id, tenant_id="tenant-a"):
    return [e for e in storage.list_audit_for_target(tenant_id, task_id)
            if e["action"] == "a2a.push.rejected"]


def test_p1_bearer_valid_token_accepted(client):
    task_id = _make_task(client)
    _register_push_config(task_id)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"},
                    headers={"Authorization": f"Bearer {BEARER_TOKEN}"})
    assert r.status_code == 202, r.text
    assert r.json() == {"accepted": True}
    events = _accepted_events(task_id)
    assert len(events) == 1
    assert events[0]["detail"]["push_config_url"] == PUSH_URL


def test_p2_basic_valid_credentials_accepted(client):
    task_id = _make_task(client)
    _register_push_config(task_id, scheme="Basic", credential=BASIC_CREDENTIAL)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"},
                    headers={"Authorization": f"Basic {BASIC_TOKEN}"})
    assert r.status_code == 202, r.text
    assert r.json() == {"accepted": True}
    assert len(_accepted_events(task_id)) == 1


def test_n1_no_authorization_header_unauthorized(client):
    task_id = _make_task(client)
    before = storage.get_task(task_id)
    _register_push_config(task_id)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"})
    assert r.status_code == 401, r.text
    assert storage.get_task(task_id) == before
    assert _accepted_events(task_id) == []


def test_n2_bearer_wrong_token_unauthorized(client):
    task_id = _make_task(client)
    before = storage.get_task(task_id)
    _register_push_config(task_id)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"},
                    headers={"Authorization": "Bearer wrong-token"})
    assert r.status_code == 401, r.text
    assert storage.get_task(task_id) == before
    assert _accepted_events(task_id) == []


def test_n3_unknown_task_not_found(client):
    r = client.post("/a2a/push/task-does-not-exist",
                    json={"task_id": "task-does-not-exist", "status": "completed"},
                    headers={"Authorization": f"Bearer {BEARER_TOKEN}"})
    assert r.status_code == 404, r.text
    assert storage.get_task("task-does-not-exist") is None
    assert _accepted_events("task-does-not-exist") == []


def test_n4_tenant_mismatch_not_found(client):
    task_id = _make_task(client)
    before = storage.get_task(task_id)
    # Task lives in tenant-a; the config is registered under tenant-b.
    _register_push_config(task_id, tenant_id="tenant-b")
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"},
                    headers={"Authorization": f"Bearer {BEARER_TOKEN}"})
    assert r.status_code == 404, r.text
    assert storage.get_task(task_id) == before
    assert _accepted_events(task_id) == []


def test_n5_unregistered_push_config_bad_request(client):
    task_id = _make_task(client)
    before = storage.get_task(task_id)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed",
                          "push_config_url": "https://push.example.test/a2a/unregistered"},
                    headers={"Authorization": f"Bearer {BEARER_TOKEN}"})
    assert r.status_code == 400, r.text
    assert storage.get_task(task_id) == before
    assert _accepted_events(task_id) == []
    events = _rejected_events(task_id)
    assert len(events) == 1
    assert events[0]["detail"]["reason"] == "unregistered_push_config"


def test_scheme_mismatch_unauthorized(client):
    # Config is Basic; presenting Bearer -> 401.
    task_id = _make_task(client)
    _register_push_config(task_id, scheme="Basic", credential=BASIC_CREDENTIAL)
    r = client.post(f"/a2a/push/{task_id}",
                    json={"task_id": task_id, "status": "completed"},
                    headers={"Authorization": f"Bearer {BEARER_TOKEN}"})
    assert r.status_code == 401, r.text
    assert _accepted_events(task_id) == []
