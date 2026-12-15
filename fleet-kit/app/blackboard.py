"""Classroom Blackboard & Shared Brief for cross-vendor agents.

Models Octopus as a shared classroom:
- The Blackboard holds shared facts, rules, and task notices visible to every
  agent in the tenant (whether active now or joining later).
- Mentioned agents (@agent) are woken to act; unmentioned agents stay silent
  (zero LLM spend / zero noise) while still receiving the blackboard context
  automatically on their next wake or `classroom_brief` call.
"""
from datetime import datetime, timezone
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import api_adapter as adapter_service
from app import orchestration as orchestrator
from app import storage as db
from app import wake_notify
from app.identity import require_api_key

router = APIRouter(tags=["blackboard"])

VALID_KINDS = ("fact", "task_notice", "rule", "handoff_note")
_MENTION_RE = re.compile(r"@([A-Za-z0-9_.-]+)")


def _require_api_or_bearer(request: Request):
    key = request.headers.get("x-api-key")
    if not key:
        hdr = request.headers.get("authorization") or ""
        if hdr.lower().startswith("bearer "):
            key = hdr[7:].strip()
    return require_api_key(request, x_api_key=key)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_mentions(content: str, explicit: list[str] | None, tenant_id: str) -> list[str]:
    known = {a["agent_id"] for a in db.list_agents(tenant_id=tenant_id)}
    picked: list[str] = []
    for raw in list(explicit or []) + _MENTION_RE.findall(content or ""):
        aid = raw.strip()
        if aid and aid in known and aid not in picked:
            picked.append(aid)
    return picked


def post_to_blackboard(
    tenant_id: str,
    *,
    author: str,
    content: str,
    title: str = "",
    kind: str = "fact",
    mentions: list[str] | None = None,
    pinned: bool = False,
    task_id: str | None = None,
    notify_mentioned: bool = True,
) -> dict:
    clean_content = (content or "").strip()[:8000]
    if not clean_content:
        raise HTTPException(status_code=400, detail="content is required")
    clean_kind = (kind or "fact").strip()
    if clean_kind not in VALID_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be one of {', '.join(VALID_KINDS)}",
        )
    clean_title = (title or "").strip()[:256]
    resolved_mentions = _extract_mentions(clean_content, mentions, tenant_id)
    now = _now_iso()
    post = db.insert_blackboard_post(
        post_id=f"bb-{uuid.uuid4().hex[:12]}",
        tenant_id=tenant_id,
        author=(author or "owner").strip()[:128],
        kind=clean_kind,
        title=clean_title,
        content=clean_content,
        mentions=resolved_mentions,
        pinned=bool(pinned),
        task_id=task_id,
        created_at=now,
    )

    dispatched_tasks: list[dict] = []
    if notify_mentioned and resolved_mentions:
        prompt_text = f"[教室黑板 @{', @'.join(resolved_mentions)}] {clean_title + ': ' if clean_title else ''}{clean_content}"
        for target in resolved_mentions:
            if target == author:
                continue
            t = orchestrator.create_task(
                tenant_id,
                target,
                clean_title or f"黑板点名: {clean_content[:40]}",
                created_by_agent_id=None if author == "owner" else author,
                body=clean_content,
                level="urgent",
            )
            dispatched_tasks.append({"agent_id": target, "task_id": t["task_id"]})
            wake_notify.notify(
                tenant_id,
                target,
                "group_mention",
                task_id=t["task_id"],
                sender_agent_id=author if author != "owner" else "console",
                level="urgent",
            )
            adapter_service.maybe_auto_invoke(
                tenant_id,
                target,
                reason="group_mention",
                prompt=prompt_text,
                task_id=t["task_id"],
                sender_agent_id=author if author != "owner" else "console",
                context="来自教室黑板点名（未点名的同学保持静默但均已知情）",
                level="urgent",
            )

    return {**post, "dispatched_tasks": dispatched_tasks}


def build_blackboard_context(tenant_id: str, *, limit: int = 8) -> str:
    """Build a concise classroom-blackboard summary for identity packets
    and onboarding briefs so every agent stays silently informed."""
    posts = db.list_blackboard_posts(tenant_id, limit=limit)
    tasks = db.list_tasks(tenant_id=tenant_id)
    active_tasks = [
        t for t in tasks
        if t.get("status") not in ("Completed", "Cancelled", "Failed", "Archived")
    ][:6]

    sections: list[str] = []
    if posts:
        lines = ["教室黑板 (全员共享事实与公告; 仅被 @点名 的同学行动, 未点名保持静默知情):"]
        for p in posts:
            pin_tag = "[置顶]" if p["pinned"] else f"[{p['kind']}]"
            head = f"{p['title']}: " if p["title"] else ""
            m_tag = f" (@{', @'.join(p['mentions'])})" if p["mentions"] else ""
            lines.append(f"- {pin_tag} {p['author']}: {head}{p['content'][:280]}{m_tag}")
        sections.append("\n".join(lines))

    if active_tasks:
        t_lines = ["教室当前进行中任务 (跨成员可见):"]
        for t in active_tasks:
            t_lines.append(
                f"- [{t.get('status')}] @{t.get('agent_id')}: {t.get('title')} (task_id={t.get('task_id')})"
            )
        sections.append("\n".join(t_lines))

    return "\n\n".join(sections)


def get_classroom_brief_data(tenant_id: str, *, limit: int = 12) -> dict:
    posts = db.list_blackboard_posts(tenant_id, limit=limit)
    tasks = db.list_tasks(tenant_id=tenant_id)
    active_tasks = [
        {
            "task_id": t["task_id"],
            "agent_id": t["agent_id"],
            "title": t["title"],
            "status": t["status"],
            "updated_at": t.get("updated_at"),
        }
        for t in tasks
        if t.get("status") not in ("Completed", "Cancelled", "Failed", "Archived")
    ][:limit]
    handoffs = []
    if hasattr(db, "list_task_handoffs"):
        handoffs = db.list_task_handoffs(tenant_id, limit=min(limit, 10))
    return {
        "blackboard": posts,
        "active_tasks": active_tasks,
        "latest_handoffs": handoffs,
        "formatted_context": build_blackboard_context(tenant_id, limit=min(limit, 10)),
    }


class BlackboardPostIn(BaseModel):
    title: str = ""
    content: str = Field(..., min_length=1)
    kind: str = "fact"
    mentions: list[str] = Field(default_factory=list)
    pinned: bool = False
    task_id: str | None = None
    notify_mentioned: bool = True


class BlackboardPinIn(BaseModel):
    pinned: bool = True


@router.post("/blackboard")
def create_blackboard_post(
    body: BlackboardPostIn,
    auth=Depends(_require_api_or_bearer),
):
    author = auth.get("agent_id") or "owner"
    return post_to_blackboard(
        auth["tenant_id"],
        author=author,
        title=body.title,
        content=body.content,
        kind=body.kind,
        mentions=body.mentions,
        pinned=body.pinned,
        task_id=body.task_id,
        notify_mentioned=body.notify_mentioned,
    )


@router.get("/blackboard")
def read_blackboard(
    limit: int = Query(default=20, ge=1, le=100),
    pinned_only: bool = Query(default=False),
    auth=Depends(_require_api_or_bearer),
):
    posts = db.list_blackboard_posts(
        auth["tenant_id"], limit=limit, pinned_only=pinned_only
    )
    return {"posts": posts, "count": len(posts)}


@router.patch("/blackboard/{post_id}/pin")
def pin_blackboard_post(
    post_id: str,
    body: BlackboardPinIn,
    auth=Depends(_require_api_or_bearer),
):
    updated = db.set_blackboard_pinned(auth["tenant_id"], post_id, body.pinned)
    if not updated:
        raise HTTPException(status_code=404, detail="blackboard post not found")
    return updated


@router.get("/classroom/brief")
def classroom_brief(
    limit: int = Query(default=12, ge=1, le=50),
    auth=Depends(_require_api_or_bearer),
):
    return get_classroom_brief_data(auth["tenant_id"], limit=limit)
