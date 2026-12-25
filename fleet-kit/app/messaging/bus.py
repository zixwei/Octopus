"""Module 4 - Message Bus (in-process implementation).

Interface the Valkey-backed bus will implement. Delivery is at-least-once:
publish() may be called again with the same envelope (retry); the store
dedups on idempotency_key, so a duplicate delivery is a no-op that returns
the already-stored message. This is how principle 5 (no duplicate side
effects from duplicate messages) is enforced.
"""
from app import storage as db
from app.messaging import build_envelope
from app.messaging.envelope_schema import (
    EnvelopeError, check_tenant_sender_binding, read_envelope)


class MessageBus:
    def publish(self, envelope: dict, direct_guard_agent_id=None,
                credential_tenant_id=None, credential_agent_id=None,
                allow_tenant_sender=False) -> dict:
        """Store a message. Returns {"stored": bool, "message": dict}.
        stored=False means this exact delivery was already seen.

        #w7fptq B4 wiring: read gate on every publish (dead-letter
        envelopes rejected + counted, stock v0 republish ok) and,
        when a credential principal is supplied, fail-closed
        tenant/sender binding against it."""
        _env, _status = read_envelope(envelope)
        if _status == "dead_letter":
            raise EnvelopeError("envelope", "dead-letter envelope rejected")
        if credential_tenant_id is not None \
                or credential_agent_id is not None:
            check_tenant_sender_binding(
                envelope,
                credential_tenant_id=credential_tenant_id,
                credential_agent_id=credential_agent_id,
                allow_tenant_sender=allow_tenant_sender)
        # #yrqyzz: insert_message now also writes the task.message outbox
        # row in the same `with connect()` block when stored=True (see
        # storage/__init__.py). publish()'s own contract/signature is
        # unchanged -- it still just returns {"stored", "message"}.
        stored = db.insert_message(envelope, direct_guard_agent_id=direct_guard_agent_id)
        if stored:
            return {"stored": True, "message": envelope}
        return {"stored": False, "message": db.get_message_by_key(envelope["idempotency_key"])}

    def send(
        self,
        *,
        tenant_id: str,
        sender_agent_id: str,
        recipient_agent_id: str,
        task_id: str,
        event_type: str,
        payload: dict,
        client_idempotency_key: str | None = None,
        trace_id: str | None = None,
        correlation_id: str | None = None,
        level: str = "normal",
        direct_guard_agent_id=None,
        credential_tenant_id=None,
        credential_agent_id=None,
        allow_tenant_sender=False,
    ) -> dict:
        envelope = build_envelope(
            tenant_id=tenant_id,
            sender_agent_id=sender_agent_id,
            recipient_agent_id=recipient_agent_id,
            task_id=task_id,
            event_type=event_type,
            payload=payload,
            client_idempotency_key=client_idempotency_key,
            trace_id=trace_id,
            correlation_id=correlation_id,
            level=level,
        )
        return self.publish(
            envelope, direct_guard_agent_id=direct_guard_agent_id,
            credential_tenant_id=credential_tenant_id,
            credential_agent_id=credential_agent_id,
            allow_tenant_sender=allow_tenant_sender)

    def republish(self, envelope: dict) -> dict:
        """Retry a delivery with the same envelope (same idempotency key)."""
        return self.publish(envelope)

    def acknowledge(
        self,
        *,
        tenant_id: str,
        task_id: str,
        message_id: str,
        recipient_agent_id: str,
    ) -> dict:
        """Record a delivery receipt from the receiving agent.

        The receipt is what formal T01 checks: routing metadata alone only
        proves the hub stored the message, not that the recipient got it.
        Returns {"stored": bool, "receipt": dict}; stored=False means this
        recipient already receipted the message (duplicate receipt no-op).
        Raises ValueError("not found") when the message does not exist, is
        not on this task, or belongs to another tenant (all reported as
        404, so existence is never leaked); ValueError("recipient mismatch")
        when the caller is not the message's recipient.
        """
        from app.messaging import now_iso

        message = db.get_message_by_id(message_id)
        if (
            not message
            or message["task_id"] != task_id
            or message["tenant_id"] != tenant_id
        ):
            raise ValueError("not found")
        if message["recipient_agent_id"] != recipient_agent_id:
            raise ValueError("recipient mismatch")
        stored = db.record_receipt(
            message_id, recipient_agent_id, tenant_id, now_iso()
        )
        return {"stored": stored, "receipt": db.get_receipt(message_id)}

    def list_for_task(self, task_id: str):
        return db.list_messages(task_id)


    # --- P0 wake discipline (octopus.fleet.wake) ---

    def publish_fleet_events_in_txn(self, conn, *, tenant_id, board, events,
                                    resolver_role, lead_agent):
        """Route the events a P0 board write produced, on the SAME open
        connection as that write (no commit here).

        - wake: every (role, reason) pair from wake.event_wake_targets that
          wake.should_wake allows becomes one fleet.wake outbox row
          addressed to that role (the agent id). Nothing else wakes an
          agent: the whitelist is the P0 package's, not ours.
        - user: wake.should_notify_user gates fleet.decision_needed rows,
          which are the only fleet events addressed to the user
          ("console"): a question the user must answer, an action card
          the user must confirm, an escalation no lead agent can take, a
          task waiting for the user's review. Progress is never pushed.
        Returns urgent wakes [(role, task_id)] for the caller to push
        through wake_notify AFTER commit (no webhook I/O in the txn).
        """
        from octopus.fleet.constants import LEAD_ROLE, USER_ROLE
        from octopus.fleet.wake import event_wake_targets, should_notify_user, should_wake

        written = 0
        urgent_wakes = []
        for ev in events:
            task_id = _fleet_event_task_id(board, ev)
            base = {
                "verb": ev.verb, "ref": ev.ref, "role": ev.role, "detail": ev.detail,
                "at": ev.at.isoformat() if ev.at else None,
            }
            for role, reason in event_wake_targets(board, ev):
                if not should_wake(role, reason):
                    continue
                if role == LEAD_ROLE:
                    # The P0 lead role is played by the tenant's lead agent;
                    # with none configured there is nobody to wake (the user
                    # is only ever told about decisions, below).
                    if lead_agent is None:
                        continue
                    role = lead_agent
                if role == USER_ROLE:
                    continue
                envelope = build_envelope(
                    tenant_id=tenant_id, sender_agent_id=ev.role or "sweeper",
                    recipient_agent_id=role, task_id=task_id, event_type="fleet.wake",
                    payload=dict(base, wake_role=role, reason=reason),
                )
                db.insert_hub_event(conn, tenant_id=tenant_id, task_id=task_id,
                                    event_type="fleet.wake", envelope=envelope)
                # Realtime step 1: the wake is a push the agent ACKs
                # (claiming the card ACKs it too); un-ACKed wakes retry.
                db.create_delivery_in_txn(
                    conn, tenant_id=tenant_id, task_id=task_id,
                    recipient_agent_id=role, kind="fleet_wake",
                    ref_id=f"{task_id}:{ev.verb}:{base['at']}:{reason}",
                    created_at=base["at"],
                    level="urgent" if ev.verb in ("escalate", "block")
                    else "normal",
                    sender_agent_id=ev.role or "")
                if ev.verb in ("escalate", "block"):
                    urgent_wakes.append((role, task_id))
                written += 1
            for reason, subject in _fleet_decision_reasons(board, ev, resolver_role, lead_agent):
                if not should_notify_user(reason):
                    continue
                envelope = build_envelope(
                    tenant_id=tenant_id, sender_agent_id=ev.role or "sweeper",
                    recipient_agent_id="console", task_id=task_id,
                    event_type="fleet.decision_needed",
                    payload=dict(base, reason=reason, subject=subject),
                )
                db.insert_hub_event(conn, tenant_id=tenant_id, task_id=task_id,
                                    event_type="fleet.decision_needed", envelope=envelope)
                written += 1
        return urgent_wakes


def _fleet_event_task_id(board, ev):
    """hub_events.task_id for a fleet event: the P0 task id, or for a Q /
    action-card ref the task the Q or card was raised on."""
    ref = ev.ref or ""
    if ref.startswith("Q-") and ref in board.questions:
        return board.questions[ref].attempt_id.partition("#")[0]
    if ref.startswith("A-") and ref in board.cards:
        return board.cards[ref].attempt_id.partition("#")[0]
    return ref.partition("#")[0] or "fleet"


def _fleet_decision_reasons(board, ev, resolver_role, lead_agent):
    """(reason, subject) pairs for the user. Reasons are the P0 package's
    USER_NOTIFY_REASONS names; only decisions qualify."""
    from octopus.fleet.constants import USER_ROLE
    from octopus.fleet.models import CardStatus, TaskStatus

    out = []
    detail = ev.detail or ""
    if ev.verb in ("block", "escalate", "mark_lost_and_return",
                   "return_expired", "handoff_reassign", "stocktake",
                   "question_escalate"):
        for word in detail.replace("(", " ").replace(")", " ").split():
            q = board.questions.get(word) if word.startswith("Q-") else None
            if q is None or q.resolution:
                continue
            if ev.verb == "escalate" and lead_agent is None:
                out.append(("escalation_unresolved", q.id))
            elif resolver_role(q.resolver) == USER_ROLE:
                out.append(("question_for_user", q.id))
    if ev.verb == "action_card" and not (ev.ref or "").startswith("A-"):
        card_id = detail.split(" ", 1)[0]
        c = board.cards.get(card_id)
        if c is not None and c.status == CardStatus.PENDING:
            out.append(("action_card_for_user", c.id))
    if ev.verb == "deliver" and "stale" not in detail:
        t = board.tasks.get((ev.ref or "").partition("#")[0])
        if t is not None and t.status == TaskStatus.IN_REVIEW:
            out.append(("awaiting_user_review", t.id))
    return out


bus = MessageBus()
