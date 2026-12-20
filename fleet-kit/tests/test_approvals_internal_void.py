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
