"""A2A v1.0.1 TaskPushNotificationConfig push auth and accept/reject decision.

Design points (frozen spec):
- Push auth is per-task config auth, not X-API-Key auth. This module only
  parses the Authorization header and compares it against the push config
  registered for the task, in constant time.
- A Bearer credential is the raw token string; a Basic credential is the
  base64-decoded "user:password" string.
- No JWS is required: a valid native A2A push must NOT be rejected for
  lacking JWS. Neither this module nor the route checks for a JWS.
- Raw credentials are stored only as app.identity.keyhash.hash_key()
  hashes; comparison goes through keyhash.find (constant-time, scheme
  aware, normalized), and raw credentials are never logged or stored.
"""
import base64
import binascii

from app.identity import keyhash

# (accepted, http_status, reason); reason None means accepted.
ACCEPTED = (True, 202, None)
MISSING_CREDENTIALS = (False, 401, "missing_credentials")
WRONG_CREDENTIALS = (False, 401, "wrong_credentials")
SCHEME_MISMATCH = (False, 401, "scheme_mismatch")


def parse_authorization_header(authorization):
    """Parse an Authorization header, returning (scheme, credential) or
    (None, None).

    - "Bearer <token>" -> ("Bearer", "<token>")
    - "Basic <base64>" -> ("Basic", "<user:password>") (base64-decoded)
    - Missing, malformed, undecodable Basic, or decoded form without ":"
      all return (None, None).
    """
    if not authorization:
        return None, None
    parts = authorization.split(None, 1)
    if len(parts) != 2:
        return None, None
    scheme, value = parts[0], parts[1].strip()
    if not value:
        return None, None
    if scheme.lower() == "bearer":
        return "Bearer", value
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            return None, None
        if ":" not in decoded:
            return None, None
        return "Basic", decoded
    return None, None


def credential_matches(presented, credential_hash):
    """Constant-time check: does the presented credential match the stored hash?"""
    if presented is None or credential_hash is None:
        return False
    presented_hashes = keyhash.presented_hashes(presented)
    return keyhash.find(presented_hashes, [(credential_hash, True)]) is True


def decide_push(authorization, push_config):
    """Decide whether one push is accepted.

    authorization: the raw Authorization header string (may be None).
    push_config: storage.get_push_config(task_id) result; must carry
    auth_scheme and credential_hash. None means no config is registered
    (main.py turns that into a 400 before calling; this returns 400 too,
    so direct callers are equally safe).

    Returns (accepted, http_status, reason).
    """
    if push_config is None:
        return False, 400, "unregistered_push_config"
    if not authorization:
        return MISSING_CREDENTIALS
    scheme, credential = parse_authorization_header(authorization)
    if scheme is None or credential is None:
        return MISSING_CREDENTIALS
    if scheme != push_config["auth_scheme"]:
        return SCHEME_MISMATCH
    if not credential_matches(credential, push_config["credential_hash"]):
        return WRONG_CREDENTIALS
    return ACCEPTED
