"""最高指令 guard: native products are the agent itself, never an
API model window; no handshake evidence means pending, not
connected. Covers ChatGPT/Codex/Grok/Grok Bot/Cursor plus a plain
API model member that must keep working under its own name.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import admit_agent

import pytest
from fastapi.testclient import TestClient

from app import api_adapter, config, native_agents, storage
from app.identity.keyhash import hash_key_map

ADMIN = {"X-API-Key": "tkey-a"}
NATIVE = [
    ("chatgpt", "ChatGPT"),
    ("codex", "Codex"),
    ("grok", "Grok"),
    ("grokbot", "Grok Bot"),
    ("cursor", "Cursor"),
]


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_FLEET_HUB_PUBLIC_URL", "https://hub.example")
    monkeypatch.setenv(
        "AI_FLEET_TENANT_API_KEYS",
        json.dumps(hash_key_map({"tkey-a": "tenant-a"})),
    )
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "native.db"))
    for name in list(os.environ):
        if name.startswith(("AI_FLEET_GROK", "AI_FLEET_CURSOR",
                            "AI_FLEET_CODEX")):
            monkeypatch.delenv(name, raising=False)
    storage.init_db()
    from app.main import app

    with TestClient(app) as client:
        members = NATIVE + [("apimodel", "")]
        for aid, product in members:
            r = client.post(
                "/agents", headers=ADMIN,
                json={"agent_id": aid, "name": aid,
                      "endpoint": f"http://{aid}"},
            )
            assert r.status_code == 200, r.text
            admit_agent(client, "tkey-a", aid,
                        account_ref=f"vendor-{aid}")
            if product:
                with storage.connect() as conn:
                    conn.execute(
                        "UPDATE agents SET product = ? "
                        "WHERE tenant_id = ? AND agent_id = ?",
                        (product, "tenant-a", aid),
                    )
                    conn.commit()
        yield client


def test_native_registry_aliases_and_wake_truth():
    assert native_agents.native_product_key("ChatGPT") == "chatgpt"
    assert native_agents.native_product_key("OpenAI Codex") == "codex"
    assert native_agents.native_product_key("xAI Grok") == "grok"
    assert native_agents.native_product_key("Grok Bot") == "grok-bot"
    assert native_agents.native_product_key("Cursor") == "cursor"
    assert native_agents.native_product_key("Muse") == ""
    # No official Hub wake path: must read unsupported, not implied.
    assert native_agents.hub_can_wake("ChatGPT") is False
    assert native_agents.hub_can_wake("Grok Bot") is False
    assert native_agents.hub_can_wake("Codex") is True


@pytest.mark.parametrize("aid,product", NATIVE)
@pytest.mark.parametrize("tier", ["near_realtime", "daily"])
def test_native_member_cannot_be_retiered_to_api(hub, aid, product, tier):
    r = hub.patch(f"/agents/{aid}", headers=ADMIN,
                  json={"response_tier": tier})
    assert r.status_code == 400, r.text
    assert product in r.text and "冒充" in r.text
    with pytest.raises(api_adapter.AdapterError):
        api_adapter.put_adapter("tenant-a", aid, {
            "response_tier": tier, "provider": "x", "model": "m",
            "base_url": "https://api.example/v1",
            "key_source": "env", "env_var": "OCTOPUS_AGENT_KEY_X",
        })
    # Realtime (official channel) stays allowed.
    r = hub.patch(f"/agents/{aid}", headers=ADMIN,
                  json={"response_tier": "realtime"})
    assert r.status_code == 200, r.text


def test_legacy_api_row_never_answers_in_native_name(hub, monkeypatch):
    # Row written directly, as before the guard existed.
    now = datetime.now(timezone.utc).isoformat()
    storage.upsert_agent_adapter({
        "tenant_id": "tenant-a", "agent_id": "chatgpt",
        "response_tier": "near_realtime", "provider": "openai",
        "model": "gpt-x", "base_url": "https://api.example/v1",
        "key_source": "env", "secret_name": "",
        "env_var": "OCTOPUS_AGENT_KEY_CHATGPT", "capabilities": [],
        "permissions": [], "instructions": "", "memory_summary": "",
        "task_context": "", "daily_batch_time": "09:00",
        "price_in_cents_per_1k": None, "price_out_cents_per_1k": None,
        "budget_cap_cents": None, "enabled": True, "updated_at": now,
    })
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_CHATGPT", "test-key")
    calls = []
    monkeypatch.setattr(
        api_adapter, "transport",
        lambda *a, **k: calls.append(a) or {
            "choices": [{"message": {"content": "fake"}}], "usage": {}})
    with pytest.raises(api_adapter.AdapterError) as exc:
        api_adapter.invoke("tenant-a", "chatgpt", {"prompt": "hi"})
    assert exc.value.status == 409
    handled = api_adapter.maybe_auto_invoke(
        "tenant-a", "chatgpt", reason="task_assigned", prompt="hi",
        task_id="t1", sync=True)
    assert handled is True  # refused, not retried down another path
    assert calls == []  # chat-completions never called


def test_plain_api_model_member_still_works(hub, monkeypatch):
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_APIMODEL", "test-key")
    out = api_adapter.put_adapter("tenant-a", "apimodel", {
        "response_tier": "near_realtime", "provider": "example",
        "model": "m1", "base_url": "https://api.example/v1",
        "key_source": "env", "env_var": "OCTOPUS_AGENT_KEY_APIMODEL",
    })
    assert out["configured"] is True
    monkeypatch.setattr(
        api_adapter, "transport",
        lambda *a, **k: {
            "choices": [{"message": {"content": "api reply"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    run = api_adapter.invoke("tenant-a", "apimodel", {"prompt": "hi"})
    assert run["status"] == "completed" and run["result"] == "api reply"


def test_handshake_pending_until_evidence(hub):
    agents = {a["agent_id"]: a
              for a in hub.get("/agents", headers=ADMIN).json()}
    for aid, _product in NATIVE:
        hs = agents[aid]["native_handshake"]
        assert hs["state"] == "pending", (aid, hs)
        assert hs["evidence"] == []
    assert agents["apimodel"]["native_handshake"]["state"] == "not_native"
    assert agents["chatgpt"]["native_handshake"]["hub_can_wake"] is False

    # OAuth token bound to the agent = product session handshook.
    now = datetime.now(timezone.utc)
    with storage.connect() as conn:
        conn.execute(
            "INSERT INTO oauth_tokens (token_hash, token_type, client_id,"
            " tenant_id, agent_id, resource, scope, family_id,"
            " expires_at, revoked_at, created_at, last_used_at) VALUES"
            " ('h1', 'access', 'client-1', 'tenant-a', 'chatgpt',"
            "  'https://hub.example/mcp', 'octopus:read', 'fam-1', ?,"
            "  NULL, ?, ?)",
            ((now + timedelta(hours=1)).isoformat(), now.isoformat(),
             now.isoformat()),
        )
        conn.commit()
    agents = {a["agent_id"]: a
              for a in hub.get("/agents", headers=ADMIN).json()}
    hs = agents["chatgpt"]["native_handshake"]
    assert hs["state"] == "verified" and hs["evidence"] == ["oauth"]

    table = api_adapter.capability_table("tenant-a")["agents"]
    row = next(r for r in table if r["agent_id"] == "grokbot")
    assert row["native_handshake"]["state"] == "pending"
    assert row["native_handshake"]["hub_can_wake"] is False


def test_ui_owner_activation_flow_lands_product_pending(hub):
    # Mirrors Agents page: create member, connect code prefilled
    # with the native product, owner redeems in-app. Activation is
    # not handshake: state stays pending until OAuth/runner binds.
    r = hub.post("/agents", headers=ADMIN,
                 json={"agent_id": "grok-live", "name": "Grok Bot",
                       "capabilities": ["execute"]})
    assert r.status_code == 200, r.text
    code = hub.post("/connect-codes", headers=ADMIN, json={
        "agent_id": "grok-live", "name": "Grok Bot",
        "vendor": "Grok Bot"})
    assert code.status_code == 200, code.text
    redeem = hub.post("/connect/redeem", json={
        "code": code.json()["code"], "display_name": "Grok Bot",
        "product": "Grok Bot"})
    assert redeem.status_code == 200, redeem.text
    assert redeem.json()["status"] == "Active"
    assert redeem.json()["product"] == "Grok Bot"
    agents = {a["agent_id"]: a
              for a in hub.get("/agents", headers=ADMIN).json()}
    hs = agents["grok-live"]["native_handshake"]
    assert hs["state"] == "pending" and hs["hub_can_wake"] is False


# Every spelling the system itself recognizes for the five native
# products (desktop vendorKey alias table + normalization), plus
# separator/parenthetical variants of the same. A self-reported
# product string in any of these spellings must hit the guard:
# redeem lets the agent's own product override the owner's vendor
# prefill, and legacy rows may carry historical spellings (F1).
SPELLINGS = [
    ("Chat GPT", "chatgpt"), ("chat-gpt", "chatgpt"),
    ("Chat_GPT", "chatgpt"), ("ChatGPT (OpenAI)", "chatgpt"),
    ("OpenAI ChatGPT", "chatgpt"), ("chatgpt api", "chatgpt"),
    ("Codex CLI", "codex"), ("codex-cli", "codex"),
    ("OpenAI Codex", "codex"), ("Codex (OpenAI)", "codex"),
    ("Grok API", "grok"), ("xAI Grok", "grok"),
    ("Grok (xAI)", "grok"),
    ("grok-bot", "grok-bot"), ("Grok_Bot", "grok-bot"),
    ("grokbot", "grok-bot"), ("xAI Grok Bot", "grok-bot"),
    ("Grok Bot (xAI)", "grok-bot"),
    ("Cursor AI", "cursor"), ("cursor-editor", "cursor"),
    ("Cursor (Anysphere)", "cursor"), ("cursor_api", "cursor"),
]
AID_BY_KEY = {"chatgpt": "chatgpt", "codex": "codex", "grok": "grok",
              "grok-bot": "grokbot", "cursor": "cursor"}


# Visual respellings vendorKey does NOT recognize (no logo), but
# the raw product string still shows as the member subtitle, so
# an API member labelled this way impersonates the body
# (#pva1lj F1 probe on main a1d2cb4). Guard must fold them.
FOLD_SPELLINGS = [
    ("ＣｈａｔＧＰＴ", "chatgpt"), ("Chat.GPT", "chatgpt"),
    ("chat/gpt", "chatgpt"), ("Chat\u200bGPT", "chatgpt"),
    ("\u0421hatGPT", "chatgpt"), ("ChatGPT.", "chatgpt"),
    ("ChatGPT!", "chatgpt"), ("ChatGPT\U0001f525", "chatgpt"),
    ("chatgpt\u0301", "chatgpt"), ("C0dex", "codex"),
    ("Codex.CLI", "codex"), ("CodexCLI", "codex"),
    ("Gr0k", "grok"), ("Grok.API", "grok"),
    ("Grok.Bot", "grok-bot"), ("grok|bot", "grok-bot"),
    ("Ｇｒｏｋ Ｂｏｔ", "grok-bot"), ("GrokBotAPI", "grok-bot"),
    ("Cursor.AI", "cursor"), ("Ｃｕｒｓｏｒ", "cursor"),
    ("CursorAI", "cursor"), ("Curs0r", "cursor"),
    # #ugnx47 self-probe residual bypasses on ed675a6.
    ("\u1d04hatgpt", "chatgpt"), ("ch\u0251tgpt", "chatgpt"),
    ("(chatgpt)", "chatgpt"), ("\u0262rok", "grok"),
    ("cur\ua731or", "cursor"), ("\U0001f152ursor", "cursor"),
    ("chat\u0262pt", "chatgpt"), ("chatgpt\u00a9", "chatgpt"),
]


def test_native_spelling_matrix_recognized():
    for spelling, key in SPELLINGS + FOLD_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, spelling
    # Non-native and bad shapes stay non-native, never raise (M1).
    for other in ("Muse", "Gemini", "my cursor", "cursorly",
                  "grokster", "", None, 123, 4.5, True,
                  ["cursor"], {"product": "cursor"}):
        assert native_agents.native_product_key(other) == "", other


@pytest.mark.parametrize("spelling,key", SPELLINGS)
@pytest.mark.parametrize("tier", ["near_realtime", "daily"])
def test_native_spelling_variants_cannot_be_retiered(
        hub, spelling, key, tier):
    aid = AID_BY_KEY[key]
    with storage.connect() as conn:
        conn.execute(
            "UPDATE agents SET product = ? "
            "WHERE tenant_id = ? AND agent_id = ?",
            (spelling, "tenant-a", aid))
        conn.commit()
    r = hub.patch(f"/agents/{aid}", headers=ADMIN,
                  json={"response_tier": tier})
    assert r.status_code == 400, (spelling, tier, r.text)
    agents = {a["agent_id"]: a
              for a in hub.get("/agents", headers=ADMIN).json()}
    hs = agents[aid]["native_handshake"]
    assert hs["state"] == "pending", (spelling, hs)
    assert hs["product_key"] == key, (spelling, hs)


@pytest.mark.parametrize("spelling,key", [
    ("Chat GPT", "chatgpt"), ("grok-bot", "grok-bot"),
    ("Cursor AI", "cursor"), ("Codex CLI", "codex"),
    ("Grok API", "grok"), ("ＣｈａｔＧＰＴ", "chatgpt"),
    ("Grok.Bot", "grok-bot"), ("Cursor.AI", "cursor"),
])
def test_native_probe_spellings_cannot_put_adapter(hub, spelling, key):
    aid = AID_BY_KEY[key]
    with storage.connect() as conn:
        conn.execute(
            "UPDATE agents SET product = ? "
            "WHERE tenant_id = ? AND agent_id = ?",
            (spelling, "tenant-a", aid))
        conn.commit()
    with pytest.raises(api_adapter.AdapterError):
        api_adapter.put_adapter("tenant-a", aid, {
            "response_tier": "near_realtime", "provider": "x",
            "model": "m", "base_url": "https://api.example/v1",
            "key_source": "env", "env_var": "OCTOPUS_AGENT_KEY_X",
        })


# #304 wuse FAIL F-A..F-H on ed675a6: word-internal separators,
# Dart closure-table coverage, I/l/1 equivalence, fillers, Mc
# marks, whole-label parens, leet @$+96, legacy-row NUL.
FAIL304_SPELLINGS = [
    ("C.ursor", "cursor"), ("Cod.ex", "codex"), ("C ursor", "cursor"),
    ("ChatG.PT", "chatgpt"), ("Gr.ok", "grok"),
    ("ᴄʜᴀᴛɢᴘᴛ", "chatgpt"), ("🅒🅗🅐🅣🅖🅟🅣", "chatgpt"),
    ("⒞⒣⒜⒯⒢⒫⒯", "chatgpt"), ("ϲursor", "cursor"),
    ("CΗatGPT", "chatgpt"), ("Grok Βot", "grok-bot"),
    ("CodΣx", "codex"), ("Cuгsor", "cursor"), ("Codєx", "codex"),
    ("ᏟhatGPT", "chatgpt"), ("Cµrsor", "cursor"), ("Code×", "codex"),
    ("CursorAl", "cursor"), ("Openal ChatGPT", "chatgpt"),
    ("Codex Cll", "codex"), ("C\u115fursor", "cursor"),
    ("C\u2800ursor", "cursor"), ("C\u093ehatGPT", "chatgpt"),
    ("(ChatGPT)", "chatgpt"), ("Ch@tGPT", "chatgpt"),
    ("Cur$or", "cursor"), ("Cha+GPT", "chatgpt"),
    ("9rok", "grok"), ("6rok", "grok"), ("Grok 6ot", "grok-bot"),
    ("C\x00ursor", "cursor"), ("Coclex", "codex"),
    ("ChatGPT❨beta❩", "chatgpt"), ("grok|bot", "grok-bot"),
]


def test_native_fail304_spellings_recognized():
    for spelling, key in FAIL304_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, spelling


# #304 wuse re-review residual on d6fc3eb: F-A2 leet symbols as
# inserted separators (dual mapped/deleted reading), F-G2 leet
# siblings, F-G3 per-position "6" readings, F-F2 nested/unclosed
# qualifier brackets.
FAIL304_RESIDUAL_SPELLINGS = [
    ("C+ursor", "cursor"), ("C@ursor", "cursor"),
    ("Cur$sor", "cursor"), ("Chat+GPT", "chatgpt"),
    ("Cod+ex", "codex"), ("Grok+Bot", "grok-bot"),
    ("Cod\u20acx", "codex"), ("(ursor", "cursor"),
    ("Cur\u00a7or", "cursor"), ("Grok 8ot", "grok-bot"),
    ("Codex Cl!", "codex"), ("Gro<", "grok"),
    ("Cur!sor", "cursor"), ("C\u20acursor", "cursor"),
    ("6rok 6ot", "grok-bot"), ("6rok6ot", "grok-bot"),
    ("Grok6ot", "grok-bot"), ("6rokbot", "grok-bot"),
    ("ChatGPT ((OpenAI))", "chatgpt"),
    ("ChatGPT (OpenAI", "chatgpt"),
    ("Grok [[xAI]]", "grok"), ("ChatGPT (OpenAI))", "chatgpt"),
    ("Grok [xAI", "grok"), ("Cursor ((AI))", "cursor"),
]


def test_native_fail304_residual_spellings_recognized():
    for spelling, key in FAIL304_RESIDUAL_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, spelling
    # Trailing-digit version-like names stay legitimate (F-A2).
    for other in ("Cursor7", "ChatGPT 4", "ChatGPT4", "Ernest",
                  "Gernot", "my cursor", "cursorly"):
        assert native_agents.native_product_key(other) == "", other


def test_unicode_fold_table_matches_dart_source():
    """Python fold table is generated from the Dart closure table;
    drift between them reopens #304 F-B."""
    import pathlib
    import re as _re

    from app.unicode_fold import UNICODE_FOLD_MAP

    dart = (pathlib.Path(__file__).resolve().parents[2]
            / "flutter-app" / "lib" / "core" / "unicode_fold.dart")
    if not dart.exists():
        pytest.skip("dart source not in this checkout/image")
    pairs = _re.findall(r"(0x[0-9A-Fa-f]+):\s*'([^']*)'",
                         dart.read_text(encoding="utf-8"))
    assert {int(k, 16): v for k, v in pairs} == UNICODE_FOLD_MAP


def test_native_reverse_substitution_matrix():
    """Every codepoint the fold table maps to a letter, substituted
    into a native key, must still hit the guard (#304 F-B)."""
    from app.unicode_fold import UNICODE_FOLD_MAP

    rev = {}
    for code, val in UNICODE_FOLD_MAP.items():
        if len(val) == 1 and val.isalpha():
            rev.setdefault(val.lower(), []).append(code)
    for key in ("chatgpt", "codex", "grok", "grokbot", "cursor"):
        want = "grok-bot" if key == "grokbot" else key
        for i, ch in enumerate(key):
            for code in rev.get(ch, []):
                variant = key[:i] + chr(code) + key[i + 1:]
                assert native_agents.native_product_key(variant) == want, \
                    (variant, hex(code))


# #304 wuse re-review residual on 9a6f570: B1 per-position dual
# readings, B2 stray-closer qualifier, B3 NFKD/Dart divergence,
# B4 Ps/Pe bracket repertoire, B5 leet siblings, B6 quote
# qualifiers + multi-char leet, WK longest-alias key.
FAIL304_B1B6_SPELLINGS = [
    ("C+od\u20acx", "codex"), ("((ursor", "cursor"),
    ("Cod\u20acx (OpenAI", "codex"), ("@(hatGPT", "chatgpt"),
    ("ChatGPT OpenAI)", "chatgpt"), ("Grok xAI]", "grok"),
    ("C\u00bdursor", "cursor"), ("Chat\u00bdGPT", "chatgpt"),
    ("Grok\u00bdBot", "grok-bot"), ("C\u2474ursor", "cursor"),
    ("ChatGPT \u300aOpenAI\u300b", "chatgpt"),
    ("ChatGPT \u27e6OpenAI\u27e7", "chatgpt"),
    ("ChatGPT \u301aOpenAI\u301b", "chatgpt"),
    ("6r0k\u27e6xAI\u27e7", "grok"),
    ("ChatGPT \u300aOpenAI", "chatgpt"),
    ("{ursor", "cursor"), ("[ursor", "cursor"),
    ("Curs\u00b0r", "cursor"), ("Curs\u2218r", "cursor"),
    ("\u00a9ur$0r", "cursor"), ("Cha\u2020GPT", "chatgpt"),
    ("C#atGPT", "chatgpt"), ("Ch^tGPT", "chatgpt"),
    ("Cur\u00dfor", "cursor"), ("Cod\u00a3x", "codex"),
    ("Cur!sor", "cursor"), ("Gro\u2039", "grok"),
    ("Gro\u00ab", "grok"),
    ('ChatGPT "OpenAI"', "chatgpt"),
    ("ChatGPT \u201cOpenAI\u201d", "chatgpt"),
    ("ChatGPT \u00abOpenAI\u00bb", "chatgpt"),
    ("Code><", "codex"), ("C()dex", "codex"),
    ("C|_|rs0r", "cursor"), ("C|-|atGPT", "chatgpt"),
    ("Gro|<", "grok"),
    ("Grok( Bot", "grok-bot"), ("Grok (Bot)", "grok-bot"),
    ("Grok Bot)", "grok-bot"),
]


def test_native_fail304_b1b6_spellings_recognized():
    for spelling, key in FAIL304_B1B6_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, spelling
    for other in ("Cursor7", "ChatGPT 4", "ChatGPT4", "Codex6",
                  "Ernest", "Gernot", "my cursor", "cursorly",
                  "ChatGPT (OpenAI) extra", "cursor pro"):
        assert native_agents.native_product_key(other) == "", other
