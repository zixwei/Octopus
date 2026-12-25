"""Void guard deadlock fix (card #ap7qzf, cw-wk21tf): the tenant lead
agent may void a card it does not hold when dispatcher == holder and
the reviewer is unavailable, without weakening self-acceptance.

Design clauses (wuse pre-review #wd7dlt):
D1 Board.void accepts LEAD_ROLE (server-mapped only) when != holder.
D2 fleet.transition maps the configured lead agent to LEAD_ROLE for
   target=void only; lead == holder is refused (no self-void bypass).
D3 Forgery closed: agent id "lead" namespaces to agent:lead; a client
   supplied role field is never read; lead lookup is per tenant and
   unconfigured/cross-tenant fails closed.
D4 complete/review: lead non-holder may review/complete with note
   (cw-wk21tf complete deadlock); holder self-accept still refused.

Variant matrix (10): lead non-holder ok / lead=holder refused /
third party refused / forged LEAD_ROLE refused / agent id=lead
refused / cross-tenant refused / unconfigured lead refused /
dispatcher+reviewer original paths ok / holder self-void refused /
complete+review regression. Plus: reason required on lead void,
terminal done/void refused, event carries actor/role/reason/prev_state.

Run:  python -m pytest tests/test_void_lead_guard.py -q
"""
import json
import os
import sys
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
    "key-fakelead": {"agent_id": "lead", "tenant_id": "tenant-a"},
    "key-outsider": {"agent_id": "outsider", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
OTHER_TENANT = {"X-API-Key": "key-b"}
CODER = {"X-API-Key": "key-coder"}
RESEARCHER = {"X-API-Key": "key-researcher"}
LEAD = {"X-API-Key": "key-lead"}
FAKE_LEAD = {"X-API-Key": "key-fakelead"}
OUTSIDER = {"X-API-Key": "key-outsider"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fleet.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("op-key-void-0123456789abcdef"))
    monkeypatch.setenv("AI_FLEET_FLEET_LEAD_AGENT", json.dumps({"tenant-a": "lead-agent"}))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield db_path


@pytest.fixture
def client(fresh_db):
    from app.main import app

    c = TestClient(app)
    for agent_id in ("coder", "researcher", "lead-agent", "outsider"):
        r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id,
                                    "endpoint": f"http://{agent_id}"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"fleet-sub-{agent_id}")
    return c


def _add(client, task_id, headers=CODER, **extra):
    r = client.post("/fleet/tasks", json={"task_id": task_id, "title": "t", **extra},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _claim(client, task_id, headers):
    r = client.post(f"/fleet/tasks/{task_id}/claim", json={}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["attempt_id"]


def _deliver(client, attempt_id, headers):
    r = client.post(f"/fleet/attempts/{quote(attempt_id, safe='')}/deliver",
                    json={"output_ref": "out"}, headers=headers)
    assert r.status_code == 200 and r.json()["in_review"] is True, r.text


def _void(client, task_id, headers, reason="deadlock cleanup", **extra):
    return client.post(f"/fleet/tasks/{task_id}/transition",
                       json={"target": "void", "reason": reason, **extra},
                       headers=headers)


def _status(client, task_id, headers=ADMIN):
    board = client.get("/fleet/board", headers=headers).json()
    return next(t for t in board["tasks"] if t["task_id"] == task_id)


def _deadlocked(client, task_id):
    """cw-wk21tf shape: dispatcher == holder == coder, reviewer is a
    third party who never acts, card delivered into in_review."""
    _add(client, task_id, headers=CODER, assignee="coder", reviewer="researcher")
    attempt = _claim(client, task_id, CODER)
    _deliver(client, attempt, CODER)
    assert _status(client, task_id)["status"] == "in_review"


def test_lead_non_holder_voids_deadlocked_card(client):
    _deadlocked(client, "T-V1")
    r = _void(client, "T-V1", LEAD, reason="reviewer offline, owner authorized")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "void"
    assert _status(client, "T-V1")["status"] == "void"


def test_lead_void_event_records_actor_role_reason_prev_state(client):
    _deadlocked(client, "T-V2")
    r = _void(client, "T-V2", LEAD, reason="reviewer offline")
    assert r.status_code == 200, r.text
    from app import fleet

    task = fleet.read_board("tenant-a").tasks["T-V2"]
    ev = [e for e in task.events if e.verb == "void"][-1]
    assert ev.role == "lead"
    assert "actor=lead-agent" in ev.detail
    assert "prev_state=in_review" in ev.detail
    assert "reason=reviewer offline" in ev.detail


def test_lead_void_requires_reason(client):
    _deadlocked(client, "T-V3")
    assert _void(client, "T-V3", LEAD, reason="").status_code == 409
    assert _void(client, "T-V3", LEAD, reason="   ").status_code == 409
    assert _status(client, "T-V3")["status"] == "in_review"


def test_lead_equals_holder_refused_even_as_dispatcher(client):
    _add(client, "T-V4", headers=LEAD, assignee="lead-agent", reviewer="researcher")
    attempt = _claim(client, "T-V4", LEAD)
    _deliver(client, attempt, LEAD)
    assert _void(client, "T-V4", LEAD).status_code == 409
    assert _status(client, "T-V4")["status"] == "in_review"


def test_holder_self_void_refused(client):
    _deadlocked(client, "T-V5")
    assert _void(client, "T-V5", CODER).status_code == 409
    assert _status(client, "T-V5")["status"] == "in_review"


def test_third_party_void_refused(client):
    _add(client, "T-V6", headers=CODER, assignee="coder", reviewer="lead-agent")
    attempt = _claim(client, "T-V6", CODER)
    _deliver(client, attempt, CODER)
    # researcher is neither dispatcher, reviewer, holder nor lead
    assert _void(client, "T-V6", RESEARCHER).status_code == 409
    assert _status(client, "T-V6")["status"] == "in_review"


def test_forged_lead_role_and_agent_id_lead_refused(client):
    _deadlocked(client, "T-V7")
    # client-supplied role fields are never read by the server; the
    # forged attempt uses outsider: neither dispatcher (coder),
    # reviewer (researcher), holder (coder) nor lead (lead-agent)
    r = _void(client, "T-V7", OUTSIDER, role="lead", actor="lead-agent")
    assert r.status_code == 409, r.text
    # an agent whose id is literally "lead" cannot even register
    # (reserved_agent_id); unregistered/unadmitted, its key is refused
    # at the auth layer with 401 before the void guard ever runs
    reg = client.post("/agents", json={"agent_id": "lead", "name": "lead",
                                       "endpoint": "http://lead"}, headers=ADMIN)
    assert reg.status_code == 400 and "reserved_agent_id" in reg.text
    assert _void(client, "T-V7", FAKE_LEAD).status_code == 401
    assert _status(client, "T-V7")["status"] == "in_review"


def test_cross_tenant_lead_refused(client):
    _add(client, "T-V8", headers=OTHER_TENANT)
    # lead-agent's key belongs to tenant-a; tenant-b card is not its board
    assert _void(client, "T-V8", LEAD).status_code in (404, 409)
    assert _status(client, "T-V8", headers=OTHER_TENANT)["status"] == "open"


def test_unconfigured_lead_fails_closed(client, monkeypatch):
    _deadlocked(client, "T-V9")
    monkeypatch.setenv("AI_FLEET_FLEET_LEAD_AGENT", json.dumps({}))
    assert _void(client, "T-V9", LEAD).status_code == 409
    assert _status(client, "T-V9")["status"] == "in_review"


def test_dispatcher_and_reviewer_original_paths_still_void(client):
    # dispatcher (non-holder) voids
    _add(client, "T-V10", headers=CODER, assignee="researcher", reviewer="lead-agent")
    attempt = _claim(client, "T-V10", RESEARCHER)
    _deliver(client, attempt, RESEARCHER)
    r = _void(client, "T-V10", CODER, reason="")
    assert r.status_code == 200 and r.json()["status"] == "void", r.text
    # reviewer voids
    _add(client, "T-V11", headers=CODER, assignee="coder", reviewer="researcher")
    attempt = _claim(client, "T-V11", CODER)
    _deliver(client, attempt, CODER)
    r = _void(client, "T-V11", RESEARCHER, reason="")
    assert r.status_code == 200 and r.json()["status"] == "void", r.text


def test_terminal_done_and_void_refuse_void(client):
    _deadlocked(client, "T-V12")
    assert _void(client, "T-V12", LEAD).status_code == 200
    # already void: terminal, refused (not idempotent)
    assert _void(client, "T-V12", LEAD).status_code == 409
    _add(client, "T-V13", headers=CODER, assignee="coder", reviewer="researcher")
    attempt = _claim(client, "T-V13", CODER)
    _deliver(client, attempt, CODER)
    done = client.post("/fleet/tasks/T-V13/review", json={"accept": True},
                       headers=RESEARCHER)
    assert done.status_code == 200 and done.json()["status"] == "done", done.text
    assert _void(client, "T-V13", LEAD).status_code == 409
    assert _status(client, "T-V13")["status"] == "done"


def test_lead_complete_deadlocked_card(client):
    _deadlocked(client, "T-V14")
    # cw-wk21tf shape: lead is neither dispatcher nor reviewer, but is
    # the configured lead and not the holder: complete now succeeds.
    r = client.post("/fleet/tasks/T-V14/complete",
                    json={"reason": "reviewer offline, lead acceptance"},
                    headers=LEAD)
    assert r.status_code == 200 and r.json()["status"] == "done", r.text
    assert _status(client, "T-V14")["status"] == "done"


def test_lead_review_return_and_note_required(client):
    _deadlocked(client, "T-V15")
    r = client.post("/fleet/tasks/T-V15/review", json={"accept": True},
                    headers=LEAD)
    assert r.status_code == 409, r.text  # lead note required
    assert _status(client, "T-V15")["status"] == "in_review"
    r = client.post("/fleet/tasks/T-V15/review",
                    json={"accept": False, "note": "needs rework"},
                    headers=LEAD)
    assert r.status_code == 200, r.text
    assert _status(client, "T-V15")["status"] != "in_review"


def test_lead_equals_holder_complete_refused(client):
    _add(client, "T-V16", headers=LEAD, assignee="lead-agent",
         reviewer="researcher")
    attempt = _claim(client, "T-V16", LEAD)
    _deliver(client, attempt, LEAD)
    r = client.post("/fleet/tasks/T-V16/complete",
                    json={"reason": "self accept"}, headers=LEAD)
    assert r.status_code == 409, r.text
    assert _status(client, "T-V16")["status"] == "in_review"


def test_third_party_and_holder_complete_refused(client):
    _deadlocked(client, "T-V17")
    for headers in (OUTSIDER, CODER, FAKE_LEAD):
        r = client.post("/fleet/tasks/T-V17/complete",
                        json={"reason": "x"}, headers=headers)
        assert r.status_code in (401, 409), r.text
    assert _status(client, "T-V17")["status"] == "in_review"
    # dispatcher/reviewer original path still completes
    r = client.post("/fleet/tasks/T-V17/review", json={"accept": True},
                    headers=RESEARCHER)
    assert r.status_code == 200 and r.json()["status"] == "done", r.text


def test_unconfigured_lead_complete_fails_closed(client, monkeypatch):
    _deadlocked(client, "T-V18")
    monkeypatch.delenv("AI_FLEET_FLEET_LEAD_AGENT", raising=False)
    r = client.post("/fleet/tasks/T-V18/complete",
                    json={"reason": "x"}, headers=LEAD)
    assert r.status_code == 409, r.text
    assert _status(client, "T-V18")["status"] == "in_review"


def test_deliver_notification_sender_is_delivering_agent(client):
    # B1 regression pin (#433): deliver() referenced undefined `actor`;
    # the fleet_review notification must be created with
    # sender_agent_id = the delivering agent.
    _deadlocked(client, "T-V19")
    from app import storage as db

    rows = [d for d in db.list_deliveries("tenant-a", task_id="T-V19")
            if d["kind"] == "fleet_review"]
    assert len(rows) == 1, rows
    assert rows[0]["recipient_agent_id"] == "researcher", rows[0]
    assert rows[0]["sender_agent_id"] == "coder", rows[0]


def test_lead_executor_diverged_holder_complete_refused(client):
    # B2 regression pin (#433): executor == lead-agent but holder
    # diverged to None / another agent (legacy/imported rows) must
    # still refuse lead self-accept; holder-only comparison let it
    # through to DONE.
    from app import _p0_path  # noqa: F401
    from octopus.fleet import Board, FleetError
    from octopus.fleet.constants import LEAD_ROLE
    from octopus.fleet.models import TaskStatus

    for holder in (None, "coder"):
        board = Board()
        board.add_task("T-B2", "t", dispatcher="coder",
                       reviewer="researcher", assignee="lead-agent")
        attempt = board.claim("T-B2", "lead-agent")
        assert board.deliver(attempt, "lead-agent", "out") is True
        task = board.tasks["T-B2"]
        assert task.status == TaskStatus.IN_REVIEW
        task.holder = holder  # diverged legacy/imported state
        with pytest.raises(FleetError):
            board.review("T-B2", LEAD_ROLE, True, note="self accept",
                         actor="lead-agent")
        assert task.status == TaskStatus.IN_REVIEW
        # Legitimate reviewer original path still completes.
        board.review("T-B2", "researcher", True)
        assert task.status == TaskStatus.DONE
