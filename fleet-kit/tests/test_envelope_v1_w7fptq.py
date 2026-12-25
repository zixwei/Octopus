"""#w7fptq message-envelope v1 pins (wuse PASS conditions)."""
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


def test_golden_invalid_vectors():
    for kw, field in [
            (dict(signature="x"), "signature"),
            (dict(event_type="nope.nope"), "event_type"),
            (dict(payload={"api_key": "k"}), "payload"),
            (dict(payload={"x": "y" * 70000}), "payload"),
            (dict(level="loud"), "level"),
            (dict(extra=1), "extra"),
            (dict(schema_version=2), "schema_version"),
            (dict(message_id="not-uuid"), "message_id")]:
        try:
            e.validate_envelope(_env(**kw))
            raise AssertionError(kw)
        except e.EnvelopeError as ex:
            assert ex.field == field, (kw, ex.field)


def test_read_side_tolerant_dead_letter_counted():
    stock = {k: v for k, v in _env().items()
             if k != "schema_version"}
    assert e.read_envelope(stock)[1] == "v0"
    assert e.read_envelope(_env(schema_version=9))[1] == "dead_letter"
    assert e.read_envelope(_env(unknown_x=1))[1] == "v1"
    snap = e.counters_snapshot()
    assert snap["legacy_v0_read"] >= 1
    assert snap["dead_letter"] >= 1


def test_tenant_sender_binding():
    e.check_tenant_sender_binding(
        _env(), credential_tenant_id="ten",
        credential_agent_id="zuse")
    try:
        e.check_tenant_sender_binding(
            _env(), credential_tenant_id="other",
            credential_agent_id="zuse")
        raise AssertionError("binding")
    except e.EnvelopeError:
        pass


def test_schema_registry_files_in_sync():
    root = pathlib.Path(__file__).resolve().parents[2]
    schema = json.loads(
        (root / "docs/protocol/message-envelope-v1.schema.json")
        .read_text())
    registry = json.loads(
        (root / "docs/protocol/event-type-registry.json").read_text())
    assert set(schema["required"]) == set(e.REQUIRED)
    assert set(schema["properties"]["event_type"]["enum"]) \
        == set(e.EVENT_TYPES)
    assert {row["event_type"] for row in registry["event_types"]} \
        == set(e.EVENT_TYPES)
    assert str(uuid.uuid4())  # uuid shape sanity
