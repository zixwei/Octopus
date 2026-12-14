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
    assert rows[1]["meta"] == {"steps": 1, "duration_seconds": 90}
    # Agent-reported values win over Hub-derived counts.
    assert rows[2]["meta"] == {"steps": 7, "duration_seconds": 42}


def test_meta_naive_timestamp_and_negative_clamp():
    _msg("n1", "console", "2026-12-14T11:00:00+00:00")
    _msg("n2", "wuse", "2026-12-14T11:01:30",
         {"text": "x", "steps": -3, "duration_seconds": -12.7})
    rows = storage.list_messages("t-meta")
    assert rows[1]["meta"] == {"steps": 0, "duration_seconds": 0}
