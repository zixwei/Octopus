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
    assert cursor == r.json()[0]["task_id"]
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
