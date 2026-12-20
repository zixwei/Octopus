"""GET /tasks/counts backing store: badge count without the list.

口径: unarchived submitted/working, tenant scoped, agent
credentials participant-scoped like list_tasks. Counts the
whole table (list is capped at the most recent 200).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import config, storage


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db_path = tmp_path / "counts.db"
    monkeypatch.setenv("AI_FLEET_DB", f"sqlite:///{db_path}")
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    storage.init_db()
    yield


def _task(task_id, tenant="t1", agent="a1", status="submitted",
          archived_at=None, created_by=None):
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO tasks (task_id, tenant_id, agent_id, title,"
            " status, created_at, updated_at, archived_at,"
            " created_by_agent_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (task_id, tenant, agent, task_id, status,
             "2026-12-20T00:00:00Z", "2026-12-20T00:00:00Z",
             archived_at, created_by))


def test_counts_active_only_unarchived():
    _task("1", status="submitted")
    _task("2", status="working")
    _task("3", status="working")
    _task("4", status="completed")
    _task("5", status="failed")
    _task("6", status="submitted", archived_at="2026-12-20T01:00:00Z")
    assert storage.count_active_tasks("t1") == {
        "active": 3, "submitted": 1, "working": 2}


def test_counts_tenant_isolated_and_empty():
    _task("1", tenant="t1")
    _task("2", tenant="t2", status="working")
    assert storage.count_active_tasks("t1")["active"] == 1
    assert storage.count_active_tasks("t2")["active"] == 1
    assert storage.count_active_tasks("t-none") == {
        "active": 0, "submitted": 0, "working": 0}


def test_counts_participant_scoped_for_agent():
    _task("1", agent="a1", created_by="a1")
    _task("2", agent="a2", status="working", created_by="a2")
    _task("3", agent="a2", created_by="a1")
    # Tenant view sees all three; agent a1 sees own created ones.
    assert storage.count_active_tasks("t1")["active"] == 3
    assert storage.count_active_tasks(
        "t1", participant_agent_id="a1")["active"] == 2
    assert storage.count_active_tasks(
        "t1", participant_agent_id="nobody")["active"] == 0


def test_counts_not_capped_at_list_limit():
    for i in range(210):
        _task(f"t{i}", status="working")
    assert storage.count_active_tasks("t1")["active"] == 210
    # The list the old badge counted from is capped at 200.
    assert len(storage.list_tasks("t1")) == 200
