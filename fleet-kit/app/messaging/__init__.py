"""Module 4 - Communication Infrastructure (unified message envelope).

Envelope fields follow plan v0.2.6: message_id, event_id, task_id,
context_id, tenant_id, sender/recipient agent IDs, delegation_chain_id,
protocol + versions, event_type, created_at, correlation_id,
idempotency_key, payload_reference, trace_id, signature fields.

Platform idempotency key format (plan v0.2.6):
    tenant_id:sender_agent_id:task_id:event_type:message_id
With a caller-supplied key, the last component is that key instead of the
fresh message_id, so a retry maps to the same stored message.

Each component is percent-encoded before joining (see idempotency_key):
":" inside a component becomes "%3A" and "%" becomes "%25", so distinct
component tuples can never produce the same key (e.g. event_type "a:b" +
key "c" vs event_type "a" + key "b:c"). Letters, digits and "_.-~" are left
as they are, so keys built from ordinary ids are unchanged.
Keys stored before the encoding (legacy_idempotency_key: components joined
as they are) differ only when a component holds ":", "%" or another
character outside [A-Za-z0-9_.-~]; storage maps them with legacy_form_of_key,
so a retry inside the dedup window still finds the original message.
Dedup window is 7 days, persisted. Delivery is at-least-once; the receiver
is idempotent, so a duplicate delivery never creates a duplicate side effect.
"""
import json
import math
import uuid
from datetime import datetime, timezone
from urllib.parse import quote, unquote


def _decode_stored_bytes(raw):
    """Bytes from a TEXT/JSON-expected field -> tolerant text.

    PR310 round 9: a TEXT column holding a BLOB storage-class value
    (raw sqlite write / pre-fix tooling / bytes bind) reads back as
    Python bytes -- sqlite text_factory only fires for the TEXT
    storage class. CESU-8 surrogate bytes decode via surrogatepass
    then clean to one U+FFFD (valid pairs combine); other invalid
    UTF-8 degrades per-byte to U+FFFD. Never raises. Legitimate
    BLOB columns (artifact_chunks.data, the only one) never pass
    through here: the pool row factory exempts them by column and
    list_artifact_chunks does not deep-clean."""
    try:
        return clean_surrogates(bytes(raw).decode("utf-8", "surrogatepass"))
    except UnicodeDecodeError:
        return bytes(raw).decode("utf-8", "replace")


def clean_surrogates(value):
    """Lone surrogates -> U+FFFD, valid pairs combine (F6r-residual,
    same degradation as octopus.fleet.models.clean_surrogates and
    app.mcp_policy.clean_surrogates; defined here so the envelope /
    storage persistence boundary can clean without an import cycle).
    A lone surrogate reaching a strict UTF-8 encoder (Starlette
    render, sqlite TEXT bind, quote()) crashes or poisons reads.
    Bytes/bytearray/memoryview (BLOB-class poison in a text field,
    PR310 round 9) coerce to tolerant text instead of passing
    through to crash a later encode/render."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _decode_stored_bytes(value)
    if not isinstance(value, str):
        return value
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        return value
    out = []
    i = 0
    while i < len(value):
        code = ord(value[i])
        if 0xD800 <= code <= 0xDBFF and i + 1 < len(value) \
                and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((code - 0xD800) << 10)
                           + (ord(value[i + 1]) - 0xDC00)))
            i += 2
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
            i += 1
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def clean_surrogates_deep(value):
    """clean_surrogates over str/bytes/dict keys+values/list/tuple.

    Round 11 B1-R1: non-finite floats (NaN/Infinity from stored
    ``NaN``/``Infinity``/``1e999`` literals, or already-parsed values)
    degrade to None in the same pipeline -- Starlette JSONResponse
    (allow_nan=False) raises ValueError rendering them, the exact
    stored-value-revives-and-500s class as lone surrogates. Finite
    floats (incl. 1e308, -0.0) and ints pass through untouched."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, bytes, bytearray, memoryview)):
        return clean_surrogates(value)
    if isinstance(value, dict):
        return {(clean_surrogates(k)
                 if isinstance(k, (str, bytes, bytearray, memoryview))
                 else clean_surrogates_deep(k)):
                clean_surrogates_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_surrogates_deep(v) for v in value]
    if isinstance(value, tuple):
        return tuple(clean_surrogates_deep(v) for v in value)
    return value


def loads_stored_json(value, default, element_type=None):
    """Parse a stored JSON column tolerantly (PR310 rounds 9-11).

    Accepts str / bytes (BLOB-class) / None / already-parsed values.
    Invalid JSON (either storage class) returns ``default`` instead
    of raising JSONDecodeError/UnicodeDecodeError and 500ing every
    read of the row; the caller picks the field's empty shape
    ({} / [] / marker dict / None).

    Cleaning lives HERE, not with callers (round 10 B1): valid JSON
    carrying lone-surrogate escapes (``"\\ud800"``) revives a lone
    surrogate on loads, so the parsed value is deep-cleaned before
    return -- every site renders safely without remembering to clean.
    The default is deep-cleaned too, so a marker can never re-poison.

    ``element_type`` (round 10 B3): for list-shaped columns whose
    consumers assume element types (mentions list[str], deliveries
    list[dict]), non-matching elements are filtered out here instead
    of crashing a later join/.get. It may also be a predicate for
    dict elements whose consumers index keys (entries need a str
    ``text``; workflow artifacts need their link/id keys) -- a dict
    missing those keys is the same element-poison class. With
    element_type set, a parsed non-list degrades to ``default``
    even when default is None."""
    if value is None or (isinstance(value, (str, bytes, bytearray,
                                            memoryview)) and not value):
        return clean_surrogates_deep(default)
    if isinstance(value, (dict, list)):
        parsed = value
    elif isinstance(value, (bytes, bytearray, memoryview, str)):
        if isinstance(value, (bytes, bytearray, memoryview)):
            value = _decode_stored_bytes(value)
        try:
            # parse_constant: NaN/Infinity literals -> None at parse
            # time (B1-R1); 1e999 overflow floats are caught by the
            # deep-clean below, as are already-parsed values.
            parsed = json.loads(value,
                                parse_constant=lambda _c: None)
        except (ValueError, RecursionError):
            # Deeply nested stored JSON recurses in the parser (and
            # would again in cleaning/render); degrade like invalid.
            return clean_surrogates_deep(default)
    else:
        return clean_surrogates_deep(default)
    # Wrong-shape JSON (dict where a list is iterated, list where a
    # dict is .get()ed) is the same stored-poison class: degrade to
    # the field's empty shape instead of AttributeError 500s.
    if isinstance(default, (dict, list)) \
            and not isinstance(parsed, type(default)):
        return clean_surrogates_deep(default)
    if element_type is not None:
        if not isinstance(parsed, list):
            return clean_surrogates_deep(default)
        if isinstance(element_type, type):
            parsed = [item for item in parsed
                      if isinstance(item, element_type)]
        else:  # predicate over elements (key-shape validation)
            # Round 12 B1-R2: fail closed. A predicate that raises
            # on poison (e.g. OverflowError from a numeric bound
            # check) must degrade that element to dropped, never
            # propagate and 500 every read of the row.
            def _element_ok(item):
                try:
                    return bool(element_type(item))
                except Exception:
                    return False
            parsed = [item for item in parsed if _element_ok(item)]
    try:
        return clean_surrogates_deep(parsed)
    except RecursionError:
        return clean_surrogates_deep(default)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def idempotency_key(*components: str) -> str:
    """Join components with ":" after percent-encoding each one, so the
    encoding is injective (no delimiter collisions between components)."""
    return ":".join(quote(str(c), safe="") for c in components)


def legacy_idempotency_key(*components: str) -> str:
    """Key format used before percent-encoding: components joined with ":"
    as they are (not injective). Only used to find rows stored that way."""
    return ":".join(str(c) for c in components)


def legacy_form_of_key(key: str) -> str:
    """Pre-encoding form of a key built by idempotency_key(): split on ":"
    (an encoded component never contains one) and unquote each part. Equal
    to key itself when every component is an ordinary id."""
    return ":".join(unquote(part) for part in key.split(":"))


def build_envelope(
    *,
    tenant_id: str,
    sender_agent_id: str,
    recipient_agent_id: str,
    task_id: str,
    event_type: str,
    payload: dict,
    context_id: str | None = None,
    correlation_id: str | None = None,
    protocol: str = "fleet",
    protocol_version: str = "1.0",
    client_idempotency_key: str | None = None,
    trace_id: str | None = None,
    level: str = "normal",
) -> dict:
    # F6r-residual: clean at the persistence boundary. The approval
    # hash already cleans (payload_target), so a granted spend must
    # persist/return the same degraded form, never the raw surrogate
    # that 500s the response render and poisons the message list.
    # Every string field, not just payload: sender/tenant/task feed
    # idempotency_key()'s quote() (strict UTF-8) and sqlite binds.
    tenant_id = clean_surrogates(tenant_id)
    sender_agent_id = clean_surrogates(sender_agent_id)
    recipient_agent_id = clean_surrogates(recipient_agent_id)
    task_id = clean_surrogates(task_id)
    event_type = clean_surrogates(event_type)
    context_id = clean_surrogates(context_id)
    protocol = clean_surrogates(protocol)
    protocol_version = clean_surrogates(protocol_version)
    level = clean_surrogates(level)
    client_idempotency_key = clean_surrogates(client_idempotency_key)
    trace_id = clean_surrogates(trace_id)
    correlation_id = clean_surrogates(correlation_id)
    payload = clean_surrogates_deep(payload)
    message_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    idem = idempotency_key(
        tenant_id, sender_agent_id, task_id, event_type,
        client_idempotency_key or message_id,
    )
    envelope = {
        "schema_version": 1,
        "message_id": message_id,
        "event_id": event_id,
        "task_id": task_id,
        "context_id": context_id or task_id,
        "tenant_id": tenant_id,
        "sender_agent_id": sender_agent_id,
        "recipient_agent_id": recipient_agent_id,
        "delegation_chain_id": None,
        "protocol": protocol,
        "protocol_version": protocol_version,
        "event_type": event_type,
        "created_at": now_iso(),
        "correlation_id": correlation_id or message_id,
        "idempotency_key": idem,
        "payload_reference": None,
        # T09: the caller passes the task's trace (or one it propagates);
        # a fresh id is only a fallback for callers without a task trace.
        "trace_id": trace_id or str(uuid.uuid4()),
        "signature": None,
        # Realtime step 2: wake level urgent/normal/notice (default normal).
        # Stock degradation: unknown/surrogate-degraded level
        # normalizes to normal, never breaks the send.
        "level": level if level in ("urgent", "normal", "notice")
        else "normal",
        "payload": payload,
    }
    # #w7fptq E2: single exit validation (hand-written, no new dep).
    from app.messaging.envelope_schema import validate_envelope
    return validate_envelope(envelope)
