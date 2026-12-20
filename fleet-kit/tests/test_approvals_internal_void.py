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
