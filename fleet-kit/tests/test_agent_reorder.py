"""Owner drag-reorder of the member list (#yta086, parent #u5f24x).

PUT /agents/order persists sort_order on the Hub; GET /agents returns
that order (restart / other clients agree). Unordered agents keep
created_at order after ordered ones. Foreign/duplicate/empty lists are
rejected without writing; an agent key cannot reorder.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "reorder.db"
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


def _register(client, agent_id, headers=HEADERS_A):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": agent_id, "capabilities": []},
        headers=headers,
    )
    assert r.status_code == 200, r.text


def _ids(client, headers=HEADERS_A):
    r = client.get("/agents", headers=headers)
    assert r.status_code == 200, r.text
    return [a["agent_id"] for a in r.json()]


def test_reorder_persists_and_lists_in_new_order(client):
    for aid in ("alpha", "bravo", "charlie"):
        _register(client, aid)
    assert _ids(client) == ["alpha", "bravo", "charlie"]
    r = client.put(
        "/agents/order",
        json={"agent_ids": ["charlie", "alpha", "bravo"]},
        headers=HEADERS_A,
    )
    assert r.status_code == 200, r.text
    assert r.json()["agent_ids"] == ["charlie", "alpha", "bravo"]
    assert _ids(client) == ["charlie", "alpha", "bravo"]
    rows = client.get("/agents", headers=HEADERS_A).json()
    assert [a["sort_order"] for a in rows] == [0, 1, 2]


def test_unordered_new_agent_sorts_after_ordered(client):
    for aid in ("alpha", "bravo"):
        _register(client, aid)
    client.put("/agents/order", json={"agent_ids": ["bravo", "alpha"]},
               headers=HEADERS_A)
    _register(client, "delta")
    assert _ids(client) == ["bravo", "alpha", "delta"]


def test_foreign_duplicate_empty_rejected_without_write(client):
    for aid in ("alpha", "bravo"):
        _register(client, aid)
    _register(client, "other", headers=HEADERS_B)
    for bad in (["bravo", "other"], ["alpha", "alpha"], [], ["alpha", " "]):
        r = client.put("/agents/order", json={"agent_ids": bad},
                       headers=HEADERS_A)
        assert r.status_code in (400, 404), (bad, r.text)
    assert _ids(client) == ["alpha", "bravo"]


def test_other_tenant_cannot_reorder(client):
    for aid in ("alpha", "bravo"):
        _register(client, aid)
    r = client.put("/agents/order", json={"agent_ids": ["bravo", "alpha"]},
                   headers=HEADERS_B)
    assert r.status_code == 404, r.text
    assert _ids(client) == ["alpha", "bravo"]
