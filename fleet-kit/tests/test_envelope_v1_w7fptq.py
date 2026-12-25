"""#w7fptq message-envelope v1 pins (wuse PASS + FAIL B1-B6)."""
import json
import pathlib
import uuid

from app.messaging import build_envelope
from app.messaging import envelope_schema as e


def _env(**kw):
    env = build_envelope(
        tenant_id="ten", sender_agent_id="zuse",
        recipient_agent_id="muse", task_id="t1",
        event_type="task.message", payload={"text": "hi"})
    env.update(kw)
    return env


def test_build_envelope_writes_schema_version_1():
    env = _env()
    assert env["schema_version"] == 1
    e.validate_envelope(env)


def test_large_payload_soft_cap_non_breaking():
    # B1: 70000-char legitimate body accepted intact + counted.
    before = e.counters_snapshot()["payload_over_soft_cap"]
    env = _env(payload={"text": "y" * 70000})
    e.validate_envelope(env)
    assert len(env["payload"]["text"]) == 70000
    snap = e.counters_snapshot()
    assert snap["payload_over_soft_cap"] == before + 1
    assert snap["payload_bytes_max"] >= 70000


def test_golden_invalid_vectors():
    for kw, field in [
            (dict(signature="x"), "signature"),
            (dict(event_type="bad\ntype"), "event_type"),
            (dict(payload={"api_key": "k"}), "payload"),
            (dict(level="loud"), "level"),
            (dict(level=["normal"]), "level"),
            (dict(extra=1), "extra"),
            (dict(schema_version=2), "schema_version"),
            (dict(schema_version=1.0), "schema_version"),
            (dict(schema_version=True), "schema_version"),
            (dict(message_id="not-uuid"), "message_id"),
            (dict(message_id="-" * 36), "message_id"),
            (dict(created_at="2026-99-99T99:99:99Z"), "created_at")]:
        try:
            e.validate_envelope(_env(**kw))
            raise AssertionError(kw)
        except e.EnvelopeError as ex:
            assert ex.field == field, (kw, ex.field)


def test_unknown_event_type_counted_not_rejected():
    # B6 root cause: stock client/group types must not break.
    env = _env(event_type="a:b")  # stock delimiter form
    e.validate_envelope(env)
    assert e.counters_snapshot()["unknown_event_type"].get("a:b", 0) >= 1


def test_secret_scan_normalized_full_depth_list():
    # B2 sibling matrix.
    deep = {"a": {"b": {"c": {"d": {"e": {"f": {"g": {"h": {
        "i": {"access_token": "x"}}}}}}}}}}
    cases = [
        deep,
        {"items": [{}] * 100 + [{"client_secret": "x"}]},
        {"private-key": "x"},
        {"refreshToken": "x"},
        {"access_token": 12345},
        {"token": {"nested": "x"}},
        {"my_api_key": "x"},
    ]
    for payload in cases:
        try:
            e.validate_envelope(_env(payload=payload))
            raise AssertionError(payload)
        except e.EnvelopeError as ex:
            assert ex.field == "payload"
    # Baseline keys stay clean.
    e.validate_envelope(_env(payload={
        "tokenizer": "ok", "secretary": "ok", "session_id": "s"}))


def test_read_side_tolerant_dead_letter_counted():
    stock = {k: v for k, v in _env().items()
             if k != "schema_version"}
    assert e.read_envelope(stock)[1] == "v0"
    before = e.counters_snapshot()["dead_letter"]
    assert e.read_envelope(_env(schema_version=9))[1] == "dead_letter"
    assert e.read_envelope(_env(level=["normal"]))[1] == "dead_letter"
    assert e.read_envelope({})[1] == "dead_letter"
    assert e.read_envelope("garbage")[1] == "dead_letter"
    # Every dead letter counted exactly once (B3).
    assert e.counters_snapshot()["dead_letter"] == before + 4
    assert e.read_envelope(_env(unknown_x=1))[1] == "v1"
    snap = e.counters_snapshot()
    assert snap["legacy_v0_read"] >= 1


def test_tenant_sender_binding_fail_closed():
    e.check_tenant_sender_binding(
        _env(), credential_tenant_id="ten",
        credential_agent_id="zuse")
    e.check_tenant_sender_binding(
        _env(), credential_tenant_id="ten",
        allow_tenant_sender=True)
    for kw in (
            dict(credential_tenant_id="other",
                 credential_agent_id="zuse"),
            dict(credential_tenant_id=None,
                 credential_agent_id=None),
            dict(credential_tenant_id="ten"),
            dict(credential_tenant_id="ten",
                 credential_agent_id="other")):
        try:
            e.check_tenant_sender_binding(_env(), **kw)
            raise AssertionError(kw)
        except e.EnvelopeError:
            pass


def test_schema_registry_files_in_sync():
    # B5 clause table: schema == validator, field by field.
    root = pathlib.Path(__file__).resolve().parents[2]
    schema = json.loads(
        (root / "docs/protocol/message-envelope-v1.schema.json")
        .read_text())
    registry = json.loads(
        (root / "docs/protocol/event-type-registry.json").read_text())
    props = schema["properties"]
    assert set(schema["required"]) == set(e.REQUIRED)
    assert set(props) == set(e.FIELDS)
    assert schema["additionalProperties"] is False
    assert props["schema_version"] == {"const": 1}
    assert props["signature"] == {"const": None}
    assert props["message_id"]["pattern"] == e.UUID_PATTERN
    assert props["event_id"]["pattern"] == e.UUID_PATTERN
    assert props["created_at"]["pattern"] == e.CREATED_AT_PATTERN
    assert props["event_type"]["pattern"] == e.EVENT_TYPE_PATTERN
    assert set(props["level"]["enum"]) == set(e.LEVELS)
    for field in ("task_id", "tenant_id", "sender_agent_id",
                  "recipient_agent_id", "correlation_id", "trace_id",
                  "protocol", "protocol_version"):
        assert props[field]["pattern"] == e.STRING_PATTERN, field
        assert props[field]["maxLength"] == 128, field
    assert props["idempotency_key"]["maxLength"] == 512
    assert {row["event_type"] for row in registry["event_types"]} \
        == set(e.EVENT_TYPES)
    assert str(uuid.uuid4())  # uuid shape sanity
