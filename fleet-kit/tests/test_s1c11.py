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


def _create_task(client, agent_id="worker-a", title="Source task",
                 task_class="REQUIRED"):
    r = client.post(
        "/tasks",
        json={"agent_id": agent_id, "title": title, "task_class": task_class},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _set_status(client, task_id, status, agent):
    r = client.post(
        f"/tasks/{task_id}/status",
        json={"status": status},
        headers=_agent_headers(agent),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _complete_task(client, task_id, agent):
    _set_status(client, task_id, "working", agent)
    return _set_status(client, task_id, "completed", agent)


def _list_tasks(client, headers=None):
    r = client.get("/tasks", headers=headers or _tenant_headers())
    assert r.status_code == 200, r.text
    data = r.json()
    if isinstance(data, list):
        return data
    return data.get("tasks", [])


# --- T14 artifact helpers (verbatim pattern from tests/test_t14_artifact.py) ---

def _create_artifact(c, task_id, total_size=2560, content_type="text/plain"):
    r = c.post(f"/tasks/{task_id}/artifacts",
               json={"content_type": content_type, "total_size": total_size},
               headers={"X-API-Key": "key-a"})
    assert r.status_code == 201, r.text
    return r.json()


def _chunk(c, task_id, artifact_id, data, index, last=False,
           sha256=None, size=None, content_type="text/plain"):
    if sha256 is None:
        sha256 = hashlib.sha256(data).hexdigest()
    if size is None:
        size = len(data)
    return c.post(
        f"/tasks/{task_id}/artifacts/{artifact_id}/chunks",
        json={"index": index, "sha256": sha256, "size": size,
              "lastChunk": last, "content_type": content_type,
              "data": base64.b64encode(data).decode()},
        headers={"X-API-Key": "key-a"})


def _complete(c, task_id, artifact_id):
    return c.post(f"/tasks/{task_id}/artifacts/{artifact_id}/complete",
                  headers={"X-API-Key": "key-a"})


def _upload_completed_artifact(client, task_id, data):
    art = _create_artifact(client, task_id, total_size=len(data))
    r = _chunk(client, task_id, art["artifact_id"], data, 0, last=True)
    assert r.status_code == 200, r.text
    r = _complete(client, task_id, art["artifact_id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED", r.text
    return r.json()


def _upload_uploading_artifact(client, task_id, data):
    art = _create_artifact(client, task_id, total_size=len(data) * 2)
    r = _chunk(client, task_id, art["artifact_id"], data, 0, last=False)
    assert r.status_code == 200, r.text
    return art


def _completed_source_with_artifacts(client, n=2):
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    source = _create_task(client, agent_id="worker-a", title="Source task")
    arts = [
        _upload_completed_artifact(client, source["task_id"], f"payload-{i}".encode())
        for i in range(n)
    ]
    _complete_task(client, source["task_id"], "worker-a")
    return source, arts


def test_relay_happy_path(fresh_db):
    client = fresh_db
    source, arts = _completed_source_with_artifacts(client, n=2)
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    follow_up = body["task"]
    assert follow_up["status"] == "submitted"
    assert follow_up["relayed_from_task_id"] == source["task_id"]
    assert follow_up["agent_id"] == "helper"
    assert follow_up["title"] == "Relay of Source task"
    assert body["relayed_from"] == source["task_id"]
    assert [a["artifact_id"] for a in body["artifacts"]] == [
        a["artifact_id"] for a in arts
    ]
    assert [a["total_size"] for a in body["artifacts"]] == [
        a["total_size"] for a in arts
    ]
    assert all(a["status"] == "COMPLETED" for a in body["artifacts"])
    r = client.get(
        f"/tasks/{source['task_id']}/artifacts", headers=_tenant_headers()
    )
    assert r.status_code == 200, r.text
    assert [a["artifact_id"] for a in r.json()] == [
        a["artifact_id"] for a in arts
    ]


def test_relay_does_not_carry_uploading_artifact(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    source = _create_task(client, agent_id="worker-a", title="Source task")
    done = _upload_completed_artifact(client, source["task_id"], b"done")
    _upload_uploading_artifact(client, source["task_id"], b"partial")
    _complete_task(client, source["task_id"], "worker-a")
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    assert [a["artifact_id"] for a in r.json()["artifacts"]] == [
        done["artifact_id"]
    ]
    assert r.json()["artifacts"][0]["status"] == "COMPLETED"


def test_relay_working_source_returns_400_and_creates_nothing(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    source = _create_task(client, agent_id="worker-a", title="Source task")
    _set_status(client, source["task_id"], "working", "worker-a")
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_submitted_source_returns_400_and_creates_nothing(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    source = _create_task(client, agent_id="worker-a", title="Source task")
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_unknown_source_returns_404(fresh_db):
    client = fresh_db
    _register_agent(client, "helper")
    r = client.post(
        "/tasks/does-not-exist/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 404, r.text


def test_relay_cross_tenant_source_returns_404(fresh_db):
    client = fresh_db
    source, _arts = _completed_source_with_artifacts(client, n=1)
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_b_headers(),
    )
    assert r.status_code == 404, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_agent_can_dispatch_off_returns_403(fresh_db):
    client = fresh_db
    # #qsbm6z: same-tenant relay is allowed by default; the owner's
    # can_dispatch switch is the gate (old whitelist superseded).
    _register_agent(client, "orch")
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    r = client.patch("/agents/orch", headers=_tenant_headers(),
                     json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    source = _create_task(client, agent_id="worker-a", title="Source task")
    _complete_task(client, source["task_id"], "worker-a")
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_agent_headers("orch"),
    )
    assert r.status_code == 403, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_unknown_assignee_returns_400_and_creates_nothing(fresh_db):
    client = fresh_db
    source, _arts = _completed_source_with_artifacts(client, n=1)
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "ghost"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_invalid_task_class_returns_400_and_creates_nothing(fresh_db):
    client = fresh_db
    source, _arts = _completed_source_with_artifacts(client, n=1)
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper", "task_class": "NOPE"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 400, r.text
    assert [t["task_id"] for t in _list_tasks(client)] == [source["task_id"]]


def test_relay_chain_carries_only_immediate_source_artifacts(fresh_db):
    client = fresh_db
    source, orig_arts = _completed_source_with_artifacts(client, n=1)
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    f1 = r.json()["task"]
    assert f1["relayed_from_task_id"] == source["task_id"]
    new_art = _upload_completed_artifact(client, f1["task_id"], b"f1-output")
    _complete_task(client, f1["task_id"], "helper")
    r = client.post(
        f"/tasks/{f1['task_id']}/relay",
        json={"agent_id": "worker-a"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    f2 = r.json()["task"]
    assert f2["relayed_from_task_id"] == f1["task_id"]
    assert [a["artifact_id"] for a in r.json()["artifacts"]] == [
        new_art["artifact_id"]
    ]
    assert orig_arts[0]["artifact_id"] not in [
        a["artifact_id"] for a in r.json()["artifacts"]
    ]


def test_relay_title_and_task_class_defaults(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    source = _create_task(
        client, agent_id="worker-a", title="Original", task_class="REQUIRED"
    )
    _complete_task(client, source["task_id"], "worker-a")
    r = client.post(
        f"/tasks/{source['task_id']}/relay",
        json={"agent_id": "helper"},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    follow_up = r.json()["task"]
    assert follow_up["title"] == "Relay of Original"
    assert follow_up["task_class"] == source["task_class"]


def test_single_and_batch_create_relayed_from_none(fresh_db):
    client = fresh_db
    _register_agent(client, "worker-a")
    _register_agent(client, "helper")
    single = _create_task(client, agent_id="worker-a", title="Single")
    assert single["relayed_from_task_id"] is None
    # Real batch shape (S1C10): {"tasks": [TaskIn, ...]} -> {"group_id", "tasks"}.
    r = client.post(
        "/tasks/batch",
        json={"tasks": [
            {"agent_id": "worker-a", "title": "Batch 1", "task_class": "REQUIRED"},
            {"agent_id": "helper", "title": "Batch 2", "task_class": "REQUIRED"},
        ]},
        headers=_tenant_headers(),
    )
    assert r.status_code == 200, r.text
    batch_tasks = r.json()["tasks"]
    assert len(batch_tasks) == 2
    assert all(t["relayed_from_task_id"] is None for t in batch_tasks)
