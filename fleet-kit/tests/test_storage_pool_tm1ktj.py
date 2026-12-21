"""#tm1ktj Hub storage connection pool + backpressure tests."""
import os
import sqlite3
import threading
import time

import pytest

from app import config
from app.storage import pool


@pytest.fixture()
def db_path(tmp_path):
    path = str(tmp_path / "fleet.db")
    old = config.DATABASE_PATH
    config.DATABASE_PATH = path
    pool._reset_for_tests()
    with pool.connect(path) as conn:
        conn.execute("CREATE TABLE t (x INTEGER)")
    yield path
    pool._reset_for_tests()
    config.DATABASE_PATH = old


def _assert_in_use_drains(timeout=10.0):
    """in_use must reach 0, but not necessarily instantly.

    In the full suite the hub job-runner daemon (started by earlier
    TestClient tests) polls job_queue.claim_next every second,
    borrowing config.DATABASE_PATH -- which the db_path fixture
    redirects to this tmp pool. Its brief borrow can make in_use
    transiently 1 at assert time (CI 2026-12-19, PR #333 head
    80793e6: destroyed_total correct, in_use 1). A real leak keeps
    in_use >= 1 forever and still fails here; a background borrow
    drains between polls.
    """
    deadline = time.monotonic() + timeout
    while True:
        in_use = pool.pool_stats()["pools"][0]["in_use"]
        if in_use == 0:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"in_use stuck at {in_use} (leak?)")
        time.sleep(0.05)


def _fd_count():
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return None


def test_borrow_return_reuses_and_bounds_fds(db_path):
    before = _fd_count()
    for i in range(100):
        with pool.connect(db_path) as conn:
            conn.execute("INSERT INTO t VALUES (?)", (i,))
    stats = pool.pool_stats()["pools"][0]
    assert stats["total"] <= pool.pool_stats()["size"]
    _assert_in_use_drains()
    if before is not None:
        assert _fd_count() <= before + pool.pool_stats()["size"] + 4
    with pool.connect(db_path) as conn:
        assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 100
    # Sequential borrows actually reuse one pooled connection (reset
    # must not destroy a clean connection on every return).
    ids = set()
    for _ in range(5):
        conn = pool.connect(db_path)
        ids.add(id(conn._entry.conn))
        conn.close()
    assert len(ids) == 1


def test_concurrent_borrowers_no_open_failures(db_path):
    pool._reset_for_tests(size=8, wait_seconds=10.0, queue_max=256)
    errors = []

    def worker(n):
        try:
            for i in range(50):
                with pool.connect(db_path) as conn:
                    conn.execute("INSERT INTO t VALUES (?)", (n * 1000 + i,))
                    conn.execute("SELECT count(*) FROM t").fetchone()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(64)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads)
    assert errors == []
    stats = pool.pool_stats()["pools"][0]
    _assert_in_use_drains()
    assert stats["total"] <= 8


def test_backpressure_timeout_and_queue_full(db_path):
    # size=1: nested borrows now share one connection (2026-12-19
    # hemostasis), so one held borrow exhausts a 1-connection pool.
    pool._reset_for_tests(size=1, wait_seconds=0.3, queue_max=1)
    held = [pool.connect(db_path)]
    waiter_errors = []

    def waiter():
        try:
            pool.connect(db_path)
        except pool.PoolExhausted as exc:
            waiter_errors.append(exc)

    t = threading.Thread(target=waiter)
    started = time.monotonic()
    t.start()
    time.sleep(0.1)  # waiter occupies the single queue slot
    # Fresh thread (not nested): queue full means immediate fast fail.
    third_errors = []
    def third():
        try:
            pool.connect(db_path)
        except pool.PoolExhausted as exc:
            third_errors.append(exc)
    t3 = threading.Thread(target=third)
    t3.start()
    t3.join(timeout=2)
    assert len(third_errors) == 1
    assert time.monotonic() - started < 0.29
    t.join(timeout=5)
    assert len(waiter_errors) == 1  # waited, then timed out
    for conn in held:
        conn.close()
    stats = pool.pool_stats()["pools"][0]
    assert stats["queue_full_total"] >= 1
    assert stats["exhausted_total"] >= 1
    _assert_in_use_drains()


def test_fifo_waiter_order(db_path):
    pool._reset_for_tests(size=1, wait_seconds=5.0, queue_max=8)
    held = pool.connect(db_path)
    order = []

    def waiter(n):
        with pool.connect(db_path) as conn:
            conn.execute("SELECT 1").fetchone()
            order.append(n)

    threads = []
    for n in range(3):
        t = threading.Thread(target=waiter, args=(n,))
        t.start()
        threads.append(t)
        time.sleep(0.05)  # deterministic enqueue order
    held.close()
    for t in threads:
        t.join(timeout=10)
    assert order == [0, 1, 2]


def test_exception_rolls_back_and_returns(db_path):
    with pytest.raises(RuntimeError):
        with pool.connect(db_path) as conn:
            conn.execute("INSERT INTO t VALUES (1)")
            raise RuntimeError("boom")
    with pool.connect(db_path) as conn:
        assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 0
    _assert_in_use_drains()


def test_returned_connection_and_cursor_invalidated(db_path):
    conn = pool.connect(db_path)
    cur = conn.execute("SELECT 1")
    conn.close()
    conn.close()  # idempotent
    with pytest.raises(pool.PoolConnectionReturned):
        conn.execute("SELECT 1")
    with pytest.raises(pool.PoolConnectionReturned):
        cur.fetchone()


def test_commit_failure_destroys_connection(db_path, monkeypatch):
    from unittest.mock import MagicMock

    conn = pool.connect(db_path)
    real_conn = conn._entry.conn
    fake = MagicMock(wraps=real_conn)
    fake.commit.side_effect = sqlite3.OperationalError("disk I/O error")
    conn._entry.conn = fake
    destroyed_before = pool.pool_stats()["pools"][0]["destroyed_total"]
    with pytest.raises(sqlite3.OperationalError):
        with conn:
            conn.execute("INSERT INTO t VALUES (1)")
    real_conn.close()
    stats = pool.pool_stats()["pools"][0]
    assert stats["destroyed_total"] == destroyed_before + 1
    # Entry-level proof this connection was destroyed, not returned
    # to idle for reuse; the drain check then proves no leak.
    assert conn._returned
    assert conn._entry not in conn._pool.idle
    _assert_in_use_drains()


def test_nested_borrow_shares_under_contention(db_path):
    # 2026-12-19 hemostasis: nested borrow shares the outer
    # connection, so it succeeds instantly even when the pool is
    # fully held -- it no longer fast-fails or drains a second slot.
    pool._reset_for_tests(size=2, wait_seconds=2.0, queue_max=8)
    results = {}
    barrier = threading.Barrier(2)

    def worker(n):
        try:
            with pool.connect(db_path) as outer:
                # No write here: a write transaction would block the
                # other outer borrower on the WAL writer lock instead
                # of exercising pool contention.
                outer.execute("SELECT count(*) FROM t").fetchone()
                barrier.wait(timeout=5)  # both hold the whole pool
                started = time.monotonic()
                try:
                    with pool.connect(db_path) as inner:
                        inner.execute("SELECT 1").fetchone()
                    results[n] = ("ok", time.monotonic() - started)
                except pool.NestedPoolExhausted:
                    results[n] = ("nested", time.monotonic() - started)
                    raise
        except pool.NestedPoolExhausted:
            pass

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)
    assert all(kind == "ok" and elapsed < 1.0
               for kind, elapsed in results.values()), results
    with pool.connect(db_path) as conn:
        conn.execute("INSERT INTO t VALUES (99)")
    _assert_in_use_drains()


def test_nested_depth_cap(db_path):
    pool._reset_for_tests(size=8, nested_max=2)
    with pool.connect(db_path):
        with pool.connect(db_path):
            with pytest.raises(pool.NestedPoolExhausted):
                pool.connect(db_path)


def test_reset_pollution_temp_table_and_isolation(db_path):
    with pool.connect(db_path) as conn:
        conn.isolation_level = None
        conn.execute("CREATE TEMP TABLE scratch (x INTEGER)")
        conn.execute("PRAGMA synchronous = FULL")
    # Next borrower sees clean state (connection reset or destroyed).
    with pool.connect(db_path) as conn:
        assert conn.isolation_level == ""
        assert conn.execute(
            "SELECT count(*) FROM sqlite_temp_master").fetchone()[0] == 0
        sync = conn.execute("PRAGMA synchronous").fetchone()[0]
        assert sync == 1  # NORMAL


def test_executescript_in_transaction_forbidden(db_path):
    with pool.connect(db_path) as conn:
        conn.execute("INSERT INTO t VALUES (1)")
        with pytest.raises(pool.PoolApiForbidden):
            conn.executescript("CREATE TABLE u (x INTEGER)")
    with pytest.raises(pool.PoolApiForbidden):
        with pool.connect(db_path) as conn:
            conn.set_authorizer(lambda *a: sqlite3.SQLITE_OK)


def test_pool_disabled_still_closes(db_path):
    pool._reset_for_tests(enabled=False)
    before = _fd_count()
    for i in range(50):
        with pool.connect(db_path) as conn:
            conn.execute("INSERT INTO t VALUES (?)", (i,))
    if before is not None:
        assert _fd_count() <= before + 4
    conn = pool.connect(db_path)
    conn.close()
    with pytest.raises(pool.PoolConnectionReturned):
        conn.execute("SELECT 1")


def test_job_queue_and_audit_use_pool(db_path):
    from app import storage
    from app.storage import job_queue

    storage.init_db()
    job_id = job_queue.enqueue("test-kind", {"a": 1})
    assert job_id
    claimed = job_queue.claim_next()
    assert claimed and claimed["job_id"] == job_id
    assert job_queue.complete(job_id, claimed["claim_token"])
    assert job_queue.stats()["done"] == 1

    def build(prev):
        return {
            "entry_hash": "h1", "created_at": "2026-12-16T00:00:00Z",
            "actor": "tester", "action": "test", "target": "t",
            "detail": {"prev": prev},
        }

    seq, prev, entry = storage.append_audit_transaction(build)
    assert prev == "GENESIS" and entry["entry_hash"] == "h1" and seq >= 1
    # Audit's FULL/isolation state must not leak to the next borrower.
    with pool.connect(db_path) as conn:
        assert conn.isolation_level == ""
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1


def test_pool_exhausted_maps_to_503(db_path):
    from fastapi.testclient import TestClient

    from app import main

    pool._reset_for_tests(size=1, wait_seconds=0.2, queue_max=0)
    held = pool.connect(db_path)
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        # /health does not borrow; use an authed endpoint that reads
        # storage. Unauthenticated still exercises routing only, so
        # borrow exhaustion is asserted at the handler level instead:
        import asyncio

        class FakeRequest:
            pass

        response = asyncio.run(main.pool_exhausted_handler(
            FakeRequest(), pool.PoolExhausted("x")))
        assert response.status_code == 503
        assert response.headers["retry-after"] in ("2", "3")
        assert b"pool_exhausted" in response.body
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["db_pool"]["enabled"] is True
    finally:
        held.close()
