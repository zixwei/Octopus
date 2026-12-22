"""Group chat v0.1 (docs/group-chat-spec-v0.1.md).

A group chat is a conversation container the tenant owner fills with
members (existing, Active agents of the same tenant). It is not a task and
not an agent: the chat has no main chat of its own (spec §6), and every
reply or handoff inside it is an ordinary single-agent task whose main chat
is the member that took it (whitepaper §1 unchanged).

Hub model (spec §3.2): one group message is fanned out, per recipient
member, into an ordinary task through the existing primitives -- never a
"multi-agent task", and POST /tasks and the tasks table are unchanged:

- dispatch: orchestration.create_task with group_id = chat_id, a dispatch
  key derived from (chat_id, client key, agent_id) and the rendered group
  context as the task body (§3.3); a member that already has an open
  (submitted/working) task in this chat gets the message appended to that
  task as task.body instead (same rule as the single-chat pane);
- budget: budgets.check_allowed_or_raise for every deliverable member
  BEFORE anything is written (403 budget_exceeded, nothing stored);
- push: every group write lands its group.* outbox row in the same SQLite
  transaction (storage.insert_hub_event), envelope from build_envelope with
  sender/recipient "console" and task_id = chat_id (the agent.status.changed
  precedent of a non-task id in hub_events.task_id);
- audit: one entry per write route; dispatched tasks keep the existing
  task.create audit.

The chat timeline and Files rely ONLY on the group_chat_tasks mapping
table, never on tasks.group_id: anyone can create tasks with an arbitrary
group_id through /tasks/batch, and those must not leak into a chat.

Member access (agent keys): a member agent may create a chat (it joins
automatically), list/read the chats it belongs to, read their timelines
and post group messages; a non-member agent gets the same 404 as an
unknown chat, so existence is never leaked. Rename/pin/members/delete/
handoff/files stay tenant-key only (enforced in app/main.py). An
agent-sent message records sender_agent_id, never dispatches to the
sender itself (mentions of the sender are dropped too), and otherwise
fans out exactly like an owner's: @ one member reaches only that member,
no @ reaches every other member. A member reply on its own task still
creates nothing.
Long-term memory is not shared (principle 3): the only shared thing is the
group context rendered into a newly dispatched task's body.
"""
import base64
import copy
import functools
import hashlib
import json
import re
import threading
import time
import uuid

from app import artifacts as artifact_service
from app import auto_skill
from app import budgets as budget_service
from app import observability as audit
from app import orchestration
from app import storage as db
from app.mentions import expand_all, has_all_mention, is_all_alias
from app.messaging import build_envelope, clean_surrogates, clean_surrogates_deep
from app.messaging.bus import bus

# Limits (spec §2, [Q定] 3).
NAME_MAX_LENGTH = 64
MEMBERS_MAX = 8
TEXT_MAX_LENGTH = 4000  # same as the workflow goal limit
CONTEXT_MAX_ENTRIES = 20
CONTEXT_MAX_CHARS = 8000
TITLE_TEXT_CHARS = 20
TIMELINE_DEFAULT_LIMIT = 100
TIMELINE_MAX_LIMIT = 500

CHAT_ID_PREFIX = "gc-"
GROUP_MESSAGE_ID_PREFIX = "gm-"
# The client's dispatch identity (start_hub.py seeds it as an agent row and
# puts it on the send-as list); it can never be a group member.
CONSOLE_AGENT_ID = "console"

# NON_ESSENTIAL so budgets.check_allowed_or_raise actually applies: REQUIRED
# work is always allowed by T10 (same choice as workflow steps).
GROUP_TASK_CLASS = budget_service.TASK_CLASS_NON_ESSENTIAL

OPEN_STATUSES = ("submitted", "working")
SYSTEM_ROW_STATUSES = ("failed", "cancelled")

MODE_DISPATCHED = "dispatched"
MODE_APPENDED = "appended"
MODE_SKIPPED = "skipped"


class GroupChatNotFound(LookupError):
    """Unknown, deleted or other-tenant chat: HTTP 404 (existence never leaked)."""


class GroupChatInvalidCursor(ValueError):
    pass


class GroupChatConflict(Exception):
    """A state conflict the caller can see (8-member cap, last member,
    nothing deliverable): HTTP 409, nothing written."""


# --- helpers ---------------------------------------------------------------


def _envelope(tenant_id, chat_id, event_type, payload, sender_agent_id=None):
    """Hub-initiated group event envelope: same build_envelope as every
    other event, recipient = "console", task_id column = chat_id. The
    sender is the acting member for agent-key writes, else "console"."""
    return build_envelope(
        tenant_id=tenant_id,
        sender_agent_id=sender_agent_id or CONSOLE_AGENT_ID,
        recipient_agent_id=CONSOLE_AGENT_ID,
        task_id=chat_id,
        event_type=event_type,
        payload=payload,
    )


def _derived_dispatch_key(chat_id, client_key, agent_id):
    """grp: + first 40 hex of sha256(chat_id|client key|agent_id): fits the
    existing ^[A-Za-z0-9._:-]{1,128}$ key format, and a retried group
    message maps every member to the same task (spec §3.2 step 3/5)."""
    digest = hashlib.sha256(f"{chat_id}|{client_key}|{agent_id}".encode("utf-8")).hexdigest()
    return "grp:" + digest[:40]


def _derived_handoff_key(chat_id, client_key):
    digest = hashlib.sha256(f"{chat_id}|handoff|{client_key}".encode("utf-8")).hexdigest()
    return "grph:" + digest[:40]


def _display_name(agent_id, agent=None):
    if agent is None:
        agent = db.get_agent(agent_id)
    if agent and agent.get("name"):
        return agent["name"]
    return agent_id


def _clean_name(name):
    if name is None:
        return ""
    # F6r phase 2: surrogate name must degrade, not crash the
    # insert_group_chat bind / echo render (create + rename).
    return clean_surrogates(name).strip()


def _default_name(member_ids):
    """Member names in join order, joined; clipped to NAME_MAX_LENGTH."""
    joined = clean_surrogates(
        "、".join(_display_name(a) for a in member_ids))
    return joined[:NAME_MAX_LENGTH] or "群聊"


def _check_name(name):
    if len(name) > NAME_MAX_LENGTH:
        raise ValueError(f"group chat name must be 1-{NAME_MAX_LENGTH} characters")


def _check_member_candidate(tenant_id, agent_id):
    """A member must be an existing, Active agent of THIS tenant and never
    the console dispatch identity. Unknown and other-tenant ids read the
    same ("not found"), so another tenant's agent ids are not confirmed."""
    if not isinstance(agent_id, str) or not agent_id:
        raise ValueError("agent_id must be a non-empty string")
    if agent_id == CONSOLE_AGENT_ID:
        raise ValueError("console is the client's dispatch identity and cannot be a member")
    agent = db.get_agent(agent_id, tenant_id=tenant_id)
    if not agent:
        raise ValueError(f"agent {agent_id} not found")
    if agent["status"] != "Active":
        raise ValueError(f"agent {agent_id} is {agent['status']}, not Active")
    return agent


def _acting_agent_id(auth):
    """The member behind an agent key, or None for the tenant key. The
    identity always comes from the credential, never from the body."""
    if auth and auth.get("auth_kind") == "agent":
        return auth.get("agent_id")
    return None


def _get_chat_or_404(tenant_id, chat_id, agent_id=None):
    """Unknown, deleted, other-tenant -- and, for an agent key, a chat the
    agent is not a current member of -- all read the same: 404."""
    chat = db.get_group_chat(chat_id)
    if not chat or chat["tenant_id"] != tenant_id or chat["status"] != "active":
        raise GroupChatNotFound(chat_id)
    if agent_id is not None and agent_id not in _current_member_ids(chat_id):
        raise GroupChatNotFound(chat_id)
    return chat


def _current_member_ids(chat_id):
    return [m["agent_id"] for m in db.list_group_chat_members(chat_id)
            if m["status"] == "member"]


def _message_text(payload):
    if isinstance(payload, dict):
        text = payload.get("text")
        if isinstance(text, str):
            return text
        return json.dumps(payload, ensure_ascii=False)
    return str(payload)


# --- auto-ack classification -------------------------------------------------
# Member listener scripts auto-ack every group message; rendered as full
# bubbles those acks bury the real conversation (2026-12-20 user report:
# one owner message, then a screen of "收到" bubbles). Acks are status,
# not content: the timeline flags them is_ack and the client renders a
# compact status line plus an "已接" footer on the original message.
# Exact-format whitelist only (anchored, length-capped): a substantive
# reply that merely starts with 收到 must never match. English ack forms
# are out of scope until one is observed verbatim; the durable fix is a
# structured ack marker from the scripts, regex is the legacy fallback.
_ACK_MAX_CHARS = 160
_ACK_NAME = r"\S{1,32}"
_ACK_TS = r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+ET"
_ACK_TAIL = (r"(?:实质处理随后跟上[。.])?\s*"
             r"(?:[—-]\s*" + _ACK_NAME + r"\s*)?[（(]自动\s*ack[）)]")
_ACK_PATTERNS = (
    # muse: 收到, muse 在线, 已接。实质处理随后跟上。— muse (自动ack)
    re.compile(r"^收到[,，]\s*" + _ACK_NAME + r"\s+在线[,，]\s*(?:已接|处理中)[。.]"
               + _ACK_TAIL + r"$"),
    # xuse: 收到, xuse 在线, 处理中。
    re.compile(r"^收到[,，]\s*" + _ACK_NAME + r"\s+在线[,，]\s*(?:已接|处理中)[。.]?$"),
    # owner-relayed: 收到 <ts> ET 群任务消息 gm-… (任务/群 gc-…), muse 在线, …
    re.compile(r"^收到\s+" + _ACK_TS + r"\s+群任务消息\s+gm-[\w-]+\s*"
               r"[（(]任务/群\s+gc-[\w-]+[）)][,，]\s*" + _ACK_NAME
               + r"\s+在线[,，]\s*(?:已接|处理中)[。.]" + _ACK_TAIL + r"$"),
    # 收到 guse <ts> ET ack entry gm-…
    re.compile(r"^收到\s+" + _ACK_NAME + r"\s+" + _ACK_TS
               + r"\s+ack entry\s+gm-[\w-]+$"),
)
# Cheap prefilter so timeline classification parses only candidate reply
# payloads (raw JSON may store Chinese escaped, hence both spellings).
_ACK_MARKERS = ("自动ack", "自动 ack", "在线", "ack entry")
_ACK_RAW_MARKERS = _ACK_MARKERS + tuple(
    json.dumps(m)[1:-1] for m in _ACK_MARKERS)


def is_ack_text(text):
    """True only for the exact auto-ack shapes above (full match)."""
    if not isinstance(text, str):
        return False
    t = text.strip()
    if not t or len(t) > _ACK_MAX_CHARS:
        return False
    return any(p.match(t) for p in _ACK_PATTERNS)


def _reply_is_ack(raw):
    """Classify a reply payload without parsing every payload: acks are
    short and carry a marker, so long marker-free payloads are substantive
    by construction (the length cap in is_ack_text)."""
    if not isinstance(raw, str):
        return is_ack_text(_message_text(db.parse_message_payload(raw)))
    # Every ack pattern carries 在线/ack entry; marker-free payloads
    # (any length) are substantive without parsing (B7 window parse).
    if not any(m in raw for m in _ACK_RAW_MARKERS):
        return False
    return is_ack_text(_message_text(db.parse_message_payload(raw)))


# --- views -----------------------------------------------------------------


def _member_view(row, agent):
    return {
        "agent_id": row["agent_id"],
        "name": _display_name(row["agent_id"], agent),
        "product": (agent.get("product") or "") if agent else "",
        "status": row["status"],
        "agent_status": agent["status"] if agent else None,
        "added_at": row["added_at"],
        "removed_at": row["removed_at"],
    }


def chat_view(chat, timeline=None):
    """The chat as returned by every chat route: members (current, in join
    order), removed members, the mapped task ids (how clients attribute
    task.* events to the chat), the open mapped task count (the delete
    dialog shows it), last activity and a preview of the latest entry."""
    chat_id = chat["chat_id"]
    rows = db.list_group_chat_members(chat_id)
    agents = db.get_agents_for([r["agent_id"] for r in rows])
    members, removed = [], []
    for row in rows:
        view = _member_view(row, agents.get(row["agent_id"]))
        (members if row["status"] == "member" else removed).append(view)
    mappings = db.list_group_chat_tasks(chat_id)
    tasks = db.get_tasks_for([m["task_id"] for m in mappings])
    open_count = sum(
        1 for m in mappings
        if (t := tasks.get(m["task_id"])) and t["status"] in OPEN_STATUSES)
    if timeline is None:
        # Preview needs only the latest entry; never materialize the
        # whole history for it (2026-12-20 latency root fix).
        timeline, _total, _rem = _timeline_entries(chat, tail_limit=1)
    last_activity_at = chat["created_at"]
    preview = None
    if timeline:
        last = timeline[-1]
        if last["created_at"] > last_activity_at:
            last_activity_at = last["created_at"]
        preview = _preview(last)
    return {
        "chat_id": chat_id,
        "name": chat["name"],
        "status": chat["status"],
        "pinned_at": chat["pinned_at"],
        "created_by": chat["created_by"],
        "created_at": chat["created_at"],
        "updated_at": chat["updated_at"],
        "members": members,
        "removed_members": removed,
        "task_ids": [m["task_id"] for m in mappings],
        "open_task_count": open_count,
        "last_activity_at": last_activity_at,
        "last_message_preview": preview,
    }


def _chat_views_batch(chats):
    """chat_view for many chats with O(1) queries. Output dicts
    identical to [chat_view(c) for c in chats]."""
    if not chats:
        return []

    chat_ids = [c["chat_id"] for c in chats]

    members_by_chat = {}
    for row in db.list_group_chat_members_for(chat_ids):
        members_by_chat.setdefault(row["chat_id"], []).append(row)
    mappings_by_chat = {}
    for row in db.list_group_chat_tasks_for(chat_ids):
        mappings_by_chat.setdefault(row["chat_id"], []).append(row)
    entries_by_chat = db.last_group_entries_for(chat_ids)

    # Collect every agent id we will need: member rows + preview entries.
    agent_ids = set()
    for rows in members_by_chat.values():
        for row in rows:
            aid = row.get("agent_id")
            if aid is not None:
                agent_ids.add(aid)
    for chat_id in chat_ids:
        entry = entries_by_chat.get(chat_id)
        if entry:
            kind = entry.get("kind")
            if kind == "message":
                sid = entry.get("sender_agent_id")
                if sid is not None:
                    agent_ids.add(sid)
            elif kind in ("reply", "system"):
                aid = entry.get("agent_id")
                if aid is not None:
                    agent_ids.add(aid)

    agents = db.get_agents_for(list(agent_ids)) if agent_ids else {}

    # Collect every task id referenced by a mapping.
    task_ids = set()
    for mappings in mappings_by_chat.values():
        for m in mappings:
            tid = m.get("task_id")
            if tid is not None:
                task_ids.add(tid)

    tasks = db.get_tasks_for(list(task_ids)) if task_ids else {}

    views = []
    for chat in chats:
        chat_id = chat["chat_id"]
        member_rows = members_by_chat.get(chat_id, [])
        mappings = mappings_by_chat.get(chat_id, [])
        entry = entries_by_chat.get(chat_id)

        members = []
        removed_members = []
        for row in member_rows:
            agent = agents.get(row.get("agent_id"))
            view = _member_view(row, agent or {"name": row.get("agent_id"),
                                              "product": "", "status": None})
            if row.get("status") == "member":
                members.append(view)
            else:
                removed_members.append(view)

        chat_task_ids = []
        open_count = 0
        for m in mappings:
            tid = m.get("task_id")
            chat_task_ids.append(tid)
            task = tasks.get(tid)
            if task is not None and task.get("status") in OPEN_STATUSES:
                open_count += 1

        last_activity_at = chat["created_at"]
        preview = None
        if entry:
            kind = entry.get("kind")
            if kind == "message":
                sender = entry.get("sender_agent_id")
                sender_agent = agents.get(sender) if sender else None
                sender_name = (
                    _display_name(sender, sender_agent)
                    if sender_agent else sender
                )
                preview = _preview({
                    "kind": "message",
                    "sender_name": sender_name,
                    "text": entry.get("text") or "",
                    "created_at": entry.get("created_at"),
                })
            elif kind == "reply":
                aid = entry.get("agent_id")
                agent = agents.get(aid)
                agent_name = _display_name(aid, agent) if agent else aid
                preview = _preview({
                    "kind": "reply",
                    "agent_name": agent_name,
                    "text": _message_text(entry.get("payload")),
                    "created_at": entry.get("created_at"),
                })
            elif kind == "system":
                aid = entry.get("agent_id")
                agent = agents.get(aid)
                agent_name = _display_name(aid, agent) if agent else aid
                preview = _preview({
                    "kind": "system",
                    "agent_name": agent_name,
                    "status": entry.get("status"),
                    "created_at": entry.get("created_at"),
                })
            entry_created = entry.get("created_at")
            if entry_created and entry_created > last_activity_at:
                last_activity_at = entry_created

        views.append({
            "chat_id": chat["chat_id"],
            "name": chat["name"],
            "status": chat["status"],
            "pinned_at": chat["pinned_at"],
            "created_by": chat["created_by"],
            "created_at": chat["created_at"],
            "updated_at": chat["updated_at"],
            "members": members,
            "removed_members": removed_members,
            "task_ids": chat_task_ids,
            "open_task_count": open_count,
            "last_activity_at": last_activity_at,
            "last_message_preview": preview,
        })

    return views


def _preview(entry):
    if entry["kind"] == "message":
        who = entry.get("sender_name") or "我"
        text = entry["text"]
    elif entry["kind"] == "reply":
        who = entry["agent_name"]
        text = entry["text"]
    else:
        who = entry["agent_name"]
        text = "任务失败" if entry["status"] == "failed" else "任务已取消"
    if is_ack_text(text):
        text = "已接"
    text = " ".join(text.split())
    if len(text) > 80:
        text = text[:80] + "…"
    return {"kind": entry["kind"], "who": who, "text": text,
            "created_at": entry["created_at"]}


def _message_view(row):
    # Tolerate stored poison in JSON columns on the read path.
    row = clean_surrogates_deep(row)
    return {
        "group_message_id": row["group_message_id"],
        "chat_id": row["chat_id"],
        "sender_agent_id": row.get("sender_agent_id"),
        "text": row["text"],
        "mentions": row["mentions"],
        "deliveries": row["deliveries"],
        "created_at": row["created_at"],
    }


# --- chats -----------------------------------------------------------------



# --- list cache (Hub hemostasis round 3) -----------------------------------
# GET /group-chats is the fleet's hottest read: every listener and the
# app poll it. A 1.5s per-(tenant, agent) cache collapses that fan-in.
# Correctness pipeline (single mechanism, no per-mutation patches):
# - tenant generation counter: every list-view write bumps it (storage
#   hooks cover chat/member/message/mapping/task-status writes,
#   including bypass writers like github_link; service mutations also
#   invalidate on entry and exit);
# - a rebuild captures the generation at start and stores only if it
#   is unchanged at the end, else discards and rebuilds -- a write
#   landing mid-rebuild can never be overwritten by a stale snapshot;
# - per-key single-flight lock with double-check: N concurrent misses
#   cause exactly one rebuild.
_LIST_CACHE_TTL = 1.5
_list_cache = {}
_list_cache_gen = {}
_list_cache_lock = threading.Lock()
_list_key_locks = {}


def _invalidate_list_cache(tenant_id):
    if not tenant_id:
        return
    with _list_cache_lock:
        _list_cache_gen[tenant_id] = _list_cache_gen.get(tenant_id, 0) + 1
        for key in [k for k in _list_cache if k[0] == tenant_id]:
            del _list_cache[key]


db.register_list_view_hook(_invalidate_list_cache)


def _invalidates_list(fn):
    @functools.wraps(fn)
    def wrapper(tenant_id, *args, **kwargs):
        _invalidate_list_cache(tenant_id)
        try:
            return fn(tenant_id, *args, **kwargs)
        finally:
            _invalidate_list_cache(tenant_id)
    return wrapper


def _list_cache_hit(cache_key):
    with _list_cache_lock:
        hit = _list_cache.get(cache_key)
        if hit is not None and time.monotonic() - hit[0] < _LIST_CACHE_TTL:
            return copy.deepcopy(hit[1])
    return None


def list_chats(tenant_id, agent_id=None):
    cache_key = (tenant_id, agent_id)
    hit = _list_cache_hit(cache_key)
    if hit is not None:
        return hit
    with _list_cache_lock:
        key_lock = _list_key_locks.setdefault(cache_key, threading.Lock())
    with key_lock:
        while True:
            hit = _list_cache_hit(cache_key)
            if hit is not None:
                return hit
            with _list_cache_lock:
                gen = _list_cache_gen.get(tenant_id, 0)
            result = _list_chats_uncached(tenant_id, agent_id)
            with _list_cache_lock:
                if _list_cache_gen.get(tenant_id, 0) != gen:
                    continue  # write landed mid-rebuild: discard, rebuild
                _list_cache[cache_key] = (time.monotonic(),
                                          copy.deepcopy(result))
            return result


def _list_chats_uncached(tenant_id, agent_id=None):
    """Not-deleted chats of the tenant: pinned first (pinned_at desc), the
    rest by last_activity_at desc. With an agent key, only the chats that
    agent is a current member of."""
    chats = db.list_group_chats(tenant_id)
    if agent_id is not None:
        member_rows = db.list_group_chat_members_for(
            [c["chat_id"] for c in chats])
        mine = {r["chat_id"] for r in member_rows
                if r["agent_id"] == agent_id and r["status"] == "member"}
        chats = [c for c in chats if c["chat_id"] in mine]
    views = _chat_views_batch(chats)
    pinned = sorted((v for v in views if v["pinned_at"]),
                    key=lambda v: v["pinned_at"], reverse=True)
    rest = sorted((v for v in views if not v["pinned_at"]),
                  key=lambda v: v["last_activity_at"], reverse=True)
    return pinned + rest


def get_chat(tenant_id, chat_id, agent_id=None):
    return chat_view(_get_chat_or_404(tenant_id, chat_id, agent_id))


@_invalidates_list
def create_chat(tenant_id, name, agent_ids, client_key, auth):
    """POST /group-chats (tenant key, or an agent key -- the creator
    joins automatically). A retry with the same key (tenant-scoped) returns
    the original chat with stored=False and writes nothing -- no second
    group.created. Otherwise every member is validated before anything is
    written (400 on the first bad one)."""
    creator_agent_id = _acting_agent_id(auth)
    existing = db.get_group_chat_by_key(tenant_id, client_key)
    if existing is not None:
        if creator_agent_id is not None and (
            existing["status"] != "active"
            or creator_agent_id not in _current_member_ids(existing["chat_id"])
        ):
            # An agent must not learn about a chat it does not belong to,
            # not even by colliding with its idempotency key.
            raise GroupChatNotFound(existing["chat_id"])
        view = chat_view(existing)
        audit.record(tenant_id, "group.create.duplicate", existing["chat_id"], {
            "chat_id": existing["chat_id"], "stored": False,
            "principal": audit.principal(auth),
        })
        return view, False
    if not isinstance(agent_ids, list) or (not agent_ids and creator_agent_id is None):
        raise ValueError("a group chat needs at least one member")
    # An agent creator joins its own chat automatically (first member);
    # listing itself again is a no-op through the dedupe below.
    member_ids = []
    if creator_agent_id is not None:
        _check_member_candidate(tenant_id, creator_agent_id)
        member_ids.append(creator_agent_id)
    for agent_id in agent_ids:
        _check_member_candidate(tenant_id, agent_id)
        if agent_id not in member_ids:
            member_ids.append(agent_id)
    if len(member_ids) > MEMBERS_MAX:
        raise ValueError(f"a group chat has at most {MEMBERS_MAX} members")
    clean = _clean_name(name)
    _check_name(clean)
    if not clean:
        clean = _default_name(member_ids)
    chat_id = CHAT_ID_PREFIX + str(uuid.uuid4())
    now = db.now_iso()
    chat = {
        "chat_id": chat_id, "tenant_id": tenant_id, "name": clean,
        "status": "active", "pinned_at": None,
        "created_by": creator_agent_id or tenant_id,
        "client_idempotency_key": client_key, "created_at": now, "updated_at": now,
    }
    envelope = _envelope(tenant_id, chat_id, "group.created", {
        "chat_id": chat_id, "name": clean, "members": member_ids, "pinned_at": None,
        "created_by_agent_id": creator_agent_id,
    }, sender_agent_id=creator_agent_id)
    stored_id, stored = db.insert_group_chat(chat, member_ids, envelope)
    view = chat_view(db.get_group_chat(stored_id))
    audit.record(tenant_id, "group.create" if stored else "group.create.duplicate",
                 stored_id, {
                     "chat_id": stored_id, "members": member_ids if stored else None,
                     "stored": stored, "principal": audit.principal(auth),
                 })
    return view, stored


@_invalidates_list
def rename_chat(tenant_id, chat_id, name, auth):
    """Empty name falls back to the default (member names, join order), the
    same rule as creation. The same name again is a no-op (no event)."""
    chat = _get_chat_or_404(tenant_id, chat_id)
    clean = _clean_name(name)
    _check_name(clean)
    if not clean:
        clean = _default_name(_current_member_ids(chat_id))
    changed = clean != chat["name"]
    if changed:
        envelope = _envelope(tenant_id, chat_id, "group.updated", {
            "chat_id": chat_id, "name": clean, "pinned_at": chat["pinned_at"],
            "changed": "name",
        })
        db.update_group_chat(chat_id, {"name": clean}, "group.updated", envelope)
    audit.record(tenant_id, "group.rename", chat_id, {
        "chat_id": chat_id, "from": chat["name"], "to": clean, "changed": changed,
        "principal": audit.principal(auth),
    })
    return chat_view(db.get_group_chat(chat_id))


@_invalidates_list
def set_pinned(tenant_id, chat_id, pinned, auth):
    """Pin / unpin. Pinning a pinned chat (or unpinning an unpinned one) is
    a no-op and emits no event (spec §3.1)."""
    chat = _get_chat_or_404(tenant_id, chat_id)
    changed = bool(chat["pinned_at"]) != pinned
    if changed:
        pinned_at = db.now_iso() if pinned else None
        envelope = _envelope(tenant_id, chat_id, "group.updated", {
            "chat_id": chat_id, "name": chat["name"], "pinned_at": pinned_at,
            "changed": "pinned",
        })
        db.update_group_chat(chat_id, {"pinned_at": pinned_at}, "group.updated", envelope)
    audit.record(tenant_id, "group.pin" if pinned else "group.unpin", chat_id, {
        "chat_id": chat_id, "changed": changed, "principal": audit.principal(auth),
    })
    return chat_view(db.get_group_chat(chat_id))


@_invalidates_list
def add_member(tenant_id, chat_id, agent_id, auth):
    """Already a member: no-op (no event). A 9th member: 409, nothing
    written. A removed member coming back only flips its status."""
    _get_chat_or_404(tenant_id, chat_id)
    _check_member_candidate(tenant_id, agent_id)
    envelope = _envelope(tenant_id, chat_id, "group.member.added", {
        "chat_id": chat_id, "agent_id": agent_id,
    })
    outcome = db.add_group_chat_member(chat_id, agent_id, db.now_iso(), envelope, MEMBERS_MAX)
    if outcome == "full":
        raise GroupChatConflict(f"a group chat has at most {MEMBERS_MAX} members")
    audit.record(tenant_id, "group.member.add", chat_id, {
        "chat_id": chat_id, "agent_id": agent_id, "changed": outcome == "added",
        "principal": audit.principal(auth),
    })
    return chat_view(db.get_group_chat(chat_id))


@_invalidates_list
def remove_member(tenant_id, chat_id, agent_id, auth):
    """Removing the last member is 409 and changes nothing (a chat keeps at
    least one agent). Removing does not cancel the member's open group
    tasks (the owner decides that); it only stops future deliveries.
    Removing an already-removed member is a no-op (no event); an agent
    that was never a member is 400."""
    _get_chat_or_404(tenant_id, chat_id)
    envelope = _envelope(tenant_id, chat_id, "group.member.removed", {
        "chat_id": chat_id, "agent_id": agent_id,
    })
    outcome = db.remove_group_chat_member(chat_id, agent_id, db.now_iso(), envelope)
    if outcome == "absent":
        raise ValueError(f"agent {agent_id} is not a member of this group chat")
    if outcome == "last":
        raise GroupChatConflict("cannot remove the last member of a group chat")
    audit.record(tenant_id, "group.member.remove", chat_id, {
        "chat_id": chat_id, "agent_id": agent_id, "changed": outcome == "removed",
        "principal": audit.principal(auth),
    })
    return chat_view(db.get_group_chat(chat_id))


@_invalidates_list
def delete_chat(tenant_id, chat_id, cancel_open_tasks, auth):
    """Soft delete (spec §4). Tasks, messages, artifacts and audit stay.
    cancel_open_tasks=False (default): open group tasks keep running and
    stay visible on the Tasks page. True: each open mapped task goes
    submitted/working -> cancelled through the existing state machine,
    audited like a manual task.status move. Cancels run first, the chat is
    marked deleted last, so a retry after a crash finishes the job."""
    _get_chat_or_404(tenant_id, chat_id)
    cancelled = []
    if cancel_open_tasks:
        for mapping in db.list_group_chat_tasks(chat_id):
            task = db.get_task(mapping["task_id"])
            if not task or task["status"] not in OPEN_STATUSES:
                continue
            try:
                previous, moved = orchestration.transition(
                    task["task_id"], "cancelled", reason="group chat deleted",
                    acting_agent_id=CONSOLE_AGENT_ID,
                )
            except (orchestration.TransitionConflict, ValueError):
                continue
            cancelled.append(task["task_id"])
            audit.record(tenant_id, "task.status", task["task_id"], {
                "task_id": task["task_id"], "from": previous, "to": "cancelled",
                "source": "group.delete", "reason": "group chat deleted",
                "trace_id": moved.get("trace_id"), "chat_id": chat_id,
                "principal": audit.principal(auth),
            })
    now = db.now_iso()
    envelope = _envelope(tenant_id, chat_id, "group.deleted", {
        "chat_id": chat_id, "cancelled_task_ids": cancelled,
    })
    db.update_group_chat(chat_id, {"status": "deleted", "deleted_at": now},
                         "group.deleted", envelope)
    audit.record(tenant_id, "group.delete", chat_id, {
        "chat_id": chat_id, "cancel_open_tasks": bool(cancel_open_tasks),
        "cancelled_task_ids": cancelled, "principal": audit.principal(auth),
    })
    return {"chat_id": chat_id, "status": "deleted", "cancelled_task_ids": cancelled}


# --- messages --------------------------------------------------------------


@_invalidates_list
def send_message(tenant_id, chat_id, text, mentions, client_key, auth, level=None, allow_urgent=True, reply_to=None):
    """POST /group-chats/{id}/messages (spec §3.2; tenant key, or a
    member agent key -- non-members get 404, the sender is never a
    recipient).

    Phase 1 validates everything and writes nothing on any failure:
    chat exists; text 1-4000; mentions only current members (400); a
    recipient that is not Active is planned as skipped with its reason
    (never dropped silently); 0 deliverable recipients -> 409; budget for
    every deliverable member (403 budget_exceeded).

    Phase 2 writes the group_messages row WITH its delivery plan and the
    group.message event in one transaction, then delivers member by member
    (append to the member's open group task, or dispatch a new task with
    the derived key). The plan is persisted, so a retry with the same key
    after an interruption re-drives exactly the same plan: already
    delivered members resolve to the same task / message (derived keys),
    missing ones are delivered now. A retry never adds a group message, a
    task, a task body or a group.message event."""
    # F6r-residual: degrade before validation/persistence; the
    # approval target already hashes the cleaned form.
    text = clean_surrogates(text)
    mentions = clean_surrogates_deep(mentions)
    client_key = clean_surrogates(client_key)
    sender_agent_id = _acting_agent_id(auth)
    chat = _get_chat_or_404(tenant_id, chat_id, sender_agent_id)
    existing = db.get_group_message_by_key(chat_id, client_key)
    if existing is not None:
        deliveries = _deliver(chat, existing, auth, recheck_budget=True)
        row = db.get_group_message(existing["group_message_id"])
        audit.record(tenant_id, "group.message.send.duplicate", chat_id, {
            "chat_id": chat_id, "group_message_id": row["group_message_id"],
            "stored": False, "principal": audit.principal(auth),
        })
        view = _message_view(row)
        view["deliveries"] = deliveries
        return view, False

    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"message text must be 1-{TEXT_MAX_LENGTH} characters")
    if len(text) > TEXT_MAX_LENGTH:
        raise ValueError(f"message text must be 1-{TEXT_MAX_LENGTH} characters")
    member_ids = _current_member_ids(chat_id)
    # Taskflow step 2: precise mentions as sent (before @all expansion)
    # are what books named-acks; the expanded list never does.
    precise_mentions = list(mentions or [])
    mention_ids = []
    for agent_id in mentions or []:
        if is_all_alias(agent_id):
            continue  # @all/@everyone/@全体: expanded below, not a member id
        if agent_id not in member_ids:
            raise ValueError(f"agent {agent_id} is not a member of this group chat")
        # The sender never receives its own message, @ itself included.
        if agent_id != sender_agent_id and agent_id not in mention_ids:
            mention_ids.append(agent_id)
    # @all (structured or in text) expands to every member except the
    # sender, merged with any explicit mentions; the stored mentions and
    # the budget loop below then count the expanded headcount.
    mention_all = has_all_mention(text, mentions)
    if mention_all:
        mention_ids = expand_all(member_ids, sender_agent_id, mention_ids)
    if mentions and not mention_ids and not mention_all:
        raise GroupChatConflict(
            "the only mentioned member is the sender; nobody to deliver to")
    recipients = mention_ids or [a for a in member_ids if a != sender_agent_id]

    group_message_id = GROUP_MESSAGE_ID_PREFIX + str(uuid.uuid4())
    # Wake level per recipient: @all is always urgent; otherwise an
    # explicit level wins, an @mention is urgent, and so is a plain
    # (no-@) message from the owner/console (sender None for the
    # tenant key, or "console") -- a person is waiting (gap 3). A
    # plain agent group message stays normal (batched to the next
    # heartbeat / long-poll watch).
    if level is not None:
        level = db.normalize_level(level)
    if mention_all:
        level = "urgent"
    owner_sent = sender_agent_id in (None, CONSOLE_AGENT_ID)
    if not allow_urgent:
        # Policy downgrade: unapproved mention/owner urgent dispatch
        # caps at normal (same effect as a normal dispatch). An
        # explicit notice level stays notice.
        if level == "urgent":
            level = "normal"

        def _plan_level(agent_id):
            return level or "normal"
    else:
        def _plan_level(agent_id):
            return level or ("urgent" if agent_id in mention_ids or owner_sent
                             else "normal")
    plan = []
    for agent_id in recipients:
        agent = db.get_agent(agent_id, tenant_id=tenant_id)
        if not agent or agent["status"] != "Active":
            status = agent["status"] if agent else "missing"
            plan.append({"agent_id": agent_id, "mode": MODE_SKIPPED,
                         "level": _plan_level(agent_id),
                         "reason": f"member is {status}, not Active"})
            continue
        open_task = db.find_open_group_chat_task(chat_id, agent_id)
        if open_task is not None:
            plan.append({"agent_id": agent_id, "mode": MODE_APPENDED,
                         "level": _plan_level(agent_id),
                         "task_id": open_task["task_id"]})
        else:
            plan.append({"agent_id": agent_id, "mode": MODE_DISPATCHED,
                         "level": _plan_level(agent_id),
                         "task_id": str(uuid.uuid4())})
    deliverable = [d for d in plan if d["mode"] != MODE_SKIPPED]
    if not deliverable:
        raise GroupChatConflict("no deliverable member in this group chat")
    for d in deliverable:
        budget_service.check_allowed_or_raise(
            tenant_id, GROUP_TASK_CLASS, task_id=d["task_id"],
            trace_id=budget_service.new_trace_id(),
        )

    row = {
        "group_message_id": group_message_id, "chat_id": chat_id,
        "tenant_id": tenant_id, "sender_agent_id": sender_agent_id,
        "text": text,
        "mentions": mention_ids or None, "client_idempotency_key": client_key,
        "deliveries": plan, "created_at": db.now_iso(),
    }
    envelope = _envelope(tenant_id, chat_id, "group.message", {
        "chat_id": chat_id, "group_message_id": group_message_id, "text": text,
        "sender_agent_id": sender_agent_id,
        "mentions": mention_ids or None, "deliveries": plan,
    }, sender_agent_id=sender_agent_id)
    stored_id, stored = db.insert_group_message(row, envelope)
    message = db.get_group_message(stored_id)
    # Audited as soon as the message row exists, so a send interrupted
    # during delivery is still on the record (the retry adds .duplicate).
    audit.record(tenant_id, "group.message.send" if stored else "group.message.send.duplicate",
                 chat_id, {
                     "chat_id": chat_id, "group_message_id": stored_id,
                     "sender_agent_id": message.get("sender_agent_id"),
                     "mentions": message["mentions"],
                     "planned_deliveries": [
                         {k: d.get(k) for k in ("agent_id", "mode", "task_id", "reason")}
                         for d in message["deliveries"]
                     ],
                     "stored": stored, "principal": audit.principal(auth),
                 })
    deliveries = _deliver(chat, message, auth, recheck_budget=not stored)
    if stored:
        # Taskflow step 2 (#zp39yv N5): book precise mentions, and a
        # reply to a named post settles the replier's own row. Best
        # effort beside delivery: a booking failure is audited, never
        # rolls back the message.
        try:
            from app import named_acks
            named_acks.book_group_message(
                tenant_id, message_ref=stored_id,
                sender=sender_agent_id, text=text,
                structured_mentions=precise_mentions,
                member_ids=set(member_ids))
            if reply_to and sender_agent_id:
                try:
                    named_acks.ack(tenant_id, auth_agent_id=sender_agent_id,
                                   channel="hub", message_ref=reply_to,
                                   kind="reply")
                except named_acks.NamedAckError:
                    pass  # replying to a post that never named you
        except Exception:  # noqa: BLE001
            audit.record(tenant_id, "group.message.named_ack_failed",
                         chat_id, {"chat_id": chat_id,
                                   "group_message_id": stored_id})
    message = db.get_group_message(stored_id)
    view = _message_view(message)
    view["deliveries"] = deliveries
    return view, stored


def _deliver(chat, message, auth, recheck_budget):
    """Execute (or re-drive) a stored delivery plan. Idempotent per member:
    dispatches resolve through the derived dispatch key, appends through the
    derived message key. A planned dispatch that can no longer be created
    (member suspended in between) is recorded as skipped with its reason."""
    tenant_id = chat["tenant_id"]
    chat_id = chat["chat_id"]
    plan = message["deliveries"]
    results = []
    changed = False
    for planned in plan:
        d = dict(planned)
        if d["mode"] == MODE_DISPATCHED:
            key = _derived_dispatch_key(chat_id, message["client_idempotency_key"], d["agent_id"])
            task = orchestration.find_dispatched_task(tenant_id, key)
            if task is None:
                if recheck_budget:
                    # A re-driven dispatch is still a new task: same gate.
                    budget_service.check_allowed_or_raise(
                        tenant_id, GROUP_TASK_CLASS, task_id=d["task_id"],
                        trace_id=budget_service.new_trace_id(),
                    )
                try:
                    task = orchestration.create_task(
                        tenant_id, d["agent_id"],
                        _task_title(chat["name"], message["text"]),
                        created_by_agent_id=message.get("sender_agent_id"),
                        task_class=GROUP_TASK_CLASS,
                        task_id=d["task_id"],
                        group_id=chat_id,
                        body=render_dispatch_body(chat, message, d["agent_id"]),
                        client_idempotency_key=key,
                        level=d.get("level") or "normal",
                    )
                except ValueError as exc:
                    d = {"agent_id": d["agent_id"], "mode": MODE_SKIPPED, "reason": str(exc)}
                    changed = True
                    results.append(d)
                    continue
                _audit_dispatch(tenant_id, task, d["agent_id"], auth, chat_id,
                                message["group_message_id"])
            if task["task_id"] != d.get("task_id"):
                d["task_id"] = task["task_id"]
                changed = True
            db.insert_group_chat_task(chat_id, task["task_id"], d["agent_id"], "dispatch",
                                      message["group_message_id"], db.now_iso())
        elif d["mode"] == MODE_APPENDED:
            task = db.get_task(d["task_id"])
            result = bus.send(
                tenant_id=tenant_id,
                sender_agent_id=message.get("sender_agent_id") or CONSOLE_AGENT_ID,
                recipient_agent_id=d["agent_id"],
                task_id=d["task_id"],
                event_type="task.body",
                payload={"text": message["text"], "group_chat_id": chat_id,
                         "group_message_id": message["group_message_id"]},
                client_idempotency_key=f"grp:{message['group_message_id']}:{d['agent_id']}",
                trace_id=task.get("trace_id") if task else None,
                level=d.get("level") or "normal",
            )
            stored_msg = result["message"]
            audit.record(tenant_id, "message.send" if result["stored"] else "message.duplicate",
                         d["task_id"], {
                             "task_id": d["task_id"],
                             "message_id": stored_msg["message_id"],
                             "event_type": "task.body",
                             "sender_agent_id": stored_msg["sender_agent_id"],
                             "recipient_agent_id": stored_msg["recipient_agent_id"],
                             "trace_id": stored_msg.get("trace_id"),
                             "correlation_id": stored_msg.get("correlation_id"),
                             "stored": result["stored"],
                             "principal": audit.principal(auth),
                             "chat_id": chat_id,
                             "group_message_id": message["group_message_id"],
                         })
        results.append(d)
    if changed:
        db.update_group_message_deliveries(message["group_message_id"], results)
    return results


def _task_title(chat_name, text):
    head = " ".join(text.split())[:TITLE_TEXT_CHARS]
    return f"{chat_name} · {head}"


def _audit_dispatch(tenant_id, task, agent_id, auth, chat_id, group_message_id,
                    kind="dispatch", extra=None):
    stored = task.get("stored", True)
    detail = {
        "task_id": task["task_id"], "agent_id": agent_id,
        "created_by_agent_id": task.get("created_by_agent_id"),
        "trace_id": task["trace_id"],
        "principal": audit.principal(auth), "stored": stored,
        "chat_id": chat_id, "group_message_id": group_message_id, "kind": kind,
    }
    if extra:
        detail.update(extra)
    audit.record(tenant_id, "task.create" if stored else "task.create.duplicate",
                 task["task_id"], detail)


def render_dispatch_body(chat, message, agent_id):
    """Task body of a newly dispatched group task (spec §3.3 point 3):
    chat name + member list + the latest group record (owner messages and
    member replies, at most 20 entries / 8000 characters, oldest first,
    everything strictly before this message) + this message. The only thing
    shared between members is this group context -- never long-term memory."""
    chat_id = chat["chat_id"]
    members = [
        f"{_display_name(a)} ({a})" for a in _current_member_ids(chat_id)
    ]
    history = []
    for entry in _timeline_entries(chat)[0]:
        if entry["kind"] not in ("message", "reply"):
            continue
        if entry.get("group_message_id") == message["group_message_id"] and entry["kind"] == "message":
            continue
        if entry["created_at"] >= message["created_at"]:
            continue
        if entry["kind"] == "message":
            who = entry.get("sender_name") or "主人"
        else:
            who = entry["agent_name"]
        history.append(f"- {who}: {' '.join(entry['text'].split())}")
    picked, used = [], 0
    for line in reversed(history[-CONTEXT_MAX_ENTRIES:]):
        if used + len(line) > CONTEXT_MAX_CHARS:
            break
        picked.append(line)
        used += len(line)
    picked.reverse()
    lines = [
        f"[群聊] {chat['name']} ({chat_id})",
        "成员: " + "、".join(members),
        f"你是 {_display_name(agent_id)} ({agent_id}); 请在本任务上回复, 你的回复会显示在群里。",
    ]
    if message.get("mentions"):
        lines.append("本条消息 @: " + "、".join(_display_name(a) for a in message["mentions"]))
    lines.append("最近群记录 (从旧到新):" if picked else "最近群记录: 无")
    lines.extend(picked)
    lines.append("本条消息:")
    lines.append(message["text"])
    block = auto_skill.inject(message["text"])
    if block:
        lines.append(block)
    return "\n".join(lines)


# --- timeline & files -------------------------------------------------------


_ORDER = {"message": 0, "reply": 1, "system": 2}


def _entry_key(e):
    # Tie-break by build order (mapping/message index), preserving the
    # pinned last-mapping-wins preview semantics; entry_id tie-break
    # broke it. Cursor carries the tie, deletion cannot truncate.
    return (e["created_at"], _ORDER[e["kind"]], e.get("_tie") or [0, 0])


def _encode_entry_cursor(e):
    raw = json.dumps(list(_entry_key(e)), separators=(",", ":")).encode()
    return "v1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_entry_cursor(cursor):
    """Composite cursor carries sort keys (deleted entry cannot silently
    truncate, B4); legacy bare entry_id returns None for in-list resolve;
    garbage v1 raises GroupChatInvalidCursor (422)."""
    if isinstance(cursor, str) and cursor.startswith("v1."):
        try:
            raw = base64.urlsafe_b64decode(cursor[3:] + "=" * (-len(cursor[3:]) % 4))
            created_at, order, tie = json.loads(raw)
            if not isinstance(created_at, str) or order not in (0, 1, 2) \
                    or not isinstance(tie, list) or len(tie) != 2 \
                    or not all(isinstance(x, int) and -(2**63) <= x < 2**63 for x in tie):
                raise ValueError
            return (created_at, order, tie)
        except Exception:
            raise GroupChatInvalidCursor("invalid cursor") from None
    return None


def _timeline_entries(chat, tail_limit=None, before_entry_id=None):
    """Merged timeline, oldest first (spec §3.4). Three kinds only:
    - message: a group message (owner or member; once, not its per-task
      copies), carrying sender_agent_id (None for the owner);
    - reply: a message on a MAPPED task whose sender is that task's
      assignee, attributed to the latest group message delivered to that
      task before it (handoff tasks have none);
    - system: a mapped task that is failed/cancelled (with failure_reason).
    Not included: the task.body copies on mapped tasks,
    and messages other agents post on someone else's group task. A reply
    of a member removed since stays, flagged member_removed.

    Returns (entries, total_count). With tail_limit, only the last
    tail_limit entries are materialized (reply payloads parsed) while
    total_count still counts the whole timeline, so callers keep exact
    has_more / preview semantics without paying full-history parse.

    Latency root fix (2026-12-20): this used to borrow a pool
    connection per mapped task twice (get_task + list_messages) plus
    per agent, parsing every payload + receipt, then slice the tail
    in Python -- a 55-task chat took 6-36s live and starved the board
    pane sharing the pool. Now O(1) borrows: members, group messages,
    mappings, tasks_for, assignee replies_for, agents_for.
    """
    chat_id = chat["chat_id"]
    members = {m["agent_id"]: m for m in db.list_group_chat_members(chat_id)}
    group_messages = db.list_group_messages(chat_id)
    mappings = db.list_group_chat_tasks(chat_id)
    delivered = {}
    for gm in group_messages:
        for d in gm["deliveries"] or []:
            if d.get("task_id") and d.get("mode") in (MODE_DISPATCHED, MODE_APPENDED):
                delivered.setdefault(d["task_id"], []).append(
                    (gm["created_at"], gm["group_message_id"]))
    tasks = db.get_tasks_for([m["task_id"] for m in mappings])
    replies_by_task = db.list_assignee_reply_messages_for(
        [m["task_id"] for m in mappings if m["task_id"] in tasks])
    agent_ids = {t["agent_id"] for t in tasks.values()}
    agent_ids.update(gm["sender_agent_id"] for gm in group_messages
                     if gm.get("sender_agent_id"))
    agents = db.get_agents_for(sorted(agent_ids))

    def name_of(agent_id):
        agent = agents.get(agent_id)
        if agent and agent.get("name"):
            return agent["name"]
        return agent_id

    entries = []
    replied = set()
    acked = set()
    for map_idx, mapping in enumerate(mappings):
        task = tasks.get(mapping["task_id"])
        if not task:
            continue
        assignee = task["agent_id"]
        removed = members.get(assignee, {}).get("status") == "removed"
        targets = sorted(delivered.get(task["task_id"], []))
        for reply_idx, msg in enumerate(replies_by_task.get(task["task_id"], [])):
            in_reply_to = None
            for created_at, gm_id in targets:
                if created_at <= msg["created_at"]:
                    in_reply_to = gm_id
            # Auto-ack is status, not a reply: it moves the member from
            # awaiting to acked on the original message, never counts as
            # replied, and a later substantive reply clears both.
            msg_is_ack = _reply_is_ack(msg["payload_raw"])
            if in_reply_to:
                if msg_is_ack:
                    acked.add((in_reply_to, task["task_id"]))
                else:
                    replied.add((in_reply_to, task["task_id"]))
            entries.append({
                "_tie": [map_idx, reply_idx],
                "kind": "reply",
                "is_ack": msg_is_ack,
                "entry_id": msg["message_id"],
                "created_at": msg["created_at"],
                "agent_id": assignee,
                "agent_name": name_of(assignee),
                "member_removed": removed,
                "task_id": task["task_id"],
                "task_kind": mapping["kind"],
                "task_status": task["status"],
                "event_type": msg["event_type"],
                "_payload_raw": msg["payload_raw"],
                "in_reply_to": in_reply_to,
            })
        if task["status"] in SYSTEM_ROW_STATUSES:
            entries.append({
                "_tie": [map_idx, len(replies_by_task.get(task["task_id"], []))],
                "kind": "system",
                "is_ack": False,
                "entry_id": f"{task['task_id']}:{task['status']}",
                "created_at": task["updated_at"],
                "agent_id": assignee,
                "agent_name": name_of(assignee),
                "member_removed": removed,
                "task_id": task["task_id"],
                "task_kind": mapping["kind"],
                "status": task["status"],
                "failure_reason": task.get("failure_reason"),
                "in_reply_to": targets[-1][1] if targets else None,
            })
    for gm_idx, gm in enumerate(group_messages):
        gm_is_ack = is_ack_text(gm["text"])
        awaiting = []
        acked_ids = []
        # An ack posted as a group message (owner-relayed or member script)
        # must not start its own awaiting cycle in the UI.
        if not gm_is_ack:
            for d in gm["deliveries"] or []:
                task = tasks.get(d.get("task_id"))
                if d.get("mode") not in (MODE_DISPATCHED, MODE_APPENDED) or task is None:
                    continue
                key = (gm["group_message_id"], task["task_id"])
                if key in replied:
                    continue
                if task["status"] in SYSTEM_ROW_STATUSES:
                    continue
                if key in acked:
                    acked_ids.append(d["agent_id"])
                else:
                    awaiting.append(d["agent_id"])
        sender_agent_id = gm.get("sender_agent_id")
        entries.append({
            "_tie": [gm_idx, 0],
            "kind": "message",
            "is_ack": gm_is_ack,
            "entry_id": gm["group_message_id"],
            "group_message_id": gm["group_message_id"],
            # 客户端乐观气泡对账 (#pbluyv): 回声带回发送时的 client key,
            # 前端按它撤本地气泡, 不靠文案猜, 同文案连发不双显。
            "client_idempotency_key": gm.get("client_idempotency_key"),
            "sender_agent_id": sender_agent_id,
            "sender_name": name_of(sender_agent_id) if sender_agent_id else None,
            "created_at": gm["created_at"],
            "text": gm["text"],
            "mentions": gm["mentions"],
            "deliveries": gm["deliveries"],
            # "delivered, no reply yet" (never a forged reply, spec §3.3).
            "awaiting_reply_agent_ids": awaiting,
            # Delivered, auto-acked, no substantive reply yet. Disjoint
            # from awaiting; a substantive reply removes the member
            # from both.
            "acked_agent_ids": acked_ids,
        })
    entries.sort(key=_entry_key)
    total = len(entries)
    if before_entry_id is not None:
        key = _decode_entry_cursor(before_entry_id)
        if key is None:  # legacy bare entry_id, resolve in-list
            match = next((e for e in entries
                          if e.get("entry_id") == before_entry_id), None)
            if match is None:
                raise GroupChatInvalidCursor("invalid cursor")
            key = _entry_key(match)
        entries = [e for e in entries if _entry_key(e) < key]
    remaining = len(entries)
    # Window slice BEFORE payload parse (B7): cursor pages parse only
    # their window, never full history.
    if tail_limit is not None:
        entries = entries[-tail_limit:] if tail_limit > 0 else []
    for e in entries:
        raw = e.pop("_payload_raw", None)
        if e["kind"] == "reply":
            e["payload"] = db.parse_message_payload(raw)
            e["text"] = _message_text(e["payload"])
    return entries, total, remaining


def timeline(tenant_id, chat_id, limit=TIMELINE_DEFAULT_LIMIT, agent_id=None,
             before_entry_id=None):
    chat = _get_chat_or_404(tenant_id, chat_id, agent_id)
    limit = max(1, min(int(limit), TIMELINE_MAX_LIMIT))
    entries, total, remaining = _timeline_entries(
        chat, tail_limit=limit, before_entry_id=before_entry_id)
    has_more = remaining > len(entries)
    next_cursor = _encode_entry_cursor(entries[0]) \
        if has_more and entries else None
    for e in entries:
        e.pop("_tie", None)
    return {
        "chat_id": chat_id,
        "entries": entries,
        "total": total,
        "total_count": total,
        "has_more": has_more,
        "next_cursor": next_cursor,
    }

def files(tenant_id, chat_id):
    """COMPLETED artifacts of the chat's MAPPED tasks only (tasks put into
    the chat's group_id through /tasks/batch never show up). Download stays
    GET /tasks/{task_id}/artifacts/{artifact_id}."""
    _get_chat_or_404(tenant_id, chat_id)
    out = []
    for mapping in db.list_group_chat_tasks(chat_id):
        task = db.get_task(mapping["task_id"])
        if not task:
            continue
        for artifact in artifact_service.list_artifacts(task):
            if artifact["status"] != "COMPLETED":
                continue
            out.append({
                **artifact,
                "agent_id": task["agent_id"],
                "agent_name": _display_name(task["agent_id"]),
                "task_kind": mapping["kind"],
                "link": f"/tasks/{task['task_id']}/artifacts/{artifact['artifact_id']}",
            })
    out.sort(key=lambda a: a["created_at"])
    return out


# --- handoff ---------------------------------------------------------------


def handoff(tenant_id, chat_id, from_task_id, to_agent_id, note, client_key, auth):
    """POST /group-chats/{id}/handoffs (spec §3.4). Only the owner starts a
    handoff, inside the chat. Rules follow /tasks/{id}/relay: the source
    must be one of this chat's mapped tasks and completed; the target must
    be a current, Active member other than the source's agent; budget is
    checked before anything is created. The new task carries group_id =
    chat_id and relayed_from_task_id = source (so task.relayed fires as for
    a relay), body = note + the source report + its COMPLETED artifacts.
    The existing /relay route is untouched (it still writes group_id=None).
    The receiving member is the new task's main chat (§1 unchanged)."""
    chat = _get_chat_or_404(tenant_id, chat_id)
    key = _derived_handoff_key(chat_id, client_key)
    existing = orchestration.find_dispatched_task(tenant_id, key)
    if existing is not None and db.get_group_chat_task(chat_id, existing["task_id"]):
        task = dict(existing)
        task["stored"] = False
        _audit_dispatch(tenant_id, task, task["agent_id"], auth, chat_id, None,
                        kind="handoff", extra={"relayed_from_task_id": from_task_id})
        audit.record(tenant_id, "group.handoff", chat_id, {
            "chat_id": chat_id, "from_task_id": task.get("relayed_from_task_id"),
            "task_id": task["task_id"], "to_agent_id": task["agent_id"],
            "stored": False, "principal": audit.principal(auth),
        })
        return {"task": task, "relayed_from": task.get("relayed_from_task_id"),
                "artifacts": [], "stored": False}
    if note is not None and len(note) > TEXT_MAX_LENGTH:
        raise ValueError(f"note must be at most {TEXT_MAX_LENGTH} characters")
    mapping = db.get_group_chat_task(chat_id, from_task_id)
    source = db.get_task(from_task_id) if mapping else None
    if source is None or source["tenant_id"] != tenant_id:
        raise ValueError("source task is not a task of this group chat")
    if source["status"] != "completed":
        raise ValueError("task not completed")
    if to_agent_id not in _current_member_ids(chat_id):
        raise ValueError(f"agent {to_agent_id} is not a member of this group chat")
    if to_agent_id == source["agent_id"]:
        raise ValueError("handoff target must differ from the source task's agent")
    agent = db.get_agent(to_agent_id, tenant_id=tenant_id)
    if not agent or agent["status"] != "Active":
        status = agent["status"] if agent else "missing"
        raise ValueError(f"agent {to_agent_id} is {status}, not Active")
    task_class = source["task_class"] if source["task_class"] in budget_service.TASK_CLASSES \
        else GROUP_TASK_CLASS
    task_id = str(uuid.uuid4())
    budget_service.check_allowed_or_raise(
        tenant_id, task_class, task_id=task_id, trace_id=budget_service.new_trace_id(),
    )
    completed = [a for a in artifact_service.list_artifacts(source)
                 if a["status"] == "COMPLETED"]
    body = render_handoff_body(chat, source, completed, note)
    task = orchestration.create_task(
        tenant_id, to_agent_id,
        f"{chat['name']} · 转交: {source['title']}"[:200],
        created_by_agent_id=None,
        task_class=task_class,
        task_id=task_id,
        group_id=chat_id,
        relayed_from_task_id=source["task_id"],
        body=body,
        client_idempotency_key=key,
    )
    # The mapping row and the group.handoff event share one transaction and
    # are written only once: a retry after a crash between create_task and
    # here still lands both, a later retry lands neither again.
    envelope = _envelope(tenant_id, chat_id, "group.handoff", {
        "chat_id": chat_id, "from_task_id": source["task_id"],
        "task_id": task["task_id"], "to_agent_id": to_agent_id,
    })
    db.insert_group_chat_task(chat_id, task["task_id"], to_agent_id, "handoff", None,
                              db.now_iso(), envelope=envelope)
    stored = task.get("stored", True)
    _audit_dispatch(tenant_id, task, to_agent_id, auth, chat_id, None, kind="handoff",
                    extra={"relayed_from_task_id": source["task_id"]})
    audit.record(tenant_id, "group.handoff", chat_id, {
        "chat_id": chat_id, "from_task_id": source["task_id"],
        "task_id": task["task_id"], "to_agent_id": to_agent_id,
        "artifact_count": len(completed), "stored": stored,
        "principal": audit.principal(auth),
    })
    return {"task": task, "relayed_from": source["task_id"], "artifacts": completed,
            "stored": stored}


def render_handoff_body(chat, source, completed_artifacts, note):
    report = None
    if source.get("report_message_id"):
        msg = db.get_message_by_id(source["report_message_id"])
        if msg:
            report = _message_text(msg["payload"])
    lines = [f"[群聊转交] {chat['name']} ({chat['chat_id']})"]
    if note:
        lines.append("主人附言:")
        lines.append(note)
    lines.append(f"源任务: {source['title']} ({source['task_id']}) · 执行成员 "
                 f"{_display_name(source['agent_id'])} ({source['agent_id']})")
    lines.append("源任务报告:")
    lines.append(report if report else "(源任务没有报告)")
    if completed_artifacts:
        lines.append("源任务产物 (COMPLETED):")
        for a in completed_artifacts:
            lines.append(
                f"- {a['artifact_id']} · {a['content_type']} · {a['total_size']} B · "
                f"/tasks/{source['task_id']}/artifacts/{a['artifact_id']}"
            )
    else:
        lines.append("源任务产物: 无")
    return "\n".join(lines)
