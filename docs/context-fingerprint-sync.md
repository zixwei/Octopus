# Context knowledge-fingerprint incremental sync

Card: Crosswalk #cu57vx. Idea source only: the fingerprint-delta
mechanism discussed from ldjx7/multi-agent-account-manager
(Apache-2.0) in Crosswalk #og4xmu; this is a clean re-implementation,
no code copied.

## Problem

Every group-chat dispatch and every shared-context read used to ship
the whole shared context again. In a long multi-round collaboration
that is mostly identical bytes, paid for in tokens each round.

## Protocol

- `GET /group-chats/{id}/shared-context` now also returns
  `schema_version`, `acl_version`, per-entry `fingerprints`
  (`{entry_id: sha256}`) and `manifest_fingerprint`.
- `POST /group-chats/{id}/shared-context/sync` takes the client's
  cache state `{known, known_manifest_fingerprint, known_version,
  known_acl_version}` and returns only entries whose fingerprint
  differs, `removed_entry_ids`, the current fingerprint manifest and
  `stats` (hit rate, baseline vs delta bytes and estimated tokens).

A fingerprint is SHA-256 over the schema version, the server-derived
scope (tenant + chat + ACL version) and every mutable entry field
(id, text, author, created_at). The ACL version hashes the current
member set, so any membership change changes every fingerprint.

## Safety rules

- A fingerprint is a cache key, never authorization or an integrity
  proof. The server re-checks membership before any delta logic:
  non-members and other tenants get the same 404 as an unknown chat,
  even when presenting an exact manifest.
- The server recomputes every fingerprint itself; client-supplied
  hashes only decide what the client claims to already hold.
- Doubt means full sync (`full_sync=true` with a reason): malformed
  `known`, malformed or inconsistent manifest (collision injection),
  a known version from the future, or an ACL version change.
- Revoked members get 404; clients must clear cached context for a
  chat on 404 or `full_sync`.
- Fingerprints contain no entry text or credentials. Entry text only
  ever travels on the existing authenticated Hub channel; this
  protocol adds no new plaintext path.

## Token accounting

`stats.baseline_bytes` is the canonical JSON size of the full entry
list plus manifest; `delta_bytes` is the same for the delta actually
sent. Estimated tokens are bytes/4, documented as a rough comparator;
raw byte counts are authoritative and recomputable from the response.
`tests/test_context_fingerprint_sync.py` pins a fixed corpus
(20 entries, 10 append-and-sync rounds) where total delta bytes must
stay under half of total baseline bytes.

## Unknown

Real-device and cloud-Hub behaviour are UNKNOWN until the next
release and a Hub rolling update; this change is additive and the
old full-read route keeps its exact entry payload.
