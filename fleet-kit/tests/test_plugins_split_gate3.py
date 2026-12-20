"""#322 split head (gate3 fence 7888094023, wuse 2026-12-20).

Split scope only: Q1 lowercase strong-form escape, Q2 PEM
grammar tolerance, Q3 deep-nesting RecursionError are root
fixes with variant matrices below. Q4/Q5/Q6 are registered
limitations pinned as strict xfail (XPASS turns red when a
follow-up root fix lands; the follow-up card carries the
design v2.3 entry-gate work). Nothing here re-judges the
already-passing gate3 surfaces.
"""
import codecs
import copy
import json
import statistics
import time

import pytest

from app.plugins import PluginError, validate_manifest

BASE = {"name": "demo-plugin", "version": "1.0.0",
        "description": "Demo", "author": {"name": "zixwei"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo-remote":
                       {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo",
                      "category": "tools"}}
AKIA_UP = "AKIAIOSFODNN7EXAMPLE"
AKIA_LOW = AKIA_UP.lower()
AIZA_LOW = "aiza" + "a" * 35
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
        assert caught.value.source == source, \
            caught.value.message
    return caught.value


def field(key, value):
    return lambda m: m.update({key: value})


def args_case(args):
    return lambda m: m.update(mcpServers={
        "x": {"command": "npx", "args": args}})


def hooks_case(command):
    return lambda m: m.update(
        hooks={"Stop": [{"command": command}]})


# --- Q1: lowercase strong form, one case-insensitive layer --

@pytest.mark.parametrize("value", [AKIA_LOW, AIZA_LOW,
                                   "AkIaIoSfOdNn7eXaMpLe",
                                   "asia" + "a" * 16,
                                   "akia\u200biosfodnn7example"])
@pytest.mark.parametrize("where", [
    "description", "name", "displayName", "author.name",
    "future"])
def test_q1_lowercase_strong_all_text_fields(where, value):
    if where == "displayName":
        mut = lambda m: m["interface"].update(
            displayName=value)
    elif where == "author.name":
        mut = lambda m: m["author"].update(name=value)
    else:
        mut = field(where, value)
    bad(mut, source="strong-form")


@pytest.mark.parametrize("wrap", [
    "${%s}", "<%s>", "env:%s", "$%s", "{{%s}}", "your-%s"])
@pytest.mark.parametrize("value", [AKIA_LOW, AIZA_LOW])
def test_q1_lowercase_strong_placeholder_wraps(wrap, value):
    bad(field("description", wrap % value),
        source="strong-form")
    bad(field("future", wrap % value), source="strong-form")


@pytest.mark.parametrize("value", [
    "(${AKIAIOSFODNN7EXAMPLE})",
    "<AKIAIOSFODNN7EXAMPLE>.",
    "[${akiaiosfodnn7example}]",
    "${akiaiosfodnn7example}",
])
def test_q1_placeholder_inner_strong_source_marking(value):
    # Bound context: placeholder-inner strong form marks
    # strong-form, never exact-label (gate3 Q1, 11 source
    # mismatches).
    bad(field("future", {"api_key": value}),
        source="strong-form")


def test_q1_placeholder_inner_strong_args_source():
    bad(args_case(["api_key=(${AKIAIOSFODNN7EXAMPLE})"]),
        source="strong-form")
    bad(field("description",
              "api_key=(${AKIAIOSFODNN7EXAMPLE})"),
        source="strong-form")


def test_q1_legit_prose_baseline_no_false_block():
    ok(field("description",
             "Akia is a name; asia travel notes, aiza "
             "mentioned, keys discussed in prose"))
    ok(field("description",
             "set AKIA as an env name at runtime, "
             "never paste a value"))


# --- Q2: PEM one structural grammar -------------------------

PEM_HEADERS = [
    "-----BEGIN PGP PRIVATE KEY BLOCK-----",
    "-----begin pgp private key block-----",
    "-----BeGiN PgP PrIvAtE KeY BlOcK-----",
    "-----BEGIN PGP PRIVATE KEY  BLOCK-----",
    "-----BEGIN PGP PRIVATE KEY BLOCK -----",
    "----BEGIN PGP PRIVATE KEY BLOCK----",
    "---BEGIN PGP PRIVATE KEY BLOCK---",
    "----- BEGIN PGP PRIVATE KEY BLOCK -----",
    "-----\tBEGIN\tPGP\tPRIVATE\tKEY\tBLOCK\t-----",
    "-----BEGIN RSA PRIVATE KEY-----",
    "-----begin rsa private key-----",
    "-----BEGIN EC PRIVATE KEY-----",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "-----BEGIN ENCRYPTED PRIVATE KEY-----",
    "-----begin encrypted private key-----",
    "-----BEGIN PRIVATE KEY-----",
    "-----begin private key-----",
    r"-----BEGIN\nPGP PRIVATE KEY BLOCK-----",
    r"-----BEGIN PGP\nPRIVATE KEY BLOCK-----",
    r"-----BEGIN\tPGP PRIVATE KEY BLOCK-----",
    "----------begin pgp private key block----------",
]


@pytest.mark.parametrize("header", PEM_HEADERS)
def test_q2_pem_grammar_header(header):
    bad(field("description", header), source="strong-form")
    bad(field("future", header), source="strong-form")


@pytest.mark.parametrize("header", PEM_HEADERS[:6])
def test_q2_pem_grammar_whole_block(header):
    block = header + "\nabcDEF123+/=\n" + header.replace(
        "BEGIN", "END").replace("begin", "end")
    bad(field("description", block), source="strong-form")
    bad(field("future", block), source="strong-form")


def test_q2_legit_prose_baseline_no_false_block():
    ok(field("description",
             "docs mention begin private key handling "
             "and key block formats"))


# --- B-PERF-SPLIT: PEM grammar linear time (wuse split-scope
# FAIL 7889279562, bound head bfa99c7b) -------------------
# The near-miss family is the mutation-bearing one: it
# carries BEGIN, so the BEGIN gate cannot mask a revert
# to the old quadratic dash-run grammar (60k dashes +
# near-miss BEGIN took ~80s there). Bound is the median
# of 5 single validations, <200ms per wuse checklist.

@pytest.mark.parametrize("value,source", [
    ("-" * 60000, "format"),
    ("-" * 60000 + "BEGIN PRIVATE KE", "format"),
    ("-" * 60000 + "BEGIN PRIVATE KEY-----",
     "strong-form"),
    ("-----" + " " * 40000 + "BEGIN PRIVATE KE",
     "format"),
    ("-----BEGIN " + "A " * 30000 + "PRIVATE KE",
     "format"),
    ("-----BEGIN " + "A" * 60000 + " PRIVATE KE",
     "format"),
], ids=["60k-dashes", "60k-dashes-near-miss-begin",
        "60k-dashes-true-header", "40k-separator-near-miss",
        "30k-label-words-near-miss",
        "60k-label-word-near-miss"])
def test_b_perf_split_pem_timing(value, source):
    times = []
    for _ in range(5):
        start = time.perf_counter()
        bad(field("description", value), source=source)
        times.append(time.perf_counter() - start)
    assert statistics.median(times) < 0.2, times


def test_b_perf_split_pem_sibling_shapes():
    # Word boundary minor: KEYY/KEYS near-miss headers are
    # prose; a PRIVATE label word and hyphenated labels
    # still terminate at the real PRIVATE KEY.
    ok(field("description",
             "-----BEGIN PRIVATE KEYY-----"))
    ok(field("description",
             "-----BEGIN PRIVATE KEYS-----"))
    bad(field("description",
              "-----BEGIN PRIVATE PRIVATE KEY-----"),
        source="strong-form")
    bad(field("description",
              "-----BEGIN FOO-BAR PRIVATE KEY-----"),
        source="strong-form")
    ok(field("description",
             "-----BEGIN CERTIFICATE-----"))
    ok(field("description",
             "-----BEGIN PUBLIC KEY-----"))
    # rot13 re-scan shares the same PEM gate.
    bad(field("future", codecs.encode(
        "-----BEGIN PGP PRIVATE KEY BLOCK-----",
        "rot_13")), source="strong-form")


# --- B-GATE-SPLIT: BEGIN precheck gate equivalent to the
# PEM regex (wuse split-scope re-review FAIL, bound head
# 97fcccfd). re.I matches \u0130/\u0131 for I, so
# BEG\u0130N/BEG\u0131N headers match the grammar; the
# old "begin" in text.lower() precheck missed both and
# placeholder-inner strong-form regressed to exact-label.

GATE_HEADERS = [
    "-----BEG\u0130N PGP PRIVATE KEY BLOCK-----",
    "-----BEG\u0131N PGP PRIVATE KEY BLOCK-----",
    "-----beg\u0130n pgp private key block-----",
    "-----beg\u0131n pgp private key block-----",
    "-----BeG\u0130n PgP PrIvAtE KeY BlOcK-----",
    "-----BEG\u0130N PRIVATE KEY-----",
    "-----BEG\u0131N RSA PRIVATE KEY-----",
]


@pytest.mark.parametrize("header", GATE_HEADERS)
@pytest.mark.parametrize("wrap", ["${%s}", "${x%s}", "<%s>"])
def test_b_gate_split_placeholder_wrap_strong_source(
        header, wrap):
    bad(field("future", {"api_key": wrap % header}),
        source="strong-form")


@pytest.mark.parametrize("header", GATE_HEADERS)
def test_b_gate_split_header_all_surfaces(header):
    bad(field("description", header), source="strong-form")
    bad(field("future", header), source="strong-form")
    bad(args_case(["api_key=" + header]),
        source="strong-form")


def test_b_gate_split_gate_regex_equivalence():
    # Regex hit => gate hit, over every BEGIN spelling
    # re.I accepts (I also matches \u0130/\u0131) and
    # near-miss spellings it does not.
    from app.plugins import (_PEM_PATTERN,
                             _contains_pem_header,
                             _placeholder_inner_strong)
    spellings = ["BEGIN", "begin", "BeGiN",
                 "BEG\u0130N", "BEG\u0131N",
                 "beg\u0130n", "beg\u0131n",
                 "BEG\u0406N", "BEG1N", "BEG N",
                 "BEGINN", "BEGI", "EGİN"]
    for word in spellings:
        for tail in [" PGP PRIVATE KEY BLOCK-----",
                     " PRIVATE KEY-----",
                     " PRIVATE KEYY-----",
                     " CERTIFICATE-----"]:
            text = "-----" + word + tail
            assert _contains_pem_header(text) == bool(
                _PEM_PATTERN.search(text)), text
    for header in GATE_HEADERS:
        assert _placeholder_inner_strong(header)
    # Near-miss prose stays prose (KEYY minor unchanged).
    ok(field("description",
             "-----BEG\u0130N PRIVATE KEYY-----"))
    ok(field("description",
             "docs mention beg\u0130n private key "
             "handling in prose"))


# --- Q3: deep nesting / cycles, format refusal not crash ----

def _nest(depth, leaf="x"):
    cur = leaf
    for _ in range(depth):
        cur = [cur]
    return cur


@pytest.mark.parametrize("depth", [100, 500, 1000])
def test_q3_exact_label_deep_nest_dict_entry(depth):
    bad(field("future", {"API_KEY": _nest(depth)}),
        source="format")


@pytest.mark.parametrize("depth", [100, 500, 1000])
def test_q3_exact_label_deep_nest_json_entry(depth):
    text = json.dumps({"name": "demo-plugin",
                       "version": "1.0.0",
                       "future": {"API_KEY": _nest(depth)}})
    with pytest.raises(PluginError) as caught:
        validate_manifest(text)
    assert caught.value.status == 400
    assert caught.value.source == "format"


def test_q3_exact_label_deep_dict_nest():
    deep = "x"
    for _ in range(200):
        deep = {"a": deep}
    bad(field("future", {"API_KEY": deep}), source="format")


def test_q3_cycles_format_refusal():
    cyc = {}
    cyc["self"] = cyc
    bad(field("future", cyc), source="format")
    cyc_list = []
    cyc_list.append(cyc_list)
    bad(field("future", {"API_KEY": cyc_list}),
        source="format")
    bad(field("future", cyc_list), source="format")


def test_q3_deep_dict_hooks_args_contrast():
    deep = "x"
    for _ in range(200):
        deep = {"a": deep}
    bad(field("future", deep), source="format")
    bad(lambda m: m.update(hooks={
        "Stop": [{"command": "echo hi", "x": deep}]}),
        source="format")
    bad(args_case([deep]), source="format")


def test_q3_shallow_shared_structure_still_passes():
    shared = {"a": "hello"}
    ok(field("future", {"x": shared, "y": shared}))
    ok(field("future", _nest(30)))


# --- Q4-Q6: registered limitations, strict xfail pins -------
# Desired behavior is asserted; each pin XPASSes (red) when
# the follow-up root fix lands. Risk accepted on the card.

ARM = "passw\u0585rd"  # Armenian o, U+0585 (gate3 Q4)


@pytest.mark.xfail(strict=True, reason=(
    "Q4 registered limitation: U+0585 fold escape, weak "
    "value; follow-up confusables-skeleton root fix"))
@pytest.mark.parametrize("mut", [
    args_case([f"--{ARM}", "weakvalue123"]),
    hooks_case(f"run --{ARM} weakvalue123"),
    args_case([f"{ARM}=weakvalue123"]),
    field("future", {ARM: "weakvalue123"}),
], ids=["args-split-flag", "hooks", "bare-assign",
        "json-key"])
def test_q4_armenian_fold_weak_value_pin(mut):
    bad(mut)


@pytest.mark.xfail(strict=True, reason=(
    "Q5a registered limitation: argv glued tail weak "
    "escape; follow-up whole-token root fix"))
@pytest.mark.parametrize("mut", [
    args_case(["api_key=${KEY};ABC123"]),
    args_case(["api_key=${KEY},ABC123"]),
    hooks_case("run api_key=${KEY};ABC123"),
], ids=["args-semicolon", "args-comma", "hooks-semicolon"])
def test_q5a_glued_tail_weak_escape_pin(mut):
    bad(mut)


@pytest.mark.xfail(strict=True, reason=(
    "Q5b registered limitation: FB-5 api_key:= followed "
    "by a flag is false-blocked exact-label; follow-up "
    "operator longest-match root fix"))
def test_q5b_fb5_colon_equals_flag_pin():
    ok(args_case(["api_key:=", "--verbose"]))


@pytest.mark.xfail(strict=True, reason=(
    "Q5c registered limitation: hooks Cookie placeholder "
    "pair false-blocked by args join; follow-up join-side "
    "consistency root fix"))
def test_q5c_hooks_cookie_placeholder_pin():
    ok(hooks_case(
        "curl -H 'Cookie: session=${SESSION}' "
        "https://example.test/"))


def test_q6_hex_decode_bound_inside_rejects():
    cur = STRONG
    for _ in range(3):
        cur = cur.encode().hex()
    bad(field("future", cur), source="strong-form")


@pytest.mark.xfail(strict=True, reason=(
    "Q6 registered limitation: hex-encoded strong form "
    "past the design decode bound (3 layers) passes as "
    "an opaque blob; follow-up card owns the bound"))
def test_q6_hex_decode_depth4_pin():
    cur = STRONG
    for _ in range(4):
        cur = cur.encode().hex()
    bad(field("future", cur), source="strong-form")
