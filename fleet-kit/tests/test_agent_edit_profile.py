"""Owner edits a member's display name / duty (PATCH /agents/{id}).

agent_id and product never change, so the agent's key/connection stay
valid. Empty name rejected, Chinese name allowed, role may be cleared,
other tenants cannot edit.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "edit-profile.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


HEADERS_A = {"X-API-Key": "key-a"}
HEADERS_B = {"X-API-Key": "key-b"}


def _register(client):
    r = client.post(
        "/agents",
        json={"agent_id": "muse", "name": "muse", "capabilities": ["execute"]},
        headers=HEADERS_A,
    )
    assert r.status_code == 200, r.text


def test_edit_name_and_role_chinese(client):
    _register(client)
    r = client.patch(
        "/agents/muse",
        json={"name": "总协调小慕", "role": "总协调 · 主脑"},
        headers=HEADERS_A,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agent_id"] == "muse"
    assert body["name"] == "总协调小慕"
    assert body["role"] == "总协调 · 主脑"
    listed = client.get("/agents", headers=HEADERS_A).json()
    row = [a for a in listed if a["agent_id"] == "muse"][0]
    assert row["name"] == "总协调小慕"
    assert row["role"] == "总协调 · 主脑"


def test_partial_edit_and_clear_role(client):
    _register(client)
    client.patch("/agents/muse", json={"role": "执行"}, headers=HEADERS_A)
    r = client.patch("/agents/muse", json={"name": "muse2"}, headers=HEADERS_A)
    assert r.json()["role"] == "执行"
    r = client.patch("/agents/muse", json={"role": ""}, headers=HEADERS_A)
    assert r.status_code == 200
    assert r.json()["role"] == ""
    assert r.json()["name"] == "muse2"


def test_empty_name_rejected(client):
    _register(client)
    for bad in ("", "   "):
        r = client.patch("/agents/muse", json={"name": bad}, headers=HEADERS_A)
        assert r.status_code == 400, r.text
    row = [a for a in client.get("/agents", headers=HEADERS_A).json()
           if a["agent_id"] == "muse"][0]
    assert row["name"] == "muse"


def test_other_tenant_cannot_edit(client):
    _register(client)
    r = client.patch(
        "/agents/muse", json={"name": "hacked"}, headers=HEADERS_B
    )
    assert r.status_code == 404, r.text


def test_missing_agent_404(client):
    r = client.patch("/agents/nope", json={"name": "x"}, headers=HEADERS_A)
    assert r.status_code == 404, r.text
