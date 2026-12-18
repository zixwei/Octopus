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

The envelope schema is exact: unknown top-level or `kdf` fields are
rejected (no silent forward-compat ignoring; a future format bumps
`v`), `v`/`ver`/`iter` must be real ints (bool/str/float rejected),
`ts` must be ISO-8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`), and base64url
fields must be canonical unpadded encodings. Every envelope read from
a store is schema-validated before any field is used for comparison,
adoption, or AAD construction, on every entry path (`decrypt_record`,
`push`, `pull`, `pull_if_newer`).

Resource caps are checked before key derivation or large allocation,
so a forged envelope cannot hang or exhaust the client: `iter` at
most 2,000,000, decoded salt 16-64 bytes, decoded `ct` at most
1 MiB payload + 16-byte tag, whole-envelope JSON at most 2 MiB on every store read path
(`get`, CAS current-envelope read, WebDAV GET; PROPFIND listings
stream under an 8 MiB / 50,000-id cap). Duplicate JSON keys,
deeply nested plants, and giant integer literals in stored JSON
fail typed, never as raw parser errors.

`push` authenticates the current remote envelope (decrypts it) before
adopting its version or KDF parameters; a forged current envelope
raises `IntegrityError` and nothing is written. Adopted iterations
are `max(current, client floor)`, so a relay can never force future
writes below the client's configured strength.

## Stores

`BlobStore` is the transport seam; adapters move opaque envelope
JSON only:

- `MemoryBlobStore` -- tests, embedded Hub.
- `LocalDirBlobStore` -- LAN share / synced folder, atomic writes
  (unique temp file per put + rename; `OSError` surfaces as
  `StoreError`).
- `WebDavBlobStore` -- any RFC 4918 server (Nextcloud, NAS) over
  httpx, `trust_env=False` so credentials never ride an env proxy.
  HTTPS is required so basic-auth credentials never travel in
  plaintext; `allow_http=True` exists only for trusted local test
  servers.

Blob names length-prefix the encoded namespace
(`{len(enc(ns))}-{enc(ns)}--{enc(id)}.json`) because names may
contain `--`: a plain `{ns}--{id}` separator made `a--b`/`c` and
`a`/`b--c` collide and silently overwrite each other. The encoding
(`_` -> `__`, uppercase `X` -> `_x`, other allowed characters
literal) is case-safe: encoded names are all lowercase, so `Fleet`
and `fleet` stay distinct files on case-insensitive filesystems
(NTFS, APFS-default, exFAT). Lowercase names encode to themselves.
Combined encoded names over 255 bytes are rejected typed. This
renames blobs versus earlier drafts of this library; nothing was
wired to Hub routes yet, so there is no deployed data to migrate.

AAD recipe (pinned for interop): the UTF-8 bytes of
`json.dumps(meta, sort_keys=True, separators=(",", ":"))` where
`meta` is exactly `{v, ns, id, ver, ts, kdf}` from the envelope.

## Conflicts

Last-writer-wins on `(ver, ts, ct)`. `SyncClient.push` reads and
authenticates the current remote envelope and writes `ver + 1`;
`pull_if_newer` accepts only a strictly greater `(ver, ts, ct)`
tuple, so two divergent writes with equal `(ver, ts)` still resolve
deterministically by ciphertext (pass the local envelope's `ct` as
`local_ct` for an exact comparison). Deliberately simpler than vector
clocks for a small fleet.

Concurrency guarantee, stated exactly: `MemoryBlobStore` supports
atomic `compare_and_put`; `LocalDirBlobStore` serializes writers
with an OS file lock (`.e2e-sync.lock` in the store directory,
flock / msvcrt) around `put` and `compare_and_put`'s
read-check-write, so concurrent pushes from multiple instances or
processes on one host -- or on a share that honors file locking --
cannot silently lose an acknowledged write: the loser retries on
the winner's version (bounded with jittered backoff, then
`StoreError`). A synced folder replicated between devices does
not propagate locks, so cross-device pushes through replication
remain last-writer-wins with a loss window until replication
settles; `push`'s verify-after-write narrows but cannot close
that window. Stores without CAS
(WebDAV) get a bounded verify-and-retry: re-check before writing and
verify after, retrying if another write landed. That narrows the
race window but cannot fully close it -- two truly simultaneous
WebDAV pushes can still resolve to whichever PUT lands last, visible
afterwards as a version that does not include the loser's payload.
Callers that need stronger guarantees should serialize pushes per
record or use a CAS-capable store.

## Threat model notes

- The store can suppress or roll back records. A client that persists
  the highest `(ver, ts, ct)` it has seen detects rollback via
  `pull_if_newer`; a fresh device joining with no local state cannot
  distinguish an old authentic envelope from the latest one. That is
  inherent without a trusted anchor (signed checkpoint, transparency
  log) and is not solved here.
- One salt per namespace means one derived key per namespace, with a
  fresh random 96-bit nonce per encryption. Per NIST SP 800-38D
  random-nonce guidance, a single key should stay well under ~2^32
  encryptions; a fleet namespace will not approach that, but salt /
  passphrase rotation is the remedy if a namespace ever grows large,
  and rotation also bounds the value of a leaked passphrase. (Direct
  `encrypt_record` calls use a fresh random salt per envelope unless
  one is passed, so they do not share a key.)
- PBKDF2-HMAC-SHA256 at 600,000 iterations is the current floor;
  Argon2id would be stronger long-term and can arrive as a new
  `kdf.name` under a future envelope version.

## Failure modes

Typed exceptions, never partial plaintext: `IntegrityError` (wrong
passphrase, tampering, AAD mismatch), `MalformedEnvelopeError`
(missing/undecodable/oversized fields), `UnsupportedVersionError`
(unknown envelope version, KDF, or iteration count above the cap),
`RecordNotFoundError`, `StoreError` (transport, lost write races).
Caller-side type errors (passphrase, payload, iterations, salt,
timestamps) also raise `SyncError`, never raw `TypeError`/`ValueError`.
That includes the rejection path itself: error messages never
interpolate a raw caller/remote integer (a 5,000-digit `iter`/`v`
would crash string conversion past Python's int-string limit), and
store constructors wrap URL/port/timeout and root-path failures as
`SyncError`/`StoreError` (WebDAV timeouts are capped at 3600 s). A
non-regular file (FIFO, device, directory) planted as a blob fails
typed instead of blocking the read, and waiting for the LocalDir
store lock is bounded (10 s, then `StoreError`).

## Not yet done

- Hub routes / UI wiring and passphrase entry UX.
- Key rotation and multi-device revocation.
- Real WebDAV server interoperability test (mock transport only).
