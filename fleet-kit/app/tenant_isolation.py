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
import base64
import json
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

# Same tenant-id format identity enforces at auth time; stored rows
# outside it (blank, whitespace, malformed) are orphans and refuse
# the boot instead of serving tenant-less data.
TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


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
    """One tenant stamp: present-but-not-the-caller is a unified 404.

    A missing stamp (None) is not decided here -- check_import_package
    decides unstamped packages by per-item ownership / legacy shape.
    A malformed stamp (non-string, blank) never equals the caller,
    so it 404s like a foreign stamp.
    """
    require_context(ctx)
    if package_tenant_id is not None and package_tenant_id != ctx.tenant_id:
        raise TenantIsolationError(404, "not_found")


# Export markdown entry marker (memory_store._ENTRY_MARKER_RE shape):
# the base64 meta carries memory_id and, since #a132nv, tenant_id.
_ENTRY_MARKER_RE = re.compile(
    r"<!-- octopus-memory-entry(?::v1:([A-Za-z0-9_-]+))? -->")


def _collect_stamps_and_ids(node, stamps, memory_ids):
    """Recursively collect every tenant_id stamp and memory_id in a
    package body, at any nesting (top level, package/meta wrappers,
    per-item fields), so a stamp cannot hide in a sibling shape."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "tenant_id":
                stamps.append(value)
            elif key == "memory_id" and isinstance(value, str) \
                    and value.strip():
                memory_ids.append(value.strip())
            else:
                _collect_stamps_and_ids(value, stamps, memory_ids)
    elif isinstance(node, list):
        for value in node:
            _collect_stamps_and_ids(value, stamps, memory_ids)


def _markdown_marker_meta(markdown: str):
    """(stamps, memory_ids) from export entry markers in markdown."""
    stamps, memory_ids = [], []
    for match in _ENTRY_MARKER_RE.finditer(markdown):
        if not match.group(1):
            continue
        try:
            decoded = json.loads(base64.urlsafe_b64decode(
                match.group(1) + "=" * (-len(match.group(1)) % 4)))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(decoded, dict):
            _collect_stamps_and_ids(decoded, stamps, memory_ids)
    return stamps, memory_ids


def check_import_package(ctx: TenantContext, body, owner_lookup) -> None:
    """Restore/import gate, whole package validated before any write.

    Exports are stamped tenant_id (top level, per item, markdown
    marker meta). Any stamp anywhere in the package that is not the
    caller's tenant -- foreign or malformed -- is a unified 404.
    Unstamped entries are decided per item: an entry carrying a
    memory_id owned by another tenant (owner_lookup(memory_id) ->
    tenant_id or None) refuses the whole package 404, so stripping
    the stamps off a real export does not launder it. Entries with
    no memory_id and plain markdown with no export markers are the
    legacy authored shape (hand-written bulk import, indistinguish-
    able from authored content) and pass; same-tenant restore of a
    stamped export passes by stamp even into an emptied library.
    """
    require_context(ctx)
    if not isinstance(body, dict):
        return  # shape errors belong to the import service (400)
    stamps, memory_ids = [], []
    _collect_stamps_and_ids(body, stamps, memory_ids)
    markdown = body.get("markdown")
    if isinstance(markdown, str):
        md_stamps, md_ids = _markdown_marker_meta(markdown)
        stamps.extend(md_stamps)
        memory_ids.extend(md_ids)
    for stamp in stamps:
        check_package_tenant(ctx, stamp)
        if stamp is None:
            # An explicit null stamp is malformed, not legacy-absent.
            raise TenantIsolationError(404, "not_found")
    for memory_id in memory_ids:
        owner = owner_lookup(memory_id)
        if owner is not None and owner != ctx.tenant_id:
            raise TenantIsolationError(404, "not_found")


# Newly issued agent keys are bound to an explicit scope set. The
# default is every scope except admin (tenant-admin surfaces already
# refuse agent keys); a narrower set is chosen at connect-code
# creation. Keys issued before scopes existed carry scopes=None
# (legacy): they are bound to the same default set at check time, so
# their behaviour is unchanged on every surface that exists today
# and no future admin surface is reachable through the None hole.
# An explicit empty set is not legacy -- it grants nothing.
DEFAULT_AGENT_SCOPES = SCOPES - {"admin"}

# GET templates whose last segment is static but which return one
# object / one status, not a collection: read, not list. Every other
# static-ending GET template is a collection/aggregate surface and
# requires list; a {param}-ending GET template is a single-object
# read. The registry pin enumerates all GET routes against this.
READ_STATIC_GET_TEMPLATES = frozenset({
    "/bootstrap",
    "/nexus/status",
    "/skills/status",
    "/agents/{agent_id}/card/verification",
    "/agents/{agent_id}/identity",
    "/agents/{agent_id}/subscription",
    "/agents/{agent_id}/wake",
    "/fleet/tasks/{task_id}/merge-gate",
    "/group-chats/{chat_id}/final",
    "/group-chats/{chat_id}/room-strip",
    "/group-chats/{chat_id}/shared-context",
    "/tasks/{task_id}/correlation",
    "/health",
    "/docs",
    "/docs/oauth2-redirect",
    "/openapi.json",
    "/redoc",
    "/app",
    "/app/",
    "/app/icon.svg",
    "/manifest.json",
    "/sw.js",
})

# Tenant-admin surfaces with no more specific scope: admin. (Surfaces
# with a specific scope -- secrets/files/audit/delete/export -- keep
# it; require_tenant_auth still refuses every agent key there, admin
# scope or not, so an agent key can never become tenant admin.)
ADMIN_ROUTE_TEMPLATES = frozenset({
    ("POST", "/agents"),
    ("PATCH", "/agents/{agent_id}"),
    ("PUT", "/agents/order"),
    ("POST", "/agents/{agent_id}/approve"),
    ("POST", "/agents/{agent_id}/suspend"),
    ("POST", "/agents/{agent_id}/disconnect"),
    ("POST", "/agents/{agent_id}/connect/revoke"),
    ("POST", "/agents/{agent_id}/identity/release"),
    ("POST", "/connect-codes"),
    ("PUT", "/budgets/{tenant_id}/limit"),
    ("POST", "/budgets/{tenant_id}/cost"),
    ("POST", "/connectors"),
    ("POST", "/connectors/{connector_id}/enable"),
    ("POST", "/connectors/{connector_id}/disable"),
    ("POST", "/deliveries/retry-due"),
    ("POST", "/deliveries/{delivery_id}/resend"),
    ("POST", "/fleet/sweep"),
    ("POST", "/workflows/templates"),
    ("DELETE", "/workflows/{workflow_id}"),
    ("POST", "/workflow-runs/{run_id}/reconcile"),
    ("POST", "/group-chats/{chat_id}/pin"),
    ("POST", "/group-chats/{chat_id}/unpin"),
    ("POST", "/group-chats/{chat_id}/final/ack"),
    ("POST", "/group-chats/{chat_id}/final/unseal"),
})


def required_scope(method: str, path: str, route_template=None) -> str:
    """Scope an agent key needs for this request.

    Classification is by route template when the router has matched
    one (identity passes request.scope["route"].path), so a path
    parameter value like id="export" cannot impersonate a special
    surface; the raw path is only the fallback for unmatched routes.
    Special surfaces first, then collection-vs-single GET, then a
    method default, so an unmapped route still requires a scope
    (never default-allow).
    """
    method = (method or "").upper()
    template = "/" + (route_template or path or "").strip("/")
    if route_template and route_template.endswith("/") \
            and len(route_template) > 1:
        template = route_template
    if (method, template) in ADMIN_ROUTE_TEMPLATES:
        return "admin"
    if template in ("/search", "/skills/search"):
        return "search"
    if template in ("/memories/export",
                    "/group-chats/{chat_id}/final/export"):
        return "export"
    if template in ("/memories/import", "/dispatch/import-history"):
        return "import"
    if template in ("/events", "/events/stream"):
        return "sse.subscribe"
    if template == "/audit" or template.startswith("/audit/") \
            or template == "/ops/audit" \
            or template.startswith("/ops/audit/"):
        return "audit.read"
    if template == "/files" or template.startswith("/files/") \
            or template == "/group-chats/{chat_id}/files":
        return "files.read" if method in ("GET", "HEAD") else "files.write"
    if template.startswith("/secrets") \
            or template.startswith("/agent/secrets"):
        return "secrets.read" if method in ("GET", "HEAD") else "secrets.write"
    if template.startswith("/oauth"):
        return "oauth.unbind" if method == "DELETE" else "oauth.bind"
    if template in ("/tasks/batch-delete",
                    "/group-chats/{chat_id}/delete"):
        return "delete"
    if method in ("GET", "HEAD"):
        if template in READ_STATIC_GET_TEMPLATES:
            return "read"
        last = template.rsplit("/", 1)[-1]
        # Collection / aggregate / count surface: list. Single
        # object ({param} last): read.
        return "read" if last.startswith("{") else "list"
    if method == "DELETE":
        return "delete"
    return "write"


def check_agent_scope(auth: dict, method: str, path: str,
                      route_template=None) -> None:
    """Over-scope agent-key call is 403. Tenant/operator keys are not
    scope-checked here; legacy agent keys (scopes=None) are checked
    against DEFAULT_AGENT_SCOPES, never waved through."""
    if not auth or auth.get("auth_kind") != "agent":
        return
    scopes = auth.get("scopes")
    if scopes is None:
        scopes = DEFAULT_AGENT_SCOPES
    ctx = TenantContext(
        tenant_id=auth["tenant_id"], agent_id=auth.get("agent_id"),
        scopes=scopes)
    require_scope(ctx, required_scope(method, path, route_template))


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
# "METHOD /path" entries. An entry path may be a route template
# ("/tasks/{task_id}") matching every parameterised instance, or a
# raw exact path (kept compatible); method case and a trailing slash
# are normalised on both sides. One endpoint can be closed on leak
# without stopping the Hub; other endpoints keep serving.
DISABLED_ROUTES_ENV = "OCTOPUS_DISABLED_ROUTES"

_TEMPLATE_PARAM_RE = re.compile(r"\{[^}/]+(?::(path))?\}")


def _normalise_route_path(path: str) -> str:
    path = "/" + (path or "").strip().strip("/")
    return path


def _template_regex(template: str) -> re.Pattern:
    parts, pos = [], 0
    for match in _TEMPLATE_PARAM_RE.finditer(template):
        parts.append(re.escape(template[pos:match.start()]))
        parts.append(r".+" if match.group(1) else r"[^/]+")
        pos = match.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("^" + "".join(parts) + "$")


def route_disabled(method: str, path: str) -> bool:
    raw = os.environ.get(DISABLED_ROUTES_ENV, "")
    if not raw.strip():
        return False
    method = (method or "").upper()
    path = _normalise_route_path(path)
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        entry_method, _, entry_path = entry.partition(" ")
        if not entry_path.strip():
            continue  # malformed entry never matches (and never 500s)
        if entry_method.strip().upper() != method:
            continue
        template = _normalise_route_path(entry_path)
        if _template_regex(template).match(path):
            return True
    return False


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
    "entitlement_sync_state": "global Neon sync cursor/health, no tenant data",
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
    # 1b entitlement webhook: Neon-side push authenticated by its own
    # HMAC-SHA256 signature over the raw body (fail closed when the
    # secret is unset), like the other webhook routes above.
    ("POST", "/internal/entitlement/webhook"),
    # Billing webhook: authenticated by Stripe HMAC signature
    # (fail-closed when secret unset), no session/API-key auth.
    ("POST", "/billing/webhook/stripe"),
    ("GET", "/mcp"),
    ("POST", "/mcp"),
    # P2 (#q4hrx1) session routes authenticating by the session cookie
    # itself (identity._session_auth / validate_session in-handler);
    # POST /auth/session and /exchange carry require_tenant_auth
    # Depends and are deliberately not listed here.
    ("GET", "/auth/session"),
    ("DELETE", "/auth/session"),
    ("POST", "/auth/session/rotate"),
    # P1 (#szsi4m) CSP violation reports: browsers POST unauthenticated
    # by design; body capped, field-whitelist sanitized, rate limited,
    # aggregate counters only, never triggers actions.
    ("POST", "/csp-report"),
    # P3 (#b3lnso) provider OAuth callback: public by necessity
    # (the provider redirects the browser here), authenticated by
    # its own one-time 256-bit state hash atomically consumed +
    # interim session-cookie binding + admin recheck at callback
    # time (oauth_hub.callback / admin_still_valid), so it carries
    # no auth dependency. Start/paste/refresh/disconnect/bindings
    # carry require_tenant_auth Depends and are not listed.
    ("GET", "/oauth/{provider}/callback"),
})
