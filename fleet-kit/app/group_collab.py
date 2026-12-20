"""Group-chat collaboration modes + shared context (additive on v0.1).

Four modes, all built from ordinary single-agent tasks (never a
multi-agent task, POST /tasks unchanged):

- ``parallel``  -- every participant is dispatched at once; the run
  closes when all of them are terminal (completed only if all did).
- ``review``    -- executors run in parallel; when all are terminal the
  lead reviewer (never one of the executors, so nobody reviews their
  own work) is dispatched with every executor's outcome and closes
  the run.
- ``relay``     -- A2A chain: only the head is dispatched; each next
  member is dispatched (relayed_from_task_id set) when its predecessor
  completes. A failed/cancelled link fails the run, nothing further
  is dispatched.
- ``commander`` -- assignments are dispatched in parallel; when all
  are terminal the commander (never an assignee) is dispatched with
  every outcome to aggregate and close the run. Every assignment
  must carry a six-field task card + lease bound (review_flow.py);
  the card is created on the fleet board before dispatch, so a
  no-card dispatch is invalid, and a structured high-risk action
  needs R-01 user confirmation bound to its fingerprint.
- ``review_flow`` -- three stages in order: draft -> review ->
  finalize. Finalize is dispatched only after the review task
  completes; a failed/cancelled draft or review fails the run and
  finalize never dispatches (未过评审不得定稿). Reviewer is never
  the drafter and finalizer is never the reviewer.

Progression is reconcile-on-read: GET/advance re-checks step task
states and dispatches whatever became due. No hook into task
completion, so existing routes keep their exact behaviour; every
dispatch is idempotent through a derived client key, so reconciling
twice (or concurrently) never creates a second task for a step.

Shared context: one versioned entry list per chat. ``append``/``clear``
ops carry a client idempotency key (a retry returns the current state
with stored=false and changes nothing) and may carry
``expected_version`` (optimistic lock: a stale writer gets 409 with
the current version instead of silently overwriting). Every accepted
op bumps the version by exactly one and writes a
``group.context.updated`` outbox event in the same transaction.

Access mirrors group chat v0.1: tenant key, or a member agent key;
a non-member agent gets the same 404 as an unknown chat.
"""
import hashlib
import json
import logging
import sqlite3
import threading
import uuid

from app.messaging import clean_surrogates, loads_stored_json
from app import budgets as budget_service
from app import context_fingerprint as fingerprint_service
from app import group_chats as gc
from app import observability as audit
from app import orchestration
from app import review_flow
from app import storage as db

MODES = ("parallel", "review", "relay", "commander", "review_flow")


def _is_context_entry(item):
    # Entries are consumed as e["text"] (len/join); a stored dict
    # without a str text is element poison, filtered at loads.
    return isinstance(item, dict) and isinstance(item.get("text"), str)
GOAL_MAX_LENGTH = 4000
INSTRUCTION_MAX_LENGTH = 2000
CONTEXT_TEXT_MAX_LENGTH = 4000
CONTEXT_MAX_ENTRIES = 100
CONTEXT_MAX_CHARS = 32000
OUTCOME_TEXT_MAX_LENGTH = 4000
TERMINAL = ("completed", "failed", "cancelled")
logger = logging.getLogger("agent_fleet_hub.group_collab")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS group_shared_context (
    chat_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    entries_json TEXT NOT NULL DEFAULT '[]',
    updated_by TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_shared_context_ops (
    chat_id TEXT NOT NULL,
    client_idempotency_key TEXT NOT NULL,
    op TEXT NOT NULL,
    result_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, client_idempotency_key)
);
CREATE TABLE IF NOT EXISTS group_collab_runs (
    run_id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    goal TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    client_idempotency_key TEXT NOT NULL,
    created_by TEXT,
    failure_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (chat_id, client_idempotency_key)
);
CREATE TABLE IF NOT EXISTS group_collab_confirmations (
    fingerprint TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    instance TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_collab_steps (
    run_id TEXT NOT NULL,
    step_index INTEGER NOT NULL,
    role TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    task_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    instruction TEXT,
    dispatch_claimed_at TEXT,
    PRIMARY KEY (run_id, step_index)
);
"""


def _ensure(conn):
    conn.executescript(_SCHEMA)
    # Databases created by the first head lack failure_reason.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(group_collab_runs)")}
    if "failure_reason" not in cols:
        try:
            conn.execute(
                "ALTER TABLE group_collab_runs ADD COLUMN failure_reason TEXT")
        except sqlite3.OperationalError:
            pass  # concurrent reconcile migrated first
    # Dispatch claim stamp (stop/reconcile race fix): a step is claimed
    # pending -> dispatching before its task is created, so a stop
    # landing mid-dispatch can cancel the claim and the finalize CAS
    # then refuses to resurrect the step.
    step_cols = {r[1] for r in conn.execute(
        "PRAGMA table_info(group_collab_steps)")}
    if "dispatch_claimed_at" not in step_cols:
        try:
            conn.execute(
                "ALTER TABLE group_collab_steps "
                "ADD COLUMN dispatch_claimed_at TEXT")
        except sqlite3.OperationalError:
            pass  # concurrent reconcile migrated first


def _chat(tenant_id, chat_id, auth):
    return gc._get_chat_or_404(tenant_id, chat_id, gc._acting_agent_id(auth))


# --- shared context ---------------------------------------------------------

def _context_view(chat_id, row):
    if row is None:
        return {"chat_id": chat_id, "version": 0, "entries": [],
                "updated_by": None, "updated_at": None}
    return {"chat_id": chat_id, "version": row["version"],
            "entries": loads_stored_json(row["entries_json"], [], _is_context_entry),
            "updated_by": row["updated_by"], "updated_at": row["updated_at"]}


def _fingerprint_view(tenant_id, chat_id, view):
    """Additive fingerprint manifest on a context view. Hashes only;
    entry text stays behind the same ACL as the view itself."""
    acl = fingerprint_service.acl_version(
        tenant_id, chat_id, gc._current_member_ids(chat_id))
    fingerprints = {
        e["entry_id"]: fingerprint_service.entry_fingerprint(
            tenant_id, chat_id, acl, e)
        for e in view["entries"]
        if isinstance(e.get("entry_id"), str) and e["entry_id"]}
    view["schema_version"] = fingerprint_service.SCHEMA_VERSION
    view["acl_version"] = acl
    view["fingerprints"] = fingerprints
    view["manifest_fingerprint"] = fingerprint_service.manifest_fingerprint(
        tenant_id, chat_id, acl, view["version"], fingerprints)
    return view


def get_shared_context(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT * FROM group_shared_context WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        conn.commit()
    return _fingerprint_view(
        tenant_id, chat_id, _context_view(chat_id, dict(row) if row else None))


def sync_shared_context(tenant_id, chat_id, known, known_manifest,
                        known_version, known_acl_version, auth):
    """Incremental sync: ACL first (non-member / other tenant get the
    same 404, fingerprint hit or not), then a server-recomputed
    delta. See app/context_fingerprint.py for fallback rules."""
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT * FROM group_shared_context WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        conn.commit()
    view = _context_view(chat_id, dict(row) if row else None)
    # Membership is re-read after the context row so a removal landing
    # during the read changes the ACL version (full resync for the
    # remaining members) instead of blessing a stale cache.
    acl = fingerprint_service.acl_version(
        tenant_id, chat_id, gc._current_member_ids(chat_id))
    return fingerprint_service.sync_delta(
        tenant_id, chat_id, acl, view["version"], view["entries"], known,
        known_manifest=known_manifest, known_version=known_version,
        known_acl_version=known_acl_version)


def apply_context_op(tenant_id, chat_id, op, text, expected_version,
                     client_key, auth):
    """Returns (view, stored). Raises ValueError (400) /
    gc.GroupChatConflict (409: stale expected_version, caps)."""
    chat = _chat(tenant_id, chat_id, auth)
    if op not in ("append", "clear"):
        raise ValueError("op must be 'append' or 'clear'")
    if op == "append":
        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"context text must be 1-{CONTEXT_TEXT_MAX_LENGTH} characters")
        if len(text) > CONTEXT_TEXT_MAX_LENGTH:
            raise ValueError(
                f"context text must be 1-{CONTEXT_TEXT_MAX_LENGTH} characters")
    if expected_version is not None and (
            not isinstance(expected_version, int) or expected_version < 0):
        raise ValueError("expected_version must be a non-negative integer")
    author = gc._acting_agent_id(auth)
    now = db.now_iso()
    with db.connect() as conn:
        _ensure(conn)
        conn.execute("BEGIN IMMEDIATE")
        seen = conn.execute(
            "SELECT result_version FROM group_shared_context_ops "
            "WHERE chat_id = ? AND client_idempotency_key = ?",
            (chat_id, client_key)).fetchone()
        row = conn.execute(
            "SELECT * FROM group_shared_context WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        current = dict(row) if row else None
        if seen is not None:
            conn.rollback()
            return _context_view(chat_id, current), False
        version = current["version"] if current else 0
        if expected_version is not None and expected_version != version:
            conn.rollback()
            raise gc.GroupChatConflict(
                f"shared context version conflict: expected "
                f"{expected_version}, current {version}")
        entries = (loads_stored_json(current["entries_json"], [], _is_context_entry)
                   if current else [])
        if op == "append":
            if len(entries) >= CONTEXT_MAX_ENTRIES:
                conn.rollback()
                raise gc.GroupChatConflict(
                    f"shared context is full ({CONTEXT_MAX_ENTRIES} entries); "
                    "clear it first")
            if sum(len(e["text"]) for e in entries) + len(text) > CONTEXT_MAX_CHARS:
                conn.rollback()
                raise gc.GroupChatConflict(
                    f"shared context exceeds {CONTEXT_MAX_CHARS} characters; "
                    "clear it first")
            entries.append({"entry_id": "ctx-" + str(uuid.uuid4()),
                            "text": text, "author_agent_id": author,
                            "created_at": now})
        else:
            entries = []
        new_version = version + 1
        conn.execute(
            "INSERT INTO group_shared_context "
            "(chat_id, tenant_id, version, entries_json, updated_by, updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET "
            "version = excluded.version, entries_json = excluded.entries_json, "
            "updated_by = excluded.updated_by, updated_at = excluded.updated_at",
            (chat_id, tenant_id, new_version, json.dumps(entries), author, now))
        conn.execute(
            "INSERT INTO group_shared_context_ops "
            "(chat_id, client_idempotency_key, op, result_version, created_at) "
            "VALUES (?,?,?,?,?)",
            (chat_id, client_key, op, new_version, now))
        envelope = gc._envelope(tenant_id, chat_id, "group.context.updated", {
            "chat_id": chat_id, "op": op, "version": new_version,
            "entries": len(entries), "author_agent_id": author,
        }, sender_agent_id=author)
        db.insert_hub_event(conn, tenant_id=tenant_id, task_id=chat_id,
                            event_type="group.context.updated",
                            envelope=envelope)
        conn.commit()
    audit.record(tenant_id, f"group.context.{op}", chat_id, {
        "chat_id": chat_id, "version": new_version,
        "principal": audit.principal(auth)})
    return get_shared_context(tenant_id, chat_id, auth), True


def _context_snapshot(chat_id):
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT * FROM group_shared_context WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        conn.commit()
    view = _context_view(chat_id, dict(row) if row else None)
    lines = [f"Shared context (version {view['version']}):"]
    if view["entries"]:
        lines += [f"- [{e.get('author_agent_id') or 'owner'}] {e['text']}"
                  for e in view["entries"][-20:]]
    else:
        lines.append("- (empty)")
    return "\n".join(lines)


# --- collaboration runs -----------------------------------------------------

def _validate_members(tenant_id, chat_id, agent_ids, what):
    if not agent_ids:
        raise ValueError(f"{what} must name at least one member")
    if len(set(agent_ids)) != len(agent_ids):
        raise ValueError(f"{what} contains a duplicate agent")
    members = gc._current_member_ids(chat_id)
    for agent_id in agent_ids:
        if agent_id not in members:
            raise ValueError(f"agent {agent_id} is not a member of this group chat")
        agent = db.get_agent(agent_id, tenant_id=tenant_id)
        if not agent or agent["status"] != "Active":
            status = agent["status"] if agent else "missing"
            raise ValueError(f"agent {agent_id} is {status}, not Active")


def _plan(mode, participants, lead_reviewer, chain, commander, assignments,
          drafter=None, reviewer=None, finalizer=None, actor=None):
    """Normalise the modes into ordered steps. Returns (steps, plan)
    where steps are dicts {role, agent_id, instruction} in dispatch
    order; the closer (review lead / commander) is always the last step
    and starts pending, relay/review_flow steps after the head start
    pending."""
    if mode != "review_flow" and (drafter or reviewer or finalizer):
        raise ValueError("drafter/reviewer/finalizer are review_flow only")
    if mode == "parallel":
        _reject_extra(lead_reviewer, chain, commander, assignments)
        steps = [{"role": "executor", "agent_id": a, "instruction": None}
                 for a in participants or []]
        return steps, {"participants": participants or []}
    if mode == "review":
        if chain or commander or assignments:
            raise ValueError("review mode takes participants + lead_reviewer only")
        if not participants:
            raise ValueError("review mode requires at least one participant")
        if not lead_reviewer:
            raise ValueError("review mode requires lead_reviewer")
        if lead_reviewer in (participants or []):
            raise ValueError("lead_reviewer must not be one of the executors")
        steps = [{"role": "executor", "agent_id": a, "instruction": None}
                 for a in participants or []]
        steps.append({"role": "lead_reviewer", "agent_id": lead_reviewer,
                      "instruction": None})
        return steps, {"participants": participants or [],
                       "lead_reviewer": lead_reviewer}
    if mode == "relay":
        if participants or lead_reviewer or commander or assignments:
            raise ValueError("relay mode takes chain only")
        steps = [{"role": "relay", "agent_id": a, "instruction": None}
                 for a in chain or []]
        return steps, {"chain": chain or []}
    if mode == "review_flow":
        if participants or lead_reviewer or chain or commander or assignments:
            raise ValueError(
                "review_flow mode takes drafter + reviewer + finalizer only")
        if not drafter or not reviewer or not finalizer:
            raise ValueError(
                "review_flow mode requires drafter, reviewer and finalizer")
        if reviewer == drafter:
            raise ValueError("reviewer must not be the drafter （不得自审）")
        if finalizer == reviewer:
            raise ValueError(
                "finalizer must not be the reviewer （评审与定稿分离）")
        steps = [{"role": stage, "agent_id": agent, "instruction": None}
                 for stage, agent in (("draft", drafter),
                                      ("review", reviewer),
                                      ("finalize", finalizer))]
        return steps, {"drafter": drafter, "reviewer": reviewer,
                       "finalizer": finalizer,
                       "stages": list(review_flow.STAGES)}
    # commander
    if participants or lead_reviewer or chain or drafter or reviewer \
            or finalizer:
        raise ValueError("commander mode takes commander + assignments only")
    if not isinstance(commander, str) or not commander.strip():
        raise ValueError("commander mode requires commander")
    if not assignments:
        raise ValueError("commander mode requires at least one assignment")
    steps = []
    for item in assignments:
        if not isinstance(item, dict):
            raise ValueError("each assignment must be an object")
        agent_id = item.get("agent_id")
        instruction = item.get("instruction")
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("each assignment requires agent_id")
        if instruction is not None and (
                not isinstance(instruction, str)
                or len(instruction) > INSTRUCTION_MAX_LENGTH):
            raise ValueError(
                f"assignment instruction must be at most "
                f"{INSTRUCTION_MAX_LENGTH} characters")
        # Six-field card + lease are mandatory: no card, no dispatch.
        card = review_flow.validate_commander_card(item.get("card"))
        # Structured guard on the declared action (never free text):
        # R-01 kinds need user confirmation bound to the fingerprint,
        # unknown kinds fail closed.
        kind = review_flow.guard_action(
            item.get("action"), assignee=agent_id, actor=actor,
            actor_is_user=(actor == "user"))
        steps.append({"role": "assignee", "agent_id": agent_id,
                      "instruction": instruction, "card": card,
                      "action_kind": kind,
                      "confirmation_fingerprint": (
                          review_flow.action_fingerprint(
                              item.get("action"), agent_id)
                          if kind in review_flow.HIGH_RISK_KINDS
                          else None)})
    # The board lowercases reviewer/assignee (fleet.add_task), so a
    # case-only commander/assignee pair IS self-review there; refuse
    # at plan time instead of landing cards then orphaning (B3-R3).
    if isinstance(commander, str) and commander.casefold() in [
            str(s["agent_id"]).casefold() for s in steps]:
        raise ValueError("commander must not be one of the assignees")
    steps.append({"role": "commander", "agent_id": commander,
                  "instruction": None})
    return steps, {"commander": commander,
                   "assignments": [{"agent_id": s["agent_id"],
                                    "instruction": s["instruction"],
                                    "card": s["card"],
                                    "action_kind": s["action_kind"]}
                                   for s in steps[:-1]]}


def _reject_extra(lead_reviewer, chain, commander, assignments):
    if lead_reviewer or chain or commander or assignments:
        raise ValueError("parallel mode takes participants only")


def _step_key(chat_id, client_key, step_index):
    digest = hashlib.sha256(
        clean_surrogates(
            f"{chat_id}|collab|{client_key}|{step_index}").encode("utf-8")
    ).hexdigest()
    return "grp-collab:" + digest[:40]


def _run_view(conn, run):
    """Build the view on the caller's connection only. Never borrow a
    second pooled connection here: nested borrows fail fast under
    contention, so concurrent reconcile-on-read polling mostly 503'd
    even though dispatch itself stayed exactly-once."""
    steps = conn.execute(
        "SELECT * FROM group_collab_steps WHERE run_id = ? ORDER BY step_index",
        (run["run_id"],)).fetchall()
    task_ids = [s["task_id"] for s in steps if s["task_id"]]
    task_statuses = {}
    if task_ids:
        marks = ",".join("?" for _ in task_ids)
        for row in conn.execute(
                f"SELECT task_id, status FROM tasks WHERE task_id IN ({marks})",
                task_ids):
            task_statuses[row["task_id"]] = row["status"]
    plan = _normalize_plan(loads_stored_json(run["plan_json"], {}))
    plan_assignments = plan.get("assignments") or []
    out_steps = []
    for s in steps:
        task_status = None
        if s["task_id"]:
            task_status = task_statuses.get(s["task_id"], "missing")
        out_steps.append({
            "step_index": s["step_index"], "role": s["role"],
            "agent_id": s["agent_id"], "task_id": s["task_id"],
            "status": s["status"], "task_status": task_status,
            "instruction": s["instruction"], "dispatch_blocked": None,
            "card_id": (plan_assignments[s["step_index"]].get("card_id")
                        if s["step_index"] < len(plan_assignments)
                        and isinstance(plan_assignments[s["step_index"]], dict)
                        else None),
            "lease_minutes": (
                (plan_assignments[s["step_index"]].get("card") or {})
                .get("lease_minutes")
                if s["step_index"] < len(plan_assignments)
                and isinstance(plan_assignments[s["step_index"]], dict)
                else None)})
    return {"run_id": run["run_id"], "chat_id": run["chat_id"],
            "mode": run["mode"], "status": run["status"],
            "failure_reason": run.get("failure_reason"),
            "goal": run["goal"],
            "plan": plan,
            "steps": out_steps, "created_by": run["created_by"],
            "created_at": run["created_at"], "updated_at": run["updated_at"]}


_PLAN_STR_FIELDS = ("drafter", "reviewer", "finalizer", "commander",
                    "lead_reviewer")
_PLAN_STR_LIST_FIELDS = ("participants", "chain", "stages")


def _normalize_plan(plan):
    """One stored-plan shape normalization at read (B5/B5-R3): EVERY
    plan field consumed with type assumptions degrades to a typed
    empty value instead of 500ing GET / advance / list or the
    review-return insert -- assignments and their entry fields, and
    the scalar/list role fields (drafter/reviewer/finalizer/
    commander/lead_reviewer/participants/chain/stages)."""
    if not isinstance(plan, dict):
        return {}
    plan = dict(plan)
    for field in _PLAN_STR_FIELDS:
        if field in plan and not isinstance(plan[field], str):
            plan[field] = None
    for field in _PLAN_STR_LIST_FIELDS:
        if field in plan:
            value = plan[field]
            plan[field] = ([v for v in value if isinstance(v, str)]
                           if isinstance(value, list) else [])
    if "assignments" in plan:
        assignments = plan.get("assignments")
        if not isinstance(assignments, list):
            assignments = []
        normalized = []
        for entry in assignments:
            if not isinstance(entry, dict):
                normalized.append({})
                continue
            entry = dict(entry)
            for field in ("agent_id", "instruction", "action_kind",
                          "card_id"):
                if field in entry and not isinstance(entry[field], str):
                    entry[field] = None
            card = entry.get("card")
            if not isinstance(card, dict):
                entry["card"] = {}
            else:
                card = dict(card)
                lease = card.get("lease_minutes")
                if isinstance(lease, bool) or not isinstance(lease, int):
                    card["lease_minutes"] = None
                entry["card"] = card
            normalized.append(entry)
        plan["assignments"] = normalized
    return plan


def _load_run(conn, chat_id, run_id):
    row = conn.execute(
        "SELECT * FROM group_collab_runs WHERE run_id = ? AND chat_id = ?",
        (run_id, chat_id)).fetchone()
    if row is None:
        raise gc.GroupChatNotFound(run_id)
    return dict(row)


def _commander_card_id(chat_id, client_key, index, step=None,
                       commander=None):
    # The id binds the card content + assignee + commander: a retry
    # with the same content reuses its card, while different content
    # under the same client key can never silently inherit the old
    # card (and its old instruction) by id collision.
    content = ""
    if step is not None:
        content = json.dumps(
            {"card": step.get("card"), "assignee": step.get("agent_id"),
             "commander": commander},
            sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(clean_surrogates(
        f"{chat_id}|commander-card|{client_key}|{index}|{content}"
    ).encode("utf-8")).hexdigest()
    return "T-cmd-" + digest[:12]


# Commander creation is serialized in-process: existing-run check,
# confirmation consumption, card landing and run insert are one
# critical section, so a concurrent same-key writer can never land
# a second card set that the loser then orphans.
_COMMANDER_CREATE_LOCK = threading.Lock()
MAX_REVIEW_RETURNS = 10


def _consume_confirmations(tenant_id, chat_id, client_key, steps):
    """One-time consumption of R-01 confirmations, bound to the
    dispatch instance (tenant|chat|client_key|index). Same-instance
    retry is idempotent; the same confirmation in any other run or
    assignment index is a replay and refused. Returns fingerprints
    newly consumed by this attempt (released on any later failure)."""
    consumed = []
    with db.connect() as conn:
        _ensure(conn)
        for index, step in enumerate(steps[:-1]):
            fingerprint = step.get("confirmation_fingerprint")
            if not fingerprint:
                continue
            instance = f"{tenant_id}|{chat_id}|{client_key}|{index}"
            row = conn.execute(
                "SELECT tenant_id, instance FROM "
                "group_collab_confirmations WHERE fingerprint = ?",
                (fingerprint,)).fetchone()
            if row is not None:
                if row["tenant_id"] == tenant_id \
                        and row["instance"] == instance:
                    continue
                conn.rollback()
                _release_confirmations(consumed)
                raise ValueError(
                    "R-01 confirmation already consumed by another "
                    "dispatch instance; per-instance consent required, "
                    "re-confirm for this run")
            conn.execute(
                "INSERT INTO group_collab_confirmations "
                "(fingerprint, tenant_id, instance, created_at) "
                "VALUES (?,?,?,?)",
                (fingerprint, tenant_id, instance, db.now_iso()))
            consumed.append(fingerprint)
        conn.commit()
    return consumed


def _release_confirmations(fingerprints):
    if not fingerprints:
        return
    with db.connect() as conn:
        _ensure(conn)
        marks = ",".join("?" for _ in fingerprints)
        conn.execute(
            f"DELETE FROM group_collab_confirmations "
            f"WHERE fingerprint IN ({marks})", fingerprints)
        conn.commit()


def _void_cards(tenant_id, auth, card_ids):
    """Compensation void with one retry; returns card ids that could
    NOT be voided. Failures are never silently swallowed (B3-R3):
    callers surface them in the raised error / audit."""
    from app import fleet as fleet_service
    failed = []
    for card_id in card_ids:
        for attempt in (1, 2):
            try:
                fleet_service.transition(
                    tenant_id, auth, card_id, "void",
                    "commander dispatch rolled back: card landing failed")
                break
            except Exception:  # noqa: BLE001 -- compensation, retried
                if attempt == 2:
                    logger.exception(
                        "commander card void failed card=%s", card_id)
                    failed.append(card_id)
    return failed


def _create_commander_cards(tenant_id, chat_id, goal, commander, steps,
                            client_key, auth):
    """Land every assignment on a fleet board card BEFORE any hub
    dispatch. Deterministic card ids make a retry idempotent: an
    already-created LIVE card for this run+step is reused, never
    doubled. A card voided by a previous attempt's compensation is
    never reused (B3-R5 retry): the retry lands a fresh generation
    id (-r2, -r3, ...) so a released confirmation can actually be
    reused and the step never points at a void card. Any card
    failure raises ValueError and no run is stored."""
    from app import fleet as fleet_service
    from octopus.fleet import FleetError

    created = []
    for index, step in enumerate(steps[:-1]):
        card = step["card"]
        base_id = _commander_card_id(chat_id, client_key, index,
                                     step=step, commander=commander)
        binding = card["conclusion_binding"]
        change = card["change_record"]
        generation = 1
        while True:
            card_id = base_id if generation == 1 else \
                f"{base_id}-r{generation}"
            try:
                fleet_service.add_task(
                    tenant_id, auth, card_id,
                    gc._task_title("commander", goal),
                    reviewer=commander, assignee=step["agent_id"],
                    acceptance="; ".join([
                        f"lease_minutes={card['lease_minutes']}",
                        f"change_record: {change['change']} "
                        f"(impact: {change['impact']})",
                        f"conclusion_binding: instruction_version="
                        f"{binding['instruction_version']} "
                        f"head={binding['head']} "
                        f"invalidation={binding['invalidation']}",
                    ]),
                    instruction=card["instruction"],
                    deliverables=card["deliverables"],
                    acceptance_criteria=card["acceptance_criteria"],
                    non_goals=card["non_goals"],
                    confirm_category=True)
            except Exception as exc:  # noqa: BLE001 -- B3-R3: ANY failure
                if isinstance(exc, FleetError) and "exists" in str(exc):
                    try:
                        existing = fleet_service.read_board(
                            tenant_id).tasks.get(card_id)
                    except Exception as read_exc:  # noqa: BLE001
                        # Cannot tell live from dead: compensate this
                        # attempt's cards, never orphan them behind
                        # a board-read failure.
                        unvoided = _void_cards(
                            tenant_id, auth, created)
                        suffix = (f"; WARNING unvoided orphan cards "
                                  f"{unvoided}" if unvoided else "")
                        raise ValueError(
                            f"commander card {card_id} exists but "
                            f"board read failed: {read_exc}{suffix}"
                        ) from read_exc
                    status = str(getattr(
                        getattr(existing, "status", None), "value",
                        getattr(existing, "status", ""))).lower()
                    if status in ("void", "cancelled", "done",
                                  "completed"):
                        generation += 1
                        if generation > 10000:
                            raise ValueError(
                                f"commander card {base_id}: too many "
                                "void generations") from exc
                        continue
                    # Idempotent retry: live card already landed.
                    step["card_id"] = card_id
                    break
                # Atomic landing: void every card THIS attempt
                # created, whatever the exception type, so a partial
                # failure never orphans a board card (pre-existing
                # reused cards stay). Void failures surface.
                unvoided = _void_cards(tenant_id, auth, created)
                suffix = (f"; WARNING unvoided orphan cards {unvoided}"
                          if unvoided else "")
                raise ValueError(
                    f"commander card {card_id} rejected: {exc}{suffix}"
                ) from exc
            created.append(card_id)
            step["card_id"] = card_id
            break
    return created

def create_run(tenant_id, chat_id, mode, goal, participants, lead_reviewer,
               chain, commander, assignments, client_key, auth,
               drafter=None, reviewer=None, finalizer=None):
    """Returns (view, stored, newly_dispatched). Commander creation
    holds the create lock across existing-check + confirmation
    consumption + card landing + run insert (B3 atomicity)."""
    if mode == "commander":
        with _COMMANDER_CREATE_LOCK:
            return _create_run_inner(
                tenant_id, chat_id, mode, goal, participants,
                lead_reviewer, chain, commander, assignments,
                client_key, auth, drafter=drafter, reviewer=reviewer,
                finalizer=finalizer)
    return _create_run_inner(
        tenant_id, chat_id, mode, goal, participants, lead_reviewer,
        chain, commander, assignments, client_key, auth,
        drafter=drafter, reviewer=reviewer, finalizer=finalizer)


def _create_run_inner(tenant_id, chat_id, mode, goal, participants,
                      lead_reviewer, chain, commander, assignments,
                      client_key, auth, drafter=None, reviewer=None,
                      finalizer=None):
    chat = _chat(tenant_id, chat_id, auth)
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if not isinstance(goal, str) or not goal.strip() or len(goal) > GOAL_MAX_LENGTH:
        raise ValueError(f"goal must be 1-{GOAL_MAX_LENGTH} characters")
    actor = gc._acting_agent_id(auth) or "user"
    steps, plan = _plan(mode, participants, lead_reviewer, chain,
                        commander, assignments, drafter=drafter,
                        reviewer=reviewer, finalizer=finalizer, actor=actor)
    _validate_members(tenant_id, chat_id,
                      [s["agent_id"] for s in steps], f"{mode} participants")
    consumed_confirmations = []
    created_cards = []
    if mode == "commander":
        # Idempotent retry: an existing run for this client key is
        # returned as-is; never create/reuse board cards for a
        # (possibly different) payload under the same key.
        with db.connect() as conn:
            _ensure(conn)
            row = conn.execute(
                "SELECT * FROM group_collab_runs WHERE chat_id = ? AND "
                "client_idempotency_key = ?", (chat_id, client_key)
            ).fetchone()
        if row is not None:
            view, dispatched = _reconcile(tenant_id, chat, dict(row), auth)
            return view, False, dispatched
        consumed_confirmations = _consume_confirmations(
            tenant_id, chat_id, client_key, steps)
        try:
            created_cards = _create_commander_cards(
                tenant_id, chat_id, goal, commander, steps, client_key,
                auth)
        except Exception:
            _release_confirmations(consumed_confirmations)
            raise
    # Compensation boundary (B3-R5): from card landing through the
    # run-row commit, ANY failure voids this attempt's created cards
    # and releases its consumed confirmations -- a stopped room /
    # round cap, step insert, envelope or commit raising after the
    # cards landed must not orphan live T-cmd-* cards or burn the
    # confirmation. Once the run row commits (or the same-key race
    # path already compensated), failures no longer void: the run
    # exists and its cards are legitimately landed.
    state = {"committed": False, "compensated": False}
    try:
        if mode == "commander":
            for assignment, step in zip(plan["assignments"], steps):
                assignment["card_id"] = step["card_id"]
        return _insert_and_dispatch_run(
            tenant_id, chat, chat_id, mode, goal, steps, plan,
            client_key, auth, created_cards, consumed_confirmations,
            state)
    except Exception as exc:
        if state["committed"] or state["compensated"] or (
                not created_cards and not consumed_confirmations):
            raise
        unvoided = _void_cards(tenant_id, auth, created_cards)
        try:
            _release_confirmations(consumed_confirmations)
        except Exception as release_exc:  # noqa: BLE001 -- surface both
            raise ValueError(
                f"commander dispatch failed after card landing: "
                f"{exc}; confirmation release also failed: "
                f"{release_exc}; unvoided orphan cards {unvoided}"
            ) from exc
        if unvoided:
            raise ValueError(
                f"commander dispatch failed after card landing: "
                f"{exc}; WARNING unvoided orphan cards {unvoided}"
            ) from exc
        raise


def _insert_and_dispatch_run(tenant_id, chat, chat_id, mode, goal,
                             steps, plan, client_key, auth,
                             created_cards, consumed_confirmations,
                             state):
    now = db.now_iso()
    run_id = "gcr-" + str(uuid.uuid4())
    existing = None
    with db.connect() as conn:
        _ensure(conn)
        try:
            conn.execute(
                "INSERT INTO group_collab_runs (run_id, chat_id, tenant_id, "
                "mode, status, goal, plan_json, client_idempotency_key, "
                "created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, chat_id, tenant_id, mode, "running", goal,
                 json.dumps(plan), client_key, gc._acting_agent_id(auth),
                 now, now))
        except sqlite3.IntegrityError:
            conn.rollback()
            row = conn.execute(
                "SELECT * FROM group_collab_runs WHERE chat_id = ? AND "
                "client_idempotency_key = ?", (chat_id, client_key)).fetchone()
            existing = dict(row)
        if existing is None:
            # Room relay policy (app/room_ops.py): a stopped room or a
            # step count over the round cap refuses the NEW run inside
            # the same transaction (rollback leaves nothing written).
            # An idempotent retry of an existing run skips this gate.
            from app import room_ops
            try:
                room_ops.check_run_allowed(
                    tenant_id, chat_id, len(steps), conn=conn)
            except Exception:
                conn.rollback()
                raise
            for i, step in enumerate(steps):
                conn.execute(
                    "INSERT INTO group_collab_steps (run_id, step_index, role, "
                    "agent_id, task_id, status, instruction) "
                    "VALUES (?,?,?,?,NULL,'pending',?)",
                    (run_id, i, step["role"], step["agent_id"],
                     step["instruction"]))
            envelope = gc._envelope(tenant_id, chat_id, "group.collab.created", {
                "chat_id": chat_id, "run_id": run_id, "mode": mode,
                "agents": [s["agent_id"] for s in steps],
            }, sender_agent_id=gc._acting_agent_id(auth))
            db.insert_hub_event(conn, tenant_id=tenant_id, task_id=chat_id,
                                event_type="group.collab.created",
                                envelope=envelope)
            conn.commit()
            state["committed"] = True
            run = _load_run(conn, chat_id, run_id)
    if existing is not None:
        # Lost a cross-process same-key race after landing cards:
        # void this attempt's cards and release its confirmations so
        # the loser never orphans board cards.
        state["compensated"] = True
        unvoided = _void_cards(tenant_id, auth, created_cards)
        _release_confirmations(consumed_confirmations)
        if unvoided:
            raise ValueError(
                "commander dispatch lost a same-key race and could "
                f"not void its cards {unvoided}; manual cleanup "
                "required")
        # Reconcile only after the connection above is returned:
        # _reconcile borrows its own connections, and a nested borrow
        # here fail-fasts to 503 under contention (F6 variant).
        view, dispatched = _reconcile(tenant_id, chat, existing, auth)
        return view, False, dispatched
    audit.record(tenant_id, "group.collab.create", chat_id, {
        "chat_id": chat_id, "run_id": run_id, "mode": mode,
        "principal": audit.principal(auth)})
    view, dispatched = _reconcile(tenant_id, chat, run, auth)
    return view, True, dispatched


def _due_steps(mode, steps):
    """Step indexes that should be dispatched now. steps carry live
    task_status (None when not yet dispatched).

    Only a step still in status 'pending' with no task is due. A
    cancelled step (stop_run cancels undispatched steps, task_id stays
    NULL) or a step already claimed 'dispatching' by a concurrent
    reconcile is never due again -- due is decided by step status,
    not by task_id absence alone."""
    def terminal(s):
        return s["task_id"] and s["task_status"] in TERMINAL

    def dispatchable(s):
        return not s["task_id"] and s.get("status") == "pending"

    pending = [s for s in steps if dispatchable(s)]
    if not pending:
        return [], None
    if mode == "parallel":
        return [s["step_index"] for s in pending], None
    if mode in ("review", "commander"):
        workers, closer = steps[:-1], steps[-1]
        due = [s["step_index"] for s in workers if dispatchable(s)]
        if due:
            return due, None
        if dispatchable(closer) and all(terminal(s) for s in workers):
            return [closer["step_index"]], None
        return [], None
    # relay / review_flow: dispatch the first pending link once its
    # predecessor completed; a failed/cancelled predecessor fails
    # the whole run. For review_flow this is the finalize gate:
    # finalize (last step) is due only after review completed.
    for i, step in enumerate(steps):
        if step["task_id"]:
            if step["task_status"] in ("failed", "cancelled"):
                return [], "failed"
            continue
        if not dispatchable(step):
            # Cancelled (stopped) or claimed by a concurrent
            # reconcile: the chain does not advance past this link.
            return [], None
        if i == 0 or steps[i - 1]["task_status"] == "completed":
            return [step["step_index"]], None
        return [], None
    return [], None


def _run_status(mode, steps):
    def terminal(s):
        return s["task_id"] and s["task_status"] in TERMINAL

    if not all(terminal(s) for s in steps):
        return "running"
    if mode == "parallel":
        return ("completed" if all(s["task_status"] == "completed" for s in steps)
                else "failed")
    # review / commander / review_flow: the closer's outcome is the
    # run outcome. relay: every link completed (a failed link leaves
    # later steps undispatched, so all-terminal implies completed).
    last = steps[-1]["task_status"]
    return "completed" if last == "completed" else "failed"


def _stored_payload(raw):
    # Stored message payloads are JSON dicts; a legacy plaintext
    # payload still yields its text as the report (pre-round-10
    # fallback), cleaned -- never a surrogate render crash.
    parsed = loads_stored_json(raw, None)
    if parsed is not None:
        return parsed
    return clean_surrogates(raw) if isinstance(
        raw, (str, bytes, bytearray, memoryview)) else {}


def _structured_outcome(payload):
    """The ONE definition of structured review-outcome semantics
    (B4-R3/B4-R5). Returns None when neither key is present (no
    structured outcome; free text never decides). Every PRESENT
    key -- 'review_outcome' and the legacy 'outcome' alike -- must
    be a string canonicalizing to a non-empty value: explicit
    null, non-string, empty/whitespace-only are malformed, never
    treated as absent. When both keys are present they must
    canonicalize to the SAME value (case/whitespace/encoding
    variants of one value are consistent); a conflicting pair is
    malformed and must never resolve to the finalize-permitting
    value. Malformed returns the 'nonascii:malformed-outcome'
    marker, which downstream fails closed (run failed, finalize
    never dispatches)."""
    if not isinstance(payload, dict):
        return None
    # Key spellings canonicalize too: 'Review_Outcome', ' outcome ',
    # 'review-outcome' are the same structured field, never a
    # fail-open side channel around the conflict check.
    present = [value for key, value in payload.items()
               if isinstance(key, str)
               and review_flow.canonical_kind(key)
               in ("reviewoutcome", "outcome")]
    if not present:
        return None
    values = []
    for raw in present:
        if not isinstance(raw, str):
            return "nonascii:malformed-outcome"
        value = review_flow.canonical_kind(raw)
        if not value:
            return "nonascii:malformed-outcome"
        values.append(value)
    if len(set(values)) > 1:
        return "nonascii:malformed-outcome"
    return values[0]


def _step_outcomes(steps):
    """Outcome text for earlier steps, fetched on ONE connection.

    The closer / next relay link cannot read predecessor tasks or
    messages with its own agent key (participant ACL: 404/403), so --
    like the v0.1 handoff body -- the report text, failure reason and
    COMPLETED artifacts are embedded in the dispatch body itself.
    Returns {task_id: {report, failure_reason, artifacts}}."""
    task_ids = [s["task_id"] for s in steps if s["task_id"]]
    if not task_ids:
        return {}
    marks = ",".join("?" for _ in task_ids)
    outcomes = {tid: {"report": None, "failure_reason": None,
                      "artifacts": [], "review_outcome": None}
                for tid in task_ids}
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT task_id, agent_id, failure_reason, report_message_id "
            f"FROM tasks WHERE task_id IN ({marks})", task_ids).fetchall()
        report_ids = []
        agent_by_task = {}
        for row in rows:
            outcomes[row["task_id"]]["failure_reason"] = row["failure_reason"]
            agent_by_task[row["task_id"]] = row["agent_id"]
            if row["report_message_id"]:
                report_ids.append(row["report_message_id"])
                outcomes[row["task_id"]]["_report_id"] = row["report_message_id"]
        if report_ids:
            rmarks = ",".join("?" for _ in report_ids)
            payloads = {}
            for row in conn.execute(
                    f"SELECT message_id, payload FROM messages "
                    f"WHERE message_id IN ({rmarks})", report_ids):
                payloads[row["message_id"]] = _stored_payload(
                    row["payload"])
            for outcome in outcomes.values():
                payload = payloads.get(outcome.pop("_report_id", None))
                if payload is not None:
                    outcome["report"] = gc._message_text(payload)
                    # Structured reviewer outcome only: payload
                    # fields under the one semantics definition
                    # (B4-R5 dual-key conflict/null fail closed);
                    # free text never decides rollback.
                    outcome["review_outcome"] = \
                        _structured_outcome(payload)
        # report_message_id is only written on completion, so a failed /
        # cancelled step that replied before failing would lose its
        # partial report. Fall back to the task agent's latest message
        # (the same definition the completion path uses), on this same
        # connection -- never a nested borrow.
        for task_id, outcome in outcomes.items():
            if outcome["report"] is not None or task_id not in agent_by_task:
                continue
            row = conn.execute(
                "SELECT payload FROM messages WHERE task_id = ? "
                "AND sender_agent_id = ? ORDER BY rowid DESC LIMIT 1",
                (task_id, agent_by_task[task_id])).fetchone()
            if row is not None:
                payload = _stored_payload(row["payload"])
                outcome["report"] = gc._message_text(payload)
        for row in conn.execute(
                f"SELECT artifact_id, task_id, content_type, total_size "
                f"FROM artifacts WHERE task_id IN ({marks}) "
                f"AND status = 'COMPLETED' ORDER BY created_at", task_ids):
            outcomes[row["task_id"]]["artifacts"].append(dict(row))
    for outcome in outcomes.values():
        outcome.pop("_report_id", None)
    return outcomes


def _dispatch_body(chat, run, step, steps):
    lines = [
        f"Group chat: {chat['name']} ({chat['chat_id']})",
        f"Collaboration mode: {run['mode']} (run {run['run_id']})",
        f"Your role: {step['role']}",
        f"Goal: {run['goal']}",
    ]
    if step.get("instruction"):
        lines.append(f"Your assignment: {step['instruction']}")
    if run["mode"] == "review_flow":
        lines.append(
            f"Review-flow stage: {step['role']} "
            "(draft -> review -> finalize; finalize runs only after "
            "a completed review)")
        if step["role"] == "review":
            lines.append(
                "Reviewer outcome is structured: reply payload "
                "{text, review_outcome: 'completed' | 'returned'}; "
                "'returned' sends the work back to a new draft task "
                "and finalize never runs on a return. Free text "
                "alone never decides the outcome.")
    if step.get("card_id"):
        lines.append(
            f"Fleet task card: {step['card_id']} "
            f"(lease {step.get('lease_minutes')} min; claim it, "
            "deliver with attempt number, reviewer accepts)")
    done = [s for s in steps if s["task_id"] and s["step_index"] != step["step_index"]]
    if done:
        outcomes = _step_outcomes(done)
        lines.append("Earlier steps and their outcomes:")
        for s in done:
            lines.append(
                f"- step {s['step_index']} {s['role']} {s['agent_id']}: "
                f"task {s['task_id']} status {s['task_status']}")
            outcome = outcomes.get(s["task_id"]) or {}
            if outcome.get("report"):
                report = outcome["report"]
                if len(report) > OUTCOME_TEXT_MAX_LENGTH:
                    report = report[:OUTCOME_TEXT_MAX_LENGTH] + "…(truncated)"
                lines.append(f"  report: {report}")
            elif s["task_status"] in TERMINAL:
                lines.append("  report: (none recorded)")
            if outcome.get("failure_reason"):
                lines.append(f"  failure_reason: {outcome['failure_reason']}")
            for a in outcome.get("artifacts") or []:
                lines.append(
                    f"  artifact: {a['artifact_id']} · {a['content_type']} · "
                    f"{a['total_size']} B · "
                    f"/tasks/{s['task_id']}/artifacts/{a['artifact_id']}")
    lines.append(_context_snapshot(chat["chat_id"]))
    lines.append(
        "Reply on this task with your result. Shared context lives at "
        f"GET /group-chats/{chat['chat_id']}/shared-context; append with "
        "POST .../shared-context/ops (op=append, client_idempotency_key, "
        "expected_version for optimistic locking).")
    return "\n".join(lines)


def _fail_member_removed(tenant_id, chat_id, run, auth, names):
    reason = f"member_removed: {names} no longer a member of this group chat"
    _set_run_status(run, "failed", failure_reason=reason)
    audit.record(tenant_id, "group.collab.finished", chat_id, {
        "chat_id": chat_id, "run_id": run["run_id"],
        "mode": run["mode"], "status": "failed",
        "failure_reason": reason,
        "principal": audit.principal(auth)})
    return reason


def _handle_review_return(run, view):
    """Run-level rollback (B4): a review step completed with the
    structured outcome 'returned' redispatches draft (new draft +
    review steps inserted before the still-pending finalize) and
    finalize never runs on a return. Returns True when handled."""
    if run["mode"] != "review_flow" or run["status"] != "running":
        return False
    steps = view["steps"]
    review_steps = [s for s in steps if s["role"] == "review"
                    and s["task_id"] and s["task_status"] == "completed"
                    and s["status"] != "returned"]
    if not review_steps:
        return False
    review_step = review_steps[-1]
    outcome = _step_outcomes([review_step]).get(
        review_step["task_id"]) or {}
    structured = outcome.get("review_outcome")
    if structured in (None, "completed"):
        return False
    plan = view.get("plan") or {}
    # Roles derive from the steps themselves (plan fields may be
    # degraded, B5-R3); plan is only a fallback.
    draft_steps = [s for s in steps if s["role"] == "draft"]
    drafter = (draft_steps[-1]["agent_id"] if draft_steps
               else plan.get("drafter"))
    reviewer = review_step["agent_id"] or plan.get("reviewer")
    finalize = next((s for s in steps if s["role"] == "finalize"
                     and not s["task_id"]), None)
    if structured != "returned" or not drafter or not reviewer \
            or finalize is None:
        # Unknown/malformed structured outcome (or a return that
        # cannot be honored): fail closed -- mark the review step
        # and fail the run; finalize NEVER dispatches (B4-R3).
        with db.connect() as conn:
            _ensure(conn)
            conn.execute(
                "UPDATE group_collab_steps SET status = 'returned' "
                "WHERE run_id = ? AND step_index = ?",
                (run["run_id"], review_step["step_index"]))
            conn.commit()
        _set_run_status(run, "failed",
                        failure_reason="review_outcome_malformed")
        return True
    returns_done = sum(1 for s in steps if s["role"] == "draft") - 1
    with db.connect() as conn:
        _ensure(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM group_collab_steps WHERE run_id = ? "
            "AND step_index = ?", (run["run_id"],
                                   review_step["step_index"])).fetchone()
        fin = conn.execute(
            "SELECT task_id FROM group_collab_steps WHERE run_id = ? "
            "AND step_index = ?", (run["run_id"],
                                   finalize["step_index"])).fetchone()
        if row is None or row["status"] == "returned" or fin is None \
                or fin["task_id"]:
            conn.rollback()
            return False
        conn.execute(
            "UPDATE group_collab_steps SET status = 'returned' "
            "WHERE run_id = ? AND step_index = ?",
            (run["run_id"], review_step["step_index"]))
        if returns_done >= MAX_REVIEW_RETURNS:
            conn.commit()
            _set_run_status(run, "failed",
                            failure_reason="review_return_limit")
            return True
        base = finalize["step_index"]
        conn.execute(
            "UPDATE group_collab_steps SET step_index = step_index + 2 "
            "WHERE run_id = ? AND step_index >= ?",
            (run["run_id"], base))
        conn.execute(
            "INSERT INTO group_collab_steps (run_id, step_index, role, "
            "agent_id, task_id, status, instruction) "
            "VALUES (?,?, 'draft', ?, NULL, 'pending', NULL)",
            (run["run_id"], base, drafter))
        conn.execute(
            "INSERT INTO group_collab_steps (run_id, step_index, role, "
            "agent_id, task_id, status, instruction) "
            "VALUES (?,?, 'review', ?, NULL, 'pending', NULL)",
            (run["run_id"], base + 1, reviewer))
        conn.commit()
    return True


def _dispatch_still_due(chat_id, run, index, step):
    """B4-R3 race guard: re-read steps inside the dispatch decision.
    A reconcile holding a pre-return view must not dispatch finalize
    after another reconcile handled the return (inserted draft/review
    steps shift indexes and change what is due). The step at this
    index must still be the same role/agent, undispatched, and due
    on the fresh view."""
    with db.connect() as conn:
        _ensure(conn)
        fresh_run = _load_run(conn, chat_id, run["run_id"])
        if fresh_run["status"] != "running":
            return False
        view = _run_view(conn, fresh_run)
        conn.commit()
    if index >= len(view["steps"]):
        return False
    fresh = view["steps"][index]
    if fresh["task_id"] or fresh["role"] != step["role"] \
            or fresh["agent_id"] != step["agent_id"]:
        return False
    due, forced = _due_steps(fresh_run["mode"], view["steps"])
    return forced is None and index in due

# A dispatch claim older than this with no task behind it is treated
# as crashed-before-create and released back to pending. In-flight
# create_task calls finish far inside this window.
_DISPATCH_CLAIM_STALE_SECONDS = 120


def _claim_step(run_id, step_index):
    """Atomically claim one pending step for dispatch (CAS).

    Succeeds only while the step is still 'pending' with no task AND
    the run is still 'running', so a stop that landed after the
    caller's snapshot makes the claim fail instead of resurrecting a
    cancelled step. Returns True when this caller owns the claim."""
    with db.connect() as conn:
        _ensure(conn)
        cur = conn.execute(
            "UPDATE group_collab_steps "
            "SET status = 'dispatching', dispatch_claimed_at = ? "
            "WHERE run_id = ? AND step_index = ? "
            "AND status = 'pending' AND task_id IS NULL "
            "AND EXISTS (SELECT 1 FROM group_collab_runs "
            "WHERE run_id = ? AND status = 'running')",
            (db.now_iso(), run_id, step_index, run_id))
        claimed = cur.rowcount == 1
        conn.commit()
    return claimed


def _finalize_step(run_id, step_index, task_id):
    """Bind the created task to a claimed step (CAS).

    Succeeds only while this caller still holds the claim
    ('dispatching', no task yet) and the run is still 'running'. A
    stop landing during create_task cancels the claim, so this
    returns False and the caller must dispose of the task instead of
    waking anyone for it."""
    with db.connect() as conn:
        _ensure(conn)
        cur = conn.execute(
            "UPDATE group_collab_steps "
            "SET task_id = ?, status = 'dispatched', "
            "dispatch_claimed_at = NULL "
            "WHERE run_id = ? AND step_index = ? "
            "AND status = 'dispatching' AND task_id IS NULL "
            "AND EXISTS (SELECT 1 FROM group_collab_runs "
            "WHERE run_id = ? AND status = 'running')",
            (task_id, run_id, step_index, run_id))
        finalized = cur.rowcount == 1
        conn.commit()
    return finalized


def _release_claim(run_id, step_index):
    """Give a claim back (dispatch blocked/failed before a task was
    bound): dispatching -> pending, only if still unbound."""
    with db.connect() as conn:
        _ensure(conn)
        conn.execute(
            "UPDATE group_collab_steps "
            "SET status = 'pending', dispatch_claimed_at = NULL "
            "WHERE run_id = ? AND step_index = ? "
            "AND status = 'dispatching' AND task_id IS NULL",
            (run_id, step_index))
        conn.commit()


def _dispose_orphan_task(task_id, reason):
    """Cancel a task created for a step whose claim was lost (stop
    landed mid-dispatch). Terminal tasks are left alone; disposal
    failure never masks the reconcile result."""
    try:
        orchestration.transition(task_id, "cancelled", reason=reason)
    except Exception:  # noqa: BLE001 -- already terminal / raced
        logger.exception("orphan collab task dispose failed task=%s",
                         task_id)


def _surface_step(tenant_id, chat, run, step, task_id, auth, dispatched):
    """Surface a dispatched task once, deduped by the chat-task mapping row.

    The mapping insert is the single wake-dedupe point: only a newly inserted
    mapping emits an audit event and appends to dispatched.
    """
    kind = f"collab:{run['mode']}:{step['role']}"
    inserted = db.insert_group_chat_task(
        chat["chat_id"],
        task_id,
        step["agent_id"],
        kind,
        None,
        db.now_iso(),
    )
    if inserted:
        entry = {
            "agent_id": step["agent_id"],
            "task_id": task_id,
            "step_index": step["step_index"],
            "role": step["role"],
        }
        gc._audit_dispatch(
            tenant_id,
            {"task_id": task_id, "trace_id": None, "stored": True},
            step["agent_id"],
            auth,
            chat["chat_id"],
            None,
            kind=kind,
            extra=entry,
        )
        dispatched.append(entry)
    return bool(inserted)


def _bound_task_id(run_id, step_index):
    """Re-read the step's bound task_id using a fresh connection."""
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT task_id FROM group_collab_steps "
            "WHERE run_id=? AND step_index=?",
            (run_id, step_index),
        ).fetchone()
    if not row:
        return None
    return row[0] if row[0] is not None else None


def _finalize_and_surface(tenant_id, chat, run, step, task_id, auth, dispatched):
    """Finalize a step's dispatch claim and surface the winner exactly once.

    If finalization loses because another task already bound the step, repair
    the mapping only when this task is the bound winner. Otherwise dispose the
    orphan task.
    """
    run_id = run["run_id"]
    idx = step["step_index"]
    if _finalize_step(run_id, idx, task_id):
        _surface_step(tenant_id, chat, run, step, task_id, auth, dispatched)
        return True
    bound = _bound_task_id(run_id, idx)
    if bound == task_id:
        _surface_step(tenant_id, chat, run, step, task_id, auth, dispatched)
        return True
    _dispose_orphan_task(task_id, "collab_run_stopped")
    return False


def _claim_is_stale(claimed_at):
    """Return True when a dispatch claim timestamp is missing, invalid, future, or old."""
    if not claimed_at:
        return True
    from datetime import datetime, timezone

    try:
        claimed = datetime.fromisoformat(claimed_at)
    except Exception:
        return True
    if claimed.tzinfo is None:
        claimed = claimed.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - claimed).total_seconds()
    return age < 0 or age > _DISPATCH_CLAIM_STALE_SECONDS


def _recover_dispatch_claims(tenant_id, chat, run, auth, dispatched):
    """Recover stale dispatch claims and repair/complete interrupted dispatches.

    Claim lifecycle: a step is marked dispatching with a dispatch_claimed_at
    stamp before dispatch. On success it becomes dispatched with a bound task_id.
    On failure it releases the claim or becomes cancelled. A cancelled step with
    a non-null stamp is a crash-then-stop marker; dispatching-unbound steps with
    stale stamps are recovered by checking the idempotent dispatched task key.
    """
    run_id = run["run_id"]
    chat_id = chat["chat_id"]
    client_key = run["client_idempotency_key"]

    with db.connect() as conn:
        _ensure(conn)
        rows = conn.execute(
            "SELECT step_index, role, agent_id, task_id, status, dispatch_claimed_at "
            "FROM group_collab_steps WHERE run_id=? ORDER BY step_index",
            (run_id,),
        ).fetchall()

    steps = [
        {
            "step_index": r[0],
            "role": r[1],
            "agent_id": r[2],
            "task_id": r[3],
            "status": r[4],
            "dispatch_claimed_at": r[5],
        }
        for r in rows
    ]

    for step in steps:
        idx = step["step_index"]
        status = step["status"]

        if status == "dispatched" and step["task_id"]:
            _surface_step(
                tenant_id, chat, run, step, step["task_id"], auth, dispatched
            )
            continue

        if status == "cancelled" and step["dispatch_claimed_at"] is not None:
            key = _step_key(chat_id, client_key, idx)
            task = orchestration.find_dispatched_task(tenant_id, key)
            if task:
                task_id = task["task_id"]
                bound = _bound_task_id(run_id, idx)
                if bound != task_id:
                    _dispose_orphan_task(task_id, "collab_run_stopped")
            with db.connect() as conn:
                _ensure(conn)
                conn.execute(
                    "UPDATE group_collab_steps SET dispatch_claimed_at=NULL "
                    "WHERE run_id=? AND step_index=? AND status='cancelled'",
                    (run_id, idx),
                )
            continue

        if status == "dispatching" and step["task_id"] is None:
            if not _claim_is_stale(step["dispatch_claimed_at"]):
                continue
            key = _step_key(chat_id, client_key, idx)
            task = orchestration.find_dispatched_task(tenant_id, key)
            if not task:
                _release_claim(run_id, idx)
                continue
            task_id = task["task_id"]
            ok = _finalize_and_surface(
                tenant_id, chat, run, step, task_id, auth, dispatched
            )
            if not ok:
                bound = _bound_task_id(run_id, idx)
                if bound != task_id:
                    with db.connect() as conn:
                        _ensure(conn)
                        conn.execute(
                            "UPDATE group_collab_steps "
                            "SET status='cancelled', dispatch_claimed_at=NULL "
                            "WHERE run_id=? AND step_index=? "
                            "AND status='dispatching' AND task_id IS NULL",
                            (run_id, idx),
                        )


def _await_dispatch_settle(run_id, indexes, deadline=None):
    """Wait until none of the given steps remain dispatching-unbound.

    Polls with a fresh connection each iteration and uses exponential backoff
    from 0.02s up to 0.25s, bounded by the stale-claim window plus five seconds.
    A caller running a settle loop passes one shared deadline so the total
    wait across rounds stays within that bound instead of resetting it.
    """
    indexes = list(indexes or [])
    if not indexes:
        return True

    import time

    if deadline is None:
        deadline = time.monotonic() + _DISPATCH_CLAIM_STALE_SECONDS + 5
    delay = 0.02
    placeholders = ",".join("?" for _ in indexes)

    while True:
        with db.connect() as conn:
            _ensure(conn)
            rows = conn.execute(
                f"SELECT status, task_id FROM group_collab_steps "
                f"WHERE run_id=? AND step_index IN ({placeholders})",
                (run_id, *indexes),
            ).fetchall()

        pending = any(r[0] == "dispatching" and r[1] is None for r in rows)
        if not pending:
            return True

        now = time.monotonic()
        if now >= deadline:
            return False
        time.sleep(min(delay, deadline - now))
        delay = min(delay * 2, 0.25)


def _reconcile(tenant_id, chat, run, auth):
    """Dispatch due steps, refresh the run status. Idempotent.

    Dispatch-time guards (membership is re-checked here, not only at
    create, because a member can be removed mid-run):
    - a due step whose agent is no longer a current member is never
      dispatched (no task, no shared-context snapshot) and the run
      fails with failure_reason=member_removed:...;
    - budget / not-Active refusals are isolated per step: the step
      stays pending with dispatch_blocked set and reads stay readable
      (a later reconcile retries once the block clears);
    - a terminal run never dispatches again, even if a removed member
      is re-added afterwards.
    - the run row is reloaded fresh here, never trusted from the
      caller's snapshot: a stop landing after the caller loaded the
      run must not let this reconcile dispatch its cancelled steps.
      Each due step is then claimed by CAS (pending -> dispatching,
      run still running) before its task is created, and bound by a
      second CAS afterwards; losing either CAS means no task is
      woken for the step and any task already created is cancelled.
    """
    chat_id = chat["chat_id"]
    with db.connect() as conn:
        _ensure(conn)
        run = _load_run(conn, chat_id, run["run_id"])
        conn.commit()
    dispatched = []
    _recover_dispatch_claims(tenant_id, chat, run, auth, dispatched)
    with db.connect() as conn:
        _ensure(conn)
        run = _load_run(conn, chat_id, run["run_id"])
        view = _run_view(conn, run)
        conn.commit()
    blocked = {}
    if run["status"] == "running" and _handle_review_return(run, view):
        with db.connect() as conn:
            _ensure(conn)
            run = _load_run(conn, chat_id, run["run_id"])
            view = _run_view(conn, run)
            conn.commit()
    if run["status"] == "running":
        due, forced = _due_steps(run["mode"], view["steps"])
        if forced == "failed":
            _set_run_status(run, "failed")
            run = {**run, "status": "failed"}
            due = []
        if due:
            members = set(gc._current_member_ids(chat_id))
            removed = [i for i in due
                       if view["steps"][i]["agent_id"] not in members]
            if removed:
                names = ", ".join(view["steps"][i]["agent_id"] for i in removed)
                reason = _fail_member_removed(
                    tenant_id, chat_id, run, auth, names)
                for i in removed:
                    blocked[i] = reason
                run = {**run, "status": "failed", "failure_reason": reason}
                due = []
        for index in due:
            step = view["steps"][index]
            relayed_from = None
            if run["mode"] in ("relay", "review_flow") and index > 0:
                relayed_from = view["steps"][index - 1]["task_id"]
            try:
                budget_service.check_allowed_or_raise(
                    tenant_id, gc.GROUP_TASK_CLASS, task_id=None,
                    trace_id=budget_service.new_trace_id())
            except budget_service.BudgetExceeded:
                blocked[index] = "budget_exceeded"
                continue
            # Body (outcomes + context snapshot) is built only after the
            # membership re-check above and the budget gate, and outside
            # the ValueError isolation so real bugs are not masked.
            body = _dispatch_body(chat, run, step, view["steps"])
            # Last-moment re-check: a removal landing while the body /
            # snapshot was being built must not receive that snapshot.
            if step["agent_id"] not in gc._current_member_ids(chat_id):
                reason = _fail_member_removed(
                    tenant_id, chat_id, run, auth, step["agent_id"])
                blocked[index] = reason
                run = {**run, "status": "failed", "failure_reason": reason}
                break
            if not _dispatch_still_due(chat_id, run, index, step):
                # State moved under us (e.g. a concurrent reconcile
                # handled a review return): skip; the next reconcile
                # on a fresh view decides.
                continue
            # Claim the step by CAS before creating its task: only a
            # step still pending under a still-running run can be
            # claimed. Losing the claim (stop landed, or a concurrent
            # reconcile owns the step) creates nothing and wakes
            # nobody.
            if not _claim_step(run["run_id"], index):
                blocked[index] = "step_not_pending_or_run_not_running"
                continue
            try:
                task = orchestration.create_task(
                    tenant_id, step["agent_id"],
                    gc._task_title(chat["name"], run["goal"]),
                    created_by_agent_id=gc._acting_agent_id(auth),
                    task_class=gc.GROUP_TASK_CLASS,
                    group_id=chat_id,
                    relayed_from_task_id=relayed_from,
                    body=body,
                    client_idempotency_key=_step_key(
                        chat_id, run["client_idempotency_key"], index),
                    level="normal",
                )
            except ValueError as exc:
                # e.g. agent suspended / missing since create.
                _release_claim(run["run_id"], index)
                blocked[index] = str(exc)
                continue
            except Exception as exc:  # noqa: BLE001 -- M3 isolation
                # Unexpected dispatch failure (e.g. RuntimeError from
                # create_task): isolate per step like budget/suspended
                # so reads stay readable and a later reconcile retries
                # (the derived idempotency key makes the retry safe).
                _release_claim(run["run_id"], index)
                logger.exception(
                    "collab dispatch failed run=%s step=%s",
                    run["run_id"], index)
                blocked[index] = f"dispatch_failed: {type(exc).__name__}"
                continue
            # Single finalize-and-surface path (normal dispatch,
            # stale-claim recovery, release->redispatch all share
            # it): bind CAS -> mapping insert -> audit -> surface
            # to dispatched, wake deduped by the mapping insert,
            # never by the task stored flag (a stored=False
            # redispatch still wakes exactly once). Finalize losers
            # re-read the bound task: bound-to-this-task means the
            # winner owns it (surface repairs a missing mapping);
            # otherwise the orphan task is disposed, never woken.
            if not _finalize_and_surface(
                    tenant_id, chat, run, step, task["task_id"],
                    auth, dispatched):
                blocked[index] = "step_not_pending_or_run_not_running"
                continue
    # Settle as a bounded loop, not a single pass: re-read the view,
    # recompute the settle set (every dispatching-unbound step in the
    # fresh view, which covers claim losers and pure observers alike;
    # a blocked loser already bound or released is settled), and wait
    # again until a fresh view is clean. A single pass misses claims
    # that appear only after the first settle ends -- e.g. a relay
    # next step that was pending/not-due in the initial view, claimed
    # by a concurrent reconcile once its predecessor bound, landing
    # in this read's re-read window as dispatching/task_id=None while
    # the concurrent view shows the real task_id. The whole loop
    # shares one deadline (stale window + 5s, backoff polling); on
    # deadline one recovery pass settles stale claims, then we
    # re-read once and return that view.
    import time

    settle_deadline = (
        time.monotonic() + _DISPATCH_CLAIM_STALE_SECONDS + 5)
    while True:
        with db.connect() as conn:
            _ensure(conn)
            run = _load_run(conn, chat_id, run["run_id"])
            view = _run_view(conn, run)
            conn.commit()
        settle = sorted(
            st["step_index"] for st in view["steps"]
            if st["status"] == "dispatching" and not st["task_id"])
        if not settle:
            break
        if _await_dispatch_settle(
                run["run_id"], settle, deadline=settle_deadline):
            continue
        _recover_dispatch_claims(tenant_id, chat, run, auth, dispatched)
        with db.connect() as conn:
            _ensure(conn)
            run = _load_run(conn, chat_id, run["run_id"])
            view = _run_view(conn, run)
            conn.commit()
        break
    for index, reason in blocked.items():
        # Settled by the concurrent winner: no longer blocked.
        if view["steps"][index].get("task_id"):
            continue
        view["steps"][index]["dispatch_blocked"] = reason
    if (run.get("failure_reason") or "").startswith("member_removed"):
        for s in view["steps"]:
            if not s["task_id"] and s["dispatch_blocked"] is None:
                s["dispatch_blocked"] = run["failure_reason"]
    if run["status"] == "running":
        status = _run_status(run["mode"], view["steps"])
        # Relay/review_flow with a failed link: later steps (incl.
        # finalize) stay pending forever and never dispatch.
        if run["mode"] in ("relay", "review_flow") and any(
                s["task_status"] in ("failed", "cancelled")
                for s in view["steps"]):
            status = "failed"
        if status != "running":
            if _set_run_status(run, status):
                view["status"] = status
                audit.record(tenant_id, "group.collab.finished", chat_id, {
                    "chat_id": chat_id, "run_id": run["run_id"],
                    "mode": run["mode"], "status": status,
                    "principal": audit.principal(auth)})
            else:
                # A concurrent stop/completion won the CAS: report
                # the run's actual status, not the computed one.
                with db.connect() as conn:
                    _ensure(conn)
                    view["status"] = _load_run(
                        conn, chat_id, run["run_id"])["status"]
                    conn.commit()
    return view, dispatched


def _set_run_status(run, status, failure_reason=None):
    """CAS running -> status. Returns True only when this call made
    the transition (rowcount checked, never assumed)."""
    with db.connect() as conn:
        _ensure(conn)
        cur = conn.execute(
            "UPDATE group_collab_runs SET status = ?, "
            "failure_reason = COALESCE(?, failure_reason), updated_at = ? "
            "WHERE run_id = ? AND status = 'running'",
            (status, failure_reason, db.now_iso(), run["run_id"]))
        changed = cur.rowcount == 1
        conn.commit()
    return changed


def get_run(tenant_id, chat_id, run_id, auth):
    chat = _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        run = _load_run(conn, chat_id, run_id)
        conn.commit()
    return _reconcile(tenant_id, chat, run, auth)


def list_runs(tenant_id, chat_id, auth):
    """Returns (view, [(goal, newly_dispatched), ...]) so the route can
    wake/auto-invoke steps this list call dispatched, exactly like
    GET run / advance. One run's dispatch block never hides the rest:
    _reconcile isolates per-step failures."""
    chat = _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        rows = conn.execute(
            "SELECT * FROM group_collab_runs WHERE chat_id = ? "
            "ORDER BY created_at, rowid", (chat_id,)).fetchall()
        conn.commit()
    views = []
    wake = []
    for row in rows:
        try:
            view, dispatched = _reconcile(tenant_id, chat, dict(row), auth)
        except Exception:  # noqa: BLE001 -- M3: one run never hides rest
            logger.exception("collab list reconcile failed run=%s",
                             row["run_id"])
            with db.connect() as conn:
                _ensure(conn)
                view = _run_view(conn, _load_run(conn, chat_id,
                                                row["run_id"]))
                conn.commit()
            for s in view["steps"]:
                if not s["task_id"] and s["dispatch_blocked"] is None:
                    s["dispatch_blocked"] = "reconcile_failed"
            dispatched = []
        views.append(view)
        if dispatched:
            wake.append((view["goal"], dispatched))
    return {"chat_id": chat_id, "runs": views}, wake
