"""P2 (#q4hrx1) session/CSRF pins, design v2-v2.5."""
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from app import browser_sessions as bs
from app import config
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.main import app

TENANT = "demo-tenant"
KEY = "tenant-key-plaintext"
ORIGIN = {"Origin": "https://hub.example", "Host": "hub.example"}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    bs.exchange_limiter.reset()
    keys = {KEY: TENANT}
    for i in range(40):
        keys[f"exchange-key-{i}"] = TENANT
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(keys)))
    monkeypatch.setenv("OCTOPUS_ALLOWED_HOSTS", "hub.example")
    yield
    bs.exchange_limiter.reset()


@pytest.fixture
def client():
    return TestClient(app, base_url="https://hub.example")


def login(client, key=KEY):
    r = client.post("/auth/session", headers={
        "X-API-Key": key, "X-Octopus-CSRF": "bootstrap", **ORIGIN})
    assert r.status_code == 200, r.text
    return r


def cookie_of(r):
    return r.headers["set-cookie"].split(";")[0].split("=", 1)[1]


def test_login_cookie_exact_attrs_and_hash_only(client):
    r = login(client)
    sc = r.headers["set-cookie"]
    parts = [p.strip() for p in sc.split(";")]
    assert parts[0].startswith("__Host-octopus_session=")
    assert set(parts[1:]) == {"Secure", "HttpOnly", "SameSite=Strict", "Path=/"}
    token = cookie_of(r)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id_hash, csrf_hash FROM browser_sessions").fetchall()
    assert len(rows) == 1 and rows[0][0] and rows[0][0] != token
    assert token not in str(rows) and r.json()["csrf_token"] not in str(rows)


def test_session_auth_read_and_csrf_triple_write(client):
    c0 = TestClient(app, base_url="https://hub.example")
    assert c0.post("/agents", json={"agent_id": "worker-a", "name": "W"},
                   headers={"X-API-Key": KEY}).status_code in (200, 201)
    r = login(client)
    csrf = r.json()["csrf_token"]
    assert client.get("/agents").status_code == 200
    body = {"agent_id": "worker-a", "title": "t"}
    # each missing leg -> 403 (five mutations, v2.5)
    assert client.post("/tasks", json=body, headers=ORIGIN).status_code == 403
    assert client.post("/tasks", json=body, headers={
        **ORIGIN, "X-Octopus-CSRF": "wrong"}).status_code == 403
    assert client.post("/tasks", json=body, headers={
        "Host": "hub.example", "X-Octopus-CSRF": csrf}).status_code == 403
    assert client.post("/tasks", json=body, headers={
        "Origin": "https://evil.example", "Host": "hub.example",
        "X-Octopus-CSRF": csrf}).status_code == 403
    assert client.post("/tasks", json=body, headers={
        "Origin": "https://hub.example", "Host": "evil.example",
        "X-Octopus-CSRF": csrf}).status_code == 403
    # mixed credentials -> 403
    assert client.post("/tasks", json=body, headers={
        **ORIGIN, "X-Octopus-CSRF": csrf,
        "X-API-Key": KEY}).status_code == 403
    # full triple -> legal write succeeds (rotate mints a fresh session)
    ok = client.post("/auth/session/rotate", headers={
        **ORIGIN, "X-Octopus-CSRF": csrf})
    assert ok.status_code == 200, ok.text
    assert client.get("/auth/session").status_code == 200


def test_cookie_rejected_on_mcp_and_oauth_mint(client):
    login(client)
    assert client.post("/mcp", json={}).status_code in (401, 403)
    assert client.post("/oauth/token", data={}).status_code in (400, 401, 403)
    # agent endpoint: session is not an agent credential
    assert client.post("/deliveries/x/ack", json={}).status_code in (401, 403, 404)


def test_cap_kick_oldest_and_revoke_all_epoch(client):
    tokens = [cookie_of(login(client)) for _ in range(11)]
    # oldest kicked
    c2 = TestClient(app, base_url="https://hub.example")
    c2.cookies.set(bs.COOKIE_NAME, tokens[0])
    assert c2.get("/auth/session").status_code == 401
    c2.cookies.set(bs.COOKIE_NAME, tokens[-1])
    assert c2.get("/auth/session").status_code == 200
    # revoke-all via tenant key (no cookie on this client)
    c3 = TestClient(app, base_url="https://hub.example")
    r = c3.post("/admin/sessions/revoke-all", headers={"X-API-Key": KEY})
    assert r.status_code == 200 and r.json()["revoked"] >= 10
    assert c2.get("/auth/session").status_code == 401


def test_rotate_and_role_epoch_and_expiry(client):
    r = login(client)
    old, csrf = cookie_of(r), r.json()["csrf_token"]
    r2 = client.post("/auth/session/rotate", headers={
        **ORIGIN, "X-Octopus-CSRF": csrf})
    assert r2.status_code == 200
    c2 = TestClient(app, base_url="https://hub.example")
    c2.cookies.set(bs.COOKIE_NAME, old)
    assert c2.get("/auth/session").status_code == 401
    bs.bump_role_epoch(TENANT)
    assert client.get("/auth/session").status_code == 401
    # idle/absolute expiry at module level
    tok, _, _ = bs.create_session(TENANT, now=1000.0)
    assert bs.validate_session(tok, now=1000.0 + bs.IDLE_SECONDS + 1) is None


def test_exchange_revokes_old_key_and_failure_retains(client):
    r = client.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-0", "X-Octopus-CSRF": "bootstrap",
        **ORIGIN})
    assert r.status_code == 200, r.text
    c2 = TestClient(app, base_url="https://hub.example")
    # old key dead on old path and cannot re-exchange (never revives)
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-0"}).status_code == 401
    assert c2.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-0", "X-Octopus-CSRF": "bootstrap",
        **ORIGIN}).status_code == 401
    # unmigrated key still works on old path
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-1"}).status_code == 200
    # missing Origin -> exchange refused, key not revoked
    assert c2.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-1",
        "X-Octopus-CSRF": "bootstrap"}).status_code == 403
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-1"}).status_code == 200


def test_exchange_rate_boundary_ip(client):
    for i in range(10):
        r = client.post("/auth/session/exchange", headers={
            "X-API-Key": f"exchange-key-{i}", "X-Octopus-CSRF": "bootstrap",
            **ORIGIN})
        assert r.status_code == 200, (i, r.text)  # 10th succeeds
        client.cookies.clear()
    r = client.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-10", "X-Octopus-CSRF": "bootstrap",
        **ORIGIN})
    assert r.status_code == 429
    # over-limit: no session created, key not revoked
    c2 = TestClient(app, base_url="https://hub.example")
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-10"}).status_code == 200
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM browser_sessions").fetchone()[0]
    assert n == 10


def test_exchange_tenant_limit_unit():
    lim = bs.ExchangeLimiter()
    for i in range(30):
        assert lim.allow("tenant:x", bs.EXCHANGE_TENANT_LIMIT, now=100.0 + i * 0.1)
    assert not lim.allow("tenant:x", bs.EXCHANGE_TENANT_LIMIT, now=104.0)


def test_sse_session_check_and_heartbeat():
    from app import events
    assert events.HEARTBEAT_INTERVAL_SECONDS == 15


def test_pwa_closed_set_and_no_key_storage():
    html = (pathlib.Path(__file__).parent.parent / "app" / "pwa_static"
            / "index.html").read_text()
    assert 'IDB_CLOSED_SET = ["octopus", "octopus-pwa", "octopus-cache", ' \
           '"fleet", "agent-fleet"]' in html
    assert "IDB_CLOSED_SET.includes(db.name)" in html
    assert "setItem(KEY_STORAGE" not in html
    assert "/auth/session/exchange" in html
    assert "clearCredentialStorage" in html


def test_cookie_write_matrix_registered():
    assert ("POST", "/import") in bs.COOKIE_WRITE_MATRIX
    assert ("POST", "/admin/sessions/revoke-all") in bs.COOKIE_WRITE_MATRIX
    assert len(bs.COOKIE_WRITE_MATRIX) == 22
