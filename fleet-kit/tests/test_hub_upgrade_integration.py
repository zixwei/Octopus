import sqlite3
from hub_upgrade_integration import *

def test_guard_replay_10x_one_create():
    conn = sqlite3.connect(":memory:")
    calls = []
    results = [guard_create(conn, "evt1", "hub", "mirror", lambda: calls.append(1) or "card-1")[0] for _ in range(10)]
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

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
