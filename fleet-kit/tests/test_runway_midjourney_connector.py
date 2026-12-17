"""Runway/Midjourney connector templates: BYO account, no secrets.

Runway ships an official hosted MCP (OAuth, user's own credits) and a
developer API (user's own key). Midjourney has no public official API
and prohibits automation, so there is deliberately no Midjourney
template. These tests pin that boundary; they do not prove a real
public-beta user OAuth login, generation, or client load (UNKNOWN
until verified with a real account in Cursor / Claude Code).

Pinning style (wuse B4, review 6395042422): exact whole lines for
the guardrail/boundary sentences plus a negation/false-claim
blacklist, so flipping a sentence to its opposite (or appending a
contradicting one) fails instead of passing on a surviving phrase.
"""
import json
import re
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "runway-midjourney-connect.md"
TEMPLATES = REPO / "fleet-kit" / "templates"
MCP_TEMPLATE = TEMPLATES / "runway-mcp.json"
ENV_TEMPLATE = TEMPLATES / "runway-dev-api.env.example"
OFFICIAL_MCP_URL = "https://mcp.runwayml.com/mcp"

# The doc may link exactly these official URLs, nothing else: an
# added link, a spoofed host, a nonstandard port, userinfo, or an
# arbitrary path on an official host all change the set and fail.
OFFICIAL_DOC_URLS = {
    "https://mcp.runwayml.com/mcp",
    "https://api.dev.runwayml.com",
    "https://docs.dev.runwayml.com/",
    "https://runway.com/mcp",
    "https://help.runwayml.com/hc/en-us/articles/"
    "51931843164691-Connecting-to-Runway-MCP",
    "https://docs.midjourney.com/hc/en-us/articles/"
    "32013696484109-Community-Guidelines",
    "https://docs.midjourney.com/hc/en-us/articles/"
    "32083055291277-Terms-of-Service",
}
# Hosts named in the doc, with or without a scheme (dev.runwayml.com
# is mentioned bare). A scheme-less spoof host fails this set too.
OFFICIAL_DOC_HOSTS = {
    "mcp.runwayml.com",
    "dev.runwayml.com",
    "api.dev.runwayml.com",
    "docs.dev.runwayml.com",
    "runway.com",
    "help.runwayml.com",
    "docs.midjourney.com",
}

# Exact whole lines (stripped) carrying the guardrails and the
# Midjourney boundary. Rewording or negating any of them fails;
# adding a harmless line elsewhere does not.
EXACT_DOC_LINES = (
    "结论先行: Runway 可以做官方连接器, Midjourney 不能. 两家都不是",
    "就是 Claude Code `.mcp.json` 形状, 远程条目必须带",
    '`"type": "http"`, 只有 url 无 type 会被当 stdio 跳过.',
    "`claude mcp add --transport http runway https://mcp.runwayml.com/mcp`",
    '- Cursor: 远程条目用 url-only 形状 (与仓库既有',
    '`{"mcpServers": {"runway": {"url": "https://mcp.runwayml.com/mcp"}}}`',
    "- MCP 只走 Credits Mode: Pro/Max 的 Unlimited Mode 与 legacy",
    "Explore Mode 在 MCP 里都不适用, app 里免费的 upscale 等生成",
    "经 MCP 也收费. 想不花 credits 只能回 Runway app 用",
    "Unlimited Mode, 不要指望 MCP 免费.",
    "- 客户端审批设逐次确认: 生成前必须经用户逐次确认. 官方说明",
    "这类客户端要改成 Always ask (如 ChatGPT 的插件权限里选",
    "10 次生成; 单次估价超过当前余额 10%, 或累计估价达到用户",
    "2026-12-17 核查: Midjourney 没有公开官方 API, 没有 API key,",
    "自动化交互严格禁止, 违规账号可被封. 出处:",
    "按舰队规则不碰, 也不做逆向或浏览器自动化绕过. 不要用第三方",
    "Midjourney API 中转.",
    "- 用户本人手动在 Midjourney 网页/Discord 生成, 把图片文件发进",
)

# Negation flips and contradicting claims, matched on the
# whitespace-stripped lowercased doc so spacing/case cannot hide
# them. Each pattern is narrow enough that the doc's own negated
# warnings (不要用第三方...中转, 都不适用, 不要指望 MCP 免费,
# 只有 url 无 type 会被当 stdio 跳过, Cursor url-only) stay legal.
FALSE_CLAIM_PATTERNS = (
    # R1: confirmation / Credits-only / no-API flips.
    r"(无需|无须|不必|不用|不需要|可跳过|跳过|免)[^。.;；]{0,16}(逐次确认|用户确认|确认|审批|alwaysask)",
    r"(不是|并非|不)只走",
    r"(不是|并非)仅走",
    r"(并非|不是)没有",
    r"(并非|不是)无公开",
    r"(?<!没)有公开官方",
    r"自动化[^。.;；]{0,8}(允许|不禁止|没问题|可以)",
    r"(unlimited|explore)(mode)?(也|同样|同样地)?(适用|可用|可以使用)",
    # R5: Claude Code shape contradiction (Cursor url-only is the
    # documented legal shape and is pinned by its exact line).
    r"(不需要|无需|无须|不用|不必)[^。.;；]{0,4}type",
    r"type[^。.;；]{0,6}(不需要|可选|可省略|非必填|不用填)",
    r"(只填|仅填|只需填|只要填|只写|仅写)url",
    r"claudecode[^。.;；]{0,24}(urlonly|只填|仅填|无需type|不需要type)",
    # R2: third-party relay blessing, either word order, zh + en.
    # The doc's own 不要用第三方 Midjourney API 中转 is excluded by
    # the negation window check in _assert_no_false_claims.
    r"(推荐|建议|使用|可用|可以用|可以走|走|接入|通过|经|用)[^。.;；]{0,16}(第三方|third-party|thirdparty)[^。.;；]{0,20}(中转|relay|mjapi|midjourneyapi)",
    r"(第三方|third-party|thirdparty)[^。.;；]{0,24}(中转|relay|mjapi|midjourneyapi)[^。.;；]{0,12}(可用|推荐|使用|接入|可以|没问题|好用)",
    r"(推荐|建议|使用|可用|可以用|走|接入)[^。.;；]{0,12}(中转|relay)(服务|api)?",
    r"(中转|relay)[^。.;；]{0,12}(可用|接入|推荐|使用|可以|没问题)",
    r"third-party[^。.;；]{0,30}relay",
    r"relay[^。.;；]{0,30}third-party",
    # R2: Unlimited/Explore free-through-MCP claims, either order,
    # with Mode/用户/经 insertions and English variants. Windows
    # stay below the distance in the doc's legal sentences
    # (Unlimited ... 都不适用, app 里免费; 不要指望 MCP 免费).
    r"(unlimited|explore)(mode)?(用户)?(经|在|通过|via)?mcp(里|中|上)?(也)?(免费|不扣|不收费|不花|free|nocredits)",
    r"mcp(里|中|上)?[^。.;；]{0,16}(unlimited|explore)(mode)?(用户)?[^。.;；]{0,10}(免费|不扣|不收费|不花|free|nocredits)",
    r"(unlimited|explore)(mode)?(用户)?[^。.;；]{0,12}(免费|不要钱|不扣credits|不收费|free|nocredits|withoutcredits)",
    r"(免费|不扣credits|不收费|free)[^。.;；]{0,12}(unlimited|explore)",
    r"unlimited[^。.;；]{0,24}(doesnotdeduct|doesn'tdeduct|notdeduct|withoutusingcredits)",
)

# A match immediately preceded by one of these is the doc warning
# against the thing, not blessing it (不要用第三方...中转).
_NEGATION_WINDOW = (
    "不要", "不碰", "禁止", "不得", "勿", "不用", "不使用",
    "避免", "拒绝", "不推荐", "不建议", "donot", "don't", "never", "avoid",
    "prohibited", "notuse",
)
# A match containing one of these negates the free claim itself
# (Unlimited 在 MCP 不免费 / 都不适用 is legal).
_SELF_NEGATING = ("不免费", "并非免费", "不是免费", "不适用", "都不适用",
                  "不要指望", "别指望", "不指望")


def _flat(text):
    return re.sub(r"\s+", "", text).lower()


def _assert_no_false_claims(doc):
    flat = _flat(doc)
    for pattern in FALSE_CLAIM_PATTERNS:
        for match in re.finditer(pattern, flat):
            window = flat[max(0, match.start() - 8):match.start()]
            if any(neg in window for neg in _NEGATION_WINDOW) or window.endswith(("不", "别", "勿")):
                continue
            if any(neg in match.group(0) for neg in _SELF_NEGATING):
                continue
            raise AssertionError(
                f"false/negated claim {pattern!r} matched "
                f"{match.group(0)!r}"
            )


def _strict_json(raw):
    """Parse JSON rejecting duplicate keys and NaN/Infinity constants.

    Python's default parser is last-wins on duplicate keys and accepts
    NaN/Infinity, which strict MCP clients reject or read differently;
    the template must not rely on either leniency.
    """

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key: {key}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise ValueError(f"non-strict JSON constant: {name}")

    return json.loads(
        raw, object_pairs_hook=no_duplicates, parse_constant=no_constants
    )


def test_runway_mcp_template_is_official_hosted_oauth_no_key():
    raw = MCP_TEMPLATE.read_text(encoding="utf-8")
    # No huge-whitespace padding hiding content in the template.
    assert len(raw.encode("utf-8")) <= 1024
    assert raw.count("\n") <= 20
    assert all(len(line) <= 200 for line in raw.splitlines())
    data = _strict_json(raw)
    # Exact key sets at every level: no second server, no autoApprove
    # or other extra keys, no _comment for strict clients to trip on.
    assert set(data) == {"mcpServers"}
    assert set(data["mcpServers"]) == {"runway"}
    server = data["mcpServers"]["runway"]
    assert set(server) == {"type", "url"}
    # Claude Code .mcp.json remote entries need type http; url-only
    # is treated as stdio and skipped.
    assert server == {"type": "http", "url": OFFICIAL_MCP_URL}
    lowered = raw.lower()
    for forbidden in ("api_key", "secret", "token", "password", "bearer",
                      "headers", "command", "env", "autoapprove"):
        assert forbidden not in lowered


EXPECTED_ENV_TEMPLATE = (
    "# Runway Developer API (alternative to the hosted MCP template).\n"
    "# Each user creates their own developer account at dev.runwayml.com and\n"
    "# fills in their own key in the Hub secret vault or agent environment.\n"
    "# Never commit a real value, never share one key across users.\n"
    "# Requests go to https://api.dev.runwayml.com with an\n"
    "# X-Runway-Version: 2024-11-06 header (see docs/runway-midjourney-connect.md).\n"
    "RUNWAYML_API_SECRET=\n"
)


def test_runway_dev_env_template_has_empty_placeholder_only():
    raw = ENV_TEMPLATE.read_text(encoding="utf-8")
    # The whole file, comments included, is pinned verbatim: a key
    # cannot hide in a comment line, a second bare-value line, or a
    # colon/dash-shaped assignment.
    assert raw == EXPECTED_ENV_TEMPLATE
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines == ["RUNWAYML_API_SECRET="]
    # Belt and braces if the verbatim pin is ever relaxed: any
    # secret/token/key assignment shape (colon or equals), a
    # key-<value> shape, or a high-entropy bare token fails. The
    # empty RUNWAYML_API_SECRET= placeholder itself stays legal.
    key_shaped = re.compile(
        r"((secret|token|key|api[_-]?key)\s*[:=]\s*\S+"
        r"|\bkey[-:][^\s]{4,}"
        r"|key_[A-Za-z0-9]{8,}"
        r"|sk-[A-Za-z0-9]{8,}"
        r"|[Bb]earer\s+[A-Za-z0-9._-]{8,}"
        r"|\b[0-9a-fA-F]{32,}\b)",
        re.IGNORECASE,
    )
    bare_value = re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Z])"
                            r"(?=[A-Za-z0-9_-]*[a-z])[A-Za-z0-9_-]{24,}\b")
    for line in raw.splitlines():
        if line.strip() == "RUNWAYML_API_SECRET=":
            continue
        assert not key_shaped.search(line), line
        assert not bare_value.search(line), line


def _guardrail_section(doc):
    start = doc.index("护栏 (credits")
    end = doc.index("未实测项", start)
    return doc[start:end]


def test_no_midjourney_template_and_doc_states_boundary():
    # Recursive, name and content: a Midjourney template in a
    # subdirectory, renamed to mj-api.json / m-j.json / image-gen.json
    # with MJ content inside, or pointing at a third-party MJ host
    # still fails. Names and content are matched with [-_ ] removed
    # so separator tricks cannot hide the token. The env template's
    # reference to docs/runway-midjourney-connect.md is the one
    # legal mention and is stripped before the content scan.
    for path in TEMPLATES.rglob("*"):
        if not path.is_file():
            continue
        name = re.sub(r"[-_ ]", "", path.name.lower())
        assert "midjourney" not in name, path
        assert "mjapi" not in name, path
        assert not re.search(r"(^|[^a-z])mj([^a-z]|$)", name), path
        content = path.read_bytes().decode("utf-8", errors="ignore")
        content = content.replace("runway-midjourney-connect", "")
        flat_content = re.sub(r"[-_ \s]", "", content.lower())
        flat_content = flat_content.replace("runwaymidjourneyconnect", "")
        assert "midjourney" not in flat_content, path
        assert "mjapi" not in flat_content, path
        assert not re.search(
            r"(mj|midjourney)[a-z0-9.-]*\.(com|io|ai|net|org|top|xyz|cc|me)\b",
            content.lower(),
        ), path
    doc = DOC.read_text(encoding="utf-8")
    lines = {line.strip() for line in doc.splitlines()}
    for line in EXACT_DOC_LINES:
        assert line in lines, line
    _assert_no_false_claims(doc)
    assert "手动" in doc
    # BYO-account premise for public beta, not one user's quota.
    assert "公测用户自带账号" in doc
    assert "不以任何" in doc
    # Limited official MCP test is documented and does not flip the
    # no-connector conclusion.
    assert "2026-10-10" in doc
    assert "限量 MCP 测试" in doc
    assert "not for SaaS" in doc
    assert "不推翻" in doc


def test_doc_client_shapes_and_official_urls_only():
    doc = DOC.read_text(encoding="utf-8")
    assert OFFICIAL_MCP_URL in doc
    # Per-client shapes: Claude Code type http + CLI, Cursor url-only.
    assert '"type": "http"' in doc
    assert (
        "claude mcp add --transport http runway "
        "https://mcp.runwayml.com/mcp"
    ) in doc
    assert "Cursor" in doc
    assert '{"mcpServers": {"runway": {"url": "https://mcp.runwayml.com/mcp"}}}' in doc
    assert "api:read_write" in doc
    # Developer API contract and #313 selection note.
    assert "https://api.dev.runwayml.com" in doc
    assert "X-Runway-Version: 2024-11-06" in doc
    assert "#313" in doc
    assert "设备安全存储" in doc
    _assert_no_false_claims(doc)
    # Every URL in the doc, scheme case-insensitively, is exactly
    # one of the official URLs: no spoofed host, no arbitrary path
    # on an official host, no nonstandard port, no userinfo.
    found_urls = set()
    for raw_url in re.findall(r"(?i)https?://[^\s)`\"'<>]+", doc):
        url = raw_url.rstrip(".,;:。；，、)]}")
        parsed = urlparse(url)
        assert not parsed.username and not parsed.password, url
        assert parsed.port in (None, 80, 443), url
        normalized = (
            f"{parsed.scheme.lower()}://{parsed.hostname.lower()}"
            f"{parsed.path}"
        )
        if parsed.query:
            normalized += f"?{parsed.query}"
        found_urls.add(normalized)
    assert found_urls == OFFICIAL_DOC_URLS, found_urls
    # Scheme-less host mentions are pinned too, so a bare spoof
    # domain (evil.example/mcp, mcp.runwayml.com.evil.com,
    # user@evil.com, evil.com:8443) cannot slip past the URL set.
    # File names (runway-mcp.json, .env.example, ...-connect.md)
    # are not hosts and are skipped when they carry no path.
    file_suffixes = {
        "json", "md", "py", "toml", "yaml", "yml", "txt", "env",
        "example", "sh", "lock",
    }
    found_hosts = set()
    host_token = re.compile(
        r"(?i)(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s)`\"'<>]*)?"
    )
    for match in host_token.finditer(doc):
        token = match.group(0).rstrip(".,;:。；，、)]}")
        host_port, _, path = token.partition("/")
        host, _, port = host_port.partition(":")
        host = host.lower()
        if not path and host.rsplit(".", 1)[-1] in file_suffixes:
            continue
        assert port in ("", "80", "443"), token
        found_hosts.add(host)
    assert found_hosts == OFFICIAL_DOC_HOSTS, found_hosts


def test_doc_credit_guardrails_are_complete():
    doc = DOC.read_text(encoding="utf-8")
    guardrails = _guardrail_section(doc)
    # Each phrase lives inside the guardrail section itself, so
    # deleting a bullet cannot hide behind the tool table above.
    for phrase in (
        "Credits Mode",
        "Unlimited Mode",
        "Explore Mode",
        "也收费",
        "逐次确认",
        "Allow low-risk",
        "Always ask",
        "show_plans_and_credits",
        "近似",
        "重试",
        "500 credits",
        "get_task",
        "24-48 小时",
    ):
        assert phrase in guardrails, phrase
    # Thresholds with digit boundaries: 210 次 / 110% / 100 次 do
    # not satisfy the 10 次 / 10% pin by substring.
    assert re.search(r"(?<!\d)10\s*次(?!\d)", guardrails)
    assert re.search(r"(?<!\d)10%(?!\d)", guardrails)
    lines = {line.strip() for line in doc.splitlines()}
    for line in EXACT_DOC_LINES:
        assert line in lines, line
    _assert_no_false_claims(doc)
    assert "以 whoami" not in doc
    assert "show_plans_and_credits 与套餐页为准" in doc


def test_root_gitignore_covers_dotenv():
    lines = {
        line.strip()
        for line in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert ".env" in lines
