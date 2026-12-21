"""Lag fix pagination contract (direction v2 B3-B7).

Clause -> test:
- B3 contract fields: tasks/deliveries headers, group/task timeline fields
- B4 limit matrix: missing/1/500/501/0/negative/non-integer -> 422
- B5 messages since: unfiltered 403, dual shape, seq cursor
- B7 health commit: env present/absent
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app import config, main, storage


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "lag-contract.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    main.app.dependency_overrides[main.require_api_key] = lambda: {
        "tenant_id": "t-lag", "agent_id": None}
    main.app.dependency_overrides[main.require_agent_auth] = lambda: {
        "tenant_id": "t-lag", "agent_id": "agent-a"}
    yield
    main.app.dependency_overrides.clear()


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


def _seed_tasks(n=5):
    with storage.connect() as conn:
        for i in range(n):
            conn.execute(
                "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
                " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (f"task-{i}", "t-lag", "agent-a", f"t{i}", "working",
                 f"2026-01-0{i + 1}T00:00:00Z", f"2026-01-0{i + 1}T00:00:00Z"))
        conn.commit()


def test_tasks_contract_headers_and_cursor(client):
    _seed_tasks(5)
    r = client.get("/tasks", params={"limit": 2})
    assert r.status_code == 200
    assert isinstance(r.json(), list) and len(r.json()) == 2
    assert r.headers["x-total-count"] == "5"
    assert r.headers["x-has-more"] == "true"
    cursor = r.headers["x-next-cursor"]
    assert cursor.startswith("v1.")  # opaque composite cursor
    r2 = client.get("/tasks", params={"limit": 2, "before_task_id": cursor})
    assert r2.status_code == 200 and len(r2.json()) == 2
    assert not {t["task_id"] for t in r.json()} & {
        t["task_id"] for t in r2.json()}
    r3 = client.get("/tasks")
    assert len(r3.json()) == 5
    assert r3.headers["x-has-more"] == "false"
    assert r3.headers["x-next-cursor"] == ""


@pytest.mark.parametrize("limit", ["501", "0", "-1", "abc", "1.5"])
def test_tasks_limit_matrix_422(client, limit):
    _seed_tasks(1)
    assert client.get("/tasks", params={"limit": limit}).status_code == 422


@pytest.mark.parametrize("limit", ["1", "500"])
def test_tasks_limit_matrix_ok(client, limit):
    _seed_tasks(1)
    assert client.get("/tasks", params={"limit": limit}).status_code == 200


def test_deliveries_contract_headers(client):
    with storage.connect() as conn:
        for i in range(3):
            conn.execute(
                "INSERT INTO deliveries (delivery_id, tenant_id, task_id,"
                " recipient_agent_id, kind, ref_id, status, last_attempt_at,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"d-{i}", "t-lag", "task-0", "agent-a", "task", f"r-{i}",
                 "pending", "2026-01-01T00:00:00Z",
                 "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
        conn.commit()
    r = client.get("/deliveries/mine", params={"limit": 2})
    assert r.status_code == 200 and len(r.json()) == 2
    assert r.headers["x-total-count"] == "3"
    assert r.headers["x-has-more"] == "true"
    cursor = r.headers["x-next-cursor"]
    r2 = client.get("/deliveries/mine",
                    params={"limit": 2, "before_cursor": cursor})
    assert len(r2.json()) == 1
    assert r2.headers["x-has-more"] == "false"
    for bad in ("501", "0", "-1", "abc"):
        assert client.get(
            "/deliveries/mine", params={"limit": bad}).status_code == 422


def _seed_messages():
    _seed_tasks(1)
    with storage.connect() as conn:
        for i in range(3):
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id, event_id,"
                " task_id, tenant_id, sender_agent_id, recipient_agent_id,"
                " event_type, payload, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"k{i}", f"m{i}", f"e{i}", "task-0", "t-lag", "console",
                 "agent-a", "task.message", "{}", f"2026-01-0{i + 1}T00:00:00Z"))
        conn.commit()


def test_messages_since_dual_shape(client):
    _seed_messages()
    r = client.get("/tasks/task-0/messages")
    assert isinstance(r.json(), list) and len(r.json()) == 3
    seqs = [m["seq"] for m in r.json()]
    r2 = client.get("/tasks/task-0/messages", params={"since": seqs[0]})
    body = r2.json()
    assert [m["message_id"] for m in body["messages"]] == ["m1", "m2"]
    assert body["total"] == 3 and body["next_cursor"] == seqs[-1]
    r3 = client.get("/tasks/task-0/messages", params={"since": 10 ** 9})
    assert r3.json()["messages"] == []
    for bad in ("-1", "abc"):
        assert client.get("/tasks/task-0/messages",
                          params={"since": bad}).status_code == 422


def test_messages_since_403_unfiltered(client):
    _seed_messages()
    main.app.dependency_overrides[main.require_api_key] = lambda: {
        "tenant_id": "t-lag", "agent_id": "outsider"}
    # Even a since past every message must not turn 403 into 200.
    r = client.get("/tasks/task-0/messages", params={"since": 10 ** 9})
    assert r.status_code == 403


def test_health_commit(client, monkeypatch):
    monkeypatch.delenv("OCTOPUS_COMMIT", raising=False)
    assert client.get("/health").json()["commit"] == "unknown"
    monkeypatch.setenv("OCTOPUS_COMMIT", "a" * 40)
    assert client.get("/health").json()["commit"] == "a" * 40


def test_group_timeline_contract(client):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO group_chats (chat_id, tenant_id, name,"
            " client_idempotency_key, created_at, updated_at)"
            " VALUES ('gc1','t-lag','g','k1','2026-01-01','2026-01-01')")
        for i in range(3):
            conn.execute(
                "INSERT INTO group_messages (group_message_id, chat_id,"
                " tenant_id, sender_agent_id, text, mentions, deliveries,"
                " client_idempotency_key, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (f"gm{i}", "gc1", "t-lag", None, f"hi{i}", "[]", "[]", f"ck{i}",
                 f"2026-01-0{i + 1}T00:00:00Z"))
        conn.commit()
    r = client.get("/group-chats/gc1/timeline", params={"limit": 2})
    body = r.json()
    assert body["total"] == 3 and body["total_count"] == 3
    assert body["has_more"] is True and len(body["entries"]) == 2
    r2 = client.get("/group-chats/gc1/timeline", params={
        "limit": 2, "before_entry_id": body["next_cursor"]})
    assert len(r2.json()["entries"]) == 1
    assert r2.json()["has_more"] is False
    assert client.get("/group-chats/gc1/timeline",
                      params={"limit": 501}).status_code == 422


def test_task_timeline_limit_contract(client):
    _seed_tasks(1)
    r = client.get("/tasks/task-0/timeline", params={"limit": 1})
    body = r.json()
    assert "total" in body and "has_more" in body and "next_cursor" in body
    assert len(body["entries"]) <= 1
    assert client.get("/tasks/task-0/timeline",
                      params={"limit": 0}).status_code == 422


def _seed_task(tid, created):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, status,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (tid, "t-lag", "agent-a", tid, "working", created, created))
        conn.commit()


def test_tasks_cursor_variant_matrix(client):
    # 乱序: rowid order != created_at order; ties share created_at.
    _seed_task("A", "2026-01-02T00:00:00Z")
    _seed_task("B", "2026-01-01T00:00:00Z")
    _seed_task("C", "2026-01-03T00:00:00Z")
    _seed_task("D", "2026-01-03T00:00:00Z")  # tie with C
    seen, cursor = [], None
    for _ in range(4):
        params = {"limit": 1}
        if cursor:
            params["before_task_id"] = cursor
        r = client.get("/tasks", params=params)
        assert r.status_code == 200
        seen += [t["task_id"] for t in r.json()]
        cursor = r.headers["x-next-cursor"] or None
        if cursor is None:
            break
    assert seen == ["D", "C", "A", "B"]  # no dup, no skip, exact-full ends
    # 并发新增 newer row between pages does not dup/skip older pages.
    r = client.get("/tasks", params={"limit": 2})
    cursor = r.headers["x-next-cursor"]
    _seed_task("E", "2026-01-04T00:00:00Z")
    r2 = client.get("/tasks", params={"limit": 2, "before_task_id": cursor})
    assert [t["task_id"] for t in r2.json()] == ["B", "A"]
    # 已删游标行: opaque cursor carries keys, older page still served.
    with storage.connect() as conn:
        conn.execute("DELETE FROM tasks WHERE task_id = 'C'")
        conn.commit()
    r3 = client.get("/tasks", params={"limit": 2, "before_task_id": cursor})
    assert [t["task_id"] for t in r3.json()] == ["B", "A"]
    # 垃圾/未知游标 422, never silent empty page.
    for bad in ("v1.garbage!!", "v1.e30", "no-such-task"):
        assert client.get("/tasks", params={
            "before_task_id": bad}).status_code == 422


def test_group_cursor_deleted_garbage_and_parse_window(client, monkeypatch):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO group_chats (chat_id, tenant_id, name,"
            " client_idempotency_key, created_at, updated_at)"
            " VALUES ('gc1','t-lag','g','k1','2026-01-01','2026-01-01')")
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, status,"
            " created_at, updated_at) VALUES ('gt','t-lag','agent-a','t',"
            "'working','2026-01-01','2026-01-01')")
        conn.execute(
            "INSERT INTO group_chat_tasks (chat_id, task_id, agent_id, kind,"
            " created_at) VALUES ('gc1','gt','agent-a','dispatch','2026-01-01')")
        for i in range(120):
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id, event_id,"
                " task_id, tenant_id, sender_agent_id, recipient_agent_id,"
                " event_type, payload, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"gk{i}", f"gm{i}", f"ge{i}", "gt", "t-lag", "agent-a",
                 "console", "task.message", '{"text":"hi"}',
                 f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z"))
        conn.commit()
    from app import group_chats
    calls = []
    orig = storage.parse_message_payload
    monkeypatch.setattr(storage, "parse_message_payload",
                        lambda raw: (calls.append(1), orig(raw))[1])
    r = client.get("/group-chats/gc1/timeline", params={"limit": 65})
    assert r.json()["total"] == 120 and len(calls) == 65
    cursor = r.json()["next_cursor"]
    calls.clear()
    r2 = client.get("/group-chats/gc1/timeline", params={
        "limit": 65, "before_entry_id": cursor})
    assert len(r2.json()["entries"]) == 55
    assert len(calls) == 55  # B7: window parse, not full 120
    # Deleted cursor entry still pages; garbage/unknown 422.
    with storage.connect() as conn:
        conn.execute("DELETE FROM messages WHERE message_id = 'gm55'")
        conn.commit()
    r3 = client.get("/group-chats/gc1/timeline", params={
        "limit": 65, "before_entry_id": cursor})
    assert r3.status_code == 200 and len(r3.json()["entries"]) == 55
    for bad in ("v1.garbage!!", "no-such-entry"):
        assert client.get("/group-chats/gc1/timeline", params={
            "before_entry_id": bad}).status_code == 422


def test_task_timeline_before_seq_and_cost_full_aggregate(client):
    _seed_tasks(1)
    with storage.connect() as conn:
        for i in range(250):
            conn.execute(
                "INSERT INTO cost_ledger (entry_id, tenant_id, agent_id,"
                " task_id, tier, amount_cents, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (f"c{i}", "t-lag", "agent-a", "task-0", "hub_measured", 2,
                 "2026-01-01T00:00:00Z"))
        conn.commit()
    r = client.get("/tasks/task-0/timeline", params={"limit": 1})
    body = r.json()
    # B6: 250 cost rows > limit, summary exact.
    assert body["cost_summary"]["total_cents"] == 500
    assert body["cost_summary"]["count"] == 250


def test_task_timeline_before_seq_pages(client):
    _seed_tasks(1)
    with storage.connect() as conn:
        for i in range(5):
            conn.execute(
                "INSERT INTO task_ledger (tenant_id, task_id, event_type,"
                " created_at) VALUES ('t-lag','task-0','note',?)",
                (f"2026-01-0{i + 1}T00:00:00Z",))
        conn.commit()
    body = client.get("/tasks/task-0/timeline", params={"limit": 2}).json()
    assert body["has_more"] is True and len(body["entries"]) == 2
    cursor = body["next_cursor"]
    assert isinstance(cursor, str) and cursor.startswith("v1.")
    r2 = client.get("/tasks/task-0/timeline", params={
        "limit": 2, "before_seq": cursor})
    assert r2.status_code == 200
    seqs2 = [e["seq"] for e in r2.json()["entries"]]
    assert seqs2 and max(seqs2) < body["entries"][0]["seq"]
    assert r2.json()["total"] == body["total"]
    assert client.get("/tasks/task-0/timeline", params={
        "before_seq": 10 ** 9}).status_code == 422

def test_messages_since_seq_order_and_cursor_no_regress(client):
    _seed_tasks(1)
    with storage.connect() as conn:
        # created_at逆序 vs rowid/seq order.
        for i, day in enumerate((3, 1, 2)):
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id, event_id,"
                " task_id, tenant_id, sender_agent_id, recipient_agent_id,"
                " event_type, payload, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"sk{i}", f"sm{i}", f"se{i}", "task-0", "t-lag", "console",
                 "agent-a", "task.message", "{}", f"2026-01-0{day}T00:00:00Z"))
        conn.commit()
    body = client.get("/tasks/task-0/messages", params={"since": 0}).json()
    seqs = [m["seq"] for m in body["messages"]]
    assert seqs == sorted(seqs) and len(seqs) == 3
    body2 = client.get("/tasks/task-0/messages",
                       params={"since": 10 ** 9}).json()
    assert body2["next_cursor"] == 10 ** 9  # M3 no regress


def test_health_commit_garbage_env(client, monkeypatch):
    monkeypatch.setenv("OCTOPUS_COMMIT", "not-a-sha; rm -rf")
    assert client.get("/health").json()["commit"] == "unknown"


def test_group_same_mapping_same_instant_replies_walk(client):
    # B3': same mapping, same created_at, 3 replies + anchor message.
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO group_chats (chat_id, tenant_id, name,"
            " client_idempotency_key, created_at, updated_at)"
            " VALUES ('gc1','t-lag','g','k1','2026-01-01','2026-01-01')")
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, status,"
            " created_at, updated_at) VALUES ('gt','t-lag','agent-a','t',"
            "'working','2026-01-01','2026-01-01')")
        conn.execute(
            "INSERT INTO group_chat_tasks (chat_id, task_id, agent_id, kind,"
            " created_at) VALUES ('gc1','gt','agent-a','dispatch','2026-01-01')")
        conn.execute(
            "INSERT INTO group_messages (group_message_id, chat_id, tenant_id,"
            " sender_agent_id, text, mentions, deliveries,"
            " client_idempotency_key, created_at)"
            " VALUES ('anchor','gc1','t-lag',NULL,'go','[]','[]','ck0',"
            "'2026-01-01T00:00:00Z')")
        for i in range(3):
            conn.execute(
                "INSERT INTO messages (idempotency_key, message_id, event_id,"
                " task_id, tenant_id, sender_agent_id, recipient_agent_id,"
                " event_type, payload, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"rk{i}", f"r{i}", f"re{i}", "gt", "t-lag", "agent-a",
                 "console", "task.message", '{"text":"hi"}',
                 "2026-01-02T00:00:00Z"))
        conn.commit()
    seen, cursor = [], None
    for _ in range(6):
        params = {"limit": 1}
        if cursor:
            params["before_entry_id"] = cursor
        body = client.get("/group-chats/gc1/timeline", params=params).json()
        seen += [e["entry_id"] for e in body["entries"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == ["r2", "r1", "r0", "anchor"]  # each exactly once


def test_task_timeline_heartbeat_mixed_walk(client):
    # B5': ledger + heartbeat mixed, heartbeat page head cursor usable.
    _seed_tasks(1)
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO task_ledger (tenant_id, task_id, event_type,"
            " created_at) VALUES ('t-lag','task-0','note',"
            "'2026-01-01T00:00:00Z')")
        for i, day in enumerate((2, 3)):
            conn.execute(
                "INSERT INTO fleet_heartbeat_history (tenant_id, role,"
                " status, task_id, at) VALUES ('t-lag','agent-a','working',"
                "'task-0',?)", (f"2026-01-0{day}T00:00:00Z",))
        conn.commit()
    seen, cursor = [], None
    for _ in range(5):
        params = {"limit": 1}
        if cursor:
            params["before_seq"] = cursor
        r = client.get("/tasks/task-0/timeline", params=params)
        assert r.status_code == 200
        body = r.json()
        seen += [(e["category"], e["at"]) for e in body["entries"]]
        cursor = body["next_cursor"]
        if body["has_more"]:
            assert cursor  # never dead null cursor
        if cursor is None:
            break
    assert len(seen) == 3 and len(set(seen)) == 3
    # Deleted cursor entry still pages (position cursor).
    body = client.get("/tasks/task-0/timeline", params={"limit": 1}).json()
    with storage.connect() as conn:
        conn.execute("DELETE FROM fleet_heartbeat_history WHERE at LIKE '2026-01-03%'")
        conn.commit()
    r = client.get("/tasks/task-0/timeline", params={
        "limit": 1, "before_seq": body["next_cursor"]})
    assert r.status_code == 200 and len(r.json()["entries"]) == 1
    assert client.get("/tasks/task-0/timeline", params={
        "before_seq": "v1.garbage!!"}).status_code == 422


def test_cursor_int64_overflow_422_never_500(client):
    # B4': 2^63 / 10^30 / -(2^63)-1 on every cursor endpoint.
    import base64
    import json as _json
    _seed_tasks(1)
    for bad in (2**63, 10**30):
        assert client.get("/deliveries/mine", params={
            "before_cursor": bad}).status_code == 422
        assert client.get("/tasks/task-0/messages", params={
            "since": bad}).status_code == 422
        assert client.get("/deliveries/watch", params={
            "since": bad, "wait": 0}).status_code == 422
        cur = "v1." + base64.urlsafe_b64encode(_json.dumps(
            ["2026-01-01T00:00:00Z", bad]).encode()).decode().rstrip("=")
        assert client.get("/tasks", params={
            "before_task_id": cur}).status_code == 422
        gcur = "v1." + base64.urlsafe_b64encode(_json.dumps(
            ["2026-01-01T00:00:00Z", 1, [0, bad]]).encode()
            ).decode().rstrip("=")
        assert client.get("/group-chats/gc1/timeline", params={
            "before_entry_id": gcur}).status_code in (404, 422)
    neg = "v1." + base64.urlsafe_b64encode(_json.dumps(
        ["2026-01-01T00:00:00Z", -(2**63) - 1]).encode()).decode().rstrip("=")
    assert client.get("/tasks", params={
        "before_task_id": neg}).status_code == 422
    assert client.get("/tasks/task-0/timeline", params={
        "before_seq": str(2**63)}).status_code == 422
