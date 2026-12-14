"""Persistent job runner (P2 hub split).

One daemon worker thread drains app.storage.job_queue. Handlers are
registered by kind; unknown kinds fail terminally (visible in
hub_jobs.last_error, never silently dropped). On start, expired
leases from a previous process are recovered first, so work queued
before a restart/release still runs. Disable with AI_FLEET_JOB_QUEUE=0
(enqueue callers then fall back to their legacy in-process path).
"""
import logging
import os
import threading
import time

from app.storage import job_queue

logger = logging.getLogger("agent_fleet_hub")

_handlers = {}
_worker = None
_stop = threading.Event()
POLL_SECONDS = 1.0


def enabled() -> bool:
    return os.environ.get("AI_FLEET_JOB_QUEUE", "1").strip().lower() not in (
        "0", "false", "no", "off")


def register(kind, handler) -> None:
    _handlers[kind] = handler


def run_once() -> bool:
    """Claim and execute one due job. True if a job ran."""
    job = job_queue.claim_next()
    if job is None:
        return False
    handler = _handlers.get(job["kind"])
    if handler is None:
        job_queue.fail_terminal(
            job["job_id"], f"no handler for kind {job['kind']!r}")
        return True
    try:
        handler(job["payload"])
    except Exception as exc:  # retry/backoff handled by the queue
        status = job_queue.fail(job["job_id"], exc)
        logger.warning("job %s kind=%s attempt=%s -> %s: %s",
                       job["job_id"], job["kind"], job["attempts"],
                       status, exc)
    else:
        job_queue.complete(job["job_id"])
    return True


def _loop():
    recovered = job_queue.recover_expired()
    if recovered:
        logger.info("job queue: recovered %s expired-lease jobs", recovered)
    while not _stop.is_set():
        try:
            if not run_once():
                _stop.wait(POLL_SECONDS)
        except Exception as exc:  # never let the worker die silently
            logger.warning("job runner loop error: %s", exc)
            _stop.wait(POLL_SECONDS)


def start() -> bool:
    """Start the worker thread once. Returns True if running."""
    global _worker
    if not enabled():
        return False
    if _worker is not None and _worker.is_alive():
        return True
    _stop.clear()
    _worker = threading.Thread(target=_loop, name="hub-job-runner",
                               daemon=True)
    _worker.start()
    return True
