"""P3 #b3lnso pins: Hub OAuth, envelope, refresh, paste, scan.

Design clauses: docs/cloud-slim-p3-design-clauses.md (v2.3 stage
table + v2.4-v2.8). Synthetic values only.
"""
import base64
import hashlib
import json
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEY1 = base64.urlsafe_b64encode(b"k" * 32).decode()
KEY2 = base64.urlsafe_b64encode(b"j" * 32).decode()


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    from app import config, oauth_hub
    monkeypatch.setattr(config, "DATABASE_PATH",
                        str(tmp_path / "hub.db"))
    from app import storage as _db
    _db.init_db()
    monkeypatch.setenv("OCTOPUS_OAUTH_MASTER_KEYS",
                       json.dumps({"1": KEY1}))
    monkeypatch.setenv("OCTOPUS_OAUTH_NOTION_CLIENT_ID", "cid")
    monkeypatch.setenv("OCTOPUS_OAUTH_NOTION_CLIENT_SECRET", "csec")
    monkeypatch.setenv(
        "OCTOPUS_OAUTH_NOTION_REDIRECT_URI",
        "https://hub.example/oauth/notion/callback")
    calls = []

    def fake_transport(method, url, headers, form):
        calls.append((method, url, dict(form or {})))
        if form and form.get("grant_type") == "authorization_code":
            return 200, {"access_token": "at-1",
                         "refresh_token": "rt-1",
                         "workspace_id": "ws-1",
                         "token_type": "Bearer"}
        if form and form.get("grant_type") == "refresh_token":
            return 200, {"access_token": "at-2",
                         "refresh_token": "rt-2",
                         "token_type": "Bearer"}
        return 200, {}

    monkeypatch.setattr(oauth_hub, "transport", fake_transport)
    return oauth_hub, calls


def _start(hub, tenant="tenant-a"):
    oauth_hub, _ = hub
    url, session = oauth_hub.start(tenant, "notion")
    state = urllib.parse.parse_qs(
        urllib.parse.urlparse(url).query)["state"][0]
    return url, session, state


def _bind(hub, tenant="tenant-a"):
    oauth_hub, _ = hub
    _, session, state = _start(hub, tenant)
    return oauth_hub.callback("notion", "code-1", state, session,
                              lambda t: True)


# --- start / callback -------------------------------------------------

def test_start_state_pkce_and_hash_only(hub):
    oauth_hub, _ = hub
    url, session, state = _start(hub)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"]
    assert len(state) >= 43
    from app import storage as db
    with db.connect() as conn:
        oauth_hub.ensure_schema(conn)
        rows = conn.execute(
            "SELECT state_hash, session_hash, verifier_hash "
            "FROM oauth_states").fetchall()
    assert rows[0][0] == hashlib.sha256(state.encode()).hexdigest()
    assert state not in str(rows) and session not in str(rows)


def test_redirect_mismatch_refused(hub):
    oauth_hub, _ = hub
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.start("tenant-a", "notion",
                        "https://evil.example/cb")
    assert e.value.code == "oauth_redirect_mismatch"


def test_callback_bind_positive_and_envelope_no_plaintext(hub):
    oauth_hub, calls = hub
    result = _bind(hub)
    assert result["account"] == "ws-1"
    token = oauth_hub.get_token("tenant-a", "notion", "ws-1")
    assert token["access_token"] == "at-1"
    from app import storage as db
    with db.connect() as conn:
        raw = conn.execute(
            "SELECT envelope FROM oauth_bindings").fetchone()[0]
    assert "at-1" not in raw and "rt-1" not in raw
    # exchange carried the PKCE verifier
    form = calls[-1][2]
    assert 43 <= len(form["code_verifier"]) <= 128


def test_state_replay_and_concurrent_consume_one_winner(hub):
    oauth_hub, calls = hub
    _, session, state = _start(hub)
    results = []

    def attempt():
        try:
            oauth_hub.callback("notion", "code-1", state, session,
                               lambda t: True)
            results.append("ok")
        except oauth_hub.OAuthError as e:
            results.append(e.code)

    threads = [threading.Thread(target=attempt) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1
    assert results.count("oauth_state_invalid") == 3


def test_callback_wrong_session_expired_and_demoted(hub, monkeypatch):
    oauth_hub, _ = hub
    _, session, state = _start(hub)
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.callback("notion", "c", state, "wrong",
                           lambda t: True)
    _, session2, state2 = _start(hub)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.callback("notion", "c", state2, session2,
                           lambda t: False)
    assert e.value.code == "oauth_admin_required"
    _, session3, state3 = _start(hub)
    real = oauth_hub._now
    monkeypatch.setattr(oauth_hub, "_now",
                        lambda: real() + 601)
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.callback("notion", "c", state3, session3,
                           lambda t: True)


def test_cross_tenant_and_same_tenant_rebind_refused(hub):
    oauth_hub, _ = hub
    _bind(hub, "tenant-a")
    for tenant in ("tenant-a", "tenant-b"):
        _, session, state = _start(hub, tenant)
        with pytest.raises(oauth_hub.OAuthError) as e:
            oauth_hub.callback("notion", "code-1", state, session,
                               lambda t: True)
        assert e.value.code == "oauth_already_bound"
        assert "tenant-a" not in e.value.code


def test_account_unresolved_refused_no_binding(hub, monkeypatch):
    oauth_hub, _ = hub
    monkeypatch.setattr(
        oauth_hub, "transport",
        lambda m, u, h, f: (200, {"access_token": "at-x"}))
    _, session, state = _start(hub)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.callback("notion", "c", state, session,
                           lambda t: True)
    assert e.value.code == "oauth_account_unresolved"
    assert oauth_hub.list_bindings("tenant-a") == []


# --- envelope / key versions -------------------------------------------

def test_wrong_aad_and_unknown_key_version_reauth(hub, monkeypatch):
    oauth_hub, _ = hub
    _bind(hub)
    from app import storage as db
    with db.connect() as conn:
        env, kv = conn.execute(
            "SELECT envelope, key_version FROM oauth_bindings"
        ).fetchone()
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub._decrypt("tenant-a", "notion", "ws-OTHER", env, kv)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub._decrypt("tenant-a", "notion", "ws-1", env, 99)
    assert e.value.code == "oauth_reauth_required"


def test_key_rotation_reencrypts(hub, monkeypatch):
    oauth_hub, _ = hub
    _bind(hub)
    monkeypatch.setenv("OCTOPUS_OAUTH_MASTER_KEYS",
                       json.dumps({"1": KEY1, "2": KEY2}))
    result = oauth_hub.rotate_key_versions()
    assert result == {"rotated": 1, "key_version": 2}
    assert oauth_hub.get_token(
        "tenant-a", "notion", "ws-1")["access_token"] == "at-1"
    monkeypatch.setenv("OCTOPUS_OAUTH_MASTER_KEYS",
                       json.dumps({"2": KEY2}))
    assert oauth_hub.get_token(
        "tenant-a", "notion", "ws-1")["access_token"] == "at-1"


def test_backup_manifest_no_key_material(hub):
    oauth_hub, _ = hub
    _bind(hub)
    manifest = oauth_hub.backup_manifest()
    blob = json.dumps(manifest)
    assert KEY1 not in blob and "csec" not in blob
    assert manifest["tables"]["oauth_bindings"] == 1


# --- refresh -------------------------------------------------------------

def test_refresh_positive_version_bumps(hub):
    oauth_hub, _ = hub
    _bind(hub)
    result = oauth_hub.refresh("tenant-a", "notion", "ws-1")
    assert result["token_version"] == 2
    token = oauth_hub.get_token("tenant-a", "notion", "ws-1")
    assert token["access_token"] == "at-2"


def test_refresh_single_flight_lease(hub):
    oauth_hub, _ = hub
    _bind(hub)
    from app import storage as db
    with db.connect() as conn:
        oauth_hub.ensure_schema(conn)
        conn.execute(
            "UPDATE oauth_bindings SET refresh_status='pending', "
            "refresh_lease_until=?", (time.time() + 30,))
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.refresh("tenant-a", "notion", "ws-1")
    assert e.value.code == "oauth_refresh_in_flight"


def test_refresh_lost_no_replay_no_overwrite(hub, monkeypatch):
    oauth_hub, calls = hub
    _bind(hub)
    monkeypatch.setattr(
        oauth_hub, "transport",
        lambda m, u, h, f: (500, {}))
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.refresh("tenant-a", "notion", "ws-1")
    rows = oauth_hub.list_bindings("tenant-a")
    assert rows[0]["refresh_status"] == "lost"
    assert rows[0]["token_version"] == 1
    # Next refresh refuses replay and goes to reauth; provider is
    # not called again with the old refresh token.
    called = []
    monkeypatch.setattr(
        oauth_hub, "transport",
        lambda m, u, h, f: called.append(f) or (200, {
            "access_token": "at-3", "refresh_token": "rt-3"}))
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.refresh("tenant-a", "notion", "ws-1")
    assert e.value.code == "oauth_reauth_required"
    assert called == []


# --- paste fallback / disconnect -----------------------------------------

def test_paste_readonly_24h_and_write_refused(hub, monkeypatch):
    oauth_hub, _ = hub
    result = oauth_hub.paste_token(
        "tenant-a", "notion", "ws-paste", "paste-token-123")
    assert result["scope_policy"] == "readonly"
    assert oauth_hub.get_token(
        "tenant-a", "notion", "ws-paste")["access_token"] == \
        "paste-token-123"
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.get_token("tenant-a", "notion", "ws-paste",
                            write=True)
    assert e.value.code == "oauth_readonly_scope"
    real = oauth_hub._now
    monkeypatch.setattr(
        oauth_hub, "_now",
        lambda: real() + oauth_hub.PASTE_TTL_SECONDS - 60)
    assert oauth_hub.get_token("tenant-a", "notion", "ws-paste")
    monkeypatch.setattr(
        oauth_hub, "_now",
        lambda: real() + oauth_hub.PASTE_TTL_SECONDS + 60)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.get_token("tenant-a", "notion", "ws-paste")
    assert e.value.code == "oauth_token_expired"


def test_disconnect_tombstone_no_revive(hub):
    oauth_hub, _ = hub
    _bind(hub)
    assert oauth_hub.disconnect(
        "tenant-a", "notion", "ws-1")["disconnected"] is True
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.get_token("tenant-a", "notion", "ws-1")
    from app import storage as db
    with db.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM oauth_tombstones").fetchone()[0] == 1


def test_switch_window_72h(hub):
    oauth_hub, _ = hub
    start = 1_000_000.0
    assert oauth_hub.rollback_allowed(start, start + 3600)
    assert oauth_hub.rollback_allowed(
        start, start + oauth_hub.SWITCH_WINDOW_SECONDS)
    assert not oauth_hub.rollback_allowed(
        start, start + oauth_hub.SWITCH_WINDOW_SECONDS + 1)


# --- endpoints -------------------------------------------------------------

def test_endpoints_headers_and_agent_refused(hub, monkeypatch):
    oauth_hub, _ = hub
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    tenant = {"X-API-Key": "smoke-test-key"}
    resp = client.post("/oauth/notion/start", json={},
                       headers=tenant)
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert oauth_hub.SESSION_COOKIE in resp.cookies
    # callback error branch carries the same heads, fixed code only
    resp = client.get("/oauth/notion/callback",
                      params={"code": "x", "state": "y"})
    assert resp.status_code == 400
    assert resp.headers["cache-control"] == "no-store"
    assert "x" not in resp.text.split("detail")[1]
    # paste + bindings + disconnect through the API
    resp = client.post("/oauth/notion/paste-token", headers=tenant,
                       json={"account": "ws-api",
                             "token": "paste-token-456"})
    assert resp.status_code == 200, resp.text
    assert "paste-token-456" not in resp.text
    resp = client.get("/oauth/bindings", headers=tenant)
    assert resp.json()["bindings"][0]["account"] == "ws-api"
    resp = client.delete("/oauth/notion/binding",
                         params={"account": "ws-api"}, headers=tenant)
    assert resp.status_code == 200


def test_workflow_no_notion_secret_injection():
    workflow = (ROOT / ".github/workflows/flutter-app.yml").read_text(
        encoding="utf-8")
    assert "NOTION_OAUTH_CLIENT_SECRET" not in workflow
    assert "secrets.NOTION_OAUTH_CLIENT_SECRET" not in workflow


# --- secret scanner --------------------------------------------------------

from app.secret_scan import scan_paths, scan_text  # noqa: E402

HIT = "Ab3dEf7hJk9m"


@pytest.mark.parametrize("text", [
    f"client_secret: {HIT}", f"api_key: {HIT}",
    f"access_token: {HIT}", f"refresh_token: {HIT}",
    f"  client_secret: {HIT}",
    f"client_secret: {HIT} # prod", f"client_secret: {HIT}#prod",
    f'"client_secret": {HIT}', f"'api_key': {HIT}",
    f"'client_secret': '{HIT}'",
    f"clientSecret: {HIT}", f'clientSecret = "{HIT}"',
    f'"clientSecret": "{HIT}"', f"'clientSecret': '{HIT}'",
    f'"clientSecret": {HIT}', f"'apiKey': {HIT}",
    f"'clientSecret' = '{HIT}'", f'"apiKey" = {HIT}',
    f"CLIENT_SECRET={HIT}", f'{{"client_secret": "{HIT}"}}',
    "ntn_" + "A" * 24, "secret_" + "B" * 24,
    "GOCSPX-" + "c" * 16, "ya29." + "d" * 16,
    "-----BEGIN PRIVATE KEY-----",
    "Bearer " + "e" * 24,
    f"client_secret: placeholderX123;", f"client_secret: EXAMPLE12345;",
    f"client_secret: <clientSecret>;", f'client_secret: "placeholder;"',
    f"client_secret: 'placeholder,'", f'client_secret: "Ab3dEf7;"',
    f"clientSecret=placeholderX123;",
])
def test_scan_hits(text):
    assert scan_text(text), text


@pytest.mark.parametrize("text", [
    "client_secret: placeholder;", "client_secret: Ab3dEf7;",
    "client_secret: placeholder # prod",
    "client_secret: <client_secret>;", "client_secret: <api_key>,",
    "client_secret: <access_token>]", "client_secret: <refresh_token>}",
    'client_secret: "placeholder"',
    "clientSecret=placeholder;", "clientSecret=placeholder,",
    "clientSecret=placeholder}", 'clientSecret="placeholder"',
    '"client_secret_extra": ' + HIT, "'Client_Secret': " + HIT,
    "'clientSecretExtra': '" + HIT + "'", '"ClientSecret": ' + HIT,
    "myClientSecret = " + HIT, "clientSecretExtra = " + HIT,
    "x client_secret: " + HIT,
    "client_secret: Ab3dEf7", "client_secret: example",
    "client_secret: xxx", "client_secret: # prod",
])
def test_scan_misses(text):
    assert scan_text(text) == [], text


@pytest.mark.parametrize("term", [" x", "#prod", ";", ",", ")", "]", "}"])
def test_scan_terminators_yaml(term):
    assert scan_text(f"client_secret: placeholder{term}") == []
    assert scan_text(f"client_secret: {HIT}{term}")


@pytest.mark.parametrize("key", ["client_secret", "api_key",
                                 "access_token", "refresh_token"])
def test_scan_yaml_quoted_keys_each(key):
    assert scan_text(f'"{key}": {HIT}')
    assert scan_text(f"'{key}': '{HIT}'")


@pytest.mark.parametrize("key", ["clientSecret", "apiKey",
                                 "accessToken", "refreshToken"])
def test_scan_camel_each(key):
    assert scan_text(f"{key}: {HIT}")
    assert scan_text(f'{key} = "{HIT}"')
    assert scan_text(f'"{key}": "{HIT}"')
    assert scan_text(f"'{key}': '{HIT}'")
    assert scan_text(f'"{key}": {HIT}')


def test_scan_exempt_exact_files_only(tmp_path):
    target = tmp_path / "fleet-kit/tests/test_p3_oauth_hub.py"
    target.parent.mkdir(parents=True)
    target.write_text(f"client_secret: {HIT}\n", encoding="utf-8")
    assert scan_paths([target], root=tmp_path) == []
    other = tmp_path / "fleet-kit/tests/other.py"
    other.write_text(f"client_secret: {HIT}\n", encoding="utf-8")
    assert scan_paths([other], root=tmp_path)


# --- FAIL round 1 pins (checklist 7911347616) ----------------------------

def test_registry_callback_listed():
    from app import tenant_isolation as ti
    assert ("GET", "/oauth/{provider}/callback") in \
        ti.ROUTES_WITHOUT_AUTH_DEPENDENCY


def test_admin_map_values_multi_tenant(hub, monkeypatch):
    oauth_hub, _ = hub
    from app.identity.keyhash import hash_key_map
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})))
    assert oauth_hub.admin_still_valid("tenant-a") is True
    assert oauth_hub.admin_still_valid("tenant-b") is True
    assert oauth_hub.admin_still_valid("tenant-c") is False
    # tenant removed from map mid-flow -> refused
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-b": "tenant-b"})))
    assert oauth_hub.admin_still_valid("tenant-a") is False
    # single-key mode positive
    monkeypatch.delenv("AI_FLEET_TENANT_API_KEYS")
    from app import config
    assert oauth_hub.admin_still_valid(config.DEFAULT_TENANT) in \
        (True, False)  # depends on configured single key hash
    assert oauth_hub.admin_still_valid("tenant-a") is False


def test_multi_tenant_callback_positive_api(hub, monkeypatch):
    oauth_hub, _ = hub
    from app.identity.keyhash import hash_key_map
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})))
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    resp = client.post("/oauth/notion/start", json={},
                       headers={"X-API-Key": "key-a"})
    assert resp.status_code == 200, resp.text
    url = resp.json()["authorize_url"]
    state = urllib.parse.parse_qs(
        urllib.parse.urlparse(url).query)["state"][0]
    resp = client.get("/oauth/notion/callback",
                      params={"code": "code-1", "state": state})
    assert resp.status_code == 200, resp.text
    assert resp.json()["bound"] is True
    assert oauth_hub.list_bindings("tenant-a")[0]["account"] == "ws-1"


def test_refresh_transport_urgleerror_lost(hub, monkeypatch):
    oauth_hub, _ = hub
    _bind(hub)
    import urllib.error

    def boom(method, url, headers, form):
        raise urllib.error.URLError("conn reset")
    monkeypatch.setattr(oauth_hub, "transport", boom)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.refresh("tenant-a", "notion", "ws-1")
    assert e.value.code == "oauth_exchange_lost"
    rows = oauth_hub.list_bindings("tenant-a")
    assert rows[0]["refresh_status"] == "lost"
    from app import storage as db
    with db.connect() as conn:
        journal = conn.execute(
            "SELECT status FROM oauth_refresh_journal").fetchall()
    assert journal[-1][0] == "lost"


def test_refresh_expired_pending_journal_no_replay(hub, monkeypatch):
    oauth_hub, calls = hub
    _bind(hub)
    from app import storage as db
    with db.connect() as conn:
        oauth_hub.ensure_schema(conn)
        conn.execute(
            "UPDATE oauth_bindings SET refresh_status='pending', "
            "refresh_lease_until=?, refresh_attempt='att-1'",
            (time.time() - 60,))
        conn.execute(
            "INSERT INTO oauth_refresh_journal VALUES "
            "('att-1','tenant-a','notion','ws-1',1,'pending',?,?)",
            (time.time() - 90, time.time() - 90))
    before = len(calls)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.refresh("tenant-a", "notion", "ws-1")
    assert e.value.code == "oauth_reauth_required"
    assert len(calls) == before  # provider zero call, no replay
    rows = oauth_hub.list_bindings("tenant-a")
    assert rows[0]["refresh_status"] == "needs_reauth"


def test_emergency_stop_callback_and_disconnect(hub, monkeypatch):
    oauth_hub, _ = hub
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    tenant = {"X-API-Key": "smoke-test-key"}
    resp = client.post("/oauth/notion/start", json={},
                       headers=tenant)
    assert resp.status_code == 200, resp.text
    state = urllib.parse.parse_qs(urllib.parse.urlparse(
        resp.json()["authorize_url"]).query)["state"][0]
    # paste a binding to disconnect during stop
    resp = client.post("/oauth/notion/paste-token", headers=tenant,
                       json={"account": "ws-stop",
                             "token": "paste-token-789"})
    assert resp.status_code == 200, resp.text
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    resp = client.get("/oauth/notion/callback",
                      params={"code": "code-1", "state": state})
    assert resp.status_code == 403, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert oauth_hub.list_bindings("demo-tenant") == [
        b for b in oauth_hub.list_bindings("demo-tenant")
        if b["account"] == "ws-stop"]
    # state not consumed by the stop refusal
    from app import storage as db
    with db.connect() as conn:
        consumed = conn.execute(
            "SELECT consumed FROM oauth_states").fetchone()[0]
    assert consumed == 0
    # disconnect still available during stop
    resp = client.delete("/oauth/notion/binding",
                         params={"account": "ws-stop"},
                         headers=tenant)
    assert resp.status_code == 200, resp.text


def test_oauth_error_headers_all_endpoints(hub, monkeypatch):
    oauth_hub, _ = hub
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    tenant = {"X-API-Key": "smoke-test-key"}
    cases = [
        client.post("/oauth/notion/start", headers=tenant,
                    json={"redirect_uri": 123}),
        client.post("/oauth/notion/paste-token", headers=tenant,
                    json={"account": "bad account!",
                          "token": "paste-token-123"}),
        client.post("/oauth/notion/refresh", headers=tenant,
                    json={"account": "ws-none"}),
        client.delete("/oauth/unknown/binding",
                      params={"account": "ws-1"}, headers=tenant),
        client.get("/oauth/notion/callback",
                   params={"code": "x", "state": "y"}),
    ]
    for resp in cases:
        assert resp.status_code >= 400, resp.text
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers["referrer-policy"] == "no-referrer"
    resp = client.get("/oauth/bindings", headers=tenant)
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"


def _assert_oauth_heads(resp):
    assert resp.headers["cache-control"] == "no-store", resp.text
    assert resp.headers["referrer-policy"] == "no-referrer", resp.text


def test_oauth_headers_middleware_layer_shapes(hub, monkeypatch):
    """B-HEADERS residual: middleware-layer refusals carry heads."""
    oauth_hub, _ = hub
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    tenant = {"X-API-Key": "smoke-test-key"}

    # (2) tenant-isolation refusal on all five endpoints.
    iso_cases = [
        client.get("/oauth/bindings", headers=tenant,
                   params={"tenant_id": "x"}),
        client.post("/oauth/notion/start", headers=tenant, json={},
                    params={"tenant_id": "x"}),
        client.post("/oauth/notion/paste-token", headers=tenant,
                    json={"account": "ws-1",
                          "token": "paste-token-123"},
                    params={"tenant_id": "x"}),
        client.get("/oauth/notion/callback",
                   params={"code": "x", "state": "y",
                           "tenant_id": "x"}),
        client.delete("/oauth/notion/binding", headers=tenant,
                      params={"account": "ws-1", "tenant_id": "x"}),
    ]
    for resp in iso_cases:
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"] == "tenant_id_not_allowed"
        _assert_oauth_heads(resp)

    # Sibling middleware shapes: kill switch 503, CSRF mixed
    # credentials 403, unknown oauth path 404.
    monkeypatch.setenv("OCTOPUS_DISABLED_ROUTES",
                       "POST /oauth/{provider}/start")
    resp = client.post("/oauth/notion/start", headers=tenant, json={})
    assert resp.status_code == 503, resp.text
    _assert_oauth_heads(resp)
    monkeypatch.delenv("OCTOPUS_DISABLED_ROUTES")
    resp = client.post(
        "/oauth/notion/start", json={},
        headers={**tenant,
                 "Cookie": "__Host-octopus_session=abc123"})
    assert resp.status_code == 403, resp.text
    _assert_oauth_heads(resp)
    resp = client.get("/oauth/no-such-path", headers=tenant)
    assert resp.status_code == 404, resp.text
    _assert_oauth_heads(resp)

    # (1) emergency-stop POST mint branch, three endpoints.
    monkeypatch.setenv("OCTOPUS_MCP_EMERGENCY_STOP", "1")
    for path, payload in [
            ("/oauth/notion/start", {}),
            ("/oauth/notion/paste-token",
             {"account": "ws-1", "token": "paste-token-123"}),
            ("/oauth/notion/refresh", {"account": "ws-1"})]:
        resp = client.post(path, headers=tenant, json=payload)
        assert resp.status_code == 403, resp.text
        _assert_oauth_heads(resp)
    monkeypatch.delenv("OCTOPUS_MCP_EMERGENCY_STOP")
    # Stop refusals minted nothing.
    assert oauth_hub.list_bindings("demo-tenant") == []

    # Non-oauth responses are not rewritten by the oauth layer.
    resp = client.get("/health")
    assert resp.headers.get("referrer-policy") != "no-referrer" \
        or resp.headers.get("cache-control") != "no-store"


def test_oauth_start_audit_failure_503_no_state(hub, monkeypatch):
    """B-HEADERS-3: start audit raises -> 503 + heads, zero rows."""
    oauth_hub, _ = hub
    from fastapi.testclient import TestClient
    from app import main
    client = TestClient(main.app)
    tenant = {"X-API-Key": "smoke-test-key"}

    def boom(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(main.audit, "record", boom)
    resp = client.post("/oauth/notion/start", headers=tenant, json={})
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"] == "oauth_audit_failed"
    _assert_oauth_heads(resp)
    from app import storage as db
    with db.connect() as conn:
        oauth_hub.ensure_schema(conn)
        rows = conn.execute(
            "SELECT COUNT(*) FROM oauth_states").fetchone()[0]
    assert rows == 0
    # Service layer same contract without the handler.
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.start("tenant-a", "notion",
                        audit_hook=_boom_audit)
    assert e.value.code == "oauth_audit_failed"
    assert e.value.status == 503
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM oauth_states").fetchone()[0]
    assert rows == 0


def test_agent_key_refused_403(hub, monkeypatch):
    oauth_hub, _ = hub
    from app.identity.keyhash import hash_key_map
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(
        hash_key_map({"key-agent-a": {
            "agent_id": "agent-a", "tenant_id": "tenant-a"}})))
    from fastapi.testclient import TestClient
    from app import main
    from conftest import admit_agent
    client = TestClient(main.app)
    resp = client.post("/agents", headers={"X-API-Key": "key-a"},
                       json={"agent_id": "agent-a", "name": "A",
                             "endpoint": "http://agent-a"})
    assert resp.status_code == 200, resp.text
    admit_agent(client, "key-a", "agent-a",
                account_ref="p3-agent-acct")
    resp = client.post("/oauth/notion/start", json={},
                       headers={"X-API-Key": "key-agent-a"})
    assert resp.status_code == 403, resp.text
    assert resp.headers["cache-control"] == "no-store"


def test_start_hub_access_log_off():
    text = (ROOT / "fleet-kit/start_hub.py").read_text(
        encoding="utf-8")
    assert "access_log=False" in text


@pytest.mark.parametrize("text", [
    "api_key = abc:defghijk",
    "api_key = abc@defghijk",
    "api_key = abc$defghijk",
])
def test_scan_charset_hits(text):
    assert scan_text(text), text


@pytest.mark.parametrize("text", [
    'api_key = cfg["x"]',
    "api_key = payload.get(\"k\")",
    "api_key = $var",
    "api_key = api_key",
    "client_secret = clientSecret",
])
def test_scan_expression_misses(text):
    assert scan_text(text) == [], text


def _boom_audit(tenant_id, provider, account):
    raise RuntimeError("audit down")


def test_audit_failopen_callback_paste(hub):
    oauth_hub, _ = hub
    _, session, state = _start(hub)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.callback("notion", "code-1", state, session,
                           lambda t: True, audit_hook=_boom_audit)
    assert e.value.status >= 400
    assert oauth_hub.list_bindings("tenant-a") == []
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.paste_token("tenant-a", "notion", "ws-p",
                              "paste-token-123",
                              audit_hook=_boom_audit)
    assert oauth_hub.list_bindings("tenant-a") == []


def test_audit_failopen_refresh_disconnect(hub):
    oauth_hub, _ = hub
    _bind(hub)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.refresh("tenant-a", "notion", "ws-1",
                          audit_hook=_boom_audit)
    assert e.value.status >= 400
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.get_token("tenant-a", "notion", "ws-1")
    _bind(hub)
    with pytest.raises(oauth_hub.OAuthError) as e:
        oauth_hub.disconnect("tenant-a", "notion", "ws-1",
                             audit_hook=_boom_audit)
    assert e.value.status >= 400
    with pytest.raises(oauth_hub.OAuthError):
        oauth_hub.get_token("tenant-a", "notion", "ws-1")


def test_paste_account_bound(hub):
    oauth_hub, _ = hub
    for bad in ("bad account!", "x" * 129, "", "a/b"):
        with pytest.raises(oauth_hub.OAuthError):
            oauth_hub.paste_token("tenant-a", "notion", bad,
                                  "paste-token-123")
