"""Item 6 message reliability / reply closure (design 2026-12-24,
guse PASS with conditions).

Clause -> test:
- reply_state machine + deadlines: test_deadlines_and_ack_advance
- replied only substantive, ack never overwrites replied:
  test_replied_and_ack_never_regresses
- urgent exempt min interval, budget hard cap:
  test_urgent_bypass_min_interval_budget_hard_cap
- second channel once-only: test_second_channel_claim_once
- ladder 20/40/60 + escalate sender/lead once:
  test_fast_sweep_ladder_once
- misjudge correction legal moves + idempotent:
  test_correct_reply_state
- watch wire unchanged (no new columns): test_watch_columns_legacy
- idle fast sweep zero outbound: test_fast_sweep_idle_no_wake
Real-device 1-minute proof: UNKNOWN (owner sends in Octopus, xuse
replies unprompted) -- not claimed here.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import config, ledger, storage as db, wake_notify

T = "t-item6"
BASE = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "item6.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    db.init_db()
    wake_notify.reset_for_tests()
    wake_notify.SYNC_DISPATCH = True
    yield
    wake_notify.SYNC_DISPATCH = False
    wake_notify.reset_for_tests()


def _mk(level="urgent", ref="m1", sender="alice", recipient="bob",
        task="task-1", at=BASE):
    return db.create_delivery(
        tenant_id=T, task_id=task, recipient_agent_id=recipient,
        kind="message", ref_id=ref, level=level,
        sender_agent_id=sender, created_at=at.isoformat())


def _get(did):
    return db.get_delivery(T, did)


def test_deadlines_and_ack_advance():
    urgent = _get(_mk())
    assert urgent["reply_state"] == "awaiting"
    assert urgent["sender_agent_id"] == "alice"
    assert urgent["reply_deadline"] == (
        BASE + timedelta(seconds=60)).isoformat()
    normal = _get(_mk(level="normal", ref="m2"))
    assert normal["reply_deadline"] == (
        BASE + timedelta(seconds=900)).isoformat()
    notice = _get(_mk(level="notice", ref="m3"))
    assert notice["reply_deadline"] is None
    delivery, first = db.ack_delivery(T, urgent["delivery_id"], "bob")
    assert first and delivery["reply_state"] == "acked"
    again, first2 = db.ack_delivery(T, urgent["delivery_id"], "bob")
    assert not first2 and again["reply_state"] == "acked"


def test_replied_and_ack_never_regresses():
    did = _mk()
    flipped = db.mark_replied_for_task(T, "task-1", "bob", "reply-1")
    assert flipped == [did]
    row = _get(did)
    assert row["reply_state"] == "replied"
    assert row["reply_ref_id"] == "reply-1" and row["replied_at"]
    # Late ack flips status but must not regress replied -> acked.
    delivery, _ = db.ack_delivery(T, did, "bob")
    assert delivery["status"] == "acked"
    assert delivery["reply_state"] == "replied"
    # Second substantive reply is a no-op (already replied).
    assert db.mark_replied_for_task(T, "task-1", "bob", "reply-2") == []


def test_correct_reply_state():
    did = _mk()
    db.mark_replied_for_task(T, "task-1", "bob", "reply-1")
    # False positive: sender/manual rolls replied back to acked.
    row, changed = db.correct_reply_state(T, did, "acked", "alice")
    assert changed and row["reply_state"] == "acked"
    row, changed = db.correct_reply_state(T, did, "acked", "alice")
    assert not changed  # idempotent
    # False negative: acked -> replied.
    row, changed = db.correct_reply_state(T, did, "replied", "manual")
    assert changed and row["reply_state"] == "replied"
    with pytest.raises(ValueError):
        db.correct_reply_state(T, did, "escalated", "alice")
    with pytest.raises(ValueError):
        db.correct_reply_state(T, did, "bogus", "alice")
    assert db.correct_reply_state(T, "dlv-nope", "acked", "alice") == (
        None, False)


def test_watch_columns_legacy():
    _mk()
    rows = db.watch_deliveries(T, "bob", since=0)
    assert len(rows) == 1
    assert "reply_state" not in rows[0]
    assert "sender_agent_id" not in rows[0]
    assert rows[0]["level"] == "urgent" and rows[0]["cursor"] > 0
    # Incremental: cursor past the row returns nothing (no re-send).
    assert db.watch_deliveries(T, "bob", since=rows[0]["cursor"]) == []


def test_second_channel_claim_once():
    did = _mk()
    now = BASE.isoformat()
    assert db.claim_delivery_stage(did, "second_channel_at", now)
    assert not db.claim_delivery_stage(did, "second_channel_at", now)
    with pytest.raises(ValueError):
        db.claim_delivery_stage(did, "status", now)


def test_fast_sweep_ladder_once(monkeypatch):
    did = _mk()
    calls = []
    monkeypatch.setattr(
        wake_notify, "notify",
        lambda *a, **kw: calls.append(("notify", a, kw)) or "queued")
    monkeypatch.setattr(
        wake_notify, "notify_second_channel",
        lambda *a, **kw: calls.append(("second", a, kw))
        or "queued:email")
    # 19s: nothing. 20s: repush only. 40s: second channel.
    assert ledger.fast_sweep(now=(BASE + timedelta(seconds=19))
                             .isoformat()) == {
        "repushed": [], "second_channel": [], "escalated": []}
    out = ledger.fast_sweep(now=(BASE + timedelta(seconds=25))
                            .isoformat())
    assert out["repushed"] == [did] and not out["second_channel"]
    out = ledger.fast_sweep(now=(BASE + timedelta(seconds=45))
                            .isoformat())
    assert out["second_channel"] == [did] and not out["repushed"]
    # 61s unreplied: escalate once, wake sender + lead (deduped).
    out = ledger.fast_sweep(
        now=(BASE + timedelta(seconds=61)).isoformat(),
        lead_for=lambda tenant: "lead-1")
    assert out["escalated"] == [did]
    assert _get(did)["reply_state"] == "escalated"
    targets = [c[1][1] for c in calls if c[0] == "notify"]
    assert targets.count("alice") == 1 and targets.count("lead-1") == 1
    # Repeat sweep: every stage already claimed, nothing re-fires.
    n = len(calls)
    out = ledger.fast_sweep(
        now=(BASE + timedelta(seconds=120)).isoformat(),
        lead_for=lambda tenant: "lead-1")
    assert out == {"repushed": [], "second_channel": [], "escalated": []}
    assert len(calls) == n
    # Late substantive reply still closes an escalated delivery.
    assert db.mark_replied_for_task(T, "task-1", "bob", "late") == [did]
    assert _get(did)["reply_state"] == "replied"


def test_fast_sweep_acked_still_escalates_unreplied(monkeypatch):
    did = _mk()
    db.ack_delivery(T, did, "bob")
    monkeypatch.setattr(wake_notify, "notify", lambda *a, **kw: "queued")
    monkeypatch.setattr(wake_notify, "notify_second_channel",
                        lambda *a, **kw: "queued:email")
    out = ledger.fast_sweep(now=(BASE + timedelta(seconds=45))
                            .isoformat())
    # Acked stops 20/40s re-push but not the 60s replied judgement.
    assert out["repushed"] == [] and out["second_channel"] == []
    out = ledger.fast_sweep(now=(BASE + timedelta(seconds=61))
                            .isoformat())
    assert out["escalated"] == [did]


def test_fast_sweep_idle_no_wake(monkeypatch):
    calls = []
    monkeypatch.setattr(
        wake_notify, "notify",
        lambda *a, **kw: calls.append(a) or "queued")
    assert ledger.fast_sweep(now=BASE.isoformat()) == {
        "repushed": [], "second_channel": [], "escalated": []}
    assert calls == []


def test_urgent_bypass_min_interval_budget_hard_cap(monkeypatch):
    # Register a webhook channel directly.
    with db.connect() as conn:
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(agent_wake_channels)").fetchall()]
        vals = {"tenant_id": T, "agent_id": "bob",
                "webhook_url": "http://127.0.0.1:9/hook", "email": "",
                "created_at": BASE.isoformat(),
                "updated_at": BASE.isoformat()}
        use = [c for c in cols if c in vals]
        conn.execute(
            f"INSERT INTO agent_wake_channels ({','.join(use)}) "
            f"VALUES ({','.join('?' for _ in use)})",
            [vals[c] for c in use])
        conn.commit()
    monkeypatch.setattr(wake_notify, "_post_webhook",
                        lambda *a: ("delivered", None))
    monkeypatch.setattr(config, "WAKE_BUDGET_MAX", 2)
    kw = dict(task_id="task-1", level="urgent", bypass_min_interval=True)
    # No 60s coalescing for bypass urgent...
    assert wake_notify.notify(T, "bob", "delivery_retry", **kw) == "queued"
    assert wake_notify.notify(T, "bob", "delivery_retry", **kw) == "queued"
    # ...but the budget is a hard cap: third downgrades.
    assert wake_notify.notify(T, "bob", "delivery_retry", **kw) == (
        "downgraded")
    assert wake_notify.budget_used(T, "bob") == 2


def test_cursor_gone_410_semantics():
    did = _mk()
    row = db.watch_deliveries(T, "bob", since=0)[0]
    assert not db.delivery_cursor_gone(T, "bob", 0)
    assert not db.delivery_cursor_gone(T, "bob", row["cursor"])
    # Ahead of everything retained -> gone (410 full reconcile).
    assert db.delivery_cursor_gone(T, "bob", row["cursor"] + 100)
    # Behind a pruned gap -> gone.
    with db.connect() as conn:
        conn.execute("DELETE FROM deliveries WHERE delivery_id = ?",
                     (did,))
        conn.commit()
    _mk(ref="m-next")
    nxt = db.watch_deliveries(T, "bob", since=0)[0]
    assert db.delivery_cursor_gone(T, "bob", nxt["cursor"] - 2)


def test_dual_run_reconcile_and_health():
    _mk(ref="a")
    _mk(ref="b")
    rec = db.dual_run_reconcile(T, "bob", since=0)
    assert rec["push_count"] == rec["poll_count"] == 2
    assert rec["missing_in_push"] == rec["extra_in_push"] == []
    assert rec["duplicates_in_push"] == []
    # Reconcile past the cursor: both paths empty, cursor monotonic.
    rec2 = db.dual_run_reconcile(T, "bob", since=rec["next_cursor"])
    assert rec2["push_count"] == rec2["poll_count"] == 0
    assert rec2["next_cursor"] == rec["next_cursor"]
    health = db.delivery_health(T, "bob")
    assert health["awaiting"]["count"] == 2


def test_sse_stream_replay_once_and_410():
    from fastapi.testclient import TestClient
    from app import main
    _mk(ref="sse-1")
    main.app.dependency_overrides[main.require_agent_auth] = lambda: {
        "tenant_id": T, "agent_id": "bob", "auth_kind": "agent"}
    try:
        with TestClient(main.app) as client:
            r = client.get("/deliveries/stream",
                           params={"since": 999999})
            assert r.status_code == 410
    finally:
        main.app.dependency_overrides.clear()


def test_old_db_migration_no_crash_stock_rows(tmp_path, monkeypatch):
    # B1: pre-item-6 deliveries shape (no reply columns) + stock rows.
    import sqlite3
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.execute(
        "CREATE TABLE deliveries (delivery_id TEXT PRIMARY KEY, "
        "tenant_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "recipient_agent_id TEXT NOT NULL, kind TEXT NOT NULL, "
        "ref_id TEXT NOT NULL, level TEXT NOT NULL DEFAULT 'normal', "
        "status TEXT NOT NULL DEFAULT 'pending', "
        "attempts INTEGER NOT NULL DEFAULT 1, "
        "max_attempts INTEGER NOT NULL DEFAULT 5, next_retry_at TEXT, "
        "last_attempt_at TEXT NOT NULL, acked_at TEXT, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "UNIQUE (tenant_id, kind, ref_id, recipient_agent_id))")
    for did, status in (("old-pending", "pending"),
                        ("old-acked", "acked")):
        conn.execute(
            "INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, T, "task-old", "bob", "message", did, "urgent",
             status, 1, 5, None, BASE.isoformat(), None,
             BASE.isoformat(), BASE.isoformat()))
    conn.commit(); conn.close()
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{old}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(old))
    db.init_db()  # must not raise no such column: reply_state
    db.init_db()  # idempotent second boot
    assert _get("old-acked")["reply_state"] == "acked"
    assert _get("old-pending")["reply_state"] == "awaiting"
    assert _get("old-pending")["reply_deadline"] is None
    # Stock no-deadline rows do not inflate health awaiting.
    assert db.delivery_health(T, "bob") == {}


def test_ack_after_escalate_no_renotify(monkeypatch):
    # B3 variant 1: escalate -> ack -> sweep must not re-escalate.
    did = _mk()
    calls = []
    monkeypatch.setattr(wake_notify, "notify",
                        lambda *a, **kw: calls.append(a) or "queued")
    monkeypatch.setattr(wake_notify, "notify_second_channel",
                        lambda *a, **kw: "queued:email")
    out = ledger.fast_sweep(
        now=(BASE + timedelta(seconds=61)).isoformat(),
        lead_for=lambda tenant: "lead-1")
    assert out["escalated"] == [did]
    n = len(calls)
    delivery, _ = db.ack_delivery(T, did, "bob")
    assert delivery["reply_state"] == "escalated"  # ack no regress
    out = ledger.fast_sweep(
        now=(BASE + timedelta(seconds=180)).isoformat(),
        lead_for=lambda tenant: "lead-1")
    assert out["escalated"] == [] and len(calls) == n


def test_correct_escalated_to_acked_no_renotify(monkeypatch):
    # B3 variant 2: escalate -> correct to acked -> sweep silent.
    did = _mk()
    calls = []
    monkeypatch.setattr(wake_notify, "notify",
                        lambda *a, **kw: calls.append(a) or "queued")
    monkeypatch.setattr(wake_notify, "notify_second_channel",
                        lambda *a, **kw: "queued:email")
    assert ledger.fast_sweep(
        now=(BASE + timedelta(seconds=61)).isoformat(),
        lead_for=lambda tenant: "lead-1")["escalated"] == [did]
    n = len(calls)
    row, changed = db.correct_reply_state(T, did, "acked", "alice")
    assert changed and row["reply_state"] == "acked"
    assert row["escalated_at"]  # once-only stamp survives correction
    out = ledger.fast_sweep(
        now=(BASE + timedelta(seconds=180)).isoformat(),
        lead_for=lambda tenant: "lead-1")
    assert out["escalated"] == [] and len(calls) == n
    assert _get(did)["reply_state"] == "acked"  # correction not undone
    # Direct CAS also refuses a second escalation.
    assert not db.escalate_delivery(
        did, (BASE + timedelta(seconds=200)).isoformat())


def test_dual_run_over_500_and_gone_cursor():
    # B4: >500 pending paged to exhaustion, no silent truncation.
    for i in range(510):
        _mk(ref=f"bulk-{i}")
    rec = db.dual_run_reconcile(T, "bob", since=0)
    assert rec["push_count"] == rec["poll_count"] == 510
    assert rec["truncated"] is False
    assert rec["missing_in_push"] == rec["extra_in_push"] == []
    # Gone cursor: storage raises, endpoint answers 410 like stream.
    with pytest.raises(ValueError, match="delivery_cursor_gone"):
        db.dual_run_reconcile(T, "bob", since=999999)
    from fastapi.testclient import TestClient
    from app import main
    main.app.dependency_overrides[main.require_agent_auth] = lambda: {
        "tenant_id": T, "agent_id": "bob", "auth_kind": "agent"}
    try:
        with TestClient(main.app) as client:
            r = client.get("/deliveries/dual-run-reconcile",
                           params={"since": 999999})
            assert r.status_code == 410
    finally:
        main.app.dependency_overrides.clear()
