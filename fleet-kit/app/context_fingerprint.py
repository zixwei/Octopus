"""Context knowledge-fingerprint incremental sync (card #cu57vx).

Mechanism re-implemented from the idea discussed in Crosswalk
#og4xmu (source of the idea only: ldjx7/multi-agent-account-manager,
Apache-2.0; no code copied).

A fingerprint is a SHA-256 over the schema version, the
server-derived scope (tenant + chat + ACL version) and every mutable
field of one shared-context entry. It is a cache key, never an
authorization or integrity proof: the server re-checks membership
(ACL) on every sync before returning any entry text, and recomputes
every fingerprint itself. A client that presents a matching
fingerprint for content it does not hold only hurts itself; a client
without read permission gets the same 404 as an unknown chat,
fingerprint hit or not.

Any doubt falls back to a full sync: malformed ``known`` maps,
manifest/known inconsistency (collision injection), a known version
from the future, or an ACL version change (member added/removed)
all return every entry with ``full_sync=True`` and a reason, so the
client can drop its cache and rebuild. Revoked members never reach
the delta logic at all (404), and clients must clear cached context
for a chat on 404 or ``full_sync``.
"""
import hashlib
import json
import math
import re

from app.messaging import clean_surrogates_deep

SCHEMA_VERSION = 1
KNOWN_MAX_ENTRIES = 1000
KNOWN_KEY_MAX_LENGTH = 128
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")


def _canonical(value):
    return json.dumps(clean_surrogates_deep(value), ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))


def _sha256(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def acl_version(tenant_id, chat_id, member_ids):
    """Version of the permission domain. Any membership change bumps
    it, which changes every entry fingerprint and forces remaining
    members through one full resync instead of trusting a cache built
    under a different ACL."""
    return _sha256({
        "schema": SCHEMA_VERSION,
        "tenant_id": tenant_id,
        "chat_id": chat_id,
        "members": sorted(member_ids),
    })


def entry_fingerprint(tenant_id, chat_id, acl, entry):
    return _sha256({
        "schema": SCHEMA_VERSION,
        "tenant_id": tenant_id,
        "chat_id": chat_id,
        "acl_version": acl,
        "entry": {
            "entry_id": entry.get("entry_id"),
            "text": entry.get("text"),
            "author_agent_id": entry.get("author_agent_id"),
            "created_at": entry.get("created_at"),
        },
    })


def manifest_fingerprint(tenant_id, chat_id, acl, version, fingerprints):
    return _sha256({
        "schema": SCHEMA_VERSION,
        "tenant_id": tenant_id,
        "chat_id": chat_id,
        "acl_version": acl,
        "version": version,
        "entries": sorted(fingerprints.items()),
    })


def _valid_known(known):
    if not isinstance(known, dict) or len(known) > KNOWN_MAX_ENTRIES:
        return False
    for key, value in known.items():
        if not isinstance(key, str) or not key or len(key) > KNOWN_KEY_MAX_LENGTH:
            return False
        if not isinstance(value, str) or not _FINGERPRINT_RE.match(value):
            return False
    return True


def _bytes(value):
    return len(_canonical(value).encode("utf-8"))


def _est_tokens(byte_count):
    # Documented rough estimate (bytes/4), only for comparing full
    # vs delta on the same corpus; raw byte counts are authoritative.
    return math.ceil(byte_count / 4)


def sync_delta(tenant_id, chat_id, acl, version, entries, known,
               known_manifest=None, known_version=None,
               known_acl_version=None):
    """Pure delta computation. Caller must have already passed the
    ACL check for this tenant/chat; this function never decides who
    may read, it only decides what an authorized reader still needs.
    """
    fingerprints = {}
    for entry in entries:
        entry_id = entry.get("entry_id")
        if isinstance(entry_id, str) and entry_id:
            fingerprints[entry_id] = entry_fingerprint(
                tenant_id, chat_id, acl, entry)
    manifest = manifest_fingerprint(
        tenant_id, chat_id, acl, version, fingerprints)

    reason = None
    if known is None:
        known = {}
    if not _valid_known(known):
        reason = "malformed_known"
        known = {}
    elif known_acl_version is not None and known_acl_version != acl:
        reason = "acl_changed"
    elif known_version is not None and (
            not isinstance(known_version, int)
            or isinstance(known_version, bool)
            or known_version < 0 or known_version > version):
        reason = "stale_or_future_version"
    elif known_manifest is not None:
        if not isinstance(known_manifest, str) or not _FINGERPRINT_RE.match(
                known_manifest):
            reason = "malformed_manifest"
        elif known_manifest == manifest and known != fingerprints:
            # Manifest claims identical state but the per-entry map
            # disagrees: collision / forged cache state. Never trust
            # the delta, rebuild from full.
            reason = "manifest_inconsistent"
        elif known_manifest != manifest and known == fingerprints and fingerprints:
            reason = "manifest_inconsistent"

    current_ids = set(fingerprints)
    removed = sorted(set(known) - current_ids)
    if reason is not None:
        delta = list(entries)
        hits = 0
    else:
        # Entries without a usable id (legacy/poisoned rows) can never
        # be cache hits: always send them rather than dropping them
        # from the delta on a None == None comparison.
        delta = [e for e in entries
                 if e.get("entry_id") not in fingerprints
                 or known.get(e.get("entry_id")) != fingerprints.get(
                     e.get("entry_id"))]
        hits = len(entries) - len(delta)

    baseline_bytes = _bytes({"entries": entries, "fingerprints": fingerprints})
    delta_bytes = _bytes({"entries": delta, "removed_entry_ids": removed,
                          "fingerprints": fingerprints})
    return {
        "chat_id": chat_id,
        "version": version,
        "schema_version": SCHEMA_VERSION,
        "acl_version": acl,
        "manifest_fingerprint": manifest,
        "full_sync": reason is not None,
        "reason": reason,
        "entries": delta,
        "removed_entry_ids": removed,
        "fingerprints": fingerprints,
        "stats": {
            "total_entries": len(entries),
            "delta_entries": len(delta),
            "cache_hits": hits,
            "hit_rate": (hits / len(entries)) if entries else 1.0,
            "baseline_bytes": baseline_bytes,
            "delta_bytes": delta_bytes,
            "baseline_est_tokens": _est_tokens(baseline_bytes),
            "delta_est_tokens": _est_tokens(delta_bytes),
        },
    }
