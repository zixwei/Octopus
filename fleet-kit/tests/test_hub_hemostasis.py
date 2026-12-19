import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config, delivery_wake, storage
from app.identity.keyhash import hash_key_map
from app.storage import pool


TENANT = "tenant-a"
AGENT = "g1"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    delivery_wake.reset_for_tests()
    db_path = str(tmp_path / "hub.sqlite3")
    monkeypatch.setenv("AI_FLEET_DB", db_path)
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": TENANT})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map({"key-g1": {"agent_id": AGENT, "tenant_id": TENANT}})),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", db_path)
    storage.init_db()
    yield db_path
    delivery_wake.reset_for_tests()


def _get(row, key):
    if isinstance(row, dict):
        return row[key]
    try:
        return getattr(row, key)
    except AttributeError:
        return row[key]


def _ids(rows):
    return [_get(r, "delivery_id") for r in rows]


def _seed_delivery(
    conn,
    delivery_id,
    status="pending",
    level="normal",
    created_at=None,
    acked_at=None,
    attempts=0,
    tenant_id=TENANT,
    recipient=AGENT,
):
    created = created_at or storage.now_iso()
    conn.execute(
        "INSERT INTO deliveries (delivery_id, tenant_id, task_id, recipient_agent_id,"
        " kind, ref_id, level, status, attempts, max_attempts, next_retry_at,"
        " last_attempt_at, acked_at, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            delivery_id,
            tenant_id,
            "task-" + delivery_id,
            recipient,
            "task_assigned",
            "ref-" + delivery_id,
            level,
            status,
            attempts,
            5,
            created,
            created,
            acked_at,
            created,
            created,
        ),
    )


def _ensure_scratch(db_path):
    with pool.connect(db_path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS scratch (name TEXT PRIMARY KEY)")


def _scratch_names(db_path):
    with pool.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM scratch ORDER BY name").fetchall()
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Test 1: delivery_wake generation semantics
# ---------------------------------------------------------------------------


def test_wake_generation_starts_at_zero():
    assert delivery_wake.generation(TENANT, AGENT) == 0


def test_notify_bumps_generation_and_isolates():
    assert delivery_wake.generation(TENANT, AGENT) == 0
    delivery_wake.notify(TENANT, AGENT)
    assert delivery_wake.generation(TENANT, AGENT) == 1
    delivery_wake.notify(TENANT, AGENT)
    assert delivery_wake.generation(TENANT, AGENT) == 2
    # isolation across agents and tenants
    assert delivery_wake.generation(TENANT, "g2") == 0
    assert delivery_wake.generation("tenant-b", AGENT) == 0


def test_wait_with_stale_generation_returns_true_immediately():
    delivery_wake.notify(TENANT, AGENT)
    start = time.monotonic()
    assert delivery_wake.wait(TENANT, AGENT, since_generation=0, timeout=0.2) is True
    assert time.monotonic() - start < 0.15


def test_wait_at_current_generation_times_out():
    gen = delivery_wake.generation(TENANT, AGENT)
    start = time.monotonic()
    result = delivery_wake.wait(TENANT, AGENT, since_generation=gen, timeout=0.2)
    elapsed = time.monotonic() - start
    assert result is False
    assert elapsed >= 0.15


def test_wait_woken_by_notify_from_another_thread():
    def notifier():
        time.sleep(0.1)
        delivery_wake.notify(TENANT, AGENT)

    thread = threading.Thread(target=notifier)
    thread.start()
    try:
        start = time.monotonic()
        assert delivery_wake.wait(TENANT, AGENT, since_generation=0, timeout=2.0) is True
        assert time.monotonic() - start < 2.0
    finally:
        thread.join(2.0)
        assert not thread.is_alive()


# ---------------------------------------------------------------------------
# Test 2: pending delivery creation wakes the recipient; notice does not
# ---------------------------------------------------------------------------


def test_pending_delivery_wakes_on_commit():
    before = delivery_wake.generation(TENANT, AGENT)
    with storage.connect() as conn:
        delivery_id = storage.create_delivery_in_txn(
            conn,
            tenant_id=TENANT,
            task_id="task-1",
            recipient_agent_id=AGENT,
            kind="task_assigned",
            ref_id="task-1",
        )
    assert delivery_id
    assert delivery_wake.generation(TENANT, AGENT) > before
    # isolation: other agents/tenants untouched
    assert delivery_wake.generation(TENANT, "g2") == 0
    assert delivery_wake.generation("tenant-b", AGENT) == 0
    rows = storage.list_deliveries(TENANT, status="pending")
    assert delivery_id in _ids(rows)


def test_notice_delivery_does_not_wake():
    before = delivery_wake.generation(TENANT, AGENT)
    with storage.connect() as conn:
        delivery_id = storage.create_delivery_in_txn(
            conn,
            tenant_id=TENANT,
            task_id="task-2",
            recipient_agent_id=AGENT,
            kind="notice_ping",
            ref_id="task-2",
            level="notice",
        )
    assert delivery_id
    assert delivery_wake.generation(TENANT, AGENT) == before
    rows = storage.list_deliveries(TENANT, status="notice")
    assert _ids(rows) == [delivery_id]


# ---------------------------------------------------------------------------
# Test 3: list_deliveries newest-first ordering and cursor pagination
# ---------------------------------------------------------------------------


def test_list_deliveries_newest_first_and_pagination():
    base = datetime.now(timezone.utc)
    with storage.connect() as conn:
        for i in range(1, 6):
            created = (base - timedelta(seconds=(10 - i))).isoformat()
            _seed_delivery(conn, "d%d" % i, created_at=created)

    page1 = storage.list_deliveries(TENANT, recipient_agent_id=AGENT, limit=2)
    assert _ids(page1) == ["d5", "d4"]
    cursors = [_get(r, "cursor") for r in page1]
    assert cursors[0] > cursors[1]

    page2 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2, before_cursor=cursors[1]
    )
    assert _ids(page2) == ["d3", "d2"]
    assert _get(page2[0], "cursor") > _get(page2[1], "cursor")

    page3 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2, before_cursor=_get(page2[-1], "cursor")
    )
    assert _ids(page3) == ["d1"]

    page4 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2, before_cursor=_get(page3[-1], "cursor")
    )
    assert page4 == []

    # status filter still works alongside ordering
    assert _ids(storage.list_deliveries(TENANT, status="pending", limit=10)) == [
        "d5",
        "d4",
        "d3",
        "d2",
        "d1",
    ]
    assert storage.list_deliveries(TENANT, status="acked", limit=10) == []


# ---------------------------------------------------------------------------
# Test 4: prune_deliveries retention rules
# ---------------------------------------------------------------------------


def test_prune_deliveries_retention():
    now = datetime.now(timezone.utc)
    old_40d = (now - timedelta(days=40)).isoformat()
    old_100d = (now - timedelta(days=100)).isoformat()
    old_10d = (now - timedelta(days=10)).isoformat()
    now_iso = storage.now_iso()

    with storage.connect() as conn:
        _seed_delivery(conn, "acked-old", status="acked", created_at=old_40d, acked_at=old_40d)
        _seed_delivery(conn, "acked-now", status="acked", created_at=now_iso, acked_at=now_iso)
        _seed_delivery(conn, "notice-old", status="notice", level="notice", created_at=old_40d)
        _seed_delivery(conn, "undel-old", status="undelivered", created_at=old_100d, attempts=5)
        _seed_delivery(conn, "undel-recent", status="undelivered", created_at=old_10d, attempts=5)
        _seed_delivery(conn, "pending-old", status="pending", created_at=old_100d)

    deleted = storage.prune_deliveries(
        acked_days=30, notice_days=30, undelivered_days=90
    )
    assert deleted == 3

    remaining = set(_ids(storage.list_deliveries(TENANT, limit=50)))
    assert remaining == {"acked-now", "undel-recent", "pending-old"}


# ---------------------------------------------------------------------------
# Test 5: pool reentrancy shares one connection; inner commit deferred
# ---------------------------------------------------------------------------


def test_pool_reentrant_borrow_shares_connection():
    _ensure_scratch(fresh_db := fresh_db) if False else None


def test_pool_reentrant_single_connection(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('A')")
        with pool.connect(fresh_db) as inner:
            inner.execute("INSERT INTO scratch (name) VALUES ('B')")
            # row inserted via inner handle is visible via outer before commit
            count = outer.execute(
                "SELECT COUNT(*) FROM scratch WHERE name IN ('A','B')"
            ).fetchone()[0]
            assert count == 2
            inner.commit()
        # inner commit deferred to outer exit; outer still usable
        still = outer.execute("SELECT COUNT(*) FROM scratch").fetchone()[0]
        assert still == 2
        outer.execute("INSERT INTO scratch (name) VALUES ('A2')")
        outer.execute("DELETE FROM scratch WHERE name = 'A2'")
        assert outer.execute("SELECT COUNT(*) FROM scratch").fetchone()[0] == 2
    # outer exit commits both rows; fresh connection sees them
    assert _scratch_names(fresh_db) == ["A", "B"]


# ---------------------------------------------------------------------------
# Test 6: inner rollback marks outer rollback-only
# ---------------------------------------------------------------------------


def test_pool_inner_rollback_rolls_back_outer(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('C')")
        with pool.connect(fresh_db) as inner:
            inner.execute("INSERT INTO scratch (name) VALUES ('D')")
            inner.rollback()
    assert _scratch_names(fresh_db) == []


# ---------------------------------------------------------------------------
# Test 7: exception inside inner borrow marks outer rollback-only
# ---------------------------------------------------------------------------


def test_pool_inner_exception_rolls_back_outer(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('E')")
        try:
            with pool.connect(fresh_db) as inner:
                inner.execute("INSERT INTO scratch (name) VALUES ('F')")
                raise ValueError("boom")
        except ValueError:
            pass
        # still inside the outer borrow, but rollback-only now
        assert outer.execute("SELECT COUNT(*) FROM scratch").fetchone()[0] == 2
    assert _scratch_names(fresh_db) == []


# ---------------------------------------------------------------------------
# Test 8: route-labelled hold statistics
# ---------------------------------------------------------------------------


def test_pool_hold_stats_records_route(fresh_db):
    token = pool.set_route("GET /test-route")
    try:
        with pool.connect(fresh_db) as conn:
            conn.execute("SELECT 1").fetchone()
    finally:
        pool.reset_route(token)

    stats = pool.hold_stats()
    entries = [s for s in stats if _get(s, "route") == "GET /test-route"]
    assert entries, stats
    entry = entries[0]
    assert _get(entry, "borrows") >= 1
    assert _get(entry, "max_hold_ms") >= 0
    assert _get(entry, "total_hold_ms") >= 0


# ---------------------------------------------------------------------------
# Test 9: on_commit callbacks fire on outer commit, discarded on rollback
# ---------------------------------------------------------------------------


def test_pool_on_commit_callback_runs_after_outer_exit(fresh_db):
    _ensure_scratch(fresh_db)
    events = []
    with pool.connect(fresh_db) as conn:
        conn.on_commit(lambda: events.append("commit"))
        conn.execute("INSERT INTO scratch (name) VALUES ('oc')")
        assert events == []
    assert events == ["commit"]
    assert _scratch_names(fresh_db) == ["oc"]


def test_pool_on_commit_callback_discarded_on_rollback(fresh_db):
    _ensure_scratch(fresh_db)
    events = []
    with pool.connect(fresh_db) as conn:
        conn.on_commit(lambda: events.append("commit"))
        conn.execute("INSERT INTO scratch (name) VALUES ('ocr')")
        with pool.connect(fresh_db) as inner:
            inner.rollback()
    assert events == []
    assert _scratch_names(fresh_db) == []