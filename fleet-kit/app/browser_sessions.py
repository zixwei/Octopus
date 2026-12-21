"""P2 (#q4hrx1) server-side browser sessions + CSRF.

Design: design-cloud-slimming-conforming-20261221.md P2 v2-v2.5.
- Session id and CSRF token are 256-bit; only sha256 hashes are stored.
  The CSRF token is HMAC(session_token, label) so a same-origin page
  reload can re-fetch it from GET /auth/session (cookie holder only)
  while the DB never holds a usable token.
- Cookie: __Host-octopus_session, Secure, HttpOnly, SameSite=Strict,
  Path=/, no Domain, no extra attributes (v2.5 exact set).
- idle 12h + absolute 7d, cap 10 per (tenant, role), kick oldest.
- session_epoch / role_epoch per tenant; bump invalidates old sessions.
- Revoked tenant keys are tombstoned by hash and never revive (G1).
"""
import hashlib
import hmac
import os
import secrets
import threading
import time
from urllib.parse import urlparse

COOKIE_NAME = "__Host-octopus_session"
CSRF_HEADER = "x-octopus-csrf"
IDLE_SECONDS = 12 * 3600
ABSOLUTE_SECONDS = 7 * 24 * 3600
MAX_SESSIONS = 10
EXCHANGE_IP_LIMIT = 10
EXCHANGE_TENANT_LIMIT = 30
ALLOWED_HOSTS_ENV = "OCTOPUS_ALLOWED_HOSTS"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_sessions (
    id_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL,
    csrf_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    idle_deadline REAL NOT NULL,
    absolute_deadline REAL NOT NULL,
    session_epoch INTEGER NOT NULL,
    role_epoch INTEGER NOT NULL,
    ua TEXT NOT NULL DEFAULT '',
    revoked_at REAL,
    revoke_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_browser_sessions_tenant
    ON browser_sessions (tenant_id, role, revoked_at, created_at);
CREATE TABLE IF NOT EXISTS tenant_session_epochs (
    tenant_id TEXT PRIMARY KEY,
    session_epoch INTEGER NOT NULL DEFAULT 1,
    role_epoch INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS revoked_tenant_keys (
    key_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    revoked_at REAL NOT NULL
);
"""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def csrf_for(session_token: str) -> str:
    return hmac.new(session_token.encode(), b"octopus-csrf-v1",
                    hashlib.sha256).hexdigest()


def _conn():
    from app import storage as db
    return db.connect()


def ensure_schema(conn=None):
    if conn is not None:
        conn.executescript(_SCHEMA)
        return
    with _conn() as c:
        c.executescript(_SCHEMA)


def _epochs(conn, tenant_id):
    conn.execute(
        "INSERT OR IGNORE INTO tenant_session_epochs (tenant_id) VALUES (?)",
        (tenant_id,))
    row = conn.execute(
        "SELECT session_epoch, role_epoch FROM tenant_session_epochs "
        "WHERE tenant_id=?", (tenant_id,)).fetchone()
    return row[0], row[1]


def create_session(tenant_id, role="tenant_admin", ua="", now=None):
    """Returns (token, csrf, kicked_id_hashes). Kick-oldest over cap."""
    now = time.time() if now is None else now
    token = secrets.token_urlsafe(32)  # 256-bit
    csrf = csrf_for(token)
    kicked = []
    with _conn() as conn:
        ensure_schema(conn)
        se, re_ = _epochs(conn, tenant_id)
        rows = conn.execute(
            "SELECT id_hash FROM browser_sessions WHERE tenant_id=? AND role=? "
            "AND revoked_at IS NULL AND idle_deadline>? AND absolute_deadline>? "
            "ORDER BY created_at ASC", (tenant_id, role, now, now)).fetchall()
        excess = len(rows) - (MAX_SESSIONS - 1)
        for (id_hash,) in rows[:max(0, excess)]:
            conn.execute(
                "UPDATE browser_sessions SET revoked_at=?, revoke_reason='cap_kick_oldest' "
                "WHERE id_hash=?", (now, id_hash))
            kicked.append(id_hash)
        conn.execute(
            "INSERT INTO browser_sessions (id_hash, tenant_id, role, csrf_hash, "
            "created_at, idle_deadline, absolute_deadline, session_epoch, "
            "role_epoch, ua) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_hash(token), tenant_id, role, _hash(csrf), now,
             now + IDLE_SECONDS, now + ABSOLUTE_SECONDS, se, re_,
             (ua or "")[:256]))
    return token, csrf, kicked


def validate_session(token, now=None, touch=True):
    """Return session dict or None. UA is recorded, never checked."""
    if not token or not isinstance(token, str):
        return None
    now = time.time() if now is None else now
    with _conn() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT id_hash, tenant_id, role, csrf_hash, created_at, "
            "idle_deadline, absolute_deadline, session_epoch, role_epoch, "
            "revoked_at FROM browser_sessions WHERE id_hash=?",
            (_hash(token),)).fetchone()
        if row is None or row[9] is not None:
            return None
        if now >= row[5] or now >= row[6]:
            conn.execute(
                "UPDATE browser_sessions SET revoked_at=?, revoke_reason='expired' "
                "WHERE id_hash=?", (now, row[0]))
            return None
        se, re_ = _epochs(conn, row[1])
        if row[7] != se or row[8] != re_:
            return None
        if touch:
            conn.execute(
                "UPDATE browser_sessions SET idle_deadline=? WHERE id_hash=?",
                (min(now + IDLE_SECONDS, row[6]), row[0]))
    return {"id_hash": row[0], "tenant_id": row[1], "role": row[2],
            "csrf_hash": row[3], "created_at": row[4],
            "idle_deadline": row[5], "absolute_deadline": row[6],
            "session_epoch": row[7], "role_epoch": row[8]}


def revoke_session(token, reason="logout", now=None):
    if not token:
        return False
    now = time.time() if now is None else now
    with _conn() as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "UPDATE browser_sessions SET revoked_at=?, revoke_reason=? "
            "WHERE id_hash=? AND revoked_at IS NULL",
            (now, reason, _hash(token)))
        return cur.rowcount > 0


def revoke_all(tenant_id, reason="revoke_all", now=None):
    """Revoke every live session and bump session_epoch (same txn)."""
    now = time.time() if now is None else now
    with _conn() as conn:
        ensure_schema(conn)
        _epochs(conn, tenant_id)
        cur = conn.execute(
            "UPDATE browser_sessions SET revoked_at=?, revoke_reason=? "
            "WHERE tenant_id=? AND revoked_at IS NULL", (now, reason, tenant_id))
        conn.execute(
            "UPDATE tenant_session_epochs SET session_epoch=session_epoch+1 "
            "WHERE tenant_id=?", (tenant_id,))
        return cur.rowcount


def bump_role_epoch(tenant_id):
    with _conn() as conn:
        ensure_schema(conn)
        _epochs(conn, tenant_id)
        conn.execute(
            "UPDATE tenant_session_epochs SET role_epoch=role_epoch+1 "
            "WHERE tenant_id=?", (tenant_id,))


def rotate_session(token, ua="", now=None):
    sess = validate_session(token, now=now, touch=False)
    if sess is None:
        return None
    revoke_session(token, reason="rotated", now=now)
    return create_session(sess["tenant_id"], sess["role"], ua=ua, now=now)


def tombstone_tenant_key(presented_key_hashes, tenant_id, now=None):
    now = time.time() if now is None else now
    with _conn() as conn:
        ensure_schema(conn)
        for h in presented_key_hashes:
            conn.execute(
                "INSERT OR IGNORE INTO revoked_tenant_keys "
                "(key_hash, tenant_id, revoked_at) VALUES (?,?,?)",
                (h, tenant_id, now))


def tenant_key_revoked(presented_key_hashes):
    try:
        with _conn() as conn:
            ensure_schema(conn)
            for h in presented_key_hashes:
                if conn.execute(
                        "SELECT 1 FROM revoked_tenant_keys WHERE key_hash=?",
                        (h,)).fetchone():
                    return True
    except Exception:
        return False  # DB not initialised: caller auth still fail-closed
    return False


def cookie_header(token):
    # Exact attribute set (v2.5): no Domain, no Max-Age, nothing extra.
    return (f"{COOKIE_NAME}={token}; Secure; HttpOnly; "
            f"SameSite=Strict; Path=/")


def clear_cookie_header():
    return (f"{COOKIE_NAME}=; Secure; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age=0")


def allowed_hosts():
    raw = os.environ.get(ALLOWED_HOSTS_ENV, "")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def check_origin_host(headers):
    """Origin/Host leg of the CSRF triple. Returns True/False.

    Host must exactly match the configured allowlist when set; Origin
    must be present and its host must equal Host. When no allowlist is
    configured, cookie writes fail closed (documented deploy step).
    """
    host = (headers.get("host") or "").strip().lower()
    origin = (headers.get("origin") or "").strip()
    if not host or not origin:
        return False
    hosts = allowed_hosts()
    if not hosts or host not in hosts:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return False
    return parsed.netloc.lower() == host


def check_csrf(headers, session):
    """Full triple: custom header + session-bound token + Origin/Host."""
    token = headers.get(CSRF_HEADER) or ""
    if not token:
        return False
    if not hmac.compare_digest(_hash(token), session["csrf_hash"]):
        return False
    return check_origin_host(headers)


class ExchangeLimiter:
    """Sliding 60s window; the limit-th attempt passes, next is 429."""

    def __init__(self):
        self._lock = threading.Lock()
        self._hits = {}

    def allow(self, key, limit, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < 60]
            if len(hits) >= limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True

    def reset(self):
        with self._lock:
            self._hits.clear()


exchange_limiter = ExchangeLimiter()

# Cookie-authenticated write matrix (v2.4). Login/exchange are key-auth
# bootstrap (Origin/Host + custom header, no session token exists yet).
COOKIE_WRITE_MATRIX = frozenset({
    ("DELETE", "/auth/session"),
    ("POST", "/auth/session/rotate"),
    ("POST", "/tasks"),
    ("PATCH", "/tasks/{id}"),
    ("POST", "/tasks/{id}/messages"),
    ("POST", "/group-chats"),
    ("POST", "/group-chats/{id}/messages"),
    ("POST", "/approvals/{id}/decide"),
    ("POST", "/approvals/approve-all-routine"),
    ("POST", "/agents/connect-codes"),
    ("POST", "/agents/{id}/suspend"),
    ("POST", "/agents/{id}/disconnect"),
    ("POST", "/agents/{id}/revoke"),
    ("PUT", "/secrets/{name}"),
    ("DELETE", "/secrets/{name}"),
    ("POST", "/oauth/{provider}/start"),
    ("DELETE", "/oauth/{provider}/binding"),
    ("POST", "/files"),
    ("DELETE", "/files/{id}"),
    ("POST", "/import"),
    ("POST", "/admin/allowlist"),
    ("POST", "/admin/sessions/revoke-all"),
})

# Closed set for PWA IndexedDB cleanup (v2.5): exact names only.
PWA_INDEXEDDB_CLOSED_SET = (
    "octopus", "octopus-pwa", "octopus-cache", "fleet", "agent-fleet",
)
