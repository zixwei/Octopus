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
RECOVERY_INTERVAL_SECONDS = 30.0
LEASE_RENEW_DIVISOR = 3
MIN_LEASE_RENEW_INTERVAL_SECONDS = 0.01


def enabled() -> bool:
    return os.environ.get("AI_FLEET_JOB_QUEUE", "1").strip().lower() not in (
        "0", "false", "no", "off")


def register(kind, handler) -> None:
    _handlers[kind] = handler


def run_once() -> bool:
    """Claim and execute one due job, renewing its lease while running."""
    job = job_queue.claim_next()
    if job is None:
        return False
    job_id = job["job_id"]
    claim_token = job["claim_token"]
    handler = _handlers.get(job["kind"])
    if handler is None:
        accepted = job_queue.fail_terminal(
            job_id, claim_token, f"no handler for kind {job['kind']!r}")
        if not accepted:
            logger.warning("job %s kind=%s terminal failure rejected: stale claim",
                           job_id, job["kind"])
        return True

    stop_renewal = threading.Event()
    lease_lost = threading.Event()
    interval = max(
        MIN_LEASE_RENEW_INTERVAL_SECONDS,
        job_queue.LEASE_SECONDS / LEASE_RENEW_DIVISOR,
    )

    def _renew_while_running():
        while not stop_renewal.wait(interval):
            try:
                renewed = job_queue.renew(job_id, claim_token)
            except Exception:
                # A transient DB error is observable and the watchdog retries
                # until the claim is fenced or the handler finishes.
                logger.exception("job %s lease renewal raised", job_id)
                continue
            if not renewed:
                lease_lost.set()
                logger.error("job %s lease renewal rejected; claim is no longer live",
                             job_id)
                return

    watchdog = threading.Thread(
        target=_renew_while_running,
        name=f"hub-job-lease-{job_id[:8]}",
        daemon=True,
    )
    watchdog.start()
    handler_error = None
    try:
        payload = job["payload"]
        if isinstance(payload, dict):
            # Reserved internal value: retrying the same durable job gives
            # handlers a stable idempotency key without changing stored input.
            payload = {**payload, "_octopus_job_id": job_id}
        handler(payload)
    except Exception as exc:  # retry/backoff handled by the queue
        handler_error = exc
    finally:
        stop_renewal.set()
        watchdog.join()

    if handler_error is not None:
        status = job_queue.fail(job_id, claim_token, handler_error)
        if status == "stale":
            logger.warning("job %s kind=%s stale failure rejected; lease_lost=%s",
                           job_id, job["kind"], lease_lost.is_set())
        else:
            logger.warning("job %s kind=%s attempt=%s -> %s: %s",
                           job_id, job["kind"], job["attempts"],
                           status, handler_error)
    else:
        accepted = job_queue.complete(job_id, claim_token)
        if not accepted:
            logger.warning("job %s kind=%s stale completion rejected; lease_lost=%s",
                           job_id, job["kind"], lease_lost.is_set())
    return True


def _loop():
    recovered = job_queue.recover_expired()
    if recovered:
        logger.info("job queue: recovered/quarantined %s expired-lease jobs",
                    recovered)
    last_recovery = time.monotonic()
    while not _stop.is_set():
        try:
            if (time.monotonic() - last_recovery
                    >= RECOVERY_INTERVAL_SECONDS):
                recovered = job_queue.recover_expired()
                last_recovery = time.monotonic()
                if recovered:
                    logger.info(
                        "job queue: recovered/quarantined %s expired-lease jobs",
                        recovered)
            if not run_once():
                _stop.wait(POLL_SECONDS)
        except Exception as exc:  # never let the worker die silently
            logger.warning("job runner loop error: %s", exc, exc_info=True)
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
