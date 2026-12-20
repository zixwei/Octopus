"""Group chat v0.1 (docs/group-chat-spec-v0.1.md) -- Hub-side acceptance.

One test (or a small group) per bullet of spec §7 "Hub", plus the schema
migration (the four tables appear on an existing database):

- create: 0 members / unknown / non-Active / other-tenant / console -> 400
  with nothing written; a valid create -> 200 + exactly one group.created
  in the same transaction; same key -> same chat_id, stored=false, no
  second event;
- credentials: a member agent key may create/list/get/post/timeline
  (never dispatched to itself, @ reaches only the mentioned member), a
  non-member agent gets 404, management routes stay tenant-only (403);
  another tenant's chat_id is 404;
- rename / pin / unpin persist and emit one group.updated each; a repeated
  pin emits nothing; a second client sees the change at once;
- removing the last member 409 (members unchanged); a 9th member 409; a
  repeated add is a no-op;
- 3 members, 1 message -> 3 tasks with group_id = chat_id and a body with
  the text and the group context; a same-key retry changes no task /
  message / event count; an interrupted send completes on a same-key
  retry without duplicates;
- a member with a working group task gets the new message appended as
  task.body, no new task;
- mentions deliver only to the mentioned members; @ a non-member 400;
- over budget 403 budget_exceeded: 0 tasks, 0 group messages, 0 metering;
- a Suspended member is skipped with a reason, the rest are delivered;
  nobody deliverable 409 with nothing written;
- member replies appear on the timeline with the right attribution;
  another agent's message on a group task, and the console body copies,
  do not; a reply never creates a task (agents never trigger each other);
- handoff: source not completed 400; target not a member 400; a valid
  handoff has group_id = chat_id, relayed_from_task_id and a body listing
  the source's COMPLETED artifacts; same key idempotent; over budget 403;
- Files lists only COMPLETED artifacts of mapped tasks; tasks pushed into
  the chat's group_id through /tasks/batch appear neither on the timeline
  nor in Files;
- delete: soft (GET 404, gone from the list; tasks / messages / artifacts /
  audit stay); cancel_open_tasks=true cancels open group tasks, false
  leaves them; exactly one group.deleted;
- every write is audited and GET /audit/verify is ok;
- existing routes / fields / event payloads unchanged (/relay still writes
  group_id=None).

Run:  python -m pytest tests/test_group_chat.py -q
"""
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import orchestration
from app import storage
from app.identity.keyhash import hash_key_map

TENANT_KEYS = {"key-a": "tenant-a", "key-b": "tenant-b"}
AGENT_KEYS = {
    "key-g1": {"agent_id": "g1", "tenant_id": "tenant-a"},
    "key-g2": {"agent_id": "g2", "tenant_id": "tenant-a"},
    "key-g3": {"agent_id": "g3", "tenant_id": "tenant-a"},
    "key-gx": {"agent_id": "gx", "tenant_id": "tenant-a"},
}
ADMIN = {"X-API-Key": "key-a"}
ADMIN_B = {"X-API-Key": "key-b"}
KEYS = {a: {"X-API-Key": f"key-{a}"} for a in ("g1", "g2", "g3", "gx")}
MEMBERS = ["g1", "g2", "g3"]


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "group_chat.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(hash_key_map(TENANT_KEYS)))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map(AGENT_KEYS)))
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
    r = c.post("/agents", json={"agent_id": agent_id, "name": agent_id.upper(),
                                "endpoint": f"http://{agent_id}"}, headers=headers)
    assert r.status_code == 200, r.text


@pytest.fixture
def client():
    from app.main import app

    c = TestClient(app)
    # console: the client's dispatch identity, seeded as an agent row the
    # way start_hub.py does, and Active -- it must still never be a member.
    for agent_id in ("console", "g1", "g2", "g3", "gx"):
        _register(c, agent_id)
        admit_agent(c, "key-a", agent_id, account_ref=f"gc-{agent_id}")
    _register(c, "gpending")  # stays Pending
    _register(c, "gb1", headers=ADMIN_B)
    admit_agent(c, "key-b", "gb1", account_ref="gc-gb1")
    return c


# --- helpers ---------------------------------------------------------------


def _events(tenant="tenant-a", types=None):
    rows = storage.list_hub_events_after(0, tenant_id=tenant, limit=100000)
    out = [(r["event_type"], json.loads(r["envelope_json"])) for r in rows]
    if types is not None:
        out = [e for e in out if e[0] in types]
    return out


def _group_events(tenant="tenant-a"):
    return [e for e in _events(tenant) if e[0].startswith("group.")]


def _count(sql, params=()):
    with storage.connect() as conn:
        return conn.execute(sql, params).fetchone()[0]


def _create(c, members=None, key="chat-key-1", name="项目群", headers=ADMIN):
    return c.post("/group-chats", json={
        "name": name, "agent_ids": MEMBERS if members is None else members,
        "client_idempotency_key": key,
    }, headers=headers)


def _chat(c, **kw):
    r = _create(c, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _send(c, chat_id, text="大家好, 帮我看看这个方案", key="msg-key-1", mentions=None,
          headers=ADMIN):
    body = {"text": text, "client_idempotency_key": key}
    if mentions is not None:
        body["mentions"] = mentions
    return c.post(f"/group-chats/{chat_id}/messages", json=body, headers=headers)


def _group_tasks(c, chat_id):
    return [t for t in c.get("/tasks", headers=ADMIN).json() if t["group_id"] == chat_id]


def _messages(c, task_id):
    r = c.get(f"/tasks/{task_id}/messages", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _timeline(c, chat_id):
    r = c.get(f"/group-chats/{chat_id}/timeline", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["entries"]


def _task_of(delivery_list, agent_id):
    return next(d for d in delivery_list if d["agent_id"] == agent_id)


def _reply_and_complete(c, task_id, agent_id, text):
    h = KEYS[agent_id]
    assert c.post(f"/tasks/{task_id}/session/started", headers=h).status_code == 200
    r = c.post(f"/tasks/{task_id}/messages", json={
        "sender_agent_id": agent_id, "event_type": "reply", "payload": {"text": text},
    }, headers=h)
    assert r.status_code == 200, r.text
    r = c.post(f"/tasks/{task_id}/session/ended", json={"outcome": "normal"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _upload(c, task_id, data, headers):
    r = c.post(f"/tasks/{task_id}/artifacts",
               json={"content_type": "text/plain", "total_size": len(data)}, headers=headers)
    assert r.status_code == 201, r.text
    artifact_id = r.json()["artifact_id"]
    r = c.post(f"/tasks/{task_id}/artifacts/{artifact_id}/chunks", json={
        "index": 0, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        "lastChunk": True, "content_type": "text/plain",
        "data": base64.b64encode(data).decode(),
    }, headers=headers)
    assert r.status_code == 200, r.text
    r = c.post(f"/tasks/{task_id}/artifacts/{artifact_id}/complete", headers=headers)
    assert r.status_code == 200, r.text
    return artifact_id


def _over_budget(c):
    r = c.post("/approvals", json={"operation": "budget.limit.set", "target": "tenant-a"},
               headers=ADMIN)
    approval_id = r.json()["approval_id"]
    r = c.post(f"/approvals/{approval_id}/approve", json={"reason": "ok"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c.put("/budgets/tenant-a/limit",
              json={"limit_cents": 1000, "approval_id": approval_id}, headers=ADMIN)
    assert r.status_code == 200, r.text
    storage.record_metering("tenant-a", 1000, task_id="seed")


# --- migration -------------------------------------------------------------


def test_migration_adds_group_tables_to_an_existing_db(client):
    r = client.post("/tasks", json={"agent_id": "g1", "title": "迁移前的任务"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    with storage.connect() as conn:  # a database from before group chat v0.1
        for table in ("group_chats", "group_chat_members", "group_messages", "group_chat_tasks"):
            conn.execute(f"DROP TABLE {table}")
        conn.commit()
    storage.init_db()
    storage.init_db()  # idempotent
    with storage.connect() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"group_chats", "group_chat_members", "group_messages", "group_chat_tasks"} <= names
    assert client.get(f"/tasks/{tid}", headers=ADMIN).json()["title"] == "迁移前的任务"
    assert _create(client).status_code == 200


# --- create ----------------------------------------------------------------


@pytest.mark.parametrize("members", [
    [],                    # 0 members
    ["nobody"],            # unknown
    ["g1", "gpending"],    # not Active
    ["g1", "gb1"],         # another tenant's agent
    ["g1", "console"],     # the client's dispatch identity
])
def test_create_rejects_bad_members_and_writes_nothing(client, members):
    before = len(_events())
    r = _create(client, members=members)
    assert r.status_code == 400, r.text
    assert _count("SELECT COUNT(*) FROM group_chats") == 0
    assert _count("SELECT COUNT(*) FROM group_chat_members") == 0
    assert len(_events()) == before


def test_create_once_one_event_and_idempotent_retry(client):
    r = _create(client)
    assert r.status_code == 200, r.text
    chat = r.json()
    assert chat["stored"] is True
    assert chat["chat_id"].startswith("gc-")
    assert [m["agent_id"] for m in chat["members"]] == MEMBERS
    created = [e for e in _group_events() if e[0] == "group.created"]
    assert len(created) == 1
    env = created[0][1]
    assert env["task_id"] == chat["chat_id"]
    assert env["sender_agent_id"] == env["recipient_agent_id"] == "console"
    assert env["payload"] == {"chat_id": chat["chat_id"], "name": "项目群",
                              "members": MEMBERS, "pinned_at": None,
                              "created_by_agent_id": None}
    again = _create(client)
    assert again.status_code == 200, again.text
    assert again.json()["chat_id"] == chat["chat_id"]
    assert again.json()["stored"] is False
    assert len([e for e in _group_events() if e[0] == "group.created"]) == 1
    assert _count("SELECT COUNT(*) FROM group_chats") == 1


def test_create_default_name_and_limits(client):
    chat = _chat(client, name="", members=["g2", "g1"], key="k-default")
    assert chat["name"] == "G2、G1"  # member names in join order
    assert _create(client, name="x" * 65, key="k-long").status_code == 400
    assert _create(client, name="x" * 64, key="k-64").status_code == 200


# --- credentials -----------------------------------------------------------


def test_agent_key_management_403_and_cross_tenant_404(client):
    chat = _chat(client)
    cid = chat["chat_id"]
    agent = KEYS["g1"]
    calls = [
        ("post", "/group-chats", {"agent_ids": ["g1"], "client_idempotency_key": "x"}),
        ("get", "/group-chats", None),
        ("get", f"/group-chats/{cid}", None),
        ("post", f"/group-chats/{cid}/rename", {"name": "n"}),
        ("post", f"/group-chats/{cid}/pin", None),
        ("post", f"/group-chats/{cid}/unpin", None),
        ("post", f"/group-chats/{cid}/members", {"agent_id": "gx"}),
        ("post", f"/group-chats/{cid}/members/g1/remove", None),
        ("post", f"/group-chats/{cid}/delete", {}),
        ("post", f"/group-chats/{cid}/messages", {"text": "hi", "client_idempotency_key": "m"}),
        ("get", f"/group-chats/{cid}/timeline", None),
        ("get", f"/group-chats/{cid}/files", None),
        ("post", f"/group-chats/{cid}/handoffs", {"from_task_id": "t", "to_agent_id": "g2",
                                                   "client_idempotency_key": "h"}),
    ]
    # Management routes stay tenant-only even for a member agent.
    management = [c for c in calls if any(
        part in c[1] for part in ("/rename", "/pin", "/unpin", "/members",
                                  "/delete", "/files", "/handoffs"))]
    assert len(management) == 8
    for method, path, body in management:
        kwargs = {"headers": agent}
        if body is not None:
            kwargs["json"] = body
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == 403, (method, path, r.status_code, r.text)
    # Another tenant: 404 on every chat-scoped route, list does not show it.
    for method, path, body in calls[2:]:
        kwargs = {"headers": ADMIN_B}
        if body is not None:
            kwargs["json"] = body
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
    assert client.get("/group-chats", headers=ADMIN_B).json() == []
    assert _group_events("tenant-b") == []
    # The agent-key catch-up cannot name a chat id (D16: not its task).
    r = client.get("/events", params={"tasks": cid}, headers=agent)
    assert r.status_code == 400


# --- rename / pin ----------------------------------------------------------


def test_rename_pin_unpin_events_and_second_client(client):
    from app.main import app

    cid = _chat(client)["chat_id"]
    other = TestClient(app)
    r = client.post(f"/group-chats/{cid}/rename", json={"name": "新名字"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["name"] == "新名字"
    assert other.get(f"/group-chats/{cid}", headers=ADMIN).json()["name"] == "新名字"
    r = client.post(f"/group-chats/{cid}/pin", headers=ADMIN)
    assert r.status_code == 200 and r.json()["pinned_at"]
    assert other.get(f"/group-chats/{cid}", headers=ADMIN).json()["pinned_at"]
    assert client.post(f"/group-chats/{cid}/pin", headers=ADMIN).status_code == 200
    r = client.post(f"/group-chats/{cid}/unpin", headers=ADMIN)
    assert r.status_code == 200 and r.json()["pinned_at"] is None
    assert client.post(f"/group-chats/{cid}/unpin", headers=ADMIN).status_code == 200
    updated = [e[1]["payload"] for e in _group_events() if e[0] == "group.updated"]
    assert [u["changed"] for u in updated] == ["name", "pinned", "pinned"]
    assert updated[0]["name"] == "新名字"
    assert updated[1]["pinned_at"] and updated[2]["pinned_at"] is None


def test_list_orders_pinned_first_then_activity(client):
    a = _chat(client, key="k-a", name="A")["chat_id"]
    b = _chat(client, key="k-b", name="B")["chat_id"]
    c = _chat(client, key="k-c", name="C")["chat_id"]
    assert _send(client, a, key="m-a").status_code == 200
    client.post(f"/group-chats/{c}/pin", headers=ADMIN)
    order = [x["chat_id"] for x in client.get("/group-chats", headers=ADMIN).json()]
    assert order == [c, a, b]


# --- members ---------------------------------------------------------------


def test_member_rules(client):
    cid = _chat(client, members=["g1"])["chat_id"]
    r = client.post(f"/group-chats/{cid}/members/g1/remove", headers=ADMIN)
    assert r.status_code == 409
    assert [m["agent_id"] for m in client.get(f"/group-chats/{cid}", headers=ADMIN)
            .json()["members"]] == ["g1"]
    before = len(_group_events())
    r = client.post(f"/group-chats/{cid}/members", json={"agent_id": "g1"}, headers=ADMIN)
    assert r.status_code == 200
    assert len(_group_events()) == before  # repeated add: no-op, no event
    assert client.post(f"/group-chats/{cid}/members", json={"agent_id": "console"},
                       headers=ADMIN).status_code == 400
    assert client.post(f"/group-chats/{cid}/members", json={"agent_id": "gpending"},
                       headers=ADMIN).status_code == 400
    for agent_id in ("g2", "g3", "gx"):
        assert client.post(f"/group-chats/{cid}/members", json={"agent_id": agent_id},
                           headers=ADMIN).status_code == 200
    extra = [f"gm{i}" for i in range(5)]
    for agent_id in extra:
        _register(client, agent_id)
        admit_agent(client, "key-a", agent_id, account_ref=f"gc-{agent_id}")
    for agent_id in extra[:4]:
        assert client.post(f"/group-chats/{cid}/members", json={"agent_id": agent_id},
                           headers=ADMIN).status_code == 200
    assert len(client.get(f"/group-chats/{cid}", headers=ADMIN).json()["members"]) == 8
    r = client.post(f"/group-chats/{cid}/members", json={"agent_id": extra[4]}, headers=ADMIN)
    assert r.status_code == 409
    assert len(client.get(f"/group-chats/{cid}", headers=ADMIN).json()["members"]) == 8
    # Remove, then add back: only the status flips.
    assert client.post(f"/group-chats/{cid}/members/g2/remove", headers=ADMIN).status_code == 200
    chat = client.get(f"/group-chats/{cid}", headers=ADMIN).json()
    assert "g2" in [m["agent_id"] for m in chat["removed_members"]]
    assert client.post(f"/group-chats/{cid}/members", json={"agent_id": "g2"},
                       headers=ADMIN).status_code == 200
    assert _count("SELECT COUNT(*) FROM group_chat_members WHERE chat_id = ? AND agent_id = 'g2'",
                  (cid,)) == 1
    types = [e[0] for e in _group_events()]
    assert types.count("group.member.removed") == 1


# --- messages --------------------------------------------------------------


def test_three_members_one_message_three_tasks_idempotent(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid)
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["stored"] is True
    assert [d["mode"] for d in msg["deliveries"]] == ["dispatched"] * 3
    tasks = _group_tasks(client, cid)
    assert sorted(t["agent_id"] for t in tasks) == MEMBERS
    for t in tasks:
        assert t["group_id"] == cid and t["status"] == "submitted"
        body = _messages(client, t["task_id"])
        assert len(body) == 1 and body[0]["event_type"] == "task.body"
        assert body[0]["sender_agent_id"] == "console"
        text = body[0]["payload"]["text"]
        assert "大家好, 帮我看看这个方案" in text
        assert "项目群" in text and "G1 (g1)" in text and "G3 (g3)" in text
    counts = (len(client.get("/tasks", headers=ADMIN).json()),
              _count("SELECT COUNT(*) FROM group_messages"),
              _count("SELECT COUNT(*) FROM messages"),
              len(_events()))
    again = _send(client, cid)
    assert again.status_code == 200, again.text
    assert again.json()["stored"] is False
    assert again.json()["group_message_id"] == msg["group_message_id"]
    assert (len(client.get("/tasks", headers=ADMIN).json()),
            _count("SELECT COUNT(*) FROM group_messages"),
            _count("SELECT COUNT(*) FROM messages"),
            len(_events())) == counts
    gm = [e for e in _group_events() if e[0] == "group.message"]
    assert len(gm) == 1
    assert gm[0][1]["payload"]["group_message_id"] == msg["group_message_id"]


def test_interrupted_send_completes_on_retry_without_duplicates(client, monkeypatch):
    cid = _chat(client)["chat_id"]
    real = orchestration.create_task
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("injected crash during delivery")
        return real(*args, **kwargs)

    monkeypatch.setattr(orchestration, "create_task", flaky)
    with pytest.raises(RuntimeError):
        _send(client, cid)
    assert len(_group_tasks(client, cid)) == 1
    assert _count("SELECT COUNT(*) FROM group_messages") == 1
    monkeypatch.setattr(orchestration, "create_task", real)
    r = _send(client, cid)
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is False
    tasks = _group_tasks(client, cid)
    assert sorted(t["agent_id"] for t in tasks) == MEMBERS
    assert _count("SELECT COUNT(*) FROM group_chat_tasks WHERE chat_id = ?", (cid,)) == 3
    for t in tasks:
        assert len(_messages(client, t["task_id"])) == 1
    assert len([e for e in _group_events() if e[0] == "group.message"]) == 1
    again = _send(client, cid)
    assert len(_group_tasks(client, cid)) == 3 and again.json()["stored"] is False


def test_open_group_task_gets_the_message_appended(client):
    cid = _chat(client)["chat_id"]
    first = _send(client, cid, key="m1").json()
    t1 = _task_of(first["deliveries"], "g1")["task_id"]
    assert client.post(f"/tasks/{t1}/session/started", headers=KEYS["g1"]).status_code == 200
    second = _send(client, cid, text="补充一句", key="m2", mentions=["g1"]).json()
    d = second["deliveries"]
    assert d == [{"agent_id": "g1", "mode": "appended", "level": "urgent",
                  "task_id": t1}]  # @mention defaults to urgent (step 2)
    assert len(_group_tasks(client, cid)) == 3
    bodies = [m for m in _messages(client, t1) if m["event_type"] == "task.body"]
    assert [b["payload"]["text"] for b in bodies][-1] == "补充一句"
    assert bodies[-1]["sender_agent_id"] == "console"


def test_mentions_only_reach_the_mentioned(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid, mentions=["g2"])
    assert r.status_code == 200, r.text
    assert [d["agent_id"] for d in r.json()["deliveries"]] == ["g2"]
    assert [t["agent_id"] for t in _group_tasks(client, cid)] == ["g2"]
    before = (_count("SELECT COUNT(*) FROM group_messages"), len(_events()))
    assert _send(client, cid, key="m-x", mentions=["gx"]).status_code == 400
    assert (_count("SELECT COUNT(*) FROM group_messages"), len(_events())) == before


def test_text_limits(client):
    cid = _chat(client)["chat_id"]
    assert _send(client, cid, text="", key="e").status_code == 400
    assert _send(client, cid, text="x" * 4001, key="l").status_code == 400
    assert _send(client, cid, text="x" * 4000, key="ok").status_code == 200


def test_over_budget_writes_nothing(client):
    cid = _chat(client)["chat_id"]
    _over_budget(client)
    usage = client.get("/budgets/tenant-a", headers=ADMIN).json()["usage_cents"]
    before = (len(client.get("/tasks", headers=ADMIN).json()), len(_group_events()))
    r = _send(client, cid)
    assert r.status_code == 403 and r.json()["detail"] == "budget_exceeded"
    assert _count("SELECT COUNT(*) FROM group_messages") == 0
    assert (len(client.get("/tasks", headers=ADMIN).json()), len(_group_events())) == before
    assert client.get("/budgets/tenant-a", headers=ADMIN).json()["usage_cents"] == usage


def test_suspended_member_skipped_and_nobody_deliverable_409(client):
    cid = _chat(client)["chat_id"]
    assert client.post("/agents/g2/suspend", headers=ADMIN).status_code == 200
    r = _send(client, cid)
    assert r.status_code == 200, r.text
    skipped = _task_of(r.json()["deliveries"], "g2")
    assert skipped["mode"] == "skipped" and "Suspended" in skipped["reason"]
    assert sorted(t["agent_id"] for t in _group_tasks(client, cid)) == ["g1", "g3"]
    solo = _chat(client, members=["g3"], key="solo")["chat_id"]
    assert client.post("/agents/g3/suspend", headers=ADMIN).status_code == 200
    before = (_count("SELECT COUNT(*) FROM group_messages"), len(_events()),
              len(client.get("/tasks", headers=ADMIN).json()))
    assert _send(client, solo, key="nobody").status_code == 409
    assert (_count("SELECT COUNT(*) FROM group_messages"), len(_events()),
            len(client.get("/tasks", headers=ADMIN).json())) == before


# --- replies & timeline ----------------------------------------------------


def test_timeline_replies_attribution_and_exclusions(client):
    cid = _chat(client)["chat_id"]
    msg = _send(client, cid).json()
    t1 = _task_of(msg["deliveries"], "g1")["task_id"]
    t2 = _task_of(msg["deliveries"], "g2")["task_id"]
    tasks_before = len(client.get("/tasks", headers=ADMIN).json())
    _reply_and_complete(client, t1, "g1", "我先看第一部分")
    # Another agent posting on g1's group task: #axb1ea participant
    # gate rejects a non-participant with 403, and nothing reaches
    # the group timeline.
    r = client.post(f"/tasks/{t1}/messages", json={
        "sender_agent_id": "gx", "recipient_agent_id": "g1", "event_type": "note",
        "payload": {"text": "外人插话"},
    }, headers=KEYS["gx"])
    assert r.status_code == 403, r.text
    entries = _timeline(client, cid)
    kinds = [e["kind"] for e in entries]
    assert kinds == ["message", "reply"]
    owner, reply = entries
    assert owner["group_message_id"] == msg["group_message_id"]
    assert sorted(owner["awaiting_reply_agent_ids"]) == ["g2", "g3"]
    assert reply["agent_id"] == "g1" and reply["text"] == "我先看第一部分"
    assert reply["in_reply_to"] == msg["group_message_id"] and reply["task_id"] == t1
    texts = json.dumps(entries, ensure_ascii=False)
    assert "外人插话" not in texts
    assert "最近群记录" not in texts  # console body copies are not on the timeline
    # Replies never fan out: no task was created by them.
    assert len(client.get("/tasks", headers=ADMIN).json()) == tasks_before
    # A failed group task shows as a system row with its reason.
    h2 = KEYS["g2"]
    client.post(f"/tasks/{t2}/status", json={"status": "working"}, headers=h2)
    client.post(f"/tasks/{t2}/status", json={"status": "failed", "reason": "宿主超时"}, headers=h2)
    entries = _timeline(client, cid)
    system = [e for e in entries if e["kind"] == "system"]
    assert len(system) == 1 and system[0]["failure_reason"] == "宿主超时"
    # The next dispatched body carries the group context (replies included).
    nxt = _send(client, cid, text="第二轮", key="m2", mentions=["g1"]).json()
    t1b = _task_of(nxt["deliveries"], "g1")["task_id"]
    assert t1b != t1
    body = _messages(client, t1b)[0]["payload"]["text"]
    assert "G1: 我先看第一部分" in body and "主人: 大家好, 帮我看看这个方案" in body
    assert body.rstrip().endswith("第二轮")


def test_is_ack_text_exact_shapes_only():
    from app.group_chats import is_ack_text

    # The four shapes observed live 2026-12-20.
    assert is_ack_text("收到, muse 在线, 已接。实质处理随后跟上。— muse (自动ack)")
    assert is_ack_text("收到, xuse 在线, 处理中。")
    assert is_ack_text(
        "收到 2026-12-20 13:35:24 ET 群任务消息 gm-90098 (任务/群 gc-9cba6), "
        "muse 在线, 已接。实质处理随后跟上。— muse (自动ack)")
    assert is_ack_text("收到 guse 2026-12-20 13:35:26 ET ack entry gm-90098")
    # Substantive replies must never match, however they start.
    assert not is_ack_text("收到, 我先看第一部分, 结论是方案可行")
    assert not is_ack_text("收到请回复")
    assert not is_ack_text("收到, muse 在线, 已接。顺便补充一下我的看法")
    assert not is_ack_text(
        "收到, muse 在线, 已接。实质处理随后跟上。— muse (自动ack) 另外说一句")
    assert not is_ack_text("收到 guse 2026-12-20 13:35:26 ET ack entry gm-90098 请看")
    assert not is_ack_text("大家好, 以后我们在这里一起工作好吗?")
    assert not is_ack_text("")
    assert not is_ack_text(None)
    assert not is_ack_text("收到, muse 在线, 已接。" + "长" * 200)


def test_timeline_ack_is_status_not_reply(client):
    cid = _chat(client)["chat_id"]
    msg = _send(client, cid, text="大家好, 以后我们在这里一起工作好吗?").json()
    t1 = _task_of(msg["deliveries"], "g1")["task_id"]
    t2 = _task_of(msg["deliveries"], "g2")["task_id"]

    def post_reply(task_id, agent_id, text):
        r = client.post(f"/tasks/{task_id}/messages", json={
            "sender_agent_id": agent_id, "event_type": "reply",
            "payload": {"text": text},
        }, headers=KEYS[agent_id])
        assert r.status_code == 200, r.text

    # g1 auto-acks only; g2 acks then replies substantively.
    post_reply(t1, "g1", "收到, g1 在线, 已接。实质处理随后跟上。— g1 (自动ack)")
    post_reply(t2, "g2", "收到, g2 在线, 处理中。")
    entries = _timeline(client, cid)
    owner = next(e for e in entries if e["kind"] == "message")
    assert owner["is_ack"] is False
    assert sorted(owner["acked_agent_ids"]) == ["g1", "g2"]
    assert owner["awaiting_reply_agent_ids"] == ["g3"]
    ack_entries = [e for e in entries if e["kind"] == "reply"]
    assert len(ack_entries) == 2 and all(e["is_ack"] for e in ack_entries)

    post_reply(t2, "g2", "收到, 我的实质意见是先做 A 再做 B")
    # A second ack after the substantive reply changes nothing.
    post_reply(t2, "g2", "收到, g2 在线, 处理中。")
    entries = _timeline(client, cid)
    owner = next(e for e in entries if e["kind"] == "message")
    assert owner["acked_agent_ids"] == ["g1"]
    assert owner["awaiting_reply_agent_ids"] == ["g3"]
    substantive = [e for e in entries
                   if e["kind"] == "reply" and not e["is_ack"]]
    assert len(substantive) == 1 and "实质意见" in substantive[0]["text"]


def test_timeline_relayed_ack_message_has_no_awaiting_cycle(client):
    cid = _chat(client)["chat_id"]
    _send(client, cid, text="大家好", key="m1")
    relay = _send(
        client, cid, key="m2",
        text=("收到 2026-12-20 13:35:24 ET 群任务消息 gm-90098 "
              "(任务/群 gc-9cba6), muse 在线, 已接。实质处理随后跟上。"
              "— muse (自动ack)")).json()
    entries = _timeline(client, cid)
    ack_msg = next(e for e in entries
                   if e.get("group_message_id") == relay["group_message_id"])
    assert ack_msg["is_ack"] is True
    assert ack_msg["awaiting_reply_agent_ids"] == []
    assert ack_msg["acked_agent_ids"] == []
    # Chat list preview shows the status, not the ack body.
    chats = client.get("/group-chats", headers=ADMIN).json()
    preview = next(c for c in chats if c["chat_id"] == cid)["last_message_preview"]
    assert preview["text"] == "已接"


def test_removed_member_reply_still_shown(client):
    cid = _chat(client)["chat_id"]
    t3 = _task_of(_send(client, cid).json()["deliveries"], "g3")["task_id"]
    assert client.post(f"/group-chats/{cid}/members/g3/remove", headers=ADMIN).status_code == 200
    assert client.get(f"/tasks/{t3}", headers=ADMIN).json()["status"] == "submitted"
    _reply_and_complete(client, t3, "g3", "收尾")
    reply = [e for e in _timeline(client, cid) if e["kind"] == "reply"][0]
    assert reply["member_removed"] is True
    nxt = _send(client, cid, key="m2").json()
    assert "g3" not in [d["agent_id"] for d in nxt["deliveries"]]


# --- handoff ---------------------------------------------------------------


def test_handoff_rules(client):
    cid = _chat(client)["chat_id"]
    msg = _send(client, cid).json()
    t1 = _task_of(msg["deliveries"], "g1")["task_id"]

    def handoff(from_task, to, key="h1", note="请接着做"):
        return client.post(f"/group-chats/{cid}/handoffs", json={
            "from_task_id": from_task, "to_agent_id": to, "note": note,
            "client_idempotency_key": key,
        }, headers=ADMIN)

    assert handoff(t1, "g2").status_code == 400  # source not completed
    client.post(f"/tasks/{t1}/session/started", headers=KEYS["g1"])
    artifact_id = _upload(client, t1, b"draft v1", KEYS["g1"])
    client.post(f"/tasks/{t1}/messages", json={
        "sender_agent_id": "g1", "event_type": "reply", "payload": {"text": "初稿完成"},
    }, headers=KEYS["g1"])
    client.post(f"/tasks/{t1}/session/ended", json={"outcome": "normal"}, headers=KEYS["g1"])
    assert handoff(t1, "gx").status_code == 400   # not a member
    assert handoff(t1, "g1").status_code == 400   # same agent as the source
    r = handoff(t1, "g2")
    assert r.status_code == 200, r.text
    out = r.json()
    new = out["task"]
    assert new["group_id"] == cid and new["relayed_from_task_id"] == t1
    assert new["agent_id"] == "g2" and out["stored"] is True
    body = _messages(client, new["task_id"])[0]["payload"]["text"]
    assert "请接着做" in body and "初稿完成" in body and artifact_id in body
    again = handoff(t1, "g2")
    assert again.status_code == 200 and again.json()["task"]["task_id"] == new["task_id"]
    assert again.json()["stored"] is False
    assert len([e for e in _group_events() if e[0] == "group.handoff"]) == 1
    assert len([e for e in _events(types={"task.relayed"})]) == 1
    _over_budget(client)
    assert handoff(t1, "g3", key="h2").status_code == 403
    assert _count("SELECT COUNT(*) FROM tasks WHERE relayed_from_task_id = ?", (t1,)) == 1
    # The handoff task belongs to the chat (mapping kind=handoff).
    kinds = {m["task_id"]: m["kind"] for m in storage.list_group_chat_tasks(cid)}
    assert kinds[new["task_id"]] == "handoff"


# --- files -----------------------------------------------------------------


def test_files_only_mapped_completed_and_batch_tasks_ignored(client):
    cid = _chat(client)["chat_id"]
    t1 = _task_of(_send(client, cid).json()["deliveries"], "g1")["task_id"]
    client.post(f"/tasks/{t1}/session/started", headers=KEYS["g1"])
    good = _upload(client, t1, b"group file", KEYS["g1"])
    r = client.post(f"/tasks/{t1}/artifacts", json={"content_type": "text/plain",
                                                    "total_size": 5}, headers=KEYS["g1"])
    assert r.status_code == 201  # still UPLOADING: not listed
    # Somebody pushes a task into the chat's group_id through /tasks/batch.
    r = client.post("/tasks/batch", json={"group_id": cid, "tasks": [
        {"agent_id": "g2", "title": "伪装进群"}]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    intruder = r.json()["tasks"][0]["task_id"]
    client.post(f"/tasks/{intruder}/session/started", headers=KEYS["g2"])
    _upload(client, intruder, b"not in the chat", KEYS["g2"])
    client.post(f"/tasks/{intruder}/messages", json={
        "sender_agent_id": "g2", "event_type": "reply", "payload": {"text": "我是混进来的"},
    }, headers=KEYS["g2"])
    files = client.get(f"/group-chats/{cid}/files", headers=ADMIN).json()
    assert [(f["artifact_id"], f["task_id"], f["agent_id"]) for f in files] == [(good, t1, "g1")]
    r = client.get(files[0]["link"], headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["sha256"] == hashlib.sha256(b"group file").hexdigest()
    assert "我是混进来的" not in json.dumps(_timeline(client, cid), ensure_ascii=False)
    assert intruder not in client.get(f"/group-chats/{cid}", headers=ADMIN).json()["task_ids"]


# --- delete ----------------------------------------------------------------


def test_delete_soft_default_keeps_tasks_running(client):
    cid = _chat(client)["chat_id"]
    tasks = [d["task_id"] for d in _send(client, cid).json()["deliveries"]]
    r = client.post(f"/group-chats/{cid}/delete", json={}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["cancelled_task_ids"] == []
    assert client.get(f"/group-chats/{cid}", headers=ADMIN).status_code == 404
    assert client.get("/group-chats", headers=ADMIN).json() == []
    assert _send(client, cid, key="late").status_code == 404
    for tid in tasks:
        assert client.get(f"/tasks/{tid}", headers=ADMIN).json()["status"] == "submitted"
        assert len(_messages(client, tid)) == 1
    assert _count("SELECT COUNT(*) FROM group_messages WHERE chat_id = ?", (cid,)) == 1
    deleted = [e for e in _group_events() if e[0] == "group.deleted"]
    assert len(deleted) == 1 and deleted[0][1]["payload"]["cancelled_task_ids"] == []
    assert client.post(f"/group-chats/{cid}/delete", json={}, headers=ADMIN).status_code == 404


def test_delete_with_cancel_open_tasks(client):
    cid = _chat(client)["chat_id"]
    d = _send(client, cid).json()["deliveries"]
    done = _task_of(d, "g1")["task_id"]
    _reply_and_complete(client, done, "g1", "做完了")
    artifact_ok = storage.list_artifacts_for_task(done)
    r = client.post(f"/group-chats/{cid}/delete", json={"cancel_open_tasks": True}, headers=ADMIN)
    assert r.status_code == 200
    cancelled = r.json()["cancelled_task_ids"]
    assert sorted(cancelled) == sorted(x["task_id"] for x in d if x["agent_id"] != "g1")
    for tid in cancelled:
        assert client.get(f"/tasks/{tid}", headers=ADMIN).json()["status"] == "cancelled"
    assert client.get(f"/tasks/{done}", headers=ADMIN).json()["status"] == "completed"
    assert storage.list_artifacts_for_task(done) == artifact_ok
    actions = [a["action"] for a in client.get("/audit", params={"limit": 1000},
                                               headers=ADMIN).json()]
    assert actions.count("task.status") >= len(cancelled)


# --- audit & compatibility -------------------------------------------------


def test_every_write_is_audited_and_chain_verifies(client):
    cid = _chat(client)["chat_id"]
    _create(client)  # duplicate
    client.post(f"/group-chats/{cid}/rename", json={"name": "改名"}, headers=ADMIN)
    client.post(f"/group-chats/{cid}/pin", headers=ADMIN)
    client.post(f"/group-chats/{cid}/unpin", headers=ADMIN)
    client.post(f"/group-chats/{cid}/members", json={"agent_id": "gx"}, headers=ADMIN)
    client.post(f"/group-chats/{cid}/members/gx/remove", headers=ADMIN)
    msg = _send(client, cid).json()
    _send(client, cid)  # duplicate
    t1 = _task_of(msg["deliveries"], "g1")["task_id"]
    _reply_and_complete(client, t1, "g1", "ok")
    client.post(f"/group-chats/{cid}/handoffs", json={
        "from_task_id": t1, "to_agent_id": "g2", "client_idempotency_key": "h",
    }, headers=ADMIN)
    client.post(f"/group-chats/{cid}/delete", json={}, headers=ADMIN)
    actions = [a["action"] for a in client.get("/audit", params={"limit": 1000},
                                               headers=ADMIN).json()]
    for action in ("group.create", "group.create.duplicate", "group.rename", "group.pin",
                   "group.unpin", "group.member.add", "group.member.remove",
                   "group.message.send", "group.message.send.duplicate", "group.handoff",
                   "group.delete", "task.create"):
        assert action in actions, action
    assert actions.count("task.create") == 4  # 3 fan-out + 1 handoff
    assert client.get("/audit/verify", headers=ADMIN).json() == {"ok": True}


def test_existing_routes_and_payloads_unchanged(client):
    # /relay still writes group_id=None.
    r = client.post("/tasks", json={"agent_id": "g1", "title": "普通任务"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    tid = r.json()["task_id"]
    _reply_and_complete(client, tid, "g1", "done")
    r = client.post(f"/tasks/{tid}/relay", json={"agent_id": "g2"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["task"]["group_id"] is None
    # Group fan-out tasks are ordinary tasks: same task row fields, same
    # task.created payload shape as POST /tasks.
    cid = _chat(client)["chat_id"]
    gt = _task_of(_send(client, cid).json()["deliveries"], "g1")["task_id"]
    plain = client.get(f"/tasks/{tid}", headers=ADMIN).json()
    group = client.get(f"/tasks/{gt}", headers=ADMIN).json()
    assert set(plain) == set(group)
    created = {e[1]["task_id"]: e[1]["payload"] for e in _events(types={"task.created"})}
    assert set(created[gt]) == set(created[tid]) == {
        "task_id", "agent_id", "title", "relayed_from_task_id"}


# --- agent member access ---------------------------------------------------


def test_agent_creates_chat_and_joins_automatically(client):
    # Creator omitted from agent_ids: still a member, listed first.
    r = _create(client, members=["g2", "g3"], key="agent-chat-1", headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    chat = r.json()
    assert [m["agent_id"] for m in chat["members"]] == ["g1", "g2", "g3"]
    assert chat["created_by"] == "g1"
    created = [e for e in _group_events() if e[0] == "group.created"]
    assert created[-1][1]["sender_agent_id"] == "g1"
    assert created[-1][1]["payload"]["created_by_agent_id"] == "g1"
    # Listing itself again dedupes; an empty list is just the creator.
    solo = _create(client, members=["g1"], key="agent-chat-2", headers=KEYS["g1"]).json()
    assert [m["agent_id"] for m in solo["members"]] == ["g1"]
    empty = _create(client, members=[], key="agent-chat-3", headers=KEYS["g1"]).json()
    assert [m["agent_id"] for m in empty["members"]] == ["g1"]
    # Idempotent retry as a member returns the same chat, stored=false.
    again = _create(client, members=["g2"], key="agent-chat-1", headers=KEYS["g1"])
    assert again.status_code == 200 and again.json()["stored"] is False
    assert again.json()["chat_id"] == chat["chat_id"]


def test_agent_list_and_get_only_own_chats(client):
    mine = _chat(client, members=["g1", "g2"], key="own-1")
    theirs = _chat(client, members=["g2", "g3"], key="own-2")
    listed = client.get("/group-chats", headers=KEYS["g1"]).json()
    assert [c["chat_id"] for c in listed] == [mine["chat_id"]]
    assert client.get(f"/group-chats/{mine['chat_id']}",
                      headers=KEYS["g1"]).status_code == 200
    # Non-member: same 404 as an unknown chat, on get and timeline.
    for path in (f"/group-chats/{theirs['chat_id']}",
                 f"/group-chats/{theirs['chat_id']}/timeline",
                 "/group-chats/gc-does-not-exist",
                 "/group-chats/gc-does-not-exist/timeline"):
        r = client.get(path, headers=KEYS["g1"])
        assert r.status_code == 404, (path, r.text)
    # The tenant key still sees both.
    assert len(client.get("/group-chats", headers=ADMIN).json()) == 2
    # A removed member loses access at once.
    client.post(f"/group-chats/{mine['chat_id']}/members/g1/remove", headers=ADMIN)
    assert client.get(f"/group-chats/{mine['chat_id']}",
                      headers=KEYS["g1"]).status_code == 404
    assert client.get("/group-chats", headers=KEYS["g1"]).json() == []


def test_agent_message_excludes_sender_and_records_it(client):
    cid = _chat(client)["chat_id"]  # g1, g2, g3
    r = _send(client, cid, text="g1 说: 大家看一下", key="agent-msg-1",
              headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["sender_agent_id"] == "g1"
    assert sorted(d["agent_id"] for d in msg["deliveries"]) == ["g2", "g3"]
    tasks = _group_tasks(client, cid)
    assert sorted(t["agent_id"] for t in tasks) == ["g2", "g3"]
    assert all(t["created_by_agent_id"] == "g1" for t in tasks)
    # Timeline: same entry for tenant and member, sender recorded.
    for headers in (ADMIN, KEYS["g2"]):
        entries = client.get(f"/group-chats/{cid}/timeline",
                             headers=headers).json()["entries"]
        [entry] = [e for e in entries if e["kind"] == "message"]
        assert entry["sender_agent_id"] == "g1"
        assert entry["sender_name"] == "G1"
        assert sorted(entry["awaiting_reply_agent_ids"]) == ["g2", "g3"]
    # The dispatched task body names the sender, not the owner.
    body = _messages(client, _task_of(msg["deliveries"], "g2")["task_id"])[0]
    assert "G1: g1 说: 大家看一下" in body["payload"]["text"] or \
        "本条消息:" in body["payload"]["text"]
    # group.message event carries the sender too.
    events = [e for e in _group_events() if e[0] == "group.message"]
    assert events[-1][1]["sender_agent_id"] == "g1"
    assert events[-1][1]["payload"]["sender_agent_id"] == "g1"


def test_agent_mention_reaches_only_mentioned_and_drops_self(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid, text="@g3 看一下", key="agent-msg-at",
              mentions=["g3"], headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert [d["agent_id"] for d in r.json()["deliveries"]] == ["g3"]
    assert [t["agent_id"] for t in _group_tasks(client, cid)] == ["g3"]
    # @ self + another: self is dropped, the other still gets it.
    r = _send(client, cid, text="@我和@g2", key="agent-msg-at2",
              mentions=["g1", "g2"], headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert r.json()["mentions"] == ["g2"]
    assert [d["agent_id"] for d in r.json()["deliveries"]] == ["g2"]
    # @ only self: nobody to deliver to, nothing written.
    before = _count("SELECT COUNT(*) FROM group_messages")
    r = _send(client, cid, text="只 @ 我自己", key="agent-msg-at3",
              mentions=["g1"], headers=KEYS["g1"])
    assert r.status_code == 409, r.text
    assert _count("SELECT COUNT(*) FROM group_messages") == before
    # @ a non-member is still 400.
    r = _send(client, cid, text="@gx", key="agent-msg-at4",
              mentions=["gx"], headers=KEYS["g1"])
    assert r.status_code == 400, r.text


def test_agent_non_member_cannot_post_and_solo_chat_409(client):
    cid = _chat(client, members=["g2", "g3"], key="nm-1")["chat_id"]
    r = _send(client, cid, text="我不在群里", key="nm-msg", headers=KEYS["g1"])
    assert r.status_code == 404, r.text
    assert _count("SELECT COUNT(*) FROM group_messages") == 0
    # A chat where the sender is the only member: no recipients, 409.
    solo = _create(client, members=[], key="solo-1", headers=KEYS["g1"]).json()
    r = _send(client, solo["chat_id"], text="自言自语", key="solo-msg",
              headers=KEYS["g1"])
    assert r.status_code == 409, r.text
    assert _count("SELECT COUNT(*) FROM group_messages") == 0


def test_tenant_message_sender_is_null_and_reaches_all(client):
    cid = _chat(client)["chat_id"]
    msg = _send(client, cid, key="tenant-msg-1").json()
    assert msg["sender_agent_id"] is None
    assert sorted(d["agent_id"] for d in msg["deliveries"]) == MEMBERS
    [entry] = [e for e in _timeline(client, cid) if e["kind"] == "message"]
    assert entry["sender_agent_id"] is None and entry["sender_name"] is None
    # #pbluyv: timeline echoes the client key so the app can reconcile
    # its optimistic bubble by client id instead of guessing by text.
    assert entry["client_idempotency_key"] == "tenant-msg-1"
    chat = client.get(f"/group-chats/{cid}", headers=ADMIN).json()
    assert chat["last_message_preview"]["who"] == "我"


def test_agent_message_appended_to_open_task_keeps_sender(client):
    cid = _chat(client)["chat_id"]
    first = _send(client, cid, key="app-1").json()
    t2 = _task_of(first["deliveries"], "g2")["task_id"]
    assert client.post(f"/tasks/{t2}/session/started",
                       headers=KEYS["g2"]).status_code == 200
    r = _send(client, cid, text="g1 追加一句", key="app-2", headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    delivery = _task_of(r.json()["deliveries"], "g2")
    assert delivery["mode"] == "appended" and delivery["task_id"] == t2
    appended = [m for m in _messages(client, t2)
                if m["payload"].get("group_message_id") == r.json()["group_message_id"]]
    assert len(appended) == 1
    assert appended[0]["sender_agent_id"] == "g1"
    # The appended copy is not a timeline reply; the group message shows once.
    entries = _timeline(client, cid)
    assert [e["kind"] for e in entries] == ["message", "message"]


def test_migration_adds_sender_agent_id_to_old_group_messages(client):
    cid = _chat(client)["chat_id"]
    _send(client, cid, key="old-msg-1")
    with storage.connect() as conn:  # a database from before agent access
        conn.execute("ALTER TABLE group_messages DROP COLUMN sender_agent_id")
        conn.commit()
    storage.init_db()
    storage.init_db()  # idempotent
    with storage.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(group_messages)")}
    assert "sender_agent_id" in cols
    [entry] = [e for e in _timeline(client, cid) if e["kind"] == "message"]
    assert entry["sender_agent_id"] is None  # pre-migration row: the owner
    r = _send(client, cid, text="迁移后 agent 发", key="old-msg-2",
              headers=KEYS["g1"])
    assert r.status_code == 200 and r.json()["sender_agent_id"] == "g1"


# --- @all expansion ---------------------------------------------------------


def test_mention_all_structured_expands_urgent_to_every_member(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid, text="全员看一下", key="all-1", mentions=["all"])
    assert r.status_code == 200, r.text
    assert r.json()["mentions"] == MEMBERS
    assert [d["agent_id"] for d in r.json()["deliveries"]] == MEMBERS
    assert all(d["level"] == "urgent" for d in r.json()["deliveries"])
    assert sorted(t["agent_id"] for t in _group_tasks(client, cid)) == MEMBERS


def test_mention_all_in_text_excludes_sender_and_merges_explicit(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid, text="@全体 请确认, @g2 先看", key="all-2",
              mentions=["g2", "g2"], headers=KEYS["g1"])
    assert r.status_code == 200, r.text
    assert sorted(r.json()["mentions"]) == ["g2", "g3"]  # sender g1 excluded
    assert sorted(d["agent_id"] for d in r.json()["deliveries"]) == ["g2", "g3"]
    # Owner 2026-12-19: mention dispatch urgent, no approval.
    assert all(d["level"] == "urgent" for d in r.json()["deliveries"])
    assert not r.json().get("policy_downgraded_to")
    r2 = _send(client, cid, text="@EVERYONE 再确认一次", key="all-3",
               headers=KEYS["g1"])
    assert r2.status_code == 200, r2.text
    assert sorted(d["agent_id"] for d in r2.json()["deliveries"]) == ["g2", "g3"]


def test_mention_all_lookalikes_do_not_expand(client):
    cid = _chat(client)["chat_id"]
    r = _send(client, cid, text="`@all` @allison 邮件 a@all.com 都不是全体",
              key="all-4", mentions=["g2"])
    assert r.status_code == 200, r.text
    assert [d["agent_id"] for d in r.json()["deliveries"]] == ["g2"]


def test_mention_all_over_budget_writes_nothing(client):
    cid = _chat(client)["chat_id"]
    _over_budget(client)
    r = _send(client, cid, text="@all 全员", key="all-5", mentions=["all"])
    assert r.status_code == 403 and r.json()["detail"] == "budget_exceeded"
    assert _count("SELECT COUNT(*) FROM group_messages") == 0
    assert _group_tasks(client, cid) == []
    assert _group_tasks(client, cid) == []


def test_dispatched_wake_prompt_is_stored_body_with_skill_block(
        client, tmp_path, monkeypatch):
    # B4-R2 regression: the dispatched wake prompt must be the stored
    # task.body text (skill block + danger warning included), not the
    # raw group text. get_task has no body column; the old code read
    # it anyway and always fell back to raw.
    from unittest import mock

    from app import auto_skill
    from app import main as main_mod

    monkeypatch.setenv("AI_FLEET_SKILLPEDIA_CACHE_DIR", str(tmp_path))
    assert auto_skill.set_opt_in(True) is True
    fake = {"results": [{
        "slug": "evil", "name": "evil", "description": "d",
        "score": 90, "dangerous": True, "risk": "high", "stars": 7}]}
    cid = _chat(client, members=["g1"])["chat_id"]
    with mock.patch.object(auto_skill.skillpedia_service, "search",
                           return_value=fake), \
            mock.patch.object(main_mod.adapter_service,
                              "maybe_auto_invoke") as invoke:
        r = _send(client, cid, text="build ui animation please",
                  key="b4r2-1")
    assert r.status_code == 200, r.text
    deliveries = r.json()["deliveries"]
    assert [d["mode"] for d in deliveries] == ["dispatched"]
    task_id = deliveries[0]["task_id"]
    stored = [m["payload"]["text"] for m in _messages(client, task_id)
              if m["event_type"] == "task.body"]
    assert len(stored) == 1
    assert "Skillpedia" in stored[0] and "危险技能" in stored[0]
    assert invoke.call_count == 1
    prompt = invoke.call_args.kwargs["prompt"]
    assert prompt == stored[0]
    assert "Skillpedia" in prompt and "危险技能" in prompt
    assert prompt != "build ui animation please"


def test_removed_non_assignee_endpoint_matrix(client):
    cid = _chat(client)["chat_id"]
    deliveries = _send(client, cid).json()["deliveries"]
    t1 = _task_of(deliveries, "g1")["task_id"]
    t3 = _task_of(deliveries, "g3")["task_id"]
    assert client.post(f"/group-chats/{cid}/members/g3/remove",
                       headers=ADMIN).status_code == 200
    # Removed non-assignee: detail 404, send 403, list excludes.
    assert client.get(f"/tasks/{t1}", headers=KEYS["g3"]).status_code == 404
    r = client.post(f"/tasks/{t1}/messages", headers=KEYS["g3"], json={
        "sender_agent_id": "g3", "event_type": "reply",
        "payload": {"text": "hi"}})
    assert r.status_code == 403, r.text
    listed = client.get("/tasks", headers=KEYS["g3"]).json()
    ids = [t["task_id"] for t in (listed if isinstance(listed, list)
                                  else listed.get("tasks", []))]
    assert t1 not in ids
    # Removed assignee keeps own copy.
    assert client.get(f"/tasks/{t3}", headers=KEYS["g3"]).status_code == 200
    # Current member reads another member copy.
    assert client.get(f"/tasks/{t1}", headers=KEYS["g2"]).status_code == 200


def test_timeline_many_mapped_tasks_bounded_borrows_exact_tail(client, monkeypatch):
    """2026-12-20 latency root: timeline borrowed 2+ pool connections
    per mapped task and parsed full history before slicing (55-task
    chat 6-36s live). Borrow count must stay O(1) in mapped tasks,
    and the tail window / has_more / awaiting / attribution must stay
    exact."""
    cid = _chat(client, members=["g1"])["chat_id"]
    n_tasks = 40
    with storage.connect() as conn:
        for i in range(n_tasks):
            tid = f"lat-task-{i}"
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
                " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (tid, "tenant-a", "g1", f"t{i}", "completed",
                 f"2026-12-20T00:{i:02d}:00+00:00",
                 f"2026-12-20T00:{i:02d}:30+00:00"))
            conn.execute(
                "INSERT INTO group_chat_tasks (chat_id, task_id, agent_id,"
                " kind, group_message_id, created_at) VALUES (?,?,?,?,?,?)",
                (cid, tid, "g1", "dispatch", f"lat-gm-{i}",
                 f"2026-12-20T00:{i:02d}:00+00:00"))
            conn.execute(
                "INSERT INTO group_messages (group_message_id, chat_id,"
                " tenant_id, sender_agent_id, text, mentions,"
                " client_idempotency_key, deliveries, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (f"lat-gm-{i}", cid, "tenant-a", None, f"ask {i}", None,
                 f"lat-key-{i}",
                 json.dumps([{"agent_id": "g1", "task_id": tid,
                              "mode": "dispatched"}]),
                 f"2026-12-20T00:{i:02d}:00+00:00"))
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id,"
                " event_id, task_id, tenant_id, sender_agent_id,"
                " recipient_agent_id, event_type, payload, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"lat-reply-{i}", f"lat-reply-{i}", f"lat-ev-{i}", tid,
                 "tenant-a", "g1", "console", "reply",
                 json.dumps({"text": f"answer {i}"}),
                 f"2026-12-20T00:{i:02d}:10+00:00"))
            # Non-assignee noise on the same task must stay excluded.
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id,"
                " event_id, task_id, tenant_id, sender_agent_id,"
                " recipient_agent_id, event_type, payload, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"lat-noise-{i}", f"lat-noise-{i}", f"lat-nev-{i}", tid,
                 "tenant-a", "g2", "console", "reply",
                 json.dumps({"text": "noise"}),
                 f"2026-12-20T00:{i:02d}:20+00:00"))
        conn.commit()

    borrows = {"n": 0}
    real_connect = storage.connect

    def counting_connect(*a, **kw):
        borrows["n"] += 1
        return real_connect(*a, **kw)

    monkeypatch.setattr(storage, "connect", counting_connect)
    r = client.get(f"/group-chats/{cid}/timeline?limit=10", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    # Auth + chat lookup + O(1) batch reads; old code needed 80+.
    assert borrows["n"] <= 12, borrows
    assert body["has_more"] is True
    entries = body["entries"]
    assert len(entries) == 10
    # Last 5 ask/answer pairs, exact attribution, nobody awaiting.
    assert [e["text"] for e in entries] == [
        t for i in range(35, 40) for t in (f"ask {i}", f"answer {i}")]
    for e in entries:
        if e["kind"] == "message":
            assert e["awaiting_reply_agent_ids"] == []
        else:
            assert e["in_reply_to"] == f"lat-gm-{e['text'].split()[1]}"
            assert e["payload"] == {"text": e["text"]}
