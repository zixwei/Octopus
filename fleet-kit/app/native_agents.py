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


# Lookalike letters (Cyrillic/Greek) and leet digits that render
# as the Latin letters of the five product names. Exact-match
# after folding only, so ordinary names are unaffected.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y",
    "х": "x", "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b",
    "ɡ": "g", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v",
    "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w",
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    # Small-capital / IPA lookalikes NFKC does not fold
    # (#ugnx47 self-probe: ᴄhatgpt, ɢrok, curꜱor, chɑtgpt).
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f",
    "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s",
    "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    "ɑ": "a", "ɐ": "a",
    # Squared / negative-squared capitals (🅒ursor) -- NFKC
    # leaves them as symbols, so map the blocks explicitly.
    **{chr(0x1F130 + i): chr(ord("a") + i) for i in range(26)},
    **{chr(0x1F150 + i): chr(ord("a") + i) for i in range(26)},
    **{chr(0x1F170 + i): chr(ord("a") + i) for i in range(26)},
})


def _normalize(product) -> str:
    """Normalization for self-reported product spellings: every
    spelling the desktop vendorKey recognizes (flutter
    vendor_logos.dart: lower-case, strip trailing parenthetical
    qualifiers, fold underscore/hyphen runs to a space), plus
    the visual respellings a label can impersonate with even
    where vendorKey shows no logo -- the raw product string is
    displayed as the member subtitle, so "ＣｈａｔＧＰＴ",
    "Chat.GPT", "Chat<ZWSP>GPT" or a Cyrillic-lookalike
    "СhatGPT" must hit the guard too (#pva1lj F1 probe).
    Folding: NFKC (fullwidth/compatibility), drop format chars
    (zero-width etc.) and combining marks, map lookalike/leet
    chars, treat any non-alphanumeric run as a separator.
    Exact match against the alias table afterwards -- no
    substring matching, so "my cursor"/"cursorly" stay
    non-native. Non-strings normalize to "" instead of raising."""
    if not isinstance(product, str):
        return ""
    value = unicodedata.normalize("NFKC", product)
    # Strip (c)/(r)/TM before NFKD decomposes TM into letters.
    value = value.translate(str.maketrans("", "", "©®™"))
    value = unicodedata.normalize("NFKD", value)
    value = "".join(
        ch for ch in value
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    value = unicodedata.normalize("NFKC", value).lower()
    value = value.translate(_CONFUSABLES)
    while True:
        stripped = re.sub(r"\s*\([^)]*\)\s*$", "", value).strip()
        # "(chatgpt)" is the whole label, not a qualifier:
        # stripping it to "" would let it impersonate (#ugnx47).
        if stripped == value or not stripped:
            break
        value = stripped
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


# Keys themselves are aliases too ("grok-bot" normalizes to
# "grok bot"); every alias above is stored pre-normalized and
# re-normalized here so the table cannot drift from _normalize.
_ALIAS_TO_KEY = {
    _normalize(alias): key
    for key, (_label, aliases, _wake) in NATIVE_PRODUCTS.items()
    for alias in aliases | {key}
}


def native_product_key(product) -> str:
    """Canonical native-product key for a self-reported product
    string, or "" when it is not one of the five native products.
    Fail-closed on spelling variants: see _normalize."""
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
