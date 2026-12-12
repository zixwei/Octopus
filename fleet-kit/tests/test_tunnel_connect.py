"""Tunnel connect codes: owner issues, agent redeems, agents converse.

Covers POST /connect-codes (tenant only), POST /connect/redeem (one-time,
short-lived, indistinguishable failures), issued-key auth, key rotation on
reconnect, revoke, and DM between two connect-code agents.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "tunnel.db"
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


TENANT = {"X-API-Key": "key-a"}


def _issue(client, agent_id="xuse", name="xuse", vendor="Muse", **kw):
    return client.post("/connect-codes", headers=TENANT, json={
        "agent_id": agent_id, "name": name, "vendor": vendor, **kw})


def _connect(client, agent_id, vendor="Muse"):
    code = _issue(client, agent_id, vendor=vendor).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_redeem_makes_active_agent_with_working_key(client):
    data = _connect(client, "xuse")
    assert data["status"] == "Active"
    headers = {"X-API-Key": data["agent_key"]}
    hb = client.post("/agents/xuse/heartbeat", headers=headers, json={})
    assert hb.status_code == 200, hb.text
    agents = client.get("/agents", headers=TENANT).json()
    me = [a for a in agents if a["agent_id"] == "xuse"][0]
    assert me["status"] == "Active"
    assert me["subscription_status"] == "valid"  # self-owned row


def test_code_is_one_time_and_failures_indistinguishable(client):
    code = _issue(client).json()["code"]
    assert client.post("/connect/redeem", json={"code": code}).status_code == 200
    again = client.post("/connect/redeem", json={"code": code})
    bogus = client.post("/connect/redeem", json={"code": "nope-nope-nope"})
    assert again.status_code == bogus.status_code == 401
    assert again.json()["detail"] == bogus.json()["detail"]


def test_expired_code_rejected(client):
    from app import storage as db
    from app.identity.keyhash import hash_key as hk

    db.create_connect_code(hk("old-code"), "tenant-a", "xuse", "xuse",
                           "Muse", [], "2020-01-01T00:00:00+00:00",
                           "2020-01-01T00:00:00+00:00")
    resp = client.post("/connect/redeem", json={"code": "old-code"})
    assert resp.status_code == 401


def test_issue_requires_tenant_key_and_rejects_reserved(client):
    assert client.post("/connect-codes", json={
        "agent_id": "xuse", "name": "xuse"}).status_code == 401
    assert _issue(client, "worker").status_code == 400
    assert _issue(client, "Bad Id!").status_code == 400


def test_two_connected_agents_dm_roundtrip(client):
    xuse = _connect(client, "xuse")
    muse = _connect(client, "muse")
    hx = {"X-API-Key": xuse["agent_key"]}
    hm = {"X-API-Key": muse["agent_key"]}
    task = client.post("/tasks", headers=hx, json={
        "agent_id": "muse", "title": "ping 12345", "body": "ping 12345",
        "client_idempotency_key": "dm-1"})
    assert task.status_code == 200, task.text
    tid = task.json()["task_id"]
    msg = client.post(f"/tasks/{tid}/messages", headers=hx, json={
        "sender_agent_id": "xuse", "recipient_agent_id": "muse",
        "event_type": "task.message", "payload": {"text": "ping 12345"},
        "idempotency_key": "m-1"})
    assert msg.status_code == 200, msg.text
    seen = client.get(f"/tasks/{tid}/messages", headers=hm).json()
    texts = [m["payload"]["text"] for m in seen
             if isinstance(m.get("payload"), dict) and "text" in m["payload"]]
    assert "ping 12345" in texts
    reply = client.post(f"/tasks/{tid}/messages", headers=hm, json={
        "sender_agent_id": "muse", "recipient_agent_id": "xuse",
        "event_type": "task.message",
        "payload": {"text": "pong 12345, received"},
        "idempotency_key": "m-2"})
    assert reply.status_code == 200, reply.text
    seen2 = client.get(f"/tasks/{tid}/messages", headers=hx).json()
    texts2 = [m["payload"]["text"] for m in seen2
              if isinstance(m.get("payload"), dict) and "text" in m["payload"]]
    assert "pong 12345, received" in texts2
    # Impersonation still blocked.
    bad = client.post("/agents/muse/heartbeat", headers=hx, json={})
    assert bad.status_code == 403


def test_reconnect_rotates_key_and_revoke_kills_it(client):
    first = _connect(client, "xuse")
    second = _connect(client, "xuse")
    old = {"X-API-Key": first["agent_key"]}
    new = {"X-API-Key": second["agent_key"]}
    assert client.post("/agents/xuse/heartbeat", headers=old,
                       json={}).status_code == 401
    assert client.post("/agents/xuse/heartbeat", headers=new,
                       json={}).status_code == 200
    resp = client.post("/agents/xuse/connect/revoke", headers=TENANT, json={})
    assert resp.json()["revoked"] == 1
    assert client.post("/agents/xuse/heartbeat", headers=new,
                       json={}).status_code == 401


def test_suspended_agent_key_dies(client):
    data = _connect(client, "xuse")
    headers = {"X-API-Key": data["agent_key"]}
    assert client.post("/agents/xuse/suspend", headers=TENANT,
                       json={}).status_code == 200
    assert client.post("/agents/xuse/heartbeat", headers=headers,
                       json={}).status_code == 401


def test_redeem_self_reported_name_and_product(client):
    # Owner leaves name blank; agent self-reports xuse / Muse.
    code = client.post("/connect-codes", headers=TENANT, json={}).json()["code"]
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Muse"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["agent_id"] == "xuse"
    assert data["name"] == "xuse" and data["product"] == "Muse"
    agents = client.get("/agents", headers=TENANT).json()
    me = [a for a in agents if a["agent_id"] == "xuse"][0]
    assert me["name"] == "xuse" and me["product"] == "Muse"
    assert me["status"] == "Active"


def test_owner_prefill_wins_over_self_report(client):
    code = _issue(client, "boss-name", name="老板起的名", vendor="").json()["code"]
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Muse"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["name"] == "老板起的名"
    assert data["product"] == "Muse"


def test_redeem_no_names_auto_label(client):
    code = client.post("/connect-codes", headers=TENANT, json={}).json()["code"]
    resp = client.post("/connect/redeem", json={"code": code})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["agent_id"].startswith("agent-")
    assert data["name"] == data["agent_id"]
    assert data["product"] == ""
