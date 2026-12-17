"""Offline variant matrix for Cue's deployed Octopus webhook verifier.

Run from the repository root:
    python -m pytest -q fleet-kit/tests/test_cue_octopus_verify_webhook.py

Every test key is generated in a temporary directory. No production secret,
Hub connection, Trigger, task, or ACK is used by this suite.
"""
from __future__ import annotations

import hashlib
import hmac
import importlib.util
import io
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "cue_octopus_verify_webhook.py"
SPEC = importlib.util.spec_from_file_location("cue_octopus_verify_webhook", SCRIPT)
assert SPEC and SPEC.loader
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)
NOW = 1_700_000_000


def _signed_headers(secret: bytes, body: str, timestamp: str, *, aliases: bool = False):
    digest = hmac.new(
        secret,
        timestamp.encode("ascii") + b"." + body.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if aliases:
        return {"X-Request-ID": timestamp, "Idempotency-Key": f"sha256={digest}"}
    return {
        "X-Octopus-Timestamp": timestamp,
        "X-Octopus-Signature": f"sha256={digest}",
    }


def _verify(headers, body, secret_path, *, now=NOW):
    return verifier.verify_wrapper(
        {"request": {"headers": headers}, "body": body},
        secret_path=str(secret_path),
        now=now,
    )


def _verify_with_timeout(headers, body, secret_path, *, timeout=3.0):
    wrapper = json.dumps({"request": {"headers": headers}, "body": body})
    code = (
        "import importlib.util,json,sys\n"
        "spec=importlib.util.spec_from_file_location('verifier',sys.argv[1])\n"
        "module=importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "print(json.dumps(module.verify_wrapper(json.loads(sys.argv[3]),"
        "secret_path=sys.argv[2],now=1700000000)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(SCRIPT), str(secret_path), wrapper],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _write_secret(path: Path, value: bytes, mode: int = 0o600) -> Path:
    path.write_bytes(value)
    path.chmod(mode)
    return path


def _random_secret() -> bytes:
    return os.urandom(32).hex().encode("ascii")


@pytest.fixture
def temp_secret(tmp_path):
    return _write_secret(tmp_path / "webhook-secret", _random_secret())


@pytest.mark.parametrize("style", ["canonical", "aliases", "mixed", "lowercase"])
def test_supported_header_normalization_variants(style, temp_secret):
    body = '{"type":"octopus.wake","agent_id":"cue"}'
    canonical = _signed_headers(temp_secret.read_bytes(), body, str(NOW))
    alias = _signed_headers(temp_secret.read_bytes(), body, str(NOW), aliases=True)
    if style == "canonical":
        headers = canonical
    elif style == "aliases":
        headers = alias
    elif style == "mixed":
        headers = {
            "X-Octopus-Timestamp": canonical["X-Octopus-Timestamp"],
            "Idempotency-Key": canonical["X-Octopus-Signature"],
        }
    else:
        headers = {key.lower(): value for key, value in canonical.items()}
    assert _verify(headers, body, temp_secret) == (True, None)


@pytest.mark.parametrize(
    "headers,reason",
    [
        ({}, "missing_or_duplicate_header"),
        ({"X-Octopus-Timestamp": str(NOW)}, "missing_or_duplicate_header"),
        ({"X-Octopus-Signature": "sha256=" + "0" * 64}, "missing_or_duplicate_header"),
        (
            {
                "X-Octopus-Timestamp": str(NOW),
                "x-octopus-timestamp": str(NOW),
                "X-Octopus-Signature": "sha256=" + "0" * 64,
            },
            "missing_or_duplicate_header",
        ),
        (
            {
                "X-Octopus-Timestamp": str(NOW),
                "X-Request-ID": str(NOW),
                "X-Octopus-Signature": "sha256=" + "0" * 64,
            },
            "missing_or_duplicate_header",
        ),
        (
            {
                "X-Octopus-Timestamp": str(NOW),
                "X-Octopus-Signature": "sha256=" + "0" * 64,
                "Idempotency-Key": "sha256=" + "0" * 64,
            },
            "missing_or_duplicate_header",
        ),
    ],
)
def test_missing_and_duplicate_header_variants(headers, reason, temp_secret):
    ok, actual = _verify(headers, "{}", temp_secret)
    assert (ok, actual) == (False, reason)


def test_one_element_header_arrays_are_accepted(temp_secret):
    body = "{}"
    headers = _signed_headers(temp_secret.read_bytes(), body, str(NOW))
    headers = {key: [value] for key, value in headers.items()}
    assert _verify(headers, body, temp_secret) == (True, None)


@pytest.mark.parametrize(
    "value",
    [[], [str(NOW), "duplicate"], 1, None, {"unexpected": "shape"}],
)
def test_ambiguous_or_non_string_header_values_reject(value, temp_secret):
    headers = {
        "X-Octopus-Timestamp": value,
        "X-Octopus-Signature": "sha256=" + "0" * 64,
    }
    assert _verify(headers, "{}", temp_secret) == (False, "invalid_header_value")


@pytest.mark.parametrize("delta", [-300, 300])
def test_clock_skew_boundary_is_inclusive(delta, temp_secret):
    body = "{}"
    timestamp = str(NOW + delta)
    headers = _signed_headers(temp_secret.read_bytes(), body, timestamp)
    assert _verify(headers, body, temp_secret) == (True, None)


@pytest.mark.parametrize("delta", [-301, 301])
def test_timestamp_outside_clock_skew_rejects(delta, temp_secret):
    body = "{}"
    timestamp = str(NOW + delta)
    headers = _signed_headers(temp_secret.read_bytes(), body, timestamp)
    assert _verify(headers, body, temp_secret) == (False, "stale_timestamp")


@pytest.mark.parametrize(
    "timestamp,reason",
    [
        ("", "invalid_header_value"),
        ("12a3", "invalid_timestamp"),
        ("-5", "invalid_timestamp"),
        ("+1700000000", "invalid_timestamp"),
        (" 1700000000", "invalid_timestamp"),
        ("1700000000 ", "invalid_timestamp"),
        ("1.5", "invalid_timestamp"),
        ("1e9", "invalid_timestamp"),
        ("1" * 13, "invalid_timestamp"),
    ],
)
def test_malformed_timestamp_variants_reject(timestamp, reason, temp_secret):
    headers = {"X-Octopus-Timestamp": timestamp, "X-Octopus-Signature": "sha256=" + "0" * 64}
    assert _verify(headers, "{}", temp_secret) == (False, reason)


@pytest.mark.parametrize(
    "signature,reason",
    [
        ("", "invalid_header_value"),
        ("SHA256=" + "0" * 64, "invalid_signature_format"),
        ("sha256=" + "A" * 64, "invalid_signature_format"),
        ("sha256=abcd", "invalid_signature_format"),
        ("sha256=" + "0" * 63, "invalid_signature_format"),
    ],
)
def test_malformed_signature_variants_reject(signature, reason, temp_secret):
    headers = {"X-Octopus-Timestamp": str(NOW), "X-Octopus-Signature": signature}
    assert _verify(headers, "{}", temp_secret) == (False, reason)


def test_wrong_signature_secret_and_tampered_body_reject(temp_secret):
    body = '{"type":"octopus.wake","task_id":"marker"}'
    headers = _signed_headers(temp_secret.read_bytes(), body, str(NOW))
    bad = dict(headers)
    bad["X-Octopus-Signature"] = "sha256=" + "0" * 64
    assert _verify(bad, body, temp_secret) == (False, "bad_signature")
    other_secret = _random_secret()
    assert _verify(_signed_headers(other_secret, body, str(NOW)), body, temp_secret) == (False, "bad_signature")
    assert _verify(headers, body + " ", temp_secret) == (False, "bad_signature")


def test_secret_bytes_are_used_exactly_including_trailing_newline(tmp_path):
    body = "{}"
    secret_with_newline = _random_secret() + b"\n"
    path = _write_secret(tmp_path / "secret", secret_with_newline)
    headers = _signed_headers(secret_with_newline, body, str(NOW))
    assert _verify(headers, body, path) == (True, None)
    stripped_secret_headers = _signed_headers(secret_with_newline[:-1], body, str(NOW))
    assert _verify(stripped_secret_headers, body, path) == (False, "bad_signature")


@pytest.mark.parametrize("mode", [0o644, 0o400, 0o620])
def test_secret_permissions_must_be_exactly_0600(tmp_path, mode):
    path = _write_secret(tmp_path / "secret", os.urandom(32), mode)
    assert _verify({}, "{}", path) == (False, "missing_or_duplicate_header")
    body = "{}"
    headers = _signed_headers(path.read_bytes(), body, str(NOW))
    assert _verify(headers, body, path) == (False, "secret_permissions")


def test_symlink_secret_fails_closed(tmp_path):
    target = _write_secret(tmp_path / "target", os.urandom(32))
    link = tmp_path / "secret-link"
    link.symlink_to(target)
    body = "{}"
    headers = _signed_headers(target.read_bytes(), body, str(NOW))
    assert _verify(headers, body, link) == (False, "secret_unavailable")


@pytest.mark.parametrize(
    "kind,reason",
    [
        ("missing", "secret_unavailable"),
        ("empty", "secret_unavailable"),
        ("directory", "secret_permissions"),
        ("too_large", "secret_unavailable"),
        ("invalid_utf8", "secret_unavailable"),
    ],
)
def test_unavailable_secret_shapes_fail_closed(tmp_path, kind, reason):
    path = tmp_path / "secret"
    if kind == "missing":
        pass
    elif kind == "empty":
        _write_secret(path, b"")
    elif kind == "directory":
        path.mkdir()
    elif kind == "too_large":
        _write_secret(path, b"x" * 513)
    else:
        _write_secret(path, b"\xff")
    body = "{}"
    headers = {"X-Octopus-Timestamp": str(NOW), "X-Octopus-Signature": "sha256=" + "0" * 64}
    assert _verify(headers, body, path) == (False, reason)


def test_fifo_secret_is_rejected_without_blocking(tmp_path):
    if os.name != "posix" or not hasattr(os, "mkfifo"):
        pytest.skip("POSIX FIFO required")
    path = tmp_path / "secret-fifo"
    os.mkfifo(path)
    headers = {
        "X-Octopus-Timestamp": str(NOW),
        "X-Octopus-Signature": "sha256=" + "0" * 64,
    }
    assert _verify_with_timeout(headers, "{}", path) == [False, "secret_permissions"]


def test_character_device_secret_is_rejected_without_blocking():
    path = Path("/dev/null")
    if os.name != "posix" or not path.exists() or not stat.S_ISCHR(path.stat().st_mode):
        pytest.skip("character device required")
    headers = {
        "X-Octopus-Timestamp": str(NOW),
        "X-Octopus-Signature": "sha256=" + "0" * 64,
    }
    assert _verify_with_timeout(headers, "{}", path) == [False, "secret_permissions"]


@pytest.mark.parametrize(
    "wrapper,reason",
    [
        (None, "invalid_input"),
        ([], "invalid_input"),
        ({"body": "{}"}, "invalid_input"),
        ({"request": [], "body": "{}"}, "invalid_input"),
        ({"request": {"headers": []}, "body": "{}"}, "invalid_headers"),
        ({"request": {"headers": {}}, "body": 12}, "invalid_body"),
    ],
)
def test_malformed_wrapper_shapes_reject(wrapper, reason, temp_secret):
    assert verifier.verify_wrapper(wrapper, secret_path=str(temp_secret), now=NOW) == (False, reason)


def test_oversized_body_rejects_before_secret_read(tmp_path):
    missing_secret = tmp_path / "missing"
    body = "x" * (verifier.MAX_BODY_BYTES + 1)
    headers = {"X-Octopus-Timestamp": str(NOW), "X-Octopus-Signature": "sha256=" + "0" * 64}
    assert _verify(headers, body, missing_secret) == (False, "body_too_large")


def test_verify_wrapper_does_not_open_network_sockets(temp_secret, monkeypatch):
    body = "{}"
    headers = _signed_headers(temp_secret.read_bytes(), body, str(NOW))
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    assert _verify(headers, body, temp_secret) == (True, None)


def test_cli_fails_closed_without_leaking_wrapper_values():
    marker = "DO_NOT_ECHO_" + os.urandom(8).hex()
    raw = json.dumps({"request": {"headers": {}}, "body": marker}).encode("utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPT)], input=raw, capture_output=True, timeout=5)
    assert proc.returncode == 1
    assert proc.stdout == b'{"ok":false,"reason":"missing_or_duplicate_header"}\n'
    assert proc.stderr == b""
    assert marker.encode("ascii") not in proc.stdout


def test_cli_rejects_malformed_and_oversized_input():
    malformed = subprocess.run([sys.executable, str(SCRIPT)], input=b"not-json", capture_output=True, timeout=5)
    assert malformed.returncode == 1
    assert malformed.stdout == b'{"ok":false,"reason":"invalid_input"}\n'
    oversized = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=b"x" * (verifier.MAX_INPUT_BYTES + 1),
        capture_output=True,
        timeout=5,
    )
    assert oversized.returncode == 1
    assert oversized.stdout == b'{"ok":false,"reason":"invalid_input"}\n'


def test_verifier_source_is_network_free_and_private():
    source = SCRIPT.read_text(encoding="utf-8")
    for forbidden in ("import socket", "urllib", "requests", "http.client", "ftplib", "smtplib"):
        assert forbidden not in source
    assert verifier.SECRET_PATH == "/home/ubuntu/.config/cue-octopus/webhook-secret"
    assert stat.S_IMODE(SCRIPT.stat().st_mode) & 0o022 == 0
