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
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from app import config
from app.messaging import loads_stored_json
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
    claim_token TEXT,
    claim_generation INTEGER NOT NULL DEFAULT 0,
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


def _connect():
    """Borrow from the shared storage pool and apply additive migrations.

    A pre-claim-token running row is deliberately left unfenced during
    upgrade. Once its recorded lease expires, recover_expired quarantines
    it instead of replaying a possibly completed external side effect.
    Deployments must drain old job-runner processes before starting this
    version: old binaries do not understand claim tokens.
    """
    conn = _pool.connect(config.DATABASE_PATH)
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='hub_jobs'").fetchone()
        if row is None:
            conn.executescript(SCHEMA)
        else:
            columns = {r[1] for r in conn.execute(
                "PRAGMA table_info(hub_jobs)").fetchall()}
            if "claim_token" not in columns:
                conn.execute("ALTER TABLE hub_jobs ADD COLUMN claim_token TEXT")
            if "claim_generation" not in columns:
                conn.execute(
                    "ALTER TABLE hub_jobs ADD COLUMN claim_generation "
                    "INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_hub_jobs_active_dedup "
                "ON hub_jobs (dedup_key) WHERE dedup_key IS NOT NULL "
                "AND status IN ('queued', 'running')")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_hub_jobs_due "
                "ON hub_jobs (status, run_after)")
    except Exception:
        conn.close()
        raise
    return conn


def _row(row) -> dict:
    out = dict(row)
    out["payload"] = loads_stored_json(out["payload"], {})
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
    """Recover expired fenced claims and quarantine expired legacy claims.

    New claims are safe to retry after the lease expires because completion
    is fenced by claim_token. Old running rows from before the additive
    migration have no token and cannot be safely replayed: clear their
    lease, retain status='running' (so active dedup remains held), and
    require operator reconciliation. Only a non-NULL lease at or before
    now is considered expired.
    """
    now = now or _now()
    now_text = _iso(now)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        legacy = conn.execute(
            "UPDATE hub_jobs SET lease_until=NULL, last_error=?, updated_at=?"
            " WHERE status='running' AND claim_token IS NULL"
            " AND lease_until IS NOT NULL AND lease_until<=?",
            ("legacy running job expired without a claim token; "
             "manual reconciliation required", now_text, now_text))
        recovered = conn.execute(
            "UPDATE hub_jobs SET status='queued', lease_until=NULL,"
            " claim_token=NULL, run_after=?, updated_at=?"
            " WHERE status='running' AND claim_token IS NOT NULL"
            " AND lease_until IS NOT NULL AND lease_until<=?",
            (now_text, now_text, now_text))
        conn.commit()
        return legacy.rowcount + recovered.rowcount


def claim_next(now=None):
    """Atomically claim the oldest due job with a fresh fencing token."""
    now = now or _now()
    now_text = _iso(now)
    claim_token = secrets.token_urlsafe(32)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM hub_jobs WHERE status='queued' AND run_after<=?"
            " ORDER BY created_at LIMIT 1", (now_text,)).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        cur = conn.execute(
            "UPDATE hub_jobs SET status='running', attempts=attempts+1,"
            " claim_token=?, claim_generation=claim_generation+1,"
            " lease_until=?, updated_at=?"
            " WHERE job_id=? AND status='queued'",
            (claim_token, _iso(now + timedelta(seconds=LEASE_SECONDS)),
             now_text, row["job_id"]))
        if cur.rowcount != 1:
            conn.execute("COMMIT")
            return None
        conn.execute("COMMIT")
        out = _row(row)
        out["status"] = "running"
        out["attempts"] += 1
        out["claim_token"] = claim_token
        out["claim_generation"] = row["claim_generation"] + 1
        out["lease_until"] = _iso(now + timedelta(seconds=LEASE_SECONDS))
        return out


def renew(job_id, claim_token, seconds=None, now=None) -> bool:
    """Extend a still-live claim owned by claim_token; false means lost."""
    if not claim_token:
        return False
    now = now or _now()
    seconds = LEASE_SECONDS if seconds is None else seconds
    if seconds <= 0:
        raise ValueError("lease renewal seconds must be positive")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hub_jobs SET lease_until=?, updated_at=?"
            " WHERE job_id=? AND status='running' AND claim_token=?"
            " AND lease_until IS NOT NULL AND lease_until>?",
            (_iso(now + timedelta(seconds=seconds)), _iso(now), job_id,
             claim_token, _iso(now)))
        return cur.rowcount == 1


def complete(job_id, claim_token, now=None) -> bool:
    """Complete only the live claim owner; false means its result is stale."""
    if not claim_token:
        return False
    now = now or _now()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hub_jobs SET status='done', lease_until=NULL,"
            " claim_token=NULL, updated_at=?"
            " WHERE job_id=? AND status='running' AND claim_token=?"
            " AND lease_until IS NOT NULL AND lease_until>?",
            (_iso(now), job_id, claim_token, _iso(now)))
        return cur.rowcount == 1


def fail(job_id, claim_token, error, now=None) -> str:
    """Fail only the live claim owner; returns queued/failed or stale."""
    if not claim_token:
        return "stale"
    now = now or _now()
    now_text = _iso(now)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT attempts, max_attempts FROM hub_jobs"
            " WHERE job_id=? AND status='running' AND claim_token=?"
            " AND lease_until IS NOT NULL AND lease_until>?",
            (job_id, claim_token, now_text)).fetchone()
        if row is None:
            exists = conn.execute(
                "SELECT 1 FROM hub_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            conn.commit()
            return "stale" if exists is not None else "missing"
        if row["attempts"] >= row["max_attempts"]:
            cur = conn.execute(
                "UPDATE hub_jobs SET status='failed', lease_until=NULL,"
                " claim_token=NULL, last_error=?, updated_at=?"
                " WHERE job_id=? AND status='running' AND claim_token=?"
                " AND lease_until>?",
                (str(error)[:2000], now_text, job_id, claim_token, now_text))
            result = "failed"
        else:
            delay = BACKOFF_BASE_SECONDS * (2 ** max(0, row["attempts"] - 1))
            cur = conn.execute(
                "UPDATE hub_jobs SET status='queued', lease_until=NULL,"
                " claim_token=NULL, last_error=?, run_after=?, updated_at=?"
                " WHERE job_id=? AND status='running' AND claim_token=?"
                " AND lease_until>?",
                (str(error)[:2000],
                 _iso(now + timedelta(seconds=delay)), now_text,
                 job_id, claim_token, now_text))
            result = "queued"
        conn.commit()
        return result if cur.rowcount == 1 else "stale"


def fail_terminal(job_id, claim_token, error, now=None) -> bool:
    """Terminally fail only the live claim owner; false means stale."""
    if not claim_token:
        return False
    now = now or _now()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE hub_jobs SET status='failed', lease_until=NULL,"
            " claim_token=NULL, last_error=?, updated_at=?"
            " WHERE job_id=? AND status='running' AND claim_token=?"
            " AND lease_until IS NOT NULL AND lease_until>?",
            (str(error)[:2000], _iso(now), job_id, claim_token, _iso(now)))
        return cur.rowcount == 1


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
