from __future__ import annotations
import threading
import unicodedata
from dataclasses import fields as dc_fields, replace as dc_replace
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

from .constants import (LEASE_DEFAULT, LEASE_MAX, HEARTBEAT_MAX_GAP, BREAKER_SAME_METHOD,
                        BREAKER_TASK_ATTEMPTS, SNAPSHOT_MAX_LINES, QUESTION_DEFAULT_AFTER,
                        QUESTION_EXPIRES_AFTER, HANDOFF_REMIND_AFTER, HANDOFF_CHECK_AFTER,
                        HANDOFF_REASSIGN_AFTER, TASK_CATEGORIES, PAYMENT_KEYWORDS,
                        R01_KEYWORDS, LEAD_ROLE, OWNER_ROLE, USER_ROLE)
from .models import (AgentStatus, TaskStatus, TASK_STATUS_LABELS, TASK_TRANSITIONS,
                     AttemptStatus, ActionKind, CardStatus,
                     Attempt, Snapshot, Event, Task, Heartbeat, Question, ActionCard, Instruction, Conclusion,
                     clean_surrogates)


class FleetError(Exception):
    pass


# Blank-rendering glyphs whose Unicode category looks like content
# (Lo/So): hangul fillers and braille blank render as empty space.
# U+FFFD/U+FFFC included (F5r): a lone surrogate sanitizes to U+FFFD,
# and a field made only of replacement/object-replacement chars is
# content-free, so poisoned six fields stay gate-closed.
_BLANK_GLYPHS = frozenset("\u115f\u1160\u2800\u3164\uffa0\ufffd\ufffc")
# Categories that never carry content on their own: control, format,
# surrogate, private-use, unassigned, and combining marks (Mn/Mc/Me)
# with no base character. Punctuation, symbols and emoji still count.
_NON_CONTENT_CATS = frozenset(
    ("Cc", "Cf", "Cs", "Co", "Cn", "Mn", "Mc", "Me"))


def _visible(s) -> bool:
    """S-F4/F4r: text is visible only with at least one genuinely
    content-bearing character. Whitespace, format chars (U+200B ZWSP),
    control chars, blank glyphs, standalone combining marks and
    unassigned/private-use code points are all blank; a six-field card
    made only of those must not pass the completeness gate."""
    return isinstance(s, str) and any(
        not ch.isspace() and ch not in _BLANK_GLYPHS
        and unicodedata.category(ch) not in _NON_CONTENT_CATS
        for ch in s)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse_attempt(attempt_id: str):
    attempt_id = clean_surrogates(attempt_id)
    task_id, _, k = attempt_id.partition("#")
    if not k.isdigit():
        raise FleetError(f"bad attempt id {attempt_id!r}, expected T-NNN#k")
    return task_id, int(k)


class Board:
    """Single source of truth for the five P0 capabilities. All mutations take one
    lock; a persistent backend should use Task.version as compare-and-swap so that
    'two claim at once' resolves to the earliest writer."""

    def __init__(self, clock: Callable[[], datetime] = _now,
                 on_event: Optional[Callable[[Event], None]] = None,
                 roster=()):
        self.clock = clock
        # 替补链 (N3): ordered member roles for handoff reassign; muse
        # must be in the chain (fleet rule) -- enforced by the wiring
        # that supplies it, the Board only walks it in order. Empty =
        # chain end immediately (Q to lead), never a guessed member.
        self.roster = [self._norm(r) for r in roster if isinstance(r, str) and r.strip()]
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

    def _norm(self, role):
        # F5r: roles are dict keys / trust comparisons; clean first so
        # a surrogate role can neither freeze saves nor slip a match.
        return clean_surrogates(role).strip().lower() \
            if isinstance(role, str) else role

    def _snapshot_lines(self, snapshot) -> int:
        return len(render_snapshot(snapshot).splitlines()) - 1  # minus header

    def _trim_snapshot(self, snapshot) -> None:
        # Enforce the 20-line cap on internal appends: drop the oldest
        # entries from the longest list until the rendered snapshot fits.
        # Latest entries are kept; nothing here raises.
        while self._snapshot_lines(snapshot) > SNAPSHOT_MAX_LINES:
            lists = [snapshot.failed, snapshot.decisions, snapshot.done, snapshot.next_steps]
            longest = max(lists, key=len)
            if not longest:
                break
            longest.pop(0)

    def _task(self, task_id) -> Task:
        task_id = clean_surrogates(task_id)
        t = self.tasks.get(task_id)
        if not t:
            raise FleetError(f"unknown task {task_id}")
        return t

    def _attempt(self, attempt_id):
        attempt_id = clean_surrogates(attempt_id)
        task_id, _ = parse_attempt(attempt_id)
        t = self._task(task_id)
        for a in t.attempts:
            if a.id == attempt_id:
                return t, a
        raise FleetError(f"unknown attempt {attempt_id}")

    def _require_current(self, attempt_id, role) -> Task:
        attempt_id = clean_surrogates(attempt_id)
        t, a = self._attempt(attempt_id)
        role = self._norm(role)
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

    def _unresolved_questions(self, t: Task):
        """Unresolved questions raised on this task (origin attempt),
        in raise order. B5/B5-R1: these block reopening/claiming."""
        return [q for q in self.questions.values()
                if not q.resolution
                and q.attempt_id.partition("#")[0] == t.id]

    def _unresolved_blocker(self, t: Task):
        """The unresolved Q that must keep this card unclaimable:
        the snapshot blocker if it is still unresolved, else the
        earliest unresolved origin Q. None when no Q is pending."""
        existing = t.snapshot.blocker
        if existing and existing in self.questions \
                and not self.questions[existing].resolution:
            return existing
        pending = self._unresolved_questions(t)
        return pending[0].id if pending else None

    def _set_blocker_preserving(self, t: Task, qid):
        """Point snapshot.blocker at qid unless an earlier unresolved
        Q already blocks the card (B5: a newer Q never overwrites an
        unresolved blocker, so resolving the newer one cannot
        unblock the card while the earlier decision is pending)."""
        existing = t.snapshot.blocker
        if existing and existing != qid and existing in self.questions \
                and not self.questions[existing].resolution:
            return
        others = [q for q in self._unresolved_questions(t) if q.id != qid]
        t.snapshot.blocker = others[0].id if others else qid

    def _reopen(self, t: Task):
        # snapshot is deliberately kept so the next claimer continues from it
        # B5-R1: never reopen to a claimable state while an origin Q
        # (especially an irreversible one) is unresolved -- fail /
        # release / lease-expiry / return-for-changes all land here,
        # so the guard lives at this root, not per caller. The card
        # stays BLOCKED with the pending Q as blocker; resolving
        # that Q reopens it (resolve_question).
        t.holder, t.current_attempt, t.lease_expires = None, None, None
        t.assignee = None
        blocker = self._unresolved_blocker(t)
        if blocker:
            t.status = TaskStatus.BLOCKED
            t.snapshot.blocker = blocker
            t.handoff_at, t.ack_stage = None, 0
        else:
            t.status = TaskStatus.OPEN

    def check_transition(self, t: Task, target: TaskStatus):
        target = TaskStatus(target)
        if target not in TASK_TRANSITIONS.get(t.status, set()):
            raise FleetError(
                f"illegal transition {t.id}: {t.status.value} ({TASK_STATUS_LABELS[t.status]})"
                f" -> {target.value} ({TASK_STATUS_LABELS[target]})")
        return target

    def _can_close(self, t: Task, role) -> bool:
        """Only the dispatcher （派单方） or reviewer （验收方） may complete.
        Legacy cards recorded neither: any non-executor may review (the
        pre-nine-state rule), so old boards do not deadlock."""
        role = self._norm(role)
        if role == t.holder:
            return False
        if t.dispatcher is None and t.reviewer is None:
            return True
        return role in {self._norm(t.dispatcher), self._norm(t.reviewer)}

    # ---------- taskflow step 1 helpers (v3 N3/N4) ----------
    @staticmethod
    def category_keyword_hit(title, instruction_text="", extra_texts=()):
        """N4 tripwire: (category, keyword) the text trips, or None.
        Payment checked first: a spend card that also merges is still
        never auto-reassigned either way, payment Q goes to the lead."""
        text = " ".join([str(title or ""), str(instruction_text or "")]
                        + [str(x) for x in extra_texts]).lower()
        for kw in PAYMENT_KEYWORDS:
            if kw in text:
                return "payment", kw
        for kw in R01_KEYWORDS:
            if kw in text:
                return "r01", kw
        return None

    def _block_with_question(self, t, actor, attempt_id, text, resolver):
        """卡住 + Q (N4/N3 chain end): the card stops, a question
        carries the decision to a human; resolving it reopens the card
        (resolve_question B4 path). Returns the Q id."""
        self._q_seq += 1
        qid = f"Q-{self._q_seq:03d}"
        now = self.clock()
        self.questions[qid] = Question(
            qid, attempt_id or f"{t.id}#0", actor, text,
            {"reassign": "改派给指定成员 (人工指定, 不自动)",
             "abandon": "作废这张卡"},
            "reassign", resolver, False, None, None, raised_at=now,
            expires_at=now + QUESTION_EXPIRES_AFTER)
        t.status = TaskStatus.BLOCKED
        t.holder, t.current_attempt, t.lease_expires = None, None, None
        t.assignee = None
        t.handoff_at, t.ack_stage = None, 0
        self._set_blocker_preserving(t, qid)
        self._trim_snapshot(t.snapshot)
        return qid

    def _expire_attempt(self, t, actor, verb):
        """Lease expiry, one branch for sweep and return_expired (N4):
        payment/R-01 cards never return to the pool and are never
        auto-reassigned -- blocked + Q (payment to lead, R-01 to the
        user). Ordinary cards reopen per G-36. Returns Q id or None."""
        _, a = self._attempt(t.current_attempt)
        a.status, a.ended_at = AttemptStatus.EXPIRED, self.clock()
        holder = t.holder
        hb = self.status_table.get(holder) if holder else None
        if not hb or not hb.attempt_id or hb.attempt_id == a.id:
            self._set_status(holder, AgentStatus.LOST, a.id,
                             t.lease_expires, "lease expired")
        if t.category in ("payment", "r01"):
            resolver = LEAD_ROLE if t.category == "payment" else USER_ROLE
            qid = self._block_with_question(
                t, actor, a.id,
                f"{t.category} card {t.id} lease expired (holder {holder}); "
                "never auto-reassigned, human decides next holder",
                resolver)
            self._event(t, actor, verb, a.id,
                        f"{t.category} lease expired -> blocked + {qid} "
                        f"-> {resolver} (not returned to pool)")
            return qid
        self._event(t, actor, verb, a.id, f"holder {holder} lease expired")
        self._reopen(t)
        return None

    # ---------- tasks ----------
    @staticmethod
    def _str_list(value, name):
        """Strict list[str]: a bare string is one bad shape, never an
        iterable of characters; non-str/blank items are refused, not
        coerced (B3: silent mangling)."""
        if value is None:
            return []
        if isinstance(value, (str, bytes, dict)) \
                or not isinstance(value, (list, tuple)):
            raise FleetError(f"{name} must be a list of strings")
        out = []
        for item in value:
            item = clean_surrogates(item)
            if not _visible(item):
                raise FleetError(f"{name} items must be non-blank strings")
            out.append(item)
        return out

    @staticmethod
    def _criteria_list(value, name, key):
        if value is None:
            return []
        if isinstance(value, (str, bytes, dict)) \
                or not isinstance(value, (list, tuple)):
            raise FleetError(f"{name} must be a list of objects")
        out = []
        for c in value:
            if not isinstance(c, dict) \
                    or not isinstance(c.get("text"), str) \
                    or not _visible(clean_surrogates(c["text"])) \
                    or not isinstance(c.get(key), str) \
                    or not _visible(clean_surrogates(c[key])):
                raise FleetError(
                    f"each {name} entry needs text + {key} as non-blank strings")
            out.append({"text": clean_surrogates(c["text"]),
                        key: clean_surrogates(c[key])})
        return out

    @staticmethod
    def _instruction_obj(value):
        if value is None:
            return Instruction()
        if isinstance(value, Instruction):
            instr = value
        elif isinstance(value, dict):
            value = {clean_surrogates(k): v for k, v in value.items()}
            extra = set(value) - {"text", "kind", "source"}
            if extra:
                raise FleetError(f"instruction has unknown fields {sorted(extra)}")
            instr = Instruction(**{k: value[k] for k in
                                   ("text", "kind", "source") if k in value})
        else:
            raise FleetError("instruction must be an object {text, kind, source}")
        for f in ("text", "kind", "source"):
            if not isinstance(getattr(instr, f), str):
                raise FleetError(f"instruction.{f} must be a string")
        return instr

    @staticmethod
    def _validate_six_field(instruction, deliverables, acceptance_criteria, non_goals):
        """Six-field gate at creation: if any field is given, all are
        required and each must be machine-checkable in shape. Returns
        the normalized (instruction, deliverables, criteria, non_goals);
        bad shapes raise FleetError, never TypeError/silent mangling."""
        instruction = Board._instruction_obj(instruction)
        deliverables = Board._str_list(deliverables, "deliverables")
        acceptance_criteria = Board._criteria_list(
            acceptance_criteria, "acceptance_criteria", "check")
        non_goals = Board._criteria_list(non_goals, "non_goals", "judge")
        given = [_visible(instruction.text), bool(deliverables),
                 bool(acceptance_criteria), bool(non_goals)]
        if not any(given):
            return instruction, deliverables, acceptance_criteria, non_goals
        if not all(given):
            raise FleetError("six-field card needs instruction, deliverables, "
                             "acceptance_criteria and non_goals together")
        if instruction.kind not in ("original", "relay"):
            raise FleetError("instruction.kind must be original or relay")
        if not _visible(instruction.source):
            raise FleetError("instruction.source must be non-blank")
        if instruction.kind == "original" and instruction.source not in ("user", "owner"):
            raise FleetError("original instruction must come from the user; "
                             "a member paraphrase is kind=relay with its source")
        if instruction.kind == "relay" and instruction.source in ("user", "owner"):
            raise FleetError("relay instruction must name the member it came from")
        return instruction, deliverables, acceptance_criteria, non_goals

    @staticmethod
    def _six_field_blocker(t):
        """F3 fail-closed: a card carrying any six-field content must
        carry all of it, well-shaped. Stored-shape poisoning that
        decode coerces away (instruction blanked, deliverables /
        criteria dropped to []) leaves a partial card; gates must not
        pass it on the strength of a conclusion bound to evidence that
        no longer exists. A legacy all-empty card returns None."""
        instr = t.instruction
        text = instr.text if isinstance(getattr(instr, "text", None), str) else ""
        kind = instr.kind if isinstance(getattr(instr, "kind", None), str) else ""
        source = instr.source if isinstance(getattr(instr, "source", None), str) else ""
        def str_list_ok(v):
            return isinstance(v, (list, tuple)) and bool(v) and all(
                _visible(x) for x in v)
        def criteria_ok(v, key):
            return isinstance(v, (list, tuple)) and bool(v) and all(
                isinstance(c, dict) and isinstance(c.get("text"), str)
                and _visible(c["text"]) and isinstance(c.get(key), str)
                and _visible(c[key]) for c in v)
        instr_ok = _visible(text) and (
            (kind == "original" and source in (USER_ROLE, OWNER_ROLE))
            or (kind == "relay" and _visible(source)
                and source not in (USER_ROLE, OWNER_ROLE)))
        parts = [instr_ok, str_list_ok(t.deliverables),
                 criteria_ok(t.acceptance_criteria, "check"),
                 criteria_ok(t.non_goals, "judge")]
        present = [_visible(text), bool(t.deliverables),
                   bool(t.acceptance_criteria), bool(t.non_goals)]
        partial = getattr(t, "six_field_partial", False)
        if not any(present):
            # F3r: total wipe. A card that once carried six-field
            # content (six_field_seen, or amendment markers) but now
            # reads all-empty lost its evidence to decode coercion /
            # destruction; a surviving conclusion must not pass gates.
            # A true legacy card (never seen, v1, no change log) keeps
            # current behavior.
            if getattr(t, "six_field_seen", False) \
                    or getattr(t, "change_log", None) \
                    or getattr(t, "instruction_version", 1) > 1:
                return ("six-field card wiped (all six fields empty but "
                        "the card carried six-field content); restore "
                        "the six fields and re-review")
            if partial:
                return ("six-field card incomplete/partial (blank or "
                        "malformed gate-list entry dropped at decode); "
                        "restore the six fields and re-review")
            return None  # legacy card: no six-field content at all
        if all(parts) and not partial:
            return None
        missing = [name for name, ok in zip(
            ("instruction", "deliverables", "acceptance_criteria",
             "non_goals"), parts) if not ok]
        if partial and not missing:
            missing = ["blank/malformed gate-list entry"]
        return ("six-field card incomplete/partial (missing or malformed: "
                + ", ".join(missing)
                + "); restore the six fields and re-review")

    def add_task(self, task_id, title, depends_on=(), parent=None, status=TaskStatus.OPEN,
                 dispatcher=None, reviewer=None, assignee=None, acceptance=(),
                 instruction=None, deliverables=(), acceptance_criteria=(),
                 non_goals=(), priority=0, blocking_release=False,
                 unresolved=(), category="", confirm_category=False) -> Task:
        with self._lock:
            task_id = clean_surrogates(task_id)
            title = clean_surrogates(title)
            if task_id in self.tasks:
                raise FleetError(f"{task_id} exists")
            status = TaskStatus(status)
            assignee = self._norm(assignee) if assignee else None
            reviewer = self._norm(reviewer) if reviewer else None
            if assignee and reviewer and assignee == reviewer:
                raise FleetError(
                    "reviewer may not be the assignee "
                    "(执行者不能自验收: reviewer must differ from assignee)")
            if assignee and status == TaskStatus.OPEN:
                status = TaskStatus.PENDING_HANDOFF
            if status == TaskStatus.PENDING_HANDOFF and not assignee:
                raise FleetError("pending_handoff （待接手） needs a designated assignee")
            if not isinstance(task_id, str) or not task_id.strip() \
                    or not isinstance(title, str) or not title.strip():
                raise FleetError("task_id and title must be non-blank strings")
            if isinstance(priority, bool) or not isinstance(priority, int) \
                    or not -100 <= priority <= 100:
                raise FleetError("priority must be an int in [-100, 100]")
            if not isinstance(blocking_release, bool):
                raise FleetError("blocking_release must be a bool")
            explicit_instruction = instruction is not None
            (instruction, deliverables, acceptance_criteria,
             non_goals) = self._validate_six_field(
                instruction, deliverables, acceptance_criteria, non_goals)
            category = (category or "").strip().lower() if isinstance(category, str) else category
            if category not in TASK_CATEGORIES:
                raise FleetError(f"category must be one of {TASK_CATEGORIES}, not {category!r}")
            if not category and not confirm_category:
                hit = self.category_keyword_hit(
                    title, instruction.text,
                    [str(x) for x in deliverables]
                    + [str(c) for c in acceptance_criteria]
                    + [str(x) for x in non_goals]
                    + [str(x) for x in unresolved])
                if hit:
                    raise FleetError(
                        f"category confirmation required: card text hits "
                        f"{hit[0]} keyword {hit[1]!r}; mark category={hit[0]!r} "
                        "or pass confirm_category=True to confirm ordinary")
            if explicit_instruction and not _visible(instruction.text):
                # Whitespace-only instruction is a bad shape, not a
                # legacy card (B3).
                raise FleetError("instruction.text must be non-blank")
            t = Task(task_id, title, self._str_list(depends_on, "depends_on"),
                     status=status, parent=parent,
                     dispatcher=self._norm(dispatcher) if dispatcher else None,
                     reviewer=reviewer,
                     assignee=assignee, instruction=instruction,
                     deliverables=deliverables,
                     acceptance_criteria=acceptance_criteria,
                     non_goals=non_goals,
                     priority=priority, blocking_release=blocking_release,
                     unresolved=self._str_list(unresolved, "unresolved"),
                     six_field_seen=_visible(instruction.text),
                     category=category,
                     handoff_at=self.clock() if status == TaskStatus.PENDING_HANDOFF else None,
                     handoff_from=self._norm(dispatcher) if status == TaskStatus.PENDING_HANDOFF and dispatcher else None)
            if acceptance:
                t.snapshot.acceptance = self._str_list(acceptance, "acceptance")
            self.tasks[task_id] = t
            return t

    def set_category(self, task_id, role, category) -> Task:
        """N4: creator marks at creation; the lead （总协调） or the
        dispatcher/user may re-mark. Every change lands as an event
        (ledger). The mark decides expiry/reassign behaviour only; it
        is not R-01 consent."""
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            category = (category or "").strip().lower() if isinstance(category, str) else category
            if category not in TASK_CATEGORIES:
                raise FleetError(f"category must be one of {TASK_CATEGORIES}, not {category!r}")
            if role not in {self._norm(t.dispatcher), LEAD_ROLE, USER_ROLE, OWNER_ROLE}:
                raise FleetError(
                    f"only the dispatcher ({t.dispatcher}), lead or user "
                    f"may re-mark {task_id}; {role} may not")
            if t.category and not category:
                active = bool(t.current_attempt) or \
                    t.status == TaskStatus.PENDING_HANDOFF or \
                    (t.snapshot.blocker in self.questions
                     and not self.questions[t.snapshot.blocker].resolution)
                if active and role not in (LEAD_ROLE, USER_ROLE, OWNER_ROLE):
                    raise FleetError(
                        "cannot downgrade category while attempt/handoff/"
                        "system question is active; lead/user only")
                if active:
                    raise FleetError(
                        "cannot downgrade category while attempt/handoff/"
                        "system question is active")
            old = t.category
            t.category = category
            self._event(t, role, "category", t.id, f"{old or 'ordinary'} -> {category or 'ordinary'}")
            return t

    def stocktake_categories(self, actor="sweeper") -> dict:
        """N4 存量处置: one-shot scan of cards the old sweep already
        returned to the pool (open, last attempt expired). Freeze
        claim on the whole batch first, then identify payment/R-01 by
        mark or keyword and move those to blocked + Q; the rest
        unfreeze. The disposition list lands as events (ledger)."""
        with self._lock:
            batch = [t for t in self.tasks.values()
                     if t.status == TaskStatus.OPEN and t.attempts
                     and t.attempts[-1].status == AttemptStatus.EXPIRED]
            for t in batch:
                t.claim_frozen = True
            moved, kept = [], []
            for t in batch:
                cat = t.category
                if not cat:
                    hit = self.category_keyword_hit(t.title, t.instruction.text)
                    cat = hit[0] if hit else ""
                if cat in ("payment", "r01"):
                    t.category = cat
                    resolver = LEAD_ROLE if cat == "payment" else USER_ROLE
                    qid = self._block_with_question(
                        t, actor, t.attempts[-1].id,
                        f"stocktake: {cat} card {t.id} was returned to the "
                        "pool by the old sweep; human decides next holder",
                        resolver)
                    t.claim_frozen = False
                    self._event(t, actor, "stocktake", t.id,
                                f"{cat} -> blocked + {qid} -> {resolver}")
                    moved.append({"task_id": t.id, "category": cat, "question": qid})
                else:
                    t.claim_frozen = False
                    kept.append(t.id)
            return {"moved": moved, "kept_open": kept}

    def claimable(self):
        with self._lock:
            return sorted(
                (t for t in self.tasks.values()
                 if t.status == TaskStatus.OPEN and not t.unresolved
                 and not self._unresolved_blocker(t)
                 and all(self._dep_done(d) for d in t.depends_on)),
                key=lambda t: (-t.priority, t.id))

    def _release_blocker(self, t):
        """堵版: an unfinished blocking-release card of higher priority
        blocks claiming lower-priority cards (coordinator dispatches by
        堵版, not pure first-come)."""
        for o in self.tasks.values():
            if o.id != t.id and o.blocking_release and o.priority > t.priority \
                    and o.status not in (TaskStatus.DONE, TaskStatus.VOID):
                return o
        return None

    # ---------- 2. claim + lease ----------
    def claim(self, task_id, role, lease: Optional[timedelta] = None,
              expected_version: Optional[int] = None, restatement="",
              instruction_version: Optional[int] = None) -> str:
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            if expected_version is not None and t.version != expected_version:
                raise FleetError(f"{task_id} changed since read; someone claimed first, back off")
            if t.claim_frozen:
                raise FleetError(f"{task_id} claim frozen (stocktake in progress); retry shortly")
            pending_q = self._unresolved_blocker(t)
            if pending_q:
                raise FleetError(
                    f"{task_id} has unresolved question {pending_q}; "
                    "claim refused until it is resolved")
            if role in t.reassigned_from:
                raise FleetError(
                    f"{role} was reassigned away from {task_id} after the ACK "
                    "ladder; claim refused (409), snapshot kept for audit")
            if t.status == TaskStatus.PENDING_HANDOFF:
                # G-20: a 待接手 card is claimed (ACK) only by its designated
                # next holder; anyone else gets a conflict, not the card.
                if role != t.assignee:
                    raise FleetError(
                        f"{task_id} is pending_handoff （待接手） for {t.assignee}; "
                        f"{role} may not claim it")
            elif t.status != TaskStatus.OPEN:
                raise FleetError(
                    f"{task_id} is {t.status.value} ({TASK_STATUS_LABELS[t.status]}), "
                    f"already claimed by {t.holder}" if t.holder else
                    f"{task_id} is {t.status.value} ({TASK_STATUS_LABELS[t.status]}), not open （待领）")
            missing = [d for d in t.depends_on if not self._dep_done(d)]
            if missing:
                raise FleetError(f"{task_id} has unfinished deps {missing}")
            if t.unresolved:
                raise FleetError(f"{task_id} has unresolved items {t.unresolved}; "
                                 "resolve or give a default before claiming")
            blocker = self._release_blocker(t)
            if blocker is not None:
                raise FleetError(f"{task_id} blocked by 堵版 card {blocker.id} "
                                 f"(priority {blocker.priority} > {t.priority})")
            if instruction_version is not None \
                    and instruction_version != t.instruction_version:
                raise FleetError(f"{task_id} instruction is v{t.instruction_version}, "
                                 f"claimer read v{instruction_version}; re-read the card")
            lease = LEASE_DEFAULT if lease is None else lease
            if lease <= timedelta(0):
                raise FleetError("lease must be positive")
            if lease > LEASE_MAX:
                raise FleetError("lease longer than 4h")
            aid = f"{t.id}#{len(t.attempts) + 1}"   # attempt numbers only grow
            now = self.clock()
            t.attempts.append(Attempt(aid, role, now))
            t.status, t.holder, t.current_attempt = TaskStatus.CLAIMED, role, aid
            t.assignee = None
            t.handoff_at, t.handoff_from, t.ack_stage = None, None, 0
            t.claimed_instruction_version = t.instruction_version
            t.restatement = restatement or ""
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
            role = self._norm(role)
            status = AgentStatus(status)
            if status == AgentStatus.LOST:
                raise FleetError("'lost' can only be set by others (sweep)")
            lease = None
            if attempt_id:
                t = self._require_current(attempt_id, role)
                if t.lease_expires and self.clock() > t.lease_expires:
                    raise FleetError(f"lease on {attempt_id} already expired; re-read the board")
                # Only WORKING / BLOCKED heartbeats renew the lease; IDLE / DONE do not.
                if status in (AgentStatus.WORKING, AgentStatus.BLOCKED):
                    t.lease_expires = self.clock() + (t.lease_length or LEASE_DEFAULT)
                    lease = t.lease_expires
                else:
                    lease = t.lease_expires
                if t.status == TaskStatus.CLAIMED and status == AgentStatus.WORKING:
                    t.status = TaskStatus.IN_PROGRESS
                if status == AgentStatus.BLOCKED:
                    t.status = TaskStatus.BLOCKED
                t.version += 1
            elif status in (AgentStatus.WORKING, AgentStatus.BLOCKED):
                raise FleetError("working/blocked heartbeats must carry an attempt id")
            hb = Heartbeat(role, status, attempt_id, self.clock(), lease, progress)
            self.status_table[role] = hb
            return hb

    def overdue_heartbeats(self):
        """Lease holders past the 30-min heartbeat gap (warning; not lost until lease expiry)."""
        with self._lock:
            now = self.clock()
            return [r for r, hb in self.status_table.items()
                    if hb.status in (AgentStatus.WORKING, AgentStatus.BLOCKED)
                    and hb.at is not None
                    and now - hb.at > HEARTBEAT_MAX_GAP]

    def _ack_ladder(self, t, actor, now, out):
        """N3 ACK ladder for one pending_handoff card. Stages are
        monotonic and each fires once (idempotent under repeat sweep):
        10m remind, 20m heartbeat check (online: urge; lost/absent:
        pre-reassign), 30m reassign down the roster chain. Payment /
        R-01 cards are never auto-reassigned: blocked + Q instead.
        Chain end: Q to the lead, card stays pending_handoff."""
        if t.handoff_at is None:
            t.handoff_at = now  # legacy card: ladder clock starts now
            return
        elapsed = now - t.handoff_at
        if elapsed >= HANDOFF_REMIND_AFTER and t.ack_stage < 1:
            t.ack_stage = 1
            self._event(t, actor, "handoff_remind", t.id,
                        f"no ACK from {t.assignee} after 10m; reminded")
            out["reminded"].append(t.id)
        if elapsed >= HANDOFF_CHECK_AFTER and t.ack_stage < 2:
            t.ack_stage = 2
            hb = self.status_table.get(t.assignee) if t.assignee else None
            online = bool(hb and hb.at is not None
                          and now - hb.at <= HEARTBEAT_MAX_GAP
                          and hb.status != AgentStatus.LOST)
            self._event(t, actor, "handoff_check", t.id,
                        f"{t.assignee} {'online, urged' if online else 'lost/absent, pre-reassign'} after 20m")
            out["checked"].append(t.id)
        if elapsed >= HANDOFF_REASSIGN_AFTER and t.ack_stage < 3:
            t.ack_stage = 3
            if t.category in ("payment", "r01"):
                resolver = LEAD_ROLE if t.category == "payment" else USER_ROLE
                qid = self._block_with_question(
                    t, actor, t.attempts[-1].id if t.attempts else f"{t.id}#0",
                    f"{t.category} card {t.id} handoff to {t.assignee} "
                    "unACKed 30m; never auto-reassigned, human decides",
                    resolver)
                self._event(t, actor, "handoff_reassign", t.id,
                            f"{t.category} -> blocked + {qid} -> {resolver}")
                out["blocked"].append(t.id)
                return
            nxt = None
            chain = self.roster
            start = chain.index(t.assignee) + 1 if t.assignee in chain else 0
            for cand in chain[start:] + chain[:start]:
                if cand == t.assignee or cand in t.reassigned_from:
                    continue
                hb = self.status_table.get(cand)
                if hb and hb.status == AgentStatus.LOST:
                    continue
                nxt = cand
                break
            if nxt is None:
                qid = self._block_with_question(
                    t, actor, t.attempts[-1].id if t.attempts else f"{t.id}#0",
                    f"handoff chain exhausted for {t.id} "
                    f"(last assignee {t.assignee}); lead decides",
                    LEAD_ROLE)
                self._event(t, actor, "handoff_reassign", t.id,
                            f"chain exhausted -> blocked + {qid} -> {LEAD_ROLE}")
                out["blocked"].append(t.id)
                return
            old = t.assignee
            t.reassigned_from.append(old)
            t.assignee, t.handoff_from = nxt, old
            t.handoff_at, t.ack_stage = now, 0
            self._event(t, actor, "handoff_reassign", t.id,
                        f"{old} no ACK 30m -> {nxt} (roster chain); "
                        f"{old} claim now refused")
            out["reassigned"].append((t.id, old, nxt))

    def sweep(self, actor="sweeper") -> dict:
        """Lazy check run by any agent on wake (or a no-AI scheduled
        script). Order is fixed (N3): (1) ACK ladder exclusively owns
        pending_handoff cards (no lease, never the expiry path);
        (2) lease expiry for the rest (N4 branch inside); (3) due
        question defaults (N1) and irreversible expiry escalation."""
        with self._lock:
            now = self.clock()
            out = {"lost": [], "defaulted": [], "reminded": [],
                   "checked": [], "reassigned": [], "blocked": [],
                   "escalated_questions": []}
            for t in list(self.tasks.values()):
                if t.status == TaskStatus.PENDING_HANDOFF:
                    self._ack_ladder(t, actor, now, out)
            for t in list(self.tasks.values()):
                if t.status == TaskStatus.PENDING_HANDOFF:
                    continue
                if t.current_attempt and t.lease_expires and now > t.lease_expires:
                    out["lost"].append((t.holder, t.current_attempt))
                    qid = self._expire_attempt(t, actor, "mark_lost_and_return")
                    if qid:
                        out["blocked"].append(t.id)
            for q in list(self.questions.values()):
                if q.resolution:
                    continue
                if (q.reversible and q.default_option
                        and q.default_at and now >= q.default_at):
                    self.resolve_question(q.id, q.default_option, actor, _default=True)
                    out["defaulted"].append(q.id)
                elif (not q.reversible and q.expires_at
                        and now >= q.expires_at and not q.escalated):
                    # N1: irreversible questions never default-execute;
                    # expiry only escalates (once) and keeps blocking.
                    q.escalated = True
                    task_id = q.attempt_id.partition("#")[0]
                    origin = self.tasks.get(task_id)
                    if origin is not None:
                        self._event(origin, actor, "question_escalate", q.id,
                                    f"irreversible {q.id} expired unresolved; "
                                    f"escalated to {q.resolver}, still blocking")
                    out["escalated_questions"].append(q.id)
            return out

    # ---------- delivery / review ----------
    def deliver(self, attempt_id, role, output_ref, head="") -> bool:
        """True: task moved to review. False: stale attempt, kept as reference only.
        B1: a wrong-role delivery on the live, current attempt is rejected,
        not marked stale; only attempts that are no longer current take the
        stale path, and an already-expired attempt keeps its EXPIRED status."""
        attempt_id = clean_surrogates(attempt_id)
        output_ref = clean_surrogates(output_ref)
        head = clean_surrogates(head)
        with self._lock:
            role = self._norm(role)
            t, a = self._attempt(attempt_id)
            if t.current_attempt == attempt_id and a.status == AttemptStatus.ACTIVE:
                if t.holder != role:
                    raise FleetError(f"{role} does not hold {t.id}; only the holder may deliver {attempt_id}")
            else:
                if a.status != AttemptStatus.EXPIRED:
                    a.status = AttemptStatus.STALE_DELIVERY
                t.reference_outputs.append(f"{attempt_id}: {output_ref}")
                self._event(t, role, "deliver", attempt_id, "stale: reference only")
                return False
            if t.unresolved:
                raise FleetError(f"{t.id} has unresolved items {t.unresolved}; "
                                 "cannot deliver until resolved")
            blocker = self._unresolved_blocker(t)
            if blocker:
                # B5-R2: an unresolved origin Q (esp. irreversible)
                # blocks delivery too, not only reopen/claim.
                raise FleetError(f"{t.id} has unresolved question {blocker}; "
                                 "cannot deliver until resolved")
            if t.claimed_instruction_version is not None \
                    and t.claimed_instruction_version != t.instruction_version:
                raise FleetError(f"{t.id} instruction changed to v{t.instruction_version} "
                                 f"since claim (v{t.claimed_instruction_version}); "
                                 "re-read and re-claim before delivering")
            a.status, a.ended_at = AttemptStatus.DELIVERED, self.clock()
            t.conclusion = Conclusion(t.instruction_version, head or output_ref,
                                      "delivered", role)
            t.status, t.lease_expires = TaskStatus.IN_REVIEW, None
            t.reference_outputs.append(f"{attempt_id}: {output_ref}")
            self._event(t, role, "deliver", attempt_id, output_ref)
            self._set_status(role, AgentStatus.DONE, attempt_id, None, "delivered")
            return True

    def review(self, task_id, reviewer, accept: bool, note="", head=None,
               instruction_version=None, actor=None) -> None:
        with self._lock:
            head = clean_surrogates(head)
            t = self._task(task_id)
            if t.status != TaskStatus.IN_REVIEW:
                raise FleetError(f"{task_id} is not in review")
            reviewer = self._norm(reviewer)
            # Executor of record: current attempt + last attempt roles.
            # Holder can diverge (legacy/imported rows: holder None or
            # another agent while executor delivered), so self-accept
            # checks must compare against the attempt roles, not only
            # t.holder (wuse #433 B2).
            executor_roles = {self._norm(a.role) for a in t.attempts
                              if a.id == t.current_attempt} \
                | ({self._norm(t.attempts[-1].role)} if t.attempts else set())
            executor_roles.discard(None)
            if reviewer == t.holder or reviewer in executor_roles:
                raise FleetError("executor may not accept own task （执行者不能自己标完成）")
            if reviewer == LEAD_ROLE:
                # Complete deadlock (cw-wk21tf): dispatcher == holder and
                # reviewer unavailable leaves the configured lead (mapped
                # server-side only, fleet.review) unable to accept a
                # delivered card. Lead non-holder may review with a note;
                # lead == holder is self-acceptance and refused.
                if self._norm(actor) == t.holder \
                        or self._norm(actor) in executor_roles:
                    raise FleetError(
                        "executor may not accept own task; lead holder included")
                if self._norm(actor) in {self._norm(t.dispatcher),
                                         self._norm(t.reviewer)}:
                    pass  # original dispatcher/reviewer path, note optional
                elif not (note or "").strip():
                    raise FleetError("lead review requires a note")
                else:
                    note = (f"actor={self._norm(actor) or LEAD_ROLE} "
                            f"role={LEAD_ROLE} note={note.strip()}")
            elif not self._can_close(t, reviewer):
                raise FleetError(
                    f"only the dispatcher ({t.dispatcher}) or reviewer ({t.reviewer}) "
                    f"may complete {task_id}; {reviewer} may not")
            if accept and t.unresolved:
                raise FleetError(f"{task_id} has unresolved items {t.unresolved}; "
                                 "cannot accept")
            if accept:
                blocker = self._unresolved_blocker(t)
                if blocker:
                    # B5-R2: legacy IN_REVIEW rows raised before the
                    # deliver guard still cannot be accepted while
                    # an origin Q is unresolved. return_for_changes
                    # stays allowed and lands BLOCKED via _reopen.
                    raise FleetError(
                        f"{task_id} has unresolved question {blocker}; "
                        "cannot accept until resolved")
            if accept:
                partial = self._six_field_blocker(t)
                if partial:
                    raise FleetError(f"{task_id} {partial}; cannot accept")
            if accept and t.conclusion is not None:
                c = t.conclusion
                if c.stale or c.instruction_version != t.instruction_version:
                    raise FleetError(f"{task_id} conclusion is stale (bound to instruction "
                                     f"v{c.instruction_version}, card is v{t.instruction_version}); "
                                     "re-review against the current instruction")
                if head is not None and c.head != head:
                    raise FleetError(f"{task_id} conclusion bound to head {c.head}, "
                                     f"not {head}; re-review the new head")
                if instruction_version is not None \
                        and instruction_version != t.instruction_version:
                    raise FleetError(f"{task_id} instruction is v{t.instruction_version}, "
                                     f"reviewer read v{instruction_version}")
            ref = t.current_attempt or t.id
            if accept:
                if t.conclusion is not None:
                    t.conclusion.verdict, t.conclusion.by = "accepted", reviewer
                t.status = TaskStatus.DONE
                self._event(t, reviewer, "accept_done", ref, note)
            else:
                if t.conclusion is not None:
                    t.conclusion.verdict, t.conclusion.by = "returned", reviewer
                self._event(t, reviewer, "return_for_changes", ref, note)
                self._reopen(t)

    # ---------- six-field amendment / merge gate ----------
    def amend_instruction(self, task_id, role, change, impact, instruction=None,
                          deliverables=None, acceptance_criteria=None,
                          non_goals=None, unresolved=None,
                          principal_kind=None) -> Task:
        """Instruction change: appended to change_log with impact scope,
        instruction_version bumps, prior conclusion goes stale.

        Guard (B2/F1): only the dispatcher, the reviewer, or the
        tenant/owner principal may amend; the current holder (executor)
        never may, so it cannot clear its own unresolved items or
        rewrite the criteria it is judged by. Owner authority comes
        from the principal kind, not the role string: an agent
        principal (principal_kind="agent") named "user"/"owner" is
        just an agent. principal_kind=None keeps the direct-Board
        convention that role user/owner is the owner principal (the
        Hub wiring always passes the auth kind). DONE/VOID cards are
        terminal. Only the owner principal may set kind=original — an
        agent amendment naming the owner's words is a relay."""
        with self._lock:
            change = clean_surrogates(change)
            impact = clean_surrogates(impact)
            t = self._task(task_id)
            role = self._norm(role)
            if t.status in (TaskStatus.DONE, TaskStatus.VOID):
                raise FleetError(
                    f"{task_id} is {t.status.value}; terminal cards cannot be amended")
            if role == t.holder and role is not None:
                raise FleetError(
                    f"{role} holds {task_id}; the executor may not amend its own card")
            is_owner = role in (USER_ROLE, OWNER_ROLE) \
                and principal_kind != "agent"
            allowed = {self._norm(t.dispatcher), self._norm(t.reviewer)} - {None}
            # An agent principal may still amend as dispatcher/reviewer
            # under its own id, but a principal-token id never matches
            # a dispatcher/reviewer recorded for the owner principal.
            if principal_kind == "agent" and role in (USER_ROLE, OWNER_ROLE):
                allowed -= {USER_ROLE, OWNER_ROLE}
            if not is_owner and role not in allowed:
                raise FleetError(
                    f"only the dispatcher ({t.dispatcher}), reviewer ({t.reviewer}) "
                    f"or the owner may amend {task_id}; {role} may not")
            if not isinstance(change, str) or not change.strip() \
                    or not isinstance(impact, str) or not impact.strip():
                raise FleetError("amendment needs change + impact （影响范围）")
            new_instr = t.instruction
            if instruction is not None:
                new_instr = self._instruction_obj(instruction)
                if not _visible(new_instr.text):
                    raise FleetError("amended instruction text must be non-blank")
                if new_instr.kind == "original" and not is_owner:
                    raise FleetError(
                        "only the owner may set an original instruction; "
                        "an agent amendment is kind=relay with its source")
            (new_instr, new_deliverables, new_criteria,
             new_non_goals) = self._validate_six_field(
                new_instr,
                t.deliverables if deliverables is None else deliverables,
                t.acceptance_criteria if acceptance_criteria is None else acceptance_criteria,
                t.non_goals if non_goals is None else non_goals)
            new_unresolved = (t.unresolved if unresolved is None
                              else self._str_list(unresolved, "unresolved"))
            if not t.category:
                hit = self.category_keyword_hit(
                    t.title, new_instr.text,
                    [str(x) for x in new_deliverables]
                    + [str(c) for c in new_criteria]
                    + [str(x) for x in new_non_goals]
                    + [str(x) for x in new_unresolved]
                    + [change, impact])
                if hit:
                    raise FleetError(
                        f"category confirmation required: amended text hits "
                        f"{hit[0]} keyword {hit[1]!r}; mark category first")
            if _visible(new_instr.text):
                t.six_field_seen = True
            t.instruction = new_instr
            t.deliverables = new_deliverables
            t.acceptance_criteria = new_criteria
            t.non_goals = new_non_goals
            t.unresolved = new_unresolved
            t.instruction_version += 1
            if t.conclusion is not None:
                t.conclusion.stale = True
            t.change_log.append({
                "at": self.clock().isoformat(timespec="minutes"),
                "by": self._norm(role), "change": change, "impact": impact,
                "instruction_version": t.instruction_version})
            self._event(t, role, "escalate", t.id,
                        f"instruction amended to v{t.instruction_version}: {change}")
            return t

    def merge_gate(self, task_id, head, instruction_version=None) -> dict:
        """Machine gate before merge: the card must be DONE with an
        accepted conclusion binding the exact head + current
        instruction version, no unresolved items. Delivered-but-not-
        accepted and returned-for-changes are never ok (B1)."""
        head = clean_surrogates(head)
        with self._lock:
            t = self._task(task_id)
            blockers = []
            if t.status != TaskStatus.DONE:
                blockers.append(
                    f"status is {t.status.value}, not done (not accepted)")
            if t.unresolved:
                blockers.append(f"unresolved: {t.unresolved}")
            blocker = self._unresolved_blocker(t)
            if blocker:
                # B5-R2: merge gate never ok while an origin Q is
                # unresolved, even on a legacy DONE/accepted row.
                blockers.append(f"unresolved question: {blocker}")
            partial = self._six_field_blocker(t)
            if partial:
                blockers.append(partial)
            c = t.conclusion
            if c is None:
                blockers.append("no conclusion bound yet (deliver first)")
            else:
                if c.verdict != "accepted":
                    blockers.append(
                        f"conclusion verdict is {c.verdict or 'none'}, not accepted")
                if c.stale:
                    blockers.append("conclusion stale after instruction amendment")
                if c.instruction_version != t.instruction_version:
                    blockers.append(f"conclusion bound to instruction "
                                    f"v{c.instruction_version}, card v{t.instruction_version}")
                if c.head != head:
                    blockers.append(f"conclusion bound to head {c.head}, merge head {head}")
            if instruction_version is not None \
                    and instruction_version != t.instruction_version:
                blockers.append(f"merge instruction v{instruction_version}, "
                                f"card v{t.instruction_version}")
            return {"task_id": t.id, "ok": not blockers, "blockers": blockers,
                    "instruction_version": t.instruction_version,
                    "conclusion_head": c.head if c else None}

    # ---------- handoff / suspend / void / generic transition ----------
    def handoff(self, task_id, role, to, snapshot_fields=None, note="") -> Task:
        """Hand the card to a designated next holder: status becomes
        pending_handoff （待接手）, only `to` may claim (ACK) it. The handoff
        snapshot （目标/验收标准/已完成/卡点/下一步） must be on the card:
        goal, acceptance and next_steps are required after merging any
        fields passed here. The current attempt is released, kept in the
        attempt record; the lease ends."""
        with self._lock:
            role, to = self._norm(role), self._norm(to)
            if not to:
                raise FleetError("handoff needs a designated next holder")
            t = self._task(task_id)
            self.check_transition(t, TaskStatus.PENDING_HANDOFF)
            if t.holder is not None and role not in {t.holder, self._norm(t.dispatcher)}:
                raise FleetError(f"only the holder ({t.holder}) or dispatcher may hand off {task_id}")
            if t.holder is None and t.dispatcher is not None and role != self._norm(t.dispatcher):
                raise FleetError(f"only the dispatcher ({t.dispatcher}) may assign {task_id}")
            if snapshot_fields:
                fields = {k: v for k, v in snapshot_fields.items() if v is not None}
                if fields:
                    if t.current_attempt and t.holder == role:
                        self.update_snapshot(t.current_attempt, role, **fields)
                    else:
                        allowed = {f.name for f in dc_fields(Snapshot)} - {
                            "updated_at", "updated_by", "attempt_id"}
                        for k, v in fields.items():
                            if k not in allowed:
                                raise FleetError(f"unknown snapshot field {k}")
                            setattr(t.snapshot, k, v)
                        t.snapshot.updated_at = self.clock()
                        t.snapshot.updated_by = role
            s = t.snapshot
            missing = [name for name, val in
                       (("goal （目标）", s.goal), ("acceptance （验收标准）", s.acceptance),
                        ("next_steps （下一步）", s.next_steps)) if not val]
            if missing:
                raise FleetError("handoff snapshot incomplete, missing: " + ", ".join(missing))
            if t.current_attempt:
                _, a = self._attempt(t.current_attempt)
                if a.status == AttemptStatus.ACTIVE:
                    a.status, a.ended_at = AttemptStatus.RELEASED, self.clock()
                    a.note = note or f"handoff to {to}"
            if to in t.reassigned_from:
                t.reassigned_from.remove(to)
            t.status, t.assignee = TaskStatus.PENDING_HANDOFF, to
            t.holder, t.current_attempt, t.lease_expires = None, None, None
            t.handoff_at, t.handoff_from, t.ack_stage = self.clock(), role, 0
            self._event(t, role, "handoff", t.id, f"-> {to}" + (f": {note}" if note else ""))
            self._set_status(role, AgentStatus.IDLE)
            return t

    def _end_attempt(self, t, status, note=""):
        if t.current_attempt:
            _, a = self._attempt(t.current_attempt)
            if a.status == AttemptStatus.ACTIVE:
                a.status, a.ended_at, a.note = status, self.clock(), note or a.note

    def suspend(self, task_id, role, reason="") -> Task:
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            self.check_transition(t, TaskStatus.SUSPENDED)
            if role not in {t.holder, self._norm(t.dispatcher), self._norm(t.reviewer)} \
                    and not (t.dispatcher is None and t.reviewer is None):
                raise FleetError(f"only holder/dispatcher/reviewer may suspend {task_id}")
            self._end_attempt(t, AttemptStatus.RELEASED, reason or "suspended")
            t.status, t.holder, t.current_attempt, t.lease_expires = \
                TaskStatus.SUSPENDED, None, None, None
            t.assignee = None
            self._event(t, role, "suspend", t.id, reason)
            return t

    def resume(self, task_id, role) -> Task:
        """挂起 -> 待领 (attempt record and snapshot kept)."""
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            if t.status != TaskStatus.SUSPENDED:
                self.check_transition(t, TaskStatus.OPEN)  # raises with the table
                raise FleetError(f"{task_id} is {t.status.value}, not suspended （挂起）")
            # S-F3: mirror suspend's guard; an unrelated agent must not
            # resurrect a dispatcher-suspended card.
            if role not in {self._norm(t.dispatcher), self._norm(t.reviewer)} \
                    and not (t.dispatcher is None and t.reviewer is None):
                raise FleetError(f"only dispatcher/reviewer may resume {task_id}")
            blocker = self._unresolved_blocker(t)
            if blocker:
                t.status = TaskStatus.BLOCKED
                t.snapshot.blocker = blocker
            else:
                t.status = TaskStatus.OPEN
            self._event(t, role, "resume", t.id)
            return t

    def void(self, task_id, role, reason="", actor=None) -> Task:
        """Void allowlist: TASK_TRANSITIONS states that may move to VOID
        (open/pending_handoff/claimed/in_progress/blocked/in_review/
        suspended). DONE/VOID are terminal and refused, not idempotent.
        Dispatcher/reviewer keep the original path. LEAD_ROLE (mapped
        server-side only, fleet.transition) may void a card it does not
        hold -- the dispatcher == holder + reviewer unavailable
        deadlock -- with a required reason; the event records
        actor/role/reason/prev_state. The holder never voids its own
        card, lead included."""
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            self.check_transition(t, TaskStatus.VOID)
            prev_state = t.status.value
            if role == LEAD_ROLE:
                if t.holder is not None and self._norm(actor) == t.holder:
                    raise FleetError(
                        "executor may not void own task; lead holder included")
                if not (reason or "").strip():
                    raise FleetError("lead void requires a reason")
                detail = (f"actor={self._norm(actor) or LEAD_ROLE} role={LEAD_ROLE} "
                          f"prev_state={prev_state} reason={reason.strip()}")
            else:
                if not self._can_close(t, role) and role != t.holder:
                    raise FleetError(f"only dispatcher/reviewer may void {task_id}")
                if role == t.holder and (t.dispatcher or t.reviewer):
                    raise FleetError("executor may not void own task; dispatcher/reviewer decides")
                detail = reason
            self._end_attempt(t, AttemptStatus.RELEASED, reason or "void")
            t.status, t.holder, t.current_attempt, t.lease_expires = \
                TaskStatus.VOID, None, None, None
            t.assignee = None
            self._event(t, role, "void", t.id, detail)
            return t

    def transition(self, task_id, target, role, reason="") -> Task:
        """Generic validated move for the states that have no dedicated
        verb endpoint. Claim/deliver/complete keep their own guards and
        are refused here so nobody bypasses them."""
        with self._lock:
            target = TaskStatus(target)
            t = self._task(task_id)
            self.check_transition(t, target)
            if target == TaskStatus.SUSPENDED:
                return self.suspend(task_id, role, reason)
            if target == TaskStatus.VOID:
                return self.void(task_id, role, reason)
            if target == TaskStatus.OPEN and t.status == TaskStatus.SUSPENDED:
                return self.resume(task_id, role)
            if target == TaskStatus.OPEN and t.status == TaskStatus.PENDING_HANDOFF:
                role = self._norm(role)
                if t.dispatcher is not None and role != self._norm(t.dispatcher):
                    raise FleetError("only the dispatcher may unassign a pending_handoff card")
                blocker = self._unresolved_blocker(t)
                t.assignee = None
                if blocker:
                    t.status = TaskStatus.BLOCKED
                    t.snapshot.blocker = blocker
                    t.handoff_at, t.ack_stage = None, 0
                else:
                    t.status = TaskStatus.OPEN
                self._event(t, role, "release", t.id, reason or "unassigned")
                return t
            raise FleetError(
                f"use the dedicated endpoint for {t.status.value} -> {target.value} "
                "(claim / heartbeat / deliver / complete / handoff)")

    def return_expired(self, task_id, role) -> bool:
        """租约过期退回待领: any agent may return an expired lease (G-36).
        Attempt record and snapshot are kept. True if this call (or an
        earlier sweep) returned it; False/raise if the lease is live."""
        with self._lock:
            role = self._norm(role)
            t = self._task(task_id)
            if t.status == TaskStatus.OPEN and t.attempts and \
                    t.attempts[-1].status == AttemptStatus.EXPIRED:
                return True  # sweep already returned it
            if t.status == TaskStatus.BLOCKED and t.category in ("payment", "r01") \
                    and t.attempts and t.attempts[-1].status == AttemptStatus.EXPIRED:
                return True  # sweep already blocked it + Q (N4)
            if not t.current_attempt or not t.lease_expires:
                raise FleetError(f"{task_id} holds no lease to return")
            if self.clock() <= t.lease_expires:
                raise FleetError(
                    f"lease on {task_id} is live until {t.lease_expires.isoformat()}; "
                    "not returnable yet")
            if t.category not in ("payment", "r01"):
                self.check_transition(t, TaskStatus.OPEN)
            self._expire_attempt(t, role, "return_expired")
            return True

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
            body = self._snapshot_lines(new)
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
            why = clean_surrogates(why)
            t = self._require_current(attempt_id, role)
            m = clean_surrogates(method).strip().lower()
            # Circuit breaker is enforced here, not advisory: a banned
            # method may not be tried again, so it stops counting.
            self.check_method(t.id, m)
            t.method_failures[m] = t.method_failures.get(m, 0) + 1
            n = t.method_failures[m]
            t.snapshot.failed.append(f"[{m}] {why} (#{n})")
            self._trim_snapshot(t.snapshot)
            tripped = n >= BREAKER_SAME_METHOD and m not in t.banned_methods
            if tripped:
                t.banned_methods.append(m)
                t.snapshot.failed[-1] += " - breaker tripped"
                self._trim_snapshot(t.snapshot)
                self._event(t, role, "breaker_switch", attempt_id, f"[{m}] banned")
            t.version += 1
            return {"method_failures": n, "breaker_tripped": tripped, "banned": list(t.banned_methods)}

    def check_method(self, task_id, method) -> None:
        method = clean_surrogates(method)
        if method.strip().lower() in self._task(task_id).banned_methods:
            raise FleetError(f"method [{method}] is banned on {task_id} by circuit breaker; switch route")

    def fail_attempt(self, attempt_id, role, why) -> dict:
        """Whole attempt failed. 3 failed attempts on one task -> blocked + escalate to lead.
        B4: the escalated task gets a Q for the lead and a way back: when
        that Q is resolved the task reopens to OPEN and is claimable again,
        instead of staying BLOCKED forever."""
        with self._lock:
            t = self._require_current(attempt_id, role)
            _, a = self._attempt(attempt_id)
            a.status, a.ended_at, a.note = AttemptStatus.FAILED, self.clock(), why
            failed = sum(1 for x in t.attempts if x.status == AttemptStatus.FAILED)
            self._reopen(t)
            escalated = failed >= BREAKER_TASK_ATTEMPTS
            escalation_question = None
            if escalated:
                t.status = TaskStatus.BLOCKED
                self._q_seq += 1
                escalation_question = f"Q-{self._q_seq:03d}"
                now = self.clock()
                q = Question(escalation_question, attempt_id, role,
                             f"Task {t.id} failed {failed} attempts; what next?",
                             {"retry": "retry with a new route", "abandon": "abandon the task"},
                             "retry", LEAD_ROLE, True, None, None, raised_at=now,
                             expires_at=now + QUESTION_EXPIRES_AFTER)
                self.questions[escalation_question] = q
                self._set_blocker_preserving(t, escalation_question)
                self._trim_snapshot(t.snapshot)
                self._event(t, role, "escalate", attempt_id, f"{failed} failed attempts -> {LEAD_ROLE} ({escalation_question})")
            else:
                self._event(t, role, "release", attempt_id, f"failed: {why}")
            self._set_status(role, AgentStatus.IDLE)
            return {"failed_attempts": failed, "escalated_to": LEAD_ROLE if escalated else None,
                    "escalation_question": escalation_question}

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
                         now + QUESTION_DEFAULT_AFTER if default_option else None,
                         raised_at=now, expires_at=now + QUESTION_EXPIRES_AFTER)
            self.questions[qid] = q
            self._set_blocker_preserving(t, qid)
            self._event(t, role, "block", attempt_id, f"{qid} -> {resolver}")
            sub_id = None
            if blocked_part:
                n = len([x for x in self.tasks if x.startswith(t.id + ".")]) + 1
                sub_id = f"{t.id}.{n}"
                self.add_task(sub_id, blocked_part, depends_on=[qid], parent=t.id,
                              status=TaskStatus.OPEN if hand_off_part else TaskStatus.SUSPENDED,
                              category=t.category,
                              confirm_category=not t.category)
                self._event(t, role, "split", attempt_id,
                            f"{sub_id} {'handed off' if hand_off_part else 'suspended'} on {qid}")
            if release_parent:
                self.release(attempt_id, role, f"whole task blocked on {qid}")
            else:
                # B4: the blocked task and its holder are BLOCKED, not working.
                # The holder keeps the lease and works the unblocked part;
                # it must not also claim a new task (G-06, one task at a time).
                t.status = TaskStatus.BLOCKED
                self._set_status(role, AgentStatus.BLOCKED, attempt_id, t.lease_expires,
                                 f"{qid} raised; continuing unblocked part")
            nxt = [x.id for x in self.claimable() if x.id != t.id] if release_parent else []
            q.switched_to = nxt[0] if (nxt and release_parent) else None
            return {"question": qid, "subtask": sub_id, "next_claimable": nxt}

    def resolve_question(self, qid, option, resolver_role, _default=False):
        with self._lock:
            qid = clean_surrogates(qid)
            option = clean_surrogates(option)
            resolver_role = clean_surrogates(resolver_role)
            q = self.questions.get(qid)
            if q is None:
                raise FleetError(f"unknown question {qid}")
            if q.resolution:
                raise FleetError(f"{qid} already resolved ({q.resolution}); first answer wins")
            if not _default and resolver_role != q.resolver:
                raise FleetError(f"{qid} must be resolved by {q.resolver}")
            if option not in q.options:
                raise FleetError("unknown option")
            q.resolution, q.resolved_by = option, ("default" if _default else resolver_role)
            if _default:
                # N1: default execution is marked and the resolver is
                # notified (event -> ledger + wake routing); a user
                # resolver gets this single result push (G-09), no
                # repeated urging before it.
                q.default_executed = True
            reopened = []
            for t in self.tasks.values():
                if qid in t.depends_on and t.status == TaskStatus.SUSPENDED:
                    t.status = TaskStatus.OPEN
                    reopened.append(t.id)
                    self._event(t, q.resolved_by, "unblock", qid, f"option {option}")
                if t.snapshot.blocker == qid or (
                        q.attempt_id.partition("#")[0] == t.id):
                    t.snapshot.decisions.append(
                        f"{qid} -> {option} (by {q.resolved_by})")
                    others = [x for x in self.questions.values()
                              if x.id != qid and not x.resolution
                              and x.attempt_id.partition("#")[0] == t.id]
                    if option == "abandon" and set(q.options) == {
                            "reassign", "abandon"}:
                        t.status = TaskStatus.VOID
                        t.holder, t.current_attempt = None, None
                        t.lease_expires, t.assignee = None, None
                        t.snapshot.blocker = "none"
                    elif t.snapshot.blocker == qid and not others:
                        if t.status == TaskStatus.BLOCKED:
                            t.status, t.holder, t.current_attempt, t.lease_expires = TaskStatus.OPEN, None, None, None
                            reopened.append(t.id)
                        t.snapshot.blocker = "none"
                    elif others and t.snapshot.blocker == qid:
                        t.snapshot.blocker = others[0].id
                    self._trim_snapshot(t.snapshot)
            # B6: always wake the asker, even when no subtask was split off.
            # The event ref is the Q id, so event_wake_targets routes it to
            # the role that raised the Q.
            task_id, _, _ = q.attempt_id.partition("#")
            origin = self.tasks.get(task_id)
            if origin is not None:
                self._event(origin, q.resolved_by, "unblock", qid, f"option {option}")
                if _default:
                    self._event(origin, q.resolved_by, "question_default", qid,
                                f"按默认执行 {qid} -> {option}; notify resolver {q.resolver}")
            return reopened

    # action cards: hard guard for irreversible / spend / overreach
    def propose_action(self, attempt_id, role, action, kind, impact, if_not_done,
                       rollback, confirmer) -> str:
        with self._lock:
            # B2: only the user may confirm an action card, never the
            # proposer, never another agent. USER_ROLE is defined in
            # constants and is the only acceptable confirmer.
            from .constants import USER_ROLE
            if self._norm(confirmer) != USER_ROLE:
                raise FleetError(f"action card confirmer must be {USER_ROLE!r}, not {confirmer!r}")
            if self._norm(role) == USER_ROLE:
                raise FleetError("the user may not propose an action card for themselves")
            t = self._require_current(attempt_id, role)
            self._a_seq += 1
            cid = f"A-{self._a_seq:03d}"
            self.cards[cid] = ActionCard(cid, attempt_id, role, action, ActionKind(kind), impact,
                                         if_not_done, rollback, confirmer)
            self._event(t, role, "action_card", attempt_id, f"{cid} {ActionKind(kind).value} -> {confirmer}")
            return cid

    def decide_action(self, card_id, who, confirm: bool, reason="") -> None:
        with self._lock:
            from .constants import USER_ROLE
            card_id = clean_surrogates(card_id)
            who = clean_surrogates(who)
            reason = clean_surrogates(reason)
            c = self.cards.get(card_id)
            if c is None:
                raise FleetError(f"unknown action card {card_id}")
            if self._norm(who) != USER_ROLE or self._norm(c.confirmer) != USER_ROLE:
                raise FleetError(f"{card_id} must be decided by {USER_ROLE!r} only")
            if self._norm(who) == self._norm(c.proposed_by):
                raise FleetError(f"{card_id} may not be decided by its proposer")
            if who != c.confirmer:
                raise FleetError(f"{card_id} must be decided by {c.confirmer}")
            if c.status != CardStatus.PENDING:
                raise FleetError(f"{card_id} already {c.status.value}")
            c.status = CardStatus.CONFIRMED if confirm else CardStatus.REJECTED
            c.decided_by, c.decided_at, c.reason = who, self.clock(), reason
            if not confirm and reason:
                t, _ = self._attempt(c.attempt_id)
                t.snapshot.decisions.append(f"{card_id} rejected: {reason} -> switch route")
                self._trim_snapshot(t.snapshot)
            # B6: deciding an action card wakes its proposer, even though
            # no subtask exists. The event ref is the card id, so
            # event_wake_targets routes it to the proposer.
            t, _ = self._attempt(c.attempt_id)
            self._event(t, who, "action_card", card_id,
                        f"{card_id} {'confirmed' if confirm else 'rejected'}")

    def guard_action(self, card_id, action) -> ActionCard:
        """Call right before executing any irreversible/spend/overreach tool.
        Raises unless the exact action's card is confirmed; one use only."""
        with self._lock:
            card_id = clean_surrogates(card_id)
            action = clean_surrogates(action)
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
    # B3: empty sections carry no placeholder lines, so the 20-line cap
    # leaves room for real content instead of ~12 lines of "- -".
    L = [f"## Handoff snapshot (updated {_ts(s.updated_at)} by {s.updated_by or '-'} @ {s.attempt_id or '-'})",
         f"**Goal**: {s.goal or '-'}", "**Acceptance**:"]
    L += [f"- [ ] {x}" for x in s.acceptance]
    L += ["**Done**:"] + [f"- {x}" for x in s.done]
    L += ["**Tried and failed**:"] + [f"- {x}" for x in s.failed]
    L += ["**Decisions**:"] + [f"- {x}" for x in s.decisions]
    L += [f"**Blocker**: {s.blocker}", "**Next**:"]
    L += [f"{i}. {x}" for i, x in enumerate(s.next_steps, 1)]
    if s.cautions:
        L += ["**Cautions**:"] + [f"- {x}" for x in s.cautions]
    return "\n".join(L)


def render_task_card(t: Task) -> str:
    head = [f"Task: {t.id}  Title: {t.title}",
            f"Status: {t.status.value} ({TASK_STATUS_LABELS[t.status]})",
            f"Depends on: {', '.join(t.depends_on) or '-'}", f"Holder: {t.holder or '-'}",
            f"Current attempt: {t.current_attempt or '-'}", f"Lease expires: {_ts(t.lease_expires)}",
            f"Dispatcher: {t.dispatcher or '-'}  Reviewer: {t.reviewer or '-'}  "
            f"Assignee （待接手）: {t.assignee or '-'}",
            "Attempts:"]
    head += [f"  {a.id} {a.role} {_ts(a.started_at)} {a.status.value}" + (f" ({a.note})" if a.note else "")
             for a in t.attempts] or ["  -"]
    if t.banned_methods:
        head.append(f"Banned methods: {', '.join(t.banned_methods)}")
    if t.instruction.text:
        head += [f"Instruction (v{t.instruction_version}, {t.instruction.kind} "
                 f"from {t.instruction.source}): {t.instruction.text}",
                 f"Priority: {t.priority}  Blocking-release （堵版）: {t.blocking_release}",
                 "Deliverables: " + "; ".join(t.deliverables),
                 "Acceptance (check): " + "; ".join(
                     f"{c.get('text')} [{c.get('check')}]" for c in t.acceptance_criteria),
                 "Non-goals (judge): " + "; ".join(
                     f"{n.get('text')} [{n.get('judge')}]" for n in t.non_goals)]
        if t.unresolved:
            head.append("Unresolved: " + "; ".join(t.unresolved))
        if t.conclusion:
            head.append(f"Conclusion: {t.conclusion.verdict} bound to instruction "
                        f"v{t.conclusion.instruction_version} head {t.conclusion.head}"
                        + (" STALE" if t.conclusion.stale else ""))
        head += [f"Change v{c['instruction_version']} by {c['by']}: {c['change']} "
                 f"(impact: {c['impact']})" for c in t.change_log]
    return "\n".join(head + ["", render_snapshot(t.snapshot), "", "## Events (append-only)"]
                     + [e.line() for e in t.events])
