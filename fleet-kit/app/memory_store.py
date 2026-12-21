"""Shared memory library: the fleet's one notebook (docs/shared-memory.md).

Three layers, isolation hard-coded here (never left to clients):

  shared     project facts / decided decisions / handoff state / division
             of labour. Whole tenant reads. Writing here must be explicit
             (layer="shared"); nothing lands here by default.
  private    an agent's own memory and the user's private facts. The
             default layer. Only the owner agent reads it; another
             agent's private row is a 404, never a 403, so ids do not
             leak. The tenant key (the user in the app) manages all
             layers -- it is the user's own notebook.
  ephemeral  one task's working context (task_id set). Archived or
             destroyed when the task ends, so it never pollutes the
             long-term layers.

Anti-pollution: every write is signed (author kind + agent id) with a
source and a verified_at time; *every* agent write that touches the
shared layer (create, edit, layer move in or out, rollback, import,
deleting a confirmed shared entry)
lands as status="pending" in the confirmation queue and stays
invisible to other agents until the tenant confirms it; rejecting a
pending edit restores the pre-submit state instead of losing the
confirmed version, and rejecting a pending create marks it
status="rejected". The tenant's own writes are effective at once;
private/ephemeral agent writes never enter the queue. Every submit,
confirm, reject, delete and undo is journaled in memory_write_ops
(before/after snapshots, never exposed through the API), so an
effective write can be undone in strict chain order -- undoing a
create removes it, undoing an edit restores the pre-edit state,
undoing a delete resurrects the row with its revisions -- and the
journal (plus the hash-chained audit log in main) keeps the trace
after the undo. Every update also snapshots the prior version into
memory_revisions, and rollback restores it as a new version.
Anti-staleness: valid_until is optional; an expired row is marked
expired=true and sorted last (down-weighted), never silently deleted.
Privacy: secrets never enter the memory library -- content matching
obvious credential shapes is refused with a pointer to the secret
vault (app/secret_vault.py).
"""
import base64
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone

from app import storage

LAYERS = ("shared", "private", "ephemeral")
MAX_TITLE_CHARS = 200
MAX_CONTENT_CHARS = 100000
MAX_CATEGORY_CHARS = 64
MAX_SOURCE_CHARS = 500

# Narrow, high-confidence credential shapes. Deliberately conservative:
# a false refusal is recoverable (rephrase), a leaked key in a shared
# notebook is not.
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
)


class MemoryError_(ValueError):
    """Refused memory operation; ``status`` is the HTTP status and the
    message is the user-facing Chinese detail."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _now():
    return datetime.now(timezone.utc)


def _now_iso():
    return _now().isoformat()


def _parse_iso(value, field):
    """Optional ISO-8601 timestamp -> normalized UTC iso, or 400."""
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise MemoryError_(400, f"{field} 时间格式不对, 请用 ISO 时间") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _check_secret_free(*texts):
    for text in texts:
        for pattern in _SECRET_PATTERNS:
            if pattern.search(text or ""):
                raise MemoryError_(
                    400,
                    "内容里像是有密钥, 密钥不要放进记忆库, 请放进密钥库")


def _clean(value, field, max_chars, required=False):
    if value is not None and not isinstance(value, str):
        raise MemoryError_(400, f"{field}格式不对")
    text = (value or "").strip()
    if required and not text:
        raise MemoryError_(400, f"{field}不能为空")
    if text and len(text) > max_chars:
        raise MemoryError_(400, f"{field}太长, 最多 {max_chars} 个字符")
    return text or ""


def _is_expired(row, now=None):
    if not row.get("valid_until"):
        return False
    try:
        until = datetime.fromisoformat(row["valid_until"])
    except ValueError:
        return False
    return until <= (now or _now())


def public(row):
    return {
        "memory_id": row["memory_id"],
        "layer": row["layer"],
        "owner_agent_id": row["owner_agent_id"],
        "category": row["category"],
        "title": row["title"],
        "content": row["content"],
        "source": row["source"],
        "author_kind": row["author_kind"],
        "author_agent_id": row["author_agent_id"],
        "important": bool(row["important"]),
        "status": row["status"],
        "task_id": row["task_id"],
        "verified_at": row["verified_at"],
        "valid_until": row["valid_until"],
        "expired": _is_expired(row),
        "confirmed_by": row["confirmed_by"],
        "confirmed_at": row["confirmed_at"],
        "version": row["version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _visible(auth, row):
    """Layer isolation, hard-coded. Tenant (the user) sees everything in
    their own tenant; an agent sees shared-active rows plus its own
    private/ephemeral/pending rows."""
    if auth.get("agent_id") is None:
        return True
    me = auth["agent_id"]
    if row["layer"] == "shared" and row["status"] == "active":
        return True
    return row["owner_agent_id"] == me or row["author_agent_id"] == me


def _editable(auth, row):
    """Only the author (or the tenant) edits/deletes: another agent
    adds its own entry instead of silently rewriting someone else's."""
    if auth.get("agent_id") is None:
        return True
    return row["author_agent_id"] == auth["agent_id"]


def _get_visible(auth, memory_id):
    row = storage.get_memory(memory_id, auth["tenant_id"])
    if row is None or not _visible(auth, row):
        raise MemoryError_(404, "记忆不存在或不属于当前租户")
    return row


def _get_editable(auth, memory_id):
    row = _get_visible(auth, memory_id)
    if not _editable(auth, row):
        raise MemoryError_(403, "只能改自己写的记忆, 有不同意见请另写一条")
    return row


# --- Write journal (confirmation queue + undo chain) -----------------
#
# One memory_write_ops row per submit/decision. decision lifecycle:
# a shared-touching agent submit starts 'pending'; tenant confirm
# flips the whole pending streak (same group_id) to 'effective';
# tenant reject flips it to 'rejected' and restores the pre-streak
# state; tenant/private/ephemeral writes are 'effective' at once;
# undo flips its target (and streak) to 'undone'. confirm/reject/
# undo rows themselves are 'recorded' -- decisions are audited, not
# undo targets; undo always targets the latest effective mutation,
# which is what makes the chain order strict.

def _journal(auth, memory_id, kind, before, after, decision,
             group_id=None, undoes_op_id=None):
    return storage.insert_memory_op({
        "op_id": str(uuid.uuid4()),
        "tenant_id": auth["tenant_id"],
        "memory_id": memory_id,
        "kind": kind,
        "actor_kind": auth.get("auth_kind") or "tenant",
        "actor_agent_id": auth.get("agent_id"),
        "decision": decision,
        "group_id": group_id,
        "undoes_op_id": undoes_op_id,
        "undone_by_op_id": None,
        "before_json": (json.dumps(before, ensure_ascii=False)
                        if before is not None else None),
        "after_json": (json.dumps(after, ensure_ascii=False)
                       if after is not None else None),
        "created_at": _now_iso(),
    })


def _ops(auth, memory_id):
    return storage.list_memory_ops(memory_id, auth["tenant_id"])


def _pending_group(auth, memory_id, row):
    """Group id for a new pending submit: editing an already-pending
    entry joins its streak (one queue item); anything else starts a
    new streak."""
    if row is not None and row["status"] == "pending":
        for op in reversed(_ops(auth, memory_id)):
            if op["decision"] == "pending" and op["group_id"]:
                return op["group_id"]
    return str(uuid.uuid4())


def _streak_ops(ops, group_id):
    return [op for op in ops if group_id and op["group_id"] == group_id
            and op["kind"] in ("create", "update", "rollback",
                               "delete")]


def _snapshot_of(op, which):
    raw = op.get(f"{which}_json")
    return json.loads(raw) if raw else None


_RESTORE_FIELDS = (
    "layer", "owner_agent_id", "category", "title", "content",
    "source", "author_kind", "author_agent_id", "important",
    "status", "task_id", "verified_at", "valid_until",
    "confirmed_by", "confirmed_at",
)


def _restore(auth, memory_id, snapshot):
    """Put the entry back to ``snapshot`` (a full row dict), or remove
    it when snapshot is None (undo/reject of a create). Restoring
    over a live row snapshots the current version into revisions
    first and bumps the version, so history stays monotonic;
    resurrecting a deleted row reinserts it (and its revisions,
    carried in the delete journal) exactly as it was."""
    current = storage.get_memory(memory_id, auth["tenant_id"])
    if snapshot is None:
        if current is not None:
            storage.delete_memory(memory_id, auth["tenant_id"])
        return None
    revisions = snapshot.get("_revisions") or []
    if current is None:
        row = {k: snapshot[k] for k in (
            "memory_id", "tenant_id", *_RESTORE_FIELDS, "version",
            "created_at", "updated_at")}
        restored = storage.insert_memory(row)
        for rev in revisions:
            storage.insert_memory_revision(rev)
        return restored
    _snapshot(current, auth)
    fields = {k: snapshot[k] for k in _RESTORE_FIELDS}
    fields["version"] = current["version"] + 1
    fields["updated_at"] = _now_iso()
    return storage.update_memory_row(memory_id, auth["tenant_id"],
                                     fields)


def create(auth, body, _memory_id=None):
    # _memory_id is import-only (restoring an exported entry keeps its
    # identity so re-importing the same file stays idempotent); the
    # public create endpoint never passes it, so clients cannot pick
    # ids through POST /memories.
    if body.get("layer") is not None and not isinstance(body["layer"], str):
        raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
    if body.get("task_id") is not None and not isinstance(body["task_id"], str):
        raise MemoryError_(400, "task_id 格式不对")
    layer = (body.get("layer") or "private").strip().lower()
    if layer not in LAYERS:
        raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
    title = _clean(body.get("title"), "标题", MAX_TITLE_CHARS, required=True)
    content = _clean(body.get("content"), "内容", MAX_CONTENT_CHARS,
                     required=True)
    category = _clean(body.get("category"), "分类", MAX_CATEGORY_CHARS)
    source = _clean(body.get("source"), "来源", MAX_SOURCE_CHARS)
    task_id = (body.get("task_id") or "").strip() or None
    _check_secret_free(title, content, source, category, task_id or "")
    if layer == "ephemeral" and not task_id:
        raise MemoryError_(400, "临时层记忆要带 task_id, 任务结束才好归档")
    if layer != "ephemeral":
        task_id = None
    important = bool(body.get("important"))
    is_agent = auth.get("agent_id") is not None
    # Every agent write into the shared layer waits in the
    # confirmation queue; the user's own writes are confirmed by
    # definition, and private/ephemeral writes are the author's own
    # notebook, effective at once.
    pending = layer == "shared" and is_agent
    now = _now_iso()
    row = {
        "memory_id": _memory_id or str(uuid.uuid4()),
        "tenant_id": auth["tenant_id"],
        "layer": layer,
        "owner_agent_id": auth.get("agent_id"),
        "category": category,
        "title": title,
        "content": content,
        "source": source,
        "author_kind": auth.get("auth_kind") or "tenant",
        "author_agent_id": auth.get("agent_id"),
        "important": 1 if important else 0,
        "status": "pending" if pending else "active",
        "task_id": task_id,
        "verified_at": _parse_iso(body.get("verified_at"), "核实时间") or now,
        "valid_until": _parse_iso(body.get("valid_until"), "有效期"),
        "confirmed_by": None if pending else (
            None if is_agent else "tenant"),
        "confirmed_at": None if pending or is_agent else now,
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }
    stored = storage.insert_memory(row)
    _journal(auth, stored["memory_id"], "create", None, stored,
             "pending" if pending else "effective",
             group_id=str(uuid.uuid4()) if pending else None)
    return public(stored)


def list_memories(auth, layer=None, category=None, query=None,
                  include_archived=False):
    rows = [r for r in storage.list_memories(auth["tenant_id"])
            if _visible(auth, r)]
    if layer:
        if layer not in LAYERS:
            raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
        rows = [r for r in rows if r["layer"] == layer]
    if category:
        rows = [r for r in rows if r["category"] == category]
    if not include_archived:
        rows = [r for r in rows if r["status"] != "archived"]
    if query:
        needle = query.strip().lower()
        rows = [r for r in rows
                if needle in r["title"].lower()
                or needle in r["content"].lower()
                or needle in r["category"].lower()]
    now = _now()
    # Down-weight expired: still listed and marked, sorted last.
    rows.sort(key=lambda r: (_is_expired(r, now),))
    return {"memories": [public(r) for r in rows]}


def get(auth, memory_id):
    return public(_get_visible(auth, memory_id))


def _snapshot(row, auth):
    storage.insert_memory_revision({
        "memory_id": row["memory_id"],
        "tenant_id": row["tenant_id"],
        "version": row["version"],
        "layer": row["layer"],
        # Status at snapshot time: a pending-era version was never
        # confirmed and must stay hidden from other agents even after
        # a later version is confirmed (see revisions()).
        "status": row["status"],
        "category": row["category"],
        "title": row["title"],
        "content": row["content"],
        "source": row["source"],
        "editor_kind": auth.get("auth_kind") or "tenant",
        "editor_agent_id": auth.get("agent_id"),
        "valid_until": row["valid_until"],
        "created_at": _now_iso(),
    })


def update(auth, memory_id, body):
    row = _get_editable(auth, memory_id)
    fields = {}
    if "title" in body:
        fields["title"] = _clean(body["title"], "标题", MAX_TITLE_CHARS,
                                 required=True)
    if "content" in body:
        fields["content"] = _clean(body["content"], "内容",
                                   MAX_CONTENT_CHARS, required=True)
    if "category" in body:
        fields["category"] = _clean(body["category"], "分类",
                                    MAX_CATEGORY_CHARS)
    if "source" in body:
        fields["source"] = _clean(body["source"], "来源", MAX_SOURCE_CHARS)
    if "valid_until" in body:
        fields["valid_until"] = _parse_iso(body["valid_until"], "有效期")
    if "important" in body:
        fields["important"] = 1 if body["important"] else 0
    if "verified_at" in body:
        fields["verified_at"] = (
            _parse_iso(body["verified_at"], "核实时间") or _now_iso())
    if "task_id" in body and body["task_id"] is not None \
            and not isinstance(body["task_id"], str):
        raise MemoryError_(400, "task_id 格式不对")
    if "layer" in body and body["layer"] is not None \
            and not isinstance(body["layer"], str):
        raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
    if "layer" in body and body["layer"] != row["layer"]:
        # Moving private -> shared is the explicit share act; moving
        # shared -> private is the author retracting it. Either way it
        # must be spelled out, never a side effect.
        layer = (body["layer"] or "").strip().lower()
        if layer not in LAYERS:
            raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
        if layer == "ephemeral" and not (body.get("task_id") or row["task_id"]):
            raise MemoryError_(400, "临时层记忆要带 task_id, 任务结束才好归档")
        fields["layer"] = layer
        fields["task_id"] = (
            (body.get("task_id") or row["task_id"]) if layer == "ephemeral"
            else None)
    _check_secret_free(fields.get("title", ""), fields.get("content", ""),
                       fields.get("source", ""), fields.get("category", ""),
                       fields.get("task_id") or body.get("task_id") or "")
    if not fields:
        return public(row)
    # Editing is writing: an agent's substantive change that touches
    # the shared layer -- editing a shared entry, moving private ->
    # shared, or retracting shared -> private -- goes back to
    # pending and loses its confirmation, so "confirm a harmless
    # version, then swap the content" (or quietly unshare it) cannot
    # bypass the user's confirmation. Rejecting the pending edit
    # restores the pre-submit state (see reject()).
    effective_layer = fields.get("layer", row["layer"])
    # Every agent-writable field must be in this tuple: a field that
    # can be written but is not compared here is a confirmation-queue
    # bypass (verified_at was exactly that, wuse FAIL 6416889574 B1).
    # fields values are already normalized (verified_at/valid_until
    # via _parse_iso to UTC iso, matching the stored form), so a
    # same-value patch stays a noop and does not queue.
    content_changed = any(
        key in fields and fields[key] != row[key]
        for key in ("title", "content", "source", "category", "layer",
                    "valid_until", "important", "verified_at"))
    is_agent = auth.get("agent_id") is not None
    pending = bool(
        is_agent and content_changed
        and (row["layer"] == "shared" or effective_layer == "shared"
             or row["status"] == "pending"))
    if pending:
        fields["status"] = "pending"
        fields["confirmed_by"] = None
        fields["confirmed_at"] = None
    elif (not is_agent and fields.get("important")
            and not row["important"] and row["status"] == "active"):
        fields["confirmed_by"] = "tenant"
        fields["confirmed_at"] = _now_iso()
    _snapshot(row, auth)
    fields["version"] = row["version"] + 1
    fields["updated_at"] = _now_iso()
    stored = storage.update_memory_row(memory_id, auth["tenant_id"],
                                       fields)
    # A tenant edit of a still-pending entry is recorded, not an
    # effective mutation of its own: the queue item it touched is
    # still awaiting the confirm/reject decision.
    _journal(auth, memory_id, "update", row, stored,
             "pending" if pending else
             ("effective" if content_changed
              and stored["status"] != "pending" else "recorded"),
             group_id=(_pending_group(auth, memory_id, row)
                       if pending else None))
    return public(stored)


def delete(auth, memory_id):
    """Delete, journaled with the full row + revisions so undo
    resurrects it exactly; the journal row itself is never deleted.
    An agent deleting its own *confirmed shared* entry is a
    shared-layer write like any other: it queues as a pending
    delete (entry hidden from other agents, tenant confirm deletes,
    reject restores it) instead of bypassing the confirmation gate.
    Tenant deletes, and agent deletes of private/ephemeral/pending/
    rejected own entries, are effective at once."""
    row = _get_editable(auth, memory_id)
    before = {**row, "_revisions": storage.list_memory_revisions(
        memory_id, auth["tenant_id"])}
    if (auth.get("agent_id") is not None and row["layer"] == "shared"
            and row["status"] == "active"):
        stored = storage.update_memory_row(
            memory_id, auth["tenant_id"], {
                "status": "pending", "confirmed_by": None,
                "confirmed_at": None,
                "version": row["version"] + 1,
                "updated_at": _now_iso()})
        op = _journal(auth, memory_id, "delete", before, stored,
                      "pending", group_id=str(uuid.uuid4()))
        return {"deleted": False, "pending": True,
                "memory_id": row["memory_id"], "status": "pending",
                "op_id": op["op_id"]}
    storage.delete_memory(memory_id, auth["tenant_id"])
    op = _journal(auth, memory_id, "delete", before, None, "effective")
    return {"deleted": True, "memory_id": row["memory_id"],
            "op_id": op["op_id"]}


def _tenant_only(auth, what):
    if auth.get("agent_id") is not None:
        raise MemoryError_(403, f"{what}只能由用户本人做")


def confirm(auth, memory_id):
    """Tenant confirms a pending shared write: the whole pending
    streak becomes effective and other agents can read it.
    Confirming an already-active entry is idempotent (no state
    change, no duplicate journal row)."""
    _tenant_only(auth, "确认共享记忆写入")
    row = _get_visible(auth, memory_id)
    if row["status"] == "active":
        return {**public(row), "already_confirmed": True}
    if row["status"] != "pending":
        raise MemoryError_(409, "这条记忆不在待确认状态")
    ops = _ops(auth, memory_id)
    group_id = next((op["group_id"] for op in reversed(ops)
                     if op["decision"] == "pending"), None)
    streak = _streak_ops(ops, group_id)
    # Confirming a pending delete actually deletes; confirming any
    # other pending write activates it.
    if any(op["kind"] == "delete" and op["decision"] == "pending"
           for op in streak):
        storage.delete_memory(memory_id, auth["tenant_id"])
        stored = None
    else:
        now = _now_iso()
        stored = storage.update_memory_row(memory_id, auth["tenant_id"], {
            "status": "active", "confirmed_by": "tenant",
            "confirmed_at": now, "updated_at": now,
        })
    for op in streak:
        if op["decision"] == "pending":
            storage.update_memory_op(op["op_id"], auth["tenant_id"],
                                     {"decision": "effective"})
    op = _journal(auth, memory_id, "confirm", row, stored, "recorded",
                  group_id=group_id)
    if stored is None:
        return {"deleted": True, "memory_id": memory_id,
                "status": "deleted", "op_id": op["op_id"]}
    return {**public(stored), "op_id": op["op_id"]}


def reject(auth, memory_id):
    """Tenant rejects a pending shared write: it never takes
    effect. A rejected create is marked status='rejected' (author
    and tenant still see it, other agents never did); a rejected
    edit/move/rollback restores the exact pre-submit state, so the
    previously confirmed version is not lost. Rejecting an
    already-rejected entry is idempotent."""
    _tenant_only(auth, "拒绝共享记忆写入")
    row = _get_visible(auth, memory_id)
    if row["status"] == "rejected":
        return {**public(row), "already_rejected": True}
    if row["status"] != "pending":
        raise MemoryError_(
            409, "这条记忆不在待确认状态, 已生效的写入请用撤销")
    ops = _ops(auth, memory_id)
    group_id = next((op["group_id"] for op in reversed(ops)
                     if op["decision"] == "pending"), None)
    streak = [op for op in _streak_ops(ops, group_id)
              if op["decision"] == "pending"]
    restore = _snapshot_of(streak[0], "before") if streak else None
    if restore is None:
        _snapshot(row, auth)
        stored = storage.update_memory_row(
            memory_id, auth["tenant_id"], {
                "status": "rejected", "confirmed_by": None,
                "confirmed_at": None,
                "version": row["version"] + 1,
                "updated_at": _now_iso()})
    else:
        stored = _restore(auth, memory_id, restore)
    for op in streak:
        storage.update_memory_op(op["op_id"], auth["tenant_id"],
                                 {"decision": "rejected"})
    op = _journal(auth, memory_id, "reject", row, stored, "recorded",
                  group_id=group_id)
    return {**public(stored), "op_id": op["op_id"]}


def _entry_author(auth, memory_id, row, ops):
    if row is not None:
        return row["author_agent_id"]
    for op in reversed(ops):
        for which in ("after", "before"):
            snap = _snapshot_of(op, which)
            if snap and "author_agent_id" in snap:
                return snap["author_agent_id"]
    return None


def undo(auth, memory_id, op_id=None):
    """Undo the latest effective write, restoring the exact
    pre-write state (create -> gone, edit/rollback -> prior state,
    delete -> resurrected with revisions). Chain order is strict:
    only the latest not-yet-undone effective mutation can be
    undone; naming an older op_id is a 409, and the next undo then
    targets the previous write. Confirm/reject decisions are not
    undo targets -- undo reverts the underlying write. The tenant
    may undo anything in the tenant; an agent may undo only its
    own writes to its own entries (never a tenant write, never
    someone else's entry). The journal and audit traces stay."""
    row = storage.get_memory(memory_id, auth["tenant_id"])
    ops = _ops(auth, memory_id)
    if row is None and not ops:
        raise MemoryError_(404, "记忆不存在或不属于当前租户")
    is_agent = auth.get("agent_id") is not None
    if is_agent:
        if row is not None and not _visible(auth, row):
            raise MemoryError_(404, "记忆不存在或不属于当前租户")
        author = _entry_author(auth, memory_id, row, ops)
        if author != auth["agent_id"]:
            if row is None:
                # Deleted entry: do not leak that it ever existed.
                raise MemoryError_(404, "记忆不存在或不属于当前租户")
            raise MemoryError_(403, "只能撤销自己写的记忆")
    if row is not None and row["status"] == "pending":
        raise MemoryError_(
            409, "有待确认的写入, 先确认或拒绝再撤销")
    targets = [op for op in ops
               if op["kind"] in ("create", "update", "rollback",
                                 "delete")
               and op["decision"] == "effective"
               and not op["undone_by_op_id"]]
    if not targets:
        raise MemoryError_(409, "没有可撤销的已生效写入")
    target = targets[-1]
    if op_id is not None and op_id != target["op_id"]:
        raise MemoryError_(
            409, "撤销必须按链顺序: 先撤销最近一次已生效写入")
    if is_agent and target["actor_agent_id"] != auth["agent_id"]:
        raise MemoryError_(403, "只能撤销自己提交的写入")
    # A confirmed pending streak undoes to the pre-streak state,
    # not to an intermediate pending version.
    streak = _streak_ops(ops, target["group_id"]) \
        if target["group_id"] else [target]
    restore = _snapshot_of(streak[0], "before")
    stored = _restore(auth, memory_id, restore)
    op = _journal(auth, memory_id, "undo", row, stored, "recorded",
                  group_id=target["group_id"],
                  undoes_op_id=target["op_id"])
    for item in streak:
        if item["decision"] == "effective":
            storage.update_memory_op(
                item["op_id"], auth["tenant_id"],
                {"decision": "undone", "undone_by_op_id": op["op_id"]})
    if stored is None:
        return {"deleted": True, "memory_id": memory_id,
                "op_id": op["op_id"], "undone_op_id": target["op_id"]}
    return {**public(stored), "op_id": op["op_id"],
            "undone_op_id": target["op_id"]}


def ops(auth, memory_id):
    """The write journal for one entry (submit/confirm/reject/
    delete/undo trace), tenant or author only, snapshots stripped
    to layer/status/version/title -- never content."""
    row = storage.get_memory(memory_id, auth["tenant_id"])
    journal = _ops(auth, memory_id)
    if row is None and not journal:
        raise MemoryError_(404, "记忆不存在或不属于当前租户")
    if auth.get("agent_id") is not None:
        if row is not None and not _visible(auth, row):
            raise MemoryError_(404, "记忆不存在或不属于当前租户")
        if _entry_author(auth, memory_id, row,
                         journal) != auth["agent_id"]:
            if row is None:
                raise MemoryError_(404, "记忆不存在或不属于当前租户")
            raise MemoryError_(403, "写入记录只有作者和用户能看")

    def brief(snap):
        if not snap:
            return None
        return {k: snap.get(k) for k in
                ("layer", "status", "version", "title")}

    return {"ops": [{
        "op_id": op["op_id"], "seq": op["seq"], "kind": op["kind"],
        "actor_kind": op["actor_kind"],
        "actor_agent_id": op["actor_agent_id"],
        "decision": op["decision"], "group_id": op["group_id"],
        "undoes_op_id": op["undoes_op_id"],
        "undone_by_op_id": op["undone_by_op_id"],
        "before": brief(_snapshot_of(op, "before")),
        "after": brief(_snapshot_of(op, "after")),
        "created_at": op["created_at"],
    } for op in journal]}


def archive(auth, memory_id):
    row = _get_editable(auth, memory_id)
    if row["layer"] != "ephemeral":
        raise MemoryError_(409, "只有临时层记忆可以归档")
    return public(storage.update_memory_row(memory_id, auth["tenant_id"], {
        "status": "archived", "updated_at": _now_iso(),
    }))


def archive_task(auth, task_id, destroy=False):
    """Task end: archive (default) or destroy its ephemeral context.
    An agent only touches its own rows; the tenant touches all."""
    rows = [r for r in storage.list_memories(auth["tenant_id"])
            if r["layer"] == "ephemeral" and r["task_id"] == task_id
            and _editable(auth, r) and r["status"] != "archived"]
    for row in rows:
        if destroy:
            storage.delete_memory(row["memory_id"], auth["tenant_id"])
        else:
            storage.update_memory_row(row["memory_id"], auth["tenant_id"], {
                "status": "archived", "updated_at": _now_iso()})
    return {"task_id": task_id, "destroyed" if destroy else "archived":
            len(rows)}


def revisions(auth, memory_id):
    row = _get_visible(auth, memory_id)
    revs = storage.list_memory_revisions(memory_id, auth["tenant_id"])
    if auth.get("agent_id") is not None and not _editable(auth, row):
        # Sharing the current version does not publish the private-era
        # draft history, and confirming a later version does not
        # publish the pending-era one: other agents only see revisions
        # that were shared AND active (confirmed) when snapshotted.
        revs = [r for r in revs
                if r["layer"] == "shared" and r.get("status") == "active"]
    return {"revisions": [
        {
            "version": r["version"], "layer": r["layer"],
            "status": r.get("status"),
            "category": r["category"], "title": r["title"],
            "content": r["content"], "source": r["source"],
            "editor_kind": r["editor_kind"],
            "editor_agent_id": r["editor_agent_id"],
            "valid_until": r["valid_until"],
            "created_at": r["created_at"],
        }
        for r in revs
    ]}


def rollback(auth, memory_id, version):
    row = _get_editable(auth, memory_id)
    rev = storage.get_memory_revision(memory_id, auth["tenant_id"], version)
    if rev is None:
        raise MemoryError_(404, "这个版本不存在")
    _snapshot(row, auth)
    fields = {
        "layer": rev["layer"], "category": rev["category"],
        "title": rev["title"], "content": rev["content"],
        "source": rev["source"], "valid_until": rev["valid_until"],
        "task_id": row["task_id"] if rev["layer"] == "ephemeral" else None,
        "version": row["version"] + 1, "updated_at": _now_iso(),
    }
    # Rollback is writing too: an agent rolling back into, out of,
    # or within the shared layer waits for the user's confirmation
    # again, exactly like an edit.
    pending = bool(
        auth.get("agent_id") is not None
        and (row["layer"] == "shared" or rev["layer"] == "shared"
             or row["status"] == "pending"))
    if pending:
        fields["status"] = "pending"
        fields["confirmed_by"] = None
        fields["confirmed_at"] = None
    stored = storage.update_memory_row(memory_id, auth["tenant_id"],
                                       fields)
    _journal(auth, memory_id, "rollback", row, stored,
             "pending" if pending else "effective",
             group_id=(_pending_group(auth, memory_id, row)
                       if pending else None))
    return public(stored)


MAX_IMPORT_ITEMS = 500


# Export writes one marker comment per entry carrying the fields a
# heading cannot (memory_id/layer/category/source/important/
# valid_until) as base64url JSON, escapes heading-shaped content
# lines with a leading backslash, and escapes title newlines -- so
# the markdown rendering
# re-imports verbatim instead of splitting on "##" lines that live
# inside an entry's content. Plain fleet markdown (no markers) still
# imports by level-1/2 headings, fence-aware: a "##" inside a code
# fence is content, not a new entry.
_ENTRY_MARKER_RE = re.compile(
    r"^<!-- octopus-memory-entry(?::v1:([A-Za-z0-9_-]+))? -->$")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")
_ESCAPED_HEADING_RE = re.compile(r"^\\+[ \t]*#{1,2} ")


def _escape_title(title):
    return (title.replace("\\", "\\\\")
            .replace("\r", "\\r").replace("\n", "\\n"))


def _unescape_title(title):
    return re.sub(r"\\(\\|n|r)",
                  lambda m: {"\\": "\\", "n": "\n", "r": "\r"}[m.group(1)],
                  title)


def _needs_escape(stripped):
    return (stripped.startswith(("# ", "## "))
            or _ESCAPED_HEADING_RE.match(stripped)
            or stripped.startswith("<!-- octopus-memory-entry")
            or re.match(r"^\\+[ \t]*<!-- octopus-memory-entry", stripped))


def _escape_content(content):
    return "\n".join(
        "\\" + line if _needs_escape(line.strip()) else line
        for line in content.splitlines())


def _unescape_line(line):
    if line.startswith("\\") and _needs_escape(line[1:].strip()):
        return line[1:]
    return line


def _split_markdown(text, default_title):
    """Split markdown into item dicts. Exported entries (marker +
    heading) round-trip verbatim; plain documents split on level-1/2
    headings outside code fences, content before the first heading
    keeping the document title."""
    entries = []
    title = default_title
    meta = {}
    marked = False
    awaiting_title = False
    buf = []
    fence = None  # (char, length) while inside a code fence

    def flush():
        body = "\n".join(buf).strip()
        if body:
            entries.append({"title": title, "content": body, **meta})

    for line in text.splitlines():
        stripped = line.strip()
        marker = _ENTRY_MARKER_RE.match(stripped)
        if marker:
            # A marker is an entry boundary even inside an unclosed
            # fence in the previous entry's content.
            flush()
            buf = []
            fence = None
            title = default_title
            meta = {}
            if marker.group(1):
                try:
                    decoded = json.loads(base64.urlsafe_b64decode(
                        marker.group(1) + "=" * (-len(marker.group(1)) % 4)))
                    if isinstance(decoded, dict):
                        meta = {k: decoded[k] for k in
                                ("memory_id", "tenant_id", "layer",
                                 "category", "source",
                                 "important", "valid_until")
                                if k in decoded}
                except (ValueError, UnicodeDecodeError):
                    meta = {}
            marked = True
            awaiting_title = True
            continue
        if fence is not None:
            buf.append(_unescape_line(line) if marked else line)
            close = _FENCE_RE.match(stripped)
            if (close and close.group(1)[0] == fence[0]
                    and len(close.group(1)) >= fence[1]
                    and not close.group(2).strip()):
                fence = None
            continue
        opened = _FENCE_RE.match(stripped)
        if opened and not (opened.group(1)[0] == "`"
                           and "`" in opened.group(2)):
            fence = (opened.group(1)[0], len(opened.group(1)))
            buf.append(line)
            continue
        if stripped.startswith("# ") or stripped.startswith("## "):
            if not awaiting_title:
                flush()
                meta = {}
                marked = False
            # Strip only the heading marker, so a title that itself
            # starts with "#" survives the round trip.
            heading = re.sub(r"^#{1,2}[ \t]+", "", stripped).strip()
            title = ((_unescape_title(heading) if marked else heading)
                     [:MAX_TITLE_CHARS] or default_title)
            awaiting_title = False
            buf = []
            continue
        buf.append(_unescape_line(line) if marked else line)
    flush()
    return entries


def import_memories(auth, body):
    """Bulk import: {"items": [{title, content, ...}, ...]} or
    {"markdown": "...", "title": "doc title"} (split on headings).
    Layer/category/source defaults apply to every item unless the
    item overrides them. Idempotent by memory_id when the item
    carries one (exports do, in items and in the markdown marker):
    it matches the existing visible row with that id in this tenant
    -- never another tenant's row, and a change to someone else's
    entry is refused by the same _editable rule as PATCH. An id
    that matches nothing creates a new entry under that id instead
    of falling back to the title key, so same-layer duplicate
    titles each survive an export -> empty-library re-import
    instead of collapsing onto the first row created. An id taken
    by a row this caller cannot match (foreign tenant, invisible,
    archived) creates under a fresh id; re-importing that same
    foreign file then matches the copy by its full field tuple
    and skips, so it converges instead of duplicating every time.
    Only items without an id fall back to the (layer, title) key.
    A matched
    entry is skipped only when every field (title/content/
    category/source/valid_until/important, plus layer when the
    item itself carries one) matches, and updated when any of them
    changed (old version goes to revisions), so re-importing the
    same file never duplicates and a field-only change is never
    silently dropped. Fields an item does not mention keep their
    existing values instead of being cleared. Per-item failures
    are reported, not fatal to the batch."""
    if not isinstance(body, dict):
        raise MemoryError_(400, "导入内容格式不对")
    layer = (body.get("layer") or "shared")
    if not isinstance(layer, str) or layer.strip().lower() not in LAYERS:
        raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
    layer = layer.strip().lower()
    items = body.get("items")
    if items is None and isinstance(body.get("markdown"), str):
        doc_title = _clean(body.get("title"), "标题", MAX_TITLE_CHARS) or "导入记忆"
        items = _split_markdown(body["markdown"], doc_title)
    if not isinstance(items, list) or not items:
        raise MemoryError_(400, "没有可导入的条目")
    if len(items) > MAX_IMPORT_ITEMS:
        raise MemoryError_(400, f"一次最多导入 {MAX_IMPORT_ITEMS} 条")
    existing = {}
    by_id = {}
    visible_rows = []
    for row in storage.list_memories(auth["tenant_id"]):
        if _visible(auth, row) and row["status"] != "archived":
            existing[(row["layer"], row["title"])] = row
            by_id[row["memory_id"]] = row
            visible_rows.append(row)

    def remember(entry, alias_id=None):
        # Refresh the snapshots so a duplicate later in the same
        # batch compares against the created/updated row, under both
        # its title key and its id (plus the file's id when the row
        # had to be created under a fresh one, see below).
        snap = {
            "layer": entry["layer"], "title": entry["title"],
            "content": entry["content"],
            "category": entry["category"],
            "source": entry["source"],
            "valid_until": entry["valid_until"],
            "important": 1 if entry["important"] else 0,
            "memory_id": entry["memory_id"],
            "author_agent_id": entry["author_agent_id"],
            "owner_agent_id": entry["owner_agent_id"],
            "status": entry["status"],
        }
        existing[(snap["layer"], snap["title"])] = snap
        by_id[snap["memory_id"]] = snap
        for pos, old in enumerate(visible_rows):
            if old["memory_id"] == snap["memory_id"]:
                visible_rows[pos] = snap
                break
        else:
            visible_rows.append(snap)
        if alias_id:
            by_id[alias_id] = snap
        return snap
    created = updated = skipped = 0
    errors = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append({"index": index, "error": "条目格式不对"})
            continue

        def pick(key, default=None):
            if key in item:
                return item[key], True
            if key in body:
                return body[key], True
            return default, False

        item_layer, _ = pick("layer", layer)
        category, has_category = pick("category", "")
        source, has_source = pick("source", "")
        important, has_important = pick("important", False)
        valid_until, has_valid_until = pick("valid_until")
        task_id, _ = pick("task_id")
        title = str(item.get("title") or "").strip()
        try:
            if (not isinstance(item_layer, str)
                    or item_layer.strip().lower() not in LAYERS):
                raise MemoryError_(400, "层级只能是 shared / private / ephemeral")
            item_layer = item_layer.strip().lower()
            raw_id = item.get("memory_id")
            if raw_id is not None and not isinstance(raw_id, str):
                raise MemoryError_(400, "memory_id 格式不对")
            if has_important and not isinstance(important, bool):
                raise MemoryError_(400, "important 格式不对")
            memory_id = (raw_id.strip()
                         if isinstance(raw_id, str) and raw_id.strip()
                         else None)
            if memory_id is not None:
                if len(memory_id) > 128:
                    raise MemoryError_(400, "memory_id 太长")
                _check_secret_free(memory_id)
            # Id first: by_id only holds this tenant's visible,
            # non-archived rows, so a foreign or invisible id simply
            # matches nothing and creates (below) instead of leaking
            # or overwriting. No id -> (layer, title) fallback.
            prior = (by_id.get(memory_id) if memory_id is not None
                     else existing.get((item_layer, title)))
            if prior is not None:
                # Full-field comparison; unmentioned fields keep the
                # existing value, mentioned ones must match exactly
                # (normalized the way create/update store them).
                effective = {
                    "title": _clean(item.get("title"), "标题",
                                    MAX_TITLE_CHARS, required=True),
                    "content": _clean(item.get("content"), "内容",
                                      MAX_CONTENT_CHARS, required=True),
                    "category": (_clean(category, "分类", MAX_CATEGORY_CHARS)
                                 if has_category else prior["category"]),
                    "source": (_clean(source, "来源", MAX_SOURCE_CHARS)
                               if has_source else prior["source"]),
                    "valid_until": (_parse_iso(valid_until, "有效期")
                                    if has_valid_until
                                    else prior["valid_until"]),
                    "important": (bool(important) if has_important
                                  else bool(prior["important"])),
                }
                # Only a layer the item itself carries (export items
                # and marker meta do) may move a matched entry; a
                # batch-level default must not silently move e.g. a
                # private row matched by id into shared.
                if "layer" in item:
                    effective["layer"] = item_layer
                    effective["task_id"] = task_id
                if (effective["title"] == prior["title"]
                        and effective.get("layer", prior["layer"])
                        == prior["layer"]
                        and effective["content"] == prior["content"]
                        and effective["category"] == prior["category"]
                        and effective["source"] == prior["source"]
                        and effective["valid_until"] == prior["valid_until"]
                        and effective["important"] == bool(prior["important"])):
                    skipped += 1
                    continue
                if not _editable(auth, prior):
                    errors.append({"index": index, "title": title,
                                   "error": "同名条目是别人写的, 不能覆盖"})
                    continue
                entry = update(auth, prior["memory_id"], effective)
                old_key = (prior["layer"], prior["title"])
                remember(entry, alias_id=memory_id)
                # A rename/layer move must not leave the old title
                # key pointing at this row for later no-id items.
                if (old_key != (entry["layer"], entry["title"])
                        and existing.get(old_key, {}).get("memory_id")
                        == entry["memory_id"]):
                    del existing[old_key]
                updated += 1
            else:
                create_body = {
                    "layer": item_layer, "category": category,
                    "source": source, "title": item.get("title", ""),
                    "content": item.get("content", ""),
                    "important": important, "task_id": task_id,
                    "valid_until": valid_until,
                }
                twin = None
                try:
                    # Keep the exported id so restoring into an empty
                    # library preserves identity (and duplicate
                    # titles stay distinct rows).
                    entry = create(auth, create_body,
                                   _memory_id=memory_id)
                except sqlite3.IntegrityError:
                    # The id is already taken by a row this caller
                    # cannot match (another tenant's, an invisible or
                    # archived row). A previous import of this same
                    # foreign file already created a copy here under
                    # a fresh id, but the file-id -> fresh-id mapping
                    # is not stored, so match that copy by its full
                    # field tuple among visible rows (duplicate
                    # titles are told apart by the rest of the
                    # tuple): an exact hit is the same entry already
                    # imported, skip it instead of duplicating on
                    # every re-import. No exact hit: create under a
                    # fresh id, never overwriting or leaking the
                    # row that holds the id.
                    want = {
                        "layer": item_layer,
                        "title": _clean(item.get("title"), "标题",
                                        MAX_TITLE_CHARS, required=True),
                        "content": _clean(item.get("content"), "内容",
                                          MAX_CONTENT_CHARS,
                                          required=True),
                        "category": _clean(category, "分类",
                                           MAX_CATEGORY_CHARS),
                        "source": _clean(source, "来源", MAX_SOURCE_CHARS),
                        "valid_until": _parse_iso(valid_until, "有效期"),
                        "important": bool(important),
                    }
                    for row in visible_rows:
                        if (row["layer"] == want["layer"]
                                and row["title"] == want["title"]
                                and row["content"] == want["content"]
                                and row["category"] == want["category"]
                                and row["source"] == want["source"]
                                and row["valid_until"]
                                == want["valid_until"]
                                and bool(row["important"])
                                == want["important"]):
                            twin = row
                            break
                    entry = None if twin is not None else create(
                        auth, create_body)
                if twin is not None:
                    by_id[memory_id] = twin
                    skipped += 1
                else:
                    remember(entry, alias_id=memory_id)
                    created += 1
        except MemoryError_ as exc:
            errors.append({"index": index, "title": title, "error": str(exc)})
    return {"created": created, "updated": updated, "skipped": skipped,
            "errors": errors, "total": len(items)}


def export_memories(auth, layer=None):
    """Everything the caller can see, as import-shaped items plus a
    markdown rendering. Both forms round-trip without loss and
    carry each entry's memory_id (items field / marker meta), so
    duplicate titles stay distinct on re-import: the markdown
    marker holds the non-heading fields, escapes heading-shaped
    content lines and title newlines, and re-imports verbatim
    (see _split_markdown)."""
    result = list_memories(auth, layer=layer, include_archived=True)
    # #a132nv: stamp the exporting tenant top-level, per item, and in
    # the markdown marker meta, so import can refuse this package in
    # any other tenant in whichever shape it is carried over.
    items = [{
        "memory_id": m["memory_id"], "tenant_id": auth["tenant_id"],
        "layer": m["layer"], "category": m["category"],
        "title": m["title"], "content": m["content"],
        "source": m["source"], "important": m["important"],
        "valid_until": m["valid_until"],
    } for m in result["memories"]]
    lines = []
    for m in result["memories"]:
        meta = {k: m[k] for k in ("memory_id", "layer", "category",
                                  "source", "important", "valid_until")}
        meta["tenant_id"] = auth["tenant_id"]
        encoded = base64.urlsafe_b64encode(
            json.dumps(meta, ensure_ascii=False).encode()).decode()
        lines.append(f"<!-- octopus-memory-entry:v1:{encoded.rstrip('=')} -->")
        lines.append(f"## {_escape_title(m['title'])}")
        lines.append("")
        lines.append(_escape_content(m["content"]))
        lines.append("")
    return {"tenant_id": auth["tenant_id"], "items": items,
            "markdown": "\n".join(lines), "total": len(items)}
