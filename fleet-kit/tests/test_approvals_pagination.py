"""Approvals pagination/counts + group-member task reply (lag/Cue fix)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import approvals as svc
from app import config, storage
from app.identity.keyhash import hash_key_map


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "lag.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


def _seed(n=5):
    for i in range(n):
        svc.request_approval("t-lag", "op", f"target-{i}", "agent-a")
    rows = svc.list_approvals(tenant_id="t-lag")
    svc.decide_approval("t-lag", rows[0]["approval_id"], True, "owner")
    return rows


def test_limit_status_offset_counts():
    _seed()
    page = svc.list_approvals(tenant_id="t-lag", status="pending", limit=2)
    assert len(page) == 2 and all(r["status"] == "pending" for r in page)
    page2 = svc.list_approvals(tenant_id="t-lag", status="pending",
                               limit=2, offset=2)
    assert len(page2) == 2
    assert not {r["approval_id"] for r in page} & {
        r["approval_id"] for r in page2}
    counts = svc.approval_counts("t-lag")
    assert counts.get("pending") == 4
    assert sum(counts.values()) == 5
    assert len(svc.list_approvals(tenant_id="t-lag")) == 5
    assert svc.list_approvals(tenant_id="t-lag", status="nope",
                              limit=10) == []
    assert svc.approval_counts("t-empty") == {}


def test_group_member_participant_matrix():
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO group_chats (chat_id, tenant_id, name, client_idempotency_key,"
            " created_at, updated_at) VALUES ('gc1','t-lag','g','k1','2026-01-01','2026-01-01')")
        for agent, status in [("cue", "member"), ("gone", "removed")]:
            conn.execute(
                "INSERT INTO group_chat_members (chat_id, agent_id, status,"
                " added_at) VALUES ('gc1',?,?,'2026-01-01')", (agent, status))
        conn.execute(
            "INSERT INTO group_chat_tasks (chat_id, task_id, agent_id, kind,"
            " created_at) VALUES ('gc1','task1','guse','relay','2026-01-01')")
        conn.commit()
    assert storage.is_group_chat_task_member("task1", "cue") is True
    assert storage.is_group_chat_task_member("task1", "gone") is False
    assert storage.is_group_chat_task_member("task1", "stranger") is False
    assert storage.is_group_chat_task_member("other", "cue") is False


def test_group_member_list_search_and_removed_denied():
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title, status,"
            " created_at, updated_at) VALUES ('task1','t-lag','guse',"
            "'grouphello','pending','2026-01-01','2026-01-01')")
        conn.execute(
            "INSERT INTO group_chats (chat_id, tenant_id, name,"
            " client_idempotency_key, created_at, updated_at) VALUES"
            " ('gc1','t-lag','g','k1','2026-01-01','2026-01-01')")
        for agent, status in [("cue", "member"), ("gone", "removed")]:
            conn.execute(
                "INSERT INTO group_chat_members (chat_id, agent_id, status,"
                " added_at) VALUES ('gc1',?,?,'2026-01-01')", (agent, status))
        conn.execute(
            "INSERT INTO group_chat_tasks (chat_id, task_id, agent_id, kind,"
            " created_at) VALUES ('gc1','task1','guse','relay','2026-01-01')")
        conn.commit()
    assert [t["task_id"] for t in storage.list_tasks(
        "t-lag", participant_agent_id="cue")] == ["task1"]
    assert storage.list_tasks("t-lag", participant_agent_id="gone") == []
    assert [t["task_id"] for t in storage.search_tasks(
        "t-lag", "%grouphello%", participant_agent_id="cue")] == ["task1"]
    assert storage.search_tasks(
        "t-lag", "%grouphello%", participant_agent_id="gone") == []
