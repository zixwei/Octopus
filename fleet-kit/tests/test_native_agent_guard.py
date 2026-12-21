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


def test_auto_wake_job_retry_reuses_completed_adapter_run(hub, monkeypatch):
    """A queue retry with the same durable job id must not call a model twice."""
    monkeypatch.setenv("OCTOPUS_AGENT_KEY_APIMODEL", "test-key")
    api_adapter.put_adapter("tenant-a", "apimodel", {
        "response_tier": "near_realtime", "provider": "example",
        "model": "m1", "base_url": "https://api.example/v1",
        "key_source": "env", "env_var": "OCTOPUS_AGENT_KEY_APIMODEL",
    })
    calls = []
    monkeypatch.setattr(
        api_adapter, "transport",
        lambda *a, **k: calls.append(a) or {
            "choices": [{"message": {"content": "once"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    payload = {"tenant_id": "tenant-a", "agent_id": "apimodel",
               "prompt": "wake once", "_octopus_job_id": "job-stable-1"}

    api_adapter._auto_wake_job(payload)
    api_adapter._auto_wake_job(payload)

    assert len(calls) == 1
    runs = storage.list_adapter_runs("tenant-a", agent_id="apimodel")
    assert len(runs) == 1 and runs[0]["status"] == "completed"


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


def test_ui_owner_activation_flow_requires_approval_before_reconnect(hub):
    # A prefilled code cannot admit/reactivate a Pending member. The owner
    # follows the normal subscription + approval path, then issues a fresh
    # code; native handshake remains pending until OAuth/runner evidence.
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
    unknown = hub.post("/connect/redeem", json={"code": "not-a-real-code"})
    assert redeem.status_code == unknown.status_code == 401
    assert redeem.json()["detail"] == unknown.json()["detail"]
    pending = {a["agent_id"]: a
               for a in hub.get("/agents", headers=ADMIN).json()}["grok-live"]
    assert pending["status"] == "Pending" and pending["product"] == ""

    admit_agent(hub, "tkey-a", "grok-live", vendor="Grok Bot",
                account_ref="grok-live-subscription")
    fresh_code = hub.post("/connect-codes", headers=ADMIN, json={
        "agent_id": "grok-live", "name": "Grok Bot",
        "vendor": "Grok Bot"})
    assert fresh_code.status_code == 200, fresh_code.text
    connected = hub.post("/connect/redeem", json={
        "code": fresh_code.json()["code"], "display_name": "Grok Bot",
        "product": "Grok Bot"})
    assert connected.status_code == 200, connected.text
    assert connected.json()["status"] == "Active"
    assert connected.json()["product"] == "Grok Bot"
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


# #304 wuse re-review residual B1-B6 on 9a6f570: per-position
# leet map/delete/keep readings, extra-closer qualifier words,
# NFKD fraction divergence, Unicode bracket pairs, leet
# siblings, quote qualifiers and multi-character leet.
FAIL304_B_SPELLINGS = [
    # B1 mixed map/delete in one label.
    ("C+od\u20acx", "codex"), ("((ursor", "cursor"),
    ("Cod\u20acx (OpenAI", "codex"), ("@(hatGPT", "chatgpt"),
    ("C7od3x", "codex"), ("cod37xcli", "codex"),
    ("97rok", "grok"), ("ChatGP77", "chatgpt"),
    # B2 extra closer with qualifier word.
    ("ChatGPT OpenAI)", "chatgpt"), ("Grok xAI]", "grok"),
    ("Grok Bot)", "grok-bot"), ("ChatGPT Open AI)", "chatgpt"),
    # B3 fraction/circled-digit insertion (NFKD divergence).
    ("C\u00bdursor", "cursor"), ("Chat\u00bdGPT", "chatgpt"),
    ("Grok\u00bdBot", "grok-bot"), ("C\u247dursor", "cursor"),
    # B4 Unicode bracket qualifier pairs / unclosed.
    ("ChatGPT \u300aOpenAI\u300b", "chatgpt"),
    ("ChatGPT \u27e6OpenAI\u27e7", "chatgpt"),
    ("ChatGPT \u301aOpenAI\u301b", "chatgpt"),
    ("6r0k\u27e6xAI\u27e7", "grok"),
    ("ChatGPT \u300aOpenAI", "chatgpt"),
    # B5 leet siblings.
    ("{ursor", "cursor"), ("[ursor", "cursor"),
    ("Curs\u00b0r", "cursor"), ("\u00a9ur$0r", "cursor"),
    ("Cha\u2020GPT", "chatgpt"), ("Cod\u00a3x", "codex"),
    ("Cur\u00dfor", "cursor"), ("C#atGPT", "chatgpt"),
    ("Ch^tGPT", "chatgpt"), ("Gro\u2039", "grok"),
    ("Gro\u00ab", "grok"), ("C\u2218dex", "codex"),
    ("Cursor A\u01c3", "cursor"), ("Cursor A\u2757", "cursor"),
    # B6 quote qualifiers and multi-character leet.
    ('ChatGPT "OpenAI"', "chatgpt"),
    ("ChatGPT \u201cOpenAI\u201d", "chatgpt"),
    ("ChatGPT \u00abOpenAI\u00bb", "chatgpt"),
    ("ChatGPT 'OpenAI'", "chatgpt"),
    ("Code><", "codex"), ("C()dex", "codex"),
    ("C|_|rs0r", "cursor"), ("C|-|atGPT", "chatgpt"),
    ("Gro|<", "grok"),
    # WK: longest alias wins over the spaced short alias.
    ("Grok( Bot", "grok-bot"), ("Grok (Bot)", "grok-bot"),
]


def test_native_fail304_b_spellings_recognized():
    for spelling, key in FAIL304_B_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, spelling
    for other in ("Cursor7", "Cursor77", "ChatGPT 4", "ChatGPT4",
                  "ChatGPT 4)", "C#", "C++", "Ernest", "Gernot",
                  "my cursor", "cursorly", "ChatGPT extra",
                  "Cursor's Editor", "Muse", "Gemini"):
        assert native_agents.native_product_key(other) == "", other


def test_native_fail304_b_matrices():
    """Generated matrices behind B1-B5: leet replacement plus
    leet-symbol insertion at every position, every Pe extra
    closer, fraction insertion at every position, every Ps
    unclosed qualifier."""
    import unicodedata

    aliases = {"chatgpt": "chatgpt", "codex": "codex",
               "grok": "grok", "grokbot": "grok-bot",
               "cursor": "cursor"}
    leet = {"@": "a", "$": "s", "+": "t", "\u20ac": "e",
            "!": "i", "(": "c", "\u00a7": "s", "<": "k",
            "\u00a2": "c", "{": "c", "[": "c", "\u00a9": "c",
            "\u00b0": "o", "\u2218": "o", "\u2020": "t",
            "#": "h", "^": "a", "\u00df": "s", "\u00a3": "e",
            "\u01c3": "i", "\u2757": "i", "\u2039": "k",
            "\u00ab": "k", "|": "l"}
    for alias, want in aliases.items():
        for sym, letter in leet.items():
            for i, ch in enumerate(alias):
                if ch != letter:
                    continue
                replaced = alias[:i] + sym + alias[i + 1:]
                assert native_agents.native_product_key(
                    replaced) == want, replaced
                for ins in leet:
                    for j in range(len(replaced) + 1):
                        variant = replaced[:j] + ins + replaced[j:]
                        assert native_agents.native_product_key(
                            variant) == want, variant
    for code in range(0x110000):
        ch = chr(code)
        category = unicodedata.category(ch)
        if category == "Pe":
            assert native_agents.native_product_key(
                f"ChatGPT OpenAI{ch}") == "chatgpt", hex(code)
            assert native_agents.native_product_key(
                f"Grok xAI{ch}") == "grok", hex(code)
        elif category == "Ps":
            assert native_agents.native_product_key(
                f"ChatGPT {ch}OpenAI") == "chatgpt", hex(code)
    fractions = [chr(c) for c in
                 [0xBC, 0xBD, 0xBE] + list(range(0x2150, 0x215F))
                 + [0x2189] + list(range(0x247D, 0x2488))
                 + list(range(0x2491, 0x249C))]
    assert len(fractions) == 41
    for alias, want in aliases.items():
        for ch in fractions:
            for i in range(len(alias) + 1):
                variant = alias[:i] + ch + alias[i:]
                assert native_agents.native_product_key(
                    variant) == want, variant


# #304 wuse re-review residual C1-C5 on 77403fe: expansion-cap
# exhaustion, cl equivalence confluence, leet siblings, guard
# timing DoS, quote qualifier residuals.
FAIL304_C_SPELLINGS = [
    # C1 cap exhaustion: two deviations past the old cap.
    ("((((((((od\u20acx", "codex"),
    ("Ch@++++++++GPT", "chatgpt"),
    ("c777h4777t9777pt", "chatgpt"),
    ("((((((((((((cursor", "cursor"),
    ("ChatGPT+++++++++", "chatgpt"),
    ("c777777777ursor", "cursor"),
    # C2 equivalence confluence: 1/I for l inside cl.
    ("codexc1i", "codex"), ("CodexcIi", "codex"),
    ("codex c1i", "codex"), ("Codex C!I", "codex"),
    # C3 leet siblings and bar multi-character leet.
    ("Code\u2715", "codex"), ("Code\u2716", "codex"),
    ("codexcl\u2755", "codex"), ("Ch4tG\u20bdT", "chatgpt"),
    ("Curs0\u00ae", "cursor"), ("G|20k", "grok"),
    ("Grok|3ot", "grok-bot"), ("Co|)ex", "codex"),
    ("Grok|\u00dfot", "grok-bot"),
    # C5 quote qualifier residuals.
    ('ChatGPT OpenAI"', "chatgpt"),
    ("ChatGPT'OpenAI'", "chatgpt"),
    ("ChatGPT'OpenAI", "chatgpt"),
    ("ChatGPT Open AI\"", "chatgpt"),
]


def test_native_fail304_c_spellings_recognized():
    for spelling, key in FAIL304_C_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, \
            spelling
    for other in ("Cursor7", "Cursor777777777", "ChatGPT 4",
                  "ChatGPT 777777777", "my cursor", "cursorly",
                  "Cursor's Editor", "Cursor's", "Ernest",
                  "Gernot", "Cisco", "ChatGPT extra",
                  "Muse", "Gemini"):
        assert native_agents.native_product_key(other) == "", other


def test_native_guard_worst_case_label_is_fast():
    # C4: 40-char label that took ~11s under symbol x digit
    # enumeration; DP matching must stay far under a second,
    # including on a cold cache.
    import time

    label = "(((((((( c 7 o 7 d 7 e 7 x 7 c 7 l 7 i 7"
    native_agents._native_product_key_cached.cache_clear()
    start = time.monotonic()
    assert native_agents.native_product_key(label) == ""
    assert time.monotonic() - start < 1.0
    dense = "@$+\u20ac!\u00a7<\u00a2{\u00a9\u00b0\u2020#^" * 4
    native_agents._native_product_key_cached.cache_clear()
    start = time.monotonic()
    native_agents.native_product_key(dense[:64])
    assert time.monotonic() - start < 1.0


def test_native_fail304_b_spellings_blocked_at_hub(hub):
    # B1-B6 spellings at the entry points: handshake pending,
    # retier to an API tier refused, for every native key.
    for spelling, key in [
            ("C+od\u20acx", "codex"), ("ChatGPT OpenAI)", "chatgpt"),
            ("C\u00bdursor", "cursor"),
            ("ChatGPT \u300aOpenAI\u300b", "chatgpt"),
            ("{ursor", "cursor"), ('ChatGPT "OpenAI"', "chatgpt"),
            ("Code><", "codex"), ("Grok( Bot", "grok-bot"),
            ("((((((((od\u20acx", "codex"),
            ("codexc1i", "codex"), ("G|20k", "grok"),
            ('ChatGPT OpenAI"', "chatgpt")]:
        aid = AID_BY_KEY[key]
        with storage.connect() as conn:
            conn.execute(
                "UPDATE agents SET product = ? "
                "WHERE tenant_id = ? AND agent_id = ?",
                (spelling, "tenant-a", aid))
            conn.commit()
        r = hub.patch(f"/agents/{aid}", headers=ADMIN,
                      json={"response_tier": "near_realtime"})
        assert r.status_code == 400, (spelling, r.text)
        agents = {a["agent_id"]: a
                  for a in hub.get("/agents", headers=ADMIN).json()}
        hs = agents[aid]["native_handshake"]
        assert hs["state"] == "pending", (spelling, hs)
        assert hs["product_key"] == key, (spelling, hs)


# #304 wuse re-review residual D1-D3 on 7c39f6f: euro fold
# reading lost, trailing quote residue combos, qualifier
# suffix chains (enumeration and DP routes).
FAIL304_D_SPELLINGS = [
    # D1 euro sign as c (Dart fold) with a second deviation.
    ("\u20ac.ursor", "cursor"), ("\u20ac0dex", "codex"),
    ("\u20acurs0r", "cursor"), ("\u20ac\u20acursor", "cursor"),
    ("\u20acur$()r", "cursor"), ("\u20achatgpt", "chatgpt"),
    ("Cod\u20acx", "codex"),
    # D2 trailing quote/closer residue combos.
    ('ChatGPT OpenAI""', "chatgpt"),
    ("ChatGPT OpenAI''", "chatgpt"),
    ('ChatGPT (OpenAI)"', "chatgpt"),
    ('ChatGPT OpenAI "', "chatgpt"),
    ("ChatGPT (official))))'", "chatgpt"),
    ("Grok (xAI)''", "grok"),
    # D3 qualifier suffix chains.
    ("ChatGPT OpenAI) (xAI", "chatgpt"),
    ("ChatGPT OpenAI] [xAI", "chatgpt"),
    ("Grok xAI) (official", "grok"),
    ("\u00abcodexcli OpenAI) (xAI @@@@@@@@@", "codex"),
    ("grokbot]\u00abAI)@", "grok-bot"),
    ("codexcli[|3OpenAI]\u20ac", "codex"),
]


def test_native_fail304_d_spellings_recognized():
    for spelling, key in FAIL304_D_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, \
            spelling
    for other in ("Cursor's Editor", "Cursor's", "Cursor7",
                  "ChatGPT 4", 'ChatGPT 4"', "my cursor",
                  "cursorly", "Ernest", "Gernot", "Cisco",
                  "\u20ac100", "Gro\u00df", "\u00dfursor",
                  "Notes (draft) final"):
        assert native_agents.native_product_key(other) == "", other


def test_native_fail304_d_matrices():
    key = native_agents.native_product_key
    # D1: separator/digit insertion at every internal
    # position of a euro-as-c alias (boundary digits stay
    # version-like, same as Cursor7).
    for alias, want in [("cursor", "cursor"),
                        ("codex", "codex"),
                        ("chatgpt", "chatgpt")]:
        euro = "\u20ac" + alias[1:]
        for pos in range(1, len(euro)):
            for ins in (".", " ", "0", "7", "-", "_"):
                variant = euro[:pos] + ins + euro[pos:]
                assert key(variant) == want, variant
    # D2: quote/closer residue tails on qualifier forms.
    for base, want in [("ChatGPT OpenAI", "chatgpt"),
                       ("ChatGPT (OpenAI)", "chatgpt"),
                       ("Grok xAI", "grok"),
                       ("Cursor editor", "cursor")]:
        for tail in ('"', "'", '""', "''", '"\'', '")',
                     ")'", '))"', ' "', '"""', ']"'):
            assert key(base + tail) == want, base + tail
    # D3: extra-closer qualifier then a second group/word.
    for variant, want in [
            ("ChatGPT OpenAI) (xAI) (official", "chatgpt"),
            ("ChatGPT OpenAI) foo bar", "chatgpt"),
            ('ChatGPT OpenAI) "xAI"', "chatgpt"),
            ("codexcli OpenAI) (xAI @@@@@@@@@", "codex"),
            ("grokbot xAI] (official @@@@@@@@@", "grok-bot")]:
        assert key(variant) == want, variant


def test_leet_fold_conflicts_pinned():
    # D1 scan: every leet symbol whose Dart closure fold
    # differs from its leet letter must carry the fold as
    # an extra reading, except sharp s (ss vs s, no alias
    # conflict). A fold-table change that adds a conflict
    # fails here instead of reopening the bypass.
    from app.unicode_fold import UNICODE_FOLD_MAP

    conflicts = {}
    for ch, letter in native_agents._LEET_SYMBOL_READINGS.items():
        folded = UNICODE_FOLD_MAP.get(ord(ch), ch)
        if folded != ch and folded != letter:
            conflicts[ch] = folded
    assert conflicts == {"\u20ac": "c", "\u00df": "ss"}, conflicts
    assert native_agents._LEET_SYMBOL_EXTRA_READINGS == {
        "\u20ac": ("c",)}


# #304 wuse re-review residual E1-E3 on 53a8036: bare
# qualifier plus symbol residue, DP suffix weaker than
# enumeration, grouped qualifier plus bare tail legit.
FAIL304_E_SPELLINGS = [
    # E1 qualifier word with symbol residue either side.
    ("ChatGPT OpenAI@", "chatgpt"),
    ("ChatGPT OpenAI.", "chatgpt"),
    ("ChatGPT OpenAI!", "chatgpt"),
    ("ChatGPT OpenAI(", "chatgpt"),
    ("ChatGPT OpenAI\u201c", "chatgpt"),
    ("ChatGPT OpenAI\u2032", "chatgpt"),
    ("ChatGPT OpenAI\u2014", "chatgpt"),
    ("Grok xAI@", "grok"),
    ("Codex OpenAI#", "codex"),
    ("ChatGPT @OpenAI", "chatgpt"),
    ("ChatGPT@OpenAI", "chatgpt"),
    # E2 DP-routed bare qualifier suffixes.
    ("()chatgpt AIBeta @@@@@@@@@", "chatgpt"),
    ("grokbot]\u00abAI)@ @@@@@@@@@", "grok-bot"),
    ("codexcli[|3OpenAI]\u20ac @@@@@@@@@", "codex"),
]


def test_native_fail304_e_spellings_recognized():
    for spelling, key in FAIL304_E_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, \
            spelling
    # E1 tail-symbol census: every ASCII symbol tail and
    # symbol-before-qualifier form strips.
    import string

    for symbol in string.punctuation:
        assert native_agents.native_product_key(
            "ChatGPT OpenAI" + symbol) == "chatgpt", symbol
        assert native_agents.native_product_key(
            "ChatGPT " + symbol + "OpenAI") == "chatgpt", symbol
    # E3 grouped qualifier plus bare tail stays legit,
    # digit tails stay version-like.
    for other in ("ChatGPT (OpenAI) extra",
                  "Grok (Bot) extra",
                  "ChatGPT 4@", "Cursor7@",
                  "ChatGPT extra", "Cursor's Editor",
                  "Cursor's", "Notes (draft) final"):
        assert native_agents.native_product_key(other) == "", other


def test_dp_suffix_bare_qualifier_equivalence():
    # E2: DP suffix判定 shares the qualifier closure,
    # including bare word plus symbol residue suffixes
    # with no bracket/quote at all.
    for suffix in (" AIBeta @@@", " OpenAI@", " @OpenAI",
                   "]AI)@ @@@", "[bOpenAI]\u20ac @@@"):
        assert native_agents._dp_suffix_strippable(suffix), suffix
    assert not native_agents._dp_suffix_strippable(" extra")
    assert not native_agents._dp_suffix_strippable(" 4@")


def test_dp_enumeration_equivalence_fuzz():
    # D3: DP suffix判定 and enumeration share the qualifier
    # closure; seeded fuzz over guard-shaped labels must
    # find zero alias-set divergence on small labels (where
    # enumeration is the complete oracle).
    import random

    rng = random.Random(304)
    alphabet = list("chatgprokecsuixlb0123456789@$+"
                    "\u20ac\u00a7()[]{}<>|\"' .-\u00ab\u00bb")
    for _ in range(2000):
        label = "".join(
            rng.choice(alphabet)
            for _ in range(rng.randint(3, 16)))
        if native_agents._needs_dp_matcher(label):
            continue
        enum = {form for form
                in native_agents._compact_forms(label)
                if form in native_agents._COMPACT_TO_KEY}
        assert native_agents._dp_alias_forms(label) == enum, label


# #304 wuse re-review residual F1-F3 on aeaa90c: digit-leet
# qualifier x symbol residue, symbol prefix x multiword
# qualifier, digit-glued word boundary shield.
FAIL304_F_SPELLINGS = [
    # F1 digit-leet qualifier word, residue either side.
    ("ChatGPT 0penAI@", "chatgpt"),
    ("ChatGPT Op3nAI @@@@@@@@@", "chatgpt"),
    ("Grok xA1@", "grok"),
    ("ChatGPT @0penAI", "chatgpt"),
    ("ChatGPT 0penAI)", "chatgpt"),
    ('ChatGPT 0penAI"', "chatgpt"),
    # F2 symbol prefix, multiword qualifier phrase.
    ("ChatGPT @Open AI", "chatgpt"),
    ("Grok @x AI", "grok"),
    ("Cursor @AI Editor", "cursor"),
    ("ChatGPT @@Open AI", "chatgpt"),
    # F3 digit shield between product and qualifier word.
    ("Codex0 CLI", "codex"),
    ("\u20acodex0 CLI", "codex"),
    ("Chat0 GPT", "chatgpt"),
    ("\u20achat0 GPT", "chatgpt"),
    ("Cursor0 AI", "cursor"),
    ("OpenAI0 ChatGPT", "chatgpt"),
    ("\u20acodex 0CLI", "codex"),
    ("OpenAI 0\u20achatGPT", "chatgpt"),
    ("ChatGPT OpenAI) (xAI) 777777777", "chatgpt"),
    ("ChatGPT0 (OpenAI)", "chatgpt"),
    ("ChatGPT 0@OpenAI", "chatgpt"),
    # Minor residuals: PUA separator, mark tails.
    ("ChatGPT\ue000OpenAI@", "chatgpt"),
    ("ChatGPT OpenAI\ufe0f", "chatgpt"),
    ("ChatGPT OpenAI\u0301", "chatgpt"),
]


def test_native_fail304_f_spellings_recognized():
    for spelling, key in FAIL304_F_SPELLINGS:
        assert native_agents.native_product_key(spelling) == key, \
            spelling
    # Version-like digit tails and bare tails stay legit:
    # the shield needs a following word, a qualifier word
    # needs a letter, a digit token between separators is
    # a version, not a shield.
    for other in ("ChatGPT 4", "ChatGPT4", "Cursor7",
                  "Cursor7@", "ChatGPT 4@",
                  "ChatGPT 777777777", "Cursor777777777",
                  "ChatGPT extra", "ChatGPT (OpenAI) extra",
                  "Cursor's Editor", "Cursor's",
                  "Codex 0 CLI", "0Codex", "ChatGPT-4",
                  "Cursor AI 777", "Notes (draft) final"):
        assert native_agents.native_product_key(other) == "", other


def test_dp_suffix_f_qualifier_equivalence():
    # F1/F2/F3 suffixes strip in the DP closure too.
    for suffix in (" 0penAI@", " @Open AI",
                   " OpenAI) (xAI) 777777777"):
        assert native_agents._dp_suffix_strippable(suffix), suffix
    assert not native_agents._dp_suffix_strippable(" 777")
    assert not native_agents._dp_suffix_strippable(" extra")
