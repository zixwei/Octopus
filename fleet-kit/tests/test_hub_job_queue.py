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
    assert queue.complete(job_id, job["claim_token"]) is True
    assert queue.get(job_id)["status"] == "done"
    assert queue.stats()["done"] == 1


def test_active_dedup_suppresses_duplicate(queue):
    # delay_seconds keeps the job queued (dedup held) but not due,
    # so a background job-runner thread from earlier app-startup
    # tests polling this tmp DB cannot claim + fail_terminal it
    # between the enqueues and free the dedup key (CI flake,
    # PR #440 B1: second enqueue returned a job_id, not None).
    assert queue.enqueue("demo", {}, dedup_key="k1",
                         delay_seconds=3600)
    assert queue.enqueue("demo", {}, dedup_key="k1",
                         delay_seconds=3600) is None
    later = datetime.now(timezone.utc) + timedelta(seconds=7200)
    job = queue.claim_next(now=later)
    assert queue.complete(job["job_id"], job["claim_token"])
    # done frees the dedup key
    assert queue.enqueue("demo", {}, dedup_key="k1",
                         delay_seconds=3600)


def test_failure_retries_with_backoff_then_terminal(queue):
    job_id = queue.enqueue("demo", {}, max_attempts=2)
    job = queue.claim_next()
    assert queue.fail(job_id, job["claim_token"], "boom") == "queued"
    assert queue.claim_next() is None  # backoff not due yet
    later = datetime.now(timezone.utc) + timedelta(seconds=3600)
    job = queue.claim_next(now=later)
    assert job["attempts"] == 2
    assert queue.fail(job_id, job["claim_token"], "boom again") == "failed"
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


def test_claim_token_fences_expired_worker_writes_and_new_claim(queue, monkeypatch):
    base = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
    clock = {"now": base}
    monkeypatch.setattr(queue, "_now", lambda: clock["now"])

    job_id = queue.enqueue("fenced", {}, dedup_key="fenced-k")
    first = queue.claim_next(now=base)
    assert first["job_id"] == job_id
    assert first["claim_token"]
    assert first["claim_generation"] == 1

    clock["now"] = base + timedelta(seconds=queue.LEASE_SECONDS + 1)
    assert queue.renew(job_id, first["claim_token"], now=clock["now"]) is False
    assert queue.recover_expired(now=clock["now"]) == 1
    second = queue.claim_next(now=clock["now"])
    assert second["claim_token"] and second["claim_token"] != first["claim_token"]
    assert second["claim_generation"] == 2

    # A's stale writes must not affect B's active claim.
    assert queue.complete(job_id, first["claim_token"], now=clock["now"]) is False
    assert queue.fail(job_id, first["claim_token"], "stale A",
                      now=clock["now"]) == "stale"
    assert queue.fail_terminal(job_id, first["claim_token"], "stale A",
                               now=clock["now"]) is False
    current = queue.get(job_id)
    assert current["status"] == "running"
    assert current["claim_token"] == second["claim_token"]

    assert queue.complete(job_id, second["claim_token"], now=clock["now"]) is True
    assert queue.get(job_id)["status"] == "done"
    assert queue.complete(job_id, first["claim_token"], now=clock["now"]) is False


def test_runner_renews_lease_before_another_worker_can_reclaim(queue, monkeypatch):
    import threading
    import time

    from app import job_runner

    monkeypatch.setattr(queue, "LEASE_SECONDS", 0.3)
    started = threading.Event()
    result = {}

    def slow_handler(_payload):
        started.set()
        time.sleep(0.8)

    def competing_worker():
        assert started.wait(2), "handler did not start"
        time.sleep(0.55)  # beyond the original lease, but within renewed leases
        now = queue._now()
        result["recovered"] = queue.recover_expired(now=now)
        result["claim"] = queue.claim_next(now=now)

    job_runner.register("long-lease-test", slow_handler)
    job_id = queue.enqueue("long-lease-test", {})
    competitor = threading.Thread(target=competing_worker)
    competitor.start()
    assert job_runner.run_once() is True
    competitor.join(timeout=2)
    assert not competitor.is_alive()
    assert result == {"recovered": 0, "claim": None}
    assert queue.get(job_id)["status"] == "done"


def test_runner_retries_observable_lease_renewal_failure_and_cleans_thread(
        queue, monkeypatch, caplog):
    import logging
    import threading
    import time

    from app import job_runner

    monkeypatch.setattr(queue, "LEASE_SECONDS", 0.3)
    original_renew = getattr(queue, "renew", None)
    first_renew = threading.Event()
    renew_calls = {"n": 0}

    def flaky_renew(job_id, claim_token):
        renew_calls["n"] += 1
        if renew_calls["n"] == 1:
            first_renew.set()
            raise OSError("temporary lease database outage")
        if original_renew is None:
            return True
        return original_renew(job_id, claim_token)

    monkeypatch.setattr(queue, "renew", flaky_renew, raising=False)
    started = threading.Event()

    def slow_handler(_payload):
        started.set()
        assert first_renew.wait(2), "lease watchdog did not attempt renewal"
        time.sleep(0.4)  # longer than the original lease; retries must renew it

    job_runner.register("renewal-outage-test", slow_handler)
    job_id = queue.enqueue("renewal-outage-test", {})
    with caplog.at_level(logging.ERROR, logger="agent_fleet_hub"):
        assert job_runner.run_once() is True

    assert started.is_set()
    assert renew_calls["n"] >= 2
    assert "job %s lease renewal raised" % job_id in caplog.text
    assert queue.get(job_id)["status"] == "done"
    assert not any(thread.name.startswith("hub-job-lease-")
                   for thread in threading.enumerate())


def test_job_runner_supplies_stable_job_id_to_handler(queue):
    from app import job_runner

    seen = []
    job_runner.register("stable-job-id-test", lambda payload: seen.append(
        payload["_octopus_job_id"]))
    job_id = queue.enqueue("stable-job-id-test", {"n": 1})
    assert job_runner.run_once() is True
    assert seen == [job_id]


def test_runner_recovers_expired_jobs_after_startup(queue, monkeypatch):
    import threading

    from app import job_runner

    base = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
    clock = {"now": base}
    monkeypatch.setattr(queue, "_now", lambda: clock["now"])
    job_id = queue.enqueue("periodic-recovery", {})
    claim = queue.claim_next(now=base)
    assert claim["job_id"] == job_id

    stop = threading.Event()
    monkeypatch.setattr(job_runner, "_stop", stop)
    monkeypatch.setattr(job_runner, "POLL_SECONDS", 0)
    monkeypatch.setattr(job_runner, "RECOVERY_INTERVAL_SECONDS", 0,
                        raising=False)
    calls = {"n": 0}

    def idle_once():
        calls["n"] += 1
        if calls["n"] == 1:
            clock["now"] = base + timedelta(seconds=queue.LEASE_SECONDS + 1)
        else:
            stop.set()
        return False

    monkeypatch.setattr(job_runner, "run_once", idle_once)
    job_runner._loop()
    assert calls["n"] >= 2
    assert queue.get(job_id)["status"] == "queued"


def test_legacy_running_job_without_token_is_quarantined(queue, monkeypatch):
    import sqlite3

    from app import config

    base = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
    lease = base + timedelta(seconds=10)
    with sqlite3.connect(config.DATABASE_PATH) as conn:
        conn.execute("""
            CREATE TABLE hub_jobs (
                job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, dedup_key TEXT,
                payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL
                    DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3, run_after TEXT NOT NULL,
                lease_until TEXT, last_error TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute(
            "INSERT INTO hub_jobs (job_id, kind, payload, status, attempts,"
            " max_attempts, run_after, lease_until, created_at, updated_at)"
            " VALUES ('legacy-running', 'legacy', '{}', 'running', 1, 3,"
            " ?, ?, ?, ?)",
            (base.isoformat(), lease.isoformat(), base.isoformat(),
             base.isoformat()),
        )

    # Opening the pre-token database performs the additive migration.
    with queue._connect() as conn:
        columns = {r[1] for r in conn.execute(
            "PRAGMA table_info(hub_jobs)").fetchall()}
    assert {"claim_token", "claim_generation"} <= columns

    later = lease + timedelta(seconds=1)
    assert queue.recover_expired(now=later) == 1
    row = queue.get("legacy-running")
    assert row["status"] == "running"  # never auto-replay an unfenced attempt
    assert row["lease_until"] is None
    assert row["claim_token"] is None
    assert "legacy" in row["last_error"].lower()
    assert queue.claim_next(now=later) is None
