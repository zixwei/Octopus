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
from functools import lru_cache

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
    # C3 siblings of the B5/B6 table: multiplication/ballot
    # crosses read as x, heavy exclamation as i, ruble as p,
    # registered sign as r (or deleted/kept, like (c) above;
    # placeholder protection keeps it from the (r)/TM strip
    # in the fold pipeline).
    "\u2715": "x", "\u2716": "x", "\u2717": "x",
    "\u2718": "x", "\u2755": "i", "\u20bd": "p",
    "\u00ae": "r",
}
_LEET_DIGITS = str.maketrans({"9": "g", "3": "e", "4": "a",
                              "5": "s", "7": "t", "8": "b"})
# Fold-vs-leet conflicts (#304 D1): symbols whose Dart
# closure fold differs from the leet letter lose the fold
# reading once placeholder-protected -- "€" folds to "c"
# but leets to "e", so "€.ursor" / "€0dex" bypassed while
# Dart recognized them. Extra readings restore the fold
# reading per position. Full scan of the table: only "€"
# (c vs e) and "ß" (ss vs s, no alias conflict) differ;
# a test pins that set so a future table change cannot
# silently reopen this.
_LEET_SYMBOL_EXTRA_READINGS = {"\u20ac": ("c",)}
_PLACEHOLDER_OF = {
    ch: chr(0xE000 + i)
    for i, ch in enumerate(_LEET_SYMBOL_READINGS)
}
_PLACEHOLDER_READINGS = {
    placeholder: (ch, letter,
                  _LEET_SYMBOL_EXTRA_READINGS.get(ch, ()))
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
    r"|(?P<o1>[(\uff08\ufe59\[\uff3b\ufe5d{\uff5b\ufe5b]"
    r"[)\uff09\ufe5a\]\uff3d\ufe5e}\uff5d\ufe5c])"
    r"|(?P<h>" + _BAR + r"[-\uff0d]" + _BAR + r")"
    r"|(?P<u>" + _BAR + r"[_\uff3f]" + _BAR + r")"
    r"|(?P<k>" + _BAR + r"[<\uff1c])"
    # C3 bar-digit / bar-bracket leet: G|20k, Grok|3ot,
    # Co|)ex, |\u00df for b.
    r"|(?P<r>" + _BAR + r"2)"
    r"|(?P<b1>" + _BAR + r"3)"
    r"|(?P<d>" + _BAR + r"[)\uff09])"
    r"|(?P<b2>" + _BAR + r"\u00df)"
)
_MULTI_LEET_LETTER = {"x": "x", "o1": "o",
                      "h": "h", "u": "u", "k": "k", "r": "r",
                      "b1": "b", "d": "d", "b2": "b"}


def _multi_leet_variants(value: str) -> set:
    if _MULTI_LEET_RE.search(value) is None:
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
        # User PUA is a symbol separator, not nothing:
        # deleting it glues product and qualifier together
        # ("ChatGPT\ue000OpenAI@" bypass). Read it as a
        # generic leet symbol so separator/qualifier
        # semantics apply; placeholder collision is avoided
        # because replacement happens before protection.
        value = _PUA_RE.sub("@", value)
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
    # Extra (fold) readings go last so the uniform indices
    # 0/1/2 keep meaning mapped/deleted/kept (D1).
    readings = [
        (letter, "", symbol) + extra
        for symbol, letter, extra in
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


_QUOTE_QUALIFIER_CONTENT_RE = re.compile(
    r"^[A-Za-z]+(?: [A-Za-z]+)*$")
_TRAILING_QUOTE_QUALIFIER_RE = re.compile(
    r"^(.+?)[\s\-_/.]+([^\s()\[\]{}\"']+)[\"']$")


def _strip_quote_qualifiers(value: str) -> list:
    """Trailing straight-quote qualifier group candidates
    (B6: ChatGPT "OpenAI", ChatGPT 'OpenAI', unclosed tail;
    C5: ChatGPT'OpenAI' with no space before the opening
    single quote). Both quote types yield candidates. A
    no-space single-quote group only strips when its
    content is an alphabetic qualifier word/phrase of
    length >= 2 and not a possessive ("Cursor's Editor" /
    "Cursor's" never strip)."""
    v = value.strip()
    if len(v) < 2:
        return []
    candidates = []
    for quote in "\"'":
        candidate = None
        if v[-1] == quote:
            idx = v.rfind(quote, 0, len(v) - 1)
            if idx > 0 and v[:idx].strip():
                if quote == '"' or v[idx - 1].isspace():
                    candidate = v[:idx].strip()
                else:
                    content = v[idx + 1:-1]
                    if (len(content) >= 2
                            and _QUOTE_QUALIFIER_CONTENT_RE.match(
                                content)
                            and not content.lower().startswith(
                                "s ")):
                        candidate = v[:idx].strip()
        else:
            idx = v.rfind(quote)
            if idx > 0 and v[:idx].strip():
                if quote == '"' or v[idx - 1].isspace():
                    candidate = v[:idx].strip()
                else:
                    # C5 unclosed no-space single-quote tail:
                    # ChatGPT'OpenAI strips, Cursor's
                    # (content "s") and Cursor's Editor
                    # (possessive-shaped) do not.
                    content = v[idx + 1:]
                    if len(content) >= 2 and content.isalpha():
                        candidate = v[:idx].strip()
        if candidate and candidate != v:
            candidates.append(candidate)
    return candidates


def _strip_trailing_quote_qualifier(value: str):
    """Qualifier word plus a lone trailing quote with no
    opening quote (C5: ChatGPT OpenAI"), stripped together
    like the B2 extra-closer qualifier. Alphabetic
    qualifier only, so version suffixes never strip."""
    v = value.strip()
    if not v or v[-1] not in "\"'":
        return None
    match = _TRAILING_QUOTE_QUALIFIER_RE.match(v)
    if not match:
        return None
    qualifier = match.group(2)
    # F1: a digit-leet qualifier word (0penAI) strips like
    # its alphabetic form; a pure digit tail (ChatGPT 4")
    # has no letter and never strips.
    if not any(ch.isalpha() for ch in qualifier):
        return None
    return match.group(1).strip() or None


_EXTRA_CLOSER_QUALIFIER_RE = re.compile(
    r"^(.+?)[\s\-_/.]+([^\s()\[\]{}]+)[)\]}]+$")
# A qualifier word may carry digit leet (F1: 0penAI, Op3nAI,
# xA1) but must contain a letter, so pure digit/version
# tails never qualify as qualifier words.
_QUALIFIER_WORD = r"[^\W_]*[^\W\d_][^\W_]*"
_TRAILING_ALPHA_WORD_RE = re.compile(
    r"^(.+?)[\s\-_/.]+(" + _QUALIFIER_WORD + r")$",
    re.UNICODE)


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
    if not any(ch.isalpha() for ch in qualifier):
        return None
    return match.group(1).strip() or None


_TRAILING_RESIDUE_RE = re.compile(r"(?:[^\w]|_)+$")
# F2: the qualifier may be a multiword phrase ("@Open AI",
# "@AI Editor"), not only a single word.
_SYMBOL_QUALIFIER_RE = re.compile(
    r"^(.+?)((?:[^\w]|_)+)(" + _QUALIFIER_WORD
    + r"(?:[\s\-_/.]+" + _QUALIFIER_WORD
    + r")*)(?:(?:[^\w]|_)+)?$",
    re.UNICODE)
_TRAILING_DIGIT_TAIL_RE = re.compile(
    r"^(.+?)([\s\-_/.]*)(\d+)$")


def _has_unmatched_closer(value: str) -> bool:
    """True when some closer has no opener before it
    ("ChatGPT OpenAI) (xAI", D3). Bracket/quote-bracket
    characters unify to ( / ) first."""
    depth = 0
    for ch in value.translate(_BRACKET_TRANSLATE):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return True
            depth -= 1
    return False


def _strip_symbol_qualifier(value: str,
                            guard_group_tail: bool = False):
    """Qualifier word with symbol residue on its left
    (E1: "ChatGPT @OpenAI", "ChatGPT@OpenAI"). A plain
    space separator is a bare qualifier word and never
    strips here ("ChatGPT extra" stays legitimate), and
    a possessive "'s" never strips ("Cursor's")."""
    v = value.strip()
    match = _SYMBOL_QUALIFIER_RE.match(v)
    if not match:
        return None
    prefix, separator, qualifier = match.groups()
    prefix = prefix.strip()
    if not prefix or not prefix[-1].isalnum():
        return None
    if not any(not ch.isspace() for ch in separator):
        return None
    if (qualifier.split()[0].lower() == "s"
            and "'" in separator):
        return None
    # E3: a closer/quote in the separator that closes a
    # group opened in the prefix is a group tail, not a
    # symbol qualifier ("ChatGPT (OpenAI) extra"); in the
    # placeholder-expanded reading the opener may already
    # be deleted, so guard_group_tail rejects any closer
    # separator there (the qualifier-first reading still
    # strips genuine "ChatGPT )OpenAI").
    if any(ch in ")]}" or unicodedata.category(ch)
           in ("Pe", "Pf") for ch in separator):
        translated = prefix.translate(_BRACKET_TRANSLATE)
        if translated.count("(") > translated.count(")"):
            return None
        if guard_group_tail:
            return None
    for quote in "\"'":
        if quote in separator and prefix.count(quote) % 2:
            return None
    return prefix


def _is_digit_shield(value: str, left: int, right: int) -> bool:
    """F3: digit run value[left:right+1] glued to a word on
    one side with another word beyond a separator on the
    other ("Codex0 CLI", "Chat0 GPT", "Codex 0CLI",
    "OpenAI 0\u20achatGPT"). It only blocks the product
    token from cutting out. A digit tail with no following
    word ("Cursor7@", "ChatGPT 777777777"), a trailing
    residue symbol alone ("ChatGPT 4@"), or a digit token
    between separators ("Codex 0 CLI") is version-like."""
    def immediate(idx, step):
        if not 0 <= idx < len(value):
            return False
        if value[idx].isalpha():
            return True
        if value[idx] not in _LEET_SYMBOL_READINGS:
            return False
        far = idx + step
        while 0 <= far < len(value) \
                and not value[far].isalnum():
            far += step
        return (0 <= far < len(value)
                and value[far].isalpha())

    def word_beyond(start, step):
        idx = start
        skipped = False
        while 0 <= idx < len(value) \
                and not value[idx].isalnum():
            skipped = True
            idx += step
        return (skipped and 0 <= idx < len(value)
                and value[idx].isalpha())

    return ((immediate(left - 1, -1)
             and word_beyond(right + 1, 1))
            or (immediate(right + 1, 1)
                and word_beyond(left - 1, -1)))


def _shield_digit_deletions(value: str) -> list:
    """Candidates with one F3 shield digit run deleted, so
    qualifier stripping sees the form the digit shielded
    ("ChatGPT0 (OpenAI)" -> "ChatGPT (OpenAI)",
    "ChatGPT 0@OpenAI" -> "ChatGPT @OpenAI"). The closure
    iterates for multiple runs."""
    out = []
    for match in re.finditer(r"\d+", value):
        if _is_digit_shield(value, match.start(),
                            match.end() - 1):
            out.append(value[:match.start()]
                       + value[match.end():])
    return out


def _qualifier_variants(value: str,
                        guard_group_tail: bool = False) -> set:
    """Closure of qualifier-stripping readings: bracket/quote
    groups, extra-closer qualifier words (then further
    alphabetic qualifier words, "ChatGPT Open AI)"), each
    alongside the unstripped reading.

    D2: trailing quote/closer residue strips as a run
    (ChatGPT OpenAI"", ChatGPT (OpenAI)", ChatGPT
    (official))))'), then the qualifier word under it
    strips via the extra-closer flag; possessives never
    end in a quote run, so "Cursor's Editor" is untouched.
    D3: an unmatched closer anywhere sets the extra-closer
    flag, so a bracket-group strip that silently eats the
    closer ("ChatGPT OpenAI) (xAI" -> "ChatGPT OpenAI")
    still lets the qualifier word strip after it. The DP
    suffix check reuses this closure, so both paths share
    the semantics. E1: trailing residue is any non-
    alphanumeric run (ChatGPT OpenAI@ / OpenAI. / OpenAI!),
    and a qualifier word tolerates symbol residue on its
    left too (ChatGPT @OpenAI); digit tails never strip
    (ChatGPT 4@ / Cursor7@ stay legitimate). E3: with
    guard_group_tail (the placeholder-expanded reading,
    where deleting "(" manufactures an unmatched closer),
    a bare word after a closer never strips, so
    "ChatGPT (OpenAI) extra" stays legitimate; the
    qualifier-first reading keeps D3 chains."""
    if all(c.isalnum() for c in value):
        return {value}
    seen = {(value, False)}
    queue = [(value, False)]
    while queue:
        current, extra_closer = queue.pop()
        if not extra_closer and _has_unmatched_closer(current):
            extra_closer = True
            if (current, True) not in seen:
                seen.add((current, True))
                queue.append((current, True))
        candidates = [(_strip_qualifiers(current), extra_closer)]
        candidates += [
            (candidate, extra_closer)
            for candidate in _strip_quote_qualifiers(current)
        ]
        stripped = _strip_extra_closer_qualifier(current)
        if stripped is not None:
            candidates.append((stripped, True))
        stripped = _strip_trailing_quote_qualifier(current)
        if stripped is not None:
            candidates.append((stripped, True))
        stripped = _strip_symbol_qualifier(
            current, guard_group_tail=guard_group_tail)
        if stripped is not None:
            candidates.append((stripped, True))
        if _DIGIT_RE.search(current):
            candidates += [
                (candidate, extra_closer)
                for candidate
                in _shield_digit_deletions(current)
            ]
        residue = _TRAILING_RESIDUE_RE.sub(
            "", current.translate(_BRACKET_TRANSLATE)).strip()
        if residue and residue != current.strip():
            candidates.append((residue, True))
        # F3 composite: a digit tail after qualifier
        # evidence (group/quote/symbol qualifier or an
        # unmatched closer) is a shield, not a version
        # suffix -- "ChatGPT OpenAI) (xAI) 777777777" and
        # "ChatGPT @OpenAI 777" strip the digits, then the
        # qualifier. A bare digit tail ("ChatGPT 777",
        # "Cursor AI 777") has no qualifier evidence in
        # its prefix and stays version-like.
        digit_tail = (
            _TRAILING_DIGIT_TAIL_RE.match(current.strip())
            if current.strip()[-1:].isdigit() else None)
        if digit_tail:
            prefix = digit_tail.group(1).strip()
            # A digit glued to a bare word ("Cursor7" after
            # residue stripping) is a version suffix, and
            # the extra-closer flag alone (set by residue
            # stripping, "ChatGPT 4@") is not qualifier
            # evidence: the prefix itself must carry a
            # symbol, and the digits must be separated
            # from it or glued to that symbol.
            if (prefix and re.search(r"[^\w\s]", prefix)
                    and (digit_tail.group(2)
                         or not prefix[-1].isalnum())):
                candidates.append((prefix, extra_closer))
        if extra_closer:
            match = _TRAILING_ALPHA_WORD_RE.match(current.strip())
            if match:
                prefix = match.group(1).strip()
                if not (guard_group_tail and prefix
                        and (prefix[-1] in ")]}"
                             or unicodedata.category(prefix[-1])
                             in ("Pe", "Pf"))):
                    candidates.append((prefix, True))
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


def _equivalence_folds(compact: str) -> set:
    """Both equivalence orders (C2): the plain fold, plus
    the reading where 1/i after c first reads as l so the
    cl->d fold fires (codexc1i / CodexcIi -> codexdi, the
    fold of alias codexcli). The plain fold alone turns
    c1/ci into ci and never reaches the d reading; the
    union only adds that reading, aliases fold identically
    under both, so no alias form changes."""
    folds = {_equivalence_fold(compact)}
    if "c1" in compact or "ci" in compact:
        current = compact
        for _ in range(4):
            nxt = current.replace("c1", "d").replace("ci", "d")
            if nxt == current:
                break
            current = nxt
        folds.add(_equivalence_fold(current))
    return folds


def _expand_digit_readings(value: str) -> set:
    """Per-position digit readings (B1 digit side: C7od3x
    needs 7 deleted and 3 mapped in one label). An internal
    digit (letters both sides) maps to its leet letter or
    deletes as an inserted separator; a boundary digit maps
    or stays, never deletes, so version-like names (Cursor7,
    ChatGPT 4) remain legitimate -- except an F3 digit
    shield glued between a word and a following word
    (Codex0 CLI), which deletes. 0/1/6 keep their digit for
    the equivalence / six readings downstream."""
    if not _DIGIT_RE.search(value):
        return {value}
    positions = [i for i, ch in enumerate(value) if ch.isdigit()]
    readings = []
    run_ids = []
    internal_flags = []
    shield_flags = []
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
        shield = _is_digit_shield(value, left, right)
        options = (mapped, "") if internal else (mapped, ch, "")
        readings.append(tuple(dict.fromkeys(options)))
        run_ids.append(left)
        internal_flags.append(internal)
        shield_flags.append(shield)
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
        for run_id, internal, shield, option in zip(
                run_ids, internal_flags, shield_flags, choice):
            if internal or shield:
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


def _fold_pipelines(raw: str) -> list:
    """Deterministic fold pipelines on placeholder-protected
    text: with and without NFKD (B3), format/combining marks
    removed, folded again and lowercased."""
    v = _fold_unicode(raw)
    # Strip TM before NFKD decomposes it into letters; (c)
    # and (r) are placeholder-protected in this path (B5/C3),
    # so only a bare TM sign reaches this strip.
    v = v.translate(str.maketrans("", "", "\u2122"))
    decomposed = unicodedata.normalize("NFKD", v)
    # The no-NFKD reading (B3) only differs when NFKD
    # actually decomposes something.
    variants = [decomposed] if decomposed == v else [decomposed, v]
    out = []
    for variant in variants:
        stripped = "".join(
            ch for ch in variant
            if unicodedata.category(ch)
            not in ("Cf", "Mn", "Me", "Mc"))
        out.append(_fold_unicode(stripped).lower())
        if stripped != variant:
            # Marks-retained reading: a variation selector
            # or combining mark tail is symbol residue on
            # the qualifier ("ChatGPT OpenAI\ufe0f"), which
            # mark stripping would erase into a bare
            # qualifier word that never strips.
            out.append(_fold_unicode(variant).lower())
    return out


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
    forms = set()
    seen_protected = set()

    def add_candidate(cand):
        for base in _expand_digit_readings(cand):
            compact = _NON_ALNUM_RE.sub("", base)
            for reading in _six_readings(compact):
                forms.update(_equivalence_folds(reading))

    for raw in _multi_leet_variants(product):
        protected = _protect(raw, strip_pua=True)
        for piped in _fold_pipelines(protected):
            # Multi-character leet and leet symbols can also
            # emerge from the fold/NFKD (fullwidth forms).
            for variant in _multi_leet_variants(_unprotect(piped)):
                protected2 = _protect(variant)
                if protected2 in seen_protected:
                    continue
                seen_protected.add(protected2)
                # Qualifier-first reading (E3): bracket
                # pairing is still intact, so a matched
                # group plus a bare tail word never strips,
                # while D3 extra-closer chains do.
                for cand in _qualifier_variants(variant):
                    for expanded in _expand_placeholders(
                            _protect(cand)):
                        add_candidate(expanded)
                # Expanded reading: qualifier words carrying
                # leet symbols strip after expansion, with
                # the group-tail guard against the unmatched
                # closer a deleted "(" manufactures (E3).
                for expanded in _expand_placeholders(protected2):
                    for cand in _qualifier_variants(
                            expanded, guard_group_tail=True):
                        add_candidate(cand)
    return {f for f in forms if f}


def _six_readings(compact: str) -> set:
    """Every per-position g/b reading of "6" (#304 residual
    F-G3: 6rok 6ot needs g then b in one label). More than
    eight sixes only needs the two uniform readings here:
    the candidate path routes labels with >8 digits to the
    DP matcher below, which has no cap (C1/C4)."""
    positions = [i for i, ch in enumerate(compact) if ch == "6"]
    if not positions:
        return {compact}
    if len(positions) > 8:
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
            # E1 qualifier stripping can derive a shorter
            # product's form from a longer alias
            # ("grok-bot" -> "grok"); the exact alias form
            # already registered wins, never overwritten.
            _COMPACT_TO_KEY.setdefault(_form, _key)


# --- C1/C4: targeted DP matcher for large expansions ---
# Enumerating per-position readings is exact for small labels
# but capped beyond 8 symbols/digits (C1 bypasses needing two
# deviations past the cap) and exponential when both counts
# are high (C4: 8 symbols x 8 digits took ~11s on a 40-char
# label). For those labels, match against the finite alias
# set directly: DP over (position, alias-trie node,
# equivalence buffer, digit-run context), where every
# per-position reading is a transition instead of an
# enumerated combination. No cap, polynomial in label length
# (states are bounded by trie nodes x buffer x run context),
# and the same readings/qualifier/digit-run semantics as the
# enumeration path. Small labels keep the enumeration path
# that the B1-B6 matrices already proved.
_ALIAS_TRIE_CHILDREN = [{}]
_ALIAS_TRIE_TERMINAL = [None]
for _form in _COMPACT_TO_KEY:
    _node = 0
    for _ch in _form:
        _next = _ALIAS_TRIE_CHILDREN[_node].get(_ch)
        if _next is None:
            _next = len(_ALIAS_TRIE_CHILDREN)
            _ALIAS_TRIE_CHILDREN[_node][_ch] = _next
            _ALIAS_TRIE_CHILDREN.append({})
            _ALIAS_TRIE_TERMINAL.append(None)
        _node = _next
    _ALIAS_TRIE_TERMINAL[_node] = _form


def _trie_output(node: int, chars: str):
    for ch in chars:
        node = _ALIAS_TRIE_CHILDREN[node].get(ch)
        if node is None:
            return None
    return node


def _dp_feed(node: int, pending, emitted: str) -> set:
    """Feed one compact character through the equivalence
    transducer (both fold orders, C2) into the alias trie.
    pending holds a c/r that may still form cl/c1/ci/rn with
    the next emitted character; separators and deletions
    emit nothing and leave pending untouched, matching
    compact-form adjacency."""
    if pending == "c":
        if emitted == "l":
            out = _trie_output(node, "d")
            return {(out, None)} if out is not None else set()
        if emitted in "1i":
            results = set()
            out = _trie_output(node, "d")  # c1/ci -> d order
            if out is not None:
                results.add((out, None))
            out = _trie_output(node, "ci")  # plain fold order
            if out is not None:
                results.add((out, None))
            return results
        node = _trie_output(node, "c")
        if node is None:
            return set()
        pending = None
    elif pending == "r":
        if emitted == "n":
            out = _trie_output(node, "m")
            return {(out, None)} if out is not None else set()
        node = _trie_output(node, "r")
        if node is None:
            return set()
        pending = None
    if emitted in "cr":
        return {(node, emitted)}
    mapped = {"l": "i", "1": "i", "0": "o"}.get(emitted, emitted)
    out = _trie_output(node, mapped)
    return {(out, None)} if out is not None else set()


def _dp_flush(node: int, pending):
    if pending is None:
        return node
    return _trie_output(node, pending)


def _dp_close_run_valid(context, right_alpha: bool,
                        suffix_alpha: bool = False) -> bool:
    """Digit-run deletion rule at run close, same as
    _expand_digit_readings._allowed: internal runs (letters
    both sides) delete freely; F3 shield runs (glued to a
    word, another word beyond the separator) delete; other
    boundary runs delete at most one digit and never their
    only digit. Context is "start"/"alpha"/"non"/
    "word_non" (word then separator)/"shield_non" (shield
    digit deleted, awaiting the following word -- a
    terminal match there needs a letter in the suffix, so
    "Codex0 @@@" stays legitimate), or a digit-run tuple
    (left context kind, run length, deletions)."""
    if context == "shield_non":
        return right_alpha or suffix_alpha
    if not isinstance(context, tuple):
        return True
    left_kind, run_len, deletions = context
    if deletions == 0:
        return True
    if left_kind == "alpha" and (right_alpha
                                 or suffix_alpha):
        return True
    if left_kind in ("word_non", "shield_non") \
            and (right_alpha or suffix_alpha):
        return True
    return deletions <= 1 and not (run_len == 1 and deletions)


def _dp_digit_context(context, deleted: bool):
    if isinstance(context, tuple):
        left_kind, run_len, deletions = context
        return (left_kind, min(2, run_len + 1),
                min(2, deletions + (1 if deleted else 0)))
    left_kind = context if context in (
        "alpha", "word_non", "shield_non") else "other"
    return (left_kind, 1, 1 if deleted else 0)


def _dp_suffix_strippable(suffix: str) -> bool:
    """True when the remaining label can be qualifier-
    stripped away under some reading of its leet symbols,
    reusing the exact qualifier closure on a dummy prefix
    so bracket/quote/extra-closer semantics cannot drift
    from enumeration. Placeholder readings in the suffix
    are independent of the matched prefix: try kept,
    deleted and mapped readings (Codex'\u20acCli strips only
    once \u20ac deletes or maps), plus the multi-character
    leet reading of the suffix."""
    if not suffix:
        return True
    # E2: no bracket/quote pre-filter -- a bare qualifier
    # word plus symbol residue (" AIBeta @@@") strips in
    # enumeration, so the DP suffix check must run the
    # same closure on it instead of returning False.
    bases = {suffix, _MULTI_LEET_RE.sub(
        lambda m: _MULTI_LEET_LETTER[m.lastgroup], suffix)}
    for base in bases:
        # kept / deleted / mapped / mapped-with-fold-reading
        # (D1: euro sign as c in a qualifier word).
        variants = [base, "", "", ""]
        for ch in base:
            if ch in _LEET_SYMBOL_READINGS:
                variants[2] += _LEET_SYMBOL_READINGS[ch]
                extra = _LEET_SYMBOL_EXTRA_READINGS.get(ch, ())
                variants[3] += extra[0] if extra else \
                    _LEET_SYMBOL_READINGS[ch]
            elif unicodedata.category(ch) in ("Ps", "Pi"):
                variants[2] += "c"
                variants[3] += "c"
            else:
                variants[1] += ch
                variants[2] += ch
                variants[3] += ch
        for variant in variants:
            # Residue only after the dummy prefix: an
            # uppercase bare word (" CLI") is not residue
            # (the old [^a-z0-9] class matched uppercase).
            if any(re.fullmatch(r"x(?:[^\w]|_)*", stripped)
                   for stripped
                   in _qualifier_variants("x" + variant)):
                return True
    return False


_DIGIT_EMIT = {"9": "g", "3": "e", "4": "a", "5": "s",
               "7": "t", "8": "b", "0": "0", "1": "1",
               "2": "2"}


def _dp_alias_forms(product: str) -> set:
    """Alias compact forms reachable from product under the
    full per-position reading semantics, with no expansion
    cap. Context tracks the pre-digit-expansion character
    class (start/alpha/non-alpha, or an open digit run) so
    placeholder deletions merging digit runs and kept
    symbols splitting them behave as in enumeration."""
    matched = set()
    protected = _protect(product, strip_pua=True)
    for piped in _fold_pipelines(protected):
        value = _unprotect(piped)
        n = len(value)
        states_by_pos = [set() for _ in range(n + 1)]
        states_by_pos[0].add((0, None, "start"))
        suffix_cache = {}
        for i in range(n + 1):
            states = states_by_pos[i]
            if not states:
                continue
            for node, pending, context in states:
                if not _dp_close_run_valid(
                        context, False,
                        suffix_alpha=any(
                            ch.isalpha()
                            for ch in value[i:])):
                    continue
                flushed = _dp_flush(node, pending)
                if flushed is None:
                    continue
                form = _ALIAS_TRIE_TERMINAL[flushed]
                if form is None:
                    continue
                if i == n:
                    matched.add(form)
                else:
                    strippable = suffix_cache.get(i)
                    if strippable is None:
                        strippable = _dp_suffix_strippable(value[i:])
                        suffix_cache[i] = strippable
                    if strippable:
                        matched.add(form)
            if i == n:
                break
            ch = value[i]
            # Actions: (advance, emitted compact chars,
            # context kind). Multi-character leet is one
            # action alongside the single-character readings
            # of its first character (subset choice, B6/C3).
            actions = []
            multi = _MULTI_LEET_RE.match(value, i)
            if multi is not None:
                actions.append(
                    (multi.end() - i,
                     _MULTI_LEET_LETTER[multi.lastgroup], "alpha"))
            if ch in _LEET_SYMBOL_READINGS:
                actions.append(
                    (1, _LEET_SYMBOL_READINGS[ch], "alpha"))
                # D1 fold reading (euro sign as c), same as
                # the enumeration placeholder expansion.
                for extra in _LEET_SYMBOL_EXTRA_READINGS.get(
                        ch, ()):
                    actions.append((1, extra, "alpha"))
                actions.append((1, "", "same"))   # deleted
                # Kept: separator, but an alphabetic symbol
                # (sharp s) still flanks a digit run as a
                # letter in the pre-expansion string.
                actions.append(
                    (1, "", "alpha" if ch.isalpha() else "non"))
            elif unicodedata.category(ch) in ("Ps", "Pi"):
                actions.append((1, "c", "alpha"))  # bracket as c
                actions.append((1, "", "same"))
                actions.append((1, "", "non"))
            elif ch.isdigit():
                if ch == "6":
                    actions.append((1, "g", "digit"))
                    actions.append((1, "b", "digit"))
                elif ch in _DIGIT_EMIT:
                    actions.append((1, _DIGIT_EMIT[ch], "digit"))
                else:
                    # Non-ASCII digits emit nothing an alias
                    # can match (compact deletes them); the
                    # kept reading still opens a digit run.
                    actions.append((1, "", "digit"))
                actions.append((1, "", "digit_delete"))
            elif ch.isalpha():
                actions.append(
                    (1, ch if "a" <= ch <= "z" else "", "alpha"))
            else:
                actions.append((1, "", "non"))
            for node, pending, context in states:
                for advance, emitted, kind in actions:
                    if kind == "same":
                        next_context = context
                    elif kind == "digit":
                        next_context = _dp_digit_context(
                            context, False)
                    elif kind == "digit_delete":
                        next_context = _dp_digit_context(
                            context, True)
                    elif kind == "alpha":
                        if not _dp_close_run_valid(context, True):
                            continue
                        next_context = "alpha"
                    else:  # "non"
                        if context == "alpha":
                            next_context = "word_non"
                        elif context in ("word_non",
                                         "shield_non"):
                            next_context = context
                        elif isinstance(context, tuple):
                            left_kind, _run, deletions = context
                            if left_kind == "alpha" \
                                    and deletions:
                                # F3 shield deleted; the
                                # following word must still
                                # arrive (terminal guard).
                                next_context = "shield_non"
                            elif not _dp_close_run_valid(
                                    context, False):
                                continue
                            elif left_kind in (
                                    "alpha", "word_non",
                                    "shield_non"):
                                next_context = "word_non"
                            else:
                                next_context = "non"
                        else:
                            next_context = "non"
                    if emitted:
                        fed = _dp_feed(node, pending, emitted)
                    else:
                        fed = {(node, pending)}
                    target = states_by_pos[i + advance]
                    for next_node, next_pending in fed:
                        target.add(
                            (next_node, next_pending, next_context))
    return matched


def _needs_dp_matcher(product: str) -> bool:
    """Route to DP when enumeration would be capped
    (incomplete, C1) or exponential (C4): >8 leet symbols
    or digits, >6 multi-character leet occurrences, long
    labels, or an estimated reading-combination count past
    a small budget. Counts are taken after the fold
    pipelines so fold-created symbols/digits count too."""
    if len(product) > 256:
        return True
    protected = _protect(product, strip_pua=True)
    variants = [_unprotect(piped)
                for piped in _fold_pipelines(protected)]
    variants.append(product)
    for value in variants:
        symbols = sum(
            1 for ch in value
            if ch in _LEET_SYMBOL_READINGS
            or unicodedata.category(ch) in ("Ps", "Pi"))
        digits = sum(1 for ch in value if ch in "0123456789")
        multi = len(_MULTI_LEET_RE.findall(value))
        if symbols > 8 or digits > 8 or multi > 6:
            return True
        sixes = value.count("6")
        qualifiers = sum(1 for ch in value if ch in "()[]{}\"'")
        # Euro signs carry a fourth (fold) reading (D1).
        euros = sum(value.count(ch)
                    for ch in _LEET_SYMBOL_EXTRA_READINGS)
        combos = (3 ** (symbols - euros) * 4 ** euros
                  * 3 ** digits * 2 ** multi
                  * 2 ** sixes * (qualifiers + 1))
        if combos > 20000:
            return True
    return False


@lru_cache(maxsize=8192)
def _native_product_key_cached(product: str) -> str:
    """Canonical native-product key for a self-reported product
    string, or "" when it is not one of the five native products.
    Fail-closed on spelling variants: compact-form match
    (longest alias first, so "Grok( Bot" keys grok-bot, not
    grok) plus spaced exact match, both after the Dart
    closure fold. Cached: list/invoke paths re-check the
    same product strings repeatedly (C4)."""
    if _needs_dp_matcher(product):
        forms = _dp_alias_forms(product)
    else:
        forms = {form for form in _compact_forms(product)
                 if form in _COMPACT_TO_KEY}
    matches = [
        (len(form), form, _COMPACT_TO_KEY[form]) for form in forms
    ]
    if matches:
        return max(matches)[2]
    return _ALIAS_TO_KEY.get(_normalize(product), "")


def native_product_key(product) -> str:
    if not isinstance(product, str):
        return ""
    return _native_product_key_cached(product)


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
