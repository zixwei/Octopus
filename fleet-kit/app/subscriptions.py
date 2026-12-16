"""Subscription admission review (card #c98gun, whitepaper v1.2 §3/§5.3/§12).

Membership is subscription-backed: an agent is admitted only against a
real paid subscription and stays Active only while it has one.

- D1: v1 calls no vendor API. Verification is manual (an admin checks the
  proof outside the Hub and deletes it; the Hub records who verified,
  when, and notes) plus an owner confirmation (approvals, operation
  agent.admit) at approve time.
- D5: this module is the periodic review, not a per-request check. It
  runs once when the Hub starts and then every
  AI_FLEET_SUBSCRIPTION_REVIEW_INTERVAL_HOURS (default 24).
- O2: after expires_at a member gets AI_FLEET_SUBSCRIPTION_GRACE_DAYS
  (default 3) of grace. Inside the grace the review does nothing; after
  it the member is suspended and the record moves to expired in one
  transaction (storage.transition_subscription_status). In the 7 days
  before expiry the review records subscription.expiring_soon.
- O5: Active members with no record at all are only reported
  (subscription.missing) unless AI_FLEET_SUBSCRIPTION_ENFORCE_UNRECORDED
  is explicitly enabled (migration guard, default off).
- O8: the demo tenant ("demo-tenant") is skipped entirely.
- D7: the system sender "console" is not a member and is never reported
  or suspended for lacking a subscription.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app import config
from app import observability as audit
from app import storage as db
# Module-level import is safe: app.messaging imports nothing from app, and
# app/registry/__init__.py already imports now_iso the same way.
from app.messaging import now_iso

logger = logging.getLogger(__name__)

DEMO_TENANT_ID = "demo-tenant"
# D7 reserved system senders: not members, hold no subscription.
RESERVED_SYSTEM_AGENT_IDS = ("console",)
EXPIRING_SOON_WINDOW = timedelta(days=7)


def _parse_iso(value):
    """registry._parse_iso, plus one rule (ruling 3): a value without an
    offset is taken as UTC. Without it, comparing with the aware Hub clock
    raises TypeError and one such row would abort the review for every
    tenant."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _review_expiry(tenant_id, now_dt, grace):
    for sub in db.list_subscriptions(tenant_id):
        if sub["status"] != "valid":
            continue
        agent_id = sub["agent_id"]
        expires = _parse_iso(sub["expires_at"])
        if expires is None:
            logger.warning(
                "subscription %s (agent %s, tenant %s) has unparseable expires_at %r; skipped",
                sub["subscription_id"], agent_id, tenant_id, sub["expires_at"],
            )
            continue
        left = expires - now_dt
        if timedelta(0) <= left <= EXPIRING_SOON_WINDOW:
            audit.record(tenant_id, "subscription.expiring_soon", agent_id, {
                "agent_id": agent_id,
                "subscription_id": sub["subscription_id"],
                "expires_at": sub["expires_at"],
                "days_left": int(left.days),
            })
        elif now_dt > expires + grace:
            # Pass the observed row id (Codex P2, PR #50 round 1): a
            # renewal verified between this scan and the transaction
            # must not be expired in the old row's place.
            row, suspended, outcome = db.transition_subscription_status(
                tenant_id, agent_id, "expired",
                subscription_id=sub["subscription_id"],
            )
            if outcome == "race":
                logger.warning(
                    "subscription review: agent %s in tenant %s lost a status race; "
                    "retrying next cycle", agent_id, tenant_id,
                )
                continue
            if outcome != "ok":
                # not_found / not_flippable: changed concurrently (e.g. an
                # admin revoked it a moment ago); nothing left to expire.
                continue
            audit.record(tenant_id, "subscription.expired", agent_id, {
                "agent_id": agent_id,
                "subscription_id": row["subscription_id"],
                "agent_suspended": suspended,
            })
        # Expired but still inside the grace: no suspension, no record
        # change, no subscription.expired (brief §4.1).


def _review_unrecorded(tenant_id):
    for agent in db.list_agents(tenant_id=tenant_id):
        agent_id = agent["agent_id"]
        if agent["status"] != "Active" or agent_id in RESERVED_SYSTEM_AGENT_IDS:
            continue
        if db.get_subscription(tenant_id, agent_id) is not None:
            continue
        audit.record(tenant_id, "subscription.missing", agent_id, {"agent_id": agent_id})
        if config.SUBSCRIPTION_ENFORCE_UNRECORDED:
            # Atomic recheck (Codex P2, PR #50 round 1): a record attached
            # and verified between the read above and this call must not
            # be suspended.
            if db.suspend_agent_if_unrecorded(tenant_id, agent_id):
                audit.record(tenant_id, "agent.suspend", agent_id, {
                    "agent_id": agent_id,
                    "reason": "subscription_missing_enforced",
                })


def review_once(now=None):
    """One full review pass, synchronous (tests call it directly instead of
    waiting 24h). `now` is an ISO-8601 string in the form now_iso()
    returns; None means the Hub clock."""
    now = now_iso() if now is None else now
    now_dt = _parse_iso(now)
    if now_dt is None:
        raise ValueError(f"review_once: now is not ISO-8601: {now!r}")
    grace = timedelta(days=config.SUBSCRIPTION_GRACE_DAYS)
    for tenant_id in db.list_tenant_ids():
        if tenant_id == DEMO_TENANT_ID:
            continue
        _review_expiry(tenant_id, now_dt, grace)
        _review_unrecorded(tenant_id)


def warn_active_agents_without_subscription():
    """Startup check (sync, called from main.startup()): log a warning for
    every Active member of a non-demo tenant without a valid subscription.
    Logs only; never raises into startup, never refuses to start."""
    try:
        for tenant_id in db.list_tenant_ids():
            if tenant_id == DEMO_TENANT_ID:
                continue
            for agent in db.list_agents(tenant_id=tenant_id):
                agent_id = agent["agent_id"]
                if agent["status"] != "Active" or agent_id in RESERVED_SYSTEM_AGENT_IDS:
                    continue
                status = db.subscription_status_for_agent(tenant_id, agent_id)
                if status != "valid":
                    logger.warning(
                        "agent %s in tenant %s has no valid subscription (status=%s)",
                        agent_id, tenant_id, status,
                    )
    except Exception as exc:  # noqa: BLE001 -- a warning must never block startup
        logger.warning("subscription startup check failed (%s); Hub starts anyway", exc)


async def review_loop():
    """Background task (started by main._start_subscription_review). Same
    fault-tolerance shape as events.forwarder_loop: a failed pass is
    logged and retried next cycle; only cancellation (shutdown) exits."""
    while True:
        try:
            # #tm1ktj: pooled borrow can wait; keep it off the loop.
            from starlette.concurrency import run_in_threadpool

            await run_in_threadpool(review_once)
        except Exception as exc:  # noqa: BLE001 -- keep the review alive
            logger.warning("subscription review failed (%s); retrying next cycle", exc)
        await asyncio.sleep(config.SUBSCRIPTION_REVIEW_INTERVAL_HOURS * 3600)
