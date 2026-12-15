"""Projects & per-project member roster + scoped two-zone board.

Allows the owner to organize multi-agent work into custom projects (e.g.,
Octopus Maintenance with 7 agents, YPP with guse, X with guse), assign
custom agent subsets to each project (same agent may belong to multiple
projects), and view/publish per-project consensus, progress, and tasks.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import observability as audit
from app import blackboard as bb
from app import storage as db

router = APIRouter(tags=["projects"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_owner(auth: dict) -> None:
    if auth.get("agent_id") is not None:
        raise HTTPException(
            status_code=403,
            detail="only the workspace owner can create, edit, or delete projects",
        )


def _clean_agent_ids(agent_ids: list[str] | None) -> list[str]:
    if not agent_ids:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in agent_ids:
        aid = str(raw).strip()
        if aid and aid not in seen:
            seen.add(aid)
            cleaned.append(aid)
    return cleaned


class ProjectCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    agent_ids: list[str] = Field(default_factory=list)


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
        auth["tenant_id"], include_archived=include_archived
    )
    return {"projects": items, "count": len(items)}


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
    agent_ids = _clean_agent_ids(body.agent_ids)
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
    return proj


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str,
    body: ProjectUpdateIn,
    auth=Depends(bb._require_api_or_bearer),
):
    _require_owner(auth)
    name = body.name.strip() if body.name is not None else None
    if body.name is not None and not name:
        raise HTTPException(status_code=400, detail="project name cannot be empty")
    desc = body.description.strip() if body.description is not None else None
    agent_ids = _clean_agent_ids(body.agent_ids) if body.agent_ids is not None else None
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
