# E2E encrypted sync

Status: envelope + blob-store library (`fleet-kit/app/e2e_sync.py`),
not yet wired into Hub routes. Concept borrowed at the idea level
only (AES-256-GCM payloads over LAN / zero-knowledge relay / WebDAV);
the implementation is original Octopus code.

## What it gives us

Any Octopus client can sync a JSON record through storage it does not
trust -- a LAN share, a relay server, a WebDAV account -- while that
storage only ever sees ciphertext. The passphrase and the derived key
never leave the client.

## Envelope (version 1)

| Field | Meaning | Visible to relay |
|---|---|---|
| `v` | envelope format version | yes |
| `ns` | sync namespace (routing) | yes |
| `id` | record id (routing) | yes |
| `ver` | monotonic per-record version | yes |
| `ts` | ISO-8601 UTC updated_at | yes |
| `kdf` | `{name, iter, salt}` PBKDF2-HMAC-SHA256 parameters | yes (salt is not secret) |
| `nonce` | base64url 96-bit random nonce | yes |
| `ct` | base64url AES-256-GCM ciphertext + tag | ciphertext only |

All metadata fields are bound into the GCM additional authenticated
data, so a relay cannot move a ciphertext to another record, replay
it under a higher `ver`, fake a fresher `ts`, or downgrade the KDF
iteration count without decryption failing. Key derivation is
PBKDF2-HMAC-SHA256 at 600,000 iterations (OWASP), 16-byte salt,
32-byte key. Carrying the KDF block in the envelope means a second
device joins with the passphrase alone.

## Stores

`BlobStore` is the transport seam; adapters move opaque envelope
JSON only:

- `MemoryBlobStore` -- tests, embedded Hub.
- `LocalDirBlobStore` -- LAN share / synced folder, atomic writes.
- `WebDavBlobStore` -- any RFC 4918 server (Nextcloud, NAS) over
  httpx, `trust_env=False` so credentials never ride an env proxy.

## Conflicts

Last-writer-wins on `(ver, ts)`. `SyncClient.push` reads the current
remote envelope and writes `ver + 1`; `pull_if_newer` accepts only a
strictly greater `(ver, ts)`. Deliberately simpler than vector
clocks for a small fleet; a concurrent write shows up as a version
jump greater than one.

## Failure modes

Typed exceptions, never partial plaintext: `IntegrityError` (wrong
passphrase, tampering, AAD mismatch), `MalformedEnvelopeError`
(missing/undecodable fields), `UnsupportedVersionError` (unknown
envelope version or KDF), `RecordNotFoundError`, `StoreError`
(transport).

## Not yet done

- Hub routes / UI wiring and passphrase entry UX.
- Key rotation and multi-device revocation.
- Real WebDAV server interoperability test (mock transport only).
