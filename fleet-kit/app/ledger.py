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
