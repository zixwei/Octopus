"""Projects & per-project member roster + scoped two-zone board.

Allows the owner to organize multi-agent work into custom projects (e.g.,
Octopus Maintenance with 7 agents, YPP with guse, X with guse), assign
custom agent subsets to each project (same agent may belong to multiple
projects), and view/publish per-project consensus, progress, and tasks.

Permission model:
- Workspace owner (tenant key, no agent_id) has full read/write access to all
  projects in the tenant and is the only principal who may create, update,
  archive, or delete projects.
- Project membership is a real permission boundary for agent credentials:
  agents only see projects they belong to in GET /projects and receive 403 on
  non-member project details, boards, blackboard posts, and task dispatches.
- Archived projects are read-only until unarchived (POST /blackboard,
  POST /tasks, and field/member PATCH edits return 409).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app import blackboard as bb
from app import observability as audit
from app import storage as db

router = APIRouter(tags=["projects"])

MAX_PROJECT_MEMBERS = 100
MAX_AGENT_ID_LEN = 128


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_owner(auth: dict) -> None:
    if auth.get("agent_id") is not None:
        raise HTTPException(
            status_code=403,
            detail="only the workspace owner can create, edit, or delete projects",
        )


def _require_project_member_or_owner(auth: dict, proj: dict) -> None:
    agent_id = auth.get("agent_id")
    if agent_id is not None and agent_id not in proj["member_agent_ids"]:
        raise HTTPException(
            status_code=403,
            detail="not a member of this project",
        )


def _validate_agent_ids(tenant_id: str, agent_ids: list[str] | None) -> list[str]:
    if not agent_ids:
        return []
    if len(agent_ids) > MAX_PROJECT_MEMBERS:
        raise HTTPException(
            status_code=400,
            detail=f"project cannot exceed {MAX_PROJECT_MEMBERS} members",
        )
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in agent_ids:
        aid = str(raw).strip()
        if not aid:
            continue
        if len(aid) > MAX_AGENT_ID_LEN:
            raise HTTPException(
                status_code=400,
                detail=f"agent_id exceeds maximum length of {MAX_AGENT_ID_LEN}",
            )
        if aid not in seen:
            seen.add(aid)
            cleaned.append(aid)
    if not cleaned:
        return []
    existing = db.existing_agent_ids(tenant_id, cleaned)
    missing = [aid for aid in cleaned if aid not in existing]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"unknown or cross-tenant agent_ids: {', '.join(missing[:10])}",
        )
    return cleaned


class ProjectCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    agent_ids: list[str] = Field(default_factory=list)


class ProjectOrderIn(BaseModel):
    project_ids: list[str] = Field(..., max_length=1000)


class ProjectUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    archived: bool | None = None
    agent_ids: list[str] | None = None


@router.get("/projects")
def list_projects(
    include_archived: bool = Query(default=False),
    auth=Depends(bb._require_api_or_bearer),
):
    items = db.list_projects(
        auth["tenant_id"],
        include_archived=include_archived,
        member_agent_id=auth.get("agent_id"),
    )
    return {"projects": items, "count": len(items)}


@router.put("/projects/order")
def reorder_projects(
    body: ProjectOrderIn,
    auth=Depends(bb._require_api_or_bearer),
):
    """Persist the owner's project-pill drag order (tenant-key only)."""
    _require_owner(auth)
    ids = [pid.strip() for pid in body.project_ids]
    if not ids or any(not pid for pid in ids) or len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="invalid_project_ids")
    ordered = db.set_project_order(auth["tenant_id"], ids)
    if ordered is None:
        raise HTTPException(status_code=404, detail="project not found")
    audit.record(
        auth["tenant_id"], "project.reorder", "projects-order",
        {"project_ids": ids, "principal": audit.principal(auth)},
    )
    return {"project_ids": ordered}


@router.post("/projects")
def create_project(
    body: ProjectCreateIn,
    auth=Depends(bb._require_api_or_bearer),
):
    _require_owner(auth)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="project name is required")
    project_id = f"proj-{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    agent_ids = _validate_agent_ids(auth["tenant_id"], body.agent_ids)
    proj = db.create_project(
        auth["tenant_id"],
        project_id=project_id,
        name=name,
        description=body.description.strip(),
        agent_ids=agent_ids,
        now_iso=now,
    )
    audit.record(
        auth["tenant_id"],
        "project.create",
        project_id,
        {"name": name, "member_count": len(agent_ids), "principal": audit.principal(auth)},
    )
    return proj


@router.get("/projects/{project_id}")
def get_project(
    project_id: str,
    auth=Depends(bb._require_api_or_bearer),
):
    proj = db.get_project(auth["tenant_id"], project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="project not found")
    _require_project_member_or_owner(auth, proj)
    return proj


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str,
    body: ProjectUpdateIn,
    auth=Depends(bb._require_api_or_bearer),
):
    _require_owner(auth)
    existing = db.get_project(auth["tenant_id"], project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="project not found")
    if existing.get("archived") and body.archived is not False:
        if body.name is not None or body.description is not None or body.agent_ids is not None:
            raise HTTPException(
                status_code=409,
                detail="project is archived and read-only; unarchive before editing",
            )
    name = body.name.strip() if body.name is not None else None
    if body.name is not None and not name:
        raise HTTPException(status_code=400, detail="project name cannot be empty")
    desc = body.description.strip() if body.description is not None else None
    agent_ids = (
        _validate_agent_ids(auth["tenant_id"], body.agent_ids)
        if body.agent_ids is not None
        else None
    )
    updated = db.update_project(
        auth["tenant_id"],
        project_id,
        name=name,
        description=desc,
        archived=body.archived,
        agent_ids=agent_ids,
        now_iso=_now_iso(),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="project not found")
    audit.record(
        auth["tenant_id"],
        "project.update",
        project_id,
        {
            "name": updated["name"],
            "archived": updated["archived"],
            "member_count": len(updated["member_agent_ids"]),
            "principal": audit.principal(auth),
        },
    )
    return updated


@router.delete("/projects/{project_id}")
def delete_project(
    project_id: str,
    auth=Depends(bb._require_api_or_bearer),
):
    _require_owner(auth)
    deleted = db.delete_project(auth["tenant_id"], project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="project not found")
    audit.record(
        auth["tenant_id"],
        "project.delete",
        project_id,
        {"deleted": True, "principal": audit.principal(auth)},
    )
    return {"deleted": True, "project_id": project_id}


@router.get("/projects/{project_id}/board")
def get_project_board(
    project_id: str,
    limit: int = Query(default=30, ge=1, le=100),
    auth=Depends(bb._require_api_or_bearer),
):
    proj = db.get_project(auth["tenant_id"], project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="project not found")
    _require_project_member_or_owner(auth, proj)
    posts = db.list_blackboard_posts(
        auth["tenant_id"], limit=limit, project_id=project_id
    )
    consensus_posts, task_notices = bb._split_board_zones(posts)
    active_tasks = db.list_active_tasks(
        auth["tenant_id"], limit=limit, project_id=project_id
    )
    return {
        "project": proj,
        "posts": posts,
        "count": len(posts),
        "sections": {
            "consensus_progress": consensus_posts,
            "task_board": task_notices,
        },
        "active_tasks": active_tasks,
    }
