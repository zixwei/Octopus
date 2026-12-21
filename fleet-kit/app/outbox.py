"""Cloud-slimming Outbox/SSE payload + cursor validation (#ppdhtn).

Design: design-cloud-slimming-conforming-20261221.md v2.2-v2.5, Outbox
section. This module is the single normalization pipeline (G2) for the
new-format outbox payload: exact event_type enum, exact per-type field
whitelist, per-field format whitelist, schema_version {1} on write.
Legacy hub_events envelopes (pre-#ppdhtn, no event_id/schema_version)
are NOT new-format payloads and are never validated or skipped here;
see is_new_format_envelope for the discriminator.
"""
import re
import uuid
from datetime import datetime

SCHEMA_VERSIONS = frozenset({1})
MAX_SEQ = 2**63 - 1
HEARTBEAT_INTERVAL_SECONDS = 15
SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}
COUNTS_KEYS = frozenset({
    "tasks", "messages", "files", "memory", "audit",
    "scheduled_tasks", "connectors",
})
COMMON_FIELDS = frozenset({
    "event_id", "tenant_id", "seq", "schema_version", "occurred_at",
    "actor_id", "subject_id", "subject_type",
})
EXTRA_FIELDS = {
    "task.created": frozenset({"status", "assignee_id", "title_hash"}),
    "task.updated": frozenset({"status", "assignee_id", "title_hash"}),
    "task.deleted": frozenset({"status", "assignee_id", "title_hash"}),
    "message.created": frozenset({"group_id", "sender_id", "body_hash"}),
    "approval.decided": frozenset({"decision", "operation"}),
    "session.revoked": frozenset({"session_id_hash", "reason"}),
    "agent.connected": frozenset({"agent_id", "state"}),
    "agent.disconnected": frozenset({"agent_id", "state"}),
    "oauth.bound": frozenset({"provider", "account_id"}),
    "oauth.unbound": frozenset({"provider", "account_id"}),
    "import.completed": frozenset({"package_sha256", "counts"}),
    "system.notice": frozenset({"code"}),
}
EVENT_TYPES = frozenset(EXTRA_FIELDS)
SUBJECT_TYPES = frozenset({
    "task", "message", "approval", "session", "agent", "oauth",
    "import", "system",
})
STATUS = frozenset({
    "pending", "in_progress", "in_review", "blocked", "done", "cancelled",
})
DECISIONS = frozenset({"granted", "denied"})
REASONS = frozenset({"logout", "revoked", "expired", "emergency_stop", "epoch"})
STATES = frozenset({"active", "suspended", "disconnected", "revoked"})
PROVIDERS = frozenset({"notion", "google"})

_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_OPERATION = re.compile(r"^[a-z]+(\.[a-z_]+)+$")
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_AFTER_SEQ = re.compile(r"^(0|[1-9][0-9]*)$")
_OCCURRED = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class OutboxValidationError(ValueError):
    pass


def _fail(field, why):
    raise OutboxValidationError(f"{field}: {why}")


def _is_id(value):
    if not isinstance(value, str) or not value:
        return False
    if len(value) <= 32 and _SLUG.match(value):
        return True
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def _check_id(payload, field, nullable=False):
    value = payload[field]
    if value is None and nullable:
        return
    if not _is_id(value):
        _fail(field, "must be slug 1-32 or canonical UUID")


def _check_enum(payload, field, allowed):
    if payload[field] not in allowed:
        _fail(field, f"must be one of {sorted(allowed)}")


def _check_sha256(payload, field):
    value = payload[field]
    if not isinstance(value, str) or not _SHA256.match(value):
        _fail(field, "must be sha256 lowercase hex 64")


def validate_payload(event_type, payload):
    """Exact whitelist + format validation. Returns payload unchanged.
    Raises OutboxValidationError on any deviation; nothing is coerced."""
    if event_type not in EVENT_TYPES:
        _fail("event_type", "not in registered enum")
    if not isinstance(payload, dict):
        _fail("payload", "must be an object")
    allowed = COMMON_FIELDS | EXTRA_FIELDS[event_type]
    keys = set(payload)
    if keys != allowed:
        _fail("payload",
              f"fields must be exactly {sorted(allowed)}; "
              f"missing={sorted(allowed - keys)} extra={sorted(keys - allowed)}")
    # schema_version: bool is an int subclass, reject explicitly.
    sv = payload["schema_version"]
    if isinstance(sv, bool) or not isinstance(sv, int) or sv not in SCHEMA_VERSIONS:
        _fail("schema_version", "must be integer in {1}")
    eid = payload["event_id"]
    if not isinstance(eid, str) or len(eid) != 36 or eid != eid.lower():
        _fail("event_id", "must be UUIDv4 lowercase 36 chars")
    try:
        parsed = uuid.UUID(eid)
    except ValueError:
        _fail("event_id", "must be UUIDv4 lowercase 36 chars")
    if parsed.version != 4 or str(parsed) != eid:
        _fail("event_id", "must be UUIDv4 lowercase 36 chars")
    _check_id(payload, "tenant_id")
    seq = payload["seq"]
    if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= MAX_SEQ:
        _fail("seq", "must be integer 1..2^63-1")
    occurred = payload["occurred_at"]
    if not isinstance(occurred, str) or not _OCCURRED.match(occurred):
        _fail("occurred_at", "must be RFC3339 UTC second precision")
    try:
        datetime.strptime(occurred, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        _fail("occurred_at", "must be a real UTC timestamp")
    _check_id(payload, "actor_id", nullable=True)
    _check_id(payload, "subject_id")
    _check_enum(payload, "subject_type", SUBJECT_TYPES)

    if event_type.startswith("task."):
        _check_enum(payload, "status", STATUS)
        _check_id(payload, "assignee_id")
        _check_sha256(payload, "title_hash")
    elif event_type == "message.created":
        _check_id(payload, "group_id")
        _check_id(payload, "sender_id")
        _check_sha256(payload, "body_hash")
    elif event_type == "approval.decided":
        _check_enum(payload, "decision", DECISIONS)
        op = payload["operation"]
        if not isinstance(op, str) or len(op) > 64 or not _OPERATION.match(op):
            _fail("operation", "must match ^[a-z]+(\\.[a-z_]+)+$ <=64")
    elif event_type == "session.revoked":
        _check_sha256(payload, "session_id_hash")
        _check_enum(payload, "reason", REASONS)
    elif event_type.startswith("agent."):
        _check_id(payload, "agent_id")
        _check_enum(payload, "state", STATES)
    elif event_type.startswith("oauth."):
        _check_enum(payload, "provider", PROVIDERS)
        _check_id(payload, "account_id")
    elif event_type == "import.completed":
        _check_sha256(payload, "package_sha256")
        counts = payload["counts"]
        if not isinstance(counts, dict) or set(counts) != COUNTS_KEYS:
            _fail("counts", f"keys must be exactly {sorted(COUNTS_KEYS)}")
        for k, v in counts.items():
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                _fail(f"counts.{k}", "must be integer >=0")
    elif event_type == "system.notice":
        code = payload["code"]
        if not isinstance(code, str) or not _CODE.match(code):
            _fail("code", "must match ^[A-Z][A-Z0-9_]{2,63}$")
    return payload


def parse_after_seq(raw):
    """Strict decimal 0..2^63-1, no sign/space/leading zeros. None->None."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    if isinstance(raw, int):
        if 0 <= raw <= MAX_SEQ:
            return raw
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    if not isinstance(raw, str) or not _AFTER_SEQ.match(raw):
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    # B-500: legal max 2^63-1 is 19 digits and leading zeros are already
    # rejected above, so any longer digit string is out of range. Bound
    # the length before int(): >4300 digits raises ValueError from the
    # int-string conversion limit, which must surface as a 400 here,
    # never a 500. The try/except is defense in depth at the same
    # single normalization point (all cursor entrances share this).
    if len(raw) > 19:
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    try:
        value = int(raw)
    except ValueError:
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    if value > MAX_SEQ:
        _fail("after_seq", "must be decimal integer 0..2^63-1")
    return value


def resolve_cursor(after_seq=None, last_event_id=None, since=None):
    """Priority: explicit after_seq > Last-Event-ID > legacy since >
    snapshot (None = no replay, live only). All validated strictly."""
    if after_seq is not None:
        return parse_after_seq(after_seq)
    if last_event_id is not None:
        return parse_after_seq(last_event_id)
    if since is not None:
        return parse_after_seq(since)
    return None


def cursor_needs_resync(after_seq, min_available_seq, latest_seq):
    """True when after_seq is older than the retention window or ahead
    of everything allocated (future): caller must emit resync_required,
    never silently skip. after_seq=0 = from beginning, never too old."""
    if after_seq is None:
        return False
    if latest_seq is not None and after_seq > latest_seq:
        return True
    if (after_seq != 0 and min_available_seq is not None
            and after_seq < min_available_seq - 1):
        return True
    return False


def is_new_format_envelope(envelope):
    """Discriminator: new-format payloads carry the common-field set
    (occurred_at/subject_id/subject_type) or an explicit schema_version.
    Legacy build_envelope rows carry event_id too, but none of those,
    and keep flowing unchanged."""
    return isinstance(envelope, dict) and (
        "schema_version" in envelope
        or {"occurred_at", "subject_id", "subject_type"} <= set(envelope))


def envelope_version_known(envelope):
    """Read-side: legacy rows pass; new-format rows pass only with a
    registered integer schema_version. 0/-1/non-int/missing -> skip."""
    if not is_new_format_envelope(envelope):
        return True
    sv = envelope.get("schema_version")
    return (not isinstance(sv, bool) and isinstance(sv, int)
            and sv in SCHEMA_VERSIONS)


def insert_validated_event(conn, *, tenant_id, task_id, event_type, payload):
    """Validate, then write in the caller's transaction (same txn as the
    business write). Stored seq is corrected to the allocated tenant_seq
    in the same transaction, so payload seq can never disagree with the
    client cursor. Validation failure raises before any row is written."""
    validate_payload(event_type, payload)
    if payload["tenant_id"] != tenant_id:
        _fail("tenant_id", "payload tenant must match authenticated tenant")
    from app import storage as db
    import json as _json
    envelope = dict(payload)
    envelope["idempotency_key"] = payload["event_id"]
    envelope["created_at"] = payload["occurred_at"]
    tenant_seq = db.insert_hub_event(
        conn, tenant_id=tenant_id, task_id=task_id,
        event_type=event_type, envelope=envelope)
    if tenant_seq != payload["seq"]:
        envelope["seq"] = tenant_seq
        conn.execute(
            "UPDATE hub_events SET envelope_json = ? "
            "WHERE tenant_id = ? AND tenant_seq = ?",
            (_json.dumps(envelope), tenant_id, tenant_seq))
    return tenant_seq
