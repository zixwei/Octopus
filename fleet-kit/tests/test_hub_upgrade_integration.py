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

# ---------- B1/B2/minor pins (wuse FAIL) ----------
def _load_wired_modules():
    """Load named_acks/secret_vault by path with stub app.* deps, so pins
    run locally and in-repo without touching a real Hub DB."""
    import importlib.util, os, sys, tempfile, types
    here = os.path.dirname(os.path.abspath(__file__))
    cand = [here, os.path.join(here, "..", "app")]
    appdir = next(d for d in cand if os.path.exists(os.path.join(d, "named_acks.py")))
    dbpath = tempfile.mktemp(suffix=".db")
    storage = types.ModuleType("app.storage")
    def _connect():
        c = sqlite3.connect(dbpath, timeout=10); c.row_factory = sqlite3.Row
        return c
    storage.connect = _connect
    storage.list_agents = lambda tenant_id=None: [
        {"agent_id": a, "name": a, "status": "Active"} for a in ("alice", "bob", "carol")]
    storage.insert_ledger_in_txn = lambda conn, **kw: None
    storage.SECRET_EXPIRY_KEEP = object()
    storage.list_granted_secrets = lambda t, a: [
        {"name": "granted-one", "updated_at": "2026-12-25T00:00:00Z", "expires_at": None}]
    storage.get_granted_secret = lambda t, n, a: (
        {"name": n, "expires_at": None} if n == "granted-one" else None)
    app = types.ModuleType("app"); app.__path__ = []
    mentions = types.ModuleType("app.mentions")
    mentions.is_all_alias = lambda t: t.lower() in ("all", "everyone")
    mentions.strip_non_mention_spans = lambda t: t
    config = types.ModuleType("app.config"); config.DATABASE_PATH = dbpath
    messaging = types.ModuleType("app.messaging")
    messaging.now_iso = lambda: "2026-12-25T00:00:00Z"
    integ = types.ModuleType("app.hub_upgrade_integration")
    for n in ("guard_create", "onboarding_defaults", "check_tenant_access",
              "ensure_idempotency_table", "idempotency_key"):
        setattr(integ, n, globals()[n])
    crypto = types.ModuleType("cryptography"); exc = types.ModuleType("cryptography.exceptions")
    class InvalidTag(Exception): pass
    exc.InvalidTag = InvalidTag
    haz = types.ModuleType("cryptography.hazmat"); prim = types.ModuleType("cryptography.hazmat.primitives")
    ciph = types.ModuleType("cryptography.hazmat.primitives.ciphers"); aead = types.ModuleType("cryptography.hazmat.primitives.ciphers.aead")
    aead.AESGCM = object
    saved = {}
    mods = {"app": app, "app.storage": storage, "app.mentions": mentions,
            "app.config": config, "app.messaging": messaging,
            "app.hub_upgrade_integration": integ, "cryptography": crypto,
            "cryptography.exceptions": exc, "cryptography.hazmat": haz,
            "cryptography.hazmat.primitives": prim,
            "cryptography.hazmat.primitives.ciphers": ciph,
            "cryptography.hazmat.primitives.ciphers.aead": aead}
    for k, v in mods.items():
        saved[k] = sys.modules.get(k); sys.modules[k] = v
    try:
        out = {}
        for name in ("named_acks", "secret_vault"):
            spec = importlib.util.spec_from_file_location(
                f"pin_{name}", os.path.join(appdir, name + ".py"))
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            out[name] = mod
        return out["named_acks"], out["secret_vault"], dbpath
    finally:
        for k, v in saved.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v

def test_mirror_subset_then_expanded_books_delta_only():
    na, _sv, dbpath = _load_wired_modules()
    import os
    payload = {"message_ref": "m1", "sender": "carol",
               "original_at": "2026-12-25T00:00:00Z", "for": ["alice"]}
    r1 = na.mirror("t1", payload)
    assert r1["booked"] == ["alice"] and r1["idempotent_replay"] is False, r1
    r2 = na.mirror("t1", {**payload, "for": ["alice", "bob"]})
    assert r2["booked"] == ["bob"], r2  # delta only, B not swallowed
    r3 = na.mirror("t1", {**payload, "for": ["alice", "bob"]})
    assert r3["booked"] == [] and r3["idempotent_replay"] is True, r3
    os.path.exists(dbpath) and os.unlink(dbpath)

def test_presence_connection_defaults_pin():
    na, _sv, dbpath = _load_wired_modules()
    import os
    view = na.presence_view("t1")
    entries = view["core"] + view["others"]
    assert entries, view
    for e in entries:
        d = e["connection_defaults"]
        assert d["connection"] == "push_sse" and d["watchdog"] is False \
            and d["polling"] is False and d["agent"] == e["agent_id"], e
    os.path.exists(dbpath) and os.unlink(dbpath)

def test_vault_requester_missing_cross_same_shape():
    _na, sv, dbpath = _load_wired_modules()
    import os
    for req in (None, "", "other-tenant", 123):
        for fn in (lambda: sv.list_for_agent("t1", "alice", req),
                   lambda: sv.get_for_agent("t1", "alice", "granted-one", req)):
            try:
                fn(); assert False, req
            except sv.VaultError as e:
                assert str(e) == "secret_not_granted", (req, e)
            except PermissionError:
                assert False, f"raw PermissionError leaked for {req!r}"
    # omitted requester also fails closed (no tautology default)
    try:
        sv.list_for_agent("t1", "alice"); assert False
    except sv.VaultError as e:
        assert str(e) == "secret_not_granted"
    os.path.exists(dbpath) and os.unlink(dbpath)

def test_vault_same_tenant_granted_normal():
    _na, sv, dbpath = _load_wired_modules()
    import os
    rows = sv.list_for_agent("t1", "alice", requester_tenant_id="t1")
    assert [r["name"] for r in rows] == ["granted-one"], rows
    sv.current_master_key = lambda: b"k" * 32
    sv._old_master_keys = lambda: []
    sv._decrypt = lambda keys, t, n, row: "plain-value"
    assert sv.get_for_agent("t1", "alice", "granted-one",
                            requester_tenant_id="t1") == "plain-value"
    os.path.exists(dbpath) and os.unlink(dbpath)

def test_guard_nonstring_result_rejected():
    for bad in (0, False, b"card", 123, "  "):
        conn = sqlite3.connect(":memory:")
        try:
            guard_create(conn, "evt-bad", "hub", "mirror", lambda bad=bad: bad)
            assert False, bad
        except ValueError:
            pass
        assert conn.execute("SELECT result_id FROM idempotency_keys").fetchone() is None
        rid, created = guard_create(conn, "evt-bad", "hub", "mirror", lambda: "card-ok")
        assert (rid, created) == ("card-ok", True)

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
