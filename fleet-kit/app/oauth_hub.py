"""Hub-side third-party OAuth (P3 #b3lnso, design v2.3-v2.8).

Confidential client lives only on the Hub: provider client_secret is
read from Hub env, never shipped to clients, never logged. State is
256-bit, hash-only at rest, 10-minute, one-time atomic consume,
bound to tenant + session hash + provider + redirect_uri + PKCE
verifier hash. Tokens are envelope-encrypted AES-256-GCM with
AAD=tenant|provider|account and an integer key version; key
material lives only in Hub env (never in DB, backup, or logs).
Unknown key version means reauthorization, never plaintext
downgrade and never trying another version.

Refresh is single-flight per tenant+provider+account via a journal
row written before the provider call, token-version CAS writeback,
and a recoverable `lost` state on transport failure: the old
refresh token is never replayed after a lost response, and a newer
stored version is never overwritten.

Old secret rotation is R-01 and is NOT executed here; the 72h
switch-window rule is plan-layer only (docs/oauth-hub-plan.md).
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import storage as db

PROVIDERS = ("notion", "google")
STATE_TTL_SECONDS = 600
PASTE_TTL_SECONDS = 24 * 3600
REFRESH_LEASE_SECONDS = 30
SWITCH_WINDOW_SECONDS = 72 * 3600
SESSION_COOKIE = "octopus_oauth_session"

_DEFAULTS = {
    "notion": {
        "auth_url": "https://api.notion.com/v1/oauth/authorize",
        "token_url": "https://api.notion.com/v1/oauth/token",
        "revoke_url": "",
        "scope": "",
    },
    "google": {
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "revoke_url": "https://oauth2.googleapis.com/revoke",
        "scope": "openid email",
    },
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_states (
  state_hash TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  session_hash TEXT NOT NULL,
  provider TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  verifier_hash TEXT NOT NULL,
  verifier_enc TEXT NOT NULL,
  key_version INTEGER NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  consumed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS oauth_bindings (
  tenant_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  account TEXT NOT NULL,
  token_version INTEGER NOT NULL DEFAULT 1,
  envelope TEXT NOT NULL,
  key_version INTEGER NOT NULL,
  origin TEXT NOT NULL,
  scope_policy TEXT NOT NULL,
  expires_at REAL,
  refresh_status TEXT NOT NULL DEFAULT 'idle',
  refresh_lease_until REAL NOT NULL DEFAULT 0,
  refresh_attempt TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  PRIMARY KEY (tenant_id, provider, account)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_binding_account
  ON oauth_bindings (provider, account);
CREATE TABLE IF NOT EXISTS oauth_tombstones (
  tenant_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  account TEXT NOT NULL,
  created_at REAL NOT NULL,
  PRIMARY KEY (tenant_id, provider, account)
);
CREATE TABLE IF NOT EXISTS oauth_refresh_journal (
  attempt_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  account TEXT NOT NULL,
  token_version INTEGER NOT NULL,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
"""


class OAuthError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def _now():
    return time.time()


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def ensure_schema(conn):
    conn.executescript(_SCHEMA)


# --- key material ---------------------------------------------------

def _master_keys():
    raw = os.environ.get("OCTOPUS_OAUTH_MASTER_KEYS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            keys = {}
            for version, encoded in parsed.items():
                key = base64.urlsafe_b64decode(
                    encoded + "=" * (-len(encoded) % 4))
                if len(key) != 32:
                    raise ValueError("key length")
                keys[int(version)] = key
            if not keys:
                raise ValueError("empty")
            return keys
        except Exception:
            raise OAuthError("oauth_key_config_invalid", 503)
    # Fallback only when the env is absent entirely: the vault
    # master key as version 1. A present-but-unknown version never
    # falls back (see _decrypt).
    from app import secret_vault
    return {1: secret_vault.current_master_key()}


def _current_key_version(keys=None):
    keys = keys or _master_keys()
    return max(keys)


def _encrypt(tenant, provider, account, payload, version=None):
    keys = _master_keys()
    version = version or _current_key_version(keys)
    if version not in keys:
        raise OAuthError("oauth_reauth_required", 409)
    nonce = secrets.token_bytes(12)
    aad = f"{tenant}|{provider}|{account}".encode()
    ct = AESGCM(keys[version]).encrypt(
        nonce, json.dumps(payload).encode(), aad)
    # base64 TEXT at rest: the storage pool coerces BLOB reads to
    # tolerant text, so binary envelopes must not ride BLOB columns.
    return base64.urlsafe_b64encode(nonce + ct).decode(), version


def _decrypt(tenant, provider, account, envelope, version):
    keys = _master_keys()
    if version not in keys:
        raise OAuthError("oauth_reauth_required", 409)
    aad = f"{tenant}|{provider}|{account}".encode()
    try:
        raw = base64.urlsafe_b64decode(
            envelope + "=" * (-len(envelope) % 4))
        plain = AESGCM(keys[version]).decrypt(raw[:12], raw[12:], aad)
    except InvalidTag:
        raise OAuthError("oauth_reauth_required", 409)
    return json.loads(plain.decode())


# --- provider config / transport ------------------------------------

def provider_config(provider):
    if provider not in PROVIDERS:
        raise OAuthError("oauth_provider_unknown", 404)
    prefix = f"OCTOPUS_OAUTH_{provider.upper()}_"
    cfg = dict(_DEFAULTS[provider])
    cfg["client_id"] = os.environ.get(prefix + "CLIENT_ID", "")
    cfg["client_secret"] = os.environ.get(prefix + "CLIENT_SECRET", "")
    cfg["redirect_uri"] = os.environ.get(prefix + "REDIRECT_URI", "")
    for field in ("auth_url", "token_url", "revoke_url", "scope"):
        cfg[field] = os.environ.get(
            prefix + field.upper(), cfg[field])
    return cfg


def _default_transport(method, url, headers, form):
    data = urllib.parse.urlencode(form).encode() if form else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode() or "{}")
        except Exception:
            return exc.code, {}


# Injectable for tests; production default never logs form values.
transport = _default_transport


def _exchange(provider, cfg, form):
    headers = {"Content-Type": "application/x-www-form-urlencoded",
               "Accept": "application/json"}
    if provider == "notion":
        basic = base64.b64encode(
            f"{cfg['client_id']}:{cfg['client_secret']}".encode())
        headers["Authorization"] = "Basic " + basic.decode()
        headers["Notion-Version"] = "2022-06-28"
    else:
        form = {**form, "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"]}
    try:
        status, body = transport("POST", cfg["token_url"], headers,
                                 form)
    except urllib.error.HTTPError:
        # A provider HTTP response was received; not a lost reply.
        raise OAuthError("oauth_exchange_failed", 502)
    except (urllib.error.URLError, TimeoutError, ConnectionError,
            OSError):
        # Transport failure: the provider may already have acted
        # (e.g. rotated a refresh token) and the reply was lost.
        # Callers must treat this as lost, never replay.
        raise OAuthError("oauth_exchange_lost", 502)
    if status != 200 or not isinstance(body, dict) \
            or not body.get("access_token"):
        raise OAuthError("oauth_exchange_failed", 502)
    return body


def _resolve_account(provider, body):
    """Stable account id or None; never a token hash."""
    if provider == "notion":
        for field in ("workspace_id", "bot_id"):
            value = body.get(field)
            if isinstance(value, str) and value:
                return value
        owner = body.get("owner")
        if isinstance(owner, dict):
            user = owner.get("user")
            if isinstance(user, dict) and user.get("id"):
                return str(user["id"])
        return None
    id_token = body.get("id_token")
    if isinstance(id_token, str) and id_token.count(".") == 2:
        payload = id_token.split(".")[1]
        try:
            claims = json.loads(base64.urlsafe_b64decode(
                payload + "=" * (-len(payload) % 4)).decode())
        except Exception:
            return None
        sub = claims.get("sub")
        return str(sub) if sub else None
    return None


# --- start / callback ------------------------------------------------

_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


def start(tenant_id, provider, redirect_uri=None, audit_hook=None):
    """Mint state; returns (authorize_url, session_cookie_value).

    Audit-before-commit (same rule as _bind): the audit hook runs
    after validation but before the state row is inserted, so an
    audit failure mints nothing (503 oauth_audit_failed, zero state
    rows). The converse phantom (audit landed, insert then fails)
    over-reports an attempt, never under-reports an effect.
    """
    cfg = provider_config(provider)
    if not cfg["client_id"] or not cfg["client_secret"] \
            or not cfg["redirect_uri"]:
        raise OAuthError("oauth_not_configured", 503)
    if redirect_uri is not None and not isinstance(redirect_uri, str):
        raise OAuthError("oauth_redirect_mismatch", 400)
    if redirect_uri is not None and redirect_uri != cfg["redirect_uri"]:
        raise OAuthError("oauth_redirect_mismatch", 400)
    state = _b64url(secrets.token_bytes(32))
    session = _b64url(secrets.token_bytes(32))
    verifier = _b64url(secrets.token_bytes(48))[:64]
    assert _VERIFIER_RE.match(verifier)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    # Verifier at rest is envelope-encrypted under a state-scoped
    # AAD; only its hash is in the clear column.
    enc, version = _encrypt(tenant_id, provider, "state-verifier",
                            {"verifier": verifier})
    now = _now()
    if audit_hook is not None:
        try:
            audit_hook(tenant_id, provider, "")
        except Exception:
            raise OAuthError("oauth_audit_failed", 503)
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO oauth_states VALUES (?,?,?,?,?,?,?,?,?,?,0)",
            (_hash(state), tenant_id, _hash(session), provider,
             cfg["redirect_uri"], _hash(verifier), enc, version,
             now, now + STATE_TTL_SECONDS))
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "response_type": "code",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if cfg["scope"]:
        params["scope"] = cfg["scope"]
    if provider == "notion":
        params["owner"] = "user"
    if provider == "google":
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    url = cfg["auth_url"] + "?" + urllib.parse.urlencode(params)
    return url, session


def callback(provider, code, state, session_cookie, admin_check,
             audit_hook=None):
    """Consume state atomically, exchange, bind. admin_check is
    called fresh here (role recheck), never cached from start."""
    if provider not in PROVIDERS:
        raise OAuthError("oauth_provider_unknown", 404)
    if not code or not state or not session_cookie:
        raise OAuthError("oauth_state_invalid", 400)
    now = _now()
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT tenant_id, session_hash, redirect_uri, "
            "verifier_hash, verifier_enc, key_version, expires_at, "
            "consumed FROM oauth_states WHERE state_hash=?",
            (_hash(state),)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_state_invalid", 400)
        (tenant_id, session_hash, redirect_uri, verifier_hash,
         verifier_enc, key_version, expires_at, consumed) = row
        if consumed or expires_at <= now \
                or session_hash != _hash(session_cookie):
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_state_invalid", 400)
        cur = conn.execute(
            "UPDATE oauth_states SET consumed=1 WHERE state_hash=? "
            "AND consumed=0 AND expires_at>?",
            (_hash(state), now))
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_state_invalid", 400)
        conn.execute("COMMIT")
    # Role recheck at callback time, fresh assertion.
    if not admin_check(tenant_id):
        raise OAuthError("oauth_admin_required", 403)
    verifier = _decrypt(tenant_id, provider, "state-verifier",
                        verifier_enc, key_version)["verifier"]
    if _hash(verifier) != verifier_hash:
        raise OAuthError("oauth_state_invalid", 400)
    cfg = provider_config(provider)
    body = _exchange(provider, cfg, {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    })
    account = _resolve_account(provider, body)
    if not account:
        raise OAuthError("oauth_account_unresolved", 502)
    payload = {
        "access_token": body["access_token"],
        "refresh_token": body.get("refresh_token", ""),
        "token_type": body.get("token_type", "Bearer"),
        "scope": body.get("scope", ""),
    }
    _bind(tenant_id, provider, account, payload, origin="oauth",
          scope_policy="connector", expires_at=None,
          audit_hook=audit_hook)
    return {"tenant_id": tenant_id, "provider": provider,
            "account": account}


def _bind(tenant_id, provider, account, payload, origin,
          scope_policy, expires_at, audit_hook=None):
    envelope, version = _encrypt(tenant_id, provider, account, payload)
    now = _now()
    if audit_hook is not None:
        # Audit before the binding commits (its own connection, so
        # it must not run inside our BEGIN IMMEDIATE write lock).
        # Pre-check existence first so an already-bound refusal
        # does not emit a bind audit; the insert transaction
        # rechecks under the write lock.
        with db.connect() as conn:
            ensure_schema(conn)
            existing = conn.execute(
                "SELECT tenant_id FROM oauth_bindings "
                "WHERE provider=? AND account=?",
                (provider, account)).fetchone()
        if existing is not None:
            raise OAuthError("oauth_already_bound", 409)
        try:
            audit_hook(tenant_id, provider, account)
        except Exception:
            raise OAuthError("oauth_audit_failed", 503)
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT tenant_id FROM oauth_bindings "
            "WHERE provider=? AND account=?",
            (provider, account)).fetchone()
        if existing is not None:
            conn.execute("ROLLBACK")
            # Same-tenant rebind and cross-tenant rebind both refuse
            # with one code; the other tenant is never named.
            raise OAuthError("oauth_already_bound", 409)
        conn.execute(
            "INSERT INTO oauth_bindings (tenant_id, provider, "
            "account, token_version, envelope, key_version, origin, "
            "scope_policy, expires_at, created_at, updated_at) "
            "VALUES (?,?,?,1,?,?,?,?,?,?,?)",
            (tenant_id, provider, account, envelope, version, origin,
             scope_policy, expires_at, now, now))
        conn.execute(
            "DELETE FROM oauth_tombstones WHERE tenant_id=? "
            "AND provider=? AND account=?",
            (tenant_id, provider, account))
        conn.execute("COMMIT")


# --- paste-token fallback ---------------------------------------------

def paste_token(tenant_id, provider, account, token,
                audit_hook=None):
    if provider not in PROVIDERS:
        raise OAuthError("oauth_provider_unknown", 404)
    if not isinstance(account, str) or not re.fullmatch(
            r"[A-Za-z0-9._@-]{1,128}", account or "") \
            or not token or len(token) < 8:
        raise OAuthError("oauth_paste_invalid", 400)
    _bind(tenant_id, provider, account,
          {"access_token": token, "refresh_token": "",
           "token_type": "Bearer", "scope": "readonly"},
          origin="paste", scope_policy="readonly",
          expires_at=_now() + PASTE_TTL_SECONDS,
          audit_hook=audit_hook)
    return {"provider": provider, "account": account,
            "scope_policy": "readonly",
            "expires_in": PASTE_TTL_SECONDS}


def get_token(tenant_id, provider, account, write=False):
    """Use-time enforcement: paste bindings are read-only and
    expire at read time, not by sweeper alone."""
    with db.connect() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT envelope, key_version, scope_policy, expires_at "
            "FROM oauth_bindings WHERE tenant_id=? AND provider=? "
            "AND account=?", (tenant_id, provider, account)).fetchone()
        tomb = conn.execute(
            "SELECT 1 FROM oauth_tombstones WHERE tenant_id=? "
            "AND provider=? AND account=?",
            (tenant_id, provider, account)).fetchone()
    if row is None or tomb is not None:
        raise OAuthError("oauth_not_bound", 404)
    envelope, version, scope_policy, expires_at = row
    if write and scope_policy == "readonly":
        raise OAuthError("oauth_readonly_scope", 403)
    if expires_at is not None and expires_at <= _now():
        raise OAuthError("oauth_token_expired", 410)
    return _decrypt(tenant_id, provider, account, envelope, version)


def list_bindings(tenant_id):
    with db.connect() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT provider, account, origin, scope_policy, "
            "token_version, key_version, expires_at, refresh_status "
            "FROM oauth_bindings WHERE tenant_id=? ORDER BY provider, "
            "account", (tenant_id,)).fetchall()
    return [{"provider": r[0], "account": r[1], "origin": r[2],
             "scope_policy": r[3], "token_version": r[4],
             "key_version": r[5], "expires_at": r[6],
             "refresh_status": r[7]} for r in rows]


# --- disconnect / tombstone -------------------------------------------

def disconnect(tenant_id, provider, account,
               audit_hook=None):
    cfg = provider_config(provider)
    payload = None
    try:
        payload = get_token(tenant_id, provider, account)
    except OAuthError:
        payload = None
    if payload and cfg["revoke_url"]:
        try:
            transport("POST", cfg["revoke_url"],
                      {"Content-Type":
                       "application/x-www-form-urlencoded"},
                      {"token": payload.get("refresh_token")
                       or payload.get("access_token", "")})
        except Exception:
            pass  # tombstone still lands; token is dead locally
    now = _now()
    audit_failed = False
    if audit_hook is not None:
        try:
            audit_hook(tenant_id, provider, account)
        except Exception:
            audit_failed = True
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "DELETE FROM oauth_bindings WHERE tenant_id=? "
            "AND provider=? AND account=?",
            (tenant_id, provider, account))
        conn.execute(
            "INSERT OR REPLACE INTO oauth_tombstones VALUES "
            "(?,?,?,?)", (tenant_id, provider, account, now))
        deleted = cur.rowcount
        # Deletion commits even if audit failed: a revoked
        # credential must never stay usable for lack of audit.
        conn.execute("COMMIT")
    if audit_failed:
        raise OAuthError("oauth_audit_failed", 503)
    return {"disconnected": deleted == 1}


# --- refresh: single-flight journal + CAS ------------------------------

def refresh(tenant_id, provider, account, audit_hook=None):
    cfg = provider_config(provider)
    now = _now()
    attempt_id = _b64url(secrets.token_bytes(16))
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT token_version, envelope, key_version, "
            "refresh_status, refresh_lease_until FROM oauth_bindings "
            "WHERE tenant_id=? AND provider=? AND account=?",
            (tenant_id, provider, account)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_not_bound", 404)
        version, envelope, key_version, status, lease = row
        if status == "pending" and lease <= now:
            # Lease expired mid-refresh: if the journal attempt is
            # still pending, the provider may already have rotated
            # the refresh token and the reply was lost. Never
            # replay the stored old token; go to reauthorization.
            journal = conn.execute(
                "SELECT status FROM oauth_refresh_journal WHERE "
                "tenant_id=? AND provider=? AND account=? AND "
                "status='pending' ORDER BY created_at DESC LIMIT 1",
                (tenant_id, provider, account)).fetchone()
            if journal is not None:
                conn.execute(
                    "UPDATE oauth_bindings SET refresh_status="
                    "'needs_reauth', refresh_lease_until=0 WHERE "
                    "tenant_id=? AND provider=? AND account=?",
                    (tenant_id, provider, account))
                conn.execute(
                    "UPDATE oauth_refresh_journal SET status='lost', "
                    "updated_at=? WHERE tenant_id=? AND provider=? "
                    "AND account=? AND status='pending'",
                    (now, tenant_id, provider, account))
                conn.execute("COMMIT")
                raise OAuthError("oauth_reauth_required", 409)
        if status == "pending" and lease > now:
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_refresh_in_flight", 409)
        if status == "lost":
            # A lost response may already have rotated the refresh
            # token provider-side; replaying the stored old token
            # can revoke the family. Recover via reauthorization.
            conn.execute(
                "UPDATE oauth_bindings SET refresh_status="
                "'needs_reauth' WHERE tenant_id=? AND provider=? "
                "AND account=?", (tenant_id, provider, account))
            conn.execute("COMMIT")
            raise OAuthError("oauth_reauth_required", 409)
        conn.execute(
            "UPDATE oauth_bindings SET refresh_status='pending', "
            "refresh_lease_until=?, refresh_attempt=? "
            "WHERE tenant_id=? AND provider=? AND account=?",
            (now + REFRESH_LEASE_SECONDS, attempt_id,
             tenant_id, provider, account))
        conn.execute(
            "INSERT INTO oauth_refresh_journal VALUES "
            "(?,?,?,?,?,'pending',?,?)",
            (attempt_id, tenant_id, provider, account, version,
             now, now))
        conn.execute("COMMIT")
    payload = _decrypt(tenant_id, provider, account, envelope,
                       key_version)
    refresh_token = payload.get("refresh_token", "")
    if not refresh_token:
        _finish_refresh(attempt_id, tenant_id, provider, account,
                        "needs_reauth")
        raise OAuthError("oauth_reauth_required", 409)
    try:
        body = _exchange(provider, cfg, {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })
    except OAuthError:
        # Lost/failed response: journal stays recoverable, the old
        # refresh token is never replayed by this attempt again,
        # and the stored envelope/version are untouched.
        _finish_refresh(attempt_id, tenant_id, provider, account,
                        "lost")
        raise
    new_payload = {
        "access_token": body["access_token"],
        "refresh_token": body.get("refresh_token", refresh_token),
        "token_type": body.get("token_type", "Bearer"),
        "scope": body.get("scope", payload.get("scope", "")),
    }
    new_envelope, new_key_version = _encrypt(
        tenant_id, provider, account, new_payload)
    audit_failed = False
    if audit_hook is not None:
        try:
            audit_hook(tenant_id, provider, account)
        except Exception:
            audit_failed = True
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE oauth_bindings SET envelope=?, key_version=?, "
            "token_version=token_version+1, refresh_status='idle', "
            "refresh_lease_until=0, updated_at=? WHERE tenant_id=? "
            "AND provider=? AND account=? AND token_version=? "
            "AND refresh_attempt=?",
            (new_envelope, new_key_version, _now(), tenant_id,
             provider, account, version, attempt_id))
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            raise OAuthError("oauth_refresh_conflict", 409)
        conn.execute(
            "UPDATE oauth_refresh_journal SET status='committed', "
            "updated_at=? WHERE attempt_id=?", (_now(), attempt_id))
        if audit_failed:
            # Provider may already have rotated the token; neither
            # old nor new envelope may stay usable unaudited.
            conn.execute(
                "DELETE FROM oauth_bindings WHERE tenant_id=? "
                "AND provider=? AND account=?",
                (tenant_id, provider, account))
            conn.execute(
                "UPDATE oauth_refresh_journal SET status='lost', "
                "updated_at=? WHERE attempt_id=?",
                (_now(), attempt_id))
        conn.execute("COMMIT")
    if audit_failed:
        raise OAuthError("oauth_audit_failed", 503)
    return {"provider": provider, "account": account,
            "token_version": version + 1}


def _finish_refresh(attempt_id, tenant_id, provider, account, status):
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute(
            "UPDATE oauth_bindings SET refresh_status=?, "
            "refresh_lease_until=0 WHERE tenant_id=? AND provider=? "
            "AND account=? AND refresh_attempt=?",
            (status, tenant_id, provider, account, attempt_id))
        conn.execute(
            "UPDATE oauth_refresh_journal SET status=?, updated_at=? "
            "WHERE attempt_id=?", (status, _now(), attempt_id))


def rotate_key_versions():
    """Re-encrypt every binding under the current key version,
    row-level CAS on token_version so live refresh is not raced."""
    keys = _master_keys()
    current = _current_key_version(keys)
    rotated = 0
    with db.connect() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT tenant_id, provider, account, token_version, "
            "envelope, key_version FROM oauth_bindings").fetchall()
    for tenant_id, provider, account, version, envelope, kv in rows:
        if kv == current:
            continue
        payload = _decrypt(tenant_id, provider, account, envelope, kv)
        new_envelope, _ = _encrypt(tenant_id, provider, account,
                                   payload, version=current)
        with db.connect() as conn:
            ensure_schema(conn)
            cur = conn.execute(
                "UPDATE oauth_bindings SET envelope=?, "
                "key_version=? WHERE tenant_id=? AND provider=? "
                "AND account=? AND token_version=? AND key_version=?",
                (new_envelope, current, tenant_id, provider, account,
                 version, kv))
            rotated += cur.rowcount
    return {"rotated": rotated, "key_version": current}


# --- switch-window plan rule (plan layer, R-01 executes) ---------------

def rollback_allowed(window_started_at, now=None):
    """72h single-secret switch window: rollback only inside the
    window and only to a secret valid inside it; outside, refuse."""
    now = _now() if now is None else now
    return window_started_at <= now <= \
        window_started_at + SWITCH_WINDOW_SECONDS


def backup_manifest():
    """Manifest fields for backup; key material is never a field."""
    with db.connect() as conn:
        ensure_schema(conn)
        counts = {}
        for table in ("oauth_states", "oauth_bindings",
                      "oauth_tombstones", "oauth_refresh_journal"):
            counts[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return {"tables": counts, "key_material": "excluded"}


def admin_still_valid(tenant_id):
    """Callback role recheck: the tenant must still be present in
    the configured tenant credential set at callback time.
    Start-time context is never reused. This checks presence in
    the current tenant key map values (hashed entries only); it
    does not by itself prove the same key as at start, so a key
    rotation that keeps the tenant in the map passes, while a
    tenant removed from the map mid-flow is refused. P2 sessions
    will replace this with a per-user role-epoch check at the
    same call point."""
    from app import config, identity
    tenant_map = identity._tenant_key_map()
    if tenant_map:
        tenants = {v for _, v in
                   identity._hashed_entries(tenant_map)}
        return tenant_id in tenants
    return tenant_id == config.DEFAULT_TENANT and bool(
        identity._single_key_hash())
