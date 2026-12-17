"""hark 本体口径的远程 MCP 测试 (#nfqe0z)。

hark 走远程 Streamable HTTP MCP 自定义连接器 + Agent Key, 不走本地
stdio mcp_server.py。本文件只验 hark 身份这一条路径:
- Bearer 与 X-API-Key 两种 Agent Key 鉴权, 无/错钥匙 401;
- initialize / tools/list 暴露核心 7 工具;
- scoped: hark 只读得到自己参与的任务, 旁观任务读不到;
- 日常闭环: heartbeat -> list_deliveries -> get_task -> reply ->
  update_task_status(completed), 黑板读写。
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import config, storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"tkey-a": "tenant-a", "tkey-b": "tenant-b"}
AGENT_KEYS = {
    "hark-key": {"agent_id": "hark", "tenant_id": "tenant-a"},
    "muse-key": {"agent_id": "muse", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "tkey-a"}
ADMIN_B = {"X-API-Key": "tkey-b"}
HARK_BEARER = {"Authorization": "Bearer hark-key"}
HARK_XKEY = {"X-API-Key": "hark-key"}

CORE_SEVEN = (
    "heartbeat",
    "list_deliveries",
    "get_task",
    "reply",
    "update_task_status",
    "read_blackboard",
    "post_blackboard",
)


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    db_path = tmp_path / "hark_remote_mcp.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map(TENANT_KEYS)),
    )
    monkeypatch.setenv(
        "AI_FLEET_AGENT_API_KEYS",
        json.dumps(hash_key_map(AGENT_KEYS)),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("AI_FLEET_ADAPTER_AUTO_WAKE", raising=False)
    storage.init_db()

    from app.main import app

    with TestClient(app) as client:
        for aid, name in (("hark", "hark"), ("muse", "Muse")):
            r = client.post(
                "/agents",
                headers=ADMIN,
                json={"agent_id": aid, "name": name, "endpoint": f"http://{aid}"},
            )
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid, account_ref=f"hark-rmcp-{aid}")
        yield client


def _mcp(client, method, params=None, headers=None, req_id=1):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", headers=headers or HARK_BEARER, json=body)


def _call_raw(client, name, arguments=None, headers=None, req_id=10):
    r = _mcp(
        client,
        "tools/call",
        {"name": name, "arguments": arguments or {}},
        headers=headers,
        req_id=req_id,
    )
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    return res["isError"], json.loads(res["content"][0]["text"])


def _call(client, name, arguments=None, headers=None, req_id=10):
    is_err, payload = _call_raw(client, name, arguments, headers, req_id)
    assert is_err is False, payload
    assert payload["ok"] is True, payload
    return payload["data"]


def test_hark_agent_key_auth_both_headers_and_401(hub):
    # 无钥匙 / 错钥匙一律 401, GET 与 POST 都一样。
    assert hub.get("/mcp").status_code == 401
    assert hub.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
    ).status_code == 401
    assert hub.get(
        "/mcp", headers={"Authorization": "Bearer wrong-key"}
    ).status_code == 401
    assert hub.get("/mcp", headers={"X-API-Key": "wrong-key"}).status_code == 401

    # Bearer 与 X-API-Key 都认, 身份都落到 hark 本人。
    for headers in (HARK_BEARER, HARK_XKEY):
        info = hub.get("/mcp", headers=headers)
        assert info.status_code == 200, info.text
        body = info.json()
        assert body["agent_id"] == "hark"
        assert body["transport"] == "streamable-http"
        assert body["tool_count"] >= len(CORE_SEVEN)


def test_hark_initialize_and_core_seven_tools(hub):
    init_r = _mcp(hub, "initialize", {"protocolVersion": "2025-03-26"})
    assert init_r.status_code == 200, init_r.text
    result = init_r.json()["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"]["name"] == "octopus-remote-mcp"

    assert _mcp(hub, "notifications/initialized", req_id=None).status_code == 202
    assert _mcp(hub, "ping").json()["result"] == {}

    tools_r = _mcp(hub, "tools/list")
    assert tools_r.status_code == 200, tools_r.text
    tool_names = {t["name"] for t in tools_r.json()["result"]["tools"]}
    for expected in CORE_SEVEN:
        assert expected in tool_names, expected


def test_hark_scoped_task_reads_and_daily_loop(hub):
    # 派给 muse 的任务: hark 是旁观者, scoped 读不到。
    other = hub.post(
        "/tasks", headers=ADMIN,
        json={"agent_id": "muse", "title": "不是 hark 的活"},
    ).json()
    is_err, payload = _call_raw(hub, "get_task", {"task_id": other["task_id"]})
    assert is_err is True
    assert payload["ok"] is False

    # 派给 hark 的任务: 完整日常闭环。
    mine = hub.post(
        "/tasks", headers=ADMIN,
        json={"agent_id": "hark", "title": "hark 远程 MCP 闭环"},
    ).json()
    task_id = mine["task_id"]

    beat = _call(hub, "heartbeat")
    assert "pending_count" in beat

    deliveries = _call(hub, "list_deliveries")
    assert deliveries["count"] == len(deliveries["deliveries"])

    got = _call(hub, "get_task", {"task_id": task_id})
    assert got["task"]["agent_id"] == "hark"
    assert got["task"]["title"] == "hark 远程 MCP 闭环"

    moved = _call(
        hub, "update_task_status",
        {"task_id": task_id, "status": "working"},
    )
    assert moved["changed"] is True
    assert moved["task"]["status"] == "working"

    replied = _call(
        hub, "reply",
        {"task_id": task_id, "text": "hark 已收到, 正在处理"},
    )
    assert replied["stored"] is True

    done = _call(
        hub, "update_task_status",
        {"task_id": task_id, "status": "completed"},
    )
    assert done["task"]["status"] == "completed"

    # 黑板: hark 写, hark 读回。
    _call(
        hub, "post_blackboard",
        {"content": "hark 已通过远程 MCP 接入", "kind": "fact"},
    )
    board = _call(hub, "read_blackboard", {"limit": 20})
    contents = [p.get("content", "") for p in board["posts"]]
    assert any("hark 已通过远程 MCP 接入" in c for c in contents)


@pytest.mark.parametrize("bad_params", ["x", ["x"], 1, True])
@pytest.mark.parametrize("method", ["initialize", "tools/call"])
def test_hark_non_object_params_rejected_cleanly(hub, method, bad_params):
    # params 非对象 (str/list/int/bool) 必须干净 -32602, 不得 500。
    r = _mcp(hub, method, bad_params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "result" not in body
    assert body["error"]["code"] == -32602


@pytest.mark.parametrize(
    "bad_version", [{"v": 1}, ["2025-03-26"], 1, True, None]
)
def test_hark_non_string_protocol_version_negotiates_cleanly(hub, bad_version):
    # protocolVersion 非字符串 (dict/list 不可哈希) 必须协商回落默认版,
    # 不得在集合成员判断抛 TypeError 变 500 (#306 B2-R)。
    r = _mcp(hub, "initialize", {"protocolVersion": bad_version})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["protocolVersion"] == "2025-03-26"


@pytest.mark.parametrize(
    "huge_seq,expected_latest",
    [
        (2**63, 9223372036854775807),
        (10**30, 9223372036854775807),
        (-(10**30), None),
    ],
)
def test_hark_get_events_huge_after_seq_not_500(hub, huge_seq, expected_latest):
    # after_seq 超 SQLite int64 上限必须钳制后干净返回空页, 不得
    # OverflowError 变 500 (#306 B2-R2)。租户钥匙走全租户绑定查询,
    # hark 钥匙走 scoped 路径, 两条都验。
    for headers in (ADMIN, HARK_BEARER):
        data = _call(
            hub, "get_events", {"after_seq": huge_seq}, headers=headers
        )
        if expected_latest is None:
            # 负数钳到 0: 从头读, 已有事件正常返回, 不得 500。
            assert data["latest_seq"] >= 0
        else:
            assert data["events"] == []
            assert data["latest_seq"] == expected_latest


def _create_chat(hub, members, key):
    r = hub.post(
        "/group-chats", headers=ADMIN,
        json={
            "name": "hark 群工具测试",
            "agent_ids": members,
            "client_idempotency_key": key,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["chat_id"]


def test_hark_group_tools_unknown_and_non_member_chat_not_500(hub):
    # 未知 chat_id 与 hark 非成员的真实群: group_read/group_send 都必须
    # 干净 isError (HTTP 200), 不得 GroupChatNotFound 未捕获变 500;
    # 两者同文案, 不泄露群是否存在 (#306 B2-R3)。租户钥匙同样验未知群。
    muse_only = _create_chat(hub, ["muse"], "hark-gc-muse-only")
    for tool, args in (
        ("group_read", {"chat_id": "gc-nope"}),
        ("group_send", {"chat_id": "gc-nope", "text": "有人吗"}),
    ):
        for headers in (ADMIN, HARK_BEARER):
            is_err, payload = _call_raw(hub, tool, args, headers=headers)
            assert is_err is True, payload
            assert payload == {"ok": False, "error": "group chat not found"}
    for tool, args in (
        ("group_read", {"chat_id": muse_only}),
        ("group_send", {"chat_id": muse_only, "text": "有人吗"}),
    ):
        is_err, payload = _call_raw(hub, tool, args)
        assert is_err is True, payload
        assert payload == {"ok": False, "error": "group chat not found"}


def test_hark_group_send_single_member_conflict_not_500(hub):
    # 单成员群 (只有 hark 本人) 无可投递成员: GroupChatConflict 必须
    # 映射 isError, 不得 500 (#306 B2-R3)。只 @ 自己同理。
    hark_only = _create_chat(hub, ["hark"], "hark-gc-hark-only")
    is_err, payload = _call_raw(
        hub, "group_send", {"chat_id": hark_only, "text": "自言自语"}
    )
    assert is_err is True, payload
    assert payload["ok"] is False
    assert "no deliverable member" in payload["error"]

    both = _create_chat(hub, ["hark", "muse"], "hark-gc-both")
    is_err, payload = _call_raw(
        hub, "group_send",
        {"chat_id": both, "text": "只喊自己", "mentions": ["hark"]},
    )
    assert is_err is True, payload
    assert payload["ok"] is False

    # 正对照: 真实成员群读写正常, 不被新捕获误拦。
    sent = _call(
        hub, "group_send", {"chat_id": both, "text": "hark 群消息"}
    )
    assert sent["stored"] is True
    timeline = _call(hub, "group_read", {"chat_id": both, "limit": 10})
    assert timeline["chat_id"] == both


@pytest.mark.parametrize("bad_args", [[], "", 0, False])
def test_hark_falsy_non_object_arguments_rejected_cleanly(hub, bad_args):
    # arguments 为 falsy 非对象不得被 or {} 归一后继续执行 (#306 非阻断观察)。
    r = _mcp(hub, "tools/call", {"name": "heartbeat", "arguments": bad_args})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "result" not in body
    assert body["error"]["code"] == -32602


def test_hark_register_runner_takeover_must_be_bool(hub):
    # takeover 传字符串不得被 bool() 归一接受 (#306 非阻断观察)。
    is_err, payload = _call_raw(
        hub, "register_runner", {"takeover": "yes"}
    )
    assert is_err is True, payload
    assert payload["ok"] is False
    assert "takeover must be a boolean" in payload["error"]


def test_hark_list_group_chats_scoped_chat_view(hub):
    # list_group_chats 必须按当前成员过滤并返回 chat_view 形状, 不得拿
    # 原始行按不存在的 agent_ids 键过滤导致 agent 钥匙恒空 (#306 B2-R4)。
    both = _create_chat(hub, ["hark", "muse"], "hark-gc-list-both")
    muse_only = _create_chat(hub, ["muse"], "hark-gc-list-muse-only")

    # hark 成员群可见 (含 members 形状), 非成员群不可见。
    data = _call(hub, "list_group_chats")
    chats = {c["chat_id"]: c for c in data["group_chats"]}
    assert both in chats, data
    assert muse_only not in chats, data
    member_ids = {m["agent_id"] for m in chats[both]["members"]}
    assert member_ids == {"hark", "muse"}
    assert "client_idempotency_key" not in chats[both]

    # 跨租户: tenant-b 钥匙看不到 tenant-a 的群。
    data_b = _call(hub, "list_group_chats", headers=ADMIN_B)
    assert data_b["group_chats"] == []

    # 租户钥匙见本租户全量, 同样是 chat_view 形状 (含 members, 无内部字段)。
    data_admin = _call(hub, "list_group_chats", headers=ADMIN)
    admin_chats = {c["chat_id"]: c for c in data_admin["group_chats"]}
    assert both in admin_chats and muse_only in admin_chats, data_admin
    for chat in admin_chats.values():
        assert "members" in chat
        assert "client_idempotency_key" not in chat
