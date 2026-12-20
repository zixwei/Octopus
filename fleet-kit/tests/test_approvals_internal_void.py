"""Internal-messaging backlog void + send_message always-allow."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import approvals as svc
from app import config, storage


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "void.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


def test_send_message_always_allow_eligible():
    assert svc.always_allow_eligible("rest.send_message")
    assert svc.always_allow_eligible("mcp.send_message")
    assert not svc.always_allow_eligible("fleet.action_card")


def test_void_only_pending_internal_messaging():
    svc.request_approval("t", "rest.send_message", "m1", "cue")
    svc.request_approval("t", "rest.group_send", "m2", "muse")
    keep = svc.request_approval("t", "fleet.action_card", "c1", "muse")
    done = svc.request_approval("t", "rest.send_message", "m3", "cue")
    svc.decide_approval("t", done["approval_id"], True, "owner")
    assert svc.void_pending_internal_messaging() == 2
    assert svc.void_pending_internal_messaging() == 0
    rows = {r["target"]: r["status"]
            for r in svc.list_approvals(tenant_id="t")}
    assert rows == {"m1": "denied", "m2": "denied",
                    "c1": "pending", "m3": "granted"}
    assert svc.get_approval(keep["approval_id"])["status"] == "pending"


def _decided_events(tenant_id="t"):
    import json
    return [
        json.loads(r["envelope_json"])
        for r in storage.list_hub_events_after(0, tenant_id=tenant_id)
        if r["event_type"] == "approval.decided"
    ]


def test_void_emits_decided_event_per_row():
    # wuse B1 (PR #354): bulk void must leave the same audit trail as
    # single decisions -- one approval.decided event per voided row,
    # none for kept/already-decided rows, none on the idempotent
    # second run.
    a = svc.request_approval("t", "rest.send_message", "m1", "cue",
                             reason="hi")
    b = svc.request_approval("t", "rest.group_send", "m2", "muse")
    svc.request_approval("t", "fleet.action_card", "c1", "muse")
    done = svc.request_approval("t", "rest.send_message", "m3", "cue")
    svc.decide_approval("t", done["approval_id"], True, "owner")
    before = _decided_events()
    assert len(before) == 1  # only the single granted decision
    assert svc.void_pending_internal_messaging() == 2
    events = _decided_events()
    assert len(events) == 3
    voided = {e["payload"]["approval_id"]: e for e in events[1:]}
    assert set(voided) == {a["approval_id"], b["approval_id"]}
    for e in voided.values():
        assert e["payload"]["decision"] == "denied"
        assert e["payload"]["decided_by"] == (
            "system:internal-messaging-void")
        assert e["recipient_agent_id"] == "console"
        # target is not a task of tenant t -> task_id falls back to
        # the approval_id, same as set_approval_decision.
        assert e["task_id"] == e["payload"]["approval_id"]
    assert voided[a["approval_id"]]["payload"]["reason"] == "hi"
    # Idempotent second run: voids zero, emits nothing.
    assert svc.void_pending_internal_messaging() == 0
    assert len(_decided_events()) == 3


def test_void_event_set_equals_voided_set_under_concurrent_swap():
    # wuse B1-R2 (PR #354): count-preserving swap -- A granted and a
    # new pending internal row B inserted while the void runs -- must
    # not give A a denied audit event or leave B voided without one.
    # The swap transaction holds the write lock; the void must
    # serialize behind it (BEGIN IMMEDIATE) and emit events only for
    # the UPDATE ... RETURNING set it actually voided.
    import threading

    a = svc.request_approval("t", "rest.send_message", "mA", "cue")
    c = svc.request_approval("t", "rest.group_send", "mC", "muse")
    holder = storage.connect()
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "UPDATE approvals SET status='granted', decided_by='owner' "
        "WHERE approval_id=?", (a["approval_id"],))
    holder.execute(
        "INSERT INTO approvals (approval_id, tenant_id, operation, "
        "target, status, requested_by, reason, created_at) VALUES "
        "(?, 't', 'rest.send_message', 'mB', 'pending', 'cue', '', "
        "'2026-12-20T00:00:00Z')", ("appr-b-swap",))
    result = {}
    t = threading.Thread(
        target=lambda: result.__setitem__(
            "n", svc.void_pending_internal_messaging()))
    t.start()
    t.join(timeout=0.5)
    assert t.is_alive(), "void ran past a held write lock (no BEGIN IMMEDIATE)"
    holder.commit()
    holder.close()
    t.join(timeout=10)
    assert not t.is_alive()
    assert result["n"] == 2  # B and C, not A
    rows = {r["target"]: r["status"]
            for r in svc.list_approvals(tenant_id="t")}
    assert rows == {"mA": "granted", "mB": "denied", "mC": "denied"}
    denied_events = {
        e["payload"]["approval_id"]
        for e in _decided_events()
        if e["payload"]["decision"] == "denied"
    }
    assert denied_events == {"appr-b-swap", c["approval_id"]}
    assert a["approval_id"] not in denied_events


def test_concurrent_voids_emit_one_event_per_row():
    # Two voids racing: serialized by BEGIN IMMEDIATE; together they
    # void each row once and emit exactly one event per row.
    import threading

    ids = {
        svc.request_approval("t", "rest.send_message", f"m{i}", "cue")
        ["approval_id"]
        for i in range(6)
    }
    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(
                svc.void_pending_internal_messaging()))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert sum(results) == 6
    denied_events = [
        e["payload"]["approval_id"]
        for e in _decided_events()
        if e["payload"]["decision"] == "denied"
    ]
    assert sorted(denied_events) == sorted(ids)
