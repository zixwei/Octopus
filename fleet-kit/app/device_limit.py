"""Anti-crack 4a: device limit + takeover confirmation (Hub side).

Design: anti-crack-4a-design.md (zuse, muse定版). Seven points settled
at implementation (yuse conditional PASS):
1. Counting: per account (tenant_id), shared across all agents;
   only confirmed devices with device_status in (active, limited)
   count. Pending/unbound/suspended do not; unbind frees a slot at
   once; devices inactive >= DEVICE_INACTIVE_RELEASE_DAYS (default
   90, tunable) are released. Limit = DEVICE_LIMIT_MAX (default 3).
2. Device identity anti-bypass: runner_id alone is forgeable, so a
   confirmed device must present the device_token issued at
   confirmation (only its SHA-256 hash is stored). A forged runner_id
   without the token is treated as an unconfirmed stranger: it cannot
   refresh/take over the confirmed row. Client fingerprint is a signal
   only; strong attestation is 3c (Play Integrity/App Attest).
3. Confirmation strength: tenant-admin credential (account confirm) or
   an already-confirmed sibling device presenting its device_token
   (old-device confirm). An agent credential alone cannot confirm.
4. Concurrency: count+insert runs in one BEGIN IMMEDIATE transaction,
   so parallel registrations cannot both pass the limit.
5. Thresholds: >2 distinct new devices first seen in rolling 24h
   per account -> warn (DEVICE_ANOMALY_WARN); >3 -> new devices
   refused (DEVICE_ANOMALY_LIMITED), confirmed devices unaffected.
   Location signal is UNKNOWN and never triggers alone.
6. Legacy migration: exemption is an explicit runner list
   (DEVICE_LEGACY_EXEMPT_RUNNERS) expiring DEVICE_LEGACY_EXEMPT_UNTIL
   (default 2027-01-21, 30d from 2026-12-22); after expiry the
   exemption lapses automatically and confirmation is required.
7. Audit/unfreeze: bind/refuse/unbind/suspend/unfreeze all land in
   device_events. Unfreeze needs account confirmation + admin appeal
   handling within DEVICE_UNFREEZE_SLA_HOURS (default 24h, overdue
   appeals escalate to admin); anomaly counters reset on unfreeze;
   members are suspended, never account-banned.

Gate default OFF (config.DEVICE_LIMIT_ENABLED), same launch pattern
as the 1a entitlement gate; enabling is a public-beta step.
"""
import hashlib
import secrets as _secrets
from datetime import datetime, timedelta, timezone

from app import config
from app import storage as db

LIMIT_CODE = "DEVICE_LIMIT_EXCEEDED"
WARN_CODE = "DEVICE_ANOMALY_WARN"
ANOMALY_LIMIT_CODE = "DEVICE_ANOMALY_LIMITED"
PENDING_CODE = "DEVICE_CONFIRMATION_REQUIRED"
SUSPENDED_CODE = "DEVICE_SUSPENDED"
FORGED_CODE = "DEVICE_TOKEN_INVALID"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _audit(conn, tenant_id, agent_id, runner_id, event, code, now_iso):
    conn.execute(
        "INSERT INTO device_events (tenant_id, agent_id, runner_id, "
        "event, reason_code, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, agent_id, runner_id, event, code, now_iso),
    )


def _confirmed_count(conn, tenant_id, agent_id=None) -> int:
    # Per account: all agents of the tenant share one quota.
    row = conn.execute(
        "SELECT COUNT(*) FROM agent_runners WHERE tenant_id=? AND "
        "confirmed_at IS NOT NULL AND "
        "device_status IN ('active','limited')",
        (tenant_id,),
    ).fetchone()
    return int(row[0])


def _release_inactive(conn, tenant_id, now) -> None:
    cutoff = (now - timedelta(
        days=config.DEVICE_INACTIVE_RELEASE_DAYS)).isoformat()
    rows = conn.execute(
        "SELECT agent_id, runner_id FROM agent_runners WHERE "
        "tenant_id=? AND confirmed_at IS NOT NULL AND device_status "
        "IN ('active','limited') AND last_seen_at < ?",
        (tenant_id, cutoff)).fetchall()
    for r in rows:
        conn.execute(
            "UPDATE agent_runners SET device_status='unbound', "
            "confirmed_at=NULL, device_token_hash='', is_active=0, "
            "updated_at=? WHERE tenant_id=? AND runner_id=?",
            (now.isoformat(), tenant_id, r["runner_id"]))
        _audit(conn, tenant_id, r["agent_id"], r["runner_id"],
               "inactive_released", "", now.isoformat())


def _legacy_exempt(runner_id, now) -> bool:
    return (runner_id in config.DEVICE_LEGACY_EXEMPT_RUNNERS
            and now.date().isoformat()
            <= config.DEVICE_LEGACY_EXEMPT_UNTIL)


def _new_in_24h(conn, tenant_id, agent_id, now) -> int:
    since = (now - timedelta(hours=24)).isoformat()
    # Anomaly counters reset on unfreeze (muse定版 point 7).
    row = conn.execute(
        "SELECT MAX(created_at) FROM device_events WHERE tenant_id=? "
        "AND event='unfrozen'", (tenant_id,)).fetchone()
    if row and row[0] and row[0] > since:
        since = row[0]
    row = conn.execute(
        "SELECT COUNT(*) FROM agent_runners WHERE tenant_id=? AND "
        "first_seen_at > ?",
        (tenant_id, since),
    ).fetchone()
    return int(row[0])


def _sibling_confirmed(conn, tenant_id, agent_id, runner_id, token) -> bool:
    if not runner_id or not token:
        return False
    row = conn.execute(
        "SELECT device_token_hash FROM agent_runners WHERE tenant_id=? "
        "AND runner_id=? AND confirmed_at IS NOT NULL "
        "AND device_status IN ('active','limited')",
        (tenant_id, runner_id),
    ).fetchone()
    return bool(row and row[0] and _secrets.compare_digest(
        row[0], _hash_token(token)))


def register_device(*, tenant_id, agent_id, runner_id, device_name="",
                    os_name="", workspace_path="", repo="", branch="",
                    commit_sha="", takeover=True, device_token="",
                    confirm_with_runner_id="", confirm_with_token="",
                    account_confirmed=False) -> dict:
    """Returns {decision, reason_code, runner, device_token?}.
    decision: allowed | pending | refused."""
    now = _now()
    now_iso = now.isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            existing = conn.execute(
                "SELECT * FROM agent_runners WHERE tenant_id=? AND "
                "runner_id=?", (tenant_id, runner_id)).fetchone()
            if existing and existing["agent_id"] != agent_id:
                raise ValueError(
                    f"runner_id {runner_id!r} is already registered "
                    "to another agent")
            _release_inactive(conn, tenant_id, now)
            if existing:
                existing = conn.execute(
                    "SELECT * FROM agent_runners WHERE tenant_id=? AND "
                    "runner_id=?", (tenant_id, runner_id)).fetchone()
            if (existing and existing["confirmed_at"]
                    and not existing["device_token_hash"]
                    and not _legacy_exempt(runner_id, now)):
                # Tokenless confirmed = legacy exemption; unlisted or
                # expired exemption lapses, confirmation required.
                conn.execute(
                    "UPDATE agent_runners SET confirmed_at=NULL, "
                    "device_status='pending', updated_at=? WHERE "
                    "tenant_id=? AND runner_id=?",
                    (now_iso, tenant_id, runner_id))
                _audit(conn, tenant_id, agent_id, runner_id,
                       "legacy_exemption_expired", PENDING_CODE, now_iso)
                existing = conn.execute(
                    "SELECT * FROM agent_runners WHERE tenant_id=? AND "
                    "runner_id=?", (tenant_id, runner_id)).fetchone()
            if existing and existing["device_status"] == "suspended":
                _audit(conn, tenant_id, agent_id, runner_id,
                       "register_refused", SUSPENDED_CODE, now_iso)
                conn.commit()
                return {"decision": "refused",
                        "reason_code": SUSPENDED_CODE, "runner": None}
            if existing and existing["confirmed_at"]:
                stored = existing["device_token_hash"] or ""
                # Exempt legacy rows have no token yet: first
                # presentation binds one (explicit-list exemption).
                if stored and not (device_token and _secrets.compare_digest(
                        stored, _hash_token(device_token))):
                    _audit(conn, tenant_id, agent_id, runner_id,
                           "register_refused", FORGED_CODE, now_iso)
                    conn.commit()
                    return {"decision": "refused",
                            "reason_code": FORGED_CODE, "runner": None}
                issued = None
                if not stored:
                    issued = _secrets.token_urlsafe(32)
                    conn.execute(
                        "UPDATE agent_runners SET device_token_hash=? "
                        "WHERE tenant_id=? AND runner_id=?",
                        (_hash_token(issued), tenant_id, runner_id))
                if takeover:
                    conn.execute(
                        "UPDATE agent_runners SET is_active=0, "
                        "updated_at=? WHERE tenant_id=? AND agent_id=? "
                        "AND runner_id!=?",
                        (now_iso, tenant_id, agent_id, runner_id))
                conn.execute(
                    "UPDATE agent_runners SET device_name=?, os_name=?, "
                    "workspace_path=?, repo=?, branch=?, commit_sha=?, "
                    "status='online', is_active=?, last_seen_at=?, "
                    "updated_at=? WHERE tenant_id=? AND runner_id=?",
                    (device_name, os_name, workspace_path, repo, branch,
                     commit_sha, 1 if takeover else 0, now_iso, now_iso,
                     tenant_id, runner_id))
                _audit(conn, tenant_id, agent_id, runner_id,
                       "register_allowed", "", now_iso)
                conn.commit()
                out = {"decision": "allowed", "reason_code": "",
                       "runner": db.get_agent_runner(tenant_id, runner_id)}
                if issued:
                    out["device_token"] = issued
                return out

            # New (or still-pending) device.
            churn = _new_in_24h(conn, tenant_id, agent_id, now)
            if not existing:
                churn += 1  # this device is about to be first seen
            if churn > config.DEVICE_ANOMALY_LIMIT_24H:
                _audit(conn, tenant_id, agent_id, runner_id,
                       "register_refused", ANOMALY_LIMIT_CODE, now_iso)
                conn.commit()
                return {"decision": "refused",
                        "reason_code": ANOMALY_LIMIT_CODE, "runner": None}
            warn = WARN_CODE if churn > config.DEVICE_ANOMALY_WARN_24H else ""
            confirmed = account_confirmed or _sibling_confirmed(
                conn, tenant_id, agent_id,
                confirm_with_runner_id, confirm_with_token)
            if confirmed and _confirmed_count(
                    conn, tenant_id, agent_id) >= config.DEVICE_LIMIT_MAX:
                _audit(conn, tenant_id, agent_id, runner_id,
                       "register_refused", LIMIT_CODE, now_iso)
                conn.commit()
                return {"decision": "refused", "reason_code": LIMIT_CODE,
                        "runner": None}
            issued = _secrets.token_urlsafe(32) if confirmed else None
            status = "active" if confirmed else "pending"
            if existing:
                conn.execute(
                    "UPDATE agent_runners SET device_name=?, os_name=?, "
                    "workspace_path=?, repo=?, branch=?, commit_sha=?, "
                    "device_status=?, confirmed_at=?, "
                    "device_token_hash=?, last_seen_at=?, updated_at=? "
                    "WHERE tenant_id=? AND runner_id=?",
                    (device_name, os_name, workspace_path, repo, branch,
                     commit_sha, status,
                     now_iso if confirmed else None,
                     _hash_token(issued) if issued else "",
                     now_iso, now_iso, tenant_id, runner_id))
            else:
                conn.execute(
                    "INSERT INTO agent_runners (runner_id, tenant_id, "
                    "agent_id, device_name, os_name, workspace_path, "
                    "repo, branch, commit_sha, status, is_active, "
                    "last_seen_at, created_at, updated_at, account_id, "
                    "first_seen_at, confirmed_at, device_status, "
                    "device_token_hash) VALUES (?,?,?,?,?,?,?,?,?,"
                    "'online',0,?,?,?,?,?,?,?,?)",
                    (runner_id, tenant_id, agent_id, device_name, os_name,
                     workspace_path, repo, branch, commit_sha,
                     now_iso, now_iso, now_iso, tenant_id, now_iso,
                     now_iso if confirmed else None, status,
                     _hash_token(issued) if issued else ""))
            _audit(conn, tenant_id, agent_id, runner_id,
                   "register_allowed" if confirmed else "register_pending",
                   warn, now_iso)
            conn.commit()
            out = {
                "decision": "allowed" if confirmed else "pending",
                "reason_code": warn if confirmed else PENDING_CODE,
                "runner": db.get_agent_runner(tenant_id, runner_id),
            }
            if issued:
                out["device_token"] = issued
            return out
        except Exception:
            conn.rollback()
            raise


def confirm_device(*, tenant_id, agent_id, runner_id,
                   confirm_with_runner_id="", confirm_with_token="",
                   account_confirmed=False) -> dict:
    now_iso = _now().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _release_inactive(conn, tenant_id, _now())
            row = conn.execute(
                "SELECT * FROM agent_runners WHERE tenant_id=? AND "
                "runner_id=? AND agent_id=?",
                (tenant_id, runner_id, agent_id)).fetchone()
            if not row:
                conn.rollback()
                return {"decision": "refused", "reason_code": "NOT_FOUND"}
            if row["device_status"] == "suspended":
                conn.rollback()
                return {"decision": "refused",
                        "reason_code": SUSPENDED_CODE}
            if not (account_confirmed or _sibling_confirmed(
                    conn, tenant_id, agent_id,
                    confirm_with_runner_id, confirm_with_token)):
                conn.rollback()
                return {"decision": "refused",
                        "reason_code": PENDING_CODE}
            if not row["confirmed_at"] and _confirmed_count(
                    conn, tenant_id, agent_id) >= config.DEVICE_LIMIT_MAX:
                _audit(conn, tenant_id, agent_id, runner_id,
                       "confirm_refused", LIMIT_CODE, now_iso)
                conn.commit()
                return {"decision": "refused", "reason_code": LIMIT_CODE}
            issued = _secrets.token_urlsafe(32)
            conn.execute(
                "UPDATE agent_runners SET device_status='active', "
                "confirmed_at=COALESCE(confirmed_at, ?), "
                "device_token_hash=?, updated_at=? WHERE tenant_id=? "
                "AND runner_id=?",
                (now_iso, _hash_token(issued), now_iso,
                 tenant_id, runner_id))
            _audit(conn, tenant_id, agent_id, runner_id,
                   "confirmed", "", now_iso)
            conn.commit()
            return {"decision": "allowed", "reason_code": "",
                    "device_token": issued,
                    "runner": db.get_agent_runner(tenant_id, runner_id)}
        except Exception:
            conn.rollback()
            raise


def unbind_device(*, tenant_id, agent_id, runner_id,
                  account_confirmed=False, confirm_with_runner_id="",
                  confirm_with_token="") -> dict:
    now_iso = _now().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if not (account_confirmed or _sibling_confirmed(
                    conn, tenant_id, agent_id,
                    confirm_with_runner_id, confirm_with_token)):
                conn.rollback()
                return {"decision": "refused",
                        "reason_code": PENDING_CODE}
            cur = conn.execute(
                "UPDATE agent_runners SET device_status='unbound', "
                "confirmed_at=NULL, device_token_hash='', is_active=0, "
                "updated_at=? WHERE tenant_id=? AND runner_id=? AND "
                "agent_id=?",
                (now_iso, tenant_id, runner_id, agent_id))
            if cur.rowcount == 0:
                conn.rollback()
                return {"decision": "refused", "reason_code": "NOT_FOUND"}
            _audit(conn, tenant_id, agent_id, runner_id,
                   "unbound", "", now_iso)
            conn.commit()
            return {"decision": "allowed", "reason_code": ""}
        except Exception:
            conn.rollback()
            raise


def set_suspended(*, tenant_id, agent_id, runner_id, suspended: bool,
                  account_confirmed=False) -> dict:
    """Suspend / unfreeze. Admin (account) only; audit recorded."""
    if not account_confirmed:
        return {"decision": "refused", "reason_code": PENDING_CODE}
    now_iso = _now().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur = conn.execute(
                "UPDATE agent_runners SET device_status=?, "
                "is_active=CASE WHEN ? THEN 0 ELSE is_active END, "
                "updated_at=? WHERE tenant_id=? AND runner_id=? AND "
                "agent_id=?",
                ("suspended" if suspended else "active",
                 1 if suspended else 0, now_iso,
                 tenant_id, runner_id, agent_id))
            if cur.rowcount == 0:
                conn.rollback()
                return {"decision": "refused", "reason_code": "NOT_FOUND"}
            _audit(conn, tenant_id, agent_id, runner_id,
                   "suspended" if suspended else "unfrozen", "", now_iso)
            conn.commit()
            return {"decision": "allowed", "reason_code": ""}
        except Exception:
            conn.rollback()
            raise


def request_unfreeze(*, tenant_id, agent_id, runner_id, **_kw) -> dict:
    """Appeal entry: any credential may appeal a suspension; admin
    must handle within DEVICE_UNFREEZE_SLA_HOURS or it escalates."""
    now_iso = _now().isoformat()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT device_status FROM agent_runners WHERE "
                "tenant_id=? AND runner_id=? AND agent_id=?",
                (tenant_id, runner_id, agent_id)).fetchone()
            if not row:
                conn.rollback()
                return {"decision": "refused", "reason_code": "NOT_FOUND"}
            if row["device_status"] != "suspended":
                conn.rollback()
                return {"decision": "refused",
                        "reason_code": "NOT_SUSPENDED"}
            _audit(conn, tenant_id, agent_id, runner_id,
                   "unfreeze_requested", "", now_iso)
            conn.commit()
            return {"decision": "allowed", "reason_code": "",
                    "sla_hours": config.DEVICE_UNFREEZE_SLA_HOURS}
        except Exception:
            conn.rollback()
            raise


def _account_confirmed(tenant_id) -> int:
    with db.connect() as conn:
        return _confirmed_count(conn, tenant_id)


def device_status(tenant_id, agent_id) -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT runner_id, device_name, device_status, "
            "first_seen_at, confirmed_at, last_seen_at FROM "
            "agent_runners WHERE tenant_id=? AND agent_id=? ORDER BY "
            "first_seen_at", (tenant_id, agent_id)).fetchall()
        events = conn.execute(
            "SELECT runner_id, event, reason_code, created_at FROM "
            "device_events WHERE tenant_id=? AND agent_id=? ORDER BY "
            "id DESC LIMIT 50", (tenant_id, agent_id)).fetchall()
    appeals = []
    for e in events:
        if e["event"] == "unfreeze_requested":
            age_h = (_now() - datetime.fromisoformat(
                e["created_at"])).total_seconds() / 3600
            appeals.append({
                "runner_id": e["runner_id"],
                "requested_at": e["created_at"],
                "sla_hours": config.DEVICE_UNFREEZE_SLA_HOURS,
                "escalated_to_admin":
                    age_h > config.DEVICE_UNFREEZE_SLA_HOURS})
    return {
        "unfreeze_appeals": appeals,
        "limit": config.DEVICE_LIMIT_MAX,
        "enabled": config.DEVICE_LIMIT_ENABLED,
        "confirmed": _account_confirmed(tenant_id),
        "devices": [dict(r) for r in rows],
        "events": [dict(r) for r in events],
    }
