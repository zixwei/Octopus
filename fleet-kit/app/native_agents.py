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
    if not _FOLDABLE_RE.search(raw):
        return raw
    current = raw
    for _ in range(4):
        nxt = _fold_unicode_once(current)
        if nxt == current:
            break
        current = nxt
    return current


# Leet symbols/digits the fold table leaves alone or folds
# elsewhere (#304 F-G, residual F-G2/F-G3, B1/B5/B6). A leet
# symbol has three readings, chosen per position independently
# (B1: C+od€x needs "+" deleted and "€" mapped in one label;
# ((ursor needs one "(" deleted and the other mapped):
# mapped to its letter, deleted as an inserted separator, or
# kept as itself (qualifier bracket / quote semantics).
# Symbols the fold table itself rewrites (euro/section/cent
# signs, sharp s, bars) are placeholder-protected before the
# fold pipeline so their leet reading survives (Cod€x,
# Curßor, ©ur$0r); symbols emerging from the fold/NFKD
# (fullwidth forms) are protected after it. "6" reads as both
# g and b per position (F-G3, _six_readings).
_LEET_SYMBOL_READINGS = {
    "@": "a", "$": "s", "+": "t", "\u20ac": "e", "!": "i",
    "(": "c", "\u00a7": "s", "<": "k", "\u00a2": "c",
    # B5 generic-leet siblings.
    "{": "c", "[": "c", "\u00a9": "c", "\u00b0": "o",
    "\u2218": "o", "\u2020": "t", "#": "h", "^": "a",
    "\u00df": "s", "\u00a3": "e", "\u01c3": "i",
    "\u2757": "i", "\u2039": "k", "\u00ab": "k",
    # Vertical bars read as "l" (I/l/1 equivalence) or as
    # separators ("grok|bot"), per position like the rest.
    "|": "l", "\u00a6": "l", "\uff5c": "l", "\u2758": "l",
    "\u2759": "l", "\u275a": "l",
}
_LEET_DIGITS = str.maketrans({"9": "g", "3": "e", "4": "a",
                              "5": "s", "7": "t", "8": "b"})
_PLACEHOLDER_OF = {
    ch: chr(0xE000 + i)
    for i, ch in enumerate(_LEET_SYMBOL_READINGS)
}
_PLACEHOLDER_READINGS = {
    placeholder: (ch, letter)
    for ch, letter in _LEET_SYMBOL_READINGS.items()
    for placeholder in [_PLACEHOLDER_OF[ch]]
}
_PROTECT_TRANSLATE = {ord(ch): ph for ch, ph in _PLACEHOLDER_OF.items()}
_UNPROTECT_TRANSLATE = {ord(ph): ch for ch, ph in _PLACEHOLDER_OF.items()}
_PUA_RE = re.compile("[\ue000-\ue0ff]")

# Every Unicode open/close bracket and quote bracket reads as
# "(" / ")" for qualifier stripping (B4: ChatGPT 《OpenAI》,
# ChatGPT ⟦OpenAI⟧; B6 quote groups “OpenAI” / «OpenAI»).
# All Ps/Pe/Pi/Pf codepoints are in the BMP.
_BRACKET_TRANSLATE = {
    code: "(" if unicodedata.category(chr(code)) in ("Ps", "Pi") else ")"
    for code in range(0x10000)
    if unicodedata.category(chr(code)) in ("Ps", "Pi", "Pe", "Pf")
}

# One-pass protect: leet symbols to placeholders, remaining
# open brackets to the "(" placeholder, close brackets to ")".
_PROTECT_ALL_TRANSLATE = dict(_BRACKET_TRANSLATE)
for _code, _target in list(_PROTECT_ALL_TRANSLATE.items()):
    if _target == "(":
        _PROTECT_ALL_TRANSLATE[_code] = _PLACEHOLDER_OF["("]
_PROTECT_ALL_TRANSLATE.update(_PROTECT_TRANSLATE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_DIGIT_RE = re.compile(r"\d")
_FOLDABLE_RE = re.compile(r"[^\x00-\x7f\ue000-\ue0ff]")
_EQUIVALENCE_RE = re.compile(r"rn|cl|[l10]")

# Multi-character leet (B6): Code><, C()dex, C|_|rs0r,
# C|-|atGPT, Gro|<. Each occurrence independently may or may
# not take the multi-character reading.
_BAR = r"[|\u00a6\uff5c\u2758\u2759\u275a]"
_MULTI_LEET_RE = re.compile(
    r"(?P<x>[>\uff1e][<\uff1c])"
    r"|(?P<o1>[(\uff08\ufe59][)\uff09\ufe5a])"
    r"|(?P<o2>[\[\uff3b\ufe5d][\]\uff3d\ufe5e])"
    r"|(?P<o3>[{\uff5b\ufe5b][}\uff5d\ufe5c])"
    r"|(?P<h>" + _BAR + r"[-\uff0d]" + _BAR + r")"
    r"|(?P<u>" + _BAR + r"[_\uff3f]" + _BAR + r")"
    r"|(?P<k>" + _BAR + r"[<\uff1c])"
)
_MULTI_LEET_LETTER = {"x": "x", "o1": "o", "o2": "o", "o3": "o",
                      "h": "h", "u": "u", "k": "k"}


def _multi_leet_variants(value: str) -> set:
    if not any(token in value for token in (
            "><", "()", "[]", "{}", "|", "\u00a6", "\uff5c",
            "\u2758", "\u2759", "\u275a", "\uff1e", "\uff08",
            "\uff3b", "\uff5b")):
        return {value}
    occurrences = [
        (m.start(), m.end(),
         _MULTI_LEET_LETTER[m.lastgroup])
        for m in _MULTI_LEET_RE.finditer(value)
    ]
    if not occurrences:
        return {value}
    if len(occurrences) > 6:
        subsets = [set(), set(range(len(occurrences)))]
        subsets += [{i} for i in range(len(occurrences))]
    else:
        subsets = [
            {i for i in range(len(occurrences)) if mask >> i & 1}
            for mask in range(1 << len(occurrences))
        ]
    variants = set()
    for subset in subsets:
        out = []
        pos = 0
        for i, (start, end, letter) in enumerate(occurrences):
            out.append(value[pos:start])
            out.append(letter if i in subset else value[start:end])
            pos = end
        out.append(value[pos:])
        variants.add("".join(out))
    return variants


def _protect(value: str, strip_pua: bool = False) -> str:
    """Placeholder-protect leet symbols from the fold pipeline
    and unify bracket/quote-bracket characters to ( / )."""
    if strip_pua:
        value = _PUA_RE.sub("", value)
    return value.translate(_PROTECT_ALL_TRANSLATE)


def _unprotect(value: str) -> str:
    return value.translate(_UNPROTECT_TRANSLATE)


def _expand_placeholders(value: str) -> set:
    """Per-position mapped/deleted/kept readings (B1). Full
    expansion up to 8 symbols (3**8 candidates); beyond that
    the three uniform readings plus single-position deviations
    -- a label with more symbols than any alias has slots
    cannot match except through near-uniform readings."""
    positions = [i for i, ch in enumerate(value)
                 if ch in _PLACEHOLDER_READINGS]
    if not positions:
        return {value}
    readings = [
        (letter, "", symbol)
        for symbol, letter in
        (_PLACEHOLDER_READINGS[value[i]] for i in positions)
    ]
    if len(positions) <= 8:
        choices = [()]
        for options in readings:
            choices = [c + (o,) for c in choices for o in options]
    elif len(value) > 256 and len(positions) > 20:
        # Adversarial-length guard: uniform readings only.
        choices = [tuple(r[uniform] for r in readings)
                   for uniform in range(3)]
    else:
        choices = []
        for uniform in range(3):
            base = tuple(r[uniform] for r in readings)
            choices.append(base)
            for i, options in enumerate(readings):
                for option in options:
                    if option != base[i]:
                        choices.append(
                            base[:i] + (option,) + base[i + 1:])
    variants = set()
    for choice in choices:
        out = []
        pos = 0
        for i, replacement in zip(positions, choice):
            out.append(value[pos:i])
            out.append(replacement)
            pos = i + 1
        out.append(value[pos:])
        variants.add("".join(out))
    return variants


def _strip_qualifiers(value: str) -> str:
    """Drop trailing parenthetical qualifiers ("ChatGPT
    (OpenAI)", "ChatGPT 《OpenAI》", "ChatGPT “OpenAI”") but
    never the whole label: "(ChatGPT)" is the label itself
    (#304 F-F). Nested, extra-closer and unclosed-tail forms
    strip too (residual F-F2, B4); the caller also keeps the
    unstripped reading, so "Grok (Bot)" still compacts to
    grokbot. Extra closers delete as a run, not one rescan
    per closer."""
    if not value.isascii() or any(c in value for c in "[]{}"):
        value = value.translate(_BRACKET_TRANSLATE)
    while True:
        v = value.strip()
        if not v:
            return value
        if v[-1] == ")":
            depth = 0
            idx = None
            for i in range(len(v) - 1, -1, -1):
                if v[i] == ")":
                    depth += 1
                elif v[i] == "(":
                    depth -= 1
                    if depth == 0:
                        idx = i
                        break
            if idx is None:
                stripped = v.rstrip(") ").strip()
                if not stripped or stripped == v:
                    return value
                value = stripped
                continue
            prefix = v[:idx].strip()
            if not prefix:
                return value
            value = prefix
            continue
        last_open = v.rfind("(")
        if last_open > 0 and ")" not in v[last_open:]:
            # Cut at the earliest opener of the trailing
            # unclosed segment in one step (repeated tail
            # stripping is O(n^2) on opener runs).
            segment = v.rfind(")") + 1
            first_open = v.find("(", segment)
            prefix = v[:first_open].strip()
            if prefix:
                value = prefix
                continue
        return value


def _strip_quote_qualifier(value: str) -> str:
    """Trailing straight-quote qualifier group (B6:
    ChatGPT "OpenAI", ChatGPT 'OpenAI', unclosed tail).
    Single-quote groups need a space before the opening
    quote so possessives ("Cursor's Editor") never strip."""
    v = value.strip()
    if len(v) < 2:
        return value
    if v[-1] in "\"'":
        quote = v[-1]
        idx = v.rfind(quote, 0, len(v) - 1)
        if idx > 0 and v[:idx].strip() and (
                quote == '"' or v[idx - 1].isspace()):
            return v[:idx].strip()
        return value
    for quote in "\"'":
        idx = v.rfind(quote)
        if idx > 0 and v[:idx].strip() and (
                quote == '"' or v[idx - 1].isspace()):
            return v[:idx].strip()
    return value


_EXTRA_CLOSER_QUALIFIER_RE = re.compile(
    r"^(.+?)[\s\-_/.]+([^\s()\[\]{}]+)[)\]}]+$")
_TRAILING_ALPHA_WORD_RE = re.compile(
    r"^(.+?)[\s\-_/.]+([^\W\d_]+)$", re.UNICODE)


def _strip_extra_closer_qualifier(value: str):
    """Qualifier word plus unmatched closer (B2: "ChatGPT
    OpenAI)", "Grok xAI]"): strip word and closer together.
    Alphabetic qualifier only, so version suffixes ("ChatGPT
    4)") never strip. The only-delete-closer reading is kept
    alongside, and longest-alias match keeps "Grok Bot)" on
    grok-bot."""
    v = value.strip()
    if not v or v[-1] not in ")]}" and unicodedata.category(
            v[-1]) not in ("Pe", "Pf"):
        return None
    v = v.translate(_BRACKET_TRANSLATE)
    match = _EXTRA_CLOSER_QUALIFIER_RE.match(v)
    if not match:
        return None
    qualifier = match.group(2)
    if (not any(ch.isalpha() for ch in qualifier)
            or any(ch.isdigit() for ch in qualifier)):
        return None
    return match.group(1).strip() or None


def _qualifier_variants(value: str) -> set:
    """Closure of qualifier-stripping readings: bracket/quote
    groups, extra-closer qualifier words (then further
    alphabetic qualifier words, "ChatGPT Open AI)"), each
    alongside the unstripped reading."""
    if not any(c in value for c in "()[]{}\"'"):
        return {value}
    seen = {(value, False)}
    queue = [(value, False)]
    while queue:
        current, extra_closer = queue.pop()
        candidates = [
            (_strip_qualifiers(current), extra_closer),
            (_strip_quote_qualifier(current), extra_closer),
        ]
        stripped = _strip_extra_closer_qualifier(current)
        if stripped is not None:
            candidates.append((stripped, True))
        if extra_closer:
            match = _TRAILING_ALPHA_WORD_RE.match(current.strip())
            if match:
                candidates.append((match.group(1).strip(), True))
        for candidate, flag in candidates:
            if (candidate and len(candidate) < len(current)
                    and (candidate, flag) not in seen):
                seen.add((candidate, flag))
                queue.append((candidate, flag))
    return {candidate for candidate, _flag in seen}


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
    if not _EQUIVALENCE_RE.search(compact):
        return compact
    current = compact
    for _ in range(4):
        nxt = (current.replace("rn", "m").replace("cl", "d")
               .replace("l", "i").replace("1", "i")
               .replace("0", "o"))
        if nxt == current:
            break
        current = nxt
    return current


def _expand_digit_readings(value: str) -> set:
    """Per-position digit readings (B1 digit side: C7od3x
    needs 7 deleted and 3 mapped in one label). An internal
    digit (letters both sides) maps to its leet letter or
    deletes as an inserted separator; a boundary digit maps
    or stays, never deletes, so version-like names (Cursor7,
    ChatGPT 4) remain legitimate. 0/1/6 keep their digit for
    the equivalence / six readings downstream."""
    if not _DIGIT_RE.search(value):
        return {value}
    positions = [i for i, ch in enumerate(value) if ch.isdigit()]
    readings = []
    run_ids = []
    internal_flags = []
    for i in positions:
        ch = value[i]
        mapped = {"9": "g", "3": "e", "4": "a", "5": "s",
                  "7": "t", "8": "b"}.get(ch, ch)
        # Internal = the digit run sits inside a word (letters
        # flank the run), so adjacent digits can still split
        # map/delete (cod37x); a space-separated digit token
        # is boundary. A boundary run may delete at most one
        # digit and never its only digit (97rok / ChatGP77
        # split map/delete, but Cursor7 / ChatGPT 4 / Cursor77
        # version suffixes never delete away).
        left = i
        while left > 0 and value[left - 1].isdigit():
            left -= 1
        right = i
        while right < len(value) - 1 and value[right + 1].isdigit():
            right += 1
        internal = (left > 0 and value[left - 1].isalpha()
                    and right < len(value) - 1
                    and value[right + 1].isalpha())
        options = (mapped, "") if internal else (mapped, ch, "")
        readings.append(tuple(dict.fromkeys(options)))
        run_ids.append(left)
        internal_flags.append(internal)
    if len(positions) <= 8:
        choices = [()]
        for options in readings:
            choices = [c + (o,) for c in choices for o in options]
    else:
        choices = []
        for uniform in range(2):
            base = tuple(
                r[min(uniform, len(r) - 1)] for r in readings)
            choices.append(base)
            for i, options in enumerate(readings):
                for option in options:
                    if option != base[i]:
                        choices.append(
                            base[:i] + (option,) + base[i + 1:])
    def _allowed(choice):
        deletions = {}
        run_sizes = {}
        for run_id, internal, option in zip(
                run_ids, internal_flags, choice):
            if internal:
                continue
            run_sizes[run_id] = run_sizes.get(run_id, 0) + 1
            if option == "":
                deletions[run_id] = deletions.get(run_id, 0) + 1
        return all(
            deletions.get(run_id, 0) <= 1
            and not (size == 1 and deletions.get(run_id, 0))
            for run_id, size in run_sizes.items())
    choices = [c for c in choices if _allowed(c)]
    variants = set()
    for choice in choices:
        out = []
        pos = 0
        for i, replacement in zip(positions, choice):
            out.append(value[pos:i])
            out.append(replacement)
            pos = i + 1
        out.append(value[pos:])
        variants.add("".join(out))
    return variants


def _compact_forms(product) -> set:
    """Compact forms (Dart _compactSlug口径): fold, expand
    leet readings per position, strip qualifiers, delete
    every non-[a-z0-9] -- separator insertion anywhere
    (C.ursor, C ursor), Hangul/braille fillers, Mc marks and
    legacy-row NULs all vanish (#304 F-A/F-D/F-E/F-H).
    Candidate pipelines run with and without NFKD (B3: Dart
    deletes fraction/circled-digit insertions like C½ursor
    where NFKD expands them into digit strings that pollute
    the compact form; the union only adds readings). "6"
    yields both g and b readings."""
    if not isinstance(product, str):
        return set()

    def _pipelines(raw):
        v = _fold_unicode(raw)
        # Strip (r)/TM before NFKD decomposes TM into letters;
        # (c) is placeholder-protected in this path (B5).
        v = v.translate(str.maketrans("", "", "\u00ae\u2122"))
        decomposed = unicodedata.normalize("NFKD", v)
        # The no-NFKD reading (B3) only differs when NFKD
        # actually decomposes something.
        variants = [decomposed] if decomposed == v else [decomposed, v]
        out = []
        for variant in variants:
            variant = "".join(
                ch for ch in variant
                if unicodedata.category(ch)
                not in ("Cf", "Mn", "Me", "Mc"))
            out.append(_fold_unicode(variant).lower())
        return out

    forms = set()
    seen_protected = set()
    for raw in _multi_leet_variants(product):
        protected = _protect(raw, strip_pua=True)
        for piped in _pipelines(protected):
            # Multi-character leet and leet symbols can also
            # emerge from the fold/NFKD (fullwidth forms).
            for variant in _multi_leet_variants(_unprotect(piped)):
                protected2 = _protect(variant)
                if protected2 in seen_protected:
                    continue
                seen_protected.add(protected2)
                for expanded in _expand_placeholders(protected2):
                    for cand in _qualifier_variants(expanded):
                        for base in _expand_digit_readings(cand):
                            compact = _NON_ALNUM_RE.sub("", base)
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
    Fail-closed on spelling variants: compact-form match
    (longest alias first, so "Grok( Bot" keys grok-bot, not
    grok) plus spaced exact match, both after the Dart
    closure fold."""
    matches = [
        (len(form), form, _COMPACT_TO_KEY[form])
        for form in _compact_forms(product)
        if form in _COMPACT_TO_KEY
    ]
    if matches:
        return max(matches)[2]
    return _ALIAS_TO_KEY.get(_normalize(product), "")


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
