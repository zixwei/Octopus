import sqlite3
from app.hub_upgrade_integration import *

def test_guard_replay_10x_one_create():
    conn = sqlite3.connect(":memory:")
    calls = []
    results = [guard_create(conn, "evt1", "hub", "mirror", lambda: (__import__('time').sleep(0.2), calls.append(1), 'card-1')[2])[0] for _ in range(10)]
    assert len(calls) == 1 and set(results) == {"card-1"}

def test_tenant_reject():
    log = []
    assert check_tenant_access("a", "a")
    try:
        check_tenant_access("a", "b", log); assert False
    except PermissionError:
        pass
    assert log[0]["event"] == "cross_tenant_reject"

def test_onboarding_push_no_watchdog():
    d = onboarding_defaults("newagent")
    assert d["connection"] == "push_sse" and d["watchdog"] is False and d["polling"] is False

def test_reconcile_30():
    cards = [{"id": i, "source_id": f"s{i%25}", "target": "hub", "card_type": "mirror"} for i in range(30)]
    out = reconcile_existing_mirrors(cards)
    assert len(out) == 30
    assert sum(1 for o in out if o["action"] == "review_duplicate") == 5

def test_guard_concurrent_8_threads_one_create():
    import threading, tempfile, os
    path = tempfile.mktemp(suffix=".db")
    calls = []
    def worker(results):
        c = sqlite3.connect(path, timeout=10)
        results.append(guard_create(c, "evt1", "hub", "mirror", lambda: (__import__('time').sleep(0.2), calls.append(1), 'card-1')[2]))
    results = []; threads = [threading.Thread(target=worker, args=(results,)) for _ in range(8)]
    [th.start() for th in threads]; [th.join() for th in threads]
    assert len(calls) == 1, calls
    assert sum(1 for _, created in results if created) == 1
    os.unlink(path)

def test_tenant_missing_rejected():
    for owner, req in [(None, None), ("", ""), ("a", None), (None, "a")]:
        try:
            check_tenant_access(owner, req); assert False, (owner, req)
        except PermissionError:
            pass

def test_reconcile_missing_identity_unknown():
    out = reconcile_existing_mirrors([{"id": 1}, {"id": 2}])
    assert all(o["action"] == "unknown_needs_identity" for o in out)

def test_tenant_whitespace_and_nonstr_rejected():
    for owner, req in [(" ", " "), (["a"], ["a"]), ("a", " ")]:
        try:
            check_tenant_access(owner, req); assert False, (owner, req)
        except PermissionError:
            pass

def test_reconcile_nondict_unknown():
    out = reconcile_existing_mirrors([None, "x", ["y"]])
    assert all(o["action"] == "unknown_needs_identity" for o in out)

def test_slow_winner_not_stolen():
    import threading, tempfile, os, time
    path = tempfile.mktemp(suffix=".db")
    calls = []
    def slow():
        time.sleep(1.2); calls.append(1); return "card-slow"
    results = []
    def winner():
        c = sqlite3.connect(path, timeout=10)
        results.append(guard_create(c, "evt-slow", "hub", "mirror", slow, wait_secs=5))
    def loser():
        time.sleep(0.1)
        c = sqlite3.connect(path, timeout=10)
        results.append(guard_create(c, "evt-slow", "hub", "mirror", lambda: calls.append(2) or "dup", wait_secs=0.5))
    ts = [threading.Thread(target=winner), threading.Thread(target=loser)]
    [x.start() for x in ts]; [x.join() for x in ts]
    assert len(calls) == 1, calls
    assert sum(1 for _, created in results if created) == 1
    os.unlink(path)


def test_none_result_not_stored_as_string():
    conn = sqlite3.connect(":memory:")
    try:
        guard_create(conn, "evt-none", "hub", "mirror", lambda: None); assert False
    except ValueError:
        pass
    row = conn.execute("SELECT result_id FROM idempotency_keys").fetchone()
    assert row is None, row  # claim released, no "None" string stored
    # retry after failure can create for real
    rid, created = guard_create(conn, "evt-none", "hub", "mirror", lambda: "card-ok")
    assert (rid, created) == ("card-ok", True)

def test_heartbeat_slow_create_past_lease_not_stolen():
    import threading, tempfile, os, time
    path = tempfile.mktemp(suffix=".db"); calls = []; results = []
    def slow():
        time.sleep(1.6); calls.append(1); return "card-hb"
    def winner():
        c = sqlite3.connect(path, timeout=10)
        results.append(guard_create(c, "evt-hb", "hub", "mirror", slow, wait_secs=5, lease_secs=0.6))
    def loser():
        time.sleep(0.1)
        c = sqlite3.connect(path, timeout=10)
        results.append(guard_create(c, "evt-hb", "hub", "mirror", lambda: calls.append(2) or "dup", wait_secs=5, lease_secs=0.6))
    ts = [threading.Thread(target=winner), threading.Thread(target=loser)]
    [x.start() for x in ts]; [x.join() for x in ts]
    assert len(calls) == 1, calls
    assert {r[0] for r in results} == {"card-hb"}
    os.unlink(path)

def test_stale_claim_takeover_after_heartbeat_stops():
    import tempfile, os, time
    path = tempfile.mktemp(suffix=".db")
    conn = sqlite3.connect(path)
    ensure_idempotency_table(conn)
    key = idempotency_key("evt-stale", "hub", "mirror")
    old = time.time() - 100
    conn.execute("INSERT INTO idempotency_keys(idem_key,result_id,owner,created_at,heartbeat_at,status) VALUES(?,NULL,'dead',?,?,'claimed')", (key, old, old))
    conn.commit()
    rid, created = guard_create(conn, "evt-stale", "hub", "mirror", lambda: "card-new", lease_secs=1)
    assert (rid, created) == ("card-new", True)
    os.unlink(path)

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
