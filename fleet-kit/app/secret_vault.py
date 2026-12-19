"""Secret vault: owner-managed secrets, per-agent grants (docs/secret-vault.md).

The owner (tenant key) writes a secret once; only agents the owner
explicitly granted may read it back, with their own agent credential.
The tenant key itself can never read a sensitive value back --
management endpoints return names, timestamps and grants, and the
detail endpoint additionally echoes only allowlisted non-sensitive
fields of a structured (JSON object) value (host, username, port,
...), never a password/token/unknown field (#r9bsit). Updating a
structured value with keep_sensitive_fields carries the stored
sensitive fields over when the form leaves them blank, so changing
the account does not mean re-typing the password.

Encryption: AES-256-GCM (cryptography library), a fresh 96-bit random
nonce per write, and the tenant id + secret name as additional
authenticated data, so a ciphertext row copied to another tenant or
name does not decrypt. Only nonce + ciphertext + a master-key
fingerprint (key_id, a truncated SHA-256 of the key -- not the key)
are stored. Plaintext never reaches the database, the audit log, or
any log line; error details are fixed codes that never echo input.

Master key (32 bytes, base64url), first match wins:
  1. AI_FLEET_SECRET_MASTER_KEY (environment; the deployment owns it)
  2. AI_FLEET_SECRET_MASTER_KEY_FILE (path to a key file)
  3. secret-master.key next to the Hub database file -- generated on
     first use with 0600 permissions (the embedded Hub already
     restricts its whole data directory to the current user).
An existing but unreadable/invalid key file fails closed: it is never
regenerated over, because that would orphan every stored secret.
AI_FLEET_SECRET_MASTER_KEYS_OLD (comma-separated, decrypt-only) holds
previous master keys during rotation; POST /secrets/rotate re-encrypts
every row under the current key. See docs/secret-vault.md for the
threat model and the rotation procedure.

Audit: every create/update/delete/grant change/rotation and every
successful agent read records who, when and which secret NAME via the
hash-chained audit log. Values are never audited. A refused read is a
403, which the denial audit in app.main records the same way.

Expiry: the owner may enter a validity in days when saving a secret;
the Hub stores expires_at = write time + validity and counts down
from there. Three reminders fire before expiry -- 7, 3 and 1 day(s)
ahead, each at most once per expiry (persisted flags, claimed
atomically when the owner client fetches them). An expired secret is
refused to agents with the same 403 as an ungranted one; the owner
still sees it listed as expired and can renew it only by setting a
new validity (PUT expiry, or saving with validity_days). Omitting
the validity on a later write keeps the running timer -- including
an already-expired one, so a value-only update does not recover it;
sending null clears it (never expires).
"""
import base64
import binascii
import hashlib
import json
import logging
import math
import os
import re
import secrets as _secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import config
from app import storage as db
from app.messaging import now_iso

logger = logging.getLogger("agent_fleet_hub.secret_vault")

MASTER_KEY_ENV = "AI_FLEET_SECRET_MASTER_KEY"
MASTER_KEY_FILE_ENV = "AI_FLEET_SECRET_MASTER_KEY_FILE"
OLD_MASTER_KEYS_ENV = "AI_FLEET_SECRET_MASTER_KEYS_OLD"
MASTER_KEY_FILENAME = "secret-master.key"

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
VALUE_MAX_BYTES = 64 * 1024

# Owner-entered validity, in whole days. The cap keeps a typo (an
# extra zero, a millisecond value pasted in) from silently meaning
# "effectively forever" while the owner believes a timer is running.
VALIDITY_DAYS_MAX = 3650
# The three pre-expiry reminders, widest first: days before expires_at.
REMINDER_THRESHOLDS_DAYS = (7, 3, 1)
# put_secret sentinel: validity not mentioned -> keep the running
# timer. Distinct from None, which clears expiry (never expires).
VALIDITY_KEEP = object()

# Hub-internal secrets: written by the owner in the app, read only by
# Hub code itself (get_for_hub), never grantable to / readable by an
# agent. The wake-email SMTP account lives here as one JSON value --
# not in .env, not in any external vault.
WAKE_SMTP_SECRET_NAME = "octopus-wake-smtp"
HUB_ONLY_SECRETS = frozenset({WAKE_SMTP_SECRET_NAME})
_NONCE_BYTES = 12  # 96-bit, the AES-GCM standard nonce size

# Structured (JSON object) values, e.g. the wake-SMTP account: only
# these field names may ever be echoed to the management UI, and only
# when the value is a plain scalar. Everything else -- password-like
# names and unknown names alike -- is sensitive by default: never
# echoed, and carried over on a keep_sensitive_fields update when the
# form leaves it blank (#r9bsit).
NON_SENSITIVE_FIELDS = frozenset({
    "host", "hostname", "port", "username", "user", "account",
    "email", "from", "sender", "domain", "use_ssl", "use_tls",
    "hub_url", "region",
    # Connector cloud-sync metadata (#342): identity/version/
    # fingerprint of a connector credential, echoed so the app
    # can merge by (identity, version) without ever reading the
    # key back. None of these carry key material.
    "label", "stable_id", "identities", "connected_at",
    "base_url", "version", "fingerprint", "deleted",
})
_SENSITIVE_MARKERS = (
    "password", "passwd", "pwd", "secret", "token", "api_key",
    "apikey", "private_key", "credential", "auth", "session",
    "cookie", "key",
)


def _is_sensitive_field(name: str) -> bool:
    lowered = name.lower()
    if lowered in NON_SENSITIVE_FIELDS:
        return False
    return any(marker in lowered for marker in _SENSITIVE_MARKERS)


def _parse_json_object(value: str) -> dict | None:
    try:
        data = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


class VaultError(Exception):
    """A vault failure whose message is a fixed code, safe to surface.

    Messages never contain secret values or key material.
    """


def valid_secret_name(name) -> bool:
    return isinstance(name, str) and bool(NAME_PATTERN.match(name))


def _decode_key(raw: str) -> bytes | None:
    """base64url (padding optional) -> 32 key bytes, or None."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        key = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        return None
    return key if len(key) == 32 else None


def _encode_key(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).decode("ascii")


def key_id(key: bytes) -> str:
    """Fingerprint naming which master key encrypted a row. A truncated
    hash of the key: identifies it for rotation, reveals nothing usable."""
    return hashlib.sha256(key).hexdigest()[:16]


def _master_key_path() -> Path:
    configured = os.environ.get(MASTER_KEY_FILE_ENV, "").strip()
    if configured:
        return Path(configured).expanduser()
    # Next to the database: same data directory, same protections (the
    # embedded Hub ACL-restricts that directory to the current user).
    return Path(config.DATABASE_PATH).parent / MASTER_KEY_FILENAME


def _load_or_create_key_file(path: Path) -> bytes:
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            raise VaultError("secret_vault_unavailable") from None
        key = _decode_key(raw)
        if key is None:
            # Fail closed and never regenerate over an existing file:
            # a fresh key would silently orphan every stored secret.
            logger.error(
                "secret vault master key file %s is not a valid key; "
                "refusing to replace it", path)
            raise VaultError("secret_vault_unavailable")
        if os.name == "posix":
            mode = path.stat().st_mode & 0o777
            if mode & 0o077:
                # Tighten rather than refuse: the key is already on
                # disk; leaving it group/world-readable is worse.
                logger.warning(
                    "secret vault master key file %s had mode %o; "
                    "tightening to 0600", path, mode)
                os.chmod(path, 0o600)
        return key
    key = _secrets.token_bytes(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish atomically: write a private temp file, fsync, then hard
    # link it into place. A concurrent reader sees either no key file
    # or the complete one, never a half-written key; if another
    # process linked first, its key wins and ours is discarded.
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_encode_key(key) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        try:
            os.link(tmp, path)
        except FileExistsError:
            return _load_or_create_key_file(path)
    except OSError:
        raise VaultError("secret_vault_unavailable") from None
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    logger.info("secret vault master key generated at %s (0600)", path)
    return key


def current_master_key() -> bytes:
    raw = os.environ.get(MASTER_KEY_ENV, "")
    if raw.strip():
        key = _decode_key(raw)
        if key is None:
            logger.error(
                "%s is set but is not a base64url 32-byte key; "
                "secret vault unavailable", MASTER_KEY_ENV)
            raise VaultError("secret_vault_unavailable")
        return key
    return _load_or_create_key_file(_master_key_path())


def _old_master_keys() -> list[bytes]:
    keys = []
    for part in os.environ.get(OLD_MASTER_KEYS_ENV, "").split(","):
        if part.strip():
            key = _decode_key(part)
            if key is None:
                logger.error(
                    "%s holds an entry that is not a base64url 32-byte "
                    "key; secret vault unavailable", OLD_MASTER_KEYS_ENV)
                raise VaultError("secret_vault_unavailable")
            keys.append(key)
    return keys


def _aad(tenant_id: str, name: str) -> bytes:
    return f"{tenant_id}\x00{name}".encode("utf-8")


def _encrypt(key: bytes, tenant_id: str, name: str, value: str):
    nonce = _secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(
        nonce, value.encode("utf-8"), _aad(tenant_id, name))
    return (_encode_key(nonce), _encode_key(ciphertext), key_id(key))


def _decrypt(keys: list[bytes], tenant_id: str, name: str, row) -> str:
    try:
        nonce = base64.urlsafe_b64decode(
            row["nonce"] + "=" * (-len(row["nonce"]) % 4))
        ciphertext = base64.urlsafe_b64decode(
            row["ciphertext"] + "=" * (-len(row["ciphertext"]) % 4))
    except (binascii.Error, ValueError):
        raise VaultError("secret_decrypt_failed") from None
    for key in keys:
        try:
            plaintext = AESGCM(key).decrypt(
                nonce, ciphertext, _aad(tenant_id, name))
        except InvalidTag:
            continue
        return plaintext.decode("utf-8")
    # Wrong/rotated-away master key or tampered row. Name only in logs.
    logger.error("secret vault cannot decrypt secret %r for tenant %r",
                 name, tenant_id)
    raise VaultError("secret_decrypt_failed")


def _parse_iso(text):
    """Stored ISO timestamp -> aware datetime, or None. A malformed
    stored value reads as no expiry for display, but _is_expired
    treats it as expired (fail closed) when a value is present."""
    if not isinstance(text, str) or not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _is_expired(row, now=None) -> bool:
    expires_at = row.get("expires_at") if hasattr(row, "get") else None
    if not expires_at:
        return False
    parsed = _parse_iso(expires_at)
    if parsed is None:
        # A stored expiry we cannot parse must not become "never
        # expires": refuse reads until the owner saves it again.
        return True
    return (now or datetime.now(timezone.utc)) >= parsed


def _expiry_fields(row, now=None) -> dict:
    """Countdown fields for management/agent metadata. Never the value."""
    now = now or datetime.now(timezone.utc)
    expires_at = row.get("expires_at") if hasattr(row, "get") else None
    parsed = _parse_iso(expires_at)
    if not expires_at:
        return {"validity_days": None, "expires_at": None,
                "expired": False, "days_remaining": None,
                "next_reminder_at": None}
    expired = _is_expired(row, now)
    days_remaining = None
    next_reminder_at = None
    if parsed is not None:
        seconds = (parsed - now).total_seconds()
        # Ceiling in whole days: "1 day left" until the last day ends,
        # 0 once expired. Negative spans stay 0, never negative.
        days_remaining = math.ceil(seconds / 86400) if seconds > 0 else 0
        flags = {7: row.get("reminded_7d"), 3: row.get("reminded_3d"),
                 1: row.get("reminded_1d")}
        for threshold in REMINDER_THRESHOLDS_DAYS:
            if expired:
                # Expired secrets claim no reminders, so there is
                # no next reminder to advertise (a past timestamp
                # here would promise a claim that never happens).
                break
            if not flags.get(threshold):
                # First unclaimed reminder is next; a time in the
                # past means it is due now and the reminders
                # endpoint will claim it on the owner's next fetch.
                next_reminder_at = (
                    parsed - timedelta(days=threshold)).isoformat()
                break
    validity = row.get("validity_days") if hasattr(row, "get") else None
    return {"validity_days": validity, "expires_at": expires_at,
            "expired": expired, "days_remaining": days_remaining,
            "next_reminder_at": next_reminder_at}


def _metadata(row, agent_ids) -> dict:
    """What management endpoints may show: never the value."""
    return {
        "name": row["name"],
        "agent_ids": sorted(agent_ids),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        **_expiry_fields(row),
    }


def _validate_validity(validity_days):
    """Owner-entered validity -> (validity_days, expires_at) for
    storage, VALIDITY_KEEP when not mentioned, or VaultError.
    Only a plain int counts: bool is an int subclass and a float or
    numeric string is a client bug, both refused rather than guessed.
    None clears the timer (never expires)."""
    if validity_days is VALIDITY_KEEP:
        return db.SECRET_EXPIRY_KEEP
    if validity_days is None:
        return (None, None)
    if (isinstance(validity_days, bool)
            or not isinstance(validity_days, int)
            or not 1 <= validity_days <= VALIDITY_DAYS_MAX):
        raise VaultError("invalid_validity_days")
    expires = datetime.now(timezone.utc) + timedelta(days=validity_days)
    return (validity_days, expires.isoformat())


def set_expiry(tenant_id: str, name: str, validity_days) -> dict:
    """Set or clear the expiry timer without rewriting the value:
    renewing a key must not require re-typing it. validity_days is a
    positive int (restart countdown, re-arm reminders) or None
    (never expires). Returns metadata."""
    if not valid_secret_name(name):
        raise VaultError("invalid_secret_name")
    if validity_days is VALIDITY_KEEP:
        raise VaultError("invalid_validity_days")
    validity, expires_at = _validate_validity(validity_days)
    if not db.update_secret_expiry(
            tenant_id, name, validity, expires_at, now_iso()):
        raise VaultError("secret_not_found")
    row = db.get_secret(tenant_id, name)
    return _metadata(row, db.list_secret_grants(tenant_id, name))


def due_expiry_reminders(tenant_id: str) -> list[dict]:
    """Claim and return the pre-expiry reminders now due for this
    tenant: at most three per secret per expiry (7d, 3d, 1d ahead).
    A validity shorter than a threshold makes that reminder due
    immediately, so a 2-day key still gets its three reminders (the
    7d and 3d ones on first fetch, the 1d one a day before expiry).
    Claiming is atomic in storage, so two owner clients fetching at
    once cannot both deliver the same reminder. Already-expired
    secrets claim nothing: the owner sees them as expired in the
    list, and a late "expiring soon" would be wrong."""
    now = datetime.now(timezone.utc)
    due = []
    for row in db.list_secrets(tenant_id):
        expires_at = row.get("expires_at")
        parsed = _parse_iso(expires_at)
        if parsed is None or now >= parsed:
            continue
        flags = {7: row.get("reminded_7d"), 3: row.get("reminded_3d"),
                 1: row.get("reminded_1d")}
        for threshold in REMINDER_THRESHOLDS_DAYS:
            if flags.get(threshold):
                continue
            if now >= parsed - timedelta(days=threshold):
                due.append((row["name"], threshold, expires_at))
    claimed = db.claim_secret_expiry_reminders(tenant_id, due)
    return [
        {"name": name, "threshold_days": threshold,
         "expires_at": expires_at,
         "days_remaining": _expiry_fields(
             {"expires_at": expires_at}, now)["days_remaining"]}
        for name, threshold, expires_at in claimed
    ]


def _validate_grant_agents(tenant_id: str, agent_ids) -> list[str]:
    """Dedupe + require every granted agent to exist in this tenant, so
    a typo cannot silently grant nobody (or, worse, a same-named agent
    in another tenant -- grants are tenant-scoped rows)."""
    unique = []
    for agent_id in agent_ids or []:
        if not isinstance(agent_id, str) or not agent_id:
            raise VaultError("invalid_agent_id")
        if agent_id not in unique:
            unique.append(agent_id)
    for agent_id in unique:
        if db.get_agent(agent_id, tenant_id) is None:
            raise VaultError("unknown_agent")
    return unique


def _merge_keep_sensitive(tenant_id: str, name: str, value: str) -> str:
    """#r9bsit: a structured update that leaves sensitive fields blank
    keeps the stored ones (change the account, not the password).
    Unknown stored fields are preserved too; an allowlisted
    non-sensitive field sent empty is an intentional clear. Clearing
    the username while leaving the password blank clears both, so a
    kept password never pairs with a blank account. No stored value,
    or either side not a JSON object: the new value stands as sent.
    A stored value that no longer decrypts fails closed -- the update
    is refused rather than silently dropping the kept password."""
    new = _parse_json_object(value)
    if new is None:
        return value
    row = db.get_secret(tenant_id, name)
    if row is None:
        return value
    keys = [current_master_key(), *_old_master_keys()]
    old = _parse_json_object(_decrypt(keys, tenant_id, name, row))
    if old is None:
        return value
    merged = {k: v for k, v in old.items() if k not in new}
    for field, field_value in new.items():
        blank = field_value is None or field_value == ""
        if blank and field in old and (
                _is_sensitive_field(field)
                or field.lower() not in NON_SENSITIVE_FIELDS):
            merged[field] = old[field]
        else:
            merged[field] = field_value
    if new.get("username") == "" and not new.get("password"):
        # Account cleared and no new password typed: drop the kept
        # password too (both-or-neither, as the SMTP form enforces).
        if "password" in merged:
            merged["password"] = ""
    return json.dumps(merged, ensure_ascii=False)


def put_secret(tenant_id: str, name: str, value: str,
               agent_ids=None,
               keep_sensitive_fields: bool = False,
               validity_days=VALIDITY_KEEP) -> tuple[dict, bool]:
    """Create or replace a secret. agent_ids=None keeps existing grants
    on replace (and grants nobody on create); a list replaces grants.
    keep_sensitive_fields merges a structured (JSON object) update
    over the stored value, carrying sensitive fields the form left
    blank (#r9bsit). validity_days is the owner-entered validity:
    VALIDITY_KEEP (not mentioned) keeps the running timer, None
    clears it, a positive int restarts the countdown from this write
    and re-arms the three reminders. Returns (metadata, created)."""
    if not valid_secret_name(name):
        raise VaultError("invalid_secret_name")
    if not isinstance(value, str) or not value:
        raise VaultError("invalid_secret_value")
    if keep_sensitive_fields:
        value = _merge_keep_sensitive(tenant_id, name, value)
    if len(value.encode("utf-8")) > VALUE_MAX_BYTES:
        raise VaultError("secret_value_too_large")
    expiry = _validate_validity(validity_days)
    grants = None
    if agent_ids is not None:
        grants = _validate_grant_agents(tenant_id, agent_ids)
    if name in HUB_ONLY_SECRETS:
        # Hub-internal (e.g. wake SMTP): an agent grant would hand the
        # credential to that agent. Force zero grants on every write.
        grants = []
    nonce, ciphertext, kid = _encrypt(
        current_master_key(), tenant_id, name, value)
    now = now_iso()
    created = db.upsert_secret(
        tenant_id, name, nonce, ciphertext, kid, now, agent_ids=grants,
        expiry=expiry)
    row = db.get_secret(tenant_id, name)
    return _metadata(row, db.list_secret_grants(tenant_id, name)), created


def get_detail(tenant_id: str, name: str) -> dict:
    """Redacted detail for the management UI (#r9bsit): clicking a
    saved item shows its contents again -- allowlisted non-sensitive
    fields of a structured value in plain text, sensitive and unknown
    fields never (only their names, so the UI can say "password is
    set, leave blank to keep"). A plain (non-JSON-object) value is
    sensitive as a whole: nothing is echoed. Raises VaultError
    ("secret_not_found") when absent."""
    if not valid_secret_name(name):
        raise VaultError("invalid_secret_name")
    row = db.get_secret(tenant_id, name)
    if row is None:
        raise VaultError("secret_not_found")
    keys = [current_master_key(), *_old_master_keys()]
    data = _parse_json_object(_decrypt(keys, tenant_id, name, row))
    detail = _metadata(row, db.list_secret_grants(tenant_id, name))
    if data is None:
        detail.update({"structured": False, "fields": {},
                       "sensitive_field_names": [],
                       "password_set": True})
        return detail
    fields = {
        field: field_value
        for field, field_value in data.items()
        if field.lower() in NON_SENSITIVE_FIELDS
        and isinstance(field_value, (str, int, float, bool))
    }
    sensitive_names = sorted(
        field for field, field_value in data.items()
        if field.lower() not in NON_SENSITIVE_FIELDS
        and field_value not in (None, ""))
    detail.update({
        "structured": True,
        "fields": fields,
        "sensitive_field_names": sensitive_names,
        "password_set": any(
            _is_sensitive_field(field) for field in sensitive_names),
    })
    return detail


def list_secrets(tenant_id: str) -> list[dict]:
    grants = db.list_all_secret_grants(tenant_id)
    return [
        _metadata(row, grants.get(row["name"], []))
        for row in db.list_secrets(tenant_id)
    ]


def delete_secret(tenant_id: str, name: str) -> bool:
    if not valid_secret_name(name):
        raise VaultError("invalid_secret_name")
    return db.delete_secret(tenant_id, name)


def set_grants(tenant_id: str, name: str, agent_ids) -> dict:
    if not valid_secret_name(name):
        raise VaultError("invalid_secret_name")
    if name in HUB_ONLY_SECRETS and agent_ids:
        raise VaultError("hub_only_secret")
    grants = _validate_grant_agents(tenant_id, agent_ids)
    if not db.set_secret_grants(tenant_id, name, grants, now_iso()):
        raise VaultError("secret_not_found")
    row = db.get_secret(tenant_id, name)
    return _metadata(row, grants)


def list_for_agent(tenant_id: str, agent_id: str) -> list[dict]:
    """Names this agent may read. Ungranted secrets are invisible.
    Expired ones stay listed with expired=true so the agent can tell
    the owner to renew instead of failing blind; reading one is
    still refused exactly like an ungranted name."""
    now = datetime.now(timezone.utc)
    return [
        {"name": row["name"], "updated_at": row["updated_at"],
         **_expiry_fields(row, now)}
        for row in db.list_granted_secrets(tenant_id, agent_id)
        if row["name"] not in HUB_ONLY_SECRETS
    ]


def get_for_agent(tenant_id: str, agent_id: str, name: str) -> str:
    """The one place plaintext leaves the vault. Raises VaultError
    ("secret_not_granted") for ungranted AND nonexistent names alike,
    so an agent cannot probe which secrets exist."""
    if not valid_secret_name(name) or name in HUB_ONLY_SECRETS:
        raise VaultError("secret_not_granted")
    row = db.get_granted_secret(tenant_id, name, agent_id)
    if row is None or _is_expired(row):
        # Expired reads answer exactly like ungranted/nonexistent:
        # no existence oracle, and an expired key stops working the
        # moment its validity runs out.
        raise VaultError("secret_not_granted")
    keys = [current_master_key(), *_old_master_keys()]
    return _decrypt(keys, tenant_id, name, row)


def get_for_hub(tenant_id: str, name: str) -> str | None:
    """Plaintext for Hub-internal use only (HUB_ONLY_SECRETS).

    Returns None when the owner has not stored it yet. Any other name
    is refused: this must never become a general owner read-back path.
    No audit row per read (wake delivery reads on every send); the
    write/delete of the secret is audited by the management endpoints.
    """
    if name not in HUB_ONLY_SECRETS:
        raise VaultError("hub_only_secret")
    row = db.get_secret(tenant_id, name)
    if row is None or _is_expired(row):
        return None
    keys = [current_master_key(), *_old_master_keys()]
    return _decrypt(keys, tenant_id, name, row)


def rotate(tenant_id: str) -> dict:
    """Re-encrypt every row of this tenant under the current master
    key (decrypting with current + old keys). Rows that decrypt under
    neither are left untouched and reported by name."""
    current = current_master_key()
    keys = [current, *_old_master_keys()]
    rotated, failed = 0, []
    for row in db.list_secrets(tenant_id, with_ciphertext=True):
        try:
            value = _decrypt(keys, tenant_id, row["name"], row)
        except VaultError:
            failed.append(row["name"])
            continue
        nonce, ciphertext, kid = _encrypt(
            current, tenant_id, row["name"], value)
        if db.update_secret_ciphertext(
                tenant_id, row["name"], nonce, ciphertext, kid, now_iso(),
                expected_ciphertext=row["ciphertext"]):
            rotated += 1
        else:
            # Value changed under us; the newer write already used the
            # current key (or a later rotation will catch it).
            failed.append(row["name"])
    return {"rotated": rotated, "failed": sorted(failed)}
