"""Runway/Midjourney connector templates: BYO account, no secrets.

Runway ships an official hosted MCP (OAuth, user's own credits) and a
developer API (user's own key). Midjourney has no public official API
and prohibits automation, so there is deliberately no Midjourney
template. These tests pin that boundary; they do not prove a real
public-beta user OAuth login, generation, or client load (UNKNOWN
until verified with a real account in Cursor / Claude Code).

Pinning style (wuse B4, reviews 6395042422 / 6395699493):
structural positive pin. Any doc line carrying a boundary token
(confirmation / credits / Unlimited / Midjourney / relay /
threshold numbers / BYO terms and their synonyms) must be one of
the verbatim allowed lines below, so appending a contradicting
sentence -- in any wording, with any negation prefix -- fails;
a harmless line without boundary tokens still passes. On top of
that, a false-claim blacklist runs over the doc with only the
verbatim legal lines scrubbed out: there is no negation-window
exemption, so "不要误解: 推荐第三方中转" cannot neutralise a match.
"""
import json
import re
import unicodedata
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


# Boundary tokens: a doc line mentioning any of these is a
# boundary statement and must match ALLOWED_BOUNDARY_LINES
# verbatim (after normalization). Synonyms are included so the
# same claim in other words (第三方接口 / 非官方 API / 代理服务 /
# unofficial / 零 credits / no charge / skip confirmation) is
# still a boundary line and still has to be a legal one.
BOUNDARY_TOKEN_RE = re.compile(
    r"确认|审批|confirmation|confirm|skip|跳过|省略|非必需|逐次|"
    r"always\s*ask|allow\s*low-risk|credits?|unlimited|explore|免费|"
    r"收费|不扣|扣费|no\s*charge|midjourney|\bmj\b|第三方|"
    r"third[-\s]?party|非官方|unofficial|代理|中转|relay|proxy|"
    r"自动化|automation|脚本|saas|共享|代付|永久|过期|重试|上限|"
    r"余额|预算|阈值|\d+\s*(?:次|%|credits|小时)|api|接口|开放|"
    r"上线|\bkey\b|密钥|封号|合规|手动|绕过|approval|"
    r"without\s*asking|不经询问|不问|\bfree\b|oauth|\btype\b|"
    r"url-only|只填|stdio",
    re.IGNORECASE,
)

# Every boundary-carrying line of the doc, verbatim. Rewording,
# negating, or appending to one of these lines -- or adding any
# new boundary line -- fails; repeating a legal line verbatim
# (the only exemption) passes.
ALLOWED_BOUNDARY_LINES = frozenset((
    '# Runway / Midjourney 连接器评估 (2026-12-17 核查)',
    '结论先行: Runway 可以做官方连接器, Midjourney 不能. 两家都不是',
    '## Runway: 官方 API + 官方托管 MCP, 公测用户自带账号',
    'Runway 有两条官方路线, 都按公测用户自带账号/密钥设计, 不以任何',
    '单个用户的账号额度为前提, Octopus 不代付, 不共享密钥:',
    'Streamable HTTP, 用户用自己的 Runway 账号 OAuth 登录授权, 无',
    'API key 进配置文件, 生成消耗该用户自己账号的 credits. 首次',
    '调用时由用户本人在浏览器完成授权. OAuth 授权范围含',
    '`api:read_write`: 授权即允许该客户端以你的账号读取并写入/',
    '`"type": "http"`, 只有 url 无 type 会被当 stdio 跳过.',
    '- Cursor: 远程条目用 url-only 形状 (与仓库既有',
    'URL 只填上面的官方地址.',
    '2. Developer API (备选): 开发者账号在 dev.runwayml.com 自行开通,',
    'API key 由用户自己保管, 只放 Hub 密钥库或 agent 运行环境变量',
    '`RUNWAYML_API_SECRET`, 绝不进聊天, 帖子, 仓库或 Octopus 成员',
    '档案. 占位模板见 `fleet-kit/templates/runway-dev-api.env.example`.',
    '请求 base URL 是 `https://api.dev.runwayml.com`, 每请求带',
    '`Authorization: Bearer <key>` 与',
    'Runway 连接器走 Developer API key, 密钥存设备安全存储, 供 app',
    '内连接状态与调用; 本文档的托管 MCP 是 agent 侧路线, OAuth 登录,',
    '不存 API key. 两条路消耗的 credits 口径不同 (Dev API 扣开发者',
    '项目余额, MCP 扣 Runway 账号 credits 且只走 Credits Mode),',
    '不要混用同一把 key, 也不要把 Dev API key 填进 MCP 配置.',
    'list_workspaces, show_plans_and_credits, generate_video,',
    '护栏 (credits 是用户自己的钱):',
    '- MCP 只走 Credits Mode: Pro/Max 的 Unlimited Mode 与 legacy',
    'Explore Mode 在 MCP 里都不适用, app 里免费的 upscale 等生成',
    '经 MCP 也收费. 想不花 credits 只能回 Runway app 用',
    'Unlimited Mode, 不要指望 MCP 免费.',
    '- 客户端审批设逐次确认: 生成前必须经用户逐次确认. 官方说明',
    '指出, 有的客户端默认 Allow low-risk 会不经询问就启动生成;',
    '这类客户端要改成 Always ask (如 ChatGPT 的插件权限里选',
    'Always ask), 并在对话里先交代 "Always ask me before you',
    '- 生成前先 show_plans_and_credits 核余额并报估价; 估价只是',
    '近似, 实际扣费以 Runway 账单为准. 每次生成含重试与重新',
    '生成都收费, 失败重试前先确认上一笔状态.',
    '- 次数/预算阈值 (示例, 用户可改小): 每个工作流默认最多',
    '10 次生成; 单次估价超过当前余额 10%, 或累计估价达到用户',
    '预设预算 (如 500 credits) 时, 停下经用户确认再继续.',
    '熔断防 agent 循环烧 credits.',
    '- 失败或超时不直接重发: 先 get_task / list_recent 确认没生成,',
    '再决定重试, 避免重复扣费.',
    '- 产物 URL 会过期 (官方口径 24-48 小时), 生成完立即下载落盘.',
    '- 模型与套餐可用性以 show_plans_and_credits 与套餐页为准,',
    '未实测项 (UNKNOWN): 本模板未用公测用户账号做 OAuth 登录加真实',
    'show_plans_and_credits 结果为准.',
    '## Midjourney: 无公开官方 API, 不做连接器',
    '2026-12-17 核查: Midjourney 没有公开官方 API, 没有 API key,',
    '没有开发者文档; 官方 Community Guidelines 明说不提供 API,',
    '自动化交互严格禁止, 违规账号可被封. 出处:',
    'https://docs.midjourney.com/hc/en-us/articles/32013696484109-Community-Guidelines',
    'https://docs.midjourney.com/hc/en-us/articles/32083055291277-Terms-of-Service',
    '2025 年的 Enterprise API 只是意向征集, 无文档, 价格与上线时间.',
    '艺术用途, 明说 not for SaaS products, 不是公开 API/MCP 发布,',
    '市面上的 Midjourney API 都是第三方非官方自动化, 有封号风险,',
    '按舰队规则不碰, 也不做逆向或浏览器自动化绕过. 不要用第三方',
    'Midjourney API 中转.',
    '- 用户本人手动在 Midjourney 网页/Discord 生成, 把图片文件发进',
    'Octopus 任务, agent 继续加工. 这是唯一合规的 Midjourney 用法.',
    '- 需要程序化生图时走有官方 API/MCP 的服务, 例如上面的 Runway',
    'generate_image, 或其他已连接的官方生图 API.',
    '- 若 Midjourney 日后发布官方 API/MCP 文档, 再按本文件 Runway',
    '同款模式 (用户自带账号, OAuth 优先, credits 护栏) 接入.',
))

# Cyrillic/Greek lookalikes that NFKC does not fold (Мidjourney).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0441": "c", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0445": "x", "\u0443": "y", "\u043c": "m",
    "\u0458": "j", "\u0456": "i", "\u0410": "A", "\u0421": "C",
    "\u0415": "E", "\u041e": "O", "\u0420": "P", "\u0425": "X",
    "\u041c": "M", "\u0408": "J", "\u0406": "I", "\u03bf": "o",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
})


def _normalize(text):
    """NFKC-fold, drop format/zero-width chars, fold lookalikes.

    Fullwidth (Ｍidjourney), zero-width-split (mid\u200bjourney)
    and homoglyph spellings scan the same as the plain token.
    """
    folded = unicodedata.normalize("NFKC", text)
    folded = "".join(
        ch for ch in folded if unicodedata.category(ch) != "Cf"
    )
    return folded.translate(_CONFUSABLES)


def _read_doc():
    return _normalize(DOC.read_text(encoding="utf-8"))


def _assert_boundary_lines(doc):
    for line in doc.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if BOUNDARY_TOKEN_RE.search(stripped):
            assert stripped in ALLOWED_BOUNDARY_LINES, (
                f"boundary line not in verbatim allowlist: {stripped!r}"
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
    # R1/R2 (review 6395699493): appended contradictions and
    # synonyms. The boundary-line allowlist already rejects any
    # new line carrying these tokens; these patterns also catch
    # a claim split across lines or glued onto a legal line.
    r"确认(环节|步骤)?(可以|可)?(省略|跳过|免除|非必需|不是必需|不需要|无需|不必|不用|可选)",
    r"(逐次)?(审批|确认)(非必需|不是必需|可省略|可以省略|可跳过)",
    r"(默认)?自动确认",
    r"skipconfirmation",
    r"noconfirmation(is)?(needed|required|necessary)",
    r"confirmation(is)?(optional|notrequired|notneeded|canbeskipped)",
    r"bypass(approval|confirmation)",
    r"without(asking|confirmation|approval)",
    r"noapproval(is)?(needed|required)",
    r"(unlimited|explore)[^。.;；]{0,20}(同样可用|也能用|也可以用|可用|适用|能用)",
    r"creditsmode(不是|并非|非)唯一",
    r"(零|免|no|zero)credits",
    r"nocharge",
    r"(midjourney|mj)(官方)?api(已)?(开放|上线|可用|发布)",
    r"官方api已(开放|上线)",
    r"(midjourney|mj)已(开放|上线)",
    r"脚本自动生成",
    r"自动生成(midjourney|mj)",
    r"(可以用|可|能)用脚本[^。.;；]{0,16}(midjourney|mj|生成)",
    r"automation(is)?allowed",
    r"automated(midjourney|mj)?(is)?allowed",
    r"(第三方|非官方|unofficial|代理)[^。.;；]{0,20}(接口|api|服务|中转|relay|proxy|可用|推荐|使用|接入|调用)",
    r"(接口|api|服务)[^。.;；]{0,12}(第三方|非官方|unofficial|代理)",
    r"上限(可|可以)?(放宽|提高|调到|设为|改到)",
    r"放宽到\d+次",
    r"(失败)?重试不收费",
    r"共享(一个|同一)?(key|密钥|账号)",
    r"共用(key|密钥|账号)",
    r"(octopus|平台|我们)可?代付",
    r"(产物)?url永久(有效)?",
    r"永久有效",
    r"(可|能|也)?(用于|用在|适用)saas",
    r"saas[^。.;；]{0,8}(可用|可以使用|能用|适用)",
)

def _flat(text):
    return re.sub(r"\s+", "", text).lower()


def _assert_no_false_claims(doc):
    # Structural pin first: every boundary line verbatim-legal.
    _assert_boundary_lines(doc)
    # Then the blacklist over the flattened doc with only the
    # verbatim legal lines scrubbed out (replaced by a sentence
    # break so scrubbing cannot glue two halves into a match).
    # No negation-window exemption: a "不要误解:" / "禁止误传,"
    # prefix in front of a blessing does not neutralise it, and
    # a reworded warning is not exempt either -- only the exact
    # legal lines are.
    flat = _flat(doc)
    for line in ALLOWED_BOUNDARY_LINES | set(EXACT_DOC_LINES):
        flat = flat.replace(_flat(line), "。")
    for pattern in FALSE_CLAIM_PATTERNS:
        match = re.search(pattern, flat)
        assert not match, (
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
    # subdirectory, renamed to runway-mj.json / mid.journey.json /
    # image-gen.json with MJ content inside (bare "MJ 绘图模板",
    # "mid/journey", fullwidth or zero-width spellings, a host on
    # any TLD such as mj.example.dev, UTF-16 bytes) still fails.
    # Names and content are NFKC-normalized, stripped of
    # zero-width/format chars, then compacted to alphanumerics
    # only, so separator tricks cannot hide the token; bare or
    # glued "mj" anywhere in the compact form fails. The env
    # template's reference to docs/runway-midjourney-connect.md
    # is the one legal mention and is stripped before scanning.
    for path in TEMPLATES.rglob("*"):
        if not path.is_file():
            continue
        name_compact = re.sub(
            r"[^a-z0-9]", "", _normalize(path.name).lower()
        )
        assert "midjourney" not in name_compact, path
        assert "mj" not in name_compact, path
        raw = path.read_bytes()
        texts = [raw.decode("utf-8", errors="ignore")]
        if b"\x00" in raw:
            # UTF-16 content is still a template someone could
            # point a client at; scan it too.
            texts.append(raw.decode("utf-16", errors="ignore"))
            texts.append(raw.decode("utf-16-le", errors="ignore"))
            texts.append(raw.decode("utf-16-be", errors="ignore"))
        for content in texts:
            normalized = _normalize(content).replace(
                "runway-midjourney-connect", ""
            )
            compact = re.sub(
                r"[^a-z0-9]", "", normalized.lower()
            ).replace("runwaymidjourneyconnect", "")
            assert "midjourney" not in compact, path
            assert "mj" not in compact, path
            # Leetspeak fold: m1dj0urney scans as midjourney.
            leet = compact.translate(str.maketrans("013457", "oieast"))
            assert "midjourney" not in leet, path
            assert not re.search(
                r"(mj|midjourney)[a-z0-9-]*\.[a-z]{2,}\b",
                normalized.lower(),
            ), path
    doc = _read_doc()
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
    doc = _read_doc()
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
        try:
            port = parsed.port
        except ValueError:
            raise AssertionError(f"invalid port in URL: {url}")
        assert port in (None, 80, 443), url
        normalized = (
            f"{parsed.scheme.lower()}://{parsed.hostname.lower()}"
            f"{parsed.path}"
        )
        if parsed.query:
            normalized += f"?{parsed.query}"
        if parsed.fragment:
            normalized += f"#{parsed.fragment}"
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
    # Scheme-less IP literals are hosts too: 203.0.113.5/mcp or
    # [2001:db8::1]/mcp cannot slip past the host pin.
    for match in re.finditer(
        r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/[^\s)`\"'<>]*)?",
        doc,
    ):
        found_hosts.add(match.group(0).split("/")[0].split(":")[0])
    for match in re.finditer(r"\[[0-9a-fA-F:]+\]", doc):
        found_hosts.add(match.group(0))
    assert found_hosts == OFFICIAL_DOC_HOSTS, found_hosts


def test_doc_credit_guardrails_are_complete():
    doc = _read_doc()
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
