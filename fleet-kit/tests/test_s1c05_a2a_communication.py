# S1C05 A2A communication capability acceptance tests, Stage 1 item 5.
import base64
import json

import pytest
from conftest import admit_agent
from fastapi.testclient import TestClient

from app.identity.keyhash import hash_key, hash_key_map
from app.main import app
from app import storage as db


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "s1c05.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map({"tenant-key-a": "tenant-a", "tenant-key-b": "tenant-b"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({"key-worker": {"agent_id": "worker-a", "tenant_id": "tenant-a"}, "key-helper": {"agent_id": "helper", "tenant_id": "tenant-a"}})))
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
WORKER_HEADERS = {"X-API-Key": "key-worker"}
HELPER_HEADERS = {"X-API-Key": "key-helper"}


def _register_and_approve(client, agent_id, name):
    r = client.post(
        "/agents",
        json={"agent_id": agent_id, "name": name, "endpoint": f"http://{agent_id}"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 200, r.text
    admit_agent(client, "tenant-key-a", agent_id, account_ref=f"test-subscription-{agent_id}")


def _create_task(client, agent_id="worker-a"):
    r = client.post(
        "/tasks",
        json={"agent_id": agent_id, "title": "t"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _setup_two_agents_and_task(client):
    _register_and_approve(client, "worker-a", "w")
    _register_and_approve(client, "helper", "h")
    return _create_task(client, "worker-a")


def _send_message(
    client,
    headers,
    task_id,
    sender_agent_id,
    recipient_agent_id=None,
    event_type="note",
    payload=None,
    idempotency_key=None,
    trace_id=None,
    correlation_id=None,
):
    body = {
        "sender_agent_id": sender_agent_id,
        "event_type": event_type,
        "payload": payload if payload is not None else {},
    }
    if recipient_agent_id is not None:
        body["recipient_agent_id"] = recipient_agent_id
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    if trace_id is not None:
        body["trace_id"] = trace_id
    if correlation_id is not None:
        body["correlation_id"] = correlation_id
    return client.post(f"/tasks/{task_id}/messages", json=body, headers=headers)


def _register_push_config(task_id, scheme="Bearer", plain_credential="push-secret-token"):
    db.insert_push_config(
        task_id,
        "tenant-a",
        "https://push.example.test/a2a/1",
        scheme,
        hash_key(plain_credential),
    )


def _basic_auth_header(plain_credential="user:password"):
    encoded = base64.b64encode(plain_credential.encode("utf-8")).decode("utf-8")
    return {"Authorization": f"Basic {encoded}"}


# A. Push 接受


def test_push_bearer_valid_accepted_202(client):
    _register_and_approve(client, "worker-a", "w")
    task_id = _create_task(client, "worker-a")
    _register_push_config(task_id, scheme="Bearer", plain_credential="push-secret-token")

    r = client.post(
        f"/a2a/push/{task_id}",
        json={},
        headers={"Authorization": "Bearer push-secret-token"},
    )
    assert r.status_code == 202, r.text
    assert r.json()["accepted"] is True


def test_push_basic_valid_accepted_202(client):
    _register_and_approve(client, "worker-a", "w")
    task_id = _create_task(client, "worker-a")
    _register_push_config(task_id, scheme="Basic", plain_credential="user:password")

    r = client.post(
        f"/a2a/push/{task_id}",
        json={},
        headers=_basic_auth_header("user:password"),
    )
    assert r.status_code == 202, r.text
    assert r.json()["accepted"] is True


def test_push_no_authorization_header_returns_401(client):
    _register_and_approve(client, "worker-a", "w")
    task_id = _create_task(client, "worker-a")
    _register_push_config(task_id, scheme="Bearer", plain_credential="push-secret-token")

    r = client.post(f"/a2a/push/{task_id}", json={})
    assert r.status_code == 401, r.text


def test_push_wrong_token_returns_401(client):
    _register_and_approve(client, "worker-a", "w")
    task_id = _create_task(client, "worker-a")
    _register_push_config(task_id, scheme="Bearer", plain_credential="push-secret-token")

    r = client.post(
        f"/a2a/push/{task_id}",
        json={},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r.status_code == 401, r.text


# B. 双向消息


def test_bidirectional_messages_with_explicit_recipients(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "hello helper"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    first = r.json()["message"]
    assert first["sender_agent_id"] == "worker-a"
    assert first["recipient_agent_id"] == "helper"
    assert first["payload"] == {"text": "hello helper"}
    assert first["message_id"]

    r = _send_message(
        client,
        HELPER_HEADERS,
        task_id,
        sender_agent_id="helper",
        recipient_agent_id="worker-a",
        payload={"text": "hello worker"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    second = r.json()["message"]
    assert second["sender_agent_id"] == "helper"
    assert second["recipient_agent_id"] == "worker-a"
    assert second["payload"] == {"text": "hello worker"}
    assert second["message_id"]
    assert second["message_id"] != first["message_id"]


def test_task_agent_reply_defaults_to_latest_other_sender_when_recipient_omitted(client):
    task_id = _setup_two_agents_and_task(client)

    # #axb1ea: helper must be a participant before posting; worker
    # (assignee) loops helper in first.
    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "looping you in"},
    )
    assert r.status_code == 200, r.text

    r = _send_message(
        client,
        HELPER_HEADERS,
        task_id,
        sender_agent_id="helper",
        recipient_agent_id="worker-a",
        payload={"text": "question for worker"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True

    # worker 是任务的 agent，省略 recipient 时，回复应发给最近的另一方 helper。
    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        payload={"text": "reply to helper"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    assert r.json()["message"]["sender_agent_id"] == "worker-a"
    assert r.json()["message"]["recipient_agent_id"] == "helper"
    assert r.json()["message"]["payload"] == {"text": "reply to helper"}


def test_tenant_key_cannot_send_as_agent_returns_403(client, monkeypatch):
    # conftest 预置了 permissive 的 AI_FLEET_TENANT_SEND_AS (worker 在列);
    # 删掉该变量, 走 fail-closed 默认, 租户密钥不能冒充任何 agent。
    monkeypatch.delenv("AI_FLEET_TENANT_SEND_AS", raising=False)
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        TENANT_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "tenant pretending to be worker"},
    )
    assert r.status_code == 403, r.text


def test_agent_cannot_send_as_another_agent_returns_403(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="helper",
        recipient_agent_id="worker-a",
        payload={"text": "worker pretending to be helper"},
    )
    assert r.status_code == 403, r.text


def test_message_appears_in_get_list_with_correct_fields(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "listed message"},
        idempotency_key="list-1",
        trace_id="trace-1",
        correlation_id="corr-1",
    )
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    r = client.get(f"/tasks/{task_id}/messages", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    messages = r.json()
    assert len(messages) == 1
    message = messages[0]
    assert message["message_id"] == message_id
    assert message["sender_agent_id"] == "worker-a"
    assert message["recipient_agent_id"] == "helper"
    assert message["event_type"] == "note"
    assert message["payload"] == {"text": "listed message"}
    # 存储的幂等键是平台拼接键 (租户:发送方:任务:事件:客户端键), 客户端键是其末段。
    assert message["idempotency_key"].endswith(":list-1")
    assert message["trace_id"] == "trace-1"
    assert message["correlation_id"] == "corr-1"
    assert message["created_at"]


# C. 回执与幂等


def test_receipt_and_duplicate_receipt_are_idempotent(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "please receipt this"},
    )
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "helper"},
        headers=HELPER_HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    assert r.json()["receipt"]

    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "helper"},
        headers=HELPER_HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False


def test_duplicate_send_with_same_idempotency_key_returns_same_message(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "only once"},
        idempotency_key="idem-1",
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True
    first = r.json()["message"]

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "only once"},
        idempotency_key="idem-1",
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False
    # 重发返回库里原行 (与首次信封字典键集不同: 无 delegation_chain_id/payload_reference/signature, 有 receipt), 只比 message_id。
    assert r.json()["message"]["message_id"] == first["message_id"]


def test_receipt_by_non_recipient_agent_returns_403(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "for helper only"},
    )
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "worker-a"},
        headers=WORKER_HEADERS,
    )
    assert r.status_code == 403, r.text


def test_receipt_by_tenant_key_returns_401(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "for helper only"},
    )
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "helper"},
        headers=TENANT_HEADERS,
    )
    assert r.status_code == 401, r.text


# D. 断开-恢复端到端


def test_disconnect_resume_end_to_end(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "first, before disconnect"},
        idempotency_key="resume-1",
    )
    assert r.status_code == 200, r.text
    first = r.json()["message"]

    r = _send_message(
        client,
        HELPER_HEADERS,
        task_id,
        sender_agent_id="helper",
        recipient_agent_id="worker-a",
        payload={"text": "second, before disconnect"},
        idempotency_key="resume-2",
    )
    assert r.status_code == 200, r.text
    second = r.json()["message"]

    # 模拟断开：此处不发任何请求。

    # 重新连接：GET 列表应按顺序返回两条消息，且内容完整。
    r = client.get(f"/tasks/{task_id}/messages", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    messages = r.json()
    assert len(messages) == 2
    assert messages[0]["message_id"] == first["message_id"]
    assert messages[0]["payload"] == {"text": "first, before disconnect"}
    assert messages[1]["message_id"] == second["message_id"]
    assert messages[1]["payload"] == {"text": "second, before disconnect"}

    # 两条消息的回执都应被记录。
    r = client.post(
        f"/tasks/{task_id}/messages/{first['message_id']}/receipt",
        json={"recipient_agent_id": "helper"},
        headers=HELPER_HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True

    r = client.post(
        f"/tasks/{task_id}/messages/{second['message_id']}/receipt",
        json={"recipient_agent_id": "worker-a"},
        headers=WORKER_HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True

    # 用相同幂等键重发第一条消息应为无操作，且不产生重复消息。
    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "first, before disconnect"},
        idempotency_key="resume-1",
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False
    assert r.json()["message"]["message_id"] == first["message_id"]

    r = client.get(f"/tasks/{task_id}/messages", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    assert len(r.json()) == 2


def test_correlation_endpoint_returns_messages_and_receipts_for_task(client):
    task_id = _setup_two_agents_and_task(client)

    r = _send_message(
        client,
        WORKER_HEADERS,
        task_id,
        sender_agent_id="worker-a",
        recipient_agent_id="helper",
        payload={"text": "traceable message"},
        idempotency_key="corr-msg-1",
        trace_id="trace-1",
        correlation_id="corr-1",
    )
    assert r.status_code == 200, r.text
    message_id = r.json()["message"]["message_id"]

    r = client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        json={"recipient_agent_id": "helper"},
        headers=HELPER_HEADERS,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True

    r = client.get(f"/tasks/{task_id}/correlation", headers=TENANT_HEADERS)
    assert r.status_code == 200, r.text
    # 对账端点返回汇总 (非消息列表): ok + 归属计数 + 问题列表。
    data = r.json()
    assert data["ok"] is True
    assert data["task_id"] == task_id
    assert data["messages_attributed"] == 1
    assert data["receipts_total"] == 1
    assert data["receipts_audited"] == 1
    assert data["problems"] == []
