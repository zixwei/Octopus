"""P2 hub split: SQLite persistent job queue + runner + router split."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import config


@pytest.fixture()
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "hub.db"))
    from app.storage import job_queue

    return job_queue


def test_enqueue_claim_complete(queue):
    job_id = queue.enqueue("demo", {"n": 1})
    assert job_id
    job = queue.claim_next()
    assert job["job_id"] == job_id
    assert job["payload"] == {"n": 1}
    assert job["attempts"] == 1
    assert queue.claim_next() is None
    queue.complete(job_id)
    assert queue.get(job_id)["status"] == "done"
    assert queue.stats()["done"] == 1


def test_active_dedup_suppresses_duplicate(queue):
    assert queue.enqueue("demo", {}, dedup_key="k1")
    assert queue.enqueue("demo", {}, dedup_key="k1") is None
    job = queue.claim_next()
    queue.complete(job["job_id"])
    # done frees the dedup key
    assert queue.enqueue("demo", {}, dedup_key="k1")


def test_failure_retries_with_backoff_then_terminal(queue):
    job_id = queue.enqueue("demo", {}, max_attempts=2)
    job = queue.claim_next()
    assert queue.fail(job_id, "boom") == "queued"
    assert queue.claim_next() is None  # backoff not due yet
    later = datetime.now(timezone.utc) + timedelta(seconds=3600)
    job = queue.claim_next(now=later)
    assert job["attempts"] == 2
    assert queue.fail(job_id, "boom again") == "failed"
    assert queue.get(job_id)["last_error"] == "boom again"


def test_expired_lease_recovered_after_restart(queue):
    job_id = queue.enqueue("demo", {})
    queue.claim_next()
    assert queue.claim_next() is None
    later = datetime.now(timezone.utc) + timedelta(seconds=3600)
    assert queue.recover_expired(now=later) == 1
    job = queue.claim_next(now=later)
    assert job["job_id"] == job_id
    assert job["attempts"] == 2


def test_runner_executes_and_retries(queue, monkeypatch):
    from app import job_runner

    calls = []

    def flaky(payload):
        calls.append(payload["n"])
        if len(calls) == 1:
            raise RuntimeError("first try fails")

    job_runner.register("flaky_test", flaky)
    job_id = queue.enqueue("flaky_test", {"n": 7}, max_attempts=3)
    assert job_runner.run_once() is True
    assert queue.get(job_id)["status"] == "queued"  # retry scheduled
    # make it due and run again
    import sqlite3

    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.execute("UPDATE hub_jobs SET run_after='2000-01-01' WHERE job_id=?",
                 (job_id,))
    conn.commit()
    conn.close()
    assert job_runner.run_once() is True
    assert queue.get(job_id)["status"] == "done"
    assert calls == [7, 7]


def test_runner_unknown_kind_fails_terminally(queue):
    from app import job_runner

    job_id = queue.enqueue("no_such_kind_xyz", {})
    assert job_runner.run_once() is True
    row = queue.get(job_id)
    assert row["status"] == "failed"
    assert "no handler" in row["last_error"]


def test_router_split_routes_still_registered():
    from app.main import app

    paths = set(app.openapi()["paths"])
    for expected in ("/costs", "/costs/summary", "/quota",
                     "/capabilities", "/agents/{agent_id}/adapter",
                     "/agents/{agent_id}/invoke", "/adapter/runs",
                     "/agents/{agent_id}/digest"):
        assert expected in paths, expected


def test_auto_wake_batched_is_terminal(monkeypatch):
    from app import api_adapter
    monkeypatch.setattr(api_adapter, "invoke", lambda *a, **k: {"status": "batched", "run_id": "r1"})
    api_adapter._auto_wake_job({"tenant_id": "t", "agent_id": "a", "prompt": "hi"})
