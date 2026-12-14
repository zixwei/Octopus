"""API adapter / identity / capability routes (split from app.main, P2)."""
from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app import api_adapter as adapter_service
from app import observability as audit
from app.identity import require_api_key, require_tenant_auth

router = APIRouter()


# --- Realtime step 4: API adapter + identity feeding + web batch ---
#
# Identity lives in the Hub (memory summary / capability table /
# permissions / task context, owner-editable); near_realtime agents are
# executed by the Hub calling an OpenAI-compatible API with the
# identity packet fed in, daily (web) agents get a batched digest,
# realtime agents are woken by push and refused here. Keys are vault
# references or env var names only, never values.

def _adapter_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except adapter_service.AdapterError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


def _adapter_self_or_tenant(auth, agent_id):
    if auth.get("agent_id") is not None and auth["agent_id"] != agent_id:
        raise HTTPException(
            status_code=403, detail="成员只能看自己的身份/日询批次")


@router.get("/capabilities")
def capability_table(auth=Depends(require_api_key)):
    return adapter_service.capability_table(auth["tenant_id"])


@router.get("/agents/{agent_id}/hub-identity")
def get_hub_identity(agent_id: str, auth=Depends(require_api_key)):
    _adapter_self_or_tenant(auth, agent_id)
    return _adapter_call(
        adapter_service.get_identity, auth["tenant_id"], agent_id)


@router.get("/agents/{agent_id}/adapter")
def get_agent_adapter(agent_id: str, auth=Depends(require_api_key)):
    _adapter_self_or_tenant(auth, agent_id)
    return {"adapter": _adapter_call(
        adapter_service.get_adapter, auth["tenant_id"], agent_id)}


@router.put("/agents/{agent_id}/adapter")
def put_agent_adapter(agent_id: str, body: dict = Body(...),
                      auth=Depends(require_tenant_auth)):
    adapter = _adapter_call(
        adapter_service.put_adapter, auth["tenant_id"], agent_id, body)
    audit.record(auth["tenant_id"], "adapter.put", agent_id, {
        "principal": audit.principal(auth),
        "response_tier": adapter["response_tier"],
        "provider": adapter["provider"], "model": adapter["model"],
        "key_source": adapter["key_source"],
        "configured": adapter["configured"],
    })
    return adapter


@router.post("/agents/{agent_id}/invoke")
def invoke_agent(agent_id: str, body: dict = Body(...),
                 auth=Depends(require_tenant_auth)):
    run = _adapter_call(
        adapter_service.invoke, auth["tenant_id"], agent_id, body)
    audit.record(auth["tenant_id"], "adapter.invoke", run["run_id"], {
        "principal": audit.principal(auth), "agent_id": agent_id,
        "response_tier": run["response_tier"], "status": run["status"],
        "cost_cents": run["cost_cents"],
    })
    return run


@router.get("/agents/{agent_id}/digest")
def agent_digest(agent_id: str, auth=Depends(require_api_key)):
    _adapter_self_or_tenant(auth, agent_id)
    return _adapter_call(
        adapter_service.digest, auth["tenant_id"], agent_id)


@router.post("/agents/{agent_id}/digest/collect")
def collect_agent_digest(agent_id: str, auth=Depends(require_api_key)):
    _adapter_self_or_tenant(auth, agent_id)
    out = _adapter_call(
        adapter_service.collect_digest, auth["tenant_id"], agent_id)
    audit.record(auth["tenant_id"], "adapter.digest_collect", agent_id, {
        "principal": audit.principal(auth), "claimed": out["claimed"],
    })
    return out


@router.get("/adapter/runs")
def list_adapter_runs(agent_id: str = Query(default=""),
                      status: str = Query(default=""),
                      auth=Depends(require_api_key)):
    if auth.get("agent_id") is not None:
        agent_id = auth["agent_id"]
    return adapter_service.list_runs(
        auth["tenant_id"], agent_id=agent_id or None,
        status=status or None)


@router.get("/adapter/runs/{run_id}")
def get_adapter_run(run_id: str, auth=Depends(require_api_key)):
    run = _adapter_call(
        adapter_service.get_run, auth["tenant_id"], run_id)
    _adapter_self_or_tenant(auth, run["agent_id"])
    return run


@router.post("/adapter/runs/{run_id}/result")
def submit_adapter_result(run_id: str, body: dict = Body(...),
                          auth=Depends(require_api_key)):
    existing = _adapter_call(
        adapter_service.get_run, auth["tenant_id"], run_id)
    _adapter_self_or_tenant(auth, existing["agent_id"])
    run = _adapter_call(
        adapter_service.submit_result, auth["tenant_id"], run_id, body)
    audit.record(auth["tenant_id"], "adapter.result", run_id, {
        "principal": audit.principal(auth),
        "agent_id": run["agent_id"], "status": run["status"],
    })
    return run


