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
    # F1: principal tokens are reserved agent ids too.
    for token in ("user", "owner", "lead", "sweeper"):
        assert _issue(client, token).status_code == 400, token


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


def _blank_code(client, headers=TENANT):
    return client.post("/connect-codes", headers=headers, json={}).json()["code"]


def test_blank_code_cannot_impersonate_existing_agent(client):
    # P1 regression: a blank code whose holder self-reports an existing
    # same-tenant name must not take over that agent or rotate its key.
    real = _connect(client, "xuse")
    real_headers = {"X-API-Key": real["agent_key"]}
    code = _blank_code(client)
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Cue"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == "agent_id_taken"
    assert "agent_key" not in resp.json()
    # Existing agent untouched: old key still works, name/product kept,
    # and no second member was minted.
    assert client.post("/agents/xuse/heartbeat", headers=real_headers,
                       json={}).status_code == 200
    agents = client.get("/agents", headers=TENANT).json()
    assert [a["agent_id"] for a in agents] == ["xuse"]
    assert agents[0]["name"] == "xuse" and agents[0]["product"] == "Muse"
    assert agents[0]["status"] == "Active"
    # Code was not spent: retrying with a different name succeeds.
    retry = client.post("/connect/redeem", json={
        "code": code, "display_name": "wuse", "product": "Muse"})
    assert retry.status_code == 200, retry.text
    assert retry.json()["agent_id"] == "wuse"
    assert client.post("/agents/xuse/heartbeat", headers=real_headers,
                       json={}).status_code == 200


def test_blank_code_cannot_revive_suspended_agent(client):
    real = _connect(client, "xuse")
    assert client.post("/agents/xuse/suspend", headers=TENANT,
                       json={}).status_code == 200
    code = _blank_code(client)
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Cue"})
    assert resp.status_code == 409, resp.text
    agents = client.get("/agents", headers=TENANT).json()
    me = [a for a in agents if a["agent_id"] == "xuse"][0]
    assert me["status"] == "Suspended" and me["product"] == "Muse"
    assert client.post("/agents/xuse/heartbeat",
                       headers={"X-API-Key": real["agent_key"]},
                       json={}).status_code == 401
    # Even an owner-prefilled fresh code cannot bypass the normal approval
    # path for a non-Active agent; it fails indistinguishably from a bogus code.
    prefixed = _issue(client, "xuse").json()["code"]
    rejected = client.post("/connect/redeem", json={"code": prefixed})
    unknown = client.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert rejected.status_code == unknown.status_code == 401
    assert rejected.json()["detail"] == unknown.json()["detail"]
    final = next(a for a in client.get("/agents", headers=TENANT).json()
                 if a["agent_id"] == "xuse")
    assert final["status"] == "Suspended" and final["product"] == "Muse"


def test_blank_code_collision_cross_tenant_and_long_slug(client):
    _connect(client, "xuse")
    tenant_b = {"X-API-Key": "key-b"}
    code = _blank_code(client, headers=tenant_b)
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Muse"})
    assert resp.status_code == 409, resp.text
    # 64-char slug collision must reject promptly, not loop suffixing.
    long_id = "a" * 64
    _connect(client, long_id)
    code = _blank_code(client)
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "a" * 70, "product": "Muse"})
    assert resp.status_code == 409, resp.text


def test_blank_code_cannot_claim_existing_display_name(client):
    # Slug differs (non-ASCII name -> auto id) but the displayed name
    # would duplicate an existing member's: still a conflict.
    code = _issue(client, "boss-1", name="老板", vendor="").json()["code"]
    assert client.post("/connect/redeem",
                       json={"code": code}).status_code == 200
    resp = client.post("/connect/redeem", json={
        "code": _blank_code(client), "display_name": "老板",
        "product": "Muse"})
    assert resp.status_code == 409, resp.text
    agents = client.get("/agents", headers=TENANT).json()
    assert [a["agent_id"] for a in agents] == ["boss-1"]


def test_self_report_rejects_control_bidi_and_reserved(client):
    code = _blank_code(client)
    for body in (
        {"display_name": "evil\nFAKE-LOG\x00\x1b[31mRED\u202e",
         "product": "Muse"},
        {"display_name": "fine-name", "product": "Mu\tse"},
        {"display_name": "orchestrator", "product": "Muse"},
        # F1: self-derived principal-token ids are refused, code unspent.
        {"display_name": "user", "product": "Muse"},
        {"display_name": "owner", "product": "Muse"},
        {"display_name": "lead", "product": "Muse"},
    ):
        resp = client.post("/connect/redeem", json={"code": code, **body})
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"] == "invalid_display_name_or_product"
    # None of the rejections spent the code.
    ok = client.post("/connect/redeem", json={
        "code": code, "display_name": "fine-name", "product": "Muse"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["agent_id"] == "fine-name"


def test_prefilled_id_self_report_reserved_and_dupe_name_rejected(client):
    # Owner prefills agent_id but leaves name blank: the holder's
    # self-reported display_name still faces the reserved-name and
    # same-tenant duplicate-name guards (wuse review, PR #97).
    _connect(client, "xuse")
    code = _issue(client, "newguy", name="", vendor="").json()["code"]
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "orchestrator", "product": "Muse"})
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "invalid_display_name_or_product"
    resp = client.post("/connect/redeem", json={
        "code": code, "display_name": "xuse", "product": "Muse"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == "agent_id_taken"
    agents = client.get("/agents", headers=TENANT).json()
    assert [a["agent_id"] for a in agents] == ["xuse"]
    # Neither rejection spent the code; a clean self-report succeeds.
    ok = client.post("/connect/redeem", json={
        "code": code, "display_name": "newguy", "product": "Muse"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["agent_id"] == "newguy" and ok.json()["name"] == "newguy"


def test_suspend_invalidates_pending_reconnect_code_and_keeps_status(client):
    original = _connect(client, "xuse")
    code = _issue(client, "xuse").json()["code"]
    code_hash = hash_key(code)
    suspended = client.post("/agents/xuse/suspend", headers=TENANT, json={})
    assert suspended.status_code == 200, suspended.text

    # Pin the suspension revocation itself before redemption can mask a
    # missing hook by rejecting solely because the member is non-Active.
    from app import storage

    with storage.connect() as conn:
        code_row = conn.execute(
            "SELECT used_at, revoked_at FROM connect_codes WHERE code_hash=?",
            (code_hash,),
        ).fetchone()
    assert code_row is not None and code_row["used_at"] is None
    assert code_row["revoked_at"] is not None

    rejected = client.post("/connect/redeem", json={"code": code})
    unknown = client.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert rejected.status_code == unknown.status_code == 401
    assert rejected.json()["detail"] == unknown.json()["detail"]
    agents = client.get("/agents", headers=TENANT).json()
    assert next(a for a in agents if a["agent_id"] == "xuse")["status"] == "Suspended"
    assert client.post("/agents/xuse/heartbeat",
                       headers={"X-API-Key": original["agent_key"]},
                       json={}).status_code == 401


def test_disconnect_invalidates_pending_reconnect_code(client):
    _connect(client, "disconnect-me")
    code = _issue(client, "disconnect-me").json()["code"]
    disconnected = client.post("/agents/disconnect-me/disconnect",
                               headers=TENANT, json={})
    assert disconnected.status_code == 200, disconnected.text

    rejected = client.post("/connect/redeem", json={"code": code})
    unknown = client.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert rejected.status_code == unknown.status_code == 401
    assert rejected.json()["detail"] == unknown.json()["detail"]
    agents = client.get("/agents", headers=TENANT).json()
    assert next(a for a in agents if a["agent_id"] == "disconnect-me")["status"] == "Suspended"


def test_connect_key_revoke_also_invalidates_pending_reconnect_code(client):
    _connect(client, "revoke-me")
    code = _issue(client, "revoke-me").json()["code"]
    revoked = client.post("/agents/revoke-me/connect/revoke",
                          headers=TENANT, json={})
    assert revoked.status_code == 200, revoked.text

    rejected = client.post("/connect/redeem", json={"code": code})
    unknown = client.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert rejected.status_code == unknown.status_code == 401
    assert rejected.json()["detail"] == unknown.json()["detail"]
    agents = client.get("/agents", headers=TENANT).json()
    assert next(a for a in agents if a["agent_id"] == "revoke-me")["status"] == "Active"


def test_init_db_adds_connect_code_revoked_at_to_old_schema(
        tmp_path, monkeypatch):
    import sqlite3

    from app import config, storage as db

    old_path = tmp_path / "old-connect-codes.db"
    with sqlite3.connect(old_path) as conn:
        conn.execute("""
            CREATE TABLE connect_codes (
                code_hash TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
                agent_id TEXT NOT NULL, name TEXT NOT NULL,
                vendor TEXT NOT NULL DEFAULT '',
                capabilities TEXT NOT NULL DEFAULT '[]',
                expires_at TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL
            )
        """)
        conn.execute(
            "INSERT INTO connect_codes (code_hash, tenant_id, agent_id, name,"
            " expires_at, created_at) VALUES ('old-hash', 'tenant-a',"
            " 'xuse', 'xuse', '2030-01-01T00:00:00+00:00',"
            " '2026-01-01T00:00:00+00:00')")
    monkeypatch.setattr(config, "DATABASE_PATH", str(old_path))
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{old_path}")
    db.init_db()
    with db.connect() as conn:
        columns = {r[1] for r in conn.execute(
            "PRAGMA table_info(connect_codes)").fetchall()}
        row = conn.execute(
            "SELECT code_hash, revoked_at FROM connect_codes"
            " WHERE code_hash='old-hash'").fetchone()
    assert "revoked_at" in columns
    assert row["code_hash"] == "old-hash" and row["revoked_at"] is None
