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

Conflict handling is last-writer-wins on (ver, ts): push() reads the
current remote envelope and writes ver+1, pull_if_newer() only accepts
a remote envelope whose (ver, ts) is strictly greater than the local
one. For a small fleet this is deliberately simpler than vector
clocks; concurrent writes to the same record resolve to the later
push, which callers can detect because ver jumps by more than one.
"""
import base64
import binascii
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENVELOPE_VERSION = 1
KDF_NAME = "pbkdf2-sha256"
# OWASP-recommended PBKDF2-HMAC-SHA256 iteration count. Stored per
# envelope (and authenticated via AAD) so it can rise over time.
KDF_ITERATIONS = 600_000
SALT_BYTES = 16
KEY_BYTES = 32  # AES-256
NONCE_BYTES = 12  # 96-bit GCM nonce
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
PAYLOAD_MAX_BYTES = 1024 * 1024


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


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text, field: str) -> bytes:
    if not isinstance(text, str):
        raise MalformedEnvelopeError(f"envelope field {field} is not text")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise MalformedEnvelopeError(f"envelope field {field} is not base64") from exc


def _check_name(value, field: str) -> str:
    if not isinstance(value, str) or not NAME_PATTERN.match(value):
        raise MalformedEnvelopeError(f"invalid {field}: {value!r}")
    return value


def new_salt() -> bytes:
    return os.urandom(SALT_BYTES)


def derive_key(passphrase: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    """Derive the 32-byte AES-256 key from the owner's passphrase."""
    if not passphrase:
        raise SyncError("passphrase must not be empty")
    if len(salt) < SALT_BYTES:
        raise SyncError("salt is too short")
    if iterations < 1:
        raise SyncError("iterations must be positive")
    return hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_BYTES
    )


def _aad(meta: dict) -> bytes:
    # Canonical encoding of every metadata field, so any relay-side
    # edit to routing, version, timestamp, or KDF parameters breaks
    # authentication instead of silently taking effect.
    return json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _meta_of(envelope: dict) -> dict:
    return {k: envelope[k] for k in ("v", "ns", "id", "ver", "ts", "kdf")}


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
    _check_name(namespace, "namespace")
    _check_name(record_id, "record id")
    if not isinstance(payload, dict):
        raise SyncError("payload must be a JSON object (dict)")
    if not isinstance(version, int) or version < 1:
        raise SyncError("version must be a positive integer")
    plaintext = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(plaintext) > PAYLOAD_MAX_BYTES:
        raise SyncError("payload exceeds the 1 MiB sync limit")
    salt = new_salt() if salt is None else salt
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
    if not isinstance(envelope, dict):
        raise MalformedEnvelopeError("envelope is not a JSON object")
    for field in ("v", "ns", "id", "ver", "ts", "kdf", "nonce", "ct"):
        if field not in envelope:
            raise MalformedEnvelopeError(f"envelope is missing field {field}")
    if envelope["v"] != ENVELOPE_VERSION:
        raise UnsupportedVersionError(f"unsupported envelope version {envelope['v']!r}")
    _check_name(envelope["ns"], "namespace")
    _check_name(envelope["id"], "record id")
    if expect_namespace is not None and envelope["ns"] != expect_namespace:
        raise IntegrityError("envelope namespace does not match the requested record")
    if expect_record_id is not None and envelope["id"] != expect_record_id:
        raise IntegrityError("envelope record id does not match the requested record")
    if not isinstance(envelope["ver"], int) or envelope["ver"] < 1:
        raise MalformedEnvelopeError("envelope ver is not a positive integer")
    kdf = envelope["kdf"]
    if not isinstance(kdf, dict) or not {"name", "iter", "salt"} <= set(kdf):
        raise MalformedEnvelopeError("envelope kdf block is incomplete")
    if kdf["name"] != KDF_NAME:
        raise UnsupportedVersionError(f"unsupported kdf {kdf['name']!r}")
    salt = _b64d(kdf["salt"], "kdf.salt")
    nonce = _b64d(envelope["nonce"], "nonce")
    ct = _b64d(envelope["ct"], "ct")
    if len(nonce) != NONCE_BYTES:
        raise MalformedEnvelopeError("envelope nonce has the wrong length")
    key = derive_key(passphrase, salt, int(kdf["iter"]))
    try:
        plaintext = AESGCM(key).decrypt(nonce, ct, _aad(_meta_of(envelope)))
    except InvalidTag as exc:
        raise IntegrityError(
            "decryption failed: wrong passphrase or tampered envelope"
        ) from exc
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntegrityError("decrypted payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise IntegrityError("decrypted payload is not a JSON object")
    return payload


class BlobStore(Protocol):
    """Transport-agnostic envelope storage.

    Adapters move opaque envelope JSON only; none of them ever sees a
    passphrase, a key, or plaintext.
    """

    def put(self, namespace: str, record_id: str, envelope: dict) -> None: ...

    def get(self, namespace: str, record_id: str) -> dict: ...

    def list_ids(self, namespace: str) -> Iterable[str]: ...


def _blob_name(namespace: str, record_id: str) -> str:
    _check_name(namespace, "namespace")
    _check_name(record_id, "record id")
    return f"{namespace}--{record_id}.json"


class MemoryBlobStore:
    """In-process store, for tests and the embedded Hub."""

    def __init__(self):
        self._blobs = {}

    def put(self, namespace, record_id, envelope):
        self._blobs[_blob_name(namespace, record_id)] = json.loads(json.dumps(envelope))

    def get(self, namespace, record_id):
        try:
            return json.loads(json.dumps(self._blobs[_blob_name(namespace, record_id)]))
        except KeyError:
            raise RecordNotFoundError(f"no record {namespace}/{record_id}") from None

    def list_ids(self, namespace):
        prefix = f"{namespace}--"
        return sorted(
            name[len(prefix):-len(".json")]
            for name in self._blobs
            if name.startswith(prefix)
        )


class LocalDirBlobStore:
    """Directory store: a LAN share, a synced folder, a USB stick.

    Writes are atomic (temp file + rename in the same directory) so a
    reader never observes a half-written envelope.
    """

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, namespace, record_id, envelope):
        target = self.root / _blob_name(namespace, record_id)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(envelope), encoding="utf-8")
        os.replace(tmp, target)

    def get(self, namespace, record_id):
        target = self.root / _blob_name(namespace, record_id)
        if not target.is_file():
            raise RecordNotFoundError(f"no record {namespace}/{record_id}")
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StoreError(f"cannot read {target.name}: {exc}") from exc

    def list_ids(self, namespace):
        prefix = f"{namespace}--"
        return sorted(
            p.name[len(prefix):-len(".json")]
            for p in self.root.glob(f"{prefix}*.json")
        )


class WebDavBlobStore:
    """WebDAV store (Nextcloud, a NAS, any RFC 4918 server).

    The server only ever receives envelope JSON: ciphertext plus the
    routing metadata documented at the top of this module.
    """

    def __init__(self, base_url: str, username: Optional[str] = None,
                 password: Optional[str] = None, timeout: float = 30.0):
        import httpx  # lazy: only WebDAV users pay the import

        auth = (username, password) if username is not None else None
        # trust_env=False: never route envelope traffic (or the
        # WebDAV credentials) through a proxy from the environment.
        self._client = httpx.Client(
            base_url=base_url.rstrip("/") + "/", auth=auth, timeout=timeout,
            trust_env=False,
        )

    def _request(self, method, name, **kwargs):
        import httpx

        try:
            resp = self._client.request(method, name, **kwargs)
        except httpx.HTTPError as exc:
            raise StoreError(f"webdav {method} {name} failed: {exc}") from exc
        return resp

    def put(self, namespace, record_id, envelope):
        name = _blob_name(namespace, record_id)
        resp = self._request("PUT", name, content=json.dumps(envelope).encode("utf-8"),
                             headers={"Content-Type": "application/json"})
        if resp.status_code not in (200, 201, 204):
            raise StoreError(f"webdav PUT {name} -> {resp.status_code}")

    def get(self, namespace, record_id):
        name = _blob_name(namespace, record_id)
        resp = self._request("GET", name)
        if resp.status_code == 404:
            raise RecordNotFoundError(f"no record {namespace}/{record_id}")
        if resp.status_code != 200:
            raise StoreError(f"webdav GET {name} -> {resp.status_code}")
        try:
            return resp.json()
        except ValueError as exc:
            raise StoreError(f"webdav GET {name} returned non-JSON") from exc

    def list_ids(self, namespace):
        # Minimal PROPFIND: Depth 1 on the collection, parse hrefs.
        resp = self._request(
            "PROPFIND", "", headers={"Depth": "1"},
            content=b'<?xml version="1.0"?><propfind xmlns="DAV:"><prop><displayname/></prop></propfind>',
        )
        if resp.status_code not in (200, 207):
            raise StoreError(f"webdav PROPFIND -> {resp.status_code}")
        prefix = f"{namespace}--"
        ids = []
        for href in re.findall(r"<[^:>]*:?href>([^<]+)</[^:>]*:?href>", resp.text):
            name = href.rstrip("/").rsplit("/", 1)[-1]
            if name.startswith(prefix) and name.endswith(".json"):
                ids.append(name[len(prefix):-len(".json")])
        return sorted(ids)


class SyncClient:
    """Push/pull one namespace over any BlobStore, last-writer-wins."""

    def __init__(self, store: BlobStore, passphrase: str, namespace: str,
                 salt: Optional[bytes] = None, iterations: int = KDF_ITERATIONS):
        _check_name(namespace, "namespace")
        self.store = store
        self.passphrase = passphrase
        self.namespace = namespace
        # One salt per sync space: every record in the namespace
        # derives the same key, so a second device only needs the
        # passphrase plus any one envelope to join.
        self.salt = salt if salt is not None else new_salt()
        self.iterations = iterations

    def push(self, record_id: str, payload: dict) -> dict:
        """Encrypt and store payload as the next version of record_id."""
        try:
            current = self.store.get(self.namespace, record_id)
            next_version = int(current.get("ver", 0)) + 1
            salt = _b64d(current["kdf"]["salt"], "kdf.salt")
            iterations = int(current["kdf"]["iter"])
        except RecordNotFoundError:
            next_version, salt, iterations = 1, self.salt, self.iterations
        envelope = encrypt_record(
            self.passphrase, self.namespace, record_id, payload,
            version=next_version, salt=salt, iterations=iterations,
        )
        self.store.put(self.namespace, record_id, envelope)
        return envelope

    def pull(self, record_id: str) -> tuple:
        """Return (payload, version, updated_at) for record_id."""
        envelope = self.store.get(self.namespace, record_id)
        payload = decrypt_record(
            self.passphrase, envelope,
            expect_namespace=self.namespace, expect_record_id=record_id,
        )
        return payload, envelope["ver"], envelope["ts"]

    def pull_if_newer(self, record_id: str, local_version: int,
                      local_ts: str = "") -> Optional[tuple]:
        """Pull only when the remote (ver, ts) beats the local pair."""
        envelope = self.store.get(self.namespace, record_id)
        if (envelope["ver"], envelope["ts"]) <= (local_version, local_ts):
            return None
        payload = decrypt_record(
            self.passphrase, envelope,
            expect_namespace=self.namespace, expect_record_id=record_id,
        )
        return payload, envelope["ver"], envelope["ts"]
