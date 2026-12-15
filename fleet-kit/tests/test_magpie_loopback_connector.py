"""Magpie connector endpoint must stay on loopback (Hub-side check).

The desktop client already rejects non-loopback Magpie addresses; these
tests pin the same rule on the Hub create path so a direct API caller
cannot register a Magpie connector pointing at an arbitrary host.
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


def _headers():
    return {"X-API-Key": "key-a"}


def _magpie_payload(connector_id="magpie", **overrides):
    payload = {
        "connector_id": connector_id,
        "vendor": "magpie",
        "api_type": "magpie",
        "protocol_version": "v1",
        "sdk_version": "1.2.3",
        "connector_version": "0.1.0",
        "auth_method": "api_key",
        "endpoint": "http://127.0.0.1:8321/mcp",
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://192.168.1.50:8321/mcp",
        "http://10.0.0.5:8321/mcp",
        "https://magpie.example.com/mcp",
        "http://localhost.evil.example/mcp",
        "http://user:pass@127.0.0.1:8321/mcp",
        "ftp://127.0.0.1:8321/mcp",
        "127.0.0.1:8321/mcp",
    ],
)
def test_magpie_non_loopback_endpoint_rejected(client, endpoint):
    resp = client.post(
        "/connectors",
        json=_magpie_payload(endpoint=endpoint),
        headers=_headers(),
    )
    assert resp.status_code == 422, resp.text
    assert "loopback" in resp.json()["detail"]
    # Nothing was persisted.
    resp = client.get("/connectors/magpie", headers=_headers())
    assert resp.status_code == 404, resp.text


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:8321/mcp",
        "http://localhost:8321/mcp",
        "http://[::1]:8321/mcp",
        "https://127.0.0.1:8321/mcp",
    ],
)
def test_magpie_loopback_endpoint_allowed(client, endpoint):
    resp = client.post(
        "/connectors",
        json=_magpie_payload(endpoint=endpoint),
        headers=_headers(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["endpoint"] == endpoint
    assert resp.json()["status"] == "Pending"


def test_magpie_detected_by_vendor_or_api_type(client):
    # A renamed connector_id must not dodge the check.
    resp = client.post(
        "/connectors",
        json=_magpie_payload(
            connector_id="local-gateway",
            endpoint="http://192.168.1.50:8321/mcp",
        ),
        headers=_headers(),
    )
    assert resp.status_code == 422, resp.text

    resp = client.post(
        "/connectors",
        json=_magpie_payload(
            connector_id="gateway-2",
            vendor="acme",
            endpoint="http://192.168.1.50:8321/mcp",
        ),
        headers=_headers(),
    )
    assert resp.status_code == 422, resp.text


def test_non_magpie_remote_endpoint_unaffected(client):
    resp = client.post(
        "/connectors",
        json=_magpie_payload(
            connector_id="conn-remote",
            vendor="acme",
            api_type="REST",
            endpoint="https://api.acme.example/v1",
        ),
        headers=_headers(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["endpoint"] == "https://api.acme.example/v1"
