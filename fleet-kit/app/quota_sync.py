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
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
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


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(
        ch for ch in decomposed
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return stripped.translate(_CONFUSABLES)


def _fold_protecting_identifiers(text, fold):
    """Fold leet digits without folding the identifier spellings
    auth0/oauth2 into autho/oauthz: exemptions must be evaluated
    on the same canonical form the matcher sees (B4-R41), and
    the aggressive fold must not manufacture a credential word
    out of a provider name. A later real credential occurrence
    (auth0-secret-...) is untouched and still rejects."""
    protected = re.sub(r"(?i)auth0", "\ue000", text)
    protected = re.sub(r"(?i)oauth2", "\ue001", protected)
    return fold(protected).replace("\ue000", "auth0").replace(
        "\ue001", "oauth2")


def _leet_fold(text):
    # Digits only fold between letters (p4ssw0rd, ap1key), so a
    # trailing digit stays a digit: pass2 / Auth0 are unaffected.
    def fold(t):
        folded = re.sub(r"(?<=[A-Za-z])[0134578](?=[A-Za-z])",
                        lambda m: _LEET_DIGITS[m.group()], t)
        return folded.translate(str.maketrans({"@": "a", "$": "s"}))
    return _fold_protecting_identifiers(text, fold)


def _leet_fold_aggressive(text):
    # Whole-token leet: p@55w0rd -> password, p455 -> pass,
    # w0rd -> word. Digits fold everywhere in this variant only;
    # the plain variant keeps digit-suffix rules meaningful.
    return _fold_protecting_identifiers(text, lambda t: t.translate(
        str.maketrans(
            {"@": "a", "$": "s", "0": "o", "1": "i", "3": "e",
             "4": "a", "5": "s", "7": "t", "8": "b", "!": "i"})))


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
    strategies = [None, "short-hex", "x-decimal",
                   "bounded-decimal"]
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
    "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"
    "AAAAAAAAAAAAAAAAAAA=")
# Attested word-initial / word-final trigram classes (trigrams
# that begin / end some English word of length >= 4).
_INITIAL_TRIGRAM = _class_bits(
    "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"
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

_KB_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
_KB_POS = {ch: (r, c) for r, row in enumerate(_KB_ROWS)
           for c, ch in enumerate(row)}
_ALPHA_ONSETS_2 = frozenset("""
bl br cl cr dr fl fr gl gr pl pr tr tw dw qu
th sh ch ph wh gh kn gn wr ps pt pn mn rh ts tz
sw sk sl sm sn sp st sc sq sv fj cz kh zh
""".split())
_ALPHA_ONSETS_3 = frozenset(
    "str spr scr spl squ thr shr sch sph chr phr phl".split())
# Loanword onset class: attested English onsets outside the
# native cluster inventory (fjord, czar, khaki, schwa, tsar).
_LOAN_ONSETS = frozenset(
    "fj cz kh zh ts tz ps pn gn kn wr mn rh sch phl sph chr phr "
    "thr shr squ schw".split())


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


def _alpha_value_shaped(tok):
    """True when a pure-alpha token in binding position has an
    opaque value shape instead of a descriptive English word
    shape (the classes above).  Shared by _bound_value and
    _segment_value, so colon/copula/filler/segment/adjacency all
    take the same value-shape decision.

    r21 recalibration (B2/B3): the skeleton/ngram judgment now
    applies at len 4 too, and the edge-attestation class is no
    longer a sole blocker for the attested word classes it
    misjudged - loanword onsets (fjord), y-vowel skeletons
    (glyph, nymph, cyst), x-final forms (onyx, lynx, ibex),
    rare-initial-letter words (xylophone, zephyr, jukebox,
    xerox), long words whose only miss is one word edge
    (daffodil, hydrangea, tranquil), vowel-heavy open-syllable
    forms (azalea) and reduplicative CVC forms (zigzag).
    Each exemption is a generative class with its own shape
    constraints, not a word list.  Residual (ruling A):
    word-lookalike strings (satine / gife class) still pass;
    measured residual is disclosed in the r21 mapping."""
    if len(tok) < 4 or not tok.isalpha():
        return False
    if _case_shape_bad(tok):
        return True
    if _keyboard_pattern(tok):
        return True
    low = tok.lower()
    n = len(low)
    if _word_skeleton_bad(tok):
        return True
    framed = "^" + low + "$"
    bigrams = [framed[i:i + 2] for i in range(len(framed) - 1)]
    trigrams = [framed[i:i + 3] for i in range(len(framed) - 2)]
    bg_miss = [g for g in bigrams if not _COMMON_BIGRAM(g)]
    tg_miss = [g for g in trigrams if not _COMMON_TRIGRAM(g)]
    edge_miss = ((not _INITIAL_TRIGRAM(low[:3]))
                 + (not _FINAL_TRIGRAM(low[-3:])))
    first_vowel = next(
        (i for i, c in enumerate(low)
         if c in _VOWELS or (c == "y" and i > 0)), n)
    onset = low[:first_vowel]
    loan_onset = onset in _LOAN_ONSETS
    if loan_onset:
        # Discount misses attributable to the loanword onset
        # itself (fj- in fjord, kh- in khaki, sch- in schwa).
        if not _INITIAL_TRIGRAM(low[:3]):
            edge_miss -= 1
        bg_miss = [g for g in bg_miss if onset[:2] not in g]
        tg_miss = [g for g in tg_miss if onset[:2] not in g]
        if low[-1] in _VOWELS and not _FINAL_TRIGRAM(low[-3:]):
            edge_miss -= 1
    # y-vowel skeleton class: y carries the vowel core
    # (glyph, nymph, cyst, lynx, myth, hymn, sync).
    if "y" in low[1:] and not any(
            c in _VOWELS for c in low[:low.index("y")]):
        last_vowel = max(i for i, c in enumerate(low)
                         if c in _VOWELS or (c == "y" and i > 0))
        coda = low[last_vowel + 1:]
        if ((len(coda) <= 2
             or any(d in coda for d in ("ph", "th", "ch")))
                and not bg_miss and len(tg_miss) <= 1):
            return False
    # x-final class (onyx, lynx, ibex, jinx, apex).
    if (low.endswith("x") and len(bg_miss) <= 1
            and len(tg_miss) <= 2
            and any(c in _VOWELS or c == "y" for c in low[:-1])):
        return False
    if n == 4:
        if (loan_onset or "x" in low) and not bg_miss \
                and len(tg_miss) <= 1:
            return False
        return bool(edge_miss > 0 or bg_miss or tg_miss)
    # Rare-initial-letter + y class (zephyr).
    if (low[0] in "xzjq" and "y" in low and not bg_miss
            and len(tg_miss) <= 2 and edge_miss <= 1):
        return False
    # Reduplicative CVC+CVC class (zigzag, zigzags).
    core = low[:-1] if low.endswith("s") and n == 7 else low
    if (len(core) == 6 and core[0] == core[3]
            and all(core[i] not in _VOWELS for i in (0, 2, 3, 5))
            and all(core[i] in _VOWELS for i in (1, 4))):
        return False
    # Edge-sole-blocker classes: skeleton, bigram and trigram
    # density all pass; only word-edge attestation misses.
    bg_ok = len(bg_miss) <= (2 if n <= 8 else 3)
    tg_ok = len(tg_miss) <= (1 if n <= 6 else 2)
    if edge_miss > 0 and bg_ok and tg_ok and not bg_miss:
        if n >= 8 and edge_miss == 1:
            return False
        if low[0] in "xzjq":
            return False
        vowels = sum(1 for c in low if c in _VOWELS)
        if low[0] in _VOWELS and vowels / n >= 0.55:
            return False
    if edge_miss > 0:
        return True
    if not bg_ok:
        return True
    return not tg_ok


def _bound_value(tok):
    """Value shape in prose binding position (copula/colon/dash/
    adjacency after a subject): digit-bearing, or a long
    vowel-poor alpha string, or a sequential placeholder.
    Plain descriptive words (banana, required, window) are not
    value-shaped and pass under plan A."""
    tok = tok.strip(".,;:!?\"'()[]{}<>")
    if len(tok) < 2:
        return False
    if tok.isdigit():
        return len(tok) >= 2
    if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
        return len(tok) >= 4
    if _sequential_alpha(tok):
        return True
    if len(tok) >= 8 and _vowel_ratio(tok) <= 0.15:
        return True
    return _alpha_value_shaped(tok)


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
    if len(seg) >= 10 and _vowel_ratio(seg) <= 0.15:
        return True
    return _alpha_value_shaped(seg)


def _placeholder(value):
    """Redacted/placeholder slot, no credential material:
    password=<redacted>, password=********, token=[hidden]."""
    value = value.strip(".,;:!?\"'")
    return bool(re.fullmatch(r"[<\[{].*[>\]}]", value)
                or re.fullmatch(r"[*xX•·._-]+", value))


def _merge_compound_segments(segments):
    merged = []
    i = 0
    while i < len(segments):
        pair = tuple(s.lower() for s in segments[i:i + 2])
        if len(pair) == 2 and pair in _COMPOUND_SUBJECTS:
            merged.append(_COMPOUND_SUBJECTS[pair])
            i += 2
        else:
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


def _segment_binding_hit(variant):
    """Identifier-form binding: subject segment followed by a
    value-shaped segment (optionally through one filler), glued
    subject+digits, or a strong subject glued to a value-shaped
    remainder. Descriptive segments after a subject pass.  Both
    segment views are judged by the same value-shape rules: the
    normalized view (camelCase split, lowercased) finds subject
    words inside identifiers, the raw view keeps mixed-case
    value tokens intact for the shape judgment."""
    for segments in (
            _merge_compound_segments(_segments(variant)),
            _merge_compound_segments(_raw_segments(variant))):
        for i, seg in enumerate(segments):
            low = seg.lower()
            if low.startswith(_BENIGN_COMPOUNDS):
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
                    if _segment_value(nxt, weak=weak):
                        return True
                continue
            # Glued forms inside one segment: password123,
            # mysecret1234, tokenabc123. A descriptive remainder
            # (passwordmanager, secretary) does not bind.
            for subject in _STRONG_SUBJECTS:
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
            r"[\"']?([A-Za-z0-9][A-Za-z0-9._~+/=-]{1,127})",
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
    for i, variant in enumerate(variants):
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
