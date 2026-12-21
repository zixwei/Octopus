"""#ppdhtn Outbox/SSE: payload whitelist, after_seq/resync, heartbeat
headers, unknown schema_version read-skip (design v2.2-v2.5)."""
import copy
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import config, events as events_service, outbox
from app import storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app

TENANT = "demo-tenant"
TENANT_KEY = "tenant-key-plaintext"
H = {"X-API-Key": TENANT_KEY}
SHA = "a" * 64


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({TENANT_KEY: TENANT})))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key-x"))
    yield


@pytest.fixture
def client():
    return TestClient(app)


def payload(event_type="task.created", **over):
    p = {
        "event_id": str(uuid.uuid4()), "tenant_id": TENANT, "seq": 1,
        "schema_version": 1, "occurred_at": "2026-12-21T00:00:00Z",
        "actor_id": None, "subject_id": "task-1", "subject_type": "task",
    }
    p.update({
        "task.created": {"status": "pending", "assignee_id": "worker-a",
                         "title_hash": SHA},
        "task.updated": {"status": "done", "assignee_id": "worker-a",
                         "title_hash": SHA},
        "task.deleted": {"status": "cancelled", "assignee_id": "worker-a",
                         "title_hash": SHA},
        "message.created": {"group_id": "grp-1", "sender_id": "worker-a",
                            "body_hash": SHA, "subject_type": "message"},
        "approval.decided": {"decision": "granted",
                             "operation": "agent.admit",
                             "subject_type": "approval"},
        "session.revoked": {"session_id_hash": SHA, "reason": "logout",
                            "subject_type": "session"},
        "agent.connected": {"agent_id": "worker-a", "state": "active",
                            "subject_type": "agent"},
        "agent.disconnected": {"agent_id": "worker-a",
                               "state": "disconnected",
                               "subject_type": "agent"},
        "oauth.bound": {"provider": "notion", "account_id": "acct-1",
                        "subject_type": "oauth"},
        "oauth.unbound": {"provider": "google", "account_id": "acct-1",
                          "subject_type": "oauth"},
        "import.completed": {
            "package_sha256": SHA, "subject_type": "import",
            "counts": {k: 0 for k in sorted(outbox.COUNTS_KEYS)}},
        "system.notice": {"code": "MAINTENANCE", "subject_type": "system"},
    }[event_type])
    p.update(over)
    return p


@pytest.mark.parametrize("event_type", sorted(outbox.EVENT_TYPES))
def test_each_event_type_valid(event_type):
    assert outbox.validate_payload(event_type, payload(event_type))


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(secret="x"),
    lambda p: p.update(api_key="x"),
    lambda p: p.pop("status"),
    lambda p: p.update(schema_version=999),
    lambda p: p.update(schema_version=True),
    lambda p: p.update(schema_version="1"),
    lambda p: p.update(event_id=str(uuid.uuid1())),
    lambda p: p.update(event_id=str(uuid.uuid4()).upper()),
    lambda p: p.update(seq=0),
    lambda p: p.update(seq=True),
    lambda p: p.update(occurred_at="2026-13-21T00:00:00Z"),
    lambda p: p.update(occurred_at="2026-12-21T00:00:00+00:00"),
    lambda p: p.update(status="bogus"),
    lambda p: p.update(title_hash="A" * 64),
    lambda p: p.update(tenant_id="Bad_Tenant"),
    lambda p: p.update(subject_type="bogus"),
])
def test_payload_rejects(mutate):
    p = payload(); mutate(p)
    with pytest.raises(outbox.OutboxValidationError):
        outbox.validate_payload("task.created", p)


def test_unknown_event_type_rejected():
    with pytest.raises(outbox.OutboxValidationError):
        outbox.validate_payload("task.exploded", payload())


@pytest.mark.parametrize("counts", [
    "x", 1, True, [], None,
    {k: 0 for k in list(outbox.COUNTS_KEYS)[:-1]},
    {**{k: 0 for k in outbox.COUNTS_KEYS}, "extra": 0},
    {**{k: 0 for k in outbox.COUNTS_KEYS}, "tasks": -1},
    {**{k: 0 for k in outbox.COUNTS_KEYS}, "tasks": 1.0},
    {**{k: 0 for k in outbox.COUNTS_KEYS}, "tasks": "1"},
    {**{k: 0 for k in outbox.COUNTS_KEYS}, "tasks": True},
])
def test_counts_shape_rejected(counts):
    with pytest.raises(outbox.OutboxValidationError):
        outbox.validate_payload(
            "import.completed", payload("import.completed", counts=counts))


@pytest.mark.parametrize("raw", ["-1", " 1", "1 ", "+1", "01", "1.0",
                                 "0x10", "", str(2**63), "abc"])
def test_after_seq_format_rejected(raw):
    with pytest.raises(outbox.OutboxValidationError):
        outbox.parse_after_seq(raw)


def test_after_seq_bounds_and_priority():
    assert outbox.parse_after_seq("0") == 0
    assert outbox.parse_after_seq(str(2**63 - 1)) == 2**63 - 1
    assert outbox.resolve_cursor(after_seq="5", last_event_id="9",
                                 since="7") == 5
    assert outbox.resolve_cursor(last_event_id="9", since="7") == 9
    assert outbox.resolve_cursor(since="7") == 7
    assert outbox.resolve_cursor() is None


@pytest.mark.parametrize("digits", [20, 5000, 100000])
def test_after_seq_overlong_digit_string_rejected(digits):
    # B-500: >4300 digits used to raise ValueError from int() and 500.
    raw = "9" * digits
    with pytest.raises(outbox.OutboxValidationError):
        outbox.parse_after_seq(raw)
    for kwargs in ({"after_seq": raw}, {"last_event_id": raw},
                   {"since": raw}):
        with pytest.raises(outbox.OutboxValidationError):
            outbox.resolve_cursor(**kwargs)


def test_after_seq_length_boundary():
    assert outbox.parse_after_seq(str(2**63 - 1)) == 2**63 - 1  # 19 digits
    with pytest.raises(outbox.OutboxValidationError):
        outbox.parse_after_seq(str(2**63))  # 19 digits, over max
    with pytest.raises(outbox.OutboxValidationError):
        outbox.parse_after_seq("1" + "0" * 19)  # 20 digits, smallest


@pytest.mark.parametrize("digits", [20, 5000])
def test_http_overlong_cursor_400_all_entrances(client, digits):
    # B-500 pins: three entrances x two endpoints, 400 never 500.
    raw = "9" * digits
    for path in ("/events", "/events/stream"):
        assert client.get(f"{path}?after_seq={raw}",
                          headers=H).status_code == 400, path
        assert client.get(f"{path}?since={raw}",
                          headers=H).status_code == 400, path
        assert client.get(path, headers={**H, "Last-Event-ID": raw}
                          ).status_code == 400, path


def test_cursor_resync_rules():
    assert outbox.cursor_needs_resync(3, 10, 20) is True    # too old
    assert outbox.cursor_needs_resync(9, 10, 20) is False
    assert outbox.cursor_needs_resync(21, 10, 20) is True   # future
    assert outbox.cursor_needs_resync(0, 10, 20) is False
    assert outbox.cursor_needs_resync(None, 10, 20) is False


def test_validated_insert_and_reject_not_stored():
    with db.connect() as conn:
        seq = outbox.insert_validated_event(
            conn, tenant_id=TENANT, task_id="task-1",
            event_type="task.created", payload=payload(seq=99))
        conn.commit()
    assert seq == 1  # stored seq corrected to allocated tenant_seq
    rows = db.list_hub_events_after(0, tenant_id=TENANT)
    assert json.loads(rows[0]["envelope_json"])["seq"] == 1
    with pytest.raises(outbox.OutboxValidationError):
        with db.connect() as conn:
            outbox.insert_validated_event(
                conn, tenant_id=TENANT, task_id="task-1",
                event_type="task.created", payload=payload(secret="x"))
    assert len(db.list_hub_events_after(0, tenant_id=TENANT)) == 1


def _seed(seq, envelope, event_type="system.notice"):
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO hub_events (idempotency_key, tenant_id, task_id,"
            " event_type, envelope_json, created_at, tenant_seq)"
            " VALUES (?,?,?,?,?,?,?)",
            (f"seed-{seq}-{uuid.uuid4()}", TENANT, "task-1", event_type,
             json.dumps(envelope), "2026-12-21T00:00:00Z", seq))
        conn.commit()


@pytest.mark.parametrize("bad_version", [0, -1, 999, "1", 1.0, True, None])
def test_unknown_version_skipped_catchup(client, bad_version):
    before = events_service.unknown_version_skipped_count()
    bad = payload("system.notice", seq=1, schema_version=bad_version)
    _seed(1, bad)
    _seed(2, payload("system.notice", seq=2))
    body = client.get("/events?after_seq=0", headers=H).json()
    assert [e["seq"] for e in body["events"]] == [2]
    assert body["latest_seq"] == 2  # watermark past skipped row
    assert events_service.unknown_version_skipped_count() == before + 1


def test_missing_version_and_legacy_rows(client):
    missing = payload("system.notice", seq=1); del missing["schema_version"]
    _seed(1, missing)
    _seed(2, {"message_id": "m1"}, event_type="task.message")  # legacy
    body = client.get("/events?after_seq=0", headers=H).json()
    assert [e["seq"] for e in body["events"]] == [2]


def test_http_cursor_validation(client):
    for q in ["after_seq=-1", "after_seq=abc", "after_seq=%201",
              f"after_seq={2**63}", "since=-5",
              "after_seq=0&tenant_id=other"]:
        assert client.get(f"/events?{q}", headers=H).status_code == 400, q
        assert client.get(f"/events/stream?{q}",
                          headers=H).status_code == 400, q
    assert client.get("/events", headers={**H, "Last-Event-ID": "x"}
                      ).status_code == 400


def test_http_future_and_too_old_resync(client):
    _seed(10, payload("system.notice", seq=10))
    future = client.get("/events?after_seq=999", headers=H).json()
    assert future["resync"] is True and future["resync_required"] is True
    old = client.get("/events?after_seq=3", headers=H).json()
    assert old["resync_required"] is True
    ok = client.get("/events?after_seq=9", headers=H).json()
    assert ok["resync"] is False and [e["seq"] for e in ok["events"]] == [10]
    # Last-Event-ID used when after_seq absent; after_seq wins over it.
    lei = client.get("/events", headers={**H, "Last-Event-ID": "9"}).json()
    assert [e["seq"] for e in lei["events"]] == [10]
    both = client.get("/events?after_seq=10",
                      headers={**H, "Last-Event-ID": "9"}).json()
    assert both["events"] == []


def test_sse_headers_and_heartbeat(client, monkeypatch):
    assert events_service.HEARTBEAT_INTERVAL_SECONDS == 15
    assert outbox.SSE_HEADERS["Cache-Control"] == "no-cache"
    assert outbox.SSE_HEADERS["X-Accel-Buffering"] == "no"
    assert events_service.heartbeat_frame() == b": ping\n\n"
    monkeypatch.setattr(events_service, "HEARTBEAT_INTERVAL_SECONDS", 0.2)
    with client.stream("GET", "/events/stream?after_seq=0",
                       headers=H) as resp:
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"
        assert b"ping" in next(resp.iter_bytes())
