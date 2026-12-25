"""#w7fptq message-envelope v1: hand-written validator (wuse PASS).

- Independent schema_version axis (stock without it = v0 legacy,
  read-only, never rewritten); protocol/protocol_version unchanged.
- Schema + registry live in docs/protocol/ (message-envelope-v1.*
  and event-type-registry.json), separate from the task envelope
  envelope.schema.json of #428. Schema and validator are aligned
  field-by-field; the sync test asserts clause equality.
- signature non-null in v1: reject + count, never pretend verified.
- payload 64KB is a SOFT cap placeholder (B1): over-cap payloads
  are accepted intact and counted with size buckets so stock p99
  can be measured before any hard lock; legitimate large
  task.body/group.message text is never broken or truncated.
- Write side strict (unknown top-level field = construction error;
  unknown well-formed event_type counted, malformed rejected --
  stock client/group types are not whack-a-mole registered);
  read side tolerant (unknown field/version counted, dead-letter
  counted exactly once per dead letter, never raises, v0 only for
  stock-shaped envelopes).
- payload must not carry secret originals (normalized-key scan,
  full depth/list, fail-closed beyond scan bounds); tenant/sender
  binding checked against the credential principal, fail-closed.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime

SCHEMA_VERSION = 1
PAYLOAD_SOFT_CAP_BYTES = 64 * 1024  # placeholder, measure stock p99
PAYLOAD_MAX_BYTES = PAYLOAD_SOFT_CAP_BYTES  # legacy alias, soft only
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
# Stock-shaped v0: these fields with plausible types must be present;
# a garbage dict without schema_version is a dead letter, not v0.
STOCK_REQUIRED = (
    "message_id", "event_id", "task_id", "tenant_id",
    "sender_agent_id", "recipient_agent_id", "event_type",
    "created_at", "payload",
)
# Known inventory 2026-12-25 (grep build_envelope call sites).
# Unknown well-formed types are counted, not rejected (B6 root
# cause: stock client/group types broke under registry-only
# rejection); new system events register here before use.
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
# Clause constants shared with the JSON schema (B5 sync test).
UUID_PATTERN = (r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                r"[0-9a-f]{4}-[0-9a-f]{12}$")
CREATED_AT_PATTERN = (r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
                      r"(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
# Stock contract: event_type is a nonempty client string (colon
# delimiters and surrogate-degraded forms included); known types
# are registered, unknown counted, only blank/control/overlong
# rejected.
STRING_PATTERN = r"^(?=.*\S)[^\u0000-\u001f\u007f]+$"
EVENT_TYPE_PATTERN = STRING_PATTERN
_UUID_RE = re.compile(UUID_PATTERN)
_EVENT_RE = re.compile(EVENT_TYPE_PATTERN)
_CREATED_RE = re.compile(CREATED_AT_PATTERN)
# Secret-key normalization (B2): split camel/underscore/hyphen/case
# into parts once; a key is secret when any part is a stem or a
# consecutive-part join is a compound. tokenizer/secretary (single
# part, not a stem) stay clean.
_SECRET_PARTS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "credential",
    "credentials", "authorization", "cookie", "csrf",
    "xsrf", "totp", "hmac", "signature", "assertion", "jwt",
    "bearer",
})
_SECRET_COMPOUNDS = frozenset({
    "apikey", "accesskey", "privatekey", "clientsecret",
    "accesstoken", "refreshtoken", "sessiontoken",
})
_SCAN_MAX_NODES = 20000
_SCAN_MAX_DEPTH = 100
_SIZE_BUCKETS = (1024, 4096, 16384, 65536, 262144, 1048576)

_counters_lock = threading.Lock()
COUNTERS = {"unknown_field": {}, "unknown_version": 0,
            "unknown_event_type": {}, "signature_rejected": 0,
            "dead_letter": 0, "legacy_v0_read": 0,
            "payload_over_soft_cap": 0, "payload_bytes_max": 0,
            "payload_size_buckets": {}}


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


def _count_payload_size(size):
    with _counters_lock:
        if size > COUNTERS["payload_bytes_max"]:
            COUNTERS["payload_bytes_max"] = size
        if size > PAYLOAD_SOFT_CAP_BYTES:
            COUNTERS["payload_over_soft_cap"] += 1
        for bound in _SIZE_BUCKETS:
            if size <= bound:
                key = f"<={bound}"
                break
        else:
            key = f">{_SIZE_BUCKETS[-1]}"
        buckets = COUNTERS["payload_size_buckets"]
        buckets[key] = buckets.get(key, 0) + 1


def counters_snapshot():
    with _counters_lock:
        return {"unknown_field": dict(COUNTERS["unknown_field"]),
                "unknown_version": COUNTERS["unknown_version"],
                "unknown_event_type":
                    dict(COUNTERS["unknown_event_type"]),
                "signature_rejected": COUNTERS["signature_rejected"],
                "dead_letter": COUNTERS["dead_letter"],
                "legacy_v0_read": COUNTERS["legacy_v0_read"],
                "payload_over_soft_cap":
                    COUNTERS["payload_over_soft_cap"],
                "payload_bytes_max": COUNTERS["payload_bytes_max"],
                "payload_size_buckets":
                    dict(COUNTERS["payload_size_buckets"]),
                "payload_soft_cap_bytes": PAYLOAD_SOFT_CAP_BYTES}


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
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in value):
        raise EnvelopeError(field, "control character")
    return value


def _key_parts(key):
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", spaced)
    return [p for p in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if p]


def _is_secret_key(key):
    if not isinstance(key, str):
        return False
    parts = _key_parts(key)
    if any(part in _SECRET_PARTS for part in parts):
        return True
    joins = {"".join(parts[i:j])
             for i in range(len(parts))
             for j in range(i + 2, len(parts) + 1)}
    return bool(joins & _SECRET_COMPOUNDS)


def _secret_value_present(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True  # number/bool/object under a secret key (B2)


def _scan_secret_keys(obj):
    """Iterative full scan; beyond bounds fail-closed (raise),
    never PASS unscanned (B2). Returns secret key name or None."""
    stack = [(obj, 0)]
    nodes = 0
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > _SCAN_MAX_NODES or depth > _SCAN_MAX_DEPTH:
            raise EnvelopeError(
                "payload", "secret scan bound exceeded; fail-closed")
        if isinstance(node, dict):
            for key, value in node.items():
                if _is_secret_key(key) \
                        and _secret_value_present(value):
                    return str(key)
                stack.append((value, depth + 1))
        elif isinstance(node, (list, tuple)):
            for item in node:
                stack.append((item, depth + 1))
    return None


def _valid_created_at(value):
    if not isinstance(value, str) or not _CREATED_RE.match(value):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def validate_envelope(env, *, write=True):
    """Strict v1 validation. Raises EnvelopeError(field, rule).
    Every field is type-checked before any membership test (B3)."""
    if not isinstance(env, dict):
        raise EnvelopeError("envelope", "object required")
    unknown = [k for k in env if k not in FIELDS]
    if unknown:
        if write:
            raise EnvelopeError(
                str(sorted(unknown, key=str)[0]), "unknown field")
        for field in sorted(unknown, key=str):
            _count("unknown_field", field)
    for field in REQUIRED:
        if field not in env:
            raise EnvelopeError(field, "required")
    version = env["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        _count("unknown_version")
        raise EnvelopeError("schema_version", "must be integer 1")
    for field in ("message_id", "event_id"):
        if not isinstance(env[field], str) \
                or not _UUID_RE.match(env[field]):
            raise EnvelopeError(field, "lowercase UUID required")
    for field in ("task_id", "tenant_id", "sender_agent_id",
                  "recipient_agent_id", "correlation_id",
                  "trace_id", "protocol", "protocol_version"):
        _nonempty(env[field], field)
    event_type = _nonempty(env["event_type"], "event_type", 128)
    if not _EVENT_RE.match(event_type):
        raise EnvelopeError("event_type", "malformed event_type")
    if event_type not in EVENT_TYPES:
        _count("unknown_event_type", event_type)
    if not _valid_created_at(env["created_at"]):
        raise EnvelopeError("created_at",
                            "real RFC3339 datetime with timezone")
    _nonempty(env["idempotency_key"], "idempotency_key", 512)
    if not isinstance(env["level"], str) or env["level"] not in LEVELS:
        raise EnvelopeError("level", "urgent|normal|notice")
    if env.get("signature") is not None:
        _count("signature_rejected")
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
    except (TypeError, ValueError, RecursionError):
        raise EnvelopeError("payload", "not JSON serializable")
    # B1 soft cap: count for p99 measurement, never break the body.
    _count_payload_size(size)
    secret_key = _scan_secret_keys(payload)
    if secret_key:
        raise EnvelopeError("payload",
                            f"secret original forbidden ({secret_key})")
    return env


def check_tenant_sender_binding(env, *, credential_tenant_id,
                                credential_agent_id=None,
                                allow_tenant_sender=False):
    """Anti-forgery, fail-closed (B4): envelope tenant/sender must
    equal the credential principal. Missing credential identity
    never passes (None == None is not a match); a tenant/operator
    principal sending as an agent must say so explicitly via
    allow_tenant_sender (its send-as check lives at that entry)."""
    if not isinstance(env, dict):
        raise EnvelopeError("envelope", "object required")
    if not isinstance(credential_tenant_id, str) \
            or not credential_tenant_id.strip():
        raise EnvelopeError("tenant_id", "credential tenant required")
    if env.get("tenant_id") != credential_tenant_id:
        raise EnvelopeError("tenant_id", "credential tenant mismatch")
    if credential_agent_id is None:
        if not allow_tenant_sender:
            raise EnvelopeError(
                "sender_agent_id", "credential agent required")
    elif not isinstance(credential_agent_id, str) \
            or not credential_agent_id.strip() \
            or env.get("sender_agent_id") != credential_agent_id:
        raise EnvelopeError("sender_agent_id",
                            "credential agent mismatch")
    return env


def _stock_shaped(env):
    if any(field not in env for field in STOCK_REQUIRED):
        return False
    if not isinstance(env["payload"], dict):
        return False
    if env.get("signature") is not None:
        return False
    for field in STOCK_REQUIRED:
        if field == "payload":
            continue
        if not isinstance(env[field], str) or not env[field].strip():
            return False
    return True


def read_envelope(env):
    """Tolerant stock read: v0 (no schema_version, stock-shaped)
    read-only, unknown fields counted, anything else invalid is a
    dead letter counted exactly once. Returns (env, status) where
    status is v1|v0|dead_letter. Never raises (B3)."""
    try:
        if not isinstance(env, dict):
            _count("dead_letter")
            return env, "dead_letter"
        if "schema_version" not in env:
            if not _stock_shaped(env):
                _count("dead_letter")
                return env, "dead_letter"
            _count("legacy_v0_read")
            for field in sorted(
                    (k for k in env if k not in FIELDS), key=str):
                _count("unknown_field", field)
            return env, "v0"
        try:
            validate_envelope(env, write=False)
            return env, "v1"
        except EnvelopeError:
            _count("dead_letter")
            return env, "dead_letter"
    except Exception:
        _count("dead_letter")
        return env, "dead_letter"
