"""Format-whitelist design v2.3 matrix (attempt44).

Expectations are encoded independently from the finalized design
text (seed 32243 disclosed); the generator does not import
production tables/regexes/closed set. Rejection only from
(i) field-format violation, (ii) exact credential label bound to
a literal, (iii) strong-form credential value.
"""
import copy
import random
import re
import time

import pytest

from app.plugins import PluginError, validate_manifest

SEED = 32243
BASE = {"name": "demo-plugin", "version": "1.0.0",
        "description": "Demo", "author": {"name": "zixwei"},
        "skills": ["skills/demo"],
        "mcpServers": {"demo-remote": {"url": "https://example.test/mcp"}},
        "connectors": [{"id": "slack", "auth": "oauth"}],
        "interface": {"displayName": "Demo", "category": "tools"}}


def ok(mut):
    m = copy.deepcopy(BASE)
    mut(m)
    return validate_manifest(m)


def bad(mut):
    m = copy.deepcopy(BASE)
    mut(m)
    with pytest.raises(PluginError):
        validate_manifest(m)


def test_slug_tag_env_boundaries():
    for name in ("a", "a" * 64, "my_plugin", "a-1_b", "123"):
        ok(lambda m, n=name: m.update(name=n))
    for name in ("", "a" * 65, "a.b", "-a", "a-", "a--b", "a__b",
                 "A", "a b", "_a", "a_"):
        bad(lambda m, n=name: m.update(name=n))
    ok(lambda m: m.update(keywords=["a" * 32, "darkness", "harness"]))
    bad(lambda m: m.update(keywords=["a" * 33]))
    bad(lambda m: m.update(keywords=["x"] * 51))
    bad(lambda m: m.update(keywords=["has space"]))
    ok(lambda m: m.update(mcpServers={"x": {
        "command": "npx", "env": ["A" * 64, "DEMO_API_TOKEN"]}}))
    bad(lambda m: m.update(mcpServers={"x": {
        "command": "npx", "env": ["A" * 65]}}))
    bad(lambda m: m.update(mcpServers={"x": {
        "command": "npx", "env": ["API_KEY=leak"]}}))
    bad(lambda m: m.update(mcpServers={"x": {
        "command": "npx", "env": [{"API_KEY": "leak"}]}}))


def test_semver_license_color_email():
    for v in ("0.0.1", "1.0.0-alpha.1", "1.0.0+build"):
        ok(lambda m, v=v: m.update(version=v))
    for v in ("", "1.0", "v1.0.0", "01.0.0", "1.0.0.0"):
        bad(lambda m, v=v: m.update(version=v))
    for lic in ("", "MIT", "Apache-2.0", "(MIT OR Apache-2.0)",
                "GPL-2.0-only WITH Classpath-exception-2.0"):
        ok(lambda m, lic=lic: m.update(license=lic))
    for lic in ("MIT OR", "(MIT", "MIT)", "MIT AND AND Apache-2.0",
                "x" * 101):
        bad(lambda m, lic=lic: m.update(license=lic))
    for c in ("", "#fff", "#FFAA00", "#FFAA0080"):
        ok(lambda m, c=c: m["interface"].update(brandColor=c))
    for c in ("fff", "#ffff", "#ggg", "red"):
        bad(lambda m, c=c: m["interface"].update(brandColor=c))
    ok(lambda m: m["author"].update(email=""))
    ok(lambda m: m["author"].update(email="a@b.co"))
    bad(lambda m: m["author"].update(email="a" * 65 + "@b.co"))
    bad(lambda m: m["author"].update(email="not-an-email"))


def test_url_query_fragment_matrix_path():
    ok(lambda m: m.update(homepage="https://example.test/login?auth=login"))
    ok(lambda m: m.update(homepage="https://example.test/x?ref=docs&page=2"))
    for u in ("https://example.test/x?api_key=leakvalue",
              "https://example.test/x?token[]=leakvalue",
              "https://example.test/x?api.key=leakvalue",
              "https://example.test/cb#access_token=leakvalue",
              "https://example.test/x;sessionid=leakvalue",
              "https://example.test/token/abc123def456",
              "https://user:pass@example.test/",
              "javascript:alert(1)",
              "https://example.test:99999/"):
        bad(lambda m, u=u: m.update(homepage=u))
    ok(lambda m: m.update(homepage="https://example.test/token/required"))
    bad(lambda m: m.update(mcpServers={"x": {
        "url": "http://example.test/mcp"}}))
    ok(lambda m: m.update(repository="git@github.com:you/demo.git"))
    ok(lambda m: m.update(repository="ssh://hg@example.test/repo.git"))


def test_paths_command_args_hooks():
    ok(lambda m: m.update(skills=["./skills/demo", "a/b-c_d.txt"]))
    for p in ("../etc/passwd", "a/../../b", "/abs/path", "a\\b",
              "https://example.test/x", "%2e%2e/etc", "a//b", "./"):
        bad(lambda m, p=p: m.update(skills=[p]))
    for cmd in ("npx", "/usr/bin/npx", "C:\\tools\\npx.exe", "my-tool_1"):
        ok(lambda m, c=cmd: m.update(mcpServers={"x": {"command": c}}))
    for cmd in ("npx -y", "npx;rm", "-npx", "a=b", "https://x.test/npx",
                "../npx", ""):
        bad(lambda m, c=cmd: m.update(mcpServers={"x": {"command": c}}))
    ok(lambda m: m.update(mcpServers={"x": {"command": "npx", "args": [
        "--api-key", "${API_KEY}", "--api-key-file", "/run/secrets/key",
        "-u", "user", "--user", "user:${PASS}"]}}))
    for args in (["--api-key", "leakvalue"], ["--api-key=leakvalue"],
                 ["-u", "user:leakpass"], ["-uuser:leakpass"],
                 ["--pass", "leakpass"],
                 ["-H", "Authorization: Bearer leakvalue123"],
                 ["-HAuthorization: Bearer leakvalue123"],
                 ["--header=Authorization: Bearer leakvalue123"],
                 ["x-api-key:", "leakvalue"],
                 ["Authorization:", "Bearer", "leakvalue123"]):
        bad(lambda m, a=args: m.update(mcpServers={"x": {
            "command": "npx", "args": a}}))
    ok(lambda m: m.update(hooks={"Stop": [{"command": "echo done"}]}))
    bad(lambda m: m.update(hooks={"Stop": [{"command":
                                            "run --api-key leakvalue"}]}))
    bad(lambda m: m.update(hooks={"Stop": [{"command": "API_KEY=leakvalue run"}]}))
    bad(lambda m: m.update(hooks={"Nope": [{"command": "echo"}]}))


def test_prose_token_shape_and_exact_labels():
    ok(lambda m: m.update(description="api key is required for setup"))
    ok(lambda m: m.update(description="token url is https://example.test"))
    ok(lambda m: m.update(description="tenant_key is ordinaryvalue123"))
    for d in ("api key is abc123def456", "password: abc123def456",
              "api_key=abc123def456", "auth: abc123def456",
              "session token: abc123def456"):
        bad(lambda m, d=d: m.update(description=d))
    # descriptive / deformed names bound to weak values pass (limit)
    ok(lambda m: m.update(tenant_key="ordinaryvalue123"))
    ok(lambda m: m.update(apikeyfile="/run/secrets/key"))
    ok(lambda m: m.update(sessiontimeout=30))
    ok(lambda m: m.update(passwords="weakvalue"))
    bad(lambda m: m.update(api_key="weakvalue"))
    bad(lambda m: m.update(_api_key="weakvalue"))
    bad(lambda m: m.update(**{"x-api-key": "weakvalue"}))
    ok(lambda m: m.update(api_key="${API_KEY}"))
    ok(lambda m: m.update(api_key="env:API_KEY"))


def test_auth_session_tiers():
    ok(lambda m: m.update(apiauth="bearer"))
    ok(lambda m: m.update(apiauth="ApiKey"))
    bad(lambda m: m.update(apiauth="weakvalue"))
    bad(lambda m: m.update(apiauthorization="Bearer weakvalue"))
    ok(lambda m: m.update(apiauthorization="bearer"))
    ok(lambda m: m.update(auth="oauth"))
    bad(lambda m: m.update(auth="weakvalue"))
    for v in ("persistent", "cookie-based", "persistent-cookie-mode",
              "session-v2", "Cookie", "Stateless", "true", "off"):
        ok(lambda m, v=v: m.update(authsession=v))
    for v in ("correct-horse-battery", "correct horse battery",
              "abc123", "session-v2x", "cookie-basedx"):
        bad(lambda m, v=v: m.update(authsession=v))


def test_numeric_dict_list():
    for v in (1234, 1e4, 1200, 0.001234, 123.0):
        bad(lambda m, v=v: m.update(password=v))
    for v in (123, 0.5, 999, True, None):
        ok(lambda m, v=v: m.update(password=v))
    bad(lambda m: m.update(credentials={"x": "leak"}))
    bad(lambda m: m.update(credentials={"api_key": "leak"}))
    ok(lambda m: m.update(credentials={"x": 1}))
    bad(lambda m: m.update(token=["leakvalue"]))
    ok(lambda m: m.update(token=["${TOKEN}"]))


def test_raw_layer_and_warnings():
    bad(lambda m: m.update(future={"nested": {"api_key": "leak"}}))
    r = ok(lambda m: m.update(futureField={"note": "hi"}))
    assert any("futureField" in w for w in r["warnings"])
    r = ok(lambda m: m.update(**{"weird name!": 1}))
    assert any("unknown fields ignored: 1" in w for w in r["warnings"])
    deep = cur = {}
    for _ in range(40):
        cur["a"] = {}
        cur = cur["a"]
    bad(lambda m: m.update(future=deep))
    # URL-server args stripped, raw layer still judges
    r = ok(lambda m: m.update(mcpServers={"x": {
        "url": "https://example.test/mcp", "args": ["--verbose"]}}))
    assert "args" not in r["manifest"]["mcpServers"]["x"]
    bad(lambda m: m.update(mcpServers={"x": {
        "url": "https://example.test/mcp",
        "args": ["--api-key", "leakvalue"]}}))
    # apps fully validated even when connectors wins
    bad(lambda m: m.update(apps=[{"id": "Bad Id", "auth": "oauth"}]))


def test_category_prose_and_empty_fields():
    ok(lambda m: m["interface"].update(category="AI Tools & More"))
    bad(lambda m: m["interface"].update(category="x" * 65))
    ok(lambda m: m.update(license="", interface={
        "displayName": "Demo", "category": "tools", "brandColor": ""}))


def test_placeholder_forms_all_contexts():
    # ${} / {{}} / $ placeholder forms pass in prose, prompt,
    # hooks shell and args contexts alike (B-PH-R43 family).
    for form in ("${API_KEY}", "{{API_KEY}}", "$API_KEY"):
        ok(lambda m, f=form: m.update(
            description=f"set api_key={f} please"))
        ok(lambda m, f=form: m["interface"].update(
            defaultPrompt=f"use client_secret={f}"))
        ok(lambda m, f=form: m.update(hooks={
            "Stop": [{"command": f"run api_key={f}"}]}))
        ok(lambda m, f=form: m.update(mcpServers={"x": {
            "command": "npx", "args": [f"--api-key={f}"]}}))
    ok(lambda m: m.update(description='api_key="${API_KEY}"'))
    # placeholder glued to a literal is not a placeholder
    bad(lambda m: m.update(
        description="api_key=${API_KEY}leakvalue123"))
    bad(lambda m: m.update(description="api_key=${api_key}"))
    bad(lambda m: m.update(description="api_key=abc123def456"))


def test_warnings_never_echo_strong_names():
    # Strong-form unknown field names are count-only in warnings;
    # exact-label and ordinary names still echo (B-WARN-R43).
    strong = "sk-" + "a" * 39
    r = ok(lambda m: m.update(**{strong: 1}))
    assert all(strong not in w for w in r["warnings"])
    assert any("unknown fields ignored: 1" in w
               for w in r["warnings"])
    r = ok(lambda m: m.update(**{"ghp_" + "A" * 20: 1}))
    assert all("ghp_" not in w for w in r["warnings"])
    r = ok(lambda m: m.update(api_key="${API_KEY}"))
    assert any("api_key" in w for w in r["warnings"])
    r = ok(lambda m: m.update(futureField=1))
    assert any("futureField" in w for w in r["warnings"])


def test_command_unc_forms_rejected():
    # UNC double-separator prefixes reject in every slash mix;
    # single-slash absolute and drive-letter forms pass
    # (B-CMD-R43, design N8).
    for cmd in ("\\\\server\\share\\npx.exe",
                "//server/share/npx", "\\/server/share/npx",
                "/\\server/share/npx"):
        bad(lambda m, c=cmd: m.update(
            mcpServers={"x": {"command": c}}))
    for cmd in ("/usr/bin/npx", "C:\\tools\\npx.exe", "npx"):
        ok(lambda m, c=cmd: m.update(
            mcpServers={"x": {"command": c}}))


def test_args_trailing_separator_pairs():
    # Empty inline value (trailing = / := / :) pairs with the
    # next element, in args and in hooks shell (B-ARGS-R43).
    for args in (["--api-key=", "banana"],
                 ["--api-key:=", "banana"],
                 ["--api-key:", "banana"],
                 ["-api-key=", "banana"],
                 ["api_key=", "banana"],
                 ["--pass=", "banana"],
                 ["--user=", "user:banana"]):
        bad(lambda m, a=args: m.update(mcpServers={"x": {
            "command": "npx", "args": a}}))
    for args in (["--api-key=", "${API_KEY}"],
                 ["--verbose=", "banana"],
                 ["--api-key=", "--verbose"]):
        ok(lambda m, a=args: m.update(mcpServers={"x": {
            "command": "npx", "args": a}}))
    bad(lambda m: m.update(hooks={
        "Stop": [{"command": "run --api-key= banana"}]}))
    ok(lambda m: m.update(hooks={
        "Stop": [{"command": "run --api-key= ${API_KEY}"}]}))


def test_fixed_point():
    r1 = validate_manifest(copy.deepcopy(BASE))
    r2 = validate_manifest(copy.deepcopy(r1["manifest"]))
    assert r1["manifest"] == r2["manifest"]
    assert r1["sha256"] == r2["sha256"]


# --- closed set, independently encoded from design appendix ---
_QUAL = ("access account admin api auth authentication backup bacnet "
         "bearer bluetooth broadband camera cellular certificate "
         "client cloud cluster confirmation consent csrf database "
         "device domain edge encryption ethernet fiber firewall "
         "gateway gpg group host hotspot id identity insteon internet "
         "jsession kernel lan login lorawan master matter mesh mfa "
         "modbus modem network node oauth otp pass pgp principal "
         "printer private proxy realm recovery refresh reset role "
         "root router safe secret security server ses sess session "
         "sid sigfox signing ssh ssl subnet switch thread ticket tls "
         "totp vault verification verify vpn wake wan webhook wifi "
         "wimax wireless wlan xsrf zigbee zwave").split()
_TAIL = ("key code signature otp totp cookie token secret cert psk "
         "password apikey auth credential credentials mnemonic "
         "passcode passphrase passwd session authorization").split()
_CORE = ("aspsessionid authorization bearer cookie credential "
         "credentials cvc cvv iban jsessionid jwt mnemonic otp pass "
         "passphrase passwd password phpsessid pin psk pwd secret "
         "sess sessid sessionid setcookie sid signature ssn token "
         "totp xapikey").split()
_SUPP = ([q + "key" for q in ("service app application system "
          "organization org project workspace team partner merchant "
          "door entry motion gate lock alarm keypad deadbolt "
          "turnstile invite form").split()]
         + ["xauthtoken", "consumersecret", "appsecret",
            "awssecretaccesskey", "secretaccesskey", "accesskeyid",
            "awsaccesskeyid"])


def test_closed_set_2098():
    labels = {q + t for q in _QUAL for t in _TAIL} | set(_CORE) | set(_SUPP)
    assert len(labels) == 2098, len(labels)
    for label in sorted(labels):
        m = copy.deepcopy(BASE)
        m[label] = "weakvalue"
        if label.endswith("session"):
            m[label] = "correct-horse-battery"
        with pytest.raises(PluginError):
            validate_manifest(m)
        m[label] = "${PLACEHOLDER}"
        validate_manifest(m)


def test_holdout_disjoint_family():
    # Disjoint dimension: random charset mutations of color/email/
    # env-name forms, expectations by independent regexes.
    rng = random.Random(SEED)
    color_re = re.compile(r"^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|"
                          r"[0-9A-Fa-f]{8})$")
    env_re = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
    alphabet = "abcXYZ019#@._-"
    for _ in range(300):
        s = "".join(rng.choice(alphabet)
                    for _ in range(rng.randint(0, 12)))
        m = copy.deepcopy(BASE)
        m["interface"]["brandColor"] = s
        if s == "" or color_re.match(s):
            validate_manifest(m)
        else:
            with pytest.raises(PluginError):
                validate_manifest(m)
        m = copy.deepcopy(BASE)
        m["mcpServers"] = {"x": {"command": "npx", "env": [s]}}
        if env_re.match(s):
            validate_manifest(m)
        else:
            with pytest.raises(PluginError):
                validate_manifest(m)


def test_deletion_grep_proof():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    banned = ["subject" + "_snapshot", "_key_is_" + "credential_name",
              "_NAME" + "_VOCAB", "_DESCRIPTIVE" + "_COMPOUND_HEADS",
              "_fixed_point" + "_candidates"]
    targets = [root / "fleet-kit/app/plugins.py"]
    targets += sorted((root / "fleet-kit/tests").glob("*.py"))
    targets += [root / "fleet-kit/app/routers/plugins.py"]
    for path in targets:
        text = path.read_text()
        for symbol in banned:
            assert symbol not in text, (path, symbol)


def test_performance_worst_cases():
    cases = []
    m = copy.deepcopy(BASE)
    m["description"] = "word " * 100
    cases.append(m)
    m = copy.deepcopy(BASE)
    m["mcpServers"] = {"x": {"command": "npx",
                             "args": ["--flag=value"] * 100}}
    cases.append(m)
    m = copy.deepcopy(BASE)
    m["future"] = {"blob": "a" * 60000}
    cases.append(m)
    for case in cases:
        start = time.perf_counter()
        try:
            validate_manifest(case)
        except PluginError:
            pass
        assert time.perf_counter() - start < 5.0
