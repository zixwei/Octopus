"""S1C09 task delegation and status callback: delegate -> execute -> report.

仅测试现有行为。状态变化是拉取可见 (GET /tasks/{id} + GET /audit),
不是推送通知——状态变化不触发 A2A 推送, 不测推送。

约定（与同级文件 tests/test_s1c08_realtime_events.py、
tests/test_s1c05_a2a_communication.py、tests/test_s1c03_permission_model.py 相同）：
- 每个测试使用 autouse 的 fresh_db：tmp_path 数据库、
  monkeypatch.setenv("DATABASE_URL", ...) 并直接设置
  config.DATABASE_PATH，再调用 db.init_db()。
  注意：config 读取的是 DATABASE_URL，不是 AI_FLEET_DB。
- 密钥只以哈希形式配置：hash_key_map({明文: 值})，
  租户键值为租户 id 字符串，Agent 键值为
  {"agent_id": ..., "tenant_id": ...}，Operator 键为单个字符串。
  identity 每次请求现读环境变量。
- Agent 凭证只有在其 Agent 已在所属租户注册且状态为 Active
  时才有效，因此使用 Agent 键之前必须先 POST /agents 注册，
  再 POST /agents/{id}/approve 批准（无卡也可批准；
  只有已存在且非 VERIFIED 的卡才会以 403 阻止）。
- AgentIn 的 name 与 endpoint 都是必填字段。
- POST /tasks 与 POST /tasks/{id}/status 返回任务字典，HTTP 200。
- 陷阱：委派白名单检查在受派存在性检查之前——Agent 创建者
  委派给白名单外的对象先得 403，哪怕对象根本不存在；只有
  过了白名单（或租户/operator 不受白名单限）才会走到
  “受派不存在/非 Active → 400”。
- conftest 的 autouse _default_p11_allowlists 已预先设置
  AI_FLEET_TASK_DELEGATION = {"tenant-a": {"orch": ["worker-a"]}}；
  拒绝路径测试须先用 monkeypatch 覆盖该环境变量。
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
                }
            )
        ),
    )
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", hash_key("operator-key"))
    config.DATABASE_PATH = str(tmp)
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _register_and_approve(client, agent_id):
    response = client.post(
        "/agents",
        headers=_tenant_headers(),
        json={
            "agent_id": agent_id,
            "name": f"{agent_id} agent",
            "endpoint": f"https://example.invalid/agents/{agent_id}",
        },
    )
    assert response.status_code == 200, response.text
    admit_agent(client, "key-a", agent_id, account_ref=f"test-subscription-{agent_id}")


def _create_task(client, headers, agent_id, title):
    response = client.post(
        "/tasks",
        headers=headers,
        json={"agent_id": agent_id, "title": title, "task_class": "REQUIRED"},
    )
    assert response.status_code == 200, response.text
    return response.json()["task_id"]


def _set_status(client, task_id, headers, status):
    return client.post(
        f"/tasks/{task_id}/status", headers=headers, json={"status": status}
    )


def _get_task(client, task_id, headers=None):
    response = client.get(
        f"/tasks/{task_id}", headers=headers or _tenant_headers()
    )
    assert response.status_code == 200, response.text
    return response.json()


def _task_status_audit(client, headers=None):
    response = client.get("/audit", headers=headers or _tenant_headers())
    assert response.status_code == 200, response.text
    return [
        entry
        for entry in response.json()
        if entry.get("action") == "task.status"
    ]


def _setup_agents(client):
    _register_and_approve(client, "orch")
    _register_and_approve(client, "worker-a")
    _register_and_approve(client, "helper")


def test_full_flow_delegate_execute_complete(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "complete the work"
    )

    response = _set_status(client, task_id, _agent_headers("worker-a"), "working")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "working"

    response = _set_status(client, task_id, _agent_headers("worker-a"), "completed")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"

    assert _get_task(client, task_id)["status"] == "completed"

    entries = _task_status_audit(client)
    pairs = [(entry["detail"]["from"], entry["detail"]["to"]) for entry in entries]
    assert ("submitted", "working") in pairs
    assert ("working", "completed") in pairs
    assert all(entry["detail"]["task_id"] == task_id for entry in entries)


def test_full_flow_failed_path(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "work that fails"
    )

    response = _set_status(client, task_id, _agent_headers("worker-a"), "working")
    assert response.status_code == 200, response.text
    response = _set_status(client, task_id, _agent_headers("worker-a"), "failed")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "failed"

    assert _get_task(client, task_id)["status"] == "failed"


def test_creator_may_cancel_but_not_progress(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "task to cancel"
    )

    # Cancel is CONFIRM tier for agent credentials: grant, then retry.
    response = _set_status(client, task_id, _agent_headers("orch"), "cancelled")
    assert response.status_code == 403, response.text
    approval_id = response.json()["detail"]["approval_id"]
    r = client.post(f"/approvals/{approval_id}/approve",
                    headers=_tenant_headers(), json={})
    assert r.status_code == 200, r.text
    response = client.post(
        f"/tasks/{task_id}/status", headers=_agent_headers("orch"),
        json={"status": "cancelled", "approval_id": approval_id})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"

    fresh_task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "task to progress"
    )
    response = _set_status(
        client, fresh_task_id, _agent_headers("orch"), "working"
    )
    assert response.status_code == 403, response.text


def test_unrelated_agent_refused(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "not helper's task"
    )

    response = _set_status(client, task_id, _agent_headers("helper"), "working")
    assert response.status_code == 403, response.text


def test_illegal_transition_is_400(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "skip a state"
    )

    response = _set_status(client, task_id, _agent_headers("worker-a"), "completed")
    assert response.status_code == 400, response.text

    response = _set_status(client, task_id, _agent_headers("worker-a"), "working")
    assert response.status_code == 200, response.text
    response = _set_status(client, task_id, _agent_headers("worker-a"), "completed")
    assert response.status_code == 200, response.text

    response = _set_status(client, task_id, _agent_headers("worker-a"), "working")
    assert response.status_code == 400, response.text


def test_unknown_status_is_400(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "unknown status"
    )

    response = _set_status(client, task_id, _agent_headers("worker-a"), "done")
    assert response.status_code == 400, response.text


def test_cancelled_is_terminal(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "task to cancel"
    )

    response = _set_status(client, task_id, _tenant_headers(), "cancelled")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"

    response = _set_status(client, task_id, _tenant_headers(), "working")
    assert response.status_code == 400, response.text


def test_delegation_whitelist_deny(client, monkeypatch):
    # #qsbm6z: same-tenant dispatch is open by default; the whitelist
    # no longer denies, the owner's can_dispatch switch does.
    _setup_agents(client)
    monkeypatch.setenv(
        "AI_FLEET_TASK_DELEGATION",
        json.dumps({"tenant-a": {"orch": ["helper"]}}),
    )
    response = client.post(
        "/tasks",
        headers=_agent_headers("orch"),
        json={"agent_id": "worker-a", "title": "open", "task_class": "REQUIRED"},
    )
    assert response.status_code == 200, response.text

    r = client.patch("/agents/orch", headers=_tenant_headers(),
                     json={"can_dispatch": False})
    assert r.status_code == 200, r.text
    response = client.post(
        "/tasks",
        headers=_agent_headers("orch"),
        json={"agent_id": "worker-a", "title": "denied", "task_class": "REQUIRED"},
    )
    assert response.status_code == 403, response.text
    assert "can_dispatch" in response.json()["detail"]

    r = client.patch("/agents/orch", headers=_tenant_headers(),
                     json={"can_dispatch": True})
    assert r.status_code == 200, r.text
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "allowed again"
    )
    assert _get_task(client, task_id)["status"] == "submitted"


def test_delegation_tenant_key_exempt(client, monkeypatch):
    _register_and_approve(client, "worker-a")
    monkeypatch.delenv("AI_FLEET_TASK_DELEGATION", raising=False)

    task_id = _create_task(
        client, _tenant_headers(), "worker-a", "tenant-created task"
    )
    assert _get_task(client, task_id)["status"] == "submitted"


def test_delegate_to_unknown_or_suspended_agent_is_400(client):
    _register_and_approve(client, "orch")

    # 租户键不受委派白名单限：直接走到受派存在性检查，不存在的 ghost → 400。
    # （Agent 创建者委派给白名单外的 ghost 会先得 403，不是 400。）
    response = client.post(
        "/tasks",
        headers=_tenant_headers(),
        json={"agent_id": "ghost", "title": "ghost task", "task_class": "REQUIRED"},
    )
    assert response.status_code == 400, response.text

    _register_and_approve(client, "worker-a")
    response = client.post("/agents/worker-a/suspend", headers=_tenant_headers())
    assert response.status_code == 200, response.text

    # orch→worker 在白名单内，走到受派状态检查：已暂停 → 400。
    response = client.post(
        "/tasks",
        headers=_agent_headers("orch"),
        json={
            "agent_id": "worker-a",
            "title": "suspended task",
            "task_class": "REQUIRED",
        },
    )
    assert response.status_code == 400, response.text


def test_status_audit_chain(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "audited task"
    )
    assert _set_status(client, task_id, _agent_headers("worker-a"), "working").status_code == 200
    assert _set_status(client, task_id, _agent_headers("worker-a"), "completed").status_code == 200

    entries = _task_status_audit(client)
    assert len(entries) == 2
    # GET /audit is newest first.
    # #y8q360 (§7.3 lifecycle auto-start): manual overrides audit with
    # source "manual", distinguishing them from session-derived moves.
    assert entries[0]["detail"] == {
        "task_id": task_id,
        "from": "working",
        "to": "completed",
        "source": "manual",
        "trace_id": entries[0]["detail"]["trace_id"],
        "principal": entries[0]["detail"]["principal"],
    }
    assert entries[1]["detail"]["from"] == "submitted"
    assert entries[1]["detail"]["to"] == "working"
    assert all(entry["action"] == "task.status" for entry in entries)

    other_tenant_entries = _task_status_audit(client, _tenant_b_headers())
    assert all(
        entry["detail"]["task_id"] != task_id for entry in other_tenant_entries
    )


def test_cross_tenant_task_hidden(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "tenant-a task"
    )

    response = client.get(f"/tasks/{task_id}", headers=_tenant_b_headers())
    assert response.status_code == 404, response.text

    response = _set_status(client, task_id, _tenant_b_headers(), "working")
    assert response.status_code == 404, response.text


def test_tenant_admin_override(client):
    _setup_agents(client)
    task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "admin-driven task"
    )

    response = _set_status(client, task_id, _tenant_headers(), "working")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "working"

    response = _set_status(client, task_id, _tenant_headers(), "completed")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"

    working_task_id = _create_task(
        client, _agent_headers("orch"), "worker-a", "admin-cancelled task"
    )
    assert _set_status(
        client, working_task_id, _tenant_headers(), "working"
    ).status_code == 200
    response = _set_status(
        client, working_task_id, _tenant_headers(), "cancelled"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
