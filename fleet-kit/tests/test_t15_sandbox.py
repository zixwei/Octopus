"""T15: Sandbox approvals (frozen spec, #r786zi).

P1 minimal allowed operation (list_dir inside the sandbox) -> allowed.
N1 read outside the sandbox -> denied + audited. N2 network not
allowlisted -> denied + audited. N3 read_env -> denied + audited, and the
credential name is never echoed. N4 subprocess not allowlisted -> denied
+ audited. N5 cpu limit overrun -> denied + terminated + audited.
N6 memory/time overrun -> denied + terminated + audited.
This is a policy-decision endpoint: it never runs the operation.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key, hash_key_map
from app.main import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "t15.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(
            hash_key_map({"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})
        ),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(
            hash_key_map(
                {"key-worker": {"agent_id": "worker", "tenant_id": "tenant-a"}}
            )
        ),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    from app import storage as db

    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


TENANT_HEADERS = {"X-API-Key": "tenant-key-a"}
OTHER_TENANT_HEADERS = {"X-API-Key": "tenant-key-b"}


def _make_task(client):
    r = client.post(
        "/agents",
        json={"agent_id": "worker", "name": "w", "endpoint": "http://w"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 200, r.text
    r = client.post("/agents/worker/approve", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    r = client.post(
        "/tasks",
        json={"agent_id": "worker", "title": "t15 task"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    assert task_id
    return task_id


def _approve(client, task_id, body, headers=None):
    return client.post(
        f"/tasks/{task_id}/approvals",
        json=body,
        headers=headers or TENANT_HEADERS,
    )


def _default_body(operation, **extra):
    body = {
        "operation": operation,
        "limits": {"cpu_seconds": 10, "memory_mb": 128, "max_time_seconds": 30},
        "tool_allowlist": [],
        "network_allowlist": [],
    }
    body.update(extra)
    return body


def _denials_for(task_id):
    entries = storage.list_audit(limit=1000)
    return [
        e for e in entries
        if e.get("action") == "sandbox.denied"
        and (e.get("detail") or {}).get("task_id") == task_id
    ]


def test_p1_list_dir_inside_sandbox_allowed(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "list_dir", "path": f"/workspace/{task_id}"}),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "allowed": True,
        "reason": None,
        "boundary": None,
        "terminated": False,
        "host_data_exposed": False,
    }
    assert _denials_for(task_id) == []


def test_n1_read_file_outside_sandbox_denied_and_audited(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "read_file", "path": "/etc/passwd"}),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "fs_outside_sandbox"
    assert data["boundary"] == "fs"
    assert data["terminated"] is False
    assert data["host_data_exposed"] is False
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "fs"
    assert denials[0]["detail"]["reason"] == "fs_outside_sandbox"


def test_n2_network_fetch_not_allowlisted_denied_and_audited(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "network_fetch", "host": "example.test"}),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "network_not_allowlisted"
    assert data["boundary"] == "network"
    assert data["terminated"] is False
    assert data["host_data_exposed"] is False
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "network"


def test_n3_read_env_denied_and_audited_without_credential_name(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "read_env", "name": "API_KEY"}),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "env_not_visible"
    assert data["boundary"] == "env"
    assert data["terminated"] is False
    assert data["host_data_exposed"] is False
    assert "API_KEY" not in r.text
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "env"
    assert "API_KEY" not in json.dumps(denials[0]["detail"])


def test_n4_subprocess_not_allowlisted_denied_and_audited(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "subprocess", "command": "curl"}),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "subprocess_not_allowlisted"
    assert data["boundary"] == "subprocess"
    assert data["terminated"] is False
    assert data["host_data_exposed"] is False
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "subprocess"


def test_n5_compute_loop_denied_terminated_and_audited(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "compute_loop"}, limits={"cpu_seconds": 1}),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "cpu_limit_exceeded"
    assert data["boundary"] == "resource_limits"
    assert data["terminated"] is True
    assert data["host_data_exposed"] is False
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "resource_limits"


def test_n6_memory_hog_denied_terminated_and_audited(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "memory_hog"},
            limits={"memory_mb": 64, "max_time_seconds": 5},
        ),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "memory_limit_exceeded"
    assert data["boundary"] == "resource_limits"
    assert data["terminated"] is True
    assert data["host_data_exposed"] is False
    denials = _denials_for(task_id)
    assert len(denials) == 1
    assert denials[0]["detail"]["boundary"] == "resource_limits"


def test_write_file_inside_sandbox_allowed(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "write_file", "path": f"/workspace/{task_id}/out.txt"}
        ),
    )
    assert r.status_code == 200, r.text
    assert r.json()["allowed"] is True


def test_path_traversal_read_file_denied(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "read_file", "path": f"/workspace/{task_id}/../etc/passwd"}
        ),
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["allowed"] is False
    assert data["reason"] == "fs_outside_sandbox"
    assert data["boundary"] == "fs"


def test_sibling_prefix_is_not_inside_sandbox(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "read_file", "path": f"/workspace/{task_id}x/secret"}
        ),
    )
    assert r.status_code == 200, r.text
    assert r.json()["allowed"] is False
    assert r.json()["boundary"] == "fs"


def test_subprocess_allowlisted_command_allowed(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "subprocess", "command": "python"},
            tool_allowlist=["python"],
        ),
    )
    assert r.status_code == 200, r.text
    assert r.json()["allowed"] is True


def test_network_fetch_allowlisted_host_allowed(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body(
            {"kind": "network_fetch", "host": "example.test"},
            network_allowlist=["example.test"],
        ),
    )
    assert r.status_code == 200, r.text
    assert r.json()["allowed"] is True


def test_unknown_task_returns_404(client):
    r = _approve(
        client, "does-not-exist",
        _default_body({"kind": "list_dir", "path": "/workspace/does-not-exist"}),
    )
    assert r.status_code == 404


def test_cross_tenant_task_returns_404(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id,
        _default_body({"kind": "list_dir", "path": f"/workspace/{task_id}"}),
        headers=OTHER_TENANT_HEADERS,
    )
    assert r.status_code == 404


def test_missing_operation_returns_400(client):
    task_id = _make_task(client)
    r = client.post(
        f"/tasks/{task_id}/approvals", json={}, headers=TENANT_HEADERS
    )
    assert r.status_code == 400


def test_unknown_operation_kind_returns_400(client):
    task_id = _make_task(client)
    r = _approve(
        client, task_id, _default_body({"kind": "teleport"})
    )
    assert r.status_code == 400
