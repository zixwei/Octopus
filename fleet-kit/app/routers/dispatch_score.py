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


@router.post("/dispatch/quota-sync")
def dispatch_quota_sync(body: dict = Body(...),
                        auth=Depends(require_tenant_auth)):
    """Sync external account quota snapshots obtained through an
    official/authorized interface. Tenant-admin only: a snapshot
    moves dispatch ranking, so an agent key must never write quota.
    No provider is called and no credential is accepted here."""
    from app import quota_sync

    # Absent/non-list rows must fail visibly, never silently sync
    # zero: only an explicit empty list means "nothing to sync".
    # The GET /dispatch/quota export shape ({"snapshots": [...]})
    # is not a sync input and is rejected, not dropped.
    if "rows" not in body:
        reason = ("rows is required: send {\"rows\": [...]}; "
                  "the snapshots export shape is not accepted"
                  if "snapshots" in body else
                  "rows is required: send {\"rows\": [...]}")
        return {"synced": 0, "stale_ignored": 0, "stale_synced": 0,
                "rejected": [{"index": -1, "reason": reason}]}
    return quota_sync.sync(auth["tenant_id"], body["rows"])


@router.get("/dispatch/quota")
def dispatch_quota(auth=Depends(require_api_key)):
    """All synced quota snapshots with fresh/stale/exhausted status."""
    from app import quota_sync

    return quota_sync.snapshots(auth["tenant_id"])


@router.get("/dispatch/quota/pick")
def dispatch_quota_pick(agent_id: str = Query(default=""),
                        auth=Depends(require_api_key)):
    """Smart-switch pick: fresh account with most quota left.
    Recommendation only (auto_switch=false)."""
    from app import quota_sync

    return quota_sync.pick_account(auth["tenant_id"],
                                   agent_id=agent_id or None)
