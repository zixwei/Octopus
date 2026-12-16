"""OAuth 2.1 authorization server for the Octopus Remote MCP resource.

ChatGPT and Codex are OAuth clients of Octopus here; they do not poll an
Octopus inbox and they never receive an Octopus tenant/agent API key. The
owner proves control of an existing Octopus tenant/agent credential on the
Hub authorization page, chooses the registered agent identity to bind, and
consents to scopes. Only short-lived authorization codes and revocable
access/refresh tokens leave the Hub, and only their hashes are stored.

Supported client registration is Dynamic Client Registration (DCR) for
public clients using authorization code + PKCE S256. CIMD and confidential
clients are deliberately not advertised until they can be implemented and
reviewed as separate, fail-closed paths.
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app import config, registry
from app.identity import require_api_key
from app.storage import openai_adapter as store

router = APIRouter(tags=["mcp-oauth"])

SCOPES = ("octopus:read", "octopus:write", "octopus:dispatch")
DEFAULT_SCOPES = ("octopus:read",)
CODE_TTL_SECONDS = 300
ACCESS_TOKEN_PREFIX = "oct_at_"
REFRESH_TOKEN_PREFIX = "oct_rt_"
_PKCE_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_REGISTRATION_LOCK = threading.Lock()
_REGISTRATION_ATTEMPTS: dict[str, list[float]] = {}
_REGISTRATION_LIMIT = 60
_REGISTRATION_WINDOW_SECONDS = 3600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _ttl_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def access_token_ttl() -> int:
    return _ttl_env("AI_FLEET_MCP_OAUTH_ACCESS_TTL_SECONDS", 3600, 60, 86400)


def refresh_token_ttl() -> int:
    return _ttl_env(
        "AI_FLEET_MCP_OAUTH_REFRESH_TTL_SECONDS", 30 * 86400, 3600, 90 * 86400
    )


def _is_loopback(hostname: str | None) -> bool:
    return (hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}


def _validate_base_url(raw: str) -> str | None:
    raw = (raw or "").strip().rstrip("/")
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if parsed.path not in ("", "/"):
        return None
    if parsed.scheme == "https" and parsed.hostname:
        return raw
    if parsed.scheme == "http" and _is_loopback(parsed.hostname):
        return raw
    return None


def public_base_url(request: Request | None = None) -> str | None:
    """Canonical Hub origin for OAuth discovery.

    Production must set AI_FLEET_HUB_PUBLIC_URL. Request-derived origins are
    accepted only for loopback development, so forwarded-host spoofing cannot
    redefine the issuer/resource in a public deployment.
    """
    configured = os.environ.get("AI_FLEET_HUB_PUBLIC_URL", "") or getattr(
        config, "HUB_PUBLIC_URL", ""
    )
    if configured:
        return _validate_base_url(configured)
    if request is None:
        return None
    host = request.headers.get("host") or request.url.netloc
    candidate = f"{request.url.scheme}://{host}"
    parsed = urlparse(candidate)
    if _is_loopback(parsed.hostname) or parsed.hostname == "testserver":
        # TestClient's synthetic host is not a production issuer. Tests that
        # exercise OAuth set AI_FLEET_HUB_PUBLIC_URL to an HTTPS origin.
        return _validate_base_url(candidate) if _is_loopback(parsed.hostname) else None
    return None


def resource_url(request: Request | None = None) -> str | None:
    base = public_base_url(request)
    return f"{base}/mcp" if base else None


def _oauth_unavailable() -> JSONResponse:
    return JSONResponse(
        {
            "error": "server_error",
            "error_description": (
                "MCP OAuth is not configured: set AI_FLEET_HUB_PUBLIC_URL "
                "to the Hub's public HTTPS origin"
            ),
        },
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


def _json_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _scope_set(raw: str | None, *, default: bool = False) -> set[str] | None:
    if raw is None or not raw.strip():
        return set(DEFAULT_SCOPES) if default else set()
    scopes = set(raw.split())
    if not scopes.issubset(set(SCOPES)):
        return None
    return scopes


def _valid_redirect_uri(uri: str) -> bool:
    if not isinstance(uri, str) or not uri or len(uri) > 2048:
        return False
    parsed = urlparse(uri)
    if parsed.username or parsed.password or parsed.fragment:
        return False
    if parsed.scheme == "https" and parsed.hostname:
        return True
    return parsed.scheme == "http" and _is_loopback(parsed.hostname)


def _client_or_none(client_id: str) -> dict | None:
    if not client_id or len(client_id) > 256:
        return None
    try:
        client = store.get_oauth_client(client_id)
    except Exception:
        return None
    if client is None or client.get("revoked_at"):
        return None
    return client


def _authorization_error_redirect(
    redirect_uri: str, issuer: str, error: str, description: str,
    state: str | None,
) -> RedirectResponse:
    params = {"error": error, "error_description": description, "iss": issuer}
    if state:
        params["state"] = state
    separator = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(
        f"{redirect_uri}{separator}{urlencode(params)}",
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _validate_authorization_params(params: dict, request: Request):
    """Return (base, client, scopes, error_response)."""
    base = public_base_url(request)
    if not base:
        return None, None, None, _oauth_unavailable()
    client_id = (params.get("client_id") or "").strip()
    redirect_uri = (params.get("redirect_uri") or "").strip()
    state = params.get("state")
    client = _client_or_none(client_id)
    if client is None:
        return base, None, None, _json_error(
            "invalid_client", "unknown or revoked OAuth client", 400
        )
    if redirect_uri not in client["redirect_uris"]:
        return base, client, None, _json_error(
            "invalid_request", "redirect_uri does not exactly match registration"
        )

    def fail(error, description):
        return base, client, None, _authorization_error_redirect(
            redirect_uri, base, error, description, state
        )

    if params.get("response_type") != "code":
        return fail("unsupported_response_type", "only response_type=code is supported")
    challenge = (params.get("code_challenge") or "").strip()
    if params.get("code_challenge_method") != "S256" or not _CHALLENGE_RE.match(challenge):
        return fail("invalid_request", "PKCE S256 code_challenge is required")
    resource = (params.get("resource") or "").strip()
    if resource != f"{base}/mcp":
        return fail("invalid_target", "resource must be this Hub's canonical /mcp URL")
    if "authorization_code" not in (client.get("grant_types") or []):
        return fail(
            "unauthorized_client",
            "client is not registered for authorization_code grant",
        )
    scopes = _scope_set(params.get("scope"), default=True)
    if scopes is None or not scopes:
        return fail("invalid_scope", "requested scope is not supported")
    registered_scopes = _scope_set(client.get("scope") or "")
    if not registered_scopes or not scopes.issubset(registered_scopes):
        return fail("invalid_scope", "requested scope exceeds client registration")
    return base, client, scopes, None


def _security_headers() -> dict:
    return {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "form-action 'self' https: http://127.0.0.1:* http://localhost:*; "
            "base-uri 'none'; frame-ancestors 'none'"
        ),
    }


def _authorize_page(params: dict, client: dict, scopes: set[str], base: str,
                    error: str = "") -> HTMLResponse:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(k, quote=True)}" '
        f'value="{html.escape(str(v), quote=True)}">'
        for k, v in params.items()
        if k in {
            "response_type", "client_id", "redirect_uri", "state", "scope",
            "code_challenge", "code_challenge_method", "resource",
        } and v is not None
    )
    scope_items = "".join(f"<li><code>{html.escape(s)}</code></li>" for s in sorted(scopes))
    error_html = f'<p class="error">{html.escape(error)}</p>' if error else ""
    client_name = html.escape(client.get("client_name") or "OAuth client")
    redirect_uri = html.escape(params.get("redirect_uri") or "")
    grant_types = client.get("grant_types") or []
    refresh_notice = (
        "<p>This client registered for refresh tokens: approval creates a "
        "persistent connection that can renew access until it expires or "
        "you revoke it.</p>"
        if "refresh_token" in grant_types else ""
    )
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Authorize Octopus MCP</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:680px;margin:40px auto;padding:0 20px;line-height:1.5}}
label{{display:block;margin-top:18px;font-weight:600}} input{{width:100%;padding:10px;box-sizing:border-box}}
button{{padding:10px 18px;margin:20px 10px 0 0}} .error{{color:#b00020}} code{{word-break:break-all}}
.notice{{background:#f4f4f4;padding:12px;border-radius:8px}}
</style></head><body>
<h1>Authorize Octopus MCP</h1>
<p><strong>{client_name}</strong> is requesting access to this Octopus Hub.</p>
<div class="notice">Warning: this client self-registered through dynamic
client registration and its name is unverified. Only approve if you started
this connection from ChatGPT or Codex and the redirect URI below is the one
you expect.</div>
<p>Redirect URI: <code>{redirect_uri}</code></p>
{refresh_notice}
<p>Requested scopes:</p><ul>{scope_items}</ul>
<div class="notice">Enter an existing Octopus tenant key or agent key only on
this Hub page (<code>{html.escape(base)}</code>). The key is checked by the Hub
and is not sent to ChatGPT or Codex. If you use a tenant key, also enter the
registered agent ID this connection should act as. If you use an agent key,
the agent ID must match that key or be left blank.</div>
{error_html}
<form method="post" action="/oauth/authorize" autocomplete="off">
{hidden}
<label>Octopus agent ID <input name="agent_id" autocomplete="off"></label>
<label>Octopus tenant or agent key
<input name="credential" type="password" autocomplete="off" required></label>
<button name="decision" value="approve" type="submit">Approve</button>
<button name="decision" value="deny" type="submit" formnovalidate>Deny</button>
</form></body></html>"""
    return HTMLResponse(body, headers=_security_headers())


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource_metadata(request: Request):
    base = public_base_url(request)
    if not base:
        return _oauth_unavailable()
    return JSONResponse(
        {
            "resource": f"{base}/mcp",
            "authorization_servers": [base],
            "scopes_supported": list(SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": "Octopus Remote MCP",
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/.well-known/oauth-authorization-server")
def authorization_server_metadata(request: Request):
    base = public_base_url(request)
    if not base:
        return _oauth_unavailable()
    return JSONResponse(
        {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "registration_endpoint": f"{base}/oauth/register",
            "revocation_endpoint": f"{base}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(SCOPES),
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": False,
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


def _registration_rate_limited(request: Request) -> bool:
    source = request.client.host if request.client else "unknown"
    now = time.monotonic()
    cutoff = now - _REGISTRATION_WINDOW_SECONDS
    with _REGISTRATION_LOCK:
        attempts = [t for t in _REGISTRATION_ATTEMPTS.get(source, []) if t > cutoff]
        if len(attempts) >= _REGISTRATION_LIMIT:
            _REGISTRATION_ATTEMPTS[source] = attempts
            return True
        attempts.append(now)
        _REGISTRATION_ATTEMPTS[source] = attempts
        # Bound process memory when many distinct sources appear.
        if len(_REGISTRATION_ATTEMPTS) > 10000:
            stale = [
                key for key, values in _REGISTRATION_ATTEMPTS.items()
                if not values or values[-1] <= cutoff
            ]
            for key in stale:
                _REGISTRATION_ATTEMPTS.pop(key, None)
    return False


@router.post("/oauth/register", status_code=201)
async def register_client(request: Request):
    base = public_base_url(request)
    if not base:
        return _oauth_unavailable()
    if _registration_rate_limited(request):
        return _json_error(
            "temporarily_unavailable",
            "too many OAuth client registrations from this source",
            429,
        )
    raw = await request.body()
    if len(raw) > 16384:
        return _json_error("invalid_client_metadata", "registration body is too large")
    try:
        payload = json.loads(raw or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _json_error("invalid_client_metadata", "registration body must be JSON")
    if not isinstance(payload, dict):
        return _json_error("invalid_client_metadata", "registration body must be an object")

    redirect_uris = payload.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not 1 <= len(redirect_uris) <= 10
        or not all(_valid_redirect_uri(uri) for uri in redirect_uris)
        or len(set(redirect_uris)) != len(redirect_uris)
    ):
        return _json_error(
            "invalid_redirect_uri",
            "redirect_uris must be unique HTTPS URIs, or HTTP loopback URIs, without fragments",
        )
    raw_grant_types = payload.get("grant_types") or ["authorization_code"]
    response_types = payload.get("response_types") or ["code"]
    if (
        not isinstance(raw_grant_types, list)
        or not all(isinstance(g, str) for g in raw_grant_types)
        or len(set(raw_grant_types)) != len(raw_grant_types)
        or not set(raw_grant_types).issubset(
            {"authorization_code", "refresh_token"}
        )
        or "authorization_code" not in raw_grant_types
    ):
        return _json_error(
            "invalid_client_metadata",
            "only authorization_code and refresh_token grants are supported",
        )
    # Grant order in DCR metadata is not significant; store canonical order.
    grant_types = [
        g for g in ("authorization_code", "refresh_token")
        if g in raw_grant_types
    ]
    if response_types != ["code"]:
        return _json_error(
            "invalid_client_metadata", "only response_types=['code'] is supported"
        )
    auth_method = payload.get("token_endpoint_auth_method") or "none"
    if auth_method != "none":
        return _json_error(
            "invalid_client_metadata",
            "only public clients with token_endpoint_auth_method=none are supported",
        )
    scopes = _scope_set(payload.get("scope") or "octopus:read")
    if scopes is None or not scopes:
        return _json_error("invalid_client_metadata", "scope is not supported")
    client_name = payload.get("client_name") or "ChatGPT/Codex MCP client"
    if not isinstance(client_name, str) or len(client_name) > 120:
        return _json_error("invalid_client_metadata", "client_name is invalid")
    client_name = "".join(ch for ch in client_name if ch.isprintable()).strip()

    client_id = f"oct_client_{secrets.token_urlsafe(24)}"
    now = _iso(_now())
    store.insert_oauth_client(
        {
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uris": redirect_uris,
            "grant_types": grant_types,
            "response_types": response_types,
            "token_endpoint_auth_method": "none",
            "scope": " ".join(sorted(scopes)),
            "created_at": now,
        }
    )
    return JSONResponse(
        {
            "client_id": client_id,
            "client_id_issued_at": int(_now().timestamp()),
            "client_name": client_name,
            "redirect_uris": redirect_uris,
            "grant_types": grant_types,
            "response_types": response_types,
            "token_endpoint_auth_method": "none",
            "scope": " ".join(sorted(scopes)),
        },
        status_code=201,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.get("/oauth/authorize")
def authorize_get(request: Request):
    params = dict(request.query_params)
    base, client, scopes, error = _validate_authorization_params(params, request)
    if error is not None:
        return error
    return _authorize_page(params, client, scopes, base)


async def _form(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > 16384:
        raise HTTPException(status_code=413, detail="form body is too large")
    parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] if values else "" for key, values in parsed.items()}


@router.post("/oauth/authorize")
async def authorize_post(request: Request):
    params = await _form(request)
    base, client, scopes, error = _validate_authorization_params(params, request)
    if error is not None:
        return error
    redirect_uri = params["redirect_uri"]
    state = params.get("state")
    if params.get("decision") != "approve":
        return _authorization_error_redirect(
            redirect_uri, base, "access_denied", "the owner denied the request", state
        )

    credential = params.get("credential") or ""
    requested_agent = (params.get("agent_id") or "").strip()
    try:
        auth = require_api_key(request, x_api_key=credential)
    except HTTPException:
        return _authorize_page(
            params, client, scopes, base,
            "The Octopus credential was not accepted.",
        )
    tenant_id = auth["tenant_id"]
    credential_agent = auth.get("agent_id")
    if credential_agent:
        if requested_agent and requested_agent != credential_agent:
            return _authorize_page(
                params, client, scopes, base,
                "The agent ID does not match the agent key.",
            )
        agent_id = credential_agent
    else:
        agent_id = requested_agent
        if not agent_id:
            return _authorize_page(
                params, client, scopes, base,
                "Enter the registered agent ID to bind to this connection.",
            )
    agent = registry.get_agent(agent_id, tenant_id=tenant_id)
    if agent is None or agent.get("status") != "Active":
        return _authorize_page(
            params, client, scopes, base,
            "That agent is not registered and Active in this tenant.",
        )

    code = secrets.token_urlsafe(48)
    now = _now()
    store.insert_oauth_code(
        {
            "code_hash": _hash_secret(code),
            "client_id": client["client_id"],
            "tenant_id": tenant_id,
            "agent_id": agent_id,
            "redirect_uri": redirect_uri,
            "resource": f"{base}/mcp",
            "scope": " ".join(sorted(scopes)),
            "code_challenge": params["code_challenge"],
            "expires_at": _iso(now + timedelta(seconds=CODE_TTL_SECONDS)),
            "created_at": _iso(now),
        }
    )
    response_params = {"code": code, "iss": base}
    if state:
        response_params["state"] = state
    separator = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(
        f"{redirect_uri}{separator}{urlencode(response_params)}",
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _issue_tokens(client_id: str, tenant_id: str, agent_id: str, resource: str,
                  scopes: set[str], family_id: str | None = None,
                  include_refresh: bool = True) -> dict:
    now = _now()
    access_token = ACCESS_TOKEN_PREFIX + secrets.token_urlsafe(48)
    refresh_token = REFRESH_TOKEN_PREFIX + secrets.token_urlsafe(48)
    family = family_id or str(uuid.uuid4())
    scope = " ".join(sorted(scopes))
    rows = [
        {
            "token_hash": _hash_secret(access_token),
            "token_type": "access",
            "client_id": client_id,
            "tenant_id": tenant_id,
            "agent_id": agent_id,
            "resource": resource,
            "scope": scope,
            "family_id": family,
            "expires_at": _iso(now + timedelta(seconds=access_token_ttl())),
            "created_at": _iso(now),
        }
    ]
    if include_refresh:
        rows.append(
            {
                "token_hash": _hash_secret(refresh_token),
                "token_type": "refresh",
                "client_id": client_id,
                "tenant_id": tenant_id,
                "agent_id": agent_id,
                "resource": resource,
                "scope": scope,
                "family_id": family,
                "expires_at": _iso(now + timedelta(seconds=refresh_token_ttl())),
                "created_at": _iso(now),
            }
        )
    store.insert_oauth_tokens(rows)
    # Permission audit: who bound which product session to which
    # agent, with what scopes. Client/scope/agent only -- a token
    # value never enters the audit log.
    try:
        from app import observability as _audit
        _audit.record(tenant_id, "oauth.token_issue", agent_id, {
            "client_id": client_id, "scope": scope,
            "resource": resource, "refresh": bool(include_refresh),
            "principal": {"kind": "oauth_client",
                          "client_id": client_id},
        })
    except Exception:  # noqa: BLE001 -- audit must not break OAuth
        pass
    response = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": access_token_ttl(),
        "scope": scope,
    }
    if include_refresh:
        response["refresh_token"] = refresh_token
    return response


def _agent_active(tenant_id: str, agent_id: str) -> bool:
    agent = registry.get_agent(agent_id, tenant_id=tenant_id)
    return agent is not None and agent.get("status") == "Active"


@router.post("/oauth/token")
async def token(request: Request):
    base = public_base_url(request)
    if not base:
        return _oauth_unavailable()
    params = await _form(request)
    if params.get("client_secret"):
        return _json_error(
            "invalid_client", "confidential clients are not supported", 401
        )
    client_id = (params.get("client_id") or "").strip()
    client = _client_or_none(client_id)
    if client is None:
        return _json_error("invalid_client", "unknown or revoked OAuth client", 401)
    grant_type = params.get("grant_type")
    expected_resource = f"{base}/mcp"
    requested_resource = (params.get("resource") or "").strip()
    if requested_resource and requested_resource != expected_resource:
        return _json_error("invalid_target", "resource does not match this MCP server")

    if grant_type == "authorization_code":
        code = params.get("code") or ""
        if not code:
            return _json_error("invalid_grant", "authorization code is required")
        row, already_used = store.consume_oauth_code(
            _hash_secret(code), _iso(_now())
        )
        if row is None or already_used:
            return _json_error("invalid_grant", "authorization code is invalid or already used")
        if _parse_iso(row["expires_at"]) <= _now():
            return _json_error("invalid_grant", "authorization code has expired")
        if row["client_id"] != client_id:
            return _json_error("invalid_grant", "authorization code was issued to another client")
        if params.get("redirect_uri") != row["redirect_uri"]:
            return _json_error("invalid_grant", "redirect_uri does not match authorization")
        if row["resource"] != expected_resource:
            return _json_error("invalid_target", "authorization code resource mismatch")
        verifier = params.get("code_verifier") or ""
        if not _PKCE_RE.match(verifier):
            return _json_error("invalid_grant", "PKCE code_verifier is invalid")
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        if not hmac.compare_digest(challenge, row["code_challenge"]):
            return _json_error("invalid_grant", "PKCE verification failed")
        if not _agent_active(row["tenant_id"], row["agent_id"]):
            return _json_error("invalid_grant", "bound agent is not Active")
        scopes = _scope_set(row["scope"]) or set()
        grant_types = client.get("grant_types") or []
        if "authorization_code" not in grant_types:
            return _json_error(
                "unauthorized_client",
                "client is not registered for authorization_code grant",
            )
        return JSONResponse(
            _issue_tokens(
                client_id, row["tenant_id"], row["agent_id"],
                expected_resource, scopes,
                include_refresh="refresh_token" in grant_types,
            ),
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    if grant_type == "refresh_token":
        if "refresh_token" not in (client.get("grant_types") or []):
            return _json_error(
                "unauthorized_client",
                "client is not registered for refresh_token grant",
            )
        refresh_token = params.get("refresh_token") or ""
        if not refresh_token.startswith(REFRESH_TOKEN_PREFIX):
            return _json_error("invalid_grant", "refresh token is invalid")
        token_hash = _hash_secret(refresh_token)
        row = store.get_oauth_token(token_hash)
        if row is None or row["token_type"] != "refresh":
            return _json_error("invalid_grant", "refresh token is invalid")
        if row["revoked_at"]:
            store.revoke_oauth_family(row["family_id"], _iso(_now()))
            return _json_error("invalid_grant", "refresh token reuse detected")
        if row["client_id"] != client_id:
            return _json_error("invalid_grant", "refresh token was issued to another client")
        if row["resource"] != expected_resource:
            return _json_error("invalid_target", "refresh token resource mismatch")
        if _parse_iso(row["expires_at"]) <= _now():
            return _json_error("invalid_grant", "refresh token has expired")
        if not _agent_active(row["tenant_id"], row["agent_id"]):
            store.revoke_oauth_family(row["family_id"], _iso(_now()))
            return _json_error("invalid_grant", "bound agent is not Active")
        granted_scopes = _scope_set(row["scope"]) or set()
        requested_scopes = _scope_set(params.get("scope"))
        if params.get("scope") and (
            requested_scopes is None or not requested_scopes.issubset(granted_scopes)
        ):
            return _json_error("invalid_scope", "requested scope exceeds the original grant")
        scopes = requested_scopes or granted_scopes
        rotated, already_revoked = store.rotate_oauth_refresh(
            token_hash, _iso(_now())
        )
        if rotated is None or already_revoked:
            store.revoke_oauth_family(row["family_id"], _iso(_now()))
            return _json_error("invalid_grant", "refresh token reuse detected")
        return JSONResponse(
            _issue_tokens(
                client_id, row["tenant_id"], row["agent_id"],
                expected_resource, scopes, family_id=row["family_id"],
            ),
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    return _json_error("unsupported_grant_type", "grant_type is not supported")


@router.post("/oauth/revoke")
async def revoke(request: Request):
    params = await _form(request)
    presented = params.get("token") or ""
    if presented:
        row = store.get_oauth_token(_hash_secret(presented))
        if row is not None:
            client_id = (params.get("client_id") or "").strip()
            if not client_id or client_id == row["client_id"]:
                if row["token_type"] == "refresh":
                    store.revoke_oauth_family(row["family_id"], _iso(_now()))
                else:
                    store.revoke_oauth_token(row["token_hash"], _iso(_now()))
                try:
                    from app import observability as _audit
                    _audit.record(
                        row["tenant_id"], "oauth.token_revoke",
                        row["agent_id"], {
                            "client_id": row["client_id"],
                            "token_type": row["token_type"],
                            "principal": {"kind": "oauth_client",
                                          "client_id": row["client_id"]},
                        })
                except Exception:  # noqa: BLE001
                    pass
    return JSONResponse(
        {}, headers={"Cache-Control": "no-store", "Pragma": "no-cache"}
    )


def authenticate_access_token(request: Request, presented: str) -> dict | None:
    """Validate an OAuth access token for Remote MCP, or return None."""
    if not presented.startswith(ACCESS_TOKEN_PREFIX):
        return None
    base = public_base_url(request)
    if not base:
        return None
    row = store.get_oauth_token(_hash_secret(presented))
    if row is None or row["token_type"] != "access" or row["revoked_at"]:
        return None
    if _parse_iso(row["expires_at"]) <= _now():
        return None
    if row["resource"] != f"{base}/mcp":
        return None
    if _client_or_none(row["client_id"]) is None:
        return None
    if not _agent_active(row["tenant_id"], row["agent_id"]):
        return None
    scopes = _scope_set(row["scope"])
    if scopes is None or not scopes:
        return None
    last_used = row.get("last_used_at")
    if not last_used or _parse_iso(last_used) < _now() - timedelta(seconds=60):
        try:
            store.touch_oauth_token(row["token_hash"], _iso(_now()))
        except Exception:
            pass
    auth = {
        "tenant_id": row["tenant_id"],
        "agent_id": row["agent_id"],
        "auth_kind": "oauth",
        "scopes": sorted(scopes),
        "client_id": row["client_id"],
        "resource": row["resource"],
    }
    request.state.auth = auth
    return auth


def challenge_header(request: Request, scope: str = "octopus:read",
                     error: str = "invalid_token") -> str:
    base = public_base_url(request)
    if not base:
        return f'Bearer error="{error}"'
    return (
        "Bearer "
        f'resource_metadata="{base}/.well-known/oauth-protected-resource", '
        f'scope="{scope}", error="{error}"'
    )


def profile_id(tenant_id: str, agent_id: str) -> str:
    digest = hashlib.sha256(
        f"octopus-profile\0{tenant_id}\0{agent_id}".encode("utf-8")
    ).hexdigest()
    return f"prf_{digest[:24]}"
