"""Module 1 - Identity & Authorization (minimal, Stage 0).

Two credential kinds, both via header X-API-Key:

- Tenant key: one API key per tenant (AI_FLEET_TENANT_API_KEYS maps key
  -> tenant id; when unset, the single AI_FLEET_API_KEY maps to
  DEFAULT_TENANT). Identifies a tenant only, never an agent.
- Agent key: one credential per agent (AI_FLEET_AGENT_API_KEYS maps key
  -> {"agent_id": ..., "tenant_id": ...}). Identifies the agent AND its
  tenant. An agent key is valid only while its agent is registered and
  Active; suspending the agent revokes the credential. No raw credential
  is ever shared between agents (principle 3).

require_api_key accepts either kind and returns
{"tenant_id", "agent_id" (None for tenant keys), "auth_kind"}.
require_agent_auth accepts only agent keys; endpoints that must prove
which agent acted (delivery receipts, formal T01) use it, so the acting
identity is derived from the authenticated principal, never trusted from
a request-body field.

Every resolver records what it learned on request.state so the audit
layer can attribute a denied request (T09):

- request.state.auth: the authenticated principal (set on success)
- request.state.claimed: {"tenant_id", "agent_id"} named by an agent key
  that was refused (suspended, unregistered, or not in its own tenant),
  so the owning tenant can see a revoked agent still knocking.
The presented key itself is never stored or logged.

Hash-only key storage (B2, app/identity/keyhash.py): every key setting
(AI_FLEET_TENANT_API_KEYS, AI_FLEET_AGENT_API_KEYS, AI_FLEET_API_KEY,
AI_FLEET_OPERATOR_API_KEY) holds the key's hash, "sha256:<64 hex>" or
"hmac-sha256:<64 hex>" (pepper: AI_FLEET_KEY_PEPPER), never the key. A
presented key is hashed and compared in constant time against every
configured entry. A configuration that still holds a plaintext key is
refused at startup (validate_key_config names the variable, never the
value); at request time a plaintext entry is never matched, so it fails
closed even where the startup check did not run.

Brute-force backoff (B2, app/identity/attempts.py): repeated failures of
the same presented key, or many failures from one source, are answered 429
(Retry-After) before the key is checked. Keys that authenticated recently
are exempt from the source scope, so an attacker behind a shared reverse
proxy cannot lock out the legitimate clients behind it.

Tenant ids and system actors (reserved-name fix):

- A tenant id must match TENANT_ID_PATTERN (letters, digits, ".", "_",
  "-"; no ":"). Audit entries are scoped by actor = tenant id, so a tenant
  configured as "unauthenticated" used to read every unauthenticated denial.
  System actors now carry the "sys:" prefix, which no tenant id can have.
  A key whose tenant id is malformed is refused (fail closed) and the
  startup check reports it.
- Operator key (AI_FLEET_OPERATOR_API_KEY, optional): platform-wide audit
  views (/ops/...). It is a separate credential: it never passes tenant or
  agent endpoints, and tenant/agent keys never pass operator endpoints.

This is a placeholder for the full auth model (plan v0.2.6 §7): per-agent
credentials, scoped tokens, and human approval for high-risk ops.
"""
import json
import logging
import math
import os
import re
import time

from fastapi import Header, HTTPException, Request

from app import config
from app import tenant_isolation
from app.identity import keyhash
from app.identity.attempts import AuthAttemptLimiter

logger = logging.getLogger("agent_fleet_hub.identity")

TENANT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SYSTEM_ACTOR_PREFIX = "sys:"
UNAUTHENTICATED_ACTOR = "sys:unauthenticated"
OPERATOR_ACTOR = "sys:operator"
OPERATOR_KEY_ENV = "AI_FLEET_OPERATOR_API_KEY"
API_KEY_ENV = "AI_FLEET_API_KEY"
TENANT_KEYS_ENV = "AI_FLEET_TENANT_API_KEYS"
AGENT_KEYS_ENV = "AI_FLEET_AGENT_API_KEYS"
# P1-1 (A2, issue #4 Q1/Q2): tenant-key send-as allowlist and task
# delegation whitelist. Both are JSON env vars, read fresh per call (like
# _key_map) so tests can set them with monkeypatch. Fail-closed.
TENANT_SEND_AS_ENV = "AI_FLEET_TENANT_SEND_AS"
TASK_DELEGATION_ENV = "AI_FLEET_TASK_DELEGATION"
MIN_OPERATOR_KEY_LENGTH = 24
# Appended to every "plaintext key" startup error. Names what to do, never
# a key value.
MIGRATION_HINT = (
    "plaintext keys are refused; re-issue the key(s) and configure only their "
    "hashes ('sha256:<64 hex>' or 'hmac-sha256:<64 hex>'), e.g. with "
    "'python3 scripts/gen_keys.py new' - see fleet-kit-docs/04-identity-tenancy.md"
)

# Process-wide, like main.denial_limiter. Tests reset it (tests/conftest.py).
attempt_limiter = AuthAttemptLimiter(
    window_seconds=config.AUTH_FAIL_WINDOW_SECONDS,
    per_credential=config.AUTH_FAIL_PER_CREDENTIAL,
    per_source=config.AUTH_FAIL_PER_SOURCE,
    backoff_base_seconds=config.AUTH_BACKOFF_BASE_SECONDS,
    backoff_max_seconds=config.AUTH_BACKOFF_MAX_SECONDS,
    known_good_ttl_seconds=config.AUTH_KNOWN_GOOD_TTL_SECONDS,
    max_tracked=config.AUTH_MAX_TRACKED,
)


# Presence (2026-12-15): last_seen_at was only refreshed by heartbeat /
# fleet calls, so a member actively using the API (tasks, messages,
# files) still showed offline after 60s -- Cue never heartbeats and
# xuse/muse went stale while working. Any successful agent-key auth is
# proof of life; refresh last_seen_at, throttled per agent so hot paths
# do not write on every request. Best-effort: presence must never break
# authentication.
_PRESENCE_TOUCH_INTERVAL_SECONDS = 30
_presence_touched_at: dict = {}


def _touch_presence(tenant_id, agent_id) -> None:
    now = time.monotonic()
    key = (tenant_id, agent_id)
    if now - _presence_touched_at.get(key, 0.0) < _PRESENCE_TOUCH_INTERVAL_SECONDS:
        return
    _presence_touched_at[key] = now
    try:
        from datetime import datetime, timezone

        from app import storage as _db

        _db.set_agent_last_seen(
            agent_id, datetime.now(timezone.utc).isoformat(),
            tenant_id=tenant_id)
    except Exception:  # noqa: BLE001 -- presence is best-effort
        pass


def touch_presence(tenant_id, agent_id) -> None:
    """Public presence renewal for long-lived authenticated
    connections (deliveries long-poll): auth only runs once when the
    connection opens, so a hanging connection must renew last_seen
    itself or its owner flickers offline mid-connection."""
    _touch_presence(tenant_id, agent_id)


def valid_tenant_id(tenant_id) -> bool:
    return isinstance(tenant_id, str) and bool(TENANT_ID_PATTERN.match(tenant_id))


def _key_map(var: str) -> dict:
    raw = os.environ.get(var, "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _tenant_key_map() -> dict:
    return _key_map(TENANT_KEYS_ENV)


def _agent_key_map() -> dict:
    return _key_map(AGENT_KEYS_ENV)


def _valid_agent_id(agent_id) -> bool:
    """Agent ids are non-empty strings. The registry rejects unknown agents
    at request time, so this only guards the config shape."""
    return isinstance(agent_id, str) and len(agent_id) > 0


def tenant_send_as_map() -> dict:
    """P1-1a (Q1): tenant_id -> [agent_ids] a tenant key may send as.

    Read fresh per call (like _key_map). Malformed JSON or an invalid
    entry fails closed: that tenant's entry is dropped (no send-as).
    """
    raw = os.environ.get(TENANT_SEND_AS_ENV, "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    result = {}
    for tenant_id, agent_ids in parsed.items():
        if not valid_tenant_id(tenant_id):
            continue
        if not isinstance(agent_ids, list) or not all(
            _valid_agent_id(a) for a in agent_ids
        ):
            continue
        result[tenant_id] = list(agent_ids)
    return result


def task_delegation_map() -> dict:
    """Legacy P1-1b (Q2) whitelist map: tenant_id -> {creator: [assignees]}.

    #qsbm6z superseded the whitelist gate (same-tenant dispatch by
    default, gated by can_dispatch + rate/depth caps); this parser is
    kept only for the legacy can_delegate_task helper and no longer
    gates dispatch. Read fresh per call; malformed entries are dropped.
    """
    raw = os.environ.get(TASK_DELEGATION_ENV, "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    result = {}
    for tenant_id, creators in parsed.items():
        if not valid_tenant_id(tenant_id):
            continue
        if not isinstance(creators, dict):
            continue
        tenant_result = {}
        for creator_agent_id, assignee_ids in creators.items():
            if not _valid_agent_id(creator_agent_id):
                continue
            if not isinstance(assignee_ids, list) or not all(
                _valid_agent_id(a) for a in assignee_ids
            ):
                continue
            tenant_result[creator_agent_id] = list(assignee_ids)
        result[tenant_id] = tenant_result
    return result


def _pepper() -> str:
    return os.environ.get(keyhash.PEPPER_ENV, "")


def _hashed_entries(mapping: dict) -> list:
    """(normalized hash, value) for the hashed entries of a key map. A
    plaintext entry is left out: it can never match (fail closed)."""
    return [(keyhash.normalize(k), v) for k, v in mapping.items() if keyhash.is_hashed(k)]


def _single_key_hash() -> str:
    return keyhash.normalize(config.API_KEY) if keyhash.is_hashed(config.API_KEY) else ""


def _client_key_hashes() -> set:
    """Every configured tenant/agent key hash (operator reuse check)."""
    hashes = {h for h, _ in _hashed_entries(_tenant_key_map())}
    hashes |= {h for h, _ in _hashed_entries(_agent_key_map())}
    single = _single_key_hash()
    if single:
        hashes.add(single)
    return hashes


def _map_problems(var: str) -> list:
    raw = os.environ.get(var, "")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return [f"{var} is not valid JSON"]
    if not isinstance(parsed, dict):
        return [f"{var} must be a JSON object mapping key hashes to entries"]
    plaintext = sum(1 for k in parsed if not keyhash.is_hashed(k))
    if plaintext:
        return [f"{var}: {plaintext} of {len(parsed)} entries are not in hashed form; {MIGRATION_HINT}"]
    return []


def _duplicate_hash_problems() -> list:
    """A key hash configured twice with different letter case, in any key setting.

    Hashes are compared after normalize() (lower-case hex), so two entries
    that differ only in letter case are the same key: the second can never
    match, because find() returns the first. The same hash string written
    identically in two settings (as the demo does for the single key and
    the demo tenant key) is the same key on purpose and is left alone.
    The operator key is left out here: _operator_key_problems() already
    reports it, also after normalize(), when it reuses a tenant or agent
    key. Messages name settings only, never key values.
    """
    seen = {}
    problems = []
    settings = (
        (TENANT_KEYS_ENV, list(_tenant_key_map())),
        (AGENT_KEYS_ENV, list(_agent_key_map())),
        (API_KEY_ENV, [config.API_KEY] if config.API_KEY else []),
    )
    for var, values in settings:
        for value in values:
            if not keyhash.is_hashed(value):
                continue
            normalized = keyhash.normalize(value)
            if normalized in seen:
                first_var, first_value = seen[normalized]
                if value == first_value:
                    continue  # identical hash string: intentional reuse, not a shadow
                if first_var == var:
                    problems.append(
                        f"{var} contains a duplicate key hash (the same hash "
                        "twice after lower-casing the hex; entries that differ "
                        "only in letter case are the same key)"
                    )
                else:
                    problems.append(
                        f"{var} contains a key hash already configured in {first_var} "
                        "(duplicate after lower-casing the hex; entries that "
                        "differ only in letter case are the same key)"
                    )
            else:
                seen[normalized] = (var, value)
    return problems


def _operator_key_problems(value: str) -> list:
    """Problems with the operator key setting. Messages name settings only."""
    problems = []
    others = _client_key_hashes()
    if keyhash.is_hashed(value):
        # Only the hash is known here, so the length rule is enforced where
        # keys are issued (scripts/gen_keys.py); reuse is still detectable.
        if keyhash.normalize(value) in others:
            problems.append(f"{OPERATOR_KEY_ENV} must differ from every tenant and agent key")
        return problems
    problems.append(f"{OPERATOR_KEY_ENV} is not in hashed form; {MIGRATION_HINT}")
    # Still say what else is wrong with the value, so the re-issued key does
    # not repeat the mistake. Both checks only look at the value; it is never
    # echoed.
    if len(value) < MIN_OPERATOR_KEY_LENGTH:
        problems.append(f"{OPERATOR_KEY_ENV} must be at least {MIN_OPERATOR_KEY_LENGTH} characters")
    if any(h in others for h in keyhash.presented_hashes(value, _pepper()).values()):
        problems.append(f"{OPERATOR_KEY_ENV} must differ from every tenant and agent key")
    return problems


def _operator_key_hash() -> str:
    """The configured operator key hash, or "" when unset or unusable (fail closed)."""
    value = os.environ.get(OPERATOR_KEY_ENV, "")
    if not value:
        return ""
    unusable = bool(_operator_key_problems(value)) or bool(_scheme_problems()) or (
        keyhash.scheme_of(value) == keyhash.SCHEME_HMAC and not _pepper()
    )
    if unusable:
        logger.error("%s is set but unusable; operator endpoints are disabled", OPERATOR_KEY_ENV)
        return ""
    return keyhash.normalize(value)


def _key_schemes() -> dict:
    """Hash scheme -> names of the key settings holding entries in it, over all
    four key settings. Plaintext entries are left out (reported elsewhere)."""
    settings = (
        (TENANT_KEYS_ENV, list(_tenant_key_map())),
        (AGENT_KEYS_ENV, list(_agent_key_map())),
        (API_KEY_ENV, [config.API_KEY]),
        (OPERATOR_KEY_ENV, [os.environ.get(OPERATOR_KEY_ENV, "")]),
    )
    schemes = {}
    for var, values in settings:
        for value in values:
            if keyhash.is_hashed(value):
                names = schemes.setdefault(keyhash.scheme_of(value), [])
                if var not in names:
                    names.append(var)
    return schemes


def _uses_hmac() -> bool:
    return keyhash.SCHEME_HMAC in _key_schemes()


def _scheme_problems() -> list:
    """One hash scheme per deployment. sha256(K) and hmac-sha256(K) of the same
    key K differ as strings, so the operator reuse check (a hash comparison)
    cannot see K reused across schemes; refusing a mixed configuration keeps
    that check sound. Messages name settings only, never key values."""
    schemes = _key_schemes()
    if len(schemes) < 2:
        return []
    return [
        f"key hashes must all use one scheme (all {keyhash.SCHEME_HMAC} with {keyhash.PEPPER_ENV} set, "
        f"or all {keyhash.SCHEME_SHA256}), but {keyhash.SCHEME_SHA256} is used in "
        f"{', '.join(schemes[keyhash.SCHEME_SHA256])} and {keyhash.SCHEME_HMAC} in "
        f"{', '.join(schemes[keyhash.SCHEME_HMAC])}"
    ]


def validate_key_config() -> list:
    """Problems in the key configuration (startup check). Messages name tenant
    ids and settings, never key values."""
    problems = []
    if not valid_tenant_id(config.DEFAULT_TENANT):
        problems.append(f"AI_FLEET_TENANT {config.DEFAULT_TENANT!r} is not a valid tenant id")
    problems.extend(_map_problems(TENANT_KEYS_ENV))
    problems.extend(_map_problems(AGENT_KEYS_ENV))
    problems.extend(_duplicate_hash_problems())
    for tenant_id in _tenant_key_map().values():
        if not valid_tenant_id(tenant_id):
            problems.append(f"AI_FLEET_TENANT_API_KEYS: invalid tenant id {tenant_id!r}")
    for entry in _agent_key_map().values():
        tenant_id = entry.get("tenant_id") if isinstance(entry, dict) else None
        if not valid_tenant_id(tenant_id):
            problems.append(f"AI_FLEET_AGENT_API_KEYS: invalid tenant id {tenant_id!r}")
        if isinstance(entry, dict) and entry.get("scopes") is not None:
            try:
                tenant_isolation.validate_scopes(entry["scopes"])
            except ValueError:
                problems.append(
                    "AI_FLEET_AGENT_API_KEYS: scope outside the "
                    "tenant-isolation scope enum")
    if config.API_KEY and not keyhash.is_hashed(config.API_KEY):
        problems.append(f"{API_KEY_ENV} is not in hashed form; {MIGRATION_HINT}")
    pepper = _pepper()
    if pepper and len(pepper) < keyhash.MIN_PEPPER_LENGTH:
        problems.append(f"{keyhash.PEPPER_ENV} must be at least {keyhash.MIN_PEPPER_LENGTH} characters")
    if not pepper and _uses_hmac():
        problems.append(f"hmac-sha256 key hashes are configured but {keyhash.PEPPER_ENV} is not set")
    problems.extend(_scheme_problems())
    key = os.environ.get(OPERATOR_KEY_ENV, "")
    if key:
        problems.extend(_operator_key_problems(key))
    return problems


def _source(request: Request) -> str:
    # The direct peer, as in main._source: X-Forwarded-For is not trusted
    # (client-controlled). Behind a proxy this is the proxy for everyone,
    # which is why the source scope exempts known-good keys (attempts.py).
    return request.client.host if request.client else "unknown"


def _too_many(wait: float) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="too many failed authentication attempts; retry later",
        headers={"Retry-After": str(max(1, math.ceil(wait)))},
    )


def _guarded(request: Request, realm: str, x_api_key: str, check):
    """Run check(request, x_api_key) under the brute-force backoff.

    A 401 from check is a failed attempt and is counted; anything else it
    raises (e.g. 403) happened after the key was accepted. While the key or
    its source is in backoff, the key is not checked at all: 429.
    """
    fingerprint = attempt_limiter.fingerprint(realm, x_api_key)
    source = _source(request)
    wait = attempt_limiter.check(fingerprint, source)
    if wait > 0:
        raise _too_many(wait)
    try:
        auth = check(request, x_api_key)
    except HTTPException as exc:
        if exc.status_code == 401:
            attempt_limiter.failure(fingerprint, source)
        raise
    attempt_limiter.success(fingerprint)
    return auth


def _check_client_key(request: Request, x_api_key: str) -> dict:
    presented = keyhash.presented_hashes(x_api_key, _pepper())
    # P2 (#q4hrx1) G1: a tenant key exchanged for a browser session is
    # tombstoned by hash and never revives on the old key path.
    try:
        from app import browser_sessions as _bs

        if _bs.tenant_key_revoked(list(presented.values())):
            raise HTTPException(status_code=401, detail="invalid or missing API key")
    except HTTPException:
        raise
    except Exception:
        # Tombstone store unreadable: fail closed, never revive (G1).
        raise HTTPException(status_code=401, detail="invalid or missing API key")
    # All three lookups always run (no short-circuit), each over every entry.
    entry = keyhash.find(presented, _hashed_entries(_agent_key_map()))
    if entry is None:
        # Tunnel connect codes issue agent keys stored (hashed) in the DB
        # instead of the env map (docs/tunnel-connect.md). Same rules:
        # hash-only, live only while the agent is Active (checked below).
        try:
            from app import storage as _db

            entry = _db.find_issued_agent_key(list(presented.values()))
        except Exception:
            entry = None  # DB not initialised yet: fail closed
    tenant_id = keyhash.find(presented, _hashed_entries(_tenant_key_map()))
    single = _single_key_hash()
    single_ok = keyhash.find(presented, [(single, True)] if single else []) is True
    # Agent keys first: they carry the acting identity.
    if entry is not None:
        agent_id = entry.get("agent_id") if isinstance(entry, dict) else None
        tenant_id = entry.get("tenant_id") if isinstance(entry, dict) else None
        if not agent_id or not valid_tenant_id(tenant_id):
            if tenant_id:
                logger.error("agent key with malformed tenant id %r refused", tenant_id)
            raise HTTPException(status_code=401, detail="invalid agent credential")
        # The credential is live only while its agent is registered in the
        # credential's own tenant and Active; suspending the agent revokes
        # it. (Looking the agent up globally let a key that names another
        # tenant's agent pass as live.)
        from app import registry

        agent = registry.get_agent(agent_id, tenant_id=tenant_id)
        if agent is None or agent["status"] != "Active":
            request.state.claimed = {"tenant_id": tenant_id, "agent_id": agent_id}
            raise HTTPException(status_code=401, detail="invalid agent credential")
        # #a132nv: agent key bound to tenant+agent+scope. Scopes ride
        # the key entry (env map list, or issued-key JSON); an
        # out-of-enum scope fails closed. None = legacy key.
        raw_scopes = entry.get("scopes") if isinstance(entry, dict) else None
        if isinstance(raw_scopes, str):
            try:
                raw_scopes = json.loads(raw_scopes)
            except ValueError:
                raise HTTPException(
                    status_code=401, detail="invalid agent credential")
        scopes = None
        if raw_scopes is not None:
            try:
                scopes = sorted(tenant_isolation.validate_scopes(raw_scopes))
            except ValueError:
                raise HTTPException(
                    status_code=401, detail="invalid agent credential")
        auth = {"tenant_id": tenant_id, "agent_id": agent_id,
                "auth_kind": "agent", "scopes": scopes}
        _touch_presence(tenant_id, agent_id)
    else:
        if tenant_id is not None and not valid_tenant_id(tenant_id):
            logger.error("tenant key with malformed tenant id %r refused", tenant_id)
            raise HTTPException(status_code=401, detail="invalid or missing API key")
        if tenant_id is not None:
            auth = {"tenant_id": tenant_id, "agent_id": None, "auth_kind": "tenant"}
        elif _tenant_key_map() or not single_ok:
            raise HTTPException(status_code=401, detail="invalid or missing API key")
        else:
            auth = {"tenant_id": config.DEFAULT_TENANT, "agent_id": None, "auth_kind": "tenant"}
    request.state.auth = auth
    return auth


# P2 (#q4hrx1): cookie-forbidden prefixes live in browser_sessions
# (single table, shared with the CSRF middleware).


def _session_auth(request: Request):
    from app import browser_sessions as _bs

    # Single normalization pipeline: middleware parsed the cookie once
    # into scope; never re-parse via Starlette (#381 B-CSRF-DESYNC).
    token = _bs.session_token_from_scope(request.scope)
    if not token:
        return None
    path = request.url.path.rstrip("/") or "/"
    if any(path == p or path.startswith(p + "/")
           for p in _bs.COOKIE_FORBIDDEN_PREFIXES):
        raise HTTPException(status_code=401, detail="session cookie not accepted here")
    sess = _bs.validate_session(token, touch=False)
    if sess is None:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    # P2: emergency stop revokes all sessions of the tenant (M-2 set),
    # checked before any idle touch; stop-read errors fail closed.
    try:
        from app import mcp_policy as _mp

        stopped = _mp.emergency_stop_active()
    except Exception:
        raise HTTPException(status_code=401, detail="emergency_stop")
    if stopped:
        _bs.revoke_all(sess["tenant_id"], reason="emergency_stop")
        raise HTTPException(status_code=401, detail="emergency_stop")
    # B-SESSION-REVALIDATE (#381): the touching re-validate is
    # authoritative. None (revoked/expired/epoch bump between the two
    # reads) is 401, never a fallback to the first snapshot.
    sess = _bs.validate_session(token)
    if sess is None:
        raise HTTPException(status_code=401, detail="invalid or expired session")
    auth = {"tenant_id": sess["tenant_id"], "agent_id": None,
            "auth_kind": "session", "role": sess["role"],
            "session_epoch": sess["session_epoch"],
            "role_epoch": sess["role_epoch"],
            "session_id_hash": sess["id_hash"]}
    request.state.auth = auth
    request.state.session = sess
    return auth


def _resolve(request: Request, x_api_key: str | None) -> dict:
    if not x_api_key:
        auth = _session_auth(request)
        if auth is not None:
            return auth
        # Nothing presented, nothing guessed: refused, not counted.
        raise HTTPException(status_code=401, detail="invalid or missing API key")
    return _guarded(request, "client", x_api_key, _check_client_key)


def _enforce_agent_scope(request: Request, auth: dict) -> dict:
    route = request.scope.get("route")
    try:
        tenant_isolation.check_agent_scope(
            auth, request.method, request.url.path,
            route_template=getattr(route, "path", None))
    except tenant_isolation.TenantIsolationError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    return auth


def require_api_key(request: Request, x_api_key: str | None = Header(default=None)):
    return _enforce_agent_scope(request, _resolve(request, x_api_key))


def require_agent_auth(request: Request, x_api_key: str | None = Header(default=None)):
    """Only an agent credential passes. Used where the acting agent must
    be proven (delivery receipts): the identity comes from the credential,
    never from a request-body field."""
    auth = _resolve(request, x_api_key)
    if auth.get("agent_id") is None:
        raise HTTPException(status_code=401, detail="agent credential required")
    return _enforce_agent_scope(request, auth)


def require_tenant_auth(request: Request, x_api_key: str | None = Header(default=None)):
    """Tenant/admin key only. Agent keys cannot approve/suspend/register."""
    auth = _resolve(request, x_api_key)
    if auth.get("agent_id") is not None:
        raise HTTPException(status_code=403, detail="tenant admin credential required")
    return auth


def _try_operator_key(request: Request, x_api_key: str) -> dict | None:
    """Return the operator auth dict when the presented key matches the
    configured operator key, else None. Shared by _check_operator_key
    (/ops/*, operator only) and _check_task_key (the two task endpoints):
    one place decides what "the operator key" means, so the two paths
    cannot drift apart. _operator_key_hash() returns "" when the operator
    key is unset or unusable, so a misconfigured operator key fails closed."""
    expected = _operator_key_hash()
    if not expected:
        return None
    presented = keyhash.presented_hashes(x_api_key, _pepper())
    if keyhash.find(presented, [(expected, True)]) is not True:
        return None
    auth = {"tenant_id": OPERATOR_ACTOR, "agent_id": None, "auth_kind": "operator"}
    request.state.auth = auth
    return auth


def _check_task_key(request: Request, x_api_key: str) -> dict:
    """Client or operator credential, checked once: the operator key first
    (when configured and usable), then the agent/tenant/single-key logic.
    One _guarded call counts a bad presentation once, in the "client" realm."""
    auth = _try_operator_key(request, x_api_key)
    if auth is not None:
        return auth
    return _check_client_key(request, x_api_key)


def require_task_auth(request: Request, x_api_key: str | None = Header(default=None)):
    """Client or operator credential. Only for POST /tasks and
    POST /tasks/{task_id}/messages: the two endpoints where the operator
    acts cross-tenant, unrestricted by the P1-1 whitelists. Every other
    endpoint keeps require_api_key, so the operator key still gets 401
    there (see test_operator_key_does_not_pass_tenant_endpoints)."""
    if not x_api_key:
        auth = _session_auth(request)
        if auth is not None:
            return auth
        # Nothing presented, nothing guessed: refused, not counted.
        raise HTTPException(status_code=401, detail="invalid or missing API key")
    return _enforce_agent_scope(
        request, _guarded(request, "client", x_api_key, _check_task_key))


def _check_operator_key(request: Request, x_api_key: str) -> dict:
    auth = _try_operator_key(request, x_api_key)
    if auth is None:
        raise HTTPException(status_code=401, detail="operator credential required")
    return auth


def require_operator_auth(request: Request, x_api_key: str | None = Header(default=None)):
    """Operator key only (platform-wide audit views). Hash compared in
    constant time; failures share the brute-force backoff (own realm, so a
    tenant key that fails here is not backed off on tenant endpoints)."""
    if not x_api_key:
        raise HTTPException(status_code=401, detail="operator credential required")
    return _guarded(request, "operator", x_api_key, _check_operator_key)
