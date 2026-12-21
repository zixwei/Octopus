"""#jwwcpv (parent #wihmoi): disconnect a connected agent.

Owner disconnects from the Agents page (double-confirm in the app):
immediately offline, agent_key/session invalid, audited who/when/whom.
Reactivation requires the normal owner approval path and then a fresh
connect code; a code alone cannot reactivate a suspended agent.

Run: python -m pytest tests/test_jwwcpv_agent_disconnect.py -q
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from conftest import admit_agent
from app.main import app

TENANT = {"X-API-Key": "key-a"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "jwwcpv.db"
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


def _connect(client, agent_id="xuse"):
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": agent_id, "name": agent_id, "vendor": "Muse",
    }).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_disconnect_offline_key_rejected_audited(client):
    data = _connect(client)
    headers = {"X-API-Key": data["agent_key"]}
    assert client.post("/agents/xuse/heartbeat",
                       headers=headers, json={}).status_code == 200

    r = client.post("/agents/xuse/disconnect", headers=TENANT, json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["disconnected"] is True
    assert body["revoked_keys"] == 1
    assert body["status"] == "Suspended"
    assert body["presence"] == "offline"
    assert body["disconnected_at"]

    # Old key is dead everywhere, not just heartbeat.
    assert client.post("/agents/xuse/heartbeat",
                       headers=headers, json={}).status_code == 401
    assert client.get("/agents", headers=headers).status_code == 401
    assert client.get("/deliveries/mine",
                      headers=headers).status_code == 401

    # Audit: who / when / whom.
    audit = client.get("/audit", headers=TENANT).json()
    entries = [e for e in audit if e["action"] == "agent.disconnect"]
    assert entries, audit
    detail = entries[0]["detail"]
    assert detail["agent_id"] == "xuse"
    assert detail["disconnected_at"]
    assert detail["principal"]["kind"] == "tenant"


def test_disconnect_revokes_preissued_code_even_after_reapproval(client):
    _connect(client)  # member is Active when the unused code is issued
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "xuse", "name": "xuse", "vendor": "Muse",
    }).json()["code"]
    code_hash = hash_key(code)

    from app import storage

    with storage.connect() as conn:
        before = conn.execute(
            "SELECT used_at, revoked_at FROM connect_codes WHERE code_hash=?",
            (code_hash,),
        ).fetchone()
    assert before is not None and before["used_at"] is None
    assert before["revoked_at"] is None

    disconnected = client.post("/agents/xuse/disconnect", headers=TENANT,
                               json={})
    assert disconnected.status_code == 200, disconnected.text

    # Restore Active using the owner subscription-verification and approval
    # flow; never bypass the admission endpoint by editing storage directly.
    admitted = admit_agent(client, "key-a", "xuse", vendor="Muse",
                           account_ref="xuse-preissued-code-reapproval")
    assert admitted["status"] == "Active"

    rejected = client.post("/connect/redeem", json={"code": code})
    assert rejected.status_code == 401, rejected.text
    with storage.connect() as conn:
        after = conn.execute(
            "SELECT used_at, revoked_at FROM connect_codes WHERE code_hash=?",
            (code_hash,),
        ).fetchone()
    assert after is not None
    assert after["used_at"] is None
    assert after["revoked_at"] is not None


def test_disconnect_requires_approval_then_new_code_reconnects(client):
    first = _connect(client)
    client.post("/agents/xuse/disconnect", headers=TENANT, json={})

    # A newly issued prefilled code is not an admission/approval token.
    code = client.post("/connect-codes", headers=TENANT, json={
        "agent_id": "xuse", "name": "xuse", "vendor": "Muse",
    }).json()["code"]
    rejected = client.post("/connect/redeem", json={"code": code})
    unknown = client.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert rejected.status_code == unknown.status_code == 401
    assert rejected.json()["detail"] == unknown.json()["detail"]
    agents = client.get("/agents", headers=TENANT).json()
    me = [a for a in agents if a["agent_id"] == "xuse"][0]
    assert me["status"] == "Suspended"

    # Owner re-admits through subscription verification + explicit approval,
    # then issues a fresh code for an already Active member.
    admit_agent(client, "key-a", "xuse", vendor="Muse",
                account_ref="xuse-reconnect-subscription")
    second = _connect(client)
    assert second["agent_id"] == "xuse"
    assert second["agent_key"] != first["agent_key"]
    headers = {"X-API-Key": second["agent_key"]}
    assert client.post("/agents/xuse/heartbeat",
                       headers=headers, json={}).status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    me = [a for a in agents if a["agent_id"] == "xuse"][0]
    assert me["status"] == "Active"
    assert me["disconnected_at"] is None


def test_disconnect_requires_tenant_key_and_known_agent(client):
    data = _connect(client)
    headers = {"X-API-Key": data["agent_key"]}
    # An agent cannot disconnect itself or anyone else.
    assert client.post("/agents/xuse/disconnect",
                       headers=headers, json={}).status_code == 403
    assert client.post("/agents/nope/disconnect",
                       headers=TENANT, json={}).status_code == 404
    # Idempotent second disconnect still succeeds, revokes nothing new.
    assert client.post("/agents/xuse/disconnect",
                       headers=TENANT, json={}).status_code == 200
    again = client.post("/agents/xuse/disconnect", headers=TENANT, json={})
    assert again.status_code == 200, again.text
    assert again.json()["revoked_keys"] == 0
