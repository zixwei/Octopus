"""SQLite persistent job queue (P2 hub split).

Replaces fire-and-forget threading.Thread work (adapter auto-wake) with
durable rows: a Hub restart or release no longer loses an in-flight
model call. Jobs are claimed with a lease; an expired lease (worker
died / process restarted) returns the job to the queue, failures retry
with exponential backoff up to max_attempts, then land in 'failed'
with the last error kept for inspection. Dedup: at most one active
(queued/running) job per dedup_key.
"""
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import config
from app.storage import pool as _pool

SCHEMA = """
CREATE TABLE IF NOT EXISTS hub_jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    dedup_key TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    run_after TEXT NOT NULL,
    lease_until TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_hub_jobs_active_dedup
    ON hub_jobs (dedup_key)
    WHERE dedup_key IS NOT NULL AND status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_hub_jobs_due
    ON hub_jobs (status, run_after);
"""

LEASE_SECONDS = 600
BACKOFF_BASE_SECONDS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


_schema_ready = set()
_schema_lock = threading.Lock()


def _ensure_schema():
    """Create hub_jobs once per database file, not on every operation
    (#tm1ktj: the old _connect re-ran executescript per call)."""
    path = Path(config.DATABASE_PATH)
    try:
        stamp = path.stat().st_ino
    except OSError:
        stamp = None
    key = (_pool._canonical(str(path)), stamp)
    with _schema_lock:
        if key in _schema_ready:
            return
    with _pool.connect(config.DATABASE_PATH) as conn:
        conn.executescript(SCHEMA)
    with _schema_lock:
        _schema_ready.add(key)


def _connect():
    """Borrow from the shared storage pool (#tm1ktj)."""
    _ensure_schema()
    return _pool.connect(config.DATABASE_PATH)


def _row(row) -> dict:
    out = dict(row)
    out["payload"] = json.loads(out["payload"] or "{}")
    return out


def enqueue(kind, payload, dedup_key=None, max_attempts=3, delay_seconds=0):
    """Insert a job; returns job_id, or None if an active job already
    holds dedup_key (concurrent duplicate suppressed durably)."""
    now = _now()
    job_id = uuid.uuid4().hex
    with _connect() as conn:
        try:
            conn.execute(
                "INSERT INTO hub_jobs (job_id, kind, dedup_key, payload,"
                " status, attempts, max_attempts, run_after, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, ?, ?)",
                (job_id, kind, dedup_key, json.dumps(payload),
                 max_attempts,
                 _iso(now + timedelta(seconds=delay_seconds)),
                 _iso(now), _iso(now)))
        except sqlite3.IntegrityError:
            return None
    return job_id


def recover_expired(now=None) -> int:
    """Running jobs whose lease expired (restart/crash) go back to
    queued. Returns how many were recovered."""
    now = now or _now()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hub_jobs SET status='queued', lease_until=NULL,"
            " run_after=?, updated_at=? WHERE status='running'"
            " AND lease_until IS NOT NULL AND lease_until < ?",
            (_iso(now), _iso(now), _iso(now)))
        return cur.rowcount


def claim_next(now=None):
    """Atomically claim the oldest due job. Returns dict or None."""
    now = now or _now()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM hub_jobs WHERE status='queued' AND run_after<=?"
            " ORDER BY created_at LIMIT 1", (_iso(now),)).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE hub_jobs SET status='running', attempts=attempts+1,"
            " lease_until=?, updated_at=? WHERE job_id=?",
            (_iso(now + timedelta(seconds=LEASE_SECONDS)), _iso(now),
             row["job_id"]))
        conn.execute("COMMIT")
        out = _row(row)
        out["status"] = "running"
        out["attempts"] += 1
        return out


def complete(job_id) -> None:
    now = _iso(_now())
    with _connect() as conn:
        conn.execute(
            "UPDATE hub_jobs SET status='done', lease_until=NULL,"
            " updated_at=? WHERE job_id=?", (now, job_id))


def fail(job_id, error, now=None) -> str:
    """Record a failure: retry with backoff while attempts remain,
    else terminal 'failed'. Returns the new status."""
    now = now or _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT attempts, max_attempts FROM hub_jobs WHERE job_id=?",
            (job_id,)).fetchone()
        if row is None:
            return "missing"
        if row["attempts"] >= row["max_attempts"]:
            conn.execute(
                "UPDATE hub_jobs SET status='failed', lease_until=NULL,"
                " last_error=?, updated_at=? WHERE job_id=?",
                (str(error)[:2000], _iso(now), job_id))
            return "failed"
        delay = BACKOFF_BASE_SECONDS * (2 ** max(0, row["attempts"] - 1))
        conn.execute(
            "UPDATE hub_jobs SET status='queued', lease_until=NULL,"
            " last_error=?, run_after=?, updated_at=? WHERE job_id=?",
            (str(error)[:2000], _iso(now + timedelta(seconds=delay)),
             _iso(now), job_id))
        return "queued"


def fail_terminal(job_id, error) -> None:
    """Terminal failure regardless of remaining attempts (e.g. no
    handler registered for the kind)."""
    now = _iso(_now())
    with _connect() as conn:
        conn.execute(
            "UPDATE hub_jobs SET status='failed', lease_until=NULL,"
            " last_error=?, updated_at=? WHERE job_id=?",
            (str(error)[:2000], now, job_id))


def get(job_id):
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM hub_jobs WHERE job_id=?", (job_id,)).fetchone()
    return _row(row) if row else None


def stats() -> dict:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM hub_jobs"
            " GROUP BY status").fetchall()
    out = {"queued": 0, "running": 0, "done": 0, "failed": 0}
    for r in rows:
        out[r["status"]] = r["n"]
    return out
