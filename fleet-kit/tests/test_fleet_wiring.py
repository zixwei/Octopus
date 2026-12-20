"""P0 fleet wiring (octopus.fleet -> fleet-kit), after PR #68.

What this file proves, through the real HTTP routes:

- heartbeat + status: an agent's heartbeat renews its lease by the
  declared length; a missed lease is swept to `lost` and the task returns
  to open; a lost agent cannot heartbeat its old attempt; the board view
  shows the heartbeat table, lease expiry and in-review tasks.
- claim + lease: claim writes attempt T#k, default 60 min, max 4 h,
  rejected beyond; a stale delivery from the lost attempt never closes the
  task; the executor cannot accept its own work; expected_version CAS.
- persistence: the board survives a "restart" (fresh Board from SQLite),
  and two writers racing the same board version never both win.
- handoff snapshot: stored and capped at the package's 20 lines.
- blocked handling: Q to the user raises fleet.decision_needed; only the
  user (tenant key) may answer it; the breaker trips on the 2nd failure of
  one method; 3 failed attempts escalate to the lead agent.
- action cards: proposing one creates an approval in the EXISTING
  approvals table; an agent, the proposer and the operator cannot decide
  it; the tenant key's approve confirms the card; execute is one-use and
  exact-action only; a hand-made fleet.action_card approval is refused.
- wake discipline: fleet.wake rows only for the five reasons, addressed to
  the role; progress (claim, heartbeat) wakes nobody and notifies nobody.
- orchestration: a linked Hub task moves forward with the P0 task and its
  state stays in the Hub vocabulary.

Run:  python -m pytest tests/test_fleet_wiring.py -q
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-coder": {"agent_id": "coder", "tenant_id": "tenant-a"},
    "key-researcher": {"agent_id": "researcher", "tenant_id": "tenant-a"},
    "key-lead": {"agent_id": "lead-agent", "tenant_id": "tenant-a"},
}
OPERATOR_KEY = "op-key-fleet-0123456789abcdef"
ADMIN = {"X-API-Key": "key-a"}
OTHER_TENANT = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
RESEARCHER = {"X-API-Key": "key-researcher"}
LEAD = {"X-API-Key": "key-lead"}
OP = {"X-API-Key": OPERATOR_KEY}


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def tick(self, **kw):
        self.t += timedelta(**kw)


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fleet.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key(OPERATOR_KEY))
    monkeypatch.setenv("AI_FLEET_FLEET_LEAD_AGENT", json.dumps({"tenant-a": "lead-agent"}))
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
    for agent_id in ("coder", "researcher", "lead-agent"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"fleet-sub-{agent_id}")
    return c


def _add(client, task_id, title="t", **extra):
    r = client.post("/fleet/tasks", json={"task_id": task_id, "title": title, **extra}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _att(attempt_id, action):
    """Attempt ids carry '#' (T-NNN#k): a client must percent-encode it in a
    path, or everything after '#' is dropped as a URL fragment."""
    return f"/fleet/attempts/{quote(attempt_id, safe='')}/{action}"


def _claim(client, task_id, headers, **body):
    return client.post(f"/fleet/tasks/{task_id}/claim", json=body or None, headers=headers)


def _board(client, headers=ADMIN):
    r = client.get("/fleet/board", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _task(board, task_id):
    return next(t for t in board["tasks"] if t["task_id"] == task_id)


def _events(fresh_db, event_type):
    import sqlite3

    conn = sqlite3.connect(str(fresh_db))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM hub_events WHERE event_type = ? ORDER BY seq",
                        (event_type,)).fetchall()
    conn.close()
    return [json.loads(r["envelope_json"]) for r in rows]


# ---------------------------------------------------------------- 1 + 2

def test_claim_heartbeat_lease_lost_backup_and_stale_delivery(client, clock, fresh_db):
    _add(client, "T-001", "report")
    r = _claim(client, "T-001", CODER)
    assert r.status_code == 200, r.text
    a1 = r.json()["attempt_id"]
    assert a1 == "T-001#1"
    t = r.json()["task"]
    assert t["holder"] == "coder" and t["lease_minutes"] == 60
    assert t["hub_status"] == "working"

    clock.tick(minutes=30)
    hb = client.post("/fleet/heartbeat", json={"status": "working", "attempt_id": a1,
                                               "progress": "5/7"}, headers=CODER)
    assert hb.status_code == 200, hb.text
    assert hb.json()["line"].startswith("HB | coder | working | T-001#1")
    lease = datetime.fromisoformat(hb.json()["lease_expires"])
    assert lease == clock.t + timedelta(minutes=60)

    clock.tick(minutes=61)
    swept = client.post("/fleet/sweep", headers=ADMIN)
    assert swept.status_code == 200, swept.text
    assert swept.json()["lost"] == [["coder", a1]]
    b = _board(client)
    assert _task(b, "T-001")["status"] == "open"
    row = next(h for h in b["heartbeats"] if h["role"] == "coder")
    assert row["status"] == "lost"
    # the lost agent cannot keep its old attempt alive
    late = client.post("/fleet/heartbeat", json={"status": "working", "attempt_id": a1}, headers=CODER)
    assert late.status_code == 409

    a2 = _claim(client, "T-001", RESEARCHER).json()["attempt_id"]
    assert a2 == "T-001#2"
    stale = client.post(_att(a1, "deliver"), json={"output_ref": "v1"}, headers=CODER)
    assert stale.status_code == 200 and stale.json() == {"attempt_id": a1, "in_review": False, "stale": True}
    ok = client.post(_att(a2, "deliver"), json={"output_ref": "v2"}, headers=RESEARCHER)
    assert ok.json()["in_review"] is True
    b = _board(client)
    assert b["in_review"] == ["T-001"]
    # executor cannot accept its own task; another agent / the user can
    assert client.post("/fleet/tasks/T-001/review", json={"accept": True},
                       headers=RESEARCHER).status_code == 409
    done = client.post("/fleet/tasks/T-001/review", json={"accept": True}, headers=ADMIN)
    assert done.status_code == 200 and done.json()["status"] == "done"
    assert done.json()["hub_status"] == "completed"


def test_lease_limits_and_cas_claim(client):
    _add(client, "T-002")
    assert _claim(client, "T-002", CODER, lease_minutes=241).status_code == 422   # > 4 h cap (S-F2)
    assert client.post("/fleet/tasks/T-002/claim", json={"lease_minutes": 0},
                       headers=CODER).status_code == 422
    v = _task(_board(client), "T-002")["version"]
    assert _claim(client, "T-002", CODER, lease_minutes=240, expected_version=v).status_code == 200
    # the second claimer read the same version: refused (CAS), never double-held
    r = _claim(client, "T-002", RESEARCHER, expected_version=v)
    assert r.status_code == 409


def test_status_lost_cannot_be_self_reported_and_admin_cannot_claim(client):
    _add(client, "T-003")
    assert client.post("/fleet/heartbeat", json={"status": "lost"}, headers=CODER).status_code == 409
    assert client.post("/fleet/heartbeat", json={"status": "nope"}, headers=CODER).status_code == 400
    assert _claim(client, "T-003", ADMIN).status_code == 401          # an agent claims, not the user
    assert _claim(client, "T-003", OP).status_code == 401
    assert client.get("/fleet/board", headers=OP).status_code == 401


def test_tenant_isolation(client):
    _add(client, "T-004")
    other = client.get("/fleet/board", headers=OTHER_TENANT).json()
    assert other["tasks"] == []
    r = client.post("/fleet/tasks/T-004/review", json={"accept": True}, headers=OTHER_TENANT)
    assert r.status_code in (404, 409)


# ---------------------------------------------------------------- storage

def test_board_survives_restart_and_concurrent_writes_never_both_win(client, fresh_db):
    from app import fleet, storage as db

    _add(client, "T-005")
    a = _claim(client, "T-005", CODER).json()["attempt_id"]
    # "restart": nothing in memory, the board is rebuilt from SQLite
    b = fleet.read_board("tenant-a")
    assert b.tasks["T-005"].current_attempt == a and b.tasks["T-005"].holder == "coder"

    row = db.get_fleet_board("tenant-a")
    assert db.save_fleet_board("tenant-a", row["version"], row["state_json"]) is True
    # a second writer holding the same (now old) version loses
    assert db.save_fleet_board("tenant-a", row["version"], row["state_json"]) is False


def test_mutate_retries_on_a_lost_race(client, monkeypatch):
    from app import fleet, storage as db

    _add(client, "T-006")
    real = db.save_fleet_board
    calls = {"n": 0}

    def flaky(tenant_id, expected_version, state_json, after=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return False          # someone else won the first round
        return real(tenant_id, expected_version, state_json, after=after)

    monkeypatch.setattr(db, "save_fleet_board", flaky)
    r = _claim(client, "T-006", CODER)
    assert r.status_code == 200 and calls["n"] == 2
    assert fleet.read_board("tenant-a").tasks["T-006"].attempts[0].id == "T-006#1"


# ---------------------------------------------------------------- 3

def test_handoff_snapshot_is_stored_and_capped(client):
    _add(client, "T-007")
    a = _claim(client, "T-007", CODER).json()["attempt_id"]
    r = client.post(_att(a, "snapshot"), json={
        "goal": "7-tool report", "acceptance": ["links per tool"], "next_steps": ["read Raft docs"],
    }, headers=CODER)
    assert r.status_code == 200, r.text
    assert r.json()["snapshot"]["goal"] == "7-tool report"
    too_long = client.post(_att(a, "snapshot"),
                           json={"done": [str(i) for i in range(30)]}, headers=CODER)
    assert too_long.status_code == 409
    assert _task(_board(client), "T-007")["snapshot"]["done"] == []
    # a non-holder cannot write someone else's snapshot
    assert client.post(_att(a, "snapshot"), json={"goal": "x"},
                       headers=RESEARCHER).status_code == 409


# ---------------------------------------------------------------- 4

def test_question_to_user_notifies_and_only_the_user_answers(client, fresh_db):
    _add(client, "T-008")
    _add(client, "T-009")
    a = _claim(client, "T-008", CODER).json()["attempt_id"]
    r = client.post("/fleet/questions", json={
        "attempt_id": a, "text": "which schema?", "options": {"A": "x", "B": "y"},
        "recommendation": "B", "resolver": "user", "reversible": False,
        "blocked_part": "migrate table", "release_parent": True,
    }, headers=CODER)
    assert r.status_code == 200, r.text
    qid = r.json()["question"]
    assert "T-009" in r.json()["next_claimable"]
    needed = _events(fresh_db, "fleet.decision_needed")
    assert [e["payload"]["reason"] for e in needed] == ["question_for_user"]
    assert needed[0]["recipient_agent_id"] == "console"
    # irreversible Q may not carry a default (P0 rule passes through)
    bad = client.post("/fleet/questions", json={
        "attempt_id": _claim(client, "T-009", RESEARCHER).json()["attempt_id"],
        "text": "?", "options": {"A": "x", "B": "y"}, "recommendation": "A",
        "resolver": "user", "reversible": False, "default_option": "A",
    }, headers=RESEARCHER)
    assert bad.status_code == 409
    assert client.post(f"/fleet/questions/{qid}/resolve", json={"option": "B"},
                       headers=CODER).status_code == 409
    ok = client.post(f"/fleet/questions/{qid}/resolve", json={"option": "B"}, headers=ADMIN)
    assert ok.status_code == 200, ok.text
    assert set(ok.json()["reopened"]) >= {"T-008.1"}
    # the asker is woken by the answer (own_q_or_card_reply)
    wakes = [e for e in _events(fresh_db, "fleet.wake") if e["recipient_agent_id"] == "coder"]
    assert any(e["payload"]["reason"] == "own_q_or_card_reply" for e in wakes)


def test_breaker_two_same_method_and_three_attempts_escalate_to_lead(client, fresh_db):
    _add(client, "T-010")
    a = _claim(client, "T-010", CODER).json()["attempt_id"]
    r1 = client.post(_att(a, "failure"), json={"method": "Method A", "why": "timeout"},
                     headers=CODER)
    assert r1.json()["breaker_tripped"] is False
    r2 = client.post(_att(a, "failure"), json={"method": "method a", "why": "timeout"},
                     headers=CODER)
    assert r2.json()["breaker_tripped"] is True
    assert client.post(_att(a, "failure"), json={"method": "METHOD A"},
                       headers=CODER).status_code == 409   # banned, not counted again
    for i in range(3):
        if i:
            a = _claim(client, "T-010", CODER).json()["attempt_id"]
        res = client.post(_att(a, "fail"), json={"reason": "nope"}, headers=CODER)
        assert res.status_code == 200, res.text
    assert res.json()["escalated_to"] == "lead"
    qid = res.json()["escalation_question"]
    assert _task(_board(client), "T-010")["status"] == "blocked"
    # the lead role is the tenant's lead agent: it answers, the coder cannot
    assert client.post(f"/fleet/questions/{qid}/resolve", json={"option": "retry"},
                       headers=CODER).status_code == 409
    ok = client.post(f"/fleet/questions/{qid}/resolve", json={"option": "retry"}, headers=LEAD)
    assert ok.status_code == 200, ok.text
    assert _task(_board(client), "T-010")["status"] == "open"


def test_escalation_without_lead_agent_goes_to_the_user(client, fresh_db, monkeypatch):
    monkeypatch.delenv("AI_FLEET_FLEET_LEAD_AGENT")
    _add(client, "T-011")
    for i in range(3):
        a = _claim(client, "T-011", CODER).json()["attempt_id"]
        res = client.post(_att(a, "fail"), json={"reason": "x"}, headers=CODER)
    qid = res.json()["escalation_question"]
    reasons = [e["payload"]["reason"] for e in _events(fresh_db, "fleet.decision_needed")]
    assert "escalation_unresolved" in reasons
    assert client.post(f"/fleet/questions/{qid}/resolve", json={"option": "abandon"},
                       headers=ADMIN).status_code == 200


# ---------------------------------------------------------------- action cards

def _card(client, headers=CODER, task_id="T-020", action="merge feat/x into main"):
    _add(client, task_id)
    a = _claim(client, task_id, headers).json()["attempt_id"]
    r = client.post("/fleet/action-cards", json={
        "attempt_id": a, "action": action, "kind": "irreversible",
        "impact": "12 files", "if_not_done": "T-021 blocked", "rollback": "revert",
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_action_card_is_an_existing_approval_decided_by_the_user_only(client, fresh_db):
    card = _card(client)
    approval = card["approval"]
    assert approval["operation"] == "fleet.action_card" and approval["target"] == card["card_id"]
    assert approval["requested_by"] == "coder" and approval["status"] == "pending"
    # it is in the same list the approvals page reads
    assert any(a["approval_id"] == approval["approval_id"]
               for a in client.get("/approvals", headers=ADMIN).json())
    reasons = [e["payload"]["reason"] for e in _events(fresh_db, "fleet.decision_needed")]
    assert "action_card_for_user" in reasons
    aid = approval["approval_id"]
    for who in (CODER, RESEARCHER, LEAD):
        assert client.post(f"/approvals/{aid}/approve", json={"reason": "ok"},
                           headers=who).status_code == 403
    assert client.post(f"/approvals/{aid}/approve", json={"reason": "ok"},
                       headers=OP).status_code == 403
    # not executable before the user confirms
    assert client.post(f"/fleet/action-cards/{card['card_id']}/execute",
                       json={"action": "merge feat/x into main"}, headers=CODER).status_code == 409
    r = client.post(f"/approvals/{aid}/approve", json={"reason": "ok"}, headers=ADMIN)
    assert r.status_code == 200
    c = next(x for x in _board(client)["action_cards"] if x["card_id"] == card["card_id"])
    assert c["status"] == "confirmed" and c["decided_by"] == "user"
    # exact action only, proposer only, once
    assert client.post(f"/fleet/action-cards/{card['card_id']}/execute",
                       json={"action": "force-push main"}, headers=CODER).status_code == 409
    assert client.post(f"/fleet/action-cards/{card['card_id']}/execute",
                       json={"action": "merge feat/x into main"}, headers=RESEARCHER).status_code == 409
    ok = client.post(f"/fleet/action-cards/{card['card_id']}/execute",
                     json={"action": "merge feat/x into main"}, headers=CODER)
    assert ok.status_code == 200 and ok.json()["status"] == "executed"
    assert client.post(f"/fleet/action-cards/{card['card_id']}/execute",
                       json={"action": "merge feat/x into main"}, headers=CODER).status_code == 409
    assert client.get(f"/approvals/{aid}", headers=ADMIN).json()["used"] == 1


def test_rejected_card_records_switch_route_and_wakes_proposer(client, fresh_db):
    card = _card(client, task_id="T-022", action="buy API credits")
    aid = card["approval"]["approval_id"]
    r = client.post(f"/approvals/{aid}/deny", json={"reason": "use free tier"}, headers=ADMIN)
    assert r.status_code == 200
    t = _task(_board(client), "T-022")
    assert any("rejected: use free tier -> switch route" in d for d in t["snapshot"]["decisions"])
    wakes = [e for e in _events(fresh_db, "fleet.wake") if e["recipient_agent_id"] == "coder"]
    assert any(e["payload"]["reason"] == "own_q_or_card_reply" for e in wakes)


def test_hand_made_action_card_approval_is_refused_and_user_cannot_propose(client):
    r = client.post("/approvals", json={"operation": "fleet.action_card", "target": "A-001"},
                    headers=CODER)
    assert r.status_code == 400
    _add(client, "T-023")
    a = _claim(client, "T-023", CODER).json()["attempt_id"]
    r = client.post("/fleet/action-cards", json={"attempt_id": a, "action": "x",
                                                 "kind": "spend"}, headers=ADMIN)
    assert r.status_code == 401


def test_lost_card_decision_is_reconciled_by_the_sweep(client, monkeypatch):
    from app import fleet

    card = _card(client, task_id="T-024")
    monkeypatch.setattr(fleet, "on_approval_decided", lambda approval: (_ for _ in ()).throw(RuntimeError("crash")))
    aid = card["approval"]["approval_id"]
    assert client.post(f"/approvals/{aid}/approve", json={}, headers=ADMIN).status_code == 200
    c = next(x for x in _board(client)["action_cards"] if x["card_id"] == card["card_id"])
    assert c["status"] == "pending"            # the board write was lost
    monkeypatch.undo()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    assert client.post("/fleet/sweep", headers=ADMIN).status_code == 200
    c = next(x for x in _board(client)["action_cards"] if x["card_id"] == card["card_id"])
    assert c["status"] == "confirmed"


# ---------------------------------------------------------------- 5

def test_progress_wakes_and_notifies_nobody(client, fresh_db):
    _add(client, "T-030")
    a = _claim(client, "T-030", CODER).json()["attempt_id"]
    client.post("/fleet/heartbeat", json={"status": "working", "attempt_id": a, "progress": "1/3"},
                headers=CODER)
    client.post(_att(a, "snapshot"), json={"goal": "g"}, headers=CODER)
    assert _events(fresh_db, "fleet.wake") == []
    assert _events(fresh_db, "fleet.decision_needed") == []


def test_wake_rows_are_whitelisted_and_addressed_to_the_role(client, fresh_db):
    from octopus.fleet.wake import WAKE_REASONS

    _add(client, "T-031")
    _add(client, "T-032", depends_on=["T-031"])
    a = _claim(client, "T-031", CODER).json()["attempt_id"]
    client.post(_att(a, "deliver"), json={"output_ref": "out"}, headers=CODER)
    # the user's review of the coder's task wakes the coder (own_task_changed
    # is the P0 package's reason for "your card moved")
    client.post("/fleet/tasks/T-031/review", json={"accept": True}, headers=ADMIN)
    rows = _events(fresh_db, "fleet.wake")
    assert rows and all(e["payload"]["reason"] in WAKE_REASONS for e in rows)
    feed = client.get("/fleet/wakes", headers=CODER).json()
    assert all(w["envelope"]["recipient_agent_id"] == "coder" for w in feed["wakes"])
    assert client.get("/fleet/wakes", headers=ADMIN).status_code == 401
    other = client.get("/fleet/wakes", headers=RESEARCHER).json()
    assert all(w["envelope"]["recipient_agent_id"] == "researcher" for w in other["wakes"])


def test_awaiting_review_notifies_the_user(client, fresh_db):
    _add(client, "T-033")
    a = _claim(client, "T-033", CODER).json()["attempt_id"]
    client.post(_att(a, "deliver"), json={"output_ref": "out"}, headers=CODER)
    reasons = [e["payload"]["reason"] for e in _events(fresh_db, "fleet.decision_needed")]
    assert reasons == ["awaiting_user_review"]


# ---------------------------------------------------------------- orchestration

def test_state_map_covers_every_p0_state_with_a_hub_state():
    from app import orchestration
    from octopus.fleet.models import TaskStatus

    assert set(orchestration.P0_TO_HUB_STATUS) == {s.value for s in TaskStatus}
    assert set(orchestration.P0_TO_HUB_STATUS.values()) <= set(orchestration.VALID_TRANSITIONS)


def test_linked_hub_task_moves_forward_with_the_p0_task(client):
    hub = client.post("/tasks", json={"agent_id": "coder", "title": "hub side"}, headers=ADMIN).json()
    _add(client, "T-040", hub_task_id=hub["task_id"])
    assert client.get(f"/tasks/{hub['task_id']}", headers=ADMIN).json()["status"] == "submitted"
    a = _claim(client, "T-040", CODER).json()["attempt_id"]
    assert client.get(f"/tasks/{hub['task_id']}", headers=ADMIN).json()["status"] == "working"
    client.post(_att(a, "deliver"), json={"output_ref": "out"}, headers=CODER)
    assert client.get(f"/tasks/{hub['task_id']}", headers=ADMIN).json()["status"] == "working"
    client.post("/fleet/tasks/T-040/review", json={"accept": True}, headers=ADMIN)
    assert client.get(f"/tasks/{hub['task_id']}", headers=ADMIN).json()["status"] == "completed"
    # never linked to another tenant's task
    other = client.post("/fleet/tasks", json={"task_id": "T-041", "title": "x",
                                              "hub_task_id": hub["task_id"]}, headers=OTHER_TENANT)
    assert other.status_code == 404


def test_constants_are_the_p0_package_values():
    from octopus.fleet import constants as c

    assert c.LEASE_DEFAULT == timedelta(minutes=60)
    assert c.LEASE_MAX == timedelta(hours=4)
    assert c.HEARTBEAT_MAX_GAP == timedelta(minutes=30)
    assert c.SNAPSHOT_MAX_LINES == 20
    assert (c.BREAKER_SAME_METHOD, c.BREAKER_TASK_ATTEMPTS) == (2, 3)
    assert c.USER_ROLE == "user"


def test_overdue_heartbeat_is_flagged_before_the_lease_runs_out(client, clock):
    """Heartbeat max gap is 30 min (warning on the board), the lease (60 min)
    is what actually returns the task: the two are separate P0 rules."""
    _add(client, "T-050")
    _claim(client, "T-050", CODER)
    clock.tick(minutes=31)
    row = next(h for h in _board(client)["heartbeats"] if h["role"] == "coder")
    assert row["overdue"] is True and row["status"] == "working"
    assert client.post("/fleet/sweep", headers=ADMIN).json()["overdue_heartbeats"] == ["coder"]
    assert _task(_board(client), "T-050")["status"] == "claimed"   # still held
    clock.tick(minutes=30)
    assert client.post("/fleet/sweep", headers=ADMIN).json()["lost"] == [["coder", "T-050#1"]]


def test_idle_heartbeat_needs_no_attempt_and_never_goes_overdue(client, clock):
    assert client.post("/fleet/heartbeat", json={"status": "idle"}, headers=RESEARCHER).status_code == 200
    clock.tick(hours=10)
    row = next(h for h in _board(client)["heartbeats"] if h["role"] == "researcher")
    assert row["status"] == "idle" and row["overdue"] is False


def test_create_task_acceptance_and_user_reviewer(client):
    r = client.post("/fleet/tasks", json={
        "task_id": "T-099", "title": "acceptance probe",
        "reviewer": "user", "acceptance": "owner sees button"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    t=_task(_board(client), "T-099")
    assert t["reviewer"] == "user"
    assert t["snapshot"]["acceptance"] == ["owner sees button"]


def test_b2_lead_agent_remarks_card_dispatched_by_another(client):
    """B2 wiring: the tenant lead agent (AI_FLEET_FLEET_LEAD_AGENT)
    maps to the P0 lead role in fleet.set_category, so it may
    re-mark a card it did not dispatch; a plain non-dispatcher
    agent may not."""
    r = client.post("/fleet/tasks",
                    json={"task_id": "T-060", "title": "ordinary work"},
                    headers=CODER)   # dispatcher = coder, not the lead
    assert r.status_code == 200, r.text
    assert _task(_board(client), "T-060")["category"] == "ordinary"
    denied = client.post("/fleet/tasks/T-060/category",
                         json={"category": "payment"}, headers=RESEARCHER)
    assert denied.status_code == 409, denied.text
    ok = client.post("/fleet/tasks/T-060/category",
                     json={"category": "payment"}, headers=LEAD)
    assert ok.status_code == 200, ok.text
    assert ok.json()["category"] == "payment"
    assert _task(_board(client), "T-060")["category"] == "payment"
