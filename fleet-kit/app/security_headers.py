"""P1 #szsi4m: security-headers middleware (fail-closed) + CSP
report intake. Design: cloud-slimming conforming v2-v2.5, P1.

- Core headers (nosniff / no-referrer / frame-ancestors 'none' /
  base-uri 'none', plus the exact Permissions-Policy and
  form-action 'self' inside CSP) cannot be ordinarily disabled.
  The only switch toggles CSP report-only vs enforce; a config
  value that does not parse defaults to report-only (on), never off.
- Install OUTERMOST via install_security_headers(app), wrapping the
  whole built middleware stack (including Starlette's
  ServerErrorMiddleware). That placement is load-bearing:
  * every response start that leaves the process - 2xx/3xx/4xx/5xx,
    static files, API errors, and the 500 ServerErrorMiddleware
    itself emits for an unhandled exception - passes the send
    wrapper and gains the headers;
  * downstream exceptions are NOT swallowed here. An unhandled
    endpoint exception still propagates after the 500 is sent
    (ServerErrorMiddleware re-raises), preserving the contract
    callers/tests rely on. Swallowing it in a user middleware
    inside ServerErrorMiddleware broke that contract (PR #378 CI:
    two pre-existing tests DID NOT RAISE) - do not reintroduce.
  * if building the headers themselves fails, the downstream
    response is replaced by a 500 carrying the static fallback
    header set (fail-closed, never naked).
  * once response start is sent, a later stream error cannot strip
    the headers already on the wire; it propagates.
- CSP reports: <=16KB, field whitelist, document-uri sanitized to
  origin+path, rate limited (IP 60/min, tenant 300/min), aggregate
  and drop counters kept, nothing else stored, and a report never
  triggers any action.
"""
from __future__ import annotations

import json
import logging
import os
import time
from urllib.parse import urlsplit

PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
CSP_VALUE = (
    "default-src 'self'; script-src 'self'; object-src 'none'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
    "report-uri /csp-report"
)
CORE_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", PERMISSIONS_POLICY.encode()),
)
_CSP_HEADER_NAMES = {b"content-security-policy",
                     b"content-security-policy-report-only"}
_OWNED = {name for name, _ in CORE_HEADERS} | _CSP_HEADER_NAMES

CSP_REPORT_MAX_BYTES = 16 * 1024
CSP_REPORT_IP_LIMIT = 60        # per minute
CSP_REPORT_TENANT_LIMIT = 300   # per minute
logger = logging.getLogger("agent_fleet_hub.security_headers")

CSP_REPORT_FIELDS = ("document-uri", "violated-directive",
                     "effective-directive", "disposition", "status-code")


def csp_mode(env=None) -> str:
    """'report-only' (default) or 'enforce'. Anything unparsable
    defaults to report-only: headers on, never silently off.
    Enforce is an operator flip after the 7-day zero-violation
    observation window (wuse判定), not a code default."""
    env = os.environ if env is None else env
    value = str(env.get("OCTOPUS_CSP_MODE", "")).strip().lower()
    if value in ("enforce", "enforced", "on"):
        return "enforce"
    return "report-only"


def build_headers(mode: str) -> list:
    csp_name = (b"content-security-policy" if mode == "enforce"
                else b"content-security-policy-report-only")
    return list(CORE_HEADERS) + [(csp_name, CSP_VALUE.encode())]


_FALLBACK_HEADERS = build_headers("report-only")


class SecurityHeadersMiddleware:
    """Pure ASGI middleware. Install outermost with
    install_security_headers(); see module docstring for why a
    plain add_middleware (inside ServerErrorMiddleware) is wrong."""

    def __init__(self, app, *, env=None, header_builder=None):
        self.app = app
        self._env = env
        self._header_builder = header_builder or (
            lambda: build_headers(csp_mode(self._env)))

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                try:
                    ours = self._header_builder()
                except Exception:
                    # Fail closed: refuse the downstream response
                    # rather than emit it without headers. The
                    # fallback header set is static and cannot fail.
                    logger.exception(
                        "security header build failed; answering 500 "
                        "with fallback headers")
                    await send({
                        "type": "http.response.start", "status": 500,
                        "headers": [(b"content-type", b"application/json")]
                        + _FALLBACK_HEADERS,
                    })
                    await send({"type": "http.response.body",
                                "body": b'{"detail":"security_headers_error"}'})
                    raise _ResponseReplaced()
                kept = [(k, v) for k, v in message.get("headers", [])
                        if k.lower() not in _OWNED]
                message = dict(message)
                message["headers"] = kept + ours
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except _ResponseReplaced:
            return
        # Downstream exceptions (before or after response start)
        # propagate untouched: with outermost installation the 500
        # ServerErrorMiddleware emits already carried our headers,
        # and post-start headers are already on the wire.


class _ResponseReplaced(Exception):
    pass


def install_security_headers(app, *, env=None, header_builder=None):
    """Wrap the app's entire built middleware stack so security
    headers are the outermost layer (outside ServerErrorMiddleware).
    Call once, after all routes/middleware are registered; the app
    object itself is unchanged, so dependency_overrides, routing
    and TestClient(app) keep working. Returns the app."""
    inner = app.build_middleware_stack()
    app.middleware_stack = SecurityHeadersMiddleware(
        inner, env=env, header_builder=header_builder)
    return app


def _sanitize_uri(value) -> str:
    """origin+path only: query/fragment (where tokens live) dropped."""
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value.strip()[:2048])
    except ValueError:
        return ""
    if parts.scheme in ("http", "https") and parts.netloc:
        host = parts.hostname or ""
        return f"{parts.scheme}://{host}{parts.path or '/'}"
    # Non-URL values (e.g. "inline", "eval") keep a short token form.
    token = value.strip().split()[0][:64] if value.strip() else ""
    return token if all(c.isalnum() or c in "-_" for c in token) else ""


def sanitize_csp_report(raw) -> dict | None:
    """Whitelist + sanitize one report object. Returns None if the
    shape is unusable. Unknown fields (script-sample, blocked-uri
    with query strings, anything token-shaped) are dropped."""
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("csp-report"), dict):
        raw = raw["csp-report"]
    elif isinstance(raw.get("body"), dict):
        raw = raw["body"]
    out = {}
    for field_name in CSP_REPORT_FIELDS:
        if field_name not in raw:
            continue
        value = raw[field_name]
        if field_name == "document-uri":
            cleaned = _sanitize_uri(value)
            if cleaned:
                out[field_name] = cleaned
        elif field_name == "status-code":
            if isinstance(value, int) and not isinstance(value, bool) \
                    and 100 <= value <= 599:
                out[field_name] = value
        elif isinstance(value, str):
            # Directive/disposition tokens only; anything with
            # whitespace or punctuation beyond directive syntax is
            # dropped rather than stored.
            token = value.strip()[:128]
            if token and all(c.isalnum() or c in "-' " for c in token):
                out[field_name] = token
    return out or None


class CSPReportStore:
    """Aggregate/drop counters + fixed-window rate limits.
    Stores counters and the last sanitized report shape only;
    never raw bodies, never triggers actions."""

    def __init__(self, *, clock=time.monotonic):
        self._clock = clock
        self.accepted = 0
        self.dropped = 0
        self.last_sanitized: dict | None = None
        self._ip_windows: dict = {}
        self._tenant_windows: dict = {}

    def _hit(self, windows: dict, key: str, limit: int) -> bool:
        now = self._clock()
        window = int(now // 60)
        bucket = windows.setdefault(key, [window, 0])
        if bucket[0] != window:
            bucket[0], bucket[1] = window, 0
        bucket[1] += 1
        return bucket[1] <= limit

    def ingest(self, body: bytes, *, client_ip: str,
               tenant_key: str = "anon") -> tuple[int, dict]:
        if len(body) > CSP_REPORT_MAX_BYTES:
            self.dropped += 1
            return 413, {"detail": "csp_report_too_large"}
        if not self._hit(self._ip_windows, client_ip or "unknown",
                         CSP_REPORT_IP_LIMIT):
            self.dropped += 1
            return 429, {"detail": "csp_report_rate_limited"}
        if not self._hit(self._tenant_windows, tenant_key or "anon",
                         CSP_REPORT_TENANT_LIMIT):
            self.dropped += 1
            return 429, {"detail": "csp_report_rate_limited"}
        try:
            parsed = json.loads(body.decode("utf-8")) if body else None
        except (ValueError, UnicodeDecodeError):
            parsed = None
        reports = parsed if isinstance(parsed, list) else [parsed]
        sanitized = [s for s in (sanitize_csp_report(r) for r in reports)
                     if s]
        if not sanitized:
            self.dropped += 1
            return 400, {"detail": "csp_report_unusable"}
        self.accepted += len(sanitized)
        self.last_sanitized = sanitized[-1]
        return 204, {}
