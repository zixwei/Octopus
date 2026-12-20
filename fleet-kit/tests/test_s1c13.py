import base64
import hashlib
import json

import pytest
from conftest import admit_agent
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
                    "agent-key-worker-a": {
                        "agent_id": "worker-a",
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
    admit_agent(client, "key-a", agent_id, account_ref=f"test-subscription-{agent_id}")


def _task_id(task):
    return task.get("id") or task.get("task_id")


def _create_batch(client):
    # Batch creation validates assignees (unknown assignee -> 400), so
    # both agents must be registered + approved first.
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    r = client.post(
        "/tasks/batch",
        json={
            "tasks": [
                {"agent_id": "worker-a", "title": "a", "task_class": "REQUIRED"},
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
    _register_agent(client, "worker-a")
    r = client.post(
        "/tasks",
        json={"agent_id": "worker-a", "title": "t", "task_class": "REQUIRED"},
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


def _create_task(client, agent_id="worker-a"):
    _register_agent(client, agent_id)
    r = client.post(
        "/tasks",
        json={"agent_id": agent_id, "title": "t", "task_class": "REQUIRED"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _create_artifact(client, task_id, data, content_type="text/plain"):
    r = client.post(
        f"/tasks/{task_id}/artifacts",
        json={"content_type": content_type, "total_size": len(data)},
        headers=_tenant_headers(),
    )
    assert r.status_code == 201, r.text
    return r.json()["artifact_id"]


def _upload_chunk(client, task_id, artifact_id, index, chunk,
                  last_chunk, content_type="text/plain"):
    r = client.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/chunks",
        json={
            "index": index,
            "sha256": hashlib.sha256(chunk).hexdigest(),
            "size": len(chunk),
            "lastChunk": last_chunk,
            "content_type": content_type,
            "data": base64.b64encode(chunk).decode("ascii"),
        },
        headers=_tenant_headers(),
    )
    return r


def _complete_artifact(client, task_id, artifact_id):
    r = client.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/complete",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    return r.json()


def _upload_completed_artifact(client, task_id, data: bytes,
                               content_type="text/plain"):
    artifact_id = _create_artifact(client, task_id, data, content_type)
    r = _upload_chunk(client, task_id, artifact_id, 0, data, True, content_type)
    assert r.status_code == 200, r.text
    _complete_artifact(client, task_id, artifact_id)
    return artifact_id


def _complete_task(client, task_id):
    for status in ("working", "completed"):
        r = client.post(
            f"/tasks/{task_id}/status",
            json={"status": status},
            headers=_tenant_headers(),
        )
        assert r.status_code == 200, r.text


def test_read_back_single_chunk(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"hello shared workspace"
    artifact_id = _upload_completed_artifact(client, task_id, data)

    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert base64.b64decode(body["data"]) == data
    assert body["sha256"] == hashlib.sha256(data).hexdigest()
    assert body["status"] == "COMPLETED"
    assert body["content_type"] == "text/plain"
    assert body["total_size"] == len(data)


def test_read_back_multi_chunk(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"0123456789" * 3
    artifact_id = _create_artifact(client, task_id, data)

    r = _upload_chunk(client, task_id, artifact_id, 0, data[:10], False)
    assert r.status_code == 200, r.text
    r = _upload_chunk(client, task_id, artifact_id, 1, data[10:], True)
    assert r.status_code == 200, r.text
    _complete_artifact(client, task_id, artifact_id)

    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert base64.b64decode(body["data"]) == data
    assert body["sha256"] == hashlib.sha256(data).hexdigest()
    assert body["total_size"] == len(data)


def test_read_not_completed_409(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"not finished yet"

    # One chunk, lastChunk False: still UPLOADING.
    artifact_id = _create_artifact(client, task_id, data)
    r = _upload_chunk(client, task_id, artifact_id, 0, data, False)
    assert r.status_code == 200, r.text
    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 409, r.text

    # No chunks at all: also still UPLOADING.
    empty_id = _create_artifact(client, task_id, data)
    r = client.get(
        f"/tasks/{task_id}/artifacts/{empty_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 409, r.text


def test_read_failed_artifact_409(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    artifact_id = _create_artifact(client, task_id, b"x")
    r = client.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/chunks",
        json={
            "index": 0,
            "sha256": "0" * 64,
            "size": 1,
            "lastChunk": True,
            "content_type": "text/plain",
            "data": base64.b64encode(b"x").decode("ascii"),
        },
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text

    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 409, r.text


def test_read_unknown_artifact_404(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    r = client.get(
        f"/tasks/{task_id}/artifacts/does-not-exist",
        headers=_tenant_headers(),
    )
    assert r.status_code == 404, r.text


def test_read_other_task_artifact_404(fresh_db):
    client = fresh_db
    task1_id = _create_task(client, agent_id="worker-a")
    # Use a different agent for the second task so _create_task does not
    # re-register the same agent.
    task2_id = _create_task(client, agent_id="helper")
    data = b"belongs to task 1"
    artifact_id = _upload_completed_artifact(client, task1_id, data)

    r = client.get(
        f"/tasks/{task2_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 404, r.text


def test_read_cross_tenant_404(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"tenant-a only"
    artifact_id = _upload_completed_artifact(client, task_id, data)

    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_b_headers(),
    )
    assert r.status_code == 404, r.text


def test_read_unknown_task_404(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"orphan lookup"
    artifact_id = _upload_completed_artifact(client, task_id, data)

    r = client.get(
        f"/tasks/no-such-task/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 404, r.text


def test_upload_completeness_then_read(fresh_db):
    client = fresh_db
    task_id = _create_task(client)
    data = b"complete T14 flow"

    r = client.post(
        f"/tasks/{task_id}/artifacts",
        json={"content_type": "text/plain", "total_size": len(data)},
        headers=_tenant_headers(),
    )
    assert r.status_code == 201, r.text
    artifact_id = r.json()["artifact_id"]

    r = _upload_chunk(client, task_id, artifact_id, 0, data, True)
    assert r.status_code == 200, r.text
    assert r.json()["received_size"] == len(data)
    assert r.json()["chunk_count"] == 1
    assert r.json()["last_chunk_received"] is True

    r = client.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/complete",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    assert r.json()["received_size"] == len(data)
    assert r.json()["total_size"] == len(data)

    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert base64.b64decode(r.json()["data"]) == data
    assert r.json()["sha256"] == hashlib.sha256(data).hexdigest()


def test_handover_artifact_still_readable(fresh_db):
    client = fresh_db
    task_id = _create_task(client, agent_id="worker-a")
    data = b"handover payload"
    artifact_id = _upload_completed_artifact(client, task_id, data)

    _register_agent(client, "helper")
    _complete_task(client, task_id)

    r = client.post(
        f"/tasks/{task_id}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["relayed_from"] == task_id
    assert len(body["artifacts"]) == 1
    assert body["artifacts"][0]["artifact_id"] == artifact_id

    # Relay does NOT copy artifact rows: the artifact stays readable
    # under the source task id, not under the follow-up task id.
    r = client.get(
        f"/tasks/{task_id}/artifacts/{artifact_id}",
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert base64.b64decode(r.json()["data"]) == data
    assert r.json()["sha256"] == hashlib.sha256(data).hexdigest()
