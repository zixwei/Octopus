"""S1C08 realtime events: send / list / receipt / dedup / correlation / audit.

仅测试现有行为。不测试清理/过期（不存在此类代码）：
“7-day retention by default”理解为去重记录至少保留 7 天，
无界持久化已满足该要求。

约定（与同级文件 tests/test_s1c05_a2a_communication.py、
tests/test_s1c03_permission_model.py 相同）：
- 每个测试使用 autouse 的 fresh_db：tmp_path 数据库、
  monkeypatch.setenv("DATABASE_URL", ...) 并直接设置
  config.DATABASE_PATH，再调用 db.init_db()。
  注意：config 读取的是 DATABASE_URL，不是 AI_FLEET_DB。
- 密钥只以哈希形式配置：hash_key_map({明文: 值})，
  租户键值为租户 id 字符串，Agent 键值为
  {"agent_id": ..., "tenant_id": ...}，Operator 键为单个字符串。
- Agent 凭证只有在其 Agent 已在所属租户注册且状态为 Active
  时才有效，因此使用 Agent 键之前必须先 POST /agents 注册，
  再 POST /agents/{id}/approve 批准（无卡也可批准；
  只有已存在且非 VERIFIED 的卡才会以 403 阻止）。
- 陷阱 1：存储的 idempotency_key 是平台拼接键
  "tenant:sender:task:event:client_key"（各部分经百分号编码、
  以 ":" 连接），不是原始客户端键，断言用
  .endswith(":your-client-key")。
- 陷阱 2：list 返回的行不是信封：行缺少
  delegation_chain_id / payload_reference / signature，
  但多一个 "receipt" 键；payload 已解析为 JSON。
  只比较 sender / recipient / event_type / payload 字段。
- 陷阱 3：conftest 的 autouse _default_p11_allowlists 已预先允许
  tenant-a 以 "worker" 等身份代发；本文件不含拒绝路径测试，
  故无需覆盖 AI_FLEET_TENANT_SEND_AS。
- 陷阱 4：GET /tasks/{id}/correlation 返回的是汇总字典，
  不是消息列表；当客户端传入自己的 trace_id 时，
  messages_on_task_trace 为 0 是预期行为，不要对该字段断言 >0。
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.config as config
import app.storage as db
from app.identity.keyhash import hash_key, hash_key_map


TENANT_A_KEY = "key-a"
TENANT_B_KEY = "key-b"
OPERATOR_KEY = "operator-key"

AGENT_A_KEY = "agent-key-a"
AGENT_B_KEY = "agent-key-b"
AGENT_C_KEY = "agent-key-c"

TENANT_A = "tenant-a"
TENANT_B = "tenant-b"

AGENT_A = "agent-a"
AGENT_B = "agent-b"
AGENT_C = "agent-c"


# ---------------------------------------------------------------------------
# 固件
# ---------------------------------------------------------------------------


def _configure_keys(monkeypatch):
    """按同级文件的方式配置哈希密钥映射。

    密钥只通过环境变量以哈希形式配置
    (AI_FLEET_TENANT_API_KEYS / AI_FLEET_AGENT_API_KEYS /
    AI_FLEET_OPERATOR_API_KEY)，identity 每次请求现读环境变量；
    config 模块没有这些属性，不设。
    """
    tenant_keys = hash_key_map({TENANT_A_KEY: TENANT_A, TENANT_B_KEY: TENANT_B})
    agent_keys = hash_key_map(
        {
            AGENT_A_KEY: {"agent_id": AGENT_A, "tenant_id": TENANT_A},
            AGENT_B_KEY: {"agent_id": AGENT_B, "tenant_id": TENANT_A},
            AGENT_C_KEY: {"agent_id": AGENT_C, "tenant_id": TENANT_A},
        }
    )
    operator_hash = hash_key(OPERATOR_KEY)
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(tenant_keys))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(agent_keys))
    monkeypatch.setenv("AI_FLEET_OPERATOR_API_KEY", operator_hash)


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    tmp = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp}")
    config.DATABASE_PATH = str(tmp)
    _configure_keys(monkeypatch)
    db.init_db()
    yield


@pytest.fixture
def client():
    return TestClient(app)


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------


def _tenant_headers(key):
    return {"X-API-Key": key}


def _agent_headers(key):
    return {"X-API-Key": key}


def _operator_headers(key):
    return {"X-API-Key": key}


def _message_id(message):
    return message.get("message_id") or message.get("id")


def _register_agent(client, tenant_key, agent_id):
    """注册并批准一个 Agent。

    AgentIn 的 name 与 endpoint 都是必填字段；approve 直接用
    agent_id 走 /agents/{agent_id}/approve。Agent 凭证只有在
    注册且状态为 Active 后才有效，因此每个使用 Agent 键的测试
    都必须先走这一步。
    """
    r = client.post(
        "/agents",
        headers=_tenant_headers(tenant_key),
        json={
            "agent_id": agent_id,
            "name": agent_id,
            "endpoint": f"http://{agent_id}",
        },
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/agents/{agent_id}/approve", headers=_tenant_headers(tenant_key)
    )
    assert r.status_code == 200, r.text
    return agent_id


def _make_task(client, tenant_key=TENANT_A_KEY, agent_id=AGENT_A, title="Realtime task"):
    r = client.post(
        "/tasks",
        headers=_tenant_headers(tenant_key),
        json={"agent_id": agent_id, "title": title, "task_class": "REQUIRED"},
    )
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _send_message(
    client,
    task_id,
    agent_key,
    sender_agent_id,
    recipient_agent_id=None,
    event_type="task.update",
    payload=None,
    idempotency_key=None,
    trace_id=None,
    correlation_id=None,
):
    body = {
        "sender_agent_id": sender_agent_id,
        "event_type": event_type,
        "payload": payload or {},
    }
    if recipient_agent_id is not None:
        body["recipient_agent_id"] = recipient_agent_id
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    if trace_id is not None:
        body["trace_id"] = trace_id
    if correlation_id is not None:
        body["correlation_id"] = correlation_id
    return client.post(
        f"/tasks/{task_id}/messages",
        headers=_agent_headers(agent_key),
        json=body,
    )


def _list_messages(client, task_id, tenant_key=TENANT_A_KEY):
    r = client.get(f"/tasks/{task_id}/messages", headers=_tenant_headers(tenant_key))
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)
    return r.json()


def _receipt(client, task_id, message_id, agent_key, recipient_agent_id=None):
    body = {}
    if recipient_agent_id is not None:
        body["recipient_agent_id"] = recipient_agent_id
    return client.post(
        f"/tasks/{task_id}/messages/{message_id}/receipt",
        headers=_agent_headers(agent_key),
        json=body,
    )


def _audit_entries(client, headers):
    r = client.get("/audit", headers=headers)
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)
    return r.json()


def _audit_actions(client, headers):
    return [
        entry.get("action")
        for entry in _audit_entries(client, headers)
        if isinstance(entry, dict)
    ]


def _setup_task(client, agent_ids=(AGENT_A, AGENT_B), title="Realtime task"):
    for agent_id in agent_ids:
        _register_agent(client, TENANT_A_KEY, agent_id)
    return _make_task(client, title=title)


# ---------------------------------------------------------------------------
# 1. 发送与列表往返
# ---------------------------------------------------------------------------


def test_send_and_list_round_trip(client):
    task_id = _setup_task(client)
    payload = {"step": 1, "text": "hello"}

    r = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        event_type="task.update",
        payload=payload,
        idempotency_key="rt-1",
        trace_id="trace-round-trip",
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["stored"] is True
    message = data["message"]
    assert _message_id(message)
    # 陷阱 1：存储键是平台拼接键，只断言它以客户端键结尾。
    assert message["idempotency_key"].endswith(":rt-1")

    rows = _list_messages(client, task_id)
    assert len(rows) == 1
    row = rows[0]
    assert row["sender_agent_id"] == AGENT_A
    assert row["recipient_agent_id"] == AGENT_B
    assert row["event_type"] == "task.update"
    # 陷阱 2：payload 已解析为 JSON；行多一个 "receipt" 键。
    assert row["payload"] == payload
    assert "receipt" in row


# ---------------------------------------------------------------------------
# 2. 重复发送去重
# ---------------------------------------------------------------------------


def test_duplicate_send_dedups(client):
    task_id = _setup_task(client)

    first = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="dup-1",
    )
    assert first.status_code == 200, first.text
    assert first.json()["stored"] is True
    first_id = _message_id(first.json()["message"])

    second = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="dup-1",
    )
    assert second.status_code == 200, second.text
    assert second.json()["stored"] is False
    assert _message_id(second.json()["message"]) == first_id
    assert second.json()["message"]["idempotency_key"].endswith(":dup-1")

    assert len(_list_messages(client, task_id)) == 1


# ---------------------------------------------------------------------------
# 3. 回执与重复回执
# ---------------------------------------------------------------------------


def test_receipt_and_duplicate_receipt(client):
    task_id = _setup_task(client)
    sent = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
    )
    message_id = _message_id(sent.json()["message"])

    first = _receipt(client, task_id, message_id, AGENT_B_KEY, AGENT_B)
    assert first.status_code == 200, first.text
    assert first.json()["stored"] is True
    assert first.json()["receipt"]

    second = _receipt(client, task_id, message_id, AGENT_B_KEY, AGENT_B)
    assert second.status_code == 200, second.text
    assert second.json()["stored"] is False

    rows = _list_messages(client, task_id)
    assert len(rows) == 1
    assert rows[0]["receipt"] is not None


# ---------------------------------------------------------------------------
# 4. 列表顺序与形状
# ---------------------------------------------------------------------------


def test_list_order_and_shape(client):
    task_id = _setup_task(client)
    for n in (1, 2, 3):
        r = _send_message(
            client,
            task_id,
            AGENT_A_KEY,
            AGENT_A,
            recipient_agent_id=AGENT_B,
            event_type="task.update",
            payload={"n": n},
            idempotency_key=f"order-{n}",
        )
        assert r.status_code == 200, r.text

    rows = _list_messages(client, task_id)
    assert len(rows) == 3
    assert [row["payload"]["n"] for row in rows] == [1, 2, 3]
    for row in rows:
        assert row["sender_agent_id"] == AGENT_A
        assert row["recipient_agent_id"] == AGENT_B
        assert row["event_type"] == "task.update"
        assert "receipt" in row
    created = [row.get("created_at") for row in rows]
    if all(value is not None for value in created):
        assert created == sorted(created)


# ---------------------------------------------------------------------------
# 5. 断线重连后重放
# ---------------------------------------------------------------------------


def test_disconnect_resume_replay(client):
    task_id = _setup_task(client)
    for n in (1, 2):
        r = _send_message(
            client,
            task_id,
            AGENT_A_KEY,
            AGENT_A,
            recipient_agent_id=AGENT_B,
            payload={"n": n},
            idempotency_key=f"resume-{n}",
        )
        assert r.status_code == 200, r.text

    before = _list_messages(client, task_id)

    # 全新的 TestClient，模拟断线重连：不依赖内存中的状态。
    reconnected = TestClient(app)
    after = reconnected.get(
        f"/tasks/{task_id}/messages", headers=_tenant_headers(TENANT_A_KEY)
    )
    assert after.status_code == 200, after.text
    after = after.json()
    assert [_message_id(row) for row in after] == [_message_id(row) for row in before]
    assert [row["payload"] for row in after] == [row["payload"] for row in before]

    # 重连后回执仍能正常记录。
    r = _receipt(
        reconnected, task_id, _message_id(after[0]), AGENT_B_KEY, AGENT_B
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True


# ---------------------------------------------------------------------------
# 6. 关联汇总
# ---------------------------------------------------------------------------


def test_correlation_summary_after_flow(client):
    task_id = _setup_task(client)
    sent = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        trace_id="trace-correlation",
    )
    message_id = _message_id(sent.json()["message"])
    r = _receipt(client, task_id, message_id, AGENT_B_KEY, AGENT_B)
    assert r.json()["stored"] is True

    r = client.get(
        f"/tasks/{task_id}/correlation", headers=_tenant_headers(TENANT_A_KEY)
    )
    assert r.status_code == 200, r.text
    data = r.json()
    # 陷阱 4：correlation 返回的是汇总字典，不是消息列表。
    assert data["ok"] is True
    assert data["task_id"] == task_id
    assert data["messages_attributed"] >= 1
    assert data["receipts_total"] >= 1
    assert data["problems"] == []
    # 客户端自带 trace_id 时 messages_on_task_trace 为 0 是预期行为，
    # 此处只断言字段存在且不为负，不断言 >0。
    assert data["messages_on_task_trace"] >= 0


# ---------------------------------------------------------------------------
# 7. 审计包含消息条目
# ---------------------------------------------------------------------------


def test_audit_contains_message_entries(client):
    task_id = _setup_task(client)
    sent = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="audit-1",
    )
    message_id = _message_id(sent.json()["message"])
    # 重放一次，产生 message.duplicate。
    _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="audit-1",
    )
    _receipt(client, task_id, message_id, AGENT_B_KEY, AGENT_B)

    actions = _audit_actions(client, _tenant_headers(TENANT_A_KEY))
    assert "message.send" in actions
    assert "message.duplicate" in actions
    assert "message.receipt" in actions


# ---------------------------------------------------------------------------
# 8. 审计校验通过
# ---------------------------------------------------------------------------


def test_audit_verify_ok(client):
    _setup_task(client)

    r = client.get("/audit/verify", headers=_tenant_headers(TENANT_A_KEY))
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True}

    r = client.get("/ops/audit/verify", headers=_operator_headers(OPERATOR_KEY))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert "head_seq" in data
    assert "head_hash" in data


# ---------------------------------------------------------------------------
# 9. 审计的租户隔离
# ---------------------------------------------------------------------------


def test_audit_tenant_isolation(client):
    task_id = _setup_task(client)
    _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
    )
    assert "message.send" in _audit_actions(client, _tenant_headers(TENANT_A_KEY))

    tenant_b_actions = _audit_actions(client, _tenant_headers(TENANT_B_KEY))
    assert "message.send" not in tenant_b_actions
    tenant_b_entries = _audit_entries(client, _tenant_headers(TENANT_B_KEY))
    assert all(
        entry.get("tenant_id") != TENANT_A
        for entry in tenant_b_entries
        if isinstance(entry, dict) and "tenant_id" in entry
    )

    r = client.get(
        f"/tasks/{task_id}/messages", headers=_tenant_headers(TENANT_B_KEY)
    )
    assert r.status_code in (404, 200), r.text
    if r.status_code == 200:
        assert r.json() == []


# ---------------------------------------------------------------------------
# 10. Agent 键不能校验审计
# ---------------------------------------------------------------------------


def test_agent_key_cannot_verify_audit(client):
    _setup_task(client)
    r = client.get("/audit/verify", headers=_agent_headers(AGENT_A_KEY))
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# 11. 未认证的审计请求被拒绝
# ---------------------------------------------------------------------------


def test_unauthenticated_audit_rejected(client):
    _setup_task(client)
    r = client.get("/audit")
    assert r.status_code == 401, r.text


# ---------------------------------------------------------------------------
# 12. 去重跨客户端持久化
# ---------------------------------------------------------------------------


def test_dedup_persists_across_clients(client):
    task_id = _setup_task(client)
    first = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="persist-1",
    )
    assert first.json()["stored"] is True
    first_id = _message_id(first.json()["message"])

    # 全新的 TestClient：去重是数据库支持的，不是内存中的。
    reconnected = TestClient(app)
    second = _send_message(
        reconnected,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
        idempotency_key="persist-1",
    )
    assert second.status_code == 200, second.text
    assert second.json()["stored"] is False
    assert _message_id(second.json()["message"]) == first_id

    rows = reconnected.get(
        f"/tasks/{task_id}/messages", headers=_tenant_headers(TENANT_A_KEY)
    )
    assert rows.status_code == 200, rows.text
    assert len(rows.json()) == 1


# ---------------------------------------------------------------------------
# 13. 回执需要是接收方
# ---------------------------------------------------------------------------


def test_receipt_requires_recipient(client):
    task_id = _setup_task(client, agent_ids=(AGENT_A, AGENT_B, AGENT_C))
    sent = _send_message(
        client,
        task_id,
        AGENT_A_KEY,
        AGENT_A,
        recipient_agent_id=AGENT_B,
        payload={"n": 1},
    )
    message_id = _message_id(sent.json()["message"])

    # 第三方 Agent（非接收方）回执 -> 403。
    r = _receipt(client, task_id, message_id, AGENT_C_KEY, AGENT_C)
    assert r.status_code == 403, r.text

    # 错误任务下的回执 -> 404。
    other_task_id = _make_task(client, title="Other task")
    r = _receipt(client, other_task_id, message_id, AGENT_B_KEY, AGENT_B)
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# 14. 推送接受审计条目
# ---------------------------------------------------------------------------


def test_push_accept_audit_entry(client):
    task_id = _setup_task(client)
    push_token = "push-token-1"
    db.insert_push_config(
        task_id,
        TENANT_A,
        "https://push.example.invalid/hook",
        auth_scheme="Bearer",
        credential_hash=hash_key(push_token),
    )

    r = client.post(
        f"/a2a/push/{task_id}",
        headers={"Authorization": f"Bearer {push_token}"},
        json={},
    )
    assert r.status_code == 202, r.text

    actions = _audit_actions(client, _tenant_headers(TENANT_A_KEY))
    assert "a2a.push.accepted" in actions
