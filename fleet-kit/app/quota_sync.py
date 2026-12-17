"""External account quota sync + smart account switching.

Idea borrowed (not code) from multi-agent account managers: keep a
fresh remaining-quota snapshot per agent account and, all else equal,
prefer the account with the most quota left. Octopus only *syncs*
snapshots that the tenant obtained through an official or otherwise
authorized interface (official API, official dashboard export, an
authorized connector, or a manually verified reading). This module
never calls a provider, never reverse-engineers a private interface,
and never stores credentials: rows carrying secret-shaped fields are
rejected outright.

Freshness rules (unknown stays unknown, never guessed):
- A snapshot older than the TTL (env OCTOPUS_QUOTA_TTL_HOURS, default
  24h) is stale: shown with its age, excluded from scoring/picking.
- A snapshot observed before its reset_at, read after that reset, is
  stale for the same reason: the quota reset, the new remainder is
  unknown until the next sync.
- No snapshot at all -> status "unknown", no bonus, no penalty.
- A fresh snapshot at zero -> "exhausted": the agent is moved out of
  the recommendation list into blocked_by_quota (smart switch away),
  still visible to the coordinator, who approves every dispatch.
"""
import math
import os
from datetime import datetime, timedelta, timezone

from app import storage as db

SOURCES = ("official_api", "official_dashboard_export",
           "authorized_connector", "manual_verified")
MAX_ROWS = 200
MAX_AMOUNT = 10 ** 15
MAX_TEXT = 128
FUTURE_SKEW = timedelta(minutes=5)
_SECRET_HINTS = ("token", "secret", "password", "passwd", "cookie",
                 "api_key", "apikey", "credential", "auth")


def _now():
    return datetime.now(timezone.utc)


def _ttl():
    try:
        hours = float(os.environ.get("OCTOPUS_QUOTA_TTL_HOURS", "") or 24)
    except (ValueError, OverflowError):
        hours = 24.0
    if not math.isfinite(hours):
        hours = 24.0
    return timedelta(hours=max(1.0, min(720.0, hours)))


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _amount_ok(value):
    # Bound before isfinite: isfinite(10**400) raises OverflowError.
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= MAX_AMOUNT
            and math.isfinite(value))


def ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS quota_snapshots (
            tenant_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            account_ref TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL,
            remaining REAL,
            quota_limit REAL,
            remaining_ratio REAL NOT NULL,
            unit TEXT NOT NULL DEFAULT '',
            reset_at TEXT,
            observed_at TEXT NOT NULL,
            synced_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, agent_id, account_ref)
        )"""
    )


def _validate(row, tenant_id, now):
    """Return (fields, reason). Exactly one of the two is set."""
    if not isinstance(row, dict):
        return None, "row must be an object"
    for key in row:
        lowered = str(key).lower()
        if any(hint in lowered for hint in _SECRET_HINTS):
            return None, ("secret-shaped field refused: quota sync "
                          "never carries credentials")
    fields = {}
    for name in ("agent_id", "account_ref", "provider", "source", "unit"):
        value = row.get(name)
        if value is not None and not isinstance(value, str):
            return None, f"{name} must be a string"
        fields[name] = (value or "").strip()
        if len(fields[name]) > MAX_TEXT:
            return None, f"{name} too long"
    if not fields["agent_id"] or not fields["account_ref"]:
        return None, "missing agent_id/account_ref"
    if fields["source"] not in SOURCES:
        return None, (f"source {fields['source']!r} not in allowlist "
                      f"{list(SOURCES)}; only official/authorized "
                      "quota interfaces may sync")
    if db.get_agent(fields["agent_id"], tenant_id) is None:
        return None, "agent_id is not an agent of this tenant"
    remaining, limit, ratio = (row.get("remaining"), row.get("limit"),
                               row.get("remaining_ratio"))
    if ratio is not None:
        if not _amount_ok(ratio) or ratio > 1:
            return None, "remaining_ratio must be a number in [0, 1]"
        ratio = float(ratio)
    if remaining is not None and not _amount_ok(remaining):
        return None, "remaining must be a finite number >= 0"
    if limit is not None and (not _amount_ok(limit) or limit <= 0):
        return None, "limit must be a finite number > 0"
    if remaining is not None and limit is not None:
        if remaining > limit:
            return None, "remaining exceeds limit"
        derived = remaining / limit
        if ratio is not None and abs(ratio - derived) > 0.01:
            return None, "remaining_ratio disagrees with remaining/limit"
        ratio = derived
    if ratio is None:
        return None, ("need remaining_ratio, or remaining + limit; "
                      "unknown quota is not guessed")
    if (remaining is not None or limit is not None) and not fields["unit"]:
        return None, "unit required with remaining/limit amounts"
    observed = _parse_ts(row.get("observed_at"))
    if observed is None:
        return None, "observed_at must be an ISO timestamp"
    if observed > now + FUTURE_SKEW:
        return None, "observed_at is in the future"
    reset = None
    if row.get("reset_at") is not None:
        reset = _parse_ts(row.get("reset_at"))
        if reset is None:
            return None, "reset_at must be an ISO timestamp or null"
    fields.update({
        "remaining": float(remaining) if remaining is not None else None,
        "quota_limit": float(limit) if limit is not None else None,
        "remaining_ratio": round(ratio, 6),
        "observed_at": observed,
        "reset_at": reset,
    })
    return fields, None


def sync(tenant_id, rows, now=None):
    """Upsert quota snapshots. Tenant-admin only at the route layer:
    a snapshot moves dispatch ranking, so an agent key must never
    write its own (or a rival's) quota. Per-row rejection, never a
    500 for the batch; an older observed_at never overwrites a newer
    snapshot (out-of-order syncs cannot rewind the truth)."""
    now = now or _now()
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        return {"synced": 0, "stale_ignored": 0,
                "rejected": [{"index": -1,
                              "reason": "rows must be a list"}]}
    if len(rows) > MAX_ROWS:
        return {"synced": 0, "stale_ignored": 0,
                "rejected": [{"index": -1,
                              "reason": f"at most {MAX_ROWS} rows"}]}
    synced = stale_ignored = 0
    rejected = []
    with db.connect() as conn:
        ensure_table(conn)
        for i, row in enumerate(rows):
            fields, reason = _validate(row, tenant_id, now)
            if reason:
                rejected.append({"index": i, "reason": reason})
                continue
            existing = conn.execute(
                "SELECT observed_at FROM quota_snapshots WHERE "
                "tenant_id=? AND agent_id=? AND account_ref=?",
                (tenant_id, fields["agent_id"],
                 fields["account_ref"])).fetchone()
            if existing:
                prev = _parse_ts(existing[0])
                if prev and fields["observed_at"] < prev:
                    stale_ignored += 1
                    continue
            conn.execute(
                "INSERT OR REPLACE INTO quota_snapshots (tenant_id,"
                " agent_id, account_ref, provider, source, remaining,"
                " quota_limit, remaining_ratio, unit, reset_at,"
                " observed_at, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (tenant_id, fields["agent_id"], fields["account_ref"],
                 fields["provider"], fields["source"],
                 fields["remaining"], fields["quota_limit"],
                 fields["remaining_ratio"], fields["unit"],
                 fields["reset_at"].isoformat()
                 if fields["reset_at"] else None,
                 fields["observed_at"].isoformat(), now.isoformat()),
            )
            synced += 1
        conn.commit()
    return {"synced": synced, "stale_ignored": stale_ignored,
            "rejected": rejected}


def _view(row, now, ttl):
    observed = _parse_ts(row["observed_at"])
    reset = _parse_ts(row["reset_at"]) if row["reset_at"] else None
    age_h = ((now - observed).total_seconds() / 3600.0
             if observed else None)
    fresh = observed is not None and (now - observed) <= ttl
    if fresh and reset and observed < reset <= now:
        fresh = False  # reset passed since reading: remainder unknown
    ratio = row["remaining_ratio"]
    if not fresh:
        status = "stale"
    elif ratio <= 0:
        status = "exhausted"
    else:
        status = "fresh"
    return {
        "agent_id": row["agent_id"],
        "account_ref": row["account_ref"],
        "provider": row["provider"],
        "source": row["source"],
        "status": status,
        # Scoring/picking only ever see a fresh ratio; a stale one is
        # shown separately and never silently ranked on.
        "remaining_ratio": ratio if fresh else None,
        "last_remaining_ratio": ratio,
        "remaining": row["remaining"] if fresh else None,
        "limit": row["quota_limit"],
        "unit": row["unit"],
        "reset_at": row["reset_at"],
        "observed_at": row["observed_at"],
        "age_hours": round(age_h, 3) if age_h is not None else None,
    }


def snapshots(tenant_id, now=None):
    now = now or _now()
    ttl = _ttl()
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "SELECT * FROM quota_snapshots WHERE tenant_id=? "
            "ORDER BY agent_id, account_ref", (tenant_id,))
        rows = [dict(r) for r in cur.fetchall()]
    views = [_view(r, now, ttl) for r in rows]
    return {"generated_at": now.isoformat(),
            "ttl_hours": ttl.total_seconds() / 3600.0,
            "snapshots": views}


def best_by_agent(tenant_id, now=None):
    """agent_id -> its best account view: highest fresh remaining
    ratio; an agent with only stale snapshots reports stale, with
    none reports nothing here (caller labels it unknown)."""
    best = {}
    for view in snapshots(tenant_id, now=now)["snapshots"]:
        cur = best.get(view["agent_id"])
        if cur is None:
            best[view["agent_id"]] = view
            continue
        cur_ratio = cur["remaining_ratio"]
        new_ratio = view["remaining_ratio"]
        if new_ratio is not None and (cur_ratio is None
                                      or new_ratio > cur_ratio):
            best[view["agent_id"]] = view
    return best


def pick_account(tenant_id, agent_id=None, now=None):
    """Smart switch recommendation: the fresh account with the most
    quota left (optionally within one agent's accounts). Ties go to
    the sooner reset (spend expiring quota first), then ids for
    determinism. Recommendation only; nothing is switched here."""
    views = [v for v in snapshots(tenant_id, now=now)["snapshots"]
             if v["status"] in ("fresh", "exhausted")
             and (agent_id is None or v["agent_id"] == agent_id)]
    usable = [v for v in views if v["status"] == "fresh"]
    usable.sort(key=lambda v: (-v["remaining_ratio"],
                               v["reset_at"] or "9999",
                               v["agent_id"], v["account_ref"]))
    return {
        "auto_switch": False,
        "pick": usable[0] if usable else None,
        "candidates": usable,
        "exhausted": [v for v in views if v["status"] == "exhausted"],
        "note": "recommendation only; coordinator approval required "
                "before switching accounts",
    }
