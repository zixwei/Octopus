"""External account quota sync + smart account switching.

Idea borrowed (not code) from multi-agent account managers: keep a
fresh remaining-quota snapshot per agent account and, all else equal,
prefer the account with the most quota left. Octopus only *syncs*
snapshots that the tenant obtained through an official or otherwise
authorized interface (official API, official dashboard export, an
authorized connector, or a manually verified reading). This module
never calls a provider, never reverse-engineers a private interface,
and never stores credentials: rows carrying secret-shaped fields
(at any nesting depth, password aliases pwd/passphrase and a bare
key segment included) or secret-shaped values in stored text
fields (AWS AKIA/ASIA ids and credential words anywhere in a ref
with a digit/entropy suffix included) are rejected outright. A
secret-shaped stored value found on read (pre-fix/direct-DB row)
is degraded and redacted, never echoed.

Freshness rules (unknown stays unknown, never guessed):
- A snapshot older than the TTL (env OCTOPUS_QUOTA_TTL_HOURS, default
  24h, clamped to 1..720h) is stale: shown with its age, excluded
  from scoring/picking.
- A snapshot observed before its reset_at, read after that reset, is
  stale for the same reason: the quota reset, the new remainder is
  unknown until the next sync.
- No snapshot at all -> status "unknown", no bonus, no penalty.
- A fresh snapshot at zero -> "exhausted": the agent is moved out of
  the recommendation list into blocked_by_quota (smart switch away),
  still visible to the coordinator, who approves every dispatch.
- A stored row whose values fail validation on read (ratio not a
  finite number in [0, 1], bad amounts, unparseable timestamps) is
  fail-closed: status "unknown" with degraded=true and an error
  reason, never fresh/pickable/bonus-bearing, and never a 500.

Timestamp rules:
- observed_at/reset_at are ISO timestamps; an explicit offset is
  recommended. A naive or date-only timestamp is interpreted as UTC
  (documented, for compatibility with dashboard exports).
- An older observed_at never overwrites a newer snapshot, including
  under concurrent syncs (conditional upsert inside BEGIN IMMEDIATE).
  Equal observed_at: the later sync wins (last writer wins), so a
  corrected reading at the same instant can replace the first one.

Audit note: only the latest snapshot per account is retained, with
its source/observed_at/synced_at; there is no actor/history/
rejection log yet (recorded limitation, see PR #303 review M6).
"""
import math
import os
import re
from datetime import datetime, timedelta, timezone

from app import storage as db

SOURCES = ("official_api", "official_dashboard_export",
           "authorized_connector", "manual_verified")
MAX_ROWS = 200
MAX_AMOUNT = 10 ** 15
MAX_TEXT = 128
FUTURE_SKEW = timedelta(minutes=5)
# Matched against separator-normalized keys (lowercase, all
# non-alphanumerics stripped), so api_key / api-key / x-api-key
# spellings all collapse to a form containing "apikey". Bare "auth"
# is deliberately not a substring hint (it false-positived the
# innocuous field "author"); auth/oauth spellings are covered by
# the explicit hints below plus the exact-segment rule in
# _secret_shaped_key, which also catches the short aliases "key"
# and "auth" as whole key segments (meta.key, my_key, auth) without
# rejecting "monkey" or "author".
_SECRET_HINTS = ("token", "secret", "password", "passwd",
                 "passphrase", "passcode", "pwd", "cookie",
                 "apikey", "credential", "bearer", "privatekey",
                 "session", "accesskey", "secretkey", "signingkey",
                 "encryptionkey", "masterkey", "oauth",
                 "authorization", "authentication", "authenticator",
                 "authkey")
_SECRET_KEY_SEGMENTS = {"key", "keys", "auth"}
# Strong secret shapes rejected anywhere in a row's string values,
# even under innocuous keys (nothing nested is persisted, but the
# sync contract is "no credentials accepted", not "not stored").
_SECRET_VALUE_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+\S+"),
    re.compile(r"(?i)-----begin [a-z ]*private key-----"),
    re.compile(r"\b(?:sk|rk|pk)[-_](?:live|test|proj)?[-_]?[A-Za-z0-9]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS key ids
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
               r"\.[A-Za-z0-9_-]{4,}"),  # JWT shape
    # Credential assignments, including stringified JSON such as
    # '{"password": "hunter2"}' (optional quote/backslash around
    # the key name) hiding in an otherwise discarded field.
    re.compile(r"(?i)\\?[\"']?\b(?:api[_-]?key|access[_-]?token"
               r"|refresh[_-]?token|token|secret|password|passwd"
               r"|passphrase|passcode|pwd|cookie|credential"
               r"|authorization|auth|oauth|bearer"
               r"|session(?:[_-]?id)?|private[_-]?key|key)"
               r"\b\\?[\"']?\s*[:=]"),
)
_UUID_RE = re.compile(
    r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_MAX_SCAN_DEPTH = 32


def _now():
    return datetime.now(timezone.utc)


def _ttl():
    """Snapshot TTL; env value clamped to 1..720 hours."""
    try:
        hours = float(os.environ.get("OCTOPUS_QUOTA_TTL_HOURS", "") or 24)
    except (ValueError, OverflowError):
        hours = 24.0
    if not math.isfinite(hours):
        hours = 24.0
    return timedelta(hours=max(1.0, min(720.0, hours)))


def _parse_ts(value):
    """Parse an ISO timestamp; naive/date-only means UTC (see module
    docstring). Returns an aware datetime or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text[-1:] in ("Z", "z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _fmt_ts(dt):
    """Fixed-width UTC form: lexicographic order == instant order."""
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _amount_ok(value):
    # Bound before isfinite: isfinite(10**400) raises OverflowError.
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= MAX_AMOUNT
            and math.isfinite(value))


def _normalized_key(key):
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _segments(text):
    """Word segments of an identifier/ref: camelCase and any
    non-alphanumeric separator split, lowercased."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(text))
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return [seg.lower() for seg in re.split(r"[^A-Za-z0-9]+", spaced)
            if seg]


def _secret_shaped_key(key):
    if any(hint in _normalized_key(key) for hint in _SECRET_HINTS):
        return True
    return any(seg in _SECRET_KEY_SEGMENTS
               for seg in _segments(key))


# Credential words screened anywhere inside a stored text field
# (account_ref/provider/unit), not only as a prefix: a ref like
# my-token-value-12345678 or acct-apikey-12345678 is refused when
# the credential word carries a digit/entropy suffix. A bare
# descriptive use with no such suffix (secret-manager) stays
# allowed.
_CREDENTIAL_WORDS = {"token", "secret", "apikey", "password",
                     "passwd", "passphrase", "passcode", "pwd",
                     "credential", "credentials", "bearer",
                     "session", "auth", "cookie", "privatekey",
                     "accesskey", "key"}


def _infix_credential(text):
    segments = _segments(text)
    for i, seg in enumerate(segments):
        pair = (seg in ("api", "private", "access")
                and i + 1 < len(segments)
                and segments[i + 1] == "key")
        # Concatenated form with digits glued on: token12345678,
        # mysecret1234. (tokenizer123 is not matched: the word is
        # not digit-adjacent.)
        glued = re.search(
            r"(?:token|secret|apikey|password|passwd|credential"
            r"|bearer|session)\d", seg) is not None
        if seg not in _CREDENTIAL_WORDS and not pair and not glued:
            continue
        suffix = segments[i + 2 if pair else i + 1:]
        if any(c.isdigit() for c in text):
            return True
        if any(len(s) >= 8 for s in suffix):
            return True  # entropy-shaped suffix, no digit needed
    return False


def _word_structured_ref(text):
    """Descriptive hyphenated/underscored ref made of plain words
    (Primary-Production-Account-For-Team-Alpha-01): exempt from
    the long mixed-case opaque-token heuristic. Segments must be
    lowercase, UPPERCASE, Capitalized, or pure digits; a segment
    mixing letters and digits or internal capitals is opaque."""
    if not re.fullmatch(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+){2,}",
                        text):
        return False
    segments = re.split(r"[-_]", text)
    return (any(seg.isalpha() and len(seg) >= 3 for seg in segments)
            and all(seg.isdigit()
                    or re.fullmatch(r"[a-z]+|[A-Z]+|[A-Z][a-z]+", seg)
                    for seg in segments))


def _secret_shaped_value(value, stored_field=False):
    """True if a string looks like a credential. Stored text fields
    (account_ref/provider/unit) get the stricter long-token heuristic
    on top of the strong patterns applied to every string value."""
    if not isinstance(value, str) or not value:
        return False
    if any(p.search(value) for p in _SECRET_VALUE_PATTERNS):
        return True
    if not stored_field:
        return False
    text = value.strip()
    if _UUID_RE.match(text):
        return False  # plain UUID account refs are identifiers, not keys
    if _infix_credential(text):
        return True  # credential word anywhere, digit/entropy suffix
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        return True  # hex digest/key shape
    if re.match(r"(?i)(?:tok|token|secret|key|auth|session|bearer)"
                r"[-_].{8,}$", text):
        return True  # credential-prefixed identifier shape
    if re.fullmatch(r"[A-Za-z0-9]{32,}", text):
        return True  # single-segment long opaque token shape
    if (len(text) >= 40
            and re.fullmatch(r"[A-Za-z0-9+/_=-]+", text)
            and any(c.isdigit() for c in text)
            and any(c.isupper() for c in text)
            and any(c.islower() for c in text)
            and not _word_structured_ref(text)):
        # Long mixed-case opaque shape; descriptive word-structured
        # hyphenated account refs stay allowed at any length.
        return True
    return False


def _scan_secrets(node, depth=0):
    """Recursive secret screen over keys and string values.
    Returns a rejection reason or None."""
    if depth > _MAX_SCAN_DEPTH:
        return "row nesting too deep"
    if isinstance(node, dict):
        for key, value in node.items():
            if _secret_shaped_key(key):
                return ("secret-shaped field refused: quota sync "
                        "never carries credentials")
            reason = _scan_secrets(value, depth + 1)
            if reason:
                return reason
    elif isinstance(node, (list, tuple)):
        for item in node:
            reason = _scan_secrets(item, depth + 1)
            if reason:
                return reason
    elif isinstance(node, str):
        if _secret_shaped_value(node):
            return ("secret-shaped value refused: quota sync "
                    "never carries credentials")
    return None


def ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS quota_snapshots (
            tenant_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            account_ref TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL,
            remaining REAL,
            quota_limit REAL,
            remaining_ratio REAL NOT NULL,
            unit TEXT NOT NULL DEFAULT '',
            reset_at TEXT,
            observed_at TEXT NOT NULL,
            synced_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, agent_id, account_ref)
        )"""
    )


def _validate(row, tenant_id, now):
    """Return (fields, reason). Exactly one of the two is set."""
    if not isinstance(row, dict):
        return None, "row must be an object"
    reason = _scan_secrets(row)
    if reason:
        return None, reason
    fields = {}
    for name in ("agent_id", "account_ref", "provider", "source", "unit"):
        value = row.get(name)
        if value is not None and not isinstance(value, str):
            return None, f"{name} must be a string"
        fields[name] = (value or "").strip()
        if len(fields[name]) > MAX_TEXT:
            return None, f"{name} too long"
    for name in ("account_ref", "provider", "unit"):
        if _secret_shaped_value(fields[name], stored_field=True):
            return None, (f"secret-shaped value refused in {name}: "
                          "quota sync never carries credentials")
    if not fields["agent_id"] or not fields["account_ref"]:
        return None, "missing agent_id/account_ref"
    if fields["source"] not in SOURCES:
        return None, (f"source {fields['source']!r} not in allowlist "
                      f"{list(SOURCES)}; only official/authorized "
                      "quota interfaces may sync")
    if db.get_agent(fields["agent_id"], tenant_id) is None:
        return None, "agent_id is not an agent of this tenant"
    remaining, limit, ratio = (row.get("remaining"), row.get("limit"),
                               row.get("remaining_ratio"))
    if ratio is not None:
        if not _amount_ok(ratio) or ratio > 1:
            return None, "remaining_ratio must be a number in [0, 1]"
        ratio = float(ratio)
    if remaining is not None and not _amount_ok(remaining):
        return None, "remaining must be a finite number >= 0"
    if limit is not None and (not _amount_ok(limit) or limit <= 0):
        return None, "limit must be a finite number > 0"
    if remaining is not None and limit is not None:
        if remaining > limit:
            return None, "remaining exceeds limit"
        derived = remaining / limit
        if ratio is not None and abs(ratio - derived) > 0.01:
            return None, "remaining_ratio disagrees with remaining/limit"
        ratio = derived
    if ratio is None:
        return None, ("need remaining_ratio, or remaining + limit; "
                      "unknown quota is not guessed")
    if (remaining is not None or limit is not None) and not fields["unit"]:
        return None, "unit required with remaining/limit amounts"
    observed = _parse_ts(row.get("observed_at"))
    if observed is None:
        return None, "observed_at must be an ISO timestamp"
    if observed > now + FUTURE_SKEW:
        return None, "observed_at is in the future"
    reset = None
    if row.get("reset_at") is not None:
        reset = _parse_ts(row.get("reset_at"))
        if reset is None:
            return None, "reset_at must be an ISO timestamp or null"
    fields.update({
        "remaining": float(remaining) if remaining is not None else None,
        "quota_limit": float(limit) if limit is not None else None,
        # Full precision: rounding to 6dp turned remaining=1 of
        # limit=1e15 into ratio 0.0 and a false "exhausted".
        "remaining_ratio": float(ratio),
        "observed_at": observed,
        "reset_at": reset,
    })
    return fields, None


def sync(tenant_id, rows, now=None):
    """Upsert quota snapshots. Tenant-admin only at the route layer:
    a snapshot moves dispatch ranking, so an agent key must never
    write its own (or a rival's) quota. Per-row rejection, never a
    500 for the batch; an older observed_at never overwrites a newer
    snapshot (out-of-order or concurrent syncs cannot rewind the
    truth); equal observed_at is last-writer-wins. `rows` must be a
    list: absent/non-list is a visible rejection, only an explicit
    empty list syncs zero rows. The result counts stale_synced:
    rows accepted but already stale at sync time (older than the
    TTL, or observed before a reset that has passed)."""
    now = now or _now()
    if not isinstance(rows, list):
        return {"synced": 0, "stale_ignored": 0, "stale_synced": 0,
                "rejected": [{"index": -1,
                              "reason": "rows must be a list"}]}
    if len(rows) > MAX_ROWS:
        return {"synced": 0, "stale_ignored": 0, "stale_synced": 0,
                "rejected": [{"index": -1,
                              "reason": f"at most {MAX_ROWS} rows"}]}
    # Validate before taking the write lock: validation reads agents
    # through a separate pooled connection.
    validated = []
    rejected = []
    for i, row in enumerate(rows):
        fields, reason = _validate(row, tenant_id, now)
        if reason:
            rejected.append({"index": i, "reason": reason})
        else:
            validated.append(fields)
    ttl = _ttl()
    synced = stale_ignored = stale_synced = 0
    with db.connect() as conn:
        # BEGIN IMMEDIATE serializes writers so the observed_at check
        # and the write are atomic; the conditional upsert below is
        # the second guard (julianday compares instants across
        # offsets for rows stored before UTC normalization; a NULL
        # julianday means the stored timestamp is unparseable and
        # this sync repairs the row).
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            ensure_table(conn)
            for fields in validated:
                existing = conn.execute(
                    "SELECT observed_at FROM quota_snapshots WHERE "
                    "tenant_id=? AND agent_id=? AND account_ref=?",
                    (tenant_id, fields["agent_id"],
                     fields["account_ref"])).fetchone()
                if existing:
                    prev = _parse_ts(existing[0])
                    if prev and fields["observed_at"] < prev:
                        stale_ignored += 1
                        continue
                cur = conn.execute(
                    "INSERT INTO quota_snapshots (tenant_id, agent_id,"
                    " account_ref, provider, source, remaining,"
                    " quota_limit, remaining_ratio, unit, reset_at,"
                    " observed_at, synced_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT (tenant_id, agent_id, account_ref)"
                    " DO UPDATE SET provider=excluded.provider,"
                    " source=excluded.source,"
                    " remaining=excluded.remaining,"
                    " quota_limit=excluded.quota_limit,"
                    " remaining_ratio=excluded.remaining_ratio,"
                    " unit=excluded.unit, reset_at=excluded.reset_at,"
                    " observed_at=excluded.observed_at,"
                    " synced_at=excluded.synced_at"
                    " WHERE julianday(quota_snapshots.observed_at)"
                    " IS NULL"
                    " OR julianday(excluded.observed_at)"
                    " >= julianday(quota_snapshots.observed_at)",
                    (tenant_id, fields["agent_id"],
                     fields["account_ref"], fields["provider"],
                     fields["source"], fields["remaining"],
                     fields["quota_limit"], fields["remaining_ratio"],
                     fields["unit"],
                     _fmt_ts(fields["reset_at"])
                     if fields["reset_at"] else None,
                     _fmt_ts(fields["observed_at"]), _fmt_ts(now)),
                )
                if cur.rowcount:
                    synced += 1
                    if ((now - fields["observed_at"]) > ttl
                            or (fields["reset_at"]
                                and fields["observed_at"]
                                < fields["reset_at"] <= now)):
                        stale_synced += 1
                else:
                    stale_ignored += 1
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.isolation_level = ""
    return {"synced": synced, "stale_ignored": stale_ignored,
            "stale_synced": stale_synced, "rejected": rejected}


def _stored_number(value):
    """float(value) if it is a real finite number, else None. Stored
    rows can hold text/Inf/out-of-range values via direct DB writes;
    the read path must fail closed instead of trusting them."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _stored_text(row, name, errors):
    value = row[name]
    if value is None:
        return ""
    if not isinstance(value, str):
        errors.append(f"{name} not text")
        return str(value)
    return value


def _view(row, now, ttl):
    errors = []
    text = {name: _stored_text(row, name, errors)
            for name in ("agent_id", "account_ref", "provider",
                         "source", "unit")}
    # Pre-fix/direct-DB rows can hold secret-shaped stored text the
    # write path would now refuse: fail closed and redact, never
    # echo the value back (mirrors the numeric rule below).
    for name in ("account_ref", "provider", "unit"):
        if text[name] and _secret_shaped_value(text[name],
                                               stored_field=True):
            errors.append(f"{name} secret-shaped (redacted)")
            text[name] = "[redacted]"
    for name in ("agent_id", "source"):
        if text[name] and _secret_shaped_value(text[name]):
            errors.append(f"{name} secret-shaped (redacted)")
            text[name] = "[redacted]"
    observed = _parse_ts(row["observed_at"])
    if observed is None:
        errors.append("observed_at unparseable")
    reset = None
    if row["reset_at"]:
        reset = _parse_ts(row["reset_at"])
        if reset is None:
            errors.append("reset_at unparseable")
    ratio = _stored_number(row["remaining_ratio"])
    if ratio is None or not 0.0 <= ratio <= 1.0:
        errors.append("remaining_ratio not a finite number in [0, 1]")
        ratio = None
    remaining = row["remaining"]
    if remaining is not None:
        remaining = _stored_number(remaining)
        if remaining is None or remaining < 0 \
                or remaining > MAX_AMOUNT:
            errors.append("remaining not a finite number >= 0")
            remaining = None
    limit = row["quota_limit"]
    if limit is not None:
        limit = _stored_number(limit)
        if limit is None or limit <= 0 or limit > MAX_AMOUNT:
            errors.append("limit not a finite number > 0")
            limit = None
    if remaining is not None and limit is not None:
        if remaining > limit:
            errors.append("remaining exceeds limit")
        elif ratio is not None \
                and abs(ratio - remaining / limit) > 0.01:
            errors.append("remaining_ratio disagrees with "
                          "remaining/limit")
    degraded = bool(errors)
    age_h = ((now - observed).total_seconds() / 3600.0
             if observed else None)
    fresh = (not degraded and observed is not None
             and (now - observed) <= ttl)
    if fresh and reset and observed < reset <= now:
        fresh = False  # reset passed since reading: remainder unknown
    if degraded:
        status = "unknown"  # fail closed: never fresh/pickable/bonus
    elif not fresh:
        status = "stale"
    elif remaining is not None:
        # Amounts are authoritative for exhaustion: a positive
        # remainder is not exhausted even if a legacy rounded ratio
        # reads 0.0, and a zero remainder is exhausted.
        status = "exhausted" if remaining == 0 else "fresh"
    elif ratio <= 0:
        status = "exhausted"
    else:
        status = "fresh"
    usable = status in ("fresh", "exhausted")
    # Displayed ratio must agree with the amounts: with a limit it
    # is derived (legacy rounded 0.0 with remaining=1/limit=1e15
    # shows the true tiny ratio); remaining=0 means ratio 0 even
    # without a limit (not the stored 0.5); a positive remainder
    # with stored ratio 0 and no limit to cross-check has unknown
    # magnitude, shown as null instead of a false 0.0.
    effective_ratio = ratio
    if not degraded and remaining is not None:
        if limit is not None:
            effective_ratio = remaining / limit
        elif remaining == 0:
            effective_ratio = 0.0
        elif ratio == 0:
            effective_ratio = None
    return {
        "agent_id": text["agent_id"],
        "account_ref": text["account_ref"],
        "provider": text["provider"],
        "source": text["source"],
        "status": status,
        "degraded": degraded,
        "error": "; ".join(errors) if errors else None,
        # Scoring/picking only ever see a usable ratio; a stale one
        # is shown separately and never silently ranked on, and a
        # degraded row exposes no ratio at all.
        "remaining_ratio": effective_ratio if usable else None,
        "last_remaining_ratio": (effective_ratio if not degraded
                                 else None),
        "remaining": remaining if usable else None,
        "limit": limit if not degraded else None,
        "unit": text["unit"],
        "reset_at": (row["reset_at"] if not degraded
                     and isinstance(row["reset_at"], str) else None),
        "observed_at": (row["observed_at"]
                        if isinstance(row["observed_at"], str)
                        else None),
        "age_hours": round(age_h, 3) if age_h is not None else None,
    }


def snapshots(tenant_id, now=None):
    now = now or _now()
    ttl = _ttl()
    with db.connect() as conn:
        ensure_table(conn)
        cur = conn.execute(
            "SELECT * FROM quota_snapshots WHERE tenant_id=? "
            "ORDER BY agent_id, account_ref", (tenant_id,))
        rows = [dict(r) for r in cur.fetchall()]
    views = [_view(r, now, ttl) for r in rows]
    degraded_count = sum(1 for v in views if v["degraded"])
    return {"generated_at": now.isoformat(),
            "ttl_hours": ttl.total_seconds() / 3600.0,
            "degraded": degraded_count > 0,
            "degraded_count": degraded_count,
            "snapshots": views}


def _reset_instant(view):
    reset = _parse_ts(view.get("reset_at")) if view.get("reset_at") \
        else None
    return reset or datetime.max.replace(tzinfo=timezone.utc)


def _better(candidate, current):
    """Shared best/pick ordering: usable ratio first (highest wins),
    ties to the sooner reset instant (spend expiring quota first),
    then account_ref for determinism."""
    # Fresh beats exhausted/stale first: a fresh account whose
    # ratio magnitude is unknown (null, see _view) must still win
    # over an exhausted one instead of blocking the agent.
    if (candidate["status"] == "fresh") != (current["status"]
                                            == "fresh"):
        return candidate["status"] == "fresh"
    cand_ratio = candidate["remaining_ratio"]
    cur_ratio = current["remaining_ratio"]
    if (cand_ratio is None) != (cur_ratio is None):
        return cand_ratio is not None
    if cand_ratio is not None and cand_ratio != cur_ratio:
        return cand_ratio > cur_ratio
    cand_reset = _reset_instant(candidate)
    cur_reset = _reset_instant(current)
    if cand_reset != cur_reset:
        return cand_reset < cur_reset
    return candidate["account_ref"] < current["account_ref"]


class _BestByAgent(dict):
    """dict with degraded-row metadata for recommend's signal."""

    degraded_count = 0
    degraded_error = None


def best_by_agent(tenant_id, now=None):
    """agent_id -> its best account view: highest usable remaining
    ratio (ties: sooner reset, then account_ref -- same order as
    pick_account); an agent with only stale snapshots reports stale,
    with none reports nothing here (caller labels it unknown)."""
    snap = snapshots(tenant_id, now=now)
    best = _BestByAgent()
    best.degraded_count = snap["degraded_count"]
    if snap["degraded_count"]:
        bad = next(v for v in snap["snapshots"] if v["degraded"])
        best.degraded_error = bad["error"]
    for view in snap["snapshots"]:
        cur = best.get(view["agent_id"])
        if cur is None or _better(view, cur):
            best[view["agent_id"]] = view
    return best


def pick_account(tenant_id, agent_id=None, now=None):
    """Smart switch recommendation: the fresh account with the most
    quota left (optionally within one agent's accounts). Ties go to
    the sooner reset instant (spend expiring quota first), then ids
    for determinism. A nonexistent agent_id is reported distinctly
    (agent_exists=false) from an existing agent with no usable
    quota. Recommendation only; nothing is switched here."""
    agent_exists = None
    error = None
    if agent_id is not None:
        agent_exists = db.get_agent(agent_id, tenant_id) is not None
        if not agent_exists:
            error = "agent_id is not an agent of this tenant"
    snap = snapshots(tenant_id, now=now)
    views = [v for v in snap["snapshots"]
             if v["status"] in ("fresh", "exhausted")
             and (agent_id is None or v["agent_id"] == agent_id)]
    usable = [v for v in views if v["status"] == "fresh"]
    # Null ratio (fresh, magnitude unknown) ranks below any known
    # ratio but stays pickable; never crash sorting on it.
    usable.sort(key=lambda v: (
        -(v["remaining_ratio"]
          if v["remaining_ratio"] is not None else -1.0),
        _reset_instant(v), v["agent_id"], v["account_ref"]))
    return {
        "auto_switch": False,
        "agent_id": agent_id,
        "agent_exists": agent_exists,
        "error": error,
        "degraded": snap["degraded"],
        "degraded_count": snap["degraded_count"],
        "pick": usable[0] if usable else None,
        "candidates": usable,
        "exhausted": [v for v in views if v["status"] == "exhausted"],
        "note": "recommendation only; coordinator approval required "
                "before switching accounts",
    }
