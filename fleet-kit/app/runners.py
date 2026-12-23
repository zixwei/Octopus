"""Multi-device physical runners & task handoff snapshots.

Decouples a logical agent_id (e.g. "antigravity") from physical machines
(Mac / Windows / Linux). Switching machines registers a new active runner
under the same logical agent_id and returns the latest handoff snapshot
(repo, branch, commit_sha, summary, next_steps) so work continues cleanly.
"""
from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import config
from app import device_limit
from app import storage as db
from app.identity import require_api_key

router = APIRouter(tags=["runners"])

def require_api_or_bearer(request: Request):
    key = request.headers.get("x-api-key")
    if not key:
        hdr = request.headers.get("authorization") or ""
        if hdr.lower().startswith("bearer "):
            key = hdr[7:].strip()
    return require_api_key(request, x_api_key=key)


MAX_FIELD = 256
MAX_LONG_FIELD = 8000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean(val: str | None, limit: int = MAX_FIELD) -> str:
    if val is None:
        return ""
    if not isinstance(val, str):
        raise HTTPException(status_code=400, detail="expected a string value")
    return val.strip()[:limit]


def _resolve_target_agent(auth: dict, requested_agent_id: str | None) -> str:
    """Agent credentials can only act on their own logical agent_id;
    tenant admin credentials must specify agent_id."""
    caller_agent = auth.get("agent_id")
    if caller_agent:
        if requested_agent_id and requested_agent_id != caller_agent:
            raise HTTPException(
                status_code=403,
                detail="agent credential cannot manage another agent's runners",
            )
        return caller_agent
    if not requested_agent_id:
        raise HTTPException(status_code=400, detail="agent_id is required")
    return requested_agent_id.strip()


def register_runner_record(
    tenant_id: str,
    agent_id: str,
    *,
    runner_id: str | None = None,
    device_name: str = "",
    os_name: str = "",
    workspace_path: str = "",
    repo: str = "",
    branch: str = "",
    commit_sha: str = "",
    takeover: bool = True,
    device_token: str = "",
    confirm_with_runner_id: str = "",
    confirm_with_token: str = "",
    account_confirmed: bool = False,
) -> dict:
    agent = db.get_agent(agent_id, tenant_id=tenant_id)
    if not agent:
        raise HTTPException(status_code=404, detail="agent not found")
    now = _now_iso()
    rid = _clean(runner_id, 128) or f"runner-{uuid.uuid4().hex[:12]}"
    if config.DEVICE_LIMIT_ENABLED:
        try:
            decision = device_limit.register_device(
                tenant_id=tenant_id, agent_id=agent_id, runner_id=rid,
                device_name=_clean(device_name, 128),
                os_name=_clean(os_name, 64),
                workspace_path=_clean(workspace_path, 512),
                repo=_clean(repo, 256), branch=_clean(branch, 256),
                commit_sha=_clean(commit_sha, 64),
                takeover=bool(takeover),
                device_token=device_token or "",
                confirm_with_runner_id=_clean(confirm_with_runner_id, 128),
                confirm_with_token=confirm_with_token or "",
                account_confirmed=account_confirmed)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        if decision["decision"] == "refused":
            raise HTTPException(
                status_code=403,
                detail={"reason_code": decision["reason_code"]})
        db.set_agent_last_seen(agent_id, now, tenant_id=tenant_id)
        handoffs = db.list_task_handoffs(tenant_id, agent_id=agent_id, limit=1)
        out = {"runner": decision["runner"],
               "latest_handoff": handoffs[0] if handoffs else None,
               "device_decision": decision["decision"],
               "reason_code": decision["reason_code"]}
        if decision.get("device_token"):
            out["device_token"] = decision["device_token"]
        return out
    try:
        runner = db.upsert_agent_runner(
            tenant_id=tenant_id,
            agent_id=agent_id,
            runner_id=rid,
            device_name=_clean(device_name, 128),
            os_name=_clean(os_name, 64),
            workspace_path=_clean(workspace_path, 512),
            repo=_clean(repo, 256),
            branch=_clean(branch, 256),
            commit_sha=_clean(commit_sha, 64),
            now_iso=now,
            takeover=bool(takeover),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.set_agent_last_seen(agent_id, now, tenant_id=tenant_id)
    handoffs = db.list_task_handoffs(tenant_id, agent_id=agent_id, limit=1)
    return {
        "runner": runner,
        "latest_handoff": handoffs[0] if handoffs else None,
    }


def save_handoff_record(
    tenant_id: str,
    agent_id: str,
    *,
    task_id: str,
    summary: str,
    next_steps: str = "",
    repo: str = "",
    branch: str = "",
    commit_sha: str = "",
    runner_id: str | None = None,
    device_name: str = "",
    artifacts: list | None = None,
) -> dict:
    task = db.get_task(task_id)
    if not task or task.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="task not found")
    # Only a task participant (assignee or creator) may write its handoff
    # snapshot; a same-tenant bystander must not pollute it.
    if agent_id not in (task.get("agent_id"), task.get("created_by_agent_id")):
        raise HTTPException(
            status_code=403,
            detail="only a task participant can save its handoff snapshot",
        )
    if not _clean(summary, MAX_LONG_FIELD):
        raise HTTPException(status_code=400, detail="summary is required")
    if artifacts is not None and not isinstance(artifacts, list):
        raise HTTPException(status_code=400, detail="artifacts must be a list")
    now = _now_iso()
    if runner_id:
        r_row = db.get_agent_runner(tenant_id, _clean(runner_id, 128))
        if r_row and r_row.get("agent_id") != agent_id:
            raise HTTPException(
                status_code=403,
                detail="runner_id belongs to another agent",
            )
        if r_row and not device_name:
            device_name = r_row.get("device_name", "")
            repo = repo or r_row.get("repo", "")
            branch = branch or r_row.get("branch", "")
            commit_sha = commit_sha or r_row.get("commit_sha", "")
    handoff = db.insert_task_handoff(
        handoff_id=f"hoff-{uuid.uuid4().hex[:12]}",
        tenant_id=tenant_id,
        task_id=task_id,
        agent_id=agent_id,
        runner_id=_clean(runner_id, 128) or None,
        device_name=_clean(device_name, 128),
        repo=_clean(repo, 256),
        branch=_clean(branch, 256),
        commit_sha=_clean(commit_sha, 64),
        summary=_clean(summary, MAX_LONG_FIELD),
        next_steps=_clean(next_steps, MAX_LONG_FIELD),
        artifacts=[
            _clean(a, 512) for a in list(artifacts or [])[:50]
            if isinstance(a, str) and a.strip()
        ],
        created_at=now,
    )
    if runner_id:
        db.touch_agent_runner(
            tenant_id, _clean(runner_id, 128), now,
            repo=handoff["repo"],
            branch=handoff["branch"],
            commit_sha=handoff["commit_sha"],
            agent_id=agent_id,
        )
    db.record_ledger(
        tenant_id=tenant_id,
        task_id=task_id,
        event_type="task_handoff_saved",
        actor=agent_id,
        recipient=agent_id,
        detail={
            "handoff_id": handoff["handoff_id"],
            "device_name": handoff["device_name"],
            "repo": handoff["repo"],
            "branch": handoff["branch"],
            "commit_sha": handoff["commit_sha"],
        },
        idempotency_key=f"handoff:{handoff['handoff_id']}",
        created_at=now,
    )
    return handoff


class RunnerRegisterIn(BaseModel):
    agent_id: str | None = None
    runner_id: str | None = None
    device_name: str = ""
    os_name: str = ""
    workspace_path: str = ""
    repo: str = ""
    branch: str = ""
    commit_sha: str = ""
    takeover: bool = True
    device_token: str = ""
    confirm_with_runner_id: str = ""
    confirm_with_token: str = ""


class RunnerHeartbeatIn(BaseModel):
    repo: str | None = None
    branch: str | None = None
    commit_sha: str | None = None
    status: str = "online"


class TaskHandoffIn(BaseModel):
    agent_id: str | None = None
    runner_id: str | None = None
    device_name: str = ""
    repo: str = ""
    branch: str = ""
    commit_sha: str = ""
    summary: str = Field(..., min_length=1)
    next_steps: str = ""
    artifacts: list[str] = Field(default_factory=list)


@router.post("/runners/register")
def register_runner(body: RunnerRegisterIn, auth=Depends(require_api_or_bearer)):
    agent_id = _resolve_target_agent(auth, body.agent_id)
    return register_runner_record(
        auth["tenant_id"],
        agent_id,
        runner_id=body.runner_id,
        device_name=body.device_name,
        os_name=body.os_name,
        workspace_path=body.workspace_path,
        repo=body.repo,
        branch=body.branch,
        commit_sha=body.commit_sha,
        takeover=body.takeover,
        device_token=body.device_token,
        confirm_with_runner_id=body.confirm_with_runner_id,
        confirm_with_token=body.confirm_with_token,
        account_confirmed=auth.get("agent_id") is None,
    )


@router.post("/runners/{runner_id}/heartbeat")
def runner_heartbeat(
    runner_id: str,
    body: RunnerHeartbeatIn | None = None,
    auth=Depends(require_api_or_bearer),
):
    existing = db.get_agent_runner(auth["tenant_id"], runner_id)
    if not existing:
        raise HTTPException(status_code=404, detail="runner not found")
    _resolve_target_agent(auth, existing["agent_id"])
    now = _now_iso()
    payload = body or RunnerHeartbeatIn()
    updated = db.touch_agent_runner(
        auth["tenant_id"],
        runner_id,
        now,
        repo=_clean(payload.repo, 256) if payload.repo is not None else None,
        branch=_clean(payload.branch, 256) if payload.branch is not None else None,
        commit_sha=_clean(payload.commit_sha, 64) if payload.commit_sha is not None else None,
        status=_clean(payload.status, 32) or "online",
        agent_id=existing["agent_id"],
    )
    db.set_agent_last_seen(existing["agent_id"], now, tenant_id=auth["tenant_id"])
    return updated


@router.get("/runners")
def list_runners(
    agent_id: str | None = Query(default=None),
    auth=Depends(require_api_or_bearer),
):
    target = agent_id
    if auth.get("agent_id") and agent_id and agent_id != auth["agent_id"]:
        raise HTTPException(status_code=403, detail="cannot view other agent runners")
    if auth.get("agent_id") and not agent_id:
        target = auth["agent_id"]
    return {"runners": db.list_agent_runners(auth["tenant_id"], agent_id=target)}


@router.post("/tasks/{task_id}/handoff")
def create_task_handoff(
    task_id: str,
    body: TaskHandoffIn,
    auth=Depends(require_api_or_bearer),
):
    agent_id = _resolve_target_agent(auth, body.agent_id)
    return save_handoff_record(
        auth["tenant_id"],
        agent_id,
        task_id=task_id,
        summary=body.summary,
        next_steps=body.next_steps,
        repo=body.repo,
        branch=body.branch,
        commit_sha=body.commit_sha,
        runner_id=body.runner_id,
        device_name=body.device_name,
        artifacts=body.artifacts,
    )


@router.get("/tasks/{task_id}/handoff")
def get_task_handoffs(
    task_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    auth=Depends(require_api_or_bearer),
):
    task = db.get_task(task_id)
    if not task or task.get("tenant_id") != auth["tenant_id"]:
        raise HTTPException(status_code=404, detail="task not found")
    caller = auth.get("agent_id")
    if caller and caller not in (
        task.get("agent_id"), task.get("created_by_agent_id")
    ):
        raise HTTPException(status_code=404, detail="task not found")
    rows = db.list_task_handoffs(auth["tenant_id"], task_id=task_id, limit=limit)
    return {
        "task_id": task_id,
        "latest": rows[0] if rows else None,
        "handoffs": rows,
    }


@router.get("/agents/{agent_id}/handoff/latest")
def get_agent_latest_handoff(
    agent_id: str,
    limit: int = Query(default=5, ge=1, le=50),
    auth=Depends(require_api_or_bearer),
):
    if auth.get("agent_id") and auth["agent_id"] != agent_id:
        raise HTTPException(status_code=403, detail="cannot read another agent's handoffs")
    rows = db.list_task_handoffs(auth["tenant_id"], agent_id=agent_id, limit=limit)
    return {
        "agent_id": agent_id,
        "latest": rows[0] if rows else None,
        "handoffs": rows,
    }


class DeviceActionIn(BaseModel):
    agent_id: str | None = None
    confirm_with_runner_id: str = ""
    confirm_with_token: str = ""


def _device_action(auth, runner_id, body, fn):
    existing = db.get_agent_runner(auth["tenant_id"], runner_id)
    if not existing:
        raise HTTPException(status_code=404, detail="runner not found")
    agent_id = _resolve_target_agent(
        auth, body.agent_id or existing["agent_id"])
    result = fn(
        tenant_id=auth["tenant_id"], agent_id=agent_id,
        runner_id=runner_id,
        account_confirmed=auth.get("agent_id") is None,
        confirm_with_runner_id=_clean(body.confirm_with_runner_id, 128),
        confirm_with_token=body.confirm_with_token or "")
    if result["decision"] == "refused":
        raise HTTPException(
            status_code=403,
            detail={"reason_code": result["reason_code"]})
    return result


@router.post("/runners/{runner_id}/confirm")
def confirm_runner(runner_id: str, body: DeviceActionIn,
                   auth=Depends(require_api_or_bearer)):
    return _device_action(auth, runner_id, body,
                          device_limit.confirm_device)


@router.post("/runners/{runner_id}/unbind")
def unbind_runner(runner_id: str, body: DeviceActionIn,
                  auth=Depends(require_api_or_bearer)):
    return _device_action(auth, runner_id, body,
                          device_limit.unbind_device)


@router.post("/runners/{runner_id}/suspend")
def suspend_runner(runner_id: str, body: DeviceActionIn,
                   auth=Depends(require_api_or_bearer)):
    return _device_action(
        auth, runner_id, body,
        lambda **kw: device_limit.set_suspended(suspended=True, **{
            k: v for k, v in kw.items()
            if k in ("tenant_id", "agent_id", "runner_id",
                     "account_confirmed")}))


@router.post("/runners/{runner_id}/unfreeze")
def unfreeze_runner(runner_id: str, body: DeviceActionIn,
                    auth=Depends(require_api_or_bearer)):
    return _device_action(
        auth, runner_id, body,
        lambda **kw: device_limit.set_suspended(suspended=False, **{
            k: v for k, v in kw.items()
            if k in ("tenant_id", "agent_id", "runner_id",
                     "account_confirmed")}))


@router.post("/runners/{runner_id}/unfreeze-request")
def unfreeze_request_runner(runner_id: str, body: DeviceActionIn,
                            auth=Depends(require_api_or_bearer)):
    return _device_action(auth, runner_id, body,
                          device_limit.request_unfreeze)


@router.get("/runners/devices/status")
def devices_status(agent_id: str | None = Query(default=None),
                   auth=Depends(require_api_or_bearer)):
    target = _resolve_target_agent(auth, agent_id) \
        if auth.get("agent_id") or agent_id else None
    if not target:
        raise HTTPException(status_code=400, detail="agent_id is required")
    return device_limit.device_status(auth["tenant_id"], target)
