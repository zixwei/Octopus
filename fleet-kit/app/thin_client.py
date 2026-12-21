"""P7 thin-client boundary: version/sync gates + import manifest (#x892lb).

Design: cloud-slimming v2-v2.5, P7. The cloud Hub is the only sync
endpoint; an old embedded-Hub client must not write into it. Two
server-side gates, both fail-closed with HTTP 426 (Upgrade Required):

* ``X-Octopus-Client-Version`` -- strict three-part decimal semver
  (no ``v`` prefix, sign, spaces, suffix, or leading zeros; each part
  <= 2147483647), numerically >= 0.1.90.
* ``X-Octopus-Sync-Protocol`` -- strict decimal integer >= 2.

The gates apply to *sync writes* only, defined by route, never by a
client declaration alone: ``POST /import``, ``/sync`` and ``/sync/*``
writes, the existing shared-context sync write, and any write that
carries ``X-Octopus-Sync-Kind`` (one of the four legacy sync kinds).
Omitting the kind header never exempts a gated route. Ordinary agent
API writes and read-only ``GET /health`` are not gated.

``POST /import`` accepts one export package from a retired embedded
Hub: a manifest plus payload covering exactly seven categories
(tasks, messages, files, memory, audit, scheduled_tasks, connectors),
each with schema_version, count and sha256 over the canonical JSON
encoding of its item array. Count or checksum mismatch aborts before
any row is written. Re-importing the same package (tenant +
package_sha256) is idempotent. Imported agents are created Pending
(non-Active, awaiting re-redeem); their old keys/connect codes are
never stored. Scheduled tasks land disabled, connectors as
reference-only (plaintext secrets in the package are rejected), and
original audit hashes are preserved verbatim in the ID mapping.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

MIN_CLIENT_VERSION = (0, 1, 90)
MIN_CLIENT_VERSION_STR = "0.1.90"
MIN_SYNC_PROTOCOL = 2
MAX_VERSION_PART = 2147483647

CLIENT_VERSION_HEADER = "x-octopus-client-version"
SYNC_PROTOCOL_HEADER = "x-octopus-sync-protocol"
SYNC_KIND_HEADER = "x-octopus-sync-kind"

# The four legacy (pre-thin-client) sync kinds, design v2.4 P7-1.
SYNC_KINDS = frozenset({
    "connector_cloud_sync",
    "fleet_json_writeback",
    "embedded_hub_agent_direct_write",
    "local_board_dual_write",
})

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

CATEGORIES = (
    "tasks", "messages", "files", "memory", "audit",
    "scheduled_tasks", "connectors",
)
SUPPORTED_CATEGORY_SCHEMA = 1

_SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
_PROTOCOL_RE = re.compile(r"(0|[1-9][0-9]*)\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")

# Plaintext-secret field names that must never appear (with a value)
# anywhere in an import package. References (ids/names) are fine.
_FORBIDDEN_SECRET_KEYS = frozenset({
    "secret", "client_secret", "api_key", "access_token",
    "refresh_token", "password", "private_key", "agent_key",
    "connect_code", "token",
})


class ThinClientError(ValueError):
    """Validation failure; ``code`` is the stable machine-readable code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def parse_client_version(raw):
    """Strict semver -> tuple, or None for any malformed shape.

    Exactly three decimal parts, no leading ``v``/sign/space/suffix,
    no leading zeros, each part <= 2147483647. Never truncates,
    wraps, or guesses (design v2.5 P7-1).
    """
    if not isinstance(raw, str):
        return None
    match = _SEMVER_RE.fullmatch(raw)
    if not match:
        return None
    parts = tuple(int(p) for p in match.groups())
    if any(p > MAX_VERSION_PART for p in parts):
        return None
    return parts


def parse_sync_protocol(raw):
    """Strict decimal protocol integer, or None when malformed."""
    if not isinstance(raw, str):
        return None
    match = _PROTOCOL_RE.fullmatch(raw)
    if not match:
        return None
    value = int(match.group(1))
    if value > MAX_VERSION_PART:
        return None
    return value


def is_sync_write(method: str, path: str, headers: dict) -> bool:
    """Route-defined sync write (see module docstring)."""
    if (method or "").upper() not in WRITE_METHODS:
        return False
    clean = (path or "/").rstrip("/") or "/"
    if clean == "/import" or clean == "/sync" or clean.startswith("/sync/"):
        return True
    if clean.endswith("/shared-context/sync"):
        return True
    # A declared legacy sync kind gates any write; an invalid kind
    # value also gates (and is then rejected), never exempts.
    return SYNC_KIND_HEADER in headers


def gate_failure(method: str, path: str, headers: dict):
    """None when the request may proceed, else (status, body dict)."""
    if not is_sync_write(method, path, headers):
        return None
    kind = headers.get(SYNC_KIND_HEADER)
    if kind is not None and kind not in SYNC_KINDS:
        return 426, _upgrade_body("unknown_sync_kind")
    version = parse_client_version(headers.get(CLIENT_VERSION_HEADER))
    if version is None or version < MIN_CLIENT_VERSION:
        return 426, _upgrade_body("client_version_too_old")
    protocol = parse_sync_protocol(headers.get(SYNC_PROTOCOL_HEADER))
    if protocol is None or protocol < MIN_SYNC_PROTOCOL:
        return 426, _upgrade_body("sync_protocol_too_old")
    return None


def _upgrade_body(code: str) -> dict:
    return {
        "detail": code,
        "error": "upgrade_required",
        "min_client_version": MIN_CLIENT_VERSION_STR,
        "min_sync_protocol": MIN_SYNC_PROTOCOL,
        "message": (
            "This client is too old to sync with the cloud Hub. "
            f"Upgrade to Octopus {MIN_CLIENT_VERSION_STR} or newer."
        ),
    }


class ThinClientGateMiddleware:
    """Pure-ASGI gate; runs before routing/auth so an old client gets
    426 (not 401/404) on every sync write, whatever its credentials."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            headers = {}
            for name, value in scope.get("headers") or []:
                headers[name.decode("latin-1").lower()] = value.decode("latin-1")
            failure = gate_failure(
                scope.get("method") or "", scope.get("path") or "/", headers)
            if failure is not None:
                status, body = failure
                raw = json.dumps(body).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": status,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(raw)).encode("ascii")),
                    ],
                })
                await send({"type": "http.response.body", "body": raw})
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------- import

def canonical_json(value) -> bytes:
    """The one canonical encoding package checksums are defined over:
    sorted keys, compact separators, UTF-8, floats rejected (their
    JSON spelling is not portable enough to checksum)."""
    _reject_floats(value)
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def _reject_floats(value):
    if isinstance(value, float):
        raise ThinClientError("float_not_allowed")
    if isinstance(value, dict):
        for item in value.values():
            _reject_floats(item)
    elif isinstance(value, list):
        for item in value:
            _reject_floats(item)


def category_sha256(items) -> str:
    return hashlib.sha256(canonical_json(items)).hexdigest()


def package_sha256(categories: dict, agents: list) -> str:
    return hashlib.sha256(canonical_json(
        {"agents": agents, "categories": categories})).hexdigest()


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _scan_for_secrets(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if (isinstance(key, str)
                    and key.lower() in _FORBIDDEN_SECRET_KEYS
                    and item not in (None, "")):
                raise ThinClientError("plaintext_secret_in_package")
            _scan_for_secrets(item)
    elif isinstance(value, list):
        for item in value:
            _scan_for_secrets(item)


def validate_package(body, *, tenant_id: str, reserved_agent_ids=()):
    """Validate manifest + payload; return the normalized package.

    Raises ThinClientError before anything is written: missing/extra
    category, bad schema_version, count mismatch, and checksum
    mismatch each abort the whole import (no half import).
    """
    if not isinstance(body, dict) or set(body) - {"manifest", "payload"}:
        raise ThinClientError("bad_package_shape")
    manifest = body.get("manifest")
    payload = body.get("payload")
    if not isinstance(manifest, dict) or not isinstance(payload, dict):
        raise ThinClientError("bad_package_shape")
    if set(manifest) - {"package_sha256", "categories", "source_tenant_id",
                        "generated_at"}:
        raise ThinClientError("bad_manifest_shape")
    if set(payload) - {"categories", "agents"}:
        raise ThinClientError("bad_payload_shape")
    source_tenant = manifest.get("source_tenant_id")
    if source_tenant is not None and source_tenant != tenant_id:
        # Import package tenant must match the authenticated tenant;
        # tenant identity comes from auth, never from the package.
        raise ThinClientError("tenant_mismatch")

    manifest_categories = manifest.get("categories")
    payload_categories = payload.get("categories")
    if not isinstance(manifest_categories, dict) \
            or not isinstance(payload_categories, dict):
        raise ThinClientError("bad_package_shape")
    if set(manifest_categories) != set(CATEGORIES) \
            or set(payload_categories) != set(CATEGORIES):
        raise ThinClientError("category_set_mismatch")

    agents = payload.get("agents", [])
    if not isinstance(agents, list):
        raise ThinClientError("bad_agents_shape")
    _scan_for_secrets(payload)

    counts = {}
    for category in CATEGORIES:
        entry = manifest_categories[category]
        items = payload_categories[category]
        if not isinstance(entry, dict) \
                or set(entry) != {"schema_version", "count", "sha256"}:
            raise ThinClientError(f"bad_manifest_entry:{category}")
        if not _is_int(entry["schema_version"]) \
                or entry["schema_version"] != SUPPORTED_CATEGORY_SCHEMA:
            raise ThinClientError(f"bad_schema_version:{category}")
        if not _is_int(entry["count"]) or entry["count"] < 0:
            raise ThinClientError(f"bad_count:{category}")
        if not isinstance(entry["sha256"], str) \
                or not _SHA256_RE.fullmatch(entry["sha256"]):
            raise ThinClientError(f"bad_sha256:{category}")
        if not isinstance(items, list):
            raise ThinClientError(f"bad_items:{category}")
        if len(items) != entry["count"]:
            raise ThinClientError(f"count_mismatch:{category}")
        if category_sha256(items) != entry["sha256"]:
            raise ThinClientError(f"sha256_mismatch:{category}")
        for item in items:
            _validate_item(category, item)
        counts[category] = len(items)

    declared_package = manifest.get("package_sha256")
    if not isinstance(declared_package, str) \
            or not _SHA256_RE.fullmatch(declared_package):
        raise ThinClientError("bad_package_sha256")
    if package_sha256(payload_categories, agents) != declared_package:
        raise ThinClientError("package_sha256_mismatch")

    normalized_agents = [_validate_agent(a, reserved_agent_ids) for a in agents]
    return {
        "package_sha256": declared_package,
        "categories": payload_categories,
        "agents": normalized_agents,
        "counts": counts,
    }


def _validate_item(category: str, item):
    if not isinstance(item, dict):
        raise ThinClientError(f"bad_item:{category}")
    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id or len(item_id) > 256:
        raise ThinClientError(f"bad_item_id:{category}")
    if category == "files":
        digest = item.get("sha256")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ThinClientError("bad_file_sha256")
    if category == "audit":
        digest = item.get("hash")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ThinClientError("bad_audit_hash")
    if category == "memory":
        updated = item.get("updated_at")
        if updated is not None and not isinstance(updated, str):
            raise ThinClientError("bad_memory_updated_at")


def _validate_agent(agent, reserved_agent_ids):
    if not isinstance(agent, dict):
        raise ThinClientError("bad_agent_shape")
    agent_id = agent.get("agent_id")
    name = agent.get("name")
    if not isinstance(agent_id, str) or not agent_id.strip() \
            or len(agent_id) > 128:
        raise ThinClientError("bad_agent_id")
    if agent_id.strip().lower() in {r.lower() for r in reserved_agent_ids}:
        raise ThinClientError("reserved_agent_id")
    if not isinstance(name, str) or not name.strip() or len(name) > 256:
        raise ThinClientError("bad_agent_name")
    endpoint = agent.get("endpoint", "")
    if not isinstance(endpoint, str) or len(endpoint) > 512:
        raise ThinClientError("bad_agent_endpoint")
    capabilities = agent.get("capabilities", [])
    if not isinstance(capabilities, list) or len(capabilities) > 32 \
            or any(not isinstance(c, str) or not c or len(c) > 64
                   for c in capabilities):
        raise ThinClientError("bad_agent_capabilities")
    # Deliberately drop status/keys/connect codes: an imported agent
    # is always Pending (non-Active) awaiting re-redeem, and old
    # credentials never land in the cloud Hub.
    return {
        "agent_id": agent_id.strip(),
        "name": name.strip(),
        "endpoint": endpoint,
        "capabilities": list(dict.fromkeys(c.strip() for c in capabilities)),
    }


_DDL = (
    """CREATE TABLE IF NOT EXISTS thin_imports (
        tenant_id TEXT NOT NULL,
        package_sha256 TEXT NOT NULL,
        counts_json TEXT NOT NULL,
        status TEXT NOT NULL,
        audit_recorded INTEGER NOT NULL DEFAULT 0,
        imported_at TEXT NOT NULL,
        PRIMARY KEY (tenant_id, package_sha256)
    )""",
    """CREATE TABLE IF NOT EXISTS thin_import_items (
        tenant_id TEXT NOT NULL,
        package_sha256 TEXT NOT NULL,
        category TEXT NOT NULL,
        seq INTEGER NOT NULL,
        original_id TEXT NOT NULL,
        local_id TEXT NOT NULL,
        item_sha256 TEXT NOT NULL,
        status TEXT NOT NULL,
        PRIMARY KEY (tenant_id, package_sha256, category, seq)
    )""",
)


def ensure_tables(conn):
    for statement in _DDL:
        conn.execute(statement)


def _local_id(tenant_id, package_digest, category, item, seen_names):
    """Per-category ID mapping / conflict policy (design v2.4 P7-2)."""
    original_id = item["id"]
    if category == "tasks":
        # New UUID + mapping table; conflicts resolve cloud-first.
        return str(uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"octopus-import:{tenant_id}:{package_digest}:{original_id}")), "imported"
    if category == "messages":
        # source_id + body_hash dedupe-append; never overwrite.
        body_hash = item.get("body_hash")
        if not isinstance(body_hash, str) or not _SHA256_RE.fullmatch(body_hash):
            body_hash = hashlib.sha256(canonical_json(item)).hexdigest()
        return hashlib.sha256(
            f"{original_id}:{body_hash}".encode("utf-8")).hexdigest(), "appended"
    if category == "files":
        # sha256 dedupe; same name, different content -> new version,
        # the old version row is kept.
        name = item.get("name")
        status = "imported"
        if isinstance(name, str) and name in seen_names \
                and seen_names[name] != item["sha256"]:
            status = "new_version"
        if isinstance(name, str):
            seen_names.setdefault(name, item["sha256"])
        return item["sha256"], status
    if category == "memory":
        return original_id, "imported"
    if category == "audit":
        # Original hash chain preserved verbatim, never recomputed.
        return item["hash"], "preserved"
    if category == "scheduled_tasks":
        # Imported disabled; a human enables them.
        return original_id, "disabled"
    if category == "connectors":
        # Reference only; secrets are rejected in validation and the
        # connector must be re-authorized in the cloud.
        return original_id, "reference_only"
    raise ThinClientError(f"unknown_category:{category}")


def _memory_statuses(items):
    """Same id + same updated_at + different content -> manual, both
    versions kept; a strictly newer updated_at wins."""
    by_id = {}
    for index, item in enumerate(items):
        by_id.setdefault(item["id"], []).append(index)
    statuses = {}
    for indexes in by_id.values():
        if len(indexes) == 1:
            statuses[indexes[0]] = "imported"
            continue
        stamps = [items[i].get("updated_at") or "" for i in indexes]
        newest = max(stamps)
        winners = [i for i in indexes
                   if (items[i].get("updated_at") or "") == newest]
        digests = {hashlib.sha256(canonical_json(items[i])).hexdigest()
                   for i in winners}
        for i in indexes:
            if i in winners and len(digests) > 1:
                statuses[i] = "manual_conflict"
            elif i in winners:
                statuses[i] = "imported"
            else:
                statuses[i] = "superseded"
    return statuses


def import_package(conn, *, tenant_id: str, package: dict, now_iso: str):
    """Persist a validated package in the caller's transaction.

    Idempotent on (tenant_id, package_sha256): a second import of the
    same package returns the stored counts/mapping and writes nothing.
    Agents are inserted Pending in the same transaction; an agent id
    that already exists is left untouched (cloud wins) and reported
    as ``existing`` without revealing which tenant owns it.
    """
    ensure_tables(conn)
    digest = package["package_sha256"]
    row = conn.execute(
        "SELECT counts_json, audit_recorded FROM thin_imports "
        "WHERE tenant_id = ? AND package_sha256 = ?",
        (tenant_id, digest)).fetchone()
    if row is not None:
        return {
            "status": "already_imported",
            "package_sha256": digest,
            "counts": json.loads(row[0]),
            "id_mapping": _stored_mapping(conn, tenant_id, digest),
            "agents": _stored_agents(conn, tenant_id, digest),
            "needs_audit": not bool(row[1]),
        }

    mapping = {}
    seen_file_names = {}
    for category in CATEGORIES:
        items = package["categories"][category]
        memory_statuses = _memory_statuses(items) if category == "memory" else {}
        entries = []
        for seq, item in enumerate(items):
            local_id, status = _local_id(
                tenant_id, digest, category, item, seen_file_names)
            if category == "memory":
                status = memory_statuses[seq]
            item_digest = hashlib.sha256(canonical_json(item)).hexdigest()
            conn.execute(
                "INSERT INTO thin_import_items (tenant_id, package_sha256,"
                " category, seq, original_id, local_id, item_sha256, status)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tenant_id, digest, category, seq, item["id"], local_id,
                 item_digest, status))
            entries.append({
                "original_id": item["id"], "local_id": local_id,
                "status": status})
        mapping[category] = entries

    agent_results = []
    for agent in package["agents"]:
        existing = conn.execute(
            "SELECT tenant_id, status FROM agents WHERE agent_id = ?",
            (agent["agent_id"],)).fetchone()
        if existing is not None:
            status = "existing"
            agent_status = existing[1] if existing[0] == tenant_id else None
        else:
            conn.execute(
                "INSERT INTO agents (agent_id, tenant_id, name, endpoint,"
                " capabilities, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'Pending', ?)",
                (agent["agent_id"], tenant_id, agent["name"],
                 agent["endpoint"], json.dumps(agent["capabilities"]),
                 now_iso))
            status = "imported_pending"
            agent_status = "Pending"
        agent_results.append({
            "agent_id": agent["agent_id"], "status": status,
            "agent_status": agent_status})
        conn.execute(
            "INSERT INTO thin_import_items (tenant_id, package_sha256,"
            " category, seq, original_id, local_id, item_sha256, status)"
            " VALUES (?, ?, 'agents', ?, ?, ?, ?, ?)",
            (tenant_id, digest, len(agent_results) - 1, agent["agent_id"],
             agent["agent_id"],
             hashlib.sha256(canonical_json(agent)).hexdigest(), status))

    conn.execute(
        "INSERT INTO thin_imports (tenant_id, package_sha256, counts_json,"
        " status, audit_recorded, imported_at) VALUES (?, ?, ?, 'imported', 0, ?)",
        (tenant_id, digest, json.dumps(package["counts"], sort_keys=True),
         now_iso))
    return {
        "status": "imported",
        "package_sha256": digest,
        "counts": package["counts"],
        "id_mapping": mapping,
        "agents": agent_results,
        "needs_audit": True,
    }


def _stored_mapping(conn, tenant_id, digest):
    mapping = {category: [] for category in CATEGORIES}
    for category, original_id, local_id, status in conn.execute(
            "SELECT category, original_id, local_id, status"
            " FROM thin_import_items WHERE tenant_id = ?"
            " AND package_sha256 = ? AND category != 'agents'"
            " ORDER BY category, seq", (tenant_id, digest)):
        mapping[category].append({
            "original_id": original_id, "local_id": local_id,
            "status": status})
    return mapping


def _stored_agents(conn, tenant_id, digest):
    out = []
    for agent_id, status in conn.execute(
            "SELECT original_id, status FROM thin_import_items"
            " WHERE tenant_id = ? AND package_sha256 = ?"
            " AND category = 'agents' ORDER BY seq", (tenant_id, digest)):
        row = conn.execute(
            "SELECT status FROM agents WHERE agent_id = ? AND tenant_id = ?",
            (agent_id, tenant_id)).fetchone()
        out.append({
            "agent_id": agent_id, "status": status,
            "agent_status": row[0] if row else None})
    return out


def mark_audit_recorded(conn, *, tenant_id: str, package_sha256: str):
    ensure_tables(conn)
    conn.execute(
        "UPDATE thin_imports SET audit_recorded = 1"
        " WHERE tenant_id = ? AND package_sha256 = ?",
        (tenant_id, package_sha256))
