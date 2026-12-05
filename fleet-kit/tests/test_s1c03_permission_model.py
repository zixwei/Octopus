# S1C03 permission model capability acceptance tests, Stage 1 item 3.
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from app.sandbox import decide


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "s1c03.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map({"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({"key-worker": {"agent_id": "worker", "tenant_id": "tenant-a"}})))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    from app import storage as db
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT_HEADERS = {"X-API-Key": "tenant-key-a"}
OTHER_TENANT_HEADERS = {"X-API-Key": "tenant-key-b"}
AGENT_HEADERS = {"X-API-Key": "key-worker"}
OPERATOR_HEADERS = {"X-API-Key": "operator-key"}
WRONG_KEY_HEADERS = {"X-API-Key": "no-such-key"}


def _register_and_approve(client):
    r = client.post("/agents", json={"agent_id": "worker", "name": "w", "endpoint": "http://w"}, headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    r = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text


def _agent_ids(resp):
    # GET /agents returns a list of agent dicts (registry.list_agents).
    return [a.get("agent_id") for a in resp.json()]


# --- Tenant key ---


def test_tenant_can_create_agent(client):
    r = client.post("/agents", json={"agent_id": "worker", "name": "w", "endpoint": "http://w"}, headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    assert "worker" in r.text


def test_tenant_can_approve_agent(client):
    r = client.post("/agents", json={"agent_id": "worker", "name": "w", "endpoint": "http://w"}, headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    r = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text


def test_tenant_can_list_agents(client):
    _register_and_approve(client)
    r = client.get("/agents", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    assert "worker" in _agent_ids(r)


def test_tenant_can_get_agent(client):
    _register_and_approve(client)
    r = client.get("/agents/worker", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    assert "worker" in r.text


def test_tenant_cannot_read_audit(client):
    r = client.get("/ops/audit", headers=TENANT_HEADERS)
    assert r.status_code == 401, r.text


# --- Agent key (worker, tenant-a, approved) ---


def test_agent_can_list_agents_only_own_tenant(client):
    r = client.post("/agents", json={"agent_id": "other", "name": "o", "endpoint": "http://o"}, headers=OTHER_TENANT_HEADERS)
    assert r.status_code == 200, r.text
    _register_and_approve(client)
    r = client.get("/agents", headers=AGENT_HEADERS)
    assert r.status_code == 200, r.text
    ids = _agent_ids(r)
    assert "worker" in ids
    assert "other" not in ids


def test_agent_can_get_own_record(client):
    _register_and_approve(client)
    r = client.get("/agents/worker", headers=AGENT_HEADERS)
    assert r.status_code == 200, r.text


def test_agent_cannot_create_agent(client):
    _register_and_approve(client)
    r = client.post("/agents", json={"agent_id": "another", "name": "a", "endpoint": "http://a"}, headers=AGENT_HEADERS)
    assert r.status_code == 403, r.text


def test_agent_cannot_approve_agent(client):
    _register_and_approve(client)
    r = client.post("/agents/worker/approve", headers=AGENT_HEADERS)
    assert r.status_code == 403, r.text


def test_agent_cannot_suspend_agent(client):
    _register_and_approve(client)
    r = client.post("/agents/worker/suspend", headers=AGENT_HEADERS)
    assert r.status_code == 403, r.text


def test_agent_cannot_read_audit(client):
    _register_and_approve(client)
    r = client.get("/ops/audit", headers=AGENT_HEADERS)
    assert r.status_code == 401, r.text


# --- Operator key ---


def test_operator_can_read_audit(client):
    r = client.get("/ops/audit", headers=OPERATOR_HEADERS)
    assert r.status_code == 200, r.text


def test_operator_can_verify_audit(client):
    r = client.get("/ops/audit/verify", headers=OPERATOR_HEADERS)
    assert r.status_code == 200, r.text


def test_operator_cannot_list_agents(client):
    r = client.get("/agents", headers=OPERATOR_HEADERS)
    assert r.status_code == 401, r.text


def test_operator_cannot_create_agent(client):
    r = client.post("/agents", json={"agent_id": "worker", "name": "w", "endpoint": "http://w"}, headers=OPERATOR_HEADERS)
    assert r.status_code == 401, r.text


def test_operator_can_create_task(client):
    _register_and_approve(client)
    r = client.post("/tasks", json={"agent_id": "worker", "title": "t"}, headers=OPERATOR_HEADERS)
    assert r.status_code == 200, r.text
    assert "task_id" in r.json()


# --- No key, wrong key, cross-tenant ---


def test_no_key_denied_on_agents_and_audit(client):
    r = client.get("/agents")
    assert r.status_code == 401, r.text
    r = client.post("/agents", json={"agent_id": "worker", "name": "w", "endpoint": "http://w"})
    assert r.status_code == 401, r.text
    r = client.get("/ops/audit")
    assert r.status_code == 401, r.text


def test_wrong_key_denied(client):
    r = client.get("/agents", headers=WRONG_KEY_HEADERS)
    assert r.status_code == 401, r.text


def test_cross_tenant_agent_read_is_404(client):
    _register_and_approve(client)
    r = client.get("/agents/worker", headers=OTHER_TENANT_HEADERS)
    assert r.status_code == 404, r.text


# --- Sandbox direct unit checks via app.sandbox.decide (no HTTP) ---


def test_sandbox_list_dir_inside_allowed():
    result = decide("t1", {"kind": "list_dir", "path": "/workspace/t1"})
    assert result["allowed"] is True


def test_sandbox_read_file_outside_denied():
    result = decide("t1", {"kind": "read_file", "path": "/etc/passwd"})
    assert result["allowed"] is False
    assert result["reason"] == "fs_outside_sandbox"


def test_sandbox_read_file_traversal_denied():
    result = decide("t1", {"kind": "read_file", "path": "/workspace/t1/../etc/passwd"})
    assert result["allowed"] is False
    assert result["reason"] == "fs_outside_sandbox"


def test_sandbox_network_fetch_not_allowlisted_denied():
    result = decide("t1", {"kind": "network_fetch", "host": "evil.example"}, network_allowlist=[])
    assert result["allowed"] is False
    assert result["reason"] == "network_not_allowlisted"


def test_sandbox_read_env_denied():
    result = decide("t1", {"kind": "read_env", "name": "API_KEY"})
    assert result["allowed"] is False
    assert result["reason"] == "env_not_visible"


def test_sandbox_subprocess_not_allowlisted_denied():
    result = decide("t1", {"kind": "subprocess", "command": "rm -rf /"}, tool_allowlist=[])
    assert result["allowed"] is False
    assert result["reason"] == "subprocess_not_allowlisted"


def test_sandbox_compute_loop_denied_and_terminated():
    result = decide("t1", {"kind": "compute_loop"})
    assert result["allowed"] is False
    assert result["reason"] == "cpu_limit_exceeded"
    assert result["terminated"] is True
