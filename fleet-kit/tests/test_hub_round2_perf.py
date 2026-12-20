import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from app import storage
from app import group_chats as gc
from app.identity.keyhash import hash_key_map


def _ts(minute):
    return f"2024-01-01T00:{minute:02d}:00+00:00"


def _h(value, kind):
    for arg in ({kind: value}, value, [value], (value, kind)):
        try:
            res = hash_key_map(arg)
        except Exception:
            continue
        if isinstance(res, dict):
            if kind in res:
                return res[kind]
            if value in res:
                return res[value]
        if isinstance(res, str):
            return res
        if isinstance(res, (list, tuple)) and res:
            return res[0]
    return value


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "fleet.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS",
                       json.dumps(hash_key_map({"key-a": "tenant-a"})))
    monkeypatch.setenv("AI_FLEET_AGENT_API_KEYS", json.dumps(hash_key_map({})))
    import app.config as config
    config.DATABASE_PATH = str(db_path)
    storage.init_db()
    gc._list_cache.clear()
    gc._list_cache_gen.clear()
    yield db_path


def _list_fresh(tenant_id, agent_id=None):
    # Direct-SQL seeding bypasses storage write hooks; drop the list
    # cache so each assertion reads the seeded state (production
    # writes invalidate via hooks, covered in test_group_list_cache).
    gc._invalidate_list_cache(tenant_id)
    return gc.list_chats(tenant_id, agent_id)


def _conn():
    return storage.connect()


def _commit_close(conn):
    conn.commit()
    conn.close()


def _seed_agent(conn, agent_id, tenant_id, name, product="Muse", status="active", at=None):
    at = at or _ts(0)
    conn.execute(
        "INSERT INTO agents(agent_id, tenant_id, name, product, status, endpoint, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (agent_id, tenant_id, name, product, status, "", at),
    )


def _seed_chat(conn, chat_id, tenant_id, name, *, created_by=None, pinned_at=None,
               status="active", created_at=None, updated_at=None):
    created_at = created_at or _ts(0)
    updated_at = updated_at or created_at
    conn.execute(
        "INSERT INTO group_chats(chat_id, tenant_id, name, status, pinned_at, created_by, "
        "client_idempotency_key, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (chat_id, tenant_id, name, status, pinned_at, created_by, f"idem-{chat_id}",
         created_at, updated_at),
    )


def _seed_member(conn, chat_id, agent_id, status="active", added_at=None, removed_at=None):
    added_at = added_at or _ts(0)
    conn.execute(
        "INSERT INTO group_chat_members(chat_id, agent_id, status, added_at, removed_at) "
        "VALUES (?,?,?,?,?)",
        (chat_id, agent_id, status, added_at, removed_at),
    )


def _seed_group_message(conn, msg_id, chat_id, tenant_id, sender, text, at):
    conn.execute(
        "INSERT INTO group_messages(group_message_id, chat_id, tenant_id, sender_agent_id, "
        "text, mentions, client_idempotency_key, deliveries, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (msg_id, chat_id, tenant_id, sender, text, json.dumps([]), f"idem-{msg_id}",
         json.dumps([]), at),
    )


def _seed_task(conn, task_id, tenant_id, agent_id, status, created_at, updated_at=None):
    updated_at = updated_at or created_at
    conn.execute(
        "INSERT INTO tasks(task_id, tenant_id, agent_id, title, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (task_id, tenant_id, agent_id, task_id, status, created_at, updated_at),
    )


def _seed_chat_task(conn, chat_id, task_id, agent_id, kind="task", group_message_id=None, at=None):
    at = at or _ts(0)
    conn.execute(
        "INSERT INTO group_chat_tasks(chat_id, task_id, agent_id, kind, group_message_id, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (chat_id, task_id, agent_id, kind, group_message_id, at),
    )


def _seed_message(conn, message_id, task_id, sender, recipient, event_type, payload, at):
    conn.execute(
        "INSERT INTO messages(idempotency_key, message_id, event_id, task_id, tenant_id, "
        "sender_agent_id, recipient_agent_id, event_type, payload, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (message_id, message_id, message_id, task_id, "tenant-a", sender,
         recipient, event_type, json.dumps(payload), at),
    )


def _task_id(row):
    try:
        return row["task_id"]
    except Exception:
        if isinstance(row, dict):
            return row.get("task_id")
        return getattr(row, "task_id", None)


def _preview_kind(view):
    for key in ("preview_kind", "last_entry_kind"):
        if key in view:
            return view[key]
    for key in ("preview", "last_entry", "latest_entry"):
        val = view.get(key)
        if isinstance(val, dict) and "kind" in val:
            return val["kind"]
    return None


def _pinned(view):
    if "pinned" in view:
        return bool(view["pinned"])
    return view.get("pinned_at") is not None


def _last_activity(view):
    for key in ("last_activity", "last_activity_at", "updated_at", "created_at"):
        if key in view and view[key] is not None:
            return view[key]
    for key in ("preview", "last_entry", "latest_entry"):
        val = view.get(key)
        if isinstance(val, dict):
            for ts_key in ("created_at", "at", "timestamp"):
                if val.get(ts_key) is not None:
                    return val[ts_key]
    return ""


def _expected_order(views):
    def la_key(view):
        val = _last_activity(view)
        if isinstance(val, (int, float)):
            return val
        return str(val or "")

    ordered = sorted(views, key=la_key, reverse=True)
    return sorted(ordered, key=lambda v: 0 if _pinned(v) else 1)


def test_list_chats_batch_matches_chat_view(fresh_db):
    conn = _conn()
    tenant = _h("tenant-a", "tenant")
    g1 = _h("g1", "agent")
    g2 = _h("g2", "agent")
    gx = _h("gx", "agent")
    try:
        _seed_agent(conn, g1, tenant, "Alpha", "Muse", "active", _ts(0))
        _seed_agent(conn, g2, tenant, "Beta", "Muse", "active", _ts(0))
        _seed_agent(conn, gx, tenant, "Gamma", "Muse", "removed", _ts(0))

        _seed_chat(conn, "c1", tenant, "Chat One", created_by=g1, pinned_at=_ts(0), created_at=_ts(0))
        _seed_member(conn, "c1", g1, "member", _ts(1))
        _seed_member(conn, "c1", g2, "member", _ts(1))
        _seed_member(conn, "c1", gx, "removed", _ts(1), _ts(2))
        _seed_task(conn, "t1", tenant, g1, "working", _ts(1), _ts(1))
        _seed_task(conn, "t2", tenant, g2, "failed", _ts(2), _ts(3))
        _seed_group_message(conn, "m1", "c1", tenant, g1, "Owner text", _ts(2))
        _seed_chat_task(conn, "c1", "t1", g1, "task", "m1", _ts(2))
        _seed_chat_task(conn, "c1", "t2", g2, "task", None, _ts(2))
        _seed_message(conn, "r1", "t1", g1, g2, "reply", {"text": "reply"}, _ts(10))

        _seed_chat(conn, "c2", tenant, "Chat Two", created_by=g2, created_at=_ts(1))
        _seed_member(conn, "c2", g2, "member", _ts(1))
        _seed_task(conn, "t3", tenant, g2, "cancelled", _ts(1), _ts(8))
        _seed_chat_task(conn, "c2", "t3", g2, "task", None, _ts(1))
        _seed_message(conn, "s3", "t3", g1, g2, "system", {"status": "cancelled"}, _ts(8))

        _seed_chat(conn, "c3", tenant, "Empty", created_by=g1, created_at=_ts(2))
        _seed_chat(conn, "c4", tenant, "Owner Only", created_by=g1, created_at=_ts(3))
        _seed_member(conn, "c4", g1, "member", _ts(3))
        _seed_group_message(conn, "m4", "c4", tenant, g1, "Only owner", _ts(6))
    finally:
        _commit_close(conn)

    views = [gc.chat_view(c) for c in storage.list_group_chats("tenant-a")]
    expected = _expected_order(views)
    actual = _list_fresh("tenant-a")
    assert actual == expected

    filtered = _list_fresh("tenant-a", agent_id="g2")
    assert {v["chat_id"] for v in filtered} == {"c1", "c2"}


def test_list_chats_query_count_bounded(fresh_db, monkeypatch):
    conn = _conn()
    tenant = _h("tenant-a", "tenant")
    agents = [_h(f"a{i}", "agent") for i in range(3)]
    try:
        for i, agent in enumerate(agents):
            _seed_agent(conn, agent, tenant, f"Agent {i}", "Muse", "active", _ts(0))
        for i in range(12):
            cid = f"c{i}"
            _seed_chat(conn, cid, tenant, f"Chat {i}", created_by=agents[0], created_at=_ts(i))
            for agent in agents:
                _seed_member(conn, cid, agent, "member", _ts(i))
            for j in range(2):
                tid = f"t{i}_{j}"
                _seed_task(conn, tid, tenant, agents[j], "working", _ts(i), _ts(i))
                _seed_chat_task(conn, cid, tid, agents[j], "task", None, _ts(i))
            _seed_group_message(conn, f"m{i}", cid, tenant, agents[0], f"msg {i}", _ts(i))
    finally:
        _commit_close(conn)

    def boom(*args, **kwargs):
        raise AssertionError("per-chat helper called")

    for name in ("list_group_chat_members", "get_agent", "get_task", "list_group_messages"):
        monkeypatch.setattr(storage, name, boom, raising=False)

    assert len(_list_fresh("tenant-a")) == 12


def test_list_tasks_limit_recent_asc(fresh_db):
    conn = _conn()
    tenant = _h("tenant-a", "tenant")
    agent = _h("g1", "agent")
    try:
        _seed_agent(conn, agent, tenant, "Alpha", "Muse", "active", _ts(0))
        for i in range(10):
            _seed_task(conn, f"t{i}", tenant, agent, "working", _ts(i), _ts(i))
    finally:
        _commit_close(conn)

    assert [_task_id(r) for r in storage.list_tasks("tenant-a")] == [f"t{i}" for i in range(10)]
    assert [_task_id(r) for r in storage.list_tasks("tenant-a", limit=3)] == ["t7", "t8", "t9"]
    assert [_task_id(r) for r in storage.list_tasks("tenant-a", limit=1)] == ["t9"]
    assert len(storage.list_tasks("tenant-a", limit=None)) == 10
    assert len(storage.list_tasks("tenant-a", limit=5000)) == 10


def test_last_entry_tie_breaks(fresh_db):
    conn = _conn()
    tenant = _h("tenant-a", "tenant")
def _r2_get_preview(view):
    for k in ("last_message_preview", "preview", "last_preview", "last", "last_message", "latest", "last_entry"):
        if k in view:
            return view[k]
    for k in ("timeline", "entries", "events", "messages"):
        if k in view and isinstance(view[k], list) and view[k]:
            return view[k][-1]
    return None


def _r2_text(view):
    p = _r2_get_preview(view)
    if isinstance(p, dict):
        cands = [p]
        if isinstance(p.get("payload"), dict):
            cands.append(p["payload"])
        for c in cands:
            for k in ("text", "body", "content", "message"):
                if k in c:
                    return c[k]
    elif isinstance(p, str):
        return p
    for k in ("preview_text", "last_text", "last_message_text"):
        if k in view and isinstance(view[k], str):
            return view[k]
    raise AssertionError(f"cannot extract text from {view!r}")


def _r2_field(view, *names):
    p = _r2_get_preview(view)
    candidates = []
    if isinstance(p, dict):
        candidates.append(p)
        if isinstance(p.get("payload"), dict):
            candidates.append(p["payload"])
    for k in ("last_system", "system", "last_status_entry", "status_entry"):
        if isinstance(view.get(k), dict):
            candidates.append(view[k])
    candidates.append(view)
    for c in candidates:
        for n in names:
            if n in c:
                return c[n]
    raise AssertionError(f"cannot extract {names} from {view!r}")


def _r2_find(rows, cid):
    for r in rows:
        for k in ("chat_id", "id"):
            try:
                if r[k] == cid:
                    return r
            except (KeyError, IndexError, TypeError):
                pass
    raise AssertionError(f"chat {cid} not found")


def test_tie_mapping_order_permutations():
    import itertools
    ctr = itertools.count(1)
    agent_ids = ["a0", "a1", "a2"]
    conn = _conn()
    for aid in agent_ids:
        _seed_agent(conn, aid, "tenant-a", f"agent {aid}")
    _commit_close(conn)

    for n in (2, 3):
        agents = agent_ids[:n]
        for map_order in itertools.permutations(range(n)):
            for reply_order in itertools.permutations(range(n)):
                cid = f"tie-chat-{next(ctr)}"
                conn = _conn()
                _seed_chat(conn, cid, "tenant-a", f"chat {cid}", created_by="a0")
                tids = []
                for i in range(n):
                    tid = f"tie-task-{next(ctr)}"
                    tids.append(tid)
                    _seed_task(conn, tid, "tenant-a", agents[i], "working", _ts(5))
                for i in map_order:
                    _seed_chat_task(conn, cid, tids[i], agents[i], kind="task", at=_ts(10))
                for i in reply_order:
                    _seed_message(conn, f"tie-msg-{next(ctr)}", tids[i], agents[i],
                                  "user", "reply", {"text": f"reply {i}"}, _ts(30))
                _commit_close(conn)

                rows = _list_fresh("tenant-a")
                entry = _r2_find(rows, cid)
                chat_rows = storage.list_group_chats("tenant-a")
                row = _r2_find(chat_rows, cid)
                view = gc.chat_view(row)
                assert entry == view
                winner = map_order[-1]
                assert _r2_text(view) == f"reply {winner}"

    for n in (2, 3):
        agents = agent_ids[:n]
        for map_order in itertools.permutations(range(n)):
            for task_order in itertools.permutations(range(n)):
                cid = f"sys-chat-{next(ctr)}"
                conn = _conn()
                _seed_chat(conn, cid, "tenant-a", f"chat {cid}", created_by="a0")
                tids = {}
                for i in task_order:
                    tid = f"sys-task-{next(ctr)}"
                    tids[i] = tid
                    status = "failed" if i % 2 == 0 else "cancelled"
                    _seed_task(conn, tid, "tenant-a", agents[i], status, _ts(5), _ts(40))
                for i in map_order:
                    _seed_chat_task(conn, cid, tids[i], agents[i], kind="task", at=_ts(10))
                _commit_close(conn)

                rows = _list_fresh("tenant-a")
                entry = _r2_find(rows, cid)
                chat_rows = storage.list_group_chats("tenant-a")
                row = _r2_find(chat_rows, cid)
                view = gc.chat_view(row)
                assert entry == view
                winner = map_order[-1]
                exp_status = "failed" if winner % 2 == 0 else "cancelled"
                preview = view["last_message_preview"]
                assert preview["kind"] == "system"
                assert preview["who"] == f"agent {agents[winner]}"
                assert preview["text"] == ("任务失败" if exp_status == "failed" else "任务已取消")


def test_payload_shape_matrix():
    import itertools
    ctr = itertools.count(1)
    S = chr(0xD800)
    variants = [
        ("scalar_string", '"hello"'),
        ("number", "42"),
        ("bool", "true"),
        ("null", "null"),
        ("list", "[1, 2, 3]"),
        ("unparseable", "not json at all"),
        ("empty", ""),
        ("deep_list", "[" * 50 + "]" * 50),
        ("deep_dict", '{"a":' * 50 + "1" + "}" * 50),
        ("nan_dict", '{"text": NaN}'),
        ("huge_number", '{"text": 1e999}'),
        ("infinity", '{"text": Infinity}'),
        ("surrogate_head_actual", '{"text": "' + S + 'abc"}'),
        ("surrogate_tail_actual", '{"text": "abc' + S + '"}'),
        ("scalar_surrogate_actual", '"' + S + '"'),
        ("list_surrogate_actual", '["' + S + '"]'),
        ("surrogate_head_escape", '{"text": "\\ud800abc"}'),
        ("surrogate_tail_escape", '{"text": "abc\\ud800"}'),
        ("scalar_surrogate_escape", '"\\ud800"'),
        ("list_surrogate_escape", '["\\ud800"]'),
        ("blob_valid", b'{"text": "blob valid"}'),
        ("blob_invalid", b'\xff\xfe\xfd'),
        ("normal_dict", '{"text": "normal"}'),
        ("emoji_surrogate_pair", '{"text": "\\ud83d\\ude00"}'),
    ]

    conn = _conn()
    _seed_agent(conn, "agent-p", "tenant-a", "agent p")
    _commit_close(conn)

    chat_ids = []
    for name, payload in variants:
        cid = f"pay-chat-{name}-{next(ctr)}"
        tid = f"pay-task-{next(ctr)}"
        mid = f"pay-msg-{next(ctr)}"
        eid = f"pay-evt-{next(ctr)}"
        iid = f"pay-idem-{next(ctr)}"
        chat_ids.append(cid)
        conn = _conn()
        _seed_chat(conn, cid, "tenant-a", f"chat {name}", created_by="agent-p")
        _seed_task(conn, tid, "tenant-a", "agent-p", "working", _ts(5))
        _seed_chat_task(conn, cid, tid, "agent-p", kind="task", at=_ts(10))
        conn.execute(
            "INSERT INTO messages (idempotency_key, message_id, event_id, task_id, tenant_id, "
            "sender_agent_id, recipient_agent_id, event_type, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (iid, mid, eid, tid, "tenant-a", "agent-p", "user", "reply", payload, _ts(30)),
        )
        _commit_close(conn)

    rows = _list_fresh("tenant-a")
    chat_rows = storage.list_group_chats("tenant-a")
    for cid in chat_ids:
        entry = _r2_find(rows, cid)
        row = _r2_find(chat_rows, cid)
        view = gc.chat_view(row)
        assert entry == view
        json.dumps(entry, ensure_ascii=False).encode("utf-8")


def test_list_tasks_key_shape():
    import itertools
    ctr = itertools.count(1)
    conn = _conn()
    _seed_agent(conn, "agent-p", "tenant-a", "agent p")
    _seed_agent(conn, "agent-x", "tenant-a", "agent x")
    tids = []
    for i in range(5):
        tid = f"lt-task-{next(ctr)}"
        tids.append(tid)
        _seed_task(conn, tid, "tenant-a", "agent-p", "working", _ts(i + 1))
    _seed_message(conn, f"lt-msg-{next(ctr)}", tids[2], "agent-x", "agent-p", "reply",
                  {"text": "hi"}, _ts(20))
    _commit_close(conn)

    base = storage.list_tasks("tenant-a")
    assert len(base) == 5
    keys = set(base[0].keys())
    assert "_rowid" not in keys
    for r in base:
        assert "_rowid" not in r.keys()
        assert set(r.keys()) == keys

    limited = storage.list_tasks("tenant-a", limit=2)
    assert len(limited) == 2
    for r in limited:
        assert "_rowid" not in r.keys()
        assert set(r.keys()) == keys

    unlimited = storage.list_tasks("tenant-a", limit=None)
    for r in unlimited:
        assert "_rowid" not in r.keys()
        assert set(r.keys()) == keys

    part = storage.list_tasks("tenant-a", participant_agent_id="agent-x")
    for r in part:
        assert "_rowid" not in r.keys()
        assert set(r.keys()) == keys

    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    for url in ("/tasks", "/tasks?limit=2"):
        resp = client.get(url, headers={"X-API-Key": "key-a"})
        assert resp.status_code == 200, (url, resp.status_code, resp.text)
        data = resp.json()
        if isinstance(data, dict):
            for k in ("tasks", "items", "rows", "data"):
                if k in data and isinstance(data[k], list):
                    data = data[k]
                    break
        assert isinstance(data, list)
        for r in data:
            assert "_rowid" not in r.keys()
            assert set(r.keys()) == keys | {"participant_agent_ids"}
