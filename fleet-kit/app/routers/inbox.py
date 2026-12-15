"""Read/unread inbox routes (#lag7yd), owner console only."""
from fastapi import APIRouter, Body, Depends, HTTPException

from app import storage
from app.identity import require_tenant_auth

router = APIRouter()


@router.get("/inbox/unread")
def unread(auth=Depends(require_tenant_auth)):
    return storage.inbox_unread(auth["tenant_id"])


@router.post("/inbox/read")
def mark_read(body: dict = Body(...), auth=Depends(require_tenant_auth)):
    agent_id = str(body.get("agent_id") or "").strip()
    if not agent_id:
        raise HTTPException(status_code=400, detail="agent_id 不能为空")
    ids = body.get("message_ids")
    if ids is not None and not isinstance(ids, list):
        raise HTTPException(status_code=400, detail="message_ids 格式不对")
    marked = storage.inbox_mark_read(
        auth["tenant_id"], agent_id,
        message_ids=[str(i) for i in ids] if ids else None)
    return {"marked_read": marked, **storage.inbox_unread(auth["tenant_id"])}


@router.post("/inbox/unread")
def mark_unread(body: dict = Body(...), auth=Depends(require_tenant_auth)):
    agent_id = str(body.get("agent_id") or "").strip()
    if not agent_id:
        raise HTTPException(status_code=400, detail="agent_id 不能为空")
    removed = storage.inbox_mark_unread(
        auth["tenant_id"], agent_id,
        message_id=str(body.get("message_id") or "") or None)
    return {"marked_unread": removed, **storage.inbox_unread(auth["tenant_id"])}
