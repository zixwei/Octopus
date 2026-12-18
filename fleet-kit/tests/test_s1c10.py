"""S1C10 multi-agent parallel execution: minimal fan-out primitive.

POST /tasks/batch creates N tasks sharing one group_id (client-supplied or
server-generated); GET /tasks?group_id= lists exactly that group.
Validation is all-or-nothing: any subtask failure rejects the whole batch
with the same status single POST /tasks would return, and nothing is created.
Statuses, messages, receipts and audit stay per-task independent (unchanged).
Out of scope (muse #tih4s4): batch cancel, batch retry, aggregation.
"""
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
                    "agent-key-agent-c": {
                        "agent_id": "agent-c",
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


def _register_agents(client, agent_ids):
    for agent_id in agent_ids:
        _register_agent(client, agent_id)


def _batch(client, tasks, headers=None, group_id=None):
    body = {"tasks": tasks}
    if group_id is not None:
        body["group_id"] = group_id
    return client.post("/tasks/batch", json=body, headers=headers or _tenant_headers())


def _task(agent_id, title=None, task_class=None):
    body = {"agent_id": agent_id, "title": title or f"task for {agent_id}"}
    if task_class is not None:
        body["task_class"] = task_class
    return body


def test_batch_creates_three_tasks_with_one_shared_group_id(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper", "agent-c"])
    r = _batch(
        client,
        [_task("worker-a"), _task("helper"), _task("agent-c")],
        group_id="group-1",
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["group_id"] == "group-1"
    assert len(data["tasks"]) == 3
    assert [t["agent_id"] for t in data["tasks"]] == ["worker-a", "helper", "agent-c"]
    assert all(t["status"] == "submitted" for t in data["tasks"])
    assert all(t["group_id"] == "group-1" for t in data["tasks"])
    assert len({t["task_id"] for t in data["tasks"]}) == 3
    assert len({t["trace_id"] for t in data["tasks"]}) == 3


def test_client_supplied_group_id_is_honored(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a"])
    r = _batch(client, [_task("worker-a")], group_id="my-group")
    assert r.status_code == 200, r.text
    assert r.json()["group_id"] == "my-group"
    assert r.json()["tasks"][0]["group_id"] == "my-group"


def test_server_generates_group_id_when_absent(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a"])
    r = _batch(client, [_task("worker-a")])
    assert r.status_code == 200, r.text
    assert isinstance(r.json()["group_id"], str)
    assert r.json()["group_id"] != ""
    assert r.json()["tasks"][0]["group_id"] == r.json()["group_id"]


def test_get_tasks_by_group_id_returns_only_batch_in_order(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper", "agent-c"])
    r1 = _batch(
        client, [_task("worker-a", "a1"), _task("helper", "a2")], group_id="group-a"
    )
    r2 = _batch(
        client, [_task("agent-c", "b1"), _task("worker-a", "b2")], group_id="group-b"
    )
    assert r1.status_code == 200 and r2.status_code == 200
    got_a = client.get(
        "/tasks", params={"group_id": "group-a"}, headers=_tenant_headers()
    )
    got_b = client.get(
        "/tasks", params={"group_id": "group-b"}, headers=_tenant_headers()
    )
    assert got_a.status_code == 200 and got_b.status_code == 200
    assert [t["title"] for t in got_a.json()] == ["a1", "a2"]
    assert [t["title"] for t in got_b.json()] == ["b1", "b2"]
    assert all(t["group_id"] == "group-a" for t in got_a.json())
    assert all(t["group_id"] == "group-b" for t in got_b.json())


def test_group_isolation_across_tenants(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper"])
    r = _batch(client, [_task("worker-a"), _task("helper")], group_id="group-1")
    assert r.status_code == 200, r.text
    got = client.get(
        "/tasks", params={"group_id": "group-1"}, headers=_tenant_b_headers()
    )
    assert got.status_code == 200
    assert got.json() == []


def test_agent_creator_can_dispatch_off_403_nothing_created(fresh_db):
    # #qsbm6z: the old AI_FLEET_TASK_DELEGATION whitelist no longer
    # gates same-tenant dispatch; the owner's can_dispatch switch does.
    client = fresh_db
    _register_agents(client, ["orch", "worker-a", "helper"])
    r = client.patch("/agents/orch", headers=_tenant_headers(),
                     json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    r = _batch(
        client,
        [_task("worker-a"), _task("helper")],
        headers=_agent_headers("orch"),
        group_id="group-deny",
    )
    assert r.status_code == 403, r.text
    assert client.get("/tasks", headers=_tenant_headers()).json() == []


def test_unknown_assignee_400_nothing_created(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a"])
    r = _batch(
        client,
        [_task("worker-a"), _task("ghost")],
        group_id="group-ghost",
    )
    assert r.status_code == 400, r.text
    assert client.get("/tasks", headers=_tenant_headers()).json() == []


def test_invalid_task_class_400_nothing_created(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper"])
    r = _batch(
        client,
        [_task("worker-a"), _task("helper", task_class="BOGUS")],
        group_id="group-bad-class",
    )
    assert r.status_code == 400, r.text
    assert client.get("/tasks", headers=_tenant_headers()).json() == []


def test_single_create_unchanged_and_unfiltered_lists_all(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper"])
    r = client.post(
        "/tasks", json=_task("worker-a", "single"), headers=_tenant_headers()
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_id"] is None
    rb = _batch(client, [_task("helper", "batched")], group_id="group-1")
    assert rb.status_code == 200, rb.text
    all_tasks = client.get("/tasks", headers=_tenant_headers()).json()
    assert [t["title"] for t in all_tasks] == ["single", "batched"]


def test_parallel_non_interference_status_and_messages(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a", "helper"])
    r = _batch(client, [_task("worker-a"), _task("helper")], group_id="group-par")
    assert r.status_code == 200, r.text
    task_a, task_b = r.json()["tasks"]
    for task, agent in ((task_a, "worker-a"), (task_b, "helper")):
        resp = client.post(
            f"/tasks/{task['task_id']}/status",
            json={"status": "working"},
            headers=_agent_headers(agent),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "working"
    resp = client.post(
        f"/tasks/{task_a['task_id']}/status",
        json={"status": "completed"},
        headers=_agent_headers("worker-a"),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"
    listed = {t["task_id"]: t for t in client.get("/tasks", headers=_tenant_headers()).json()}
    assert listed[task_a["task_id"]]["status"] == "completed"
    assert listed[task_b["task_id"]]["status"] == "working"
    for task, agent in ((task_a, "worker-a"), (task_b, "helper")):
        resp = client.post(
            f"/tasks/{task['task_id']}/messages",
            json={
                "sender_agent_id": agent,
                "event_type": "test",
                "payload": {"n": 1},
            },
            headers=_agent_headers(agent),
        )
        assert resp.status_code == 200, resp.text
    msgs_a = client.get(
        f"/tasks/{task_a['task_id']}/messages", headers=_tenant_headers()
    )
    msgs_b = client.get(
        f"/tasks/{task_b['task_id']}/messages", headers=_tenant_headers()
    )
    assert msgs_a.status_code == 200 and msgs_b.status_code == 200
    assert len(msgs_a.json()) == 1
    assert len(msgs_b.json()) == 1
    assert msgs_a.json()[0]["sender_agent_id"] == "worker-a"
    assert msgs_b.json()[0]["sender_agent_id"] == "helper"
    resp = client.post(
        f"/tasks/{task_b['task_id']}/status",
        json={"status": "completed"},
        headers=_agent_headers("helper"),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "completed"


def test_batch_empty_tasks_422(fresh_db):
    client = fresh_db
    r = _batch(client, [], group_id="group-empty")
    assert r.status_code == 422, r.text
    assert client.get("/tasks", headers=_tenant_headers()).json() == []


def test_unknown_group_id_returns_empty_list(fresh_db):
    client = fresh_db
    _register_agents(client, ["worker-a"])
    r = _batch(client, [_task("worker-a")], group_id="group-1")
    assert r.status_code == 200, r.text
    got = client.get(
        "/tasks", params={"group_id": "no-such-group"}, headers=_tenant_headers()
    )
    assert got.status_code == 200
    assert got.json() == []
