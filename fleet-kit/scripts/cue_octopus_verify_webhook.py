#!/usr/bin/env python3
"""Fail-closed verifier for the Cue Octopus webhook Trigger wrapper.

Input: one JSON wrapper on stdin: {"request":{"headers":...},"body":"..."}.
Output: only a fixed JSON result; no request data or secrets are emitted.
No network calls are performed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import sys
import time

SECRET_PATH = "/home/ubuntu/.config/cue-octopus/webhook-secret"
MAX_INPUT_BYTES = 1_048_576
MAX_BODY_BYTES = 65_536
MAX_SECRET_BYTES = 512
MAX_CLOCK_SKEW_SECONDS = 300
TIMESTAMP_RE = re.compile(r"^[0-9]{1,12}$")
SIGNATURE_RE = re.compile(r"^sha256=[0-9a-f]{64}$")


class VerificationError(Exception):
    def __init__(self, reason: str):
        self.reason = reason


def _read_secret(path: str) -> bytes:
    if os.name != "posix":
        raise VerificationError("secret_unavailable")
    nonblocking = getattr(os, "O_NONBLOCK", None)
    if nonblocking is None:
        raise VerificationError("secret_unavailable")
    flags = (os.O_RDONLY | nonblocking | getattr(os, "O_CLOEXEC", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise VerificationError("secret_unavailable") from exc
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid()):
            raise VerificationError("secret_permissions")
        data = os.read(fd, MAX_SECRET_BYTES + 1)
        if not data or len(data) > MAX_SECRET_BYTES:
            raise VerificationError("secret_unavailable")
        try:
            data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise VerificationError("secret_unavailable") from exc
        return data
    finally:
        os.close(fd)


def _header_value(headers: object, wanted: tuple[str, ...]) -> str:
    if not isinstance(headers, dict):
        raise VerificationError("invalid_headers")
    wanted_lower = {name.lower() for name in wanted}
    matches = []
    for name, value in headers.items():
        if isinstance(name, str) and name.lower() in wanted_lower:
            matches.append(value)
    if len(matches) != 1:
        raise VerificationError("missing_or_duplicate_header")
    value = matches[0]
    if isinstance(value, list):
        if len(value) != 1:
            raise VerificationError("invalid_header_value")
        value = value[0]
    if not isinstance(value, str) or not value:
        raise VerificationError("invalid_header_value")
    return value


def verify_wrapper(wrapper: object, *, secret_path: str = SECRET_PATH,
                   now: float | None = None) -> tuple[bool, str | None]:
    try:
        if not isinstance(wrapper, dict):
            raise VerificationError("invalid_input")
        request = wrapper.get("request")
        if not isinstance(request, dict):
            raise VerificationError("invalid_input")
        body = wrapper.get("body")
        if not isinstance(body, str):
            raise VerificationError("invalid_body")
        body_bytes = body.encode("utf-8", errors="strict")
        if len(body_bytes) > MAX_BODY_BYTES:
            raise VerificationError("body_too_large")
        headers = request.get("headers")
        timestamp = _header_value(
            headers, ("X-Octopus-Timestamp", "X-Request-ID"))
        signature = _header_value(
            headers, ("X-Octopus-Signature", "Idempotency-Key"))
        if not TIMESTAMP_RE.fullmatch(timestamp):
            raise VerificationError("invalid_timestamp")
        if not SIGNATURE_RE.fullmatch(signature):
            raise VerificationError("invalid_signature_format")
        timestamp_value = int(timestamp, 10)
        current_time = time.time() if now is None else now
        if abs(current_time - timestamp_value) > MAX_CLOCK_SKEW_SECONDS:
            raise VerificationError("stale_timestamp")
        secret = _read_secret(secret_path)
        expected = "sha256=" + hmac.new(
            secret, timestamp.encode("ascii") + b"." + body_bytes,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise VerificationError("bad_signature")
        return True, None
    except VerificationError as exc:
        return False, exc.reason
    except (UnicodeEncodeError, TypeError, ValueError, OverflowError):
        return False, "invalid_input"
    except Exception:
        return False, "verification_error"


def main() -> int:
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if not raw or len(raw) > MAX_INPUT_BYTES:
            result = {"ok": False, "reason": "invalid_input"}
        else:
            try:
                wrapper = json.loads(raw.decode("utf-8", errors="strict"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                wrapper = None
            ok, reason = verify_wrapper(wrapper)
            result = {"ok": True} if ok else {"ok": False, "reason": reason}
    except Exception:
        result = {"ok": False, "reason": "invalid_input"}
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    return 0 if result.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
