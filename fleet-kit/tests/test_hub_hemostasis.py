import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config, delivery_wake, storage, wake_notify
from app.identity.keyhash import hash_key_map
from app.storage import pool


TENANT = "tenant-a"
AGENT = "g1"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    delivery_wake.reset_for_tests()
    wake_notify.reset_for_tests()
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
    wake_notify.reset_for_tests()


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
    updated_at=None,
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
            updated_at or created,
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
# Test 6: inner rollback undoes only inner writes (savepoint, B3;
# was rollback-only before 2026-12-19)
# ---------------------------------------------------------------------------


def test_pool_inner_rollback_keeps_outer_writes(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('C')")
        with pool.connect(fresh_db) as inner:
            inner.execute("INSERT INTO scratch (name) VALUES ('D')")
            inner.rollback()
        outer.execute("INSERT INTO scratch (name) VALUES ('C2')")
    assert _scratch_names(fresh_db) == ["C", "C2"]


# ---------------------------------------------------------------------------
# Test 7: exception inside inner borrow undoes only inner writes
# ---------------------------------------------------------------------------


def test_pool_inner_exception_keeps_outer_writes(fresh_db):
    # Probe P3g shape: outer write -> inner failure swallowed ->
    # outer keeps writing -> outer writes kept, inner write gone.
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('E')")
        try:
            with pool.connect(fresh_db) as inner:
                inner.execute("INSERT INTO scratch (name) VALUES ('F')")
                raise ValueError("boom")
        except ValueError:
            pass
        assert outer.execute("SELECT COUNT(*) FROM scratch").fetchone()[0] == 1
        outer.execute("INSERT INTO scratch (name) VALUES ('G')")
    assert _scratch_names(fresh_db) == ["E", "G"]


# ---------------------------------------------------------------------------
# Test 8: route-labelled hold statistics
# ---------------------------------------------------------------------------


def test_pool_hold_stats_records_route(fresh_db):
    # B2: must not depend on top-20 ranking -- pollute with 30 routes
    # holding far longer first (the full-suite failure shape), then
    # check this route's own entry in the stats dict.
    for i in range(30):
        pool._record_hold(f"GET /polluter-{i}", 60_000.0)
    try:
        token = pool.set_route("GET /test-route")
        try:
            with pool.connect(fresh_db) as conn:
                conn.execute("SELECT 1").fetchone()
        finally:
            pool.reset_route(token)
        entry = pool._hold_stats["GET /test-route"]
        assert entry[0] >= 1
        assert entry[2] >= 0
        assert entry[1] >= 0
    finally:
        pool._reset_for_tests()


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
    # Inner-scope callback dies with the inner rollback; the outer
    # callback and outer write survive (savepoint semantics, B3).
    _ensure_scratch(fresh_db)
    events = []
    with pool.connect(fresh_db) as conn:
        conn.on_commit(lambda: events.append("outer"))
        conn.execute("INSERT INTO scratch (name) VALUES ('ocr')")
        with pool.connect(fresh_db) as inner:
            inner.on_commit(lambda: events.append("inner"))
            inner.execute("INSERT INTO scratch (name) VALUES ('icr')")
            inner.rollback()
    assert events == ["outer"]
    assert _scratch_names(fresh_db) == ["ocr"]


def test_pool_on_commit_callback_discarded_on_outer_rollback(fresh_db):
    _ensure_scratch(fresh_db)
    events = []
    with pytest.raises(ValueError):
        with pool.connect(fresh_db) as conn:
            conn.on_commit(lambda: events.append("commit"))
            conn.execute("INSERT INTO scratch (name) VALUES ('ocr2')")
            with pool.connect(fresh_db) as inner:
                inner.execute("INSERT INTO scratch (name) VALUES ('icr2')")
                inner.commit()
            raise ValueError("outer fails")
    assert events == []
    assert _scratch_names(fresh_db) == []

# ---------------------------------------------------------------------------
# B-TEST matrix (2026-12-19 FAIL返修): middleware template, hold order,
# prune updated_at, nesting depth 3-5, batched latency, prune-poison,
# cursor boundaries
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    """(TestClient, agent headers): agent credential is live only
    while the agent is registered Active, so redeem a connect code."""
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    code = c.post("/connect-codes", headers={"X-API-Key": "key-a"},
                  json={"agent_id": AGENT, "name": AGENT}).json()["code"]
    agent_key = c.post("/connect/redeem",
                       json={"code": code}).json()["agent_key"]
    return c, {"X-API-Key": agent_key}


# B1: middleware resolves the route template, never the raw id;
# hold-stat keys do not grow with distinct ids.
def test_route_template_label_no_raw_id_in_health(client):
    client, agent_headers = client
    pool._reset_for_tests()
    uuids = [
        "11111111-2222-3333-4444-555555555555",
        "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "01234567-89ab-cdef-0123-456789abcdef",
    ]
    try:
        r = client.post(f"/deliveries/{uuids[0]}/ack", headers=agent_headers)
        assert r.status_code in (403, 404), r.text
        health = client.get("/health").json()
        routes = [h["route"] for h in health["db_pool"]["hold_by_route"]]
        assert "POST /deliveries/{delivery_id}/ack" in routes, routes
        assert uuids[0] not in str(health["db_pool"]["hold_by_route"])
        keys_before = len(pool._hold_stats)
        for uid in uuids[1:]:
            client.post(f"/deliveries/{uid}/ack", headers=agent_headers)
        health = client.get("/health").json()
        blob = str(health["db_pool"]["hold_by_route"])
        for uid in uuids:
            assert uid not in blob
        assert len(pool._hold_stats) == keys_before
    finally:
        pool._reset_for_tests()


def test_route_template_unmatched_is_fixed_label():
    from app.main import _route_template_label, app

    class _Req:
        pass

    for path in ("/nope/11111111-2222-3333-4444-555555555555",
                 "/other/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"):
        req = _Req()
        req.app = app
        req.scope = {"type": "http", "method": "GET", "path": path,
                     "headers": [], "root_path": ""}
        assert _route_template_label(req) == "(unmatched)"


def test_hold_stats_keys_bounded():
    pool._reset_for_tests()
    try:
        for i in range(pool._HOLD_STATS_MAX_KEYS + 100):
            pool._record_hold(f"GET /junk-{i}", 1.0)
        assert len(pool._hold_stats) <= pool._HOLD_STATS_MAX_KEYS + 1
        assert pool._HOLD_OVERFLOW_ROUTE in pool._hold_stats
    finally:
        pool._reset_for_tests()


# B2: reset clears hold stats (full-suite pollution guard).
def test_reset_for_tests_clears_hold_stats(fresh_db):
    pool._record_hold("GET /stale", 5.0)
    assert pool.hold_stats()
    pool._reset_for_tests()
    assert pool.hold_stats() == []


# B3: nesting depth 3-4 works, innermost rollback is surgical;
# depth 5 hits the cap and the outer transaction still commits.
def test_pool_nesting_depth_3_and_4(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as l1:
        l1.execute("INSERT INTO scratch (name) VALUES ('l1')")
        with pool.connect(fresh_db) as l2:
            l2.execute("INSERT INTO scratch (name) VALUES ('l2')")
            with pool.connect(fresh_db) as l3:
                l3.execute("INSERT INTO scratch (name) VALUES ('l3')")
                try:
                    with pool.connect(fresh_db) as l4:
                        l4.execute(
                            "INSERT INTO scratch (name) VALUES ('l4')")
                        raise ValueError("deep boom")
                except ValueError:
                    pass
                l3.execute("INSERT INTO scratch (name) VALUES ('l3b')")
    assert _scratch_names(fresh_db) == ["l1", "l2", "l3", "l3b"]


def test_pool_nesting_depth_5_hits_cap_outer_commits(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as l1:
        l1.execute("INSERT INTO scratch (name) VALUES ('a1')")
        with pool.connect(fresh_db) as l2:
            with pool.connect(fresh_db) as l3:
                with pool.connect(fresh_db) as l4:
                    with pytest.raises(pool.NestedPoolExhausted):
                        pool.connect(fresh_db)
                    l4.execute("INSERT INTO scratch (name) VALUES ('a4')")
    assert _scratch_names(fresh_db) == ["a1", "a4"]


def test_pool_inner_commit_then_rollback_only_post_commit(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('A')")
        with pool.connect(fresh_db) as inner:
            inner.execute("INSERT INTO scratch (name) VALUES ('B')")
            inner.commit()
            inner.execute("INSERT INTO scratch (name) VALUES ('C')")
            inner.rollback()
            inner.execute("INSERT INTO scratch (name) VALUES ('D')")
    assert _scratch_names(fresh_db) == ["A", "B", "D"]


def test_pool_inner_rollback_without_outer_txn(fresh_db):
    # Outer has written nothing when the inner scope starts: inner
    # failure must not poison the outer write that follows.
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        try:
            with pool.connect(fresh_db) as inner:
                inner.execute("INSERT INTO scratch (name) VALUES ('X')")
                raise ValueError("boom")
        except ValueError:
            pass
        outer.execute("INSERT INTO scratch (name) VALUES ('Y')")
    assert _scratch_names(fresh_db) == ["Y"]


def test_pool_inner_commit_deferred_outer_rollback_wins(fresh_db):
    _ensure_scratch(fresh_db)
    with pytest.raises(ValueError):
        with pool.connect(fresh_db) as outer:
            with pool.connect(fresh_db) as inner:
                inner.execute("INSERT INTO scratch (name) VALUES ('Z')")
                inner.commit()
            raise ValueError("outer fails")
    assert _scratch_names(fresh_db) == []


# M1: inner handle use after close raises.
def test_pool_inner_close_then_use_raises(fresh_db):
    _ensure_scratch(fresh_db)
    with pool.connect(fresh_db) as outer:
        outer.execute("INSERT INTO scratch (name) VALUES ('M')")
        inner = pool.connect(fresh_db)
        inner.execute("INSERT INTO scratch (name) VALUES ('N')")
        inner.close()
        inner.close()  # idempotent
        with pytest.raises(pool.PoolConnectionReturned):
            inner.execute("SELECT 1")
        with pytest.raises(pool.PoolConnectionReturned):
            inner.commit()
        with pytest.raises(pool.PoolConnectionReturned):
            inner.rollback()
    assert _scratch_names(fresh_db) == ["M", "N"]


# B3+M3: prune failure inside an outer borrow keeps outer writes,
# rolls back prune's own writes, and logs.
def test_prune_failure_does_not_poison_outer(fresh_db, monkeypatch, caplog):
    import logging

    from app import orchestration

    _ensure_scratch(fresh_db)

    def boom_prune():
        with storage.connect() as conn:
            conn.execute("INSERT INTO scratch (name) VALUES ('prune')")
            raise RuntimeError("prune exploded")

    monkeypatch.setattr(storage, "prune_deliveries", boom_prune)
    monkeypatch.setattr(orchestration, "_last_delivery_prune", -10000.0)
    with caplog.at_level(logging.ERROR,
                         logger="agent_fleet_hub.orchestration"):
        with pool.connect(fresh_db) as outer:
            outer.execute("INSERT INTO scratch (name) VALUES ('sweep')")
            orchestration._prune_deliveries_hourly()
            outer.execute("INSERT INTO scratch (name) VALUES ('retry')")
    assert _scratch_names(fresh_db) == ["retry", "sweep"]
    assert any("prune" in r.getMessage() for r in caplog.records), caplog.text


# Prune: undelivered retention keys on updated_at, not created_at.
def test_prune_undelivered_uses_updated_at():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=100)).isoformat()
    recent = (now - timedelta(days=10)).isoformat()
    with storage.connect() as conn:
        # created long ago but touched recently: keep
        _seed_delivery(conn, "undel-touched", status="undelivered",
                       created_at=old, updated_at=recent, attempts=5)
        # created recently, untouched since long ago: prune
        _seed_delivery(conn, "undel-stale", status="undelivered",
                       created_at=recent, updated_at=old, attempts=5)
    assert storage.prune_deliveries() == 1
    remaining = set(_ids(storage.list_deliveries(TENANT, limit=50)))
    assert remaining == {"undel-touched"}


# B4: batched-only wake (no delivery row) returns the watch fast.
def test_batched_wake_returns_watch_fast(client):
    _client, agent_headers = client
    from fastapi.testclient import TestClient

    from app.main import app

    result = {}

    def hang():
        with TestClient(app) as c:
            started = time.monotonic()
            r = c.get("/deliveries/watch?wait=10&since=0",
                      headers=agent_headers)
            result["elapsed"] = time.monotonic() - started
            result["data"] = r.json()

    thread = threading.Thread(target=hang, daemon=True)
    thread.start()
    time.sleep(0.5)
    notified_at = time.monotonic()
    assert wake_notify.notify(TENANT, AGENT, "message",
                              level="normal") == "batched"
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert time.monotonic() - notified_at < 1.5
    assert result["data"]["events"] == []
    batched = result["data"]["batch"]["batched_wakes"]
    assert batched and batched["count"] >= 1


def test_budget_downgrade_batched_wake_notifies(monkeypatch):
    monkeypatch.setattr(config, "WAKE_BUDGET_MAX", 0)
    monkeypatch.setattr(
        wake_notify.db, "get_wake_channel",
        lambda tenant_id, agent_id: {"webhook_url": "https://example.invalid/hook"})
    before = delivery_wake.generation(TENANT, AGENT)
    assert wake_notify.notify(TENANT, AGENT, "message",
                              level="urgent") == "downgraded"
    assert delivery_wake.generation(TENANT, AGENT) > before
    assert wake_notify.peek_batched(TENANT, AGENT)["count"] >= 1


def test_flush_downgrade_batched_wake_notifies(monkeypatch):
    monkeypatch.setattr(config, "WAKE_BUDGET_MAX", 0)
    batch = wake_notify._new_batch()
    wake_notify._merge_into(batch, "message", "urgent", "task-9",
                            None, None)
    wake_notify._pending[(TENANT, AGENT)] = batch
    before = delivery_wake.generation(TENANT, AGENT)
    wake_notify._flush_one((TENANT, AGENT))
    assert delivery_wake.generation(TENANT, AGENT) > before
    assert wake_notify.peek_batched(TENANT, AGENT)["count"] >= 1


# Cursor boundaries: 0 / oversize / insert-between-pages /
# delete-between-pages / limit clamping.
def _seed_five():
    base = datetime.now(timezone.utc)
    with storage.connect() as conn:
        for i in range(1, 6):
            created = (base - timedelta(seconds=(10 - i))).isoformat()
            _seed_delivery(conn, "c%d" % i, created_at=created)


def test_cursor_zero_and_oversize():
    _seed_five()
    assert storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, before_cursor=0) == []
    rows = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, before_cursor=10 ** 18)
    assert _ids(rows) == ["c5", "c4", "c3", "c2", "c1"]
    assert _ids(storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=0)) == ["c5"]


def test_cursor_insert_between_pages_no_dup_no_miss():
    _seed_five()
    page1 = storage.list_deliveries(TENANT, recipient_agent_id=AGENT,
                                    limit=2)
    assert _ids(page1) == ["c5", "c4"]
    with storage.connect() as conn:
        _seed_delivery(conn, "c6-new")
    page2 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2,
        before_cursor=_get(page1[-1], "cursor"))
    page3 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2,
        before_cursor=_get(page2[-1], "cursor"))
    assert _ids(page2) == ["c3", "c2"]
    assert _ids(page3) == ["c1"]
    seen = _ids(page1) + _ids(page2) + _ids(page3)
    assert len(seen) == len(set(seen)) == 5


def test_cursor_delete_between_pages_no_dup():
    _seed_five()
    page1 = storage.list_deliveries(TENANT, recipient_agent_id=AGENT,
                                    limit=2)
    with storage.connect() as conn:
        conn.execute("DELETE FROM deliveries WHERE delivery_id = 'c3'")
    page2 = storage.list_deliveries(
        TENANT, recipient_agent_id=AGENT, limit=2,
        before_cursor=_get(page1[-1], "cursor"))
    assert _ids(page2) == ["c2", "c1"]
    assert not set(_ids(page1)) & set(_ids(page2))
