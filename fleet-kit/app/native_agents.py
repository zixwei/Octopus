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


# Leet symbols the fold table leaves alone or folds elsewhere
# (#304 F-G, residuals F-G2/F-G3, re-review B1/B5). Every symbol
# reads two ways -- as its letter, or deleted as an inserted
# separator -- and the choice is per position, not global
# (B1: C+od\u20acx needs + deleted and \u20ac read as e in one
# label). _dp_key below matches a label against the alias
# compact forms with per-position options, so the combination
# count never explodes; _dual_readings only materializes
# readings for the compact-form set, capped.
_DUAL_LEET = {
    "@": "a", "$": "s", "+": "t", "\u20ac": "e", "!": "i",
    "(": "c", "\u00a7": "s", "<": "k", "\u00a2": "c",
    # B5 siblings from the generic leet table.
    "{": "c", "[": "c", "\u00a9": "c", "\u00b0": "o",
    "\u2218": "o", "\u2020": "t", "#": "h", "^": "a",
    "\u00df": "s", "\u00a3": "e", "\u01c3": "i",
    "\u2757": "i", "\u2039": "k", "\u00ab": "k",
    # Vertical bars read as l (I/l/1 equivalence) or as a
    # separator ("grok|bot").
    "|": "l", "\u00a6": "l", "\uff5c": "l", "\u2758": "l",
    "\u2759": "l", "\u275a": "l",
}
# Digit leet. A digit flanked by letters may also delete as an
# inserted separator (C7ursor, C7od3x); a leading/trailing
# digit only maps, so version-like names (Cursor7, ChatGPT4)
# stay legitimate. "6" reads g/b per position (F-G3), "0"/"1"
# fold through equivalence (0->o, 1->i).
_DIGIT_LEET = {"2": "z", "3": "e", "4": "a", "5": "s",
               "7": "t", "8": "b", "9": "g"}
# Multi-character leet (B6), replaced as a candidate reading
# before the single-character pipeline.
_MULTI_LEET = (("|-|", "h"), ("|_|", "u"), ("><", "x"),
               ("()", "o"), ("[]", "o"), ("{}", "o"),
               ("|<", "k"), ("|)", "d"), ("|3", "b"))
# Dual symbols are protected through the fold/NFKD pipeline as
# private-use placeholders: the fold table maps some of them
# elsewhere (\u20ac->c, \u00df->ss) and the pipeline deletes
# \u00a9, so a post-pipeline leet pass would never see the
# original reading (Cod\u20acx, Cur\u00dfor, \u00a9ursor).
_PLACEHOLDER = {ch: chr(0xE000 + i)
                for i, ch in enumerate(_DUAL_LEET)}
_PLACEHOLDER_LETTER = {_PLACEHOLDER[ch]: letter
                       for ch, letter in _DUAL_LEET.items()}


def _translate_brackets(value: str) -> str:
    """Every Unicode open bracket (Ps) reads as "(", every close
    bracket (Pe) as ")", initial/final quotes (Pi/Pf) as a
    double quote (B4/B6: \u300aOpenAI\u300b, \u27e6xAI\u27e7,
    \u201cOpenAI\u201d), so one qualifier-strip logic covers
    the whole bracket repertoire, not a hand list."""
    out = []
    for ch in value:
        cat = unicodedata.category(ch)
        if cat == "Ps":
            out.append("(")
        elif cat == "Pe":
            out.append(")")
        elif cat in ("Pi", "Pf"):
            out.append('"')
        else:
            out.append(ch)
    return "".join(out)


def _strip_qualifiers(value: str) -> str:
    """Drop trailing parenthetical/quoted qualifiers ("ChatGPT
    (OpenAI)", "ChatGPT\u2768beta\u2769", 'ChatGPT "OpenAI"')
    but never the whole label: "(ChatGPT)" is the label itself
    (#304 F-F). Nested ("ChatGPT ((OpenAI))"), extra-closer and
    unclosed-tail ("ChatGPT (OpenAI") forms strip too (F-F2/B4);
    the caller re-runs normalization on the result, so a
    qualifier hiding a respelling still folds."""
    value = _translate_brackets(value)
    while True:
        v = value.strip()
        if not v:
            return value
        if v[-1] == '"':
            idx = v.rfind('"', 0, len(v) - 1)
            if idx > 0 and v[:idx].strip():
                value = v[:idx].strip()
                continue
            if idx == 0:
                return value  # whole label quoted; compact hits
            if len(v) == 1:
                return value
            # Stray closing quotes: drop the whole run at once
            # (a per-character retry is quadratic on long runs).
            value = v.rstrip('"').rstrip() or v
            if value == v:
                return value
            continue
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
                if len(v) == 1:
                    return value
                # Extra closers with no opener anywhere: drop
                # the trailing run at once, not one per rescan.
                value = v.rstrip(')"').rstrip() or v
                if value == v:
                    return value
                continue
            prefix = v[:idx].strip()
            if not prefix:
                return value
            value = prefix
            continue
        last_open = v.rfind("(")
        if last_open > 0:
            tail = v[last_open:]
            if ")" not in tail:
                prefix = v[:last_open].strip()
                if prefix:
                    value = prefix
                    continue
        # Unclosed quote tail: ChatGPT "OpenAI
        if v.count('"') % 2 == 1:
            idx = v.rfind('"')
            if idx > 0 and v[:idx].strip():
                value = v[:idx].strip()
                continue
        return value


# Qualifier words that may trail a label behind a stray closer
# with no separator ("ChatGPTOpenAI)").
_QUALIFIER_WORDS = ("openai", "xai", "beta", "editor", "cli",
                    "api", "ai")


def _qualifier_variants(value: str) -> set:
    """Candidate readings around qualifier stripping. Besides
    the stripped form, a trailing closer/quote with no opener
    also reads as "qualifier word plus closer dropped whole"
    (B2: "ChatGPT OpenAI)" -> "ChatGPT"), alongside the
    delete-closer-only reading so "Grok Bot)" still reads
    grok-bot. Single-quoted trailing groups strip too (B6)."""
    translated = _translate_brackets(value)
    variants = {value, translated, _strip_qualifiers(translated)}
    v = translated.strip()
    core = v.rstrip(')"').rstrip()
    if core != v and core:
        variants.add(core)
        head, sep, _tail = core.rpartition(" ")
        if sep and head.strip():
            variants.add(head.strip())
        low = core.lower()
        for word in _QUALIFIER_WORDS:
            if low.endswith(word) and len(core) > len(word):
                variants.add(core[:len(core) - len(word)].strip())
    m = re.search(r"\s+'[^']*'\s*$", v)
    if m and v[:m.start()].strip():
        variants.add(v[:m.start()].strip())
    m = re.search(r"\s+'[^']*$", v)
    if m and v[:m.start()].strip():
        variants.add(v[:m.start()].strip())
    return {x for x in variants if x}


def _pipeline(raw: str, nfkd: bool = True) -> str:
    """Fold visual respellings with the Dart closure table.
    The no-NFKD reading mirrors the Dart guard's compact form
    (B3): NFKD expands fraction/circled-digit characters into
    digit strings (\u00bd -> 1\u20442) that pollute the
    compact form, while Dart simply deletes the character
    (C\u00bdursor). Both readings run; candidates only grow."""
    v = _fold_unicode(raw)
    # Strip (c)/(r)/TM before NFKD decomposes TM into letters.
    # A protected \u00a9 placeholder is not deleted here; its
    # c/deleted readings survive to the matcher (B5).
    v = v.translate(str.maketrans("", "", "\u00a9\u00ae\u2122"))
    if nfkd:
        v = unicodedata.normalize("NFKD", v)
    v = "".join(
        ch for ch in v
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me", "Mc"))
    return _fold_unicode(v).lower()


def _normalize(product) -> str:
    """Spaced normalization: fold, strip trailing qualifiers,
    treat any non-alphanumeric run as a separator. Exact alias
    match after this catches word-boundary respellings; the
    compact/DP match below catches separator insertion inside
    a word (#304 F-A). Non-strings normalize to ""."""
    if not isinstance(product, str):
        return ""
    value = _strip_qualifiers(_pipeline(product))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _equivalence_fold(compact: str) -> str:
    """ASCII visual equivalence, same as Dart _equivalenceFold
    plus cl->d (#304 F-C): rn->m, l/1->i, 0->o, cl->d,
    iterated to a fixed point. Candidate and aliases fold
    identically, so legitimate rn names (Ernest/Gernot) still
    miss every target."""
    current = compact
    for _ in range(4):
        nxt = (current.replace("rn", "m").replace("cl", "d")
               .replace("l", "i").replace("1", "i")
               .replace("0", "o"))
        if nxt == current:
            break
        current = nxt
    return current


def _multi_leet(value: str) -> str:
    for pattern, letter in _MULTI_LEET:
        value = value.replace(pattern, letter)
    return value


def _protect(value: str) -> str:
    return "".join(_PLACEHOLDER.get(ch, ch) for ch in value)


def _candidate_variants(product: str) -> set:
    """Every intermediate reading the matchers run on: raw,
    multi-char-leet replaced, fold pipeline with and without
    NFKD (B3), qualifier variants of each (B2/B4/B6), and
    dual-symbol-protected pipeline readings so fold-mangled
    leet symbols keep their letter/deleted options (B1/B5)
    even next to fullwidth letters."""
    variants = set()
    for seed in {product, _multi_leet(product)}:
        stripped = _qualifier_variants(seed)
        variants |= stripped
        for nfkd in (True, False):
            piped = _pipeline(seed, nfkd)
            variants |= _qualifier_variants(piped)
            variants |= _qualifier_variants(_multi_leet(piped))
            for base in stripped:
                variants.add(_pipeline(_protect(base), nfkd))
    return variants


def _char_options(s: str, i: int) -> tuple:
    """Output readings of s[i]: mapped letter and/or deletion
    for dual symbols, digit leet and placeholders; the letter
    itself for ASCII letters (l folds to i); deletion for
    separators and other non-letters; a fixed non-ASCII letter
    never matches an alias form (its folded reading is a
    separate candidate variant)."""
    ch = s[i]
    letter = _PLACEHOLDER_LETTER.get(ch) or _DUAL_LEET.get(ch)
    if letter:
        return (letter, "")
    internal = (
        0 < i < len(s) - 1
        and (s[i - 1].isalpha() or s[i - 1] in _DUAL_LEET
             or s[i - 1] in _PLACEHOLDER_LETTER)
        and (s[i + 1].isalpha() or s[i + 1] in _DUAL_LEET
             or s[i + 1] in _PLACEHOLDER_LETTER))
    if ch in _DIGIT_LEET:
        return (_DIGIT_LEET[ch], "") if internal \
            else (_DIGIT_LEET[ch],)
    if ch == "6":
        return ("g", "b", "") if internal else ("g", "b")
    if ch == "0":
        return ("o", "") if internal else ("o",)
    if ch == "1":
        return ("i", "") if internal else ("i",)
    if ch.isascii() and ch.isalpha():
        return ("i",) if ch == "l" else (ch,)
    if ch.isalpha():
        return (ch,)
    return ("",)


def _dual_readings(s: str) -> set:
    """Materialized per-position readings, capped: past 8
    branching positions only the uniform readings are built
    here -- _dp_key still matches every combination (B1)."""
    branch = [i for i in range(len(s))
              if len(_char_options(s, i)) > 1]
    if len(branch) > 8:
        picks = [tuple(0 for _ in branch),
                 tuple(len(_char_options(s, i)) - 1
                       for i in branch)]
    else:
        picks = [()]
        for i in branch:
            picks = [p + (k,) for p in picks
                     for k in range(len(_char_options(s, i)))]
    readings = set()
    branch_set = set(branch)
    for pick in picks:
        chosen = dict(zip(branch, pick))
        readings.add("".join(
            _char_options(s, i)[chosen[i]] if i in branch_set
            else _char_options(s, i)[0]
            for i in range(len(s))))
    return readings


def _six_readings(compact: str) -> set:
    """Every per-position g/b reading of "6" left in a compact
    form (aliases carry none; candidate readings resolve 6 in
    _char_options, this keeps the alias-table build honest)."""
    positions = [i for i, ch in enumerate(compact) if ch == "6"]
    if not positions:
        return {compact}
    if len(compact) > 20 or len(positions) > 8:
        return {compact.replace("6", "g"),
                compact.replace("6", "b")}
    readings = {compact}
    for i in positions:
        readings = {r[:i] + c + r[i + 1:]
                    for r in readings for c in "gb"}
    return readings


def _compact_forms(product) -> set:
    """Compact forms (Dart _compactSlug口径): every candidate
    variant, per-position dual readings, qualifier strip,
    delete every non-[a-z0-9] -- separator insertion anywhere
    (C.ursor, C ursor), Hangul/braille fillers, Mc marks and
    legacy-row NULs all vanish (#304 F-A/F-D/F-E/F-H)."""
    if not isinstance(product, str):
        return set()
    forms = set()
    # Long variants cannot match an alias; their stripped
    # short readings are separate variants and still run.
    variants = [v for v in _candidate_variants(product)
                if len(v) <= 512]
    for variant in variants:
        for reading in _dual_readings(variant.lower()):
            for cand in {reading, _strip_qualifiers(reading)}:
                compact = re.sub(r"[^a-z0-9]", "", cand)
                for six in _six_readings(compact):
                    forms.add(_equivalence_fold(six))
    return {f for f in forms if f}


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


def _dp_can(s: str, form: str) -> bool:
    """Can s read as the alias compact form, choosing each
    character's reading independently (B1)? Dynamic program
    over (position, form index); rn->m / cl->d digraphs and
    multi-char leet are extra transitions. No enumeration, so
    any number of dual symbols stays linear."""
    reachable = {(0, 0)}
    frontier = [(0, 0)]
    while frontier:
        i, j = frontier.pop()
        if (i, j) == (len(s), len(form)):
            return True
        nxt = []
        if i < len(s):
            for pattern, letter in _MULTI_LEET:
                if s.startswith(pattern, i):
                    if j < len(form) and form[j] == letter:
                        nxt.append((i + len(pattern), j + 1))
            if s.startswith("rn", i) or s.startswith("cl", i):
                letter = "m" if s[i] == "r" else "d"
                if j < len(form) and form[j] == letter:
                    nxt.append((i + 2, j + 1))
            for out in _char_options(s, i):
                if not out:
                    nxt.append((i + 1, j))
                elif j < len(form) and form[j] == out:
                    nxt.append((i + 1, j + 1))
        for state in nxt:
            if state not in reachable:
                reachable.add(state)
                frontier.append(state)
    return (len(s), len(form)) in reachable


def _dp_matches(product: str):
    """(matched form length, key) for every alias form some
    candidate variant can read as, per-position (B1)."""
    variants = [v.lower() for v in _candidate_variants(product)
                if len(v) <= 512]
    for form, key in _COMPACT_TO_KEY.items():
        if any(_dp_can(v, form) for v in variants):
            yield len(form), key


def native_product_key(product) -> str:
    """Canonical native-product key for a self-reported product
    string, or "" when it is not one of the five native
    products. Fail-closed on spelling variants: spaced exact
    match, compact-form match and per-position DP match, all
    after the Dart closure fold. The longest matched alias
    wins, so "Grok (Bot)" keys grok-bot, not grok (WK)."""
    if not isinstance(product, str) or not product:
        return ""
    matches = []
    normalized = _normalize(product)
    key = _ALIAS_TO_KEY.get(normalized, "")
    if key:
        matches.append((len(normalized.replace(" ", "")), key))
    for form in _compact_forms(product):
        key = _COMPACT_TO_KEY.get(form, "")
        if key:
            matches.append((len(form), key))
    matches.extend(_dp_matches(product))
    if not matches:
        return ""
    return max(matches,
               key=lambda m: (m[0], m[1] == "grok-bot"))[1]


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
