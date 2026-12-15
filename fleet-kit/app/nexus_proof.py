"""Nexus proof integration (Buildathon #b9f7g0 attempt 4).

IMPORTANT: The Nexus API key is expected to be provided via environment variable
(AI_FLEET_NEXUS_API_KEY) or vault injection at runtime. This module NEVER persists,
logs, or returns the key. It is only used transiently in outbound requests.
"""

from __future__ import annotations

import hashlib
import json
import os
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


def nexus_status() -> dict[str, Any]:
    """Return Nexus configuration and proof status without secrets."""
    proof = _read_proof_file()
    configured = _is_configured()
    return {
        "enabled": bool(config.NEXUS_ENABLED),
        "configured": configured,
        "proof_recorded": bool(proof),
        "proof_at": proof.get("recorded_at") if proof else None,
        "proof_hash": proof.get("proof_hash") if proof else None,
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
