"""Hub hemostasis round 4 regressions (PR #337 attempt #1 FAIL).

B1: batch receipt lookup must keep get_receipt's selection rule on
schema-legal multi-recipient rows (lowest recipient_agent_id), not
flip to the last row. B2: threadpool tokens must never exceed the DB
pool borrow capacity (size + queue_max), default and env alike, or
burst load turns graceful queueing into PoolExhausted.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import config, storage
from app.storage import pool as db_pool


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "r4.db"))
    storage.init_db()
    yield


def _msg(mid, task="t-r4", created="2026-12-19T08:00:00+00:00"):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO messages (message_id, event_id, task_id, tenant_id, "
            "sender_agent_id, recipient_agent_id, event_type, payload, "
            "idempotency_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, f"ev-{mid}", task, "tenant-a", "console", "wuse",
             "task.message", json.dumps({"text": "x"}), f"r4:{mid}", created))
        conn.commit()


def _receipt(mid, recipient, received_at="2026-12-19T08:01:00+00:00"):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO message_receipts VALUES (?, ?, ?, ?)",
            (mid, recipient, "tenant-a", received_at))
        conn.commit()


def test_multi_recipient_receipt_first_wins():
    _msg("m1")
    # Insert in reverse order: selection must follow the pinned rule
    # (lowest recipient_agent_id), not insertion or scan order.
    _receipt("m1", "zeta")
    _receipt("m1", "alpha")
    _receipt("m1", "mid")
    rows = storage.list_messages("t-r4")
    assert rows[0]["receipt"]["recipient_agent_id"] == "alpha"
    assert storage.get_receipt("m1")["recipient_agent_id"] == "alpha"


def test_receipt_chunk_boundary_501():
    for i in range(501):
        _msg(f"m{i:04d}", created=f"2026-12-19T08:{i // 60:02d}:{i % 60:02d}+00:00")
    _receipt("m0000", "zeta")
    _receipt("m0000", "alpha")
    _receipt("m0500", "zeta")
    _receipt("m0500", "alpha")
    rows = storage.list_messages("t-r4")
    assert len(rows) == 501
    assert rows[0]["receipt"]["recipient_agent_id"] == "alpha"
    assert rows[500]["receipt"]["recipient_agent_id"] == "alpha"
    assert rows[250]["receipt"] is None


@pytest.mark.parametrize("size,queue_max,requested,expected", [
    (32, 64, 128, 96),    # production pool shape, default request
    (32, 64, 512, 96),    # env ceiling still bound by capacity
    (8, 16, 128, 24),     # code-default pool shape
    (32, 64, 40, 40),     # below capacity: unchanged
    (32, 64, 96, 96),     # exactly capacity
    (1, 0, 128, 1),       # minimal pool
    (32, 64, 0, 1),       # degenerate request floored
    (32, 64, -5, 1),
])
def test_threadpool_tokens_capped_at_borrow_capacity(
        size, queue_max, requested, expected):
    cfg = db_pool._Config(size=size, queue_max=queue_max, enabled=True)
    assert db_pool.borrow_capacity(cfg) == size + queue_max
    assert db_pool.clamp_threadpool_tokens(requested, cfg) == expected


def test_threadpool_tokens_pool_disabled():
    cfg = db_pool._Config(size=8, queue_max=16, enabled=False)
    assert db_pool.borrow_capacity(cfg) is None
    assert db_pool.clamp_threadpool_tokens(128, cfg) == 128
    assert db_pool.clamp_threadpool_tokens(9999, cfg) == 512


@pytest.mark.parametrize("size,queue_max,burst", [
    (4, 4, 64),       # scaled-down shape
    (32, 64, 200),    # production pool shape, wuse probe scale
])
def test_burst_at_clamped_tokens_no_pool_exhausted(
        tmp_path, size, queue_max, burst):
    cfg = db_pool._Config(size=size, queue_max=queue_max, enabled=True,
                          wait_seconds=10.0)
    tokens = db_pool.clamp_threadpool_tokens(128, cfg)
    assert tokens == db_pool.borrow_capacity(cfg) == size + queue_max
    path = str(tmp_path / "burst.db")
    pool = db_pool._Pool(path, path, cfg)
    gate = threading.Semaphore(tokens)  # anyio threadpool limiter
    errors = []

    def worker():
        with gate:
            try:
                entry = pool.acquire(0)
                try:
                    time.sleep(0.02)
                finally:
                    pool.release(entry)
            except Exception as exc:  # noqa: BLE001 - collected below
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(burst)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert errors == []
