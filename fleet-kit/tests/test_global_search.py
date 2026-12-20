"""Global search (GET /search) acceptance.

- tasks match on title and on task.body text (Chinese substring LIKE),
  with matched_in + a snippet around the hit; the body never reappears
  as a task_message;
- task messages and group-chat messages match on their text, carrying
  the ids the client opens (task_id / chat_id) and the parent title;
- a group message's per-member dispatch tasks do not duplicate it in
  the task group, but a member reply on one still surfaces;
- isolation: another tenant sees nothing; an agent key only sees tasks
  it participates in and group chats it is a current member of (a
  removed member loses the chat, a non-participant loses the task);
- deleted group chats never surface;
- %, _ and \\ in the query match literally, JSON payload keys/ids do
  not match, blank q is empty, unknown types are 400, types/limit
  (per type, with exact has_more) work; type=file matches shared-
  library file names (tenant-scoped for tenant and agent keys);
- no key is 401.

Run: python -m pytest tests/test_global_search.py -q
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
    "key-gx": {"agent_id": "gx", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "gx")}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "global_search.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS",
                       json.dumps(hash_key_map(AGENT_KEYS)))
    import app.config as config

    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    yield db_path


def _register(c, agent_id, headers=ADMIN):
    if agent_id == "console":
        # Reserved system sender: seeded directly (F1r).
        from app.messaging import now_iso

        storage.insert_agent(agent_id, "tenant-a",
                             agent_id.upper(),
                             f"http://{agent_id}", [],
                             "Pending", now_iso())
        return
    r = c.post("/agents", json={"agent_id": agent_id,
                                "name": agent_id.upper(),
                                "endpoint": f"http://{agent_id}"},
               headers=headers)
    assert r.status_code == 200, r.text


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    for agent_id in ("console", "g1", "g2", "gx"):
        _register(c, agent_id)
        admit_agent(c, "key-a", agent_id, account_ref=f"gs-{agent_id}")
    _register(c, "gb1", headers=ADMIN_B)
    admit_agent(c, "key-b", "gb1", account_ref="gs-gb1")
    return c


def _task(c, agent_id, title, body=None, headers=ADMIN):
    payload = {"agent_id": agent_id, "title": title}
    if body is not None:
        payload["body"] = body
    r = c.post("/tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _reply(c, task_id, agent_id, text):
    r = c.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": agent_id, "event_type": "reply",
        "payload": {"text": text},
    }, headers=KEYS[agent_id])
    assert r.status_code == 200, r.text
    return r.json()


def _chat(c, members, name="项目群", key="chat-1", headers=ADMIN):
    r = c.post("/group-chats", json={
        "name": name, "agent_ids": members, "client_idempotency_key": key,
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["chat_id"]


def _group_send(c, chat_id, text, key="gm-1", headers=ADMIN):
    r = c.post(f"/group-chats/{chat_id}/messages", json={
        "text": text, "client_idempotency_key": key,
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _search(c, q, headers=ADMIN, **params):
    r = c.get("/search", params={"q": q, **params}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _by_type(body, search_type):
    return [r for r in body["results"] if r["type"] == search_type]


# --- tasks: title + body ---------------------------------------------------

def test_task_matches_title_and_body_with_snippet(client):
    tid = _task(client, "g1", "季度报表整理",
                body="请把华东区的销售数据汇总成表, 附上同比变化")
    _task(client, "g1", "完全无关", body="别的内容")

    body = _search(client, "报表")
    tasks = _by_type(body, "task")
    assert [t["task_id"] for t in tasks] == [tid]
    assert tasks[0]["title"] == "季度报表整理"
    assert tasks[0]["matched_in"] == "title"
    assert tasks[0]["created_at"]
    assert body["counts"]["task"] == 1

    body = _search(client, "华东区")
    tasks = _by_type(body, "task")
    assert [t["task_id"] for t in tasks] == [tid]
    assert tasks[0]["matched_in"] == "body"
    assert "华东区" in tasks[0]["snippet"]
    # The body is part of the task, not a second task_message hit.
    assert _by_type(body, "task_message") == []

    body = _search(client, "季度报表整理")
    assert _by_type(body, "task")[0]["matched_in"] == "title"


def test_task_message_matches_and_carries_task(client):
    tid = _task(client, "g1", "报表任务", body="正文没有关键词")
    _reply(client, tid, "g1", "华东区数据已经汇总好了")
    body = _search(client, "华东区")
    msgs = _by_type(body, "task_message")
    assert len(msgs) == 1
    assert msgs[0]["task_id"] == tid
    assert msgs[0]["title"] == "报表任务"
    assert msgs[0]["sender_agent_id"] == "g1"
    assert "华东区" in msgs[0]["snippet"]
    assert msgs[0]["created_at"]


# --- group messages ---------------------------------------------------------

def test_group_message_matches_without_dispatch_duplicates(client):
    chat_id = _chat(client, ["g1", "g2"])
    sent = _group_send(client, chat_id, "华东区的方案大家看一下")
    body = _search(client, "华东区")
    groups = _by_type(body, "group_message")
    assert len(groups) == 1
    assert groups[0]["chat_id"] == chat_id
    assert groups[0]["title"] == "项目群"
    assert "华东区" in groups[0]["snippet"]
    # One dispatch task per member carries the same text in title/body;
    # none of them duplicate the group hit in the task group.
    assert _by_type(body, "task") == []

    # A member reply on its dispatch task still surfaces as task_message.
    dispatch = next(d for d in sent["deliveries"]
                    if d["agent_id"] == "g1" and d.get("task_id"))
    _reply(client, dispatch["task_id"], "g1", "华东区方案我看完了")
    body = _search(client, "华东区")
    msgs = _by_type(body, "task_message")
    assert [m["task_id"] for m in msgs] == [dispatch["task_id"]]


def test_deleted_group_chat_never_surfaces(client):
    chat_id = _chat(client, ["g1"])
    _group_send(client, chat_id, "删掉的群里的秘密词")
    assert len(_by_type(_search(client, "秘密词"), "group_message")) == 1
    r = client.post(f"/group-chats/{chat_id}/delete", json={},
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    assert _search(client, "秘密词")["results"] == []


# --- isolation ---------------------------------------------------------------

def test_other_tenant_sees_nothing(client):
    _task(client, "g1", "租户甲的秘密词任务", body="秘密词正文")
    chat_id = _chat(client, ["g1"])
    _group_send(client, chat_id, "秘密词群消息")
    _task(client, "gb1", "租户乙自己的任务", headers=ADMIN_B)

    assert _search(client, "秘密词", headers=ADMIN_B)["results"] == []
    assert len(_search(client, "秘密词")["results"]) >= 2


def test_agent_key_only_sees_participant_tasks_and_member_chats(client):
    mine = _task(client, "g1", "我的秘密词任务", body="秘密词正文")
    _reply(client, mine, "g1", "秘密词回复")
    theirs = _task(client, "g2", "别人的秘密词任务", body="秘密词正文")
    _reply(client, theirs, "g2", "秘密词回复")
    chat_id = _chat(client, ["g1", "g2"])
    _group_send(client, chat_id, "秘密词群消息")

    # g1: own task + own reply + the group message; not g2's task/reply.
    body = _search(client, "秘密词", headers=KEYS["g1"])
    assert [t["task_id"] for t in _by_type(body, "task")] == [mine]
    assert [m["task_id"] for m in _by_type(body, "task_message")] == [mine]
    assert [g["chat_id"] for g in _by_type(body, "group_message")] == [chat_id]

    # gx takes part in nothing and is in no chat: nothing leaks.
    assert _search(client, "秘密词", headers=KEYS["gx"])["results"] == []

    # Removing g1 from the chat ends its group visibility at once.
    r = client.post(f"/group-chats/{chat_id}/members/g1/remove",
                    headers=ADMIN)
    assert r.status_code == 200, r.text
    body = _search(client, "秘密词", headers=KEYS["g1"])
    assert _by_type(body, "group_message") == []


# --- query semantics ----------------------------------------------------------

def test_like_wildcards_match_literally(client):
    _task(client, "g1", "完成率 100% 的任务")
    _task(client, "g1", "完成率 1000 的任务")
    _task(client, "g1", "下划线_a 任务")
    _task(client, "g1", "下划线Xa 任务")

    titles = [t["title"] for t in _by_type(_search(client, "100%"), "task")]
    assert titles == ["完成率 100% 的任务"]
    titles = [t["title"] for t in _by_type(_search(client, "_a"), "task")]
    assert titles == ["下划线_a 任务"]


def test_payload_keys_do_not_match(client):
    tid = _task(client, "g1", "普通任务", body="普通正文")
    _reply(client, tid, "g1", "普通回复")
    # "text" is the payload JSON key of every message; it must not hit.
    assert _search(client, '"text"')["results"] == []


def test_blank_query_unknown_type_and_no_key(client):
    _task(client, "g1", "有内容的任务", body="正文")
    body = _search(client, "   ")
    assert body["results"] == []
    assert body["counts"] == {"task": 0, "task_message": 0,
                              "group_message": 0, "file": 0}

    r = client.get("/search", params={"q": "任务", "types": "task,nope"},
                   headers=ADMIN)
    assert r.status_code == 400, r.text

    r = client.get("/search", params={"q": "任务"})
    assert r.status_code == 401, r.text


def test_types_limit_has_more_and_file_search(client):
    for i in range(3):
        _task(client, "g1", f"批量任务 {i}", body="批量正文")
    body = _search(client, "批量", types="task", limit=2)
    assert body["counts"] == {"task": 2}
    assert body["has_more"] == {"task": True}
    assert all(r["type"] == "task" for r in body["results"])

    # No files yet: the file group is present and empty.
    body = _search(client, "批量", types="file")
    assert body["results"] == []
    assert body["counts"] == {"file": 0}
    assert body["has_more"] == {"file": False}

    # Upload two files (one matching by name) into tenant-a's library.
    r = client.post("/files", params={"name": "批量报表.txt"},
                    content="数据".encode("utf-8"),
                    headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 201, r.text
    file_id = r.json()["file_id"]
    r = client.post("/files", params={"name": "无关说明.txt"},
                    content=b"other",
                    headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 201, r.text

    body = _search(client, "批量", types="file")
    assert body["counts"] == {"file": 1}
    assert body["has_more"] == {"file": False}
    hit = body["results"][0]
    assert hit["type"] == "file"
    assert hit["file_id"] == file_id and hit["id"] == file_id
    assert hit["title"] == "批量报表.txt" and hit["name"] == "批量报表.txt"
    assert hit["size"] > 0 and hit["created_at"]

    # Default search includes the file group alongside tasks.
    body = _search(client, "批量")
    assert body["counts"]["file"] == 1
    assert body["counts"]["task"] == 3
    assert body["has_more"]["task"] is False

    # Tenant isolation: tenant-b sees no file hit; an agent key of
    # tenant-a sees the tenant's shared library (GET /files parity).
    body = _search(client, "批量", headers=ADMIN_B, types="file")
    assert body["results"] == []
    body = _search(client, "批量", headers=KEYS["g1"], types="file")
    assert [h["file_id"] for h in body["results"]] == [file_id]


def test_snippet_centres_on_hit():
    from app.search import make_snippet

    text = "前" * 200 + "目标词" + "后" * 200
    snippet = make_snippet(text, "目标词")
    assert "目标词" in snippet
    assert len(snippet) <= 122
    assert snippet.startswith("…") and snippet.endswith("…")
    assert make_snippet("短文本", "短") == "短文本"
