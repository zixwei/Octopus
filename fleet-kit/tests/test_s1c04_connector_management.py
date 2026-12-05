"""Stage 1 item 4 - Connector management.

Hub-side connector registry, mirroring the Agent registry.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import config
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    tmp = tmp_path / "fleet.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp}")
    config.DATABASE_PATH = str(tmp)
    db.init_db()
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({"agent-key-a": {"agent_id": "agent-a", "tenant_id": "tenant-a"}})),
    )
    monkeypatch.setenv(
        "AI_FLEET_OPERATOR_API_KEY",
        hash_key("operator-key"),
    )
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _tenant_headers(key="key-a"):
    return {"X-API-Key": key}


def _agent_headers(key="agent-key-a"):
    return {"X-API-Key": key}


def _connector_payload(connector_id="conn-1", **overrides):
    payload = {
        "connector_id": connector_id,
        "vendor": "acme",
        "api_type": "REST",
        "protocol_version": "v1",
        "sdk_version": "1.2.3",
        "connector_version": "0.1.0",
        "auth_method": "api_key",
        "endpoint": "https://api.acme.example/v1",
        "test_evidence": "smoke test passed",
        "known_limits": "rate limit 100/min",
    }
    payload.update(overrides)
    return payload


def _register(client, connector_id="conn-1", headers=None, **overrides):
    resp = client.post(
        "/connectors",
        json=_connector_payload(connector_id, **overrides),
        headers=headers or _tenant_headers(),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _register_and_approve_agent(client):
    resp = client.post(
        "/agents",
        json={"agent_id": "agent-a", "name": "Agent A", "endpoint": "https://agent-a.example"},
        headers=_tenant_headers(),
    )
    assert resp.status_code == 200, resp.text
    resp = client.post("/agents/agent-a/approve", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text


def test_register_and_get(client):
    body = _connector_payload()
    resp = client.post("/connectors", json=body, headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["connector_id"] == "conn-1"
    assert data["tenant_id"] == "tenant-a"
    assert data["vendor"] == "acme"
    assert data["api_type"] == "REST"
    assert data["protocol_version"] == "v1"
    assert data["sdk_version"] == "1.2.3"
    assert data["connector_version"] == "0.1.0"
    assert data["auth_method"] == "api_key"
    assert data["endpoint"] == "https://api.acme.example/v1"
    assert data["test_evidence"] == "smoke test passed"
    assert data["known_limits"] == "rate limit 100/min"
    assert data["status"] == "registered"
    assert data["created_at"]

    resp = client.get("/connectors/conn-1", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json() == data


def test_register_defaults(client):
    payload = _connector_payload()
    del payload["test_evidence"]
    del payload["known_limits"]
    resp = client.post("/connectors", json=payload, headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["test_evidence"] == ""
    assert resp.json()["known_limits"] == ""


def test_duplicate_register_is_409(client):
    _register(client)
    resp = client.post("/connectors", json=_connector_payload(), headers=_tenant_headers())
    assert resp.status_code == 409, resp.text


def test_enable_disable_cycle(client):
    _register(client)

    resp = client.post("/connectors/conn-1/enable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "enabled"

    resp = client.post("/connectors/conn-1/disable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "disabled"

    resp = client.post("/connectors/conn-1/enable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "enabled"

    resp = client.get("/connectors/conn-1", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "enabled"


def test_disable_from_registered(client):
    _register(client)
    resp = client.post("/connectors/conn-1/disable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "disabled"


def test_illegal_transition_is_400(client):
    _register(client)
    resp = client.post("/connectors/conn-1/enable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    resp = client.post("/connectors/conn-1/enable", headers=_tenant_headers())
    assert resp.status_code == 400, resp.text
    assert "cannot move connector conn-1 from enabled to enabled" in resp.json()["detail"]

    resp = client.post("/connectors/conn-1/disable", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    resp = client.post("/connectors/conn-1/disable", headers=_tenant_headers())
    assert resp.status_code == 400, resp.text
    assert "cannot move connector conn-1 from disabled to disabled" in resp.json()["detail"]


def test_unknown_connector_is_404(client):
    resp = client.get("/connectors/nope", headers=_tenant_headers())
    assert resp.status_code == 404, resp.text
    resp = client.post("/connectors/nope/enable", headers=_tenant_headers())
    assert resp.status_code == 404, resp.text
    resp = client.post("/connectors/nope/disable", headers=_tenant_headers())
    assert resp.status_code == 404, resp.text


def test_cross_tenant_isolation(client):
    _register(client)

    resp = client.get("/connectors/conn-1", headers=_tenant_headers("key-b"))
    assert resp.status_code == 404, resp.text

    resp = client.get("/connectors", headers=_tenant_headers("key-b"))
    assert resp.status_code == 200, resp.text
    assert [c["connector_id"] for c in resp.json()] == []

    resp = client.post("/connectors/conn-1/enable", headers=_tenant_headers("key-b"))
    assert resp.status_code == 404, resp.text


def test_agent_key_cannot_write(client):
    _register(client)
    _register_and_approve_agent(client)

    resp = client.post("/connectors", json=_connector_payload("conn-2"), headers=_agent_headers())
    assert resp.status_code == 403, resp.text

    resp = client.post("/connectors/conn-1/enable", headers=_agent_headers())
    assert resp.status_code == 403, resp.text

    resp = client.get("/connectors", headers=_agent_headers())
    assert resp.status_code == 200, resp.text
    assert [c["connector_id"] for c in resp.json()] == ["conn-1"]


def test_unauthenticated_rejected(client):
    resp = client.get("/connectors")
    assert resp.status_code == 401, resp.text
    resp = client.post("/connectors", json=_connector_payload())
    assert resp.status_code == 401, resp.text


def test_audit_entries(client):
    _register(client)
    client.post("/connectors/conn-1/enable", headers=_tenant_headers())
    client.post("/connectors/conn-1/disable", headers=_tenant_headers())

    resp = client.get("/audit", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    actions = [entry["action"] for entry in resp.json()]
    assert "connector.register" in actions
    assert "connector.enable" in actions
    assert "connector.disable" in actions


def test_list_order_and_shape(client):
    _register(client, "conn-1")
    _register(client, "conn-2")

    resp = client.get("/connectors", headers=_tenant_headers())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [c["connector_id"] for c in data] == ["conn-1", "conn-2"]
    expected_keys = {
        "connector_id",
        "tenant_id",
        "vendor",
        "api_type",
        "protocol_version",
        "sdk_version",
        "connector_version",
        "auth_method",
        "endpoint",
        "test_evidence",
        "known_limits",
        "status",
        "created_at",
    }
    for item in data:
        assert expected_keys.issubset(item.keys())
        assert item["tenant_id"] == "tenant-a"
        assert item["status"] == "registered"
