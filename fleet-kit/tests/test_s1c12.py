import json

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.main import app
import app.config as config
import app.storage as db
from app.identity.keyhash import hash_key, hash_key_map


def _tenant_headers():
    return {"X-API-Key": "key-a"}


def _tenant_b_headers():
    return {"X-API-Key": "key-b"}


def _agent_headers(agent):
    return {"X-API-Key": f"agent-key-{agent}"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    tmp = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"key-a": "tenant-a", "key-b": "tenant-b"})),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {
                    "agent-key-orch": {"agent_id": "orch", "tenant_id": "tenant-a"},
                    "agent-key-worker-a": {
                        "agent_id": "worker-a",
                        "tenant_id": "tenant-a",
                    },
                    "agent-key-helper": {
                        "agent_id": "helper",
                        "tenant_id": "tenant-a",
                    },
                    "agent-key-other": {
                        "agent_id": "other",
                        "tenant_id": "tenant-a",
                    },
                }
            )
        ),
    )
    config.DATABASE_PATH = str(tmp)
    db.init_db()
    client = TestClient(app)
    yield client


def _register_agent(client, agent_id):
    r = client.post(
        "/agents",
        json={
            "agent_id": agent_id,
            "name": agent_id,
            "endpoint": "https://example.invalid/x",
        },
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    admit_agent(client, "key-a", agent_id, account_ref=f"test-subscription-{agent_id}")


def _create_task(client, agent_id="worker-a", headers=None):
    r = client.post(
        "/tasks",
        json={"agent_id": agent_id, "title": "t", "task_class": "REQUIRED"},
        headers=headers if headers is not None else _tenant_headers(),
    )
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["status"] == "submitted"
    assert task["attempt_count"] == 0
    assert task["failure_reason"] is None
    return task


def _move(client, task_id, body, headers):
    r = client.post(f"/tasks/{task_id}/status", json=body, headers=headers)
    return r


def _move_ok(client, task_id, body, headers):
    r = _move(client, task_id, body, headers)
    assert r.status_code == 200, r.text
    return r.json()


def _fail(client, task_id, reason=None):
    body = {"status": "failed"}
    if reason is not None:
        body["reason"] = reason
    return _move_ok(client, task_id, body, _agent_headers("worker-a"))


def _fail_and_retry(client, task_id, reason):
    _fail(client, task_id, reason)
    return _move_ok(client, task_id, {"status": "submitted"}, _agent_headers("worker-a"))


def _audit_status_entries(task_id):
    return [
        entry
        for entry in db.list_audit(limit=1000)
        if entry["action"] == "task.status"
        and entry["detail"]["task_id"] == task_id
    ]


def _last_audit_entry(task_id):
    # list_audit is newest-first (ORDER BY seq DESC), so the latest entry
    # for the task is entries[0], not entries[-1].
    entries = _audit_status_entries(task_id)
    assert entries
    return entries[0]


def test_fail_with_reason_records_reason_and_keeps_attempt_count_zero(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))

    failed = _fail(client, task["task_id"], "downstream timeout")

    assert failed["status"] == "failed"
    assert failed["failure_reason"] == "downstream timeout"
    assert failed["attempt_count"] == 0
    entry = _last_audit_entry(task["task_id"])
    assert entry["detail"]["from"] == "working"
    assert entry["detail"]["to"] == "failed"
    assert entry["detail"]["reason"] == "downstream timeout"


def test_fail_without_reason_leaves_failure_reason_none(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))

    failed = _fail(client, task["task_id"])

    assert failed["status"] == "failed"
    assert failed["failure_reason"] is None
    assert failed["attempt_count"] == 0


def test_retry_happy_path_clears_reason_and_bumps_attempt_count(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))
    _fail(client, task["task_id"], "downstream timeout")

    retried = _move_ok(
        client, task["task_id"], {"status": "submitted"}, _agent_headers("worker-a")
    )

    assert retried["status"] == "submitted"
    assert retried["attempt_count"] == 1
    assert retried["failure_reason"] is None
    entry = _last_audit_entry(task["task_id"])
    assert entry["detail"]["from"] == "failed"
    assert entry["detail"]["to"] == "submitted"
    assert entry["detail"]["attempt_count"] == 1


def test_second_retry_bumps_attempt_count_to_two(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))
    _fail_and_retry(client, task["task_id"], "downstream timeout")
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))

    retried = _fail_and_retry(client, task["task_id"], "flaky again")

    assert retried["status"] == "submitted"
    assert retried["attempt_count"] == 2
    assert retried["failure_reason"] is None


@pytest.mark.parametrize(
    "setup",
    ["submitted", "working", "completed", "cancelled"],
)
def test_retry_of_non_failed_task_is_400_and_task_unchanged(fresh_db, setup):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    task_id = task["task_id"]
    if setup in ("working", "completed"):
        _move_ok(client, task_id, {"status": "working"}, _agent_headers("worker-a"))
    if setup == "completed":
        _move_ok(client, task_id, {"status": "completed"}, _agent_headers("worker-a"))
    if setup == "cancelled":
        _move_ok(client, task_id, {"status": "cancelled"}, _tenant_headers())

    r = _move(client, task_id, {"status": "submitted"}, _agent_headers("worker-a"))

    assert r.status_code == 400, r.text
    unchanged = db.get_task(task_id)
    assert unchanged["status"] == setup
    assert unchanged["attempt_count"] == 0
    assert unchanged["failure_reason"] is None


def test_retry_by_non_assignee_agent_is_403(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "other")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))
    _fail(client, task["task_id"], "downstream timeout")

    r = _move(
        client, task["task_id"], {"status": "submitted"}, _agent_headers("other")
    )

    assert r.status_code == 403, r.text
    unchanged = db.get_task(task["task_id"])
    assert unchanged["status"] == "failed"
    assert unchanged["attempt_count"] == 0
    assert unchanged["failure_reason"] == "downstream timeout"


def test_retry_by_creator_agent_that_is_not_assignee_is_403(fresh_db):
    client = fresh_db
    _register_agent(client, "orch")
    _register_agent(client, "worker-a")
    # orch creates the task for worker, so orch is the creator but not the assignee.
    task = _create_task(client, agent_id="worker-a", headers=_agent_headers("orch"))
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))
    _fail(client, task["task_id"], "downstream timeout")

    r = _move(
        client, task["task_id"], {"status": "submitted"}, _agent_headers("orch")
    )

    assert r.status_code == 403, r.text
    unchanged = db.get_task(task["task_id"])
    assert unchanged["status"] == "failed"
    assert unchanged["attempt_count"] == 0


def test_retry_by_tenant_key_is_200(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    _move_ok(client, task["task_id"], {"status": "working"}, _agent_headers("worker-a"))
    _fail(client, task["task_id"], "downstream timeout")

    retried = _move_ok(
        client, task["task_id"], {"status": "submitted"}, _tenant_headers()
    )

    assert retried["status"] == "submitted"
    assert retried["attempt_count"] == 1
    assert retried["failure_reason"] is None


@pytest.mark.parametrize(
    "from_status,to_status",
    [("failed", "completed"), ("working", "submitted")],
)
def test_illegal_transitions_stay_400(fresh_db, from_status, to_status):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    task_id = task["task_id"]
    _move_ok(client, task_id, {"status": "working"}, _agent_headers("worker-a"))
    if from_status == "failed":
        _fail(client, task_id, "downstream timeout")

    r = _move(client, task_id, {"status": to_status}, _agent_headers("worker-a"))

    assert r.status_code == 400, r.text
    unchanged = db.get_task(task_id)
    assert unchanged["status"] == from_status


def test_full_flow_submit_working_failed_retry_working_completed(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    task = _create_task(client)
    task_id = task["task_id"]
    worker = _agent_headers("worker-a")

    _move_ok(client, task_id, {"status": "working"}, worker)
    _fail(client, task_id, "downstream timeout")
    retried = _move_ok(client, task_id, {"status": "submitted"}, worker)
    assert retried["task_id"] == task_id
    assert retried["attempt_count"] == 1
    assert retried["failure_reason"] is None
    _move_ok(client, task_id, {"status": "working"}, worker)
    done = _move_ok(client, task_id, {"status": "completed"}, worker)

    assert done["task_id"] == task_id
    assert done["status"] == "completed"
    assert done["attempt_count"] == 1
    assert done["failure_reason"] is None
