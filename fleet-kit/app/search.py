"""Global search (GET /search): one query across tasks, task messages,
group-chat messages and shared-library files.

Matching is a plain substring LIKE (Chinese included); %, _ and \\
in the query are escaped and matched literally. Results carry
type / title / snippet / created_at plus the ids the client needs to
open the detail (task_id for task + task_message, chat_id for
group_message, file_id for file). Isolation lives in the storage
queries: tenant key sees its whole tenant, an agent key only tasks it
participates in and group chats it is a current member of; files
mirror GET /files (plain tenant files for both keys, project
materials only for current project members / the tenant key).

type=file matches the shared file library's display name
(shared_files.name); file bytes/content are not searched.

Dedupe: a task body is searched as part of its task, never again as a
task_message; the per-member dispatch tasks a group message fans out
to are searched once as the group_message, while replies on them and
handoff tasks stay searchable.
"""
from app import storage as db

SEARCH_TYPES = ("task", "task_message", "group_message", "file")
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
SNIPPET_WIDTH = 120


def parse_types(raw):
    """None/blank = every type; unknown names raise ValueError (400)."""
    if raw is None or not str(raw).strip():
        return list(SEARCH_TYPES)
    wanted = [part.strip() for part in str(raw).split(",") if part.strip()]
    unknown = [part for part in wanted if part not in SEARCH_TYPES]
    if unknown:
        raise ValueError(
            "unknown search type(s): " + ", ".join(unknown)
            + "; valid types: " + ", ".join(SEARCH_TYPES)
        )
    # Keep the canonical order whatever order the caller asked in.
    return [t for t in SEARCH_TYPES if t in wanted]


def like_pattern(query):
    escaped = (
        query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def make_snippet(text, query, width=SNIPPET_WIDTH):
    """One-line excerpt centred on the first hit (head of the text when
    the hit is elsewhere, e.g. the task title matched)."""
    flat = " ".join(str(text or "").split())
    if len(flat) <= width:
        return flat
    hit = flat.lower().find(query.lower()) if query else -1
    if hit < 0:
        return flat[:width].rstrip() + "…"
    start = max(0, hit - width // 3)
    end = min(len(flat), start + width)
    start = max(0, end - width)
    snippet = flat[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(flat):
        snippet += "…"
    return snippet


def global_search(tenant_id, agent_id, query, types=None,
                  limit=DEFAULT_LIMIT):
    """agent_id None = tenant key (whole tenant); otherwise the agent
    participant/member isolation applies. limit is per type."""
    wanted = parse_types(types) if isinstance(types, (str, type(None))) \
        else list(types)
    unknown = [t for t in wanted if t not in SEARCH_TYPES]
    if unknown:
        raise ValueError("unknown search type(s): " + ", ".join(unknown))
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    q = (query or "").strip()
    results = []
    counts = {}
    has_more = {}
    if not q:
        return {"query": q, "results": [],
                "counts": {t: 0 for t in wanted},
                "has_more": {t: False for t in wanted}}
    pattern = like_pattern(q)
    # Fetch one extra row per type so has_more is exact, not a guess.
    fetch = limit + 1
    for search_type in wanted:
        if search_type == "task":
            rows = db.search_tasks(tenant_id, pattern, agent_id, fetch)
            items = [_task_result(row, q) for row in rows[:limit]]
        elif search_type == "task_message":
            rows = db.search_task_messages(tenant_id, pattern, agent_id,
                                           fetch)
            items = [_task_message_result(row, q) for row in rows[:limit]]
        elif search_type == "group_message":
            rows = db.search_group_messages(tenant_id, pattern, agent_id,
                                            fetch)
            items = [_group_message_result(row, q) for row in rows[:limit]]
        else:  # file: shared-library display name (GET /files visibility).
            rows = db.search_shared_files(tenant_id, pattern, fetch,
                                          agent_id=agent_id)
            items = [_file_result(row, q) for row in rows[:limit]]
        counts[search_type] = len(items)
        has_more[search_type] = len(rows) > limit
        results.extend(items)
    return {"query": q, "results": results, "counts": counts,
            "has_more": has_more}


def _task_result(row, q):
    body = row.get("body_text") or ""
    title_hit = q.lower() in (row.get("title") or "").lower()
    body_hit = q.lower() in body.lower()
    matched_in = ("title+body" if title_hit and body_hit
                  else "body" if body_hit else "title")
    snippet_source = body if body_hit else (body or row.get("title") or "")
    return {
        "type": "task",
        "id": row["task_id"],
        "task_id": row["task_id"],
        "title": row.get("title") or "",
        "snippet": make_snippet(snippet_source, q),
        "matched_in": matched_in,
        "status": row.get("status") or "",
        "agent_id": row.get("agent_id") or "",
        "created_at": row.get("created_at") or "",
        "updated_at": row.get("updated_at") or "",
    }


def _task_message_result(row, q):
    return {
        "type": "task_message",
        "id": row["message_id"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "title": row.get("task_title") or "",
        "snippet": make_snippet(row.get("text") or "", q),
        "event_type": row.get("event_type") or "",
        "sender_agent_id": row.get("sender_agent_id") or "",
        "created_at": row.get("created_at") or "",
    }


def _group_message_result(row, q):
    return {
        "type": "group_message",
        "id": row["group_message_id"],
        "group_message_id": row["group_message_id"],
        "chat_id": row["chat_id"],
        "title": row.get("chat_name") or "",
        "snippet": make_snippet(row.get("text") or "", q),
        "sender_agent_id": row.get("sender_agent_id") or "",
        "created_at": row.get("created_at") or "",
    }


def _file_result(row, q):
    return {
        "type": "file",
        "id": row["file_id"],
        "file_id": row["file_id"],
        "title": row.get("name") or "",
        "name": row.get("name") or "",
        "snippet": make_snippet(row.get("name") or "", q),
        "content_type": row.get("content_type") or "",
        "size": row.get("size") or 0,
        "uploaded_by_agent_id": row.get("uploaded_by_agent_id") or "",
        "created_at": row.get("created_at") or "",
    }
