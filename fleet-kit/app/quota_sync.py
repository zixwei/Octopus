"""External account quota sync + smart account switching.

Idea borrowed (not code) from multi-agent account managers: keep a
fresh remaining-quota snapshot per agent account and, all else equal,
prefer the account with the most quota left. Octopus only *syncs*
snapshots that the tenant obtained through an official or otherwise
authorized interface (official API, official dashboard export, an
authorized connector, or a manually verified reading). This module
never calls a provider, never reverse-engineers a private interface,
and never stores credentials.

Screening criterion (design v2.6.1 + split stop-loss
2026-12-20, PR #303): account_ref is a format allowlist -- a
lowercase slug (1-32 chars) or a canonical lowercase UUID --
plus a closed reserved-prefix refusal (sk-/rk- with total
length >= 24). provider/unit are a positive charset allowlist
(ASCII letters/digits/space/./_/-//(), provider <= 64 chars,
unit <= 32, empty legal), which structurally excludes every
operator and leet glyph, so the trailing-glyph / copula-value
/ padding / mixed-reading binding families are unreachable on
the write path and redacted on read; the binding layer below
is retained as defense in depth, with its remaining
mixed-reading escapes pinned by strict-xfail tests until the
follow-up completes per-glyph dual-reading alignment.
provider/unit also refuse strong
credential shapes (known vendor forms, PEM/JWT, URL-embedded
passwords, high-entropy opaque tokens, base64 decoding to such
material) or a credential subject bound to a value: explicit
assignment/copula binding refuses any non-empty token, while
adjacency/identifier-segment binding refuses only a structural
value shape (ASCII digit, symbol segment, alphanumeric mix, or
strong shape); a pure-letter token (any case, CJK/Cyrillic/
fullwidth included) is descriptive and passes adjacency. The
whole row is scanned only for credential-shaped keys, nesting
depth, and numeric bounds (key length, key count, serialized
bytes); extra-field values are not scanned, stored, echoed, or
logged -- persistence and responses use the five-field text
projection only. Known residuals: a 32-hex or pure-slug
account_ref is indistinguishable from an identifier/weak
password and passes; only the closed sk-/rk- long-prefix set is
refused. Screening matches on a normalized form (NFKD, format/
combining characters stripped, Cyrillic/Greek confusables and
leet spellings folded, bounded percent/entity/escape decoding
to a fixed point -- every decoding step strictly shrinks the
string, so it terminates; a single screened string is at most
128 chars, a constant bound, so row screening is linear), so
obfuscated spellings of a shape/binding do not slip past, while
author/monkey/keyboard/Auth0/tokenizer shapes still pass. A
non-conforming stored value found on read (direct-DB row) is
degraded and redacted, never echoed, never a 500.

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
import base64
import binascii
import html
import json
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import unquote

from app import storage as db

SOURCES = ("official_api", "official_dashboard_export",
           "authorized_connector", "manual_verified")
MAX_ROWS = 200
MAX_AMOUNT = 10 ** 15
MAX_TEXT = 128
# Split stop-loss (2026-12-20): provider/unit positive charset
# allowlist. Display labels only -- never a path, key, or
# command -- so "." / "/" carry no traversal meaning here.
_PROVIDER_UNIT_MAX = {"provider": 64, "unit": 32}
_PROVIDER_UNIT_RE = re.compile(r"^[A-Za-z0-9 ._()/\-]+$")


def _provider_unit_format_ok(name, value):
    """Positive charset gate for provider/unit: ASCII letters,
    digits, space, . _ - / ( ) only, provider <= 64 / unit
    <= 32 chars, empty legal. Leading/trailing space is
    non-conforming (the write path strips, so a stored padded
    value never came through it). Every operator (= : fullwidth
    forms), leet glyph (@ $ ! |), quote, and non-ASCII character
    is outside the set by construction."""
    if not isinstance(value, str):
        return False
    if value == "":
        return True
    return (len(value) <= _PROVIDER_UNIT_MAX[name]
            and value == value.strip()
            and _PROVIDER_UNIT_RE.match(value) is not None)
FUTURE_SKEW = timedelta(minutes=5)
# Matched against separator-normalized keys (lowercase, all
# non-alphanumerics stripped), so api_key / api-key / x-api-key
# spellings all collapse to a form containing "apikey". Bare "auth"
# and "pass" are deliberately not substring hints (they would
# false-positive "author" / "passage" / "compass"); auth/pass
# spellings are covered by the explicit compound hints below plus
# the segment rule in _secret_shaped_key, which catches the short
# aliases key/auth/pass/pswd/cred/pw as whole key segments (with
# any trailing digits stripped: pass2, auth2, key2) without
# rejecting "monkey", "keyboard", "credit", or "author".
_SECRET_HINTS = ("token", "secret", "password", "passwd",
                 "passphrase", "passcode", "passkey", "pwd",
                 "pswd", "pword", "cookie", "apikey", "credential",
                 "bearer", "privatekey", "session", "accesskey",
                 "secretkey", "signingkey", "encryptionkey",
                 "masterkey", "sessionkey", "userkey", "accountkey",
                 "clientkey", "serverkey", "servicekey", "sshkey",
                 "pgpkey", "gpgkey", "rsakey", "oauth",
                 "authorization", "authentication", "authenticator",
                 "authkey", "userpass", "loginpass", "dbpass",
                 "adminpass", "rootpass", "accountpass", "mailpass",
                 "webpass", "sitepass", "ftppass", "sshpass",
                 "wifipass", "usercred", "logincred", "accountcred")
_SECRET_KEY_SEGMENTS = {"key", "keys", "auth", "pass", "pswd",
                        "cred", "creds", "pw", "pin", "otp",
                        "passcode"}
# AWS access key id prefix family (AKIA long-term, ASIA session,
# plus the ABIA/ACCA/AGPA/AIDA/AIPA/ANPA/ANVA/APKA/AROA/ASCA
# resource prefixes). Letters may be split by a single separator
# and the 16-char suffix may be contiguous or grouped 4x4 / 8+8,
# so inner-space / A-K-I-A spellings match too, while descriptive
# multi-word refs (ASIA-PACIFIC-REGION-...) do not.
_AWS_PREFIXES = ("ABIA", "ACCA", "AGPA", "AIDA", "AIPA", "AKIA",
                 "ANPA", "ANVA", "APKA", "AROA", "ASCA", "ASIA")
_AWS_KEY_ID_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(r"[-_.\s]?".join(prefix) for prefix in _AWS_PREFIXES)
    + r")[-_.\s]?(?:[0-9A-Z]{16}"
      r"|(?:[0-9A-Z]{4}[-_.\s]){3}[0-9A-Z]{4}"
      r"|[0-9A-Z]{8}[-_.\s][0-9A-Z]{8})(?![A-Za-z0-9])")
# Strong secret shapes refused in provider/unit (design v2.6.1
# section 3). Extra-field values are not scanned (section 4);
# the same list drives read-path redaction of provider/unit, so
# a shape refused on write is never echoed from a direct-DB row.
_SECRET_VALUE_PATTERNS = (
    # Bearer <value> is screened by the subject-binding layer,
    # not a blanket pattern: "bearer token required" is a legit
    # note, "bearer abc12345" binds a value-shaped token.
    re.compile(r"(?i)-----begin [a-z ]*private key-----"),
    re.compile(r"\b(?:sk|rk|pk)[-_](?:live|test|proj)?[-_]?[A-Za-z0-9]{8,}"),
    re.compile(r"\bsk-(?:ant|proj)-[A-Za-z0-9_-]{8,}"),
    # R50 threshold decision: a PAT prefix itself is the shape,
    # any non-empty body rejects (ghp_abcd included), case-folded.
    re.compile(r"(?i)\bgh[pousr]_[A-Za-z0-9]+"),
    re.compile(r"(?i)\bgithub_pat_[A-Za-z0-9_]+"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    _AWS_KEY_ID_RE,
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bgl(?:pat|rt|so|cbt)[-_][A-Za-z0-9_-]{8,}"),  # GitLab
    re.compile(r"\bnpm[-_][A-Za-z0-9]{8,}"),
    re.compile(r"\bpypi[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"\bdo(?:p[-_]v1|o[-_]v1)[-_][A-Za-z0-9]{8,}"),  # DigitalOcean
    re.compile(r"\bdopt_[A-Za-z0-9]{8,}"),
    re.compile(r"\bhf[-_][A-Za-z0-9]{8,}"),  # Hugging Face
    re.compile(r"\bwhsec[-_][A-Za-z0-9]{8,}"),  # Stripe webhook secret
    re.compile(r"\bya29\.[A-Za-z0-9_-]{8,}"),  # Google OAuth token
    re.compile(r"\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"AWS4-HMAC"),
    # URL-embedded password: https://user:hunter2@example.com/x
    re.compile(r"://[^/@\s]*:[^/@\s]+@"),
    # Credential userinfo without a scheme: user:hunter2@host,
    # admin:hunter2@db.internal, user=hunter2@host.
    re.compile(r"(?<![A-Za-z0-9_.-])[^/@\s:=]{1,64}[:=][^/@\s]{1,128}@"
               r"[A-Za-z0-9.-]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
               r"\.[A-Za-z0-9_-]{4,}"),  # JWT shape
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


# One normalization layer before any matching: NFKD (fullwidth
# and ligatures fold to ASCII), format/combining characters
# stripped (zero-width space/joiner, BOM, soft hyphen, bidi and
# tag characters, variation selectors, combining marks), and
# Cyrillic/Greek lookalikes folded to Latin. Leet spellings fold
# in a second variant (p4ssw0rd, t0ken, p@ssword). Matching only;
# stored values are never rewritten.
_CONFUSABLES = str.maketrans({
    # Cyrillic lookalikes
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K",
    "М": "M", "О": "O", "Р": "P", "Т": "T", "Х": "X", "Ѕ": "S",
    "І": "I", "Ј": "J", "а": "a", "с": "c", "е": "e", "о": "o",
    "р": "p", "х": "x", "у": "y", "к": "k", "м": "m", "н": "h",
    "ѕ": "s", "і": "i", "ј": "j", "т": "t", "в": "b", "п": "n",
    "У": "Y", "Я": "R", "З": "3",
    # Greek lookalikes
    "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K",
    "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X",
    "Ζ": "Z", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x", "ν": "v", "β": "b", "γ": "r",
    "μ": "u", "υ": "u", "ω": "w", "σ": "o", "π": "n", "θ": "o",
    "Υ": "Y", "Ω": "W", "Σ": "E", "Π": "N", "Θ": "O",
    "ɑ": "a", "ɵ": "o", "ө": "o", "Ө": "O", "ɸ": "o", "０": "0", "ɡ": "g", "ɪ": "I", "ʟ": "L", "ʀ": "R",
    # Latin t-stroke/hook/retroflex lookalikes (B4-R31) + kin
    "ŧ": "t", "Ŧ": "T", "ƭ": "t", "Ƭ": "T", "ʈ": "t", "ß": "ss",
    "ƫ": "t", "ʇ": "t", "ø": "o", "Ø": "O", "ł": "l",
    "đ": "d", "ħ": "h", "ı": "i", "ŋ": "n", "ƒ": "f",
    "ʏ": "Y", "ʙ": "B", "ʜ": "H", "ɴ": "N", "ᴏ": "O",
    "ᴘ": "P", "ᴛ": "T", "ᴠ": "V", "ᴡ": "W", "ᴢ": "Z",
    "ᴄ": "C", "ᴅ": "D", "ᴇ": "E", "ꜰ": "F", "ɢ": "G",
    "ᴋ": "K", "ᴍ": "M", "ꜱ": "S",
    # Armenian lookalikes
    "ա": "a", "ե": "e", "ի": "i", "կ": "k", "մ": "m",
    "ն": "n", "ո": "o", "պ": "p", "ս": "u", "տ": "t",
    "ր": "r", "ց": "g", "ւ": "w", "փ": "p", "ք": "q",
    "օ": "o", "ֆ": "f", "հ": "h", "ձ": "j", "ղ": "n",
    "ճ": "j", "յ": "j", "շ": "2", "չ": "9", "ջ": "9",
    "ռ": "n", "վ": "v", "խ": "x", "ծ": "o", "կ": "k",
    "Ա": "A", "Բ": "B", "Ե": "E", "Ի": "I", "Կ": "K",
    "Մ": "M", "Ն": "N", "Ո": "O", "Պ": "P", "Ս": "U",
    "Տ": "T", "Ր": "R", "Օ": "O", "Ֆ": "F", "Հ": "H",
    # Cherokee lookalikes (TR39 skeleton subset)
    "Ꭺ": "A", "Ꮪ": "S", "Ꭰ": "D", "Ꭲ": "I", "Ꮐ": "L",
    "Ꮑ": "N", "Ꮒ": "H", "Ꮓ": "Z", "Ꮔ": "O", "Ꮕ": "V",
    "Ꮖ": "G", "Ꮗ": "S", "Ꮘ": "D", "Ꮙ": "V", "Ꮚ": "U",
    "Ꮛ": "P", "Ꮜ": "U", "Ꮝ": "S", "Ꮞ": "S", "Ꮟ": "I",
    "Ꮠ": "S", "Ꮡ": "S", "Ꮢ": "S", "Ꮣ": "S", "Ꮤ": "W",
    "Ꮥ": "S", "Ꮦ": "T", "Ꮧ": "D", "Ꮨ": "T", "Ꮩ": "D",
    "Ꮫ": "S", "Ꮬ": "D", "Ꮭ": "L", "Ꮮ": "L", "Ꮯ": "C",
    "Ꮰ": "G", "Ꮱ": "Q", "Ꮲ": "P", "Ꮳ": "G", "Ꮴ": "S",
    "Ꮵ": "S", "Ꮶ": "S", "Ꮷ": "S", "Ꮸ": "S", "Ꮹ": "W",
    "Ꮺ": "W", "Ꮻ": "W", "Ꮼ": "W", "Ꮽ": "W", "Ꮾ": "W",
    "Ꮿ": "Y", "Ᏸ": "Y", "Ᏹ": "Y", "Ᏺ": "Y", "Ᏻ": "Y",
    "Ᏼ": "Y", "Ᏽ": "Y", "᏶": "Y", "᏷": "Y", "ᏸ": "Y",
    "ᏹ": "Y", "ᏺ": "Y", "ᏻ": "Y", "ᏼ": "Y", "ᏽ": "Y",
    "᏾": "Y", "᏿": "Y", "Ꭼ": "E", "Ꭽ": "H", "Ꭾ": "H",
    "Ꭿ": "H", "Ꮀ": "H", "Ꮁ": "H", "Ꮂ": "H", "Ꮃ": "W",
    "Ꮄ": "W", "Ꮅ": "W", "Ꮆ": "W", "Ꮇ": "W", "Ꮈ": "W",
    "Ꮉ": "W", "Ꮊ": "W", "Ꮋ": "W", "Ꮌ": "W", "Ꮍ": "W",
    "Ꮎ": "W", "Ꮏ": "W", "Ꮐ": "L", "Ꮑ": "N",
})
# Leet glyph closed set (B-BIND-R34c audit, B-BIND-R35b
# ruling): deterministic digits 0/3/4/5/6/7/8/9 and
# symbols @/$ (6->b / 9->g are standard mappings, word-
# initial included: 6earer / si9nin9 fold to subjects);
# ambiguous glyphs 1/!/| each fold to i or l
# (c1ientsecret / credentia!s / va|uetoken only fold to a
# subject under ->l, p1n / p!n / p|n only under ->i, so
# both mappings generate variants and coexist, and the
# guided fold chooses per position). Folding serves
# subject recognition only: digit-segment exemptions are
# judged on the original spelling (key123456 / sha256 /
# ipv6 / win1999 keep their readings -- the guided parse
# keeps a tail digit segment whole and no fold of those
# spellings reaches a subject). 2 is not a leet glyph --
# it is a boundary digit (pass2 / oauth2 readings
# unchanged); every other symbol is a separator.
_LEET_DETERMINISTIC = {"0": "o", "3": "e", "4": "a", "5": "s",
                       "6": "b", "7": "t", "8": "b", "9": "g",
                       "@": "a", "$": "s"}
_LEET_AMBIGUOUS = frozenset("1!|")
_LEET_GLYPHS = frozenset(_LEET_DETERMINISTIC) | _LEET_AMBIGUOUS
_LEET_GLYPH_RE = re.compile(r"[013456789@!$|]")


# Deletion table for Cf/Mn/Me below U+3000 (r30
# B-PERF-R29): the per-char category join was the
# non-ASCII fold cost; translate is C-speed and exact
# for every codepoint the table covers.
_STRIP_TABLE = {
    cp: None for cp in range(0x3000)
    if unicodedata.category(chr(cp)) in ("Cf", "Mn", "Me")}


def _normalize(text):
    text = str(text)
    if text.isascii():
        # NFKD is identity on ASCII, no ASCII char is in
        # Cf/Mn/Me, and every confusable key is non-ASCII:
        # the full pipeline is a no-op (r28 B-PERF).
        return text
    decomposed = unicodedata.normalize("NFKD", text)
    if max(decomposed, default="") < "\u3000":
        # Bounded non-ASCII path: every Cf/Mn/Me char
        # present is in the deletion table.
        return decomposed.translate(
            _STRIP_TABLE).translate(_CONFUSABLES)
    stripped = "".join(
        ch for ch in decomposed
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return stripped.translate(_CONFUSABLES)


_PROTECT_RE = re.compile(r"auth0|oauth2|\d{4}", re.I)
_DIGIT_TO_PRIV = str.maketrans(
    "0123456789",
    "".join(chr(0xE110 + i) for i in range(10)))
_PRIV_TO_DIGIT = str.maketrans(
    "".join(chr(0xE110 + i) for i in range(10)),
    "0123456789")
_DIGIT_SEGMENT_RE = re.compile(
    r"(?<=[A-Za-z]-)(?:(?:19|20)\d\d|\d{4,})\b"
    r"|\b(?:19|20)\d\d(?=-[A-Za-z])"
    r"|\b\d{4,}(?=-[A-Za-z])")
_LEET_AGGRESSIVE_I = str.maketrans(
    dict(_LEET_DETERMINISTIC, **{"1": "i", "!": "i", "|": "i"}))
_LEET_AGGRESSIVE_L = str.maketrans(
    dict(_LEET_DETERMINISTIC, **{"1": "l", "!": "l", "|": "l"}))


def _fold_protecting_identifiers(text, fold):
    """Fold leet digits without folding the identifier spellings
    auth0/oauth2 into autho/oauthz: exemptions must be evaluated
    on the same canonical form the matcher sees (B4-R41), and
    the aggressive fold must not manufacture a credential word
    out of a provider name. A later real credential occurrence
    (auth0-secret-...) is untouched and still rejects."""
    if not _PROTECT_RE.search(text):
        # No identifier spelling to protect, fold directly
        # (r28 B-PERF: a lower() copy of the whole text per
        # fold was the foldheavy regression).
        return fold(text)
    protected = re.sub(r"(?i)auth0", "\ue000", text)
    protected = re.sub(r"(?i)oauth2", "\ue001", protected)
    # Pure-digit year / plain-id segments are not leet:
    # folding window-2024 to window-2o2a would manufacture a
    # subject-adjacent digit shape out of a descriptive ref,
    # while an original leet segment (window-2o24) is not
    # pure-digit and stays unprotected.
    # Digit-wise private-use mapping, restored by one
    # translate: per-segment placeholder restore was
    # O(segments x text) on fold-heavy input (B-PERF).
    protected = _DIGIT_SEGMENT_RE.sub(
        lambda m: m.group().translate(_DIGIT_TO_PRIV),
        protected)
    return fold(protected).replace(
        "\ue000", "auth0").replace(
        "\ue001", "oauth2").translate(_PRIV_TO_DIGIT)


def _context_fold_text(t, ambiguous):
    # Letter-context fold (B-BIND-R34b): a digit run between
    # letters folds whole, digit by digit (s35510n -> session
    # under 1->i), and a symbol glyph between letters folds
    # (c!ientsecret -> clientsecret under !->l); head/tail
    # glyphs stay, so boundary digit segments keep their
    # segment boundary (73s35510nkey -> 73sessionkey,
    # s35510nkey73 -> sessionkey73) and pass2 / auth0 /
    # window2024 readings are unaffected. The boundary
    # digit 2 inside a run stays a digit; head/tail 6/9
    # fold on the guided/aggressive routes only.
    folded = re.sub(
        r"(?<=[A-Za-z])[0-9]+(?=[A-Za-z])",
        lambda m: "".join(
            _LEET_DETERMINISTIC.get(
                c, ambiguous if c == "1" else c)
            for c in m.group()), t)
    return re.sub(
        r"(?<=[A-Za-z])[@!$|](?=[A-Za-z])",
        lambda m: _LEET_DETERMINISTIC.get(m.group(), ambiguous),
        folded)


def _leet_fold_context(text, ambiguous):
    return _fold_protecting_identifiers(
        text, lambda t: _context_fold_text(t, ambiguous))


def _leet_fold_aggressive(text, table):
    # Whole-token leet: p@55w0rd -> password, p455 -> pass,
    # w0rd -> word, c!ientsecret -> clientsecret under the
    # !->l table. Glyphs fold everywhere in this variant
    # only; the plain variant keeps digit-suffix rules
    # meaningful.
    return _fold_protecting_identifiers(
        text, lambda t: t.translate(table))


# Compound-subject parts that are not subjects alone but
# complete a compound across a separator (client-secret,
# api-key): the guided fold may recover them per run.
_GUIDED_COMPOUND_PARTS = frozenset((
    "client", "api", "access", "refresh", "id", "private",
    "master", "signing", "encryption", "word", "phrase"))
_GUIDED_VOCAB_INDEX = None
_GUIDED_RUN_MAX = 256


def _guided_vocab_index():
    global _GUIDED_VOCAB_INDEX
    if _GUIDED_VOCAB_INDEX is None:
        index = {}
        for word in _SEGMENT_VOCAB | _GUIDED_COMPOUND_PARTS:
            index.setdefault(word[0], []).append(word)
        _GUIDED_VOCAB_INDEX = index
    return _GUIDED_VOCAB_INDEX


def _glyph_letters(ch):
    """Letters a run character can fold to (itself for a
    letter, the deterministic letter, or i/l for an
    ambiguous glyph); empty for a boundary digit/symbol
    that can only be kept."""
    if ch.isalpha():
        return (ch.lower(),)
    if ch in _LEET_DETERMINISTIC:
        return (_LEET_DETERMINISTIC[ch],)
    if ch in _LEET_AMBIGUOUS:
        return ("i", "l")
    return ()


def _guided_run(run):
    """Vocabulary-guided fold of one run (B-BIND-R34a): a
    closed-vocabulary DP parse of the whole run where each
    letter piece is a subject/filler/copula/compound-part
    word spelled with leet glyphs -- ambiguous positions
    choose i/l independently, so mixed spellings fold in
    one variant (cr3d3nt141 -> credential, p1nva1ue ->
    pinvalue, p1ncredentia! -> pincredential) -- and
    digit/symbol pieces are kept as boundary segments
    (credentia1130 -> credential130, 73sessionkey keeps
    its 73). Head/tail glyphs may fold or stay, whichever
    the parse needs (70ken -> token, credentia10 ->
    credential0). Returns None when no parse covers the
    run (descriptive runs: tokenizer, signature, banana)
    or the run exceeds the guided bound; screened strings
    are <=128 chars, so the 256 bound only skips oversized
    direct screens, which keep the single-mapping folds."""
    n = len(run)
    if n > _GUIDED_RUN_MAX or not _LEET_GLYPH_RE.search(run):
        return None
    index = _guided_vocab_index()
    # best[i] = (vocab chars, -kept chars) for run[i:], or
    # None when run[i:] cannot parse; choice[i] = (next i,
    # output piece).
    best = [None] * (n + 1)
    choice = [None] * n
    best[n] = (0, 0)
    for i in range(n - 1, -1, -1):
        ch = run[i]
        candidates = []
        if not ch.isalpha():
            # Keep one boundary digit/symbol character.
            if best[i + 1] is not None:
                candidates.append(
                    ((best[i + 1][0], best[i + 1][1] - 1),
                     i + 1, ch))
        for first in _glyph_letters(ch):
            for word in index.get(first, ()):
                end = i + len(word)
                if end > n or best[end] is None:
                    continue
                if all(word[j] in _glyph_letters(run[i + j])
                       for j in range(len(word))):
                    candidates.append(
                        ((best[end][0] + len(word),
                          best[end][1]), end, word))
        if candidates:
            score, nxt, piece = max(candidates)
            best[i] = score
            choice[i] = (nxt, piece)
    if best[0] is None or best[0][0] < 2:
        return None
    pieces = []
    i = 0
    while i < n:
        nxt, piece = choice[i]
        pieces.append((piece, i, nxt))
        i = nxt
    out = []
    for pos, (piece, start, nxt) in enumerate(pieces):
        out.append(piece)
        # A weak subject spelled with leet glyphs plus a
        # kept tail digit (s35510n9 -> session + 9) is not
        # the plain weak glued-digit alias (session2 /
        # key123456 limit): keep the digit as its own
        # deciding segment instead of letting the weak
        # merge swallow it.
        if (piece in _WEAK_SUBJECTS
                and any(c in _LEET_GLYPHS
                        for c in run[start:nxt])
                and pos + 1 < len(pieces)
                and pieces[pos + 1][0].isdigit()
                # ...except the benign identifier spellings
                # themselves leet-spelled (4uth0 / 04uth2
                # read as auth0 / oauth2 and pass like them).
                and (piece, pieces[pos + 1][0])
                not in (("auth", "0"), ("oauth", "2"))):
            out.append("-")
    return "".join(out)


def _leet_fold_guided(text):
    def fold(t):
        return re.sub(
            r"[A-Za-z0-9@!$|]+",
            lambda m: _guided_run(m.group())
            or _context_fold_text(m.group(), "i"), t)
    return _fold_protecting_identifiers(text, fold)


def _screen_variants(value):
    """Normalized forms screened: plain, leet, aggressive leet for
    the value and every bounded decoding of it (percent-decoding
    repeated until stable, \\uXXXX escapes, and mixes), so
    p%61ssword / p%2561ssword / \\u0070assword reach every
    matcher (B4-R8). Six variants per seed (B-BIND-R34a/b/c):
    plain, context-i, context-l, context-guided (per-run
    vocabulary DP, ambiguous positions choose i/l
    independently), aggressive-i, aggressive-l; each entry
    is (variant, is_plain_seed) so strong-shape matching
    stays on plain/decoded seeds only. A seed without a
    leet glyph folds to itself on every route and yields
    only the plain entry."""
    seeds = [_normalize(value)]
    # Decode to a true fixed point, no level cap (B4-R28): every
    # decoding step strictly shrinks the encoding (%XX 3->1,
    # %uXXXX 6->1, \uXXXX 6->1, &#NNN; >=5->1), so iterating
    # while the string changes terminates; legitimate text
    # stabilizes in 1-2 rounds. HTML numeric entities decode in
    # the same canonicalizer (B4-R32), &amp; included so
    # double-encoded entities reach the numeric form.
    def _entity_boundary_parse(text, strategy):
        """Ambiguous entity grammar (B4-R42): screen every parse
        of the same canonicalizer, not one regex variant. The
        spec parse of &#x70assword greedily eats following hex
        letters (0x70a...), hiding &#x70 + assword; &#X104;
        is decimal-after-X to the attacker and hex to the spec.
        Strategies: short-hex (&#xHH bounded by a hex letter),
        x-decimal (&#[xX]DDD, semicolon optional), bounded
        decimal (&#DDD bounded by a following digit)."""
        def _chr(v):
            return chr(v) if 32 <= v < 127 else None
        if strategy == "short-hex":
            return re.sub(
                r"&#[xX]0*([0-9a-fA-F]{2});?(?=[0-9a-zA-Z&;])",
                lambda m: _chr(int(m.group(1), 16)) or m.group(),
                text)
        if strategy == "x-decimal":
            return re.sub(
                r"&#[xX]0*(\d{2,3});?",
                lambda m: _chr(int(m.group(1))) or m.group(),
                text)
        if strategy == "bounded-decimal":
            return re.sub(
                r"&#0*(\d{2,3})(?=\d)",
                lambda m: _chr(int(m.group(1))) or m.group(),
                text)
        return text

    def decode_fixed_point(text, strategy=None):
        while True:
            decoded = text
            if "%" in decoded:
                decoded = re.sub(
                    r"%[uU]([0-9a-fA-F]{4})",
                    lambda m: chr(int(m.group(1), 16)), decoded)
                # Deep percent chains collapse in one pass
                # (%252525...61 -> a) so layer count is not a
                # boundary and oversized chains stay linear.
                decoded = re.sub(
                    r"%(?:25)+([0-9a-fA-F]{2})",
                    lambda m: chr(int(m.group(1), 16)), decoded)
                decoded = unquote(decoded)
            if "\\u" in decoded or "\\U" in decoded \
                    or "\\x" in decoded:
                # Collapse escaped-backslash chains (\\\\u0070)
                # so the escape itself decodes in the same fixed
                # point; \xHH and \u{...} are the same family.
                decoded = re.sub(
                    r"\\+(?=[uU](?:[0-9a-fA-F]{4}|\{[0-9a-fA-F]+\})"
                    r"|x[0-9a-fA-F]{2})",
                    r"\\", decoded)
                decoded = re.sub(
                    r"\\[uU]\{([0-9a-fA-F]+)\}",
                    lambda m: chr(int(m.group(1), 16))
                    if int(m.group(1), 16) <= 0x10FFFF
                    else m.group(), decoded)
                decoded = re.sub(
                    r"\\U([0-9a-fA-F]{8})",
                    lambda m: chr(int(m.group(1), 16))
                    if int(m.group(1), 16) <= 0x10FFFF
                    else m.group(), decoded)
                decoded = re.sub(
                    r"\\u([0-9a-fA-F]{4})",
                    lambda m: chr(int(m.group(1), 16)), decoded)
                decoded = re.sub(
                    r"\\x([0-9a-fA-F]{2})",
                    lambda m: chr(int(m.group(1), 16)), decoded)
            if strategy and "&" in decoded:
                # Ambiguous parse AFTER percent/escape decoding
                # (B4-R46): %26%23x70... only becomes &#x70...
                # mid-pipeline, so the short-hex parse must run
                # on the decoded form every round, not only on
                # the raw seed.
                decoded = _entity_boundary_parse(decoded, strategy)
            if "&" in decoded:
                # Spec-complete entity decoding (B4-R38):
                # html.unescape handles &#X70; (uppercase X),
                # &#x70;, &#112;, named entities and
                # &amp;-double-encoding (next round).
                decoded = html.unescape(decoded)
            decoded = _normalize(decoded)
            if decoded == text:
                return text
            text = decoded

    # One pipeline, every ambiguous parse as a seed (deduped;
    # values without entities generate no extra seeds).
    # Every ambiguous parse is a seed unconditionally (B4-R46):
    # the entity may only appear after percent/escape decoding
    # (%26%23x70..., \\u0026#x70...), so gating strategies on
    # "&" in the raw seed loses exactly those chains. Seeds are
    # deduped; entity-free values generate no extra seeds.
    # Entity strategies differ only when an entity can
    # appear, which needs %, backslash or & in the
    # normalized seed (fullwidth markers fold to ASCII
    # in _normalize, so the check is post-fold); without
    # them every strategy is the same fixed point and
    # re-decoding is pure fold cost (r30 B-PERF-R29).
    strategies = [None, "short-hex", "x-decimal",
                   "bounded-decimal"] \
        if any(mark in seeds[0] for mark in "%\\&") \
        else [None]
    for strategy in strategies:
        text = decode_fixed_point(seeds[0], strategy)
        if text not in seeds:
            seeds.append(text)
    variants = []
    for seed in seeds:
        variants.append((seed, True))
        if not _LEET_GLYPH_RE.search(seed):
            continue
        variants += [
            (_leet_fold_context(seed, "i"), False),
            (_leet_fold_context(seed, "l"), False),
            (_leet_fold_guided(seed), False),
            (_leet_fold_aggressive(
                seed, _LEET_AGGRESSIVE_I), False),
            (_leet_fold_aggressive(
                seed, _LEET_AGGRESSIVE_L), False),
        ]
    return variants


def _segments(text):
    """Word segments of an identifier/ref: camelCase and any
    non-alphanumeric separator split, lowercased."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(text))
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return [seg.lower() for seg in re.split(r"[^A-Za-z0-9]+", spaced)
            if seg]


def _secret_shaped_key(key):
    for variant, _is_plain in _screen_variants(key):
        compact = re.sub(r"[^a-z0-9]", "", variant.lower())
        # M1: legit field names tokenizer/secretary/auth0_note are
        # not credential fields (bare or with a descriptive suffix).
        benign = re.fullmatch(
            r"(?:tokenizer|secretary|secretariat|auth0)"
            r"(?:note|notes|id|name|count|status)?", compact)
        if benign:
            continue
        if any(hint in compact for hint in _SECRET_HINTS):
            return True
        for seg in _segments(variant):
            # Trailing digits stripped before the segment rule:
            # pass2 / auth2 / key2 are aliases, author / monkey /
            # keyboard / passage / credit are not.
            if seg.rstrip("0123456789") in _SECRET_KEY_SEGMENTS:
                return True
            if re.fullmatch(
                    r"(?:pass|pswd|cred|creds|auth|key|keys|pw|pin|otp)\d+[a-z]*",
                    seg):
                return True
    return False


# Credential subjects (closed set) for provider/unit binding
# (design v2.6.1 section 3, N2/N3): explicit assignment/copula
# binding refuses any non-empty token; adjacency/segment binding
# refuses only a structural value shape; pure-letter descriptive
# tokens pass adjacency (Secret Manager, Token Bucket, key + CJK
# descriptive). Subject must match a whole token/segment after
# normalization/leet folding -- tokenizer/monkey/author never
# trigger. Leet serves subject recognition only, never creates
# a value shape.
_STRONG_SUBJECTS = (
    "password", "passwd", "passphrase", "passcode", "passkey",
    "pwd", "pswd", "apikey", "accesstoken", "refreshtoken",
    "authtoken", "clientsecret", "privatekey", "secretkey",
    "accesskey", "masterkey", "signingkey", "encryptionkey",
    "sessionkey", "authkey", "secret", "token", "credential", "credentials",
    "cookie", "bearer", "signing")
_WEAK_SUBJECTS = ("auth", "oauth", "session", "cred", "creds",
                  "pass", "key", "keys", "pin", "otp", "pw")
_SUBJECT_ALT = "|".join(sorted(_STRONG_SUBJECTS + _WEAK_SUBJECTS,
                               key=len, reverse=True))
# Grammar glue between subject and value: "token value abc123",
# "secret code is abc123". Not descriptive vocabulary judgment:
# the bound token after the filler is still judged by shape.
_FILLER = {"value", "code", "string", "text"}
# Benign compounds whose prefix merely contains a subject word:
# tokenizer123 / secretary / secretariat are not bindings.
_BENIGN_COMPOUNDS = ("tokenizer", "secretary", "secretariat",
                     "auth0", "oauth2")
# Compound subjects written as two words/segments bind exactly
# like the one-word subject: pass word, api key, access token,
# client secret, session cookie, bearer token.
_COMPOUND_SUBJECTS = {
    ("pass", "word"): "password", ("pass", "phrase"): "passphrase",
    ("pass", "code"): "passcode", ("pass", "key"): "passkey",
    ("api", "key"): "apikey", ("private", "key"): "privatekey",
    ("secret", "key"): "secretkey", ("access", "key"): "accesskey",
    ("master", "key"): "masterkey",
    ("signing", "key"): "signingkey",
    ("encryption", "key"): "encryptionkey",
    ("session", "key"): "sessionkey",
    ("auth", "key"): "authkey",
    ("access", "token"): "accesstoken",
    ("refresh", "token"): "refreshtoken",
    ("auth", "token"): "authtoken", ("id", "token"): "authtoken",
    ("client", "secret"): "clientsecret",
    ("session", "cookie"): "cookie",
    ("bearer", "token"): "bearer", ("bearer", "tokens"): "bearer",
}




def _entropy(text):
    if not text:
        return 0.0
    counts = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(text)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _vowel_ratio(text):
    letters = [c for c in text.lower() if c.isalpha()]
    if not letters:
        return 0.0
    return sum(c in "aeiou" for c in letters) / len(letters)


# account_ref format allowlist (design v2.6.1 section 2 + N1).
# ASCII semantics pinned: fullmatch with \Z anchor (never $,
# which would admit a trailing newline), re.ASCII.
_ACCOUNT_SLUG_RE = re.compile(
    r"[a-z0-9]+(?:-[a-z0-9]+)*\Z", re.ASCII)
_ACCOUNT_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}"
    r"-[0-9a-f]{12}\Z", re.ASCII)
_RESERVED_PREFIXES = ("sk-", "rk-")


def _account_ref_reserved_prefix(value):
    """N1 closed strong-form prefix refusal: literal lowercase
    sk-/rk- prefix with total length >= 24. Structural, not
    word-shape; sk-01 and other short slugs pass."""
    return (value.startswith(_RESERVED_PREFIXES)
            and len(value) >= 24)


def _account_ref_shape_ok(value):
    """Slug 1-32 or canonical lowercase UUID shape only
    (version/variant bits unchecked), before the N1 reserved
    prefix refusal. The write path reports the format reason
    for shape failures first (M-TEXT-R30)."""
    if not isinstance(value, str) or not value:
        return False
    if len(value) <= 32 and _ACCOUNT_SLUG_RE.fullmatch(value):
        return True
    return bool(_ACCOUNT_UUID_RE.fullmatch(value))


def _account_ref_format_ok(value):
    """Shape plus not N1-reserved. Shared by write and read
    paths; read path checks the stored value as-is, no strip
    (design section 1, ruling 5)."""
    return (_account_ref_shape_ok(value)
            and not _account_ref_reserved_prefix(value))


_COPULAS = ("is", "are", "equals", "was", "为", "是")
# Closed vocabulary for glued case-run segmentation
# (B-BIND-R32): subjects + filler + word copulas. A letter
# run is split only when it decomposes completely into
# vocabulary words; anything else stays one segment.
_SEGMENT_VOCAB = frozenset(
    _STRONG_SUBJECTS + _WEAK_SUBJECTS + tuple(_FILLER)
    + tuple(word for word in _COPULAS if word.isascii()))
_SEGMENT_VOCAB_MAX = max(len(word) for word in _SEGMENT_VOCAB)


@lru_cache(maxsize=4096)
def _vocab_split(low):
    """Complete closed-vocabulary decomposition of a
    lowercase ASCII letter run, or None. Each step takes
    the longest vocabulary word that still lets the rest
    decompose completely, so a whole compound subject
    prefix wins (accesstokenvalue -> accesstoken|value,
    passkeyvalue -> passkey|value). A run that is itself
    a subject/filler/copula, starts with a benign
    compound, contains a digit, or cannot decompose
    completely (tokenizer, monkey, secretary, tokens)
    is never split. Bounded word length keeps the scan
    linear in the run length."""
    if (not low.isascii() or not low.isalpha()
            or low in _STRONG_SUBJECTS
            or low in _WEAK_SUBJECTS
            or low in _FILLER or low in _COPULAS
            or low.startswith(_BENIGN_COMPOUNDS)):
        return None
    n = len(low)
    feasible = [False] * (n + 1)
    feasible[n] = True
    choice = [0] * n
    for i in range(n - 1, -1, -1):
        for length in range(min(_SEGMENT_VOCAB_MAX, n - i),
                            1, -1):
            if (low[i:i + length] in _SEGMENT_VOCAB
                    and feasible[i + length]):
                feasible[i] = True
                choice[i] = length
                break
    if not feasible[0] or choice[0] == n:
        return None
    pieces = []
    i = 0
    while i < n:
        pieces.append(low[i:i + choice[i]])
        i += choice[i]
    return tuple(pieces)


def _bound_token(raw):
    """The bound token in raw, or '' if there is no token (empty
    or pure punctuation/symbol placeholder carries no value)."""
    tok = raw.strip(".,;:!?\"'()[]{}<>")
    if not any(c.isalnum() for c in tok):
        return ""
    return tok


def _structural_value(tok):
    """N3 structural value shape for adjacency/segment binding:
    ASCII digit, symbol segment, alphanumeric mix, or strong
    shape. A pure-letter token -- initial-capital, all-caps,
    CJK/Cyrillic/fullwidth included -- is never a value shape."""
    tok = _bound_token(tok)
    if not tok or tok.isalpha():
        return False
    if any("0" <= c <= "9" for c in tok):
        return True
    if any(not c.isalnum() for c in tok):
        return True
    return any(pattern.search(tok)
               for pattern in _SECRET_VALUE_PATTERNS)


def _segment_value(seg):
    """Value shape as an identifier segment after a subject
    segment: digit-bearing segments bind (token-12345678,
    token-abc123); pure-letter segments are descriptive
    (secret-window, token-bucket) and pass."""
    return _structural_value(seg)


def _spanned_segments(variant, camel):
    """Segments with original spans: (text, start, end).
    Each alphanumeric run is first split at digit<->letter
    boundaries (B-BIND-R33a: 1token -> 1|token,
    sha256token -> sha|256|token, token123 -> token|123),
    so a subject behind a digit prefix is a whole segment
    and the span rule decides it unchanged. Two merges
    preserve established readings: auth+0 / oauth+2 merge
    back into the benign auth0/oauth2 segment (only that
    one digit is consumed -- oauth2token -> oauth2|token
    still binds on token), and a weak subject plus its
    trailing digit piece merge into one segment, keeping
    the recorded weak glued-digit limit (key123456,
    key2=banana pass; a strong subject plus digit stays
    split and the digit segment decides, token123 /
    token1value refuse). A letter piece that decomposes
    completely into the closed subject/filler/copula
    vocabulary is split at those word boundaries whatever
    its case pattern (TOKENVALUE -> TOKEN|VALUE,
    tokenvalue -> token|value, codetext -> code|text;
    B-BIND-R32); the pieces keep their original spans, so
    the span rule below is unchanged. Otherwise camel=True
    splits case boundaries (tokenValue -> token|Value,
    APIKey -> API|Key) before filler skipping, with each
    piece again offered to the vocabulary split
    (authstringText -> auth|string|Text); camel=False
    splits on separators and digit boundaries only, so a
    mixed-case value token stays whole for the value-shape
    judgment. The raw span between two segments is
    variant[end:start] of the neighbours -- separator
    originals are preserved, never discarded
    (B-BIND-R31)."""
    segments = []

    def append_piece(text, start):
        pieces = _vocab_split(text.lower())
        if pieces is None:
            segments.append((text, start, start + len(text)))
            return
        offset = start
        for piece in pieces:
            segments.append(
                (variant[offset:offset + len(piece)],
                 offset, offset + len(piece)))
            offset += len(piece)

    def append_letter_piece(text, start):
        if _vocab_split(text.lower()) is not None:
            append_piece(text, start)
            return
        if not camel:
            segments.append((text, start, start + len(text)))
            return
        starts = [0]
        for i in range(1, len(text)):
            prev, cur = text[i - 1], text[i]
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if ((prev.islower() or prev.isdigit())
                    and cur.isupper()) or (
                    prev.isupper() and cur.isupper()
                    and nxt.islower()):
                starts.append(i)
        starts.append(len(text))
        for a, b in zip(starts, starts[1:]):
            append_piece(text[a:b], start + a)

    for m in re.finditer(r"[A-Za-z0-9]+", str(variant)):
        run, base = m.group(), m.start()
        # Alternating letter/digit pieces with offsets.
        pieces = []
        i = 0
        while i < len(run):
            j = i + 1
            digit = run[i].isdigit()
            while j < len(run) and run[j].isdigit() == digit:
                j += 1
            pieces.append([run[i:j], base + i])
            i = j
        # Benign auth0/oauth2 and weak-subject digit-suffix
        # merges (see docstring).
        merged = []
        i = 0
        while i < len(pieces):
            text, start = pieces[i]
            low = text.lower()
            if i + 1 < len(pieces) and pieces[i + 1][0].isdigit() \
                    and ((low == "auth"
                          and pieces[i + 1][0] == "0")
                         or (low == "oauth"
                             and pieces[i + 1][0] == "2")
                         or low in _WEAK_SUBJECTS):
                merged.append([text + pieces[i + 1][0], start])
                i += 2
            else:
                merged.append(pieces[i])
                i += 1
        for text, start in merged:
            if text.isdigit() or not text.isalpha():
                # Digit piece, or a merged subject+digit
                # segment judged whole downstream.
                segments.append(
                    (text, start, start + len(text)))
            else:
                append_letter_piece(text, start)
    # A weak subject segment arising from camel/vocabulary
    # splitting plus an adjacent digit segment is the same
    # weak glued-digit form as the run-level merge above
    # (StrongPass1 -> Strong|Pass1, valuekey1 ->
    # value|key1): merge so the recorded limit is judged
    # one way however the segment arose.
    out = []
    i = 0
    while i < len(segments):
        text, start, end = segments[i]
        if (text.lower() in _WEAK_SUBJECTS
                and i + 1 < len(segments)
                and segments[i + 1][0].isdigit()
                and segments[i + 1][1] == end):
            out.append((text + segments[i + 1][0],
                        start, segments[i + 1][2]))
            i += 2
        else:
            out.append(segments[i])
            i += 1
    return out


def _merge_compound_spanned(segments):
    """Compound subjects (api key, access token) merge into
    one spanned segment covering both parts."""
    merged = []
    i = 0
    while i < len(segments):
        if i + 1 < len(segments):
            pair = (segments[i][0].lower(),
                    segments[i + 1][0].lower())
            if pair in _COMPOUND_SUBJECTS:
                merged.append((_COMPOUND_SUBJECTS[pair],
                               segments[i][1],
                               segments[i + 1][2]))
                i += 2
                continue
        merged.append(segments[i])
        i += 1
    return merged


def _operator_between(variant, start, end):
    """Design operator inside the raw span variant[start:end]
    between a subject segment and its value segment: = (=>,
    == included), : (:= included), or a copula character
    (为/是; word copulas are segments, judged by the caller).
    Quotes/brackets/punctuation around the operator do not
    block recognition -- the span is judged as written, no
    punctuation enumeration. A whitespace-delimited dash
    placeholder slot after the operator (token = -- banana)
    occupies the value slot, so the following word is not
    the bound value (known limit, maintained)."""
    span = variant[start:end]
    op = max(span.rfind("="), span.rfind(":"),
             span.rfind("为"), span.rfind("是"))
    if op < 0:
        return False
    tail = span[op + 1:]
    if re.match(r"\s*-{2,}\s", tail):
        return False
    return True


# Segment-sequence reassembly bound (B-BIND-R35a): a
# separator-split subject (t-oken, t-o-k-e-n,
# cr3d3nt-141) is recovered by bounded DP over adjacent
# segment sequences. The concatenation cap covers the
# longest subject+filler+copula compound and is the
# only bound: judgment is windowed by segment sequence
# and concatenation, never skipped for whole-variant
# length, so a long bound value cannot launder a split
# subject at its head (B-BIND-R37c).
_REASSEMBLY_CONCAT_MAX = 32
# Gap membership is decided by Unicode general category,
# never by a character enumeration (B-BIND-R36a): the
# segmenter above cuts ASCII alphanumeric runs, so every
# character between two segments is a gap character, and
# it is a separator when its category is punctuation,
# symbol, separator, mark, or other (P/S/Z/M/C -- Pd/Pc/
# Po/Sm/Sk/Sc/So/Zs/Zl/Zp and the ASCII non-operator
# punctuation all decide the same way) -- except the
# closed value-boundary set: binding operators and ASCII
# quotes by character, brackets (Ps/Pe) and quotation
# marks (Pi/Pf) by category. Reassembly therefore cannot
# cross an operator, quote, or bracket, while a subject
# split by any other separator punctuation (t-oken,
# t;oken, t<U+2013>oken, t<U+00B7>oken) reassembles and
# is judged by the same span rule. Letters and numbers
# (L/N, e.g. a CJK character in the gap) are never
# separators: descriptive text keeps its boundary.
_VALUE_BOUNDARY_GAP_CHARS = frozenset("=:<>\"'")
_GAP_BOUNDARY_CATEGORIES = frozenset(
    ("Ps", "Pe", "Pi", "Pf"))


@lru_cache(maxsize=4096)
def _is_separator_gap_char(ch):
    if ch in _VALUE_BOUNDARY_GAP_CHARS:
        return False
    category = unicodedata.category(ch)
    return (category[0] in "PSZMC"
            and category not in _GAP_BOUNDARY_CATEGORIES)


@lru_cache(maxsize=4096)
def _reassembled_subject(concat):
    """(subject, copula) when a reassembled segment
    sequence reads as a subject alone or subject +
    filler (+ copula) under the same folding +
    closed-vocabulary segmentation as a glued run, else
    None. Benign compounds (tokenizer / secretary /
    auth0 / oauth2 spellings) never reassemble into a
    subject."""
    low = concat.lower()
    if low.startswith(_BENIGN_COMPOUNDS):
        return None
    forms = [low]
    if any(ch in "@!$|" for ch in concat):
        # A glyph kept from the gap has two readings: part
        # of the leet spelling (cr3d3nt!41, judged by the
        # folds below) or a plain separator splitting the
        # subject (t!oken, pass!word, t|oken -- the glyph
        # removed, the pieces join). Both readings are
        # judged; neither alone covers the other family.
        forms.append(
            "".join(ch for ch in low if ch not in "@!$|"))
    if _LEET_GLYPH_RE.search(concat):
        forms += [
            _leet_fold_context(concat, "i").lower(),
            _leet_fold_context(concat, "l").lower(),
            (_guided_run(concat) or "").lower(),
            _leet_fold_aggressive(
                concat, _LEET_AGGRESSIVE_I).lower(),
            _leet_fold_aggressive(
                concat, _LEET_AGGRESSIVE_L).lower(),
        ]
    for form in forms:
        if form in _STRONG_SUBJECTS or form in _WEAK_SUBJECTS:
            return (form, False)
        pieces = _vocab_split(form)
        if pieces and (pieces[0] in _STRONG_SUBJECTS
                       or pieces[0] in _WEAK_SUBJECTS):
            rest = pieces[1:]
            if all(piece in _FILLER for piece in rest):
                return (pieces[0], False)
            if rest and rest[-1] in _COPULAS and all(
                    piece in _FILLER for piece in rest[:-1]):
                return (pieces[0], True)
    return None


def _trailing_gap_glyphs(variant, start, end):
    """Leet glyphs (@!$|) in the gap after a reassembled
    sequence's last segment, up to the deciding segment
    or the end of the variant, stopping at the first
    value boundary (operator / quote / bracket category
    / copula character) or descriptive letter/number:
    a glyph there can be the subject's last spelled
    letter (cr-3d3n7!4! = banana, the final ! is the
    l of credential), exactly as a glyph between two
    segments is kept in the concatenation. A glyph
    after the operator belongs to the value side and
    is never collected. Bounded: at most eight glyphs
    are returned, judged as prefixes by the caller."""
    glyphs = []
    for ch in variant[start:end]:
        if ch in "@!$|":
            glyphs.append(ch)
            if len(glyphs) >= 8:
                break
        elif ch in _VALUE_BOUNDARY_GAP_CHARS or ch in "为是" \
                or not _is_separator_gap_char(ch):
            break
    return "".join(glyphs)


@lru_cache(maxsize=4096)
def _subject_start_possible(seg):
    """Prefix pruning (M-PERF-R37): a reassembled
    subject's first segment must spell a subject prefix
    under the same glyph readings the folds use (each
    character folds to the subject letter at its
    position, or the segment runs past the subject
    into filler). Starts that cannot begin any subject
    are skipped without extending the window."""
    low = seg.lower()
    for subject in _STRONG_SUBJECTS + _WEAK_SUBJECTS:
        if all(subject[pos] in _glyph_letters(low[pos])
               for pos in range(min(len(low),
                                    len(subject)))):
            return True
    return False


@lru_cache(maxsize=4096)
def _concat_prefix_possible(concat):
    """Extension pruning (M-PERF-R37): a concatenation
    can still reassemble only while it parses, under
    per-character glyph folding or glyph removal, as a
    subject followed by filler words and an optional
    copula, the last piece possibly partial
    (tokenval, tokeni, credentia). Every reassembled
    hit form is such a parse, so an infeasible
    concatenation and every extension of it are
    skipped; benign compounds fall out of the grammar
    (tokeniz, secretary, auth0 are infeasible)."""
    subjects = _STRONG_SUBJECTS + _WEAK_SUBJECTS
    # State: (index, phase, word, offset); phase 0 is
    # the subject, 1 filler/copula, 2 after a copula.
    stack = [(0, 0, None, 0)]
    seen = set()
    while stack:
        state = stack.pop()
        if state in seen:
            continue
        seen.add(state)
        index, phase, word, offset = state
        if index == len(concat):
            return True
        ch = concat[index]
        if ch in "@!$|":
            # Glyph-removal reading.
            stack.append((index + 1, phase, word, offset))
        if word is None:
            if phase == 0:
                words = subjects
            elif phase == 1:
                words = tuple(_FILLER) + _COPULAS[:4]
            else:
                words = ()
            for candidate in words:
                stack.append((index, phase, candidate, 0))
            continue
        if word[offset] in _glyph_letters(ch):
            if offset + 1 == len(word):
                next_phase = 1 if phase == 0 else (
                    2 if word in _COPULAS else 1)
                stack.append(
                    (index + 1, next_phase, None, 0))
            else:
                stack.append(
                    (index + 1, phase, word, offset + 1))
    return False


def _tail_operator_value(variant, seg_end):
    """A bound token in the tail after the last segment:
    an operator (= / : / copula character) with an
    alphanumeric token after it and no ASCII segment
    left to decide (t-oken = copula-char-as-value,
    se-cret copula copula). The dash placeholder slot
    keeps its recorded limit (t-oken = -- copula
    passes); an operator with only punctuation after
    it carries no token."""
    tail = variant[seg_end:]
    # Single-pass linear (M-PERF-R38): suffix alphanumeric
    # presence precomputed in one reverse pass, so a pure
    # operator tail is O(n), not O(n^2). Semantics unchanged:
    # an operator binds iff a non-dash-placeholder tail after
    # it carries an alphanumeric token.
    suffix_alnum = [False] * (len(tail) + 1)
    for pos in range(len(tail) - 1, -1, -1):
        suffix_alnum[pos] = (tail[pos].isalnum()
                             or suffix_alnum[pos + 1])
    for pos, ch in enumerate(tail):
        if ch not in "=:为是":
            continue
        after = tail[pos + 1:]
        if re.match(r"\s*-{2,}(\s|$)", after):
            continue
        if suffix_alnum[pos + 1]:
            return True
    return False


def _reassembly_hit(variant, segments):
    """Separator-split subject binding (B-BIND-R35a):
    adjacent segment sequences whose gaps are empty or
    separator-only by Unicode general category
    (_is_separator_gap_char: P/S/Z/M/C except the closed
    value-boundary set -- binding operators, quotes,
    brackets) -- so reassembly cannot cross a value
    boundary -- are concatenated
    (bounded DP: every subject-feasible start, extend
    while the concatenation fits the cap) and judged
    by _reassembled_subject. The window is the segment
    sequence and the concatenation cap only; whole
    variant length never skips judgment, so value-tail
    padding past any length keeps the head judgment
    (B-BIND-R37c). Leet glyphs in the trailing gap
    after the last segment are judged as concatenation
    prefixes on the same footing as glyphs between
    segments (B-BIND-R37a: the subject's last letter
    may sit in that gap, one glyph of a double-glyph
    tail included; benign glyph compounds keep their
    reading, tok!enizer / secre!tary pass). A sequence
    with no separator gap and no trailing glyph is one
    run and already judged by the segment rule. The
    reassembled subject span runs from the first
    segment start to the last segment end; the deciding
    segment and the explicit/adjacency judgment are
    exactly the span rule's (se-cret banana passes,
    se-cret=banana refuses, secret-window-2024 keeps
    its descriptive deciding segment). A copula
    deciding segment with an operator in its span is
    itself the bound token (B-BIND-R37b: t-oken=was
    refuses like the whole subject; operator-free
    adjacency t-oken was passes), and a copula
    character as the only tail value binds the same
    way. A weak subject reassembled against an
    adjacent digit segment keeps the weak glued-digit
    limit (ses-sion2 / au-th0 pass like session2 /
    auth0)."""
    n = len(segments)
    for i in range(n):
        if not _subject_start_possible(segments[i][0]):
            continue
        concat = ""
        separated = False
        for j in range(i, n):
            if j > i:
                gap = variant[segments[j - 1][2]:segments[j][1]]
                if not all(ch in "@!$|"
                           or _is_separator_gap_char(ch)
                           for ch in set(gap)):
                    break
                if gap:
                    separated = True
                    # A leet glyph sitting in the gap is
                    # part of the spelled subject, not a
                    # separator (cr3-d3n7!41svalu3 split
                    # at the !): keep it in the concat.
                    concat += "".join(
                        ch for ch in gap if ch in "@!$|")
            concat += segments[j][0]
            if len(concat) > _REASSEMBLY_CONCAT_MAX:
                break
            if not _concat_prefix_possible(concat):
                break
            seg_end = segments[j][2]
            gap_end = (segments[j + 1][1] if j + 1 < n
                       else len(variant))
            trailing = _trailing_gap_glyphs(
                variant, seg_end, gap_end)
            candidates = []
            if separated:
                candidates.append(concat)
            for cut in range(1, len(trailing) + 1):
                if len(concat) + cut \
                        <= _REASSEMBLY_CONCAT_MAX:
                    candidates.append(concat
                                      + trailing[:cut])
            for candidate in candidates:
                found = _reassembled_subject(candidate)
                if not found:
                    continue
                subject, copula = found
                if copula:
                    if j + 1 < n and _bound_token(
                            segments[j + 1][0]):
                        return True
                    continue
                k = j + 1
                while k < n and segments[k][0].lower() \
                        in _FILLER:
                    k += 1
                if k < n and segments[k][0].lower() \
                        in _COPULAS:
                    if k + 1 < n and _bound_token(
                            segments[k + 1][0]):
                        return True
                    # The copula word itself is the bound
                    # token when an operator precedes it
                    # (t-oken=was, t-oken value=was);
                    # the dash placeholder slot and
                    # operator-free adjacency keep their
                    # readings (_operator_between).
                    if _operator_between(
                            variant, seg_end,
                            segments[k][1]):
                        return True
                    continue
                if k >= n:
                    if k > j + 1 and _operator_between(
                            variant, seg_end,
                            segments[-1][1]):
                        return True
                    if _tail_operator_value(variant,
                                            seg_end):
                        return True
                    continue
                nxt = segments[k][0]
                if (subject in _WEAK_SUBJECTS
                        and k == j + 1 and nxt.isdigit()
                        and segments[k][1] == seg_end):
                    continue
                if _operator_between(variant, seg_end,
                                     segments[k][1]):
                    if _bound_token(nxt):
                        return True
                elif _segment_value(nxt) or (
                        nxt.isalpha() and k + 1 < n
                        and segments[k + 1][0].isdigit()
                        and segments[k + 1][1]
                        == segments[k][2]):
                    return True
    return False


@lru_cache(maxsize=512)
def _segment_binding_hit(variant):
    """Identifier-form binding (N2/N3, B-BIND-R31 span rule):
    a whole subject segment, filler segments skipped (camel
    splitting done first), then the deciding segment. If the
    raw span from the subject segment to the deciding
    segment contains a design operator (=/=>/:/==/:=/copula)
    and every intermediate segment is filler, the binding is
    explicit and any non-empty deciding token refuses --
    whatever punctuation surrounds the operator
    (tokenValue=banana, token,=banana, token{value}=banana,
    token == banana). A non-filler descriptive segment right
    after the subject decides instead: pure-letter passes
    however the rest reads (token count = 42,
    token_data=banana). Without an operator, adjacency
    refuses only a structural value shape (token value
    banana passes). Glued subject+filler and filler+filler
    case-runs are vocabulary-split first, so the same rule
    decides them (TOKENVALUE=banana refuses, tokenvalue
    banana passes; B-BIND-R32). Glued strong subject +
    digit-bearing remainder also binds (password123); a
    pure-letter glued remainder that does not decompose
    into the closed vocabulary passes (tokenizer=banana,
    monkey=banana)."""
    variant_low = variant.lower()
    glued_subjects = [subject for subject in _STRONG_SUBJECTS
                      if subject in variant_low]
    for segments in (
            _merge_compound_spanned(
                _spanned_segments(variant, camel=True)),
            _merge_compound_spanned(
                _spanned_segments(variant, camel=False))):
        if _reassembly_hit(variant, segments):
            return True
        for i, (seg, seg_start, seg_end) in enumerate(segments):
            low = seg.lower()
            if low.startswith(_BENIGN_COMPOUNDS):
                continue
            if low in _STRONG_SUBJECTS or low in _WEAK_SUBJECTS:
                j = i + 1
                while j < len(segments) and \
                        segments[j][0].lower() in _FILLER:
                    j += 1
                if j < len(segments) and \
                        segments[j][0].lower() in _COPULAS:
                    # Copula segment binds the next token; a
                    # trailing filler after the copula is the
                    # bound token itself (tokenValue is code).
                    k = j + 1
                    if k >= len(segments):
                        k = len(segments) - 1
                    if k > j and _bound_token(segments[k][0]):
                        return True
                    # The copula word itself is the bound
                    # token when an operator precedes it
                    # (pass;word copula-char was, the
                    # compound-merged segment form of
                    # B-BIND-R37b); operator-free
                    # adjacency passes.
                    if _operator_between(
                            variant, seg_end,
                            segments[j][1]):
                        return True
                    continue
                if j >= len(segments):
                    # Only filler after the subject: the last
                    # filler is the bound value when an
                    # operator precedes it (tokenValue=code,
                    # token: value); bare filler adjacency
                    # (token value) passes.
                    if j > i + 1 and _operator_between(
                            variant, seg_end,
                            segments[-1][1]):
                        return True
                    if _tail_operator_value(variant,
                                            seg_end):
                        return True
                    continue
                nxt = segments[j][0]
                if _operator_between(variant, seg_end,
                                  segments[j][1]):
                    if _bound_token(nxt):
                        return True
                elif _segment_value(nxt) or (
                        nxt.isalpha()
                        and j + 1 < len(segments)
                        and segments[j + 1][0].isdigit()
                        and segments[j + 1][1]
                        == segments[j][2]):
                    # A deciding letter piece glued to a
                    # digit piece is one alphanumeric value
                    # token (1key abc12345): digit-boundary
                    # splitting must not launder its
                    # structural shape into a pure-letter
                    # descriptive segment.
                    return True
                continue
            # Glued forms inside one segment: password123,
            # mysecret1234, tokenabc123. A pure-letter remainder
            # (passwordmanager, secretary) does not bind. The
            # remainder includes an adjacent digit segment:
            # digit-boundary splitting (B-BIND-R33a) must not
            # launder passwordishunter2 / tokenisabc123 into
            # a pure-letter remainder.
            tail = ""
            if (i + 1 < len(segments)
                    and segments[i + 1][0].isdigit()
                    and segments[i + 1][1] == seg_end):
                tail = segments[i + 1][0]
            for subject in glued_subjects:
                idx = low.find(subject)
                if idx < 0:
                    continue
                rest = seg[idx + len(subject):] + tail
                if rest and _segment_value(rest) and (
                        idx == 0 or any(
                            "0" <= c <= "9" for c in rest)):
                    return True
            for subject in ("pin", "otp"):
                if low.startswith(subject) \
                        and seg[len(subject):].isdigit() \
                        and len(seg) - len(subject) >= 4:
                    return True
    return False


def _join_compound_subjects(text):
    text = re.sub(r"(?i)\bpass[^A-Za-z0-9]+(word|phrase|code|key)\b",
                  r"pass\1", text)
    text = re.sub(r"(?i)\b(api|private|access|secret|auth|master"
                  r"|signing|encryption|session)[^A-Za-z0-9]+key\b",
                  r"\1key", text)
    text = re.sub(r"(?i)\b(access|refresh|auth|id)"
                  r"[^A-Za-z0-9]+token\b", r"\1token", text)
    text = re.sub(r"(?i)\bclient[^A-Za-z0-9]+secret\b",
                  "clientsecret", text)
    text = re.sub(r"(?i)\bsession[^A-Za-z0-9]+cookie\b",
                  "cookie", text)
    text = re.sub(r"(?i)\bbearer[^A-Za-z0-9]+tokens?\b",
                  "bearer", text)
    return text


@lru_cache(maxsize=512)
def _prose_binding_hit(variant):
    """Prose binding (N2/N3). Explicit binding -- assignment
    (=, =>), quoted JSON colon, bare colon, or a copula
    (is/are/equals/was/为/是) -- refuses any non-empty token,
    redacted-placeholder spellings included (api_key=<redacted>
    refuses); an empty or pure-punctuation slot has no token
    and does not trigger. Adjacency (space/dash/pipe, optionally
    through one filler word) refuses only a structural value
    shape; pure-letter descriptive tokens pass (token banana,
    Secret Manager, token + CJK descriptive). The subject must
    be a whole token: tokenizer/monkey/author never trigger."""
    text = _join_compound_subjects(variant)
    # Explicit: subject [=|=>|:|copula] token, optionally with
    # filler words before the operator/copula separated by
    # any non-alphanumeric run (whitespace, hyphen,
    # underscore, dot, slash, parenthesis) and repeatable
    # (token_value=X, token string value = X, secret code is
    # X; B-BIND-R30), optionally a separator before the
    # operator (token-=X), optionally quoted on either side
    # ({"password": "X"}, {"token_value": "X"}).
    for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])(" + _SUBJECT_ALT + r")"
            r"(?![A-Za-z0-9])"
            r"(?:[^A-Za-z0-9]+(?:value|code|string|text)"
            r"(?![A-Za-z0-9]))*"
            r"[\s_.\-/]*[\"')\]]?\s*"
            r"(?:=>|=|:|is\b|are\b|equals\b|was\b|为|是)"
            r"\s*[\"']?([^\s\"']+)", text):
        if _bound_token(m.group(2)):
            return True
    # Adjacency: subject [space|dash|pipe] [filler] token.
    for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])(" + _SUBJECT_ALT + r")"
            r"(?![A-Za-z0-9])"
            r"(?:\s*[-—|]\s+|\s+)"
            r"(?:(?:value|code|string|text)(?:\s+|\s*[-—|]\s+))*"
            r"[\"']?([^\s\"']+)", text):
        if _structural_value(m.group(2)):
            return True
    return False

def _b64_decoded_text(candidate):
    """Printable base64 decoding of a candidate, or None.
    Bounded length so oversized tokens stay linear."""
    if not 16 <= len(candidate) <= 8192:
        return None
    body = candidate.rstrip("=")
    if len(body) % 4 == 1:
        return None
    try:
        raw = base64.b64decode(
            body.translate(str.maketrans("-_", "+/"))
            + "=" * (-len(body) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) < 4:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    printable = sum(c.isprintable() or c in "\r\n\t" for c in text)
    if printable / len(text) < 0.95:
        return None
    return text


def _opaque_token(tok):
    """High-entropy opaque shape: a long token no descriptive
    reading explains. Vowel ratio separates opaque strings from
    descriptive words/compounds; base64 of descriptive prose is
    decode-inspected and exempt."""
    if len(tok) < 20:
        return False
    if re.fullmatch(r"[0-9a-fA-F]{32,}", tok) \
            and any(c.isdigit() for c in tok) \
            and len(set(tok.lower())) >= 8:
        return True  # hex digest/key shape (not aaaa... filler)
    decoded = _b64_decoded_text(tok)
    if decoded is not None and " " in decoded:
        return False  # encoded descriptive prose, inspected below
    if len(tok) < 22 or len(set(tok)) < 10:
        return False
    entropy = _entropy(tok)
    mixed = any(c.isdigit() for c in tok) or (
        any(c.isupper() for c in tok)
        and any(c.islower() for c in tok))
    if mixed and entropy >= 4.0 and len(set(tok)) >= 16:
        return True
    if len(tok) < 24:
        return False
    if mixed and entropy >= 3.9 and len(set(tok)) >= 15:
        return True
    if mixed and entropy >= 3.8 and _vowel_ratio(tok) <= 0.28:
        return True
    return entropy >= 4.0 and _vowel_ratio(tok) <= 0.4


def _strong_shape_hit(variant):
    for pattern in _SECRET_VALUE_PATTERNS:
        if pattern.search(variant):
            return True
    compact = re.sub(r"\s+", "", variant)
    if compact != variant:
        for pattern in _SECRET_VALUE_PATTERNS:
            if pattern.search(compact):
                return True
    # Opaque tokens: judge separator-delimited parts, plus the
    # whole candidate when it carries no descriptive separators
    # (base64 +/= forms). Hyphenated descriptive refs are judged
    # segment by segment and pass.
    for candidate in re.findall(r"[A-Za-z0-9+/_=-]{16,}", variant)[:128]:
        if not re.search(r"[-_./]", candidate) \
                and _opaque_token(candidate):
            return True
        parts = re.split(r"[-_./]", candidate)
        for part in parts:
            if _opaque_token(part):
                return True
        # Random token split by -/_ separators: judge the compact
        # form unless every segment reads descriptive (vowel-rich
        # alpha or a short digit group), as in a hyphenated
        # account ref.
        if re.fullmatch(r"[A-Za-z0-9_-]{24,}", candidate) \
                and _opaque_token(re.sub(r"[-_]", "", candidate)) \
                and not all(
                    part.isdigit()
                    or (part.isalpha()
                        and _vowel_ratio(part) >= 0.25)
                    for part in parts if part):
            return True
    return False


def _base64_binding_hit(variant, depth):
    """Base64 that decodes to strong-shape or bound material.
    Base64 of descriptive prose (incl. a bare credential word
    or "secret window") passes under plan A."""
    if depth >= 3:
        return False
    for candidate in re.findall(
            r"[A-Za-z0-9+/=_-]{16,}", variant)[:64]:
        decoded = _b64_decoded_text(candidate)
        if decoded is not None and _secret_shaped_value(
                decoded, _depth=depth + 1):
            return True
    return False


def _secret_shaped_value(value, _depth=0):
    """True if a provider/unit string carries a strong
    credential shape or a subject-bound value (design v2.6.1
    section 3, N2/N3). All matching runs on normalized variants
    (NFKD, confusables, leet subject folding, percent/entity/
    escape decoding to a fixed point), so obfuscated spellings
    of the same shape/binding do not slip past; pure-letter
    descriptive text passes adjacency. Screened strings are at
    most MAX_TEXT chars on the write/read paths."""
    if not isinstance(value, str) or not value:
        return False
    if _UUID_RE.match(value.strip()):
        return False  # UUID refs are identifiers
    if re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}"
            r"(?::\d{2}(?:\.\d+)?)?"
            r"(?:[Zz]|[+-]\d{2}:?\d{2})?",
            value.strip()):
        return False  # ISO timestamp identifier shape
    variants = _screen_variants(value)
    seen_variants = set()
    for variant, is_plain in variants:
        if variant in seen_variants:
            # Identical fold (no leet digits/symbols to
            # fold): every matcher already judged it.
            continue
        seen_variants.add(variant)
        if _prose_binding_hit(variant):
            return True
        if _segment_binding_hit(variant):
            return True
        # Strong shapes on plain/decoded seeds only: leet folds
        # manufacture entropy out of descriptive tokens.
        if is_plain:
            if _strong_shape_hit(variant):
                return True
            if _base64_binding_hit(variant, _depth):
                return True
    return False


_MAX_KEY_LEN = 128
_MAX_ROW_KEYS = 512
_MAX_ROW_BYTES = 65536


def _scan_secrets(row):
    """Whole-row key scan (design v2.6.1 sections 1/4, N6):
    credential-shaped keys, nesting depth, and numeric bounds
    only -- no field value is scanned. Extra-field values are
    not stored, echoed, or logged (projection, section 5), so
    a strong shape in an extra field does not refuse the row.
    Returns a pinned rejection reason or None. Counting is one
    iterative pass, linear in the row; a reference cycle is a
    serialization failure, not deep nesting."""
    key_count = 0
    stack = [(row, 0, frozenset())]
    while stack:
        node, depth, ancestors = stack.pop()
        if depth > _MAX_SCAN_DEPTH:
            return "row nesting too deep"
        if isinstance(node, (dict, list, tuple)):
            if id(node) in ancestors:
                return "row not serializable"
            ancestors = ancestors | {id(node)}
        if isinstance(node, dict):
            for key, value in node.items():
                key_count += 1
                if key_count > _MAX_ROW_KEYS:
                    return "row has too many keys"
                if len(str(key)) > _MAX_KEY_LEN:
                    return "row key too long"
                if _secret_shaped_key(key):
                    return ("secret-shaped field refused: quota "
                            "sync never carries credentials")
                stack.append((value, depth + 1, ancestors))
        elif isinstance(node, (list, tuple)):
            for item in node:
                stack.append((item, depth + 1, ancestors))
    try:
        size = len(json.dumps(
            row, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError, RecursionError):
        return "row not serializable"
    if size > _MAX_ROW_BYTES:
        return "row too large"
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
    """Return (fields, reason). Exactly one of the two is set.
    Pipeline order pinned (design v2.6.1 section 1): row shape
    and whole-row key scan, field type/normalization, missing,
    account_ref format + N1 prefix, provider/unit structure,
    then source/agent/numeric checks. Reasons are pinned text
    and never echo a refused value (section 5, N5)."""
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
    if not fields["agent_id"] or not fields["account_ref"]:
        return None, "missing agent_id/account_ref"
    if not _account_ref_shape_ok(fields["account_ref"]):
        return None, ("account_ref format invalid: use a "
                      "lowercase slug (a-z, 0-9, single hyphens "
                      "between segments, 1-32 chars, e.g. "
                      "claude-acc-01) or a canonical lowercase "
                      "UUID (8-4-4-4-12)")
    if _account_ref_reserved_prefix(fields["account_ref"]):
        return None, ("account_ref format invalid: reserved "
                      "credential-shaped prefix")
    for name in ("provider", "unit"):
        # Secret layer first (pinned reasons unchanged for
        # bound/strong shapes), then the split charset gate:
        # a binding-family escape is still format-refused.
        # Validation completes before any write, so a format
        # refusal leaves nothing stored.
        if _secret_shaped_value(fields[name]):
            return None, (f"secret-shaped value refused in {name}: "
                          "quota sync never carries credentials")
        if not _provider_unit_format_ok(name, fields[name]):
            return None, (
                f"{name} format invalid: use ASCII letters, "
                "digits, space, . _ - / ( ) only, at most "
                f"{_PROVIDER_UNIT_MAX[name]} chars")
    if fields["source"] not in SOURCES:
        return None, ("source not in allowlist; only "
                      "official/authorized quota interfaces "
                      "may sync")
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


def _stored_text(row, name, errors, noted=None):
    """Stored text as-is (read path never strips, ruling 5).
    None reads as empty; any other non-str stored value is
    non-conforming (N4): degraded + [redacted] + pinned note,
    the value itself is never stringified or echoed."""
    value = row[name]
    if value is None:
        return ""
    if not isinstance(value, str):
        errors.append(f"{name} not text")
        if noted is not None:
            noted.add(name)
        return "[redacted]"
    return value


def _view(row, now, ttl):
    errors = []
    noted = set()
    text = {name: _stored_text(row, name, errors, noted)
            for name in ("agent_id", "account_ref", "provider",
                         "source", "unit")}
    # Direct-DB rows can hold values the write path would now
    # refuse: fail closed and redact, never echo, never 500
    # (design v2.6.1 sections 1/6, N4). account_ref runs only
    # the format gate + N1; provider/unit run the structure
    # check; agent_id/source keep their structure checks with
    # the invalid note form. Empty account_ref/agent_id redact;
    # empty provider/unit are legal.
    def _redact(name, note):
        # Note by field, never by value equality: a stored
        # literal "[redacted]" that fails consistency must
        # still degrade (B-READ-R30 sentinel fail-open).
        if name not in noted:
            errors.append(f"{name} {note}")
            noted.add(name)
        text[name] = "[redacted]"

    if not _account_ref_format_ok(text["account_ref"]):
        _redact("account_ref", "invalid (redacted)")
    for name in ("provider", "unit"):
        # Redaction is output-only; the stored original is
        # judged, never the redacted text. Secret-shaped
        # keeps its pinned note; any other charset/length
        # non-conformance (split gate) redacts as invalid.
        if text[name] and _secret_shaped_value(text[name]):
            _redact(name, "secret-shaped (redacted)")
        elif not _provider_unit_format_ok(name, text[name]):
            _redact(name, "invalid (redacted)")
    if not text["agent_id"] or len(text["agent_id"]) > MAX_TEXT \
            or _secret_shaped_value(text["agent_id"]):
        _redact("agent_id", "invalid (redacted)")
    if text["source"] not in SOURCES:
        _redact("source", "invalid (redacted)")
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
                        if observed is not None
                        and isinstance(row["observed_at"], str)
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
