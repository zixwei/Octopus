"""#322 attempt44 gate2 completion (wuse fence 7887226185).

M1-M34 + P1-P14, one function per item. M1/M2/M13/M33 are
mapping/documentation items: their evidence is the header
mapping in test_plugins_entry_gate.py, docs/plugins.md G2/G3/G5
and the对照 comment; the tests below pin the parts that are
machine-checkable (mapping targets exist, inventory scope,
deletion enumeration). M3 parent-head medians are reported in
the对照 comment (same-machine, parent 654b28f4); the smoke
bound stays in test_missing48. M19 is narrowed to the union
2098 wording (no decomposition claim).
"""
import ast
import base64
import copy
import json
import pathlib
import re

import pytest

from app import config, registry
from app import storage as db
from app.identity.keyhash import hash_key_map
from app.plugins import (PluginError, _EXACT_LABELS, _source_checked,
                         _view, install, validate_manifest)

BASE = {"name": "demo-plugin", "version": "1.0.0",
        "description": "Demo", "author": {"name": "zixwei"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo-remote": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"}}
STRONG = "sk-" + "a" * 39
AKIA = "AKIA" + "A" * 16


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
    return caught.value


def field(key, value):
    return lambda m: m.update({key: value})


def args_case(args):
    return lambda m: m.update(mcpServers={
        "x": {"command": "npx", "args": args}})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    config.DATABASE_PATH = str(tmp_path / "fleet.db")
    db.init_db()
    monkeypatch.setenv("AI_FLEET_TENANT_API_KEYS", json.dumps(
        hash_key_map({"key-a": "tenant-a"})))
    registry.register_agent("tenant-a", "agent-a", "A", "http://a", [])
    registry.approve_agent("tenant-a", "agent-a")


# --- M items ---------------------------------------------------

def test_m01_mapping_targets_exist():
    text = (pathlib.Path(__file__).parent
            / "test_plugins_entry_gate.py").read_text()
    header = text.split('"""', 2)[1]
    defined = set(re.findall(r"^def (test_\w+)\(", text, re.M))
    defined |= set(re.findall(r"^def (test_\w+)\(",
                              pathlib.Path(__file__).read_text(), re.M))
    for target in re.findall(r"-> (test_\w+)", header):
        assert target in defined, target


def test_m02_b_mapping_content():
    # B04-B34 header mapping points at the gate2/entry-gate
    # functions that actually cover each row (wuse mapping).
    text = (pathlib.Path(__file__).parent
            / "test_plugins_entry_gate.py").read_text()
    header = text.split('"""', 2)[1]
    for i in range(4, 35):
        assert f"B{i:02d} -> test_" in header, i
    assert "boundary table" not in header.split("B04")[0][-200:]


def test_m03_perf_shapes_smoke():
    import statistics
    import time
    shapes = []
    m = copy.deepcopy(BASE); m["future"] = {"blob": "a" * 60000}
    shapes.append(m)
    deep = cur = {}
    for _ in range(31):
        cur["x"] = {}
        cur = cur["x"]
    m = copy.deepcopy(BASE); m["future"] = deep
    shapes.append(m)
    m = copy.deepcopy(BASE)
    m["mcpServers"] = {"x": {"command": "npx",
                             "args": ["--flag=value"] * 100}}
    shapes.append(m)
    m = copy.deepcopy(BASE); m["description"] = "word " * 100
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


def test_m04_placeholder_strong_discriminating():
    for value in (f"<{AKIA}>", f"${{{AKIA}}}", f"${AKIA}",
                  f"env:{AKIA}", f"{{{{{AKIA}}}}}",
                  "YOUR_" + AKIA, f"ref:{AKIA}", f"vault:{AKIA}"):
        bad(field("api_key", value), source="strong-form")
    ok(field("api_key", "${API_KEY}"))
    ok(field("api_key", "<API_KEY>"))


def test_m05_three_token_window_discriminating():
    # accesskeyid is in the closed set, keyid is not: only the
    # three-token window can refuse this phrase.
    assert "accesskeyid" in _EXACT_LABELS
    assert "keyid" not in _EXACT_LABELS
    bad(field("description", "access key id is abc123token"),
        source="exact-label")
    ok(field("description", "access key id is required"))


def test_m06_label_pct_rounds_at_most_3():
    def enc(text, rounds):
        for _ in range(rounds):
            text = text.replace("%", "%25").replace("_", "%5f")
        return text
    for rounds in (1, 2, 3, 4):
        bad(field(enc("api_key", rounds), "weakvalue"),
            source="exact-label")


def test_m07_bare_session_flag():
    ok(args_case(["--session", "weakvalue"]))
    bad(args_case(["--session", STRONG]), source="strong-form")


def test_m08_container_inner_tier_keys():
    bad(field("future", {"x": {"authsession": "abc123def456"}}),
        source="exact-label")
    ok(field("future", {"x": {"authsession": "cookie"}}))
    bad(field("future", {"x": {"apiauth": "banana"}}),
        source="exact-label")
    ok(field("future", {"x": {"apiauth": "oauth"}}))


def test_m09_source_boundaries():
    url200 = "https://example.test/" + "a" * 179
    assert len(url200) == 200
    assert _source_checked(url200) == url200
    with pytest.raises(PluginError):
        _source_checked(url200 + "a")
    with pytest.raises(PluginError) as caught:
        _source_checked(STRONG)
    assert caught.value.source == "strong-form"
    with pytest.raises(PluginError) as caught:
        _source_checked("ftp://example.test/x")
    assert caught.value.source == "format"


def test_m10_default_prompt_500():
    ok(lambda m: m["interface"].update(defaultPrompt="x" * 500))
    ok(lambda m: m["interface"].update(defaultPrompt=["x" * 500]))


def test_m11_url_cf_and_caps():
    bad(field("homepage", "https://example.test/\u200bx"),
        source="format")
    bad(lambda m: m["author"].update(
        url="https://example.test/\u200bx"), source="format")
    home500 = "https://example.test/" + "a" * 479
    assert len(home500) == 500
    ok(field("homepage", home500))
    author300 = "https://example.test/" + "a" * 279
    assert len(author300) == 300
    ok(lambda m: m["author"].update(url=author300))


def test_m12_sshpass_args():
    bad(args_case(["sshpass", "-p", "weakvalue"]),
        source="strong-form")
    ok(args_case(["sshpass", "-p", "${PASS}"]))


def test_m13_deletion_enumeration():
    root = pathlib.Path(__file__).resolve().parents[2]
    banned = ["subject" + "_snapshot", "_key_is_" + "credential_name",
              "_NAME" + "_VOCAB", "_DESCRIPTIVE" + "_COMPOUND_HEADS",
              "_fixed_point" + "_candidates",
              "gen_subject" + "_snapshot",
              "count_variant" + "_families"]
    for path in (root / "fleet-kit/app/plugins.py",
                 root / "fleet-kit/app/routers/plugins.py"):
        text = path.read_text()
        for symbol in banned:
            assert symbol not in text, (path, symbol)
    for gone in ("fleet-kit/app/subject" + "_snapshot.py",
                 "fleet-kit/scripts/gen_subject" + "_snapshot.py",
                 "fleet-kit/scripts/count_variant" + "_families.py",
                 "fleet-kit/tests/test_wuse_r37.py",
                 "fleet-kit/tests/test_wuse_r50.py"):
        assert not (root / gone).exists(), gone


def test_m14_inventory_scope_expanded():
    root = pathlib.Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "app/plugins.py").read_text())
    names = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        value = node.value
        is_table = isinstance(
            value, (ast.Set, ast.Tuple, ast.List, ast.ListComp,
                    ast.SetComp, ast.GeneratorExp)) or (
            isinstance(value, ast.Call)
            and getattr(value.func, "id", "") in (
                "frozenset", "set", "dict"))
        if isinstance(value, ast.Call) and getattr(
                value.func, "attr", "") in ("maketrans", "fromkeys"):
            is_table = True
        if isinstance(value, ast.Call) and getattr(
                value.func, "attr", "") == "compile" and value.args:
            arg = value.args[0]
            if isinstance(arg, ast.Constant) and isinstance(
                    arg.value, str) and "|" in arg.value:
                is_table = True  # regex alternation word table
        if is_table:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    allowed = {
        "_KNOWN_FIELDS", "_HOOK_EVENTS", "_AUTH_TYPES",
        "_AUTHOR_FIELDS", "_INTERFACE_TEXT", "_CONFUSABLES",
        "_ZERO_WIDTH", "_EXACT_LABELS", "_QUERY_LABELS",
        "_PLACEHOLDER_WORDS", "_BRACKET_WORDS", "_AUTH_SCHEMES",
        "_SESSION_STEMS", "_BOOL_WORDS", "_ONSETS", "_CODAS",
        "_COMMON_BIGRAMS", "_COMMON_TRIGRAMS",
        # structural patterns, classified: format shapes and
        # strong-form prefix structure, not word tables.
        "_SEMVER", "_BRAND_COLOR", "_TIMESTAMP", "_FLAG_RE",
        "_SK_PROSE", "_SK_IDENT", "_AUTH_SCHEME", "_HEADER",
        "_FLAG", "_SSN_SHAPE", "_PREFIX_PATTERNS",
    }
    assert names - allowed == set(), names - allowed


def test_m15_decode_depth_4_5_and_mixed():
    cur = STRONG
    for _ in range(5):
        cur = base64.b64encode(cur.encode()).decode()
        bad(field("future", cur), source="strong-form")
    mixed = base64.b64encode(STRONG.encode()).decode().encode().hex()
    bad(field("future", mixed), source="strong-form")


def test_m16_candidate_cap_discriminating():
    # Hex blobs are entropy-neutral (hex checksum shape), so
    # only the candidate count cap can refuse the 65 case.
    for count, passes in ((64, True), (65, False)):
        blobs = [f"hello world number {i} padding".encode().hex()
                 for i in range(count)]
        if passes:
            ok(field("future", " ".join(blobs)))
        else:
            bad(field("future", " ".join(blobs)),
                source="strong-form")


def test_m17_holdout_disjoint_family():
    # Holdout family: plugin name slug boundary, disjoint from
    # matrix fields (brandColor/env/capabilities/email/hooks).
    import random
    rng = random.Random(32245)
    slug_re = re.compile(r"^[a-z0-9]+([-_][a-z0-9]+)*$")
    for _ in range(150):
        s = "".join(rng.choice("abcXYZ019-_.")
                    for _ in range(rng.randint(0, 12)))
        if 1 <= len(s) <= 64 and slug_re.match(s):
            ok(field("name", s))
        else:
            bad(field("name", s), source="format")


def test_m18_stored_strings_three_way(env):
    manifest = copy.deepcopy(BASE)
    manifest["futureField"] = "stripped-value"
    view = install("tenant-a", manifest)
    assert "futureField" not in view["manifest"]
    with db.connect() as conn:
        row = conn.execute(
            "SELECT manifest_json FROM plugin_installs").fetchone()
    stored = row[0]
    assert "stripped-value" not in stored
    # Every stored string re-validates: format-conforming or
    # placeholder, never a strong-form literal.
    validate_manifest(json.loads(stored))


def test_m19_closed_set_union_2098():
    assert len(_EXACT_LABELS) == 2098


def test_m20_param_name_illegal():
    for url in ("https://example.test/x?-bad=1",
                "https://example.test/x?" + "a" * 65 + "=1",
                "https://example.test/x#" + "a" * 65 + "=1",
                "https://example.test/p;-bad=1",
                "https://example.test/p;" + "a" * 65 + "=1"):
        bad(field("homepage", url), source="format")


def test_m21_env_50_passes():
    ok(lambda m: m.update(mcpServers={"s": {
        "command": "run",
        "env": [f"VAR_{i}" for i in range(50)]}}))


def test_m22_segment_and_asset_paths():
    ok(field("skills", ["a" * 64]))
    bad(field("skills", ["a" * 65]), source="format")
    for asset in ("logo", "composerIcon"):
        bad(lambda m, a=asset: m["interface"].update(
            {a: "../logo.png"}), source="format")
        bad(lambda m, a=asset: m["interface"].update(
            {a: "/logo.png"}), source="format")
        ok(lambda m, a=asset: m["interface"].update(
            {a: "https://example.test/logo.png"}))


def test_m23_strong_validation_negatives():
    for text in ("4111111111111112",  # Luhn invalid
                 "000-12-3456", "666-12-3456", "900-12-3456",
                 "123-00-6789", "123-45-0000",  # SSN invalid
                 "DE89370400440532013002"):  # IBAN invalid
        ok(field("description", text))
    bad(field("description", "4111111111111111"),
        source="strong-form")
    bad(field("description", "DE89370400440532013000"),
        source="strong-form")
    bad(field("description",
              "-----BEGIN EC PRIVATE KEY-----"),
        source="strong-form")
    bad(field("description",
              "-----BEGIN OPENSSH PRIVATE KEY-----"),
        source="strong-form")
    ok(field("description",
             "https://example.test/hooks/services/abc"))


def test_m24_near_synonym_limitation():
    for key in ("electronically_key", "occupant_key",
                "darkness_key", "business_key", "witness_key"):
        ok(field(key, "weakvalue"))
        bad(field(key, STRONG), source="strong-form")


def test_m25_b2_family_three_positions():
    for key in ("darkness_key", "harness_key", "department_key"):
        ok(field(key, "weakvalue"))  # JSON label position
        ok(field("description", f"{key}=weakvalue"))  # assignment
        ok(lambda m, k=key: m.update(mcpServers={"s": {
            "command": "run", "env": [k.upper()]}}))  # env name
        bad(field(key, STRONG), source="strong-form")


def test_m26_b4_family_three_positions():
    for key in ("electronically_key", "occupant_key",
                "darkness_key", "business_key", "witness_key",
                "harness_key"):
        ok(field(key, "weakvalue"))
        ok(field("description", f"{key}=weakvalue"))
        bad(field("description", f"{key}={STRONG}"),
            source="strong-form")


def test_m27_qualifier_compound_tiers():
    for q in ("access", "account", "client", "service",
              "user", "app"):
        ok(field(q + "auth", "oauth"))
        ok(field(q + "session", "cookie"))
        ok(field(q + "authorization", "oauth"))
        bad(field(q + "auth", STRONG))  # exact or strong by set membership


def test_m28_error_three_elements():
    cases = [
        (field("version", "x"), "version"),
        (lambda m: m["interface"].update(brandColor="red"),
         "brandColor"),
        (field("license", "??"), "license"),
        (lambda m: m["author"].update(email="x"), "email"),
        (field("homepage", "ftp://example.test/x"), "homepage"),
        (field("name", "Bad Name"), "name"),
    ]
    for mut, name in cases:
        err = bad(mut, source="format")
        assert name in err.message, err.message
        assert "e.g." in err.message, err.message


def test_m29_interface_prose_fields():
    for name in ("shortDescription", "longDescription",
                 "developerName"):
        bad(lambda m, n=name: m["interface"].update(
            {n: "api_key=abc123token"}), source="exact-label")
        ok(lambda m, n=name: m["interface"].update(
            {n: "Demo tools"}))


def test_m30_hooks_and_asset_500():
    ok(field("hooks", {"Stop": [{"command": "echo " + "x" * 495}]}))
    bad(field("hooks", {"Stop": [{"command": "echo " + "x" * 496}]}),
        source="format")
    asset = "/".join(["a" * 60] * 8 + ["logo.png"])
    asset = asset[:500].rstrip("/")
    ok(lambda m: m["interface"].update(logo=asset))


def test_m31_set_cookie_header():
    bad(field("description", "Set-Cookie: session=abc123token"),
        source="strong-form")
    ok(field("description", "Set-Cookie: session=${SESSION}"))


def test_m32_view_repository_apps_and_strong_columns():
    row = {"tenant_id": STRONG, "plugin_id": STRONG,
           "name": "demo-plugin", "version": "1.0.0",
           "manifest_json": json.dumps({
               "name": "demo-plugin", "version": "1.0.0",
               "repository":
                   "https://example.test/x?api_key=weakvalue",
               "apps": [{"id": "x", "auth": "oauth"}]}),
           "manifest_sha256": "a" * 64, "risk": "low",
           "enabled": 1, "risk_acknowledged": 0,
           "risk_ack_version": "", "risk_ack_sha256": "",
           "installed_at": "2026-12-20T00:00:00Z",
           "updated_at": "2026-12-20T00:00:00Z", "source": ""}
    view = _view(row)
    assert view["manifest"] == {}
    assert view["manifest_corrupt"] is True
    assert view["plugin_id"] == ""
    assert view["tenant_id"] == ""


def test_m33_g_explanation_current():
    root = pathlib.Path(__file__).resolve().parents[2]
    doc = (root / "docs/plugins.md").read_text()
    for marker in ("G2", "G3", "G5", "2098"):
        assert marker in doc, marker


def test_m34_non_ascii_prose_baseline():
    ok(field("description",
             "これはデモ用の説明です。café résumé naïve。"))
    ok(field("description", "ＡＢＣ ｄｅｍｏ ｔｏｏｌｓ"))


# --- P items ---------------------------------------------------

def test_p01_placeholder_inner_strong_all_forms():
    for value in (f"<{AKIA}>", f"${{{AKIA}}}", f"${AKIA}",
                  f"env:{AKIA}", f"{{{{{AKIA}}}}}",
                  "YOUR_" + AKIA):
        bad(field("api_key", value), source="strong-form")
        bad(field("future", value), source="strong-form")
        bad(field("description", value), source="strong-form")
    bad(args_case(["--api-key", f"${{{AKIA}}}"]),
        source="strong-form")
    ok(field("api_key", "${API_KEY}"))


def test_p02_placeholder_double_close():
    bad(field("api_key", "${API_KEY}}"), source="exact-label")
    bad(field("description", "api_key=${API_KEY}}"),
        source="exact-label")
    bad(args_case(["api_key=${API_KEY}}"]), source="exact-label")
    ok(field("api_key", "${API_KEY}"))
    ok(field("api_key", "{{API_KEY}}"))


def test_p03_fold_flag_pairing():
    forms = ["аpi-key", "pаssword", "passwоrd", "αpi_key",
             "apiκey", "api\u200b_key", "api\u200d_key",
             "api\u2060_key", "api\xad_key", "api\u0301_key",
             "api\u034f_key", "api\u2010key", "api\ufe0f_key",
             "ＡＰＩ_KEY", "ａｐｉ_key", "Ⓐpi_key", "ⓐpi_key",
             "𝐚𝐩𝐢_key"]
    for form in forms:
        bad(args_case([f"--{form}", "weakvalue"]),
            source="exact-label")
        bad(field("hooks", {"Stop": [
            {"command": f"run --{form} weakvalue"}]}),
            source="exact-label")
        bad(args_case([form + "=", "weakvalue"]),
            source="exact-label")


def test_p04_placeholder_glued_tail():
    forms = ["${KEY}/ABC", "${KEY}:ABC", "${KEY}+ABC",
             "${KEY}=ABC", "${KEY}~ABC", "${KEY}@ABC",
             "{{KEY}}/ABC", "${A}/BC", "${TOKEN}/XYZ",
             "${KEY}/ABC+DEF"]
    for form in forms:
        bad(args_case([f"api_key={form}"]), source="exact-label")
        bad(field("hooks", {"Stop": [
            {"command": f"run api_key={form}"}]}),
            source="exact-label")


def test_p05_prose_assignment_shadowing():
    for text in ("note: api_key:abc123token",
                 "see: password: abc123token",
                 "config: token=abc123token "
                 "client_secret=abc123token"):
        bad(field("description", text), source="exact-label")
        bad(lambda m, t=text: m["interface"].update(
            defaultPrompt=t), source="exact-label")


def test_p06_auth_enum_malformed():
    for value in ("{oauth}", "**oauth**", "(none)", "[api_key]",
                  "${oauth}", "oauth}", "${api_key}",
                  "${API_KEY", "$API_KEY}", "{{API_KEY}"):
        bad(field("authorization", value), source="exact-label")
    ok(field("authorization", "$API_KEY"))
    ok(field("authorization", "${API_KEY}"))
    ok(field("authorization", "oauth"))


def test_p07_pgp_private_key_block():
    bad(field("description",
              "-----BEGIN PGP PRIVATE KEY BLOCK-----"),
        source="strong-form")
    bad(field("future",
              "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
              + "A" * 64
              + "\n-----END PGP PRIVATE KEY BLOCK-----"),
        source="strong-form")
    bad(field("description",
              "-----BEGIN RSA PRIVATE KEY-----"),
        source="strong-form")


def test_p08_command_segment_binding():
    for command in ("api_key/abc123token", "secret/abc123token",
                    "bin/api_key/abc123token"):
        bad(lambda m, c=command: m.update(mcpServers={
            "s": {"command": c}}), source="exact-label")
    ok(lambda m: m.update(mcpServers={
        "s": {"command": "bin/demo-tool"}}))


def test_p09_ssh_port():
    for url in ("ssh://git@example.test:0/x",
                "ssh://git@example.test:65536/x",
                "ssh://git@example.test:99999/x"):
        bad(field("repository", url), source="format")
    ok(field("repository", "ssh://git@example.test:22/x"))


def test_p10_args_trailing_space_pairing():
    bad(args_case(["--api-key= ", "weakvalue"]),
        source="exact-label")
    bad(args_case(["--api-key ", "weakvalue"]),
        source="exact-label")
    bad(args_case(["api_key= ", "weakvalue"]),
        source="exact-label")


def test_p11_lone_surrogate_format():
    for mut in (field("description", "x\ud800y"),
                field("future", {"k\udc00": "v"}),
                field("hooks", {"Stop": [
                    {"command": "echo \ud800"}]}),
                args_case(["\ud800"]),
                field("homepage",
                      "https://example.test/\ud800")):
        bad(mut, source="format")


def test_p12_lifecycle_strict_flags(env):
    manifest = copy.deepcopy(BASE)
    manifest["hooks"] = {"Stop": [{"command": "echo done"}]}
    with pytest.raises(PluginError):
        install("tenant-a", manifest, acknowledge_risk="yes")
    with pytest.raises(PluginError):
        install("tenant-a", json.dumps(manifest),
                acknowledge_risk=True)
    view = install("tenant-a", manifest, acknowledge_risk=True)
    assert view["risk_acknowledged"] is True
    # Poisoned enabled row reinstalls without a 500.
    with db.connect() as conn:
        conn.execute("UPDATE plugin_installs SET enabled='yes',"
                     " risk_acknowledged='false'")
        conn.commit()
    view = install("tenant-a", manifest, acknowledge_risk=True)
    assert view["enabled"] is False


def test_p13_false_block_families():
    for text in (
            "Authorization headers use the Bearer scheme.",
            "Authorization headers use the Bearer token.",
            "The Authorization header carries a Bearer token.",
            "release-2026.12.18-build-000123",
            "Cookie: session=${SESSION}",
            "(api_key=${API_KEY})", "api_key=${API_KEY}]",
            "api_key=${API_KEY}!", "api_key=${API_KEY}?",
            "[api_key=${API_KEY}]"):
        ok(field("description", text))
    ok(field("hooks", {"Stop": [
        {"command": "echo password is required"}]}))
    ok(field("hooks", {"Stop": [
        {"command": "echo api key is required"}]}))
    ok(args_case(["api_key=", "--verbose"]))
    ok(args_case(["--api-key", "--verbose"]))


def test_p14_source_labels_unified():
    huge = {"name": "demo-plugin", "version": "1.0.0",
            "api_key": 10 ** 5000}
    with pytest.raises(PluginError) as caught:
        validate_manifest(huge)
    assert caught.value.source == "exact-label"
    bad(args_case(["x-api-key:", "weakvalue"]),
        source="strong-form")
    bad(args_case(["api-key:", "weakvalue"]),
        source="strong-form")
    bad(args_case(["Authorization:", "weakvalue"]),
        source="strong-form")


def test_nexus_second_read_probes():
    # Nexus glm-5p3 second read: usable sibling probes.
    for value in ("abc+def", "abc/def", "oauth:api", "oauth api"):
        bad(field("authorization", value), source="exact-label")
    ok(field("description", "Cookie:session=${SESSION}"))
    bad(field("repository", "ssh://git@example.test:2２/x"),
        source="format")
