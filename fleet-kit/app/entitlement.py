"""1a per-request entitlement gate + 1b Neon->Hub sync (anti-crack design
1a/1b, muse ruling 2026-12-22, zuse acceptance).

1a decision order (first match wins), reason codes are returned to the
client verbatim; the client never judges entitlement itself:

1. demo tenant write            -> 403 DEMO_PAID_API_DENIED
   (demo is an isolated channel: reads pass, paid/write API refused)
2. allowlist route              -> pass (login / status / renewal / health)
3. valid subscription           -> pass
4. expired within grace (3d)    -> reads pass, writes
                                   403 SUBSCRIPTION_GRACE_READONLY
5. no record                    -> 403 SUBSCRIPTION_MISSING
   (explicit exempt list only; ENFORCE_UNRECORDED defaults ON inside
   the gate, to be on before public beta)
6. expired past grace / revoked -> 403 SUBSCRIPTION_EXPIRED /
                                   SUBSCRIPTION_REVOKED (allowlist only)

Decisions are cached in memory with TTL <= 5 minutes, so a revocation
is refused within 5 minutes even without a push; sync/webhook applies
invalidate the cache immediately (active invalidation on change).

The gate itself is behind AI_FLEET_ENTITLEMENT_GATE_ENABLED (default
off): the current fleet tenant is demo-tenant with unrecorded members,
so flipping it on is a public-beta launch step (1a/4a landing is a
public-beta go/no-go item), not a silent side effect of deploying this
code. Unauthenticated requests pass through untouched -- route auth
still 401s them; the gate only judges identified principals.

1b sync: Neon is the source of truth. Records land in the Hub
entitlement_cache table (tenant_id/agent_id/subscription_id/status/
plan/expires_at/updated_at/version/source/payment_ref), pulled
incrementally every minute and pushed by webhook (webhook first, pull
is the backstop; revocation lands within 5 minutes either way).
Conflicts resolve to Neon + payment_ref and raise an audit alert.
Sync failure keeps serving the cache until grace ends (no mass false
refusal); a new activation with no cache record fails closed
(SUBSCRIPTION_MISSING) and the failure is audited as an alert.
Recovery triggers a full reconciliation; a daily reconciliation
compares cache against Neon and reports differences.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from app import config
from app.proxy_env import sanitized_no_proxy_env
from app import observability as audit
from app import storage as db
from app.messaging import now_iso

logger = logging.getLogger(__name__)

DEMO_TENANT_ID = "demo-tenant"
RESERVED_SYSTEM_AGENT_IDS = ("console",)
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CACHE_TTL_SECONDS = 300  # <= 5 minutes: revocation bound
SYNC_INTERVAL_SECONDS = 60
RECONCILE_INTERVAL_SECONDS = 24 * 3600

REASON_DEMO = "DEMO_PAID_API_DENIED"
REASON_GRACE = "SUBSCRIPTION_GRACE_READONLY"
REASON_MISSING = "SUBSCRIPTION_MISSING"
REASON_EXPIRED = "SUBSCRIPTION_EXPIRED"
REASON_REVOKED = "SUBSCRIPTION_REVOKED"

# Allowlist: login / status / renewal / health stay reachable in every
# entitlement state (design 1a step 2). Exact paths and prefixes only;
# a subscription route is matched by shape below.
_ALLOW_EXACT = frozenset({
    "/health", "/csp-report", "/entitlement/status",
    "/internal/entitlement/webhook",
    "/docs", "/openapi.json", "/redoc",
})
_ALLOW_PREFIXES = ("/auth/", "/oauth/", "/billing/")
_SUBSCRIPTION_ROUTE_RE = re.compile(r"^/agents/[^/]+/subscription(/verify)?$")

RECORD_FIELDS = (
    "tenant_id", "agent_id", "subscription_id", "status", "plan",
    "expires_at", "updated_at", "version", "source", "payment_ref",
)
_RECORD_STATUSES = frozenset(
    {"valid", "expired", "revoked", "pending_verification", "superseded"})


def is_allowlisted(method: str, path: str) -> bool:
    clean = (path or "/").rstrip("/") or "/"
    if clean in _ALLOW_EXACT:
        return True
    if any(clean == p.rstrip("/") or clean.startswith(p)
           for p in _ALLOW_PREFIXES):
        return True
    # Subscription status read + declaration/verify (renewal path).
    # Revoke is deliberately NOT allowlisted for the gated principal;
    # it is a tenant-admin action and stays gated like any write.
    if _SUBSCRIPTION_ROUTE_RE.match(clean):
        return (method or "").upper() in ("GET", "POST")
    return False


def _parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ------------------------------------------------------------------ cache

_DDL = (
    """CREATE TABLE IF NOT EXISTS entitlement_cache (
        tenant_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        subscription_id TEXT NOT NULL,
        status TEXT NOT NULL,
        plan TEXT NOT NULL DEFAULT '',
        expires_at TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT '',
        version INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT '',
        payment_ref TEXT NOT NULL DEFAULT '',
        synced_at TEXT NOT NULL,
        PRIMARY KEY (tenant_id, agent_id)
    )""",
    """CREATE TABLE IF NOT EXISTS entitlement_sync_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        last_success_at TEXT,
        last_reconcile_at TEXT,
        last_error TEXT NOT NULL DEFAULT '',
        cursor TEXT NOT NULL DEFAULT '',
        consecutive_failures INTEGER NOT NULL DEFAULT 0
    )""",
)


def ensure_tables(conn):
    for statement in _DDL:
        conn.execute(statement)


_decision_cache: dict = {}
_cache_lock = threading.Lock()


def invalidate(tenant_id=None, agent_id=None):
    """Active invalidation on change (sync apply / webhook / local
    verify/revoke). No args clears everything."""
    with _cache_lock:
        if tenant_id is None:
            _decision_cache.clear()
            return
        for key in list(_decision_cache):
            if key[0] == tenant_id and (agent_id is None or key[1] == agent_id):
                del _decision_cache[key]


def _cached_record(tenant_id, agent_id):
    """Entitlement record for one agent: 1b cache first, then the local
    subscriptions table (manual verification path). None = no record."""
    with db.connect() as conn:
        ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM entitlement_cache WHERE tenant_id = ? AND agent_id = ?",
            (tenant_id, agent_id)).fetchone()
    if row is not None:
        return dict(row)
    sub = db.get_subscription(tenant_id, agent_id)
    if sub is None:
        return None
    return {
        "tenant_id": tenant_id, "agent_id": agent_id,
        "subscription_id": sub["subscription_id"], "status": sub["status"],
        "plan": sub.get("plan_label", ""), "expires_at": sub["expires_at"],
        "updated_at": sub.get("created_at", ""), "version": 0,
        "source": "local", "payment_ref": "",
    }


def _tenant_records(tenant_id):
    """All records in a tenant (tenant/session principal aggregate)."""
    with db.connect() as conn:
        ensure_tables(conn)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM entitlement_cache WHERE tenant_id = ?",
            (tenant_id,)).fetchall()]
    seen = {r["agent_id"] for r in rows}
    for sub in db.list_subscriptions(tenant_id):
        if sub["agent_id"] not in seen:
            rows.append({
                "tenant_id": tenant_id, "agent_id": sub["agent_id"],
                "subscription_id": sub["subscription_id"],
                "status": sub["status"], "plan": sub.get("plan_label", ""),
                "expires_at": sub["expires_at"],
                "updated_at": sub.get("created_at", ""), "version": 0,
                "source": "local", "payment_ref": "",
            })
            seen.add(sub["agent_id"])
    return rows


def _record_state(record, now_dt):
    """valid | grace | expired | revoked | missing for one record."""
    if record is None:
        return "missing"
    status = record.get("status")
    if status == "revoked":
        return "revoked"
    if status != "valid":
        # pending_verification / superseded / expired rows confer no
        # entitlement; an expired row is EXPIRED, the rest MISSING.
        return "expired" if status == "expired" else "missing"
    expires = _parse_iso(record.get("expires_at"))
    if expires is None:
        return "expired"  # unparseable expiry fails closed
    if now_dt <= expires:
        return "valid"
    grace = timedelta(days=config.SUBSCRIPTION_GRACE_DAYS)
    if now_dt <= expires + grace:
        return "grace"
    return "expired"


def entitlement_state(tenant_id, agent_id, now=None):
    """Aggregate state for a principal, TTL-cached (<=5 min)."""
    key = (tenant_id, agent_id or "")
    now_mono = time.monotonic()
    with _cache_lock:
        hit = _decision_cache.get(key)
        if hit is not None and now_mono - hit[1] < CACHE_TTL_SECONDS:
            return hit[0]
    now_dt = _parse_iso(now) if now else datetime.now(timezone.utc)
    if agent_id:
        state = _record_state(_cached_record(tenant_id, agent_id), now_dt)
    else:
        states = [_record_state(r, now_dt) for r in _tenant_records(tenant_id)]
        # Best state wins for a tenant principal: one valid member
        # subscription keeps the tenant console working.
        state = next(
            (s for s in ("valid", "grace", "revoked", "expired")
             if s in states), "missing")
    with _cache_lock:
        _decision_cache[key] = (state, now_mono)
    return state


def _exempt(tenant_id, agent_id):
    if agent_id in RESERVED_SYSTEM_AGENT_IDS:
        return True
    exempt = config.ENTITLEMENT_EXEMPT
    return tenant_id in exempt or (
        agent_id is not None and f"{tenant_id}/{agent_id}" in exempt)


def gate_decision(method, path, tenant_id, agent_id, now=None):
    """None = pass, else (403, reason_code). Pure decision, design order."""
    method = (method or "").upper()
    if is_allowlisted(method, path):
        return None
    if tenant_id == DEMO_TENANT_ID:
        # Demo isolated channel: reads pass, paid/write API refused.
        return (403, REASON_DEMO) if method in WRITE_METHODS else None
    if _exempt(tenant_id, agent_id):
        return None
    state = entitlement_state(tenant_id, agent_id, now=now)
    if state == "valid":
        return None
    if state == "grace":
        return (403, REASON_GRACE) if method in WRITE_METHODS else None
    if state == "missing":
        if not config.ENTITLEMENT_ENFORCE_UNRECORDED:
            return None
        return 403, REASON_MISSING
    if state == "revoked":
        return 403, REASON_REVOKED
    return 403, REASON_EXPIRED


class EntitlementGateMiddleware:
    """Pure-ASGI 1a gate. Identifies the principal exactly like the
    emergency-stop middleware (x-api-key / bearer, else session via
    identity._resolve); unidentified requests pass through so route
    auth produces the 401. Operator principal is exempt."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and config.ENTITLEMENT_GATE_ENABLED:
            method = scope.get("method") or ""
            path = scope.get("path") or "/"
            if not is_allowlisted(method, path):
                auth = self._identify(scope)
                if auth is not None and auth.get("auth_kind") != "operator":
                    failure = gate_decision(
                        method, path, auth.get("tenant_id"),
                        auth.get("agent_id"))
                    if failure is not None:
                        status, reason = failure
                        raw = json.dumps({
                            "detail": reason, "error": "entitlement_denied",
                            "reason": reason,
                        }).encode("utf-8")
                        await send({
                            "type": "http.response.start", "status": status,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length",
                                 str(len(raw)).encode("ascii")),
                            ],
                        })
                        await send({"type": "http.response.body", "body": raw})
                        return
        await self.app(scope, receive, send)

    @staticmethod
    def _identify(scope):
        from starlette.requests import Request

        from app import identity

        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers") or []}
        key = headers.get("x-api-key")
        if not key:
            hdr = headers.get("authorization") or ""
            if hdr.lower().startswith("bearer "):
                candidate = hdr[7:].strip()
                if candidate and not candidate.startswith("oct_at_"):
                    key = candidate
        try:
            return identity.require_api_key(Request(scope), x_api_key=key)
        except Exception:
            return None  # route auth refuses it properly


# ------------------------------------------------------------------ 1b sync

class EntitlementSyncError(ValueError):
    pass


def validate_record(raw):
    if not isinstance(raw, dict):
        raise EntitlementSyncError("record_not_object")
    record = {}
    for field in RECORD_FIELDS:
        value = raw.get(field, "" if field != "version" else 0)
        if field == "version":
            if not isinstance(value, int) or isinstance(value, bool) \
                    or value < 0:
                raise EntitlementSyncError("bad_version")
        elif not isinstance(value, str):
            raise EntitlementSyncError(f"bad_{field}")
        record[field] = value
    if not record["tenant_id"] or not record["agent_id"] \
            or not record["subscription_id"]:
        raise EntitlementSyncError("missing_identity")
    if record["status"] not in _RECORD_STATUSES:
        raise EntitlementSyncError("bad_status")
    return record


def apply_records(records, source="neon"):
    """Upsert Neon records into the cache. Neon wins conflicts (same
    version, different content -> apply + audit alert). Stale versions
    are ignored. Returns {applied, stale, conflicts}."""
    validated = [validate_record(r) for r in records]
    applied = stale = conflicts = 0
    with db.connect() as conn:
        ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        for record in validated:
            existing = conn.execute(
                "SELECT * FROM entitlement_cache"
                " WHERE tenant_id = ? AND agent_id = ?",
                (record["tenant_id"], record["agent_id"])).fetchone()
            if existing is not None:
                existing = dict(existing)
                if record["version"] < existing["version"]:
                    stale += 1
                    continue
                if record["version"] == existing["version"] and any(
                        record[f] != existing[f] for f in RECORD_FIELDS):
                    conflicts += 1
                    audit.record(record["tenant_id"],
                                 "entitlement.sync_conflict",
                                 record["agent_id"], {
                                     "agent_id": record["agent_id"],
                                     "version": record["version"],
                                     "resolution": "neon_wins",
                                     "payment_ref": record["payment_ref"],
                                 })
            conn.execute(
                "INSERT INTO entitlement_cache (tenant_id, agent_id,"
                " subscription_id, status, plan, expires_at, updated_at,"
                " version, source, payment_ref, synced_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (tenant_id, agent_id) DO UPDATE SET"
                " subscription_id = excluded.subscription_id,"
                " status = excluded.status, plan = excluded.plan,"
                " expires_at = excluded.expires_at,"
                " updated_at = excluded.updated_at,"
                " version = excluded.version, source = excluded.source,"
                " payment_ref = excluded.payment_ref,"
                " synced_at = excluded.synced_at",
                (record["tenant_id"], record["agent_id"],
                 record["subscription_id"], record["status"], record["plan"],
                 record["expires_at"], record["updated_at"],
                 record["version"], record["source"] or source,
                 record["payment_ref"], now_iso()))
            applied += 1
        conn.commit()
    for record in validated:
        invalidate(record["tenant_id"], record["agent_id"])
        invalidate(record["tenant_id"], None)
    return {"applied": applied, "stale": stale, "conflicts": conflicts}


def sync_state():
    with db.connect() as conn:
        ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM entitlement_sync_state WHERE id = 1").fetchone()
    return dict(row) if row is not None else {
        "last_success_at": None, "last_reconcile_at": None,
        "last_error": "", "cursor": "", "consecutive_failures": 0}


def _save_sync_state(**fields):
    state = sync_state()
    state.update(fields)
    with db.connect() as conn:
        ensure_tables(conn)
        conn.execute(
            "INSERT INTO entitlement_sync_state (id, last_success_at,"
            " last_reconcile_at, last_error, cursor, consecutive_failures)"
            " VALUES (1, ?, ?, ?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET"
            " last_success_at = excluded.last_success_at,"
            " last_reconcile_at = excluded.last_reconcile_at,"
            " last_error = excluded.last_error, cursor = excluded.cursor,"
            " consecutive_failures = excluded.consecutive_failures",
            (state["last_success_at"], state["last_reconcile_at"],
             state["last_error"], state["cursor"],
             state["consecutive_failures"]))
        conn.commit()


def sync_once(fetcher, full=False):
    """One incremental (or full) pull. fetcher(cursor) -> records.
    Failure: cache keeps serving (grace logic), alert audited, state
    recorded; never raises. Recovery after failures reconciles."""
    state = sync_state()
    cursor = "" if full else state["cursor"]
    try:
        records = fetcher(cursor)
        result = apply_records(records, source="neon")
    except Exception as exc:  # noqa: BLE001 -- sync must not crash Hub
        failures = state["consecutive_failures"] + 1
        _save_sync_state(last_error=str(exc)[:300],
                         consecutive_failures=failures)
        audit.record("system", "entitlement.sync_failed", "neon", {
            "error": str(exc)[:300], "consecutive_failures": failures,
            "serving": "cache_until_grace_end",
        })
        logger.warning("entitlement sync failed (%s); serving cache", exc)
        return {"ok": False, "error": str(exc), "failures": failures}
    new_cursor = max(
        [r.get("updated_at", "") for r in records] + [cursor])
    recovered = state["consecutive_failures"] > 0
    _save_sync_state(last_success_at=now_iso(), last_error="",
                     cursor=new_cursor, consecutive_failures=0)
    if recovered:
        audit.record("system", "entitlement.sync_recovered", "neon", {
            "after_failures": state["consecutive_failures"]})
    return {"ok": True, **result, "cursor": new_cursor,
            "recovered": recovered}


def reconcile(remote_records):
    """Daily / post-recovery reconciliation: Neon is truth, cache is
    corrected to it, every difference is reported and audited."""
    remote = {(r["tenant_id"], r["agent_id"]): validate_record(r)
              for r in remote_records}
    with db.connect() as conn:
        ensure_tables(conn)
        local = {(r["tenant_id"], r["agent_id"]): dict(r) for r in conn.execute(
            "SELECT * FROM entitlement_cache").fetchall()}
    diffs = []
    for key, record in remote.items():
        current = local.get(key)
        if current is None:
            diffs.append({"tenant_id": key[0], "agent_id": key[1],
                          "kind": "missing_in_cache"})
        elif any(record[f] != current[f] for f in RECORD_FIELDS):
            diffs.append({"tenant_id": key[0], "agent_id": key[1],
                          "kind": "content_differs",
                          "cache_status": current["status"],
                          "neon_status": record["status"]})
    for key in local:
        if key not in remote:
            # Cache-only row: reported, not deleted (it may be a local
            # manual record); Neon truth governs synced rows only.
            diffs.append({"tenant_id": key[0], "agent_id": key[1],
                          "kind": "cache_only"})
    result = apply_records(list(remote.values()), source="neon-reconcile")
    _save_sync_state(last_reconcile_at=now_iso())
    if diffs:
        audit.record("system", "entitlement.reconcile_diff", "neon", {
            "diff_count": len(diffs), "diffs": diffs[:50]})
    return {"diffs": diffs, **result}


def neon_fetcher(cursor):
    """Incremental pull from Neon over its serverless HTTP SQL API.
    Credentials come from the environment only (vault-injected at
    deploy time); nothing is committed or logged."""
    import httpx

    url = config.NEON_SQL_URL
    connection_string = config.NEON_CONNECTION_STRING
    if not url or not connection_string:
        raise EntitlementSyncError("neon_not_configured")
    table = config.NEON_ENTITLEMENT_TABLE
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        raise EntitlementSyncError("bad_neon_table")
    query = (
        f"SELECT tenant_id, agent_id, subscription_id, status, plan,"
        f" expires_at, updated_at, version, source, payment_ref"
        f" FROM {table} WHERE updated_at > $1"
        f" ORDER BY updated_at LIMIT 500")
    # Clean NO_PROXY first: "[::1]" makes httpx (trust_env default)
    # raise InvalidURL before the request is even sent.
    with sanitized_no_proxy_env():
        response = httpx.post(
            url, json={"query": query, "params": [cursor or ""]},
            headers={"Neon-Connection-String": connection_string},
            timeout=15.0)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("rows", payload if isinstance(payload, list) else [])
    records = []
    for row in rows:
        record = dict(row)
        for field in ("expires_at", "updated_at"):
            if record.get(field) is not None:
                record[field] = str(record[field])
        records.append(record)
    return records


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    """HMAC-SHA256 over the raw body, secret from environment only.
    Unset secret fails closed (webhook disabled)."""
    secret = config.ENTITLEMENT_WEBHOOK_SECRET
    if not secret or not signature:
        return False
    expected = hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    presented = signature.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, presented)


async def sync_loop(fetcher=None):
    """Background pull every minute when Neon is configured; daily
    full reconciliation. Unconfigured = idle (local records only)."""
    fetcher = fetcher or neon_fetcher
    while True:
        try:
            if config.NEON_SQL_URL and config.NEON_CONNECTION_STRING:
                from starlette.concurrency import run_in_threadpool

                state = sync_state()
                last = _parse_iso(state["last_reconcile_at"])
                due = last is None or (
                    datetime.now(timezone.utc) - last
                    >= timedelta(seconds=RECONCILE_INTERVAL_SECONDS))
                if due:
                    records = await run_in_threadpool(fetcher, "")
                    await run_in_threadpool(reconcile, records)
                else:
                    await run_in_threadpool(sync_once, fetcher)
        except Exception as exc:  # noqa: BLE001 -- keep the loop alive
            logger.warning("entitlement sync loop failed (%s)", exc)
        await asyncio.sleep(SYNC_INTERVAL_SECONDS)
