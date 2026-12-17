"""End-to-end encrypted sync envelopes (docs/e2e-sync.md).

Idea borrowed at the concept level only (AES-256-GCM payloads that can
travel over a LAN share, a zero-knowledge relay, or WebDAV); this is an
original implementation for Octopus, no third-party code.

Model: a client encrypts a JSON dict payload under a key derived from
the owner's passphrase. Only the envelope below ever leaves the client,
so any relay, file share, or WebDAV server in the middle stores
ciphertext plus non-secret routing metadata and learns nothing about
the payload (zero knowledge). The passphrase and the derived key never
leave the client process.

Envelope (JSON object, version 1):
  v      envelope format version (int)
  ns     sync namespace, e.g. "fleet-memory" (routing metadata)
  id     record id inside the namespace (routing metadata)
  ver    monotonic per-record version counter (conflict resolution)
  ts     ISO-8601 UTC updated_at (conflict tie-break, audit)
  kdf    {name, iter, salt} key-derivation parameters; the salt is not
         secret, carrying it in the envelope lets any of the owner's
         devices derive the same key from the passphrase alone
  nonce  base64url 96-bit random nonce, fresh per encryption
  ct     base64url AES-256-GCM ciphertext including the auth tag

Every metadata field above (v, ns, id, ver, ts, kdf) is bound into the
GCM additional authenticated data. A relay therefore cannot move a
ciphertext to another record, replay it under a higher version, or
downgrade the KDF parameters without decryption failing. Plaintext is
never returned partially: any failure raises a typed SyncError.

The store is untrusted, so every envelope read back is schema-validated
(exact fields/types, size and KDF-iteration caps) before any field is
used for comparison, adoption, or AAD construction, and push()
authenticates (decrypts) the current envelope before adopting its
version or KDF parameters. push() never adopts an iteration count
below the client's own configured floor.

Conflict handling is last-writer-wins on (ver, ts, ct): push() reads
the current remote envelope and writes ver+1, pull_if_newer() only
accepts a remote envelope whose (ver, ts, ct) tuple is strictly
greater than the local one, so equal (ver, ts) divergent writes still
resolve deterministically by ciphertext. Stores that support
compare_and_put (Memory, LocalDir) make push() retry on a concurrent
write instead of silently losing one; other stores (WebDAV) get a
bounded verify-and-retry, which narrows but cannot fully close the
race window -- see docs/e2e-sync.md for the exact guarantee.
"""
import base64
import contextlib
import binascii
import hashlib
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Protocol
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENVELOPE_VERSION = 1
KDF_NAME = "pbkdf2-sha256"
# OWASP-recommended PBKDF2-HMAC-SHA256 iteration count. Stored per
# envelope (and authenticated via AAD) so it can rise over time.
KDF_ITERATIONS = 600_000
# Hard cap accepted from an untrusted envelope, checked before any
# key derivation so a forged iter cannot hang the client. Generous
# headroom over the current default for future increases.
KDF_ITERATIONS_MAX = 2_000_000
SALT_BYTES = 16
SALT_BYTES_MAX = 64
KEY_BYTES = 32  # AES-256
NONCE_BYTES = 12  # 96-bit GCM nonce
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
PAYLOAD_MAX_BYTES = 1024 * 1024
# Whole-envelope JSON cap enforced by store get() paths: base64 of a
# max-size payload plus metadata fits comfortably inside 2 MiB.
ENVELOPE_MAX_BYTES = 2 * 1024 * 1024
_VERSION_MAX = 2**53 - 1
_TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_B64_PATTERN = re.compile(r"^[A-Za-z0-9_-]*$")
_ENVELOPE_FIELDS = frozenset({"v", "ns", "id", "ver", "ts", "kdf", "nonce", "ct"})
_KDF_FIELDS = frozenset({"name", "iter", "salt"})
_PUSH_ATTEMPTS = 3
PROPFIND_MAX_BYTES = 8 * 1024 * 1024
LIST_IDS_MAX = 50_000
_BLOB_NAME_MAX_BYTES = 255


class SyncError(Exception):
    """Base class for every e2e-sync failure."""


class IntegrityError(SyncError):
    """Authentication failed: wrong key, tampering, or AAD mismatch."""


class MalformedEnvelopeError(SyncError):
    """Envelope is missing fields or has undecodable values."""


class UnsupportedVersionError(SyncError):
    """Envelope version or KDF this client does not understand."""


class RecordNotFoundError(SyncError):
    """The blob store holds no envelope for the requested record."""


class StoreError(SyncError):
    """Transport failure talking to a blob store."""


def _is_int(value) -> bool:
    # bool is an int subclass; True/False are never valid counts here.
    return isinstance(value, int) and not isinstance(value, bool)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text, field: str, max_bytes: Optional[int] = None) -> bytes:
    """Decode canonical unpadded base64url, rejecting anything else."""
    if not isinstance(text, str):
        raise MalformedEnvelopeError(f"envelope field {field} is not text")
    if max_bytes is not None and len(text) > ((max_bytes + 2) // 3) * 4:
        raise MalformedEnvelopeError(f"envelope field {field} is too large")
    if len(text) % 4 == 1 or not _B64_PATTERN.match(text):
        raise MalformedEnvelopeError(f"envelope field {field} is not base64")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise MalformedEnvelopeError(f"envelope field {field} is not base64") from exc
    if _b64e(raw) != text:
        # Non-canonical: padding, or non-zero trailing bits.
        raise MalformedEnvelopeError(f"envelope field {field} is not canonical base64")
    if max_bytes is not None and len(raw) > max_bytes:
        raise MalformedEnvelopeError(f"envelope field {field} is too large")
    return raw


def _safe_repr(value) -> str:
    # Never embed an unbounded or hostile repr in an error message.
    if isinstance(value, str):
        return repr(value[:64]) + ("..." if len(value) > 64 else "")
    return f"<{type(value).__name__}>"


def _bounded_int(value: int) -> str:
    # Never interpolate a raw caller/remote int into an error string:
    # str(10**5000) itself raises ValueError (the 4300-digit int-string
    # limit), which would crash the rejection path untyped. Small
    # ints print as-is; giant ones are described by bit length only.
    if value.bit_length() <= 63:
        return str(value)
    return f"<{value.bit_length()}-bit integer>"


def _check_name(value, field: str) -> str:
    if not isinstance(value, str) or len(value) > 128 or not NAME_PATTERN.match(value):
        raise MalformedEnvelopeError(f"invalid {field}: {_safe_repr(value)}")
    return value


def _check_ts(value, field: str = "ts") -> str:
    if not isinstance(value, str) or not _TS_PATTERN.match(value):
        raise MalformedEnvelopeError(f"invalid {field}: {_safe_repr(value)}")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise MalformedEnvelopeError(f"invalid {field}: {_safe_repr(value)}") from exc
    return value


def _check_passphrase(passphrase) -> str:
    if not isinstance(passphrase, str) or not passphrase:
        raise SyncError("passphrase must be a non-empty string")
    return passphrase


def _check_salt(salt) -> bytes:
    if isinstance(salt, (bytearray, memoryview)):
        salt = bytes(salt)
    if not isinstance(salt, bytes) or not SALT_BYTES <= len(salt) <= SALT_BYTES_MAX:
        raise SyncError(f"salt must be {SALT_BYTES}-{SALT_BYTES_MAX} bytes")
    return salt


def _check_iterations(iterations) -> int:
    if not _is_int(iterations) or iterations < 1:
        raise SyncError("iterations must be a positive integer")
    if iterations > KDF_ITERATIONS_MAX:
        raise UnsupportedVersionError(
            f"kdf iterations {_bounded_int(iterations)} exceed the supported cap {KDF_ITERATIONS_MAX}"
        )
    return iterations


def new_salt() -> bytes:
    return os.urandom(SALT_BYTES)


def derive_key(passphrase: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    """Derive the 32-byte AES-256 key from the owner's passphrase."""
    _check_passphrase(passphrase)
    salt = _check_salt(salt)
    iterations = _check_iterations(iterations)
    try:
        return hashlib.pbkdf2_hmac(
            "sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_BYTES
        )
    except (ValueError, TypeError, OverflowError) as exc:
        raise SyncError("key derivation failed") from exc


def _validate_payload(payload, depth: int = 0) -> None:
    if depth > 100:
        raise SyncError("payload is nested too deeply")
    if isinstance(payload, dict):
        for key, value in payload.items():
            if not isinstance(key, str):
                raise SyncError("payload object keys must be strings")
            _validate_payload(key, depth + 1)
            _validate_payload(value, depth + 1)
    elif isinstance(payload, list):
        for value in payload:
            _validate_payload(value, depth + 1)
    elif isinstance(payload, float):
        if not math.isfinite(payload):
            raise SyncError("payload numbers must be finite")
    elif isinstance(payload, str):
        # Lone surrogates (e.g. from a "\ud800" JSON escape in
        # authenticated plaintext) cannot be re-encoded as UTF-8;
        # reject them on both sides so the contract is symmetric.
        try:
            payload.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise SyncError("payload strings must be valid Unicode") from exc
    elif payload is None or isinstance(payload, bool) or _is_int(payload):
        return
    else:
        raise SyncError(f"payload contains a non-JSON value: {type(payload).__name__}")


def _aad(meta: dict) -> bytes:
    # Canonical encoding of every metadata field, so any relay-side
    # edit to routing, version, timestamp, or KDF parameters breaks
    # authentication instead of silently taking effect.
    return json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _meta_of(envelope: dict) -> dict:
    return {k: envelope[k] for k in ("v", "ns", "id", "ver", "ts", "kdf")}


def _validate_envelope(envelope) -> tuple:
    """Schema-validate an untrusted envelope before any field is used.

    Returns (salt, nonce, ct) decoded. Raises MalformedEnvelopeError /
    UnsupportedVersionError; never derives a key or builds AAD.
    """
    if not isinstance(envelope, dict):
        raise MalformedEnvelopeError("envelope is not a JSON object")
    if set(envelope) != _ENVELOPE_FIELDS:
        raise MalformedEnvelopeError(
            f"envelope fields must be exactly {sorted(_ENVELOPE_FIELDS)}"
        )
    if not _is_int(envelope["v"]):
        raise MalformedEnvelopeError("envelope v is not an integer")
    if envelope["v"] != ENVELOPE_VERSION:
        raise UnsupportedVersionError(
            f"unsupported envelope version {_bounded_int(envelope['v'])}"
        )
    _check_name(envelope["ns"], "namespace")
    _check_name(envelope["id"], "record id")
    if not _is_int(envelope["ver"]) or not 1 <= envelope["ver"] <= _VERSION_MAX:
        raise MalformedEnvelopeError("envelope ver is not a positive integer")
    _check_ts(envelope["ts"])
    kdf = envelope["kdf"]
    if not isinstance(kdf, dict) or set(kdf) != _KDF_FIELDS:
        raise MalformedEnvelopeError("envelope kdf block must have exactly name/iter/salt")
    if not isinstance(kdf["name"], str):
        raise MalformedEnvelopeError("envelope kdf name is not text")
    if kdf["name"] != KDF_NAME:
        raise UnsupportedVersionError(f"unsupported kdf {_safe_repr(kdf['name'])}")
    if not _is_int(kdf["iter"]) or kdf["iter"] < 1:
        raise MalformedEnvelopeError("envelope kdf iter is not a positive integer")
    if kdf["iter"] > KDF_ITERATIONS_MAX:
        raise UnsupportedVersionError(
            f"kdf iterations {_bounded_int(kdf['iter'])} exceed the supported cap {KDF_ITERATIONS_MAX}"
        )
    salt = _b64d(kdf["salt"], "kdf.salt", max_bytes=SALT_BYTES_MAX)
    if len(salt) < SALT_BYTES:
        raise MalformedEnvelopeError("envelope kdf salt is too short")
    nonce = _b64d(envelope["nonce"], "nonce", max_bytes=NONCE_BYTES)
    if len(nonce) != NONCE_BYTES:
        raise MalformedEnvelopeError("envelope nonce has the wrong length")
    ct = _b64d(envelope["ct"], "ct", max_bytes=PAYLOAD_MAX_BYTES + 16)
    if len(ct) < 16:  # GCM tag alone is 16 bytes
        raise MalformedEnvelopeError("envelope ct is too short")
    return salt, nonce, ct


def encrypt_record(
    passphrase: str,
    namespace: str,
    record_id: str,
    payload: dict,
    version: int,
    salt: Optional[bytes] = None,
    iterations: int = KDF_ITERATIONS,
    updated_at: Optional[str] = None,
) -> dict:
    """Encrypt one payload dict into a version-1 envelope."""
    _check_passphrase(passphrase)
    _check_name(namespace, "namespace")
    _check_name(record_id, "record id")
    if not isinstance(payload, dict):
        raise SyncError("payload must be a JSON object (dict)")
    _validate_payload(payload)
    if not _is_int(version) or not 1 <= version <= _VERSION_MAX:
        raise SyncError("version must be a positive integer")
    iterations = _check_iterations(iterations)
    if updated_at is not None:
        _check_ts(updated_at, "updated_at")
    try:
        plaintext = json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise SyncError("payload is not JSON-serializable") from exc
    if len(plaintext) > PAYLOAD_MAX_BYTES:
        raise SyncError("payload exceeds the 1 MiB sync limit")
    salt = new_salt() if salt is None else _check_salt(salt)
    meta = {
        "v": ENVELOPE_VERSION,
        "ns": namespace,
        "id": record_id,
        "ver": version,
        "ts": updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kdf": {"name": KDF_NAME, "iter": iterations, "salt": _b64e(salt)},
    }
    nonce = os.urandom(NONCE_BYTES)
    key = derive_key(passphrase, salt, iterations)
    ct = AESGCM(key).encrypt(nonce, plaintext, _aad(meta))
    return {**meta, "nonce": _b64e(nonce), "ct": _b64e(ct)}


def decrypt_record(
    passphrase: str,
    envelope: dict,
    expect_namespace: Optional[str] = None,
    expect_record_id: Optional[str] = None,
) -> dict:
    """Decrypt an envelope back to its payload dict.

    Raises UnsupportedVersionError, MalformedEnvelopeError, or
    IntegrityError; never returns partial plaintext.
    """
    _check_passphrase(passphrase)
    salt, nonce, ct = _validate_envelope(envelope)
    if expect_namespace is not None:
        _check_name(expect_namespace, "namespace")
        if envelope["ns"] != expect_namespace:
            raise IntegrityError("envelope namespace does not match the requested record")
    if expect_record_id is not None:
        _check_name(expect_record_id, "record id")
        if envelope["id"] != expect_record_id:
            raise IntegrityError("envelope record id does not match the requested record")
    key = derive_key(passphrase, salt, envelope["kdf"]["iter"])
    try:
        plaintext = AESGCM(key).decrypt(nonce, ct, _aad(_meta_of(envelope)))
    except InvalidTag as exc:
        raise IntegrityError(
            "decryption failed: wrong passphrase or tampered envelope"
        ) from exc
    try:
        payload = json.loads(
            plaintext.decode("utf-8"), object_pairs_hook=_no_duplicate_keys
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise IntegrityError("decrypted payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise IntegrityError("decrypted payload is not a JSON object")
    try:
        _validate_payload(payload)
    except SyncError as exc:
        raise IntegrityError(f"decrypted payload is invalid: {exc}") from exc
    return payload


class BlobStore(Protocol):
    """Transport-agnostic envelope storage.

    Adapters move opaque envelope JSON only; none of them ever sees a
    passphrase, a key, or plaintext. Adapters may additionally offer
    compare_and_put(namespace, record_id, envelope, expected_ct) ->
    bool, an atomic conditional write used by SyncClient.push to
    avoid silently losing a concurrent write.
    """

    def put(self, namespace: str, record_id: str, envelope: dict) -> None: ...

    def get(self, namespace: str, record_id: str) -> dict: ...

    def list_ids(self, namespace: str) -> Iterable[str]: ...


def _encode_name(value: str) -> str:
    # Case-safe encoding for case-insensitive filesystems (NTFS,
    # APFS-default, exFAT): "_" -> "__", uppercase X -> "_x", every
    # other allowed character literal. Encoded names are all
    # lowercase, so "Fleet" and "fleet" stay distinct files even
    # where the filesystem folds case. Lowercase names encode to
    # themselves, so existing lowercase blobs keep their names.
    out = []
    for ch in value:
        if ch == "_":
            out.append("__")
        elif "A" <= ch <= "Z":
            out.append("_" + ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def _decode_name(text: str):
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "_":
            if i + 1 >= len(text):
                return None
            nxt = text[i + 1]
            if nxt == "_":
                out.append("_")
            elif "a" <= nxt <= "z":
                out.append(nxt.upper())
            else:
                return None
            i += 2
        elif "A" <= ch <= "Z":
            return None  # encoded form never carries literal uppercase
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _blob_name(namespace: str, record_id: str) -> str:
    _check_name(namespace, "namespace")
    _check_name(record_id, "record id")
    # Length-prefixed encoded namespace: names may contain "--", so
    # a plain f"{ns}--{id}" separator is ambiguous ("a--b"/"c" vs
    # "a"/"b--c" collided). The prefix makes the split unambiguous.
    enc_ns = _encode_name(namespace)
    name = f"{len(enc_ns)}-{enc_ns}--{_encode_name(record_id)}.json"
    if len(name.encode("utf-8")) > _BLOB_NAME_MAX_BYTES:
        raise StoreError("namespace/record id too long for a blob name")
    return name


def _blob_prefix(namespace: str) -> str:
    _check_name(namespace, "namespace")
    enc_ns = _encode_name(namespace)
    return f"{len(enc_ns)}-{enc_ns}--"


def _ids_from_names(names, namespace: str) -> list:
    prefix = _blob_prefix(namespace)
    ids = []
    for name in names:
        if name.startswith(prefix) and name.endswith(".json"):
            encoded = name[len(prefix):-len(".json")]
            record_id = _decode_name(encoded)
            if (
                record_id is not None
                and NAME_PATTERN.match(record_id)
                and _encode_name(record_id) == encoded
            ):
                ids.append(record_id)
                if len(ids) > LIST_IDS_MAX:
                    raise StoreError("too many records in namespace listing")
    return sorted(ids)


def _envelope_bytes(envelope) -> bytes:
    if not isinstance(envelope, dict):
        raise StoreError("envelope must be a JSON object (dict)")
    # Iterative depth/length bound first: json.dumps recursion limits
    # vary by build, and a deep or oversized plant must fail typed
    # (and cheaply) on every platform, before dumps/encode allocates
    # a second full copy. The summed string length is a lower bound
    # on the JSON size, so exceeding the cap here means the encoded
    # form would exceed it too.
    stack = [(envelope, 0)]
    total_text = 0
    nodes = 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if nodes > 1_000_000:
            raise StoreError("envelope has too many values")
        if depth > 200:
            raise StoreError("envelope is nested too deeply")
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(key, str):
                    total_text += len(key)
                stack.append((item, depth + 1))
        elif isinstance(value, (list, tuple)):
            stack.extend((v, depth + 1) for v in value)
        elif isinstance(value, str):
            total_text += len(value)
        elif _is_int(value) and value.bit_length() > 8 * ENVELOPE_MAX_BYTES:
            raise StoreError("envelope exceeds the size limit")
        if total_text > ENVELOPE_MAX_BYTES:
            raise StoreError("envelope exceeds the size limit")
    try:
        raw = json.dumps(envelope).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise StoreError("envelope is not JSON-serializable") from exc
    if len(raw) > ENVELOPE_MAX_BYTES:
        raise StoreError("envelope exceeds the size limit")
    return raw


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {_safe_repr(key)}")
        obj[key] = value
    return obj


def _parse_envelope_bytes(raw: bytes, source: str):
    if len(raw) > ENVELOPE_MAX_BYTES:
        raise MalformedEnvelopeError(f"{source} exceeds the envelope size limit")
    try:
        # ValueError covers JSONDecodeError and the int-string digit
        # limit; RecursionError covers deeply nested plants. The
        # store is untrusted, so both must surface typed.
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise StoreError(f"cannot read {source}: not valid JSON") from exc


class MemoryBlobStore:
    """In-process store, for tests and the embedded Hub."""

    def __init__(self):
        self._blobs = {}
        self._lock = threading.Lock()

    def put(self, namespace, record_id, envelope):
        stored = _parse_envelope_bytes(_envelope_bytes(envelope), "envelope")
        with self._lock:
            self._blobs[_blob_name(namespace, record_id)] = stored

    def compare_and_put(self, namespace, record_id, envelope, expected_ct):
        stored = _parse_envelope_bytes(_envelope_bytes(envelope), "envelope")
        name = _blob_name(namespace, record_id)
        with self._lock:
            current = self._blobs.get(name)
            if current is None:
                current_ct = None
            elif isinstance(current, dict) and isinstance(current.get("ct"), str):
                current_ct = current["ct"]
            else:
                # A plant with missing/non-text ct is not "no record":
                # it must never match expected_ct=None (or anything).
                current_ct = object()
            if current_ct != expected_ct:
                return False
            self._blobs[name] = stored
            return True

    def get(self, namespace, record_id):
        name = _blob_name(namespace, record_id)
        with self._lock:
            raw = self._blobs.get(name)
        if raw is None:
            raise RecordNotFoundError(f"no record {namespace}/{record_id}")
        if isinstance(raw, (bytes, bytearray)):
            return _parse_envelope_bytes(bytes(raw), name)
        # Round-trip through JSON so callers get a detached copy and
        # non-serializable plants fail typed, with the size cap.
        return _parse_envelope_bytes(_envelope_bytes(raw), name)

    def list_ids(self, namespace):
        with self._lock:
            names = list(self._blobs)
        return _ids_from_names(names, namespace)


class LocalDirBlobStore:
    """Directory store: a LAN share, a synced folder, a USB stick.

    Writes are atomic (unique temp file + rename in the same
    directory) so a reader never observes a half-written envelope
    and concurrent writers never share a temp path.
    """

    # Bounded wait for the cross-process store lock: a hung holder
    # must surface as StoreError, not block pushes forever. A crashed
    # holder releases the OS lock, so this only fires on a live hang.
    LOCK_TIMEOUT_SECONDS = 10.0

    def __init__(self, root):
        if not isinstance(root, (str, os.PathLike)):
            raise StoreError("store root must be a path")
        try:
            # Path() itself can raise raw TypeError/ValueError on a
            # hostile PathLike or a null-byte root; mkdir likewise.
            # Every constructor failure surfaces typed.
            raw_root = os.fspath(root)
            if not isinstance(raw_root, str) or not raw_root:
                raise StoreError("store root must be a non-empty path")
            self.root = Path(raw_root)
            self.root.mkdir(parents=True, exist_ok=True)
        except StoreError:
            raise
        except Exception as exc:  # incl. a hostile __fspath__
            raise StoreError("cannot create store directory") from exc
        if not self.root.is_dir():
            raise StoreError("store root is not a directory")
        self._lock = threading.Lock()

    @contextlib.contextmanager
    def _store_lock(self):
        """Serialize writers across instances and processes.

        A per-instance threading.Lock cannot stop two processes (or
        two devices on a locking-honoring share) from interleaving
        compare_and_put's read-check-write and silently losing an
        acknowledged write, so the critical section also takes an
        OS file lock on a lockfile in the store directory. Where
        the medium does not propagate locks (a synced folder
        replicated between devices), writers can still race; docs
        state that scope exactly.
        """
        with self._lock:
            lock_path = self.root / ".e2e-sync.lock"
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(lock_path, flags, 0o600)
            except OSError as exc:
                raise StoreError(f"cannot open store lockfile: {exc}") from exc
            try:
                # Non-blocking attempts against a deadline, so a hung
                # lock holder yields StoreError instead of an
                # unbounded wait.
                deadline = time.monotonic() + self.LOCK_TIMEOUT_SECONDS
                while True:
                    try:
                        if os.name == "nt":
                            import msvcrt
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except OSError as exc:
                        if time.monotonic() >= deadline:
                            raise StoreError(
                                "timed out waiting for the store lock"
                            ) from exc
                        time.sleep(0.01)
                yield
            finally:
                try:
                    if os.name == "nt":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(fd)

    def _write(self, target: Path, raw: bytes) -> None:
        # Short temp name: it must not scale with the blob name, or
        # long-but-legal blob names exceed NAME_MAX via the temp.
        for _ in range(8):
            tmp = target.with_name(
                f".e2e-{os.getpid()}-{secrets.token_hex(8)}.tmp"
            )
            try:
                fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                continue
            except OSError as exc:
                raise StoreError(f"cannot write {target.name}: {exc}") from exc
            break
        else:
            raise StoreError(f"cannot write {target.name}: temp name collision")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
            os.replace(tmp, target)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise StoreError(f"cannot write {target.name}: {exc}") from exc

    def put(self, namespace, record_id, envelope):
        target = self.root / _blob_name(namespace, record_id)
        raw = _envelope_bytes(envelope)
        with self._store_lock():
            self._write(target, raw)

    @staticmethod
    def _read_blob_capped(target: Path) -> bytes:
        # O_NONBLOCK + regular-file check: a FIFO (or device, or
        # directory) planted as a blob must fail typed instead of
        # blocking open()/read() waiting for a writer. Stream with
        # the cap: never materialize a whole planted file first.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(target, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise StoreError(f"cannot read {target.name}: not a regular file")
            with os.fdopen(fd, "rb") as handle:
                fd = None
                return handle.read(ENVELOPE_MAX_BYTES + 1)
        finally:
            if fd is not None:
                os.close(fd)

    def compare_and_put(self, namespace, record_id, envelope, expected_ct):
        target = self.root / _blob_name(namespace, record_id)
        raw = _envelope_bytes(envelope)
        with self._store_lock():
            current_ct = None
            try:
                planted = self._read_blob_capped(target)
            except FileNotFoundError:
                planted = None
            except (OSError, SyncError):
                planted = b""
            if planted is not None:
                try:
                    parsed = _parse_envelope_bytes(planted, target.name)
                except SyncError:
                    parsed = None
                current_ct = (
                    parsed["ct"]
                    if isinstance(parsed, dict) and isinstance(parsed.get("ct"), str)
                    else object()  # missing/non-text ct never matches
                )
            if current_ct != expected_ct:
                return False
            self._write(target, raw)
            return True

    def get(self, namespace, record_id):
        target = self.root / _blob_name(namespace, record_id)
        try:
            raw = self._read_blob_capped(target)
        except FileNotFoundError:
            raise RecordNotFoundError(f"no record {namespace}/{record_id}") from None
        except SyncError:
            raise
        except OSError as exc:
            raise StoreError(f"cannot read {target.name}: {exc}") from exc
        return _parse_envelope_bytes(raw, target.name)

    def list_ids(self, namespace):
        prefix = _blob_prefix(namespace)
        names = []
        try:
            with os.scandir(self.root) as entries:
                for entry in entries:
                    if entry.name.startswith(prefix) and entry.name.endswith(".json"):
                        names.append(entry.name)
                        if len(names) > LIST_IDS_MAX:
                            raise StoreError("too many records in namespace listing")
        except OSError as exc:
            raise StoreError(f"cannot list store directory: {exc}") from exc
        return _ids_from_names(names, namespace)


class WebDavBlobStore:
    """WebDAV store (Nextcloud, a NAS, any RFC 4918 server).

    The server only ever receives envelope JSON: ciphertext plus the
    routing metadata documented at the top of this module. HTTPS is
    required so basic-auth credentials never travel in plaintext;
    pass allow_http=True only for a trusted local test server.
    """

    def __init__(self, base_url: str, username: Optional[str] = None,
                 password: Optional[str] = None, timeout: float = 30.0,
                 allow_http: bool = False):
        import httpx  # lazy: only WebDAV users pay the import

        if not isinstance(base_url, str) or not base_url:
            raise SyncError("webdav base_url must be a non-empty string")
        if any(ord(c) < 0x20 or ord(c) == 0x7F or c.isspace() for c in base_url):
            raise SyncError("webdav base_url must not contain whitespace or controls")
        try:
            # urlparse/.hostname/.port raise raw ValueError on a bad
            # IPv6 literal or a non-numeric / out-of-range port.
            parsed_url = urlparse(base_url)
            scheme = parsed_url.scheme.lower()
            hostname = parsed_url.hostname
            port = parsed_url.port
        except ValueError as exc:
            raise SyncError("webdav base_url is not a valid URL") from exc
        if not hostname:
            raise SyncError("webdav base_url must include a valid host")
        if port is not None and not 1 <= port <= 65535:
            raise SyncError("webdav base_url port is out of range")
        if scheme != "https" and not (allow_http and scheme == "http"):
            raise SyncError(
                "webdav base_url must use https (pass allow_http=True "
                "only for a trusted local test server)"
            )
        for label, value in (("username", username), ("password", password)):
            if value is not None and not isinstance(value, str):
                raise SyncError(f"webdav {label} must be a string")
        # Bound before math.isfinite: isfinite(10**5000) raises raw
        # OverflowError converting the giant int to float.
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
            or timeout > 3600
            or (isinstance(timeout, float) and not math.isfinite(timeout))
        ):
            raise SyncError("webdav timeout must be a positive number up to 3600")
        auth = (username, password) if username is not None else None
        try:
            # trust_env=False: never route envelope traffic (or the
            # WebDAV credentials) through a proxy from the environment.
            self._client = httpx.Client(
                base_url=base_url.rstrip("/") + "/", auth=auth, timeout=timeout,
                trust_env=False,
            )
        except (httpx.InvalidURL, ValueError, TypeError, OverflowError) as exc:
            raise SyncError("webdav base_url is not a valid URL") from exc

    def _request(self, method, name, **kwargs):
        import httpx

        try:
            resp = self._client.request(method, name, **kwargs)
        except httpx.HTTPError as exc:
            raise StoreError(f"webdav {method} {name} failed: {exc}") from exc
        return resp

    def put(self, namespace, record_id, envelope):
        name = _blob_name(namespace, record_id)
        resp = self._request("PUT", name, content=_envelope_bytes(envelope),
                             headers={"Content-Type": "application/json"})
        if resp.status_code not in (200, 201, 204):
            raise StoreError(f"webdav PUT {name} -> {resp.status_code}")

    def get(self, namespace, record_id):
        import httpx

        name = _blob_name(namespace, record_id)
        try:
            with self._client.stream("GET", name) as resp:
                if resp.status_code == 404:
                    raise RecordNotFoundError(f"no record {namespace}/{record_id}")
                if resp.status_code != 200:
                    raise StoreError(f"webdav GET {name} -> {resp.status_code}")
                chunks, total = [], 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > ENVELOPE_MAX_BYTES:
                        raise MalformedEnvelopeError(
                            f"webdav {name} exceeds the envelope size limit"
                        )
                    chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise StoreError(f"webdav GET {name} failed: {exc}") from exc
        return _parse_envelope_bytes(b"".join(chunks), f"webdav {name}")

    def list_ids(self, namespace):
        import httpx

        _check_name(namespace, "namespace")
        # Minimal PROPFIND: Depth 1 on the collection, parse hrefs.
        # Stream with a byte cap: a hostile server must not make the
        # client allocate an unbounded body before any check.
        try:
            with self._client.stream(
                "PROPFIND", "", headers={"Depth": "1"},
                content=b'<?xml version="1.0"?><propfind xmlns="DAV:"><prop><displayname/></prop></propfind>',
            ) as resp:
                if resp.status_code not in (200, 207):
                    raise StoreError(f"webdav PROPFIND -> {resp.status_code}")
                chunks, total = [], 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > PROPFIND_MAX_BYTES:
                        raise StoreError("webdav PROPFIND response exceeds the size limit")
                    chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise StoreError(f"webdav PROPFIND failed: {exc}") from exc
        text = b"".join(chunks).decode("utf-8", errors="replace")
        names = [
            href.rstrip("/").rsplit("/", 1)[-1]
            for href in re.findall(r"<[^:>]*:?href>([^<]+)</[^:>]*:?href>", text)
        ]
        if len(names) > LIST_IDS_MAX:
            raise StoreError("too many records in namespace listing")
        return _ids_from_names(names, namespace)


class SyncClient:
    """Push/pull one namespace over any BlobStore, last-writer-wins."""

    def __init__(self, store: BlobStore, passphrase: str, namespace: str,
                 salt: Optional[bytes] = None, iterations: int = KDF_ITERATIONS):
        _check_name(namespace, "namespace")
        _check_passphrase(passphrase)
        if store is None or not all(
            callable(getattr(store, method, None)) for method in ("get", "put")
        ):
            raise SyncError("store must provide get() and put()")
        self.store = store
        self.passphrase = passphrase
        self.namespace = namespace
        # One salt per sync space: every record in the namespace
        # derives the same key, so a second device only needs the
        # passphrase plus any one envelope to join.
        self.salt = new_salt() if salt is None else _check_salt(salt)
        self.iterations = _check_iterations(iterations)

    def _store_get(self, record_id: str):
        try:
            return self.store.get(self.namespace, record_id)
        except SyncError:
            raise
        except OSError as exc:
            raise StoreError(f"store get failed: {exc}") from exc

    def _store_put(self, record_id: str, envelope: dict) -> None:
        try:
            self.store.put(self.namespace, record_id, envelope)
        except SyncError:
            raise
        except OSError as exc:
            raise StoreError(f"store put failed: {exc}") from exc

    def push(self, record_id: str, payload: dict) -> dict:
        """Encrypt and store payload as the next version of record_id.

        The current remote envelope is authenticated (decrypted)
        before its version or KDF parameters are adopted; a forged or
        downgraded current envelope raises IntegrityError and nothing
        is written. Adopted iterations never drop below this client's
        configured floor. Concurrent writes are detected via
        compare_and_put where the store supports it, else via bounded
        verify-and-retry; after _PUSH_ATTEMPTS lost races this raises
        StoreError instead of silently overwriting.
        """
        _check_name(record_id, "record id")
        if not isinstance(payload, dict):
            raise SyncError("payload must be a JSON object (dict)")
        compare_and_put = getattr(self.store, "compare_and_put", None)
        if not callable(compare_and_put):
            compare_and_put = None
        for _attempt in range(_PUSH_ATTEMPTS):
            if _attempt:
                time.sleep(0.005 + secrets.randbelow(20) / 1000)
            missing = object()
            try:
                current = self._store_get(record_id)
            except RecordNotFoundError:
                current = missing
            if current is missing:
                next_version, salt, iterations, expected_ct = (
                    1, self.salt, self.iterations, None,
                )
            else:
                # Validate, then authenticate, before adopting anything.
                salt, _nonce, _ct = _validate_envelope(current)
                decrypt_record(
                    self.passphrase, current,
                    expect_namespace=self.namespace, expect_record_id=record_id,
                )
                next_version = current["ver"] + 1
                iterations = max(current["kdf"]["iter"], self.iterations)
                expected_ct = current["ct"]
            envelope = encrypt_record(
                self.passphrase, self.namespace, record_id, payload,
                version=next_version, salt=salt, iterations=iterations,
            )
            if compare_and_put is not None:
                try:
                    written = compare_and_put(
                        self.namespace, record_id, envelope, expected_ct
                    )
                except SyncError:
                    raise
                except OSError as exc:
                    raise StoreError(f"store compare_and_put failed: {exc}") from exc
                if written:
                    try:
                        stored = self._store_get(record_id)
                    except RecordNotFoundError:
                        continue
                    _validate_envelope(stored)
                    if stored["ct"] == envelope["ct"]:
                        return envelope
                continue  # lost a race: re-read, re-authenticate, retry
            # No CAS: confirm nothing changed since our read, write,
            # then verify the stored envelope is ours; retry bounded.
            try:
                again = self._store_get(record_id)
                unchanged = (
                    _validate_envelope(again) is not None
                    and again["ct"] == expected_ct
                )
            except RecordNotFoundError:
                unchanged = expected_ct is None
            if not unchanged:
                continue
            self._store_put(record_id, envelope)
            try:
                stored = self._store_get(record_id)
            except RecordNotFoundError:
                continue
            _validate_envelope(stored)
            if stored["ct"] == envelope["ct"]:
                return envelope
            # Someone else's write landed after ours; loop re-reads
            # and authenticates it before writing the next version.
        raise StoreError(
            f"push of {record_id} kept losing concurrent-write races "
            f"after {_PUSH_ATTEMPTS} attempts"
        )

    def pull(self, record_id: str) -> tuple:
        """Return (payload, version, updated_at) for record_id."""
        _check_name(record_id, "record id")
        envelope = self._store_get(record_id)
        payload = decrypt_record(
            self.passphrase, envelope,
            expect_namespace=self.namespace, expect_record_id=record_id,
        )
        return payload, envelope["ver"], envelope["ts"]

    def pull_if_newer(self, record_id: str, local_version: int,
                      local_ts: str = "", local_ct: str = "") -> Optional[tuple]:
        """Pull only when the remote (ver, ts, ct) beats the local tuple.

        The ct component is the deterministic tie-break for equal
        (ver, ts) divergent writes; pass the local envelope's ct for
        an exact comparison. The remote envelope is schema-validated
        before any comparison, and authenticated before its payload
        is returned.
        """
        _check_name(record_id, "record id")
        if not _is_int(local_version) or not 0 <= local_version <= _VERSION_MAX:
            raise SyncError("local_version must be a non-negative integer")
        if local_ts != "":
            _check_ts(local_ts, "local_ts")
        if not isinstance(local_ct, str):
            raise SyncError("local_ct must be a string")
        if local_ct:
            _b64d(local_ct, "local_ct", max_bytes=PAYLOAD_MAX_BYTES + 16)
        envelope = self._store_get(record_id)
        _validate_envelope(envelope)
        if envelope["ns"] != self.namespace or envelope["id"] != record_id:
            raise IntegrityError("envelope does not match the requested record")
        if (envelope["ver"], envelope["ts"], envelope["ct"]) <= (
            local_version, local_ts, local_ct
        ):
            return None
        payload = decrypt_record(
            self.passphrase, envelope,
            expect_namespace=self.namespace, expect_record_id=record_id,
        )
        return payload, envelope["ver"], envelope["ts"]
