"""Room-level operations for the Octopus Hub (FastAPI + sqlite3).

This module adds four collaborative mechanisms for group-chat rooms. The
ideas are borrowed conceptually (no external code is included):

1. Needs-you unified queue (``needs_you``): a single, priority-sorted
   attention queue that merges pending approvals, undelivered
   deliveries, room finals awaiting acknowledgement, and agents with
   unread inbox traffic into one view, together with a live
   "working now" panel of open tasks.

2. Collaboration-room relay controls (``set_relay_policy``,
   ``check_run_allowed``, ``stop_run``): each room can cap how many
   relay rounds a collaboration run may take, can be stopped with a
   one-click room kill switch (stopping the run and flipping the room
   policy at once), and can seal a ``[FINAL]`` consensus statement
   (idempotent sealing, one-time acknowledgement, Markdown export).

3. Room goal strip + artifacts gallery (``set_goal``/``get_goal``,
   ``room_strip``): a short editable goal banner for the room plus a
   member-state strip (working / queued / blocked / idle) and a gallery
   of completed artifacts produced by the room's mapped tasks.

4. Delivery three-state send semantics
   (``send_state``/``with_send_state``/``resend_delivery``): deliveries
   are surfaced to operators as sending / accepted / failed, and failed
   deliveries can be re-armed with a compare-and-set update so retries
   are never duplicated.

All tables used here (``room_goals``, ``room_finals``,
``room_relay_policies``) are additive and created lazily with
``CREATE TABLE IF NOT EXISTS``; stopping a run also ensures the
``group_collab_runs`` / ``group_collab_steps`` tables exist so a stop on
a fresh room fails cleanly with a 404 instead of crashing.
"""

from app import storage as db
from app import group_chats as gc
from app import artifacts as artifact_service
import sqlite3

from app.messaging import clean_surrogates

GOAL_MAX_LENGTH = 400
FINAL_MAX_LENGTH = 8000
MAX_ROUNDS_LIMIT = 50

_SEND_STATE_MAP = {
    "pending": "sending",
    "acked": "accepted",
    "undelivered": "failed",
    "notice": "accepted",
}

_FINAL_PREFIX = "[FINAL]"

_TERMINAL_RUN_STATUSES = ("completed", "failed", "cancelled", "stopped")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _row_dict(row):
    """Normalize a dict-like DB row into a plain dict without ever raising."""
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:
        try:
            return {k: row[k] for k in row.keys()}
        except Exception:
            return {}


def _s(value):
    """Pass every string from the DB through clean_surrogates."""
    if isinstance(value, str):
        return clean_surrogates(value)
    return value


def _ensure(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS room_goals (
            chat_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            goal TEXT NOT NULL,
            updated_by TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS room_finals (
            chat_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            text TEXT NOT NULL,
            sealed_by TEXT,
            sealed_at TEXT NOT NULL,
            acked_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS room_relay_policies (
            chat_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            max_rounds INTEGER,
            stopped INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )


def _ensure_group_collab(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_collab_runs (
            run_id TEXT PRIMARY KEY,
            chat_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            mode TEXT,
            status TEXT NOT NULL,
            goal TEXT,
            plan_json TEXT,
            client_idempotency_key TEXT,
            created_by TEXT,
            failure_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS group_collab_steps (
            run_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            role TEXT,
            agent_id TEXT,
            task_id TEXT,
            status TEXT NOT NULL,
            instruction TEXT,
            dispatch_claimed_at TEXT,
            PRIMARY KEY (run_id, step_index)
        )
        """
    )


def _chat(tenant_id, chat_id, auth):
    return gc._get_chat_or_404(tenant_id, chat_id, agent_id=gc._acting_agent_id(auth))


def _clean_text(value, what, max_length):
    if not isinstance(value, str):
        raise ValueError("%s must be a string" % what)
    cleaned = clean_surrogates(value.strip())
    if not cleaned:
        raise ValueError("%s must not be empty" % what)
    if len(cleaned) > max_length:
        raise ValueError("%s must be at most %d characters" % (what, max_length))
    return cleaned


def _final_view(chat_id, row):
    row = _row_dict(row)
    return {
        "chat_id": chat_id,
        "text": _s(row.get("text")),
        "sealed": True,
        "sealed_by": _s(row.get("sealed_by")),
        "sealed_at": _s(row.get("sealed_at")),
        "acked_at": _s(row.get("acked_at")),
    }


def _goal_view(chat_id, row):
    row = _row_dict(row)
    return {
        "chat_id": chat_id,
        "goal": _s(row.get("goal")),
        "updated_by": _s(row.get("updated_by")),
        "updated_at": _s(row.get("updated_at")),
    }


def _policy_view(chat_id, row):
    row = _row_dict(row)
    max_rounds = row.get("max_rounds")
    if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
        max_rounds = None
    stopped = row.get("stopped")
    return {
        "chat_id": chat_id,
        "max_rounds": max_rounds,
        "stopped": bool(stopped),
    }


# ---------------------------------------------------------------------------
# mechanism 4: delivery send states + idempotent resend
# ---------------------------------------------------------------------------

def send_state(status):
    """Map a delivery status to the operator-facing three-state label.

    pending -> "sending", acked -> "accepted", undelivered -> "failed",
    notice -> "accepted" (the ledger row already landed), anything else
    (including None and non-strings) -> "failed". Never raises.

    Display vs action differ on purpose for unknown statuses: they
    read as "failed" here, but resend_delivery only re-arms a row
    whose stored status is exactly "undelivered", so an unknown
    status is a resend no-op (stored=False, row unchanged) rather
    than a guessed retry.
    """
    try:
        if not isinstance(status, str):
            return "failed"
        return _SEND_STATE_MAP.get(status, "failed")
    except Exception:
        return "failed"


def with_send_state(row):
    """Return a dict copy of *row* with a ``send_state`` key added."""
    if row is None:
        return None
    base = _row_dict(row)
    base["send_state"] = send_state(base.get("status"))
    return base


def resend_delivery(tenant_id, delivery_id):
    """Re-arm an undelivered delivery with a compare-and-set update.

    Returns ``(row_with_send_state, stored_bool)`` or ``(None, False)``
    when the delivery is unknown or belongs to another tenant. acked /
    notice / pending rows are no-ops, and so is any unknown status
    (it displays as send_state "failed" but is not guessed into a
    retry); only a row still marked ``undelivered`` is flipped back
    to ``pending`` at urgent level.
    """
    with db.connect() as conn:
        _ensure(conn)
        row = _row_dict(
            conn.execute(
                "SELECT * FROM deliveries WHERE delivery_id = ? AND tenant_id = ?",
                (delivery_id, tenant_id),
            ).fetchone()
        )
        if not row:
            return None, False
        status = row.get("status")
        if status == "undelivered":
            now = db.now_iso()
            cur = conn.execute(
                """
                UPDATE deliveries
                   SET status = 'pending',
                       attempts = 1,
                       next_retry_at = ?,
                       last_attempt_at = ?,
                       updated_at = ?,
                       level = 'urgent'
                 WHERE delivery_id = ?
                   AND tenant_id = ?
                   AND status = 'undelivered'
                """,
                (now, now, now, delivery_id, tenant_id),
            )
            stored = cur.rowcount == 1
            conn.commit()
            fresh = _row_dict(
                conn.execute(
                    "SELECT * FROM deliveries WHERE delivery_id = ? AND tenant_id = ?",
                    (delivery_id, tenant_id),
                ).fetchone()
            )
            return with_send_state(fresh or row), stored
        return with_send_state(row), False


# ---------------------------------------------------------------------------
# mechanism 3 (part one): room goal strip
# ---------------------------------------------------------------------------

def set_goal(tenant_id, chat_id, goal, auth):
    _chat(tenant_id, chat_id, auth)
    cleaned = _clean_text(goal, "goal", GOAL_MAX_LENGTH)
    now = db.now_iso()
    updated_by = gc._acting_agent_id(auth) or "console"
    with db.connect() as conn:
        _ensure(conn)
        conn.execute(
            """
            INSERT INTO room_goals (chat_id, tenant_id, goal, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                goal = excluded.goal,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (chat_id, tenant_id, cleaned, updated_by, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT goal, updated_by, updated_at FROM room_goals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    return _goal_view(chat_id, row)


def get_goal(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT goal, updated_by, updated_at FROM room_goals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    if row is None:
        return {"chat_id": chat_id, "goal": None, "updated_by": None, "updated_at": None}
    return _goal_view(chat_id, row)


# ---------------------------------------------------------------------------
# mechanism 2 (part one): [FINAL] consensus seal
# ---------------------------------------------------------------------------

def seal_final(tenant_id, chat_id, text, auth):
    _chat(tenant_id, chat_id, auth)
    cleaned = _clean_text(text, "final", FINAL_MAX_LENGTH)
    if cleaned[:len(_FINAL_PREFIX)].lower() == _FINAL_PREFIX.lower():
        cleaned = cleaned[len(_FINAL_PREFIX):].strip()
        if not cleaned:
            raise ValueError("final must not be empty after the [FINAL] prefix")
    sealed_by = gc._acting_agent_id(auth) or "console"
    now = db.now_iso()
    with db.connect() as conn:
        _ensure(conn)
        existing = _row_dict(
            conn.execute(
                "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
                (chat_id, tenant_id),
            ).fetchone()
        )
        if existing:
            if existing.get("text") == cleaned:
                return _final_view(chat_id, existing), False
            raise gc.GroupChatConflict("a different final is already sealed for this room")
        try:
            conn.execute(
                """
                INSERT INTO room_finals (chat_id, tenant_id, text, sealed_by, sealed_at, acked_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (chat_id, tenant_id, cleaned, sealed_by, now),
            )
        except sqlite3.IntegrityError:
            # Concurrent seal won the race: same text is the idempotent
            # duplicate, different text is the same 409 as above.
            conn.rollback()
            winner = _row_dict(
                conn.execute(
                    "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
                    (chat_id, tenant_id),
                ).fetchone()
            )
            if winner and winner.get("text") == cleaned:
                return _final_view(chat_id, winner), False
            raise gc.GroupChatConflict(
                "a different final is already sealed for this room")
        conn.commit()
        row = conn.execute(
            "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    return _final_view(chat_id, row), True


def get_final(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    if row is None:
        return {
            "chat_id": chat_id,
            "text": None,
            "sealed": False,
            "sealed_by": None,
            "sealed_at": None,
            "acked_at": None,
        }
    return _final_view(chat_id, row)


def ack_final(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
        if row is None:
            raise gc.GroupChatNotFound("no final sealed for this room")
        if row["acked_at"]:
            return _final_view(chat_id, row), False
        now = db.now_iso()
        cur = conn.execute(
            """
            UPDATE room_finals
               SET acked_at = ?
             WHERE chat_id = ?
               AND tenant_id = ?
               AND acked_at IS NULL
            """,
            (now, chat_id, tenant_id),
        )
        stored = cur.rowcount == 1
        conn.commit()
        fresh = conn.execute(
            "SELECT text, sealed_by, sealed_at, acked_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    return _final_view(chat_id, fresh or row), stored


def unseal_final(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        cur = conn.execute(
            "DELETE FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        )
        deleted = cur.rowcount
        conn.commit()
    return deleted == 1


def export_final_markdown(tenant_id, chat_id, auth):
    chat = _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = _row_dict(
            conn.execute(
                "SELECT text, sealed_by, sealed_at FROM room_finals WHERE chat_id = ? AND tenant_id = ?",
                (chat_id, tenant_id),
            ).fetchone()
        )
    if not row:
        raise gc.GroupChatNotFound("no final sealed for this room")
    name = _s(chat.get("name")) or chat_id
    return (
        "# %s - FINAL\n\n%s\n\n- sealed_by: %s\n- sealed_at: %s\n"
        % (name, _s(row.get("text")), _s(row.get("sealed_by")), _s(row.get("sealed_at")))
    )


# ---------------------------------------------------------------------------
# mechanism 2 (part two): relay round cap, one-click stop
# ---------------------------------------------------------------------------

def get_relay_policy(tenant_id, chat_id, auth):
    _chat(tenant_id, chat_id, auth)
    with db.connect() as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT max_rounds, stopped FROM room_relay_policies WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
    if row is None:
        return {"chat_id": chat_id, "max_rounds": None, "stopped": False}
    return _policy_view(chat_id, row)


def set_relay_policy(tenant_id, chat_id, max_rounds, stopped, auth,
                     fields_set=None):
    """Set the room relay policy, partial-update style.

    ``fields_set`` names the fields the caller actually sent (the
    route passes the request model's fields_set). A field that was
    not sent keeps its current value: ``{max_rounds: 5}`` must not
    clear a stopped room and ``{stopped: true}`` must not clear the
    round cap. Explicit ``max_rounds: null`` clears the cap. Illegal
    shapes (non-int cap, non-bool stopped incl. "yes"/1/null) raise
    before anything is written, so the stored policy is unchanged.
    Direct callers that pass no fields_set get the legacy full
    update of both fields."""
    _chat(tenant_id, chat_id, auth)
    if fields_set is None:
        fields_set = {"max_rounds", "stopped"}
    if "max_rounds" in fields_set and max_rounds is not None:
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
            raise ValueError("max_rounds must be None or an integer")
        if max_rounds < 1 or max_rounds > MAX_ROUNDS_LIMIT:
            raise ValueError("max_rounds must be between 1 and %d" % MAX_ROUNDS_LIMIT)
    if "stopped" in fields_set and not isinstance(stopped, bool):
        raise ValueError("stopped must be a bool")
    now = db.now_iso()
    updated_by = gc._acting_agent_id(auth) or "console"
    with db.connect() as conn:
        _ensure(conn)
        conn.commit()
        # Serialize the read-merge-write so two concurrent partial
        # updates cannot lose each other's field.
        conn.execute("BEGIN IMMEDIATE")
        existing = _row_dict(
            conn.execute(
                "SELECT max_rounds, stopped FROM room_relay_policies "
                "WHERE chat_id = ? AND tenant_id = ?",
                (chat_id, tenant_id),
            ).fetchone()
        )
        if "max_rounds" not in fields_set:
            max_rounds = existing.get("max_rounds")
            if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
                max_rounds = None
        if "stopped" not in fields_set:
            stopped = bool(existing.get("stopped"))
        conn.execute(
            """
            INSERT INTO room_relay_policies (chat_id, tenant_id, max_rounds, stopped, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                max_rounds = excluded.max_rounds,
                stopped = excluded.stopped,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (chat_id, tenant_id, max_rounds, 1 if stopped else 0, updated_by, now),
        )
        row = conn.execute(
            "SELECT max_rounds, stopped FROM room_relay_policies WHERE chat_id = ? AND tenant_id = ?",
            (chat_id, tenant_id),
        ).fetchone()
        conn.commit()
    return _policy_view(chat_id, row)


def check_run_allowed(tenant_id, chat_id, step_count, conn=None):
    """Raise if the room's relay policy forbids another run step.

    The caller is assumed to have already validated chat existence.
    """
    if conn is not None:
        _ensure(conn)
        row = _row_dict(
            conn.execute(
                "SELECT max_rounds, stopped FROM room_relay_policies WHERE chat_id = ? AND tenant_id = ?",
                (chat_id, tenant_id),
            ).fetchone()
        )
    else:
        with db.connect() as own:
            _ensure(own)
            row = _row_dict(
                own.execute(
                    "SELECT max_rounds, stopped FROM room_relay_policies WHERE chat_id = ? AND tenant_id = ?",
                    (chat_id, tenant_id),
                ).fetchone()
            )
    if not row:
        return
    if row.get("stopped"):
        raise gc.GroupChatConflict("relay stopped for this room")
    max_rounds = row.get("max_rounds")
    if isinstance(max_rounds, int) and not isinstance(max_rounds, bool):
        if step_count > max_rounds:
            raise ValueError(
                "relay round cap exceeded: step_count %d is greater than max_rounds %d"
                % (step_count, max_rounds)
            )


def stop_run(tenant_id, chat_id, run_id, auth):
    _chat(tenant_id, chat_id, auth)
    now = db.now_iso()
    updated_by = gc._acting_agent_id(auth) or "console"
    with db.connect() as conn:
        _ensure(conn)
        _ensure_group_collab(conn)
        conn.commit()
        # Serialize stop against reconcile claims/completion so the
        # CAS below and the step cancellation are one atomic decision.
        conn.execute("BEGIN IMMEDIATE")
        run = _row_dict(
            conn.execute(
                """
                SELECT run_id, status, client_idempotency_key
              FROM group_collab_runs
                 WHERE run_id = ? AND chat_id = ? AND tenant_id = ?
                """,
                (run_id, chat_id, tenant_id),
            ).fetchone()
        )
        if not run:
            conn.rollback()
            raise gc.GroupChatNotFound("run not found for this room")
        stopped_steps = 0
        dispatching_indexes = []
        # CAS running -> stopped with the rowcount checked: only the
        # caller that actually made the transition cancels steps. A
        # run that concurrently completed keeps its real status and
        # its steps; the return value below is re-read, never
        # assumed to be "stopped".
        cur = conn.execute(
            """
            UPDATE group_collab_runs
               SET status = 'stopped',
                   failure_reason = 'stopped_by_owner',
                   updated_at = ?
             WHERE run_id = ? AND status = 'running'
            """,
            (now, run_id),
        )
        if cur.rowcount == 1:
            # Dispatching steps may already have a task behind the
            # claim (crash-then-stop): remember them so the task is
            # disposed after commit, and keep dispatch_claimed_at
            # as the marker a later reconcile recovery scans for.
            # Pending steps never claimed: clear any stamp.
            dispatching_indexes = [
                r[0] for r in conn.execute(
                    "SELECT step_index FROM group_collab_steps "
                    "WHERE run_id = ? AND task_id IS NULL "
                    "AND status = 'dispatching'", (run_id,)).fetchall()
            ]
            cur = conn.execute(
                """
                UPDATE group_collab_steps
                   SET status = 'cancelled',
                       dispatch_claimed_at = CASE
                           WHEN status = 'dispatching'
                           THEN dispatch_claimed_at ELSE NULL END
                 WHERE run_id = ?
                   AND task_id IS NULL
                   AND status IN ('pending', 'dispatching')
                """,
                (run_id,),
            )
            stopped_steps = cur.rowcount
        existing = _row_dict(
            conn.execute(
                "SELECT max_rounds FROM room_relay_policies WHERE chat_id = ? AND tenant_id = ?",
                (chat_id, tenant_id),
            ).fetchone()
        )
        max_rounds = existing.get("max_rounds") if existing else None
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int):
            max_rounds = None
        conn.execute(
            """
            INSERT INTO room_relay_policies (chat_id, tenant_id, max_rounds, stopped, updated_by, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                max_rounds = excluded.max_rounds,
                stopped = 1,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (chat_id, tenant_id, max_rounds, updated_by, now),
        )
        # Re-read the run's actual status inside the same transaction:
        # "stopped" only when the CAS above really transitioned it,
        # otherwise whatever terminal state won the race.
        actual = _row_dict(
            conn.execute(
                "SELECT status FROM group_collab_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        )
        status = actual.get("status") or run.get("status")
        conn.commit()
    # Dispose claim-then-created tasks outside the stop transaction
    # (guard: never a task the step actually bound). Failure is
    # logged inside _dispose_orphan_task and never masks stop; the
    # kept dispatch_claimed_at marker lets reconcile recovery retry.
    if dispatching_indexes:
        try:
            from app import group_collab as _collab
            from app import orchestration as _orch

            for index in dispatching_indexes:
                task = _orch.find_dispatched_task(
                    tenant_id,
                    _collab._step_key(
                        chat_id, run.get("client_idempotency_key"), index))
                if task and _collab._bound_task_id(
                        run_id, index) != task["task_id"]:
                    _collab._dispose_orphan_task(
                        task["task_id"], "collab_run_stopped")
        except Exception:
            pass
    return {
        "run_id": run_id,
        "chat_id": chat_id,
        "status": status,
        "stopped_steps": int(stopped_steps),
        "relay_stopped": True,
    }


# ---------------------------------------------------------------------------
# mechanism 1: needs-you unified queue
# ---------------------------------------------------------------------------

def needs_you(tenant_id, limit=50):
    """Priority attention queue. ``counts`` are exact COUNT queries,
    never derived from a truncated item list; ``limit`` bounds only
    the returned items (each kind fetches at most ``limit`` earliest
    rows, which is all the final priority slice can contain)."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    limit = max(1, min(200, limit))

    counts = {
        "approval": 0,
        "delivery_failed": 0,
        "final": 0,
        "unread": 0,
        "total": 0,
    }
    items = []

    with db.connect() as conn:
        _ensure(conn)
        counts["approval"] = conn.execute(
            "SELECT COUNT(*) FROM approvals "
            "WHERE tenant_id = ? AND status = 'pending'",
            (tenant_id,),
        ).fetchone()[0]
        approval_rows = conn.execute(
            "SELECT approval_id, operation, reason, target, created_at "
            "FROM approvals WHERE tenant_id = ? AND status = 'pending' "
            "ORDER BY created_at, approval_id LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
        counts["delivery_failed"] = conn.execute(
            "SELECT COUNT(*) FROM deliveries "
            "WHERE tenant_id = ? AND status = 'undelivered'",
            (tenant_id,),
        ).fetchone()[0]
        delivery_rows = conn.execute(
            "SELECT delivery_id, task_id, recipient_agent_id, kind, "
            "ref_id, attempts, updated_at FROM deliveries "
            "WHERE tenant_id = ? AND status = 'undelivered' "
            "ORDER BY updated_at, delivery_id LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
        counts["final"] = conn.execute(
            "SELECT COUNT(*) FROM room_finals "
            "WHERE tenant_id = ? AND acked_at IS NULL",
            (tenant_id,),
        ).fetchone()[0]
        final_rows = conn.execute(
            "SELECT chat_id, text, sealed_at FROM room_finals "
            "WHERE tenant_id = ? AND acked_at IS NULL "
            "ORDER BY sealed_at, chat_id LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
        conn.commit()

    for row in approval_rows:
        row = _row_dict(row)
        approval_id = _s(row.get("approval_id")) or ""
        operation = _s(row.get("operation")) or ""
        detail = row.get("reason") or row.get("target")
        items.append(
            {
                "kind": "approval",
                "priority": 1,
                "id": approval_id,
                "title": "Approval: %s" % operation,
                "detail": _s(detail) or "",
                "created_at": _s(row.get("created_at")),
                "link": "/approvals/%s" % approval_id,
            }
        )

    for row in delivery_rows:
        row = _row_dict(row)
        recipient_agent_id = row.get("recipient_agent_id")
        agent = db.get_agent(recipient_agent_id) if recipient_agent_id else None
        agent = _row_dict(agent)
        recipient = _s(agent.get("name")) or _s(recipient_agent_id) or ""
        kind = _s(row.get("kind")) or ""
        ref_id = _s(row.get("ref_id")) or ""
        attempts = row.get("attempts")
        try:
            attempts = int(attempts)
        except Exception:
            attempts = 0
        items.append(
            {
                "kind": "delivery_failed",
                "priority": 2,
                "id": _s(row.get("delivery_id")) or "",
                "title": "Delivery failed to %s" % recipient,
                "detail": "%s %s after %d attempts" % (kind, ref_id, attempts),
                "created_at": _s(row.get("updated_at")),
                "link": "/tasks/%s" % (_s(row.get("task_id")) or ""),
                "send_state": "failed",
            }
        )

    for row in final_rows:
        row = _row_dict(row)
        chat_id = _s(row.get("chat_id")) or ""
        text = _s(row.get("text")) or ""
        items.append(
            {
                "kind": "final",
                "priority": 3,
                "id": chat_id,
                "title": "Room final awaiting ack",
                "detail": text[:120],
                "created_at": _s(row.get("sealed_at")),
                "link": "/group-chats/%s/final" % chat_id,
            }
        )

    inbox = db.inbox_unread(tenant_id) or {}
    for agent_row in inbox.get("agents", []) or []:
        agent_row = _row_dict(agent_row)
        unread = agent_row.get("unread") or 0
        try:
            unread = int(unread)
        except Exception:
            unread = 0
        if unread <= 0:
            continue
        counts["unread"] += 1
        agent_id = _s(agent_row.get("agent_id")) or ""
        high_priority = agent_row.get("high_priority")
        items.append(
            {
                "kind": "unread",
                "priority": 4,
                "id": agent_id,
                "title": "%d unread from %s" % (unread, agent_id),
                "detail": "high_priority=%s" % (high_priority,),
                "created_at": _s(agent_row.get("latest_at")),
                "link": "/inbox/unread",
            }
        )

    counts["total"] = (
        counts["approval"]
        + counts["delivery_failed"]
        + counts["final"]
        + counts["unread"]
    )

    items.sort(key=lambda item: (item["priority"], item.get("created_at") or "", str(item.get("id") or "")))
    items = items[:limit]

    working_now = []
    open_tasks = []
    for task in db.list_tasks(tenant_id=tenant_id, limit=None):
        task = _row_dict(task)
        if task.get("status") in gc.OPEN_STATUSES:
            open_tasks.append(task)
    open_tasks.sort(key=lambda task: task.get("updated_at") or "", reverse=True)
    for task in open_tasks[:20]:
        task_id = _s(task.get("task_id")) or ""
        working_now.append(
            {
                "task_id": task_id,
                "agent_id": _s(task.get("agent_id")),
                "status": _s(task.get("status")),
                "title": _s(task.get("title")),
                "updated_at": _s(task.get("updated_at")),
                "link": "/tasks/%s" % task_id,
            }
        )

    return {"items": items, "counts": counts, "working_now": working_now}


# ---------------------------------------------------------------------------
# mechanism 3 (part two): room goal strip + artifacts gallery
# ---------------------------------------------------------------------------

def room_strip(tenant_id, chat_id, auth):
    chat = _chat(tenant_id, chat_id, auth)
    goal_view = get_goal(tenant_id, chat_id, auth) or {}
    goal = _s(goal_view.get("goal"))
    final = get_final(tenant_id, chat_id, auth)
    relay_policy = get_relay_policy(tenant_id, chat_id, auth)

    member_rows = [_row_dict(r) for r in (db.list_group_chat_members(chat_id) or [])]
    task_rows = [_row_dict(r) for r in (db.list_group_chat_tasks(chat_id) or [])]

    task_cache = {}
    mappings = []
    for row in task_rows:
        task_id = _s(row.get("task_id"))
        agent_id = _s(row.get("agent_id"))
        kind = _s(row.get("kind"))
        group_message_id = _s(row.get("group_message_id"))
        task = None
        if task_id:
            if task_id not in task_cache:
                raw_task = db.get_task(task_id)
                task_cache[task_id] = (
                    _row_dict(raw_task) if raw_task is not None else None
                )
            task = task_cache[task_id]
        mappings.append({
            "task_id": task_id,
            "agent_id": agent_id,
            "kind": kind,
            "group_message_id": group_message_id,
            "task": task,
        })

    # Blocked state is decided by a targeted query (recipient in
    # this room's members AND task mapped into this room), never by
    # scanning a truncated undelivered list: an old bulk of
    # undelivered rows must not push the blocking row out of view.
    undelivered_by_recipient = {}
    member_ids = sorted({
        _s(r.get("agent_id")) for r in member_rows
        if _s(r.get("status")) == "member" and _s(r.get("agent_id"))
    })
    mapped_task_ids = sorted({
        m["task_id"] for m in mappings if m["task_id"]
    })
    if member_ids and mapped_task_ids:
        with db.connect() as conn:
            for i in range(0, len(member_ids), 400):
                member_chunk = member_ids[i:i + 400]
                for j in range(0, len(mapped_task_ids), 400):
                    task_chunk = mapped_task_ids[j:j + 400]
                    rows = conn.execute(
                        "SELECT DISTINCT recipient_agent_id, task_id "
                        "FROM deliveries WHERE tenant_id = ? "
                        "AND status = 'undelivered' "
                        "AND recipient_agent_id IN (%s) "
                        "AND task_id IN (%s)" % (
                            ",".join("?" for _ in member_chunk),
                            ",".join("?" for _ in task_chunk)),
                        (tenant_id, *member_chunk, *task_chunk),
                    ).fetchall()
                    for row in rows:
                        row = _row_dict(row)
                        recipient = _s(row.get("recipient_agent_id"))
                        task_id = _s(row.get("task_id"))
                        if recipient and task_id:
                            undelivered_by_recipient.setdefault(
                                recipient, set()).add(task_id)
            conn.commit()

    members = []
    counts = {
        "members": 0,
        "working": 0,
        "queued": 0,
        "blocked": 0,
        "artifacts": 0,
    }

    for row in member_rows:
        if _s(row.get("status")) != "member":
            continue
        agent_id = _s(row.get("agent_id"))
        if not agent_id:
            continue
        member_maps = [m for m in mappings if m["agent_id"] == agent_id]
        open_task_ids = []
        statuses = []
        mapped_task_ids = set()
        for m in member_maps:
            mapped_task_ids.add(m["task_id"])
            task = m["task"]
            if task is None:
                continue
            status = _s(task.get("status"))
            statuses.append(status)
            if status in gc.OPEN_STATUSES:
                open_task_ids.append(m["task_id"])
        blocked_ids = undelivered_by_recipient.get(agent_id, set())
        # Blocked = an undelivered delivery addressed to this member
        # about any task mapped into this room (the task itself may
        # belong to another member, e.g. a wake about their step).
        all_mapped_ids = {m["task_id"] for m in mappings}
        is_blocked = bool(blocked_ids & all_mapped_ids)
        if "working" in statuses:
            state = "working"
        elif "submitted" in statuses:
            state = "queued"
        elif is_blocked:
            state = "blocked"
        else:
            state = "idle"
        members.append({
            "agent_id": agent_id,
            "name": _s(gc._display_name(agent_id)),
            "state": state,
            "open_task_ids": open_task_ids,
        })
        counts["members"] += 1
        if state in ("working", "queued", "blocked"):
            counts[state] += 1

    artifacts_out = []
    for m in mappings:
        task = m["task"]
        if task is None:
            continue
        agent_id = m["agent_id"]
        agent_name = _s(gc._display_name(agent_id))
        task_id = m["task_id"]
        kind = m["kind"]
        group_message_id = m["group_message_id"]
        for art in artifact_service.list_artifacts(task) or []:
            a = {
                k: (_s(v) if isinstance(v, str) else v)
                for k, v in _row_dict(art).items()
            }
            status = _s(a.get("status"))
            if (status or "").lower() != "completed":
                continue
            artifact_id = _s(a.get("artifact_id"))
            created_at = _s(a.get("created_at"))
            a["artifact_id"] = artifact_id
            a["status"] = status
            a["created_at"] = created_at
            link = f"/tasks/{task_id}/artifacts/{artifact_id}"
            source_link = (
                f"/group-chats/{chat_id}/timeline#{group_message_id}"
                if group_message_id else link
            )
            a.update({
                "agent_id": agent_id,
                "agent_name": agent_name,
                "task_kind": kind,
                "group_message_id": group_message_id,
                "link": link,
                "source_link": source_link,
            })
            artifacts_out.append(a)

    artifacts_out.sort(
        key=lambda a: (a.get("created_at") or "", a.get("artifact_id") or "")
    )
    counts["artifacts"] = len(artifacts_out)

    return {
        "chat_id": _s(chat_id),
        "name": _s(chat.get("name")),
        "goal": goal,
        "final": final,
        "relay_policy": relay_policy,
        "members": members,
        "artifacts": artifacts_out,
        "counts": counts,
    }