"""Plugin lifecycle routes (plugin ecosystem phase 1).

Writes are tenant-admin only: an agent key cannot install, enable,
disable or uninstall a plugin, and cannot acknowledge its risk.
Listing and the advisory update-check are read-only (update-check
mutates no install state, writes no audit record, fetches no URL)
and are readable by any key in the tenant, tenant key or registered
Active agent key; cross-tenant is 404, no key is 401. Hooks declared
in a manifest are recorded only; nothing here executes plugin content.
"""
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from app import observability as audit
from app import plugins as plugin_service
from app.identity import require_api_key, require_tenant_auth

router = APIRouter()


def _plugin_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except plugin_service.PluginError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/plugins")
def list_plugins(auth=Depends(require_api_key)):
    return {"plugins": plugin_service.list_plugins(auth["tenant_id"])}


@router.post("/plugins/install", status_code=201)
async def install_plugin(request: Request,
                         auth=Depends(require_tenant_auth)):
    # Raw body parse preserving numeric source tokens (K1b):
    # 12.30 / 1e-999 under an exact label judge on the source
    # token, which a float-parsed body would have lost.
    try:
        body = plugin_service.loads_preserving_number_tokens(
            await request.body())
    except (ValueError, RecursionError):
        raise HTTPException(
            status_code=400,
            detail="request body must be a JSON object "
                   "[source=format]")
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400,
            detail="request body must be a JSON object "
                   "[source=format]")
    plugin = _plugin_call(
        plugin_service.install, auth["tenant_id"], body.get("manifest"),
        acknowledge_risk=body.get("acknowledge_risk") is True,
        allow_downgrade=body.get("allow_downgrade") is True,
        source=body["source"] if "source" in body else "")
    audit.record(auth["tenant_id"], "plugin.install", plugin["plugin_id"], {
        "principal": audit.principal(auth),
        "version": plugin["version"], "risk": plugin["risk"],
        "enabled": plugin["enabled"],
    })
    return plugin


@router.post("/plugins/{plugin_id}/enable")
def enable_plugin(plugin_id: str, auth=Depends(require_tenant_auth)):
    plugin = _plugin_call(plugin_service.set_enabled,
                          auth["tenant_id"], plugin_id, True)
    audit.record(auth["tenant_id"], "plugin.enable", plugin_id,
                 {"principal": audit.principal(auth)})
    return plugin


@router.post("/plugins/{plugin_id}/disable")
def disable_plugin(plugin_id: str, auth=Depends(require_tenant_auth)):
    plugin = _plugin_call(plugin_service.set_enabled,
                          auth["tenant_id"], plugin_id, False)
    audit.record(auth["tenant_id"], "plugin.disable", plugin_id,
                 {"principal": audit.principal(auth)})
    return plugin


@router.delete("/plugins/{plugin_id}")
def uninstall_plugin(plugin_id: str, auth=Depends(require_tenant_auth)):
    result = _plugin_call(plugin_service.uninstall,
                          auth["tenant_id"], plugin_id)
    audit.record(auth["tenant_id"], "plugin.uninstall", plugin_id,
                 {"principal": audit.principal(auth)})
    return result


@router.post("/plugins/{plugin_id}/update-check")
def plugin_update_check(plugin_id: str, body: dict = Body(...),
                        auth=Depends(require_api_key)):
    return _plugin_call(plugin_service.update_check, auth["tenant_id"],
                        plugin_id, body.get("latest_version"))
