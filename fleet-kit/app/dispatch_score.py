"""Dispatch score ledger: record, score, recommend (no auto-dispatch).

Owner order 2026-12-17: (1) Hub task events auto-record who got the
task, whether it succeeded, rework count and duration; (2) per task
type, per agent success rate + speed, recomputed on read over a
rolling window (weekly view = window_days=7), sample size always
shown, small samples never hard-ranked; (3) recommend assignees for
a new task type by score -- a human/coordinator still approves the
dispatch. This module never creates or assigns tasks.
"""
from datetime import datetime, timedelta, timezone

from app import storage as db

MIN_SAMPLE = 3
EVENTS = ("dispatched", "completed", "failed", "returned", "rework")


def _now():
    return datetime.now(timezone.utc)


def ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS dispatch_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            task_type TEXT NOT NULL DEFAULT 'REQUIRED',
            event TEXT NOT NULL,
            duration_s REAL,
            rework_count INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'hub',
            external_id TEXT NOT NULL DEFAULT '',
            verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )"""
    )
    # Backfill dedup: same source row imported twice counts once.
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_dispatch_ledger_dedup "
        "ON dispatch_ledger (tenant_id, source, external_id, event) "
        "WHERE external_id != ''"
    )
    # Older DBs created before source/external_id existed.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatch_ledger)")}
    for col, ddl in (("source", "TEXT NOT NULL DEFAULT 'hub'"),
                     ("external_id", "TEXT NOT NULL DEFAULT ''")):
        if col not in cols:
            conn.execute(f"ALTER TABLE dispatch_ledger ADD COLUMN {col} {ddl}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dispatch_ledger_tenant "
        "ON dispatch_ledger (tenant_id, task_type, agent_id, created_at)"
    )


def record(tenant_id, task_id, agent_id, task_type, event,
           duration_s=None, rework_count=0, at=None):
    """Append one ledger row. Best-effort: scoring must never break
    dispatch, so failures are swallowed by callers via record_safe."""
    if event not in EVENTS:
        raise ValueError(f"unknown ledger event {event}")
    ts = (at or _now()).isoformat()
    with db.connect() as conn:
        ensure_table(conn)
        conn.execute(
            "INSERT INTO dispatch_ledger (tenant_id, task_id, agent_id,"
            " task_type, event, duration_s, rework_count, verified,"
            " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (tenant_id, task_id, agent_id, task_type or "REQUIRED",
             event, duration_s, int(rework_count or 0), 1, ts),
        )
        conn.commit()


def record_safe(*args, **kwargs):
    try:
        record(*args, **kwargs)
    except Exception:
        pass


def record_task_event(task, event, at=None):
    """Record from a task dict; duration = created_at -> now for
    terminal events, rework = attempt_count."""
    duration = None
    if event in ("completed", "failed", "returned"):
        try:
            created = datetime.fromisoformat(task["created_at"])
            duration = max(0.0, ((at or _now()) - created).total_seconds())
        except Exception:
            duration = None
    record_safe(
        task["tenant_id"], task["task_id"], task["agent_id"],
        task.get("task_class") or "REQUIRED", event,
        duration_s=duration,
        rework_count=task.get("attempt_count") or 0, at=at,
    )


def _rows(tenant_id, window_days):
    since = (_now() - timedelta(days=window_days)).isoformat()
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "SELECT agent_id, task_type, event, duration_s, rework_count"
            " FROM dispatch_ledger WHERE tenant_id=? AND created_at>=?"
            " AND verified=1",
            (tenant_id, since),
        )
        return cur.fetchall()


def _weights():
    import os
    def _f(name, default):
        try:
            return float(os.environ.get(name, "") or default)
        except ValueError:
            return default
    return (_f("OCTOPUS_DISPATCH_W_SUCCESS", 0.7),
            _f("OCTOPUS_DISPATCH_W_SPEED", 0.3),
            _f("OCTOPUS_DISPATCH_W_REWORK", 0.05))


def scores(tenant_id, window_days=7, task_type=None):
    """Per (task_type, agent) score table over the rolling window."""
    agg = {}
    for agent_id, ttype, event, duration_s, rework in _rows(tenant_id, window_days):
        if task_type and ttype != task_type:
            continue
        a = agg.setdefault((ttype, agent_id), {
            "task_type": ttype, "agent_id": agent_id, "dispatched": 0,
            "completed": 0, "failed": 0, "returned": 0, "rework": 0,
            "_durations": [],
        })
        if event in a:
            a[event] += 1
        if event == "completed" and duration_s is not None:
            a["_durations"].append(duration_s)
    out = []
    for a in agg.values():
        decided = a["completed"] + a["failed"] + a["returned"]
        durations = sorted(a.pop("_durations"))
        median = durations[len(durations) // 2] if durations else None
        a["sample"] = decided
        a["success_rate"] = round(a["completed"] / decided, 4) if decided else None
        a["median_duration_s"] = median
        a["enough_sample"] = decided >= MIN_SAMPLE
        # Score only with enough sample: success dominates, rework and
        # slowness penalize. Insufficient sample -> score None, no rank.
        if a["enough_sample"]:
            speed = 1.0 / (1.0 + (median or 0) / 3600.0)
            w_ok, w_speed, w_rework = _weights()
            a["score"] = round(
                w_ok * a["success_rate"] + w_speed * speed
                - w_rework * min(a["rework"], 5), 4)
        else:
            a["score"] = None
        out.append(a)
    out.sort(key=lambda x: (x["task_type"], x["score"] is None,
                            -(x["score"] or 0), x["agent_id"]))
    return {"window_days": window_days, "min_sample": MIN_SAMPLE,
            "generated_at": _now().isoformat(), "scores": out}


def recommend(tenant_id, task_type, window_days=28, limit=5):
    """Ranked recommendation only; caller/coordinator approves and
    dispatches. Agents without enough sample are listed separately,
    never hard-ranked above scored agents."""
    table = scores(tenant_id, window_days=window_days, task_type=task_type)
    ranked = [s for s in table["scores"] if s["score"] is not None]
    unranked = [s for s in table["scores"] if s["score"] is None]
    return {
        "task_type": task_type, "window_days": window_days,
        "auto_dispatch": False,
        "recommendations": ranked[:limit],
        "insufficient_sample": unranked,
        "note": "recommendation only; coordinator approval required "
                "before dispatch",
    }


def import_history(tenant_id, rows):
    """Backfill from historical boards (Feishu/Notion/Crosswalk/...).

    Each row: {source, external_id, agent_id, task_type, event,
    created_at, duration_s?, rework_count?}. Accuracy rules: source is
    stored verbatim; rows missing agent/event/time are rejected and
    reported, never guessed; unknown outcome stays unknown (no row
    invented); re-importing the same (source, external_id, event)
    dedups via the unique index. Returns counts + rejected reasons.

    Owner order 2026-12-17: historical data is verified against its
    source before it is recorded or counted. Import therefore accepts
    only rows explicitly marked verified=true (checked row by row
    against the original board/message); unverified rows are rejected
    and reported, never stored, and scoring reads verified rows only.
    A placeholder task_type (REQUIRED/empty) is an unverified claim
    and is likewise rejected: label honestly (e.g. unclassified).
    """
    imported = deduped = 0
    rejected = []
    with db.connect() as conn:
        ensure_table(conn)
        for i, row in enumerate(rows or []):
            source = str(row.get("source") or "").strip()
            external_id = str(row.get("external_id") or "").strip()
            agent_id = str(row.get("agent_id") or "").strip()
            event = str(row.get("event") or "").strip()
            created_at = str(row.get("created_at") or "").strip()
            if not (source and external_id and agent_id and created_at):
                rejected.append({"index": i, "reason": "missing source/external_id/agent_id/created_at"})
                continue
            if row.get("verified") is not True:
                rejected.append({"index": i, "reason": "unverified row; verify against source before import"})
                continue
            if str(row.get("task_type") or "").strip() in ("", "REQUIRED"):
                rejected.append({"index": i, "reason": "unverified task_type placeholder; label honestly"})
                continue
            if event not in EVENTS:
                rejected.append({"index": i, "reason": f"unknown event {event!r}; outcome unknown, not guessed"})
                continue
            try:
                datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            except ValueError:
                rejected.append({"index": i, "reason": "unparseable created_at"})
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO dispatch_ledger (tenant_id, task_id,"
                " agent_id, task_type, event, duration_s, rework_count,"
                " source, external_id, verified, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (tenant_id, external_id, agent_id,
                 str(row.get("task_type") or "REQUIRED"), event,
                 row.get("duration_s"), int(row.get("rework_count") or 0),
                 source, external_id, 1, created_at),
            )
            if cur.rowcount:
                imported += 1
            else:
                deduped += 1
        conn.commit()
    return {"imported": imported, "deduped": deduped,
            "rejected": rejected}
