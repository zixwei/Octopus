"""Agent Card verification (T13).

Detached JWS (RFC 7797, b64:false) over the canonical JSON of the card.
Canonical JSON = json.dumps(card_without_signature, sort_keys=True,
separators=(",", ":")).encode("utf-8").
"""
import json
from datetime import datetime, timezone

from app import jws

ALLOWED_ALGS = ["ES256", "EdDSA"]


def canonical_json(card: dict) -> bytes:
    """Canonical JSON bytes of a card WITHOUT the signature field."""
    return json.dumps(card, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _parse_iso(value):
    """Parse an ISO-8601 timestamp (accepting a trailing 'Z'). None on bad input."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        text = str(value)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def verify_card(card: dict, signature, get_key):
    """Verify a card against the trust store.

    card: the card WITHOUT the signature field (canonical-JSON input).
    signature: detached JWS string, or None for an unsigned card.
    get_key(kid): callable returning the trust-store key dict (or None).

    Returns ("VERIFIED", None) / ("UNVERIFIED", "unsigned") /
    ("INVALID", <reason>).
    """
    # 1. Unsigned card: never auto-trust.
    if signature is None or signature == "":
        return ("UNVERIFIED", "unsigned")

    # 2. Parse the detached JWS; the payload segment must be empty.
    try:
        header, _payload, _sig = jws.parse_compact(signature, allow_empty_payload=True)
    except ValueError:
        return ("INVALID", "malformed_jws")
    if not isinstance(header, dict):
        return ("INVALID", "malformed_jws")
    parts = signature.strip().split(".")
    if len(parts) != 3 or parts[1] != "":
        return ("INVALID", "malformed_jws")

    # 3. Alg allowlist.
    alg = header.get("alg")
    if alg not in ALLOWED_ALGS:
        return ("INVALID", "disallowed_alg")

    # 4. Must be a detached JWS (b64:false, crit:["b64"]).
    if header.get("b64") is not False or header.get("crit") != ["b64"]:
        return ("INVALID", "not_detached")

    # 5. kid must be present.
    kid = header.get("kid")
    if not kid:
        return ("INVALID", "missing_kid")

    # 6. Look the kid up in the trust store.
    key = get_key(kid) if get_key is not None else None
    if key is None:
        return ("INVALID", "unknown_kid")

    # 7. Revoked, or outside its validity window (expired / not yet valid).
    if key.get("status") == "REVOKED":
        return ("INVALID", "revoked_kid")
    now = datetime.now(timezone.utc)
    valid_from = _parse_iso(key.get("valid_from"))
    valid_until = _parse_iso(key.get("valid_until"))
    if valid_from is not None and now < valid_from:
        return ("INVALID", "key_expired")
    if valid_until is not None and now > valid_until:
        return ("INVALID", "key_expired")

    # 8. The header alg must equal the key's registered alg.
    if alg != key.get("alg"):
        return ("INVALID", "alg_mismatch")

    # 9. Kid binding: stored tenant_id AND agent_id must equal the
    # card's tenant_id AND agent_id.
    if key.get("tenant_id") != card.get("tenant_id") or \
            key.get("agent_id") != card.get("agent_id"):
        return ("INVALID", "identity_mismatch")

    # 10. Verify the detached signature over the canonical JSON bytes.
    try:
        public_key = jws.public_key_from_jwk(key["public_key_jwk"])
        jws.verify_detached(
            signature, canonical_json(card), public_key, ALLOWED_ALGS
        )
    except ValueError:
        return ("INVALID", "bad_signature")

    # 11. All checks passed.
    return ("VERIFIED", None)
