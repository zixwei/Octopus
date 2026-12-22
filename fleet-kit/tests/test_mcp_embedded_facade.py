"""Embedded MCP facade: payload wiring + the three read-only tools.

The Windows installer payload ships fleet-kit/mcp_server.py on the embedded
interpreter (hub\\python\\python.exe) so an external MCP host needs no repo
checkout and no system Python. The payload build and the Windows smoke
handshake run in CI (flutter-app.yml); here we pin the wiring in source and
exercise the new tools against a real Hub with an agent key.
"""
import json
import os
import pathlib
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map
import mcp_server

ROOT = pathlib.Path(__file__).resolve().parents[2]
TENANT_KEYS = {"tkey-a": "tenant-a"}
AGENT_KEYS = {"muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"}}
ADMIN = {"X-API-Key": "tkey-a"}


def _unwrap(tool):
    return getattr(tool, "fn", tool)


def test_payload_ships_mcp_facade():
    ps1 = (ROOT / "flutter-app/windows/build_hub_payload.ps1").read_text()
    # mcp is no longer excluded; only pytest stays out.
    assert "$Excluded = @('pytest')" in ps1
    # The facade itself is copied into the payload.
    assert "'mcp_server.py'" in ps1
    # pywin32 (mcp's Windows dep) wires DLLs via a site .pth hook, so the
    # isolated runtime must process site-packages .pth files.
    assert "'import site'" in ps1
    # Build-time import check covers the facade, not just the Hub.
    assert "octopus.fleet, mcp_server" in ps1


def test_smoke_handshakes_embedded_facade():
    smoke = (ROOT / "flutter-app/windows/hub_smoke.ps1").read_text()
    assert "fleet-kit\\mcp_server.py" in smoke
    assert '"method":"tools/list"' in smoke
    assert '"name":"list_agents"' in smoke
    # Agent key only: the tenant key is explicitly removed from its env.
    assert "Environment.Remove('FLEET_API_KEY')" in smoke


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp_embedded.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app

    with TestClient(app) as client:
        r = client.post(
            "/agents", headers=ADMIN,
            json={"agent_id": "muse", "name": "Muse",
                  "endpoint": "http://muse"},
        )
        assert r.status_code == 200, r.text
        admit_agent(client, "tkey-a", "muse", account_ref="cw-muse")
        # Point the facade's HTTP client at the in-process Hub.
        monkeypatch.setattr(mcp_server, "AGENT_KEY", "muse-key")
        monkeypatch.setattr(mcp_server, "AGENT_ID", "muse")
        monkeypatch.setattr(
            mcp_server, "_client",
            lambda: _TestClientAdapter(client))
        yield client


class _TestClientAdapter:
    """Adapt TestClient to the httpx.Client surface mcp_server uses."""

    def __init__(self, client):
        self._client = client

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, path, headers=None, params=None):
        return self._client.get(path, headers=headers, params=params)

    def post(self, path, headers=None, json=None):
        return self._client.post(path, headers=headers, json=json)


def test_list_agents_tool(hub):
    out = json.loads(_unwrap(mcp_server.list_agents)())
    assert out["ok"] is True, out
    ids = [a["agent_id"] for a in out["data"]]
    assert "muse" in ids


def test_list_deliveries_and_approvals_tools(hub):
    out = json.loads(_unwrap(mcp_server.list_deliveries)(limit=5))
    assert out["ok"] is True, out
    assert isinstance(out["data"], list)

    out = json.loads(_unwrap(mcp_server.list_approvals)(limit=5))
    assert out["ok"] is True, out

    # limit is clamped, not passed through raw.
    out = json.loads(_unwrap(mcp_server.list_deliveries)(limit=99999))
    assert out["ok"] is True, out
