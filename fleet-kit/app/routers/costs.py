"""Cost ledger routes (split from app.main, P2)."""
from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app import cost_ledger as cost_service
from app import observability as audit
from app.identity import require_api_key

router = APIRouter()


# --- Cost ledger, three tiers (app/cost_ledger.py) ---
#
# hub_measured = Hub-measured real numbers (verified), self_reported =
# agent-reported spend (always unverified, agent keys may only report
# their own), subscription = fixed monthly seat cost. The summary is
# the dispatch-time view: who still has quota, who is cheap.


def _cost_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except cost_service.CostError_ as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/costs/summary")
def cost_summary(auth=Depends(require_api_key)):
    return _cost_call(cost_service.summary, auth)


@router.get("/quota")
def quota_status(auth=Depends(require_api_key)):
    """Per-agent quota before dispatch: remaining/used/period/
    can_accept + static capability tags (same data as /costs/summary)."""
    return _cost_call(cost_service.summary, auth)


@router.get("/costs")
def list_costs(agent_id: str = Query(default=""),
               tier: str = Query(default=""),
               auth=Depends(require_api_key)):
    return _cost_call(cost_service.list_entries, auth,
                      agent_id=agent_id or None, tier=tier or None)


@router.post("/costs", status_code=201)
def record_cost_entry(body: dict = Body(...),
                      auth=Depends(require_api_key)):
    entry = _cost_call(cost_service.record, auth, body)
    audit.record(auth["tenant_id"], "cost.record", entry["entry_id"], {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "agent_id": entry["agent_id"], "tier": entry["tier"],
        "amount_cents": entry["amount_cents"],
    })
    return entry


@router.put("/costs/agents/{agent_id}/profile")
def set_cost_profile(agent_id: str, body: dict = Body(...),
                     auth=Depends(require_api_key)):
    profile = _cost_call(cost_service.set_profile, auth, agent_id, body)
    audit.record(auth["tenant_id"], "cost.profile", agent_id, {
        "tenant_id": auth["tenant_id"],
        "principal": audit.principal(auth),
        "quota_cents": profile["quota_cents"],
        "subscription_cents": profile["subscription_cents"],
    })
    return profile


