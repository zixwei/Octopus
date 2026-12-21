"""Tenant isolation kernel (#a132nv, design v2.3/v2.4).

Single source for the scope enum, tenant-context checks, role-epoch
checks, request-tenant rejection and the per-endpoint kill switch.
Tenant identity is derived only from the authenticated principal;
a ``tenant_id`` request parameter is rejected, never trusted
(design: default reject, exception list empty -- the budgets path
parameter is a path segment checked against auth, not a query
parameter, and cross-tenant there is a unified 404).

Session/agent-key scope wiring lands with P2 (sessions) and the
agent-key scope issuance surface; this kernel is what those wire
into, and the HTTP matrix pins in tests/test_tenant_isolation_a132nv.py
cover the surfaces that exist today. There is no top-level
POST /import, restore, or signed-URL endpoint on main yet: the
registry pin records POST /import as a required future route so it
cannot land without a tenant predicate, and memories/import (the
import surface that exists) rejects a package tenant mismatch.
"""
import os
import re
import uuid
from dataclasses import dataclass, field

# Design v2.3 scope enum, exact set. Agent-key scopes must be a
# subset; an out-of-enum scope at key creation is rejected.
SCOPES = frozenset({
    "read", "write", "delete", "list", "search", "export", "import",
    "sse.subscribe", "audit.read", "files.read", "files.write",
    "secrets.read", "secrets.write", "oauth.bind", "oauth.unbind",
    "admin",
})

_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def valid_slug_or_uuid(value) -> bool:
    """tenant_id/agent_id format whitelist: slug 1-32 or canonical UUID."""
    if not isinstance(value, str) or not value:
        return False
    if len(value) <= 32 and _SLUG.match(value):
        return True
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def validate_scopes(scopes) -> frozenset:
    """Return the scope set or raise ValueError on any out-of-enum scope."""
    if scopes is None:
        return frozenset()
    if isinstance(scopes, str):
        scopes = scopes.replace(",", " ").split()
    result = frozenset(scopes)
    unknown = result - SCOPES
    if unknown:
        raise ValueError(f"unknown scope: {sorted(unknown)}")
    return result


class TenantIsolationError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    agent_id: str | None = None
    scopes: frozenset = field(default_factory=frozenset)
    role_epoch: int = 0

    def __post_init__(self):
        object.__setattr__(self, "scopes", validate_scopes(self.scopes))


def require_context(ctx) -> TenantContext:
    """Data layer entry: no tenant context, no query (fail closed)."""
    if ctx is None or not getattr(ctx, "tenant_id", None):
        raise TenantIsolationError(403, "tenant_context_required")
    return ctx


def context_from_auth(auth: dict, scopes=(), role_epoch: int = 0) -> TenantContext:
    if not auth or not auth.get("tenant_id"):
        raise TenantIsolationError(403, "tenant_context_required")
    return TenantContext(
        tenant_id=auth["tenant_id"],
        agent_id=auth.get("agent_id"),
        scopes=validate_scopes(scopes),
        role_epoch=role_epoch,
    )


def require_scope(ctx: TenantContext, scope: str) -> None:
    require_context(ctx)
    if scope not in SCOPES:
        raise TenantIsolationError(403, "unknown_scope")
    if scope not in ctx.scopes and "admin" not in ctx.scopes:
        raise TenantIsolationError(403, "scope_required")


def check_epoch(ctx: TenantContext, current_role_epoch: int) -> None:
    """Stale role epoch (demotion since issuance) rejects sensitive ops."""
    require_context(ctx)
    if ctx.role_epoch != current_role_epoch:
        raise TenantIsolationError(401, "stale_epoch")


def check_package_tenant(ctx: TenantContext, package_tenant_id) -> None:
    """Restore/import: package tenant must match the target tenant.

    A missing package tenant is the legacy same-tenant shape and is
    allowed; a present-but-different tenant is a unified 404 (no
    existence leak), matching the cross-tenant matrix.
    """
    require_context(ctx)
    if package_tenant_id is not None and package_tenant_id != ctx.tenant_id:
        raise TenantIsolationError(404, "not_found")


# Newly issued agent keys are bound to an explicit scope set. The
# default is every scope except admin (tenant-admin surfaces already
# refuse agent keys); a narrower set is chosen at connect-code
# creation. Keys issued before scopes existed carry scopes=None
# (legacy) and keep working until rotated -- every new issuance is
# bound, so the legacy set only shrinks.
DEFAULT_AGENT_SCOPES = SCOPES - {"admin"}


def required_scope(method: str, path: str) -> str:
    """Scope an agent key needs for this request (method + path).

    Special surfaces first, then a method default, so an unmapped
    route still requires a scope (never default-allow): a read-only
    key cannot write through a route nobody remembered to map.
    """
    method = (method or "").upper()
    path = "/" + (path or "").strip("/")
    if path == "/search":
        return "search"
    if path == "/memories/export":
        return "export"
    if path == "/memories/import":
        return "import"
    if path in ("/events", "/events/stream"):
        return "sse.subscribe"
    if path == "/audit" or path.startswith("/audit/"):
        return "audit.read"
    if path == "/files" or path.startswith("/files/"):
        return "files.read" if method == "GET" else "files.write"
    if path.startswith("/secrets") or path.startswith("/agent/secrets"):
        return "secrets.read" if method == "GET" else "secrets.write"
    if path.startswith("/oauth"):
        return "oauth.unbind" if method == "DELETE" else "oauth.bind"
    if method == "GET":
        return "read"
    if method == "DELETE":
        return "delete"
    return "write"


def check_agent_scope(auth: dict, method: str, path: str) -> None:
    """Over-scope agent-key call is 403. Tenant/operator keys and
    legacy (scopes=None) agent keys are not scope-checked here."""
    if not auth or auth.get("auth_kind") != "agent":
        return
    scopes = auth.get("scopes")
    if scopes is None:
        return
    ctx = TenantContext(
        tenant_id=auth["tenant_id"], agent_id=auth.get("agent_id"),
        scopes=scopes)
    require_scope(ctx, required_scope(method, path))


class SystemScope:
    """Explicit system (cross-tenant) scope declaration.

    Background/operator work must declare a reason; entering without
    one is refused. The caller audits the entry (operator budget
    access records system_scope.access); internal calls never
    default to all tenants.
    """

    def __init__(self, reason: str):
        if not reason or not str(reason).strip():
            raise TenantIsolationError(403, "system_scope_reason_required")
        self.reason = str(reason).strip()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# Per-endpoint kill switch: OCTOPUS_DISABLED_ROUTES is a comma list of
# "METHOD /path" entries (exact raw path). One endpoint can be closed
# on leak without stopping the Hub; other endpoints keep serving.
DISABLED_ROUTES_ENV = "OCTOPUS_DISABLED_ROUTES"


def route_disabled(method: str, path: str) -> bool:
    raw = os.environ.get(DISABLED_ROUTES_ENV, "")
    if not raw:
        return False
    wanted = f"{method.upper()} {path}"
    return wanted in {entry.strip() for entry in raw.split(",") if entry.strip()}


# Routes that must exist with a tenant predicate before their feature
# ships (cross-card reference: P2 registry enumeration lists
# POST /import; P1 restore positive pin binds to the restore route).
# The architecture pin asserts these are either absent (not yet
# shipped) or present WITH auth -- never present without.
REQUIRED_FUTURE_TENANT_ROUTES = frozenset({
    ("POST", "/import"),
})

# Tables without their own tenant_id column, each scoped through a
# tenant-owned parent (or global by design). A new table without
# tenant_id that is not listed here fails the architecture pin.
TABLES_WITHOUT_TENANT_ID = {
    "agent_reconnect_events": "parent agents (tenant-owned)",
    "audit_log": "actor column is the tenant id",
    "group_chat_members": "parent group_chats (tenant-owned)",
    "group_chat_tasks": "parent group_chats (tenant-owned)",
    "group_collab_steps": "parent group_collab_runs (tenant-owned)",
    "group_shared_context_ops": "parent group_shared_context (tenant-owned)",
    "hub_jobs": "system job queue, tenant carried in payload",
    "memory_revisions": "parent memories (tenant-owned)",
    "oauth_clients": "global client registry, no tenant data",
    "workflow_steps": "parent workflow_runs (tenant-owned)",
}

# Routes with no auth dependency by design (public metadata, static
# PWA shell, credential-issuance flows that authenticate by their own
# one-time code / signature / OAuth grant). A new route without an
# auth dependency that is not listed here fails the architecture pin.
ROUTES_WITHOUT_AUTH_DEPENDENCY = frozenset({
    ("GET", "/health"),
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    ("GET", "/app"),
    ("GET", "/app/"),
    ("GET", "/app/icon.svg"),
    ("GET", "/manifest.json"),
    ("GET", "/sw.js"),
    ("GET", "/.well-known/oauth-authorization-server"),
    ("GET", "/.well-known/oauth-protected-resource"),
    ("GET", "/.well-known/oauth-protected-resource/mcp"),
    ("GET", "/oauth/authorize"),
    ("POST", "/oauth/authorize"),
    ("POST", "/oauth/register"),
    ("POST", "/oauth/token"),
    ("POST", "/oauth/revoke"),
    ("POST", "/connect/redeem"),
    ("POST", "/a2a/push/{task_id}"),
    ("POST", "/webhooks/github"),
    ("POST", "/webhooks/platform"),
    ("GET", "/mcp"),
    ("POST", "/mcp"),
})
