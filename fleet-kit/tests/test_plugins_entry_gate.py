"""#322 attempt44 entry-gate completion (design v1 + v2.3).

Row mapping (A12/L15: per-row, no aggregate-only PASS):
- test_missing01..50 map 1:1 to the 50 self-reported missing
  rows of the attempt44 entry table (7886198095), in order.
  Row 27 limitation pin, row 44 constructive, row 48 smoke,
  row 50 documentation.
- test_wuse_a01..a15 map 1:1 to wuse audit A1-A15
  (7886474417): A1 install-400 no-echo, A2 percent label,
  A3 uppercase/camel label, A4 deletion closure, A5 perf
  adversarial, A6 fixed-point matrix, A7 holdout disjoint,
  A8 args independent strong, A9 sessionx near-miss,
  A10 query code, A11 your three forms, A12 per-row mapping,
  A13 _view version, A14 auth api_key/none, A15 strong all
  fields.
- test_wuse_b01..b03 map to B1-B3 detail (B-PH glued set,
  B-WARN strong names, B-ARGS hooks forms). B04-B34 remainder
  (PASS rows narrowed to the tested subset; remainder rows
  below, each with its covering function):
  Gate2 re-walk (7887226185) B remainder mapping, per item:
  B04 -> test_m18_stored_strings_three_way
  B05 -> test_wuse_b02_warnings_strong_names_all_forms
  B06 -> test_m09_source_boundaries
  B07 -> test_m19_closed_set_union_2098
  B08 -> test_wuse_l04_window_token_branches_pct_rounds
  B09 -> test_wuse_l05_numeric_each_case
  B10 -> test_wuse_l06_bool_k2_order_k3_m1
  B11 -> test_m05_three_token_window_discriminating
  B12 -> test_wuse_b01_placeholder_glued_contexts_separators
  B13 -> test_wuse_b03_hooks_forms_beyond_redacted
  B14 -> test_wuse_l08_url_per_field_port_pass_side
  B15 -> test_wuse_l09_caps_each_field
  B16 -> test_wuse_l09_caps_each_field
  B17 -> test_wuse_l09_caps_each_field
  B18 -> test_wuse_l09_caps_each_field
  B19 -> test_wuse_a14_auth_enum_api_key_none
  B20 -> test_m20_param_name_illegal
  B21 -> test_missing30_default_prompt_caps
  B22 -> test_wuse_l09_caps_each_field
  B23 -> test_m21_env_50_passes
  B24 -> test_wuse_l13_decode_rounds_linear_baseline_path
  B25 -> test_missing32_args_caps_and_control_chars
  B26 -> test_wuse_l02_env_hooks_camel_query_prose_fields
  B27 -> test_m22_segment_and_asset_paths
  B28 -> test_m23_strong_validation_negatives
  B29 -> test_m24_near_synonym_limitation
  B30 -> test_m25_b2_family_three_positions
  B31 -> test_m26_b4_family_three_positions
  B32 -> test_m27_qualifier_compound_tiers
  B33 -> test_wuse_a06_fixed_point_matrix_cases
  B34 -> test_wuse_a05_performance_adversarial_cases
  The boundary table below is not B remainder evidence.
- test_wuse_l01..l15 map 1:1 to漏行 L1-L15 families.
- G1-G5 (M-GATE4 explanation, also docs/plugins.md):
  G1 five steps raw(format+strip+warnings at raw layer,
  raw string never persisted) -> per-field format ->
  whitelist normalization -> structural rescan -> sha over
  normalized only; _view re-checks stored columns/manifest
  and is not a sixth write step.
  G2 B-PH: _PLACEHOLDER_TOKEN is extraction-layer whole-form
  capture; _is_placeholder is the value grammar judge and
  strong-form inner content is judged before any placeholder
  exemption (P1), open/close alternatives are bound (P2);
  both raw layer and rescan judge bindings, glued forms
  fall back to generic capture in both.
  G3 B-ARGS: user/pass/header are special-judged flags,
  args and hooks share _scan_args (hooks via shlex), bare
  assignment element pairs with the next element unless it
  is a flag, pairing names go through fold+percent-decode
  (P3/P10), header-name elements judge strong-form (P14).
  G4 B-WARN: warnings never persist and never enter sha;
  strong-form names count-only before ordinary echo.
  B-CMD: command rescan keeps identifier strong-form
  residual check after the UNC format gate.
  G5 diff scope (gate2 head): plugins.py extraction/binding/
  args/header/url-port/lifecycle strictness, router raw-body
  entry, entry-gate + gate2 tests, docs; no new word table,
  closed set stays 2098.
- C corrections: query untested list completed in L3
  (code/signature/sess/sessid/pass/awsaccesskeyid added);
  K2 stems stateless/cookie already covered
  (test_missing17_19 + L6); bracket <token> already covered
  (test_missing20_23 + A11).
Rejection sources: (i) format, (ii) exact-label,
(iii) strong-form; every refusal carries [source=...] and
never echoes the rejected value or key.
"""
import ast
import base64
import codecs
import copy
import json
import pathlib
import re
import statistics
import time

import pytest
from fastapi.testclient import TestClient

from app import config, registry
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.main import app
from app.plugins import (PluginError, _numeric_reject, _pct_decode,
                         _view, _word_like, install, list_plugins,
                         set_enabled, uninstall, update_check,
                         validate_manifest)

BASE = {"name": "demo-plugin", "version": "1.0.0",
        "description": "Demo", "author": {"name": "zixwei"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo-remote": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"}}
STRONG = "sk-" + "a" * 39


def ok(mut=None, manifest=None):
    m = copy.deepcopy(BASE if manifest is None else manifest)
    if mut:
        mut(m)
    return validate_manifest(m)


def bad(mut=None, manifest=None, source=None):
    m = copy.deepcopy(BASE if manifest is None else manifest)
    if mut:
        mut(m)
    with pytest.raises(PluginError) as caught:
        validate_manifest(m)
    assert caught.value.status == 400
    if source is not None:
        assert caught.value.source == source, caught.value.message
        assert f"[source={source}]" in caught.value.message
    return caught.value


def field(key, value):
    return lambda m: m.update({key: value})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a"})))
    registry.register_agent("tenant-a", "agent-a", "A", "http://a", [])
    registry.approve_agent("tenant-a", "agent-a")


# --- rows 1-9 -------------------------------------------------

def test_missing01_rejection_source_marking():
    # (i) format, (ii) exact-label, (iii) strong-form are
    # distinguishable on the exception and in the message,
    # with no echo of the rejected value or original key.
    cases = [
        (field("name", "Bad Name"), "format"),
        (field("api_key", "weakvalue"), "exact-label"),
        (field("description", STRONG), "strong-form"),
        (field("homepage", "https://example.test/x?api_key=banana"),
         "exact-label"),
        (field("homepage", "https://user:pass@example.test/"),
         "strong-form"),
        (field("homepage", "javascript:alert(1)"), "format"),
        (lambda m: m.update(mcpServers={"x": {
            "command": "npx", "args": ["--api-key", "banana"]}}),
         "exact-label"),
        (lambda m: m.update(mcpServers={"x": {
            "command": "npx",
            "args": ["-H", "Authorization: Bearer leakvalue123"]}}),
         "strong-form"),
    ]
    for mut, source in cases:
        err = bad(mut, source=source)
        for secret in ("weakvalue", "banana", "leakvalue123", STRONG):
            assert secret not in err.message
    err = bad(field("api_key", "weakvalue"), source="exact-label")
    assert "api_key" not in err.message


def test_missing02_pipeline_order_pinned():
    # Raw layer before format: exact key + bad slug -> (ii).
    bad(lambda m: m.update(name="Bad Name", api_key="leak"),
        source="exact-label")
    # Format before rescan: bad slug + prose binding (only the
    # rescan judges prose) -> (i), not (ii).
    bad(lambda m: m.update(name="Bad Name",
                           description="password: abc123def456"),
        source="format")
    # Normalization strips unknown fields; sha is over the
    # normalized manifest only (unknown field changes nothing).
    r1 = ok()
    r2 = ok(field("futureField", {"note": "hi"}))
    assert "futureField" not in r2["manifest"]
    assert r1["sha256"] == r2["sha256"]
    # Rescan after normalization still judges kept prose.
    bad(field("description", "password: abc123def456"),
        source="exact-label")


def test_missing03_raw_layer_size_64k():
    def sized(target):
        m = copy.deepcopy(BASE)
        m["future"] = ""
        base_len = len(json.dumps(
            m, ensure_ascii=False, sort_keys=True).encode())
        m["future"] = "a" * (target - base_len)
        return m
    ok(manifest=sized(64 * 1024))
    bad(manifest=sized(64 * 1024 + 1), source="format")
    # Raw-text entry: same cap on the source bytes.
    text = json.dumps(sized(64 * 1024 + 1))
    with pytest.raises(PluginError) as caught:
        validate_manifest(text)
    assert caught.value.source == "format"


def test_missing04_raw_layer_string_keys():
    bad(lambda m: m.update(future={1: "x"}), source="format")
    bad(lambda m: m.update({1: "x"}), source="format")
    bad(lambda m: m.update(future=[{2: "x"}]), source="format")
    ok(field("future", {"nested": {"note": "hi"}}))


def test_missing05_query_extra_label_set():
    # Query-only closed set, each form bound to a literal
    # rejects (ii); a placeholder passes.
    for name in ("sig", "x-amz-signature", "x-goog-signature",
                 "x-amz-security-token", "x-amz-credential",
                 "x-goog-credential", "cfid", "cftoken", "key",
                 "code", "x-goog-iam-user-token"):
        bad(field("homepage",
                  f"https://example.test/x?{name}=leakvalue"),
            source="exact-label")
        ok(field("homepage",
                 f"https://example.test/x?{name}=${{VALUE}}"))


def test_missing06_bare_key_code_cert_mfa_not_in_main_set():
    # Bare key/code/cert/mfa are not main-set labels: bound to
    # a weak value outside query context they pass (stripped).
    for name in ("key", "code", "cert", "mfa"):
        r = ok(field(name, "weakvalue"))
        assert name not in r["manifest"]
    # ...but a strong-form value under them still rejects (iii).
    bad(field("key", STRONG), source="strong-form")


def test_missing07_unicode_fold_skeleton():
    # Cyrillic homoglyph, zero-width, fullwidth, combining
    # mark and soft hyphen spellings of api_key all fold to
    # the exact label.
    for key in ("аpi_key", "api​_key", "ａｐｉ_key",
                "apí_key", "api­_key"):
        bad(field(key, "weakvalue"), source="exact-label")


def test_missing08_prose_three_token_window():
    # 3-token phrase (secret access key) hits at width 3,
    # with is / colon / attached colon; ordinary 3-token
    # prose with a token-shaped value does not.
    for text in ("aws secret access key is abc123def456",
                 "secret access key: abc123def456",
                 "secret access key:abc123def456",
                 "api secret key is abc123def456"):
        bad(field("description", text), source="exact-label")
    ok(field("description", "the release notes mention abc123def456"))
    ok(field("description", "secret access key is required"))


def test_missing09_prose_token_shape_boundaries():
    # Token shape: len>=16 always; len 6-15 needs digit /
    # mixed case / separator; len<=5 never.
    table = [("abc12", True), ("abcde", True), ("abc123", False),
             ("abcdef", True), ("abcde1", False),
             ("ABCdef", False), ("ab-cde", False),
             ("abcdefghijklmno", True),      # 15 plain
             ("abcdefghijklmnop", False),    # 16 plain
             ("abc123def456", False)]
    for value, passes in table:
        mut = field("description", f"password: {value}")
        if passes:
            ok(mut)
        else:
            bad(mut, source="exact-label")


# --- rows 10-19: numeric / session ----------------------------

def test_missing10_14_numeric_raw_and_value_paths():
    # K1b raw counting includes the exponent part; source
    # token path and float path per design v2.3.
    raw_cases = [  # (source token, passes)
        ("123.0", False), ("12.30", False), ("1.230", False),
        ("1e-999", False), ("1e1000000", False),
        ("9e1000000", False), ("123", True), ("12.3", True),
        ("1.23", True), ("0.5", True), ("999", True),
        ("1.2e3", False), ("1234e-3", False),
        ("0.001234", False), ("10000", False), ("1200", False),
        ("-1234", False), ("0", True), ("0.0", True),
    ]
    for token, passes in raw_cases:
        text = ('{"name":"demo-plugin","version":"1.0.0",'
                f'"password":{token}}}')
        if passes:
            validate_manifest(text)
        else:
            with pytest.raises(PluginError) as caught:
                validate_manifest(text)
            assert caught.value.source == "exact-label", token
    # Nested containers keep the source token too.
    with pytest.raises(PluginError):
        validate_manifest('{"name":"demo-plugin","version":"1.0.0",'
                          '"token":[12.30]}')
    with pytest.raises(PluginError):
        validate_manifest('{"name":"demo-plugin","version":"1.0.0",'
                          '"credentials":{"x":1e-999}}')
    # Float-only path: 123.0 rejects (str raw count 4);
    # 12.30/1.230 as floats pass (known limitation, L4).
    bad(field("password", 123.0), source="exact-label")
    ok(field("password", 12.30))
    ok(field("password", 1.230))
    ok(field("password", 0.0))  # 1e-999 already lost as float
    # K1a: big exponent / huge int reject, never 500.
    assert _numeric_reject(10 ** 5000) is True
    assert _numeric_reject(123) is False
    assert _numeric_reject(float("inf")) is True
    assert _numeric_reject(float("nan")) is True
    bad(field("password", 10 ** 100), source="exact-label")
    with pytest.raises(PluginError) as caught:
        validate_manifest('{"name":"demo-plugin","version":"1.0.0",'
                          '"password":1' + "0" * 5000 + "}")
    assert caught.value.source == "exact-label"
    # Raw entry shape errors are format, not 500.
    for text in ("{nope", "[1,2]", '"x"', "123"):
        with pytest.raises(PluginError) as caught:
            validate_manifest(text)
        assert caught.value.source == "format"
    validate_manifest(b'{"name":"demo-plugin","version":"1.0.0"}')


def test_missing15_session_bare_non_query_not_exact():
    # Bare session outside query is not an exact label; weak
    # and token-shaped values pass stripped, strong rejects.
    ok(field("session", "weakvalue"))
    ok(field("session", "abc123def456"))
    bad(field("session", STRONG), source="strong-form")
    # Query session is judged by the session tier: mode words
    # and weak values pass, token-shaped rejects.
    ok(field("homepage", "https://example.test/x?session=cookie"))
    bad(field("homepage",
              "https://example.test/x?session=abc123def456"),
        source="exact-label")


def test_missing16_auth_session_containers():
    # Container values pass as containers; inner keys judge.
    ok(field("auth", {"mode": "oauth"}))
    ok(field("auth", ["oauth"]))
    ok(field("session", {"mode": "cookie"}))
    bad(field("auth", {"api_key": "leak"}), source="exact-label")
    bad(field("session", {"token": "leak"}), source="exact-label")
    bad(field("auth", [{"api_key": "leak"}]), source="exact-label")


def test_missing17_19_session_stems_case_and_token_original():
    stems = ("persistent", "cookie-based",
             "persistent-cookie-mode", "stateless", "stateful",
             "cookie", "token", "none", "session")
    for stem in stems:
        ok(field("authsession", stem))
        ok(field("authsession", f"{stem}-v2"))
        # K2a: lowercase normalization incl. uppercase V.
        ok(field("authsession", stem.upper()))
        ok(field("authsession", f"{stem.title()}-V2"))
    ok(field("authsession", "Session-V2"))
    ok(field("authsession", "COOKIE-V3"))
    # Near-miss prefix forms reject before the token tier.
    for value in ("session-v2x", "cookie-basedx", "persistentx",
                  "tokenize", "nonexistent"):
        bad(field("authsession", value), source="exact-label")
    # K2a (iii): token shape judges the original text, so
    # all-upper ABCDEF (no mixed case) passes the tier while
    # mixed-case Abcdef rejects; lowercasing first would
    # invert neither, it would hide the mixed case.
    ok(field("authsession", "ABCDEF"))
    ok(field("authsession", "abcdef"))
    bad(field("authsession", "Abcdef"), source="exact-label")
    bad(field("authsession", "ABC123"), source="exact-label")


# --- rows 20-33: placeholders / args / hooks / caps -----------

def test_missing20_23_placeholder_forms():
    for value in ("ref:API_KEY", "vault:API_KEY",
                  "file:secrets/key.txt", "file:./secrets/key",
                  "env:API_KEY", "${API_KEY}", "$API_KEY",
                  "{{API_KEY}}"):
        ok(field("api_key", value))
    for value in ("file:../etc/passwd", "file:/etc/passwd",
                  "ref:", "vault:API-KEY", "env:api_key",
                  "${api_key}", "$api_key"):
        bad(field("api_key", value), source="exact-label")
    # Bracket closed set, every word.
    for word in ("redacted", "placeholder", "example", "token",
                 "api-key", "secret", "your-key", "API_KEY"):
        ok(field("api_key", f"<{word}>"))
    bad(field("api_key", "<banana>"), source="exact-label")
    # Placeholder word closed set, every word.
    for word in ("redacted", "example", "placeholder",
                 "changeme", "none", "null", "oauth", "api_key",
                 "apikey", "your-api-key", "YOUR-API-KEY",
                 "YOUR_API_KEY"):
        ok(field("api_key", word))
    # Repeat forms x{3,} / *{3,} / .{3,}; shorter rejects.
    for value in ("xxx", "xxxx", "***", "...."):
        ok(field("api_key", value))
    for value in ("xx", "**", "..", "your-", "YOUR_"):
        bad(field("api_key", value), source="exact-label")


def test_missing24_placeholder_does_not_exempt_strong():
    bad(field("description", "api_key=${API_KEY} " + STRONG),
        source="strong-form")
    # Exact-label binding is judged at the raw layer before
    # the strong-form value scan, so this refusal is (ii);
    # under a non-exact name the same value is (iii).
    bad(field("api_key", STRONG), source="exact-label")
    bad(field("future", STRONG), source="strong-form")
    bad(field("api_key", "${API_KEY}" + "x" * 30),
        source="exact-label")


def _args_case(args):
    return lambda m: m.update(mcpServers={
        "x": {"command": "npx", "args": args}})


def test_missing25_26_args_concat_and_jwt_split():
    # Adjacent joins (no separator and space) rescan strong.
    bad(_args_case(["sk-", "a" * 39]), source="strong-form")
    bad(_args_case(["Authorization:", "Bearer", "leakvalue123"]),
        source="strong-form")
    ok(_args_case(["--verbose", "banana"]))
    jwt = "eyJ" + "a" * 10 + ".eyJ" + "b" * 10 + "." + "c" * 10
    bad(_args_case([jwt]), source="strong-form")
    parts = jwt.split(".")
    bad(_args_case([parts[0] + ".", parts[1] + ".", parts[2]]),
        source="strong-form")
    bad(_args_case(parts), source="strong-form")
    bad(_args_case([parts[0] + "." + parts[1] + ".", parts[2]]),
        source="strong-form")


def test_missing27_hooks_variable_indirection_limitation():
    # Limitation pin: shell variable indirection is not
    # dataflow-tracked; a weak indirect value passes. The
    # direct literal and a strong-form value still reject.
    ok(field("hooks", {"Stop": [
        {"command": "X=weakvalue; run --api-key $X"}]}))
    ok(field("hooks", {"Stop": [
        {"command": "export K=weakvalue && run $K"}]}))
    bad(field("hooks", {"Stop": [
        {"command": "run --api-key weakvalue"}]}),
        source="exact-label")
    bad(field("hooks", {"Stop": [
        {"command": f"X={STRONG}; run $X"}]}),
        source="strong-form")


def test_missing28_source_type_and_length():
    from app.plugins import _source_checked
    for value in (123, None, ["x"], "x" * 201,
                  "https://example.test/" + "a" * 190):
        with pytest.raises(PluginError) as caught:
            _source_checked(value)
        assert caught.value.source == "format"
    assert _source_checked("") == ""
    assert _source_checked("demo-plugin") == "demo-plugin"
    assert _source_checked("https://example.test/x")
    # Exact-label query inside source rejects as (ii).
    with pytest.raises(PluginError) as caught:
        _source_checked("https://example.test/x?api_key=banana")
    assert caught.value.source == "exact-label"
    assert "banana" not in caught.value.message


def test_missing29_mcp_exactly_one_command_or_url():
    bad(field("mcpServers", {"x": {"env": ["A"]}}), source="format")
    bad(field("mcpServers", {"x": {
        "command": "npx", "url": "https://example.test/mcp"}}),
        source="format")
    ok(field("mcpServers", {"x": {"command": "npx"}}))
    ok(field("mcpServers", {"x": {"url": "https://example.test/mcp"}}))


def test_missing30_default_prompt_caps():
    def dp(value):
        return lambda m: m["interface"].update(defaultPrompt=value)
    ok(dp("hello"))
    ok(dp(["a"] * 10))
    ok(dp([]))
    bad(dp([""]), source="format")
    bad(dp(["a"] * 11), source="format")
    bad(dp(["x" * 501]), source="format")
    bad(dp("x" * 501), source="format")
    bad(dp(123), source="format")


def test_missing31_url_caps_and_charset_per_field():
    long_url = "https://example.test/" + "a" * 480  # 501 chars
    setters = [
        lambda m, u: m.update(homepage=u),
        lambda m, u: m.update(repository=u),
        lambda m, u: m["interface"].update(websiteURL=u),
        lambda m, u: m["interface"].update(privacyPolicyURL=u),
        lambda m, u: m["interface"].update(termsOfServiceURL=u),
        lambda m, u: m.update(mcpServers={"x": {"url": u}}),
    ]
    for setter in setters:
        bad(lambda m, s=setter: s(m, long_url), source="format")
        bad(lambda m, s=setter: s(
            m, "https://example.test/a b"), source="format")
        bad(lambda m, s=setter: s(
            m, "https://example.test\\a"), source="format")
        bad(lambda m, s=setter: s(
            m, "https://example.test/\x01"), source="format")
    # author.url cap is 300.
    bad(lambda m: m["author"].update(
        url="https://example.test/" + "a" * 285), source="format")
    ok(lambda m: m["author"].update(url="https://example.test/x"))
    bad(field("homepage", "https://example.test:0/x"),
        source="format")
    bad(field("homepage", "https://example.test:65536/x"),
        source="format")
    ok(field("homepage", "https://example.test:443/x"))


def test_missing32_args_caps_and_control_chars():
    bad(_args_case(["a" * 301]), source="format")
    bad(_args_case(["--x"] * 101), source="format")
    bad(_args_case(["a\x01b"]), source="format")
    bad(_args_case(["a\nb"]), source="format")
    bad(_args_case(["a\tb"]), source="format")
    bad(_args_case([123]), source="format")
    ok(_args_case(["a" * 300]))
    ok(_args_case(["--x"] * 100))


def test_missing33_prose_caps_and_charset_per_field():
    setters = [  # (setter, cap)
        (lambda m, v: m.update(description=v), 500),
        (lambda m, v: m["author"].update(name=v), 300),
        (lambda m, v: m["interface"].update(displayName=v), 500),
        (lambda m, v: m["interface"].update(shortDescription=v), 500),
        (lambda m, v: m["interface"].update(longDescription=v), 500),
        (lambda m, v: m["interface"].update(developerName=v), 500),
        (lambda m, v: m["interface"].update(category=v), 64),
    ]
    for setter, cap in setters:
        ok(lambda m, s=setter, c=cap: s(m, "x" * c))
        bad(lambda m, s=setter, c=cap: s(m, "x" * (c + 1)),
            source="format")
        bad(lambda m, s=setter: s(m, "a\x01b"), source="format")
        ok(lambda m, s=setter: s(m, "a\nb\tc"))


# --- rows 34-38: strong forms / server name / 404 / view ------

def test_missing34_sshpass_strong_form():
    bad(field("description", "sshpass -p leakpass ssh host"),
        source="strong-form")
    bad(field("hooks", {"Stop": [
        {"command": "sshpass -p leakpass ssh host"}]}),
        source="strong-form")
    ok(field("description", "sshpass -p ${PASS} ssh host"))


def test_missing35_decoded_strong_variants():
    variants = [
        STRONG.replace("-", "%2D"),                    # percent
        STRONG.replace("-", "%252D"),                  # double pct
        base64.b64encode(STRONG.encode()).decode(),    # base64
        STRONG.encode().hex(),                         # hex
        "sk\\u002d" + "a" * 39,                        # \u escape
        "\\u0073k-" + "a" * 39,
        codecs.encode(STRONG, "rot_13"),               # rot13
    ]
    for value in variants:
        bad(field("description", "note " + value),
            source="strong-form")


def test_missing36_server_name_layer_exemption():
    # Server names judge slug + strong form only, not exact
    # labels: exact-label-shaped slug names pass.
    for name in ("api-key", "token", "password", "secret"):
        ok(field("mcpServers",
                 {name: {"url": "https://example.test/mcp"}}))
    bad(field("mcpServers",
              {STRONG: {"url": "https://example.test/mcp"}}),
        source="strong-form")
    bad(field("mcpServers",
              {"Bad Name": {"url": "https://example.test/mcp"}}),
        source="format")


def test_missing37_404_never_echoes_plugin_id(env):
    secret_id = "sk-" + "b" * 39
    for call in (lambda: set_enabled("tenant-a", secret_id, True),
                 lambda: uninstall("tenant-a", secret_id),
                 lambda: update_check("tenant-a", secret_id, "1.0.0")):
        with pytest.raises(PluginError) as caught:
            call()
        assert caught.value.status == 404
        assert secret_id not in caught.value.message
        assert caught.value.source is None


def _good_row():
    return {"tenant_id": "t", "plugin_id": "demo-plugin",
            "name": "demo-plugin", "version": "1.0.0",
            "manifest_json": json.dumps(BASE),
            "manifest_sha256": "a" * 64, "enabled": 0,
            "risk": "low", "risk_acknowledged": 0,
            "risk_ack_version": "", "risk_ack_sha256": "",
            "source": "", "installed_at": "2026-12-20T00:00:00+00:00",
            "updated_at": "2026-12-20T00:00:00+00:00"}


def test_missing38_view_all_columns_rechecked():
    assert "manifest_corrupt" not in _view(_good_row())
    cases = [("plugin_id", "Bad Id!"), ("plugin_id", "x" * 65),
             ("name", "Bad Name"), ("version", "1.0"),
             ("manifest_sha256", "zz"),
             ("manifest_sha256", "A" * 64),
             ("risk_ack_sha256", "zz"),
             ("risk_ack_version", "not-semver"),
             ("installed_at", "yesterday"),
             ("updated_at", "2026-13-99T99:99:99+00:00"),
             ("source", "https://user:pass@example.test/")]
    for col, value in cases:
        row = _good_row()
        row[col] = value
        view = _view(row)
        assert view[col] == "", (col, value)
        assert view["manifest_corrupt"] is True
        if len(value) > 8:  # distinctive values never echo
            assert value not in json.dumps(view)
    row = _good_row()
    row["risk"] = "medium"
    view = _view(row)
    assert view["risk"] == "high" and view["manifest_corrupt"]
    # Poisoned stored manifest: exact label with a raw-token
    # numeric (1e-999) degrades, never echoes.
    row = _good_row()
    row["manifest_json"] = (
        '{"name":"demo-plugin","version":"1.0.0","password":1e-999}')
    view = _view(row)
    assert view["manifest"] == {} and view["manifest_corrupt"]


# --- rows 39-50: retention/deletion/decode bounds/perf/doc ----

_ALLOWED_TABLES = {
    # format field sets
    "_KNOWN_FIELDS", "_HOOK_EVENTS", "_AUTH_TYPES",
    "_AUTHOR_FIELDS", "_INTERFACE_TEXT",
    # design s5 exemption constants: skeleton fold table,
    # exact/query label closed sets, placeholder closed sets,
    # auth/session/bool closed sets, entropy word-form
    # structure (onsets/codas/n-gram floors).
    "_CONFUSABLES", "_ZERO_WIDTH", "_EXACT_LABELS",
    "_QUERY_LABELS", "_PLACEHOLDER_WORDS", "_BRACKET_WORDS",
    "_AUTH_SCHEMES", "_SESSION_STEMS", "_BOOL_WORDS",
    "_ONSETS", "_CODAS", "_COMMON_BIGRAMS", "_COMMON_TRIGRAMS",
}


def _module_tables():
    root = pathlib.Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "app/plugins.py").read_text())
    names = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        value = node.value
        is_table = isinstance(value, (ast.Set, ast.Tuple)) or (
            isinstance(value, ast.Call)
            and getattr(value.func, "id", "") in (
                "frozenset", "set", "dict"))
        # _CONFUSABLES/_ZERO_WIDTH are maketrans/fromkeys calls
        if isinstance(value, ast.Call) and getattr(
                value.func, "attr", "") in ("maketrans", "fromkeys"):
            is_table = True
        if is_table:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def test_missing39_retention_list_each_item():
    # Every retained table is present and behaves: skeleton
    # fold, exact set, placeholder set, entropy structure.
    assert _ALLOWED_TABLES <= _module_tables()
    bad(field("аpi_key", "weakvalue"), source="exact-label")
    bad(field("api_key", "weakvalue"), source="exact-label")
    ok(field("api_key", "${API_KEY}"))
    ok(field("description", "synchronizePluginRegistryEntries2026"))
    bad(field("description", "xQ9fK2mZ8pL4wR7tY3nB6vC1"),
        source="strong-form")


def test_missing40_49_deletion_grep_full_coverage():
    # Full deletion list, grepped over plugins.py + tests +
    # router entry + docs; deleted files stay absent. Banned
    # names are built by concatenation so this file does not
    # match itself.
    root = pathlib.Path(__file__).resolve().parents[2]
    banned = ["subject" + "_snapshot",
              "_key_is_" + "credential_name",
              "_NAME" + "_VOCAB",
              "_DESCRIPTIVE" + "_COMPOUND_HEADS",
              "_fixed_point" + "_candidates",
              "gen_subject" + "_snapshot",
              "count_variant" + "_families"]
    targets = [root / "fleet-kit/app/plugins.py",
               root / "fleet-kit/app/routers/plugins.py",
               root / "docs/plugins.md"]
    targets += sorted((root / "fleet-kit/tests").glob("*.py"))
    for path in targets:
        text = path.read_text()
        for symbol in banned:
            assert symbol not in text, (path, symbol)
    for gone in ("fleet-kit/app/" + "subject" + "_snapshot.py",
                 "fleet-kit/scripts/gen_subject" + "_snapshot.py",
                 "fleet-kit/scripts/count_variant" + "_families.py"):
        assert not (root / gone).exists(), gone


def test_missing41_word_like_ngram_floor_only():
    # _word_like keeps only the structure/n-gram floor: a
    # word-shaped identifier passes, a random string of the
    # same length does not; no dictionary shortcut.
    assert _word_like("synchronizePluginRegistryEntries2026")
    assert _word_like("background_update_scheduler_2026")
    assert not _word_like("xQ9fK2mZ8pL4wR7tY3nB6vC1")
    assert not _word_like("xq9fk2mz8pl4wr7ty3nb6vc1")


def test_missing42_no_new_word_tables_outside_exemption():
    # Any module-level string table outside the exemption
    # list is a design violation.
    extra = _module_tables() - _ALLOWED_TABLES - {"_PREFIX_PATTERNS"}
    assert extra == set(), extra


def _pct_encode(text, rounds):
    for _ in range(rounds):
        text = text.replace("%", "%25").replace("-", "%2D")
    return text


def test_missing43_percent_decode_at_most_8_rounds():
    ok(field("description", "note " + _pct_encode("hello-world", 8)))
    bad(field("description", "note " + _pct_encode("hello-world", 9)),
        source="strong-form")
    for rounds in range(1, 9):
        bad(field("description", "note " + _pct_encode(STRONG, rounds)),
            source="strong-form")


def test_missing44_cumulative_decode_byte_bound_constructive():
    # Constructive: percent-decoding never expands a round
    # (%XX 3 bytes -> at most 3 bytes out, replacement char),
    # so each of <=8 rounds spends <= len(input) and the
    # cumulative spend is <= 8*len < 8*len+1024 budget. The
    # byte bound is unreachable by construction; the round
    # bound (row 43) is the operative cap. Maximal inputs
    # therefore decode or refuse by rounds, never by bytes.
    for text in ("%41" * 500, "%C3%A9" * 200, "%FF" * 200,
                 _pct_encode("hello-world", 8)):
        decoded = _pct_decode(text)
        assert len(decoded.encode()) <= len(text.encode())
    with pytest.raises(PluginError):
        _pct_decode(_pct_encode("hello-world", 9))


def test_missing45_decode_nesting_at_most_3():
    # base64/hex/escape nesting: strong form at depth 1-3
    # rejects (design decode bound is 3 layers). Past the
    # bound a hex blob is an opaque documented limit
    # (gate3 Q6, pinned strict-xfail in
    # test_plugins_split_gate3.py), not a rejection;
    # harmless short blobs pass.
    cur = STRONG
    for _ in range(3):
        cur = base64.b64encode(cur.encode()).decode()
        bad(field("future", cur), source="strong-form")
    cur = STRONG
    for _ in range(3):
        cur = cur.encode().hex()
        bad(field("future", cur), source="strong-form")
    bad(field("description", "note \\\\u0073k-" + "a" * 39),
        source="strong-form")
    ok(field("future", base64.b64encode(b"hello world").decode()))


def test_missing46_47_candidate_caps_refuse_not_truncate():
    # >64 decoded candidates refuses even when every blob is
    # harmless: over-cap is a refusal, not silent truncation.
    blobs = [base64.b64encode(
        f"hello world number {i} padding".encode()).decode()
        for i in range(65)]
    bad(field("future", " ".join(blobs)), source="strong-form")
    short = [base64.b64encode(f"hi {i}".encode()).decode()
             for i in range(4)]
    ok(field("future", " ".join(short)))
    # Total decoded-byte cap is constructive like row 44:
    # candidates are substrings of the input and each decodes
    # to <= its own length, so with the 64-count cap the sum
    # stays under 8*len+1024 for any input that reaches it;
    # the count cap is operative and asserted above.


def test_missing48_performance_smoke_median():
    # Smoke only: parent-head same-machine comparison is not
    # available in this checkout (no .git); current-head
    # medians over >=15 runs for the three worst shapes are
    # reported with the change. Bound here is generous.
    shapes = []
    m = copy.deepcopy(BASE)
    m["description"] = "word " * 100
    shapes.append(m)
    m = copy.deepcopy(BASE)
    m["mcpServers"] = {"x": {"command": "npx",
                             "args": ["--flag=value"] * 100}}
    shapes.append(m)
    m = copy.deepcopy(BASE)
    m["future"] = {"blob": "a" * 60000}
    shapes.append(m)
    for shape in shapes:
        times = []
        for _ in range(15):
            start = time.perf_counter()
            try:
                validate_manifest(copy.deepcopy(shape))
            except PluginError:
                pass
            times.append(time.perf_counter() - start)
        assert statistics.median(times) < 5.0


def test_missing50_documentation_row():
    # Documentation-only row: docs/plugins.md states the
    # three rejection sources, source marking, raw numeric
    # token judging and the known limitations.
    root = pathlib.Path(__file__).resolve().parents[2]
    doc = (root / "docs/plugins.md").read_text()
    for needle in ("(i)", "(ii)", "(iii)", "[source=",
                   "12.30", "1e-999"):
        assert needle in doc, needle


# --- extra boundary families (not wuse A rows) --------------

def test_extra01_label_normalization_forms():
    for key in ("api%5fkey", "api.key", "API-KEY", "apiKey",
                "a p i key", "api__key", "_api_key_", "x-api-key",
                "api%255fkey"):
        bad(field(key, "weakvalue"), source="exact-label")
    ok(field("api_key", "${API_KEY}"))


def test_extra02_auth_tiers():
    ok(field("homepage", "https://example.test/x?auth=login"))
    ok(field("homepage", "https://example.test/x?auth=oauth"))
    ok(field("homepage", "https://example.test/x?auth=${A}"))
    bad(field("homepage",
              "https://example.test/x?auth=abc123def456"),
        source="exact-label")
    ok(field("description", "auth: required"))
    bad(field("description", "auth: abc123def456"),
        source="exact-label")
    ok(field("apiauth", "bearer"))
    ok(field("apiauth", "Bearer ${TOKEN}"))
    bad(field("apiauth", "Bearer weakvalue"), source="exact-label")
    bad(field("auth", "weakvalue"), source="exact-label")
    ok(field("auth", "oauth"))


def test_extra03_placeholder_glued_and_invalid():
    bad(field("description", "api_key=${API_KEY}leakvalue123"),
        source="exact-label")
    ok(field("description", 'api_key="${API_KEY}"'))
    for value in ("<banana>", "your-", "YOUR_", "${api_key}"):
        bad(field("api_key", value), source="exact-label")


def test_extra04_args_flag_forms():
    for args in (["-api-key", "banana"], ["--api_key=banana"],
                 ["--api.key", "banana"], ["--user=user:banana"],
                 ["api_key=banana"], ["api_key:banana"],
                 ["--pass", "banana"]):
        bad(_args_case(args), source="exact-label")
    for args in (["-u", "user:${P}"], ["--pass=${P}"],
                 ["--verbose", "banana"],
                 ["--api-key", "${API_KEY}"]):
        ok(_args_case(args))


def test_extra05_hooks_shell_forms():
    for cmd in ("run --api-key banana", "API_KEY=banana run",
                "echo password: abc123def456",
                "run -u user:banana"):
        bad(field("hooks", {"Stop": [{"command": cmd}]}),
            source="exact-label")
    for cmd in ("echo hello world", "run --api-key ${API_KEY}"):
        ok(field("hooks", {"Stop": [{"command": cmd}]}))


def test_extra06_url_pair_forms():
    for url in ("https://example.test/x#token=banana",
                "https://example.test/x;token=banana",
                "https://example.test/password/abc123def456"):
        bad(field("homepage", url), source="exact-label")
    for url in ("https://example.test/token/required",
                "https://example.test/x?ref=banana",
                "http://example.test/x",
                "https://example.test/x?next=/home"):
        ok(field("homepage", url))
    bad(field("homepage", "ftp://example.test/x"), source="format")
    bad(field("homepage", "example.test/x"), source="format")


def test_extra07_format_boundaries_extra():
    ok(lambda m: m["author"].update(email="a" * 64 + "@b.co"))
    bad(lambda m: m["author"].update(email="a" * 65 + "@b.co"),
        source="format")
    ok(field("license", "GPL-2.0-only WITH Classpath-exception-2.0"))
    bad(field("license", "MIT and Apache-2.0"), source="format")
    bad(field("version", "1.0.0-" + "a" * 59), source="format")
    ok(field("keywords", [f"k{i}" for i in range(50)]))


def test_extra08_command_forms():
    for cmd in ("npx", "/usr/bin/npx", "C:\\tools\\npx.exe"):
        ok(field("mcpServers", {"x": {"command": cmd}}))
    for cmd in ("npx -y", "a=b", "../npx", "-npx", "",
                "//server/share/npx"):
        bad(field("mcpServers", {"x": {"command": cmd}}),
            source="format")


def test_extra09_connectors_apps_caps():
    bad(field("connectors",
              [{"id": f"c{i}", "auth": "none"} for i in range(51)]),
        source="format")
    bad(field("connectors", [{"id": "a", "auth": "none"},
                             {"id": "a", "auth": "none"}]),
        source="format")
    bad(field("apps", [{"id": "Bad Id", "auth": "oauth"}]),
        source="format")
    ok(field("connectors", [{"id": "a", "auth": "api_key"}]))


def test_extra10_mcp_hooks_caps():
    bad(field("mcpServers", {f"s{i}": {"url": "https://example.test/mcp"}
                             for i in range(21)}), source="format")
    bad(field("mcpServers", {"x": {
        "command": "npx", "env": [f"E{i}" for i in range(51)]}}),
        source="format")
    bad(field("hooks", {"Stop": [{"command": "echo"}] * 21}),
        source="format")
    bad(field("hooks", {"Stop": []}), source="format")
    bad(field("hooks", {"Nope": [{"command": "echo"}]}),
        source="format")


def test_extra11_skills_caps_and_paths():
    bad(field("skills", ["skills/demo"] * 101), source="format")
    for path in ("../etc/passwd", "/abs/path", "a\\b", "a//b",
                 "%2e%2e/etc"):
        bad(field("skills", [path]), source="format")
    ok(field("skills", ["./skills/demo", "a/b-c_d.txt"]))


def test_extra12_warnings_echo_and_count():
    r = ok(field("futureField", 1))
    assert any("futureField" in w for w in r["warnings"])
    r = ok(field("weird name!", 1))
    assert any("unknown fields ignored: 1" in w
               for w in r["warnings"])
    r = ok(field(STRONG, 1))
    assert all(STRONG not in w for w in r["warnings"])


def test_extra13_fixed_point_with_stripped_fields():
    r1 = ok(field("futureField", {"note": "hi"}))
    r2 = validate_manifest(copy.deepcopy(r1["manifest"]))
    assert r1["manifest"] == r2["manifest"]
    assert r1["sha256"] == r2["sha256"]


def test_extra14_view_poisoned_manifest_variants():
    for manifest_json in ("{bad json",
                          json.dumps({**BASE, "api_key": "leak"}),
                          json.dumps({**BASE, "description": STRONG})):
        row = _good_row()
        row["manifest_json"] = manifest_json
        view = _view(row)
        assert view["manifest"] == {}
        assert view["manifest_corrupt"] is True
        assert "leak" not in json.dumps(view)


def test_extra15_router_raw_body_numeric_and_source(env):
    # End-to-end: raw JSON body keeps numeric source tokens;
    # refusal detail carries the source marker, no echo.
    headers = {"X-API-Key": "key-a",
               "Content-Type": "application/json"}
    with TestClient(app) as client:
        body = ('{"manifest":{"name":"demo-plugin",'
                '"version":"1.0.0","password":12.30}}')
        r = client.post("/plugins/install", content=body,
                        headers=headers)
        assert r.status_code == 400, r.text
        assert "[source=exact-label]" in r.text
        assert "12.30" not in r.text
        body = ('{"manifest":{"name":"demo-plugin",'
                '"version":"1.0.0","password":1e-999}}')
        r = client.post("/plugins/install", content=body,
                        headers=headers)
        assert r.status_code == 400, r.text
        r = client.post("/plugins/install", content="{nope",
                        headers=headers)
        assert r.status_code == 400, r.text
        assert "[source=format]" in r.text
        r = client.post("/plugins/install",
                        json={"manifest": BASE}, headers=headers)
        assert r.status_code == 201, r.text


# --- boundary table, 34 rows (not wuse B rows) ---------------
# (row, mutator, passes, source-if-refused)

def _b_table():
    return [
        ("B01", field("name", "a"), True, None),
        ("B02", field("name", "a" * 64), True, None),
        ("B03", field("name", "a" * 65), False, "format"),
        ("B04", field("name", "my_plugin"), True, None),
        ("B05", field("name", "a--b"), False, "format"),
        ("B06", field("version", "1.0.0-alpha.1"), True, None),
        ("B07", field("version", "01.0.0"), False, "format"),
        ("B08", field("password", 999), True, None),
        ("B09", field("password", 1000), False, "exact-label"),
        ("B10", field("password", 0.001), False, "exact-label"),
        ("B11", field("password", True), True, None),
        ("B12", field("password", None), True, None),
        ("B13", field("api_key", ""), True, None),
        ("B14", field("api_key", "x"), False, "exact-label"),
        ("B15", field("description", "password is required"),
         True, None),
        ("B16", field("description", "password is abc123def456"),
         False, "strong-form"),
        ("B17", field("homepage",
                      "https://example.test/x?auth=login"),
         True, None),
        ("B18", field("authsession", "session-v2"), True, None),
        ("B19", field("authsession", "session-v2x"), False,
         "exact-label"),
        ("B20", _args_case(["--api-key=", "banana"]), False,
         "exact-label"),
        ("B21", _args_case(["--api-key=", "${API_KEY}"]), True, None),
        ("B22", field("hooks", {"Stop": [{"command": "echo done"}]}),
         True, None),
        ("B23", field("mcpServers", {"x": {"command": "npx",
                                           "env": ["API_KEY"]}}),
         True, None),
        ("B24", field("mcpServers", {"x": {"command": "npx",
                                           "env": ["api_key"]}}),
         False, "format"),
        ("B25", field("interface", {"displayName": "Demo",
                                    "category": "tools",
                                    "brandColor": "#fff"}),
         True, None),
        ("B26", field("interface", {"displayName": "Demo",
                                    "category": "tools",
                                    "brandColor": "#ffff"}),
         False, "format"),
        ("B27", field("license", "(MIT OR Apache-2.0)"), True, None),
        ("B28", field("license", "(MIT"), False, "format"),
        ("B29", field("repository", "git@github.com:you/demo.git"),
         True, None),
        ("B30", field("repository",
                      "https://user:pass@example.test/x.git"),
         False, "strong-form"),
        ("B31", field("description", "token url is https://x.test"),
         True, None),
        ("B32", field("future", {"nested": {"api_key": "leak"}}),
         False, "exact-label"),
        ("B33", field("future", {"nested": {"note": "hi"}}),
         True, None),
        ("B34", field("description", STRONG), False, "strong-form"),
    ]


def test_boundary_table_34_rows():
    rows = _b_table()
    assert len(rows) == 34
    for row_id, mut, passes, source in rows:
        if passes:
            ok(mut)
        else:
            err = bad(mut, source=source)
            assert err.status == 400, row_id


# --- known-limitation pins, 15 rows (not wuse L rows) --------
# Each row pins a documented limitation: the value passes by
# design (not an exact label / not strong form / information
# already lost), and is stripped or format-bound.

def test_limitation_pins_15_rows():
    cases = [
        ("L1 descriptive name weak value",
         field("tenant_key", "weakvalue")),
        ("L2 plural deformation", field("passwords", "weakvalue")),
        ("L3 leet deformation", field("p4ssword", "weakvalue")),
        ("L4 float 12.30 lost tail zero", field("password", 12.30)),
        ("L5 bool bound value", field("password", True)),
        ("L6 null bound value", field("password", None)),
        ("L7 hooks variable indirection",
         field("hooks", {"Stop": [
             {"command": "X=weakvalue; run --api-key $X"}]})),
        ("L8 session query weak value",
         field("homepage", "https://example.test/x?session=weak")),
        ("L9 bare key/code outside query", field("key", "weakvalue")),
        ("L10 prose ordinary word",
         field("description", "api key is required for setup")),
        ("L11 short slug identifier", field("name", "abc")),
        ("L12 auth query slug action",
         field("homepage", "https://example.test/x?auth=login")),
        ("L13 env name is a reference",
         field("mcpServers", {"x": {"command": "npx",
                                    "env": ["DEMO_API_TOKEN"]}})),
        ("L14 server name exact-label slug",
         field("mcpServers",
               {"api-key": {"url": "https://example.test/mcp"}})),
        ("L15 numeric total under 4", field("password", 123)),
    ]
    assert len(cases) == 15
    for _label, mut in cases:
        ok(mut)
    # The same values in strong form still refuse (iii):
    # limitations cover weak values only.
    bad(field("tenant_key", STRONG), source="strong-form")
    bad(field("passwords", STRONG), source="strong-form")


# --- wuse A1-A15 (7886474417), per-row ------------------------

def test_wuse_a01_install_400_never_echoes(env):
    # A1: install 400 body echoes neither rejected value nor
    # original key, across exact/strong/format refusals.
    headers = {"X-API-Key": "key-a"}
    cases = [
        ({"manifest": {**BASE, "api_key": "weakvalue"}},
         "exact-label", ("weakvalue", "api_key")),
        ({"manifest": {**BASE, "description": STRONG}},
         "strong-form", (STRONG,)),
        ({"manifest": {**BASE, "homepage":
                       "https://example.test/x?code=banana"}},
         "exact-label", ("banana",)),
        ({"manifest": {**BASE, "name": STRONG, "version": "1.0"}},
         "strong-form", (STRONG,)),  # raw layer precedes format
        ({"manifest": {**BASE, "mcpServers": {STRONG: {
            "command": "npx", "env": ["bad name"]}}}},
         "strong-form", (STRONG,)),  # server-name residual
        ({"manifest": BASE,
          "source": "https://user:pass@example.test/"},
         "format", ("pass",)),  # source URL format gate
    ]
    with TestClient(app) as client:
        for body, source, secrets in cases:
            r = client.post("/plugins/install", json=body,
                            headers=headers)
            assert r.status_code == 400, r.text
            assert f"[source={source}]" in r.text
            for secret in secrets:
                assert secret not in r.text
        # Success warnings: strong-form field name count-only.
        r = client.post("/plugins/install", headers=headers,
                        json={"manifest": {**BASE, STRONG: 1}})
        assert r.status_code == 201, r.text
        assert STRONG not in r.text


def test_wuse_a02_percent_encoded_exact_label():
    # A2: percent-encoded exact label bound to a literal
    # rejects (ii) in every extraction context; percent path
    # traversal alone is not this row.
    for key in ("api%5fkey", "api%5Fkey", "%61pi_key",
                "api%255fkey", "api%2dkey", "password%3a"):
        err = bad(field(key, "weakvalue"), source="exact-label")
        assert key not in err.message
    for url in ("https://example.test/x?api%5fkey=banana",
                "https://example.test/x#api%5fkey=banana",
                "https://example.test/x;api%5fkey=banana"):
        bad(field("homepage", url), source="exact-label")
    # Path-segment percent label with token value: raw strong
    # scan of the decoded URL fires first; still no echo.
    err = bad(field("homepage",
                    "https://example.test/api%5fkey/abc123def456"))
    assert "abc123def456" not in err.message
    bad(field("description", "api%5fkey=banana123"),
        source="exact-label")
    bad(_args_case(["--api%2dkey", "banana"]),
        source="exact-label")
    bad(_args_case(["--api%2dkey=banana"]), source="exact-label")
    bad(field("hooks", {"Stop": [
        {"command": "run --api%2dkey banana"}]}),
        source="exact-label")
    # Percent-encoded placeholder value still passes query.
    ok(field("homepage",
             "https://example.test/x?api_key=%24%7BAPI_KEY%7D"))
    ok(_args_case(["--api%2dkey", "${API_KEY}"]))


def test_wuse_a03_uppercase_camel_label_names():
    # A3: label-name lowercase/camel normalization, not value
    # comparison: uppercase and camel spellings bind literals.
    for key in ("API_KEY", "ApiKey", "APIKey", "apiKEY",
                "Password", "PASSWORD", "ClientSecret",
                "clientSECRET", "X-API-KEY", "AccessToken"):
        bad(field(key, "weakvalue"), source="exact-label")
        ok(field(key, "${VALUE}"))
    bad(field("description", "ApiKey=banana123"),
        source="exact-label")
    bad(field("homepage", "https://example.test/x?API_KEY=banana"),
        source="exact-label")
    bad(_args_case(["--ApiKey", "banana"]), source="exact-label")
    bad(_args_case(["-H", "X-API-KEY: banana123"]),
        source="strong-form")


def test_wuse_a04_deletion_closure_rewrite_scope():
    # A4: deletion closure is more than 5 absent symbols: the
    # three rewritten judgment functions exist, their call
    # sites are rewired to exact-label/strong-form judging,
    # and no semantic-name entry point remains anywhere.
    root = pathlib.Path(__file__).resolve().parents[2]
    src = (root / "fleet-kit/app/plugins.py").read_text()
    tree = ast.parse(src)
    funcs = {n.name: n for n in tree.body
             if isinstance(n, ast.FunctionDef)}
    for name in ("_bound_reject", "_judge_pair", "_strong_scan",
                 "_binding_scan", "_scan_args", "_raw_scan"):
        assert name in funcs, name

    def calls(fn):
        return {n.func.id for n in ast.walk(funcs[fn])
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)}
    assert "_bound_reject" in calls("_raw_scan")
    assert "_judge_pair" in calls("_binding_scan")
    assert "_judge_pair" in calls("_scan_args")
    assert "_strong_scan" in calls("_scan_text")
    # _word_like survives only as value-structure evidence:
    # its callers are the high-entropy value judges.
    word_callers = {name for name in funcs
                    if "_word_like" in calls(name)}
    assert word_callers <= {"_strong_value_shape",
                            "_high_entropy"}, word_callers
    banned = ["subject" + "_snapshot",
              "_key_is_" + "credential_name",
              "_NAME" + "_VOCAB",
              "_DESCRIPTIVE" + "_COMPOUND_HEADS"]
    for path in [root / "fleet-kit/app/plugins.py",
                 root / "fleet-kit/app/routers/plugins.py",
                 root / "docs/plugins.md"]:
        text = path.read_text()
        for symbol in banned:
            assert symbol not in text, (path, symbol)


def test_wuse_a05_performance_adversarial_cases():
    # A5: adversarial shapes with asserted outcomes (never
    # swallowed) inside a generous smoke bound: decode bomb,
    # args concatenation, depth boundary, label-scan prose.
    deep30 = cur = {}
    for _ in range(30):
        cur["a"] = {}
        cur = cur["a"]
    deep31 = cur = {}
    for _ in range(31):
        cur["a"] = {}
        cur = cur["a"]
    cases = [  # (mutator, passes)
        (field("future", "%61" * 20000), True),
        (field("future", "ab" * 30000), True),
        (_args_case(["a" * 300] * 100), True),
        (_args_case(["--api-key", "${K}"] * 50), True),
        (field("future", deep30), True),
        (field("future", deep31), False),
        (field("description",
               ("api key secret token password " * 16)[:500]),
         True),
        (field("description", ("word is " * 60)[:500]), True),
        (field("future", " ".join(
            base64.b64encode(
                f"hello world {i} padding".encode()).decode()
            for i in range(64))), False),
        (field("homepage", "https://example.test/x?" + "&".join(
            f"p{i}=v{i}" for i in range(60))), True),
    ]
    for mut, passes in cases:
        start = time.perf_counter()
        if passes:
            ok(mut)
        else:
            bad(mut)
        assert time.perf_counter() - start < 5.0


def test_wuse_a06_fixed_point_matrix_cases():
    # A6: fixed point over matrix/boundary/strip cases, not
    # one clean BASE: validate(validate(x)) == validate(x)
    # on manifest and sha, second pass warning-free.
    variants = [
        {},
        {"homepage": "https://EXAMPLE.test:443/x?ref=docs",
         "license": "(MIT OR Apache-2.0)",
         "keywords": ["a", "b-c"]},
        {"hooks": {"Stop": [{"command": "echo done"}]}},
        {"mcpServers": {"x": {"command": "npx",
                              "args": ["--api-key", "${API_KEY}"],
                              "env": ["API_KEY"]}},
         "connectors": [{"id": "a", "auth": "api_key"},
                        {"id": "b", "auth": "none"}]},
        {"interface": {"displayName": "Demo", "category": "tools",
                       "brandColor": "#FFAA00",
                       "defaultPrompt": ["hi", "there"],
                       "capabilities": ["tools"],
                       "logo": "icons/a.png"}},
        {"futureField": {"note": "hi"}, "api_key": "${API_KEY}"},
        {"name": "a", "version": "0.0.1-alpha.1+build",
         "skills": [], "keywords": [], "connectors": []},
        {"author": {"name": "zixwei", "email": "a@b.co",
                    "url": "https://example.test"},
         "repository": "git@github.com:you/demo.git"},
    ]
    for over in variants:
        m = copy.deepcopy(BASE)
        m.update(copy.deepcopy(over))
        r1 = validate_manifest(m)
        r2 = validate_manifest(copy.deepcopy(r1["manifest"]))
        assert r1["manifest"] == r2["manifest"], over
        assert r1["sha256"] == r2["sha256"], over
        assert r2["warnings"] == [], over


def test_wuse_a07_holdout_disjoint_dimensions():
    # A7: holdout dimensions are disjoint from the matrix
    # holdout fields (brandColor/env): capabilities tags,
    # author email shape, hook event closed set. Expectations
    # by independent regex/set encoded here; seed disclosed.
    import random
    matrix_fields = {"interface.brandColor", "mcpServers.env"}
    holdout_fields = {"interface.capabilities", "author.email",
                      "hooks.event"}
    assert matrix_fields.isdisjoint(holdout_fields)
    rng = random.Random(32244)  # disclosed, != matrix SEED
    tag_re = re.compile(r"^[a-z0-9]+([-_][a-z0-9]+)*$")
    alphabet = "abcXYZ019-_."
    for _ in range(150):
        s = "".join(rng.choice(alphabet)
                    for _ in range(rng.randint(0, 10)))
        mut = lambda m, s=s: m["interface"].update(
            capabilities=[s])
        if 1 <= len(s) <= 32 and tag_re.match(s):
            ok(mut)
        else:
            bad(mut, source="format")
    events = {"SessionStart", "UserPromptSubmit", "PreToolUse",
              "PostToolUse", "Stop", "SubagentStop"}
    for event in sorted(events):
        ok(field("hooks", {event: [{"command": "echo"}]}))
    for event in ("stop", "STOP", "PreTool", "", "OnSave"):
        bad(field("hooks", {event: [{"command": "echo"}]}),
            source="format")
    for email, passes in (("a@b.co", True), ("a@b", False),
                          ("a b@c.co", False), ("@b.co", False),
                          ("a@.co", False)):
        mut = lambda m, e=email: m["author"].update(email=e)
        if passes:
            ok(mut)
        else:
            bad(mut, source="format")


def test_wuse_a08_args_independent_strong_element():
    # A8: label-independent strong element in args/hooks/env
    # rejects (iii) with no label binding present.
    jwt = "eyJ" + "a" * 10 + ".eyJ" + "b" * 10 + "." + "c" * 10
    for args in ([STRONG], ["ghp_" + "A" * 36], [jwt],
                 ["--verbose", STRONG],
                 [STRONG[:20], STRONG[20:]]):
        bad(_args_case(args), source="strong-form")
    bad(field("hooks", {"Stop": [{"command": "echo " + STRONG}]}),
        source="strong-form")
    bad(field("mcpServers", {"x": {"command": "npx",
                                   "env": [STRONG]}}),
        source="strong-form")


def test_wuse_a09_sessionx_near_miss_non_token():
    # A9: near-miss values are plain alpha, not token-shaped,
    # so rejection proves the K2b near-miss arm itself.
    for value in ("sessionx", "cookies", "tokenx", "statelessx",
                  "nonex", "persistentx",
                  "persistent-cookie-modex", "cookie-basedx",
                  "session-v2x"):
        assert not any(c.isdigit() for c in value.replace("v2", ""))
        bad(field("authsession", value), source="exact-label")
    for value in ("session", "session-v2", "cookie", "token"):
        ok(field("authsession", value))
    # sessionx as a key is not an exact label (limitation pin).
    ok(field("sessionx", "weakvalue"))


def test_wuse_a10_query_code_bound_literal():
    # A10: query code (and case variant) bound to a literal
    # rejects (ii); placeholder passes; bare code key outside
    # query is not in the main set.
    for name in ("code", "CODE", "Code"):
        bad(field("homepage",
                  f"https://example.test/x?{name}=banana"),
            source="exact-label")
        ok(field("homepage",
                 f"https://example.test/x?{name}=${{CODE}}"))
    bad(field("homepage", "https://example.test/cb#code=banana"),
        source="exact-label")
    ok(field("code", "weakvalue"))


def test_wuse_a11_your_three_forms():
    # A11: bare your-* / YOUR-* / YOUR_* placeholder forms
    # pass in JSON, prose, query and args; deformed forms
    # reject. <your-key> is bracket form, not this row.
    for value in ("your-api-key", "your-token-here",
                  "YOUR-API-KEY", "YOUR-TOKEN",
                  "YOUR_API_KEY", "YOUR_TOKEN_HERE"):
        ok(field("api_key", value))
        ok(field("homepage",
                 f"https://example.test/x?api_key={value}"))
        ok(_args_case(["--api-key", value]))
    ok(field("description", "api_key=your-api-key"))
    for value in ("your_key", "yourkey", "your-", "YOUR_",
                  "YOUR", "your"):
        bad(field("api_key", value), source="exact-label")


def test_wuse_a12_per_row_mapping_present():
    # A12: every A/L/B-detail/G/C row names its own function
    # in this file; no aggregate whole-file PASS row remains.
    text = pathlib.Path(__file__).read_text()
    defined = set(re.findall(r"^def (test_\w+)\(", text, re.M))
    for prefix, count in (("test_wuse_a", 15),
                          ("test_wuse_l", 15),
                          ("test_wuse_b", 3)):
        for i in range(1, count + 1):
            assert any(n.startswith(f"{prefix}{i:02d}_")
                       for n in defined), (prefix, i)
    assert "test_wuse_g01_g05_gate4_explanation" in defined
    assert "test_wuse_c_corrections_query_k2_bracket" in defined
    header = text.split('"""', 2)[1]
    gate2 = (pathlib.Path(__file__).parent
             / "test_plugins_gate2.py").read_text()
    defined |= set(re.findall(r"^def (test_\w+)\(", gate2, re.M))
    for i in range(4, 35):
        m = re.search(rf"B{i:02d} -> (test_\w+)", header)
        assert m and m.group(1) in defined, i
    for row, target in (
            ("B04", "test_m18_stored_strings_three_way"),
            ("B11", "test_m05_three_token_window_discriminating"),
            ("B20", "test_m20_param_name_illegal"),
            ("B32", "test_m27_qualifier_compound_tiers")):
        assert f"{row} -> {target}" in header


def test_wuse_a13_view_version_cleared_corrupt():
    # A13: poisoned stored version clears + corrupt in _view
    # (not only update-check/install 400), never echoes.
    for value in ("1.0", "v1.0.0", STRONG, "", None, 123,
                  "1.0.0-" + "a" * 70):
        row = _good_row()
        row["version"] = value
        view = _view(row)
        assert view["version"] == "", value
        assert view["manifest_corrupt"] is True
        assert STRONG not in json.dumps(view)
    view = _view(_good_row())
    assert view["version"] == "1.0.0"
    assert "manifest_corrupt" not in view


def test_wuse_a14_auth_enum_api_key_none():
    # A14: auth enum api_key/none (with oauth) pass in
    # connectors and apps; non-enum values reject format.
    for auth in ("oauth", "api_key", "none"):
        ok(field("connectors", [{"id": "slack", "auth": auth}]))
        ok(field("apps", [{"id": "slack", "auth": auth}]))
        ok(field("auth", auth))
    for auth in ("bearer", "", "OAuth", "API_KEY", 123, None):
        bad(field("connectors", [{"id": "slack", "auth": auth}]),
            source="format")


def test_wuse_a15_strong_form_all_fields():
    # A15: strong form rejects (iii) in every field context,
    # beyond description/query/futureField.
    setters = [
        ("description", field("description", STRONG)),
        ("keywords", field("keywords", [STRONG])),
        ("args", _args_case([STRONG])),
        ("hooks", field("hooks",
                        {"Stop": [{"command": "echo " + STRONG}]})),
        ("url path segment",
         field("homepage", "https://example.test/" + STRONG)),
        ("skills path segment", field("skills", ["skills/" + STRONG])),
        ("env list", field("mcpServers", {"x": {
            "command": "npx", "env": [STRONG]}})),
        ("env dict", field("mcpServers", {"x": {
            "command": "npx", "env": {"K": STRONG}}})),
        ("author name",
         lambda m: m["author"].update(name=STRONG)),
        ("displayName",
         lambda m: m["interface"].update(displayName=STRONG)),
        ("defaultPrompt",
         lambda m: m["interface"].update(defaultPrompt=STRONG)),
        ("category",
         lambda m: m["interface"].update(category=STRONG)),
        ("license", field("license", STRONG)),
        ("version", field("version", STRONG)),
        ("name", field("name", STRONG)),
        ("command", field("mcpServers",
                          {"x": {"command": STRONG}})),
        ("server name", field("mcpServers",
                              {STRONG: {"url":
                                        "https://example.test/mcp"}})),
        ("connector id", field("connectors",
                               [{"id": STRONG, "auth": "oauth"}])),
        ("query value", field(
            "homepage",
            "https://example.test/x?viber_code=" + STRONG)),
        ("futureField", field("futureField", STRONG)),
        ("logo", lambda m: m["interface"].update(logo=STRONG)),
        ("composerIcon",
         lambda m: m["interface"].update(composerIcon=STRONG)),
    ]
    for label, mut in setters:
        err = bad(mut, source="strong-form")
        assert STRONG not in err.message, label


# --- wuse B1-B3 detail -----------------------------------------

def test_wuse_b01_placeholder_glued_contexts_separators():
    # B1: glued placeholder rejects in args/hooks/flag as
    # well as description, for every glue separator class.
    for sep in (".", "-", "_", "/", ":", "x", "1"):
        glued = "${API_KEY}" + sep + "leak123"
        bad(field("description", f"api_key={glued}"),
            source="exact-label")
        bad(_args_case([f"--api-key={glued}"]),
            source="exact-label")
        bad(_args_case(["--api-key", glued]),
            source="exact-label")
        bad(field("hooks", {"Stop": [
            {"command": f"run --api-key={glued}"}]}),
            source="exact-label")
    for form in ("{{API_KEY}}", "$API_KEY"):
        bad(_args_case([f"--api-key={form}leak123"]),
            source="exact-label")
        bad(field("hooks", {"Stop": [
            {"command": f"run api_key={form}leak123"}]}),
            source="exact-label")
    # Unglued forms pass in the same contexts.
    ok(_args_case(["--api-key=${API_KEY}"]))
    ok(field("hooks", {"Stop": [
        {"command": "run --api-key=${API_KEY}"}]}))


def test_wuse_b02_warnings_strong_names_all_forms():
    # B2: warnings count-only for every strong-form name
    # shape, not only sk-/ghp_; ordinary/exact names echo.
    names = [STRONG, "ghp_" + "A" * 36,
             "github_pat_" + "A" * 30, "AKIA" + "A" * 16,
             "xoxb-" + "1" * 12, "AIza" + "A" * 35,
             "eyJ" + "a" * 10 + ".eyJ" + "b" * 10 + "." + "c" * 10,
             "4111111111111111", "123-45-6789",
             "DE89370400440532013000",
             "xQ9fK2mZ8pL4wR7tY3nB6vC1"]
    for name in names:
        r = ok(field(name, 1))
        assert all(name not in w for w in r["warnings"]), name
        assert any("unknown fields ignored: 1" in w
                   for w in r["warnings"]), name
    r = ok(field("futureField", 1))
    assert any("futureField" in w for w in r["warnings"])


def test_wuse_b03_hooks_forms_beyond_redacted():
    # B3: hooks judgment beyond --api-key=<redacted>:
    # every literal binding form rejects, placeholder forms
    # pass, in shell context.
    for cmd in ("run --api-key=banana", "run --api-key banana",
                "run --api-key: banana", "run --api-key:=banana",
                "run --api-key= banana", "API_KEY=banana run",
                "run -u user:banana", "run --user user:banana",
                "run --pass banana",
                "run -H 'Authorization: Bearer banana123'",
                "run --header 'x-api-key: banana'"):
        bad(field("hooks", {"Stop": [{"command": cmd}]}))
    for cmd in ("run --api-key=<redacted>",
                "run --api-key=${API_KEY}",
                "run --api-key ${API_KEY}",
                "echo done"):
        ok(field("hooks", {"Stop": [{"command": cmd}]}))


# --- wuse L1-L15漏行 families ----------------------------------

def test_wuse_l01_raw_shape_types_errors_lifecycle(env):
    # L1: raw JSON shape, no type coercion, error carries
    # field/format/example, sha over normalized only, raw
    # string never persisted, lifecycle semantics.
    for mut in (field("name", 123), field("version", 1.0),
                field("description", ["x"]),
                field("keywords", "demo"),
                field("connectors", {"id": "a"}),
                field("hooks", []), field("author", "zixwei"),
                field("interface", []), field("mcpServers", []),
                field("skills", "skills/demo"),
                field("name", True), field("description", None)):
        bad(mut, source="format")
    err = bad(field("name", "Bad Name"), source="format")
    assert "slug" in err.message and "demo-plugin" in err.message
    # Risk derivation + default disabled + ack double-bind.
    hooked = {**copy.deepcopy(BASE),
              "hooks": {"Stop": [{"command": "echo"}]}}
    with pytest.raises(PluginError) as caught:
        install("tenant-a", copy.deepcopy(hooked))
    assert caught.value.status == 403
    view = install("tenant-a", copy.deepcopy(hooked),
                   acknowledge_risk=True)
    assert view["risk"] == "high" and view["enabled"] is False
    # Same package reinstall keeps ack; changed sha re-acks.
    install("tenant-a", copy.deepcopy(hooked))
    changed = copy.deepcopy(hooked)
    changed["description"] = "Changed"
    with pytest.raises(PluginError) as caught:
        install("tenant-a", changed)
    assert caught.value.status == 403
    # Tenant isolation + read-only listing surface.
    assert list_plugins("tenant-b") == []
    with pytest.raises(PluginError) as caught:
        uninstall("tenant-b", "demo-plugin")
    assert caught.value.status == 404
    assert update_check("tenant-a", "demo-plugin",
                        "2.0.0")["update_available"] is True
    # Raw string / stripped fields never persisted.
    with db.connect() as conn:
        stored = conn.execute(
            "SELECT manifest_json FROM plugin_installs"
            " WHERE tenant_id='tenant-a'").fetchone()[0]
    assert "futureField" not in stored
    r = ok(field("futureField", {"note": "hi"}))
    assert r["sha256"] == ok()["sha256"]


def test_wuse_l02_env_hooks_camel_query_prose_fields():
    # L2: env name reference vs value position, hooks shlex
    # failure fallback, password flags, camel label, query
    # placeholder pass, prose range per field.
    ok(field("mcpServers", {"x": {"command": "npx",
                                  "env": ["DEMO_API_TOKEN"]}}))
    bad(_args_case(["--api-key", "DEMO_API_TOKEN"]),
        source="exact-label")
    bad(field("hooks", {"Stop": [
        {"command": "run --api-key 'banana"}]}),
        source="exact-label")
    for cmd in ("run -u user:banana", "run --user user:banana",
                "run --pass banana", "run --pass=banana"):
        bad(field("hooks", {"Stop": [{"command": cmd}]}),
            source="exact-label")
    ok(field("hooks", {"Stop": [{"command": "run -u user"}]}))
    bad(field("description", "apiKey=banana123"),
        source="exact-label")
    bad(_args_case(["--apiKey", "banana"]), source="exact-label")
    ok(field("homepage",
             "https://example.test/x?api_key=${API_KEY}"))
    prose = [field("description", "password: abc123def456"),
             lambda m: m["author"].update(
                 name="password: abc123def456"),
             lambda m: m["interface"].update(
                 displayName="password: abc123def456"),
             lambda m: m["interface"].update(
                 defaultPrompt="password: abc123def456")]
    for mut in prose:
        bad(mut, source="exact-label")
    ok(field("description", "password is required for setup"))


def test_wuse_l03_query_extra_set_complete():
    # L3+C: query extra set untested list completed: code,
    # signature, sess, sessid, pass, awsaccesskeyid plus the
    # earlier sig/xamz*/xgoog*/cfid/cftoken/key forms.
    names = ("code", "signature", "sess", "sessid", "pass",
             "awsaccesskeyid", "sig", "x-amz-signature",
             "x-goog-signature", "x-amz-security-token",
             "x-amz-credential", "x-goog-credential", "cfid",
             "cftoken", "key", "jwt", "sid",
             "x-goog-iam-user-token")
    for name in names:
        bad(field("homepage",
                  f"https://example.test/x?{name}=banana"),
            source="exact-label")
        ok(field("homepage",
                 f"https://example.test/x?{name}=${{VALUE}}"))


def test_wuse_l04_window_token_branches_pct_rounds():
    # L4: prose window 1 token, longest-first priority,
    # token-shape four branches, label percent-decode rounds.
    bad(field("description", "password: abc123def456"),
        source="exact-label")  # width 1
    # Width 2: "api key is <token>" is the design s3
    # password-is strong form, so source is (iii).
    bad(field("description", "api key is abc123def456"),
        source="strong-form")
    bad(field("description",
              "secret access key is abc123def456"),
        source="exact-label")  # width 3 wins over suffix
    ok(field("description", "secret access key is required"))
    branches = [("abc123", False),    # digit
                ("Abcdef", False),    # mixed case
                ("ab-cde", False),    # separator
                ("abcdefghijklmnop", False),  # len>=16
                ("abcdef", True),     # plain short
                ("abc12", True)]      # len<=5
    for value, passes in branches:
        mut = field("description", f"password: {value}")
        if passes:
            ok(mut)
        else:
            bad(mut, source="exact-label")
    for key in ("api%5fkey", "api%255fkey", "api%25255fkey"):
        bad(field(key, "weakvalue"), source="exact-label")
    err = bad(field("api" + "%25" * 8 + "5fkey", "weakvalue"))
    assert "weakvalue" not in err.message


def test_wuse_l05_numeric_each_case():
    # L5: non-password exact numeric, non-finite, 33-digit,
    # each listed exponent case, all-zero coefficient,
    # dict strong arm, list multi-item.
    bad(field("token", 1234), source="exact-label")
    bad(field("apikey", 1234), source="exact-label")
    for value in (float("inf"), float("-inf"), float("nan")):
        bad(field("password", value), source="exact-label")
    bad(field("password", 10 ** 32), source="exact-label")
    for token in ("1e999", "1.2e3", "2.5e3", "1020", "1002",
                  "1234e-3"):
        text = ('{"name":"demo-plugin","version":"1.0.0",'
                f'"password":{token}}}')
        with pytest.raises(PluginError) as caught:
            validate_manifest(text)
        assert caught.value.source == "exact-label", token
    # Coefficient all zero: total pinned to 1, passes.
    ok(field("password", 0))
    ok(field("password", 0.0))
    validate_manifest('{"name":"demo-plugin","version":"1.0.0",'
                      '"password":0.00}')
    bad(field("credentials", {"x": STRONG}))
    bad(field("token", ["${TOKEN}", "leakvalue"]),
        source="exact-label")
    ok(field("token", ["${TOKEN}", "${OTHER}"]))


def test_wuse_l06_bool_k2_order_k3_m1():
    # L6: bool literal set whole row, K2 decision order,
    # K3 authorization scheme tier, M1 three items.
    for value in ("true", "false", "yes", "no", "on", "off",
                  "1", "0", "TRUE", "Off"):
        ok(field("authsession", value))
    # Order: full-stem match before near-miss prefix judge.
    ok(field("authsession", "persistent-cookie-mode"))
    bad(field("authsession", "persistent-cookie-modex"),
        source="exact-label")
    # Token arm judges original: all-upper plain passes.
    ok(field("authsession", "ABCDEF"))
    bad(field("authsession", "Abcdef"), source="exact-label")
    for value in ("bearer", "basic", "digest", "Bearer ${T}",
                  "Basic ${T}", "Digest ${T}"):
        ok(field("apiauthorization", value))
    bad(field("apiauthorization", "Digest banana"),
        source="exact-label")
    # M1: tail authorization exact, auth tier, session tier.
    bad(field("apiauthorization", "weakvalue"),
        source="exact-label")
    ok(field("auth", "oauth"))
    ok(field("authsession", "cookie"))


def test_wuse_l07_name_boundary_your_file():
    # L7: placeholder NAME format boundary, your bare/upper
    # variants, file: path subrules.
    ok(field("api_key", "${A}"))
    ok(field("api_key", "${" + "A" * 64 + "}"))
    bad(field("api_key", "${" + "A" * 65 + "}"),
        source="exact-label")
    bad(field("api_key", "${1A}"), source="exact-label")
    bad(field("api_key", "${a}"), source="exact-label")
    ok(field("api_key", "your-api-key"))
    ok(field("api_key", "YOUR_API_KEY"))
    bad(field("api_key", "your_key"), source="exact-label")
    for value in ("file:a/b", "file:./a", "file:secrets/key.txt"):
        ok(field("api_key", value))
    for value in ("file:/a", "file:../a", "file:a//b",
                  "file:a\\b", "file:", "file:a:b"):
        bad(field("api_key", value), source="exact-label")


def test_wuse_l08_url_per_field_port_pass_side():
    # L8: URL rules apply per field; parameter value and
    # path segment strong-checked; legal ports pass.
    setters = [
        lambda m, u: m.update(homepage=u),
        lambda m, u: m.update(repository=u),
        lambda m, u: m["author"].update(url=u),
        lambda m, u: m["interface"].update(websiteURL=u),
        lambda m, u: m["interface"].update(privacyPolicyURL=u),
        lambda m, u: m["interface"].update(termsOfServiceURL=u),
        lambda m, u: m.update(mcpServers={"x": {"url": u}}),
    ]
    for setter in setters:
        bad(lambda m, s=setter: s(
            m, "https://example.test/x?api_key=banana"),
            source="exact-label")
        bad(lambda m, s=setter: s(
            m, "https://user:pass@example.test/"))
        bad(lambda m, s=setter: s(
            m, "https://example.test/x?ref=" + STRONG),
            source="strong-form")
        bad(lambda m, s=setter: s(
            m, "https://example.test/" + STRONG),
            source="strong-form")
    for port in (1, 80, 443, 65535):
        ok(field("homepage", f"https://example.test:{port}/x"))
    for port in (0, 65536, 99999):
        bad(field("homepage", f"https://example.test:{port}/x"),
            source="format")


def test_wuse_l09_caps_each_field():
    # L9: per-field caps each item, pass side and over side.
    ok(field("connectors",
             [{"id": f"c{i}", "auth": "none"} for i in range(50)]))
    bad(field("connectors",
              [{"id": f"c{i}", "auth": "none"} for i in range(51)]),
        source="format")
    ok(field("mcpServers", {f"s{i}": {"url":
                                      "https://example.test/mcp"}
                            for i in range(20)}))
    bad(field("mcpServers", {f"s{i}": {"url":
                                       "https://example.test/mcp"}
                             for i in range(21)}), source="format")
    ok(field("skills", ["skills/demo"] * 100))
    bad(field("skills", ["skills/demo"] * 101), source="format")
    seg = "/".join(["a" * 59] * 5)  # 299 chars, segments <=64
    ok(field("skills", [seg]))
    bad(field("skills", [seg + "/b"]), source="format")
    for asset in ("logo", "composerIcon"):
        ok(lambda m, a=asset: m["interface"].update(
            **{a: "icons/a.png"}))
        bad(lambda m, a=asset: m["interface"].update(
            **{a: "a" * 501}), source="format")
    ok(field("hooks", {"Stop": [{"command": "echo"}] * 20}))
    bad(field("hooks", {"Stop": [{"command": "echo"}] * 21}),
        source="format")
    for event in ("SessionStart", "UserPromptSubmit",
                  "PreToolUse", "PostToolUse", "Stop",
                  "SubagentStop"):
        ok(field("hooks", {event: [{"command": "echo"}]}))
    bad(field("hooks", {"OnSave": [{"command": "echo"}]}),
        source="format")
    ok(field("mcpServers", {"x": {"command": "a" * 300}}))
    bad(field("mcpServers", {"x": {"command": "a" * 301}}),
        source="format")
    ok(lambda m: m["interface"].update(
        capabilities=[f"c{i}" for i in range(50)]))
    bad(lambda m: m["interface"].update(
        capabilities=[f"c{i}" for i in range(51)]),
        source="format")
    bad(lambda m: m["interface"].update(capabilities=["a" * 33]),
        source="format")
    bad(field("mcpServers", {"Bad Name": {
        "url": "https://example.test/mcp"}}), source="format")
    email254 = "a" * 64 + "@" + "b" * 186 + ".co"
    assert len(email254) == 254
    ok(lambda m: m["author"].update(email=email254))
    bad(lambda m: m["author"].update(email=email254 + "x"),
        source="format")
    # Source three forms: empty / slug / URL.
    from app.plugins import _source_checked
    assert _source_checked("") == ""
    assert _source_checked("demo-plugin") == "demo-plugin"
    assert _source_checked("https://example.test/x")
    with pytest.raises(PluginError):
        _source_checked("not a source!")


def test_wuse_l10_header_strong_entropy_input_decode4():
    # L10: Basic/cookie/password-is strong rows; high
    # entropy judges the value string only; four decode
    # encodings each row.
    bad(field("description",
              "Authorization: Basic dXNlcjpwYXNz"),
        source="strong-form")
    bad(field("description", "Cookie: session=banana123"),
        source="strong-form")
    bad(field("description", "password is banana123"),
        source="strong-form")
    # High-entropy string as a field NAME passes (count-only
    # warning); as a value under any name it rejects.
    r = ok(field("xQ9fK2mZ8pL4wR7tY3nB6vC1", 1))
    assert all("xQ9f" not in w for w in r["warnings"])
    bad(field("tenant_key", "xQ9fK2mZ8pL4wR7tY3nB6vC1"),
        source="strong-form")
    variants = [STRONG.replace("-", "%2D"),
                base64.b64encode(STRONG.encode()).decode(),
                STRONG.encode().hex(),
                "sk\\u002d" + "a" * 39]
    for value in variants:
        bad(field("description", "note " + value),
            source="strong-form")


def test_wuse_l11_view_name_manifest_rerun_raw_label():
    # L11: _view name column, stored manifest full-field
    # rerun per field, raw exact key reports label class
    # only (never the original key spelling).
    for value in ("Bad Name", STRONG, "", None):
        row = _good_row()
        row["name"] = value
        view = _view(row)
        assert view["name"] == "" and view["manifest_corrupt"]
        assert STRONG not in json.dumps(view)
    poisons = [
        {"name": "Bad Name"}, {"version": "1.0"},
        {"description": STRONG}, {"keywords": [STRONG]},
        {"skills": ["../etc"]},
        {"mcpServers": {"x": {"command": "npx",
                              "args": [STRONG]}}},
        {"connectors": [{"id": "a", "auth": "bearer"}]},
        {"hooks": {"Stop": [{"command": "run --api-key banana"}]}},
        {"interface": {"displayName": STRONG,
                       "category": "tools"}},
        {"homepage": "https://example.test/x?api_key=banana"},
        {"license": "(MIT"}, {"author": {"name": STRONG}},
    ]
    for poison in poisons:
        row = _good_row()
        stored = copy.deepcopy(BASE)
        stored.update(poison)
        row["manifest_json"] = json.dumps(stored)
        view = _view(row)
        assert view["manifest"] == {}, poison
        assert view["manifest_corrupt"] is True
    err = bad(field("ApiKey", "weakvalue"), source="exact-label")
    assert "ApiKey" not in err.message
    assert "[source=exact-label]" in err.message


def test_wuse_l12_deletion_retention_itemized():
    # L12: deletion/retention item by item: files, scripts,
    # docs rewrite, semantic tests per file, call-site
    # rewiring, exemption constants four items.
    root = pathlib.Path(__file__).resolve().parents[2]
    for gone in ("fleet-kit/app/" + "subject" + "_snapshot.py",
                 "fleet-kit/scripts/gen_subject" + "_snapshot.py",
                 "fleet-kit/scripts/count_variant" + "_families.py"):
        assert not (root / gone).exists(), gone
    doc = (root / "docs/plugins.md").read_text()
    for needle in ("(i)", "(ii)", "(iii)", "[source="):
        assert needle in doc
    banned = ["subject" + "_snapshot",
              "_key_is_" + "credential_name",
              "_NAME" + "_VOCAB",
              "_DESCRIPTIVE" + "_COMPOUND_HEADS"]
    for path in sorted((root / "fleet-kit/tests").glob(
            "test_plugins*.py")):
        text = path.read_text()
        for symbol in banned:
            assert symbol not in text, (path, symbol)
    src = (root / "fleet-kit/app/plugins.py").read_text()
    assert "_judge_pair" in src and "_bound_reject" in src
    # Exemption constants: skeleton fold, entropy structure,
    # placeholder sets, exact-label closed set (2098).
    for name in ("_CONFUSABLES", "_ONSETS", "_CODAS",
                 "_PLACEHOLDER_WORDS", "_BRACKET_WORDS",
                 "_EXACT_LABELS"):
        assert name in _module_tables(), name
    from app.plugins import _EXACT_LABELS
    assert len(_EXACT_LABELS) == 2098


def test_wuse_l13_decode_rounds_linear_baseline_path():
    # L13: label decode rounds vs strong decode depth are
    # separate rows; linear-bound shapes; legal baseline
    # example set passes; path double encoding rejects.
    bad(field("api%25255fkey", "weakvalue"),
        source="exact-label")  # label rounds
    cur = STRONG
    for _ in range(3):
        cur = base64.b64encode(cur.encode()).decode()
        bad(field("future", cur), source="strong-form")
    start = time.perf_counter()
    ok(field("future", "%61" * 20000))
    ok(_args_case(["a" * 300] * 100))
    assert time.perf_counter() - start < 5.0
    # Legal baseline: docs/plugins.md example manifest.
    example = {
        "name": "demo-plugin", "version": "1.0.0",
        "description": "Demo plugin",
        "author": {"name": "you", "url": "https://example.test"},
        "homepage": "https://example.test/demo",
        "repository": "https://github.com/you/demo-plugin",
        "license": "MIT", "keywords": ["demo"],
        "skills": ["skills/demo"],
        "mcpServers": {
            "demo-remote": {"url": "https://example.test/mcp"},
            "demo-local": {"command": "npx",
                           "args": ["-y", "demo-mcp"],
                           "env": ["DEMO_API_TOKEN"]}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "hooks": {"Stop": [{"command": "echo done"}]},
        "interface": {"displayName": "Demo",
                      "shortDescription": "Demo",
                      "category": "tools"}}
    validate_manifest(copy.deepcopy(example))
    bad(field("skills", ["%252e%252e/etc"]), source="format")
    bad(field("skills", ["%2e%2e/etc"]), source="format")


def test_wuse_l14_leet_near_synonym_b2_b4_dissolution():
    # L14: leet/near-synonym limitation rows; B2/B4 families
    # dissolve per family (descriptive weak passes, exact
    # still rejects, strong value always rejects).
    for key in ("p4ssword", "passwords", "apiKeys",
                "tenant_key", "darkness_key", "harness",
                "department_key"):
        ok(field(key, "weakvalue"))
        bad(field(key, STRONG), source="strong-form")
    bad(field("api_key", "weakvalue"), source="exact-label")
    bad(field("password", "weakvalue"), source="exact-label")


def test_wuse_l15_btest_aggregate_n12_structure_evidence():
    # L15: B-TEST aggregate row and N12 structure evidence
    # become per-row/evidence rows: mapping functions exist,
    # matrix generator imports no production tables, seed
    # disclosed in the matrix file.
    root = pathlib.Path(__file__).resolve().parents[2]
    matrix = (root / "fleet-kit/tests"
              / "test_plugins_format_matrix.py").read_text()
    assert "SEED = 32243" in matrix
    imports = [line for line in matrix.splitlines()
               if line.startswith(("import ", "from "))]
    assert imports == ["import copy", "import random",
                       "import re", "import time",
                       "import pytest",
                       "from app.plugins import PluginError, "
                       "validate_manifest"], imports
    text = pathlib.Path(__file__).read_text()
    for i in range(1, 16):
        assert f"def test_wuse_a{i:02d}_" in text
        assert f"def test_wuse_l{i:02d}_" in text


def test_wuse_g01_g05_gate4_explanation():
    # G1-G5: M-GATE4 explanation present in header + docs,
    # and its claims hold: warnings not in sha, closed set
    # 2098, command identifier residual check after UNC gate.
    text = pathlib.Path(__file__).read_text()
    header = text.split('"""', 2)[1]
    for marker in ("G1 five steps", "G2 B-PH", "G3 B-ARGS",
                   "G4 B-WARN", "G5 diff scope",
                   "_PLACEHOLDER_TOKEN", "_is_placeholder",
                   "never persist", "2098"):
        assert marker in header, marker
    root = pathlib.Path(__file__).resolve().parents[2]
    doc = (root / "docs/plugins.md").read_text()
    for marker in ("G1", "G2", "G3", "G4", "G5"):
        assert marker in doc, marker
    r1 = ok(field("futureField", 1))
    assert r1["sha256"] == ok()["sha256"]  # warnings not in sha
    bad(field("mcpServers", {"x": {"command": STRONG}}),
        source="strong-form")  # B-CMD residual identifier check
    from app.plugins import _EXACT_LABELS
    assert len(_EXACT_LABELS) == 2098


def test_wuse_c_corrections_query_k2_bracket():
    # C: query untested list completed (L3 row), K2 stems
    # stateless/cookie covered, bracket <token> covered.
    for name in ("code", "signature", "sess", "sessid", "pass",
                 "awsaccesskeyid"):
        bad(field("homepage",
                  f"https://example.test/x?{name}=banana"),
            source="exact-label")
    ok(field("authsession", "stateless"))
    ok(field("authsession", "cookie"))
    ok(field("api_key", "<token>"))
    ok(field("api_key", "<redacted>"))
