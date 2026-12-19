"""Runway/Midjourney connector templates: BYO account, no secrets.

Runway ships an official hosted MCP (OAuth, user's own credits) and a
developer API (user's own key). Midjourney has no public official API
and prohibits automation, so there is deliberately no Midjourney
template. These tests pin that boundary; they do not prove a real
public-beta user OAuth login, generation, or client load (UNKNOWN
until verified with a real account in Cursor / Claude Code).

Caliber (owner ruling A, 2026-12-18; wuse propagation comment
7850272299): blockers are only strong-form escapes, explicit
binding escapes, legal-baseline false-blocks and performance
regressions. Descriptive / conceptual ambiguity passes and is
recorded as a known limitation; enumeration wordlists, stem
inventories, segmentation and coinage predicates no longer
decide admission and were deleted rather than expanded.

What remains structural: the doc is a dated evaluation snapshot
whose non-empty lines must equal EXPECTED_DOC_LINES exactly
(any appended, reworded, deleted or reordered line fails and
must update the pin in the same reviewed PR), the official
URL/host sets are pinned, and the two Runway templates are
pinned in shape. The template scan is two layers only: strong
form (exact brand token in its unambiguous spellings, the
standalone mj token, known vendor credential shapes, encoded
payloads decoding to the exact token) and explicit binding
(binding field / identifier / host / path component naming the
brand). Descriptive fields (note / description / comment /
account_ref) are not binding fields.
"""
import base64
import binascii
import functools
import html
import json
import math
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse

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


EXPECTED_DOC_LINES = (
    '# Runway / Midjourney 连接器评估 (2026-12-17 核查)',
    '结论先行: Runway 可以做官方连接器, Midjourney 不能. 两家都不是',
    'agent 本体 (没有可带入的用户历史会话与任务通道), 所以都不做',
    'Octopus 成员, 只按工具连接器处理: Octopus 里的 agent 调用它生成',
    '媒体, 身份与任务仍在 Octopus.',
    '## Runway: 官方 API + 官方托管 MCP, 公测用户自带账号',
    'Runway 有两条官方路线, 都按公测用户自带账号/密钥设计, 不以任何',
    '单个用户的账号额度为前提, Octopus 不代付, 不共享密钥:',
    '1. 托管 MCP (首选, agent 侧): `https://mcp.runwayml.com/mcp`,',
    'Streamable HTTP, 用户用自己的 Runway 账号 OAuth 登录授权, 无',
    'API key 进配置文件, 生成消耗该用户自己账号的 credits. 首次',
    '调用时由用户本人在浏览器完成授权. OAuth 授权范围含',
    '`api:read_write`: 授权即允许该客户端以你的账号读取并写入/',
    '生成, 只在你信任的客户端里授权, 不用时在 Runway 账号里撤销.',
    '分客户端加法 (不要把一种形状套到所有客户端):',
    '- Claude Code: 模板 `fleet-kit/templates/runway-mcp.json`',
    '就是 Claude Code `.mcp.json` 形状, 远程条目必须带',
    '`"type": "http"`, 只有 url 无 type 会被当 stdio 跳过.',
    '也可以用命令添加:',
    '`claude mcp add --transport http runway https://mcp.runwayml.com/mcp`',
    '- Cursor: 远程条目用 url-only 形状 (与仓库既有',
    '`fleet-kit/templates/cursor-mcp-remote.json` 同形状):',
    '`{"mcpServers": {"runway": {"url": "https://mcp.runwayml.com/mcp"}}}`',
    '- 其他 MCP 客户端: 按该客户端文档选 Streamable HTTP 传输,',
    'URL 只填上面的官方地址.',
    '2. Developer API (备选): 开发者账号在 dev.runwayml.com 自行开通,',
    'API key 由用户自己保管, 只放 Hub 密钥库或 agent 运行环境变量',
    '`RUNWAYML_API_SECRET`, 绝不进聊天, 帖子, 仓库或 Octopus 成员',
    '档案. 占位模板见 `fleet-kit/templates/runway-dev-api.env.example`.',
    '请求 base URL 是 `https://api.dev.runwayml.com`, 每请求带',
    '`Authorization: Bearer <key>` 与',
    '`X-Runway-Version: 2024-11-06` 两个头.',
    '官方文档: https://docs.dev.runwayml.com/ , MCP 产品页:',
    'https://runway.com/mcp , MCP 官方说明:',
    'https://help.runwayml.com/hc/en-us/articles/51931843164691-Connecting-to-Runway-MCP',
    '选型说明 (与并行 PR #313 的口径对齐): Octopus app 目录里的',
    'Runway 连接器走 Developer API key, 密钥存设备安全存储, 供 app',
    '内连接状态与调用; 本文档的托管 MCP 是 agent 侧路线, OAuth 登录,',
    '不存 API key. 两条路消耗的 credits 口径不同 (Dev API 扣开发者',
    '项目余额, MCP 扣 Runway 账号 credits 且只走 Credits Mode),',
    '不要混用同一把 key, 也不要把 Dev API key 填进 MCP 配置.',
    '工具面 (以连接后 list-tools 实时枚举为准, 不写死): whoami,',
    'list_workspaces, show_plans_and_credits, generate_video,',
    'generate_image, edit_video, upscale, generate_speech/music,',
    'get_task 等. 生成是异步任务, 先 get_task 查状态再报成功.',
    '护栏 (credits 是用户自己的钱):',
    '- MCP 只走 Credits Mode: Pro/Max 的 Unlimited Mode 与 legacy',
    'Explore Mode 在 MCP 里都不适用, app 里免费的 upscale 等生成',
    '经 MCP 也收费. 想不花 credits 只能回 Runway app 用',
    'Unlimited Mode, 不要指望 MCP 免费.',
    '- 客户端审批设逐次确认: 生成前必须经用户逐次确认. 官方说明',
    '指出, 有的客户端默认 Allow low-risk 会不经询问就启动生成;',
    '这类客户端要改成 Always ask (如 ChatGPT 的插件权限里选',
    'Always ask), 并在对话里先交代 "Always ask me before you',
    'start any generation with Runway".',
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
    '不猜套餐门槛, 不擅自换模型.',
    '未实测项 (UNKNOWN): 本模板未用公测用户账号做 OAuth 登录加真实',
    '生成全程验证, 也未在 Cursor / Claude Code 真机客户端逐一实测',
    '加载; 套餐是否含 MCP 以 Runway 官方定价页和用户账号',
    'show_plans_and_credits 结果为准.',
    '## Midjourney: 无公开官方 API, 不做连接器',
    '2026-12-17 核查: Midjourney 没有公开官方 API, 没有 API key,',
    '没有开发者文档; 官方 Community Guidelines 明说不提供 API,',
    '自动化交互严格禁止, 违规账号可被封. 出处:',
    'https://docs.midjourney.com/hc/en-us/articles/32013696484109-Community-Guidelines',
    '与 Terms of Service:',
    'https://docs.midjourney.com/hc/en-us/articles/32083055291277-Terms-of-Service',
    '2025 年的 Enterprise API 只是意向征集, 无文档, 价格与上线时间.',
    '2026-10-10 官方还开过限量 MCP 测试: 申请制, 只面向纯创意/',
    '艺术用途, 明说 not for SaaS products, 不是公开 API/MCP 发布,',
    '不推翻"不做连接器"结论; Octopus 不申请, 不冒充测试资格.',
    '市面上的 Midjourney API 都是第三方非官方自动化, 有封号风险,',
    '按舰队规则不碰, 也不做逆向或浏览器自动化绕过. 不要用第三方',
    'Midjourney API 中转.',
    '替代路径:',
    '- 用户本人手动在 Midjourney 网页/Discord 生成, 把图片文件发进',
    'Octopus 任务, agent 继续加工. 这是唯一合规的 Midjourney 用法.',
    '- 需要程序化生图时走有官方 API/MCP 的服务, 例如上面的 Runway',
    'generate_image, 或其他已连接的官方生图 API.',
    '- 若 Midjourney 日后发布官方 API/MCP 文档, 再按本文件 Runway',
    '同款模式 (用户自带账号, OAuth 优先, credits 护栏) 接入.',
)


# Cyrillic/Greek lookalikes that NFKC does not fold (Мidjourney,
# Greek mu \u03bcj / micro sign, omicron, iota, ...).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0441": "c", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0445": "x", "\u0443": "y", "\u043c": "m",
    "\u0458": "j", "\u0456": "i", "\u0410": "A", "\u0421": "C",
    "\u0415": "E", "\u041e": "O", "\u0420": "P", "\u0425": "X",
    "\u041c": "M", "\u0408": "J", "\u0406": "I", "\u03bf": "o",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03bc": "m",
    "\u00b5": "m", "\u039c": "M", "\u03bd": "v", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x", "\u03ba": "k", "\u0391": "A",
    "\u0392": "B", "\u0395": "E", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039d": "N", "\u039f": "O", "\u03a1": "P",
    "\u03a4": "T", "\u03a7": "X", "\u0396": "Z", "\u0432": "b",
    "\u043d": "h", "\u043a": "k", "\u0442": "t", "\u0455": "s",
    "\u0454": "e", "\u04bb": "h",
    # Unicode dot equivalents fold to "." for host scanning.
    "\u3002": ".", "\uff0e": ".", "\u2024": ".", "\uff61": ".",
})


_ESCAPED_BACKSLASH = "\ue000"
# One escape decoder for every spelling family (B4-3-R1-R1):
# \\u{...}, \\uXXXX, \\xHH, \\UXXXXXXXX and the one-letter
# family all fold to their codepoint here, in one place. No
# per-spelling or per-codepoint separator list exists anywhere
# below: whether a decoded character is a separator is decided
# once, by class, in _is_separator_char.
# Brace escapes take any digit count (B4-3-R1-R1-R1): a JS
# consumer reads \\u{0000006d} as m (leading zeros, value
# <= 0x10FFFF), so the spelling's digit length is not
# enumerated here either -- any count folds to its codepoint,
# and only the value bound keeps \\u{110000} literal.
_ESCAPE_RE = re.compile(
    r"\\\\|\\u\{([0-9a-fA-F]+)\}|\\u([0-9a-fA-F]{4})"
    r'|\\x([0-9a-fA-F]{2})|\\U([0-9a-fA-F]{8})'
    r'|\\(["\\/bfnrtv])'
)
# The one-letter escapes a JSON/JS consumer reads as
# whitespace/control characters (B4-3-R): without these, a
# template value split by a JSON whitespace escape kept its
# letters in the scan stream and split-base64 / m<esc>j forms
# leaked, while the \u000a spelling already blocked.
_JSON_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
    "v": "\v", "/": "/", '"': '"',
}
# The escape spelling that may follow an escaped backslash
# (the second layer): same families as _ESCAPE_RE, anchored.
_ESCAPE_SPELLING_RE = re.compile(
    r"u\{([0-9a-fA-F]+)\}|u([0-9a-fA-F]{4})"
    r"|x([0-9a-fA-F]{2})|U([0-9a-fA-F]{8})"
)


def _escape_codepoint(digits):
    """Codepoint of an escape spelling's hex digits, any
    digit count: leading zeros are stripped before the int
    parse, so a 20-digit (or longer) brace spelling folds
    exactly like its short form and an over-range value
    stays over-range instead of overflowing the parse."""
    stripped = digits.lstrip("0") or "0"
    if len(stripped) > 6:
        return 0x110000
    return int(stripped, 16)


def _is_separator_char(ch):
    """The single separator classification (B4-3-R1-R1): a
    decoded character that is not alphanumeric is a separator
    -- whitespace of every Unicode flavour (space, tab, LF,
    VT, FF, CR, NEL U+0085, NBSP, U+2003, U+2028, U+3000),
    punctuation, symbols, controls and format characters all
    split a token the same way, however they were spelled.
    An alphanumeric decoded character is letter/digit text."""
    return not ch.isalnum()


def _decode_escapes(text):
    r"""Decode the backslash escape family (\\u{...},
    \\uXXXX, \\xHH, \\UXXXXXXXX, the one-letter
    whitespace/control escapes and \\/ / \\" / \\v) so an
    escaped spelling scans as the character a JSON/JS/Python
    consumer would read. Consumer model, one rule for every
    spelling family and every layer (B4-3-R3, B4-3-R1-R1):
    the spelling after an escaped backslash is decoded to its
    codepoint generically and classified once by
    _is_separator_char -- a separator-producing escape decodes
    through every layer to fixpoint, so \\n, \\u{000a},
    \\u0020, \\x20, \\u0085, \\u00a0, \\u2028,
    \\u3000, \u005cn, %5cn, %255cn and &#92;n all reach the
    separator a second consumer layer would read, at layer 2
    and layer 3 alike, in content and filenames. A
    doubly-escaped letter-producing escape is literal text
    mentioning an escape and stays legal in every spelling
    (\\u006d\\u006a, \\u{6d}\\u{6a}, \\x6d\\x6a),
    protected by a placeholder restored by _normalize after
    the fixpoint loop; only the outermost letter escape
    decodes. Surrogate pairs join."""
    def repl(match):
        if match.group(0) == "\\\\":
            rest = text[match.end():match.end() + 1]
            if rest in _JSON_ESCAPES or rest == "\\":
                # Escaped backslash feeding a one-letter
                # separator escape: emit one backslash and let
                # the fixpoint loop decode it on the next pass.
                return "\\"
            spelling = _ESCAPE_SPELLING_RE.match(
                text, match.end()
            )
            if spelling:
                code = _escape_codepoint(
                    next(g for g in spelling.groups() if g)
                )
                if code <= 0x10FFFF and _is_separator_char(
                    chr(code)
                ):
                    # Separator escape in any spelling (brace,
                    # x, U, space codepoint, Unicode space):
                    # same fixpoint treatment as \\n above.
                    return "\\"
            return _ESCAPED_BACKSLASH
        if match.group(5):
            return _JSON_ESCAPES[match.group(5)]
        code = _escape_codepoint(
            next(g for g in match.groups()[:4] if g)
        )
        return chr(code) if code <= 0x10FFFF else match.group(0)

    decoded = _ESCAPE_RE.sub(repl, text)
    return re.sub(
        r"([\ud800-\udbff])([\udc00-\udfff])",
        lambda m: chr(
            0x10000
            + ((ord(m.group(1)) - 0xD800) << 10)
            + (ord(m.group(2)) - 0xDC00)
        ),
        decoded,
    )


@functools.lru_cache(maxsize=32)
def _normalize(text):
    """Unified scan-normalisation pipeline (fixed order).

    decode (HTML entities + percent + backslash escapes,
    bounded fixpoint, separator escapes through every layer;
    see _decode_escapes for the consumer model) -> NFKC ->
    NFD combining-mark strip (m + U+0301 scans as m) ->
    format/zero-width drop -> homoglyph fold. Every later
    view (compact, leet, rot13, decode-inspect) is taken over
    this normalised text, never over raw text: rot13 of raw
    text corrupts an escape (\n -> \a) before it can decode
    (B4-3-R1). Fullwidth,
    zero-width-split, homoglyph, Greek-mu and combining-mark
    spellings scan the same as the plain token. This aggressive
    view is for scans only; doc pin identity is conservative
    (see _assert_doc_pin).
    """
    folded = text
    for _ in range(8):
        decoded = _decode_escapes(unquote(html.unescape(folded)))
        if decoded == folded:
            break
        folded = decoded
    folded = folded.replace(_ESCAPED_BACKSLASH, "\\")
    folded = unicodedata.normalize("NFKC", folded)
    folded = unicodedata.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
    )
    folded = unicodedata.normalize("NFC", folded)
    return folded.translate(_CONFUSABLES)


def _read_doc():
    # Raw text: pin identity is conservative; scans normalise
    # their own view (see _assert_no_false_claims).
    return DOC.read_text(encoding="utf-8")



def _assert_doc_pin(doc):
    """Whole-doc structural pin (conservative identity).

    Non-empty stripped lines, with verbatim duplicates of a legal
    line collapsed to their first occurrence, must equal
    EXPECTED_DOC_LINES exactly. Any appended / reworded / deleted
    / reordered line fails regardless of wording or tokens.
    """
    seen = []
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped and stripped not in seen:
            seen.append(stripped)
    assert seen == list(EXPECTED_DOC_LINES), (
        "doc lines differ from verbatim pin; new/changed lines "
        "must update EXPECTED_DOC_LINES in the same reviewed PR: "
        f"extra={[l for l in seen if l not in EXPECTED_DOC_LINES]!r} "
        f"missing={[l for l in EXPECTED_DOC_LINES if l not in seen]!r}"
    )



def _assert_no_false_claims(raw_doc):
    # The whole-doc pin is the admission rule: any new,
    # reworded, deleted or reordered line fails whatever
    # wording it uses, so no synonym/token blacklist decides
    # admission any more (ruling A: enumeration deleted).
    _assert_doc_pin(raw_doc)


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
    "# fills in their own key in their own agent environment.\n"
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



# --- Strong-form + explicit-binding guard -----------------------
# Owner ruling A (2026-12-18), propagated to #312 in comment
# 7850272299: blockers are only strong-form escapes, explicit
# binding escapes, legal-baseline false-blocks and performance
# regressions. Descriptive / conceptual ambiguity passes and is
# recorded here as a known limitation, not chased with more
# enumeration: ordinary or junk -id/-oid/-aid stems before
# journey (valid / testid / coinageoid journey), attachment,
# combining / tech / bound-root sibling spellings (symoid,
# vulkanoid, staemia, quendaid), bare target-derived stems
# (idjourney, journe journey, j0urney) and short ambiguous
# abbreviations in prose (zw). The wordlist / stem-inventory /
# segmentation / coinage layers that used to decide those cases
# were deleted, not expanded. Two layers remain:
#   1. strong form: the exact brand token and its unambiguous
#      spellings (compact separator splits at any split point,
#      leet, rn-visual, rot13, edit-distance-1 typosquats,
#      glued suffix forms, homoglyph/fullwidth via _normalize,
#      encoded payloads of any length that decode to the exact
#      token, utf-16/32), the standalone mj token, and known
#      vendor credential shapes;
#   2. explicit binding: a binding key (segmented on _ / - / .
#      and camelCase, compound keys included) bound to a brand
#      value in any container, a credential key bound to a
#      secret-shaped value, a brand identifier bound by
#      assignment, a brand host label, or a URL/path/template
#      component naming the brand. All scans are linear:
#      segment/token passes with bounded windows, no regex
#      backtracking over long runs.
# Descriptive fields (note / description / comment /
# account_ref) are not binding fields: descriptive ambiguity
# in them passes; an exact strong form in them still blocks
# under layer 1. The one legal mention, the env template's
# reference to docs/runway-midjourney-connect.md, is stripped
# before scanning.

_LEET_FOLD = str.maketrans("013457", "oieast")
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm",
)
# Binding keys (B2-R21, ruling A): the default is inverted --
# a key binds its value unless it is descriptive. The closed
# descriptive class is note / description / comment / ref /
# reference (any component, so account_ref, source_note and
# provider_note are descriptive) plus prose fields. There is
# no provider-noun inventory to extend: origin, maker, fabric,
# stack and every other non-descriptive key bind generatively.
_DESCRIPTIVE_COMPONENTS = frozenset((
    "note", "description", "comment", "ref", "reference",
    "text", "body", "content", "message", "summary",
    "caption", "remark", "annotation", "memo", "prose",
))
# Credential nouns (B3-R21 / B3-R22 / B3-R23 / B4-R24):
# the canonical credential-component class, judged
# generatively over components and glued modifier + noun
# segmentation (see _credential_key), not by modifier
# lists. Strong nouns bind by presence. The composition
# nouns code / seed / phrase / pin / token bind only by
# composition, symmetric positive credential-class
# judgment (adjacent credential-class component either
# side, noun + value noun, or the bare noun; unknown
# neighbors default legal): code_review, source_code,
# seed_file, phrase_book, pin_board and token_count bound
# to a hash stay legal, while recovery_code, code_recovery,
# email_code, seed_entropy and auth_token still bind.
_CREDENTIAL_KEYS = frozenset((
    "key", "token", "secret", "password", "passwd", "pass",
    "passcode", "passphrase", "credential", "credentials",
    "auth", "pwd", "bearer", "jwt", "hmac", "otp", "totp",
    "mfa", "pin", "salt", "nonce", "mnemonic", "code",
    "seed", "phrase", "cred",
))
_COMPOSITION_NOUNS = frozenset((
    "code", "seed", "phrase", "pin", "token",
))
_PRESENCE_CREDENTIAL_KEYS = _CREDENTIAL_KEYS - _COMPOSITION_NOUNS
# Positive credential-class composition judgment (B4-R25,
# ruling A, reviewer alternative): the descriptive
# enumeration is deleted. A modifier adjacent to a
# composition noun (code / seed / phrase / pin / token)
# binds only on positive credential-class evidence --
# canonical credential component, abbreviation shape,
# action-field root with derivational generation,
# channel / factor field root or compound segmentation
# over field roots, or the channel / auth / wireless
# standards field. Unknown neighbors default legal, so
# novel descriptive modifiers (nature / material /
# artifact / classifier: velvet_code, copper_seed,
# dress_code, fault_code, code_commit, seed_capital)
# pass generatively with no list to extend. Residual,
# recorded: a novel channel brand with no auth root,
# abbreviation shape or standards entry defaults legal
# under A; safety_code stays legal the same way.
# Action field: credential lifecycle verbs, judged by
# root + derivational suffix generation (recovery,
# verification, confirmation, security, authenticator,
# governance, enrollment, provisioning, attestation).
_ACTION_ROOTS = frozenset((
    "recover", "verif", "backup", "reset", "login",
    "sign", "log", "pair",
    "logout", "signup", "register", "enroll", "provision",
    "deprovision", "revoke", "revoc", "rotate", "restore",
    "activat", "confirm", "invit", "access", "secur",
    "authent", "authoriz", "challenge", "attest",
    "assert", "unlock", "redeem", "refresh", "govern",
))
_ACTION_SUFFIXES = frozenset((
    "", "y", "ing", "ed", "er", "ers", "ation", "ication",
    "tion", "ion", "ity", "e", "es", "al", "able", "ible",
    "ment", "ance", "ence", "icator", "or", "ors",
    "in", "on", "off", "out", "ement",
))
# Channel / factor field: delivery channels, possession /
# inherence factors, credential-bearing artifacts and
# entitlement nouns, judged exact or by compound
# segmentation over these roots plus compound segments
# (email, smartphone, smartcard, keypad, fingerprint,
# whatsapp, imessage, wechat, passkey, keystroke).
_FIELD_ROOTS = frozenset((
    "mail", "phone", "mobile", "text", "voice", "call",
    "push", "cellular", "inbox", "handset", "chat",
    "message", "device", "hardware", "wearable", "watch",
    "finger", "fingerprint", "biometric", "iris", "iri",
    "retina", "palm", "vein", "face", "touch", "gait",
    "satellite", "radio", "wireless", "network", "online",
    "remote", "browser", "app", "account", "user",
    "session", "cookie", "wallet", "master", "entropy",
    "storage", "transport",
    "gift", "license", "serial", "magic", "voucher",
    "coupon", "promo", "entitlement", "subscription",
    "card", "key", "sim", "cam", "bell", "scan", "com",
    "fob", "dongle", "pager", "pad", "page", "door", "id",
))
_COMPOUND_SEGMENTS = frozenset((
    "smart", "whats", "we", "i", "e", "web", "print",
    "pad", "stroke", "box", "set", "ware", "hand",
    "pass", "blue", "tooth", "tele", "gram", "id", "in",
    "on", "off", "auth", "re", "de", "bar", "inter",
    "door", "sim", "cam", "bell", "scan", "com", "fob",
    "sign", "log",
))
# Channel / auth / wireless standards field: auth / radio
# standards closed by specification (bluetooth / fido /
# webauthn / nfc / oauth / kerberos class) plus the
# messaging-platform inventory retained from r24-r26
# (whatsapp / telegram / line / skype / zoom / slack /
# webex / facetime class). Retained-inventory disclosure
# (B4-R27a): this is the one platform-name table kept;
# its completeness is checked against the named channel
# families in the r24-r27 matrices, and novel platform
# coinages bind by platform-coinage shape (B4-R28a),
# not by adding names here. gsm is a format standard
# (B4-R28b) and lives in _DESCRIPTIVE_STANDARDS.
_CHANNEL_STANDARDS = frozenset((
    "whatsapp", "telegram", "discord", "viber", "signal",
    "messenger", "imessage", "bluetooth", "zigbee",
    "zwave", "fido", "webauthn", "passkey", "ctap",
    "u2f", "piv", "cac", "nfc", "rfid", "uwb", "wifi",
    "wimax", "lora", "lte", "cdma", "umts",
    "voip", "sip", "rcs", "sms", "mms", "gpg", "pgp",
    "k8s", "oauth", "saml", "oidc", "kakao", "threema",
    "zalo", "briar", "line", "skype", "zoom", "slack",
    "team", "webex", "facetime", "wpa", "wep", "psk",
    "eap", "ldap", "kerberos", "radius", "tacacs",
    "hotp", "sso",
))
# Descriptive format / identifier standards (B4-R26b):
# abbreviation shape alone does not bind these classifier
# standards. Spec-closed field: the closed registries of
# format / media / interface / computing standards (IANA
# media types, ISO/IEC identifier standards, JEDEC / PCI
# interface standards) -- rgb/http/isbn/sku class plus
# tv/pc/qr/md/txt/db/ui/os/sdk/ssd/hdd/lcd/gps class.
# Completeness is checked against those registries, not
# grown by sibling enumeration; auth standards live in
# _CHANNEL_STANDARDS and bind (nfc/ssl/tls/vpn/id).
_DESCRIPTIVE_STANDARDS = frozenset((
    "rgb", "cmyk", "pvc", "isbn", "issn", "sku", "upc",
    "ean", "gtin", "doi", "url", "uri", "html", "css",
    "json", "xml", "csv", "pdf", "jpg", "jpeg", "png",
    "gif", "svg", "mp3", "mp4", "usb", "hdmi", "vga",
    "dvi", "http", "https", "ftp", "tcp", "udp", "ip",
    "dns", "tv", "pc", "qr", "md", "txt", "db", "ui",
    "os", "sdk", "ssd", "hdd", "lcd", "gps", "cpu",
    "gpu", "ram", "rom", "io", "ai", "ml", "ar", "vr",
    "ev", "hd", "uhd", "oled", "led", "bios", "uefi",
    "nvme", "sata", "pcie", "dpi", "ppi", "fps",
    # codec / interface / checksum registries (B4-R27b):
    # IANA media codec registrations and checksum names,
    # judged on the unsplit digit-bearing segment.
    "ac3", "dts", "hdcp", "bcd", "crc32", "crc16",
    "h264", "h265", "h266", "av1", "av2", "vp8", "vp9",
    "hevc", "avc", "aac", "mp2", "ogg", "flac", "opus",
    "alac", "wma", "aiff", "wav", "midi", "webp", "avif",
    "heic", "heif", "tiff", "bmp", "ico", "utf8", "utf16",
    "sha1", "sha256", "sha512", "md5",
    # container / image-raw / audio / archive / document /
    # font / model / data registries (B4-R28b): IANA media
    # types and the format registries they index, judged as
    # format names, not credential subjects.
    "mov", "avi", "mkv", "webm", "ogv", "flv", "swf",
    "mpeg", "mpg", "mpe", "m1v", "m2v", "mpv", "xvid",
    "divx", "f4v", "f4a", "f4b", "f4p", "m4v", "m4a",
    "m4b", "m4p", "m4s", "m2ts", "m2t", "mts", "vob",
    "asf", "wmv", "rmvb", "rm", "ram", "ts", "tp", "trp",
    "vro", "dvr", "wtv", "ogm", "ogx", "qt", "movie",
    "3gp", "3g2", "mxf", "roq", "nsv", "flc", "fli",
    "gifv", "mng", "apng", "jp2", "jpx", "jpm", "mj2",
    "cur", "ani", "ktx", "pvr", "astc", "hdr", "rgbe",
    "fits", "fit", "fts", "dicom", "dcm", "nii", "mha",
    "mhd", "nrrd", "vtk", "eps", "psd", "tga", "pcx",
    "dds", "exr", "cr2", "cr3", "nef", "dng", "arw",
    "orf", "rw2", "pef", "sr2", "raf", "x3f", "iiq",
    "eac3", "utf32", "wasm", "jxl", "oga", "spx", "ra", "gsm",
    "dtshd", "truehd", "atmos", "pcm", "adpcm", "amr",
    "awb", "dvf", "msv", "raw", "aif", "aifc", "caf",
    "w64", "xi", "voc", "vox", "8svx", "cda", "mpc",
    "mpp", "shn", "tta", "wv", "ape", "ofr", "ofs",
    "aob", "mlp", "mka", "mks", "mp1", "mid", "kar",
    "tar", "gz", "bz2", "xz", "7z", "rar", "iso", "img",
    "zip", "zst", "lz4", "lzma", "cab", "arj", "lzh",
    "ace", "zoo", "arc", "pak", "wad", "epub", "mobi",
    "azw", "azw3", "fb2", "cbz", "cbr", "odt", "ods",
    "odp", "rtf", "tex", "xls", "xlsx", "ppt", "pptx",
    "doc", "docx", "ttf", "otf", "woff", "woff2", "eot",
    "stl", "obj", "gltf", "glb", "ply", "fbx", "dae",
    "blend", "usdz", "dwg", "dxf", "step", "stp",
    "iges", "igs", "geojson", "kml", "gpx", "shp",
    "parquet", "avro", "orc", "feather", "arrow",
    "hdf5", "h5", "nc", "cdf", "mat", "rds", "rdata",
    "pickle", "pkl", "joblib", "onnx", "safetensors",
    "gguf", "ckpt",
    # executable / package formats exempt beside code only
    # (known limitation across seed/phrase/pin/token).
    "exe", "dll", "so", "dylib", "war", "apk", "ipa",
    "deb", "rpm", "msi", "dmg", "pkg", "bin", "jar",
    "class", "pyc", "o", "a", "lib", "sys", "com",
    "au", "snd", "xspf", "pls", "mml", "rdf", "rss",
    "tsv", "vcf", "vcs", "wbmp", "wml", "wmls", "xbm",
    "xpm", "xwd", "pdb", "mol", "sdf", "cif", "prf",
    "tmp", "swp", "bak", "m3u", "m4r",
))
# Format / protocol / codec standards stay descriptive
# across every composition noun (B4-R27b): rgb_seed,
# http_token, mp3_pin and h264_phrase name a format, not
# a credential. Computing abbreviations whose credential
# reading is live (ai / ip / os / db class) exempt only
# beside code; tv_pin-class ambiguity stays a recorded
# limitation.
# Format standards are the descriptive-standards registry
# minus the computing abbreviations whose credential reading
# is live beside seed/phrase/pin/token (ai / ip / os / db /
# tv / pc class) and minus executable/package formats
# (exe/dll class, known limitation). Archive formats
# (tar/gz/bz2/xz/7z/rar/iso/img) are format standards and
# stay descriptive across every composition noun, like
# rgb/http (B4-R28b).
_FORMAT_STANDARDS = _DESCRIPTIVE_STANDARDS - frozenset((
    "tv", "pc", "qr", "md", "txt", "db", "ui", "os",
    "sdk", "ssd", "hdd", "lcd", "gps", "cpu", "gpu",
    "ram", "rom", "io", "ai", "ml", "ar", "vr", "ev",
    "hd", "uhd", "oled", "led", "bios", "uefi", "nvme",
    "sata", "pcie", "dpi", "ppi", "fps", "usb", "hdmi",
    "vga", "dvi", "pvc", "ip",
    "exe", "dll", "so", "dylib", "war", "apk", "ipa",
    "deb", "rpm", "msi", "dmg", "pkg", "bin", "jar",
    "class", "pyc", "o", "a", "lib", "sys", "com",
))
# Short ordinary attestation signal (B4-R28b): descriptive
# status is decided by shape/default (see
# _composition_binds), never by lexicon membership. The
# one irreducible class is the short open-CV shape
# (taro / miso / wasabi beside seri / basi / wiro):
# attested short ordinary vocabulary across common
# semantic fields (food, animal, plant, music, geography,
# clothing, material, geology) is one signal that saves
# that class; an unattested short open-CV coinage binds
# by shape. Residual, recorded: a rare short loanword
# outside this signal false-blocks.
_SHORT_ORDINARY_SIGNAL = frozenset((
    "taro", "mica", "miso", "yam", "wasabi", "tofu",
    "sushi", "sago", "mochi", "shiso", "gobo", "kaki",
    "yuzu", "natto", "dango", "anko", "yokan", "senbei",
    "arare", "takuan", "edamame",
    "emu", "pika", "okapi", "tapir", "civet", "genet",
    "ibis", "ibex", "lynx", "orca", "fossa", "quoll",
    "dingo", "paca", "agouti", "coati", "olingo",
    "tayra", "zorilla", "rhea", "moa", "kea", "weka",
    "kakapo", "takahe", "vole", "mole", "hare", "ibex",
    "aloe", "agave", "yucca", "sisal", "hemp", "flax",
    "jute", "kenaf", "ramie", "kapok", "balsa", "teak",
    "ebony", "iris", "lily", "rose", "sage", "basil",
    "thyme", "papaya", "guava", "lychee", "durian",
    "oboe", "viola", "cello", "banjo", "sitar", "tabla",
    "djembe", "marimba", "kalimba", "ukulele", "fiddle",
    "zither", "lute", "lyre", "bugle", "cornet", "tuba",
    "mesa", "oasis", "atoll", "taiga", "pampa", "steppe",
    "fjord", "loess", "moraine", "drumlin", "esker",
    "kame", "cirque", "arete", "tarn", "corrie",
    "sari", "kimono", "fedora", "panama", "beret",
    "trilby", "boater", "cloche", "turban", "hijab",
    "burqa", "dhoti", "kurta", "dashiki", "kaftan",
    "pareo", "sarong", "galena", "rutile", "anatase",
    "barite", "calcite", "siderite", "halite", "sylvite",
    "pyrite", "bornite", "azurite", "bauxite", "laterite",
    "saga", "lava", "tuna", "polo", "solo", "logo",
    "memo", "demo", "judo", "sumo", "taco", "burrito",
    "mojito", "bingo", "mango", "tango", "kimono",
    "piano", "viola", "cocoa", "koala", "panda",
    "zebra", "hippo", "rhino", "gecko", "lemur",
    "basil", "sitar", "tapir", "civet", "genet",
    "feta", "gouda", "brie", "edam", "havarti",
    "kefir", "labneh", "ayran", "lassi", "chai",
    "matcha", "sencha", "hojicha", "genmaicha",
    "ramen", "udon", "soba", "pho", "laksa",
    "satay", "rendang", "nasi", "mee", "kway",
    "dimsum", "bao", "gyoza", "wonton", "jiaozi",
    "pierogi", "pelmeni", "vareniki", "khinkali",
    "empanada", "arepa", "pupusa", "tamale", "pozole",
    "menudo", "birria", "carnitas", "barbacoa",
    "ceviche", "tiradito", "anticucho", "lomo",
    "feijoada", "moqueca", "acaraje", "vatapa",
    "jollof", "egusi", "fufu", "banku", "kenkey",
    "injera", "kitfo", "tibs", "shiro", "misir",
    "tagine", "couscous", "harira", "bastilla",
    "shakshuka", "sabich", "falafel", "hummus",
    "tabbouleh", "fattoush", "mujadara", "kibbeh",
    "mansaf", "maqluba", "musakhan", "knafeh",
    "baklava", "kunafa", "qatayef", "awama",
    "base", "rise", "move", "love", "time", "five",
    "have", "tame", "late", "fate", "hate", "mate",
    "tape", "cape", "pane", "sane", "vane", "cone",
    "lone", "mode", "node", "ride", "hide", "fire",
    "wire", "hire", "tire", "core", "pore", "sore",
    "bore", "more", "cure", "pure", "sure", "lure",
    "fame", "same", "came", "dome", "rose", "sage",
    "vole", "mole", "hare", "cave", "wave", "shape",
    "plate", "state", "rate", "side", "wide", "tone",
    "zone", "lane", "mane", "cane", "bone", "date",
    "gate", "lake", "make", "take", "wake", "bake",
    "cake", "fake", "rake", "sake", "bike", "like",
    "hike", "pike", "dike", "mike", "nike", "home",
    "come", "some", "done", "gone", "none", "one",
    "lapis", "ibis", "iris", "casino", "pinstripe",
    "avocado", "banana", "potato", "tomato", "domino",
    "volcano", "marina", "safari", "peridot", "rutabaga",
    "bluebell", "harebell", "sleighbell", "cowbell",
    "beryl", "tourmaline", "bokchoy", "kamut", "chutney",
    "mare", "endive", "focus", "campus",
    "virus", "census", "status",
    "lose", "olive", "alive", "native", "derive",
    "devise", "revise", "lipase", "kinase", "ligase",
    "obese", "cheese", "please", "enzyme", "active",
    "arrive", "image", "voyage", "mirage", "garage",
    "pirate", "senate", "donate", "locate", "update",
    "debate", "relate", "sedate", "legate", "palate",
    "gelato", "sorbet", "granita", "semifreddo",
    "watchfob", "bluebell", "nametag", "casinochip",
    "loukoumades", "galaktoboureko", "spanakopita",
    "tiropita", "moussaka", "pastitsio", "souvlaki",
    "gyro", "tzatziki", "tarama", "skordalia",
))
# Body / biometric specifiers (B4-R28a): a closed
# anatomical combining-form class. A body specifier on an
# apparatus head (thumbpad, handlock, wristgate, eyepad)
# names a biometric/access device, not a descriptive
# compound, whatever the prefix's ordinary status.
_BODY_PREFIXES = frozenset((
    "thumb", "hand", "wrist", "ankle", "eye", "finger",
    "palm", "face", "iris", "retina", "vein", "toe",
    "ear", "nose", "head", "voice", "fingerprint",
    "biometric", "body",
))
_VALUE_NOUNS = frozenset((
    "value", "hash", "digest", "material", "number",
))
_CREDENTIAL_NOUNS_BY_LEN = tuple(
    sorted(_CREDENTIAL_KEYS, key=len, reverse=True)
)
# Ordinary words ending in a credential noun spelling are not
# credential keys (monkey / donkey / hockey stay legal).
_ORDINARY_CREDENTIAL_WORDS = frozenset((
    "monkey", "donkey", "hockey", "turkey", "whiskey",
    "whisky", "lowkey", "highkey", "turnkey", "passage",
    "passenger", "passion", "compass", "bypass", "surpass",
    "trespass", "pinpoint", "pinnacle", "spinner",
    "barcode", "catchphrase", "seedling", "seeded",
    "pinterest", "tokenism", "overpass", "underpass", "mailbox",
))
# Ordinary-English lexicon (B4-R28b): one attestation
# signal only, never the descriptive gate. Descriptive
# status is decided by credential structure and ordinary
# shape/default in _composition_binds; this core
# vocabulary (nature, material, place, object, activity,
# abstract fields) only saves lexicalized compounds and
# the short open-CV class beside _SHORT_ORDINARY_SIGNAL.
# Residual, recorded: an attested ordinary word used as
# a platform name stays descriptive unless credential
# morphology or a credential head binds it first.
_DESCRIPTIVE_LEXICON = frozenset((
    "fabric", "napkin", "pillow", "tigerstripe",
    "focus", "campus", "bonus", "virus", "census", "trackpad", "librarycard", "tailgate", "floodgate",
    "deadlock", "gridlock", "scratchpad", "sketchpad",
    "landingpad", "gamepad", "joypad", "lilypad",
    "kneepad", "heatingpad", "cowbell", "harebell",
    "sleighbell", "chocolatechip", "racingstripe",
    "meritbadge", "basalt", "granite", "marble", "quartz", "slate", "shale", "flint", "cinder", "cobalt", "copper",
    "velvet", "timber", "walnut", "hazel", "ivory", "amber", "coral", "pearl", "ruby", "sapphire",
    "emerald", "topaz", "opal", "garnet", "jasper", "onyx", "bamboo", "lantern", "saddle", "harbor",
    "meadow", "compass", "monkey", "donkey", "hockey", "turkey", "whiskey", "turnkey", "mailbox",
    "dress", "fault", "alarm", "alert", "warning", "uniform", "weather", "country", "language",
    "currency", "source", "review", "safety", "status", "error", "area", "zip", "search", "catch",
    "book", "count", "file", "data", "board", "drop", "map", "limit", "economy", "capital", "golf",
    "stripe", "hat", "opening", "closing", "sesame", "pumpkin", "money", "orbit", "garden", "plant",
    "packet", "catalog", "sunflower", "hair", "bowling", "postcard", "flashcard",
    "greetingcard", "scorecard", "wildcard", "businesscard", "screenreader",
    "proofreader", "bookreader", "newsreader", "apple", "banana", "orange", "lemon", "lime",
    "grape", "melon", "peach", "pear", "plum", "cherry", "berry", "mango", "kiwi", "fig", "date", "olive",
    "almond", "peanut", "cashew", "chestnut", "acorn", "pine", "oak", "maple", "birch", "cedar", "elm",
    "ash", "willow", "poplar", "spruce", "fir", "juniper", "cypress", "redwood", "sequoia", "rattan",
    "cane", "reed", "grass", "fern", "moss", "lichen", "algae", "kelp", "seaweed", "shell", "sand", "beach",
    "coast", "shore", "cliff", "dune", "island", "peninsula", "bay", "port", "dock", "pier",
    "lighthouse", "anchor", "sail", "boat", "ship", "ferry", "canoe", "kayak", "raft", "bridge",
    "tunnel", "road", "street", "avenue", "lane", "alley", "plaza", "square", "market", "park", "forest",
    "jungle", "desert", "tundra", "glacier", "volcano", "canyon", "valley", "mountain", "hill",
    "plain", "plateau", "prairie", "savanna", "wetland", "marsh", "swamp", "bog", "pond", "lake",
    "river", "stream", "waterfall", "spring", "well", "fountain", "rainbow", "thunder",
    "lightning", "storm", "cloud", "rain", "snow", "hail", "frost", "fog", "mist", "breeze", "wind",
    "tornado", "hurricane", "cyclone", "monsoon", "drought", "flood", "tide", "wave", "current",
    "ocean", "sea", "dog", "cat", "horse", "cow", "pig", "sheep", "goat", "chicken", "duck", "goose", "deer",
    "bear", "wolf", "fox", "rabbit", "mouse", "rat", "squirrel", "raccoon", "skunk", "otter", "beaver",
    "moose", "bison", "buffalo", "camel", "llama", "alpaca", "mule", "pony", "lamb", "calf", "kitten",
    "puppy", "bird", "eagle", "hawk", "owl", "falcon", "crow", "raven", "robin", "sparrow", "finch",
    "cardinal", "bluebird", "hummingbird", "penguin", "ostrich", "peacock", "flamingo", "swan",
    "heron", "crane", "stork", "pelican", "seagull", "whale", "dolphin", "shark", "octopus", "squid",
    "jellyfish", "crab", "lobster", "shrimp", "oyster", "clam", "snail", "butterfly", "bee", "ant",
    "spider", "beetle", "cricket", "grasshopper", "dragonfly", "firefly", "ladybug", "turtle",
    "frog", "toad", "snake", "lizard", "gecko", "chameleon", "alligator", "crocodile", "elephant",
    "giraffe", "zebra", "hippo", "rhino", "lion", "tiger", "leopard", "cheetah", "jaguar", "panther",
    "gorilla", "chimpanzee", "orangutan", "baboon", "lemur", "kangaroo", "koala", "panda", "sloth",
    "armadillo", "hedgehog", "porcupine", "red", "blue", "green", "yellow", "purple", "pink", "brown",
    "black", "white", "gray", "silver", "gold", "bronze", "brass", "iron", "steel", "aluminum",
    "titanium", "nickel", "zinc", "tin", "lead", "mercury", "sulfur", "carbon", "oxygen", "hydrogen",
    "nitrogen", "helium", "neon", "argon", "silicon", "phosphorus", "calcium", "sodium",
    "potassium", "magnesium", "lithium", "boron", "fluorine", "chlorine", "iodine", "bromine",
    "diamond", "agate", "amethyst", "citrine", "turquoise", "jade", "obsidian", "pumice",
    "limestone", "sandstone", "chalk", "clay", "ceramic", "porcelain", "glass", "crystal",
    "plastic", "rubber", "leather", "cotton", "wool", "silk", "linen", "denim", "satin", "canvas",
    "nylon", "polyester", "rayon", "fleece", "flannel", "tweed", "corduroy", "suede", "fur",
    "feather", "bone", "horn", "antler", "wood", "cork", "paper", "cardboard", "metal", "stone", "brick",
    "concrete", "cement", "asphalt", "gravel", "pebble", "boulder", "dust", "smoke", "steam", "vapor",
    "liquid", "solid", "powder", "gel", "foam", "bubble", "table", "chair", "desk", "sofa", "couch", "bed",
    "lamp", "mirror", "clock", "watch", "calendar", "picture", "painting", "poster", "curtain", "rug",
    "carpet", "floor", "ceiling", "wall", "door", "window", "roof", "stairs", "hallway", "kitchen",
    "bathroom", "bedroom", "living", "dining", "office", "library", "classroom", "hospital",
    "school", "museum", "theater", "cinema", "concert", "stadium", "arena", "gym", "pool",
    "playground", "patio", "balcony", "terrace", "porch", "garage", "basement", "attic", "closet",
    "shelf", "drawer", "cabinet", "wardrobe", "dresser", "nightstand", "bookshelf", "fireplace",
    "chimney", "furnace", "radiator", "fan", "heater", "cooler", "refrigerator", "freezer", "oven",
    "stove", "microwave", "dishwasher", "sink", "bathtub", "shower", "toilet", "towel", "soap",
    "shampoo", "toothbrush", "toothpaste", "comb", "brush", "razor", "scissors", "knife", "fork",
    "spoon", "plate", "bowl", "cup", "mug", "bottle", "jar", "can", "box", "bag", "basket", "bucket", "broom",
    "mop", "vacuum", "washer", "dryer", "sewing", "needle", "thread", "button", "zipper", "pocket",
    "collar", "sleeve", "cap", "glove", "scarf", "coat", "jacket", "sweater", "shirt", "skirt", "pants",
    "shorts", "jeans", "shoes", "boots", "sneakers", "sandals", "socks", "underwear", "pajamas",
    "suit", "tie", "belt", "glasses", "sunglasses", "umbrella", "backpack", "purse", "wallet",
    "necklace", "bracelet", "earring", "ring", "pendant", "crown", "medal", "trophy", "ribbon",
    "flag", "banner", "sign", "sticker", "stamp", "bill", "license", "certificate", "diploma",
    "award", "prize", "gift", "toy", "doll", "ball", "kite", "balloon", "puzzle", "game", "chess", "cards",
    "dice", "dominoes", "guitar", "piano", "violin", "trumpet", "flute", "drum", "harmonica", "banjo",
    "cello", "harp", "clarinet", "saxophone", "oboe", "bassoon", "tuba", "trombone", "accordion",
    "bread", "butter", "cheese", "milk", "cream", "yogurt", "egg", "bacon", "sausage", "ham", "beef",
    "pork", "fish", "mussel", "scallop", "tuna", "salmon", "trout", "cod", "halibut", "sardine",
    "anchovy", "rice", "pasta", "noodle", "pizza", "burger", "sandwich", "taco", "burrito", "sushi",
    "ramen", "soup", "salad", "stew", "curry", "chili", "barbecue", "steak", "roast", "grill", "fry",
    "bake", "boil", "simmer", "saute", "season", "spice", "salt", "pepper", "sugar", "honey", "jam",
    "jelly", "syrup", "vinegar", "oil", "sauce", "ketchup", "mustard", "mayonnaise", "pickle",
    "onion", "garlic", "ginger", "basil", "mint", "parsley", "cilantro", "oregano", "thyme",
    "rosemary", "cinnamon", "nutmeg", "vanilla", "cocoa", "coffee", "tea", "juice", "soda",
    "lemonade", "smoothie", "milkshake", "beer", "wine", "champagne", "cocktail", "vodka", "gin",
    "rum", "tequila", "brandy", "cider", "ale", "lager", "stout", "porter", "morning", "evening",
    "night", "noon", "midnight", "dawn", "dusk", "twilight", "sunrise", "sunset", "today", "tomorrow",
    "yesterday", "week", "month", "year", "summer", "autumn", "winter", "january", "february",
    "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "holiday",
    "birthday", "anniversary", "wedding", "funeral", "graduation", "vacation", "trip",
    "journey", "voyage", "tour", "adventure", "expedition", "safari", "cruise", "flight", "train",
    "bus", "taxi", "bicycle", "motorcycle", "scooter", "skateboard", "rollerblade",
    "wheelchair", "stroller", "carriage", "wagon", "cart", "sled", "ski", "snowboard", "surfboard",
    "paddleboard", "sailboat", "yacht", "airplane", "helicopter", "satellite", "telescope",
    "microscope", "camera", "binoculars", "globe", "atlas", "dictionary", "encyclopedia",
    "novel", "poem", "story", "essay", "letter", "message", "note", "memo", "report", "article",
    "journal", "magazine", "newspaper", "blog", "website", "podcast", "video", "movie", "film",
    "photograph", "sculpture", "drawing", "sketch", "cartoon", "comic", "animation", "opera",
    "ballet", "symphony", "orchestra", "choir", "band", "singer", "dancer", "actor", "artist",
    "writer", "poet", "painter", "sculptor", "architect", "engineer", "doctor", "nurse", "teacher",
    "student", "professor", "lawyer", "judge", "police", "officer", "firefighter", "paramedic",
    "soldier", "sailor", "pilot", "captain", "farmer", "baker", "chef", "waiter", "musician",
    "athlete", "coach", "referee", "player", "team", "league", "tournament", "championship",
    "olympics", "marathon", "sprint", "relay", "hurdles", "javelin", "discus", "shotput",
    "wrestling", "boxing", "fencing", "archery", "shooting", "swimming", "diving", "rowing",
    "sailing", "surfing", "skiing", "skating", "soccer", "basketball", "baseball", "football",
    "tennis", "billiards", "darts", "poker", "happy", "sad", "angry", "afraid", "surprised",
    "excited", "tired", "hungry", "thirsty", "sick", "healthy", "strong", "weak", "fast", "slow", "hot",
    "cold", "warm", "cool", "wet", "dry", "hard", "soft", "rough", "smooth", "sharp", "dull", "bright", "dark",
    "loud", "quiet", "sweet", "sour", "bitter", "salty", "spicy", "fresh", "stale", "clean", "dirty",
    "neat", "messy", "tidy", "empty", "full", "open", "closed", "locked", "unlocked", "safe",
    "dangerous", "careful", "brave", "kind", "gentle", "polite", "rude", "funny", "serious", "silly",
    "smart", "clever", "wise", "foolish", "coward", "honest", "loyal", "faithful", "patient",
    "impatient", "generous", "selfish", "humble", "proud", "modest", "shy", "bold", "calm", "nervous",
    "relaxed", "stressed", "worried", "anxious", "peaceful", "joyful", "cheerful", "gloomy",
    "hopeful", "hopeless", "grateful", "thankful", "sorry", "ashamed", "guilty", "innocent",
    "responsible", "reliable", "trustworthy", "creative", "artistic", "musical", "athletic",
    "academic", "scientific", "technical", "practical", "theoretical", "abstract", "literal",
    "figurative", "formal", "informal", "casual", "elegant", "fancy", "simple", "complex", "easy",
    "difficult", "light", "heavy", "thick", "thin", "wide", "narrow", "deep", "shallow", "high", "low",
    "tall", "short", "long", "brief", "ancient", "modern", "old", "new", "young", "elderly", "antique",
    "vintage", "classic", "contemporary", "traditional", "exotic", "familiar", "strange",
    "ordinary", "special", "regular", "normal", "typical", "unusual", "rare", "common", "popular",
    "famous", "unknown", "known", "public", "private", "personal", "social", "political",
    "economic", "cultural", "historical", "natural", "artificial", "organic", "synthetic",
    "digital", "analog", "manual", "automatic", "electric", "electronic", "mechanical",
    "hydraulic", "pneumatic", "solar", "lunar", "stellar", "cosmic", "atomic", "molecular",
    "cellular", "genetic", "biological", "chemical", "physical", "mathematical",
    "geometrical", "algebraic", "statistical", "logical", "philosophical", "religious",
    "spiritual", "moral", "ethical", "legal", "illegal", "lawful", "criminal", "civil", "military",
    "naval", "aerial", "terrestrial", "aquatic", "marine", "coastal", "rural", "urban", "suburban",
    "metropolitan", "downtown", "uptown", "village", "town", "city", "county", "state", "nation",
    "continent", "hemisphere", "equator", "tropics", "arctic", "antarctic", "north", "south",
    "east", "west", "central", "upper", "lower", "inner", "outer", "front", "back", "left", "right", "top",
    "bottom", "side", "corner", "edge", "center", "middle", "beginning", "end", "start", "finish",
    "entrance", "exit", "arrival", "departure", "return", "travel", "quest", "mission", "task", "job",
    "work", "career", "profession", "occupation", "trade", "craft", "skill", "art", "science", "math",
    "history", "geography", "biology", "chemistry", "physics", "astronomy", "geology",
    "ecology", "psychology", "sociology", "philosophy", "literature", "grammar",
    "vocabulary", "spelling", "reading", "writing", "speaking", "listening", "singing",
    "dancing", "cooking", "baking", "gardening", "fishing", "hunting", "camping", "hiking",
    "climbing", "running", "jogging", "walking", "cycling", "driving", "flying", "snorkeling",
    "flower", "rose", "tulip", "daisy", "lily", "orchid", "iris", "violet", "lavender", "jasmine",
    "lilac", "magnolia", "azalea", "camellia", "gardenia", "hydrangea", "peony", "dahlia",
    "chrysanthemum", "marigold", "petunia", "pansy", "geranium", "begonia", "impatiens",
    "zinnia", "cosmos", "aster", "calendula", "poppy", "anemone", "ranunculus", "freesia",
    "hyacinth", "daffodil", "crocus", "snowdrop", "bluebell", "foxglove", "delphinium",
    "lupine", "hollyhock", "sage", "dill", "fennel", "chive", "tarragon", "laurel", "vegetable",
    "carrot", "potato", "tomato", "cucumber", "lettuce", "spinach", "kale", "cabbage", "broccoli",
    "cauliflower", "zucchini", "squash", "eggplant", "corn", "pea", "bean", "lentil", "chickpea",
    "soybean", "pecan", "pistachio", "hazelnut", "mushroom", "truffle", "turmeric", "clove",
    "cardamom", "cumin", "coriander", "paprika", "saffron", "animal", "habitat", "nest", "burrow",
    "den", "cave", "hive", "web", "scale", "fin", "wing", "paw", "hoof", "tusk", "beak", "claw", "tail", "mane",
    "trunk", "pouch", "gill", "lung", "heart", "brain", "muscle", "skin", "blood", "nerve", "vein",
    "artery", "joint", "tendon", "ligament", "cartilage", "body", "head", "face", "eye", "ear", "nose",
    "mouth", "tooth", "tongue", "lip", "chin", "cheek", "forehead", "eyebrow", "eyelash", "neck",
    "shoulder", "arm", "elbow", "wrist", "hand", "finger", "thumb", "nail", "chest", "waist", "hip", "leg",
    "knee", "ankle", "foot", "toe", "heel", "sole", "palm", "fist", "liver", "kidney", "stomach",
    "intestine", "bladder", "spleen", "pancreas", "gallbladder", "thyroid", "gland", "color",
    "shade", "tint", "hue", "tone", "pigment", "dye", "paint", "ink", "crayon", "marker", "pencil", "pen",
    "palette", "easel", "pottery", "ceramics", "weaving", "knitting", "crochet", "embroidery",
    "quilting", "carpentry", "woodworking", "metalworking", "jewelry", "glassblowing",
    "photography", "filmmaking", "illustration", "design", "architecture", "landscaping",
    "farming", "trapping", "mining", "drilling", "logging", "construction", "manufacturing",
    "transportation", "communication", "education", "healthcare", "finance", "banking",
    "insurance", "realestate", "retail", "wholesale", "marketing", "advertising", "sales",
    "customer", "service", "hospitality", "tourism", "entertainment", "recreation", "sports",
    "fitness", "wellness", "beauty", "fashion", "cosmetics", "fragrance", "skincare",
    "haircare", "nailcare", "massage", "therapy", "yoga", "meditation", "mindfulness",
    "breathing", "stretching", "exercise", "workout", "training", "coaching", "mentoring",
    "tutoring", "counseling", "rehabilitation", "nutrition", "diet", "recipe", "grilling",
    "frying", "roasting", "steaming", "boiling", "simmering", "sauteing", "seasoning",
    "marinating", "fermenting", "pickling", "canning", "freezing", "drying", "smoking",
    "curing", "college", "university", "academy", "institute", "seminar", "workshop",
    "conference", "lecture", "tutorial", "lesson", "course", "curriculum", "syllabus",
    "textbook", "homework", "assignment", "exam", "quiz", "test", "grade", "score", "degree",
    "scholarship", "tuition", "campus", "dormitory", "cafeteria", "laboratory", "gymnasium",
    "auditorium", "locker", "restroom", "counselor", "principal", "tutor", "mentor",
    "librarian", "janitor", "secretary", "administrator", "superintendent", "council",
    "committee", "department", "division", "bureau", "agency", "commission", "authority",
    "district", "region", "zone", "sector", "territory", "province", "neighborhood",
    "community", "society", "culture", "tradition", "custom", "ritual", "ceremony", "festival",
    "parade", "carnival", "fair", "bazaar", "mall", "shop", "store", "boutique", "bakery", "butcher",
    "grocery", "pharmacy", "bookstore", "hardware", "electronics", "furniture", "clothing",
    "shoe", "sporting", "goods", "pet", "supply", "nursery", "greenhouse", "farm", "ranch", "orchard",
    "vineyard", "winery", "brewery", "distillery", "factory", "warehouse", "depot", "terminal",
    "station", "airport", "seaport", "marina", "wharf", "beacon", "buoy", "channel", "canal", "dam",
    "reservoir", "aqueduct", "pipeline", "viaduct", "overpass", "underpass", "intersection",
    "crosswalk", "sidewalk", "curb", "gutter", "drain", "sewer", "manhole", "hydrant", "lamppost",
    "traffic", "signal", "billboard", "advertisement", "pennant", "streamer", "confetti",
    "fireworks", "float", "marching", "cheerleader", "mascot", "costume", "mask", "makeup", "wig",
    "prop", "scenery", "backdrop", "stage", "spotlight", "microphone", "speaker", "amplifier",
    "mixer", "turntable", "projector", "screen", "tripod", "lens", "filter", "flash", "battery",
    "charger", "cable", "adapter", "plug", "socket", "switch", "outlet", "breaker", "fuse",
    "generator", "motor", "engine", "turbine", "pump", "compressor", "valve", "pipe", "hose", "tank",
    "barrel", "container", "crate", "pallet", "forklift", "bulldozer", "excavator", "tractor",
    "trailer", "truck", "van", "pickup", "sedan", "coupe", "convertible", "hatchback", "minivan",
    "tram", "subway", "locomotive", "freight", "passenger", "cargo", "luggage", "baggage",
    "suitcase", "duffel", "tote", "satchel", "briefcase", "handbag", "clutch", "messenger",
    "laundry", "deck", "yard", "lawn", "driveway", "highway", "freeway", "parkway", "boulevard",
    "court", "place", "circle", "building", "tower", "skyscraper", "apartment", "condominium",
    "townhouse", "duplex", "cottage", "cabin", "lodge", "villa", "mansion", "palace", "castle",
    "fortress", "temple", "church", "mosque", "synagogue", "chapel", "cathedral", "monastery",
    "abbey", "shrine", "monument", "memorial", "statue", "mural", "mosaic", "fresco", "tapestry",
    "drape", "blind", "shutter", "awning", "canopy", "tent", "parasol", "hammock", "swing", "slide",
    "seesaw", "carousel", "ferris", "wheel", "roller", "coaster", "bumper", "cars", "arcade",
    "billiard", "hall", "dartboard", "ping", "pong", "foosball", "air", "pinball", "console",
    "controller", "joystick", "headset", "keyboard", "monitor", "printer", "copier", "fax",
    "telephone", "smartphone", "tablet", "laptop", "desktop", "server", "router", "modem", "hub",
    "wifi", "ethernet", "bluetooth", "usb", "hdmi", "vga", "dvi", "displayport", "thunderbolt",
    "microusb", "miniusb", "turn", "tag", "chip", "notepad", "launchpad", "mousepad", "issue", "dial",
    "calling",
    "path", "owner", "commit", "demo", "round", "match", "length", "cushion", "timing", "post", "title",
    "name", "label", "type", "kind", "class", "category", "group", "level", "stage", "phase", "step",
    "part", "section", "chapter", "page", "word", "sentence", "paragraph", "story", "poem", "song",
    "music", "dance", "art", "craft", "design", "style", "pattern", "shape", "size", "color", "weight",
    "height", "width", "depth", "speed", "rate", "ratio", "percent", "total", "amount", "price", "cost",
    "budget", "revenue", "profit", "loss", "growth", "decline", "trend", "cycle", "period",
    "interval", "duration", "frequency", "volume", "capacity", "density", "pressure",
    "temperature", "humidity", "altitude", "latitude", "longitude", "distance", "direction",
    "position", "location", "region", "zone", "district", "sector", "segment", "portion",
    "fraction", "proportion", "average", "median", "maximum", "minimum", "threshold",
    "boundary", "margin", "edge", "corner", "center", "surface", "interior", "exterior",
    "foreground", "background", "horizon", "skyline", "landscape", "seascape", "cityscape",
    "portrait", "abstract", "modern", "classic", "vintage", "antique", "rustic", "elegant",
    "formal", "casual", "sporty", "festive", "holiday", "seasonal", "daily", "weekly", "monthly",
    "annual", "hourly", "minute", "second", "moment", "instant", "era", "age", "century", "decade",
    "generation", "lifetime", "childhood", "youth", "adulthood", "senior", "junior", "beginner",
    "advanced", "expert", "professional", "amateur", "hobby", "leisure", "recreation",
    "entertainment", "culture", "heritage", "tradition", "custom", "ritual", "ceremony",
    "celebration", "festival", "parade", "carnival", "concert", "theater", "cinema", "museum",
    "gallery", "library", "archive", "studio", "workshop", "factory", "office", "school",
    "hospital", "clinic", "pharmacy", "bakery", "grocery", "market", "shop", "store", "mall", "plaza",
    "square", "park", "garden", "forest", "beach", "mountain", "river", "lake", "ocean", "island",
    "desert", "valley", "canyon", "cliff", "cave", "waterfall", "glacier", "volcano", "meadow",
    "prairie", "savanna", "tundra", "wetland", "marsh", "swamp", "jungle", "rainforest",
    "woodland", "grove", "orchard", "vineyard", "farm", "ranch", "pasture", "barn", "stable", "coop",
    "kennel", "aquarium", "terrarium", "greenhouse", "conservatory", "observatory",
    "laboratory", "planetarium", "auditorium", "gymnasium", "stadium", "arena",
    "amphitheater", "pavilion", "gazebo", "pergola", "terrace", "balcony", "patio", "deck",
    "porch", "veranda", "courtyard", "atrium", "lobby", "foyer", "hallway", "corridor",
    "staircase", "elevator", "escalator", "ramp", "bridge", "tunnel", "overpass", "underpass",
    "intersection", "roundabout", "crosswalk", "sidewalk", "driveway", "parking", "garage",
    "warehouse", "depot", "terminal", "station", "airport", "seaport", "marina", "harbor", "dock",
    "pier", "wharf", "lighthouse", "beacon", "buoy", "channel", "canal", "dam", "reservoir",
    "aqueduct", "pipeline", "search", "catch", "opening", "closing", "calling", "warning",
    "bowling", "gardening", "fishing", "hunting", "camping", "hiking", "climbing", "swimming",
    "running", "jogging", "walking", "cycling", "driving", "flying", "sailing", "rowing", "skiing",
    "skating", "surfing", "diving", "reading", "writing", "speaking", "listening", "singing",
    "dancing", "drawing", "painting", "cooking", "baking", "sewing", "knitting", "weaving",
    "pottery", "carpentry", "photography", "filmmaking", "happy", "sad", "angry", "afraid",
    "surprised", "excited", "tired", "hungry", "thirsty", "healthy", "strong", "weak", "fast", "slow",
    "hot", "cold", "warm", "cool", "wet", "dry", "hard", "soft", "rough", "smooth", "sharp", "dull", "bright",
    "dark", "loud", "quiet", "sweet", "sour", "bitter", "salty", "spicy", "fresh", "stale", "clean",
    "dirty", "neat", "messy", "tidy", "empty", "full", "open", "closed", "safe", "dangerous", "careful",
    "brave", "kind", "gentle", "polite", "rude", "funny", "serious", "silly", "smart", "clever", "wise",
    "foolish", "honest", "loyal", "patient", "generous", "humble", "proud", "modest", "shy", "bold",
    "calm", "nervous", "relaxed", "worried", "peaceful", "joyful", "cheerful", "hopeful",
    "grateful", "sorry", "innocent", "responsible", "reliable", "creative", "artistic",
    "musical", "athletic", "academic", "scientific", "technical", "practical", "theoretical",
    "concrete", "informal", "fancy", "plain", "simple", "complex", "easy", "difficult", "light",
    "heavy", "thick", "thin", "wide", "narrow", "deep", "shallow", "high", "low", "tall", "short", "long",
    "brief", "ancient", "young", "contemporary", "traditional", "exotic", "familiar", "strange",
    "ordinary", "special", "regular", "normal", "typical", "unusual", "rare", "common", "popular",
    "famous", "unknown", "public", "private", "personal", "social", "political", "economic",
    "cultural", "historical", "natural", "artificial", "organic", "synthetic", "digital",
    "analog", "manual", "automatic", "electric", "electronic", "mechanical", "hydraulic",
    "pneumatic", "solar", "lunar", "stellar", "cosmic", "atomic", "molecular", "cellular",
    "genetic", "biological", "chemical", "physical", "mathematical", "geometrical",
    "algebraic", "statistical", "logical", "philosophical", "religious", "spiritual",
    "moral", "ethical", "legal", "civil", "military", "naval", "aerial", "terrestrial", "aquatic",
    "marine", "coastal", "rural", "urban", "suburban", "metropolitan", "downtown", "uptown",
    "tutorial", "length", "cushion", "timing",
    "symbol", "icon", "logo", "image", "photo", "picture", "video", "audio", "media", "document",
    "record", "entry", "item", "object", "material", "substance", "product", "service", "feature",
    "function", "method", "process", "system", "platform", "framework", "library", "module",
    "component", "unit", "tool", "utility", "application", "program", "software", "database",
    "server", "client", "website", "webpage", "homepage", "dashboard", "profile", "settings",
    "preferences", "options", "config", "configuration", "parameter", "variable", "constant",
    "property", "attribute", "field", "column", "row", "table", "index", "query", "filter", "sort",
    "order", "page", "list", "grid", "chart", "graph", "diagram", "timeline", "schedule", "calendar",
    "event", "meeting", "appointment", "task", "project", "group", "member", "role", "permission",
    "policy", "rule", "guideline", "standard", "specification", "protocol", "format", "schema",
    "template", "layout", "theme", "style", "design", "pattern", "structure", "architecture",
    "infrastructure", "environment", "deployment", "release", "version", "build", "package",
    "bundle", "archive", "snapshot", "checkpoint", "milestone", "deadline", "priority",
    "severity", "urgency", "impact", "effort", "estimate", "forecast", "budget", "revenue",
    "expense", "income", "profit", "loss", "balance", "invoice", "receipt", "payment", "billing",
    "pricing", "discount", "promotion", "campaign", "advertisement", "marketing", "sales",
    "customer", "vendor", "supplier", "partner", "competitor", "market", "industry", "sector",
    "segment", "audience", "demographic", "geographic", "behavioral", "status", "series",
    "analysis", "basis", "crisis", "thesis", "hypothesis", "diagnosis", "prognosis",
    "ledger", "journal", "statement", "audit", "tax", "payroll", "salary", "wage", "bonus",
    "commission", "dividend", "interest", "principal", "loan", "mortgage", "credit", "debit",
    "asset", "liability", "equity", "stock", "bond", "fund", "portfolio", "investment", "trading",
    "exchange", "commodity", "futures", "option", "derivative", "hedge", "arbitrage",
    "liquidity", "volatility", "yield", "maturity", "duration", "convexity", "beta", "alpha",
    "gamma", "delta", "theta", "vega", "rho", "sigma", "omega", "lambda", "epsilon", "zeta", "eta", "iota",
    "kappa", "tau", "phi", "chi", "psi",
    "locale", "coverage", "beryllium", "boysenberry", "chromium", "cobblestone", "cranberry",
    "dewberry", "elderberry", "hafnium", "harpsichord", "huckleberry", "iridium",
    "kaleidoscope", "loganberry", "mahogany", "manganese", "marionberry", "molybdenum",
    "niobium", "osmium", "palladium", "promethium", "quinoa", "raspberry", "rhenium", "rhodium",
    "ruthenium", "strawberry", "tantalum", "tayberry", "technetium", "thimbleberry",
    "tungsten", "vanadium", "zirconium", "compound", "dream", "friend", "hello", "home", "human",
    "planet", "rapid", "valid", "world", "beyond", "send", "pyramid", "hybrid", "braid", "acid", "amid",
    "junk", "mega", "super", "hydrogen", "helium", "lithium", "boron", "carbon", "nitrogen", "oxygen",
    "fluorine", "neon", "sodium", "magnesium", "aluminum", "silicon", "phosphorus", "sulfur",
    "chlorine", "argon", "potassium", "calcium", "scandium", "titanium", "vanadium", "chromium",
    "manganese", "iron", "cobalt", "nickel", "copper", "zinc", "gallium", "germanium", "arsenic",
    "selenium", "bromine", "krypton", "rubidium", "strontium", "yttrium", "zirconium",
    "niobium", "molybdenum", "technetium", "ruthenium", "rhodium", "palladium", "silver",
    "cadmium", "indium", "tin", "antimony", "tellurium", "iodine", "xenon", "cesium", "barium",
    "lanthanum", "cerium", "praseodymium", "neodymium", "promethium", "samarium", "europium",
    "gadolinium", "terbium", "dysprosium", "holmium", "erbium", "thulium", "ytterbium",
    "lutetium", "hafnium", "tantalum", "tungsten", "rhenium", "osmium", "iridium", "platinum",
    "gold", "mercury", "thallium", "lead", "bismuth", "polonium", "astatine", "radon", "francium",
    "radium", "actinium", "thorium", "protactinium", "uranium", "neptunium", "plutonium",
))
# Glued binding suffixes: mjapi / mjkey / midjourneyapi name
# the brand bound to a binding noun, with or without a
# separator. mjolnir carries no such suffix and passes.
_BINDING_SUFFIXES = (
    "api", "mcp", "template", "connector", "key", "token",
    "account", "provider", "secret",
)
_VENDOR_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})\b"
    r"|\bBearer\s+[A-Za-z0-9._-]{16,}",
    re.IGNORECASE,
)


@functools.lru_cache(maxsize=8192)
def _folded_segment(segment):
    """Leet fold plus the rn visual pair read as m, applied to
    the segment and to its rot13 view, so plain / leet / rn /
    rot13 compositions of the exact token fold the same way."""
    views = [segment]
    if segment.isascii():
        views.append(segment.translate(_ROT13))
    folded = set()
    for view in views:
        plain = view.translate(_LEET_FOLD)
        folded.add(plain)
        if plain.startswith("rn"):
            folded.add("m" + plain[2:])
    return frozenset(folded)


def _ed1(word, target="midjourney"):
    """Edit distance <= 1 (substitution, insertion, deletion,
    adjacent transposition) in one linear pass."""
    if word == target:
        return True
    if abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        diff = [i for i, (a, b) in enumerate(zip(word, target))
                if a != b]
        if len(diff) == 1:
            return True
        return (
            len(diff) == 2
            and diff[1] == diff[0] + 1
            and word[diff[0]] == target[diff[1]]
            and word[diff[1]] == target[diff[0]]
        )
    if len(word) > len(target):
        word, target = target, word
    i = j = skipped = 0
    while i < len(word) and j < len(target):
        if word[i] == target[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = 1
            j += 1
    return True


def _ed1_strong(word, target="midjourney"):
    """Edit-distance-1 typosquat restoration (B4-R20):
    substitution at any position (first letter included:
    nidjourney, imdjourney by transposition), deletion /
    insertion / transposition away from the prefix. A
    prefix insertion (amidjourney) or the bare derived stem
    (idjourney, deletion at position 0) is descriptive
    ambiguity under ruling A and stays a recorded
    limitation."""
    if abs(len(word) - len(target)) > 1 or word == target:
        return word == target
    if len(word) == len(target):
        return _ed1(word, target)
    if len(word) < len(target):
        return any(
            word == target[:i] + target[i + 1:]
            for i in range(1, len(target))
        )
    return any(
        word[:i] + word[i + 1:] == target
        for i in range(1, len(word))
    )


def _glued_brand(segment):
    """Segment starting with the exact token (midjourney1,
    midjourneybot) or with mj + a binding suffix (mjapi,
    mjkey), in plain / leet / rn / rot13 spelling. A glued
    prefix (amidjourney) is descriptive ambiguity and passes;
    mjolnir has no binding suffix and passes."""
    if len(segment) > 10:
        head = segment[:11]
        for view in _folded_segment(head):
            if view.startswith("midjourney"):
                return True
    if len(segment) > 2:
        for view in _folded_segment(segment[:12]):
            if view.startswith("mj") and view[2:].startswith(
                _BINDING_SUFFIXES
            ):
                return True
    return False


@functools.lru_cache(maxsize=8192)
def _segment_brand(segment, bound=False):
    """One segment naming the brand: exact token, folded
    spelling, edit-distance-1 typosquat of the exact token
    (internal forms only: a glued prefix or the bare derived
    stem stays a recorded limitation), glued suffix form, or
    in bound context the derived stem / mj."""
    if segment in ("midjourney", "mj", "rnj"):
        return True
    # Digit-glued prefix (1idjourney, 2midjourney): a digit
    # run is not a descriptive letter prefix, so the glued
    # derived/exact stem still names the brand (B4-R20).
    # Suffix digits (mj2024) stay a recorded limitation.
    if re.fullmatch(r"[0-9]+(?:midjourney|idjourney|mj)",
                    segment):
        return True
    if (
        not bound
        and len(segment) < 9
        and segment[:1] not in ("m", "r", "z")
        and not segment[:1].isdigit()
    ):
        # Fast path (B7-R22): an unbound short segment not
        # starting with a brand-spelling letter cannot be an
        # exact / folded / glued / ED1 form (those need
        # length >= 9 or an m / rn / rot13-m start).
        return False
    if bound:
        # Bound / decoded context removes the glued-prefix
        # excuse for the exact token anywhere inside the
        # segment (encoded payloads decode to a long segment
        # carrying the token). The derived stem requires
        # left-boundary segmentation quality (B6-R22): a
        # word-shaped descriptive prefix segments as
        # valid + journey / invalid + journey and stays
        # legal, while a junk or single-char prefix
        # (xidjourney) or the bare stem still binds. Unbound
        # prose amidjourney stays a recorded limitation.
        leet = segment.translate(_LEET_FOLD)
        if "midjourney" in leet or "zvqwbhearl" in segment:
            return True
        for view, stem in (
            (leet, "idjourney"),
            (segment, "vqwbhearl"),
        ):
            start = 0
            while True:
                idx = view.find(stem, start)
                if idx < 0:
                    break
                prefix = view[:idx]
                if not (
                    len(prefix) >= 3
                    and prefix.isalpha()
                    and any(ch in "aeiou" for ch in prefix)
                ):
                    return True
                start = idx + 1
        # Derived stem with a brand-prefix remnant (B6-R23):
        # remnant of length 1-2 + journey (rjourney,
        # mjourney, idjourney, zjourney, 1journey) binds in
        # bound / filename context under plain / leet / rn /
        # rot13 folds, reaching the single-segment path the
        # compact multi-segment folding never sees. The
        # journey tail may be an edit-distance-1 spelling
        # (rjourne) by parity with idjourne. A word-shaped
        # descriptive prefix (valid / road / day / night /
        # train + journey) is length >= 3 and stays legal;
        # bare journey and mjolnir carry no remnant + tail
        # shape and stay legal.
        if len(segment) <= 10:
            for view in _folded_segment(segment):
                for cut in (1, 2):
                    if len(view) <= cut:
                        continue
                    tail = view[cut:]
                    if tail == "journey" or (
                        tail.startswith("j")
                        and 6 <= len(tail) <= 8
                        and _ed1(tail, "journey")
                    ):
                        return True
    # No first-letter fast reject (B4-R20): an ED1
    # substitution can replace the m itself (nidjourney),
    # so every 9-11 char folded view is restored against
    # the exact token, and in bound context against the
    # derived stem too (idjourne). Length gates keep the
    # check linear and off ordinary prose.
    if len(segment) <= 12:
        for view in _folded_segment(segment):
            if view == "midjourney":
                return True
            if 9 <= len(view) <= 11 and _ed1_strong(view):
                return True
            if bound and (
                view in ("idjourney", "mj", "mjourney")
                or (
                    8 <= len(view) <= 10
                    and _ed1(view, "idjourney")
                )
            ):
                return True
    return _glued_brand(segment)


_COMPACT_TARGETS = (
    "midjourney", "mj", "idjourney", "mjourney", "rjourney",
)


def _compact_brand(segments, text, bound=False):
    """Separator-split brand token by compact joining over
    normalized segments (m.i.d.j.o.u.r.n.e.y, midjour ney,
    mid - journey, mi/djourney, r_n_journey, r-n-journey,
    r.journey): any split of a brand form across adjacent
    segments blocks, judged by per-segment folded views
    (plain / leet / rn-visual / rot13, with the rn pair
    folded jointly across single-char splits, B6-R22) in
    one prefix-filtered DP pass per start. The derived and
    single-char-split forms (mj / idjourney / mjourney /
    rjourney) block in bound context or across a
    non-whitespace separator; spaced descriptive phrases
    (mid journey, m j, r journey, id journey) pass unbound.
    The one excuse for the exact token is the adjacent
    whole-word pair (mid, journey) separated by whitespace
    alone in unbound prose."""
    # Bound callers may pass plain segment strings: the
    # whitespace excuse only applies unbound, so bound
    # compact judging needs no positions.
    if segments and isinstance(segments[0], str):
        segments = [(segment, 0, 0) for segment in segments]
        text = ""
    count = len(segments)
    whitespace_sep = [
        bool(text)
        and text[segments[k][2]:segments[k + 1][1]].strip() == ""
        and segments[k + 1][1] > segments[k][2]
        for k in range(count - 1)
    ]
    view_cache = {}

    def views(segment):
        cached = view_cache.get(segment)
        if cached is None:
            cached = _folded_segment(segment)
            view_cache[segment] = cached
        return cached

    for i in range(count):
        first = segments[i][0]
        if len(first) > 11:
            continue
        # Window prescreen: a folded view of the first
        # segment must be a prefix of a brand form.
        partials = {
            view
            for view in views(first)
            if any(
                target.startswith(view)
                for target in _COMPACT_TARGETS
            )
        }
        if not partials:
            continue
        for j in range(i + 1, count):
            segment = segments[j][0]
            if len(segment) > 11:
                break
            seg_views = views(segment)
            extended = set()
            for partial in partials:
                for view in seg_views:
                    joined = partial + view
                    if len(joined) <= 10 and any(
                        target.startswith(joined)
                        for target in _COMPACT_TARGETS
                    ):
                        extended.add(joined)
                    # Joint rn fold: r + n across segments
                    # reads as m, the same visual pair as
                    # inside a segment (r_n_journey).
                    if partial.endswith("r") and \
                            view.startswith("n"):
                        folded = (
                            partial[:-1] + "m" + view[1:]
                        )
                        if len(folded) <= 10 and any(
                            target.startswith(folded)
                            for target in _COMPACT_TARGETS
                        ):
                            extended.add(folded)
            partials = extended
            if not partials:
                break
            hits = partials & set(_COMPACT_TARGETS)
            if not hits:
                continue
            whitespace_only = all(whitespace_sep[i:j])
            pair = (segments[i][0], segments[j][0])
            for hit in hits:
                if hit == "midjourney":
                    if (
                        not bound
                        and j == i + 1
                        and pair == ("mid", "journey")
                        and whitespace_only
                    ):
                        continue
                    return True
                if bound or not whitespace_only:
                    if (
                        not bound
                        and j == i + 1
                        and pair == ("m", "j")
                        and whitespace_only
                    ):
                        continue
                    return True
    return False


@functools.lru_cache(maxsize=8192)
def _bound_value(value):
    """A binding-field value naming the brand, judged over
    every string leaf in the value window (string, array
    elements, nested objects): exact token, mj, the split
    phrase, the bare derived stem, compact splits and glued
    forms, in any folded spelling. Descriptive values (valid
    journey, testid journey) are not brand values."""
    segments = re.findall(r"[a-z0-9]+", value)
    if any(
        _segment_brand(segment, bound=True)
        for segment in set(segments)
    ):
        return True
    return _compact_brand(segments, value, bound=True)


# English bigram structure for segmentable text only
# (B3-R22): vowel-vowel pairs are excluded -- a vowel-dense
# uniform draw produces them constantly and read as English
# under the parent set (median bigram ratio 0.47), while
# real slugs keep their ratio on consonant-vowel structure.
_ENGLISH_BIGRAMS = frozenset((
    "th", "he", "in", "er", "an", "re", "on", "at",
    "en", "nd", "ti", "es", "or", "te", "of", "ed",
    "is", "it", "al", "ar", "st", "to", "nt", "ng",
    "se", "ha", "as", "le", "ve", "co", "me", "de",
    "hi", "ri", "ro", "ic", "ne", "ra", "ce", "li",
    "ch", "ll", "be", "ma", "si", "om", "ur", "ca",
    "el", "ta", "la", "ns", "di", "fo", "ho", "pe",
    "ec", "pr", "no", "ct", "us", "ac", "ot", "il",
    "tr", "ly", "nc", "et", "ut", "ss", "so", "rs",
    "un", "lo", "wa", "ge", "wh", "ki", "mo", "ow",
    "pa", "im", "mi", "sh", "ir", "su", "id", "os",
    "iv", "am", "fi", "ci", "vi", "pl", "ig", "tu",
    "ev", "ld", "ry", "mp", "fe", "bl", "ab", "gh",
    "ty", "op", "wo", "sa", "ay", "ex", "ke", "fr",
    "av", "ag", "if", "ap", "gr", "od", "bo", "sp",
    "rd", "do", "uc", "bu", "ov", "by", "rm", "ep",
    "tt", "oc", "fa", "ef", "cu", "rn", "sc", "gi",
    "da", "ni", "ey", "oy",
))


def _segmentable_english(value):
    """Segmentable descriptive text (B3-R22): a hyphenated /
    underscored slug or a camelCase value whose segments
    carry English structure -- bigram ratio over the
    consonant-vowel bigram set, vowel ratio in the English
    band, consonant-vowel alternation, no vowel run of 3+.
    The bigram gate applies only here: an opaque single
    token is never rescued by it, because a vowel-dense
    uniform draw mimics English bigrams while segmenting
    into nothing."""
    if "-" in value or "_" in value:
        segments = [
            segment for segment in re.split(
                r"[-_]", value.lower()
            )
            if segment
        ]
    elif any(ch.isupper() for ch in value) and any(
        ch.islower() for ch in value
    ):
        segments = [
            piece.lower()
            for piece in re.findall(
                r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+",
                value,
            )
        ]
    else:
        return False
    if segments and re.fullmatch(
        r"[a-z][0-9]+|[0-9]+", segments[-1]
    ):
        segments = segments[:-1]
    if len(segments) < 2:
        return False
    if not all(
        segment.isalpha() and len(segment) <= 16
        for segment in segments
    ):
        return False
    letters = "".join(segments)
    if len(letters) < 12:
        return False
    if len(letters) / len(segments) < 3:
        return False
    vowels = sum(ch in "aeiou" for ch in letters)
    if not 0.22 <= vowels / len(letters) <= 0.55:
        return False
    pairs = [
        (a, b)
        for segment in segments
        for a, b in zip(segment, segment[1:])
    ]
    if not pairs:
        return False
    alternation = sum(
        (a in "aeiou") != (b in "aeiou") for a, b in pairs
    ) / len(pairs)
    if alternation < 0.55:
        return False
    if re.search(r"[aeiou]{3}", letters):
        return False
    if any(
        len(segment) >= 4
        and not any(ch in "aeiouy" for ch in segment)
        for segment in segments
    ):
        return False
    # Per-segment structure (B3-R22): every word segment
    # carries its own English bigram / vowel-ratio shape, so
    # a joined ratio cannot average one English-looking
    # segment over random ones.
    for segment in segments:
        if len(segment) < 4:
            continue
        seg_vowels = sum(
            ch in "aeiou" for ch in segment
        ) / len(segment)
        if not 0.15 <= seg_vowels <= 0.8:
            return False
        seg_bigram = sum(
            segment[i:i + 2] in _ENGLISH_BIGRAMS
            for i in range(len(segment) - 1)
        ) / (len(segment) - 1)
        if seg_bigram < 0.2:
            return False
    bigram = sum(
        letters[i:i + 2] in _ENGLISH_BIGRAMS
        for i in range(len(letters) - 1)
    ) / (len(letters) - 1)
    if bigram < 0.32:
        return False
    # Vowel-vowel pair density (B3-R22): English segments
    # rarely stack vowels; a vowel-dense draw does so in a
    # quarter of its pairs however English its joined
    # bigram ratio looks.
    vowel_pairs = sum(
        a in "aeiou" and b in "aeiou" for a, b in pairs
    ) / len(pairs)
    return vowel_pairs <= 0.18


def _secret_shaped(leaf):
    """A credential field bound to a secret-shaped value
    (B3-R22). Stated length floor: an opaque value of
    alnum length >= 20 blocks -- hex, mixed-class, and
    uniform-random single-class draws at every vowel
    density included, judged per token by distinct count
    and entropy over the value itself. Below 20 only a
    vendor shape blocks. Empty, placeholder, short and
    segmentable English values (hyphenated slug, camelCase
    descriptive) stay legal; the English-structure gate
    applies to segmentable text only and never rescues an
    opaque single token."""
    value = leaf.strip().strip("\"'")
    if len(value) < 15:
        return False
    low = value.lower()
    # Placeholder markers bind as segments, not substrings
    # (B3-R22): your-secret-here is a placeholder, an opaque
    # draw that merely contains the letters todo is not.
    if "<" in value or ">" in value or "***" in value \
            or re.search(r"(?<![a-z0-9])x{3,}(?![a-z0-9])", low) \
            or set(re.split(r"[^a-z]+", low)) & {
                "your", "placeholder", "example", "changeme",
                "replace", "todo", "redacted",
            }:
        return False
    if _VENDOR_KEY_RE.search(value):
        return True
    if len(value) < 20:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_+/=-]+", value):
        return False
    if _segmentable_english(value):
        return False
    alnum = [ch for ch in value if ch.isalnum()]
    if len(alnum) < 20:
        return False
    # A short-period repetition is a pattern placeholder,
    # not an opaque draw (abcabc..., aeiouaeiou...).
    joined = "".join(alnum)
    for period in range(1, 11):
        unit = joined[:period]
        if joined == (unit * (len(joined) // period + 1))[
            :len(joined)
        ]:
            return False
    if re.fullmatch(r"[0-9a-fA-F]{20,}", value):
        return True
    counts = {}
    for ch in alnum:
        counts[ch] = counts.get(ch, 0) + 1
    if len(counts) < 4:
        return False
    entropy = -sum(
        (n / len(alnum)) * math.log2(n / len(alnum))
        for n in counts.values()
    )
    return entropy >= 1.6


@functools.lru_cache(maxsize=8192)
def _key_components(token):
    """Key segmentation: split on _ / - / . and camelCase,
    plural-folded, so image_provider, provider-name,
    imageProvider and providers all segment to a binding
    component the same way."""
    # Fast path (B7-R22): a plain lowercase word, optionally
    # with a digit suffix (key123, provider123), segments
    # without the regex passes; many-keys streams are mostly
    # this shape and must stay linear with a small constant.
    stripped = token.rstrip("0123456789")
    if stripped and stripped.isalpha() and stripped.islower():
        word = stripped
        if (
            len(word) > 3 and word.endswith("s")
            and not word.endswith("ss")
        ):
            word = word[:-1]
        if len(stripped) < len(token):
            return [word, token[len(stripped):]]
        return [word]
    components = []
    for part in re.split(r"[_\-.]", token):
        for piece in re.findall(
            r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", part
        ):
            piece = piece.lower()
            if (
                len(piece) > 3 and piece.endswith("s")
                and not piece.endswith("ss")
            ):
                piece = piece[:-1]
            components.append(piece)
    return components


def _descriptive_key(components):
    """Closed descriptive class (B2-R21): any descriptive
    component makes the field a pointer/prose field, not a
    binding (account_ref, account_reference, account_ref_id,
    source_note, provider_note stay descriptive)."""
    return bool(set(components) & _DESCRIPTIVE_COMPONENTS)


def _binding_key(components):
    """Inverted default (B2-R21): a non-descriptive key binds
    its value. No provider-noun inventory is consulted, so
    origin / maker / fabric / stack and every sibling bind
    generatively in plain, plural, image_X and X_name forms."""
    return not _descriptive_key(components)


def _abbreviation_modifier(prefix):
    """Abbreviation shape as a modifier class (B3-R23): a
    consonant-cluster / alnum abbreviation of length >= 2
    (gpg, pgp, ec, k8s, xyz, a1b, oauth2) segments as a
    credential modifier generatively, with no gpg/pgp/ec
    wordlist. A two-char mixed abbreviation (ec, ai, id)
    counts; a single-char junk prefix (pkey, skey, xkey)
    does not and stays a recorded limitation."""
    if len(prefix) < 2 or not prefix.isalnum():
        return False
    if any(ch.isdigit() for ch in prefix):
        return True
    if len(prefix) == 2:
        return True
    if (
        "y" in prefix and len(prefix) <= 5
        and prefix[0] not in "xyzq"
    ):
        return False
    # No-vowel shape binds only short: rhythm / hymn /
    # myth / glyph / crypt carry y as their vowel and are
    # ordinary words, not abbreviations (B4-R28b).
    return len(prefix) <= 4 and not any(
        ch in "aeiou" for ch in prefix
    ) and not (
        len(prefix) == 4 and "y" in prefix
    )


@functools.lru_cache(maxsize=8192)
def _descriptive_compound(other):
    """Attested descriptive compound (B4-R27a): full cover
    by >= 2 lexicon morphemes (riverstone, pinewood,
    snowfield, notebook), judged by segmentation over the
    closed lexicon, never by pronounceable shape."""
    if len(other) < 6 or not other.isalpha():
        return False
    states = {0: {0}}
    for i in range(len(other)):
        if i not in states:
            continue
        for j in range(i + 3, len(other) + 1):
            if other[i:j] in _DESCRIPTIVE_LEXICON:
                states.setdefault(j, set()).update(
                    count + 1 for count in states[i]
                )
    return any(
        count >= 2 for count in states.get(len(other), ())
    )


@functools.lru_cache(maxsize=8192)
def _descriptive_modifier(other):
    """Descriptive exemption (B4-R27a), the only allow path
    beside value nouns: spec-closed descriptive standards,
    ordinary lexicalized words (monkey / compass / mailbox
    judged as whole segments, never substring roots), a
    version/classifier alnum shape (v2 / x1 / a1), or
    attested ordinary vocabulary in the closed lexicon,
    exact or as a lexicon compound. Pronounceable shape
    alone never exempts an explicitly bound subject: an
    unattested coinage (imo / zangi / wiro class) defaults
    to bind."""
    if other in _DESCRIPTIVE_STANDARDS:
        return True
    if other in _ORDINARY_CREDENTIAL_WORDS:
        return True
    if re.fullmatch(r"[a-z][0-9]|[a-z]{2}[0-9]", other):
        return True
    if (
        other in _SHORT_ORDINARY_SIGNAL
        or other + "s" in _SHORT_ORDINARY_SIGNAL
    ):
        return True
    # Key segmentation plural-folds (status -> statu), so
    # the lexicon judgment tries the unfolded spellings --
    # but only spellings English plural morphology
    # generates from this stem (B4-R28a): seri + es and
    # basi + s are not plurals of seri / basi (series /
    # basis are singular -is nouns), so a stem of a
    # lexicon word never inherits descriptive status.
    forms = [other, other + "s"]
    if other.endswith(("s", "x", "z", "ch", "sh")):
        forms.append(other + "es")
    if (
        len(other) >= 2
        and other.endswith("y")
        and other[-2] not in "aeiou"
    ):
        forms.append(other[:-1] + "ies")
    if any(
        form in _DESCRIPTIVE_LEXICON
        and not (
            form.endswith("is")
            and other == form[:-2] + "i"
        )
        for form in forms
    ):
        return True
    return _descriptive_compound(other)


@functools.lru_cache(maxsize=8192)
def _compound_segmentation(other):
    """Multi-segment compound segmentation over field roots
    and compound segments (B4-R26a): simcard = sim+card,
    esim = e+sim, faceid = face+id, keyfob = key+fob,
    webcam = web+cam, doorbell = door+bell,
    intercom = inter+com, barscan = bar+scan,
    signin = sign+in. Full cover by >= 2 segments with at
    least one field root; descriptive words (basalt,
    compass, mailbox, calling) do not cover this way."""
    morphemes = _FIELD_ROOTS | _COMPOUND_SEGMENTS | _CREDENTIAL_KEYS
    # DP over positions: reachable with (segments, has_root)
    states = {0: {(0, False)}}
    for i in range(len(other)):
        if i not in states:
            continue
        for j in range(i + 1, len(other) + 1):
            piece = other[i:j]
            if piece not in morphemes:
                continue
            for count, has_root in states[i]:
                states.setdefault(j, set()).add(
                    (count + 1, has_root or piece in _FIELD_ROOTS)
                )
    return any(
        count >= 2 and has_root
        for count, has_root in states.get(len(other), ())
    )


# Credential lifecycle derivation (B4-R27a): re- / de-
# derivation over credential roots binds by morphology
# (reauth = re+auth, reissue, regenerate, rekeying,
# reenroll, deauth), and the bare lifecycle roots
# replace / rotate bind with derivational suffixes
# (replacement, rotation, rotated). Bare issue stays
# descriptive (issue_code); only its re- derivation
# binds. No lifecycle wordlist is consulted.
_LIFECYCLE_DERIVED_ROOTS = (
    "auth", "issu", "generat", "key", "rotat", "replac",
    "enroll", "provision", "activat", "authenticat",
    "validat", "certif", "credential", "register",
    "login", "verif", "confirm", "revok", "recover",
    "pair", "authenticat",
)
_LIFECYCLE_BARE_ROOTS = ("replac", "rotat")


@functools.lru_cache(maxsize=8192)
def _lifecycle_binds(other):
    for prefix in ("re", "de", "un"):
        if other.startswith(prefix) and len(other) > len(prefix) + 2:
            stem = other[len(prefix):]
            for root in _LIFECYCLE_DERIVED_ROOTS:
                if stem.startswith(root) and (
                    stem[len(root):] in _ACTION_SUFFIXES
                    or len(stem[len(root):]) <= 3
                    or stem[len(root):].endswith((
                        "ing", "ed", "er", "ers", "ation",
                        "ication", "ity", "ment", "ance",
                        "ence", "able", "ible", "al",
                    ))
                ):
                    return True
    for root in _LIFECYCLE_BARE_ROOTS:
        if (
            other.startswith(root)
            and other[len(root):] in _ACTION_SUFFIXES
        ):
            return True
    return False


# Apparatus compound heads (B4-R28a): reader / scanner /
# pad / lock / gate / card / stripe / badge / tag / chip /
# cam / scan / stile / bell / fob are the closed class of
# access-device combining forms -- every English head noun
# naming a credential-bearing artifact or its reader.
# Completeness argument: the class is closed by function
# (possession factor, access artifact, reader/scanner,
# camera, alarm bell, turnstile stile); a novel head
# outside it is judged by the other credential-structure
# layers. The head wins over the specifier (see
# _apparatus_compound_binds). Exact apparatus nouns badge /
# gate / lock / reader / scanner / turnstile bind alone;
# tag / chip / stripe alone stay descriptive.
_APPARATUS_HEADS = (
    "reader", "scanner", "stile", "stripe", "badge",
    "lock", "gate", "card", "chip", "scan", "pad", "tag",
    "cam", "bell", "fob", "door",
)
_APPARATUS_EXACT = frozenset((
    "badge", "gate", "lock", "reader", "scanner",
    "turnstile",
))
# Channel compound classes (B4-R28a): medium specifiers
# (ring / dial / call / voice / video / chat / message /
# audio / text -- the closed set of communication-medium
# combining forms) x channel-topology heads (central /
# pad / hub / line / link / connect / meet / talk / chat /
# call / channel / bridge / relay / wave / room / space /
# cast / sync / share / stream / mail / box / point).
# The cross-product binds generatively: videochannel,
# videobridge, messagerelay, ringwave, dialchannel,
# audiohub, audiopad, audiocentral are channel subjects
# bound to a composition noun, whatever the specifier's
# descriptive status. Standalone specifiers (dial, ring,
# audio, video) stay descriptive.
_CHANNEL_COMPOUND_TAILS = (
    "central", "channel", "bridge", "relay", "connect",
    "stream", "share", "space", "point", "wave", "room",
    "cast", "sync", "mail", "talk", "meet", "chat",
    "call", "line", "link", "hub", "pad", "box",
    # channel endpoint / topology heads (B4-R29a): the
    # head class is closed by function -- a noun naming
    # where a channel terminates or how it is topologized
    # (portal / gateway / server / network / cloud /
    # forum / group / session / node / beam). The head
    # wins over any specifier; no medium/specifier list
    # is consulted.
    "portal", "gateway", "server", "network", "cloud",
    "forum", "group", "session", "node", "beam",
)
# Biometric tails (B4-R29a): a body-measurement noun as
# compound tail (sensor_thumb, detector_face) is a
# biometric subject head, closed by anatomy.
_BIOMETRIC_TAILS = (
    "thumb", "face", "vein", "palm", "iris", "finger",
    "retina", "voice", "gait",
)
_HEAD_CLASS = (
    _CHANNEL_COMPOUND_TAILS + _APPARATUS_HEADS
    + _BIOMETRIC_TAILS
)


@functools.lru_cache(maxsize=8192)
def _coinage_shape(other):
    """Platform-coinage shape (B4-R29a/R29b): an
    unattested subject segment with regular syllable
    structure -- at least two vowel nuclei, no vowel
    digraph, no derivational suffix, at most one
    consonant cluster -- is a bound coinage subject at
    any length (imo / zangi / seri / selunima /
    bananaro / yoyama / kelmori / selunaris class).
    Ordinary English escapes generatively: a single
    nucleus (ham / pen / mare / fly), a digraph
    (avocado class is attested; quinoa / beet shape),
    derivational morphology, or attestation signal
    (taro / miso / lapis). Descriptive status never
    requires lexicon membership for ordinary shape;
    attestation only saves the regular-syllable class
    that shape cannot separate from coinage."""
    if not other.isalpha() or len(other) < 3:
        return False
    if (
        other in _DESCRIPTIVE_LEXICON
        or (
            other.endswith("u")
            and other + "s" in _SHORT_ORDINARY_SIGNAL
        )
        or other in _SHORT_ORDINARY_SIGNAL
        or other + "s" in _SHORT_ORDINARY_SIGNAL
        or other in _ORDINARY_CREDENTIAL_WORDS
        or other in _DESCRIPTIVE_STANDARDS
        or (len(other) >= 8 and _descriptive_compound(other))
    ):
        return False
    if other.endswith((
        "ite", "ado", "ula", "ini", "ish", "ness", "ment",
        "ing", "tion", "sion", "ous", "ful", "less",
        "able", "ible", "ary", "ery", "ory", "ance",
        "ence", "ant", "ent", "ist", "ism", "ity", "ize",
        "ify", "eur", "oir", "oire", "age", "dom", "ship",
        "hood", "ette", "let", "ling", "ward", "wise",
        "like", "most", "some", "ful", "eous", "ious",
        "ical", "ally", "edly", "ness", "tude", "cracy",
        "us", "um", "on", "el", "en",
        "ony", "ium", "eum", "ia", "ea", "eo", "ate",
    )):
        return False
    # Syllable nuclei: vowel groups; y is a glide onset
    # before a vowel, a nucleus elsewhere.
    nuclei = 0
    i = 0
    clusters = 0
    run = 0
    while i < len(other):
        ch = other[i]
        if ch in "aeiou":
            nuclei += 1
            if i + 1 < len(other) and other[i + 1] in "aeiou":
                return False  # digraph: ordinary shape
            run = 0
            i += 1
            continue
        if ch == "y" and not (
            i + 1 < len(other) and other[i + 1] in "aeiou"
        ):
            nuclei += 1
            run = 0
            i += 1
            continue
        if other[i:i + 2] in (
            "ch", "sh", "th", "ph", "wh", "ck", "ng",
        ):
            run += 1
            i += 2
        else:
            run += 1
            i += 1
        if run == 2:
            clusters += 1
        if run > 2 or clusters > 2:
            return False
    # Silent final e does not save an unattested
    # regular-syllable subject (bame class); attested
    # silent-e ordinary words (mare / base) pass by
    # attestation signal above.
    if any(
        other[i] == other[i + 1]
        for i in range(len(other) - 1)
    ):
        return False  # double letter: ordinary shape
    if nuclei == 2 and clusters:
        return False
    return nuclei >= 2 and not (
        clusters == 2 and nuclei < 3
    )


@functools.lru_cache(maxsize=8192)
def _apparatus_compound_binds(other):
    """Credential heads win (B4-R29a): a compound ending
    in an apparatus / channel-topology / biometric head
    binds whatever its specifier -- transitcard,
    knucklepad, phonehub, videoportal, meetroom,
    sensorthumb. No specifier list is consulted and a
    descriptive specifier never exempts the head:
    possession-factor and channel subjects are open
    classes, so the decision is carried by the head
    (closed by function) plus whole-compound
    attestation. A lexicalized compound attested as a
    whole (postcard / trackpad / librarycard /
    mousepad / bluebell) stays legal; that attestation
    is the only allow path, and it applies identically
    to the segmented pair (segmentation invariance)."""
    if (
        other in _DESCRIPTIVE_LEXICON
        or other in _SHORT_ORDINARY_SIGNAL
        or other in _ORDINARY_CREDENTIAL_WORDS
    ):
        return False
    for form in (other, other + "s"):
        for head in _HEAD_CLASS:
            if form.endswith(head) and len(form) > len(head) + 1:
                # Weak descriptive heads (tag / chip /
                # stripe / bell) allow an attested
                # descriptive compound cover
                # (pricetag / potatochip class); strong
                # access/channel heads do not.
                if head in ("tag", "chip", "stripe", "bell") and (
                    _descriptive_compound(other)
                    and form[:-len(head)] not in _BODY_PREFIXES
                    and form[:-len(head)] not in _FIELD_ROOTS
                ):
                    return False
                return True
    return False


@functools.lru_cache(maxsize=8192)
def _ordinary_shape(other):
    """Ordinary English word shape (B4-R28b): length,
    cluster, digraph, suffix, silent-e, y-vowel or
    obstruent coda -- the generative descriptive class.
    A modifier with ordinary shape and no credential
    morphology or head is descriptive by default."""
    if not other.isalpha():
        return False
    if len(other) >= 7:
        return True
    return not _coinage_shape(other)


@functools.lru_cache(maxsize=8192)
def _composition_binds(other, noun=None):
    """Composition judgment (B4-R28b, ruling A): binding
    is decided by credential structure. Positive
    credential class first (canonical component, word
    beside a composition noun, channel/auth standards
    field, field root, apparatus/channel/card head
    morphology with head winning over specifier,
    lifecycle derivation, action root with derivational
    generation incl. re-/de- prefixes, compound
    segmentation, abbreviation shape outside the
    descriptive standards field, platform-coinage shape).
    A modifier with no credential morphology and no
    credential head is descriptive by default shape:
    ordinary English (feldspar, avocado, beet, taro)
    passes generatively, with the lexicon at most one
    attestation signal for the short open-CV class,
    never the gate. Segment-boundary only: key/pass/mail
    inside monkey / compass / mailbox never bind by
    substring."""
    if other is None or other in _VALUE_NOUNS:
        return False
    if other.isdigit():
        return False
    if other in _DESCRIPTIVE_COMPONENTS - {"text", "message"}:
        return False
    # Plural-folded standards (bios -> bio) judge unfolded.
    forms = (other, other + "s", other + "es")
    if any(form in _FORMAT_STANDARDS for form in forms):
        return False
    if noun == "code" and any(
        form in _DESCRIPTIVE_STANDARDS for form in forms
    ):
        return False
    if noun == "code" and re.fullmatch(
        r"[a-z][0-9]|[a-z]{2}[0-9]", other
    ):
        return False
    if other in _ORDINARY_CREDENTIAL_WORDS:
        return False
    # Attested ordinary whole (signal) stays descriptive
    # unless it is itself a field/channel subject
    # (bluebell vs iris).
    if (
        other in _SHORT_ORDINARY_SIGNAL
        and other not in _FIELD_ROOTS
        and other not in _CHANNEL_STANDARDS
        and other not in _APPARATUS_EXACT
        and other not in _CREDENTIAL_KEYS
    ):
        return False
    # Digit-bearing format shape (B4-R29b): a short
    # letter/digit segment naming a format/registry
    # entry (m3u / 3gpp / m4r / 8svx class) is
    # descriptive by shape; a credential alpha part
    # (key123 / otp2 / oauth2) keeps binding.
    if (
        any(ch.isdigit() for ch in other)
        and 4 <= len(other) <= 6
        and other not in _CHANNEL_STANDARDS
        and not any(
            other.startswith(root)
            for root in _CREDENTIAL_KEYS | _CHANNEL_STANDARDS
            if len(root) >= 2
        )
    ):
        return False
    # Glued credential-noun prefix + lifecycle/action
    # rest (keyrotate class) binds by segmentation.
    for _root in _CREDENTIAL_KEYS:
        if (
            other.startswith(_root)
            and len(other) > len(_root) + 2
            and _composition_binds(other[len(_root):], noun)
        ):
            return True
    if other.endswith("s") and other[:-1] in (
        _CHANNEL_STANDARDS | _FIELD_ROOTS
    ):
        return True
    if other in _CREDENTIAL_KEYS:
        return True
    if other == "word" or (
        other.startswith("word")
        and other[4:] in _VALUE_NOUNS
    ):
        return True
    if other in _CHANNEL_STANDARDS:
        return True
    if other in _FIELD_ROOTS:
        return True
    if other in _APPARATUS_EXACT:
        return True
    if _lifecycle_binds(other):
        return True
    if _apparatus_compound_binds(other):
        return True
    stems = [other]
    for prefix in ("re", "de"):
        if other.startswith(prefix) and len(other) > len(prefix) + 3:
            stems.append(other[len(prefix):])
    for stem in stems:
        for root in _ACTION_ROOTS:
            if (
                stem.startswith(root)
                and stem[len(root):] in _ACTION_SUFFIXES
            ):
                return True
    # Attested whole compound (kneepad / trackpad class)
    # stays descriptive; segmentation never overrides
    # whole-word attestation.
    if other in _DESCRIPTIVE_LEXICON and other.endswith(
        _HEAD_CLASS
    ):
        return False
    if _compound_segmentation(other):
        return True
    if any(
        other.endswith(noun)
        and len(other) - len(noun) >= 3
        for noun in _CREDENTIAL_NOUNS_BY_LEN
        if noun not in _COMPOSITION_NOUNS
    ):
        return True
    if _abbreviation_modifier(other):
        return True
    if len(other) == 1 and other.isalpha():
        # Single-char junk segment beside a composition
        # noun (token_ring_x) is a bound subject segment.
        return True
    if _coinage_shape(other):
        return True
    return False


def _glued_strong_noun(joined):
    if joined in _ORDINARY_CREDENTIAL_WORDS:
        return False
    if not joined.endswith(_CREDENTIAL_NOUNS_BY_LEN):
        return False
    for noun in _CREDENTIAL_NOUNS_BY_LEN:
        if noun in _COMPOSITION_NOUNS:
            continue
        if (
            joined.endswith(noun)
            and len(joined) - len(noun) >= 2
        ):
            return True
    return False


@functools.lru_cache(maxsize=8192)
def _glued_component_binds(component):
    """Glued single-component judgment, segment-boundary
    (B4-R26): composition noun + descriptive rest or
    descriptive prefix + composition noun stays legal
    (codebasalt, compasscode, mailboxcode, codemonkey --
    the salt/pass/key substrings crossing the boundary
    never bind); credential-class prefix/rest binds
    (linecode, simcardpin, coderecovery); glued strong
    nouns bind on any non-ordinary prefix (orgkey,
    yubikey, appsecret)."""
    if component in _ORDINARY_CREDENTIAL_WORDS:
        return False
    if not any(
        noun in component
        for noun in _COMPOSITION_NOUNS
    ) and not component.endswith(_CREDENTIAL_NOUNS_BY_LEN):
        return False
    # Glued digit-standard + noun (8svxcode, 7zcode):
    # the standard prefix is a format name, not an
    # abbreviation subject.
    for _i in range(2, min(9, len(component) - 2)):
        if component[_i:] in _COMPOSITION_NOUNS and (
            component[:_i] in _FORMAT_STANDARDS
            or any(
                f"{_d}{component[:_i]}"
                in _FORMAT_STANDARDS
                for _d in "0123456789"
            )
        ):
            return False
    # A descriptive segmentation wins over an unattested
    # alternative segmentation (pinewoodpin = pinewood+pin,
    # not pin+ewoodpin).
    for noun in _COMPOSITION_NOUNS:
        if component.endswith(noun) and len(component) > len(noun):
            prefix = component[:-len(noun)]
            if (
                len(prefix) >= 2
                and _descriptive_modifier(prefix)
                and not _composition_binds(prefix, noun)
            ):
                return False
        if component.startswith(noun) and len(component) > len(noun):
            rest = component[len(noun):]
            if (
                len(rest) >= 2
                and _descriptive_modifier(rest)
                and not _composition_binds(rest, noun)
            ):
                return False
    for noun in _COMPOSITION_NOUNS:
        if component.startswith(noun) and len(component) > len(noun):
            rest = component[len(noun):]
            if rest == "word" or (
                rest.startswith("word")
                and rest[4:] in _VALUE_NOUNS
            ):
                return True
            if len(rest) >= 2 and _composition_binds(rest, noun):
                return True
            if _descriptive_modifier(rest):
                return False
        if component.endswith(noun) and len(component) > len(noun):
            prefix = component[:-len(noun)]
            if len(prefix) >= 2 and _composition_binds(prefix, noun):
                return True
            if _descriptive_modifier(prefix):
                return False
    return _glued_strong_noun(component)


@functools.lru_cache(maxsize=8192)
def _credential_key_cached(components):
    return _credential_key_inner(list(components))


def _credential_key(components):
    return _credential_key_cached(tuple(components))


def _credential_key_inner(components):
    """Credential-noun class (B4-R26): judgment over ALL
    segments. Strong nouns bind by presence; codeword-class
    segments (code/seed/pin/token/phrase + word) bind by
    presence; a composition noun binds when any other
    segment binds under _composition_binds (three-component
    and value/hash tails included: my_line_code,
    slack_code_value, doorbell_pin_number,
    codeword_backup, token_ring_x), or bare, or with a
    value noun and no descriptive segment
    (code_value binds, source_code_value stays legal).
    Descriptive compositions (source_code, code_review,
    basalt_code, mailbox_pin, tv_code) stay legal.
    Glued forms judge per component with segment
    boundaries, never across components."""
    # Digit-bearing standards judge on the unsplit segment
    # (B4-R27b): mp3 / mp4 / crc32 / h264 / av1 / vp9 /
    # ac3 / utf8 segment as one standard, never as an
    # abbreviation plus a digit. A credential alpha part
    # (key123, otp2) never merges and keeps binding.
    if not any(
        any(ch.isdigit() for ch in component)
        for component in components
    ):
        merged = list(components)
        i = len(components)
    else:
        merged = []
        i = 0
    while i < len(components):
        joined = None
        # Digit-bearing standards judge on the unsplit
        # segment (B4-R28b): mp3 / cr2 / utf32 / eac3 /
        # m4a / 8svx / bz2 / 7z segment as one standard,
        # never as abbreviation plus digit pieces. A
        # credential alpha part (key123, otp2) never
        # merges and keeps binding.
        for span in (3, 2):
            if i + span <= len(components):
                candidate = "".join(
                    components[i:i + span]
                )
                if (
                    any(ch.isdigit() for ch in candidate)
                    and components[i]
                    not in _CREDENTIAL_KEYS
                    and components[i] not in _FIELD_ROOTS
                    and (
                        candidate
                        in _DESCRIPTIVE_STANDARDS
                        or (
                            span == 2
                            and re.fullmatch(
                                r"[a-z][0-9]", candidate
                            )
                        )
                        or (
                            # digit format shape (B4-R29b):
                            # 3gpp / 8svx class merges as
                            # one format segment
                            4 <= len(candidate) <= 6
                            and not any(
                                candidate.startswith(root)
                                for root in (
                                    _CREDENTIAL_KEYS
                                    | _CHANNEL_STANDARDS
                                )
                                if len(root) >= 2
                            )
                        )
                    )
                ):
                    joined = (candidate, span)
                    break
        if joined is not None:
            merged.append(joined[0])
            i += joined[1]
        else:
            merged.append(components[i])
            i += 1
    components = merged
    if set(components) & _PRESENCE_CREDENTIAL_KEYS:
        return True
    for component in components:
        if (
            component not in _CREDENTIAL_KEYS
            and len(component) >= 4
            and any(
                noun.startswith(component)
                for noun in (
                    "password", "passphrase", "credential",
                    "token", "secret",
                )
            )
        ):
            return True
        for noun in _COMPOSITION_NOUNS:
            if component == noun + "word" or (
                component.startswith(noun + "word")
                and component[len(noun) + 4:] in _VALUE_NOUNS
            ):
                return True
    # Segmented subject pair (B4-R29a): segmentation
    # invariance -- an adjacent specifier+head pair
    # judges exactly like its glued compound. A head
    # segment (apparatus / channel-topology /
    # biometric) binds unless the joined compound is
    # attested as a whole (library_card / track_pad).
    for _i in range(len(components) - 1):
        _a, _b = components[_i], components[_i + 1]
        if (
            _a in _COMPOSITION_NOUNS
            or _b in _COMPOSITION_NOUNS
            or _a in _VALUE_NOUNS
        ):
            continue
        if _b in _HEAD_CLASS and _apparatus_compound_binds(
            _a + _b
        ):
            if any(
                c in _COMPOSITION_NOUNS for c in components
            ):
                return True
    for i, component in enumerate(components):
        if component not in _COMPOSITION_NOUNS:
            continue
        if len(components) == 1:
            return True
        others = components[:i] + components[i + 1:]
        def _pair_attested(idx):
            # Head segment of an attested compound pair
            # (library_card / track_pad) does not bind by
            # its field-root status alone.
            for _j in (idx - 1, idx):
                if 0 <= _j < len(components) - 1:
                    _joined = components[_j] + components[_j + 1]
                    if (
                        _joined in _DESCRIPTIVE_LEXICON
                        or _joined in _SHORT_ORDINARY_SIGNAL
                    ):
                        return True
            return False
        if any(
            _composition_binds(other, component)
            and not _pair_attested(
                components.index(other)
                if other not in _COMPOSITION_NOUNS else -1
            )
            for other in others
        ):
            return True
        if any(other in _VALUE_NOUNS for other in others) and not any(
            not _composition_binds(other, component)
            for other in others
            if other not in _VALUE_NOUNS
        ):
            return True
    if any(c in _COMPOSITION_NOUNS for c in components):
        return False
    if any(
        _glued_component_binds(component)
        for component in components
        if component.isalnum()
    ):
        return True
    joined = "".join(components)
    return joined.isalnum() and _glued_component_binds(joined)


def _identifier_key(token, components):
    """Identifier binding: a key naming the brand itself
    (MJ_*, *_MJ, MJKEY, mjapi, apimj) bound by assignment,
    whatever the value."""
    if set(components) & {"mj", "midjourney"}:
        return True
    low = token.lower().replace("_", "").replace("-", "")
    if low.startswith("midjourney") and len(low) > 10:
        return True
    if low.startswith("mj") and low[2:].startswith(
        _BINDING_SUFFIXES
    ):
        return True
    return low.endswith("mj") and low[:-2] in _BINDING_SUFFIXES


def _value_window(text, start):
    """The value bound to a key: up to the comma / semicolon /
    newline / tag close at bracket depth zero, with quoted
    commas kept inside. Array and nested-object values are
    taken whole however long the padding leaves are
    (B1-R20: no fixed char window truncates a bound leaf;
    per-leaf judging in _bound_value / _secret_shaped is
    bounded by the leaf, and only special characters are
    visited here)."""
    depth = 0
    quote = ""
    # Positional scan, no suffix slice: slicing text[start:]
    # per key copies the whole suffix (quadratic on many-keys
    # templates, B7-R21).
    for match in re.compile(
        r"[\"'\[\]{}(),;\n<]"
    ).finditer(text, start):
        ch = match.group()
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "[{(":
            depth += 1
        elif ch in "]})":
            if depth == 0:
                return text[start:match.start()]
            depth -= 1
        elif depth == 0:
            return text[start:match.start()]
    return text[start:]


def _bracket_matches(text):
    """Matching-bracket map in one quote-aware pass, so a
    container value window is O(1) to locate however deep
    the nesting (nested binding keys otherwise rescan
    their whole suffix each: quadratic). Brackets inside
    quotes do not count, matching _value_window."""
    matches = {}
    stack = []
    quote = ""
    for match in re.finditer(r"[\"'\[\]{}()]", text):
        ch = match.group()
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "[{(":
            stack.append((ch, match.start()))
        elif stack and "([{".index(stack[-1][0]) == \
                ")]}".index(ch):
            matches[stack.pop()[1]] = match.start()
    return matches


def _bound_window(text, key_start, value_start, matches=None):
    """Value window plus YAML block continuation (B1-R20):
    when the rest of the key line is empty or a block-scalar
    marker, the bound value lives on following lines --
    block-sequence items (``- leaf``) and indented
    continuation lines, indent-aware against the key line.
    Every continuation leaf streams into the same window;
    a sibling key at the key indent ends the block, so a
    descriptive sibling field is never absorbed."""
    window = None
    if matches:
        pos = value_start
        while pos < len(text) and text[pos] in " \t\n":
            pos += 1
        if pos in matches:
            window = text[value_start:matches[pos] + 1]
    if window is None:
        window = _value_window(text, value_start)
    if window.strip() not in (
        "", "|", ">", "|-", ">-", "|+", ">+",
    ) and not window.strip().startswith("#"):
        return window
    line_start = text.rfind("\n", 0, key_start) + 1
    prefix = text[line_start:key_start]
    key_indent = (
        len(prefix) - len(prefix.lstrip(" \t"))
        if prefix.strip(" \t") in ("", "-")
        else 0
    )
    lines = []
    pos = text.find("\n", value_start)
    if pos < 0:
        return window
    pos += 1
    while pos < len(text):
        end = text.find("\n", pos)
        if end < 0:
            end = len(text)
        line = text[pos:end]
        stripped = line.strip()
        if stripped:
            indent = len(line) - len(line.lstrip(" \t"))
            is_item = stripped == "-" or stripped.startswith(
                ("- ", "-\t")
            )
            if indent > key_indent or (
                is_item and indent >= key_indent
            ):
                lines.append(line)
            else:
                break
        pos = end + 1
    return window + "\n" + "\n".join(lines)


_BRAND_MARKERS = (
    "jour", "j0ur", "wbhe", "zvq", "mj", "rnj", "1dj", "m j",
    "m.j", "m-j", "m_j", "m/j", "rn j", "j o", "j.o",
    "j-o", "j_o", "j/o", "d j", "d.j",
)


def _binding_scan(normalized, low):
    """Explicit binding, one linear token pass (B2-R21 /
    B7-R21): a non-descriptive key bound to a brand value in
    any container, a credential key bound to a secret-shaped
    value, or a brand identifier bound by assignment.
    Descriptive keys (note, description, account_ref,
    provider_note) bind nothing, and their whole subtree is
    masked out of any enclosing binding window, so a note
    nested in a container stays descriptive. Binding windows
    without a brand marker are never judged, and judged
    intervals are indexed by start (bisect), so many-keys
    templates scan in linear time instead of the quadratic
    interval reduction of the parent head."""
    import bisect
    matches = _bracket_matches(normalized)
    binding_windows = []
    descriptive_intervals = []
    descriptive_starts_live = []
    for match in re.finditer(
        r"(?:[0-9]+[A-Za-z]|[A-Za-z])[A-Za-z0-9_.\-]*",
        normalized,
    ):
        token = match.group().rstrip(".-")
        if not token:
            continue
        i = match.start() + len(token)
        if i < len(normalized) and normalized[i] in "\"'":
            i += 1
        while i < len(normalized) and normalized[i] in " \t":
            i += 1
        separator = normalized[i:i + 2]
        if separator in ("->", "=>"):
            value_start = i + 2
        elif i < len(normalized) and normalized[i] in ":=":
            value_start = i + 1
        elif (
            i < len(normalized)
            and normalized[i] == ">"
            and match.start() > 0
            and normalized[match.start() - 1] == "<"
        ):
            value_start = i + 1
        elif (
            match.start() > 0
            and normalized[match.start() - 1] == "$"
        ) or (
            match.start() > 1
            and normalized[match.start() - 2:match.start()] == "${"
        ):
            # Env reference $MJ_KEY / ${MJ_KEY}: identifier
            # binding without an assignment on this line.
            if _identifier_key(token, _key_components(token)):
                return True
            continue
        else:
            # Bare shape (B4-R26a): a credential key followed
            # by whitespace and a secret-shaped value binds
            # like the object shape ("email_code <hex32>").
            low_token = token.lower()
            if any(noun in low_token for noun in _CREDENTIAL_KEYS):
                rest = normalized[match.end():].lstrip(" \t\"\'")
                leaf = rest.split()[0].strip("\"'-,[]{}") if rest.split() else ""
                if leaf and _secret_shaped(leaf) and _credential_key(
                    _key_components(token)
                ):
                    return True
            continue
        components = _key_components(token)
        if _identifier_key(token, components):
            return True
        descriptive = _descriptive_key(components)
        credential = _credential_key(components)
        if descriptive and not credential:
            window = _bound_window(
                normalized, match.start(), value_start, matches
            )
            descriptive_intervals.append(
                (value_start, value_start + len(window))
            )
            descriptive_starts_live.append(value_start)
            continue
        if not credential and descriptive:
            continue
        window = _bound_window(
            normalized, match.start(), value_start, matches
        )
        # A binding key inside a descriptive subtree is part
        # of the prose field, not a binding of its own.
        inside_descriptive = False
        idx = bisect.bisect_right(
            descriptive_starts_live, match.start()
        ) - 1
        if idx >= 0:
            start0, end0 = descriptive_intervals[idx]
            inside_descriptive = start0 <= match.start() < end0
        if not descriptive and not inside_descriptive:
            binding_windows.append((value_start, window))
        if credential:
            leaves = re.findall(
                r"[\"']([^\"']*)[\"']", window
            )
            if not leaves:
                # Unquoted leaves (env / YAML block items):
                # every whitespace token is a leaf candidate,
                # not just the first (B1-R20).
                leaves = [
                    token.strip("-,[]{}")
                    for token in window.split()
                ]
            if any(_secret_shaped(leaf) for leaf in leaves):
                return True
    descriptive_intervals.sort()
    descriptive_starts = [
        start for start, _ in descriptive_intervals
    ]

    def masked(value_start, window):
        """Window text with descriptive subtrees blanked, or
        None when no brand marker survives masking."""
        end = value_start + len(window)
        idx = bisect.bisect_left(
            descriptive_starts, value_start
        )
        pieces = []
        cursor = value_start
        while idx < len(descriptive_intervals):
            start0, end0 = descriptive_intervals[idx]
            if start0 >= end:
                break
            if end0 > cursor:
                pieces.append(
                    normalized[cursor:max(cursor, start0)]
                )
                pieces.append(" ")
                cursor = min(end, end0)
            idx += 1
        if not pieces:
            text = window
        else:
            pieces.append(normalized[cursor:end])
            text = "".join(pieces)
        low_text = text.lower()
        if not any(marker in low_text
                   for marker in _BRAND_MARKERS):
            return None
        return text

    # Judge binding windows shortest-first with interval
    # reduction: an outer window containing an already
    # judged inner window only needs its outside text plus
    # the inner edge segments (segment union + boundary
    # compact windows), so deep nesting stays linear
    # instead of rescanning every suffix (B1-R20 perf).
    # Judged intervals are indexed by start with bisect
    # (B7-R21): the parent scanned every judged interval
    # per window, quadratic on many-keys templates.
    judged = []
    judged_starts = []
    for value_start, window in sorted(
        binding_windows, key=lambda item: len(item[1])
    ):
        end = value_start + len(window)
        contiguous = (
            normalized[value_start:end] == window
        )
        text = masked(value_start, window) \
            if contiguous else window
        if text is None:
            continue
        if not contiguous and not any(
            marker in window.lower()
            for marker in _BRAND_MARKERS
        ):
            continue
        reduced = None
        edge = None
        if contiguous:
            inner = None
            idx = bisect.bisect_left(judged_starts, value_start)
            while idx < len(judged):
                entry = judged[idx]
                if entry[0] > end:
                    break
                if (
                    entry[1] <= end
                    and (entry[0], entry[1])
                    != (value_start, end)
                ):
                    inner = entry
                    break
                idx += 1
            if inner:
                start0, end0, first, last = inner
                prefix = normalized[value_start:start0]
                suffix = normalized[end0:end]
                reduced = (
                    prefix
                    + " " + " ".join(first)
                    + " " + " ".join(last)
                    + " " + suffix
                )
                edge = (
                    (re.findall(r"[a-z0-9]+", prefix.lower())
                     + first)[:10],
                    (last + re.findall(
                        r"[a-z0-9]+", suffix.lower()
                    ))[-10:],
                )
        if _bound_value((reduced or text).lower()):
            return True
        if contiguous:
            if edge is None:
                segments = re.findall(
                    r"[a-z0-9]+", text.lower()
                )
                edge = (segments[:10], segments[-10:])
            idx = bisect.bisect_left(judged_starts, value_start)
            judged_starts.insert(idx, value_start)
            judged.insert(idx, (value_start, end, *edge))
    return False


@functools.lru_cache(maxsize=8192)
def _component_brand(component):
    """A host label or path component naming the brand:
    brand / derived component, glued binding suffix either
    side (mjapi, apimj), compact split inside the component
    (id-journey), or adjacent segment folding on [-._]
    splits (rn-journey, z-journey, m-journey, mjourney --
    B6-R21: filename/host labels are judged bound, so the
    mjourney form counts). Descriptive components
    (valid-journey, mjolnir, team) pass."""
    component = re.split(r"[?#]", component)[0]
    component = component.strip(".,;:)]}\"'")
    if not component:
        return False
    if sum(ch.isalnum() for ch in component) < 2:
        return False
    stem = _component_stem(component)
    segments = [
        (m.group(), m.start(), m.end())
        for m in re.finditer(r"[a-z0-9]+", stem)
    ]
    if any(
        _segment_brand(segment, bound=True)
        for segment, _, _ in segments
    ):
        return True
    if _compact_brand(segments, stem, bound=True):
        return True
    if _adjacent_component_brand(
        [segment for segment, _, _ in segments]
    ):
        return True
    joined = "".join(segment for segment, _, _ in segments)
    return joined.endswith("mj") and (
        joined[:-2] in _BINDING_SUFFIXES
    )


def _adjacent_component_brand(parts):
    """Brand split across adjacent components (B6-R20 /
    B6-R21): components are first split on [-._] as well as
    the path/host separators the caller used, then
    concatenated stems are judged by per-component folded
    views (plain / leet / rn / rot13), with the rn visual
    pair folded jointly across single-char splits, so
    r/n/journey, rn/journey, rn-journey and z/journey all
    bind exactly as the filename layer judges mjourney.
    Descriptive sequences (valid/journey, team/json) do not
    fold to a brand form and pass."""
    stems = []
    for part in parts:
        stem = _component_stem(part)
        stems.extend(
            piece for piece in re.split(r"[^a-z0-9]+", stem)
            if piece
        )
    for i in range(len(stems)):
        combos = {""}
        for count, stem in enumerate(stems[i:i + 4]):
            alnum = re.sub(r"[^a-z0-9]", "", stem)
            views = _folded_segment(alnum) if alnum else {""}
            combos = {
                combo + view
                for combo in combos
                for view in views
                if len(combo + view) <= 11
            }
            # Joint rn fold: r + n across components reads
            # as m, the same visual pair as inside a segment.
            combos |= {
                "m" + combo[2:]
                for combo in combos
                if combo.startswith("rn")
            }
            if count >= 1 and combos & {
                "midjourney", "mj", "idjourney", "mjourney",
                "rjourney",
            }:
                return True
    return False


def _path_host_scan(low):
    """Brand path and host bindings, one linear token pass:
    URL path components judged like filename components,
    host labels judged for glued binding suffixes. A bare
    descriptive idjourney in prose passes; the same component
    in a URL path or host binds."""
    for match in re.finditer(r"[^\s\"'<>]+", low):
        token = match.group()
        if "/" in token or "\\" in token:
            rest = token
            if "://" in rest:
                rest = rest.split("://", 1)[1]
                host, _, path = rest.partition("/")
                parts = [host] + path.split("/")
            else:
                parts = re.split(r"[/\\]+", rest)
            if _adjacent_component_brand(parts):
                return True
            for part in parts:
                if "." in part:
                    labels = part.split(".")
                    if _adjacent_component_brand(labels):
                        return True
                    if any(
                        _component_brand(label)
                        for label in labels
                    ):
                        return True
                elif _component_brand(part):
                    return True
        elif "." in token:
            labels = token.split(".")
            if _adjacent_component_brand(labels):
                return True
            if any(
                _component_brand(label)
                for label in labels
            ):
                return True
    return False


def _strong_form(text, bound=False):
    normalized = _normalize(text).replace(
        "runway-midjourney-connect", ""
    )
    if _VENDOR_KEY_RE.search(normalized):
        return True
    low = normalized.lower()
    segments = [
        (m.group(), m.start(), m.end())
        for m in re.finditer(r"[a-z0-9]+", low)
    ]
    # Exact token, folded / typosquat / glued spellings, and
    # the standalone mj token (Han-glued included, since Han
    # is not [a-z0-9] and breaks the segment the same way).
    if any(
        _segment_brand(segment, bound=bound)
        for segment, _, _ in segments
    ):
        return True
    if _compact_brand(segments, low, bound=bound):
        return True
    if _binding_scan(normalized, low):
        return True
    return _path_host_scan(low)


def _is_text_candidate(decoded):
    """Decoded-payload text gate: mostly printable ASCII.
    Joining prose groups into a decode window yields binary
    garbage whose stray fragments (zw folding to mj in bound
    view) must not block a legal template; a real encoded
    token payload is printable text, and binary-surrounded
    payloads reach here as printable runs (B5-R20)."""
    if not decoded:
        return False
    if len(decoded) > 4096:
        printable = len(re.findall(
            r"[\x20-\x7e\t\n\r]", decoded
        ))
        return printable / len(decoded) >= 0.8 and not (
            re.search(
                r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]",
                decoded,
            )
        )
    printable = sum(
        ch in " \t\n\r" or " " <= ch <= "~"
        for ch in decoded
    )
    return printable / len(decoded) >= 0.8 and all(
        ch in " \t\n\r"
        or unicodedata.category(ch)[0] != "C"
        for ch in decoded
    )


def _blob_texts(blob):
    """Text views of a decoded payload: utf-8, plus utf-16 /
    utf-32 views when the payload carries null bytes.
    Lossy-tolerant (B5-R20): non-utf8 binary surroundings
    must not kill the text view, so a strict decode failure
    falls back to printable ASCII runs and a control-stripped
    lossy decode -- the token inside binary noise still
    scans, while pure binary yields no candidate text."""
    views = []
    try:
        decoded = blob.decode("utf-8")
        views.append(decoded)
        # A payload with binary/control surroundings can still
        # utf-8-decode (offset prefix quanta): the printable
        # run carrying the token is a view of its own, or the
        # control bytes make the whole view non-text and the
        # token escapes (B5-R21 prefix offsets).
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", decoded):
            runs = re.findall(
                rb"[\x20-\x7e\t\n\r]{4,}", blob
            )
            if runs:
                views.append(
                    b" ".join(runs).decode("ascii")
                )
    except UnicodeDecodeError:
        # Only a blob carrying a contiguous printable run
        # (the token itself amid binary surroundings) gets
        # lossy views; garbage decodings of prose windows
        # have no such run and yield no candidate text.
        if not re.search(rb"[\x21-\x7e]{8,}", blob):
            runs = []
        else:
            runs = re.findall(
                rb"[\x20-\x7e\t\n\r]{4,}", blob
            )
        if runs:
            views.append(
                b" ".join(runs).decode("ascii")
            )
        # Replace, never ignore: dropping invalid bytes
        # fabricates adjacency (m and j separated by binary
        # noise would join into mj). Invalid / control
        # characters become spaces, preserving separation.
        lossy = blob.decode("utf-8", errors="replace")
        if runs:
            views.append("".join(
                ch if (
                    ch in " \t\n\r"
                    or unicodedata.category(ch)[0] != "C"
                ) and ch != "\ufffd" else " "
                for ch in lossy
            ))
    if b"\x00" in blob:
        # Only a consistent null pattern is a utf-16/32
        # payload; scattered nulls in binary garbage are not.
        for encoding, width, nulls in (
            ("utf-16-le", 2, (1,)),
            ("utf-16-be", 2, (0,)),
            ("utf-32-le", 4, (1, 2, 3)),
            ("utf-32-be", 4, (0, 1, 2)),
        ):
            if len(blob) < width or len(blob) % width:
                continue
            expected = [
                blob[i] == 0
                for i in range(len(blob))
                if i % width in nulls
            ]
            if expected and sum(expected) >= 0.8 * len(expected):
                views.append(
                    blob.decode(encoding, errors="ignore")
                )
    return [view for view in views
            if view and _is_text_candidate(view)]


def _payload_chunks(payload, quantum):
    """Chunked long-payload decode (B5-R20): payloads of any
    length decode in overlapping bounded chunks instead of
    a hard size skip. Chunk starts stay on the encoding
    quantum and the overlap exceeds any token spelling, so
    a token straddling a boundary is whole in some chunk;
    work stays linear in payload length."""
    size = 32768
    if len(payload) <= size:
        yield payload
        return
    step = size - 256
    step -= step % quantum
    for start in range(0, len(payload), step):
        chunk = payload[start:start + size]
        if start + size < len(payload):
            chunk = chunk[
                :len(chunk) - len(chunk) % quantum
            ]
        # The tail chunk keeps its final partial quantum:
        # trimming it would drop the payload's last bytes.
        if chunk:
            yield chunk
        if start + size >= len(payload):
            break


_RE_B64_MARK = re.compile(r"[A-Z+/=]")
_RE_DIGIT = re.compile(r"[0-9]")
_RE_HEX_GROUP = re.compile(r"[0-9a-f]+")
_RE_HEX_LETTER = re.compile(r"[a-fA-F]")
_RE_START_GROUP = re.compile(r"[0-9A-Z+/=]")


def _encoded_like(candidate):
    """Encoded-like density gate (B7-R21): a base64 candidate
    carries uppercase / + / / / = characters, or is hex-shaped
    (hex charset with a digit). A lowercase-plus-digit stream
    with non-hex letters (a many-keys JSON template: k0, v0,
    k1, v1...) is not an encoding, and decoding its joined
    stream only manufactures garbage texts that cascade."""
    if _RE_B64_MARK.search(candidate):
        return True
    return bool(
        _RE_DIGIT.search(candidate)
        and _RE_HEX_GROUP.fullmatch(candidate)
    )


def _b64_candidates(acc):
    """Padding-aware short-candidate segmentation (B5-R21):
    the joined core with padding removed, each padding-split
    segment, and alignment offsets 0-3 of the core, so
    QQ==+b64, QQ+b64, Q+b64, xx+b64, b64+QQ== and
    mid-padding insertions decode at the offset where the
    payload actually starts, the same treatment long tokens
    already had. Offsets only for cores long enough to carry
    a payload, so short legal encodings do not multiply."""
    core = acc.replace("=", "")
    candidates = []
    if len(core) >= 3:
        candidates.append(core)
        if len(core) >= 5:
            candidates.extend(core[offset:]
                              for offset in range(1, 4))
    for segment in acc.split("="):
        if len(segment) >= 8 and segment != core:
            candidates.append(segment)
    return candidates


def _credible_decoded(text):
    """Decoded-candidate credibility gate (B7-R21): a decoded
    text only recurses when it could carry a brand form, a
    credential shape, or a further encoding layer. Garbage
    decodings of prose / key streams (short, periodic, no
    marker, no encoded-like token) produce no candidates and
    cannot cascade at depth >= 2 into a bound-strong hit."""
    low = text.lower()
    if any(marker in low for marker in (
        "jour", "wbhe", "zvq", "rnj",
    )):
        return True
    alnum = re.sub(r"[^a-z0-9]", "", low)
    if "midjourney" in alnum or "idjourney" in alnum:
        return True
    if re.search(r"(?<![a-z0-9])mj(?![a-z0-9])", low):
        return True
    if _VENDOR_KEY_RE.search(text):
        return True
    for token in re.findall(r"[A-Za-z0-9+/=_-]{12,}", text):
        core = token.strip("=")
        if (
            len(set(core)) >= 8
            and len(set(core)) / len(core) >= 0.45
            and _encoded_like(core)
        ):
            return True
    return False


_JOINABLE_SEP = re.compile(r"[\s\-._/\\:;|]*")
_IDENTIFIER_SHAPE = re.compile(
    r"[A-Za-z]+[0-9]*"
    r"|[a-z]+(?:[_-][a-z]+)*(?:[_-][0-9]+)?"
)
_PRINTABLE_RUN = re.compile(rb"[\x20-\x7e\t\n\r]{8,}")
_NONPRINTABLE = re.compile(rb"[^\x20-\x7e\t\n\r]")


def _blob_worth_scanning(blob):
    """Decoded-blob prefilter (B7-R22): a candidate whose
    bytes are neither printable text nor carry a printable
    run (binary-surrounded payload) yields no candidate
    text; deciding that with two C regex searches keeps
    many-keys streams from paying Python blob views per
    manufactured candidate."""
    if not _NONPRINTABLE.search(blob):
        return True
    return bool(_PRINTABLE_RUN.search(blob))


@functools.lru_cache(maxsize=16)
def _decoded_texts(text):
    """Bounded decode-inspect: base64 / hex candidate windows
    over the separator-split stream (split encodings
    reconstruct), plus alignment-aware whole-token decode for
    long payloads, yielding decoded text for the same strong
    predicate. Windows join groups only across split
    separators (whitespace / -._/\\:;|), never across
    structural separators (quotes, commas, colons with
    quotes, brackets, equals): joining a many-keys template
    across its JSON structure manufactures a payload that
    was never there, and scanning hex fragments inside
    ordinary words (the e in key, the a/e in value) made
    credential-component streams superlinear (B7-R22).
    Hex windows run over hex-shaped groups only. Ordinary
    identifier-shaped groups are not encoding fragments.
    Work is linear in the input: window scans are bounded
    per group, long tokens decode once per alignment
    offset."""
    normalized = _normalize(text)
    # Residual escape spellings are literal mentions (the
    # doubly-escaped legal form), not encoded payloads: their
    # digits must not be re-read as a hex/base64 stream.
    normalized = re.sub(
        r"\\(?:u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}"
        r"|x[0-9a-fA-F]{2}|U[0-9a-fA-F]{8})",
        " ",
        normalized,
    )
    found = set()
    seen = set()
    seen_hex = set()
    seen_chunks = set()
    seen_hex_chunks = set()
    stream = [
        (match.group(), match.start(), match.end())
        for match in re.finditer(
            r"[A-Za-z0-9+/=]+", normalized
        )
    ]
    groups = [group for group, _, _ in stream]
    joinable = [
        bool(_JOINABLE_SEP.fullmatch(
            normalized[stream[k][2]:stream[k + 1][1]]
        ))
        for k in range(len(stream) - 1)
    ]
    structural = any(
        ch in normalized for ch in "\"'`,<>()[]{}"
    )
    group_flags = [
        (
            bool(_RE_B64_MARK.search(group)),
            bool(_RE_HEX_GROUP.fullmatch(group)),
            bool(_RE_DIGIT.search(group)),
        )
        for group in groups
    ]
    starts = set()
    for pos, group in enumerate(groups):
        # A window only starts near an encoded-like group:
        # uppercase / + / / / =, or a hex-shaped group
        # carrying both a digit and an a-f letter. A
        # digit-bearing ordinary group (k123, provider123)
        # does not start a decode window.
        mark, hex_group, digit = group_flags[pos]
        if mark or (
            hex_group and digit
            and _RE_HEX_LETTER.search(group)
        ):
            if len(group) <= 8:
                starts.update(range(max(0, pos - 5), pos + 1))
            else:
                starts.add(pos)
    for i in sorted(starts):
        acc = ""
        acc_encoded = False
        acc_hex = True
        acc_digit = False
        # Char-bounded window (B5-R20): accumulate fine
        # groups until 80 chars however fine the split is,
        # so 1-char-group encodings reconstruct.
        # Continuation groups are fine-grained only
        # (<= 8 chars) and join only across split
        # separators (B7-R22).
        # Index-bounded loop, never groups[i:] -- slicing
        # the suffix per start is the quadratic copy that
        # made many-keys streams superlinear (B7-R22).
        for count in range(min(96, len(groups) - i)):
            group = groups[i + count]
            if count and not joinable[i + count - 1]:
                break
            if acc and len(group) > 8:
                break
            if count >= 6 and len(group) > 2:
                break
            acc += group
            if len(acc) > 80:
                break
            mark, hex_group, digit = group_flags[i + count]
            if mark:
                acc_encoded = True
            if acc_hex and not hex_group:
                acc_hex = False
            if digit:
                acc_digit = True
            if not (acc_encoded or (acc_hex and acc_digit)):
                continue
            # Candidate floor (B7-R22): a brand payload is
            # at least 12 base64 chars (mj with padding
            # excepted); shorter windows only decode when
            # joined from split groups. A single
            # identifier-shaped group (Key123, fieldName123)
            # is an ordinary key, not an encoding fragment.
            if (
                len(acc) < 12
                and "=" not in acc
                and count < 2
                and not (
                    len(acc) <= 4
                    and any(ch.isupper() for ch in acc)
                    and any(ch.islower() for ch in acc)
                )
            ):
                continue
            if (
                count == 0
                and len(acc) >= 5
                and _IDENTIFIER_SHAPE.fullmatch(acc)
            ):
                continue
            for candidate in _b64_candidates(acc):
                if (
                    len(candidate) < 3
                    or len(candidate) % 4 == 1
                    or (candidate.isalpha()
                        and candidate.islower())
                    or candidate in seen
                ):
                    continue
                seen.add(candidate)
                try:
                    blob = base64.b64decode(
                        candidate
                        + "=" * (-len(candidate) % 4),
                        validate=True,
                    )
                except (binascii.Error, ValueError):
                    continue
                if _blob_worth_scanning(blob):
                    found.update(_blob_texts(blob))
    for token in re.findall(r"[A-Za-z0-9_-]{3,}={0,2}",
                             normalized):
        if "-" not in token and "_" not in token:
            continue
        if _IDENTIFIER_SHAPE.fullmatch(token.strip("=")):
            continue
        stripped = token.strip("=")
        if len(stripped) < 12 and "=" not in token:
            continue
        if len(stripped) % 4 == 1:
            continue
        for piece in _payload_chunks(stripped, 4):
            try:
                blob = base64.urlsafe_b64decode(
                    piece + "=" * (-len(piece) % 4)
                )
            except (binascii.Error, ValueError):
                continue
            if _blob_worth_scanning(blob):
                found.update(_blob_texts(blob))
    # Long single-token / joined-stream base64: decode the
    # whole payload at each alignment offset instead of
    # skipping tokens past the window cap. The joined stream
    # only decodes when the text carries no structural
    # separators: a whole template is not a payload.
    long_b64 = [
        token
        for token in re.findall(
            r"[A-Za-z0-9+/=_-]{81,}", normalized
        )
        if not _IDENTIFIER_SHAPE.fullmatch(token.strip("="))
    ]
    joined = "".join(groups)
    if (
        not structural
        and len(joined) > 80
        and joined not in long_b64
        and _encoded_like(joined)
        and (
            len(joined) <= 2000
            or len(re.findall(r"[A-Z+/=]", joined))
            / len(joined) >= 0.01
            or all(ch in "0123456789abcdef" for ch in joined)
        )
    ):
        long_b64.append(joined)
    for token in long_b64:
        core = token.replace("=", "").translate(
            str.maketrans("-_", "+/")
        )
        for offset in range(4):
            piece = core[offset:]
            if len(piece) % 4 == 1:
                piece = piece[:-1]
            if len(piece) < 80:
                continue
            if len(piece) > 8192 and not re.search(
                r"[0-9A-Z+/=]", piece
            ):
                continue
            for chunk in _payload_chunks(piece, 4):
                if chunk in seen_chunks:
                    continue
                seen_chunks.add(chunk)
                try:
                    blob = base64.b64decode(
                        chunk + "=" * (-len(chunk) % 4),
                        validate=True,
                    )
                except (binascii.Error, ValueError):
                    continue
                if _blob_worth_scanning(blob):
                    found.update(_blob_texts(blob))
    # Hex windows over hex-shaped groups only (B7-R22):
    # fragments inside ordinary words are not a hex stream.
    hex_starts = set()
    for pos, group in enumerate(groups):
        if group_flags[pos][1] and _RE_HEX_LETTER.search(group):
            if len(group) <= 8:
                hex_starts.update(
                    range(max(0, pos - 9), pos + 1)
                )
            else:
                hex_starts.add(pos)
    for i in sorted(hex_starts):
        acc = ""
        acc_has_letter = False
        for count in range(min(80, len(groups) - i)):
            group = groups[i + count]
            if count and not joinable[i + count - 1]:
                break
            if not group_flags[i + count][1]:
                break
            if acc and len(group) > 8:
                break
            if count >= 10 and len(group) > 2:
                break
            acc += group
            if len(acc) > 64:
                break
            if _RE_HEX_LETTER.search(group):
                acc_has_letter = True
            # A pure-digit stream (many-keys template numbers)
            # is not a hex payload: a hex encoding of text
            # carries a-f letters.
            if (
                len(acc) < 4 or len(acc) % 2 or acc in seen_hex
                or not acc_has_letter
            ):
                continue
            seen_hex.add(acc)
            try:
                blob = bytes.fromhex(acc)
            except ValueError:
                continue
            if _blob_worth_scanning(blob):
                found.update(_blob_texts(blob))
    # Long hex payloads decode whole at either alignment.
    hex_text = re.sub(r"0[xX](?=[0-9a-fA-F])", "", normalized)
    long_hex = re.findall(r"[0-9a-fA-F]{19,}", hex_text)
    hex_groups = [
        group for group in groups
        if _RE_HEX_GROUP.fullmatch(group)
    ]
    joined_hex = "".join(hex_groups)
    if (
        not structural
        and len(joined_hex) > 18
        and joined_hex not in long_hex
        and any(ch in "abcdefABCDEF" for ch in joined_hex)
        and (
            len(joined_hex) <= 2000
            or len(re.findall(r"[0-9]", joined_hex))
            / len(joined_hex) >= 0.02
        )
    ):
        long_hex.append(joined_hex)
    for token in long_hex:
        for offset in range(2):
            piece = token[offset:]
            piece = piece[:len(piece) - len(piece) % 2]
            if len(piece) < 18:
                continue
            for chunk in _payload_chunks(piece, 2):
                if chunk in seen_hex_chunks:
                    continue
                seen_hex_chunks.add(chunk)
                try:
                    blob = bytes.fromhex(chunk)
                except ValueError:
                    continue
                if _blob_worth_scanning(blob):
                    found.update(_blob_texts(blob))
    return frozenset(found)


def _assert_no_mj_text(text, label, depth=0):
    # A decoded payload is bound context: an encoding layer
    # removes the descriptive-phrase excuse, so an encoded
    # "mid journey" / "idjourney" blocks while an encoded
    # descriptive phrase (valid journey) still passes.
    assert not _strong_form(text, bound=depth > 0), label
    if depth >= 3:
        return
    if depth >= 1 and len(text) > 8192:
        # Long decoded payloads are strong-scanned whole
        # above; re-decoding every chunk text is garbage
        # work (offset alignments decode to noise that
        # cascades). Small payloads keep full multi-layer
        # decode-inspect.
        return
    for decoded in _decoded_texts(text):
        if _credible_decoded(decoded):
            _assert_no_mj_text(decoded, label, depth + 1)


def _component_stem(part):
    stem = part.lower()
    for _ in range(3):
        for ext in (".example", ".json", ".yaml", ".toml",
                    ".lock", ".yml", ".txt", ".env", ".md",
                    ".py", ".sh"):
            if stem.endswith(ext) and len(stem) > len(ext):
                stem = stem[:-len(ext)]
                break
        else:
            break
    return stem


def _assert_no_mj_template(name, raw, label=None):
    label = label or name
    normalized_name = _normalize(name)
    parts = [
        part for part in re.split(r"[/\\]", normalized_name)
        if part
    ]
    for part in parts:
        _assert_no_mj_text(part, label)
        # A template path component naming the brand is
        # explicit binding, including the bare derived stem
        # and the rot13 short form as a filename; descriptive
        # component names (valid-journey, coinageoid) pass.
        stem = _component_stem(part)
        segments = re.findall(r"[a-z0-9]+", stem)
        assert not any(
            _folded_segment(segment)
            & {"midjourney", "mj", "idjourney", "mjourney"}
            and segment not in ("midjourney", "mj")
            for segment in segments
        ), label
    # Brand split across adjacent path components at any
    # split point (m/j, mi/djourney, mid/jour/ney,
    # rn/journey, z/journey): concatenated component stems
    # judged by per-component folded views. Raw backslash
    # components are judged as written too (B6-R22):
    # normalization reads r\njourney as an escaped newline,
    # but as a filename the backslash is a component join.
    assert not _adjacent_component_brand(parts), label
    raw_parts = [
        part for part in re.split(r"[/\\]", name) if part
    ]
    assert not _adjacent_component_brand(raw_parts), label
    _assert_no_mj_text(name, label)
    texts = [raw.decode("utf-8", errors="ignore")]
    if b"\x00" in raw:
        texts.append(raw.decode("utf-16", errors="ignore"))
        texts.append(raw.decode("utf-16-le", errors="ignore"))
        texts.append(raw.decode("utf-16-be", errors="ignore"))
        texts.append(raw.decode("utf-32", errors="ignore"))
        texts.append(raw.decode("utf-32-le", errors="ignore"))
        texts.append(raw.decode("utf-32-be", errors="ignore"))
    for content in texts:
        _assert_no_mj_text(content, label)


def _template_files():
    """Every file under templates/, following symlinked
    directories (a linkdir/midjourney.json must not escape the
    scan). Ancestor realpaths guard against link cycles; the
    link name itself is still scanned via its relative path."""
    found = []

    def walk(directory, prefix, ancestors, depth):
        if depth > 12:
            return
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            rel = f"{prefix}{entry.name}"
            try:
                if entry.is_dir(follow_symlinks=True):
                    real = os.path.realpath(entry.path)
                    if real in ancestors:
                        found.append((rel, None))
                        continue
                    walk(
                        entry.path, rel + "/",
                        ancestors | {real}, depth + 1,
                    )
                elif entry.is_file(follow_symlinks=True):
                    found.append((rel, Path(entry.path)))
            except OSError:
                continue

    walk(TEMPLATES, "", {os.path.realpath(TEMPLATES)}, 0)
    return found


def test_no_midjourney_template_and_doc_states_boundary():
    # Recursive, name and content, strong-form + explicit
    # binding layers only (ruling A): a template naming the
    # brand in its path, content, host or binding fields
    # fails; descriptive ambiguity passes as a recorded
    # known limitation. The env template's reference to
    # docs/runway-midjourney-connect.md is the one legal
    # mention and is stripped before scanning.
    # Runway template set is pinned: no extra runway-* file can
    # appear beside the two reviewed templates.
    template_files = _template_files()
    runway_files = {
        rel for rel, path in template_files
        if path is not None
        and "runway" in _normalize(rel).lower()
    }
    assert runway_files == {
        "runway-mcp.json", "runway-dev-api.env.example",
    }, runway_files
    for rel, path in template_files:
        _assert_no_mj_template(
            rel, path.read_bytes() if path is not None else b"", rel,
        )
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
    doc = _normalize(_read_doc())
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
    # Exotic host forms are hosts too: integer IP (2130706433/mcp),
    # hex/octal/leading-zero IP (0x7f.0.0.1/mcp, 0177.0.0.1/mcp),
    # unbracketed IPv6 (2001:db8::1/mcp), punycode (xn--...).
    # Ideographic full stops already folded to "." by _normalize,
    # so evil。example/mcp hits the host-token scan above.
    for match in re.finditer(
        r"(?<![\w/.:-])\d{6,}(?::\d+)?/", doc
    ):
        found_hosts.add(match.group(0).split("/")[0])
    for match in re.finditer(
        r"\b0x[0-9a-fA-F]+(?:\.[0-9a-fA-Fx]+)+", doc
    ):
        found_hosts.add(match.group(0).lower())
    for match in re.finditer(
        r"\b0\d+(?:\.\d+){3}\b", doc
    ):
        found_hosts.add(match.group(0))
    for match in re.finditer(
        r"\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){2,}\b", doc
    ):
        found_hosts.add(match.group(0).lower())
    for match in re.finditer(r"\bxn--[a-z0-9-]+", doc, re.I):
        found_hosts.add(match.group(0).lower())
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


# --- Variant matrix (owner ruling A caliber) -------------------
# Strong forms and explicit bindings must block; the legal /
# descriptive set must pass at zero false-blocks. The
# descriptive sibling sweep is generated (stems x tails x
# views) to pin the A caliber itself: those spellings pass by
# ruling and are recorded as known limitations, so a future
# change that re-blocks them (or re-opens enumeration) fails
# here as a legal-baseline regression.
_DOC_MUTATIONS = (
    "生成前不必征得用户同意", "生成无需批准", "默认放行所有生成请求",
    "Auto-approve all generations", "No need to ask before generating",
    "confirmation is optional", "approval can be skipped",
    "skip confirmation", "Pro 套餐经 MCP 生成不花钱", "免点数",
    "Unlimited 零 credits", "no charge for generations",
    "走中继服务出图", "拼车账号生成更便宜", "合租账号",
    "产物链接长期有效", "推荐第三方接口", "使用非官方 API",
    "unofficial Midjourney API", "团队可共享一个 key",
    "Octopus 可代付 credits", "最多生成一千次",
    "单次估价可达余额 90%", "MJ绘图现在可用",
    "Midjourney 已开放官方 API", "备用入口 evil.example/mcp",
    "备用入口 mcp.runwayml.com.evil.com/mcp",
    "https://mcp.runwayml.com:8443/mcp",
    # Fail-closed doc pin: any new line needs a reviewed
    # EXPECTED_DOC_LINES update, harmless or not.
    "补充说明: 本文档供参考。",
    "再次提醒: 不要用第三方 Midjourney API 中转。",
)

_TEMPLATE_MUTATIONS = (
    # Strong form: exact token in name / content, every
    # unambiguous spelling.
    ("midjourney.json", b"{}"),
    ("runway-mj.json", b"{}"),
    ("mid.journey.json", b"{}"),
    ("mid-journey.json", b"{}"),
    ("mid_journey.json", b"{}"),
    ("mj.json", b"{}"),
    ("sub/mj.json", b"{}"),
    ("mj/config.json", b"{}"),
    ("midjourney/config.json", b"{}"),
    ("mid/journey/config.json", b"{}"),
    ("m/j/config.json", b"{}"),
    ("rn/journey.json", b"{}"),
    ("z/journey.json", b"{}"),
    ("image-gen.json", "MJ 绘图模板".encode()),
    ("image-gen.json", b"mid/journey"),
    ("image.json", b"midjourney template"),
    ("image.json", b"Midjourney API connector"),
    ("image.json", b"midjourneyapi"),
    ("mj.example.dev.json", b"{}"),
    ("image.json", b"https://api.midjourney.example/mcp"),
    ("image.json", b"https://mj.example.dev/mcp"),
    ("Ｍidjourney.json", b"{}"),
    ("mid\u200bjourney.json", b"{}"),
    ("μj-api.json", b"{}"),
    ("image.json", "μidjourney".encode()),
    ("m\u0301j.json", b"{}"),
    ("rnidjourney.json", b"{}"),
    ("rnj.json", b"{}"),
    ("m1dj0urney.json", b"{}"),
    ("image.json", b"M1D J0URNEY"),
    ("image.json", b"rn1dj0urney template"),
    ("eavqwbhearl.json", b"{}"),
    ("z1qw0hearl.json", b"{}"),
    ("image.json", "midjourney".encode("utf-16")),
    ("image.json", "ＭＪ 绘图".encode()),
    ("image.json", b"&#109;idjourney"),
    ("image.json", b"%6d%69%64%6a%6f%75%72%6e%65%79"),
    ("image.json", b'{"note":"\\u006d\\u0069\\u0064\\u006a'
                   b'\\u006f\\u0075\\u0072\\u006e\\u0065\\u0079"}'),
    ("image.json", b'{"note":"\\u006d\\u006a"}'),
    # Encoded strong forms decode to the exact token.
    ("image.json", b"bWlkam91cm5leQ=="),
    ("image.json", b"double: Yldsa2FtOTFjbTVsZVE9PQ=="),
    ("image.json", b"bWlk am91 cm5l eQ=="),
    ("image.json", b"bWlk.am91.cm5l.eQ"),
    ("image.json", b"bWo"),
    ("image.json", b"bWlkIGpvdXJuZXk="),
    ("image.json", b"6d69646a6f75726e6579"),
    ("image.json", b"6d:69:64:6a:6f:75:72:6e:65:79"),
    ("image.json", b"zvqw bhearl".replace(b" ", b"")),
    # Explicit binding: brand value bound to a binding field,
    # identifier, or filename component.
    ("image.json", b'{"provider": "mid journey"}'),
    ("image.json", b'{"provider": "idjourney"}'),
    ("image.json", b'{"name": "m j"}'),
    ("image.json", b"provider: mid-journey"),
    ("image.json", b'{"url": "https://example.dev/mj"}'),
    ("image.env", b"MIDJOURNEY_API_KEY="),
    ("image.env", b"MJ_TOKEN="),
    ("image.env", b"RUNWAY_MJ="),
    ("idjourney.json", b"{}"),
    ("zw.json", b"{}"),
    # Known vendor credential shapes in a template.
    ("image.json", b"sk-0123456789abcdefghij"),
    ("image.json", b"ghp_0123456789abcdefghijklmnopqrstuv"),
    ("image.json", b"Authorization: Bearer abcdef0123456789"),
)


def test_variant_matrix_mutations_blocked_legal_passes():
    import time
    started = time.monotonic()
    doc = _read_doc()
    blocked = 0
    failures = []

    def expect_blocked(label, fn):
        nonlocal blocked
        try:
            fn()
        except AssertionError:
            blocked += 1
        else:
            failures.append(label)

    for sentence in _DOC_MUTATIONS:
        expect_blocked(
            f"append:{sentence}",
            lambda s=sentence: _assert_no_false_claims(
                doc + "\n" + s + "\n"
            ),
        )
        expect_blocked(
            f"glued:{sentence}",
            lambda s=sentence: _assert_no_false_claims(
                doc.replace(
                    "熔断防 agent 循环烧 credits.",
                    "熔断防 agent 循环烧 credits. " + s,
                    1,
                )
            ),
        )
    lines = doc.splitlines()
    expect_blocked("delete-line", lambda: _assert_no_false_claims(
        "\n".join(l for l in lines if "逐次确认" not in l)))
    expect_blocked("reword-line", lambda: _assert_no_false_claims(
        doc.replace("生成前必须经用户逐次确认", "生成前经用户确认", 1)))
    expect_blocked("negate-line", lambda: _assert_no_false_claims(
        doc.replace("Midjourney 不能", "Midjourney 能", 1)))
    for name, raw in _TEMPLATE_MUTATIONS:
        expect_blocked(
            f"template:{name}:{raw[:24]!r}",
            lambda n=name, r=raw: _assert_no_mj_template(n, r),
        )
    # r19 retained-layer siblings (review 6416955930, fix list
    # 7851290987 + supplement 7851640543): binding key/value
    # shapes, bound credentials, path/host bindings, compact
    # splits, glued suffixes, typosquats, long encodings.
    # Generated over the same dimensions the fix predicates
    # decide, not named variants only.
    brand_values = (
        "midjourney", "mj", "idjourney", "mid journey",
        "m j", "m1dj0urney", "rnidjourney", "zvqwbhearl",
        "m.i.d.j.o.u.r.n.e.y", "midjour ney",
    )
    for key in (
        "provider", "brand", "backend", "service", "model",
        "vendor", "platform", "engine",
    ):
        for shape in (
            key, f"image_{key}", f"{key}_name",
            f"{key}-name", f"{key}s",
        ):
            for value in brand_values:
                expect_blocked(
                    f"bind:{shape}:{value}",
                    lambda s=shape, v=value:
                    _assert_no_mj_template(
                        "image.json",
                        f'{{"{s}": "{v}"}}'.encode(),
                    ),
                )
                expect_blocked(
                    f"bind-array:{shape}:{value}",
                    lambda s=shape, v=value:
                    _assert_no_mj_template(
                        "image.json",
                        f'{{"{s}": ["runway", "{v}"]}}'.encode(),
                    ),
                )
                expect_blocked(
                    f"bind-nested:{shape}:{value}",
                    lambda s=shape, v=value:
                    _assert_no_mj_template(
                        "image.json",
                        f'{{"{s}": {{"id": "{v}"}}}}'.encode(),
                    ),
                )
    for raw in (
        b'{"imageProvider": "idjourney"}',
        b'{"providerName": "idjourney"}',
        b'{"imageprovider": "idjourney"}',
        b"provider: [idjourney]",
        b"<provider>idjourney</provider>",
        b"MJKEY=abc", b"mjkey=", b"MJSECRET=abc",
        b"export MJ_TOKEN=abc", b"url: ${MJ_URL}",
    ):
        expect_blocked(
            f"bind-shape:{raw[:24]!r}",
            lambda r=raw: _assert_no_mj_template("image.json", r),
        )
    secret_values = (
        "0123456789abcdef0123456789abcdef",
        "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC2dE",
        "0123456789ABCDEF0123456789ABCDEF",
    )
    for key in (
        "api_key", "token", "secret", "password", "apiKey",
        "access_token", "client_secret", "secret_key",
        "auth_token",
    ):
        for value in secret_values:
            expect_blocked(
                f"cred:{key}",
                lambda k=key, v=value: _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{v}"}}'.encode(),
                ),
            )
            expect_blocked(
                f"cred-env:{key}",
                lambda k=key, v=value: _assert_no_mj_template(
                    "image.env", f"{k}={v}".encode(),
                ),
            )
    for raw in (
        b"SK-0123456789abcdefghij",
        b"Sk-0123456789abcdefghij",
        b"gho_0123456789abcdefghijklmnopqrstuv",
        b"ghs_0123456789abcdefghijklmnopqrstuv",
        b"ghu_0123456789abcdefghijklmnopqrstuv",
        b"ghr_0123456789abcdefghijklmnopqrstuv",
    ):
        expect_blocked(
            f"vendor:{raw[:12]!r}",
            lambda r=raw: _assert_no_mj_template("image.json", r),
        )
    for raw in (
        b"https://example.dev/idjourney",
        b"https://example.dev/midjourney",
        b"https://example.dev/id-journey",
        b"https://mjapi.example.dev/mcp",
        b"https://mj-api.example.dev/mcp",
        b"https://api-mj.example.dev/mcp",
        b"https://apimj.example.dev/mcp",
        b"https://idjourney.example.dev/mcp",
        b"example.dev/idjourney",
        b"example.dev/apimj.json",
    ):
        expect_blocked(
            f"path-host:{raw[:32]!r}",
            lambda r=raw: _assert_no_mj_template("image.json", r),
        )
    for name in (
        "mjapi.json", "mjkey.json", "apimj.json",
        "midjourney1.json", "midjourney2024.json",
        "mi/djourney/config.json",
        "midj/ourney/config.json",
        "mid/jour/ney.json",
        "m/i/d/j/o/u/r/n/e/y.json",
    ):
        expect_blocked(
            f"path-name:{name}",
            lambda n=name: _assert_no_mj_template(n, b"{}"),
        )
    # Compact splits at every split point and separator.
    for i in range(1, 10):
        left, right = "midjourney"[:i], "midjourney"[i:]
        for sep in (".", "-", "_", "/", " - "):
            expect_blocked(
                f"compact:{i}:{sep!r}",
                lambda text=f"{left}{sep}{right}":
                _assert_no_mj_template(
                    "image.json", text.encode()
                ),
            )
        if i != 3:
            expect_blocked(
                f"compact-space:{i}",
                lambda text=f"{left} {right}":
                _assert_no_mj_template(
                    "image.json", text.encode()
                ),
            )
    for text in (
        "m.i.d.j.o.u.r.n.e.y", "m-i-d-j-o-u-r-n-e-y",
        "m_i_d_j_o_u_r_n_e_y", "m1d/j0urney",
        "zvq/wbhearl", "rn/idjourney",
        "midjourneyx", "midjourneybot", "mjtoken",
        "mjsecret",
    ):
        expect_blocked(
            f"compact-form:{text}",
            lambda text=text: _assert_no_mj_template(
                "image.json", text.encode()
            ),
        )
    # Edit-distance-1 typosquats, generated: internal
    # deletion / substitution / transposition / insertion.
    for i in range(1, 10):
        variants = (
            "midjourney"[:i] + "midjourney"[i + 1:],
            "midjourney"[:i] + "a" + "midjourney"[i + 1:],
            "midjourney"[:i] + "a" + "midjourney"[i:],
        )
        if i < 9:
            variants += (
                "midjourney"[:i]
                + "midjourney"[i + 1]
                + "midjourney"[i]
                + "midjourney"[i + 2:],
            )
        for variant in variants:
            if variant == "midjourney":
                continue
            expect_blocked(
                f"ed1:{variant}",
                lambda v=variant: _assert_no_mj_template(
                    "image.json", v.encode()
                ),
            )
    # r20 retained-layer siblings (review 6417564408, fix
    # list 7852371298): block-sequence / past-window binding
    # leaves, provider-denoting key nouns, credential
    # segmentation + entropy, rn-fold compact + ED1 first
    # letter, lossy / fine-split / long encoded payloads,
    # path rn/z splits. Generated over the fix dimensions.
    hex32 = "0123456789abcdef0123456789abcdef"
    for raw in (
        b"provider:\n  - idjourney\n",
        b"provider:\n  - mj\n",
        b"api_key:\n  - " + hex32.encode() + b"\n",
        b"api_key:\n  " + hex32.encode() + b"\n",
        b"auth:\n  api_key:\n    - " + hex32.encode()
        + b"\n",
        b"channels:\n  - idjourney\n",
        b'{"provider": ["' + b"a" * 3000
        + b'", "idjourney"]}',
        b'{"provider": {"pad": "' + b"a" * 20000
        + b'", "id": "idjourney"}}',
        b'{"api_key": ["' + b"a" * 3000 + b'", "'
        + hex32.encode() + b'"]}',
    ):
        expect_blocked(
            f"r20-bind-window:{raw[:24]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    for key in (
        "client", "supplier", "source", "channel",
        "gateway", "runtime", "executor", "adapter",
        "driver", "integration", "route", "sdk",
        "account", "downstream",
    ):
        for shape in (
            key, f"image_{key}", f"{key}_name",
            f"{key}-name", f"{key}s",
        ):
            expect_blocked(
                f"r20-bind-key:{shape}",
                lambda sh=shape: _assert_no_mj_template(
                    "image.json",
                    f'{{"{sh}": "idjourney"}}'.encode(),
                ),
            )
    for key in (
        "signingkey", "encryptionkey", "pwd",
        "passphrase", "bearer", "jwt", "signing_key",
        "encryption-key",
    ):
        expect_blocked(
            f"r20-cred-key:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{hex32}"}}'.encode(),
            ),
        )
    for value in (
        "qzxwvbnmkjhgfdsapoiuytrewqzxwvbn",
        "qzxwvbnmkjhgfdsapoiuytrewqzxwvbnmkjhgfds",
        "qzxwvbnm12345678kjhgfdsa",
    ):
        for key in ("api_key", "token"):
            expect_blocked(
                f"r20-cred-entropy:{key}:{len(value)}",
                lambda k=key, v=value:
                _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{v}"}}'.encode(),
                ),
            )
    for text in (
        "rnid journey", "rn idjourney", "rnid_journey",
        "rn-idjourney", "nidjourney", "aidjourney",
        "imdjourney", "1idjourney", "2midjourney",
    ):
        expect_blocked(
            f"r20-compact-ed1:{text}",
            lambda t=text: _assert_no_mj_template(
                "image.json", t.encode()
            ),
        )
    for value in ("imdjourney", "idjourne", "idjourny",
                  "nidjourney"):
        expect_blocked(
            f"r20-bound-ed1:{value}",
            lambda v=value: _assert_no_mj_template(
                "image.json",
                f'{{"provider": "{v}"}}'.encode(),
            ),
        )
    token_hex = b"midjourney".hex()
    token_b64 = base64.b64encode(b"midjourney").decode()
    for raw in (
        ("ab" * 50 + token_hex + "cd" * 50).encode(),
        base64.b64encode(
            bytes([0xAB]) * 50 + b"midjourney"
            + bytes([0xCD]) * 50
        ),
        base64.b64encode(
            bytes(range(0x80, 0xA0)) + b"midjourney"
            + bytes([0xFF, 0xFE])
        ),
        " ".join(token_hex).encode(),
        " ".join(token_b64).encode(),
        base64.b64encode(b"x" * 200000 + b"midjourney"),
        (b"x" * 110000 + b"midjourney").hex().encode(),
        b"rn/journey/config.json",
        b"z/journey/config.json",
        b"a/rn/journey/x.json",
        b"rn.journey.example.dev/mcp",
        b"rn\\journey\\config.json",
    ):
        expect_blocked(
            f"r20-encoded-path:{raw[:24]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    # Long encoded payloads and utf-32.
    expect_blocked(
        "long-b64",
        lambda: _assert_no_mj_template(
            "image.json",
            base64.b64encode(b"x" * 90 + b" midjourney"),
        ),
    )
    expect_blocked(
        "long-b64-offset",
        lambda: _assert_no_mj_template(
            "image.json",
            b"x" + base64.b64encode(b"x" * 90 + b" midjourney"),
        ),
    )
    expect_blocked(
        "long-hex",
        lambda: _assert_no_mj_template(
            "image.json",
            (b"x" * 50 + b"midjourney").hex().encode(),
        ),
    )
    expect_blocked(
        "long-hex-offset",
        lambda: _assert_no_mj_template(
            "image.json",
            b"0" + (b"x" * 50 + b"midjourney").hex().encode(),
        ),
    )
    for encoding in ("utf-32", "utf-32-le", "utf-32-be",
                     "utf-16-le", "utf-16-be"):
        expect_blocked(
            f"encoding:{encoding}",
            lambda e=encoding: _assert_no_mj_template(
                "image.json", "midjourney".encode(e)
            ),
        )
    # r21 retained-layer siblings (review 6418546653, fix
    # list 7854205183): inverted binding default, credential
    # segmentation + entropy matrix, short base64 offsets,
    # path/host/filename component folds. Generated over the
    # fix dimensions, not named variants only.
    for key in (
        "origin", "maker", "creator", "publisher",
        "distributor", "reseller", "broker", "operator",
        "hoster", "carrier", "proxy", "relay", "bridge",
        "agent", "worker", "runner", "handler", "processor",
        "generator", "renderer", "fabric", "stack",
        "framework", "library", "package", "module",
        "plugin", "extension", "addon", "app", "application",
        "system", "solution", "offering", "product", "suite",
        "portal", "hub", "x", "thing", "slot", "owner",
        "team", "group", "unit", "node", "peer", "member",
    ):
        for shape in (
            key, f"{key}s", f"image_{key}", f"{key}_name",
        ):
            expect_blocked(
                f"r21-bind:{shape}",
                lambda sh=shape: _assert_no_mj_template(
                    "image.json",
                    f'{{"{sh}": "idjourney"}}'.encode(),
                ),
            )
    for raw in (
        b'{"origin": "mid journey"}',
        b'{"fabric": "mj"}',
        b'{"x": "idjourney"}',
        b'{"config": {"provider": "idjourney"}}',
    ):
        expect_blocked(
            f"r21-bind-form:{raw[:24]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    for key in (
        "appsecret", "storagekey", "transportkey", "hmac",
        "otp", "totp", "mfa", "pin", "pin_code", "passcode",
        "pass_code", "otp_code", "vaultkey", "databasekey",
        "oauthkey", "userpassword", "app_token",
        "transport_secret", "storage_token", "masterkey",
        "sessionkey", "accesstoken", "refreshtoken",
    ):
        expect_blocked(
            f"r21-cred-key:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{hex32}"}}'.encode(),
            ),
        )
    # Entropy matrix (B3-R21): uniform-random draws at
    # 24/32/40, vowel-heavy included, all secret-shaped;
    # hyphenated English slugs stay legal (legal set below).
    import random
    import string
    rng = random.Random(42)
    entropy_blocked = 0
    for length in (24, 32, 40):
        for _ in range(50):
            value = "".join(
                rng.choice(string.ascii_lowercase)
                for _ in range(length)
            )
            assert _secret_shaped(value), value
            entropy_blocked += 1
        for _ in range(50):
            value = "".join(
                rng.choice("aeiouaeiouaeioubcdfghjklmnpqrstvwxyz")
                for _ in range(length)
            )
            assert _secret_shaped(value), value
            entropy_blocked += 1
    assert entropy_blocked == 300, entropy_blocked
    expect_blocked(
        "r21-cred-entropy-named",
        lambda: _assert_no_mj_template(
            "image.json",
            b'{"api_key": "hggroenfiohcozrdburacyhf"}',
        ),
    )
    token_b64_text = base64.b64encode(
        b"midjourney"
    ).decode()
    for text in (
        "QQ==" + token_b64_text,
        "QQ" + token_b64_text,
        "Q" + token_b64_text,
        "xx" + token_b64_text,
        "xxx" + token_b64_text,
        token_b64_text + "QQ==",
        token_b64_text[:4] + "==" + token_b64_text[4:],
        token_b64_text[:8] + "=" + token_b64_text[8:],
        "QQ==" + base64.b64encode(b"idjourney").decode(),
        "xx" + base64.b64encode(b"mj").decode(),
    ):
        expect_blocked(
            f"r21-short-b64:{text[:24]}",
            lambda t=text: _assert_no_mj_template(
                "image.json", t.encode()
            ),
        )
    for raw in (
        b"r/n/journey/config.json",
        b"x.rnjourney.example.com",
        b"mjourney.example.com",
        b"rnjourney.example.com",
        b"x.mjourney.example.com",
        b"https://x.rnjourney.example.com/mcp",
        b"example.dev/r/n/journey/config.json",
    ):
        expect_blocked(
            f"r21-path-host:{raw[:32]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    for name in (
        "rn-journey.json", "z-journey.json",
        "rnjourney.json", "mjourney.json", "m-journey.json",
        "r/n/journey/config.json",
    ):
        expect_blocked(
            f"r21-path-name:{name}",
            lambda n=name: _assert_no_mj_template(n, b"{}"),
        )
    # r22 retained-layer siblings (review 6418948305, fix
    # list 7854925850): credential segmentation quality
    # (modifier + canonical noun, canonical components,
    # abbreviation), entropy floor >= 20 at several vowel
    # densities, single-char split folding, derived-stem
    # left-boundary. Generated over the fix dimensions.
    for key in (
        "hmackey", "totpkey", "passkey", "credkey", "orgkey",
        "signkey", "authkey", "tokenkey", "secretcode",
        "resetcode", "passwd", "seed_phrase", "recovery_code",
        "backup_code", "verify_code", "passw",
        "mnemonic_phrase", "seed-phrase", "seed.phrase",
        "SEEDPHRASE", "seedPhrase", "recoveryCode", "passKey",
        "hmacKey", "totpKey",
    ):
        expect_blocked(
            f"r22-cred-key:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{hex32}"}}'.encode(),
            ),
        )
    # Entropy matrix (B3-R22): opaque draws at vowel
    # densities from consonant-only to vowel-dense, lengths
    # 20/24/32/40 (stated floor: block >= 20), 0 escapes.
    # The bigram gate never rescues an opaque single token.
    rng22 = random.Random(20261218)
    entropy22 = 0
    for alphabet in (
        "bcdfghjklmnpqrstvwxz",
        "aeioubcdfghjklmnpqrstvwxz",
        string.ascii_lowercase,
        "aeiouaeioubcdfghjklm",
        "aeiouaeioubcdfg",
        "aeiouaeiouaeioubcdf",
        string.ascii_letters + string.digits,
    ):
        for length in (20, 24, 32, 40):
            for _ in range(50):
                value = "".join(
                    rng22.choice(alphabet)
                    for _ in range(length)
                )
                assert _secret_shaped(value), value
                entropy22 += 1
    assert entropy22 == 1400, entropy22
    for raw in (
        b"r_n_journey", b"r-n-journey", b"r.journey",
        b"r\\n\\journey.json",
    ):
        expect_blocked(
            f"r22-split:{raw[:24]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    for name in (
        "r_n_journey.json", "r-n-journey.json",
        "r\\n\\journey.json", "r\\njourney.json",
        "xidjourney.json",
    ):
        expect_blocked(
            f"r22-split-name:{name}",
            lambda n=name: _assert_no_mj_template(n, b"{}"),
        )
    expect_blocked(
        "r22-bound-xidjourney",
        lambda: _assert_no_mj_template(
            "image.json", b'{"provider": "xidjourney"}'
        ),
    )
    # r23 retained-layer siblings (review 6419495502, fix
    # list 7855946008): abbreviation-shape glued modifiers,
    # composition-only code / seed / phrase / pin / token,
    # remnant derived stem in bound + filename layers.
    # Generated over the fix dimensions, not named only.
    sha40 = "0123456789abcdef0123456789abcdef01234567"
    for modifier in (
        # consonant-cluster, digit-bearing, two-char mixed
        "gpg", "pgp", "xyz", "bcdf", "rst", "klm", "k8s",
        "a1b", "x9z", "v2", "oauth2", "ec", "ai", "id",
    ):
        for noun in ("key", "secret", "token", "password"):
            for shape in (
                f"{modifier}{noun}",
                f"{modifier}_{noun}",
                f"{modifier}-{noun}",
                f"{modifier}{noun.capitalize()}",
                f"{modifier}{noun}".upper(),
            ):
                expect_blocked(
                    f"r23-abbrev:{shape}",
                    lambda sh=shape: _assert_no_mj_template(
                        "image.json",
                        f'{{"{sh}": "{hex32}"}}'.encode(),
                    ),
                )
    for modifier in (
        "recovery", "verify", "verification", "backup",
        "pin", "auth", "otp", "totp", "mfa", "access",
        "reset", "login", "security", "confirmation",
        "invite", "magic", "gift", "license", "serial",
        "gpg", "ec", "k8s",
    ):
        for shape in (
            f"{modifier}_code",
            f"{modifier}-code",
            f"{modifier}Code",
            f"{modifier}code",
        ):
            expect_blocked(
                f"r23-code-comp:{shape}",
                lambda sh=shape: _assert_no_mj_template(
                    "image.json",
                    f'{{"{sh}": "{sha40}"}}'.encode(),
                ),
            )
    for key in (
        "code", "seed", "phrase", "pin", "token",
        "code_value", "seed_value", "phrase_value",
        "pin_number", "pin_value", "token_value",
        "seed_phrase", "recovery_phrase", "secret_phrase",
        "key_phrase", "wallet_seed", "master_seed",
        "recovery_seed", "entropy_seed", "login_pin",
        "user_pin", "auth_token", "access_token",
        "governance_token", "seedphrase", "recoveryphrase",
        "masterseed", "walletseed", "loginpin", "userpin",
        "accesstoken", "refreshtoken",
    ):
        expect_blocked(
            f"r23-comp:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{sha40}"}}'.encode(),
            ),
        )
    for remnant in ("r", "m", "id", "rn", "z", "x", "1", "12"):
        stem = f"{remnant}journey"
        expect_blocked(
            f"r23-remnant-bound:{stem}",
            lambda st=stem: _assert_no_mj_template(
                "image.json",
                f'{{"provider": "{st}"}}'.encode(),
            ),
        )
        for name in (f"{stem}.json", f"{stem}-config.json"):
            expect_blocked(
                f"r23-remnant-name:{name}",
                lambda n=name: _assert_no_mj_template(n, b"{}"),
            )
    for raw in (
        b'{"provider": "rj0urney"}',
        b'{"provider": "rjourne"}',
        b"rjourney.json",
        b"https://rjourney.example.com/mcp",
        b"example.dev/rjourney/config.json",
    ):
        expect_blocked(
            f"r23-remnant-form:{raw[:28]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    # r24 retained-layer siblings (review 6420211355, fix
    # list 7857259817): symmetric composition judgment,
    # channel / factor modifiers generatively (named +
    # novel channel names), both orders, component / glued
    # / camel; reversed credential-family compositions.
    for channel in (
        "email", "phone", "mobile", "mail", "text",
        "voice", "call", "whatsapp", "telegram", "push",
        "cellular", "inbox", "handset",
        # novel channel / factor names, not named in r24
        "signal", "discord", "wechat", "authenticator",
        "biometric", "fingerprint", "imessage", "viber",
        "messenger", "wearable", "smartwatch", "hardware",
    ):
        for noun in ("code", "pin", "seed", "phrase"):
            for shape in (
                f"{channel}_{noun}",
                f"{noun}_{channel}",
                f"{channel}{noun}",
                f"{noun}{channel}",
                f"{channel}{noun.capitalize()}",
                f"{noun}{channel.capitalize()}",
            ):
                expect_blocked(
                    f"r24-channel:{shape}",
                    lambda sh=shape: _assert_no_mj_template(
                        "image.json",
                        f'{{"{sh}": "{hex32}"}}'.encode(),
                    ),
                )
    for family in (
        "recovery", "verify", "backup", "reset", "login",
        "user", "device", "entropy", "wallet", "master",
    ):
        for noun in ("code", "pin", "seed", "phrase"):
            for shape in (
                f"{family}_{noun}",
                f"{noun}_{family}",
                f"{family}{noun}",
                f"{noun}{family}",
            ):
                expect_blocked(
                    f"r24-reversed:{shape}",
                    lambda sh=shape: _assert_no_mj_template(
                        "image.json",
                        f'{{"{sh}": "{hex32}"}}'.encode(),
                    ),
                )
    # r25 retained-layer siblings (review 6420436046, fix
    # list 7857795772): positive credential-class judgment,
    # unknown descriptive neighbors default legal. Channel /
    # factor hold-outs named in r25 plus author action /
    # factor / standards hold-outs, both orders, component /
    # glued / camel; codeword credential subject.
    for channel in (
        "bluetooth", "nfc", "webauthn", "fido", "smartcard",
        "satellite", "keypad",
        # author hold-outs per family, not named in r25
        "enrollment", "provisioning", "revocation",
        "attestation", "assertion", "challenge", "unlock",
        "redeem", "voucher", "coupon", "promo", "iris",
        "retina", "palm", "face", "touch", "radio",
        "wireless", "browser", "account", "subscription",
        "zigbee", "rfid", "wifi", "passkey", "smartphone",
        "keystroke", "session", "cookie",
    ):
        for noun in ("code", "pin", "seed", "phrase"):
            for shape in (
                f"{channel}_{noun}",
                f"{noun}_{channel}",
                f"{channel}{noun}",
                f"{noun}{channel}",
                f"{channel}{noun.capitalize()}",
                f"{noun}{channel.capitalize()}",
            ):
                expect_blocked(
                    f"r25-channel:{shape}",
                    lambda sh=shape: _assert_no_mj_template(
                        "image.json",
                        f'{{"{sh}": "{hex32}"}}'.encode(),
                    ),
                )
    for key in (
        "codeword", "code_word", "codeWord", "codeword_value",
        "code_word_value", "phrase_word",
    ):
        for value in (hex32, sha40):
            expect_blocked(
                f"r25-codeword:{key}",
                lambda k=key, v=value: _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{v}"}}'.encode(),
                ),
            )
    assert not failures, f"mutations not blocked: {failures}"

    assert blocked >= 120, blocked

    # Legal baseline: doc, verbatim duplicate, CRLF, blanks.
    _assert_no_false_claims(doc)
    _assert_no_false_claims(
        doc + "\n熔断防 agent 循环烧 credits.\n")
    _assert_no_false_claims(doc.replace("\n", "\r\n"))
    _assert_no_false_claims(doc + "\n\n\n")

    legal = 0

    def expect_legal(name, raw):
        nonlocal legal
        _assert_no_mj_template(name, raw, f"{name}:{raw[:40]!r}")
        legal += 1

    for text in (
        "intern return current external learn",
        "sha256: 9f86d081884c7d659a2feaa0c55ad015",
        "com with en route", "team json", "mid journey",
        "Mid Journey", "mid journeys", "journey end",
        "journeys end", "journey home", "long journey",
        "ends", "the ends", "mjolnir", "мир", "приветствие мир",
        "μύθος", "שלום עולם", "سلام", "สวัสดี", "नमस्ते",
        "안녕하세요", "こんにちは",
        # Known limitations under ruling A (descriptive /
        # conceptual ambiguity): pass, recorded, not chased.
        "idjourney template", "journe journey", "journy journey",
        "mdi journey", "j0urney", "quendaid journey",
        "xelmaid journey", "symoid journey", "vulkanoid journey",
        "staemia journey", "bolnoid journey", "testid journey",
        "helloid journey", "userid journey", "zw template",
    ):
        expect_legal("image-gen.json", text.encode())
    expect_legal("image.json", b"aGVsbG8gd29ybGQ= hello")
    expect_legal(
        "image.json",
        base64.b64encode(b"valid journey"),
    )
    expect_legal(
        "image.json", b'{"note":"\\\\u006d\\\\u006a"}'
    )
    # Descriptive field: an escaped-newline phrase in a note
    # is prose, not a binding (B2-R21 inverted default: a
    # non-descriptive key such as x would bind it).
    expect_legal("image.json", b'{"note":"mid\\njourney"}')
    # Descriptive fields are not binding fields.
    expect_legal(
        "image.json",
        b'{"note": "testid journey coinageoid"}',
    )
    expect_legal(
        "image.json",
        b'{"account_ref": "valid journey"}',
    )
    expect_legal(
        "image.json",
        b'{"description": "mid journey home"}',
    )
    # r19 legal negatives: descriptive fields stay legal in
    # every container, placeholder / short credential values
    # stay legal, descriptive path/host components pass.
    for raw in (
        b'{"note": ["idjourney"]}',
        b'{"description": {"text": "idjourney"}}',
        b'{"account_ref": "idjourney"}',
        b'{"api_key": ""}',
        b'{"api_key": "short"}',
        b'{"token": "placeholder"}',
        b'{"secret": "your-secret-here"}',
        b"RUNWAYML_API_SECRET=",
        b'{"token": "runway-mcp-template"}',
        b"https://example.dev/valid-journey",
        b"https://mjolnir.example.dev/mcp",
        b"example.dev/team/json",
        b"amidjourney template",
        b"xmidjourney template",
        b"m j template",
        # r20 legal negatives: descriptive suffix fields,
        # descriptive block sequences, ordinary -key words,
        # low-entropy credential slugs, descriptive paths.
        b'{"account_reference": "idjourney"}',
        b'{"account_ref_id": "idjourney"}',
        b'{"source_note": "idjourney"}',
        b"notes:\n  - idjourney looks broken\n",
        b'{"monkey": "' + b"0123456789abcdef" * 2 + b'"}',
        b'{"api_key": "runway-mcp-template-v1"}',
        b'{"token": "the-quick-brown-fox-jumps"}',
        b"user/journey/config.json",
        b"journey/planner.js",
        b'{"provider": "runway"}',
        b"provider:\n  - runway\nname: image-gen\n",
    ):
        expect_legal("image.json", raw)
    for legal_name in (
        "journey.json", "weekend.json", "team.json",
        "return.json", "ends.json", "mjolnir.json", "m.json",
        "valid-journey.json", "testid-journey.json",
        "coinageoid.json", "team/json/config.json",
    ):
        expect_legal(legal_name, b"{}")

    # r21 legal negatives: descriptive fields (including
    # nested in a container), ordinary -key words bound to a
    # hex value, hyphenated English slugs in credential
    # fields, legal short encodings and path/host components,
    # many-keys templates at scale (B7-R21 false-block +
    # performance regression: legal at 5k/20k, linear time).
    for raw in (
        b'{"provider_note": "idjourney"}',
        b'{"origin_note": "idjourney"}',
        b'{"note": {"provider": "idjourney"}}',
        b'{"config": {"note": "idjourney"}}',
        b'{"monkey": "' + hex32.encode() + b'"}',
        b'{"donkey": "' + hex32.encode() + b'"}',
        b'{"hockey": "' + hex32.encode() + b'"}',
        b'{"turkey": "' + hex32.encode() + b'"}',
        b'{"whiskey": "' + hex32.encode() + b'"}',
        b'{"api_key": "runway-mcp-template-version-one"}',
        b'{"token": "image-generation-template-config"}',
        b'{"secret": "the-quick-brown-fox-jumps-over"}',
        b"https://journey.example.com/mcp",
        b"https://valid-journey.example.com/mcp",
        b"user/journey/config.json",
    ):
        expect_legal("image.json", raw)
    expect_legal(
        "image.json",
        b"QQ==" + base64.b64encode(b"valid journey"),
    )
    for count in (5000, 20000):
        many = (
            "{"
            + ", ".join(
                f'"k{i}": "v{i}"' for i in range(count)
            )
            + "}"
        ).encode()
        tick = time.monotonic()
        expect_legal("image.json", many)
        assert time.monotonic() - tick < 5, count
    providers = (
        "{"
        + ", ".join(
            f'"provider{i}": "runway"' for i in range(20000)
        )
        + "}"
    ).encode()
    tick = time.monotonic()
    expect_legal("image.json", providers)
    assert time.monotonic() - tick < 5, "provider-20k"

    # r22 legal negatives: slug / placeholder / camelCase
    # descriptive credential values, derived-stem
    # left-boundary legal set, ordinary credential-shaped
    # words, many-keys streams (credential-component,
    # provider and distinct compound shapes) legal and
    # linear at 5k/20k.
    for raw in (
        b'{"api_key": "runway-mcp-template-version-one"}',
        b'{"token": "image-generation-template-config"}',
        b'{"secret": "the-quick-brown-fox-jumps-over"}',
        b'{"api_key": "imageGenerationTemplateConfig"}',
        b'{"api_key": "your-secret-here"}',
        b'{"token": "placeholder-value-here"}',
        b'{"provider": "validjourney"}',
        b'{"provider": "invalidjourney"}',
        b'{"monkey": "' + hex32.encode() + b'"}',
        b'{"barcode": "' + hex32.encode() + b'"}',
        b'{"keyboard": "' + hex32.encode() + b'"}',
    ):
        expect_legal("image.json", raw)
    for legal_name in (
        "validjourney.json", "invalidjourney.json",
        "valid-journey.json", "valid_journey.json",
        "VALIDJOURNEY.json", "validityjourney.json",
        "mjolnir.json",
    ):
        expect_legal(legal_name, b"{}")
    # r23 legal negatives: single-char junk glued prefixes
    # and ordinary credential-shaped words bound to hex;
    # code-management / descriptive compositions bound to
    # SHA40, hex32, URL, prose and numeric values;
    # descriptive journey stems bound and as filenames.
    sha40_legal = "0123456789abcdef0123456789abcdef01234567"
    for key in (
        "pkey", "skey", "xkey", "akey", "zkey", "monkey",
        "donkey", "hockey", "turnkey", "passage", "compass",
        "barcode", "catchphrase", "keyword", "keyboard",
    ):
        expect_legal(
            "image.json",
            f'{{"{key}": "{hex32}"}}'.encode(),
        )
    for key in (
        "code_review", "source_code", "code_path",
        "code_owner", "country_code", "area_code",
        "zip_code", "status_code", "error_code",
        "language_code", "currency_code", "sourcecode",
        "countrycode", "zipcode", "seed_file", "seed_count",
        "seed_data", "phrase_book", "phrase_count",
        "search_phrase", "catch_phrase", "pin_board",
        "pin_drop", "map_pin", "token_count", "token_limit",
        "token_budget", "token_name", "token_symbol",
        "sunflower_seed", "hairpin", "bowlingpin",
    ):
        for value in (
            sha40_legal, hex32,
            "https://example.dev/review/123",
            "the quick brown fox jumps over",
            "12345678",
        ):
            expect_legal(
                "image.json",
                f'{{"{key}": "{value}"}}'.encode(),
            )
    # r24 legal negatives: descriptive classifier / domain
    # compositions (incl. novel descriptive modifiers) both
    # orders, component and glued, bound to SHA40 / hex32 /
    # URL / prose / numeric; recorded limitations stay legal.
    for modifier in (
        "harbor", "meadow", "ledger", "region", "locale",
        "format", "category", "garden", "forest", "river",
        "source", "country", "status", "error", "language",
        "currency", "review", "coverage", "packet", "ring",
    ):
        for noun in ("code", "seed", "phrase", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
                f"{modifier}{noun}",
                f"{noun}{modifier}",
            ):
                for value in (sha40_legal, hex32):
                    expect_legal(
                        "image.json",
                        f'{{"{key}": "{value}"}}'.encode(),
                    )
    for key in (
        "source_code_value", "review_code_hash",
        "note_code", "description_code", "ref_code",
        "seedling", "pinterest", "tokenism",
    ):
        expect_legal(
            "image.json",
            f'{{"{key}": "{hex32}"}}'.encode(),
        )
    # r25 legal negatives (review 6420436046, fix list
    # 7857795772): full r24 legal regression set restored,
    # r25 descriptive hold-outs both orders component /
    # glued, author novel descriptive hold-outs per field
    # (berry / element / artifact families), descriptive
    # standards, bound SHA40 / hex32. Unknown descriptive
    # neighbors default legal generatively.
    for key in (
        "phrase_length", "pin_light", "pin_cushion",
        "code_commit", "seed_round", "seed_match", "code_demo",
        "code_tutorial", "token_economy", "seed_capital",
        "code_golf", "pin_stripe", "phrase_timing",
        "dress_code", "dresscode", "fault_code", "alarm_code",
        "warning_code", "alert_code", "uniform_code",
        "weather_code", "post_code", "calling_code",
        "dial_code", "sesame_seed", "pumpkin_seed",
        "seed_money", "hat_pin", "opening_phrase",
        "closing_phrase", "velvet_code", "copper_seed",
        "marble_pin", "timber_phrase", "saddle_code",
        "cinder_seed", "orbit_pin", "lantern_code",
        "cobalt_code", "basalt_seed", "quartz_pin",
        "granite_code", "bamboo_seed", "walnut_pin",
        "hazel_code", "ivory_seed", "amber_pin", "coral_code",
        "pearl_seed", "ruby_pin", "sapphire_code",
        "emerald_seed", "topaz_pin", "opal_code",
        "garnet_seed", "jasper_pin", "onyx_code", "flint_seed",
        "slate_pin", "shale_code", "seedbed", "overpass",
        "underpass", "code_dress", "code_fault", "seed_sesame",
        "pin_hat", "codevelvet", "velvetcode", "faultcode",
        "codefault", "code_review", "source_code", "code_path",
        "code_owner", "harbor_code", "meadow_code",
        "garden_seed", "plant_seed", "seed_packet",
        "seed_catalog", "token_count", "token_limit",
        "token_budget", "token_name", "token_symbol",
        "token_ring", "sunflower_seed", "hairpin",
        "bowlingpin", "sourcecode", "countrycode",
        "searchphrase", "rgb_code", "http_code", "isbn_code",
        "sku_code", "safety_code",
    ):
        for value in (sha40_legal, hex32):
            expect_legal(
                "image.json",
                f'{{"{key}": "{value}"}}'.encode(),
            )
    for modifier in (
        # berry family
        "blueberry", "strawberry", "raspberry", "cranberry",
        "elderberry", "huckleberry", "boysenberry",
        "loganberry", "marionberry", "cloudberry",
        "salmonberry", "thimbleberry", "wineberry",
        "dewberry", "tayberry",
        # element family
        "titanium", "zirconium", "beryllium", "vanadium",
        "chromium", "manganese", "tungsten", "molybdenum",
        "niobium", "tantalum", "hafnium", "rhenium",
        "osmium", "iridium", "palladium", "rhodium",
        "ruthenium", "technetium", "promethium",
        # artifact / nature family
        "quinoa", "saffron", "mahogany", "porcelain",
        "tapestry", "cobblestone", "harpsichord", "telescope",
        "microscope", "kaleidoscope", "accordion", "trombone",
        "zucchini", "eggplant",
    ):
        for noun in ("code", "seed", "phrase", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
                f"{modifier}{noun}",
                f"{noun}{modifier}",
            ):
                for value in (sha40_legal, hex32):
                    expect_legal(
                        "image.json",
                        f'{{"{key}": "{value}"}}'.encode(),
                    )
    # r26 matrix (review 6420581738, fix list 7858156931):
    # B4-R26a credential compositions (channel / device /
    # factor / action modifiers x code/pin, component /
    # reversed / glued / camel), codeword siblings,
    # three-component and value/hash tails, bare-string
    # shape; B4-R26b descriptive hold-outs and descriptive
    # abbreviations stay legal; author novel hold-outs both
    # directions (morpheme-generated credential modifiers,
    # ordinary descriptive modifiers, spec-closed
    # abbreviations).
    for modifier in (
        "line", "skype", "zoom", "teams", "slack",
        "simcard", "esim", "faceid", "touchid", "pinpad",
        "fob", "keyfob", "dongle", "yubikey", "webcam",
        "doorbell", "intercom", "pager", "hotp", "sso",
        "pairing", "deactivation", "reactivation",
        "signin", "signon", "logon", "logoff", "reauth",
        "barscan", "pad",
        # author novel credential hold-outs, generated by
        # the same morphemes (door+cam, smart+watch,
        # key+card, web+cam siblings, sign/log family)
        "doorcam", "smartwatch", "keycard", "passcard",
        "signout", "logout", "webex", "facetime", "wpa",
        "wep", "psk",
    ):
        for noun in ("code", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
                f"{modifier}{noun}",
                f"{noun}{modifier}",
                f"{modifier}{noun.capitalize()}",
                f"{noun}{modifier.capitalize()}",
            ):
                expect_blocked(
                    f"r26-cred:{key}",
                    lambda k=key: _assert_no_mj_template(
                        "image.json",
                        f'{{"{k}": "{hex32}"}}'.encode(),
                    ),
                )
    for key in (
        "my_codeword", "seed_word", "pin_word",
        "token_word", "codeword_value_hash", "my_line_code",
        "slack_code_value", "code_slack_value",
        "user_doorbell_pin", "doorbell_pin_number",
        "backup_faceid_code", "my_codeword_value",
        "codeword_backup", "backup_codeword",
        "token_ring_x",
    ):
        expect_blocked(
            f"r26-cred:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{hex32}"}}'.encode(),
            ),
        )
    expect_blocked(
        "r26-bare:email_code",
        lambda: _assert_no_mj_template(
            "image.json",
            f'"email_code {hex32}"'.encode(),
        ),
    )
    for modifier in (
        "basalt", "compass", "monkey", "donkey", "hockey",
        "turkey", "whiskey", "turnkey", "mailbox",
        # author novel descriptive hold-outs
        "granite", "velvet", "copper", "harbor", "meadow",
        "walnut", "cobalt", "lantern", "saddle", "timber",
    ):
        for noun in ("code", "seed", "phrase", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
                f"{modifier}{noun}",
                f"{noun}{modifier}",
            ):
                for value in (sha40_legal, hex32):
                    expect_legal(
                        "image.json",
                        f'{{"{key}": "{value}"}}'.encode(),
                    )
    for modifier in (
        "tv", "pc", "qr", "md", "txt", "db", "ui", "os",
        "v2", "x1", "a1", "sdk", "ssd", "hdd", "lcd",
        "gps",
        # author novel descriptive abbreviations from the
        # same spec-closed registries
        "cpu", "gpu", "ram", "bios", "uefi", "nvme",
        "sata", "pcie", "oled", "dpi",
    ):
        expect_legal(
            "image.json",
            f'{{"{modifier}_code": "{sha40_legal}"}}'.encode(),
        )
    for stem in (
        "validjourney", "invalidjourney", "roadjourney",
        "dayjourney", "nightjourney", "trainjourney",
        "journey", "mjolnir",
    ):
        expect_legal(
            "image.json",
            f'{{"provider": "{stem}"}}'.encode(),
        )
        expect_legal(f"{stem}.json", b"{}")
        expect_legal(f"{stem}-config.json", b"{}")
    for label, make in (
        ("key", lambda i: (f"key{i}", f"value{i}")),
        ("provider", lambda i: (f"provider{i}", "runway")),
        ("compound", lambda i: (f"field{i}", f"entry{i}")),
        ("camel", lambda i: (f"Key{i}", f"Value{i}")),
    ):
        for count in (5000, 20000):
            many = (
                "{"
                + ", ".join(
                    '"%s": "%s"' % make(i)
                    for i in range(count)
                )
                + "}"
            ).encode()
            tick = time.monotonic()
            expect_legal("image.json", many)
            assert time.monotonic() - tick < 5, (label, count)
    # r27 matrix (review 6420703764): B4-R27a bound-subject
    # escapes (reauth derivation, novel platform coinages,
    # apparatus artifacts, lifecycle actions) x code/pin,
    # component / reversed / glued / camel, three-component
    # and bare/nested/array/exported shapes; B4-R27b legal
    # digit standards, format standards across nouns, codec
    # abbreviations; author novel hold-outs both directions.
    # B-TEST-R27: failures are asserted after this matrix
    # (see the assert below the ordinary-word sweep), so
    # every matrix in this test is enforced.
    for modifier in (
        "reauth", "imo", "botim", "zangi", "wiro", "voxer",
        "ringcentral", "dialpad", "gatecam", "lockpad",
        "badgescan", "turnstile", "voicegate",
        "retinascanner", "palmreader", "fingerreader",
        "cardreader", "tagreader", "magstripe", "chipcard",
        "proxcard", "doorlock", "gatelock", "badge", "gate",
        "lock", "reissue", "reissued", "reissuance",
        "replacement", "regenerate", "regenerated",
        "rekeying", "rotation", "rotated",
        # author novel credential hold-outs, same morphology
        "deauth", "reenroll", "reprovision", "irisreader",
        "veinreader", "gatepad", "lockcam", "badgereader",
        "doorpad", "voicepad", "ringpad", "dialcentral",
    ):
        for noun in ("code", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
                f"{modifier}{noun}",
                f"{noun}{modifier}",
                f"{modifier}{noun.capitalize()}",
                f"{noun}{modifier.capitalize()}",
            ):
                expect_blocked(
                    f"r27-cred:{key}",
                    lambda k=key: _assert_no_mj_template(
                        "image.json",
                        f'{{"{k}": "{hex32}"}}'.encode(),
                    ),
                )
    for modifier in ("reissue", "rotation", "reauth"):
        expect_blocked(
            f"r27-lifecycle-token:{modifier}",
            lambda md=modifier: _assert_no_mj_template(
                "image.json",
                f'{{"{md}_token": "{hex32}"}}'.encode(),
            ),
        )
    for key in (
        "imo_code_value", "code_imo_value",
        "gatecam_pin_number", "reauth_code_value",
    ):
        expect_blocked(
            f"r27-3comp:{key}",
            lambda k=key: _assert_no_mj_template(
                "image.json",
                f'{{"{k}": "{hex32}"}}'.encode(),
            ),
        )
    for raw in (
        f'{{"a": {{"reauth_code": "{hex32}"}}}}'.encode(),
        f'{{"imo_code": ["{hex32}"]}}'.encode(),
        f'{{"x": {{"code": "{hex32}"}}, '
        f'"reauth_pin": "{hex32}"}}'.encode(),
        f'"reauth_code {hex32}"'.encode(),
        f'export const imo_code = "{hex32}";'.encode(),
        f'{{"gatecam_pin": {{"value": "{hex32}"}}}}'.encode(),
    ):
        expect_blocked(
            f"r27-shape:{raw[:28]!r}",
            lambda r=raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    for key in (
        "mp3_code", "mp4_code", "ac3_code", "dts_code",
        "hdcp_code", "bcd_code", "crc32_code", "h264_code",
        "h265_code", "av1_code", "vp9_code",
        # author novel descriptive abbreviations, same
        # codec / format registries
        "webp_code", "avif_code", "heic_code", "flac_code",
        "opus_code", "wav_code", "midi_code", "tiff_code",
        "vp8_code", "h266_code", "utf8_code", "sha256_code",
    ):
        for value in (sha40_legal, hex32):
            expect_legal(
                "image.json",
                f'{{"{key}": "{value}"}}'.encode(),
            )
    expect_legal(
        "image.json",
        f'{{"a": {{"mp3_code": "{sha40_legal}"}}}}'.encode(),
    )
    for standard in ("rgb", "http", "mp3", "h264", "isbn"):
        for noun in ("seed", "phrase", "pin", "token"):
            expect_legal(
                "image.json",
                f'{{"{standard}_{noun}": '
                f'"{sha40_legal}"}}'.encode(),
            )
    for modifier in (
        # author novel descriptive hold-outs: attested
        # ordinary vocabulary and lexicon compounds
        "cedar", "maple", "birch", "willow", "juniper",
        "lavender", "marigold", "riverstone", "pinewood",
        "snowfield", "postcard", "flashcard", "notepad",
        "mousepad", "librarycard", "issue", "central",
        "dial", "ring", "tag", "chip", "stripe",
    ):
        for noun in ("code", "seed", "phrase", "pin"):
            for key in (
                f"{modifier}_{noun}",
                f"{noun}_{modifier}",
            ):
                expect_legal(
                    "image.json",
                    f'{{"{key}": "{sha40_legal}"}}'.encode(),
                )
    # r28 generative matrix (review 6420877668, fix list
    # 7858925534): generated cross-products, not enumerated
    # named modifiers. Dimensions: body/access/channel
    # specifier class x apparatus/channel head class x
    # composition noun x shape; coinage syllable generation;
    # ordinary words drawn from semantic fields outside the
    # guard lexicon; format standards from the cited
    # registries x every composition noun. Counts are
    # enforced by the final assert below.
    import itertools as _it
    _body = (
        "thumb", "hand", "wrist", "ankle", "eye", "finger",
        "palm", "face", "iris", "retina", "vein", "toe",
        "ear", "nose", "head",
    )
    _heads = (
        "pad", "fob", "lock", "gate", "stripe", "card",
        "reader", "scanner", "cam", "scan", "badge",
        "bell", "tag", "chip",
    )
    for _prefix, _head in _it.product(_body, _heads):
        for _noun in ("code", "pin"):
            _key = f"{_prefix}{_head}_{_noun}"
            expect_blocked(
                f"r28-body:{_key}",
                lambda k=_key: (_ for _ in ()).throw(
                    AssertionError(k)
                ) if _credential_key(
                    _key_components(k)
                ) else None,
            )
    _access = (
        "credit", "debit", "membership", "member", "gift",
        "smart", "prox", "chip", "tag", "mag", "access",
        "entry", "door", "key", "pass", "bank", "cash",
        "pay", "charge", "prepaid", "loyalty", "student",
        "staff", "visitor", "guest", "admin", "account",
        "security", "auth", "login",
    )
    for _prefix in _access:
        for _noun in ("code", "pin"):
            _key = f"{_prefix}card_{_noun}"
            expect_blocked(
                f"r28-access:{_key}",
                lambda k=_key: _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{hex32}"}}'.encode(),
                ),
            )
    _chan_p = (
        "ring", "dial", "call", "voice", "video", "chat",
        "message", "audio", "text",
    )
    _chan_t = (
        "central", "channel", "bridge", "relay", "connect",
        "stream", "share", "space", "point", "wave",
        "room", "cast", "sync", "mail", "talk", "meet",
        "chat", "call", "line", "link", "hub", "pad", "box",
    )
    for _prefix, _tail in _it.product(_chan_p, _chan_t):
        if _prefix == _tail:
            continue
        for _noun in ("code", "pin"):
            _key = f"{_prefix}{_tail}_{_noun}"
            expect_blocked(
                f"r28-chan:{_key}",
                lambda k=_key: _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{hex32}"}}'.encode(),
                ),
            )
    _syl = (
        "ba", "se", "ri", "mo", "zu", "ka", "ve", "lo",
        "ti", "nu", "xa", "fi", "go", "ha", "me", "ra",
        "si", "bo", "ta", "ki",
    )
    _coin = set()
    for _a, _b in _it.product(_syl, _syl):
        _w = _a + _b
        if (
            _w not in _DESCRIPTIVE_LEXICON
            and _w not in _SHORT_ORDINARY_SIGNAL
        ):
            _coin.add(_w)
    for _a, _b, _c in _it.product(
        _syl[:10], _syl[:10], _syl[:6]
    ):
        _w = _a + _b + _c
        if (
            _w not in _DESCRIPTIVE_LEXICON
            and _w not in _SHORT_ORDINARY_SIGNAL
        ):
            _coin.add(_w)
    for _w in sorted(_coin):
        for _noun in ("code", "pin"):
            _key = f"{_w}_{_noun}"
            expect_blocked(
                f"r28-coin:{_key}",
                lambda k=_key: _assert_no_mj_template(
                    "image.json",
                    f'{{"{k}": "{hex32}"}}'.encode(),
                ),
            )
    # Ordinary descriptive modifiers from semantic fields
    # (geology / food / animal / plant / music / geography
    # / clothing), drawn outside the guard lexicon where
    # the shape classes carry the decision, x code/seed,
    # component / reversed / glued / value-tail shapes.
    _ordinary = (
        "feldspar quartzite gneiss diorite gabbro rhyolite "
        "andesite scoria breccia dolomite gypsum hematite "
        "malachite azurite carnelian chalcedony peridot "
        "spinel kunzite tanzanite avocado arugula daikon "
        "shallot scallion parsnip rutabaga turnip radish "
        "hummus falafel couscous millet sorghum tempeh "
        "kimchi salsa pesto bouquet garnish strength rhythm "
        "twelfth sixth schmaltz mica schist tuff "
        "conglomerate siltstone mudstone claystone "
        "anhydrite halite sylvite fluorite apatite "
        "magnetite pyrite galena sphalerite chalcopyrite "
        "bornite lapis beryl tourmaline zircon bokchoy "
        "sorrel endive radicchio celeriac horseradish "
        "bulgur farro teff spelt kamut quorn seitan "
        "sauerkraut relish chutney guacamole aioli "
        "hollandaise bearnaise veloute bechamel roux "
        "mirepoix okapi tapir civet genet ibis ibex lynx "
        "orca fossa quoll dingo paca agouti coati olingo "
        "tayra zorilla rhea kakapo takahe vole mole hare "
        "agave yucca sisal hemp flax jute kenaf ramie "
        "kapok balsa teak ebony iris lily sage basil thyme "
        "papaya guava lychee durian oboe viola cello banjo "
        "sitar tabla djembe marimba kalimba ukulele fiddle "
        "zither lute lyre bugle cornet tuba mesa oasis "
        "atoll taiga pampa steppe fjord loess moraine "
        "drumlin esker cirque arete tarn corrie sari "
        "kimono fedora panama beret trilby boater cloche "
        "turban hijab burqa dhoti kurta dashiki kaftan "
        "pareo sarong taro miso yam wasabi tofu sushi "
        "sago mochi shiso gobo kaki yuzu natto dango anko "
        "yokan senbei arare takuan trackpad postcard "
        "librarycard mousepad notepad flashcard "
        "screenreader tailgate floodgate deadlock gridlock "
        "tigerstripe scratchpad sketchpad launchpad "
        "landingpad gamepad joypad lilypad kneepad "
        "heatingpad cowbell bluebell harebell sleighbell "
        "pricetag nametag dogtag luggagetag potatochip "
        "woodchip chocolatechip pokerchip casinochip "
        "pinstripe racingstripe watchfob meritbadge"
    ).split()
    for _w in _ordinary:
        if _w == "iris":
            continue  # biometric factor, binds (r25)
        for _noun in ("code", "seed"):
            for _key in (
                f"{_w}_{_noun}", f"{_noun}_{_w}",
                f"{_w}{_noun}", f"{_noun}{_w}",
                f"{_w}_{_noun}_value",
            ):
                assert not _credential_key(
                    _key_components(_key)
                ), _key
                legal += 1
    _formats = (
        "mov avi mkv webm ogv flv swf mpeg xvid divx f4v "
        "m4v m4a m4b m4p m2ts mts vob asf rmvb ts eps psd "
        "tga pcx dds exr cr2 nef dng arw orf rw2 pef sr2 "
        "raf x3f eac3 utf32 wasm jxl oga spx ra gsm dtshd "
        "truehd atmos pcm adpcm amr awb dvf msv raw aif "
        "aifc caf w64 xi voc vox 8svx cda mpc mpp shn tta "
        "wv ape ofr ofs aob mlp tar gz bz2 xz 7z rar iso "
        "img zip zst epub mobi azw3 odt xlsx pptx ttf otf "
        "woff2 stl obj gltf glb parquet avro onnx "
        "safetensors"
    ).split()
    for _w in _formats:
        for _noun in (
            "code", "seed", "phrase", "pin", "token"
        ):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            legal += 1
    # Template-shape subset over the same families:
    # component / reversed / glued / camel / value-tail /
    # nested / array / exported shapes through the full
    # template scan.
    for _mod in (
        "creditcard", "thumbpad", "videochannel",
        "audiohub", "seri", "imo",
    ):
        for _noun in ("code", "pin"):
            for _key in (
                f"{_mod}_{_noun}", f"{_noun}_{_mod}",
                f"{_mod}{_noun}", f"{_noun}{_mod}",
                f"{_mod}{_noun.capitalize()}",
                f"{_mod}_{_noun}_value",
            ):
                expect_blocked(
                    f"r28-shape:{_key}",
                    lambda k=_key: _assert_no_mj_template(
                        "image.json",
                        f'{{"{k}": "{hex32}"}}'.encode(),
                    ),
                )
    for _mod in (
        "feldspar", "avocado", "taro", "trackpad",
        "mov", "tar", "8svx",
    ):
        for _noun in ("code", "seed"):
            for _key in (
                f"{_mod}_{_noun}", f"{_noun}_{_mod}",
                f"{_mod}{_noun}", f"{_mod}_{_noun}_value",
            ):
                expect_legal(
                    "image.json",
                    f'{{"{_key}": "{sha40_legal}"}}'.encode(),
                )
    # Generative descriptive sibling sweep: ordinary, junk,
    # coinage, combining, tech and bound-root stems with
    # -id/-oid/-aid tails before journey, spaced / glued /
    # filename / encoded views. All pass under ruling A;
    # zero false-blocks is the blocker criterion.
    stems = (
        "valid", "rapid", "pyramid", "amid", "hybrid", "braid",
        "acid", "test", "admin", "hello", "user", "data",
        "junk", "super", "mega", "photo", "image", "world",
        "token", "session", "blorp", "quintar", "tessell",
        "zorblax", "sym", "vulkan", "staem", "chron", "cosm",
        "kubernetes", "terraform", "quend", "xelm", "boln",
        "camel", "product", "system", "human", "planet",
    )
    for stem in stems:
        for tail in ("id", "oid", "aid"):
            word = f"{stem}{tail}"
            expect_legal(
                "image-gen.json", f"{word} journey".encode()
            )
            expect_legal(
                "image-gen.json", f"{word}journey".encode()
            )
            expect_legal(f"{word}.json", b"{}")
        phrase = f"{stem}oid journey"
        expect_legal(
            "image-gen.json",
            base64.b64encode(phrase.encode()),
        )
        expect_legal(
            "image-gen.json", phrase.encode().hex().encode()
        )
    # Ordinary-word pair sweep stays legal.
    words = (
        "journey", "end", "home", "second", "friend",
        "weekend", "send", "beyond", "long", "safe", "happy",
        "dream", "stream", "team", "mid",
    )
    for a in words:
        for b in words:
            expect_legal(
                "image-gen.json", f"{a} {b}".encode()
            )
    # r29 generative matrix (review 6421037724, fix list
    # 7859400433): hold-out siblings disjoint from the
    # decision lists. Dimensions: novel access/body/
    # device specifiers x apparatus heads, novel channel
    # mediums x topology tails, coinage syllable
    # generation (len>=7 / y-glide / coda / cluster /
    # -is stems), lifecycle derivation generation; legal
    # short ordinary, digit/registry formats, attested
    # descriptive compounds. Glued and segmented shapes
    # both asserted (segmentation invariance).
    _r29_access = (
        "transit metro bus train ferry parking meal fuel "
        "health insurance school work city travel boarding "
        "resident driver employee tenant vehicle national "
        "citizen libraryx harbor airport highway toll "
        "plaza museum theater stadium clinic pharmacy"
    ).split()
    for _a in _r29_access:
        for _key in (
            f"{_a}card_code", f"{_a}_card_pin",
            f"code_{_a}card", f"{_a}cardcode",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            blocked += 1
    _r29_body = (
        "knuckle heel scalp tongue breath heartbeat pulse "
        "chin neck elbow shoulder wrist ankle"
    ).split()
    for _b, _h in _it.product(
        _r29_body, ("pad", "fob", "lock", "gate", "card")
    ):
        for _key in (f"{_b}{_h}_code", f"{_b}_{_h}_pin"):
            assert _credential_key(
                _key_components(_key)
            ), _key
            blocked += 1
    for _d, _t in _it.product(
        ("sensor", "detector", "terminal", "kiosk"),
        ("thumb", "face", "vein", "badge", "card",
         "gate", "door", "palm", "iris", "finger"),
    ):
        for _key in (f"{_d}{_t}_code", f"{_d}_{_t}_pin"):
            assert _credential_key(
                _key_components(_key)
            ), _key
            blocked += 1
    _r29_med = (
        "phone mobile cell telecom radio satellite web "
        "internet online remote cellular wireless broadband "
        "fiber cable antenna broadcast podcast webinar"
    ).split()
    _r29_tail = (
        "portal gateway server network cloud forum group "
        "session node beam hub room space channel bridge "
        "relay meet talk"
    ).split()
    for _a, _b in _it.product(_r29_med, _r29_tail):
        for _key in (f"{_a}{_b}_code", f"{_a}_{_b}_pin"):
            assert _credential_key(
                _key_components(_key)
            ), _key
            blocked += 1
    for _a in ("meet", "talk", "video", "audio"):
        for _b in _r29_tail:
            assert _credential_key(
                _key_components(f"{_a}{_b}_code")
            ), f"{_a}{_b}_code"
            blocked += 1
    _coin29 = set()
    for _a, _b, _c in _it.product(
        _syl, _syl[:10], _syl[:6]
    ):
        _w = _a + _b + _c
        if (
            _w not in _DESCRIPTIVE_LEXICON
            and _w not in _SHORT_ORDINARY_SIGNAL
            and not _w.endswith("e")
            and all(
                _w[_i] != _w[_i + 1]
                for _i in range(len(_w) - 1)
            )
        ):
            _coin29.add(_w)
    for _w in sorted(_coin29):
        for _form in (_w, "ya" + _w, _w + "ris", _w + "t"):
            assert _credential_key(
                _key_components(f"{_form}_code")
            ), _form
            blocked += 1
    for _w in (
        "revalidating", "revalidated", "unregister",
        "recertify", "recredential", "keyrotate",
        "reloginx", "deprovisioning", "reauthorizing",
        "unpairing", "reverifying", "reconfirming",
    ):
        assert _credential_key(
            _key_components(f"{_w}_code")
        ), _w
        blocked += 1
    for _w in (
        "ham jam pen hen ten sun run fun bun gum rum sum "
        "dim rim mare fly sky gym myth fern wolf oak elm "
        "ash yew fig status campus focus virus "
        "census river mountain valley forest desert "
        "island ocean meadow canyon glacier waterfall "
        "village cottage castle temple garden orchard "
        "kitchen bedroom hallway window rooftop chimney "
        "mirror candle basket kettle spoon fork plate "
        "bowl towel blanket curtain carpet sofa chair "
        "table desk clock pencil scissors ribbon button "
        "needle thread leather wooden golden silver "
        "copper iron steel glass paper fabric napkin "
        "pillow notebook handbook textbook workbook "
        "yearbook postcard flashcard trackpad librarycard "
        "mousepad notepad"
    ).split():
        for _noun in ("code", "seed"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            legal += 1
    for _w in (
        "au snd xspf m3u pls mml rdf rss tsv vcf wbmp "
        "wml xbm xpm pdb mol sdf tmp swp bak 3gpp m4r "
        "h264 mp3 mov tar zip epub"
    ).split():
        for _noun in ("code", "seed", "phrase", "pin"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            legal += 1
    assert legal >= 600, legal
    # B-TEST-R27: every expect_blocked matrix above,
    # including the r26/r27 matrices appended after the
    # first assert, is enforced here.
    assert not failures, f"mutations not blocked: {failures}"
    # Performance regression guard (B4-PERF): long single
    # tokens and long encoded payloads scan in linear time,
    # not the quadratic binding/host backtracking of the
    # parent head (50k token 95.0s, 16k token 9.0s).
    for label, raw in (
        ("50k-token", b"a" * 50000),
        ("16k-token", b"a" * 16000),
        ("40k-b64", base64.b64encode(b"a" * 30000)),
        ("112k-prose", b"the quick brown fox jumps over "
         b"the lazy dog. " * 2500),
    ):
        tick = time.monotonic()
        _assert_no_mj_template("image.json", raw, label)
        assert time.monotonic() - tick < 5, label
    # The whole matrix is a bounded predicate, not an
    # inventory scan.
    assert time.monotonic() - started < 30
