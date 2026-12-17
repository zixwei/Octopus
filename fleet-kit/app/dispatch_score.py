"""Dispatch score ledger: record, score, recommend (no auto-dispatch).

Owner order 2026-12-17: (1) Hub task events auto-record who got the
task, whether it succeeded, rework count and duration; (2) per task
type, per agent success rate + speed, recomputed on read over a
rolling window (weekly view = window_days=7), sample size always
shown, small samples never hard-ranked; (3) recommend assignees for
a new task type by score -- a human/coordinator still approves the
dispatch. This module never creates or assigns tasks.
"""
import math
from datetime import datetime, timedelta, timezone

from app import storage as db

MIN_SAMPLE = 3
EVENTS = ("dispatched", "completed", "failed", "returned", "rework")
# Import allowlist (F3): hub rows come only from real task events,
# never from import-history, so "hub" is deliberately absent.
IMPORT_SOURCES = ("crosswalk", "notion", "feishu", "google-drive",
                  "github", "telegram")
MAX_DURATION_S = 315576000.0  # 10 years; larger is bad input
MAX_REWORK = 1000000


def _duration_ok(value):
    """Finite duration in [0, MAX_DURATION_S]. Magnitude is bounded
    BEFORE math.isfinite: isfinite(10**400) raises OverflowError
    converting the int to float (B1), so huge ints must be rejected
    by comparison first. NaN fails the chained comparison."""
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= MAX_DURATION_S
            and math.isfinite(value))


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
    # Older DBs may predate any of these columns (F5/M2): add every
    # missing column first, then indexes that use them.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dispatch_ledger)")}
    for col, ddl in (("tenant_id", "TEXT NOT NULL DEFAULT ''"),
                     ("task_id", "TEXT NOT NULL DEFAULT ''"),
                     ("agent_id", "TEXT NOT NULL DEFAULT ''"),
                     ("task_type", "TEXT NOT NULL DEFAULT 'REQUIRED'"),
                     ("event", "TEXT NOT NULL DEFAULT ''"),
                     ("duration_s", "REAL"),
                     ("rework_count", "INTEGER NOT NULL DEFAULT 0"),
                     ("source", "TEXT NOT NULL DEFAULT 'hub'"),
                     ("external_id", "TEXT NOT NULL DEFAULT ''"),
                     ("verified", "INTEGER NOT NULL DEFAULT 0"),
                     ("created_at", "TEXT NOT NULL DEFAULT ''")):
        if col not in cols:
            conn.execute(f"ALTER TABLE dispatch_ledger ADD COLUMN {col} {ddl}")
    # Pre-existing hub rows are first-party observations: verified.
    conn.execute(
        "UPDATE dispatch_ledger SET verified=1 "
        "WHERE source='hub' AND verified=0")
    # Backfill dedup: same source row imported twice counts once.
    # M3: an old schema may hold duplicate dedup keys with no unique
    # index yet; collapse them (keep earliest) before creating it,
    # or CREATE UNIQUE INDEX crashes ensure_table.
    have_index = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' "
        "AND name='idx_dispatch_ledger_dedup'").fetchone()
    if not have_index:
        conn.execute(
            "DELETE FROM dispatch_ledger WHERE external_id != '' "
            "AND id NOT IN (SELECT MIN(id) FROM dispatch_ledger "
            "WHERE external_id != '' "
            "GROUP BY tenant_id, source, external_id, event)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_dispatch_ledger_dedup "
        "ON dispatch_ledger (tenant_id, source, external_id, event) "
        "WHERE external_id != ''"
    )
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
    terminal events, rework = attempt_count. Whole function is
    fail-safe (F4): scoring must never break dispatch, even on a
    malformed task dict."""
    try:
        if not isinstance(task, dict):
            return
        tenant_id = task.get("tenant_id")
        task_id = task.get("task_id")
        agent_id = task.get("agent_id")
        if not all(isinstance(v, str) and v
                   for v in (tenant_id, task_id, agent_id)):
            return
        duration = None
        if event in ("completed", "failed", "returned"):
            try:
                created = datetime.fromisoformat(task["created_at"])
                duration = max(
                    0.0, ((at or _now()) - created).total_seconds())
            except Exception:
                duration = None
        attempt = task.get("attempt_count") or 0
        if isinstance(attempt, bool) or not isinstance(attempt, int):
            attempt = 0
        record_safe(
            tenant_id, task_id, agent_id,
            task.get("task_class") or "REQUIRED", event,
            duration_s=duration,
            rework_count=max(0, min(attempt, MAX_REWORK)), at=at,
        )
    except Exception:
        pass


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


def _quota_weight():
    """Quota bonus weight; env value clamped to 0..10."""
    import os
    try:
        value = float(os.environ.get("OCTOPUS_DISPATCH_W_QUOTA", "") or 0.2)
    except (ValueError, OverflowError):
        return 0.2
    if not math.isfinite(value):
        return 0.2
    return max(0.0, min(10.0, value))


def _weights():
    import os
    def _f(name, default):
        try:
            value = float(os.environ.get(name, "") or default)
        except (ValueError, OverflowError):
            return default
        if not math.isfinite(value):
            return default
        # M1: finite-but-huge weights (1e308) sum to inf and break
        # JSON serialization tenant-wide; clamp to a sane range.
        return max(-10.0, min(10.0, value))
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
        # Poisoned-readback guard (F2): legacy/bad rows with text or
        # non-finite durations never 500 the whole tenant window.
        if event == "completed" and _duration_ok(duration_s):
            a["_durations"].append(float(duration_s))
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
            raw = (w_ok * a["success_rate"] + w_speed * speed
                   - w_rework * min(a["rework"], 5))
            a["score"] = round(raw, 4) if math.isfinite(raw) else None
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
    never hard-ranked above scored agents.

    Quota dimension (quota_sync): a fresh remaining-quota snapshot
    adds a transparent quota_bonus (env OCTOPUS_DISPATCH_W_QUOTA,
    default 0.2 x remaining_ratio) on top of the untouched base
    score; combined_score decides the order. Stale/unknown quota is
    neutral (no bonus, no penalty, labelled as such). A fresh
    exhausted snapshot moves the agent to blocked_by_quota instead
    of the recommendation list -- smart switch away from a dry
    account, still visible, never auto-dispatched."""
    from app import quota_sync

    table = scores(tenant_id, window_days=window_days, task_type=task_type)
    quota_degraded = False
    quota_error = None
    try:
        quota_by_agent = quota_sync.best_by_agent(tenant_id)
        if getattr(quota_by_agent, "degraded_count", 0):
            quota_degraded = True
            quota_error = getattr(quota_by_agent,
                                  "degraded_error", None) \
                or "quota snapshot degraded"
    except Exception as exc:
        # Fail visible, not silent: agents fall back to unknown
        # quota (no bonus, no block) but the response says the
        # quota read degraded instead of pretending unknown is truth.
        quota_by_agent = {}
        quota_degraded = True
        quota_error = f"quota lookup failed: {type(exc).__name__}"
    w_quota = _quota_weight()
    ranked, unranked, blocked = [], [], []
    for entry in table["scores"]:
        quota = quota_by_agent.get(entry["agent_id"]) or {
            "status": "unknown", "remaining_ratio": None,
            "degraded": quota_degraded, "error": quota_error}
        entry["quota"] = quota
        if quota.get("degraded"):
            quota_degraded = True
            quota_error = quota_error or quota.get("error")
        ratio = quota.get("remaining_ratio")
        # Defensive: a fresh label with a non-finite/out-of-range
        # ratio earns no bonus and flags the response degraded.
        ratio_ok = (isinstance(ratio, (int, float))
                    and not isinstance(ratio, bool)
                    and math.isfinite(ratio) and 0.0 <= ratio <= 1.0)
        if quota.get("status") == "fresh" and not ratio_ok:
            quota_degraded = True
            quota_error = quota_error or "quota ratio invalid"
        bonus = (round(w_quota * ratio, 4)
                 if quota.get("status") == "fresh" and ratio_ok
                 else 0.0)
        entry["quota_bonus"] = bonus
        entry["combined_score"] = (
            round(entry["score"] + bonus, 4)
            if entry["score"] is not None else None)
        if quota.get("status") == "exhausted":
            blocked.append(entry)
        elif entry["score"] is not None:
            ranked.append(entry)
        else:
            unranked.append(entry)
    ranked.sort(key=lambda x: (-x["combined_score"], x["agent_id"]))
    return {
        "task_type": task_type, "window_days": window_days,
        "auto_dispatch": False,
        "quota_weight": w_quota,
        "quota_degraded": quota_degraded,
        "quota_error": quota_error,
        "recommendations": ranked[:limit],
        "insufficient_sample": unranked,
        "blocked_by_quota": blocked,
        "note": "recommendation only; coordinator approval required "
                "before dispatch",
    }


def import_history(tenant_id, rows):
    """Backfill from historical boards (Feishu/Notion/Crosswalk/...).

    Each row: {source, external_id, agent_id, task_type, event,
    created_at, duration_s?, rework_count?}. Accuracy rules: source
    must be in IMPORT_SOURCES (hub rejected: live events only);
    bad-shaped rows are rejected per-row, never 500 the batch;
    rows missing agent/event/time are rejected and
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
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return {"imported": 0, "deduped": 0,
                "rejected": [{"index": -1,
                              "reason": "rows must be a list"}]}
    with db.connect() as conn:
        ensure_table(conn)
        for i, row in enumerate(rows):
            reason = None
            if not isinstance(row, dict):
                rejected.append({"index": i,
                                 "reason": "row must be an object"})
                continue
            fields = {}
            for name in ("source", "external_id", "agent_id",
                         "task_type", "event", "created_at"):
                value = row.get(name)
                if value is not None and not isinstance(value, str):
                    reason = f"{name} must be a string"
                    break
                fields[name] = (value or "").strip()
            if reason:
                rejected.append({"index": i, "reason": reason})
                continue
            source = fields["source"]
            external_id = fields["external_id"]
            agent_id = fields["agent_id"]
            task_type = fields["task_type"]
            event = fields["event"]
            created_at = fields["created_at"]
            if not (source and external_id and agent_id and created_at):
                rejected.append({"index": i, "reason": "missing source/external_id/agent_id/created_at"})
                continue
            if source == "hub":
                rejected.append({"index": i, "reason": "hub rows come only from real task events, not import"})
                continue
            if source not in IMPORT_SOURCES:
                rejected.append({"index": i, "reason": f"source {source!r} not in allowlist {list(IMPORT_SOURCES)}"})
                continue
            if row.get("verified") is not True:
                rejected.append({"index": i, "reason": "unverified row; verify against source before import"})
                continue
            if task_type in ("", "REQUIRED"):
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
            duration_s = row.get("duration_s")
            if duration_s is not None:
                if not _duration_ok(duration_s):
                    rejected.append({"index": i, "reason": "duration_s must be a finite number >= 0 or null"})
                    continue
                duration_s = float(duration_s)
            rework_count = row.get("rework_count")
            if rework_count is None:
                rework_count = 0
            if (isinstance(rework_count, bool)
                    or not isinstance(rework_count, int)
                    or rework_count < 0 or rework_count > MAX_REWORK):
                rejected.append({"index": i, "reason": "rework_count must be an integer in range"})
                continue
            try:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO dispatch_ledger (tenant_id,"
                    " task_id, agent_id, task_type, event, duration_s,"
                    " rework_count, source, external_id, verified,"
                    " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (tenant_id, external_id, agent_id, task_type, event,
                     duration_s, rework_count, source, external_id, 1,
                     created_at),
                )
            except Exception:
                rejected.append({"index": i,
                                 "reason": "row rejected by storage"})
                continue
            if cur.rowcount:
                imported += 1
            else:
                deduped += 1
        conn.commit()
    return {"imported": imported, "deduped": deduped,
            "rejected": rejected}
