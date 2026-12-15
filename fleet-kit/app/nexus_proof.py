"""Nexus proof integration (Buildathon #b9f7g0 attempt 4).

IMPORTANT: The Nexus API key is expected to be provided via environment variable
(AI_FLEET_NEXUS_API_KEY) or vault injection at runtime. This module NEVER persists,
logs, or returns the key. It is only used transiently in outbound requests.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from app import config


class NexusNotConfigured(Exception):
    """Raised when Nexus is not fully configured for outbound calls."""


def _is_configured() -> bool:
    return bool(config.NEXUS_ENABLED and config.NEXUS_BASE_URL and config.NEXUS_API_KEY)


def _read_proof_file() -> dict[str, Any] | None:
    """Read and parse proof file. Returns None on any issue (never raises)."""
    proof_path = config.NEXUS_PROOF_PATH
    if not proof_path:
        return None
    try:
        with open(proof_path, "rb") as f:
            raw = f.read()
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        return {
            "proof_hash": hashlib.sha256(raw).hexdigest(),
            "recorded_at": data.get("recorded_at"),
        }
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


# #fnhoki: fields a connected agent may register. Anything else --
# above all a key or a response body -- is refused, never stored.
REGISTRATION_FIELDS = frozenset({
    "recorded_at", "endpoint_host", "host", "status_code", "http_status",
    "latency_ms", "response_sha256", "response_hash", "model",
    "served_model", "requested_model", "proof_sha256", "proof_hash",
    "proof_size_bytes",
})
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?"
    r"(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def validate_registration(body: Any) -> dict[str, Any]:
    """Validate one proof registration's shape. Returns the cleaned
    record; raises ValueError with a fixed code on any problem. The
    submitted values are never echoed in the error."""
    if not isinstance(body, dict):
        raise ValueError("invalid_proof_record")
    if set(body) - REGISTRATION_FIELDS:
        raise ValueError("unexpected_proof_field")
    recorded_at = body.get("recorded_at")
    if not isinstance(recorded_at, str) or not recorded_at:
        raise ValueError("invalid_recorded_at")
    try:
        parsed = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid_recorded_at")
    if parsed.tzinfo is None:
        raise ValueError("invalid_recorded_at")
    host = body.get("endpoint_host") or body.get("host") or ""
    if not isinstance(host, str) or not _HOST_RE.match(host.strip().lower()):
        raise ValueError("invalid_endpoint_host")
    status_code = body.get("status_code", body.get("http_status"))
    if (not isinstance(status_code, int) or isinstance(status_code, bool)
            or not 100 <= status_code <= 599):
        raise ValueError("invalid_status_code")
    latency = body.get("latency_ms")
    if (not isinstance(latency, int) or isinstance(latency, bool)
            or not 0 <= latency <= 600_000):
        raise ValueError("invalid_latency_ms")
    response_hash = (body.get("response_sha256")
                     or body.get("response_hash") or "")
    if not isinstance(response_hash, str) or not _HASH_RE.match(
            response_hash.strip().lower()):
        raise ValueError("invalid_response_sha256")
    proof_hash = body.get("proof_sha256") or body.get("proof_hash") or ""
    if not isinstance(proof_hash, str) or not _HASH_RE.match(
            proof_hash.strip().lower()):
        raise ValueError("invalid_proof_sha256")
    model = (body.get("served_model") or body.get("model")
             or body.get("requested_model") or "")
    if (not isinstance(model, str) or len(model.strip()) > 120
            or any(ord(c) < 0x20 for c in model)):
        raise ValueError("invalid_model")
    size = body.get("proof_size_bytes")
    if size is not None and (not isinstance(size, int)
                             or isinstance(size, bool)
                             or not 0 < size <= 10_000_000):
        raise ValueError("invalid_proof_size_bytes")
    return {
        "recorded_at": parsed.astimezone(timezone.utc).isoformat(),
        "endpoint_host": host.strip().lower(),
        "status_code": status_code,
        "latency_ms": latency,
        "response_sha256": response_hash.strip().lower(),
        "model": model.strip(),
        "proof_hash": proof_hash.strip().lower(),
        "proof_size_bytes": size,
    }


def nexus_status(tenant_id: str | None = None) -> dict[str, Any]:
    """Return Nexus configuration and proof status without secrets.

    #fnhoki: a registration stored for this tenant wins; otherwise the
    local proof file (demo Hub) is read exactly as before. The endpoint
    host and model are stored but never returned here."""
    registered = None
    if tenant_id:
        try:
            from app import storage as db
            registered = db.latest_nexus_proof(tenant_id)
        except Exception:  # noqa: BLE001 -- status must never 500
            registered = None
    proof = _read_proof_file()
    configured = _is_configured()
    if registered:
        return {
            "enabled": bool(config.NEXUS_ENABLED),
            "configured": configured,
            "proof_recorded": True,
            "proof_at": registered.get("recorded_at"),
            "proof_hash": registered.get("proof_hash"),
            "proof_source": "registered",
            "proof_source_agent": registered.get("source_agent_id"),
            "proof_registered_at": registered.get("registered_at"),
        }
    return {
        "enabled": bool(config.NEXUS_ENABLED),
        "configured": configured,
        "proof_recorded": bool(proof),
        "proof_at": proof.get("recorded_at") if proof else None,
        "proof_hash": proof.get("proof_hash") if proof else None,
        "proof_source": "file" if proof else None,
        "proof_source_agent": None,
        "proof_registered_at": None,
    }


def run_minimal_call(timeout: int = 15) -> dict[str, Any]:
    """Execute a minimal Nexus API call and return a proof record.

    Raises NexusNotConfigured if Nexus is not enabled/configured.
    Never raises on HTTP/network errors; captures them in the record instead.
    """
    if not _is_configured():
        raise NexusNotConfigured("Nexus is not configured (enabled + base_url + api_key)")

    method = config.NEXUS_CALL_METHOD.upper()
    url = config.NEXUS_BASE_URL.rstrip("/") + config.NEXUS_CALL_PATH
    start = datetime.now(timezone.utc)

    headers = {
        "Authorization": f"Bearer {config.NEXUS_API_KEY}",
        "Content-Type": "application/json",
    }
    is_chat = config.NEXUS_CALL_PATH.rstrip("/").endswith("/chat/completions")
    requested_model = (getattr(config, "NEXUS_MODEL", "") or "") if is_chat else ""
    body = None
    if method == "POST":
        if is_chat:
            # OpenAI-compatible minimal chat call (Fireworks Nexus):
            # a ping body is rejected by chat endpoints, so send the
            # smallest valid completion request instead.
            payload: dict[str, Any] = {
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 8,
            }
            if requested_model:
                payload["model"] = requested_model
            body = json.dumps(payload).encode("utf-8")
        else:
            body = json.dumps({"ping": True}).encode("utf-8")

    request = Request(url, data=body, headers=headers, method=method)

    try:
        with urlopen(request, timeout=timeout) as response:
            status_code = response.getcode()
            response_body = response.read()
    except HTTPError as e:
        status_code = e.code
        # Try to read error body if available
        try:
            response_body = e.read()
        except Exception:
            response_body = b""
    except (URLError, TimeoutError, OSError) as e:
        # Network-level failure: capture class name only (no sensitive details)
        end = datetime.now(timezone.utc)
        latency_ms = int((end - start).total_seconds() * 1000)
        return {
            "recorded_at": end.isoformat(),
            "endpoint_host": "",
            "method": method,
            "path": config.NEXUS_CALL_PATH,
            "status_code": None,
            "latency_ms": latency_ms,
            "response_sha256": hashlib.sha256(b"").hexdigest(),
            "ok": False,
            "error": type(e).__name__,
            "requested_model": requested_model or None,
            "served_model": None,
        }

    end = datetime.now(timezone.utc)
    latency_ms = int((end - start).total_seconds() * 1000)
    response_hash = hashlib.sha256(response_body).hexdigest()

    # Served model name only (never response text): chat providers
    # report the model that actually answered, e.g. an auto-router
    # resolving to a concrete model.
    served_model = None
    try:
        parsed = json.loads(response_body.decode("utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("model"), str):
            served_model = parsed["model"].strip()[:120] or None
    except (ValueError, UnicodeDecodeError):
        served_model = None

    # Host only for the record: no scheme, port or userinfo.
    host = urlparse(url).hostname or ""

    return {
        "recorded_at": end.isoformat(),
        "endpoint_host": host,
        "method": method,
        "path": config.NEXUS_CALL_PATH,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "response_sha256": response_hash,
        "ok": 200 <= status_code < 300 if status_code else False,
        "requested_model": requested_model or None,
        "served_model": served_model,
    }


def write_proof(record: dict[str, Any], path: str | None = None) -> str:
    """Persist a proof record as JSON to the given path or config default."""
    target = path or config.NEXUS_PROOF_PATH
    if not target:
        raise NexusNotConfigured("No proof path specified (pass path or set NEXUS_PROOF_PATH)")

    target_dir = os.path.dirname(target)
    if target_dir:
        os.makedirs(target_dir, exist_ok=True)

    with open(target, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, sort_keys=True)
    return target


def proof_checklist() -> list[str]:
    """Return human-readable steps for completing Nexus proof after coupon arrival."""
    return [
        "Register Nexus with the owner email (coupon via secure channel, never in posts/repos)",
        "Set env AI_FLEET_NEXUS_ENABLED=1, AI_FLEET_NEXUS_BASE_URL, AI_FLEET_NEXUS_API_KEY (from vault), AI_FLEET_NEXUS_PROOF_PATH (outside git)",
        "Run scripts/nexus_proof.py for one minimal call; it writes the proof log",
        "Keep screenshots (registration, successful call, usage page) + proof log as Nexus usage evidence",
        "Audit page Nexus section then shows proof_recorded",
    ]


def proof_plan() -> dict:
    """Checklist + evidence list for the proof run (mirrors
    docs/buildathon-nexus-proof.md). Kept for callers that want the
    plan without touching config."""
    return {
        "enabled": bool(config.NEXUS_ENABLED),
        "registration_email": "owner's own email (same as the "
                              "Buildathon registration)",
        "steps": proof_checklist(),
        "evidence": [
            "nexus-registration screenshot",
            "nexus-minimal-call screenshot",
            "nexus proof log JSON (scripts/nexus_proof.py output, no keys)",
        ],
    }
