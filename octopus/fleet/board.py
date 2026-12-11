from __future__ import annotations
import threading
from dataclasses import fields as dc_fields, replace as dc_replace
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

from .constants import (LEASE_DEFAULT, LEASE_MAX, HEARTBEAT_MAX_GAP, BREAKER_SAME_METHOD,
                        BREAKER_TASK_ATTEMPTS, SNAPSHOT_MAX_LINES, QUESTION_DEFAULT_AFTER,
                        LEAD_ROLE)
from .models import (AgentStatus, TaskStatus, AttemptStatus, ActionKind, CardStatus,
                     Attempt, Snapshot, Event, Task, Heartbeat, Question, ActionCard)


class FleetError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse_attempt(attempt_id: str):
    task_id, _, k = attempt_id.partition("#")
    if not k.isdigit():
        raise FleetError(f"bad attempt id {attempt_id!r}, expected T-NNN#k")
    return task_id, int(k)


class Board:
    """Single source of truth for the five P0 capabilities. All mutations take one
    lock; a persistent backend should use Task.version as compare-and-swap so that
    'two claim at once' resolves to the earliest writer."""

    def __init__(self, clock: Callable[[], datetime] = _now,
                 on_event: Optional[Callable[[Event], None]] = None):
        self.clock = clock
        self.tasks = {}
        self.status_table = {}   # one row per role, overwritten (never Crosswalk)
        self.questions = {}
        self.cards = {}
        self._lock = threading.RLock()
        self._q_seq = 0
        self._a_seq = 0
        self.on_event = on_event   # route to wake.event_wake_targets

    # ---------- helpers ----------
    def _event(self, task, role, verb, ref, detail=""):
        ev = Event(self.clock(), role, verb, ref, detail)
        if task is not None:
            task.events.append(ev)
            task.version += 1
        if self.on_event:
            self.on_event(ev)
        return ev

    def _task(self, task_id) -> Task:
        t = self.tasks.get(task_id)
        if not t:
            raise FleetError(f"unknown task {task_id}")
        return t

    def _attempt(self, attempt_id):
        task_id, _ = parse_attempt(attempt_id)
        t = self._task(task_id)
        for a in t.attempts:
            if a.id == attempt_id:
                return t, a
        raise FleetError(f"unknown attempt {attempt_id}")

    def _require_current(self, attempt_id, role) -> Task:
        t, a = self._attempt(attempt_id)
        if t.current_attempt != attempt_id or a.status != AttemptStatus.ACTIVE:
            raise FleetError(f"{attempt_id} is not the current attempt of {t.id}; re-read the board")
        if t.holder != role:
            raise FleetError(f"{role} does not hold {t.id}")
        return t

    def _dep_done(self, dep) -> bool:
        if dep.startswith("Q-"):
            q = self.questions.get(dep)
            return bool(q and q.resolution)
        d = self.tasks.get(dep)
        return bool(d and d.status == TaskStatus.DONE)

    def _set_status(self, role, status, attempt_id=None, lease=None, progress=""):
        if role:
            self.status_table[role] = Heartbeat(role, status, attempt_id, self.clock(), lease, progress)

    def _reopen(self, t: Task):
        # snapshot is deliberately kept so the next claimer continues from it
        t.status, t.holder, t.current_attempt, t.lease_expires = TaskStatus.OPEN, None, None, None

    # ---------- tasks ----------
    def add_task(self, task_id, title, depends_on=(), parent=None, status=TaskStatus.OPEN) -> Task:
        with self._lock:
            if task_id in self.tasks:
                raise FleetError(f"{task_id} exists")
            t = Task(task_id, title, list(depends_on), status=status, parent=parent)
            self.tasks[task_id] = t
            return t

    def claimable(self):
        with self._lock:
            return [t for t in self.tasks.values()
                    if t.status == TaskStatus.OPEN and all(self._dep_done(d) for d in t.depends_on)]

    # ---------- 2. claim + lease ----------
    def claim(self, task_id, role, lease: Optional[timedelta] = None,
              expected_version: Optional[int] = None) -> str:
        with self._lock:
            t = self._task(task_id)
            if expected_version is not None and t.version != expected_version:
                raise FleetError(f"{task_id} changed since read; someone claimed first, back off")
            if t.status != TaskStatus.OPEN:
                raise FleetError(f"{task_id} is {t.status.value}, not open")
            missing = [d for d in t.depends_on if not self._dep_done(d)]
            if missing:
                raise FleetError(f"{task_id} has unfinished deps {missing}")
            lease = lease or LEASE_DEFAULT
            if lease > LEASE_MAX:
                raise FleetError("lease longer than 4h")
            aid = f"{t.id}#{len(t.attempts) + 1}"   # attempt numbers only grow
            now = self.clock()
            t.attempts.append(Attempt(aid, role, now))
            t.status, t.holder, t.current_attempt = TaskStatus.CLAIMED, role, aid
            t.lease_length, t.lease_expires = lease, now + lease
            self._event(t, role, "claim", aid)
            self._set_status(role, AgentStatus.WORKING, aid, t.lease_expires, "claimed")
            return aid

    def release(self, attempt_id, role, reason="") -> None:
        with self._lock:
            t = self._require_current(attempt_id, role)
            _, a = self._attempt(attempt_id)
            a.status, a.ended_at, a.note = AttemptStatus.RELEASED, self.clock(), reason
            self._reopen(t)
            self._event(t, role, "release", attempt_id, reason)
            self._set_status(role, AgentStatus.IDLE)

    # ---------- 1. heartbeat + status ----------
    def heartbeat(self, role, status: AgentStatus, attempt_id=None, progress="") -> Heartbeat:
        with self._lock:
            status = AgentStatus(status)
            if status == AgentStatus.LOST:
                raise FleetError("'lost' can only be set by others (sweep)")
            lease = None
            if attempt_id:
                t = self._require_current(attempt_id, role)
                if t.lease_expires and self.clock() > t.lease_expires:
                    raise FleetError(f"lease on {attempt_id} already expired; re-read the board")
                t.lease_expires = self.clock() + (t.lease_length or LEASE_DEFAULT)
                lease = t.lease_expires
                if t.status == TaskStatus.CLAIMED and status == AgentStatus.WORKING:
                    t.status = TaskStatus.IN_PROGRESS
                t.version += 1
            elif status in (AgentStatus.WORKING, AgentStatus.BLOCKED):
                raise FleetError("working/blocked heartbeats must carry an attempt id")
            hb = Heartbeat(role, status, attempt_id, self.clock(), lease, progress)
            self.status_table[role] = hb
            return hb

    def overdue_heartbeats(self):
        """Lease holders past the 30-min heartbeat gap (warning; not lost until lease expiry)."""
        now = self.clock()
        return [r for r, hb in self.status_table.items()
                if hb.status in (AgentStatus.WORKING, AgentStatus.BLOCKED)
                and now - hb.at > HEARTBEAT_MAX_GAP]

    def sweep(self, actor="sweeper") -> dict:
        """Lazy check run by any agent on wake (or a no-AI scheduled script).
        Expired lease => holder 'lost', attempt 'expired', task back to open.
        Also applies due defaults of reversible questions."""
        with self._lock:
            now, lost, defaulted = self.clock(), [], []
            for t in list(self.tasks.values()):
                if t.current_attempt and t.lease_expires and now > t.lease_expires:
                    _, a = self._attempt(t.current_attempt)
                    a.status, a.ended_at = AttemptStatus.EXPIRED, now
                    lost.append((t.holder, a.id))
                    self._set_status(t.holder, AgentStatus.LOST, a.id, t.lease_expires, "lease expired")
                    self._event(t, actor, "mark_lost_and_return", a.id)
                    self._reopen(t)
            for q in list(self.questions.values()):
                if (not q.resolution and q.reversible and q.default_option
                        and q.default_at and now >= q.default_at):
                    self.resolve_question(q.id, q.default_option, actor, _default=True)
                    defaulted.append(q.id)
            return {"lost": lost, "defaulted": defaulted}

    # ---------- delivery / review ----------
    def deliver(self, attempt_id, role, output_ref) -> bool:
        """True: task moved to review. False: stale attempt, kept as reference only."""
        with self._lock:
            t, a = self._attempt(attempt_id)
            if t.current_attempt != attempt_id or a.status != AttemptStatus.ACTIVE or t.holder != role:
                a.status = AttemptStatus.STALE_DELIVERY
                t.reference_outputs.append(f"{attempt_id}: {output_ref}")
                self._event(t, role, "deliver", attempt_id, "stale: reference only")
                return False
            a.status, a.ended_at = AttemptStatus.DELIVERED, self.clock()
            t.status, t.lease_expires = TaskStatus.IN_REVIEW, None
            t.reference_outputs.append(f"{attempt_id}: {output_ref}")
            self._event(t, role, "deliver", attempt_id, output_ref)
            self._set_status(role, AgentStatus.DONE, attempt_id, None, "delivered")
            return True

    def review(self, task_id, reviewer, accept: bool, note="") -> None:
        with self._lock:
            t = self._task(task_id)
            if t.status != TaskStatus.IN_REVIEW:
                raise FleetError(f"{task_id} is not in review")
            if reviewer == t.holder:
                raise FleetError("executor may not accept own task")
            ref = t.current_attempt or t.id
            if accept:
                t.status = TaskStatus.DONE
                self._event(t, reviewer, "accept_done", ref, note)
            else:
                self._event(t, reviewer, "return_for_changes", ref, note)
                self._reopen(t)

    # ---------- 3. handoff snapshot ----------
    def update_snapshot(self, attempt_id, role, **fields) -> Snapshot:
        with self._lock:
            t = self._require_current(attempt_id, role)
            allowed = {f.name for f in dc_fields(Snapshot)} - {"updated_at", "updated_by", "attempt_id"}
            new = dc_replace(t.snapshot, acceptance=list(t.snapshot.acceptance), done=list(t.snapshot.done),
                             failed=list(t.snapshot.failed), decisions=list(t.snapshot.decisions),
                             next_steps=list(t.snapshot.next_steps), cautions=list(t.snapshot.cautions))
            for k, v in fields.items():
                if k not in allowed:
                    raise FleetError(f"unknown snapshot field {k}")
                setattr(new, k, v)
            new.updated_at, new.updated_by, new.attempt_id = self.clock(), role, attempt_id
            body = len(render_snapshot(new).splitlines()) - 1   # minus header
            if body > SNAPSHOT_MAX_LINES:
                raise FleetError(f"snapshot is {body} lines; keep it within {SNAPSHOT_MAX_LINES}")
            t.snapshot = new   # overwrite as a whole
            t.version += 1
            return new

    def handoff_view(self, task_id) -> str:
        """What a replacement reads instead of the full Crosswalk history."""
        return render_task_card(self._task(task_id))

    # ---------- 4. blocked handling ----------
    def record_failure(self, attempt_id, role, method, why) -> dict:
        with self._lock:
            t = self._require_current(attempt_id, role)
            m = method.strip().lower()
            t.method_failures[m] = t.method_failures.get(m, 0) + 1
            n = t.method_failures[m]
            t.snapshot.failed.append(f"[{m}] {why} (#{n})")
            tripped = n >= BREAKER_SAME_METHOD and m not in t.banned_methods
            if tripped:
                t.banned_methods.append(m)
                t.snapshot.failed[-1] += " - breaker tripped"
                self._event(t, role, "breaker_switch", attempt_id, f"[{m}] banned")
            t.version += 1
            return {"method_failures": n, "breaker_tripped": tripped, "banned": list(t.banned_methods)}

    def check_method(self, task_id, method) -> None:
        if method.strip().lower() in self._task(task_id).banned_methods:
            raise FleetError(f"method [{method}] is banned on {task_id} by circuit breaker; switch route")

    def fail_attempt(self, attempt_id, role, why) -> dict:
        """Whole attempt failed. 3 failed attempts on one task -> blocked + escalate to lead."""
        with self._lock:
            t = self._require_current(attempt_id, role)
            _, a = self._attempt(attempt_id)
            a.status, a.ended_at, a.note = AttemptStatus.FAILED, self.clock(), why
            failed = sum(1 for x in t.attempts if x.status == AttemptStatus.FAILED)
            self._reopen(t)
            escalated = failed >= BREAKER_TASK_ATTEMPTS
            if escalated:
                t.status = TaskStatus.BLOCKED
                self._event(t, role, "escalate", attempt_id, f"{failed} failed attempts -> {LEAD_ROLE}")
            else:
                self._event(t, role, "release", attempt_id, f"failed: {why}")
            self._set_status(role, AgentStatus.IDLE)
            return {"failed_attempts": failed, "escalated_to": LEAD_ROLE if escalated else None}

    def raise_question(self, attempt_id, role, text, options: dict, recommendation, resolver,
                       reversible: bool, default_option=None, blocked_part=None,
                       hand_off_part=False, release_parent=False) -> dict:
        """Never wait idle: register Q, split the blocked part (suspended or handed off),
        optionally release the parent, and return what to claim next."""
        with self._lock:
            t = self._require_current(attempt_id, role)
            if not options or len(options) < 2:
                raise FleetError("a question needs at least 2 options")
            if not resolver:
                raise FleetError("a question needs a named resolver role")
            if default_option and not reversible:
                raise FleetError("irreversible questions may not have a default")
            if default_option and default_option not in options:
                raise FleetError("default must be one of the options")
            self._q_seq += 1
            qid = f"Q-{self._q_seq:03d}"
            now = self.clock()
            q = Question(qid, attempt_id, role, text, dict(options), recommendation, resolver,
                         reversible, default_option,
                         now + QUESTION_DEFAULT_AFTER if default_option else None, raised_at=now)
            self.questions[qid] = q
            t.snapshot.blocker = qid
            self._event(t, role, "block", attempt_id, f"{qid} -> {resolver}")
            sub_id = None
            if blocked_part:
                n = len([x for x in self.tasks if x.startswith(t.id + ".")]) + 1
                sub_id = f"{t.id}.{n}"
                self.add_task(sub_id, blocked_part, depends_on=[qid], parent=t.id,
                              status=TaskStatus.OPEN if hand_off_part else TaskStatus.SUSPENDED)
                self._event(t, role, "split", attempt_id,
                            f"{sub_id} {'handed off' if hand_off_part else 'suspended'} on {qid}")
            if release_parent:
                self.release(attempt_id, role, f"whole task blocked on {qid}")
            else:
                self._set_status(role, AgentStatus.WORKING, attempt_id, t.lease_expires,
                                 f"{qid} raised; continuing unblocked part")
            nxt = [x.id for x in self.claimable() if x.id != t.id]
            q.switched_to = nxt[0] if (nxt and release_parent) else None
            return {"question": qid, "subtask": sub_id, "next_claimable": nxt}

    def resolve_question(self, qid, option, resolver_role, _default=False):
        with self._lock:
            q = self.questions[qid]
            if q.resolution:
                raise FleetError(f"{qid} already resolved ({q.resolution}); first answer wins")
            if not _default and resolver_role != q.resolver:
                raise FleetError(f"{qid} must be resolved by {q.resolver}")
            if option not in q.options:
                raise FleetError("unknown option")
            q.resolution, q.resolved_by = option, ("default" if _default else resolver_role)
            reopened = []
            for t in self.tasks.values():
                if qid in t.depends_on and t.status == TaskStatus.SUSPENDED:
                    t.status = TaskStatus.OPEN
                    reopened.append(t.id)
                    self._event(t, q.resolved_by, "unblock", qid, f"option {option}")
                if t.snapshot.blocker == qid:
                    t.snapshot.blocker = "none"
                    t.snapshot.decisions.append(f"{qid} -> {option} (by {q.resolved_by})")
            return reopened

    # action cards: hard guard for irreversible / spend / overreach
    def propose_action(self, attempt_id, role, action, kind, impact, if_not_done,
                       rollback, confirmer) -> str:
        with self._lock:
            t = self._require_current(attempt_id, role)
            self._a_seq += 1
            cid = f"A-{self._a_seq:03d}"
            self.cards[cid] = ActionCard(cid, attempt_id, role, action, ActionKind(kind), impact,
                                         if_not_done, rollback, confirmer)
            self._event(t, role, "action_card", attempt_id, f"{cid} {ActionKind(kind).value} -> {confirmer}")
            return cid

    def decide_action(self, card_id, who, confirm: bool, reason="") -> None:
        with self._lock:
            c = self.cards[card_id]
            if who != c.confirmer:
                raise FleetError(f"{card_id} must be decided by {c.confirmer}")
            if c.status != CardStatus.PENDING:
                raise FleetError(f"{card_id} already {c.status.value}")
            c.status = CardStatus.CONFIRMED if confirm else CardStatus.REJECTED
            c.decided_by, c.decided_at, c.reason = who, self.clock(), reason
            if not confirm and reason:
                t, _ = self._attempt(c.attempt_id)
                t.snapshot.decisions.append(f"{card_id} rejected: {reason} -> switch route")

    def guard_action(self, card_id, action) -> ActionCard:
        """Call right before executing any irreversible/spend/overreach tool.
        Raises unless the exact action's card is confirmed; one use only."""
        with self._lock:
            c = self.cards.get(card_id)
            if not c or c.action != action:
                raise FleetError("no action card for this exact action")
            if c.status != CardStatus.CONFIRMED:
                raise FleetError(f"{card_id} is {c.status.value}; not confirmed")
            c.status = CardStatus.EXECUTED
            return c


# ---------- rendering ----------
def _ts(d):
    return d.isoformat(timespec="minutes") if d else "-"


def render_snapshot(s: Snapshot) -> str:
    L = [f"## Handoff snapshot (updated {_ts(s.updated_at)} by {s.updated_by or '-'} @ {s.attempt_id or '-'})",
         f"**Goal**: {s.goal or '-'}", "**Acceptance**:"]
    L += [f"- [ ] {x}" for x in s.acceptance] or ["- -"]
    L += ["**Done**:"] + ([f"- {x}" for x in s.done] or ["- -"])
    L += ["**Tried and failed**:"] + ([f"- {x}" for x in s.failed] or ["- -"])
    L += ["**Decisions**:"] + ([f"- {x}" for x in s.decisions] or ["- -"])
    L += [f"**Blocker**: {s.blocker}", "**Next**:"]
    L += [f"{i}. {x}" for i, x in enumerate(s.next_steps, 1)] or ["1. -"]
    if s.cautions:
        L += ["**Cautions**:"] + [f"- {x}" for x in s.cautions]
    return "\n".join(L)


def render_task_card(t: Task) -> str:
    head = [f"Task: {t.id}  Title: {t.title}", f"Status: {t.status.value}",
            f"Depends on: {', '.join(t.depends_on) or '-'}", f"Holder: {t.holder or '-'}",
            f"Current attempt: {t.current_attempt or '-'}", f"Lease expires: {_ts(t.lease_expires)}",
            "Attempts:"]
    head += [f"  {a.id} {a.role} {_ts(a.started_at)} {a.status.value}" + (f" ({a.note})" if a.note else "")
             for a in t.attempts] or ["  -"]
    if t.banned_methods:
        head.append(f"Banned methods: {', '.join(t.banned_methods)}")
    return "\n".join(head + ["", render_snapshot(t.snapshot), "", "## Events (append-only)"]
                     + [e.line() for e in t.events])
