"""Session lifecycle derives task status (#y8q360, whitepaper §7.3).

Lifecycle auto-start: a session starting counts as in progress, a normal
end counts as done and its last reply is the report, an abnormal end
counts as failed/cancelled and records no report. Status is derived from
the session itself, not from a separate manual update.

- POST /tasks/{id}/session/started  submitted -> working (idempotent)
- POST /tasks/{id}/session/ended    working -> completed | failed | cancelled
  (outcome normal | failed | cancelled); a normal end records the task's
  latest message as report_message_id in the same atomic UPDATE.
  Only a working task can end, for any outcome: a submitted task never
  started (400), a terminal task rejects the late event (409).
- Derived moves audit as task.status.derived (detail: from/to/outcome/
  report_message_id, source "derived"); the audit records the from-state
  the CAS actually moved from, and only transitions this call performed;
  manual POST /tasks/{id}/status keeps auditing as task.status
  (source "manual"). A late session event on a terminal task is rejected
  (409) and audited as task.status.derived.rejected.
- The agent calls these endpoints when its session starts/ends; the Hub
  never probes for sessions.

Run:  python -m pytest tests/test_session_lifecycle.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a"}
AGENT_KEYS = {
    "key-orch": {"agent_id": "orch", "tenant_id": "tenant-a"},
    "key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"},
    "key-other": {"agent_id": "other", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ORCH = {"X-API-Key": "key-orch"}
WORKER = {"X-API-Key": "key-worker"}
OTHER = {"X-API-Key": "key-other"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "lifecycle.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("orch", "worker-a", "other"):
        r = c.post(
            "/agents",
            json={"agent_id": agent_id, "name": agent_id, "endpoint": f"http://{agent_id}"},
            headers=ADMIN,
        )
        assert r.status_code == 200, r.text
        admit_agent(c, "key-a", agent_id, account_ref=f"test-subscription-{agent_id}")
    return c


def _new_task(client):
    r = client.post("/tasks", json={"agent_id": "worker-a", "title": "lifecycle"}, headers=ORCH)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _send(client, task_id, text):
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "orch",
            "event_type": "reply",
            "payload": {"text": text},
        },
        headers=WORKER,
    )
    assert r.status_code == 200, r.text
    return r.json()["message"]["message_id"]


def _started(client, task_id, headers=WORKER):
    return client.post(f"/tasks/{task_id}/session/started", headers=headers)


def _ended(client, task_id, outcome, headers=WORKER):
    return client.post(
        f"/tasks/{task_id}/session/ended", json={"outcome": outcome}, headers=headers
    )


def _audit(client, action=None):
    r = client.get("/audit?limit=100", headers=ADMIN)
    assert r.status_code == 200, r.text
    entries = r.json()
    return [e for e in entries if action is None or e["action"] == action]


def test_session_start_moves_submitted_to_working(client):
    task_id = _new_task(client)
    r = _started(client, task_id)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "working"
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    assert len(derived) == 1
    assert derived[0]["detail"]["from"] == "submitted"
    assert derived[0]["detail"]["to"] == "working"
    assert derived[0]["detail"]["outcome"] == "started"
    assert derived[0]["detail"]["source"] == "derived"


def test_session_start_is_idempotent(client):
    task_id = _new_task(client)
    assert _started(client, task_id).status_code == 200
    r = _started(client, task_id)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "working"
    # No second transition, no second audit entry.
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    assert len(derived) == 1


def test_normal_end_completes_and_records_last_message_as_report(client):
    task_id = _new_task(client)
    first = _send(client, task_id, "working on it")
    last = _send(client, task_id, "done: here is the result")
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "normal")
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["status"] == "completed"
    assert task["report_message_id"] == last
    assert task["report_message_id"] != first
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    end = [e for e in derived if e["detail"]["outcome"] == "normal"]
    assert len(end) == 1
    assert end[0]["detail"]["from"] == "working"
    assert end[0]["detail"]["to"] == "completed"
    assert end[0]["detail"]["report_message_id"] == last
    # T09 correlation still holds after a derived transition.
    r = client.get(f"/tasks/{task_id}/correlation", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True, r.json()


def test_normal_end_report_is_agents_own_last_message(client):
    # #cj8ni3: the report is the task agent's own latest message. A message
    # from anyone else landing after the agent's final reply is not the
    # report, even though it is the last message on the task.
    task_id = _new_task(client)
    # #axb1ea: worker loops "other" in first so other is a participant
    # allowed to post the later note.
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={
            "sender_agent_id": "worker-a",
            "recipient_agent_id": "other",
            "event_type": "note",
            "payload": {"text": "looping you in"},
        },
        headers=WORKER,
    )
    assert r.status_code == 200, r.text
    agent_last = _send(client, task_id, "done: here is the result")
    r = client.post(
        f"/tasks/{task_id}/messages",
        json={
            "sender_agent_id": "other",
            "recipient_agent_id": "worker-a",
            "event_type": "note",
            "payload": {"text": "dispatcher note after the result"},
        },
        headers=OTHER,
    )
    assert r.status_code == 200, r.text
    other_msg = r.json()["message"]["message_id"]
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "normal")
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["status"] == "completed"
    assert task["report_message_id"] == agent_last
    assert task["report_message_id"] != other_msg


def test_normal_end_with_no_messages_completes_without_report(client):
    task_id = _new_task(client)
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "normal")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed"
    assert r.json()["report_message_id"] is None


def test_failed_end_is_not_completed_and_has_no_report(client):
    task_id = _new_task(client)
    _send(client, task_id, "hit an error")
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "failed")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert r.json()["report_message_id"] is None
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    end = [e for e in derived if e["detail"]["outcome"] == "failed"]
    assert len(end) == 1 and end[0]["detail"]["to"] == "failed"


def test_cancelled_end(client):
    task_id = _new_task(client)
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "cancelled")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["report_message_id"] is None


def test_late_event_on_terminal_task_is_rejected_and_audited(client):
    task_id = _new_task(client)
    assert _started(client, task_id).status_code == 200
    assert _ended(client, task_id, "normal").status_code == 200
    r = _started(client, task_id)
    assert r.status_code == 409, r.text
    r = _ended(client, task_id, "failed")
    assert r.status_code == 409, r.text
    assert client.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] == "completed"
    rejected = [
        e for e in _audit(client, "task.status.derived.rejected") if e["target"] == task_id
    ]
    assert len(rejected) == 2
    assert all(e["detail"]["from"] == "completed" for e in rejected)
    assert {e["detail"]["outcome"] for e in rejected} == {"started", "failed"}
    # A rejected late event must not move the T09 last-audited status.
    r = client.get(f"/tasks/{task_id}/correlation", headers=ADMIN)
    assert r.json()["ok"] is True, r.json()


def test_end_without_start_is_400(client):
    # Only a working task can end, for any outcome (#y8q360 rework,
    # issue 1: cancelled on submitted used to return 200).
    for outcome in ("normal", "failed", "cancelled"):
        task_id = _new_task(client)
        r = _ended(client, task_id, outcome)
        assert r.status_code == 400, (outcome, r.text)
        assert client.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] == "submitted"


def test_started_after_manual_move_writes_no_derived_audit(client):
    # The task was already moved to working by a manual override; a
    # session/started call performs no transition, so it must not write
    # a derived audit entry for a move it did not make (#y8q360 rework,
    # issue 4).
    task_id = _new_task(client)
    r = client.post(
        f"/tasks/{task_id}/status", json={"status": "working"}, headers=WORKER
    )
    assert r.status_code == 200, r.text
    r = _started(client, task_id)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "working"
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    assert derived == []
    manual = [e for e in _audit(client, "task.status") if e["target"] == task_id]
    assert len(manual) == 1


def test_unknown_outcome_is_400(client):
    task_id = _new_task(client)
    assert _started(client, task_id).status_code == 200
    r = _ended(client, task_id, "done-ish")
    assert r.status_code == 400, r.text


def test_unrelated_agent_cannot_report_session_events(client):
    task_id = _new_task(client)
    assert _started(client, task_id, headers=OTHER).status_code == 403
    assert _started(client, task_id).status_code == 200
    assert _ended(client, task_id, "normal", headers=OTHER).status_code == 403
    assert client.get(f"/tasks/{task_id}", headers=ADMIN).json()["status"] == "working"


def test_manual_override_still_works_and_is_distinguishable(client):
    task_id = _new_task(client)
    r = client.post(
        f"/tasks/{task_id}/status", json={"status": "working"}, headers=WORKER
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/tasks/{task_id}/status", json={"status": "completed"}, headers=ADMIN
    )
    assert r.status_code == 200, r.text
    manual = [e for e in _audit(client, "task.status") if e["target"] == task_id]
    assert len(manual) == 2
    assert all(e["detail"]["source"] == "manual" for e in manual)
    derived = [e for e in _audit(client, "task.status.derived") if e["target"] == task_id]
    assert derived == []
