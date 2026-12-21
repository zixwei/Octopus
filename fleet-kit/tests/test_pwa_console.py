"""Tests for Phase 1 Mobile & Desktop PWA console routes."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map


@pytest.fixture()
def pwa_client(tmp_path, monkeypatch):
    db_path = tmp_path / "pwa.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tkey-a": "tenant-a"})),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    from app.main import app

    with TestClient(app) as client:
        yield client


def test_pwa_shell_manifest_sw_and_icon(pwa_client):
    r_app = pwa_client.get("/app")
    assert r_app.status_code == 200
    assert "text/html" in r_app.headers["content-type"]
    assert "/manifest.json" in r_app.text
    assert "/events/stream?since=" in r_app.text
    assert "serviceWorker" in r_app.text

    r_slash = pwa_client.get("/app/")
    assert r_slash.status_code == 200

    r_manifest = pwa_client.get("/manifest.json")
    assert r_manifest.status_code == 200
    manifest = r_manifest.json()
    assert manifest["start_url"] == "/app"
    assert manifest["display"] == "standalone"
    assert manifest["icons"][0]["src"] == "/app/icon.svg"

    r_sw = pwa_client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "javascript" in r_sw.headers["content-type"]
    assert r_sw.headers.get("service-worker-allowed") == "/"
    assert "SHELL_ASSETS" in r_sw.text

    r_icon = pwa_client.get("/app/icon.svg")
    assert r_icon.status_code == 200
    assert "image/svg+xml" in r_icon.headers["content-type"]
    assert "<svg" in r_icon.text


def test_agent_status_dot_colors(pwa_client):
    # 状态灯两端一致 (2026-12-21): 空闲绿, 运行中黄, 离线红。
    text = pwa_client.get("/app").text
    assert ".agent-dot.idle { background: #22c55e; }" in text
    assert ".agent-dot.running { background: #facc15; }" in text
    assert ".agent-dot.offline { background: #ef4444; }" in text
    assert "function agentDotState(a)" in text
    assert 'dot.className = "agent-dot " + dotState;' in text
