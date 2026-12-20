"""External account quota sync + smart account switching.

Idea borrowed (not code) from multi-agent account managers: keep a
fresh remaining-quota snapshot per agent account and, all else equal,
prefer the account with the most quota left. Octopus only *syncs*
snapshots that the tenant obtained through an official or otherwise
authorized interface (official API, official dashboard export, an
authorized connector, or a manually verified reading). This module
never calls a provider, never reverse-engineers a private interface,
and never stores credentials: rows carrying secret-shaped fields
(at any nesting depth, password aliases pwd/passphrase/pass/pswd/
cred and a bare key/auth segment included) or, in any string
value, a strong credential shape (known vendor forms, PEM/JWT,
URL-embedded passwords, high-entropy opaque tokens, base64
decoding to such material) or an explicitly bound credential
value (a credential subject bound by assignment syntax, a
copula/colon/dash/adjacency to a value-shaped token, or
identifier segments subject + value-shaped segment) are
rejected outright. Descriptive English ambiguity is allowed as
a recorded known limitation (owner decision 2026-12-18, plan
A): "secret window", "password policy", "the password is
banana" pass, because note/account_ref are not a secret store
and descriptive word-list judgment leaked its unlisted
siblings while false-blocking legitimate descriptions.
Screening matches on a normalized form (NFKD, format/combining
characters stripped, Cyrillic/Greek confusables and leet
spellings folded), so zero-width, fullwidth, homoglyph, and
p4ssw0rd-style spellings of a shape/binding do not slip past;
innocuous author/monkey/keyboard/Auth0/tokenizer123 shapes
still pass. A secret-shaped stored value found on read
(pre-fix/direct-DB row) is degraded and redacted, never
echoed, using the same criterion as the write path.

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
import lzma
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
# Strong secret shapes rejected anywhere in a row's string values,
# even under innocuous keys (nothing nested is persisted, but the
# sync contract is "no credentials accepted", not "not stored").
# The same list drives read-path redaction, so a shape refused on
# write is never echoed from a pre-fix/direct-DB row either.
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
_LEET_DIGITS = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
                "7": "t", "8": "b"}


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
_LEET_SYMBOL = str.maketrans({"@": "a", "$": "s"})
_DIGIT_SEGMENT_RE = re.compile(
    r"(?<=[A-Za-z]-)(?:(?:19|20)\d\d|\d{4,})\b"
    r"|\b(?:19|20)\d\d(?=-[A-Za-z])"
    r"|\b\d{4,}(?=-[A-Za-z])")
_LEET_AGGRESSIVE = str.maketrans(
    {"@": "a", "$": "s", "0": "o", "1": "i", "3": "e",
     "4": "a", "5": "s", "7": "t", "8": "b", "!": "i"})


def _fold_protecting_identifiers(text, fold):
    """Fold leet digits without folding the identifier spellings
    auth0/oauth2 into autho/oauthz: exemptions must be evaluated
    on the same canonical form the matcher sees (B4-R41), and
    the aggressive fold must not manufacture a credential word
    out of a provider name. A later real credential occurrence
    (auth0-secret-...) is untouched and still rejects."""
    _V25_STATS["fold_steps"] += 1
    _V25_STATS["fold_max_state"] = max(
        _V25_STATS["fold_max_state"], min(len(text), 46))
    if not _PROTECT_RE.search(text):
        # No identifier spelling to protect, fold directly
        # (r28 B-PERF: a lower() copy of the whole text per
        # fold was the foldheavy regression).
        return fold(text)
    protected = re.sub(r"(?i)auth0", "\ue000", text)
    protected = re.sub(r"(?i)oauth2", "\ue001", protected)
    # Pure-digit year / plain-id segments are descriptive-ref
    # grammar, not leet (r28 B-DESCREF): folding window-2024
    # to window-2o2a manufactured the leet-year shape the
    # release refuses, while an original leet segment
    # (window-2o24) is not pure-digit and stays unprotected.
    # Digit-wise private-use mapping, restored by one
    # translate: per-segment placeholder restore was
    # O(segments x text) on fold-heavy input (B-PERF).
    protected = _DIGIT_SEGMENT_RE.sub(
        lambda m: m.group().translate(_DIGIT_TO_PRIV),
        protected)
    return fold(protected).replace(
        "\ue000", "auth0").replace(
        "\ue001", "oauth2").translate(_PRIV_TO_DIGIT)


def _leet_fold(text):
    # Digits only fold between letters (p4ssw0rd, ap1key), so a
    # trailing digit stays a digit: pass2 / Auth0 are unaffected.
    def fold(t):
        folded = re.sub(r"(?<=[A-Za-z])[0134578](?=[A-Za-z])",
                        lambda m: _LEET_DIGITS[m.group()], t)
        return folded.translate(_LEET_SYMBOL)
    return _fold_protecting_identifiers(text, fold)


def _leet_fold_aggressive(text):
    # Whole-token leet: p@55w0rd -> password, p455 -> pass,
    # w0rd -> word. Digits fold everywhere in this variant only;
    # the plain variant keeps digit-suffix rules meaningful.
    return _fold_protecting_identifiers(
        text, lambda t: t.translate(_LEET_AGGRESSIVE))


def _screen_variants(value):
    """Normalized forms screened: plain, leet, aggressive leet for
    the value and every bounded decoding of it (percent-decoding
    repeated until stable, \\uXXXX escapes, and mixes), so
    p%61ssword / p%2561ssword / \\u0070assword reach every
    matcher (B4-R8). Index % 3 == 2 is the aggressive variant."""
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
        variants += [seed, _leet_fold(seed),
                     _leet_fold_aggressive(seed)]
    return variants


def _segments(text):
    """Word segments of an identifier/ref: camelCase and any
    non-alphanumeric separator split, lowercased."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(text))
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return [seg.lower() for seg in re.split(r"[^A-Za-z0-9]+", spaced)
            if seg]


def _secret_shaped_key(key):
    for variant in _screen_variants(key):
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


# Credential words screened anywhere inside a stored text field
# (account_ref/provider/unit), not only as a prefix: a ref like
# my-token-value-12345678 or acct-apikey-12345678 is refused when
# the credential word carries a digit/entropy suffix. A bare
# descriptive use with no such suffix (secret-manager) stays
# allowed, as do Auth0/OAuth2 (single trailing digit) and
# tokenizer123 / secretary shapes (benign compounds below).
# ------------------------------------------------------------------
# Screening criterion (owner decision 2026-12-18, plan A).
# Pure-alpha opaque values bound to credential subjects are
# judged by the generative value-shape classes in
# _alpha_value_shaped (semantic classification layer,
# owner-approved 2026-12-19 on top of criterion A; PR #303 r20
# B1 family fix).
#
# Two layers only:
#   1. Strong credential shapes: known vendor forms, PEM/JWT,
#      URL userinfo carrying a password, high-entropy opaque
#      tokens, and base64 that decodes to layer 1 or 2 material.
#   2. Explicit subject binding: a credential subject (password,
#      token, secret, api key, ...) bound to a value by assignment
#      syntax (=, =>, quoted JSON value), by a copula/colon/dash/
#      adjacency to a value-shaped token, or by identifier
#      segments subject + value-shaped segment (incl. glued
#      subject+digits).
#
# Descriptive English ambiguity is allowed, as a recorded known
# limitation: "secret window", "secret-window-12345678",
# "password policy", "the password is banana", "monkey-120ms",
# "token count is 42" all pass. note/account_ref/provider/unit
# are not a secret store. The previous descriptive word-list
# layer was deleted under plan A: every enumerated list leaked
# its unlisted siblings and false-blocked legitimate
# descriptions (PR #303 review rounds r14-r19), so judgment is
# by shape and binding structure only, never by descriptive
# vocabulary. Both layers are linear in input length.
# ------------------------------------------------------------------

_STRONG_SUBJECTS = (
    "password", "passwd", "passphrase", "passcode", "passkey",
    "pwd", "pswd", "apikey", "accesstoken", "refreshtoken",
    "authtoken", "clientsecret", "privatekey", "secretkey",
    "accesskey", "masterkey", "signingkey", "encryptionkey",
    "sessionkey", "authkey", "secret", "token", "credential", "credentials",
    "cookie", "bearer")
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


def _sequential_alpha(seg):
    """Monotonic alphabet run (abcdefgh / zyxwvuts): a placeholder
    value shape, not a descriptive word."""
    low = seg.lower()
    if len(low) < 6 or not low.isalpha():
        return False
    diffs = {ord(b) - ord(a) for a, b in zip(low, low[1:])}
    return diffs == {1} or diffs == {-1}


# ------------------------------------------------------------------
# Pure-alpha value-shape classes: semantic classification layer
# (owner-approved 2026-12-19 on top of criterion A).  The r20
# review (B1) found pure-alpha opaque values bound to credential
# subjects escaping ("password: jtdupmne", "password is hoolsi",
# "token-kdxauskjs", "password qwertyuiop", ...): _bound_value /
# _segment_value only accepted digit-bearing tokens or long
# vowel-poor strings.  This layer judges a pure-alpha token in
# binding position by GENERATIVE classes, never by vocabulary:
#   1. orthographic case pattern (mixed/internal capitals are
#      not English word shapes),
#   2. keyboard-pattern runs (row/column/diagonal walks and
#      zigzag runs on the QWERTY grid, incl. reverse and
#      column-wrap forms: qwertyuiop / poiuytrewq / zxcvbnm /
#      qazwsxedc / qweasdzxc / okmijn / rfvtgb),
#   3. word-skeleton legality (vowel core and ratio band, legal
#      English onset clusters, bounded consonant runs),
#   4. word-initial / word-final trigram attestation (a
#      descriptive word's edges are attested English word
#      edges; "hoolsi" ends in -lsi, "jtdupmne" starts with jt-),
#   5. rare-bigram / rare-trigram density against common English
#      letter-n-gram classes (corpus statistics packed as bit
#      maps of letter-sequence classes, not word lists).
# Descriptive words separate from opaque values by common
# bigrams and word-edge attestation; keyboard walks and
# mixed-case forms do not.  Every unseen sibling of each class
# is judged by the same rule (root fix for the PR #303 r20 B1
# family, not a per-example patch).  Residual known limitation
# (ruling A): strings whose full shape is an English word shape
# ("satine"-class word-lookalikes) pass as descriptive ambiguity
# - shape cannot separate them from real words without a
# vocabulary list, which plan A forbids.  All lookups are O(1)
# per n-gram, so the judgment path stays linear in input length.
# ------------------------------------------------------------------

_NGRAM_ALPHABET = "abcdefghijklmnopqrstuvwxyz^$"
_VOWELS = frozenset("aeiou")


def _class_bits(blob):
    """Decode a base64 bit map of an allowed n-gram class
    (grams of 2-3 chars over _NGRAM_ALPHABET) into a membership
    test.  Corpus statistics only; never a word list."""
    raw = base64.b64decode(blob)

    def has(gram):
        index = 0
        for ch in gram:
            index = index * 28 + _NGRAM_ALPHABET.index(ch)
        return bool(raw[index >> 3] & (1 << (index & 7)))
    return has


# Common English bigram class (top 600 by corpus mass; ^/$
# boundary markers included) and common trigram class (top 5000).
_COMMON_BIGRAM = _class_bits(
    "////+7n/l9/9P/v//7f////71+2V+/1e+5v/t////xsTTIH//V753++X//l++f//v/////"
    "vf77UBCRD4//+f//1/+d//t////5ud7JP//155m52f//1+up8ks////wMAAAA=")
_COMMON_TRIGRAM = _class_bits(
    "BQAC+JFmlZ99G/m/f5cISAZYl+SA0XkWGBklgU05bhgBBIC5aRz51++XG/kU+d/XvwAQDl"
    "iZ7ZAAARD41++f1/0cWdvvkV48jhgRBBKzPUYZEYyUf/lOGBEEsAAAAAAAAADevZ5ZkVSQ"
    "AEAACBAEgf0pbgkAAAAAAAAAAACAX+wPCgEIAAAAABARJBMRAUAIAAQA23n+CQAAAAAAAB"
    "gRBBEUQRgYk0CEfjkPCxAAABEAAAAAAAARiQ4IAAAAAAAAAAAAAH+9PokAQAARSRpIAESA"
    "P/keCQAAAAABAvCRp5V7+D4KAAAA3+lcGREEEQABAAARAgD//f4LAAABAAAQEBEEEQBACB"
    "iTZYMz+R4CAAAAAAAAAAAAAAaoAggBAAAAAAAAAAAAzr1+GQEEEIFAABiZYJD/+f8aEASB"
    "EREAEREEAH/4vhsABAEBAAAYEQQQEUEQUBGAAF75/hsIJIAAABAQEQQRlUUICBgggP/9Dp"
    "gRBAARQQIAAAAAECkECAAAAAAAAAAAAADuvH44EeSRnU0euZfnlTy9bhqT5IFReRYZESSQ"
    "TL4uCgEAARAJBPmf7ZMT8RTZ//+3aLh+GJnskQAAEPDf/5ef/R15m+6VWLAuEBEkkJfZDl"
    "gZnJETcEwIESCBAAAAAAAAAF89vgkQAAAEAAAYAAAAXzl+GJFlkYAAAAAAAAB/aq4IAAAA"
    "AAAAEBEEkQEAAAAAAABVadYIAAAAAAAAEBEEEZCAACiZRJRUOA4CAAAAAQAACAAAAAABAA"
    "gAAAAAAAAAAAAAXrk+CwCAEAAAAAAADAAbeS4IEAABEQkGuZHGhH94PgoAAAAAQAAQEQQR"
    "EQAIGBHFgVn5fhgAQAAAAAAQEQQRgAEIGBgEgBF7DgEAAAAAAAIAAAAAAJAACAAAAAAAAA"
    "AAAAD+/X4bEAQAAUAAEAAkgL/5bgsAAAEAAAAACASAf/w+CgAAAAAAABARBJARUQQIEUaA"
    "f/1+CAAAAAAAEBARRBEAAAhYm8eU77gOCBAAAJEAAAAAAABKkB4IAACAAAAAAAAAAMa5Dj"
    "qRZZGVbR6Z18aVfih+GJPEkdFxFhgABAABIQAYEAABkAUIuN/llzPxFPj/35dNuP4Ymc2B"
    "AAAQ8Nfvl//9PlmZ57MAEAQYEQSQAQAAABGEgAAAABgRBKEAAAAAAAAAzrXmCwAAAAAAAA"
    "AAAAA9aE4AAAAAAAAAAAAAAAA4AAgAAAAAAAAAAAAAAAAAAAAAANctFgkAAIAAAAAAAAAA"
    "AAAAAAAAAAm5JgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABKqQ4LAQQBgAAAAAAkALn5fh"
    "kABAEAAAIQAUSAHbkOCAAAAAABABARBBAAAAAQEQQABiQeEJAEAAAAABAQAAHAQAgYCAQA"
    "AbhCAAAAAAEAAAAAAAAByAAIAAAAAAAAAAAAAO71/xsBRJGBQRB4m2eE//n+GRGghRNBAg"
    "AQAAD//r8KAAAAEQEE+RFvlRFZBAgBAIF//X4Zm8CAAAAAABEEkJFBGJgZZLF/PY6YEQAA"
    "AQAAAAAAABjxTgoAAAAAAAAAAAAA/v+eG5FkgUwMAAABAID/+c4LAASRAAAACAAAAH18ng"
    "oAAAAAAAAwEUCQEVEQGRFAgN/9PjrZ5IEAAAAQEEAAEEAYCAgAgtw4DgAACAAAAAAIAAAA"
    "EQAOCAAAAAAAAAAAAADO/X5aAQQBkUka+ZvvlX/5/1uRJAG5bV4YkUQAffy/GgEEATEpBh"
    "kRBBERAAAQEUSRf/3+GYAkgQAAEBARBBD12ViZnWWRPXmOGBEEEJEBAAAQAIAfWUgYEQCQ"
    "AAAAAAAAAIy8jjix5JOVTR7412eVDDksGRPEkFFpFhkZBoAMKA4YAQQAEUkE+dPPk3P5Bv"
    "n3/7/q/C5a2e2RAAAA8N//lZf5HXmd7JVOqS4YEYSAn3kMCBMAkD1ZBBgBABAAAAAAAAAA"
    "Tr1+CQFAAIFABBACAIB96N4LAAABAQACmBFkkF3srgoAAAAAAQBQEUSREQAAAAEAgBztfh"
    "iRZJAAAAAQEQSBkUEYWZlEkT64DgoAAAABAAAAAAAAAAEKCAAAAAAAAAAAAAAQAAgAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAEUECAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP7/fxuRRJGRSRp5kW6V"
    "////G5EkgZFJEhkRBBB//rwKAAAAMekEmRPEkDFJHBkRxZT///4bneSBAAAQEBkEkZ/BGH"
    "mfb7XfuQ4aEQQAkUEAABAAgB/JTAgAAAAAAAAAAAAA773+GREEkZFJFhgRBID/+f8ZEQQV"
    "EEEaMJGll3/4vgoAAAARARwZEQQREUEUGBGMED/5uhmZJpEAABAQEQSBsdlSWZttlX+5Lg"
    "oQAAARQQAIAAAADDgGCAAAAAAAAAAAAAD+vf4ZCSQAgUgAGQAEgP/5/giRBIEBQBDQm/+V"
    "f/g/CgAAAAABABARBBARSQAYEQABX/3+CYhkgQAAABARBBGfVRgZmWyRf7kOCABAgBFBAA"
    "gAAAABiQYIBQCAAAAAAAAAAFotDvmxwZWVTR6RlWSROigeWgIAANNZFBgAAIAcqC4aAAAA"
    "EAECsNfPkRPxFPj/74cAABr4neyUAAAQ8N/vk5/tHPmf75UAEAAAAQCAAQAAABEAgRABBB"
    "gAAKAAAAAAAAAAXr0eCAAAAAAAAAAAAIDNOU4JAAAAAAAAAAAAAF/tLggAAAAAAAAQAAAA"
    "AAAAAAAAAEw9WgkAAIAAAAAAAAQAAAAACAAAgAAIAAAAABAAAAAAAAAAAABACAAAAAAAAA"
    "AAAABKvb4JAQQAAUAAAAFAgFu5LggABAEAAAAQEQQQfL0uCgAAAAABRAgRQJARAAAAm8CE"
    "EXxyCAAEAAAAABARBACQyRAICgQAAAAAAAAAABABAAgAAAARQAAIAAAAAAAAAAAAAEQwDA"
    "gABACQCRAAAAAADBgOCAAEAAAAABAQAAAeeQwIAAAAAAAAAAAAAAAAAAAAAAAIIAgQkSSA"
    "AAAQAAAAAAAAACAZYJEBAAYAEAAAEAAAAAAAiEAAAAgAAAAAAAAAAAAAxigKGQEkAJBIAB"
    "gRIoAbuA4IACABEAECAAAAABAgAAgAAAAQAAAQkQSDEvAA2BGGgGAwHhgZ5AAAAAAQEUQB"
    "MEkMCBkEAAGwAgAAAACRQAAAAAAAAAAAABEAAAAAAAAAAAAGNAoIAAAAAAAAAAAAAA0oHg"
    "gAAAAQAAAQAAQAEPgECAAAAAAAAAABAAAAAAAAAAAAEPACAAAAAAAAABAAAAAAAAAAAAAA"
    "EAACAAAAAAAAAAAAAAAAEAAYkACQAAAAAAAAAP+9/zOxpRGf6RYTGSYXb7m/85EkEZnZGj"
    "ERpRFf/S4QEQQBkWkSMZXFERfZPnEfZBG//f7xne4RAQAQEBkOFdX9WzEZZBd3vA4QkQQB"
    "kUFKIRAACBFBEhAZBAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAA=")
# Attested word-initial / word-final trigram classes (trigrams
# that begin / end some English word of length >= 4).
_INITIAL_TRIGRAM = _class_bits(
    "AAACsJFmEZVlG5C5JQMAAAYQhqQAUWECAAkBAAgwBhAAAAACAQJw1+0HE/EU0FXGGQAAAB"
    "ABLAAAABDw1ecAl40MAcilAE4gjhARBACxBAAAkQAAAAAAAAEAAQAAAAAAAADuvZ4DAAAA"
    "AAAAAABAAP0pbgEAAAAAAAAAAAAA3+wOAgAAAAAAABARBAMAAAAAAAAA233eAQAAAAAAAB"
    "ARBBEAAAAAAAAAfjkOAwAAAAAAAAAAAAAAgAoCAAAAAAAAAAAAAH69PgAAAAAAAAgAAAAA"
    "DXkGAAAAAAAAABCRJAFIIC4AAAAAAAAAEBEEEQAAAAAAAAD//X4DAAAAAAAAEBEEEQAAAA"
    "AAAAA++Q4AAAAAAAAAAAAAAAaoAgABAAAAAAAAAAAAaL1+AwAAAAAAAAAAAAD/uf4AAAAA"
    "AAAAEAAAAH34rgIAAAAAAAAAAAAAAAAAAAAAAFz5fgMAAAAAAAAQEQQRAAAAAAAAAD+8Do"
    "AAAAARAQAAAAAAEC0EAAAAAAAAAAAAAABEAA4QAAQAhEgUgBUDBQAAAgACAABAAAABAAAA"
    "QCgMAAEAAAAAALCRxAMT0RDQr/QiAAAAABBAAAAAEBARJgEEgA1AGUAAQAACEBEEAAABAF"
    "AZnAAQAAAAACAAAAAAAAAAAE49PgAAAAAAAAAAAAAAGzh+AAAAAAAAAAAAAAB/aq4AAAAA"
    "AAAAEBEEEQAAAAAAAAAdadYAAAAAAAAAEBEEEQAAAAAAAABcPA4CAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAASrk+AwAAAAAAAAAAAAARcA4AAAAAAAAAEAEEAGt4IgAAAAAAAAAQEQQB"
    "AQAAAAAAAFt5fgAAAAAAAAAQEQQBAAAAAAAAABWrCgEAAAAQAAAAAAAAAJAAAAAAAAAAAA"
    "AAAADGuX4DAAAAAAAAAAABAD+5TgIAAAAAAAAAAAAAXb4uAAAAAAAAAAAAAAAAEAAAAAAA"
    "b/h+AAAAAAAAAAAAAAAAAAAAAIEAazgOAAAAAAAAAAAAAABKkBQAAAAAAAAAAAAAAAAAAA"
    "AAIAAQQQAQkQQAEAAAAAAAAEBgAAAAAAAAAAAAAAAAEAAAAIAAAAORAPC/2wYAIEAQCEQA"
    "AAAAEBEkBgFpDlABQAEAAAAQAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAATLVmAwAAAAAAAA"
    "AAAAA5aE4AAAAAAAAAAAAAAIAYAAAAAAAAAAAAAAAAAAAAAAAAANcvFgEAAAAAAAAAAAAA"
    "AAAAAAAAAAu5JgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACCqR4CAAAAAAAAAAAAABC5Kg"
    "EAAAAAAAAQAAAAHDhOAAAAAAAAABABAAAAAAAQEQQBDmgGAAAAAAAAABARAAAAAAAAAAAA"
    "CTBCAAAAAAAAAAAAAAAASAIAAAAAAAAAAAAAAO71fgMAAAAAAAAAAAAA/3H+AAAAAAIAAA"
    "AAAAB3/C0CAAAAAAAAAAAEACEAAAAAAABv7X4BAAAAAAAAAAAAAAAAAAAAAABMPY4AAAAA"
    "AAAAAAAAAAh5AgAAAAAAAAAAAAAA/L++AwAAAE4cAQAAAABdeY4BAAAAAAAAAAAAAE08jg"
    "AAAAAAAAAAAAAAAAAAAAAAAI97PgIAAAAAAAAAAAAAACAAAAAAALw5DgIAAAAAAAAAAAAA"
    "EQAOAAAAAAAAAAAAAABI9T4CAAAAAQAAAAAAAFfZ/gEAAAAAQAAAAAAAVayOAAAAAAAAAA"
    "AAAAAAAAAAAAAAG/1+AAAAAAAAAAAAAAAgAAAAAAAATT0KAAAAAAAAAAAAAAAAiAAAAAAA"
    "AAAAAAAAAAAEDBCxwgIUAAiAAAQQBAAAAAKAAAAAAAAYAAAACAAAAAAAAQgAgJRAEBEBAG"
    "CVwAQAwAAQEagAAAAA8JWKAAcISAAYgABEIAoQAQAAECkAABIAEAAABAAABAAAAAAAAAAA"
    "Tv9+AQAAAAAAAAAAAABf6A4BAAAAAAAAEBEkEFX8rgIAAAAAAAAQEQQRAAAAAAEAABztfg"
    "AAAAAAAAAQEQQBEQAAAQBAAD68DgIAAAAAAAAAAAAAAAAKAAAAAAAAAAAAAAAQAAgAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAEUECAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAO6/LgMAAAAAAAAAAAAA"
    "//t9AQAAAAAAAAARBBDu6CwAAAAAAAAAAAAAAAAAAAAAAABP+H4BAAAAAAAAAAAAAAAAAA"
    "AAAABquQ4AAAAAAQAAAAAAAAkAAAAAAAAAAAAAAAAA7r3+AQAAAJFJEgAAAABf+e8BAAAA"
    "AAAAEBEkAV78jgIAAAARARAREQQBEUEQEBEEEa/5MhCZJBEAABAAAAAAAAAAEBEkEX+5Dg"
    "IAAAARQRAAAAAACDwGAAAAAAAAAAAAAABGvb4BAAAAAAAAAAAAAJ04hwAAAAAAAAAQESQR"
    "frgOAAAAAAAAAAAAAAAAAAAAAAAAe/3eAQAAAAAAABARBBEAABAAAAAAHjkKAAAAABEBAA"
    "AAAAAAiQYAAAAAAAAAAAAAAAAAAAARAAEACAAAAAAAIAAAAAAAAAEIAAAAAAAAAAAAAAAA"
    "AAECAADAAAKAAPD/7wcAAADgjuwEAAAAsBQAAZkBFBARhQAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAATLkeAAAAAAAAAAAAAADEKQ4AAAAAAAAAAAAAAF/vLgAAAAAAAAAQAAAA"
    "AAAAAAAAAExZWgEAAAAAAAAAAAAAAAAAAAAAAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAABsLS4BAAAAAAAAAAAAABs5DgAAAAAAAAAQEQQAfLwuAgAAAAAAAAAAAAAAAAAAAAAA"
    "EXwyAAAAAAAAABARBAAAAAAAAAAAAAAAAAAAAAABAAAAAAABQAAAAAAAAAAAAAAAAAAAIA"
    "AABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAhDgKAAAAAAAAAA"
    "AAAAABGAQAAAAAAAAAAAAAABAkAAAAAAAAAAAAAAAAAAAAAAAAAEAgFgAAAAAAAAAAAAAA"
    "AAAAAAAAAEEQAgAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEEAIAAAAAAAAAAAAAAAOIEg"
    "AAAAAAAAAQAAQAAPAAAAAAAAAAAAAAAAAAAAAAAAAACHAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "BAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAA=")
_FINAL_TRIGRAM = _class_bits(
    "BAACEBFAEJBECBEBRBAACAAAA8AQEUAEEAAGAUw5DhAAAAARAASR080QE6EM0VXGMYAABB"
    "AJyBAAAQDw0+sZkdUMERnEMAgpjhARRBBBLQQAEAAQAUAEEBEAMAAAAAAAAABIKQ4REEAQ"
    "AAAAAAAAAAwIDgEAAAAAAAAAAAAAHWAMAAAAAAAAAAABJBAAAAAgAAAAAGjKAQAAAAAAAB"
    "ABAAAAAAAAAFAAABgMAAAAABAAAAAAAAARIAAAAAAAAAAAAAAAAAG4FgEAAAABQQAAAAAA"
    "CAiGAQAAAAAAABARxBAJSAwAAAAAEAEGEQEAEAAAAAABAAADOM4BAAAAAAAAAAEEAAAAAA"
    "AARAIQEA4AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAiD0HAQAAEAAAAAAAQBAZeI4CAAAA"
    "EAAAkRAAAB1giAAAAAABAAAAAQAQAQEAEACAAEB4xhAAAAAAAAAQAQQQABAIAAgAABCYBA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACovB4gAYQQmEQMERFEEDi8DhICwBBRQAQBAAAA"
    "CDgKAAAAAAEABJGTzRAR4QSRBcYxICBGAAnAEAAAALBF5xGRBAwRCcQQGJAGEBEAEAAABB"
    "AAgBAAAAQAAQAAAAAAAAAAAABgggAAAAAAAAAAAAAAGABOAAFAEAAAAAAAAAAVKAgAAAAA"
    "AAAAAAEAEAAAAAAAAAAAAIAAAAAAAAAAAAAEAAAAAAAIQBAACAYAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAECgGAACAEAAAAAAAAAAYKQ4AAAAAAQAEAQDCAB1oCAAAAAAAAAAAAQQQ"
    "AQAAEAFAAAAgTgAAAAAAAAAAAAQQAAAIAAgAABEgBAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAACKuUoAAAAAAAAAAAAAADl4TgMAAAAAAAAACAAAHfgMAAAAAAAAAAAAABABAAQQAUQA"
    "GfleAAAAAAAAAAAQAAEAAAAACEAQQagOAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAIx4Dg"
    "IBQAGRRAyREcIQKCh+EBPAEJFwBAAAAAAAAQAAEAAAkAEAkNPFEBPRBNBVxhAIIA4AAcAA"
    "AAAAkNHFEJWUDBEZxDEAEAQQAQQQAAEAAAAAAAAAABABAAAAAAAAAAAAgiCAAQAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAAgEAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAABAAAAAAAAAAAAABkoDg"
    "EAAAAAAAAAAAAAGaAAAAAAAAABAAABABAAAAAAAAAAACQAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AIAAAAAAAAAAAAAAAAAQQAAAAAAAAAAAAAAAAM6xzhEAQBCAAAAQAUQAHzjOAwEAABEAAA"
    "AQAAA99IwAAAAAAAAEERFEEAEABAAAAABU4E4BCEAAAAAAAAAAEJFACBAYRDBSEI6QAQQA"
    "AAAAAAAAAAAgAAAAAAAAAAAAAAAADHiOAQBEAAAAAAAAAAAJaA4DAAAQAAAAAAAAAB0oig"
    "AAAAAAAAAAAAAQEVAAARBAAAEgBhAIxBAAAAAAAAAAAAAAAQgAAEAQAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAADAuQZAAAAAkUEMERFEERk4zgMABACRQQQAAAQAFXCOEAAEAAEBBA"
    "EAABAAAAAQEQQQGjnOAQAAAAAAAAARABAQQAgQGUQREJCMAAAAEAAAAAAAAAARGAAQAQQQ"
    "AAAAAAAAAKi8ijARQBCBRASQEUAQCBgMEQLAEQFABAEABgANKA4AAAQAEEEEkdPHEBPRBJ"
    "FVxhiq/A4QAcAQAAAAsFXLEJEBDBEJxBBIqI4QAYQAGSgEAQAAEAgABAABABAAAAAAAAAA"
    "CDgIAQAAAAAAAAAAAABMKY4CAAAAAAAAEAFAEB0oCAAAAAAAAAAAAQAQAAAAAAAAAAhgih"
    "ARRBAAAAAAAAAAEAEAEQhEEAEgDgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAEQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMq5TwEARBCRQAQBAUQR"
    "WfzOAwAAAJBAAAEAAAB//IwAAAAAEAAEkQBEEAEABAEBxBBy+M4BAcAAAAAAEAEAEJFACB"
    "EIRDDSsAwCAQAAAAAAAAAAAABoAAAAAAAAAAAAAAAACLhWAQAAEIFABBAAAAAZKI4BAAAU"
    "AAAAEBAAEBWoDAAAAAABAAQRAQQQAQAEAACEAAAwAgAAQhAAAAAAAAAAEUECEQFEEBAIBA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADCKI4BAAAAgEAAAQAAABi4zgAAAAAAAAAQAUEQ"
    "NXgOAgAAAAAAAAABABAACAAAAAAAAPiGAABAAAAAABABBBAIAAAREUwQGrAEAAAAAAAAAA"
    "AAAAAAAAIAAAAAAAAAAAAAAAgoChEBwBCRBAiREUQQCAgOAgIAAJBABAAAAAAYoA4CAAAA"
    "EAEAsNPMEROgBJBFxgAAAAIAAcAQAAAAsNfmEZAEDAEJxBAAEAAAAAAAAAAAAAEAAAAABA"
    "AAACAAAAAAAAAAECwEAAAAAAAAAAAAQAAIKI4DAAAAAAAAAAAAAB0oLAAAAAAAAAAAAAAA"
    "AAAAAAAAAAQgCgEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAuAoBAAAAAAAAAABAAAgpBgEAAAAAAAAAAAAAUDEEAAAAAAAABAAAQBAAAAAAAUAA"
    "AAAAAAAAAAAAAAAAABAQAAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQBA"
    "AAAAAAAAAAAAAADAgGAAAAAAAAAAAAAAAUMAwAAAAAAAAAAAEAAAAAAAAAAAAAIAAAAAQA"
    "AAAAAAAAAAAAAAAIQBAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACgAAAEAAJAAAA"
    "ABAAAYAAYAAAAAAAAAAAAAAAAgAAAAAAAQAAAAAQAAECAAQAECAAAgFoABhAAAAAAAAUAA"
    "EAAMAAgAAAAgAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAQAAAAAAAAAEAAAAAgoBg"
    "AAAAAAAAAAAAAAUAgEAAAAAAAAAAABABAAAAAAAAAAACACAAAAAAAAABAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAQAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAA=")

# Quadgram attestation tiers (r22 recalibration): every framed
# quadgram (^^^word$) is classed by corpus attestation - tier 2
# attested in common English, tier 1 attested only in the wider
# lexicon, tier 0 unattested.  Two miss counts per token (common
# misses, attested misses) replace the r21 unconditional class
# exemptions: a feature class (x-final, loan onset, reduplicative
# shape) may only discount misses attributable to that feature,
# never pass a token outright.  Corpus statistics packed as a
# 2-bit-per-quadgram map over the 28-symbol alphabet, lzma +
# base85; decoded once at import.  Not a word list: judgment is
# by quadgram-class density of the whole token.
_QUAD_TIER = lzma.decompress(base64.b85decode(
    "{Wp48S^xk9=GL@E0stWa8~^|S5YJf5;#fbN%3S~fD7+U(z%`QHsE51Dq0ZWdUg4L<8!Qwxq%=hN`"
    "L!L>2C@BI<H<Kn+JYm%dl6cNAt1<?i%co9y4cg^Y)Oe19WvsX(J9GXN;+CgLAP3FOu}`ZzX=Xs@8"
    "zsF_B<w7!NF`p!1|qkt<{r)*KX}eKh*fi6LwjAeN=9uoK)H^dYKgZF~f7|m~T=DTg}Hnl-OK;DY)"
    "AIx;#(cnuuwF<^Hv}#=q+iXL+XY=~1rMj!W|g94=K+=4GCKi7oFQ51M4jmpG^nX-^6m<rMGcWV4X"
    "%*7qqqy#IHZF03#Zg<k<h=kqA;z%ctz;^#8iHp?y@zZv$gGASN8xYxn`;;4}EinK4Pf59I*&~j4~"
    "mgQnu)Ss>A+!NClYmSyRtRz8~8*<D*6%Uk%>L&g8Zre7znN+@bGjL>_u#aB4i9xTN*Kb!m7AJ3r&"
    "T?(L7~Faq%v~`HaRtu54=;#S8kxGUx83lBw$F%{8BJqt)uNxSmlL)|5?k8nmgV!gh+iD~hA?~vB5"
    "!-m9-$7_^cr(nNKAHP{m8WJwV2}MiVJMs*a~PG2DDD|^O-Y>)~tegMGe^I{EOVE3t;_nAq1hE+BR"
    "3exHK}7<9}_gHj5mHP8GC8Zb1;eW1*?hP0`e*uYFD!NWGoqCh?J`VSxs}PpraW^A+vOh=sq7Z}@d"
    "^mmiI~ZZF7PI#~dfzOIsBZ#sCW`3T^uK;rP?e!C&)Fv$z`R*-iP_9*K?I5%8%1`n`P>O{4HI>Amo"
    "C3MMyiPJYwf`t7#Z~5+wZ0er5jrpZPd<fd9gGzNSrF$D?_or7Tx3Z#mdtpUS_z#B(aE&J?TBC53="
    "8*_^zOLQeT~C8Pdz3*%<*CPMvsrKa20PHAHLWBsfz5)?)DGB@`Qr<x0#r`crJ`y}j2>+L1f7!!6s"
    "-s(b>?euUL_0h=T3Q-e(9uw>>HrM<al(h%x@|%^hMQ3G@V+HasSH}+l~@o1*?cCaflM3ez3r4tdw"
    "Qg6YmaCJl?9Bxk3n^S+gNY@zC~6Ub8)#w+<IUun{p)xoeU8>SxZ5i?Wy~ODNlUZBNC_Ka!haH3fX"
    "nY(KSrLnm!Q^pAniT_6^~`4Qhd1)oe!h7MO`cgD~{d)?PSzp7%mr1|5CVeu9se4Uko#c6@M;%i5*"
    "C+3aE>yFFcdJ_}I*et7T=H6?&iO%FNj8(H*j4^7rD(Q(p<#H7*h%n1Weahf11c3|wWb7|omO^iab"
    "dQqS-Wz(9U*3vd9`z&0g(H7?kaHZmJAw#cGxZ{QeO8(rjc|IZKzHdRBE3AH?W+oQ@4qIe!~-I_M`"
    "xY|aXX#cp<5xlj6M}UnrvkpHLQ6R?ys=73|Y<%vk71+&oBaM6j>sqzX(t==|{#%{-MR_nNOo0oMl"
    "~xT4sMZrY0z!V86O6W4H(O6HZSTji_=!wG9P0hg;-4AW%A;t2_TI|ATOVc7!$BHN^|~-XAk7q^*U"
    "8zEf(-I+i6r;Nm=X``xM;j_^E8y@jeKp_{o-ivHucfrVQ3!K6;CB;4bNjsIWT8#W|<%eWsbTUJ>^"
    "L==p($cYqK?Ice`&;6JZ(bCT2!u!5wr#l21LJqaNkFDyQp`3~8WIh_Fs@h06V)|kRj)_?+$1#?nB"
    "fr`kb1#gctz6gErNl7A<@%`tTYTBafsHIBZvx07Ow8*!C2+IcC0gdRQrI^_?4p|<F1JN|j^IxiVl"
    "vz6Z$ihn13Av$UokiD*};{=2yJ6IsVq^6#jtHJ7cZ=1?K&a`nPm4haCCDyW7Jr%#M=1Z8lU&^4GF"
    "E>VC&GL{`{{};_n*v#>KKdu!l^Bjzh|8ajAt(C8i<a2h-La&+^coH!IZbf@3KHkwj)=;fYzI4C(W"
    "t_LbN`(099fF3o-7ri(;IVu}|&gM!qC184e*fFaN4%XcZHR0^zD4jjtK!)M20EX0e^=D<x8z?y*k"
    "Fq{$DrX4Vjv#`~dep4S$CyEj*+JmjJl(v^?F=0-pQ7n1(UQUB=18!x%c=E1zLCy?f%FpT^=U2W@E"
    "peNKC)!uAFFH3LOJ%EOfO20G=)Sj)gU{a_v4DO0SkpJk3X<d)lGR>ek`Vc$0;cn+jDT*|Q1}1ll+"
    "PxJ__&-yPgS9rU|=f}S{7LTy5R2;1}EgdUO+0ExGcXQdx~9nn>AJ=4YH2GVFyG^n;ih|ZSr{FUB^"
    "oEaZEw2qf@LnEFOgvFQwP`qALu&iw;1uat|kpQ(J8?(h|=>z4hx=YJe-aac7g8{m|(JHSL_bI4ny"
    "E7hbS%In*)*$Tqm4VHhhQ)7Z34?Q*592GmtQAo3dd@M{b7@2|8X8mpGUyXu{_K4zo!2ByQPFkgk}"
    "@$U}oG^TD+@G2w(H$lRwz9%rv|9FUC)HVk!>jzPgFIJ33bz1RFoQE4rmved+-5wBy*$=L~m1JQL^"
    "6V3<sX{61KA-1W7Fa-$1ldjTXdwpfhMUtp`t{|Wx|;>PSx#F()yX^v5fWiLzO_9wBP6qwXk+jv?c"
    "{x0L+VNKlP?!U6_c1je_V5zVLEvLd$`g^&9MgrP6dXxj+47o*6PdnmqGVE(Q4d8s$0@Zd&56X$cy"
    "6*<MKr*iHq0Gu}mIu$_EO-h<YIz(5d5)r|y{@CVMJqWw0ea%BM%MmPbymhPpFgP!`#r1Pu|JQ@E6"
    "o+|AucQV|Pm=dlaJomF^DUD#tN7PfXx08JG5CZB2jYXIyEe<8Zq+Mln%I&YcJ_Sgu!IDIlBKxjEv"
    "hh5){(Jf883MXK*`s8txek-+mBFyOBd^`vZ7^j6K_a=cBvUxj|3xN9D1<F!CLFdD}tzQ^S1nWonR"
    "_YCoP#~a?q3g-kLg~E&P-_RmBDFabO_kW=d@Gl<Yr_%yW%Ruft~zVQq7IWY9ZQ+vz@G)xVo4U!kA"
    "H=eN%9qog4@7#4Z*=9Y+BClCDcr3Xw#FHo}&!>lGx0WrmWAIy3+q=xapi;+)|M$GDl)3!5$r4p};"
    "8shI+iudeNV2x`2nM-$dOmRub-uP%)vb+nY_w#~!xXv~AZ7^lE}wFGLUIseC1!LLHoh^-NWIdYnK"
    "Bx+W?sK>(dz7VxSO0UP5<s)>Y=-=#^<#|r|crJT&x(xJ&)#5&&6RN1UH%HS$jq!lPA|4Es<*11@?"
    "@(o8~wh=2UuosZ0yR|7h9FW{&E6KzYQ2QDNRjcXlwBsyLd|qsV0Tlyb!&kUUPjK*D`sTRm+bP@~0"
    "P=NJ()yqk5F01zgam;Zx=v`T&kL&#n5TodMkGo&X0;XIXb&ERAc~f$5-(fcfOeHV=2PYDdlgPrUi"
    "tTpbOZ-{;n&wU<2FLdmjZ^=9S};KN^eJ0FOEV!x-q)nM{1a}{W_C}D0k#I;8k_4H984oES|8$BeV"
    "|<iwJ$E@$FY7$ldP?%@$JIZ&t66KK`(z8v~4*N!w_~WSq@^GgiQ+({zcMf68Z|eu_U<3lD8&CvVI"
    "Lo@0~HTdD%+Rsu0l&QGeROvAp+(sw)I1kwl^VROc;-hWZqK`#@-jPrMc$WcWxj)POVozlwhI(O0p"
    "9bb`_0drWrn=5~88t}~~%gWm<_CD_?Y4A96PCu(P-0}@Q#6<riR4$A!+#Nb_Ai)-VoBJg5t?1oZc"
    "_jqW7#8RShjvo(kE<g3_^9O0ZQoiT(QfrGrtgOKm&?TLJ_mL`JvDHKHJI5CwRgJo+Pfkyc;1MC77"
    "KW_tQ9r65*lit!!CFN8t=xf(9g~gPts(Tl5XF-g+8dzmgES-f558_oOM{k`7nQ;Y>%Q!5Si+iRsJ"
    "3<QZgE%7)Q>o|HQvJotX{v)FFK~X!=CgbDLDMqpX?Uhs5y~j!Y4Ii5&kKHd;9Y;l2*6m&ENN-G9s"
    "V_3U#wd!)6u|EfS+R#Gqgpool>Ny9ZZu*|H(I9`q;(VJ0tY*0CDFxS)RpN)owMCzvtjfaAOzsZ<-"
    "IVR^-2TkL7Zrvw;7e^oWN<XBlsT@IO^1}0<{6#7?ibgc7WGXyfX%Lq3EeBu=rLo`RA8Xk^3TMOGT"
    "?5L6G|!YnDw8IrXWDz%3r#bKAyr;*s%r6cfM_TB01kFQIapCD>#a|M?(pGPN@4@dqGL}Hhk$R_7R"
    "k7t|Dbb~2okV#+Ys^24_emxjhDlOI_fA5nTxwtbC5YCF{agmD4l!0J{>j;b=+2tDC35E$(TUA22@"
    "P`o*x{(mD-Hasr}r80fLs)XWFfEiG!2x6mQ?5s6#*l4LHIjvFG?SDJ5Rj!~LY?KYxG+%ds7$hb(f"
    "wwlPDVdicV90G$+xJ)PgcAMz|{w7E7a6%_QONA1KHIjE}#inl97c~WW@Wt+r8n+A_Zt2lFx`(Fn>"
    "uy9vgY5PV`yY3;zl5ocoD^Crlve1U-H0T4O$5jmv7PS_+5Coa-uUgNeqXI6JlsmWS>JMWRWBd(p_"
    "M}cmExEUc*S!EyI6Spg*g>~|1H#^AC1tI8Kjlio=W=g?3?J6zRv}7t$sU53cB^{qW$OLZEI+W!^L"
    "5!gR$e0Qcnmc@I_%UFx6!Csq6rUWxlgHtQ0TywAc&hj-Ilv76jn>J^SPFEa0E8PP`Ny+$LH@%3U9"
    "3rLaiKQ80I}N{|6O?NzkzShwSg9Ycgby@zQ)dldN3$y<qk(?AC^u=nay;C5n|-A7{R=Weyy4oBb~"
    "t?k?iBj_|g|pH266>=GPgljMjNAxU9#BBu9!{d?jVr0T)_@WjytwiM(|y;!#TM65Pi_pwp)2fE{a"
    "u+J)VYst{&a<)^zUV51)n#56j{R4qt+W=VskQ+t#q<*N)gCfiMUTY5OWZBV<bCI$fWZen#rS+s$w"
    "%n-3?sL<_lm#XFQbx-sOzdoSrCC0X7`fOcR7{VU#&FT)Sb*6rJ$0AmA~2ZET}!=r-5t0ath*E=L="
    "hKW5`hLIQu;tq?f6DS@{Ez3xyrV!XCFi>k`0+hMn1y9MwvPF;egW8F0a6(11m<sdLLwcyjbPKjR9"
    "K%byQ`*<h+(>!@rFr1f}CDKR2owMBCbQL!29!hY0p6MqaLD5LlIwz!pcHfW2WTm{EWTMyb#sVFmz"
    "WXBv7sEi^I*now(x4LMLs$HGW0%&aWw#pAIypySJ=<#6PJ0yI35HjLA~(ywJZujDthO{5I9WuZZI"
    "jGd@5f}86vR|rj`@t0fe^=VYRiYR%IOp{(?bSkblMao+eLj<Z@kie(5t$&b!D!tJhw|F2HelatU3"
    "`b>8$`48JlPgiL8!p0eRV~+$3v0-r3HIfV0n|<NxpwzSGWEni)j*~;_qUW4Zxf1d5t=mGVzAXcN`"
    "YMT<%tS<kSA=RB_CN%bmM>2FSO4*o5;C7q&Flv;kHp=-qiNol5ug}mL%iMEQXRqtCf5Ji#O`ferb"
    "d9ezRO<dex1`-UEG`wRk3Grq~7g)=kn9JpWj@GLe=W^l)nyAGyO5F1H)GrDQOqx^ewN4h826<^q1"
    "$A|LAa1_qEbUfpC8fV2}`4>OgD<<>tuZ;mm2;40*DWM6@^vl0gUV=SKrqTNc?7@U@89og5by)GE?"
    "l=KM%*u7X8FHh+O7tO9Dv2hd?%&zD|QU<nhMySRJ{noLJS$>VV0;4KLn;Ley!DAq3$9eTQ;+LeG0"
    "VijfYAuS5x@hYkuZ#JXWYXZ|Ri(`_c4B?HiVA`%&efblSPcw7>cAS=L>;_<*xUnAay8^L89W+zkW"
    "OqfK`F5ooH#axJEU!qE}<Pss{JIcm&{ypCxTOIm{#HZK|kI2_zY~oN>hWVCBd2zU0ac29t0R*sfj"
    ")K5x(7bAmio7+db|O!3TTld;kOHpU$$cT%7{-7OVec!{r{dUr~*vH%S(5P==oRtMbzbM5^~?mNXH"
    "vbxq&Spi^fa>y=Nz+3A;Q#&YZ#m0;_%Fnc=pTbjIWrBzl|g+W0yMrG8Y5Nqm_LAL@Zyy?oZPX&)v"
    "2S$p>EI@pDtc>k-eF<7khM4ZXuobVGOJ)2sma!Bu4w%SuB(XY>T}{22{6DEC(awimBxRC2zdB?sH"
    "zcJyn4TvOg&QOZo0En_9|VG$Sejq9iA^xu2!n?NM`UrEN+RDXXPDbPFC@}6sGZR4zIie^GxXOfEG"
    "nu;xq?e3T77MmUwJZ+#GRHj(n!D+f_pfnL0_N6JA8~2c%><soM&}m`xgPEiuPz&C1>NRNcX&zsj!"
    "ik0>GMbpY4@gQOX(IJn{63cb`2fA~3Sq>2bD|r&SzE7N<2vO$O~%p-Z4WT4A996Vz8}*MeeP(;UH"
    "fJNW1qh4K6%@__fWRLt=ZI!?~MWz5uVcS==&){fc&RXM|ZgXMTRC2*YcuFW1|NF$U^7Lutga{MT*"
    "$u6BBH(3x*@@S(MYc(vZgoHT3I5fb`z32Npk{!G1)6ma>QyR=t|Cyn#zr>P!_7+Z?uZ5i~VPA^{Z"
    "21^@Fs10<pidyFeXTV$Yaz$;HSR`q>eD+1LjBu?xHrZ75*3}V$qzur=!a>gBz9gT+|XBb;PFN%m)"
    "knOr@YG7bnO64FALR3E%Wu4^iTupw8#B7PXmoqn6$Cd(|t}KDT$lkn@!f;*!f?sF6Rw&S8lvQ6&U"
    "q7xbYb$bc#M;pth6bG;r{%)8*WNy<s~UPL3TcvZOykQ0mx~1gpT=*OtM*s&snfyLLzEsHAClJ(5&"
    "#zJ8iIHHB@<;BylZq}MZH5Cv=+mp{<M2Jw-$6f675$=)V^TF7M1R42v?V}2Nr3>I(gw;B#s4hv!C"
    "(g_$uyo|y7+#ETK8h(MNu?(jo^ucwwWnAE&9A@*8j8Zw8ufn5zMpZCL-PPn@z=yI`%JRp{p5nMKR"
    "%u+In1o1BYLLLS=?~~kUa}N|I4MwJ45&wPfm40JY@!H^4=KR!xV8vtv8*1Whr~sZJ<#{bkoeMFeU"
    "f9ZyvxHnzQ(6#;P)cTdQaCTd|PnFR4wBt6;no@<y&LiooFA3wlFe;XHn>lm}olec#&_~l7yWb&CM"
    "h6aV=oFFwv&OBq|TgjI)i1dt@oKxau`CYcd$-TErbcFRbQO&(=<}oZ{@Gr&8_ylzGvj02gK~o5_y"
    "e`%edV`~uvn=v9g%cjwOxuD>lbtUK1kL0#T^O|3n9f>eKoz8phPTv|O6%j+FZ8$~TK%+D$lELq&e"
    "Sa!63Sae0!#n%EMzVW~Cc2qUUQEQF>x6vFt*$?`ci50L$=O>vnxMdIrC1tW>kB><14Oame%w?y8y"
    "_Gs7Kc}sB`$Qgkjigx^dMWi<|A$|LA{}?4`TR%}kd#}Y)XpEa_0PQ=YNu@I6JlVjr!q>TI%~0SAg"
    "}G!5N?JcV&D5MVkBR7?ze1lKa};qXFjn2zh*C8SMi{bH^3*VAwqP21Du8o9!cSVA<Hx+@mi6ID~6"
    "IyIbnKsLHfQhp)2Lon*PZaR0>5xrB8|RLHdF`*&t%dG7dPI_xW8UEbmAhv39f=DeD@`z}_*Q3)`p"
    "h@LI~*jdHOQBUU;hTlhgD3~qDcxR&fq=NyZ)cfC^XAbvyoCyW~&b-sBaz?=yJLO)&V@w75t)w|%A"
    "fwn7kN6F*hcl~B9j7C0EFI+Kv;x4l^29Z6xHa0@xvn%^8rexnnpX>W1XEB+em1F%GEPo;w(QyhxD"
    "Y6Oi#c$H*?83~%dJrToue@45ouRc<*)-m^zz}Cvrtns?C>k#beK89*+tf&B@M=|kTh*n{*)koi8)"
    "opuf2HO~kA%tt9slpNjXkSp0m%qv1jIvo`)mOpti3Zyz)f5Lx^99p>Y_?1G^`^)556XQPg-H-hCZ"
    "W6g#m<Yqp!Oyt+tB4IFxp*$hIlvaRiBH@3LFciJt1W(d1fj2nx^h1S1Ty)l5DKM{2^Xw$qqDs-fn"
    "to@`4wiy^D?BA%S@n)}~#>UN`xtEGdhdj+>SAKS@7eJ)<vW#skE%N{#cYR&YUpf&gEzDD58DA?c0"
    "U5m-1nDvOB1J{LmjGH4n(CjC$M6>TosTH!-e{wa^p}w<)e=J*<Q#%e^IBefsf4#u#$Ud1AP5yj;h"
    "_2iKQMuyUNGTI_T1DY1K4pwV01(^H)Bvs1C75{_qa)5V{`#}4LI3B%|IFmAcms_ts13BDQz6*1_?"
    "HIwAGbHsLtiJBJ8UqjW-|uUnJ#G?X149Ed;1NMS=Xj|JcBY+68rpx6+4uXewzKCiXUS77;_+5*qP"
    "w+jGUZ9GcGHKt=cp#uLoNCM)yj|`r%CLmH6Sl`FI3mmZLpeRagggaXbI^nDQ=p9^||krtg(K=d@U"
    "iAVD!S&XrLVV+xdLh)ME8^iMpGo5*Pm87h6Q{yBW|`Lwl_oGu#!*Oj#DOZt=ixgl39fgBivmn?JZ"
    "QLROY$M=ZtnV@Q+XDEy8XU`88ol&=O#Z#(}sb&;EY&ZN~{JnpCDW$@pMeo7zh`2gT&W&7(Q2_2n7"
    "zm$|9^sXj@gR_kLt!%Q-M3k8KZ!Moa<ob%Du`^5iX5ESi9okR^6P7m^Up%v>S77c{uCj{mI3UsyX"
    "?KR9JQ|gY;esz#We*KB)wUcKIb`ka(3%eAMzpY21`i6h^f7cCXs>U{kha9$dO6$+T)hHOGXn$@9X"
    "5s0P6D-xFYOxCsDo7W9M#@2xzGkg7z#}`jm68HAy{rF%t&~*Z=!*D7N96Lo5wOx2-)Buj}wbG#yF"
    "6ar5;Igy7;P*SrPa)tkh|w;n4f@ndD)?v23$?9FIWa~p^N`Ah|_%e5uP49IF;vg63GGVt_0q8*B2"
    "I_6Mi`{A)z2mYE1+~0>3hJPB1!jHP}I+YV7RZWlP71GPP)0MY{GY1|hJ%1k8x?$bp?XK|r!u9R1b"
    "QYGt?xqQ&SigENxv=X`{<CD#YS+~!;6clKJm`iVs0NA19|?82CN(cwR7R^(l~r4qoPrm16iu7W|L"
    "yV>1$}#K8Fm-V3l4{R?CA(kKEUdW5NDBOSc(p5x{7X37hbG4C%X71!Vo1B@ZriOt~UdZrjqCRCOg"
    "9Jf6FuK;Zj<06b|u~<Hw_N-tCHFUVCnrFwv$NIcTPNrrW;<ptxYZ$tO49;1m1JwPgI>?q`H1^Q3e"
    "bmcA~*JG73nw9S5bAjX7}*80*S#DA`Z%T`Co^xugPk0dB_1DfeAdVauyXU=m$EP=J3u?mo-1Rb%w"
    "&M7$6LK1WGF;s+j{+<KMC(OOY?Xtsx2IG6yEJTv)!BM&=>rqn(zR-H+{138SiVxqdF$T`X6q_{Aq"
    "&_B{G-$1X5%i!V-A>DD;REjJZ9&b`Tt18NYsyx54N2xSLZIiI4><c;b-+1KXt6xH?xUL;BuO&0P@"
    "NbgDZ9X1z7doWiBhmljS^;@2@x?L<NM5|1i+?8Z;3Wg%_yN4YD|H-LTgvLVNS9c-Nl(2d1r1b6;j"
    "Ji6)v#WO?t~TBwM%PGUVNqOr(WGgKs)bjvm%oU2*_JZIHywYZvGKjt!t(N}=(Ht0=Y4m#X-Xx>(0"
    "juJgg=y`+Ia{aEJ=j}IH0UbL>#;nSE+m1e-<HDgs*dJISwNH+g<|7?<wDv-_0Fe4nbxa=+0E#!OH"
    "!)TzST2fnHD5YLP@?(_tXJWjxOuCE2kMOxF^bat}Gsq8m){Z_noJsG{uOF2tJlm{FnF!;kWn*P4w"
    "bN05k{!I-kQQmJoYI4zdX2KyYi~}jK5B~v4vM9tA1!D;sCOVJqq4+Px*KHAkz@Va7EQ-k2Sq$MsU"
    "Eo`oU)_gS1SH<+L$pAD1*fK7Q+-D_Ffm6)4%LH%u|(dhWjp<JacdR)_1gk3IEiqm*hW3Z89`4|Dr"
    ";s!gz+nX0MiUqLy3?u6%#YK3n}Pc27OUydY(s<_(DmQsb#x=8*~HC5tT`>OuF_{n|;WPs~9U?dii"
    "lB}R4P0OOheOvEaeUnbknL;LbTorxbZ@QAX;OJAs7OSY~$8we!2Cc9d#%fGIt;l)vvah4R4sFVQ0"
    "p2~w}DAKH?O>~Q%wXy}N<C(wJzjIEL{@Qd37llw#I6(N}3zrXWM#3<K0lz?kOUo{vY>X$W**^V_;"
    "<C%ly?$9%0Q%;3l0hdj5yN3Tsw;9#tvfaiIY9~egh_c%jxkRBR|@$T>KMG}I2oQl%4wYUZ;8DORD"
    "J+NG%hnMpd=a>aJ5`~-;c%4Q71Z{*PuTb_|&={@x+<O0?5+;s@rC(Y0@o%rmRc;9*=p5p05mH(fi"
    "Aqr&-d5CUJr>n`-`wF6Wn5Iw&_afJ}k1lRl)gbPqVDTzkA>XHF`m<pH<c>vkL7BU%5duZiKXnVp)"
    "R%Jpg&+S9s`bAIaG5r+x7b5{LBig5JpTdIm@%lhv7VO+5ELvZe07I+MH!KW3wo-4gT_CloU(Yk1n"
    "U#(hg?#WnXWkCERX_(^DD^_5GA)rIE#K*?Xg+*hR{nqNd*;}ALgX>h(Nmmh~PJ_YWkbZR&)l*?@y"
    "m?SzQyVV4m;9R%NoICDhOQqqve>Z(7wg!75T$)?A{i1Y6*ZhnL^?8_Y52LG6P`pbmE!mLG(^xmnF"
    "p${8Qjs(hFlY`ImO<x!h1bZH9MO6Jd=M%xQYY%MB;8-8vMZQTC|(RM!Z6eA03a=F_+NN#U@wtJPG"
    "hH@lK?fWS*PsF(Dg>d)dgORZSqz+#F2>;F-o$Fp^y;J-DR`n9gZ@P}1#K%jVQrMQG4Zrwu|=nE$2"
    ")?Sx63?OSUEco2Qc549@_pE*10kPm6W=VG*-PUu|WdiRe4ByD7qtBG8I3&h6S+=qNP11DWHbfc_g"
    "Mqk)qFrpGX(5**Nw&fkZs>}GF@|Ii-72q&?#98I@UBe_;RK_yn0qen>R{d4NrIjW)1i0IF{a_B0K"
    "dJFDt7J(L{nQ&sZ~vgy<7~dd1uJA}QO_|`YXgS`jHt*jl~upB3$%b+)gm*d_8vgTtpU?jaPaSXtk"
    "2E#;!a_c66d)T@okkUR9>MQj^Cbbe}{|Fg%39ID$Wqsb*jp+E<`!VWG_%lIY|?b#A1FVi@bPr>9l"
    "{?qdV0h2*yBysC5oy92JzkW#8mg@Z%KApA~4j6mHo6LNER%4Ufjb=Le+1H=2TvpLtgXbBB3|aJNa"
    "@1R;5DFWR}2|2I|0xb51|T3j&umlX>3j?;D)<GEw0$Jq;N;AXHpe{Knj9DgALJq@!~-N(U1_*>Gc"
    "p40&qQrgc(sJujkCIoM8-JXb1F&pM52UZJ&y^E~2EVCYrrPNYa45y&&f{&_~lE4}H3@w;d4YuPuf"
    "}4iKIz>vGHicLV-46zmr-9SJ(r@Z0dBUS#iFv~1w+U>ENNcumM^LN<Q0}0J-Sc`wtPl5<&57Mxt9"
    "Q*VT_q2s2jK;Vov#+KCQ%T4;5>|Tm8rzYIrv^JrxkmpJ=STS_*(qu@zy+^w2c%$4PZypzEiLPXE~"
    "6`iX`MVrd??Zyzc<w3yn{yr4<Z{Fw~Cq821TJNp0q-tnNSmp^s|ZN@l6tfZ0LH$sAd46X+Z1qRGE"
    "7^gd$kuDV?_HHmyNQNUU7Zm}T3--Vo-dY`fc5Tj*k=^(zW4AyEOCXmU=>333ivrmL^0s#@fcY7!?"
    "#?K=+h8sQtwr6TAg{+}x0y{=S#vO88ztFt}!!F~~CZPUAM%`y(ZWp&l2gn*OsIz85w;ICD@T^MQL"
    "i6ikng&NEMcE_eYnMg!q~=zUq4n)0Rk*n?sR(_zkEGC*msA92j&L(opOHI{uR~k8uUoZon&w1&pJ"
    "-h95_is&wH^NU1mJ84@nwe5&Ib}+%`u><k@b_yYXWlmhmW4PD9ZpTGfKl>JG>&|JuRIEpAdn(fdL"
    "*Md;B<|=DHDY%tX+wMLVp>y=PfcFgVh&jLBr`z$@$$xPP=Y46D$9jU8v%DmmEm_rL{GH2P~Bi%at"
    "Mk7Z4eGKFCh-Hwq>_c>=()*EL4M37>emYXy4N%%Hqrdc1Xm)b_(*TNRqeHdRiePp_cG--U;j=z+{"
    "YFaDi0VgK}>IB-x1woShyAO7fUc@z4I~~;xFB4*8HjG7?96(S5S$<F6Y?Q<uS+R%QK+zC+%q3||$"
    "Jy7AY|zeDMl%RR3)k|I*2^rEGYbsCvDQ7=Ez*{|)|RaU93x4s-D&U^)C^3PW$IT_6GE=VF8asH*4"
    "v!^ZEpSp64(qyg<kNr$3&)3^GTYL)&-F_hd0vNw4KEaI}wTF88Z>pk#Oi}gI{kS?HnbF2Pz~Oplz"
    "ARDX@SJdvY_1()3*jp?<$#QASsll5f3p?`f>)ER@@WBCYgakC<E7)?-5~`#?0i3KeTId{@nwJ+j>"
    "yT{CPcG=;9Nh&6?lp!Z0te3wO4kj6b{`yzkgQo36`6%4Vb3;G5qT@|pczb>4TzJ}Eg6zA1TxDw;G"
    "OXys5)E)OAH*EMtZa`1(jWPI6L3dADRZ5zZs(c*<MRU*rpoVS$LsIoGQRqhOgY*4*)MEajphYZAz"
    "$&wE(6LtcMDxLgfzVkgoT(Gi%E<M8EFdpdAb}>8!VGO)$Ai6+#cu4DwYWvcLXz~|o-O%Pku0+_vP"
    "$R|U-FG8sw(ON1Py|SV^!qm(cSMVd_cUYorDMI_~b?BXk|)`#9UGvT`OK;efG`PfFj@;gKkgLkkX"
    "_X)OM)gK*#?Icx~x{Ux@3nisl#%c!?<3@T6XnY#n=>M#{}bFak|OqK`v}tEG9tre8dvYK;S!b<HI"
    "5SJe;aN)i**@8yG7YhFai^vo=?G1K@}I@@QBeK+g?4MAzwmoO`10iQ*O7BDzVs~Ty9yFRg3<rp-s"
    "H||CnL0fhgsuhQnawOqxpUiUSgS{)xny%XX+b5j>h7yI4d!`}}5Y9N*s$_>^sh3wAp#LV5`871ls"
    "2JAU=tv_Ggn9&DJcg~JTkmK=X^Ja8ApsXq)QT4No;ks7>P*wRZ(|DAbL~8g=7|thqZmc|?|8YAef"
    "hp*1Bo@URys>U^`OhN{Iy?d)Ie|$1N**U$4mekfX?NAG#phiZbk7YZ}x6N8m1EJ(Cg}P3;#UMg@?"
    "t@Sm0Ls?WHVPUW6}H<*iz&*L|cOV(tl$<av*b6;P(d(W=X5(-!pBg}%(9kG0wb`1j9z*kvhFI}8>"
    "kBOUNbkTTG?ECo3wtqB!rOTy=Tjn?`s)u_@yLMUk|-gt&Cni8<`kiVXb2X``!%6wxT&(~BnqEQ7t"
    "_4?qKP=exdOXoftn(>vAZgB>{GG1gN&m)tgz$pNpL>XP!0d;nRkiWEXdv?+?4f=(P8XP}SV=onf@"
    "E&@rulie!`o{kxskQh~?1ktI{QOOQb~)wZL*Q<?Gck%g1GQv~R+8pOR2$FXog<o=7O0^L<14k$;4"
    "zVkoa-W2QS)|`TZYxr<xC7!{C?Il&Kb6UkM$88_!*$FU?{j|$w^GQ1HkwSFAeCxX%7g>LZJEFB&;"
    "Se_kJ#{Mj5|Q%2n-vnnIVaWC7-g!KIgQr2j3(cMr%zPRUfdL%bsq%Ea@d+x>-stcPU1$|ve8xkv?"
    "$`0Z!EgtG*(v${q_dR^ZjQs`Q@Q0PioY_Pp$)W}vze9jOuQenij=Rx#wokkBsAgvi*k9Gk8O5zwG"
    "8~z{uSlFi*ua160XMP8mSLe=^s)rnn26<j4FuW}h75qbX(K+ZY`)X!>{?NJ(u%~(0rwH_eyA)DwJ"
    "QHf-V_$^GX6;>uV2K8gX7PO`RR9+-&kU<ngLvV9GSpBFiol-1cp3IW+EfHo6Vh9<uKYUYv!4=fd+"
    "3L668yP;)i<|J3)4qKTX>yEl=U%pWN`0qLOO5o9H2*LYyYhdgA1{05uTeip-{p=YOa;IR&M4pQdD"
    "lict{sc%#W7>?|7O=d-Gsfppdpc5cr*kAV&q+W+!ISJS_PzPv*!m8cAYc14`M!pt5j?8T;YW`eQ)"
    ")Qei6E`UpHVeip+1?zs4*ajsj?O7>7Qm?=3|Hmgc>xtk%9D2^G$Q$iLuACii|r?L|@*xr_}g2ci2"
    "&M)|>;#ag7ivwUkT<DhHu=bz;hSxoGElGda3OLglSJX4&<5cf8K^zC+u~uMcye_AcDv9XJ`}b<-I"
    "f<CSDA7P~8lm28UjeVpp7!Y(+E?W5)!J)77rUtXLr=+UZTxehehupWe)L_Pr-~|exT&7dP7E|wJa"
    "0Y1N@Dm9H20RFo-&ul<m*N`UrSq+S2dD6UGXQ3#~oous`H50<#(FScNu}`=}XrRLA@jW>9+Mi^X|"
    "79?g<cpC@P6~dp^Wn19$!SpRq_V$s=#`AX1@xpNunU_{QKT5?_KKZqMW!h_febGT6#dr-5E3P!Oe"
    "5N|WKO2rTGS=)3Ge7c-4=>`j^Ilau$9h&;x}qV6qD=<6r5jY9+DGi}MGXyKEPjL&e90uaP_msA{U"
    "dB??p8uA@puMw-52Tf|Yvd3{uhu~pp?haoybi?QK;V<R5(XPqMOsAta*S}smOnwn(Rp4AMNI=8s*"
    "rAm0rJ@R--%M_a$wF2t5p|_Yi#=|VfulmyR~V^NA7aAcbm_|$C+zxTI<5TY$eb=$M-mCjg>l0j-K"
    "hi>4H?RH!*?rV#6#lc!p^ezb2$qf@C!OogN*oKX5G+y1fX-==l!k1HtigzaB`+sNv*6zZu%)gx6J"
    "=scy&@BR2kdNQWkX?+^wf919u;VN@Nl@W%T;!-aq+>m5h2ySQ@y;!lsUrgEbQJb@3?BMa<8iy<=#"
    "lYus}1AeE3rLGYHQdm5&?C=IQRAuch;Z=>F$40cT)o+i0wbfm1j_%<nCke;ZzI<UyWdsJaZ+cMy-"
    "$W|w>25_26r3-WX)QY8^`+B-Mh@WUGn_VMP=FOA_QV<^*9S1S!r@qRn4r3I*yx|Wsq*Y6nSED^Qt"
    "KV<Ol{HG&iAW7HdqEjD4ueJL8pz$;Y1z<p*C!JzgqYY_23bhjSk-W$lPriF6$fa}&4jkCZ%;dE`X"
    "{cw0ta&(uSRw5Z|!{QF;rC}v8$$K(xyDv+jpi=t;-9l{IgCND9p8kWiWSCna4NDV2Q-fi@oXn>sg"
    "GmqW?IUpETr*tOBhU&jh<$FCqCz6rmuwLFn_ijX>GZ5$8e`o`=##mBct#K3GNZ?i{7)c}8j1wTDo"
    "|L2+=fl~W-tfK`BW!2S5Rf~*`2@hXfIx=P@aPtaHNYIamWuGYTwTPmxXsti_R%g|g6q9<R@4y#&O"
    "klt(ktw=78?65A7k(N57Pj_3e@P}}cdId1BVkqH+C;@sO@9Rs!)5t=5elxB-5al_Sgi9GbV<j>F{"
    "!Yneay3C<sx=ZSV6j%{IIE9gH(23F_Xok&5yH%WXL62l!Znt@a2=m`NxtW{%qt2-Am2{csM(|Mi4"
    "ERJD{fq!2`XA{#S>0?fK#Vy9W#n$>w$L6z>0p~EP8=Pbge2V#E-*yf|8ZdUBQVv>-b%f+%CtOv~="
    "yA6u&TxC=MO;$H-Sy1nwz!jYF(anH;ajVU0Gi$7g;`Tc+08$p=S}I{q$mM+~J_u8iBZbH2q!OKWE"
    "=jwQe%M@FB_*Y!H${fpTaM1ptax_UF1%>Mrrs-!J&d8$kZA86DwC4I>{`VyVXe~Wy|!Y6RfE+Ft6"
    "3W|k!D~W9@nBc4Lkj4O7$sD2Ek)itT7Q62d)GlsyTPLHG6ThlA>8jT5EW!xO^-fdG9k`#FYK$+K&"
    "hOJ!;b*=Jcwp%I)ni9T@f3QbPHTc#9r|MO)92vcHJPQQF38`cvYn+c%U<=CS4$*ACN6^bAHN<!i&"
    "-=udT4y^YlOvXv2VDt7YQ_g93AekXC<cTdMH0GFd<+KRQ)%1e+pPVG7DNdSi=ZWDM$ycDLcK}9(w"
    "=Iwj~hof0dFXdSqPc?tIS9_nP~Zb0X_8e!t1o6>w}s20*C)wT6T(UzYl^av6*kJy5MY^7jNrDxxY"
    "=;LD(M=^PANXt8_^M*BmWr{?AQjkIRxlW3^jOBxJ5-&$Jw)yvkkD6!|+onBmmUhjIv@lonTmY-c_"
    ")d_yNMwbh}0_HY|E??H-t9HjaC3wu<86cHu*s`s^FYFv({pY+7Jtw|0q62J62m2t9sIt!k$jd%|?"
    "R&(yK1zc@=QhNLBKo4_3EPQP>H&I-3Yr=VH6oJ(Q8<;W_C|s>+p=w1@EtTP>P$Mbjn4+RC3CT`Z|"
    "5EL3ACEr&!Ylm`F?dvn|AQmnSKp_(2PU`Hwb{|09Tq`3g_V*Ej1ffXr(=z!IG9&wB7Z`tCnXUND9"
    "SvzECqMDaZO``ay|EYT@A$*}f^wP3`(4r;?-<ecW|fNg_|83i5VeB+#V{cfjGE*l)hvrW6Yq3DK0"
    "G21e1~0Qy4xQuaB*<`=Zdw*PuSDuy>_BShX!obUEX3uIqSBb@z}O@fJ6VXlf?4n2?8$o&ry6;#vZ"
    "z}Og}?&#tr7g4k*)InC~2UB=gZTd~xzRo^t%6z7bjv4+Z4H}9_h_-Qh)S8&2?BOW`v>{~H3HrbWV"
    "d5$iaWzj#+>kM>@X%ZRqlA}R&A7Zm0Y-$^%!u)xyNBj<<C}nC1(%`$e;~~iSC}ml&w*2n>j1Bz7>"
    "#!>hww@BA**TQ1`E4QgXksZt$sSc@hWt0hS2nOjNoTg6?fu3hLYhv7E;6F$rVIN%mo3e;4)T&|4s"
    "gm2*kZOb~;7l76dd7!rpt@Z|CE(;n<wn5AU09+AiD-tO(VRDg=s3Tj#HZ2<#AC{qaTIA@5XcyKj;"
    "y>GTBBm-Gdk>9A6$Qns}Q=lQ;Zf#%Qs_0h@?upN4Lj;+c;t;w4F|I@-cG1Do@3~;Sl>f-Or(NbI~"
    "52GiOuS9d2E4QA6X9}Q~|51m&uHW{>Nd^(d2$}ToL;8CjU&gAB#|Px>Y%b&fOw#>NZFLfQTEW~H8"
    "Pxo}m`VMj_;l!-bI^Iijsdcf-MAzC8G@**^0E3&sSba2hT<kpby>~6DV~=cZ8<SvP=nVSY0*WC^G"
    "eU{(!rc38b>AM_`UCUh3?Ed?BcgN4O<6jb8+AUg}w||QIRXJ`n7Wki|iL~<WJ&@JkQ%TCf=Ut1!~"
    "6)Rxl0%d*^-yUgvCt^p#O7kjAmsZ<!V{1(G(M2%=`H__x;5233l;*jh=~%1_+!a*t~B$a>A1R*uq"
    "sr}i4tQgA!;O)Ot(Ap5g8I7m;Kwbr^y6HpX!*28X`?>)vhcRN%jd$#qN_Gtk<5OjuMJ2&Gs<tHd@"
    ")*l(y6?6vbWTq*TUVXtOTb3sQ1v+zOz?@ge2$$bn7%uaUX9V{Q)>DLBT6!sdHC~c>{xd|18Di@`Y"
    "p63-d^8heFJ<tnd{h`G_&(TBs0)yZRf4IVNI=Dlg38TpV>EAWaZB@2YMac7ccK+tHM5F~vU8bVFF"
    "c;;E-|4DQcgRGSgytyI_&v+Sg9z9d&u&7rF-Oz*cStaCv`qiTemmQ`bt*lG*ST76PI;9|A2nW&y9"
    ";dtWxs+JT=D>j<%<2ydyY>i_38gLNls+8APs`z9h|3o!b$7C&0Dm&nDf2K_)*=%sIeOQx5|s9&1a"
    "10Kn@sV&i5R4wyeQRdG}dhehA28g`t_R#Axjjp#CxK}YyFVFX1=UT^~WH0+0fh>S8xC^@#4D(c6?"
    "7xsf*rGOk1wP3WF|NS^Bz3=0Vk*dbdc2n*vfm_sqcOKgCtSZB!*`J*rZ4a8j-O62J@%z_I27!)zv"
    "wq(QHTPtjBE(LWBPnj0j;!V{eQBWtGKdDfp+a`PzcjjzION2Mxwf5(y~YsPy-ww#-X~9LnGe!SZB"
    "ra4%su*<nAX3)DQH7htEj7_vTczObZ-3HD)<pV3C)RRHjm-Oz0_&-bgACilc-YiPuLyH9gRAy4OD"
    "6yMicQ82qab2T9L&{<|=bxs#MQ%)bNX3yCrMnwjteaU2QT(q5cOQ{+CqrC&4fGiy-xDth)b-FmyL"
    "^rnmnDg3Dw$4JpE9PA*(5_ShxS!%T>|h^GAfjE^2Ed?g^x=AZsBl_LEAx(uNi@lM|x?O1`kiQgz;"
    "p{nbLv%J+GH%e|~%u@r$x|qITNj*)65#A-3B=)Jj(C-AxfH-nG9)B{GO`gmkMY2WD7J*;2jVnr61"
    "^o_O>2JA=|DLq+mc6ePm_n++oQNc<Rd=L92q?pn0RjxBrbBqRa=Zsk_e&&+#Eb@pR9Dl8X=!8CB!"
    "kE$Byb&lQl^*T6r`??m-gE)B#=g_Z8e}rD|q({kc?0ax}osHUm@X5XrMI=N%UgG@maBEq!^6C1b}"
    "V!8y)1gA)76b0rTgy<&qo~0|u@66YA;vX_11x!tN`j8;%K|VWj|jO;OT-py*IS`Q-V9qkE6gCpo7"
    "Bgejb-Nulu#hF9%6$~KN2)&M1EkBFEX6)4Y$uvM_$zPJ{A4|qK4Uj{Y*x3K^IZ!1|EzB2kge#4mK"
    "I_(?e)2+%S#+Zt;HrwHy*6Do`We=)#{2Y%SQv5%l_R@!F1PzjjXohaK9X>lge){Zt=74bdd`D*V0"
    ")Wkc$+ph0(}B-%q3j&S-XNsP@E5YA`1-()cP`BrX6m?;u$hZtt`zrQ`k6n?+5U{yB(XiM1pAI!BE"
    "k2D)j#?R!2W134M+N!Mfay@mWqK+(Cw{{^rzfhGj_M$hJXN=j4aj0+M$W<=_5gR9a1BJ{WDaguZ1"
    "<qe+=6S2m|743GyvyjW`(o0z$Kr?a4iP_f>fN9w!M?nHvNq`6xneLwXT*XXSn#0MOJ)X{|9C!`;T"
    "r?Fk~+sO!Z4s6%{{2f!;4;|Vz1gb@O17=Y!G)~zNAlqe)sS;XlVi5>=?_q8$2p3JN&Co>(&lP=Kz"
    "mn8rWKGJXM?XXMbFviED!(+t==7Na!X0FIM^iGm-!<E=C4B;8cJJta((Ltzo;t?nd<n<_mVM1K#d"
    "4Bejj}d4BotDt|`>^yEWke4HmLSSW3t|o&hd7*}q}^m0ed4A5_PknwY3J;&fYiZY9R*^T%)ixUkD"
    "03nqvRp;j|yxdvzE<gQQDM?gg-KwwQ6)S;hawT>c+?I6WVLtyz7oaBxeU3gF)(zc$O1mxsgT#LQ="
    "4Yfxo(m3sBx1O8_TaM|nZ`wPi1r$Rb8UQc3|wgq>jG0qh`DXVhMma~NIoA_w*^>a+pRjlqWay+GN"
    ";OhMH4f5Z!=I~a42K=0hM6Wr&2($T4;(Pwp3o(0~=8^|yGqWf>X*+A3&=pHm?3QW}GQx1y*bszJz"
    "&S@wtCHE6wU~)m!4f}%+bI8u0?+DphgkWMNiH-7p^pho7d?xGEqO6BC;FDlvgjO3~@d59xr0+X|w"
    "aBunghW?e9Sg;8%DY4OWD_Chw2bin@C$urfZ_IcgOZHjdf~n)UVC6dl-Rc2B!_{_vkft>63)^7;e"
    "pUvw}b^fsYqPbKnleRcU_K)n8G?k&X#<Zz3)~?&3pNNfmcU^8F_vCS)P8{pr<B=LFsU<lzQ1N>j3"
    "FV2(+NmvH85HH9Dmgc)nS@RcH$fpsN-W+K3;qC~cEn3Pcs;gmU$e2v}>6Eg|-RRuD4IFPM!*z?x^"
    "U6l}V$2p~r}uRV&dqBtT{KCn1UyIZk`lhXaHpR&%*sgykqKAdb0?H=X>3X4Eb+%VdtRt*#9Yv-?&"
    "8q41}01FCS5<aF;g<}Sq3$Jp91J~DsHmoBiB||4ye86yGN7%2O<#MMFV!$;kauTyhZ~9rpEoyBTz"
    "#)#~seV%Dxbm>O2WKmJOd9%1%E=pW?^t?4Iz$?l-A>4Da-`{JlX#h$HI=;kkcPU)dpz`BdJO18Uw"
    "p|#IBlL*_vH8bc*u{%L?7OT88E6JwcC2!pr6`?Z#*j3u`w^_-xiACH4`9W6K~ekZfv$H$3leFBX3"
    "wXiniG{omSP*R~_9x2vwHFe2MqM2t2U3MCIuiKgnDaLqlZTs>}&WM{$*Mq%f4q%!PQC{;Ju@j520"
    "u(GK_DJjLG6XQ0|Re!6vb@Gpr6x8R87FEle}V)rTJOerq)gjG$~lsq)IJLluun06Ce@oSZDDHHgU"
    "J?2+9K-V3)iF2~i^yxhdRh&W1tlxS?Ys-K6@P~DH|C_<59<tY{X@K_P_dMiWk@V@R&tEk4;}2q+;"
    "S;WJHg;`FIbUEjmE|v=N1)%Bf5z-r_=w2;;s@&R8u+OF62+Zb%1iEXa|<sX?0lE@vHZEOFaYBm-T"
    "joX+U6e&XW3*Z>xhSFPP+|jqm&s#xTJEl)M#jDzhgp;X*O>1Hg8>6xtAv3KLVfFcjS}9Fa}Ri8+T"
    "7;E9*#%JB-4?EQ~dBa#TkTbp&3IedtlSQ0`CMY*z}=d0Q#*bYq~Z$bkB)Y+nug;n85SIkBccSA~E"
    "N*uy2Z)1>P7eT5U$BTPL!$F}K1sGuXjrOdC-PJ2R~U@Md`=UM{er&AAp3&jEk5YPwwk&<lWVi3-X"
    "MA;^v@op=ETp{I;B^s>^oaA`g=M0w*tpkb+zBJ?^CVI2{(@P`No6OFKGWA}`mXlN*X;Lt@3{M{69"
    "WyZ;=sYmCt&C{Uy{j%~p$$3FZ33k<yPm%5=>NDKa?DP|p-%r95mh1_rdQeAaq1NiEog&ZLK-n!^B"
    "Dzd_4gCN^3FuS0*Sltu-OQ|6Cgt~%N6A$o93_8DWV%GY8#z8lU;W6X;u`xhf0w@h<7z{POdl+8H0"
    "|?HW392*frp@)B-1t|Ne@*_UI=`CupgSc8}a+60~p0NzZ`d(hcC%{p8sSslSi!Lrx&`)4rZo5_U$"
    "c>V<*dFPA3&3%B>aC01nRbyTivME}2hTT#ozqOBc_$Ui-kw{Yc2kpPKws2o-}!)z~T&@6S23s+SA"
    ">Ph@RpQ^2@Zax%LT*b<>@^c~gJn^gBMf|dcAzuEH%_8SDJDJ>vWoD&mD*q4LDR+`_twdn%YgN#Ur"
    "eN=oPCk4;+B=XEM4YiClKZdPAMJCAK^YZmg~0%=ttZCH9iEu|mp6><IHIh1ypVOIdPsm!p88SIVQ"
    "W4<jM$JMjDD=QaXK<`ZKRG^p5!}@H6eFj@k%g24GCKH?(+iY%1{nu`q>2Hd2WcH<8DEU&+oegd~+"
    "aY@I=7%rBAp-RO|2tNLhwlEF@&ZqEY<sFNu)=0<b^_C|~!Co60p_st=iCNaPkN8(qy7=b!;f{KYN"
    "N9(zF%HRgbfzFd6=k^WuE523ND{Y`WzNEn3qFC&DL&gRj#<Pc$%$<~39a`DWV;(r`gH}#Qo*FI~b"
    "YA$iud8ijl3A;qA?FMHHbn{~xH}tO-XoS77R|)gs<1c~VbBtUj_hInDe`qP#L`^*ZiDU%#cMgc#b"
    "6BWq6vVeYsPf)t!imxpi-uGsCN)e#Sxt77cNTWo%#O}?7I%6LftIh={T7Kw7rP{)t$OKAL5WO9cA"
    "*tU5Lcv>qmeUiNE~532kB7HVMf3g)va^d=ku)l;u|DHr++#@q<&l}@8pKd)}(UItL1j!Y6Im|DTu"
    "V8N-Ht#wT`S%UJtMqXa=;J<l1cVVsNY17HuD5LBxv|MboczX#O5N!jQOroQMeuY<UKbAoFh+f@QW"
    "DJJs0l7g$Jdo659tq3L-&aFNRAhb^CJ58Z^HeZ_qa$i&rK;eG*yF#onEfid0_Vj&TR8oQxA^=f+n"
    "lt9Whzaq{UR)<Dm229!)u-EcPpye4e4^nFw`zZjg_pd)P5L83CZpTZ|$skUgP9}7aY>RJF^G7x+%"
    "pNM{5@Nyws1KZJLQyI=#gg^lX>DH_>TGrSvU7)P4pmYddo9PBCKG&+uTiaB@>6pqOd4ME9q7>RqJ"
    "F^?2pJ*z7$xEf5Jrq{RKyU58T$b=Qj)x|CWc|VA9KUWX8mjhWo|Ohf=VRVbo#%IQPK&DP++vl7`*"
    "`z4O4y43$NNVW2-=ynb9myrg=;CR?gU;7|3)wSVc_t00)(s*cv{o05-75eM_8DuqSKVlk7%w@b?o"
    "^krH3v&yb8!p=hpHHaY@KL*v06V-t3Krsb2qi_rNBC)}OEIN5#ih6j`T!&Dyy<r}N($<FSe?gg=Q"
    "_>6c@+k-z5sJ&?>5fAG5yEae}CX6;3S@z0NT+#LsJESeRs>LQRgdHQijufd?5_RDO#2)``W#~y?)"
    "l~1Zd#mmZLK{3((g&Qw<B8v1W-;p34RJ`VxpSmNB2jq)@AWLb>;kK^y5JCV@spJEFXZF1=L4R%d;"
    "{_afD-*7@PxWOD<wdvKNq}5u97TWEZb{4MXg5Ni6o__INpFGH!=DliMXgUJRy~^H@{+`@Y=Sdj$("
    "Dr(40DvU)z&Ox@x0yC@H+^ZukIj*608y%$sddaG25Nc(jCtA2ENhQ?7R#xb2%(yPnHw`L(Df?z*%"
    "VP_{qQVLy!B9rJF_q3@rau+$jTaDQ~oXaxI_%;6`LaEM`%kC_mVmwcfcTGz8a8P@_!ZM%YTxWu@N"
    "rbsqa6o7Kd^alAx868`@K0?4`WRERHozooDzcv!5(1r-1!Sw%HZwBec3p0660)~cus?_U@lKCC|u"
    "Lc+?5?{3I(r+cDiPk-8xM^cG(D~3P&zHeqw2JSw4a@&%MmHSEOxS5TUaN|d&$5J$2fgH~@-o-E=A"
    "wHL!}ze6X%?2gd+vP)JpM+5mFB6vl~j+>o}$tE*p64&Or_`#6JsB4ico%MZIJ(6wcE_3nu^>hgu("
    "S&G5;s1|3d@UtmhjI)pM2HB?#NU+|*qNQoLQ68pVE_rB(qGeUQs_>G)zte3iv<sfQ@OD3~f?`plm"
    "7PtrQPqkHS62f7yRM*!Lm7#bOrmzNO(Ha?Fqdzj{{m4Q&8WR$>-GBv8|6WE}%Ks>?Mi}g?@nTuRW"
    "5t)S5x}T)%uY+!-#wvljh1Tahw3@axkb!z*gw#+0vaF=NHtPt(x2#53xD3`8hIculj0JkR?dW$u8"
    "Cef8(Y{2}k#ck{hTdEQs1iX!O<^mytNe0Wp*5dx((~2^YDQ%=z!GSpzdC-CE{Rn)jgdb20t>jem-"
    "4j$%<4)5Ut3C!l($&TuRaX*ZzKLzjDyhs?NkWcsZ)j@col_CGF2=al#pzkA@vW6<eh}bmDEZRHnX"
    "&Ha79R?G*R9uB7yi;5eQMeM*nsiQhE%NM6~Rsj}n49NY^sMpC+<ORnqqGi>`Qk0bqC&F=JTvLRZC"
    "aDHk=$kk?0xatdLErbMl&C(-+;TCBm+3C%X0;q$g{eBnl^k7k0*|Jwx;q;oJ?XhL%8#Gu0?g+oMf"
    "`n0m(PIrP1UjLh~ohJu#0l919*+kQt;o}mNtx{#X-<%Lw6=!VHfvaMVUroAoc2xFi(!F}K0w}8B6"
    "HA<hQMHeMf|Rd<)g@i#frec6pl=*F500gPQiE@nP-N9h^c9N5DGD>cD7tZ{S2w)xEerVV*pRT9pT"
    "np^gP69BT-}*Nbv2%HA?96_eTWa;M(+c|yfF=)4FnZnD(LEo1=f0^*4@RJa_QQROscA~tecx8EVx"
    "O($F_lrk235&KhuxIPIkhz4vbs5%v%;1c4&hX=CvS<R6IKw0R5mXYkXPSDtp$4GjO0u*!>ANtVpv"
    "4nVjnzHXO)ZuS3izB)tnl9>&krVC0uvI4dS7)PR+W`>9a@;=)$1?`WF#7yzCWY5%Kmz3g9v8SY9L"
    "+NCB;PE4k>Oj8<e9l!T3MnyJZXbT#Ww}jP3G=D??TWuHktpYG08k8^E>+BlkSa8Io{nTfb@f&V3+"
    "n#0XsJs<57TL6nBARmFMxID%a$Uk^SH^xD)-1$ve0q95F@TMnI`oy4aRio-GgLRnX~&iD*5#YPWj"
    "WwvQb=Gi(alWiFOZh?eDhkafN-Tn{ySXM7qXKJ*-F~jDYOFe7h52x&e_*wl-N8wkzq@7VA}U!Ofl"
    "UmasH1|7YP5|DLDR&XEd#s&x0w6gg0ehyFbCjZx$xvp2(E^aS+^#Hgw@4I4seqjM~S+tQD8+4qxK"
    "!+7KtF=5ZTNwYjS@bF!Skq=Bfw%uU(=4D<0jUDZnQ=kbO^(*TLQDImSm0<x$xv}a$}(TnRn<e`}s"
    "-6)=bn8=mDD5!$B;xk#cn2LNT_%h;f-g0LYL6t=r>-8p8KkK2SpP6<$b0WOWc-dVh*PYbxWw`Mk7"
    "#r2bj`+U5cQ}e1cA%saRADhk4z3#V(sI&|)wJmqi8Sq~d&C7!*Z5qx42B~uH+Itp9<(jK>NK_NL6"
    "54d;}+u<Il2B8tqRKM(oC-I_70dI4XR}ZGsy{2nZulJmEnu=MY;QO6$9R=MrlM8h98=+W@6(=2lc"
    "^Rs{VSB5Xyf#_&4Xc_Xe}X!LyftPKUT6tomoJg-W~edg1K{E|U7VCs_HhKZ9I4W~4eTQ+eO&x<2u"
    "yEOewi-A;q*FjWz8+$sTw0eM{r*r=8lscqqeeGwa>)fzW3`@Ek|FSjiJCU0=fC}8|A5AfCh2|t#9"
    "iqd}d1v~}c1|D=bF^fxYD834XBU{4DeY_}7o5ce+j2$-<T5LHZ-1zOW8p}VPg~pGaRfr`F`u$wNJ"
    "nMcphaay#(E1NZdD3p5q8_uUi^)IvX%AzL?DiOT(;}@;rF1z*3`rnG*n<hx<>2=!_Y34~OOpe_CT"
    "wcj(b%0s6u7PewGbDdCRu?7&LVkM9t~`121aJ7<<>wzls8`0GW8C(Y?zPTrK2*W=rud})A?$%Rv4"
    "1a0T19MRxOr~rK){&gg8oYwS)e8I6+sDVfK>w9;|MN`}_6HBoF#M&i;&!M~HuszdJhSa{4EyeG0^"
    ";&(#dH+9wt5Ir5@zvDoksj;QOOau+03w~IWb6&J7!qdI8lr2G<u3)Z2f98tx}#8aAml?a}W*<4kf"
    "l$&IJ$v;_T(IWheKKQ)GTp3~H-#har&`9eifV4OrgdH#5&Doj@HcmY2J!EtsRE50#2;%RnV>;@N*"
    "ec`<_-R~6XchWLcE;#k)smmJ@gWzm0SI&-ES-s|wyqdO{Xc*V!gOx*=z(V(vWbv`;yAs*CMP)Q?H"
    "3h**Zix&InBZbn;o7gjy`@`f=nE?SyIo$>RgL)>qL26t?u6@Qwpu^!e$MPUXTK|LGdFO5z3s8W`R"
    "l-$L`=Khpt&^kUqXHYs<NNrVKR9vNjLDKrowH2%K8rnyC#DKakrDr#~rLz|>Qumpai*sfGD(h;_Q"
    "ddaxP%i3?u0HrEoOO?1B{Tb}&K(Ch#zQlLIi+J4hg-!wV`x~Aot-Y7+J-?-;8`NCrVE|hDDsnw%N"
    "2khI3S-a>fG#UVm-Jeg#JpT?CBb4wg!iTeLQxX_hxyrx%Ulf1K#FVO<?Sy6LF_b0Hv-Kc)YtTfA("
    "c0+B@dfCY(lyhlZI@xYC^UH#1X!BEfA)$ELC!tS^CuAN@N|@9#V5dV53}b7UYAD^9=57>@zipho&"
    "oP9@Wnx1li|37<k!`7I@PCO0h(-*>>QDhmsv#!2nP|w9dtqe^y1p(cgx>7-vQLVo2WVLcbiB;3xY"
    "EG8Ss;M&|_LfCv?AwoR0z)M6?k%Q>tK>#v^+mm}bJE|9-|czzP4oPC)+_m@U58VEq<)O&oYsZJ-&"
    "(1XlzW5FtL*A<2K$fi1w}&VVODMzAONe}?2L7PJiPGK4hZ*TISiviSNeaRE1PzHCrNdBNb@<me&u"
    "h2N5+YdOCvxLsz4`99}W2*#O{g7=zkIdSW5$(p6nGSY`^KFZ)?SsMSKb{zC1Iup*~oUF~}p#y1wW"
    "76aU;)l63ln6)0*EY}4jocUz&B~~(Ekqm9%xq34-FLdLdAdw!*Fotk!XFzHRCsCn=m#ZCV1GOTiE"
    "s}XTDo9BcE?tqHNyn=p_2xL@P`^~sYnIo1v>x~Y0%XJ&mG0(Xsz#M8%mJf2VBaj)HmZ|qR8>Wiwk"
    "nyO*$;jy5Q+v+br;SN`Ql>{!%a$OawtNt3R~tVT`!MeiFQtM)wxYa6a&4lOSUPva7sD$-z-C@tP~"
    "=kK&sxY(Qavn%yj}C61CE=NMV1bRQ{FC<p-3Xt`eTKctw)#9Z)(eaKf$F)bz!_#*@9$yr_T)<{ex"
    "x<$w)WHBo<s;$8kkr~$fkks3LTGAS$C|)o~8Vn9J!s8N5_94|3M$<T#(Go@WYX7f~!tjdef*;wCU"
    "@Lx6;kVsCc*h8BE4-%uhDbnvR8F?5>)0KNL%<{myHUCq_~WdkGB#f5Q(FUwmSK8ul+TT$C0SpGjK"
    "AWum^bTb+D&kNl{n0bEfWGS?SsjAp>KGS<s^G#7HwM%ZPPZn&DKE{yEJA^?F=$<H=kK(!uh~FkH}"
    "CCf>=d_FbA~7#B%Rz2C&u9F0FT<Lwjg?Dx1^-X^5ZSSh?M`aI<KXjQq=7l2+6Q<aW6!HVrHZ2UU#"
    "<9CQa^#D~{@#J5TUt=Y8`l!<0csq%_XRKJVlX4C5t7%b6UCw>@Li3(K@u3wV&Nux<K&YmS`|KASP"
    "Q8D7I{BU3DL(5QRDO~VhjU3DQ`m_W~NAr5seCmU^xPTAo9>E6}bNxb{u(htNN~CBjB2hP_={PT1r"
    "W?a8OeHa{S(WsaQy}E^YMdX&W;Pb3H27=n%rWC|x0~4fT$sVcuWnkD!(B`;!l~}THiw7L<j8R|+q"
    "3}%3-r*W7r>|n#eo?k*OQ<k_H`QRuRH780jfzu+x3fdNxtCEWW>MIfP+IqtbJo}Gv@qt<)N>zhH<"
    "<8r%#-srZ_#3YV=5AdcUjwpHCqEggb~igFHar#t*P1k{DV{rjo5{!CQSp#Gc>;*<4RTAbj(5B$Fc"
    "=sKS;jLZBq12TTUKmUV>(lUJdiUhVs*u;Yih3&-+*MjLK&_=Q?5?5~Mjh7&m4s-HvKO_V`PH;p*t"
    "F#hPA-#f_9mB`MKM0AEl42;rn*=?iT%*0NIk?jFV!@&hwl7c-Zu~C~Ev9rnhp7&pdAuC!69t#0pB"
    "dPC)%Tju)Y8DeWA(dDQu0NKGfqouv4{HRZqC7hYy}56z1ybQv<fe-Tkp(y@zUl7Ka{hve<xQ$M{9"
    "0k_6D9fpoDbuBsxV9s9erw>d(2aRq#w{#U-`Nq5>=xWw}dc&KD?C-Gu7BpL728$*XEzmCE}I_J)t"
    "8c#YGoW`LEdcZ&5^!Q3e$!EZXwHE!o|n72n-vZ4@@^@g9gDMNkRAq*?h8nzH6%Hx8hTzD!@F(K}D"
    "yz{kB}yX(pBc41$<iS4Sjq+e%s)xpA7rBBqQs+k=`$A*}kaomk=K3&zQWnq+I(EI~@G0oLF3D{;H"
    "SV^f72ed|Uq}YuY0X^mcyR@6>{rrTlV{E~^*-9=cv+o6r_hOiaKF7f8u7??1IUaCd#`00V4u<<*p"
    "B9KG+)2eZz2R>c4+PAn{PDp+#~3Y})<-!9FXHRLHZ7=K3VPKF4|xHe5|CNsa8UL|Tdj)=D97>LZ$"
    "!PXy<L5z7KKZ`qC(x~Jt03WzU@wdL-b=);k{;ZuC4H#>iY|2f>~blCGHXn9QQ)U4sutwyv<oz{%7"
    "|_?tLy`iE7W9Y(;(V(;6^#;MKtFRcoP8B@0Bmd{`al9N3Co856kEE9Kt|(5)4QXx47oLKL0WstCx"
    "E7n|bs%VZq+pM}CIoz7fU@zsN(x+kB*R8P|CmVtPRi0aSd_8Ua$>>C!_E;<!t&7d{~>L!#X*Gz)7"
    "$*Y7mtC7e-uBFl$MBpabehzR>T7xgbO1SjA*ANU=<Lo5T;&V-~#cBC+bmJw;=t4`BwJ;TV6x!pn3"
    "Q$Z7$vi{7+TWY_b#~!^($YZ10jHDk{pWrI!IjAfmwZaxGeu;{sA$iPolUZgbEs>s(pKi<sS3axgF"
    "FHdF+PSK6p435-5Eez*m=a!-(t(J**N<hg%PU9Ic*nSn^!~^4^T5z2l9X*`Z@jtYWm{j&TkrlzrA"
    ")Rq4X945qb&KTn1WuFaj(HZDrX83W^kLc88SZH>M9NcI!e|dSWhw2dy%E+QQqy5J^~TqSr-k8juf"
    "-2+3ZE$PRG?7z7XHsIYVjpXSGf@4_>AOuEXu9p&>dW#w_)Lj3_+ZG0Qr%60&jBcIq&uvnIbXz~~r"
    "?(4@@H%~HQPglhq`f(ZD7=pZ+-%W9b*4R1%OsQ#OPXS2R@_6$k%KGS=Xnf$`7A?1>DMW#6(P}9Uc"
    "oyL0S${#lR2V!@LQuI8HIEhsJ%k8cY2XM3_n)Sf;!89-Ez5Ij16u9ndHhVkP)dc)ZdR@Z6!(!Hsv"
    "%^2P@-+zGe<lSgA#{quOdeZeZ(;<_AR=%_i+r@_6>zdFXbd{r$@ZPPG{fia*4R!%eDwso}3XW&^9"
    "jhiJ%i%%R4ZzvjC6wa6U_Vy%J0}5(1lVBuzD!<+SA1LIPO?5JdE`y{8uO*~pn$ocL8w6Nw;(N>H;"
    "sJcWb*`*-hlxG6t|+<y9I<6X*8R@Ey*6M<HCvmdIpOUT%obg}ivxff{p&DbX$EqJr5iK=R4hE@yh"
    "*kgjt0R)+HD#@*{yW!Zxx5_<RJ2+vyGpy3*e=t=JcbcC&dsF>%ytG<;{Jsq9lTwJnuWdG*&4vjxc"
    "k;f|J}xC0RA6qoI7Tfv@$BikPcwa}iKUTBLvS3u^;V%VKL1*8+h*R<x@Fx)z;{iVMwiBo4>+PB``"
    "1KSXRTwHc4P%0HQM_Ho4zP=PIWp>h-%}wVq{n3x5`Dg-jd|H|3J_hofdW(9rJ7E*!Ir@?dRWObdW"
    "e@LhsO=xEa3uV}Bs}qhTH{Pb5{1#u?8PUw?e5wFDZ7eaGN&Co@O4_;|8cI;^4iX41LP7~_@g!&w!"
    "M;rl{Knejz(;^uMulyw`D7C}CUA_AgQ;y6I@lvQFviB^|7eTT^!BFuQTh6%il%<sj;gT69h6TK1s"
    "d%rnnto8{kp$kC<E(U9T9LMA&EXpqypNfu<)I(8sZz6Y)TUgo5I_a%>Z6~8|Vx>Q*0Y!AgXCG5_s"
    "vE&yIF=c5Br-+30ChX-!2*O74B>u!&EKUL-4yNyuh~S2S?2A;@V<=RnMfOuL27JtRE`Nn=h1!w_="
    "-xNF}8S=KmSUs|6MSNjbvUFBsN{;4p0#uCzt|ca_%qrpYew=!&BGd)Ol2@N}-VjwZ#!Bu#k!!_2{"
    "vAq#-u{qdv0;PO}e~x_w}9Ub_j|qP(?&J-tQIur=Po<s+#m;MEud4SP+pA^PgHD>_u?{x7C~`hch"
    "96%67*dKpV}7=PAIP>N2cT4><@N7b1B-NuntquecM^>Cnh?y|ni8gCSAU3Su)VwVvQq!=DrBX{I{"
    "K-UlB;C1VB&9=TxF*E;A@9GoR81tYw#S@VTkRIE%T(->_SwAzN^oTVI)McA2qA4wF@n9q<bq6MP6"
    "@n)jY<bC!&?KiV*+8V+H!W|8xCxgUB`Q71Sl${Dftn*9GwW4Q#yz%ETQ~;LRM@&9PUa}^Uo6kL7r"
    "905W)g;Dz{A?Z(D55)^{)AWwJG=H=9mTkDFAYMebM+ipl8X>o^`}=1yY@GCL{+xPad4;j)a!YcX;"
    "yaYBV`tK~z?88UWtzqr$1<h)RzpY538`Ld%73M32!R>jgcz|LKwYMks%K7LTlrNatiP>4wk-!b$^"
    "J1;V*Ou^wJ)pV;Fo+aQNxfg<uWP2?~e<Jw5%0NB25lnZEzzqppG3IlIjU)yTvBdQbl`sC>+Dm0(S"
    "meh$j01VY?tY8<7E93GrQ2OqY;Qd34%3?dL6K#bGAv9Kmh@x5<-c2Zmq?sQ~TP^gbe(X&<EO-TAE"
    "@ZEm2&C_F8KYs(5gm727a$SD5Y<z3M&VJBcY3i~NnJ#ZT>OYL4EDyu0)?W5u+dv08ENOp;cBME0^"
    "fVOT^WOF8{av-kx%QG1AV<7g?@W@cPED6TAG4@LV7eM<yK389O|{0leMl#{$|GNL)rah(&hC+<_s"
    ")da|eTfu*(CSSl395j}<LlmAuSj=%Xpi&*Nf@p3saJWf=bZ7`G^X>x<1$NID?qO6kn1Mneel4`Yg"
    "mPP5Zgoz#<RpJV_8%e?bl3`+5#y6aPU4WF0~*M(w6XlH8K$I82`LCBVjB`u_2iJMK{(Z>;*Og@x}"
    "jo8TgeGDtYZQ=r&Aw{%>(t`P02V~_v&%ln?;I{cX*d?AS&!cm}6L)5sJj*``{~#grvFLQ9rG8m1Q"
    "EI*u!6*lP`_NQ;s<-f}HcIa398)?P>7m!0@%I}W;dj7lM|@tftbl4QjGzS8;)C{qPO7E=Bj!sw0`"
    "QrF#-~vxLzqU;*28l+t#4{+DfG>Ex3+3hIIL|LXR_{0z#P(usc2o$EL-OVQ*q*ETS$70Ur^nrj+&"
    "}?r9$4!+570-7ut_{#KtkJG%4o&z3t(SVv38g-fQP(3alqt<;XUT;v_IHpFIA%x>`$bWlqCG?C2h"
    "5Lpq1VR)_)}ChmPm_&GK32OA3r2tw`$<ba2F0$;e`Bz}uE({*Zc-B`oRKR@<eO)=}Q2!sSv8C<2F"
    "R&Eflkv1LUDj}p2$91owM8?xzz_mWK0~&nNyaTsgJWih&QAokBQGPotz>kWU&ahc!+&qaNsmJ;3)"
    "DCtt{uEEEBwHvURz4?T(3W}%-O!QDp}bpS*5y_s$4zI)xqqiu7(&~~{VN7oGt@7TBL+JoH{EX*=9"
    "+VBxlJW-10@k@U1;%Mqz(;=#$HuVZP;$D#l$_oID^9cAfq<WO@`eH;Ir{Q3(Esk6|Gcz!kQ1+ksi"
    "A;Ugl-qbO?P14~qq*uw5c3=(#Cc-|8(K;FWohF?GAPJxA?|U|W@h6)YT|*4Fudd7@ISBW`IH(7@j"
    "?&ph4;n$o0LIE=)WSJqVF!W1w$>>`K&?FvlOq~QDKR|TUTY#>(J{bqdGk6mj#85BHy)WgvmvYv;1"
    "18zk6vuJ4PaIAc?;?~n6)UW4xdtoVb!!8JaE+O-+hxVLAYOqj5>;4NYm!F!YC1uD_4%c;Bh_K#I0"
    "cF;V@Uu$}5bGG$C`$R-+J-gOuoGMBV$>?_8nji{dG-!cGz0!EY_JKt`X9JI;%fZG^{-A6-Kz4pPe"
    "t!Cw{U8WM@GE^^-E~~E#^A@)=)^gs*gugTjm@OnFGAFb?FOGFaXS;d#$74xe5h`ck7p4Wxm&^vPF"
    "0Pe(#TR5mP(GOw(O#sTiOva2XMqI)N+Gdxm|QIEy4mNaC0f^btHx&|ZBLpyl&rKdXtfgBqbE#hyG"
    "P(An|gpaAxZuczU@HP%f}DiO!s!D;X_co!{MahUmFjwsJtv9@|a?$$~Nc8)8Ly*riT$auv=L>vNW"
    "(Qs)-K=#x#V`4<+n+~PHNqGK^acy5Kw>GG_eT$sh=l*AwP!27#G?H+gY2be--Wqg+{+&ZE>m<L3t"
    "b{0aypzX``2HGz>slYo)qs{}C%w++Ec>qhH8kyec)t8T=Fp#K<$nXCLwYr4dz^0pQEr6K@hrq}Ay"
    "?-y0O<-Z7&YKQySlh>cw;}aX#>Qf$*5Qws>*0}e_+5!_u=vD9(O?R`?OVZ7{8%9bl&Dlq^pS`@H+"
    "jm(=1L)8`Atv(J-Zx@VT8}I1Vea&~}2@wXDLA%SJ6&mU>tmx`f_tsCeq;xwT{QPYGSxrE908`0$s"
    "aWTlNSqKVX*JK9D2TJ~h8wYCzXo(SI?sV*p~`Io2k#YGFDC<ia*KP291t(#E%rt2Q$#J>1S1m;mm"
    "v*Miw(`=?oH!3j7d-?|$4*=~eDKqeQ0w?mO`nD5_c=uw<6~wfk5AhkwO;BMnVskUET0jt*6GhXp`"
    "N&tw0lab@wn_$3w+LEUyXFcQ-D^pG#nN)COUoL@$Lei;Us=Yr;Wq#Yj-SXz#ym%fp=G4qSwiP0er"
    "I`gLU9XGTrB2%&&l-h)&NdKfN!;OyjS@~wZ-+H?5>{1ll)TNH$o(1J5|6Cm;46E;y29*`vV?-2%K"
    "2s=-KC4ms->y_`QBfQv1VidJUFqQ(t3UT1q3wGWQ*VFlc=ZluWgL=FN)Jow)+mMr^)t^?Y;{3t$w"
    "yp`=<Udkxk^Pk^)>kX1(YH&#G?cN3y|;o}|9(})b(v1>PC1|m44{lQ?Ly+6}03UKYx1D78gRTHp;"
    "Z+Lyz6G&6xVYpcd5En5hJ}_cK?x7f+&pHe$?HCyNrB8Z$l%<NNdQhr<7;)@4$WC4srcQJ&7OLFPa"
    "#RDGHJl!eON4)>spI3CNbZtf7P|tfEeWt<+}MtuqLZpZ2Tr-rN~@1Pphbygh}^mi8vijtKvgrXay"
    "5TEr2i;bdnjpAsYu%CiDo`<4C$n}t)dBf%8(*;*k~J~n2g@w;`V@|&@(O*ipP#h0q(3HkNf*=b{>"
    "ftbjmF=mke=#IxE1LI{u01Z!lAG?E&^OJeW3p3TXJYKgKb*by{*_RHfxl6$1jXBe<CNt=Gb)ioM~"
    "q`)c;u7>BV%aPZw`+`*0TKy4gwz2Xl0o-lI}kkvPj#0!QH$Ufmdt6SAe;WUmextCAZaV<t61g{f2"
    "38#R<1wvfU(Am;e@)pnO?>o_y`^@06(h<Bxu2DxDmF4`${imi?^PkD94U}Ctm2Pkp5#<E_v6^MmQ"
    "6(@jXMn)i^A3c&y7G9YpIS39{}gVxD8M+Th7W~!D=iy93ncn!z{fG8qi?6-IOGbCh!d1WIXgE_pd"
    "8j7!|0J*Zq>9C9>y`qVe3`eR}f}ax)KR^@WXlRSy$Fv41J`x^rR}_iDuBRP0*03APXmcDU2j{&OO"
    ")=E}sh2U1sUQ*<g27Ix94W{Enj)OTobgtn5^<D&FUGB?oR-=WdFEd1SRye^`0535rR_B<!i@A=-k"
    "U96Gssy_D0GE0(07Z1SoQI4F$ML#CIc;Np$5p?!73Z+L<f0$Ld5)5*B!R`f)bbXNQqMuk3<MR8as"
    "$lx+U@YA9(yw;5-1!MhP$Tph>8g0GZtjftPS$RA)3t5A6#@&|pge%>nIWC-@m|z&2cR-1*a0j80{"
    "ST5st=Rc|lb&XpU2s6Gu@#Crm<s3iDqOZpK&$|kiA!qi79|ZgI`^A)<mxyRD^HXJa8^H3{C!qtI~"
    "A2HGtJjo)!MgQHMd>9pGL&3xKvj^3G<U-*A5?h-S94RQ1)Pkk*G)qgS4W&xMoE#XuqwVUftxap5("
    "y$L<bZKx~CXt(N(m|p6Nu#eWrAj9SqQ{6UB=Kpe;*+?^+2(!;|kqEg!=sE3?5ms$6;98-(TSps4)"
    "~4r}0X#D7V7Yf1HklIGec=vFU&lD6cBJD7J=s2-`kuQY`%Ck#+9yS#mgh&YXULT(cIu`+q26fjlh"
    "TkZ=pmwUNT2cS*pOCrU#xfugA0^@KlM?dUrZ=k6=ll@?gq3PpNr6tciL(lXec{kcfB_7Fslal*QY"
    "ws4x><NTTuN{Ss1KvCO=A*(KX-#n8xphBAhB1`tc77hv-nP5NDH@DRBhc&BI472iOh3ltDe&Fh!Y"
    "nd2P1u~Y>Get%&J606jMZ5wHJz)Sc(je#zZ!Sh<xI<v&PBw!cvEo}ABK4(MDRR8q_P8H*{&>9A{d"
    "AHQIEiWEWl%`k5MM-o1x8xD!!a9enWNm_O{)3JIk6MWvQm@ttG8yR>WN%m3yQ>2Cx~iP8CLBz@>%"
    "{2mn(yf62(1Q^E`7t^^lTg78?@(D}UXD7?(}nQrCPM%t2Z=#ZlJmqRQjAs&PertfMqndRSWgKdFL"
    "d)Gu!irfs#3phMRCFyCp!-SL{tAU}LprlyI_O^AXHXVQSuzQHFy#t>;O*?ykuKLhZa(D(en$X7@I"
    "Z}e|{mxK`n$U)SiU$zY4cAze)YWMHAT1lR5_8-l6IZ>!Mow7ZF&zwrZUy{{9diplo6<Zi7njt>O6"
    "&Fv%zzv=0Zxu=LV{<2LOHorLDc5JN8QS?HU5hWG=D~|^0lIa5vx*Ac;kj!I$oWH-@zY!XNC-6#%I"
    "sn`i?vkdE{Zov^wPD7lsfU_m#(C0MPR9I@md3C@lEvQqm4&gdTr}ZrHF$wSdG$vyJw7j-vP(!x9k"
    "2p8%|=<rEOtHkgRHag(`e9gf7r3CKEfHm$(Zezfd)Ca<;@8-xKVdx$q|KKW`-&*rx}oV$Z@LD3$!"
    "=sfYi!6ff+GN_qcCpEqWTvrC-9o|b4GG>Jabtdw^(M0s$UQjv`(!w#AY;y&4#v18YExSR$9^*AKS"
    "4Y$4f}c|JC+d^#_;`k>Hd8;=A)nTOV|aMzFX)<PK~<8h288?e)0i-#v6FlOJ|R8|F|q=1p%Wm`C9"
    "2;icb!{fwL<XAJ90BaTjWo6Ac`bRdvbSZ`3(yzU4*cMY?92-a<@;}koJ^!BxWfS5L>TjMjhiojD@"
    "vP)~_ts&MH`i!n3QB=)^8RJtK=u(7$gRh%xj;p`NX2<W7m6iSC_@C;nR&tz;gO&N0w21FXo>1~c7"
    "-`G`aADwUg^c(#_@JwdmvHY?GFv8JO!?ku2m?_4CB)JjBXKir-Fq|z4@WrIwuDu{15v(^{5Z?Z}&"
    "l{^9taKQY;2j6%Ap`|C5(6^;$7nQGk|1K!bkS-TMHfLcZd|gQSO>Y^bhoD#N+fxRRFPL)>9^szJ2"
    "BC*bpjXBX2rEQIkElse$JrL@IwjB$@QBE7IAbOkIQ!a5=`Hw{zb<0SkbXVY?VRaQI)m@hNxT(rjQ"
    "P{H6y{ku1c8W*{)aIqw)glN-?MLH5<X1+#^ah&b?!bF1Ay{U_&HQDDK-_(FK&gap8Nu5iB#qyUW)"
    "IUiFyDKF3H%oLKJ$+V!K=(5AL~<2;ge;OMjCL-x6C`N=pQE%@ZjJEnz0nA*g2-=@AzqH7ccIY8@c"
    "~uXxhRDx&!&20B8|$F-`Oox<D0U8m^o4$XB#q|F7<V&^JxTe_Z=;D08#Go*$a9(ITqn$#xoz9^`o"
    "GCUUp<<L1<Rg?jC(?6DGi<r@2{FlS99GZn=twS+OpJ9d|-k>$FfY65!=9`V_{p2g)(={p32BWN~("
    "szoN4<TGIPiKQwFfOm2lrNYnlNb?tzNQq4RE$OFOThY$@cAVm9RkdmhTu}ORwgHjyaizk{+J;5;5"
    "bSnk?C_$D}1Wp#Sak}^w^sqL2%Fh^|9xmG*XMEU|HnSJ|>4et@%ZO)i5}tFQ4>L@Zmt{a&lNz|05"
    "v9X%|j(_sGuhrB7@BWmiv>X4s&c*pSW}uoE;kxWKSX$T$ifwARVJ$r5}d2lE^UXg55J^R))DS*eB"
    "QM-UPkKliDPc4~Y>iypJ5DV2~b#<V&8`8w>YTgxQuNjcPNxECS1_x}<5WH)MTq)da;b3JpUiAf%u"
    "hY5J+JBR=n2G<#J9v?(`9_~+^lx^xQ^VeL<0k^$^mA&y!nSK_d(8ps6CcK9_O|N=VT1<sYty??nB"
    "aaJVhhMyldj~P;*ecfgo`%#yGrBQBE<sSHl>S|o_;>O)#5^N<iLO)mdRUT!id8tjs<#uSpOiIUlQ"
    "}clC(jF4FRAo>dvC0-iMjdbjm0DQh^e;;JEagx)cL{bB|&x!Q)B{l$fP;?2!trM))-)uk`!m;;wk"
    ";c*ZN_^sV~u4{|1-zeTPwS=}g6|sC8d7;Zu^{Yl0Kdaw>_p>31k%9rHM6VTuPvhl@AjJ|{u#ZPiB"
    "uE)&$0o8-vcY%rtjQULH@`$8XgB`#tYLE8wwq6~SN)*@<NY=1j0L*T{V88q9^>Tq|_aNfvg6={kO"
    "lpK*hv6Az}#b^iVbp!<Jd==a|j&WisBN0BsTtFBG8$wi=Ns}S-ELcedce8uWCoSwnFx)ZV-yk0J("
    "yXbv^vDZBjzB>mM#-gv-<<%yu1U^DWc?+WL<^M<gkki&GTEu8Gx>j_{rDO<0p@2sn1XXo^O{{UWx"
    "gAD><NTTQc7{Ipm)Zb)Py)$9^FESBfv7~{`IOFgCh&4_IEOsnE2<07eIAqg&!}lfiwzkX_#J*^}J"
    "gAWI$xJJ}Kn`${8KWI>y3h<D$~PX-4|ID4{i<F_)B$Ko{b#7@n!N5-p+O))p%b$LxMYJ{|bVOquB"
    "Lf^cCRGu-!H^Qf-(<(EO~ZOTNJJB)21F^-9sI(7mx8z}sTLa^0x$uwkhPy;=5BVAPw31KdxGtjfM"
    "gn_@A{yMen3J)L6s&5r1ucmi@P;Ua+VfVHfr9o<07si#|wciTV<p^Zn-q{xgorwkja;b#<1zLi`<"
    "ld}nshqA<YN`j4NVJm`8DgTCRJ}ve6ZpMEYr50=wI@(g+xZbXNqz*FxJ)pu<kwSQV@D5^7#j$J!>"
    "x&&LmgL5#6!U`KLVu|&Y#*bwn$2UVf6ZuFGnVc$AEb%Q>&E9EMf56&|ccl)xDX0zf4TWd2<ydIR}"
    "$lN3T5pB(+KNZCCrPy8bmO$uc*^#Nr%XT2^dYe<7LS-zbWsH@bG}D;pK~q}*!3d)Xi)!2?rkyKJs"
    "Gtw<1)z&JbuMD~Y!h#MMe#A=#jt3g>>EJ8dB<A!L475AR)dzEf<Kmo&AY7b)gis5$`U{#VXE!Sr7"
    "XHLf>C_y2vjcI%Ql(7$v^=QMCQHhQ*S>ftnNEV;|GP=<X8>`g!Bww$ZZl?X@1wO26jrm+_?hwYgK"
    "6TV<jz;}Glp8F3ms*3vB?nErMz^8zTe4~bI*s;$Ed*VLx!-6)I@tLqSn_L0NzHw^bmp$m%6-UKqS"
    "4XQ0ZTNz;A-91xp1QNwt+8SBl#(&X&EMN<&xV@Qv}4*3=Yp=gJm4LWynSju9U>2$QB2EPSaD1ZzK"
    "h)*{2&54fd|b-5wY51a;c=ZnpNnk&aH@%OSRFw{Z~~`J}|MoV|@xq7%u~R5O5ezpz$wl!Z(W9iPY"
    "4Q1hyvkp`(tT>a@Dy2lACk3}h*jNlZ<zwOxwuagt{uXMpR^<eTZa4t7{XpAnomeMhzxFzwUW04-3"
    "&1Xuu(E3P>vB8n0z|(!fr<|ucDkzf9FBIib=hUV(^k-}1pke|?*(%O$kFe+_4S$Da_`IPFm8+D@P"
    "c203a#ie{Vw8_4PSY|hnNzyY-h}DC2#wd%F8flynye8T=1ssXZ6ZPG$V<|}LAlOL9?)dXQ3c}(C-"
    "xpBjN5CrGy|!*Ubqaw&PlfMpez3(zMDOS(?<b$B}BII&wE$4y3*hm>6^<O*@@)Bv8r9UhT>0HIp4"
    "cM9{_pDa(gU~@>o~uX#1{I2;`tQ4FmzX3Rz<4YTZ1L6~2E!3*lC;e`I&7Nbhk!vyf;^=t8#ZiFcd"
    "8#_=D+oEGu|@Bc5~&4{#r8v5o>jhhDRe7RIo_2T;^K<8;Z-|)v3y5=tve|Sf7Qwd753TO(0)$K(x"
    "f(RqWpObEkl$CMu)fKTk^&>t^X8{DGzY54ok9Zgg6YY-_hq4G!u=yDj=HC~Dag*}j8!fB?y6oW*S"
    "_SB{UDrM1>+D@do7svgUY)>3C~rc**}f=*VHC5s1`CPYZoT^rd|CiVA{B>}z$$Pm9Nu+B{|-zdMA"
    "0}KDk-uu4WF(heIQ4<#f$necY^&ym6G(iTugMqeeU>rmS=PUKpWHc^Oj@r(#+ZaBu2DM=w(NLG<G"
    ")iA%Kf+n==j@WU?-bi##wuEK=WttSJI=Zqupb`T<dFSLGAqTwE!4ra4t_H0`SOX4TET`{;`Sh7uX"
    "1bAaz+5>5f}3|0%ZPNk$~@EJX}w7WN%DX=p5UmlW^9H8_vQ>J48gD*al8*J@USt%1`TfAnxSPN36"
    "x)zm-`YPW66HybNpce`5vML|`K8fZOKP|1DoH?VWyq;x8M1VJSUWs}$C64)8_tgfDlPesPG$yj4?"
    "@=-;WPzjG1LOPxrRPw4VtrR$J`j75BnKM?gajkf*o|6!6j(9r(1lt$)t_K7xlZq6y!xowQSsJWqz"
    "-BHEfA9y;!P#861UAJQ_}Urd$Pc7Pe4WG?YRR)R3LZmd?m>|(w4{c!X?H3pFnnM`R%=G$)}{-Fz`"
    "C?Cago1Ls~v@y^asInTg3hllUaYKelHQsC2PgRJaFsFoi$Hlk#s^QTf9|QCItza3~B)Y0t$gS;T*"
    "cgQy5?FgIV|mX9ciS1%y4pWlCoZmY+0s}vVKn$2<3(ic40JO^|$MNj8Vtnc1<=4d*p3+u^f8I);^"
    "UiDf|IN$ocrIfXcbbAB|kNT{)#QcLs4X~RY;z!eLfb}0Q5}uV#`~iL%<28(1PxA(EML>UuGh{tt_"
    "~{fd4`Ea%ebv0pq0|OD)*(o;>7I*`kD3<@s$`zSEi{X$^cVq<I9OHB(>Q-bq3H2H;K+K^Oq|Bo$3"
    "=2{H!=~k9C;{RH$x3VmC_eu$)s{{ubySGIco{Ene-K^1&?*gWv?z|^#NHzxnKc+vYXmX=)e*|`Ve"
    "dm8UhC=a>q9FP`aFA;t{gS#SW`U9HEWQRXwNrs0Unsh^!e<_F1@Jm_H8i*j_M0kZ^Vz`~d;>q1SB"
    "qx0MEU-OjyW@*Y0ne=$gaNf?9&5BUS)qZ-FEJVIKkewn7L9?`$mnwmLOTnscwqIdfEEFlC)2Ud>b"
    "J3GSbM_l(YZm97aFN7Iwye&~XY4E0ZG9Ps6g3WPzxbnD#(UsFo!A!&H>f>i?d)pakZHqg*4ZVjO*"
    "hiOuM&MdTT`tDgrIhYAuR;jDe^1(Lr5$tqyJ7o+sasyAvi?^q^X=TpGVNX$fEI@1on9rkmHGCSf+"
    "EH*&Omo!`O1Q-IW-Q)t<dbMI?&{EsV`BErA7&58@)|?5jycLu=Z4>?A#74X%E8oH)gMdiIaY`uZS"
    "PbZ!;!V>W`YhEe&D`YwLb;dqwhw^J222jBjsa5*}TB^W-KZsM1$Bhj15eE%uk{&CscLz};ptTJbC"
    "Ah9hW=Q~!|n^^>zQTT(LTPof|1*49i~Sf#5)XU`{#RU$%rIno0s_vUBwFhdtYA_*Oy_!x<qD>PZ~"
    "jv(Hkg=2tF<)Oh3lQh6`FmyLF7}{_L=O2x`*$BPEKabq;?mgcqOFN%<6bp*kj}U}KJguATulYanj"
    "C~g`DaHiSDqe=MSNVOP#`WpP6`f3+NkbJ8X>`b@Hh63YVsLJJ0*jmO@}gU|w$L&#x!uCvA$OIMd&"
    "BPyXwM@KImMFra$k{VPd^1QCUn8dY;Xxi83A~Ie_Bi3VlA@ejDt?(t&^gVOLo<c_!yrQ#zOqmb$b"
    "uNoalaY@FZBCo(UCr+pRAQDc}Hik1ehhEF|zacc?g`QB<=aZy3g4njel^$?dN$=I@pKY3W7*I%Fe"
    "yh`0VZUg6s-76*y}qQJsetWs!0+TcP8A2Sm}uCm{`W4$fKX+2z@=E*s_g3Zs8pJWU@snmXgx&6$Z"
    "@9$LxQaL>xu4?L?m77qrv6kkx%0U%*3isP~g_^#87nzWbF5gyx`{n1PSRA|bk^H^YT0FD&kU0!|H"
    "qdkj{*81*oAXme;`Z!q-}eC&FqCiAEE?1o<4y7$c%?eU@B25=YF~wjB|d8?LP8m5|56Y(0H$I?d*"
    "p0VA%~Oso!j@;F}@0t7HJm=UCsqZoPOF3g&7YRMJ*o|6ZIDi4pU`G9%fr;;hRMh6O!?znFeV4Bg~"
    "RitdLHfd)nPt0!p?%wIS~19;*5`h#epJQD)88a4iJwHd#i+OPJc^a4cj5pP2DL`Z#VuUtOc>dWUq"
    "|EPYfJs&_Av1W?z-5Vbie!`uV=jZXs6j*6U+l&g=!w>_ySS0IJy>3Yyb(!scX$>^giVSDI`wZ<7Q"
    ";~7I{N^Rh@OVk2c21%a~>9IJ&6W68?pW7QOB%fv~O5yWb$|<-R2u`0Eu_wkzp%X^93wcZ`ph;rEk"
    "a8@TIPlXJ>dMVXOph2?MUaTakX6|hq!YM+VK<C6gUAQK>e3JUR=>=%IgRgGyaaYcr3lpaFLm3Vh6"
    "fMtIxLf@fOAVc4@9ermce~a57SdZ$m_X<QS7!pH8SxH4by}n|Ja>%dc#Z`mlR_V_Ws;IpwV@5mwt"
    "Q?>fGGGe5n1B&uu>2ASI6*`r0_9ckBTwRWFwW|KY@sN`I0!_l6&ZYx~OfytPQIZCGxz6KcBKLS$5"
    "6UwHL`?Roy#!&XZ|mgm<0Zf4i6d4UVcf=^8_McNRN-`h-*nZbOz^Yg-~>rSJOhr2R2Dt$rs9fp|o"
    "#q8>xHw)u1>`oDSv)sQVi{LgR>8-(>ufS$tUvE7M7i6Ow^Wj(V+L7gh^kmDMw5P;jZh9TD>aGb*z"
    "~Bf~=g+Stj{ckRfYh(L)x#z1<gdZxuxWJq`EEMNpAm|+Rmnja1Pwf(`21~)*r3$!4aQJY4fim=4q"
    "zqGU>*OxsRdu%ps$31wkt*C@1&(11F)^Azh{djC6A8T1J;*e@Y?H2`2QILS>^sG<Q52Mq@;&AD~8"
    ")+^p&hS>lF)+TGXsSp-Okv?91mmUndOHmD?|v0^GhDJKJu^hf#Ijn@=tj1Oz@l;2t~PrPn?($OU_"
    "<5kle?iaC{cH*K`F$YsCqK_7IU6BO#y$`Sw<WQbEA+DEvRVy#u}Dc!E8Xkwp`4Fp!)+KQ}&I8&JX"
    "CWU=nUeavC2~;$KFrkAjzZ2)Cvqpn;{kjd8oa+Cc=eQ^0Rz`-W=Wh{{52w&)6(1sd^Zc7cvhyx6E"
    "PJ(K>)!fOSxHRbz8$r1+u`)>jSIUWN)5pvx2RATc1Yf@br_W+dq%?(G9naSS^64ozo0hHloy|k^O"
    "bZ7Tja^Pb3}j7ys|0pDiyhi_YX3UaYa|D$SzdJ(?|LE1L6ch&FqI)M+7HNls+Y-BAmc$o>Q{VqLJ"
    "NkE8fZ3JS6*(G)2sN?Gv}|pJ|Befj647kw$BN3Cf)HAJ%t}vU7^!1WN3Y`#-rzk)*C^Hk0^Zt4UX"
    "r9mgnax=mYX8bY|0jA1m)HA^na$p}iQY-x<$Q+N)v2;6Amt8wg9TJx2%XK1jKu|mvo23Pd!QSz-^"
    "U}<|LNJE7}#@{PvtWF5vmu*hYxxvIe^d=%_os3_K3s}b9UQxZ~@pzG<7LGez-YX@2ASyhd+{B=*L"
    "Q_%+d$_-0q68Igb?7!bs~8-(sl8B}y`s^WIs>0u_Zotq2ANi%4)=rOk|-6wnfRS0jidJY=!R`*U|"
    "qH9-#EwN46WVz0$fgh-_8ftsXdqw^Qw+=KPyl}E*m7#C=C6pq{KlczOkCn9;bu=L0E>zLO#55;KZ"
    "nA|3PVBwb<G)Z%1bL`VtV6ehtr<as|m|GhCNCTzp~ISQ=Dez^J&j^MTS*Z_eHFB44jPFn*nQ1>O^"
    "uH_l5>Y+3$-XJ#SR*?LEW<!!v#%L3zpy(}$&+$7wIw!UNmR6xv8*vAJrTqry>D?Te(o_y{#HSU`?"
    "KkoBt1Ziw>8njV`-*T01$A8nx2wE0Imw<Iq2e}5fo~#GtoWGBriNp2gm^Nc|d!}P4?HClIO%Eu!b"
    "dTJ<t?3mzO_n8@)~PBTFQ?#wiZMH8INHN=C`=vv_(UGV<AquQIM!)aroW+aJ~Hg1`5p<gytoo+?0"
    "lmK-ov^+s=5M_Vi}Y(U2yXmO)ESjZLxza_={!+9z=>n9h~AyUp9#m6(C7E7o;_;U?trM?KQ2Zvp9"
    "YCNy&-I>nSUW$92SGJ6S{9OW29b*0zVrYo(}^2S*;R61~Bys|$&M`<@M9Oz!e>`TmYpr8Z;V7LbF"
    "18x9f2;`bW}0pbH1ZG-EicP^)mLmEhUU;+`ZkQvee!k`<FK60^BGe>j-c%CP9XN<|IC8D6bUda$v"
    "B!T5!Ije6S!JB|j&d!(Yf~+MH<1?8}o6|LcsM5wSkB5*IjZAXhuc)(grhMPar=3bv1bVx?*zsd#c"
    "rf_@M7(ZTWM=vh0Q~sGqz=29vaEneh)wHpa0^GaHgegiLe&SF3!NvRxQ_Ba58qzP!+t2ZDTcMiy`"
    "sX$ojvT4>N`9LSN$+m9DaWnOgnL6lh4tWdPo4A3{#S>!(xp4>;Z9zm!XfxVHUW08X_DeEO>LlBu$"
    "$6{rB_q4G^DY7UQxpEH&r$c2REQ70HeXcPtDr(#ZhIIkDJNL;N1{B!^P_b5k)F$XWolTj%K<5z5;"
    "I`22k#2Qp;w^OF<U+P%N*hvN86U*^`ls3>_ZU5f6{&<$bIz3;VVYI8l;ojo|OR8WnvR3t2|&!k`-"
    "K)zxGh!rK_Tg<i8DZq~yI?K>)lb&w6iuH0-R^)%|_l>VzQ}~W?ky<A_DWgl!@`NK^{K}w&w~4irW"
    "zn5BOr@C_4b@q_BZ4jDmK{ETQBI9pM()h<kLD=AE=6#>M1_9vm5*c!zAO^e@@K}IYN{na<*BR}J2"
    "gmM@HJ_9e7Ou*HWZWypJv6u=EL5xBXM&tzCv9rE?;*c|D63ReMG6*g6$@0v@PgkqZF19N{q+@xNG"
    "+<o3bd#1Q~IYno$x3n)U%{E+C*2kB*5wRVa(QIxqy(xsal%@svf{VBnBRN}zXwm6w&?A+bh~EYoO"
    "`{5f4HdGB!v2VPW?ee>=}j6#ExSNq(M2!=x*Np)2cN=z%Zy_%=;m}88_Dr^IrC&<w`yI2x;fzJCQ"
    "5K3W|ULD9HcRIih+VW-BXxS!I0jsiS41i;#%b@VROz(6Qug~X$eQIvG(|?-~7Lj~L$$N5Wq!}=d<"
    "W!kdCz5~sDOu_zM?;+k#tcK*&~V+VM=ZC3H4-fK3blyosTgtx=2Jy)Hv6<gPEc$ukg;fAOL4>@Ci"
    "eI3?TD(T2>8qBg5m!a)%f&0NN~P6q!4f&bza>t8vn4U2oMFsQX**06Hj$|Ujby8^IUb%ij-t3`o_"
    ")2#2&s8kd_H3Ggtec*A#A&7EI*a1MYC;*w=L3@%E4*Zlsb!7|Y{4)?0fOLb!-aHTC)t)bECx0|M!"
    "4`~P7xTOD|SQRg*HeN+h9h{qa$vX4j%@+{k=<Mg={2s~w1`tLR`k`1BH7R2c6T<fRE$iGXfXX5O^"
    "h&mGH-LCKj@bIzYmQy3fSl?*5EW7{;{L(=cDH3chctAs{AhP#KtEhTW&Wtb543?Ra0{%{USk|i<*"
    "tT*1%w*+T9Zc*jdt6gX8-G4Jlr!Fui0J;#8n02^0bWztz_=alYVpaxopxv~I5~e0pjgfv?>J_hT5"
    "tQxdKibo2BrFE%m6UQ(js7fqIo`}-hb>7)je_7U*i-M(9dg>u{d*MBp=8S&7bLLHu>rY76dD(7kV"
    "J+y`+wnMsQubDC?UC8+vBu?3MyXS~s6tE&z3?v#@dTl_EsDB<gu=bcD}8ZP*whWtM634N`cr<iy*"
    "*&q%^#N-0R5WzhQYeW2P5ybyYh{AzugIdEs0Kb!2d2<mVd`T5Q37#;I`*uHBEkze}}{#M5+F7=qL"
    "!NP_j>$5aisl(VgRomf)8)|Juhwi8#MHR#EQ=QD9JKH4s5Q#j0Wi9+<TXP}Y3%iDGX{D=Y_M6lX-"
    "iii)IJ?;9AeKHeSZ=rSBSCRnWKi+jNV*?jkRl({@o+o_TDtRp%j_v?_?nPp{gr6RtNaWhFRlwp8p"
    "iD|6}DXVlV?IEWLN%Lx4K!nk>MI!F>;4eg|dp+{j{fzS70&*hGgg}$*BywG?B(2{8!T<Lb_~xr2^"
    "~X_!2tCo+sgsleZ|`UPe?PO)HLJsnmj!1iHvpu?vmMbU2J56Vm9ENvZ_DX<SgTdHUY$44*EpmCyc"
    "*fS$0|1^5QR7iq1)B{fV?qgLTXu0mXQO0hTTeW7;UBNAznF>F6`%WR>{AL^1SMI@3mpgnTkWa9~5"
    "#<e-a_}~0zC{8LpA^b@SM|2V27%Ww4Q{Jx23qrxClGb?orzxa^Kj8%P6?!+Kj0KsTy!;r8nSj9oZ"
    "1C*SM{&Jk9?Y8ozPi=N1tckb=86RYtyzd#ZfKWBLlM?DNn^&ED?a|$X<T(SmcG*>s9m!cA3Gz$Jn"
    "`l2uVhH*fnvxv>N7Y@r@VNm<ISb)pOmYd8pWyCNBn)R>#|>rG-_8fW-%|WSl;jC&n&zQN(`ADV-x"
    "eH?I7-V1ot$lAU0QE>9bZ$*8D&r0e1a#22pQ#aNaQaHemPW5p=DQPmX8dOPLqxE{y4v6m-!2`dr#"
    "~zM{W%)~0UqshpY{O*d&))8$$wq=G0-7~J=|;SA1~%yJ-<b*=KnHN<S*R1ly>QZLapA1lQ~v=O%0"
    "^6Z;yfP}x1{i^YqrOFx6Y=;fyir3}?GaHxwwYIh!8)-Oc;)$ptVE#h?KSYyQ%Oy4Enk8zZ9CSh)_"
    "`Yv@sKndhzu~8YQuj>U?C49T!<Q=+RYFkb=lOg7(APWFQot{(Gd%1j!{bosgqXLuzckNa0KP!YD3"
    "@ql+ZvTy(v;@S9~g_FxqbDHb>P9lao8s*1*~B_MF2jecIzVmd?>~OU^WOLy_U@aDYEJyN8JMP%Pv"
    "JEW|eSLZvgu^VGROF<T<#QyoI0de3Ulm_&@%N$$9DV-973X9&;Q_bM=Q8VH!TR(dR_X)lvh`2o{X"
    ";%G_8t#c7srAPr42xA0VSF`|TyJ(S6iAev~r98sR(cVIwI?=QPIFzd%94tpXY;+e-gh=#B6h6!D5"
    "-rOc^Jd2jwLA;@(GrBjQUG$}_0U_CbmoTLYgE~}*rkoq(LUo3DZ}62_6I(y*+$*EDo|AB(jE_bVT"
    "2Zn55iIs+onE&Hf2hE1H+zwr+;E~cn>*o8zxX?XASaxp`kNk262Oop{U!O`?UKpaff0-;%*P-<K}"
    "P8A3ofs=yjrH3ChG|g%ox~I+UWUnvn`o@I)iq`j60rT)?eV>jL-c_oih)K6#km|$)~fhVn)hJ8BO"
    "z|NQjY)tg@7$0Py9Ud=Xk7dv`V`Qlx(gd*=-IX#Dk-lLM1J0(HB514!9?Vzw|TFhPWg1)@s+FXr;"
    "OipxikJ$~pi$YVSxAoOSz;!M4Xy5y=`1N=&j9;T;x6yPo;0HxI+ko$QQ+btxh0|CQ0MLKU-at}cd"
    ")q%{ugsi4z@}Z@?JVv<-UhFbJ*U$i`L^1skRFu1*9L&8Pw^x74kQ5BFy8pOeV=voIC;awPM`!4^T"
    "4aTg#mLcIzt=6q$+9n$oS@Z4Z^5Sq7H;<HLB(?sF>b-;$j1RO5G$UP@7MQ(LC#DC)PafU@wiV^W}"
    "`_ZR|+Sbrj;ybzB28!QLNP7#W~W{jfOO#Z{gdMk4!|Mv>MLW>b(_>I6@_1dgj|6(FXSKJFa5e-=^"
    "^gM_MSOYe@Nk*Xd6txdQ~psd<XCd!%(On<Eg*YaIX%0-62)0nvUV%CT?zjTHt~QNJOJDzhx6z*T*"
    "c(uBWbave=RhM5)(u6a>bJw6m|F5*SJ9}G0eXD{NhI~K-&Yi;v7r;NQ-Mi5~;zcqvlUjt)VCK-14"
    "F69<70Kjl;%Z~66Sk)+%_@G9he%YU69XYmFv?%k;qN**>Lhk5m23B#gevr*iO$x)wmvZG#hQGoSe"
    "<6*|GbK|nL-y)2L5b8Cd#bYc&zS~<O&jc6gl~KutO4VA=2*+tY+}%{^RDc|-}|ibb|R};ciq-A;{"
    "EZt4;9%iGX3IVIN5e?PSnW%<{t94sCT?rlj(%t#?6p>Z$R42gzY^6^<te*JoqIr;ImE^b??#8ptv"
    "Nu<ny65zJ3+VjwkzI=HFzx;><I=`9zw+TPI}9j77Of;y(R;@wO+o8fLE10Ke7+F12h9$VQmXuxz2"
    "{W~hs@HgH#UOfG^QB^XldjK%rZRAafW5sUEhv5}i0c5-<Cx$j9*)_lfkPDni0b(XsDPEz4E1ambS"
    "SL8f*>RY>tTD!N3pkmiDMt%iL8-`EIYXTAV(TRc33gdQ3KTd~CB(He!{YU}Q1sjODfLM(-bZvdW&"
    "#ZzRzqvTOzv0_xK}Z6!j~%+GI@1n>xXJE|&`#%M^>_q|`BN~AhC&5AB6gsWk=F`#t-f>Ql+2=M<T"
    "@Iz^z5oJw&E{Ww}LU<I~HI>*i{#;8^qykM0Iu;e#_pVYT=#RLmh45WcUig&|?sl?`p=yh9Z%NKtB"
    "E3`ji!b3b2glW9AN@vh4AO>-Iycxvkt_D>r?a*OI@ESC!ef&QxbYkuvyP{lhLTr5!N6cEfi#qwpG"
    "O{8^54dK<;(R85}FXCqIwazB~qDhcvHDEwe-mt%@OxLR~oRnudgvMbl}0wOKy#snq1@Uc{coh2{9"
    "(UWUMz1b4BkEieqssDPK5*V)qFFovNcGu;e=RfDCSJDq~STZLjr6_YVV?x=DGq-ufk^6=Egm}UCe"
    "{dogie|Ot$~6U7;=WqapdNGk76+>(@6EZ;cxLKR#OUeCw0A#4%rjl6xan-GYnCBGyD*9XSM)#{51"
    "eQ8v@jx+&rwTfE#9nIktjyVXrh0w)a4fpmBt?ymdanqK1G+n<r~*mmQp93r5rY|*rkG{+mWCecT`"
    "!}TG7fYr*YdsQOH<a7{1^+zJ7CgfP?cE(U_a&1Qr!28lj@k?T0mgU<TuGiK?s4ae2aA=oE*QL*s`"
    "pPh!RY<TdV|s0tcZg}N!ijdhO3tNS0OV{7Nm>Nq{l>PXa8QDmS@^UGI6C(S+-l`Z*z&$W7pUJ?)t"
    "Cga*8^xqdQmQcSvVFp)d6!W9|Q)}QzGif3t=>`r#4&(@QRTFW1h^{4_{C^5p!$r`y`#>3(_Z4FdD"
    "VVWhB{E;HNM@WOjrN#hVgN8aMaMa<X+5M}m<8|TH9Du5f*Pu@T2+{|AaweHATUgB8RPIqj;VGkUc"
    "J4rF(3_!SJ&wk4UpR2TL{!`$?R9ffiI|$@PPX9PQRiV64^1Ojc>isfB#wky_6#mrFq3tQw3;d%~e"
    "E9_v9#<W9!hS7u^-9E}Z{|hOU7rnGiTrSrU4+&Tu!gPqN-T!6hUXWO|D>DW&?6)pS>o5#LGM92Le"
    "#sDf^S;*Cv3se-3j)H)EPjOgF4%lqKlyVFxFORv6%b%m+l;MSRH>Bh22o4M-sNLxIxU5F8;1u2_c"
    "T8YWfTsskce_LJS%0F;R$u@8k5)A!(^L~xjE2`uh6kw?nlF2N}p3|zyJ%G-}U8_Y#W7zU#I@@y(S"
    "Y&$DovC*o_zQYO*`I_2+YuSPb=}lYfzW4tKr1%Y<@u%!6Zs@270$u7SfirxR9Myh&_3m{ohUhtTq"
    "sMTK}Et;=*z6Vfb_}il`|(`kvY0Y{(Z1`N;j1ULa8$6QY)<eC1@Xh)zrj=pF2_Ks{9l^;(jlcQar"
    "rDoCpreJ~pLZf*jtZHn`&|-l+8)Svo6od^=P8aM03hjO<C*Knfb?=vBt0G~`?K6^~pDuk`mT-^{&"
    "}rmY@PXO9jXuTHRSv>arf=)yAF+i^Nj-O0yNTaaSsw6q=qPh(F(+Z2SR{K1}fCx0zIT3=&to(F|L"
    "s(f$a#q$>?^*;tA!_?jSqV`UTz1`T_t%Y$vQypWkiJ&w-)h!036IUlKt6*aQMk-0aqoa2p;<IOS)"
    "RlP+eY!w+8izUdiwvx5pIbT@lx67dq`bbYoN`*eq!`!Sev1n#0250lUdw}miT|hy10m0=>N~ozkw"
    "vr25{E2lCUk7{yp4#nC|2C1{o7GWEzs$OwO;#^2S$UF!y>#;U9fPDiaY<fQ%`T~u0~Uyq(0xJ{{a"
    "N70wUaUR)E5sWkWJEs=^56*Z6$19}3+yY6*a!zjz#lVhb78kuk|cQklN6R!04`hgKv2@;&l>+)MM"
    "tPNPw0rGYIwM(8E(qp+a9gQ+nkLJ*yej4mPrhJ(uwnrL6fhL?d0hlSoWPIYcjijC!<PyyaUDO4Gy"
    "NSf<*`t^^I$JAJ&?fq<?>F2dxS|_uZYgtK42rVxqB;Foe)*>t-L)Ta$jlyZz4&O}=3Hd43r_NPu{"
    "g&P2$~mUbnrcK}WbOFgdr3x-UhK8P5@~OYNK}mvpY&dPF#eEE&x^(sz%yzM{|xv94E10IQJ$L|Qy"
    "}rFvQHNXb6nis$LabY9IR}OZ%rPK;PC7@Vo9l^iXQIj-84)m+AZP^55X3j+tv@bH(3J=<x0(NWO#"
    "}=E1~qM=(pcv{UQjw6knKs#d3=a&7nni)gX=7@!xw1m7!t}Z?}1VoH(-#bfYmS(JSKB@rr7Ef|f%"
    "G(C;qOpWk)i>j7~V9r6!hR&tQ)p&wkW`d=IwDDt#s8>eH#v#t35E3$%wDpDX{8*QAfnIr1tsV-RB"
    ";X_@;p0>o?!WF1x4r6s{8cIwdLz_Nv=N$yOcj;tz-_UDX+PQz-|HReWf8Y~CUDF_2c8SggMPU|G3"
    "IWZrKa|ShK3)_o?iT_9)IfE&Pi>j}_w~vowR*Ow5on+Yd!|i$NQpyiCj#BkKFEH?zan0Y1LHt$c+"
    "(o`?>Xk?erP}`)USl5yzAj8>r2Kv2zz9*OmgTSp|HquuP7}ud^4<9p_RiUw=nMvMl@PGIQ~!G*fN"
    "H40vs{$4kSN4u$(wpPK~))5b;u&iA?f)TCFPOp2#$mWenw0=9Bk+lcPDDyYw?9&WQEdkFPhB0kpL"
    "l=W>kk#>YpGw3bNsVV5}?1=-DKcD}i&arjm~;!Yu5Wb|Squ3v6&jXp4ztEgjOfKMEwjs^%X`0GNt"
    "z!dG&O@fB87<F)kjrww^f4=i`96PSwL$wl7q-RW&Hz~ra7mZb&Tm_nVD7tCzlPy!|`try+aE1YjZ"
    "lIACP_K+tam#IZ(!K}qo74@ROsE3v)+p}ceu!a~Y(P`oOl`(s)G?Mihg*(u-eWaRbe$s(WfGDmwT"
    "g%drj@QmIT|)ty6)U>yuHy#gwJ=rXURfOY0YqB5;V%EQ7H-_DVL@i$_|1S7xXHlk*D!kM|Gs3Ko3"
    "@mx@`?UY+--*OJKn>5z8+|oF+WftAl=vcr|HRp?`d3L61S!(A>QnIZfq!n)^2Bz4SLOP~-2w(AwL"
    "<2A~a>Fr4Za@7V`4mh8-~Iqis;{QcLfEG!FpVA^R6KSkZplY-c~*mdXQ`PwE3K~<1106o6cN%&4E"
    "C{2b}4j_RePXJqr@il^sRSj7)-`E~tT8%n&43W2k)y5u*uQEJe3W9FV2#o6`V%2bcY^!39oG-V<c"
    "fr3o5>+{>u0o};`fHOxJT%uGP7%#42Zwikvmz97iyZH-YOUU{f(M9v8U?->onZq5Ado)ptioLw2$"
    "JdBYw)UqVe=;tPJ#j;kDtE=P*)M!n^#XhWB~Uwxvvh7B_vH<KQ<|-RSHz4=vVNvfJ!ybWv$gcLV3"
    "=usV-Kg0$IXaPRgtsQ;={&!Sh|fFsTzDFefz6`-brk*k;xHLjP|c;Z@($bqEd>__e|BQ*HU(=keX"
    "zge|l8C`f-Jn}HCh(|DH&jT6AMjY>OmF;9J#_{A-&^Pz=&zC<f1UbzJ9aUT15oK4t9>cu$sLLKjw"
    "=y-tSX*<=`O6Q(rNsDhMjlnHT>*pduo3eOP{ZKsM7td>Xxoz|fHm1s1SOLUyqV||)v<CHf46sC|q"
    "h3m<RnAGv7OMj__q6}h)Ki84lCad?YgWr8LQ@w5XQ3L2i^fPs=L3o&fYkAB&__~gPqjaZC&ntNCS"
    ";b5YpyM`#4KnB4Xb<B^SHhPt8aJI@9%6m9pjI}5OWX@OiI}!LtLmZq&s0VKyMwQy8Y8WNHyj84r&"
    "#8^^HLGNk(b`;%w-nO~RVoPGrg>`YG0qcG&VA+#NLcw!}TUgP1-hFT|af<`3ox45vT&h1KYIju0E"
    "_3FjYYL0h~k!_;MOn`Xs(Eq|J@T>uBOZ^ZQI8yz#?<i`6J(mw}<X0cblf-LgzG>K&agJWYUEv=)H"
    "k3-czcIu;2tp$WGL0;b}9cHtO@gfL>u-Kgy4lo)Aimgl6y}>0!I2`mBPeCWn@m~(rwN#qPG`|trL"
    "*vqN8L^|<>&a5-IAaleXS`_a+*36muK1$!ZBaFa%H^HgkWJF$H`lcd-({n#jFf+Q=iOH(;fAW9Mj"
    ">xB>bNs0=lt2})CkkdK?;g|me!(3mRQYZJHHr9IH=;R$eWHfbAiI4rR(LVtZYM*7xu+@lD;b#H?f"
    "ac0X3baWE|_(ct`|^?9tNp$(Qe>lz$9qOsKkn(uYv^A0Mo*mz{vqzU-)dzmv=O{I7y4mVA0*hLTe"
    "}H<@NQ^pYqg5Pecmn~FP2Xd@<Sa;Dqg^5onAe=C)|@O#?_9rI^y+{JN*-<2E?&V6Tb<}<~W-}s_F"
    "X`Oi3spCwfuY|!CwgASj3tmb6UIq%Q%Lzz9!o4_+n7YpCn%qL<7Hqecq3dT@VHRx>m7zDMn8>(1a"
    "d<X1=hHoZ%Gyu2l|;gS;290Wl>YwLT)8D(ClM=9c~|&Aug-^dPtFcBLpj9ptbk<}x<t$<i0ai=l`"
    "IM`TK6qK0~`;YDZm;Ps0L03Z9iP^yDELt!C=Zvs++YPKzw!bxHk8C`E1o(uy(ak-XQgO3i$~AkH|"
    "q`C3Ov*K@pw}57Hv`OSwI!+9g-t^qq+Jze6W!&)2kX9PY%=UA12tsaX%Lxhy(M@XX&7A~JmMAu1l"
    ">qk)Wg0k}3~O0Egko1ck%bFMIs1VDqm+q&R_tv2c!-+M_u0&QT)$t)(I5L^=l{4_$4)kBl0?S7gz"
    "h+w5rsqO?yqv^2`%G*c?rDIK9XC?JP58MX2#(?->crKSY2BEph+U$zfl~CZH>Js2yYk=zD|C_pCF"
    "d7;rH48jxJd+-C$2kj{zbm$YvY`rzERkX{s_NKWx?W;%<#}@Rj7T(>7XuQp!@wh7^>gaN<A2zA5e"
    "s!Fzd&45R8G7EJ(_he?-+?R7x8NLky<66_<oO^*9-gRW2oU+k8*pxp$-awZbU#KziTsukEVX)@rO"
    "s;+&Npb)zzVM@6ljg_P@8-`6ir2*Y;h0PA^RMqPE^)?f3ne3MfROW}4NN6Gj!p(}O^3Fz4uaDH#Q"
    "FmfN_8N6|k8u%W=C#dm57s>FzpsW?_)IWp-^TNc5smot$UWw_@{ObW62Hus5OClN;kmDU$ix`(e_"
    "Ni%z1HP)%W`Zs#%J)uUBXl(y-l?^%b{vE_yFhTFm+=dsx#M%(ALB?x(+n@+Q>$|jfx0YHs4vsYGi"
    "rzQe!ef<b_3}@Vgi(uS?EDo1>n?L#4^(3)B7bz$e4Em#1haF9To<C&I{qjOxq5+{NJPfREW<<9fX"
    "y1Oe@QYdD}nS*R0xp=Eern$W1M!h*d#F!zD1^f0Kqyr#<}+{kXk{FHizAl$zeKZYmhB$1$9m(GeD"
    "h6bXo6|qEX>MsAN5*r^)64XmUNA*|%)$nxufDJ7X>gnZoLSTng`RnuA|JDuG01_smY{6hOItdF6i"
    "##?qBrYUZ4=Sys{FaO$0;Jf)Rc%Fclju2ZQC#bG4U9~WBQOW#WH^kT|my<$r@f6n(V&w85^{8I~y"
    "s8HJ=`_^DlX8+qgQ9MMvq3kwbBw%Qi$`QI%4>r|koHccK7;H--A@cyNBqyn2<2r%63sd{|^{haxq"
    "su(>2Mv?t5rIsTm4hrrHEyy$M-YY*ezY?L7W>h+Esxl`!KX$&Z)`>uE0$%vaDZp3XSdcpa<_ob)7"
    "VU1GA=dF&K~PiXO+g~m4JkBC9@doguN?HdXnxAORdpaI8xn#0#LqSwyLxz%S^PM0s^dG?8rxM;ev"
    "38zNQq@`P%3f7hj&GOM=oUCE=yBQLky7x(5|}_@lErV}p(6?6)WZvD2R{C?Qt9$+z{}o_M)}_i-Y"
    "yDI_GRCNXc}#{QKJTGdCWLRP8EL9Rhq#ct3}YHw0@tn?l9iX%Sv<VlRJ$N@JGpBI4-_*;#O$2`g5"
    "^(FKJxKejZjOHsl!Kba+Lb%t)M>nKvc$$!%Z~blFSP`o&(vIK<Kwyhdm<dX9Q5%Vk1BgK4H~Zvk$"
    "DA{geHlGIBp<1>$vg-xIX)p5vZ@Bbuy>~J$bvCyiZa03Uj8Z(Zj9X#qeFGnhT{M^`wIsOvq$1qH-"
    "a&*z?EAD5ZWm;C9>TZo`76!oY=|TBWve(IvAikzN{taO!aL{<2xX`w8UE}M(|Z(h}s}eQ-yjBEGb"
    "BW3BC;_<4Un-JjM$GmmuV%;ryD+Du_)@XPYWl?gO?cj?MwtK;Myg2z<#P)rmC;bTO0M6@Tc=#~X$"
    "<HWO^XT)&lJnMq`!wVUTo`SXh*hz(W#JWKMi$USy>$V(DMhPwL!i^_id;FyBxXYbe)FDn;;P$%8`"
    "GL=thQt9+Xs<9}=dUu5}8$gvK1s=r3hHewnK{sg!V2(5X(chZt%M+Fp6rhrzL!-RA)Ie1d*5l_|!"
    "0Avn980`M+0>08^fQlEa#&sDvr5G370ftU`dm|YHb2h_oaQRuhOnfKT>Gun=tE#nvJeH_Ql&*F$X"
    "Y6e;19(zkKADYUqoe18n0w&p~&>yV424RKdIzUJy+5aP;7<v1bZ+@8XdJO24o)w!tZT9zzC%t;XD"
    ">!5N1I@ohdXKtv&x0M!FCy3E6H&gU%)!-fi?6Fd>{!VNC2<%ljdt`t~wwj{ebocd=!4<8=ch<UYY"
    "b!|>1Q{t5EeO1;!PoN)fP*y`8&^4x#i4BpHwu%^c1rYXAx-#|Q6d_>(vLG`*;{7Cf+#e<EB=rI-f"
    "-g_oXu+GLsO0F0s*_{g})m&PfQ^ckfyl?>ufeBtN4)aS3Bf7MYp#EXsmlc+3qGzJTwNFK;)TWLGe"
    "3-PcmG*yt1~I_k&V_PW%C}?Eo~K!&YNK4V_N4<Ec5(?v9LmyNLwyFkkl&PdURlkhq^B~&P(^k&<J"
    "O}QHk$d$GAy=lt+L+x&&SdX7D|+6@dt4QBXOhnn|RxlzHBzJ^lW`?RMi~E>A0A>;!;)x(x?Sdc=8"
    "J`cMaEv-AfT$K2#p$tT&Dr^82k=1BFaLIu=42;Tfk|jscqgpT?1LO10bm`}hWj?xye)&khsfa9+r"
    "wq7U7{u+xF4&F7wdzvXz|o~HenCVSpgY(u-bP;sKAK+r+Oexb`dX{q^2pX$AD4dkoeT~e;>aUn2y"
    "wr{;|v7R^2RAygm#=mD;==Cy7=KHGx4ugD?5;dGyvnBvbX&{A+00000u5L}3GP=a=00HK?0>H2d@"
    "D3ojvBYQl0ssI200dcD"))

# Whole-token attestation classes for short tokens (r23):
# at len 3-4 a token carries only 4-5 framed quadgrams, so
# sublexical density cannot separate a doubled-final or
# vowel-final non-word (racc, cabb) from a real word (ball,
# cake) - both have clean quadgram profiles.  Judgment for
# short tokens therefore also uses whole-token attestation:
# packed class bits over the 26^3 / 26^4 token space, derived
# from public English lexicons (dwyl/english-words Unlicense
# union CSW/SOWPODS scrabble lexicon; r24 completeness: a
# single lexicon's gaps false-blocked clean legitimate words
# such as zine), lzma + base85 like the quadgram tier map.
# This is a corpus attestation class, not an example list:
# every short token is judged by the same class membership.
_ATTESTED3 = lzma.decompress(base64.b85decode(
    "{Wp48S^xk9=GL@E0stWa8~^|S5YJf5;0Tli&0PRMh5Unxtk;oe*gm;)+v4u)qhD0d|CINSWF"
    "HzRFu5>84KAzcsTV1Hx+Ey@YL9tTwgGS>xM-#0QzZ9fq8}x*=@@}>F?QyD`iBX#zLL}r@5)e"
    "@s^##@R;#cK9w%X=I7vI~RTk_87G1=66`cr-Lk36mWRfz%aSwyuz<_MKjr8@wuS_JYA~2o9p"
    "RwCV;=$4f`{En<5Ok)nM#k&`m~nA$@!f3UolcBK*xgxmzcq7209!A?ifR_>N=lh+q^yHx;sY"
    "}D<H>V5E$2p}k@%hIR_F;>`wcdjud>B|&M_RB#VQy%yz*9vTdt=!#c^yFIhJ*eK0Lpc)>Yn|"
    "zI><Eg55{HwrGNFaK^zpJ1nq>7Y$}C7y=OCiPfzA7U34esC3LlSMak%7N!1<N@uBKQnc;WcM"
    "^a)lW@w4_npn>t<K5sHU^lfgi1aftu<98`KdS=1h5cMgz3r`m#QR>YHD>M?XUKY<ppKeDM|h"
    "EnnffTRHDhL6CZn?;^NY06B&B?tfW<MfU~zE{LN@MLmnDmBV2kT%(2xduz4+Gu3jm1uhbj@*"
    ";rJng>&VqV-~z~Fo|0F7p8;Ao2uOyw)?skwbx5;&YmkgQApJ$4GbAG_x$+>Bk~Gf*)w931m1"
    "zBnP6IKm{2xO9i09U+*pX&k@A@`z$uI@s43nmI<+FiJ*nPn0bjTwigt}S53XVfknZ4v10$`("
    "%=d?GoY$0}Sy%SuyOaq}5#d)@G~PQIJ*miwl^hFvxKgxwkEml2S21l4eLAxd`#Vee8zhaai<"
    "rfT+c5oyNFL+UQkwmmEUaG4NC&_oYeI&GVFXh9vN3x@fW3$wR4}3F`nQF}&^U!iY*2vUMsBW"
    "m^}X#{$6lArY=VPePd~S}5NFvLOAM^emK7w|;_p^X87{0A(v`XX$E(=UoGlGmbxX&t()B%uJ"
    "~9=Ipk;Tn(Ecr52so)FxEh$^5C#oIV%WNhtA+aqbeXEYBQzWh4EYlS;n~1}O&&|5K><W_3bn"
    "EAb+<H$P<z0v+#X#xLJ#F$x(X7OIF)9Ar%YQW&6IYv<6o|W2&W9=4i%v5=5ay${rG$9luKOx"
    "KWAy0We7HyxaLae-ILZwKj2Fs0fVWy`W*2Nx;I~cIRMB5LR@-5#FCv)c5$?u7OMre`%apPe#"
    "KxQ1p9w7_%pTln+#t-73bDj480&Hf`%*?oV}(nIOGF#wWosOPdnn>)UYYF00+ZNcEGYH_orm"
    "?J4}$p65{EX;>o}?hdXIHpsX5yjp!KobApsZP%qIW8&D4?^KJ|Kc-M;r{CD+Zjde2NMs~pmK"
    "hweNQ#hJaHO#ZwZfrfcrUJA~y|8e=^4f+xyo?b_#g8%6sNc2Zi?Lb;UicD>D(X}z5xk^If|R"
    "~fIb#1&j=X74ejWTZO%D1qUnW*A{hq8g-a!lL#;4Z6xOSkK>5woe-UPg<E1aO`kVI)*+*b>("
    "VCuBP91mhj|DN~FRGp5cWa3DMjKim%hQ+X5Y8G0b4_nmoOu9M>#-s5i=B-wz7=lft0Fo{Hrl"
    "l2iLDrZ+?h}*R{&xj(X{8#DNhtg0FnaB3KpRWV)$hJ?X~`-Qfp-fm@(GX-&uA9_00000$*7p"
    "d11d1^00HR<l@R~{HzaguvBYQl0ssI200dcD"))
_ATTESTED4 = lzma.decompress(base64.b85decode(
    "{Wp48S^xk9=GL@E0stWa8~^|S5YJf5;NKw_a$NubZVE|$F-+L#U%PQTAe5kv$O=<5b7fojgv"
    "-${VOc%^dm_0}OW2ZcfRZjPlkS9z&0=^8{U}?*Tc$l_t8zPoSYv}J4PfXH7Q_mjsLb(xd>=L"
    "C)R3WHi%NAJ*}=G=Q`B2Wco3CPBPNb;6Mf|4&-3OZ-{<1R_ucW<TmRkor$z8P8u<oiw|E~I_"
    "p7G9)giUgk3Oi@XPt*$2$x1fnxAj<8!;m|0&zsqeF(1yi3mvO&6iPpa3jTd2)!M<f7;)4jAR"
    "5&e>OOKw{_fV=NI3vm?)OoIOQCUB5ir28pen8;>)_CB+!FK02{Zs)tGNpNJH_ZTW}u7z9M5p"
    "@=^>hVJ&pt8ilp8QL-Sj&VI0w`g@I4TJ$Fm)q%e6DHXj-Q4Ji!H!sa|dPO2=3j~sPdsL2&(0"
    "o}d?MvxSd7Ea4Nk(u2T(@38=;||240Q3mAD!m)o17OdPkWPp=LT9sQK*5nn76uEG@j+x1<&q"
    "Iv)=3u<>0v*>RT#M*eHlQn3effoZP^xJZcZglKy<uvHclz7cl8~y2xnvxd~sN>QPTNfeCL*C"
    "Qq~Zn7G}y@G;EkUW7GHQ4b3wv-uyLHHK|x^9G>$Cr=+Pw+c7%Kupno!%44Bh;&LA-1`W$n|b"
    "n`O-d!CmyjGx<;7611F>i-Pst=aU9yvBe)x^sj7IKM2Pm1>o?ZA$NXJ7|AImtMu=9wMlDaR}"
    "UWtA-sa9zZDy6T|gO8iQTxp9tQ23F){v{a^`X<%X1`^8^*Ynvv1f3(-J<=-;ls)qacamz$hY"
    "D~b?TwjvZH}s@IsgWrnG$04Q@rFIfNnTFMgc4>K@Y!gS!cPGTG6jiN_t<ODePG#2K=J{$BHc"
    "wy3Mlk5TS{@YHQCtmz43(Nj5*$!}~mh*@<Jq#@Mc_;-?)rPTS+Vsp^8(4q@&UAZd}kbj#Hb+"
    "V}3(7I*+iy9I$ek%1Jp;-`QLlaR}cFH5<2d+4!&qLuARI+18~{pAdi?nJfH_5LM*5F?(hrCb"
    "{d0ySITOFRu`D)Tu(rEB4g<094$fe7S5;=Hu=-wOG2oF=+G<D-S@-AKA83iCuZ7q$H7h4(%b"
    "G(u{EjX_lSDH$qTNYWF4hCUVX*D3&q(Ej9SY0bKleiS9D02>1MO`4QkS3<=rx`tTx6kPMP_Z"
    "xG9kYDGEw&bPAIUHV_(1&R@J?&~Y;`A@lEv(qiT-8e_7ssh-heu;^;>RRCficSUy#HBTl6v!"
    "(hqdU2gm<s1D`3!irHNcgJv?^~jS2BiM9~?v9E32)kJL&7MSzZvl#o0jm+49Y=Gn_8Zvv^<i"
    "Xkse+zV+E_1<PJVE?&77$n=!reg~u@$7MZL=OchWHIa`R#}TF_l8wW(2x`rEywd}CUS$_i1Y"
    "&)S&W3_YXaJVKTyCdpV`n<EzqTros87%NLUz0d@+xFoB1g<o41&0cev9;ATN-DJFj>9);^&a"
    "f=c84mK6OSQ@2e+7m}2G6U|gwK{2Bn6U<bJXkc!YKY=R|$oBHkYr4(VaIO@ov^ieI<e)03i5"
    "<F{O~#6~zV5AL$2R=25a?VPSzFEChmkSxM`(kHCS_xPr%^DtUzmt}ul)l4iWo;fxH^z3mhj("
    "q+Zff#sJC)wGybHCU_Og002r@VRJ!WgaN$|j0m%Z46$Y!WLX_u$qL@V2kD&OLXiXs8s>q$yL"
    "uA6j^~7OwR?}FbPX?(4Z6WKV2^<-Rde^ez{W+sqmxJVZzPCFQm)IvtMObA&BGM)csAI$%(jR"
    "?_z33uR5Yf?x5U$a@>*=4Dt?ik}l^B;9MLS!=0I{?h6XwJ4XbtF<3vKjpC<>5;YY<5;Iz;a<"
    "37$96`E0?Ae0n_i$CpQSN|ZlL_#7)EJf5;?${JsW+8tCLWK)X(CYmDcXZ-@3|3PkSIeFs*So"
    "sgFj}CVFqKiGeNUwgkUlZm|M&x-d+7-&)xEEyVM#`p@BG`%B6mG&=5wKy(4al(|?}yg1XOI+"
    "hOdS&CnBud>u63kl6TsK)K30!49_)4@NwzR#aZbpP9I_liBLkgBr}9#`m^L{`WOa_SlXcG(5"
    "ph~j5??|!jO}@58vaupH(}bcB0Nn=F+tb<%UnGY9khF1_i`WXv9RMveRpdlM_r^?E3VlNR0`"
    "}B@q*_dg4bm+V}$q#)%wJjhP3X8h#5<$-IJASny0FXtPx0_u1anhG1N@Z2V=t;i9(Y#MZh=k"
    "`dMdD)*mv~O?x#n?vCxqgq83wb^anbu435&WbO=sgr8SUH{5@ccjgC`&i_ZRAArZevoyqyZn"
    "4h8RC8&o(^+Wo8L171*%(J+7zCzm&K^JQC=T6y;6*x0I)Tqf#d;wpm!Geh%{7o0C-e{<_P<~"
    "-70pvJTuhHk+H{xAjF^=Tb*5B4c$~+xP%%NrGP3cEl=gr19OLEv-@`qu<Oam)jd&q?A31^Am"
    "r)~)eO*sv&9KQQRBH3{q~ytvJO$^Pg7?QyVe$f^_kQQ-D9*pYh#^7*i1iw2T5y>yIB|Pf6wk"
    "gl^~(!xBR&zUnux5febYO$MfKwKk;~&<lPGlDu+iaHt%V<?v3;nftFnuK<hXiwF&IZAtTWn{"
    "o}4|e?2|icAo=p<R8s5el5e0kSPAvsEo2Xi%>Dl!6EdGu(~!@CkZ{OI7x33_jXXv^o$61;`?"
    "5jp9OOwNgU&Ohm>(5d#W<IUzKP5DdR|G+@uh&Wq&GS{;3)TDKz{e086;e2UUCjSRe65DP^<9"
    "$UU>;nV*=JC9y>h)KU(H0k(nIg3i`{IX(Mgq7clI1aPJ$2TSWl3uZ7+~qd|y|18mbeX~!|Gu"
    "2N#3z+Vv#zFF43#(sQOn)tW7BU_b!sk1n=ubVB5DdgutTEWz0;S#sg&3xN_LmBtwbEc7!_fX"
    "u|P6hf>X1=$p=X5JnNIXmTY|_&i%Wjkk`uAxuYC{@Lf`2n{8kNtpCZPjlQ*xF0ASoZiJVhQ%"
    "z}6NBL&eF|oy;a=K&01xbyNNHsPH(fhJZ7FIqDc(DY?O3<&5svOo4RS^i41M#7QrnQp+Kht2"
    "@*+j8n6+G=5mytNV5syRpSufg*@>JLJ`(V1M#isR-L1&Ss6EQL*)b_!U*c2Begq$aP@qe5`h"
    "|!>NO>{Ek!Ja*@3gm<;t}epJpsNg-r9EhuKW{qEJ%R;i3J$eiQM<<pz6G%Kq8HuU|^W*}w*$"
    "M~32-VIwt(^n6SE!abk9NW3s<SsUlhY<>wwzq8@B|>Pr87(p3zzQr+hElo0Bd(zHNO_?IA3@"
    "Z?X@QGG9w0B~%Ix?N?3*evQz(I5dOt$yJlcbu^dEDtFMm&)M-!AmHL5pW!yCWkDy}&Yprpgt"
    "5SOCKwjs)Rb!!WYRamjWFM@_03GGK22#)U|NPolb!#SkXTmdgVE|Dzo8LZt)-${9L)=9R>M_"
    "!|g3EoUje&icSh{&WPLCXA|bahf7rf!iIP{|v}D)S0e{QiZ;3EEaf@%P{30Y~B#Z^_Y4AXjK"
    "HRRv5$Ce81X*zJl>;ZnzKgplv)RbL8sm%%x0f9mT7Gs7x2l8WCp#L%`5^3K(ruF4AD1W^F=>"
    "=)gCmd0f=ewUsT`I(2C<#l?a7SVB~N|4Q-*2rp&N<DErVGhI#X{ZGF*^*kZnxFFg8_~`kJ>!"
    "H+v8bktvsbok%}T)NduE&$z_phkfB%ulb1C}KMIM>RFyALZv+`eKK&PxrNIOC3%JM4W#}Z2q"
    "PD_RxmADBTgSEE-wXjhJP!*T9``=XR4+H_4`1S@OS!Zp~H4nO3-(dAOi-<Pd)mq2_c3X%HlS"
    "Mb?XPzT+5bB-cCYnmm6)*J9l`Txdq<8<g)UML(t@rGe>ZF$DpkBLT2)TpP?xzlgluX+68C0S"
    "NEY^`T*_!3(UhRKyPo^q0AHA_*R05h48@_Ip-n(m$escoQ{tL+bed#K$_koZ&psW#>ZfC7qX"
    "5EP90EW>wEpFPgxV5WG-EIZ>nS4{I;6?ky2i!U?t2oZ*NTOke1y?F$kV)`=^5CIcy2SaT1X0"
    ")1P#U<zsNn><>8TPi#NmAyGvt~I_#K$l(79!^11<_bs#lUUmju|yP17`e6^1{%)Zpo45~sb3"
    "e=98;@Sw0e_Nv-%NI3Ft76pbrC2Qm9Z@BxAbDVwO;o`B#=Sjr%yr2q*#zG)8oDP%wQX4BvD_"
    "d$6V#c~1q5~2%vC%x!(i$b6_+X@fj^avYvGe%{y7U})NIYfmQBx`}G6E{a_O#Ue05+8s_(d*"
    "I>IR5=Ca;-m_8kZ9XJpo!U<p9t<bAf8!7!$soI`cybof!UcZ1ippFO==t~G2O;Q-igOyo))i"
    "+&+x?vBfd{a2Th=J^jnJji?)^tf^X5Vp25BP!1OebvnjG(2QhC{CQw0Y<=P?tHJ+^RF}fNZE"
    "9c8m9!VO1m)GYkE@g?Hl5sN~vHSO9<o}z$Z_j=7(vH2S`1wFgq#XvB8P_=0Z9p{+B-i)Eh)K"
    "jCPZ)HEgkYBk<u;OqF~6JMl3B!P;ilh~aaZg;4g@u1s}LHp;k`xJhkgeIU+*^xz<+Tv1A^L^"
    "5?U+r?9~&+)z4GQHRgYu7pQo8_17?n!*eSCQTeQrPcmoyT<JE~g}1jFLl$yk;V4V}8Cp2Zf!"
    "R6XXf>JEFuAjB>Q{#s<QUIxR>YAVD~~EKQ5-nQXxsC|QcqjN@l*2#mLCI3f${85;=M)-7_C$"
    "27~S1d7o^w9RReE|^S|@VN?N9=>4}Q=hfvE_dtjfgr=-jEY{DpG@t2zE%o-?Nm-6Covg5Gxs"
    "&|h{Lie<Z@nm=a>-Q2(6AEH@7IQzmn>49@qjSM}beR$X}(=R%!pWOU@>BPXk5(QdL$o*UA%{"
    "hmAHhoZn6W$tc{>{{=0F`?oq$le68(@h-zz_#=o7tm6$8axGQxAec%0D2jFfY^=j91EDwsrj"
    "FWfh0%aqoB^xoQEOXxlw65&iHGvL7+;_Vi=14;y})Dy>__4#6m%69y?jN}$|wahg~8l8ti=}"
    "ub0g>vDV$Txg-JFK>Qt{XFH_LZ@%7pIR|-s+_i!DD1Gm<FcaLo%_sdYySsoC9CJD+AgVJ`Ap"
    "1iDp!6{O&ZCiPQQVBB0y^X0d+m9Ena>-2xN)zf}r;6{PZ|9AUKHTXXxlgw7{*G7Qc_qW}@v$"
    "*xvChJy)I<f+%kePaaK6dPjv$4=M|fQD0Wab)5w*zVc`FFGI5v<;!H!yNrDjV&32`bTw{T8%"
    "TBj<O>fpbTy!j_^<8W8&#}-h)F(D{SQ5=Wy8$d%1VUvaX$3Kfrt4=!A&=`Hj3Otqo6d|!<cn"
    "6-PkVb(hQxl3|Pt~ok%c63yOQALsk6+nbiGYho&Ov{(swFDa0&w*G<Xj||$b<i#5(v!wyXDb"
    "oG4q-IrwC_W#PUiX;egT$mdjgU64~gR@gdepbKy=yJ(NG@_+P9V6E1lbs+zr`@`rOxku}_GZ"
    "i80ESgM;e>EuupEtR}HcmgKo7!pL$u3yPZ*DG4^IDa5~K8q8p`t%JJ?w7gIE=~)AHJS97NE8"
    "W~HvuXSRT3MgI#0_*P0RwG@EC>Y?)|T8p7HY+EnE?#)AqFYNu-Av{fy^ot2Bcx&-0u$lOZ9x"
    "$g~_-chGh#msU8CQgp9M9SVQGqICDIL8(}0hJ&eN@8nbewbLJ^m~w|=6_8^>Y>0NAoOPxHKU"
    "ora4Z2IbeB2}e2~<L$cCyPuf1lc}W%$pB3xWP8hs5{o{vB&WX=8OHgTH)pJZ~-QDsfgrIPRj"
    "0<GoLS@<`WnQc_xOt)K%|$`&I+;S5iBpT!q?idl>Z$(!1p_2JPhIMG1J_JGS#DVj6znh=?5E"
    "+dctK^6o%j=arVV@2Y&lc_QDo8r#NFc%A|hAq1s=i+TdZ3r>V!)f`YUjOjCJ_G)=VKG~r(%O"
    "bB_JAO>J>>mRFR(lgZApb!kduoDyKAD#xq^Yb8j7$TdmJ=(PchmSu6W(C+wPtbE{_Ejr1Dc("
    "M)Hf9LH({~h){9+N<fWtddJjc7|2Ve5c7V}wZ2Anx!61NKqpiiuGS20)O;#PxAiA`C$=&VJf"
    "t4N|A}7b&=t}246oy})Rk#_V;Q%Q^Z0`yO=9f9e6UN%DmAo$&c9xw-@>a0sw@3<A!gJnzy!@"
    "<&2e?*Bb|!qR0aLg2cM_d@npO2oun6R#sv&y{iO$J?qoy0>Z-k+zT>_9HrdfLG9&3R1I|p*<"
    "!LeqpHqvxfHhNC*%syd*G1N*5Nnh2Z+`ljK@`}U|1H~OBy!D%jBn8jr+NtDu}9h3%$~~H_@R"
    "84+ZI{NBuo#Ipq1@Z?ysNvpNr7Px3ww_{!$Rk44CA0X;)X2PK^vpVv@69h|0_f4iF1Pw*RPn"
    "oB=CR{|S#>Zevxh{(DcFDc!k@WUnFO#RYqLF#ZcLn)SeNh&e`rf!xC+P=LQiMQGivoA51F0}"
    "}R)A0cvYtsO~zX(%dJAV^UytZJ*OTtL|wwT6B5wljO5PZ(KgaoBFGuB=L&yGNMk_Hn!x2RTx"
    "ztEnDJsooPl9FdMRDlznaFkJT=y;5RPw1!xwgpX-!`r;tajp`Bqn=Dk?KA6M8Nc92S6US`9^"
    "j1WYw!2#;WIN5z7vY<bl!2|Awl*@pvkG3{Rwilo=;o<WCD_k^J9BygTf@25kwWsuk9&<VuPB"
    "x18}cx?5zAV4q)({Ar+*}Tc1~Rnv-gnYmf4TE|M!vO$zm-nymmtqhY4Ly@C+TLslW2|<HdCi"
    "Cn%K~)QHRWo>>xKS+*`({@_@9+d1#-b8vPU-w^q7OsJz7Y9P!;z_g<qIrg9%oCAS3tdMavF~"
    "D3f=G{baDnpY|m-*_&CrC}|!jSR0wX2D7o{KevJNag1Z}4Np!e`d)k9sLdh=U!~z?nSeIxTB"
    "V(!+KWN$x|FhM?<)BzVU-{#{0SC@Vu0Qv=~<u^pRzC{v{L2c;{5ybufQ#9~Gc`c&kH)H~dT2"
    "%zLo8e&gpw|ITjcg6(_P?ll#Kmgg8tVryg)U8V3{H{)trzzAnyioED->uh!saGbNX~q*Dm&t"
    "hVN5@8w)c}+}jbE73$J%0of|~7Oi6(0QnZSP1nU_Do=R41~b|ulp1A#nA1rJ&F8o%bi!|ue_"
    "+H2NI(Te%&Nj_R#il*syABem4uUZESc=BlLsH!namNoGX^3>d#EscNf)JE<v_&tPP(@i`_V5"
    "5O6(e^`>Y0)r5r2R0ZSe`Fr3Oj=!|GzMGs3U)-iBR7kV}VR)^=_61)O4q^8`rw@8Z&;zZwkH"
    "Y5E}vr@)>08bE5KMw!#6JiO_p8)0}Emb1=~OZdvcC6+!a`wC(+hoOFtcNmUTkr~lLoW&#eLI"
    "AQ1Uvo&R3AA*d)721MKbdTb<FQmaQ6DU6S#4cT^-^UrnT})XfLvJ3u=`i8>@(%rjMj4A<-+|"
    "xr#_`&<Luq-0)-rd1jbMp&Y$7nACPU8cFbg@AQBg?ER6B(T*PY(SU$0%~mMDRCQ$ULf2br38"
    "z|)N$81?A)lTfVe;LA_$b&Iss<uJ%SxQQYcFc9UTU*C7?n=MigPNVjgSb#w|GAE3zlA~C4n$"
    "F`V{QsJg`K+eb7pyU6m28C|YozCpm9L4}2j9(iHh-fn4jPT>EsIpG+xeVa;5molnyt{A0GUt"
    "z028vd!Q{9<T`Yhi6Nl#&J8OC2yMq?Hv<j;|&JL(?fV5^}zq(E$Ch^$tX)cHd_wvFSxaF6aR"
    "NggWp{ZQ~5#@|P9u^lxLAakoHCl43Q#*BUIFxhI<C}!3)Ae2p>1^3f>wPxd=1OBpL2cc4la%"
    "mj4m;8q)4~iHTAPeTh>V&MkzhDqlrPsICRNs-tr##w@Y|o`t*4R|q)2Q1jeB9v5&=MDAC_7V"
    "lnO3#zacvcetXk0&;o`)PjyifSVH6`z`dqC(u4k)hhjj;?`9g`Qw#BU=?@l6lIfe7{j4@IiH"
    "i~@r3H+_Q<2%tppDmBK(5bPP1QfLVhA;wPskYLLZ7@23U34mUcMP|hp1b=6FaBvYyD8<2*K+"
    "Skw9El%Xv&i#6Q%l(gR2>7XhA46DnfYDw&gfjgz)`s%#GQNCK^foaX7+iL0ZggbA#Fs0><^r"
    "PW5=z9%2>fc?I3yjYl+9~)yoia#>sIIH5?JT}dE`5%Otm&s|hB?mjaoM~ejxwkVuSwaGxS3K"
    "mK8Mv)HNL9`Q1poj5$8gFxX2Q3N00E9MqP_zF6k#EFvBYQl0ssI200dcD"))

def _attested_short(low):
    """Whole-token attestation class for len-3/4 tokens."""
    table = {3: _ATTESTED3, 4: _ATTESTED4}.get(len(low))
    if table is None or not low.isalpha():
        return False
    index = 0
    for ch in low:
        index = index * 26 + ord(ch) - 97
    return bool(table[index >> 3] & (1 << (index & 7)))


# Attested full-word table (design v2.5 section 5.1, r28
# B-BASE): pinned dwyl english-words words_alpha.txt, 370105
# words, Unlicense, shipped as app/attested_dwyl.lzma
# (regenerate with scripts/regen_attested.py).  Loaded once,
# lazily; lookup is O(1).  Attestation is terminal evidence
# only: it exonerates an exact-surface descriptive word with
# no hard transform/stack signal, it never launders a
# transform-shaped stem (writable) or a stacked head
# (gereader), neither of which the hard gates exempt.
_ATTESTED_WORDS = None


def _attested_word(low):
    global _ATTESTED_WORDS
    if _ATTESTED_WORDS is None:
        try:
            from pathlib import Path
            raw = lzma.decompress(
                (Path(__file__).parent
                 / "attested_dwyl.lzma").read_bytes())
            _ATTESTED_WORDS = frozenset(
                raw.decode().split())
        except Exception:
            _ATTESTED_WORDS = frozenset()
    return low in _ATTESTED_WORDS


# Common-word table (r28 B-TRANS/B-BASE): hermitdave
# FrequencyWords en_50k (OpenSubtitles frequency list,
# 50000 entries, raw sha256 5351ff405b1126ef555791dd4d9798
# a48e3e9a501a9fc481a9da957752cfb458), alpha entries only,
# 46717 words, shipped as app/attested_common.lzma
# (newline-joined, raw sha256 7fcc536378022ef20972c06342bd
# ffabffcc898b0a69d3bd277c5f4fb7e64857).  Broad dwyl
# attestation cannot separate a lexicalized e-drop word
# (capable, likable, notable) from a productive transform
# borrowing (ridable, takable, makable): all are dwyl
# words with identical shape.  Common attestation is the
# evidence domain for that exemption only; it never
# exonerates a token by itself.
_COMMON_WORDS = None


def _common_word(low):
    global _COMMON_WORDS
    if _COMMON_WORDS is None:
        try:
            from pathlib import Path
            raw = lzma.decompress(
                (Path(__file__).parent
                 / "attested_common.lzma").read_bytes())
            _COMMON_WORDS = frozenset(
                raw.decode().split())
        except Exception:
            _COMMON_WORDS = frozenset()
    return low in _COMMON_WORDS


# Eager load (r28 B-PERF): table decompression is startup
# cost, not per-screening cost; lazy first-call load made
# the first screening superlinear.
_attested_word("")
_common_word("")


_CLUSTER_ONSETS = (
    ('schw', 'schm', 'str', 'spr', 'scr', 'spl', 'squ', 'thr', 'shr', 'sch', 'sph', 'chr', 'phr', 'phl', 'psh', 'bl', 'br', 'cl', 'cr', 'dr', 'fl', 'fr', 'gl', 'gr', 'pl', 'pr', 'tr', 'tw', 'dw', 'qu', 'th', 'sh', 'ch', 'ph', 'wh', 'gh', 'kn', 'gn', 'wr', 'ps', 'pt', 'pn', 'mn', 'rh', 'ts', 'tz', 'sw', 'sk', 'sl', 'sm', 'sn', 'sp', 'st', 'sc', 'sq', 'sv', 'fj', 'cz', 'kh', 'zh')
)
_CLUSTER_ATTESTED = lzma.decompress(base64.b85decode(
    "{Wp48S^xk9=GL@E0stWa8~^|S5YJf5;4AS1{apY6Z~gjpm{1F4>QOze+GZa~J;RQ~z4tG>h5"
    "=fRT?nWofw$8pJcsL2$*IHaJuA&}X1l7XXl}6LaL*q_Q}gnL#&83^k4H0v6`Oh(b?JWWY8>z"
    "kvV?7I=$fuhqOzjLOdD_`7#2@qIo}ywzt?}UMb={!0Q|~cYM|>L@IVGMzlnb$thut{i`DNKM"
    "14{I8o-1aWciPtC155Po)9LiZH5kra@Ul0SJ_e1M+m|YvR4xwb}t5XiK(X(_Wd<ich4wSzz+"
    "vrkcR$IU*}AhB`Z2Vh$dHj7|)$g@?MNVtIwBpSC8H2foW-@{6IUGbJk(zT%=22f{Sxb@QMGs"
    "yJsBK;PO5Ru3_|Wy%3gezJAwGW68D16s?Z|1v6GM*MT^ic*aj0XCHk~ZV|@-t|&XQhcM?F(N"
    "M;bA!2PeO>_L%^hF{yy13~?Jo&l|z4=!%tQ^eBosY|Cn$ME5awX0%RD!~~BwbL`u6Lt8egYw"
    "cG^#uy3Zx9g*$|#B0BEe!*2gr2##Ijp1sHZ2#(W+0K3ViXj}a&7m^*M~j9I;9iBfPTUlpnFI"
    "3^7!smZ^^L4}f=Rj)e!gG+rz^97t4`%qm8fZ9oI(w}_C-No#sArZDr2$(b7a%v-P-XTt;d~e"
    "s;<9*%PZu8BYkduNbO*i~<{%h+~3hwnkTyajjn0=v^@C>oxwNzl%DJ2-cYaE5bn0r+_xLJ0m"
    "7F~cKX*^h-8Po0UaeK58JZP14K&7><q^<>}UXjb7pn>QC!2RK$)U<b(UF}%?FpiD|qTbEaV>"
    "|Qn*p342Ckes^j>kGZv%yPtR)wc1XFBU(L4)UjgdGGZ+ei)_7Js0`c{!fvnt=&v5Ky87ZJ?Q"
    "wM49cNI{dInX=+LK&#94pY$*-)2J;Jj$T7e^)_|FffiLkMSnDN>06~?8DIfs*oEt6Sf5-DkT"
    "}vgUI@Mx3v>7u^Tfv2m^}ighDpcdP+DfIKp*pjpZ!QXZ4Jg;Mq)}Tg>p&po(+j@`spo{6Fcj"
    "~Tp7Y@gT`yuFi6{@#Fo|;a!4Y(-p-}+lHdLcrvOKdZjPHtE=V6-)U;0}6Q9O1s)vLSzhO-`^"
    "?oFKx(B!VDh$|UkC?lrTC*6KUW`qVL(E4yj>7>RR-==Q%LpeQN=3@QAB?IKM0X_VW4O_No{p"
    "2!a9&d=y6cz?V{%`Lg-%XcCM_hizo>ej7PR90U3d_=yes4D31&d8>(zD|yXp|Ov9E}4SJnWs"
    "OwZUk~()+xodv}u<$Pz85M98R&6(bCDCn)tR|E6t_#|Z3(_|xFB;`5QNozC#z>$!v)u^Mi6<"
    ")C0!@^xfjwg&!71Y9`)00000e0U)Buj0H000Ef@@>c)=jy}+gvBYQl0ssI200dcD"))

_CLUSTER_BY_FIRST = {}
for _onset in _CLUSTER_ONSETS:
    _CLUSTER_BY_FIRST.setdefault(_onset[0], []).append(_onset)


def _cluster_syllables(low):
    """Parse a token as a sequence of cluster-onset syllables
    (shre+fle, tri+schwa, shre+flet, 4-5 syllable sequences),
    else None.  English words are not built this way outside
    a small attested class (stable, plasma, blithe); a bare
    sequence of cluster syllables is a value shape whether
    it ends open, with a coda (shreflet), or runs 4-5
    syllables (r24: the open-final 2-3 syllable cap let
    cluster+coda escape at 58-80%).  A final coda of 1-2
    consonants after the last syllable is part of the same
    parse, judged by the same attestation class."""
    parts = []
    i = 0
    while i < len(low):
        onset = next((o for o in _CLUSTER_BY_FIRST.get(
            low[i], ()) if low.startswith(o, i)), None)
        j = i + len(onset) if onset else i
        if onset is None or j >= len(low) \
                or low[j] not in _VOWELS | {"y"}:
            # Final coda after >=2 cluster syllables, incl.
            # digraph codas the onset scan would otherwise
            # consume (shrefle+th, brochro+th, shrefle+ths).
            if len(parts) >= 2 and len(low) - i <= 3 \
                    and all(c not in _VOWELS | {"y"}
                            for c in low[i:]):
                break
            return None
        parts.append((onset, low[j]))
        i = j + 1
        if len(parts) > 8:
            return None
    return parts if 2 <= len(parts) <= 8 else None


def _cluster_attested(parts):
    # y-nucleus cluster syllables take the attested pair
    # class of their i-equivalent (glyphic = gly+phic);
    # unattested y pairs stay shaped (r25 CLUSTER2y).
    parts = [(onset, "i" if vowel == "y" else vowel)
             for onset, vowel in parts]
    # Attested class: every adjacent syllable pair attested.
    if len(parts) > 2:
        return all(_cluster_attested(parts[k:k + 2])
                   for k in range(len(parts) - 1))
    if len(parts) != 2:
        return False
    n = len(_CLUSTER_ONSETS)
    index = ((_CLUSTER_ONSETS.index(parts[0][0]) * 5
              + "aeiou".index(parts[0][1])) * n
             + _CLUSTER_ONSETS.index(parts[1][0])) * 5 \
        + "aeiou".index(parts[1][1])
    return bool(_CLUSTER_ATTESTED[index >> 3]
                & (1 << (index & 7)))


def _quad_misses(low):
    """(common_miss, attested_miss) quadgram counts for a token."""
    framed = "^^^" + low + "$"
    common_miss = attested_miss = 0
    for i in range(len(framed) - 3):
        index = 0
        for ch in framed[i:i + 4]:
            index = index * 28 + _NGRAM_ALPHABET.index(ch)
        tier = (_QUAD_TIER[index >> 2] >> ((index & 3) * 2)) & 3
        if tier < 2:
            common_miss += 1
        if tier < 1:
            attested_miss += 1
    return common_miss, attested_miss


# ------------------------------------------------------------------
# Design v2.5 layer (PR #303 r26): span-local syllable grammar
# (section 2), total segmentation DP with basic/general modes
# (sections 1.2/1.3/1.6), derivational suffix stem evidence
# (sections 1.1/4.2, short-stem third branch identically false),
# symbol-context segment evidence + case shape (section 3.4).
# One pipeline: descriptive iff a complete parse covers every
# part; a shaped/unknown decisive part with no complete parse
# is shaped.  Memo keys carry (start, len, context, mode);
# span legality depends only on (span text, boundary class
# V/C/E), never on text outside the span.
# ------------------------------------------------------------------

_V25_STATS = {"span_items": 0, "span_vector_evals": 0,
              "substring_evals": 0, "strip_evals": 0,
              "fold_max_state": 0, "fold_steps": 0}


def _v25_reset_stats():
    for key in _V25_STATS:
        _V25_STATS[key] = 0


# Closed function set (design 1.2(iv)) and the attested
# two-letter class (design 1.2: two-character attested parts
# carry evidence like any attested part; no prefix table).
_FUNCTION2 = frozenset(
    "a i of to in on at by or an as is it be do go no so up "
    "us we me my he".split())
_ATTESTED2 = frozenset(
    "aa ab ad ae ag ah ai al am an ar as at aw ax ay ba be bi "
    "bo by da de do ed ef eh el em en er es et ex fa fe gi go "
    "ha he hi ho id if in is it jo ka ko ky la li lo ma me mi "
    "mm mo mu my na ne no nu od oe of oh oi ok om on op or os "
    "ow ox oy pa pe pi po qi re sh si so ta te ti to uh um un "
    "up us ut we wo xi xu ya ye yo za ik ak ip".split())

# Derivational/inflectional suffix table, closed (design 1.1).
_SUFFIXES = tuple(sorted(
    "s es ies ied ed ing er est ness ment ments ity ities tion "
    "sion ance ence ship hood dom ism ist ists ly able ible ful "
    "less ous ive al ally ic ical ically ite ide ine ium ate ose "
    "ase ol one ene yne".split(), key=len, reverse=True))

# Design 4.2 tier->score mapping and Q0, published r28
# (B-TEST-R27): quad tier T_j scores j (T_0 bottom < T_1
# attested < T_2 common); QuadSupport requires every framed
# quad at T_2, i.e. mean score >= Q0 = 2.0.  Tier table is
# _QUAD_TIER above (sha256 abd6c7551ec78ce33215521aacfe0204
# 123df92fd3da2adf153503c0029225a3, 153664 bytes packed).
# Design 4.3 BoundStem set: offline strip of the pinned dwyl
# table (370105 words, raw sha256 79c2cb6b0dcee4667666a52a7
# 9190b5a5b1229ef9da86c21e333c412befc6885) by the 1.1 suffix
# table, stem length >= 4: 188048 stems, sorted-join sha256
# 33252e94fe01bd23677089bc1724d9e97f4bbacde9df6e54e9782020
# 50d5af4a.  The runtime stem-evidence proxy (attested-short
# OR syllable+quad at Q0) is the in-repo equivalent proof:
# bound stems chlor-/chalcopyr- pass it, shaped stems fail.
_QUAD_TIER_SCORE = {0: 0, 1: 1, 2: 2}
_QUAD_Q0 = 2.0
_BOUND_STEM_COUNT = 188048
_BOUND_STEM_SHA256 = (
    "33252e94fe01bd23677089bc1724d9e97f4bbacde9df6e54e9782020"
    "50d5af4a")

# Sonority levels (design 2.2): vowel 10, glide 9, liquid 8,
# nasal 7, voiced fricative 6, voiceless fricative 5, voiced
# stop/affricate 4, voiceless stop/affricate 3.
_SONORITY = {}
for _lvl, _units in (
        (9, ("w", "y")), (8, ("l", "r", "rh")),
        (7, ("m", "n", "ng")), (6, ("v", "z")),
        (5, ("f", "s", "sh", "th", "h", "ph", "sch", "wh")),
        (4, ("b", "d", "g", "j", "dge")),
        (3, ("p", "t", "k", "ch", "ck", "tch", "c", "q"))):
    for _u in _units:
        _SONORITY[_u] = _lvl
_VOWEL_DIGRAPHS = frozenset(
    "ai ay ea ee ei ey ie oa oe oi oy oo ou ow au aw eu ew ia "
    "io iu ua ue ui uo".split())
_CONS_DIGRAPHS = ("sch", "tch", "dge", "th", "sh", "ch", "ph",
                  "wh", "ng", "ck", "rh", "qu")
_PLATFORM_CODAS = frozenset(
    ("mp", "nt", "nd", "ngk", "lt", "ld", "rt", "rd"))
_APPENDIX = (("s",), ("z",), ("s", "t"), ("z", "d"),
             ("s", "t", "s"), ("s", "th", "s"))


def _cons_units(text, boundary):
    """Unitize a consonant string span-locally: digraphs whole
    inside the span, doubled consonants collapse, silent h
    after r/l/g before a consonant or a C/E boundary, qu as
    k+w and x as k+s.  Returns sonority levels or None."""
    units = []
    i = 0
    while i < len(text):
        if text[i] in _VOWELS:
            return None
        matched = None
        for dg in _CONS_DIGRAPHS:
            if text.startswith(dg, i):
                matched = dg
                break
        if matched == "qu":
            units.extend((3, 9))
            i += 2
            continue
        if matched:
            units.append(_SONORITY[matched])
            i += len(matched)
            continue
        ch = text[i]
        if ch == "x":
            units.extend((3, 5))
            i += 1
            continue
        if ch == "h" and i > 0 and text[i - 1] in "rlg" and (
                i == len(text) - 1 and boundary in "CE"
                or i + 1 < len(text)):
            i += 1  # silent h, span-local predecessor only
            continue
        if ch not in _SONORITY:
            return None
        if i + 1 < len(text) and text[i + 1] == ch \
                and ch in "bcdfglmnprstz":
            units.append(_SONORITY[ch])
            i += 2
            continue
        units.append(_SONORITY[ch])
        i += 1
    return units


def _onset_ok(units):
    if not units:
        return True
    if units[0] == 5 and len(units) <= 3 and all(
            a < b for a, b in zip(units[1:], units[2:])):
        return True  # s-appendix (score, stable, splash)
    if len(units) > 3:
        return False
    return all(a < b for a, b in zip(units, units[1:]))


_APPENDIX_SPELLINGS = frozenset(
    ("s", "z", "st", "zd", "sts", "sths"))


def _coda_ok(units, text, boundary="E"):
    if units is None:
        return False
    if not units:
        return True
    for split in range(len(text) + 1):
        core_text, tail = text[:split], text[split:]
        if tail and tail not in _APPENDIX_SPELLINGS and not (
                core_text.endswith("x")
                and tail in ("s", "ts", "ths", "t", "th")):
            continue
        core = _cons_units(core_text, boundary) if core_text else []
        if core_text.endswith("x") and core:
            # x = k+s: k closes the core, s opens the appendix
            # (sixths, texts, lynx).
            core = (_cons_units(core_text[:-1], boundary)
                    or []) + [3]
        if core is None or len(core) > 3:
            continue
        if all(a > b for a, b in zip(core, core[1:])):
            return True
        if core_text in _PLATFORM_CODAS or any(
                core_text.startswith(p)
                for p in _PLATFORM_CODAS):
            rest = _cons_units(core_text[2:], boundary) \
                if len(core_text) > 2 else []
            if rest is not None and all(
                    a > b for a, b in zip(rest, rest[1:])):
                return True
    return False


@lru_cache(maxsize=16384)
def _span_ok(span, boundary):
    """One syllable span under boundary class V/C/E (design
    2.4/2.5).  Span-local: y-nucleus, syllabic consonant and
    silent h read only span-internal predecessors plus the
    boundary class."""
    _V25_STATS["span_vector_evals"] += 1
    if not span or not span.isalpha() or len(span) > 14:
        return False
    # Syllabic consonant nucleus: only at E, span-internal
    # consonant predecessor, no vowel nucleus in span.
    if boundary == "E" and span[-1] in "mnlr" \
            and not any(c in _VOWELS for c in span) \
            and len(span) >= 2:
        onset = _cons_units(span[:-1], boundary)
        if onset and _onset_ok(onset):
            return True
    # Vowel / y nucleus positions.
    for i, ch in enumerate(span):
        nuclei = []
        if ch in _VOWELS:
            nuclei.append(i + 1)
            if span[i:i + 2] in _VOWEL_DIGRAPHS:
                nuclei.append(i + 2)
        elif ch == "y" and i > 0 \
                and not any(c in _VOWELS for c in span) \
                and (i + 1 < len(span)
                     and span[i + 1] not in _VOWELS
                     or i == len(span) - 1
                     and boundary in "CE"):
            nuclei.append(i + 1)
        for j in nuclei:
            onset = _cons_units(span[:i], boundary)
            if onset is None or not _onset_ok(onset):
                continue
            coda_text = span[j:]
            coda = _cons_units(coda_text, boundary)
            if coda is None:
                continue
            if _coda_ok(coda, coda_text, boundary):
                return True
    return False


def _span_vector(span):
    """Legality vector [V, C, E] for a span (design 2.5)."""
    _V25_STATS["span_items"] += 1
    return [_span_ok(span, b) for b in "VCE"]


@lru_cache(maxsize=16384)
def _syllable_parse(low):
    """Whole-token syllable parse by span DP; boundary class
    from the following letter class, E at token end."""
    n = len(low)
    if not n or not low.isalpha():
        return False
    memo = {}

    def go(pos):
        if pos == n:
            return True
        if pos in memo:
            return memo[pos]
        memo[pos] = False
        for end in range(pos + 1, min(n, pos + 14) + 1):
            boundary = "E" if end == n else (
                "V" if low[end] in _VOWELS else "C")
            if _span_ok(low[pos:end], boundary) and go(end):
                memo[pos] = True
                return True
        return False

    return go(0)


def _quad_support(low):
    """Quad support (design 4.2): no attested-tier miss and
    no common-tier miss on the stem profile."""
    return _quad_misses(low) == (0, 0)


@lru_cache(maxsize=16384)
def _stem_evidence(stem, depth=0):
    """StemEvidence (design 4.2): attested OR bound stem OR
    (syllable parse AND quad support), third branch only for
    stem length >= 4; shorter stems identically false there."""
    if len(stem) <= 4 and _attested_short(stem) and (
            _quad_misses(stem)[0] == 0
            or _quad_misses(stem)[0] == 1
            and stem[0] not in _VOWELS
            and stem[-1] != stem[-2]):
        return True
    if stem in _ATTESTED2 or stem in _FUNCTION2:
        return True
    if stem.endswith("s") and stem[:-1] in _ATTESTED2:
        return True
    if len(stem) < 4:
        return False
    # Compound stem (design 1.2: derived stem recognizes a
    # complete parse, r26 B1 bookclubness): basic-mode
    # recursion on the strictly shorter stem, depth <= 2.
    if depth < 2 and any(
            _part_evidence(stem[:i], depth=depth)
            and _part_evidence(stem[i:], depth=depth)
            and _quad_misses(stem[:i]) == (0, 0)
            and _quad_misses(stem[i:]) == (0, 0)
            and stem[i - 1] != stem[i - 2]
            and stem[-1] != stem[-2]
            for i in range(3, len(stem) - 2)):
        return True
    # Multi-part compound stem (r27 B-BASE: bookclubdogwalk
    # +ness): a complete basic parse into >= 2 evidence parts
    # of length >= 3 is stem evidence, recursively, not a
    # two-part enumeration.  Flat-attested stems are the
    # design 1.3 reclassification, counted as known limit.
    if depth < 2 and len(stem) >= 9 \
            and _compound_parts(stem, depth) >= 3:
        return True
    common, attested = _quad_misses(stem)
    return _syllable_parse(stem) \
        and attested == 0 and (
        common == 0 or len(stem) >= 7 and common <= 3)


@lru_cache(maxsize=16384)
def _derived_evidence(part, depth=0):
    """Derivational parse: closed suffix + stem evidence,
    stem transforms e-drop / y->i / undoubling only."""
    _V25_STATS["strip_evals"] += 1
    for suffix in _SUFFIXES:
        if not part.endswith(suffix) \
                or len(part) - len(suffix) < 2:
            continue
        stem = part[:-len(suffix)]
        candidates = [stem]
        # Design 1.1 transforms are suffix-scoped (r26 B4):
        # e-drop only -ing/-ed, undoubling only
        # -ed/-ing/-er/-est, y->i only -ies/-ied/-ily.
        # Other suffixes recognize the stem itself only, so
        # a shaped stem cannot borrow a transform outside
        # its class (sheettity, gybable, vizirrity).
        if suffix in ("ing", "ed"):
            candidates.append(stem + "e")
        if suffix in ("ies", "ied") or part.endswith("ily"):
            if stem.endswith("i"):
                candidates.append(stem[:-1] + "y")
        if suffix in ("ed", "ing", "er", "est") \
                and len(stem) >= 2 and stem[-1] == stem[-2]:
            candidates.append(stem[:-1])
        # Transform-shaped stems borrow no evidence outside
        # their suffix class (r27 B-TRANS): a doubled-final
        # stem before a non-undoubling suffix (tenn+ity,
        # hopp+ly) and a consonant+i stem before a non-y->i
        # suffix (brekki+ness) must carry attested-tier
        # evidence themselves (part evidence + quad Q0, and
        # for i-stems a basic parse), not the loose stem
        # branch.  Genuine full/odd/stiff and happi/beauti/
        # plenti pass that bar; tenn/hopp/brekki do not.
        if suffix not in ("ed", "ing", "er", "est", "s",
                          "es") \
                and len(stem) >= 3 \
                and stem[-1] == stem[-2] \
                and stem[-1] not in _VOWELS \
                and not (_part_evidence(stem, depth=depth)
                         and _quad_misses(stem) == (0, 0)):
            continue
        if suffix not in ("ies", "ied") \
                and not part.endswith("ily") \
                and len(stem) >= 4 and stem[-1] == "i" \
                and stem[-2] not in _VOWELS \
                and not (_part_evidence(stem, depth=depth)
                         and _quad_misses(stem) == (0, 0)
                         and _basic_parse(stem, depth + 1)):
            continue
        # Plural -s/-es on a derivational stem (brekkines
        # from brekkiness) must itself parse as derived;
        # the loose long-stem branch does not launder it.
        if suffix in ("s", "es") and stem.endswith(
                ("ness", "ity", "ities")) \
                and not _derived_evidence(stem, depth):
            continue
        if any(_stem_evidence(c, depth) for c in candidates):
            return True
    return False


@lru_cache(maxsize=16384)
def _part_evidence(part, context="standalone", depth=0):
    """Positive descriptive evidence for one part (design
    1.2): attested, function, derived, or syllable+quad.
    Symbol context admits attested/derived only (3.4)."""
    if not part or len(part) > 46 or not part.isalpha():
        return False
    if len(part) == 1:
        return part in "ai"
    if part in _FUNCTION2 or part in _ATTESTED2:
        return True
    if len(part) >= 5 and _attested_word(part):
        return True
    if len(part) <= 4 and _attested_short(part) and (
            _quad_misses(part)[0] == 0
            or _quad_misses(part)[0] == 1
            and part[0] not in _VOWELS
            and part[-1] != part[-2]):
        return True
    if _derived_evidence(part, depth):
        return True
    if context == "symbol-segment":
        return False
    # A suffix-shaped part (irrity, ettity) is derived-form
    # evidence only: the syllable+quad branch must not
    # launder a shaped stem + closed suffix (r26 B4).
    for suffix in _SUFFIXES:
        if len(suffix) >= 3 and part.endswith(suffix) \
                and len(part) - len(suffix) >= 1:
            if not _stem_evidence(part[:-len(suffix)], depth):
                return False
            break
    # Vowel-initial attested parts (ocean, umbrella, island)
    # carry the same syllable+quad evidence (r26 B1 F0);
    # quad support is the attestation gate either way.
    return len(part) >= 5 \
        and _syllable_parse(part) and _quad_support(part)


@lru_cache(maxsize=16384)
def _compound_parts(low, depth=0):
    """Max parts in a complete segmentation into evidence
    parts of length >= 3 (part evidence or basic parse of
    the part), or 0.  DP over positions, parts strictly
    shorter than the whole (r27 B-BASE triple compounds)."""
    n = len(low)
    if n < 6:
        return 0
    best = [-1] * (n + 1)
    best[n] = 0
    for pos in range(n - 3, -1, -1):
        for end in range(pos + 3, n + 1):
            if best[end] < 0:
                continue
            part = low[pos:end]
            # Attested-tier parts only: a syllable+quad
            # opaque part (exagg in notexagghome) does not
            # carry a compound rescue (r25 family bound).
            # The evidence is the same at every part length
            # (r30 B-BASE-R29): short parts attested-short
            # quad-clean, longer parts attested full words;
            # a length window on parts false-blocked the
            # compound legal space (bookclubpaper).
            if (end - pos <= 4 and _attested_short(part)
                    and part[-1] != part[-2]
                    and _quad_misses(part)[0] == 0
                    or end - pos >= 5
                    and _attested_word(part)):
                best[pos] = max(best[pos], best[end] + 1)
    return best[0] if best[0] >= 2 else 0


def _head_form(rest, depth=0, strict=False):
    """One-letter-head form (ebook, ebookclub, tshirt): a
    head letter over a basic remainder, not itself a flat
    attested parse.  Such a form may not serve as the
    remainder of another one-letter head (design 1.2(b):
    remainder parse must be basic, no nested (b) node);
    stacked heads xebookclub / dogxebook refuse (r27
    B-STACK).  Attested remainders (ticket, turn, paper)
    are not head forms: flat parse or length < 5 or a
    non-head initial letter."""
    if strict and not (_attested_short(rest[1:])
                       or _attested_word(rest[1:])
                       or _compound_parts(rest[1:]) >= 2
                       or _part_evidence(rest[1:])
                       and _quad_misses(rest[1:]) == (0, 0)):
        # Alpha stacked gate: inner remainder must be an
        # attested word or compound (book, ticket, reader,
        # axis, turn, bookclub), not a quad-clean fragment
        # (pired in expired, arina in tzarina, iche in
        # quiche, lene in xylene).
        return False
    return len(rest) >= 5 and rest[0] in "exzqgvtuy" \
        and (rest[0] not in "ty"
             or not _flat_parse_min2(rest)) \
        and _basic_remainder_ok(rest[1:], depth + 1)


@lru_cache(maxsize=16384)
def _descriptive_parse(low, mode="general", depth=0,
                       require_b=False):
    """Total segmentation DP (design 1.6): complete parse
    covering every part.  General mode admits one-letter-head
    compound nodes whose remainder parses in basic mode
    (nested intermediate allowed, stacked heads refused);
    basic mode admits no one-letter head.  Depth-bounded
    recursion on strictly shorter remainders."""
    if depth > 4 or not low or not low.isalpha() \
            or len(low) > 64:
        return False
    n = len(low)
    memo = {}

    def go(pos, allow_b, need_b, prev_clean=True,
           prev_len=0):
        key = (pos, allow_b, need_b, prev_clean, prev_len)
        if key in memo:
            return memo[key]
        memo[key] = False
        _V25_STATS["substring_evals"] += 1
        if pos == n:
            memo[key] = not need_b
            return memo[key]
        # One-letter head node: remainder basic parse.
        if allow_b and mode == "general" and n - pos >= 4:
            rest = low[pos + 1:]
            # Any compound node head (design 1.2(b)): the
            # remainder judgment is the basic-parse predicate
            # itself, no remainder-length window (r26 B1:
            # dogxbookclub remainder >= 7).
            if not _head_form(rest, depth) \
                    and _basic_remainder_ok(
                    rest, depth + 1,
                    compound_min=4 if pos == 0 else 3) and not (
                    pos == 0 and (
                        low[pos] not in "exzqgvtuy"
                        and not (_part_evidence(
                            rest, depth=depth)
                            and _quad_misses(rest)[0] <= 2)
                        or len(rest) >= 3
                        and rest[0] in _VOWELS
                        and rest[1] == rest[2]
                        and rest[1] not in _VOWELS)) and (
                    pos == 0 or (prev_clean
                                 and prev_len >= 3
                                 and low[pos] in "exzqg"
                                 and (low[pos] != "e"
                                      or prev_len >= 4)
                                 and (len(rest) >= 5
                                      or prev_len >= 4
                                      and low[pos] == "e")
                                 or rest in (
                        "ite", "ine", "ide", "ium", "ate",
                        "ose")) and (
                        len(rest) >= 5
                        or len(rest) == 4
                        and _quad_misses(rest) == (0, 0)
                        or rest in ("ite", "ine", "ide",
                                    "ium", "ate", "ose"))) \
                    and not (
                    pos == 0 and rest[0] in _VOWELS
                    and len(rest) >= 5
                    and _attested_short(rest[1:])):
                memo[key] = True
                return True
        for end in range(pos + 1, min(n, pos + 46) + 1):
            part = low[pos:end]
            if len(part) == 1 and part not in "ai":
                continue
            if _part_evidence(part, depth=depth) \
                    and go(end, allow_b, need_b,
                           _quad_misses(part) == (0, 0),
                           len(part)):
                memo[key] = True
                return True
        return False

    return go(0, mode == "general", require_b)


def _basic_parse(low, depth=0):
    return _descriptive_parse(low, "basic", depth)


@lru_cache(maxsize=16384)
def _basic_remainder_ok(rest, depth=0, compound_min=3):
    """One-letter-head remainder: a whole part with evidence
    (bike, shirt, force), or a short attested/flat remainder
    (ebus, ite).  Short attested fragments alone (is+hic,
    i+ther) and short-stem derivations (ish+ic) do not
    carry a head."""
    if len(rest) <= 4:
        return (_attested_short(rest) and (
            _quad_misses(rest)[0] == 0
            or _quad_misses(rest)[0] == 1
            and rest[0] not in _VOWELS
            and rest[-1] != rest[-2])) \
            or rest[0] in "ai" and _flat_attested_parse(rest)
    # Short-stem derivation does not carry a head
    # (ish+ic, r26; ak+able in makable, r27 B-TRANS):
    # derived remainder needs stem >= 4.  This guard runs
    # before the quad branch, which otherwise launders a
    # two-letter stem + suffix as a quad-clean part.
    for suffix in _SUFFIXES:
        if suffix in ("able", "ible", "ity", "ities",
                      "ness", "ful", "hood", "ic", "ical",
                      "ly", "ally", "ous", "ive", "al") \
                and rest.endswith(suffix) \
                and 1 <= len(rest) - len(suffix) < 4 \
                and not _attested_short(rest):
            return False
    if _quad_misses(rest) == (0, 0) \
            and _part_evidence(rest, depth=depth):
        return True
    if _part_evidence(rest, depth=depth) and (
            _derived_evidence(rest, depth)
            and any(rest.endswith(suffix)
                    and (_basic_parse(
                        rest[:-len(suffix)], depth + 1)
                         or _quad_misses(
                             rest[:-len(suffix)])
                         == (0, 0))
                    for suffix in _SUFFIXES
                    if len(rest) - len(suffix) >= 3)
            or not _derived_evidence(rest, depth)):
        return True
    if depth < 2:
        # Compound remainder (bookclub): both parts carry
        # evidence and are at least 3 chars; flat attested
        # short fragments (ed+tar) do not carry a head.
        for i in range(compound_min, len(rest) - 2):
            if _part_evidence(rest[:i], depth=depth) \
                    and rest[i - 1] != rest[i - 2] \
                    and _quad_misses(rest[:i]) == (0, 0) \
                    and _part_evidence(
                        rest[i:], depth=depth) \
                    and (len(rest) - i >= 5
                         or _quad_misses(
                             rest[i:]) == (0, 0)):
                return True
    for suffix in _SUFFIXES:
        if rest.endswith(suffix) and len(rest) \
                - len(suffix) >= 4 and _stem_evidence(
                    rest[:-len(suffix)], depth) and (
                    _basic_parse(
                        rest[:-len(suffix)], depth + 1)
                    or _quad_misses(
                        rest[:-len(suffix)]) == (0, 0)):
            return True
    return False


@lru_cache(maxsize=16384)
def _flat_attested_parse(low):
    """All parts attested/function, at least two parts
    (design 1.3 flat parse, counted separately)."""
    n = len(low)
    memo = {n: True}

    def go(pos, parts):
        if pos == n:
            return parts >= 2
        key = (pos, parts >= 2)
        if key in memo:
            return memo[key]
        memo[key] = False
        for end in range(pos + 1, min(n, pos + 5) + 1):
            part = low[pos:end]
            if part in _FUNCTION2 or part in _ATTESTED2 or (
                    len(part) <= 4 and _attested_short(part)
                    and _quad_misses(part)[0] == 0):
                if go(end, parts + 1):
                    memo[key] = True
                    return True
        return False

    return go(0, 0)


@lru_cache(maxsize=16384)
def _flat_parse_min2(low):
    """Flat attested parse with every part length >= 2
    (ticket = ti|cket); a flat parse that needs a one-letter
    part (uturn = u|turn, eticket = e|ti|cket) is a head
    form, not an attested remainder."""
    n = len(low)
    memo = {n: True}

    def go(pos):
        if pos in memo:
            return memo[pos]
        memo[pos] = False
        for end in range(pos + 2, min(n, pos + 5) + 1):
            part = low[pos:end]
            if part in _FUNCTION2 or part in _ATTESTED2 or (
                    len(part) <= 4 and _attested_short(part)
                    and _quad_misses(part)[0] == 0):
                if go(end):
                    memo[pos] = True
                    return True
        return False

    return n >= 4 and go(0)


@lru_cache(maxsize=16384)
def _basic_segmentation(low, depth=0):
    """Complete segmentation into >= 2 evidence parts of
    length >= 3 (home|garden).  Basic attribution wins over
    a stacked reading (hom|e|garden), design 1.2."""
    n = len(low)
    memo = {n: 0}

    def go(pos):
        if pos in memo:
            return memo[pos]
        memo[pos] = -1
        for end in range(pos + 3, n + 1):
            part = low[pos:end]
            # Every segment attested (r28 B-STACK):
            # gere|ader and doge|eticket are not
            # home|garden; a quad-clean fragment segment
            # does not carry a basic attribution.  Short
            # segments take the same attested-short
            # evidence as compound parts (r30 B-BASE-R29).
            if _attested_word(part) or (
                    len(part) <= 4
                    and _attested_short(part)
                    and part[-1] != part[-2]
                    and _quad_misses(part)[0] == 0):
                rest = go(end)
                if rest >= 0:
                    memo[pos] = max(memo[pos], rest + 1)
        return memo[pos]

    return go(0) >= 2


@lru_cache(maxsize=16384)
def _v25_rescue(low):
    """Descriptive rescue outranking density only for parses
    the density pipeline cannot see: one-letter-head nodes
    or flat attested compounds.  Other complete parses do
    not bypass compound-laundering detection."""
    if len(low) > 25:
        # Long-token prescreen (r26 B-PERF): a one-letter
        # head + single-part remainder cannot cover >25
        # chars; density already judged the token.  The
        # multi-part compound branch (r27 B-BASE) still
        # applies up to the part cap.
        return len(low) <= 46 and (
            _compound_parts(low) >= 2
            or _derived_evidence(low) and any(
                low.endswith(suffix)
                and _compound_parts(
                    low[:-len(suffix)]) >= 2
                for suffix in _SUFFIXES
                if len(low) - len(suffix) >= 6))
    if len(low) < 5:
        return low[0] in _VOWELS and _attested_short(low[1:]) \
            and _quad_misses(low[1:])[0] == 0
    if not _head_form(low[1:]) \
            and _basic_remainder_ok(low[1:], compound_min=4) and (
            low[0] in "exzqgvtuy"
            or _part_evidence(low[1:])
            and _quad_misses(low[1:])[0] <= 2) and not (
            len(low) >= 4 and low[1] in _VOWELS
            and low[2] == low[3]
            and low[2] not in _VOWELS) and not (
            low[0] not in "ai" and low[1] in _VOWELS
            and len(low) >= 6
            and _attested_short(low[2:])):
        # Stacked heads refused (xebook = x + e + book);
        # a single head over an attested remainder stands.
        return True
    if len(low) >= 7 and _derived_evidence(low) and any(
            low.endswith(suffix)
            and (_basic_parse(low[:-len(suffix)])
                 or _quad_misses(
                     low[:-len(suffix)]) == (0, 0))
            for suffix in _SUFFIXES
            if len(suffix) >= 3
            and len(low) - len(suffix) >= 3):
        return True
    if len(low) >= 7 and _compound_parts(low) >= 2:
        # Compound of attested parts (r27 B-BASE triple,
        # r30 B-BASE-R29 two-part and nested): a complete
        # attested-part segmentation is descriptive
        # evidence the density pipeline cannot see across
        # part seams, at any part count or nesting depth.
        # Transform/stacked/repeat/laundered gates run
        # before this rescue and are not bypassed by it.
        return True
    if len(low) >= 9 and _derived_evidence(low) and any(
            low.endswith(suffix)
            and _compound_parts(low[:-len(suffix)]) >= 2
            for suffix in _SUFFIXES
            if len(low) - len(suffix) >= 6):
        # Nested compound stem + closed suffix
        # (bookclubdogwalkness class, r30 B-BASE-R29).
        return True
    if len(low) >= 6 and _descriptive_parse(
            low, require_b=True):
        # Complete descriptive parse is positive evidence
        # (design 1.6): compound stems, nested heads and
        # vowel-initial remainders included (r26 B1).
        # Transform borrowing is closed in
        # _derived_evidence, so a parse cannot be built
        # from a shaped stem plus an out-of-class suffix.
        return True
    if low.endswith("s"):
        return False  # plural tail never launders (r25)
    for suffix in ("ite", "ine", "ide", "ium", "ate", "ose"):
        if low.endswith(suffix) and 2 <= len(low) \
                - len(suffix) <= 4 \
                and _stem_evidence(low[:-len(suffix)]):
            return True
    return False


def _case_transitions(seg):
    return sum(1 for a, b in zip(seg, seg[1:])
               if a.isupper() != b.isupper())


def _symbol_context_shaped(tok):
    """Symbol-context strong form (design 3.4): segments
    joined by #/$/%/@-class symbols are descriptive only by
    attestation or derivation; case transitions >= 2 in a
    segment make it non-descriptive; any non-descriptive
    segment is decisive (nd >= 1, no complete parse)."""
    if not re.search(r"[#$%@!+~^]", tok):
        return False
    # Judge each symbol-joined chunk on its own (r26 B3):
    # a subject segment before -/_ (password-baba#gigi) is
    # binding structure, not a symbol segment; the chunk
    # baba#gigi is all-attested descriptive.
    chunks = [c for c in re.split(r"[-_\s]+", tok)
              if re.search(r"[#$%@!+~^]", c)]
    return any(_symbol_chunk_shaped(c) for c in chunks)


def _symbol_chunk_shaped(tok):
    # No length/count prescreen (r28 B-PERF: len>80 and
    # parts>8 prescreens let long symbol bindings escape);
    # nd>=1 is decisive, so exit at the first such segment
    # and long chunks stay linear in the first bad segment.
    parts = [s for s in re.split(r"[^A-Za-z0-9]+", tok) if s]
    if len(parts) < 2:
        return False
    # Long symbol chain (r30 B-SYM-R29): a reduplicative
    # repeat segment is non-descriptive evidence, and in
    # a chain of >= 3 segments the first such segment
    # decides, however long the chain runs (baba# x30);
    # the scan is linear and exits at that segment.  A
    # two-segment repeat pair (baba#gigi) stays
    # descriptive.
    if len(parts) >= 3:
        for seg in parts:
            low = seg.lower()
            if seg.isalpha() and len(low) >= 4 \
                    and len(low) % 2 == 0 \
                    and low[:len(low) // 2] * 2 == low:
                return True
    nd = 0
    for seg in parts:
        if seg.isdigit():
            continue
        if _case_transitions(seg) >= 2:
            nd += 1
            continue
        alpha = "".join(c for c in seg if c.isalpha()).lower()
        if not alpha or any(c.isdigit() for c in seg) \
                or not _part_evidence(alpha,
                                      "symbol-segment"):
            return True
    return nd >= 1


_KB_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
_KB_POS = {ch: (r, c) for r, row in enumerate(_KB_ROWS)
           for c, ch in enumerate(row)}
_ALPHA_ONSETS_2 = frozenset("""
bl br cl cr dr fl fr gl gr pl pr tr tw dw qu
th sh ch ph wh gh kn gn wr ps pt pn mn rh ts tz
sw sk sl sm sn sp st sc sq sv fj cz kh zh
""".split())
_ALPHA_ONSETS_3 = frozenset(
    "str spr scr spl squ thr shr sch sph chr phr phl chl".split())
# Loanword onset class: attested English onsets outside the
# native cluster inventory (fjord, czar, khaki, schwa, tsar).
_LOAN_ONSETS = frozenset(
    "fj cz kh zh ts tz ps pn gn kn wr mn rh sch phl sph chr phr "
    "thr shr squ schw xr psh schm chl schl".split())


def _kb_step(a, b):
    """Keyboard step class: (axis, direction) for horizontal,
    vertical and diagonal single-key moves, else None."""
    dr, dc = b[0] - a[0], b[1] - a[1]
    if dr == 0 and abs(dc) == 1:
        return (0, 1 if dc > 0 else -1)
    if dc == 0 and abs(dr) == 1:
        return (1, 0)
    if abs(dr) == 1 and abs(dc) == 1:
        return (2, 0)
    return None


def _keyboard_pattern(tok):
    """Keyboard-pattern class: pure walks along a row, column or
    diagonal (qwertyuiop, zxcvbnm, poiuytrewq), and zigzag runs
    of straight segments joined by short grid wraps
    (qazwsxedc, qweasdzxc, okmijn, rfvtgb)."""
    tok = tok.lower()
    n = len(tok)
    if n < 4:
        return False
    pts = [_KB_POS[c] for c in tok]
    first = _kb_step(pts[0], pts[1])
    if first and all(_kb_step(a, b) == first
                    for a, b in zip(pts, pts[1:])):
        return True
    if n < 5:
        return False
    runs = []
    cur = [0]
    for i in range(n - 1):
        if _kb_step(pts[i], pts[i + 1]):
            cur.append(i + 1)
            continue
        if (abs(pts[i + 1][0] - pts[i][0]) <= 2
                and abs(pts[i + 1][1] - pts[i][1]) <= 2):
            runs.append(cur)
            cur = [i + 1]
            continue
        return False
    runs.append(cur)
    if len(runs) < 2:
        return False
    axes = set()
    for run in runs:
        if len(run) < 3:
            return False
        steps = {_kb_step(pts[a], pts[b])
                 for a, b in zip(run, run[1:])}
        if len(steps) != 1 or None in steps:
            return False
        axes.add(steps.pop()[0])
    return len(axes) == 1


def _digit_keyboard_walk(tok):
    """Digit+alpha keyboard walk class (1qaz2wsx, 2wsx3edc,
    zaq12wsx, xsw2qaz, ujm9ik): runs of king-adjacent keys on
    the full grid incl. the digit row, joined by short wraps.
    Descriptive digit segments (manager123, report2024) are
    not king-adjacent runs."""
    tok = tok.lower()
    if len(tok) < 5 or not any(c.isdigit() for c in tok):
        return False
    if not all(c in _KB_POS for c in tok):
        return False
    pts = [_KB_POS[c] for c in tok]
    runs = []
    cur = [0]
    for i in range(len(tok) - 1):
        dr = abs(pts[i + 1][0] - pts[i][0])
        dc = abs(pts[i + 1][1] - pts[i][1])
        if dr <= 1 and dc <= 1 and (dr or dc):
            cur.append(i + 1)
            continue
        if dr <= 3 and dc <= 2:
            runs.append(cur)
            cur = [i + 1]
            continue
        return False
    runs.append(cur)
    adjacent = sum(len(run) - 1 for run in runs)
    return adjacent >= len(tok) - 3 and len(runs) <= 4


def _case_shape_bad(tok):
    """Mixed or internal capitals are not an English word shape
    (ObWbPhPo, eIIQrXSFgJ); plain, UPPER and Cap-initial forms
    stay descriptive."""
    return not (tok.islower() or tok.isupper()
                or (tok[0].isupper() and tok[1:].islower()))


def _word_skeleton_bad(tok):
    """English word skeleton: a vowel core inside a ratio band,
    a legal onset cluster before the first vowel, and bounded
    consonant runs.  Random alpha values violate one of these
    (jtdupmne starts with jt-, iduvgjqezn carries vgjq)."""
    letters = tok.lower()
    n = len(letters)
    first_vowel = -1
    vowels = 0
    run = 0
    longest_run = 0
    for i, ch in enumerate(letters):
        is_v = ch in _VOWELS or (ch == "y" and i > 0)
        if is_v:
            vowels += 1
            if first_vowel < 0:
                first_vowel = i
            run = 0
        else:
            run += 1
            if run > longest_run:
                longest_run = run
    if first_vowel < 0:
        return True
    if not 0.08 <= vowels / n <= 0.85:
        return True
    onset = letters[:first_vowel]
    if onset and onset not in _LOAN_ONSETS and not (len(onset) == 1
                      or (len(onset) == 2 and onset in _ALPHA_ONSETS_2)
                      or (len(onset) == 3
                          and onset in _ALPHA_ONSETS_3)):
        return True
    return longest_run >= 6


_STRONG_SUFFIXES = (
    "ities", "ition", "ation", "ness", "ment", "ship",
    "hood", "able", "ible", "ally", "ical", "tion",
    "sion", "ance", "ence", "less", "ful", "ous", "ive",
    "ity", "dom", "ism", "ist", "ly", "ic", "al", "er",
    "est", "ed", "ing", "ies", "ied", "es", "s")


@lru_cache(maxsize=16384)
def _common_parts_segmentation(low):
    """Segmentation into exactly 2 common parts of
    length >= 3 (sun|bath); chemical fragment
    segmentations (ace|tani|lid) do not count."""
    n = len(low)
    return n <= 11 and any(
        _common_word(low[:i]) and _common_word(low[i:])
        for i in range(3, n - 2))


def _transform_hard(low, _depth=0):
    """Out-of-class transform hard signal (r28 B-TRANS,
    r30 B-TRANS-R29): a y->i / e-drop / undoubling stem
    borrowing evidence outside its suffix class.  The
    exemption lands on the FULL word: a common-attested
    whole word (family, capable) or an attested whole
    word (prettily, readable, snazziness) carries no hard
    signal, but an attested y-form / e-form / undoubled
    base does not exempt an unattested derivative
    (snazziity, veuves, quartettful, seizery).  The one
    class where attestation does not exempt is the
    monosyllabic CVC e-drop stem before a derivational
    suffix (writable, movable: disclosed known limit);
    common attestation separates that class (likable).
    Every suffix parse is judged, and a chained suffix
    (tizziical+ly) inherits the stem's hard signal.
    """
    if _common_word(low):
        return False
    # Productive prefix over an attested, transform-clean
    # remainder (restoppable = re + stoppable) is not a
    # borrowing; the remainder carries the evidence.
    if _depth == 0:
        for prefix in ("re", "un", "pre"):
            if not low.startswith(prefix) \
                    or len(low) <= len(prefix) + 4 \
                    or not _attested_word(
                        low[len(prefix):]):
                continue
            # The borrowing must live in the remainder
            # only: if the prefixed stem itself has an
            # attested e-form / y-form (precontribute),
            # the whole word is the transform derivative.
            remainder = low[len(prefix):]
            borrowed = False
            for suffix in _STRONG_SUFFIXES + (
                    "ery", "ory", "ary", "ol"):
                if remainder.endswith(suffix) and len(
                        remainder) - len(suffix) >= 3:
                    stem = prefix + remainder[
                        :-len(suffix)]
                    if _attested_word(stem + "e") or (
                            stem.endswith("i")
                            and _attested_word(
                                stem[:-1] + "y")):
                        borrowed = True
                    break
            if not borrowed:
                return False
    full_attested = _attested_word(low)
    # -axis compound head noun (daxis, yaxis class):
    # the i is the head noun's own stem, not y->i.
    if low.endswith("axis") and len(low) <= 7:
        return False
    # Single head over a vowel-initial attested
    # remainder (yaxis = y+axis) is a head form, not a
    # transform borrowing; a consonant-initial attested
    # remainder (ethinness = e+thinness) does not exempt
    # an e-drop stem.
    if low[0] in "exzqgvtuy" and low[1] in _VOWELS \
            and _attested_word(low[1:]) and not any(
                low.endswith(suffix)
                and _attested_word(
                    low[:-len(suffix)] + "e")
                for suffix in _STRONG_SUFFIXES + (
                    "ery", "ory", "ary", "ol")
                if len(low) - len(suffix) >= 3):
        return False
    suffixes = _STRONG_SUFFIXES + (
        "ically", "ities", "ments", "ists", "ery", "ory",
        "ary", "ol")
    for suffix in suffixes:
        if not low.endswith(suffix) \
                or len(low) - len(suffix) < 3:
            continue
        stem = low[:-len(suffix)]
        # Chained suffix: the stem itself is an out-of-class
        # transform derivative (tizziical+ly, snazziity+s).
        if _depth < 2 and not full_attested and suffix in (
                "ly", "ally", "ically", "ness", "ments",
                "ities", "ists", "s", "es") \
                and _transform_hard(stem, _depth + 1):
            return True
        # y->i stem: consonant+i stem (snazzi, tizzi) or
        # ie-final stem (tizzie) before any suffix; the
        # in-class -ies/-ied/-ily forms are exempt only
        # when the full word is attested (families,
        # happily), not by the attested y-form alone.
        if not full_attested and len(stem) >= 4 \
                and stem[-1] == "i" \
                and stem[-2] not in _VOWELS:
            return True
        if not full_attested and stem.endswith("ie") \
                and len(stem) >= 5 \
                and _attested_word(stem[:-2] + "y"):
            return True
        # e-drop stem: stem+e is attested or carries part
        # evidence (veuve, xylite, seize, quartette,
        # rulimefoe), at any syllable count and with a
        # doubled final (quartett, serpett).  -ing/-ed are
        # the in-class e-drop suffixes.  The monosyllabic
        # CVC class stays hard even when attested
        # (writable); every other class is exempt only by
        # full-word attestation (readable, vegetable).
        if suffix not in ("ing", "ed") \
                and (stem[-1] not in _VOWELS
                     or stem[-1] in "oa"
                     and _descriptive_parse(stem + "e")) \
                and (_attested_word(stem + "e")
                     or _attested_short(stem + "e")
                     or suffix in (
                         "able", "ible", "ity", "ful",
                         "hood", "ic", "ness", "ly", "ous",
                         "ive", "al", "ment", "less",
                         "ery", "ory", "ary", "ol")
                     and (_part_evidence(stem + "e")
                          or suffix in ("al", "ol")
                          and _descriptive_parse(
                              stem + "e"))
                     and _compound_parts(stem) < 2):
            monosyllabic_cvc = (
                len(stem) >= 3
                and stem[-2] in _VOWELS
                and stem[-3] not in _VOWELS
                and sum(c in _VOWELS for c in stem) == 1)
            if suffix in ("er", "est") and not (
                    len(stem) >= 3
                    and stem[-2] in _VOWELS
                    and stem[-3] not in _VOWELS
                    and sum(c in _VOWELS
                            for c in stem) == 1):
                # Agent-noun -er on a polysyllabic e-stem
                # is lexicalized derivation (tokenizer);
                # -ery remains a transform class (seizery).
                pass
            elif _common_parts_segmentation(stem):
                # Compound stem (sunbath+ness): the
                # e-form attestation is the compound's
                # own second part, not a borrowing.
                pass
            elif suffix in ("s", "es") and len(stem) < 4:
                # Short-stem plural (fics, yeps): len-4
                # attestation class, not e-drop borrowing.
                pass
            elif not full_attested or (
                    monosyllabic_cvc and suffix in (
                        "able", "ible", "ity", "ful",
                        "hood", "ic", "ness", "ly", "ous",
                        "ive", "al", "ment", "less")):
                return True
        # Plural e-drop (rulimefoes, vebelitaes): the
        # e-form parses descriptively but neither stem
        # nor full word carries attested/derived/
        # compound evidence.  Plurals of derived forms
        # (newnesses) and compounds (dogwalks) exempt.
        if suffix in ("s", "es") and not full_attested \
                and not low.endswith(("ness", "nes")) \
                and stem[-1] not in "aeiu" \
                and not _attested_word(stem + "e") \
                and _descriptive_parse(stem + "e") \
                and not _attested_word(stem) \
                and not _attested_short(stem) \
                and len(low) > 4 \
                and not _derived_evidence(stem) \
                and not stem.endswith(
                    ("ness", "nes", "ity", "ities")) \
                and _compound_parts(stem) < 2:
            return True
        # Undoubling stem before a non-undoubling suffix:
        # the undoubled base is attested (quartet, rut,
        # hop) and the full word is not common
        # (quartettful, ruttlic, hoppity); common full
        # words (fullness, oddity, stiffness) exempt at
        # the top.  Broad attestation alone does not
        # exempt this class, as with writable.
        if suffix in (
                "ity", "ful", "hood", "ic", "ness", "ly",
                "ous", "ive", "al", "ment", "less", "able",
                "ible", "ery", "ory", "ary", "ol", "ally",
                "ically", "ities") \
                and not stem.endswith(("less", "ness")) \
                and len(stem) >= 3 \
                and stem[-1] == stem[-2] \
                and stem[-1] not in _VOWELS \
                and (_attested_word(stem[:-1])
                     or _attested_short(stem[:-1])
                     or _part_evidence(stem[:-1])
                     and _quad_misses(stem[:-1]) == (0, 0)):
            return True
    return False


@lru_cache(maxsize=16384)
def _strict_basic_segmentation(low):
    """Segmentation into >= 2 attested full words of
    length >= 4 (ticket|club); fragment parts do not
    count (epa|per|club is not a basic attribution)."""
    n = len(low)
    memo = {n: 0}

    def go(pos):
        if pos in memo:
            return memo[pos]
        memo[pos] = -1
        for end in range(pos + 4, n + 1):
            if _attested_word(low[pos:end]):
                rest = go(end)
                if rest >= 0:
                    memo[pos] = max(memo[pos], rest + 1)
        return memo[pos]

    return go(0) >= 2


@lru_cache(maxsize=16384)
def _common_segmentation(low):
    """Segmentation into common words: >= 3 parts of
    length >= 3 (sun|report|club) or 2 parts of length
    >= 4 (ticket|club).  Two short fragments (gut|urn)
    do not carry a compound reading."""
    n = len(low)
    # Two parts: one long common part carries the
    # compound reading (ticket|dog); two short
    # fragments (gut|urn) do not.
    if any(_common_word(low[:i])
           and _common_word(low[i:])
           and max(i, n - i) >= 5
           for i in range(3, n - 2)):
        return True
    # Three or more parts with one long part
    # (sun|report|club); three short fragments
    # (dog|gut|urn) do not.
    memo = {n: {(0, 0)}}

    def go(pos):
        if pos in memo:
            return memo[pos]
        out = set()
        memo[pos] = out
        for end in range(pos + 3, n + 1):
            if _common_word(low[pos:end]):
                for parts, longest in go(end):
                    out.add((parts + 1,
                             max(longest, end - pos)))
        return out

    return any(parts >= 3 and longest >= 5
               for parts, longest in go(0))


def _double_head_stacked(low):
    """Double-head stacked form (r30 B-STACK-R29): an
    attested prefix (or none) over two one-letter heads
    over an attested / head-form / compound remainder
    (eepaperclub, etebook, extshirt, mudeereader, tebus).
    A single head over an attested remainder is legal
    (uturn, eticket, ereader) and is not double-headed;
    the whole word attested is lexicalized.  The basic-
    segmentation exemption does not apply: an attested
    segment containing the stacked inner form (mudee in
    mudeereader) lends no evidence, so the check is
    recursive over the inner segment by construction."""
    if _attested_word(low) or _common_word(low):
        # Lexicalized full word (quinn, tyson are common
        # names, not stacked heads over a remainder).
        return False
    # A segmentation into common words (ticket|club,
    # home|ticket|club, note|book|club) is a descriptive
    # compound even when a part internally contains two
    # head letters; the stacked family has no common
    # segmentation (mudee|reader, ee|paper|club).
    if _common_segmentation(low):
        return False
    # Mineral/chemical suffix class (utsite): judged by
    # stem evidence, like the stacked gate exemption.
    for suffix in ("ite", "ide", "ine", "ium", "ate",
                   "ose", "ase", "ol", "one", "ene",
                   "yne"):
        if low.endswith(suffix) and len(low) \
                - len(suffix) >= 3 and (
                _stem_evidence(low[:-len(suffix)])
                or _syllable_parse(low[:-len(suffix)])
                and _quad_misses(
                    low[:-len(suffix)])[1] == 0):
            return False
    n = len(low)
    for i in range(n - 2):
        if low[i] not in "exzqgvtuy" \
                or low[i + 1] not in "exzqgvtuy":
            continue
        prefix = low[:i]
        if prefix and not (len(prefix) >= 3 and (
                _attested_word(prefix)
                or len(prefix) <= 4
                and _attested_short(prefix))):
            continue
        rest = low[i + 2:]
        if len(rest) < 3:
            continue
        # Single-head reading attested (uturn = u+turn,
        # eticket = e+ticket, eticketclub = e+ticketclub
        # with attested-word parts): not a double head.
        # Fragment segmentations (epa|per|club) do not
        # carry the single-head reading.
        if not prefix and (
                _attested_word(low[i + 1:])
                or _attested_short(low[i + 1:])
                or _strict_basic_segmentation(
                    low[i + 1:])):
            continue
        if _attested_word(rest) or _attested_short(rest) \
                or _head_form(rest) \
                or _compound_parts(rest) >= 2 \
                or _basic_segmentation(rest):
            return True
    return False


@lru_cache(maxsize=16384)
def _alpha_value_shaped(tok, _depth=0):
    """True when a pure-alpha token in binding position has an
    opaque value shape instead of a descriptive English word
    shape.  Shared by _bound_value and _segment_value, so
    colon/copula/filler/segment/adjacency all take the same
    value-shape decision.

    r22 recalibration: judgment is quadgram-attestation density
    (common vs attested misses, see _quad_misses) combined with
    the bigram/trigram/edge density classes.  No class passes
    unconditionally (the r21 reduplicative / x-final / loan /
    rare-initial exemptions escaped at 500/500, 6.7% and 4.1%):
    the reduplicative CVC+CVC shape passes only as an exact
    repeat, an onset+coda repeat, or a token whose whole density
    profile is word-like; x-final and len-4 tokens take the same
    density bar as every other token (common miss combined with
    edge/trigram misses is shaped at len 4-6); only the xr-
    loan onset discounts its own common-quadgram misses, other
    loan onsets already have clean quadgram profiles.
    Derived forms (-s/-es/-ies plurals, doubled-consonant -ed)
    and compounds of two descriptive parts are judged by their
    stem/parts, so onyxes, khakis, zigzagged, kiwifruits pass
    with their stems.  Residual (ruling A): word-lookalike
    strings whose quadgram profile is attested English still
    pass as descriptive ambiguity; measured residuals are
    disclosed in the r22 mapping."""
    if len(tok) < 4 or not tok.isalpha():
        return False
    if _case_shape_bad(tok):
        return True
    if _keyboard_pattern(tok):
        return True
    low = tok.lower()
    n = len(low)
    # Transform hard signal outranks attestation (r28
    # B-TRANS/B-BASE): writable/brekkily refuse even though
    # writable is attested; an attested exact-surface word
    # with no hard signal is descriptive evidence and
    # exonerates before the stacked/density gates, which
    # false-blocked override/position/tester/capable.
    if _depth == 0 and _transform_hard(low):
        return True
    if len(low) >= 5 and _attested_word(low):
        return False
    # Stacked-head gate (r27 B-STACK): a head letter over a
    # head form (xebook, xeticket, dogxebook) is shaped even
    # when density is quad-clean; the remainder of a
    # one-letter head must be a basic parse (design 1.2(b)).
    stacked = n >= 6 and low[0] in "exzqgvtuy" \
        and _head_form(low[1:], strict=True) or any(
            _attested_short(low[:i])
            and low[i] in "exzqgvtuy"
            and _head_form(low[i + 1:], strict=True)
            for i in range(3, n - 5))
    if _double_head_stacked(low):
        return True
    if stacked and not _basic_segmentation(low) \
            and not any(
                low.endswith(suffix)
                and len(low) - len(suffix) >= 3
                and (_stem_evidence(low[:-len(suffix)])
                     or _syllable_parse(low[:-len(suffix)])
                     and _quad_misses(
                         low[:-len(suffix)])[1] == 0)
                for suffix in ("ite", "ide", "ine", "ium",
                               "ate", "ose", "ase", "ol",
                               "one", "ene", "yne",
                               "ed", "ing", "s", "es")):
        return True
    if _word_skeleton_bad(tok) \
            and not _v25_rescue(low):
        return True
    framed = "^" + low + "$"
    bigrams = [framed[i:i + 2] for i in range(len(framed) - 1)]
    trigrams = [framed[i:i + 3] for i in range(len(framed) - 2)]
    bg_miss = sum(1 for g in bigrams if not _COMMON_BIGRAM(g))
    tg_miss = sum(1 for g in trigrams if not _COMMON_TRIGRAM(g))
    edge_miss = ((not _INITIAL_TRIGRAM(low[:3]))
                 + (not _FINAL_TRIGRAM(low[-3:])))
    common_miss, attested_miss = _quad_misses(low)
    first_vowel = next(
        (i for i, c in enumerate(low)
         if c in _VOWELS or (c == "y" and i > 0)), n)
    onset = low[:first_vowel]
    if onset in ("xr", "tz", "ts", "cz", "fj", "kh",
                 "xy") or onset == "x":
        # Discount common-quadgram misses attributable to the
        # loanword onset itself (xr- in xray, tz- in tzarina,
        # xy- in xylem): the onset is a semantic class, so its
        # own quadgrams are not evidence of an opaque value.
        # Attested misses are never discounted.
        quad_framed = "^^^" + low + "$"
        for i in range(len(quad_framed) - 3):
            gram = quad_framed[i:i + 4]
            if onset[:2] in gram:
                index = 0
                for ch in gram:
                    index = index * 28 + _NGRAM_ALPHABET.index(ch)
                tier = (_QUAD_TIER[index >> 2]
                        >> ((index & 3) * 2)) & 3
                if tier < 2:
                    common_miss -= 1
    # Loan-onset gate (r24): psh/schm/schw onset + a remainder
    # that is not itself a descriptive form (pshatt, schmofu,
    # schmasa) is shaped; attested loan forms carry a
    # descriptive remainder (schm+ooze, schm+altz) or a short
    # diphthong/vowel remainder (pshaw, schwa, schmo).  The
    # loan discount never overrides this evidence.
    for loan in ("psh", "schm", "schw"):
        if low.startswith(loan) and n - len(loan) >= 3:
            rest = low[len(loan):]
            descriptive_rest = (
                (not _alpha_value_shaped(rest, _depth + 1)
                 and (_attested_short(rest)
                      or "tz" in rest)
                 and rest[-1] != rest[-2]
                 and rest != rest[::-1])
                if len(rest) <= 4 else
                (_quad_misses(rest) == (0, 0)
                 and not _alpha_value_shaped(
                     rest, _depth + 1)))
            if not descriptive_rest:
                return True
            if attested_miss <= 1 and common_miss <= 2:
                return False
    # Final -i after a consonant cluster that is not a digraph
    # onset (hoolsi) is not an English word ending; sushi/muesli
    # class digraph and single-onset endings (khaki, yogi) pass
    # by the density profile below.
    if (n >= 5 and low[-1] == "i" and not _FINAL_TRIGRAM(low[-3:])
            and low[-2] not in _VOWELS and low[-3] not in _VOWELS
            and low[-3:-1] not in ("sh", "ch", "th", "ph")):
        return True
    if n == 4:
        # r23: no shape carve-outs.  Doubled-final and
        # vowel/y-final len-4 tokens escaped at 47% / 13%
        # under the r22 density bar because their sublexical
        # profile is clean; whole-token attestation is the
        # judgment for short tokens (see _attested_short).
        # Attested doubled-final tokens additionally need a
        # clean density profile, or the rare-trigram profile
        # of a lexicalized loan/British form (faff), so
        # obscure attested strings (sahh, viss) stay shaped.
        # Unattested tokens pass only as clean-profile
        # descriptive forms that are neither doubled-final
        # nor vowel-final (blog, naan class); plural stems
        # are rescued below (yeps -> yep).
        if _attested_short(low):
            if low[-1] == low[-2] and not (
                    (common_miss == 0 and bg_miss == 0
                     and tg_miss <= 1 and edge_miss <= 1)
                    or (common_miss <= 2 and tg_miss >= 1
                        and edge_miss >= 1)):
                return True
            return False
        if low[-1] == low[-2] or low[-1] in _VOWELS \
                or low[-1] == "y":
            return True
        if attested_miss == 0 and bg_miss == 0 \
                and common_miss <= 1:
            return False
        shaped = True
        cluster_parts = None
    else:
        shaped = False
        cluster_parts = (_cluster_syllables(low)
                         if n <= 24 else None)
        if cluster_parts and not _cluster_attested(
                cluster_parts):
            shaped = True
    # Exact-repeat gate: a repeated obstruent-coda syllable
    # (supsup, recrec, cesces) is an opaque value; sonorant-
    # coda reduplication (murmur, tartar, berber) and the
    # lexicalized repeats below are the descriptive class.
    if n == 6 and low[:3] == low[3:]:
        if low[2] in "rlmn" and attested_miss == 0:
            return False
        if not (_attested_short(low[:3])
                and attested_miss == 0 and bg_miss == 0
                and tg_miss >= 2):
            return True
        return False
    # Repeat gate (cetcetcet, liflifliflif, cescescesces):
    # same syllable repeated >=3 times, any count, optional
    # 1-2 consonant coda (r25: triple-only cap let quadruple
    # and triple+coda escape).  Compound/stem rescues do not
    # launder a repeat (laundered flag below).
    repeat_shaped = False
    for unit_len in (3, 4):
        if n < unit_len * 3:
            continue
        unit = low[:unit_len]
        repeats = 0
        while low[repeats * unit_len:
                  (repeats + 1) * unit_len] == unit:
            repeats += 1
        rest = low[repeats * unit_len:]
        if repeats >= 3 and len(rest) <= 2 and all(
                c not in _VOWELS for c in rest):
            repeat_shaped = True
            shaped = True
            break
    # Reduplicative CVC+CVC gate: no unconditional pass.
    if (n == 6 and low[0] == low[3]
            and low[1] in _VOWELS and low[4] in _VOWELS
            and low[2] not in _VOWELS and low[5] not in _VOWELS):
        if not (low[:3] == low[3:] or low[2] == low[5]
                or (common_miss == 0 and bg_miss == 0
                    and tg_miss == 0 and edge_miss == 0)):
            shaped = True
    if attested_miss >= 2 or common_miss >= 3:
        shaped = True
    if attested_miss == 1 and (bg_miss >= 1 or tg_miss >= 2
                               or edge_miss >= 2
                               or low.endswith("x")
                               or (n == 4 and (tg_miss >= 1
                                               or edge_miss >= 1))):
        shaped = True
    if common_miss == 2 and attested_miss >= 1:
        shaped = True
    if attested_miss == 1 and edge_miss >= 1:
        shaped = True
    if common_miss >= 2 and edge_miss >= 1 and 5 <= n <= 8:
        shaped = True
    if (n == 5 and common_miss >= 1 and tg_miss >= 1
            and any(c in _VOWELS for c in low)):
        shaped = True
    if (5 <= n <= 6 and common_miss >= 1 and edge_miss >= 1
            and any(c in _VOWELS for c in low)):
        shaped = True
    laundered = repeat_shaped
    if not repeat_shaped and _depth == 0 and not (
            _compound_parts(low) >= 2
            and _basic_segmentation(low)):
        # Shaped-stem suffix gate (r26 B4): a closed suffix
        # on a shaped stem with no stem evidence and no
        # complete descriptive parse is shaped even when
        # whole-token density passes (vizirrity).  A
        # complete attested compound segmentation
        # (cloud|forest|stone) outranks the suffix parse
        # (r30 B-BASE-R29).
        for suffix in _SUFFIXES:
            if len(suffix) < 2 or not low.endswith(suffix) \
                    or n - len(suffix) < 3:
                continue
            stem = low[:-len(suffix)]
            # Transform-shaped stem (r27 B-TRANS): doubled-
            # final / consonant+i / short e-drop stem before
            # an out-of-class suffix is shaped even when
            # whole-token density is quad-clean (tennity,
            # hopply, brekkiness, ridable), unless the stem
            # carries attested-tier evidence itself (full,
            # stiff, happi, beauti).  Short e-drop stems
            # (rid+e, cap+e, lov+e) follow the design 1.1
            # e-drop-only--ing/-ed reading already disclosed
            # for lovable.
            if suffix not in ("ed", "ing", "er", "est") \
                    and len(stem) >= 3 \
                    and stem[-1] == stem[-2] \
                    and stem[-1] not in _VOWELS \
                    and not (_attested_short(stem)
                             or _part_evidence(stem)
                             and _quad_misses(stem) == (0, 0)
                             and not _attested_short(
                                 stem[:-1])):
                return True
            if suffix not in ("ies", "ied") \
                    and not low.endswith("ily") \
                    and len(stem) >= 4 and stem[-1] == "i" \
                    and stem[-2] not in _VOWELS \
                    and not (_part_evidence(stem)
                             and _quad_misses(stem) == (0, 0)
                             and _basic_parse(stem)):
                return True
            if suffix in ("able", "ible", "ity", "ful",
                          "hood", "ic") \
                    and 3 <= len(stem) <= 4 \
                    and stem[-1] not in _VOWELS \
                    and stem[-2] in _VOWELS \
                    and stem[-3] not in _VOWELS \
                    and _attested_short(stem + "e"):
                return True
            if len(suffix) < 3:
                continue
            if _stem_evidence(stem) or _part_evidence(stem):
                break
            # Out-of-class transform borrowing (aub+e+able)
            # or a shaped stem (vizirr+ity, gyb+able with
            # attested-tier miss) with no complete parse.
            borrowed = (
                suffix not in ("ing", "ed")
                and _stem_evidence(stem + "e")) or (
                suffix not in ("ed", "ing", "er", "est")
                and len(stem) >= 2 and stem[-1] == stem[-2]
                and _stem_evidence(stem[:-1]))
            if _alpha_value_shaped(stem, _depth + 1) \
                    or len(stem) >= 4 and len(suffix) >= 3 \
                    and suffix not in ("ite", "ine", "ide",
                                       "ium", "ate", "ose") \
                    and _quad_misses(stem)[1] >= 1 or (
                    borrowed or len(stem) <= 3
                    and _quad_misses(stem)[1] >= 1) \
                    and not _descriptive_parse(low):
                return True
            break
    if shaped and not repeat_shaped and not cluster_parts \
            and _v25_rescue(low):
        return False
    if _depth == 0 and 7 <= n <= 24:
        # Compound laundering (r24/r25): a descriptive part
        # glued to a standalone-shaped part (note+cabb,
        # sahh+page, cat+racc, note+racc+s plural tail,
        # legit+opaque+legit) has a clean whole-token density
        # profile, so density alone passes it.  Parts are
        # judged by the same shaped predicate as standalone
        # tokens at every split: any descriptive wrapping
        # (short len-3 prefix, suffix, both sides, plural
        # tail) around a shaped part is shaped.
        def _descriptive(part, suffix=False):
            if suffix and len(part) >= 5 and not \
                    _INITIAL_TRIGRAM(part[:3]):
                return False
            if suffix and part[0] in _VOWELS:
                # Vowel-initial suffix split is a syllable
                # boundary (kiwifr+uit, homep+age,
                # secr+etary), not a compound part.
                return False
            if len(part) >= 5 and not _FINAL_TRIGRAM(part[-3:]):
                # Word-boundary ending; a clean-quad prefix
                # of a longer word (secre-, kiwif-, homep-)
                # is a syllable split, not a compound part.
                return False
            if len(part) <= 4:
                return (_attested_short(part)
                        and not _alpha_value_shaped(
                            part, _depth + 1))
            return (_quad_misses(part) == (0, 0)
                    and not _alpha_value_shaped(
                        part, _depth + 1))
        def _opaque_part(part, strong=False):
            if len(part) == 8 and part[:4] == part[4:]:
                part = part[:4]
            if not 4 <= len(part) <= 6 \
                    or part[0] in _VOWELS \
                    or part[1] not in _VOWELS | {"y"}:
                # Opaque parts are CVC-shaped (racc, sahh);
                # consonant-cluster-initial splits are
                # syllable boundaries inside descriptive
                # words (coo+kbook, bra+cket, heal+thcheck).
                # Opaque compound parts start with a
                # consonant onset; vowel-initial splits are
                # syllable boundaries inside descriptive
                # words (kiw+ifruit, token+izer, hom+epage).
                return False
            if not _alpha_value_shaped(part, _depth + 1):
                return False
            common, attested = _quad_misses(part)
            if strong:
                # Opaque-prefix splits inside descriptive
                # words (xyli+tol, chla+midia) carry only
                # weak density evidence; a laundered opaque
                # prefix is doubled-final or attested-miss
                # heavy (racc+cat).
                return (part[-1] == part[-2]
                        or attested >= 2)
            return part[-1] == part[-2] or attested >= 1
        bases = [low]
        if low.endswith("es") and n > 5:
            bases.append(low[:-2])
        if low.endswith("s") and n > 4:
            bases.append(low[:-1])
        for base in bases:
            m = len(base)
            if any(_descriptive(base[:i])
                   and _descriptive(base[i:], suffix=True)
                   for i in range(3, m - 2)):
                # Descriptive compound (kiwi+fruits): a
                # syllable-boundary split elsewhere does
                # not launder it.
                continue
            for i in range(3, m - 2):
                first, second = base[:i], base[i:]
                if (_descriptive(first)
                        and _opaque_part(second)
                        and (len(first) >= 4
                             or (len(second) == 4
                                 and second[-1]
                                 == second[-2]))) \
                        or (_descriptive(second, suffix=True)
                            and _opaque_part(first, strong=True)
                        and (len(second) >= 4
                             or len(first) == 4)) \
                        or (_opaque_part(first)
                            and _opaque_part(second)):
                    shaped = True
                    laundered = True
                    break
                # legit + opaque + legit
                for j in range(i + 4, m - 2):
                    if _descriptive(first) \
                            and _opaque_part(base[i:j]) \
                            and _descriptive(base[j:], suffix=True):
                        shaped = True
                        laundered = True
                        break
                if laundered:
                    break
            if laundered:
                break
    if not shaped:
        return False
    if _depth > 1:
        return True
    # Derived forms judged by stem: plural -s/-es/-ies and
    # doubled-consonant -ed (onyxes, khakis, zigzagged, kiwis).
    stems = []
    if low.endswith("ies") and n > 4:
        stems.append(low[:-3] + "y")
    if low.endswith("es") and n > 4:
        stems.append(low[:-2])
    if low.endswith("s") and n >= 4:
        stems.append(low[:-1])
    if low.endswith("ed") and n > 5 and low[-3] == low[-4]:
        stems.append(low[:-3])
    if not laundered and attested_miss <= 1 and any(
            not _alpha_value_shaped(stem, _depth + 1)
            and (_attested_word(stem)
                 or _attested_short(stem)
                 or _common_word(stem)
                 or len(stem) <= 3
                 or _compound_parts(stem) >= 2)
            for stem in stems if len(stem) >= 3):
        # Plural/stem rescue never launders a compound or
        # repeat shape (noteraccs, cescescesces, r25), and
        # the stem must carry attested-tier evidence: a
        # merely parseable stem (vebelitae, rulimefoe)
        # does not rescue its plural (r30 B-TRANS-R29).
        return False
    # Exact-repeat reduplication (tomtom, dumdum, pompom):
    # the repeated syllable must be an attested short token
    # and the whole token must carry the trigram rarity of a
    # lexicalized repeat; a clean-profile repeat of an
    # abbreviation syllable (supsup, recrec, cesces) is an
    # opaque value, not a reduplicative word.  Murmur /
    # tartar / berber / couscous pass by density above and
    # never reach this rescue.
    if (n == 6 and low[:3] == low[3:]
            and _attested_short(low[:3])
            and attested_miss == 0 and bg_miss == 0
            and tg_miss >= 2):
        return False
    # Mineral/chemical suffix class (quartzite, magnetite,
    # calcite): descriptive stem + -ite/-ine/-ane/-ene is a
    # derived descriptive form judged by its stem, like the
    # plural stems above (r24 quartzite false block).
    for suffix in ("ite", "ine", "ane", "ene", "ical", "ic"):
        if low.endswith(suffix) and n - len(suffix) >= 4:
            stem = low[:-len(suffix)]
            stem_common, stem_attested = _quad_misses(stem)
            if suffix in ("ic", "ical") and (
                    len(stem) < 5
                    or _alpha_value_shaped(stem, _depth + 1)
                    or stem_attested or stem_common > 1):
                continue
            if stem_attested == 0 and stem_common <= 3:
                # Chemical stem class (chalcopyr- in
                # chalcopyrite): attested quadgram profile
                # with common misses from the stem junction;
                # an unattested-profile stem (sahh-ite)
                # stays shaped.
                return False
    # Compounds of two descriptive parts (kiwifruit, homepage):
    # judged as a whole token first - junction quadgrams and
    # trigrams count, so an attested-miss or high-common-miss
    # whole token is never rescued by clean parts.  Short
    # parts must be attested tokens; longer parts must have
    # a clean quadgram profile.  A vowel + cluster-onset
    # junction is a syllable boundary, not a compound
    # boundary (shrefle, prispla, trischwa), unless both
    # parts are full words (kiwi + fruit).
    if not cluster_parts and not laundered:
        for i in range(3, n - 2):
            if min(i, n - i) == 3 and n < 7:
                continue
            first, second = low[:i], low[i:]
            if (low[i - 1] in _VOWELS
                    and second[:2] in _ALPHA_ONSETS_2
                    and not (len(first) >= 4
                             and len(second) >= 5)):
                continue
            def _part_ok(part):
                if _word_skeleton_bad(part):
                    return False
                if len(part) <= 4:
                    return (_attested_short(part)
                            and not _alpha_value_shaped(
                                part, _depth + 1))
                return (_quad_misses(part) == (0, 0)
                        and not _alpha_value_shaped(
                            part, _depth + 1))
            if not (_part_ok(first) and _part_ok(second)):
                continue
            # Junction discount: quadgram misses attributable
            # to the compound junction itself (kiwi+fruit)
            # do not count against the whole token; every
            # other gram is judged as a whole token.
            quad_framed = "^^^" + low + "$"
            j_common = j_attested = 0
            for k in range(i, i + 3):
                gram = quad_framed[k:k + 4]
                index = 0
                for ch in gram:
                    index = index * 28 + _NGRAM_ALPHABET.index(ch)
                tier = (_QUAD_TIER[index >> 2]
                        >> ((index & 3) * 2)) & 3
                if tier < 2:
                    j_common += 1
                if tier < 1:
                    j_attested += 1
            if attested_miss - j_attested <= 0 \
                    and common_miss - j_common <= 3:
                return False
    # Design v2.5 total segmentation: a complete descriptive
    # parse (attested/function/derived parts, one-letter-head
    # nodes with basic remainder) is positive evidence and
    # outranks the density profile; laundered compound and
    # repeat shapes never take this rescue, unless the
    # whole token also segments into attested parts at
    # both evidence tiers (sun|report|club, r30
    # B-BASE-R29): the opaque split is then a syllable
    # boundary inside a true compound, and the laundered
    # family (notecabb, sahhpage) has no such segmentation.
    if not repeat_shaped and not cluster_parts and (
            not laundered
            or _compound_parts(low) >= 3
            and _basic_segmentation(low)) \
            and _v25_rescue(low):
        return False
    return True


@lru_cache(maxsize=16384)
def _symbol_segmented_shaped(tok):
    """Symbol-segmented strong form (Xk9#mQ2$vL8p class):
    short alnum segments joined by symbols, judged jointly
    across all segment shapes (r25: generated and
    lowerdigit forms escaped the mixed-segment count).
    A segment is opaque when it mixes digits with a short
    or shaped alpha part (xk9, mq2, abcd1234); a segment
    whose alpha part is a clean descriptive word
    (manager123, window, 2024) is descriptive.  Shaped
    when an opaque segment joins any other segment, or
    when >=3 non-descriptive segments carry digits.
    Descriptive hyphenated phrases (secret-window-2024,
    report-2024-final) pass."""
    if _symbol_context_shaped(tok):
        return True
    parts = [seg for seg in re.split(r"[^A-Za-z0-9]+", tok) if seg]
    if len(parts) < 2:
        return False
    joined = "".join(parts)
    if len(joined) < 6:
        return False
    digits = sum(c.isdigit() for c in joined)
    if not digits:
        return False
    def _descriptive_seg(seg):
        alpha = "".join(c for c in seg if c.isalpha())
        if seg.isdigit():
            return True
        if not alpha:
            return False
        if len(alpha) >= 4 and not _alpha_value_shaped(alpha) \
                and _quad_misses(alpha.lower())[1] == 0:
            return True
        return (len(alpha) <= 4
                and _attested_short(alpha.lower())
                and not any(c.isdigit() for c in seg))
    def _opaque_seg(seg):
        alpha = "".join(c for c in seg if c.isalpha())
        seg_digits = sum(c.isdigit() for c in seg)
        if not alpha or not seg_digits:
            return False
        if len(alpha) <= 4:
            return not _attested_short(alpha.lower())
        return (_alpha_value_shaped(alpha)
                and _quad_misses(alpha.lower())[1] >= 1)
    opaque = sum(1 for seg in parts if _opaque_seg(seg))
    mixed = sum(1 for seg in parts
                if any(c.isdigit() for c in seg)
                and any(c.isalpha() for c in seg))
    case_mix = (any(c.isupper() for c in joined)
                and any(c.islower() for c in joined))
    descriptive_present = any(
        _descriptive_seg(seg)
        and len([c for c in seg if c.isalpha()]) >= 4
        for seg in parts)
    if opaque and descriptive_present and opaque < 2:
        # Descriptive phrase with one short digit segment
        # (window-2o2a leet-folded year) is not a strong
        # form; laundering needs a second opaque segment.
        return False
    if opaque and (mixed >= 2 or case_mix or digits >= 2
                   or len(parts) >= 3 or len(joined) >= 7):
        return True
    if len(parts) >= 3 and not any(
            _descriptive_seg(seg) for seg in parts) \
            and _entropy(joined) >= 2.8:
        return True
    return False

@lru_cache(maxsize=16384)
def _descriptive_ref_release(tok):
    """Descriptive-ref release (design 3.5, r26 B3): every
    alpha segment carries positive evidence, a date-grammar
    segment is present, and no standalone shaped segment
    exists (window-2024, report-2024-final)."""
    parts = [s for s in re.split(r"[^A-Za-z0-9]+", tok) if s]
    if len(parts) < 2:
        return False
    date = False
    alpha_seen = False
    for seg in parts:
        if seg.isdigit():
            if re.fullmatch(r"(19|20)\d\d", seg):
                date = True
            elif len(seg) == 4 and len(set(seg)) > 1 \
                    and seg[:2] not in ("18", "21"):
                # Plain 4-digit id (dashboard-1234,
                # window-1234) releases in every binding
                # form, not only hyphenated (r28
                # B-DESCREF); repeated-digit (9999) and
                # out-of-domain century years (1899, 2100)
                # do not release.
                date = True
            elif len(seg) > 2:
                return False
            continue
        if any(c.isdigit() for c in seg):
            # Leet-folded year (window-2o24, window-l999)
            # is a shaped segment, never a date release
            # (r28 B-DESCREF).
            return False
        alpha_seen = True
        low = seg.lower()
        if _alpha_value_shaped(low):
            return False
        # Alpha positive evidence must be an attested-tier
        # word part (r27 B-DESCREF): a reduplicative repeat
        # (gigi, baba) is not positive evidence, and quad
        # cleanliness alone (dede) does not release.
        if len(low) % 2 == 0 \
                and low[:len(low) // 2] * 2 == low:
            return False
        if not (_part_evidence(low)
                or len(low) >= 5 and _basic_parse(low)):
            return False
        if len(low) < 5 and not _attested_short(low):
            return False
    return date and alpha_seen


@lru_cache(maxsize=16384)
def _bound_value(tok):
    """Value shape in prose binding position (copula/colon/dash/
    adjacency after a subject): digit-bearing, or a long
    vowel-poor alpha string, or a sequential placeholder.
    Plain descriptive words (banana, required, window) are not
    value-shaped and pass under plan A."""
    tok = tok.strip(".,;:!?\"'()[]{}<>")
    if len(tok) < 2:
        return False
    if len(tok) > 64 and sum(c.isdigit() for c in tok) \
            > len(tok) // 2:
        return True  # digit-heavy prescreen (r27 B-PERF)
    if _descriptive_ref_release(tok):
        return False
    if _symbol_context_shaped(tok):
        return True
    if _symbol_segmented_shaped(tok):
        return True
    if tok.isdigit():
        return len(tok) >= 2
    if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
        return len(tok) >= 4
    if _sequential_alpha(tok):
        return True
    # Alpha tokens take the single _alpha_value_shaped
    # judgment; a separate vowel-ratio rule here blocked
    # descriptive vowel-poor words (schmaltz, r25 B4).
    return _alpha_value_shaped(tok)


@lru_cache(maxsize=16384)
def _segment_value(seg, weak=False):
    """Value shape as an identifier segment after a subject
    segment: secret-12345678 / token-abc123 / prod-secret-
    abcdefgh bind; secret-window / password-manager123 /
    token-report-2024 are descriptive and pass. Weak subjects
    (key/auth/session) need a longer value segment."""
    if seg.isdigit():
        return len(seg) >= (6 if weak else 4)
    if _sequential_alpha(seg):
        return not weak
    digits = sum(c.isdigit() for c in seg)
    if digits and any(c.isalpha() for c in seg):
        # Digit keyboard walks (1qaz2wsx) take the same
        # geometry judgment as colon/copula forms; the digit
        # row is part of the keyboard grid (r21 B1).
        if _keyboard_pattern(seg) or _digit_keyboard_walk(seg):
            return True
        if weak:
            return len(seg) >= 8 and digits / len(seg) > 0.3
        return len(seg) >= 6 and digits / len(seg) > 0.3
    if re.fullmatch(r"[0-9a-fA-F]{8,}", seg) and digits:
        return True
    if not seg.isalpha():
        return False
    return _alpha_value_shaped(seg)


def _placeholder(value):
    """Redacted/placeholder slot, no credential material:
    password=<redacted>, password=********, token=[hidden]."""
    value = value.strip(".,;:!?\"'")
    return bool(re.fullmatch(r"[<\[{].*[>\]}]", value)
                or re.fullmatch(r"[*xX•·._-]+", value))


def _merge_compound_segments(segments):
    merged = []
    lowers = {}
    i = 0
    while i < len(segments):
        if i + 1 < len(segments):
            pair = tuple(
                lowers.setdefault(seg, seg.lower())
                for seg in segments[i:i + 2])
            if pair in _COMPOUND_SUBJECTS:
                merged.append(_COMPOUND_SUBJECTS[pair])
                i += 2
                continue
        merged.append(segments[i])
        i += 1
    return merged


def _raw_segments(variant):
    """Case-preserving segments of an identifier/ref: split on
    separators only, so a mixed-case value token stays whole
    (bGV0bWVpbjE, CkaCqn) instead of being shredded into
    camelCase word parts before the value-shape judgment."""
    return [seg for seg in re.split(r"[^A-Za-z0-9]+", str(variant))
            if seg]


@lru_cache(maxsize=512)
def _segment_binding_hit(variant):
    """Identifier-form binding: subject segment followed by a
    value-shaped segment (optionally through one filler), glued
    subject+digits, or a strong subject glued to a value-shaped
    remainder. Descriptive segments after a subject pass.  Both
    segment views are judged by the same value-shape rules: the
    normalized view (camelCase split, lowercased) finds subject
    words inside identifiers, the raw view keeps mixed-case
    value tokens intact for the shape judgment."""
    # Glued-subject prescreen (r30 B-PERF-R29): only
    # subjects occurring in the variant can glue inside
    # a segment; scanning every subject over every long
    # segment was the foldheavy cost.
    variant_low = variant.lower()
    glued_subjects = [subject for subject in _STRONG_SUBJECTS
                      if subject in variant_low]
    for segments in (
            _merge_compound_segments(_segments(variant)),
            _merge_compound_segments(_raw_segments(variant))):
        lower_cache = {}
        for i, seg in enumerate(segments):
            low = lower_cache.setdefault(seg, seg.lower())
            if low[:1] in "ts" and low.startswith(
                    _BENIGN_COMPOUNDS):
                continue
            strong = low in _STRONG_SUBJECTS or low == "authkey"
            weak = low in _WEAK_SUBJECTS
            if strong or weak:
                nxt = segments[i + 1] if i + 1 < len(segments) else None
                if nxt is not None and nxt.lower() in _FILLER \
                        and i + 2 < len(segments):
                    nxt = segments[i + 2]
                if nxt is not None:
                    if low in ("pin", "otp") and nxt.isdigit() \
                            and len(nxt) >= 4:
                        return True
                    # Descriptive-ref joint (window-2024,
                    # 2024-window, report-2024-final) passes
                    # as a whole in either position order;
                    # a non-year numeric tail after a
                    # descriptive segment (window-9999,
                    # window-123) or a reduplicative alpha
                    # segment before a year (gigi-2024) binds
                    # (r27 B-DESCREF).
                    start = i + 1
                    if segments[start].lower() in (
                            "is", "equals", "was") \
                            or segments[start].lower() \
                            in _FILLER:
                        start += 1
                    joint_ref = "-".join(
                        segments[start:start + 3])
                    if _descriptive_ref_release(joint_ref):
                        continue
                    # Descriptive-ref grammar is position-
                    # and length-independent (r30
                    # B-DESCREF-R29): after a subject, a
                    # joint ref carrying a digit-bearing
                    # segment beside an alpha segment binds
                    # unless the release above fired.  The
                    # only releasing digit segment is a
                    # literal year / plain 4-digit id with
                    # alpha positive evidence, in any
                    # position; leet-folded years (2o24,
                    # zo24, 2o2a) in any position, digit
                    # tails of any length (1-2 digit and
                    # 8+ digit alike), and shaped alpha
                    # stems with an id (gigi-1234) do not
                    # release.  No length enumeration.
                    joint_segs = []
                    for seg in segments[start:start + 3]:
                        if joint_segs and seg.lower() in (
                                "is", "equals", "was") \
                                or joint_segs and \
                                seg.lower() in _FILLER:
                            # Prose after the ref
                            # (playbook2 is healthy, count
                            # is 42) is not part of it.
                            break
                        joint_segs.append(seg)
                    if len(joint_segs) >= 2 and any(
                            not seg.isalpha()
                            for seg in joint_segs) and any(
                            seg.isalpha()
                            for seg in joint_segs):
                        return True
                    # Long repeat-segment chain after a
                    # subject (password-baba#baba#...):
                    # first repeat segment decides.
                    if len(segments) - start >= 3 and any(
                            seg.isalpha()
                            and len(seg) >= 4
                            and len(seg) % 2 == 0
                            and seg.lower()[
                                :len(seg) // 2] * 2
                            == seg.lower()
                            for seg in
                            segments[start:start + 3]):
                        return True
                    tail = segments[start + 1] \
                        if start + 1 < len(segments) else None
                    if tail is not None and tail.isdigit() \
                            and len(tail) >= 3 \
                            and not re.fullmatch(
                                r"(19|20)\d\d", tail) \
                            and (len(tail) in (3, 5)
                                 or len(tail) in (6, 7)
                                 or len(tail) == 4
                                 and (len(set(tail)) == 1
                                      or tail[:2] in (
                                          "18", "21"))):
                        # Placeholder numeric tail (9999,
                        # 12345, 123, 123456) and
                        # out-of-domain century year (1899,
                        # 2100) bind (r28 B-DESCREF); a plain
                        # 4-digit id (dashboard-1234) is
                        # descriptive.
                        return True
                    if tail is not None \
                            and re.fullmatch(
                                r"\d+[A-Za-z]\d*|[A-Za-z]\d{3,}", tail) \
                            and segments[start].isalpha():
                        # Alnum tail after a descriptive
                        # segment (window-2099x) binds.
                        return True
                    if tail is not None and re.fullmatch(
                            r"(19|20)\d\d", tail) \
                            and segments[start].isalpha() \
                            and len(segments[start]) >= 3:
                        return True
                    if _segment_value(nxt, weak=weak):
                        return True
                    joint = "-".join(segments[i + 1:i + 5])
                    if _symbol_segmented_shaped(joint):
                        return True
                continue
            # Glued forms inside one segment: password123,
            # mysecret1234, tokenabc123. A descriptive remainder
            # (passwordmanager, secretary) does not bind.
            for subject in glued_subjects:
                idx = low.find(subject)
                if idx < 0:
                    continue
                rest = seg[idx + len(subject):]
                if rest.isdigit() and len(rest) >= (2 if idx == 0 else 4):
                    return True
                if idx == 0 and rest and _segment_value(rest):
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
    """Assignment/copula/adjacency binding in running text.
    Assignment syntax (=, =>, quoted JSON value) binds any
    non-placeholder value; colon/copula/dash/adjacency bind a
    value-shaped token. A subject next to a plain descriptive
    word passes (plan A)."""
    text = _join_compound_subjects(variant)
    # Assignment syntax: password=hunter2, token => banana,
    # {"password": "banana"}, 'api_key': 'x'.
    for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])(" + _SUBJECT_ALT + r")"
            r"[\"']?\s*(?:=|=>)\s*[\"']?(\S{2,128})", text):
        if not _placeholder(m.group(2)):
            return True
    for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])(" + _SUBJECT_ALT + r")"
            r"[\"']\s*:\s*[\"']([^\"']{2,128})[\"']", text):
        if not _placeholder(m.group(2)):
            return True
    # Copula / colon / dash / adjacency to a value-shaped token,
    # optionally through one filler word (token value abc123,
    # secret code is abc123). Weak subjects bind only pin/otp
    # digit values here; key/auth/session prose is descriptive
    # ambiguity under plan A (assignment syntax above still
    # binds them).
    for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])(" + _SUBJECT_ALT + r")"
            r"(\s*:\s*|\s+(?:is|equals|was)\s+|\s*[-—|]\s+|\s+)"
            r"(?:(value|code|string|text)"
            r"(?:\s+(?:is|equals)\s+|\s*[:=]\s*|\s+))?"
            r"[\"']?([A-Za-z0-9][A-Za-z0-9._~+/=#$%@!*-]{1,127})",
            text):
        subject = m.group(1).lower()
        value = m.group(4)
        if _placeholder(value):
            continue
        if subject in _STRONG_SUBJECTS or subject == "authkey":
            # Plain-space adjacency is the weakest binding
            # structure: a long descriptive compound with one
            # trailing digit (password playbook2) passes, while
            # explicit separators bind any value-shaped token
            # (password is hunter2). Adjacency still binds
            # short digit-bearing values (password hunter2).
            explicit = bool(m.group(3)) or bool(
                re.search(r"[:\-—|]|\b(?:is|equals|was)\b",
                          m.group(2)))
            digits = sum(c.isdigit() for c in value)
            if _bound_value(value) and (
                    explicit or digits != 1 or len(value) <= 8
                    or _vowel_ratio(value) < 0.3):
                return True
        elif subject in ("pin", "otp"):
            if value.isdigit() and len(value) >= 4:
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


def _strong_shape_hit(variant, stored_field):
    if re.search(r"[#$%@!+~^]", variant):
        for candidate in re.findall(r"\S+", variant):
            if _symbol_context_shaped(
                    candidate.strip(".,;:!?\"'()[]{}<>")):
                return True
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
    if stored_field:
        text = variant.strip()
        if re.fullmatch(r"[A-Za-z0-9]{32,}", text):
            return True  # single-segment long opaque stored ref
        compact_alnum = re.sub(r"[^A-Za-z0-9]", "", text)
        if len(compact_alnum) >= 32 \
                and _entropy(compact_alnum) >= 3.8 \
                and _vowel_ratio(compact_alnum) <= 0.28 \
                and any(c.isdigit() for c in compact_alnum):
            return True  # hyphenated random stored ref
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


def _secret_shaped_value(value, stored_field=False, _depth=0):
    """True if a string carries a strong credential shape or an
    explicitly bound credential value (plan A, see criterion
    above). Stored text fields (account_ref/provider/unit) get
    the stricter long-opaque-ref shape on top. All matching runs
    on normalized variants (NFKD, confusables, leet, bounded
    percent/entity/escape decoding), so obfuscated spellings of
    the same shape/binding do not slip past; descriptive text
    passes. Linear in input length."""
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
    for i, variant in enumerate(variants):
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
        if i % 3 == 0:
            if _strong_shape_hit(variant, stored_field):
                return True
            if _base64_binding_hit(variant, _depth):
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
    # Same matcher as write, every stored text field (B4-R7).
    for name in ("account_ref", "provider", "unit", "agent_id",
                 "source"):
        if text[name] and _secret_shaped_value(text[name],
                                               stored_field=True):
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
