"""#w7fptq message-envelope v1: hand-written validator (wuse PASS).

- Independent schema_version axis (stock without it = v0 legacy,
  read-only, never rewritten); protocol/protocol_version unchanged.
- Schema + registry live in docs/protocol/ (message-envelope-v1.*
  and event-type-registry.json), separate from the task envelope
  envelope.schema.json of #428.
- signature non-null in v1: reject + count, never pretend verified.
- payload <=64KB placeholder cap until stock p99 is measured.
- Write side strict (unknown top-level field = construction error);
  read side tolerant (unknown field/version counted, dead-letter
  counter, never silently dropped, never 500 on stock).
- payload must not carry secret originals; tenant/sender binding
  checked against the credential principal.
"""
from __future__ import annotations

import json
import re
import threading

SCHEMA_VERSION = 1
PAYLOAD_MAX_BYTES = 64 * 1024  # placeholder, measure stock p99
LEVELS = frozenset({"urgent", "normal", "notice"})
FIELDS = frozenset({
    "schema_version", "message_id", "event_id", "task_id",
    "context_id", "tenant_id", "sender_agent_id",
    "recipient_agent_id", "delegation_chain_id", "protocol",
    "protocol_version", "event_type", "created_at",
    "correlation_id", "idempotency_key", "payload_reference",
    "trace_id", "signature", "level", "payload",
})
REQUIRED = (
    "schema_version", "message_id", "event_id", "task_id",
    "tenant_id", "sender_agent_id", "recipient_agent_id",
    "protocol", "protocol_version", "event_type", "created_at",
    "correlation_id", "idempotency_key", "trace_id", "level",
    "payload",
)
# Stock inventory 2026-12-25 (grep build_envelope call sites).
# Dotted names are the v1 naming rule; legacy names stay registered
# so stock/new internal writes do not break, new events must be
# dotted and registered in docs/protocol/event-type-registry.json.
EVENT_TYPES = frozenset({
    "agent.reordered", "agent.status.changed", "agent.updated",
    "approval.decided", "approval.requested", "artifact.completed",
    "budget.limit.changed", "connector.registered",
    "connector.status.changed", "delivery.retry",
    "fleet.decision_needed", "fleet.wake", "group.collab.created",
    "group.context.updated", "group.created", "group.member.added",
    "group.member.removed", "group.message", "project.reordered",
    "stream.backpressure_disconnect", "system.notice",
    "task.a2a_push_received", "task.body", "task.created",
    "task.message", "task.relayed", "task.status.changed",
    "task.webhook_received",
    # legacy (pre-registry stock)
    "ack", "delivery_escalated", "delivery_replied",
    "delivery_reply_corrected", "delivery_retry",
    "delivery_undelivered", "dispatched", "github_event",
    "message", "reply", "returned", "task_handoff_saved",
    "wake_downgraded",
})
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_EVENT_RE = re.compile(r"^[a-z]+(\.[a-z_]+)+$")
_CREATED_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?"
    r"(Z|[+-]\d{2}:\d{2})$")
_SECRET_KEYS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "api_key",
    "apikey", "access_key", "private_key", "credential",
    "authorization", "cookie", "session_token", "refresh_token",
})

_counters_lock = threading.Lock()
COUNTERS = {"unknown_field": {}, "unknown_version": 0,
            "signature_rejected": 0, "dead_letter": 0,
            "legacy_v0_read": 0}


def _count(name, field=None):
    with _counters_lock:
        if field is not None:
            bucket = COUNTERS[name]
            key = str(field)[:64]
            if key in bucket or len(bucket) < 64:
                bucket[key] = bucket.get(key, 0) + 1
            else:
                bucket["other"] = bucket.get("other", 0) + 1
        else:
            COUNTERS[name] += 1


def counters_snapshot():
    with _counters_lock:
        return {"unknown_field": dict(COUNTERS["unknown_field"]),
                "unknown_version": COUNTERS["unknown_version"],
                "signature_rejected": COUNTERS["signature_rejected"],
                "dead_letter": COUNTERS["dead_letter"],
                "legacy_v0_read": COUNTERS["legacy_v0_read"]}


class EnvelopeError(ValueError):
    """error_code + field only; never echoes payload content."""

    def __init__(self, field, rule):
        super().__init__(f"envelope_invalid: {field}: {rule}")
        self.error_code = "envelope_invalid"
        self.field = field
        self.rule = rule


def _nonempty(value, field, max_len=128):
    if not isinstance(value, str) or not value.strip():
        raise EnvelopeError(field, "non-empty string required")
    if len(value) > max_len:
        raise EnvelopeError(field, f"length > {max_len}")
    if any(ord(c) < 0x20 for c in value):
        raise EnvelopeError(field, "control character")
    return value


def _scan_secret_keys(obj, depth=0):
    if depth > 8:
        return None
    if isinstance(obj, dict):
        for key, value in obj.items():
            if (isinstance(key, str)
                    and key.lower() in _SECRET_KEYS
                    and isinstance(value, str) and value):
                return key
            found = _scan_secret_keys(value, depth + 1)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj[:100]:
            found = _scan_secret_keys(item, depth + 1)
            if found:
                return found
    return None


def validate_envelope(env, *, write=True):
    """Strict v1 validation. Raises EnvelopeError(field, rule)."""
    if not isinstance(env, dict):
        raise EnvelopeError("envelope", "object required")
    unknown = set(env) - FIELDS
    if unknown:
        if write:
            raise EnvelopeError(sorted(unknown)[0], "unknown field")
        for field in sorted(unknown):
            _count("unknown_field", field)
    for field in REQUIRED:
        if field not in env:
            raise EnvelopeError(field, "required")
    version = env["schema_version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        _count("unknown_version")
        _count("dead_letter")
        raise EnvelopeError("schema_version", "must be 1")
    for field in ("message_id", "event_id"):
        if not isinstance(env[field], str) \
                or not _UUID_RE.match(env[field]):
            raise EnvelopeError(field, "lowercase UUID required")
    for field in ("task_id", "tenant_id", "sender_agent_id",
                  "recipient_agent_id", "correlation_id",
                  "trace_id", "protocol", "protocol_version"):
        _nonempty(env[field], field)
    event_type = _nonempty(env["event_type"], "event_type")
    if event_type not in EVENT_TYPES:
        raise EnvelopeError("event_type", "not registered")
    if not _CREATED_RE.match(str(env["created_at"])):
        raise EnvelopeError("created_at", "RFC3339 with timezone")
    _nonempty(env["idempotency_key"], "idempotency_key", 512)
    if env["level"] not in LEVELS:
        raise EnvelopeError("level", "urgent|normal|notice")
    if env.get("signature") is not None:
        _count("signature_rejected")
        _count("dead_letter")
        raise EnvelopeError("signature",
                            "v1 is unsigned; non-null rejected")
    for field in ("context_id", "delegation_chain_id",
                  "payload_reference"):
        value = env.get(field)
        if value is not None:
            _nonempty(value, field)
    payload = env["payload"]
    if not isinstance(payload, dict):
        raise EnvelopeError("payload", "object required")
    try:
        size = len(json.dumps(payload, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        raise EnvelopeError("payload", "not JSON serializable")
    if size > PAYLOAD_MAX_BYTES and not env.get("payload_reference"):
        raise EnvelopeError("payload",
                            "over 64KB placeholder cap; use reference")
    if env.get("payload_reference") and size > PAYLOAD_MAX_BYTES:
        raise EnvelopeError("payload",
                            "referenced payload must be summary only")
    secret_key = _scan_secret_keys(payload)
    if secret_key:
        raise EnvelopeError("payload",
                            f"secret original forbidden ({secret_key})")
    return env


def check_tenant_sender_binding(env, *, credential_tenant_id,
                                credential_agent_id):
    """Anti-forgery: envelope tenant/sender must equal credential."""
    if env.get("tenant_id") != credential_tenant_id:
        raise EnvelopeError("tenant_id", "credential tenant mismatch")
    if credential_agent_id is not None \
            and env.get("sender_agent_id") != credential_agent_id:
        raise EnvelopeError("sender_agent_id",
                            "credential agent mismatch")
    return env


def read_envelope(env):
    """Tolerant stock read: v0 (no schema_version) read-only,
    unknown fields counted, unknown version/signature dead-letter.
    Returns (env, status) where status is v1|v0|dead_letter.
    Never raises on stock shape."""
    if not isinstance(env, dict):
        _count("dead_letter")
        return env, "dead_letter"
    if "schema_version" not in env:
        _count("legacy_v0_read")
        for field in sorted(set(env) - FIELDS):
            _count("unknown_field", field)
        return env, "v0"
    try:
        validate_envelope(env, write=False)
        return env, "v1"
    except EnvelopeError:
        return env, "dead_letter"
