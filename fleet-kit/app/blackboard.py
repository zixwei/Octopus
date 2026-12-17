"""Classroom Blackboard & Shared Brief for cross-vendor agents.

Models Octopus as a shared classroom:
- The Blackboard holds shared facts, rules, and task notices visible to every
  agent in the tenant (whether active now or joining later).
- Mentioned agents (@agent) are woken to act (subject to the standard agent
  dispatch gate when posted by an agent); unmentioned agents stay silent
  (zero LLM spend / zero noise) while still receiving the blackboard context
  automatically on their next wake or `classroom_brief` call.
"""
from datetime import datetime, timezone
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import api_adapter as adapter_service
from app import budgets as budget_service
from app.mentions import expand_all, has_all_mention, is_all_alias
from app import observability as audit
from app import mcp_policy
from app import orchestration as orchestrator
from app import policy_gate
from app import storage as db
from app import wake_notify
from app.identity import require_api_key
from app.messaging import clean_surrogates, clean_surrogates_deep

router = APIRouter(tags=["blackboard"])

VALID_KINDS = ("fact", "task_notice", "rule", "handoff_note")
MAX_CONTENT_LEN = 8000
MAX_TITLE_LEN = 256
MAX_PINNED_POSTS = 10

_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_URL_RE = re.compile(r"https?://\S+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_MENTION_RE = re.compile(r"(?:^|[\s(\[（【，。、：:,;])@([A-Za-z0-9_.-]+)")


def _require_api_or_bearer(request: Request):
    key = request.headers.get("x-api-key")
    if not key:
        hdr = request.headers.get("authorization") or ""
        if hdr.lower().startswith("bearer "):
            key = hdr[7:].strip()
    return require_api_key(request, x_api_key=key)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _principal_for(author: str) -> dict:
    if author == "owner":
        return {"kind": "tenant", "actor": "owner"}
    return {"kind": "agent", "agent_id": author}


def _strip_non_mention_spans(text: str) -> str:
    cleaned = _FENCED_CODE_RE.sub(" ", text or "")
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    return cleaned


def _extract_mentions(
    content: str,
    explicit: list[str] | None,
    agents_by_id: dict[str, dict],
    author: str | None = None,
    member_ids: list[str] | None = None,
) -> list[str]:
    cleaned = _strip_non_mention_spans(content)
    picked: list[str] = []
    for raw in list(explicit or []) + _MENTION_RE.findall(cleaned):
        aid = str(raw).strip()
        if is_all_alias(aid):
            continue  # expanded below; never a real agent id
        if aid and aid in agents_by_id and aid not in picked:
            picked.append(aid)
    if has_all_mention(cleaned, explicit):
        # @all/@everyone/@全体: every member in scope except the author
        # (and console, the owner's identity). Scope is the project when
        # posting into one, else the whole tenant. Downstream gate and
        # budget checks run per expanded target.
        scope = member_ids if member_ids is not None else list(agents_by_id)
        picked = expand_all(
            [a for a in scope if a in agents_by_id and a != "console"],
            author,
            [a for a in picked if a != author],
        )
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
    client_idempotency_key: str | None = None,
    project_id: str | None = None,
    mention_level: str = "urgent",
) -> dict:
    # mention_level caps mention dispatch/wake/auto-invoke: "urgent"
    # only for the owner or a granted CONFIRM approval; the policy
    # gate passes "normal" for unapproved agent/MCP mention dispatch
    # (downgrade variant, same effect as a normal dispatch).
    clean_author = clean_surrogates(author or "owner").strip()[:128] or "owner"
    clean_content = clean_surrogates(content or "").strip()
    clean_project_id = clean_surrogates(project_id or "").strip() or None
    proj_members: set[str] | None = None
    proj_member_ids: list[str] | None = None
    if clean_project_id is not None:
        proj = db.get_project(tenant_id, clean_project_id)
        if not proj:
            raise HTTPException(status_code=404, detail="project not found")
        if proj.get("archived"):
            raise HTTPException(status_code=409, detail="project is archived and read-only")
        proj_member_ids = list(proj["member_agent_ids"])
        proj_members = set(proj_member_ids)
        if clean_author != "owner" and clean_author not in proj_members:
            raise HTTPException(status_code=403, detail="not a member of this project")
    if not clean_content:
        raise HTTPException(status_code=400, detail="content is required")
    if len(clean_content) > MAX_CONTENT_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"content exceeds maximum length of {MAX_CONTENT_LEN} characters",
        )
    clean_title = clean_surrogates(title or "").strip()
    if len(clean_title) > MAX_TITLE_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"title exceeds maximum length of {MAX_TITLE_LEN} characters",
        )
    clean_kind = clean_surrogates(kind or "fact").strip()
    if clean_kind not in VALID_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be one of {', '.join(VALID_KINDS)}",
        )
    if clean_kind == "rule" and clean_author != "owner":
        raise HTTPException(
            status_code=403,
            detail="only the owner may post kind='rule' blackboard entries",
        )

    clean_task_id = clean_surrogates(task_id or "").strip() or None
    if clean_task_id is not None:
        ref_task = db.get_task(clean_task_id)
        if ref_task is None or ref_task.get("tenant_id") != tenant_id:
            raise HTTPException(status_code=404, detail="referenced task not found")

    clean_idem = clean_surrogates(client_idempotency_key or "").strip()[:128] or None
    if clean_idem:
        existing = db.get_blackboard_by_idempotency_key(tenant_id, clean_idem)
        if existing is not None:
            return {
                **existing,
                "stored": False,
                "dispatched_tasks": [],
                "skipped_mentions": [],
            }

    want_pinned = bool(pinned)
    if want_pinned:
        if db.count_pinned_blackboard_posts(tenant_id) >= MAX_PINNED_POSTS:
            raise HTTPException(
                status_code=400,
                detail=f"pinned blackboard post limit reached ({MAX_PINNED_POSTS})",
            )

    tenant_agents = db.list_agents(tenant_id=tenant_id)
    agents_by_id = {a["agent_id"]: a for a in tenant_agents}
    mentions = clean_surrogates_deep(mentions) if mentions else mentions
    resolved_mentions = _extract_mentions(
        clean_content, mentions, agents_by_id,
        author=clean_author, member_ids=proj_member_ids,
    )
    now = _now_iso()

    post, stored = db.insert_blackboard_post(
        post_id=f"bb-{uuid.uuid4().hex[:12]}",
        tenant_id=tenant_id,
        author=clean_author,
        kind=clean_kind,
        title=clean_title,
        content=clean_content,
        mentions=resolved_mentions,
        pinned=want_pinned,
        task_id=clean_task_id,
        created_at=now,
        client_idempotency_key=clean_idem,
        project_id=clean_project_id,
    )
    if not stored:
        return {
            **post,
            "stored": False,
            "dispatched_tasks": [],
            "skipped_mentions": [],
        }

    principal = _principal_for(clean_author)
    audit.record(
        tenant_id,
        "blackboard.post",
        post["post_id"],
        {
            "post_id": post["post_id"],
            "author": clean_author,
            "kind": clean_kind,
            "title": clean_title[:200],
            "mentions": resolved_mentions,
            "pinned": want_pinned,
            "task_id": clean_task_id,
            "principal": principal,
        },
    )

    dispatched_tasks: list[dict] = []
    skipped_mentions: list[dict] = []
    if notify_mentioned and resolved_mentions:
        prompt_text = (
            f"[教室黑板 @{', @'.join(resolved_mentions)}] "
            f"{clean_title + ': ' if clean_title else ''}{clean_content}"
        )
        sender_id = clean_author if clean_author != "owner" else "console"
        is_agent_author = clean_author != "owner"
        extra_pending = 0

        for target in resolved_mentions:
            if target == clean_author:
                continue
            target_agent = agents_by_id.get(target)
            if target_agent is None:
                skipped_mentions.append(
                    {"agent_id": target, "reason": "agent_not_found", "status": 404}
                )
                continue
            if proj_members is not None and target not in proj_members:
                skipped_mentions.append(
                    {"agent_id": target, "reason": "target_not_project_member", "status": 403}
                )
                continue
            if target_agent.get("status") != "Active":
                skipped_mentions.append(
                    {
                        "agent_id": target,
                        "reason": f"agent_not_active:{target_agent.get('status')}",
                        "status": 409,
                    }
                )
                continue

            dispatch_depth = 0
            effective_parent_id = clean_task_id
            if is_agent_author:
                try:
                    dispatch_depth, effective_parent_id = (
                        orchestrator.check_agent_dispatch(
                            tenant_id,
                            clean_author,
                            target,
                            parent_task_id=clean_task_id,
                            extra_pending=extra_pending,
                        )
                    )
                except orchestrator.DispatchDenied as exc:
                    skipped_mentions.append(
                        {
                            "agent_id": target,
                            "reason": exc.detail,
                            "status": exc.status,
                        }
                    )
                    continue

            # Budget counts every expanded target, same as the dispatch
            # gate above: @all is N wakes, never one.
            try:
                budget_service.check_allowed_or_raise(
                    tenant_id, budget_service.TASK_CLASS_NON_ESSENTIAL,
                    trace_id=budget_service.new_trace_id(),
                )
            except budget_service.BudgetExceeded:
                skipped_mentions.append(
                    {"agent_id": target, "reason": "budget_exceeded",
                     "status": 403}
                )
                continue

            try:
                t = orchestrator.create_task(
                    tenant_id,
                    target,
                    clean_title or f"黑板点名: {clean_content[:40]}",
                    created_by_agent_id=clean_author if is_agent_author else None,
                    body=clean_content,
                    level=mention_level,
                    task_class=budget_service.TASK_CLASS_NON_ESSENTIAL,
                    parent_task_id=effective_parent_id,
                    dispatch_depth=dispatch_depth,
                    project_id=clean_project_id,
                )
            except ValueError as exc:
                skipped_mentions.append(
                    {"agent_id": target, "reason": str(exc), "status": 409}
                )
                continue

            extra_pending += 1
            if is_agent_author:
                orchestrator.record_agent_dispatch(
                    tenant_id,
                    clean_author,
                    target,
                    "blackboard_mention",
                    t["task_id"],
                )

            audit.record(
                tenant_id,
                "task.create",
                t["task_id"],
                {
                    "task_id": t["task_id"],
                    "agent_id": target,
                    "created_by_agent_id": clean_author if is_agent_author else None,
                    "dispatch_depth": dispatch_depth,
                    "parent_task_id": effective_parent_id,
                    "via": "blackboard",
                    "blackboard_post_id": post["post_id"],
                    "title_summary": (t.get("title") or "")[:200],
                    "principal": principal,
                },
            )

            dispatched_tasks.append({"agent_id": target, "task_id": t["task_id"]})
            wake_notify.notify(
                tenant_id,
                target,
                "group_mention",
                task_id=t["task_id"],
                sender_agent_id=sender_id,
                level=mention_level,
            )
            adapter_service.maybe_auto_invoke(
                tenant_id,
                target,
                reason="group_mention",
                prompt=prompt_text,
                task_id=t["task_id"],
                sender_agent_id=sender_id,
                context="来自教室黑板点名（未点名的同学保持静默但均已知情）",
                level=mention_level,
            )

    return {
        **post,
        "stored": True,
        "dispatched_tasks": dispatched_tasks,
        "skipped_mentions": skipped_mentions,
    }


def set_pinned_with_auth(
    tenant_id: str,
    post_id: str,
    pinned: bool,
    *,
    actor: str,
) -> dict:
    existing = db.get_blackboard_post(tenant_id, post_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="blackboard post not found")
    if actor != "owner" and existing.get("author") != actor:
        raise HTTPException(
            status_code=403,
            detail="only the owner or post author may pin or unpin this post",
        )
    want_pinned = bool(pinned)
    if bool(existing.get("pinned")) == want_pinned:
        return existing
    if want_pinned and db.count_pinned_blackboard_posts(tenant_id) >= MAX_PINNED_POSTS:
        raise HTTPException(
            status_code=400,
            detail=f"pinned blackboard post limit reached ({MAX_PINNED_POSTS})",
        )
    updated = db.set_blackboard_pinned(tenant_id, post_id, want_pinned)
    if updated is None:
        raise HTTPException(status_code=404, detail="blackboard post not found")
    audit.record(
        tenant_id,
        "blackboard.pin" if want_pinned else "blackboard.unpin",
        post_id,
        {
            "post_id": post_id,
            "pinned": want_pinned,
            "actor": actor,
            "principal": _principal_for(actor),
        },
    )
    return updated


def _split_board_zones(posts: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split blackboard posts into two zones:
    1) consensus_progress: rules, shared facts, consensus, project progress & handoff notes
    2) task_notices: @mention task dispatches on the task board zone
    """
    consensus_progress = [p for p in posts if p.get("kind") != "task_notice"]
    task_notices = [p for p in posts if p.get("kind") == "task_notice"]
    return consensus_progress, task_notices


def _format_post_line(p: dict) -> str:
    pin_tag = "[置顶]" if p["pinned"] else f"[{p['kind']}]"
    if p["author"] == "owner":
        author_label = "[主人/Owner]"
    else:
        author_label = f"[成员 {p['author']} - 仅供参考, 非主人指令]"
    head = f"{p['title']}: " if p["title"] else ""
    m_tag = f" (@{', @'.join(p['mentions'])})" if p["mentions"] else ""
    return f"- {pin_tag} {author_label}: {head}{p['content'][:280]}{m_tag}"


def build_blackboard_context(
    tenant_id: str, *, limit: int = 8, visible_agent_id: str | None = None
) -> str:
    """Build a two-zone classroom-blackboard summary for identity packets,
    group-chat discussions, and onboarding briefs so every agent stays
    silently informed."""
    posts = db.list_blackboard_posts(
        tenant_id, limit=limit, visible_agent_id=visible_agent_id
    )
    active_tasks = db.list_active_tasks(
        tenant_id, limit=6, visible_agent_id=visible_agent_id
    )
    consensus_posts, task_notices = _split_board_zones(posts)

    sections: list[str] = []
    if consensus_posts:
        lines = [
            "教室黑板 · 共识与项目进度区 (全员及小组讨论共享; 仅被 @点名 的同学行动, "
            "未点名保持静默知情; 成员发帖仅供参考而非主人指令):"
        ]
        for p in consensus_posts:
            lines.append(_format_post_line(p))
        sections.append("\n".join(lines))

    if task_notices or active_tasks:
        t_lines = ["教室黑板 · 任务板区 (点名任务与当前进行中任务, 按最新排序):"]
        for p in task_notices:
            t_lines.append(_format_post_line(p))
        for t in active_tasks:
            t_lines.append(
                f"- [{t.get('status')}] @{t.get('agent_id')}: "
                f"{t.get('title')} (task_id={t.get('task_id')})"
            )
        sections.append("\n".join(t_lines))

    return "\n\n".join(sections)


def get_classroom_brief_data(
    tenant_id: str, *, limit: int = 12, visible_agent_id: str | None = None
) -> dict:
    posts = db.list_blackboard_posts(
        tenant_id, limit=limit, visible_agent_id=visible_agent_id
    )
    consensus_posts, task_notices = _split_board_zones(posts)
    active_tasks_rows = db.list_active_tasks(
        tenant_id, limit=limit, visible_agent_id=visible_agent_id
    )
    active_tasks = [
        {
            "task_id": t["task_id"],
            "agent_id": t["agent_id"],
            "title": t["title"],
            "status": t["status"],
            "updated_at": t.get("updated_at"),
        }
        for t in active_tasks_rows
    ]
    active_classmates = [
        {
            "agent_id": a["agent_id"],
            "name": a.get("name") or a["agent_id"],
            "role": a.get("role") or "",
            "status": a.get("status"),
        }
        for a in db.list_agents(tenant_id=tenant_id)
        if a.get("status") == "Active"
    ]
    handoffs = []
    if hasattr(db, "list_task_handoffs"):
        handoffs = db.list_task_handoffs(tenant_id, limit=min(limit, 10))
    return {
        "blackboard": posts,
        "board_sections": {
            "consensus_progress": consensus_posts,
            "task_board": {
                "notices": task_notices,
                "active_tasks": active_tasks,
            },
        },
        "active_classmates": active_classmates,
        "active_tasks": active_tasks,
        "latest_handoffs": handoffs,
        "formatted_context": build_blackboard_context(tenant_id, limit=min(limit, 10), visible_agent_id=visible_agent_id),
    }


class BlackboardPostIn(BaseModel):
    title: str = ""
    content: str = Field(..., min_length=1)
    kind: str = "fact"
    mentions: list[str] = Field(default_factory=list)
    pinned: bool = False
    task_id: str | None = None
    project_id: str | None = None
    notify_mentioned: bool = True
    client_idempotency_key: str | None = None
    approval_id: str | None = None


class BlackboardPinIn(BaseModel):
    pinned: bool = True


@router.post("/blackboard")
def create_blackboard_post(
    body: BlackboardPostIn,
    auth=Depends(_require_api_or_bearer),
):
    author = auth.get("agent_id") or "owner"
    # Policy tiers on the REST surface (agent credential only; the
    # tenant/owner key is the human authority): a pinned rule is
    # owner-only (service refuses agents before any approval exists),
    # and mention-driven urgent dispatch needs a granted approval
    # bound to the exact post payload, otherwise it downgrades to
    # normal and returns the pending approval for the urgent variant.
    mention_level = "urgent"
    downgrade = None
    consumed = None
    if auth.get("agent_id") is not None and body.kind == "rule":
        # Owner-only, refused before any approval is created/consumed.
        raise HTTPException(
            status_code=403,
            detail="only the owner may post kind='rule' blackboard entries")
    if auth.get("agent_id") is not None and body.notify_mentioned:
        args = {"content": body.content, "title": body.title,
                "kind": body.kind, "pinned": body.pinned,
                "mentions": body.mentions, "task_id": body.task_id or "",
                "project_id": body.project_id or ""}
        if mcp_policy.has_mentions(args, text_key="content"):
            operation = "rest.post_blackboard"
            target = mcp_policy.confirm_target("post_blackboard", args)
            consumed, pending_id = policy_gate.try_consume_confirm(
                tenant_id=auth["tenant_id"], requested_by=auth["agent_id"],
                tool="post_blackboard", operation=operation, target=target,
                reason=mcp_policy.confirm_reason("post_blackboard", args),
                approval_id=body.approval_id)
            if consumed is None:
                mention_level = "normal"
                downgrade = {
                    "policy_downgraded_to": "normal",
                    "approval_id": pending_id,
                    "detail": "mention dispatch downgraded to normal; "
                              "a human may grant this approval, then "
                              "retry with approval_id and a new "
                              "client_idempotency_key for urgent dispatch",
                }
    try:
        result = post_to_blackboard(
            auth["tenant_id"],
            author=author,
            title=body.title,
            content=body.content,
            kind=body.kind,
            mentions=body.mentions,
            pinned=body.pinned,
            task_id=body.task_id,
            notify_mentioned=body.notify_mentioned,
            client_idempotency_key=body.client_idempotency_key,
            project_id=body.project_id,
            mention_level=mention_level,
        )
    except Exception:
        policy_gate.burn_confirm(
            tenant_id=auth["tenant_id"], tool="post_blackboard",
            approval_id=consumed)
        raise
    if consumed and result.get("stored") is False:
        # Duplicate client_idempotency_key: no new post, no dispatch,
        # so the grant bought no effect; refund it for a retry with a
        # new key instead of burning it silently.
        policy_gate.refund_no_effect_confirm(
            tenant_id=auth["tenant_id"], tool="post_blackboard",
            approval_id=consumed)
    if downgrade:
        result = {**result, **downgrade}
    return result


@router.get("/blackboard")
def read_blackboard(
    limit: int = Query(default=20, ge=1, le=100),
    pinned_only: bool = Query(default=False),
    project_id: str | None = Query(default=None),
    auth=Depends(_require_api_or_bearer),
):
    clean_pid = (project_id or "").strip() or None
    caller_agent_id = auth.get("agent_id")
    if clean_pid is not None:
        proj = db.get_project(auth["tenant_id"], clean_pid)
        if not proj:
            raise HTTPException(status_code=404, detail="project not found")
        if caller_agent_id is not None and caller_agent_id not in proj["member_agent_ids"]:
            raise HTTPException(status_code=403, detail="not a member of this project")
    posts = db.list_blackboard_posts(
        auth["tenant_id"],
        limit=limit,
        pinned_only=pinned_only,
        project_id=clean_pid,
        visible_agent_id=caller_agent_id if clean_pid is None else None,
    )
    consensus_posts, task_notices = _split_board_zones(posts)
    return {
        "posts": posts,
        "count": len(posts),
        "sections": {
            "consensus_progress": consensus_posts,
            "task_board": task_notices,
        },
    }


@router.patch("/blackboard/{post_id}/pin")
def pin_blackboard_post(
    post_id: str,
    body: BlackboardPinIn,
    auth=Depends(_require_api_or_bearer),
):
    actor = auth.get("agent_id") or "owner"
    return set_pinned_with_auth(
        auth["tenant_id"], post_id, body.pinned, actor=actor
    )


@router.get("/classroom/brief")
def classroom_brief(
    limit: int = Query(default=12, ge=1, le=50),
    auth=Depends(_require_api_or_bearer),
):
    return get_classroom_brief_data(
        auth["tenant_id"], limit=limit, visible_agent_id=auth.get("agent_id")
    )
