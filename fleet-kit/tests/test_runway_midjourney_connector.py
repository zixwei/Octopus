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
import zlib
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
    "3gp", "3g2", "3gpp", "mxf", "roq", "nsv", "flc", "fli",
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
    "biometric", "body", "knuckle", "heel", "scalp",
    "tongue", "breath", "heartbeat", "pulse", "elbow",
    "shoulder", "neck", "chin",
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
    "coast", "shore", "cliff", "dune", "island", "peninsula", "bay", "port", "pier",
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
    "suit", "tie", "belt", "glasses", "sunglasses", "umbrella", "backpack", "purse",
    "necklace", "bracelet", "earring", "ring", "pendant", "crown", "medal", "trophy", "ribbon",
    "flag", "banner", "sign", "sticker", "stamp", "bill", "certificate", "diploma",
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
    "journal", "magazine", "newspaper", "blog", "podcast", "video", "movie", "film",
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
    "vineyard", "winery", "brewery", "distillery",
    "marina", "wharf", "beacon", "buoy", "channel", "canal", "dam",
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
    "billiard", "hall", "dartboard", "ping", "pong", "foosball", "air", "pinball",
    "fax",
    "modem",
    "ethernet",
    "turn", "tag", "chip", "notepad", "launchpad", "mousepad", "issue", "dial",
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
    "gallery", "library", "archive", "studio", "workshop", "office", "school",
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
    "marina", "harbor",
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
    "profile", "settings",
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
    "commission", "dividend", "interest", "principal", "loan", "mortgage",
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
# Frequency attestation lexicon (B4-R30): generic English
# frequency vocabulary (wordfreq large_en, centibel bucket
# <= 730; tier 0 = common bucket <= 600), front-coded and
# zlib/base85 packed. Attestation is the only release for
# an otherwise bound subject beside a composition noun:
# ordinary attested words release, unattested coinage and
# non-attested compound subjects bind by structure. This
# is a generic frequency dictionary, not a domain head /
# specifier inventory: novel apparatus heads bind because
# the compound is non-attested and not descriptively
# covered, never because the head is listed.
_ATTESTED_BLOB = (
    "c-nNm+m7Q(mMlnyNJ$a7tIo_Px=5GE6ffGmM1=G<PxBcE4Ghp-81xJpJs8YGzvb!wI?K$KQ_AWZpmt?ugf67heO+wXvXzApvR%lF"
    "ke4CfhbBJ^b-r)%z5P)(d1-$X_D9p?h5dEc=wEonuFZG&(VV}X^0zAA+5eh2<h#j!cFK24$lvge5T?AG`10QV`wYVpE-`<z|DE%<"
    "OTM$eH2%qNZT|K%f4hd+{@&%g(>U1++PhuXZW;5pp5GGrX~mSk*|*tOT=F;j-7Ujcborb8w(i4_7oTCe;^TK0eEvG;yK%_MIp2@="
    "zMFlbz5YJrZ}y7@pT6X_5^pPi_m#hW^3v=t_mJl&Tc%U6ueY^o?7wSXjCq02v<0f|1B*5<?W@lAA(tU^_Sc`IUCubz-v+)UJH$FW"
    "w8JGk^l@0S!<-ive%Z7%SjQsb=l1#0Zfc2nX^((Ed7pE;?84rf7t7dA`O&`DuF4jE7c%?oyqL4H&G&VV54E=z_lT=6X8Y%7+jaN}"
    "ZXN4pzZn;<!+D(SE0$~@PQjkKy>_kf{EGP52K$tcI(x^Le%QtTF=uv(yU*6%e$RHl{$|fS!_%nwi9`IFxfg2NPF)xBgWXc>vNAl{"
    "M_yh-?N6=32On$P0@flw;$hgMwtKL9#iEq0tzY(ztI5kQ;7(S1-;(dKei857<DCb)s&_n1t_QAu`#OGqcC<&*uL~~cWLq#a+!fRF"
    "uXef7F1P1Rw78B82f-HQFygL?7O(1XG|Co>oR_%TAzbZ7>@8#8R@hZn`x35O_{2`A#%Zum8T*qh*8AOF8YX+1(QfZJH?94>ILEHO"
    "+o#>}WG>+|4ukzO;$K5p8vGsqUrcsd^8M1<$9~ui-sk1(j?J>*Dc4vk+Y%3KhM`Ia3a80-=$*@5H=*zCUq4%Wi{12n#W#G~y)^M^"
    "@3)`Yd+i>uEcS^9e9m#fetT<S8L%{=v(?D39c=~d>#<h*nC~xH@e^;xMzd`n+AiDu#977b2dv-O?qq4>ob7GT^mcz$!{czlktr9f"
    "=4cPASlWt)!!D;i;aHj-h<N0k-Nrfvu7I7dw`&s~_V@$MLrAM&zubS?_dT%dGd!Ah?rq)p$go!YHv1%g4o?q^3G7F_=)-Ma6wAV8"
    "8>ikj;IZX}f86t9chAhi?80Q5yN*0ZT{|~C(7um#rg5{_mH74_Oa8|Un>U10$9-_%FMnXi*tJaUg&W<T>oMYp7j`J^1NltNMA-$*"
    "OKz_|+UnWO;ae9Tg&MXvv(un+fSo__-8i3id6#Ki2e%#ejrO{?TmJSZEn~n5tix%tztj=NJ@jUjDi{tN#iF-ec|O~6+Rxsb{P;iq"
    "_k91=E_SHwGJKt8Uq!nt+<);MW^RID7i@=?`_4@Kq4rhLWy-kWsE0bUO)op}Gy?0*ED;~2t@nP2uw9RbSv51wGo4g7!U5nHhiJbX"
    "?IsV=KVlc#PG3~m7B)L#%MoeZV#HGRvKxV0YHv@)?jD<~9hN52{Mb2P7yG~r&zp~xciHFf_R}ufKCsRFiQB?r>8qv_jHf+bo*Npd"
    "p}OM$9j0Wcvb|l)jnDpQZ#T!-(iiBu548L3Xs)Cjwu9ad5qDvqV<w<lvZKBHh?l=>2iYZJUzF<%>uCFOkIizxj<w6oc#o@X@P$X%"
    "mS(m0zOC?KSM$eanPJk*YL&LHf0}RW;LKq}U{VhY*MKg`j(t{6yoWi13(9N_vICZGp~+rwp9QurAH(AT&-wNh8}rZK<~(iBVZ)js"
    "8L><3aL;zUa(n{3mi^Usygiq9^Thx8f981wPYXY9*4MsP4yL!oZSzCO4pnxvw|w9c!8+@F&?~^k6nMacy^!nr>u){W6#|uo{{I%?"
    "nu@inM%in)?G(Xqi`Dilf}#xk11?oY)-E&B8XuRKnPar41mBp+H`;TV@LUdK9~bj<f3a^Lme(_y?N_<f+}{bWYP-a~=0*?PcI^UN"
    "V^84D?S!wuj?x}VUM`~-n(&};BC+GJ&GhyRZ$H2qZN3pU?A`3*5Bp*swR^_%i3sEf^J6Rdv2Cb==gQ1mXnUHsvUl^?_PG4_=QcEx"
    "rC)vU!`~mT|KfQvpU=-UlhTj1y*>L;W07zj*$=zIzs%VWST_FhxhS@r<t+?t#42a+43=y`-))E6)pOPNU7H`dL~yCuM|^(p2VehJ"
    "`(ATtwtC#u+d976?H**J8CP*Z8Cv*>UJ;r3)38_D8MFhPy)XExX8>m#*B&#z$v$F=`pa&zU@X?=Q;%E=T=Wqxg6j@X#BagUg~^^V"
    "JeK_m&Z!t-?N*$N8GdeGW9xJ0?P&MmV9oS*3!GuZv!t;;#lc>-cHtjx$`AVn+n6{cFeBJA2Qv<fOq|(AJ6d{(Tu9iqaYF2o;rl0="
    "xtR_LZ-Bq<c|*k#;N8EXg(|k$5$5B-;8Y=?VxF+WLF??w%-T#@ae{;A<~93wT01jNrP=E`Hh0@4rP<^0hU~%Ch=H-ayg=-{Z<ncM"
    "_-e1_oge8Us%GrWNZLWO=MZMtUc7p-BRZe;6Z3@@8UGd&MY9-KV0&IIf&}}~bPtRfPLYna#X}iR!Qzx+!V=s4!#N>t{)DBst&}Cl"
    "W_vD^owp6a?NxLgBBKL$y&1joLR)O1kDm!MHx?KM#ybm)G9nTCp)G1#W#zf8bd2C1_IEu0()M9ti(@t%N4|xz%`DztM!QPbnu2@e"
    "%~G8cO}lM-M7Kx8vjO=VOa-n1q1rHhb<vzNk0S5kzs<HkvfqvluJLYBgN1WJDc)|)-g@~Gei;HM#zgkr-F?9w;|uKbt8iIiR_$lI"
    "iRl*H$YMr)h5MiF&XWa)aj?k5*4BcP-3pHc`^p1r>Be?+3fs69ZO=QSQ?AOS$MD<gBd2LS$jaVfSr$Y``$hRgI=&tV;i+3D%I#(="
    "iVe|^13mHK&Zl(>=2H;|&2%Td#ftD+!@cL5Zng#SUKj&B&wCg87Cr;Ho89Jt`GRj?gfK{f-6vaCrkJVbnP56y*mBuT*hlSYIbn&*"
    "Aq5zAeY8@x<*KQ@A=0uf_Q|{*CmNxstkaR_8E2W9W6T&(**e&Po$~#+T^u90gWbl0ciH<9?wF@A^MD&im`8t)tzhw%Sw5tH8BCC^"
    "<sP>2;0FKr^a}fq_Qk%*jK$Q#nnnF%Vc3+?wv@BkX}L2CvzXCh&K(?}9Tj*R%Yp(v+LA4E+qi}mu5ukJvw&vnV7|@XB2Ugr7&FF;"
    "yI=nn6n-Fzw@k$&kgBsqEyqtwoh{PI>n+4+S|JFq#G@XAz2wRa#u6Fi4yQOFD*-HGm(w#tgpYvrIocyYAX9!Zk|-;p0x}s0gohMj"
    "n2Rryi$B1KB%_One?NKJdtro~0&9HkNF$6xq-X`1R^u)Kmg5A7p}MAA9Dhwoxb0V%ecTpIwncY53)nPfAuK6218hO9g96pE`AAQ!"
    "GxJXf`|zE(vSqV|X8#$?di0?DB=ZPj*SV=1(q(i1Xb<B=GbZ3Z#fDlMoP)JO8n?(fVsq@3qD9!W`-otAS0QGLCuR`WbpXQB5w~iQ"
    "k_`Yo^r-A#SLW_;q^0d2du|0>2y=cjqzDg-8CKoa0_o>&;8R^;Oz~K8?y4|V=9J8){T0uqmfr|^9C%S_yJ<yE4(F>hmXEp9n*O;4"
    "O9YayB`9WBJKO^|cfR`~Ms#QJ|GSd{9Fgr}Z)dfb<cgWmER1n|qc8`{o;ldAwYa{;4)DAk#tTL%?Q{FGI@p3oZp;f;Py2I+xcoL&"
    "_k}SfeeNADz_yI-r;j;>AT6*03$FtZh|e&$wEDmPeFkW^3spqwV-{s+nS1+br~im-!VC)Gf;uHb%*)qlc-muSiTJS9ToWSh%46j%"
    "CiF1o2h4AU)AvcAWBx?;QIYUV&P7-DF>?o7xUw)&{R~Q1;4E8<oCqSc@R??uPuS;zBnANlnH%L6K?Z|Nxk(G_5QXJ`)cFrw;2-uV"
    "Ea3dZ9>rhn@&B+~;4jRV5RW*zz>BmDa^K;wAC|k@fD~*Yrc4j_NV7P%&zvBgNoM)xZbC{ovAGm^e8Vup;M?W5W+ad@+P@ThDh*HR"
    "CERzwedTYXSwi!J2>Ib;nE-O#inASc92X)zNS=D_7h94RAP+XV%vuL<3xEUzMp-O3W@(4oMZ;Q`Tm+ix!`;D>;<Tliaf3OT9bWm-"
    "cmN3&dBUM%uE^r;mL+dKz~9(bd#6jcZ0$m$PY@Ij5)k(whiWIvPI3gaaJb>}aa0O(JbRq}^O6<6{t5e_bp&dr`?gqH$7Y;P+|UOg"
    "KFsU^9>a@u{<s0<C{TY_G)Gr_#C<Ei$jW9M(_PtW-z{1CX|BtTu6ZDPz%-!M-^H3K&S~)q3tbQr+2>_{*hS)`;o#xxk$QT91JG%O"
    "-8WP6&Uo;BVp?S}pCzl<4$A0&kl?cl+#Gy2cH<oA#^25T16E+-5BHyN285*iE?mo&s%7ab_|ci~zH!p0+NnZD2KSHj<HalLEF1{X"
    "@GX8Sl!BNu%nr<9JWi>C#b<lV&MX7_`xvPBf`LaI0PJ-a;}wsso;OUw(v}AS{$KxM8z7G%l`$;GK|&Lg*?TEeAb^JPMz}~DVb7j5"
    "iz_S%suTE5#Kr;pxJF%K*AYa<0TSYTOE}!}L>J)p;p=zN-q0e#n&s>5Rc33)%&j?gJ_5^tzzOEBp70Fu<NIL2XO;cnuaNMayU}*%"
    "*xDjrqW#~`NW7*t+uCt+h1G1Kedq^4$gH?^$QlR$*|jXAJ*ovxs+jxMuA&^xa<z{rPk1wPZ{gs@T;v>BM!~(=O;*hvi3;PW@kYPV"
    "M1+5KaqsrcKf1f{QQLs1xHPN_jNN#-`zi%Iw)`C6(~vv9oic$lT-_Qj4S~VLB8^3jX$O_K)^<vENXNkrJCDSV7c7Og6dCg$xE2OF"
    "!~rJkIa_|@DRua47ZxEpltQ?>=j;W7vxo{&KD?Rd)y35Nw*iZ=^dtL$oxCA907_vf^DVRQLWep-bw%>GJpEw`-~kE1B*Up%xXm5B"
    "K}FdMRP?+#ChXB39Pip}uI)lg{w$YXgq6<R%E4U3BIthCm@C-Rmme4Wb!I{e5X?RzSPG2@Aa<w>MQwF^7!~#sfc0<GO~znee_fD`"
    ";-L^($KD_2(ZTNc0!N!S;AJh%xLz7y+TGKR+p)0+H!C4B`yFsw_I!p6pk6CD_NZ-`9bkX#z!r52caiTc`zQV<dy72g&o$}*#UP~8"
    "oSbE3cKtsQ-K1U1+p(pXQhs(~b~fBb^ZiPP7&4z)q!ngOhsb~gaU$H``D~lb{(0%fuiR|=I^iMrsC1THdyW9orfan4xHJ~6j&kRA"
    "jHZS0A^?ritYZ_1!YJ-Ke!<SqFciL2fX2R1hj<4XKh^H<;aJUqES@HqCqfeRu;Z3r0%{fyoQ#xXV$WtujS&GOt>_09wt$clt^pEK"
    "A-WxBJmml|$0AlUi5B(kAFS>ca@S3u<Hq}eZhwWIX~{Trp)r$YCKYGa-b-i*0q9NvY|oNR$Gi<yGaM)LGo_uRI?(DzW)H}*M=x+7"
    "kVaB!w&TodE%x%nE2AAznWQtL=z$l2*mXfV>E~gn%~=Vye&|oenB}M7&CO{6;Ve)b`Uhv<4(NpEV~GGwhjO|6Xh)uKssbEySJ;DX"
    "`~=Q6GNe?5kKENP-sA@j;CROz2DpiNHr5bV<T92dF*;8ncvw_c`G+M?<es+)Mt4<cJK`*6bVyy-GJC_*ME&|pkk<UTqM$u4%pGRr"
    "Oay4WUV;zW{rZ=gapHxKNx<`lYYQNOM|eC_{C7lecSU@+W<1%)epJGN+Mz{p6=jEYV&U(_BU*r9@t~e2V?qYa?_5q4Uuq8o7-qby"
    "A~6ff_$1C>oL1y!z)}(Vbqw;#m8fZ#{b4q5&JinpID&xPak~Xvb#TN7kXnl*xoRvkgRlGpzPNG^bsi_PuG5_!6!l+QrUiT90QY6l"
    "m01&y1p}*(_6e<BE^zhx$oraXEn6gac6k;pBTz(5wnG_zLa@>`sHX|~wX+A@W?mS&+3h2FEr0#%z|h2=@2~%e)0pQCX&lJ*aC8?D"
    "Dgvn*sD%d)-;vevV=dRkvwbk+AyWfB6@|G;qzX%ZCY4+*_-V3TlWok8gC!T_YV3OW{&}&;4h!}6bA@?u7h%cxMfc0_d$-ziMQMeV"
    "SA0`R)&Xb>L;NZJ!Tx?n9&XDqtJDbSg0HjF5iVFXyX%3-BS4y37|{K-z)5_Ac=VvSA89{qybjuE8{Qw#&%n38eFjB>U-oB?OGMSX"
    "zlvV5QCl3yA>@=0mLX%g*<t}!8yrY<XhZl#*Aau>DTEB5n&7nCh2RK~n(@|jT+I^}l({LbE$$$3Hf(PQza72sZ4vDtg!-WB+g)aL"
    "=czP{cY!%9-gbf$7TOq9!u6Na{IZ%ilhk3qw)J(O_oCvNeYZW<f@o0-+@H|eZb8IEa)!cO>@UE%78|@xTprky-6>p@N+@BE1DGHO"
    "6>3kGd74`;&6{Q=e5zgB>ba|+UrR`K6~b2lLv`!*>_1d|4QHnHW&9#|P|H4=8G%2#S!$<%M>k$7md&tIXE<$^87!{hM|`8Y{AHKZ"
    "ssuAt_@K}ehb?2vIOVbq2v~zY6-#m#Ha5E-EAY){MOvlZ(_zX4PZ#j$!pQ9lO1KtV<r@e}W(I~x5Dj6PqQhxniRlYI&EDL!H(r$4"
    "^8x^KG1_+&48h9?=dw)E_Wi!SA{WRGH`?w6%f<^Yd)~|d?=0M;yb~B1yEDG5X_JZF-80qNRRN_Du~Ze?k%f|0o=TNqL|Qw0W(eb}"
    "rX`|w6?#iT3Br(X(x<@HdIW80Y?vHJuc`>S4&sFkqR{NV?cms_Gj51H7Q+?aypSJeDRQs$1^%A2FP!=}V#xWGv5tM3S^a|@qf5&x"
    "wi6Giu;uEDt;GL_&zl1speQ~Th1nO)>$TO{p9qogLU4ojojvPXx?l!diAN;#P6ZeXHgKDG&<tc3*sUmU4-Q#l1`Rg9y^f#>p{`~Z"
    "ITBhh>vb9(kSs1dry~oCjJQVNZeaVM)bikU;__idH{(F-+9~|TN8m^zr<HBo3BI*kmr1n902g%UF-G<ihfAC-T$roIj+dbMQMDZe"
    "x_2zvVy5^DX&Rnvo#&l9p8$l^EHxkv<^ol-iYqq}QmpHCfB`DgCPCB=Uu$+Qz@iu7folZFj<lzU76`)UnMWHD-(+Qte7C$<=t~4>"
    "k7~YHJ6f`utJdQ5(H;Z-Z4z?}@a67yTOUnGfO>`C`PaV>syOx=)I<z!Z&46oS3op4h&8|&OEj|mpt2F`po{%9WBUGSi}Tg0+(85z"
    "Ux7Pxre1|i*j^bKK12{yY}1A8K%h*Z7UJIt5YjXPF#`6&`$I94oHVn$mP-&BtHWdLXwb{H0$Z~cMJwZH3JkRbk(HGFh#&1|7GMxG"
    "0u>TBkmwkKPNYwTE>7nGLHbBslF7ip>JTfNwi~KuaRVd%4rpyHHa3=VV6Xy9VHwzD|JhyLg=kp7($Q&GM2!^*l_&%M`X_$(!s9WS"
    "J1$_vO8)J^vxQ^`)qoV79cE_fpqI54XVzFOl;C)7_<*m7ZvkCYjN)h2?%+HJF}^<aazwkW0EQqo6YVsPs$J4LUBFPidtpxgKHxW("
    "X+))w-mypij9VX6S=p22WXanih=)A1FIyz0)BGiKG7;!3ONBAP`rs!ki*L-t?9qZyRSvpL`|s;+KO}q6P8n%0IA$;;$~7YE2p1e#"
    "IAKd4fnBx;YV{QWBP;?MYFp~#NCcSKaA`lXl|I@lj+R8Dh|;2j$4qg+-&AHnnbPZ9Dz@080^{}8pfGB|;|rTj#ko>J2?Hqv2Ph@r"
    "+uuiWR|C*k<OPd)SjN4(b&+8^lGsKI{$;r|oCMqwB8lw%)`jIkq|>fAWJj>Qg5_ZOyY2fAbBN%XjR0iw53J+|j)U#h*k%AmT5ffm"
    "N?sxM`P(_eVeQU{@DP*(lryi#90>pe4^#OVY5iyxYs<#%n7{>=b2aKoE8w#{20-UT?$|D#%$7SA<``aOXJ*zJPL^PgXHD9H{bd5y"
    "q#6?;Q_wkwKi5_@ewfy#&))5E2>W|aWm^_8ET%&^#KiL_f?+WK%6jeW;0GAS8PRde8y+4(IpPaMbuwRNi^Mq8%)`RG49qOsZo66s"
    "h1Pq+UpGb{>n2>&FN9mgH_Nz)gl*?f4U1A!%d+3bzIkH(TbAb)O6*QiFM9+}7Gr@!a}?e^4$7JZO1S5|qKMD(vAH+fb}Wb4x*_2!"
    "N7b9A2v}`S+ql72n7r<e9ZIhu`wo8w!W@zqWZFwdib=NnCKnq)Qv76b?ZFRYP3#eo-FZmgG1alBzudXNV_VCZ$N)wElW_`+-Mtq1"
    "cu5pVB5y2A7fni^R(jHM;(;%NOcS^x@Sk5O*%5Qp)2!j>BX9KrD$G59DMUN=PUNKt1E9;naekaa5z>zKw1mae`~u-T3jQ=JZSPos"
    "8<Vq%k}J27W#TK=tPd9gc{RKdp7aSRJ)-h`l-nA=P@uiVJ5K|y5XSV#B-=i<A`RgHx|V&N>d_!l2&37GT|{oc2+-$Z``x+D4`eib"
    "RE5_fZMnTl!S@1KE72Y4x6C{{gaa$zAi(zTL=C*84P6q>1gaGX83;5xQky_=RMLi=$1V)7UuSGW_e|lx9vP6#fOTDLGhpG6;y99t"
    "Xyz6yR>yiy?J&Zq(2lMX%P^6s=Ay^F9iHV04V$O4kN)zK-Ckr*q#e&Qhx91h_6scb&5}KwlK{SY?f$+X!T1<e)wWb?e?uODD{L!9"
    "L?VwZ4h*6yj|jXMm%sjv;D&etMk!{`%C?gr_;fpx7A$qSBcxL1fi=e64qnLrAOBmUz&8W4(bjJQ10mRsxuyi!4jpztY-_|8?iX=4"
    "h_`~!B0QP;*S~)vU>|7Jg+i80D~a6Ehh5rFUWMH1yDF-5%Pq(lBe_K|b@p-~Gc9gakOiZP9g6#G3z_I3<RA-YFoDnT1q{dTEh`=)"
    "FYD}Hba#tYtMJt;RGECGlKW+e&TqGMTv;C#=UXO*0Wl7j7==pjPSMh6F9fk90(2em=mmCg?YXhc!YnX<Gl&mtD2WOQk=Kv;fi<6j"
    "k8z)p77I=h&d-GQkv20-vn9`fmMt;yy18YT!8D_n*boe%dSsbPIS7;IqYYRIQEf`3Uo9UU(A=14OSd*w3jRM)<S@Sl0)pcJReDu;"
    "F@4omwR!PAtQ7}~|7BcQDtbc0&k7G}L5>HT`Qw>k0E67lPQ`j@NaJ4TnFuxRwPpqY=LctAk}-@!jtbnU&AQgnYnj2V2$F4EluHEX"
    "GLzFSMph#UW0CN}Y=5X=tk|E_dIr-9er?tc7qK$nm>K#a!K(t|7-XP*Ms~`+T`f$;Hn5|Y72?p8Eu*7?a6P)Cg4WW!4wA9>0AXMk"
    "M^HZZZGu`@a$t08-=U0=K8Zk?`mgS)HYtqU4f5K>+{iPhc#)<zz}=#7+e9-aT(!JM)-Mk}dY*#4VV-dpnYEiEnd3qN3j>LD4$d7a"
    ";uUNcBn{^lKG9a|@0cgx(Gn?Qlvqq#*oz}nqdrxV4b*ucoND(3<HwbVr7aMh&Kd_)GfIYDN<d4XL3Y%SFyWuJ4;jJ0i{hgI9&+_z"
    "4D7D1tOu7sR8}yLz(4fpMM-Xa;SDdkLwnXMJcjM1xyj#q!cncZM`YIzHpHDl%uX)wWP#*NxLr*xc*6zhC0c$EA{=C|oSvw@iX)Rt"
    "VWvpvilG(KINSD^vJV(?J8VAyW?3?OCA}#tFZq7rnmoB^%Khv3Z7J|Ni<beq%L1N%aao`A1Mn4CY*^R?#1oT#^l6a=KInY`%E@Lr"
    "_;uoEG~V~|*2?6!vy2B8uw%%CpuT94a~0#I9Z~3|N!goqvo|G!w-UW`Ke~)eaGNJ7A5>FSt{d7xz{bFmYHrnC6vW-J(}5|7t;OFH"
    "pFnp5v_UEiP|QUX?N>$&Ya#Gocv6;Z#v5P)wOyfhHYuY*c(@zUUNvPjp~ytcGJ?vdlFyUGZw_D-WhKMbB=f|)FbFf#P2d6D!xjFl"
    "hV4c@Y?;9MFXr=zsG+18BD7qbxWyJSF3bB&+?J8^My?o?q`;oHZ1S`h9qetFjnMWi^CKUvL?>e5rG0i|lF8R?)ya`b{A`<!xCmST"
    ";KSKF*3xTG5t&xNdhJO-oG5`!`ka>N(`jAqbcU}ybA<e(<;-mLoH8*!Wr>$46K3gkFS{OUdTd;KLmnb+%5Axm%?`sT@A`&{h(rBj"
    "-QMt91~`nIy*9FVPh}X^1Ro%W+$#ov>Bfm#ht@qEmwOPtF(cWmfOxV&Pp)~aSgOK#WVSS_j4$RToq$L5PLT!Gb5PuZFa$XzDiv6S"
    "PBg-_d<;-oPj(x9Yk0Po*1Jgdk3@V&SC~D^(YMZSB?&%zAyQ;yC)@sMEBne;Y&``!tP7CxihvE6NpvC;nDF0l982i2n&8L)GJ@fH"
    "7ca{U3M|EKRC{X2tG2U)b^d@w7$;Q}6>EPG!t_hPH*-~x9w!>VIs_*HPgvrE82#|>?}GKlwG&t<GHllY_V~NrI6S&C@@1*S#rEcf"
    "4owFeR4pRFg71Z!)uBglTNB!y!Zo9}_h%;p0D{mN7IqY%jbe|opqKoceP5^&ky~x)6mfm~A{?R`>;U>x90nw{hY?$7H=6yvAzyiW"
    "*gpF8x2`4VZU;9X*iL<0S`|;#))0|3;UmD--c`*6B4dvS^|7cQ#6tHY%Ofm8FEHPB@GNk#_pEsEJvP;jJzTc4?FT0^+bcxw4fZ?`"
    "gNh$Ht3UHH!RgP6C>W^&X=sNG&A{YzSjfdUl77XK&uE)a=pznJazbQRM}N=^aZ-yy;_czj#hZuJLx^4oi!C$nhA1EYmh7dgfi(dH"
    "c;m#?^zdVrJAm_mHB0+of3uha#ZpJR8$6W~8@If7p~BrCzp>g~n7!+^s2bMrdka(vB#~UgySRp~RfO@t7X+jpdzcRM4o8u1_^ium"
    "BoggGM-u^3jqHVC-yRMb&<0?nxB^kfS*P(nEZa@E-e3Q>#}E@M5^Bo3Ib=!eJuV26P;_SAj>7)I8CdoV75rIHa^VSk(xMnb+v~qZ"
    "M)sewc`SI4^+{eb_c-DsGh~wo8Kl<`j!soyG>T#&4!{1DY1Kj9i>d_?BAb+I3RM^QhlCrx3!ph0_lCreJ<8(maS9I!C1yjvXmjMq"
    "A(lcSDLQ`e2D>3eSpZ)ORg;<JdvICH`hrOTvw4WD=mTn<dFDSE)c*t=wzPg(G?)CRg^geK6E%T7p;A0`wSwQd+LsrM=04y6f~(Oo"
    "2C_7&YRFUuUQ0@mnb%J-p2o|i6*aOzZXSQ4W7Ao{%xuw^3rxQFNjQwLQ&o>_=i%<b4zPd+Yt&s?m$R>drBD|pia<Ep7NOZWP@G6k"
    "1x<nFah(Nsw*UT@IsXgWvnzJcsqNaECe><>?&Qu)8;~im*-;m{<G>*2Cl`s8<hP5ONF6NDhQ;FZ@sHlYS)LJzv)q`WrPYqwmArby"
    "xA+%0Yj_HsAaQc$*Mv^P_pxatVKk0{4JgtM^&%P@;tXQe%J|1v<4EFJ(Y@n&?P2+jH;4_~U<_cfZgJ`r$stuiJr`xIF0|;LdctFS"
    "Z$1s8aYxWr*c^`N1H9!hy!2dyEyQF}2?PQuw6l@a9%cT`Y}qDP8wEb$FekhPEFq=05#MWvr-OCPb{26!V}TCgE-D4ABD?Z&HZ0-!"
    "NeHS|CwHmNoTWXF<e|VHVWAmyb_)w^=tH*s$Q&6e1hrZV+0=!N?UD#5<m6ZOPIMVNM#Q5lJ7otnta#A&dDSdzlZO2$$p5v=CN=iL"
    "+0ikT>$fA_NyLEui*Q0iSDDhEVs-K#B2pkjU9<paTI=QsX_xHr2lQsAuAoPTfxol<LR|!!Y+^`6tO--o!dNO)sU3wJkb;67NO}4M"
    "Xu~4G91*Ye9yVneA_+LhaK+*6%ugU6>O>DEo^y%-NmZRhhTFOIv6zrymU@RRyl4f-k-@>PJF-P|#A-G2bz2RgLhAqyUR%Qf%rvdA"
    "&M1Tw19?e>XPhViT25DdBe7~zr1gqUmguS=7c~_iEQRU*Yb$q#4i#`v8G_Dk#XnI`nB_}8P@|xB17&rvq#o#PtY7y2ua$U-C86nB"
    "^m#T!dLZcx_q$!QH|+mbwN{;tt$Ny#+xhc8z%4h-SYDX06ux-R1`AjkKtJZ_B);)z(UN!IMo?iXGC6P`gFX1zp22+}&GQ9(CJUnn"
    "8E$6YPLd!y_9K%mI01I~^J>{&h)?t2DkGQNY(y8m7Y<M3TRF^ea~Eu++pSm8B));!R3t!5`P-i>DqT#N9CmCHe$^t{>{iq$*X05C"
    "aguxvk^GWruj_;Cnw2~(a1Ggl7Vmxr8Fb?$tZa(jeZ|RJH=mh{B|Qu^EY_J5(YR7?nc&n5Lf#0J23u>%KIoFN<KwsOR)7(Mi@TFK"
    "IN1LB9EHT$4KJ)NW^~jGjxf&${2_`UcIG<L8?kBdu(9JUQ9q$JP`BOsDbbtpCT$NiVgjRrbF%P=(b3c*_+o#e8Fc3S`;_30*Kr;C"
    "8=EPMh#hFz7VKf!BWM=AiJB$Ib&9dNhoL2&TEZJgI^LQ^r-Azejq9j8Mfk;b-~xUFYTUz;9gwn`qb8;MXzmSvpst1wvk*P|Z+4k~"
    "L<{w)3Gm~N<HQ%gdpP}9GqQhm#2fKdxbPsfQ^n#-IZe%dX%Mw0c4+7n1+}9h2D_Nrn`g;bXK7`^_1V&~2C8OtHY5S<GSAiC!vCL+"
    "1R)NU*Y<6%kp2BTKj6m4>iR_}%5Fbg)(*W2f0^y}nL_vdI#37X78g6?AT|u2Yd7One}#{kR&^`EveuFHSpCj!VbSxBH}lLlKClIe"
    "<{6P=#k-hde1J|nTnOa>F9i}cB>k8Y&xR=Df!vZf4KidCnknq1D_JR)9ZW>jJQ4p39JmD@3^`Eqx!!Stu)}fM&2V?>LfW&zz`WfA"
    "N^u8y1^Y@-apQRNga)i!#QFq+D+>qkFE$FGW}cVdZH;^W!E%~q4_#!dlSO}ky!QBt0|l6-c^n4&<?+^1_@iu8mnvcXJ3#$o%^Xk+"
    "g?%^jo^hkoNT$bpuNv$T@{G;?<cG;MOWx_hQCz4cD3G!}X}F--s+eq_qGcI;H<<Vy`2e>|Wq;UdLg{7CM}^wML`j8USAcU_VS&np"
    "MelMw!TABDzW2WS(Gz*aO-|#4Fr#c37a|76_GVj0Ijz{LYY)%%83)v2csYPeu)JRg%ey#jodknQRpAm)ctK>89Z-=fa2f?&*(D=T"
    "J94$1_aVWSt&T*dQmcG=PI5$uf*SG`m99^gtrz2IC2|5F1z^ZJz&(7i<~rS&?-XjSs?n%AfN=Qh|G^&sLQY8bE#?_0=(V#f6DX~j"
    "v&OFPhQPDD@YAsi8}NoLQ$qxxwzBN)8!`6gOULf6)t+B4a-t*|!J*Sw+do)>Z^jY1)y`HnBEeM6%yw{v6uJQ@d*Nwpd;9%Y5L*)w"
    "G7KN;A8;JRz+#KS@(y(l+})bzV|X%`#q0L=VtdIss`nLC0`{wc2#DIHB?sj0%0r?-fe*0C-eyVpAwUk(D7H0Q+a-;6Q4uS@1$3a3"
    "M4`K}n=$jMwrGaR4A^WxHL-o7OPPCat{kEP?3VEh*szQ8i~`O{cB0%Ipr(3+#+p4jcHwh7m<=YDc_#2sP$u9wJAZZoX9#JUooDro"
    "Y`qw*LR~~_c%HRqR6CuEqZilg)9sZE&<`kF3X%q<T~QwmZKBvGyNJFx`e+tDe|mG^&e0aTYcjRL$vh<uvcxxIpp8z%(LeTno1JxG"
    "PonT6Y^kgTPe8t^;8Du%64egh-o~35pNP||qikXD5TH4CWSPa1$$A7|0EbSv1#ldA<vW=)$PpJ6gV89V+KzY^-U;I^#p*77ytc<s"
    "<!w;Dd_!YD<KZsSh3&r)ZWArq3wUaScR0*!l$ULlbeBCr7UIB^I*i1ZEcjz5nr)U!0kvf@dw!l{zua*l|4=2jdy)LH`$n50Bcx$L"
    ";JF~Kj4b%DRx?QQs%%q_G>H@HLgoMS33a~-2{FZ+Tw&<L#hBQbom9VOnf9j$8iKY{aPgZkc!w@1YpF+3nGU==i3NLGys^KlwFZrT"
    "kfpQtz*Br@$EZj5h#lD=`0}!fH*Z32=hUMkSn{EYsr1s?Ac0Q?!7!shaMwC}cID%<Ep%i-5VfD^VjgUHvxF7#GE3PdnT#bH>VOM`"
    "mEGyC=`gaV5LnY!gX6si_r^lksTQQ<^)vg}7Y(d~ti$0|%_VhRMe#Bar6GX_REo}pyHX&?4J?^UO}xLV^LY!knX6?PEy<p^Oz+XF"
    "ZSNAOo5_CR-g8JiSU&0kGE}a7E@A;L210zO1g3Z{`#T9Hc4wQ_8|<7!SJY%>t^K=~AWX(*q%tX#c+{LWQ>qDp-+}bb(sp`w<Tpbl"
    "Cmp}?<hj~yYLna+2nzH>u8)<w@YcsTvEtkjMHTEkzZ{tFY){EA`;c5Lhu62$tS)%=Pi-m$aDmOJD(qQ?Xi;eD1^K3(MTlLAdk0|5"
    "SvZnqwalI^vb)rCHm5!mBw0zyj!;AE{0N8-sY6a8GH?zNw3otdOG7Wkmhb#eQPj;Fy_p3~4L3w2*sl3DqjM50Z8nU7wh84r0>?DH"
    "c7X!~KhdX_gG;^ksl8)iS9UH-0yK_z(pstI6iF;H#&eu>=VaAV?}%tF3?AY=^n-(Kh~)X#zvemcl~d+Gj^Hh9cy<-CGgf-3m7O@8"
    "#2b-#VMa_1pA9c&7;6GdB{j8}?Ce>p@%}t4-8rDgg%wl5CO8Ep{A`mLn1Ifub>qznfz+TYi1h4uFXzMx2F)rWh`0bU2(!X~X2dBn"
    "m%8}#LGrDl0SoFd?T{-)rvo&1c3;f(ot&V!#$p}_Nshtyf>yO;xepoY)Pk(zEiKt0$=3bWy15%KRI41=b7VV_`2`Gf>yMvc<8k)d"
    "FgoXgWP0r)uU%@+AJAmKs<N6C1ce<j*I^bih+vE^d~rpPe=pk1RL`}0nJl_r*x3>T06=`?1@UQP&mTA|u;7%_Qe<SN(!z(`;LTRx"
    "{!L|ovNu!REt0*#7h<nioZF1I>|;`<V9phq#WA4w;RD$M>b~Fsf1nGiYOrwoYZRB3G&svEs81PtxKh82R6={d=MsnnD-)pK{YLE<"
    "5i%KrwD5XeO_J%YovZQY`VxJtkv;)%f}Oj?E?h>s?*+~K@7%Ly-rm{3`4`+bwZRTodqhC6LB0PpZ`u8B!<b5VWoab!G^&M6&vT+Y"
    "O|f>|peSe_wiY_Hva#E16pdw8)gas9jI-Z_os(2^6cnbi(2hQMAeWEzYD9z+`+%Y%%AWQT$rNZogvj7TgE}&aBmv-%y&$)r%<)+S"
    "KVY#WC!En#2%?w-*GS<50js0t7IS-HoHe4G&bhU^kxX*Cw{Tf!k)ea`&B@Q8Mxk`|3E+k;%e%)z4UFDwJurqf1F=ePH83JH53a`u"
    "QBEB*EWA{`ZB=Q~#;5EAHxu#rRFolJDLzN$bq27XUKmKgJbTGjO48voik{N5?GjSTwgzuaqO;e7lRa`Tz|82F1Mtu%St#$=q_8&w"
    "aLDj2_f)s(q#b3iAZHz<ENl#DDJS@!4}m0sWcNgyK!K9&=9dkNx1B+PZKHB}A!@m8;tJZNkg>|u1hlWhf_8>L;mKSWAOiNih5p!G"
    "7A#X$1ez(#)0#dKib7q2ZM}3FBS1T-97&`ZX&zaFZ&zENI(D~)J}9t|H_T}MLE|X)F$hbDuwpk~m9BK2mm$BNctBi%d0-a+_+i9h"
    "w9hC(&h`b$WI$FaqYlp~eEf4p?^-W9J17X|%o1N5kNurx_Zq6{3{s&t(J?pF4wzGz3=AO?v&NzN6PO<K2W%$wJ~UAH)gu3FgB_k7"
    "7n%3Oo>9hwVL&Fxa)ZhcRB}`=N-ArS3Ms|Ppx_+m6pWLZKXGM)k$T_2{I9>2?qC4%C{@Bk>bp)!#A@Fvu19_P)~bktwsYr+6#RTk"
    "i4g7H{qE7LOGqC1BvjJSF1Fgs;0=}$a?Uu|HIG|#EIYQ)W<^XUCQ|PWhxTqV0Msb8P^e*MR*9~2HW{HIde_x0ds;J^7}m;w+}-Y?"
    "Hq5CjZ#<(LLsae2PR4ju<90e3wlT%FMx?;F@TCGHT!NAm*ga6Wh!>FZg!@xFlDubt2Nes3NlN4*Ax$M<#kF-V|36mnRNCg2(pm5l"
    "ObckivAsy4eKC=wL(gaB>b!dre+NdN1dId0x=IYKOX?<j35s0$mAYio1xsBRajM!)dX<V(mmm!|X@g<4+Szq1C_4aJKRc7(nJkYY"
    "8A!P2GfpUg-AC>K)HZ9vIK`kCyGx?!4JaIbwu16v<ZBElz|J@SN2s3$1F;FV;b$wMQHAmC7BpE5&)#63@ykFFBv7#8^o=y&#7z*j"
    "G{reERA#-eMS%;95r7zL>WqSe7eNcps_Npz)Su);V3R9h1+Tl6JQbzFbPB)+w6RXT^bc3zHIhgu$l*sD6*&wRihDKuFxFBCu2?hu"
    "fWX6q0`K5$Isp5d@hbhLE}^(k<7HwtZ7HFElvhSEVSaQ{ovH4PCoMkFmR*7&16Kq=k>ZN(33KJsof=z-tQsJS!;%bJKJ)zxs|e`L"
    "eiCrVz7*-K0Ji?3S)%CQjrJs58?}?8OQMtM28(FSc3<Ok#m2;TK^O6=915j}O%cvAkOtvY&2lcPNlPouk|u~KP8UJ$Gi6q3x=Hlr"
    "0seCRww!?KrwHMhlxlX7;{*VCu6aKD6b{k784JM+gHt*LCwEWe!lnEKyv@+OaHepCi4Ov!f-^>j--`D}>vm$7>4=nCeGFi(N+rYM"
    "^nq+7bOJ`H@Dp=+r{w!4|DN=oN~ZYl3J0-~DgFNUfCKg&g^dpC$Z%38YUz=}0=IUZlX`G5o!C-JO4|)$B#i2&_Vk-DjH}XZTA=t#"
    "boMA8+YGRnwFBJtH<hO)!^T+HNx8sixZ&St7e{KOEJ{UDJmnM04R(a2-GDPKX~(Ty3Jhc<pem+8xL{WU|M?muyF5;t-YokOGtDcp"
    "kSqKteFhNU*ewe=UUlM(F86Y!@kn;G(K)xnGO~B$(V~z_5o8i!B7(mQiwL0Ssii^<T1fO^{0>3AbUV8dlD=Z5<S#(jfu-Q2U=4$Q"
    "3F*D)x>Fj#lY_m+xfAIB_a^HvCJ0~;wdy}BDWf6%XWQ>|30bKKejyE-kUBUH>U=yq@0PlypOWKIU`+vN5n!vBYT62PCW-wpf}yxB"
    "nu;M(4tTnA#Zd|>M2*l<h~{Kt-U~38v5ss=Mu3U1=WUZ<*i~()TJ+HGJC*r2M0P?kHKM44T2vp2oonw3`5}T0mA2W>yBD!9(WN}Q"
    "j%NOS_0z<C*ezM%71HAVO;YFYr1@Q2ZGG%e?fMFikJ35q6T23C4|OHb?|Rp3cAzc_n*i=Q9ttwxOkHfUg=_+acSR+zbw*o~KwT#u"
    "KBse_3yMwg>@&EaH;h6)UW;u(!2eAhKcQ?#1$&njEc4D$%_&bB^rV2y`AffE!W4Qcf?bH1AH*VY1xo2WAMpXGh2w04zb9HGo9{Wb"
    "fIVW_?~-|v1O_@NaE03W&mNH{+2IhkaO$bU>Kav2@oEC2TAVq0msXI`nusA5FeKe;m9~Ey{qwuJD?*096TqjNEm+1sjjh`2DVphE"
    "{gL4E2U=17@+u7ILVyo7;!5qH!cP571uUZq7`k7DOBaJWRwh<+{nC7#&2A+sm3T3|)LxUK<t??K6_7tsdBV}~rxa!i1Hamv6oVap"
    "JZ=;cr5J%%U?!QZ7ODsUDUQJttNF?*z&A`EnvWTG;6U~08IZgrp2P+E^mFgJWYUgL(Ou(!vpV6}{wpu0_I1XhX|{<dzM6|rUIO*&"
    "uMI3LSxK<N<s%M}$VRQE_X|aY-xsx8xGrP~ZDMX;=rOwnh(%e5MPVsE642zVk+71-%qJu=b04Wl`qJgd*WQ|O884QwG<Ko)S#LoI"
    "`&Z)SM6=e(?7oFTP;6KylC77h2`j4bt{IKqKrRpVD&<5t?~1Vq4eckhGKM;uhGNerOIoD1%xll0sh8)obdk;zC~k`n4S)eXzLw{9"
    "1ENsN1#xu#pper7Pxb}?c~Maoaxth!Hs<DUsrRj<;tt77laE2cXdrMic6QU|$bbC@=BKT2U@Bh1)OuA`idf}2bb*rAO6^je7TIqr"
    "Sk{BYNRB>qKiD(;cFquA^r;Ga3UejN+rYL}$|VRPZ9#QdoMVy|9d#>hx0`VSTpJnEBQ?*Y(}K5-&jjHQR+eo|fI~1&xO;)Si!DXv"
    "(Xh9VLJpmekL|%cf20Yf0RlG_08_E)W7hJ>EAco9wkhVqkURQgDWISN=B@h_Hvw^05-j?@gX}1K8rTIJ1KMfW6bqVkCK<lJ*`16D"
    "G#RAaqoHKv&dT;xoG&#e0nQ3py6Ycx+>1R2P3)B)q;dhtdm&j`pIyW;6F&TFn?<MgYedf8JMbAOHacux-+bH~d9}*HAB<39OJ$Z>"
    "{91bks|t`{fPG4klcPc`Re`W?yY*BoiC9IhmZo9|MTh6D2pgjRW40V1DR+){rDmH)%3q3GPuKD5Z-j}ij=Hc8mimj@A<2s496t$s"
    "$++*GSzL6!S!+qI+?L;l#Nc@&!d(${)?1}Gm;c$EnwQ-~4%Y-RXW9JbZ_Cw3@VqJ=cs;}Nf|c!u|48wc-mGyNt0GKg)}0Twn^O4m"
    "_l?J0WPtw88;G8>6&CDM_MgR3sIiCPsb1^jCo)&V%&CT%`7jFho}Si4YUuw+T2o^?um*Uv18ZVlfmZ-c<pyz37zsl&+mlH3hycEX"
    "wl=NnjRg~cCi$9pG3JHu1ZLs0FD%z9hhGGBLe)+=f*E|<2m%5r?!tcMifLLqbP=soSLPQKx!*l|zUXh#gs;pSN4T#=e1+=3xAsh!"
    "h`4}z$Q`GqIoG8)u=Uwop`}*LB)w(fhq^4pqjw5@$7;wDZn_(@+N-!@FO%iebdu!t2zQ_}*pA&t64ox~6#lC4cvnw29>)m{fz)0u"
    "I3kB;TpaLR0*JdyE7`b3-Mo<lJ+MWVXSq9n<rwT{HhD5_Qcuae=~so+Kty3`4*UWviSo!bbw}0;vu0*2XXPcFO9NXaopDCWNoJI!"
    "X9@Rd?BxSPC0ONQAuozr>m}akU#RquWjO&qGFK796_HzxU4l+eEpfuCag`|`+qAT3BI(t4kdzP1K4Z3ChTz^6YJ1Kp1Jwh=@K89O"
    "TZt-UlF{hcbWOAhL|T?<x3O;+)JNkrt6?6RETGcB@ctm<Cwm`~HanUgZ!P#V>--`<gbD<@M8cqvs1t;A;wqM3L-CzWzvx3#5bUvT"
    "gAjh;q_-SeG<gC6aDfl|Wh~Z<)~*FLfzq#kfzQRHFK|~`?K?Ud(ud9HtuHhrb~S-2u|t?3?OL_Mnn|+QAG}=b)dpC<B0U;}zu1re"
    "xMwZ{gt*7<8H!85=9{HaI7K?8#trnh4%%(|X~I~_AAoRN>%a8LTBLJsjZmEDWj+rxHfw;JmavivTAaaqE=Q^>Uj$s1xGv#Bu#cee"
    "+D)>3){Z-0ap&v%a216IoSu*}yE)$krMNEMG>XxMuJv|AOms3+LB|K)v;FQ5BBr*`#XuojcEB=Zr@IXZyxR_=Vmt7B=T;nPa<Xkl"
    "UceqEUl&FMs*EMIVhT2aLw|vi2WW*;XSB*~FsePgD-Q*S>`u@HdiypzLiyXaYq#b*J3;v;^c|3McWH(We)+>T1xE(F<i1x%PaPEm"
    "8g<x;o>PcnLcm1U5S*o{rv4sUQgMpdIy!qCLIUK(nEd`64Zz@5`BlY>!Xev5)MDF-BB(y@H>ib<sy7!o*VhRj$aiEnC=M}B3Tddb"
    "rxxR4)satg3RBTS{fV0RAv}pvLj{E5%29>p(#3SP@f*L57Ue_8Tv~XyEGqKmX2+e>IDm>p6;+vIjVaM2B2qjDq&jW8RZGzmyNjxB"
    "pTi1Yalt(mlrUp2zOzDrhN)p`PVzM{iJvGECF#n9Ea4Hf3Syb_k?JC18%jWzP*az!ew8yiEWc|RO)Nmke|IqK{kQ^i`%*K^COu7|"
    "f}WC{Y@v3;XF*0sH6ly0xGkJX1R>K(tw-&PYlY*yvdsHr2`Z-ZsU{3qTG!>=O?CDho3dT9ivdY0FIRa_+wYlMol&2h$3E9Uj$BmZ"
    "0};n*1uAuhsQ$}fEY~N61<<^T9aZFCc*=05tjTiyJ!quPGOmcHYWzxitBAkgz`&B|qw6WZePz3^toX8QIp2Tf`FGfIL3<L2+L&xY"
    "x}91uNTPU+%AfX<hg2HXvmdLHglAHG?_5^tt#1d`b>A$bTzrgC=TiP}ivmD%UeMiS%$S2cgzv7_s`2V2rY$1pM0TW!mpaT_O`~tU"
    "brKEn<S32QZF!e$Hl$wPs_O~RHxB+8x`adoYl^=Py!p;G`R62MgYgK=9^bA$V~?~r+LV&(!pbb+T7*uMo)lzn<<9YRW)k8sk+_DM"
    "2**Y@6v<_$>WPm?>=e$Mw#Z@hIp<(<b8W<aYuVE`ea1Sd)tGv<OM|2y(1d-~jsSlCP}zk7z?#e2Ck@;<T!VK9Lu(bt^wPBBjifnB"
    "%0T>I>fcb%olc?sY3}}`l?a3CG8`(!iH#^Ulq<wyH5xI(vVW<`62})cFZ+gR?C%w#?uTn`yj?Az8?Zf81s6Jv!E%#K(5G!*s5V=&"
    "i6ZP91KdvB_LLVXuP6wO@OFLhnyBeJa0DM|OxJj`M}xM5X=?NQ*FOhfF2DYbaC~+OS~0To*ApA*JM>>&HE6++5D6QzZn}+gM->HP"
    "jSz=M5_FMf8M3nht8qfrl=W`T((05XO`B>X3of=7sZQQWg(o8^gQEZSMrla(=fzQi(FIdTI1nV{%C7hbv_QZhRThOHx*6er&MX_s"
    "u{5lZW#W}1p|DJA@%9zeZrVk&uaq1eHK!+{H6;n<6htktrj^<k!#YKhi@_MQ0|Y~lP-As!oUlwr!bnIczEm}=>EPX{Uq#LyvZQCh"
    "$QOd@r7Jfdc%~{^MyNC5Q?K@^=vmjq5OXVb<TdL9X;w=y#&YB*Q@0!SBD0)o6~$B#em@$A%5fbqD&R12pv;m+K9?i43tZiAKi<@M"
    "1&#Y!&2jV?;-c)k?kR`9pMFyeEW7rmX!DEWRXxK|X!B(sghex3F$(o5a$C{3#tY*}ujoXi&ipdqr<vt3ABX`>gu_+k5_`iXJ6xou"
    "j(?JIK#PRtoN_|EhXV2yiSIU23cv;xSkNXVA~UqkiD4Gxv)DSKM;D$9A8B5rkQ^Huy=?t6PWMyOm2EF}Vr%{<%hh{S)A$>E@TdHE"
    "!em@ND}LPpp%;YUQ#fhs7uoT6T<ozPP`f|&=C62YEN(UP{jAP{_j$|wVbEP_av7)aHR=>&ZZOsesrUj8A2~<CB;8oE-byX@Nunf>"
    "&gim3)v|SLqf-8Xl>Uxxd>m|6e$=~lfc}~T{=4;-Bq)B4W>&Aw+_=Dm&t(UuG>Odkh2re!hCqgh5?hlhlP&tNi1^%-hU>_gx9BCw"
    "D3<lx^y(z}E}A0ctXgMJsKTnKl6#^ZNcUo>#fP<%a^W~S)LafurM2zZ5MllzcEfNXBE<o{uDP#}e(=T?7?*K!mjee3N+Lqdv(M*r"
    "JDB<CFb}CLif6~x#ZgmRqexY0RAf(g*LAPK*NTv72JLUgtP_v9c`PT_#L%*dt4aY^rwSpOu#YgqhaxjO7u6#y*2Q!9F3XVP#)4ar"
    ">E9@5tujfkcBSw|fm)2j-4q>3ewrNw^D=ym?5cs+rK>_87OO>SNW?UIRf5&)-*SY{joeeBue&Z?m$x~<bfd;yC@ffn`M`4(q!2>y"
    "Bqa$5qt?X7zkn1;#l5RSv2j4vypzxsYDmCDScA{EL4Tz;qocBZW(<sTO$ANJH(Vk!1yqlHf)(y4dyc!n=)g%DZ6fKleVAD4aQ#V^"
    "WhtDRAiTvHj6m1x)Q3zp4p~BkcCOr;6+eZ_!6*3$M?E=K>7XjyI>GbM`X1hN5xD60@hTzEI&+~=r!ZoyKqQnmvOGXTpNX?nd}*E("
    "Ihc!U<YOOSDgRwkjpH+<8*CZjNqc>js4w7~H7W2tHG?4{M2&a89mb8(oW~g@e_Bqq6l7|3p}i(zK$=3hjaqJ)t8&4Z?@L)9&*3pM"
    "IBC_Rg2Uy_^yT1Pk`!pGs+Mt)Jr<bmPuYYEi4jERq%K%-aDe^)9uJwW<Ss<vtCjx#UA^sWXssy}SRgl|YQZI>K_}-(hDzpUD<k9d"
    "3Kw$onm3jBF9d+u<Y38LDu>M6Do)zv$7xri)k(=4Ze&uOHVGAy^Z<f4!<K#RGq>30&r-_3mz2}Spk^rs%I`i<QH}C)>uC4>8nj64"
    "m%Z>y(Ii)*&sNg*2)10hngYeC3Y+L*uf}|3@AK6i>s>y(MB@}mJZx)$CuT#J2zAt^tHKP~>yrJeJ=9qDBc$#R6DRH3#=sMQXo5ql"
    "AZ(&+T9-~Op;2PGDCA|92!r6e`g5S75F=eqtg`d<6LMROyFtF;*mMvwrFT|hD1cc&{C&^Aw`_+&X8~GkOBD;*7yJ6P(vw2dG%~0U"
    "QT#t4cdfY;Uz`DWM{WV;F<etmPB~8WDacYWdzjMG;M0-t^(e)jN5^7K!O;Ptiv=>)NM~yALD}YQaiZ3s8bKrY*{2Gs(n+&M-8&a<"
    "waZPmZ%s|8;BS(Ql|gvco+F0DScCwMnCl{5erq*H_qC|fgSRfZyc%al4FTh1EZFaF>I7M7x+lGKHW!Xdy@Z>_r)YmxWS-U|Kb49<"
    "Jk{8LV>%^3Vi+*?fmyt_eq!gcXbhh0EzC&)$aW#e;34E()4G3!i!<xmdTElDUW913z3pdI@_RlzgKT$^EF|`XJi4Bc=vWs#*K5Xk"
    "Ty?Zq_@k8;uqY}Bg?Je~xoX@#Ys>2(gH)l=-|2oT3MpN61EZ#R-6MlZz&F>YZ)}rQm{PP!Ca;Vl&{<y~YJ-;JYeGObe_OI+rH0to"
    "(vCF5cu%~LnG#KhFP-L9KGertlnbmCm*z@Q*o=Z{hbRjuaEglO9AtC?=ut|wW%Vlbj;dA5R@XW3V#P1*a7#XMN%dM$<QE|=xrWnA"
    "T0Fi4p0c@gzM37fX2ruP35?(%ynm&l_9OT-<A51xi8qc~6vV)`5!Py<-1knL<pl@vZtu@Ab}m`7=5K$tQ|e$modTnMNCDY)J~7m&"
    "HEsYQIgTb-gUHF{IVq5VRtF9YfYuJXZV}n2vCj?+z)cmlke7lSKr{^X5HPMP+fvYQzEgX3hBDI1&VY0#D`*Z%u#$&b;gtmF<yX8("
    "maWQK*JJC4F+VhxAEBU4FHTX|f#oK!%oO&n+;=z-4|a$<!FE5h<02~`A<3N;AeI+yj(|^(FeAvkrM6?P#%>6yGe=@kpDrC3*(=$p"
    "0>jP9UK=y1eXBXWyEW;@Ni<kv0~i-G8enbmirjKxA&a2_U<x4Q<H94tyqG<;)EGGs#D>uI6|Xvt=!;kcrX#{xWVoXaB`iwGT<E@W"
    "Q`@J*W#Qj*C|BfN5qxXFMKCAv%%7yi!Pd@^paX{i)9%b_zGG_3$U$QIG6g`*uMA{xeYoa$ll^ePY?(D%A9h$l`^$D0qhMf?V3#H("
    "{Si78!3W$A3Zj_0Z9|nxY<xC;cfOI(KXc*WHU_XdjOg{IM6(C>=6M#j^GLf57og`QULWRe@6q?jF>k#;LFUoY;V0jk5K`nAh6C41"
    "5+XAvHXN$EBt+CpQ>vYevxa7-JagpOM4Bc^^Ol^$mhC%oGWOW8@FJQuA?Ij2ZyjnFU#RB)nS|x+OGhPv-ktUmQgs{WO<`cRcY-9X"
    "zWVR*SeMi{GQQY&kgi_mSL~aJ7O4G|=WxK}D;1C64G?M^7RlMEnQ_0+P*38SFG-bKgK<mtKSIV)`j>2MVWp<{^*7q)5yDLiXU~4Q"
    "G_izOmFU*#qh(xPZ8I1lxbfbnnPBSbSH>*-gde%A<$~$Ouvfy1Xs<hz^cgH2Fur=sk9IW{P_Df6m=^rO2pBc&Ub8eCDMi}F|NGSy"
    "&KNKa8@n1g19=*$-P0WN&|ZN_KXCL4jPU#Q&mj?aRe*Sg+y#{yJaeIII+1%D#a6cjo;5W9b;JPQ=M*B@ndpe3Q4n5*bnhSMIIM%("
    ")^43<6e8vwUcfSH6F$R3VVk|@e00q8%l^<o?%*&|On~W9sDMD_it+In-@S#t!f7fFFuv<{XR^zFN}N(f?|PIrD5(HdpfKqYWQ?vn"
    "b{Bw4=!ynx#?h-;p@fOKv>x{l<u6<)VUQ{8+b?dGlteKz*!64`VW%xdsdPN5-aoyFKiMeD-PWUJXDQ)b{y>MTvmg;ujqfQ<;wT2C"
    "T%C)=sFhz~%n&P%<r_Jmgn$`{Ma4Y@CCE<Gyz`O%$}>0pYEGVs@<qTzYt6MQJC5?jeKHF}1c~}~sR=F`&x;dB%jA?bM$Z&)y|T-r"
    "6yng!9|TRgK_L{iTwt{whiIznOltq=q*}%OMp}iM{IHGcxPzB7b=+3JX?P-ZVefAmWa6!<9UI4{yI=E3)N3Y&{OksD;KhQ0F6DaS"
    "U9J#pF9hU4%1<I|ngDTiRYWo^T{MrENm7FFFlYa(FEG>IrgBfYhI{)wM+^s7^e^B+T{_YTTc4-hp8{n$*gece-?JBb?=!6uBL$>F"
    "8SBFdLbAc72q&E*s#k%F6~1B3pfz+{AXz)DE!06l8m|*@^MkXV!J5PzlKn*hJlGYz>+9_&pGZ%t3W!$NdzSYQga!oelW$PpQUpbr"
    "&5{Gp=%k6$sZfv7oqA;nUP|^JMw>D}=DS-?1?yP-*qQa-fxO2LXaa>^uG=)X!HHZ2`=S?_7~2!j^2m>al!SLPDkO`BseA*%di&J0"
    "W@ij}2Nx&r+><aoqYHF&#UaHVcLL#@Fn`aU<3noX)Cg!Nq_RF#tfO8JDCdZalxq;#EY|O>PnRq1!lSIOrw$)iG@|f4lemd=zCL^d"
    "g`H~GrT3QfxF~qzgHdPtO1=mX*&>oMz&K7*Auw1=Ttj%<ufY?N_(dEWv^Z1<#U3fTi+WRCvL6%#7Zi0^k!b?J@hday-NW*jU;k!K"
    "KS!q<z+N)0-)iws^0#y4YF<8QdG?|`XCU*RQ<_5k8CaE{$y%s_&!k43aVDXqby9%~gmI{IQfReos^@<539Fe;O@8FL+DBhl39lEV"
    "cb{K}vs!?e-hHzBieRM&0-_jWhF+Bs)1|7BDwLW(mz8He-SRRbbyah#6Ik#FN)!&0mJkU(IA5uM8x{MSseY<j<W2-cL!%60C!MnE"
    "D;7L&8<^%uq`qE=p<V^U)Ti7uQ_WKyCK(awaLFC!n^L(zqhKV)V$pBML5*KJD^nWnQ3X-aoD@Q>@Y!)J2HA|AmG(_pO3D!x@)GU}"
    "@Zo^2IR6&Wc?d6Q36~oHAV7^JZxv-tj)N<8_(3w<fQjNXe!I?5&Fkek+_DVnH=U{G?vop8l^8W9hP@NDoC=oT3{Wc&%i=NKs%CSD"
    "GzJb<w*Mw3Bj07-CDCx1^Jl25TA;O$J=hWBdLzM(vnWTZ6>2=YUH{LKiq-aDqG|_ym>>awD3+R$_8RK>Oe{oRcq;^aI6iGu4CF&i"
    "*mj%-IuLm|tk55ap6}uA)kt;le+GVhtKpiT%%!kgCpJc!_lTG`#8EK=P1Ei{CdcVS%W!qAcvz*|)^ggzmi8E*8i{Sst9Yn;=;49Q"
    "O4Ye(L!+X1;ucY3zBmSY4MR{WbX9~uoC2o*?2(Bkv_}bC^1MNVQd?@*46}2n?$5%xHw$cCZnKvHG`j4rQL%ArcG985FjzD$0FEKG"
    "fI}nj-y_vF@$HWXB#C#Y_2Pcc1!}ty+U;;PbqZBtnrv2GNyzuMf^}IbG|_r)#?Lz=v-;we96^5~JH|(P%ZJE-?AWo_s<CvJ=tl4y"
    "><led4HVOa1%}x(qt(j=UsFU@SZn%2&@f6eK6`gEoFv?!5Y4h4dOP7q*vfmGyoWylWDtNnu<W;xc|Zapr&m{QJH4}3Dx7MLKpBnE"
    "tYa!XfV;Dp8|YZ&S+ALcvUsYvM{q|BvX4!xQQ^|WL6jeFFZyxZ1|mEbk9b;7DW)LdWysQCSne9CgUoCjaVwgNDHB?N8!EVXP^obM"
    "JL1I3;(S}dcQ2@pVkYrt95O~|KUcCh)umHV`M`TuKF4RFxa&Ada%+YlSkx}c9(aQ)?AZr4r1MX0OvDLCQ+I1!<LRbSGLxSZ2=4Lq"
    "b5J>!eU|fqE!?NOZJDfYLvf!yC-3u<cF#^F%E(K41H0&x-8L%#f3E&V=d*DrqrY_*;=`q9f6i37OT|b4P@j4ETl*ndF+Pcd?M@%+"
    "E5Hz~34G%0y`_dyrr~|5n?&WR0*<zam*IMov{pZfVUS?ojnEN6?mMN{P5DFLS>%qX?}VUnbXpE-%sB458tej8;fJ^YMVA}~bx3+{"
    "vRGk5i#a){V}a4zl5Nx~G$H5Zum9u1p-K~llj2PI+Snz_;DuYCqo&?z4#ox*A!@Kr=iNn&0XXIZhF)_$r*)RlFuN!ireX|mfsRlx"
    "G^N3&(B_4w1%ctg17~G%==Igm=g*iLv(IV=n_k=Dkxe67zCf8#6PP6i2dJwAX=I#e0RS#x^aN<Y2abZaBvNH%!1B;&z0$LvRH{IZ"
    "d-gg+`S~iz2)WJYcp5nP!_ts~b3_Hjl`8}0=1%P4TTm-}fu=ET&};?Tpj<zRw2dL$R8)nG6}ZKvCaxjw=`mN9D$)D9&xl2}wf*)s"
    "FHAOBL7W^UoA>@Cb~~2}mKtrnBed6F##drgPx+M-y*`^$!14kMR~2iHc^ZRk&zE!LJ{GpS{t!>$z<7;X(NH>QHH>}&I5D?<NN86^"
    "<T{WN`%-{qh(nBZMJ*hZ3(wTQINp(@B4Tx<qG9fsJP{!a92o(vlX7Rs;o&?#S;rcZwazp3Q1K}I{Ifz;SWa-`@K$WRCOlL+eNcN_"
    "_!*)=RfIOVcE-^fo=Y}F-*Ti4$F^%=O}Yn29IqG7#u0I_CABkp`ot_1C+p5V{}=&@|N0v@J1F2M4OmuvbJy0OC?Ho0zXu$<6{?s@"
    "vb}g(Pxnr6IxD5v%cR6}I#OVZvQ%h3*^hX9fTe-j^8=T20z0H~gr$CF?K0Os;C;Hj2zbnDgRGw+GuEq1NPJ5%MNV}szs12MK~R*d"
    "uryF%Uly0b1~LtCGk6>VX>9L9q<3AUkTa4uS;FBRHQG>T%We2OXl_shd>3`$_g+M3jXTuH=@@{Spfu=ShSMr+DFKLWgA?gy5c{g="
    ";l&OK;kKDpXTMG>H&L6h>1!rF6Fb(ywn_&FM~xhPYR~!7EG!PIje2A`Mx6&2I=s3Svyd_v@xeOcPXxE^AX#h_0kDkM*vb#U!H-0!"
    "rCVTD!3h^_8Ue>fBiR5>3rsO8we1&8Qu_6O*){(uVX7|nd5S?SEC9ZxbJ0acU?r9jrSD!7SVkTavX>a}VBFg_B#A9sb{&31W@3fR"
    "YdA%GSQj=(LzM+O%;Yq8b!_fH8#uaW@MsFm8kB-68a&hvACcn$|Eke^ds#Ug1p9CI>t7dJKoFrX914U<%4>IKb@Ucp_XZ8SpyZ*q"
    "-xHc;n>Gg&ZcunsYru>6#?KM)3+hV<Kpkzt1~qrL#Q73x&X(im`Qjt1?^WY^*X8F^oC{=yfnMk$`44XMa^^-Rmt@`u^6~^|E*?KQ"
    "<{jnzenkIOQHKV>_H=$pS3{*nzCmhL#bu)1vxQ_Pd6pl#62|W~ZYy(~3m!>1JX)XojnR+5MH<f-5D{=X7aEQi;k8@|pJ40raO7fB"
    "InEBntnT4R$L7xBi`{#`I>6Z{|8((oCe4LaTQXakMaDuQZ_mXV?U3NztA!mfr;NoB6W4RRr`oKYi-+`lQen^X<NdF{f!RTJG&^A_"
    "-3ZJIMdVf@jM#rb{U?$fF)^_<^OPODD+j}{SPNeq`5?F~z7~OkBX&*O%ezJ|FjIsPCw+x6Qu5Ivu7;YFW<J@4U4*N{4wK%dq>QKS"
    "&Uy=K1njBv!EPi50D^&Xl}}b~n`donw$}}Uo-*Ic9at+IFhzPcXxD4)b3f5aB~XKuB+*n*ys~Ur-kWWraEPc2S)TiNh>?dOGN3c2"
    "Jd=c?yQa!unCk8kyO!;LS2kw^R-ejW|2#TaNPIXI76INU#Xy=*@==gd6cuMtkyWGnlq%}iCCrj$V@}q$Q^g~$n1N9N{&7RbS5`}?"
    "n7oeH$PCrK0>Z$l&?0EK<h}r|8kKO}xvr=6zHwN@FFq@Qf)4ZErKR?qTboRANd;E3398;c8`U+1w|nUk@TuyW0nPvfIBr3y>HWA)"
    "QlO^PfoAqxq9olAIwM9$K+TF8>uGzSa(C8qG$092cR+Yq6HaMj4~_7Fp=n34RHPI`^u^}4{fxa&yI|UJ$GK!>FeavC5&=VJOArXb"
    "SrT{p9Tk}dg|MB37>9~C1A+eY@BC}FQ14$@8qpPgiBigXO!?O8%&D&(4bK<J6q(od+wVms1P!33d^ab8Lr?3jcFa(<kF|${<RC$z"
    "PE4*Y>O_G4dWq7k<Kcvh<n-8=j*=a<V>KrOq;4j*V)mkPwfPwrk6B(fy5zpUH3L!;QTY`OUDOU40Lllaj@?g08z?@42EaWA2-cZe"
    "ba?5w7Q3<k{O_$DhyVQVd4B$VFvf09;C1(cqdyV!Jiny=&nM3Pgvg(-23u&!bL_$ZuLyY*P|E?#F=XOk&IKF4rf<QR5>9s$j%4A}"
    "&kzRv<EQv^yDQ40QWvRl=J8^uz|G`kucB_FP$~&PksR+n2(+lbz@WT<-AgqQjSfd8eK*VLsf@u&rtSAjn9?9oJ5XfOeb{?`+;umr"
    "q=7|4ZPOb#apkofz&5XrDss4qYqR=<yxrXNq)B7_5Y*X4wrsxJjp&SoE;Lqj&QrYrg14G8g9c1=td%Fo$guTc2MQ^*$_vQte%fmr"
    "yf{aqd!AUE-CZtiVrQ1@(FMMRDmGz?%A7#M-xLGn5+D^pa`gmnyc3R-x*vArJT__t$EN#6Z@a6KpHlh21^oIG6I<01G7gZhAmsfz"
    "ISa}y`43D8LK6r(KYrXXC#+R19W_FG4@O?(@7MhJ>t9G^QS~PDESVS62^WK)kStTk@SCYU4lS*hO7+Aq8|8M_#PFbgK)qS2!xAuR"
    "heueEmPTzCgIX#XSE*?i3hCtZ-dd<}R9$>3Z%cODbqDJxlESc6E#fR%Bjpr8=kj!@PG71@@RFv%lN*K+A|n+^)JigE-UtyXL6}J-"
    "Z=y}UO8v2jXA-s85D*yg41ong7X;CWY-T;cOcXbueJgJ9AMC?fI{J4i0;9!K#6iGckncv5#8ic+$UGh!F~XjS1%j`c`&fN>5die="
    "3?iDa!mXl1zJg0us0R<5lJvAMja6q2lfBB~4iPq{Krg2-vBIeaXK%Ri=HyAD9#BHK3sXj5q7GlqTsKoryY`c9vIQ*1PD_pf)kt1p"
    "-GGs?BrLVqDJz`}fR=@%qP}BUtR)aQs)Fh&gX#mMRU+4e$~I_8u?u&ts8bld3|wgZxB4el!!H&QfDiMeayXlTcNh6(Z26+1e!iL6"
    "%PRD;7uHXap7o?G!Wk>xk-eqvo<7z<me9-f?vxL5C6EF`=YILU<e@>X%x+*nCt_Wtp5TSsobZqxjU#y$M>sO4Z$Y~iasH1DN>dV!"
    "U;c&`@d!f2^`>T{@x&<uV0(On8AF7e6MuY~r}$kXIVcuma^{#?>vyM7K79!thioH|-EoYW*^LGr@xzOXq!a+M!p~lzGk;fURTS!b"
    ";vQ`iTeCuKK?@ak6ZaajD3{!6k%GS!D|)3#flVsalEwa<I?;Iw141IARKYBF^$rPI-&zZzOS9nd^{{|D38(P<VWulU1Tuv~RjvJ+"
    "R6G_*S<E0Je1^75$md5VP4O!uOq2+EG+fyBay0OW5$1Nn&_yuzH~Tn$=MNH4EM4qq2IIgc6HCH1F-B4bw#0~1B+)F{l=~2Rj*7zI"
    "Byk>X``-bJ4w2yS59I^q0YTe?n8NNHV@=v?(RNgl1q8!01tT-F6uIY!w>_~6Td3X@^3bBXcWD$fAr|;+eoO(l6!YGt!(!IwL0U;W"
    "pbm}}MV}mmT=_ZKn{S<czBlnm2%H1RohyP%e_4oTx|~Tlb0#{c{QXe%98I)I!mp&hI?Og94<w3{<O(q$jl-qdiblhhj8Ff=6(;~#"
    ";MdNVx!DsmfAC(#RnxKlR|?Kk0$=KX{LD&mdw1`ni)&$oB{y0to(L$eRWr_<vj=SxqI2w`>0|99Q<+7bBNQ^KRv0qwt+J2@Ljs3c"
    "npj1{PN%kSdFA|OjIJ#-5*b5cslSI!J}jEk_wK58v7giUl!#e}!`4xn6mHUhzrtIJC|FNX0agNU5{RM3`efgOw)`2om~7IWnNxw|"
    "u1LBGGnG|`dxy*9;24+xRz+v@(aR1TX?0FstVE6uN`coZRilJ0IU%sONQ|v~%41##X`3`FtpkeKWqXdAP{Pz__Ro$~hhuvZH~~yD"
    "6C!PaTYNSKv%juPgui%32Ra|nj@2CY)w3&rZ8~N(eyX+c1jR4c6R{|3Wl~a;6KTKr;RIY!Rfu1@$Dszw-CYjYBd~e9;iTe?3|Y!0"
    "rSZht6&TwKCt@Jma!A^hqGd#Jgm{2BJCNuw+4>Y0yfhSB-Ans0^;d8j$ydupF2wV^L1)7v^*CXaToov9iRW<64`-qttRbxI;m;5q"
    "{O$@NA#LY#VO&Lsf;B+Uac|k)k1HrTbcE`SB_nG>HwEn$l2Qt3F@*7<P%Fp&4h%kL)Nle+v9*#O3zPWBCn`Mzc)o$GD;^Ev@)LWq"
    "EO0%y+WtvAb$42;D;h*9NBxQSW8&S6A&hW;BfAYV8S&Z!pvi}a6hz1eOx{K)JMc)TWwWzQLEwcj<4qPQP*{yp5>R>WZ`2Ryg`{kV"
    "B^U&p)~qYB1w>&RG5S}GF2bnI&w>K`{wL|M+LcIT3FMQO`cga2jD<uC^7~HJ*Mc*`sLPHZFI4#f1d2C^+r)V7$lOF4j+hbQ<r_3X"
    "9=2xoO;V;ES^M5yLB>?X`Jh=*yqy0GPz7g3*j?FH`$qB=QtZrAykGyX|K!*IXOV1vRjz$yay{pH7f5$FrM-{vPa&?b=ZZ1k)eJyQ"
    "p+=e*7z5O3_K~e7lMf4|ZeuIX_MRaginX-`WZ#wuOpraoOh)@Fg`)rPNpr&sw_g+J_jbrj>R#-@;@Bey+~fHiP?)u41z*h~P~<%j"
    "IzD_|sY2`2j^pGK1b7$9_i+7abl&qQH5#NRvA@WQ|6PY!zVt<(;P4seUSbKD3=DH{p_qKfm%S(<;KhUbzaZp<=~fuIL8T#7B1u=j"
    "wHD>rjdZpJM<3-!Z9Z5zto{TJEM`h%6scz05PpFd9|!PQ8ssA%EVruDjLO?o`~ZBKCBEK{6R0M2#Af1E?<E9SP9nx{IX4Y0!kF=A"
    "`~-tS<apA^cI~xQ;W=*Q$4T;D;}_<=bCRD1QoPh&YFZ0cqm>S*HHC|~zY9s;lX!>jR%$Co$315jVmpc|^jj|osd~1QU*ohi;^`5&"
    "94IRT=hdJ*ybb$ZI6pJG`GmW&uLPJzGgaPbF~kN8UiR=R<Xulq%8c6jDpe13+xz9W#@_=}g_s-o{(61@Rp!~+JGnZWBi?LNifJwr"
    "2fI0&kqN0;<6bJH-n@XrMaj8Ul5LybB)e8z*=nrrGmnZ|2he=NpnRbQ6?=1?cNV9FcQa4`knW>rKEuLl&o_gB;?|9AQca{%9(=Qy"
    "0=vhl15IvIvTzNqD{P`#qny3Ap;o(#CL~l%_QY_LiaC~9y$=cQOizJ*i3|vwJt(u(NE~hMMr^ndW|qF7@IDSr_{B<a2(#VH?@D$J"
    "!h~6%D97m3|7Ar<B11{#+FB%e<FjIv@FEG8R4_0miy78J2uq{JSW%ieXAdqSgVY3KpXFs<Fn0MxWzOGP$hpXJ;Mgg*H1{uECL@$H"
    "661Hth3hh~`I06XLlZE0Z7c0>klwg(4Y<}a_a1AvUP9-@8cY!c0HlDZ1SOIqaX1Aq?R*K3XP6aBowq$DhKh$id3fdElvgto7ijz="
    "McO?c%;RYfF&~dmW#($i;VCZ%%f@L_888*rA2`{IuIRUhOz0Ni(@va4#l~WAQK^r#J=5p#o;?HK^oV`XP7M+{P*oC-a2C#~t@#p@"
    "wqRN(I|;0EB3xnuaRW+)y@6HUwR19gGx3u?_i=H~oxXlj9edEUzHVEqs5!ZbHeYkvC|nqvd}&Ed-6^!T-&|<s8#F>lHA$k<2Sqhb"
    "Z9a(6nACUoD^6EGYCOHU9NWl<dB_h|3HT%O<C4FDAG0`mzw&5pvHjAt6Xy4nq<X{6B8clV)|OwG9i{7T__S>vV#q@+j6B`-y>m1g"
    "ceoGloM<d<113VJn_AStV8&b}Nr=Vr{5B~+al{|%e8nvO`B$cX)x@!`6MID9Qn!^**<%+|Zzox0KS%Z6NNtCIrJziq>8t>&*BkdX"
    "V5r{;8><IaZf$qWkKmT6yYiwqrN%dgQq-bCJImy<tYw=nY#1oB#X+D!6wG>)uo@WF6c<)$r!d2_;|GXyK<wK~vPk42IVUi%3Mj}C"
    "J&=N#c`|H~t2<~!`}P5v!WDZ;QAn`TQa|*fk098jh9sx~{AOc`w(Xi;1XoOtc^(Bgex9&BYj@?85>h)Bq?!yob9SWX{ACXy;eicZ"
    "UcP9PU@XOU1-^7rA#F1y?lgZN<S}n7q-4cq<M>tgL~a}z)7Kfq`W9+*r!WV`>(_tqvF3gFy<5ZWJI9mvUd8&oaU}JPeCPS_`<sy!"
    "c)LhQ#juy686=n&&4$M)dd+Nat0)r0ooY^4hu=H}MNT#^p{3R{h8l?wq71Pl!(vxcbZ{FUV3XfuExPS$fsNt=J>dkGJ40J$Y6m0@"
    "ho6mO>5~n;2^lJnNo@bL^?yA1M8H>*FqCWX(TYnS-ld@`O*-LVoeWzXqwk!y!p;cWJxpCd8QPhd>r~qT=k=ntdJ3RcRm(uEAiX0x"
    "V}g3jYM%xhD*sJroH7V$<bkv?_M4vOg#{rHEQE=bvn3Lr0cMnZEp@I400$SFTD&Et7&#UMpfZK62$&3s98X=u3FL;ET7i5TPwQ+Z"
    "64%4zhzGk%(^=5bcO)s7kD!F@#%@CdqBy7bWS3ygq(Z}PT##^2>gSkKt6C%eschPM_W7kd0Wz#iOq(WHL{?LHcV?{ySdiwK0(=Sp"
    "Z8)B+P(ww^52AeGg%tW!P)Hl$CE{^(x>d&+P#5LwlatO1@r6Nk`}I#Muek+Rb*AOjvBq7q?9s;;wQg3rl5QzGX<f2%$4=*efjn!Q"
    "f!3($+bns+B<6y~4|kq>btb3IBK9*?tTvAv9zszAm>_H|1X#r<dT&sI<;L7`5a2^aB!=Re<i!4zk<}vxlANE$X<|GQtV&4$Uizjl"
    "BdJQY<+Q1pYbzQoPu)p26mxe<G-^l#F4+y>iw}X2%Qjh!+Nx;E!RS7?EK6Gf`op+};qTU#cq0`n<Q7uZVk4|m5XEDF;x1H^yuu4-"
    "l*}=Wxoj+Zy=n*(Iv84&IqcYs#Qzz>zD5+1Da*HR-6V#RB<&yMsA%3RS?$0675DHQ5F&+<sdl-2@Ggj-XznEqFKB*1lJDC$C8dC^"
    "zs$Vw2#OqIR7>H>OPf{YzNuc6nWL|x&mrmqwHF4vqVi$Cx}lkr9vt*i$XkCPZdP|bsk0CqoZ@gD-QHjhW$nnjYv7Fh{&eh6h@wDK"
    "Dn&}djmFotE(@jPoS2t6Qm3;^(|$(fjnxs&Cl#2d;wtSPs+40qV`6*RBX{mqX5_Xzz!Z~Z%&k<8I=$dCjO+AliBAXy$aXL-qxY?M"
    "iKZ$wO_$FQt4jVJ7izxfLZ@+(AV@Dk*3j}3I1He_aU411)YL)~XHJBLfIW!SQpAyhS?Wa`6KYvg)S%XIW2vq30w?dC-Al|-Q7RO_"
    "WO1*lV-bT6UIh#)v~nFuUmTL>NYkL^jS`&*U|Z|rReeR<$8>Q~l8aNm3EnG}LfCcvP2)(i_DNRZ-E&~j$F@(zwms*^PqM|RwOTIW"
    "Lb~2ao+X<?In;O8rJ?6&`b4cF#p7WU^G@0-vv+Y)VVoI>{TdBm8uh%@9(>(XcbxMRrL;SybarxuOIOHdO`s9q_XSJIUgMn9Hri7H"
    "mfc1Tax$S4Ky08dO%yFY%O{b!1Cqw~=L&JTnM6Ud!nInKDcth+8&WPu5Gewe*_rb2;tmqoV?$ZoK;1P4Xwulg+ka^xxGU16*+7}0"
    "5WY}!iHaWCJ$aIRAdc&j27XfU=-UT_gFJ=xFVooMM7bk6#JP7f_f6Emo=h(<q{#@<VN2z+M*`X`pJSSIU|p(Avv99Y*i?+b>^p(~"
    "G9OF$-7_@gBelU>f784Ww-%(lQ<Kxa@srA6uovSOWTJK|Z><*zbMA+&lg?gDyVz@jsi?9^eCxDQ2^50aRF=8d6YX)&1|@YpsL)BG"
    "O0ixV7Br@KA)A#P&0_4Mq+;rj=J>rfsL@;l4@7{xuq5c()h^i?HN?GQzePX-n#xMUpDQaY_7K0wyr%dQbRqF5q)hNsg|K_Jx9_iN"
    "P^OiJ9()SYcDH7nIFMyp=TrmocEi#)Jd^cutC1*MLILzDe@!~RW^fgta~He?4jkIX3}HB@%X6H^i-ZE&3Tk0TQCGMmns$shzY&^~"
    "Sn()>AgrKdoJgvlPg$4E4LqB6P#c4oe$qkmNSk>zmVi{LZ+mEWj5&TvWPAmSGn`KfJ8%ikvSx>e4n4d61{5y|pI}b+YjcYp$E%(Z"
    "XQ)%`_|7Bb>XrpdXzj4VOZF7ACr7Ue8nO<UnxE~m<jDNMB-HThQCwV$J&%xZIKziiI!iY34|d;`5|9x$g1X${6fo;rgu5=N;SOIk"
    "Wt+aG@;w)WDL<86Sp1<{6a`ouPc9|$j{up3QDQIq1g)m(p9+6K-zOhHwheAqFOcv{3)$2x4&TB=)OG?kd*<zpiiJ)t1XBkg@hfpO"
    "CPHX8Z|CeC<d2vF0tv>ft=YiC1%ZF+uCrIL`nA<M{#?~Py?6Jrn|0I>IsQ++-ek*hWJ?kR9Ro=-_jp;K2m(qHP7q*VFf-WKbk?R{"
    "RCX@%WS?48*Uo>eRYa~TK=a62WIhjfGZKU9)jP;=ZmHpluY{=1Ay@+SmJO9bG|eZUjgy`Y{RZyN2`{)@W;aF$XYvgR3sODPnYj|A"
    ";#>9$#A75zl6W-I^1EO}+lr;h(J4#s*xo$19G?=@HVbKy0$?uPTN4sS%O9;)>ZHe}z7&6C)TE+?x-w*55AtHcvY?hnYh&Y)=p}TQ"
    "XqX{jrw+*!NHkc{U~H9QS(7ac8(l-YS=o6$ljJhGNv-D;IG+~nyx>nJg%glwoGQN)`S*U!W!L#;T%Kv#%Eqb8p~DlOi<7dTsn`-x"
    "k8}meSPjRct73%gE4m<Bp$QdNd~Y7xcpxXqt9)Yg;UrOVGXt{DBpi1S!$$v|AV~kzKimyI=%6%x>ve0B$pez`RoU3c=ObeAX-Fog"
    "b97sHlZ%`Wa1{5CUT5}L&IA39K!YqFHb>)>1T<oP*w+~srY>xiI*w&pVpRknHL#lQJ*PAEvQxTNNbAnvu54815Ct$&4mYgeC79yA"
    "BO!8p+c82zseY)NGWzcFY;zL*vX|yRI;f9!pqgGVAArH3kCJP{FR@lmX<S}1N+AG51oOVsFu{<g#bcfZ!m*1^MVxGKR)e3!=>L?W"
    "8Y8Nf;Th+G|BP#c`>lyoG5ZJ%CjHx}$S$&x=7Ypof=GaSLz?^&GD1EO%t6L0r#!)XcW<6qiz1V?G<{9-UJ`q83mKyYfy`Ll;~42B"
    "4A9yKP>0PZ7)Yof9=ud2I5m?p0HYWZr3+z1c&D^~bY}Y~|1n6YOa#^DGYFwIwa;>i#y6a8>^1JTmTMGA!FfQfOjegcr;k2qs9e!^"
    "rN%N)Vef2c$?Hl_{^DBr=W%Cb4g3<uwtSNeYA2CLLN%yC$j`;1)65s6hzSTI^)+k~Y$Hg!afuspmvhr~?42VWLHHWNq_TlvVdEFh"
    "u_rxk?>ZpKf;Obi?m=OYG7@-@m>=1@)T00O@3e7&4uf7NhMZ&<Xv^V6(K0eO)#!KfCZ*a+4m$~T6Bp#!wOGE@6-__9X-#=4AZ%+y"
    "3Kf_kp^-kQC@mJ@nwVuX#W7voL5!Dn%impMOFdJ^^1}in4){R4w@q&U^0^8g2a;-LcD9s#jOwgK+lZ2e(?)?H`z)=Vhis7<hn1ms"
    "PQAi)VNzNLMca7e_(VH&nD3|EiwP*72Xsa)?J)Qw3|pDX<wynmitE(E3xEK^nKgDS-b<Ro<#aR2YdTfS;KNr#a+;Pi8B_ssN)4zH"
    "&m@RB;|dU=LO4NYJ;fz~_@KLK@*S$;4;Jp4xV-3c)W@SYwNShe2gCuyWb^FQuz8WWYSZ3A8}e0Pv58GOA3K5@c)NVkkTvQMn3^>-"
    "2nwcU(Q{NaAFWyFrHmZ|?XU`5Wa12PmspBCUF@K0><?s0)S<2*QGR5(!Wo|lHFZy;*A}`KY?d=w>4K)vXFxFGW$ePpC%sUI=hIFZ"
    "rfpZbkWBzF4KUu5YyyBTHw^kUJ-MHHlNN%0&s#ji?h-Z}B<qZ6yf335n%7#ssrnYKR{U!#F^hps2DA|K5OqQu)69>QTJpKI*cJqv"
    "zvGjxrXn|z2&VKpGoCcFZvUK#G8r7{s7x6r2|SVg4DwkJWaEa$LCyVx<&6$0=D(Pd*1akF4HEDxges1s9VUP#WR*SUla<MXU@j1@"
    "^Bd2)NyA9Y2)_OE+POCyX(4ZGc4mTCYWtUBcS8ME!8-s~Po|`}B-Uif4Uy&|hM{d`C>dw^8@c_10XVw=91@U|qo=HI35J!jU)fT%"
    "@e($jfleXX3qME8raq}t8{7tovV^)5kI23KLPzCNj?~p?B=BAt6{f!L9id4aB09LZVJjyq{s=Kwm)x;Fw!LmDKbye^*CQwQ*fM8i"
    "N+T)FcHA14#;_@j?btW1%A8IQ+^t|6EE;SH<x;h=jigLl5Hir2IgyTEO72~xzFgh`al;G10(f%2^$Q^ZsE$xeJszShwNCeFq7+J{"
    "np)^mnKOa_s%D|09A#Ab;2=?0Q7Z)=&$utxaWrZuT9!GlISfy!Je)v$7bK<ms^>}oaoxcFwIvA9j>M5!B<j}QXDiKsGgOCDAzWmD"
    "7V%?$qU;fTY0r-gLKe_>^p60bv3v|13;tV_Tv|C5GRZ(rgcB4srn;@1-jtnV>VbXYkWv_0Y7%;3#7tZtDzT!dk&o~4=V{O#&Ko1D"
    "qW^QKcE^&k85I=2GBpW#+>Tf9x<|t}0jrh-+cIC(LBj>*ErE9pqZ7+_D(acrp<sQC3YM4Y+;>|ELr$&86IoFm>xm7mBZq(5qx7jt"
    "gJ!+};gcML3d?l{2m=OJx$Cxa95^_*1+<r$B>C$r&rELa{xAD?E^YP{i>vuo2{1+6WrK$2yA*(_YUAF+e)RWSND;%(mNHY5+PZ&J"
    "Z3C>5FNa9u<?Dh<Gg2VM3yj?S)kyPVzb==&Cje7MuQCR)WCtf3zjJNXk~Ve2*F>>vHpb=Yl3@al0Xa>yFFdZCbwyy1oXsl8ud?OL"
    "pMf-#4|-RHSz1GnsUq=RI{eAGXYc;P(DNj~Bk~trqomG6!Gy|f5FkFctD_BDxC1>y7+4Wt90Wo_DKh#X4Ia_Ee@qE?GR7fvEZjqJ"
    "7#a5->bm$}{69!w*NsnkFp=JmRsVnsSjh=tFoHvbJ=-v5WcBbaNnJq)(KuG2z?Lv&;zJqz>)(*LBk%3dJY4mFLsGH<!eO^FISne5"
    "AvR&~Hn`x<eKQ^TJj|+c3u{V60?<^}GMzAO5^(C0aNHGqH(bnOCj<%kH@2Q_Nip!=iRQJh*rdMc<GMt#V4S#QBP-|Ph))CxD%bF|"
    "@R6Q<6HGn@4-9HBs7#>Of{Bn0LimyeyD*-|?`(`|j3;BjjB^shgmhsU>Y>`PuZw;$-P%Hj7CXIHbVHn!2>N#>*ju!<fYww#aqQ`L"
    "qz>VD4iD-*2%nBg{=2_$l76VfA$?x0`Jm*AoNjnxSQD7aZCJrJ80lAuE^#x)A(T+6Ie-}KtP?Bd)N7Hf?FBTpE2JGSj?UI>cDM4-"
    "Qk_4l5B=PEo;U(Q3+twQOi)^4v4R7!Z9zy|?)7M!V6&XX6<bP+z=tKJ-&VmjlpCWTh8v-myze!A#lw}8A~FSYpvqK?BPH&Wp!h-!"
    "4@+7#0ilBeS~OSng@H|Dv{4-(xR+{|*N`vneS&B91YCgGNP-@pz+{q25VShnfeqgWPxt+&F^k!kUlMEb$qx^815^M}Hv6;8(aa(P"
    "LnvL?+7J#aEy<-RZYmUf9)vfob}ipl-<gm?2r8*n?|ze!Zu8lf011yi%%F4VKAR3<=i9IUul@Cx+wI13l__2UW>*shPM6c>RBef+"
    "t+(yOMBEgAwYw>NQW^ng6_(-l^S1g6=_#!1^Jpr?sa#w~gR$-AazoKCB^!wp8B>g?pq@x-Hnk;4ggP2DG{v<dK1ByE?_3a-!OoiH"
    "6kv>}qGU&idVSq{+17>~Y(KYj9sUCc={}|Bkdc&Qg%h8RVv-P;W&XMxmkCPq$Ss5Yjv6agcYtS1<{li5G)3G5c;pn3G9(53+(b=9"
    "?&pG+h7ExpU?fOKn2e6>{mPgJ_HnBxlFqnI5NdJI1Y1hKVsP_H0`jX3MtwN-As?H-`f4K>zsx;Q$PwXzOdxtsLds%Tl8rdQc8Z<K"
    "GT>IS11c>5%Cf7&l3qD{7^pekYB_f{9?Js;B}3nqxQ_&wG5qqG5~*d|`#eqPm?e(?x8`YIfbhn~+DGy>>n(HPq#O%jUM3uR0>lDF"
    "V3g!bPt@=^Hy`XNq@lq5js7jwgn&DM*h=(J$TbWkvES(YO;oWS48@<QMUB4;hUxhhI8Fq#dh_byAl#{#NJpjF;F*8>2}nQ1=}&ly"
    "CYwoR`GFA;Hl?70-Ad|zYN|a4R2R&JIMSf}$<ham64Di;>4QJs@>(w?Y&)1n`UEODbT)+Ec<TfWU?_adQFVg@@1ly*-b~R14jMON"
    "w~<wzm<oUs{l5b60o?{3sGpLs+z8*sS$|vzoRSkJ#g%%Ni>`a3U(rZ7A9^`+t=pKxY8@e1MYUFs5;`RQi9B6UMch~&(RK;x3c%hb"
    "?E@|BA-IS*Qegdc`5iVr)4=>bM!DB?H)eqfd^Ead%tsp+2ATfks-1aS4$|s23p}43kJr98z$>Vt$B>a<O1d9obKcdZQIh@GIIcyz"
    "HPcVl_TU`VKM!dSq$fGrxtPCg)#f5_KoLgCy5GMT=Cn7u9p@wI`bFDZXr0Hh{Q`rr>kx<GVP?#(H7+6`px)W(l$;g$udVx={)T`Z"
    "hG7c|@=sx6135OxhWV|@r^ea)Hb)+3upbFH2vRFe1#{?LNYwQQo+8;W^kCy&8oz`HB|<mL*Dnhv?~b@ha=JlQ==$Mtm2l?+*KFkM"
    "8*)D+O&xAv7+`?G&Sz`ADpTN;xYo`l1UM|ne^f@!{PK2vLg{qLM$b#21}tJUPUO$Sf=vQQ@-0aUzv*aUNA=3xOH-k<h2ZxQ8mVK{"
    "laQbRRI;eNCtEBVqDHb8zS)hMgIMQYR6bb+mjDk?0@REj7Sn>`0t;&RsGF$$RR?WfN+1OJ+#vI8-Yy-xLbr&-AZdw&@UkUGQ$lzs"
    "v;}a?VE!54<C)=2ftZqq1(p{k_r@mlLGbQ)&X|`4BXq}}i!RqCLDz2y06YVkNX~aP=#uJ&k_V~v)4qKbo0DZg@Y|&gcSN+oMPQVg"
    "d>;{BZbf(jl~YE(1LW8kSgF_u1SucaxKa131%_b<ERn^yAejtwIG5g&Z3l)5x)Q-3gU5j^dkDn9<C>`d4+T&2J<!$+Y(zsJNa*$|"
    "R~csFfB@AvZ&n}>=lM3J{9Kgx8m=j!#kO5Uh1<KcC@?)E6YLR1Ogim+R@cD{`if{;#`57{52fFQ*q~BoleNi{p8IaJ+>HiVM8(j="
    "73#Jumq3>g{t+~rK^Q+lH?&WKT3-@OcPUf@W>4GD8686|G)y0^hg;jrFtSMu7lR`ucwQX=uvWT-1pqz6lq`#sWCgSf)hZN1iy_3s"
    "n7Opsuek&<!IJH!$xh?V*&%OG`Pywk_E{f~l6U&ZpbZ7?L0<<GRU@^I^m!U?0odjLU6do5=}H1%h;2F}&=T{4w9>T>%8qO__<Np5"
    "!|RzAPT&^s6g2d9;GdF{zDMBz7YKk1{gEAdQfF|)8BPy;jo;CsFou=s|8X+b&5{79dO&Ona*acG+!6{i=p)>$xq#RhVV{Hfk#!NY"
    "E~h$N0Z+M?b$40Q`_ax6-vSP7Gx#Ptw70diw85AZb%E@OAg`LjeH?8K|9?;sfM_aSI;Hzce!YLPy~#*PJkV##Gf~n0EJT_4sfLT1"
    "mSB3VtAXQnw@U2$lmc5}L~D#q(E~T-w_pDO9h}{ps!D)aF368nc<!Keu+p2(R$-<cE6iA)sxV#n&hh`jaN!A?f-6hCj20S$mCS$W"
    "sFSv)pGBA=86GJVNz%dSOW(|Cf=AkX@$cJz>xI2A|Bq<Nd_$iP&xX7W{X;r}%GIe>Nawp%z$t`%Z_Y>XZ*b1t2FoP%$=qCVs{4%&"
    "^L1j_BCb_d2K`;O1Qi)v<JFPYQFFe+ikc06X^{DSK=xqEY~}*N2xHjslThdYTSSLz8VCBT-2M6s79Rdh_?z<o^*{W2+5P&TSAYEw"
    "KiK{H-%v&S*4519lBz8E5>C;g&keoEu{vl?THKK0M1w9)>5Md=T?oqc(7ZWys1SA}Ld^~qKnav)q!&{y3$nVD8<cS8*oZ9T%$z~v"
    "7j#j_Cg@dZLc$jfQ9RCyl~yLSucI#Q#G`M3e5tU@q|yVA!lf>!7yl-!2902<S~{{3;8YmLK7clUG-b>wap44i+`eX~bdd2EB}zUk"
    "Lo|v|V_K!|bA0xs$>Jdgg!*etz3Z5y29vm6uNMbN&{%B)!KdOQr;fhLMlO-Ttn1shtOz~)6t*{m@GbcxJ$nA>pan=8gQHYQ*_M*>"
    "5E5O%Tz#Nf&Jz7_El)L%_>>tvZM4eajN0jqlSlMDkr%*<!<86a5bw(<jZYzI2^D|Ewfz`W;*#Ig(2zZqfOMly{~i>TNf?3wb>pvp"
    ";zNjToFQJ1J%s^sxtKCto!IejlBOJO<F%u@!p1}QTJ<`h?v0(FK0P9j>&Es(M;F?3cHO1aWcqQ1rf=1AGHe4306SomaW`RS+tWTZ"
    "Yy4|~gcAX?Gz1xX^d^xBUjXJ3voaG6YjnX3k<D`*m;Ni5DEVTb@64Od|G-BHHw~ipA>jjI#C8Mr>PSD!N723#ONQR*ePz!i_-PPh"
    "SrT1^&Kbcqcwt!s1vfr320t01V?`rZ$CmG)t(uX(=T|d|SHG6|cu)&DDk}@0I|6e{v#Qmq3NxI>R3P^AKu80%u?nBGbn?)cTcJ)S"
    "7_=f5QjhrPbH!KxXUXvw4LE~H<I5zaNGp?ne@J7%jsKMIvQYKpR@+dy`1PN-P5vaiZvo84{P6_DLr2e!W5=G6(D;)6E@qh=kbLyf"
    "RFX?PCzu9xEXGl(^s`S<8xYJp;iaQKl<Dv4R(6M8n3_@3x~k`~?JGHR9zPpA#8;bscf9a-0Qd9n{Z*$NPt}|k_23_^=)zcKGN3Se"
    "=03hd$*kz%d3U4o#45p<U#_$~MiZ62RCt#Ud@rL$jH1dPA~W@;#As`9_sq9^3|bMANe&{bK9;|L%86>btgf^AX=SW_`iG!Z(wmpH"
    "2P*5)hl?EUF5;DKv^A)Z52?mdW0>ZGc08F1oJcHkj#G)oyoJO?agbNSVm-H}64r?qbirZgGqh4f6VMhkI)c|)K|AE#5xOHYHvpVG"
    "h<&5<)X-S6flUnka7@sz{qTsk9UO^|Odc@yg$8x{R@VI}2Q>|DH3l;-g-;S8(=c){aWo|_>pDEfo^+kh@^a-@a6W1r#EJw6I?xkg"
    "egPIjQmehJxuti5n?KnsiTNmDAMfE1B4QJjT-}5=V18-jTR#vh0!|ztjaUjC_Noug8nHFyRevrsat^iH_ZWX9h)t~x@Afx-2>CE%"
    "mQ6yqLBa*@V^e?`!lWIw(O$CjSS|&t3ZJKRm)?M(doCuw&B{(Pk(68tKCH5XLh#0zl(Ikr4Ux$|Mlxb9;0UW2h6Sn1g_OWcLwXP8"
    "jt~UrGXO)$i)lll>4w6)BV1+QBj@nT6VR7r<$bZ^OMH_#&LiyZ>5YTSLT?3c1;_VMrT>8xs=bI*93N4sF;Yh<VSz{T#yKzbjg+`e"
    "0}YFtK|};INqr$TU!?jDCgZBjL-8-w5~Lv-)d`iNM21}3w)bz2@OwN2;$B7eCGO`u$+v3^s-~s6a2#b;P_mE^3>G6=g;)BXvgsgT"
    "j{va~AjJ)Lgpb6{1$3?l7VxjXl#3EACgWmm|3b%(i94|O@unzDNkka-CF&aJDYpKQ2<K4}h;05-5BN*KD<gOW5zasBewND*>}!7g"
    "uP$^%!7qUM%Kiko@S!P9+Z+Gj-;zIx_Ei`yPGmnGkhKcbN_|i%yA@;XylP_BQcuuF0KfLfT|kdD(mgE10RvhE2ME1Y@^i~%L({0B"
    "*jsDO8}mJpGtm+qU9H0xePikX+zq0-Mt`Gk!bAr(Ido~reGjA$oG4A*^gw?1O}!)EnNWhxPzHNMSr=Mlv310lccPZzcu!uSvw8e<"
    "yH^9f9|Czb416ltnIlL-q*;|d(gL0LoEK$07lo#BYCH$#*hpE1tTp!=E2K>v+2=*8v*u^`Gv*OY+9bG>J%T3b99$^XORgBA0~pgk"
    "4*)A11?sSK<_AlD_<E4i&xwXy=h)BFWMN><gt}l$59>*%vt~o<P(qkCkN>yMya^&UhR=qRdmIknFa=*^(t@Rhf>=LMn||C-;O2^k"
    "nE<sA7_J(okm|}|7*}sG<kJgqdsuF4|H4?x5y3^jNwQJ_DggS%$B!eZtd7p~m4D`V1U`~?q<5qD0+qy`0K+|z;*|WxFs;8Qwvexs"
    "eh@*FrJmK70@l;uWWGnO8AHf3c79;gd8hg^4*?`sExBf>*I1o(WR=U3rD*-ux5aSuuPsOb-V>NKA+7NjtOb%BaSW_vjFAe4J@RJ`"
    "C-qr6rjf5r>&LzLAAss1?YusXQ)FIyV3`8ih!xxn;<8$uE36j!z+|?RVON!b6Rd-{s&E#(C^4da3CAOVhVBXyV#Ky+g1!Wlr3j|5"
    "1TYJdx=qz^ru>dYhzIPK>*o`)(8S=TlH*tk&6k$piaQOYVYO_vduT7q)sKg`{RbZ|sD{f5KnJHKWRz<*;|+l6_7T>fq%-mp_67h>"
    "XES;VmX1iAP6+Pb{tQfLD4(Owu{on-sR*1mNk1)(bJ3#&cL|*@qG7Noun#`@4k-kM!k@|*R*U1*xxh~k8A%t&-UQMFr#6gW&E*GT"
    "v*spcGVBrX=7MD}*u_Zcf%pd&fV;b5owXlItCiF%?7I*K0ePWR^=^MwxY_f&R#ROLx?2j_PAI=V7DS8#GzE^RLZCa$)2`y!+nL<*"
    "0ss3-jU3V-HM@r#6&o(C$=3R%cX1F9!_LHp`A%(bVtjY|yDI*g-d@lkyYt=UN~K={J_CI92fi;06AM%jik$DeFRB$-)cy!O)3t~*"
    "Mf|WoR&Xy=$wgL;{P%*A2w*q_&kJM^zEiHWxG#N0_|5TALRGSO%<a9WxkKSAWnbN+TZECH&!Nf+AM#d?6u>4xmW5d>%P_&%^O2$)"
    "3{tU)EB%NVa@D(V8?QY!uuaD&T0C&jJve`y&3+xWRDQgm*M^kBW=OyckMdd&>{i_ZK^G^hZ{#5`K0|E5FTV-it<QQ#%tVL(3>#P~"
    "i6I+zqv=u)oT~*#F4A2(!<*+lvT8;UU;bmCzVN70%meNg?a#WTaW7?Cx?s)@bY^FbuEMFFOxPy4vOiOaSPzaby_SBmj^NQ0ylm)e"
    "`7YFe3&!-6n2RMUb>gua_8f4s$%$s8PdT~gKp7O#4`eWwr}#vWdT7fE(NsZalYBJrc4Dtphulhf&XKR&%<2>M(}a%ei-Bc7Vk!#w"
    "K#5iblJ}M?#$O|e<=4`+7T=8=LHG8qRN{4llRJifFoqEFj_yy8J%HHpo7DCz>{9lhXat2P3wUrdNRgnUKS`i-x5}f>oOp!3<k@{-"
    ";sNKI(lDm@(S#R`z9>qreh7C#ebNj?-8_QrYx&qo=zUpPCdDuYVr5Bipdf-i@53bphgY5Sc}ThZb1}Ih*NP8}Xo;-zg~s*#Ou5p_"
    "BT6f}L7u`&joMzcjl9{?Ix6hQgAH$LDhG1*Y<r<Q0iujhC?_A{)#CVqK%i$J>&AkOO*x8`WYx4$XDBxZElq2&Kx#hBi*wiu1*uYC"
    "ujXuSp*y5rOg~7_<_y)FJX*?>0X)@2tEdBh;Z-y=v>|T^&VkE321{Z@EG8?#=1qO_3wH`u%%>DnTIMgD9(Iz@K`#*4(|5|C`Ny{-"
    "Ie_M=Z5#Oz*v*)qQE3U_KBUO#oOYVe_hAN1U_IH!n0iHe=@drU`%ayQ2t;Z_MJA<&y&-f*wVeHjV<_QMy;9lLJeqWxWGehlGJN_$"
    "V%-~=d#XR1OkK;{|E-(F$T7-JMD@v)#+_qO|D92uQ|F>lYlMC2_p5U>JIJYc$4Ydj2dBCZ6IZQIxj`SvDP&<v$9&1gzYnIo3)R~<"
    "Sb~(KVENq{2sj%xHTS8GzqzVp?T@L8zoo9$OhK&KjyNRRp_5vEjr@gjXY$FT7_2y(8fI)k*5%Yg&#N|&2fG>?drI$bqL-j5FGQMb"
    "m}FTZsZcw;(K!vGoJ?iaew5=222~hECqdUJOr*!CD2SN`Em$;aou@DfVK|p4%SCUE6};r53e#of0MvvLS|z=526&W%hD)Hdp<N-_"
    "lbpe~W<>Dif}xvb0E>X=pV=e=4OUOnZJ-B3--?tqS%0N5#<~AYz{+#;%VYHShv>s0gbW6aVK^0($L9cOCBD;y=g~wr<8`3#B&J;>"
    "L9|{jUc#^cz+c%$!Y)RaQ5U!`qtB!gJ*MO+W%e2b4swqjP2&i@f6<1CRcb>)(AL@Pr?qBS66|VP%73tPj4Vor@13@)7#Iz%B+QNm"
    "3I@I}(PXvh_+3r}y@vm6s~@atIP`%pWj#(XFx{JzF+H3TB<^n-&75seWMpWx2hH7TGRtw~*-(wks&;{=k$SK><m%Z?Lly|YS<6;}"
    "4+VNi80gfjD|`+DJY%eCdWMJDQgzJ&3iS4ma4G=8uv=(~V)r!egx3ZA0?zPw@So4--gkJbGtx+L$mf~ZVUN~*APlwB6Y<VJugdlz"
    ";^}Z@(cAmr#@T}Zmhb!)<T7YX`UvojIoSz{v%q1u&%&$MKznZ671=6mw=>~kodZ<AqhrQ(K*@mS6?&||P=b{UmZ@mItQGe1iJ^_S"
    "+@ubZ`rjx{=uG~DK4P#@$ZCp=_}3xl8vl+7r}@2dw_+Whz5Ls?UPruKI?cETvW2B+AGK1i^czNJ*Wb+pq)&-T6B7mGS1SCeXmXnu"
    "q}Ez!KbO|^>SC5R@;w)HmO)d*bS(!79^r|>F>w7Q!g0kzVI!^y)!Z1onINTsW3`rcG(Om`WOdfyAW!w0fw=~58L(y}kF7@Ig?wwm"
    "tVkN=H=Z>bD9;ps0Bo*#us2>!jdJ!eDB+GAjL@_&=Md963B-(GF_L2c5D%kil@paS(i6$C45g~qn~x8@8B`&9&?XM0(jqW92P~m="
    ")wURvzHy{25Up&>gpq+J(kK}LznB^dkNT8tiG%vI7J7gh3%ExEjNrH?j(g~3hV52{Od}_ItOrtdR(h#H<UlepW{EO#wv3?IVdp!g"
    "aF>9A6+;KW9;A<AqNqQDNWZ~J@#=k{mq1Ktkz|m6L={@1d$<>48>;r*$$KwhzbhOr!vf4jr-TdT79uaee=wbdTpLeCHjmqlaBo*P"
    "ewDM+#)i1z6^g5P3>iez8^1p?_lX3`U<(&{D)ln2ClnVTeaMV+qs$c3NMXqh2h+MA;uIec-UoZkgau;AcBKINw-14v2wWz!h8m<)"
    ";h{JuEr3kir0jw{9>x<G?VDd|2l5~$zW!?bFMRv;9}r$jVK)gz&hAtuV6s$V+9Y(^Buh$A1^^IFLD!ianUu2+fP`p<V@w&g$c16_"
    "e>NT%#h(3z>@dvVkZ>UK$y<%Qo>aDhBM}Mmbs;Awb+iXGnor5!?5*!Ab!l89jCA;){@uJ0HW9f$_5XoI^m8Tt;Og`RBk@mTytM>K"
    "CXs;Rr$WLS>eC~w7P-jJ=C3WL7CP<u#&5)z6Js@tGSmXtMMA?2393F2ff%96oh<4!C4y{hp%)BXR?Qv2?smTA>;YgeJ*?H<k`h`K"
    "Unf8vvSdF~(0B4x+XwsDf~KA1ZQ0aU%^{eCCPuHQd$W(NnpqI9Q>1NEG4(k9*H{KL_-Tcs_V_`R{DFc%(_(rqnq|Q#Je&%99Uw3b"
    "Cw}1rm?}rJWS?|YoY*f?@u?Krao)?iQImh=Pbal(gNd{mwz3zZzA3Z!gZd$lYpG@mQBLwoCvgOwFOD7AGPKBwnFITWLJBvta_%`="
    "r_u0@OA(6;3mJCH&*L~`0v2KXj;57$kcLAyziG85{f=n>zd+&Ee42q_iokCo&yTA#L3+}tBm}+U<@frEWPfcQ33|%guC`4-m{QLJ"
    "lVQN?u)umkB=2-38*Jk2^JV}@VFR03z6{%CC7n7j4g;sdajwHz!=rH(v#>qoUO3J*DO0!?qCx7ojs}h$291#(PRw-E(#6!jWlhg%"
    "`rnK$e3|NVsU@aD%7c^ywUpno)&MorbydGzk|{FEU;OMtX=}!c`YOzraAOY`UQ)7fFD08kVZW7SNimY4Fzd)b4?!=s*V*hZg;#(<"
    "lHX|}RiJ877KQW#W4S0`=8p%TYW%<xLR<DjodVe84k1+iSq2Wq9oO&grk0QGEU|Yn3&o8P$pCYBAHNQ~I=xT-O$}T*_o3%2H`}_o"
    "u<v{C`QkB1VGfFg1;@%gh1?B3p8?5OaybI<hIlkePTn6<x2Pk-RZ8Z6X6DExD)%NdDB0R1zPs5<Ip8e@8Y{q8^1bwz02R{Y6+_wN"
    "1=++8O}7tv+S1k<h$5Qi+S$n0CsgPirEkE7D=}--k^1Bo_BWe<B;3`D^&02|Mfz_evE7PpQvN=1hgh+KrE74OHNp|X9rK1V7M<aq"
    "2_jzFBnBI<;V=qf2%Kig76kS=4(VCcQ(w-fAC?8B4LUG5TNg4%I92P-w))#=*-7nWcjnptO?1;b9B->x15emdr|Vs-krba3&%H<B"
    "zE*@4&OG)m&sOI=Lhx9^Ir=c?1{|p3gD)^JPhfPDp4bpa4bV2DVG)g%Me#Z1yHwZfXToqe5tT+qM&WH6dP<)LBx)W>Ju|WNtWa-C"
    "X>f1!r^Kh}b@?@NMcXwqYME*J4ULB3R=@z-CggI|zT;NS@5tiwAq35mq%NPjiw5x-Dyr}+XP%6JC?pa@flN#eT$SK)66lc_poB!r"
    "ZYhoGlYu_hPvs(D5L9X!uJWFMQR;~oZzcXiMydI!K?t3&m~dhrDTC5XuwN}6%Rp7N+7ZrVNH=A_6ioH!Fo*A&$K8@#)Zv#1*BDlZ"
    "lSPy1E9oKXX<l^t1GyM;04!jPNe4<u@o>!1b|cL{n;&JE9o)n>0>ko2s=mcM^_3k=4AXezCI`8>N#}r;F5mzS)Cs}vb&9Xq*^HY|"
    "<N#vIK}1Kx>mC<Il#|Z|KFE4QXM%27Kp5!cFMw>y)n%uynQ%_lX-JMZN;#|~^o^3FZlReDXFR|wi#2syxWOgifB`97)CKZ<#j1GK"
    "nS(lf;TaUgyaXrG454l0oXZyhA*SJqu2M^VEDZvw*P#wvne0#HY4$H>eoTDjK3f5wZg;rqfA>p??iI9L^EogR(LfT9%fG(rI%{~L"
    "4oEE_G;_kjF%AYv$+chfZzQ5wbEH7iqY15%-fAbmL$3X7-9Rb1cBZ2dXm+B_wV|OCCC~)k$_!#GFfpZg+ORw|d8WHpYaaI!$EsQ<"
    "2S+%MUXtR2ctqr&^9_p;yJB&m>GW)2PdxhBBU;K8^G4W#2EV|sp&!gm1T6?XHFZ9T!#!?DErL>m%v-59=_pV|eQM^5kMhsiy!NO="
    "ad1H=CkSy64J8`~W}}mPxQb!ZMk^e{BuDW3j{(o|FMf5o-S^tBQ5ieG;?Dlyo&DhtNP~6o$CAyD9aX&euMH!5hR73U-!Me2dgKWt"
    ";1GS8)u!79XZunfg#`Et={ZS!lloy=M{Ix-$&>_f5qrzO{t9EIya%Dsu)YYfoSRKdsM&7KCwv(6u%y}6OTCdM(t^$SrFkK~TiwH4"
    "STz0R9>ESiw7#}zf?Qd01P0OAPpG;r7xcN|hm;Ns%Zv^s+SZebo=%2d>Ix-CiN}XY?A@<XX1|^6c%n|(KFGI-BOl$%jJMZ8TyHUQ"
    "DZAmS^3)7^_y^ojj9_CN*Gn*O2hY+{yCb$N(NPg`cpntXtc5Az7`03>8`;mYQk41|5O;4lQkGNQ7}t)aZkW{Mt8u}N_A0pm|HZ6P"
    "a6?7tMtZ0l%hSA33;1xixrvMz0DPITN|f&TRi`4&uRI^nP=VB_B^h(^LMPUAK}w0#)3#-rT6Ttg@9&0dmv~zcvE6gzJC)ZSp5?f>"
    "zQ2@eh)NC@MqK^JrXBp#0dC@`z@Sl~Vv|2z%lf+5+MkCLHS+wqi>V--!rz-t685GreihVW!Bc7o%%UO4eja4QN<~`b+7L9YOqO*j"
    "XG99V5au!%YKYZL<)XJ;K!qb2ffrgxao>pqB$rz%q%6BWgN$e-m!a0jzuaXU***2br7V^xHbwU_1b6B!-3a*_zZgqcSJ|ZFKx?HW"
    "*D_w+8_nTNnhi%Jla8Kph5j8M-0EYfT*R6Z;p2SzsE#|KAA9OkZ3RWCVTiNnF7D!k3=|l|qI1U<6GS)lwekv-ZgRUAK>NMClrs4%"
    "WiJ$+!M5NN?xJwI^hOB>$tWte?Zdv7RuSTb|5uFFD}Q`)sM_|3I(0ly)y?k|n_MXq@P_uyQQmQ(*m`kIV*6g$ZjPcq*)cj(S{!~a"
    "Dk@P?;4C?VTptq6E2Mhi8PVDT!kM_Y;+?Wp4f+5ABkEAPoBA^zS*e7@5um_5xRfX8_>iZ-0ty}6gJ81ljN!&u(H1>7H1`CQx`Bs*"
    "gl>Goj(*I|JRE(ruL$k<Xee4Yln*!KFJ8^!Za`vA2ch7LbHX{&b3lZ0W8vfStEQff@oR%+pMv;oA3EVE-h9-fNBB;|W%xOb==s7A"
    "=P~*fLDn&(X8k%X27?yC@*<&l07{mNNgGlD0gqN_oO76*Byn=m*~#h8#KoVf=d%wO{=RQcQ&XI-do7zuzVH5FA;O%5c=LxMT3IZ&"
    "+ZAc$(-9V*4~NB-X$N9<JTt?GuEJs%TFMp9gg7BEYMYtT8Ux%tNaq>T-S0)YTe7Pj;vf#rytBQ>^NZoTqn9#X5A>QB@cJQ84;16u"
    "PEIMNc;raTP(IF_2|!>>k*7qA2cRzGX=xroWmO3fY6OPF#4J9fzuG}MGI;i`4PRe?`lVB1ZZI_?Q|PpZGE_qZ!L12iD)+KcqR0Hq"
    "aQNyBkZV`X^Z)}Y3a!(O+-+jVZggw~q@z#vN<H>MT?o_!c#TB~GeN#$B8Q#_6~atJ$sCxAT2d(ff@a$6mGAsSB-75|qz@cYzAm~p"
    "lNr+b60<ZExL?ptf^KMUVo)$FMuKQy{8X2BAV%-e<s>SW^@Bp>+3y*hp(dxA^E^LRiw-IYj{8T`HNs=yghJcrESTVe;ULf#5%Pji"
    "G@#_bgTr&2%j;aKalQnh3m|!0JHh;>=G+(os_L~|A(rXNK~Ap&^s1{8iyS!}KwQ+2r!XItWc=3K;st>pJgQ@fq2C@|-@AOLa`}?^"
    "WJsS*%eD~0k^Pi9vPOc81r#)>*T-(1r%H!5Dg5=qEZBrpW3ngJW)s2Yi$e5SNEGeN`ZPQ*70GM~`CYf-8isOb<Ie-?5@ceP&l~(Y"
    "@tMS+sAHzvGF(G{;nS(FIx0*iThBopc`BZ(D^-6f{NRtD%WUzClor6j7)x~q+;-7K*)mS7HO#oh&O!vag$0i<p$?K-GXB+@M+C~O"
    "pjP(2l$OHzn58<apIY!~@pwBze_y!^sI;b##AorYb*~7P1RX;INYCgd{y77HNCE1KCToTx%sZdny*2Fk`PE1$>&^0Qza(`2y!3=f"
    "(Y3eU_CuH$w;PyTE9kLVD>bm1&w}u22o>#J%N*_1*vkryPGp9Fj!&u}SxfOvSr1%D?DEpn8@a2gE~v~J?ZrVN`2?!>l-5e$%61?;"
    "(x|R#0S#IU{@jDc;?ffim442CgWB}1yf1ZA8p#B6Xy`_uh<cE8*|(g+<Rp9LSNG8f<=50a#R?IfkK&jl{84}4o!hw|dcS3T>NUy$"
    "qIg`FmY{V1j8MP(SA`Gq`|)0WO6qfH&PYX2DE|64_8Q%AgX?LtNVktU>_pCfM-3lfylzjgi)|?KA|{~?sH)sZR_nk#`(3FbTjgj5"
    "qIp9@5Tt;RW;u*oH6Il`ZM2|(&|Mqc$#Mc+?>n=jP>OYtkPKLEi~p2r>hFuXHcog3e01N6CW%AiLMHv>h%F(l#}@~+3rv`iR0M_!"
    "7nWxcI#;~H+d|#g6W3Ke7+tL}B>27|xWR9kKgIJ;w5^o`Wn)nN>%JH~Vd+0iz7!wuD0feO@^U<42QxM@j%HzGo(Fr$!de7#tXlm7"
    "AtG`2>ObuJko-VzqS}4;SNa{D43kFhyYQ%(Bm&CGdU-Og9~y=L&X_*5P2p|YrBb#_g6Sp*Z)mV*6qZAgusm04#4YenCpJPpl#g_h"
    "Y|XFs6BpCa%_s#QCgT%yI8xcONhn(b1pg>~mNrVVb)g6#ICdaX+>q;5RC?xfYT3BuSseOf<bV1+;E2ry0F6&MsHmJA%N@O+d<^$B"
    "wKaRx5W)b@FZvhYv$ZLakow;$lLPs9Hz!SZG&#W%82w4_vjrzn;eKxW*~eVM8V{^nK`#I>3Ek<(l`}G8MZT+1SFjg{+mnwkj!IM*"
    "K%0@WP>*DY_Il?({NMjrxZ;>*zpze1<s%Gx!*&;@QmVbLy$##^6@a8PCR<B242xRf(TKtfsI<MYmh_#4-9qvME)ULl5~M`G%Asx<"
    "Sw0n=KhEzyV*eP`c!lr+cpVr7roaB;dtR;3gOw*e(REfN(mm^=nEw#9jVUC)T6oyef`%5AyWka^q6%=PR)*^J5+a-C{^^bUXylI&"
    "-J3&E*ZOnf23<gA6SRa}7$}5>h1Vpi#tUn%OSrbsA+qY#WVz6BEI|XsHkM9qQe66t{Q#7f6Q!*NWP0}-#}TLuQ+AsyP_GYJ-qnUJ"
    "!El@Qc7^8Xrb~-tu~Y9Q`+NYr3pmg~5qH32Ah+}DU*DY1_J93%Zcv}p&1ZBHzWw@3+0d>jr36Ufl$7Q0{ULrqZv#l2_d(Uw5m}Og"
    "3t(C*weYm`%%-TmL!Wr)fw_c0C`S~04^a_Cr-%?6-z1gUON_rURwRg;=h<EQQ3N&+xXx7PKxn4=2RaXvXtiXyj~XwOhM9@-wa~|b"
    "42b_#=(v<h_op!KCnJ&50M24to2m)>k_`jP8AdCf;VGDPaN_0<2^v#L`mQ#_8_p*PUL?mk=((ii^9XlA3b;h9B+8Do&L0nCU+yc2"
    "BOC`d%N+HKBMS65uJOQs+&@MO3+Uf-MykF54BntFi(>~l+bkh2;@LR6Mq3E41A_)ig0QOXyCnTnQt*`?)g*b1=1*yIeInuc^%q2u"
    ";y|<{ismX&E+2tD(0^}`X6(fwIJf;rSy9?l^g98}eL^66fpJT~SOp`CDXMRqXCiQeTTm@2aLnNWZcD`TBHC?*-Rw578|rSnjD+#u"
    "L4q6&AVJ1A>~RLPUy|2}7FKwOK23XTh;#m<_K(_s?H}lXKY9WH#%gFzJUjLepRD-97?GW<R*b-2@HzhQAeI1zKT{Ijyk2`zTkO<z"
    "Cl13aa{?rOU0Y9fQ&-7@&tt%mRj4L_{HbXy4`rh}wa|Lgq7knz9ZgQNzag|fs6`Jt2D?9%5o}~^W+V5S0`A~+K3D*A9C8?wsIrq@"
    "`kkqq+_-i60iuMURu4U-QSr7uQHD#*>41sg>lgzG5tfzsSs$={Cb>ka2>Gvn6UJ25OK71n`S|sJ5!$)X!T!d~t12Htz!2|A#YDd}"
    "i3b3=?Ax2aV&D<0#41s@st))CQX0{Jg;k=<ZnSTpp?4Gk@TagrB#4eKHC}dA1=>*hMlj&VZufH?{m+y-yWx-i{~C#QF&OWVic&Dg"
    "UvCLoe;!O}y0Q}|OwJhoIoBoOn9*pHTtS*QQg8;VqB#)@$ze(-vp<`92umhT0h;CcTRHp1+%F_tzp##=<uYW0bDIbou6&`cz*@4A"
    "Br|V+<bl=)dRuGtkOaSSo|%;x+>|5(2!_6!!Fc5sG>gjm*=3w}zLvWLl|DADgW%kk$>7LW%gmRV9P=*s9A$H&On(OHPobYm-OC_H"
    "gtYk?|B^`527?ozr8#&hOpTthA_PT;0o$&)`qFEuY`hIqq+4Qw3FFR81%mugvK^Tj49<XYZmVan{vP^XkL0N;8xxz2b*e75mbh`!"
    "F&f372;h4|{~YX&{}?%=N1kWd9!g!KAzUbXN<jLZYN;By0RYH@6|*A#L82>*Aj&zxxC6Cx-~ltaF1Y!{m6FcVMW=?XAe(!6hoWlr"
    "*}*&pM+NDayraV{u?aqVga*<S`jg*oKPs4~nv<_RFgd@m<OmF+Ad4y*=0`A}i?A6)T7tMq+`bz$xi>-32QWys$_yd2n#pyW8P3L0"
    "Nmg+q4YI=g2kooqASD`=`KL)IFqd4A$$t;n!j+zPHBX^h<X|aC|Kh7OtPD-ZE=)!@ZZxbbWybj?HsHo_a$F_rPJ9~dWE#wdvPGPe"
    "P>ro@hVV)7i@~fK9LJ#xGMtS8RaCMgupE$H3ac>*jOYs(R$L;;6`#c5QTL1(C+VE~jO{eDu-|20%zsdEvwognfQlXOSKgmEZAit="
    "F3YM7L|myUiI9+aGmYV*vo@09lK?Kk!J#?gLMR!5Y;Pp+bka}(Z^<;S!mi?wGZ2Y#4G>k%2GE!ZYIjNqgAtv7CHb$v>_4JqpijIS"
    "AGEsL*BEEB?my>#GHk4C*=fORp$yQOr`c8J%&!9baHvP!;HiJ?Y!#4gz}S=iL~4Psubv%X#jL2R<RF4kAL`Xtf3H83CVe~!0cWS}"
    "3^SZFvfJ%etHojC-Bc=2W?Viz1kO!+j|B}`50&&vY#g>Tt8j)zQdVx8(}T7k`1){Ly>(iq;OcNB)oi3(d$`thENx5+MpezMMiV6-"
    "dgUdwksr*kKI5tY=0n!XAEBTa%%nFht8y(1$==td_v_%aJy=r?zit~KoJ22Q#xPaIJ-#=Xg!(uuPX`#RHuGri#3*hr;n!K$j#OR%"
    "A4ts)aN>btPT>Y{hlv`Rk>DSokM!vtI8&>cQWJrI!dy(fNt~}x4F%%*3<`u>u<5d<_B99p9<fxG*T_}+j}7!81f;}bpTQt}BnZm="
    "bUTpdhfxBjp{b=%IYhCLYdG*mB7xCRZImlFrp0IL4hjh-i4tmk-usLhh#bDS07{e~bW~E=PO#Qxiz`XsN92Pb+E<hCA9m0zfqbj;"
    "T%ov-ahRbz6b2ADRjXs_d!|9Mh~adrO&2?s($A85A6s*0+5#mc4?MYUVbh$c{?D+_3B;;UjZD0<WJ&@#WSdh0!Ym{bv_&A2e*djA"
    "pN$P?^Lz&Afhx(ogx$7ZZK{~AOhKsm42>XjRrBvldwv&mSTf;N1<E?jCeIL{5@d+@C-H4jjI8M=h5$J7`3A=|)Yj7HL(x9DyT43$"
    "Fn{~?uOo7#Z@vTtK4#~OW-fI)ztT4bT$WVUB;#hlSp`x{OGBLKX46>}%XcB^-9TkoZo8dz62JjU)<i%6<t<z0PRX-7HVi+uuUHya"
    "Y;u0_$(aIC#uo%V2n^TNA;hOj><c8p2TZ9kV!_XuQYecm_((3<ZNy*F>)fEkxN*AJ0>(~}jY^OrX)R%0X&E2KpmT4$G?3Lb!U$ds"
    "7GohCi?|e5OfiHEmSDqVV{USp13or-=q8dq#pX7Da`L=4L<g;=OrR*(y3fc)Vodvx1Prd1jzE{7Rm?uw1V$P*kTYrjf}WdG?8)!s"
    "y7?NtB-%QdJQ#D#%)nEPMs%zI>VSmS*Q_=ak`2#=2f@2LssE`Kn9yF1bQHFGKJ=L<%#kHk?%2v_hXYD+K_3#i3-q{4ITZ2y2D`eD"
    "RZ%gpfT1sfdPlTX&#IxPyuI;ve1_nQ0{#NXi^bi?U>|rEECBOIG1O%ce-|>7y+dH{m4z}*>Px>Qk4`n+T-~+}OjfA=712xxolnk6"
    "p_HC==!)fLVbGh>xsERO9o6?s6$dBN$_Wa#6cZ?^h}+*dWTwbm1=OCqOLLv#<ILEV$@mKL9yrl}{`q%VEhugQ|C50pt5SsiRiymG"
    "2Sr5Z^uk6<MZQ+6SR3?eE$7J>%VId8;$_|?EY9;?6d5pGFEZ>!nE|+%R@bZ#L;w5iKe<67_X=HWpD}a**`Xl=x>ssiWkc!z;&Zv<"
    "Gb=j+SB!Omw0y#tI-P0a%Tejf>rFp^`6Bx`ZgL*45L<jB8Nuf%h#v>>)P|t9>|hi%8!uZ4iM9?nQAi`L6QG9?w<}39I)wb=nEj&<"
    "o;`G3>OvAsQM}F#R%1;Bgu$^+&hq3Kn`a(fKG1UP%1W(STB{L*Z_x=>_pE#KPw51+=73Hp@i+iaO>8mS*qD%2Nj@XdMng=hYXN4I"
    "jU!SSKtZz3gz?}U<g2EI)Ft}HHG29RphVh`7wC9?^g8_SNT1R4o<we&jIN0X4d3mYxk;O>1uC%NI;DM#pbk04-h>}q!gk0i&Wph#"
    "6G;r!K6+C=+j<ePS2t6;@n*muD}Lue2Ah*>9{}<X*o5eqI5WUgJMm`^Vc1nSTE?402$1L<2K8v9D1J*?w?7js<l@@iltWm4BSH;R"
    "qNXDYZpNzx2OYbc=wX<=zBuxrw6uL+^RVh9Q8=ycz0%bRZlf77aAu%^eczVGlBCZ=CUt!J<}juVL{2(>GTKm>P!M6>K}olNV03IU"
    "y#$!cfyYM;tje6$pOada*0_Nn7VVoTn={!U9Bc+8Yr`FiR*P6FFtz3s9NN~DPd7peb&|-*lKO&=FR$Wdz4~>=Sz8Yvq%=6;qRYAQ"
    "W7JZ>J7;&t40ujvSXro2lcKK-*~5$jB(|64(-~=Q#V~R@4DZIvY~2UK4!OTxLvs|6a<EoWKl$r?p<E-@pL7&_x&1m}pt@TJs<o*("
    "GAEGj3<Nj*y<F#eKkU{DuE3eDfoCVd2meFx3Y=X)*&}dBU`0&@Q}e0KmVURkRoLq=uc3Vu2ii-w<W9&1Qzc9S=*CehM_|0%(}bNK"
    "N?rU_1HMamfqIFUBDXA1rAWGdDl&|kk<Lc!cxxKql)Gc=-}J}{DR-{FMOdYPaTkX05P%t@LcpT3ml~_tuYX>gx#kkv?Id8GOP}~O"
    "OKnZs;GJ9<I8nx8<1<cd`i*{O!cwIb7(u1C)K`OYawT=hWK~3!E1MxSVOl=MUitp3Wg8%U`#PkifCcssnN5XJ?}H8wXnNHpaV|+A"
    "xO<^bgxOtw@<%TEhZV`Bb?9CNm~r0R-2~)Lp|W0dQ+~*&Z0N=@2rTgAA4frM{k>s%(RFAvF?rxjib0j=mWqr|!xvH>RxZ<_6@(22"
    "_iOZJ{+yxx?k{O#nx6$r?|}DodTDp#A|maRxd+f~C+e8;4ej)X_H2*p(li!<=woQg3*OB`h9d|=?3#ZPMW7I$pmtATa8rb$a5UN<"
    "HQj#H;vAg>DS@wGO|hClVhu_x$7T?#382Ik`Km-__bVHHqiU35lv+TNG3V$m$&E1%aybh^i(ioL@!M^npd^ee2kB4DlAb5tx5Cq`"
    "Z9>cOO$FWPPAFgwA}|+n(oyNyFX<(ASaFbt86??oO;uV}$hw6{7Ezua4;_{!dMJAcWEKO1Aw+B!P=Jz`MOfvy+F7{Jqk>*#4Sg_y"
    "QDb2Q{d%GI^UBOB@qGX*wn2oLQJ(ll+KXi4jm~M@%TqZ?dAYVGA}%pkszJH?gaUG14N$Fg$Z&N*Aed<R!LVGq+PmeUe$O2golV^z"
    "Q}KH^mv+zR(hlbmM=Lmg_z{NI#;}&Bg?};<&!(IvV%F;y$&wN8Vjjc-fuxDa0w1P89v4-;Cqv-(r<@P)J|W9Gkh#9Q-H&?r-Jd_7"
    "Pk+HgkH-@loCqJEnpQUEoJPa1$fqmj7{ZC-<Tb`IEd+<I4E!{i^!GvYumLclNvIeAWBhgEZ1k7?%Cnn~?<E?T62V4uDJKqwr0iS8"
    "RzQr7clABj_r&ozNF=M3#*rs01zq|05b7X1&`V;2a`p%oQe8&KH3thtE&r1~V=~;HuMXgi;mG2@Viu}Qn>#fMsM3glQB$fy;FDwb"
    "9=i$YsAVz9mn<e=Lifru7&o!H@s|B6Ru*!&`<I_cUMty8l2SMXISdnxLDKu?qGyK9QIhDl)F;%n!-hXKc#Gl2b3h_L0#UKrKnI`~"
    "wmM7fd$qf2O@Q)CXFh!x@fJ~=KsW7g6yxkdiV6MT?<M~eiMz#!LrdZcmc!&rFN{Ao$b;fZw0J)%6=6nIOxl_L&DmQ1hui&2z5553"
    "p(A^L^;y(f!(RPCS)uUtMWa6?b{)k4&cMs+1qVu|3ERJzoLg5@X~QQZIPV#lrzcVC7Y)jfkp5j%T2HzWL<Ihnpka8K@_N_(5e;Fd"
    "#4$V!_K3yvMGrR|Bk|;T8j_i=Z3$k?LiKGO#L1y#7~B1Bv4D%v&=lT%+HHPi`G@m;No1dbP5L6bE?_25v`}Qj07BPi+fXk@i^U(v"
    "AIW}|i09Af-w#3JobkTlD9>L<LFI+to}~Y^2|vtX$+%wQl001)(z|)$Ce0UXuTuM=(;Y&Cmr){rdU$bXL}}=a_l)1_STJ^K$4sBM"
    "1HnE;Ll6cquZ3qs;C8d)Gq|gRk3=|II7;SOj-4Nhmmemyr=c^uleRox7&q2yS@(9rj^U=jA%*aczv1%}W6T85&G&%{yhGmtZ-{`^"
    "j^TBvI>F9HmmAXao$TTA(GBSA`<1cTv0;@O(D7+8Qu6y~Tk?e|VR8_bDz4IZw3wjM!663lE(G03>jDXkfE`4!3(kSOYZe?Fn!=Ox"
    "Cy~4T`m6T8N(T-4WJ9nMe2`ss8y4}e0BwN7we-X*Lmr+1Ib)Z_30wZc8-8;XP6t=C{q0cY@?q?=z+^YnSeiyD1v}hri^Lp%q=Nri"
    "$3C3^7X2Xu^up<4{-_x2kd<QD*_)y);_oMVIL`mu_~k^01I=p9vA039|Idp%_4B)5Nlryd31tL=shH@<R8H%I$M+wQXW6|DP$j3C"
    "6!CkdmewS!^-#+O6WYpc1C0Rm+j$CGC}iBUX|PK+W<}BhFR|3-`e{)Ywn#$>jS6zwJsnLilwp{VkiYVlncY=R5<aSdOLLDJO->N*"
    "eE6OSfU^%nBl6@Qhp!&>gJ>8Gp;P#>>=aWC0X1@I*1P?>k)qA8a2NN^LdM}Meu^ntHyYjb7%M|taB<-b>eSUSL*<@3n#CX4Ib4=U"
    ")%{j)C$Ct<uiBkQgh@iFkE+R7VzkbEewOMA;-%gZGaG-Zy{Z+`ZRKorB}F9>Vb%Z@&TEE5Hc`WE;f>&3p+%8wni|$KU(gW+qE79z"
    "pF!#!=v9;w<XpnxN5#3>R3h5@2f$78oyzz*rNv90a%%>z?3)+_occO%rP@@;QLx^=I^$7p&MyDtAYMGO$ddMKL;6I`dQWTz^@!{+"
    "XGVr!!~K58tC2jEp4mmP^+DN?;8ZwNwB-+5)TJmIwUrzZy*=EM6?}K>H^PRhMk;w^Y|l&zIb*g{UaXZ|Oiya46o752>FKn}XQy+R"
    "O`6uenQOPz^0#`0SijvWwh=*9hiNf?WIHCQhf>R(br`qms;J)@>9+Z+D8qxn+j}}eXJRhdGuxxQ9~pQLo2-c$lrrY@l9;)*Kudbz"
    "BCt_jB(~0c@+|QwSq$@m0=D_ac@xnO{oR?7gm9|bGNYrOV>uxZxBT~2^Wr-tQ+-UwOZxQRdnu9hAD&H20G3St0BjE7TIkB&yp35@"
    "*|EAcI5unJ=xSUrQaWqsvwq&8e$G&qO0$MV&&Y0cF`nq!f)2}1zoX{CI1Yl(_YM8YC&t2zDrMVAsqzmt>pF<yTK;)_D{&;epz=er"
    "mOf2+SZ`K&tiYsOaC9!@+6YL2#HJkGtEGC%j*o)|Q!cYef2dCeESNc#(~AXSLKTYfFZWFa;_#P_>$v+Gh2)H}A48)PL*pT+{DlrH"
    "fIL>fjxvP@G8CKfjj=9*Js|-!x>=Yaa74`EFP36~nItj)iaZkt2|ct%Ct0tsJ&*n#IrjjJ44XsSTz<#}<v#UGr-bS!c}xWR*HqAJ"
    "_|&pqZBD3fcbB>0Hp?(i3-Jo&%Qo@Ee<En{NhUuWW!E1QYv*Hl3a%O~(8MTH%%Nn{cmM2}<^)-{HQ6xu3R=4w%g7f9>l_>V9}|=8"
    "7e2o?v>7YZMhtn_CjUS{z9%pKyAWUfmO1vwNnZSOM<w-rzT*Xarw9`IO;3pz9q#+9&n8`GZE&BaGD~~a;SogMwt+`}4e&i4q#kKC"
    "Oqdq($bD5YjPVQFN$Mr>I8{lVY?1}MM+U77OvmRcPO+^1+YtvF1ABFewcV|q&ash#aH-ayKf2W?$R4gj3j{HK#@od!D&WBqI!MUJ"
    "5DfoNabt;xrMXlPJGEwy+>*N%hI~@mE@3!95`uqv{qFUFA4YB`frkC3Xzmd{Tny%Bnm3Qg<Mhh|>jBr~U&IT$Y_XC~zDCRY?q3)%"
    "|KV4&ziM`jd=UK37)~a+v!#jd(qyfyu!z@l5x;blDG&QUu%5QxOkM(#9bfkcjBethd*vu%T7Pwmb<bv6+V%1#8O*tkND9ieO~fGc"
    "R>P_oljxj>uXx%fcPSA*S5<dR>eYdi{oY-*@_KW{Lv!D^AbS%cq&~O}y_=)5dqj}@!c%W1fX1pF|0p(7si*!LBk0{{$6Wi^JG*tg"
    "?rgn+qfis%c7K3{`?rhwmG))3!$1L^myZ5S|3DBJY&~F^sq2jutoMwztzF~zrJ~sh->o$K2t(9(!EB|jwfmu4AOCYI^}(OF`s!~R"
    "q>LZ531t$2t;IBX-I$3M2V9e$UbmE_XUX{%^DctYlQpwab+9dd*e5|fj%Ve+jKKucQK&&b*FXrAFD!AM+`*WvK=#i+JD<I4iLmi7"
    "@)0xSwLHTYv>Kk>gIT=ec_4s*VTFiQBXNwKm$iVk_Aya4`>t*@==)(JVjvq7SPe|Wr{0z;W9Zy*WHlJQ<{%x=La`<UWi~#5fdW8t"
    "+yCar{19v#{>nbry+2Tvp8O|2#goMPN!BudU5r55%R8a65$?)iksaMCB)B`2o6d}SX?#p!Edrv@gtmxZ$S)A08tn{C;fOomReqjg"
    "w>C4)rDos|4#x*CC18+L0x>tuyLDWIR%-+~Xk`%kGOYaqR3+-_%W(lqn<>~urSFQ7h{{<6kQ@T1M``LGI&}A;UQRY;gj%udw#2Av"
    "o&KQV7&e#MD(K9KR5QdkXdq~XwSLfW5;)s6e1)%K&0K8{c;0#b7BhRa{HpkD^BYH-m{%kkIjf6Syv;40w|PNS!yBLdF+w#Dx%n)Z"
    "kD)C@B-I6M8*uu-NobtNiYXBpLOMW9o!W%d;AR3W`xj~AC+0{?N{tC{3$=<4N@C^r#Xv&<2=9&hVN%!fxCL^(z#rIA%a)*7-Camc"
    "EmU%oe3V5O+>r?jF#!S^*nlS?9u`;(bB7^br1{vHQ#>FVCudp&fOHgwzA=7?#5b7a`*(bC{{^Yg8rz|#`eO86!4BWMh)_;Bf$YlP"
    "cd)i^z~7oiZfF(S$khcb9WrWayu%*vR8lDtcz(0}SvK7h`Y)568H`|k(9AkGB>CHff-*sWT?13xgTc&EZ&l`?9a<waAZ7a*2N57#"
    "{-ZFDu4M$;x69pJo*!x!1;ak|E)c{{uAL%)njj-QsRtb~Wo<;aGjlbfA$SIcac1n_zVh!6M|?f2g+fOuIwcs-%T$X4i$2VGkfw_N"
    "1Fs^#l_CN?NS(J1P|8OM$Mj4FO*ZXO`#O7vF2st0{PrhU$f)_K;kYMJTVwbMk{0GMNp2DZ(Lp|JM0&~tu~8Ogm^Xi7`J*jL#Uy72"
    "WbAzbM)ecK15zcB`1{!F2DvULFxM_=uUq$WQ>0-QJNHW%_ymKu=p!YKcOq#;(ZRvb_JiOi=%$xGVoPsw6!uAc3i&IY1V=Db;G1aE"
    "gG|}8dFY|9LQO^((>W-FIcgS4fD%$spqU7M2g?ZSlQB>Lm^)j*X}EylP(q+tkkO$yjoB;0d@PWMIUDiI5?yIPt!}n;0~^d=%;2aJ"
    "#jxUNR^%Tk;|4H&cS_$BG+3e(8dxCONhSqAuVLWmYLvbw1R^0L%HZ%snLNDqpYl!<l^u;9f9?{h1yBPsVN;+tkxgd-K%_+jI?0DU"
    "Up9bke}^|yC;=rCoRLgWHJR#+RLKi^#l_XxYrKNk0m$Fbznk1pIY1|21~B2#sLS+TwjB5hKL>F!xnTj6E;27MEVUD$qy*8Dw>~T)"
    "e_Os<yfuTcD}i+uyjT%Ydr36Wn~xz?y!JyF6sj~JURo3!kt;V$(Ye*w%V&VJp&sakE8&z;B15q$+Swao@eqbx&ka)Ru24XoEdx!2"
    "lUz=&4J!+}IG0au4x2F+vpHHQK6(tulo9|7fYbdCpYKo1Dnq-Qv(LH@^E#@4Le&5OYZ>y<K8J3PCxS9|D=34ggjbT)z8Dr5c1#Yy"
    "pso8T{s>ve7IG72nvslZW_vVhll(%E!A4Y;IJQKjx}ZhwPwU}vr62<Eq@9KY7kTl4+nrEt6TfaRrl)+5kBE36BphMg^(`K|QCrZh"
    "?ShXrh~IyWH29z-a*gd^u6Y1a`+xoqK%kUrQWnicZ?(>p7eMTz(kMvD?6v_LO5r4N>3Kkdf&+|dFS8LW@Ts9EG$5X5nK=y{=)g1v"
    ";Qqd11F`|)PLOdzyhy_lzBL8Mn@=*b?2z&I<~#cm$Zu?z^*)ChXpL~`JIECp8&6s@lc_Ml<65WtqsI*&r;=TzJA33~V%+~F*}Er9"
    "o<R9HKut=OFTJ7w8LMmRhr$2}&XfCoRcZ2}E(z#?wol9~B&^Y3?G_Y20W$#{i)RJ>9YW_+LpU{01*-IKB>naOMBBA;(!-}Z+FkC9"
    "%t)Z0P^*6_Z@wII*^lzWz~10<9D=(DF{XoB0{4KtgSdd05&78mVw{j)9_)H`o{2R<yL0>}hz^GQd{Kr%f<#K0$QrXXI!j%XC<R|c"
    "X{mWQ^G>mBN;XkN_BQ5YTbefd$YJh!m$aIq*c0cZIjy1`3HVv#4<Jz?dMx<6KY_+ts4@!Vk?TMO60E$M?qOK?6jcEhO*QbI!u#$H"
    "dZI5gkKLw=vX8p^8})IDZ`TH}(5OCkpv3@UXjvf3w4*eDtbjpUR~0IDP+3h+(1F8nnVGEq16|w+tMP|3nGJCC{q6GCgY?F}YRl#>"
    "d|7pSr&RLXs{8*#asBX7-XAT;yZf{MJ`{+5U<A`l3EDs3dCRXR61CU#5W2IVjvOaQSzg%vc$phCgE2++QR$Vf(sG<NIo|i@vr#Kv"
    "{gQu_ga34NHdKTkD6@<4_s}z21$kiZV6iZ`w?NwXZ>7m&G#8934$}aIsRO*xjva-2JG_=*=m%>mAAEI$XYb=3*(m<_C$;B?z!tRD"
    "GHrQ*U)g&CROyVCNO1hZTRVVOuzv^H?!Y%L9%RA4VcC<&c}_Bp(Auw~cdRL$=}-@>T2g+36|S`CcrIf*_G<OOR~IGML?zfaSV)4x"
    "O#x~RCS-IFX^sQau&A;&pvy#=fRaW!!)+x6mvdVOqC4c)_fSr?K>)h|X7nzNKk+G_IHh`Q_*#rhz<kZ=hhXXlfjDjy>jnPgxaK$i"
    "L*$DxP|hO789|1$r<6*C*IvG(=3GyO*Yp!6hQYgydf!w{YOF7gC4dW<Pfe*Ty0yHkler^Dkf!}V^0@YS7*W;Y{TH&^%gL=I@0fOk"
    "t7w6f#O4&8J&m5rRBfZ6zCk&N6oN7mp_Up6?>>B=X6S2XfHotst(+V;8QoI2>F5AbZ$cbEa_@XuSc0fFEUF=JFKj#bL^SJ6$bBP*"
    "K?xT5k>>+H6v{)Og<#!M=ToLv45TjF>iMVh$uKJd*KngZgq=o^g;l94N;3gBI=~UOA>;A^ji!`Urw>!$w!EW9|IMFZX1t0tsGmgB"
    "_iyzR#xJDrBeuJUofdy+zEf3FWS!lkr12ZH?ICe61~a%Z5KgNt+cXK@Y)PcCl4}aGX@ZQVf>56ctyPxXt(4P0DQU3-(+I%t$D=jh"
    "vX$@a^BlVC!mpV%8bo6$7@0grcfVI<!A|j)QWZ*&A%99uwWsjbz%G*pZwA@ux~BV28>JF7h6GgVJZ*hASGw|E%vd_d7@(RO5J&tC"
    "P_0SvaQ#Cj=H$#r&NG$>g$PR8qVt+jn(s+hqa-EZ^-wD0Ruhjt$>h}%nD;$m(__QrM=Br^zZh|yiO~5IHt2WfQXk35N6M**ShJiI"
    "Q>_c)wPPecQA9TIUGv_bX84anl9<SdZ_xG~-O~;!uH{*MbI7x^Y;J59a9nQExepSxdrBk(rM-O+Q5T=;3gUS>s5-bNTLs@FDDfao"
    "nc3bNAk*aN;8{U%IY{v)TZi;u`Nzrl8_=28@Pl&IwqBQU%imG=f<6y%ivt>MYAd$ei&=Q=nI-@n2P#dAVP7A9S&bxqN8*F7bPwbz"
    "t)6_&vk6D0uX(qYh=|OP2Dtr3pT7r@!bmk*zUm7+nt)NEGDoEa$-c+aYB#BlpnJC0J&=ceL7^%gp)fKdLnrVNjp@(U@q|St4mOS$"
    "D0ZDpbwX;1?5-EoHrr%j5@l&%lSJTf0kOq}r-^(?VyB{~U5?@=4q@c*;uF6v=BVH+bE1&@c{EpFX0sBtzf*o!7<(*UlPkeadn8-w"
    "gDAJMXiRN;UKxtD=|&o;u~FnBIMN_xy{77y6h;{>eD+lCjxalr<^_q@07y_4gF{`MH{-Q@SFeMTAbd+bO23DQ#1rNo@_qB?gPr%T"
    "t9$YA6BWlW<IYz@o~AB!!{VbZ8~2g??03KGHY|CW6v^w`^n7Gs$sOynV;9DAY`BwCZVrj?(43$hefE(9KA+_%l^`Y~>IFd|iB()?"
    "_R$1U;X+vmNCnOxPl(22vQ;-QZHn^Zz8=PYbup+k-MQB$L9ZcBGkGqwPPYMDb{i`At$F6rF7~UvyBkFd&|JRrMU|#;PYsd&@u1_>"
    "dpTiE!HEw$BA{|nVZ3N~wrs$<+n$My^8Zfd2BHV!Di6H9!<_0wm#|;8=oh)BMb`=c3Af*lyG&M?_HNUjdVUXag&%nF?K9+d44wZ<"
    "giK0{B<s!yt~fDPnTaX_u!Zbu=>1>Ey=`$tt>1>ax>%(>YlM;_v8S>XujoJVr?Auz!zp#tL)c^h)|8~YyETsSRY9`HG#CAT8=r<F"
    "2TF$RKcC!BP0@#Aw?JGLO<g+O)Ce&z-9*Bgl-Rlb_GTs%6O*+9lM@V_+=k>4bz~9FifJ-kb|xUKq3ec_5PxZ9HwKGFsWAfEto&o6"
    "gkrS+3vC6j%<IN6bcjEgEBIHE25I_XYREjzPK~okPWFgrFu!$meDtr>@4}1CdbrKApOQYJKV8q*+LqQMMsFSGLE6`frBN<ml;9l5"
    "pG<?lNXq0IYN^#0C6a=)UP84=88}Ig+R>h7)J<TSu_BXkgOiRDibqI@qTp~Sa*Mte4%!!}EJFx4j;qq2NKioS=We2a^hD;(I0_8="
    "5=gw;bmLr-1VuG_2n9{(bTq>z-IT#KiZ@4o$Zf^R$P@--d*-dQL@9bEs{ppOxE62-gKIGUhWdC?)97loMsNyS%{Rf*!K7~x{1>Bx"
    "LPRQ%KVeH8v~f0iSPva<5?qrEw502XAoy)B<P4l?xQD2<g|2_KM!P~i1IwYzw9yoUB&p9YZGlMaY>`CSE+qCK7@(a6y+ofGO&WZl"
    "oH(0>G!=@hjzG7oWQmnRHbWz%R-l6%_$qA1vm1CSHRw5iL<}ef;dhE0hh+%IAsxw5St?>o!wSrNDVkccCoU$e<_gAK`lvf5e;6s8"
    "r!lH|-26EXo?rN1%d{i{wr!ULyCiJYlLg~Q=qO}_hY4TMgO*vsm#T&df7-3@c|%=7+XdVd>|xemXt-FvUkTMl05TW^sx)Ue*tB&j"
    "7sPQ9#ifFSvSy-Co@ll~l?wHgFH{$ZK7I1Er;SL%>hFWa>Zv^G$-yB2gM8S!Anm!pvtSoRhJD#kAw2kv>4rDMu1|Crg0wxZ%pbuE"
    "eJ`Rhp!5e|_FMH;1-R}!42BzmL@{-Xops=<-4Ff}Kr7I-K_3Ql!6Q2nd)WHQdPt{Y!_wccw?<ZokQEZf=P3#JFV22RCi_qSgDtmo"
    "a=w86^-m<n>D@t3O23xYzIOTc>whTe`}XU9yWMUq6WV}F^=V@ntI9kb%n<$?)e6n@mA0^%oW*ZE$F{0dCY;;_MeHF7B2fwUShulK"
    "pUSV_xr$oN?R7TM!R^PJwtkyLb+PzyXaK-kq^6^A3bj`J?=bllz!5Z5vZ<}afKkfFjIAp&#c`_?q9vXH!GDslcO|ESR>}k8orlz9"
    "rxn&0#^7`<PN<i3@7XUJ5Kf>Q-qA$JWRN7{iLU-uJPhkfNm7pn%1Ip@Gk(9K#A!pDun0nm3xOUN4b}0mHF%Ink6<hmXZCxzRBLJI"
    "$~Q{-p*Zek*+W?>|7?0>)?66p^G3%7ip0!hEnQ~!BpqRjFd1w1+fV;kZ#|uWp`SjQngxxL95myRK+uv(R_+yDqCg2uAqLN8RxFd{"
    "xImbM;b|xeIm$9c2{eHwyDw;!RP(F=)5rs96jil*Q2U4OiK4coOeZlMqTK7%rnvc=rl`Yzp|fou7@+~8xP+3#uR8v?SURNglc82{"
    "qDVTk{DOFuqGM~9uHgwZN3%gPvi|iYun@Sr;WT$L+9)n&oSAlPA<=0@OLSJDw{MJg<<q(5exkPVXd><z)o2<NCs^Z+<Xn2Z7^vc("
    "&!`yLdY=U_g42#zU(C7W?<H`Nbl@;fy!Q#j5{cP?PMIqQf(uG@HBx%rAt+(=#hGKuz7)Ew2!7~Y6kBACRvi)XW@}FGud3|1G{`ly"
    "W<r#Y62SuP0V*Q+Yy9<p`=6(3TD?Lf*hQs^KkVqtV<C!kWh&}x<qkw`p(sqx?wvB4jqn*V&1wxXB+-=MOP&Kjgk#HKC(y;AmQoV%"
    "T-?0xySUDY8k5-AeXcJK!5u|nhtqD5Mke-!8De(Obq8g8A&jq;JUj=jegy#DXt45p8!RR$75aNVHIyofsq(m$$wWYT)4b4-ZW=CQ"
    "dfIHLSdmp(m=hU*O5=)eYFSCEZ>i-+lo~wj(78g0VXcqL601L>PGT#Ryj=~kIzDcegLFIn^LdAu9pFUNLDy^>yFf$j^lF{(zI#U0"
    "GK4I0Ktyq1_Z<W)F;yK{sIm=8@3Gp6d_++hf5;LQzL0WPl5z`40vDP^&A76~%m!FqBcEFq*=X#sL+lo6GAt}Lxvu*lGqq>$K{Jsk"
    "1%<SlIKcFJf|2@x(UpC-{b+_6X^Y^zr=fj>D-v^)_CBcNfSISz`LBS?4TEKhTiGCY=*!9E6D{NbLq-@FV;W{Uz)KQ4z){byzkCE("
    "$}4DrDPWWs5cv19d)s=(2jBTGN4ex9{fF+}LpJdHFQg}c!M@0f?mjB~^KOxuM@i{@pNL`&m({Qkedm`}1<&Gg_oK!5+`pqc#f};Z"
    "LikTOxmH#krKYsNDxG{ex~QNVV1jc*Pe!ip@=faqOT<ol%#`?a)jW{B^kIEk$Y0!)M-S|hp^7|{ON{|f+7Hx5VZu=J-D%xbX23Yc"
    "(np;TERiSzZAAr9evAQ@8S>U^pXZUjp_U2kxk|CI1xaSV*6);$#Xk=A*dL_>6|Hb^ZsDJ<{rK?lpC+$Zt;kr3DZ{-WErC9EM|foC"
    "|M>0FvA$XXDaZxrt;bC=&}YZA1;5?Vk0GRrm_X_tDj!baK*mg!!;C000|6%<7s%qSaCD*4s)j>Xfh5y`=qA-}9gP)pa}u8IFzM)$"
    "Qc@|0?}3vXJdG4TqHyPQJyk*vhe<lg-=@C062O9Df-nD7UN+oB$A+E~>b;>Ya(9=q?THjaA-hn^4b)2_Ir%7We%%2{|3Z*MOKT*5"
    "@O%V^q}^vpd|ydJ?My~8z++GxVDz6}-ge*pv-m@;o1t4cI(y&ke*J6Z;OqRYZa)2%sqvcq-~M;9=XSsTsxUGCRzqLvn>u*E{&~VN"
    "K9<<LCFF;8zy9;y<ClSn-2M80rK*JBo75$&9?Cn<Q0Cb@tQsZ%5-;uGKYQAq>84#eZk>y=Kf@}Lz^&Y7N*2e9L`Gp$pN-d9tqLB)"
    "o!s7hK<^v*AdJjzorW)XjZ2GHDp^jFlrvzGAPrgj7~ZoF6%0n9P^v5NwG+pS$e>F=&eO{b5+=LvJ)6^TAz6rJPNB2;-uD!sJfq>p"
    "rc;=flGl^Y{sx!2mZ1+&u-N9DoSJ*DF21AuwKF~<>`s`si->qCuN>DQ&vOGAZqxFB<r{vF4d`!Ip^U<0&umrzrd9rdQ;<D4Nd*pM"
    "*OdW7*mv+FVrzQf+w=>4QK@%rFo?L#0Zru7#c7;5jfU}5Z|VE8KGC~+P%1g^I1cuH>nvmIOcr*L6%scpEbi&OOzX}CJ-P<=*up)A"
    "kK|E3+J7T|LthAef*z26|Ab3+R&RU=gADvSy1X)V8?U7_9^u}JCxin<h2AYp-Z4yd6TwfCw|1xr@QMMaXe4{3wb!bEl6k<*H2`}_"
    "`>-*Y%P1UgT7J?uFso@iZwB+l)M4-Dzf5MJI+FmpW5%0`1`H%ZK^X+3PzLuC(vMhHNb07){#}Y_h)_0dQ|FT|k`#hOAQiq4hd&kA"
    "Zp_i}C<I8bAuo~1329JRGDuyeBSC;9e>9ua3Jx~1hD1o@#7w+6k0f}d5OUA{mNLyLQK_2|;tJnA35-WlLc|;v0qSZ%csB%p)6s?s"
    "iNVUb_h*TVNUEC|9XZudY?an`<$@qJOubu9?XH48Cz|4JGIP}3=C0lvEhz7LsVh*;LB^7}9>G5Hne`Rzgdk8ZBp`_Hm~{KI^C2AR"
    "5c^tBbY3xOrZ2IQSJX#2&XVOvWvUg4fV8l$r_hfHJj(L9<YL7v<c+WWny`0!O9J;|3TE+e7fb1>&Q!{>VF4#>*Cqx}WS=8D5rogN"
    "n4bJ3&o)F!#MjT}LQBPyOE}y~r3Z^PbdtiL8JqFKE+1;iMqL$ns>pT=tLxhFmqUTb<~$!v7LdJi+`{#qz|T(6YR+VbOHo$FCH@gQ"
    "ALzq4tD|TSlCUTJ*3h?3nEf0$9jz9QNoI<nUWJ<nAm_G;1c;*Yj&7HL8wMQy6NiRt1Cz+vdQR5GEEU*mKbVCTryEzcTQu8}<BHx7"
    "O&2(JMG8k)+aQp;uN*?X+^!epHr3@`y>fHy7A)o75Cu7v7^ikzQOmkd)rZa{VSF*uaP+J6{?kXfmZn#6I!Lzgb*jEoPMk=2H_qg2"
    "tWT@mZ&VkMpYT=S3AGwHOE2ch|79;LfSCsyG%g`z{zi%Gcb;JgQgkK115}1*h?alJ-n!1hU;o~RdJ&TiO#jgTpwH9;dBZi)0t%?N"
    "iXn~Vx(PyZz<p~}i}Jwrx#L@@*0;>&Y2`K4SO<&GFjU={jaV@{&2SvY>c+Oo&gf|ak96Oe@z=fSOp+V@xu%=+*4eP~X*|c^IQgwn"
    "@e_)Z0iN8sb?Thaxih`039BVa=bK*9aHR2Rw#+vgkm2#-+vP$y)40-J&?Iohgvp>UJLxNEDgCmu5zAd+8G&QkZBW1jg8@TNz6T+b"
    "Wk3W{q_fw#Llx`?#3*xS$~ui34U9M%rf4f2gwN(#rSp}CVp|6KOl6^p=19q=L#stZ_qaunJ_sVAry2y>HLK^Tgl4Y)C7;?;&)kw5"
    "EG&F$)S&hsi*+DuDC5>gLcSIz5#?@0S<$Ben(saym2?6@iyC^)f;mQ^71J*F&rN%RT&<|W(lb>6Ix7_!K^bfIkXaOhL5kO&5UW~J"
    "eKqyjzmG+wOx<gk0V9k2{H>Raf^vseRdpL_tG8C+*G&~Zel5Y#b^qM$s@TVmHWD+_;&B7C7&o61fqmn1MPF}P0O|8UAX;3QHO+6="
    "vU5Nh`W&vMwm3!ld88u6eES>S9kR-hMF6HL`*m*RZj}r{2v{JVPepfjE~x=xC?0=`OOv<L21i@gY#j(uD?26Wc@JA>;?A(t8;;32"
    "u9H#s86x2r#y)+y!6|PF<)ch5f_Z>y1t=C!hI84rYp4LLz@9<(k*7Vu$RJg~xRS(5o&8Bp2gr0lY#!(d+wrXB3DuaLe7i`V?z-`J"
    "L&)>xDAspQ6*z7AqQ7y9d1s%SGy9>xIrD%wkW0aS5;Hcl;UM)>wPR(I7Jz25L9CmBI3}e<(gn0-kJ0QG?6%V0xw?`ivS74>jwt)y"
    "j1{Q74%UKHRVk!G+e{{Sf&RA;O`1xgwbu0VLr1QP0X;q0uV~TGMFR;@#WSgPx<YqeXFNh0-~{Xkjd~Ky&_RDY6U2Gh<hvOTjTKvn"
    "lh5E)z)?F>99topu;6h-)zYrEW&f8tU()M8V{+X{I1dM74~NB^C|LHU9{e^Rly~c>*GBq$B3lOk3$y=I|Dk;*&B+`x`O~$<ALjx6"
    "+O4s#sraET#josZE;7mKG}uIQOQnU715?-UtN1y(kS1!gxe!gtd~J{XtpcZypi%>U53p}u<uRTdv6ENb;M7ziknf*u7_cU2$<6vi"
    "7B<ua#;E7n51pzltdH*{lcCWhypksgFEn~FB2J=}_dz<iWVRjd<xR0ZkqhSr0?AbLW|r#}(IHAuxRS0itdlbW^T1&H*9D0u(<p@&"
    "<?^gztyeUz8oWSQ9T%8&af;tj58-9h&@HM(MP-w0o@m7${Oqbw^aWBwbmgNB8Nrg7Unk+c9PFJ)J>h<DsAIVM?o7u6YZF4=TYall"
    "sK#v}VXwWV<8Gw9AUR{xFvGhR60<?{>-(GRa;EaGK_WFnC?^@{D{Kc-7<qb<FL*Wx2-KonE~3y^e_;H9kz-INupZNZmH#CFsgM=M"
    "0SXv?x9twl%+DHQAma+#RX(!*J1ywYNXQ>wWJdOy>SKt^W|pHdHJX;S=CPC_E1zyL5-7<mpR1>)oz$L_pu-#VfL9shpsS7!+KCBX"
    "t$N-PEF`2q{Q@NnBE6~fRQ7z|CRa(QLYJU$e8XtAZ5ZBYc#(vHD%liN&8=L|t2<BB&?tacv=337ZU~3f1Vas+eJ=2jv+K+ZJ&p};"
    "GI#b5stqFs4o#3q@ih2$hMeiwqbZ;I;J+y~seChQ^fiNV7{_%~_1SQ!$}l;tw`Zjd;yBd<x4IYk`g1hAu=rKT3<tl0F@OttLdKDj"
    "qL4wL_Y&NdtVf`YuoXgEvLGz0j|lX-PO*c(uXq_67_jjg3>3|xlkqsJHh|4`*f7L%LY=Wtcm!823^rk=WtvoeV-r>*S+uB%#h)A#"
    "bK43n6Mj={GIv6GPjGDKAYt|2j(^45owngN=&|fJULgEY{!+?i0H72Tr>)<}k?LD`1nze^l$D5x2B1Si!w#6ys@ldzI0MRW6IsMb"
    "0XJ{Gsa1w7ymFg7Yy444J)i=!euFMy_o$+@%D4#-g8XbIjI_#0=gwa_<vK$aIzEK}<MkwLXsaoVFsmvG-65!an#T4vXE5O`W>TNn"
    "MO4Du+*k1hF+9o)1t8sW<WQa1N#--~p!AtE-H(vBfs52YcNLaZfZFtfJ&<}vis=_^!%K{(%~MK~H+4f-1nBcE_3#WX*#+E3(c8R?"
    "jd3#NNP@*kFCL%BdkD)Bc)Z)K2_(ul@n>pZxDU-LhMtLjl@tEO=86*cbi9W?vykCVB#xh|p?BHa3>&J+8G$$>v={deA&;Bh&`I-g"
    "V2=>%=FkfFDLd3jX84Kq5RS3<CmS+HOG!KO;oZKFB<)B^A#w^GGLR8-!0_PMRhYDmrGF8OnQ~wq*yq)>zI31X#?$9XIVf*@DcgLy"
    "NXC!!%*I#&+O{-r_t$}+^aVtD(d+Ck9p8y$2H30jXHU&Pr&s^>&_;!W;9#<B(d}oIF^BY=54e@FDr1Bg>D$}{_NBsJhEkpSmWV3w"
    "RAG7$B72JlB2whLS#<@G^&z-*x$<`nPbn~(-oJFoGTpyq$<!0P61SO8n;kpT=XiMX_8_$e@zqqa_cS7)(jnzc;h0VOU@PB^Kj#u@"
    "c-_C10pH!wkT-B)?&`r}P*n&xmcdF~H4+J84b%#lkWuPka1su}3?jd~z_NH?*pk4Mhu)0yT^57bz6e}P2vp$kSH=&ogHVD`P)a5>"
    "MWC;V&0r~YDJ#DZtR6Yt8V3vLvM?;6V9VYYM8{zXxCdNyz0EKv%~sh<if^d6I<^92XM=gbL=!H$2rTAp>ywT$$lp*+xuu{oE6$A("
    "{QzSi>8*a2u@<9qj*eAH@iNNOFj#oCp19}&1c$M6VyorX#ZJzAXgC+3+u~v7@xu_IiC}eQN5DS=sU@NQ9jFPv^}1r;()JahkAb!f"
    "2T5T}Y17oiL>18PHPoVJF*(bFNd;C3h0~LOZ+%9#zJxlcfj^9omUcHso~$*lcewEG1i7VDb_KB#DODW<Ep~L`)HUOERqH3T+_YRc"
    "beevvMOeE=;O|Cj%v_;@WmHftm1T`u9WobN{txCMCKLJ{iweno!16yIPRC$%he`!L$L0=Da~~9jd^=FYo^?HR`S9K8V^o}GYKu0*"
    "z}!<))|yQmYNNFb@1bxSC!B%sThUi@j)rGP<Y3-3T;dr72{w;Fsl=(dT>S#NHl}L^^imC3DLo?eZcmNDH_feXgS*CCozb1XXjO7h"
    "JUf*rS>LKoDK~gdjJ+DA#ZvCfD)&Xz>oWXJMD=&`=S<wY{1AK7-yu2ejgHOnAkRJtA=#@=(Kw6*>m2^oEKhPyGOp644r)uv3XIxC"
    "B&?=qgs<GK33F_Mcxli#<Z(WQ9AY!S#iLMFv2`d4YcEM3<w)9I!1Ga;SEIf4W=JUjYTxAIc&ZZH*McU(_-sR5PGmW+LXafBXb{fO"
    "5JsTEiv>8#lbQfj|7$*UgnWi}hyLs;gJ%-jdx>PkIJ?$y!hZWF1ecnYO<gEo`o~;ToQfjhHv^dXXR~OdNjJu?q>qJwE<R8n=uUly"
    "t7zm-T();&UK=-y?un<?OTADvf^=EsPSOU?B4HAtFlgf|pI(7virZnuv=+W_!7(j^qjGYJ%pcbR#k8N+BV>eJczj6jz!r=Tzy3qG"
    "PNAZ>7Je$J0r+j5h@YEc1C2zvS455bK-^fquv?RjEfbGt%qG^i70E<d$9B}izu7i++E|iI$yNlpmP=2#mbZQ_yHqV`;mQYV<CArW"
    "WtD27W_6d6X&L!jDTIjX;Op`GncMu{kn{)pDk6yj4(*>{7q%)-hC+;bSo6ACo42n%J;8nnPMtQNB&*0Tba6FopQ@tA)*5v@(8>&*"
    "=5K#)hSN>Emgzoz;hg6Kdr|P}E^$?6OC%zY@{N#6@N{*hC}{3q9psf*K5k!=J&24k^9Fhk3<DY+5gGACYs=?mIn$<4zEC3&h=H*&"
    "L^V-{=v-v>eC*vxtUY;-QrM{XoxlkNHz|S+&~rvgr4zyHI3-3)CDeA}gi*a7&Jg>Hoi0$Q<wV~9%O~>Ehmt~_9!+(l&<kDy5E`sj"
    "IteT0zy3K09z=lrJ3Lj>83a|%jah@f6U40U5Ar>m4>z2qu60lT)>A4AXT?C0tIj`EX{UbZ=gU>iZTPMFJIRMh_=4zIr*zv^<3<CS"
    "ZCeQ677)gO6B3jA)3ck(g984$m#xQCaNA02vd+6Q<dRu6eBCPmdR<Ij?M1FF4yFK%&LiHAtN$+dg5OH$Ern@7JWKX#uL&>z?Kh7H"
    "!uE!)M4k`dNXUfV=i8ODu-ZIjsc^QB&UAh~`l~NF3BmaCiFvVGWsWWS@c4V`R%H+xf{;aTgYXcl_ck9=L_|^_8u#kk0#=>=Ed5E*"
    "smcD+nJ`HI;H(xi*90?HkQHP@!v;|{JS>9&_u1#S6IA`51fAJ_M{(v8qJxyl_%s|DO42?HDuLXrV54ZFHEshDEy;Y{(-In0o1T*#"
    "WGZ4Ggbov}r2*2$WbbAZ2~(>~)^Dt)Hre`?Vg9!av&@|Von_q=#|ecg5m5S0NOR~nA3_gn<iLLU8x8P$wlyfp@MxK}QJa<U0}8#P"
    "Y`p;hIj<o*pCo)5<kc`yj7MJNsoSX+<8PEL1_e2ZD=CREvv`Vimp0%6D$|PidM>N+IhqDCmmq7lT@YtL8}uSOGZck?=ZVbrzS#}3"
    "ilH;(D!MMtzzgNPWk+V}+NPF)%o+#5K1iBJtwb#A|DUfn+i@J(wgf3BDaj);PadGZkfKZ^L!6R>yUU;JKe`T3=zC8$P634m>Y;Jp"
    "qUyie)>_+)lt)&*<PhO5aWLDqhc#@Eg#AG%eY8-Cov=k>?%ui^`bEVr1FK!jlD@I#c>m$|&K3(ER#4%SrebeHxa)S(lY=kgHK>zw"
    "{L-qV7#a#Ipv*@#>q}O+hg}h+8`c8+C)MbR*4kyn?Y2q}hnvsw($4U^l;v;}$_<}>Lr*4~Ax`GtKzr6iQ3724Sok=+ys6CbTP3Ct"
    "&*>DwB^59|x!gwhmZdWK%tGUxS+g*`7Mi%U+y`Tn=R9mF{BBnSdqlHnOHQM4YjD6##*8O@&0oy=!Arrvp@Mb9{}XGPR=w5srF@~8"
    "fvHijJlR88Zkfp}Q%FIZ+4?h*CqL>e6HjBAya^<WcpMp62!Ln{e6qXSm}@)+B@`slNR8~GT|~o25~dH}4{%$=&RQul%B)`U2{v?%"
    "rp=M|#s1DWjlzepMw2~eRAXR~ScO}F3!MRgfb}pSs}qLifvzEBjez^4PUkd$s15I1qUZ>wqDXHBkoGWjlGq|ti$Vgcg{2REMdy~f"
    "m<M7Fuam??0o<Sz4G$k`91lJds2#_V4nYVd@mRB4MwBigMYuzh<)4Sct=QPQFT^0dxPY~3h@1JsvJph){cr%v`^MiCxTf1cGzWI6"
    "8h@*}ru1H5l#G-PGwpj}B%2H5fl2eItx=8f1aNtWQ;mP-Zw-Eh@5$#uSi0afyo2-i4i1lSLgOK75WUnhFZ)h;34+Eu|Gzz~0bf)W"
    "q5?!$y930@e@<WluW!J88G~pA2Z=zi0|+9(uq}>U7xsv$SIv3(;B(`{8M!Q0)nKq-PzFGL0#iIwJOo!%ym2Wjw^jQnolgXje075C"
    "50of&Z+>A6vu*JwQwT^Phkh5Fq)pD*{AcB7=a)f;(Hg$(Y)xab1}W<+Y6z~vLZ`-ed8nb=s9WPNW~j*SIUB=fB`}E%TO`nPGgB0x"
    "sKjA`J!({BZcOA>2)~0!JG9a0iKp^=>tX~c8Wx*8F0yw@DlTNz8?<PtSCN@VYyf~CoIp!E$t)ljI69w-s`F<9ANH*Mnvk5mAaevD"
    "59_FQg@0iFjro6Ddhdfrkyww(hatRJe~4gUCXyi@1vw7*d!*M)Cf){A1Mkui7};dPx|B{UI2zFJ!_>FIv?m1sHl0>~1k{nGGEU8q"
    "7z_r_5g!N-NRmqoo;d}aGH|_M{6p4}A%V}+Uni$`6d;7O;Sh4Uj*D-RhCzf73l)!L1-$DZ=~q76hoEUv1~!8LG;fXqwV1%U$kZIC"
    "2q5WSG?8e9CRR8{`=VrnpbL7l@Uq_=ap!H)%(SQBG&gw#3hg(1IZ}dXeSPX_MhV_Fc{uDhi*!e7FeKQn=HL|um6UG4UsOIOUkA;F"
    "(K;IBFt!MVPBq<GFm3<Ck8U;00hx>hE5mYK@Pi2~6Tg^ika_zH@pB-1aHGT4e6sF$AkA}pJBi;%S;YiNblUGM3lQ}I#D#OIkr3FG"
    "3?d)wt)YZ9hlM%bcUB|NG;+!_D~HAYC&M&_mr4-dC-dIx(D#@ad=gO!2+cyoptJMNXEicTl(!+<&#ifH9lpav`HFm!P?6u!c0^*v"
    "-n(VP{bCLtV1*q4O;8WZ%w?~^xDMMIIiA&Q1Qg{0FyTN@et|l058L7j1S*7LN-2oSP~IyrrhcigDn!MZpR3KieeL!k=F^10Yd#F-"
    "kg=g3b?!fmt`y+Jeh&sY>k{ookhy#{dKah;!W;8b_g~a%e|K~YnfD#<FC&0ygZK5K!es2DQ)Xq+UXT^n(NtZqfIkpjFuf3Ycb=cD"
    "OpwUFH9v|6C)_@BDB3uehEN??tdLJ#Bsq?`*~f!tC@``>)htlJ1XJ_Q9JITLyf;I=F!gDxX21{u2gL76Ep@f}o?2Ubj(rZ<c+7mS"
    "7{6f^HY6^S^^f`Pbr74b>k1Z|3qV*T(2I;l>0yq4+K7$CIYHj1IiWcA)N|_95rZoJ6bFwd^5qEnE36MKpA+!AFy-e`{6!pqN141~"
    "v?L&rVWU4N;AcG>yi+M6jNd*+4I}dH*_}0ZN?#dLUo{rQ858Q#F!2Nb5Xs^;c`~y)wep2BLnDpAZC~^Fs#1Gqc%y)gNyTwHZ)}M?"
    "${tZzRE$_a-*H4z0|x${=@|J#De1W8y8x|Mv7_LaV7Btmv<|aaDW5pu-z1JQi%44=-@5{(L8RL2z}A3iGih{LH#=2YLUNQ&Lrox@"
    "KQ79V(UQSVNIoqe5ANy(_5}7<ZZG`7^kfox2mA&pB}c&se;(iPD-=D1kTo?tS61igEZ7*QA0&B}ts53Xx!#*AO{w7z<mRF`RTDUi"
    "lDKp=V$(zjUC9A_T4^As+_ZC`Zj&B>zGfqdd}LcVsaJXfFpozQGXTztu26BjI8(+$hJaRwkMbYju}ck+(i+rRx=bMN)UK})3sfxN"
    "EFo2!8ADB?`*D!3UfMV)-rzhN@RorzA_*KDwB$^OmR*N9kHuk*F4tr}L+Kc2YCB3C61T=YFDR=3n=pU7K31~jT}mA@HV{{9yPSU6"
    "PGJ{WE9I>D-Xl30mW(|<_DxV>%Pt_Xgo6&;53PnbOz(~#Y<fU3AL5xdKcsXAI6n&-=S=PHVO6L7wG}C;P`8eHV~sOv#9~r}fq`mG"
    "VjfMF;sl+;D2gFGuqMXY_02~>$W_C2mcDqvV&4SVQMj$FLwl8NEoiW^yJVXnVuS%mK_1_NGIW-Nw!3cRknYk{*1r&O2-|XW#pEA2"
    "qVDf=bX-)=3L5Ug6;7TV{F=Yb94Ae~n}1KQPZ+M>DBs=LByG#%Urk+`0@n+LNTfMByN<a?5MxEHRdRUq+YXGo@ri<tdiLh;@nmkm"
    "p^?hT;9sba<db@K9Bc!OaijGbuG??{oS;s6BZ|Ji*=d`W;$=?P4XP(0kbW~$IYeub?Jd(x9meT9x0I|IsS&5OiCT&Vc`z+~GRe%S"
    "@-OC3Y+lSyAmbB;kl$qcEom=V6Y@|ay1xY+#4roE#4wX5aG|>l7kdfETSHkOaI1nZ0mjJF5-`)hOL+Q=M<5{zNTmijSS_wMbAvFp"
    "@)x?w{lNOg$=+L%utYe2tGe4cyr0YnsCE!z%vXuMCp*7szY?%z@W{fKy_(nNSth3oOS{+k0f5pJwhKQ+E>_r^D!o}(xofl8hH6%;"
    "B;+_2!jpcB_^yEc^r?Hu2lK{EG`~IhNBbS!)B6T!asX5xiBzHJoIoGTUk%G=&<7`!C)c7er5dmwzR9kJlbq1`_eb;vgxuFJQ`+Nj"
    "MTk1RJ4qeqqoGOlhBZd)p=7wkH<sU!an~@F_}lgHH~!i0vOLEj3z$TJ=*ryO=Wf+*^JagpKI&cARRwYM0!U4#N~CzBH#(OgNNeQO"
    "gb&o-2wzT=iW!_$1pwIt5JX0U@U?~Z0q}F*)frK8?UzXlaQNEH&vwD{&NDSUL((~YT!7C^R<;8;OFk0%H5^qsqo~T8L-XX^Mv)4D"
    "V3$z(5Oo#sJR50)(tn3&qJ}hP2Cd^;L>I}$jG99}WXn?WJN%Nu%R%-GKU`|E_q)xD!@+;FqSTWcE>FWi?C|NwX0(b^f8kO<-DL9-"
    "Cjg8OwL8CaUtR&CM#B#dkl+0O8XAH_%^&P!p2LgMY>pna=s_%mzxT!)OWWrD)E0mdy&B?AHss*NpCc9-9fO5=d&}l*j#tY-x?g}4"
    "!;W}Hi8yb`x1M4HIC??q_R~HyZbk+T*6poj>%wLZye~|9&358&@c}}9+mzqjA3GUUX|m}WSUb{LhC$Gm*(q@VxB)xN?ReX;74Q8M"
    "rHhJZ(_e1B@6=p_kH%t{xtydJQdI~;FRiHHnu{lp!xMdS2UA1xJee=;IiPXO9F&@|;nc~enUYrqocIe$2oBb)nVKa&(-yRcFwdYT"
    "OmHTB?7WQG;YY`i?5`ap3nujbl$!&LMXqVbC)ZSbfJTn;0;Lt%yzzcGZ5;3wG?w*0^arv?xD)@)Kf}Kx%)jaI@8jiRF>D~@9qhwA"
    "GyYtQHV(Oxzt1u|BT~hvBhEsbFX9~_az2Rzdwh4u<RfTWNBgETj)c(#k03-iW?gnDXMPc4=4ANYF?h5FhpRpDXdA52H6B?Wml>0~"
    "o%p>1zpv6^6~s~&Z3(oto>)TWLY^~oz?Jg-$;$KDmCY9<fedzBzF2UvTQaG6fQ4{;gEBiCGuLRijK_<CLE|e7=$l%Wa18iPdO?i8"
    "qVM_AGfN)7P!R#sre&-N@xDE!QnF#^;)UuiWNPE!6Ae!A$wM3}_tM=)L%|8-KN&}~k3u8GN3I-%5+q~rp;q!6i_?`2eSCWn;S{q="
    "6m^Eo*@HT4;vFd{$7)6E;JZ#AhpdByMVd+fh0(4CgQc=5LY<l?duVpmR-n{#(0F!WSblxpTx_9Qwu(&Zi_N+q@#e<-8%6QT$WMnb"
    "HwT^6{F8$ZA6qO@*6E@&F!?@jAoPNnbvU}$_QozbB@uc(Vl351V4=J$Qiw8TVIyFY-{7V#zNU9d^pGJBmNMsm?5z$IAAgX#_25i-"
    "a-lKX`@7^g7{#kRi=+u+eG$&{IT?;?Y6ED@B(NZx-U0{0!8cZ^uW{yD2xNYWnvu&kwJc#U(U4DP6yZIr|3tPjf|U}l##olVTE41+"
    "dZItWMRY@x%5NglF{^;k3!YH|bT%7iCJtDGABR-=hoEGSF6LA!Y`VSu-4SYlMq1%3t)8ao>04tAnGfkUy_40~b7a~$6FSeR+CY^="
    "sVP8*VY(FehC>yI8hkn?Bj#(u+d2FwXg$<dL-K;8!N1*0VIsomWmp%^75Qz$eZZ`;Oriwg!7m!<r$I(-rz~(FaR;L4UyO@PnSkO5"
    "_(Kd_i@mO4a4PyZ96C-<ZT4Aw)jEFBWu?p1a2WDPXo2(>N{Rld2hrn%ipP{R{yZG|A`vV9$>3%5CnI`5Z}WY-+>~Ot*~~_i{|V^g"
    "hM(Dg)$GcHDKicQH9;WVbEj~ZW+CasvDrniBCS|XaM0D8NH$~_>R>Xz_zg@-F^ZvlG?X*IKb!eromdaVSAO6<63D@+0fjn(bWvzY"
    "85Uy>V^F_vv}tI(@=hPDnQ|<0P{dpd>%4#<qU$kkOKC(QpJlobf}D?ez@k~hM$dRZ$lS}n;xndNXHnKq@}j|*W<p0VV<vPie09(A"
    "U&ZB41oUcs;DJszKCCf00}$n!*tE)8rzR=IzHI5Q`3kB&I%8<V2F=vq5}pKap=>s>riQbKO1E7E{|!`LG{V5N%w+pmp#?3ip5k1X"
    "64aVEk)O%-7p676Fj0dzGBm28jztLb6yT{i_7dR$?v!$O4wK1BQ%Ge8$ZeMgR)+l4{UV_vnrIIiWb<&qXr)+!1`);^)`sNxJEa+U"
    "(8BXuj3VU@6`)^02?%=_>;)W%q%q`6au4F?KRAqHAjH_@Is_F$K1qM1P>9VKbRys-oL!ZW3!FfRvV(%@0_hLvUVmbGgN~%nQrqFp"
    "I^F1}<F+;Um}J4Cap7ZUE-zuTF>bCzzBwc!a40EKStMG}Qx4<ZxiD%~ZyLd(EZgJ*vPsVP!RbXvm-qSJggfXp_$o;rYA6{(tG!2X"
    "d-aPSBSb<=x3-ZCQ)b$&r*)47%8^^sZhRRWfIOVGX%Lf><ry|1)-;dGsS(~uTO;?u{X}HL;rvPK7Z7z0(CRJt<9FCxpNcs9fhP-)"
    "A5KT#+L<H_-e)IGq$_xCgU%~xT>h)CR`(ewFjdVrf_9bgT%0eROkzk!Fx*SdN`D&qb?MtVMZu(F1&Eq1=$c>xG>iyL`EiKMWm0v*"
    "mPPARY|56Kc@qGJ$KstjMgA9Vj(oQjE1@o&#w~MD?;};OmlhYXMA@gW-y4+py%;UBD^y^9C^ATOl3Y9VqSvkyvCj;0mFD)epFBMT"
    "K*5+I=yna<&lkGD(RQK61B*{?B8Gn9lSl~GgNK%GeFgeI!3^fYWpA!tP{yTc)n%=o@altLJ2xs+)Lk>d0g;25#)PkcIs|azuFqS+"
    "!0k=UiQe|Di=qR!CeGC`GkVaC$**>vW_=V^^Us2igIt28qeOG)cOwzQS)eU{Zr%K8;J?);Bp2w|IF$~=Mcw+M4|4Oa54v-U8^!b+"
    "DF;pH@l0Sh=2f4Mpo@pOkI$XuGA}h}OHYMKRLJTpnI*fnDmXnw)&KLqh{4(Vbw@p1ct-mtz-hR|s>*^+FI<{F1Xcu7`(Us{;ufG5"
    "3jOv1$QrFoYRsJI4w*cQdaP{8Z(*-+gQP#yP6`G|4}u0Oz6?}{-Krvq@Wss8^a<6ZkG_^QXNr&W-ebt7#Z)e$fpu-C1^f*F9^&wQ"
    "6l{$$B&MBdR?xX1d<D5>JiRgp`5Yn>k1~F4=(dM>SIe<vN`MmZ;cuMLCp&TSie76z?fi&QmB4aJmHUU)ISQvBz&#|(W+1{wHnI5Z"
    "!TGcd3r_zglxDF{m!f|OP~2789$+cxq_4%Kn~Hm5pcd#en_}1?2sqU?Ox{VL#g$TF%(WjO;X9Ts+L*v#LbU@pBfOG{?d{POcdq0b"
    "@^vR@xCYbQe4uaSBgvkOE^mC8t4UZ#oj7(}fuSfxWnL)X>9>7R8N)AtgiK5melb01IhWxfF(j(f^*)fCjWqcPggk#oG^RP3)YK2^"
    "X+giXCG<B7_IlYxveqOkKcdTt!ryF?@$XK!VNE#);sm9+1>xI$o0vNhYw@!g=0UhqTKU+JJxs2VA<5ooQo5`fD2R|CU7<u-Mobej"
    "&D(MamI4NV!IOqc8EuM!$0ineHKFUVYp9SSl(Qp_rltML(7Hfg^rteiDKo;NRpT8X)vHD=$$r$LF-tZUz)L~*OI@e7cy5@(Ak=`4"
    "J)QO{n^0-$Nu|5vn_SiNy16Zsxnw;2+;xxJVRYupaB3!uuN_8zMVACqLE({IH-d}N8ME_UPHK~bh1PI|z?o0>B^~firwWa}a|*_6"
    "fMF}Cl)aj@r?0w@CQ9yzwBHOK#wE_tk7z4^$-|?hwD!w`!Wbz@9ZFM&l@+Yf3VA9DG}h?Q=4Sl)-wK%L?v(hVH4ey<do?`y?u4?{"
    "pLm9deUDDK7wL2$?WhfRFi<PYALgYb(p#T1)08_}(@NV!`&J35HY{YS=3q?glYw5)bA_Br!Vhqt^65EkuQO`H4`}>NV)rz(L4j}b"
    "Fd@|ACEZ$!?I*6=V?{Fq%q8fRQZijVwK$xaZpc#dWNi{shI?k$eYA+qcm8kr*wFXLSFnbxh?aEsLL!z0`4~=Sx6E=|w)^oVyJ@TV"
    "o+s=4v#8rQwU6tBMd7Zp<ONkHqhDV($Zu1dwsA46g}^c|fpeb7R~tkK3QPEp#-o09WL)^&29oTXwB{&r!DN<JYvtW~LAjNW@HCcN"
    "=41(<c{&8<U&05-+}g)AvahjzDK)9c`04r`+I(Q`SOh<}{I-kc*rJe-^r;T6TzpK@tuN4B${D~;OUZ5>|0EcM$-Wya4G>N<MBdq!"
    "vndLE#;NBC?+>Pe!N5OCh)KM=f?hkm>PH`yG|b%RgfJNbM&-)QR{e!68A{wrR@>H8YZZH;IwQkFCkirM$&AJc*;3(lC^LP9Ms{xj"
    "%*;f6RdCpupV2-yc#}^+;oMz}qTE6>G0lWoOwj>}F9RQZTiNK{`Z%m7E@tkw+3-o~(?|JL9Hh`lOm8Oe^6We<i9RbUt4e}g?XN$w"
    "<-%IdrlRfi^2`^TJ{4*#CA43TcI>*Txg6kqe#gB5h#diLNnW<=g*67ZV9!m`nkF{w>2c`g0)9=fCx;`3AkRc5rJtXA6w#7<Ic#k-"
    "zxOIgaMX?&sg#;supu(3*mq)t^~RC^<4q7SM&wy=u&xH%ufugC&6vsQxHFNJbeT{8674}MSKKudrs1BC2$(;tqJxh62Ts>V;|B0V"
    "91rI)eCouMBpb%MX$vFC0RFg`42>QM^-c^l2(UXjJSNH`Us3u{%pwkbKD)6%1Nb703<Tqtvq0ExqJRTpz2dx%2#y;if1pMEYHMzg"
    "!%s@tYKgbd+#rdPtI|~U<umINNd?p1(|ip>GKqOD=sDR4b6q+QVxY(sQPR>f?Xf1+>hooloU1fTF)$Z~uE^49`|YSjUZ`mFIY#i1"
    "_mS-y;E+^8rPY?>K2lkw<cu~CvuZSA3sZs_5Azojo4tH3S0if1*(_jx6~Xme0^QwrdE@=%r?B_*OKbSa439Q=En1r$({nugXevnp"
    "7f$q2V(&hfPr@LkQt+e-YeTmCB}(!Qn<oc6IA|(x=agNXFcQC@=8jG)_RE9z9BgrdmHO5<cStJGZ_byx=?VZ4CIDD_rKGBe8k7I6"
    "7=AkjMbVAYHb3%+?v)S72wJ`nZ@mZv{;0jK<sJLfRJ@VE-7u@(nvjX4*3YJwT~HW)#e#Tuj>)rW-BKB!N*U&5LdO`^8kLD}6ZbQ#"
    "<$N&DKAsuZU@}4RL)wVIt~8y4%SgL9l;u)skLNNT<JD=mgMT3Rj@d`>VY<nS&8+%_zHRzY?i^dWOtfObBlU(i4subnaB&3mEFQVW"
    "xppi169g2mnP*Z(Or}w+WI@EC(FpDhEmaZT{K6D{T8d-$#<WaS^-{S$F&+zjIAF7ioRFPUHY`wfbZn5gLf_m<>-01S>~k(L{AO?c"
    "fVV@D_z!@15xO5qKz6Ur{Aw=huhP&h*aM+uqm<|xl_PJ%%E@jHv$XRZ5zJS_uzVBA)81(icqaO)y%!A+yerxPH{t!&Gw^o;ddjrY"
    "#xFF%<@N@*0{F@I=6JE8Y@b(VAY;L|0Ru~QBw-%{uLIg4o9s>tR*}RAd@033S3KEl;3Vt{>t8nWf=@gcXy_T>!ttsa4Lfgc>g34;"
    "<qI_%kudj$Po?6Jd<HZT3?_6BB5tYjf>}G>I3fkM_+6dtmU<Zzd$K`>3vxR07@$ZVHhJ;(Fr1N(6M}5_Vwm9xqSd4+0#lMft;?~N"
    "E;T&C$$F+1A!~$m5lCd<p~z0vyGBs(a^?_nND%BvNbb~*B9#s}r9rc~acJc@F|vrqK~{uROT!b|&6)=rC>@YL_+Z-^r2gdzExPgD"
    "Dd*thiCAEAhr!NU=&P7hDKP{6hr%P!6<IC(<$z-ak3`OGlVDL=%CJDR=8l3##RoHhQoW375IWlw#h61h>X!p)YurK;a&j8_v~A$a"
    "&eT-%3x$yb7HE@RebCW%<~cw#KmMQXoTk%<_R5~nBg~mRL&(tDat-Z~X>BueQ2?vo;c&%TL?(>%?OGSmWBB=xo?}*<O7(2~g6eW#"
    "x#W1x*Psq=K@%p33M<=|O8{)&#M=EzxtR;W9&do3W^aYG=;Ua1ujAoa(;*0(8^a$Sh*M!CIvND{&jO}8m$e}r^zba9pQz*$eFd?H"
    "DL4Z!+qW&1@Qa}t>4|w$4xkKRn2NhH0D0_kUJXN}t2rRqnD!R4RDTa0vsfS`P(ean$R}3GE@@%HbCGCen?#RwA8hK7&s)-Lg$S}v"
    "VCnaRe(3G_DpgmB@$WuS!NoopuY7bneCT!`q!yRf)s>*t%LSZb|6u%WmPC25p^tY(lP)`0Ciy!0rvr)$)_awZ`lLT!COdafqhYDM"
    "u(&l})J|15IdLSIcQ%Y7UszpQd5mEmW*n|^m}KG2b5g5tLP%erIndC>tOcF}K>~Whc(I0kCC~r+%&EAW8+s;w!1h%zlxBp0JpQ;t"
    "KW3_hll9qtad<6>i%3T|;unwPFxEvyOE_>p&Lz8@%+MS?h(8)yqg4T9<&(SzK0TvxUp^9o!!AcjBpv)Z&TyY|cYj~?;16wB^i;mi"
    "?cprfv~ZBStp4qn@cg~G9+Id(e*S0wW^t=N2X*Z*j#4c<{QQ^fr9a^)hm7X%^FQDb`!a`ICUHgdkAUS1Xe=ljUapn_vL`yT!xeI2"
    "?fFS^XG+A|P@&PdocVSmzd>xb*?M*lT2MG+PW8;9N8_zvbzN2tVnIxO=xih|8zv1aAPEJvW=RvZ>_+JUb(b3USfKHLku9gXi1bx@"
    "f|ahf+Z_Bv7=~oz7)zE6q*OD@lA}XTO58%+C^@;xdrSRCyH<2AC3#xE!}&Ovv<uthFhoX*qtdE}_z^nsq2MG1v7+g!I_@xX8{Q-<"
    "jwW6H=L##|Zz{(9(#o0bqU+TW?g)!k95Rh^Mz{-eR|Gb6YlZ`+`>$@Naxd@!l}uF3XpC|_1jir@SWZ*V0o2t^GkXIXGah-tkh<t;"
    "y^GFVH=s*S-6Ou1)5rv%VN3gt)BsNbl7+ckcZ!~-DH(yP!711}!%@`}T`8Y1Ad+X*!0Zr8K^(`BR^%WFgaFUpD4kmOF7zCEzN|@@"
    "9cZEsfr(c%O1@9RS(=skr}?qaSWC7w^u|aj;20J&O@v?z1W5#S=ZFdDiT-KB_`pB6PqNOmuF%0e$z+Ue8MgkHgN~N;E_L&()tKhb"
    "h3+tCsz!(MUvj6m?-aVuMeWb`6Xhoiq_J`VlmW8j4-+D!QGcUMeb6@sjxm=+)-gf=O+FsK67}&ai0F4B=2FgUh&}>}^h^lOdB)TE"
    "CUr63PEYE|a}~XExc{|zj%V0f=lIP{2%2egMaA0t3K4PCFR_koF!~vwv>9m9^gD9QAUCc=eJJ<5Pdakp;94Y1%d?S7{f8M8>Xg91"
    "haG<`b9Cmk+mDNI9sa;_=Ag<>IkpYMJ*1w|mquBiHsk!H=pr-Qjz`*D`gDQwJ~j!!i^oDAurXMp^jDVb$nh(IY=pt2tlwe*fZ`tx"
    "AU{N^L5|F*)X0thuJ>><Gzdk~&n&PKIOBlT_v!dChz2F-kc;c^=c&5)>%{wbFXkxcp#=kma*4jUbu6}KJa=0?8D_&r7|2{?BLx`X"
    "u9_)nSkc6Rpf3GvCAq=VRQ9a1Jc#_3`E*^8z;p<UmR^Pg(4{D~Z9kcDdSe#L8Acz9QNz17W;XMFY{wy(oKQ%Kg<)1dIG?DFhbK8("
    "TOAh*n9c_%>ET$LD84>uAkAsfrH~0Er;TKC6R{w#0@hj`t4UOtHfmQ7HV55@217^M5Nf*g6lZw|Ah?i#i}gySt65?el$;f*d#7-&"
    "xlnYk?9F~}0@B4lw{x8cd_se2L~ZlPqE6b9L`rjFrf<N=99cvXeFx+1R|=tj5A;HbV8ZJNcgN!#s|6`sCrnzSN5nSaEO89I0D5!b"
    "PX|-OP}Y~E@HZV`S`VC;Ul1z-qpd@1B+c+qhoF&z-&+)a!E(i*e8Ou=%-W`Gd~UPJWPIhj`YrXhS(I1&_iwWqH5^PlEK_FI5{g(f"
    "Jx@trFW{2i`CWo9HH8#FY>v%Qmn4loIA`>k6Kt@UNd=gy%+XT=fZ|QR{AjE-j$V!rQByH1eU7t4X{b&<y}|RicCcUrIv35uRI|pJ"
    "T08`Z7BmEB`xM2xNfbTVfkD>Qd@`O~G7!>s78ZLi38Mo?D~sc*Bpv1g9Oi(QSK9yL^D|0gfYT%=fbWZh;}6-#Fqzkh=-Vf%*zdh0"
    "@T~-21p>Qd%c+>z`kS(k%vQ@^@(;*AnRgNA6byhz+RRzLFW#5Q51^Zm$F_Gt$7%x`ltqc1+f13P?BpC}U~Nd{rmN2Mh160ks}Awx"
    "h4Kq80XBeBo(b@c_*~4luI3ELqXzx<Q%E3MHyic=#o|y2*VID0@+>@P9eQQDd^`|pOhM-6w%~$PSuNB8lG&ib5ap$?B{_*9yPk)8"
    "H2b9QHmn&6sT+l=Pt(t>b&bEXo$0D5yl+u&4$~V{mMct&u@OeddNk9)`~!u=gAA$dz6a#4L=i-shYnRMz$+qQO@^;^+kpjR72B!X"
    "g0f$u<H@n<sKeWDUZ~9RK@#7^>7aEdm;hY~rEUsI4NWR{<e!PpL%>FYhGbh3*#2XP{+rkUaFQy+GaFjD^b()j%KqZ!T6%KOIv&Dw"
    "GYxZAa#D_dmks1Y<Aj6~EM|Z{VLijZ?FPM^ycWM0$2aPHX7oN%_&{O4k?1-YG~cQJ=d15)4Rda#iioDv2l30J9^R~N)WxomzsR5e"
    "QBP1YOL?1wTP>f}wEAk1rrwQOP`+RX<Sb;Crf`Zlf43b11Ql)-Mg#UbYS3U4ldPk+>B$M*NMsm{yOB&^ueZU7Bt4T2qRbP-^cf5S"
    "5!k;fheLn>YBDHO!JtAt73|jxXbOQ8tiuK;%5Xz%yaKicUO`HUIiIzvU(O5m+f}jgs?-!h=PzO=;i(gg{L<=_D>Umt^MnqaBqdy="
    "DfxO0Leu-J#lRbT6bCycxtPvTY(gh?Y48)cBB50^&O6PJjAY481OH4K4qA+)VHXod;TYJn&r1F0iQe|F1k+z71(i}z4>tCut_3Jk"
    "L*YedrY%TP-?#1*D+=Nk%nQDDF$?1hM}-AR5iuG8C_tAKPO9vyJtWh-B${7n=@tIIpgV%n1E)_#ZNkcQS-JV)hnMw884FGzC;71A"
    "(s9Bgn(U}CagNG2?}SSZJQ*zn5>s0<!ZE!x;55p_a&57N3$=k4!AxR`^}5sH_esX7D1Fpp`)OB>{2k@Uxpp11+CQlG1pn0Y(7&xM"
    "S?K3=**M$)XrHbU+IaMZ|1~5fC!A|zU9|ep{{tU-YSA?2ndfVP4}U3WX1_{@1I3mPa}ba_{O<4P4=#{DX8&QG&@iB$^P0{BS<dIj"
    "Kp6uxH~iy*!n6O=zY!}=<q@A5@qw^@z*HLx35Tx#*54=!=Pw{izyBSwP#eqkj0!q<63m=xo=1pLoEHkp{m$$Aow@;KZ6&}vfr~3!"
    "p}?+E2J>K?zYGUb?gD<#@Y2{M;9vvgF0E@YJ&b^SmPEd3;n9G{Z%!<w6yR&p<R~>Oh<Vd1lapkNU*@oI_$76W+Ol*z!{yZpSyRlU"
    "8g;yR;P@>g{l|h0hXkn!Cv-ALF?(DmI|<xR*#t%RXHv3&=(!qi>>1qHL9UD$21o|PFj3LgiYWc_Xu~*%QKeeJW>C$x5Qp;Ts>=o7"
    ">H;Ed?av`0ETE=XD0o2mn=n;ihlV?w)=CNpj{Rtee8lu7$Mt-MkE<bhf_L)D@+ohx5-;@O^DYzUqBch)bbELXu}7m3p+K^l88Nd-"
    "G8}rez$k)9QqLg7BYS2<M}Bp&b_!>i&a}qhQ^lLmd|}HfsoZyzB{!|iG6Z10e}KTDd`u%ttInfjA63bf{`1ujfrm56DksxnNM*ct"
    "+0S!+LU<4JS{sq}7E;-Q&D22;DyLKrqn>d#seWtGf)%}{7qNzAf^@9XD?#^-)a7R`H59tlucE>-au?fJEPnB=ow=2s!{kJG_qqUR"
    "hrPGn%52qV1m6gU!Gr)NQ@B@l{IfT-7PEKwO>zo^%BANVkypT<T!gBUS~YKu%3zDh<ok#1(@9FBea!`^yuJejBh)79+uGSjEzaJ&"
    "u6b;61kSUFy<E^915s|aVLM+?PY4Q|QnND^ri?nd&>;Y|@~HgCS6PL4g*>Ag6Ww8v(6rC~TiAok({RT0+q1G6zd8uOWam4e=CC~n"
    "z#^UQPF6B7tNZFW5RP`Ayd0k$Y@_-%%gZmGr~cr+I<ySH<}t_Q`z|EyoE?jK0}=;HEt$y>zo2pgn02T(*fFBZ3D_N29Ae5MySP3%"
    "Vz6V4WepvZ!|p>(isAP;n5hF*7Nvtkx=tHfgv*10eyg8DPyL~ecR<Newx}8>QGxI%plTsp0fwqi0BP`;IGl@8a@3}uH&d^&2LCsu"
    "O3KcFl~e9{ooGDZ=(^Qv^a7(S>1I&S@$e0|hY-$L1R6L)a-@(M`3{@2%F&;aC}oj@IbsMxXL&NsUJ$Hdw3ioV6_Z-!S+qRFvMLax"
    "NUPthpCUb(d%Bh4Gu(4$b%<n@V*zeHh@8o>;0^<opk={2JTaf$NQO7vvirdKjNkT6;jdv}Avh3uA+ku9<eS-~^w<{ZOE-ZkIa9n5"
    "vxQuvalk6TL0yFQe+Ee6tibN=bY!d!pjan(87-)Kox@N)r|4cmPAeU<*{Na~y9C~*s#>z34KxSj*08ed^R@JkCeeJBE%j^-0wS!T"
    "g)mx7f1y+pB3DpS#?nwg{-K$tyg{jkLnT}w9D2Cro#ps_Btu?K1O6F(ZXOdy^@-heplgs1r0|*=2nqFJbY{;AY6E-zf&YMgzOaK@"
    "XOGz-qQUco3#E*C^a)q|iZYuWBuR07r+B>i-E4xPawZTnS0)i5?8S|Eq|O~$M%2rbnI6i=O|?Y(oz}hnL_5w&pwBLb1JnB_nhfoq"
    "qhdZ~&M7}L1>v|PebD=kwXCoTlm<#4Gy9C&$)nzNTl}ik9t_}iM$OU?qgqQ);n$nS$7sIN7uL|dCgyGMq!Eyo%kH4)f>!~|Gv!!0"
    "PL1Ht660yj0$`B&48vdVucZ@?87INMc*{EZibt;-pW^8Jc-9pm4x((VY4od!t4bg4qT(tO?LtBc=b?Kz{pYJc$ZA6h_RAp(Ohnx_"
    "s8&x}=>YLzebbP(xypH|Z+y*53GJ!eh5V=);~&SH&^5#Sq+}mFqkKvtgOMk6Ir)AN5z5D6=J^$sH8L)98n<EKz0>E*DS;M5k*MA`"
    "Me~R63|K?4d5Y}L)!(SB$z0$eJLoMoQegv9N<?%>y$u;O7+!!r4P)W1em_7gxWs4s*a`6{|KC6VFZ_k6ID<r(Y)tm>l-Q)%L^!x@"
    "w>SAV?0wH?h}<QcqSMR~F_9SZG-N_8ZUpLps_6La(}qSj%&E=y<;~exkT_Hy-v^oU5@1yHy^jn%(&?iwoUu^yi3G~f4g7-=H2Gs0"
    "a0+Uw<oEGn>d*doq)tDFUN{~3W3LDobQ?pPBpWe&GV(R?6U;6)Wk@QXOgoVbe}I&rGM$m#`)|Ly)-kj9TM5cRxCoSnEx!^NgsG#8"
    "9(03qG{+o{k+)(-LN>ulEOw)|eLM$e0=06}bu!j<aBezmh#p!!K}egM;WG@h3hA4Q1st%86CTU5O=*?A6w#nzZ<nb2f7)3k_N1!4"
    "$$60Sv}$A)fz0YIWb|XeMSA)`kRp<vot^3a***(SC+Vg(C%rYvOlLkYEuyoD2C{cWOX5@TC2*~wkJ^f7ic6v!nR9jy+Z{G$ISlmY"
    "xSO6if7W1aTyM$&S(IRT+BRnFhH!O_(1qEUte~5++VTkyT5a{tcw1PF_kjf^+Jh-X^un3QB&_MpH+nt<+YQszR(#3GN*v~SZwI|#"
    "+ye=oElY;{EJo&i`M+Dt<f4?UJSsUq9Jkeh+1kh91;TPqt%j_f3SkMvDSRCM;w17ZC=yMOa!hmqM|Sng+mF;25D8tsi>2YCh%Mhu"
    "nx6dE(5ikC8yzsaaC6OdxM(DVriwGnSn3LP%gEQ1iR2wAD^@F4?=dXywNas5%k6~k+rOiZ0CJ2nAo;`}tZE>f(enOt1)z6F>OoIl"
    "qH0VbDjhT7cpMj<#88dj*&o^R&dI|U+9QJ$!s!!Rin3SHO6zNKv;`5g3D893VBS9u_EM06r4EK$sxvyiK`JO=mR{58<f~I9UJlz>"
    "JV*~;RddPAPy1rpbkHa<1Y!$0bB4Ld$+z8G&m{)IDX5QRUQe6H1a&Oq#YF8_|C5&s2Zs|Mfj$>v@LGuQbCu63)TVJLT_An$4}sDZ"
    "4xGgjddj{efG%`C!ZtUGyb^>4flpSJ6wLayVkM@fXh$nD;03#*59cf?O&N2Y?Wy>4hLtMhTuaDusc))YQ*yjMt?L-m_`EQkTu>U*"
    "T%+CI0Qb;l9hm}S5NEWp>-sHD&a%lLapb=<OQDTB2z&Ih3t?y{r*=lGL&t$+0LPFPj4Yac5g8QetlTn=h7z3QIlJ*s+E=VTdH4-L"
    "fj>|d{5B`Q!-3*Nyu+s*R0Cik=mo6vE)O~>=HQaBU_(QND(U6D#cT@FG$*uos1PAq{OyoI!DUt7cQWz7Upqs+H0t&qd<1*7!x%&t"
    "=PwGz*<|*%LFj$nNHs88wKpn%^_@=??);DC@b?))f(**G9f><Es;ADID%hQ3bUMh9_F?oMnhX`BC8K-oOBT7&D2V5($Aqmq_?-Y?"
    "0tI&56TXVV8&tE}sL6EhnRmKUNMXobgBuRA%Wt#62wH#y-mMD;^0Uubd}74b{TvXY!@_PvXV?a$4sF18!74!nLI9TvAjD1-RafZ*"
    "6a(5SDW>lJm|^!JbDfCYO+rCv$k{*G+y~JZ5he0X7Dqp7dfv*ggQD(0>y|7t&FS)Y%H;|30hyGJ7Cr>0agvfXSD$F{lW3p<5#1ic"
    "x~iBtAqTf2WT352b{km)ahr~HNE>N>=EfNtTcfvE+No755L<3k98Nh}h3Cwy9d<SV1VLDj#Ys3Qoi1utP>OyeumX*Of`XyMSTwM#"
    "L1lY&>OKW^CJ^pXtH)sRUG`zh<w2uN7xTKvKakQM=~x4B^lO`(*Ur>XGN1lJd_z@@H5w?Tsf_*ukd+-srB=8$!Wm!tqoX`Oxn;9-"
    "^lg-rpr0Ju-Lod>0Y*ub%Z(0GT%xq08aioB0g#5tG^hA}5vpE4{Mm1`yR>Nc5c|J!2#H#IzZi&YBCL37k-*9$uWy(t$krknS4MH6"
    "32s1mh$(FrVElpqr>LjM7;Hn%u;Ks(4*YJDFUgyWP0h~um9+x~S6RgeDh*Mk#>7l+x9$L=>=;_K!SNzwai%%QLk4-ikM6CL>Z9N9"
    "6f)=W1@Tkd0q2AWnJhf~yE{yN+h2E#nau(;tr%madm4Dd0#J)a8mwR{+FRu4E5;p5IhEO*)CuyVkOC!Dh^YvZW`P#4G9okvV2+_G"
    "gx&ie|EIAJsDy$kyf#j3rjUK~1Pd_La|Vm%t(hCA+o0rM!GXBkeb#9a43HyI#Mk@KTQ9j}B{6g{D!;Nxm|BhwJlewGizt?4uzO^G"
    "mYvnvAaT&L1U04rFSA!UHk-E+heGlVh58#bQ0OisJ+!+~Pl4z0H;0rNcVCb_##u~CQWY@FVZxMB07Ep3yRTIBqsYT)UNKPdkps6S"
    "!H&M_eTKmbM)WMdQ`ia12RxO{lx)#d-lV8Dj{aI(%5Tm<RwZV>+*_Kc25Yf{G~~Q+UiHAMHdH6ISo~HnoKYg#s&q1NDWPu!9cJ(q"
    "zB9xQ>Ixc#GJA(392<HqU+jw4zQ`FA*rcz}5h@ht?AjTN45uI>4uU+!m44a!BK*7zGX?b<7-b%Z^0BambLt+@A36DI-@(!cqanYP"
    "{0$!FBCt(^_9T$qXry70O51-gn7jFYGW+i?WRh?SH{y4Qhfj`C9mM)O28ZyE9>DUc@`rRjhE$Y2xn;{FdAeSR+@b0zh%Nd1^B{VF"
    "72AXj<^K!91(S4%`YYfy8GAALzMiAu5c*>8x?xS11{Bm3`SI5Rq>Ha%aMoj3QOu#mv3!Mx^IhNJ^XKz6mbbH+DTyviTz@AuD-_M@"
    "dSYqtd?G%n70AUWHJFFupQ(|K%+YWpbH_0^pz7-?A<BU8W*;6CWK@{=kO?IwdQu!E6zr3oV6*LS^ueB)fA1M|W9)Az)ku#vV6**W"
    "{}DZZ<PhqA^Ylr|E%XA9pJW9gsfT)@|2v7M;k_e1loMobZUe>CAiy@sIBdqxh8iW7;^?&w(r3W*0;+oa(3d}bR)@ii&x+uf&AuLl"
    "_ygAKLR1zp*AeSQ>Im{;jHWYn)@4>IH0CVz&_iD8<E|V9Q9`m%9^)VA_r-kAD7T{_3q@xMz?AT##I+zq0r_PO2KTLm-_e`}93cY&"
    "Qi5j6pgXKJ<o{8sk4ZBN%_0n)j#Qf~$V35VU2dlc!-c9(oUL{7iQ@CA(Vqv8Cdvrr?vw12MEHOvD6JB(oKx_V)6QQt6*o^`AqR5s"
    "&ZLAij$HVS9GO_v`GD18L`%Z$u8IahvoMNo1sI_elu<cZ4hcLp^BtNLfm{qb3VHg>S`PovGej1KGR(vaJ{m|LP@8lKio1>mLj>xH"
    "&p!udRDc&x5R`0_VB6O0bd7<PnZ;Y@c+l?+|A{RT9E<Fe@#GzJ-+U6pqMuq9I{*DW2?Fo8C7t4cG251%Fa)I0C1=?}mneB~AZg!i"
    "D*hauV2Sodpzs9<fl-p@GZqWtV;+aGGY1#wj&<woPbyYmM5#!7D&pnR2O1YRZi$TS0n;g1C#5m+o>gBXJ6`<KNMYLw$qBcs)~H~d"
    "Ui??x1srb(H4zX3QGl9JY%R~U&zj*I`|b~^0MW(KL#RxtW%<ID35i@xWh1B71qez*Q9^dt(n)hM9hu=wB)GkccflqKrK0>nN4P*E"
    "!3$s!z;j_#HWYl(VhkclQZuG+z)oSe9+Lx11~{C%0<iURE1&`K0*5_+&H?gsEK$3uPvtZ#)QAEP=jXrU`2YFOzHwq4`eFz32WG8h"
    "(1{fbbRra)h-IHllH2l0x!1(dvuKf(l&1rIsFwLxO)4ljEBH)o_wTB?hMrTU2`BVX?9pr@?w6_0+=S#UgCQy&H!OWCywOocV*~V}"
    "rXes~?`V%hmIZ1n{Kc?RzhR{gBSp5ZJURURbM8R#U;Hr!GypIUu$gV00F_<gmrYNNxrS<h15_XUX*W#jiog43@Ubug79tgv^d9q@"
    "hgd<gd&YeZQhX`h$Y;QKJ_q+`@UD<}EdEfhVHeXQlp)bZ?u%)LKXYc_Yp!_0*;034vSDSqOQTl`(vd?UA;yr8tgG+`Yz{2NyV0+p"
    "%32U5)bk;$UfoZ{Q?h6+c$*;08x@JOwOIbjStFNlqVnHp^=Dad&93qM%P;RdA!1DTcZ;GV3w(uF5Fs56ghfQbQ-hW}u~=u$)B(W!"
    "re?!tff*q_uqDjqXW-e05%6EsXF<*YcjRA1KaY)-nADk`ktQtjmcsMgkI1P-!JIP@vNM4#<N^7hTCwP|Y-L=9vXbNHjz5}7q5f16"
    "YIvapGxf=!Uq`;@Rkax!v@68zby9qLFjQMdk7y9cqg<d5kzvZmg^xZMdMR)S$``mW_=k&3nkXeun~%WMzly#qY#X%}F|BN&d}h`*"
    "=0liqR0+!=cIIbsPiqQgfEY+SPKb>da>MkpaaF9uAy6y0dru8+Y%f-vBX|w@!bxPsjy|LiPtq}$a26Iiy23+eGG+w5J?v_hT7usM"
    "uW`1QKceJVx%>)!pH0)Ud|KT=*KmS4J?N;KI%7>!m%WXmDuSq$0e_xND-V{^O<%!g=|Wm64s;P417MnTDrx)0SpoNr%;#Ty*oVu;"
    "BW8l)V4*+pG)q7!$L0|g#&-+^;tbK1guDW5gRrQVpy%%-8>WRG%kqkNe!3V8=GJ+QA_zT;ym!oQ4<F#cy6K|ZP4@mKzlnoaY{Fv4"
    "1&?PVzT@Fn6`vKXJHE5Ca@f2(FmVB4!OS4Sm^k_xXJ$Z!9`bQ-=rASwiS<Zrk%SosXfN~l>+8{p+gzZe|5ki~X2GY#!W5_nQ$tC#"
    "Si-T`Mmd2_8Z|@@vN!f?>NOe|2~}V>;L}s~R<d#DN4R6%b)eiS-!Ij*l5Gud12>C%Gs+p_dA0Xmw7#5D=L~jr{#b2r%4H)!SA-lU"
    "Urch*2isX_@Ubf8e%M08KG-I0(_ue*HbF}c2|=db4K4C6yd$<evNhltpP+!|SZfv|dorCel11*rUAOjZupNHC9)6RBk^rQ3emV0F"
    "(oFveiNvlqeU(?tI>J;dUE9&u`1tclSAl125`nu7#;sEN7oz?hgtO#3^X-cXlOXVJB0nNJgc=Mgt%zAf^@BlFwNjVAH4*a>smWRH"
    "pl;{Ka)^E`TCw~7K>*y(?9ZfFFXjN5{JI#BcyGw50K3YCvH+In<<_)IIQoXRAtLF^TnGmx8xFzz=xH%wYPEsUuziBB8Bs77)Hu(7"
    "|Ba)tMb?eB({wr(Q?VG*CSedo&SX&A@AGrtW$pI<&w68xg1bx%#G0hy!eW{mink>ZhNw4iJX(K2pCc3~U2o_auf6$uB*jLc@*+8Q"
    "A!L#loPsaizy>Q2auOo|kq}KL_4|d}Nv|sv*3>QRiito9Vm+t7KyV`zgXQRine;g{8sxH#W26WGmQ%+_D9H+X!Qre7aGmcOS%kI?"
    "W*WrlWGw#<TR$?`_@WybamYJJ2K7IjCiig%hn9scepEd=F8$-3nw{HJkjg`=hxTy(OZ1i)GUZdUMR>^_>wAZ(F!y)hyN=2k9|XND"
    "n^o4?EHQ~(TlLNmrrWT4h=qX?ZQRLw&mw+pKtx5Kpm0-k(DuJd8+%>C&My_7byo9P)P&9h9?jo`-NNjX_x6Xmv{@~UwLWv<Nh5aV"
    "2%I?1#*A{cLBGW35RbtaWE>7&uxA_E>~MuM{Kdk91wAl1;#hEO-oHxsD@=;ds#MMW9DdB3&7DPW?C9;Q=(hFM1@6rmm2BDk!w&jp"
    "`#8Z}pU#7?3y4@nWX$yEEa<gK$_`Sm#a8GkBJuT^VV!34mj|^!<VeZG8^>_!=RYMLDBs=<Tr)|-!%V<>h1KA(`xMDAO7-uO_+&G`"
    "<J?Ghp;H!m(GasCp)MOn?TkI=Ed?2FP+s1f8I^fnBD(##`Z96R^LeojAk^2OA?|kvy=Ko&lZ5}}-fed9V@p7G8<)oxSK-jhgGA^z"
    "AHzuSf--jh<+6RG=1R^f)3+;BUO%^=lN}{mC?!&DD<)+fw{3<1wKZ$lX|$t0jyu9`6{L-A-REqI^Em-Pd}53$ylnwI#Eto<gdX;B"
    "**ue<+Ks#N6zg)GrbeK}KTyIn;Z#I@Q~9%yC3gN}^@Tcn{H>!lr4Q-NLVZ5YF7;aS0kV??&{E%#-zUHMoOm4m3S#`b1j}7NW2+zK"
    "aqgow{7^AWfXU-48WS8(PXLeLd)^9?0~t~lrPiMXK}2()sxaLFiogf_D<GEeZgJL%q?N?EOXPkSOy6WK(Uf1IBJfu%A!KSFirB4L"
    "c!re!w9#w0v+)-%>%|GmYk@w!ipUUHR-uc)5&(-nlmR@d$DjWMsrds>zZ)(PmVflV;y*k%Z+j{4tjM9&p6oVp0=poB{K>zCZ`B0F"
    "FFC_eC`<C~XSb>5&NcL9l8iNr`F1Ic^wPLY{ldfqF{oOl)cK_dL2>op$A}88If^pVex5?mkdTqbFJ=t{<9~Bh93!3j<wtS*;cuY$"
    "@$<jmS6E+RiUK;d4^*O2!rR>+Ja?#`nPW_wu%h$P0s0>kK1y;ze*M3E(urz1B)5XCYSU)AOpQdz&_0G{V>CoTi;lfRcr2mlI&y|n"
    "57glgGQ>f_j4fN@R2&SNXHGzrQp7~^sqwP$Et&8RoF(DO-l5wCP*fwo92)W!nwtdp;X&4Ztlh2>e{oRV8t$9FywCAu3Bi{Ke+K#3"
    "%+gAQjy3DBqU|u&SVT2#7KORRhBc7xrggW>KJv9UgRLUCa31F%S}Mmkt7&&$l!sRd8JviUMB~T25*OlO@T@wttY2pn4@2c02FA>("
    "PL%g2s+)aO_{GUe-ik<C&kJ%HRQ`{omE{ZVucbR(Lw74%H4*^W)<4+=+8R9lkAaCs;^{Rp9kc?i7pb9T!@2~LnGk&3Ccv`1HGzi8"
    "YN=?=a}T4s$vnXx#0%Vl#8-pibg}nn>kW!bdZ}@ld%~y8=8DC~Rpv4H%MNXR&3;^8JD-iDkKmoi#E^_CU@@aC-4HB0ikl<KB9Ne?"
    "#5{$!>u5GYzn6XE0tQMxfMY}4X~D5h6xwefNkQ-K6B>7>zAn8uG|+CvM?#wufM6i(KT+K78#`HVL^h1nn3_#=H#hJfWpa<`g0aU4"
    "Nl#kKz;U9M$q!p<5EnVFv;d{W<OoZXTmo^>i~c~*4{%r-k5G}9eon<gNz;e<7J%<14Rl%yAw`DFW#AFb)aH|e0<(2J7;Q8EC_foM"
    "@GE&MndJe9<bt)@bTEy}tF=Fm@AOaTg51j^DF4?}6NKpeU)faRh8{VJ9lyfByOx*jSO7Nw$?AcT%Ne>J((lwo9D*q0-4G8)DN{Go"
    "-7I5>1g3XFB5fqpi`Z}24;R`yXoTwesKILa)3Mb@R;G>L!?%O%SO41I4@b#fnHk>t1JDR|WCqlSbZbGYcMxi9TWAY9&xCQ`8YL-Z"
    "bnh_s>CrH%Inh=y22KeMoW9h@!9Niki9=MIo|niCzX~xT{x=|G6~;f1Kjdg*CXf8oGOfnbhxo&0Bfd}Vcv(vLk#^D;^vGwch*wJs"
    "5W{#M$pP?9SB%;5eI^u*<!Y`X8;uTo^is@5W_oNlCo7A_Z5*ZqB|Pm6;m&}WQy{e=(U3}VClZruO(od>$O`nsjas_;7B;s<j8y_+"
    "9+8kJ$)|P`#w2YQGtm$geKAk?fhc#0Ee`du0Hy)Zl>+G#9jE>7e|OS3F$*p1pOwdH-T*AvP?mvJl9^pY4)OEZ!^QXu>K_h=GY(OB"
    "nwv2b4`k#65FVgG(j2t>M<?kJ)fOB*3yFmJ0f;A1J^O*@gzW}L9GXG$T=<0GJ|RSy6-jT7c_?EvmzD+~omAe;c`m&<;99N(O!@PS"
    "gWqFAE$K$5D|7)0e?CF-B`;vUa}|pbFcP`mQ6nrXboBaEg!-5$Ro~^zCTNojexn@2n6=aFEH^7;A4QOiECKPrk|<?fD48{Nayhgz"
    "X49iJ?V%#4a1RtNItJlxg}KZ~)0C>gV41>EXWj58ZaG_#@dVxzeB2Q_YxV<e3{_D5`ncj;I^_47^Ak=U7TsY>B*7zqxf*4){>HAT"
    "|4k)A79#XB0L^UFlE5(ZdQcmS-5{#L<{^ucu0ItC{B@cSE5T%g!CrVGpcCV7o-9N_jN4U^23*9mIXWwnT>_ZT9VyME>Lz9jcOh~@"
    "DG)%K-yS<!AOaWh|MazRgnm;*0z#`eur*Euv}&>7eKg0g2^uOytoL7PVzX@9r1eQ;LbZo&_>FGsGVGOPh7K>xfeWUWtO6n!r<Ti#"
    "TBAakVYW^@EiypFc@EX#1n18((x$araIiwk3j*bowik$`xW;6UhlK(l_x6e8Djsz-`|I>$=Bc?p@pAFWV7V5_k)uTs<@#U@GOTjj"
    "QxvLqkIHH|KAz3wl~Tbg!T%^}2!2>;TRqW-MQNPmw%MC12O17tX=2MFDxbGxTWI2W%eEgTPh(bdOY0yRk_j%|P#@MwYMyJBu-5|C"
    "ujXM2Rnrfjk~A_&=QD1Zi2yJO@5@dzuIWiF3CNdCFlj0FJP6YwUnjLz5@-*^jy&hfV!g73Dna~WHStd5u85c=7w6r@q=TyQk2o$4"
    "W*XChm;NC=ya4?kB)B1eMhNOlThSjcv@OBeLSsirb$y~)ADtG-{6dZV^WO-joGI7~H954*6H2s8wJSP_mqoI-=Qb_(yDlXf70KsQ"
    "W5=()F4rP4m3H;z%O@AOU;&r-UxN&!FZ!iz;A}5Q-H3aS0*kTugP2}r*3)eM=fM+}!ZRJfLVF3IQ<#7p%wLVk{E{%{oxmU34X=_j"
    "o8=C&OB__69?IV)^(=$_z-duWTcpAZ-naWi@#^Hd;)|^bpe|s`$d{TPHgWVX5a=Gh|9dc&P_araUi7B199f7xFvO=qz7rIZDkml|"
    "kUXIvt_MSuNoL{@T5RZP!TBl&E}8zwiNtX;UzL>W$mT#!Dr7#q0fF;IeND7dTIz+PWnyM+(V6WwOtd)&*fvl<c=T8vKgj6F)Lo+p"
    "x#a2bLzMz8{R~Vs+#mGhi7LA=|J%pG+;`__@r}uf0I-t;Hk8~G-c4VotlwE%&0z#CwITn-;OI)WSZa(`?qsZ}C_xS(!NpneL2q9P"
    "@I=AfQ7t)r1d&hzC(2kE<ot6OHv>#`G9l0GJ}Zq;Ry;}p=tE|Uj<=0E1fn}REcN8>Hw0sufZs&&z;HUen^iOgXVH3KQ0t}az3X4_"
    "&X}QXCq6~s%_)-J-$4+hY2~Kco1<BJB`B*mf9$Iey+<FR&eCH~sJ3_X2l`oavw24x37p-IIbsUr8Zw4vHtDL_mB4VNs}u=)dX(qa"
    "=m+Na={m91hMt4cN;!!#v8~K>9w#rlMI4q~iW+UXpZ`V#Kgd-fkxzq|nNTes!M}7c1B%kDqmfO~TyqL5gzFfmWB+KS5ln>!CP<av"
    "{Ya9EhXkO=4;ZGX*3Yb9rcJGz3^FVOQ>2`)>UX)mM1q)CAOL)_9a6Mr2t8B2k2+i_O&EC5!0gB<8+y%sfh^dt{eCm<#xuXoU#2q>"
    "mO%UK!rag_#xa=&xq_xlR~o9L3H*uZSR7vK0ntMiVp+69GDDmsTcAyqi3;xj<mW$pLiQ<bgQ$dhM9KPr#RlE25ly0^D!L)&wTNz9"
    ">u5tVoXM$tk=k2BhZK85$0Gi1<beBBOD#wn3ma^q>Xig*x<`Hk-D`5!x{|=bTsndHFVb+z67^oya7>G$Ht!75RG1!cZg`}0X<Bl@"
    "0tA}n*=Cn`f)u6pLlXXyZNgxuNPC_)YPj&w!+M<1UJ{jA{4k|tG`LyFe-Zh9Pg8H+SgoIhjp5+b@VrC~;&#K96#lHNC-g@%2*BsF"
    "N%{J<DifKFw{3X@h3y|$kAADww9509y~#cMBMEJNk^4d~^1MSD&OygaIxE_T);{Iqwhrq$6Aqt3(vR5M#C)#1!&8!koL|fg1@n}Z"
    "8Y!$(K-|~tP2kqvK|7<|rc7=J8b<Y0E2Rc>aFy}pzYo1brJm*O+070Sa&*<+%#Kt$kYO77;xupY#e)Pgj{BAQ&n;w2F}s4fnDQz~"
    "E8_wS2=1b^@!J{7LezY6m`&ne2)VGN3}@j*{DbJbjC=M=6WV_qXCwf@(#H^f4uyZbND&kLr34DGjY7+q`w#edu96E8fZymYAw<uk"
    "XldNi16PWD)W~>N*|xRnO$QZUCI1_mJ>F#?9Z!@XTG(s?PY{~<)Us5&oBB>{{EFswZJ*6hPjFJ4qj_Z}@4AL@wh2*z6!IA?>lAVt"
    "`>k?(NNX3@0&Gz5YL~>VtW0kQdZuWrpoWo$?6D7Sk9(itnIiShoJP_fHN>|1P&HaXPwqR$tb4mhmTzQG)0u&J1rBVvT`)JJ><E*8"
    "aj@l%T1W(YLg5BH=Lr^bwLmUTE=XXLqSKC_VXsG<?jd1iwK%^Tqtaj8_}MaIPgmDWAUNd{GmAo6wXL<t!noVU?PNH93*t>e=t<5U"
    "R?rPQG`OcbvGvq;m)%No<_LQx$cyx2rlX`k(BMn8vYb2pmgt=6n3!`ceH+-NS>jy|nr%^_64}88nnM!+7&dB#GYKqUvWf>-6XkkF"
    "X>#{e7ds6^3XFrw&^sPvoHD4-B-!%kknH5(coNz-A4BG0?gwzLh@XK`0sgKM=u|KzyIam=Sq=q(TK0TgXwvjr&3KBSo<SLIxFJ;-"
    "M{La~2<E0_Ct1kF(xBscG<($~Gq{OU1rgM;(HnN^Zs=HeA`UC3Q09l$_?|Yr5&I>1Y>M?eWk5B2d53aSI#K$CS^7lc#)ZO>g(3;4"
    ")ZHPsT7ucfoyUYzS}0la9psud2zt^=RBRDdq&7W*+9{K{vH2jwMpewbdGtc<&Jr?wiz4j?2c4y>ulvNp?+a)K_?sJjp}HjBg97k("
    "*+VQ3K`uwiNeQ84s}y%o!mYHoUS|@4EgQgf5kd$uNOvwD{GQ^5xu>(43Bq;$kbY|hGfy&S^JY>uQHk^dKsXb#+|t+F>F;ubuGV-)"
    ")7=~;Wn?JOagxyo&XQwN$FNI%J^^+Q><A0$A}RD?GGtBZyls(?EzBzirScp+3&@Or{#l3QSs>+Wv1)2jOda1VC;jwW@Xu0^d9&0V"
    "y33Q$(eXp5cQ*TYhpT_M<>Z5(lhiy`4>Fq@giUf*{sMF+uR(&d4HhqONv;Qe=`1tL>ukTH0bfV<mVeeg+5saBI3WcnN;-w#Y1{WI"
    "Tn$@13E}=Ahj6Xp8jm<nPE^-&Snss(R84L7jo#ylt<Op3Damo-WKsiE4x16E)D$-r+q@5Oi|L@A9y<{J$lP-i;L8HY!SJc#2gwDT"
    "wVaPLV0GQ5wON4QA&VwQgWaa3h{--mnu+m3xI>+oy%rouG(AT{QrR1@$~9b;DYn6hC#)dlp><^oP#*LNl17FH)0nn!f`~~=6#rH@"
    "L3eW)%-!WVLmDDZ0CtWT@p~s3hcOU{7VKCd2OgrGPeI`-ozc?CLs!~VHDpb(SV3z1BCeFRRee>`IxV+OI>PWto#G2<rX?d8C7IdQ"
    "pgG5b{4=Rz(aC!zpWBQk!bBsyxJou`IF=|#5=wcPWYgIO5~ob#E|;O##Mw<E6LNOZ73;)N)L5Vhx&s^Yh6D-$u<1HAFCgpr4q_Bq"
    "1|qz5I4FI}J}~#a9IPvOlK>i@2P(q4nU;qdX=)sPm;)Iy!vNYfV#e{!nMr9*sAUq+2En28s5r3L?EZyH1e!v~|Msv4B|i>_AJ~ol"
    "Q{ZYKr$zJ^4)6!Ns2x;Leh@vblC6!<KhEwpIKk}i;);or1vD6TeVxMz4X0}3DaZ-~?_eBS%S<S!E=v`2N9RC-Q(NwEN-Oy{@}R`S"
    "zHj9p0i%1c3Vhg&Qm719wIbed2z7iEqEHDJtX~1PYo<7nPlw^6I;o*lPjn#oE!xo|wUO`)I!oQYA%2`1YmF4tl%S<uR&AxVncQag"
    "fTD;#=uiYHc#J@sSyTC(KMWh;ABA}rkHNF^5U{MIZKwyt0hSSD=3410vF~ep;Z`fDb4P*^;j{aBaISIKLSZZ)z5&PjHmhtu4i~gL"
    "5j-`2lj1RM!@xM))iwq6OQOaG2Vrj*7IT8nnkkG8r8V%7WM9aK<T1ZE0~yegd0j*eoXE}s=DdI6P8=ocy1{le;8|46`kIalW2H<9"
    ">TQN;#(w-R5#Z^{4Gu;0r&M$SkjmGl>>VI1VxRYF|7g(<6rX$z@FFt|3PZBi+JQba3(ZgWSW9@&Ifv^EbK`e)@nhc}FZ4tF9p+jy"
    "T+3;YYvsK8mzl@`PIiXOl(~pdW=!uoqySod#tdpL{i5U86DuJP<Ab|3OO5Tcqp<jUd8bWc1v=|YNC91OzV&kZJ<6cvAoBpd4h>b2"
    "5(&*DQT-Ishgq#LL%0GiIe{VkngUA}Er><E&c>|<eDTkVkH-*@{#?ZV6NENQFmig2^`Y+@y1_)49^E!#!2%ZlN-HUL`|>!(+nFrU"
    ">b(YxS`M2M&edx^D$LBR4s0ODTi6X1EgD3YRwg)AJJ5g<pcoOpnM5K<QIY&jw><*#CU3Gk%pr#nftPH=k&@Z%<M0$zSe-s%wnX=+"
    "#K>abq$rg~=++#%`KD04oBvRpDX{X2_!0Z>LaG<4;cz?zSK93v=j2XCH<)X%pPpH2SG%t~&!V@7E<#Sff!7f9v{Js2zLAeDkfPsY"
    "&8Y#3gp;$IJZ1RMzU^-o1Q9kjM-YRvPd(i+TmbKeig}sjVK7-uto`OBfQMRv!wW1K@ihj1WGQ}?4Q`-Wr_lj0y43XW4~BAvFas<^"
    "43XlP<kmS@;u4qz>b03aYJ8-*j_{zSGteh7i&vrCw2jk6y;GRAOXz#X1+0WPm6GoIRoXPR0I4MxKnQt1JObWq*-l%8EIOr^e50>("
    "%(X58HAki3<2cB3k~_o>&`iAatWT^OCvY;~l;q4P4T{;!JosKRI*#_mr`kO0Us^d~RS6?mIvGqVeFl`~woNq=th5KQ>YJ;yAy|r&"
    "qswSV%Bcn#oe8e@bVSa&;e!I%443x!=lJ{wg29kqfTc^)3&QBts9G%anZfn^lM~fEC^+JeXC$7-u}0Ga1g<|<pES1gYdk_&m^d#&"
    "<x9++KAg<i<eJ2(RV~@o!>%Enu;4rqzY=iBnx|AsjTiSE{mwA-@ptkDz$}C9EFHl&SpkNuluj4wiQ$A~LmH2(1ln8skeybO283&T"
    "-;i5Y-2CI~8QqyyP<8@cRFk&{P|PMo%7=Xp;V7sFV+>O~ssxO^292M_M&_v$BZ8V-uzn09_cy7hmt?)sS~VJ^w`Q}dCi7t^BtWfZ"
    "e)ohrKxTh|H;GPS2{4ruiD?t6Yp9nysVB%b{f>h)Z*s0Y%&(~H97V}AW5z^zQcp+q40SoNwSuU!VS<?p%Pa1|Kq@>Pjv=PM)W)C}"
    "4$xmc2Bn5Tt^)@60@%D!xc4)I`FYoW7@`4~j7j}w^&;`YZ1fNuKn+T!7M#+!RAPN;rB+l5brE!2Ds8jHgivv0lmRP_K@>4yOf=QJ"
    "neAN6+UACRgZhRlHBzFdosOJ0i1)P8!mlNjdV*Yoxqo6+7O_}>k_n6DH2rx`o=8%Mvszckr$_5J`_-~&5*$2^w=7Z~y?iPhF{+^o"
    "z&>kr>nF5ZWtUq+A+gTU8h{L`451z7PIo!vVW`FI**|bpHqui#wKi+)p#$LXf5(BSjC`63#XDKnP)k*m%NjU9f))tW#uLQ_Hk!Jt"
    "1x2H9o;3nv`iiU@@zi|Q@;dLJ8CpXAg+Am+9fLlS!03YR4_o$hqz`~~F54*dsB~|Y(4}fxISv4$p^D}<%9VBvWot*_Wz#%Y&XB?="
    "D%$ZQfB0G^V+MhbVoOV!evIraz<LQd(4Y(E18Vy<lt~1^nWdA7I+QRZ!|}^$j2mfPGC<Sh-GN3$*{129m`vq}!o(VN)$^1_p_;Aw"
    "4p>n%`%Zp|PqK8HJ1ECw5_i3T&p}?yNtGP-nh!5mOf@z>UxrF7AOs9yO+<RcqmMS-B6J!JDMJk)J=uXCuyw!_KtGY{Ze0=vqp0`w"
    "TCPf(k&b1h59Z0{V<BO5ZZ#yl^ET)_i$)5tDN@<1E0Ns_YyV9T1zQDmWDfsTShQPifdLZ90g1=~G=DGbg;%|`$4!MKyZ6I;>$qls"
    "*yaygu8;nw7K6HxtRTrW0LZZ)Si?l8>a%eM{7QfvjT&Tg0ik|pKujH^L<!_%I6cizjyT=Vi|a$1o83?djjO?o3d1j(=%KKOU}Cj$"
    "OCBd`DjW@Q3l7+fG=iqCVW&_Vg<8*7TB2iu$Udp2D!z>AqbhaWU6X(RA4z%x>B{Z6=(w8`-WHDa3YHn0NGJ0j>oM{MQ0=}3NX$_}"
    "02;_xWthK3nFGxE=grE6ID=4v^&<H$v?O&^uMlfzK{%?~KwARVwb5xu^B*;GTkMPaaTSc=WQ)&amkxotmpo75BVe4`6->?-=?WN="
    "TO3f{UEoD#mq!RlJ%!B>m+bd7p@QDZH2@;>0M~<jDHvd(@hQ}r&-$l_&~v}&@q9<iS+i3Y35OdAe$dRpNkf+ePB5P)qMC}kg9KA7"
    "O9k{QYba#DQU%8u-y4Ty&OrVSi}^cUC72RS#P})3@xTCI-_gy0DoYCDt^1VuUw@&9Ev^Ol3{?K*(8=Qpk(K2fvhMc=-_Y2&iWAv9"
    "iah*o#Nr*L10~a<Y6+^1IRsP^R{h#j0@3&@K<{y4a7UNL8O@|wHrR3@Tq;82z-7rtEa+~>92OA1<O^@xI?Cw-nBdQXo%<4aCd!@F"
    "MUY+1byPj1Vvnd!kedXiHZj1Xb*{gR9S7RRt-Va_{QJWBb~F(p%6elQTioPhNY&yi(s1ws*s`EFkCkcG4Cj(GaP215bG7oGZ2WJQ"
    "v_4e_NvOdY?8B5tsUkS_XLkEwhzT(|f>hxMhZa%jc%xXI@R|S%Wi@74R0g0wSB`a;=we(40%88JoHSh|sR}7Lxu}cj)@lS{(#2?>"
    ")4iTVvsjg61I(AF0Up<e)bY^{{g$+92ej4e!6dHf!C`jVkKm;ZZL@TSJefS*TQUnY2nGl5o$bXOR0c?S%hvOuR8H1jlq_aLzG2OD"
    "7>h#$|7wJ{S&8qkGsq|xh;#`yOg-gN%#Qok-ayW)a}ARMdD6n-6$j8DQa)NgB=biJNoB8hP<^U{;iY<;VjEry$gF@npp3=xMS32?"
    "a1NG8TQ*e?!k{`T2<u_DK*Dg<ptU&(;BC)Wo}fOd#0JJ>gE<PIYl|~{BOxPlI>Gj1iqhIn$i~G4kD=&Dzs<8ViF=^)pla^dCrY66"
    "0N5ylId&oO=xXDHL{qHW699t*$v855@ku3gxS7=q2_)BZwq;<s2a`0}q6uM--y10ze8#aWp=`hQ%bMvkGOsJdnzM=t*m1-l__fh|"
    "fI|a$18`UkJ8w*E!CsseDCkfp4|%$O+-OXk(7LWU%3z8h&uy@q`h)T1)TClp7DMwUI-53gIhZinPD>e{KX-PqJ`-j{&5Q!%=f4&9"
    "YzN&fgyYD{EIH-+K8N}dq1!+J>qJ(jcsH3113@Y~>mB!iYpatBzT_rYXOrIso}EaG)S;yQL&C-pj^N2=i7u$U@UenY-g402*8^5n"
    "`p%X1(e$f45@Heob0p^iF(}DC=~eXezhd25!$FgF>5>*`Ykpz^pn;Z9A;}2=+mK8{KTwR2j3j@ND6~-Hp(Rk>+c*?ug$PSYh??RD"
    "q!e5n&RFP&Z)}-=qp;9{fcw+^a3cA8S)8Gv@}BavNE%qgAq_a*1Jvsx&u<Akqj*vy86)cX%Anu8MU3W=nJ+;DCv3J*Smi|h)RsFV"
    "ke@C2wZTD-Gf&BNsU5XLb?T@67hm1>r^d<k84gxIa2KyqxYAl%W!Qxi>H%*!LdG_>?j+SeC{~K9O!HCpzPM%4h4t5JLsRqvk#|io"
    "wWAoGK^n}ETj?_B?3!%{3h*S7AVvIKYa&yemVXMLPK;ZWngesO=0a;W+ulk7-CAN;ndGMm!NW%co`F=)z|ofO4y_llC&lCZL32(5"
    "fUA0a%<35R3vR5V#T(Z>>Lg7d00m&>z{d=E0@+I;`qJ0bLNU>akUz5aKc;5LnLc5c)fm_?ax?!#bAm!dX8yUI0;XFsxqt*m(_%=%"
    "AOtx`PyNk0v1#662eb~)aS{B9#TdB6Y#OM$kGuhkF_8!W4;=AWH!}}ws91`;Vu;Y|HBhG&57xiX7OM8?JHtQ`^WX+phwO*Mp7Gp6"
    "cTxJ$Z8*jiH&gwVF}a|I9u$HI3?lpy7n4xA(oSTE$;_M}i!G5$9<Q>Fi+iXMVdH(x9d-H6P6XD9f(PLo;Db5?;RdTH#EiPQ5k@K}"
    "vz>2}0k0S@lW&W$gigGIK#MpLRYR+|Z#Migz7V%%5x!cBp9{015pghxEo=kpwlOkuTc$v2BbFp<M3aVqSTE&XP`iNb@MB<8vTegm"
    "6Ukr4XEP2QC00>b&F}<w!8;M9FOpr&?R-PaVi3ER)At>40B=!poRPMF;OGP$tRT&uqw}&9I2o;zjvM`i`#`$-6D)ljYz7JNctG!?"
    "$@Zy=T&_&i+H7NI8r|dGv}kKG9cqJ8q;%uLq=&`|Agon1-Dd5zU3qL*fg{BwLy-B5sf>>kzTUh?Q?^0naODisly!V}6YU6zS-3KA"
    "&SCINqoJ9UStNfFsPpR(?oGaYL%T)@-=bva76{i5rt^l6@F5A)VQQircrcC>fI0sBcfexFt0KzFwmD}Yi`1D~xN72Bt;h0RDnE?("
    "ieM=R=$IJPLR^6vj;;#Qqbi=tf-~57vyP7rbW99I-!X>TOK0Nm9s_a#A9WInrfy@Yl8L)~VM>s3e5fbdet8%g$zMo`0{hkGjS_$e"
    "WIO;Ku-k;<(Ix`wBneE;Hy&Srxl%eA^-f8Bbt>ZguNcDq&U}`Ixy;q#oDtxHM32u}e*Tx0iO>rkJ~943|9SoSPh<>fheH;I65Axi"
    "?OmCf_T2YNcY7w9(_t+10eN@+=#B|VG}bntk+Q|}2PO7!<*QM%zR{rR6YAerXn$ke0Gkp)=4(kU5OxOmJ*dz_!!r$UvKQlt6UQ4T"
    "yjGG11|6t4?Ep+luWg2!Nnprq9l2fJ8v)+v<tJQy&uEPq3x{X{T_g~ES`856Fl~$|b=XF*6Uu89F$V9%|A55;VJQUCm)jc3KfLZw"
    "&;k$vE0Q&kmAtVdowi!NdWoR*8P`q&FdsxoHX&*}yEQF`&k$$_l)Ay}1j&ec$^(-5xp*&>_0KDFodT?VjM?tNw1m5*5ZJq@itvkd"
    "(-n#REDdBDDkTxWrcxV<BRb=Jg$*d<U)V55C)tc76Y5anVHRCt6EvjyQXH8mJ@7=YbV7w4H5NLEm(J8o<_(UMGff@XuNRgGIUe!k"
    ";)KNhnNhrFM3;1-$T$X}gV@^~4{{@#`|{x{>4$nhRk3WqrZYhha-x9=H}K(jBSN6m<Wj~`-30Q!^Dz1Ck$kr@=r@$_v;_1iauBxO"
    "IgXkakxiRuxqSNh|MrGrechBf6De~dYUGb#yKoFi{8Ui5WJ*HMo^3J>&VY|30-cJAMXRZL(M(3Z^GiPAX3WWYq_!E(CGtK<hLoeN"
    ">5y{wUR_I5G%E_#ZtLCN=&{{ckyIWqG^fz(r$z8blgmy+VYn1@md@~&)5qFF#G^#8@hkODSXgKV(;p~+Cc5gw)RNTx&<JoQJ0@Sv"
    "fw(pB>R>1#^p(z1nX%?jL7NgbpqP#VQDIHXQ&6r%hg{Cm=z_O~7(h3qBT(nhLNhT9a`kqGXBVC9VW#DU!QzyLu9&Vb1$=aHM}iA$"
    "LKGfi!rs4S+5VN8skslYAq-?thy%C}hoI0H6ZKKSD1f6+W~u=q2DF&fiB`fir0Jkc!k{dkNQ-+wjZbSL?E=|_&Vq5pz51ZWZXniO"
    "=ub4!${k_}An5a-%$3-bqQWf3-gxJv^DltCp))|+6)K{1MQ}OXG$sTHCnexWyA7P^K#XTA@$O)y`o{r(iccYwYBqS2{Yz0x#a}g)"
    "!?&Ze_D5Uu9*Am>!{MXscsf4ZM#`3uz*Qbv7{rnQOOuVm&;NXx9K_)cKmP#_gO{fD|H;$ZoCk1@w~hbEpa1uQU-<7hW%1|^KmWf4"
    "&*<>;KX@4VRi0Eubl4h`pngt5oQT>Loe!=A;yQ2){DZp^R&tTZUBUJYs>Mm<t4aG5DiQ2Hx53;XkLEMTSy`apg;IyQS<5CI)?49s"
    "jSpSHb*mH@;9>kVxI)q9QAfwEfvd5eTg&5jNrGmTFLN3}EwE7V-9D+rVwFxi2Qq+}nH^NqR`L}0D?r|Muz!XeR1ToQXHZ^qhu}q1"
    "iS5E#k8q2G@@qJgNk>nsZ3;!x5h%XEkQ@hz#R^Gp4DzX@T0pJXQyT(<d7J-00yt<Bq5}_K+p@rY7-?CA<Bwh3&ch5);%NYxMk$Dy"
    "JOo0XPt1uIlIAgPCjm-5IPy>?f!%#nW48$><(*<!t9ir~D0QSMFW5(tLC_OzDvr+2&9xB8g9`9yBp^|!m1X6XxL%MP%Y0%#sI02}"
    "&*2sZ2A-p@TWG~lnC<wfmn+f&613V^6g#<)Plr(v(v1GGN-WLZVhJI}o&qi~*d+DNI=DvU)h(iVX3-w7ofFfgqA%_ZO{H_kURXkT"
    "M-obN#MLbqVTO}ewMbY*z=8&T6faq`JHG<1EFyFAK-VjJ3l|><CB8$!B1#YiQaSXWql(qS(aIyR_t6M|B86IbC6$%)+XNsrf#V%<"
    "5$HQ3&#Ods8GU7{)@X;*rk8FbfyDzV9K^+O@2gA`iJ%9(80Oxm#YrB>Otem!u>5NzsAD7FMy6(zaC*p+(f=_lt<YgF<Jgs*E^2bA"
    "VRST?ntUNV+|9_jX!T3^Pye=m{zD7K?AO?jLh`XL%v29t4i2nve>x$VE5JHsoeUcLVoeocEttSWcx*P1ACH1~qRJUMO6(UD20IY!"
    "K3^|R0$W&~ZzwDNoQY^h&&-Y12W9IMP~OF=bAmbi|JD;Bd^trG$3o05N?c3?$0A=$WG!6@@ji5z-oLXp_IdV*7m4}vFsgExLzi-_"
    "F?h}1A*o<mAeF<yj$>1)Pl6|1C@*O>tupCINKB}+ovuq@FLGEjvUiXD*@Q+_dy_9#U2s!Dj{I=^(V%%>QKS`A%AvjS-<o;(^4xD_"
    "^e=d(BO%^kAtVbdj6N=$AZkS_q_Wjain0wXIOS=9RLbBMEv*o0s0d5zCW#82xgc?#BO1OJvS7eT@q^XKT`UbO9F-1QuLDuqU7@xa"
    "3}sV31;Vf12DY77u5LqI;-JAZe{^tAhcN9RsZYwnM<D=K;bS-|a0E~Uh%LVhy8ttx_nj=7GFfqQaWmGS<m^AAw28#@z^#QsQYk!J"
    "gY{2=I{%(I4&c%AFB~s?c~D3JY3Ap@G?b@!tuuI=Si7cr&F!aFD;u(=I*MWJ!mGMTppyf`Y~ALDoomI7hnES*WCXYcmeKGK+Agi%"
    "i&o8XF|lsU*LstyL)vYWOl!44cK?2mbQ?46OvNM0Z2#lv<KoYNgq!x(k+%JhO8^z*%EzNEuk^z4-fu;#)CJ(T(T7dBA&#oo5m{mO"
    "!{vg_gWMUZBEoy`;{`zonuiL+<FEAtj>=lnjy{;cvr4hh5_rnPXy_&@AY`z8;49RL5g7VVfis{IJ4kzP4V#gzr%;gn`ET0R7!^Zw"
    "ZfIaAnfD@9^nw%GhDqz-NxlmeDbM^M;oRz7k{;WQQfRix$wT_$Xy5@lUobyBy0|`-ekkz~3}F6Z@yE}Q!iB_odoIHKow2y2A2r61"
    "M<OzT$N;2<_{{G#jPs}CA2?!t1eDjNf8`71DA1AX<)-_<Om(8A$O+n^1t$&b1(QOHj;NAT&AEbqoxh=#gjci{A+SZ%f(qGPyw{@$"
    "R5fy(aA1+Vj<-@rAjeKro>nBlLvyiKGK~uYH3v>fiK86k8hPcpV8hglC>li>oii!Z;>+woF869o)@<tr2TSvBnk7IJ2}~VbfLCeH"
    "{3|rIa>+m18(Oi#YR12oghhZCag<VJI)h)db&G}KP$My=#gAJw2lAKu#wds&>H?)nQv{!QcQ_pU<yAr(3Jk)}`Xn?0C=dR|9X&u+"
    "91IhI0^Tw|hpQ>X9hlNF`OL9>2hMKa<uuB<k9u|Y{W=vW7~j}4m#GABN5d7*j$f<db_vA}lz)y_YZXxj2y+KwtVOhBm5>LyZN3K}"
    "AA~9iWFqz476}g;2A;;=K#{`Qo06;H03YxbzFeX3MF*@A&A~$I^YZimX(>~eR{jgA%z_a~!PcwFj3xA4NApF0lA!y5h~43<h+X~X"
    "PRd2rTq7P~XxUO+g`aUibn0h+uKv&e<o~&q!?zul1@-6dn;$r(C}#(;=wM8a=Bb!Mq77OlQ&W2f9dTqTRUxNuv;z>FPcrPfGualP"
    "UjDSoLWGfekwf+daZd~oKHxhZmJ*OCMI98X4rjHA&1R@kKNC|D5(*zfHlIP2&Wt7BaouRjy1u8RcV#GiKK@47FswBiW2%MLTa%n9"
    "qPhspI0i-`C35~7g(`*cUhe)j1N6S3Zp2BZ2~jia8b#2e_LU^7ZdC8R$^m7HKea?12(d!e*+!6|tLFN9GojexjYu4M(k4L?j`vVD"
    "u*kwGqjoCNL-xfIBT$;;KWhrOhnkQvt{Mp)o(+z7zvX}gn>4tNSh!oeHcvy$qd!;#6U-*1hm722CYr!VG@7jX{kTx|OyYfQFhT?P"
    "MCZWY=Dj!KE8&E%WE7kYk^=QW<NAJw84jDaf18unCucWvhd3i=|0|bX!RpL91E;~}TYee>5`35`5hoRYu6{>@(wsU%{#GsK29yqM"
    "OvNkp^|Hzz#8LoMfBrilZIxbk-ORzepp81jAt&Ic5`<Go;09WV!#erbNmnrWs?o&s&Unu4l3&3t7(#7`z5sDLA~|Jj1a;PbE0dE&"
    "zTpFUEsxP&LkWu*)cWciak?|{=p%%n4x54fiVjqIR?kj?r<zC`Xp_S@E#gjfA9WD$d?AFe2?-%)7#e~?E;JtxsSxuxpKnH(3PgQw"
    "P(Nd8EE5ouAUDb`=e-X!ocYM*VOZ9}Ju_i7C#g=Bz4J2h$@OOVs{yi^;~p`*4X_MYgk+DtAezXBmdam&Bt6lry7{ci!HGunpW3l!"
    "W$wdFQ%ZR&K{Q5CXN-v%_bl(rE1}!XhKxLiqo$Bi=54{3`@?411hma|80R5uQ4i<M$ydQt4qm=QowX&+X$B1i4$Mnk7Kvi$nOTdb"
    "l57reYVSS0JJ}B+QoN9MdUAS0(V56~`m_dYXxWhKt!+Cmv#MCmSa_=ipScfD?0P<Y=8hL2fA+HO<vItmFMnk?>TtLKa_Jy6A9x$}"
    "!Va56lUm{{5cgR1;AsN8gC-=q;#XWF<RK`{BuO{9$RFpZmZ|n81;zZX-OjY*qV3A1Bby^+i>P<HL>5-g#Qc#xpGpD}p|n6zFFirO"
    "%KciI4Z(zAR~tO*_Uy@gmaaFI<$R4jcL5YUs6s*#+&Sy5<-%LXH~x*z;?p%TtwgM12`p+hgN9es^`R{(KxV|Uyi;5dMG!?zdXtWn"
    "SR#jrNRWs^unq@txo^NA;`R|?8aS?`?|gujd3yRxxG8I-ggAeWzDg{B`Bm!^wS;}Xk;F|>9(Fq80FY|1MJ&W^Y(#0cIxUdN_r_<q"
    "E<(3V-}>faMUbLIR7Id%baq{#v$6`JVW#&N$JGAnr0|L`&C0;XppjvwEqq#qnM|(?Sx(wYEoObl%Vz_jKBh&@lPGaa14)Z?{#jB{"
    "&pyM%_+Csmb_it1n%b`E4ZIMrEb`02RHvIlHuEUt9mmZ~Xl7jd(yC^GLLp5uD4Kz0CWY$z=CH>cU=y$$pDJKdrh6mXOuzX|x|JjH"
    "c_S`1ln%wj+vmzoOOT+_bZ$wIdx4E#ZI|SPUu*;Q-o(wm8;P1=fqXB%^$w%q4Iuc6;yhhj)0a>R|MI6Kog3z(XpdV?j1<d1=g)*n"
    "g(VuD3%!C;<jO4(IR*PR7yN4`@Rkp?1iSM%p@z8uObvKHj2cQjzN(QbZo_u)(S*UxR%B!#jh$lT$QQLQxVDrBYF|Q<O?|*5S5Lrl"
    "Wna5V?1bbJ|47@Vm;kHL$dOr{((TqcgT!Kj!Jfgx#$v}xO%C=q5=siHdJ<xytyWR~IQR6=>;?^YyHHIT2nRULLD9Gj2n}M6G+Z@c"
    "#j4Sae~!ROJWNBxzfIYeLNDeM#32U){*hS-1<j$iOyZDI@@Nv$?r~*_0sR_si*l-TmGp5krN2oA@jr$>B;{9=l#>)+qP*^GEli35"
    "I?XO7ij1f`C-Z?Y*YQvG%>}Va|Myp+ROAcPvg#FDf);8Hb$O#Fd?yhCX_7SW^gyL%a~uIO=CN|pz$l6nAQZz`n;loFnjsUdBG@lC"
    "%WJC)2sqf3`Bn)M@NXv05E)dF!>yCe2p~$I63ih{&W_V}VM5V-@1cL&R6R`-TE}(;gpko_Gi{e#Q1jMp>S`<_xXvytNMvoBy`ilg"
    "sSLoML!KsDQR%+l<mtw)5+NEBA)$?0#GGLbJQ}Q5d<{n%2@0VR=4;mmw6m!jR%_I3kYBVm(C08s>;bTk^_^uB$WiR~K>7``&V|Vp"
    "H_M>1@LFgaXH_HlUgVr84-f$;vc=fQwqRqF1M~$;b1a$d-KEea(Ytz>{(N@339i{<szrIeVwKUxbzeXJq8BB}Vmu>oOZ`H-O*lg+"
    "r(O9HP5ueeE7uw#u&y=%M;zY+Py^i%GKni)kCXi4AUW|kIbt8vKT1NHK}t?bQGMFNl<bKYo4HH0rgZRP0oCgTV~-2EQYN7a7zpeK"
    "HK+~G3qA<!p>S^l!ZuY6ya?O~$#Ed--lD}9Il+FTl=Z_zr}F+`;xO5wwIlhhWpy*0VTdF6<Z*?JN#j8O?iJh)cb*pq%xA#ax==O?"
    "ttkvxxSmSFRweO&q+*0AxC9|m)ek27LzOtryp2NNz`WU~-tw&^;GsE)0W|ML>^PD|Z7%y6j>xhHY5T-mpo;7`iT6n$HJ5#ir*et3"
    "YMRe&z()uym5*3ijsjLm&GpHMRrHNqz#yDtpTR>$npP44U`86)cA4!l?51jX2R|3h$kAA2mv(s9CHR^&F9-GLiLi<C*6QSbo1-xG"
    "-T1mx&=T684PnlAh90Vocq)~emWxEA4B8Hp5PO>G8~61GUUAnf^}W?T2dRm^SUaKiz5NVumv*A!YzYjL?n$4=WcoMpFEL)RS1z<f"
    "zLNEhg&I)+Qa}e25wL+bV&`PgRnnR*AJ8f$jT%ef3XR(TpRRXXZXDaz^g!_>DYI(rengOjNF+gkg@csT3-~#<yB+Qoj=t#Vjt+<2"
    "cj+rXmFNHcV}exHa>S0kDkYHwfjP$<hyPINp-CRnc1PPb*uibid;$7?FuyL34M5(bM(2k^jpC8YgkvebXR0OM6~<``r<bL|wc^ld"
    "nR?chZ@3Oc@o0K&DskveZY#s?NcUg7O*1hz;Vy(``V1>Qy+uAKILeNWJX%=vt`6P`VKSF*y*jGEsxKF9qTC+4el;>)DkQJY##m*0"
    "gbumq?t(uIHJmbC1<|o;zxv^h`%@4fVjgu1trfM@?|>|;6@7vZhwzskz4<9$jTv@}koLawMV~DrK1+xfv#O7H$NJirk`$NWa<2yY"
    "?4le=mg^^E(lo|Fo!rgqy;x|iK--PyM50Kh`(>$&6e+GJ4`kA+MXCB?5jkL4w;}+{J@fd|obGwjG!uD!^Jm9O6+6%`L)*w&)7#r!"
    "DlBXFNZjpKgqEr>o|q&|`%2$8okogE#qwQyulu=}AHQ8-$dx~`809AWdO5&&1budPalN<6)9G`>%N3NqAr$*AWjlK<-#@d7)25O#"
    "xNYnQJ;};267Vt4=wWs(KtBWMvf9cqiouIlaJYY~C`A_U1)!GtLgWDBDRe}rXJn@r5#18}pfPNu!SZ^-K*`$WW7yiNt0T?JJ2zgu"
    "#SS!{5-d8}O|+sIq0tDsre&l;{X572BR#Qgx;5p@GKEi2$>9i@@7|!1)(M<S|A7`UdOjktF6%~hq5|QmxTD7@r;d+oSiG->NBntu"
    "$e9q^V%2)1h2Pw1Bg5%Vn}}lc<BK}}Lk(IFCf^F2zTcnfY{jv{zgIO7I@@{-cHGN_^of>32E;EqkKG^TbcB#K#m6(mVy3~>$dCks"
    "2{qU-R!ht4an?B6yet1(H@P*}z5?amTO3zqGYCIr-Mcy`Z`<1u691#%NFaONW~zGRb`DUK^As3}kQIYgCvhxN*h`mtn2~!6*)<|#"
    "<l;w~FO37(<x*QhR~PmUmh%G-;hpI&@&Zl8@I@*3VxvD6g_6K1xsP;Oijc=qqun6>|3Iq$hQU>n6L#x`AcEcXLwT+kB1`&+5fbNx"
    ">H!73cV*aC?@r(DT-{-u1{QQkkGvSk*j!I`ty!UTs}Woepc;zX4_m|x%!Jy5?@UOVR;U9CK-a4A_aXl7D8_fn?-0)4?Sy@!@}U{4"
    ";c0rJXAhuqY3rhIq-%jcyS+eWhu9d?*f?)$4;R!8Aq^PzwAd*8ft7^4rz`4jRcDh}TghIu0Ca@5mijsdf!=7`ABNC9p=Y4TJZTCW"
    "R-=aY)pPxFn5lG<?FrcLD9ZB1obtk^q8sT)Z~E>Kpl-|e^gF;^){qm=Xlt>kQ%al4>(xGy(n}1<;@M+JO3v%*vhyyl!q1Wxxz$Jm"
    "3b}Y8wb`F8^<k7b`*^a>bc>pFx-6}Ci-4>H%a+pmuD>GIIcAF{WR$dXE{1%$6SRE0`|V`yD~I-)byd2w6qMvd?X{<wtZ2`8TMeUj"
    "|GBtV)1bozf<%|vwX^!4J78!=#HGzN8(vX{e8NG%J&4ZORrsonbgJ5DPjF;(qs-9bs4ts$Dnzlmq9LJG2%4+3gk@!+;vPIzYn()n"
    "^`_*G4?w(z=m{zxO`o2&Upj=+|9iFF8lRyG_){zr(ff<-XCZiHCkLEH4S-+&yZ;V;T<(a98W*K31}E?!SG(?jTIj}=tm8>`m~2hw"
    "UCar$hMaFIuhfhASj3EZs-jM{0clVjEfNJV%Ni9Zjdf=)C?%J-5H3%3sp;b|RBd9ePJ?(Y3hXH(MssMeJTGw}*e4Q+F4T2#KATdU"
    "QX+6Sw)QS-S@{HUOU*40wDsK`cR4j{0SngFnAn?EkI(=TA+A&Kp*QPocC_aAim1K<N47@FS@pe2`)k&gRPIz+TTn=v>2md5s(b@<"
    "USA72=Lwp6?(5;yLR;-E(wxl|_ee9PlS(nFt<UNNWdPjygo7hQjQy#4PuqLAcf{NZEIrP=gqCZYO|LDY9eUSU$@^$M3@7|webCo|"
    "fhj{}ybE~K=2L5Y8Cohb#)A9)8E?Eid-lJo?>Owx?b$Hq@@>Swn-+6g-~kMjViy@)zzapV>Btj8`*ew<gJf<b>Mr<`{a;9YFl0~@"
    "R>#Oyq!^@N45oq{c?lG;{u+2%{T0f)F~;iLeaM}D`H`~GXpyj?%5=U$s_3nMaLiY6QI#=9^H6)qh-stdjaIUqC||C??%5pk1?`}N"
    "#oxGPO<nCW;5a>`v>2K*s{9(^_?DPxBGnp=OHCbH!Z)jeaJPt7z$w(N8}_aO`wm<2%(7FLxz!p*QjYOl8BP|LS$KN1J+jK;k)HQ^"
    "N_;ASfX{M~dY_%v``HCRNLL(&4koS%$i9^YXBD_ESZsN`uc>5TJS)ZhW+trQ0N?EoS1YQN8GRp)mxN(@2!}HK%`$@%nN%1qT46Eh"
    "Db4LZl3GbU(mm`N)!e7gPMR`B=3;U?vU0_p)Y<(mF|!=9L({}-e@bE|eb!ql++19v^j-WWKwf1-T@~lyw5RokCiVU_&D$}^un)x7"
    "S*hJ_qoVY1E}-4Aekcq>uWoe?43+T)It#245}z?!%P7@ufuLpGzkAPk0^^|MT>>Zn0;4fcF5Kn8C#Fzuig7!Ry%gHN8)ZhxcJdCY"
    "j4{vvc3B_8)Xr>U0eX9jn^`dV;<TypBBo!zzX1m>0j(<rg73h<T5LW=wexK2(n%a6>j-pK%2-`X!|a}iZ1}Txj)w?YTBO4);H1x%"
    "por{AqAgcaG8}HW$L-2pu-n(1vc+q!J%13bHvP%gX?pR8pJC{X2%OnwpvBY|>qyfd>|K~*y*1bzwwXvW(xTVsb^Svmj8xAYEF5@K"
    "*_}2Z8Od`@<~FjO@*7LgF#Vns{TqsMKq=_wSqo>>%F9B0Ynn=kX0C1Fy}95wzsc4(uxH0eFg6gSCMWt9&xt}x5QszFX;`Q<MP0NW"
    "=z)p!a7EmP(eAM{fnf2MENJchaEtz$t#eb1E4Ufkk)}@920mib?Qf1Ox)W*Xzl<*Q%V?eoYF^lMq_8mdrm`jSsP7z<j*wr!AZ(Oj"
    "NCwKJ7vPm{Wz{t@nA(;!$H?llSf2`%i$-9p>)i`DR$ELA)X=$J<MGr^;}BBi`>OYdMsyJZ<YnH;zftD{IcznI8K$FRG1TC~K_2++"
    "=))d0ICAqghV};8Y_sg!Ht+;i`Ul{hKD$01Lvo<W10xY}<|$f*xYD5lMWI>REYmIk#Ea!D(#c_`#LyLx&FQ~DU3^RT{11JG9`7w="
    "_0pY4{|P1U0jSD(*F-lVlx{Rz{ha%ob8A_5sk2;&mgC%LR(Ab$;;w@PSnuGWr-fO+_6X>+@jS!!Ts6G?Ysh+qI;)s=x|leH&PK-}"
    "x~I*x)@XP$i%^AmguHJ*T5F!b??}64-<!}4X#;g>Jg&}$wN#DH-Xro?8<&=St$w8btt^G{w&X{3dk&TZLZ8RZ5FwapHPpgtoQlW2"
    "TA15zuT7d#6jA2XmXHo7e<S~rp|U-UcOfa(sfhKg4KF*#t%$nm#FVVJEs^bMU>l8zWWqN=YVH&$*Gjm94aOSV-da%v1XZjB%)O0i"
    ">nyqrJld@W#KXc8_Rk_Ds3*rtTw^V|meUY=5*yP4Nx8O`UI7pzt(c7*9o87g_%wSw+@E>2P<MI^-scj6E#6_IB)1`{&;nna*eNl0"
    "c%#-pjPa}h0c#6=p4Q4P%S&y>Cf#xsj>`Wyn*z$Gw{<sW8&T^}H9=u|Gpdw>RB}BXoa2}tUEQxj9nS2{<tS+4Nk&sRfT?q~8Z7LR"
    "g20(Pkl}h|f%_)wgJD;sMaDaRh|xN=vCs3i{6Rm;3bGs_k6Sc&bkRGwi(%|^#mx6klReoE@S&^OEQJs$4w`MR<lKw%2B<&Ra<e*5"
    "I7EpsiTYl#eiSGu?k)Duv=-Z(%T#8E)D{HQ33;-fKp3vv$4&D6Ah>k!vSS2j*^OZr1gjsZc(-c0z3-wtwF-+zpB81^XZbT5#)$>A"
    "o(>_fRAuM8`36vL7iRFx_AuxL@zE%h+8I8}nUch)f9kPW!}9+ZUX)EH`-ZAGbHy^~6RG;=<J`+z2d!m2(pD5uX~a6B%J2<>^Y!m3"
    "a^P4yH^G{NE6U9!=p!A3W!vT=UGX8tiOPfSLD7oIN9f1su(Z5T6T0aYkj>xJRhDJsn_2L4oF_>Ph_(1;zcBW$3=}j!j~c{J{_V|$"
    "HA;nz9a>IQ1a)g=c2%q}Kn%LSgkP8}(r@Pu-Fe3N+B_~sH7&xL=8FrGi^y%Z`;lt#9gCB{`1S6{=CRFs#$A+WIs!+lP?J99RK#AS"
    "IUm)jJul3xHTL|VlbAlaO$%J<fnB19zb5oyojh6H>rkUtT~C3o7`sK_)IwuO{hy94k|G8elrz=h9@~QlZqTW-ZxFwo-4S)nOm@(a"
    "ioP_uf`9bKVDp_V!}^V-(Y7d!Uw^x?`M6?VUm_x5ZB?gJ)$?v0|LZ(-<e6)7b{CS=K=Hv7=i_Um6IYL>_-#HN<xV<>wizD*cI>mg"
    "<$|+!6JO8rK4w#u`Ji*<PQA(Wr)ftlXQ+FuX3J&8wWXE4XQLw%g}PL_@mu-ph~h^Tag$BR#nI*=47~)nNu$ep?iopv1j;T0vA&Mk"
    "fi94sq6?wn^L4Aa#c`$Tyc(->tE_CBz6ml+Ph3~sO8g-mh+w4!Bm1n5UH`dw`t`qxS@P?jM?&3V_$_xEzKAsCt*`b@?Ed}NIaw(&"
    "rD-vXH8DB+D*3eRikP?YZld};NIos0_&<_|#2hLXQ<xQAnB1nMtNbB?@J2Ys1{ag}TIrd(=vC9{e-S!pQZ_D@)diSwxr0@_w~+ad"
    "sT{#Qt`Cx1S^rE2#AgcJMNB6(d~A_MY}4l!>tFxgf+<RWx4d>{p0xouP05iZw1a_{_6a#fN(n`VjcT{EXjncRtUyrY?u|CkrfW)#"
    "B5Jb2wLKOctwc|BtJV<DvAU$&P*^Bd@={WXgC(k#SD9`JR*UM;>@deAj}cZ!SRV*!Py2mc7;1(LnZz-)_9yqI0HYi$8bgyME)GcM"
    "UCoB2-lUb*XDgsJ25eB_YD~;4QP3^o*LQSFm`}a<y!y?vWULuP+qBsxm%_CChNfxUIqbSi+@qxp+x2XhNT3Mk`7!q>pHi{a;%KBJ"
    "q!Cza@^C6^F5=cw&0XQWh3ENjyzGjsBv;_1Ib`cT6%Z8vW;Lb5w9xcod2FR3)7bY7ZAjJTZ4O;($rh>s8vFXJJ>T<i*8N)1m|+Q6"
    "QLw(>*v+H>TV2xW;;^l^)$$Y)b#{w7cu}}03YBB#kNvOzSVbxfpSeK&m*a1+et-@)*tnr(Zs{9RCX%J=wF)cIo+fTsmMm`?(Jr-t"
    "Bofw_@|6;{w@qORsnpo;YD2N>kg!ApQ<<vxU+_X*-$nnrwFXone-PVYq|$>n`rea>@<dOT7GH3ugfIdNGKL<4yKUF6v+@DybTrj_"
    "VjA<1ZLs8```35ZFaV7r*&vgcYF~?$NzLN4c2e_FSrjv{544}U(x%;BSu*(P1xDW5s8Bg%XEMz#Snn{PW3DN9Nd}lM*<nh9q&C#L"
    "BQ8)1?KXEMZ7ZzR+B^u<IqkVSkzO17iK-e*OBi1ueSw-&blsWt-qf=-t7e!sZa7z2{faUzoFPuxWm7oZiAA8<n$1Wmf9Pms2&JB$"
    "%PbE+>Pj0GO^-5!HjZWYmC(O5Y22hm)Yn~Vxjd+<kc<@&b?G5KlFijSSw~5pmQG<!n9oy_O`HY$gaq>dLVaY7Lqqb^&eAv|6~&vG"
    "`7|BZAivk|bYYdr(}|1<)-34FF>C+bI2=7ka`n(lpHiRS*Oh!H(!W28)vtf*e*--LSYXozcO%H`We5-&|JxULV{?nHFxl8-^2k%R"
    ")GFavLpyHE0tOu2{Lm#;2-ST~&+RjFGFR!i6PjQK=HAn;C#gENi$ywZo=)O+OggEhQDruBEf{{?L3q|i|1o8iMyCR*kPj+=8f^u|"
    "tL=>oxlaz7+r{7$kh8yuL5kO_`@onxFh7f**Tv#C>rnOOq0=T8D|zTRx^%{G1atl&G=KTim>)fcH)sRxNyBg=L8pDJRi}fYEe8>w"
    "rVD}2Zh0?*Cp<$+lrJdMR4}vCCzsWJrYwC+2h|@a=`Hh5)s9QM$}F{;ijiT2S<bLiS;g@Na2pb}swU6sJ<c4f*`hbBRBqYe(Bf44"
    "?m7mgH~r^~oI+%2S|HMr9-Q7jZTH2mf3}kR5|uLDUu~(yum5&QD{%4af2a-e)T8*SM?QLpCycX_RL#>Czy7Bl;8V*dYT*?pDS;vT"
    "C43}aVJ!&iGpa_6^+I}1K-{K6h15$h7mQ=p4m+Qxvxz7b6yDl)3Z;E5rQctoYWppkUo_)AW8IlRM(0s2c>~haDS!0RZO3?^UCcfV"
    "6)xQserSphzH?SKGot?4mTdcLcF^J+vRb-vp~9?_6QM(Bx06#$lI&LUu$4ChCU>4KjpHot$=<$%L>RqjFpD2LG~a`htMGEjw2+Ja"
    "5v-~sY=%!Bb&F@-%jO6VkFH1hmu;Iufu#?#3Vu}cmLvK)h=W6z5GO}CgzQ49E``p?-Yr?*uXJf5!|xGpNm-pC<QgZW6R+uZnkUP+"
    "Agz6TLi=7K8#XXVn*>$M`d|)xRndr0KM87G{b`Qf3emtZup}XED#SlDY_xHpoCnnWl9e3%fW$`pXyM~5u@dI2J(MSA2(upD&A`G3"
    "7qyV|>W*T-hO~q74>*H7`o1>xXhcXM74_(`F@ckNVzD_bw(^OPT*&Jwg@ncTbi)0qu^uEo!zwDeXi8CMxJ<D0brasqK7nbKw%3$C"
    "-vV0GWNA0@)+*{tk^645OBrehnhj<3E!o<?*b>#5;abKn8}zC(e)Pi-Fx8Jo>nV`H_Mo5k*d9;L9S)r_SLqb<P{!K#H}_e6Wg&4m"
    "1||`qm*?<-UxkWu8)g0aifY@)0HYxf_jJSL`%t=3=rHLf-C~-JN=fC|xI|*(%!3nq`bYY7&}Kqdo2gf_Tq^#>p8?8PHq%Y3Th5vp"
    "TRLUkNYPVfm4uy9D4yV{WMPt5m;z?#iJo3a)T2rwU8P%x906TH)}+VWHBf?8XRv*FRst<?9Io}s-tNRiRT6ShN1FAQZo^w>V1<{r"
    "HMAv8+$)%Ar0emHetGG-I|WX{jG~#;*D$}R1xk&c@-3AS#&4!o#8Vh~;sRx(##aTp?kDOg%#^u7xQ@cmKI;?@Svzr7)+hAj1Zpgs"
    "Dof+1kHqS8`ca<dY1qPaGH3Yye7{8%<S{{l)-<Wu;+y`QHIh`r6INN#ml}yAb;MEz^1|-lHl~N6?==Fbv9`pwgJY3~$aaQ$)nWS#"
    "X8C)1x&kNv%<NmGXF|Gk(%6>^?-;UD1`eexp+0mL<G5y?B$eA}8l>PhHaIonygU$Xg2`se-W@*fTwcQjnv}zXE4$FCQC}>z@H8*X"
    "Y8t{C1I;5r)KeOz$85ZL&v7X_RN0Q51{RIY1-Rcxc1o_QKZfa@G&U`1dnhxEDoYgWlyb~nhia?HQXveXK^?zt*wJYx8$ghDlbRB!"
    "X|2Q55m5pIqSPbwf^p8?%sN~ka9?v{Q|>v&UT#&bZYf^2=6!=-0=akO^eZfkxH-gRLP_(k&N>q<&+5Q9r}<s=YXv(^1OQK8#Qalf"
    "MA%W?L47)e4!36leR!j9sFB80nCNdLvvUfLp~A>|(v<xz6t$a5!3fINYNBPCvQvr9De==>M_(gjV#^~lEn)tKvx;JyRDvs{_0mf?"
    "evQlH9(+?TzWR$TmDjS`{9?95pvGR#oyum$(N2wx7$#g^T6VyxvK6Mi0Bg0`uEn!P6|Z-Gvl`KSsM%%im8w8>%SWilE%5a|t=8(T"
    "_#R4`60zg-*w`&>i0U>5Pa1DrBxSV`kfUlt`fnxAb7Yi9vb#`6l#JKGW-?f!Rm>=Aqpnvp-vS+PB$p&GWiOWQ-t3XL&TU_V2cCQE"
    "Vbe)vjxW9$Lm+%v&mSpS^$XJ%l`gwJa%2c9@4+lEy$Q>5ctKUJ+22gX)tD6A$fGCejN=Ok+~jM1M|aPi1r-rIzO<le&@3|tb@e7O"
    "SX6P)x)1H4Z2yq?l^HIBM_*PoV&4mxVx;oL3Rh}IaJlOg!p#tNbNv!9W)b^SiXE{#2+<%VbGK&M)rHL@=|J`+hsCHwZLmoDA*ax5"
    "i_gx3uMz@D1Ei=e+)P`6uouwy!Vib4jnG=Y*ZpK5`gA@kZ6tm3Sz^Ip8iGfJ`aTt;!wu;P0<qDlR@Sf}TM6wFZw@h~Q`C=YUg=^t"
    "UERf0;d*m*MzB$itaG7d66G*sGhhPRh`x3xl8?n57qN=}xR)i^O{?em7alqY=1-M%MPO{RuzpPE3AGLPg)Tzjnl_h?tLZK*pZ1E<"
    "bW7Lvmi*C#{XueW`vsjChTZ9dc`8*1Kb1eqTzQ0z*5KSDzHhW@Q8=0G;gueD16<5(jW;>7-tEI7H<8^q_?;QsT3I&oAN%4GpK396"
    "Ho&SfY@^d0d~>~toLI>1Ok2|YjzcddDjt>BSha2b!n5e3hE$^vA2>f$*>cdvLg)N4BM`MatN6<BHEl-})>PR!08R%8jdap#<Y((&"
    "Civ@<;S^T}Y~wBavFd9|=A}8qR>MZBupNwpo4(!wu|TkCDe_oz-yXlxj?)-ZmoIIc3$wCIa6wly6Z>tJ0-zR3(M@oU^4)HVRVkRr"
    "8ehXOh1dzN{Gt2+bJ<(YA`n`?D{w+*HXQkWW3$im=01gQ+vo!~B|Bs#p)LG>(zVLK-b+dy<E&-eTAnypxua!=3!njNoQ`Fir4TsH"
    "a=kqSf<Yn_hbVcn?oFyx8xLonhpeD1$b%(~9<5!iL7a-y?a#&kkLjyLx1y$MVfA29`=A^e=BO6N@dBCJj0TWg0$;e-sJCe};j#5y"
    "=EILf)vlf0ga+6GM8wIdTTlO7k@w2>xpPZFAg`=y10zu`61fAucr=w(17(EG5)#owbu^Ycut^$XAuR(!GB;23%IF`%4zLsi=*C07"
    "BH5$&VcC0|{d1OrM9~x~W*aXD!Lhg_h26oh*KmEblC{2=6^ODu^Ho0D8{WH`sXodUR$$^c${0JfYb%c8aJXKhWcLzt?%5xCHQ@+0"
    "Z@<kk)P&a7IoCn7*eI(zTPwFC3%_fLGu;O#*xMm{82{!5JIqVm5*ooo!8$fzOEqH!R9kfdl)`bS;|<eTHKdaK-okhrQB9VNd}PjW"
    "Ha@@ApY8foAcbu51&!^o$_F_A-gIMk*Iu}Az@nx^wLCf-UDgMkNa+QG!%G{&7aKO6rC+JMH&t(-j4DOCb%C*>&5%J=DGwB;U@KHa"
    "DnY=UrX)}2{W#uLxE~aO+i2ehgt7f%bFuE-=l3c)a-{nF51|L8*=fCHlwiiMnKNtwEcn&q;=#4{W%jNhwp?uJR?M9>5;L(BgOVYu"
    "?^>fR2w-ZQtDO+%abfFH?3NGnqi1AOU5ANvSKWsLu>m$EdyFE;X`C4r9eF3TM&!I<9iKy=CY!RJAT+E;4G*nBXYi<DIQIB@G<Fd*"
    "(S0S0Fr2`s+~I!4`q`8X4WVnw4}69hDV7S8I+siPljty##?C$o9FyBNp#OtkGKRXK)u~n*YmBCW4wT}^^@p;Ew)?U2o&!Kv-H_!9"
    "FL9+dWQs2zGTB@sbCAQ$ru1RFtSwSwxy$rYeO<cE=t=FdGZEtAgLPAfcsUi(|NDO<B&*BgB-8R3Ji|n9?Oe=@^X|E@3#fc>&yIC("
    "7ZcMDPFd(yzGU`)QyUx|3ZE(~k+Q<~b|!F|P^0)&Jcp@@^pbvNN!lINr=40ZZlU86R|i^37!yk3d;eI`<Ls_+^=@(9<`5Z!y~beK"
    ";D&6$dgBDv{h1-#xDP=VlNI7r*u<AWa*K3N1u2w>=x!}Nc2M-_A^=(%4v#;{V(SeMMrpHC3&VW0LpETxg5lK^X!K8`g|#iUr=}9T"
    "xo8U7r1>=U!x+8DG5<xakadBDm6q~oD=}+kYo@ZZM%t7qGH(wWX^@=m{%>-F1oSd%<$g6wo27F1515&+aGAwH3Ln`|R+9mB(f9Lf"
    "YbLYQ1b&T9oFPl}Rzb1dpYQ@(?Sj-Kp6p!uB33SC_*o2sZe!Wf{72JM>BB)CU<gciNv#-h$VsHuom?F&WJ4!v@&`ZHT-VaY8S=rM"
    "p7!=i{*bv=L-YYOI9I*Ynr&kf*5KS23Y~2!Hlg1T7Lvo*N17Q9u+~gfQ$Xc_%)&=Y3(C?e?H7~h-E<J;rR?7p&*Z?-E&$Ba`L94v"
    "yB{Fr^+s0`NaIc4nR4%`?YAN0cVEl~(2ZHw{+_E_C}giAj#s(<U&k1J9i#pSB%GS^={OWfWp={EJaGsI5r_5<*_M-$VvS{B!-Ise"
    "di{suVN%Y%jIKipd(}O~Y-fYVl%m~=koX!wezT-rFnBBt8foB+2(eha-c>^&D`*_oomCKveWzpO;ey+ormo+rX2ibT3#2lhMh4cv"
    "US=Lh7$CmH610ehje9YD)bbd6;E-#1Y3zUxT!^;X;hK-63vKtOU@JshmX9$;F(nE6rdBG_DNm{lckYY4c609NQzYe9+2S=S4+w<U"
    "ScXs}R=}dp7?+%B#Jl3kjo;S2xpe&`f1&tuH!Ul&PF|>JQ1z)T_))<k{+3;uB<0V+WI9Dnv?P>ao%Uf2=ArV8RkaZ|i6ch#45ZG{"
    "BmFAn^;HJK$Cas<O|TP7jKT_dpIx6dE)_2iK|EJa;}E99O*N~?pSoiauHM~8q!p_?oXewTz#{jlT-VYY$qrpQt=mYZ-X-bz5xSmL"
    "%8zyI93FN-w*Fn7gbZkk-^I&@;yycDv4ye=qcW;@Q7e`)%%oBN227(21illSz6)Be1w^}kI8~uj+JgW%mKsMc5q4?9X;_*LLL_W&"
    "3>i@q*S0%VmMm)Lo5-ag1G0vFv~Cblcm)>dXIJ>Tv<c+$a>CrAY9G78s9~dtj&#Y{Y-FvRhLWLe@9A0!Z$IiX6lV-(QI2+C)M0OA"
    "i->8XQ#n4j_af6?(e_r?iH#BmDND$BeR6{LMHJ3h&~}$--FhOZj4xwlLW@;JUii;y1)hPru|7W0qDc4bli}c{9B&#Nj`B@wyd1Sc"
    "v@E#HW#~+ahLH7BB^6@DkYm8M(A$TiDn!UeWcS{Oq)rT^q`OpIjK=M3u0ETJP#^O;))*_)ohgmGrZ(|V3e3=Pg!QoRj~!$##p-84"
    "sxD3@+U>v&a84*cL43-F$nZ4XsU1XyHuRZfrzGVk6nyx0SA5dn$ga>&qM`OOOUY+@DUqY@!#E_*#8z2DS?LIRDYa|ROR0y@RNI%="
    "tc!XrMc10%1)-~{pqYBmxbaNh!2HoXbf9<5`00JPF;dNn_5ll73D$lxI!67g7;p|8bBAg;-w#vQYuiRN)NNJ(&E566Idpg0^&C~@"
    "$Y!j(>gb*TmD#3}Vvs*_5tzBqXEf^Yy&7pNm3caMJT_CxJZpoVj<xi^v|C0fpWR++!ke!UBIAeHl-I6C59*cv@6Q{2{Rz*C%4Ij5"
    "(J?B^rkNU1VOJ0Us6Vfb)aNwHQfpvfWm$9HAGoA-IrG{t541rYaWsB)i__^TxCbIehq`Rgby{0nJbg<;KUU4{a#f$VHs4s87g&&$"
    "aUl7FUr|V|jb<Ija@L3<MNyL;GRwfkbeXNqDIE$%YOSVZ3?#%la+Bn=xKCQZcnqSgZqu<Qrfalwcq5yiU_?dDQM{NUE2p4z;Xlb^"
    "kvF<U^*o!Aw(e}IWwFeT%Vj(3e5Q5o@o0(!H`K=ho$=7B8kl4O*{rOG)YsC51aGJvEo$gk7V5p7g(=xE+4yT>T|R$u;M?tcfSA@~"
    "2MG8anfvq+0=i>aGuLs?S9%GZU8bn7dsK>`@al<)zvX3=LgZFtVNGDc_-v5g$23#Y39?X3DKi4-<#=j3o8hQ5v)K8*A>xe4ikpD1"
    "f0OQKUwKKAr90DGT2&>weXI5rp-r{DbnD)#2wUOTYp*+mfhY$<W-BDcl&ZdW=7K)!eV+BmEtNlHA1Wn4$L_rroFRSLwt^yRI^s|)"
    "4}Z%9a#emG<_Z0kVxZcG3hpx5S)rhu(w`eM1OVaBmbpX^t9%=6?B)g7ITx%vG(Z|mpgoIizUeC{&Cx5I31VF6nPDA%sEQ;H;5SWT"
    "u+KSTVT<7QY1SSQ+^Y@cdo^lxkFRNC9~6uJ7{EWIL$I302o5$+$4lTDrwI{+*OdhbR8m>`T|ryDBa6vfKnn0e35B%N%3l5Y&oe%K"
    "bErP0o*G2utm1IjC<UadzXE!3a86_tGf-TomK!dKL8f`1QqN3<i)UbN17&Ci4G0YdAC%_><3xRa?k{5t5cXWhILh<LC!H3%&Y{wY"
    "zwSMUgw4R$-qUPJ@njdz?8`T+B^w|Nk)O`=3Y@VFM01ACbM;~=P>mT#g`DMd$2eUmEo6@MIfHAwjD@Qavo$apH;`=fhlvmz7j!^k"
    "M%>YI(Ew71;>Za&OIpnS(+b!E`7rBVHi82R^ir~RLch#5i1CENYy<a|RanW<a@8q-c8rm&>QTp;B6{A9Xd#H;=D@n$c0Yw4W<j@="
    "R`;ut#TV`8&5x<wGkj5G;wNp_>z&g5`O_*8)lcbkya@F9T|be8iqa_oxHg}+BStBU*J)T}P$YBBnh{477Nb>U)Jmm|3bO!^oZ)xV"
    "Pvsq>4HlLI7B`h1QbYH0&&wpzQf27oN)08G<qS3l8Z!!RX^C`^qCk9B`}(4(^jkA^^vPCIkaT#^LcKthv<ZQjyA5u1l}!U_UyeEs"
    "-2NkA8^o<ZQ-y1S6WR*I?a3&n<_=G9)7fPBUH4!zbjc$L%^sH=lTV+!u4zhDDd)O8&E5e6{jJ==S{(O)!1a%J`dO#)p$%pt+Qolg"
    "=+_8ZSAx2N-x7DQloDE?h$&Ncp-+DZ#FZ%^RS(qbK`g;Gh3fX9F0(i56QJ*Oh2>HaG8tL4soc2QDQ`yUimsG`x{zU^$K`w?0J`dI"
    "H^<yVRdKJhl9dF|ul596Y2~hCV14$SXtoGnc-~-~u9D*p?}3_0!IOQcni*wX_UXwz%L`_9LcyQ~j}}|Mq<20xx0H;%8q}t~SbMuT"
    "<d+^tLzsHQ<-s6ZK66)DJW0V>dVsqQ{G|{J)@*0IaS5d{>6qz2R=iZrjuMP8lXZ{%RAnQkfvK0g5+@98>#X*x1_fC*U7csRDU8E)"
    ">TlG~c=-Y~D%=e8n4Ke%IlByH@|^vzwClCI(*hqXpte7CU89m1MTW}yeY2+8Vl8OUn(1>Ved2AKTXvF}rGTwkpUYity`xkxiMh4@"
    "^<UaR;mP=~hJ#jT=d>SYMsXJH&wn@d<FNch39&wxIuF|O;IWVqWEfP(<l|u0J`<<<+@<ed+vH8OY0EM(r0A<mkHrF2378sX1<vI+"
    "w9&PvdS}Y0?uCN?>!^9HW+wQsh+SvXfv|XxGf8a^vJBbTP>1SH?Nco=x?YsBeG|$*DHW_QJAlLEBA*yx7|_F60_(T7O`<#nl<Zh2"
    "|6pmP*oFIZh7Qk~j73Owq!?+G8qu}8vYU|UQM#PpkysX0TSvoSnWDIKyoQtj&VWiqUQL&7iW*jKA5If#n9-0wtdm%ap?+~cBU`b("
    "@vb+>uNbY7VU9lhXeCx2!=>ksrZzHc`l(XnyBxcT=<`~&lA6j{4(+d?MN<lH87QkMQa6Bwh&DI)H>*1sFo4|PgtL9I{!!8{)eBxU"
    "uXK^_zR=PI@G*<);PZIN0v1j*t403&TkgpT^EY5*CoxWiTLXg8TX@93(g}GDI({~VK&muq6|h)B&y#!@F(2AsffqF>qPA5Ss55mQ"
    "E>{WHPXH6g%5~@ZkTMRY!lRtz7te&lZY(d+NpS)f$j)rFE4t9C_P{7zEwoJ=kFRd>XOIl5$HFrR+jI+0^+b`k!`T_9-4Ud~=QLvl"
    "YU?Jbca);XR=#(<H`As;S}W#~klk$nDOfS@6p)2gZJff0{MjYk5WohUIb^t=6Jo0>@`Dwk%i=^Quj>Sizm{#FVifHgf(L1yZuQ&m"
    "7Odr=pAbVuX8(}s)%)%u@2sdw)=>3Sm!bONR>!NXzSMKU^@W@!z2r2f=6~FbS7iT*l@&N0fpYBAoC4L$DB$)C*@3r_U%gei4EYCF"
    "Q?Zq68pW@{XeVCFNF*hiKml}XEJR?)O?nn*V|(tytB{h2ZK3Q5Uf$TjyY?wJ<Z-CkoILqUhDhldWW%Nh2?W{vYLk4TA&5L`T0f@S"
    "o2RSP@KzQn*8(^pAjic2EPj;DB_(!?^MOg?Y^&LnLGkjm@h$W5ZOU{h@5H?@;u-!vj|5nC0T*I@d0TMdZ^ri6v&y=!cA)K?*rg9b"
    "&YBbRm~p48Oc+}ot+)7_{zDPEbBIeY@(J6X^d>*)psr)Yp(J*++AG3+@SR6=csIj?^~id5?X&}JJiwk<b?hXcM-HF6JfyvCw_9v>"
    "w%KAFHoNJTA0AFW?QuhP9hT=Hl9Js{O(c|>(yfA~zRvE;$9X(p*6TFn!N|dC-V6fJ|E)w#rxqQIt67D$)pM7rPlLKV>8G4)lKt&t"
    "y@;oE3ZEd02?9z`Urm&^XoOn9lkpQmqcT*2h~$peeCaccs;W_>%Z0)!{=L5GbI0-!a&>}ul-Xa&^enY6cA;Mi=-GMu>~5akvAhKY"
    "ro=N&f>o-+4!~VidW=R%*eX@wM8Z#>sQ?iXe`ySfH{DqtT6Lb240Zdv(8e;wkEb8R=3osSEr=|XugUP|Qczz>LZ%DQT)3=3bCGB%"
    "k5c{z{-&p)(}B*U!KBQoOKH!RYF8);1c)0zQIg&7v!|r`)8#Ne4qrQv?M6-qW<7ut)GPVCF=9JV<iNAEesEu|X^S7q@JZMblWg=^"
    "^;y-}Ds0*s7pw~kcX<$%cCpuR-~y8}J4fE?YVZ?wy=6_%PKOknoQ%U-JRcXC^D#4f!qq2Si=TPS&;DlHKxG;wGtvW4&PV^{Bc(kz"
    "TVjBiHLQ4W_Kfp`KD#T=gRvV$jHY65TKkJV^j32lj|>U_n((6@AoK+))|f-Jyvs?b>`JHFf$ye-TTPa}MeIDCYxGJ|k@X^POJt{7"
    "C|I_&474qnaG6*Idr(`bWrpnWI+9tT8Lqr&H>=hJyZ>{Mr)UxubH5_CNC)-f%o<ZmC!H{31}nPZ>ouX*TlG8CZ^CDK*H=N2IT|=z"
    "g7c7ir|Q(r%}+R`(LMmD6y6?u?KZ>dP5?Anuw%TgQpMnIBb+oDPeI^}cOsQufIObP21Bz{RF88t<0AF=<6e><ki@;fuwKX5z_YB6"
    "7L<4KDvZYJS{|bq(6KTC(=#)~@D9rdYLYTj5vdRtuVT~n!4KP@oaYgNM?=@C&6p42w@Rt^rR4R&=1<vX1?)lqOv`=XMfyBM6W9L1"
    "JR2Bo!t$vOs_f)&^Ul2+;TB=G+qg}vJ$tcqzDbAeEG4SwcdWv_Nk`WHHi#glA9cEW%6_0$&>+ZtHMPi5h27QxX||oQ9hg!=CfZy5"
    "XbLh_p@B0m^jCpE+uLRS8zF9X(Sj+9mwk~{`1I6&sw?*@qvBUwov%XE-j3mcww&7i)J%iD1M;xv)Y<jadJ|CA%r8^7KCN5dJ;AAO"
    "hV+g`QGk9~tEKS_cRmH=;6-f&bXp(M%4Tg?W>Lc;9_jsosy-lIrYEXGlfAWkYbwcN9L4RDjC85;O||DU#a8DDF-jHg)YA;g{_!)s"
    "ASxzB9bvZ-Z|mqLrCU&F-KG?L*QA9YN`rXO+gldta@wo{|INE%<8p(xep=GM{;9i^0;gV|cFa~|mV4RAC_NRm%06`LryRCCxk?R`"
    "gheT$uu4~S@tDxs7a!_!p)RP#z%5%C+)Zgt93+L1=wGQ#MRsOSXIWuixc)MOq4FF}$A*ySB>T@Ho8gmPL&CtsJ{mIt#T3AxbIBSg"
    "c=?oN!$^axdwVQpRBbA#+uJ<rse(pmVZ^C+N4Ni?j;{0*{dy?VRw<>r^_V#uJU>pCvkWy0erh8`FW>IIZ%W~ElP$c4Ot0wAZaJ;$"
    "s1mpn*MG$pv!ygnXL%OUfx`@=T+4xQ&P8#nDXMfC&+}nbci582cUDzsKmA;6D@)x}AcJA0B659CJ=#c`(;fg+`Uz!H6sIWJ(A}tF"
    "B*m9;FUOiBNb|HI&|nGA)%0l%oP8Ck2V&C_3EC*MdYF=#kd6Fp)PD@le&z$6rXGeitqaTNC^Ce0cu>`6Jk{!Io^%Qrq5Tf@|7QP_"
    "C`}dj28nRcOL?z_QTRyzzpzlvAyY?Iwf3F1t0al%+-ml(GVou23BzJ#a}sZmyNg1pqBJ*C2alr|DPDB|jnWxgUnNz~cbCN2o^<bE"
    "pV?xgd|=xdp*Pa!%+BRvc3Y|{7!`|qXD0*KECUf3bTtgNn(3TwHZ>llMpOKu9O_$DeAEB_IXk^#w}-b~2~cCDJ4FxQR0d&@!1IES"
    "P0KHwL9BP-Ct;yR6=nkbbWY3NGNhE5DMi6jtcji?NXznN@0s9;NXNEO-@qrCj(PVFikGlI`^O-wk#FhQG)`}x9Ux2doi!Iw-BoAJ"
    "praQls!T-;u<1k@va}u>%Yh1Iw5pqs0hfk!@eCy)MWyn>Vhct>F9Ab)m96MWl+0gFQZd(q2RwG@{B<k9&2@mTC9|zL)=#Eb3^B^X"
    "4BpH&Ee5Y>p5Q~D&z`!;Iq$WUa>}Zqkf4<gTCfYh-4cYkfkoHOkl0D;zh!@4BBRyIf=Cy(Rasc;<5Xc?gei(V;XW}8pd}^wI|Y)^"
    "zM!TBVzH`E;OT0MWUM`&lf~X+F(<?F4)xro`(UK2Hr?vjNSzt8%6Oh5T_Eegm3F|JBB2Y7O(Rs(F`80c-dt#^O;eRNGSqHXl$x0E"
    "idSj57P-$M=S(&zGc9{{<+(-Lx%I(<#OW4N-!P<N|F(XMEI%g|sb`$91b!&C@0wpD(OJ)?1oQq>sIAL3j<nWvBsG&hgG8ZS)hvSj"
    "*Ym}DdafcOzKvhaB9(v+neEV9g?F^x45$^dEvV=m7djew4NSK}1J3oQmn9Q|_R$bFm~UD46H5Il&SuIThz8;w04j3__@{+al#`5f"
    "!ML&^>+>`eK&_o?y4f1zQ_E#>{S9oNJ6q~oUB0SMy%&qW2HRG&a@5R5at}J06mJrAI@M=`{KwN#Ds$K1VJ$PtU!A+#yIQG|-lWmC"
    "FWhO<Oz08$f65k=HkMgdsDYSnGtnWN_}v$MUa&il%2|4uhsYY8j`6jN_?Yw=jZL2#NCNx&Yn4lR-a28YmomaVZd0`9(%O{97wXz_"
    "s`;qu;%O(I876D+(x6&3mdlsOYI;8VGMW^I9CO@^&MN9EpZ|bYmVIp;fs*Vet)Y_fV^f8cQd<TPj3t%Ftu)F8bFS`YM%&P|IEMEN"
    "zT$1@%k>W?<g2SDS^$C_RS^}(;7xWe>8i#s=v1qA`L1P!Y%=a?_dHi0sL#JjVj=WjJFDMVzUk=Qa&tp>RDiQg^=#*gc10DgWZ9qS"
    "ROEgpg6OUtI=3HX9Nq>Af!AwzE_^?VLNO`RRex6P(dKIs2GDdX_pEU0Qdk(n_*;EyH%cBH2g_Z`Z##GAY(}O#qh~f$IV)fWTEy6l"
    "O0y}$q;+HY{JVC49T@FG7;QUhNLi}*t_1)40QXMm(&jT8eTuI>lV($7Mz8bCpec(j*KQ;zWtt3$7WnWG<_hKw?)vg*6=%}CEaV&#"
    "+l7iQ&BFH4caU+@!PwVyCSUAUCYEd{3h4BZ*vafj`aBa{HYuTyy?HvU(iw_wtOo}I80sL<AFP<Ymte9y!MYpS5#4unk4Oy(RH`tj"
    "!&M13cURX<kX4)$W`Xwg;EE5`ant)IngiP9vw9HWIDJFyHo2TtHxknDbJ;%BrsFNkCYEodMIgJl3-6Wnd@YLEKC&tG{?)zhu9G8B"
    "mn$(Hw{NO)DGp8?ho&vKBP?(%tHRz1nNpqWFN>(=u_sE{tNy_`Hm~OXP6mw{JLqyGM=5n3$N8JlI2g-z%u`7V!<GWeNXS651cTa&"
    "D9du6_JF<|=)N2YY(@dNCd$1TFlfXGhoyA-x)^{w8B#S$+JTx(W~*yN8V_E-eTbMxSUZ&m>*Vi{Hy9tI$t@BD@_2u72ohl8b3HuM"
    "iOb+b1q+8aP?8s%?4`P&cc=@A?;!$0aO*AK{ri+<sdC6^Jyzg&w5f00(Sx94!!OjQJ`qmojN}R&&Dtz%S}gy1mn4-RmfQyFyj!aL"
    "uV!J%|7=vh93w&x56t12v!V%JhNWrMR+^`8gA3c+c_<E&Ato&aKfyA-SY^<+ISrk)M=}jiq4rpXQnpr|0Jw_zPx(k%wtAb36E-xv"
    "KQ+eF;j>o_`E=Nm9)$8H$FSsfox2Q5fEGVb7R5}po{;gT4*}%1NAP~}f@$#bVpUc3pmflVg31PRY1h|>yC?Kk_|eb5i5<X6WjIw8"
    "q0X4jg@Z0gMNEZ@(8jY0nf_RE$w{;n+#B`9%aB)Cf5xCV@aAyrc0|Usy|1TIUBAt#=|qV5mj3EBC0KR&Nj&ckfG_*89w3Ar0(vgJ"
    "uBxf_Vo{`0R0C&Y=Jqm1QG#C4B9I`rZpq8+G^`&Q7QFG~nC@r|muoPSZ=O|$B%Qi&cSGatXV!jL8;iG5JCv&f_MZNt+v%&&W^DsY"
    "U7CgJQS_FEg|sesnc?|Xw%jZ4uF{pIdv}TRXZ<rU&I;6}hU{ty?WXYt_iek^&Fl1bn$L`<o9x^d@x6J>JOX7tttG{~b2cmN5!6QC"
    "QhG~biiBNl=Wn-G*Q4GeG5T~KQd0EfK`yKKVp0+sJXgpD<a#ZBD3)S-Qjf;@N#)69`kSAGLSg6X!;DKuI#tt%in-XqozOi1&sU!D"
    "uJjXbjN?epUZyGg>LU0;FO)=saaQ^t{b(aiCWtzdyoRg=vrf4lOog8^mZ?qV(_=VRU3f61bH(quKGlaF_QN_IAD5KWyfxk}FpAHm"
    "KSw$N=iFi5UenX!(>oeR9lA5nqm>I(fW^BElekJ-`*iD5PNR%yQy(SP5ud@Td6r=9deF6UCs^%XN_O+vY8z;&#P=y)(_d|Ws{K;+"
    "+?o5^`(=TM)xv+TnhtpXwjFDF0Dov7|H=6`h=2Ywz@>J<QHflR5h_9*)ZWtNk$r>GzFu3zLZ(k7u4?Xu(Z2s`M*l@k1<;HpyD4z$"
    "4O!k=^6BaiLLq<OW2<1CSxP8ELo#C`R|kD<=qa~-$)kAY|9{gUs4ck@tNiS=GHWCU#@;_jg}H7yBc@DKS>?6zqI-+re+pcLBB6;l"
    "zR|DRKI-+PZ?A6C%O}mHEIqg#=W7%&nWvJ%gr=|^*YM7|-OH3fZU`weNT)RoHJx%74p&e+gZ^Jy=jq9J7u|<%I$*V^>$2Da+o#8<"
    ";%O9la5`FUymhBd<d9?W^pS$(;@AInPP=mP>z|YePkS@ue*NcGn!x{k<WK(RQ0dq%YC*Ez9xx=`eqXw>Een^n%Pv>9Z4vDDU2U`p"
    "S>uwJmlE%N?ZUWwAigVxjpd9nfy-(@<w#4T@4P1LN+Bvff`zDis-gTD;u8#!cB*wa!8`uv!NhEj3qso3NO6`~oV1($pgtDMpA^wG"
    "bt3qel)$BLq&CS#bR+^;3AX-1L<L(gmUj}ra^zEeNg2?)*2(|#zwln&PrjM7mR-aP?{)3FH&~^o8nFPu$WN{DzgfsNrXU8-xbLpj"
    "9;oIWui@kuKt;{aeg^nZ|G9+(5LugAeJ^Xm=gNJB82?JKa(Mt8O{+NLV;JCW)s)U2TWL#&L@xK|Hg`AD=kGf6Rd%=lby<d@r;~CE"
    "0pX#X&><MO(fc~9#V@f66pZ%ioF%bul(OA)D8k43YS9F9b*&E~;_*Ih-%C39fIzF=b-bVRxgB__4vLr}fJJBIuLodL6<W#2yo)_@"
    "|9&<)jaE<k<XQp^MY==96H7IBkPv87uU3I>dnrs(rsDci=(@@kyBpKQgGWWk<nIHqhf4sxSHS*uIwFuD0q|Bc=}Q6NIXn*k9H98V"
    "po;K9bxk$8(HMR+M!~HpD=Y&@2J~$`>9AF({w5E6G44$(xbmJTK#hBAv`jiv6zI#ni=azZ?ZeNK>GNv1wdoIrh*OXnF|)uyk^)xg"
    "vO3OBXT^-bJbQGOhXG+4UgI~>n%h0wR;h6T-ZdR<lZVuRRSs%PK05ZS+}rt>9(L(oy-!%N<?LrGv$fr4B=k==i$Iy~s>_hDhQo>R"
    "bLononsIn&)MXV9)eJYbx_XLJ37~J7pi3+bhnx3r=;<q^y47@@(svB%cja!Cwtsr7pXo^&^?knwbR@L|6?iV*M)epby;|9$rISTN"
    "ug@pi_xh?DgQ`sF(nTG8Q2}V*xdAj9Em-B~nJwv-BB}Fht%MXwrN3X}wYu!c0=PJ#E``(<b{3NeCe=10tJV4h0pK&XunkqND#L|!"
    "X{)|V-GVv)7Dk*s_+1>8g>eoxQ+AQF3C$BC2+O|s>Ny~6F9>|;B?+C`$%H69ZYnl$R7AR(pGGMl!b)}b#pzq0l8ElXN-4K!iRw8>"
    "KlOJR_B`$K$M4{|%spy7#%S64Y^{sXaoBSL_!*q5`9th2kc|}LsPq}j17G|oKNz!AyNTtY5;dh^3!jtAo-;Kaat>6g(*;*QPm0d!"
    "GyEutd0KvQKEdCKsQA=&AJN5F-tt<Tfv3=6r5w+4?jBI4)mztwbAxRdXxpdc<!125CC=L=ljRgmy30;2&aCMj-SRzCLVwxH7+DRv"
    ">2sbv^f3QMJ(&>m{wVvt3{^B4IgjB_&%|EKWXH_Cz9@vfrZq?o+13F6)GAF!r<egLOSWKhdkh^|0l8D;5T5LSFtFa?d4%sQ!2zW`"
    "ZO9oo-kR%4;HIaGp>OHe988lgUNs+13tyHJ9b+XM1!%XZnw4&K9fhg*jg^ffq>89=&~IexD!+~Dfg-(?^3bhzP+=w16?|G3aVe`B"
    "%@N*rsAF{m_oax!X)D~i=~31Q!J)wZRzo%zM>bLgAWua4xB?splE*e|i_9pvi(_qk_NlAHL6$1lEsz&d``Ueily!41ZQN{tv4`#O"
    "vB-oPgKvafw)8WrvG!K1ak{8?0ul$2tT8V_RflXc>!xzkSu5;d=ANGX-6kNVo{eJIbcEA5%^vfht-X(Tcg~hOSA(EgO2U0=$}L`z"
    "M010&x;nco_bH{9$AIvxmAA$<#Wpg_u^jE99L%BMwQt{54S6`CW8mgWyjbn0M)-}F%3y@nU9OZcOafbsB5|sxAfXmG-Ko-+Om_O*"
    "Z#NkJd#o~`4I!P`jNrZWGEoP>xok|cQc=42t@o2ItXS45uV_aA{Nuf;6wUDYn*9F5p8coYvC~7?k}*B2b@Bz51};mL9cn*n52%2v"
    "Vs8DM8N|J}IJ;XI0LK5S#2ES`1g~cJJ70M@VPu_qVd@>*?s*<ZXcImrYMqq$2H`HmcIZ>>r8nOks<(Pyr|+eFOl_!Y*z+wnE?2(!"
    "in`q-$oZdYccmTN?N6%q(w+UcVeBzZ-_D8<mQ9i>giOW{daPK2T~p0hU+df<NEy5OBWAyLJ(3{X>3UTkTI1#aFf9H|SNNy?_#av{"
    "QIn@{`Th1Ai9E9D13nxQzTZ^V_Ia<fHu7peS~y(_RCz(N5&?Mi4@ff<gkP}<P0xsdvOC6zkv?iV_96ZuBfA$}44&fA?N48W_$-bK"
    "fQ}BmsPt7{c*4#qAT$dV>d;zY4V<z|UZF<!EQ6Z1$UZ~k){_&8R1XJ9>cIjxuHQmqDDq`5b4Kb1=1A4Z=FzA~y_o``t6usp*OANp"
    "uEu1l(u<e0DfJK>j;-F+^|k;ifvHr0-ip_;_@*@guTx6`^s_-7=Jff+!^t;BXGp5SxCO7Wp7)RIVVEyq5Xed`(7*d2EM7aLx{%4s"
    "Z!z^dJKVhc_KfvWj8#vS7-fhmx2&s?)6fYvk9AJ7Juo^M*~bkBy_;^SAIfufV~<B8r=B5mhhEYjs939b1~0teHA<V{h2B}AnrIMZ"
    "ibv+JddoE-CVLXDy2Dos;r{DC>F&f3BpucbJysnDR;STPnbwF_7*8+GCKEf0=euEnjnSQe@+9<Q{#LbUd`Is;p^jLGdTeHgI;I2X"
    "wDsp#sy_Nxzv=pZGaf_8uUFk0{pOY5F#Fl7>BJpOr5%Ag1(2a~_ilY`<8fq{LE`MIWgPmtWBygm;s6EW0De0LxZ~oFbdR)-hT{3%"
    "r;aac{aIptGETjp`+U_Q7=D+b;xT_8vd70R2c>*_F4u7?)<V_jd2af&@N@%T!?BH&fcHpGJ?oe|F9;#$;txes7Q1R&MznN3@{(Ci"
    "2jA(@>F6P!o2%o4!tAOU!e{)wdQhNy=B~CvHm?MQucO3PcqK|Z@R2LG?k?CE%c)dN(q2oaYBH2#5}69P#flq|s<(YL%-iEtj);>W"
    "f9YdhBIDHJ;Hzr+yqAA}o?9RJDZW>KO}uvT_}WVj7+Ono8oo8qrhHO1DaQK0Lb^lNo(7&OO}t*4SY_*8$&7xPPO#z+L(Bj~PdN&}"
    "Tdc`cFr{5x<YAGD(e$ag#hM-gS0f(r5xk+7Xz}osu#*_B^**B1Nw43_B}F)h>7pv68b1W*e*vETp3)2(Y9YRDfzhA1OG=HGxL+Nt"
    "T30ut`)I|g(WUa;8m1<Pe7b)d@tM&zf1};;Xh*i!8J*(qA?>>Kj^Fjglr`<0!hDOJ`c12Iz{>UB1dmLKBQtD@edeSs$#awRpVGoL"
    "rw-lkf#}YAMxv7={p!lXSdkGFJ~oRD;T%qXZ~b5EU-u8@Gn`Jw__86$JjWuM%LT3+h1Bk1xy@@W>J~Xa0efg_(a%6J<P}QQLeq8h"
    "nd`J5sDNt2lAlVO&+6qe@`)R>`7&}`bpx?-LU=rWl|2^->*)yT8AWdYzHceZ(%wx)SSJEn&y#%_V^@$7WJBA_BpY1${%UFyN%MBR"
    "hx9+aIX4w?yP(-c-SQ26%-CzMeELh|Zzl~FltcXEw)lhjWbDKA4mEjd@m;xLIv(G#15iVA%4hX+=5o*#Nvq<oNxMKJuUg467pW3r"
    "&?PBgq+=(o+wbHbUe=qmg;))LAV^Vy08MptBog<$pcnMQdCmGgCANIYKMvLq(pvWWuKFvPO~L4cWnRQGf36UoCm~8J$j@O@AAM3z"
    "ku(9RE(e$}ha$_qYRRpM3Iu_45KPV2Z_h$`Q43RN(>LTX4w=!B7WHK|gUZ*0Jmq*#@O8YU1ddb?9?ZUcs9;u?9Xb9pwM`0qDW5M5"
    "(h0K0y3hIVI#jP-X84-I`HAhk8+G)#y}9QdbMLCwB-r<zeB@b^PyeCb81Qz=#vF}e;m|@L(XG9}L`aX=x#9X(m-dcZ(k&sO$TAJu"
    "c5@JW<U5dpI3&qXj3k*g=f$moT3+CK&d=KHmGxwWd)xQ5)5z}#`nD*d?|H&-?e#R$SO2C9OhGswmDz_r?>ZPYg|wc^VvANHw%UPF"
    "SnW}Q9>1&<D;SZF_+cu<7i;wJ+-3OJbqbF>?XhF0d{>ZMBsJdN92JV#%y6iN#oaAJamy?BrL%+C=o-c;Vx4dGIz^byE?T0j>;;O`"
    "Lk6du&V|<7puU3X5D{&3qHLgCEZ;x1P}1`lT*mk{9aVGfqHr2>a7u|*Guf=NZubsq&&R2D@nAF3ccCB5&C;8Ef6VH>rG(*I)ZyQ&"
    "#UF<V{DpA^n<0vKsbA5^k{9h-+Pgmc7W3I>1F}e}F4cGvV?nu+p^>dR$0;6YYoi_8b=TTDUnEt?qWq{MJyWkhFTBBIQMS$2e;pPN"
    "YbPh)Jo7A`VIJPxu83AjRAVHd&Cv}P9{5~R=Kc#(a(%rBS%Ta<_<p}}>89o00XK}u_-YYkL2NW$)PYUZGGQo83P?QCQrL@z+gERN"
    "OLrtwF>LotXyu#!_7-6PfP{}3pKFs;&Il(oCFZ#cf0HVD#H&`-5j`LU-+Q{fN;}kfp4xy{O=-sIP=&J>$((g|oO>4e0cHz@WiP=I"
    "_5>rIQvJLoEYYjW2K9X6h>|a%KTL4jdi<LA7t5cicuB9EhWV8zk#l`KcKw`BYBS_ppz1&m`#Z4FeayxR>?{33Aw2T_0Nkqqg}}^B"
    "{k85`U1o%(!sPx|xDcclf$X5VCfl}?lwt9#LFh}>dd2R?Xh@CI!{bYbny(?ZQSR%oc+Sy8ve545n87+HUbOD&v^jj}lQgDtzAL_*"
    "I`Vn&I}~bPZyvIyyLQa77B_nCg%>tTr?X19Kb}SxJi)q7YrcHwQQ!0Loawa{*txMX>uo^B><{Rr3JN~R2D|8_lUw8GOS-oH_7EOd"
    "Kjld)2azvr#m(iRW8jbUiZ0CYp-J;M5E?0;_H-(DXMw?2q*jHex<6@6jmNnYp|gVuRoK+@cj>dW)N;nJO#Q>mX+M`JB(sUB=e+7c"
    "ewJz!tbZ0#;3YtI>8oFS#>7OLB>$2RzJ6a@dlB$F9fy7W>%X<;FmbV>7)D<;tzkY_&sG_av`(wvb*5-XC_<zatW3MCTi50iz0zQ0"
    "aDP0-Rx9hlMiH=d04A{E#KwI5k4kgpmGjGmnQm(R=-8d>_deSxg{qId6Nq0A@E#wbgUPIa8})^7L?gb?#l;WuyQ{{cR2OWh#9o_v"
    "aL%r0CT+>I;x|T3bM8SPSUhesR=)KOq<p1_))}|KmR6V>??w?dCy~{bN91>T^I!jDxYLJ|6O8o3$WY$Qmhxh_scz%NL>dE4>&G%_"
    "OIS@=T^;$yIvk%wW*!Fh+vJ&KjgG0-PFFu|gV6BuU7!E!pY4Q(-ZBNwxv|DM_}E!v)-f7;pW9G*(0W&N7t%pjLdWdk-IVDK4?Wb*"
    "$d3U`OwH#$Y@KL;YKguW^4m$_>LS=q<(}X*ANgQPCgerzy*T&nw}ykL1TjX?UGkvxr31(zV;iIXut8zlvC~Bz{`>GC=6(M%S6tA$"
    "5(~G_LIWKlZc5UeF}~g-XiQ;>hbhd)N!?OX0sDNL74%kp=BY^WwV)fwk|I3U#P;Ip%&M2p;d0k>NIGhaQr<da9ezmYt%>Ie!B-O7"
    "D+F1_PW%Vk90f>5l(SWvR?<hvTj399jdZa9m$!`ET=j#n-y>D7CbAjZ-yfnhr=OnAp^JX0^X2^!{<kvxFGrd;@d`KiYsp6dDjaCi"
    "&XvwQrI*y-gbw_BPTv<_1xVdabb{m+rSHA#CoF$ZAr~hmRpZarKuqz%&3LAm?k+vdo~Uj#*+}U;=|TXnqTbqqtz4zbb;N+FKR`4l"
    "k0sirY)Nn@ZP8Iy&XWXR#1bzVT^qkjzgio1#C(3t)szez#Td+%He{IIe)I}Wcvug0KCIOPd&ub0B73cUco|o=?8*Z~+fz0J!%iLb"
    "1Lb5rGSn%-;*Km;ixI22!JBKItFEI|Sfa#tabi+Bz0t>E;l6$EK-FvnS5#^p<HJY+S5_U2>V(~<g%QQ+%gwhI<p=f1{EU>$^_S3n"
    "f8120PmZOhP`r|KqY{?8RqVRXkzbigv9*J(95MhvY9XoKB@Y~NAW=7^kHl&{eLa!#>R4U1Z3bV`-0jC^C06(djZMk%TiF+@=HA|o"
    "%7!8`_eY|~n%;#9JYCn`&b&H&r*zuuMKJpJe~Y3nT&-ssizX5|4*T?1{q0M$3qwARnpJ0BE>==?bjktUk5*+XUM`P<Coh97R*P*O"
    "dH&6&Zf>p*bG@9-&VB4!Ow&r@d*PIC?y@MEBJ9poP=m65!c_(ba7FRqZxbA^`M9)Mi{x>J&{97;?N>Ob>{*X#>qUoORqDe;$eeY*"
    "(Ld4~{o}Iu^E3Z*@o$IXANtcj=+>qC>vgAGV$ui2u;L-%5-34eNvxW049dePQvPFD{E>Tt0r>sqb3sG|P0^aLpYO!VqFiP%Nx;$7"
    "k@^m~P}$`9a_+II1JZlcy&0W`J&b7L982-5c-&$yQBdcgw^q3GX$-|9YV>&$I-A~bejVK!omaJ;l~f&E<PgQarnko`QV7zW81&VH"
    "?4EAq$|#EStVVRq9ldlEg~7oQAx5bhEVh}%KjX#?PdLmO_sczC#*(4+tAZ)5`pL~>EWtLk9fvFrt?^Y_Ip4K?WQe6N{@uPsxu+!*"
    "_`}p?vHc;94s!-LH!r%AZW!C&?;xShd)8@pw~U&2?7>Of_7zotmz<sEmRynB)OvJoU&rW9S7nxgDVD(y+|xh&ZG{?G{(zl%b=6o1"
    "lOUi%IxcHiXS=dJ>xvKdZ#qD2d<_nKL+gBI&upad_7FO^*)-s4#omY7u!!1_ba99-R{TsW`Xm>>bfs~B|46GK?UjeQ#l}R31}h7#"
    "ae?F;6;aQZNeS`uwQPkHXw!pL3#Ry!(~^#hTIt$@KqJ0;$o<TaTcD6_*PsV8>iwo(Biqom04#H;+U^nq2Yn8ImX59wZbqXHs3(Mf"
    "#t#2u)D8{vbt2WV=0z9N1`zPx)7UF}UD3a3E<MaoZSi`{VQe#=1Q|)G)QnG3MY(v<-IgZo_9y0=>;cy7u*iGiIXFA1Qu{6*%O4tb"
    "7z3Ri<Q_MXig}H%X_J1)tU!(Z)?cpJ;B39FFVY^!y@q1_qnf{8OnLZV(WdqfHo3<xJ#I|IZtyWn9H`&(>$Vf>9rdm!MUgyIT0PI_"
    "`#a;Q_RzOqJWrz^-}m%_s}bv)R6G%-QX!TK%v6U$x3~qp<~4T+fb*sQ;*qpLHu>xnB64JXJ~sEsnHMUkAB`jDcw3~KKD*;>I%K+<"
    "YVW15*jL+Enws5@yP0QlAvR*A5r2-GB(|<n@=>NxRQyrt!QIcO%i<s7;@^gcQ|ho_sG1JqPd)`)O!~yuP=?CmIkj2(uFcI5^SNTa"
    "CJ=;1`ltFz(b>Jd3D~{43e%sr;x~?lss}exq>YLmXFB1@E1y+nr*HQ#O37dnh3A)hAG)vphTizDZY$A`6O_5myZc+IQXFEhJipg1"
    "3lm`*U4st(WBjsJ6R9cZn3O*FPbuU42gRhLWvRPk3|SxGE*e06Qy)sp2?WN#%;|Tj@f^O=|5+b+vp;pwHQl<qxRpbb&y$B8kq*7a"
    "P6WK1oeD!sRdGc+_$tw^=M-=b5?(e`bek%-QfK*I;a{tR^B+`B^>b8OgPFmGoP49PiX30`)E^phYoT^T+tsXGI0&o`wA~*W>Cr{w"
    "Ez|MvCy9zOzJ9EBJ!8Y_!#9N7|Mjk9@?wn=?P)jjyrFl-tw=_6{Ry>a(3}OBUX8dDC9ax#r*P0xZX-IgJV`hEjJS&;Fm^^1f&?#g"
    "zQ6V#c}O};=or#qYpS`l$Zd<4QB%6Pv-LnvUy+3W)B(ucAkYQ#lgy59DQ^y6oOFxg4s|8x#-=Yhk2cPrELK(ZkTz3-EuCIkkU36l"
    "I9~Kw9RkJt@DKXx<)HVe+@u-mW1tJP5Ezul8(b^H%=FO>JG7QfqW*ihruC(@#j1isO3P#t<WuCv_cA^)t%xlBx2mpEQlKVEQDV-n"
    "1*zIcQ#Qb$DBe7{gjm5Uoozw%EyU|RNG&fnMdvdq7ZvGgNdhU9)Y6yPkKVu9laf63#B<C%N?~#cYd!1v5vLV%o3v);dC(UWXg$Ut"
    "Q-3;pbwpYv!~#&8ddvoW2fw<QR~=p-vfM5Qc~3}B=Wy?t6*Ekssl|x;S74iHXN*?ToB}0S$IOEA(sSgrUkr*6l>5PvZ0Wg<=Cj4W"
    "XguZFIY+chif7WvjT@k;+&fApE#-*^7AK=3@mP+j;9yLN0;iKxcOraaL8I-!bm$zsH<U@mLke%|YYQ&!JHz8VRNeFU75?JKa`B?W"
    "Q02nE00V%?D!!>RkiNrr0TcA@#dg%#`979Sk@f()ms@0+c7Q`E-?Aai>fp}ovFm?(6shWeoar!IY#ydeXfdUD)i9o}AK*JLW_>fk"
    "aapX&PA8_9LG?JI)<au%`#I29gY1w|Xs&h+535EQLoYk-SK^*m?fU%-l5NJYEvKfvpUo;mo^VHw3Sfzt+E1bIyT#LIc|_q{q>Nwx"
    "z86VF4eLc$X5^L>0YWC|KwE{r(dx6x@<cLwcuL86YgS&EOQ1?Z*YHwjCTE2tp0H~R@9WjRSPk<aKO${RL)Q;j`YssnFAzhEI~5D>"
    "N$5&l)QlMuhYK4D3xZ^!V!ODaU9?0ISrR^v;^s5gb6@UfTB0JWYD{@pv6MQ0!}LMQRx_6hBe2234|Mj_>6d`NZEBWf<}*}#n@KAf"
    "QAl2zFr_ZzhwLrYXBF#eC!3??`-52eUu83i!<CM5e4D3Q%Ju1j5Th!V$oYjmO;ay|;wY006c(3%rGKc!$Y|B`VDUG0bb$B8a*Xev"
    "z6uhRG>1*#9AI{=D}x=DS&!n)O#XC*$31=QEKnuYr5Jy`sLhTzj=4UxWRa^w@C0{Jxn!qv58kFF<mA1uoW?;?R_1ONHpx(<cBgLl"
    "3Eq&u<L<#(X0>n1LsqW|@2`b1y<t(WPsRATL%PQlPq~8F`<r}Zw9vApcdgX=92z52SKF^UR9Fsf%Kc7TSh-$u50h^2M|n7?F~09o"
    "hzS_gdvsM+hpM{F2#m>(XZ04X*4LX2aIE1&X7S=)>Ng|bUyv_(H`+$Ecltg@x(3rQH&6k;s`AQRmzZv+<YaGPcsf=B!u4DSL3Di$"
    "tU!uuGn(|90cIMDSMM3GBM@kQ;@e?<eYek_y?hJtPh*ibf5%V_U)cpn+2%3S-!h4q!mzn+!T0uN!3#;4oB~<Yrw_HXSksF^+#*Ps"
    "#ObqypvnpFz|u`aO_qod>12S-VByvBRD_2K>~K7d1Ph(AJ3;rr_!Wy>n<s3N`<ew?nx}8!iM<W-v@ztHQD<5Ic4mh<(O3n3)}mYZ"
    "?X2WZrYI<{81|rK4>O0_V&-Ra;AC-xz>wxK7A+Sr6RVPQolZ>o1<73SgaC1!8P^)3T}qk3{e?#}div%Vo)&R;7=U(WXQRp_cXBBm"
    "`+h*04YB<8KoTk1A&F8M3S+CZi7$n9Vm8u&)-9>UsokV~n>jX?0+Y$R1cIZmU3b=vrdC6yLBp#}H6QubG|C1U9uKTS8UMxr3L&Oz"
    "w(=3zscz`&m44~?AV9#-tWcQW>8|W=CGFQ`){~LUbNNo<BA7MyCOs<1V#9nDym3ZGr)`XeNCpxy-ktU#5P;4Rg)|Z}LEjkwOGz}t"
    "irO!Oss6~{ESA^q5WIYx7q4a8Nr^TPHI+`4l|^Hg;`Ll?4u;?z+UbE--(%)fw_VM>*1x4qFG^3(`D>|yN_Wiqy^I~u^7E<2#w-N3"
    "6K`0{@vlj%M^b;ctj}zKx90*wR^JV&=B)nAmU1&#htN)fQezf%JVEkR5ep-DoFu!5k4kG+=_V{I%J7O*a`2hL#IOIHl8MErb5msA"
    ">Z8lj3F%H2n^rcbs_?c-wWJWI?sBS?>Q9>vGr>Xr0b^G@tCui9xk1unxaGvc%2n$&xPR6VmfU#c8<%1Qj&7ZwF-6QwK37pWeqo+G"
    "43i&lXyGru50bG2!U`GAK_6((oX(ANI+5+fnRN45FGMtQ**qjP8kVMtHweShzbIiFB6rZdp`n2BkROj3c}u$>wqmdLwZt+>zXo&S"
    "Q?f~vJC*0fV%oQv4X=bs4B)m_O;>p|st6~#u#Q_B10uVKYQss&-BLeKrNsNf<HyDGNsj7fAvfKlo+rtn?&C$LnFYI@0XR^VVP}G("
    "L}aNcS^!vR2a=AuH^`W^R*?(b`QhomwYHGqsy!sO9&#7TakULRQJ8+bFc{>@G)?SmeE*f>q<=}yduot9mU78YEsduxWmcB-((7BP"
    "ii$VhEf$~YXC)_E)0Fm<(Vw;Dv6l0a=F_aU^#3n4FA=%+BBy(as8p%M<Jn!DQNLG%a3ef1P92BDIvYLSip8)0s&Dors#p5{eV?}9"
    "qWFQ{OW9{?w|VV5iJ;3Dq4(Sf8#}~7XVq8wq#xb>d<&Bo$?bh=vFKwZ;F?kp-N`OJ!r^=~N2F`(?9f=sD9&<F7Adzyf_}ChZBTVa"
    "l35Lzt1U*das009Mp%6xwnIM@cYkpy=e_mHy(N2naXT4{dU_Ko)>;V_uQ;%=mru)5gxwH7UZwnNSC96vmQo%vyf`G>rT&_m&1iNh"
    "v}ldh_&|qi!x&x==oeQ=NfpR^-4GH@$MkBlb6v_}WKkqN@is1AZ&kVL@%dQ;l_A+!As4-R*Fy>Y3^CYNKgule{$3$wSH5#2X`7@f"
    "MT!rfS{i9z9j(Quz@cZZr}`F8l_p$I&`vkNGU?gm2lC2^MTP!2-lCWA2U6efm>t=X@RsFa)hLvC8<&A`DiJ{^*2Q2DALAywU+yOF"
    "IN8pgFi3{`rbMQZ&SkBe(_^Ypo{N|zXcBQ(N?e`7Y!KRr-P$e{lB-!kX0Uc%x{bu@F7$QEMoUHb{Sj$_AJ$kcdmTDe&QQ)%e(Hmt"
    "E1aWgmy77eI(q4RI~>9q{=k8Ht=f*%_}72!Y*SUiHCi4^A7w&VP-}PBwmxgAM5@EgTQWmE=D&41Cbn(1(vkp;yFn17Bq_m`DQ`{?"
    "JKd}*%PNN>v2brqUfXNgnB>i83ws%p0O;1vN8O@J$v}NirfndxKHbd~ve4~nVt1q{27ay$)2DP6vTP>>{7<K8z)H?xzgLsRu1`+p"
    "A}o-Y)qO{RfS}7!5MrGp?rJOfudZ%{o>{ZfGwWNn>qzN}Eet*skVs4H1~8ayCC_H<aXfgJKgy3Plq+>y;X=dfLTFUxo$E2At+NgM"
    "nO}DyV>5oHhjX^DbT;MHARb_Jb_UWBqo?tS2bD}kkVH+FCFPXz2dr!)I`H~wvxt_3c&h>X7$pm*3LX9>_}sk>)Sr#}90HewejWZX"
    "Vd8$lzB}#a3lA=uT`G6=O%D;0mq#_qF(l%klq+U938(D4jLjozUwgRi&GE<HOZ(JOsZliQwIfazMNYpfA#!2cAi1K@HdWD`vf=dy"
    "aJGZxGd`<^8~KiJS21f-EHB7O2q1%sg-~?G@~WL?zrLko{>3MGFYWjbWl?l%&SlthETxlIX8n~(ZH)GyaoIDv<0}q8gW`06RY#>b"
    "?-WB?W$B>#X?;?%jLMvtt3;&^K3_Oa#!#EWJ9`|wFK$_j9eaje^DYMj%*eBL7abOkR~{gFc<-fE*iw475fnzv8tRSU`{`?aE6x2u"
    "Elp8xatQgrombQYMbqWJ3J0$hM#m5WaghA5lSdOvSUS;Ka;;b1KtZUbt@!y-HfMJSl!8>1T3kFMxdB*N8^K&38Mnn^w@3UdokZP`"
    "rIZ$X=UTJg&Q-c4a?@LO){Lt@vck`Ybh)Izo?Q@U9rgZ=_o}3(t3imF3rGqTaR^ihY!`Ngaes6(!qiutP}u{1uq3*kf$XnS1X9{E"
    "!uFDBtHtw)2k|G%x>)&d+wx4%#Tp8hhb}^L&G1ySL14f5;;l0RHq`N_KmH_Y+44n|LS>C|LYAbisY^=;XfNR_qbUuz&K?<OyZ0KH"
    "N~j9;a_pavgUgP55O;M-54B28<yA@C>Rr~~6HnuZwCY2GM^agwc1q={7B|Z3Y#o3m+;}kW%+omi)|J<KSNVF^Zz+v%r?5O(VSFiR"
    "zxq<<Q-+fu>UlY+s7F(wF5}JnRz-xtf9Y<q6Po6&?T=lYj&`DU4)`XlYx?%8=;&^?NdG?RwY%x8cF6ihCY8d;K@<LrFMj^ifbu>V"
    "y>WZ+%oMWsB&@0Z;(0@rVT~<W50t$pdJ2_-wZOrjSvXin)Tv9Su|=*AKBQ;i_)fX0FZWV{JGb_7i;vQ>+jZL9;p5N{e~WaYUOIGf"
    "FiujmJ@5oDw7-D`o(2hI7Adw4;T^R6yji(0-TzJsuvhZM%Ex$_9bu~ir)O?x%0|*nU3FI+3|BU~t7g^nNJCSmN}K0OLiX$bGG1)g"
    "$oo-I?xeO<BRTh@_d_^MT+4718thD7jZPWD2XsWsTat#^r$h%wq$9^!gdn(`Qu-gG-eo{JSnuxLN2kp(s^-D8bbF)vm~}zq@X}k&"
    "NU1n7`)M7Ai>dzE-yE59^<2?_>Xq!_nUku%#oInq@D!zvy~W6sb`MmMCu#4h=&a<-6?)?B%@SXd6_aj2mwg<DNhB6JIJ>N)*w@Wm"
    "WLcYQ9{gnY0=#r8($B@0$Mse8do4X0Oc26V#&rJj!&$uK@(D#3fG)uOmN(<->u4t`RH(Znp7+QuRK*oq-cE7Tk>^OVCI&G4N&kiO"
    "UDe0FwIQTV>R<nCtIr38`a=YsJ~F^!h5)4et;U-`{WB?^og*@w@)x>twvM`=Kkxnz&a|FrvZ^RQx>3-vIWB15g<@&d9&EX)=RTp>"
    "y4dU{vuoX4`B9I98r|fycJ95YP`{N<><){?j~!=WS`KHQgN?-poB2v|Pvyd7>M838-v45@2X3XlW?4<WZ1QAqhYDW0+e&QfyPT#|"
    "7xwVR?(~06wN#Lc^{@ZZx)G4=7t)`f*;grJXve;aPL&b_)#aXPE1*{4xZwH}4t8%jN3BRWAC>CoEy-)^sCT>Do_99->&vS;Dy2nE"
    "E2+t<K2T1kkWkA((Z0A!?8(m{NEE7c8)^X_ar(v49xtj%ZrI3R%id!-q3v*-t!!4oNOmvC2V}7>1N`N&aPh3;U)LLXvyys3NYsQ<"
    "mB$#j_KhCZ^5<}BYkOC9riY{xagwr|yIaNFVsPlfE$KPEAPO|;4pr9Etx4OKu4?D%cXM0J9(-etW9vr&(h$Ej(c|ey<t}Qc>e>Un"
    "B1E~}`xvuz<=!bShIV2gDB=F_=$K5h=2RHzpRcfik=+YJJl$$!M0k}`)v?HO6!Rfrdxa+^EU~vw{vx{hC(Rx^oIu)Y4D<T+E<JjG"
    "h$)P!WTQM(@Hmn{$#_a8B56I;eA^#7XR#HF9nj6!7XE--;?1R3MR&E)#&6uvJd}-&x?@yWE2%U#b}U<7ou(?lT;|}ER}X#@W<dC`"
    "=5$`S+1@~jx7G97`=UxW=+vQ}Nd&uu2;+gq*m88g-Cmh*1)Vy5Er!{yJJZecXEPEvOO9s2SY=b1+D=|mS>!%|df=FkHQDJw8{6*i"
    "4>dL%8R<s;`e*v<6Z3m?oS8F0#2e?JiVvEKp~iJYk4&|_rWJ&mK<5mXLh2m#9+rf9_qPXaAq;b=qLnb&t%~&=?AWJwx8v4GGQXU%"
    "LMLZ{v1yo!D06z3kfA!>7-#7G#+}<`RN7#;Ax=Njxj8lFNiox1VlJf8f}i#H7}!}ugJj#WJbhM{cm4Gr)o=Yj8oO3i%t+Mow{mvZ"
    "D~Y3rf6akBRY!kKRf-F8t%^YZ7RFTRUspCvoCy<S(ucq5_Mx_aw}O(~_cUT3B`2%h{=uVakU>-wMMP|OUVELy<07OKQ$De3m<0(5"
    "p&2haB1VA_(4OQZrJd_mWvac_9UEAHHHq6_fN&fNI{~i!$a|F;&exB5oD_;+4GwDf9A2pya%kiC&xSx|SKSgs5h%j&n%wq56@@|s"
    "SuJe?+|=#*Ugk*T0|OSK7G)!WaY^I3_o)NkMMu-Q)!et`<lgY#9Y{R?a=)a(2&8l8lSAy}EMki24L7D=<l))hJS)>8Oo2=bTQ#Jf"
    "sWS<{aQa5dD$dYnf4VD<uQ^~BwJu1t@6s9+9w{_zJqND%sS;uH!KjAi-60VnRh<R%x3vHH^jk=Bui77)1ULi;5y(Le^S#FNP2ig*"
    ";?y;crtpTPKWKjl$VyV!mj&+#Z)vIlHqS-h>R29B8q%Op_q%el))H7uLCsTpw(O|ZmF~<WPu{AMe~J$P6;p4$epfSV7a@4|-$_qv"
    "svQ?R@u}0&=?tTij%SyhJEcv=SP^|bS{^^@hk7l_Oq!t<qf^r*8-}fQ6Q74L`%<6wS}|k_*JF%lQ?}Ft-nnLJdAafoLSX8Fo<p+H"
    "1>*t2EFW%SX8OS$`786m-Wq4cH_HmZUoe~uNk*_m>9HDNR6DbX=E&+;zZ)hhp+k?DOUU06JFGJZcN=o#e+=P%DqCg{A9=+UI4ns;"
    "6e0UA+8JsZOmA88KZNHwODFg1?q@~=GE8=HGKIxBdp%0vw&qHo5HJ3zS6#c|E9Y+v=(y@IkGxV)TfBd@2wZ%mAlQ9;gp#*%>|3MD"
    "84zOri5Xz6JHbm*@wrI*LLjbR|LOQR23h?2XaDQJUo>!?^xOZDlFr4i|FicqtK`4%KO4>)epH+_c-xiP8MzKH$?{g_sJoL;ZSBFS"
    "I{T%#k{g3vkw<RuPi1z1NRfxSI|c*ty`LJ7d{+%XxJbZtil5v)UDnQVE@?BWgU!G$Linz?GIKxAd<2H^Np1O`6CZuyU&}22j}$L$"
    "e(^uMch4}Z`D@zi`AQ(wNvSA&M5sDCTxvztNWv?arQ}YqISq+NU^8X3mpRivJp9#$y~$#1+2Oo;QX6S0h2WL$<~(mIeME5CKI`!)"
    "cDtqV@^p$<+1yay3Nu53ZZmm!kj1-&Zg7IvMw_1kyMoSLvzE^tI>mhV^>E_--Mh(i*#Po%?pV8pp@`Fz0(NT<Ryyetvg6i<dnPh&"
    "s<Ih5k-|3_zH^v}D5Dy(nl}1b)xJ}c8{b%soh@;oDdA1Pk>#&{&x+covS;B<rS<*=I$vx)WgF;O=brZFS|j}WoSyQxJbeOdgvF0y"
    "cZZ?!;#<@YKWg{q-Ze<a^sMXpMzgs(TuX-1RO6Inlx==!%5{&V5tw}Sm?)fteqn^rd4%7Td3NZudhn>qZeF`mQwm}-Ek>TsRf$N+"
    "Gtl$Z+WJHcS6vJ>tLr?2JF}P?=husDn5B;T*q1T7(p%~~X-~^z+fWYRTPf~n7G0e@Ayji&nbUh7u4kIP@{-TWB1JKK^CvP&PG3@z"
    "leaRytJYK3U59xj*H?WQh^)B5T9a?80?dX`Qijg8QJ|}g@@4(*9QVPK>CyYT{4gScW^&*e-6vaphwgVO&B|28)~t(EoU2dQQDq*="
    "KojM;qxb~pTZVcam}&DV-Kp|AwOb&MW!-lj;hwC^;tMC;jhh?5XLo;oq}_Nf&sCMDa|hDPH9}&3Wyh+}{4pKBKUl*{#*yIzy~vz}"
    "B21v`JQDBOe@5jx8DN%#H~6oAdcY2eiMYK!PZu^$DjYt+TBryb>M7<o;yYGZo_{rE>~V=Kx8jQjb2s`UO+HwbwbufS6j=!Vr<Mbg"
    "8vKlwmas2ZGCk5#hbtymjQdpGpHE~r>8^ijGu9@O|1kQHXU&82X8-Koz0Qj@sGV~aX^UFDpK4}s8tLKNW_2Yyi88dk+BhqUb?fzR"
    "5qjH)Ql73Y)rl2n-Gqq@3-D6p1^=F3;GyqH4w9EL5{S}<AdeL^5DwHUtUr|=%5<6=DGC|5Vi&9pUjiV)eO@<b71Zf3&!rL1buLXh"
    "e+lKzgBRV(o6PXM?%g1V$C`eL!8bRoy{A=cZv)vlpXX*;G|1WMDVQD<sa3*;g1<g&6qYZos5+ZW>~v50EI+XHG*01@go_kqJug2R"
    ">b8F4=IOhC2w;?!nI_&wNtf4{{R4QSbCGtG27xK$l#D?{|B62GIqWqxI9BhI&3zG`yR9<b%5zuW4{GI!bGy#Kz+<fqZ~`H5#+kzV"
    "#^LVBk}IvD$8z~p#u!JuXZdO$u6kM>!~N^(8TMAGbLLOa<2D}&a&WCQ?@8y&VG>)1CS*ESnXbf5!0)=H)7a{ky6vJUanS5QC>#Y6"
    "8H^|bU$k^TFwg0o;kZvoT8--lcrLi^!gk$!pp!HlQ-!d0i*2Gc=_fvkljQl|y5;EF0w`8aqBcq?+|C=Fkbp34+YA;g!9_{g?POO2"
    "a?9aF0)1A;=nPuI7UJn!9Md5_9aC{Ehw8qL$#{liEX7Sw7WLtkN0|g9c~Y@7Ly^}+WP#BxoRzKiPKtrW+SwQuEGhkn5%sxPL(jhZ"
    "lQ+C3)q3QM?ZTLw<y*O<K2Td(B9o^Kxv;?qAl#+nypC(Z-!PI^Y9g|%f>LCuiUSJE9&mZ@q_X={3r&{F%L`-Bjw!JA<SC^#(nOt)"
    "sY@LHUGLzK?#p5~!vn?kxVRsGA83>PDWM<oWIN{6>T;G$9RspS3F4V{?&YYO@4^H|i$9OGL0qs*CmwKHG1+6ni`cIgJKntR*qM`r"
    "S8p2--IWcA${i!Y9sWaTpWxO_4S>pLAiv&q`W|#&DE2kUs_i#PFQE4|y~UxqJnDGDCO&3z87dRTy;GRpV!#6UP=CvMrxZk_c)Y*F"
    "oIVZNgxI~tV7EYtG@H(+!{S^8uol8gI+}$Z1#{ones6lOTwc)KX{n*sL+<p~Z7x(a+V1SU{l;ABgwJpd`1pr0qbtBLt41g@<-C{2"
    "tbP$qu1Z}Rs-B^WWP+ahbgrV(ZPX@9DZTRfzE(D2L$m;tkq0k#x7_ciMG^46Cc-ec3mlYMDk@4_iU{-yTVOXh2y>RUWJE`dj)$<~"
    "P1#Kw88hvfeK&%JRrh7}f&91k+<<F)HNP2|6*pT?GbPT&<|qwei%%)y3{<XEs7PIpF-hYgx;KNFJHV`}H`e#Y(W$NB1l3p_x4buv"
    "?djcMk;mAX7Ep!J*y<qVl#8{?qM@^DOeEmJ@f=m}hU!ooPiigDY_+TQDHzJ>6S&rz8?inZMA2kIUO3y}3O$q`^j1zlH$PO;#;WD6"
    "*m1z#Cmd)iLi?53Jmqf;FKf%{DmQ2ybAs~_DQPsNYLb4ImNvuwtONHIdbJ5q9^|j}eI>Zq+k*S%CLq4@rBk%e`~-11JSn$UL_JSu"
    "GSo>w`Uu-r{nCy5zHsyVs&(50&*HBd7vnx`cbqHgXzlj5u|kzjBd>ke;xADThADbxyXmZh4o~q$99bjGrS^F=97sA;$*6Lg-rfL$"
    "OjYCYl_xE-x;@X&*LC1%PY6dB(;tQaR~&O{_y5uLZcA<}Te==7o~op|dhh*+Ac!I%f&eEDRbstOhaKVF;b=P?9nlvK-|5Ai|M!ms"
    "Sz5g>me!PtMS?))$Z_}&qxkcwF0bSvw$T^y{3<>C^eB%JOx2{1;hCq<yeM62`5{p%B^HW4vU8wHU4Jy);-u8}3xLpR%DYPnZm3T$"
    "SpS~Cr&~;j@J7XP+`vQ@7d<n>Fgo8X)CezdDz2#j6NJGXne=TcmEbCa7COKtELS@tzIYf`*Q@gd6gy$kLu*%4MGMcRvs*=En<+zS"
    "X^Ak9-GSGQ-N@Sjer^WV=33Tx0=jjAq0ahqol>y0Yc>!THG)s!;@2%tUC^pYcT>wjTK;yBkWcfASfha3&!q)`*0#-BzYS6p)jz1U"
    "wm##sWYipoMt`DJH<;-_PZCBCrc!99E6WA;upXW?_#Cn|R8%Yx*AU$8kP0F+?}BTkb9F$b>)R)m!t(wbAmFM79Ox>ZN}cRjsDdK^"
    "^>J`&J*pf~?<CL;DdXIqZBV78!w0dtc|TKbb*A6pd!1I(n>s#*K&wMi|I`lSUBoC?=AY8hEmSF#r{I{4<<d0h#PHE7U<gE2c%lk$"
    "Zv8mTPJkhm<~8rG&!%3dF`(<yiO(dly@EJQ-$&V`D1wwbGY7JA={v_>GmU2_^$<#R?`ah_%KF~}7i4GD!6R8H7v)jkDczEN+6Y%u"
    "Hw2n9mQaVb3iEH*w2dHU=m{PB;i8*-_xQJL0hTmf^MwtVGG~D5t=p|LmoFH$C@s?AON;;AGdJbeZz=U^J4%CA;eB>tUm8CTj;=<b"
    ";Aqd+wKQ(hInOir#+~?f7qH^nX91|EG3d>2MD4~MRpRxLzHc;zFM0f;@IQS@G~E4^A%~Nm=9oIYqEFoLX&mW*U2Hg{4%9DY-|Y7V"
    "xxaa9o7<93^>1&^52V2>OPay54c`X??=5*R8g<M+QcN<ov#H~Z<Za09C1MC^B928{%68?g*xj-aU049baNG#BKBt?-#t9vP=rb0|"
    "=!A1H7EqhvK>zR<poMP9!wM?VODeYrA6*%MR((H<aw|P}=ac{@)zE5ArO!9&8%;j7`UuwFel|aw#f&f-ckZJ)-MG&SrM?E-B)aoF"
    "Xl$)DrNE}Y8R#x%FK<IPR5LL+H|2XMsi=h)Wq$Xw9Ndw(2v4?^t*6@{!d9yU7Ys=lkP58aVW>Y81%PdId5}eguA{AvX9OKk%*~)%"
    "{_GKp*r1L-Rk>-MYQ`R-V>xsZaN5Dl;*1&shT;aEz$6^|n9oW(*e)U|F;&|P{VM2igJoml;p!t(!afD=Z*qDx^lCTUr?ZbJLnB@B"
    "rxUhgCAvl11w*Ng{4g>!3Fy_NM{ONB;|hz7o(#v?bg>b#{hIQFO+)_S>dvt8evy8?O;P*M)W6p`Jw24Iszp*~<EY^Oro-xpu#J*S"
    "PHeq(+vB~wA$8SqQ7Ll*ku4PsiOO5vYm_g<paItIteNF*RBp4IQivIyoysHcT&K(ow0X8R8=la6u9}J$`c!X9C62MHH#Sj|EV_Lx"
    "Uq^Rfwg2tiOuBfkZRWdJ`RZtV>)T82)anUsj{Q}lAQ}|1C}d-yRP`m;S4bvnA2?0IMi_j%UVaOlyZ}8`1=s<KdXrP=7MZ7==~BW1"
    "xIhf;u{){+D>zmSfvr`AxApx|`n-RF1nH#Sq5M1<wmu5|<Fxr~hC}*F@ytAf%)nb0&(z%|6r^jEwq+Ey8i;6HIQ$Amk=E`QQ=QOf"
    "D0%5wL2BEi`iIe+zQ^6I9c@$xy6LVx^%>zb+*n5&kbjgO7Z*MuNmoEKHKV)0=hYto+>LwPB<Kah3xy?_PO;X75jzWHOd^|Vf#x$>"
    "vQy)A)uruWYor*iF;2WltQSpfLQZ>>7Q*r1l7rS&9gjX;$Rxsvf(a58+qxe8oi}-_KQVjei|OAbPgKwA9uNrK-S_CT9ny={*-CG^"
    "JCw?O$(Yalsm?3VqQa1V@L*H)Oj$w3C3c*yoh_v{^TWkA-J_FW8n_F`lX^FYd8zH)S5#Sg?WaD=*m7!LIE~+R<udoKgIt=H7s?Gf"
    "blYe2$Msq-@mMU8jI>hkRCUFbNyE8mmmcaNPivyz#<<2$RBY(x$f|e|%F9wS`wt)&jL@RHmd=_tj=wX|`^i$&7cn?Zs^N-nG=_Kg"
    "AbVh1s*|aU{DHo9M?Yq`KhA#v@=B@cr;R?Ymhf96`(ZHeXM?5(Y@~Xy9t5*EjrCPC&M<X~%;yYVviUw2c;oIeDl`ajwNT9Na!4LX"
    "wa6LL@>9oib-9QOkCm~m4QP9+8Qx|{Iw=_;q0@1b4m53^9A2DCtg~mAc<S@$($DSskJb8D2++rN{#FT;b>N5;`aVS)sJ=lL`o%r>"
    "T!ix?w&GjeMts?(wS8?QJ+Cgx^-5tZBnlOHT5&tOva8W!RRu`Mp8`#*&S;=cs8yUT=1KS`W)_<%>jkAxj?a%kp#P5(S+-sm-v$lM"
    ";CfBz&vf(E$W*&itW9Ov`lRmITwFl(it6ih=B#f<N&2D76-ak0WdiHjM%e~#=gy%h<r7)IDv?j+eEj<_W1oj9cUu<(TY9j!bJ)7C"
    "I@-k*?Pahre12LZBop;0#3%><T)XuIjZ#+Nim5>+LMl6}8?6t~J*w15sS#%9)@0t!&w98p8;;)~<Go3|TL3JDFbAadI4TT$q@s}Y"
    "D<$BEbYl33SAXf!l_I)m3|YUc&VDmS?AABkv=|Xfy~9-JvqIzd?4h9(YR_5_thqNICeBm!khuBT62Mrsk6O>|y_P(^Y3wPYhZzbW"
    "Hhlrz%kt3A>VpYii*oSO`=n@s$RxGJJeip4?>$0@Nq2cmARBZFjY2w1MTmUln;gw+6E8m=QF3Vn(;MqQa(S}H14}uvNz_M+)JTZX"
    "o=Jkxp@WIv!=}rC=Ch`O^oV{17`gyAUtMHOeb9*`;Re3_L!pZi=a?l3h8EeQ$tfwd^5|Rz`5MQlF@+(J_bpRd!S`IiaRyE_U^GjR"
    "{#;{b08G2j>^iZtt73q5&bb-k5*%%t0P0ld0oY3lf|{kZ8m@TWL8~$9h)b4x(DpbZig#{Jp>pMEP)Z{Neti;>S)q3zzERit8BUX9"
    "ODd6|c$^-`r86k8KO}5(nT<;70G%L5;4UudL)Z6Fu`$;o&ymIMp|RxLd8iva4?2g5CUie8^`eQPyMuKx3L%;;{?wPuh$M7H+(~!C"
    "nW5Fy3OE}@FdsB7)WA8Zr?CbHAyC7`s6w?q!3y~5F8~EoG1GtIW8-VTJBPgXse;p+SS{sl{mTGOw)rCfZl+RY0&qF&+xk!dvK@~@"
    "=j##oraElY`HQ>qf(5EK;kM!$jbx@6{k0b^@*?)P1-LjN)jKDTamsEAqDdAmRKU=35R85x+LD*H`FW`WJ9IG|CMB8aIeftUUH6`6"
    "+}eBDu~<sBg~ZLf)%RXftgHQ}dCnJ^MD}e=wH0f0ClB*5l$K|xb6KZ?wxP#YnyizPSRENRj<9P83Z!bO1QQcYYHL5ylw&%-B)#ru"
    "so=^4`9S8YDvGIjbjXcpg%Y3gfN_qb*Y$Z`1@14eqyBALJ@Y;?M1ZfccM%iO4+#_+@iKq<XguBz)g7IkDK*eToX2#q?msVnT4ytc"
    "V<gM7R;tq}9l0uw_V1;~1u~ukJ{g5_;2Q>`WKw)E6pmbSeLtzaVVHh8h-R-%C%V6!-wutNNldOH*MiQX?0YKjvG7xca+oc(`Bwgl"
    "0gJ?Ig^C9lraP?d4?*g#QZ8k96%7j!>kV|O&dT^By{-dZKYQe?AAjC2!KZI~s-tue*mUFWHBLgv?DwKc^M$6rhe~Tb925B0ejPCU"
    "ML+ONV`l{EnHj_a$pgqQf^+w`NLqTJ(n>l2zuw++Ag+~er5wwCXdlW3Vx^qyk)n{%OFc|C6r5l>$A16E2Ldw6HpS@9y!Fj(hG5{|"
    "{v-t&9}_a|Z1S`ok*-u1jThH8{gvDK3D3~@H$d-}KuKk~GN5-I7vi{5yJ)3<#xNM_r+CVqj+2B+JJJ(5V*k&oiAxSBMI*|+;*K+V"
    "62q(E9;7^<sEBPom+Uen$-?ZOZ2l7&=P2w4qo;mgV$il8p=h8g>F#tC)j>Dk2DhUti+!qlrt^LEqXAr`DZ)OJoVOkzS|hGaX;n(y"
    "cDIqnkF=uTX$^8w&cZD({8P<OB`T+4YWKF<zeNi}`BeJd8`IT$rkm=>H9EriQw8C3z~3M}tc!0;S{dZGgTBG~tW%^vHm#?}d2Vcg"
    "5b2=qEx0b8q0Oh(0TI0Qleo@e=KQT}itaQt4pnU0i1jJw(}U6W>&xSl1ns$%{QBt3<$_C}zLBXg-|j>+s*7&5kMZJ5_&5uLMmrIP"
    "l`1U_yuN+j$InUqrO%q3_U-ror>l4nQ`V|avd-0n3PBc<`hvy|4&!7Hgp&Jmk+{n280oEuv_fj-20k3I$gdpDQ{ti)<hl_Lzar2f"
    "?bbMM^%l*e@$jv3MUQku@6jAqurS-z4@`R_kkLpAe7MO|tWlK+fwDR!RhsX$`3P4hIZG=I0G9!5Q|F#}B6>J`j*)Lordp>grq8|Q"
    "CcxAnHQOAn#dfIcTTbjQPFpVJ&{+;`hL$$D=`-i-L-1xdDZ1c=4H?WjM&tDEW3r9+)h%Kkd^HQ#+|Y7*n#p_4$XH&(lx={i4SD)>"
    "q3fjMZ4Twve31WCF30WgWaw(uSb$1h1TK1Z&N^eaQ4i{deiBFU4HH1(L<ZobjbQ8%^^i}09e=mx5>kou^|s<|3mv2f3BjNNwz72H"
    "4Qy)tE9NJpMf}0&pl_Fq641L5y6!~mz{oZx->YXA@V~P^RZ#DSIBkS^db*eKTmvHxc+qX5$)_**Q8#VwNnMTBYHaBp1bkfr$0ehe"
    "{)#kh@G4@G&SK;x@mkPkf_Ul^NOiuwYwGsxqdXYRH6g4xy47-#F|fk^&5uIotlDBQ5$j2e!uQoH*|a3zjD*t39~)bpHKf)Kh(%PU"
    "LD50{S+?rZ>4=<7E|2XzTUHp30*O?kUDnRTlE$Dksc@cCF<nj}?4v+u_H%!U{!N68w8GF}Q|SN%_hXTCGacsJ$(-8v!W%76h8}1D"
    "wX6$^BY*44aSDhla;0F_Ku75d@ooA=Ra5<aLw))JgkPy<1uH=8^7W|^`r-a5>X#r>jXov>^qg10@=tG+ZtkZzB>zd(_N^5*rdbm9"
    "qAla=nY9<xcqomBaF|zvB5clE>^FCARum~i(`Z0_f(D2UF~9<W8yP+mE2dtWdM`t^g*}GA2Xg6Q@ECkMMt(!F=q5Z&NmGfCDkXh9"
    "z9WXZBf_ErpJ{TsPq@}eZbY&_Da77WelVRicVz4?^<%^Ncru?7r$yb<+~q&qzVQXnHgO|gv0j=U60tOcK#c}HkSyh-+^a3SXipFK"
    "t9V5g(sO%MGlKLUb}UQ*p$j>z`@$c0hdE{Q+LbRu?M@H?JF`>{bzJ{ySFJo(Ne6xHpe^pFrTT#*$ZlZMH@`H-4K-(t*rhbO#f!OK"
    "R3?El3m$YRE4t%9lnbV4IN)C53`uXICh4vYnmx&v)Gdw7Jj;@}4=CL+@=`0P)u=3SE3|F^-4OUtd1|vfkPleFcy(`hq<q2#y&;tG"
    "LNq_zE1OGzyfxps$^z$`3;pXAvv`j3sj)F;W8F+}j+=Kp`lRJ!=j0Ur2dWoOhIh(rn#p%b_4*abRuC#jdxbNY<Gtnq607Z=Li#R9"
    "C|U?d^Vv7!=sPhK(W+%khDyY63^~GB2KUUa2XjSwue3q7NKUQ7+dw)q)a3&w5&nK5J^+GvvJoK=#38i8EekL6$<2H;L8^&H3G+qf"
    "{b?b7_z=+H*W5BY(<k-a7=s$*)6p$5x46yz-MH+X$x2+IYciXOMx)itA^YenzYX$(b?0z951LMT(&8?6`gd(|>!1y$Evg~MP~upt"
    "9hWxyjt!}PN)hCAcOHVwN>BOChq7k<XF$*;*xxq9ucRRv`*?x+YB5@W-MFh&kWBKB_h^0E+0$f}cEb!iJ!K8MwU6}s>PJqE-&&DJ"
    "Ez{tfeDT*fB5#M%*)WMX`eNNT0IQXU?-nQ-PUn<7Vc#4u0o@joe9oEB!fR3WL*LdDN8qrFF~e(k(Xalnf%Xx$ofd?@GI$zDCLAzw"
    "_-ZfrWXiIuQdxP2e1&bUny<q0ZQkc&Rz1$GhO1h7yK%Xrpni3ECluPx!0}J0&`l0L^7pO9uD=!90o<_Ttl=obTe=t4)V_oK763&_"
    "&Yw1cT2Hrrv;fUeFX)A{M!ByR+lz@W9DN3V5FdpUvJ|1fnHsU55ss})Xpyn2!3q-JbryhdT{`N7Pi+N;f324}9^ZG2_IZF|%6QOM"
    "FBur3jQ?Fj%`TD6h92eylyD7dBM=)X6<zw19CcdBJ+>`9b_rI$7-aE=rTFIDw@1(0fz16Fqm)5I0h3@&XjwK*AlWp3&>0SS*8*+B"
    "#hTnBuB&>b^`<rA)9Pow{?P@7gT+3`0ZE3<szvnUbaaQjiTDjJ|K(?k+Zk7wy<@gDSWo=t8#{jOZ!!IvW>r%k7D_!2Ulqc?%03F7"
    "W*(4jQ2H)pH1ufBV&ZSb>f6w!U(g7M5`W}@@C(S}Vk^S{kK^YC1ZKSittMud9xAXUH1V9vlZnZiMD&&M7e^%Lc7Pxrq~!Fmb~V;a"
    "3w?|x6U~5_Le;Z!eTM9AVk!CB?@sed_eHm3tj|yoS@(4I2UqK8%j7%qVf+#2k{BRuo!c0Y?PeIcS}Fpv=z)ZpyQrzU%fX6_BMt<y"
    "%jSM!?akb@FxO~A*<YW|CEE#fp{1KS^gbKl3+gyaM|v|r6HQ_9yYMZFIP4G|!ywgBOC4wxhP`+Cm9kNj?I;As-Ja`ld<J7|jcc9x"
    "=NO$UpKYAZIsnlmKE_B%=YD`b+2apAEShUKE2jD2`DilSIqjK-ETn})0brHzQFn$1U$IC(x)<Apgn`zvLvScxl-5)eng!eA5P=Xk"
    "C|tv(+Mt1f;oqAvBnx2hH5eoN?G%kma?~?WeGvJfl7gIbS~^u0N?Z3;rDC=A*~S~xrizkm8uo9>sN{S$4e|I{Hm?ve(|~2PU`8t#"
    "q7WxB5%f#bs;)5})7h~LPVn|u_BB3r@TE3zMyqoE1z4swg|2zG^-ph)>SHrj9vjLqTZ2Yr2p@|CaMq#M8Wq3U&refqJ<MMwJ#XqE"
    "_iyik7*Bhv%p!L#2{Nx@jH9Rtkxc%!!`fXMNJbYF%f~Nl8)2`6O5WVc(Rtrzn=NlP;?=1aSDlMz&$8{Mc8sg~Ye;C-Z!}tKgSqhR"
    "+To7EX+vcu-JCJos_&e+q|?#ub-(PF3m;K3Bi!t=akWnv4#3_-z-nY>3%xBJa$G7cXSP@RKu#sbm%C47obud6asL;R6;~97<l*S7"
    "LRp6jIzd68VGngiCNY>mx@!}HS{qqK1S;KIV}N?GeKuYKuXvIEf*{m`WlN#Grch-|09F17cv_~@-UYhGN#4qF%%<N~ge<(>2Pr#^"
    "*{&eCKLy6Q_?zg^i1ByKzU^B(slC31q;J_Qt5u~CCbRb)Ed%K=34a%EXJH>J+&Pd{9L0F(fOht=jB$R!tP&^j^j!ti`OY$MOU5pC"
    "L`$WdlaF?~v^=R40xDpMa&cBXd})FRqCWSW#nE@>4UJP4(X1^>MW=~TmPkUIV=y~?s^_RS)T#XXR6oS(xQr9)AkJF3d5DT(upMAJ"
    "R6afTWWP!68_6^hM77(EL*R8yuD?%R{iNh@a#E_|s<pP@cy`xe0YzwQBOTmCgdD&Wzi08?klYQm-JCkDebCnM4^0)4c?<-gP<vdT"
    "n)g5*GsMUOc&JW`4W>6Na_=MHVxb-;JXik_8{7pU4-a1rNz2I|6FpaCxErH`N5@;~<j5b2;^1Dp%@RA=lE6Y2U@Z57$HqMiHir$A"
    "37A53C|y2UL3>>>A2RV0Y|F6piwLs~(r*?XsN)^^Mzt$4wFqX5e7>96nHFb%)0UIVD0GQ@)iR&8EDIiy1Em68oF1ivIa;!Zy9-6h"
    "$wzE$qw*=XCll~`OIW~C73)4d-_@b~0uoY3tjS`-*Jnw^B7}r1Yp(Rn1v{|qLpb|9a7NA3fDmyQ^_<%;g9{<d;NE5{kuhI|aZ3K3"
    "I)C`P*qjB20G5u=?v;KVs;o;69Do<$OS0o^S5Q2_kWtMC(dFU$x_YKYhJfrAO_*EeF(D?bY`DMOvPpt7p3$Mg*z9yyWemCN-`e_A"
    "OBW|AUUBx`-4HuLqIrbWF++M5b|xrVH~Luw+6oN2O6yU5JwNy3vd;r6WHqT!b4pp^%PIS^K1m*`k)gz3qrA&Ae_PfNvI}=AiQ1zB"
    "HD5rn&48m~OWQ<WLe&%n=MO_Pmy<eDXia<FBiTx}iQn53h4wOb4h+%WL!R0)wtH|Q`#Td-rm;>oyQkyWXtO71Xn^#ciA;vR;|QpE"
    "SBDNfYLhgjC3AJuB)v6pZV)h*&?}c_%`qy@-&!r-52XrOs(z@0ut?1zcQ}c4zLzZ`^i{wSxG?;8?=g62#4{H#fwyl4<caG+A9KA$"
    "=Z!9M3UhT3&47J37TwUCQ7Jrb4bt=4KOK=T>Iia92H)gRdn2f_Ssw$#esP>Id=Z$IX{_qCQZ=nl_2N^M6Fv+3DXFibt`VDA70j-V"
    "#4PsW+CaEVR28b1<{VS?<7}L=iNo0Y_nw0`0exd3)V%e?FZ$q&-k<yW5|lwI-8&+|s39HRb@u2Fw=*X%K5|ZDgD=)1NnubgQju!L"
    "L|WHxjhd4i)Pyr8cf96}eO13?qiUVXf6R5Z#+^HhB}WHTDQBVNv&D2kl-_XqdbHX1p|QK0vej=`Lhhe^;1D5I=I5jO)-Yit;`LoN"
    "OhH^tC)nrh0l)6xw%Gtl0|uF(4#4|(?u&pR8+URD(O4piE!9jzXF_oJ)ooEr_i``8SSdYt;d6H#RqGEz9N-6~RL^FC@*RG!G1z_S"
    "2dPxPXyN{_>S}W>t9$V>St~q!W!uGn6%zL?eEs5O8sd_Dj1P8Wt`G;~)s66A$u^&*plsK;ee(NNR7m--6>FpEd6r_hWd1T%>5I$C"
    "5J)QZGuinX<xAVDSRbNb)#BQHYM~G)yx6E8qwzqKY;!)R#WOj5*g(}KYo0K^0Rb6YyAlr!{p$KQYF6>toB%Glk1Jz$rlZ6G$;?iV"
    "Ydve#PR(1+I7NK>4DMeoRJz*Imt|DmNo&%2guTt6g?{uj{H$KpMo)Pw9b=naY~3xr2YW{r!@Pl7l#&Vte0Ys^XAw(mX}omcvCPX&"
    "hmH#$#rD&n`j5jVlEZ+y=^@SL>MDobj=2{p%q)3X?N(tPz))7MVqX0VEzivvmVla3XPkx>wR8M@ffN+Gl;DkCfHDY}7dm%C&Uq&$"
    "wD({zrK^|1RuRhCB#{>)9GXn1gHNHGn_l~?2!4Ar1h*<htR6G)u?X#lF^VgEwXzlt!zzR^)lVH4m8N!fzv**j|GrN2UIF(q!7zxb"
    "BHYU9&3T6<np<;M5nG&e@$fS=D|5%4Oy0I3kg%C6N#&onQsD*gFP;2q*_&o!1<xrOUmy)noM^pmkd&Ps`<v`x?P^CTzR?IuRnfVe"
    "?HJsTZd0w{&4o2!3W5XEV1_Ki!dy?;3pi43l)mAp(rq>a++CBy0GV5TC+WZNw1{}RqDmU28&n)>`!AUkv~D=x;WKHZC-W2y!=`g^"
    "Jy1ai0!Q(sM<Do=z=)@4Xb0hg?wlTKIO1pkD>+<^xYF{T0SR6fN5E5PMr{LB52QS>j-^P-a<o^eFFNB%MvC{<CQ$4f>k6qu0UcX^"
    "e6qg_5h|7Y=#hc3fa`8o%ZI4mq5qZ5`bf?KJ74TBwYZc!V&!d!Oj@mmXO^V(!p9I^aK3vFqW=u8VHm^8;!<K8ig_rfpQf_XLSP&r"
    "A6C3vQs}!W%Um00Fm=NCuHO}g-)#+}3bmyn-7#EX)El+*SYu9u+@2@0<Ww=}ht!q6<U&el>xa*`YdW_|Lm-QyB4%W2DxJPKxRUxx"
    "3gbMt$S=~Yn#r|@Y!I~FMT{J^3EgwL(;7u8!`FwVHy`N`hO28H&}jJZ$LKyfZcN%GySg(1pM&MYoG#$dH^Tw?;grrL$t9$4cpv&-"
    "JPfj1t1HpB{mAHnW57m^p)Etb-(Y~$<>mrnNtS6p0j5l!a<(%2>WNwi&|(T(pI;e$aZ|IQQ8T2aJ-6*sWCcR_k5SIS?orvAir)WZ"
    "d7c!gel>`(;3=3^@h{$3N0SDGQKom1jUEFG9Z>~KWRArYLVy29CozI2$AGsiKK<2MKxOdBWiY_>?cZrJ6t;KWjDeL=4J=U4QuV%D"
    "#$YTTcp3p>gx_1<dlnKwXh3aM(l2F{FEDb8HK$T$fmi~6eJvJ5<mOatLg)#)nIUK@^Q>FjKL9VCwShUXG>=}ygHqr;)>n@af~M0l"
    "g5i%bL>PCP7SKw4&dpx0DU-YZk+9kQg??-Cht+XdBkP6Q>doTS#z3jJ5?x9f>li5(KX8_X0JL+5PmLs8X75Fq0qlPNo4tq8{Z%j3"
    "Bcz^EZNim!aO`V_hCwU)uK2F<X<wtuyLEZqzr7LHC?=)Ov+tKh9Qd@HW#%*Qp&qmT{cnSB1VXZENJlp|+FYZ{H+Ow=htqbaJ0!YO"
    "&{l=4%m408cczbo{(vhMMDs|&_UXKD3~wh<ZMue0Kv>;fo}3Rb7<lS6=#J=n2B-xuW1()=1Vq<Q4pYWW^_sytTwot@$hEG{gx8Lg"
    "CvDsThRo)Y3i`7}Swod=6NOm%=eqM{J9TsE)>4CpCW*mmqvZq&6rftZkPgJzyeJ(7DlF&`(0~nvTrspz_~}dQWmoqK^YMOA(;;TU"
    "qDxz+;S~z5amBVq{HecX1#@-MgudD3fv}RyAx{p<cQ+|ry`@SpJ#Ve*PeG?jFYF2bo!z}Pn}2Gq%tF_1uCj%J(~X&)9+p#CGmf#@"
    "I(d|avb&CmqoFeB=^R}iO6uE^FAUXDw-jQtcDd(;G|3X;nD%8l=jZmYaMilSKL7_NRJIXYf0Lq6J|};$AYY)<tH)8(NAuwsM05C_"
    "`;jwr^>WhLCYjPJMxW)uZ8Rk7cQ<j_wjUC5*wsQW(5B<j-Nn0m9W#WIg$qC_<aP5f4Vk&Y>X|`QXzZ;6<kcvgr-Bv@^!WR(H5`u6"
    "n>Lc^g3-KIIe(Sf+0pY--EXS|WHz4Gz~n)DiqJ+f+5AJf>d|1Ebg~gv&T%g7>qQVFNH$Kj#W_WPQ0pUben#MsZjyy$p29uUR*N|M"
    "Zz+*|v55G?sAHohNLIGvWT&gXV0Th-)VGouR)<Ik9Z^0PW34KBoQT~kbu=A1oI_il)n*7?v6%LQOi1@)h^T=c`H2<hPRI8c|34Ef"
    "x87fAGjvu|P^NmSoy}FX92mFwe&dsaPKuTlpOxF4p(%fK){Thztq+{mTBmyyja3-OYxZ2J=XbtQXS5utFVyMCd~A&BOCkN-GWI9b"
    "zMR$P(7L}`sZ<!3H^<!<+n0o}7$H%x6IGoI2(Lal-bxS^C?#}@?5;<sDX-L7lMb2@B3Oi%JKi4fG36p~HPUSr9ue*-Z{6wEn$D)`"
    "DsojMfN`q_RA-Nc%U5gyNaR)Ap{QW;rx>hOy;nY$Y29`~nQsJ~kLIY>tJ)~*IE>sqwD;MvT=UE&U0-L5ws<uh_jFdKTRPZnZ-#>c"
    "ie}#sb6(_Y0^(DBBX=aB-$Tsy`~6c(eb;o4*vTQ+G8WKRxsTa;ZS(s-Z_!B7Hk!^S5foG|%XSabmm0!YSZ_xDT+K8Q)W4H7*iNg*"
    "lCyuCxgE(=MvT<1*Ut^>tTz*0Bj#vsnhg01fQU7aB@UA^FU>LQF{DAPT#{b#iHKKWp$~A3!dT3Hv%rZc5E^#5KDEedG{!5M7DW+s"
    "X|k}8sCf6$FrJlcX<7}#`}A*Rr7{h;k#H*wc)3)&2xF^D+s>FMtTw;yr*sAf1fq=R?&Uu%s>7%QW*SG38{G4)IP|tD<yZl>>1{yc"
    "h;mmCo>3g$tZ$`1Gp(m1Q&0O_g@TuE${)SQls>w2olr^IzQr#}33{ibXSdKE1OHfdNJXy)HxJZSQ5^2AjYLUNdn;H6WkV4JHcy2c"
    "y^I!9z~KoLlJ)At^siiiYk^6847=mBq+x)Sgi_o+jSrS|#bh3!nnUwT>zlUysBKhS527nfOCKQ&EmOYbt+#CgH-V>juv>OjZb!Fn"
    "ki1Sx+Y3AU?PL)%1wbK{mxD+QuRiog8@YJ58^n5oeV*=ErCgjw3)S4}yHbY%y&gfBMxmItg!^qrUr!ZZ%@0-j-$oE)=|?HA)Q7EQ"
    "<4B+FkMdVPq?VvVJ_mD#=P(;ZA>p|7P;<nDh@bbiv4cbz`q~)~dMziLhg#;ZIo;BilYOx7;tO&dyL1*Kb+r4bT6f1&x2({9G7{8>"
    "!S}4;0uWBz$XPub0a6T8Nmb~DmWTvoBq9B6E@*B1Q_`ZynG)NR_=##I9VOJB7G_DNUS6CPJ@T0E<JVLs6!i_<8bXU9kN`rCZut`1"
    "Ti>_EZa%h=QDl_jT~eP|2<as1(?;Eq*6P`Q*PY{0=mgfj`DjAu#qPc8n5Ne&4dfQ-$<;+R7Dq}J@!6rnSjmDDcRK)=i=s&_Avm<!"
    "*_*?WJ{^BqGcl3kt|uDBx8MIWRTHb9^P&AI!ppilaf+`b7+hxu!Dv>mbsROQLM!9e%m<+!#e`ZUfwZ(+d;D4i1A;{^`O#dHH~l?)"
    "!0wZ!_+pse(Md>O3uGN?k`gVDkyG?*Emo8p2I*Hm?ninV7IaJRiLyt}meMj&N&4;Z)KL)HU-qbdP)9>~r28k{V3+$45LxhW(rcf+"
    "u;kyQaGMqu@(h8Nf2iQ)=`;C)>X?7BGqvDe`0mwDdZLnGmHVy=xe()81g-@Dmed9vmO}s!NxYre-A&C&83NVQ5nP#4_^hCB0Q_2j"
    "e!AstyBLm7{gqR6AG2)MX?O|QddiHMHYe5R9>cV+gS@N9cg55A?yu25{4&8)aMV&xA5kdZ)e_3zbNBFO+DTKT_eBV!cR)j8bRRn8"
    "MMCfwqG70S8KxyqD>e2$s4>GCOdZ@NL_N?Yo#^$;=rG+#b9Yi^^b>8-x_szr=~?njzruKnZ8g+&=z*AaLVLEhmn|7#@DQL-^d3Md"
    "0e!FWrt62ym}r=z>3b+A%2#ObRl2nkN}tdnA3kTeRMcOF{U_frI|5m_;$42q>ns2p@`s1CGT$s8Tb*q+9i4)m+Yg(?H=0zP_nPX("
    "doh<gi|-hoc&`2WP!}GTF>qJlKw??7=oV>gHJ#I;nhv%f95pIi4w9<dJMTC}#lJM$#|(%scH_cG;G}LD_d)1#PP~b+oLMQ7pOfd?"
    "cffXTk!a`s6oR^U$yYdO-OLjy*pbAvCd}H!b6t0*At#Bu&i$9#Zfr~^tG1tfFNYW&)K5UkZ$C>K+21ZjC_iQsBuY{(4H2g$;7xIC"
    ">vp7fjXs4xT}0)ZUf1`ZK|3}hHM<ty`dc`m=|8joM6a%2Yw7ho$E?nrtR53<<aThfx^L3mT7_MiGAa2YoSw8$M1JZ=h~DxGoF7yO"
    "(__1a)SkNUsA8tr*^wDaNo~^4qqSf})*U$NDQa~^JZXn|r0No?g5_}4_SR+Q1{GO_1Ppc`>RqxsD<vTdpeU_^w9Vg@@owH!I19Q$"
    "-lqa>e?<~_aAC-I8#?zK$2wDy8mZA)I*6=*-tSo~1Je#(RMQuKwG=v{RHTbKfpejHqjbwI_9{!$n&v77=mwLyJRI}23>&sfkU6K6"
    "&j{65{qA>xK5)HDr}4f!I&7wdTlravN3z0`1Q+4<1K^=Vv(g)0LHbBlG+lj@im+@IyE1jkf_aX+y;vPu%=DUG4)+KFT?P}<Fj;^0"
    "Oj!jmk$z9G8_nQ?m8Y%;TlyK=<xpFso2edA4z6mY+%f}5NUz0DITW#0!GDY1{=z<snHuZ`@07mvPUvBk>JNRXck}(!88Nx-VcILj"
    "XIh6D3g(kA=sNczhMCd1^FWi#WVe_M6#qqwatyp)#;(>US%7`o#d&?pE_Lg%Q7i4+-*Z`!s7LixxmvFSjpaSM`K)h>TF4t!9`{BL"
    "Qf!Zl-$7nF5edkW#oR()7^8PNlGLGo9!5D^1c9{yKiztRI=2hcL8cGIuFq~;J}p%Hw^X=6BG@|1(NiiGlQN7_;6%p*yXT4{hF*4{"
    "ZJv58kDei2ZYZRg-jHF2Q99m+J{3vR80B4_2RB1l=Iol@zTr$^1Ey}Inp2=?rH8Xhc)z#?$xa0YdVRISr(ogfQX1n@#dp}q8vIyT"
    "Zi#RMgx?qZN~6?0L$#vyEN_Mk|6r=r!gg70v%K7vo(XX9p^R~%J(4Lm)TUP3amQ4#=G-d_AFSzs=*9a!eRUVzA=YL*+RgG;#~RC_"
    "-~UIS1@;<N$31X~CS!z3?=HZLg9U0ovj2;K?I5)$kEfpNv0&?}o1suUly6gt*-EI6)J&;xpd~272V{ehWK#nISvH7f#sa^@ArV-Q"
    "Eds)lMb<4YFHJa79{PI(&RvYC^~l5_Lo#m~W^H?|Ao_$`-KeI{6<B(kqlq(ma;lY;_;}vCM%rzIVn@}_-2{Hn+FBc95Yhv0nTb1p"
    "+S0Oy{|VK4A<qMy)71MO?229g79($_JL-~Iqn1d?n8D0z6{0WRJJws%6I>58>%hW>xj=e;_-fs8whRVRm(`BM0d$o>&PL9zT3dXc"
    "wk#G{wW`e;rg7R=zyI$l3m-jj(dBa;_a`nI?_pPAr%<5%;zU1|VGzt)7XKwwdac{=Pw(z(4fr$K8my>$ypJxbF220gSJd`;TuQkN"
    "xt_}`p>wo~*+&^XF!QTJ8Ri`|>&46-gtdA`7pnM?XtkM;xP(QAu~$=R5=WBq)m@bI@_InNkNT<zT5YN?kcZip0&H&I8rhKuGj|qz"
    "a&LXu+KR0cN;Pok7juXshBB)!*1ZiF>B<{VdH0=!{o&#(3G`xLj=?M6Af18(E1z>ju?=vg%PkrFX7k!9&cH_{5M8(+ZucKW=(VPV"
    "^$3tx^a7%+kT@FZ0?*if!o?80xfP5{i2UFGUM@m~2<abTCyjyY><5XHy7hY|e33E_GS|ksInd%r?WqHY98III)*9I-(e#NFs8Yr&"
    "Al3R^+`x}UWyZODQxLGh^O`^{0mC<LI4xtU$Zo{lP+s*ecraWHZbGnuPHM?7Q=}}L>#G<oA~qieCje9&yv2GjEmFhErtm4H@cpU("
    "_$C8B26+XvtIKRsycL%}J!AJn`zVKNK2z6yV{yASyw(@H3kHC3@a6O*lB-!y^@@zXu~(n!saH`;P&%BjJKlUDm1tZ{@kZ4&M*k1M"
    "^acxsI#+26$-K6VL3)G1NCv5H=~&3rAF+OQs#O{&ufD^jmTiURmdp}Xo8SL)sI!|(vmEmpiUlYAXb55Ot05*b%*(kS7#VF)D<P))"
    "E0lP6(^OR1RWQ4xgV_Hv-<jDjU58!Bn#6#Y!S?GIqzoY4?zF}z%=$-P=3IuScLspd!aFT(a?*AWLPBq9#LY`oD`VCtT-ti`ebL#F"
    "Dd{PT9o8X6xUKCDYHDh4$tBZlXq|r(D2s$No9lehh!542F^eC$rTLILdF0qRBbFMG<Q}UaW&*1?7mMYQ`clmakA(?cVgVjfen<0T"
    "%>4&=9J<2hwDcY}0WRSy&ABT079d98otS8TK62!M0V*m;k<^NbJ3$lF@3*>4_;U%0Ou{66o>WqW-2u$Qb*hgdGelYSUE=D36#oKj"
    "dnH{fzUy(3vk7mLo@gU`H{WYPZYB<iozCMNzfyvuwyvCfMJqUW&4qq&I+6c<lwOiMoL0nZq(G$Zfwtt?r{;UsFtUh}&RYQv?J4ui"
    "h=5<AZlr~RS=Zd@>{4&z(3F86|5lNRo>Tg)bs0cC-MDjI=Z5LJM~G{4t3y2lYuw>9gZ&YlM)alz7frrJ&Bum!vzKl0?L>zd<)Tnv"
    "z0^p#S#|u|m1Yc86gTg71~J|Bw^E9Jy9tGiW3B#me`re_uXo@l!OB<4X7y8<tE9N3-AeP~$~7Mb6|9<spEGbTqaf8=LYVrvdccs+"
    "ZV-UI(<GqwzJ+J*T^oU@qef$5>>1~%)a{b<vpo1L)_1W<^nP90j3y`)Yvzz@(;8SM_0M71$xmId)f4hMrJ14rg{FRo9-~PULDQrE"
    "15!3UmXY0WRiBb@&_1S{?1s<#wRVdhA>Sz~t*g#auEPVSscyZOYsY()J>O>exM^V>Ie=Hc|8@LqfB(non^||i|938L_50r>^{01t"
    "()f<a`0Dq6++@H0`#(R@AOCL(9x_Bfh!|B|C0<opYR57@N|A8UK4!5S>mJj<RExXu-cRY-d5R-k5@EHy7LmI$w>v;J>*4ML`dr>a"
    "!X0Jh2b8)ZeY`4vqBv!A(S-D|uT8_3TY1VjSwn)mkbe`!16)yXS*Eiju%vss887mt*vu(mmji|V>4V9PraQ$ZtyUMdnoFZSBF&82"
    "P+iUQL|I1b60l8EPE1L3kr|}`9q?LKt5->>*=fP516O9$O-de`0KRGVaYP|okuP1LetFindTklFws@??^kJKIAY)p&u@Y=K0jP>j"
    "@kbfFkMek@rlS6Nb+;g;JyO+f-Up1bc<oT1pnJW&At(To_G~4czSv&+?6JpDSq2ArYo{*oL8DqiC|oJ3=_Qvw07vNH=-YuzJQ;q!"
    "4~~y{*H=xT)oGvT_>bb!^y(^O;oYSweDWN;GyvnL-7nNZOr^X?#&?)mP_WWv-_b8n8vqXVPPvb!b=yI(hpa1>E-t00k~q>T=#)n3"
    "%~qskVa<?5kjv_<MdxlR^nWE8+ZiD*CH`)P(4ABlv*p!Y2g>vaYfvN_^}3Nf@1S|>Rmzd{B-UMd5WWZ6LW(X(rZfU7vt_OaE7PRZ"
    "?$}5CDjUS?QGED&7Hz87gEy@)NN@`Zg)ITEFi=hbxao=KRX@tWpz6DH##F^WMk~JP7bJeQ>)YCNkiTlXN6p~mCt;<x>9bD+f3@ta"
    "72=TtT*Y+vGGg^~5~ySgFk8L(S(U<oeZA6N;V|!<LB@ri%2CJS>!93NJ6Tgsdr;TLm!Qa~Q&6)192>k)@)t{v{2I29nZL>})4(8f"
    "n)`|O@=AOe$Q%K3+DLeD^Ai+H3jkHVB{D6xNRKb5Z$=B%_1$6_pS34WNR+>`@)>m@;UNjQ)_k4D3Jc+}ZIu~Y7wbU=#8|S;xiL`$"
    "v3taUOI4@JrHkd<*nz)LOM#Pjc7LkmbO{o|QB#06tXQphtUBx6`V5q_%4R?Mt9`BoxUB@YvD%f+EYM)tXmGSo=9KBev^4i%-iK7F"
    "BW&z3aZM`;$ZeA==#j6`kJQi<cPXxEz}B8i5Rb(78t|+3!kdfuI?~ItNG5bYnah?@SED*6L7n=L0fa~yKx3;c8i&jR9oOt_@1-GA"
    "VLi<0sr7vxYPotJ{#Ro$`aPHQl-r!{A7e(gEr%Osis|v-vpG2f(7>iqRF^dlJ|S=tA^*JF3O(daR5_2j-6rbouPVe|l!5=C!(<%Z"
    "yGF9m`Pqf4`Bll!SNn<zdZZa06T0+%BBEUjUb4XU79^9NA4Xt;&FnQ$F-T@N*tmi{BrlYdVNa{?`t5&6kjmv^FfX%WhCWW`aoRH;"
    "Qe$zwi@A>a9<6CO@XLI;V_}O74P&x&lGb@+0n*;Klth=7hKK4jV+D_OG@IWf%A$;MJ=4OIV1KC!+RoL;D%``_@Ek^AGO<b_H+`ql"
    "MD2ZvhxeP{(h~EbzgL<O*k|AB&21<T=h=JzC%<zhJ?J!gKTr7Jsu8tCadb>C7D4LVfSi}I-k@JfaiGJ-*%=ZfNrfL(#b*iEBAnRI"
    "wtw=^6+X)dI_sZ3O@>s3&SCwA61|$h^AR1w?UZerQlL?DxAvUgT%LPW)ORA(Wa$zdX>0qz*y*sLV_WrIR!ZYsC*(4k@*GK+Fx6bZ"
    "bJH81W?eptErX0!E_NwsH7!#4{0mf)n%Pf-#nm(9gE0vECs0kT$yTcWbpl>jkDf{|jjZgN8S~7TH+h3>Y)bkHzU>?$V?`LEMQm5|"
    "d&CQ5GJY^UdY!R1PyZ$zdiy)g2oYEWNh%gd(n~#A&ae^YA`n&Ir3I*6@=~W9Z&5U{I$0;3kwPFiEqOg|WOgmc6Anj6$T$JFFRd-h"
    "7Q*KaEK<rE=XdW9N98~Ps%#pXn~olTUpRAjn|`MBy!iGr&zMulz2qVW1n9KHk3f%!_CgY~F;A;;2Q+UAdu*XCHhV~}ay*cKisTjP"
    "<h5S~do6ftDHlM@Zy(@5x(^ojx=K{v1|c!#xAinw2PLIF8+J2}rTGV&dsMZD5M<Lr|KwK5Fvs+ImD8Gvc)}s*0w6F+|5SNI{5AzN"
    "9wc%)&}C54`q=h#1A06?o=b@holBbuq3Hmj2$>}3Bz#%ttcWQORL+ckxEbAQ*{{a!3Q5GJXMRI6W(%<Lr<7}DLe-=bWy)Qdp>NzN"
    "K53MzWr3F^zB5SCau})GN9?#ND1d2<q2gdZRBM^5Xhci+7`<$*$fmFszdgy7C|`k1cX8qrFVG3svguCop-q{Z{Ld$)iQmWIpR1kL"
    "=-!9ZFRZu{1C(MTu&uI1xlimtTwj2(WO;2<4nsGSir^hb$dsLGSG~Hc_g2d*wyK@u4p-kG&{Bp<&mEZF;)k%IA;!2)C)^?YJ$vbW"
    "dkm{X=`ahx&meGV99^V#ByR#htgkw~9~tN7lGWQSl5%uXb@J5L(L+g=0JfoxUFH^L&o|mE-l1y18QZQ*?y60v7!Uzv-<qG15mzA@"
    "wS8D*D=85e`ZDxKVJ1SgNF^vmTv}@i{J_@qYiT(JT7Vf|I1xAeQaxI;u+J&r=J$V!TR+R?K!MLFd6fp-U-Hwcok!NsQPWq&@t#IV"
    "0VZ0~)_NjxA}cZSOpm6LT7%AYG(ZermTl?Mn_c)I`m!FWSSAo?;IaNSSyI{SeyFL3Uwn0A7N(T8`)u#ltc)j-MZHz&H&SZS+tN||"
    "4Ev_8kpMY&na@(mO)`Bsy;UD0rXER|O>}(^KI(L+_s1r8;%g`V?R=qMbPXG5B^)XH!Qj)5eWImehW&C=lYus2rZ@NaH?4u>TQl`v"
    "Gv$QEEYy^aRTYVE{V+*&UD(IGeqLIm1R-~QH~9)dvqmuCv4}2v#>2^K79K~NMfI=G>->}jZU3Gbuc!}Di}+Q$9iylJj*qMs*W6vi"
    "IQ?l~`S9v8Qet=N0m=;$R6SaHceT6BO3l+9dhH@HXaW_RcC;bGeO8leskn?JSM?4_X*b`MB5eiG4)xI{XmVyoW-au7xHCViZ+@r3"
    "7MA-#MM3K=w3p8J)_MiNkDrN}*qsT+M9%@}W4iWB8Na|JJ{B06H`=)6saO3Z2i6*^h^=h9Qn1~8&X>lNPV-8R;f%MLLSQ_-n$zq#"
    "(a2&GAaCxWwIhc|rkpbf)e|+?Ww~Kj->u!8Ru#HOa?EYuLhbqh{w>y+9`CGnQ8JodwEAjts~&^SEGu!R<ECbRSpH03(QsYq;Ixkd"
    "WQ!S}MDR>duXT0`i>XRS4U{=8R~cw-J|a*T+e(Ofs0pE&s2WXQGNtqoZ0Z1&LsbMiv1bnSR%>2wNbNtwvkOyuqyu}vXHw^C!P%zM"
    "75y8F0&OIoqC#G?&%Ppn3u3sPQKk7VBs@5};=A#>-``V)*MmzDcEo;aI7IJocgMEikk;FrLVE*}zY>meWiv9FfA$7vHT6eReTrYM"
    ";GLB+A7f(UIp&OKKoIj>c3Gbzul_#g+JDbYXTl^hh$)qCuAy8%I{Hj2>qu_+QD)hs++3~ry>$YN*%LtQmx}tuO0;+Ksyp*Od|jl)"
    ")7U;7^wR%+>fUM%Ik5^y6rv4O#XNM?u^}%<3HGV&B_CU?Bz4PFc7|%Gmj07aMGNoC6^iL$=|sU_J!tNtaH;Pm*+Yvf%kXEWP}5_("
    "sU5^6Te>>ipah|=Rtk6O%J`&RDp$??ak8HI444k5pi{d^1MTBkWzN#}R`hJ3t7%SLhSDMIWVLxBZ%WG*p`&B*V@QilibvnAhL(1y"
    "e8ieJP0O0m=dlanZIvnl$jsopGfB+V2g(Kjx1=U4F%nH-<>j1$aIX+ZtGiLS>YdnWmM64ok0AU=@-o?7qA9`|xwM#rOn)pi!Nmi^"
    "+A^it7zcbYs#O>_Tg%n|Tol&RIVH|Dz6>&bOz~~5>W~gQv!7Pq{yty|Gcp01t#BpIMSrO!hA{ZR)Dd2l%|Si&-~SsQb9CD&d?cGJ"
    "d$*ILz}6H|U|CXO!Woerg+GpEE<LV(60cM+rb&^dKAgg)>{^L)+dfu76w@xs;lb{7P<s3JOnw^0WE&`GBTLV|H6lg2;5`OgR;6#$"
    "Vix3BIvqWFdD8q94r*FGQ)4AkSX$6HRZvoxFmV9h7f4%uD8k8GC8KKh7eEO5kYn*og3!~`u|k7{=8T!xu11fxZwQcAQ&?CBd+A62"
    "wF2c;t6vJ>ytQfN_GEv=3ipNeo2R2lHE-e147EZ!Cu@2VFH_u-v|ttEUcJg+dQQ(RlEwwSOSIt!GCC^?BjKTwrI7s9Yj84D<-eu~"
    "_WGIszWRaC<M%i?pk$z9eGEo~?nT>#&46ThRL-SCZm%^u>ocXwOwk)HN94zSw54JYy{dzS)Xy%g(q$D{n1Y&mFCj=m^g*Fk5$is5"
    "5Th!$rEeDOz0`5w?`&GI?dW}3cUJytskjk<uQkH(JeQU<M{nh)+OR@IMnTDl%?8&zpOmU?@9C5gxFZCKkIsgM(q+nnN2grWXgtwW"
    "hDbT-2E4HP7#yLbu`H-)a(oZX#S(jgGM}WZ7&022LSxCj54Sng-`p!+Z9fG}xbdPw+gHi>&ukvvE9Dl2cozzq7ac^OCcWfl`jIf~"
    "2){S+7}3hF*|lhvq0_Lq?WpOzyGa7Q_z}9G_yVWQSalgaohzJ~on;tywh6ca>fdJTj&1!!qFHVAQgwnI0n|gOLKH4@s$WLL55g*!"
    "iP|k1u7-tgtXQ)VQdW2AC7pqV151q({jR1jjXafAs8F_zGx7sS+Zcx;(zeH$#a15cm<}j-_f}M(_MiCotr9*man6dYgB^vet+#)z"
    "V&D;R7~=^qCjf)z`_W3%MTXN(ULUh0_qGQW^^&|@|II()tl;2RTXKTdt;Jr1K;4T%^{M!K?){YP#iDVh_$_<rQaX})$3dww+38s9"
    "rArV1ppn^&e0QROxu1$4^6U_ISFM^+e3V;R>OAgOWwrRDMBQs0zLMp!5CMU_*j*S#EVdhM@vJmw-8AWSieD~Sq}se>CFPz4BY`90"
    "hLVPz54KE<78uOTh8qKmr6A9F6hd!?7<M`NRwXAs8}}tHt%d)=v_ezcE<zXr-za~T%6eNhzE=Csw6gg3rr5_gUz<j***XgMF&fAk"
    "JaY~ZmS~Fvkscr+LpGyne;)g*7l#!ev~tt#`2FuLcH9(5=}{TKs)SP-FXXOIsJr&b;zTVW5uX-N(axg`*>8T7p`>?lR51W$<61Rc"
    "3DgW{SVVN#ex{gi1FN3WQa$^hC4LxPk2p^Bs&yj|edpQq)*Xo1Jr3RBC`aFMm~dW48rQpW>rsiJHSzo32%Ca~3S%7_cJj;HRKkLQ"
    "+?8{yMnKde7nlF7J&d<=XTg1yjrWUPiIsUNs&0E`AM*t#!zn-%L!4dRSzUq~)nht(fp*f@?<Y&$wz#1nOSSqgAa!X;wE$OucF@~r"
    "hysGbX^)(#Em1yM<ck$om0ezqOJw5;Z~=w<R@a$X7*oD;U|d4V2pGqrXRJYsRgE^`Ihl@Wq1q-eP}-Y#8jHm)BNBVLQGsiuhb`2t"
    "9`J2ce3K~Ulia8?=B!wtBp_vkbBdDFDE6~et?clEj-~Mw!$a)pR{uR?0HU^tm>(f#tQbC-45h?uj;xO$y3K@)?HkKD#R19nHZ2+j"
    ">HuiP*Z9nY%lm_NaePP(DC_$Q1%)1pS^|7+g}w@9$8-Ib-bo^yKk6_?dYfBsBu>iK(tp}*$Ksjs?V?HnYu^HXMP1ubVZtIUli`O;"
    "DDnrfRrOcOe%v<~&&%x~yp#H4AcW*{oo=2E(yj?NghM$!KP0Mp%K1C8J6k8IcpMzXG@POnrz63OOz?3fcqc3^w3Dtqf-7XqN?Sh5"
    "Me{7BAfKQ8(nkakD=@4$oWImozGt_CrBBE6*j}IY@|8B|m7#<rp$n3yboASjH;Byc&a3k7i<r|$+h4Oz9Vj|;eyGP=e4kc71o0UE"
    "IR{>S&4G24XvwwsFd&JsjqdVD&17fvvvId-)K?n4{($M1ir12kOsY*^6+rI~E2mxW3L_nxdhY1(mk@~b#0BL#I<d_vh6R3B<pLY3"
    "#6(W<>zGq$5{e*#gcSAW7It!Nc?d#6pJA69*1Zn5A!P!uJ{Mo_EG&&SXaI4)m@nvZ708sEUZpqCO8G%>6AkSGDRWPO@=}JCK%hhh"
    "j}P|EU?3YVvAcOd=lVnxcU#fZ<*SRGEid5sO6y7Q844hT0DO_v#p{cu+apS5wkgOr?M&MDK~k<%tE5xGP=5AzUxn332=3)y>=`{Q"
    "Eg_mg((ROnRgo1X?-EKrHczl(^VRRs|Bw#+qF7DSJw3T|99M$l)jqJoMx+n?G(%zY^%#n_z_tL0+Ac(ieFrVr&dZcG$EJH|$SkmY"
    "VI!|~z0g-e0qex9Vx)J}bjxJ6wgZ>oYFk6A2{dY;_Bn<1zklx{Kc7d8KRz{;?8AJBlFH-Vfu`qtwG)Me3ra*i!PC5>F^QmtrE7{9"
    "!H(7&9C2s|0|(ZMe*!7`3-WUyTYQYF&@@0MogvC)-pWdg)MzUUv`l`+<PsQ9_kw(=ax-B&ogqc;t7;*AX8i*GbyzKGrM;^f9BG_*"
    "OGUB>W+RZ}p~kt~cJfxDXcwJLg6e5b>6-nOsY*fE=smWVM|*H0<zUoxv58YlFGL6Oa9=c8EmvO#A;28TY|QsoHqzClLr8hP#T#Tx"
    "g>FJ^eO2YNhU}Rt9>9Ax%u5-c-2%jd$MDh6qY~A&a0i;Q?VDO~N{>(-@TyWQ$fES+iS+b}>fEDKC*MZ8lrkOoG~>k0=}E_8`d)B9"
    "+nAK2oKp^qWvZq&>p4d26wV%S<?%}A@j|-qzyB|(aew>$|7gdo4y8<s);D=YrTysTr4<Uqcg#v3D4wAE{gy@Y%uKs1)V4C%W9#ur"
    "2!u$zs!HX1R};c|O?F|O(BrOcucm5{|C2_F5y8dg)>!VYI}Y^+EyUr74(xdzvUO37j-TBNMJ!ssrw{@ct--3H4aaN^{?`K*m>^B="
    "f&oj=H~`8A&8^?+VX~Ny`GTD?qXXSIUmmhu*DGQJM<3Fiky+ThATxoLrl^-Lk0s4;H&a4DWn%C<k{lY)s|oAz(I%A%HBLanE^kLC"
    "8Xp$Upp#UO0G-o&gZ5(#bRXq4DNhI%<hgV)DjcgmXsXWl3}uxTQ(#zMmCPMEZaYksHgs;eB4vP{uAhLMsMzHPdu)F2hdEgXd`D^H"
    "d!jD?!E*X#e3RN3gj6zXpi|^Rrsvd>`1<yu8+I+F1f<}XYUtk1J@YW3sqhYrn`36niOqLM59SWi^KP}Z<K5q`=KuIMh&!flt1DD|"
    "6BkP3@_oK$n``Jo?sga)k+qwo_kb`m3m@>s5iu;lmT4bjfGec;uAe4tZ0QmQ_&dctK9Mm~u{C>1QE%%qP&_rc90A>ILrq{ySQPLm"
    "@bh{ivinIVpY~lTHE;3r&P~S>ko`pZ)yB!rx)V2z@hnOSY=QMhv}F<YIl{udLuuE&w-;k=;9Uh%1*#(+#_M)QS?_NCs+cR<LtVGB"
    "uSB}8lbs#5dOmsv_&(~K0+Xz{evPyyxLKGlEqf>x`T*2BHf%><1XbC0f5Fnu^i5Z31#S9pRNmY>;oaJ!&PWW}xoup=hWo1DmtUnM"
    "ErChvp-w5&{zw75ewV#!KQLm$mCX3UK*l#Gi;j+HU+?YAL-$!78CjOD5u<`{h?rK#`Z_rfwvVTgB2|wuOJ{vXPrf#j^()47IrsFY"
    ">-S(w!AZO`dR%LRrqUDX2>0K!5DZaK185q4?*t8Kor4<^^7Xp|h$^h+hOu{Pflj4JhXWD?4uh!{yjjj5XcB5^-2rND#k8SimJTr9"
    "eBI#)yH-eTS%+<aG`w?aw}JEk)7@y%PjuMr!bY*R$+unYj)3H8Rvbl4BJ`}g>5i|8-@$816q3%Q$unqsXg(H))vUx`SG0--r2aWD"
    "UJNB>L8n*ieVXcAqWvpSzNH#MNl+d%arpMg2MqWoek{v^OW);NHyqVyQ8d*8Cbp&<1?%yk$ft4Vjs%8QuE3(&0)ubOL_py<+SH`j"
    "3M;hTHY}EOq0oqgraztBMBTI#k0KwerMK;N;{Vn#1>_^JHCbS^)FCZe(NKngwWMw%oCGtWU{vT*?p@kX>XFEk>wxb~u%Lhxoas~{"
    "v6=3V>G9kcK({QWn!{74ya@ptvjJ)rpWMXs|7MTFi<CgGDf|`wkYu*!W|+Jku$_>MxnVLQ+#Sn5HOjsriTI~eSkO=ZlqyT_uXn-z"
    "%T%*a0O9zg>O7PwrQE}1v*8zW3<(rp!kH!~ZeaSAm9QXf#~0-0*2Y-P)h+Cgez-a-zb+13OQZ3-CqrSi7PJ-j8Z{kI(?o4Z>vr$a"
    "wzXt3!|ZHHy~!>(Y0rP0o7UpNE@)RlW?ox+8fr``B&9*|dN*T7xbSYG=Ms|)RhFnXXs~%kc;`XvbfVLjZ-PZwL??=W%D-RPB@4mw"
    "O8E9ZxA9K>@sm08wtJ{c2~Lqd=am+4O!4;PLw5G%DwXS(X(6CIYtl-?HoX_P**Y_$(ppEIl>Cvm-9biez-V4G6J=3#01^gJVm~50"
    "V5f%l@frED@56<mFg12l(a~&Z^Z@-Kaohd=cVEVPS^Xhts|4M|$Dm16>fO}u%1Ylj6k2<3cG-hkGLaL)$FF#3`e|Jjv&Fryde;-}"
    "wjW};Zdk-YW)MKBIa-V}mu^<$1RbXF9fsR~XkcPOkaGAJ_v}o>FdUZlqA4cZcP6N#n2crSL!|TP>}G+`b*M*8_+u_bWDz=>FYooD"
    "wV5JIS}`!Cu0?M8ZR0L(&){G}DzJWZZ3Yu<?V}>IYqit_+Rz|p!@@upA=kg~S~X1AjM(3%qc=TWF*8IQfD!|TFU&nczyN^F1xdo^"
    "Ef*|F21n|JuWwIH195jIo1%w0nyU^4wP`V!Gu$yu|2(u)e%AJy9@UvRb7*)cLqKCLR;6`RNe5Lq#gyGWkIWbbfr>Y8<;?h267}lA"
    "Yhc*QIIgnomrh@`V4HIFqgwqX+(0T(7a#5h7{Trr^>=N;%Ep9pv{8T6G{?3>|Ff<rcRZ}M=H5_yT4*m-3=BPMYWwmSHN4rjn@{hJ"
    "rj8<3!>hYRa#5x@9uY%2hu8y!vS|682_6ITcZXnD3|7Iih_@#*oqjOn5%5tTZzS+IAMKja6uF7iS-d)Z&QIG9uT_#*k`-QqC<XZI"
    "T*Y<jn3i3_DyvUV4tZT^9q^I0P?`bh58cH&^z2y)`>{d%bv@zg_nD5UpJ-b|E~t=o%82p{7?Qcd8Tc6El$01_7W}<hy{26~iFZiu"
    "W@($zuuAoXg)nHC^kV2zfqLDYO4qUGbDKNoK`$K9*%B2()~B?ju#FI&G>We>A{L+E_(ahd=4<xyEl;>-V%vxwN)4PwngNc7=YGgD"
    "86!aGiWVOE?^NY8>Q|S13kF{aQF&cGhT6j=D{56zuG?nI=<S=Fp?2+zWe3nhROiC+D*IP_SfFfJ^vO2i+nN$x6&CjkEuN#KE6jXk"
    "v+nFApYl&&ConDVnCvvUNp)Ah=ZfP{Iv(mG@Xil$O-5JY$>2`*he4o1G1o&hg0dU^eIdH*XCXw`O*BOht3^9xaUvBG1#^i4*N+$l"
    "Si!+ITKj;ckf=zBQTb^4u8rQx$ICdmho`MA=!0kkHe?n<=_SQ!NHsA>_<Z!m^|9A{ug1sG@}+keLoSG+qUp<$x3S5qEf5#b+_}Dn"
    "kbr{k$&w}tX;(8v;O7s3MCkRxR5~M;p$D!G0hA_dXQ(k3Jz=$0QtYP$*p1rbFN#=r4RvAn%5nD@!UX6Ng-V`s7@trr`D!JM81p8&"
    "^F^!zIA2;WvO~XewMf7y@L_e_w-+Qz>NZqu$4Nua5-Am$wQ7$=i&0$_5kXWq@Qiep?Waa-vXZepM8(ah|IqMU8W5hFW7=!;%xn|T"
    "*cuDsaau`8Dr#2JxLtZnm#wZujW>w~uT|;O4BI_p8O}P1Eb5PUeEr^B&<L2789WaLH)yHFAd%w#YQMPPh@&4?hx^p#Y+kc!AX{2`"
    "y#SZVwspHFR{+#aA4$UqqEhhqvo&foW>65;hgl+F{qa?-CmoyuF`nz=z|=ZDhhEtHh~Y&lra%+|8H71pVFsyFvGMR*C1Ki>N~|#$"
    "lGN<vQW7Yi0?iyCBj!n|_#MKRDTI(U3rq)AiWpWmkHK4t><<+9iz3vkno{O$+Fif`TU!+j+9$TbK+Wk=0NVwWIu9}PRR33ts9NBI"
    "=^Cb{59cPgj1@K-sU_&ybTYGz_IWCPMhExM2=-$kH*PF#QE^#<7~qO-Hm&PtgrNO?HXwBfoV1~*BI|~%V(Qsf@MsCMJ1adYI|u);"
    "i9WfYo3#`Ex-}6$yhi7+3s3iTrh^-@UcKe)0Hij@!n0z_R;c4}QcUm>-r50JH~OjxSP?^?jI?2n5_pw6?aS56MJ<IL<cf!TTKa1F"
    "a#7X7-iGRFkLbRCv?jSzdaZee#%46Bn@s4|Pjm-tFSI$|2dk)nauKS<@T3q9|FF@``i?k9huY4#a#G1QAyU*##F?;_SA=HUH*$-+"
    "R7_s+6P6w1W_Yi2C0B*HOV;R~Q_+8>*uD5rZy8%5{w0yi9faovzjRGS+=CealKiUANXcl&Ozyg5t6>v*Gtp=_m9qK!(FIggU)DV4"
    "w1w-Ih?sIpooOkFo))P1>De@^FbJ!A*e9HDR&`=fov-TQq79wajg~Cb9Gp5{Mg|wKumY98n}ykF?~D1)2rlwuE`yCz$1D+98XrzE"
    "(R}tHXrkFeZRN(zv>*&pYF8DnLGP|HMpM}YOtN_S{9<Igm%@YAPC1CHprg4zbuhM8Ki<*iB!xegQ+n(3Y%66>(zXcTIyj0~6ZN#P"
    "Dba<}F}?iR2_{|m&2ApjzuSceLHgK9Ve1uk=a$9rDn!$3n09F$rI-Dss~c`-yc@2oS8)pdIuh_2m6w%TS+_H9t<n|%frWxqhu%jF"
    "5A;`|2}a!x*B%F22YLW04}X2iNw7**aX7}!IoC?nw*v;z=@PMb^@e!Mrb^O*ZzE|OjK8eF4^nbB+^c=t+kWB4h-}7pm#M>39J8^-"
    "TR+f()b^={J4k}<5uDdmLab^~)~o-96QQVL+U9$OF7QZ|I$_F7E)3dT1s`orS%paVo+Fhm26*s%W&e_X_9GoL-)&tospkL1$4eVS"
    "L6VVkEp!##z|CEF^Q*DdY*|2!8XBfeT4}JlOPAa=M~vl$`q(vN`Z&EHl~&!T^n0{eS~a(Ur7Ipfw{RBLebx52lt#m7?e14|5Yw`1"
    "`!>2)z^j@E321NE7GWtQGerc@<ml+$Oxob@RJ7{ETvji?R=e;7IhMGS?s(m;l0IIopSGaM)1p%){VHbCU*z^p>;B8HS@X1KPg892"
    ";9qw@{9BF#XbHsE&B;Bo*!mJTLl(WmVhn@4%?RDdJ%MlUG(H*L!t@WHm-Y0~qea^IFcp-#1I6DP&RT5y;u|Aw^>4*<u4yCEyk8?R"
    "w5DzE`7xnhx>uiNEFTs1>4;jrmBmwAb;z2c&GR_-f8kphzjR(+svGr(?C3fjb~1`kN}dAFqkp?D+v!PdbbZZgqb0xjS*%jcp({U2"
    "k1#C-tA6;L{^0fr$vKtTKLbE#iEDK_1k(}rf#5SLvkXjD*%(1HwgMT5Q=Kwn=}+mNYHTS)txjyM0HNtG>Gv*7rgkFr!mqX{hq7&m"
    "8GGKPP%m{d`LH&cG(C#L!XxbJVc{PjGL)(y(4H6bO@>+SK$6DU|Nd8mg=%XfNtjVBXCc;WCI%S4Mn8-<gf*7!75m(W>g6eW5=O`B"
    "Ozo-EV%5Y#A@Cq@?lDXwg;~fEBL(7V^)IqZEnd{b7Ud!R=oE74AByS9q<;t*Ri`+u()e6<n(XdV3jTV_fIbDvW{}2^H*VYL3{aro"
    "^+#DJ-sZ{Htov>nWQj5;1S*oH4?3#x#Yh|c&sJxbvXyIjNb$w+qR=+dTcj;rr8i0M`<G7Y|E3fBy-5+?G}pIAt6{Gyao;ji*dxxM"
    "?>0zGwMm7(FKrO@ZERYVTWYWD9$a1Ucki&Y5%+5BbW?WHjrhSQ`M{Cw@f6Ava4rKPG=5cC>W8!vR4)8OOn`Ej8o0eXb=q*;u@s+="
    "{oT-4>1p<Zo=yrtWf(Weu`1moy@HHr-`{GJ6szJ#dY=D~QN*2sS~m<p-+p*+DtKS|wf=1?cH~jO<kS15xcQQv<;z@6vwVjBQR_o>"
    "(u<3e&ft`<TlB6Q?WU!l9_IA%wpQKF<3TOrF&xJ~%6G%))A`ANJW&MKi#pU>x@TPv7QwYjirYxHqlb<nl&lR6?pa9&EbRvi4t5Wd"
    "rGQy`k|Rjths>r<N=$YYxYTf80)+aaR_fl4sC)hH>W6;&g*QoA+^<5I)8gerj(nnY>}@U?VxE!{aid@GZPb2F*}lvwJ!2TT<>r5Z"
    "Jve}GHGg4$KsBaDeap7#)0r~l+7I^O?aCXSRX*GV=WwbJb_mIjTd$C=rnnk@D4iZa!*bY^1dgy<16Iq|uRH5zf8x^(C3lN3{UkLt"
    "Rdch9BJt+9a>eRnttr9OIoC{G_$=7FGGfA%`%Ow^ccdZ)OGCIJi#x(M3sh2@sYjFb29IT)Rq43UEJ+Gex1kA(<u~^lHCtW_UqKUh"
    "&b{(fnclN0Y58PdWl>N$LIzG+8*+-fH-?L^8)jQ^kd-9`cihbd&shp6<g}q{eA9b_02&Z1Xt074?g0W^EWPUFQVybJoL!+keC%!O"
    "SB7{)YZRCYoAM!Yf)`QnZ8hRem-4QCeYSEOqWt=-*1}2~|6OVfS*b)EQJq|2A8I(y2{%3-`#IYgNGclv0IYZ!A_-@|Gu|khHs#J("
    "!N5|sKS=5<bCE&5KtifQ_Cvk7i{`G{3%4FOO1Ei>Z1Y)crWhZ-6>1J!99K~{eQ9CP8I&v*ry6nTT4wvz9D~zRYKFG!D&>iEK~yXZ"
    "KHX~@+`TML(<-N=EfNNDU)`qn2!It&+d}|Hn<Y{9cER~o16Lgc_h4L<p36&Em&%bqU#g7~)XZnIwEY~I)unt>Ay`N#EM0Sla(AlV"
    "b2-1WfDTd;OkVcFEa7O^D&*vTY^qbLz8}nNTFgow=1nn>%uYm%Ee~+@2D0hgx2WwZ6DOb41Rm&zt&SQa(RE&gvFGI2_cGMWnFl;n"
    "9pjUIP+?)~DaEXLANEfvU$AI(Z>zS)DfRHWn=I9I3+<^_#uOi29>|9g3u00jvFNsPI6tKSYrEQLTKO)K%)T&gMJ!2+FVs>rU*DQZ"
    "rQqLlJ@o{4L3)rty@`vY;Z2B`3uuuxxY4XsBJ-uz*wa#{*ToQ$jod%X3pWcEsIpzX=$p~W1k9$+dsv_K4pZQ=bA!Ct{46#X$NsC*"
    "A~x>Shk803)L={XLd(kc#5nOQ-VOs~uBHo7^^p83dmI5jsMhPiZCi7o%kmI!f}@3M?jFHH?*bZ*_K+MbtHnSzT?ySasF3N=84Ce;"
    "wUW67O4weM5Z_GY7+{@R2&7#Erk<SQAKNvp-2Tygc*P)I&4>5WGEXwl03@J#x2|vY5Ajf`cEd{N6+L);{xezoLD>&)t{^ppoy#O*"
    "zMu)3l{^>|$B=)T!+NzUQxTx?R3GW?U*ez-M9a4Zd7J(0U6WSkHM*khn@vxytL3XJUKJ6qG{sMKh!)ZQ3ncr$0%{ivO8W_(jq$A="
    "T`U<e!)v4?y-kbb(hO6Wvkk#KOhv*gJ`CVBV4V(6I!wrW$;)o@UIrs@Sc2xt=Hn<M#c-s{%IqbRXFV+DzpdtIy;$9zU8e1YloCBR"
    "B_GfBMG($+VaiTnOQX7-^0GmbjAjfDCyU`8Kn8D-bOrNZu#SW_x2Y1K>R0dlzR0Zs_<RjE6p|B9#DYG2)gLlMb=XKdaK+snZQ-}j"
    "pK4Q_CJ)k(mDeu+g?O9X6nkVkYb>;F2LiHd)`2fjYN#BD%&U^Kg&r>~|A<Nuxy(}w<_IK!$MKfR9$n9=jzUsZG7)!Jv9eImL+Ljq"
    "K1xTb8p2@KJvv6Sd70jNx@+cv8oG3xZI)?az>x6n?2*|!$M2AM+l+1b9`W#|uKf_6OFbMj#rAMiO?MAWru<hgdK%?tdE>#KqX#aa"
    "`&uH|W;`C>DHtd_J-TU5-69>eZTre=SQyH?r5~i&Zu{8p(UrPM>F&}09O`r3QG%vgE1k@0ll?;r;a|u^dTeJ8v;G-1n}d35^{Jnv"
    "rk&RL`ya+8=`_`s))=X!Tt>t!y%&XE`hXLp@)tW!ZtZu#8kA?UsWw9Or6=?q%4!IhS$s)Sq-woN30*2gDKmac*@0e&+9<mV{~^^z"
    "&0GGel2S_t-gWNszx;O{1y$V$IP-GL>N>k)suJa+In1<NCC=3mJTOi}CC<jMI)1wJNHy4+9SPHS>-v$70ceqGa(34Awn$Fz9nVK|"
    "NN{UR3@z!`R4H9-+;z9AU>+)isM;SFtkl-??7ls+Z>O08TVlS9ko}q3%8dp<x^y{=72y!`RmtdP{D4SUwrYlbDvSna>a|qm6^g%u"
    "`Dw?r*#5Y)oqEEnSBn(A0$Qnun}js~@~i&GxcVzy!e9E#zl2JeC3TbM>7e%DvDIxJtUz!~XQ;=e?h0$dv37?-Nw1)Oe(hA93G9nd"
    "k0zt#)ejx_%@iH(k|WGnvSPbHKn)z!QJO%ayH>SD4*!9mXN7&KPocZsY*0<g2}1L_pVf8wD^&XS>2Hm{Zpyg&Cn#E=c91G9v$TXz"
    "(D_NFT{!9%e7Reze781=xS4aW2Poq<0WUgOCPHrBLc37NJBLbeSx!?^xaTZ<y~o&jH<t5Bti9W<DWrj}{>{5Z&@2?)pb@1pW${vS"
    "c5QCz!!Er2A2wc8*b$W#WLyqJYCPAsMN;iv#IRgPv0U$!TrB`ipFQx*G#&sEWQVt@hoN*421Eib<5Muf*XtpL#mC~h0*NnFm}WsD"
    "byczovEdf=oCcO^?4@#BealHDm_lCh-$yBnf5*0UG~X{9o&5f{!DcVnLtN%HhakOPiA6$>kd<W8YWpY;t!}0r*pLO9n#kAzhnvl8"
    "i?`E%4KM_t*92CuO3U_`0%`GATZp-t&OII254@JmPTUw*8Sqk)^NX-4onO#B7pBM2t>yVx$fjxM?gX|gM9Fvfe`HtJyM_FuxYP*J"
    "cs7j^RI(f*W&4FKbvo?RSuFtKu~<y~vZEjE*>UndM2&SyD;U8fC8B$YBi%5zX1aS4?bl(+Zdb5OmH2KxB?7S1xde+J(Zq&10oac<"
    "aJ2q3lL1hL-=u$P6yB`r(FdtS2h2~!c1G|d<j_~EpEf*`hgjRCQ+{<R?KURfM8hQRE;xA8JPis?>3+1r=4mGKOV_h%#T5fIphrRy"
    "Bs=Hg4-j}*pVgW`eCwWhX9DZS$l}VJV?E7ZXl#q^nanS)SLP8vgNu=88Yz>xN_b$GZPkP_9B!vvk^PrAb9;oBrw<(99_HTHz6%WI"
    "c*i$r^@sDC8bxnk{MVMZUQ3J0CfWyki{_3*KuWb-h9}FP4R<TNrWWr^St)I!U)93V72=n1_7{8VCg;nmKMks%iV7D-^fwK}HMCLM"
    "(z6XeV*E5VaPWPgZrpwNL_i{>7^Kfgw+$CW#mb-M9eyhKScR)n8Jg7`?9V*apYyd`y2nkY(XoKt85Fxl-E?iA;q~#0x02&c5p?@~"
    "HV${LxnI=0Y{XoMHaj}ewHpUF!Iby~JFV%Qp#*l3%V4^Hl4F0l78=%CRAN7+&>r{K;&~z2o^`h;i^KK8>Ci6_&ho9HkG`w&gDD=@"
    "jR-)T6`EmK?La5pIRtk!9JHbuD%@bTvy4-Iv=K-HrLD1ktQBIQ?V`d=;Lw0H?C9xYlHCO<6UrH_+cJF(Ay@#^h$d&%XKWES#}sAF"
    "gk56{bwa%tzUtg&6J@k3)^iL0@1ty@0jr5?<5s~{-5jl^^dIS*<5B7`M#_R}Mv0;hIup%Oettp!Sy9(c4L_~T-Bh+6HpFmijaR-I"
    "ti2dSY8wrU=>lY>&X{6Wpbj<AafK~YEwQr^xppycI5QFkkOu&&d+<Yc=o6}=l#-V3v@S?}GWz53FYYkYG<tWdbaE}(7Xc;~b_aO8"
    "l=rlIMC&!UI1XGPC+G#eH<rlHitURsU;kdFRD@F5>Qd_CXuk8r6R^0AU$VVe3RTH>%mBY^E$7j81+zs*6Haz%N1{Na@#g$%@mo{z"
    "8a{P-B0nsonN)lpL1AUd0)ZRGDg^(v5ib^ED@5jwv_NUQ&N6ZIrvAMMLcO6@g{ynzYFG-o&R@?}RkHFohjcn=FQ&>XU8SxR1z}Zu"
    "V;Scu>S40OQLJDWTO**@%{pA{myu1GYpW>q1opRCV#XK8Rk1hS`%_1wr<E_HPA57<*tY{>4>jLLbA%zKT6+Z<u$&|KrB~+=?t*ZH"
    "8{uUrBCwzA<TjD}wesW8xJ1S>3gt&MQMTb%H6YyZmNG`8{<B&yYDFGY!?SAZ&-@%4+hd_FRGxYx1YPcx9%%J3#o6h$rE8holz$vh"
    "j}F&Ecy7YYb$cjJ>X5bW`!GjHAI>)Zu?VR|C0BQy^-A6}?-lV3&A~dPRE-P2$c?+VR$u$1iVg}$0kI!L?zaY+YtTlqh)?MBxFBQ5"
    "F8X`6N+&9sTGL+;uIeA@M68z(PT^|f!f4#<n6(kaJf$KoC1KhU0NN(gv{*r4c+wglddsl9@)Y#Fgr)?Dx$UJ?v}H!Sr%m$X!86$l"
    "hg946B;B9VV%w+k3Y7Y8U4O9fLJIiYxSjK<wmILA8YP=D-IjMN=IM|XtY()s{Y$2!oMz8VRCn&d3NHH7<yoi>DN?v<+Rjz08RDzi"
    "7Sy8^b|xj-`YlpS7|e+0B3ytEG_CKExcR@D`xr_mIIeIy;zJ;wuAE{ltLj`1I8dZ_Z75jURD1(0JJ)W{>OzL{cDHhJY&=chK@8}w"
    "QIl&PdGpUx4Ku2fOqB+#Rk!#TsL#*)sdsS#RkY{$jiHW0^fq*)x~Z3j+^G{cB|ZH)l@6z_w^>N8X7|zc)*7rJClww6W)&`?lEQct"
    "o~JCK*I7DrR(#*;Q_{^n2!xyt7;x{q_a5f)zO!&;AJT1lkvP+b^eigvh*les<64MZ@wK-H>(W)_AUSHyRCi2!&Esg82+1Q=GXbp_"
    "vNND&$e?b!`XrL^YoDsqxvkK&+77jorJ?p=&<L}>`+H8eM$^^-uYy5Cr$+p^8spcU63GoE=U%H^J&+WYUqw)4e+i!5hSTfT;Ooj)"
    "k026$BR(mH35xenYZxi^jC6a1sUNy>#Mv6n$31^a9{;SVbS(|wS$<$T??yB@%GP<?AOjnFBhYgd)6%V+a`kHbpTuJB(fs_^n%41Q"
    "v?rsTeFE#Q6CQIkCJ?QoNqWDNoi9${sDqEy8sy*iX`u_r+jLfP6g`yhQTm*y^u@K2u`N$QTrHlot25W44t2>VANnmYhSv-e(o~qZ"
    "yloudwt(c)8*18zTtoJq*@Y*${H1FMpY0_&Sa)kV9u8{5RUC{1R^c_Hfa8MOX3%8$xE*uE*jJuKjqWMLJZc-mQe?A@s<2{0o=>Ld"
    "dZAx2u0oKB-+R<x%8@0JT#;DPJKv5E|MJ^XnT@%le=H^53ajFT1X(B{Sj=jq#)({fbTbe_ox|yFQn^;gq1bx0c8vc{S$%u!G5k-}"
    "1rZt2zDNnlMv-NoEkV+eueN*8Gz_Jf@$t=;GI9`5$f~Q9M(yMYxpkg2SeM?Szql5Z@~z$cd0P<*J)1)-LVJ^i>vz#@@fYr#^z@R%"
    "*OoZk?amSa`vxV~P`?icZ@YFP829pF{R<2TI<%f=AU0}Ilm9ol+a`2_YJ<b97EWcAgxo&q!trC1b+D{E4eKXsOF}~kL;6jMMA?o`"
    "rN5ak$l+$yc8~irKY<kBMVQ!^i6gmposlw5Qz&{<$U$t}BQ~Zu95`dCbAB>WNvlfV?hIi;NGHqnO0Z)##v6HyVz2b#8dQuO=Y3is"
    "-{D&T2o&qO5QGej>|MSR(t~iTT^SQVk<$V@#LZIY=Z>Lk9gd2vMR_GEk<Fgd$KQ+P@#G!Y!^~?sOAn5gcyh^}kESDIT6jcH1R|Sj"
    "WG<X;s*T5<OvkpN5sa_+%h4_kMQDBw0IjJN9!_XZF^><YGa;e2R+l5(Z>^ZqLHWX=(S347Xz)LwbcI!<I)Fkec`_wrv#fRQnAIcq"
    "ZLM)`+<Uqh-3rAE*`%}<$8Bp{y5tJ%&4WgKm@@?uKj9`UNd`MN^%f0&mpw^+4QCi5BmSNvl%zc3g)GT=h46wBX$bFawuVQAhGpCq"
    "amcsQ)}hjU(44Uk0!pgX-TDnybz5W+*M~;nR*(WblX9!vm9YkY^7ukcxk5@=&*3fQDH1!Zk;DI<0{venY2Ee5$d!$&LnHx^>3va="
    "+}UZBi-)faUFnVRNJ~Ji-02>sTZ=Aij2k!akFJl`j2q1*0Gx%%t~&``UF~Nngblp{?CEB}hJf15B{&47C+w9}I-)4<rEIplYj!J%"
    "M2kekbReHwz}O>`*4jP-c#`6^8z1VI&dANm%0jMJa*6rQ$O;v6WD<n9YjTq&T5=XV_-gV|T92;0T1Yo#7ymhM8ItI0k43nfZ$p?k"
    "!h)Gcq1VjD!OyCB2=6(EGR)A8ETGdW(qdL3KSX`6SB1mB&^*5J@9$0hA>5M3sru5SZQI7}ws4*P+1q6dxy7iAx^rKc(r#ggy-9O`"
    "!?ppD@G-91RiWp$Bnkq%-aHa15ok<zndwmq|0#nD&x_p~Ka`ZIAYyl0B^SQRT66o^Bac)B4Vfb%<gfBnX`iBjUZh8r4#oWx&Qf<@"
    "yIT|QHH8>TDjJA##4^7<N}(O@cgKpbdua?3gbG^ABKM8>a_XZV3mV#1`iC4N+9S1S!rO-b3p+F#u{xB#rJy7f(F876U7%y=>#a|1"
    "LsC<$7XxTW40Uc1+kNyN9jP#S^Rx$XAX;K;5Dy41^fpx&hv9l~OOEn6E$B4@4e!Xrl(Hj1O;YCaCAsFe-~Z>dTHQ)MYy6@eqgjKx"
    "?uA4IQpUZo9pa_A(f>S2h!*@+%EG5Ih#Ttk|9xGp28TFa4%_rX<NKCBZ(L{<Nb@`~E7p*OpL+cYmoc&!9~Z7r<spI_tKX1ZR&R9z"
    "{5pgZj()j$;$zf&#-S?sgwO>N%i^|-6^iAnr023SpF$G|Pf0qf{iUenJGSnB`Ew)-sJHurC_)~9Kv9e?<cjCP$a|sNH3y|bK$EqS"
    "UNzp7H-3{c>P24^<(MX)4`UcYr3VG>23hPe#s&`vP79Xrk{P{PY@@C5^x_mrJS4D3w<;VXyy91%@m}GXxqfTqn<l$oX@N8)VQoEl"
    "Fo=^fhM=cx8N=Vd$u>A8@g33%>tPBmvxi069-lI|r7N!ITV+)9c5()&4fw^oW2xK-CQV?S)2W=EE~%+(GGefS8BQK=#AJGxy(ij`"
    "!FCs0o!WlN&J=Pwoj+~aJoy1fD}Ciwx}dN#NAPCgFp##65`(n{J3>4U#R4yN`IA=M&+=R!C5W=u6jKZ>jH@kAp$@-YlHoY5Wl%-4"
    "T1APX#nG>&NI9bpk{;bp#N<*~KHv33toWkAWE&eeYy>t_2puRbmk-O3bF-9fNxG{s3bKAY`SgK^ZenNkLFw{jvn50_1|J{X%r>0m"
    "`qn~R0Z}IXUnDBdA-R1I$~xfQW0v?CiU%@Rx^o5~toEhFpRJ(6;GjnqY!u1H$90Fj3eeqMjju)9GUKl>Zkn)~cUP~o>|_vhdZ*^C"
    "Fh@dC%$SE=CDxwKls!gaEu4?yAE{PJRbz8C)=5ny;dA0Y$EvxtO;-*n`5tE3eoSX|;<j&PRfB7odgz|}t6I2wlec$$#rs_KIks$E"
    "{X@BzDi5OxwN9aXY=vFWh5V(WX|Mj_cPsYj7<C)bKeMB`tdED~PW%NP{J+CBqWi5LmET{0g_J~rchJ!bZZsuKJ2<EN9*Obv;Q(}A"
    "?rNDa+IaZ|PU!pa;N3=zQ2fid`b(%T*s>VG!oXp@z1ST@FqnOd-_jG6XEzTwnmvQnd3U`r+otmD(yi|yT#DSJJE!fr!=_f0puHd?"
    "Hd>-}2+Zmd_?YvM_F=ZeOv#EeONnMKM$PHMdYdf3(QxxIJt&fi?<${RFQh69{X8Y1&^I<+e=P%US28(4ij=|6GXF?hs`xXq_TEY<"
    "#)k)`_E3OW>hX_~OC{9JrHI^mh4kYv=|T`^kxxfInSI<XHg!1@TzLfL2}`ypf@Hg0GOM~3pnGR=*v8C07&yf?W*}M3BL{-eadx9W"
    "U4r~~Q<@64^vB)83+cNo2Bt$eSM-)`_{1lx3vaP?|EV30&XT?^#o|4nmNx6K^}4c~sOUb^K?}G<CvB?qb!>e5d(vda6iVQkx=SLJ"
    "v<P}BC`_`#?u;+*;SHr^_R@r#PBbv2t!#5pJ*H!sC1#5KK<P8aT>Qx$1GAVaGvzN7ttsz&8|r$5Qnfyn)6m}o8wwq}vIB?PD~fBE"
    "P?+nD5*Bl!p+p^Nsf^(6(R|Ov+3V<jWNG!L4tq>=9Mo1jyJG(T`Fgh{$CYh63@id5tGd_P{zVW-5@-TQE?igzzB$7F4268;2cIp+"
    "u`Me?Asy+hE&Yf7L^;No36Q<k@ylMltGh^CGH1@qxR5Ey=0wf^W7Mxva*6C#z%h)f40A{_!x8FY@1bt26W36zxmG;{dKmi%bzyEc"
    "JVMduVE&fiL<6+u0CBQX@0mlFY?9Oh6lHE3(0nuL_W1Hpdq|yy8WtF@l7+ANOzy{PSg}(Sc`>1XbF-%XB9n-_10+Xh7P~uCZ_u?2"
    "#W~`ajYUfJChxmvlNo3){b3~3Rn#Fu@zGwSS*=iMg8*cG5~1Oc>|PnA&%yxm{NgLZcmEL{r`WCTVk*fH=3!|9`QCioL=i6-wdx67"
    "2?$%$m$vC-$fLK9H9PNOKUO*&U<ua3U9(YS3D;`b*}x7Eh00_K7aOL`<0H-m)I%t|m6;X|D!gnUPb_Ycb!JGTLZc4cwVr0+vN~t|"
    "pu>su#Qo2|J5$F_P2vST9^%su?8U`-SVJvG5(;VZO)uvSZO67+LCr?8wH&z>Bln?RyBaO;4GZzB9ucP&M13T`pgzKu6oZFNW5e(A"
    "xB$SmlXB1r_1Uax`JeVB*=THxA-#MS{-KZp+sOo<qg{HBurFYCWa`MO?|jCI36bCMA3(!XD2!a$N&6F11B&MVE`-zFy@<sgs*<(z"
    "iCC)Lr-~3jr~s6E6tB9X!eVtV_^aKQ3Y_r&m&a{tue%++elG};eW+%_H%yR4pcXoGJWc{X4OAs}Ew!>FkPR#G1Ik-E^!StT*~RXA"
    "yZeT}kNXDc;;k)4Os0mRZXV(HK3WtTUkycX_Z)A8nga(|v8pvh+mmIyi9k&L^T3HIGA+KwhN*qXfCdjm1|(ky5#F%3N<iPvMgNKI"
    "KVe=3ZIQPNMCr*hovsTu(A(AEB}LPEL3Kz8@Zq`1+mB-p@)*dtV!7{GD*_E#0K(m3S-_l(w~ttv%9{CHj7*Gx)W%O+f1<cD9UG>4"
    "k?~QfI)pdA$N%sc1bc!SG{^u$(xKe~eWEKXTlOP{un?w}Q-C+A-z58*Qm&Xj?qM09?Eh$Ok&`~+!*z;MK_1=`RVvI9WmMz&C7U^p"
    "TMzk)41-3dEO{nJreioYU;<C}tUfJWMLgae1x+d<-`OsCgCslZ=|?yp!(t6Varg5dTKI>&4UHU#DEG7b`ESbl=ikGBft%U={Cnj}"
    "2=~5);|eR|trc4sp|AP*kLZ4QV&}m%L!P;ZXj%A7<Q9Cq1C%M6(uWWGw;ew6--93!{`((@0(&Em{|&0${iQ7`nl-#l=>P0~{zv}h"
    "?&m*``j!8}YFYm{yh0@KyZ`Th#)vlQ3$$*a;C!PkL93LpH?r_PVjIKGz(U&KjS47DbYvb&AU1JS`YWg=o`O7kMWqsdxuF!*rIsl%"
    "7H$31?oP~?qej=!48Lh~A6`^=1oA!=YQFN}e#Y3aDS$G>s=rGa5$vFjS4UVgQiV{6r;oadQORIpooZSBF0Bj;tKDUuTI(hfK#S3%"
    "2_L$@P>B@X1t^JDYVX3(c<mcBHoimxNSVy*N|pLC_vX2Hjg3uoF8EB;V^~GL#8ci&wvJ+~y_~^T`VOzHIbm|fCtOQ(_sO#2#N-ms"
    "ST{|C9^UL+Of8K!1QND<ma#$;Y<RNIyu}}do_q2lsyHU9F09vlLAO(4<upjR6@V0KTtx!`qyQ(j=E#R`fEAsX;NKxauNl-LU+%EM"
    ";e{)_-I>6^PMY~AYi49Kt;)i+5iCfvd4cfKOYzCHanOqpKpR0A(?vM^guJ|=wVJGB1h1A4H(y2<E$qUXC1#NZ%DO(z^!K&zjV!$v"
    "&X0np?C`8Dl8V3ESHfLY?AkW$TA*?EMYjDkIQ?O^stylFT5VL!LmdM@&{h(m;)(m1d0aK<PbiMbV@x?MXZu(Abt1Nk%UfI`aO$)p"
    "_gd<4(at2<|L_Dn*<GbHiN-pc?A9VUuIaoiWW=ZENOVsT+=A>LN!&#yxs!7ks2fuejpql68Cl|sd!1Z#q8*~oiiXQ%cl}`4xtd5r"
    "6lJmAVr(XQD0)FDxAa{o_>tg)Kr(CsC*Md2J@EhlXw8hJy8@_h3Ug3Ci<6*+>eKiMA0O~(Q9UFi+Q?*a&iZQHbkg#M<!B~yHHno2"
    ")jh(6ROIeZH~HA}&<Wr7Te$T3WGd!35%9(aJYR#m>Od4{I~-Z0w1gBBgO*Q96g-UhfRoBIv|U9Xgr1L6hw#R?)^>c*gUPGc;h8it"
    "Ty80&+MuO+ReRJ11xz7WM7H!ZLHcX>2P8L1J`oG_^Y1htDmK0*TaQTL2^aBSJa`flXNGM1+aLEPmeF9-Pliiu`dGMRzzB~`S5sg&"
    "MVJ!E6m3TA49`YgX^pzk(+Zq5Q^*YjKO?f*<i%Qd8yDrp#4C+bTs{gmTt!_6JDZ4O9we1p)3+CKU%Q7#RUd;lyjl?jk&}u}bwd9Y"
    "*xHOLju5&-8)?<Lh??RDnA!umM%fDv4ZRfdE5q<6>@u32Um~73S($JQa$i!O05!xzD<oXeBishuGissHa3-i&ZWE*Kg^KR8h&dq;"
    "uh7cYD2iM5k7VyK3Wp@@pz}F$h;1WZX{aug6wfK?u1a%qh&jYE2?Y=R<3SpO(3=~UkO&oaGBAWo%bSoE7L$NuC)E9K)=QX_fJ%WA"
    "R9*qA=CB))%Pu%su?;>W3kuj7;&-TF+U#JL3R7bC5^^0$4?K$>wC%t@4?BTH9Udaa^vW)rbTXWe1zu|`V&GrcA|=eWO-zFdO^k-Q"
    "Z`y0fjf~Za060E7{>hH9BTsWmzClMQl=W<HeJshVJK&2oU`_Rf@P|(#81HTcW;7L@&xun4K#8dmRDWml&SWaZoj8+em34Hf+E0>8"
    "l&^Z@%u!7-KO@CL?Fg2yqwy&>g^%Q~6+V!<o0EdM)PZP14z*%;qf2Gy1a-zr2L|&1uJjlNUW$oWv>H1BKh$TUjRB^{m8VrFE44j*"
    "RIyb@7hZUW;2m+x=%axG2Z`Y#j^mLZAFwqDBMBML+g)dHxc?tsszM126r*m;V2J`PnW^1Jw2&5xsg|@c_mVardbzN;tjvP~TY{tb"
    "zaZ2}Iq~2J0(E<v1;gTq$8ae9?u2XGPNAEbqZ2OY#hmh-c?FN;?F$u9!}<<Y;-Z$W(DKTTfGC(`3ahC%CKmhK64sH#--ss$RAs?P"
    "`avEDi_7d3{_2hyIBuk7?~?}vVK&T?n<PesSdL~LE7G6;cUZF7gmURrBpADnq;xdU@j>ycaqjRm_QcE+hem7_>~9zq@9<TH<gNMd"
    "nH<_owTu&7Ji6&=IxG(%@^X-<h2L>sMg?1mX84#<^6;Vb*K}2d%Ns_kCpxLXECv6ho3Gx0g(oB6?P*<V1=LyT^`a4Vc!l%IJWF^2"
    "_7{j#a@HJ2xoFkQFjB#U6vFwOGBO2M!y33E8nxjp3=i$wNdG&uvL^9jF)KWUys+fX7nv0TQl=$>jL}>cvYHTJ3|sR{O^~!ON3s%!"
    "nozxa`VB85#S_U2=tj6!l6b{<1#F*9lR3oHs&|hE)_+Sc2yS`EtFy%=IYFG?;X^?>+w;F<)f<bWnam7ybw@P<#h$SlvKPbJV+|P`"
    "1PL{#MnB=mmamIUno08tQ_1!$u>s^MMOi@Klsb24?c8dpvBR|?=QGVmoSiXcI6RnbhOL>f(fl5z)%MgH+E?_<j0WK!>pUAAuFBYi"
    "NeW1eiJl{>Nx_bywz1>JpeDJooMJvW0c6XYMN1e4dD&oVK=frkIBR8=)iE#mv3nxkn9{h0<eD3Xi=G;cc@6PkgI?merk5d8F0bD_"
    "Y~+=lhx5i^*m1Y{cR7i3fg3$Uc2k4S@}bA;nar%%d~#y1GrTAwZm0rV*$C~DyodPs4Z@Ke`VnwMm48{tx03%J4N{e`@dha+(AoP*"
    "Q=d7aH$r@BP&_sxM(T6IfZ({zvJ)~fLfyWPnkt&i)nN`%nSb${Kw~j?Q|-~R0WnI8n`M-BQO1#NM-b7GwUHh0_M@Q~=M~v{6*rH+"
    "8(B<hR>t3SQICBPCcPV1Dx8;h!EKmB7>}L>KMK*UGcWMO{xq{7m){vGmb>Kf!||KYy~{&Q3@IhAppUJ9$`78_dn5{?U<Tg3sD8|M"
    "K$7=V`P1lu1~sVYLN>%%v4sBIa1VzTlo#*P-3@8}7xqU-o1hEJjuzz@0Dky~ESV@t4I(xbA@|)<vKa|EAi(#{)1F53D2b+~$94Xu"
    "G5*a>q{WzvOSncPYy{s@p%_?L6Geudn$rl1vT20sO@qJjrto1=S}_{?2y?^4Qc7-^dhx*`e%Fq!%3O~Py@W_tGCOZnqXz=Rjbsj`"
    "M0HnlGEh9nm+1OaID^H4SatAI8Y1@)=Md-x;}ipc6a2=6`;e{{>dlRyr_I8VV1x&uEe|_ZxNaBJGPk}<^if4|j^W#wtl1k&xMgG^"
    "0iT?l^t3beoA+wt$a!`gy@^3Eg`DMzFvWnkae`Oy&A1^NVNHxlz1jP+`>IqP$do=L?uR;*1-Bc5Y>RUcs?;ehz4;D+3^}*WR}z+0"
    "p{^n_S{p<%7(?qbI-8q<&O^eC0?u^}`D^=Uvm*(duhPWU|I&EMfIs|9%b2NM3A}c~el$A=k#q)X4b<Ub`BKaj_ovJ;fc_KcEkFMa"
    "{<A{%QhTSk)Qi)vK&y`^t#*k?FTj^!S71bvg*ynj8<r*tWP<Y>#l)g7v<!J<Yx408$++1yVHVfLIU=2$C~XcbPUSY-$nI}Y<G8!l"
    "-^djQptrAlIdEimb`G6rX!)MVhg*js9I~NxkTqR#G4FvJ_apJ|QG5J-oG8LW<$j(M@H(nib=x^govN_1SU_D@h7IE96&h&07QRBb"
    "*1TTE?aqI<J8w!dvLUlx@@B(9AM%KT6>IoMAM0=Y4SK!H?i)(jt|;{t*;umS1H%3XrDvk9Z|>A$pqQ(~yFLbR)My|wJ@G$t|Ap(u"
    "bx4Z~x)x*CP*HgIeL~CRe?m<_E%$s;aN0y)_n~<GEP5N<vn5gCpm`n@<}#0x#M#EeJBA~BE7_8dSJaIO+W;&t`XEFmp^pu)Ge>ZT"
    "kR>tGyt`<MfW{2GJE1zQQVMoMu6}Ze4(o;Q{|vLzi6p{`E4NCbIAJ!?6a)y}hR7<VDp5;81hvFm3ve7lqzb1yiXhspUK6?YT!dFy"
    "4F1C7(u15d@J3P%LBXvEcY}KJKo3xMS;P8(%^$MF6WMt*wWVRWyIeF|fP_ejq#6LWkjS^}k;ss4?x9@(r2Jk?rvX124cG=|s@z8V"
    "ReQ6)Fq8m?_XDV)1?d6Y9{7wn0bhjq773T87AzqV3m9QTICNA^1ouTfJhOX&#0W6z`#)yji3cM#UYyBDov2#q`PNh1{O)K9l(G`Q"
    "tEA&LfFjgJaGd&6i0MLW4ZhcKmp4&U!3p-FOA;kHNx#yJwL%;y$kfQMhD7KoiiYPQ7gPvA=5pG&g<u@gFGRc#*E8#K1@$L;vf3(I"
    "#TS*XIG2!IMyv%kAx1Hj)3HW)8$#4D$#fC6P;C3SYm&tlEa>t}EQ3fXk_2A%38v@i6yC#es7xa71}REp<%D66I&y^>r6U#9;9B+!"
    "2st27cCok0C>}~PRM&L@sdxh;b4D)gZ%7K!i2quBNngcK?$nCspk1w;2G`R^F&NdK{nv9b4S!CKcZX2A5<3J3pXOBw<wD(@8hXMZ"
    "`TFnw`G4(+ANX(o&wu~V|EiJNycQU$1$~zQ)Yo{)8t?Bz4Ml<Nx5291aJGju0~Idx=SvROX;J`L=OU4yS0$Z`knuXItl`TpQA((+"
    "z2=L!XpAV4)SRBpBuzTnWP|q2Fw0(DBKDk}lNfrLqY7d=Vy0V~CZ^xzKmT8&)>-ij8K+&`@nl7%5<^A`)k^ZJ8MvXzu0yC4i<Vjh"
    "X!{x~$8gmxy1f+pq*}W-$f|H*1goi<9YrV$pT&PpzKwLyASPyX87X;=F)PF{guN%%&1Rn|GYj?(XC9nV8-YiZL=9UtwIm^cLip!D"
    "s6)U4rYU#==uLsvCaoZJEGp&2aF>m;F|*n)r@1y|)Db#E;qY9xJSOaX4s=yFC2QRTUn94ent$(DNTCE}N5$FPFnx@qgrLrvKRJWC"
    "^Z1~kb=6R@a39V%R<d0rN150u=U)uw7aD~QRl7thGB=o@__mH}+P^{@J#Xg|m8ys06NBPRI-{90rVFyu>;k^)J4IPPui_CwH#sEc"
    "6dBAgw#-@zcq7ssu(p`<ta7I{seCnQOU*e1V_;HmeiD<H=K<9^F--xJ1u^VHGQov)au4_rMKQQSQ121+4wjP)QqZ{M&=~bXyESB^"
    "WB|b%nRtiT+ZT)iF_x{NG#U;pp1d6r#IWmad}%%Nn%db3*xsl(F(5~MMLoX;%Uc9iSdfeFipr#*SLhLwt-ML{A3)+s&|lCFs0Y{5"
    "<iLj#_+$brePv+s5VwX#JqV`li^;J})bd+P=dkF!IbJhz$hMbT8atHGd0=uLrVmUJn$*KfUL*h68MkE5aib4`u2Lg-h$e*q3}b18"
    "wS8ol)Jc&U^V++kAXbW&2d?O=*^mho^-M@SMX!DW{HtFir@XQhka#C)oe<)K3=D_zfW|I9W|Z3+0_ixe6zC^mCU%*OzGNiOW%u?6"
    "%(d<2hS*TR%&mrHD402%AaH8m7l|2I3w?BQst(z=Fb%2(azH@id>YvpW3dimcknFE0F20lhy|>_;9lqSQ~snJ4RxA=wuASU=ZWtq"
    "tmPu{N6VY=rm-(f-VkI$ww+4UF;8%zO!yNH=2Rh-1oIOne!=@9lD=I^q&2W+;2NcM7-Z+e4qR+x$hxl)L-gTza?*2V&qD^M-`s_#"
    "D)~7Qx%M;w#K5{wASU<rK&m8V`?@E<t}x}M-4Bc_-q7FiSBZVyKB4v2S1q>U9i4GJFPz;o5aZkVJ<R>10qpKxLFO%j<ph`+pOo2N"
    "9cUzFW*@Ua)QxbL)28XR{<3kCT9ct$8|cXkC+Sm4ZC%yG-u|^%$zSD@<BexOe^0&`O#!d8JmlFP7QukCT-2$Pp~YMLQ;EJ~;H5o>"
    "a-JMb`p-)n1}>RlZANL2PtPGPwp7)a3d~6GhGCY#BLyH*FBlSPcyvyi%NTSGMLF+8RU5^V*<V59kT@`lPS{jNv+lc8oqmXu=Se|J"
    "_9|?7=Dexb-xO;5cXH+>k_;BOZ42hims+%ZP?v^ql)dx>9SHw#b+k!9Ym;aUj09YCe^}c-)anr-auGTlFm{ZKsgUWks;>%($k%)a"
    "?4N;LD0wg%0<3be&>Ld_UL;8D5wIe}r3#U-l+v35#}I!nD_d!Pr?O@03ll<TJ8XJU+BP5U<6WMXl4taGdwYbKXmlD5Q5e|B;J5TJ"
    "^eu%FK0zhqZi3|`+Jpp>p+j(%wlI1D)IZXY#XcO5PnEFUDV&GW6{T$#XThr6$<0B3<S<VHeTJfWQbz?kJNQ`GSN3N&5HoV1c^Npl"
    "bglV@zQh>5jP6*K!)PK>YtVNXnj3;G&?Rirz&E6Ujx04C$1(&mpiT}$6Mt{_yC1afx*G`C{X`!2A9K?-r=gLna0azkX_Nw766^5v"
    "t8C|yUlhKA*ZUD-@VOW|>5h@8MfboEYDw0~;QT{(RihvgUb>^WL~p&Ly-f0mspy)^fM=Pa;O9W(Uho@J0aZ<#H~wa*CNcJcTnCiV"
    "2<g6y|3Viokd@ddAy=0g>wo~^;e=v@<0hzG@ZqKIVz0<+_MqwwM@cwMO^P9h7f3!eBg(Z!Dot)U+gnS+;~A;y+feYDDcGbwa=075"
    "E*?AnEUzf8l!<v{1P0T-`_xK|=p1TRUJCq=%#yQ#!13-|qj6tI275lBkP(-YyelBQi?kd!PG7aO^HyC;NAl)Mwy7W{T7erK%3zv%"
    "QkUL06=%lCEBy^q0X4tq_TKAmKzIr(K#%&1mX)FUjtjH76GlAu4S8L;sMN!WugbSZ)&b}i(`>->>&80uo-z&(IAsd7Oju59vI#_g"
    "B~de{i@KaL9A9XH&Gvbxmq!IzsKEK%(L+V)W7W<G;p(&bab=D&7BQAjiVkf4bD(#Vo<b7EV(7A7w5Eb?;665(CVUG;=x1QfOk!LZ"
    "Sm+X<TW|6Xh1r_mbs~c{c?uc`Un6EzDtMu`X&sG<rU8Z+_nXAq*dBrOMDK1j+pcI5`}T@1)3P2-T+}+o+VLvK8nqh|R6C*YENQm="
    "SGt*?4Qy7FyKM*;$pq-Wo)9T%WenlcW^IIXONmP(<exBnEsr`;M=IP;UlT(#%(MY%=m8>G6IQ+aDE8|=3Fk1)1>F6WrQT#}88q|-"
    "z?q%>P`=zIP6}%|)u6$Cn4o3Deq64G-+@jrW!O$sa1J~0%-s*dAI!tp8VW`JyBpx_*eCC_9ufCVwj4?9j&-oxK_zXnN9^@w)Gaxv"
    ";j~_Q<{`Jl4r8VZ$wSqU&$Lv|Ifc(Tg`bFmLg-@u@HohiHNPRqxlai1A&G%<$GcSG++SQRt0<hlgfGHJMGI4pxs|n4du27^;Kz#("
    "lZXsbnX;yxR6>Q{u!LJDA#)zzcejb7gy1!+bm1V>IkbFAaX-_rdhv!^V+wJU0zOA_jK-^}xr^sjflfu<%SfU%OQ5{-)UHPAtBKG?"
    ";bB&=5NJXgEZgps;P<9cpHB3pSb005GrA`MZQL5fypNpuu&GxGO<PFW{^leELk-O(vB^?Y5{dvP=@Bwwhma)^{l(-}H0(mpLCP8b"
    "lC12Lplmb_F;`9*h(rlsC~Xf^eRq(dGKydlHc(=DXw=fGi_WCg`1_$uso4j`cc4TluHmC5`b`t%kqKnQTBZZ~q&K}|tL31V;WqJF"
    ">f=L_+<dr-If1ZR8wCM514xL5g9jN#j~YdYJQMkvnZerCppgVQMW2vu7~(XFBTKkS(@|<yLAuuz<0#Alo*Wa$JsO)vhLqbqp)OY<"
    "7|BwY;3^>nnSz0RbS-C8r)C)0TfzDPQx$b*7iGpiZLqP7L}1e(bQujgN=aSdB1=*}9}r(|X?2ZR?86ELd<-&N0$~=V=+JPdY&ZeW"
    "5>>}R_b}ef&;PTP)W#}TF}^Bv*MB7x@#%)OCIeRFjiM&I!5m2w14>oGEw!69DSrCHdb#S7Jd0%mpfp8wj<KLsTow^f`_?MOn~+>6"
    "Tax`}@)w?`YG{|`Yv=iTHSv$I^jb02`ZDTfSQ&~wp8y@s_zRof$Gm=Uyj=1c)_yt4S^&8~Tf+QK`xAvFo_w(x9jcTlr8Gh!85&;D"
    "#$-iFwJ$;psjr$qBg|6}fPqZmqeh|wWFw8nVI%D%FyBwINX|K={9qd_q&Ss$L0daZu2ODw0%!YR?96g3MTe94`%(Q-FcES#XpFM@"
    "#!Q2UQ_q?an>KtbS&ou4;rlKK%TWLsSBdt>e(g*W73VS4kWm04qiCb5+i>!O9s2(wEo)k$sI}FC=q;_DZyUdJv!F@iG*alZY@XDT"
    "zRuWej@I?oV%Il%z#2;kauT6~BZSl1e1;emoJ>-Z^THz}Ntzl0VN0?qT4K?7p8>HiR18XlgCygSy<KONM_0TJfZqxY?MOMl2y|t~"
    "TGVR?H2Kjeuf4OSfVGJvrV&mXT^Dd?2c1X=W8n#4DwzUiX+)E*fM8~Y$c6k@7ZnPMKGyRj8)73477*#Kmqq`uxdk+E&-(g6iRfs)"
    "NF4btHuEO-5E-TU$){pw3l7I`N%aN>@$#w+Xm9>RVSk_rO@VF_U4F=#*T5C-vU0>rH(PBacRW*4%0^nABJKhp565rnx{BBgHsIlI"
    "ej@|~JK#XPr4;Q8*&2QM6;Q`M#sdwwp-?bEq-}kPM&9F9KH=@>zjF_~ww2zB?i++J-Z(*!vd>PA0}Q=4#x!wsxA54C&f45XaGeqo"
    "SrOCYAS)xkNS#il=I8|4OAY^HvH8rv6Rx8v2p}9N-rY#`{ZlO<q!=VYVfOS^(-e0#Sr9!`z?L3O7Y6g5uvhZ;J&}e@L0$xIL^!94"
    "rv=&r%m=wdBPtfHumo2Q!am1Ks8O&!LIE~X??_5VkBU(l49Wi;T*kkH%J_fb-|T+=GavQt=YJWtrLRSu_+ljsuig=}&W>bnobHO="
    "sK~0%nCJ_~I%#%q7Fk4B$`IC^U@^c&f9z66%>r{jMESvtoKECar*Rl4S(+?c)n`Si?KIp|HX6&a!{fKvK|?jGJt#D_a<>A*f9lro"
    "J0V324Dw7=;M-RL3-TVA=x}d@C!QUS|Ay}tv!{Vjz<qCc(gG^_+j&TRV<Dbv@mUB>F`rI+Ov(rk#N9~LRQAQ~2w9mkYl2!bAF4ym"
    "W(iM6dZVM%ahDiwQbIl#vI30~7+%*rmL#E7(RT|+&LX}3Le$ayc=M6Y9*zH2QAbRd03Fpqu%08-grPpF&?%8cV{TQ6acOLL*6lu~"
    "-8*w*N&byCc;%r541DQ4$#S?W9-@v_LU>M>XR5whj8K0`vKQYSirL|~gHoDdWpWn1kkgp}vPmM8=EKuN6C%+j=J75PAz<S<M{2$Q"
    "YNFD|n^;I(Lv+Su>ogo3liND<p@<ej%w2fZcx{&gXjtr3lsT@~g>A~R^ccz&`{Na>+)t!(5jHyy#(_4{Bv18H%R5eCA>j@nR7w~w"
    "%Io(*vet=xs7aSt34_?{ejz;-GFCO>6HjAKNZeRjSCL&_hIHsNq9{}UjlYV24UG$)Xa!wp-Hu8yXoRl18UhOwcq*6m@GDa2pa=vi"
    "H{RfuY@o(bgOmG+&sMw|>d`?mofDlQdgM+o#%BQVY=}wbri<tal~<P8wLq9s4ibB};m$=$T5>iG=mASq65gNnK{DdNOyV4Cf=$4q"
    "P`8vIWtB~*Lr}0QUYP9Iz^2HV6H#>F53<-o7LY`v2q{IdsK15Sup}mO$yaTvo6x0L9Z!<AKn0swTu1ap@CTuP@Q<}<^ba$N!Z9rM"
    "BtV}BMBD7*Wu_KZWEskQ`nJla{u}ggIg4jAgmX7Jl};ucAqck|M8dm}ZwYF=rY{Ml4!e7n!l}2ZUGE~FWH0zZ2;(h4x5(|+V#!H5"
    "lj>)k|MVp-KH{b$`|@pd+QP;=uqEoM0TSU*^$>f}Xjx;V*+#i`e8m)<8Bwbe)D2`E+qdCu3VVxCIAZOQJ=E}OxG2M4?kZGUI3<>C"
    "4XylxR=hv9EGAV7t4Ru41QvL7TxsyLH#n@B%nYuqCpJGXN-Q7?(DJzujK*r;M|l7gz@hwOCWDHd=QTd{jgPpAgIb)TeUe@@*PNdW"
    "$h%0s;gBz7^1>u~(!h#CfmXy5v%>);2lxr0mid0x(y>z>wGenu)IhRxgiPDu({b2*lMkEFQEgOm9HaUOp3$u?NL4)IYNx>y<S<PQ"
    "dx~%KePCx3fGy-hkmV{d8)L@d!lLg~QHvLf0+>@kya+<=%-^#ImkOAMQucV&lM0l@CQM}%RwH4QZ}EK;p0Z+loC!43eLtuv!f{Vc"
    "q=>7`imH_ImII5htz?uNvcIogJ|qGukzXRCy5xvXZ6tU=wrqO#)Jy=g%gOJ0M-}S@+$J#vYX)}jsV}O{Y6mNG;FJW~h3K~pB!9YM"
    "L~1(GY;R&ft-Y6V9-VneORU)LqXEfnV3ZfB9Wfg%EG^@(`a0ym1EF{ve{!DHv-gPeA5C>zazld*7o0P_bJX(K-M}JYmVo39t!KOe"
    "4tLS;Sb%9H;*Q#hq4a5)j<LJ|{%&v8L4}VQk=#l;g2{Trjn;^Y9ex`&+1aARq%GpA7*AB}^aK2znTfJE=~ZdqKZr?e>S5`_#rO}9"
    "K#&;<n1_B{5mUul<Li2e%(|LcX-)CO8qil<5$sI*sGPc|Zm}RT=w`7KvQU?Xg9vHMM7mt1%Akn!HIy6;8%@nGvOm@WDrAjE@D82$"
    "C?l-A9W4k}0~`+0eS?{^^pQYz>{)4tSUyFAMO=jo`v|t;Z)4N|Ash|TnY^S>UF>#02p4&CsOxG9x$aNErT_{TIe>^H*UuR+3qors"
    "p>YN`vh|$ScRY=}GAc-;F-^w*?r#mDF~CgW78h8=sJpRea}PmczBR%@6wvPp>2B>$&XmKt8|CP)Jc+33;ir(U+lrwO+h;V0!eWaR"
    "UhTWcy?g8C7Bnl>aw&N9*G~+^x@N&8Fr{3OO#0Cil*yL|m7&RFTzWW1@-4KdDz+Zty_%IG0VSbMK~8hVq!8oTPm_-zlC$SRHsfGZ"
    "?VTV-dZ)yz4lm#V`<^{FEKt;MILc16l^RwQc0>noFBt&ysmM!k&Y7RP7L8=^5Me?f;TZJ9aiiK-^Bq#SPN%r^8OirY(5TE~SuPwG"
    "s^VbvUqkU!4N>i+FO0MW!{#SU8ILnC>ZH1vqi|q}p2WpQ#sOfirL1|t`F*Er6jOB1u@qSs;p==!eI^Lvub{jh-aMWyLr|(f`c!(K"
    "ZT>m<8@z}c(<?0lDSZ$iRg=GUm)M3=?}#1|15F)-1wkeboL&JN;6!4LYYD{{BCr~A9l9Yc>@0+{HbogSMDIBW4uO`Az~NNgga>q4"
    "Xx(^Q+q87HOVFa&Gw5jjokw=J+y#zrz-eSyd^m`|qQZ5D5Q#La414LI*~Arpqyqvn^pZ!LJeV+qT(0pMyn%#_eBeUq+XN|!RCXJZ"
    "_)_e4tkb~^<>qPxt_Y^$YuSwjN4;ygjFG47OmkKYJn6IDhT`Ex3kFCD%j80RY^;hwQj=JI;9Bo5bn&*b0)d$I!AQqiO|@(&zEB%X"
    "55~F^E?R9s?25@G&V3W7&5)r~%_cIN5*aC!OGdk2)nODhX;yhnj6d#vFwd%aT+dHSj)gz+YJgnz{#Kt+;lGRyiDOi*13cK@)J&oc"
    "mIh1ZCeC(@W~?DwRoPK5eOb?Agd7*s4@CzW21eq2uZ2FiAKK=C&<w2ZT*OLIvqM=WXFxp;?puomGPs*?7^$j<P=dB+DLLCXTN)-$"
    "iL+$83;K)iJ*R7c%SIq78*d5E;r#@$BiPSBW=uJ*i?`#JMML<vL~I<_gRUT4UkafG<v!7=K%ATW%{waNRgxq_DR~1zvgU(@NZ}wY"
    "=$;k;)GY$m3L%1c>b96^5k%<`cJm<GstN}s3C&O_Asvzfydm<Rm+b|iLwj^)mrI+u^d|5jPg0JkbI~1iD8h8s?RH*+qD2xvc$xGt"
    "Mu0enh*_|7VVYtZT$_A6x+ZU(^k(Ya_K42AHK#%3sTr@-->jLPhM(U?qGItBM9ak6m1^x9bw=Ja{-|dly_h%X1wSk=v&>}CBu>E`"
    "Y((@gxM%3}!Ltm9;AccUmJmb&9*&}rVO<sG@ibP(wxKn0mB?~By|lD+GZjqo4@gg}GzJNY^%>%~^npjyJp}B!_$1$kwrXIRky#KH"
    "z|_H0flfe^Ce)y;5K)qnO)k^S%;xHt-Dbp>GkQ+(G*FKRWk`wsTXKj^`tYcBzgJueTPJQ)wV{0_!UwP{AR0sxdTkiSkgc;yYQPgw"
    "S`2U(AbZD^fcIN?MB!BXuH?DUy4hR3zB3S_nP4P`LMqK6tTa^;6>}h!)FrPn`jiCg`5MP@?l_FO>458N*L2}*20EcDO!YLHKG58L"
    "7h8=`Z~2Wa8nl|ChD#`nBOaiND5iuUMq`vWo94%!Bm(f|e~}11hQ~=mJ8v>n!s-d)IO)>4^J`d>sdY=lM!CYIE2{LYs<O1<D0&%*"
    "aDv?#H&9x$yJri?==*r+*c*bR67LhG*`M5shgHoan<>xu1Y?kFqkMz#Bpn0-24eeuA9pdf(4J8JzVN=kS=(}22_>^2WOR0#8scVg"
    "!oUQ5w+lP352*)c+nCj9Y@UiG*>Vr*3}VMSp;#?&n??{EqwgO|ff)@oJnkQEh4y-z=!&OI=}>P{SovZDJ}{9=D!6UxFDQ=FOTR=z"
    "E1I#itYzJ5kRlIc_QnYC1P=vY{PQ3B$XPO9XKLXh;!NQ_-&@4)cdBG0Q6&T3>$Hof40@^^AXJz=$CP<CTcNvWMO~Int=`-(&4rzO"
    "`AmF=erF*RYJ7?QpC~a*MbR)2EC$w7|37ZW84We@%i3EHDfz-7s%Or%rv>q{9^#im)=lE$y^9IWH%6*hv8EZRDh07(S5UAC%I&|*"
    "9KtCV1(wEy8`YwOy@W_ROdhe|*~T7i!Go+kCUMbo<`8M#UDOAbuF<+j!ms=uHo%{LO(sXrwqSWvfp}o-=*}5#71*;|?ahMoZ_3f("
    "kO_@!h@q0~TXK6jy1TNh5+K;o+^yyA-kTD5I5_Tl!V8KM6M^il;?=C%_a;o4_ES`{I>Ne4QE!y0f=zn}yCZ=N-cX$9t?P<s)nSyv"
    "AFAi5`K3>Nn%Km4Q&j&*VnbhUMaJ(m+Ba_sBjB3(Sj%I?Y8{Wd$G1Y%(~v0I4y9L;H@xX<E>e!9#)MnUaDG2en~tNPMhTQ2xau)="
    "KksN(1>k1*EUKx)8uI7g*+S8XHLI3YjZ{#iQC@S1PP0B4uK>*+_Et@N!(1m@PLK?SSxGEhLkTvI786ZuCK@>A8?Rpw@(=Ecz4ibO"
    "J8%Q?t^mmay-cna${rAsu*cS-TGX>l+qlj^AEj!wn$~|8*=rF<myi#fi)I7e=v4SkKxa8u?0L0>G#NKwQOiM1$-WWQ4BO8-HSSU{"
    "^@Aa>r-Uwon}7g^ujFWsblHU^4B7KIBy&s=q#>4tr-5qO51lM100<{;8h=O(^Z|88Do%PhA7Ri<NQfx|avC^7Ol#ju7y?%~OPv?a"
    "P{`Ze<V`XV`7SUC3{J>+zi1VTzS0A_S8y7o-_V5=82VC!){d$Os<7-EvMGYvc>sL{ofTRL?(ttqT{HBe8b=2PzDzG&+1=|_`GAze"
    "So#}P5cc44TSf|88ayZNO*E2Mdu~s8Ij1>GLM)oopoLYIIo*vbyQDuAKfDyUF!R0^>XAV$wAHWrB<_cXc@^doMv-m{rkp7W+RbR}"
    "UhuVJg4RS?u008d1UZ0*&W);)XJ_q611GpR!<?wlImv5t&jCx>I=OhSgJrty^pXz^KR#=z&R__z6D+(n^Ghfd!JRRiOq(x!4@4`l"
    "N{eBthX$y|>;z?rkyIA`_eK6fx)I&tTK(hRl_nWZ0X(yHrgjA+7D5KizkQc%WigZ#>tN|Z`L;sn;yqDK1w<SrUX0QPZYLlm979_B"
    ";2O!HR+<qElHChoeAyrH7eCdq%f5#P8$w$4iT^fs1h=xHWAp3n9{#UK4=`*1h&B)><Sqcgw;DWgx3ftD%-$Y#A8?Hr&p`fx9qj#R"
    "O+chKr?Bk*I6+6>RwoQAxXo7lM>Gi?%*dfP%^D2}KO4+zS&x52ZInoV5~ibBJKJuF{eP&XazKlCCruB?s-^yE&`xDcW)N>0w~HTE"
    "#4+GKtkAGal6-j*xj517#D5v9YEL6BkC9tXpOLxyB>x>fFfQG@o~PjwL!{<&D=I%<JP;zpWW52By=aPsi>D8k#xna+!%-;3(bOGx"
    "j$U_2Ab8U>ixM<aLQw-xn@G%N-%2>qePqUgn@aSyIv|ky8WU@-w}xXeB>t)k&F5tEQTa52v7XSLoKR?FlGxwb7i(AHuIHw$%#bh}"
    "0Qm)gp%4<C{7pzr@eoXX=S+fxr6OmW{<b^Z?Dqwt-dCsq?Q11QYl{Z+F>0w{g&fUTPcMx~e#nnVBJNy>ju6)P(S$3Am?Yx!_(ZB{"
    "q55_t>im;e>%SbwrwwRendrBvw>&!BHS2VEWm;{;vI4wdR2*}U-`dNCo@WrrqI{OuB4U{!uB9s&=?4Rd*7KYV{;peMpD0|Wf_xGl"
    "cVO^YOL`=s_g^p#{>o3D(UT-f5bt{?TaI38Wz83Yro_IVMYMt~letrbBuUEt&z}mcc2A>BV^4*8k_|@}6;VgY_i?a8%D3HA>a`ZK"
    "d5HgRw)bIN--~X?%Qj&9O6ieZ^-+Qa6xc~k70ov;ra)3piRn|%5Fv=!D_R(Aea1_nw@7@_;dhvTJ(W4s2&Ll~hL#4438^|C1ya3<"
    "<M(0Otxylj(m?Hm4V<SbYkG5iB~gZ}>l4j>(+J{6(?z(~Y;bxbd2`zxLH2$(aV?6|UzLB~Jy!3YeL165(is{n9(Li+*b|bP&^w#9"
    "cQ8P#qGB%|OquXdKw!q;1v$>{9<rL&NT%WBWt{<H2{ie{GMCmY%4tSI)5|Pn22rsmhOugT8+=$lBp<+e6LdJDOd#`k*WjA#MQ@)Z"
    "(2FSDEt?sLBoOru>lzw4khf7u0&-hJiVkK$85_}gc(mccp%)4P8_cZ169{1`+~k1k!TJO}wuIhB9#%CwWno2TAz8jqQz^o|G9XJO"
    "j;pm$s1)qnRwjmbIwEiTjhED)f$9l&_Z?<Cb9b}h(REuM;i^6>+gx};l;DEz821U~4!xCI)G2w^mWA@nnJAxw5YLBCVPm;i(5?&5"
    "VLpu%RdU6Jgh2aEz;U}!5FiQp_MnV;2sKTIi~nBXEztSwI~L$qcqsVDTk9K3kq&+|13dWJ@f*MK-k@H<hnk*gHzz`EWA?=PSjQXB"
    "iMSvQvgRxx4?%VXdL5<X{xJ77Y?M!GEl`U-{J+b(nCS`ow74Pu!xu6T?PotdY+I5|kHw7RD~wck-`ISDXC;36!!M58xn=VK&Wnf|"
    "VL9FKhV4^CQF@8ZI<)ZhZu{n(w{Ts5MgYjbOO)A@kXOQF=5Tb=b{A8Zib;upTunuxnxorr_ay4@cx{X2X;t~#teeqW`BVts#So5p"
    "5P8I*R*aVlAP6McN<?hE<fxvO0!z`H8yZ*^z2;wVFGf#n{agUf?9U0HkqEpu4xVh${6@-FRneVk-7`7ne4c=?_QgvHnq+<S;)L-*"
    "2hT*T971Bl!}!D{NR3DRmP5ZG+VU1CmQmE~{EH6IA@BOc>P+I11kXk-N8nQ8<3Ui4&ppStu2sc%Jkn+Noxk$XQy?);=+zsdIrtci"
    "?eVF=RS|7_tLHjX=F(GtdTX@qI{Xsk^QN;``CY-oVh{%a;UBONumfT~pSf^OASR!<WpAisCUcGGw}-ChLF4FXd5HYw5H_Knf=Gjn"
    "f?GaN)o78gruZ>oNrSftw@EHJun&$J&pxgGbOy%BfQxCUFy?1kYS=NK-0Rf2L3fFwDrzy|1%yj%yCh~GkP_5oQ9bTMOMQ3>rw3}l"
    "nFE}z0gf{vgiv^Ffih$$WM?6Wp!rf7VoR)WmY8su;5B*;yS#ufA~Nx1tWeB@fdL{vw<CmtJTEmwsOb#>&5)$`MKm_1U@*%k^6)a*"
    "{0(L*$nJNeAqZWy38oq7n-l(~PxfWFh04rJ<WZf6P?EflW*|LMJO<zUW;_j>yN|P=PBko#z6wF5QDx)WPOT&zJ|kxS&C$fFV=I+P"
    "_+%WuH5G>JOfj6XIxrndC28A?QJ>HfqqrsYLsTv}iBO2Q1(hXGx1qJtqmVGB!c;(K2)M0CrSlaP+WV=YX)n4}qkC>sLSY8&Q559i"
    "c|(3|Cvh8<p8ivUM=cRf@Jr$dbA}I8!%B7!3Fgs&UTmF$BUk8}99u-aK!_dvU%)qk_tTOjx1um-O1wwwun7$eLK?JqJ5_Vi$ClAc"
    "2fv_ICQoQ7*^N^kaWUiG5)xo1M_mL^zh_u?EKuEI1LsUy6g)6^G_&_{Fo1j~gL^hsxChmi4jEtg4oUJ~%>q5UZ2TcB9l~p0hnI=j"
    "=Slx>7|o`hmO-hQ6p&!}g4SuAtHFT>H1NV}RA+{EXb_luiX)#A7xszYk(P>?j2uAu=DbIATbZ%O*~;dOTC$*_WG)_J*iCTpQ1A8v"
    "pAITawtNreS}$N-WMk2t>H;1ckTe#tE`mZJ${)%Pv{Ns{(h#0*M)Km!p`(Q4u?F+BH=0IIq6ep4ALve@XDg{^;|wC9EQl~P&vWb0"
    "X;9IiLgAas%u`4GY)8y&cs-JGtkl0R=1Oi3{ngCiLFNFPd|Z`QR7YF{TFuK+!0L*SAhrX^@7|@wT`F(G+{wJXNhC5uvLZSr(Wxud"
    "lv~`iQJrKcpNHB5{abYmkU)`2mdMQrlR_-+NlxS6>}aCyZ#;VQVGd=>2i3Je>o-Qj289Lr49yoCa3@mlO`{GumSQ8`vPo@+=$Gtg"
    "F)cWl{sG_~$0-AQJ|=KR4xPhx>nW;PPji2*KczxNoe`MiU~&POBkA^_TO^gT(@;oY({wE)S{|}r>_---#ZXGVyKN|Gn}^5w=OK9h"
    "@EGjWeKTJrI|N=c<Sbbwg{?#>h5`8?q2Sr0eBhtLgw_WA2kaQ3fd%*lnwN&h^8TFRsyS%GrH_Y?Oi-9lL#v%;PY`)QgJqQ4o|Lpu"
    "g0w0U;Dw~7Cjma0-BtE<SEiW@%)jm`EYpsz8fN7ho@YVz_nh<zj6D)FB|Q&lM9G1bIx@Er*hT6R4Pe@$qncgBGb&6GU5feSp1?g8"
    "Pk!!jCS~_Vm7<u9L@WrDjE9mol!?Jw224(9fs8~8X{b=N0oz{22>?4#j6abHF}599YX(?ohJps=^t7RL21W@DMD#ONZK$<mJWVNQ"
    "Ad=cudI4x4wiFrXoN4u@{$bMoBVm`R#PrQr4HdcB)Ub=a%?p%HQ1J=A?5K5VEhSBUc=)JaYu3{g-vSW<vvv3s@~d#&Cd~hf{BYem"
    "@N?L3Nnkz+sBqYr%W5_aBqcJ<kYcq`{q87P**EgDpf)TX$<KeVNqRWVQp~=J26(>^%Se@xcJGzhBnRbu4R!der9kSg!E;XnF|GG9"
    "N>xkAhGik9kKwc5X~b9+bc~<r%T+L>+>243){reOnfHc^ndw&aeABWmHkLNNhq48-Jj+&IHFnr#p+ypO<tuYo80Cx8#?ONj)VmNH"
    "o#ZkUZa@&h9p(*)q5BKh8Xo1?Q2&>Q9Q96R!7Doq_To_?W1=A)li1jz1E>K;t}8)mSrzj}E%FN&vg~9UM48F-qtJFf(RqQIJ;e{8"
    "sldTBsl0CPfB24e21Kb#Rb8#tA?_%MKFK^6Lm7@(0dl_4Adns%;Sm7vOuS%Xi`Pl>C<?R6Wcb3Jfv${)wQo;Ol*q!`r@5Agi)1K@"
    "lJ_cSkS-nAF@^Cl!$?M|5+pqF`a1yyD9N1BnzoEx>4g~@Q29rxO4bk;#E|%5c1t61Yt(m+7I`6lnq6DDKs)&6p-Bj`5tc{VSA+AI"
    "CKr!KlN?2!{G@t@!8h0zZ=rY7ufqs*;BjU$IYKBX+vcWI6pf*Lo_6cP+eG0+Aw&C&trv_=Db|!j-X22@O7H?`s{Nj}4HanV!3IQ)"
    ">d+9M-lg*czro&N7%tK!g_>fNQrDILi_ukMXXmW#M_jF_N`Q?mLnB^Thy`!q*x?|TX(lWNbH6jyrV}(BJCyfPEe7%of|!=v?7*+g"
    "R8;MN6{u(84z^+HXk8OL)(k+AjG9YGin7gE`~ujA&5Uzxe(PL#@^SJnak^H>WO@d|JY`>tUFa3LhBy<}7xIT}E|&1Q(k6z%U3yh5"
    "kB4y)l`=f<FX&xwt*v+1W<>QS@aj6!2$$}LKni?XNpjx!3d~_2y^PI@_+!T4i(sGO@I7IcQX<sl7@~{LiGc_t*z7yMQ6(s(pBQDX"
    "E@oI=6kfyD__oMBF`t>IDy9g74}xkBt;Uf&CBJ$r<MB{62=I~|L;Zv&!Of|{tQ|BLk+;&iC#>vIlJ;v?77|C{<|(u>Jn67y(EK+$"
    "5d_qxRWEXK!sqBdkBAPC7COLe1OZc7jc+vsD2Uq%PZ>(+JWZw=v=Vx#WYF|SGaV|i?`Alp?jlHgG?#)mi=!koLVg<&E^P4;5b{16"
    "TN?ccc%gpEuUsr@Kxv-6(KU@M30uYdD}^u2wN^1u)=SuyAFagp3Fm+hT8_=hLL5P|b|IBYfL=RJ26yxL0)anA(<B1IwvlB2NR?<{"
    "stTx~HIrcD<WUrTF^YC6F$)ln7&p_C>HnsVOjcZCAC`H;tZk$Sb{(z|O=47=zUSjJ$1z6faF`!y-U?M+Ozy6U#gi@DGF<I}xG?-x"
    "4N?Ld&Y4ap)u^)Z!(G#SCYAmcPLQ*Uba+VG4>L7CXquH-T|;TEoPYc*G+I%$3q{|OG%o=ll{&C-KPXEm_=Z1317(JfJ(~Jktz?oJ"
    "`aI~duMSTfx`rdCGUrmru?@;J3oscjRP267Qv%9UBcC#-s-_|Zk{@q1R3M??Q$t|fTFq??at64vu})ZjUyjqAY{9lLWvv^*&je=<"
    "d;=k^nhIuMIFu!_L9PNST1uXUTb#7uDWVX^l^C5xQ`cCaWhH+<YJ6l;hLwiMnM#i#XFy*LR2XdF+YK-;Q8FOk9*(@jXdZ|cg2I>~"
    "AX9{~!`69Pjb3u|U9B0H#$upbPe>m9is=xjMRY8xnQS;(E`So_IF#cwcXSD1nrtg4-@-Zr-8tm*AK(ccRr2SUu!YcbvT=Em14SBs"
    "g*@I+`h7zb0!{n_DB~SJ6%WP}>b7+~lGqwqS48+QjS`qIVwrEf{v>-~aZBiakaL$A*BsF^{6?wh5Vx;8xn?Bq(N_(K31+`)hhp*b"
    "^<6x5WyJz#SxrSPKx&|}-snFb`-d`sfJ-%ZfT}`Z-@^cUl+u>#3-+S$Zp;F?xOk@T^nd}8n6{D{_EUm4my?d94{N%8cPbu<_>Pio"
    "{6wT+UT(@1uK7d1f1qRgV5UYHT3?4n-LG&i;4W!qQDUM0G5e~*!h_js_yWW=pd27olEQesDqsm1O}S#$i<RmK1;rjeEvnEMsH8?u"
    "AD=kF7Eo01b_xX?&b0nIv=X69*qkD$Y1PanysBfbid~}Y4r|q0J<uiyh9JZh)&pAKEKWZCAU}ac?X8K5kz$FR@X{*kM~+lEzUuHs"
    "=;4InvB`A+UF3wlpqg{mDFf>jfIVd|hZg|oH^E7BK{f{<MRUlsGX0jG-#l>hs=PB_6oO(_Qhp=DV73dH`Tu}`bb6ygaa8{s6lNw%"
    "di@1~Ylb26XH0LkdgK@ok`$^FFFG!*fr1@Nwzjj#WlDVm%ZzweNSzvLk)Vj92Pjx>u+_Z^nc$~*D4^d_0{Y1uk$zOkTAX?6lCM}Y"
    "q8^djwXYURZhW>;y8UW=WX(UFPzm2KPGpoI6pYCyTRVx2<biR;aGuRzt^+#SxhS2Z7)do<SPy%3qk1)6V7h4TgSbIYejS485MBhx"
    "BOe;U09A+M2iQqtu^y<E7M>0l4aN*e1+FO9P{+C$@^Sbe51V4DMs`9+GW{rPwd{cyjq8VuF@r`+3{RYLb(GKO6*Przm39<bgsUv-"
    "WBW5LG%#MJuJq4;uSTyk$!y;5Vwz?Qzj+)~T3D4M2vZFieVCPbPS*|kf8ejsk^CZH@<IIF$~S@{Z9J+dl(<B%Ksx;5L0+IJx++fq"
    "9z^|t)IYftCT4iB4;dj00tQ1rr_h5kO|c~EhwY(w07lcDz3X)F6U-ttpg`*a2u18V!I#I~=7X>ZpxBDUi1)|Ru;-Kk{iB+qj257H"
    "2W-wkz!WiinGr&-XtYy(QL^EVt!+~s-C;Mu&U(?qpqf;u00)1K%{+?eMUYyk#&616=yjWjk|b;Ow=c-b$LR!~2>+65{p#YXn8f4k"
    "c0#y?$l}T?^HC&0kc3REB(H4hXXUuGh-7z<@n42VASPl#xt#F5V|1OzqXdts*UXIK82)^gKS>cE@f5L8;ci+m6-A}o556T7Mt*j!"
    "GvZYzIoMBA3we8lW%iimrStQj!VmuIzb+_5wHn%P%>5sKQkX1P*|UVx!<x9yvLG8~+$;yykJ%TUWp-2^1ejSL2&snnslxn@QMl40"
    "z?<1oRXmyP3NAWQU}NN`pMO=tG+7TB?*0+A9*Xr7$07<@x&qwuYDtKT<gg2|<rMLW8AcZyza<Ox_|2+0W;s+;S-WYOQlpyaCv?yz"
    "C^=wt0uq#A8YNKH*?+e31X^blCa&9BuQ;ySeUJBinmP8%1&#`rO4-!D64#*=B8bR0$^T`Vrw~x-wC|;pHa?Gv2-`B_-^!R|$94bC"
    "(07%Y3{bnLcI|#F!lldZ5tw~6rp@4Jh!(eqZMUKp*i7XIdb#Xak2WRYX@YRxj6yVwQi=)3a!7!WN`OBWYHx*fo)B%2m@Yj3-bqgh"
    "F?HsN0?KfUi8-?9r|y<@wbFhP0b&s2qiUQCe}0)7CaWD|MoYAX68VZ<5|vk@5Ce)2ra&KKB88{{#}R&Rid7}7Rh-%dErEVY1utP$"
    "7+NchauyPd6Xig2@RTz_5n_tuU5fa4glH!Egh=qwdS-oT^1IOUVc!fCK->&RxZayer$s^nm;~F)UVJ(ax)7*ZBo;pHZ)*_Qqm9hC"
    "!t{i|+df=jZH%hKY<tQtFcLPwBlvV~Wl)0#Aez4390)_EFUPaBVe3sGceJ+5uA?nhV{fG+ZfJ4k=nCLD?*Xc$fD16uevsZjP@+ct"
    "$slJl%9@1q#K``+I1{PjIhqa^wffUVDs7G>MBB_-s%mhQh1><NMK5;C)wooWO1%s!XrX!7pgc!Uk%^_uH{`=nwr2k|mmsSfBKzk1"
    "9@oi%ad=jkF87h5D82O|cF?(XF~k9`<W9$pgk_a^9`SVm^dSdRR!2B4!-}SQIu#;e3fjjRP1sP)xZz-bX%<q4Ie`u{@<`-=Y}O(^"
    "L2V(t#Ms<28fc}Fks#jg2Py)Hx%Q1{$KhFAu;~s1(BGSL><P*sIcNR@Dd%)<B3dV(>G(&4y1#`lo(8sF{?bfZqHunQdXa?SVuFG;"
    "9AZq3x7zSsnln=wwn{?^<2xD6ErUkdkD(Y%-gRW7XNAxp^inEu1-fd1suUZbxXNpfu96(jMil1J)L_z7*h}R8#8btlByq4PuNJPB"
    "*s<?9(Kt}@^dM7OFs{(gY46DBlJ5i=pf(@;f&`i~@SIKc^x={7_*1BppoWV&9BK<_<kd93q6iXdT+?9nZNW3c#ybt><YHg5RE{Wl"
    "X5zFx0nIJC>1GzAK;eqo>^XLHrg#?;Bmf)px>c%(2>(UafGdI1M^Ba#f8Q9603Umo`v?{UUXI)p{HYjD6v?9jR39yX==C$Vg0ez6"
    "9Gi0BaE2n8KmU#e#8jje%ba5+9fmg{2DTBv!JqBS1>QL^=dIG49T+8LiXj?RO`JRKTalnBWB`m&iBTOoKoy$+=*0n>D8~Y9w~#gw"
    "I*-Re<U12xAN{*RAyKlbrc+QxBVgI$<o?nwCCfE=Iip>HYLjyk)wx`=WDy~3?bVHL?)ENU`Q6&ID3hR$8JP$s83`^E;KTSuoYtF7"
    "4^jCT(cur-y)gF%(+^}>?)w$56Y5$jY0?{-eW9?P<rw>C#@o@GORSVqJ{sddj)I0yMK4;|qNqc8EOgAQ6GnwS&Yz?vg22x~57!iy"
    "M$2j!>P$fK^?hUV((e+qXEHE&sym=8LT3vTdT<9};#^J~CC0AWQP<c3@x5Ip>u$k7nu@(lykS^X;rR@@?c|x|mjjR75!8j4%O)e*"
    "^>-&N0k)Q6A1|FdwM_<78^XryOWsi?Fdoj5OVQD4xig9(aa=dcYI?*1*d!pBaYBwjn6;weI0dZ(WgH+umGyYG(08CTVgfxz;(Iv9"
    "b{rhp;74ZC^b*2%XN@`zh<nx(Nv!EfbCGCJl8Z6_PCA`gKhqG}*&!cFU)t5)!sFw<sAV_bE=ttJB&FI7Zh)qZ(gzjQcvCQCt1o=n"
    "Xd@8}H$gr}Gzn2hT7ezz9+~TB(_is7l=JyP1bhV~xTVILH)x0wQ+=fcviQwR>W*Pu`97U*ctDgPaN!dnrb+1#pmSlA3F^oKwbpm)"
    "q9!>8FZdYu1p3+inUv3b3=GCzvT-0S*)P1K8U3_}Rr#z;C|l3>Mj*j-HW2r>(X_I%?lhM^x{j3cGGYXlFId_wV`<YrHgy_;A6V1k"
    "z`2iCE~hU!n;UphaO2Um^cj%*s-fUQ@>_Vdzi~gB5bvtO`|bzAh~}_gxP6o3^fD#HKVttrZ7zgQv>^w2QROf!BrI!a4L=m&UEulR"
    "KNQVUCkAB%4IFhYtEag&K65j==3%TdZ6`$vn<lXfGplt_&eMwxkEJh0@df#VL6>EJ?%}b4ff_o!lJtLxmT7HpXabrNIeN=fJL@{("
    "@!2>FQKg@B^AvQ&s6kz4Yhb0<B~BiT<e+n6cetqh3U$%Bp|}I;xi|)fOvS2?vQ3Ba;}4Tn#-qklKFG&8ugOQ=p!I(ne-(oU<K?J2"
    "Yy@43WCXtFFYH<4>I|!<i6+}@vdu;Ht8_`O17uTP(TZo*()24IjZaMzg<1)pl4dxP@unvp59vIdb_XK`gg~#rY=<bduu_yitgw?5"
    "6Y3lXIymd;Xc5tB*Yw_K;F&%ijpW;^S8iSN0PN>QBoqag1ZU_`@u6pnm%DW$Z5nftTCSxy>}me|=Qx7_#{@9QvJfuK498Mw(Ys0b"
    "6U<pY!ww9geSrNGP?2<6S>((Y3c;q^a5frg7aB3N9=G)Z97DLMSo3DBJye_L*)B@aauU*mLU{<BEK&@*GIwf`RcQP(`EiNHo&v^@"
    "-{m>_5cG;u;hfY<HND9al@%3sCmbb{T;)QJgVB&e_R#8vsT)p8FSrzdtA?-iVmv&-t&Wmq!4t{}t{2hx>Xs<U<Yw{M)IJxttx>ZW"
    "_-+Oo7*B;Wa#7CIdR76s&dw7dZDkGrL*hp<Cv0gn88X6K%_D9oWJT>D+C$R$g;{=Ha0|kex0%UMzqkHAa^%DQY;4t*yJH<H4(ryE"
    "J|3#pvH@VoM@Ua(JX)d3rZ_DQ2}nH1^ZLYbcZvQOVR|^+E+ovdvKcu88!gTPl4&^|W`ViYS!fNhtro#TB0E#{!iUvzlLjBezV5)9"
    ";Myn;{h6Q*bZgw&lEP0VG)R#+z&zCke$b;eq4+PHklV*oGxB_<U;_R(;~zt|c%k4-$OO+k+VJJ(vcs0{BP2p>I9xbJpD%9EF+iev"
    "u^CI4Q|hIl#+ZBRtJY6eto_R`P!RS6rud#p)of(2ZE#Uv+GHlFFiE+AeaMZ~V{Z%B`x^xc`ilrXU+8y~!e2>j$IWLsTClbuBH-eI"
    "mON4zF7q9m&{)#YV<TZXCsK}08K*v&;GWSNB>8=$vJ^hWK`CdF5`VS8fV{*pa11+?Dc#?M#tDD=EiCfCQD<jjk$r<c-aA$DjuR5U"
    "TgZ;?&83mC=V1YuH-w<t0Q4C>MNIreiCnnf{W=QqEt?F}3PP~X6yl86nmR>2ZrQjNW1(pXWp!GreA5XpZN6Tr(^ea4)b`6M#*kz3"
    "{jOwnlS2EB;4VJ;a&yWGIR9&9KhP1Ow!kMVe4lDb^9sx+Px+d%9zwwrUc0BFM*}B_@B<Y*dy0d?uc?vj5*M+0SCwmT_1a1JkSo0u"
    "C4g%Zz0HT+S<^}}`3}rNcz3@G^)=C83!+|}BoDNj1g+Ln1)38*w2TK%_IBS&n&4(9u#K}Dh-9py!pRlZSP%S#N>CpC0{0v^K_fcl"
    "L%#R$C=BtNLvT<t3rhmfEWSCT0Ur6wN2@;<^1#bbG2mpE7HhxD;v3k+$pGUKmc>KAo)uWQ;*W9%rvzl8$ZkTq^Khc2yoZmzVO+^j"
    "g)O8V*V_ZA3#!$l$#B!2X=vu1Mb9O7@)I0*CuI8RrGtY64i67S{EHNZpraw55-*{PlO=mZq@)xbK7|#{v>S3;n3xk|Eu5mIpj2UJ"
    "<%ZF}JQFcQKxht|p;NPo$|T|R_#!mdhSy>er98vs=N5sz5kUJP>!tOXVs?F8qV*OM2B)?Lc>^hQuaN)avD=!jmKMN0yy@>v4>q1}"
    "WuSP_33!0FGZcPCn(p2THcrV}MhzTICw?=>dxD2#G;~~Ae%Z>Wqyn6R9=h#C8U8V=$&>F+FPvF0$8mY#=*cxs)I&RjUB0ktjHmGj"
    "!Tn+302}o&NaASCYQw4nuh!EOAynqF2+J+}Wzx@sq>(r~IZZI78&k5A1|hxhNN;rlChNBWnq?o@k`gKeoB1LPQOr*wgfsi$XQC-X"
    "DF2;|6Vf(h(f}hZL>PN``NG3NO}isOpNop}3lSAlb8FR;PGWphb>1MYul)%L2S~};;Pj2(NKuEkw(k8fHq_-n?qxLH-&n~`EDlHt"
    "Ki-n}TjcAKPz)D7z<SX>c1YBs-CCm0H>W8(6SBK+rveX$0-+}TG8Su#Z)+@Q5<wv&(R8R9vs?rNgS47XUD(AHLO0|g(kc)m3xSw4"
    "&SL7AD!XVo94FB#oH1XZIS}o^(@pQ|xSF_hYW9`Ly$*&lc_$i$wNox5&kz%3FMQ=rSW`fJ!<AwImmVrX2b0VK-ib%(Q`|Dat@lM7"
    "7(T0Jr67UtBfB{NONt3?LR>zJQmEMT757(}x`rn~1LhsP#0xsrz&+wj4jw|7k1E@+((XK~6>Yn7$mpEG7h!aV(H1d0A%l7_yqTU*"
    "G{^xR6^Ol&+$30Sjh-JC&If3~El}~K*j?2?<u8M+CffeKrR3Y8BOr_&!SF&Gja6nrOfgveiW4t`sgnZI?xJ(U;UZ3VBC6%MazoH2"
    "IMc-QGUJ0*%Q8*fT4{z3+lr&&+|4tftU@X1>D@@S{G_-V3_f5fOka;flrQm#RM$YoLQ5Q-m3ERU5@5F!<0#k!M3F?uI3n1smNoIf"
    "Ugt<u8xdGhHs**GAhPbvQ7q^rD!vv;Epyr&TUs1PLQ0C$b;6oW>oSfZt~NKk(lj~b0N@Ov2{aUjK82zkeopcTI%_vh0yzbbPi(i6"
    "02hIg!pgZcq)1_YHbH_X$@!<8;2F$WMsn8E$I?snDp?1X)XZz9hx9^6^4gKUjmE<X$s&p_;A&80hV%XB{}$Gxe~QtT`y-#nkduci"
    "z)(5os2`e!T@b!aU^>(Ev=W#_wq_!7Y-deW88<sIcH~#j#RD|hgp3Qd3l+L<PJ<iNwJC5!q)tbYD@YV8ZbB9ROy6G!q^9EvawZwr"
    "{!H;eX-a8WdKL+FlCF-)ZL&}}(HsNv^pb$WTLV#*LK+x4H+Qqyoo`Aw*De4a3^1o%oH$U}w=q#9T45JtTI@ktnV#mXPgY2cnM=m;"
    ">dAj;K^RKG_!k<P!9TI04(w+rNSHMk+&#%SeB4JF*Nf&B!nm3rO%nY8dMg*>z?I{m9)_~8=M-yBrm{9(A9_)@$s=xE<dDfwN)y;K"
    "`*!V$g~cdo21Acs$VC=FiKMnT3%7ZFxK>Ehx$>%(Qu2y&;1;+d?S!5a%WBl_U?_uN=9Grwg+WX4Mj!&?L1|DUD1}Vq8Wa?ejzhr~"
    "RbfS*3S9#Eif#Fj3r-Rz@*@sjBXHp6d4JBWTs6V<@d4IZiCpcpKNqBhW*U0uVycIdVUV{pr`xz(oD_?Th!pF`)`sfWy=#uc7_TI>"
    "kF!eR)*O5C9ArxJ%%ElomklxXC0ZUFBDl$h!$Qq-E8cw5Pp=wFtbvY((SmPHN+t2DDU^ozaf|(1W3)A`waLN>uU=SUpiWwJ$WEMg"
    "&$V-c<}Z!;Q#^bheL>tWFz@{|K*5aRZ$`^)+1VVEM8%A0R7zVP4iC(iXRt5FV{?)u#R(?fwRR~Q9#;wRYS>9wBpGj9>V$j2Nw2ul"
    "kB1ZRRn;3!a-bHJla+45JPNjht8E9HUbTqT)5gkTx+BZMlm=pBl(B^H7>cgeWJkm6rr-4YD07rq2(iQf#O!-c1##`_G6G`B>%PEj"
    "vBsGcUA2l~@aytme}LKtjJK4p@&fh=|I&&a+6c-n_$k2PXt)`q8PRh#9A8;9pmRnLvw1dU%p{Ii(>%G@L}6LAFl~zo$B;^Ol@l($"
    "iZN31mx$Quy}huupzlXn4^dN*r780`_OS+M5(l@qI#Cp?f`B^61Qf0Yb=KtK@*eKN`lzJUO=1p2Ig432;@&g@&>)jANkSh!tR<7t"
    "#xQY(ca5~wE+{-3{+j0RIxK{ryhk@$*{30mhmOG81HXj#_ILmR5b_01p23QEV6&;0h5IQXvI&96pZ^$c6kR|DVM0A2(fIQ}!D9%e"
    "0V?p39zq*bQ9VB-{#S^izO?lqxw61lCz1Lxa#1t9T7_{~hYJv$WM<*@jo=SyjEN@}R?$=>$5u0q!VUogK5$J|lo5t>r(j;l)Y2xz"
    "(Q&P0JC2ecOixV6tYlG~&M!`wd)g3Ge7t=ULZwHYWfQPmB1wAD6b4#lJE>)pd*X(|g?|B$cRrh!CruqQ5~>c;*3}HW0WidWQpVuv"
    "r9-q6xCg;!1_n}o@il5sa4&|l{3c325dDC09RbUyURKniNS;2IF^&H7;dqGq4Zf%cM0~Mdh+kl-M)m?l*o0+)sKCyw6ggqbw=KJ~"
    "PdOGkJb`afJ8?D(iJUd|PTmD!2PG<LsSv)-{Bkmpz$zgpvnR8aQ4kqcau9}2NPtzZ5?Ygt&L(e8?LyR#4=pBKpgx^I=1K0{;XdcY"
    "lEuRp*Ix)4WX8&t=&2=2UB{z)8FZwz#mx&SgurQK6U-{#m7n)d#D{|hL`H{AZHPi>W-p_<buF8y=dg}X8Q!wnEcr8{->Qa=;mwok"
    "1?uQYiRqHOT3>J-6VWYlpl_tgCKWew3gzmPi7>OO-lXROt5YkTA<bf{B=bXEI{>`}kvh)ONx*(aE``VsfSbH`NAYsHsQRN~E`IX~"
    "DF9&L2M#<5#`m3|XH(>(MnQJAJr^QQLCc&R<}|>v@*~5mtXEAH-qJVed4*^^P+JQLw<I<n<N=|+mSxMN4mSt@MygrO0+cKp_U;KX"
    "jRxycHUXHh>Mbgspd4GNYy2F<fRNG<ZU35d*!D-dw8nsw5KGb70u>qr2~{YEqjMV2I;kW~`&wLc<WW>k82xebbkE&i!|7L2NzmWL"
    "a2aqO(J*Nu{#a``of;gVj9E((J2aRqks6DmUzr_RA&~MWy)69Q0xWC~<{OTd3v%Rl13fPxbE7$Bc)&cV`$>$4LAQf9!{YBI`*}}~"
    "P6)izks`{w2$v$>L`$UpirPon6(b#f&%7vrq`1YO$1xaUBk~AVj_kJ{qk@pV_h@0UhqPRH!gaC<VF=#1JA~Q~{hE8#+@t)#{?pVx"
    "*TkQx0^8vH#{}lQ(hK0Cz8X_7KU`QlT+D1`TZi0IT!@6t*s$wlx0*z?p!I~vo5IG+z}=V%=Cf{Nh#I%V9+bWv&mJsMmJKLT_M~hb"
    "p4df<$Lo@Ns<~2o=$r(gk8ySonHyxm@uWsUgJ!Jf6Q{7W>smmUBj-rfUE}NuLzX#k)*X)G0T#*jA*ND+kAn#g`i_aYEc$t>Ll|M@"
    "jG8O~AtbyNIHM_bvHkvR;#iw9o>44bc^hwkj4!W@{$IaPHZYsdr<JmW>+_{Am9zum9#&ZixDQ*8VdH$!EUk_+&NX%Vq}j4(d*N40"
    "709Z!FbzSXYK_4f&1qH&6dA9LMAb0qRYnYs1;!l$fbDXebXv@U>|#~5)@;C38|twJ(5A<MUtJ_djsjuuwBaO$o}p=(H`%U9t^lbI"
    ")nFl)F4z^BI@s!hhVCzSy>D5jv35kSY7RRX?X{Y~c!I>R>~97nqD0erloL!{G6`x)roiGFC|6<xofC4<nr32b$5M;ETW^XR=}8cb"
    "UT47iEW2no-xDPW<YpC8JGOQ}13zLmwxS~BL;jQ#wHyHCv6=FOV_Ca|5ceJ$Y9376V3wXR@~O_v8Wt!HZGVn$Ok5_FddjFSSIgR#"
    "uE~gKIL5y4Rzl)&5e{<@iLg-A%_fn?B)B&eR!?SfI>KY31qg3ipJTFLSQRu{qV30yI9;U7;U!`~zBJOcA75H{CU5Lyr1R{yv^&0J"
    "bQx0EBgKl)LfyJGB~*DZE;?|WJqlMYl@uwgQQm9N>b;<!TDxvmolL(3Rnz8q$T7et@Tj|YC+0gv8SuWAUo3^Ml4(%o@bjMlsO^g~"
    "5=t)&P@4^c7~s+~0%W9)Z*vob<Y^O9JkNZg?9o2U0dds&pnkz&!}awneFR$^H&XIOP+ser!&O7;#Pnd1b)Sn6iXj<ZC=14V8cAoq"
    "0s&JjQjVfdD8RmrCIX3>kcIt=lNW7BG~BLAk4+<yk5TY_>Jd#Ftu!K;KLm7{CK-Yv7bQUwugrR@aHyK7z9Pe&mq!I&DWLKTQm~#D"
    "wSxmr1uXYZ*7SYB-NaY;wThV$x+4ncwV<#QHxGml!?L=#MuTr=&E>GPMMnV)Aeb`#k!UK@U<e;w4IK63-G*>*^3s>Pg%{j<H0>zQ"
    "8}+x|DG%36e+iAoVHxRuM4^e2E=U}@ViZN!8qRn);$`at6RNORS`Lga1&8DxW>*QQhbDHdx7tGHRR>BJU?NRL7EFa+4c!~wSlGK$"
    "t*Xiz!UslX6WV#=y(6#i13s_d$@>AAw-URa8Ywnw4@>zbK?&bAGW$Vq)2wF!5`YI(#gTWWZF%T@yE6g+VHDwJ8Vm`-N9ndR+eNDr"
    "?C*@Ll+4PeW#GSA+O{}Rq6W3V5hJ5-^bOj5NWfz#&g~rDqzjj)kFA}?j2hZwzMjsIFgJ;1h|kwpSKmjf_ZkIpftJHR0na1hICcu0"
    "Y=zxr5H=YE4jOwDM%_Pzqwnwtk45@^lgj&5wxmMifDXLSjjABWlJ#E6KQv*8D?_HF4cb%)`8vI_5mjDhuBwqbMIQ`_K-N0Bu~UaN"
    "g-vn}Q|8e;j%u}*JvZduMAzg)1!OBR&0)XYxs7~(ic(}L-pK?ZWM1rfK#<8yHzb_LR8uH{84DZoY}g9I?44;C1J-ac5CUTgk#jhf"
    "N@G8${DtRn9$tUNok}-lm^&2>QL<@tbZV$S#;l2|<Q(8Jzc{amMoSWZP_>prSp~MWt+GTSp~P?u5(eBiQKRc@gTI-vSMKAdOO_L7"
    "EKC##yOaV+vDO|m6frtYaYKgGb1XH8(^^7JPp)p_-hohPtxGv+l3GVEEBXxqHSeQ$7f#07^v9mrkC}nEM;pmXf9#VGb|@8irClQF"
    "ane;NyO?=~hW|H3ULsCV;DV9mAmV<kdf(xY`isM;jh=bG7(r6-Xp{>hn-8PlJ8brg#<MS78x|LnA8aV$l2Zb}8m@r(W}Ft&9;D?u"
    "EtW2e5$Uh=%)Tj$SWF2QjkS6{C7h%pRz?Gc66g_&Id}%g(Y$gp^7Wyjg`^d!XuYtD+B1#yjhUOU#e{q;rKSu=0bzr&(^40)r~K5O"
    "ITFGO=Z0wapc9)=S~xBO{%&Z!zA^_>od9}l90W!LFPGeNZxpkEw()2~LiVRDJ^_mlQ3hF-UUqH?b?No}MBJKsn}vT&&rl7Td{iU4"
    "9<!(k8e5seQ|}Fh-*bP$G>D&dMkNB#k&G&b4Qw~52ALcw#lPU>!b^T0-eivM)^dV{{3Fk0m3CqIe*$@n)!B;Xn$IqTwD<6wfBsuF"
    "OC-#^TsR~O9}2E4px;vejZ`*T>VSCJuj&rrZV3^aO^2E=UyXh=VHo2KC_^E(DO`GLz!!9U*c=b;ZnXf^iDQ^`P!`wD&eu+cY`11?"
    "+E@jQrZ_kzB5XV{tw>!-1murKs*NoxBO}<_l6aGvIQh6~NJ8?4Lt~Pk2re)wpRm;^Lh@ZYTE3K-518!9lgtm7UE?8?$L96{>zP-Z"
    "o`D1n>57Os8Q|E*8LUKP(&&`^0ixVYkrFIm(dfoCpdN%>0LPMQupz;WTK8D3lQd-VNn**Q7=#bH6*KWo4RJIhrHO_YR@yhxCV-QI"
    "wU|yg+{j9;0!+yKCWZ-Vl<&o+paRJE@!5c+Cu5Ap5rPyVcn=Mn5L^L4oE+d3_SBZXxJf~8C}xvpo&SpTmr<wAtpqKUGH}7Q!5Nny"
    "Cd7bGj!h_?!->y)ndK&?O(F9FI1&vA2zZ<UT=MJ^M&CwEaXU7?`m%AdKE(jRkX?-`4rvp7TS&SBM<0JJm31NGfZ;=X5J)F99Qi{{"
    "wGZRVOxv?Q2*(%j^yv&8as^e^kI*`8P*7o(JP)u97#yeKJdmnz1|HaHbOWaDelq3?nqRtK8~R~2($5tgI<|;;Z|kvl(dTdmf@m8d"
    "9|>l|`#Vn9PtMS06IDXmglQmfTs4F-MrI0B71Dv)3u)uo8|}>tmmOS;b}(4vG9EB?FV*iS15&-nYJ*!md*-TNjspgfYe=G6K$8A3"
    "`^KCSlKrS|Y`^j3l}lM7a`(-!d%HvH8!CbmUpOr*Wj+qknFXrz!;7t!dA?x`LVpDia;Q@dt<`YsbSD`JAyDJmB_BeyBQ^d%*4tpa"
    "L*}~8dD=upm}{dlxs?RbO@<N8eIx_Vp|GQ~16`>I_F;~R&z`Ayw+D6>CV``D)<Zei%6Z@u()1t%e{tX7c4)1Px5DHYW7h{=dUx4>"
    "{a@G#dN7xe|G6~?lP7tX#9D)9w?}oCE|L1meteyG-uaUSmd$87k)0O86Ep(f)ius3rk39dTDpExZid!As!k^oymm(_wfuP>M&feh"
    "z%r=YkBsd#QBe}uSV%pm@Mz(%u%>8%I721kJ_iRt-1vc=1-^$_mbT~>&kDXT9nIr<f?;S%)F_1Ghv?WiG|F_wXc3;1v$9w-{YP<w"
    "*#K<c>fM2=M^Jl%b7v!_Kk!4oGL;TyN)Vpvh?CfeW7X6Wiv2p=%uQp6OhaT#<g#If8AJa@<vKJW0K6Tg=ECOEDcpt0y~p`nYZ_>g"
    "zIewAqkASph16lb8uborXoj}xyJ@Cv77_Ebp*Xp&=&5ZDA+u6jn|!F&iCjWcv*QHd29DHOQX1ijg@=8C<=IKu2y()LKs!IFElvmx"
    "t-d&S?@na40mm>XU2LMGoN-@)MxHg-#V0|i(^cxikZwt-*3}xL$ATdvUWo_WEJ~T67=>K2qVmP0tYRcVM;`I|z8meA03fH&_wLE("
    "J0WQO8wu4>^^eMq;iihgX68Ms$ZW1&Ou<qwE-tzFmtNY9;3sC5(BKJ#Q$GBL{K$TzGJ%+k^!yrWNmrTpBTf)6DZ`25CG)?DhqGDW"
    ";3lC<_lY973`ajx=2664<i1W0WBt}p$&Ay2z+Rk0$ta~uz(nKQYC_HA0KWw*C*UEUILsf*FZ6pQg$G_Uvv#00ji;H7H$T3(y2<M5"
    "cM>K>-xBslY)oe?*N+Kie961LBS7r!J*8vR;ti)&ccV;hr-4mwob5>~BzAo{C5?g!>e$AyX9Fhm$ayTL+h+iIQ0tfKrQy+-^nEm3"
    "l<iPS5cOe3%Ji;-XAsRj0lpjGOqMTlm&T+7bD1y>@v(8AUgm)c&m?gJ0iBp?tVzaFEIh@Gg?+oBdzqo7=5S9V@NiO+V@a`qfgPI^"
    "4-+YQSR)5a33@$is(8BM=^14qCQ*cFoIItLP(+P4lBxDEY=dV3@x|yNx=Ql&LcacR2&OZIHDn@HZg%5%K&*u6`vxNG0B@+h44r6S"
    "ip;F(aK|QSjo`3Yn_!@j+tY>KxkoA|Z8xJ)Q7#qfD;XkS^Q&*of|<~_9430S#Y9%r$Amp3^n+yX*}~wo@#&D;ZGx>57nM6qv_r^d"
    "DI<Pyu$BG%M-v7`?vLduLrjYX<nR~NxI(7SX8}+r?475E7AER?+;Hx(#Zs2@t%%{`2x2O*7Hh?j4wYO{^KjiSFvw53p57#Ha4jzK"
    "fJ?F=0vW=l9TqycRl*WHS-3IK#`P)(QM#xS4_b)^AIcf_|9E5ScH#s?Y^RCy?R9d9f_-SD#+CWf$;I^pV(zho$uDHtRBFAQoGGtC"
    "Jtmxu0_+VTc^EioZygm^{|M2Y(gCQCQhzCotR7WnFRzqtGhINBCOs|whU$&yHig9+wU$39`AI%lS$iMypiN@DS&7r6oB>*R(pu-3"
    "Au1vrZZ=&?a0H|($rup{2=h7+34@`Mi83zz4lP`gIF;HIM<5lzH-ZH>+--hk1QLAB_i<B}VYZ}SG{=nEQ{X&{N9*p$0_=TBOy5GZ"
    "gk&3fu$OOY&+OHS^^v?Ho|6@%(sEqD5`%zA)_yXmdukx)9C+!~X{^PT#)xKFJ}v!D(C~}}4Ip9R*V(0`WN&8fm)R#uisKcBW?_Ef"
    "x$!A%#C(g$9h_o_EXSF7$nE7wT92bxEi-BRQqD!0-BRs|DtX0!Y1nGb4oLza2@Y5KP3Z=0@$!ylKs+vfV|o#8_REMkq=Y1FK@5&D"
    ">S#8kh)Wo?;@^e0M3A9AbxGu^*NSZbMFl7rH0=upSv-Hd;B1J34@PakNkwIwct7h&&SQKOQ`CJvTWu!nkt>@@U?5EATa%{u!_|je"
    "Q~Btou=s!y)+%_(Mgr7hu+_v{v0{x%&BO>67uMEpU`<zgf8$}cpn{0h9ssV`{8kRWDGzIdqpKjY22`Ylw)-OfnIJnQ5P*NAI>#pI"
    "(?aW)0vSnerqBx)G@v=sn8JKMESoY4#zVolqQzh+S;2D{l`~$|*f6yya58bhcQVm*)7Nk)C}*Iktejw=aG6NS$xMr;Reu7J1ud~o"
    "q)!)qpPDt)4hrS6R|`0$j&~;!VYnb*yo+^n6RDRp7D$+&VnI-Xj(hPh^jzdQNz%9{(ocuFWcut`rzD+v5jeO7%|xubjS&}g-jHm+"
    "XnJDF2;c_Qj0bTQgpg-K3&deG`-<D-`8k!`LdmoA%z=$`z#DEbD%x{oN=!tNJd1#KM4Xa)I;vabm{b$$u#nkCiu4{hd5)aIt+9%O"
    "nIjyo4g*YiLL&LVovEJ_7Du@-@;U)kBAYeJh>JsU&<&ZSjL9PFM>y}dpGwSHBkquVT__B*rdSelr1mr#4`_8mck!W>c18+GOeZiO"
    "eIGB!?*B!AcJDsNPs~>^$ts}yLV7Uzd8c)Bz@hQ`bEg*%n_fa@Itnd()N*!k9(V?7!Zk&fKS(kLq@pu9_1~nuB|Rt(Q4uT;PHt{Y"
    "BK%l3HXyM99mb7%rSr2Am4r@QwFShFF{)VmziexhL%dT31LSDanZn4p8W`u@3LD9qySB{xVk1Pz7KU?$<N2Xb(M5}A)_1?56bkvy"
    "?=;1l+}3w}znj4~vr7vW0_K8(G8uwF$J$z=4O@}0kXe*$2t>jk>CEKDt;vmk<S<{110;d)!`1~bYbpqTKQ;N+I{h7@>jYYfUka^T"
    "gVIk?^~-5#Gp&BrdD8P`ik19k8}@g%`&$K~I`gDawPPa_oDb+XLR=BtwdaZ_k2W(rbig1$N+v1WM2boje~6x%&nfMuH4k?PlsK%l"
    "p7-bATes3mfl9jw^hYomoGXDh=JAJz*rC%<aR@$&$Yh#t34BE2i(8`C8S>+vp2;8wlhYQWHXe~Y(sm!KCKDBMtEfh|JphP-u*iI("
    "GF$$MM`+<dBdpQ34HvQf#U|Cs@>)3xEi?d-lzMR8oSJDf&gQQ)W-9oUMu7;@pF;`W6)cMPKddh1err|yZsL5XBq(|I)FQZwN_h>j"
    "!lMuIP7_8yK;y`t8+S*yCRB<g)Qq#6v{I?{>Z4FZlukl-V4~U@2okW&`iu4s%t1C_Jm&wLkNXQIcs!o)>{iU!s_29=Gkjm=3>O23"
    "bexU=N6!prPSw8YR58euGaUt}I~XaxYP7LO$3B8rL(9x5{$e}QJx7Uo4s_0K`V%m31#Ky;abdO>X|=s5vAqaT-~c!1ZB66W(V8#d"
    "SEB<p_sPM^cxI!&S#@KFt!b8ly)(nKG9Frce|~C<4w%TiKegXES^#<&J!hEZOd&d!th%D4$Ke;xFt+6YN^wY~q~K-*uh_s}#Tjjv"
    "c)<>+Z=f0nnHI4COwpK2j&#$s{~yAN+Awei7g7+~9l%**lDl~!@EGEXEO$pVV9EAIu0%OQdprj@TAyKpc2RqsI&ytv6b;t!L`V#)"
    "1SRvgaNkl2pz1Z25aqCwzlvoCRW&HQ;f;<?M33-~x;rAa*%=S#No%+?P{8mgu};4szJ?8b<gk(h5Q#*vV`rY2^Qpx+AZw}NhP_J}"
    "9Kzs3Er|SIcqJ9yl(|IP0j0N4lIR44GM;XZ%?v|M7R<<NR3bAkD1kkk|4LI>mrJEzQYa@5u^$n@GZ27*)++^Rfn{Usp?o5RTBwUa"
    "K+gR`yhD_~>X=>IgcJ2b@z<In45~>lC<YpJY~f;7PEdL{8f1-tOPYI8X`Nn|oI_1>6hmAU6O*Vqx*h&d5glx(NFW-$Mv?<T9FF|o"
    "KGNhz&Odo_KgkLHNdfgwM>iubzF5-fSi*+(fEqL9T*6Oh9#ST4%eb;Bb9P$a?<7~zRTdZ{T!Ow;eNHude^pBLt7`E~qcF)DdlC|1"
    "7J8yeCV)4S$V;W?vZoLtt6{?-gxm;qdkaadY+Uu4=#O_4w2SWNp12q($)e$+@BwDY)~}Z?p+-q3>u8~a^z-kRkVc!4zzhVl6`N;B"
    "ql8e|lXsW4U$kAs`dCzYM?a%}h0BD?rvnVl-W(vuK(hb*KZwPo)Y~aMB1>7BnQ~rS#p43M{7$JYHfI<lUQY*WB86v<p)%?;s9W)c"
    "C<~^(TVrR)H`>{37F8x{hgSE@2z_i`vI7`0Jhf8bjKdmzO7@?`y(i4spZk2musBh0;4;)nRD}o)w;K0g?!7>b2PCNSSKj8H%F^bY"
    "(?n7#TUbblI%h)nq(=kONK6&-K`7Lt$}mGT4Xy>50=l0~l?i_yM|51IH3;E4(l_Y2?KlSzjR$cqY@Ih0R;W7mV^iTX-hTd5IPz|8"
    "w;RbWrH6gn0dcPKhG>NGS-(sijmiU;QAt6}Rn!p6J5M{ge(6Hcn@2Me?JHs|OEnz7O;GIICc=BTtT?bO)KdYjY&nq=-V28(NPbA9"
    "z*M@cyaRI=q>_RS5J+p2|A-y_JWU1xdz7f&1j;^MiK|3Lxr0$7dyluppbF$Sx|TX!q{z|!nuZM@BY-O$iIhYLziR}Ov-S@gq?EXF"
    "NIMX1l8BTESM)ooh*QBiV_w0YHf%4cHGv?C|3I*gcL4Ip%(`@x?2bft5{d4_D}aKNa*cyWZl3qWJVD&3nCgW3SyCVRpe+UnR$XCk"
    "+sANq^41P{q-hsX@Zw01Tqf{3g^ohln7j|w_jcb`l^>ZZvCg=m$yfo9vTs{@AV7^KyfQ)%_olSJn+l5M4_&B4`i=Ding}Ju_Jgm&"
    "Q(Vy2DrRA^mJ1jRZ)dkri>$(@{CZc=LyPDetm!98Sg0Z+mSBC$$!<2f5lJ=!$1EoC?5r&sLKN+H<Q=T`l~H0y*<{#_lLt7FJoPqg"
    "z>CB8u_<!Xw~xUhH!pO62>u6M@3!MOvSw*gK~i#$$h~`BkrGWJT|6j^q~z3_%w=^?1HCaQ3>wp@i@uF{u(7q)ZzScO1ytqEjPQd*"
    "+2KE||62<S-)@+t#*K<D>=hJ#-~pW$6W~K(dnM~llKI6>o09=HlU2V!gX~nJ{bz{c8jTgrqD@gKhv9mYFyjL`(gd55qf%|QhN7vI"
    "j2$mD9~*6G;xq=Y=iWP$YI3##nh5ojk)vAkcx?>y<w<J(;)39W*Kn8I1l9@-C61i5hPr{4@?`v|NuA2Y5#?Kq>q}vBK>-0UApUi?"
    "Oo<;x+I(a*NN4p_NE;KqUi(UfPw8Fx)Qw+5`>Kf#A4VfmvQmi#Kqq9+MDS!3pc?ea6vMOWLZee3)t(uug{Y#&fk|}A$ovCuDKTxd"
    ";4>WOG&vF!874%=9n^^be^3q13R5<*o{o-42K<se$M?;r?A=_2!z05SU&}#Vl6VT6*~h2cf=08fEE#i{W}8~*aBN+jAQhE&bF@jt"
    "C}?sp`5FhuIw_DV016(B3aT8Aw5H2JGBRDurb0$}492-sGh#}CeU6D1KmwY*H1;jG+WQwBL)Zb~(b2|-!f-cAl0z$z5pNX&Kx=hd"
    "DjEZXy=+(MVi`gRIG2ab&c@wJX}8a$i~Fh<9ZIuwrJ1vu-;FFMxVk=vX)GT6Y-Y%5Bx09u1jtA^3okYO1(i=n12$IorOmPT#n1$M"
    "XNYLJHo7GfEQ&Mv1azs98|hdYp3jSU!}j<|%c7!wR6H}s)&oZ28YGXomv+?3&LNU4wVyE%&*s_?=N1!aan;0xx})w@R+Dd>*|62H"
    "GE_6?b*yXgnWe&1?p5K3wma(pju1@q8iSBZ-vDv{hY1TQBxm24M)CyAxAO0)>XEwscqWo;=9Pc&N{=(W))|K~k8JZs>1B*qRSM?B"
    "wkvoZVpVWbcj*`n8^px24(LK^<L~*)^soAld-=LSjWBUsCM?nd+ZgY%*MR~2Mb24pOcnh37e5XIa(Be9I4Q0RAq!{}&};M(u|I$W"
    "aU%~~7!6H$i3Eyg(~aIg<<3qhY9AZWV_P1-*J6l#8(WHq!r2I6o*^LFIH4A4>RbGHvctGGI26j)m{R!4RZ)=`VgwJuWr~(AiX1pC"
    ";M_?UMNH!{^=7gmP?CJgq91T{y{_Zw+ZFBVTo%q^*fl*F0fxH@h%pR<?0!6-M%pu_%kuH;FfzY@4$f3J)|xv`V(1SP&F)cb;$>u}"
    "=9AYnaJ^W%6s7#<EMVPzhCpd1zYd=eA%;J&fg{iv*Y&A_Ao9nhE##g-|Ct$ATg!d_;|h~1x6pVzM<5Xv;CG&o`K2<jp<6MrGx=O#"
    "_mAFQ3y+ezv{^VtB{V#98l*DE8*K5ORA}}*`%gxYSmLez2<KU<n;0X|=GmSpA;(QvWAyV@^#d@jv3YQ+5ENtl>ys54Uuh&q%?Z4-"
    "iPL1^8-9!xkkSR>Fx5`8Iu;sCG5rIzt=*shI)>zDM_tSA&%eAwZghbQ$qxvU!k_(b)rdlzmi&en8b0B&IM-Z}_&~yk=E@=@E#deH"
    "{|+o?Digtv@PYjxatu^72xf7sdQKhTv+gu3iL?a6iN%9IlnKi30{`9;JU(D;LRBCB8=z2XTfGK+zzq-KY#YAqS?_j77gx+lV#x4s"
    "We;b@@Gn?YHI~@4+ns^=F2U49nI45x977EH!n#9{NBj_(qZptX>)#5X3LKW<#bHXnDU)6MQ8oPOoxbIBx9b~Y8T}Z;Z@9sbaku;Z"
    "d$;q#iw_MKw-2#@*a`KGvAg!jykjh0G!x(&A~$qL%&FjJThJY4*wOuMj7FW2t0)VWH<)_tH21W(y5+&l^TJP)RuOC8p??dN7UER+"
    "oTv_SYutq_X;M!^8jCT*e7afrw28&r_tAok1I_J}a$;!qa^Wt4xV`FipOv&3K-4LbLwa?r*m8UwFSD28HH+q?r@n2?Edi>n<v#p}"
    "we{ldyq}{6#)Ls^(U`4TBTD+hT`xH<?F_Qc2IGZqQUo9yaO)A1%gfRf6(}_>@}I+O`AZ{SuE{_tiaNw%^K%_b&sh?ci#*h1*|X{="
    "vr!ExAi&$(wl>G(AxN${&u~pd*r0Tz*=RMISpI}^ghj*JhN&z_*y}P$1U3SohsAf49!ms3{84B21OAFqI4Y26rkeairD!Tx@L2YU"
    "wakJ{zO&Epdq%ejzO!nbR)V=!+oPrcF)IA%_C%&e2~9@Hy%>S}Gn~{QW*mLLJKPAZ%_i{S6{Xu{)l++-wZ?g^A3(&{oC*C=%D%Da"
    "j&3FsWoDp<Za*3)H5;lS-p2OA3FXebO!?fz*J6ryz_9FrhIyx^4y$>8=ATn9lKixBeR|b}6}u<m&M%a%@M?VjR7&__MS@~_T!p|1"
    "k#4*8cRLqpp{&?4jdW~@;Y3GWA4z4&Q#cot6H&95fpTu{uo;KX5Qgvx6OL)J4f|kNmZ1d)qx)a;?$u!<dFw(9<gm+Rlzn&lw8Irx"
    "7plbrh493I0oREJbPGmv(I-^S$E+qjHH6T`5*8~x@jYXFh@a|JsC0}e`miV9wEWTzM!GOU<lx;dVq2P;MpEl@-y@L-Z=LG}<D}td"
    "+{{oG^;`7LwV?*m@G=eXV9gnq`)$-_AvEhC;tlJ<QXOr67YofC`sG<?iS`F-zZq>WFz2k7!i4~)0N)n7HbpB{ZSuXYiWk~Kw#eE+"
    "ggT!XTR>QJ`13!Vz`lEdljNSm@L7u)SHumm1DkzCV*Z9%Jm2;W9Y+paBUqn!Q8@nwCrLJnvHxtC2<CMY#X%it@VFZ2YQC4*)&y7z"
    "Zh}!Go*|2lFr;i5RCQ*!chyc?9wB?OEa9?JVd_AHs3*uW*uPx)Muv`i6`bm9*c5rv&z{-;DXcsk6C=Ctcwrm9C0nytet-T2&a9_b"
    "XIK*T2pD0{VsD8n3r~MQZfp~`qF%O2WW$neOw7jG`;e^G-xba1^pP9t?V>C+L_IY>C&YR)3*7h<gfvH7{VYQtLD2g1uM<wJ-Tf2-"
    "W{g;|UYmH7B9454XPqWvVP$9p>qmyCl>w^>_<~Uf2mEm!ml2;qu)Lw9!+qRWqV<Lofzw%q4C%=<;T#$Htpn+vB_RZGCAo7y?H@J3"
    "J5bve-IXuK{EflS>V>2eTE*K$u@?@418OtX0E4i0t@b3IjyHI-xM&z`JdxI!;lQPBlGC&(t?BW^x#T(W85UgFnLqCs8Ct<m2QC8+"
    "%acos*_k$xFPn-N$x=s%e79kBV<w*M1|UNUnzq$p4WIiPFzCb4?7{H>O6ee7V?><v*iQfq^GbPhs3+jDxj3cBF(I>%A)FL*Px;k{"
    "CDTRQsB2*#3E#9VPdbEgqRp#`GLp2qDx#$?kU~q-B$N!I=TdJlFYoQ{KN+q^L_r8E1aPdP$j@Pkwti9_BU*{BnX`A{iJ+d8la2lc"
    "_lji#-m34kjzUAFA7LZ-7m>$Dn7PQCW%UdZoprw&Cgj}|9%QL+x~Yn9E;vGER#-aw$&(Nc4;5!#Z*nh4FyOkU1)2J@TxOpLN)30~"
    "@#F9jc6%?(G8kVV_v9Rey9fRp7O3?D0UmknlkYgqLtr;50S^MU>9-DHVuPYNHfdwtnH))RxEUL&Ff;CV#l0-YSfsD<&ZSyiW9eYJ"
    "r4y_lJm2hhIF=ES6&;YOO8Nb6aXw}F#cZS7>3rstu3V2n<SEI-)6_agS<?$kcFT8%MR{kU3w4=}0eVW)r8Vp*_zK`I3NJO*Cs=Lh"
    "#d@B|za0mgyhXwaEpUcQ8jlrr+z&^!fd^b&L&+K!RlRzYhjc?&M#EoB=Sx!VWsVG5W<H9;BZ4wMuq4I7fjA^YfZ~-{F*-4nDY19("
    "n{qXVZNpkXY!X&Y#G~s3D;LA=%fyMaqFlYdeIJ&zl7$V(bCBnB?pX>CuY(#tBF$Ju$vDJZ*2p}v3997Y$gJ711{bq`P_9jvFJiaM"
    "-_+Pzk;9<~A_KWt$O|CGNy)*Cs3E-lT5gA!b#E)ckjNN*qL)E9aRK#<eBmUev*~T}iZf#ed{ZY&_L_Inh0VO)?xG(ba-0i~tiKhE"
    "Rl>q)!#m|zAz#3)xDEyFpM5b}EebNM4&(p0&+b^CRbl25?v9#**Qh#|Uuk0mS2?cU;Sx7;XuxwOry}A@+=W`6#AwchCAlv;m4%0@"
    "sDSdO1DZkoyVwNrkrV`cbxmbiY6s$luOgGF5Mn|UCihs(6W%f%t?@HQ*%8&3iq+$@+Gws!Ow)xLq3;J_(;4CPpY@rQo|}k;43`AR"
    "=OabM3s2!!N0)buO<)EWr^3Z)&{H=EzaqqZDj-4*&99q2D5PMasZcQdC|a^!GbB+5hWZ@}kuA?99eo-#->?};=9RQ#LLM_xGB&C`"
    "!Aa_pVwd|u3AolB@y8idH92qtD%OFiR=rffk(`pAfo|qA$@}Qi{y`%S?)ym3=0`C)k<;}~V~yNIX|JPx4Sks*S&p09M)Jhx$wuRJ"
    "papBJa)z$QejI_11xcM-$SI_yCNIP7!(7hE>meJgqXDaIE_gui{+*>ZxJI%S6r!(EC*-mC#J2FXBOsFoB%A`Lg2}^%n8~RRNuMPi"
    "nq>H4AcrShA^Srhxe=ZLBCc_5)cvdCQ4kM}*Mmxi1=@LYM$ISOxk>Df#Tv*?Lr@zz;;>s#Hsx-$RACG$vM^Ckx+{uBH*>DFT^prs"
    "?}Ht~CXXTV2sxgJ2R8$y)Qi1Ht(K5^M}F`JYcWu38Yv>38C8H_v9~cEz1Pyp2_&5sg8R?Jw(EF{)e#MYvrp2u0>`a}G!LSYI$g4x"
    "OQ4?`{@^J*$q=1@gE7GcFXStn1@}xdP{|EnV$SEBb>(*925ac@d&2dMV#v##oI7J@R=n>}6EbLT{^$RucrwKpAoCAxPlRX4Uzx`f"
    "Q>4qfcWg)@{_XW^z;z0rQ%6q^{t+8?jr14mWyuRfgPR^I%1L!d-^10&b&FL_uWyh64!0fUFR1@b9Y&je{0_l04ocTpb)8K$V3%Ri"
    "De<mPG{KYB`ZMN=Jm$3Ru-C&*y%g5!Ng)og06D7!zppe!N=7{26C06(0gO0wMC0s2s|)ZUg;o^J61+hl*8>3q`+6>H-W7%St_II9"
    "Z3#ScVK)OOhKGrgQdG`c^cA+ap)!Vu4S*d7@eRKQQKUi$jI{wEHjZrT4}DzaHNj3+KZzOu-azs)FKiix%ttuFA6Cw-nAIO$AVju&"
    "u;Sz)Itj8C9<~~quWiV`7H4lX?p3qWecww57eWqmncI37oAXi&<@PW2F5bu0$QWadFB0x($+dvwcqoLc92y5)t+Xwv!}H2ph1d+x"
    "qx+D7I$de=5nc2JdVvWax)Az^+Kr>e7jp!`;qC{^$-EPY1)c_7)d}<MQzefSP8%VK=)z}wkvA#>hRb)e7}?JtoVQq_;SSFc{m=k_"
    "Rj&qIaa4(QGxg_@L`V|2%m98L!h`U~d!nauxxvJ^B(0ZlpxarZzB4D?i>{19E?r7~qCo<3cqqUgTw|PWK`4qyyJSNQI<bnNI)vHL"
    "ZvCPsNiGr6CG3--kq@sZekLtq-7g%8xZIc-F)w06V2r6QB565&A~;fPC66X1#bNy}Q8Dkd+-$z}-kG5<xmteFYN#Au{ZulV>ttBL"
    "WV?&MK77Xo=%{$H$Rmg$Vyr&M*&A=^8NTMX1OScLmc<jEw*R}??T)Y1=N0)}ClTuMg5=(v3S=5v;o#y&n-&oeeM`Q$(x$cP^WbM&"
    "Mm}`f4)MpFqg_THLT)uRi<d5{3BNvfI~QKTap?WgEi!F#Vld#h+TI&FD7JXB-&27B@1I;ep2a^FmrX<THmu%Gsxf<;+99XR<`q`k"
    "_-M0@`>EF$A@yllvBB5rOoAQ;Gx}L=%m&tDsg+7}wPzm_1X0U`yfQ1cMFbDw_`0O*lj1$K<+<HjOyZ;=A@&%*i9Mer4%>&QG@NmL"
    "3-#fCkl_&NQv-9u6WAfQ9&EG|(ld-Nm7wR})@2H)9-~7XOxp@KUnmZvVRayQ87A4clF8b90?**lI$Zfvij}|rP98Lr=V@lUKYjfS"
    "5VW=|%??qea%*^3<a|3<>pWlOaG;NAnN7CXd$-2kBqgbdP3=>=h~crqBH41)|J=fZ3+sgS_YK@2Z({I&kgr&zHiO{HYL(On_!13L"
    "`=TCb0Z*hA&6t5diC%$t7_dv$7cV_3qHfsDd>Mej?*b%OpaPnz2>P5_^PJ5S8=9NHjq4zrb42UJNBvGN-1-*ZMdsT>IrF+=^ZL?#"
    "`?HBkQO*Ruu$UkL$GtZe7?FppX9D;=x{~T@Rhc{*JfLQEb(>#-Vx{WF<;4lWc-l;*l0z<&sIWKDZgZFy2`5-~MQs^sz>r};&)vj3"
    "#VU>*!cf6qkth28eyozT!8jHfLtw`54Isa%<Y&I)nQy)TD+1nYXnPaxxMHk~AOdK-c<X4}>7dB!W*L@8jWoNO-BnxxgzVWTJ=(Y#"
    "w^XwYM5rSX4Zk_n<HE<-3$qsk9a_uQNB`~5nuUVKm<fy5#%Y#ca0^G#STym&JLo6>Mf2TX<VoD(*YZ`KP-GwlWmWshFK%2rA}7I0"
    "T2P!)v4pqpzP?dZmEZZ6*AY~XAiQIMXgNw)&E-Lwj~cWROEs)L`&KqWYKpOUG9?n6#TZ7Jr^4OF({OG_3XX;sc0WC5;8Cb%aO%U>"
    "d{Y~K17UL8+${HKA~LKEzu1vrGE#PPHx_2*?y81wnyqJQa~WIK%d}R1vN4VKZ$pI?SBBSr;zzRiSTm4b4#GhQZ+2hISyo?7<_Y5{"
    "tFR5G>MMd@5JR{&u6zd?Rp9}FfVDh5T)^+Mv6AX8zQL7ej(FBOt#^&vmz!QRP(b0d#FPEC441~S(s+{`p0PvxuG4w@Rbf{pTM?{k"
    "0a*k5$vS}YQ+yN}RcORF!zd6j>}yFOp0{Cz;!wg`JqaKZexKGQU(-LsPl92w+A|!N)Xk2?Fk*nW#1`oW696-`t{W|&b?~gPAErs7"
    "vK~$K!XZ1pk~4@+dOBYdnFETWG~)}`&7j#IjG}Gdviyr{GG|aA_&w3;y`(7xECtZ@tN}*+xqh0_pf;=|43%Nq^TqsylfX~mSNwt{"
    "wf#}@PaD?77#~81JBoyuxbwWU05ISiSP^h`Il<%@1SNNi^UqT^CYwRn1n{)wobf{l!0tr2M^!!*E^it@KEPT6lkVF~X&D69d=hBz"
    "-2ynurg}`ij*l$^?+C~Qu(v~S&5=>5yU0ZoCu6wd*X>}J#Je1)ls<)Bfm)s1hI)%R_Oms6P;h`FRC{EUNZQhCU__{om$3KnGWlzh"
    "Qiga~t=G5<%>f&G4F}PDYQCPVTh{^W62dtlGBQoFF6AewH1MZT5F>j#AhNGKJrIvwF%$u)43!G#dI24gO_W+_P)Zzd#AryN@i+=a"
    "uO(eqH=j14H5}}?YED}I(-j+|$aYO;s}kR-|Mt|fvR*?>#$fI1N{k0xc3xaD<76hkzP*|K8;{Zui}v%kn0^Q$Qn(lv($_Xn4~w<w"
    "Z<`r7t}Ou1({p%=s0dOR+R#u__RY*deZgxdJemA)Wmr*0^R^6GIg`YOz9jk7^ahrJ#WW|0nKar^YO)RSI736x@OGP{{W<#jIBjlt"
    "+uGRDZztJ@T?r5<ZZ~!ciq3jZ7eVzy9#M@#+{>1T7M7ipm#%tBNl494*F*?Kx>=|m!3T*V0pvtjF1lsSK_%+oNf~RvW<zrnLsSq#"
    "oW+#OA9nnAniO0w<%f0|z8Z3f`YfwOR1<-T<xn~G)>y*nI3cQ>PP=cSZ>}3j`*^7L;o?Mu0mplbFsLl;HkhlhWQ^>`wSm|D;INJ1"
    "YgwS}S;&I5tJ6qN&vAf6HU^qIv9l#tUFd9m)CJvd#z#xq12MuW!uD`qm%EkFsn#U@Kp4y5f@3M;H2zH@c<AAsb0NDoylUsICt>L="
    "M-Mj<&@5Lg$^;R*Lb<<OX1`R84gYs9n(5niW!{&57RwQ>8=0-@69(uMRSs2@38Wb5^pd<e8)IFf^L=-EjU~z=Bmu4b@OI<`zD2Q<"
    "kAv@P{F4)|Z}ShT(j#t;$H$r+bT27NzUt9Q_w^>ilnIc<VEdt3&k@A=<6@TGkZ7SA#^2yB-&qWaBvJq^Flr2j<B+`E02b?VbPz|Z"
    "wn#R8sttXbhD}caompF81oyR^q#HG#3vQp{8Gce<E^#w^RHFGe`A15ZjBjL2zJ&<0sk@h&F@Tb*W2$@FB%WJ2b8EgCm#IoI;nhRJ"
    "s=6*-N3xJOe)fO_%WUi0%#@x2Oy1n$WrgzHHgH)GE&hl>tqKb;*_`SKCk6%JdBg#$P8CJD>tATqnew6Tw%Hi-SBs7db=4XcW*J5i"
    "rKhhH#0-bmSlInZ>3`V9u*$(@n7r~hfCfz75&QBaVFylvBjnY0%?T7P(fv`2_K!Y|l_XE}(ZPw-hA*O$3aV~8oJ3i&fviwo4lfbo"
    "?4r)AB+o(duvngJsL2Fmac3Wem0axv6#2dxHk-taw@5lXn6(y%t;rE#bpl4}PObc$sW{Jn4vf^iGDs+Jo6CN^;_)~(RO7vp?=5;Z"
    ">!;hx<q~h5Jues@Zj$8CF(l$ZUe!z{WZI9fq{3yJM<x_FA`?a9nZMNI*S(dQi`x<26ESQ;t+IHH*?EiSgH`=s3ht>ZycV{>7`N6X"
    ";)%ttqzg)PoNU?NK&SFI=AgslJ@ybaw420k8kTCp9cFKH>9_Sasb7*jM3W<fRP?Tos2$;MrpW4zH{KqG6m)UBNGj9l5)1(kA`gqr"
    ")$DerJdJhV@g-fynf_5PPB<EuZCE}G@yey{UWOI(u4A8i*d}dpuP-$YyNCgIG?2F#s39O~FoAjsao+O530ae~bb0HIWl}mPAsk2>"
    "*Ekc!R-h4$!%jkc;!iKH0p0H<1tzNSjb4;_-^5VhYKZR;0QCNh{h(VrM_RMSrH66D-C5qg>U=x%Jq#E9<y$3b?{6@8`lZj{{}?t`"
    "Jp}G7ufj6orG_CCbBK+*Ej1<9AjiL{K`OM5D>~JqQa_!I8S3MpG<eZd&?*4jix<#~ASl&hRhm7~o<JnA9>Z2LWGlM<!eb6cSt+G&"
    "vedPv@Ls+~Gd8n~p}@K;U&}`5&zZ3xDh9(M7`+WIzl<tr)IC<W#e+#5wtbBz*2i!v{+$C0u`y`5dn#cRd@L*Y6Fn0J#WCGkT^d$J"
    "4Z0JnZEKP;fw666x8zH;pBwU<4-$=VUyC&y-253O98fo&Xz^@bl+-QD@m?sk2mmx<M|Mgm9G33poJaze-`CpVYC*^prIvF|4g3q)"
    "CXA^j+Eto|1KXTghqJ9pe!9)tRnqr+B7=UYUf|gb<HEY$mUL4cR#4)-M2)Avt5aYpoyH<k=o?T=qz0tI3P**sZKWLZ)@j_OmV4bm"
    "1Uj)@Y@y~8<}gYBMx}Hq-)8>$0uoQ;79Haqp%6R<(;{Inc0eF*@~;W+ctWJ6nZqM?B}(MvEs%hUKOsK!uwDfA2;tJUohS}h+NKw?"
    "jR@F$AU}pRe7SR8V!-wqp5hH$gdGLkMCZG)cYcn`nUD>!@~c^hQAqf0#r-o*NJQ7^w4G_JF$!LLx>{wk*%&)*r=qfMuu8qvbTK8z"
    "`DH{L8eAp>XJoR)CdaC6;w^Kal1<@sb{A3?eaTJG`7)%8lhTA%=stH&H_m&lU{F#poBg-pHmf7Di_$C7TO-z7`eT%T#zNN^$mrpw"
    "8^c}RccYg(S*apfBfSFzOS%7>zEu9)?e8>aSSbqeL+GXIl~^D2IKc31J}Zv*^q`-;UPy|<Q7I4{mW5e+J{A+;XUab;<UNn@xT;#F"
    "a(hSGMqE*6Xiw3fXT*R=fl-2&&SrnqOh#;|ik7Oqo<LQVwdRkh(vxr3W(svTXCrcNnhEz}XCdL%I8F)pLs`Q5iB`n}&9J5*%}cD*"
    "MiU6bf`32?!Q9B3j;)gxjP{_YH~J+DjZD2=O5q$N1`3eihpRc{6%K#kaNo@I)@xpgTjG3X;hg_|bFYa_>dS4ZAbg@-J$%#nTcFI6"
    "_zO@lBTZ@ThU>RbuZB7!woJ^y*G&uQS+_ME@Gk|x_2lHFhLfL{kNH}nl)yPdZ~6K=<PZhv81T*pB(^5LnmJm-#Y@X=w;_Xu3`j2r"
    "m-d&#{8aHIAY;O=&4VJe*mw(vihh{xjMvJ94_W?Tn$`R~S-Y&qL>-DCp0we3<-bo%fi@JkwDQHU7UEL6GD42%VgY`|!-~qWSf*^A"
    "_`JT;&5I+iG+dwWZhe{xKXa-QPDOIyuh83Ns`)jFi;Q&x?d2w2p6%=l+YsHC?53i`OQp$=whmzHv_AapwUNcMCLVtK*Y-%*mJ#(h"
    "h~;ft{jcF${}}Je_Czeii5yVDnMbo*TrJxMQ%Gq4IUsdQ{>hKSI!;Tw>2H9y`UFv13A^PULr$bp<rc(7nej`PWl%BfWmJcWd$9(K"
    "`O!?%^3(c$*|nNZ>qlcB^-m1r;l_?~y*QGr5uEonKE}L1$8H4*hfpex9N-1CNWtVn*Q12$h;vSqNP<<vuUU|QR)+|y@fuEw-2tJ?"
    "L8Y2V17-a2-HI-|sEmiP%VyBh-WcDYdmOeC8J?T{pA+f7s1rspY9eWq2ubSi5V)t2TmX?NTRy}14ej4^7ljY6h2uc-vccl+qWMI0"
    "%Gu^y*f~(GVg^JXVA)e)T<Arnn5W66ajmYUQ)}pRqml@>lC`(SW@53cre@=rP)qTUtN<2yA<+sDB%1F*2+Uj8x+$9EhPjRa;Y*}b"
    "hZ9eg&|VV+0M_i?awc*wwa4bG{KP6VT@-GphO<nas}PIx@Lp`7VB2hEheo72rGjyfiSYO~SpQ}g33}Vq1KeKs3P$8XQaKnX{CsZK"
    "l|kfy9u14qNZO^tMUGQj@!6gi07~4}81t4h!i8kYMO3wsZZyR8fh>(~LkM%JxF4jXF4j&V?>lDm>kWfa@kSCM+W`*FE@hsMvzN6@"
    "&{;w&0jY^nIditXZ__`&5or{9x5(ra*z6XU8*}mWQv2oOt0HCE=xU5siG`yd0oIQ=(($KJDK1B<|I9ZEvYiDI#9Tsm9R(){=@z4!"
    "c%J|@&+8xB@{Sxv`O#?C3Ow~D*68BPK@0o!w{wZ&@9huK3i!vI{EDxQN9DY_n<nXEK{SQ8yBL`Im-CuC9gEN0Su7ery=D}G5M~M!"
    "Cmc0=kYPgzf<MaojBcafBp~dyZY-L1tACG7x&DR>OmxDwYAe8AIQnid5I%h+dxt%b5(S&LVZHV(XZt6nrpa0+Qb8SReS|*Qyy&^Y"
    "70}kEu*e!N^DnEXeW}0aYU1XIV{hSLQ{-v_rE_t5t@&Ndzy!T^Nhy+zdW36sIDIe0Lh1n=GURQ==z&}@jFO}&FR=xSNHI@+P2IbV"
    "O1m!p7EC>xqQWAhsN0IU6@S3RjY~m-r?~EOjLhRt)GBD~jI`0>j*p35%wb#iwfWz=yDl=IusTsmVW#9vZVPvgoT!(#u~;H{>LKLo"
    "L&Amn0!k<eGVYI{4fQ}G0d^wK+eVDcnd74&OXJ5W-`Dj#w@(+-77fLFJe^?co^Sd)A=F#McT;#0n^b_ksh3lHKfXvytY7tW*n0of"
    "-HV4=YkFRk*|;Lf)LVew8*7|ccQf4pu{TF;#&-&}!i&^N`qm_`zDhf5J;Xt0)d|k^C=})r-9SL@h!MvZ!RWUh`_6H+K0Hz^X!fCh"
    "-9`RJE&5&qw*x24pEmPGi3_R))Q$LVn=%Q(@RFrqMs|ErL8kM~kpM8E2qZt;ZV|{NCZf$Xj2|iVv1of!hkwLS1gD=~)Yn@u9jX_j"
    "=85TR8TMXBPf`R9b!iRFX;n6cxMpkrs!>zO=oXD?G!FhEkQ59B<P6J}1eu-<MjWdnO$?xYJd(YP9mgJp_|B@V`DJ0&nGleLYiljK"
    "zwr?u3EX<(`=!*=o%G~lGuvkHqcb7vvL+kd-pp&-iLl|Ia`*NI7RHJ<$K&snTcR_lC0?-dzAY1}Ds8>KU%aLFU+=F%we99VuK;ZS"
    "D7y;~5Zzd}<*r57*z}sSl(ppEh;x1?jqO?$ZPw(Be>k0(G+^{GhVJxL`fEmBvHGbPD)_nn$<J73-o-Mr-H5^v5k-UhoCidDk43H@"
    "4+@-p`Lf7phr2zX(z+>Cnc1w^Z4VCT@+z0QzO*D5L8Y()TWH!L0t3+$Ny2B6(m|M&q!sXxdi3yUBpjl4s7gMHdmRFTKmUFuAFi~K"
    "7wB{_o{hm5G@Fz{f(C>s5X`n<qVQ^SFx~o^cjw~UWC|v!H=aN@BuE;*TV_Od7^XWWHds>Ek;`XaaNq6l>W^jL&b{>h??d5FxK&bj"
    "!N_%sSn4+PK=!|>ZEQm_w*~%}kQ>{oPkO=oGI#3Mv0cWgevD_L`=7I?+=%^*fFd2xhL)G*n~8Vd%qT?EZ)96JVa>#0_BF~5GT-?%"
    "YucvckQKnIdc~SiB_K4fC{k*a%TpYOCreEuZc>8mo$qyylUhH@<|CZ&6ZJ){Xhp*<oR+HSv8A9Am1?#v0X~k?s?5C;^kC<R>&uCa"
    "4zY0Qt<rHDYG!}o1s^f^3lMa!hCEZaoIb+pjMpNshYxK!7XB!@5a(TKBaO%V6~&pFcPPd`oQ+ap6qwIgCPPE=<In#JU$zS`79F>e"
    "RVqC3-hMRa=!lap6eDzTl)|H?b)<xL1i!$F(3+|umoQ0BsKMb@s6CfBP^T>2&mvSp(R^--JLwhE$<l3NYf)Bi3FD7TApE>P|MI5Z"
    "XTmnHp1ud_r|_aKm;eKGIP5gJ!=nI!wz8`B8X)ydU}Iwq#oyXZOjvW$9CN^4aQG6$pqh7$e1^+<79AnyNE@>coXO6^-29A2x<>kD"
    "RsOCRH#f;2+VsFRpu~*Y7Ops|nMHz<^ujQ4tgH_7#byLboHEG;#Y6PAPDF=<Zq+Y?H)zv(j{ill&@>p#CKYu;&4o_$_Shxuml?~Y"
    "4;SZ8^GPFDnVt=%3eX>~Fg~qh{o*3+=LBJtZ2TnB<b&Hgs&1W(C;6PY%g{_fppb*@vFEcB9*DqZ1jpNsA1zxptxrusQ+4m~I3{7S"
    "$tA(@R0=c#Adl;Yv8c!f*Pr0uucCXgN6~e{WMzi!0!_siYvVj31;PWp<9%U+JbH)>2nBC%HHN(p#;8r8H#DK9E};TS(}65s!c`h="
    "TXAu^4cj{TLU{=byJp8IJ<f5W)69gs4eB;qv`{V%2OFTQSDSXnHZ6T;kkq4k3)DoZA#76R2E|(Vn-<QINNjSmEqd4tP|h(b-Jcri"
    "M~`TXNJeY;5M|m4Yl{{pEQlHhZyBs1v!`UyW%43-B!H%+xJxIb;kfz>Np-reNO02Ev{}X>NieAcOzB!sSUt4U;3l&9BKKTfHv#>q"
    "e<T}-1d;IlBwdAtg4EbZ=r&U-akPndRlFCg1B&iRu`V}bN}OHz%J3sU`XfG3GyqzS+sA>ruqZL{o!*KQVg+=G5PAb_a-Db9Mhrm<"
    "Pf6IZyGPy0#WzEEWgH?h?|7Thw`>`~yVM))3LVf(5k+yh<W^;4%Q@V2*t685@fM^5ae*C*ZMXM`NeBWm_`dnv&qkW&Cy9UngaB;|"
    "G1)CZ>wyx-jJFIA%E((vA|yXDdQfdcaTf%2krU_*mYx_=Il;Y3PS!1MCFE{PO>JA9x@~sTS;^uyu%Sdl8%R-*ENMJ1LLw*ORNSiW"
    "D^x89oIMhB&Cv3x_X5Xs$?L%Vkr<l%>JZRa)0O@JpsjIOe>s$dB-?nQMrVM;YyleEApTM#!Nm%|1&sIOOIib#z4<upP>T_`hgb$w"
    "nL1K}3Au-<xJu8^hB{K=aYAdPI$X4v>9+nb`m#`dbo6fJVK^y&lWSzetnnlJtlQ#98sBV|6RFJ$_UjbpIyfkMRkL>WW%PlEs)7uT"
    "u=zpW!|sz7gSjy-2#hqKQNqKUW!L=dc~KD1l*{5X26LK7^pip^eouH<(qW<i$xD+g@vy|NcC)Cf^qtv=s!T{BQ7*~43j+zv_+%t1"
    "%PoNp4IN{u@HKTof;sDmoRKdGrmcvpwK?@hmI@tj8K93y8hb`q3qnu)tSNlpyN{A6;p>UB-otL!YzW&wnmMwF>F2U*i`T((O^lDL"
    "LFjf;9i!sm{M6(*deZpLWc^MuoHvy2-W&~t#|*2NkzUgqyU&z+72WvIDXc{(p>PgU7Oaor(77>*($Nz>r_MmfSd{&Ps)X9q38V4Y"
    "M~}FIa4i%${Z)n}RoElAZ`))us7zZ2LG}8Ot72l9Ta9+Z45Y|eN>)+UVcsoLhEV`3i*7xjia?qjx7e9P2x3u)Yex5m$C5SD%9OH7"
    "KmlyozSp38h|?g5!`o%0GpsM~A_M1C6~Z4xzR?J8gsKnULX!*D0`RPKwg?l_NRHZnQY>*oa>YpSrhA?ROWOCCPZe@W<Gy+`210b6"
    "PV92*R-0<bj;NN_bSynt`ozpwklq|!F{uk!SUu@XTY>3RObqZ4%GiW_h=dKs!t=0K41BC<<%qD8wB4hxIpf5AD+wAv@E#>|p#l&l"
    "hSynQ7$*9ET5}2klPn^@6Tt5rL`;+AL0C8?q@C@JhX8pTxFGkp8`(WB>XC>$I{-bw<b{zCU3=*gU>ZqiF&i;>1=9gi7nexL`oPW`"
    "3)Q2;5j7(@!n4RYu9Cx>B3Cv*zRjtROv%QA6H(!nMP|g1P=ZYaQ@jbsNNC}NY&e|5VRq3?d{G@QtyX@YSiJ`B<2~7&dmxPHB!%$&"
    "5*FwrJD?|;IFPD^L+Q`IU+}*vOOug<sEC*DM`V7)hsva$VKQIqNc_6!A<)%SO+5gq0tCz1AZg*KNekx53}0&#MI{gxYQ;19p_Is&"
    "Fkr=?8r0NRXQS_x1%#v&md;Mt%UozGg+HQ=5j?~K#nHH&d||~EW!4UjhB`@gIZ168%S@>P2wLe-R%uaB3@X9(^=rt;GE>jIik}z2"
    "3n3X>t+R2@f70cZ^G5=(2&Yw=f5is>m+ZwKZGf_frOf@QUufQB=_t`XT{Stg%NJ~4k2WLA!>{f;GH}UC_o;_^s|-O$nm=>u3o9tN"
    "k7!>M52h&NH8CWQdI|)f42<4vub}i~kIDVJiY8#|nvpAto6s-F88Wtk-pEroGocJtDyd*RCmO5qp*GVlu7CV|g8HUdfx~6WSr1C<"
    "5Qx#<#}<D=zn|OU)3g@BvuR$fp+XRhJ<u@g=Ak)}_m=+ow{8v5@eslpy@y5yg@*=@tCHT!ws6>hda+$hKxSEPMeh=n_quCuz%rR%"
    "Nj`v=Q`or~-bOj{)9JZP(U#~*_c|xrx3WlW6#6S*c80yX(QBnX_Cw^UdHGYh2rFc%f_piv$Wg<BM`JIk_i1OPuJ@MeTfs1A1Fj|E"
    ";imrTT+EY0YD@u_u#x264awqpFeWSK&n%V37%^b6^g8-NG_qP(dHzCP8?*UW-TLk#k`C7*ZzIu}@nGrC7XCKevb0Q@sn;AtTXcmy"
    "u9_nj3<6Da!o#X3SG%MN29P9W^DN=QxHWu+9ls3u3fZ%`?BSLwqv^4xAhMNp&a#d<57f3CA8LCoY3zRsXGc|67!l{f*Uu~xlbep5"
    "JUq#hhuNoHmqbkMZ}G}%Xj172J=5KYW(IWUh?)^V?<bCmvOrU@uecAdEqOP)rKT9eW!{Gk$G_?^;e=l}J}nr><&5y2)trk*v7&Ny"
    "3v$T4XsDB9O-$Iv1Icq^74nH(>E-j`YU7Y_@=9$<zF<S<^TOQATD@P<cm_>Iz-<asn2}DW+Bk&X?!373uLM0eCFf!ouhV$Ga{zI9"
    "(I3TTx4;7-3G#Quc6zHAI3I=DzH~I@r8^yC)Er^Hl>se60H9UFS`I+7NprLDZOt}Lq238jXgr!bhYHa^48dD}=NK?b7rb|&T}KTh"
    "Bzx8jXL9^DEUQf2&iTv0TpVinDbsJ#8dR;F6ycq$eQiEkTAiqfwxZ-5S*Rqb26n(<k?G*kR~|U`7S4hY0$@T5-2WB@@x7XL*q!HT"
    "AZ|C7F9{O_eTYAd6B1k?nciqEKHo4nELepsst%nvpiDk}M5FW6W5qIjPOZiH9SV)%r`3&a+!UKMY=(4J7qzHiaN5<e21knEMg1kr"
    "P+hEn+(nK0t5bmBVF#S59<T?Q6jTV&S)lAlO6GVU;^Pp*Cp0L5ptYaIWhA6A3xva9sqDKTif)~2&1G~x*qtdh5xxm06kK;FW>ezD"
    "9kzI19KP7Xn}SS41>r`m;)NGpqHgAfA#rcaOSXosK&1Lf#NT%=i4%9xX)(mcT7tXuGhrd1t6eLauQvh}59s^@dxAW=a8n))R)901"
    "McB6ZI>jWaiEurE)@c~4+QgeI3zL-A9kfa5<OJ#D2$|cghlRX)CWEl@O=Q@mg~Ef}&hLR-eYu2yaT*pkWCnEFWG<FsMTSdbPORAB"
    "WE;!ksMdU9055cxF-{5o^^w4QE-*TNHM$mcu0?>IwxI%HoSnPd)=kR~<{z655hsV@nsxg4r`<Oo++(-%OHIH<CsB~&;#Z+#H_{1r"
    "%d1NV&o91iN(cPWFesqva_Tpg1XX`-SOcs?bSF5UeuLmKiZ(;j*PomYuce8tgXxpj33N^Z8&bJF6ZDZmVT_OI5yAphTh!%hx+&C-"
    "W}bJ84T5^@>=^BJ_^6a>!?{;=Qc60z5*8jK-#%VvD4Tv-_MOl}0!BK6=3_Ayz;O^+QJi>fL05B)pxccD#sFoo;{8b$Yl2ggSdgp;"
    "o<1UY6GBWk#)HeK#YF?f9b8`DJ$aifhN5etjSxp`nsXAeKfZ8WEjZ+v+PO{^Iuw1PX5T1-<FYu3X&=5E6kFy-78-XO_^!=MS#cT`"
    "Au=%&CmzRf_>{v!KH|Ng(n(ySVDwAzfoOT02fkPDD<#I7b{(S3BjanR!!0WM8k2HA7+>A&=@)pk%FC$L4ox^X(`OQA3hhHrTigh-"
    ";tvjVug|0;PhIk-mo66!L`-kMY^hQK@Ia>aZYebDdAvn$noWYzEt7(7w-rcXe0DpvkEUFGG4ERSPQ1nkDe05)VTcZ@c{7Z4GY;q{"
    "Eg#DIC+6psnUO3WKf^d4iArgXYU%ZiZB=%Ig|<^T7tTlPKHwl_*r&SX17$6guqc%i*%$(MsC(I*(0VwD#R*UmmWcX6&BBQ$&Ap44"
    "3z~wiWLKEOh@@zX2wS(5W8i1P!w|0%4`DV&y&YJTFUc}Ry?D~f!gYj2a})SH_3nfQ(m44S`4m%!CXpRO8XiY2X?LTFdSUMnK>7;y"
    "yTlfMGnoXQkkKIX^BCB&g`3uqG)zRQ#i8bWLL`8`929faqxXXNgix6}Z-N7OJG<3Kja52GU5((_X~wCRr8D6b9GZxW<CSOI)3jIJ"
    "E{ime#YHF5Qdr`|3AR2|7#<5cyr4!GxE%(sVpyojQlPt1BORx*hh<%jSsCPK><)KJi|oe)&pk5nXQ|V|Z9p^1^0hYoK-yduP<$Rl"
    "PMtSbkF57Vbw+rJ!=cvE1Z4XUnHXQGKe;z9+&d!i{-9yB!eJLf5yc@mC@&tqXW?4rbh4utB5)CW4|_E?%oDNWrB5d!@>_9j;e!{H"
    "T`CydjnkE;8R31^j&dA){gWs2ScR){3M=u1cBM_-que~{dubx};~Bnf_bhh1KmT^CLo&Pj^Dp#|WP@4rq1>ipQzJS4F#uOaTFumk"
    "3l^r4VS)E>h5UDZ9=kvPFaGhr8kk4^M|c6rK#QWpiW)U57}sK`!Xm9zEn}5Umo(BBR@&f6gRrr)9LWNAyc0Ck?ygjfl1A$kcGg11"
    "4q7@8d12>Na4BTFtfQy{9E~F|^spBQyQ0#bJ#kKC$!T=ShmTC&@d|#&o@@okKG^+WHdz%*#z+yYU(4#Knqm_ggt*q73%%XtW#BMJ"
    "bDDQJbud0UX|R0J%cCMk!(}4M(TJ0m;(^M;2mc2xM&=C_I1<q89r|{La-I7uR+PeODtp}UR)_aA&}4=heP6G=HgO^!utPYMWqbml"
    "Enf^Rk;bJvtQ`Dq9fd-!vo{&fHgWt8K}D}_4}t31+BHv}l@0{<1&yuUh5S9vP@u7Ln3)lW#X=Lau=qx0#cE($4V=vhLORs;Rt*h3"
    "p6*4IC#0GBxvG~+d<~d%>vl_Thd6(pwg%ETIj8M;!CtD60@!e@!J^S9!shzD*e}Og<xYwcxu$5ufLZO(ht(Xu_AffU>U<+B8z%)m"
    "uoChPZdH(VpJo@2x@8RypjNZ`HPqw~*uhe(r|5u?+l4{MX&NO!Sp@yPVD#xRXoeM(%ba0+`Vh?@H8V7N^fo1ez$sPeWA2ns&ytrU"
    "nat+*V{{h+Q;+wUz7rerT3GLt0h5Q7sX|i=r&YO+{EXRxo(CmJkn7f_ZIi{ZxYy}KLqylX)2G_WCMXwS#PjA0cOK1Zoa}?B5eR>I"
    "M0_4k5G@~``O%t@vYiJ_V9c}dWL6sZE7<)NhS%X|1%LZ!%Cp%s9@?*=+E_x!2Vr%a&`ZUL-z4fO+i)>9uE=*c<~zRvE8<qfBf|je"
    ")Qz`#KRpOvLY?E3{xI5kiskZAl+n)SGVw@7u!0gwPf1O!0+>tI52WI>A8y(H9><bv9@6$n46I(Kqkft!qfwU%SA5Ol++4^;N7N1M"
    "P0AazV5s`(A{Y2fAKyc33~`iKrm|!ojb1g~36<5TObP3;+R6Ht`4_E3xJy?1(?}Y@a8==9$~6{k&-}WiktP&=Ex2<f&3~$5W0&9*"
    "+*A|@w}AEHA$5IpNupH;?(y(jLh{5mqT@hH4@blUulrvtxG<e!<P#Q7sb_fPWtY#Kk%cuc=k7Sv0o|al<N9p5qN8a&E}aWKj>dUe"
    "InZci_wdls(%dEpG&7U_sFGDeLX#b71zqGp_b54{4mKx?eU{Oqpt=iLQ#eXBAwoNI^3+j8!Dvrs7e{`fZ*BqaC4Qc=m(FfzN+kI*"
    "QpKTv><Zc$)6Hslk)Y8MreQslrnV5f(1{|fEl*S<gHjSg0qrCR&#PrYqbkT^!cJiZl1@i&YmLwGS}!h`d|34|XCkY{7lg<iGTNRr"
    "40hvSp-pKqCkd8O?1e%?s0QY%j90IYBhSB%o5wJM58lM-lM!Rih#Rlf`e+b=)G{LYK(D)uZCMn*5}l`biRH8YDAaZs3vqKM7SvH("
    "X7?aGc8SRFdnEV4rH0=QTMI9BD}Fw4J)1hgDAJP&)UgL^h*@A}RVTU<uq`~#(UJfDEW-&H4cJ<C(Iuv(q9`ooDUL!7v722`5J6$1"
    "N*l(Z!KH}`2&M~be%ip$6D66I_@q=8AwObKoF<#m*Ejx5sUKLk$Vc-hE+j9m=`76t5e_Z5@j0pi(1RSL0>*q@vbd(Iw4PxwA)TXF"
    "QxTVyV;C~3nvY5lv|vzENwQI`rd5!6)o_;HdP)z=WZb^(JFZu-;`?>HPk=XEvG^%_k576kqN~iljY^w>3xE~I@C_0Yi|uv6%>7D5"
    "*>_jrI5pIPg$U*PGSbw4k|(3p38cFCwV4txhvpFtfvj)i?dc`l+Gi>#cF_o{Hl4|YnVnHRklLCq5F${IHCU>-CmR`OJVXa!%Un5`"
    "X*b2VSivg!%kPCol|h6HfAWNf+>Hn1&3aR#IR@Zb%BdOI<7Bx|wV~s@0+0lPFHOy=IKKDr_LBG4aHTTiYK@1mL8X<cWb-E&7(o<+"
    "VpO|D(QXYv?CsX`ET^o*yVJ=<N381=Ycg*+d!V=+j~KErh3l098oc+r8-x|ZBtOmJ3PS;9Q!Q6*oc-8dy;TvJUnqz>;y?+>A66%j"
    "m>SMxLw)VObKrWJi>Is7M<D~6nTD0lF%Zb_?4MtyhR4})plu5;mQgQYReYXn8Q{VDq3Br;9O(+&;uh|$n1OeD^>w%<R965NX5=Ap"
    "^3zkfMS;za)QBXe{lzu%AfF5Uwp{JFoiSLr$}UjJH7wtEl*s0T_1D8Kt3TPx`*UBZ+=aWHpW>w8l)^j4F*#*C=~K<MJ_N`xtxdyi"
    "Eg5Rax6F91aviUo+VhRnf-G}6hR3b6F^=sim<kDFH+)eVR45dCN!)sijnQ*3<0$U$AHVA(?6Yv>Pbe{X`7DM#<v1tGJ{qEnOFs;V"
    "6Jf8GeYks{DE=$-;pE7*O2SBGt<DWsV9p$U>4)-b=F$Bnd<1t?{H}`e!f$hfveE%YCDEoNyxb6GVKOLucsy!uRS{xCP*0ex;dUB|"
    "+5q;$&ae}?rlLDJ6r;GTUaRWsHw3EZ@Q$C@3{MH!hoQHD*B!ZPgl!<gE2}~&?#%E%Vf-p0qxoU8){a-=hPtq#5?=~Vni6%Y=N!k7"
    "!ZlC(K5A{b$ZI77kj3=K&++8U3RT6if(yS}s~mN7ye@8GMYEx5QzAXG6|8zZ{108)2&4~4f+h{3G0et$l&MEpo1S-)P!d;(ODW}5"
    "r|8(LOUr2#r;wzrV@0tTPnCPn*hctK)%+nCF2?AD2OVvJ6S|I;OUed#HRFKft`4Wg=y?XDC{VE^n8@flTwXD-&+WpW)gs~%=NbWM"
    "8IVU6J<CA2sq;qY4a-bYs<CFXLEd0B4hAzGXA4U$()Gq>JK-@3-aag2vns1UU+pCZ*s+}=L*+f(>EWAx0g^`aOJan1w#pTJV=1&a"
    "7oiwp1G{EU1z`pT2e1bxq?I>CxorL7(X!BRt+_u?(o?*q<**;CN5NQyMWsn;?RUIiUKRuoiua0$kQG<RzHw+>e1R?S0iAzq0}YxH"
    "_UbjlGJ#plrh!|_bxV?&a_vR2wFL~JhcR`5B73;zA@D<ioK0Em?JLvbjz0y8x{3a)ydTjAPu^sO`-NkD7))}9ETtORDzhSee(THF"
    "_zD@tg_FBj8MwkHY>UyEpC9`|Ji&9K0SI$K%`K}h9ZtyT(Z*;W%RyRD3$vlBsSICebutWHUg`Qtuf6Wtn+At|jHW=;WSSKUd#1@$"
    "s9x|8i3p>{W*s>~YN;tRd+ZaVSj32!u<@KT!H&$e<&dNLzEL%3(ar1kPX2{Kg@)!##w*hpY|S~kyOk<CaFI@Ov`2hgA_YwGz|J^t"
    "t!gdeUTv1<HjmM3Ue)ncW2*J213F%0EM?9#l<lG&AV-o@Rp@n4715~e=+QunyPo=sI4=SGSH=1TeyZl)W4YCvvvc^hxciV-T2&G~"
    "RXn}9I9u<rWar%ZaK-)j^Z%4|YfC+ftH*8UoD!<lK@Eku;%|D}+xBz%$@cRMKR0RusDe>~P5sI=Y!teK__=+vQaf;YU2v+&VBl;6"
    "LrK04;Ky*F+?ZBH=Vd(VPt>fnQm9VHfgvIj#ogv$0L#WlA&((WXGm1C9b=%MS1mQ4Dk^Opb+93r8{y6?iJ{h@1lD~=H*d^~BhNs8"
    "J&xMx+o6rS*G2M6K9cMQQT$s=6J>=Q_I4YoU5w-{Fc8k*+|#a1xgihxOJ8i9SHykGDvZNsQ`jm8Pb)B3%8ST#fnU<;gc6L#b>R9#"
    "3CGF6kE*Uv*%ET(2U&77KgZDFMIe3_tbm1ZFJwecQ!!8E-WZd$(<XfmD(D5&VYwR(<c&wFRA{6r4DPFlOq|6KrqT@V*G@A(BO*ij"
    "WTH!J!_e|*3y<vxGK@1`)CDo(+tlqMMC1*FW9)<8U1wGVq?#TKKBfi>ln7{b$Gs6YS>02+3Dq3O{WPHyE_Y1{E{IxaVCYpJuUsMo"
    "h!R>%5#j0{b|(UAG*k~Hlp-}ddq=kxcScbH|H$x<{LD0OZ|#XaH3MuA;&8<fzRp*#5+sy|*{w#X4E}Og^`2+R6D}8A!g;GHeDrg9"
    "mr0<9Jr)N>jRInrE7I$E4xjC{;8NB%g@~khvL90)C3X}jdEizAM7mi_LL;|I`FyckEd986btk=mys{1=6L%Uh9{^B}paUqAVN%Pg"
    "^M1h}`l_eJ3I6D5GY?K0378O}!HPdYEKJsXh(R5brhCtrffP=6KI=E&?IwJ?OuU=Yp0m0uCIHRamd2SSJ03UGt{ZYtcw_sPO{11D"
    "Eh=Adt@Z;n%s=Y_*#S<sXGp|~GuhjBj$*-q+M|1%{B?qKo#*12FgreZK6=jRb0D{-Oh3G|R)YP!#qWia(M=1}p2MTQ=zQj5<<xGD"
    "h0)9Jh8`&gNfwz~A349mS%i=PG~r7jorDuw$auqVYFH${Ac*w5YEZx(k>~Mh@1ItY<rIYSJtX7#?S?C#-{c%enZh<ix&2)Oy{v=k"
    "HPj<)lEKo7-9;jOQG~d%?3_84VZcY_8k0`Lk_z+))#MZ%Uz)r(fU5yy!@yqh6CVX>et0HP(2S%Tw)NqyptREJhqER`V`&<6qp61A"
    "yT7s+h0+P-nvi=OsKeZc_;f=}Mt8tBR41xK^(&$>u60T7JgXXik+H+_YzQB`aJ)S`V1R1qL&ikI1H&{2414WoUcQ~c?%@Yrx$y5="
    "2ieVa;ry^hfu~4tkMm=)olM&ddXl#kVLLo!+91_OEiD~9`K&P@9835vEuC^D<~asvC`AMNm;L#Va@~i9WVoU>4M~Z%+sI0pgcdwF"
    "q3B#>(a>)^K>^C2oG{c156_FQ2*nrj15^y>o5KP0RCy@j`_zBW_?df7*|7|L)WLb=afJe!=NlcL$r~5plSLsNT<`93!GjH}@Y>(b"
    "yMr{kQRiE8b9JbHT=X;W&nFjfSnG}&*m!c++MBX);7$%t<<I|h)`mk2_vb%kRlp<TAijj_Y@Vd3EvOiwqB?W^VnF0w<jK}hX!K!0"
    "==l#~<?<)Bn~1<_8W13|9g#hEC1Q}V4ngm&LdX>&hxaj3fPO|>VWuy`iC>GRcL@7YOT<j}31zGSlIe=Y%*Cs6#8_QM(;cSkl#Pwd"
    "ycm$OhT4}nwZg)VrCu^ST52vOdptU~_ztJ%^Gp0MC#&>wVF3wR2(*vNFJHqdOv(n+V6~LAKeGROi!+YPSH~IG?dXMtT`wcsA^Ir9"
    "E}4|N(GB~n!x>>JJ=)Vhsq*rgzAe%DA2=Bl?S0wm3?D!Rwp9#h<t#zufIP6{s|+824G`fsG0;Yh6rH9M5b;d3srbC^B>17Ogy_76"
    "p%t2UY}<`JoX<ywsVYRl@Qgi^lFw>?Y+xvQK>3YA|7359D>|VhP>zRtG`g$H6~{~kmKQukwL#=6cpE5<`swg<EQfhuWCQ9VoZFiZ"
    "Qt1bK-H>=2)A`cS+n4<IC3;!xL_Y8^JK)&yQB$tCM9Z(H=uns6s7>1|I{~l$1&@paYF2{BStF6>zeY<x+0w`!8zNlZAxSLS<b?sf"
    "d&A&?$i(awZ5(0}jIr2sQnH7A-79-P?ABxCnkRb<&KaTZP++HlR2pJkV8e)r`(-p?NIo7wG|`zz_L&b%wxF_K`uc7|q${{Q$wRnI"
    "Qbln@Gweu)TocRXu@r;FU4CgI<~;6NoZ}a!!t7}vj(x}uz@$c;r(LjAY9i6usl^?-dv9ojf}Rdv`EGgTkjvqSMPSkE2*{cUKU`pO"
    "(6vCSa-r!dElULznwAt`srrX|iN-cBANw4kOh|mrTx%CN(6wRhhQ9;r(FmyB0@EV3_>EbkeB{hC4;f)NY`c2c(#Kv1zZgE^bRork"
    "6x@JPaJQ)p3CpB0DK(o}vtvT`!OQX3xRum7P}i5krD#8!zlJ(5(!tznmO@tTPz1Ch<|*_MtnD6T$szJ#$)-iMLpC(<UWSad=iK1U"
    "vgOqK+AJ&h4DvZz^q`b)tqy81@PdyM=BYNATeK9P&pC?SXIxMzM`(PE)eg+}fBg9$U^1198U0$^=*JgrJ^qIBdi-a@>*!`x4vq~j"
    "Cr!(*AR`rmm_>B|c`^ri6pGli(A8oNmHBX*Fq+46Kli-p5y4EJE{XIP!%37u*^+WXRgP%9>d%GW0El(NWli7H;~9-RHr_!)g8@`V"
    "%0qf78ga~7yEJd_mKcyd_?lBgsVt|R^T(CU=ib|lNW+>3eGk`h+RYpcDl=#%5`Nk3Y=n`O5)9yA#750H_o7T)^sSJUOT^7NMaHu~"
    "RW8*qWcW!Xst{HpOv8a@h!u{?4`g`Y@$j1c2GrMxEzi@2l$&3A-HWKoC_?xkG5mki&#qjg0C@cYLQ}cj<gh)7M(4D`7Qk>`0ea@v"
    "18K*}hLLlOZ@vw$JQedmxPb`7at@{|CPhT5l|9U&(LPmLlI62v6<10>)!Z3Hsxn>+MLci3%TJEgwu>Q22Q_Pw_nsaD2aMt#{`@!0"
    "-`*etat&2wD6@KBg<KAuJi~LF=n{S738sB)RG6&Nolz&<IBpR|O4n<g%V4&$wZi$GsigY8HcDcnRvSRF;@Cs@JV%E)#Ey3K;3>=B"
    "Ubmyi-4gbS!Yn7dIbItFx|jc?dG0%GdF{vTHYD{#mf9+C^(uF#_Q82RBP4$rF`;xM+t%b0D%Z%8DH^kkli3=q)*?x=O$3QtIg+B5"
    "b!9=i<`H=Gsnt|pj63Kc9zDY(g~B_qpZW5mRKhMzryoahDEVUHYxy`hPj%O(7U~M0W8r6d&tKd^6@xg71xPt>ke`#h;R_9DFB``<"
    "bp|+|i{~?m6=r=~`~x8VSM1qhsDg*ij*}PDM58l()h=L^FZeCZ$qmaa2p;}9#;TI#DB8#Bs@X{pY$;jkNZ?YTP|kIt4o<6y;oX8b"
    "K@}hqLJ3FDq>?H-B^yIisYNGJ=h&uyu$?nj(WGHRdV|jItf{r|;5bOca{oniA=di5q)CqdnhNcXi**6iE_qXbuUXW;$Ti^AfWnNg"
    "(@Am^5f`|xgbMT=zk())OgOR{dFOF_6MAU&O;zP*F~*Mz>P^`$!)`M=L&nJI4?La@ous_(J^6$b*qfsr3q-Dt_{eUxlWW35znIWB"
    "Ygfh!&eObS*2yABEam>xNdgg2%bfm~SzvdOB=;md4oaE{l*KKe7lS_Rj#2;FVYz~tsTshuppx0^*ux$c3ITqmX$a3A5ld02$&AF|"
    "0<Tj-0fyR1=0tsy`LoP6klD8pT5!_2w6XBSwWMPxu^pkyWHo?US@>uZsvbr)BhC!UGEOM1*(mZELo{dFyl3G~bgo6wzb_-3fKz<Y"
    "wk`QKW74u#D}v0s?3oKpUse;!#3>4dvG$U+QGUlA_c2`!0*93K8c`f19NMwsV}gy#Fm6kt3P2poN8G&mq%Z@T#W=3sQV*BK@qsvZ"
    "m9mh+E}qab;HzL*THgmC6i4;Us!V_s>J*|B9f!!R>SYoIXE1tZAnH2SO`&0nlcpWZ-o`5O{w|>wD@dH7MWoYB2(dh2qo9XV#eS;&"
    "3CR#C<dBgKT*P_b$i{r%mD9<pDP)kq_Zzp2U6|<XUwl6?zsopT%tzi()>lXMB|{u02947+JJct=z^);-@Xln#9{NLt8Pd2)e~{#c"
    "tjm%9Yq&NdYWoIku=G|)49O`qZ}?OPxY0WD))g}t*({N;YuochHmpZ6QgD*uVYou0`@Ln?aUHZQKS(oz^A}sDU>7+nDVqa`97}r;"
    "<{bt@6*@eh>=ssxg0JBQo~VSufA5QEm@H{9Zfu(N!Fm%?tpZ<Po9rAsQ(qrhcSHynGBK<=)9R1*BvQXjn%R98Uf3@L3jYYlZ+Pr~"
    "g&6*y<?bK+XxYGs^We3Wb{1wNj#cl7@M6bO(NuUui$BB9=rE`d8%==39F-9$g}**LxAxR;(JKe<6ptS|c8?v;T+OIk6W0+BTAT;b"
    "rz47yX$Gb<_4MLuB8f|Gl>KBGYgyj^U*RX(dk$wKdEZp{3R24%c}-WOFoVK$76oIJW8*_WX+Wt}ICdk&uu%rhyv5qT2ST;=+Hh)a"
    "4LBl#_Kk$@g^$kB@xm-vn|alPa|#Gx*SD}`5bhB?9o7oQn=~oV6UKm8pq7PiST^ZUTd2r89PI&^1VVI8`!!4px|To_{4;M6R`aB$"
    "HYnVa9fM4~5K2(OJ7)3zprktd6zC9g;W~fADZ1t~5q_>XTV_G>Qe#4<RvWKEsn=?(YF=VO5vdw8+R#;BONcgyo6odzXH){92q9Fe"
    "5-;RJJyf`uX^_w|zn1d4HpuZYVR^Ara>AW_5;GXBlA?>g3+1aBZdu>z5$h0E06#_HP*V$i;aU=3Qwo%QYltaqEI4kEQbn&XNHX0$"
    "?1Pgg#(Ew<1WVMj$v$%u8CR+C>lPBAF&sWqgMrpK^m^7REMkWzB&h5e=`MX15JP?dS)p`R<B2FP%e|;IfU~JVHmq*se>J;%8Tgrk"
    "i24hjZym0j*;3NUWRUXxq4~PVLiMS)0i>QR`@Lzu`p(vyixPVamyk0;4O;73XmB}FKF5KCJ9Ku$G34eZX`+f{l3opN_RY|GAkn|r"
    "+RVTx3R3|Nt+4@~ScfjeP_IrchhEeNG&RRrI%gKvy*fL+3LPO+l<hRAkTxwqfH+t#|0aE3>sTu=uwLmU<NH0;;i4GB@rr|xv)U9o"
    "!OKg254xT(7>gM}H2KG9KG{LpKV31Rj{Kd-Cr8Dgz&TT#dT(%D9|ns~(i>IPxE?0X5EhVwc0!9flPs-w-eE|hRNt&bq}gBX+F4yf"
    "eHw2WjS~FgW;rf76N8EV2pN!wYZxt;XV7vcJ-#olMnQ2dTv}rl5^JFt-@<XX=MWq|((MV`FkGa!!!|V?W0jD2@USzf;$U<;8{$C)"
    "L>3az@Up3GiM}v7;}X+d0e!;RV6<{D4CIVk;teDN?bzu`%mHvD9ngEMy?rJTES&I{XqqvC9VjzxSqvB=LD=>kKCtL4!XpE<UpL0y"
    "O~;w^=_W-LAZA}qi!s_|eZP74a>@N6MO;JfLfKEd{ilh@SntH@Z2Ku3vzX|R25a|&Ote4$a}#gSpx_$>#0Vf;{D*%MNs^W;y98y+"
    "4F*J}1+PD9^K$?aT)`&^zVj142H_*JNt;iO4?@aSzy=ykQf%4qAI~QTw@?M77)j2#8SZgxldyRttm5FzT7HJ-NYA2ZazIAB6r;ud"
    "KSGjMuZpfHz*G(rX9sBtf=lI{tReh=HFeesu#yq#m*~9k@FGZX54^2~LLPG<8erh0LM{4XMx{r(C~Y_tyvu)YdQ|&?<A;j{H5{Fn"
    "0y~*f6c`_IhGAk4X*dF?BLv!xd?fx@q=L*|J1V!suDMEb|15;LxKd5qI1oEANP<I!>E<=gNQ3hG=%^S5%t;lR{WPx1)&0$dG~}mC"
    "ej#z7o?G3UtQzTWc#Hs^m8Gm1hOEC~Yhs!)=fRhQj-s~$F=ab-wb8seE*_DkS=}P>A>)gvANkSkAIX6=>~Xg`i1V|=TnUEN{8E=m"
    "7-X<<ZETn$e{;ouHZI~5!*zCwE5!)xyKj-UB;Jid`5DUg1bW>1ep_TQy4IT#U`l4{IN;pzbyc|8IpUP}g0<5V7=KYS6m?=K*Kwc+"
    "!SofnQyQ|Js*q(CyQS0FG!f;GOJR=8x8=~((Z|bnk89ph6PRS9q4g$?#<4|<s+3;Qe#C;nY|^KdH1JkGqd%RVmG1L-AzJ~>avsAf"
    "SvzU@!xaXA$>}(e==I!Cc!#wxo{f65RPocEfR+ARf9HsqJt@Tzs?G~Mdh$IRLCdcSugIOLk}BD3l-C)3J$S1wFB7DE7dal)4mRs&"
    "oeB74K2W^Dp%eFJhw)Mq-*OkRh6C6|c=(0(6ASvhXbZ)j-8VZ-vc_=v#TIuRTjE@7j8@1u8wO&LsHEFheZTEYN*DUu7TLbjU{J&9"
    "ar7NXE7Z_2pEvo_nO-JU<F32b(De9?pV!Uz{aLL<Drhj8kC!n+PdvujMS;db5-H4a%ryd@P|}A4@{v%dokMwnUONc|U43CigvGRW"
    "8W+B@GxH48R>gxvd}Ie!v4qP5`P_sE7CgW=SCNf(BEIH9%iYyZL&SxY-@xLHBz?9^5NB}0m8%_L%{u$Q$w}P7$3m#he!gf31f{Vn"
    "D-t@f6RS8#q+Ef7JL@g9g}qxWj<Oe86_cEH%BXQon^PVqh+DcOUk;r?ei6l1us{zV$aYZ-qxE=tE`ZrNn`RNU(OiS3ye_7A8-#UT"
    "u`8}04)q%9@Vp8*v#ALw?b)Kz!F=IhF-nujj_g<|F(TnnwAr)Vf7UOQ?ieE8-N8t>s^QO&?Rr|+njT~?89-R#cpKm=I{)hAD@W>`"
    "aEg1|k2X!M7IX&MKhM>!><gro;RE8_JA0d`>rBkS!;+9|89qctxLrg7&8*!$E10{5Sc~!DjX6C!0FwG)6@~xSVB!!xUE*PeFJ%yd"
    "FWM;_nf24{SmQ6EGL55?c$RxTQONYIf%}HXI#{5O<0X8~v%B}Y=CLZyyZu=s8Z(569JkEKfY<Pnyy0aLaVu;Lm|+tiI5~q2d&Z>c"
    "=e?YB9-K<+!~30^#PCj)$$AKY2fvjQNO6MOm*G@=qQqu{8xQf-=BPuiKr0N}cwb3yCP3jZX)leWT!oaZVzxBRg{Wr?-g(}C@e^An"
    "hR+!5g5)iW4Ee-1w%tc|P*37XV9wqg3DD=W6z>?J3krp<&bsXBM_oL_f*~JkXSJ*lhD^GRD~^z`hI5^a>ej>;>>BKos6Bc^TEr)8"
    "BBh>Z+O4ovp*378>kgX>q1<z_6XVP94gvYDT-6OdzK>HTMv5ZWR>8#ug#;XEo{zYrmLq)sg+nphSZ{M5&a9ldYt2<>(e=QJN%bIE"
    "FGL7$zUSHkPh!L`YHQ27vyVFD*mxw@0zU#;a!OfG+}Y+xgGX=-e?94aSDevpie*sUb(aZ0a$+4A5E6WD^Cq}1C}&Q4^XR&f5JKxV"
    "uw~iLd6&^ZVPOyDmZR#^>_ejS_vlPtebeCt4Vy08bvh!S*nOdw(k&ho5AWc%pyBd8<p4i9is-pbY^wvGfq?4DPvS{pN2yH2bsK;|"
    "$BS+mJ;C`tixnP|gqZ9MlJGUou~q*lkb<UzBWpt-w2`VAfFO{ne=?$k9V|{S+%421sKPIM2<??#e<cY)1f#<T0w<P7MD14L{3rwz"
    "+@*Pf00)A)2^0sMg#4%#9oKZ)_2ezg%po=wg*X^}@xdE?x)xjyJ^2>d6Yfw~?;3FcVT0QCOfON_LZKI-SuN~LRov;$6b=;ZL#2t^"
    "<A6R&6!R;-QQ&uHzlKR70h4%vVmcnfV>?Jts|m9L=No1JZ>!t`!zo-%>Udq<X37JPj;hO1iib0Dk&Bglk?g8-l2%R-F&siy`|FDn"
    "luhYCtI76OCD8?Jlbe$``=DvR=_+3_@xnMk*uW5JJh~0$8y^?(!;^}gq7@dEQXl!bWc7I#*T{mQ2GKmPybU=2ru*1O@ST2k<~dOb"
    "5~p1L>L^D=c@Da3%7dC(qig&u`rbymh^y4AzmQ~}A3Y)2Cx#axn!1oozwcYQ!zX*b4Q0~Z)|u8~>~K>S4HXwis?fg>#A(kVj@49D"
    "!MBp9!3>fqFDRE-Jgx^i2!<^m{^~C|Zvo~0&d^uu3hQVf&+5=Ix8pf>6-io^evaQ>CKNOm6^Owl?#2KcmyI7KbP>!vv0C-PW+JsN"
    "m>@|u7IQqxM$0kSRPT1SEEd@%(2{TQ)Q<suldNNoO}u$F0Y0Pp@Sv!~I@W-06n0+hKT)QWYzRn;R~LJ%!mVrxJ5;f5lu(Wp?U!{f"
    "V1hxtL@wf=n?h%J<5PQEpsj}!BT4APc-g28oZV`7q7~7Jtwz){<jIZ1cH?w2Ds{9Ag8>eC065Ojn4A`!Udcgsyl><vH#DWPJCTCn"
    "9hEP7P9>?_i^B+_9YR-`lRWr=t#DPPcQ`%;e{t8BLDLKh<qL1Ht9e_`GW?B`sH3L(l69!*8WsdF9MRGi8olsJhq1U9ngw4%ipDgP"
    "UK$2GI76V_2Jl~!Y$}tN*K>DKz-lT_G?xKQGGP_|ySq~K4cxw!5Z%}i?8Qd<lt3jx^r$8@7`xIP>-wU_#@Spd6Ikb$#a=z1(aY4O"
    "ze=$Zk_vd5@?-^!fS5*+#jcDoVvQ*?+qO$B9?exeC|m~PQ*jy1AUi90-1u6_a_bV#QRZ=&eToh1&1>%$@}QZKF&Xt#pn_$9^QP!F"
    "*FLw@qqy;aShowyV^lWCIV4;BEcsZ@u>pBtoM}-OuDj&Gpi58ZP2jzQ{>MbGH{IAp)1$a6LO-X6kwG*@%hZT6o}5`fz`GPPTq%2k"
    "v?oRAA00|@i(HZa0~845Et|2TnNdgBkiuP3rIf34RMV&=m-Tv6P!%W<m{k=_9GlJ}Nt$|)W+a^c086i-NH=+7H)wCo;VYsc8Cn~*"
    "&=l?FDlMnaVHD`d>djQMIBPhgn>sP$Fo(_)o?A&emYB&*2EtQ)XULb;zY*xc!RHWt#5(ho@U1y`bY;ZN_cpDuA4hOmLh{Gc({uFw"
    "8uklUffT3IdTftXB^9zc;Nb@wWUBw<jUGcdS$N%cZ@1XNeWN(<#(qN<G6azH9T~&Tl|Q{v6^bE)QQ^{ygnaNgv}{eRHF~m9iP}rN"
    "$Ku`0)&$1O<@6$|mDzKI6=&9+8#5yoo$WKB0dor73-@%xSfbggzR&<MU}j5OXiStL<0sPK=3Qg}QtEN7U3m3ROZ2cgJx4@S0Rcca"
    "NabnC7w?xV4+$-FcjMOEOs#hbwlB%zC5L~Wq25WQIipL)Vtcl;L2FzUU6dd)cv1NjSEn7Rd*}FfUMx)0EsS*0>`EhF_EFQs6M_@j"
    "w6a$A=j<}K9;pli?I0DqkBsNuAXg|t2m*49OVUKzE^ZXn_GoyIJ{}aYP1JI7tR%_@4BuhR6*^sH($L5R<)FC8a*eGqF1npz7u@*C"
    "^eBtW5Dk~+JHC@lcR!HzOP{HJy6)aoh%&i7J)a7V6Q(LFGSLQ?2O?Y;yy8B<g@?owjL^d@%1~qE3i*oJCnl1I9@$9li>D;7IM>!0"
    "Jw+$_%}^HDxQ>%2>~tFHNF=9EnkQf=G0{*)xEPCMNlz)F=@rjPwFgPWh0F!{1R?K5#zv}lh;E{*@jjd|Zvw#Sj$4c^HNVPLH})=i"
    "sJ7(eNIbn@sx$2hjKs0E83FE#Y?UZ4t`OvWvIf12Hdl!EgvCRR353ldHx(E5!12}-<8U*C#Hu94bKfAsKk%H}b8HN-N*K6d&WO;b"
    "H~iKE(kIM-;NPiT4tHAz@&ZJed<Idja-j8b_%;=bqY5KuQ-xlSrs+d<^k}wvh}NX=3SaiAu}B=Oohti|ojmo#D?{XTWRXa%O{vxU"
    "OhJe3oEmF!#LzvAg*8FQv#Qx9#PSuuXrl?h`&b$;HAOZW+D^vi46s<S9yi2>5ekkh`tW6_B1`WaHaw2;Qb`e0gVDr;pV05s6baAC"
    "8<a&0Q{kVG1u74k#nXtx%=8NExgXS^qzZ!W3zD>nr;2qoX)gK{R>K>Ht{}M|UmT;QvVyjXNfc;!I2u6=C^|<i2tXHqp(D;Pc0{ZQ"
    "=UtNwhA^+`1=1ZoCuT|x6rh0^JyJ%BLx6{<eX>ZASu_zvNOpc45t&583_p+?4+|cogGZdwj4&yB47ia3k7g6p8+@)|#V>^Y;an{U"
    "E8UX^V>b+A^NLD|2IJ8Ct}b4^aW$~u%H;>M>5PxpYe+ksq`=ad6yCZT%w$Ej=oMEsWOevtmHMIMV9e@<Mp<I0VFL_K!yzGP_R(ip"
    "exi*Huvp8SsF*>$%s7i;_gr7m`2}YR1Lsq83UFJDP6)?~K}FP#wZC*SX9&3Q!LS<ZswVyY&%c1z?OEdK^ee-cf1=IqA{<Vh7?t>?"
    "n{8#xxA<sv)FT@8Ts<^*8YId7z#-tHuUTg>CLziNH<MKlN!8&K_-ut@av<UKSeB;BI!Q`ZEq=f*0>m0Rju{;cA5A^?lL_1b`^Knr"
    "s=6RU(5vxScSa^DNQi^VA@aueI%lcRj-J4jDfg@tG>DsT73iusn4@PEcV%mYFo?^ExJ0eU-aWL_)G%Do_p0Pqkt%Uxy~=3O?zVoq"
    "458&4!DRi&J6v6PoCW4$w^CgXQTA%`)))_h%st`rG#%21QCczWVur;&<SaV8Dd6$(lcGooX5Lo={-y)(5xznfj;XQYzT;pw>kg{B"
    "=?Tj!m_9(qMkdYt7n+aAO6+V#X|g?fz#5?WGOdyP`13yyyZ-q9{?Fa+L+(L~(a%IZ&4XnBD`qWAxn6Yy6=9S@S?0nj5;xn0N7u*!"
    "C&IAs5%}RkxA#B)9oN{n+YE!R-QvV%XK#hSuA|`G%9{o%M59&_Ez8D5Tj;`k0yTBWk;?4J9K4nlb9&LSSE~x!peJb#xd@7g2FHBj"
    "#qKKfH3m_4`i=P#63g_)Yi>o!fo-FkMNk|ZE29SVIB5M-7S#v8>H+sRjzZl~xI?|l27tB~t@+{%(NBj!s)RuR8o5hOZlAdHqOLUG"
    "8GQCg$W7NJ_bajgFhfu0^hQN!nSCx&l1;xk+~BIeJ!2y%S!qz#Nxp4L3bV#vF<OYaOswT=HJCwTx2b#U^MbTJs))p-M}WmN58?4G"
    "$v(JItN~(0h1f=$&8QO1OE8B+RtyzpEC6qN6U)4teV~S~lB9u!o4e+5@hLLS4x6FJ(T;B4wRYA(%gh%Eo!1Y{=~oVob{fH>`h{r$"
    "+-M=LV29fLwI<S(nsNd|W9Cy)l|BjaL|2A&6y9O{+Z@%!rSjQHRwiU5%O4=*U<3!Ad<Z|%5}Ml0xON6#gAAkWI4n~-8;2X>fq4m_"
    ")*8yra&!|r+0uauqAoQtd6ho;j=niz-9x&8?R#TePHCqP847AH;V-xRt#k-)h&q1{5-%dBbOezKPuRvh8EPlFk6f~hbFK64$DjX>"
    ">E(vzA*QD`QC+uI1-A-`SfrFtCN0%(*b3C-EQMefb34ncZ^DgYOFCJ8Ao~N5F27dwaO>Mp@JuP{_tnLvS{9H%#HIRWndabb<s!cb"
    "Z(sJ~=1b$rY)51qo+Zv~+h*OS_tx~%h#!j6=<y&T7FXw=L-c}>5jYjkk>DZm(Nb6@$`k!YErx|7sB;+UiR{Y>Z|4cpf1rUDBFqz?"
    "@k5#ziySv$m>nNaNBqqTaIcWhH!F)zwIy)8iD}^wUXl~@*T!^6cPkc!4d+qG^k5CmT1X5>rGh+M;vk9^3Q<6@tAlm;zIg<DN5o^S"
    "`;!zQ?3zH4Q4`MfQ=^4Wp0C-ZamnysZy|!2Vij|*lLc}kRB3LJEqMAW_hdIX$zQve8&gLO6&;&dm8NE+c&xDY5B-BFuOge&VeiBC"
    "W{fO|16<pe*<#tOaeQ6IuWmtL#Os@K`FQ3p)|Qr;V_joevL&@)oCx32vltjpxd@L**mki`A-i_KdEd-KQ?p*Ck>r?HZJk@&JeUdh"
    "4kZ8vA7k>mE#guWxj)A7!#DpxXj7buCZcHRyJu<@R5Lr#6oSkJtL`DO7Wfab>vFWD#v*56(BF)lvqEwh^6keNfrRc$e&>=d9Txd4"
    "uA%LLH8KLkWu31Tbt~wnlOQ|Gd^h`1)k~%x^3W^BqLMd-=5C=Y<4<VWOPK@04_+SmYx|1|a~b~3h$~|-a)SaWydLX0ZLc?2d*V|L"
    "-*cv`>g83;2B6Mn1e4ur2B{~v&JY8s;e4`uqEMlQ+!=>NtDf$bG^pX_3-xV2MkB)aEMMXISlwV@hWH0n?5yTmNoYzz1vMuGTkw{J"
    "#TK&A5u<Y5Zr93n>6)-%oow+iD8gt|0Yzs-R%-2{((~n*{cD>9tNd&m{MI8|L`?xWL-xc?eJPV|SS$fEg5L8GF-oYa$3F7%Cf7ql"
    "0M?&_elVDkyeZM;{^|7Yp>abbvG@J(avRyZdxVES=qV_2(h|I|S90PK;Bg)jFe)4`y(SvApAygi6O_$q$s|(Ss-@4`%af$G?yC&a"
    "vNtl`E0*|il2)eQqM0M9{`vqmT+}()44^RRt!a1ra&c!}FS~i07}5+;CDkWNmqR3-Efc=Wla_faJV8*Y-hO0+3(l)o{OG8&{B{~$"
    ")l^hX<}xek=3CGeZc4EQj-_Jiene3GQ|%x#a#_{vR$VRQ;fAgQT@*$kFw>p~NMx%F@>yrX;+<tHiN)qMRSpM|pJwy%ifvYpgyK>R"
    "N6I&$ZY0D`r}DCgLm*5t9!WkoRT>a1j}-i(=x}BWwz5HvRImYlq#KTsPL@lvR<e@?FSd-rqz$9l)SuzGIl47EvjY~N@jwBudB)Dz"
    ";+|tm6=K9)w<vVh!~xA*>GZzFl?}rqB=1*BNz9m#0R%oS>SUv(6;xnMW=>ThL`um%m=Bw#Gk1+I(Ib(1jA1NALKKNlBs}~V4x3in"
    "D=Lhn27=JO)c&a)AWkSUg76twNLDT(_iH#6_h(v`EVuJhLdtpl%A*dU+y;S_$m%*gtdEjI*Nuez{Ne~~-awbxV}HHa5oAFcNQoBm"
    "`sDS5NWM^>=t6<tg>=fGR_mo4Rhp&|BCm77+$oE-1b%bJhLA##PyUnJIC%y1F`AeyrPPlp4WfNv6CY;jJ)LoQxAdh{b)FdTVZk!{"
    "_@3;2@Sjgx$|*RCK=U^(kFpK_0^uXH6Vgq@3$!Ud&D-lWTN$NdpGMBxJ+LyvQM~PS?WxcA66DDlj?Lg?6Ee$n2=1Jx;)X{FYg6Kp"
    "4mB}^XElXGZ1fh*V>0TUC@l|%DSmcwRb%hc^hc5v24R+>neHCVmVsa)sy_Q;EjJn|VpvJTRyh%ws&+EP`n_A;jYNX)@+!U21Y5<f"
    "GR80b05^L(90GBrE$T*FVRjbPJf4%oYb4gp%G0rAeX{Ed6{$D&!h=BvSWc3fFScLRxnc=e-?Ksk1cSJnqc#1kP4X0u6XDaP5TPu;"
    "-y+avjm6@?I`(wjfPxQ*Uf8*eSJBhMgU5v9@5ynj(=-eswVa4C=vik*Kf|Vrw}^6jDDgoI--ZR>+5|+-5C8xGG71bg$7$q5T(!4t"
    "ZsJOupsdp&J#iXg>v6_v=F8e;I6q6*ilGvIK9sy&55&qp*aZ5=pec%}MrUaEU$7WCkBoK=nse_1!AWo7o!^RZ2k1r0e+gs)lC}T*"
    "YlI)nRr#$lDx4y-TRyq8H&jRltUUTWoL1%J)@d=Vl=&jl7;~|=yMcz!!mNht_!GJj=!2%#esEr^`MQ5fUY!Xfi+VW<8wH%{QXTnH"
    "33xe2M$e38#IKf!rJ(+cg(}GXz@s?YzQo4QP7DQ@r(xLO3k{GF2~{ZyKA0uMa%E1WSjL7Y#k}nMUe%3-itNw77oq}%ZA9UPnK#z7"
    "yTfh7cCVZuWWq?!%G%*gQjIG({q{fqa-^?zJlKAG6za{Bi>SsEeu!G{?1)=$0QaQ@fBQ%HGALXry(rMyG1J13sAsizD+PuPIS!Lh"
    "_6<A@=ZSOH;^aw4y8WnmAQ=NAdB<>;wIN=Ly{lTvgi?punjAT<<616TwH|Xz|1xYIDkkvYd%5%BXZr}Is~iLb=$X}EEJZJq_*<--"
    "$%ZO~`(&<{khQ{Ij1U4VsMlMsvSjO3hIiYD1v=5_kRNh|!e_|YeorRcP?d(n@$5F#ambNzSOE>+-i!9gv98joR(+zg$7~im>ea;s"
    "kZTZKx}skE1rhn~Gn^_PJIuCWJ6t~s&XU1(_HAV-$*a;%uSglgS)R2Ptt)y_iy$P^<oiUfm(4+vb8-<0+(L+#Y7Qwq>D<AzIK|9P"
    "Jr46?^Vign#U45v+ZFQ<FBD_NAz%lj?O?5Bq{K|vy^I1pC1g1FYcrrP@vILsN|5wm59##-ATV;EvKv&UM95VIgK^Ypig13aJ256|"
    "(%-Rf_nMjFfEku(@<zOBF4<|aCoL7#HpH;|kRT<T@isH^+RAI*5aj!1xRXPr#i%x&L2alZa5e!<8&TFbaXDJ&{EGPm_Ge`D%L{Ro"
    "Fsc-JA5~~yn39Gzvf+WmxCPa2QVt>Ly!t|e5+hsGJgy7``%_F$_(t04c)}o?ZqA%wLWnfe$lo%|`f#e8F+=&fF45ZXTpXz-&n^(R"
    "9srdF@}Fp!j;&*-X_;sbf>wKd(*nInN{B%POcI=+kVA>#Dy^ndd)cagBS*&=Rrb6fd-8^Q$V%S(-A^88A0lFK(CH;MXVYh3&z|!k"
    "%+Ly57ZvHra2&;U!y({yf0fBEqS~-Jho%2?LTr?`R1%>1a*7;|-sAXCRV-e00(eBx<O8iwBN}&RCI;+bbf_MCp^`d8OCbyqjq1R0"
    "-UMoxw1oW1kuW!t)Tesssz2d{0nJo3wULX`31Wf#%wT@(WA^l=$!nP^#E*$Rfg86zZygyQc42SwNoQfN?NO`S%bvsVLP;(o*_9-^"
    "r0VK2-0}U3a~JNxQ4hbNAFtvZ8u=ZO_^8y_BP^bK<H+~ctxb=FsMfTymHK$MN62!iMnH!$0Zv0OQy+n^n@^3|?JV`)7KLE+2URNh"
    "C}PvDEfji~)(l%6pHf$%V2oCQ;<>#BoWhR4xNp->WwI?NaSqFumiZ+DqS#ROM*F1!n4jUK{~6sxP5`XjoP2*N9G`~~_PmsZvU41V"
    "Wil24Zn`OS5B`?_%U%91OG`GquygM(Zgtrx<pQ(bF>3=>3@l4uAl8JQ+T<dv6g3pc9Bx2t@9`9b9LH!t_-~m`lAr)gi(*y{y%Zef"
    "@NgIFlJ^H2<tSz8x$$N|oQx1zgDov2iFjsKiXtA-c-=h2B~$A((!zH7;elZiCVG2^L2IPa4`y=V2SN%@?CSRyA`&b{Q5typpe%$+"
    "2mC`k=hMRPGP2d(P7POIsP%ad0Yn<|3FO+spRBZ#@N{M?3xb&<p?znd6ElZ8Izk4W=0sD6omY2=+8P`VaHK*LHZ1(<2{FX(RwSmV"
    "LKq7ZPY4f-^C)FOlAk3}2HK(l)I%N{nBFI57f<Mg4scU$TQh;p*$c9cQTWeKwk04+Gd>5-abt63S5!30*lF_?58w&l>0!>-jboj>"
    "_kt{?72lf`oXcgxjxIs5C|)$^l^lC`C4XtcuZ{Pzn8Npc!uq8dI45cIk>2t$p6HwaOw4i*L!d(y8&AvhRV<=(Ut5`mB?|B8lly9c"
    "Q6PQqcPm-cX55C2+P~br3Q*Bo)XwimTpzb)x-9Sl!J93G4VT&@Ik11NHc$Ry)uf03l-~W7qEwDZ9@IT2bTtnFlI|q>1<_K1jq_2I"
    "qe6!sG_B!ex%GavQ`$6M=_jRvrgYbxop5W#Cfxv+F*XRE*i#>))!GUsf?l;Yio5u%LOeD^p>xOuSh(MrOA8U#u^ndO43*e%41`Zr"
    "4O|u-+5L@d|3%F~F($zh=&6Tma}-kooWb3K@I|{A6m~>Is_xJaMr64+-i7aTV&QVauTC~!y)eQAx~UCCtcY3m$_V~386MG;5@#p>"
    "7`D>C;nhzddMyIMr@_FXkb?J`ECaxCm;m5^bM*{2oYC436c<7Z4vAwlNVfz?U1JQoqY#@MB!t;h_<%r)0o>19wL6H!3c(WG)_y^<"
    "QT1c5KRyhn{>DEBv!BIX;xG?zu3YG~3F)=r!QCAdWpBOg>?h%XwXB>K9|vK`w#fgiv?lEyQ*E?wSkHnu@XC7a##5q?5Lu?}Q@BjK"
    "c(q=OQJI{D?ITNXz~wwxlZH_+4UfrArk04{zN~~Wki$upQZZEBIb_7=IJHvCpj^|Hf-;AT_rQ72lU|ov?u-`xf5P5u$#G@N5(5JR"
    "84-C-mp%~$oFsw(oQZ)EjIZhH!K`n~`avp5RuBD_KhU2fUu$g#z|1R?S=G6jk--6g`}RGo;kO`j7#9qZ(VdcP?%4`Nnuc>+Mv3)W"
    "q%IBW>B6ofCIy2+1?oQnf4@ufO;U8}!g85>C`%nsw1;m`U{_O{y<oT|6OtPtS7fpQO9$^ud!3+pfDpd{j{TMda%<vMX?gC^9td9r"
    "NmA-qsmqTPuBZkf!xKUUUy{=j&VnjFk1vjCLJj$)*7yS7kf#TmFgl7Nj9vp84g_Fpq**=9l7(3htH~Xiu07btWYwRYT`TMYP9Bst"
    "RN&<ghPbs<5fWF1{-<Yt&anseb*Ax|r603>4ERbj-QKv&SRi}GV?3B<PLU!Kc0nGJ)*6S0j<82;;<q;JlGig&*i$(93~bhm7$-c)"
    ";`G3;<xeMWcgZ?Iu5&*R=w9Ieu|TXmG=`;k@+xmO)Kl6xEd3f&saLahGEU3bnR0tE3oD49yi@P?EhI;8=-xmE`PDR`D4~HAvG<``"
    "XB$`}obVW#J)op$PwJVoS7#tMm#oG(X!KLMM9Thb9`TasU)CFx(e4Jd0X?;(b14j?zzpTchm9#&l2w<U&6*IAn6nmc0mmkV<`drN"
    "zr1f-wv2df#63F_CL{*m)QYj*D8XnyX%)C|;jj}y$CS8$Cxvkuk1#Ed9&*p5;<ck@N;K=U6!{X28rU7<3`dg_`Ty2sV|u!RbxMm-"
    "0L9YUk$v6MNrE+lCV*Q6%eaiP#iz|teuV@xv4u;~dhSJ95_kmC;^sUw_zuIUCSCFA@f!fDk{hDR6O8&tOVl|vFi_1LRm_JEJz>7F"
    "U>y8bG->gAqnH{A3kT$@I1y8SdY*<~4QS#<LuP8o+-~OOi**s#-Ga5CygoKey(mwI?6|R!dV+}LZ<hzUqLbY;jzbG-WC^B$zLBhl"
    "j!x8YIzr*_C;)tCN}#Na+IPH@uT<H31;?6qwE$l6>89$0E2!|b$Gr`y3(V=_xk^5~jH8;<!}P)lMSZds%~mad_Fj?>F+Cq$#fX1*"
    "QlJ^BghbZC^YrcImayZ&F+7M<E-KY(lbi{Hpv4)Rx*Hp%L_quB5r&X-D(l4)WZS9_iL-N@ab!BX6{rZtGrB&ym}1diCL0#vr7U9i"
    "Eb9-fd-gQyjm)TUrZ60#T4Li+@TfgiH;JB0iaUOF&jw&2+{r?Lx<;QWCPz^mH=@;&%>}Gd+utJ133PhkKFD~;O^lN?vm4zqp|Nk2"
    "&Lvfzt0!lsOsr7$Us!w^j44)AoT#J5!Qn+QRrcy6$wjJh|2*{`;?CjBeno9<hOT{c{nPOpK(iHg#2GoO`mBu(%;3Rs)u)3PzXZGP"
    "ej?kLIHy2*Ve#tc?q$HGP`Of+7?m&RLaCvhQx2-9$Ue_fr2`lZaz3rDBx$uz@qAd7QEz2G$!qII6WoYt;z8lIG1bCwy}>8*ApfLy"
    "<tpD07Vveqv8{^m)Ak7&pYsa}%}M)TSZ97mP{{URY8M|W!ZoGisig57+qy%f*q`l2J;-AH-AUUF<h$Sh0fn{>AgS!b7j#OVt|6N4"
    "{Epa5c7xn?w{Tb}q&F3N*=g6!V2;SJ=_m<Ptd4sl(KDPX$j91}ZIQk_Qwi-}j*zK-rIlp`L5OabMs0-+`l#f=MmxC_G!2`EhwHF?"
    "02RzdQx*2sBR=K)@clV5<&U2rx}%&GUCAZ(b*BZF#h-sX!JhCFnoEJoGH{YS8j?^38LPw8^4SyQS=l?nmKuo;KW>uAgQ3Wwy-d;L"
    "--ggqg^9d?{j@0BYV@2u{kxIdaJI;PRBW~tAHq&kRpM+GEJtoAZ4|*Y4NT6A);Mi=F10g4+Is?0A;0-nr{hDUKXU#W*_S}Mv@_-8"
    "L6Tw=uPggM(hbk94izzSdZZe6K;Da$FAecm(2teyveJ5lN}o@y(P+;RePc#`I)x0b88O{Gl*o(eN!R=!IpOru0>qTkffBhwz3A#~"
    "#m^KKyi^1!#<ErcjQu#6USol=mCB?pjLq0YKdPoi4+@7^XMe_Z;{l=vpn4>MVIbvmFo6_4`43?>+-yh_>08^!u63zMLsp(DM<+xQ"
    "bFC0gbSOQJYWa%rFO?KLAanu4x#HE5`u!B}f&fu2mAq;Y*4LA9shi~2Q|^qyS}8VND1*+6!W6glR9u0}ylsRx>JqW3{%UKVKT6(A"
    "kq1g?$A@J3`q)&6O2#J2WD1}Uj?MAj7s+%<sp$s2h5`bnY`W6M6y@K1<HEj1Lt?I0E;NeNT|8vVnz2Rb3J1^O9xmhBpu=+bT##+<"
    "!TL=DCye5w#4?fW-@f&1+2v9ywhx+60`0*tkSQN!8pRbrSEKn7Iw61HIRDmI@g|}aKwPb_d<6i=kJ(tt8*gqBl$A-`G-E(nMtD1V"
    "tb|43jF>60i!PzoTt%p5JPcY(hR}RM+oE<MD8NZ)1_FEOt?GITGCWAs9bA-S1vdxzLPG!PsPL6TpD4S`#|1y6F5@8Q!<OE{Hr|Yw"
    "RaZ_-5K$XTHcAO5(%`~eCb<jtSN@xe${qtpB@y<E&zPnSh>f_#ilCPqIXc$L6-VWOd$UzXOg6RYO2Sl=WN=atoo@_@cdcO)YhT$r"
    "VHX<aBzw>%Nnl>LN&Fh~V(q0r+dme`t3)${oyjXB?7(Pn1>!34pkXcB*K`GeK}BL36o|dAV;mzK=@v^Tqu&Y@nI0`@VL0tcWe7x@"
    "g2j`8dIh(ki2v}|v_@Y|#A0u`A?_ZU4pVfLm-+?759F~Ea`=P%k=5<EQ(F%?A4V$ZKr~U`ggO`4V-G7}_IP12Y0?MMI{AUD`PpOf"
    "Ln9-*6n5zp8n0z{4S8`nYJq9l(=FB%u@(PA_F-NO`h9EgxW@`^m7YPdaBsgj9j_MQhvdm>0Q3aQsuHCoX^H2_S=*|T9TKf>w@_nt"
    "E4*33{UNRl%y?QJ6gs~Z*o5)_qw^RZ2#(7Kdy7Y3PRZ-I`~8Huq4f|BX`F8ub6O{q+Pa!LvD>P-UKNL<yuKO3@nghQtD1wfuWOr+"
    "t67yv+1Dh4*?~pPmWz0^MzF-peixlyw9I0DB)MTnLMvfC3r$LS7U5`&!q>99?N<Njg(Soc9MaFxS>J9|2_B+0_E}n{3;5pzj8Ed*"
    "NQK2Q)_6t&imE_2*wlo0M<v(U8%@WXfp;ePN<$t|i)Jj@=VJpKX%2%HmCDhDKzfd8=MZ*Vv?&5}ec-W3C<|mjYh2#+9fvAxx#O=a"
    "CLU26-U+ASqiQkb%rX4n@PUH4M?Y4J1gjC??u`gp%`$k8#E9(XT0^~M>S3QbBfy6JLn|$-X%%%wV~M9LmhEddH@M(Ntw!D^8)jgi"
    "HAWE3rd80dpl*ucIH16YE5^eJTlEOzAT5bZ{_n4Yqv9io%{ryB6OR+qTE0*#n$srO=mMW|^K<Lb`x6od%=bn!F9bUajh^;oHL*S&"
    "q~G|SSx+%zL?~iKB=p#S`u4QjvMG(vnKz@UW*f{bqr}W742TKn@JRuo?C@(4jf+^)0#i8HT=DJp74nof{Cp}&X4yY(rjG;EXb8A8"
    "^x+9p5l!~bps@RC#l8MDuJwtUxou;9=dzIEleS|!(gE24AnMRJb#!)75l=B>Kk|#dFOL)uml?TfSUBP84RU`k<x*IiFC1M>gol9U"
    "0b?)La$+no3P(rJ+C|U}5lb9$4M&8MLmBYk2BQkXNitNihNUby6D%GeCJMS`94NFtb2!;5d>`Wsc}0ypc9EBW12lCf>=kOKPc)fG"
    "`GeDzMU1?9;TAkaEeli;eBVBCP_l`l(q|o;3<Lmmkp)^}jEc8jEK3(_Yg9z?{fhLWgg(_W+oc=`k*A!Np^`w!N%haz0N>E^`zRbO"
    "A$XQavCX75y!G@tfGrKH$aOG7w~ph6IFd|$8%f4-<QvqRLjo%gC&aSz=D3TGWYD<ANL$x`av&n{^HNK-yc%?KnB@sQM$$v;qS{~k"
    "r_(1>T_+#XRwdX)SX`{G;m@&QC^hy5+4+<EBJ~B!?om#2Sd2Er@2sq)%>Zq6N@|5rLunya_O+nc1p27d+xzR5OU({xoOW?UA5M>1"
    "kTjzMCWkJG`f6B!1Vj-D>TGQv(4j`7Q!te#&a(}DE5J&u^?^LfKQ*h}6(*3D);0AfC#mn9sfhu|cSCfelCVpI5jIBJKgeF`c;yQX"
    "t=*Vr7}W@fzfV#K#J96(AwhK2j+7Jx=}i&ro0)j0nchAew~X`9R^Ov>%#p_Jnbf026ungKHs{qmSp|geCh!xs{r*nz#GbOEoR3@1"
    "4w`l@`kpveD{FchP&*0Sxp9so7Dz>>k?r@=-VZ6D>_L64rm*rW;A^eBU&o1wLC|um{E<c8qAYV%O3XO>q@=a9gtefy*`gg^nL6h-"
    "jAUEsOnd^-BW4CeUF5f=&xAjjKJun4F;b+8A+h>>3^U=MPV!!~DQdT!GU)xS*(4wdM5nyjn#6F_^pxq(ztKqbv?<j9dD4A&nD&br"
    "5%4PVoGcXPEnuq4;;X_{YDgm0r~m{j9Y?A~4QNoZeXET+*WvUYqL~p;30|{nTR1E-W5EkWQLS8dEQ~BV`I`>9v)e7RXu%^%wvWX~"
    "S8`LPU#LPt%6XS^j$msgo9bgHfjkiXdTr=ybcYG46J;pcXH!5PDED$`c5gE+gK1~I8cDH5y_Wa;huMd)I6qMT;6QuWSM+u2<b5?_"
    "L1z=M3^69WAAx`WA>4@nASX%4t6-R7zLL8G+av#k@<D?!NAoFr4MsCp^>F$U-)3WlpdvUyM-B>S9;eF!4<dRHh{JvOFbKNgG7Fmr"
    "q2;znHCpeBX9E_Er;^@-9<Ic(1I~4eehN75Zt)A4_U|a9wx5yO0~eN?f<6UPh!jdfDPmPS-WjEdDrgvdLTEL7UAD9i-_D{0EJ9%0"
    "hZf-u<vN~o)jn#9{*{!H=y!#+ZP>Ib#v6TlwsZ<&2V%PUu9Dwl(m5JlXOA>JBy&QqDay|hK%P0yDA)?Y8sV+@<fwlzkw1f;#u8F("
    "=EaT4LY0G#@bl0@pouOij<Om{Y#zs!wUz@nD#2d{<Y57fiW*ZSQh2d>Zd^50$su3C@ouB?pim%u*AS^Hm9iF;h_OK}((_D!qkP2C"
    "nA43K0*n)+ezej}K8kZK=(DlLM{O|0?%jK{dq<JcJz#$L25|T2!aXsSqnaHI0H1YfvSZ999#x38>bXQWg{T;g6jb|Djtjj=ac&on"
    "wI_4Rkd7S%JHo^pway^s2R*{LwT8stTajixn`3hglctG7rYCYf!USNKpf&&vFgO+Q*iQgYpi$1)y7gH+kTF#2Tt4f$gTZo8b0j|L"
    "5PR)e+j8I`XD;{F0DU~U6y4%F(QVY!k6nicZ|0(-(yy57FCy-b9G)y$c1=eEvhrCZfZ%bBor~qAZTsh>Saw%LP}4f5m_Xq}m0>{u"
    "a3Ol@AfXGdfZ%a)1Y`6|0fAAeKnTLh=Cg<n<)Knx(FK(<uCE(1YoemC*yma{dAJi?sA#W!vH|h^4Zaa&II+<NLRUat3~M)}TR+0N"
    "%{a5k%7w6#i~vKwM&;}3)0O7kX4{4*FvZz@uD&Wo8*;<S*yxhf{Rdz@a$G?VN!2w(dctx1GA10sg%fR%rzECr>m++GFVp?f%<nh4"
    "9)|v6;~70F=zW?)*&}L~+2Rc)o%GA62vOOY>vFkN^nBi)xHU`$aDEF=_pni1_RxB;(bylb2x@GXl6^y^)SMo|R3A-A0PxV8nKCY!"
    "+-bqIn5=^|)tMTZh}mvq-XW~;2I8@R%fTBd+1^Joacbz+Ai1R)Lw1bULgvg>A$^``xf#8A!Sonn7E?ciJbA+(5urfg)KNBj+6(4z"
    "FSG)RfO|>H))5`=2tzmwi|ZR08WT8BynyrzI2xcF?{35kw<B3fcu-ik-6(Dp7bka7b3({R`c%qW6>h#fRw<>(uWH3IVz49*lN7x6"
    "0xHog`{-c@oQ*$uj1PL2Yrp<+0>e4IU65~~YqXn5&Ppj?`kg#6rL#~ppw)eo;fWi_Mnsq%*v6qTCXtyr|DMl~l<R;&JIcsp(Z`-C"
    "zd6u@b#iBEQ@=fE-bA=>NXl-LW+<l79!|89b0RT`eb+VN);q$yZe<0?=1AXq5|X1|NBFAYhW|i~HsF`u!+m_Gqexf}e~m1F29cBV"
    "apGt^a+M=3`c*{$5MNkncy~;gLzY~bsP;RBh(qN!VFpyQ_*Rc<Y}gcljvR#B=pocg_P&~8!|^~|_d0$#BPoNxc-b{=<bE<nP$AwU"
    "F&N5@f}Np$FFC|Im~(SmQsXzHEP3u{PKiJ^&((}Zp;OkD&So>~V`-0<2r-qg0ba(`)wG(k;aeWU$%CCn4CWgeaF}nL)o)mv4S8SD"
    "oEmbeL=mlEaaerD-{ykVk`6be<sRPC*ZDm20el%?uM6vnYi>C67Yi0Q1~mu;BK#}?K}2Zps}-qJj1AHbu+nAX+%^Jm=OZ5sk{!FE"
    "H?9{xXL*#A?d~@>N3br#tFTgLED;(2E3$NWT)u{89emSp`;W~eN<9x1j1}K&bSvJp_@E8$sapW%S1A>FsNuKrJk7l8%ZTdCZ?mBa"
    "{-TKj9(`B<0M3QS(92uR)wOYK&g`3&t%~Ebk#cA31xk>Q<gZDBd}xja+#vnHfE)W;cqb8^sd?v0ns#g0jaoC@!k;tQryw<eyDZVp"
    "kagmRZ<FpLLb3*seHC@Hm{VizVD9E9i4*>1)7RZvBriQI>gP?0vs7VUrv03?A^M<;9i5u62PWH^G<ZOHg4cn?V7;6W4c|1|dm|we"
    "bsj^*58OT@7KnB6MwQ|jp#+O*dZKH*32O@fs}e1FlEFJm`NB3w_W6T*ZFQN<hZFs3M8HFbX>ye94*xLY6za6lhY)n2iS&iT0Q$%w"
    "N5mR!1#2*K2u{@1ek~%?633ZWKnrniMfX}WkX_1=cAPo*7Pea898YFW->4Zq97A%~gH;03N<3y@?f~9pxFK9y1Gf|RlBV5T9~S^o"
    "xJ~>?g*RNuz3Jt^)%Xcvix`E8v3xtULQqn?wV;ITxdIU@#u$tu0YBp|3pJl5_*fEHr*LAKk27<vUK^x4CQrgjJSy;^bYEt@h5JoE"
    "Jx-d@<GkvhqN$OIFPnxpn+(zUfz;gAj~ZWj;$g}4B^bJ9TlC}v>Tx6Z<Re9=iMW88#YQ43bq)=$YojipQ5hM}uf(Yh;@Zvz97AU4"
    "r0M{ogoKhON|<A4hkj4^jBiRPo}{2aOy|<2P|-mH5?x}o3bTa04W^McJag8s2*AjEWpRDO&<VHviV5tQnSXM?*c+1vc-isv8RcxA"
    "5fhkxK>n3-7TK{p8V;fosSqq3vld0CwT&=p>-3JK&7Q16zqNB0`{@XcpYR=|Oo-&9F?n!fJljmY;1v-OY3TF8u-7dVSP)K)eu7rT"
    "Ko?06cssG3o2~c;y8QzMFgU2GuywJA#D}8MB6;YZ-w9_6aTH+Z2tuLn1l|%99L;2F+~8QunGT9UUNiepY<wUBrH;ZRFITC5BfYzL"
    "IBJu+KX-Q%E_sl1dWF3nD3MqhGiTqhobDrSp<&_m=|;SQ$!yh7LK}Bd|H%L7-%h0g87%O#`DmixA(?@r0Yq!CH}fz2M)+9Dx)k)2"
    ";rp>;zFJU_`ciJy0@(9V+0tk|5bu!RO9?NALM7z0ocaSVGSO)jDYNuvv7*CGF6rL9w=Xn`q!f11w|xZQtmYa~Nm0Vl=7Lfa%xCG6"
    "$$m0>j%y+X<?=y3Q7|)vDRT;ADRThj0Z1eBal2tQ2j8}S#lbf%n6&+UCBi2K<stWKjd4%x*|L@p#=hwlK=CVh7%kfSgzyVdE-<+<"
    "j8-ikTJrp}w&h+@OG5%lnVV5ymPQe^1xe#>7P|%+*oT{ifO>K3xG)2RX)mil1ZG5A^q^Z7SW=v+^>B2mfs^lP7ZD!*4Y!xVKZX(@"
    "z^8I@pGPC2M60MF_GC<K%rEoP)$<N5BQlToga^SRbfa^V{e;jFJ_y}hx)iu5vW$|A<RB>cW>oY-z@!-jT1bz%zkZSfR_euxtbJ%d"
    "1nHw51~n5Q$F->TYCpplt2g2QtVuS`t5_bIg^9HwT0B_<HX|c>E+<WZwgjl^s5O>iz8F3a+%Ka@`4bHRkOx8qQ7ImE=#>42P)7q<"
    "sGgu<Whp7WSp?Q(?>&mZKw%{tW?a!6QgNX8II!>%WsnC#*F^UQXUbar%w9BQF!CdJV=WGg$*LCqv&9!EW+{(VWvKI-P;<rMb$FUs"
    "*WnS0!xAF2Tq8G4`yxbAZ2N)_V?V1QOdM}`WkYSp?l$A6e_8&w@9U7Z;ZJ{s?e;gq_Ky%`VUl9?<lbx2Rm5U(@7ZU(;bGyc)~<CZ"
    "i*PJ;=<LsDVKdGl9<Z*17=fm#*xkrilXrX)lFmKJpg8y18GJ@BWJduoUKEPU&me%6npN!wxRL-_MxDIFow`OI{L_n5$3NV#JGzoS"
    "d38+c;cSV=ge?XRB1%ERO`Gn9oF#%>-<9(9m?AZ2<^19E-|^A!{OjM3-Cq-E%<nc&4cX=nryX0#S1Nd-ez~hN?Mm=;!b$z%2YyfV"
    "aIa+6gp*^W0{fRSt*ekI?)xUZX}F^*Jy2eTbIww6cK?2e1c$<Fe=n0)t)P%^4+P%%p|;$RXHJgGLpCfwE9_p%WGMG6QS?&{yc(L@"
    "q&2oFL~y&BZwBrHpcZDlH-|Ui-SqVPMxVass4!$bD1D=B)cZ{T8>#MfU{0a5wkqLoAiTQG5IJ1tl@dEZhhcNioXVn=012w`4@&gG"
    "vyOWUfzP)U)$2%s3t=m)cx7Fr!mv0;*LX0U<wa{;SgU^H*M$g6faV((>F`M24G3+R=eIEe{$Lo!4>@rAgvyARpQWL_*Vt472*dQ-"
    "Sim~6$h=qxu&;QasgJQm`ME6Tmxj?m55Kq^-1F_&U@>sn;qcBo-@1w|rhKjEy_M^k>mbA4EK+twbQJ;zHD{n6*D8*1+K0^TCRo>m"
    "Z-wW$3^5<kY=#L$I0+jm_%cxO%z$Sz=dG<Icc5`a?Xe4M5LR<^A_`|q6&tNO!6v)cTOYTYfWqj|Q%P8ZHOjzHhfG^mFA*OqJ0~S2"
    "QKTLaELtfeGllOT`Y)Iz$l4EQH>yXc_69|4kO43ewEM$zX5Ox%G-QCWl%R*zX!-=!UI~>J_)oJEjqrV+ePvN|6yI!ofTQLhxqvRz"
    ">qICS0vDCzqizH7pSKAcFGSD3<oS$lNc9kKhyJiN3S+@{-Z}X~x;a7W(>WPY-kCW7AK0>iu<nY-#;(5eVWS!ocht?lmr)iCOC0I{"
    "s5LsO2(SmaJ8)8lm%UQB3Z^tN5RxlVA2LqT8*}eBDD$*(;p(hTc%^|2y^AJh4y{C?sYV|%6zVh8Ca{mp;Hk5R=ik@KZ|yG5ro#2o"
    "=%iVkyO2v%4UMRvc^8{MCB#%+`21d`Mvlc{#*Y=Ab_!7o8-D%9Vf)%=>H`U%CIYT!O_~!5IUt#X%3L=yodAlcZBDSvp}3aAw1e54"
    "q{H0@wQX<6Ln)CZf&NK<0_IUpogB!_!xNQ}bSbNw%Hsvz^dUmR!V>B`cqHhT;6HGrM*|=BL8180cq;Aqpb};{h|vd1s!a5%l7pt>"
    "l~5Tg$+`wR=aIbp`q#mI?{;_Wqa*fm+JlB@YL}*Pl4{hLQfO<Ec3CZXE?}!sMPKO<Mf4gKw(8d3M_{Bu9BIy~#I8bo@s6N^ETdj9"
    "W_<YDg5ElMWbgHAXe2_}?z8+&<h7v~8^=^3-dzBfYS$<k5?n}dx`plyUAeh}#Njzg)SLEBC}JSi*@+TrmvQyC=!GdLHZ*Lu>jsn?"
    "3U3-<FToCgF?}B@_6K?o)5ZKPRw-AG!6Ay}Cn*DKG6m2I)G$Mm0DO$#OZ}F!mb)@x)I8h3T2pJ<k=!_axh;$}O<3ucx63~O_vIXt"
    "{4~LWR@N&XRU-j$!5kihd%=SihXL*wfGcliULDrZLHcN`iGlIwY&{G1zi~G)6(s24b)%C?L2d2?Q9Y0X9Cmx29YzKldutk(KjNV7"
    "nQtOGtCXLHNg3NsaCh<YNbxxOK}2_04bgncSV^}H`cdTn2{K%7Vt&&i9)*BFo&9ee`rXD0KBT?+_)xbc`>5y7W|65Sg*<c`BTDt="
    "$_*GaH{YwRroIrGi*A2!Mli4_8SYQ$)-)`rCl&5gSgOeiI%sD(Q~X?9cOI*_wM^)cm&GoZ>~*&HS+mk4pBw3)1Lu*X{gEbY7<soF"
    "&8m%FIeA--M&20N{{}T}-KrNuVE7o<xA_&BBd=VG%%P#)s%%Gj_>I_v?HX8t3P>u_!qJ5H!?8-N55nI2xbz{tk5JQ-M|E;0kcHKa"
    "flKc4x-oS(G^4i!=QjFxe1G#!7%bH*rdc3rN!;m^)c?jnzdiAsa`BD@ybVz`F(fKH8oAV|gRqd1aDRIkEo|dvI7UM3?AYvkx$kyg"
    "<L7RN@b77)84l1(*l#8686_X{Qk9GY2U?707|{}4vNK_2kaAp4s5W*F=iC01d$mqpPOwOj!-y=n!a+HiUlocX&_XIf#Rv&78|*Vu"
    "DwxIM00q8}YlD8TquTy-d_@tR$aR(QM*s|R66e#f|KS38Y((s2IZRtyGrirjFAs<iwJkLCdv1hL<QlTPCOc&?-7^OQk|#}19&EE{"
    "OV<$qKa^X>7P~h4haN7iRRt&onF0Xhch1lERM#2_GJjiv$A@nb68Mt{&Ds+Ph9i!KpofYxDx0>D`VmSC4#GYCf9H;!mC1M14G!N-"
    "N|X}pWREP|$&14;XJ;R(V*dVZw9aXG1vJLc4Bfce<SL0n%FC|x{~s&$U6-H<Zg_aSGf064-!Dj7dPv?__S#q$DFQC#FiObxF*USs"
    "3n@rRxG0JQO@Ym~cPT{)81<cWf}s{sd*GC_;mpw#<->LJAv_vyKzc3(6YbF@^N6~Y9rtG(!H;kgz4A>HcE*jO8efw0rr-GujZ$Ku"
    "!(Dy`So%x;t7LACq+N{3YkcPMfm5*U>4AsC2hU;)wg`Cv@=byqqF!b?S1np&FIbA>=&<vV$xytlBCAR&B{N$57iyHJP=u|B4@IyQ"
    "3_1Ujey>~z=UZe?h|^!z9dbW(_QE}pY-Y!{*<#g86yf)FMHJG(T!dsOT*c12Z`Fu@!31)Lk3B-j;5!7KZ&%UbF>En}lj;J@RgRWs"
    "3fB&tOD|1}W$=Q&Kk}B{uYW~{uMbZ;WU{~hvrl%v{-Mdz$iNmVS=@$mBdyBauYU_=$?n&`56maRe|EqAXN?6mPY?qR0o!q=kW3}g"
    "Vo4>$cKnrYpdg)&04*T5zbGknwN&7VS?;M__olA=bSWdRjLjCLBIS%$Q(m=RY!PCVBcGqjL#lhw7WFqdbSHAiGxs=@(^S^<K9P1w"
    "h~?kxhR-Ablf+Ai@`9pxgVj$$Jz9=1jx^*k{k!Y|KcYr?eA*aS2`zD|gqd*u6u0g(lF;%^*@F9H8EtA4Y9{xjT=7syhmh<8Tx}Y="
    "i<@Ob(yU~qnzE1RV<>tP8cgwhin=kWM@APOsGCRVJy+;C%RvOA$jgH?pDTa;)AzOK1AuD-4Ro>VLwb%10bAt6$JS~t$=O=?cFY=*"
    "m$NJsU}E){%7=+mldA|m)|R=7mId2eO-bPUV!nvOl+T6DjE0Gp&Fp$wd$68tAP-Nab4*5&BmA7<?(4$^4g5AN;reJJnjMkkU0^MZ"
    "i#;Kb?a~j9)?|51!C<C4?43sk3sTJ&O_{}J1RKV<;=*qXn>GVZhsI%3-S`;uTf^FewLK<yy>;YwTc5LhRMB6Wg;`^g4}(f|0?s`z"
    "?2`s<qqu4h0LgF*LP+>v9|-OsBPM5LHI#A2h<VqU15&Jsg1)Y>Zn&DRKgXsa*`7I4upjjNWnlX~WyiUm){$yHUnR+2nvMlNW${*P"
    ")Ev2TCFZ6?2Q`bkRITOS3bSt*{WQ>jr|4eBXOH1c`0qt?(C|jOvlLJNRQQE9^HA2ym~?~(z|5cL{9!aTC?}E?*d61H=clQsXLrmC"
    "p*W9u+LV~ZA&vuTEOio`CkYqTuF2g+Z$#|TXgd$yEWI%J+u&Uhd5tn+V8Wgpcv1_az&^YABe_2WvlH>U^NTc7@a5=}#xX0L72Fx#"
    "3=sGYk8^b3c6bPdW=Bstu!$v3DAxc_sVU9Q&Zwo#z1VYIX=Y+L|ME}r(k?rLnIgv|qVg=EmYFKa?5gDI)y`M?5lf>fPGZkcoonLC"
    "(q@4;b3@Vp{LCf{9j`-Sf2D;)&pyO>m7xX=+?yLxjfdwLH*0?V1NruY+eVI^T%*{S!b`~$8jG!cn4dOI31olzvTCX7QFTxbY}MpJ"
    "ebkrrtoy;0)8p<kz&uI~gnOG~N5y;Wg|Fs>906U@1W5sbK?@MxB0&Sn5zw85Y)lIjQiYlgWO9qhk7bLMC~*~=%)%b%ENfXNm)wlu"
    "D}#kWE#+z;ga@kZ@a<)$L16|yO^>@158D1%(z+uodH(36Noe?P4|FM%(}AoQlYL%G$=O^lV17e37MTF5NaMjq2|pkEOgduu9I<B9"
    "wBc>f&Wh^xjG^cB!MlKb888DLMEq9r%3b_bBa}i4<;D!pYxJVIeS|du^Z-|hmk{VCJ*&&F{}OV#K|JLsF_C$FG0&FhU<MjaKa{U~"
    "$PGDKYw13ss)uN^S!3~zt#hRZ79UxRRwiVm_%U-Mgu>Se?G0>CnLsTW$UyU_1iS&}2geeL*XW4Y@5~hdX3uKarVoUAO=z=a&G%SR"
    "8xz9BBuu9v>iK^{EinQ}rFJJUknz>%34mpo!FvHj3a;vZrZxfClqWM?qiMuR@ST5#H-BKagqztAbKysgSa7Urz{10cvk8QT#z=3N"
    "koL530P#t}gXkMwJp@yM3qpV<DGfmyAr?X^(vQlT1&4ok5s4y57d~pjn*X_EA>l0^PO?F63FZczD5h2UTD}P<#*h=2-!<AD{Y>bL"
    "!L$K)gndPH1&M$GRBmlIa@ta9wMx7L9f`eLiE!bSUcMk46+^ifHy#?O$}7~c{W&-CVxUa%0lRkE;BTlc@~K!-QkM%$j`$zIl+JBa"
    "nx=;06R|u(B2#0Q5#tgK0I0=b$K#B1+gUC}o2B%DTtm2=7ioi0buGKND8~`Sx<|S>lv?%3G^l0Y2wnj%g_vZCz!Uj~oc&{yhupW+"
    "G(<+O9L0??q|jl>k%1Vqb3HCPHY83+c8fwEBEl}L-fFkB_)OsIk-SV?sW=xPFsE&S;hh@h^ms~L67_-6`!jP5h+OrA#Zj(bNI!2$"
    ")VSntGY=hPTG%9$g*F|=dk{3=EU!c*LaazMz6K#Aviyic7!zCPNOck<=Oy_oM|+gHc?HQ0qhD1S6XVRMH{H6B7$A=TYK-Pw(22rf"
    "Wz(2^6h~nk8x^u>j1Wk1c$fzQ2D_+~No?WBqBLy<(cdK09MOXpved2`%X})QhgTFpU8m+JCJRIwroH0u%a@Kp)HQ6Du&hQm9AF&)"
    "?v9cGaRbCGh`?VqMXNw3LNO0C8?3e5ZDc&CVSpCYVVu;5y1^YL(z@h7&#4H}ZG$rXPG|TcF43{8hy1gq%NQ6(%}rycWlz}PV;6$q"
    "wq<WUXbA}7#9<Bn%+N=R^5;cu%J2=rSK3vj=@ObB?bDlu&uy*>N-xcy?}lsI%!-omEOuzP-lA&%xcPFM*QaItHu@$<zW%Y>xe`a0"
    "TDg_fPi(mIM8`8(HA>oHWP)EmGfB|!4SiMQ!_$Pj3JWw@B+rc*MLbuKv})lvShIoaZqc#^uabhVehAf1?>P1`4evqa3fz{#bsC~u"
    "W4&7oY__@V#QSgqr*Sy-_G82jk1(KU-5=)lW(@#57LXpM8I0XSfAv9KqdWKPkywLp`8Y#8<t5XSgGgY$=AL|ay0Dn<9QwBa3L?h="
    "QnC!8E_rPthCT{xH>J&iTc9dt^&PI1buE6ff0@wBiJ_$$Fl=83^aXHIXLbJ|@xl(}7~YR!-lW-v!^{$%x)fSrf(%(kKi{w$!Up!R"
    "ri2<Y_Qga9j#^u|8FM$f3!4-sNV*sWne;&FMkI;_L1`HpioB&bm!lRvQPk*{J2sfXgh{0XvP1yhYLJ+uuYNXD4z8F+mH9(JR2l10"
    "k8^pfrgTp@puBIMT<k7J>mzy}b~T6AObAbq$tIGtRaX&UX`GGtdf^Bp3q|L`Ts7yiy_MMi&_^zBjUWL|^9CtH0rdxTIRZ>eYUSi^"
    "uHxW|GUvUVwefjW2}na)#Y8y$a!vT0myccS0Q6da92SKy0++xm(am^FLwHVKv1SfO1DM^7tEQ5z-%4V<jzH&$7CnpID4OTp+#A<B"
    "`QOIm6}psh+}DTFm>{&jMD~2pd&yJ%HUIT*{9hEP<!QI4o5cQhF)8Yb5<{}6gvNV|2Eny47Xul{b+~EO1?kLi4G$w4SExJOR8%Ev"
    "D$3YVbl%?~-7}-tm4Wq#QmMGR5aV$QZ;v@Tj$s->o3FRHgb%bj@7LK!I7@IV(6YzUF9~Q1C(_D&f8E@!aBA{)z@&sg$4)f55hf*$"
    "v(uX>D)z?YM@;T(;>U)+9*@Et;UvF9O0I1v>oZbC?69)I7zjwzqOut{$R|ws>@cgXCP=ToQ*U9nc&%}=P4XWb5_{7|?VPq2Q2R8B"
    "9td0}n4jCJgEawy0A^Vp_&)UK%~UHaV&=!C%Gz{3&q!x<y3p1zEcWz>$c6VH3QXlZvAndgY0SwCGF_4cxlq^n;!mvo${kTE7#<N*"
    "gwY4-NH{J4CV3y%l&V1OBX7Bc){ugqOW6rdDs*IiV)B3n$h34=lrd5DVzOlff&;nb4S3EETDk(>S2ssN+L&bbAxPM5gfoX>cb+^W"
    "hA1L855$b95j>-klGIcm^CS3PMvQkc0i;&30DdGZWIR0rpH1<@iwrs&ov8d>Fc=EKuySi=YNo4u<Z*f%2{+c`iAmXbE)f11|1vaf"
    "JSXQC^q15fhtiqwA{K#q5wBy^5pPc5R||^||8YoSSiN?MBEe_!I=tMSXR7NkuJ_OlWxor^Klo??*yv=+Aty$<)@QWW6jsGom#LZ1"
    "9120`-k5S%2<VD%V{|WQq6as=C)?4{7Zb>ml}t?f2@*poMp)TZMa>gTzU~gsMsooq9iWti_3E!WN)~@^->UOJ^Tx)5Z^1vM-%Lsf"
    "{HYPNJe}l;?3$X(TvqH4X#T`gEWKctA+NqUb{|lw&u*MZf+?}OBM`EgE+`Zq=6{Fd;^GF#e$goQ>^PdhjjwpDgd)`S7*m@WGr|4m"
    "aBKiwewi+1Yn5bPQjX>lQc`qgCt1fJA;c5`#njxp4c+Afd7u+WsO*hOK~pjAFZKw4e58!;KQkN>z!o>EKo$|>`MWHaFi4M#7waYA"
    "P?($naoC1ON#vscmh6q$=lc!b>8FY0hMa~JB0n{BaYMmP$`(&RTsga-O>d0OGKS0o1J7?v?!UciSr7NeoVJU5XQT-Pp@I1GQO&r-"
    "nsL&(<tLt&EXyF9#bdX~T2s~s@9RxlWq3lfzskQV^Ua|C+4%qEXZ`&I1CT*Os*Xyl-We3nXp$QOKugyA4ChNC(<QuKu}K(CqKD%G"
    "4hvE94;pZLSr8`RnRDFzD*hs<;mj2WldzRKlw@h~45`-Y$Fbz~3H-JaapdaL(BOs~Iz?m16zFC}=PdvSbfa}stW8k(r7#YsHBNuV"
    "xSElLW|lo#E+Pn4mu0|7S={vUdj|QizMHkvi9V|?;ou`7>QQmv|3l->vp1q?7iu2-{>1@<{MM2wT0H8(S3q?hn?BUHZ>JggV=m|L"
    "4k!4n#W1|^=#mU*E)paSeGfnRFU*mNx=%6w@od+iPeH5A-kGYP@_3Gl%>eP6Ku1{{LjzG&J;pXyH%hQu|HDciL*Sm+<>AU<DsUo5"
    "hCBKFK)RKc_t%q+D8Fhev^lCiLLzYEqm3PC_{Gz<3^gf=@A+EpcBhghvYS`9SA-d@*dJ83p_Khhc4zx_t9_Bp4=r6xx@U;xeYd+n"
    "r@z)n-sEY~7%wS`i`u4kB+Mn5cuZ<0T}cV$bO^)1)&>$4`*AqKx@J*5b?Y6V)C&d^weMJ%v@8Sh0iEeA0#9{~<qrC<S=|sN;!G7K"
    "6HMyDK=)DJkyT0*9(^;S$xYW}QLg9vo|`*<K<gME@-?sS;FnD-+0<r*Jdoh+;=o#tf5oCa40tub;BK+T$mH47ww6#TRBX)81$j)r"
    "<n7i+8!|R35_Tz6tq>hE8T@XLOfw<!1mI9SfT-^D7zeB)XC|m;(04dVwowi86XQ^C6UxH1km^-eI=1Dt5mI9#<h=}!!v-NoveP42"
    ";xSv`CSB(T+RoWbgMnR+!u){t1o|L)3}b~u7EcqR_a~|DH^d1XOVE0Uun=(7s^EoU31tpS59k0<JqhK2Sd}voUL`f>GuGxvm6Agh"
    "3HB>a3Rh0C5lXf@z66}5i4EgcNF+)ID>+st?MZ+;m$og=wg{@&Pu$$!&q{Cr7lGV<F?PGq_rR@sSO-XHKJPuwPB*WRFr@HITSrQg"
    "Bh$T?weE6x4D~R`;#d#)(M_KY=~h%R0}UTKlHr`rJCfy2gvO1qC}(@z^&vlk`tfub=#z`kKhq(mxN%Sl8)x*bsn-H)aZ2}gGMQAN"
    "v?nMQeVRh4nt~?|CemG@d<GR>GShfZ!3Ap>^NUa-mxu{}@nZktA`F!{fNe$e@WX+;mjbjb4-?Y1ze1P*)(MgoL^xFdUlP#u7l6Ld"
    "CfGmP5(~tgqh<x#nW0{LB_+so*kH(>SX+o$K8DfKx|qL^iM!s!M>7bW<dmGI;gU{&9`{s?G~TTWTpX``$i%SnLb?Z#n8YbLcS}q|"
    "vWd(NSP`~7tA@6wWD3#ItG{m8!S}WI>7=^5qd{vY)GW+qN=&cYiSix3E@zO}%6a$tWy(zqi*gN!vbldkmZM3)qMZBc1fM(6Gfb28"
    "PO4k{Zb*c5-J}4_L>xR8Nwf5Pk)$SiFdrl5N)&6-^fTl#sN8QCHL(N<ZUj7BglMhRsy-{MQ_tuZF$*Qs8$DQm9%3wK2cDcYqcg=O"
    "Eg>y?Q@zZXs}3gZ0;(#;3=|d;_EwFokcTip&+Ung%Yl9ztr$uzwMIdBKoPon9A&i3I!qV(u7wo-A`URHRTmQ;0#6){Kjm$PBdK*<"
    "kES(_<EIr~XkwA_Y`Jr#Y?6ngTnxq1?}x^V+MsetLu=-9F(%Mk8yGMwuiLfhN0yAqVGaKnL-f=LUZPV4JeHT2-&e@x86Sc2=E)12"
    "V!qGuLB3>mYI=e?S8*?-MG!K?Y&jhJuNO9$YOrjJ$5l%9kEp27ng%r05kcTRbN1c}>lmU{ayVkJ6vD{iR7%$5aP~~(mjj;1bh2I("
    "${*~MIJ&&!gke^n@D>a0K^v1xLa99nTuJgH>hkQFFTB%K+kA1k;d}DK4g&9m-OO=@fh`drOC#B4rsUPvGk7A=TI&fKpM7e|2=})m"
    "E^gb$!DsTG_0H9;%+9Iex#5q=x~fo(&rU-)SNdKMao}NJP2D~VOS)wTmyeT{RvSw%Xy!rB<THVFV+dMX6E?iMO*T@J(bfZ>d&629"
    "k$T+?K4F?}9%JGsD>u9moV=nN9(G=J?LsO*CkQm-j%Wz@>M{9n8Mu|MJNlNfzQZg72gRQMnJmT3dKt2wpUV*sv4BOgCQia>G9*Q_"
    "a5{xYew)=Mo2b6YK?;2hdEd<D{dZksCjD4F9THuUCm<y1#*Km4*3c5~`ohf}rTGA<ebm&ZU}7C980UltnLV|fFDxlAo|hH{662#t"
    "0whfdXV;faE8gMIL}_2(uwHFfJll;+lUdm~n2US!A{7zh;9HVV_f;uIZ5vLfS3kps2bA*IB%<|%`7qC1&4-W&bX0DlEzJI5n1ysO"
    "*Iw>wq=={n*c67_mpL)v9Ha`vD0}(36ph<6vQr)p@sjm;M{S#jYBRj1vEIipZMvX~9X)5A?3JfsH*i{BbCyl`d01#}6tn<Migak0"
    "&`6x0Ex=Gn_Ri+?C;86oufu%fJoM$)e+ysc<<~zn0^#4%U;k+W9ru6z-@9E?a^8A|HAJ~M<MtiGCeZ0@d`gFBhz(JU(FhSi$~V!J"
    "c8o|6w!x_TVZv*Zj2U94pR3Q(5O@lrA?7tzocUe^UBYaHklsYn$n1`<8x_4^6R<U!)`Itq+!R^`_FhgiJb(o~qUoSNmo{-tLH24X"
    "Le9Y;3XHmO25O1g*u=jIYeuM>3br%i^I{qEP;r6ch&rj9P$Bx(38!Q?FR5|Uo6Dw={d5l!>X57ofIZDe9)|tonu1`?^bs;-4!cT`"
    "o<aWSXL3`vjhblFI{zXRJaw$6QYyDRc80A6<Er1POT}Dk!@U~d@n9xzl1eP4_3zX{vvd*7Pq+o5#{ZZB&A@<*kk1sa!t4Z&9-$<U"
    "z~7m?9^{_>N-B+wzpeoBVp&nXBcq1$!%%h<W^{>-_1Uo|WAZ|PL372iZp5b66t+9Qiy;I}Ab~(`k^!k4a-njHVK*{AjROB<#@Qw)"
    "A{`suR8-dsEl|H`=u5O5a9$7S-IOL?G9+6~m1_v{eNA2$XJTL*c-6R`tWyKp&ev%cycfXI?g+t>S{B+TNE?y}W3uaSWAyYWZ(?wa"
    "YcGLQdb9fRIzS8}{TgAwG|j?1>6Pd}X#p3g3h)Ey?NMT{q>f%kvSKzN_2rlNlKmBs+fm*p;jAd<4k6x6gU%@NV{W?YrS_vq_>U3a"
    "d16*3C=*T2X41=uN`nM0D`A1P04pAa<b-k;hcXF%m$+gKXxR+R$Y(gP>(H8LFCWa&e<`Ig$`oe2=csT7?fqus%wa0TNu=T$25CY5"
    "z<=4^7J=Y5gHZz*<%?Un<9;&BK$Q0eiM+9O&q+v&Jo&R%qH1kdxa|mx(Hl%cuv`bD4`zzTnVe}apgoNiGdcmMvBeI1Yqr@TfU&gu"
    "$a<54@1!YQ)NZp9U^3__zKhpgiC(EarHThfyc*L>sw+!n99FNhP_sl$E+rge5W!;9ibgV4a-!`Ln$Z%b+BG#G>FiIZH&~%StkpwG"
    "2hAbyx^F;5q~Bl&QW#+A1G8x(6X7-@;<Uw)3*n>_cu2EW$$T+G3vad~E=@Rk^bDAiB4aK>#W8n`ri6-?1GtYa;yEvFrGVN3sY(pl"
    "*-&3K2BVzqCHi!bJFxmqb^_)2P+?QkVG;SZ$SXZ5okaw3*rN*B9`#`X%M?cHVJ@fqj*}IY;l7EmPj)`~#!ckwW7~X(7ybI*LxQo}"
    "eK_`AzjnJTCjHk4P*NM0P1#*r68Yd;ocdoOn3QXq(7aaNhVvUTtBG!{e2=gcv1*<>ywd;OapXlp73#`A!CMXAW+^`>@$%6*)BB<3"
    "(OXJS_&eF*X!;Fkb&go8E$qv_OoFfBOO9<DYZXr3n;ayOF9<->lfkDZPZDSzqmKx=YD$^1s`AOc#{<WXI{U;HP)7j?Lv14lU;#oI"
    "r6pJa>7B=%&m=>J@Hnv9D~<3cgwwQw%3X%9d|^ROa%@O;TH>v>D2%2gv8<7*h^<?x>WWd9nHUM_mUs?M3BV6q^cu2`yEJ1+>{rDg"
    "V9*JBjf3PyC_|+EL;;2m`W$yrTG5P6xbxb^ba%wFnG;K0a3WC~fxLgf1EYOJdTyVjDY&R9T7Xj{6?Ms!A8{bhTzN#ck*Gbctq}uj"
    "3sK+}Wj!QO;emZH`Y@YmP-h{8fM4hC5%JuXvosKBX_GKB5qyf_WyT2oQw$!g=Z8;BJP^d&g#rVL9g;+x@)RZtTOUtUcRY%v>`^8H"
    "4M43{basW1NH*@cD$nrzWh2uNJ$!Az<VIG6yyVEwi#J2lc{<UQ@ebs7fq_{PVt`Mg!6K1j)OQ>P;4{w%bDG>*HU!qh=T)c!%hqzi"
    "aKG_FbcGTKzL%VjX3hENI9d_U1Vn65>{MBz<03sERC|T6P=;xr$i5lu2=^_Te7O0QkYsInH(@z!j=i@;1Z^m~o%<Dmt704}?<X2}"
    "pD`n;CGX=1l%j*iEBb#zM4&drE5aFu8+))+hQ`XN`dFz@?93g3^$Fka*T0U?Ly9<(c9SxFhPPq%D{Ehn0!20$j9rk)Zn;b%u)G;e"
    "d&w=xJKGx8>TEO*;_HD-rnB<d$YnY9-X#2|p!M{nFHH_bEKoCVR_SyD-w)>$=Hw9h?jF0nfl!dIQ_qz(E7SEyq6CX93*>-x%hoN<"
    "CYIXa%zUWM<54C$pc(-oL8IDHb%9=tEmxCd%&w-vE2KH4M<@w(6XX~XG%R#>bEB|++37)&cK+E%#JCP2zznX0xJ=?h6R3F{=JAri"
    "jE>VfP3CS0>jXM9>R;sOq3WwiiStZ-zic@T(od3YLM~ql2Mho>%&IDAw-U!ulJi<BMdk@W-{pjp4Q+l|%|P24+w==vYXBE}&m&@F"
    "^59~`#@_Ee6*&E}b{A+C)^IaMkQkcF5v#Fk17v2W7GbvL%boo0SEr+JD6fJK7z|0i4YZrh(c==W8VyF$GDB>I*{fk-E@<Q9U5=$}"
    "HM0+@nEd*G2Bz_7(}vn)P@5>aq|4jILQ}1Z2_qlsiA`R7tCD>3gb`s>+z{`>Q_0;lYOlhGZe*YQB6dl69d$%%s<BFUS+phOXw;qt"
    "9SCh89_^)y8r?oG%u<x2Zlp>Zj^pwXy;3`j&;*6eD5RCKb`7!0OTCjd$RuY=ASBHo!$-LpLI!tv1sOtalkoZvzhZlJGw=+d>PL$J"
    "1_XAWi+-^tMmQ$P7eacJbzueOsW&$6UM~_)!RVP3BF39@sV_6jw0FOH;YB%;c{DDIK-jHVX3grdi__Ec_lmM!cx7WaE78D{oXjMG"
    "B$!;NPI`hXpl*OB5C&RxWJ6^Vr4cWAiXk_Wwjf6c;PwxEg*^!@vA^_4to5OuL$|0dglhC=2rBkFW2%G57S=<J6qJzjPon!%DVRfo"
    "vrBR-3o}s!KXoGfpTvBGC4R;Y=p)owGbYia(d4CRnM_N}q(*L&(!5c45=9g9r+k!x={slL;%nxg&9}5NVW5VFAVy)Xe^MonIzfzP"
    "(Wr7Vp{@@<51PPtJg(st6;_9kfjG1P>*j<;^BCYQ`xRM|Plj_-o3~5k*b!wbx>95AkTynLMO-qFm~xG8LfDW6-6P^*aTQD^!$TTN"
    "G?&??;RlXOMi-eg47X^@s=}ilF{c4(Md=nXUC<6RbC$@fGSMXnG@!LX#VwV6eInDz-MSPntQc`D$a_Nl65|tCs%nZ^J<$p6l~X;e"
    "y&HSVXcw;*FE{5gqgGj$P^g6$Eu}SCEmB;nSv2k!{N2hS;Ns;)gm){)@W@_0h7@6Wg8urj+>Kax^hc!Uo7Kb{<!2M+O?Bp`{n1HJ"
    "x2E2=9K@jtHzqG4i{rPxo89h4{fVa%&Wu_qrF|j}d0dGyPl{?kyWMUe)8)e(15X;2Xgq~=b3-((41usD%6$6H+Qvn+Zw30@NijzD"
    "S>c>y2BRq=AW?brlT=z5xoX#~p)`jPPk!<dwo{<26CP1pFp)9)Z1xk(r>FQ{DC`k6fkH0s=y&P;=r}|L=c9356bV+}c=!V*i=QOI"
    "0-UT4<~&LG3|Q=ouT&8i5cCkZ5_vcPBMZ4gLJ~s&{A+^FDiI}sdR3Z38y`9xrtP^LAj(-K`zy302Vz;Gu}>%yIk|ukN|ekTR=0W1"
    "K{4#BAB6RDoMCMe*wVJ;_txHYy}cacye{x4NpP)XCkm08x6}Lhthq+RQ(w|S%2Z1xVlDE|0rVsa3Mn8@32(m!MGXB2EFbLhMKhb%"
    "2OE8uy%2+BgYFvaHUuu>^nok+O;ArhAB)bIeC@`?lYPsUGvE=8)0Kp?iw7pGqbaSao@PIH`P>Njp1gj$DC~UT4xp-7wNV%)L>CDj"
    "B)QxG>PHCo$o_z>fNL+N>0dl=d`NkS%?(Ep&e1(op@^eoHA!55&DHmY+~i#zLVsfc{mZnh$imkWjFv96Id)J~yg5cep?DJxHz?>r"
    "YKoTCNK?n%8{+315u<V&+DD%uXsdQKyBVwIhAAV5_>~AB(%7YLStX6FoBro(mODm%a@7KG#jH36jyE>8otPuiA*N>zzv93JXBw)z"
    "carK3wD&HW^E^alAz0mU*7t=>0^`P4@eKaPO&XIQ0Hs477{H+@#|m_`2~6R<&d-j5t#V`v_w`*S-a}O7#r`P<Ic3+2h}FAXaNa{G"
    "dGoSNz0k!dTEOM9pfMXh>eoyFZ8zT%d1j8es_{_N_{sk84sS~8XPdinNYrag2d;p*w~&bDT{`^f{;b7kBFqIKlY7_(;5qyt6pAhx"
    "=D+#Z$j1p)x3{n{L(IUCy*mzcylBpLw;_p*kCV+zBCOj%U*WCQ^8D>y7xVOoUHYPSocx6wg&;mqWvC*vf%yB7Xd(TB%KC{2FekFd"
    "J1lZ!hvSA(fZ>Zj!aygyEMj?nGwh*D_FI%9+ek%2zN|J#*#LMouS7vQUdJx3nf++@dNr7eMo5R~LoCOud~{s<aV-@gR+1Nz&qs*X"
    "OpU?Odj1#tv;r{gf?b#2OYA+fmkJk2-!Bszo1}9l$h73Np@O*wXe@uUckKAxk6xNPgM@|{SZ|tN!lWDpNA1lK(|zLs&lFB5fS!IO"
    "7HhZUy&ETPj4P!e+MZ3+<3d*y+4q=d7;vA3fgTaO-5r56pTEP_II>tEDj(w$s;Ept6iSr_Skf_`vnGW0s`G-~u=_5SyrE9x#m&M|"
    "Z-6L^lyUnk<{ef%_Y%Fmq5J+OK`G|;lK(!mG>2KSA$u?5HVmDtb(u9K1$>jtw`g{Kw!gtCn52GLyY;IaS#pu;6^G+@*)rD1jy7qU"
    "B*g&qf;^s3JP%1>J~->!o^W{=a??cgBIY@=jn_wryCX$&gJR^MgdOaLs6GZGTv~!lj-)g|k1<iLQ>Yj<0>T&#7>}fDeiNm!Z4YDO"
    "JXchBte~NGE+Z+Nq)PF`MT34FP3$CB5n{jr^^|Nx$j<IX7Dk~MV(;p@x!tk-&;AKe=AW1#<1w{P(yl-SIZekrcv@&y2`-tFp?O4f"
    "U{88=7ow%S`8i7Nn_qR3JOI;T>(b0E%WaIFpeKrVg6}aqO)`K?3<7SCFPc3vx6;ZAOE)^8zec$5M8R$La~gK2!z&UFEt}f#ilk$q"
    "MMzh|coavH5J73wIw%Arl$s0WuN$z)doM*E%8Iv-vX2OSeB2oR|JVQFCCxA-Y|#Rux~^>Y8bPwi#+8w8pwv|{@%*IBDmjW+@^cS$"
    "704W3MQAvPqY5ZEiGa{A)(>6?K7ve<%}$r_Je=&tWgGHE(ZwUwLBQ<kM4XMDn+x0&5o?i3rAVrzFmr*RvxpT&UVt+SUq_ONqJTG|"
    "%P0$`GRPqE!A&jVGOS=kM&q~~e2D9h){&INJPMUIV_hiKX`H8CW*J!u1(K_2dRi;EYn#<6jH?`C3dzZb9a369ACgG(K>i(lX+!3J"
    "Lm%uRN)UBVVL^pffaqVT@D6=1zeddgz!v~78r{Wu-2K*w%x7I621-;Ts!YmXc5&HRXx(Q!wXA(qjxYNW!Pcl$P^A#{{f_3eX090F"
    ";yBEX>Oqs;OFIa)hh=kA5T)2_&2&cl%0fOcIrASBL6iy$Ebayon;1DK<PNu?K`RO!7Wey!myOW{r^6gFtHJ|oor_h1nq_qf*rhNV"
    "1HTkbKF4_@8&qJ0-Yyp5uuj22!hu}hn-PW5FtPnGY4icb{EHuD9JNuOn%K1o-}#H~7T`XxylK>@_d0*u1`_04RpXxrIStZ_Rbp9w"
    "yVC>vm|A$Bjo~*&_2n_Zf5@{C5y&JYg#ph2T248{s>ssmB>ttg3ucSqvJ><_Y0`P<CuK2f?+b%-De<6{elKB3Lu<ScdWV@Z2aOEy"
    "LVm!`yvjmL4OTf^GZ9Wdn{R3Ze6joUgqOC#2!?>@`T>(BNuW}rS2CHXV1UyHQj);=`1+wJ6H8}msm)p%A0;(YaqhIygB^{tqaC@1"
    "48@7I0J~_sg|+yQ2IIj@==7*E2Ht<S4tQ2y=#+h?suw79Q4V^Y9urk$#wk3Tzro_IfIDRi27km*gP3q)7l8E*FBALWjdqnnW{hQZ"
    "(SyTK#_$`^_QTA{{4HoXY3t#)v?t?e0CSd^RG=c9o>C<;TV^$~qGkbm2q0hozz<ad!3>Ot*ZHC)k4vUsXB6-!qPsAgIoVC=lnpsI"
    "X2ap!)K4WIjzu+jlUOA#JBz-{P6)!-R(xUScq<r_Qsp`q1?<>R{Hn4yQmE!qf0ixxWmIep2MML1YQx9N(s}VIkj$Qx7hB%AYIxk}"
    "x_Z~f<n2c+M#?;y3<8x6(3Lxt^Q1eAwTUun<gcY4q}*f1(h^j=GyM;UGcpEJ2(xY1wZv0pO8%gOBuj`rOr#TZ3p$bEXCuIX_K9ra"
    "vM0X<Hs<2pTAbybdP-tl5L}@JNS!ryX#r-o%;leVo+yE}7=lw!P$Fq>^czjVyD&xhKS+N@5&_zWY^wANm$z}kPEto>OA1F&loQ&u"
    "gjHcd&YFwg%HEIYVZJpbCAa-em8fWsAq^meSB|eEQNiIq|9#x;#xkJ*)L8&wvA!w7(U(qGkGp^NJm6iDr2qINfduqp%jU1<&x5|)"
    "Cn|TqFr1Kp<AoGuJb=rLwktIFZV<A9a%#ADcldS)EP?iL6`eOQJEc9z@15fGNP)Ytq~<L2zUop~h$f28%Aj(TI2v3q1k1?gqXZ}C"
    "bEEUMW<8Ub%oPt;AW3rkyFoc7Ptz3-bw~~u`g1rs8UencGxW9FP5)eV3h51Q#cgvS_}{HW@c19{97h7kyGHL)CyXoF_LnjWKTA9K"
    "xM=Z-sU>B(NWI>PdVN4OioSpHidI_q6TCO)(K?ZY-wEn53Q(4qjUZ&aE1F!U7uTBF8H6J*-aWa$b~eJ=%!h><3Gc@+Sb?qlQfqu5"
    "Y{SfYlL82s^du4H9N(a4#WqE0rjfeGM^rV4H)o>Z!upST!2$sh_EQ4N>Da$Duh|heWvnA0dko`9s(cx(J=?IONrD~dH!NVf<d<%O"
    "Vwhm|g)@ULTo0{SE%Qc(=*be!Jb;1=oaD2azNwj8Viq0lh9PFsqtdE9fC*8udRKhXJ1us;hXk9dGRr_`s97jzL~bIZJSPA)cbr?M"
    "D+R46@qL(hSn4@$kS4U{Nepd*P?kyT#Jba%s-lFO;LkXZ;LCC5q<Lu62oB*noa^k&08=vasckXPYpPY443xqV<|)|QVDGnc*Av2*"
    "mX#n@GD(!fP3l_&q#1KY`5=Y6RMJ;$fmHzzLB6qc{xEVc2(gi;Ix>z>bJ1t)$qq5c)B;+3C#=yAC=}hGQ>O7}0p}|mp)k6dD2m5n"
    "Ch&7ASWvnFm4wvsBr>(+f9XYkSGm~KiykQAcs6$GA&{C6fsj60b7F3S2$e_>v6Yq!lQR^GSX)Yn65I~c6191MMMMJ)8GO?w%-%rH"
    "Wl`C~pPPIaH2LYBgVPPNqNSu_$SB%KI2i5*pkN$eDl8F`GPt#5m_6kJn48Kp$fsAQiUmU^A<UVj9rb78^Y|2n7eWd+%?JrUXW|Xg"
    "fnbAaHI&AuU=MSvASo#*F{iE>;rKJ8pwqkQ7*b#$WY#T3nxU41fmHbkR*I*tO)C!h3{Pa@Zw8Z7%iP&Xpc9d{oUPo{jm3picmhy>"
    "ONoc_I`;+#L{0@18d-y3lZ2uaNktqYTm5dcWc4>ji))Mgk#r)Z&@^93PL1>HHau#7<<J+<679Q}?{Fco$a*@V@#U|S23f@yq*%`6"
    "W)T#`ar5<4)>Sm8LW+^forXx`L^erOA$42Zqu3tUni8pUx11LU0_|HYAgR#0Ar^v4rfNLHKi`KwLrR#^_7t)w^7g35Li@R%CdMMN"
    "(m1gfsbZnC(uC(~*)2cK4g}z9uI3KI>n+3yCe2a`swzXtXQTP-LG8LW&iZRMlHw7^`EYFg{ni)Z=y^xFZ}dQ?vc<+xhqu`h%iR`9"
    "yxa&ZkIHzNZM%K%u+1uSu^MQkvVb@aMkWvYapZ}F5_E#+PaA$hK;B94+nU_xhvAt7E9e#w^(~t83`|NM<_=^MvAZus+m|WXJ#fsv"
    "gyau^HgEw3WeXQ6?aEW`r9PpF8ouJFB^v(cETF&(E?2fZJcMgElKS8vt)d)(K0zIiVsE4n<h*k0!BGm{)Qb5x$vnnQD)nWn$0Lpx"
    "`*$PI;MfB()<TvHPO1AiMajMFb7*j%Rde>(<J~+o>@qY`m{NA3$#x}C0?f-7dt_;&DkJuZaCzvON%)btyhR4jy8B~dM;lVEp2n{j"
    "$Iw1EL?(7=-{+_+OzN#Lvf-&;G5JA|URb^a5XnYKPJaY&uqtz=whzjiM#Et6GYUgySc*c(lP(QhypYc2S{l?~L~?P5id=XQpCRV$"
    "zR}#CzMGKmAomUR>to*Se*O0e4k!Nu1}FdX7;Y=APtdx5xLq=r8$r~N5F%r~FnINGK~5`C08#9d+OBC^dsC1hldd!};um-P&$&U&"
    "ezl?DVwHo9=TB1%jw7oGIt<Rq?^3V7rSC);qdg?Su4v65E<q~vBROpeR_uo=mp)mgZ;l#A5d9*c3#ye$N_#g-)U@PpNN8436F3}P"
    "BCY(86i2-rR<KT=!W)Haxi!#;4VQq&gSRPl6)g6^*eiAAw4X@PZF}iGzZ~iyN%$mSQ9xVsTXYMb*wGQ06+1GGYS>({@&~K0U_V?("
    "#o3gml#vtVdI1f2QMgSTXR^;msuY9i1<4EeC6{t;<1>h=y^w0<yA%tEC`6;4$#l1_l^D6g_QR9CkiHs{rCn3TcRXKa_HN?&NV}Ys"
    "1&w!`tKAOeBTAMJOlo%5QcnReX54*XqHhUILGT{ftyDZf@2DhbFXQgvL&1x1qsW^n`(s&7aR|g`2OGr8#Lx-eW+{DijF9i_QrOvx"
    "wRT!e^dzifwabMnxUFe;Bl##v)c|5lL{@o`37^H9fWSE3GmJ?tn3M7>QVxX)P53TKc~F9QL6k8$00DuTaM98$_wo`x(to}3{pg0f"
    "j5k7FO+)W?isO4M+e<iM7cg&Ea=6};nqE#|jviE5g)+Qf2lb*$p<9mjLiCzG__Ksr_Lk#@WP$e4z>}z--2+4CnZ*NHzzC>)KcM91"
    "^^NSl@Kh$bicBQ-5e9m-s{@ZXGxOw5F*yOb<54oszi4l}HYzQGybDDb90;>%j-Az4cLLfbstxEBnzI||H;GnVib)lo;IIF>Wi3^D"
    "<{__Nh!^xjgj~`K5$-SkLzr`L76+Fsynvsxc{4+#2Vx+0%3QQ-nn{w_sNvAepl&$$Q=zg7XKyWkXDm((1VX|<_B^Y}8oDm-CYtE`"
    "gJ7E6cQ~oh&<oEFuP^3aIE^0<+Qmbay&<V>1}2ZjZjHMO0e9{FXY2UhS@`16Zw2PN1_A~@`+#*lfz?Q~LOvgnC9szS)F)gtJ&y<k"
    "tM#TsiCXO3h`6f6FB|CLRsIZrAywJ+YWAJ^#;svgiU<CN4>6B!i5@iPIoimXsAoo~Rd1YU^q%m$z&&*Ax|n)s2oRwxtEjR5Y3~a0"
    "jBIMEM&5IziJ$2^_e0`VH&?c%wfimeJ6Gu%-?7^Y4{2k5zdK$(oad5h9;Qm+E|?n_!K$4-P)@P|qHV3k2~iwms=WMS)br`g$rBt2"
    "miG3`ea#*aOy-cQH^-S@eAaW#!fu9fbxpKdlHU0#!d<;`4K;i)us(*bO^A}FXCmSpEvA8@Q7%Tz5t1&v^=%@8DRt!_ax(ql*;7Ho"
    "qVm$ez%uHoc9pe_gXEX3(d6J%mu?u<eXagwiLad1H6@>EjH&AmPml{almJ(0QbSN8_BTSV3i2Lu@LC)K{8RRc|9q|KKN$78i#0_P"
    "%PYT8hJ7TAC}GY13jUTV^#eY##bH^ui+2VIdI!z(?WPp$(whu2FNqQh+(RwjweK4<8ob@`_hBtkqLX%5<LB_y?B<Tq*gfk<ETAO3"
    "q%-j~x`@-qn$R-L#S*A~Hq3rgqya)XKr|=BUv}(zyUN(O=i+gL<beJ~rhI3vu_+>E0T|(}(%pveZTM{}01Utd^Stb;hH>EzXb%5)"
    "_}0d5I&Snad@W(CoQ!uNPr>C@a7GL?&qbIT)o2qR`OK#@0~~?3qjZej&&q-e{@Ot{jt}z3gFBru15;u8*hsJ&2jb23qrNc$?wyZY"
    "2foD_3vm0efJbiZP(S?52T(c2y1Z^8bS;Dt;05!j`VA%kc<7uW`=L_{%)ThycMQ)6rU2f9e-+Lrk(N;5TcA6*nwn|0Px=?U)4xz_"
    "x#VX+$;EtJc=wxLuW_R;!ncek$zKoLZ=eW=k+8Hox<7o+zxj5P;z<<&S3hv6p8LGT-5Tt^4Yhql7Al8Ar-#0Q7C_;TUI#!i-zM$A"
    "X^GYOtzGr;aukO5XJi0UMoYZ#X?8Ag?}ocwnORfjKd~GNTyr{=wb(V;EV@e@zNvkKA#Scv;v4z4(>|PRlZRzI>r9i#QdTJza)ncg"
    "p&Yclbk!%f;4H(l?Rj`Lgt7F?%QC`IazJ*M2c1z5n?w2v_p$<>*div04q!XFyCXL6$3QSCkC-z-XvOWeoH2#GjdBPcfUG$&Ndqzz"
    "?jYDlGkkzy*tk0k4f|p(nxSuOVtQDc;*1IfHXkq=6@c}e(5)T@et}Wyg}}|QJsZAR>k+Dc@Cz26m<VK%aifG2>(+Xl&hPq_5F6-M"
    "@mHOMi{VuFFN_YqZhq8e!DP=<DG<8bGjFC)Pv>&z?0Xadr!U+ut`g`u4H~Y#&in{?KOpfud_r68La$6NXn9qSTnOP&ny7c9S$n@g"
    "L(i+c??aNfp{CJ}c!JZ0O&n5V@T!KGOHD%~#Ipx81g>v@Ax}h+j(i@kYA2YoFz<~UD4+a;2kQ^waAiEUJM_yAB;mS%v_7xJe=_ui"
    "`+X~AgNDs|2!Ynw3})i>6b=S@7P7(ufb_lrZ~s=RRS+(@!Aun3WK@Hj0Om%YOGt_V*-H@)QuKfK7$=f?S&IYB#AN@?uht?=m8X+4"
    "h}Ho`fCU~wm;ovWKv?i|;}_ZIz$t9+J<gX0;l1Z@C-)(F5x`n0#Wj3tIN{g>iomvaYOsl+kFVsf$^H{*tiop7nCUEo^Sx|mUbU7O"
    ">oJPJ!=#*(Zqz~H(Iw%M+b&*80Tc{)Tl}4&MUxO)?#YuE_%v=UG|{S|IdVhr{vloo>Ksxz+rP?vMkOW_fK^LGf%O^B4j!V~bV*2s"
    "&OLVx8b%mDop{tt3JBR*;Xdzm<Yz6@KhVUqN^>Ul8mci^X9nKa794p@-MPH-^UU)uzs*eEvHxdV>snUf@|9kOU~$w@kL(jowd%Uy"
    "`DQ#~#6lP8fsl`$j}tTDy|P};%D}8)Dlm@ER$%~;;=ZIaY+lPh?P}3leMI40VrF$PPxKr!I;ojBpcBiSOCx`ZGSarVr!mqSZKRbg"
    "&&&WoGpnXemEny5kRi-14~!c+NqZtTl%pS&c`Dk^Is#<*rPBZp2y4yt%FX9+B9GB4niqUyk=Tk6fWrmqhz(Q4;_i(toTS5G8i%2l"
    "sC-yEJjW&~%Q6>C!zrH>%T*T>#*0{x=~t<BmZ4nKb%DUfZ_IUeQ}G7CYu+r;bKzm2D}aYF#kHC%sM}${5pvVUq!p7aAZK;&rwe5i"
    "rA32!Q9fuW69=gm1EOGAQNG+J-|+{btj+Fzi1kWgH~5`H3l_kY5@uoiT6=Se8Zy7h28IT{tEH0-)AC$@%d~5fm^hdu7w=B?wHQ5N"
    "ynPnm>}Frpt|h-K84c;wC3+~PzS50F0NJ?k<#13~>V#~loU}A-tzc5=CM&3#`&!uBKii?@r-@3<jPGbG<kO5`ql9u)(!>K63`XoZ"
    "Mg)j~e3SkU4Tbn6C=2AjDc{;~$)Ns$KBR8bs}*UCIFL$fpM({23p&|2KB5*{)61ij&S|6(O|1)Oto^htJFg$}sm#pqYy4vfN`2gG"
    "_}W!tBqRj2u2f1Go*PzF=9NOEbI5#n|M_1<4l`BmZhFMG8_5Zb4zl<_7KVI1t?)HVrgUK|8Ss8UDC8~Ed)_#xAIg@09UC05{kf%j"
    "UTuMt)U(v{ZeG`0lnxN?2z!?+E<~_%L!$`;OdE6=30+30H6Y3z@vnphxf4|RM8ovB6BOtkdQR8b$<ef%2;a0ua*TswExJO9i&MaY"
    "nH)e)n0Sj6WAi}bN6D8jI!n-}2Zt(qawMhTX~^7!ET=d6ecYv8b5^jxVtr-haNun(6-!)fkg)iMa}a1bF?zhJiNf9qs2#VMeAi87"
    "NqDUJx^jK<@QzljzOwCfR5)+qDfyvtV7&1==u9U5VPSLTR>c;>n#;qn6DSY(h4CA67wtEtA2Q%6Qi=8h%btWbJbXbutH2D=eR15("
    "p+1L2-Y@f77MtB78g6acO|?Wlmd`%+2hf#5`}!wLb)Y;F11yJ71HGo&R&6GXu)a8R%Ep=9rzlsS6QxW{?yH7ahKs)dfl!$L)Q^hF"
    "vuL)|5E37vU=}4B!%1|9{R`i060jOXu7_DYCgJTvQ9!n02u0KC+lCIdtSR;lR_Z$la`Zi7x)^?!T)?oT@uw!N-Vx=}>#zT~d;Rra"
    "!jFFa1GJp18HpeKO448d+3(U{|JDO$G*0Y+Y+9W>3yD1H0I$4FjQl#FK>%M)%CrZCS1Z&Gu{dSHBVg+{lwa|9CR#Xuw9w+sCU%vw"
    "&xkb)!Gw!^*iij}EiucIy{Z263Yk=U37LJ*-q+Pmo5a3L%cupcY)!6C*D%Lo)}s)UsT~WaZ{-rcte>sgt809>?N9Hkfnocw4q1r$"
    "OOym~{;u&wP0Yxo21Is^&YjS%v6fQQ3$K^{)|LIqhHcjCvkvbRd!-1z;ozQ^CM-6*wr=MwjZ)JBfBb7yT|HEd@Sk?wxt-|aXos>j"
    "_SRD~o0_xU_Dcs%%$k)&hvR?J`K|xPZi4j*Hh0SI62@%;m3Isn7<wrEa#dJNC2g_Z=!L{Dd|yGa{4FB=(a{R0+0v9tV;)KU9!_%N"
    "UCB9G;a7_(SsqG$#2988I1;mJzOnmPSLnny;39JJ3fK=LG4r)_&|#IG%YJRvWsMkzNV;nOWphVp=_XH4u7Q`<6n$NB(8l(Di&-16"
    "DE6?hD(As+F7<GS#w+J#?}d9Q8^*chb%gYVwM9yqv$kYbgo-@LA93xXXFHZgBrrj4X*jcMV)=jSZR(L*QFIfZh`n!rYlu8POzIGG"
    "<%Gl0)hb@tS;e6fyXEg{EV6U=G1siXbC%;FBMxWRIO<ekbB&GwJqj(BpH`=5{)p6vMt+sGPHOU}4{YA&C%ntjnT!2b^t^fBRb^;s"
    "5i?}XS?<f7*@M%2Wh!)REt$2f>;;7d7d)O_438m2uw4jpW87h|!n7(FcOs;TAiYh7`0KB#UR9^A>}3@!hJ{I&lb-FrItJATX_{Jc"
    "tH;HDdZ?p7VYEZsw^`-S;p;D5<Ja%yk3~Pm-B2*;E1sHewYsCZbIf;7>Y4h1e>*oL6aK`G{RDQ4!>G)i^_pdm;OlV~QS?*H=kq46"
    "i36qvP=(O_Yo_IQHtCKv(R<`M%y+C<Qfme~R|7Uhv2kr3C{sxCo9}IBprfoDMV$iXL<~E<o&|H)>{Cgw6bo5yazJKc_;gWR&abdZ"
    "HaR?6mE4*!oj#rTju-kTq@Sf`(<cr~SivD^GNWWrWEUv}v+-0yz2T7@IDLG?df1i>9|Q|Hkts?x`ZK2}8~!|V-#}ZAhOk_%6{1V0"
    "0Q|W*Pa7+~ZzN&j9MJ_~A;tRewYBiMUaHsvSYgzvtpzb-alsP|tz5036EyKSU(p>z7q2mQQ+jepXO`8;J;reyN0Z{Yo%Bie1%zVB"
    "dD1IRZQHckBgpQwe*vUX*s`J&xE4ml@F<tlHFij@tjv<MQ_UTUP3>#QVSo-E;{S7q2nX|pvmWc^PjOb3bJ>R?QB`>yi@iaUg7=?k"
    ")Kp3chN3W@{cjj)U{(eO8}~lSJ0?WK%%LUUC%37E!gt*W3xsq+gFKbeC}b2Fi6Kx^=1P<>V;TjPnqvqKOOvkV;Zhi*o}WRNNQ78q"
    "Vn0xvG}Cs|7MdUN>?cw&>^kdx*$~MpgF72%uomH$DmY7B#v~!5xkXV6>blsW4E#>0u+_iFhr2Eirbg+bgNzU-$~YNy8W7}hJ}dm#"
    "cwhgk?%jDaI*DmjEVY@)Xkeb?$}++|nyU+L{SUg<*dSPE+{JopIwRj?xfpI+9|d&lN0j{=rO>W#fg(eyUZ4@H>DOX}f*`*Rl-1fy"
    "7=u`~+esBCW@O&r02*V?pkZJ+t#wzU5}zmL%vm_9oSfIOw{6Q#A3dx`W~<Ccaa(w;43qHFdFYn0R{&T=r=my)U%eQsB`^1~s+RFq"
    "?49z}scYJ&zD>9bc6PEeVU0V_jNs+7RPS>b^ap}kFP8i)ry-gf(X234+I7)$ufTp&f!Zceb#>G^Oc4WUwGr(#7>p7^?~}FvVksAE"
    "LiD&|1(W)CNVPRXh;TW~oF0kf_TV;D+?MG!2B>|KPJZ|Dz^Aj*`VG?6ZKZDSc3xP$Q!6x=7&Wuxr|Qe23>yv@t8hm(ws|>*XASiT"
    "wP;}aK$#QaR_B4@iJesCdN>%TY-hx@nbrZ*YC2%u2t*q>O`ph3d2v+xTJgSFFGL+6f+&%Rn|~n|z=nR(;&4$gVR6_?UI<!t<()8c"
    "w((FqqQ8UsYS_g}Dpyj0`M|5(=s)}=d@f|;r9j)0oy$7!^yI3bu^FK4LaAEiwqM>n5qxX}>kT!PgcYDTi2@|ta^KQ8i5OdHmsS)S"
    "vhiPuQAm%W6$gkNUWxQ|8V%xjrc_>7Gw2&oPnwXrF=l$H{IjBf4-caiETSg6(WTi3@+F)#aVTnRyE%F(I@p#v`dg7bf!u1@ave2!"
    "2#de`G>LE^-)iy?KE-i@x?MQ=2Ebrpmq3&6i3+NC<OA#z)r22pVm0w#DZ5Zy4WQn9@_QicUPH8YG>JgL0ku}zK9jO7PI3rlJ%|z5"
    "BLG+zLN)>li;P%o_!k5`HQZ_SsKdCyYv4t_8;CP)$zKwBJQemVpF5CyLh;{{MNQZZNFET|iY+2`iDF;Knnl26NJUv4qcsiB#ezz4"
    "sI`=SC9{y?s8X)RDZp=CQ~KG77Y&3Xm`+04QGBWtfEfmPJDENc9!r`Sc8{n_eI*FAMCFNk(~e+cQ-(_9Tg#4_imA?g2T8Eg#}st%"
    "p^uo<*CXbBPccIjqbYjRY~!>-`cfz*m8muuV}cP1U+BpJYUn~wfOiN*EwvORm=Fr0OV|Ni=?ilOPA=i=3r<ib5+xxx5Bxd#gq~;6"
    "<>aV98PlJ{?WNxk3J*sK*@+J^JZZ6*>V%|S3faSg7oOk`Vot5_E#~bo*kO18C-Mv{!kS$4YN?LI^)#a-#S@bO*CA9<&>Be(XkXF8"
    "T0*r;!`s}-2Z;UxsLl_D#f4D#sc3+$=y{{{@$u6Om&p~TB5qjJJa_q`y*-yrDQvEM5cm{6R=%Zi#qb6dxn*fTSpx;jKo8RMA8)r^"
    ">^;Z};k4sXMDh%rO8MM@kCoO4kI`If9q$j<_p+11Cv9fJi%>0!)uxYAogNOf(uB)?*Y5$J=`M09zUbpha%p-o;Z0&nS8Gn%yi%4("
    "!%Yy2fUpBIftGCPxJ9#@&O6b>;x)!CUOX$;nON$(RI*Is&-VP27i=Pf!WU3DaJNH@r!B>;5m20JtD`h;iS;mWza#dU%O7m$8FSG`"
    "sqom522$>dE1?yFNB43wSyuo?g*sAjczsd0&e*gtLi+dcZo3(%@j9jl_pox?dJ#TyRI?_yx+0!?2D$2UAy-9@T63l)Mt1jQM9SSG"
    "0?KJh5?0CFH@n^Uk=}qH?vXRm=$|?emJ`Zrr8qz$-GGa;qH~_z;|U`G)7_A8jqgok#~>r%+!<!?p>YiqXqiVYph@|38*9BVFYJum"
    "H=d)isd%loP8B5{1IMB4^vhUVF4NspBaZ2ij3z=-(nY_KnluBay?gW~lit$DQpW*>G$e`x8GYj<kCsG1@<8^Fn80t$iKzX>^@~Rd"
    "vky?dTe|+r!|Dvh8*D5Xo3;zN=>lST$WOtS`#|iwl@DsxLidKu?NG=@Ln6@V1*V((QfO|-lpkl;m*z{<p#&YE%T1)<H(wOW?~*dy"
    ";lIEBAwmvi641!=oOis@>n7)$m&t+JKQw=RM8+xpg=Vs7LnYAE0|IFG3V|~pHs0*OQ1kSO%A0URvgd{@hSD0d-ph;5ri=!ASZT}|"
    "=L&RcOOq0r<a%F|bnu(4KtfrgK`NZngFY^7k`U05Q{&5NDSbH7!oxD8+d5;p*)1P0#|w=V%E1}9Q1aFxH<J8xMfU@$SL-H#kFn5U"
    "C3q`Bc(|)f60V5%c;H?S3#UP+wPfQfX;|ZuLy{TNNWa_v`XA8#A3QZ{no0x;bjk)L8-R8<lnr5hdKjZnstgPlDR|TS)f6g4-?XO6"
    "k*Trqz-EggeejW|zy2{aWaB9)nnbvnE-e1Z=v&xj=AbsqD4+(@EIkeog(8X3caMsGmVnM-Ez(pCYTQpI@@5@>SSvH$>T{?aCvu`G"
    "cZ+KYsR02|`;eJlpbACj-MNE)I~^fBkN*s2@BDICWlwU%LyB=G*a5d2Ip_h#$BVr)-T-U|tm!@)O)dupVZ~D^r8hit<$jsyTjOO#"
    "2GD*WER2E5eMsP-_Z_mAaOlH1>)z7U7SZ6FTh4{zGcx`L3FR=+IEy_Goe)hvp9h|j9$AKCevZ<1qE+t1w5O1L2(_r;q-KwZ_dy3Y"
    "2>Q@=JcJJEtBe*idM2`3&JtPvC~0Cs`nZZ1+)U~EU0`dH`RJZ!8C;>2xfij$;zomN%DAffLWec0DAkT9e<eUhQVnN_2C@@LC&pGz"
    "kUDN4EE0`42HBmnH9?5PT}082fC>fXzKlK#VGCZ8C;SxFte;Qeq>F|zc<0h0F=~5=qmWzJ<L8oyAIwVKEcM8Q9;Mhl$+D=DTo*1b"
    "{NAe{wbQ7Fi{AXI#!3gUf~Pt;pOdF}!a<B=ZBk7<A?Mzat3iVkWWur+zB9bKd-MX67Y4{pPzmElLH1oA`if`>r4eZ14V=c%edk*Z"
    "ABd!iJWO%qwxPov6w8Nb4Lnj01L3C*pScIMs9ij%oDsLcD<OMxj0*F#sd|}@wC!wZA%%XHvI1I!hr)BFis1!`NccZgt<k<H=9)<="
    "C^BCEB`NbnS~MwDP0}wCh#$(WW&8DQR|qbq5gf&!eVME4xC5DTBOSw>?6fL?Z}m@*1dSU?q`eFo(_{%3NR9B{lA})wlM9rptuuX+"
    "OH;}^fZ#d^+-}`naabx>$-wsGmel<WcN3Xoqg0?*G1G}*$6rx3dNTv!C2-3x2zn%C$Udg>*${|gCD`E@lhcl-kbfQuqk{RgfGZ>E"
    "4J7+fXcwi$xglkXS$aoQf2g)O&u=R72st(iwFmN_Ni4N?<0NV7^vf6JGAElHT*k;4#OVz=3qHc^TWhs~ltL}9$nfdkqH@bXL+5!$"
    "xf5(~)F9XpXbueJZIbwK5w+;EdO+upT4Fq2aTp^~hd^CQ;=%Q{x6)t#sxR=O_qCyRR7>QHojhues*$2rTIVH^WU?5bcZIn$cBTTK"
    "Fk{Gm{a<LQxaiFYNl4^%y|O4in&LN*XYM$LF3mJKssViS?>Uk%fP&v-ycB9ZD1=ZBit!p_a8RldBfcGiReBA@=|veH4z^E(yAWGX"
    "<(FCKq@6j14!o~jl2gCMnB~IE*fDM{a0u4VxjUqmiBIjCGlaKt!e9MhzCXRW$*b!u2P7Q6mE<}0Ok0Z9<M5?+G<8OXlGOtmr@M{O"
    "ht71>-?QnyQG$FPB#Zds@fEnkxl71%4rj}^EEx6|GYrXTG1MVOnLSi^>uvsm{C{e?u%=N_;U17$kUL!$#keOj6HOTf`xh*8B;8+v"
    "qS0Rj1!Com`x6aW0YH<C368UnAz8*bpJiucA}{DzHRoA)6Fzk`q%x&{JijI3W(PM85&kaBZN0k#rgI9FLCqFGW*z+3Q0Ex>4SPo|"
    "SE>eBMcw+dGWq7*LzE~a0nke^KTez{E+$X(Mo7}@#ov1_t+TpEd0(s8hYl;Q#L=d=wOku8G5)xblT0zU)PZc-3gCZpCN0orgD5Xl"
    "6-<w^l2TL~JuxTB)0->OAfphiW*qb8?-|Z8W-Zt7K;Q=iC1)ThLk!NpQ3_-PwCXKr6=qPfB*z|OOHuMN(!san+{AM{gh%sJQ^h)<"
    "Poj_<il(W&-S8-!JF_oh;!?)}c~Np`DJ+N$^aatvQd0XnV>{DD``q-%3JVV&@%iFZo6L9+=?qJ>&e9qASEZlcVHEX9ti#bZ?2Wc&"
    "`&XGJt||tu?VjZ+6lP0>14{f>kl-32tt5FCX8y#?)x7efbiPb+REospTXC+Ab_<=^8ceCAbTZ%ZRg_}zXeEHAH&I8k$dUhn9Ob;c"
    "ccR-R4Jj!X)XMXLp_erj8YFk75-)ctj39@wM4Q)NoB!XLNd?WIztt$F2En4h&_=m8`9q$S98e-4{Cmrk0trGwL+htLC#=_M^xP;G"
    "2Bj<J4knwXN<&V+fB-OQU`|1)nCLfbgw0MhD=9o7ycDXN^V<cr2-^D_(dPY{heO+)w)6+7gRx6F^w2FqI~C0=1Tr=(2v=9SDl6fT"
    "GNI9i1n!In>CyCUCu0>P(KB1u!OQmZw$GY{EELgVl-JrIg*H0fH;D?9uxj9XVzzf!u^r85nJ<KhTM+M8#LnP>yqm4My#;9F4MM?~"
    "vP=L{;s9okBixKwRDnnZxlzA+{aQ6SkOU}UB^DYAO_+?fhU8JBnVxyfTk_+jB!41y@jZu4BlN2gv2JLTMMC7?|8H4mv*fszBxmq9"
    "vu^iGf+R?y2m%}cOeVQ(lWdlH1@*E=W-^VnG?IE|dKP7Od*}8e%$w+Z?r}io)ut+|GLr;>bK*pJc({kJ2$NmsO3x(pS73zRr~EgS"
    "Ll*|Frg1D;J!!;L)`Eh@dwZ9sdyn5=Q-V_31JfWJNBVb_QF00i<L`7{SWPc{=xVwdq|RafB?%1QbjFr_!a#i<DnY90$X?uvXV=)7"
    "&D*iQATy)r9zJc5>uL+6uX~@~qd1DjeWmJfkS>8yRGBAKwkSXwH&$R|8RfMZC-0`W?77)HFA-HAxDylbRjF1>UCh6yH@OS2#d8eV"
    "_4N&P%P<G`#SXRzuR}#HomsW_*t*=MbzF+v;T*o6^3}HcaN=I&Y6-zv=B465-DdQ9XD3On_j@NJY8@Vj%Bf4lH}3C{h3QpLH{C||"
    "X_ZzYa9VoD^|ksa1(cNa0ZB3XZQ}U!mD@%u<3oF?Qh2nR#im!fYH+m+qvg?ZUlwvp*@gwo4CWK~uhJdcp4_WI&B&GBJ)=SOq1Pf$"
    "PZg{RGzMr~&@b0uC^37+>21~zxka<(JvH5``P1N4X#M7wH4pkr2Duh7%*;lq3XNpUQmB%sy~0x;rNv69&tM!#b%U+4w|t&u+J~h{"
    "E@PR!q}sX)eaNNd@^%0W`t;$NX>8}sR*va$+lZQP-OIsdZbMczJG3MU@sOnuHbg|8a3+hh7jGi>hvkF<df`B>?qO-eJ>X0B6C6Qy"
    "k{_|G;DtNb%yAe>`CD6~YREzw6eus=o|XdPmTYlmLIxEV8<t5pcj~6KHjyOl?Ic-epDF{y4xVpYUDw-aTvSeei+Wdw=%(p^cPn2@"
    "FtLMUC}Dbvzp~X#jh0Kw{qgyd!Q^`c^KatgrTbv9kZ!1F@7t6MG1?n$W<`z;SJ8u}s+5OYT4O5Jtb;;z=%k&F<)s{3nmAGcX1U-*"
    "v7uQ}shz7=C5cZ3l_t@khUS#sh)t??Tf)@f){$LVS$}t9+35nVvfW#^%)zc5St1ianT<o`&@r6m6ex^J({1kK9lk&Xl4M)krez4_"
    "a_h29PF;)kY7t%wG!5zkt8g2&3NJk<nV@SSR7RCWJ1r--mS=$zM{1$})fv=3r-GY!;sdVd1ch74=PW~x&>4+v&uT&egAe2<_hLP*"
    "LFqWxO6=C3vk<P_3@7n<l#ea@joJrG)NiuYy_?|6ZFXY%Np`&luiLIrTcotSQf12V6of^&?HY;vr^UKVsb=ZSPgsObEYaS<6DY9B"
    "i>6V3Ng!JMurR)$jGOh{?CJ~$UeBTSWi&d4RT=4`;gS8AOYJ4MRAg7Ydub-I@75a48`TBSM^H~AEYLbw7gk+t!%k)XKurVb4Pq{6"
    "v+JC+26)O33@qnA{xKa||MAa%Kh9>SR5q0-#LpT#iW6GSbxH}lk6L0A^x9S*Skeh3UDz*E<`O9=h7edYbszz`KhXR-*q`m~>Bt%o"
    "T+O<WdXcYqoBNg~iBt&s<m6gXlif!r!*lf@H?Bm&_e`-2O*l>DXQZ4F{g>$=QH5(^$^vJKcN3K`w_6zguJ@k36W^@cnKH5X@edi3"
    "BUP78UrGf^tNvZHiM*&e1#DX9WR15Ojlub`FSEMivp;h#Yg^JVS6qY)dYw)EcnCR@dLntE-Hehf;}QM%ui+285RN;B$#J@y-#>6T"
    "BcGA>7V_-Tvm1hpyL4qbD8S-SLuny@PuU8o&670+lrT$4Qmcr1r8=iPqKNxOVC@v`79RD7KqB8}7lum-pjnDliruSQIyVhVk$|Qk"
    "fNkN|*@?5z0708o9K!eWJ-ygLeNia{Rwg~*!56irkK>gs$O`C@kmFSM_nJS^rta0MD<J<%xweqSx&+2tHUqzED&-sbCXttCWP3Ge"
    "cxQDlE~5lBmIJ2-1<8l4Yp-}7EDRIY<EurdG9*cVJLx`L$IRx~bzNb4$MT4ZC|*2qTyNE(&&AiWZ`2iA>|86M_$PJ{mfY!{JdP}M"
    "YIDdb(ncMtPf;rXPliCD4v3b`6=W9&^4v@1nt?5z_0%SV?^njs@*`M;mB}Vo`yfwN3zO@~Q0^-)+O!=WUZ`+L<!~BSrnz=a-}o#-"
    "m(2Km3LGIf%G0?jAM!wvJXfElHHgfLN%_R%n@n!XT6<!aZK}os)rf&A(+gR~N(tXwUH|W{h<4=%XV=-fg%Ydn&H?|=P}sH(UY8pO"
    "A1RmFW%09@w!uPDr?1NCFUsqg?4=e$^OOagUANT-6p!82YJU6*KZa;hL6MSj{$3>qotAa|cox1gu3%4sB5T9HMTRnyP0dNt_RN5g"
    "deBw-{k?dXbE{U!XAUH?>~T>s2mk2ANkmZo`lux8YvsxM@>IQ?-JzQ4wD4Hve3Q08%4)cQbF&&NxL+*?I6g|V$89$I@y9K{GB>(D"
    "`|&51%e=2g+}OGnV_kGPd0wC&#SJOW^aRTiFRweYh$Ih28jcDoL*|Fw%@rJua1a)o+LX{bQ~adkEq!H9GO*~|km@`sLgNQTM}U&u"
    "%F9+#?PXFr&f<W!kIr3O@3Ub5Hs{W$pfV>ZU;oCOJp3%eVPiKbnv*S_ZO|N`i5z_m0EyQf3un;;#W3gh`>K8Vi-ne62-80g5%q$^"
    "Fbq~A>S(iQvGD?Z@r4mg#q`=xYVtUvidgfBj##2woL_XcN+ogY@m)!17S>YV!%xGM4!u>xGC9d>bz2vec=ym6YKa7&b&<7LYmFqq"
    "sqBe6$Ev2#>B#6MAzfIkG!RZMs5)t>W1|iYL&r?%jzsRh@Wbf9pDXk5hHW=K#dP8Arkt@aFYX7YFusvDvV_RLg{_i0wDy(L0n{Gq"
    "S8ehDA&a%#Y)MN8`<`ligJL13tkwD!x|8nEQpr>Cn-@7`aAK1ZI;fLNi=)~n+FtRjr;d>VD-i6$>z+nj2HTD<bK0;>F`qAr<m<&y"
    "ofxMWd7RWc3%U`j$?n4;%#Q;}v3!&#_qeVWK3k<k;6t7=Ouq<mwK0$0FCCC<pnah;czto-VrNrWy}L!657>i)g1pjzv=q>zk4cKP"
    "q-{`+mv^yb@O<;z=&J=@Cm}66T(9&r)`Mu%5~lZcStfoKGV#Wwj&?cw9V_L+j+D<g@T`~)!H1$eKLTV>*AR(>9<BOLabe9{_@PYK"
    "W>(93S4y_9j*InIV`2M&HIgU|l15a=%ep)d;!>nwqC2FJ!nw?3ld%WPib`o4po0G@IKim)*O}r=c~RC`gwHoKvrtoPe$$T=s9~k+"
    "_Bz_Rp<{pdS2r18z&HLe?61zsE7LoeAuogkKv#vKT*uciE645@Ju&HSr`441?Zf#)KH;x5+Ls^DA{_BjHnj|O*bN<>qv%Ox+m(kf"
    "kEEM+%?Q*<I%cv0-$LtBI_+zDb-p|ZI7!*ssFHe!akp?5S8B_qzSa_tqCGy<Y(x;CqBs?rAY3t)SAB68Y0M>7!M({~QD?f}*UU9~"
    "B(gG4bZy)Kv3j$!32C3U?!7K9iVA-R-n-8XpZ4H}@KNmqg)D8$W!>-GrLLYP9uDN9L9AGjV{m?C=3VHfopL9a=9eB=d{7?-<xLMA"
    "^QyF?HzxX|L@DiTR+i>4CPPa(G<I^F2h0n#%#h4v$2}Cq(bq)jOA~$R#vI4$Mf(zE7W0qJ)kJ-dQ<HLGbvxO+u-w^Cqwz%#7RDA5"
    "qykKKnWjuFMNp5!HS8)*VW~hw=*2Tm+ent$?GxSxa`RN|7zd;_a<FC60VM%-nNCMYQIuT|lUo1uItJJ5{--zQ(PMlkjD`R<F(;a`"
    "4Ka8l^9RQJ)%e`KIF&XYIzhoJ9^t`wlE8N%Flwv#sne7^xwp*n!cBuUM7|k-5@`QM;?3#n^2X!5F;}YZ)r^k;`98{<4&|j=Hpk8$"
    "1ogSH4TfnRwx8Rc((fLT{#~T7^N_=<nN%qSU=oZo2I6&TDf0?8aIT9tNPZ$J*E0p#tJAaGHeI??--eebw6^nauCBu;L?7%Yauf?`"
    "h<e&p`3y*Fxs!$<B3PUhcT<pQo3fYF<{-RXR2B{P*;NaaxBAxRxW25Ldvxh987>wAo-Ur@Bp!dLV9dgCi%LXjfFksh#u;*KIXv{$"
    "lXZo0NhRjl>MCU@NCBmbGSfydp0VNl<Xlf{=F*1YS2p{yEnDr;kCg*x-gs}&=(*wCtb8sJFNMpSTfN%ojOllhPfXvL#^c{0XTHTS"
    "v)kX&sk2AGTSo|gyRu2KfcAWvE{f*}c}&eB1%!3ScD#|B)9r^XnC>VufF_6J87t!~YfE%%Y}8_Uoh0yNXxg8i(l(p~RTFgLHk1)B"
    "B|qY(A@A4ipA-K->A9?rmce|ZpND<J`cxYb<sT5Il;?DekiB0m5I73TmSPsgF+cJ4)U83o#3_wVsbfVM()B4uzstC~P>Q5#{G|CL"
    "`UV)-ac~MN5s1aIJl*pt8;Ow48m+;Uu6b>}<<caZjHcXRH|<mEJw|zWv+AIIbX4D876j=<7HM75ZvqAlho&y%H+ej1Nwz^kJY2aW"
    "@-bE-Efqr<t~>2&+~&4EoKdQ$h4VeTm4yC_^V54_<{xfv2;YA)M<tz5kM|9;7ss%htUZ>@nZ3C#yyyL6cF?BOImuzQ6^$6{sl~pm"
    "*@jhb7OGDy>n}H@NaDL$^v7C5qncG(Z#tN_3b2zNQEhsISi-!vrr{Q%SgiC3>4H39zrr#IXRlt6xr~)4f0n9G7mpNC>@Jb&+q2Mw"
    "?geIenAf-wx|DH>tjvG-N^gwfeFH2r+imqD=h>6ba6g;Ycyxol{VLB!>6unl<3SGz2ewh%$m~;3+AX&uJDA*Sq}d?=>;>Gsc&%FJ"
    ">9u<w9fn>V2JstBd^fD89MT@y9*J(kO^eMB=4N_dA#at?<;n~dR{(FatCL9$4mM8K-|v=4bh3RUQF~))yvu7n+6QnLCR_On;bEq;"
    "rAkNF+lTt+nRx%Q38S7XWRJ%L*Crp(ees$(Zp(9|7?X2OI&-Of&+ZXnL<8Y!6{BXY+6;$=f_xZbw9@_1<<RZyReP$(NO3xw^__iu"
    "X)M>KltKS5Rn6Hnvmduww)U!9t3*0>kncy^mf6zBUO$7xrU3^#HFs$^RGwVs@&|dc><TeBBeU!`9O09X7t|O{FKY77L~uK%<|-~*"
    "s4g1$UZo|s;b>W7(f3V<vgiHCv^P%sjH(;M@qLymL_d2;Oaz7k2$i=}B~}G%K79Yu+TX!0(>W6!%|t8_+qy6#Z>33p93$n^6kUw5"
    "I>_FYH)IInKFu)-`S_&jQNMnH!_?AKq@()_F7p;)VW=_y_H8Z)`g5rfwHot5ELCMy)b5o<8->?&gMJ<>i7<e3jnJrw3pgszta;8j"
    "Hatgk9F#g*v!u{|d^**pvxt57!r}2SuivBBKS2i8Wt)4EZD2d^{*S`E*Iq2i7vw-0Rk2oPoUZ)35!HE@apx2uU#9Gw&~!Po9-<r_"
    ";;qaBoNkDWhm;Y#xANpw2LA{L_*+G|wTFuk7+}|pYARqa?bM@)N{AA?wDY~%if6qP8Sqr(ECqF(d}Bx#X{{Jt;C5}QXy;n@1R>>C"
    "O{gl@WG$yG&uFa;z1MWfQo(AeMM>1)AOgmivR==)8UB$vf)6Hc!^QHP8eLgENA@mCa*tAdo+%5oi_7SwH{Bt1rltX?#qHj@R!`Rj"
    "X=`yG-1{gIw*or?Bp&3q1CRiI)HGq}y@sb}#;Yn83N>Rgl5LX&p9l$kA*ggwA8g_4NZ?f^+~Q4h;X)yzx}(Ni5mz2s@ZD8a^(Y@J"
    "Y3pcVP@YtRMn`_H*~7^Y!0NtMV4O?!(`%{ylY?w35B%_<(z<;Yg+dGJuEIu^y$fNiq*K!M6wf!EY^C}YY(v)UXAn#Z-<DLyGar)@"
    "ig%tQO5lYuYEY(Au~JfvNYAm7Uwg{o!LvGf+Q3l-;oW(TO3;%{prn=u34SVD+6Zq&b|!e?U1)OkP1audBwMD;oTCrsyKqJp^ztA<"
    "fb?W8!l=@%&~1vqodSHE*0@-vT<|2xNM%=m3B=PqUAa=XYb}oZPBt(r<eEpdll3XdFW1NtDWQDRpLn;J(W@nML3I)K1@m4%QNF15"
    "73<7)Ys-(iy5TWdSrSSJ1{cBUhpP3uZ)8Uj3{+)_nyX%Kfa!p>YB`wsroN@E(GKPisfBXZS!j~dAjMc`91^`TXGcdhD{?L+9nG^;"
    "mPDYhAHH_(h4yNX<+cH*W{Ty<vP!qKpF(XUqi~?%se00!9P#)v8$6n)x;eTRHHHggj13<>m7ii!S&rhQ(>Xb18|+n<P_WAMZU@a^"
    "r7>6PTLqBzrF^|d1QeV|Oh^5ziwSthSydg)Z1(D&w<#l6B4{l?p4>yg*Ywde=#5TA&%%cShm{XoD5`}I`V)GbaZoSY&S5TPU1{~8"
    "#A*=lp1X0S#Wgk+l)|kP|5u{K2Nb0f)91Zco1N*E@Tai5S8WG#Em)sBb@0V}*_1tMwN$%QsKAmcfsp`wwN~`z2**a5aT3;u@u~`Y"
    "n^8&3`L&(ILug95ysido5xv+;f;KVf;g4+Ci0K0Eqp*P0238eY28N(2==8>WZ9f(KNQcF)N~u^4$|7Me&+Huavij_nLAe!6p?-Ib"
    "|7>-5ux0fA3Vpi`D`CGc!q;*UyooT4*EB)eapwZrsi%<HTe$gV1#dg71J6gI?FFabKZH2xD&vePq~CJ_mX4nzuN~%|EsXm<#<{ab"
    "iwr`$uD=NkFdEz2kWg7(I(XL7x8^kb7BiT2062F~WZUpLMc|_%Q;K5XNz*=hv;X4yZr(yQ_!V79UBdh0=`=5N0wB?5o*Q)titL2}"
    "ySp#)*o)RqoFZGE>4}@a=?SMo%zR`>OepP~O(0X4<W-bF0pSdcK3`bi<wYG)GCXdzJSmOIywP5TB2A=XaEu8IP3OHaQnCh&C2v%q"
    "Bx`zyt^*RBb}*e(fMhn)THsU0WR&f(mCv4ok#u8k504mp9bb?#Hc4O%>sIH=MVE+=hxqTRb8hs4r?-%WChi5Qz=!CV&Eh0u3|Yr{"
    "KP6OYaia65ZU>v6E4(S4N(*W5&#pu)*9cl$-92En3Yp4lOImVQR|n7GlSD#vNU+(+ve#~*yzBUELgS^n=g;g1CschkHAfz^*9OXD"
    "sf##jSx8Uj+VW)iW1%pxsDr2kDY)AW3U2@_8P5K_^eQS1XIRz%rJJgFaiUt2@`m6alYi$NVu1fUOI>T6U}bl5Iq!I2Rn%)07`Tlr"
    "SwPw=mzg(w?7~Gaa8EHYt^0k<qw5)DOI#JEh3J`jN3r;Da(ePV7H2}1!4b+Spda-WITAdhY9Qt=2gZf56Py?{wyBv*b-Jl|)5&;J"
    "YLAQ1izu@5@fpp<v%_YwM%9W(YA|vTJhqEAtik-0s<BwKhVH>Tr@}X6v#Yik*pX)XZxzOf(okqh1f5ocv-#I)S(T^kkEJ4hI?W_|"
    "e_{Jm)1^AsUau%~MkU4>+wH)ZiZ3S;yTfQOoqSA<?UB2QF<uo%`s5XpMlLC*vTs*>)r?X8-cGfiPa}qUH)U?&s-HpHwhCS~J@HYq"
    "y?c+I+;ge1_bsUl5gU*ThmhX7LWl`O6{DFMVbs&To_utQ3~)AmWOSLc8Vr+6`CD)DzbR7b`!{Ms#B+|Bgm6#?^1GCpb_~y)jNoY^"
    "7iM+3gz}WGB%RJs#xDG&<5;SH=`1x>Ps~Gde)nM4l3JB%T3>46Fx?-OXXn1nXR-DW=Sd*PHYc*9aSKu!GgbsesqFiy3eq?~mBL<c"
    "F^Q??oR(x0h)h7XB4F(+EW$I?H&u~RUhuFErlA4Oc$5UldZuD`eUjT$@z#-iTcr5fXbWjZf+4sv`m0fCdE=#m(EV=Xs_vBq_FV)="
    "-Ia4n3N?J7kD6`;duH2x+89P7bZnfoCeOJZ$s>_#iIk7#*Jo2?`Xh2mW+LLu-F&CBRUka_4y^Am{nM?L(@^6m?wQAsiH)WcPfqp#"
    "y8F3*ul9hx#uoTgS5tA$KBfX%#v@LZA4%FR-2$q<m`P4a^i9c^Z91=Fxw}L@i@PQD1J87{2c^==@08N>w6NFk>K+8)>FoOdy9N_d"
    "D~)`tQPsBd49KULA*#5EN7c@6BZ(25LC+FNv!aO9daAs8Io5;=Aml;Wv`zP{YhScAgIOqV@k+xFZ((#D*W>2?K`p_9J`YbmZM1aA"
    "t27Wn!l7V&<|9UhElmP8iTf4No=!Vx-K!|0HXbt}cPWLy7)8d5#VUu0{oh`Qs}A#*Qhx7+5M!?NQePC~gBY@x=BxUw9AxtJCOZG5"
    "8%rgv{pav|sU+4)SB1m|eLm8+{Y!6db*qr;ze4=ro=H}eZAV8Yr7^np43ayLf6F2m{iJF_cI)g%#x7_(*&i|8-d>ut+~V!&Wx6Y}"
    "rPt%kK01Tfu%Q1oda9ivCjOfucsbS=Rl@bY4~1DDtHOXx8FowD{i)a!T9y)d`NFT5=+bG6<9)q4U$;`4Qgt)RFjWoiBDSM+`?;P9"
    "T<-Rw?rgTPr#GZFGI;Py^woTRLu_cM$hun$@*6rD%U1PgZ`cCVMWTZNmJz?kk=`<D)PB=_rFEEgq*+gS#DmV<oBGJ>5#_G88pZ?h"
    ";;xE|rF0RdxDx#W+)YvUGb_sMipT&mlTR5{=R&*713|l~b0==avOa4!Ne=JbUI*@=9F-}IWqNFvR|)gr1v4QX_}6ks^)0#cgnex)"
    "wewR-zyu^=WT@dnSAspWFFYi&ZO<B;SQD(@>uZ*yO4CGuo{AWHRhvf+^Q4>XZlYIi)?HpLcSpOlwA@I$OrgjySzP(=s~GU=!>*&$"
    "S@1N(5gr8aYqAV!|C`22S1R<TqP+5@DyK=CWY?EBjUN0Ij(H4ox9ap(w<0=PFH9}LNoKbiVQW0iiiGfcW*25`m-Px0AwBd$-Z)Fz"
    "hGwn1jon$}SRa_~acrO9*>f(*bi+P^(vm?5mJ}l3UgOR$!c5vShpNqthizD;sN5&zh}ny<8e58SAHaJCjL}RdyX$kC0P_5YJ08bQ"
    "i*J6jzzZa7rd#@~=i7&tsH`qe*d{;tbhGamP^*zTI~mc^Yzt#8*t<}01}3%>qThUJdTKId%#`w&@!034Y4^p%J!swSrYwS$8*(z^"
    "(~5pB33ujK*lx#EKvYAN7%y3AESf?Bs`1uUgl(~D51!=R=bQ-<N(H1Co1KgNEKOasCAKG|ozlj8@3h!gC$ebt&l=CV0&+7E_o{8H"
    "_C_hCnn0|rwBk{Ly|YP@Fs+1L^<=y3)dfk(f7*0Myr#5)a}3vcfVXDvTo4rLA%ylMR+k68b#l@*Uj-MfZVm1eIh+|}?rORnp0)vZ"
    "(k?Xaxk%?L10pNw777kz|BO{yOAX|)F=)#l0H;E!3;S3GH)9n#!d%!+WtB^y8i;jGU(O>%CxmNbcukrhW1ez!U6Yw_EfscS5bstI"
    "QF_xVQy9Kmhjr(p0i6vG2N!EX*te8ENMmF6ekj(0ltTqsqh`FG8U%gJI{UEp?9CL{N@GBtxdaeMm1NrR(x!2PVb!bM)b|nWS8AoK"
    "q8G?wB(F<Fg*4j5>eIC4R^%81l)C>xpLz?%o?>##`hJB~-mB;ltb{jA)X=rmM}$rZZ*$Rq6^VZ8`sU7q?gdekY_E#5LFvY&+6He4"
    "-`UJo7OK`!YOjGcQ-OPhYE8J-(8R^vfM<tGDR~FreV=9ZO7#a;b(BI~e=6ReS(tD)czO($_m*1KcJX36)Sfe-AzkO{=I)Oste5&_"
    "7qEUcl_mGsRx1|Jx{t<Q`uGf$@o%yB0iwEd*D){smZHRFBW=R;*|*Xa7F4C(qd#sM>Qe>$&5H#8w7}w*L;BR!_ylekxV*(dsXn0E"
    "{5}pMh^xE$xM!WLt=mxFOzxW+??p7;olg^W-i_db_+VKku>yM}s-h8S6P#SnOCUV;l>v_UGZP?PgG;4oM?{{V)a#W~HpLQ0B|rBz"
    "eBtM(8lcy5zgamcZ3?15O8&a*Mfc{|K}!3k*<!Po%;y*H<1OkqKpY-XsiND*o2(t6H(o5-G<bD#G>b1$S0N9Jd5@Ub@~7oFx<|n)"
    "9%<<6;J&Chuj7?iuEI9IsovH+<L}feQA%yPdL>QN(-$CSbFHmWkDHyCx^Ugnk86}+u)|rKQX>T`D*3c*P)edpCRqE1#<*9m>9Eai"
    "0$N1Edmo;PUgm6&auwFkQC9$-j%8J?O>c^hs5wA__Uo(^IbIyN^aj*EP)@6?foOLFWujpD!X}*{z2&ZtC-9V*21`9~R&e(Tyn8#S"
    "k~eKIFiqk4M+PNV_h?;x`b;k*Qn9rzUq2{G6D$P2NFrkV3&B#QOX!=9j219jR=m<HbQ-De*A||OQ-2vCKvEVrYi3KvP@{2B!`iy!"
    "Y+s)|_cqDU?7vQ+O?^J;s-IpwxejoHAY`fKqK#iQYUBpq9O_valqK2LzKV`X@zNy`2NrrYz@W6n?k|dZ<>{-#z<A8+X6hy)ps>nK"
    "m{;QFN`f1$TUY*_tX#8n+BmBD&ux7n3W|V{Heg)_%|HK=wD?$0PqHmR_fsj4GP`tBnlFOt%Og_{D!JbBv7`Fo5Ga3qq*D{ZI+2pH"
    "eDl1}G$}-_Xc}+24zM@%Wn8o7ffeiG^J8q_<JWnyCpXHp<RXy%oyEXOXqP|#p>*q*+qmnhFMT6(X@hPI%I_Jqr)n{4u~3JKSqeE9"
    "u%a)|JeQB2vT(B5M#}BawYO-#atpsd#~|4!d)Y7iCTqUE3_~tr1sBsxq`gJ9@|$1#=x4Jlzi}*WbRog@*3fHu-;?GPo4o|(o7&cM"
    "QnT0)50$g68=Z@z1Wo2N{!kg6qmG+?WqgQbrKPnP$Leg(&?9T#A2swHjDVvZZ4sgT)Ql1Z$H&#G+`ciimJ2?Zv}cyyofj7d#q9I`"
    "U~ID8b(T!wEsMF-S%j#OCor9qDm9uPWH1YL0#qEd+GDgfgf%anz&nJ9N<bj-ZIFz5t8Cs@9lW2%5UhmSw&7<W?uns<JDCiRP+lW?"
    "{7P*!$GNC)cX=tDB<w$@uw1o_Rx#trd~sU5vmgJ`Pd9P#&{#n6$&g>VqFyDag%o$G_WyJytcDEQ5z0pAYU<R2Pi7m*?99*bUFo!c"
    "7McT}_swj!g+alxKzU%Nv1r7&b{5s#DK$a3VOCj8zqT~wrjcXgx$7@SO`=?m-KMg%MOl2?7GhsHqfeK@04v)97+ThUi_f&1XZtO)"
    "un1hm!k-;W=I730tjw!^C#^xY%y@3xWjb>qCP3UvMSBMLfER_aFE7TUuAZ}%a#6!HQ{ARLct++M_LLrKt%k=H<|6!m6rO4dv3Ykc"
    "r_^p9iWLR7<+R<Unz+`Ttz`rB`BDOFoY&u4)s(}jCStWUg%6g6_M}7_KGTcAkLNe3&^ePdq>5z5N*XNlUWke2u+?pe!|IY^$hJ(i"
    "+FbC0-nfVVJR8|H%<K~jdXu5g8l;|GORahhd8fTrn@HLXak;b4-+ZP<ulw?8;ECt2mmea{%2lKtu}^OKJ%4juOJ?>HxOlCwH@i2;"
    "@Ursi5ei&qZ8b!Z+4&Dlb!Wvr29(vI`EbpjcCsxO7(Qo;ZDD=dt$R)(@Fke@O>U_?=SszIw@Ht5lVvDAEFn;b>X3n)xtObB0EMOW"
    "xehU2vA>zMz2`M=U7i%@;GkDW2~rbq)3u#Ma;ip4ww=X~$0>?e`QRASWVbBFP}o6}1XZMzgIaPFxt2$1A0H*`>dFA6@LA8HLahQ2"
    "fzs_!)4zq99-U|=eay62dXaG!iNN7UK-VD^ILzuW+3Vka@Eykd7$Me3>q3yfx=41h2=^ghIZL*+m|$f#h-QnZ13sg@`iMF@njOm#"
    "5AX+ULA|I;>yK&pud)cdiHfqVDO?dritRaEB@A4msU;6*WT&z>5jWvLdb@9Z<ZVj3j4d!2oUMQSDR$g4<I|G%uJgvo49}(idiFy!"
    "i4$a3rNUCAbk)A_Je(w7#TcVDIRQ1(k~_uG(0G(yKpi9cpp_CskRn{Bh^8b}N)mmZq$jM`mF9?-lJUsWq?K`2H)U6Dc3-_B^lVY^"
    "UExciZo#phlqi&C%5{O-puJyD#^(rU<;6iUz0^b8xjgy))EAaY_opmBH1#1#ex=g8Y%8NF3yoOJ;A$~)nF8ESn$GE0N@Q`5vB{1~"
    "lTto;43WlAUfw{*RIRDoJq<-n<nSq1RlPYpi=@S5f*|FgA+w%SwCGAR^ma{c;pZy-hkTzFgL==4hZT$H${$dNOq;zMjvNA4hK!F2"
    "dgMl+taMnv=@`}~h2AP*>NeBX)PW5R>!2c6F;hL8##7by+Cs8<?|0G1sH1oBhJOC{QYZp?v8R^ucx{XtF*AYG=u?&BpyJ|-T(!h("
    "(m|_o>TLY1Ry%Uknq~KDd$3iG-r?#EnZQ%IX3!Kdk|^-$7dPplRWW9w<GXMS{*Wa^HDn78oQ=}8py($9uIAS1n6BE|!hTRdK1!dl"
    "l)Akg2K4!c02e)lkSYOcaMHwD3-GE_SaPF>w1(+<w-Q5%!mi$F4bBdSU0)7z`lyDw9HfPTJk!yBCATB_L)+GZ0=g^8%}Q~QxSy*}"
    "@KRyU_k2Wh^U~Nbsbc!?W>@$18CQ^W|EyNid4igz3E&<A0E#@7hHF9qJte?0^<jT^nnQe~RL5H}oiw*Asc?FjvlAxavqpJ3X<WM8"
    "*?F4|hnh)lAah_Q1VU~ks3~Kfbtz{G-xr5+a_|r9oyHTIZ=qIj6k0FFg<teC=kzJKFFFL7S(Q8j!KvMGvan;0R}Z-JRBSTFf3W%Q"
    ">Fs-qt*EAel=|HVsLmMb8Y$}4=ai>u9H5>>m$k|A9i1kfA$D9(mYK0U!}6iCCv+lrQv3qUB7hvOdXuyBQWzd}mKQ&|d?B~1Jm900"
    "{ZwkdaFxgM;z<<{f)pKNXMi-4fwnrz4s{@UoWqv}nxBpjPt;pTo?X;=2qw}gErQ&Z;*hH*p}|Z7_@+QL(smD=l!(45WkA7=-&<c^"
    "O0cjfPO@2%B=ix?_03)sx6*2ssDh_RF<jHvBUUj|yhow778-f7e~^63)5ToDtJ85HS>~Ij66I$?R7Za+MJS&kXtP}D990&&A}Kpa"
    "n6LZr?NjC~+@>is7S#q(2}Cf}^NqRy)hw$Ljr95kGqGyRSV917qT7~fL~CQAshH*#Nz6t-2or(Ow|lYIYR{p>tbwPB_lTKUQDmQ9"
    "SM?vMCfxpO`s%vRu-3~MFG3y&4P^9#r*S1)V-{`kIHtHGemN<fhejWzD*8@~WOmu+LLMiac?v_&Skyu5ha%Pd$S9?AhFG%eJLT5|"
    "xiXa#<1VM$=`(L+3L^zPa`yC*O69(D=DF*Ownn-^KmOR-+v~&x)_iyD?p=D^b1VE2F?E$;u;#3#JL+;tNpNy0eu7b&VFR}5nhX10"
    "XU!B;NZE%H)$#Tr4Rfy9<+M!69{W@BXuE0>;EBXF-W-#G^Sy{95(~yoPIKuvYZaregIk1!Qa0_F$ka>)<GszB9<rrgg;!fD`rA|I"
    "?1>)MbuWqM`DjIpg|)WiDn!<ktpWS;dwQarB&6|=E94Ta!$=mubkf$Ft2bOR<}$mbdp*0~_0Ci*RuM~&ym*u-B{diyX!fqJ2M9?E"
    "lzF8C%~7-*t1ar7>c3;6V|{#yB0HKznZl6S(f9+3Vki~$QIYhvMMQG$kdOXFM{3ts8weMQ^T&9Zl`{L@XokdUvZ-86>>^S`7Kh5l"
    "CZrxoBvP@G;`KJFnq@DYHsWQUw*32~D$}dTy3&jrkKHiK#fxGb#l_iDVA4gWeF`waTT2<TdQeN^9cPwHNtbrjDz{H-Yq3}TU8jKG"
    "&)#dn<GuK(@sTgtNMaEqa=ovT#!2MYh|Wtgjzyq<z)Y}1;#EN!5pAC6A{C%zpVdNCW6A0Ve>Y|QtTWQhE<HwTsJzf555D*PHM9@4"
    "YEdP9l+pH?5%ETesac$X$t`wQHF+uR?L6>z<*jyMN%R%A)YUpcKjfRr;C4Dc$i44nmV6uXlLW9wYrPc4#j|;&8!_9|$mphIu7_7P"
    "+d}1@?W(rY0-KXhXjGZZ^<`F5erIFO5W#ZjJ}f>{U?cBUcCoY1T45t|Db`y=wzGB1Q6H34T$8Jd>cl_j$<Jcg6#J`#3-)Fj!r_@Q"
    "IWtJ4`@^A?G~g(jCtiPxLz5j`nAi3!=%IqOVx^{Gdz2y8Qnn5cR2=~@v`p{h6|IU`5nhzOuTHAOJsnXWvL{NFwOd4hxmAbBUGW_0"
    "&Q?}Pia)tXmVJo^d-&<SK(~WQ8nt``%1;s5j}m9!)QXpj5pSmS^bySgK9pI5{Fuy5+LgYeEjMv_cZ>8Qhc20zM7;E1-?@Z^(3u-%"
    "jh#dFY%;-sziu`@mzYHdnKiH0&w;ZD^l^Sgeo)oy{N7d<K)Wo`zo@erXIIQqB7~}G6(Cy1=!5_)Ggg9wrb^)t_-2yFTOF>Q6cSn)"
    "#*%HQ*-{ynGXT^X`%5RKDBchr=G8${x>7RYP&VUC$KHM~$u`Xv9z3l~ddMKP!~zbf9?Qcq95kuyLr3|0XD0H?%xc&t?7mBy4Fj#C"
    "h#hqok?WQd&~z_vRq<Y$ktqJus;8DZLsMYXLBoPML#=t5TgD+dzU20{p^Hz-SxK<p^pQQ(<|Z$n^+e%2WfA(ibP4`Z12e_aNvCo>"
    "oF#$n*&hc*j@K<*iq5Eg8^b=!ZY!<vOT@LwODEW(0iX1t&7Z9%BUv4&fDAbtC-7`x_^{Lgy9}x#=mE{uT2<2wpLX!wQDyk7l^8=R"
    "XMp?SEJZQ0Y)tE~%WV<1!GsQtBBYdJZ>8c^$K&R1+4_JzQmAkvVi2)uv8_w@b~R)H`Q?&wma}BE!Pdu4nLR0YW$uWYOM7!V^RsI*"
    "{G~eBJV1-2cfsnzG@g1QdJ&#y_%`IWvR33l^H`H-um(XU`P%7haW>rzmOkP5!ThZ~c{W=nC*7qkv+QZ>%4C;$Vwno0=mZ;x7OrxA"
    "nZEvRFsYIKi6W~Tt79mXo~(YMLX)2WQ~UAXfT~l#rI9tGzP@fs(ZhCSc+V;nB5<6Rnq<|N$6Dx=PGQeYhzn=nR=q1;LLROstLLSK"
    "Ut_hml2X?-`)1gUxikz>gE`*H#zw!+GY?KqIm<n*vrWbQL**y=UDdNm9=p==p>4Xr54pj@iX^7gg8XX@MIQkA5dfFp5l88r$&z%z"
    "=c^nl(|W15278^bo^<emu|qoRNf&012jw~)9q^&z#~+)I^sW!evRO+5nRdi1?awlO^H1AGcLGkpY-eF$Y%)6h7gG%ED=5Ce0|=Y)"
    "SO#3Mz(3CQp-&G;&FS>Zmreqp==07-3Rlfr;7FQY4UW(JDql-I)#ArLjH$#ce*E`_KmR-sB#IyZ^r)Nk*Z<j7hm!X%e*6nEGsVw;"
    "`0?l6&woi@{PEPKds+Pa*ZSwbrj1?v@|R!!@t6NQoBzkZ{?n}Z_y6?E|NiA)XR}}a?ce|NtoZeR{`${<`!DJ5|MlyifBkFv`!B!#"
    "k6+Vk{O#}m_J{QE{|9)plj;"
)


def _decode_attested():
    raw = zlib.decompress(base64.b85decode(
        "".join(_ATTESTED_BLOB.split())
    ))
    common = set()
    attested = set()
    prev = ""
    i = 0
    while i < len(raw):
        keep = raw[i]
        i += 1
        j = i
        while raw[j] > 1:
            j += 1
        word = prev[:keep] + raw[i:j].decode()
        attested.add(word)
        if raw[j] == 0:
            common.add(word)
        prev = word
        i = j + 1
    return frozenset(common), frozenset(attested)


_ATTESTED_COMMON, _ATTESTED = _decode_attested()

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


def _attested_forms(other):
    """Plural-fold unfolded spellings: key segmentation
    folds hummus -> hummu / status -> statu, so attestation
    tries the spellings English plural morphology
    generates -- except -is singulars, whose stem never
    inherits attestation (seri / basi class)."""
    forms = [other, other + "s"]
    if other.endswith("ies") and len(other) >= 5:
        forms.append(other[:-3] + "y")
    elif other.endswith("es") and len(other) >= 5:
        forms.append(other[:-2])
    elif other.endswith("s") and len(other) >= 4:
        forms.append(other[:-1])
    if other.endswith(("s", "x", "z", "ch", "sh")):
        forms.append(other + "es")
    if (
        len(other) >= 2 and other.endswith("y")
        and other[-2] not in "aeiou"
    ):
        forms.append(other[:-1] + "ies")
    return tuple(
        form for form in forms
        if not (
            form.endswith("is")
            and other == form[:-2] + "i"
        )
    )


def _is_attested(other):
    if len(other) < 3:
        return False
    return any(
        form in _ATTESTED for form in _attested_forms(other)
    )


def _is_common(other):
    if len(other) < 3:
        return False
    return any(
        form in _ATTESTED_COMMON
        for form in _attested_forms(other)
    )


def _word_set_hit(other, wordset):
    """Lexicon / short-signal lookup over plural-fold
    unfolded spellings (lapis -> lapi), except -is
    singulars outside the short ordinary signal, whose
    stem never inherits release (seri / basi class;
    lapis / oasis are short-signal vocabulary)."""
    for form in _attested_forms(other) + (
        (other[:-1] + "is",)
        if other.endswith("i") else ()
    ):
        if form not in wordset:
            continue
        if (
            form.endswith("is")
            and other == form[:-2] + "i"
            and form not in _SHORT_ORDINARY_SIGNAL
        ):
            continue
        return True
    return False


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
    """Descriptive release (B4-R30): attestation only --
    descriptive lexicon / short ordinary signal / format
    or descriptive standards / frequency attestation, or
    a descriptively covered compound. A compound subject
    that binds under _compound_subject_binds never
    releases here, whatever its whole-word attestation
    (wristband / creditcard class)."""
    if other in _DESCRIPTIVE_STANDARDS:
        return True
    if other in _ORDINARY_CREDENTIAL_WORDS:
        return True
    if re.fullmatch(r"[a-z][0-9]|[a-z]{2}[0-9]", other):
        return True
    if _compound_subject_binds(other):
        return False
    if (
        _word_set_hit(other, _FIELD_ROOTS)
        or _word_set_hit(other, _CHANNEL_STANDARDS)
        or _word_set_hit(other, _CREDENTIAL_KEYS)
        or _word_set_hit(other, _APPARATUS_EXACT)
    ):
        return False
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
        or _is_attested(other)
    ):
        return not _short_coinage_shape(other)
    return _descriptive_cover(other)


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
    "pair", "authenticat", "board", "bind", "lock",
    "arm", "authoriz", "deprovision", "revoke",
    "restore", "reset", "backup", "challenge",
    "attest", "assert", "unlock", "redeem", "refresh",
    "govern", "secur", "authent", "access", "invit",
    "sign", "logout", "signup",
)
_LIFECYCLE_BARE_ROOTS = (
    "replac", "rotat", "onboard", "offboard",
)


@functools.lru_cache(maxsize=8192)
def _lifecycle_binds(other):
    for prefix in (
        "re", "de", "un", "dis", "counter", "on", "off",
    ):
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


_WEAK_HEADS = ("pad", "tag", "chip", "stripe", "bell")
_CHANNEL_SPECIFIERS = frozenset((
    "ring", "dial", "call", "voice", "video", "chat",
    "message", "audio", "text", "central", "channel",
    "bridge", "relay", "connect", "stream", "share",
    "space", "point", "wave", "room", "cast", "sync",
    "mail", "talk", "meet", "line", "link", "hub",
    "box", "pad", "cloud", "group", "node", "forum",
    "session", "beam", "portal", "gateway", "server",
    "network", "detector", "router", "kiosk", "station",
    "terminal", "sensor", "dock", "booth", "entry",
    "access", "door",
))
_STRONG_HEADS = tuple(
    head for head in _HEAD_CLASS if head not in _WEAK_HEADS
)
_DEVICE_FINALS = _HEAD_CLASS + tuple(_FIELD_ROOTS) + (
    "band",
)
_MORPHEMES = (
    _DESCRIPTIVE_LEXICON | _SHORT_ORDINARY_SIGNAL
    | _ATTESTED | _FIELD_ROOTS | _BODY_PREFIXES
    | set(_HEAD_CLASS) | _CHANNEL_STANDARDS
    | _CREDENTIAL_KEYS | _ACTION_ROOTS | {"band"}
)
_COVER_LEXICON = (
    _DESCRIPTIVE_LEXICON | _SHORT_ORDINARY_SIGNAL
)
_COVER_EXCLUDED = (
    _BODY_PREFIXES | set(_APPARATUS_HEADS) | _FIELD_ROOTS
    | _CREDENTIAL_KEYS | _CHANNEL_STANDARDS
)
_CHANNEL_BIOMETRIC_FINALS = (
    set(_CHANNEL_COMPOUND_TAILS) | set(_BIOMETRIC_TAILS)
)
_BODY_APPARATUS_FIELD = (
    _BODY_PREFIXES | set(_APPARATUS_HEADS) | _FIELD_ROOTS
)
_BODY_APPARATUS = _BODY_PREFIXES | set(_APPARATUS_HEADS)
_CREDENTIAL_CHANNEL_ROOTS = tuple(
    root for root in (_CREDENTIAL_KEYS | _CHANNEL_STANDARDS)
    if len(root) >= 2
)


def _nuclei(word):
    """Syllable nuclei: vowel groups, silent final e and
    post-vocalic y are not nuclei (cay / cove / key = 1,
    ravine / seri / basi = 2)."""
    groups = 0
    i = 0
    while i < len(word):
        if word[i] in "aeiou":
            groups += 1
            while i < len(word) and word[i] in "aeiou":
                i += 1
            continue
        if word[i] == "y" and groups == 0 and not any(
            ch in "aeiou" for ch in word
        ):
            groups += 1
        i += 1
    if (
        word.endswith("e") and groups >= 2
        and word[-2] not in "aeiou"
    ):
        groups -= 1
    return groups


def _has_cluster(word):
    run = 0
    i = 0
    while i < len(word):
        if word[i] in "aeiouy":
            run = 0
            i += 1
            continue
        if word[i:i + 2] in (
            "ch", "sh", "th", "ph", "wh", "ck", "ng", "qu",
        ):
            run += 1
            i += 2
        else:
            run += 1
            i += 1
        if run >= 2:
            return True
    return False


@functools.lru_cache(maxsize=8192)
def _short_coinage_shape(other):
    """Short regular-syllable coinage (B4-R30): a short
    unattested-by-signal subject with regular syllable
    structure (imo / seri / basi / zangi / wiro class)
    binds beside a composition noun even when a frequency
    dictionary happens to contain the string as a name or
    abbreviation. Common attested ordinary words of
    length >= 5 (ravine class) and lexicon / short-signal
    vocabulary release; cay / cove / key are single
    nucleus and never coinage-shaped."""
    if not other.isalpha() or not 3 <= len(other) <= 6:
        return False
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
        or (len(other) >= 4 and _is_common(other))
    ):
        return False
    if _has_cluster(other):
        return False
    if len(other) >= 6 and any(
        len(segs) == 2 and segs[-1] in _WEAK_HEADS
        for segs in _segmentations(other)
    ):
        return False
    if _nuclei(other) < 2 and not (
        len(other) == 4 and other.endswith("e")
        and other[-2] not in "aeiou"
        and any(ch in "aeiou" for ch in other[:-1])
    ):
        return False
    if any(
        other[i] in "aeiou" and other[i + 1] in "aeiou"
        for i in range(len(other) - 1)
    ):
        return False
    if any(
        other[i] == other[i + 1]
        for i in range(len(other) - 1)
    ):
        return False
    if other.endswith((
        "ite", "ado", "ula", "ini", "ish", "ness", "ment",
        "ing", "tion", "sion", "ous", "ful", "less",
        "able", "ible", "ary", "ery", "ory", "ance",
        "ence", "ant", "ent", "ist", "ism", "ity", "ize",
        "ify", "eur", "oir", "oire", "age", "dom", "ship",
        "hood", "ette", "let", "ling", "ward", "wise",
        "like", "most", "some", "eous", "ious", "ical",
        "ally", "edly", "tude", "cracy", "us", "um", "on",
        "el", "en", "ony", "ium", "eum", "ia", "ea", "eo",
        "ate",
    )):
        return False
    return True


@functools.lru_cache(maxsize=8192)
def _segmentations(other):
    """Full-cover compound segmentations over attested /
    descriptive / semantic morphemes, segment length
    >= 3, at least two segments. Bounded: subject length
    <= 24, segment length <= 18."""
    if not other.isalpha() or not 6 <= len(other) <= 24:
        return ()
    results = []

    def rec(pos, acc):
        if len(results) >= 64:
            return
        if pos == len(other):
            if len(acc) >= 2:
                results.append(tuple(acc))
            return
        for end in range(
            pos + 3, min(len(other), pos + 18) + 1
        ):
            piece = other[pos:end]
            if piece in _MORPHEMES:
                rec(end, acc + [piece])

    rec(0, [])
    return tuple(results)


@functools.lru_cache(maxsize=8192)
def _descriptive_cover(other):
    """Descriptive compound cover (B4-R30): a segmentation
    whose segments are descriptive lexicon / short-signal
    morphemes, with at most a weak final head (pad / tag /
    chip / stripe / bell), and no body / apparatus /
    field / channel / credential segment in specifier
    position. riverstone / pinewood / snowfield /
    harborlight / dancepad / pricetag / potatochip cover;
    thumbsensor / faceterminal / transitstation /
    tagstripe / chipstripe / sensorpad do not."""
    _access_finals = (
        "smart", "student", "staff", "visitor", "guest",
        "admin", "member", "account", "entry", "access",
    )
    for segs in _segmentations(other):
        if len(segs) != 2:
            continue
        _spec, _final = segs
        if (
            _final in (
                _HEAD_CLASS + _CHANNEL_COMPOUND_TAILS
                + _BIOMETRIC_TAILS + _access_finals
            )
            or (
                _is_attested(_final)
                and _final not in _COVER_LEXICON
            )
        ) and (
            _spec in _CHANNEL_SPECIFIERS
            or _spec in ("smart", "charge", "pay", "cash")
            or _word_set_hit(_spec, _COVER_EXCLUDED)
        ):
            return False
    for segs in _segmentations(other):
        if len(segs) > 2:
            continue
        if segs[-1] in (
            _WEAK_HEADS + _CHANNEL_COMPOUND_TAILS
            + ("entry", "access")
        ) and any(
            seg in _CHANNEL_SPECIFIERS for seg in segs[:-1]
        ):
            continue
        ok = True
        for idx, seg in enumerate(segs):
            final = idx == len(segs) - 1
            if final and seg in _WEAK_HEADS:
                continue
            if seg not in _COVER_LEXICON:
                ok = False
                break
            if _word_set_hit(seg, _COVER_EXCLUDED) or (
                final and seg in _CHANNEL_BIOMETRIC_FINALS
            ):
                ok = False
                break
        if ok:
            return True
    return False


@functools.lru_cache(maxsize=8192)
def _compound_subject_binds(other):
    """Non-attested compound subject binds by structure
    (B4-R30): bound tail + compound subject that is not
    whole-attested descriptive vocabulary and not
    descriptively covered binds, whatever its heads --
    novel apparatus heads (sensor / terminal / kiosk /
    station / dock / booth / router / detector) bind in
    both orders with no head list consulted for binding.
    Whole frequency attestation releases ordinary
    compounds (footprint / eyeball / touchpad / keypad /
    meadowbrook) unless a body / apparatus / field
    specifier meets a device final (wristband /
    thumbwatch) or the final is a strong apparatus /
    channel / biometric head (creditcard / giftcard);
    whole descriptive-lexicon compounds (librarycard /
    postcard / trackpad / handbag / bluebell) release."""
    if not other.isalpha() or not 6 <= len(other) <= 24:
        return False
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
        or other in _ORDINARY_CREDENTIAL_WORDS
    ):
        return False
    segs_list = _segmentations(other)
    if not segs_list:
        return False
    if _descriptive_cover(other):
        return False
    if _is_attested(other):
        for segs in segs_list:
            final = segs[-1]
            if final in (
                _WEAK_HEADS + _CHANNEL_COMPOUND_TAILS
            ) and any(
                seg in _CHANNEL_SPECIFIERS
                for seg in segs[:-1]
            ):
                return True
            if final in _WEAK_HEADS and any(
                seg in _BODY_APPARATUS
                for seg in segs[:-1]
            ):
                return True
            if final in _STRONG_HEADS:
                return True
            if (
                final in _DEVICE_FINALS
                and final not in _WEAK_HEADS
                and any(
                seg in _BODY_APPARATUS_FIELD
                for seg in segs[:-1]
                )
            ):
                return True
        return False
    return True


def _foreign_shape_release(other):
    """Unattested foreign / mineral morphology (B4-R30):
    -ite with a clustered / digraph / doubled / y stem
    (kunzite / diorite / tanzanite class) and digraph
    loanword shape with silent final e or final x
    (bearnaise / veloute / mirepoix class) release.
    Residual, recorded: a coinage built in exactly these
    shapes passes; every other unattested subject binds
    by default, including double / digraph / cluster /
    run / single-nucleus / stem-is coinage shapes."""
    if not other.isalpha() or len(other) < 7:
        return False
    if other.endswith("ite"):
        stem = other[:-3]
        if (
            _has_cluster(stem)
            or "y" in stem
            or any(
                stem[i] in "aeiou"
                and stem[i + 1] in "aeiou"
                for i in range(len(stem) - 1)
            )
            or any(
                stem[i] == stem[i + 1]
                for i in range(len(stem) - 1)
            )
        ):
            return True
    digraph = any(
        other[i] in "aeiou" and other[i + 1] in "aeiou"
        for i in range(len(other) - 1)
    )
    return digraph and other.endswith((
        "oix", "aix", "eix", "oux", "eux", "aise",
        "euse", "oise", "oute", "eille", "aille",
        "ouille",
    ))


@functools.lru_cache(maxsize=8192)
def _composition_binds(other, noun=None):
    """Composition judgment (B4-R30, ruling A): a subject
    beside a composition noun (code / seed / phrase /
    pin / token) binds by structure. Release is
    attestation only: format / registry standards across
    every noun (dll / so / rpm / dmg / pkg class),
    computing abbreviations beside code only, descriptive
    lexicon / short signal, frequency attestation, and
    descriptive compound cover. Positive credential
    structure binds first (credential component, channel
    standard, field root, apparatus exact, lifecycle /
    action derivation, field-root compound segmentation,
    non-attested compound subject in either order).
    Unattested subjects bind by default, so coinage in
    every shape family (double / digraph / cluster /
    suffix / run / single nucleus / stem-is) and novel
    apparatus compounds bind generatively; ordinary
    attested words (ravine / cay / cove / key / touchpad /
    dancepad / keypad) release by attestation / cover.
    Residuals, recorded: single device nouns (sensor /
    terminal / station alone) are descriptive ambiguity
    and release by attestation; foreign-shape coinage
    under _foreign_shape_release passes; a rare ordinary
    word outside attestation and cover false-blocks."""
    if other is None or other in _VALUE_NOUNS:
        return False
    if other.isdigit():
        return False
    if other in _DESCRIPTIVE_COMPONENTS - {"text", "message"}:
        return False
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
    if other == "key" and noun in ("code", "pin"):
        return False
    if _word_set_hit(other, _CREDENTIAL_KEYS):
        return True
    if other == "word" or (
        other.startswith("word")
        and other[4:] in _VALUE_NOUNS
    ):
        return True
    if _word_set_hit(other, _CHANNEL_STANDARDS):
        return True
    if _word_set_hit(other, _FIELD_ROOTS):
        return True
    if _word_set_hit(other, _APPARATUS_EXACT):
        return True
    if _lifecycle_binds(other):
        return True
    stems = [other]
    for prefix in ("re", "de", "un", "dis"):
        if other.startswith(prefix) and len(other) > len(prefix) + 3:
            stems.append(other[len(prefix):])
    for stem in stems:
        for root in _ACTION_ROOTS:
            if (
                stem.startswith(root)
                and stem[len(root):] in _ACTION_SUFFIXES
            ):
                return True
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
    ):
        return False
    if _foreign_shape_release(other):
        return False
    if _compound_subject_binds(other):
        return True
    if _descriptive_cover(other):
        return False
    if _abbreviation_modifier(other) and other not in (
        _COVER_LEXICON
    ):
        return True
    if _compound_segmentation(other) and not (
        _is_attested(other)
        and any(
            len(segs) == 2 and segs[-1] in _WEAK_HEADS
            for segs in _segmentations(other)
        )
    ):
        return True
    if _is_attested(other):
        return _short_coinage_shape(other)
    return True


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
                            and not candidate.startswith(
                                _CREDENTIAL_CHANNEL_ROOTS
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
    if set(components) in (
        {"key", "code"}, {"key", "pin"},
    ):
        return False
    if (
        len(components) == 3
        and components[0] == "key"
        and components[1] == "pad"
        and components[2] in _COMPOSITION_NOUNS
    ):
        return False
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
            or _b in _VALUE_NOUNS
        ):
            continue
        if _compound_subject_binds(_a + _b):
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
                        any(
                            ch.isdigit() for ch in _joined
                        )
                        and _joined
                        not in _DESCRIPTIVE_STANDARDS
                    ):
                        continue
                    if (
                        components[_j] in _CREDENTIAL_KEYS
                        or components[_j + 1]
                        in _CREDENTIAL_KEYS
                    ):
                        continue
                    if (
                        _joined in _DESCRIPTIVE_LEXICON
                        or _joined in _SHORT_ORDINARY_SIGNAL
                        or (
                            _is_attested(_joined)
                            and not _compound_subject_binds(
                                _joined
                            )
                        )
                        or _descriptive_cover(_joined)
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
        "satellite",         # author hold-outs per family, not named in r25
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
            not _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            and not _word_set_hit(
                _w, _SHORT_ORDINARY_SIGNAL
            )
            and not _is_common(_w)
        ):
            _coin.add(_w)
    for _a, _b, _c in _it.product(
        _syl[:10], _syl[:10], _syl[:6]
    ):
        _w = _a + _b + _c
        if (
            not _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            and not _word_set_hit(
                _w, _SHORT_ORDINARY_SIGNAL
            )
            and not _is_common(_w)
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
    # r30 matrix (review 6421234975): B4-R30a bound
    # sibling escapes -- novel apparatus heads in BOTH
    # compound orders (the r29 matrix generated sensor /
    # terminal / kiosk only as first element, so
    # thumbsensor_code escaped), coinage shape families
    # disjoint from attestation, lifecycle fresh
    # derivations; B4-R30b legitimate baseline at zero
    # false blocks (ordinary attested words, format /
    # registry standards across every noun, descriptive
    # compounds, segmented shapes); B-TEST-R30 generation
    # dimensions: specifiers (body / access / channel)
    # x novel heads x {glued, segmented} x {code, pin}
    # x {specifier-first, head-first}, coinage syllable
    # product filtered disjoint from attestation /
    # lexicon / short signal, legal semantic-field words
    # x composition nouns. Author hold-outs in every
    # family are generated here, not named by any FAIL.
    _r30_spec = (
        "thumb face vein wrist hand finger palm iris "
        "voice knuckle access entry door card chip "
        "credit gift smart bank cash charge security "
        "auth login transit"
    ).split()
    _r30_heads = (
        "sensor terminal kiosk station dock booth "
        "router detector gateway portal server network "
        "cloud forum session node beam"
    ).split()
    _r30_blocked = 0
    for _a, _b in _it.product(_r30_spec, _r30_heads):
        for _key in (
            f"{_a}{_b}_code", f"{_a}_{_b}_pin",
            f"{_b}{_a}_code", f"{_b}_{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r30_blocked += 1
    _r30_coin = set()
    for _a, _b in _it.product(_syl, _syl):
        _w = _a + _b
        if (
            not _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            and not _word_set_hit(
                _w, _SHORT_ORDINARY_SIGNAL
            )
            and not _is_common(_w)
        ):
            _r30_coin.add(_w)
    for _w in sorted(_r30_coin):
        for _form in (
            _w, _w[0] + _w, _w + "ris", _w + "t",
            "ya" + _w,
        ):
            if (
                _is_common(_form)
                or _word_set_hit(
                    _form, _DESCRIPTIVE_LEXICON
                )
                or _word_set_hit(
                    _form, _SHORT_ORDINARY_SIGNAL
                )
                or _descriptive_cover(_form)
            ):
                continue
            assert _credential_key(
                _key_components(f"{_form}_code")
            ), _form
            _r30_blocked += 1
    for _w in (
        "disarming unlocking onboarding offboarding "
        "rekeying deauthing unenrolling reregistering "
        "reverification deactivation unbinding relocking "
        "rearming counterbinding disenrolling"
    ).split():
        for _noun in ("code", "pin"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), _w
            _r30_blocked += 1
    _r30_legal = 0
    for _w in (
        "ravine cay cove key touchpad keypad dancepad "
        "riverstone pinewood snowfield harborlight "
        "pricetag potatochip casinochip pokerchip "
        "woodchip nametag dogtag luggagetag postcard "
        "trackpad librarycard footprint eyeball handbag "
        "stopwatch watchtower phonebook meadowbrook "
        "cloudberry hummus kunzite bearnaise veloute "
        "mirepoix lapis oasis status campus focus virus "
        "census bonus meme rave halo feldspar daikon "
        "tempeh scallion breccia chalcedony rhyolite "
        "schmaltz siltstone diorite tanzanite"
    ).split():
        for _noun in ("code", "seed", "phrase", "pin"):
            if _w == "key" and _noun not in ("code", "pin"):
                continue
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r30_legal += 1
    for _w in (
        "dll so rpm dmg pkg exe war apk ipa deb msi "
        "bin jar class pyc lib sys com dylib rgb http "
        "mp3 h264 tar zip epub 3gpp"
    ).split():
        for _noun in (
            "code", "seed", "phrase", "pin", "token",
        ):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r30_legal += 1
    for _w in (
        "dance_pad touch_pad key_pad river_stone "
        "pine_wood snow_field post_card library_card "
        "price_tag potato_chip hand_bag foot_print "
        "eye_ball"
    ).split():
        assert not _credential_key(
            _key_components(f"{_w}_code")
        ), _w
        _r30_legal += 1
    assert _r30_blocked >= 1500, _r30_blocked
    assert _r30_legal >= 300, _r30_legal
    blocked += _r30_blocked
    legal += _r30_legal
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
