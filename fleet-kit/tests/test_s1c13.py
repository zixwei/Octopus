import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.config as config
import app.storage as db
from app.identity.keyhash import hash_key, hash_key_map
from app import sandbox as sandbox_service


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
                    "agent-key-worker": {
                        "agent_id": "worker",
                        "tenant_id": "tenant-a",
                    },
                    "agent-key-helper": {
                        "agent_id": "helper",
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
    r = client.post(f"/agents/{agent_id}/approve", headers=_tenant_headers())
    assert r.status_code == 200, r.text


def _task_id(task):
    return task.get("id") or task.get("task_id")


def _create_batch(client):
    # Batch creation validates assignees (unknown assignee -> 400), so
    # both agents must be registered + approved first.
    _register_agent(client, "worker")
    _register_agent(client, "helper")
    r = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {"agent_id": "worker", "title": "a", "task_class": "REQUIRED"},
                {"agent_id": "helper", "title": "b", "task_class": "REQUIRED"},
            ]
        },
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["tasks"][0].get("group_id") == data["group_id"]
    assert data["tasks"][1].get("group_id") == data["group_id"]
    return data["group_id"], _task_id(data["tasks"][0]), _task_id(data["tasks"][1])


def _approve(client, task_id, operation):
    r = client.post(
        f"/tasks/{task_id}/approvals",
        json={"operation": operation},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    return r.json()


# --- Direct decide() unit tests ---


@pytest.mark.parametrize("kind", ["list_dir", "read_file", "write_file"])
def test_member_can_use_own_group_shared_path(kind):
    decision = sandbox_service.decide(
        "task-a",
        {"kind": kind, "path": "/workspace/shared/g-1/notes.txt"},
        group_id="g-1",
    )
    assert decision["allowed"] is True
    assert decision["reason"] is None


def test_member_denied_other_group_shared_path():
    decision = sandbox_service.decide(
        "task-a",
        {"kind": "write_file", "path": "/workspace/shared/g-2/x.txt"},
        group_id="g-1",
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "fs_outside_sandbox"
    assert decision["boundary"] == "fs"


def test_no_group_denied_any_shared_path():
    decision = sandbox_service.decide(
        "task-a",
        {"kind": "read_file", "path": "/workspace/shared/g-1/x.txt"},
        group_id=None,
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "fs_outside_sandbox"
    assert decision["boundary"] == "fs"


def test_own_task_path_still_allowed():
    decision = sandbox_service.decide(
        "task-a",
        {"kind": "write_file", "path": "/workspace/task-a/x.txt"},
        group_id="g-1",
    )
    assert decision["allowed"] is True
    assert decision["reason"] is None


def test_cross_task_path_still_denied():
    decision = sandbox_service.decide(
        "task-a",
        {"kind": "read_file", "path": "/workspace/task-b/x.txt"},
        group_id="g-1",
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "fs_outside_sandbox"
    assert decision["boundary"] == "fs"


def test_dotdot_traversal_denied():
    for path in (
        "/workspace/shared/g-1/../g-2/x.txt",
        "/workspace/shared/g-1/../../etc/passwd",
    ):
        decision = sandbox_service.decide(
            "task-a",
            {"kind": "read_file", "path": path},
            group_id="g-1",
        )
        assert decision["allowed"] is False, path
        assert decision["reason"] == "fs_outside_sandbox"
        assert decision["boundary"] == "fs"


def test_component_prefix_trick_denied():
    for path in (
        "/workspace/shared/g-1-x/x.txt",
        "/workspace/task-a-x/x.txt",
    ):
        decision = sandbox_service.decide(
            "task-a",
            {"kind": "read_file", "path": path},
            group_id="g-1",
        )
        assert decision["allowed"] is False, path
        assert decision["reason"] == "fs_outside_sandbox"
        assert decision["boundary"] == "fs"


def test_non_fs_kinds_unchanged():
    decision = sandbox_service.decide(
        "task-a",
        {"kind": "network_fetch", "host": "example.invalid"},
        group_id="g-1",
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "network_not_allowlisted"

    decision = sandbox_service.decide(
        "task-a",
        {"kind": "read_env", "name": "X"},
        group_id="g-1",
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "env_not_visible"


# --- Route tests: POST /tasks/{task_id}/approvals ---


def test_route_both_members_can_write_shared_path(fresh_db):
    client = fresh_db
    gid, t1, t2 = _create_batch(client)
    for task_id in (t1, t2):
        decision = _approve(
            client,
            task_id,
            {"kind": "write_file", "path": f"/workspace/shared/{gid}/out.txt"},
        )
        assert decision["allowed"] is True, task_id
        assert decision["reason"] is None


def test_route_member_denied_other_group_and_audited(fresh_db):
    client = fresh_db
    gid, t1, t2 = _create_batch(client)
    decision = _approve(
        client,
        t1,
        {"kind": "read_file", "path": "/workspace/shared/g-other/x.txt"},
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "fs_outside_sandbox"
    assert decision["boundary"] == "fs"

    entries = db.list_audit(limit=1000)
    denied = [
        e
        for e in entries
        if e.get("action") == "sandbox.denied"
        and isinstance(e.get("detail"), dict)
        and e["detail"].get("task_id") == t1
    ]
    assert denied, "expected a sandbox.denied audit entry for the denied task"


def test_route_single_task_denied_shared_path(fresh_db):
    client = fresh_db
    _register_agent(client, "worker")
    r = client.post(
        "/tasks",
        json={"agent_id": "worker", "title": "t", "task_class": "REQUIRED"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    task = r.json()
    assert task.get("group_id") is None
    decision = _approve(
        client,
        _task_id(task),
        {"kind": "read_file", "path": "/workspace/shared/g-1/x.txt"},
    )
    assert decision["allowed"] is False
    assert decision["reason"] == "fs_outside_sandbox"
    assert decision["boundary"] == "fs"
