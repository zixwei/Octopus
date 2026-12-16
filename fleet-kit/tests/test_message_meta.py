"""Bubble meta: steps/duration are real counts, never unknown."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import config, storage


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "meta.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


def _msg(mid, sender, created, payload=None):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO messages (message_id, event_id, task_id, tenant_id, "
            "sender_agent_id, recipient_agent_id, event_type, payload, "
            "idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, f"ev-{mid}", "t-meta", "tenant-a", sender, "console",
             "task.message",
             json.dumps(payload or {"text": "x"}), f"meta:{mid}", created))
        conn.commit()


def test_meta_steps_and_duration():
    _msg("m1", "console", "2026-12-14T11:00:00+00:00")
    _msg("m2", "wuse", "2026-12-14T11:01:30+00:00")
    _msg("m3", "wuse", "2026-12-14T11:02:05+00:00",
         {"text": "done", "steps": 7, "duration_seconds": 42})
    rows = storage.list_messages("t-meta")
    assert rows[1]["meta"] == {"steps": 1, "duration_seconds": 90,
                               "steps_source": "messages",
                               "duration_source": "elapsed"}
    # Agent-reported values win over Hub-derived counts.
    assert rows[2]["meta"] == {"steps": 7, "duration_seconds": 42,
                               "steps_source": "reported",
                               "duration_source": "reported"}


def test_meta_naive_timestamp_and_negative_clamp():
    _msg("n1", "console", "2026-12-14T11:00:00+00:00")
    _msg("n2", "wuse", "2026-12-14T11:01:30",
         {"text": "x", "steps": -3, "duration_seconds": -12.7})
    rows = storage.list_messages("t-meta")
    assert rows[1]["meta"] == {"steps": 0, "duration_seconds": 0,
                               "steps_source": "reported",
                               "duration_source": "reported"}


@pytest.mark.parametrize(
    "bad", [float("nan"), float("inf"), float("-inf")])
def test_meta_nonfinite_duration_falls_back_to_elapsed(bad):
    # Regression (PR #268 review F1): a non-finite reported
    # duration_seconds (NaN/Inf, incl. JSON NaN/1e400) must not crash
    # list_messages; it falls back to Hub elapsed time.
    _msg("f1", "console", "2026-12-14T11:00:00+00:00")
    _msg("f2", "wuse", "2026-12-14T11:01:30+00:00",
         {"text": "x", "duration_seconds": bad})
    rows = storage.list_messages("t-meta")
    assert len(rows) == 2
    assert rows[1]["meta"]["duration_seconds"] == 90
    assert rows[1]["meta"]["duration_source"] == "elapsed"


def test_meta_huge_int_steps_and_duration_fall_back():
    # Regression (PR #268 re-review F2): huge ints (10**400) emitted
    # raw decode as Infinity in Dart and crash the client's whole
    # message list. Above the sane cap both fields fall back to the
    # Hub-derived value. (math.isfinite() also raises OverflowError
    # on huge ints, so the guard only finite-checks floats.)
    _msg("h1", "console", "2026-12-14T11:00:00+00:00")
    _msg("h2", "wuse", "2026-12-14T11:01:30+00:00",
         {"text": "x", "steps": 10 ** 400,
          "duration_seconds": 10 ** 400})
    rows = storage.list_messages("t-meta")
    assert len(rows) == 2
    assert rows[1]["meta"] == {"steps": 1, "duration_seconds": 90,
                               "steps_source": "messages",
                               "duration_source": "elapsed"}


def test_meta_reported_caps_boundary():
    # At the cap stays reported; one above falls back.
    _msg("c1", "console", "2026-12-14T11:00:00+00:00")
    _msg("c2", "wuse", "2026-12-14T11:01:30+00:00",
         {"text": "x", "steps": storage.MAX_REPORTED_STEPS,
          "duration_seconds": storage.MAX_REPORTED_DURATION_SECONDS})
    _msg("c3", "wuse", "2026-12-14T11:02:00+00:00",
         {"text": "x", "steps": storage.MAX_REPORTED_STEPS + 1,
          "duration_seconds":
              storage.MAX_REPORTED_DURATION_SECONDS + 1})
    rows = storage.list_messages("t-meta")
    assert rows[1]["meta"]["steps"] == storage.MAX_REPORTED_STEPS
    assert rows[1]["meta"]["steps_source"] == "reported"
    assert rows[1]["meta"]["duration_seconds"] == \
        storage.MAX_REPORTED_DURATION_SECONDS
    assert rows[1]["meta"]["duration_source"] == "reported"
    assert rows[2]["meta"]["steps_source"] == "messages"
    assert rows[2]["meta"]["duration_source"] == "elapsed"
    assert rows[2]["meta"]["duration_seconds"] == 120


def _msg_raw(mid, sender, created, payload_json):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO messages (message_id, event_id, task_id, tenant_id, "
            "sender_agent_id, recipient_agent_id, event_type, payload, "
            "idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, f"ev-{mid}", "t-meta", "tenant-a", sender, "console",
             "task.message", payload_json, f"meta:{mid}", created))
        conn.commit()


def test_nonfinite_payload_serializes_with_allow_nan_false():
    # Regression (PR #268 re-review attempt #3, F3): meta fell back,
    # but the raw payload echo still carried inf/nan, so Starlette's
    # json.dumps(..., allow_nan=False) raised and GET messages 500'd.
    # Read-side sanitization must make stored rows renderable.
    _msg("s1", "console", "2026-12-14T11:00:00+00:00")
    _msg_raw("s2", "wuse", "2026-12-14T11:01:30+00:00",
             '{"text": "x", "duration_seconds": 1e400, "steps": NaN,'
             ' "extra": {"v": -Infinity, "keep": 1.5},'
             ' "list": [1, Infinity, {"deep": NaN}]}')
    rows = storage.list_messages("t-meta")
    # Serialization layer: exactly what Starlette JSONResponse does.
    rendered = json.dumps(rows, allow_nan=False)
    assert "Infinity" not in rendered and "NaN" not in rendered
    payload = rows[1]["payload"]
    assert payload["duration_seconds"] is None
    assert payload["steps"] is None
    assert payload["extra"] == {"v": None, "keep": 1.5}
    assert payload["list"] == [1, None, {"deep": None}]
    assert rows[1]["meta"] == {"steps": 1, "duration_seconds": 90,
                               "steps_source": "messages",
                               "duration_source": "elapsed"}


def test_reply_implicitly_acks_pending_delivery():
    from app.messaging import build_envelope
    env = build_envelope(
        tenant_id="tenant-a", sender_agent_id="console",
        recipient_agent_id="wuse", task_id="t-ack",
        event_type="task.message", payload={"text": "hi"})
    assert storage.insert_message(env)
    with storage.connect() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) c FROM deliveries WHERE task_id='t-ack' "
            "AND recipient_agent_id='wuse' AND status='pending'"
        ).fetchone()["c"]
    assert pending == 1
    reply = build_envelope(
        tenant_id="tenant-a", sender_agent_id="wuse",
        recipient_agent_id="console", task_id="t-ack",
        event_type="task.message", payload={"text": "done"})
    assert storage.insert_message(reply)
    with storage.connect() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) c FROM deliveries WHERE task_id='t-ack' "
            "AND recipient_agent_id='wuse' AND status='pending'"
        ).fetchone()["c"]
    assert pending == 0
