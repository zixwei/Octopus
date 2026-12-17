"""Native-agent products: the agent itself, not an API model window.

最高指令 (2026-12-16): Octopus adapts the agent product itself --
the body that carries the user's own sessions and tasks -- with
identity binding, session recovery, task sync and permission audit.
A base_url/key/model chat-completions call is an API model member,
never ChatGPT/Codex/Grok/Grok Bot/Cursor, however it is labelled.
An entry with no handshake evidence is a fake entry: it must read
"待本体握手", never "已连接".

This module is the single registry of those five products. The
official channels themselves live in app.oauth_mcp / app.remote_mcp
(product session calls Octopus tools over MCP with an OAuth token
bound to one Active agent), app.codex_runner (official Codex
SDK/app-server, thread start/resume) and app.vendor_runners (xAI
Responses remote-MCP runner; Cursor Cloud Agents API runner).
"""
import re
import unicodedata
from datetime import datetime, timezone

from app.unicode_fold import UNICODE_FOLD_MAP

# key -> (display label, accepted self-reported product aliases,
#         hub_can_wake: an official Hub-triggered execution path
#         exists; False means the product session must call in --
#         Hub task assignment alone executes nothing, and the UI and
#         docs must say so instead of implying a dispatchable member)
NATIVE_PRODUCTS = {
    "chatgpt": (
        "ChatGPT",
        {"chatgpt", "openai chatgpt", "chat gpt", "chatgpt api",
         "chatgptapi", "openaichatgpt"},
        False,  # plugin/MCP in the user's session; no wake API
    ),
    "codex": (
        "Codex",
        {"codex", "openai codex", "codex cli", "codex api",
         "codexcli", "codexapi", "openaicodex"},
        True,  # official SDK/app-server runner (explicit opt-in)
    ),
    "grok": (
        "Grok",
        {"grok", "xai grok", "grok api", "grokapi", "xaigrok"},
        True,  # xAI Responses remote-MCP runner (explicit opt-in);
        # an API runner, not the Grok product session -- docs say so
    ),
    "grok-bot": (
        "Grok Bot",
        {"grok bot", "grokbot", "xai grok bot", "grok bot api",
         "grokbotapi", "xaigrokbot"},
        False,  # custom MCP connector only; no public wake API found
    ),
    "cursor": (
        "Cursor",
        {"cursor", "cursor ai", "cursor editor", "cursor api",
         "cursorai", "cursorapi", "cursoreditor"},
        True,  # Cloud Agents API runner (explicit opt-in)
    ),
}


# Visual-respelling fold, mirrored from the desktop connect-code
# guard (flutter connectable_agents.dart _foldUnicode/_compactSlug/
# _equivalenceFold + unicode_fold.dart closure table, #292/#297).
# Hand enumeration diverged from that table (#304 wuse FAIL F-B:
# 12460/25767 single-substitution bypasses), so the table is
# generated into app/unicode_fold.py by scripts/gen_unicode_fold.py
# and a consistency test pins the two together.


def _fold_unicode_once(raw: str) -> str:
    out = []
    for ch in raw:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            out.append(" ")
        else:
            out.append(UNICODE_FOLD_MAP.get(code, ch))
    return "".join(out)


def _fold_unicode(raw: str) -> str:
    current = raw
    for _ in range(4):
        nxt = _fold_unicode_once(current)
        if nxt == current:
            break
        current = nxt
    return current


# Leet symbols/digits the fold table leaves alone (#304 F-G,
# residual F-G2 siblings). "6" reads as both g and b, per
# position (F-G3). Leet symbols also read as plain separators
# inserted into a word (F-A2: C+ursor), so compact matching
# tries the mapped reading and the symbol-deleted reading,
# same dual-reading precedent as vertical bars / "6".
_LEET = str.maketrans({"@": "a", "$": "s", "+": "t", "9": "g",
                       "3": "e", "4": "a", "5": "s", "7": "t",
                       "\u20ac": "e", "!": "i", "(": "c",
                       "\u00a7": "s", "8": "b", "<": "k",
                       "\u00a2": "c"})
_LEET_SYMBOLS = "@$+\u20ac!(\u00a7<\u00a2"


_BRACKETS = str.maketrans({
    "\u2768": "(", "\u2769": ")", "\u27e8": "(", "\u27e9": ")",
    "\u3010": "[", "\u3011": "]", "\u3008": "(", "\u3009": ")",
    "\uff3b": "[", "\uff3d": "]", "\u2045": "[", "\u2046": "]",
})


def _strip_qualifiers(value: str) -> str:
    """Drop trailing parenthetical qualifiers ("ChatGPT (OpenAI)",
    "ChatGPT\u2768beta\u2769" after folding) but never the whole
    label: "(ChatGPT)" is the label itself (#304 F-F). Nested
    ("ChatGPT ((OpenAI))", "Grok [[xAI]]"), extra-closer and
    unclosed-tail ("ChatGPT (OpenAI") forms strip too (#304
    residual F-F2); the caller re-runs normalization on the
    result, so a qualifier hiding a respelling still folds."""
    value = value.translate(_BRACKETS)
    while True:
        v = value.strip()
        if not v:
            return value
        if v[-1] in ")]}":
            depth = 0
            idx = None
            for i in range(len(v) - 1, -1, -1):
                if v[i] in ")]}":
                    depth += 1
                elif v[i] in "([{":
                    depth -= 1
                    if depth == 0:
                        idx = i
                        break
            if idx is None:
                if len(v) == 1:
                    return value
                value = v[:-1]  # extra closer, retry
                continue
            prefix = v[:idx].strip()
            if not prefix:
                return value
            value = prefix
            continue
        last_open = max(v.rfind(c) for c in "([{")
        if last_open > 0:
            tail = v[last_open:]
            if not any(c in tail for c in ")]}"):
                prefix = v[:last_open].strip()
                if prefix:
                    value = prefix
                    continue
        return value


def _normalize(product) -> str:
    """Spaced normalization: fold visual respellings with the Dart
    closure table, strip trailing qualifiers, treat any
    non-alphanumeric run as a separator. Exact alias match after
    this catches word-boundary respellings; _compact_key below
    catches separator insertion inside a word (#304 F-A).
    Non-strings normalize to "" instead of raising."""
    if not isinstance(product, str):
        return ""
    value = _fold_unicode(product)
    # Strip (c)/(r)/TM before NFKD decomposes TM into letters.
    value = value.translate(str.maketrans("", "", "\u00a9\u00ae\u2122"))
    value = unicodedata.normalize("NFKD", value)
    value = "".join(
        ch for ch in value
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me", "Mc"))
    value = _fold_unicode(value).lower()
    value = _strip_qualifiers(value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _equivalence_fold(compact: str) -> str:
    """ASCII visual equivalence, same as Dart _equivalenceFold
    plus cl->d (#304 F-C + residual observation): rn->m,
    l/1->i, 0->o, cl->d, iterated to a fixed point. Candidate
    and aliases fold identically, so legitimate rn names
    (Ernest/Gernot) still miss every target."""
    current = compact
    for _ in range(4):
        nxt = (current.replace("rn", "m").replace("cl", "d")
               .replace("l", "i").replace("1", "i")
               .replace("0", "o"))
        if nxt == current:
            break
        current = nxt
    return current


def _compact_forms(product) -> set:
    """Compact forms (Dart _compactSlug口径): fold, leet-map,
    strip qualifiers, delete every non-[a-z0-9] -- separator
    insertion anywhere (C.ursor, C ursor), Hangul/braille
    fillers, Mc marks and legacy-row NULs all vanish (#304
    F-A/F-D/F-E/F-H). "6" yields both g and b readings."""
    if not isinstance(product, str):
        return set()
    # Vertical bars fold to "l" (I/l/1 equivalence), but a label
    # can also use them as separators ("grok|bot"): try both
    # readings so neither impersonation slips through.
    bars = "|\u00a6\uff5c\u2758\u2759\u275a"
    if any(ch in product for ch in bars):
        stripped = "".join(ch for ch in product if ch not in bars)
        as_l = "".join("l" if ch in bars else ch for ch in product)
        return _compact_forms(as_l) | _compact_forms(stripped)
    def _pipeline(raw):
        v = _fold_unicode(raw)
        v = v.translate(str.maketrans("", "", "\u00a9\u00ae\u2122"))
        v = unicodedata.normalize("NFKD", v)
        v = "".join(
            ch for ch in v
            if unicodedata.category(ch) not in ("Cf", "Mn", "Me", "Mc"))
        return _fold_unicode(v).lower()

    def _drop_symbols(s):
        return "".join(ch for ch in s if ch not in _LEET_SYMBOLS)

    def _drop_internal_digits(s):
        return "".join(
            ch for i, ch in enumerate(s)
            if not (ch.isdigit() and 0 < i < len(s) - 1
                    and s[i - 1].isalpha() and s[i + 1].isalpha()))

    # Dual readings (#304 residual F-A2/F-G2): leet symbols map
    # to letters (Cur$or, (ursor) and also delete as inserted
    # separators (C+ursor, C@ursor). Leet readings run on the
    # raw label too: the fold table itself maps some leet
    # symbols elsewhere (euro sign -> c, section sign -> V),
    # so a post-fold-only leet pass never sees them (Cod€x).
    # "(" mapping must not eat a qualifier bracket, so
    # strip-first and leet-first orders both run. Internal
    # digits delete as separators too (C7ursor); a trailing
    # digit is a version-like suffix and stays (Cursor7 /
    # ChatGPT 4 remain legitimate).
    candidates = set()
    for raw in {product, _drop_symbols(product),
                product.translate(_LEET)}:
        value = _pipeline(raw)
        stripped = _strip_qualifiers(value)
        bases = {value, stripped, _drop_symbols(value),
                 _drop_symbols(stripped)}
        for base in bases:
            candidates.add(base.translate(_LEET))
            candidates.add(_strip_qualifiers(base.translate(_LEET)))
            candidates.add(
                _drop_internal_digits(base).translate(_LEET))
    forms = set()
    for cand in candidates:
        compact = re.sub(r"[^a-z0-9]", "", cand)
        for reading in _six_readings(compact):
            forms.add(_equivalence_fold(reading))
    return {f for f in forms if f}


def _six_readings(compact: str) -> set:
    """Every per-position g/b reading of "6" (#304 residual
    F-G3: 6rok 6ot needs g then b in one label). Expansion is
    capped: a label far longer than any alias, or with more
    sixes than any alias has g/b slots, only needs the two
    uniform readings -- it cannot match an alias either way."""
    positions = [i for i, ch in enumerate(compact) if ch == "6"]
    if not positions:
        return {compact}
    if len(compact) > 20 or len(positions) > 8:
        return {compact.replace("6", "g"), compact.replace("6", "b")}
    readings = {compact}
    for i in positions:
        readings = {r[:i] + c + r[i + 1:]
                    for r in readings for c in "gb"}
    return readings


# Keys themselves are aliases too ("grok-bot" normalizes to
# "grok bot"); every alias above is stored pre-normalized and
# re-normalized here so the table cannot drift from _normalize.
_ALIAS_TO_KEY = {
    _normalize(alias): key
    for key, (_label, aliases, _wake) in NATIVE_PRODUCTS.items()
    for alias in aliases | {key}
}
_COMPACT_TO_KEY = {}
for _key, (_label, _aliases, _wake) in NATIVE_PRODUCTS.items():
    for _alias in _aliases | {_key}:
        for _form in _compact_forms(_alias):
            _COMPACT_TO_KEY[_form] = _key


def native_product_key(product) -> str:
    """Canonical native-product key for a self-reported product
    string, or "" when it is not one of the five native products.
    Fail-closed on spelling variants: spaced exact match plus
    compact-form match, both after the Dart closure fold."""
    key = _ALIAS_TO_KEY.get(_normalize(product), "")
    if key:
        return key
    for form in _compact_forms(product):
        key = _COMPACT_TO_KEY.get(form, "")
        if key:
            return key
    return ""


def is_native_product(product) -> bool:
    return bool(native_product_key(product))


def native_label(product) -> str:
    key = native_product_key(product)
    return NATIVE_PRODUCTS[key][0] if key else ""


def hub_can_wake(product) -> bool:
    key = native_product_key(product)
    return bool(key and NATIVE_PRODUCTS[key][2])


def handshake(tenant_id: str, agent_id: str, product) -> dict:
    """Handshake evidence for one agent, from Hub records only.

    verified: the product body has actually bound to this agent --
    an unrevoked, unexpired OAuth token (product session), a Codex
    runner thread, or a vendor runner thread. pending: a native
    product member exists but nothing has handshook yet; presenting
    it as connected would be a fake entry. not_native: ordinary
    member, this axis does not apply.

    Evidence kinds and timestamps only -- never a token value.
    """
    key = native_product_key(product)
    if not key:
        return {"state": "not_native", "product_key": "",
                "evidence": [], "last_handshake_at": None,
                "hub_can_wake": False}
    from app import storage

    now = datetime.now(timezone.utc).isoformat()
    evidence = []
    stamps = []
    with storage.connect() as conn:
        row = conn.execute(
            "SELECT MAX(COALESCE(last_used_at, created_at)) AS at "
            "FROM oauth_tokens WHERE tenant_id = ? AND agent_id = ? "
            "AND revoked_at IS NULL AND expires_at > ?",
            (tenant_id, agent_id, now),
        ).fetchone()
        if row and row["at"]:
            evidence.append("oauth")
            stamps.append(row["at"])
        for table, kind in (("codex_threads", "codex_thread"),
                            ("vendor_threads", "vendor_thread")):
            row = conn.execute(
                f"SELECT MAX(updated_at) AS at FROM {table} "
                "WHERE tenant_id = ? AND agent_id = ?",
                (tenant_id, agent_id),
            ).fetchone()
            if row and row["at"]:
                evidence.append(kind)
                stamps.append(row["at"])
    return {
        "state": "verified" if evidence else "pending",
        "product_key": key,
        "evidence": evidence,
        "last_handshake_at": max(stamps) if stamps else None,
        "hub_can_wake": NATIVE_PRODUCTS[key][2],
    }
