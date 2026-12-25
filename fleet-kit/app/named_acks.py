"""Taskflow step 2 (#zp39yv N5+N6): named-mention ack ledger + presence.

Design: octopus-taskflow-step2-design-20261222.md (wuse pre-review PASS,
sha256 f03f682a...). Two tables, both empty on deploy, no backfill:

- named_acks: one row per (tenant, channel, message_ref, named_for)
  [B3]. Only precise mentions are booked: @all expansion and plain
  broadcast never book, the sender never books itself. A row is settled
  only by the named agent's own ack or its reply to the original post;
  read/delivered never settles. Sweep ladder: 30m remind once
  (reminded_at CAS [B1]), 60m escalate to the lead with roster fallback
  [B7], 7d expire (late ack still settles, marked late [B6]).
- fleet_presence: (tenant, role) [B5], reported by the agent's own key
  only [B4], separate from the lease heartbeat (reporting presence
  never renews a lease). The roster of who exists is the Hub registry
  of Active agents (muse 2026-12-22), grouped core-six vs the rest;
  AI_FLEET_ROSTER is only the substitute chain. Never-reported members
  read not_connected; stale (>30m) reads lost, judged by sweep/view,
  never self-reported.

All input shapes are validated in this normalization layer [B9]:
bad shapes raise NamedAckError(422) and write nothing.
"""
import json
import re
from datetime import datetime, timedelta, timezone

from app import storage as db
from app.hub_upgrade_integration import guard_create, onboarding_defaults
from app.mentions import is_all_alias, strip_non_mention_spans

CORE_SIX = ("guse", "muse", "xuse", "wuse", "yuse", "zuse")
PRESENCE_STATES = frozenset({"working", "blocked", "idle", "done", "lost"})
REMIND_AFTER = timedelta(minutes=30)
ESCALATE_AFTER = timedelta(minutes=60)
EXPIRE_AFTER = timedelta(days=7)
PRESENCE_LOST_AFTER = timedelta(minutes=30)
PRESENCE_MERGE_WINDOW = timedelta(seconds=10)
# Client clock skew allowance; a presence `at` further in the future
# is rejected, else the row would never read lost [review B-3].
PRESENCE_MAX_FUTURE_SKEW = timedelta(minutes=5)
CHANNELS = frozenset({"hub", "crosswalk_mirror"})

_DDL = """
CREATE TABLE IF NOT EXISTS named_acks (
    tenant_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    message_ref TEXT NOT NULL,
    named_for TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'open',
    ack_kind TEXT,
    late INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    acked_at TEXT,
    wake_sent_at TEXT,
    reminded_at TEXT,
    escalated_at TEXT,
    PRIMARY KEY (tenant_id, channel, message_ref, named_for)
);
CREATE INDEX IF NOT EXISTS idx_named_acks_open
    ON named_acks (tenant_id, state, created_at);
CREATE TABLE IF NOT EXISTS fleet_presence (
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL,
    state TEXT NOT NULL,
    at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (tenant_id, role)
);
"""


class NamedAckError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _now(now=None):
    return now or datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _parse_ts(value, field):
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise NamedAckError(422, f"{field} must be an ISO timestamp")
    else:
        raise NamedAckError(422, f"{field} must be an ISO timestamp")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def ensure_tables(conn):
    conn.executescript(_DDL)


# ---------- registry / parsing [B8] ----------

def registry(tenant_id):
    """Active agents of the tenant: {agent_id: row}. The presence and
    @-parse roster authority; AI_FLEET_ROSTER is not consulted here."""
    out = {}
    for row in db.list_agents(tenant_id=tenant_id):
        if row.get("status") == "Active":
            out[row["agent_id"]] = row
    return out


def _alias_map(reg):
    m = {}
    for agent_id, row in reg.items():
        m[agent_id.lower()] = agent_id
        name = (row.get("name") or "").strip().lower()
        if name:
            m.setdefault(name, agent_id)
    return m


_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.\-])@([A-Za-z0-9_.\-]+)")


def parse_text_mentions(text, reg):
    """@tokens in text resolved against the registry alias map [B8].
    Returns (resolved agent_ids, unresolved tokens). @all aliases are
    neither: broadcast never books."""
    aliases = _alias_map(reg)
    resolved, unresolved = [], []
    for tok in _TOKEN_RE.findall(strip_non_mention_spans(text or "")):
        if is_all_alias(tok):
            continue
        hit = aliases.get(tok.lower())
        if hit:
            if hit not in resolved:
                resolved.append(hit)
        elif tok not in unresolved:
            unresolved.append(tok)
    return resolved, unresolved


def _ledger(conn, tenant_id, event_type, actor, detail, key):
    db.insert_ledger_in_txn(
        conn, tenant_id=tenant_id, task_id="fleet", event_type=event_type,
        actor=actor or "", detail=detail, idempotency_key=key)


# ---------- booking ----------

def _validate_channel(channel):
    """[B9/review B-1] channel must be a known string; dict/list/int
    are 422 here, never a 500 from set membership or SQL binding."""
    if not isinstance(channel, str) or channel not in CHANNELS:
        raise NamedAckError(422, "channel must be one of hub/crosswalk_mirror")
    return channel


def _validate_str(value, field, *, required=True):
    """[B9/review B-2] single-string fields (named_for, message_ref,
    reason, ...): dict/list/int/bool are 422, never bound into SQL."""
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value):
        raise NamedAckError(422, f"{field} must be a non-empty string")
    return value


def _validate_mentions_shape(mentions):
    """[B9] mentions must be a list of strings when present."""
    if mentions is None:
        return []
    if not isinstance(mentions, list) or any(
            not isinstance(m, str) for m in mentions):
        raise NamedAckError(422, "mentions must be an array of strings")
    return mentions


def record_named(tenant_id, *, channel, message_ref, sender, named_for,
                 created_at=None, wake=True, now=None):
    """Book precise mentions. Idempotent on the unique key [B3];
    sender and duplicates never book. Returns booked agent_ids."""
    channel = _validate_channel(channel)
    message_ref = _validate_str(message_ref, "message_ref")
    sender = _validate_str(sender, "sender", required=False)
    named_for = _validate_mentions_shape(named_for)
    created = _parse_ts(created_at, "created_at") if created_at else _now(now)
    booked = []
    with db.connect() as conn:
        ensure_tables(conn)
        for agent_id in named_for:
            if not agent_id or agent_id == sender or agent_id in booked:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO named_acks (tenant_id, channel, "
                "message_ref, named_for, sender, state, created_at, "
                "wake_sent_at) VALUES (?,?,?,?,?,'open',?,?)",
                (tenant_id, channel, message_ref, agent_id, sender or "",
                 _iso(created), _iso(_now(now)) if wake else None))
            if cur.rowcount:
                booked.append(agent_id)
                _ledger(conn, tenant_id, "named_ack.booked", sender,
                        {"channel": channel, "message_ref": message_ref,
                         "named_for": agent_id},
                        f"named-ack:{tenant_id}:{channel}:{message_ref}:{agent_id}:booked")
        conn.commit()
    return booked


def book_group_message(tenant_id, *, message_ref, sender, text,
                       structured_mentions, member_ids=None, now=None):
    """Hub group/DM send hook: precise structured mentions plus text
    @tokens resolved against the registry [B8]. @all expansion is the
    caller's delivery concern and never books here. Unresolved @tokens
    are ledgered, not booked. Returns booked agent_ids."""
    structured = _validate_mentions_shape(structured_mentions)
    reg = registry(tenant_id)
    precise = [m for m in structured if not is_all_alias(m)]
    from_text, unresolved = parse_text_mentions(text, reg)
    named = list(dict.fromkeys(precise + from_text))
    if member_ids is not None:
        named = [a for a in named if a in member_ids]
    booked = record_named(tenant_id, channel="hub", message_ref=message_ref,
                          sender=sender, named_for=named, now=now)
    if unresolved:
        with db.connect() as conn:
            ensure_tables(conn)
            for tok in unresolved:
                _ledger(conn, tenant_id, "named_ack.parse_unresolved", sender,
                        {"message_ref": message_ref, "token": tok},
                        f"named-ack:{tenant_id}:hub:{message_ref}:unresolved:{tok}")
            conn.commit()
    return booked


# ---------- settling [B4][B6] ----------

def _row_view(r):
    d = dict(r)
    d["late"] = bool(d.get("late"))
    return d


def ack(tenant_id, *, auth_agent_id, channel, message_ref,
        claimed_agent_id=None, kind="ack", now=None):
    """Settle the caller's own row. Only the agent key itself counts
    [B4]: a claimed id that differs from the key is 403 and writes
    nothing. void -> 409; expired -> acked with late=1 [B6];
    already acked is idempotent."""
    if claimed_agent_id is not None:
        if not isinstance(claimed_agent_id, str):
            raise NamedAckError(422, "agent_id must be a string")
        if claimed_agent_id != auth_agent_id:
            raise NamedAckError(403, "ack only as yourself (agent key identity)")
    if not auth_agent_id:
        raise NamedAckError(403, "agent credential required")
    channel = _validate_channel(channel)
    message_ref = _validate_str(message_ref, "message_ref")
    kind = _validate_str(kind, "kind")
    at = _iso(_now(now))
    with db.connect() as conn:
        ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM named_acks WHERE tenant_id=? AND channel=? "
            "AND message_ref=? AND named_for=?",
            (tenant_id, channel, message_ref, auth_agent_id)).fetchone()
        if row is None:
            raise NamedAckError(404, "no named-ack row for this agent/post")
        state = row["state"]
        if state == "void":
            raise NamedAckError(409, "named-ack row is void")
        if state == "acked":
            return _row_view(row)
        late = 1 if state == "expired" else 0
        cur = conn.execute(
            "UPDATE named_acks SET state='acked', ack_kind=?, acked_at=?, "
            "late=? WHERE tenant_id=? AND channel=? AND message_ref=? "
            "AND named_for=? AND state IN ('open','expired')",
            (kind, at, late, tenant_id, channel, message_ref, auth_agent_id))
        if cur.rowcount:
            _ledger(conn, tenant_id,
                    "named_ack.late_ack" if late else "named_ack.acked",
                    auth_agent_id,
                    {"channel": channel, "message_ref": message_ref,
                     "ack_kind": kind, "late": bool(late)},
                    f"named-ack:{tenant_id}:{channel}:{message_ref}:{auth_agent_id}:acked")
        conn.commit()
        row = conn.execute(
            "SELECT * FROM named_acks WHERE tenant_id=? AND channel=? "
            "AND message_ref=? AND named_for=?",
            (tenant_id, channel, message_ref, auth_agent_id)).fetchone()
        return _row_view(row)


def void_message(tenant_id, *, channel, message_ref, reason="", actor="",
                 now=None):
    """Post deleted/withdrawn: open rows void; acked rows stay acked
    [B6]; expired stay expired. Returns rows voided."""
    channel = _validate_channel(channel)
    message_ref = _validate_str(message_ref, "message_ref")
    reason = _validate_str(reason, "reason", required=False)
    actor = _validate_str(actor, "actor", required=False)
    with db.connect() as conn:
        ensure_tables(conn)
        cur = conn.execute(
            "UPDATE named_acks SET state='void' WHERE tenant_id=? AND "
            "channel=? AND message_ref=? AND state='open'",
            (tenant_id, channel, message_ref))
        n = cur.rowcount
        _ledger(conn, tenant_id, "named_ack.void", actor,
                {"channel": channel, "message_ref": message_ref,
                 "reason": reason, "voided": n},
                f"named-ack:{tenant_id}:{channel}:{message_ref}:void:{_iso(_now(now))}")
        conn.commit()
    return n


def void_one(tenant_id, *, channel, message_ref, named_for, reason="",
             actor="", now=None):
    """Lead void of a single row (the only lead override; lead may not
    ack for someone else [B4])."""
    channel = _validate_channel(channel)
    message_ref = _validate_str(message_ref, "message_ref")
    named_for = _validate_str(named_for, "named_for")
    reason = _validate_str(reason, "reason", required=False)
    actor = _validate_str(actor, "actor", required=False)
    with db.connect() as conn:
        ensure_tables(conn)
        cur = conn.execute(
            "UPDATE named_acks SET state='void' WHERE tenant_id=? AND "
            "channel=? AND message_ref=? AND named_for=? AND state='open'",
            (tenant_id, channel, message_ref, named_for))
        n = cur.rowcount
        _ledger(conn, tenant_id, "named_ack.void", actor,
                {"channel": channel, "message_ref": message_ref,
                 "named_for": named_for, "reason": reason, "voided": n},
                f"named-ack:{tenant_id}:{channel}:{message_ref}:{named_for}:void:{_iso(_now(now))}")
        conn.commit()
    return n


def edit_message(tenant_id, *, channel, message_ref, sender, new_named,
                 edited_at=None, now=None):
    """[B6] Edit transitions: newly named book from edit time; removed
    names void while open; acked never rolls back."""
    channel = _validate_channel(channel)
    message_ref = _validate_str(message_ref, "message_ref")
    new_named = _validate_mentions_shape(new_named)
    at = _parse_ts(edited_at, "edited_at") if edited_at else _now(now)
    with db.connect() as conn:
        ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM named_acks WHERE tenant_id=? AND channel=? "
            "AND message_ref=?", (tenant_id, channel, message_ref)).fetchall()
        existing = {r["named_for"]: r for r in rows}
        for agent_id, r in existing.items():
            if agent_id not in new_named and r["state"] == "open":
                conn.execute(
                    "UPDATE named_acks SET state='void' WHERE tenant_id=? "
                    "AND channel=? AND message_ref=? AND named_for=? "
                    "AND state='open'",
                    (tenant_id, channel, message_ref, agent_id))
                _ledger(conn, tenant_id, "named_ack.void", sender,
                        {"channel": channel, "message_ref": message_ref,
                         "named_for": agent_id, "reason": "edit_removed"},
                        f"named-ack:{tenant_id}:{channel}:{message_ref}:{agent_id}:edit-void:{_iso(at)}")
        conn.commit()
    return record_named(tenant_id, channel=channel, message_ref=message_ref,
                        sender=sender, named_for=new_named, created_at=at,
                        now=now)


# ---------- Crosswalk mirror [B2][B9] ----------

def mirror(tenant_id, payload, *, now=None):
    """POST /fleet/named-acks/mirror. sender + original_at required
    [B2]; the ladder runs from original_at, so a late mirror lands
    directly on its rung at the next sweep."""
    if not isinstance(payload, dict):
        raise NamedAckError(422, "mirror payload must be an object")
    for k, v in payload.items():
        if isinstance(v, (dict,)) or (isinstance(v, list) and any(
                isinstance(x, (dict, list)) for x in v)):
            raise NamedAckError(422, f"mirror field {k} has a bad shape")
    message_ref = payload.get("message_ref") or payload.get("post_id")
    sender = payload.get("sender")
    original_at = payload.get("original_at")
    if not isinstance(message_ref, str) or not message_ref:
        raise NamedAckError(422, "message_ref is required")
    if not isinstance(sender, str) or not sender:
        raise NamedAckError(422, "sender is required")
    if original_at is None:
        raise NamedAckError(422, "original_at is required")
    created = _parse_ts(original_at, "original_at")
    text = payload.get("text") or ""
    if not isinstance(text, str):
        raise NamedAckError(422, "text must be a string")
    reg = registry(tenant_id)
    aliases = _alias_map(reg)
    named, unresolved = [], []
    for_field = payload.get("for") or payload.get("named_for") or []
    if isinstance(for_field, str):
        for_field = [for_field]
    for_field = _validate_mentions_shape(for_field)
    for raw in for_field:
        hit = aliases.get(raw.strip().lstrip("@").lower())
        if hit:
            named.append(hit)
        elif raw not in unresolved:
            unresolved.append(raw)
    from_text, text_unresolved = parse_text_mentions(text, reg)
    named = list(dict.fromkeys(named + from_text))
    unresolved += [t for t in text_unresolved if t not in unresolved]
    # Item7 wiring [B1]: per-named-agent guard key, NOT one whole-mirror
    # key. A whole-package key swallows expansion: subset {A} first, then
    # expanded {A,B} replayed as done and B never booked. Per-agent keys
    # book only the delta; same-set replay books []. record_named itself
    # is PK INSERT OR IGNORE, so a crash between record and guard-done
    # replays as a no-op record, never a double book. Pending (winner
    # still creating past wait) is a retryable 409 for that agent.
    booked, created_any = [], False
    for agent_id in named:
        if not agent_id or agent_id == sender:
            continue
        holder = {}
        def _book(agent_id=agent_id, holder=holder):
            holder["booked"] = record_named(
                tenant_id, channel="crosswalk_mirror",
                message_ref=message_ref, sender=sender,
                named_for=[agent_id], created_at=created, wake=False,
                now=now)
            return agent_id
        with db.connect() as conn:
            ensure_tables(conn)
            result_id, created_new = guard_create(
                conn, f"{tenant_id}:{message_ref}:{agent_id}",
                "crosswalk_mirror", "mirror", _book)
        if result_id is None:
            raise NamedAckError(409, "mirror booking in progress; retry")
        if created_new:
            created_any = True
            booked.extend(holder.get("booked", []))
    created_new = created_any
    if unresolved:
        with db.connect() as conn:
            ensure_tables(conn)
            for tok in unresolved:
                _ledger(conn, tenant_id, "named_ack.parse_unresolved", sender,
                        {"message_ref": message_ref, "token": tok,
                         "channel": "crosswalk_mirror"},
                        f"named-ack:{tenant_id}:crosswalk_mirror:{message_ref}:unresolved:{tok}")
            conn.commit()
    return {"booked": booked, "unresolved": unresolved,
            "message_ref": message_ref, "created_at": _iso(created),
            "idempotent_replay": not created_new}


# ---------- presence [B4][B5][B9] ----------

def report_presence(tenant_id, *, auth_agent_id, payload, now=None):
    """POST /fleet/presence. Own key only [B4]; never renews a lease.
    60s client cadence, 10s server merge window."""
    if not isinstance(payload, dict):
        raise NamedAckError(422, "presence payload must be an object")
    for k, v in payload.items():
        if isinstance(v, (dict, list)):
            raise NamedAckError(422, f"presence field {k} has a bad shape")
    claimed = payload.get("agent_id") or payload.get("role")
    if claimed is not None:
        if not isinstance(claimed, str):
            raise NamedAckError(422, "agent_id must be a string")
        if claimed != auth_agent_id:
            raise NamedAckError(403, "presence only as yourself (agent key identity)")
    if not auth_agent_id:
        raise NamedAckError(403, "agent credential required")
    state = payload.get("state")
    if state not in PRESENCE_STATES:
        raise NamedAckError(422, "state must be one of working/blocked/idle/done/lost")
    if state == "lost":
        raise NamedAckError(422, "lost is judged by the system, never self-reported")
    source = payload.get("source")
    if not isinstance(source, str) or not source:
        raise NamedAckError(422, "source is required")
    at = _parse_ts(payload["at"], "at") if payload.get("at") else _now(now)
    if at > _now(now) + PRESENCE_MAX_FUTURE_SKEW:
        raise NamedAckError(422, "at must not be in the future")
    with db.connect() as conn:
        ensure_tables(conn)
        prev = conn.execute(
            "SELECT * FROM fleet_presence WHERE tenant_id=? AND role=?",
            (tenant_id, auth_agent_id)).fetchone()
        merged = False
        if prev is not None:
            prev_at = _parse_ts(prev["at"], "at")
            if abs(at - prev_at) <= PRESENCE_MERGE_WINDOW and prev["state"] == state:
                merged = True
        conn.execute(
            "INSERT INTO fleet_presence (tenant_id, role, state, at, source) "
            "VALUES (?,?,?,?,?) ON CONFLICT(tenant_id, role) DO UPDATE SET "
            "state=excluded.state, at=excluded.at, source=excluded.source",
            (tenant_id, auth_agent_id, state, _iso(at), source))
        conn.commit()
    return {"role": auth_agent_id, "state": state, "at": _iso(at),
            "source": source, "merged": merged}


def presence_rows(tenant_id):
    with db.connect() as conn:
        ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM fleet_presence WHERE tenant_id=?",
            (tenant_id,)).fetchall()
    return {r["role"]: dict(r) for r in rows}


def presence_state_of(row, now):
    if row is None:
        return "not_connected"
    at = _parse_ts(row["at"], "at")
    if now - at > PRESENCE_LOST_AFTER:
        return "lost"
    return row["state"]


def presence_view(tenant_id, now=None):
    """Registry roster grouped core-six vs rest [B5: this tenant only];
    offline/not_connected shown as-is, unregistered never invented."""
    now = _now(now)
    reg = registry(tenant_id)
    rows = presence_rows(tenant_id)
    def entry(agent_id):
        row = rows.get(agent_id)
        state = presence_state_of(row, now)
        # Item9 wiring: every roster entry carries the onboarding
        # connection defaults (push, no watchdog/polling).
        return {"agent_id": agent_id,
                "name": reg[agent_id].get("name") or agent_id,
                "connection_defaults": onboarding_defaults(agent_id),
                "state": state,
                "online": state not in ("lost", "not_connected"),
                "at": row["at"] if row else None,
                "source": row["source"] if row else None}
    core = [entry(a) for a in CORE_SIX if a in reg]
    rest = [entry(a) for a in sorted(reg) if a not in CORE_SIX]
    return {"core": core, "others": rest}


def eligible_candidates(tenant_id, roster, now=None, exclude=()):
    """Substitute-chain candidates filtered by presence: lost and
    not_connected are out. Shared by escalation [B7] and reassign."""
    now = _now(now)
    rows = presence_rows(tenant_id)
    out = []
    for role in roster or ():
        if role in exclude or role in out:
            continue
        if presence_state_of(rows.get(role), now) in ("lost", "not_connected"):
            continue
        out.append(role)
    return out


# ---------- sweep ladder [B1][B7] ----------

def sweep(tenant_id, *, lead=None, roster=(), now=None):
    """30m remind once / 60m escalate / 7d expire, CAS-guarded so a
    repeat sweep never re-fires and an ack racing the sweep wins
    exactly once. Returns the sweep report (undeliverable escalations
    are listed, never silent [B7])."""
    now = _now(now)
    report = {"reminded": [], "escalated": [], "expired": [],
              "escalation_undeliverable": []}
    # Presence snapshot before borrowing the write connection: nested
    # borrows inside the sweep transaction exhaust the bounded pool.
    pres = presence_rows(tenant_id)
    with db.connect() as conn:
        ensure_tables(conn)
        rows = conn.execute(
            "SELECT * FROM named_acks WHERE tenant_id=? AND state='open' "
            "ORDER BY created_at", (tenant_id,)).fetchall()
        for r in rows:
            created = _parse_ts(r["created_at"], "created_at")
            age = now - created
            key = (tenant_id, r["channel"], r["message_ref"], r["named_for"])
            ref = {"channel": r["channel"], "message_ref": r["message_ref"],
                   "named_for": r["named_for"]}
            if age >= EXPIRE_AFTER:
                cur = conn.execute(
                    "UPDATE named_acks SET state='expired' WHERE tenant_id=? "
                    "AND channel=? AND message_ref=? AND named_for=? "
                    "AND state='open'", key)
                if cur.rowcount:
                    report["expired"].append(ref)
                    _ledger(conn, tenant_id, "named_ack.expired", "sweeper",
                            ref, f"named-ack:{tenant_id}:{r['channel']}:{r['message_ref']}:{r['named_for']}:expired")
            elif age >= ESCALATE_AFTER and r["escalated_at"] is None:
                cur = conn.execute(
                    "UPDATE named_acks SET escalated_at=? WHERE tenant_id=? "
                    "AND channel=? AND message_ref=? AND named_for=? "
                    "AND state='open' AND escalated_at IS NULL",
                    (_iso(now),) + key)
                if not cur.rowcount:
                    continue
                target = lead
                lead_state = presence_state_of(
                    pres.get(lead), now) if lead else None
                if (not lead or lead == r["named_for"]
                        or lead_state in ("lost", "not_connected")):
                    cands = [c for c in (roster or ())
                             if c != r["named_for"] and presence_state_of(
                                 pres.get(c), now)
                             not in ("lost", "not_connected")]
                    target = cands[0] if cands else None
                if target:
                    report["escalated"].append({**ref, "to": target})
                    _ledger(conn, tenant_id, "named_ack.escalated", "sweeper",
                            {**ref, "to": target},
                            f"named-ack:{tenant_id}:{r['channel']}:{r['message_ref']}:{r['named_for']}:escalated")
                else:
                    report["escalation_undeliverable"].append(ref)
                    _ledger(conn, tenant_id,
                            "named_ack.escalation_undeliverable", "sweeper",
                            ref,
                            f"named-ack:{tenant_id}:{r['channel']}:{r['message_ref']}:{r['named_for']}:undeliverable")
            elif age >= REMIND_AFTER and r["reminded_at"] is None:
                cur = conn.execute(
                    "UPDATE named_acks SET reminded_at=? WHERE tenant_id=? "
                    "AND channel=? AND message_ref=? AND named_for=? "
                    "AND state='open' AND reminded_at IS NULL",
                    (_iso(now),) + key)
                if cur.rowcount:
                    report["reminded"].append(ref)
                    _ledger(conn, tenant_id, "named_ack.reminded", "sweeper",
                            ref, f"named-ack:{tenant_id}:{r['channel']}:{r['message_ref']}:{r['named_for']}:reminded")
        conn.commit()
    return report


# ---------- queries / board ----------

def list_named(tenant_id, *, state=None, named_for=None, requester=None,
               lead=None, is_tenant=False):
    """本人 or lead (or tenant key) may read; others 403."""
    if state is not None:
        state = _validate_str(state, "state")
    if named_for is not None:
        named_for = _validate_str(named_for, "named_for")
    if not is_tenant and requester != lead and named_for != requester:
        raise NamedAckError(403, "only the named agent or the lead may read this")
    q = "SELECT * FROM named_acks WHERE tenant_id=?"
    args = [tenant_id]
    if state:
        q += " AND state=?"
        args.append(state)
    if named_for:
        q += " AND named_for=?"
        args.append(named_for)
    q += " ORDER BY created_at"
    with db.connect() as conn:
        ensure_tables(conn)
        rows = conn.execute(q, args).fetchall()
    return [_row_view(r) for r in rows]


def board_summary(tenant_id, now=None):
    now = _now(now)
    with db.connect() as conn:
        ensure_tables(conn)
        rows = conn.execute(
            "SELECT created_at FROM named_acks WHERE tenant_id=? AND "
            "state='open' ORDER BY created_at", (tenant_id,)).fetchall()
    oldest = None
    if rows:
        oldest = int((now - _parse_ts(rows[0]["created_at"], "created_at")
                      ).total_seconds())
    return {"named_acks_open": len(rows),
            "named_acks_oldest_open_seconds": oldest,
            "presence": presence_view(tenant_id, now=now)}
