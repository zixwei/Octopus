"""P2 (#q4hrx1) session/CSRF pins, design v2-v2.5."""
import asyncio
import json
import pathlib
import re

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


def test_cookie_rejected_on_mcp_and_oauth_mint(client, monkeypatch):
    # Triple-complete (Origin/Host + session CSRF) so only the session
    # layer can refuse: clearing COOKIE_FORBIDDEN_PREFIXES turns the
    # /mcp and /oauth/token pins red (#381 B-TEST). The OAuth client is
    # real, so without the session-layer reject the token handler
    # would answer invalid_grant (400), not 401.
    monkeypatch.setenv("AI_FLEET_HUB_PUBLIC_URL", "https://hub.example")
    bare = TestClient(app, base_url="https://hub.example")
    reg = bare.post("/oauth/register", json={
        "client_name": "probe",
        "redirect_uris": ["https://hub.example/cb"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": "octopus:read"})
    assert reg.status_code == 201, reg.text
    r = login(client)
    hdr = {**ORIGIN, "X-Octopus-CSRF": r.json()["csrf_token"]}
    assert client.post("/mcp", json={}, headers=hdr).status_code == 401
    tok = client.post("/oauth/token", headers=hdr, data={
        "grant_type": "authorization_code",
        "client_id": reg.json()["client_id"], "code": "bogus"})
    assert tok.status_code == 401, tok.text
    assert "session cookie" in tok.text
    # agent endpoint: session is not an agent credential
    assert client.post("/deliveries/x/ack", json={},
                       headers=hdr).status_code == 401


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


def test_exchange_tenant_limit_http_30_ok_31_429(client):
    # Distinct IPs so the IP limit (10) never masks the tenant limit.
    for i in range(30):
        c = TestClient(app, base_url="https://hub.example",
                       client=(f"10.0.0.{i + 1}", 12345))
        r = c.post("/auth/session/exchange", headers={
            "X-API-Key": f"exchange-key-{i}", "X-Octopus-CSRF": "bootstrap",
            **ORIGIN})
        assert r.status_code == 200, (i, r.text)  # 30th succeeds
    c = TestClient(app, base_url="https://hub.example",
                   client=("10.0.1.1", 12345))
    r = c.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-30", "X-Octopus-CSRF": "bootstrap",
        **ORIGIN})
    assert r.status_code == 429
    # over-limit: key not revoked, no session created for it
    assert c.get("/agents", headers={
        "X-API-Key": "exchange-key-30"}).status_code == 200
    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM browser_sessions").fetchone()[0]
    assert n == 30


def test_exchange_tenant_limit_unit():
    lim = bs.ExchangeLimiter()
    for i in range(30):
        assert lim.allow("tenant:x", bs.EXCHANGE_TENANT_LIMIT, now=100.0 + i * 0.1)
    assert not lim.allow("tenant:x", bs.EXCHANGE_TENANT_LIMIT, now=104.0)


def test_sse_session_check_and_heartbeat(client, monkeypatch):
    from app import events
    assert events.HEARTBEAT_INTERVAL_SECONDS == 15
    monkeypatch.setattr(events, "HEARTBEAT_INTERVAL_SECONDS", 0.05)
    token = cookie_of(login(client))

    async def drive(check):
        gen = events.stream_response_body(TENANT, None, None,
                                          session_check=check)
        try:
            first = await asyncio.wait_for(gen.__anext__(), timeout=2)
            assert b"heartbeat" in first or first  # stream is live
            return gen
        except Exception:
            await gen.aclose()
            raise

    async def revoke_ends():
        gen = await drive(lambda: bs.session_alive(token))
        bs.revoke_session(token, reason="test")
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(gen.__anext__(), timeout=2)
        await gen.aclose()

    asyncio.run(revoke_ends())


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
    # Auto-enumerate the session-reachable write set from the route
    # table (recursive through lazy included routers) and assert the
    # registry equals it exactly, real paths only (#381 B-TEST).
    session_deps = {"require_api_key", "require_tenant_auth",
                    "require_task_auth", "require_budget_admin",
                    "require_api_or_bearer", "_require_api_or_bearer"}
    bootstrap = {("POST", "/auth/session"),
                 ("POST", "/auth/session/exchange")}

    def walk(routes):
        for r in routes:
            orig = getattr(r, "original_router", None)
            if orig is not None:
                yield from walk(orig.routes)
            else:
                yield r

    def dep_names(d):
        out = []
        for sub in getattr(d, "dependencies", []) or []:
            out.append(getattr(getattr(sub, "call", None), "__name__", ""))
            out += dep_names(sub)
        return out

    enumerated = set()
    for r in walk(app.routes):
        for m in getattr(r, "methods", None) or set():
            if m in ("GET", "HEAD", "OPTIONS"):
                continue
            ds = dep_names(r.dependant) if hasattr(r, "dependant") else []
            if session_deps & set(ds):
                enumerated.add((m, r.path))
    enumerated -= bootstrap
    enumerated |= {("DELETE", "/auth/session"),
                   ("POST", "/auth/session/rotate")}
    assert enumerated == set(bs.COOKIE_WRITE_MATRIX), (
        "unregistered", sorted(enumerated - set(bs.COOKIE_WRITE_MATRIX)),
        "stale", sorted(set(bs.COOKIE_WRITE_MATRIX) - enumerated))
    assert ("POST", "/secrets/rotate") in bs.COOKIE_WRITE_MATRIX
    assert ("POST", "/connect-codes") in bs.COOKIE_WRITE_MATRIX
    assert ("POST", "/fleet/sweep") in bs.COOKIE_WRITE_MATRIX
    # minting writes explicitly registered, subset of the matrix
    assert bs.CREDENTIAL_MINT_WRITES <= bs.COOKIE_WRITE_MATRIX
    assert ("POST", "/connect-codes") in bs.CREDENTIAL_MINT_WRITES


def _raw_client(cookie_header):
    c = TestClient(app, base_url="https://hub.example")
    c.headers["Cookie"] = cookie_header
    return c


def test_cookie_ambiguous_shapes_403(client):
    # Every non-canonical shape: rotate and /tasks both 403, never
    # reaching the handler (#381 B-CSRF-DESYNC). Restoring dual parse
    # or dropping the ambiguity reject turns these red.
    r = login(client)
    token = cookie_of(r)
    name = bs.COOKIE_NAME
    shapes = [
        f'{name}="{token}"',                       # quoted value
        f'"{name}"={token}',                       # quoted name
        f"{name} ={token}",                        # space before =
        f"{name}= {token}",                        # space before value
        f"{name}=\t{token}",                      # tab before value
        f"{name}={token} ",                        # trailing space
        f"{name}=invalid; {name}={token}",         # plain-invalid + valid
        f"{name}={token}; {name}=invalid",         # duplicate valid-first
        f"{name}={token}; {name}={token}",         # duplicate identical
        f"{name.lower()}={token}",                 # case-variant name
        f"a=1, {name}={token}",                    # comma-joined
        f'x="a; {name}={token}"',                  # quoted swallows ;
        f"a=1;\t{name}={token}",                  # tab separator
        f"a=1;  {name}={token}",                  # double-space separator
        f"{name}={token}=",                       # value with =
    ]
    for shape in shapes:
        c = _raw_client(shape)
        assert c.post("/auth/session/rotate",
                      headers=ORIGIN).status_code == 403, shape
        assert c.post("/tasks", json={"agent_id": "w", "title": "t"},
                      headers=ORIGIN).status_code == 403, shape
        assert c.get("/auth/session").status_code == 403, shape
    # mixed canonical cookie + key -> 403
    c = _raw_client(f"{name}={token}")
    assert c.post("/tasks", json={"agent_id": "w", "title": "t"},
                  headers={**ORIGIN, "X-API-Key": KEY,
                           "X-Octopus-CSRF": r.json()["csrf_token"]}
                  ).status_code == 403
    # positive baseline: canonical among other cookies, $Version and
    # empty segments do not implicate the session cookie
    for shape in (f"{name}={token}", f"$Version=1; {name}={token}",
                  f"; {name}={token};;", f"a=1; {name}={token}; b=2"):
        c = _raw_client(shape)
        assert c.get("/auth/session").status_code == 200, shape
    # token format pin: urlsafe, no padding, canonical regex holds
    assert re.fullmatch(r"[A-Za-z0-9_-]+", token) and "=" not in token


def test_tombstone_store_unavailable_fail_closed(client, monkeypatch):
    r = client.post("/auth/session/exchange", headers={
        "X-API-Key": "exchange-key-0", "X-Octopus-CSRF": "bootstrap",
        **ORIGIN})
    assert r.status_code == 200, r.text

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(bs, "_conn", boom)
    c2 = TestClient(app, base_url="https://hub.example")
    # exchanged key must not revive; plain tenant key also fail-closed
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-0"}).status_code == 401
    assert c2.get("/agents", headers={
        "X-API-Key": "exchange-key-1"}).status_code == 401


def test_emergency_stop_revokes_session_and_sse(client, monkeypatch):
    from app import events
    r = login(client)
    token = cookie_of(r)
    with db.connect() as conn:
        idle_before = conn.execute(
            "SELECT idle_deadline FROM browser_sessions").fetchone()[0]
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    # GET same layer: 401, revokes in DB, idle not extended
    assert client.get("/auth/session").status_code == 401
    with db.connect() as conn:
        row = conn.execute(
            "SELECT idle_deadline, revoked_at FROM browser_sessions"
        ).fetchone()
    assert row[0] == idle_before and row[1] is not None
    # SSE generator ends under stop even with no prior HTTP call
    r2 = None
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP")
    c2 = TestClient(app, base_url="https://hub.example")
    token2 = cookie_of(login(c2))
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    monkeypatch.setattr(events, "HEARTBEAT_INTERVAL_SECONDS", 0.05)

    async def stop_ends():
        gen = events.stream_response_body(
            TENANT, None, None,
            session_check=lambda: bs.session_alive(token2))
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(gen.__anext__(), timeout=2)
        await gen.aclose()

    asyncio.run(stop_ends())
    # lifting the stop never revives either session
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP")
    assert client.get("/auth/session").status_code == 401
    assert c2.get("/auth/session").status_code == 401
    assert bs.session_alive(token) is False


def test_revalidate_none_is_401_not_snapshot(client, monkeypatch):
    # B-SESSION-REVALIDATE: second (touching) validate returning None
    # must 401, never fall back to the first snapshot. Restoring
    # `or sess` turns this red.
    login(client)
    real = bs.validate_session
    calls = []

    def flaky(token, now=None, touch=True):
        calls.append(touch)
        if touch:
            return None
        return real(token, now=now, touch=False)

    monkeypatch.setattr(bs, "validate_session", flaky)
    assert client.get("/agents").status_code == 401
    assert calls == [False, True]
    assert client.get("/auth/session").status_code == 401


def test_touch_update_predicates_race(client, monkeypatch):
    # Revoke / epoch bump landing between SELECT and touch UPDATE:
    # rowcount 0 -> None, idle not extended. Dropping the UPDATE
    # predicates turns this red.
    r = login(client)
    token = cookie_of(r)
    real_epochs = bs._epochs

    def revoke_midway(conn, tenant_id):
        out = real_epochs(conn, tenant_id)
        conn.execute(
            "UPDATE browser_sessions SET revoked_at=1 WHERE tenant_id=?",
            (tenant_id,))
        return out

    monkeypatch.setattr(bs, "_epochs", revoke_midway)
    assert bs.validate_session(token) is None
    monkeypatch.setattr(bs, "_epochs", real_epochs)

    r2 = login(TestClient(app, base_url="https://hub.example"))
    token2 = cookie_of(r2)

    def bump_midway(conn, tenant_id):
        out = real_epochs(conn, tenant_id)
        conn.execute(
            "UPDATE tenant_session_epochs SET session_epoch=session_epoch+1 "
            "WHERE tenant_id=?", (tenant_id,))
        return out

    monkeypatch.setattr(bs, "_epochs", bump_midway)
    assert bs.validate_session(token2) is None


def test_isolation_middleware_order_session_surface(client, monkeypatch):
    # B-MERGE pins: isolation middleware outermost -- kill switch
    # closes a session write 503 with canonical cookie + full CSRF
    # triple; ?tenant_id= with session cookie 400; plain session
    # tenant-surface read not rejected.
    r = login(client)
    csrf = r.json()["csrf_token"]
    assert client.get("/agents").status_code == 200
    assert client.get("/agents?tenant_id=demo-tenant").status_code == 400
    assert client.get("/auth/session?tenant_id=x").status_code == 400
    monkeypatch.setenv("OCTOPUS_DISABLED_ROUTES",
                       "POST /auth/session/rotate")
    assert client.post("/auth/session/rotate", headers={
        **ORIGIN, "X-Octopus-CSRF": csrf}).status_code == 503
    monkeypatch.delenv("OCTOPUS_DISABLED_ROUTES")
    assert client.post("/auth/session/rotate", headers={
        **ORIGIN, "X-Octopus-CSRF": csrf}).status_code == 200
    # Order pin: isolation outermost, so tenant_id 400 wins over
    # ambiguous-cookie 403; swapping middleware order turns red.
    c = _raw_client(f'{bs.COOKIE_NAME}="x"')
    assert c.get("/agents?tenant_id=x").status_code == 400
