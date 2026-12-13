"""Nine-state task cards (0.1.53): 待领/待接手/已领/进行中/卡住/待审/
完成/挂起/作废, claim conflict, lease declare/renew/expire-return,
handoff snapshot, deliver -> 待审, dispatcher/reviewer-only complete,
illegal transitions, legacy status migration, concurrent claim.

Board-level tests run against octopus.fleet directly; HTTP tests reuse
the fleet-wiring fixture shape (per-tenant board, agent keys act as
themselves). Participant isolation: another tenant's key sees an empty
board and cannot claim/complete this tenant's card.
"""
import importlib.util
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from octopus.fleet import Board, FleetError
from octopus.fleet.models import (
    LEGACY_STATUS_MAP, TASK_STATUS_LABELS, TaskStatus, migrate_task_status)
from octopus.fleet.store import _dec_board, _enc_board

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-researcher": {"agent_id": "researcher", "tenant_id": "tenant-a"},
    "key-reviewer": {"agent_id": "reviewer", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
OTHER_TENANT = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
RESEARCHER = {"X-API-Key": "key-researcher"}
REVIEWER = {"X-API-Key": "key-reviewer"}


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def tick(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "task-states.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-states"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield db_path


@pytest.fixture
def clock(monkeypatch):
    from app import fleet

    c = Clock()
    monkeypatch.setattr(fleet, "_utc_now", c)
    return c


@pytest.fixture
def client(clock):
    from app.main import app

    c = TestClient(app)
    for agent_id in ("coder", "researcher", "reviewer"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"states-sub-{agent_id}")
    return c


def _add(client, task_id, **extra):
    r = client.post("/fleet/tasks", json={"task_id": task_id, "title": "t", **extra},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _task(client, task_id, headers=ADMIN):
    board = client.get("/fleet/board", headers=headers).json()
    return next(t for t in board["tasks"] if t["task_id"] == task_id)


# ------------------------------------------------------------------ board

def test_nine_states_labels_and_legacy_migration():
    assert [s.value for s in TaskStatus] == [
        "open", "pending_handoff", "claimed", "in_progress", "blocked",
        "in_review", "done", "suspended", "void"]
    assert [TASK_STATUS_LABELS[s] for s in TaskStatus] == [
        "待领", "待接手", "已领", "进行中", "卡住", "待审", "完成", "挂起", "作废"]
    assert migrate_task_status("submitted") is TaskStatus.OPEN
    assert migrate_task_status("working") is TaskStatus.IN_PROGRESS
    assert migrate_task_status("completed") is TaskStatus.DONE
    assert migrate_task_status("failed") is TaskStatus.OPEN
    assert migrate_task_status("cancelled") is TaskStatus.VOID
    assert migrate_task_status("待接手") is TaskStatus.PENDING_HANDOFF
    assert LEGACY_STATUS_MAP["待审"] is TaskStatus.IN_REVIEW
    with pytest.raises(ValueError):
        migrate_task_status("nonsense")


def test_legacy_board_json_decodes_and_migrates():
    b = Board(clock=Clock())
    b.add_task("T-1", "x", dispatcher="user", reviewer="rev")
    state = _enc_board(b)
    # Simulate a pre-nine-state row: legacy status, no new fields.
    state["tasks"]["T-1"]["status"] = "submitted"
    for k in ("dispatcher", "reviewer", "assignee"):
        del state["tasks"]["T-1"][k]
    b2 = Board(clock=Clock())
    _dec_board(b2, state)
    assert b2.tasks["T-1"].status is TaskStatus.OPEN
    assert b2.tasks["T-1"].dispatcher is None


def test_concurrent_claim_only_one_wins():
    b = Board(clock=Clock())
    b.add_task("T-1", "x", dispatcher="user")
    results = []

    def claim(i):
        try:
            results.append(("ok", b.claim("T-1", f"agent-{i}")))
        except FleetError as e:
            results.append(("conflict", str(e)))

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(10)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) == 1 and oks[0][1] == "T-1#1"
    assert len(b.tasks["T-1"].attempts) == 1


def test_board_handoff_designated_only_and_snapshot_required():
    c = Clock()
    b = Board(clock=c)
    b.add_task("T-1", "x", dispatcher="user", reviewer="rev")
    a = b.claim("T-1", "coder", lease=timedelta(minutes=30))
    assert b.tasks["T-1"].lease_expires == c.t + timedelta(minutes=30)
    with pytest.raises(FleetError):  # snapshot incomplete
        b.handoff("T-1", "coder", "wuse", {"goal": "g"})
    b.handoff("T-1", "coder", "wuse",
              {"goal": "g", "acceptance": ["a"], "done": ["d"],
               "blocker": "none", "next_steps": ["n"]})
    t = b.tasks["T-1"]
    assert t.status is TaskStatus.PENDING_HANDOFF and t.assignee == "wuse"
    assert t.holder is None and t.lease_expires is None
    assert t.attempts[0].status.value == "released"  # record kept
    with pytest.raises(FleetError):  # not the designated holder
        b.claim("T-1", "researcher")
    assert b.claim("T-1", "wuse") == "T-1#2"
    assert b.tasks["T-1"].snapshot.goal == "g"


def test_board_return_expired_keeps_attempts_and_illegal_transitions():
    c = Clock()
    b = Board(clock=c)
    b.add_task("T-1", "x", dispatcher="user", reviewer="rev")
    with pytest.raises(FleetError):  # open -> done is illegal
        b.transition("T-1", "done", "user")
    a = b.claim("T-1", "coder")
    with pytest.raises(FleetError):  # lease still live
        b.return_expired("T-1", "researcher")
    c.tick(minutes=61)
    assert b.return_expired("T-1", "researcher") is True
    t = b.tasks["T-1"]
    assert t.status is TaskStatus.OPEN and t.holder is None
    assert [x.status.value for x in t.attempts] == ["expired"]
    # suspend / resume / void through the validated transition verb
    b.transition("T-1", "suspended", "user")
    assert b.tasks["T-1"].status is TaskStatus.SUSPENDED
    with pytest.raises(FleetError):  # suspended cannot be claimed
        b.claim("T-1", "coder")
    b.transition("T-1", "open", "user")
    b.transition("T-1", "void", "user")
    with pytest.raises(FleetError):  # void is terminal
        b.transition("T-1", "open", "user")


# ------------------------------------------------------------------- HTTP

def test_http_full_lifecycle_and_complete_guard(client, clock):
    t = _add(client, "T-100", reviewer="reviewer")
    assert t["status"] == "open" and t["status_label"] == "待领"
    assert t["dispatcher"] == "user" and t["reviewer"] == "reviewer"

    r = client.post("/fleet/tasks/T-100/claim", json={"lease_minutes": 30},
                    headers=CODER)
    assert r.status_code == 200, r.text
    attempt = r.json()["attempt_id"]
    assert r.json()["task"]["status_label"] == "已领"
    assert r.json()["task"]["lease_minutes"] == 30
    # already claimed -> conflict
    r2 = client.post("/fleet/tasks/T-100/claim", json=None, headers=RESEARCHER)
    assert r2.status_code == 409

    clock.tick(minutes=20)
    hb = client.post("/fleet/heartbeat",
                     json={"status": "working", "attempt_id": attempt,
                           "progress": "half"}, headers=CODER)
    assert hb.status_code == 200, hb.text
    t = _task(client, "T-100")
    assert t["status"] == "in_progress" and t["status_label"] == "进行中"
    # heartbeat renewed the declared 30-min lease from now
    assert t["lease_expires"].startswith("2026-12-13T08:50")

    # deliver -> 待审, never done by itself
    d = client.post(f"/fleet/attempts/{quote(attempt, safe='')}/deliver",
                    json={"output_ref": "pr#1"}, headers=CODER)
    assert d.status_code == 200 and d.json()["in_review"] is True
    assert _task(client, "T-100")["status_label"] == "待审"
    # executor cannot complete; a bystander agent cannot either
    assert client.post("/fleet/tasks/T-100/complete", json={},
                       headers=CODER).status_code == 409
    assert client.post("/fleet/tasks/T-100/complete", json={},
                       headers=RESEARCHER).status_code == 409
    # reviewer （验收方） completes
    done = client.post("/fleet/tasks/T-100/complete", json={"reason": "ok"},
                       headers=REVIEWER)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "done" and done.json()["status_label"] == "完成"
    # terminal: no way back
    assert client.post("/fleet/tasks/T-100/transition",
                       json={"target": "open"}, headers=ADMIN).status_code == 409


def test_http_handoff_pending_and_illegal_transition(client):
    _add(client, "T-101", reviewer="reviewer", assignee="researcher")
    t = _task(client, "T-101")
    assert t["status"] == "pending_handoff" and t["status_label"] == "待接手"
    assert t["assignee"] == "researcher"
    # only the designated holder may claim
    assert client.post("/fleet/tasks/T-101/claim", json=None,
                       headers=CODER).status_code == 409
    r = client.post("/fleet/tasks/T-101/claim", json=None, headers=RESEARCHER)
    assert r.status_code == 200, r.text
    attempt = r.json()["attempt_id"]
    # handoff onward with a full snapshot
    h = client.post("/fleet/tasks/T-101/handoff", json={
        "to": "coder", "note": "your turn",
        "snapshot": {"goal": "g", "acceptance": ["a"], "done": ["d"],
                     "blocker": "none", "next_steps": ["n"]}},
        headers=RESEARCHER)
    assert h.status_code == 200, h.text
    assert h.json()["status"] == "pending_handoff" and h.json()["assignee"] == "coder"
    assert h.json()["snapshot"]["goal"] == "g"
    assert h.json()["attempts"][0]["status"] == "released"
    # illegal: pending_handoff -> done
    assert client.post("/fleet/tasks/T-101/transition",
                       json={"target": "done"}, headers=ADMIN).status_code == 409
    # suspend + resume via transition
    assert client.post("/fleet/tasks/T-101/transition",
                       json={"target": "suspended"}, headers=ADMIN).status_code == 200
    assert _task(client, "T-101")["status_label"] == "挂起"
    assert client.post("/fleet/tasks/T-101/transition",
                       json={"target": "open"}, headers=ADMIN).status_code == 200
    assert _task(client, "T-101")["status_label"] == "待领"


def test_http_lease_expiry_return_and_tenant_isolation(client, clock):
    _add(client, "T-102", reviewer="reviewer")
    r = client.post("/fleet/tasks/T-102/claim", json={"lease_minutes": 10},
                    headers=CODER)
    assert r.status_code == 200
    # live lease cannot be returned
    assert client.post("/fleet/tasks/T-102/return-expired",
                       headers=RESEARCHER).status_code == 409
    clock.tick(minutes=11)
    ret = client.post("/fleet/tasks/T-102/return-expired", headers=RESEARCHER)
    assert ret.status_code == 200, ret.text
    assert ret.json()["returned"] is True
    t = _task(client, "T-102")
    assert t["status"] == "open" and t["holder"] is None
    assert [a["status"] for a in t["attempts"]] == ["expired"]
    # participant/tenant isolation: other tenant sees nothing, cannot act
    board_b = client.get("/fleet/board", headers=OTHER_TENANT).json()
    assert board_b["tasks"] == []
    assert client.post("/fleet/tasks/T-102/claim", json=None,
                       headers=OTHER_TENANT).status_code in (401, 404, 409)
    assert _task(client, "T-102")["status"] == "open"


# ------------------------------------------------------------ agent_connect

def _load_connect():
    script = Path(__file__).resolve().parents[1] / "scripts" / "agent_connect.py"
    spec = importlib.util.spec_from_file_location("agent_connect_states", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agent_connect_task_commands(monkeypatch, capsys):
    mod = _load_connect()
    mod.AGENT_ID = "coder"
    calls = []

    def fake(method, path, body=None, hub=None, key=None):
        calls.append((method, path, body))
        return 200, {"ok": True}

    monkeypatch.setattr(mod, "request", fake)
    assert mod.cmd_claim(SimpleNamespace(task_id="T-1", lease_minutes=45)) == 0
    assert mod.cmd_handoff(SimpleNamespace(
        task_id="T-1", to="wuse", goal="g", acceptance=["a"],
        next_steps=["n"], done=["d"], blocker="none", note=None)) == 0
    assert mod.cmd_deliver(SimpleNamespace(attempt_id="T-1#1",
                                           output_ref="pr")) == 0
    assert mod.cmd_complete(SimpleNamespace(task_id="T-1", note="ok")) == 0
    assert mod.cmd_heartbeat(SimpleNamespace(
        attempt="T-1#1", status="working", progress="half")) == 0
    paths = [c[1] for c in calls]
    assert "/fleet/tasks/T-1/claim" in paths
    assert calls[0][2] == {"lease_minutes": 45}
    assert "/fleet/tasks/T-1/handoff" in paths
    handoff_body = next(c[2] for c in calls if c[1].endswith("/handoff"))
    assert handoff_body["to"] == "wuse"
    assert handoff_body["snapshot"]["acceptance"] == ["a"]
    assert "/fleet/attempts/T-1%231/deliver" in paths
    assert "/fleet/tasks/T-1/complete" in paths
    assert "/fleet/heartbeat" in paths
    capsys.readouterr()
