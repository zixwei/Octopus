"""Dispatch score routes: ledger scores + recommendation (read-only)."""
from fastapi import APIRouter, Body, Depends, Query

from app import dispatch_score as score_service
from app.identity import require_api_key, require_tenant_auth

router = APIRouter()


@router.get("/dispatch/scores")
def dispatch_scores(window_days: int = Query(default=7, ge=1, le=365),
                    task_type: str = Query(default=""),
                    auth=Depends(require_api_key)):
    return score_service.scores(
        auth["tenant_id"], window_days=window_days,
        task_type=task_type or None)


@router.get("/dispatch/recommend")
def dispatch_recommend(task_type: str = Query(default="REQUIRED"),
                       window_days: int = Query(default=28, ge=1, le=365),
                       auth=Depends(require_api_key)):
    return score_service.recommend(
        auth["tenant_id"], task_type, window_days=window_days)

@router.post("/dispatch/import-history")
def dispatch_import_history(body: dict = Body(...),
                            auth=Depends(require_tenant_auth)):
    """Backfill historical board rows (source labeled per row:
    feishu/notion/crosswalk/google-drive/...). Tenant-admin only
    (B2): imported rows are stored verified and rank in
    /dispatch/recommend, so an agent key must never forge history.
    Dedup + reject-unknown rules live in
    dispatch_score.import_history."""
    return score_service.import_history(
        auth["tenant_id"], body.get("rows") or [])
