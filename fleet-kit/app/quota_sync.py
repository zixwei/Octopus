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
cred and a bare key/auth segment included) or secret-shaped
values in stored text fields (the full AWS key-id prefix family,
common vendor token shapes, URL-embedded passwords, JSON-shaped
assignments, and credential words anywhere in a ref with a
digit/entropy suffix included) are rejected outright. Screening
matches on a normalized form (NFKD, format/combining characters
stripped, Cyrillic/Greek confusables and leet spellings folded),
so zero-width, fullwidth, homoglyph, and p4ssw0rd-style spellings
do not slip past; innocuous author/monkey/keyboard/Auth0/
tokenizer123 shapes still pass. A secret-shaped stored value
found on read (pre-fix/direct-DB row) is degraded and redacted,
never echoed, using the same pattern list as the write path.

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
    # Bearer + value is screened by the prose rule below, not a
    # blanket pattern: "bearer token required" is a legit note,
    # "bearer <entropy/digit value>" still rejects (B4-R33).
    re.compile(r"(?i)\bbearer[-_][A-Za-z0-9_-]{8,}"),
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
    # Degenerate userinfo: empty user and/or empty host, password
    # part non-empty (:hunter2@host, user:hunter2@, :hunter2@).
    re.compile(r"(?:^|[\s\"'(])[:=][^/@\s]{1,128}@"),
    # Empty-password userinfo (user:@host, :@host, user: @host):
    # no credential material, but the shape is a credential slot
    # and the sync contract refuses it like the filled form.
    re.compile(r"(?<![A-Za-z0-9_.-])[^/@\s:=]{1,64}:@"),
    re.compile(r"(?:^|[\s\"'(]):@"),
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])"
               r"(?:user|admin|root|login|account)\s*:\s+@\S+"),
    re.compile(r"(?<![A-Za-z0-9_.-])[^/@\s:=]{1,64}[:=][^/@\s]{1,128}@"
               r"(?=$|[\s\"')])"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
               r"\.[A-Za-z0-9_-]{4,}"),  # JWT shape
    # Credential assignments, including stringified JSON such as
    # '{"password": "hunter2"}' (optional quote/backslash around
    # the key name) hiding in an otherwise discarded field. Long
    # alternatives first; the trailing \b keeps author/passage/
    # credit/tokenizer from matching auth/pass/cred/token.
    re.compile(r"(?i)\\?[\"']?\b(?:aws[_-]?secret[_-]?access[_-]?key"
               r"|secret[_-]?access[_-]?key|api[_-]?key"
               r"|access[_-]?key|secret[_-]?key|private[_-]?key"
               r"|auth[_-]?key|master[_-]?key|signing[_-]?key"
               r"|encryption[_-]?key|session[_-]?key|passkey"
               r"|access[_-]?token|refresh[_-]?token|auth[_-]?token"
               r"|id[_-]?token|client[_-]?secret|token|secret"
               r"|password|passwd|passphrase|passcode|userpass"
               r"|loginpass|dbpass|pwd|pswd|pass|cred|creds"
               r"|cookie|credential|authorization|auth|oauth"
               r"|bearer|session(?:[_-]?id)?|pin|otp|key)"
               r"\d*\b\\?[\"']?\s*(?:[:=]|=>)"),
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
_CREDENTIAL_WORDS = {"token", "tokens", "secret", "secrets",
                     "apikey", "password", "passwd", "passphrase",
                     "passcode", "passkey", "pwd", "pass", "pswd",
                     "cred", "creds", "pw", "credential",
                     "credentials", "bearer", "session", "auth",
                     "oauth", "authorization", "cookie",
                     "privatekey", "accesskey", "secretkey",
                     "authkey", "masterkey", "signingkey",
                     "encryptionkey", "sessionkey", "key", "keys", "word",
                     "pin", "otp"}
# Long credential words also match as a substring of a segment
# (acctpassword-12345678, xpasswordx-12345678, mytoken-12345678).
# Short words (auth/key/pass/cred) are segment-only so author,
# monkey, keyboard, passage, and credit stay clean.
_CREDENTIAL_SUBSTRINGS = ("token", "secret", "password", "passwd",
                          "passphrase", "passcode", "passkey",
                          "credential", "bearer", "session",
                          "apikey", "accesskey", "privatekey",
                          "secretkey", "authkey", "masterkey", "pwd")
_BENIGN_COMPOUNDS = ("tokenizer", "secretary", "secretariat")
# Concatenated form with digits glued on: token12345678,
# mysecret1234, pwd12345678. (tokenizer123 is not matched: the
# word is not digit-adjacent. auth/key/pass/cred are absent so
# Auth0, monkey123, passage123 stay clean; their digit-suffixed
# forms are caught by the segment rule in _infix_credential.)
_GLUED_CREDENTIAL_RE = re.compile(
    r"(?:token|secret|apikey|accesskey|privatekey|secretkey"
    r"|authkey|masterkey|password|passwd|passphrase|passcode"
    r"|passkey|pwd|credential|bearer|session|cookie)\d")


# Dictionary words that merely contain a credential substring
# (passerby, credenza, donkey, encompass, credentialed...). An
# occurrence of a credential word inside one of these, anywhere in
# the segment/compact form, is exempt; an occurrence outside one
# (authorpass, monkeykey, passabcdefg) is glue, whatever the
# affix length -- the dictionary, not an affix-length bound, is
# the discriminator (B4-R25). Credential compounds themselves
# (passcode, passkey, password, authentication, masterkey) are
# deliberately absent.
_BENIGN_DICTIONARY = ("passion", "passionate", "passover",
                     "credence", "keyhole", "keypad", "keyring",
                     "passbook", "authware", "passel", "keyless",
                     "passable", "keyed", "credal", "passim",
                     "authing", "passage", "passenger", "passport",
                     "monkey", "keyboard", "keystone", "keynote",
                     "author", "authority", "authentic", "credit",
                     "tokenizer", "secretary", "secretariat", "secretion",
                     "secretive", "tokenism", "passwordless",
                     "passerby", "credenza", "keypunch", "keyway",
                     "credulous", "keychain", "credentialed",
                     "donkey", "turkey", "hockey", "whiskey",
                     "encompass", "bypass", "surpass", "trespass",
                     "impasse", "overpass", "underpass",
                     "passageway", "passer", "passing", "passive",
                     "passively", "passivate", "passivation",
                     "passionfruit", "passerine", "keyword",
                     "keyframe", "keystroke", "latchkey", "turnkey",
                     "lowkey", "whisky", "keywest", "credible",
                     "creditor", "credo", "incredulous",
                     "incredible", "accredited", "accreditation",
                     "discredit", "sacred", "tokenize",
                     "tokenized", "tokenization", "tokenless",
                     "secrete", "secretory", "secrecy", "authenticity",
                     "authorial", "authorship",
                     "passiflora", "tokenistic", "secreting",
                     "credentialism", "passacaglia",
                     "passementerie", "secrett", "tokenn", "passwordd",
                     "authh", "keyy", "passs", "credd",
                     "pinn", "otpp", "pwdd", "bearerr",
                     "sessionn", "credentiall", "apikeyy",
                     "pina", "pinafore", "pinata", "pinball", "pinboard",
                     "pinbone", "pincers", "pincushion", "pindling",
                     "pine", "pineal", "pineapple", "pinecone", "pined",
                     "pines", "pinewood", "pinfeather", "pinfish",
                     "pinfold", "ping", "pinged", "pinging", "pingpong",
                     "pinhead", "pinheaded", "pinhole", "pinion",
                     "pinioned", "pink", "pinked", "pinker", "pinkest",
                     "pinkeye", "pinkie", "pinkish", "pinkness", "pinko",
                     "pinky", "pinless", "pinlike", "pinna", "pinnae",
                     "pinnace", "pinnacle", "pinnate", "pinned", "pinning",
                     "pinniped", "pinnule", "pinny", "pinocle", "pinochle",
                     "pinole", "pinon", "pinpoint", "pinprick", "pins",
                     "pinscher", "pinsetter", "pinstripe", "pinstriped",
                     "pint", "pinta", "pintail", "pintle", "pinto",
                     "pintos", "pinup", "pinwheel", "pinworm", "piny",
                     "pinyin", "pinyon", "pinoy", "pinot", "pinotage",
                     "pinterest", "spinach", "spinal", "spindle",
                     "spindly", "spine", "spinel", "spineless", "spinner",
                     "spinning", "spinster", "spinous", "spinout",
                     "opinion", "opinions", "opinionated", "opine",
                     "opined", "opines")
# Benign stems (B4-R30): cover by morphology, not exact word, so
# passiflora/passifloraceae, tokenist/tokenistic, secreting,
# credentialism/credentialist, passacaglia(s), passementerie
# all cover their credential substring. A stem only covers an
# occurrence inside the stem itself; glue after it (passiflor-
# password) still rejects on the second occurrence.
_BENIGN_STEMS = ("passiflor", "tokenist", "secreting",
                 "secretagog", "credentialis", "credentializ",
                 "passacagli", "passementer", "secretari",
                 "passib", "tokeniz",
                 # Descriptive compounds (B4-R45): the credential
                 # word is a product/subject name, not material.
                 # Pin-family cover is by dictionary word above,
                 # not 4-letter stems (pinbanana is glue).
                 "passwordmanager", "bearertoken", "bearertokens",
                 "credentials",
                 "hotpot", "footpath")
# Credential-derived stems (B4-R49): dictionary words built on a
# credential word (passiflora/tokenistic/secreting/passementerie)
# cover their substring for letter tails, but a digit tail turns
# them into credential shape (passiflora12345678,
# passiflor-12345678, secretingx-12345678 reject;
# passiflora-abcdefgh accepts). Truncated stems are not words at
# all: a bare stem segment with any tail rejects.
_CREDENTIAL_DERIVED_STEMS = ("passiflor", "tokenist", "secreting",
                             "secretagog", "credentialis",
                             "credentializ", "passacagli",
                             "passementer")
_TRUNCATED_STEMS = ("passiflor", "passementer", "passacagli",
                    "credentialis", "credentializ", "secretagog")
_BENIGN_SHORT = ("monkey", "keyboard", "keystone", "keynote",
                 "keysight", "passage", "passenger", "compass",
                 "passport", "author", "authority", "authentic",
                 "credit", "auth0", "oauth2")


# Weak concrete values (B4-R54/R55): one source for the
# concrete-noun value class judged in compound tails and
# glued digit tails (password-vault-banana, banana12345678,
# hunter12345678). Prose direct/filler binding judges any
# concrete noun as a value; this set is the dictionary-weak
# subset that also binds in compound/glued shapes.
_WEAK_CONCRETE = {
    "banana", "mango", "zebra", "dragon", "sunshine", "hunter",
    "monkey", "donkey", "pudding", "jelly", "garden", "bucket",
    "banner", "kingly", "lovely", "family", "wedding", "shadow",
    "master", "superman", "batman", "football", "baseball",
    "soccer", "hockey", "tennis", "cheese", "chicken", "purple",
    "orange", "apple", "strawberry", "chocolate", "coffee",
    "summer", "winter", "spring", "autumn", "happy", "tiger",
    "lion", "elephant", "giraffe", "penguin", "dolphin",
    "butterfly", "rainbow", "unicorn", "princess", "warrior",
    "knight", "wizard", "castle", "flower", "sunflower",
    "ocean", "river", "mountain", "forest", "island", "beach",
    "desert", "jungle", "safari", "pirate", "cowboy", "ninja",
    "samurai", "viking", "phoenix", "falcon", "eagle", "wolf",
    "shark", "snake", "spider", "scorpion", "cobra", "panther",
    "jaguar", "leopard", "cheetah", "muffin", "cupcake",
    "waffle", "pancake", "brownie", "donut", "pizza", "burger",
    "honey", "sugar", "candy", "ginger", "pepper", "sunny",
    "cloudy", "rainy", "snowy", "storm", "thunder", "lightning",
    "moonlight", "midnight", "firefly", "ladybug", "seahorse",
    "starfish", "jellyfish", "octopus", "koala", "panda",
    "kitten", "puppy", "pony", "prince", "queen", "golden",
    "diamond", "ruby", "emerald", "sapphire", "pearl",
    "crystal", "velvet", "socket", "jacket", "coffee"}
# Container/vehicle second elements (B4-R55-R1-R1-R1): a
# short or long stem plus a container/vehicle noun is
# compound formation like keychain/keystore, not glue.
# One class for morphology, concrete-second, and separated
# container-tail judgments.
# Container/vehicle second elements (B4-R55-R1-R1-R1): a
# short or long stem plus a container/vehicle noun is
# compound formation like keychain/keystore, not glue.
# One class for morphology, concrete-second, and separated
# container-tail judgments.
_CONTAINER_SECONDS = {
    "locker", "cabinet", "drawer", "hook", "rack", "shelf",
    "bin", "box", "case", "pouch", "wallet", "purse", "bag",
    "sack", "tote", "crate", "cart", "wagon", "sled", "bike",
    "boat", "ship", "plane", "train", "truck", "bus", "van",
    "car", "basket", "barrel", "bottle", "jar", "can", "tank",
    "chest", "trunk", "closet", "wardrobe", "cupboard",
    "container", "vessel", "vehicle", "bicycle", "motorcycle",
    "airplane", "helicopter", "submarine", "yacht", "canoe",
    "kayak", "scooter", "tractor", "trailer", "carriage",
    "sleigh", "raft", "ferry", "tram", "subway", "taxi",
    "jeep", "vault", "store", "satchel", "hamper", "coffer",
    "inbox", "outbox", "duffel", "caddy", "urn", "flask",
    "jug", "canister", "rucksack", "handbag", "totebag",
    "briefcase", "suitcase", "backpack", "knapsack",
    "toolbox", "lunchbox", "icebox", "mailbox", "strongbox"}
# Derivational suffixes and compound second elements: a short
# credential stem plus one of these is dictionary morphology /
# compound formation (keychain, keylogger, passway, keydown,
# passage, keyboard, keystore), not glue (B4-R57-R1-R1). The
# same formation list judges every cover path; weak, bound,
# filler, entropy, and truncated second elements are excluded
# by the callers, so keybanana/keygarden/keycode/keygen stay
# glue. One list for every cover path.
_MORPHOLOGY_SUFFIXES = (
    "chain", "board", "stone", "note", "way", "down", "ring",
    "pad", "hole", "less", "age", "ing", "ed", "ly", "ness",
    "ment", "able", "ible", "ive", "ous", "ity", "tion", "sion",
    "ship", "dom", "ism", "ist", "ical", "ial", "ure", "ence",
    "ance", "off", "out", "up", "back", "over", "under", "ful",
    "est", "ers", "ments", "tions", "logger", "logging", "log",
    "stroke", "frame", "word", "store", "file", "card", "lock",
    "pair", "holder", "keeper", "maker", "smith", "press",
    "click", "switch", "button", "light", "point", "line",
    "path", "road", "gate", "door", "sight", "punch", "west",
    "book", "port", "ware", "ladder", "table", "pencil",
    "notebook", "silver", "head", "wheel", "setter", "stripe",
    "prick", "ball", "er", "or", "ary", "ery", "ory", "izer",
    "iser", "ator", "ariat", "ization", "isation", "ation",
    "ition", "ution", "ency", "ancy", "hood", "al", "ic",
    "ual", "eous", "ious", "ics", "sis", "ology", "ography",
    "ometry", "onomy", "osophy", "iatry", "ability", "ibility",
    "ivity", "osity", "fulness", "lessness", "ations",
    "itions", "utions", "sions", "ships", "doms", "hoods",
    ) + tuple(sorted(_CONTAINER_SECONDS))


def _sequential_alpha(seg):
    low = seg.lower()
    return len(low) >= 3 and low.isalpha() and (
        all(ord(b) - ord(a) == 1 for a, b in zip(low, low[1:]))
        or all(ord(a) - ord(b) == 1 for a, b in zip(low, low[1:])))


def _keyboard_walk(seg):
    """Keyboard walk shape judged on the physical key grid:
    a row run, or a splice of column/diagonal runs. Each
    column run steps one row at a time in one direction with
    monotonic index drift of at most two keys (qaz/wsx/edc/
    rfv/tgb/yhn/ikm/plo and reverses); spliced runs restart
    at the opposite row (wsxedc, plmokn, okmplm, njmikm,
    bhnyhn are two column runs spliced). Ordinary words
    whose keys merely touch (was/sad/oil/red/dew) do not
    partition into such runs."""
    low = seg.lower()
    if len(low) < 3 or not low.isalpha():
        return False
    pos = {}
    for r, row in enumerate(("qwertyuiop", "asdfghjkl",
                             "zxcvbnm")):
        for c, ch in enumerate(row):
            pos[ch] = (r, c)
    if any(ch not in pos for ch in low):
        return False
    pts = [pos[ch] for ch in low]
    def _chunk(i, j):
        # pts[i:j] is one row run or one column/diagonal run.
        if j - i < 3:
            return False
        steps = [(pts[k + 1][0] - pts[k][0],
                  pts[k + 1][1] - pts[k][1])
                 for k in range(i, j - 1)]
        if all(dr == 0 for dr, _dc in steps):
            return all(dc == 1 for _dr, dc in steps) or \
                all(dc == -1 for _dr, dc in steps)
        if all(abs(dr) == 1 for dr, _dc in steps):
            dcs = [dc for _dr, dc in steps]
            _drs = [dr for dr, _dc in steps]
            # A V-shaped column run (njm/bhn) drifts at most
            # one key per step; a two-key drift in a V is an
            # ordinary word shape (rhythm).
            _cap = 1 if len(set(_drs)) > 1 else 2
            return all(-_cap <= dc <= _cap for dc in dcs) and (
                all(dc >= 0 for dc in dcs)
                or all(dc <= 0 for dc in dcs))
        return False
    # Partition the whole segment into walk runs (splice).
    reachable = {0}
    for i in range(len(low)):
        if i not in reachable:
            continue
        for j in range(i + 3, len(low) + 1):
            if _chunk(i, j):
                reachable.add(j)
    return len(low) in reachable


# Common English bigrams: pronounceability shape, not a word
# list. A tail whose bigrams are mostly uncommon, with rare
# letters (j/q/x/z) or a long consonant cluster, is entropy
# material whatever its length or vowel placement
# (xqz, xqzw, xqazw, qzwxa, kqzva); a dictionary-shaped tail
# (ladder, table, pencil, notebook, jazz, quartz, puzzle,
# text, example, strength, schedule) has mostly common
# bigrams and is judged by the weak/descriptive rules.
_COMMON_BIGRAMS = {
    "th", "he", "in", "er", "an", "re", "on", "at", "en", "nd",
    "ti", "es", "or", "te", "of", "ed", "is", "it", "al", "ar",
    "st", "to", "nt", "ng", "se", "ha", "as", "ou", "io", "le",
    "ve", "co", "me", "de", "hi", "ri", "ro", "ic", "ne", "ea",
    "ra", "ce", "li", "ch", "ll", "be", "ma", "si", "om", "ur",
    "ca", "el", "ta", "la", "ns", "di", "fo", "ho", "pe", "ec",
    "pr", "no", "ct", "us", "ac", "ot", "il", "tr", "ly", "nc",
    "et", "ut", "ss", "so", "rs", "un", "lo", "wa", "ge", "ie",
    "wh", "ki", "ex", "ow", "ad", "ol", "rt", "po", "we", "na",
    "ul", "ni", "ts", "mo", "pa", "im", "mi", "ai", "sh", "ir",
    "su", "id", "os", "iv", "ia", "am", "fi", "ci", "vi", "pl",
    "tu", "ev", "ld", "fa", "cy", "ry", "tw", "rk", "nv", "gh",
    "do", "bl", "ag", "sa", "em", "mp", "sc", "du", "ab", "ap",
    "pi", "eb", "og", "sa", "ja", "bu", "qu", "pu", "va", "ke",
    "ey", "wi", "ga", "rd", "br", "ze", "aw", "ax", "ox", "ix",
    "xt", "xa", "am", "pl", "ai", "in", "co", "om", "mp", "le",
    "ex", "te", "ne", "tr", "ra", "xi", "is", "on", "ny", "ly",
    "cr", "gl", "ph", "hy", "sy", "rh", "th", "my", "sk", "fl",
    "gy", "cs", "dn", "vp", "tl", "ht", "tt", "tp", "ft", "sh",
    "tc", "cp", "ud", "dp", "cs", "pd", "pn", "bm", "mk", "wm",
    "fl", "ph", "as", "sp", "gi", "ti", "we", "av", "he", "mo",
    "av", "og", "wa", "aa", "fl", "op", "xy", "yl", "lo", "ph",
    "ho", "ne", "si", "il", "ve", "er", "ta", "ab", "le", "pe",
    "en", "ci", "il", "no", "ot", "te", "bo", "oo", "ok", "la",
    "ad", "de", "er", "ca", "at", "do", "og", "re", "ed", "us",
    "sa", "ap", "pi", "we", "ap", "st", "tr", "re", "en", "ng",
    "th", "sc", "ch", "he", "ed", "le", "th", "ro", "ou", "gh",
    "pu", "ut", "al", "go", "or", "ri", "it", "th", "wi", "in",
    "nd", "do", "ow", "ga", "ar", "de", "en", "mo", "on", "ke",
    "ey", "ba", "an", "na", "ma", "an", "go", "hu", "un", "te",
    "er", "ze", "eb", "br", "ra", "ja", "bu", "fi", "qu", "ar",
    "rt", "pu", "le", "pi", "za", "ex", "ac", "ct", "am", "mp",
    "pl", "le", "er", "ci", "is", "se", "pe", "ec", "ct", "pl",
    "la", "ai", "in", "pr", "re", "es", "ss", "te", "en", "nd",
    "te", "er", "na", "al", "co", "on", "nt", "te", "ex", "xt",
    "co", "om", "mp", "pl", "le", "ex", "te", "ex", "xt", "ne",
    "ex", "xt", "ex", "xt", "tr", "ra", "ex", "it", "ax", "is",
    "on", "ny", "ly", "cr", "ry", "gl", "ly", "ph", "hy", "gy",
    "sy", "rh", "hy", "th", "sy", "my", "th", "sk", "fl", "gy"}


def _bigram_ratio(low):
    bigrams = [low[i:i + 2] for i in range(len(low) - 1)]
    if not bigrams:
        return 1.0
    common = sum(
        b in _COMMON_BIGRAMS or b[0] == b[1] for b in bigrams)
    return common / len(bigrams)


def _known_shape_word(low):
    """Dictionary/descriptive/weak/bound/filler/metric/id word:
    judged by those rules, never as entropy shape."""
    return (low in _WEAK_CONCRETE or low in _WEAK_VALUES
            or low in _BOUND_CONCRETE_NOUNS
            or low in _FILLER_NOUNS
            or low in _METRIC_NOUNS
            or low in _DESCRIPTIVE_NOUNS
            or low in _PROSE_BENIGN_FINAL
            or low in _ID_CORES
            or low in _BENIGN_DICTIONARY
            or low in _BENIGN_SHORT
            or low in _BENIGN_COMPOUNDS
            or low in _CREDENTIAL_WORDS
            or low in _LAYOUT_WORDS)


def _pronounceable_word(low):
    """Ordinary English word shape (quiz/jinx/jumps/john/
    zigzag/quartz/red/dew): a vowel-bearing segment with no
    long consonant cluster, rare letters never adjacent, and
    at most two distinct rare letters carried by a cluster
    or the qu digraph. Entropy tails fail at least one leg:
    strxa (cluster 4), zaxqan (three distinct rare letters),
    xqazw (adjacent rare letters), xanadux (two rare letters
    with no cluster to carry them)."""
    if not 3 <= len(low) <= 8 or not low.isalpha():
        return False
    if not any(c in "aeiou" for c in low):
        return False
    cluster = max((len(m) for m in re.findall(
        r"[^aeiouy]+", low)), default=0)
    if cluster >= 4:
        return False
    rare_at = [i for i, c in enumerate(low) if c in "jqxz"]
    if len({low[i] for i in rare_at}) > 2:
        return False
    if any(b == a + 1 for a, b in zip(rare_at, rare_at[1:])):
        return False
    vowel_groups = len(re.findall(r"[aeiou]+", low))
    if len(low) >= 7:
        # Longer pronounceable word shape (quixote/jukebox/
        # oxidize): three vowel groups, common bigrams, at
        # most two distinct rare letters; a repeated single
        # rare letter at both ends (xanadux) stays entropy.
        return (vowel_groups >= 3
                and _bigram_ratio(low) >= 0.6
                and not (len(rare_at) >= 2
                         and len({low[i] for i in rare_at}) == 1
                         and not low.endswith(("ed", "ing"))))
    if len(rare_at) >= 2 and cluster < 2 \
            and not low.startswith("qu") and len(low) > 4:
        # Short rare-carrying word shape (xerox): two vowel
        # groups and common bigrams carry the rare letters.
        return (len(low) == 5 and vowel_groups >= 2
                and _bigram_ratio(low) >= 0.6)
    return True


def _alpha_entropy_shape(low):
    """Entropy shape for a pure-letter segment, judged by
    cluster density and rare-letter load, not by which rare
    letters happen to appear (B4-R51-R1-R1-R1): a vowelless
    consonant cluster of four or more (bcdfg/cdfgh/stprw/
    fghkl/bcdf/cdfg/stpr) is entropy with or without a rare
    letter; a cluster of four carrying a rare letter is
    entropy whatever the vowel placement (strxa/strxi);
    three distinct rare letters (zaxqan) or two rare letters
    with no consonant cluster to carry them (xanadux) are
    entropy at any bigram ratio; keyboard row/column/
    diagonal walks are entropy. Pronounceable ordinary words
    (quiz/jinx/jumps), repeated tails (zzz), sequential
    tails, and known-shape words are not entropy."""
    if len(low) < 3:
        return False
    if len(set(low)) == 1:
        return False  # repeated tail (zzz) is word shape
    if _known_shape_word(low):
        return False
    if _keyboard_walk(low):
        # A keyboard run is entropy even when it is also
        # alphabet-sequential (edc/lkj) or pronounceable by
        # vowel placement (wsxedc/plmokn splices).
        return True
    if _sequential_alpha(low):
        return False
    if len(low) >= 5 and re.search(r"[^aeiouy]x[aeiou]$", low):
        return True  # rare-final syllable (blorxa/strxa shape)
    if _pronounceable_word(low):
        return False
    rare = sum(c in "jqxz" for c in low)
    distinct_rare = len(set(low) & set("jqxz"))
    ratio = _bigram_ratio(low)
    has_vowel = any(c in "aeiouy" for c in low)
    cluster = max((len(m) for m in re.findall(
        r"[^aeiouy]+", low)), default=0)
    if not has_vowel:
        return (len(low) >= 4 or rare >= 1
                or (len(low) == 3 and ratio == 0))
    if distinct_rare >= 3:
        return True
    if cluster >= 4 and rare >= 1:
        return True
    if rare >= 2 and cluster < 2 and len(low) >= 5:
        return True
    if ratio == 0 and (rare >= 1 or cluster >= 3):
        return True
    if rare >= 2 and ratio <= 0.5:
        return True
    if rare >= 1 and ratio <= 0.34 and "y" not in low:
        return True
    if cluster >= 4 and ratio < 0.5:
        return True
    if cluster >= 3 and rare >= 2 and ratio <= 0.5:
        return True
    return False


def _tail_entropy_segment(seg):
    """Separated/glued tail entropy judged by tail shape alone,
    at every length (B4-R51-R1-R1): a mixed alnum segment with
    at least two letter/digit transitions (9f3k, a1b2, 1x2y,
    9f3), a sequential or rare-cluster letter block glued to
    digits (ab1, abc123, xq12, 12xq), a keyboard walk (qwe,
    qwerty, asdfgh), or a letter segment with entropy shape
    (xqz, xqzw, xqazw, qzwxa, kqzva, xqzwkjmp). A sequential
    letter tail (abc, xyz, abcdefgh) is the legit descriptive
    shape; a pure digit tail is a numeric id; a dictionary,
    weak, bound, or descriptive word (ladder, bucket,
    schedule, window, jazz, quartz) is judged by the
    weak/descriptive rules, not as entropy. Two-character
    tails (ab, xq, a1, x1) stay below credential shape."""
    low = seg.lower()
    if low in ("auth0", "oauth2") or len(low) < 3:
        return False
    if _version_tail(low):
        return False  # rc1/v12 version tail, not mixed entropy
    if low.isdigit():
        return False
    if low.isalpha() and _keyboard_walk(low) \
            and not _known_shape_word(low):
        return True  # walk beats sequential shape (edc/lkj)
    if _sequential_alpha(low):
        return False
    if any(c.isdigit() for c in low) and \
            any(c.isalpha() for c in low):
        transitions = sum(
            a.isdigit() != b.isdigit()
            for a, b in zip(low, low[1:]))
        # Timestamp separator fragment (18t12 in an ISO
        # timestamp) and aggressive-leet fold of a pure digit
        # segment (12345678 -> i2eas6tb: only fold letters and
        # the digits 2/6/9 survive) are identifier shapes, not
        # entropy tails; a1b2/ab1/9f3 carry digits the fold
        # would have replaced and stay entropy.
        if re.fullmatch(r"\d+t\d+", low):
            return False
        if len(low) >= 4 and re.fullmatch(r"[oieastb269]+", low) \
                and any(c in "269" for c in low):
            return False
        if transitions >= 2:
            return True
        # Mixed short tail: a two-letter block glued to digits
        # is entropy shape whatever the letters are (ca1/mo1/
        # us1/ca12/mo12 judged like ab1, B4-R51-R1-R1-R1); a
        # one-letter version tail (v2) and an id tail (id123)
        # stay identifier shape.
        if re.fullmatch(r"[a-z]{2}\d+", low) \
                and not low.startswith("id"):
            return True
        # Symmetric digit-first form: 1do/1re judge like
        # do1/re1; ordinal/time/region/id shapes stay
        # identifier shape (1st/2nd/1am/1pm/1us/1id).
        _m = re.fullmatch(r"\d+([a-z]{2})", low)
        if _m and _m.group(1) not in (
                "st", "nd", "rd", "th", "am", "pm", "us",
                "uk", "eu", "id", "ms", "ns", "hz", "kb",
                "mb", "gb", "tb", "px", "pt", "pc", "vw",
                "vh"):
            return True
        if re.fullmatch(r"\d+(?:st|nd|rd|th)", low):
            return False  # ordinal tail, not sequential letters
        letters = re.sub(r"[^a-z]", "", low)
        if len(letters) >= 2 and (
                _sequential_alpha(letters)
                or (len(letters) == 2 and abs(
                    ord(letters[1]) - ord(letters[0])) == 1)
                or _alpha_entropy_shape(letters)
                or (not any(c in "aeiouy" for c in letters)
                    and any(c in "jqxz" for c in letters))):
            return True
        return False
    if not low.isalpha():
        return False
    return _alpha_entropy_shape(low)

_BENIGN_COVERING_CACHE = {}


def _benign_covered(text, idx, end, boundaries=None):
    """True when the occurrence text[idx:end] lies inside a benign
    dictionary word occurring anywhere in text (encompass covers
    its pass, authorpass does not cover its trailing pass). Only
    benign words containing the occurrence can cover it, and only
    at positions overlapping it, so cost is independent of text
    length (discarded values are not length-capped)."""
    occurrence = text[idx:end]
    # Manufactured plural across a compound boundary
    # (keystore -> keys, monkey-sky -> keys): the stem
    # occurrence is benign-covered in its dictionary /
    # morphology segment, the s is the next element initial.
    if occurrence.endswith("s") and occurrence[:-1] in \
            _CREDENTIAL_WORDS and _benign_covered(
                text, idx, end - 1, boundaries):
        return True
    covering = _BENIGN_COVERING_CACHE.get(occurrence)
    if covering is None:
        benign = _BENIGN_DICTIONARY + _BENIGN_SHORT + _BENIGN_COMPOUNDS
        covering = [b for b in benign if occurrence in b]
        _BENIGN_COVERING_CACHE[occurrence] = covering
    def _affix_entropy(pos, word_len):
        # Dictionary cover does not extend over a GLUED entropy
        # affix (pinabcdefgh via pina, xqzwkjmpmonkey): the
        # dictionary word is descriptive, the glued entropy
        # affix is material (B4-R45). A dictionary word that is
        # a whole segment covers over a separated sequential/
        # numeric/descriptive tail (monkey-abcdefgh,
        # passiflora-abcdefgh, keynote-abcdefgh, B4-R49) but
        # not over a separated entropy tail (monkey-xqzwkjmp,
        # passiflora-9f3k2m8x, B4-R51): cover is judged by
        # tail shape, the same entropy test as glued tails.
        if boundaries is not None:
            starts, ends = boundaries
            spans = sorted(zip(sorted(starts), sorted(ends)))
            # Separated entropy tail defeats dictionary/stem
            # cover however the covering word sits in its
            # segment (tokenize-9f3k2m via stem tokeniz,
            # passiflora-9f3k2m8x via stem passiflor).
            if any(_tail_entropy_segment(text[a:b])
                   for a, b in spans
                   if not (a <= pos < b)):
                return True
            if pos in starts and pos + word_len in ends:
                return False
        for affix in (text[:pos], text[pos + word_len:]):
            core = re.sub(r"[^a-z]", "", affix.lower())
            if len(core) >= 6 and _entropy_value(core):
                return True
        return False
    for word in covering:
        for pos in range(max(0, end - len(word)), idx + 1):
            if text[pos:pos + len(word)] == word and not \
                    _affix_entropy(pos, len(word)):
                return True
    for stem in _BENIGN_STEMS:
        if occurrence not in stem:
            continue
        for pos in range(max(0, end - len(stem)), idx + 1):
            if text[pos:pos + len(stem)] == stem and not \
                    _affix_entropy(pos, len(stem)):
                return True
    # Morphology cover (B4-R57): short credential word at a
    # segment start + derivational suffix covering the whole
    # alpha core (keychain12345678, passway-12345678,
    # keydown-12345678) is a dictionary compound, judged
    # before glued/separated digit-tail rejection. A concrete
    # remainder (keybanana, passbanana) is glue, not cover.
    if occurrence in ("key", "pass", "auth", "cred", "pin",
                      "otp"):
        # Rest is judged within its segment, so a morphology
        # head covers over a separated descriptive/digit/
        # sequential tail (keylogger-abcdefgh,
        # keylogger-12345678) exactly like keychain.
        if boundaries is not None:
            _seg_end = min(
                (en for en in boundaries[1] if en >= end),
                default=len(text))
            rest = text[end:_seg_end].rstrip("0123456789")
        else:
            rest = text[end:].rstrip("0123456789")
        starts = boundaries[0] if boundaries else {0}
        if idx in starts and rest in _MORPHOLOGY_SUFFIXES:
            if boundaries is not None:
                spans = sorted(zip(sorted(boundaries[0]),
                                   sorted(boundaries[1])))
                if any(_tail_entropy_segment(text[a:b])
                       for a, b in spans
                       if not (a <= idx < b)):
                    return False
            return True
    # Descriptive/morphology core segment cover: the credential
    # occurrence inside a descriptive compound core segment
    # (tokenizer, sessioncookie, secretary, passwordvault,
    # credentialvault, tokenbudget, authsettings) is covered
    # over a separated descriptive/digit/sequential tail, not
    # over a separated entropy tail.
    if text[idx:end] in ("token", "secret", "cookie",
                         "credential", "bearer", "session",
                         "oauth") and end == len(
            text.rstrip("0123456789")) and \
            text.rstrip("0123456789") not in (
                "sessioncookie", "bearertoken", "credentials",
                "token", "secret", "cookie", "credential",
                "bearer", "session", "oauth"):
        # Subject-final glued compound (accounttoken) is not
        # benign-covered over a digit/entropy tail; bare and
        # descriptive-tail forms never reach this check.
        if boundaries is not None:
            _spans = sorted(zip(sorted(boundaries[0]),
                                sorted(boundaries[1])))
            if any(_tail_entropy_segment(text[a:b])
                   or text[a:b].isdigit()
                   for a, b in _spans
                   if not (a <= idx < b)):
                return False
        else:
            return False
    if boundaries is not None:
        starts, ends = boundaries
        spans = sorted(zip(sorted(starts), sorted(ends)))
        for a, b in spans:
            if a <= idx < b:
                _seg = text[a:b]
                if len(_seg) <= 128 and any(
                        (_descriptive_core(_seg[:_i])
                         or _digit_core_ok(_seg[:_i]))
                       and (not _seg[_i:]
                            or _seg[_i:].isdigit()
                            or re.fullmatch(
                                r"[oieastb269]+", _seg[_i:]))
                       for _i in range(3, len(_seg) + 1)
                       if _seg[:_i].isalpha()):
                    return not any(
                        _tail_entropy_segment(text[x:y])
                        for x, y in spans if (x, y) != (a, b))
                break
    else:
        _core = text.rstrip("0123456789")
        if _core not in ("credential", "credentials") and _near_credential_word(_core):
            return False
        if len(text) <= 128 and any(
                (_descriptive_core(text[:_i])
                 or _digit_core_ok(text[:_i]))
               and (not text[_i:] or text[_i:].isdigit()
                    or re.fullmatch(r"[oieastb269]+",
                                    text[_i:]))
               for _i in range(3, len(text) + 1)
               if text[:_i].isalpha()):
            return True
    return False


def _benign_covered_any(text, idx, end, boundaries=None):
    """Benign cover on the raw form or its digit-preserving leet
    fold (B4-R45): m0nkey/c0mpass are monkey/compass, so their
    key/pass occurrence is dictionary-covered; p4ssword folds to
    password, which no benign word covers at that span."""
    if _benign_covered(text, idx, end, boundaries):
        return True
    folded = _leet_fold_digit_preserving(text.lower())
    return (len(folded) == len(text)
            and _benign_covered(folded, idx, end, boundaries))


def _segment_boundaries(segments):
    starts, ends, off = set(), set(), 0
    for seg in segments:
        starts.add(off)
        off += len(seg)
        ends.add(off)
    return starts, ends


def _compact_credential(compact, obfuscated=False,
                        boundaries=None):
    """Credential word in separator-stripped compact form (the
    per-letter obfuscation shape, B4-R17/R20/R25). Benign words
    only exempt the occurrence inside themselves: authorpass /
    monkeykey / secretarypass still reject on the second word.
    No affix-length bound: a digit tail or an entropy-length
    non-dictionary suffix after a non-benign occurrence rejects
    however long the glue affix is (passabcdefg-12345678). The
    digit-tail rule fires ungated; letter/entropy suffix rules
    only for obfuscated (short-segment) forms, so a bare
    dictionary word (passiflora) is not manufactured into a
    credential by its own suffix (B4-R29/R30)."""
    # No whole-value auth0/oauth2 exemption: the auth occurrence
    # inside auth0/oauth2 is benign-covered below, while a later
    # credential occurrence (auth0-se.cret-...) still rejects
    # (B4-R41, exemptions on the same canonical form).
    words = sorted(_CREDENTIAL_WORDS - {"word", "pw"},
                   key=len, reverse=True)
    trailing_digits = len(compact) - len(
        compact.rstrip("0123456789"))
    # Glued digit tail (B4-R55): a benign-dictionary or weak-
    # concrete word with a glued digit tail is credential
    # shape wherever the credential substring sits
    # (monkey12345678, compass12345678, spindle12345678,
    # secrecy12345678, banana12345678), judged by tail shape
    # like passiflora12345678, not by substring position or
    # stem list. Separated digit tails stay legit
    # (passiflora-12345678); descriptive/morphology compounds
    # (keychain12345678, credentials12345678) are covered.
    # Separated entropy tail (B4-R51): dictionary/stem/
    # morphology segment + entropy segment is material
    # (passiflora-xqzwkjmp, tokenize-9f3k2m, keynote-
    # xqzwkjmp), the same tail-shape judgment as glued
    # entropy. Sequential/numeric tails stay legit.
    if boundaries is not None:
        _spans = sorted(zip(sorted(boundaries[0]),
                            sorted(boundaries[1])))
        _segs = [compact[a:b] for a, b in _spans]
        _entropy_at = {i for i, seg in enumerate(_segs)
                       if _tail_entropy_segment(seg)}
        if len(_segs) >= 2 and _entropy_at:
            for _i, seg in enumerate(_segs):
                if _i in _entropy_at:
                    continue
                core = seg.rstrip("0123456789")
                if (core in _BENIGN_DICTIONARY
                        or core in _BENIGN_SHORT
                        or core in _BENIGN_COMPOUNDS
                        or core in _WEAK_CONCRETE
                        or _descriptive_core(core)
                        or any(core.startswith(stem)
                               for stem in _BENIGN_STEMS)
                        or any(core.startswith(w)
                               and core[len(w):]
                               in _MORPHOLOGY_SUFFIXES
                               for w in ("key", "pass", "auth",
                                         "cred", "pin", "otp"))):
                    return True
    _alpha = compact.rstrip("0123456789")
    if trailing_digits >= 4 and _alpha.isalpha() and (
            boundaries is None
            or len(_alpha) not in boundaries[0]):
        _singular = _alpha[:-1] if _alpha.endswith("s") \
            else _alpha
        if (_alpha in _BENIGN_DICTIONARY
                or _alpha in _BENIGN_SHORT
                or _alpha in _BENIGN_COMPOUNDS
                or _alpha in _WEAK_CONCRETE
                or _singular in _BENIGN_DICTIONARY
                or _singular in _WEAK_CONCRETE) and not any(
                _alpha.startswith(w)
                and _alpha[len(w):] in _MORPHOLOGY_SUFFIXES
                for w in ("key", "pass", "auth", "cred", "pin",
                          "otp")) and _alpha not in (
                "credentials", "bearertoken", "bearertokens",
                "passwordmanager", "passwordmanagers") \
            and not _digit_core_ok(_alpha):
            return True
    for word in words:
        start = 0
        while True:
            idx = compact.find(word, start)
            if idx < 0:
                break
            end = idx + len(word)
            _alpha_core = compact.rstrip("0123456789")
            # Credential-derived stem + digit tail, truncated
            # stem segment + any tail, stem+x glue + tail, and
            # credential-initial word + glued long digit tail
            # are credential shape even when dictionary-covered
            # (B4-R49). Descriptive compounds never reach here
            # (_infix_credential exempts them first).
            # Glued digit tail only: a whole dictionary word
            # with a separated numeric tail stays legit
            # (passiflora-12345678, R30/R41); truncated/x-glued
            # stem segments reject below at any tail.
            if trailing_digits >= 2 and (
                    boundaries is None
                    or len(_alpha_core) not in boundaries[0]) and any(
                    stem in compact and word in stem
                    for stem in _CREDENTIAL_DERIVED_STEMS):
                return True
            if boundaries is not None:
                _starts, _ends = boundaries
                _seg_start = max(
                    (st for st in _starts if st <= idx),
                    default=0)
                _seg_end = min(
                    (en for en in _ends if en >= end),
                    default=len(compact))
                _segment = compact[_seg_start:_seg_end]
                if _segment.rstrip("0123456789") in \
                        _TRUNCATED_STEMS and \
                        len(compact) > len(_segment):
                    return True
                if _segment.rstrip("0123456789").endswith("x") \
                        and any(stem in _segment
                                for stem in
                                _CREDENTIAL_DERIVED_STEMS) and \
                        len(compact) > len(_segment):
                    return True
            if (idx == 0 and trailing_digits >= 6
                    and len(_alpha_core) + trailing_digits
                    == len(compact)
                    and (boundaries is None
                         or len(_alpha_core) not in boundaries[0])
                    and not _benign_covered_any(
                        compact, idx, end, boundaries)):
                # Morphology compounds (keychain12345678) are
                # covered above; credential-initial glued
                # digit tails (token12345678) still reject.
                return True
            if _benign_covered_any(compact, idx, end,
                                   boundaries):
                start = idx + 1
                continue
            # Short credential word + derivational suffix inside
            # its segment is dictionary morphology, not glue:
            # pin+ing, spin+off, pass+age (B4-R49). Concrete
            # suffixes (pinbanana, keygen) do not cover.
            if len(word) <= 4 and boundaries is not None:
                _starts, _ends = boundaries
                _seg_end = min(
                    (en for en in _ends if en >= end),
                    default=len(compact))
                _suffix = compact[end:_seg_end].rstrip(
                    "0123456789")
                if _suffix in _MORPHOLOGY_SUFFIXES:
                    start = idx + 1
                    continue
            # Doubled-final-letter typo (secrett/tokenn-12345678,
            # B4-R45) and descriptive credential+digit id
            # (credential-12345678) are not credential material.
            rest = compact[end:]
            if rest[:1] == word[-1] and (
                    rest[1:].isdigit()
                    or rest[1:] in _PROSE_BENIGN):
                start = idx + 1
                continue
            if word == "credential" and rest.isdigit():
                start = idx + 1
                continue
            # Glued entropy affix (pinabcdefgh, monkey-abcdefgh,
            # xqzwkjmpsecret): a non-covered credential word
            # with an entropy-shaped affix is material however
            # it is glued; dictionary suffixes (passiflora,
            # tokenistic) are benign-covered above or are not
            # entropy-shaped.
            suffix_alpha = compact[end:].rstrip("0123456789")
            prefix_alpha = compact[:idx].rstrip("0123456789")
            if (len(suffix_alpha) >= 6
                    and suffix_alpha.isalpha()
                    and _entropy_value(suffix_alpha)) or (
                    len(prefix_alpha) >= 6
                    and prefix_alpha.isalpha()
                    and _entropy_value(prefix_alpha)
                    and len(word) >= 5):
                return True
            suffix_len = len(compact) - end
            digit_tail = min(suffix_len, trailing_digits)
            suffix_alpha_len = suffix_len - digit_tail
            if digit_tail >= 2:
                return True
            if obfuscated and suffix_len >= 2:
                # Obfuscated credential + any short tail
                # (t0.k3.n-abc, pa.ss-abcdefgh): the separator
                # obfuscation is itself the signal (B4-R29).
                return True
            if not obfuscated:
                start = idx + 1
                continue
            if suffix_len >= 6 and suffix_alpha_len <= 16:
                suffix_alpha = compact[end:end + suffix_alpha_len]
                if (suffix_alpha not in _PROSE_BENIGN
                        and not _benign_covered(
                            compact, end, end + suffix_alpha_len)):
                    return True
            elif suffix_len >= 6:
                return True
            if digit_tail >= 1 and suffix_alpha_len <= 2:
                return True
            start = idx + 1
    return False


def _leet_fold_digit_preserving(text):
    """Leet-fold digits inside letter-bearing segments only, so a
    pure-digit tail stays digits: t0.k3.n-12345678 -> to.ke.n-
    12345678, p455.w0rd-1234 -> pass.word-1234. The aggressive
    fold destroys the digit tail (12345678 -> i2eas6tb), which is
    how leet-segment compact forms slipped the core check
    (B4-R24)."""
    return _fold_protecting_identifiers(
        text, _leet_fold_digit_preserving_inner)


def _leet_fold_digit_preserving_inner(text):
    parts = re.split(r"([^A-Za-z0-9]+)", text)
    # A pure-digit segment between letter-bearing segments is
    # leet too (p4.55-abcdefgh -> pa.ss-abcdefgh, B4-R29); a
    # trailing pure-digit segment stays digits (the tail).
    alpha = [bool(p) and any(c.isalpha() for c in p) for p in parts]
    folded = []
    for i, part in enumerate(parts):
        neighbour_alpha = any(
            alpha[j] for j in (i - 2, i + 2)
            if 0 <= j < len(parts))
        if part.lower() in ("auth0", "oauth2"):
            pass  # identifier, not leet: auth0 must not fold to
            # autho and defeat its benign cover (B4-R41)
        elif part and (alpha[i] or (part.isdigit()
                                  and neighbour_alpha
                                  and i + 2 < len(parts))):
            part = part.translate(str.maketrans(
                {"@": "a", "$": "s", "0": "o", "1": "i", "3": "e",
                 "4": "a", "5": "s", "7": "t", "8": "b", "!": "i"}))
        folded.append(part)
    return "".join(folded)


_DESCRIPTIVE_COMPOUNDS = ("bearertokens", "bearertoken",
                          "passwordmanagers", "passwordmanager",
                          "credentials", "credential")


_DESCRIPTIVE_COMPOUND_CACHE = {}


def _descriptive_compound(text):
    cached = _DESCRIPTIVE_COMPOUND_CACHE.get(text)
    if cached is not None:
        return cached
    result = _descriptive_compound_impl(text)
    if len(_DESCRIPTIVE_COMPOUND_CACHE) > 8192:
        _DESCRIPTIVE_COMPOUND_CACHE.clear()
    _DESCRIPTIVE_COMPOUND_CACHE[text] = result
    return result


def _descriptive_compound_impl(text):
    """Descriptive compound cover, judged whole-phrase
    (B4-R45/R48/R51-R1/R56-R1/R57-R1): a subject, dictionary,
    morphology, or ordinary word segment plus a descriptive
    segment and a descriptive/digit/sequential tail
    (password-vault-abcdefgh, monkey-schedule,
    monkey-00000000, session-cookie-report,
    key-rotation-secret) names a subject/product/id, not
    material. A weak, entropy, keyboard-walk, or concrete
    tail is not covered here and is judged by the shape
    layer (password-vault-banana, api-key-pudding,
    keychain-banana, ladder-xqzwkjmp still reject); the
    keyboard-layout idiom (keyboard-qwerty) is the one
    walk-tail cover. Glued subject+descriptive
    (keyrotation-12345678, credentials12345678) is the same
    compound; singular credential glued to digits
    (credential12345678) is subject-glued material."""
    segments = _segments(text)
    if not segments:
        return False
    if _glued_value_split(segments[0].rstrip("0123456789")):
        return False  # glued weak/bound/material core never
        # covers (keychaincred12345678, tokenizercred)
    if any(seg in _TRUNCATED_STEMS for seg in segments):
        return False  # truncated stem is not a descriptive word
    if segments[:2] == ["session", "cookie"] and all(
            seg.isdigit() or _sequential_alpha(seg)
            or seg in _CREDENTIAL_WORDS
            or (_descriptive_tail(seg)
                and seg not in _BOUND_CONCRETE_NOUNS)
            for seg in segments[2:]):
        return True
    if segments[0] == "keyboard" and len(segments) >= 2 and all(
            seg in ("qwerty", "qwertyuiop", "asdfgh", "asdfghjkl",
                    "zxcvbn", "zxcvbnm", "layout", "report",
                    "schedule", "settings", "document", "note",
                    "policy") or seg.isdigit()
            or _sequential_alpha(seg)
            for seg in segments[1:]):
        return True
    _subj = ("password", "passwd", "passphrase", "passcode",
             "token", "secret", "credential", "credentials",
             "bearer", "session", "cookie", "auth", "key",
             "apikey", "oauth", "pin", "otp", "pwd", "pass",
             "cred")
    _pairs = []
    if len(segments) >= 3 and segments[:2] == ["api", "key"]:
        _pairs.append((segments[2], segments[3:], "api-key"))
    if len(segments) >= 2 and segments[:2] == ["session", "cookie"]:
        _pairs.append((segments[2] if len(segments) > 2 else "report",
                       segments[3:], "session-cookie"))
    if len(segments) >= 2 and segments[0] == "bearer" and \
            segments[1] in ("token", "tokens"):
        _pairs.append((segments[2] if len(segments) > 2 else "report",
                       segments[3:], "bearer-token"))
    if len(segments) >= 2 and segments[0] in _subj:
        _pairs.append((segments[1], segments[2:], "subject"))
    # Two-segment subject + descriptive tail, subject-
    # independent (B4-R54-R1-R1): any first segment + a
    # credential subject segment (secret-key / private-key /
    # auth-token / session-key / master-key / access-token /
    # client-secret / user-key / session-token / key-token /
    # user-password / auth-credential ...) + descriptive tail
    # is the same descriptive compound as api-key-report.
    # X-key heads whose first segment is itself credential
    # material keep the safe-side credential-rest rule.
    if len(segments) >= 3 and segments[0].isalpha() and \
            segments[1] in ("key", "token", "secret", "password",
                            "word", "code", "phrase", "cookie",
                            "credential", "auth", "session",
                            "bearer", "apikey", "passkey",
                            "passcode", "passphrase"):
        _xkey = segments[1] == "key" and segments[0] in (
            "api", "token", "pass", "secret", "private",
            "access", "auth", "master", "signing",
            "encryption", "session")
        _pairs.append((segments[2], segments[3:],
                       "xkey-cred" if _xkey else "two-seg"))
    def _generic_first_ok(seg):
        if len(seg) < 3 or seg in _WEAK_VALUES \
                or seg in _FILLER_NOUNS \
                or seg in _TRUNCATED_STEMS:
            return False
        if (_descriptive_core(seg) or _morphology_word(seg)
                or _compound_core(seg)) \
                and not _glued_value_split(seg):
            # Compound formation head (keyapple, authword,
            # accountschedule, systemvault, keychainvault):
            # the formation itself is the descriptive word,
            # credential substring included.
            return True
        if any(w in seg for w in _WEAK_VALUES):
            return False
        if seg in _CREDENTIAL_WORDS and seg not in (
                "credential", "credentials"):
            return False
        # Near-credential lookalike/leet/truncated forms are
        # not descriptive words (possword, socrot, assword);
        # generic cover must not exempt the skeleton check.
        for folded in (seg, _leet_fold_digit_preserving(seg),
                       _leet_fold_aggressive(seg)):
            if folded in _CREDENTIAL_WORDS:
                return False
            if seg not in _BENIGN_DICTIONARY and \
                    seg not in _DESCRIPTIVE_NOUNS and any(
                    _edit_distance_le(
                        folded, w, 2 if len(w) >= 6 else 1)
                    or _transposed(folded, w)
                    for w in ("token", "secret", "password",
                              "passwd", "passphrase", "passcode",
                              "passkey", "apikey", "credential",
                              "bearer", "session", "cookie")):
                return False
        # Credential glue is not a descriptive word
        # (acctpassword-12345678, mykey-..., xpassx-...);
        # dictionary cover is (monkey-schedule,
        # compass-report, passport-note).
        for word in _CREDENTIAL_WORDS - {"word", "pw"}:
            idx = seg.find(word)
            while idx >= 0:
                if not _benign_covered_any(
                        seg, idx, idx + len(word)):
                    return False
                idx = seg.find(word, idx + 1)
        return True
    if len(segments) >= 2 and segments[0].isalpha() and \
            _generic_first_ok(segments[0]) and \
            not _tail_entropy_segment(segments[0]):
        if segments[1].isdigit():
            _subject_final = segments[0].endswith((
                "token", "secret", "cookie", "credential",
                "bearer", "session", "oauth")) and \
                segments[0] not in (
                    "sessioncookie", "bearertoken",
                    "credentials")
            if (segments[0] not in _subj or segments[0] in (
                    "credential", "credentials")) \
                    and not _subject_final:
                _pairs.append(("report", segments[1:], "generic"))
        elif segments[0] not in ("api",):
            _pairs.append((segments[1], segments[2:], "generic"))
    _glued = segments[0].rstrip("0123456789")
    for _w in _subj:
        if _glued.startswith(_w) and len(_glued) > len(_w):
            _pairs.append((_glued[len(_w):], segments[1:], "subject"))
    def _desc_trail_ok(trail, allow_digit_first=False):
        # Descriptive non-bound trail after a bound descriptive
        # segment (secret-garden-party, secret-window-report,
        # password-recipe-book, secret-santa-gift-exchange):
        # first segment descriptive non-bound, the rest
        # descriptive/digit/sequential, never bound/weak/
        # filler/entropy/credential material.
        if not trail:
            return False
        for _i, _seg in enumerate(trail):
            if _seg.isdigit() or _sequential_alpha(_seg):
                if _i == 0 and not allow_digit_first:
                    return False
                continue
            if _seg in ("party", "text", "notes", "note",
                        "book", "gift", "exchange", "club",
                        "chart", "guide", "movie", "comparison"):
                continue
            if _seg in _CREDENTIAL_WORDS and _seg not in (
                    "password", "credential"):
                continue
            if not ((_descriptive_tail(_seg)
                     or _seg in _CONTAINER_SECONDS)
                    and not _bound_concrete(_seg)
                    and not _weak_word(_seg)
                    and _seg not in _FILLER_NOUNS
                    and _seg not in _CREDENTIAL_WORDS
                    and not _tail_entropy_segment(_seg)):
                return False
        return True
    for _desc, _rest, _head in _pairs:
        if not (_is_descriptive(_desc)
                or _descriptive_tail(_desc)
                or _desc in _CONTAINER_SECONDS) \
                or _desc in _FILLER_NOUNS \
                or _desc in _CREDENTIAL_WORDS:
            continue
        if _weak_word(_desc):
            # garden/bucket/banner: weak bound value, except
            # the secret-garden descriptive-trail phrase.
            if _head == "subject" and _desc == "garden" \
                    and segments[0] == "secret" \
                    and _desc_trail_ok(_rest):
                return True
            continue
        if len(_rest) >= 1 and _rest[-1] in ("ok", "okay"):
            continue
        _idiom = tuple(segments[:2]) in (
            ("secret", "sauce"), ("token", "ring"))
        _cookie_consent = tuple(segments[:2]) == (
            "cookie", "consent")
        if _bound_concrete(_desc) and _head in (
                "subject", "api-key", "session-cookie",
                "bearer-token", "two-seg", "xkey-cred") \
                and not _idiom:
            # Direct subject + bound value covers only with a
            # descriptive trail (secret window report); a
            # compound subject + bound value never covers
            # (secret-key-window-report), and bare direct
            # bound final never covers (secret window/garden).
            if _desc in _CONTAINER_SECONDS and (
                    not _rest or _desc_trail_ok(
                        _rest, allow_digit_first=True)):
                return True  # key-locker / token-store formation
            if _desc in _DOCUMENT_BOOKS and _head in (
                    "two-seg", "xkey-cred") and all(
                    (_descriptive_tail(t)
                     and not _bound_concrete(t)
                     and not _weak_word(t))
                    or _version_tail(t)
                    or t in _PHRASE_NOUNS
                    for t in _rest):
                return True  # secret-key-yearbook descriptive
                # tail; a digit/sequential trail does not cover
            if _head != "subject" or not _desc_trail_ok(
                    _rest,
                    allow_digit_first=_desc in _IDIOM_BOUND_NOUNS):
                continue
            return True
        _ok = True
        for _i, _seg in enumerate(_rest):
            if _seg.isdigit():
                if _i and _rest[_i - 1] in _CREDENTIAL_WORDS:
                    _ok = False
                continue
            if _sequential_alpha(_seg):
                continue
            if _seg in _CREDENTIAL_WORDS:
                if _head in ("api-key", "xkey-cred") or \
                        _seg in ("password", "credential"):
                    _ok = False
                continue
            if _seg in ("party", "text", "notes", "note",
                        "book", "gift", "exchange", "club",
                        "chart", "guide", "movie", "comparison"):
                continue
            if (_bound_concrete(_seg)
                    and _seg not in _CONTAINER_SECONDS) or \
                    _weak_word(_seg) or \
                    _seg in _FILLER_NOUNS or \
                    _tail_entropy_segment(_seg):
                if _idiom and _seg in _BOUND_CONCRETE_NOUNS \
                        and _desc_trail_ok(
                            _rest[_i + 1:] or ["report"]):
                    continue
                if _cookie_consent and _seg == "banner" \
                        and _desc_trail_ok(
                            _rest[_i + 1:] or ["text"]):
                    continue
                _ok = False
                break
            if (_descriptive_tail(_seg)
                    or _seg in _CONTAINER_SECONDS) \
                    and not _tail_entropy_segment(_seg):
                continue
            _ok = False
            break
        if _ok:
            return True
    joined = "".join(segments)
    for compound in _DESCRIPTIVE_COMPOUNDS:
        if not joined.startswith(compound):
            continue
        used, acc = 0, 0
        while used < len(segments) and acc < len(compound):
            acc += len(segments[used])
            used += 1
        if acc < len(compound):
            continue
        if acc > len(compound) and not joined[
                len(compound):acc].isdigit():
            continue
        if compound == "credential" and acc > len(compound):
            continue  # credential12345678: subject-glued digits
        rest = segments[used:]
        if len(rest) >= 2 and rest[-1] in ("ok", "okay"):
            continue
        if all(seg.isdigit() or _sequential_alpha(seg)
               or (_descriptive_tail(seg)
                   and seg not in _CREDENTIAL_WORDS
                   and seg not in _WEAK_VALUES
                   and not _bound_concrete(seg)
                   and not _weak_word(seg)
                   and seg not in _FILLER_NOUNS
                   and not _tail_entropy_segment(seg))
               for seg in rest):
            return True
    return False

def _provider_descriptive(text):
    """Provider-name ref with numeric/descriptive tails only
    (myauth0-12345678, auth0-prod-01): the aggressive leet fold
    manufactures autho/i2eas6tb out of it, so variant screening
    must not re-judge it (B4-R45). Entropy tails are excluded
    here and reject in _infix_credential (B4-R44)."""
    # Separator segments, not camel-split: auth0_x9k2Q7's
    # entropy tail must not split into short mixed pieces.
    segments = [seg.lower() for seg in
                re.split(r"[^A-Za-z0-9]+", str(text)) if seg]
    if not segments:
        return False
    m = re.fullmatch(
        r"(?:[a-z]{1,3})?(?:auth0|oauth2)([a-z]*)", segments[0])
    if not m or _entropy_value(m.group(1)) or \
            m.group(1) in _CREDENTIAL_WORDS:
        return False
    return all(seg.isdigit()
               or (seg.isalpha() and not _entropy_value(seg)
                   and seg not in _CREDENTIAL_WORDS)
               or (len(seg) < 6 and seg.isalnum()
                   and any(c.isdigit() for c in seg)
                   and any(c.isalpha() for c in seg))
               for seg in segments[1:])



def _descriptive_compound_any(value, variants):
    """Descriptive-compound cover on the raw value or any decoded
    seed parse (B4-R46/R48): &#x70;assword-policy-note decodes to
    the same descriptive compound as the plain spelling, so the
    cover must not depend on the encoding layer. Seed variants
    only (every third), not leet folds."""
    if _descriptive_compound(value):
        return True
    return any(_descriptive_compound(v.strip())
               for v in variants[::3])


def _infix_credential(text):
    # Per-letter separator insertion (p.a.s.s.w.o.r.d-12345678,
    # t-o-k-e-n-..., p a s s-...): separator-stripped compact form
    # whose alpha core is exactly a credential word (B4-R9). The
    # digit-preserving leet fold gets the same compact check, so
    # t0.k3.n-12345678 compacts to token+digit tail (B4-R24).
    if re.fullmatch(r"(?i)(?:auth0|oauth2)[-_]\d+", text.strip()):
        return False
    if _descriptive_compound(text):
        return False
    _segs0 = _segments(text)
    # Provider-name exemption is numeric/descriptive only
    # (B4-R44): auth0-abcdefgh / oauth2-xqzwkjmp / auth0aaaaaa
    # carry an entropy tail and reject; auth0-prod-01,
    # auth0-production, auth0-12345678 stay legit.
    _raw_segs = [seg.lower() for seg in
                 re.split(r"[^A-Za-z0-9]+", text) if seg]
    for _i, _seg in enumerate(_raw_segs):
        _m = re.fullmatch(r"(?:[a-z]{1,3})?(auth0|oauth2)"
                          r"([a-z0-9]*)", _seg)
        if not _m:
            continue
        _tail = _m.group(2)
        if _tail and (any(c.isdigit() for c in _tail)
                      and any(c.isalpha() for c in _tail)
                      or _entropy_value(_tail)):
            return True
        # Every following segment, not just the next one:
        # auth0-prod-abcdefgh / oauth2-eu-xqzwkjmp carry the
        # entropy tail after a descriptive segment (B4-R44).
        for _next in _raw_segs[_i + 1:]:
            if ((_next.isalpha() and _entropy_value(_next))
                    or (len(_next) >= 6
                        and any(c.isdigit() for c in _next)
                        and any(c.isalpha() for c in _next))):
                return True
    # Hyphen prose value (B4-R44): password-banana(-ok) is a
    # value after a value-bearing subject, however many trailing
    # segments follow; password-manager/policy/reset are benign
    # subjects and stay legit.
    for _i, _seg in enumerate(_segs0[:-1]):
        if _seg in _PROSE_SUBJECTS:
            _next = _segs0[_i + 1]
            # Short tails stay below credential shape for
            # non-password subjects (token-abc baseline legit);
            # password-family hyphen values reject from 3 chars.
            _min = 3 if _seg in ("password", "passwd",
                                 "passphrase", "passcode",
                                 "pwd", "pin", "otp") else 4
            if (_next.isalpha() and len(_next) >= _min
                    and not _is_descriptive(_next)
                    and _next not in _PROSE_SUBJECT_BENIGN.get(
                        _seg, ())):
                return True
    # Descriptive compound weak tail (B4-R54): subject +
    # descriptive segment + weak-concrete/entropy tail is a
    # bound value (password-vault-banana), judged by the
    # same weak-value source as prose/glued shapes;
    # descriptive/digit tails stay legit (key-rotation-
    # secret, password-vault-12345678).
    for _i, _seg in enumerate(_segs0[:-2]):
        if _seg in _PROSE_SUBJECTS and \
                _is_descriptive(_segs0[_i + 1]) and \
                _segs0[_i + 1] not in _FILLER_NOUNS:
            for _tail in _segs0[_i + 2:]:
                if _tail in _WEAK_CONCRETE or \
                        _tail in _WEAK_VALUES or \
                        _tail_entropy_segment(_tail):
                    return True
    for folded in (text, _leet_fold_digit_preserving(text)):
        fcompact = re.sub(r"[^a-z0-9]", "", folded.lower())
        fcore = fcompact.rstrip("0123456789")
        if (fcore in _CREDENTIAL_WORDS and fcore != "word"
                and len(fcompact) - len(fcore) >= 2):
            return True
        # Short-segment obfuscation (t0.k3.n-abcdefgh, pa.ss-...,
        # x.t0.k3.n-12345678) gets the compact check with no
        # digit-tail requirement (B4-R29); every ref-shaped form
        # gets the digit-tail rule ungated.
        short = sum(1 for seg in _segments(folded)
                    if len(seg) <= 2)
        # Obfuscation signal, segment-count independent (B4-R36):
        # a credential occurrence in the joined skeleton that is
        # separator-split in the folded form (se.cret, toke.n,
        # coo.kie) or leet-manufactured (absent from the raw
        # compact) is obfuscated however many short segments it
        # has. Dictionary occurrences are benign-covered and do
        # not count (pass.iflora, m0nkey, auth0).
        raw_compact = re.sub(r"[^a-z0-9]", "", text.lower())
        obfuscated = short >= 2
        if not obfuscated:
            # Segment offsets in compact coordinates: an
            # occurrence starting at a segment that is itself a
            # credential word is plain (secret-sauce, where
            # "secrets" is manufactured by the next segment's
            # initial), not separator-split (se.cret).
            seg_starts = {}
            _off = 0
            for _seg in _segments(folded):
                seg_starts[_off] = _seg
                _off += len(_seg)
            for word in _CREDENTIAL_WORDS - {"word", "pw"}:
                idx = fcompact.find(word)
                while idx >= 0:
                    plain_segment = seg_starts.get(idx) in \
                        _CREDENTIAL_WORDS
                    # Manufactured plural across a segment
                    # boundary (monkey-sky -> keys, secret-sauce
                    # -> secrets): the credential stem inside
                    # its dictionary segment is benign-covered,
                    # the next segment initial is not
                    # obfuscation.
                    _seg_start = max(
                        (st for st in seg_starts if st <= idx),
                        default=0)
                    _seg_end = _seg_start + len(
                        seg_starts.get(_seg_start, ""))
                    _manufactured = (
                        idx + len(word) > _seg_end
                        and word[:_seg_end - idx]
                        in _CREDENTIAL_WORDS
                        and _benign_covered(
                            fcompact, idx, _seg_end))
                    if not _manufactured and not _benign_covered(
                            fcompact, idx, idx + len(word)) and (
                            word not in raw_compact
                            or (word not in folded.lower()
                                and not plain_segment)):
                        obfuscated = True
                        break
                    idx = fcompact.find(word, idx + 1)
                if obfuscated:
                    break
        if _compact_credential(
                fcompact, obfuscated=obfuscated,
                boundaries=_segment_boundaries(
                    _segments(folded))):
            return True
    segments = _segments(text)
    digit_present = any(c.isdigit() for c in text)
    # Precomputed so per-segment checks stay O(n) on unbounded
    # discarded values (entropy suffix / other-segment digits).
    long_from = [False] * (len(segments) + 1)
    for j in range(len(segments) - 1, -1, -1):
        long_from[j] = long_from[j + 1] or len(segments[j]) >= 8
    digit_segments = sum(
        1 for seg in segments if any(c.isdigit() for c in seg))
    if len(segments) == 1:
        core = segments[0].rstrip("0123456789")
        if core in _CREDENTIAL_WORDS and core not in (
                "word", "auth", "oauth", "token", "tokens",
                "secret", "secrets"):
            return True  # bare credential word as the whole ref
    for i, seg in enumerate(segments):
        if seg.isdigit():
            continue  # pure-digit segment carries no credential word
        stripped = seg.rstrip("0123456789")
        digit_suffix = len(seg) - len(stripped)
        # CamelCase pair with digits glued to "key":
        # apiKey12345678 segments to api + key12345678.
        pair = (seg in ("api", "private", "access", "secret",
                        "auth", "master", "signing", "encryption",
                        "session")
                and i + 1 < len(segments)
                and segments[i + 1].rstrip("0123456789") == "key")
        entropy_suffix = long_from[i + 2 if pair else i + 1]
        # Descriptive/morphology core segment (sessioncookie,
        # tokenizer, secretary, keylogger, passwordvault):
        # the credential substring is formation, not glue;
        # digit/entropy tails are judged by the shape layer.
        _subject_final_digit = seg.rstrip(
            "0123456789").endswith((
                "token", "secret", "cookie", "credential",
                "bearer", "session", "oauth")) and \
            seg.rstrip("0123456789") not in (
                "sessioncookie", "bearertoken",
                "credentials") and (
                digit_present or entropy_suffix)
        if not pair and not _subject_final_digit \
                and len(seg) <= 128 and any(
                (_descriptive_core(seg[:_i])
                 or _digit_core_ok(seg[:_i]))
                and (not seg[_i:] or seg[_i:].isdigit()
                     or re.fullmatch(r"[oieastb269]+",
                                     seg[_i:]))
                for _i in range(3, len(seg) + 1)
                if seg[:_i].isalpha()):
            continue
        if (not pair and stripped not in _CREDENTIAL_WORDS
                and not any(hint in seg for hint in (
                    "key", "pass", "auth", "cred", "token", "secret",
                    "pwd", "bearer", "session", "cookie",
                    "credential", "apikey"))):
            continue  # no credential substring/glue possible
        if _GLUED_CREDENTIAL_RE.search(seg):
            return True
        if pair and (digit_present or entropy_suffix):
            return True
        if stripped in _CREDENTIAL_WORDS:
            if seg == stripped:
                if digit_present or entropy_suffix:
                    return True
            elif digit_suffix >= 2:
                # accesskey12345678, pwd12345678, key12345678.
                # A single trailing digit is a version/name
                # suffix (Auth0, OAuth2), not a credential.
                return True
        if digit_present or entropy_suffix:
            for word in _CREDENTIAL_SUBSTRINGS:
                start = 0
                while True:
                    idx = seg.find(word, start)
                    if idx < 0:
                        break
                    if seg == word + word[-1] \
                            and not entropy_suffix:
                        start = idx + 1
                        continue  # secrett typo (B4-R45)
                    if not _benign_covered_any(
                            seg, idx, idx + len(word)):
                        return True
                    start = idx + 1
        # Short credential words glued to a one-letter/digit affix
        # or a short prefix: mykey, xpassx, userpass, dbpass,
        # xauthx, auth1, keya, passw, 1key (B4-R1). Benign
        # compounds (monkey/keyboard/passage/author/credit/Auth0)
        # stay clean; a lone version suffix (auth1 with no other
        # digits anywhere) is a name, not a credential.
        core = seg.strip("0123456789")
        other_digits = digit_segments > (
            1 if any(c.isdigit() for c in seg) else 0)
        def _glue(w):
            # Dictionary-aware, no affix-length bound (B4-R25):
            # passerby/credenza/donkey occurrences are covered by
            # their dictionary word; passabcdefg / keygen /
            # authorpass occurrences are not, at any affix length.
            idx = core.find(w)
            while idx >= 0:
                # Cover on core, on the full segment (myauth0:
                # auth is covered by auth0 in the segment, not
                # in the digit-stripped core), or leet-folded
                # (m0nkey/c0mpass), B4-R45.
                if (_benign_covered_any(core, idx, idx + len(w))
                        or _benign_covered_any(
                            seg, seg.find(core) + idx,
                            seg.find(core) + idx + len(w))):
                    idx = core.find(w, idx + 1)
                    continue
                return True
            return False
        short_glue = any(_glue(w)
                         for w in ("key", "pass", "auth", "cred"))
        if (seg not in ("auth0", "auth2", "oauth2")
                and core not in _BENIGN_SHORT
                and short_glue
                and (other_digits or entropy_suffix
                     or digit_suffix >= 2
                     or (digit_present and len(segments) > 1))):
            return True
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


_WEAK_VALUES = {"hunter2", "password", "password123", "letmein",
                "changeme", "secret123", "token123", "qwerty",
                "qwerty123", "admin123", "welcome1", "welcome123"}
_PROSE_BENIGN = {"manager", "management", "count", "quota",
                 "limit", "remaining", "reset", "sync", "provider",
                 "status", "policy", "rotation", "expiry", "length",
                 "strength", "recovery", "manager123", "refresh",
                 "scheduled", "budget", "exceeded", "review",
                 "meeting", "notes", "board", "metrics",
                 "improved", "service", "degraded", "santa",
                 "gift", "exchange", "chars"}
# Benign prose values after a credential word (B4-R33): status
# words and credential words themselves ("token expired",
# "password required", "bearer token required") are notes, not
# credential material, bare-final included.
_PROSE_BENIGN_FINAL = _PROSE_BENIGN | {
    "expired", "required", "failed", "revoked", "changed",
    "rotated", "updated", "invalid", "missing", "enabled",
    "disabled", "locked", "unlocked", "verified", "pending",
    "approved", "denied", "error", "errors", "warning",
    "check", "checks", "audit", "history", "settings",
    "configuration", "config", "setup", "created", "deleted",
    "usage", "used", "available", "unavailable", "active",
    "inactive", "suspended", "blocked", "allowed", "support",
    "supported", "authentication", "authorization", "scanning",
    "ok", "okay", "yes", "no", "true", "false", "on", "off",
    "token", "secret", "password", "auth", "key", "credential",
    "bearer", "session", "cookie", "login", "account", "user",
    "reset", "recovery", "change", "update", "expiry",
    "expiration", "lifetime", "scope", "scopes", "type",
    "format", "header", "headers", "field", "fields", "value",
    "values", "name", "names", "id", "ids", "count", "total",
    "hint", "hints", "question", "questions", "answer",
    "answers", "visibility", "visible", "hidden", "shown",
    # Metric/status nouns after a credential word are prose
    # subjects, not values (B4-R41): auth latency/memory/
    # network/database/throughput, token latency, secret
    # inventory.
    "latency", "memory", "network", "database", "throughput",
    "inventory", "health", "healthy", "performance", "traffic",
    "bandwidth", "uptime", "downtime", "capacity",
    "utilization", "storage", "disk", "cpu", "queue", "load",
    "connections", "requests", "response", "rate", "rates",
    "complete", "improved", "degraded", "high", "low",
    # Process/status nouns and adjectives (B4-R44): session
    # timeout, auth flow, cookie consent, password will expire,
    # token valid, apikey rotation.
    "timeout", "duration", "interval", "window", "threshold",
    "flow", "flows", "consent", "insight", "expire", "expires",
    "expiring", "will", "valid", "new", "old", "current",
    "previous", "primary", "secondary", "main", "default",
    "manual", "automatic", "daily", "weekly", "monthly",
    "maximum", "minimum", "average", "peak", "dashboard",
    "number", "numbers", "down", "up", "refreshed", "report",
    "document", "schedule", "note", "layout", "attempts",
    "attempt", "failures", "failure", "requests", "request",
    "age", "gift", "exchange", "party", "ceremony", "book",
    "recipe", "sauce", "ring", "open", "ready", "sent",
    "posted", "today", "yesterday", "tomorrow", "successfully",
    "again", "now", "soon", "twice", "once", "please",
    "thanks"}
# Value-bearing prose subjects (B4-R44): a dictionary value after
# any of these is disclosed material, trailing words or not;
# benign status/metric values above stay legit for every subject.
_PROSE_SUBJECTS = {
    "password", "passwd", "passphrase", "passcode", "pwd",
    "pin", "otp", "token", "secret", "credential", "credentials",
    "bearer", "key", "auth", "apikey", "pass", "cred", "session",
    "cookie", "oauth"}
# Subject-specific benign values (idioms): secret sauce, token
# ring. Not benign after other subjects (password sauce rejects).
_PROSE_SUBJECT_BENIGN = {"secret": {"sauce"},
                         "token": {"ring"},
                         "key": {"ring"}}
# Descriptive word-class (B4-R48/R49): a token after a credential
# subject is descriptive when it is a status/metric/process noun
# or adjective -- recognized by English derivational morphology
# (-tion/-ing/-ment/-ity/-ence/-age/-ure/-ed/-ly...) plus the
# security-domain noun class below -- not by enumerating phrases.
# Concrete dictionary nouns (banana/mango/zebra) match neither and
# stay value-shaped after a subject.
_DESCRIPTIVE_NOUNS = {
    "entropy", "cache", "hit", "success", "engine", "breach",
    "lease", "claim", "claims", "failover", "algorithm", "vault",
    "version", "region", "issuer", "url", "endpoint", "schedule",
    "html", "http", "https", "css", "dns", "vpn", "tls",
    "complexity", "rule", "rules", "garden", "recipe", "bucket",
    "audience", "subject", "issuer", "provider", "service",
    "window", "bucket", "quota", "budget", "santa", "sauce",
    "ring", "too", "very", "short", "long", "weak", "strong",
    "day", "days", "hour", "hours", "minute", "minutes",
    "second", "seconds", "week", "weeks", "month", "months",
    "year", "years", "today", "tomorrow", "yesterday",
    "response", "time", "log", "logs", "note", "notes", "rate",
    "count", "level", "score", "health", "state", "mode", "type",
    "kind", "name", "status", "latency", "memory", "network",
    "database", "throughput", "inventory", "policy", "manager",
    "rotation", "refresh", "expiry", "reset", "garden",
    # UI/process noun class (cookie consent banner, auth flow).
    "banner", "consent", "dialog", "prompt", "notice",
    "warning", "timeout", "flow", "insight", "length",
    # Document/process nouns (key-rotation-report,
    # token usage report): descriptive compound tails.
    "report", "document", "page", "ticket", "meter", "book",
    "party", "ceremony", "mismatch", "depth", "link", "email",
    "diagram", "review", "settings", "usage", "support",
    "account", "customer", "client", "tenant", "workspace",
    "project", "agent", "user", "team", "layout", "gift",
    "exchange", "attempts", "attempt", "failures", "failure",
    "requests", "request", "down", "up", "open", "ready",
    "sent", "posted", "today", "yesterday", "tomorrow",
    "successfully", "again", "now", "soon", "twice", "once",
    "please", "thanks", "clearwater", "instructions",
    "warning", "timeout", "consent", "banner", "garden",
    "bucket", "window", "recipe", "sauce", "ring",
    # Document/process/infrastructure noun class: the same
    # descriptive tail class as report/schedule/policy,
    # judged subject-independently (api-key-overview and
    # secret-key-overview are the same shape, B4-R54-R1-R1).
    "overview", "summary", "guide", "guidelines", "manual",
    "handbook", "workbook", "playbook", "runbook", "roadmap",
    "blueprint", "flowchart", "worksheet", "spreadsheet",
    "newsletter", "logbook", "registry", "catalog", "catalogue",
    "directory", "index", "snapshot", "checkpoint", "milestone",
    "deadline", "agenda", "itinerary", "roster", "ledger",
    "record", "records", "analysis", "analytics", "statistics",
    "forecast", "estimate", "calendar", "timeline", "checklist",
    "memo", "letter", "bulletin", "journal", "form", "template",
    "example", "sample", "course", "lesson", "workshop",
    "seminar", "event", "campaign", "launch", "release",
    "upgrade", "invoice", "receipt", "contract", "license",
    "certificate", "permit", "approval", "date", "list",
    "platform", "system", "gateway", "server", "host", "node",
    "cluster", "zone", "domain", "router", "switch", "bridge",
    "firewall", "proxy", "tunnel", "channel", "stream",
    "pipeline", "workflow", "process", "task", "job", "batch",
    "script", "program", "software", "hardware", "monitor",
    "tracker", "planner", "organizer", "watcher", "listener",
    "handler", "controller", "processor", "worker", "operator",
    "administrator", "analyst", "specialist", "engineer",
    "developer", "designer", "builder", "creator", "editor",
    "writer", "reader", "generator", "validator", "verifier",
    "scanner", "printer", "sensor", "gauge", "alarm", "alert",
    "dashboard", "portal", "console", "archive", "backup",
    "uptime", "downtime", "capacity", "utilization", "bandwidth",
    "traffic", "performance", "storage", "disk", "cpu", "load",
    "queue", "connections", "response", "health", "healthy",
    # Document-part class (B4-R54-R1-R1-R1): the same
    # descriptive tail class as report/schedule/policy,
    # judged subject-independently; document-book compounds
    # (handbook/guidebook/runbook/playbook/logbook/workbook)
    # and product-book names stay descriptive phrases, while
    # concrete book compounds (notebook/textbook/...) bind
    # as values in _bound_concrete.
    "appendix", "chapter", "paragraph", "preface", "prologue",
    "epilogue", "addendum", "errata", "corrigendum", "annex",
    "exhibit", "brief", "digest", "dossier", "almanac",
    "gazette", "compendium", "pamphlet", "section", "footnote",
    "endnote", "bibliography", "glossary", "contents",
    "foreword", "afterword", "introduction", "conclusion",
    "abstract", "volume", "chart", "club", "movie",
    "comparison", "guidebook", "facebook", "macbook", "center",
    "chromebook", "netbook", "ebook"}
_DESCRIPTIVE_SUFFIXES = (
    "tion", "sion", "ing", "ment", "ness", "ity", "ance", "ence",
    "age", "ure", "ed", "ly", "ful", "less", "ship", "dom",
    "ism", "ist", "ical", "ive", "ous", "ial", "ments", "tions",
    "ary", "ery", "ory", "ics", "sis", "ency", "ancy", "hood",
    "ations", "itions", "utions", "sions", "ships", "doms",
    "hoods", "fulness", "lessness", "ability", "ibility",
    "ivity", "osity", "ology", "ography", "ometry", "onomy",
    "logue", "endum", "ette", "ium", "graph", "tude", "th",
    "ght", "ume")
# Compound descriptive cores: handbook/checklist/timeline/
# overview/roadmap/flowchart/worksheet/newsletter/checkpoint/
# workflow/pipeline/software/database are descriptive by
# formation, whatever the prefix.
_DESCRIPTIVE_COMPOUND_CORES = (
    "book", "list", "line", "view", "map", "chart", "sheet",
    "letter", "point", "flow", "ware", "page", "guide",
    "manual", "report", "note", "base", "name", "work",
    "board", "port", "gate", "path", "road", "door", "light",
    "store", "file", "card", "lock", "pair", "log", "stroke",
    "frame", "word", "sight", "punch", "west", "chain",
    "stone", "ring", "pad", "hole", "way", "down", "age")
# Filler nouns denote the credential material itself: subject +
# filler + value is a disclosure however the filler is spelled
# (value/code/word/string/text/phrase/payload class, B4-R48).
_FILLER_NOUNS = {"value", "code", "word", "string", "text",
                 "phrase", "payload", "data", "content",
                 "thing", "stuff", "item", "field", "entry"}
# Metric nouns bind a numeric value descriptively (token
# count is 42, auth latency is 120ms, secret version is 3):
# the number is a measurement, not credential material.
_METRIC_NOUNS = {"count", "length", "version", "latency",
                 "timeout", "duration", "usage", "queue",
                 "depth", "rate", "level", "score", "health",
                 "status", "expiry", "lifetime", "size",
                 "total", "number", "amount", "ratio",
                 "percent", "percentage", "age", "budget",
                 "quota", "limit", "remaining", "strength",
                 "entropy", "interval", "window", "threshold",
                 "attempts", "attempt", "failures", "failure",
                 "errors", "requests", "request", "connections",
                 "throughput", "refresh", "reset", "expiry",
                 "age", "days", "hours", "minutes", "seconds",
                 "uptime", "downtime", "capacity", "utilization",
                 "bandwidth", "traffic", "performance", "storage",
                 "disk", "cpu", "load", "memory", "network",
                 "database", "inventory", "health", "queue",
                 # Plain metric-noun class (B4-R56-R1-R1-R1):
                 # dimension/quantity nouns bind a numeric
                 # value descriptively like count/latency.
                 "width", "weight", "wavelength", "volume",
                 "recall", "mass", "height", "breadth",
                 "amplitude", "altitude", "dimension",
                 "diameter", "radius", "circumference", "area",
                 "perimeter", "density", "pressure",
                 "temperature", "humidity", "velocity",
                 "acceleration", "frequency", "voltage",
                 "current", "resistance", "power", "energy",
                 "force", "torque", "angle", "distance",
                 "speed", "depth", "latitude", "longitude",
                 "magnitude", "precision", "accuracy",
                 "rating", "rank", "percentile"}


_NEAR_CREDENTIAL_WORDS = (
    "token", "secret", "password", "passwd", "passphrase",
    "passcode", "passkey", "apikey", "credential", "bearer",
    "session", "cookie", "privatekey", "accesskey",
    "secretkey", "authkey", "masterkey")


def _near_credential_word(word):
    """Edit-distance-1/transposition near a credential word,
    linear-time (assword/crodential/possword lookalikes)."""
    if word in ("credential", "credentials", "authorization",
                "authentication"):
        return False
    for cand in _NEAR_CREDENTIAL_WORDS:
        if abs(len(word) - len(cand)) > 1:
            continue
        if len(word) == len(cand):
            diff = [i for i, (a, b) in enumerate(
                zip(word, cand)) if a != b]
            if len(diff) <= 1:
                return True
            if len(diff) == 2 and diff[1] == diff[0] + 1 \
                    and word[diff[0]] == cand[diff[1]] \
                    and word[diff[1]] == cand[diff[0]]:
                return True
        else:
            short, long = (word, cand) if len(word) < len(cand) \
                else (cand, word)
            i = j = skipped = 0
            while i < len(short) and j < len(long):
                if short[i] == long[j]:
                    i += 1
                    j += 1
                elif not skipped:
                    skipped = 1
                    j += 1
                else:
                    break
            else:
                return True
    return False


def _is_descriptive(word):
    word = word.lower().strip(".,;:!?\"'()[]{}<>")
    if not word or not word.isalpha():
        return False
    if word in _PROSE_BENIGN_FINAL or word in _DESCRIPTIVE_NOUNS \
            or word in _METRIC_NOUNS \
            or word in _ID_CORES:
        return True
    if word in _CREDENTIAL_WORDS:
        return True
    # Weak/bound/filler concrete nouns are values in bound
    # position, never descriptive by suffix/compound shape
    # (hunter, tiger, banner, garden, window stay bound).
    if word in _WEAK_CONCRETE or word in _WEAK_VALUES \
            or word in _BOUND_CONCRETE_NOUNS \
            or word in _FILLER_NOUNS:
        return word in _DESCRIPTIVE_NOUNS
    if _near_credential_word(word):
        return False  # near-credential lookalike (assword)
    if len(word) >= 5 and word.endswith(_DESCRIPTIVE_SUFFIXES):
        return True
    # Document-part form class: -matter / -enda / -alia /
    # -ophon compounds are descriptive tails whatever the
    # prefix (frontmatter, backmatter, addenda, corrigenda,
    # marginalia, colophon, antiphon).
    if len(word) >= 7 and word.endswith(
            ("matter", "enda", "anda", "alia", "ophon",
             "iphon")) \
            and word != "siphon":
        return True
    # Infrastructure compound form: an abbrev/ordinary prefix
    # plus an infrastructure second element is descriptive
    # (dbserver, webserver, mailserver, datacenter), judged
    # by the second element, not the prefix list.
    for _core in ("server", "center", "centre", "host",
                  "node", "cluster", "gateway", "router",
                  "switch", "bridge", "firewall", "proxy",
                  "tunnel", "channel", "stream", "pipeline",
                  "workflow", "platform", "database",
                  "network", "storage"):
        if word.endswith(_core) and len(word) > len(_core) + 1:
            _prefix = word[:-len(_core)]
            if _prefix.isalpha() and _prefix not in \
                    _WEAK_CONCRETE and _prefix not in \
                    _BOUND_CONCRETE_NOUNS:
                return True
    return len(word) >= 7 and word.endswith(
        _DESCRIPTIVE_COMPOUND_CORES)


def _entropy_value(val):
    """Entropy-shaped prose value (xqzwkjmp, abcdefgh): >=6 alnum,
    no dictionary morphology. Words with common English suffixes
    and a vowel (scanning, enabled, hunter) are dictionary
    material, not entropy (B4-R33)."""
    core = re.sub(r"[^A-Za-z0-9]", "", val)
    if len(core) < 6 or not core.isalnum():
        return False
    low = core.lower()
    if low in _PROSE_BENIGN_FINAL or low in _BENIGN_DICTIONARY:
        return False
    if any(c in "aeiou" for c in low) and low.endswith((
            "ing", "ed", "tion", "sion", "ness", "ment", "able",
            "ible", "ous", "ive", "ity", "ies", "ers", "est",
            "ly", "al", "er", "or", "ic", "um", "us")):
        return False
    # Word-class, not enumerated lists (B4-R41): dictionary
    # material (latency, memory, network, database, throughput,
    # inventory) has vowels, common English bigrams and no long
    # sequential run; entropy material (abcdefgh, xqzwkjmp,
    # asdfghjk) fails at least one. Digit-bearing values are
    # handled by the caller.
    if not any(c in "aeiou" for c in low):
        return True
    run = 1
    for a, b in zip(low, low[1:]):
        run = run + 1 if abs(ord(b) - ord(a)) == 1 else 1
        if run >= 5:
            return True
    cluster = max((len(m) for m in re.findall(
        r"[^aeiou]+", low)), default=0)
    if cluster >= 5:
        return True
    common = {
        "th", "he", "in", "er", "an", "re", "on", "at", "en",
        "nd", "ti", "es", "or", "te", "of", "ed", "is", "it",
        "al", "ar", "st", "to", "nt", "ng", "se", "ha", "as",
        "ou", "io", "le", "ve", "co", "me", "de", "hi", "ri",
        "ro", "ic", "ne", "ea", "ra", "ce", "li", "ch", "ll",
        "be", "ma", "si", "om", "ur", "ca", "el", "ta", "la",
        "ns", "di", "fo", "ho", "pe", "ec", "pr", "no", "ct",
        "us", "ac", "ot", "il", "tr", "ly", "nc", "et", "ut",
        "ss", "so", "rs", "un", "lo", "wa", "ge", "ie", "wh",
        "ki", "ex", "ow", "ad", "ol", "rt", "po", "we", "na",
        "ul", "ni", "ts", "mo", "pa", "im", "mi", "ai", "sh",
        "ir", "su", "id", "os", "iv", "ia", "am", "fi", "ci",
        "vi", "pl", "tu", "ev", "ld", "fa", "cy", "ry", "tw",
        "rk", "nv", "gh", "do", "bl", "ag", "sa", "em", "mp"}
    bigrams = [low[i:i + 2] for i in range(len(low) - 1)]
    if bigrams and sum(b in common for b in bigrams) * 2 \
            >= len(bigrams):
        return False
    return True


# Shape-based tail/binding layer (B4-R51-R1..R57-R1): every
# word segment, on every separator and entry path, is judged
# by the shape of its tail -- entropy, weak, digit, concrete,
# descriptive, sequential -- not by enumerated word classes.
# A descriptive/digit/sequential tail is an id/descriptive
# ref (monkey-schedule, monkey-00000000,
# password-vault-abcdefgh, session-cookie-report); an
# entropy/weak tail is material after any word
# (ladder-xqzwkjmp, monkey-qwerty, ladder-banana); a concrete
# tail is material after a credential/morphology/descriptive
# subject (api-key-window, keychain-banana,
# password-vault-window) and ordinary after an ordinary word
# (ladder-window). Glued tails get the same judgment
# (monkey123, monkey9f3k2m8x, bananaxqzwkjmp,
# credential12345678), with descriptive/account/morphology
# cores keeping their id shape (account12345678,
# keychain12345678, credentials12345678).
_ID_CORES = {
    "account", "customer", "client", "tenant", "workspace",
    "project", "agent", "user", "team", "alpha", "beta",
    "prod", "dev", "test", "main", "primary", "secondary",
    "default", "service", "provider", "region", "cluster",
    "node", "server", "host", "instance", "environment",
    "production", "development", "staging", "manager",
    "policy", "report", "schedule", "document", "settings",
    "note", "notes", "layout", "status", "version", "count",
    "budget", "quota", "limit", "remaining", "refresh",
    "rotation", "expiry", "length", "strength", "recovery",
    "review", "meeting", "board", "metrics", "latency",
    "memory", "network", "database", "throughput",
    "inventory", "health", "performance", "traffic",
    "bandwidth", "uptime", "downtime", "capacity",
    "utilization", "storage", "disk", "queue", "load",
    "connections", "requests", "response", "rate", "timeout",
    "duration", "interval", "threshold", "attempts",
    "failures", "errors", "audience", "subject", "issuer",
    "endpoint", "url", "vault", "scanning", "signing",
    "consent", "configuration", "config", "setup", "usage",
    "support", "dashboard", "portal", "console", "platform",
    "system", "gateway", "engine", "cache", "backup",
    "archive"}
_DESCRIPTIVE_SUFFIX_CORE = (
    "tion", "sion", "ment", "ness", "ity", "ance", "ence",
    "age", "ure", "ing", "ed", "ly", "ful", "less", "ship",
    "dom", "ism", "ist", "ical", "ive", "ous", "ial", "ments",
    "tions")
_TWO_SEG_SUBJECTS = {
    ("api", "key"), ("pass", "word"), ("pass", "phrase"),
    ("pass", "code"), ("pass", "key"), ("secret", "key"),
    ("private", "key"), ("access", "key"), ("auth", "key"),
    ("master", "key"), ("signing", "key"),
    ("encryption", "key"), ("session", "key"),
    ("access", "token"), ("refresh", "token"),
    ("auth", "token"), ("id", "token"), ("client", "secret")}
_LAYOUT_WORDS = {"qwerty", "qwertyuiop", "asdfgh", "asdfghjkl",
                 "zxcvbn", "zxcvbnm"}


def _weak_word(seg):
    return seg in _WEAK_CONCRETE or seg in _WEAK_VALUES


def _version_tail(seg):
    """Version/status tail shape (v2/final/draft/2026/rc1/
    beta): a descriptive tail whatever the head, judged by
    form, not by head enumeration (B4-R54-R1-R1-R1)."""
    return bool(re.fullmatch(
        r"v\d+|r\d+|rc\d+|q[1-4]|(?:19|20)\d\d|final|draft|"
        r"beta|alpha|stable|latest|release|preview", seg))


def _weekday(seg):
    return seg in ("monday", "tuesday", "wednesday",
                   "thursday", "friday", "saturday", "sunday")


def _id_core_shape(seg):
    """Short id core shape (uid/sid/ref/ace and the -id
    abbreviation family): an identifier core, so a glued
    digit tail is an id, not material (B4-R55-R1-R1-R1)."""
    return seg in _ID_CORES or seg in ("ref", "ace") or (
        len(seg) <= 5 and seg.endswith("id")
        and seg.isalpha())


def _bound_book(seg):
    """Concrete book compound (notebook/sketchbook/cookbook/
    textbook/passbook/...): a concrete object noun in bound
    position, like window/garden, on every path. Document-
    book compounds (handbook/guidebook/runbook/playbook/
    logbook/workbook) and product-book names are descriptive
    nouns and stay phrases (B4-R52-R1-R1-R1)."""
    return (seg.isalpha() and len(seg) > 4
            and seg.endswith("book")
            and seg not in _DESCRIPTIVE_NOUNS)


def _descriptive_tail(seg):
    if _version_tail(seg) or _weekday(seg):
        return True
    return (seg.isalpha()
            and (_is_descriptive(seg)
                 or _descriptive_core(seg))
            and not _weak_word(seg)
            and not _bound_book(seg)
            and not _tail_entropy_segment(seg))


def _concrete_tail(seg):
    return (seg.isalpha() and len(seg) >= 3
            and not _descriptive_tail(seg)
            and not _sequential_alpha(seg)
            and not _tail_entropy_segment(seg)
            and seg not in _CREDENTIAL_WORDS)


_BOUND_CONCRETE_NOUNS = {
    "window", "recipe", "sauce", "ring", "santa", "garden",
    "banner", "bucket", "compass"}
# Document-genre book compounds: descriptive tail after a
# compound credential subject (secret-key-yearbook), bound
# value after a single subject (secret-yearbook). Concrete
# book compounds (notebook/storybook/...) stay bound on
# every path.
_DOCUMENT_BOOKS = {
    "yearbook", "scrapbook", "textbook", "sketchbook",
    "cookbook", "phonebook", "guestbook", "audiobook",
    "flipbook", "lookbook"}
# Idiom bound nouns keep a descriptive/digit trail phrase
# (secret-window-report, secret-window-12345678,
# secret-santa-12345678); concrete-object bound nouns
# (compass, book compounds) do not: a digit/sequential/
# descriptive trail after them is a swallowed value.
_IDIOM_BOUND_NOUNS = {
    "window", "recipe", "sauce", "ring", "santa"}


def _bound_concrete(seg):
    """Concrete bound value: a weak/concrete tail, or a
    descriptive-list concrete noun (window/recipe/sauce/
    ring/santa) in bound position -- descriptive as a
    compound tail (auth window, ladder-window), a value
    when bound (api-key-window, secret value value window,
    token count is 42 window)."""
    return _weak_word(seg) or _concrete_tail(seg) or \
        seg in _BOUND_CONCRETE_NOUNS or _bound_book(seg)


_PHRASE_NOUNS = {"party", "text", "notes", "note", "book",
                 "gift", "exchange", "club", "chart", "guide",
                 "movie", "comparison"}


def _phrase_trail_ok(tokens):
    """Ordinary sentence/phrase trail after a bound head
    (B4-R52-R1-R1-R1): a copula clause (is a book/movie,
    was lovely/fun), a weekday clause (on friday/monday),
    or a descriptive noun compound (book club, comparison
    chart/guide), with descriptive phrase material before
    the marker. A digit/sequential/entropy/weak/bound/
    filler/material token in the trail is a swallowed
    value, not phrase material (secret window abcdefgh/
    12345678 reject, secret garden is a book accepts)."""
    if not tokens or tokens in (["ok"], ["okay"]):
        return False
    def _phrase_word(t):
        return (_descriptive_tail(t) or t in _PHRASE_NOUNS) \
            and not _weak_word(t) \
            and t not in _BOUND_CONCRETE_NOUNS \
            and not _bound_book(t) \
            and t not in _FILLER_NOUNS
    def _ordinary(t):
        return (t.isalpha() and len(t) >= 2
                and t not in _FILLER_NOUNS
                and t not in _PROSE_SUBJECTS
                and t not in _BOUND_CONCRETE_NOUNS
                and not _bound_book(t)
                and not _tail_entropy_segment(t))
    for k, t in enumerate(tokens):
        if t in ("is", "are", "was", "were"):
            if not all(_phrase_word(x) for x in tokens[:k]):
                return False
            rest = tokens[k + 1:]
            if len(rest) >= 2 and rest[0] in ("a", "an", "the"):
                return all(_ordinary(x) and not _weak_word(x)
                           for x in rest[1:])
            return bool(rest) and all(
                _ordinary(x) and (not _weak_word(x)
                                  or x.endswith("ly"))
                for x in rest)
    if len(tokens) >= 2 and tokens[-2] == "on" \
            and _weekday(tokens[-1]):
        return all(_phrase_word(x) for x in tokens[:-2])
    return all(_phrase_word(x) for x in tokens)


def _morphology_word(seg):
    # Subject compounds (password, passcode, passphrase,
    # passkey) are credential subjects, not morphology heads:
    # password recipe book is a descriptive phrase, not a
    # morphology head binding a bound tail.
    if seg in _CREDENTIAL_WORDS:
        return False
    if seg == "keyword":
        return True
    for word in ("key", "pass", "auth", "cred", "pin", "otp"):
        if seg.startswith(word) and \
                seg[len(word):] in _MORPHOLOGY_SUFFIXES and \
                seg[len(word):] not in _FILLER_NOUNS:
            return True
    return seg in ("keychain", "keyring", "keyboard",
                   "keystone", "keynote", "keypad", "keyhole",
                   "keyway", "passway", "passage", "passbook",
                   "passport", "keydown", "keylogger",
                   "authware", "credence", "passerby")


# Descriptive/morphology core formation (B4-R55-R1-R1 /
# R57-R1-R1): a glued segment is a descriptive core when it
# segments into a subject/descriptive/ordinary stem plus a
# descriptive, agent, derivational, or compound second
# element (tokenizer, sessioncookie, secretary, keylogger,
# passwordvault, credentialvault, tokenbudget, authsettings,
# accountmanager, accountschedule, systemvault,
# encryptionpolicy). Weak, bound, filler, entropy, truncated,
# and material-final second elements are glue/value, not
# formation (keybanana, secretgarden, keycode, keygen,
# apikey, secretkey, passcode). Digit-glued cores are the
# narrower class: a single descriptive/id noun, a morphology
# compound, or a credential stem plus descriptive/agent/
# derivational second element keeps id shape at any digit
# length (tokenizer12345678, sessioncookie12345678,
# keychain12345678, account12345678); an ordinary compound
# or concrete/weak/bound/dictionary word plus glued digits
# is credential shape (accountmanager12345678,
# ladder12345678, monkey12345678, banana12345678).
_SHORT_STEMS = ("key", "pass", "auth", "cred", "pin", "otp")
_LONG_SUBJECT_STEMS = (
    "password", "passphrase", "passcode", "passkey", "token",
    "secret", "session", "cookie", "bearer", "credential",
    "credentials", "oauth", "pwd", "apikey")
_ORDINARY_STEMS = {
    "account", "user", "admin", "service", "customer", "tenant",
    "project", "team", "agent", "system", "platform", "database",
    "network", "storage", "security", "identity", "api", "client",
    "access", "refresh", "private", "signing", "encryption",
    "public", "backup", "recovery", "activation", "license",
    "product", "application", "app", "device", "host", "server",
    "node", "cluster", "region", "zone", "domain", "environment",
    "production", "development", "staging", "primary",
    "secondary", "default", "main", "prod", "dev", "test",
    "alpha", "beta", "gamma", "delta", "omega", "ladder",
    "table", "pencil", "notebook", "silver", "window", "garden",
    "recipe", "santa", "ring", "sauce", "banner", "bucket",
    "monkey", "compass", "banana", "hunter", "mango", "zebra",
    "dragon", "shadow", "tiger", "author", "authority",
    "authentic", "credit", "credible", "creditor", "credo",
    "passion", "passenger", "passerby", "secretary",
    "secretariat", "secretion", "secretive", "tokenizer",
    "tokenism", "tokenization", "authentication",
    "authorization", "authenticator", "authorizer", "keylogger",
    "keychain", "keyboard", "passage", "passway", "authware",
    "credence", "sessioncookie", "bearertoken",
    "passwordmanager", "credentials", "credentialism",
    "credentialist", "passwordless", "passbook", "passport"}
_MATERIAL_FINALS = {
    "key", "code", "phrase", "password", "passcode",
    "passphrase", "passkey", "apikey", "privatekey", "accesskey",
    "secretkey", "authkey", "masterkey", "sessionkey",
    "signingkey", "encryptionkey", "pass", "auth", "cred",
    "pin", "otp", "pwd", "pswd", "pw"}
_SUBJECT_FINALS = {"token", "secret", "cookie", "credential",
                   "credentials", "bearer", "session", "oauth"}
_AGENT_SECONDS = {
    "logger", "holder", "keeper", "maker", "smith", "press",
    "click", "switch", "button", "light", "point", "line",
    "path", "road", "gate", "door", "stroke", "frame", "word",
    "sight", "punch", "west", "book", "port", "ware", "log",
    "pair", "chain", "board", "stone", "note", "ring", "pad",
    "hole", "way", "down", "age", "er", "or", "izer", "iser",
    "ator", "ariat", "ization", "isation", "ation", "ition",
    "ution", "ency", "ancy", "hood", "al", "ic", "ual", "eous",
    "ious", "ics", "sis", "ology", "ography", "ometry", "onomy",
    "osophy", "iatry", "ability", "ibility", "ivity", "osity",
    "fulness", "lessness", "ations", "itions", "utions",
    "sions", "ships", "doms", "hoods", "ary", "ery", "ory",
    "ism", "ist", "less", "ence", "ance", "ure", "ity", "ness",
    "ment", "ship", "dom", "ful", "able", "ible", "ive", "ous",
    "ical", "ial", "tion", "sion", "ing", "ed", "ly", "est",
    "ers", "ments", "tions", "logging", "head", "wheel",
    "setter", "stripe", "prick", "ball", "enger", "ion",
    "entic", "it", "erby", "orat", "ority", "entication", "balancer",
    "orization", "enticator", "orizer"}
_CONCRETE_SECONDS = {
    "ladder", "table", "pencil", "notebook", "silver", "store",
    "file", "card", "lock", "door", "gate", "road", "path",
    "line", "point", "light", "button", "switch", "click",
    "press", "smith", "maker", "keeper", "holder", "logger",
    "stroke", "frame", "word", "sight", "punch", "west", "book",
    "port", "ware", "log", "pair", "chain", "board", "stone",
    "note", "ring", "pad", "hole", "way", "down", "age", "ball",
    "head", "wheel", "setter", "stripe", "prick", "interest",
    "apple", "spinach", "opinion"} | _CONTAINER_SECONDS
_BOUND_SECONDS = {"window", "garden", "recipe", "santa", "ring",
                  "sauce", "bucket", "banner", "compass"}


def _second_element_class(right):
    if right in _WEAK_CONCRETE or right in _WEAK_VALUES:
        return "weak"
    if right in _BOUND_SECONDS or _bound_book(right):
        return "bound"
    if right in _FILLER_NOUNS:
        return "filler"
    if right in _MATERIAL_FINALS:
        return "material"
    if right in _SUBJECT_FINALS:
        return "subject"
    if _tail_entropy_segment(right):
        return "entropy"
    if right in _CONCRETE_SECONDS:
        return "concrete"
    if len(right) >= 5 and right.endswith(
            ("box", "bag", "sack", "case", "pack")):
        # Container compound form (toolbox, mailbox, inbox,
        # backpack, knapsack, handbag, briefcase): one
        # container class by form, not by noun list.
        return "concrete"
    if right in _AGENT_SECONDS:
        return "agent"
    if _is_descriptive(right) or right in _ID_CORES \
            or right in _DESCRIPTIVE_NOUNS \
            or right in _METRIC_NOUNS \
            or right in _PROSE_BENIGN_FINAL:
        return "descriptive"
    if right in _MORPHOLOGY_SUFFIXES:
        return "agent"
    return None


def _compound_splits(seg):
    splits = []
    for i in range(2, len(seg) - 1):
        left, right = seg[:i], seg[i:]
        if left in _SHORT_STEMS:
            kind = "short"
        elif left in _LONG_SUBJECT_STEMS:
            kind = "long"
        elif left in _ORDINARY_STEMS or left in _ID_CORES \
                or _is_descriptive(left) \
                or left in _BENIGN_DICTIONARY \
                or left in _WEAK_CONCRETE \
                or left in _BOUND_SECONDS \
                or (len(left) >= 3 and left.isalpha()
                    and any(c in "aeiou" for c in left)
                    and left not in _MATERIAL_FINALS
                    and left not in _SUBJECT_FINALS
                    and left not in _CREDENTIAL_WORDS
                    and not _tail_entropy_segment(left)
                    and not _near_credential_word(left)
                    and not left.startswith(
                        _SHORT_STEMS + _LONG_SUBJECT_STEMS)
                    and (right in _DESCRIPTIVE_NOUNS
                         or right in _METRIC_NOUNS
                         or right in _ID_CORES
                         or right in _CONTAINER_SECONDS)):
            # Ordinary stem by word shape, so infrastructure
            # compounds segment like descriptive compounds
            # (webserver/mailserver/fileserver/printserver/
            # datacenter/loadbalancer, B4-R54-R1-R1-R1).
            kind = "ordinary"
        else:
            continue
        cls = _second_element_class(right)
        if cls:
            splits.append((left, right, kind, cls))
    return splits


def _glued_value_split(seg):
    """Glued core + weak/bound/material second element,
    judged like the separated form (B4-R57-R1-R1-R1):
    keychainbanana, tokenizerwindow, accountbanana,
    managerpolicy-style descriptive cores, keyvaultring,
    keycred. A descriptive/agent/concrete/digit/order
    second element is formation and stays allowed; a whole
    dictionary/descriptive/weak word is not glue."""
    if not seg.isalpha() or seg in _BENIGN_DICTIONARY \
            or seg in _DESCRIPTIVE_NOUNS \
            or seg in _WEAK_CONCRETE \
            or seg in ("sessioncookie", "bearertoken",
                       "passwordmanager", "credentials",
                       "credential", "tokenizer", "secretary",
                       "secretariat", "keyword", "password",
                       "passphrase", "passcode", "passkey",
                       "apikey"):
        return False
    for i in range(3, len(seg) - 2):
        core, suffix = seg[:i], seg[i:]
        if suffix in _FILLER_NOUNS and suffix != "word" and (
                core in _PROSE_SUBJECTS
                or core in _SHORT_STEMS
                or core in _LONG_SUBJECT_STEMS
                or _morphology_word(core)):
            return True  # keything/keypayload/tokenvalue glue
        if suffix == "word" and core not in _SHORT_STEMS and (
                core in _PROSE_SUBJECTS
                or core in _LONG_SUBJECT_STEMS
                or _morphology_word(core)):
            return True  # tokenword/secretword glue; keyword,
            # authword, credword, pinword, otpword are ordinary
            # short-stem compound formation
        if not (_weak_word(suffix)
                or suffix in _BOUND_SECONDS
                or _bound_book(suffix)
                or suffix in ("cred", "pin", "otp", "auth",
                              "pass", "pwd", "ladder", "table",
                              "pencil", "silver")):
            continue
        # Ordinary compound formation, not glue: a short stem
        # plus a concrete/agent second element (keyladder,
        # keytable, keyapple, authword, pineapple shape), and
        # an ordinary weak/concrete head plus a rare-letter
        # pronounceable weak tail (monkeyzebra, like
        # monkey-quiz/monkey-jinx word shape).
        if core in _SHORT_STEMS and suffix in (
                "ladder", "table", "pencil", "silver",
                "apple", "word"):
            continue
        if _weak_word(suffix) and _pronounceable_word(suffix) \
                and any(c in "jqxz" for c in suffix) and (
                _weak_word(core)):
            continue
        if core in _PROSE_SUBJECTS or core in _SHORT_STEMS \
                or core in _LONG_SUBJECT_STEMS \
                or _morphology_word(core) \
                or _weak_word(core) \
                or _id_core_shape(core) \
                or core in _DESCRIPTIVE_NOUNS \
                or core in _METRIC_NOUNS \
                or core in _ORDINARY_STEMS \
                or core in _CONCRETE_SECONDS \
                or core in _FILLER_NOUNS \
                or core in ("sessioncookie", "bearertoken",
                            "passwordmanager", "apikey") \
                or _compound_core(core) \
                or _descriptive_core(core):
            return True
    return False


def _compound_core(seg):
    """Compound/descriptive core judged as one head for a
    following second element, separated or glued alike
    (keychain, keyboard, tokenizer, sessioncookie,
    passwordmanager, accountschedule, systemvault, and the
    id cores account/manager/policy). A single descriptive
    or concrete noun (report, schedule, vault, ladder,
    monkey, window) is ordinary compound material, not a
    compound core."""
    if _morphology_word(seg):
        return True
    if seg in ("tokenizer", "sessioncookie", "passwordmanager",
               "bearertoken", "secretary", "secretariat",
               "account", "manager", "policy"):
        return True
    if seg in _DESCRIPTIVE_NOUNS or seg in _ID_CORES \
            or seg in _BENIGN_DICTIONARY or seg in _BENIGN_SHORT \
            or _weak_word(seg) or seg in _BOUND_SECONDS:
        return False
    return _descriptive_core(seg) and any(
        cls in ("descriptive", "agent", "concrete", "subject")
        for _l, _r, _k, cls in _compound_splits(seg))


_DESCRIPTIVE_CORE_CACHE = {}


def _descriptive_core(seg):
    cached = _DESCRIPTIVE_CORE_CACHE.get(seg)
    if cached is not None:
        return cached
    result = _descriptive_core_impl(seg)
    if len(_DESCRIPTIVE_CORE_CACHE) > 131072:
        _DESCRIPTIVE_CORE_CACHE.clear()
    _DESCRIPTIVE_CORE_CACHE[seg] = result
    return result


def _descriptive_core_impl(seg):
    """Glued descriptive/morphology/ordinary compound core:
    bare and descriptive-tail head cover, subject-independent."""
    if not seg.isalpha() or not seg.isascii() \
            or not 3 <= len(seg) <= 64:
        return False
    if seg in ("credentials", "authorization",
               "authentication", "credential"):
        return True
    if seg in _CREDENTIAL_WORDS or seg in _FILLER_NOUNS:
        return False
    if seg in _TRUNCATED_STEMS:
        return False
    if _near_credential_word(seg):
        return False
    if _glued_value_split(seg):
        return False
    if _tail_entropy_segment(seg) and not any(
            cls in ("descriptive", "agent", "concrete",
                    "subject")
            for _l, _r, _k, cls in _compound_splits(seg)):
        # Entropy shape with no compound formation is not a
        # descriptive core; a formation compound whose stem
        # cluster looks entropic (otptruck, pwdvault,
        # pwdlocker) is judged by its formation.
        return False
    if seg in _ID_CORES or seg in _DESCRIPTIVE_NOUNS \
            or seg in _METRIC_NOUNS \
            or seg in _PROSE_BENIGN_FINAL \
            or _morphology_word(seg) \
            or seg in _BENIGN_DICTIONARY \
            or seg in _BENIGN_SHORT \
            or seg in _BENIGN_COMPOUNDS:
        return True
    for _left, _right, kind, cls in _compound_splits(seg):
        if _left in ("keys", "secrets", "tokens", "passwords",
                     "cookies", "sessions", "bearers", "passs",
                     "creds", "pins", "otps", "auths") \
                and seg not in ("credentials", "bearertokens",
                                "passwordmanagers"):
            continue  # manufactured plural split (keystring)
        if cls in ("descriptive", "agent"):
            return True
        if kind == "short" and _right in (
                "apple", "word", "ladder", "table", "pencil",
                "silver"):
            return True  # short-stem formation second element
        if cls == "subject" and (
                seg in ("sessioncookie", "bearertoken")
                or (kind == "ordinary" and _left not in (
                    "tokenizer", "secretary", "secretariat",
                    "keylogger", "keychain", "keyboard",
                    "passage", "passway", "authware",
                    "credence", "sessioncookie", "bearertoken",
                    "passwordmanager", "credentials",
                    "credentialism", "credentialist",
                    "passwordless", "passbook", "passport",
                    "author", "authority", "authentic",
                    "credit", "credible", "creditor", "credo",
                    "passion", "passenger", "passerby"))):
            # Ordinary compound subject-final head
            # (accounttoken-report) is descriptive; a
            # credential descriptive core + subject final
            # (tokenizertoken, passwordtoken) is glue, except
            # the established sessioncookie/bearertoken.
            return True
        if cls == "concrete":
            # Concrete/container second element is compound
            # formation for every stem length (keylocker,
            # tokenstore, passwordcabinet, accountladder),
            # B4-R55-R1-R1-R1.
            return True
        # Weak/bound second elements are never formation:
        # glued core+weak/bound is judged like the separated
        # form (keychainbanana/tokenizerwindow/accountbanana
        # reject, B4-R57-R1-R1-R1); separated descriptive
        # phrases (secret-garden-party, secret-window-report)
        # are covered whole-phrase, not by this core.
    return False


def _digit_core_ok(seg):
    """Glued digit tail id shape, digit-length independent."""
    if not seg.isalpha() or not seg.isascii() \
            or not 3 <= len(seg) <= 64:
        return len(seg) <= 2 and seg.isascii()
    if seg in ("auth0", "oauth2", "qwertyuiop", "asdfghjkl",
               "zxcvbnm", "credentials", "authorization",
               "authentication", "creditor", "credo"):
        return True
    if _glued_value_split(seg):
        return False  # keychaincred12345678 material glue
    if _sequential_alpha(seg):
        return True
    if seg in _WEAK_CONCRETE or seg in _WEAK_VALUES \
            or seg in _BOUND_SECONDS or seg in _FILLER_NOUNS \
            or seg in _CREDENTIAL_WORDS or (
                _bound_book(seg)
                and not _morphology_word(seg)):
        return False
    if _id_core_shape(seg):
        return True
    if any(seg.startswith(stem)
           for stem in _CREDENTIAL_DERIVED_STEMS) \
            or seg in _TRUNCATED_STEMS \
            or seg in ("secrecy", "compass", "monkey", "donkey",
                       "turkey", "hockey", "whiskey", "passiflora",
                       "tokenistic", "secreting", "passementerie",
                       "passacaglia", "secretagog", "credentialism",
                       "credentialist", "credentializ"):
        return False
    if seg in _ID_CORES or seg in _DESCRIPTIVE_NOUNS \
            or seg in _METRIC_NOUNS \
            or seg in _PROSE_BENIGN_FINAL:
        # Single descriptive/id noun, bound/weak excluded
        # above (account, customer, production, manager,
        # policy, report, schedule, dashboard, platform).
        return seg not in _BOUND_SECONDS
    if _morphology_word(seg):
        # Short-stem compound formation (keychain, keylogger,
        # keystore, passbook, passport, authware, credence,
        # pinpoint); bound second elements stay digit-reject
        # (keywindow12345678).
        return not any(
            seg.startswith(stem)
            and seg[len(stem):] in _BOUND_SECONDS - {"ring"}
            for stem in _SHORT_STEMS)
    if len(seg) >= 6 and seg.endswith(
            _DESCRIPTIVE_SUFFIX_CORE) and not seg.startswith((
                "keys", "secrets", "tokens", "passwords",
                "cookies", "sessions", "bearers")):
        return True
    # Ordinary/infrastructure/compound stem plus a descriptive
    # second element keeps id shape at any digit length
    # (accountschedule, systemvault, encryptionpolicy,
    # signingpolicy, backuppolicy, keychainvault,
    # tokenizervault, accountvault, accountreport). A
    # person-role second element (accountmanager) and a
    # weak/bound/concrete stem (monkeyreport, ladderreport,
    # windowreport) stay credential shape.
    _desc_seconds = {
        "vault", "store", "schedule", "settings", "report",
        "policy", "document", "overview", "summary", "guide",
        "manual", "handbook", "checklist", "calendar",
        "timeline", "dashboard", "portal", "console",
        "platform", "system", "gateway", "engine", "cache",
        "backup", "archive", "rotation", "expiry", "version",
        "audience", "note", "notes", "layout", "status",
        "count", "budget", "quota", "limit", "refresh",
        "length", "strength", "recovery", "review", "meeting",
        "board", "metrics", "latency", "memory", "network",
        "database", "throughput", "inventory", "health",
        "performance", "traffic", "bandwidth", "uptime",
        "downtime", "capacity", "utilization", "storage",
        "disk", "queue", "load", "connections", "requests",
        "response", "rate", "timeout", "duration", "interval",
        "threshold", "attempts", "failures", "errors",
        "subject", "issuer", "endpoint", "url", "scanning",
        "signing", "consent", "configuration", "config",
        "setup", "usage", "support"}
    _infra_stems = {
        "account", "user", "admin", "service", "customer",
        "tenant", "project", "team", "agent", "system",
        "platform", "database", "network", "storage",
        "security", "identity", "api", "client", "access",
        "refresh", "private", "signing", "encryption",
        "public", "backup", "recovery", "activation",
        "license", "product", "application", "app", "device",
        "host", "server", "node", "cluster", "region",
        "zone", "domain", "environment", "production",
        "development", "staging", "primary", "secondary",
        "default", "main", "prod", "dev", "test", "alpha",
        "beta", "gamma", "delta", "omega"}
    for _left, _right, kind, cls in _compound_splits(seg):
        if _right in _desc_seconds and (
                _left in _infra_stems
                or _left in _ID_CORES
                or _left in _DESCRIPTIVE_NOUNS
                or _compound_core(_left)
                or _morphology_word(_left)) and not (
                _weak_word(_left)
                or _left in _BOUND_SECONDS
                or _left in _CONCRETE_SECONDS):
            return True
        if kind == "long" and cls in ("descriptive", "agent",
                                      "concrete"):
            return True
        if kind == "long" and cls == "subject" and seg in (
                "sessioncookie", "bearertoken", "credentials"):
            return True
        if kind == "short" and cls in ("descriptive", "agent",
                                       "concrete", "subject"):
            return True
        if kind == "short" and _right in (
                "apple", "word", "ladder", "table", "pencil",
                "silver"):
            return True  # keyapple12345678/authword12345678 id
    return False


_BENIGN_B64_CACHE = {}


def _benign_b64_candidate(token):
    cached = _BENIGN_B64_CACHE.get(token)
    if cached is not None:
        return cached
    result = _benign_b64_candidate_impl(token)
    if len(_BENIGN_B64_CACHE) > 8192:
        _BENIGN_B64_CACHE.clear()
    _BENIGN_B64_CACHE[token] = result
    return result


def _benign_b64_candidate_impl(token):
    """Canonical base64 decoding to clean non-credential prose
    (session timeout warning, password policy document,
    x-glued password reset instructions): the segment is
    benign base64, not an entropy tail. A mutated credential
    payload decodes to garble or a weak-final fragment
    (Cword banana) and gets no cover; a short fragment decode
    (passwo) is not whole-payload cover."""
    if len(token) < 8 or not re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", token):
        return False
    forms = {token}
    for i in range(1, 13):
        forms.add(token[i:])
        forms.add(token[:-i])
    for form in forms:
        if len(form) < 8 or len(form) % 4 == 1 \
                or len(form) * 4 < len(token) * 3:
            continue
        decoded = _base64_decoded(form)
        if not decoded or decoded == form:
            continue
        if not re.fullmatch(r"[A-Za-z0-9 =:_./\-]+", decoded):
            continue
        toks = [t.lower() for t in
                re.split(r"[^A-Za-z0-9]+", decoded) if t]
        if not toks or any(
                _tail_entropy_segment(t) for t in toks):
            continue
        if any(t in _WEAK_CONCRETE and not _is_descriptive(t)
               for t in toks):
            continue
        if _secret_shaped_value(decoded, _depth=3):
            continue
        if all(t.isdigit() or _is_descriptive(t)
               or t in _PROSE_SUBJECTS
               or t in ("on", "for", "in", "at", "of", "to",
                        "with", "by", "from", "the", "a", "an",
                        "is", "are", "was", "here", "hello",
                        "world", "this", "that", "these",
                        "those", "fine", "ok", "okay",
                        "please", "thanks")
               or t in _BENIGN_DICTIONARY
               or t in _BENIGN_SHORT
               or t in _BENIGN_COMPOUNDS
               or _descriptive_core(t)
               or (_pronounceable_word(t)
                   and not t.endswith(tuple(_FILLER_NOUNS)))
               or (t.isalpha() and len(t) >= 2
                   and any(c in "aeiouy" for c in t)
                   and not _weak_word(t)
                   and t not in _BOUND_CONCRETE_NOUNS
                   and not _bound_book(t)
                   and t not in _FILLER_NOUNS
                   and not t.endswith(tuple(_FILLER_NOUNS))
                   and not _tail_entropy_segment(t))
               for t in toks):
            # Decoded text is clean ordinary prose (meeting
            # moved to friday afternoon / please find the
            # document attached): judged by the decoded text,
            # not by a descriptive word list.
            return True
    return False


def _glued_digit_core_ok(core):
    return _digit_core_ok(core)

def _segment_shape_hit(seg, prev, nxt, benign_b64):
    if benign_b64:
        return False
    if seg in ("credentials", "bearertoken", "bearertokens",
               "passwordmanager", "passwordmanagers",
               "sessioncookie", "credentialist",
               "credentialism", "tokenistic", "secreting",
               "passiflora") or _morphology_word(seg) \
            or (seg.isalpha() and _descriptive_core(seg)):
        return False
    _folded = _leet_fold_digit_preserving(seg)
    if _folded != seg and (_folded in _BENIGN_DICTIONARY
                           or _folded in _BENIGN_SHORT):
        return False
    if re.fullmatch(r"[a-z]{0,3}(?:auth0|oauth2)", seg) or \
            re.fullmatch(r"(?:auth|oauth)\d", seg):
        return False
    if seg in _LAYOUT_WORDS:
        return prev not in (None, "keyboard", "layout")
    if seg.startswith(("auth0", "oauth2")):
        rest = seg[5:] if seg.startswith("auth0") else seg[6:]
        return bool(rest) and (
            _tail_entropy_segment(rest) or _weak_word(rest)
            or (any(c.isdigit() for c in rest)
                and any(c.isalpha() for c in rest)))
    if any(c.isdigit() for c in seg) and \
            any(c.isalpha() for c in seg):
        m = re.fullmatch(r"([a-z]+)(\d+)", seg)
        if m:
            core = m.group(1)
            if core in _LAYOUT_WORDS:
                return False
            if _glued_digit_core_ok(core) and \
                    not _glued_value_split(core):
                return False
            if _tail_entropy_segment(core):
                return True
            return not _glued_digit_core_ok(core)
        m = re.fullmatch(r"(\d+)([a-z]+)", seg)
        if m:
            suffix = m.group(2)
            return len(suffix) >= 3 and not (
                _descriptive_tail(suffix)
                or _sequential_alpha(suffix))
        if _tail_entropy_segment(seg):
            m = re.fullmatch(r"([a-z]+)(\d+)([a-z]+)", seg)
            if m and (_descriptive_tail(m.group(3))
                      or _sequential_alpha(m.group(3))) and (
                    len(m.group(1)) <= 3
                    or _glued_digit_core_ok(m.group(1))
                    or _morphology_word(m.group(1))):
                return False
            return True
        m = re.fullmatch(r"([a-z]+)(\d+)([a-z]+)", seg)
        if m:
            suffix = m.group(3)
            return not (_descriptive_tail(suffix)
                        or _sequential_alpha(suffix))
        return False
    if seg.isalpha():
        if _glued_value_split(seg):
            return True
        if seg not in _CREDENTIAL_WORDS and any(
                seg.startswith(stem)
                and seg[len(stem):] in _FILLER_NOUNS
                and seg[len(stem):] != "word"
                for stem in ("key", "pass", "auth", "cred",
                             "pin", "otp")):
            return True  # keything/authpayload glue; keyword/
            # authword/credword/pinword/otpword formation
        if _tail_entropy_segment(seg) and \
                seg not in _DESCRIPTIVE_NOUNS:
            return True
        if len(seg) > 128:
            return False  # oversized segment: whole-shape only
        for i in range(3, len(seg) - 2):
            core, suffix = seg[:i], seg[i:]
            if _tail_entropy_segment(core) and (
                    _known_shape_word(suffix)
                    or _descriptive_core(suffix)
                    or _weak_word(suffix)):
                if seg in _BENIGN_DICTIONARY or \
                        seg in _DESCRIPTIVE_NOUNS \
                        or _descriptive_core(seg):
                    continue
                return True  # xqzwmonkey entropy prefix glue
            if any(c in "aeiou" for c in core) and (
                    _known_shape_word(core)
                    or _descriptive_core(core)
                    or _weak_word(core)
                    or core in _PROSE_SUBJECTS
                    or core in _CONCRETE_SECONDS
                    or core in _ORDINARY_STEMS
                    or core in _ID_CORES
                    or _morphology_word(core)) and (
                    _tail_entropy_segment(suffix)
                    and not _descriptive_tail(suffix)):
                if seg in _BENIGN_DICTIONARY or \
                        seg in _DESCRIPTIVE_NOUNS or _weak_word(seg) \
                        or _descriptive_core(seg):
                    continue
                if core == "keyboard" and suffix in _LAYOUT_WORDS:
                    continue
                return True
        for i in range(3, len(seg) - 2):
            core, suffix = seg[:i], seg[i:]
            if core in _PROSE_SUBJECTS or _morphology_word(core) \
                    or _weak_word(core) or core in (
                        "sessioncookie", "bearertoken",
                        "passwordmanager", "apikey"):
                if _weak_word(suffix) or _concrete_tail(suffix):
                    if seg in _BENIGN_DICTIONARY or \
                            seg in _DESCRIPTIVE_NOUNS:
                        continue
                    if core in _SHORT_STEMS and suffix in (
                            "apple", "word", "ladder", "table",
                            "pencil", "silver"):
                        continue  # short-stem formation
                    if _weak_word(suffix) \
                            and _pronounceable_word(suffix) \
                            and any(c in "jqxz" for c in suffix) \
                            and _weak_word(core):
                        continue  # monkeyzebra word shape
                    return True
    return False


def _shape_tail_hit(text, depth=0, descriptive_cover=False):
    text = re.sub(
        r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
        r"[0-9a-f]{4}-[0-9a-f]{12}", " account ", text)
    text = re.sub(
        r"(?i)\d{4}-\d{2}-\d{2}(?:[t ]\d{2}:\d{2}"
        r"(?::\d{2})?(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?)?",
        " account ", text)
    def _b64_looking(tok):
        core = tok.strip("=")
        if len(core) < 8 or not any(c.isdigit() for c in core) \
                or not any(c.isupper() for c in core) \
                or not any(c.islower() for c in core):
            return False
        if not re.search(r"[-_./:]", core):
            return True
        parts = [t for t in re.split(r"[-_./:]+", core) if t]
        return all(
            any(c.isupper() for c in t)
            and any(c.islower() for c in t)
            and not re.fullmatch(r"[A-Z][a-z]+", t)
            for t in parts)
    raw = []
    for tok in re.split(r"[\s,;:()\[\]{}<>\"']+", text):
        if not tok:
            continue
        if _b64_looking(tok):
            raw.append(tok)
        else:
            raw.extend(t for t in re.split(
                r"[^A-Za-z0-9]+", tok) if t)
    segs = [t.lower() for t in raw]
    if not segs:
        return False
    # Ordinary sentence shape: function-word prose with no
    # credential subject/filler/material token, no digit or
    # entropy token, and at most two weak nouns is a sentence,
    # not a bound value (jack amazed a few girls by dropping
    # the antique snake vase; the snake is here; the quick
    # brown fox jumps over the lazy dog).
    if " " in text and len(segs) >= 4 and all(
            seg.isalpha() for seg in segs):
        _func = {"the", "a", "an", "is", "are", "was", "were",
                 "by", "for", "with", "in", "on", "of", "to",
                 "my", "our", "this", "that", "here", "there",
                 "over", "under", "into", "from", "at", "as"}
        if sum(seg in _func for seg in segs) >= 2 and not any(
                seg in _PROSE_SUBJECTS or seg in _FILLER_NOUNS
                or seg in ("cred", "pin", "otp", "auth", "pass",
                           "pwd", "key", "token", "secret")
                or _tail_entropy_segment(seg)
                for seg in segs) and sum(
                _weak_word(seg) for seg in segs) <= 2:
            return False
    benign = set()
    if depth < 3:
        for i, tok in enumerate(raw):
            if len(tok) >= 8 and any(
                    c.isdigit() or c in "+/" for c in tok) and \
                    _benign_b64_candidate(tok):
                benign.add(i)
    for i, seg in enumerate(segs):
        prev = segs[i - 1] if i else None
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        _manufactured = descriptive_cover and \
            any(c.isdigit() for c in seg) and \
            any(c.isalpha() for c in seg) and \
            not re.fullmatch(r"[a-z]+\d+", seg)
        if not _manufactured and i not in benign and \
                len(raw[i]) >= 8 and \
                any(c.isdigit() for c in raw[i]) and \
                any(c.isupper() for c in raw[i]) and \
                any(c.islower() for c in raw[i]) and \
                not re.fullmatch(r"[A-Za-z]+\d+", raw[i]):
            return True  # opaque/base64 payload segment
        if not _manufactured and _segment_shape_hit(
                seg, prev, nxt, i in benign):
            return True
    for i, seg in enumerate(segs):
        if i in benign:
            continue
        rest = segs[i + 1:]
        if i and segs[i - 1].isalpha() and \
                _tail_entropy_segment(seg) and \
                seg not in _DESCRIPTIVE_NOUNS and not (
                    segs[i - 1] in ("keyboard", "layout")
                    and seg in _LAYOUT_WORDS):
            return True
        if i and _weak_word(seg):
            prev = segs[i - 1]
            if prev in ("on", "for", "in", "at", "of", "to",
                        "with", "by", "from") and i >= 2 and \
                    segs[i - 2] not in _PROSE_SUBJECTS and \
                    segs[i - 2] not in _FILLER_NOUNS:
                pass
            elif prev == "keyboard" and seg in _LAYOUT_WORDS:
                pass
            elif seg == "bucket" and prev in ("s3", "gcs"):
                pass
            elif seg in _LAYOUT_WORDS and prev == "layout" \
                    and i >= 2 and segs[i - 2] == "keyboard":
                pass
            elif seg == "password" and descriptive_cover \
                    and all((_descriptive_tail(t)
                             and t not in _BOUND_CONCRETE_NOUNS
                             and not _weak_word(t))
                            or t.isdigit()
                            or _sequential_alpha(t)
                            for t in rest):
                pass  # user-password-report descriptive compound
            elif tuple(segs[:i + 1]) in (
                    ("cookie", "consent", "banner"),
                    ("secret", "garden")) and all(
                    (_descriptive_tail(t)
                     and t not in _BOUND_CONCRETE_NOUNS
                     and not _weak_word(t)) or t in (
                        "party", "text", "notes", "note")
                    for t in rest):
                pass
            elif (seg in _BOUND_CONCRETE_NOUNS
                    or _bound_book(seg)) and _phrase_trail_ok(rest):
                pass  # secret garden is a book / was lovely
            elif prev in ("is", "are", "was", "were") and (
                    seg.endswith("ly") or seg in (
                        "fun", "happy", "great", "good", "fine")):
                pass  # copula adjective (party was lovely/fun)
            elif _pronounceable_word(seg) and any(
                    c in "jqxz" for c in seg) and (
                    _weak_word(prev)):
                pass  # rare-letter pronounceable word tail
                # after an ordinary head (monkey-zebra, like
                # monkey-quiz/monkey-jinx); subject/compound
                # heads still bind it (secret-zebra,
                # keychain-zebra, account-zebra)
            else:
                return True
        # Compound core plus a weak/bound/material second
        # element as the final segment binds separated like
        # glued (keychain-cred, keyboard-auth, tokenizer-
        # window, account-ladder); a descriptive trail after
        # it is phrase material (account-window-report).
        if i + 1 == len(segs) - 1 and _compound_core(seg) \
                and segs[i + 1] in (
                    "cred", "pin", "otp", "auth", "pass",
                    "pwd", "ladder", "table", "pencil",
                    "silver"):
            # Bound separated after a descriptive/id core is
            # a descriptive phrase (account-window,
            # tokenizer-window); material/ladder separated
            # binds like glued (keychain-cred, account-ladder).
            return True
        # Two-segment credential subject plus a descriptive
        # chain: a final digit/sequential/concrete segment
        # after the chain is a swallowed value, whatever the
        # descriptive segment (secret-key-report-12345678,
        # secret-key-report-abcdefgh, secret-key-report-
        # compass, api-key-schedule-42). A version-shaped
        # final segment is a version tail (report-2026,
        # report-q1, report-v2). A single subject plus a
        # descriptive segment plus digits stays an id ref
        # (password-vault-12345678, key-rotation-12345678).
        if i + 2 < len(segs) and tuple(segs[i:i + 2]) in (
                _TWO_SEG_SUBJECTS | {
                    ("password", "key"), ("token", "key"),
                    ("auth", "key"), ("secret", "token"),
                    ("password", "token"), ("token", "secret")}):
            _k = i + 2
            while _k < len(segs) and (
                    (_descriptive_tail(segs[_k])
                     and not _bound_concrete(segs[_k])
                     and not _weak_word(segs[_k]))
                    or segs[_k] in _DOCUMENT_BOOKS
                    or segs[_k] in _CONTAINER_SECONDS) \
                    and segs[_k] not in _FILLER_NOUNS:
                _k += 1
            if _k > i + 2 and _k == len(segs) - 1:
                _final = segs[_k]
                if not _version_tail(_final) and (
                        _final.isdigit()
                        or _sequential_alpha(_final)
                        or _bound_concrete(_final)
                        or _weak_word(_final)
                        or _final in (
                            "ladder", "table", "pencil",
                            "silver", "cred", "pin", "otp",
                            "auth", "pass", "pwd")):
                    return True
        heads = []
        def _chain_head(start):
            # Descriptive chain after a subject/compound/
            # morphology head: scan descriptive segments (a
            # bound descriptive segment only as the first,
            # secret-santa-gift-...) and judge the segment
            # after the chain as a compound tail, so a bound
            # value after any descriptive chain binds
            # (password-vault-report-window, key-rotation-
            # report-window, api-key-report-window).
            k = start
            while k < len(segs) and _descriptive_tail(segs[k]) \
                    and segs[k] not in _FILLER_NOUNS \
                    and segs[k] not in (
                        "is", "are", "was", "were", "on", "for",
                        "in", "at", "of", "to", "with", "by",
                        "from") and (
                    k == start
                    or not _bound_concrete(segs[k])):
                k += 1
            if k > start:
                heads.append((k, "compound"))
        if seg in _PROSE_SUBJECTS or seg == "api":
            heads.append((i + 1, "direct"))
            _chain_head(i + 1)
        if i + 1 < len(segs) and seg.isalpha() and \
                segs[i + 1] in ("key", "token", "secret",
                                "password", "word", "code",
                                "phrase",
                                "cookie", "credential", "auth",
                                "session", "bearer", "apikey",
                                "passkey", "passcode",
                                "passphrase"):
            heads.append((i + 2, "compound"))
            _chain_head(i + 2)
        _morph_head = _morphology_word(seg) and seg not in (
            "credence", "authware", "passenger", "passerby",
            "author", "authority", "authentic", "credit",
            "credible", "creditor", "credo", "passion",
            "spinach", "opinion", "pineapple", "pinterest",
            "pinball")
        if _morph_head:
            heads.append((i + 1, "compound"))
            _chain_head(i + 1)
        for j, _kind in heads:
            if j >= len(segs) or j in benign:
                continue
            tail = segs[j]
            if tail in ("is", "are", "was", "were", "on",
                        "for", "in", "at", "of", "to", "with",
                        "by", "from"):
                continue
            if _kind == "compound" and tail in (
                    "party", "text", "notes", "note", "book",
                    "gift", "exchange"):
                continue  # descriptive phrase material trail
            if tail == "password" and segs[j + 1:] and all(
                    (_descriptive_tail(t)
                     and t not in _BOUND_CONCRETE_NOUNS
                     and not _weak_word(t))
                    or t.isdigit() or _sequential_alpha(t)
                    for t in segs[j + 1:]):
                continue  # secret-password-report compound
            if tail in _CONTAINER_SECONDS and all(
                    _descriptive_tail(t) or t.isdigit()
                    or _sequential_alpha(t)
                    or t in _PHRASE_NOUNS
                    for t in segs[j + 1:]):
                continue  # key-locker-schedule formation
            if tail == "number" and segs[j + 1:]:
                _after = segs[j + 1:]
                if _after and _after[0] in (
                        "is", "are", "was", "were", "equals"):
                    _after = _after[1:]
                if _after and (_after[0].isdigit()
                               or _sequential_alpha(_after[0])):
                    # Credential number is material for every
                    # subject form, compound included (master
                    # key number is 42, secret key number is
                    # 42, token number is 42).
                    return True
            if _bound_concrete(tail):
                if tail in _PROSE_SUBJECT_BENIGN.get(seg, ()):
                    continue
                if seg == "key" and tail == "ring":
                    continue  # keyring morphology compound
                if seg == "keyboard" and tail in _LAYOUT_WORDS:
                    continue
                if tuple(segs[i:j + 1]) in (
                        ("cookie", "consent", "banner"),
                        ("keyboard", "layout", "qwerty")) and all(
                        (_descriptive_tail(t)
                         and t not in _BOUND_CONCRETE_NOUNS
                         and not _weak_word(t))
                        or t in ("party", "text", "notes",
                                 "note", "book", "gift",
                                 "exchange")
                        or t.isdigit() or _sequential_alpha(t)
                        for t in segs[j + 1:]):
                    continue
                if tuple(segs[i:j]) in (
                        ("secret", "sauce"), ("token", "ring")) \
                        and tail in _BOUND_CONCRETE_NOUNS:
                    continue
                if _kind == "compound" and seg in (
                        "the", "a", "an", "my", "our", "this",
                        "that") and (tail in _BOUND_CONCRETE_NOUNS
                                     or _bound_book(tail)) and \
                        _phrase_trail_ok(segs[j + 1:]):
                    continue  # the secret garden is a book
                if tail in _DOCUMENT_BOOKS and j >= 2 \
                        and segs[j - 1] in (
                            "key", "token", "secret", "password",
                            "cookie", "credential", "auth",
                            "session", "bearer") and all(
                        (_descriptive_tail(t)
                         and not _bound_concrete(t)
                         and not _weak_word(t))
                        or _version_tail(t)
                        or t in _PHRASE_NOUNS
                        for t in segs[j + 1:]):
                    continue  # secret-key-yearbook descriptive
                    # tail; secret-yearbook stays bound, and a
                    # digit/sequential trail still binds
                if _kind == "direct" and \
                        (tail in _BOUND_CONCRETE_NOUNS
                         or _bound_book(tail)) and \
                        segs[j + 1:] and (
                        (tail in _IDIOM_BOUND_NOUNS
                         or tail in _WEAK_CONCRETE)
                        and (_phrase_trail_ok(segs[j + 1:])
                        or all(
                        (_descriptive_tail(t)
                         and not _bound_concrete(t)
                         and not _weak_word(t)
                         and t not in _FILLER_NOUNS)
                        or t in _PHRASE_NOUNS
                        or ((idx > 0 or not _weak_word(tail))
                            and (t.isdigit()
                                 or _sequential_alpha(t)))
                        for idx, t in enumerate(segs[j + 1:])))):
                    continue  # secret-garden-party trail; a
                    # concrete-object bound head (compass, book
                    # compound) with a digit/descriptive trail
                    # binds like the bare form
                    # (secret-notebook-12345678,
                    # secret-compass-report)
                if _kind == "direct" and segs[j + 1:] and all(
                        t in _PHRASE_NOUNS
                        for t in segs[j + 1:]):
                    continue  # secret-notebook-party phrase
                if len(tail) <= 3 and seg not in (
                        "password", "passwd", "passphrase",
                        "passcode", "pwd", "pin", "otp"):
                    continue  # token-abc short tail baseline
                return True
            if tail.isdigit() and not _version_tail(tail) \
                    and j == i + 1 and \
                    seg in _PROSE_SUBJECTS and seg not in (
                        "credential", "credentials") and \
                    tuple(segs[i - 1:i + 1]) not in (
                        ("session", "cookie"),
                        ("bearer", "token"),
                        ("bearer", "tokens")):
                return True
            if tail.isdigit() and not _version_tail(tail) \
                    and j == i + 2 and \
                    tuple(segs[i:i + 2]) in _TWO_SEG_SUBJECTS:
                return True
            if _sequential_alpha(tail) and not (
                    len(tail) <= 3 and seg not in (
                        "password", "passwd", "passphrase",
                        "passcode", "pwd", "pin", "otp")) and (
                    (j == i + 1 and seg in _PROSE_SUBJECTS
                     and tuple(segs[i - 1:i + 1]) not in (
                         ("session", "cookie"),
                         ("bearer", "token"),
                         ("bearer", "tokens")))
                    or tuple(segs[i:i + 2])
                    in _TWO_SEG_SUBJECTS and j == i + 2):
                return True
    return False


def _aws_compact_hit(variant):
    # Separator-stripped, case-folded key-id grammar, embedded
    # allowed: A--K--I--A..., A/K/I/A..., xAKIA..., preAKIA...,
    # akia... (B4-R3). Tail must carry a digit so descriptive
    # ASIA-PACIFIC-REGION refs stay clean.
    compact = re.sub(r"[^A-Za-z0-9]", "", variant).upper()
    aida_name_ref = bool(re.search(
        r"(?i)(?<![a-z0-9])aida[-_.\s][a-z]{3,}[-_]", variant))
    for prefix in _AWS_PREFIXES:
        if prefix == "AIDA" and aida_name_ref:
            continue
        start = 0
        while True:
            idx = compact.find(prefix, start)
            if idx < 0:
                break
            tail = compact[idx + 4: idx + 20]
            # ASIA is a word: digit required. Other prefixes are
            # not words: >=4 alnum tail suffices (AKIAABCD...).
            if len(tail) >= 4 and (prefix != "ASIA" or any(
                    c.isdigit() for c in tail[:6])):
                return True
            start = idx + 1
    return False


def _base64_decoded(value):
    text = "".join(c for c in value
                   if not c.isspace()
                   and unicodedata.category(c) != "Cf")
    if len(text) < 4 or not re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", text):
        return None
    padded = text.rstrip("=")
    padded += "=" * (-len(padded) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(padded)
        except (binascii.Error, ValueError):
            continue
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if decoded and all(c.isprintable() for c in decoded):
            return decoded
    return None


def _base64_candidates(value):
    """Base64 candidate substrings, boundary-independent
    (B4-R40/R43): wrapped ((<b64>), [<b64>], x=<b64>),
    separator-glued (prefix-<b64>) and separator-free glued
    (x<b64>, abcde<b64>, <b64>zz, abc<b64>xyz) tokens are all
    extracted, whatever the glue length. Short runs contribute
    every offset window; long runs every suffix/prefix and
    every window ending at a padding anchor, so glue length is
    never the boundary an attacker sits outside. Strict
    canonical re-encoding in the caller keeps plain words out.
    Bounded windows keep oversized discarded values fast."""
    candidates = []
    seen = set()

    def add(cand):
        cand = cand.strip("=")
        if 8 <= len(cand) <= 2048 and len(cand) % 4 != 1 \
                and cand not in seen:
            seen.add(cand)
            candidates.append(cand)

    for match in re.finditer(r"[A-Za-z0-9+/=_-]{8,}", value):
        run = match.group()
        if len(run) > 4096:
            # Oversized run: token at either end is a prefix of
            # the head or a suffix of the tail.
            head, tail = run[:2048], run[-2048:]
            for k in range(8, len(head) + 1):
                add(head[:k])
            for i in range(len(tail) - 8, -1, -1):
                add(tail[i:])
            continue
        add(run)
        for part in re.split(r"[-_=]+", run):
            add(part)
        if len(run) <= 192:
            for i in range(len(run) - 7):
                for k in range(i + 8, len(run) + 1):
                    add(run[i:k])
        else:
            for i in range(len(run) - 7):
                add(run[i:i + 2048])
            for k in range(8, len(run) + 1):
                add(run[max(0, k - 2048):k])
            for m in re.finditer(r"=+", run):
                end = m.end()
                for i in range(max(0, end - 2048), end - 7):
                    add(run[i:end])
        if len(candidates) >= 30000:
            break
    return candidates[:30000]


def _base64_credential_hit(value, depth):
    """Decode-and-inspect every extracted base64 candidate with
    the same matcher (B4-R40). Strict canonical re-encoding
    keeps ordinary English/ref words that merely look like
    base64 from manufacturing a hit; benign base64 decodes to
    non-credential text and passes."""
    # Whitespace-wrapped base64 (line breaks inside the token)
    # extracts from the whitespace-stripped form too.
    cand_values = [value]
    # Canonical forms of the same value: whitespace-wrapped
    # (line breaks inside the token) and separator-split
    # (cGFz-c3dv.cmQ=..., cGFz/c3dv...) tokens extract from
    # the stripped form too; the raw form covers urlsafe
    # alphabets where -/_ are data, not separators.
    for stripped in (re.sub(r"\s+", "", value),
                     re.sub(r"[\s\-_.]+", "", value),
                     re.sub(r"[\s\-_./:;|]+", "", value),
                     # Character-class stripping (B4-R47): every
                     # non-base64-alphabet character is a possible
                     # separator (\\ , ' " < ) ` ! @ ...), so the
                     # candidate windows run on the form with all
                     # of them removed, not an enumerated set.
                     re.sub(r"[^A-Za-z0-9+/=_-]+", "", value)):
        if stripped != value and stripped not in cand_values:
            cand_values.append(stripped)
    if re.fullmatch(r"[a-z]+(?:[-_./][a-z0-9]+)+",
                    value.strip()) \
            and _descriptive_compound(value.strip()):
        return False  # descriptive ref, not a base64 payload
    _core_match = re.fullmatch(r"([a-z]+)([0-9]*)",
                               value.strip())
    if _core_match and _descriptive_core(_core_match.group(1)) \
            and (not _core_match.group(2)
                 or _digit_core_ok(_core_match.group(1))):
        return False  # descriptive core, not a base64 payload
    if any(c.isspace() for c in value) and not any(
            len(tok) >= 8 and any(c.isdigit() for c in tok)
            and any(c.isupper() for c in tok)
            and any(c.islower() for c in tok)
            or "+" in tok or "=" in tok
            for tok in re.split(r"\s+", value.strip())):
        return False  # plain prose, no base64-looking token
    _alpha = re.sub(r"[^A-Za-z0-9+/=_-]+", "", value)
    # Neighborhood check on every embedded candidate
    # (B4-R52-R1): insertion/transposition checks run on the
    # candidate token wherever it sits -- bare, prose-embedded
    # (see <tok> here), assignment-glued (x=<tok>), or in a
    # note field -- not only on the whole value. A candidate
    # whose whole/trimmed decode is clean descriptive prose
    # is benign base64 (session timeout warning) and its
    # neighborhood garble does not manufacture a hit; a
    # mutated credential payload decodes to garble or a
    # weak-final fragment and gets no such cover.
    _runs = [r for r in re.findall(r"[A-Za-z0-9+/\-_]{8,}", value)
             if 9 <= len(r) <= 256]
    _b64_runs = [r for r in _runs
                 if any(c.isdigit() for c in r)
                 and any(c.isupper() for c in r)
                 and any(c.islower() for c in r)]
    _bases = set()
    for _run in _runs:
        _transitions = sum(
            a.isdigit() != b.isdigit()
            for a, b in zip(_run, _run[1:]))
        if any(c.isdigit() for c in _run) and (
                any(c.isupper() for c in _run)
                or _transitions >= 2 or "+" in _run
                or "/" in _run):
            _bases.add(_run)
            _bases.add(re.sub(r"[-_]+", "", _run))
    if not _b64_runs and 9 <= len(_alpha) <= 256:
        _bases.add(_alpha)
        _bases.add(re.sub(r"[-_]+", "", _alpha))
    _seen_forms = set()
    for _base in _bases:
        if len(_base) < 9:
            continue
        _benign_base = _benign_b64_candidate(_base)
        _neighborhood = []
        for _i in range(len(_base)):
            _neighborhood.append(_base[:_i] + _base[_i + 1:])
        for _i in range(len(_base) - 1):
            _neighborhood.append(
                _base[:_i] + _base[_i + 1] + _base[_i]
                + _base[_i + 2:])
        if len(_base) <= 128:
            for _i in range(len(_base)):
                for _j in range(_i + 1, len(_base)):
                    _neighborhood.append(
                        _base[:_i] + _base[_i + 1:_j]
                        + _base[_j + 1:])
        for _form in _neighborhood:
            if _form in _seen_forms or len(_form) < 8 \
                    or len(_form) % 4 == 1:
                continue
            _seen_forms.add(_form)
            _dec = _base64_decoded(_form)
            if _dec and not re.fullmatch(
                    r"[A-Za-z0-9 =:_./\-]+", _dec):
                continue
            if _dec and any(
                    any(c.isupper() for c in tok)
                    and any(c.islower() for c in tok)
                    for tok in re.split(r"[\s=:_./-]+", _dec)
                    if tok):
                continue
            if _dec and any(h in _dec.lower() for h in (
                    "password", "token", "secret", "key", "auth",
                    "cred", "bearer", "session", "cookie", "pass",
                    "pin", "otp", "hunter")) and \
                    _secret_shaped_value(_dec, _depth=depth + 1):
                if _benign_base:
                    # A benign trim fragment (ret window) does
                    # not cover a mutated binding payload: the
                    # neighborhood decode must end in a bound/
                    # weak/material final token (secret
                    # window/compass/notebook/banana), not a
                    # truncated descriptive word (password
                    # policy documen) from benign prose.
                    _toks = [t.lower() for t in re.split(
                        r"[^A-Za-z0-9]+", _dec) if t]
                    if not _toks or not (
                            _toks[-1] in _BOUND_CONCRETE_NOUNS
                            or _bound_book(_toks[-1])
                            or _weak_word(_toks[-1])
                            or _toks[-1] in (
                                "cred", "pin", "otp", "auth",
                                "pass", "pwd", "ladder", "table",
                                "pencil", "silver")
                            or _toks[-1].isdigit()
                            or _sequential_alpha(_toks[-1])):
                        continue
                return True
    # Benign-cover check (B4-R47): if the whole value (or
    # the value minus <=12 glue chars at either end) is canonical
    # base64 decoding to text that passes the plain screen, the
    # value is benign base64 prose; fragment windows inside it
    # do not manufacture a credential hit. Credential payloads
    # decode to credential-shaped text and get no cover.
    if len(_alpha) >= 8:
        _whole = _base64_decoded(_alpha) \
            if len(_alpha) % 4 != 1 else None
        if _whole and _secret_shaped_value(
                _whole, _depth=depth + 1):
            _forms = set()  # whole decode is the payload: no cover
        else:
            # Both alphabet forms (B4-R52): -/_ as data and
            # -/_ as separators, so a hyphen-split payload
            # (aHVu-dGVy-Mg -> hunter2) defeats the cover
            # instead of being covered by a fragment.
            _forms = set()
            for _base in (_alpha,
                          re.sub(r"[-_]+", "", _alpha)):
                _forms.add(_base)
                for _i in range(1, 13):
                    _forms.add(_base[_i:])
                    _forms.add(_base[:-_i])
                # Prose-embedded benign base64 (B4-R57):
                # glue at both ends (see <b64> here) is the
                # same cover as one-end glue.
                if any(c.isspace() for c in value):
                    for _i in range(1, 13):
                        for _j in range(1, 13 - _i):
                            _forms.add(_base[_i:-_j])
        _decodes = {}
        for _form in _forms:
            if len(_form) < 8 or len(_form) % 4 == 1:
                continue
            _dec = _base64_decoded(_form)
            if _dec and _dec != _form:
                _decodes[_form] = _dec
        # A credential payload at a shorter glue offset defeats
        # the cover: x+base64("password banana") also contains a
        # longer-offset fragment decoding to benign-looking
        # truncated prose ("sword banana"), and the truncated
        # fragment must not cover the whole payload (B4-R47).
        # Shorter offset fragments of a benign whole decode do
        # not defeat it: the benign form is the longest there.
        def _clean_secret(_d):
            return bool(re.fullmatch(
                r"[A-Za-z0-9 =:_./\-]+", _d)) and not any(
                any(c.isupper() for c in tok)
                and any(c.islower() for c in tok)
                for tok in re.split(r"[\s=:_./-]+", _d) if tok) \
                and _secret_shaped_value(_d, _depth=depth + 1)
        _secret_len = max(
            (len(_f) for _f, _d in _decodes.items()
             if _clean_secret(_d)),
            default=0)
        if _secret_len:
            _decodes = {_f: _d for _f, _d in _decodes.items()
                        if len(_f) >= _secret_len}
        for _form, _dec in _decodes.items():
            if not _secret_shaped_value(_dec, _depth=depth + 1):
                # Only a decode that is itself prose/compound
                # shaped covers; a bare dictionary fragment does
                # not cover a longer glued payload.
                if len(_form) * 4 >= len(_alpha) * 3 and (
                        any(c.isspace() for c in _dec)
                        or _descriptive_compound(_dec)
                        or len(_form) >= len(_alpha) - 2):
                    return False
    candidates = []
    seen_cand = set()
    for cand_value in cand_values:
        for cand in _base64_candidates(cand_value):
            if cand not in seen_cand:
                seen_cand.add(cand)
                candidates.append(cand)
    for cand in candidates:
        if len(cand) % 4 == 1:
            continue
        # Cheap prefilter: the first quantum must decode to
        # printable text, as every credential payload does.
        try:
            head = base64.b64decode(
                cand[:4].translate(str.maketrans("-_", "+/")))
        except (binascii.Error, ValueError):
            continue
        if not all(32 <= b < 127 for b in head):
            continue
        padded = cand + "=" * (-len(cand) % 4)
        decoded = None
        for decoder, encoder in (
                (base64.b64decode, base64.b64encode),
                (base64.urlsafe_b64decode,
                 base64.urlsafe_b64encode)):
            try:
                raw = decoder(padded)
            except (binascii.Error, ValueError):
                continue
            if encoder(raw).decode().rstrip("=") != cand.rstrip("="):
                continue  # not canonical base64 (a plain word)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if text and all(c.isprintable() for c in text):
                decoded = text
                break
        if decoded and decoded != cand and (
                decoded.strip().lower()
                in _CREDENTIAL_WORDS | _WEAK_VALUES
                or _secret_shaped_value(decoded, _depth=depth + 1)):
            return True
    return False


_CREDENTIAL_PREFIX_RE = re.compile(
    r"(?i)(?:tok|token|secret|key|auth|oauth|session"
    r"|bearer|pass|passwd|passphrase|passcode|pwd|pswd"
    r"|cred|apikey|accesskey|privatekey|credential"
    r"|cookie)[-_].{8,}$")


def _edit_distance_le(a, b, cap):
    """Levenshtein distance <= cap (segments here are short)."""
    if abs(len(a) - len(b)) > cap:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return False
        prev = cur
    return prev[-1] <= cap


def _transposed(a, b):
    """One adjacent transposition apart (passwrod/password)."""
    if len(a) != len(b) or a == b:
        return False
    diff = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return (len(diff) == 2 and diff[1] == diff[0] + 1
            and a[diff[0]] == b[diff[1]]
            and a[diff[1]] == b[diff[0]])


def _skeleton_near_credential(value, variants):
    """Wrong-slot lookalike forms (p\u0275ssword, s\u0275cret,
    t\u056eoken, t\u0275k\u04e9n, t\u02753n with a digit tail):
    the confusable fold lands within two edits of a credential
    word (s\u0275cr\u0275t distance-2 included). Gated on
    non-ASCII presence in the original, not on the fold table
    changing a character, so unlisted lookalikes (Latin
    t-stroke family, B4-R31) still get the check; plain ASCII
    near-words (possword, tokon) are untouched -- general fuzzy
    matching would manufacture false blocks."""
    non_ascii = any(ord(c) > 127 for c in value)
    # Encoding is itself an obfuscation signal (B4-R42): a value
    # that only reaches assword-12345678 after percent/entity/
    # escape decoding is a manufactured near-credential, so the
    # skeleton check applies to decoded ASCII seeds too. Plain
    # unencoded ASCII near-words stay untouched.
    decoded_seed = len(variants) > 3
    if not non_ascii and not decoded_seed:
        return False
    long_words = ("token", "secret", "password", "passwd",
                  "passphrase", "passcode", "passkey", "apikey",
                  "credential", "bearer", "session", "cookie",
                  "privatekey", "accesskey", "secretkey",
                  "authkey", "masterkey")
    for i, variant in enumerate(variants):
        if i % 3 == 2:
            continue  # aggressive leet manufactures near-words
        if not non_ascii and i < 3:
            continue  # raw ASCII seed: no obfuscation signal
        # No digit-presence precondition (B4-R37): a letter-only
        # entropy tail (s\u0275cr\u0275t-abcdefgh) reaches the
        # same skeleton check as a digit tail.
        segments = _segments(variant)
        for seg in segments:
            core = seg.rstrip("0123456789")
            if (len(core) < 4 or len(core) > 14
                    or core in _CREDENTIAL_WORDS):
                continue
            if _benign_covered(seg, 0, len(core)):
                continue
            if any(_edit_distance_le(core, w, 1)
                   or _transposed(core, w)
                   for w in long_words):
                return True
    # Distance-2 only when every mismatched position was a
    # non-ASCII lookalike in the raw token (s\u0275cr\u0275t):
    # p\u0275ssion (vs session) and t\u014dky\u014d (vs token)
    # mismatch at plain-ASCII positions and stay legit.
    if True:
        # Raw segment joins too, so a separator-split lookalike
        # (s\u0275.cret-abcdefgh) joins to the same skeleton;
        # short credential words (key/pass/auth/cred/pin) check
        # distance-1 with the mismatch at a non-ASCII position.
        raw_parts = [t for t in re.split(
            r"[^0-9A-Za-z\u0080-\uFFFF]+", value) if t]
        # Confusable spelling of an exact credential word is an
        # obfuscation signal: ŧoken-abc rejects at the same tail
        # length where plain token-abc is legit, because the
        # plain form has no obfuscation (B4-R49).
        for _part in raw_parts:
            if any(ord(c) > 127 for c in _part) and \
                    _normalize(_part).lower().rstrip(
                        "0123456789") in _CREDENTIAL_WORDS and \
                    len(raw_parts) > 1:
                return True
        joins = []
        for i in range(len(raw_parts)):
            for width in (1, 2, 3):
                if i + width <= len(raw_parts):
                    joins.append("".join(raw_parts[i:i + width]))
        for raw in joins:
            core_raw = raw.rstrip("0123456789")
            core = _normalize(core_raw).lower()
            if (len(core) < 3 or len(core) > 14
                    or core in _CREDENTIAL_WORDS
                    or len(core) != len(core_raw)):
                continue
            if _benign_covered(core, 0, len(core)):
                continue
            for word in long_words + ("key", "pass", "auth",
                                      "cred", "pin", "otp"):
                if len(word) != len(core):
                    continue
                mismatches = [i for i, (a, b) in enumerate(
                    zip(core, word)) if a != b]
                if mismatches and len(mismatches) <= 2 and all(
                        ord(core_raw[i]) > 127
                        for i in mismatches):
                    return True
    return False


def _credential_shape_any(value, variants):
    """Credential-shape matchers (infix/compact/glue/prefix/weak)
    for EVERY string value, discarded fields included (B4-R22):
    the sync contract is "no credentials accepted", so a note or
    unknown-key value shaped like password-12345678 rejects just
    like a stored ref. Prose is protected structurally, not by
    skipping the matcher: a no-whitespace value is ref-shaped and
    gets the full infix check; a prose value gets the per-letter
    compact check plus the infix check on each ref-shaped token
    (digit- or separator-bearing), so "token budget 5000
    exceeded" and "password length policy 12 chars" pass while
    "see password-12345678 here" rejects. Long-opaque/hex/JSON
    heuristics stay stored-field-only (agent ids, timestamps and
    discarded prose are not refs)."""
    stripped = value.strip().lower()
    if stripped in _WEAK_VALUES - {"qwerty"}:
        return True
    for token in re.split(r"\s+", stripped):
        # "password" alone is a dictionary word in prose and bare
        # "qwerty" is a keyboard layout; the other weak values
        # are credential material as tokens too. Tailed/glued
        # qwerty (qwerty-12345678, xqwerty) rejects below.
        if token.strip("\"'()[]{}<>,;:") in \
                _WEAK_VALUES - {"password", "qwerty"}:
            return True
    # Weak value with a separator/digit tail (hunter2-12345678,
    # letmein-12345678, Cyrillic-folded forms) or prefix/suffix
    # glue (xhunter2, myhunter2x, B4-R39): substring semantics on
    # the canonical segment, not prefix anchoring. "password"
    # is excluded so password-manager / passwordless stay legit.
    for i, variant in enumerate(variants):
        if i % 3 == 2 or _descriptive_compound_any(value, variants):
            # Descriptive compound + digit tail manufactures a
            # weak substring (bearertoken12345678 contains
            # token123); the compound check already excludes
            # weak/credential/entropy tails.
            continue
        if not any(w in variant.lower()
                   for w in _WEAK_VALUES - {"password"}):
            continue
        segments = _segments(variant)
        for seg in segments:
            for weak in _WEAK_VALUES - {"password"}:
                if weak not in seg:
                    continue
                if seg.rstrip("0123456789") in (
                        "qwertyuiop", "qwertyui", "asdfghjkl",
                        "zxcvbnm"):
                    continue  # keyboard layout name (B4-R45)
                if seg == "qwerty":
                    # Bare/descriptive qwerty (keyboard-qwerty,
                    # keyboard layout qwerty) is a layout name;
                    # digit/entropy-tailed qwerty is weak.
                    if any(other != seg and (
                            any(c.isdigit() for c in other)
                            or (len(other) >= 6 and (
                                not any(c in "aeiou"
                                        for c in other)
                                or any(
                                    all(ord(other[i + j + 1])
                                        - ord(other[i + j]) == d
                                        for j in range(3))
                                    for i in range(len(other) - 3)
                                    for d in (1, -1)))))
                           for other in segments):
                        return True
                    continue
                return True
    # Descriptive cover runs in the same pipeline order for
    # encoded seeds (B4-R57): &#x70;assword-policy-12345678
    # has a descriptive parse, so the ambiguous Fassword
    # parse does not manufacture a skeleton hit. Encoded
    # value shapes (password-banana) get no cover.
    if not _descriptive_compound_any(value, variants) and \
            _skeleton_near_credential(value, variants):
        return True
    for i, variant in enumerate(variants):
        text = variant.strip()
        if not text:
            continue
        if re.fullmatch(r"(?i)(?:auth0|oauth2)[-_]\d+", text):
            continue
        if i % 3 == 2 and re.fullmatch(
                r"(?i)(?:auth0|oauth2)[-_]\d+",
                variants[i - 2].strip()):
            continue  # aggressive fold of an exempt Auth0/OAuth2 ref
        if not any(c.isspace() for c in text):
            if len(text) > 512:
                # Oversized discarded value: segment analysis is
                # only worthwhile when a credential hint survives
                # separator stripping / digit-preserving leet fold
                # (keeps 50k screening sub-second).
                compacts = [re.sub(r"[^a-z0-9]", "", text.lower())]
                if re.search(r"[A-Za-z][0134578](?:[^A-Za-z0-9]|$)"
                             r"|(?:^|[^A-Za-z0-9])[0134578][A-Za-z]",
                             text):
                    compacts.append(re.sub(
                        r"[^a-z0-9]", "",
                        _leet_fold_digit_preserving(text).lower()))
                if not any(re.search(
                        r"token|secret|password|passwd|passphrase"
                        r"|passcode|passkey|pwd|pswd|cred|bearer"
                        r"|session|auth|cookie|apikey|privatekey"
                        r"|accesskey|secretkey|authkey|masterkey"
                        r"|key|pass|pin|otp|tok", compact)
                        for compact in compacts):
                    continue
            if _descriptive_compound_any(value, variants) \
                    or any(_provider_descriptive(v.strip()) for v in variants[::3]):
                continue  # bearer-token-header, myauth0-... (R45)
            if _infix_credential(text) or _CREDENTIAL_PREFIX_RE.match(text):
                return True
            continue
        # Prose: per-letter compact obfuscation across spaces
        # (p a s s w o r d-12345678) via the compact core/gate.
        for folded in (text, _leet_fold_digit_preserving(text)):
            compact = re.sub(r"[^a-z0-9]", "", folded.lower())
            core = compact.rstrip("0123456789")
            if (core in _CREDENTIAL_WORDS and core != "word"
                    and len(compact) - len(core) >= 2):
                return True
            segs = _segments(folded)
            if (sum(1 for seg in segs if len(seg) == 1) >= 3
                    and _compact_credential(
                        compact, obfuscated=True,
                        boundaries=_segment_boundaries(segs))):
                return True
            # Short-segment prose obfuscation starting with the
            # credential word (t0 k3 n abcdefgh); ordinary prose
            # with short words (a key is on) does not start with
            # a long credential word in compact form.
            if sum(1 for seg in segs if len(seg) <= 2) >= 3 and any(
                    compact.startswith(w)
                    and len(compact) - len(w) >= 2
                    and not _benign_covered(compact, 0, len(w))
                    for w in _CREDENTIAL_SUBSTRINGS):
                return True
        for token in re.split(r"\s+", text):
            tok = token.strip("\"'()[]{}<>,;:")
            if not tok:
                continue
            if re.fullmatch(r"(?i)(?:auth0|oauth2)[-_]\d+", tok):
                continue
            # Base64 credential embedded in prose (see <b64 of
            # password=...> here): decode-and-inspect ref-shaped
            # tokens in every field (B4-R34). Benign base64 prose
            # decodes to non-credential text and passes.
            if (len(tok) >= 8
                    and any(c.isdigit() or c in "=+/" for c in tok)
                    and re.fullmatch(r"[A-Za-z0-9+/=_-]+", tok)):
                decoded = _base64_decoded(tok)
                if decoded and decoded != tok and (
                        decoded.strip().lower()
                        in _CREDENTIAL_WORDS | _WEAK_VALUES
                        or _secret_shaped_value(decoded, _depth=2)):
                    return True
            if (any(c.isdigit() for c in tok)
                    or any(c in tok for c in "-_./\\")):
                if not _descriptive_compound(tok) and (
                        _infix_credential(tok)
                        or _CREDENTIAL_PREFIX_RE.match(tok)):
                    return True
    return False


def _secret_shaped_value(value, stored_field=False, _depth=0):
    """True if a string looks like a credential. Stored text fields
    (account_ref/provider/unit) get the stricter long-token heuristic
    on top of the strong patterns applied to every string value.
    All matching runs on normalized variants (see _normalize), and
    strong patterns also run on a whitespace-compacted variant so
    inner-space spellings (ASIA 1234..., pass word: ...) match."""
    if not isinstance(value, str) or not value:
        return False
    if _UUID_RE.match(value.strip()):
        return False  # UUID refs are identifiers (B4-R13, both paths)
    if re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}"
            r"(?::\d{2}(?:\.\d+)?)?"
            r"(?:[Zz]|[+-]\d{2}:?\d{2})?",
            value.strip()):
        return False  # ISO timestamp identifier shape (observed_at)
    variants = _screen_variants(value)
    # Shape layer on the plain and every decoded seed variant
    # (leet folds manufacture tails out of base64/digit
    # segments; leet credential spellings are judged by the
    # infix/prose pipelines): same tail judgment on every
    # entry path.
    for i, variant in enumerate(variants):
        if i % 3 == 0 and _shape_tail_hit(
                variant, _depth,
                _descriptive_compound_any(value, variants)):
            return True
    for i, variant in enumerate(variants):
        compact = re.sub(r"\s+", "", variant)
        # Descriptive bearer-token compound is exempt from the
        # bearer[-_]<tail> strong pattern only (B4-R45); every
        # other strong pattern still applies.
        patterns = (_SECRET_VALUE_PATTERNS[1:]
                    if _descriptive_compound_any(value, variants)
                    else _SECRET_VALUE_PATTERNS)
        if any(p.search(variant) or p.search(compact)
               for p in patterns):
            return True
        # No AWS grammar on aggressive leet variant: 41d4 -> AIDA
        # manufactured prefixes out of UUID segments (B4-R13).
        if i % 3 != 2 and _aws_compact_hit(variant):
            return True
    if _depth < 3:
        decoded = _base64_decoded(value)
        if decoded and decoded != value and (
                decoded.strip().lower() in _CREDENTIAL_WORDS
                or decoded.strip().lower() in _WEAK_VALUES
                or _secret_shaped_value(
                    decoded, stored_field=stored_field,
                    _depth=_depth + 1)):
            return True
        # Wrapped/glued base64 in any field (B4-R40), screened on
        # the raw value and the entity/percent-decoded canonical
        # variant, so &#40;<b64>&#41; reaches the same extraction.
        if _base64_credential_hit(value, _depth):
            return True
        # Every decoded seed (percent/entity/escape fixed points,
        # incl. %3D padding) gets the same extraction, so write
        # and read share one判定 (B4-R43).
        for i in range(3, len(variants), 3):
            if _base64_credential_hit(variants[i], _depth):
                return True
    # Prose credentials in ANY field, discarded included (B4-R12):
    # "password hunter", "password is hunter2", "pin 1234".
    # Plain/leet variants only: the aggressive leet variant
    # manufactures digit-bearing values out of prose
    # (manager123 -> manageri2e, B4-R33).
    for i, variant in enumerate(variants):
        if i % 3 == 2:
            continue
        # Subject normalization at the token layer (B4-R53-R1):
        # every separator spelling of a compound subject is
        # the same subject for value binding -- pass word /
        # pass_word / pass.word / pass/word / pass--word /
        # pass phrase / api key / secret key / access token /
        # client secret all bind like password / apikey.
        variant = re.sub(
            r"(?i)\bpass[^A-Za-z0-9]+(word|phrase|code|key)\b",
            r"pass\1", variant)
        variant = re.sub(
            r"(?i)\b(api|private|access|secret|auth|master"
            r"|signing|encryption|session)[^A-Za-z0-9]+key\b",
            r"\1key", variant)
        variant = re.sub(
            r"(?i)\b(?:access|refresh|auth|id)"
            r"[^A-Za-z0-9]+token\b", "token", variant)
        variant = re.sub(
            r"(?i)\bclient[^A-Za-z0-9]+secret\b",
            "secret", variant)
        variant = re.sub(
            r"(?i)\bsession[^A-Za-z0-9]+cookie\b",
            "sessioncookie", variant)
        variant = re.sub(
            r"(?i)\bbearer[^A-Za-z0-9]+tokens?\b",
            "bearer", variant)
        for m in re.finditer(
                r"(?i)\b(password|passwd|passphrase|passcode|token"
                r"|secret|apikey|api[\s_-]?key|auth|key|pin|otp|pwd"
                r"|credentials|credential|bearer|pass|cred|session"
                r"|cookie|oauth|sessioncookie|accesstoken"
                r"|refreshtoken|authtoken|clientsecret)"
                # Separators: is / : / = / dash / arrow / em-dash /
                # pipe (password - hunter2, password -> hunter2,
                # password | hunter2), B4-R27. Value floor 2, so
                # short explicit values (password - ab) reject.
                r"(\s+is\s*[:=]?\s+|\s*[:=]\s*"
                r"|\s+(?:->|\u2014|\u2013|\||-)\s+"
                r"|\s*(?:->|\|)\s*|\s+)"
                r"(\S{2,})(.*)$",
                variant, re.M | re.S):
            subject = re.sub(r"[\s_-]+", "",
                             m.group(1).lower())
            _sep = m.group(2)
            _explicit = bool(re.search(
                r"\bis\b|[:=]|->|\|", _sep))
            val = m.group(3).strip(".,;:!?\"'()[]{}<>")
            trailing = m.group(4).strip()
            low = val.lower()
            _trail = [t.strip(".,;:!?\"'()[]{}<>")
                      for t in re.split(r"[\s_\-./\\|]+", trailing)
                      if t.strip(".,;:!?\"'()[]{}<>")]
            _trail = [t for t in _trail
                      if t not in ("=", ":", "->", "|")]
            _trail_low = [t.lower() for t in _trail]
            _joined = []
            for _t in _trail_low:
                if _joined and _joined[-1].isdigit() \
                        and _t.isdigit() and "." in trailing:
                    _joined[-1] = _joined[-1] + "." + _t
                else:
                    _joined.append(_t)
            _trail_low = _joined
            _state_words = {
                "down", "up", "expired", "reset", "refreshed",
                "valid", "invalid", "required", "failed",
                "rotated", "changed", "updated", "revoked",
                "locked", "unlocked", "enabled", "disabled",
                "active", "inactive", "healthy", "degraded",
                "improved", "complete", "pending", "approved",
                "denied", "available", "unavailable", "blocked",
                "allowed", "suspended", "verified", "missing",
                "created", "deleted", "open", "ready", "ok",
                "okay"}
            _unit_words = {
                "days", "day", "hours", "hour", "minutes",
                "minute", "seconds", "second", "weeks", "week",
                "months", "month", "years", "year", "chars",
                "char", "percent", "ms", "s", "m", "h",
                "requests", "attempts", "errors", "times"}
            def _trail_value_hit(tokens):
                # Whole-phrase judgment (B4-R56-R1): after a
                # metric value or state word, a trailing weak /
                # concrete / entropy token is a swallowed
                # value; descriptive/time trail is phrase
                # material (token count is 42 window rejects,
                # password age is 90 days accepts).
                for t in tokens:
                    if t in _unit_words or t in _state_words:
                        continue
                    if _bound_concrete(t) or \
                            _tail_entropy_segment(t) or \
                            t.isdigit():
                        return True
                return False
            def _bound_hit(tokens):
                # Filler chain binding (B4-R53-R1): repeated
                # fillers and copula/prepositions are skipped;
                # the bound token is judged by shape -- a
                # descriptive/state/metric bound noun is a
                # phrase (secret value report/policy), a weak
                # or concrete bound noun is a value (secret
                # value value window, secret value garden).
                bound = [t for t in tokens if t not in (
                    "is", "are", "was", "were", "equals", "on",
                    "in", "for", "at", "of", "to", "with", "by",
                    "from") and t not in _FILLER_NOUNS]
                if not bound:
                    return False
                t = bound[0]
                if t in _BOUND_CONCRETE_NOUNS:
                    return True
                if _descriptive_tail(t) or t in _state_words \
                        or t in _METRIC_NOUNS:
                    return _trail_value_hit(bound[1:]) \
                        if t in _state_words else False
                return True
            if low in ("is", "are", "was", "were", "been"):
                if _trail_low and (
                        _trail_low[0] in _state_words
                        or _descriptive_tail(_trail_low[0])):
                    if _trail_value_hit(_trail_low[1:]):
                        return True
                    continue
                return True
            if (low in _BOUND_CONCRETE_NOUNS
                    or _bound_book(low)) and \
                    _trail_low[:1] in (["ok"], ["okay"]) and \
                    low not in _PROSE_SUBJECT_BENIGN.get(
                        subject, ()):
                return True
            if (low in _BOUND_CONCRETE_NOUNS
                    or _bound_book(low)) and \
                    low not in _PROSE_SUBJECT_BENIGN.get(
                        subject, ()):
                # Bound head in prose: an ordinary sentence/
                # descriptive phrase trail accepts (secret
                # garden is a book, secret window report);
                # a digit/sequential/entropy/weak trail is a
                # swallowed value, judged like the digit tail
                # (secret window abcdefgh like 12345678).
                if _trail_low and _phrase_trail_ok(_trail_low):
                    continue
                if any(t.isdigit() or _sequential_alpha(t)
                       or _tail_entropy_segment(t)
                       or _weak_word(t)
                       or t in _BOUND_CONCRETE_NOUNS
                       or _bound_book(t)
                       or t in _FILLER_NOUNS
                       for t in _trail_low):
                    return True
                if not _trail_low:
                    return True
            if low == "number" and any(
                    t.isdigit() or _sequential_alpha(t)
                    for t in _trail_low):
                # Credential number is material for every
                # credential subject (token/secret/auth/key/
                # session/cookie/bearer/oauth/cred/credential
                # number is 42), B4-R56-R1-R1-R1.
                return True
            if _is_descriptive(low) or low in \
                    _PROSE_SUBJECT_BENIGN.get(subject, ()):
                if low in _FILLER_NOUNS:
                    if _bound_hit(_trail_low):
                        return True
                    continue
                if _explicit and _bound_concrete(low) \
                        and low not in _PROSE_SUBJECT_BENIGN.get(
                            subject, ()):
                    return True
                if _explicit and low not in _PROSE_BENIGN_FINAL \
                        and low not in _METRIC_NOUNS \
                        and low not in _state_words:
                    return True
                if low in _state_words and \
                        _trail_value_hit(_trail_low):
                    return True
                # Metric phrase by numeric/unit shape, not a
                # metric-noun list (B4-R56-R1-R1): a descriptive
                # noun phrase (auth uptime / token throughput /
                # secret inventory / password entropy) followed
                # by a copula + numeric/unit value, or directly
                # by a numeric/unit value, is a metric phrase.
                # Bound/weak/filler nouns never open one
                # (secret window is 99 stays bound).
                _metric_ctx = not _bound_concrete(low) \
                    and not _weak_word(low) \
                    and low not in _FILLER_NOUNS \
                    and low != "number"
                _j = 0
                while _j < len(_trail_low):
                    _t = _trail_low[_j]
                    if _bound_concrete(_t) or \
                            _weak_word(_t) or \
                            _t in _FILLER_NOUNS:
                        _metric_ctx = False
                    elif _is_descriptive(_t):
                        _metric_ctx = True
                    if _t in _FILLER_NOUNS and \
                            _j + 1 < len(_trail_low):
                        if _bound_hit(_trail_low[_j + 1:]):
                            return True
                    if _t in _PROSE_SUBJECTS and \
                            _j + 1 < len(_trail_low):
                        _next = _trail_low[_j + 1]
                        if _bound_concrete(_next) or \
                                _tail_entropy_segment(_next):
                            return True
                    if _t in ("is", "are", "was", "were",
                              "equals") and \
                            _j + 1 < len(_trail_low):
                        _next = _trail_low[_j + 1]
                        if _metric_ctx and (
                                _next.isdigit()
                                or re.fullmatch(
                                    r"\d+(?:\.\d+)?(?:ms|s|m|h|%|chars?)?",
                                    _next)):
                            if _trail_value_hit(
                                    _trail_low[_j + 2:]):
                                return True
                            break
                        if _next in _state_words:
                            if _trail_value_hit(
                                    _trail_low[_j + 2:]):
                                return True
                            break
                        if _next not in _PROSE_BENIGN_FINAL \
                                and _next not in (
                                    "too", "very", "so"):
                            return True
                    if (_t.isdigit() or re.fullmatch(
                            r"\d+(?:\.\d+)?(?:ms|s|m|h|%|chars?)", _t)):
                        if _metric_ctx:
                            if _trail_value_hit(
                                    _trail_low[_j + 1:]):
                                return True
                            break
                        if len(_t.rstrip("msh%")) >= 4 or \
                                low == "number":
                            return True
                    if _t in _WEAK_VALUES or \
                            _tail_entropy_segment(_t):
                        return True
                    _j += 1
                continue
            if trailing and low.rstrip("0123456789") \
                    in _PROSE_BENIGN_FINAL:
                continue  # password manager123 review
            # Value-shaped = digit-bearing OR entropy (>=6 alnum
            # non-dictionary, password xqzwkjmp ok) OR bare-final
            # outside the benign set (B4-R33). Plain-English
            # notes with more words following pass.
            if any(c.isdigit() for c in val):
                return True
            if _entropy_value(val):
                return True
            if not trailing:
                return True
            # Dictionary value after a value-bearing subject
            # (B4-R44): password banana ok + trailing word is
            # still a disclosed value; tokenized, not
            # end-anchored. Benign subjects (password policy/
            # manager/required) exempt via _PROSE_BENIGN_FINAL.
            if len(val) <= 2 and re.match(
                    r"(?i)is\s+(?:too|very|so)\b", trailing):
                continue  # password - ab is too short (status)
            if subject in _PROSE_SUBJECTS \
                    and val.isalpha() and len(val) >= 2:
                return True
    # Bearer with an explicit separator value (bearer: abc123)
    # is covered above; bearer[-_]entropy by the strong pattern.
    if re.fullmatch(r"(?i)t0k3n|s3cr3t", value.strip()):
        return True  # bare leet word, consistent with p455/k3y
    if (any(c.isdigit() or c in "@$" for c in value)
            and variants[2].strip().lower() in _CREDENTIAL_WORDS):
        return True  # t0ken / s3cret / 53cr37 partial leet
    if _credential_shape_any(value, variants):
        return True  # infix/compact/glue on every field (B4-R22)
    if not stored_field:
        return False
    text = variants[0].strip()
    if re.fullmatch(r"(?i)(?:auth0|oauth2)[-_]\d+", text):
        return False  # legit provider identifier + numeric tail
    if not _descriptive_compound_any(value, variants) \
            and not any(_provider_descriptive(v.strip()) for v in variants[::3]) and any(
            _infix_credential(v.strip()) for v in variants
            if not any(c.isspace() for c in v.strip())):
        # Whitespace prose is judged by the prose binding
        # rules, not by ref-shaped infix on the joined
        # segments (secret scanning on mango, B4-R56/R57).
        return True  # every variant incl. decoded (B4-R8/R9)
    decoded = _base64_decoded(value)
    if (decoded and " " in decoded
            and not _secret_shaped_value(decoded, _depth=3)):
        return False  # benign base64 prose, decode-and-inspect
    if re.search(r"\{\s*(?:[\"'][^\"']{1,64}[\"']"
                 r"|[A-Za-z0-9_.-]{1,64})\s*:", text):
        # JSON/object-shaped assignment in a stored field, whatever
        # the key spelling: {"p4ssw0rd": "hunter2"}.
        return True
    if _benign_b64_candidate(text.strip()):
        return False  # benign base64 descriptive prose
    compact = re.sub(r"\s+", "", text)
    if re.fullmatch(r"[0-9a-fA-F]{32,}", compact):
        return True  # hex digest/key shape, inner spaces included
    if not _descriptive_compound_any(value, variants) and any(
            _CREDENTIAL_PREFIX_RE.match(v.strip())
            for v in variants):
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
