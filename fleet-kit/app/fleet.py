"""Module - P0 fleet coordination, wired into the Hub (after PR #68).

The P0 package (octopus/fleet, repo root) owns the rules: heartbeat +
status, claim + lease, handoff snapshot, blocked handling (Q, circuit
breaker, action cards) and wake discipline. This module only wires it in.
It never re-implements or relaxes a P0 rule: every threshold (lease 60 min
/ max 4 h, heartbeat max gap 30 min, snapshot 20 lines, breaker 2
same-method / 3 task attempts, action cards user-confirmed only) comes from
octopus.fleet.constants and is enforced by octopus.fleet.Board.

- Storage (app/storage): one Board per tenant in fleet_boards, as JSON via
  octopus.fleet.store's codec (no pickle). Every write is a compare-and-set
  on the row version; a lost race re-reads and re-applies (bounded). The
  Board's own Task.version stays the claim CAS token (expected_version).
- Identity: a P0 role is the acting agent credential's agent_id (an agent
  can only act as itself); the tenant/admin key acts as the user. The lead
  role maps to AI_FLEET_FLEET_LEAD_AGENT ({"tenant": "agent_id"}); unset,
  the lead's questions go to the user.
- Approvals (app/approvals): an action card IS an approval
  (fleet.action_card) created in the same transaction as the card; the
  existing POST /approvals/{id}/approve|deny decides it (tenant key only).
- Events (app/messaging/bus): Board.on_event -> wake.event_wake_targets ->
  fleet.wake rows (should_wake whitelist) + fleet.decision_needed rows
  (should_notify_user) in the same transaction as the board write.
- Orchestration: linked Hub tasks are moved forward to the mapped state;
  the lease sweep runs lazily on every write and from a no-AI loop.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from app import _p0_path  # noqa: F401  (repo-root octopus package on sys.path)
from app import approvals as approvals_service
from app import orchestration
from app import storage as db
from app.messaging import loads_stored_json, now_iso
from app.messaging.bus import bus

from octopus.fleet import Board, FleetError
from octopus.fleet.constants import (HEARTBEAT_MAX_GAP, LEAD_ROLE,
                                     PRINCIPAL_TOKENS, USER_ROLE)
from octopus.fleet.models import AgentStatus, CardStatus, TASK_STATUS_LABELS, TaskStatus
from octopus.fleet.store import _dec_board, _enc_board

logger = logging.getLogger(__name__)

LEAD_AGENT_ENV = "AI_FLEET_FLEET_LEAD_AGENT"
SWEEP_INTERVAL_ENV = "AI_FLEET_FLEET_SWEEP_SECONDS"
DEFAULT_SWEEP_SECONDS = 60
CAS_RETRIES = 8
SWEEP_ACTOR = "sweeper"


class FleetConflict(Exception):
    """The board kept changing under us beyond CAS_RETRIES (HTTP 409)."""


class FleetNotFound(Exception):
    """Unknown task / question / card in this tenant (HTTP 404)."""


def _utc_now():
    return datetime.now(timezone.utc)


def lead_agent_for(tenant_id):
    """The agent that plays the P0 lead role for this tenant, or None.
    Read fresh per call; malformed input fails closed (no lead agent)."""
    raw = os.environ.get(LEAD_AGENT_ENV, "")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    agent_id = parsed.get(tenant_id)
    return agent_id.strip().lower() if isinstance(agent_id, str) and agent_id.strip() else None


def role_of(auth):
    """The P0 role the caller acts as, derived from the auth principal
    kind, never from a request body and never from the agent-id string
    alone (F1): only a tenant/admin principal is the user. An agent
    principal acts as its own agent id; a legacy agent whose id equals
    a principal token (user/owner/lead/sweeper) is namespaced as
    "agent:<id>" so it can never match the owner/lead principal."""
    agent_id = auth.get("agent_id")
    if auth.get("auth_kind") == "agent" or agent_id:
        role = agent_id.strip().lower() if isinstance(agent_id, str) else ""
        if not role:
            return "agent:"
        return f"agent:{role}" if role in PRINCIPAL_TOKENS else role
    return USER_ROLE


def principal_kind_of(auth):
    """'agent' for an agent credential, 'tenant' for the owner key."""
    if auth.get("auth_kind") == "agent" or auth.get("agent_id"):
        return "agent"
    return "tenant"


def _resolver_for(tenant_id):
    """resolver -> the principal who answers. The lead role is the tenant's
    lead agent (or the user when none is configured)."""
    lead = lead_agent_for(tenant_id)

    def resolve(resolver):
        r = (resolver or "").strip().lower()
        if r == LEAD_ROLE:
            return lead or USER_ROLE
        return r
    return resolve


# ---------- board load / save (compare-and-set) ----------

def _roster():
    """替补链 from AI_FLEET_ROSTER (JSON list of agent ids, muse must
    be in it per fleet rule). Malformed/unset fails closed: empty
    chain, ladder ends in a Q to the lead, nobody guessed."""
    raw = os.environ.get("AI_FLEET_ROSTER", "")
    try:
        parsed = json.loads(raw) if raw else []
    except (json.JSONDecodeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(x for x in parsed if isinstance(x, str) and x.strip())


def _load(tenant_id):
    row = db.get_fleet_board(tenant_id)
    board = Board(clock=_utc_now, roster=_roster())
    if row is None:
        return board, 0
    # Round 10 B2: invalid/wrong-shape state_json (either storage
    # class) degrades to an empty board, never a JSONDecodeError 500
    # on the core board read; _dec_board already tolerates {}.
    _dec_board(board, loads_stored_json(row["state_json"], {}))
    return board, row["version"]


def read_board(tenant_id):
    """Read-only view (no sweep, no write)."""
    return _load(tenant_id)[0]


def mutate(tenant_id, fn, *, sweep=True, acting_agent_id=None,
           after_extra=None):
    """Apply fn(board) to the tenant's board under compare-and-set.

    Runs Board.sweep() first (lazy lease expiry and due question defaults),
    then fn. The new board is written only if its row is still at the
    version that was read; the fleet events, any new action-card approvals
    and the Hub task moves for linked tasks happen after that write
    succeeds -- events and approvals in the same transaction. On a lost race
    nothing is written and the read-apply is redone on the fresh board.
    FleetError from a P0 rule propagates unchanged (nothing written)."""
    resolve = _resolver_for(tenant_id)
    lead = lead_agent_for(tenant_id)
    for _ in range(CAS_RETRIES):
        board, version = _load(tenant_id)
        events = []
        board.on_event = events.append
        before = {tid: t.status.value for tid, t in board.tasks.items()}
        # Heartbeat history (#b9f7g0 attempt 2): snapshot the current
        # status rows (by identity) before sweep+fn. Every Board write
        # path that touches a row (heartbeat, claim, release, deliver,
        # sweep-lost, blocked, ...) replaces the Heartbeat object, so
        # an identity change is exactly "a beat was written". The new
        # beats land in fleet_heartbeat_history inside the same CAS
        # transaction below; a lost race writes nothing and re-diffs
        # on the fresh board.
        hb_before = dict(board.status_table)
        if sweep:
            board.sweep(actor=SWEEP_ACTOR)
        result = fn(board)
        board.on_event = None
        new_beats = []
        for role, hb in board.status_table.items():
            if hb_before.get(role) is hb:
                continue
            prev = hb_before.get(role)
            if hb.attempt_id:
                beat_task = hb.attempt_id.partition("#")[0]
            elif prev is not None and prev.attempt_id:
                # Tail beat of the previous attempt (release/handoff/
                # fail set IDLE with no attempt): attribute it to that
                # attempt's task so the task timeline keeps its ending.
                beat_task = prev.attempt_id.partition("#")[0]
            else:
                beat_task = None
            new_beats.append((hb, beat_task))
        new_cards = [e.detail.split(" ", 1)[0] for e in events
                     if e.verb == "action_card" and not (e.ref or "").startswith("A-")]
        state_json = json.dumps(_enc_board(board), ensure_ascii=False, sort_keys=True)

        urgent_wakes = []

        def after(conn, _board=board, _events=events, _cards=new_cards,
                  _result=result, _beats=new_beats):
            # Realtime step 1: every board event joins the one task
            # ledger chain, in the same transaction as the board write.
            for ev in _events:
                _ledger_fleet_event(conn, tenant_id, _board, ev)
            # Heartbeat history: append-only, same transaction, so the
            # history sequence and the current status row never split.
            for hb, beat_task in _beats:
                db.insert_heartbeat_history_in_txn(
                    conn, tenant_id=tenant_id, role=hb.role,
                    status=hb.status.value, attempt_id=hb.attempt_id,
                    task_id=beat_task,
                    lease_expires=_iso(hb.lease_expires),
                    progress=hb.progress, at=_iso(hb.at))
            if after_extra is not None:
                # Caller writes that belong to the same chain (dispatched
                # row, deliveries, claim ACK) land in this transaction
                # too -- no crash window between board and ledger.
                after_extra(conn, _board, _result)
            for card_id in _cards:
                approvals_service.request_action_card_approval_in_txn(
                    conn, tenant_id, _board.cards[card_id])
            urgent_wakes.extend(bus.publish_fleet_events_in_txn(
                conn, tenant_id=tenant_id, board=_board, events=_events,
                resolver_role=resolve, lead_agent=lead,
            ))

        if db.save_fleet_board(tenant_id, version, state_json, after=after):
            _sync_linked_hub_tasks(tenant_id, board, before, acting_agent_id)
            # Fleet urgent (block/escalate) gets the same webhook wake
            # path as hub urgent, after commit; watch still delivers
            # the delivery row itself.
            if urgent_wakes:
                try:
                    from app import wake_notify
                    for role, task_id in urgent_wakes:
                        wake_notify.notify(tenant_id, role, "fleet_urgent",
                                           task_id=task_id, level="urgent")
                except Exception:  # noqa: BLE001 -- wake is best-effort
                    logger.exception("fleet urgent wake failed")
            return result
    raise FleetConflict("fleet board changed concurrently; re-read and retry")


def _sync_linked_hub_tasks(tenant_id, board, before, acting_agent_id):
    """Move each linked Hub task forward to its P0 task's mapped state,
    audited like any other transition (source "fleet") and handed to the
    workflow engine like a manual status move. Failures are logged; the
    board write already succeeded and the next move re-syncs."""
    links = db.list_fleet_task_links(tenant_id)
    for fleet_task_id, hub_task_id in links.items():
        t = board.tasks.get(fleet_task_id)
        if t is None or before.get(fleet_task_id) == t.status.value:
            continue
        try:
            moves = orchestration.sync_hub_task_from_fleet(
                hub_task_id, t.status.value, acting_agent_id=acting_agent_id)
            if not moves:
                continue
            from app import observability as audit
            from app import workflows as workflow_service

            hub = db.get_task(hub_task_id)
            for previous, to in moves:
                audit.record(tenant_id, "task.status", hub_task_id, {
                    "task_id": hub_task_id, "from": previous, "to": to, "source": "fleet",
                    "fleet_task_id": fleet_task_id, "fleet_status": t.status.value,
                    "trace_id": hub.get("trace_id") if hub else None,
                    "principal": {"kind": "agent" if acting_agent_id else "tenant",
                                  "agent_id": acting_agent_id},
                })
            if hub is not None:
                workflow_service.on_task_changed(hub)
        except Exception:  # noqa: BLE001 -- the board write already succeeded
            logger.exception("hub task sync failed for %s -> %s", fleet_task_id, hub_task_id)



_FLEET_LEDGER_EVENT = {
    "claim": "claimed", "deliver": "delivered", "accept_done": "accepted",
    "return_for_changes": "rework", "handoff": "handoff",
    "return_expired": "lease_expired", "mark_lost_and_return": "lease_expired",
    "release": "released", "suspend": "suspended", "resume": "resumed",
    "void": "cancelled", "block": "blocked", "unblock": "unblocked",
    "escalate": "escalated", "breaker_switch": "method_banned",
    "action_card": "action_card",
    "handoff_remind": "handoff_remind", "handoff_check": "handoff_check",
    "handoff_reassign": "handoff_reassign", "category": "category",
    "question_default": "question_default",
    "question_escalate": "question_escalate", "stocktake": "stocktake",
}


def _ledger_fleet_event(conn, tenant_id, board, ev):
    ref = ev.ref or ""
    if ref.startswith("Q-") and ref in board.questions:
        task_id = board.questions[ref].attempt_id.partition("#")[0]
    elif ref.startswith("A-") and ref in board.cards:
        task_id = board.cards[ref].attempt_id.partition("#")[0]
    else:
        task_id = ref.partition("#")[0] or "fleet"
    at = ev.at.isoformat() if ev.at else None
    db.insert_ledger_in_txn(
        conn, tenant_id=tenant_id, task_id=task_id,
        # Unmapped verbs normalize to fleet_event (verb kept in detail)
        # so the app never shows a raw English verb as the label.
        event_type=_FLEET_LEDGER_EVENT.get(ev.verb, "fleet_event"),
        actor=ev.role or "", detail={"verb": ev.verb, "ref": ref,
                                     "detail": ev.detail},
        idempotency_key=f"fleet:{tenant_id}:{task_id}:{ev.verb}:{ref}:{at}:{ev.detail}",
        created_at=at)

# ---------- the five capabilities ----------

def add_task(tenant_id, auth, task_id, title, depends_on=(), hub_task_id=None,
             reviewer=None, assignee=None, level="normal", acceptance="",
             instruction=None, deliverables=(), acceptance_criteria=(),
             non_goals=(), priority=0, blocking_release=False, unresolved=(),
             category="", confirm_category=False):
    # #qsbm6z review F3: one normalization + self-review guard for every
    # card-creation path (agent key and tenant key alike; Board.add_task
    # enforces the same rule as a backstop). reviewer == assignee would
    # let the executor accept its own card, so it is refused at
    # creation. A card with no assignee is allowed: it enters the open
    # claim pool （待领池）.
    assignee = (assignee or "").strip().lower() or None
    reviewer = (reviewer or "").strip().lower() or None
    if assignee and reviewer and assignee == reviewer:
        raise ValueError(
            f"reviewer {reviewer} may not be the assignee "
            "(执行者不能自验收: reviewer must differ from assignee)")
    if hub_task_id is not None:
        hub = db.get_task(hub_task_id)
        if hub is None or hub["tenant_id"] != tenant_id:
            raise FleetNotFound(f"unknown hub task {hub_task_id}")
    # The caller is the dispatcher （派单方）; only dispatcher/reviewer complete.
    def after(conn, board, _result):
        if hub_task_id is not None:
            db.insert_fleet_task_link(conn, tenant_id, task_id, hub_task_id,
                                      now_iso())
        # Realtime step 1: dispatch opens the ledger chain; a named
        # assignee gets a delivery to ACK (claiming ACKs it too). Same
        # transaction as the board write.
        db.insert_ledger_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            event_type="dispatched", actor=role_of(auth),
            recipient=assignee or "",
            detail={"title": title, "hub_task_id": hub_task_id,
                    "reviewer": reviewer,
                    "level": db.normalize_level(level), "acceptance": acceptance,
            "category": category or "ordinary"},
            idempotency_key=f"fleet-dispatch:{tenant_id}:{task_id}")
        if assignee:
            db.create_delivery_in_txn(
                conn, tenant_id=tenant_id, task_id=task_id,
                recipient_agent_id=assignee, kind="fleet_dispatch",
                ref_id=task_id, level=level,
                sender_agent_id=role_of(auth))
    return mutate(tenant_id, lambda b: b.add_task(
        task_id, title, depends_on=list(depends_on), dispatcher=role_of(auth),
        reviewer=reviewer, assignee=assignee,
        acceptance=[acceptance] if acceptance else [],
        instruction=instruction, deliverables=deliverables,
        acceptance_criteria=acceptance_criteria, non_goals=non_goals,
        priority=priority, blocking_release=blocking_release,
        unresolved=unresolved, category=category,
        confirm_category=confirm_category), after_extra=after)


def claim(tenant_id, auth, task_id, lease_minutes=None, expected_version=None,
          restatement="", instruction_version=None):
    role = role_of(auth)
    lease = timedelta(minutes=lease_minutes) if lease_minutes is not None else None
    def after(conn, board, _result):
        # Claiming is the ACK for the dispatch / handoff wake (G-20),
        # in the same transaction as the claim itself.
        db.ack_deliveries_for_task_in_txn(
            conn, tenant_id=tenant_id, task_id=task_id,
            recipient_agent_id=role,
            kinds=("fleet_dispatch", "fleet_wake", "dispatch"))
    return mutate(tenant_id, lambda b: b.claim(
        task_id, role, lease=lease, expected_version=expected_version,
        restatement=restatement, instruction_version=instruction_version),
                  acting_agent_id=auth.get("agent_id"), after_extra=after)


def heartbeat(tenant_id, auth, status, attempt_id=None, progress=""):
    role = role_of(auth)
    hb = mutate(tenant_id, lambda b: b.heartbeat(role, AgentStatus(status), attempt_id, progress),
                  acting_agent_id=auth.get("agent_id"))
    if auth.get("agent_id"):
        db.set_agent_last_seen(auth["agent_id"], now_iso(), tenant_id=tenant_id)
    return hb


def release(tenant_id, auth, attempt_id, reason=""):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.release(attempt_id, role, reason),
                  acting_agent_id=auth.get("agent_id"))


def deliver(tenant_id, auth, attempt_id, output_ref, head=""):
    role = role_of(auth)
    def after(conn, board, accepted):
        if not accepted:
            return
        task_id = attempt_id.partition("#")[0]
        t = board.tasks.get(task_id)
        recipient = (t.reviewer or t.dispatcher) if t else None
        if recipient and recipient != role and recipient != USER_ROLE:
            db.create_delivery_in_txn(
                conn, tenant_id=tenant_id, task_id=task_id,
                recipient_agent_id=recipient, kind="fleet_review",
                ref_id=attempt_id, sender_agent_id=actor)
    return mutate(tenant_id, lambda b: b.deliver(attempt_id, role, output_ref, head=head),
                  acting_agent_id=auth.get("agent_id"), after_extra=after)


def review(tenant_id, auth, task_id, accept, note="", head=None, instruction_version=None):
    role = role_of(auth)
    # Complete deadlock (cw-wk21tf): only the tenant's configured lead
    # agent, mapped server-side to LEAD_ROLE, may review/complete a
    # card it does not hold when dispatcher == holder and the reviewer
    # is unavailable. Per-tenant, fails closed when unconfigured; a
    # client-supplied role is never read, lead == holder refused in
    # Board.review via the actor check.
    actor = role
    if role == lead_agent_for(tenant_id):
        role = LEAD_ROLE
    def after(conn, board, _result):
        t = board.tasks.get(task_id)
        executor = t.attempts[-1].role if t and t.attempts else None
        if executor and executor != role:
            db.create_delivery_in_txn(
                conn, tenant_id=tenant_id, task_id=task_id,
                recipient_agent_id=executor, kind="fleet_review_result",
                ref_id=f"{task_id}:{'accepted' if accept else 'rework'}:{now_iso()}",
                sender_agent_id=actor)
    return mutate(tenant_id, lambda b: b.review(task_id, role, accept, note,
                                                head=head,
                                                instruction_version=instruction_version,
                                                actor=actor),
                  acting_agent_id=auth.get("agent_id"), after_extra=after)


def handoff(tenant_id, auth, task_id, to, snapshot_fields=None, note=""):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.handoff(task_id, role, to, snapshot_fields, note),
                  acting_agent_id=auth.get("agent_id"))


def transition(tenant_id, auth, task_id, target, reason=""):
    role = role_of(auth)
    # Void deadlock (#ap7qzf): only the tenant's configured lead agent,
    # mapped server-side to LEAD_ROLE, may void a card it does not hold
    # when dispatcher == holder and the reviewer is unavailable. The
    # mapping is per tenant and fails closed when unconfigured; a
    # client-supplied role is never read (role_of namespaces an agent
    # id of "lead" to agent:lead), and lead == holder is refused in
    # Board.void via the actor check.
    if str(target).strip().lower() == "void" and role == lead_agent_for(tenant_id):
        return mutate(
            tenant_id,
            lambda b: b.void(task_id, LEAD_ROLE, reason, actor=role),
            acting_agent_id=auth.get("agent_id"))
    return mutate(tenant_id, lambda b: b.transition(task_id, target, role, reason),
                  acting_agent_id=auth.get("agent_id"))


def return_expired(tenant_id, auth, task_id):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.return_expired(task_id, role),
                  acting_agent_id=auth.get("agent_id"))


def set_category(tenant_id, auth, task_id, category):
    role = role_of(auth)
    lead = lead_agent_for(tenant_id)
    if lead and role == lead:
        role = LEAD_ROLE
    return mutate(tenant_id, lambda b: b.set_category(task_id, role, category),
                  acting_agent_id=auth.get("agent_id"))


def stocktake_categories(tenant_id, auth):
    """N4 存量处置 one-shot (tenant/lead only at the route)."""
    return mutate(tenant_id, lambda b: b.stocktake_categories(actor=role_of(auth)),
                  acting_agent_id=auth.get("agent_id"))


def amend_instruction(tenant_id, auth, task_id, change, impact, **fields):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.amend_instruction(
        task_id, role, change, impact,
        principal_kind=principal_kind_of(auth), **fields),
        acting_agent_id=auth.get("agent_id"))


def merge_gate(tenant_id, task_id, head, instruction_version=None):
    return read_board(tenant_id).merge_gate(task_id, head, instruction_version)


def complete(tenant_id, auth, task_id, note=""):
    """验收完成 = review accept; Board refuses executor and non
    dispatcher/reviewer. Delivery alone only reaches 待审."""
    return review(tenant_id, auth, task_id, True, note)


def update_snapshot(tenant_id, auth, attempt_id, fields):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.update_snapshot(attempt_id, role, **fields),
                  acting_agent_id=auth.get("agent_id"))


def record_failure(tenant_id, auth, attempt_id, method, why):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.record_failure(attempt_id, role, method, why),
                  acting_agent_id=auth.get("agent_id"))


def fail_attempt(tenant_id, auth, attempt_id, why):
    role = role_of(auth)
    return mutate(tenant_id, lambda b: b.fail_attempt(attempt_id, role, why),
                  acting_agent_id=auth.get("agent_id"))


def raise_question(tenant_id, auth, attempt_id, text, options, recommendation, resolver,
                   reversible, default_option=None, blocked_part=None,
                   hand_off_part=False, release_parent=False):
    """The resolver is stored as the principal who answers: an agent id,
    the user, or LEAD_ROLE (answered by the tenant's lead agent)."""
    role = role_of(auth)
    r = (resolver or "").strip().lower()
    return mutate(tenant_id, lambda b: b.raise_question(
        attempt_id, role, text, options, recommendation, r, reversible,
        default_option=default_option, blocked_part=blocked_part,
        hand_off_part=hand_off_part, release_parent=release_parent),
        acting_agent_id=auth.get("agent_id"))


def resolve_question(tenant_id, auth, qid, option):
    """Only the principal the Q names may answer it: the agent itself, the
    user (tenant key) for USER_ROLE, the lead agent for LEAD_ROLE. The P0
    Board enforces first-answer-wins."""
    role = role_of(auth)
    lead = lead_agent_for(tenant_id)

    def apply(board):
        q = board.questions.get(qid)
        if q is None:
            raise FleetNotFound(f"unknown question {qid}")
        acting = role
        if q.resolver == LEAD_ROLE:
            # The lead role is played by the lead agent; with no lead
            # agent configured the user answers it.
            if role == (lead or USER_ROLE):
                acting = LEAD_ROLE
        return board.resolve_question(qid, option, acting)
    return mutate(tenant_id, apply, acting_agent_id=auth.get("agent_id"))


def propose_action(tenant_id, auth, attempt_id, action, kind, impact, if_not_done, rollback):
    """The confirmer is always the user (P0 B2): not a request field."""
    role = role_of(auth)
    if role == USER_ROLE:
        raise FleetError("only an agent may propose an action card")
    card_id = mutate(tenant_id, lambda b: b.propose_action(
        attempt_id, role, action, kind, impact, if_not_done, rollback, USER_ROLE),
        acting_agent_id=auth.get("agent_id"))
    return card_id, approvals_service.approval_for_card(tenant_id, card_id)


def on_approval_decided(approval):
    """Hook from the approvals route after the tenant key decided an
    approval. A linked action card is confirmed / rejected through
    Board.decide_action as the user, so the P0 rule decides. Any other
    approval is ignored."""
    card_id = approvals_service.card_for_approval(approval)
    if card_id is None:
        return None
    granted = approval.get("status") == "granted"
    note = approval.get("decision_reason") or ""

    def apply(board):
        c = board.cards.get(card_id)
        if c is None or c.status != CardStatus.PENDING:
            return None
        board.decide_action(card_id, USER_ROLE, granted, reason=note)
        return card_id
    return mutate(approval["tenant_id"], apply)


def execute_action(tenant_id, auth, card_id, action):
    """The guard a tool calls immediately before an irreversible / spend /
    overreach action. Passes only for the card's proposer, only for the
    exact action, only after the user confirmed it, and only once: both the
    card (Board.guard_action) and its approval (used=1) are spent."""
    role = role_of(auth)
    approval = approvals_service.approval_for_card(tenant_id, card_id)
    if approval is None:
        raise FleetNotFound(f"unknown action card {card_id}")
    if approval["status"] != "granted" or approval.get("used"):
        raise FleetError(f"{card_id} is not confirmed by the user, or was already used")

    def apply(board):
        c = board.cards.get(card_id)
        if c is None:
            raise FleetNotFound(f"unknown action card {card_id}")
        if c.proposed_by != role:
            raise FleetError(f"{card_id} may only be executed by its proposer")
        return board.guard_action(card_id, action)
    card = mutate(tenant_id, apply, acting_agent_id=auth.get("agent_id"))
    db.consume_approval(approval["approval_id"])
    return card


def reconcile_action_cards(tenant_id):
    """A decided approval whose board write was lost (crash between the
    approval decision and the card write) is applied on the next sweep."""
    board = read_board(tenant_id)
    for c in board.cards.values():
        if c.status != CardStatus.PENDING:
            continue
        row = approvals_service.approval_for_card(tenant_id, c.id)
        if row is not None and row["status"] in ("granted", "denied"):
            on_approval_decided(row)


def sweep_tenant(tenant_id):
    """No-AI routine pass for one tenant: lease expiry, due question
    defaults, overdue heartbeats (reported, not acted on), and lost
    action-card decisions."""
    reconcile_action_cards(tenant_id)

    def apply(board):
        res = dict(board.sweep(actor=SWEEP_ACTOR))
        res["overdue_heartbeats"] = board.overdue_heartbeats()
        return res
    result = mutate(tenant_id, apply, sweep=False)
    from app import ledger as ledger_service
    result["deliveries"] = ledger_service.retry_due(tenant_id=tenant_id)
    # Taskflow step 2: named-ack ladder (30m/60m/7d) on the same sweep.
    from app import named_acks
    result["named_acks"] = named_acks.sweep(
        tenant_id, lead=lead_agent_for(tenant_id), roster=_roster())
    return result


def sweep_all():
    out = {}
    for tenant_id in db.list_fleet_board_tenants():
        try:
            out[tenant_id] = sweep_tenant(tenant_id)
        except Exception as exc:  # noqa: BLE001 -- one tenant must not stop the others
            logger.warning("fleet sweep failed for %s (%s)", tenant_id, exc)
    return out


def sweep_interval_seconds():
    raw = os.environ.get(SWEEP_INTERVAL_ENV, "")
    try:
        return max(5, int(raw)) if raw else DEFAULT_SWEEP_SECONDS
    except ValueError:
        return DEFAULT_SWEEP_SECONDS


async def sweep_loop():
    """Background task (main._start_fleet_sweep). Same shape as
    events.forwarder_loop / subscriptions.review_loop: a failed pass is
    logged and retried next cycle; only cancellation exits. No AI runs."""
    import asyncio

    from starlette.concurrency import run_in_threadpool

    import time as _time
    next_lease = 0.0
    while True:
        try:
            # Item 6: urgent reply ladder every 10s (one indexed
            # SELECT when idle, zero outbound); lease sweep keeps
            # its configured interval.
            from app import ledger as ledger_service
            await run_in_threadpool(
                ledger_service.fast_sweep, lead_for=lead_agent_for)
            if _time.monotonic() >= next_lease:
                next_lease = _time.monotonic() + sweep_interval_seconds()
                await run_in_threadpool(orchestration.fleet_lease_sweep)
        except Exception as exc:  # noqa: BLE001 -- keep the sweep alive
            logger.warning("fleet sweep loop failed (%s); retrying next cycle", exc)
        await asyncio.sleep(10)


# ---------- read views ----------

def _iso(d):
    return d.isoformat() if d is not None else None


def task_view(t, links=None):
    return {
        "task_id": t.id,
        "title": t.title,
        "status": t.status.value,
        "status_label": TASK_STATUS_LABELS[t.status],
        "dispatcher": t.dispatcher,
        "reviewer": t.reviewer,
        "assignee": t.assignee,
        "hub_status": orchestration.hub_status_for(t.status.value),
        "hub_task_id": (links or {}).get(t.id),
        "holder": t.holder,
        "current_attempt": t.current_attempt,
        "lease_expires": _iso(t.lease_expires),
        "lease_minutes": int(t.lease_length.total_seconds() // 60) if t.lease_length else None,
        "depends_on": list(t.depends_on),
        "instruction": {"text": t.instruction.text, "kind": t.instruction.kind,
                        "source": t.instruction.source},
        "instruction_version": t.instruction_version,
        "deliverables": [x for x in t.deliverables if isinstance(x, str)],
        "acceptance_criteria": [dict(c) for c in t.acceptance_criteria
                                if isinstance(c, dict)],
        "non_goals": [dict(n) for n in t.non_goals if isinstance(n, dict)],
        "change_log": [dict(c) for c in t.change_log if isinstance(c, dict)],
        "priority": t.priority, "blocking_release": t.blocking_release,
        "unresolved": list(t.unresolved),
        "conclusion": ({"instruction_version": t.conclusion.instruction_version,
                        "head": t.conclusion.head, "verdict": t.conclusion.verdict,
                        "by": t.conclusion.by, "stale": t.conclusion.stale}
                       if t.conclusion else None),
        "claimed_instruction_version": t.claimed_instruction_version,
        "restatement": t.restatement,
        "parent": t.parent,
        "category": getattr(t, "category", "") or "ordinary",
        "handoff_at": _iso(getattr(t, "handoff_at", None)),
        "handoff_from": getattr(t, "handoff_from", None),
        "ack_stage": getattr(t, "ack_stage", 0),
        "reassigned_from": list(getattr(t, "reassigned_from", []) or []),
        "claim_frozen": bool(getattr(t, "claim_frozen", False)),
        "version": t.version,
        "banned_methods": list(t.banned_methods),
        "attempts": [
            {"attempt_id": a.id, "role": a.role, "status": a.status.value,
             "started_at": _iso(a.started_at), "ended_at": _iso(a.ended_at), "note": a.note}
            for a in t.attempts
        ],
        "snapshot": {
            "goal": t.snapshot.goal, "acceptance": list(t.snapshot.acceptance),
            "done": list(t.snapshot.done), "failed": list(t.snapshot.failed),
            "decisions": list(t.snapshot.decisions), "blocker": t.snapshot.blocker,
            "next_steps": list(t.snapshot.next_steps), "cautions": list(t.snapshot.cautions),
            "updated_at": _iso(t.snapshot.updated_at), "updated_by": t.snapshot.updated_by,
            "attempt_id": t.snapshot.attempt_id,
        },
        "events": [
            {"at": _iso(e.at), "role": e.role, "verb": e.verb, "ref": e.ref, "detail": e.detail}
            for e in t.events
        ],
    }


def heartbeat_view(hb, now):
    holds = hb.status in (AgentStatus.WORKING, AgentStatus.BLOCKED)
    return {
        "role": hb.role,
        "status": hb.status.value,
        "attempt_id": hb.attempt_id,
        "at": _iso(hb.at),
        "lease_expires": _iso(hb.lease_expires),
        "progress": hb.progress,
        "overdue": bool(holds and hb.at is not None and now - hb.at > HEARTBEAT_MAX_GAP),
        # Only a held attempt can expire: a DONE/IDLE heartbeat keeps
        # its old lease_expires value and must not read as expired.
        "lease_expired": bool(holds and hb.lease_expires is not None
                              and hb.lease_expires <= now),
        "presence_state": (
            "lease_expired" if holds and hb.lease_expires is not None and hb.lease_expires <= now
            else "online" if hb.at is not None and now - hb.at <= HEARTBEAT_MAX_GAP
            else "offline"),
        "line": hb.line(),
    }


def _named_board_summary(tenant_id, now):
    from app import named_acks
    return named_acks.board_summary(tenant_id, now=now)


def board_view(tenant_id):
    board = read_board(tenant_id)
    now = _utc_now()
    links = db.list_fleet_task_links(tenant_id)
    tasks = sorted(board.tasks.values(), key=lambda x: x.id)
    approval_ids = {}
    for c in board.cards.values():
        row = approvals_service.approval_for_card(tenant_id, c.id)
        approval_ids[c.id] = row["approval_id"] if row else None
    return {
        # taskflow step 3 B6 v3: server clock anchor, same `now`
        # heartbeat_view lease_expired is judged against.
        "server_time": _iso(now),
        "tasks": [task_view(t, links) for t in tasks],
        "heartbeats": [heartbeat_view(h, now)
                       for h in sorted(board.status_table.values(), key=lambda x: x.role)],
        "questions": [
            {"question_id": q.id, "attempt_id": q.attempt_id, "raised_by": q.raised_by,
             "text": q.text, "options": dict(q.options), "recommendation": q.recommendation,
             "resolver": q.resolver, "reversible": q.reversible,
             "default_option": q.default_option, "default_at": _iso(q.default_at),
             "resolution": q.resolution, "resolved_by": q.resolved_by,
             "raised_at": _iso(q.raised_at),
             "expires_at": _iso(getattr(q, "expires_at", None)),
             "default_executed": bool(getattr(q, "default_executed", False)),
             "escalated": bool(getattr(q, "escalated", False))}
            for q in sorted(board.questions.values(), key=lambda x: x.id)
        ],
        "action_cards": [
            {"card_id": c.id, "approval_id": approval_ids.get(c.id),
             "attempt_id": c.attempt_id, "proposed_by": c.proposed_by,
             "action": c.action, "kind": c.kind.value, "impact": c.impact,
             "if_not_done": c.if_not_done, "rollback": c.rollback, "confirmer": c.confirmer,
             "status": c.status.value, "decided_by": c.decided_by,
             "decided_at": _iso(c.decided_at), "reason": c.reason}
            for c in sorted(board.cards.values(), key=lambda x: x.id)
        ],
        "in_review": [t.id for t in tasks if t.status == TaskStatus.IN_REVIEW],
        "pending_handoff": [t.id for t in tasks
                            if t.status == TaskStatus.PENDING_HANDOFF],
        "claimable": [t.id for t in board.claimable()],  # priority order
        # Taskflow step 2: named-ack open count/oldest + presence roster
        # (registry-grouped, this tenant only).
        **_named_board_summary(tenant_id, now),
    }
