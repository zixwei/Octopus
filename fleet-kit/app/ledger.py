"""Realtime step 1 (0.1.65): task ledger chain + delivery ACK + retry.

One append-only chain per task (task_ledger): dispatched -> claimed ->
delivered -> accepted / rework, with ack / delivery_retry /
delivery_undelivered interleaved, queryable via GET /tasks/{id}/ledger
and GET /fleet/tasks/{id}/ledger and shown in the app task detail.

Every push (hub dispatch, task message, fleet wake / review) opens a
delivery row the recipient must ACK. ACK is idempotent (claiming the
task, a message receipt, POST /deliveries/{id}/ack and
agent_connect.py ack / inbox --ack all fold into the same row).
Un-ACKed deliveries are retried with exponential backoff by the no-AI
sweep; past the attempt cap they are marked undelivered in the ledger
instead of retrying forever. A late ACK still counts.
"""
import logging
from datetime import datetime, timedelta, timezone

from app import storage as db
from app.messaging import build_envelope, now_iso

logger = logging.getLogger(__name__)


def _parse(iso):
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ack(tenant_id, delivery_id, recipient_agent_id):
    """Idempotent ACK; also records the message receipt when the
    delivery is a task message, so both views agree. Returns
    (delivery, first) or (None, False); ValueError on recipient
    mismatch (storage raises it)."""
    delivery, first = db.ack_delivery(tenant_id, delivery_id, recipient_agent_id)
    if delivery is not None and delivery["kind"] == "message":
        # record_receipt is itself idempotent and folds into the same
        # ledger ack row (same idempotency key).
        db.record_receipt(delivery["ref_id"], recipient_agent_id, tenant_id,
                          delivery.get("acked_at") or now_iso())
    return delivery, first


def retry_due(tenant_id=None, now=None):
    """One retry pass over due pending deliveries. Each due delivery
    either gets its next attempt (backoff, hub_event delivery.retry +
    wake re-notify, ledger row) or, at the cap, is marked undelivered
    (ledger row). Returns {"retried": [...], "undelivered": [...]}."""
    now_dt = _parse(now) if now else datetime.now(timezone.utc)
    now_iso_str = now_dt.isoformat()
    retried, undelivered = [], []
    for d in db.due_deliveries(now_iso_str, tenant_id=tenant_id):
        if d["attempts"] >= d["max_attempts"]:
            if db.mark_delivery_undelivered(d["delivery_id"], now_iso_str):
                db.record_ledger(
                    tenant_id=d["tenant_id"], task_id=d["task_id"],
                    event_type="delivery_undelivered",
                    recipient=d["recipient_agent_id"],
                    detail={"delivery_id": d["delivery_id"], "kind": d["kind"],
                            "ref_id": d["ref_id"], "attempts": d["attempts"]},
                    idempotency_key=f"undelivered:{d['delivery_id']}",
                    created_at=now_iso_str)
                undelivered.append(d["delivery_id"])
            continue
        attempts = d["attempts"] + 1
        next_retry = (now_dt + timedelta(
            seconds=db.ack_backoff_seconds(attempts))).isoformat()
        if not db.mark_delivery_retry(d["delivery_id"], attempts, next_retry,
                                      now_iso_str,
                                      expected_attempts=d["attempts"]):
            continue  # ACKed concurrently; not ours to retry
        db.record_ledger(
            tenant_id=d["tenant_id"], task_id=d["task_id"],
            event_type="delivery_retry", recipient=d["recipient_agent_id"],
            detail={"delivery_id": d["delivery_id"], "kind": d["kind"],
                    "ref_id": d["ref_id"], "attempt": attempts,
                    "next_retry_at": next_retry},
            idempotency_key=f"retry:{d['delivery_id']}:{attempts}",
            created_at=now_iso_str)
        envelope = build_envelope(
            tenant_id=d["tenant_id"], sender_agent_id="console",
            recipient_agent_id=d["recipient_agent_id"], task_id=d["task_id"],
            event_type="delivery.retry",
            payload={"delivery_id": d["delivery_id"], "kind": d["kind"],
                     "ref_id": d["ref_id"], "attempt": attempts})
        try:
            db.insert_hub_event_standalone(
                tenant_id=d["tenant_id"], task_id=d["task_id"],
                event_type="delivery.retry", envelope=envelope)
        except Exception:  # noqa: BLE001 -- retry state already recorded
            logger.exception("delivery.retry event failed for %s",
                             d["delivery_id"])
        try:
            from app import wake_notify
            # A retry is an escalation of an un-ACKed push: urgent, but
            # still subject to the per-agent wake budget (downgrade is
            # recorded in the ledger by wake_notify).
            wake_notify.notify(d["tenant_id"], d["recipient_agent_id"],
                               "delivery_retry", task_id=d["task_id"],
                               level="urgent")
        except Exception:  # noqa: BLE001 -- wake is best-effort
            logger.exception("delivery retry wake failed for %s",
                             d["delivery_id"])
        retried.append(d["delivery_id"])
    return {"retried": retried, "undelivered": undelivered}


def fast_sweep(now=None, lead_for=None):
    """Item 6 urgent ladder, run every ~10s (fleet.sweep_loop).

    Per urgent delivery still awaiting/acked (deadline = created+60s):
    - age >= 20s and un-ACKed: re-push wake once (urgent, exempt from
      min interval, budget hard cap inside wake_notify).
    - age >= 40s and un-ACKed: second channel once (DB claim first,
      at-most-once across concurrent sweeps/restarts).
    - past deadline and unreplied (acked or not): escalate once,
      ledger row + wake sender and lead (lead_for(tenant)->agent|None;
      sender==recipient or sender==lead deduped, no self-notify loop).
    Empty candidate set = one indexed SELECT, zero outbound traffic.
    Returns {"repushed": [...], "second_channel": [...],
    "escalated": [...]} delivery ids."""
    now_dt = _parse(now) if now else datetime.now(timezone.utc)
    now_str = now_dt.isoformat()
    out = {"repushed": [], "second_channel": [], "escalated": []}
    for d in db.urgent_reply_candidates(now_str):
        created = _parse(d["created_at"])
        deadline = _parse(d.get("reply_deadline"))
        if created is None or deadline is None:
            continue
        age = (now_dt - created).total_seconds()
        unacked = d["status"] == "pending"
        try:
            from app import wake_notify
            if unacked and age >= 20 and not d.get("repush_at"):
                if db.claim_delivery_stage(d["delivery_id"], "repush_at",
                                           now_str):
                    wake_notify.notify(
                        d["tenant_id"], d["recipient_agent_id"],
                        "delivery_retry", task_id=d["task_id"],
                        sender_agent_id=d.get("sender_agent_id") or None,
                        level="urgent", bypass_min_interval=True)
                    out["repushed"].append(d["delivery_id"])
            if unacked and age >= 40 and not d.get("second_channel_at"):
                if db.claim_delivery_stage(d["delivery_id"],
                                           "second_channel_at", now_str):
                    wake_notify.notify_second_channel(
                        d["tenant_id"], d["recipient_agent_id"],
                        "delivery_retry", task_id=d["task_id"],
                        sender_agent_id=d.get("sender_agent_id") or None)
                    out["second_channel"].append(d["delivery_id"])
            if now_dt >= deadline:
                if db.escalate_delivery(d["delivery_id"], now_str):
                    db.record_ledger(
                        tenant_id=d["tenant_id"], task_id=d["task_id"],
                        event_type="delivery_escalated",
                        recipient=d["recipient_agent_id"],
                        detail={"delivery_id": d["delivery_id"],
                                "kind": d["kind"], "ref_id": d["ref_id"],
                                "reply_deadline": d["reply_deadline"],
                                "sender_agent_id":
                                    d.get("sender_agent_id") or ""},
                        idempotency_key=f"escalated:{d['delivery_id']}",
                        created_at=now_str)
                    targets = []
                    sender = d.get("sender_agent_id") or ""
                    lead = lead_for(d["tenant_id"]) if lead_for else None
                    for t in (sender, lead):
                        if (t and t != d["recipient_agent_id"]
                                and t not in targets):
                            targets.append(t)
                    for t in targets:
                        wake_notify.notify(
                            d["tenant_id"], t, "fleet_urgent",
                            task_id=d["task_id"],
                            sender_agent_id=d["recipient_agent_id"],
                            level="urgent", bypass_min_interval=True)
                    out["escalated"].append(d["delivery_id"])
        except Exception:  # noqa: BLE001 -- one row must not stop sweep
            logger.exception("fast_sweep failed for %s", d["delivery_id"])
    return out
