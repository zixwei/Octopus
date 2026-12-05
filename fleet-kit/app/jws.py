"""JWS compact serialization / JWK helpers (T12; T13 reuses it).

Only ``cryptography`` is used, never PyJWT.
The supported algorithm allowlist is ["ES256", "EdDSA"].
Includes the RFC 7797 detached form, for T13.
"""
from __future__ import annotations

import base64
import binascii
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)

ALLOWED_ALGS = ["ES256", "EdDSA"]


def b64url_encode(data: bytes) -> str:
    """Standard base64url encoding, no padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(s: str) -> bytes:
    """Base64url decode, padding restored automatically; raises ValueError on bad input."""
    if not isinstance(s, str):
        raise ValueError("b64url input must be str")
    s = s.strip()
    if not s:
        raise ValueError("empty b64url input")
    # Reject standard-base64-only characters, so non-base64url input is
    # never silently accepted.
    if "+" in s or "/" in s:
        raise ValueError("invalid base64url characters")
    padding = "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s + padding)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64url") from exc


def _json_b64(obj: dict) -> str:
    return b64url_encode(
        json.dumps(obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def parse_compact(jws: str, allow_empty_payload: bool = False) -> tuple[dict, bytes, bytes]:
    """Parse a JWS compact form, returning (header_dict, payload_bytes, signature_bytes).

    Must be exactly 3 segments; the header must be a JSON dict; all three
    segments must base64url-decode. Any format problem raises ValueError.
    allow_empty_payload is for RFC 7797 detached JWS, whose payload
    segment is empty (header..signature)."""
    if not isinstance(jws, str):
        raise ValueError("jws must be str")
    parts = jws.strip().split(".")
    if len(parts) != 3:
        raise ValueError("jws must have exactly 3 segments")
    header_b64, payload_b64, signature_b64 = parts
    if not header_b64 or (not payload_b64 and not allow_empty_payload):
        raise ValueError("jws header/payload segment must not be empty")
    try:
        header_raw = b64url_decode(header_b64)
        header = json.loads(header_raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("invalid jws header") from exc
    if not isinstance(header, dict):
        raise ValueError("jws header must be a JSON object")
    payload = b64url_decode(payload_b64) if payload_b64 else b""
    # The signature segment may be empty (an alg-none input is rejected at
    # the verify stage for disallowed_alg; parse must still succeed so the
    # route returns 401 in order instead of crashing). An empty signature
    # fails verification on the normal path.
    signature = b64url_decode(signature_b64) if signature_b64 else b""
    return header, payload, signature


def public_key_from_jwk(jwk: dict):
    """Build a public key from a JWK dict. ES256 / EdDSA; anything else raises ValueError."""
    if not isinstance(jwk, dict):
        raise ValueError("jwk must be a dict")
    kty = jwk.get("kty")
    crv = jwk.get("crv")
    if kty == "EC" and crv == "P-256":
        try:
            x = int.from_bytes(b64url_decode(jwk["x"]), "big")
            y = int.from_bytes(b64url_decode(jwk["y"]), "big")
        except (KeyError, ValueError) as exc:
            raise ValueError("invalid EC JWK") from exc
        return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    if kty == "OKP" and crv == "Ed25519":
        try:
            raw = b64url_decode(jwk["x"])
        except (KeyError, ValueError) as exc:
            raise ValueError("invalid OKP JWK") from exc
        return ed25519.Ed25519PublicKey.from_public_bytes(raw)
    raise ValueError(f"unsupported JWK kty/crv: {kty}/{crv}")


def private_key_from_jwk(jwk: dict):
    """Build a private key from a JWK dict (with d), for tests and T13 signing."""
    if not isinstance(jwk, dict):
        raise ValueError("jwk must be a dict")
    kty = jwk.get("kty")
    crv = jwk.get("crv")
    if kty == "EC" and crv == "P-256":
        try:
            d = int.from_bytes(b64url_decode(jwk["d"]), "big")
            x = int.from_bytes(b64url_decode(jwk["x"]), "big")
            y = int.from_bytes(b64url_decode(jwk["y"]), "big")
        except (KeyError, ValueError) as exc:
            raise ValueError("invalid EC JWK") from exc
        public_numbers = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1())
        return ec.EllipticCurvePrivateNumbers(d, public_numbers).private_key()
    if kty == "OKP" and crv == "Ed25519":
        try:
            raw = b64url_decode(jwk["d"])
        except (KeyError, ValueError) as exc:
            raise ValueError("invalid OKP JWK") from exc
        return ed25519.Ed25519PrivateKey.from_private_bytes(raw)
    raise ValueError(f"unsupported JWK kty/crv: {kty}/{crv}")


def jwk_from_public_key(key) -> dict:
    """Public key -> JWK dict (tests use this to build trust-store entries)."""
    if isinstance(key, ec.EllipticCurvePublicKey):
        numbers = key.public_numbers()
        x = numbers.x.to_bytes(32, "big")
        y = numbers.y.to_bytes(32, "big")
        return {
            "kty": "EC",
            "crv": "P-256",
            "x": b64url_encode(x),
            "y": b64url_encode(y),
        }
    if isinstance(key, ed25519.Ed25519PublicKey):
        return {
            "kty": "OKP",
            "crv": "Ed25519",
            "x": b64url_encode(key.public_bytes_raw()),
        }
    raise ValueError(f"unsupported public key type: {type(key)!r}")


def _sign(signing_input: bytes, private_key) -> bytes:
    if isinstance(private_key, ec.EllipticCurvePrivateKey):
        der = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")
    if isinstance(private_key, ed25519.Ed25519PrivateKey):
        return private_key.sign(signing_input)
    raise ValueError(f"unsupported private key type: {type(private_key)!r}")


def _verify(signing_input: bytes, signature: bytes, public_key) -> None:
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        if len(signature) != 64:
            raise ValueError("invalid ES256 signature length")
        r = int.from_bytes(signature[:32], "big")
        s = int.from_bytes(signature[32:], "big")
        der = encode_dss_signature(r, s)
        try:
            public_key.verify(signature=der, data=signing_input,
                              signature_algorithm=ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise ValueError("bad signature") from exc
        return
    if isinstance(public_key, ed25519.Ed25519PublicKey):
        try:
            public_key.verify(signature, signing_input)
        except InvalidSignature as exc:
            raise ValueError("bad signature") from exc
        return
    raise ValueError(f"unsupported public key type: {type(public_key)!r}")


def sign_compact(header: dict, payload: bytes, private_key) -> str:
    """Sign and return a JWS compact string. The header must contain alg and kid."""
    if not isinstance(header, dict) or "alg" not in header or "kid" not in header:
        raise ValueError("header must be a dict containing alg and kid")
    if not isinstance(payload, (bytes, bytearray)):
        raise ValueError("payload must be bytes")
    header_b64 = _json_b64(header)
    payload_b64 = b64url_encode(bytes(payload))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = _sign(signing_input, private_key)
    return f"{header_b64}.{payload_b64}.{b64url_encode(signature)}"


def verify_compact(jws: str, public_key, allowed_algs: list) -> tuple[dict, bytes]:
    """Verify a JWS compact string. A disallowed alg, a bad signature, or a
    malformed form all raise ValueError. Returns (header_dict, payload_bytes)."""
    header, payload, signature = parse_compact(jws)
    alg = header.get("alg")
    if alg not in allowed_algs:
        raise ValueError("disallowed_alg")
    if not signature:
        raise ValueError("missing signature")
    parts = jws.strip().split(".")
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    _verify(signing_input, signature, public_key)
    return header, payload


def verify_detached(jws: str, payload: bytes, public_key, allowed_algs: list) -> dict:
    """Verify an RFC 7797 detached JWS (empty payload segment, b64:false).

    The signing input is b64url(header) + "." + the RAW payload bytes.
    Returns the header dict. Raises ValueError on any failure."""
    header, _payload, signature = parse_compact(jws, allow_empty_payload=True)
    alg = header.get("alg")
    if alg not in allowed_algs:
        raise ValueError("disallowed_alg")
    if header.get("b64") is not False or header.get("crit") != ["b64"]:
        raise ValueError("detached JWS header must include b64:false and crit:[b64]")
    if not signature:
        raise ValueError("missing signature")
    parts = jws.strip().split(".")
    if parts[1] != "":
        raise ValueError("detached JWS payload segment must be empty")
    signing_input = parts[0].encode("ascii") + b"." + bytes(payload)
    _verify(signing_input, signature, public_key)
    return header


def sign_detached(header: dict, payload: bytes, private_key) -> str:
    """RFC 7797 detached JWS (for T13).

    The payload segment is empty; the header must include "b64": False and
    "crit": ["b64"]; the signing input is still b64url(header) + "." + the
    RAW payload bytes (not base64url-encoded)."""
    if not isinstance(header, dict) or "alg" not in header or "kid" not in header:
        raise ValueError("header must be a dict containing alg and kid")
    if header.get("b64") is not False or header.get("crit") != ["b64"]:
        raise ValueError('detached JWS header must include "b64": False and "crit": ["b64"]')
    if not isinstance(payload, (bytes, bytearray)):
        raise ValueError("payload must be bytes")
    header_b64 = _json_b64(header)
    signing_input = header_b64.encode("ascii") + b"." + bytes(payload)
    signature = _sign(signing_input, private_key)
    return f"{header_b64}..{b64url_encode(signature)}"
