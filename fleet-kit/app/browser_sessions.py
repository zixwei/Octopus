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
import re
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
# Session cookie is never accepted on MCP / OAuth minting / redeem.
# Single table shared by middleware (401 before handler) and identity.
COOKIE_FORBIDDEN_PREFIXES = ("/mcp", "/oauth/register", "/oauth/authorize",
                             "/oauth/token", "/connect/redeem")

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
                "WHERE id_hash=? AND revoked_at IS NULL", (now, row[0]))
            return None
        se, re_ = _epochs(conn, row[1])
        if row[7] != se or row[8] != re_:
            return None
        if touch:
            # B-SESSION-REVALIDATE: the touch UPDATE re-checks every
            # validity predicate atomically; a revoke/expiry/epoch bump
            # landing between SELECT and UPDATE makes rowcount 0 and
            # the session is refused, not touched back to life.
            cur = conn.execute(
                "UPDATE browser_sessions SET idle_deadline=? "
                "WHERE id_hash=? AND revoked_at IS NULL "
                "AND idle_deadline>? AND absolute_deadline>? "
                "AND session_epoch=? AND role_epoch=? "
                "AND EXISTS (SELECT 1 FROM tenant_session_epochs e "
                "WHERE e.tenant_id=browser_sessions.tenant_id "
                "AND e.session_epoch=browser_sessions.session_epoch "
                "AND e.role_epoch=browser_sessions.role_epoch)",
                (min(now + IDLE_SECONDS, row[6]), row[0], now, now,
                 row[7], row[8]))
            if cur.rowcount == 0:
                return None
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
    # Sibling of B-SESSION-REVALIDATE: only mint the replacement if
    # this call actually revoked the old id; a concurrent revoke
    # between validate and revoke must not resurrect a session.
    if not revoke_session(token, reason="rotated", now=now):
        return None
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
    """True if any hash is tombstoned. DB errors propagate: the caller
    must fail closed (401), never treat an unreadable tombstone store
    as "not revoked" (G1, #381 B-TOMBSTONE-FAILOPEN)."""
    with _conn() as conn:
        ensure_schema(conn)
        for h in presented_key_hashes:
            if conn.execute(
                    "SELECT 1 FROM revoked_tenant_keys WHERE key_hash=?",
                    (h,)).fetchone():
                return True
    return False


def cookie_header(token):
    # Exact attribute set (v2.5): no Domain, no Max-Age, nothing extra.
    return (f"{COOKIE_NAME}={token}; Secure; HttpOnly; "
            f"SameSite=Strict; Path=/")


def clear_cookie_header():
    return (f"{COOKIE_NAME}=; Secure; HttpOnly; SameSite=Strict; "
            f"Path=/; Max-Age=0")


# --- Single cookie normalization pipeline (#381 B-CSRF-DESYNC) -------
# Middleware parses the raw Cookie header(s) ONCE with this function and
# stores the result in scope["octopus_session_cookie"]; identity, the
# session endpoints and SSE read only that scope value. Nothing else
# may parse the cookie (Starlette request.cookies normalization differs:
# quoted values, whitespace variants and duplicates desync CSRF).
# Canonical segment: optional single leading space (the "; " separator
# browsers emit), exact name, "=", token_urlsafe value (no padding).
_CANONICAL_SEGMENT = re.compile(
    r"^ ?" + re.escape(COOKIE_NAME) + r"=([A-Za-z0-9_-]+)$")
_NAME_MENTION = re.compile(
    r"(?<![A-Za-z0-9_-])" + re.escape(COOKIE_NAME) + r"(?![A-Za-z0-9_-])",
    re.IGNORECASE)


def parse_session_cookie(headers):
    """headers: iterable of (name, value) str/bytes pairs (ASGI raw).

    Returns (token_or_None, ambiguous_bool). Ambiguous = the session
    name is implicated in any non-canonical shape: quoted value/name,
    whitespace around name or value, tab/double-space separator,
    duplicate same-name segments, multiple Cookie headers carrying it,
    case-variant name, comma-joined, or a quoted segment swallowing
    the separator before it. Other cookies (incl. $Version, empty
    segments) never implicate it."""
    values = []
    for name, value in headers or []:
        if isinstance(name, bytes):
            name = name.decode("latin-1")
        if name.lower() == "cookie":
            if isinstance(value, bytes):
                value = value.decode("latin-1")
            values.append(value)
    token = None
    ambiguous = False
    seen = 0
    for header in values:
        quote_open = False
        for segment in header.split(";"):
            if segment == "" or segment == " ":
                continue  # empty segment: skipped, not ambiguous
            m = _CANONICAL_SEGMENT.match(segment)
            if m and not quote_open:
                seen += 1
                token = m.group(1)
            elif _NAME_MENTION.search(segment):
                seen += 1
                ambiguous = True
            if segment.count('"') % 2 == 1:
                quote_open = not quote_open
        if quote_open and seen:
            ambiguous = True
    if seen > 1:
        ambiguous = True
    if ambiguous:
        return None, True
    return token, False


def session_token_from_scope(scope):
    """Authoritative token: scope value set by middleware, else None.
    Never re-parses headers (dual-parse resurrection)."""
    parsed = (scope or {}).get("octopus_session_cookie")
    if not parsed:
        return None
    token, ambiguous = parsed
    return None if ambiguous else token


def session_alive(token):
    """SSE liveness: valid session and no emergency stop. Stop revokes
    all tenant sessions in DB (permanent, survives stop lift); a stop
    read error fails closed. Never touches idle deadline."""
    if not token:
        return False
    sess = validate_session(token, touch=False)
    if sess is None:
        return False
    from app import mcp_policy as _mp

    try:
        stopped = _mp.emergency_stop_active()
    except Exception:
        return False
    if stopped:
        revoke_all(sess["tenant_id"], reason="emergency_stop")
        return False
    return True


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

# Cookie-authenticated write matrix (v2.4 registry, #381 B-TEST):
# every session-reachable write, enumerated from the route table
# (recursive through lazy included routers): dependencies in
# {require_api_key, require_tenant_auth, require_task_auth,
# require_budget_admin, require_api_or_bearer, _require_api_or_bearer}
# (all accept the session via identity._resolve), minus bootstrap
# login/exchange (key-auth, session refused), plus the DELETE/rotate
# session endpoints. Agent-only and no-auth writes (oauth/mcp/redeem/
# webhooks/a2a) are excluded by dependency, not hand-list. The test
# re-enumerates and asserts equality; middleware CSRF covers all.
COOKIE_WRITE_MATRIX = frozenset({
    ("POST", "/a2a/dispatch"),
    ("POST", "/adapter/runs/{run_id}/result"),
    ("POST", "/admin/sessions/revoke-all"),
    ("POST", "/agents"),
    ("PUT", "/agents/order"),
    ("PATCH", "/agents/{agent_id}"),
    ("PUT", "/agents/{agent_id}/adapter"),
    ("POST", "/agents/{agent_id}/approve"),
    ("POST", "/agents/{agent_id}/card"),
    ("POST", "/agents/{agent_id}/connect/revoke"),
    ("POST", "/agents/{agent_id}/digest/collect"),
    ("POST", "/agents/{agent_id}/disconnect"),
    ("POST", "/agents/{agent_id}/identity"),
    ("POST", "/agents/{agent_id}/identity/release"),
    ("POST", "/agents/{agent_id}/invoke"),
    ("POST", "/agents/{agent_id}/subscription"),
    ("POST", "/agents/{agent_id}/subscription/revoke"),
    ("POST", "/agents/{agent_id}/subscription/verify"),
    ("POST", "/agents/{agent_id}/suspend"),
    ("PUT", "/agents/{agent_id}/wake"),
    ("POST", "/agents/{agent_id}/wake/isolated"),
    ("DELETE", "/approval-grants/{grant_id}"),
    ("POST", "/approvals"),
    ("POST", "/approvals/approve-all-routine"),
    ("POST", "/approvals/{approval_id}/always-allow"),
    ("POST", "/approvals/{approval_id}/approve"),
    ("POST", "/approvals/{approval_id}/deny"),
    ("DELETE", "/auth/session"),
    ("POST", "/auth/session/rotate"),
    ("POST", "/blackboard"),
    ("PATCH", "/blackboard/{post_id}/pin"),
    ("POST", "/budgets/{tenant_id}/cost"),
    ("PUT", "/budgets/{tenant_id}/limit"),
    ("POST", "/billing/checkout-session"),
    ("POST", "/billing/paypal/order"),
    ("POST", "/connect-codes"),
    ("POST", "/connectors"),
    ("POST", "/connectors/{connector_id}/disable"),
    ("POST", "/connectors/{connector_id}/enable"),
    ("POST", "/costs"),
    ("PUT", "/costs/agents/{agent_id}/profile"),
    ("POST", "/deliveries/retry-due"),
    ("POST", "/deliveries/{delivery_id}/resend"),
    ("POST", "/deliveries/{delivery_id}/reply-state"),
    ("POST", "/dispatch/import-history"),
    ("POST", "/dispatch/quota-sync"),
    ("POST", "/files"),
    ("POST", "/files/url"),
    ("DELETE", "/files/{file_id}"),
    ("POST", "/import"),
    ("POST", "/fleet/action-cards"),
    ("POST", "/fleet/action-cards/{card_id}/execute"),
    ("POST", "/fleet/attempts/{attempt_id}/deliver"),
    ("POST", "/fleet/attempts/{attempt_id}/fail"),
    ("POST", "/fleet/attempts/{attempt_id}/failure"),
    ("POST", "/fleet/attempts/{attempt_id}/release"),
    ("POST", "/fleet/attempts/{attempt_id}/snapshot"),
    ("POST", "/fleet/heartbeat"),
    ("POST", "/fleet/named-acks/mirror"),
    ("POST", "/fleet/named-acks/{message_ref}/ack"),
    ("POST", "/fleet/named-acks/{message_ref}/void"),
    ("POST", "/fleet/presence"),
    ("POST", "/fleet/questions"),
    ("POST", "/fleet/questions/{question_id}/resolve"),
    ("POST", "/fleet/stocktake-categories"),
    ("POST", "/fleet/sweep"),
    ("POST", "/fleet/tasks"),
    ("POST", "/fleet/tasks/{task_id}/amend"),
    ("POST", "/fleet/tasks/{task_id}/category"),
    ("POST", "/fleet/tasks/{task_id}/claim"),
    ("POST", "/fleet/tasks/{task_id}/complete"),
    ("POST", "/fleet/tasks/{task_id}/handoff"),
    ("POST", "/fleet/tasks/{task_id}/return-expired"),
    ("POST", "/fleet/tasks/{task_id}/review"),
    ("POST", "/fleet/tasks/{task_id}/transition"),
    ("POST", "/github/locks"),
    ("POST", "/github/locks/{lock_id}/release"),
    ("POST", "/github/pr-links"),
    ("POST", "/group-chats"),
    ("POST", "/group-chats/{chat_id}/collab-runs"),
    ("POST", "/group-chats/{chat_id}/collab-runs/{run_id}/advance"),
    ("POST", "/group-chats/{chat_id}/collab-runs/{run_id}/stop"),
    ("POST", "/group-chats/{chat_id}/delete"),
    ("POST", "/group-chats/{chat_id}/final"),
    ("POST", "/group-chats/{chat_id}/final/ack"),
    ("POST", "/group-chats/{chat_id}/final/unseal"),
    ("POST", "/group-chats/{chat_id}/goal"),
    ("POST", "/group-chats/{chat_id}/handoffs"),
    ("POST", "/group-chats/{chat_id}/members"),
    ("POST", "/group-chats/{chat_id}/members/{agent_id}/remove"),
    ("POST", "/group-chats/{chat_id}/messages"),
    ("POST", "/group-chats/{chat_id}/pin"),
    ("POST", "/group-chats/{chat_id}/relay-policy"),
    ("POST", "/group-chats/{chat_id}/rename"),
    ("POST", "/group-chats/{chat_id}/shared-context/ops"),
    ("POST", "/group-chats/{chat_id}/shared-context/sync"),
    ("POST", "/group-chats/{chat_id}/unpin"),
    ("POST", "/inbox/read"),
    ("POST", "/inbox/unread"),
    ("POST", "/memories"),
    ("POST", "/memories/archive-task"),
    ("POST", "/memories/import"),
    ("DELETE", "/memories/{memory_id}"),
    ("PATCH", "/memories/{memory_id}"),
    ("POST", "/memories/{memory_id}/archive"),
    ("POST", "/memories/{memory_id}/confirm"),
    ("POST", "/memories/{memory_id}/reject"),
    ("POST", "/memories/{memory_id}/rollback"),
    ("POST", "/memories/{memory_id}/undo"),
    # P3 (#b3lnso) provider OAuth writes (require_tenant_auth).
    ("DELETE", "/oauth/{provider}/binding"),
    ("POST", "/oauth/{provider}/paste-token"),
    ("POST", "/oauth/{provider}/refresh"),
    ("POST", "/oauth/{provider}/start"),
    ("POST", "/plugins/install"),
    ("DELETE", "/plugins/{plugin_id}"),
    ("POST", "/plugins/{plugin_id}/disable"),
    ("POST", "/plugins/{plugin_id}/enable"),
    ("POST", "/plugins/{plugin_id}/update-check"),
    ("POST", "/projects"),
    ("PUT", "/projects/order"),
    ("DELETE", "/projects/{project_id}"),
    ("PATCH", "/projects/{project_id}"),
    ("POST", "/runners/register"),
    ("POST", "/runners/{runner_id}/heartbeat"),
    ("POST", "/runners/{runner_id}/confirm"),
    ("POST", "/runners/{runner_id}/unbind"),
    ("POST", "/runners/{runner_id}/suspend"),
    ("POST", "/runners/{runner_id}/unfreeze"),
    ("POST", "/runners/{runner_id}/unfreeze-request"),
    ("POST", "/secrets"),
    ("POST", "/secrets/rotate"),
    ("DELETE", "/secrets/{name}"),
    ("PUT", "/secrets/{name}/expiry"),
    ("PUT", "/secrets/{name}/grants"),
    ("PUT", "/skills/auto-recommend"),
    ("POST", "/skills/refresh"),
    ("DELETE", "/skills/{slug}/install"),
    ("POST", "/skills/{slug}/install"),
    ("POST", "/tasks"),
    ("POST", "/tasks/batch"),
    ("POST", "/tasks/batch-archive"),
    ("POST", "/tasks/batch-delete"),
    ("DELETE", "/tasks/{task_id}"),
    ("POST", "/tasks/{task_id}/approvals"),
    ("POST", "/tasks/{task_id}/archive"),
    ("POST", "/tasks/{task_id}/artifacts"),
    ("POST", "/tasks/{task_id}/artifacts/{artifact_id}/chunks"),
    ("POST", "/tasks/{task_id}/artifacts/{artifact_id}/complete"),
    ("POST", "/tasks/{task_id}/handoff"),
    ("POST", "/tasks/{task_id}/messages"),
    ("POST", "/tasks/{task_id}/relay"),
    ("POST", "/tasks/{task_id}/session/ended"),
    ("POST", "/tasks/{task_id}/session/started"),
    ("POST", "/tasks/{task_id}/status"),
    ("POST", "/tasks/{task_id}/unarchive"),
    ("POST", "/workflow-runs/{run_id}/reconcile"),
    ("POST", "/workflows/templates"),
    ("DELETE", "/workflows/{workflow_id}"),
    ("POST", "/workflows/{workflow_id}/runs"),
})

# Credential-minting writes inside the matrix, explicitly registered:
# 2xx returns a secret/token or activates a credential.
CREDENTIAL_MINT_WRITES = frozenset({
    ("POST", "/auth/session/rotate"),
    ("POST", "/connect-codes"),
    ("POST", "/secrets"),
    ("POST", "/secrets/rotate"),
    ("POST", "/agents/{agent_id}/approve"),
})

# Closed set for PWA IndexedDB cleanup (v2.5): exact names only.
PWA_INDEXEDDB_CLOSED_SET = (
    "octopus", "octopus-pwa", "octopus-cache", "fleet", "agent-fleet",
)
