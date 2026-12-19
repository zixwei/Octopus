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
    "hotp", "sso", "imo",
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
    "m4b", "m4p", "m4s", "m2ts", "m2t", "mts",
    "asf", "wmv", "rmvb", "rm", "ram", "ts", "tp", "trp",
    "vro", "dvr", "wtv", "ogm", "ogx", "qt", "movie",
    "3gp", "3g2", "3gpp", "mxf", "roq", "nsv", "flc", "fli",
    "gifv", "mng", "apng", "jp2", "jpx", "jpm", "mj2",
    "cur", "ani", "ktx", "pvr", "astc", "hdr", "rgbe",
    "fits", "fit", "fts", "dicom", "dcm", "nii", "mha",
    "mhd", "nrrd", "vtk", "eps", "psd", "tga", "pcx",
    "dds", "exr", "cr2", "cr3", "nef", "dng", "arw",
    "orf", "rw2", "pef", "sr2", "x3f", "iiq",
    "eac3", "utf32", "wasm", "jxl", "oga", "spx", "ra", "gsm",
    "dtshd", "truehd", "atmos", "pcm", "adpcm", "amr",
    "awb", "dvf", "msv", "raw", "aif", "aifc", "caf",
    "w64", "xi", "voc", "vox", "8svx", "cda", "mpc",
    "mpp", "shn", "tta", "wv", "ape", "ofr", "ofs",
    "aob", "mlp", "mka", "mks", "mp1", "mid",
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
    # config / data / document / font / model / audio /
    # image / subtitle / currency registry classes
    # (B4-R31b): format names closed by their registries
    # (IANA media types, extension registries), judged as
    # format classifiers across every composition noun.
    "toml", "yaml", "yml", "ini", "cfg", "conf", "djvu",
    "tflite", "dfont", "lwo", "usdc", "usdt", "dai", "btc",
    "eth", "xrp", "ada", "doge", "ltc", "aax",
    "ktx2", "dsf", "dff", "xcf", "qoi", "aqt", "ezt",
    "gsub", "xas", "og", "sp", "te", "sqlite", "duckdb",
    "protobuf", "msgpack", "cbor", "bson", "srt", "vtt",
    "ass", "ssa", "sub", "idx", "properties", "envrc",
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
    # Camera RAW extensions (B4-R36a) are not
    # descriptive standards beside a composition
    # noun: the uniform rare-CVC class binds
    # (raf shape).
    "raf",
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
    # media / activity / instrument / drink / animal /
    # greek-letter short ordinary fields (B4-R31a): the
    # dictionary tier for the short regular shape class.
    "meme", "rave", "halo", "cove", "koto", "kora", "duduk",
    "suona", "mbira", "ngoni", "guqin",
    "base", "rise", "move", "lose", "love", "vox", "lomo",
    "watertower", "controltower", "radiotower", "celltower",
    "firetower", "clocktower",
    "boba", "mojo", "kava", "cola", "coca", "gum", "salsa",
    "pesto", "farro", "aioli", "relish", "sard",
    "ice", "hen", "cod", "yak", "gnu", "eel", "asp",
    "boa", "alpha", "beta", "gamma", "delta", "omega",
    "one", "two", "three", "four", "five", "six", "seven",
    "eight", "nine", "ten", "eleven", "twelve",
    "sigma", "theta", "lambda", "kappa", "zeta", "iota",
    "ham", "jam", "pen", "sun", "run", "fun", "bun", "rum",
    "sum", "dim", "rim", "fern", "wolf", "oak", "elm",
    "ash", "yew", "fig", "ravine",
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
# Frequency attestation lexicon (B4-R31b): generic English
# frequency vocabulary (wordfreq large_en, every entry
# with zipf >= 1.5; tier 0 = common zipf >= 3.0),
# front-coded and zlib/base85 packed. Attestation is
# tiered by shape (see _short_coinage_shape): a short
# regular shape class is enumerable, so name/noise
# attestation of a CVC / CV-CV / truncated -is subject
# never releases it; longer attested ordinary words and
# descriptively covered compounds release, unattested
# coinage and category-pair compound subjects bind by
# structure. This is a generic frequency dictionary, not
# a domain head / specifier inventory.
_ATTESTED_BLOB = (
    "c-nNm-ID7_k~9Vu0g_dxdseTQ1hNPe@x#VXvA{cB=`}QFGTUv*R<hN~bRqlh&VILgCWX64f^~XEW;5NV>l8sCkr_W89v)f9b|HHS"
    "**@&@uq(pu5JJ5>+W-1$cc^y<`&Uu#3j0@H<4*_vZEpX)ub)5KH@iK4G+yk_)9&TGvkUIeyO%QCm-d^nx4*;R<n}jn*uCK6A&k3X"
    "<Yznk|7YmuaEZGY```O+A1C`8`^}48Dvb8~_T!qD<@e%Sn%&FC?&WGfoa)_6YhO5w_Up|Wcu)3&X|}H$b}t=2Xm=9%efhY1>G>nO"
    "u6?2&+Ijb4zjwnz;3sxJ*QiVEUhFervES`Nzso<vc-@^Q+|T}EKgPY(i~aY|XGK%)is7@FOIw&}cNpwTZn(sLwhP)N)_(Ug=^>gw"
    "7P}GL+>9T*Ed15`?&Xt@YJXVyi}p3cWw$%?EuHxk_NMaM{(s%&!!E~n+uOmtRrZB>vn%W~?{?KoA6on4$6yaK^!6wHN_LD@c5M1f"
    "cI;w5XFsOh(ca93H}D58H}3M%u0L~`^SCQ)6W~|vYh#6P*w5d7_&VWX@xA>8Pt=TDpRXp^@~zxg_Sb{GWA2O0?!oreE}v|@c83aI"
    "j$g1#=4-?Q=ac>CXVbR$NmfjJWmtz9|8Y1k<GMS%54I_aIXi@Nu&rvJSSsFm{M;RyU{`yqvR8Y`-J3n~Z&QZX@Y&d9)@=Xt&$Klw"
    "Ub&C=iLbh{4bbk2Hei?UW1AJ>(L8p=HB`2B?B{dyZksmL*bBI=65n*H@Wfcs-3hNC{k=WEy&zkp4A0ou>&Ra5d$?I#43BF&sGN5P"
    "ypo8k9B`GR-7<djGukHNa^eBEyQxFhRJ<u$>*LsTe#hC#UP8Cbp>4x?yUl!j{?Q&W+9TR|u&snAuk_;VYwb|S%b+9DW_WA1z{i2_"
    "AFmf5Z($;eX269C?C#$F^J*Wh_<~CugR6Z%Uqpzb{YvqP6)A_&{x}ZZ+1|jbZHg+4cHL-8bDHYL{+z$Zwp#6~D_;90e8#@F|BU#r"
    "c3A9seVA+f1pl-pww-sF8@u?M-Q6_Uk;`YhJ^Kyp9NQxKI?eYLn|S6+m~q#(%__VK+o=!j&c39<F+(H!Vz#Ya`iq&YeB~>yY`Hu8"
    "`A3ZQ1r071`gOq#ecC1Kc-2o=yz&8yZC`Q3WluAf?xmr5oolmqJgKd%X@=uti)gp!FTh^)CCfi>5gY+nm!{43AAzPUk9L6b=G`7|"
    "ZsL?3Y!`R-(>B_J<6vKK_zP^(882q27W~jYHDSB8xB;_HcD|d%Z84U`e%zex8Et)SF<w4mX(tMcdT8z8moadK&7jyheYw`*fwQ$c"
    "^)$C3ttNiowrc*s@y)OqnyIt5!)-FdCiM9Cez1qV+huuC*oc*;d7?Fr7k!y+*L<G2_`}%QkvTPd;<t5oYS+xn^xphIwyz>h!zEM$"
    "7pR$PS~fq4GHzHcoF&}Pk9qgo1YgsKbIV<L<X`^4uC1_puxoMi7ampHSEmT;mYdzN3m46MC>vb#VB5!xyWN>N82k9i-p418iLEJ4"
    "v|Z$CN7K%W?WW8Qw~jRq@yN@;7TNuu2e`K4G7d}c=G5-Ue%(BU?aJHk<qx?Z7@8`aNBcv?mthW|Gb3KYdeY{Y4H(|v?LF-9)7N@;"
    "`mg_KceppR*$cZpU)af4-flNL+1|jt@A9u;|9A}Cc)=dYtP?lBdE;Z{3#kXtF@jwSRc5F3AC2FBxjnZ~cHnp9kB3=$b9EC>LOXPH"
    "0ON3lKMUB$_FMMycsI>t4{(^wpm944wlerDe#4QD*USkVU8|eQ?Wmc7wMC6|2>9KIchkw925#nqz4yxg>Njj`TAY2;&vm4UHoLZ9"
    "zv6Rt*W1b*wOrlqb%vQaw$V1B9l=j53~oj@FrMLtY)|pj)0X$;isOGAlTFVK_7-%SZuYM(&Ss)sZ4cSCEF@~^mUpLd+8#8IT{D<F"
    "F8a;PHGRax+J(&k+EG2>Blz`K?PI%nY{p`l;92aH9JmTIcDe;rCwn1SilwutgP~4rVCyXUKx}b^fr>3GyqWOA_QQw894$gSTSI&?"
    "eA3J%VqjoKEGtGlnQgHg4{0lt9kIg6<l=>Xx4QesgCWihA<jP57Kwc+)UiEnyQdoPhAqOF?C9@sDZ~lz$&oJ9-sUUU;^o1UX7~Qz"
    "|F_+)RCvVbs0nsQ^6XuNV>^cISY{{tWV?IA>xD1Vv8B(2G0m|}dizy|BeunU{@Ec|usg8@+1pM*V044Ug)P15UrSpK@^!G{Ib#TW"
    "){&7;%NT<vwrf26Ovm>yxf8;J(U-y6%rUc|#r}l2B~#pDuXbdJhAm@P{@uQzpTFCb?6BDSoEY)!{KE)(Z1dUo-54S@Z8O7u+ACbS"
    "OYto<f84IxpefSGV743V=VBPKZ(u;Uzqz%spLM}(yP%m{g)F=X%=N2n!B=w#KkS}p8*I<OrXb=x!MfUuuzQeI$4f99fOytiVgB<!"
    "5j=&aqd_k^cMMGjd-M9-@@Aa%S8x2D*T?t&!nwXibIx#nhl(#6Rx*_4ue+hLYh^zwEG_OY`(gM0`;`5F9p_&@*U?@=aSMGD@outL"
    "2F>;wUfuYw3^VOyHM<iR79mac7N6IC<468x-*4{ORvR%#rggWScr+7p$zE+ej&fBDsrech7(RW+VplopW#YB`Zr|L(j+gd_8DIR2"
    ">~SRF@C(~B_;$PC7<nS$14oO(V`V|hi7SSuIl*=EMZss&zNJuf_ZncU6p!MV&$P=h?AUoaFo!Bjo7!Uw{WaqVdj~UuiHOZWZ*`8n"
    "{r1v^f4b-2?2ByQV|iid@UTa-U9-%y8G1Y1di7jxnB!qYY?$FTMp|a17j{MLE(?h|K43lvgi-fsp(IXewdI94$PA5l$_n;14}RX-"
    "Et*yAhD(dMDa+5csJ2b_JS7aF&is|rf+!pttzK=j73OY+8xmhzOosoDp+(q^6~q-n8E5RWqKA#LA0OwjVa8(@;Yyu&I!jAV&FtH`"
    "w>KH=P#rC-jrhp{A>qO9s~je~GX7%<ZBwo-{O4>|WqQ{~EY?7fw0fMo?@}(EN9@0ekw=5b2TvR({0shh4UCE`q&r7NMsj?4e-21-"
    "qenDI1z@I!EoP3Nuot$+vlKwsVaVhSZEwoncrei-_NC#)`Lr)CE_72lJYxsH5Otbc<S5lR-24^?d^fD`01Hv_ZNQu1LCtR4>u$=d"
    "cyCIX1^Cy)D)(BL@yhWX_KwU2!o(p=wmaaKtdQ9tmz)QCQkY#&k0;^{XFAHrM@L9dAh)uhIOY6p0A2#ax#9_sCk^*DT0BLI!{zvw"
    "$#!@4i+QkT8P<wlVu3%df$ZOYyksw3=3qdx#mm@$jE0F=v?~rR;@iM{pbVD<Udet6f4?77+S4=ogr72xxiBlT#e+?TbEG>262j{?"
    "Sa*v-_X~moxO18=%cg&?o7>Z75OkPI8s}HUKyS2R{5wmBwoS16bq8R*8jr!VS6JQ|JL)idqU_epLts2{xbQI9i`rwqc0<n)>4)9;"
    "aZL&LIm`-z1#Gl-S`dv~0!#tTPv79(biCB99?lKIot8TQ&aU8YTK&8pa7t~3j?8%*9aDv}#I8J+$|Fw!f&y+{yW0NTE<!XaS_=YY"
    "cmWqeMRH0AJMf0+`{ZZssViB2J2U0j+_16jH$I8b!3rYHk)=P;2EzUkh>6)V?8Z`>sT+5PuN|Nk`z+)CqdoYH3)rO)Zko3?>xz}b"
    "p=T_Iy=a#(hXUXvg9W!GY7tNRVM+nz(Vgz;>6s5Lt@VV{R*ZmwUh#gSelY(MJHx$r;E{9PCPHEI8*zl$vaDv0=*7$yf`C3)aC(Zw"
    "9`-lf<$^e8=}U7l=1kx}f2WV*F0cDI6LTzhd5c-$LAXBqpZ^gMj3N>pM$5!K6fIlF@kS<=9({Z_sJqHRQx7@ohCbtcTpHkRj+hL3"
    "<93y+E>trcKF84x(tvno>44J!YK5sI=mHlHTMmDM@E0J#o#ACc$K!UkaC~gxVdvi?I<?d?1$#%>-{c~ZzaB=1p)O1ZQx=Ht7)D3o"
    "JeCCjQ9m()z1|CA+QFiyBV4E8GyG@XZP1zh84jTt(xzwTFlm3Av9#Cf7E_>Jd7V6E%f8`WnZ+5|t8d{9HzS{*u)|ltd^w&ig_26a"
    "Gmj;YSOEJaAdqcBFsGRyD7U#kYUDQ@mAk>1G2c%|3mbo~agG7fF>Z%}YJAHc1YksA-C-SI-H^T7mOxq%&&-ssOW#Jle_MQ@7Cnx@"
    ";2Qxu@*07xx&tl{69nuCCI>{DV5N}90O(>wVHOSW&%oS-`(}ZY!p14qhPI>(V`(vnxr4vqtqW)EnBN>{7|p{v!0DOi!>4Sw+t1z*"
    "gwNxEFa*)bVTDP>w^$xg_;y4l^v4n`!%Yzx){-DPPF&~_H`qDF-R|~xg3w>wL=hmcVi4>h#UPy$zib~n_}o!JoRWIGReB`fx5O{9"
    "v~#tGENg|EDih9jW-Rb33zCi}kj`MQQzz!)?*quOj?W%x=PiEO%9U`WFr|Gg=LTB^0UGSjIM{Z!4gWT!qtO8MGXoxgGJaZALJ$1&"
    "KPOZs_7>s+1~6MIVB0SDiA)W7w3*wc-=cdOOBngFe|kN6Ori7pMPLjZQTWG9PiZ24_s0r61U3Xm{F5PpIrv|5K&ElukO{^gZ&+qV"
    "$nXs)bSQmCz|-`T5I@vT5SCaVj6m;9L#KpbkN-QShv>zAYhI@0@fw7$Oo|lpSk#VuVE0?K`+=wU&EBgeNWa;8{hPhGAC~m~PFMkf"
    "Y{CT#I>(dkyH<N+bqkjQf8;%Bubk*jrsnzF$-D^9lcNs_vB5UxYUE$|JNOdp0(+{)Od)`l6wsVf8nwaC9+3q-DN7kIL$*H?q09wO"
    "B0M65!j;b7&4%Gr6Zge3b@UJ1jSa0mfM1xY8*Mt0aac*dP-QsDlBe@v&m;3)aFu93j|@&71<lVJXyYCVy9~>8<rm=YiE|=q+e$mb"
    "&L2YP=DkOmEJb9nu(nxuugY=ac%kb=+A<Cu(=t1a_DjDFW>s#;d|=g62!PFjvLhhoUf~ZO(GHXy10aUS8y*}78V<7r{6erCS=_sw"
    "tDpb#F8}#=Y(8_m#H=TVW|m#5d^e0|rc*p>M}MRnUmSjQR<yx#$ai0#36+@=tn$QE;wTq^kZWODTGYdkR?Xh*8mjmKnArluPg<k~"
    "pgdEmqWnujlmg*~zj3ta77?^vI0H@zGXbl?kQJz^paI}Eu-^!G@as%BUPpoxmQrBd-+ZsW0{+A0eh7%gY9JuPA(?_=GYjzm3=+7@"
    "4$X!XF7nOIgm2kkk1Tx=zaZ0LI6fHn4Wq7Y!8rg9mE~Fn)!(BMoz^2kSwhQxZk4cGFp?da@q1WW28-tprQOjO|4H;~={%gG?M=jS"
    "p1H!@#w%WbHEjr^?b%Bmi5%KLfBqZ7_@95a<{Wm>;yDC3FD3JTY@CkpKuos&C2pPz{+N~xE^cHzGJ6Tw%%5#8mZq<?n2r4$H4b}v"
    "{|)AD0NfiCpBLqDZIdplBHb;){<FdkEpMM9HTbas_3>7lf~YP_wK)-UVXifj!LmefI%LT&PReEI9^o6zqs`{z3m#Ye?b=(~Q)WN-"
    "8vtP5+hMjZZd%ln2>0Y4k@#-KqkZ^lEZjk~HF1xJ#r%eS)myN<jK<Cq_Fire4=|f~m}W!;#mG&GxTLYWwG_<W>LV&txtaTffkyoZ"
    "MJ~&z%mH)5?3as0HdA0hJ)crCR@Q6F_hL&o+~}a|I7b2bWo97(62<HlYyAdLf67pNk0UaPn$&=y9WJZC2o~j0i0Ag%y<>~)n=4)s"
    "fFLt54T9oKC@)`a<q-#h!jaYdcfLj6`~@J?6$T+0a$B69k%3u0p7S5m6Og650zmc~?%Km*1h}{sKH63&1USr2TZ(kP3ZKo4wa#1A"
    "!FhP6>|2?@z7rWO9hi`{eC+%NfLU55o*|=tBEzT=!T)Ty^}Y=)O2g$9Aj|v=T2eZSJQ)5C(T}Bw47*W}2!BP6OB$;!1ArBXwmW2@"
    "$ACIFV48kb5oi)4q{scws+I2RV2*>K*J;KdCq$M&fIL65OQA>zM;%*>GvATiI+jDErNm}Nneq#9^$;wdUuK{_c!M2IEY9dz3<|`w"
    "!^}%O3wGvwd8>0hESDNPw0*isJLyc8;v@jTJY>MrB8xrrb`}v*jCPiKa06IuI_VT-M;Ku<MR~<Y*IZdoz`)%QPWvAVKtn{hIOH*?"
    "=3>FdJi^_+FBZz+s`&?E*ZgKDgGa`pPdxb^rRf~cehUfBIMc}Vx4{B8!2(R)&J7af0|M38$cPh(27;6KciYDN!KEGUJM)Umh~3hG"
    ")Kj$0d&CB24l-V&?TWdkLFflXWp?1lnF$6k&%x|U9SH0y;y&HsA}82GU*q4H8IRoE2e3illiG?W(Lx||!?WkJILDtn#}Bgsy9<-|"
    "Dn96%MfVXbb}+|J2r8doW;!OrXFPxGdh#9k698VI7TtpCLLgF%s(Y7==JH{}ehR3ifvIyxB5JYd?qJ_JTgu?IcZFefU_gfJdlmT}"
    "I+0~Q@LKye)Wb;MG&p9B#4-}FM&1Nhgyg7WmAxglp*t;c(2-2q`r0wC0^Mw6>I=AQP&pdk>cJz6Sazt}uuKja@12G<@-b*9b(^jE"
    "3`X%ksvT<`_6Vp?Ei+IWnloUy7D-hWMW`P5u=B3ik^$4FN;+FSfvQdpD!@OnTV`BFY=z>Am=sv_K_yz2>dk1erlh#nf(SY@dnNG`"
    "<pSZ~$~f`v#3G}WF{3}ay?`}tnWEzr6DGD@Ks?p9v;FYGs*KXb4Ir6SC;yeaa~K@$1Y~g=;gA+(Q4Ns3Gx!a6=1QJD5Oj<!P;R^<"
    ">>uAfg4CzS6~r$KqzTLBz`zSaw_fVT_4hyjZDR5vRJdnMpc-DPB*BFogpjf>@vQaWZ*qiO72&hOq0zTecyZI$_Dl`13lxW!k)#r0"
    "#Z!t`&X%?076zJSXBMd~gEeC6!30jw4(jNYhkT4JUsXn)gi)db)T)?pUI0<pM}7l3f&8Lneo!o|Dj~}F4d?M+CRX>~o**CyFf*3l"
    "?Aih0n&4p|`VAndvW}h76CC2wz5n}QaS6)vh-N@*vc*;Xe<fJXN?b(~IzLkgGtsOGj}<r~r0|$&Z22GdiPcuDimi~b(Oyskn~T!q"
    "$PzH<L~R8x3E$M#0cZH)fQqP1Ky#;=(Y`Gk;Gp8?zccbx&G}Qb!3e<U<>!Bk<FMP+-+)TkCj^D>1SXMq)c}Q$mfnWltL-#0iYf&-"
    "N|4Nn0~XqU+Fw3sfk@sY=v7(R(2GJD2Edp5kyN2XrsCJu*>~RPsRlCzN3BEjhK(~1Bj3Qw$3m7BtYq@bps7VrI<aJvY9E$H+K(68"
    "S4~I+BD<A>U=C33K7NQ0cvx59Vz$GPQ3J>kim;FV>vqh;1#iJ#VNYTaa9S|}M_v3o1BVbM{dlivi<O<BAF!r>xJQKn0j<Ti#Yf<!"
    "UOt18j=TN)<>$Zeb`7IRFi^YelQQe+M=c0ekZvH`(&5!UBf-idIM$M%l@Nz3H#`!12%Bw+B~7?e7rYR&UVt=PneZOwe86cYo=gKd"
    "G8e{MI^#u&Vr#23EjZ73{zS^GHZWCd;k2;5s)dooeC(v7SRkt$m3=otgS}EmGBe?%yUf?`jPOeMaa4jO56w@)xFdBDf`1!OmBN$%"
    "{1abj@6n(B;^d78JIk%ypcI4(5GugL`}ec0Vk8MuNf@?1OJ5}`0`}&4Pq4K6b6^p^Kom3ySBrh6IP9p(+BwTDc(k+z0a{jAkYr2n"
    "Wsk5pgrs7bJ^W0ETUt6L%EO^*ocZ;e7)9ZoC|nWm%=apJ8MCYi6hLda?T$AE#9FEX2^9*M_Pp<i$Z&%V;$2+k3#_ZV-Cm=5{aE5+"
    "p<{AX#D*~|<2EyGM7HY~c=a62O)Nir0~ftuLa-G%`8B)Zeg1`|RrD6_jhPqwz*I)zfE%SDgo9hMjg*^*0X}>Kt=i0C9|`3n<X5&a"
    "&LlJ3u}|&kP<CV??yd(!J$<n6&Xq1kxcYgFW;zbd6$x#2ywNw#SZh9K(ec@PgjoVei<Qvl(1P1L*G=+I`!!3cr4kK$3t0gYV?b@3"
    "n^N(D=ue2u_oy*U!CiyWQY0&ba+RxUSPW8OP987_NHc@-O!@)-&46f?2d;n%1+#9q`=Hq<OVyV0-YbwW6@9~q0eR<_83MZ@m=nMj"
    "+}8OO*B-jT{2?=AC(pmMIC|iu_5$SxH+;x_Mp!kwz1?-ApI1WhkMzJtvkaF;ba@BRh+V1-O;ig;!>Q*nS+$KYHK0Zp7}khcY_b22"
    "H5b(Pr{(IL@ev4_o@P%xBX*)^;B<F-J`u6n;oU1H_F55}f1~!Ipsv!rMW<NMhO{!mB=hhYSnvNtu@LdGLc+7G$vcel8J00`5Ph0!"
    "EwGSRg1dMFXETLdTb5(&VOw&V!A9@z${8kFqR|#|CVPQibq(-(!-S`L@PV-$aAjhc%c#=JwX#yG@0&IM#HVGidI45&R2^FpEHE2U"
    "ov2c#XWJiXUO-HI2#Kg_zr30U`_x`#WZz%nWKrl;)&b{=l+H-sAf)vDeGsM{#5F+jw<08+&6#2w-x&ni?zQlveTE;1H@ZN|)5KPR"
    "Vj{7kQHf?zL&L~QOI0;JjDL|%3k>=Y5@4KP5xkifQo3Rv3lBUuDyRSyEQkq+ENzt<euKR$ShB3BU^|P;fWk8JJ#hHMHC7d^rsEQ!"
    "p;va+vzx>T?<n`+CEjk!qYh~&gN|B&v_@)Ax1s2)K^!bNXBCSke?k(5o4VRk^x`s*lQi2;fqkZu>w+~vLMYGm^G~FOjmqbf_f??o"
    ">}$cgq4!sm0KM!|Dx5~pVp09i6p{<jM>aUJsy&eD`pOs;jRIFWltG8pJf!98tu9rC$Iy!Qav6XlBBm?!_eI}`(4O&|R9rGQ&075l"
    "^k4iG2^)EPOp^~PVtW;Uq?LY3S#h5%0@B)nWgTYL*xM@OvT&H+ni6%Ue0*Rpmi6pr{=`ZtD^m+jVuQnrchf6+UXZ20aQ|U3uKnNE"
    "V|A|TIIwet;cgifrWYV}{ro%cYo;L>1Cn_ZB>1OCA_W1Xu*~n!(2FvCAWM#z9H^#4jq5j-T2)x}N;E3G!V2%di(aP2&bqR&ni0PQ"
    "u~3{9Rl|A_<&_7MCxjidvdaDQ@3<ca3&<PidNLK`Ct=L&M+;iEa#Gfit|_bx_?yc(0F6lertHLgaVBFFwHj6N59EL!EGrd0O{)Lh"
    "7CW{~4DhPz*mmB-!wqTIo`q2ZvO-VEB;Xnb0e4UQb!4kiS=*t#AS2fk@)W?@BYw+Q^R0=sM+z@Y2#l~2{-`|?XumI`un^0c)I>Ir"
    "CEXwg1Zb+S2heFzdtcd-o$T(I6y$1nL8Z3>)z5zIWO1J*O=dZNG^E0@?T7>yd1PBcL@})K<D{re)hBud@0Ixehh6;VzY>QqyHW$8"
    "vrKCKR*FN}U6Gf^%Dp#$H9R6TA-FZW<<|zV`|FT7-$$7`+>OO^iVv1qzU9OogygR8%{!{}83G(cwb|>f4fBJ+tvzkX0N>AG-ZUY5"
    "BToHlxAA5n77+FUsPXO%OYw#y52xQ`gkN}%g0~LNuBulMqIsOZXnX-PWiVasJ9a9vU<5d^!M?GVKa$d5evP$5GbP1iP$e2K6|gdX"
    "c$mnJn94!>P#I4ivB$8jfkj0-3z=5~yaH01We|<ANjCBTdxlq1BZ(&5H8w))!<<?M@=n28@yF7L{|E0?ciF4GZk1176O{@^sKGz&"
    "VSoOKD4r3?2eL?<&Z1gczz1+N6VmsF%h4lw6&&;pdp`#>Z#7K9N`n4T;0n3#Yzt&!uH*jhp7KBfcPgLlHu4yNbiS55vWEQA-U(S%"
    "I5ddd%o&EUCW&HfQiH`tN$#Cmv=yWimg5v3oF0|In`hL3$lub1Frp^*ibe_XyJ6keY&#@{hfUX2J9i-CE3DZ3shJ7LPBF~%iDP_-"
    "^Q9wJ2lhjWSBE1)2M!<w^%tTp?re+J>7;WT)tIB~@{0i$f&x3;AdWof2WspFB5P!MJR;y5Pm(Q%Jb+b%^haeHl+G#<>zm09AnbKa"
    "e=5MSfzd!i?0)#dd8pKDH>Zq>bxtyTg^Z9akXH<G(EXa%2?1FcFcl+hUlIJ}+j+q6j(Bq*JgkV4?hRdjYR$k4JC8~QOQdVIgH{Ct"
    "m&kP9zN-fa_KjBNm0ZHgb?8wv>b-yrE2Bn(6I-Sb-4N<QZRw=Kletd&#Eg<4JA`oWd8=h1li(IC8?Zktctc&dU=4ZzmM8HQ&Oi|Z"
    "TN8F-HQ1xx;e!VBblq-oRlE}9w@yU!unOch9-VB@Hq*krQvT_6vyJjWR2sBFehtscN`Lu4vP~{I+VzO5cO+-O!AAi{ZPa2Yx+U>{"
    "Z<}H4VGdGAH7Ra2(pGxVNq542KAcf_CiZZF1TNYMY&VF#Ew@Tb)@3Uo2Ec^fHg0D@GgS&E!ate-FW6;?KdRn5HV(qyW9flKc(DoR"
    "*x$$z)uo~~ca2Zkc^F`1VXVS3k~$Dsf10(yzFCE0ewO<zc(I$jJHy3$jFA3sAv9L$D`@$jJ2l(ifX~>G4`>>#Jm#~65=Wq~=%Zl@"
    "$eu;mcmrf&**%|NM9XH$s9Vhfv)5l{GEB@_f}N@E-0GL!2BLsLod&yKsYcJ%I_{uWyldMjleR+cXKNK!fVYMP>P70ah;6t3um7=D"
    "s)sB=*^gyoGxJSzHMVE3!t9y&z`dG@!6u9q%Zx-0itlj_zH(JiXUogSYz2c?mhp~ATktPN_o+6-7vwJ!1|N17U4fr0dI42$KKTSS"
    "L#S8M(;|YB-Z5EZuAo3FTr*RG#Fd2g{kvVSwww^v6&`tlu8c|d;QzVxM=+BoL!3KR9OTJ6AZ%N)j17we{F__rTPz!;WX{>h6z>Q~"
    "oJ9oK-^FGnFN5v=Xmw{BL!*i(jV7aO?Nt%C5f`1~oQc@bswA)WCgfB|hx&z8T-aU&O8B&sbYbe1yG&$$9>pF}WTdUdqLO_t_H<yY"
    "2;eRx^uXbeHB`85cD?hZW++C?iHM$aGpDew#(p9@<;D;jTnJpIV6OzjfAp8`mz%1+S+3Xj?lfckUKij$ku;rpvO8v(T$X}wO;p{!"
    "nA~7ah%v#PhMyr~IgIa~ZsgqM1)=<dB^;_IKfMTOibc8651vOKwhT5mz}nb9+$fU`@hlfU84KVxc#ZH78Pu?knyE+~Sg56+FWv$4"
    "nK@W4HJT|86LXHq)gemezwn@lco60lY`tSFY^x4B%b--z_PukFg4<p|fVSk92(Mr#y_ynIF^~~!Uj&hiaSPuGN%kddKjj=6#|yO4"
    "$Y+)%tCyB$Ew?}5UvsEtRpAc)7KG81l*_oXBtshR5gA&uSn3E?!C{!1RxDC8P+2ananWSlqLZpWjHA$}NodaVO^_(eCS647et^Na"
    "j{};YpdK*FXJx4a=o>)8O}i$3R!fjpm#i3ppoY;)9pfwMUX)6b_Hnur@Y-wn>c2#IOr-e5c0gfozsT?MywhwrU)!z|eo3fVst;_~"
    "VB7EHIS@9+h@b2uF-8j+rZ|)33j@$PPO-l((}s1%E4abP;@=yDNA~K%uZ%&ovk|Fg7L>z40I@9A;HC~H26!$oKcZHVY7T_}7(r2D"
    "53-O<DFg(u6@N35XG0!0(}(>Z4oVe3+09g*;EO-)aKV$s8{=xkTlob9DqI{@OO$k3%;0u_g|#1C$sxm?TI`#zEgEEe@db#*Z#{ob"
    "Xs}djK|Ekb!ot$mj$K_Mq~qv-rH<Hi4-F5GulI_H&bHYnmV_BA5K_O?JpUJlm@4_CHkm0Y5wJ0`wHy5Tf5H8zkVe6SzESmPvW+`t"
    "Z*a+GZGNDHfM%;$UCB4k3NuS1R*(#t@BIlv6RY?&j|0sI8uAcAfj|cUJijbY!X$W>ucFiP6^W}34v&8PX>lqp_&R4SztJGOV`Jod"
    "xS&paYurKOhY1;h5(dL{S`PdT2;uo~0hs{5h3mwOYtmv_lABprRZ(1ZOp+PwmdvLz0Mx3pt*zIa=R|0$2_*}5LH!Zny9?0NQVxlO"
    "yUbjjGK~{iY&ri4NgXE$C@ZPPC|J$v+586*03sB;{(6|PVH+2`Kw3Kr#vqh6oEy?^%0?ltJ1@YG@ImMe0W|_Wryc1jWGDUFBzzjY"
    ";REe9uilwve<XS1CX|wZ6^;W)4ZFkjieRM@iEvlkMy@_7iuTxeY38L7oI<8$mwF=Yaj0A4O`~W_u3-fxmig2kL8{HTd%1wWyp>`L"
    "(n3c2#p4;yGqpMVLMb$(Pue#L-)$<id{+n}yxne`BQ;u2b`})kMTu2Rt~`={2WM+sP+@7#1Jl-PC>u)KSlongV&vxi2B5=Ou}3Be"
    "#}IfAB}k^{WnLK~UD~xYKV%<8bIL8=W(!^?&)>c^S|RBksz6i_?^@Y-<6cuN3wC*B2yEz*(bF;WH_tUW5^_e!16Fp@!s93~WBOht"
    "s%~IR#*^3F@Qad-f*X_Akh2H+N{y?thYO)!gk<(akPZqo;aiVefVA|gxAct%Jt<74hXd|ZqVxrA7hwf!#@?}^Bz*+NsTU8PJktSz"
    "7Qig}?k!mcqgbtGVsS8TMi>le39WQm!B+h&>HTzCbybXqX;7?st7-A()bMwBq%K-0eyHHROhek-cs%yiX5Uz&8H{U0j&S^v#uH?r"
    "O1m4n`xJn);Ozkw%rd<m!kSA=5Xr=1^B0sv2n^0@c>W>ZeU>M96(`>eaf_0J=X3=+e8I~bBvjIp*JXAD?+?A^=8n+JG2#Qqm4=FL"
    "e;CCwQX>1-FsaeK<CeM7k$Zz8KB><b&GhUg8->{8U3$+kqQzJ7Acmz?AxAxCZ41h%JbymBtjc#nZ4vqFPDMei=+%z^w?O}ny*LXI"
    "CXghk*J32EVXIV81&jGc?0QwF$8aSB4T0ko$Gda>howwB@TlBQaC{`>suM&I#<!fF;ve8;P`=EPY{q&k`D{erZFSkni}=p&21cd="
    "J@V+rgohm)_~=b()cZo>d#l;njq2xv{0vd{_rQ{Xy~f?H_v*A+5fQc2%^d-X;Ib`C7aeNHBl>yV9oSEQXM_!nnZP`5oJp0N5mk<8"
    "=w+xlUQzNyj4=)!j>Vpe9(G{u2WR%srjE0GvaN;c^&7}!xShWd-z@o+a7HdeWEK!$|A>%L8Ky<67V;p}TfjeQRM~9$402qtoI_Gd"
    "yYLH6B=f6@-3}X(HTKx1Fob=V(RU!jY&D<!(t?eDi(w%HaA;g9CG%$R;^CjlzI}=XZxzD>Ss~(*@>Lbn7THen^U&U@ScJ522~h%U"
    "V%n^Sn+3F#7z`JcS8p{v0goT9x3-~V2hf+4tf*^2jk;Rz)lxWO?&JaUVXrt93{@XuMH~PPkS&T@#w+S>=K4=!R}WK6VG6duz#^vy"
    "v~{%f&)(mI98yXZP*H{<*2;R1SNOPK(r|mCijF|+fw7pA&%<S4v7xb45#cuD-=F`7^S|I-M%u<DX~*2WEF}kB3^M|Gkmd*|j`p=j"
    "Qlgy5zpoWEdNyNm@`Wbn*<p*ck9n$n{5~+l{%q8mjp9FBtJsam<BaH?`N8NxE}_JE+HewDkS@{F+JwO_SnnecC@wlhdq~S*^^*B0"
    "t2|6#grinM3m7NrFD#WVT2^!+0mFR$5c|~fc9IW2z&0II>5-y>*vSoLCy~B`Z_$|F>y%J^1R>0<++3JuO)BVwKBWw-j{%xKqA5oh"
    "4uDF}tSV*9K=jp7uBJ6~%L~)TQ`2OADgeof4^hX6?eZP!S@=`_rzK7I?4W*RFf`&P5P*8CpJ7w6at(DF74X&N+rnU7z9HLd4+{l$"
    "ZNsR(AgR?>u&mhyhXP+yV&~t6Ptom%%LUoT9Q#-`sQ_Et;i&RQ{6Ot;0tLbQ1_`bq1wg&o7IY-0If<Q94ODO7S->8(D4qc<=r|io"
    "=t>nZB*Jz#Xls|Y5hxchhL*0F5rAa_9LBJQ{Y;FMUXx+{AE1DPX1J2_F_VY)693WZoe6Tab_G-c@Qff6tS}j9#04CfiQv8`RSsmE"
    "i!_@O{>g)fSIiALxI$9#j`Y@xtZ1joEbFqA>u_Z|Fm$Cvls>>gNz;N!cALtwJb9!w92RVpViEu|rh;0k$rP(YZ0K||t1+uzgSsff"
    "Bv2qt2NDQP1)EhQ?LX{`1J3A)=K0O`0t8gpYH^EWN250bL+F7TjZ|KmnB1mH#eq+&>g~Z2up?z0KvZT;0zof&8%YvKs%vm{#G91B"
    "BL}z)ZKZIGt+)aZ$A$6d;bx~bIs`05HeU5O`HLXa+Y<es|7#Z=K0{3e;CKu7W<kuHp^J@vd=;S;K8UJ-y5Ojq-0_2me<gXhLW%-&"
    "^FEMLd~du=i~hhpf(-z~c#X`+T85|tpawf7WY6M93k}D9t(dkjqi3gPq(Ang%|etGK}bX^QFP`K@ufCn@4h-taLQU416Wb|yCd!!"
    "iRpyn8%nRF&^Mn{$UflLo+1iK&I=I_qmN?w+G??qXY>{Tx{6!PuqlBV5GZv9I@XAO-CT1UEmIxOY*wu5ClrU$OycnMA)Hx1G4qnA"
    "wqIy|0&kkV$`a@rnSi;lkK^tZF=D~<&dG1go}8<OMq#hB!m7iFtGc&os|XnoBU7C`jDtt%S*)!Emxw||s55s?zA)ORSUfwCtVH;$"
    "vh9YWwM_DA^hO8OEWoIuJ|Sy?ye~U4$RL8#q~I`a5R@SaSg`LbUJ6xg+NZ8pUNRGdNrW$KlO(Qx3-uqs7sz|!=lKYD3V0CzJ+oK?"
    "f0X54fK-~4E<B4?yW<6joOo7e-dnj<<?S&3BUF<?On^ojRY_HWaL_+dkemX<6JHq+yrDgYw+H!Ws6tcBq?cY()6YbD1Nxq~v}WrQ"
    "+_`K`zLYqNlIvutv{G9!bcRwErFLHw0UgZR{X()6Gsb0VaDURONj8X@IN0|yWn*1HRW<=D>F?sZo-vIv;Bkv&B-{9Cf{Zw~WCt~2"
    "ve!uIh)l{WPpM0_+Z2!OEwkPNuKKgnQN7QERHPu&(*Cu)I~WZH@scKlq;sE%M4GRi!cacm{LdwLJPF9y2y3<#VFJUKs~Uw%Bvi$h"
    "kO!|YP^FMfvueq<^}JGDvl3PH3pWB`B%UGCPD%S8cQ1b|#Ng(pWs2IQvJ`OhYDj25`LxihE$eofSZ#j5`JZEoZ|#3wq5?<<meegc"
    "g_=f3j*~l?swy}HDs{_Fks*Swm|6H=RGYs8nf|6>D173E>NVTd*J*2e1X_`ol1tI?zaV9NV*0Q2n2>Q`;E}PT?Rk8}vu*{O_o27b"
    "@u^4`i#L;blu^tQ!U!@4h<(5&Ff-J$Es0KCqL4rl&v6tbxLrP_!#v!W*a@x2n`F#kAv+`Xu|a-7VIT9o1SJnR<|7Ob#8=tXiQkfC"
    "8m`0AcQ<j$BM_p_wkmdUhs07meEEN*U_dL5;_yN)CG-u8a0oPE6kf6GPhv};^b8r4NY!hIDI9zBMw&mh1OTi5g)-6sF5)=w7k{vC"
    "^>2tHEQCQ&3;GPMZ5eL%FZNWw0kEN-;*S-Uf*<&8g#-#i9DMd~xQTypJ;T@GRwKOu_zXb`?34=+d^47$H-G^|*HH9dO+;)oj`cd%"
    "$n8?Ym@VG#lk1QUiaPDyE0@n=S1%b1BOb?I3VBsh@1raRY78@pdAIQYr}RnmRxFu=<%rCCU%$}pVlS?|-ibBadWFl<!j#z!{SZ9Y"
    "A|$a-b=^XQ<F^?NBC|Pk@I(90rJeABzab(R7b##^^u$c0SW61Tzu{>udK}7;1gisyVEP#7Jm<)tPUYBislyX06x=Gq%q>|g-HqoU"
    "cKSK2`prVVo8%|~UA?0XwRG|1BHFbmVlZ0t28NF=x3sPv7awT#>n|+dpvZ=zL7&8ru^QT5H47dGOVp$iU<uqOA@YTUWSA7v`A$&<"
    "cR`4FrK`okjDV$Y`QAeCo7IW@3U)h;2o80d<Ps%&WnN!`7wi?c7->YiWD5Y$^1p`qsr_Ja0LAIZ{GxUt7jc=vnNbSbv6#TZ@2Zl+"
    "VtF0m_0qyuii9#@iy|Asa92U%Kwz^3yR(*=P%A8x8X-V94!E-;Wz$ig?d{i2w`TO60Q%0(Goj;j!(P3iiygM2MFD-NROUK~SYVsX"
    "_C(|w^Nb8=>&9L|AI&V6UQBCQ4+Ph+wAvlHIS3Z<Rjy}@iRieJL}UV%Br69w63Tw!0NLq=5}Vz}-y{`b+hvY2w<Tm8EK7hv;r2q|"
    "A89+aIKwAY;EQg!aw82T-c4}}Q)h>kTag=WIU|Cha8~EG1R_XREZI1WewGSLK5^F#mzL*~YWDWXgZAqeX?F{>mew1RDLV;_ZXnzj"
    "VIz;=Uhq+n8Z7LNHRtp}KQ_AHUm_2a+7d2-#EJ%VLNHiz*g@4KVAEUharvI75(3sZ&dN#gKITo*cw?QAg-@x3<061?a^3Ko9k^j~"
    "{qPz)ux!{EC43Thodcj8&WndXD)n=+1xR4~J41l+Mi?ZQSV@KI?*8Y0_Gnl_fp&0tKZ^uv$mav)gj$Y;H+{Hz$79D171CmBd%_!1"
    "zv9AgjFX6+*C42wZJ{kfSt8ETrHXyEu&BV;<V#6%lFiTUJo;X-81GwUnZR^LX#YG^_8+7_*24g3W^eB@W{fe&*vS=G*l{j_71kbT"
    "(<wI{h)Wl8zgPu9Y6~|<W`eo*#D~>X4%i$9Fo*%MP74JZe*QbM#oge_H0%x~QeQo_Xk6#wJxZku+)ySqW5ePSH5~R!7c|_2*FXUQ"
    ">rBQG_m*9Cksw6fprL1G_v+s4&mcAzH3reo<_*T-B38`qM%=v=7lX?py==>H3BgI8E_Jbvr2PWbX~=g#US$3d!gtT&uVYI*QV4yq"
    "=Z8coyp!Icu`+{12l>zFqdWjDRRhS+Ipf{Fr;?(2_0b6A2fuk&Uw#V)534*Z!m_<^CJR1J8bZ^$^1-GYKuSt0Ju<=G*j|;_`S!9G"
    "Cm9LB6!x9=DaZeb2zUio(%P#y+$}YHxV_ocPQ5sLE=H8Dt(N(?8`ok>{r}kSDCezSzwGR_ulP%B1<Th{nGs1hbLtqRXX4*%*2-DB"
    "l>M<Vgjg92;;p7=`Y9Dc%HV<e{(`pID;&n8(*JF^jRS=V3)x3YWqYQICvq!>>`)DOi!ez7gaN;k|14d{;=<Q1($kxRALQt|7KF>M"
    "NdxQgT_8f^Fc|*%oSV3eEF=*Eyg|fKpkri6b@)Q=%wIU@MK!@SaVM%85=3e_R^SA_NMU=0%pMdF5W=HQrRo%Yk)<17I0I$iTZOU>"
    "3JzD&cBvC|O8~i@4wQ#Pb!(sLh?i`NfxH~#3p^}<Y3vhM3IWC)$t00<5K=aJ$?+FW(xM}IQ>mr2k}71a-uKh~H3!m{QpDfM+L@0p"
    "h}+Zx)s1#Zz;}AiJwQc2xbAi6U7HM}7m|<>QA8jjh**h;9qa`R-73k6k{%U;3dF6xvQyNKc%W>E9$n~{lu^-YA??dx(IN*8H9+48"
    "CivtAkkY>OW4o}6NC`c2&_$ayELHZDS;SW=n<5JdAX`)ke|2#iPy|Qlofo797M72i#m7;0$`HX^h~zI=H!1cWVw7HJXs?_WazLy3"
    "fiAYV*A!+3Etvh7qvr4=qK<v-?)Xix@hIbX{H~Rp#89Gmy9jXrQo{E9{FC-=6+YrnOtuM}{yO|AqwaQ?=K-DST<O=i<+>W1L*g}e"
    "zpF|TN@%8})65|tE{x~g0KB+{n++2GDc{NdqVi6eJ97cO9p&irns}AwFTa9x6xT=$F34p|L1voND8`vj?96BL7tUFBO0sirU<Aac"
    "y(rEO>fHD-KzBY404!3511{db^T7ab!$=}s%fef#q^5!>&QbA|A!oxm;I(#Qq<+7Os1n#i63B<EN9KX|o>)NppMP4`mZS&1=y3FK"
    "u7gmj-33(%XL|eeF(d<nJW>*Z5ehSgG*hUlD2Xdk1cy92FE3UMn20YpuNA7|8M&7#`g}1KfS--vPv>ql>l7JCDD98kiwi2=%r(P>"
    "f`i~{62xAq48`VhXfvT>RX&e;5AP%{w<7XiR5d)%AKBCOm@#FZ7r<N5h>$hSiEpC{H6aaZ-0fr`Q9L1PzmyWk0yu`1e2=465&&Bx"
    "?3$=9*@FS;Jp>{+ZwEP}i$ex#?UU<{g@K&MC<a32Xt*j5sv5kCqmtTvixS;xW=L*g^$cV^5soKh^i**u$@r_AiU7XP2_Qy|I35U<"
    ">+|e64yYFy7X2t_mex!uY1c+dQfRD3ow~AMvhH4eNQDP{j|GPXv>3`^8xN2xz)6}?4XUISrw6bQI<rp;b(D_<qFPhXsFVP?Ah#8>"
    "?-ZmbY<W-9r(~2DI8MyiQdfLI6{H4}f2h+y+|s$C`=9@h{g%@_*@BCKF*Cb+j-#sNczq9TXDFGWqCD$e7b6@IaI&!hkKCmmvg5Cl"
    "MZT#`k@qrOI2Q>NIc!7}=>o2DnBo2!-@m{Zd^?Ic$NofUf=EnzDX*;y194`AB@sPHE{*yFTxMH^{}Q=*UOoFvwyx?$H9@s}7m#E;"
    "fdh(wZAl!srv!^78KY&)GZh|UKn)0Abzyh1?N>bq@e$>gKLE2)gLk6d=bJ6g%~o&yqH<)>nTu>^X;kCOvA@sFR1df8ZS=efg}$6+"
    "5L+j7$G?pX=?W0q(BJq5c@#?%AO?GlYW8CbN<rN*+w2|COGo|eqa@9|uH-blqgG1-!>T&ZdZVne+O-&af)p0oiVbSFW-5o9i=Kja"
    "L8h05IoRE=u0?Q*Z2(C3HZU%mA<6i3gFJ!eJ6;zsE`G=2a0<flYOfucHd**1<V5h4pK$ugNhD-r*k~bxSUVKP%Trq{G{PG6`dIA!"
    "DTu&4#SQ5|oT&q%Zq=1zF`1>d>L(h+b{2aMDY7PEG&D3hGpGHM{Ksb#*#YB(jZ3Xf4WT7Un{plp;02Z9!RN!hx&}<}%nDcP=*Ifc"
    "En`_bU@>yjtJpCDfFIb+x}PMy1H!-{^UEPoYz^8I8e<nX8+9j<W=f8x^O6~>04+Hh!#3d}K+ZutcVJbionK|L67BWk)T4aYwlTHy"
    "h;U-A583H~0NRDI4F^2Qo1(Eah@0n)qzlRNxci4&DC(r_!AJZik=MG83P>)(VHS-k3(Q|ExYM4)2rAha+6=%cX`JdFb?Y)x;g{(z"
    "li1YdKRhK?c}!Tl7E!|MUt$4gUc840)VH!$CYpK1;au72DbnW@Xvj%@@|BQ`XkV$}j7Z^_0?(;6x$2!VymM~E1O*-dt6kEsmpm12"
    "?K!v9VtGwwnblfai(NsNi;t}O$m~7)0i6oi<mmhOfEQ=Uycm<?vNuernVH1!rb2z%-IO$TCX`)o&25x+1;hwlRn6}8q8>9g8`L5("
    "=5q0NnoG#XK(T)()r`Y=fxPUY1pnzc22NetsS3pEuw~1=5}3oxf*X})e<QAILA=`ViHc`$(4146ixVx0wKBMmV;C{?$>Ot0-n#}6"
    "n`&OJK3J^1)r?yL+`>bCK^!b0woun%F4g<=1B?wcgBRQBD!70I$@@n1N16Pd8Wq!&N6+9kH8yhXFSUP{irXTAH@`?cK+G>~S@e2N"
    "0G{S_;-&W$sI53rw>CSZ)?aMfS5h4-Oso|@u+(<pq451n8Nbt%Zjm0iXfk(#ta>AiJ%c_>?@uu<66(xoH6%6W!#B0D)+_iU=By??"
    "0CO?p0G*i8`C=5=q8Bpr%=y9bDQAw*=pYV0TYOQxgUCb6ashyE&9jgSLn6$u`AXxWf^uWnL5>pPPb7U-%tVZaW=x4Sx^%{0n()ak"
    "m^h@;g<h8N7s-F$qbttEOw<l~ht5XMy;E>NRx>%XOLqd*w9bp&lDj{vyj!&DVZ{jE0<Iafgy9oN`h(+C-ru8-K8=dkyx6NJ9@JPo"
    "tL=2vNM>k16rIo5rPb~>rd~y!r#;&{Ls6d@O6$IWV)TW<FsN>79ADE*?x=m|5K8$J7?ieZs8p2|s&-D4n1!549K&rD8FosNPK3!R"
    "MleaO1GZ(jZj)x%u<Fx4y`2`ZFw?Ye9mK+6DHe;90g>8xK^qT8;7qCC21A$Fv<eKggnki%kCYZt7Y2t=W39GP5&6|M2GE>QT>km^"
    "Eg?H<ZB1>}t*bx~C>kksVF%Ak_XFdL`TGz+0S)7Bn;eKTIvN`-muGIs;%Q)=rqsc>B;gr=@u*v`sI8~*5&k9MvYVylXtS2QWJwIf"
    "v23=PZq#QlDO!9XWTK&z1n!V8BCymuXeQU4{hNz+qSqYHOL@CjLU@CirIH~3j3WpDEB6<6@2DVYM2~Ywrfb^3ydIqx^PJ}1(h|5m"
    "3PR}EXNiD0V(3$bp-+cFKVF^OXPdDC4VPWJL!`Ez4;0_B3CrivlA@IT(g*25;Kb!$ar^>&aOQ4|TIw9+(f7cNmmDP$pixZRoqA6="
    "iWRyR<h!<#JyG)nHc8n=A*euUkDrmO(!<<17pPb@C6XyPXZ*rr!#;4<&muhAWkx3#+sQ3@zR+Kh&yD>0GOjn_uue)m4i%MkV53S>"
    "$KKF4IBHhnVcJFqp?Z0hWPO`zh!`k{EqWR^$VpE2dp9P_?4WWw1?ruXRI#;6uXa9>EYP}zAFU8;zyX6k00&HGuN^a)K6U7YUTuN!"
    "7nv8~5~CiN_F+^xh^h?|X-43BmsM+|6iiK&Jyp8R2Qgp)-ew;Q*BZ9)7A1Cw-v3tiav6mK4eWO|D}80!(X#6njZyo@_c<5f4y2@i"
    "LC>nw_3cDi-hl#rB|cnHv#$g)tuU9fMz;nRmSNYaY9BQIbVvK%LkTtevXKoHl27&ZW-dnpUM=TZqa?=GsNE!~xGF`9-lQwpn0Nkp"
    "h-edY9Xkp&G>kP}i17;fIX1kFL2U@Fiz8YJUVm#!fazxO2eko2eymNU@A5e(s=DDz%*+EeoScrx-c?EAqJoD2eIQYv5<yxTAMz=2"
    "o1GKzITZMpiNGM#NG-acBhE)o0)Ewi>c60{q=7P+bVUO5sy$l*i%w#zn#w5DgJWo@^Lj(W1+$wpLlKbRnYbqhvfQ9|%v#*6N?CLM"
    "MbP>=FNK9dW{&LXS;%LdTyvJ<wB642vIAurP|jp!p70^3g=z{2liBau;)r>a8&P4rX3b6bq_Y_<r4l>;4+f&x*;H7~N7y~hPTCYy"
    "4l0O2Q$H8O2P&ca3V{1v(-Y6b=$SZnZW6h#m4J}$2!3C-e-D31Nfj+F6g9(uK{g*!B27c6F2Mz%)YPwLgj#m-%E~zQitW}%1CRLH"
    "QD77zs$_3Rq)upeM$uC}iqaC0o=af&NhBP`{%Lz+@?~Qtm?=PlmCU(C9J<L{ge~j9fKs3wAzcV6Z-NsDK=Y0*L~a0*6cY!wBM)$X"
    "<K3REuc%3kOacjHBSn*fBD$Kk8R-A$&vn8fxg@_(Ji%B1qR0e&J~Jh(5PS1Bu&30%IFJUenTVg<PK`A2_7aSg^7co{gV?1lexU++"
    "Xv(Bfq|Rc^I6e@na+rHdIk{|4F%cJ3Qa{}ywdrVP;XN^skuZ*_8`Nua1SN(lQmM|527=j_r;2LXgp&0V;I0Qy^}~Cje8a~B$yhG6"
    "O5}Q?o5S@NJT6Lo;7dgpa42`~ara(^EnSPtCqO6UW=gO065ZCcEnVy@=bW-R*DXjpiyY4mM-YMX0j57+QFi$2=p%XE++wQPd(eBI"
    "=ywlZt`idf4@2RZ?z+g(cjcVycp=TSMa<YS7($FD=&0$v=CEH!g~NPVqYox!^8;0?wlYU0cP>!_RwTXk=_yy%vU4({D5kyFs2~O;"
    "88x?R93Fs?@57-}_2wjOs)*r&p&Lu<MYYk@)TkyblJcZ+DbF?z(Eh1Ud+!rC`%db6PYZW$kzs)#ApY|+1OXok<vLIuVIU*vpl`OX"
    ")V_5@K1Nka?gqU3Z%w%0Cn`daZkwt&iF5In+1_zW51vEed^+bWtkt#SH6<f@<jz8Q%6^x`UA8dQuYLSJ+eW#=KYq!<<J7;*gjU!_"
    "0U|Os&jZ;5!qKBdhP`@yVwLm_1^eHV%boR2N8)E0)m|Th(rodd$jJIA$eSt%ZaOntt&rsa$d;+@%6RbjP@hyUg@|z$2ae0`&qO0f"
    "-id4NhRbu(LeZj{z#&T8EUYyD>XvkI%;6;_fR}~0Up}VysC?+&+(<<C$qNLHW}iJ4-Qh!~o=)ovQ%i8VC`iCu9H+(2Mj3-+Fvu6K"
    "tf_UJAltLUoRKn97F;!=3U(MKb?@ZR_w^}L*bNuVWuCfCAtGuZGCD8b2OkSqdtFv~K9q)2xI@u4VlXrcNnBiQmQH488ODB%6P&L="
    "p~d@$8!aA|M3$;j<(#JrAIOP}ud_-eLsp!d)K2yT)qbD-c*59B7YlCD&2kuEOy5#{0nKJ$ICoHeIFd8?Dvuo&_M&pTs3EnB9GLb^"
    "IEo*=)x&JrPXIIdxK8>A`-NG0=2=_DcQ0~VOy5>=GbB+S32YFX*R0={C1Z14!p5m7WA{T<Vs@I23cD@LMht&efL=K^hd9@k?kT_1"
    "E*+5}r$lDy)}6YU-)0}WeVkL><;mRH_sGu1fjQ%EoXR&3oVNDwyWN~fV-&u=vR1jT&4Jy*Hx==MdmkBg?J-azWg`1aI44B`ITTDr"
    "37Rh`TK@cR_D?q4Hfj_8N|G>RNHc4dlfH*Ga89X%If+@9agZ-IYdHte-BmgCxHhsC90I;{`!DYqC#olc*f~t>UUKg^5#u9x!$g`g"
    "r1IVksH?Nnn6td)IICCxoEdNdn+G)v7n<S?$dDxKku5L8BRibaEnELhKo-GXHSM?@6YZyF-%!0jHk_MGwT`GNm3Mw~!WicU(&16?"
    "m(5Z|>zS^FgyXygex9r`dZSd(zI|$xd)_b;(fAazbw!YE>7SxE3ZYHx>h(yh7j1?!(v%YTz1bZd5kVg1zu2nJR$bB+p>#nNG<38|"
    "hKiFq(qNoFXK2zr$4o>`3m@f4Xu;%jz74<AY#v5)^>cf+Qn=4lV{4tb#daKXW1To<g?Hunu*)s&Ls5)%mY%dfA5QF=N1Dlrq!i)a"
    "%KiQsI1fz=`B0EJNeYx*iIRkPFhY(EC8Z~IC)yR3#DPL=_o<;^sy(xpFSlcEQB<>O29PCt)L_e;-4w^9Na8hSQXc-UpzEx6KhnQ}"
    "6$+t*uA#8Z)=@L8LTk1-WA`kJev1Hp{>kv`>QFUlHc3W=wHcp{eyGHi{`K=-bwQ)2A2Uva$!80@DpgP2)8*Yw?d?tgBmW8Vbe0Z6"
    "nysidF5FH5#TK-P7xyiLf0YlW!+v#M_b-uFv1q>4FG`|LEWk~=CeS|{|HoshA_Kbm{WVUc4~MNo4Vhgt_|)Vi1oszNx@$v##?Cxb"
    "-d8?lbf|_<vZc`+p-uCO>A^wGN81{mHl;oxYCVU;OEZ)TU*~1kaNd75w+mqtRJ?c3mEuV4>m*UzDsdI>%rL2&`WyxCFb;;PI;`Y$"
    "4vC9k_$vL@jSWJ;fnP9W=g-}4d2*-CBCo9cxqLn8jY1Cx8IXqAVPpnQOwBf&Iytp^P^WY6!F;rA!3aE<pSVhvb)=iUGNnI}nBE4C"
    "qE!7M$D@mbH*yFv7g!9$%**jSh(4gpZsSW5=3$iN`^*-mr|=U28tM4B!t9Z1cox+R!<DGgJG)RWX#Xx!oFj1n`1Lh)V@t{LfR+h("
    "gqs$|d?@qE$>+-Z4C3e9;WW{PNG_VI&6>QW!L2AJu;{O3k-$bTk;nyBq4z17IZ-R<f1d-aRn;VxroAL;VWsv#(pEHvWflxfsGKM%"
    "&498v=MARKyL-K;v_+_lSSjg@aoW1;x0waPY<o>E@QI}-Z(1Q+8MS(QTg`VKHl1H1)X=BBz6%FnC5w>93{*!2A>@am<I{4p3zZ;L"
    "g-8|}&W8s^$CJ-NT98CE+l}xR{XPhfv@Vz5c+nd_C}iOy25J>7lCXSAYTwYNGTOOeeW$FqfdbO85K)GW1L}X@L`JFH1~rDVzBltD"
    "Lk8@VI=yH?<Gk+(VT0almJF`tjWJ-O-ieIVua<X)6AU>&)O1hOPTgq`F|`w((t5V#AMyc{<Q^qx3sN?G-H$#gy8vt0`Fvuu7vGw>"
    "jwL4g?Ebb)-z47EH^%URN=QsOt}DeKC7uoC5AS<qUt~XTvhi=4Ty7g}8(#hc#t@TDUpMU)s_IRgS4kco&`%!sO(*K~efFV+(kKwy"
    "Um!I69X+O&Q<80T@~$ZF^wmedk>atcN3de|_^5^gN|Vf<%Q9v(DRMOYIn>M!&1W$8K({0qP4?Hn*^xC9fu=99&fUY5*pYoNcKKms"
    "zbPAN3W{{VU={UTE7)h(mHRsjO)bVCyLRMg(8wu~udQd==<rI7U{76cb~@5?Qh9NLQZr^01Ef-?6-aZQIOXr?MJ<MM(X2n-0^#1{"
    "t^UT}f`>w5q^%j1&)Oj{in#CtD?i=^a?N0SuVRs75kdlF(hT9<Tgw^3^GcuoROmVZnb&NSlcY=v&bDH3qsCMW9oF3VPlgu^^|crX"
    "<BvXR@R*JaV=%Nk)&UYOO*=?$tHsZzr&OH8S(~&fMZBPI6M#g~n3Ju;9sQIu+bBsGqMaWw^{Jqac0P|<5UFiZ2)rkXM?M!SN^ofT"
    "LppphSx(sU4uM&#VE`7N0%WzM6VIatt&8U9ynLA@=WIjsUt!#aj1wK$eX95awg83dDrI<$^O<CMKomk{0uE3cI^#HTcTB*BC?bAI"
    "s(YXdag0(+DbHH!YhtDIQ-H#y!O0PyDgkL8>IMFsbk(bRm#CXh|LmHBiNi?%5ksSxFt6Jj@w)PPtw<_`wUim3j0O`-wr1qmIqdn1"
    "c!6lygP3;#u2~X@odtK=4rh?(<I-J_92K!5X~GVpqI6En8A%nU6b(zoGQLBSF>-c*RGt{lI>1jY`MhTwjb$Cg_>)?-tC~vY{QHy="
    "atYK!!@>oM;#3U~FokD+sBMk<Z){!jnTBY0D28W8R8Aw8W}TOcaL8|Nq-3e7Pz8_jD%CKUY%&tx!-A6F1#6LWhzEINl)iKhGwL!="
    "VG|7}Oe_wke^GFb9`F<7k2HcS;roomlot{xBC}ica1c5!q2k<->btQ0aaOa&m?mW?fv=X^(1>KBaI*zq)!BKibzcpRg%>3~Wvo<P"
    "U%_j9PK&RTEFk$0m~MvsH>KHLFH1{}`hBmR>va9QCQ;((sVY-5n)&u_8OnWZvpgz#?5%@HDNxE>+ie`3PfEsStHe)=&mkdGmc-pN"
    "4HXnSJfG16NooN$3(wIvR0dot6v_CWx-C*ryT<&vV?ze5*#gb^cW{0(lmb>4lJ`k)u*xr_qDf6=&oR<lCuqj7?n;D7<G=Twk8wt*"
    "h7sX}$ad$$ol5ln8aD16VkXdYyXezEU+%;^?pc0EFXQ39+kJ8ITeMv28QY8<0OL@lkz;IoN@E>}-%*X!=N04mR_DfoU?2r=Z0?S7"
    "FiDqC6SaJ}^VaB$2W1W9rE7Z9;vDTTPt!_@OFK@R3|mP#m;IKVjTh!?FJD;N-Ku>ALd;UuPO^fQApkKVLmK}=>(`~BfEWswx(NhO"
    "QD2e?)8Lxcuf7|wXVGnYJ)`go!%1Elia;-wV>-POx&QhPrxX)*o_#7n;av!U!wqZB+2Q+#tk5`MSRRloobQPS+l5~>EtF~`jo?!D"
    "%uG~BzN>i)ghmycaRIC?UKSD{tS2Nm_L>P;udZi)hK-CwZUV5+<*ZWU!!ezuom1NmS-2KAW8Ej8d2jE6>@4KSXHEOTN}^d8(gqxS"
    "ydOW|OsIx8aa3DR%UlEc6w=Gt$oTF({rT>}*I0>O8$*^l(lPs*bAWWVo7B*IO+xk<lE>+Zbu--9uVYJ7N!`2USq4jh5?dI!_3+%U"
    "`LKxhtw~a@IN2yF+kFpsMG$1?Bs{z+EaJ7fOD7BV5p)|CSn6@;Rtgh8o+807*8rue7bGUM-hHy$Jq=?12{CoNp7(dAYQ!x^`H2NV"
    "*8bD>JsP!}asg-UCGk%F5DOm<hL@Benf$6Wh-#`Bsj$B`4rl|Jf6l&)YHh}#P;UxHuWqF(_sw<`y6Q(X6*Rlu&wmX7&VT*~QR?0Q"
    "`+x4TbG8dUK{yA9U#XtXK)|+Tt)q9Q3}y>qnJc9%gkgJC%1^?qwj2@7_7G_2VH3%l%nGO`N=zCOsQty~j4&jqk*dy1k5_Y6&W?L%"
    "MCt>MJ8Pg1i=kW4vax6}Xoxe7CHi=&CE*xEDfW^xf)IgpX?9!zDlx?|`L5@L&8lFp=BI7u@Yp2JPBnD41o-{e_!Puj!j+@=1_VIw"
    "WLI695tCpzxkUj^O}<a2?q$aBW=0W14?e92w2%gBs;G*LObQrQ-6IqxE~&ML#qz3Ay?csIjYsFp7}>-)239Tceh@nVSX7d$DI$ER"
    "sP-L|<(Q_D{4<mJ7o@)3l2!v9U+4jWO$uz}#AgC#quH3FD|6C#fi>uG0?KOK{Lmz$7W63X@2h<;#3UtIgnPA!WA|!1M?LO^w0?^L"
    "U;nCMSS(t^z|4w&3F^+Mdxa{A<tIG=spCi{_%{J$TisC~M_y+ciduEqER<N?nTH_W8PvAVY0HQ4mvKi$+uYPZhn#4jRqHyYqjm>X"
    "_Qo<_hJLz=7kL%hyHErU_o)&&>5S^7PzT{uvwOK9>dP45RTF_ZC6}s^JPgHPpSWmpGyapLRC<nqQ%N{c8j$rZ*varaNIMCb_(jCg"
    "h)&Ke!!0m5Sslqp{nU$g3m1=2$nP#N9Ep$ajB`k}-64R&Ggk)6*f2}yCGE{(rWX?IM(v=Wl^1wa2^^k84h!lP2Yfhj2cCDQGgSAv"
    "A9#C5<QmP0@3z(F-0Cd@w4Bv)lt{e!G^3shTIZ=Vx2ryH^iKmUxPD{Afz5kMZ=KQGNu7L1jB3f=P$Q1;z<?nvD}M{n;_w~?eYZH<"
    "y(SUJ^`I^i6m7>*BF_!9J+ouU*4g9MlJ=XIYFFrL!t9YBB2Aeiil>80F<y~BbQ-tgZC41?J_d7**Ltd@d0PZvn2qWuy-%*Npm|i^"
    "*BuSC!@7-TlN;fziczGkCSi9n4|uSltaYJsfn)<?_woAxzio0g`?K<8^|2348nJ>#48j!bRa<=QHxAv6onDz2XM47LFlpho*ej~X"
    "oRPNKIzT-4?47u&w#c0RYEkfWrx+T8;dmtxaAe+5uYfKnm4ni0&3B~$()m{p4v`0=Py;`6Oy1n)$vH3MmyunT<54)~lB$jz0*Zq@"
    "vtew1UVYqj6{Jp#F{cQ*EwpDca!HA_+oRD1ef2WfTF6A5v!N5;UIl0~a)75rsm`MWrhMeHT0K^l3>wA$`<@)DAraCL$lSpCIF7E*"
    "(|H0)851Htz@tgFm!1Xt4O~4^l@=#hR(O-OVz^-LL9AQWm9sP|v;c7?srX6Bv%$%0wGGma8I=JBjXJG|cUKC4*W_iW?x%nep{kfM"
    "j8mk{JfojFY|y}<0^{O!8w6<|R7)n04hzzQ{@7~X1IG|ogOFvukmw^;3fF%GOY%K)@w$TjhqmhDB@zn&=T14-DgmQq)`aFX;Nm=L"
    "?20;j8c5}L-g@aQf>Gl9Ri<fqUO^hwEOJ+$$hGE33KRum<p^_5iCuM|0YzGRB?2ET5q$Wlclcu3^Dub7Wg#-i{uUZhJYa1bQXuZn"
    "p_JQLIH7jKRpZ#I%tyF+Qx(Rn)5JsbX!1te%&Go0DCwLLN~^lB$!-OdN4TePnx$HCa&#8#A)eNgklcpP@Z@izxG-^Ou0)hMpn1`F"
    "N#OEJn%|>*DownE=serScs2Nd%0=ZhN8F=SbrYgTbF?+>893SXC{^F7Ip!}y_*9J%0>&4r))-FEHt&cZ^^!#hX$Uwr!DC{`s|ae~"
    "*W$Fo<Z|vx0bNUV;ct?oM6al<HBB71$_;9}g!;;gY$q&f@yU_Bia}^CFFZM{6s0*xEZqvjy4pn$8C=vuDfKQuw+&SXTr8cQ!R}xb"
    "+RhH~9%~OYqijfG9us=HQdkNk>&%^kkT>MvuxMBK{#)puQ^qgMu(vi%)O9v#Qu0(qcE}}bu6ajWCZID6H5EZcfTKsz;?mS5vSQI("
    "tO%KWPgU~OtBh?Rx<QMeM$8KJsgM5gVtjVvHll4{=(Gs<E_HclQ0Q%+_deY$7|iVuS>wWuU3iaB1}Y%ZrV-te)8NagJqsyR_jNWb"
    "8||`R$LMC5+KQ=^jB_pV6xXa68djx-fzlQP?y)|zTd0Mvmt65OOqgA3As7cD59kajAYFFy;hSLTVPy9af8Ph&@z|#ivRHzK*>W3?"
    "UhrMT4X9ZP1vLrcvuMLy{C%%!hR`T?N%Ql;R)k?|ux(w>wdA13nXP4<PEtHrpwwQg1AcUPFxeLjz}|KC>qB;}AU7%>l4Q!a+uG)a"
    "OY0gq%bSpYXznRShcX>Zl61WhCzSkdQh_pXR?u={QD6WXCD$OfT+Sj9-?O)xxHjz|<@QJWRE>Z(ErzM9|3e`N&?Cr6@0&IBF0!$|"
    "%_2onds=;3EpsN0aKHxo0uqMEIQd|hK@P9*sz&ldDk^AD1?4IS#vnK7DyPsNeGk9{(Bnb#lL`6XG#85`IgRI|Vv5f~;g;{saH0SM"
    "b)YhI8Xy-IX*Dz)=cc1!cWMzGp5|f^J>!X9<B08bBGY=MeiFZkvhXx$I0*cipLL+$mA3zZi7DT$D{>JL<acuN&6Kp^?Ofc^(#P$_"
    "9$JnI0x8hnr8%w(m?x-Wr3}Kdnz<%^%~A5s)V8dts@EVxNyA8^_z^kygA+{Ofd!CQD|XIBQ<bnYK*OOJDBH{}UI5n%F#4$dvKhXN"
    "g5QIs(!gykQ>e4IM$<24GbkK_Xq}H|`2(ms2abK@PzpX4L&@$NH)#5Gn44nW!jH%PL!I-74qCU|ER!0Tuh002{kCJ30;nyurZY;@"
    "C`Lag7Uc}-)iBNpnlSq<|7PrXo3m3XVYKh8k%aZ2ClWU)v6bUJnK!*TQWxPMnz*D2j>ciZ6>xR0T=I;AO^zI^!K@~uafgcPb%)_;"
    "y(WQcs+hUG_b7OkGaBYi4$LX77;iaItUa$aeJOW_n;Nn;I-IRGhkInoU#t$(|C(j_q)Jyz#-Y?qheei6ji$>}P#pS}+~WgAjza_}"
    "yzgEHFl5f8BUDVWEREgTiDw}~7^FcJ3l)qwKQM9551qFsYJQ<Q9aoMt<xJsUdcI(0Eu4D!!$Mq1>yK<mP7TOskW%@NfgCbB#b?IC"
    "mBzM1%ZKff4h;k9;G?u`cUamssmmXNIXD<T(h}@?pSGNU_k{5cj`0=Gi9uBQsH4>2c2Zq36N5sWw~!qM_OQ|zg4DthHd8sU$Bg|D"
    "Wp?D8)s>_ECaC#uitB0wU#88}l^CP+>}c`CLL;{&Sm(-X)X~!dBD$bS+Z_=(!=7!3sA9B+BQwZ}K?8|W$Aw1-cHqI%l6Nv<+yJI("
    "a`N-&b7YmU-f4;451@oQz-UwH4VBoR|4CaMbrLMLuxH2l25WCX-`i8pZ&Zt%M69rh<-Q9w_-Zn6p90UKz18Wjd>Vl!ujfoH8D^5("
    "b#<I*AW#@n+zF7iA_PZ^K)?+@fcdYeG4AfLr3`Hjv1SWSsCj<HFP;Y|1k6){avQZF&z}6tSiwH?)NxD}2Z~i1aVP<hXJkeis1Oor"
    "rf5EUP2xl&1Q^{On!)+RND2uCUn%bZCQ2RCz8)Nc2HcGKD8$AxG4~M^YAH}+z9t}d7S<ha3N7h0WIN<DY?Z0@g2@`TyOmt7EO8+>"
    "u_U*o`l&E>3=~q((YSxN7qTkkS9y6G+lZ5V5U^ObzLm`wU>0C2N%#xEZ7#||W{Nu*yx8KCtGxQnnn4_^8Jr%-cnAp@)9tq0DQIhB"
    "ThI+L>o9f+6{c9SNT4fbGiZ)PrD;JqhXhe@kZUdtWME{F$dnONG~)^wg`{!pY(j`65Wt2QE=2-~W6|;#&D7YXxABN@7HElOfYg!`"
    "d_eC%TmmxGq*$$K1xpVkzb}JN`)QK)8wM%Pvu3rs7SA`I&~6Pa%5buScl4yt6U#gJ3X{o32ULeo&X{svjP?hP#CE>z0WlD!5Yeji"
    "P>ldvgpUGuja_xr5Grq_Kg@KQqk53%G+vkNE&e^#k9}fT5{w|x0zm;Z2J@ePI_8Ag2RLON;E;i;;)i=0#tDQcUfpUE8mrRx%BX(x"
    "m_A7cP3X`8J9ZuuwH0P6b!fVLyJyAEKU@4YaF|Hq*MJ#c*MZ)HsNWd|*yn^{OLB^=z;?RWR!mRE^!S!nOPK6&EQnl0a!4=p!K{$6"
    "ll0qa4ab70-qq)hFfEA^fVwNW=l(C<m-p(%?{}VOTCmnPSCmYVl3ZZtU|xXy{QTFjiA=D-|IAJ)EY-*f5M+@m&cI0I%&x?!_GUY6"
    "1nogAO{Exx@U+EXWej(e1?MxdMF^El>?jl1KR;A5@a7||oBc+QWu(FdK}tX_w=ma}RO1OBEPWrhnuUfdZP}0)tvUyW7`=HCAwKRW"
    ";82y_mzIs<3Y-v%=GO)Z_h|dt6T(D$&CrNS8Qhg@TG;NY5rq9A=2*{e%xchxHgZABz(I0zkg>k1%+=AfTmZcjler4*lakd{7JAgC"
    "`XStaOZ}Fz7UnUBd7J1wsq<}gp{m9e+cb`YGd%02rK0#igCuGfs3T*lWHS!csx?#$Lu3Lff*iD~{&FB!YpIY~4H&+9>F1QWvJA+6"
    "qPe~Y1glgQQt>J}YwR?++@^ws9xYI#=lKA>j*Vo3@;j@dYl?w^U}4}lB6|mXP^zKL%8u)X#OODt6i!H<9%}Q54v_;W=pe!7a1n5V"
    ")PfX3i3E+9XR|=(21Z6k{DBAXZWG4`dqog(%r%Dq7lKYZ?py_)%pV!h5!=f@Rjctj3rLcAO}Usui=6bRCRNQl2Pu0&Uu5n_<EV6I"
    "=+ksz0%&Xx*t3?5t-noF^GTjOGQwa<O$2a2dA8vE7mCu1t3UfWdI67<^(Kg?p9#fxL@Id?3r0ofs-xtq6MbHV&|g(Mn7r)^Qz(MV"
    "!Qv4PlLrUjt#X@QpB?2$n#hsMbUdk*UMyj4o~D7x%>w*S8{-1H2N$00tKB)cG;l>)Rx5mzs$$>MrDD^oB5rz=lRTa=Q!tRtmBQzC"
    "@N|^%k>haK(H4h)!2uu~I?YgR8y5;j|4zm+>On%cA*<b@{CLDe9mfIo^`c@h8VPQmL<^8$xG$<T8XZ{s1Z^8ZJxiCNg12Dzon!eq"
    "*4VoqI_B3Shs<3lbC578vUsF^#*&kUcEg2GL;Y=1DQn=!#SuZqNa^UkxllGn)IJ%h4usICPK&}R#g0Ok#!4J|Z@8cZnS@o4+Eeum"
    "4lHxG73($ak~CKgQ))Pdg5=&W5?3Cg_fp0_QR+dzkn9T-;vHLF(>!VgrOe-<2orlouPS$~thZwSaR>wGkAfK+7Dq>&P{4FBCO}{J"
    ")uwUUQZF67#0b8X;j?U&L+tc{eg)TR<ID9)aU?4y(GAz3rw9)_3^Yfg3s4hGXvnk5<02n%gPxCwzR9uW%OIy3la;YED9*C5)QNHn"
    "VWTRIL-TV=w%fgT5C96DcS32-4HC6DZ!Z!A^Eu?MJ|ouavo_STZ`w7Uhby5u6-Pmd0*T1hXLlCyuubC>G)rOd(GnI^Y||w)bO1FN"
    "^|ss+M{p%4@DKicBrk0&$#mqtAlZ>P1W2Z3A}eXqEdk;e>Vk>hxs9`cB#@YyE$^aB-_~vIkKXZU@sVhi_~9K(wX66o>v!U48kEua"
    "ly~QIzVDtbI2}W+E?w=+CbM1K+LT!!Ge3X|D+YrAYoG>0VmA~jZWQm_U&UnrlJ!&=6M2XekkP^mGSH^{4gxw1N)i(U8wf&#)mD|?"
    "dD9R$_!7r!HEHAey?Qup2aVQRJwBc4HQ!6qimf^k#|e;8QL&d0ExS??IbJmVj9yz`pn5jYnA;$U>Vm|KTsi+LLf-}>TAZm!!KuHT"
    "<U2W@&m<E2^S}=m3J{1i=AMb`zEZG$vzUenB;tcBETH8Vp1(?3)@3_^CbB!urMJk8S!EfILXtVjoOAl%MLaoCkHPT8v|IZ16`#uk"
    "mn@~?N=jA2EZ!-aBH<8h0dRzz5tMP*y9RV?;Iib`a{Vc{z&}mi#PhKSV}$0T1r$Ju6-bz4SK}O8d4&?90T6bzq+h^o)ClPhn4$%+"
    ";>NBSa34@UV(cJ)?b%Nq#vb!sPavJ=9|MQI=D=3@BDw%IUrc1+(2jo2C^L7X2yBF#*u5p`jl&1{lK|y>$|-VhcA34omfSnSyJrQE"
    "V~;Q#7=t5$_-!L@k<6jfnO|x_K3X5uEuPTSGgY3<jYrEO4?J89vpIlvVi34`uP3XrA|UQP1XP(yMe`fF+BN~N4z8(-(0M1?k2)sB"
    "UFa1sStexE7S>3aIBu{z*kGenSiO8kER1@SD2ajl+y{lISAl9RMY>R~KENj@$oe2E7y*?OT!k(Z;#^R-g1E}${Q+wGOr$;bn192X"
    "-B0BdH!4J3*5K~W8}JmG(5^k0a*VMRVoZ)Cy32F@Wt!`aw{Lg#K*1{!^Y-WE;_-@)C~SwBod?zC@Ux>7Vq#K8E3ZC`w^2{}GE?N="
    "B4z<1n8mq&2a0j$=@|e+soJvVOPB9<d-=(k!4&mLFFX<1;kPN1l_O-LayDl};%+8-=gXy~_7S;L6$QXRMkVTL5w=`=CWQg|?x++B"
    "?pysHxV=c_ZnyQRGJpwC$HcNh{|=))yb1OKX<{yx)pqq)Vsw`7V|*eZvrlikrvk`;@Dwl8aoQwV$9x|?O*B@(bqwn&7Hvp^Vub90"
    "e+<`6WR-K<Cbc(U3>UK7c>6X(MfO+yxVXqFB`%8u&&xT*lsT8%XCF|#tc{cho~UH-^inAT93j3|V-O%0f6HSu63y*;Cax0AplBC&"
    "gky6?jIn^2LB>G;V_|ESq$+aid8)Lu|76pelCfbF6@7GJ1X0DHd;^b=`t1o_H?t2{_Cw`N8~ZAN)Y*PC16=)5;o2`%h0P@C8m?So"
    "m1ViAS7$UUN58U<r(s~{%{-K|_gbMZ7F@|8ty!Z=aqrz$IP*y(VRyPPy-E$&l$BMtu$qYHNHsgmIa*LRPA6Dxxfw=ff0HKaqhla0"
    "Y0|!DBF!ZB7x3^;33+YSgbZV-WhV8IH+7mrOkzaWZ1&nv{$2{R)l=r+RUtPKCOCDzyIJR4s=1e>y>g`v3FsmHcR>vXCfdnn5hia;"
    "fXCZ*9V_?({+0)_mx>fKSgpOK_Gin|o!^L`Tzob%Z5K2;aYjB|c~%g5)9a={rU7ct&#SSiSIaxoftej~w+8l=M0<$4?TVlO3wql>"
    "f?|1!+Q*5zKen3{^sVO{E)CP2Byp$230VM0O&orkSW;(jSl`WY<0y_2v_^I<<!cR-WRE^GB-F%mjA10u=C%eDCRZ;zGD3UO_WK_0"
    "ctLtYgXuqY)mb<a*!@p=T?s$k(UM1PmeC95Ufd=(g0;~71yh%3Jc18N0jGdfHH(?;V6z_z?2Zh=t>`@j3x6*-oFHI}^FclzdOKC{"
    "M(p<P1#Avw_%>4Mb={>YK2%P?bftRdrwKbvgwU)Yx22HobD%mad+z7C{YB=E0{uXQ;3fe-^hv9}jGdDA9=wP_Oef4PKuco*<>#Vi"
    "{6t{B8Pz7&tq427OXHZ*RFwn-H8x+wNm=r7#*^(>R4Re6<K=Ti&Fiy`wIeU6ublt1qa50R0mu%zTF!YSOupEa?yOoIP`Qw!EzBL`"
    "^`VmKQAvrRR#Wukhhl>f>L_nBMZA7YPVhQ16W|omkVZSZ;`hOp6Sym;4r1sWr)X(!WUMuMAp}z`@84sbY>SvV`I!zxjo_?mDJ2mF"
    "4v^{KQl2<o9NSn3z671BPBixOGIRYaD!O5+Iffr#a}&r^A%?u?O@b5B+|GJ@wnGvYhiDACJC|wVtT${IVmc_?eX<RdFlx5HaarSq"
    "V&#!79}jY)plYFd3W<m4P(rRE#=|cT^_jknp(7a+A>+@#tJOO_IT$U=MH4T)_oZQju3auVD1kllhg}M)C95}d!e^G^hJoGq^UqG="
    "{Ygz&n#EKajcrFV!+2dFw1)oI4^d`@@N0~^Uw{=0SaTXwHLk6Ss3O46PI|%_X8$qk|3ON}l)e5W!T$6Bp%tvO2X5Oe`NAf{yX(U4"
    "%O{GP@H@FsmaIE4#*X9l7qNf>gI9`sU}5ry2D(F8o!;V^Fj6-?RcQs~HWw9^m|8=Ko@E1ex`>n?<~p;C;fi6cX?QD|^jTF25QI44"
    "bpl$D91vBwBtCMTC05;}zfp_PsFoAUjY#RB?C|`QuZ9*8nk_KM=T(YSzltAW46m1Ju2Jni1(36T^0uZ@f-4aQX4VnzIn#E=QEsEY"
    "k>8a6_rC*eD}ze!IgwSD%}o;sn@n%vu#AgFhlWR!QPPFOaEKvC(4yvNrM;xiAky*?abqKN0c8xeBR2}7hBOI_P32P%CpDr*%l;b4"
    "cRtAN`9Koa^lB%9FGD>Uujv{k1l>Q!dEt>SO7ZNh!_3dm^h`wmR9Ka1(@0BDG?jW$ULV%NF8%X=w+H(}9LW~W0THO5(}ulBGHV|H"
    "TG$CppXUZ9z_JE5=zG0HBx^zwohEn<v<xUaE-4g0taPhus_$|FlGpKlta6{qIzSns_>&XG>orO`AJE95lm^xTYbW22mdmz^^;+>z"
    "Xm)7lh^Qy9QM5_0EHN37{t0xQN4(*We`7h0w(C|$PKGbih<E}7U<9=24Vdli0T0Ajdxl`6gwgI8?*KB?E&9suC6I<L6G%*MY&6xd"
    "TsE!dOrM^fQ#kXXNsvah1wLlzW|;0st|LWCMEs#DgvCp9oGzgvwnUw13%2RBu$?L;No!fBF`Ot7ZBrX^@H0P}Ys-M_%A4^il#uqm"
    "z!7P@cuYI%0RL`>z0vs;V&JI-VEW+`;R<<)T_EjgARhx#kfDa39N#6Xka@Kwl#&(dHHIL+jChtM`o^kzb$Dr7w4#|S$)JQcwk9@+"
    "DCM+v1KWOz{?UMdLG{*2n}Q^$ap-o(pZ|A9SnKD%!T*3pz&QvVT1vdIYk{0={r`W2z1wo@NR}lC9ufd0MMU*{A_zDM90G6#E|Q?1"
    ">CQ15o60GxhqN|pYn$n}WBp(4Ypv}LDk{hNAtNIskpuzv?fbGWi@ZdY$`+jt9>~%Q6n6XxO7l_aABwsyGkb*)L1qcVIhXn-c9CF%"
    "fCd6_A)bhnBtlkk#VH%YEVb;Eo>J??@fv9IyBN4U_aUa>UDj~B$=M<P{p5bqe3R`Pq!P0;<X^}v%dmuJ`Ei6boz%|_kV7s?@$2tE"
    "d6BuvRY$)l3;_sTkhv2U6oLRcC3MWC78122U%GINWF_S(N`0w(RUMDTt3gm>wpg)6?962bt-=QK^*Ov)nDaS9s}-~1>IKtBxLj%3"
    "r$CaU2ZoZ65f>fGUgQt4k@#MegVQD>UX#$8+-Sqzj7fmnvD8i$t8uo<*g1%C0rhHl?GoL>DQcSl7mM}X0M12vRgwXpBTGTIC9^B&"
    ">B5JvLZlivq^mrgsach)v8%V~Y%mMdNC?VGGo{MKlw|<oA`6ujn6zJCT~a)AGCYgzEWD<PsC0^eK?D2v<$Bf_)14!gs3lqpJDC6a"
    "zomY4gi2L+SviX4=rO{HPM8xw%b$S@ol4&JYDxm$>;azKO@Pm5L*Ltmq;sie(b%o!a~!&<Zuf?V3}wxb2Rv;|E~t9(Ky!)p+fvoN"
    "dVt|}-Cafm!&K3fEh;T)tLB4dkogjEkxreQ*quLJ*6$DkvK_DL!a#_iFjoOUFZSaYUadIv`JxX4h3(RcC$U4n(X^}RNk=dN5F|Xo"
    "*bu2cG4N}vS-Q{gYYjEqgcZPaS^}XmHo7^vouKkX4UVdqz!$<^3d~YAa$%GZVRenD??O-rpLVxA%(ZUFfH&frJ%I)euR8Q*D^l<w"
    "(S&E(&<|@ieb*2Q-B86jW!Q5YVwUK;y9bmBYkCt=!0MrQ;HC!Nme~Y<+@j`7FH5Gd68WtgoFN6K&ChUW?CLTC&k1=~gI-Ah4^L*s"
    "d-HlaBvm~6mO*)e0X-a{sCKD&v(X>{2C6Kt49nPk%0ySwb0~!zDKN#}d&h1*kReBSG;Fixl6CjB4%Ou#dLCtusT{?EfHg|g&%ZgD"
    "!Z1*AS`}_e*H`tQt3j6+Gp?GWd)oWP=_5wqkn3pJjT6TZ_>q)_>?+q3R)5~T?BHQOj{VBW$Dd%}fe|w92u9?Wo{A!D^KN5E#cGLI"
    "aXt;Pp>T2lYJwa{GvppEDA${AVvE4>;zZ8#l~(W?3aYV%(b<px`JcNG2L9)NJ{+#5q4_*eJ<d<#;eH>|YM}aq-AWCD54Zj0N8jV>"
    "-T&^jD_(nOH8Do+CHxLxPz{DJC?rTbMLc{D8ACa803Y`67|&|t0->h(SxJ)R9YSvW;ZFlHLd{5Ma=sIlN2LFuR%3&x8Q!V9(`8DN"
    "o|!z=RV>fu19T@qv}pEIj@7au__xGzhgWX)<|qDTC=lPpnk_bRUr|=kSI4p`p#Vg%7%68{-ArFByb;{4z(IKpFMiu-Hrg3=l6I8Z"
    "TU}JqDezM8p1wUg+OzZ=iAOb+d%Lo`*;ifUC(Z3peVdje-ToQANoOir5Ep_i5Ki@N-k)3?pu+{R4b}7EjDKLR0JsX}Y4Qt{vqQ??"
    "n1BwI(}1)j?V9et%+B-%hmNb@I!RLOb`y7a>{!4-Y^B3610X#qxK$V>L{O(B9w*wfK+g;&vHccls1ve2#=Iu6;E&`lwNfqg1iMuI"
    "(^OIJy)5OcRlU^)olDDC5r2nE^+=QW4964A+$BtlD+*cP6$&B{oCX@{E$rRjAt*ozfwvH?rOEn6L1VnO#Xn!}hZnL8e*G&IMSX-&"
    "$ibVECKp^Z3M?6ry0Ho;;(6?NatOr8(O9e2uvd%H5t2*g%_bQWm25dFdaJ(ZEqi8zZj=lZl&PhMEweovAi@lpJi-USH(T9DfpOEn"
    "Bp1v^i)g7x<If58IVLE86M>$0eFfdXdMHi2Btp}20cj?iR7Gi6A>AN6*?FoUo6H!dLUWQDMu5e}2z3T|*I`-GWP{ZeZ<X-8cezQ0"
    "Yh*jrbXAd^Lf|K)?4!(%%}TA`%#xh6ZyW%qra^vN(c;OK!%mVM3|o~0ns_9Jd)h1-Pt|yIfX*76up_%B_aSi)50d$!uf^%X0OdGw"
    "w7HJ)OP{9tpXg7&CC!6@Z3%CV(zBd0sZegK9Anti230)}HLQm-CA<b9q^4}EcCXY91m8d<@_}>849!^t3A)avkl7fRrUa_xIARoF"
    "&gL~Z_qg72DoU6x-6VzKS@ReOGjQyR1Wr<I7+wJt#{cM|iRy{PrB;Q&XTamGY}GMOw{Z&raPst<vfRLy1a+Gcv#d_x;+e^pml6zS"
    "n0n!sYs^mc6xA{a`K3BIloN1cCEjqUyusRR6x^uQAS+{|F_!Zryr7dKC$Qtxt#VeVFa+T}E@7D<(H|X6AXg3F2F=r{>bPFiIxsl1"
    "jd7lJ6x8o(Q@%&u%mpxVj2d@L5n6q)zF59v5U6G#8}Lq;8FXHpjq~z5g!xHGz?ulL;mr2w8L3WeqlID?<@j5g&B)Hc$9(?j<BBaI"
    "W>!r(9&>EGU5L;?wEhH+n%#8QsZoamSMkhq@e+#ZXs}^!Pv(uyZUghh5bt^nQacv;oV+!JaW5@|$Hyl>Dv4QUr??jt6E^|8V&Aw("
    "_;&W^BD*Uix!bwM6yUH+u4<zS2~HwDADgms8w%%<Q9T&)BB98($oCZeQ6NY=0ZbG`OrlK;%Q|+rRS_6`Ao0SZ$TSuMdOuw7(B8m_"
    "8uE^tp&F~m^H-_@G0>;RAxVu@U9ZC$Re|ZFbEZmfsQwv8feY&6?CzDqELEtIXt;2s4QL(`o09VHHhTii{xyV%SHU%ewHhAbGwf~N"
    "412sx5X6orRyc}~NQNjs&eBb9s;3vc8nhjEWX2<uTPS6pPtbWhSuP#|X9zI>Ucd3agnbO#XDP44-0N9r2?K^dSD3!DlYR<C=IDEF"
    "tsb*<3A0_pVj!C?oLRI0M30=&13_6W?2ttPxdjQLf{oztoCY(aStwaxn$O5LAP0^AJe*?<EQ6XCpp79m9pZI;=eqhL6ARVB!go83"
    "01;B^==V7qwp@tR2k3xSVi*TV7MTjPvz!!wWy3skuK8VmUpQ$qz2zM26P#;u&q0uZJXmzoVQ-ca|J@kf+=0jdzf7XVr;hI0_%p`R"
    "-bv~7RZNYs3+0ozM!XBm^O+`Mz+>Li;W^?#9Uoy`VJ=y_RbTr5pf5G@Idkjb2i8L7Rx=+jdgT0<VjE1ufpgRFsV0e5BMW&IsG~F8"
    "3efgiKYN|_ldD+x;>9;^iNQ6UvH4rr>WU6>b=V_yr>QG$R~=Gx@L$GR#th+9<a!x8-UMA9q_E7b31U^aZn~6{c(!y=SbG}*<?1Lx"
    "PD2?t%(kJ!2eqLPPfA!(JbaocfeybX`X}?oX?SMo!3Ne#BNr<F(5{@Sakkaucj8p_kdijp%~QBch(yjX_5wMZecvPAiH4FhDKKHV"
    "&Y07=aqGoMzi2Va=DbqR{)h=jxE&cgMlitM;wXT(A3BT|!3kQVZyhNN!e(I%G?97w8R1#E&Br-8L14eo_p)Z2Mt|~5??~QvjLOV<"
    "x~qfWctl$1V{%0PVxxu!!B4ltKFD2mu|0zyo5-0`wkxONSQKxIvV(~USFw=tePnfv)9a^HlrA)|5S7&Fnnnz`3}VUj_07nE{8`RH"
    "nk5h{2;;2Sq`=Vamc0!XdkF2&DH3~9qQ(&s16ru~_9ZPy;-J=yPIa&$MleD=`by3$`DCvuz-2;)R><?nnE1>-Pahp+QE>9;JAb)w"
    "CyZIQ(a;{_n~E-4(yJ=3JnNmwZm-mH%w)H?Cmj%aFRXV3Thoju)_IQpAZ!=hF;nsnU{|}_ZBAhdfN$nIEUyv+0?^xgRxrY&nMJDx"
    "X1`t>oRv`tAWobQIb7Fx6IAp45ha+#X_Ye~I7+d=lNKi~d?b&6yICsen3bzrN1JpqJU*&qB8R#9THhfpfQ?|Iv5dxv?8n_G66L8i"
    "6cP^r!$T<*PSM8FXcH9*FZnWJREXi9yjvToDp5X)y4F3tkZbC{4H$Lh57`X@D+wWL+%^c~AGr#maXqPxA$$&zn&u*O8x^1NZa0J6"
    ">e4xiCS(vbZ%DXM&Jb{rC-h?+72&B)vZixZEl_Nv8<kXFFdc>9g5eCI_>7igPYn*kr-j3f_4!EDCF0RqLB7c~Y8@i3xqDB#7TSQ9"
    "%@zpyeh`a=rtu`<YiQ~?YTPfeyw$A-+hcOEYCQbRe&CEXRA6cc^~l|csS8yGSRP;)<UMA2$}dNFO{KmLI2OPDTly3H_Sb(8HQeDI"
    "TYNWljW)WV+UwpAhn`G|3nGneZEPS3oC{WlS^uS{kr?WhdkBIJ?FbOqNKOShqd+<H0(9JRD5uHfL;yAKOlOqk3BYX){6p@C@)O;8"
    "$iAQnW4fQi1wW)&>2Fk|0R=%Eg`JW;nOx@rqd1^Tfnz9y%>r1<;}RN5QB0(Tb5Krn{CtpTW*Op_K#1kXoroX<37;p^y2Kj+c!?Ym"
    ";&TP7nQ&8nLi!Wo?hZGhnWL}XvA2GMCIVxga;hgq%<|oZKc$FgfuLOw-g2XBbkDzhQsl(n14M~U&50^V3=rH0hjhh=j9lRGkf=%Z"
    "z*r)D?LKTLyf@-4{d5XQ4VHK^WjBFmH*`yz?2U?t=fMN+B!nQwuyCRGdB*L`mkL$`EgAu@Xxcp}4@&tLI?9$yt?aaL>Yw*i>*>NH"
    "(~!YPG$@zD?+M7TSp^|6==91TdlDr%wfP)RxOapRP(29!cJG7~<UidzD5)YUlc+)X?Y$Eu&~dJ8hw&t<2>&smMCv4kgCV{B9_x#z"
    "Ga=JaK%Wi${R#0TAx6TqJdujpD2$lEV^7J?A?XP4+l8k?UGmLP**6}!RH81Zm{O=%7lJct7J%TlpoA%|!t^ODBFnh*VvsQKEXW^>"
    "yyEawmhdc565YTQK*r52Mj5l1He-~o)E7{n?yfh`u$Ng}RBbc+s}fS{tjcX0JiV7h9A*xqPm(^vkmpbNkl2)#>KsTi7UL{pAnqeA"
    "Lp8R<1*tFw5ucC*4{D7WR~_+$b}lQ0X-~-mfrcBh3BEy7b(=*8MS~Raz6iO#<R%DWz_AK5svf%1;V~GYBQcAF?U&@wDXclUG7`-3"
    "?s~drpt%D=I_8m~Xl7P+di1`Fc1s(OP>?lbhA(_5!v3WPcSW1v{v?dt-EmThoYZfLGm?e_M^^V#Xs_FB9~4G6U_8RO05l7;$8(yj"
    "ci311lwYrTwmqgQx_TaAK|?|BG<z4>AZ8CS9iDD+xRH0=q(}Dc&2Fta7v!(XAsme+vnV`{b;!PrG~axGbb42gFi)YVogvBdz#v1a"
    "@u>DXD6y9QfntuT;a-c0Iq5goU6YUvRq`Tw0_FzH;RI;ID3FKyM`n13g_aP^3L+ozSj+v?5n>}f!0({;BKBhjtn5d$sfpi=ckGHD"
    "+Y20Yld74i+vdHwUNAXE69i``4h}|TfYoDrhdWe9Al}x>(#}APo6P6F9Q}+>kH|=vTe~;mDpobU(c#=Tww!vi<ARY4@|DTf|LIF<"
    "{`jm3pWj0ey`e=!pNp?A_6>RZ0Q?XKQke~;s^zeI&#-EQ5Y$ELwl$S|uz;9Ld{b{KZc-z^tQdx5sfq&ajjHZx-DHWwS+InAjW>lm"
    "fUR={Cm#*%Z;rw@n6nXvO`5<pio_XHRBvr}_hhc%L|r8x<%gdmi6zIwI-=<B=6Hb2oK*~jN8KVuTYxO$!XxBL{}I;=fCgo+TMnUD"
    "=Dwpc4%@_cwfDkbqmJci8%}3rPwUk5#&ylYfro>)1xH>tMN1ch9XS%;><BJJeTr6##fpm>yyVus%*R`7F3(jtEe36Sb$sKPG$1Pp"
    "C1tTPUZf|swB3ZQnv)xge2PL*8Q}l7C&X`VI<|@~XGSXM;6t)Hw>uT{nHQ|~nY+zm65#+iYmW206T|G_0z!qdFVb^Y8+F+~Sxp}x"
    "uUq2)0J5MyIO6y_8avdz&ZLzUd8bXp6|0lpcSicVtz!gcQ4z<Ko%hK8(@O>dYTN*~nS?R5q6tR!6Ol;|RxqDZZ2CUJwPZbJ>N_ih"
    "_-Cwg<8wwxrM@ghXB;gDdWruqNk=O&@9ctmt{l)vbcA{Wp-C8qCJl9`IDBg2vVKX6^mOa=zBzDnAzl)l=t<whuaPy|+e!?|5sfZ*"
    "`~YgUY1V+YaDqh%dy*#+2tX_yk%eG2wEXB232lClNt!cXV%U~Knj&m+WO2MlqtczQqHfR<^gwxw+E1S>6uj5xqb%bv1Lf}^qEAS0"
    "o^~`fT1gXS@F<qn{1VkmI*!aL89%c!1hV<?v?wX*vsm&%(Ho&#q6tzi1|C2)mxy*zBvmcXhNL_&=KpY<&k0H&k3m|o#+70uC(p{a"
    "$xt)mhxD6Gcw@ng5z~MD4=$?1z%hSqVg%ob`^2#PjA#S`MUvvc56U^H(1zduY~~J!@f&32=#<z<Rlsxxs_*cVQ05AIa^()-RYOp~"
    "n+SlBooYw;38L^OCHjT8^4p0_>ELt_>w!`Eyi(K~)auSq_+Wj7QisK!xytRXY5*|tAdePYA=X^hu5UE<X-ug0smCb!@ZNkL#HVr8"
    "3t>x)2O64{6#V_LpKfgKo8=1{;wH^Vnrd^%r)QLV9Puu@s|(M_*Lf$2Y4ir#4;hujM!<>^;K@)$9w)(*^A98MhlSfb=|vTE_+o8%"
    "{Ak&V+5~h6Cn%d3HwhrpdabTIZ_F`cs5k?nVsq8{9XmLy+CulkH?Q53$~!$@7XhfIlig6rQqG1saz~Pl#GaL+la#FMj`DkrMh5vD"
    "itzV}_Te2z{6#V>nQ8Z`8Yvmtpo2quW_p>&!8hr0qj=0l@gt)SLd&bvFt$u1*=VWKu}rq}5p3W=#M#>#=eAFTA(M2^!Jf{c*>fiU"
    "P&%eKP_b!HcPeQfxCSP>nZ~?2vh2J&^L;ylb$IlP$tX>r>QY5%Gz~x^Cr-M03CjS1zX}8=kUI~V^~#5SCGJMeW~omc{gl894%-KI"
    "-<6^HPIS8wN*x46R@UztY_;S_pTyDM6w^{vM`a-zXG4&|J~eH=8AjN%?}SrCV_ChyDY-IC^j<fq_+NiZu7XIv!KzRfG=vSp6V&u1"
    "Xs_X9e{kO%YM~s^D;*x9U3Z@>q=dMkqi0`*aQo|D;WQWGB`66r0OUa5nOHNm1}uLn9u#Yff*aKRs0nkscuQGOn=t8tXjMpA&`5?-"
    "I<)t2E8Zb70qhpH80sAc5uhyUdsN7|Q8OWNSZRYW3ntsrz6o2XlFij|`1ODF3>5Ud=WR2~W(~y`AK?{J@o$pyC)fl3@Uuy$d_xK2"
    "7&|vfiw!lo$>)zkR@CMTZ>B4L_fSV`pKC>3A_X#nZSmzKA$FM{5BGvJhOUq;xQ1+o$(Lb&ns6d*6Qv-h0;>-CXi<S&8KcOX*hG+F"
    "ifWCYyJ{h*VwQa76GSsMO`iyMxIs3YP&$f0yqgYtC^FtV4p3lH`$DWcbT)(v2m!`(l>L|TtrXwrNj@gheWQ`}S9FwH8ALZ=2*1c?"
    "{`K#;3lvzFj+2H6#4a?nRc_3m+af<(!oUo_3Em5m4hE0HNy`;rm&-^xF=3M~CQB2J)~lUyJsXAW$BFF!na&}oc2L5I0Pic6m?)q-"
    "RFnuMjKX8&4eQ-$3AG{%Dg}OU-e9ZxD)B4~kVsi0%h0HSAdgROy!%~wCmhec9dQQsV9A)J2n1}%xWr?pp4ORVVH0gZk`u(4Cnk;$"
    "EZ8Ya@dUbpNi+58rU_@E(XA(mQ3yGLA78xme?Z@xMsMI2o|%*xfnXKln!8>p_1&?@#pTZpRnkdjS8z5((bH@e8HXd4VUk#4Ja~-V"
    "LiWSN;Oc!6S?>F^5o{D?T~^}+MB0fCXs<Ai!5U-6MH_dJ)f=#}w9DzHG_)QboHp~=B58yC1&~a#;|C@vfa<h_rBsBOB8!FQwkRac"
    "u7TtupbaNjlSG>E@EZR78rhB%Y3unVCzBW}G$eIN`Q-?k20KWf#E2jhAed}SjA+zVSC&q;lz)si7qUWgyB*rI15wmdx=Y(533K*t"
    "QFn|WK#67Oh=}qZtT66RlI^`DP~>b4Bt#2<piYw)>y?32v0rr9jn~8ZopcFWx8+N915~agtCEB(s$0>NEUH+sTMGfJ3y~G!13yzy"
    "TqW1pD2vRpRx(svU}*obbpXA~TW|1)EPrMY#ixl*5Tx~`nPcoCZ3*(`(DF*UC01z~)D#pO9gw0+i8}GrGtQn<_sVp!hDY*K!g6WR"
    "Yf(cLy8<Sp98<U*C*WAz-@aMF>2P5`B;9J6n%g6!LKkK&FR)vCjorbG#Hzki_Ddco+NB&>X8CtwIlm@U-a@RT{qjU-Pzuejp(I`A"
    "4|;7qzEje9&~Bn%QZwF3G#&{lIv6_qBQnysmON|)v>PQrQ9(sI$D%Bk<adTp@tIMfn`Ff?YKTR}$jEJB%N#8v*0hkceVt7(>VpI|"
    "hA;oDRu0G&d2L^D>fr~8&6FQ%TUfW{Zgj0UA0|Ae8+Yp*hT5h2cD#oeKC4V2U}zoUtHs`@wbJM!Nh^;WlT6w$a^1?{Yea>7s-}ia"
    "1L)PClu3wCPN^RQmq8#T<*W>v0SLWunyH72$L*m>*bh->U*ALa2$z+{U@%`T!K>byiO1yt?D!}izA#Y)8G{0rmBZRi)Rrfyk`n%$"
    ")7;3JGp-iaIaRv=nu91m!1^DV%(C<xP1?qGddy=a6-!D4uo3s@UTQ{O&hk2qR%(g{R2gXn8+bw?<1y^V_~%MA1E6zgKjj~6CQ%aq"
    "0%RY&n`lcKAG29)u&GAuF9--eK{uEs(xSWqgoCYBp1P>o)cH{vX-u6*sQzi@iGLEZA&uV<@GdS%?=6Z2R(kD_1cfUn69BhFyaSL{"
    "ciCN#<ZWgMl#Ye4Izb_;1gf#@iHf8um2e(cfAe;cppu@2RmNM;AwxZB*@3}wSTZrmiC&>WYQilZcg*;4vA__Y-go(Dqt)BKjeN9{"
    "AWACaMHP4?ZB`y5x;u3hkbi&>@R=Q_4Rf1amR3s`ktuT6X2qu)9l?nD2bGmN2P3)sHz~$q00J;n>ORlzyJkdY9yG(Vko$9>Id6<L"
    "W?E(C;u`90(7ES<w$o(D)YT;DYGco~^hpMeu-%&W&lLJ;fYT^yA!(8KcyS8Dm7hP+SVZa=3fOMc>Gd0>f-I5p>T8@J%@ba5M0e*>"
    "b#OT>q!xMvtw?prjXL}~&2V8;mP(DzgnRin!d~X@>MDd}8Bu)_-h^V!Hscf`yD{51(Tj3f1A?N)hIbK%bP-S_ED>hT>>ih!#%~(E"
    "jZghdj<$rdMgriZK!`*GoinW5@J85L%yL*YGsVBa+MNJ%3L%zkMRd%!tIn!6x1xzntdzA-!WZ)0oRL)RVuC7V>a`2!R(V4mfBNZ7"
    "LiV2E0z|rGPnicc(<wUrNK<yU8IHn|v6inrJnQnwtY#sHq!ozE>NqH(zYwuc@g#efTrB|!CjEB&7@Yh+j^Ov+=%NE%+>>9!tuP&5"
    "nmTV*4XYRycNvE#ar=w(K#mhybEp@o@w!Mu3+s&Rsh%y7j)ybZIvF+W<=`wW>CD*NVR?RP@I<BTPm}mNtwPHl!30)=$vhr02EUj}"
    "+U@3^*g`gm>qNv>OM{ZucFzg%nB+O{#3UgcKM7bNjZ@<Mm_SciCK1Avh#f)I_z|KFa4E-{;y~%!G3$yf5rgRqk73jLaAr^^Vy;Ox"
    "Pz*as_;>Psk4Z5Bq@QeiZB{i?kHV?hbTQl2P-un|d%bH{`(=4HFtIT^+3F`<-z{2o!@VAMAlFXZgpmzF6dz5NCJ;p5-S=)ANZ=r;"
    "$K3fOJPLQXNg*rrI>~rXo2f5}2=)acw~Gwads<sOPrEOGCG-wo)#319*B&kV?1zgq#l#eibj0KMSH397qJJI^6I=Ba%epjsJ-vI~"
    "yT$x;q_8y5)o@gIfS@za?`XDaD5q}S)bu3&E}5*d3$x6~a;Z9Q$)<vuL?~t+UPr-PtrIy_wR^M`_#(wZNVEZUh;A5ZNd^BUe&}Bj"
    "F=*0o^5+P(ApJ>k)%Q+gNl{63+u^6pQQc;>PoZzC+MF_P*C@W$D62j76~>Y|Wig^W%#L^@j_m`3D!ki7A)h6k%aGTZ;IIHa-p<I>"
    "Y}kzksM1y*D(lgq0eTG=k@^r&7bAw{h7r9-AHSH=v<c_H$@=&t&a=la_t+sZVmDa`R2uG+FCo})@mQCsvcy>~1ER?#<C9~jsZAQl"
    "X(~ncfjQ9&c|fz~hWbNz-?qa&Y>16s(NZv2(-b{nx{B7Clx$I_=0Thl5z3&cpwfMfCE2SKIcJ((Vyl0^2^4sa*Jz#n?qcCK^P_YW"
    "13dUqaXRud!UCG8lA-pP*$A8aFXsvXwoA(b3HwD}HNCS|<cYXNC=S3+NNi7na1{8-&hg3MNjfDrqTR8~!g8T+XCtmBZZ``tH0Xr8"
    ">I5YlDFG)>X2+VV;4HHgpm2&$%_N+$66m58C4|pL)(@2$jA7h|h`#8$VbDl(O^h%<SXsF!dd<OgNX06P03D{|6dhsv9GI|tR{klh"
    "7_q%H{9$ozT3DX0t^&aUKd@jWm`JI98u3x-R-x{CSdu?6Tr%E_oI_&+;y9U}FmKHGCu&2uZlX9I6mQNnx0_iv$pA|E<D@eRLKKvX"
    "t)(NzMJU{b$*OE|`~LcOvKk0paFd?BRud3fB&sXeU~RBH5?zr$C`DxzR^uc@1%|wEEYSQ}xN{nPg{$j@h^$-8may=;xQ-UyUDDSZ"
    "bs)8frCR$sKhLZuHO`7nP=67txpU_Zu0Q5whz`YvtZb6r+m@!+Cym!W?eyBr&z3rI3|je4nX~5&c&q;UYj?g37smTJsyer4W_Xca"
    "t6DyD1y!A5C&$yd4t9T)wKmb-_;Ja^<2I5$>)eRJizc1iIX$TLH0vU4*DE?r>u@=|nycn@!YI!&WaCK{3kpAmnvjQvZ82&Jgy#u-"
    "6#1Svt(cE$V@iK<l{t1&5Aj7P(GU4}5NjJ!D*`5}zrc`V63<d<2N2WCmc$KDXQ{ArTFSs=zrp|Z!2?K;iC0}3S&16;jC3nGO(H77"
    "aR+$?E61x-XB^>_J)WWK?{UEOCbGrCDNO;G5Pf#CXC+X03?cr$d{G`gNrKv~ha6~$Xvlg4qpw#(0fuE*0sWEvCf7jOO*pz*T-eH~"
    "Yt!J>Y*Y9Vllcna#SVV{$}*2p;A%@+IT(y0baV7q5z>aJBNNykzk$knXyHnSE)&VfILJ=Qq>UUaE9{Gi)(R<SY+8rF^ksPfixI=9"
    "%r{N|vHGSEU+?~L<qD%<FeY~0o#)V9^<x}#9fylI4R>J0-(yOmlSPTf9FFR?r<Bnst+b}f5YSz3^;f3TX^^%Beq;TtVp21NsAtSG"
    "Vqi`~u`$g{&32bkg2;U=bHfLG;Eh|eN12)SS@mkw7>nBQ6uIpuC{KG@wuMJt2qzr-P8{3!Qm;4T5L!M`stAeNofb!`p=p<fIqC=0"
    "ktQBajlU(!Sh|LbHkl9}yMm5fnjY)rAd`A%5r99LDPVne0F_!df0`oz_4w6}?%lF$lp7sG4#8=}X*Y4dsmw<eQujP9XCt}+L`KmB"
    "xfyMlb*yv3#CV+C2_aNaDoC6oU~qOZHbs+bVLk|`98>-xCrRP@nEdco`d;cs>IR2;uwH>f30HArP(j=nXW4ucScs!}s5&H5F>C)4"
    "yyYhOYUre34h{>2g*Fa&3HOY#gc{%y5xUM{)$ayC<eDL62NLdMly43YP9YmPQ%9GfEc|}DKSAbU3#RWlvhOA<Z}V!BaQYMGfcr#B"
    "x2a2grLHAa>MVsaRJI|Kd1PYW_ex|&sdl?PEx~fd9#$gW>{ie+<12{HM6rpRO|w|#QM8`9$rZC2Kn<Z%9K^UeAbOb+9<W3-TCyjy"
    "6=G+h!Es4GHa(Nngyf3q8toHu6xoRe|I3nFj)d$`Kmxf)L<1)ibezu%`jnY0dyBQx<jBe$sX#H6-NA7BfYF(mFmdQDX^rsTy2$pg"
    "n>!^yNdjwTv4XZ$C?DbJHAj?aAudxyuk$m0qQ4;Ae91SDinH)n3bzS72%OFk&BebP4WEC+&|^R(<J+^FB%jlb$>gG$n^~<>&Tn+g"
    "EemJ%PVw`x?1*1MUY}DzQvC;hzZ!Q!<%@cn5~>M_%m*2x@<{2V%sq}>m7VLuOGrysN!->jeK={XLkQE{LW^%UygY~*Y^)Dhb@^xl"
    "&JQ)N7`ZzU^18#h0u8h<89^(6t@$T{jAxAglB$=%S1mzv-#vc3sSE7z+?YtAnF2Z%gtyQdsACTE3OqQW^i1B`6<ArQ1A?j*vX*A$"
    "l|9Sn;^;MAjFG~`1`~F?V7i<mq97fwI0|jZ;o9Q(KNP<oyf_%&hV3^+=8NS7s5+eiTRWM`040r4*M~R8*&0Q>EtudYvh;`)sS8kp"
    "V|D8UExVa*y!rozMbmfL8Q6dps<ELKrNbPf_-Ne<Q=yf$YmAuo1x4FoH0vE-Vt-!lD?axmR^^On5;IR;c{$P%UhzKZqq+!0Y^UTt"
    "Uenk#XKxY{AF8si0vwXYe3$ATVehwUe9G#3b-^`pAB;oNNO|!)UYoM*A8H6yHcDYh5}g_>|C5R%2GTdi<8K1x(sIM0Dq;O-zXnuo"
    "!ua;+H;05!-XYckwy&xOlaFM~7cQy+r)oSLdG7{q(a9FRkVw}o$tmwGWxsl<C=0>9(Ti9v_y<H`n=a(ZVa5FcGrN$^41VlnmHh~D"
    "^-;}(iM}3;NQ8sx%H$A<UuX6rGmGetC|}DCuv}OzD`BN<#yHXliaoMl|AsGs!feDiXZKEwxvHJH2|g_PH5awFN-6qG#rU3?-hC=@"
    "jGPoPBz82InXXaJczELEC&zH)dA^N%tD392;6vv&6yH2v)jLO*ww8IK4VgTm?4x=KwtlO}j*wbVdTKBN%(M_iiA?S2I4uil7Wx?A"
    "h%>L&mg`xEh0~U8Tv{1!>K>XjAv>+0nSl;C#Ehk+xNEB>^E@-T`rx1-Q_{-nk4AtBnd}h=3p~bMp{HZ1oxbL)8SfR+`_jOy0A!rn"
    "ySUN*gEgUG`~dGfF-b)r<>}-&bRLP^Kz@~O^V1#9rTSy5gr8_w&Ex0A`n#(0siP?Wreq+8mOUZg%dT5T+yo6fLt;V8Q254s>>gW7"
    "hVc+PEkc4>03Dl#M)#rCae^|j{q86SD%IK6^-)pidfipgv3ykrqSdM2cRvkSkdZCYWZ&nIC`*1;rhLmuv{HLf@NCdVSldNC-p)l<"
    "W(+e{UDIS)&#)7d-ZG-NuPVu3hG?x)(t02r9WLbNOowWiR+ipeu!@C~Dkw3+%^5w@voq|QB7~K0nF0g_EJn@ovsg`Sh7zW?Ir_e>"
    "kTr1HW9T(57AXxX@!#fTlypCs_qRNRXNu+U#w{!!3fa{Tpu>i6=*amjzoJ<g$a3eX7+|h?)M}I`1Ojgc>}{y?j-QTZ^(RPH95;fx"
    "$wwgfq2kP|xLYTF0X#R;yzFLp1!5D4d%oLz%7W<8nr<OXEcn|m_$UBNI)`|A{JK@4)aP`?eRU(k?T=soU;pdx4#bMKKOE+NLaR8s"
    "Z-bTNNY?&wyF6u1JsEb*^Nb~nB#XmgN%RU(BkW!2LJh#S|0hEmqwHPc-n-7`-guOjsI=Ne;h;O{Vda&#ygcmCq`+9o^9hw3X6oN|"
    "1?I+ELVDh5f+<~bpc)|fGe?m(_S;AxKp)vf|9OhEU~jB-n<T$5!db-vlekAwvDr*doAIOS8>8m*UwrjGLgDX->I?NLp+kb}v+Fu-"
    "7E_hwg>ngFYpYtLFZ@R9_7j?HbT$~hxxWLriPVVfCl|d|P?)_kF|p1Mq9dnFMda)t?_{C!Z1tR*X&Ph<dkM-EblR3SNF}5swP<9&"
    "NYZ{z%w71Bi-I92nb_*4yw>ZEA6ML}@IW@4_eQ?>$yDKid#HpjZ+D63@I}Fn@lBir%uq99LfRR&!c-x*%;rub?!Jf#14k8{H{DdW"
    "jgn}cwr^OICy3p#txRQu+!KJ`D~^pQ7m1d#lljMH4ccSfj#7u@XZ8Y6^xCw*ppI6P<q<Jl$U(R1OiC_0&Z0UjbO*uCxw6daeMSj)"
    "i`UJrt!ztT$-YV7Ey^{`XU}}P9p;K;MhhN5?h7AESbd~VTmVX?%q(PXju$F8u%{5R=TEj4kIAZe%KoahCv8p*+WFQ-OzV=_xw(yY"
    "ewKYX5K5h?GIj~)$%B|==({~i{J62E^f$UJxto%tV2emCV;mMLy^qn8{xrwN-BjH|IQj{SG~JgkcoI?IQGo7sCm@t`tQqaaKwiji"
    "jK<*T%n4byMixTNELb?bW)At(qycHQ`3QB#*smg#dbJ0E0w?;11GaPRMur;Z0@XdlbJjf}br0p3f!`7`)1(eE=&WJbVfZL$&JvDS"
    ")X5f>$Gc$Tb2I>C*>Zc5`^!x5(MjI123!>VN9IyrvbTEj0;I%6L^P&lNTeRo_dJ>*`allRvqTkVP^kST&j!&BXlEQd+sI3YJ63a}"
    "Rjk4R1#l+$qL60;C+|^~-`S6V1}jn=A~&3R6d<>XYmWSoGFstEIfytf&pIfFx9~R~Y{Ycq-69GzNFn+Rwte&jThhx6*nFBS9FcP%"
    "$}Eus0r4`~x;k+mE=<wp7M%gM_8>Qfd(k{us*!u7XyVP+?Xf~B6l8@aI?r;=JhIdCPq_W==59GtXmXuXJv>#ioTeqEgei|a3Zf%Y"
    "^%s*9bBDov^F&n&i_9!nnYe|Bg?rN9TX9&z-B(rAcefC-CpvvS)(cdbi>11u!`DuBq-L>MX<#z%r#NPmO-?>1lOX?*os*0RA#x|)"
    "oaY|t^n4E^GmHD$C>aonx<~N-U!rJgr<<~+-oYq>qvXj<`7$m^SyDjp$p9~=Fl7`;HG^zG!z=?#lZ{}1*uG6(dY3vGNG*Y$lm~C)"
    ")<qhIW|H;B1|4PwCV>~e+IuC}oa5w14*^5sh95{*O~5YEuDntu4wMiNLaq@`38WdPSV5a-my8Q&9Ykq6p8QljQr*hJ>5lppXzbXV"
    "xpx|V?sf`7Zh{ty_APreLZM2PoxV3~R)h#s<LICj)#0_Pv)@9(u|aSW2g_%iRLwMzdUlQ)8?~-!J8-6`x3ja(;7>{H1XtsdS@V*J"
    "{A{dh<Cp><?ZZNiX~WBs8g%&+%7RTxWk})<Y+_EH*0G63iWJI3Bdh^ZT3&=Q*k~eZiY%GaJX8^^Q8C~aOB{N~h8UB)u$@R8m-$M$"
    "#Dq^cGuBFDm6aFjoJS_^vr#LexRb9vwgO;-h9Kd$1ZqOMyAVLI)jCu>N3rxfePPs{OLBIVDDW1cyG<6+yLQXXy|{GIb0<q_slxQL"
    "Lx~K#O__im3#qiHhxcrP(Cnj_Qh`rA1NY5K_RlI2+EHoq#?l1|EHK{x`N?ml5$c%DM>cO4OY?b#Aiel7A(q`0rJ&pf!m6=+W>di~"
    "q9_BF{6ZUTHyol9xuVV9lES0-FvXA}nr+d}){RoAkHk9WAAo5$$O9;fiK>&x4ZdhIfX^2LmMTBPwd2s4=$3KvTfE?!RLqVnsLo*S"
    "$7br@-4q4YO`%%~Dsmv^&2A?v@{1(J#NykIY~VI5II2DHR8ycH!1%TUa7v2tCkpxBY{u{D;M@}*OeRawOK-NVqR<C*3@x(9KrYeo"
    "ep8i9;l4RLLuewLJK@Rz`+UJr>f!tY<ev%K0B8RPyu)9pqW$JZF|U(Mr-WfKYyy9t(EX7v2iSBIhea5=M3#Q8rKGBUiv1yID2R5n"
    "``4g@xEK?}SfBeLuFz7bo_V4hM@k-iQH~!pK%ws%m~IW$UAZOME39yiN)5&zem@%Ny6LDC*_(nX@pV%gUzqfkL0OH5GF3{aTi3fU"
    "sfr^PxUaJbwMU$+V4|czBSAXO5x5-E1b5%lR<uqr=W}RY;AYp<Xe`6Vj$QLBG6$YGXReOl(8)CI5Do#%QwI8bgm;Xq6dP*~%yB^>"
    "G@?Be;;$>%U%WjgSt{xdooiLR+#oiT_*E0xQ&H;?ABa<5DFZW)*F6{%ic61vrNIDT|4+a)rktOeUn&p44&J!-7YcJm!x~tu9YF&_"
    "K?Bnj5}>H*KfuJMT^nIQ2nfDN_nMa$9+x-7F~n{25DE}Y$&<;@5BgFcSCbv+l|;H(RPBfLHrQt=iNxld(ZT0PiQZ<E0Y3cr^$%n+"
    "hxhM3FgFQk+)&K@_%0xG_)zl(4dxP+HI~m7U#s?$^`5A|j2@BSzH88^)AV^bY<#c#N}%2*dzOiLQK+2R7b1JX!wZATxD+$<^H=>P"
    "uXPG_R3FqwW^eD+ST}HHeWP8@joo1J`_YI}?sKGf<&hc48lq=-S^!M2=?_N%jk|sjn~pXdibBSBaqsnKM;!V;Mpe_tb+A4dB}Kw_"
    "xw~0Ct{)Fc+N3#U$lral)=;Pkw*@AcO=gg8?m1@5evlz}t+%E;iz6w&;V_>qHjad4!VvZ}<$ZeI`Wxg%7g>|?-Ow8VR2%4frVM3x"
    "*TWZ;P=5W5<~?J$!P5l=^WoRu4?jZTQc>{~TIb=tFZf{{PXDlCevluG-TdRL!!-Et>;DNG;PC6ewc%PpYB>D*@6!$c_dnQ2`2n+u"
    "A7jHRBdfDRW$nu&i+j^2=~=jRVugm6dFgX0&#KfCS?T&?>{imOz<U4yJnW#GlXGVx?LHlZJ!t(st#su14!+Upi*Jhuh(f0E!Z)IP"
    "3ZEdhB?8vO(F<Dk=*k~^!wg`gHFv^!M4@C3u5>7cVkfLeVa=D7Q!8h99uCK0tUFaQr=otw!sKRxRT%yM%;*LIZi!R|^M&#3%XWn4"
    "PPB`1<akf;k*ju81IRp|UA6l_fc*S;c<Z0fW)kqt5t9mvew0|Ef<GOOIX18^--Q+4GI0z^$q17AOT37_7c57cL*y*vbEgN>#P*R-"
    "rsN@mMDSB3!BPPn%vkZ%e5i1(-ftba7!``JHk1ovOd<Nds>!1Hih9*ZqHwr*qERPpE%YsGhaba#tS7Vfj0{B_TQfmr=ewg}A5~47"
    "fpVR!cvl%o`Khfg4bwwL8AsMtHC<7=yc6Mr@f7CRy_4!ig<6$x-@?$N5`*D|qAx(z4YUkvZtusWwil(Cx(Yk@D1XmR<KvPghTuO?"
    "{dY9o#QO-2!R7^i@ayjgG6-|kW>zDO31o>0bW=~gL)gzfIv@x}NY7U}+OWZQk$_NVnN>){(L6`2y-TJitT;(WhAMeP3yr8OL!v#}"
    "iaZx=G>UpiWn5(&*}}PBjnOJa0hjGIY>zHHY@9mMPtYu-rl?qs0`La>y%d;Ep8hej6_TcJKf;8gRaVt^VW)3|8~9PCG*}X!m4r?>"
    "&4X-rMQ0Fv!Tzaw6krEaqHuX=J4#ZB1{uAjwTS(_HVa8b6_M_kF2DsN!oE*kc+tR{&Q>46XUqb*l|s?FMxn+W9%&~^;}GlWP^u8o"
    "{f?f}S%jBrbl8+MniO$v2IuY6U7bu_cvSu_U9n;l%u_$)A+=7O)Kq1Z#X5(n<~pFs$!w)u!XZMI5$zRULU{vl4eUMSTn*Fa6&>xR"
    "(iC7avS!HYFiOCGPV`no%dC<s4d?RAz=~i0l}t(eu_Vk5aG%L$_jJifFe%}-rE`C5!rn5JT4pA$P-O>uhqmDpyC<a6eRj3Xc&;|2"
    "9NDSsASwqyCiUC=8Y-^Nh`Xbb>m*K3a%6N}%H-Is*|<P0bW!oj%^Cu4Mb!YvuQG9tu$^D|TJS-_I(t(N6Q0-$!U6NIe3cXj1WUTq"
    "?!d%<aj}Jr=|d3?R+>}zLy1ktES0gHVx_zJPkuv3Ba~rdM)eB1%Yg~Tj;wH?l#i<<vT!0O9cgUHFn?Bwn%`ikKzC1}SasI4QIJ;-"
    "EA&D84W<}1`a(HBdZ_Alozn-ihhWA)55OdlPwZyM{E(92VuhI1oS7o*lV~eVpXmcC*g$u~5O>IOf$)@hu@l1EP+OlnO+a!nK8b>q"
    "%-Sv`)U3VPA&e4_xFIh&Aq!$ZvL=Ki<ik+85+D<tFrg%__}9T95qrT*a2@G#h_5-#W&$u#BY)~<ic2AAEeM_qj9-DkYyHH(2dIwz"
    "uml$2q2hi(YkRa_#qqsrJXYwoH!ll9Lj?^X_?Ayc$wdaiHw?C+8g2FkKGFlt3;Z#AsyBR94H-eKT9`MO08mXrIE(*A%v3j4)C4G2"
    "xuI2bHb$N-@o6&5W7Qk2>3Esu+ZNJgxinz^py|?dabl9+I(cjp0YaZdv1W4Vk`)c{TAY%aYR!s{(@lvmLUs)xLnG)kX7!n}Xl9?P"
    "!FE(HIvSP44XBK=7=Rf)xeG+HjGGcNwt^PfZZz@$;ux`U6x9z0p*JQ|$(0=fRW-`Yh?49Smgpv#{<KmhXBLD{hwf8WPIR8c0}^QK"
    "G@71Ol}ccOLu!H0*+u2;v^MxgEuC9Ol?Ne+Pm{Ij*DK)H*(+f_FL54$$2bzSTY4;*u&saw&R%w3U4+^(I#d!`8_7(F=!ji8E(EAs"
    "BxWya1X5c0mC$OAnTeR7BT#HV`pEvJWGZgyJNFs-q9Yd+k&;t4t7pZm?>0fTmcCH(mG;xqY7dt<6JO89^1;*~dg~BMLJ|3?;4MTK"
    "6(3_vdyylBcqwx}bGxRhuZuEb#7<vj=(L(LLNpBnS-CSAow_Dp4F)&ihc>tWzKpYTr9*6_Lhf0;xt|_F)=ms46+>X=b=JNkaE(bq"
    ")!kN9Fvzzw2M?til_JOhDAI1BJ-Ir(GpQXs4RJue>%fC&5jd!oB#}hmaO6QLVR)Ml``lfr!5NtdehKo=4yN_1z#QS3`gPWjo>-gk"
    "zhD3F7za|IKsz9_P+z?2BrJ)9>S8evRtWNjI^ueG5N2o8S7K+)q#bUN)tf9$W{s-2w=vdgmn=lSuyJP-PA&=F!*`;bhS2NYI32^K"
    "54RERz?BjW?^T>_U3+GrYHUXvKUxuSpFWJHorQ}ZMZJ@t*U{iwHV82l5^Vg-I%|a(!|@txq2#jXqpAxH#X(1)4qeR3-5k|RA~7Dv"
    "f5(<#Ir^?SP>U^-b+ZtT<>a6G|FD~fc1wv)X=;dD7cM-z3ypDrvw9t}S5)jT2C#x7mr-EP(K+DhkQW$*6C|p1gog>lCHsi4DH$Xf"
    "0@<dF4JcBzW9FUaj8U~DT+fZXA3+#Vc^Xg~6{*=W%0_(FH8S=6ivNybI8M!kS47dyH2=Y~T<qV~EdNZwFhedYhEi+>UjPH8Wf`;5"
    "5HHq;q{ZQ$SKKAB$Rm&2tW4cz8*WdGqxb^PDkPXNBV(eri8VWWhl<<OOp4woB3%Lj=!CC`0K|a}wF)PmULhed7c23J2Sps$=JS(6"
    "3$%9b9Fu^K3_9l=#XYnhn2k-+AB<Q6T4i(Okz`c3`Hx?e4Djqy%@Us?Rk=gKlf6K_iXI%uDmd^CCn?>o@YZM<!)eE}{Z&Fp#L*iS"
    "5EDOSw(DBrmhbWO?8eyjadv(Zd)Y}Fxvs)N(MghdNWgWI-Q(Hx38>LPOURCc5USry3O?$9j9#)uS%en%SxHF;bhK^3z3ijNmmzyu"
    "GN#1g8)*?{FF1X7VmOag7;s>fu));LM%>WG6oQ-%c;|)h9bfzE>G+2JUjFNE;#2gD+p|jZPLiXZR;DBA$|%P)agoM3(e#+fk-ke("
    "onu&#Z?;c@V9pc|$4+@fT|;^BRoONVNlxNJ&9ihgOD?DdAo5Wc1xJl_>0#%Ct;6*_$8zMoO9N->D0OgkIFY>D)%cb=(!Rd&T+BUV"
    "p)m;6AaJXcmUFj)@=|Zl+S=e<YEM$}!Hi0uejmalE$a5-FS9&fCXu=)Yhs$3%GD8v@yNDdr?w!+`;gl!tw*?UuD`MQdZxCTsj9&}"
    "Ht(9s(d}Ar9moC*sF&0|=xG?vh>0S7scIe`zQ!B?S%YDS04PU4H!Kxfbhao<O|f}WMPYCrmhaW=)+uQnZH9h!%DH<ccz7j?#Z90n"
    "u%eW04bk`Q%RR{1d$<wvQw*<iz#|DXi#!PP@C=p2)}Xv5Z5R+kMzESqjB={1>!5LrALCKsBsbW>53sx{#^N#UfM2m<WgQ5cIcWRA"
    "HwgaT`R9fZd4>+e3u<&684veZ!d;&^@isx!b*zbgb3BY>;&=wXLZd0oVi6tG<29s02|axFbbE81LlOs1PwVjdo5PWbfP|3n8+}m8"
    "q&t)Y`+XtFti%;&8Un78WEME)u<nQKd&7!&;F3-@4Ce{X)K>x-6P=j9E0$tUh8*UaK`?<yy2vjnYYyi;ZVT)pH>RbxSgwbEMb`nG"
    "37kPUP;-8xa~F!<>f-SX%gxt>IKMn9%$<tI+7F)g<;CRYM~FS)l2N3FO1G-<cJI|pb5AnOxKNiQL6wRPARyQkE~K}rp`6q|)A6My"
    "ryIXn3Uh2}g4(<5pVh$<pS(^k<QQw%GCgxlH3M!KCh+i4h@slI9KprvQp-?Soux9>K>AD1--&8CF76^_mh!tG0*#0{Difo>O}CWr"
    "HXU7TQ6Lf}kmb^dIr5}~fTFtJ7c%=tqmSkul_C#wYIub7__@A&)uYNWW@<1UB~yWvlyD%@0g;B~OgjtNpWkruw`3`LI&@U*f5>(T"
    "x&jbeaD?rl%Z7dP>mLw|WmWCI0S;fSDV5P0oG~C`O#lmwO{79JMrAU}Zc63vt+&w-GKPiSE(Q?@&Ty^E$qY9ZhbTS<mk0nhF>m6I"
    "Wx1qJ;L2W5NRPM~uA)$60wsD<Rzgb;kuUJhH`k#5nBUcCWVO0rxb<q>vCmW}0iH<J4y>)7>lN08pUUUjDg<VH4o}yph7kUw*=(uj"
    "E9zqA@RyC<D`1~nqi8UzMUD-B#CN$Y*OZ*YI#?0;-z&+khT0!)9a3u?=^F`+v84Fcs|37q;2t5=R}8!Xlnpm&mfH*dG~@Td2#Lmf"
    "Q~ZK-*g8=uBrFRkY+1^FvGHCZ;WRwjB;Zq#P!j5H*1%^PRj@%)8W2kvTpp8f9Lq^5-1Ss1!pTyiu%SsGdx%g$0}`-=fl)GFI(>9V"
    "N7>+@!vJUk!ggv+TSRsIR6N=R5gUC-ZGH43r!4|yFX50>lk+ba#4(X#3XX1g!uAzq0s3#A9)O4$3dyieSbha`v3a|1&S7H~RGNUc"
    "5*$dm_R-5yx7J(nMqL&NGz-~7y=zt#to8XS;!mS*8V!@OGv4G)(jXYA+%p`cw^dur;GG%0o{0+M#9jx44uedZ6j0()#mr2Vr^FCJ"
    "`oMM5S^FabGSM$4nHYPF?1bpU2F%?8f0aoj4>9N}A(RP1>t%sXG$QuXNwitAS!eRwj99-!^jJCC-g}axA)1f1kT56F#>AvNTHPTW"
    "qvoT$&SvBw9UssN#SlHqD)h<ym!^(p)IlN^F7!V%#TnaX<(ev)Tjs<l5$5Qh#|ZE;8?uwC$^@L_5IudgF1&w|Xrc8-X6O{jxOxtY"
    "&{cl79If@qa8S!+x2%t7r@r4Yewo44ka%yVu7f~hqU8qdBu*{ltl{g|729wPxtuh@LvxB|iAG&Srpa!2?%ylv7}!_~^VN&y`E8;y"
    "SG&z&!RFOXB@t?jPVib-6hZChEQ=u~J|{3&<;lU`q@Y0OsE20qStyH{mtzx6IEp1(eJ7^rRha7=8}EeCvBxUaYN;P`_<%+YU=9Y#"
    "|0cGdaA0%tZefRdiVh}VKAfaR!8%io59;xj^q&v`QY~~!%<F_D$c^wI(^~9>6Y%y-Sj0^UcmM$r+9hUBy0jD`r0ZY9*cJ*|Bl~rd"
    "6F}h;c8HV!a@`0l9LduaY8K6hsCu4HY`*n^rY>rz#(={EpaB#&Q)p08j@q`NU~chn2$oaSA`P(<ot$+}Rba@=F!uP^tMEq`<-K=g"
    "9*127lHl!#FM}j(C=yXfD6%2!;o5%v!!-#rfe=OC@!r1Ld88sj2d%DGqZz0SJ~P;q7*-ar9W7V?PGxbXn5F?_BF|JsQrPINJ@v9f"
    "%L*i2p&XMeMUwaJt^E$kB^#Bohk4QT4R>En#F9yo6i)_X$#HGO(@hSvar&)EBzrX4ZH37bhb}m3NxL;|aGO;|cjW8U*03QPar`Wz"
    "kdO#^rnM#;7Lu{BSr4jc_ii2Lbx;|l_Be3VkPwNkiyV1V5LQY#p_D*u>*WT-NNxy7RTa<zJk|XM&kK#Na=8C;4B)2-qHI0Kr#(h9"
    "VEd{tbHcW|$Gqvp30WwJF=@Yg#@*G5%`91=VPcEE-UCS)umt%w@3+D9QAlP34Lo}x{ymayVs|VQ2zt1=U+G)MZhR<Y5PTlJ`$W9&"
    "m+aYuE!^?iLKNmvQ_IGa4<`x7#|dly_Ql*<Ze<w6gy{Kk0XYOFZJ|Exzh@q#iV*$X_d6rYJOs`3Z}$PG)0LyM8rbX;>SGkYm_C7*"
    "1Enb_97)28B`rGY6ki|ZI7)bim02ED_kgAPJBDBbo8t|YTk#0-y0@@Ii2nVLU9{N4_+!>j_ukot`R%Cc1-%hHWcv9gBQIL5<6a`$"
    "cyw$bR5XmFTx7NOQA*~*K0QcJ>@>G&{46{bTlW~;0qMyOzGj-7QaO|8E;|VWFbLM>Ml@AsdYnJzZhU$X$NFNyv#;O9KE}Kc*FzBC"
    "_^FZ8qrzN`hCG^!A*gxe(OF5qc(P$8rjo$Bgr{VP>u48cI=Ofo9w~<YrBWn6^3GJ?6b?7xs#c0bf{V~SI999|LU`ypK0b+@%{tm^"
    "0o@2m#fd*wNtpL;#(yVj+dYKS>3VAnd7jx*wIUa_fwANk5X}ZJ;(}2YP3jw0$U*ETJ|?e<x*}C<YWKZLRxrGY*J0_%(G9(JkH7va"
    "Uj-;HUOaQCDG4R?I#y-)yg6&ab{-pXjtL{6`jL7T%0mr#dTW7HS~7AWiJ$Q7x}a+w`TL#xo3R`zN3e?<89xCOcjL9I_+t+la-x>i"
    "O}37=bo5eLK;w{J7K(TPI9>k<FCH(z8zR4a0+jQMpRp(9NdFEl>hUwGOkbtAQe&P|j%fHI4Px_%W_MEIz#N<PkRANf2B77rlpXB`"
    "5dI`=09>aO@hYY`9IEwC=69_BuyMk^B&3t&HdbA^+FX+YVCv{2wF;a3<h~@<U=TyJV{{90dbMNPnjL9a%00eP*Ymj2Y5>^f5agx="
    "m;<Nm!66&z8$fPgWfT+d=#NkI`ly)vV>2fqC(hJpbfX1Xdg%p(lQ+23t%Z5BS07hQxaK6dj11@)YTlK4fEbGaMdGLMCdW{N{rL3{"
    "05*<}rfuWlaDjyK52BO7?H7zw=85itl_ba^;DHxGxHA|tCTZpwqig`2oh~WT{n?lhLB;-^asv4K51`(GFRqF872J0c+}8vKj`Dlt"
    "eG~f{m(lYwX5tNJA_v_eUCc35sH9->9cOA9(5D2?#@kFuCX)C*Gtg&8xk>hVKJUaqM#%#x5;VNPg&6qbjn_8Wh5h(0sqpQdRQBNp"
    "E%*DKIi?=I*S(uFy9W3DlN~>Kr0G%1`airKyyXZLjk}o$2b+q_QonyPybs}hu2<<O^gTBWXHrKPAFbdVdJ{!Bkt>3pFzY1*Y$-8x"
    "1}cE1nRN*;zwwW*5?prRL#lX+azd(6*~j=@wgn_w38!P;F-Z)`uq?gV=uu?8hLOf`4J#jy9Vk#Qcs`+|)K2fJPfiQ>6-f^nB5<2l"
    "GiAozuu#_~`N!4KJ>4*xC<(CiFej&qbrzM@Xv_67|Nmea&z?irL-`rPz;N-Cltk!wOO@Zx?jlVps6rRZW-_`FLJ`VULScBshg{?="
    ";a&(~<MKY?Hj17V&*CiS$&1QzlYVop^ZCvkCU@iq2*gLcT`02I?lxJ4B{9f}8E0>3Q2`lq`A|YU+DdI!qPv}pN!3OOSp=$%MU8$Q"
    "a+nxn7-ForZdKX2&e3%X4{?UcvUm$?XPW}63|V54Fr}IUm*Ox}%@~bVDrUN91c5<o*QXsFqC+QkD4HnU7w;3x-6PIv^I?3nkuvz@"
    "O#?)xjXQre0#C}edxY;geVY>Ig0!<@><R2BokpCq0JPAU56?P!ny^7T8FVXDgP<^lYw5FC@=*c=pRE(pinBKY%n74PLw(|WL*`jC"
    "g)dq86X#?OR;;tZogAD&ASTX>Cj%4!B$Gd!G~<j>HnG00)O^#CfO*b8nLxuR@Qgh1c@ns%(7iO{)%fG3zTE9<5C7z9i_d5)Bap>4"
    "99I3|_32|@DO8Qxe!=BI$X(jO9=IhISFF$rs&uDXaX92!A705<xU6tBcR~olz88BMrMoh3_t{w%i+l!cqNLg%j_6LHXO5XZg`&fH"
    "fjT84uZ3^IlHhJtMeg;me>?7~a97m!hCs_Z#Zo6T8>mExC;c9l@1C|=+$^Fuh(1ge%CIK*1+{#_C5H4rB#m+SrCri=H{xC>-quT_"
    "80}32sPLI@$mQrZYYpTR2q_gAF;w7DrjIBH&caaLlMXMHJWkT>GZJoCaPV%5qZBEOu8Vy4T=%RNsTGpMm9So~9ZShjeU>l?ehmv7"
    "Fr(}hspRj%f}I7+-jq@1;r3vdy@(B`Fw#5jZG0*OA)NAl#%qrI;GYu?tIrgTwmC9nCj#S;9Cqv|>4_WxNIimKam0QxRZV8hf}kP7"
    "GMYY6f}lHpj@n^7Q5?Z?YKVx^!6TLpNRuT9Sv2|kNVjM%+6~pk#E+0z>`AgtXn5f=JpwToWd{)&K+HJic-1Iz*TYrT7sjx&WT~=z"
    ">6_S7#ZLy|U}hk8D<kQk&BCnY!j$9@1)7+SAstaJa{JB#{Py<Y5+){Q%6uMj){cARk?iG}+H8kItIMWp3iS%8lSi{-aN4`sm?A*-"
    "_j*p=Yzmn7-+dhQjxyh*=o^9wVR1M&qUt@ByEwP(XxA&QKoo&Z0*ZGs2QFUDSf~RXXV{dczD6kuJ4UZ6x_}1#GLiYPs9P#4G3SEc"
    "l-YJ5m8U)rfmEiE9$vjS15R8TT?QgJTM<1WT_X5V=r?J)-vOPVhiW{YD#~SqQuof8)>mv~#Ftzp<vwtB5496cqQV;kM=xrE955sz"
    "V7^3X0dE>4NweSt^Jc$bmW2K<M1(tTWlwU^AeF}NKg~Ny5&&6<b85j}LGty&_T^@vrM_EQ#N@}uPHw1r(|&Sh2uesLy{<wMwU~()"
    "o1IW8<)Qkz+i@h5s5Gnq)T@=BgwqJ<rkoB)<&@d!a@f=ihYgx^i{XGP$|Dqpo?L<0+@O<~^!D!3Pq@(JF8|ithtMbP@(c7M&UpBc"
    "r8a!!naOgA?g-{Ml1iNC=pjK}j*0T9YR`j0#=Hz%osz=h9LLL7b!0+-o(i0(a>BSnzV}J75ws*jbmENlrtGc&V!N0sap@<c_Yr=M"
    "SZrLG7i306+(@!?q;)G4dHM8+1_0qsS`qh6pnsEy1P*B0BJ1Z33-Ha7f=Qwq2cw6WG<Y;1vq^A|7Qrh4xaFf-dya%})zqSm-IE1M"
    "X`ju=kTzg|Mn-j6!*gCAfXEH&y`{=i`9KmkyF0tAuZTJ4*4^>{<yK)n0pBeEBi5)vgHE(F2Ui-_@XG3TWp{z!R6SDULS{L6lZhON"
    ">lHU<;omhXN*&Y!9nsEAPV%1}NC@GPjRtEg5b3^JzaoOoGyo97c{H0X1N`>83Do%u|JKL8a54q(<L>gCo5HloXH|XNH9~CRHbc=+"
    "%M(cuha|nDLW3LwGNf}8Roh*{`-Z!9$1cH+36WD~-qa;RW<-wTR_(k20{?}1Vlur?=4e@Nw|vrMWJ=wqM6?$n5CT-SCNz#R=pf3C"
    "(&7PH?awtNxLwmoJJ`OY^uwLW!bBxeBD>{*EqNf|{Z{OvesK?16R@yFyGEPBb8?@(&~h#UIsa2w<?irX6L!qu4cGdHTkr>O!5<;n"
    "F+3;#EPML17uD|JQX=Y2y55fRnDi<Pg+@i1L_yI2vT06@*%+XqU2V}ngLE=+dLnV@_Owztp(L0(i|VQ2dpq4ku1A<90we~PaYkD?"
    "u6W42Xd##Co(+U&;5*WAgY&3R-(GskvlCS7sQ-?vt^h**i!z8r-x4kow#bd7MjLwwrmr8C2=_SSLsi^G_5JJx)DY=Da9m|&MkqTz"
    "rE$n%u=FAE+Ang2s9voG`pB>wKJ1mR%wEhH7C?ohFFS<o!Rrej#!hV9;tb5DOf1b?3Doslw0#mGV}ysrW(N^xlOK^W0CZ7b(Q=m3"
    "WeYtBC+VOqOLR(*;5jsa8*$Ff?jnw2(0aAy8plgEn&CcW86~-0+8Q`kt!_6m13}>(?`p??xXw#sj+$yM#hD(Z|A%Uq9#h>T3N74+"
    "ID8T=n&V#^Z0;gW__ZcogU!=rGYx3$N`(t4h+Mon6Jf=NAdX_X0grFJqSZp6Psc<LkPIYGQ97HlL-cJ-KB;tuAcLxxg+a9XDv4mi"
    "rMBLamsgD5->NJ=<AcQA%ZvYf8i>Iy^V}g&ZimEI=**>xhZ23GL-JQVs;1p4ajt>*y>Rjx5*>h6nvN(V)DluByr8*X%k~|4aL2|y"
    "!r!WYCufh2?BzOrv)q9)D9b;L3Tyd1oI(+eLk#f`;+pU9zGBqC#bS0X1ujAtKIK<p$@DB7_!s3tjD;^EJlfBaRMv3l3IX<<vdXF#"
    "lXiD3M%vUPl{8H+n}C5?h#S968l|M4rNErbpKx$da{G=u_&Wc^WZMRHX1*Y?d=wOZqXhgmx9;5(Y9ooF14sZ_O7cHi)JfqPgl^m?"
    "3g|=p6y=xJON^ftN)*jGiRTpRJ6!Db3SiRidPMgTob`hwXdYHMgU!^it%mT5$^%t4li5+8Z?wXD(wsMElnRx_mN6ZFq+CCoK+iB!"
    "27q{2dpqf%H1BqggEGb`sZ2|zN8dEW#_)%z6Y7w>5N0GBgyxWpRqjs;kLOX5*;V(b!?RC^H5)ePlZ|erMVqA=t2m0paeW=wI##63"
    "jeMOQZ^nG;Sxw`VzEUy^&gDPXSe~?SMGOD4f`c~S=;T?Ck5I5slj9(mBlSav{~!>Y`TmJC<tnA5j=({NmaV!#XW2NyFgv6K_sCsf"
    "Sk0=}^h>;{e#P*5uH9HW(^?=waRFD;xM}c3g;_Rnsmp>fKC7I2XUpI*ImpO%@*b)k;M;tkaRw+FaDGnhK08`POx44!_`w?+&8P5="
    "p;~;QYTYf#x#2ALL=mXXL$_R{woS;rZd6dAIF&)XPNBRAOBjC*n@e;`!tt?4Ew@jec{c#=Q3zt5_7Jql(KhshX%pI?{;m|WdD3oH"
    "Iz@~W%lMmlo>0LMk5zQ>E3R4$F~=o@5+%W-8TRK$adhE@u`Vy(msv6?mo4O#*rD%GV>^Y4Syax+3<tC1m6sZqI<Qp{)5c{+q+T!V"
    "B9`HJ9Xl;xV6Y>qJZF#P6dnb(52YLxrU2<8rUQR{-;~G~%oH|qOiR&B6>(%ywVP{jZcTPvVa66%zNR)8LJ1E-%}V3pghVMHEg%`g"
    "dy8h^i!AV>wHD$ctAY-_#j$Eqdi((ip?rg*7tCitS$Svg0=_|lA#u6D1I>}Bt-6z<YCUJgYUDVEOp%;T^b@WFh`|_b)J7wE;tnO1"
    "Ve`igiS4L|Hgd8LIjz`*I#$%22}}M#Hqp}QOy+#YFKisKQ<ceHfid6)JU}PLC2Izw!K$T5p_6*0lldS?MK-KNH=Rv0`veO?^mm0M"
    "^<a1L9O=!t*HGJ12|8Frp3Qo8HsQw!eN~F%;~8h{a<SNKOgOgnA)cVuQeoCxK(PxSf;!PX6OkUsS?28AcEGGF^CH8hGBRY?ysj~u"
    "JrhUZ_{Ui+5Z*h4kwL7j&$SOLo&?+h6r@4sDe8&MN!s5}I?1jfjwtWS9Sv|e5etzDd0S0S`B!=#wd&)AJ3XpPiq6G5`qJ0Bt+3lv"
    "sOFPdpd1OM)|siM+KQZOP6pUGC#IERVJCt$*Q#BK$$Amfl;ZG`aMS>;i`_=F)PU>^agxw29wdLR9o79Ws5SY(v`671<SO3VqMP8X"
    "SXbEGj&prn@|BLRwC12M;@p1Yfq)nCq7e|lGbQG3Lq~k&8>7DWSAOqOpHfn4+0JaF=9M`zNj0U5oR4rYvPHc_H2uwU{Gur7b}xyA"
    "HV)zYw2pnPWVgzzwAzYRfyA;3Z%yg#f$fiv>fKo)GTm+KjCF@|1y!`rNPI#U$<IX6s5Q*k9}l6bQN!orr|Qcm*+9WX0pqJ=9^Qoo"
    "0kI&oCDv)ui68|;ouUt%L0?Y8FDV06(PU{%(`dHN>XxDtRG|zx%Wc(JgR>8tPlg|%fV5su-QI9)ndAcjRsh}1X#>r3YQ|90T4KuV"
    "CYDmXK(xNwrWXu1U#PdetmxR%KN4%WlD5_jA{NZ>L_;v+0QW&fVdY+U2J5JniC=oBJD^8AlK1vDOX(F)+%TYgo~qQ$VD}dBKS)^="
    "36@oIm)H$}oxq}|Ca2ukB>5QXp!e_y{^YDBY%sy*K@|xv<4{_?`4F%`O+2qmhZ{`Cib)B}t0%@CSM8c)(n^J@RV?G_CR1k@K}|?m"
    "79WWhJN-EZJ{%gY?*|3*4tU$}d}Kw%X1Zc^KWOt~dX}31add@p3pCF~g)Ye|J-5CQ1Gu1sa5YLaHyL-=*wETU5f{4<LcS^sH)$cq"
    "g75fV^;1$q+vKi9%@>n-m!dy_tqWAlaQ1nk+)-`e=ByF!QVko71xgRj+-&T3PI_VI+{s3#d{F+!_XH2*^0;f=XD0$lNSoMJl44k5"
    "371q8;44D*bnRC^`4Hzqi8Ak2){)}(Xt$nh({Q&@1ca498N>u_3^8q}I0Y-Vsk<T#M|0`dziApZg;a08cNjD_ae(AmH!c*v9J@m_"
    "0;OyF7NKv+;1`X0a72m!MTe2bjOgyeC$Lj!J#Y5ZKDgKc|2;}7Y@!=WIAaDIxpi46$uqRYS=|WR;?-`9%Fwa@fmNi9|Ct=QVVWU-"
    "5CfX^NCLOiLYYZKOcl$m!_5UhdZ0jtjh{nVv4zj77e8#~;KlZ~6RLAIgD)4-D^6L_G{e?Wst5=!EBCNE8W(y0@rw@;=K1)m4;sJN"
    "eWR(^g`1+8OrWGNx@OsNYB7gv#uejjLcsh}0)d%A<S8NO<~R}9duOrhkCc>cVOgd=xt&59Bh~t;%-0AiHEmyJv(b|Kaygq{G8XQB"
    "TyhDMTyuB}@A%u4{f@?KefTZ>(Qjze&ZwDq)+q1L-Bp51+7jD%wlTpSgTvZs>A%y;O$6~M2GJ<*pw*taxd)9L`I?&&<pSlXO~6Yl"
    ";wxJ}o6NgnlP82U+@giO;7{ewV>-`-7S+pFGnkR6<2`acwuH)CAZbd-OlHoMoQqpeH=HnXLUU}VE|iHtC%VKVxMRKbR8y+ylE~ZM"
    "%TGBR{7nAh5P}j$Aw7M;Ed>%YB*(M_%s`odx%A;RoW;u)JLBq}13VKp?koGWub@prIK=b}&jy&v&X@rrH|aSqKi{1=CKy_QP&|Vs"
    ")eR1_Mmpa4wfAc{4$0d&U&96TFoY<<O~zq^(IsX?_-%WD<^n;szbOwb*9cCcwYZFK09zZ_%SOWiR0Fp9UvN@lT%n-_xDPjE&TnA>"
    "{vQ77cUbJTo&(`n8NagQf<v;2MFJx0NHP@OzJO*Kh%nn&4ODYW!50WqHsC$RVz}}Uv%n-%K`eaAxd$wx7jJ=0{K#HFhXg)V#DniU"
    "WfpB4jg8-dEOCjvt!PRuFrWzQmN<)?U7BJHS>+IJ)9?5OkH<P|P6yFQ4<kCxB^M!)$ee`wB$uRc0>{?lYeBBIvH(Jm04#pd8Mwp-"
    "lPI6aP}S~O@wUghMRP;`r%kjsD>M>*5?(MZyPFE>BYn~60p!}~)0WN`BF)gEyT#_a1<Lbcw%oC>z;<MRO7{kR@{ctJ`EI1@%Xqt!"
    "$n9e`4DQ^e`apRV-Pxim$HNA9$Y{eN_oG?z-O&4FqsYc#`nIw8Z@oQ}&d0Dy)$s$Ixyd}<WHC=tQ0bp7nL|LyL@$bN$OO#CrU>Wl"
    "j)cb$!%G{#(~jiS%es}&1v5S-^h}LD`P!}nI&}z<{w^yG{!NFnZB%dl^u;U1QxxX@t9KtA)S)L@&Ki1nlWh>Km;5qqq)Hq~A5e$t"
    "0pvA~_8-6g_U^vI|NWngpHCBokoW%h^>@`2htBXcA>)A9E>ZX_PtkoG9(;zL7^zw)SucrR$yuKus3LEWXj?`vco~!VDEVY)+eQq%"
    "+8ByRyB*pklg|iiY5PvRf$nfjy1ET*+$aD}c#aYXpS=6bb>0CEeqG(o%Ti#Hz@=emuR`rQ!lx+tibnDxr7URjk@lS(Z|GCf7Nv@S"
    ">#!DnQ0pe<pEU}Zk!rBv{QxVj)J9m;^e`#%s40f7HK10#au1tqBRBr~sv<)4f|_h%Mt0%XU6iRFdGiNHh~;Tph+Q|3_-GJvcKRD5"
    "k#v+UT{`BrUG}m@U15UmuvG+<r8ZqA=_8!T8__^Rg%TMV3#oBs4FSrRiGv(RdE~_6dYKjB5#Gbw{>yAp9>a1%!ko$0e9}`*@@uRw"
    "id7Q+z1&U+?JE`R`Q%NT3r#t80R>;=&i+%bwzcm2V!ePrP0AFu$iQd+`a5*ULoR*2Y9R?0*-#wWGW^el{DPxLCUKm^t(UCk0s3X1"
    "RV|w>>dpv|6;fO|KF`mj_~`Zn_{_6!YZiTWy5*TkN97il@SuK#!w8^LazS?7_2CJ39hFsHm9x~QSQBd&PA#tC)Pp@ZGQ6du22Qx`"
    ";Uue9A&$rDy<^n-qX~~Gyz&qH^x=uBoa?E(Fb9dF`PYYZz#btB4?n@bQg#ZUm{)v2_6M$5n9Tz1`i#O`%zvahAA!V#n2ns&F}FOb"
    "sv%Y0#KP28uOrf+^{Iqns+hoxJ%w}dBs@6`j@$a?*hC7C7Hk%*fjfYi1HBr&$s|kRMqU=QRq}TbzG=2XIz1v-C`BZ$Km`U>OLN3L"
    "Hng9GiqeDqKw=usb7q1n2pygk6g{G_`~8G*0F>A!4_g<kh%fXlC7pf-$mmV=>xSGEOL!5`xt9D#*g4)wOi~5xuYVKOj5RFF2}4t!"
    "e*G6xx4`u4t~mSIpbcl>LvUzvx@bLfglheYaL|OaC0sw<c<@+iN)E_V!pIMFe>~H#sH{xFQ1WnDnq`}690->O3LK{2=JsZD<YtGZ"
    "QrA$FIKEq)1$k(u8AJzJ?fG!{NzkPsE>}`aqF2J<o+T(I768ojB<(*FW7&&VqiGRb_F(l?#R3n;Wi+3cS+YjE;n6h}sa59rMrYH-"
    "Q2toJ*PdF)VE&!-&s7|Si>Kr&KojGl5m;mRBdFrjtCv%16vO-%$x+b<yjsKl^cxf1SN0E%J*s66+tBlYKd;n{labJnYX6P6&b=c<"
    "orU%JZy#t$V-|wHp}w>-BsyEND~asNX%5!FvT}48u+u=zRR63ve(F7(I4fb&Gw&@&-O$v%)1-c|Qrp_F5kR1#)*eER&LAt=i~^+2"
    "y6u_nT1lWE8WWBD@$$tEErN7tb#yfm?@S`z-%-_>)R}>w03Vb{473~cWF*s3F#q1sJcpv4{IJy#|F_W|-kG0>c{oRv?(7+p6Wa~5"
    "V#~kBu#?Zvp1w+ADVHdW;&X~EFC0T=jG7ukld2SZhSH4&X_$?hUBvOTVb0HXKmM4rH;hdIZ$$NDH4s{GN_^wEnuQRyIT195>KUY|"
    "P2JTT*b-(-)Pa!jBjp4{5@;y{UQiku%FK%s=BSvy!5)sQd|K(eCVmy`>PU?dfF|74tXNZ{mY_Ym6~za}$5Q#!Y!st!P`~{pM3&!c"
    "urQ<83xr;f?5M+1*j;a>cWP1>$?j~`bdFH5y_Yac=;%{Okc``&nuhY+Cbdda!z;w%a)EPr*vcPDqihBOvyys{rR#f1k&F?T4KP-?"
    "ThD-Vxm@k&4~;R#$UVnF04J3lJA#=7K|nlzsSiT9Xf#^MrJ`+iq7!0QtsJ=aaIk_|`Ld5r1W}2$?yhQLg>%*&{e719CW6&pt^(;0"
    "t&j2$>pxI;5^E@c(4t@>Nj<4y7$}qVmmx;2620(FbI>N@#zF<~SyYoN*wND#XV#F72B|BQizoW_nvGLu-9I{)5uk8JQ6w<#B685-"
    "JhDY2nVACA3UKhTz&hF{5Tq~9)$ACS_kt!Qku2Y|%o+!efENbJfyIc=@J?<v;reB&z&bciHD?M44pe+Q-L_pen{+a1$_}Ik&x%33"
    "Pop*R4HJ*)A_A^ZQ5$I&q=LLt+F_IyZ&(o<Y2l_)58zn}9E5m9{RwNztKkbQREU;7wbZWWh-4<4qlyr9JGp1`Uw^m%NRXqD&xc~R"
    "9PiIVxh3{PHKqS^^@}m(T<`3Q!`Q?Gv9C-@Fc-6_Vc5r66nZX3&-UlyA90D10nVU&{E6gKY&nxGV~c(vZc_aKyic8-B~jsHgX}Hb"
    "o8Ogve`epF^5q$ol>k{5>8)aJNxL&(rq)KKQ^o!+yoLf*T~Ab(=}JV!p;~gahOvnvC_BmU{?86-8p>xB3WI2e-2iVL=jHHpK1+S)"
    "A?!u`F8dj6GTSi#Tlr<GNXL1m)i6E%CQl<wwSXpexh(I42tQ^6%45O$Q58KsS*2IChD-NsA8%L?3k&Sx{&Iq#^Jz;f(LOXId`+k^"
    "+|-W_IInP6(IW=K{98-f=E1zBFlV_TtFw2(7vb;Pa9=PwpQ%*|(Fyf;;j;?D<Pl!U19);6GhqfU*^c8_-Mb#Ex`+Jg1G~RoWq!{2"
    "2nV}S#S8@jT@#jSy3%WFLsU3*O{lB!^M{lXaqz&54|YA+mW|3@{~4R^5W$1)k_BLMjgBbR5Z$7GF^!}JCol(BirY@~Wk*db)19OV"
    "+r}hhCe2VI)^Jt4(VaPp^xS+pknsKR-*6_czG!00PiPL2@Ib;ToBv4mCiU*;#nxYi+Pj)u?CM1<U2kaKgy6%I#EA~<{9+!Ic!|z_"
    "Dr`$FpDCISun^*^t0@n$yY(TFM>Xznfmh_TCZyf6AG9^eco3EktU%H0iX{p7UZi<J?)CB?wxiTdH08Mxq+kwx;qc^We)o|~*j?<m"
    "2gDYRb)~%9cDCf4DVj%>P4oXon}b%X17Nk&KbtVm37xp3D>dq}D5RqJp6pcO#e?%s5fC1`(M*wsgA%dFI#HB6M0H;yt?AD%t0`S3"
    "-7j<|$@a&+wT`9^kp@c{)pI`cvC%XK73)A_R_HI&qY90;#SP(WEO0pg^|u*`^beHrgVW^Ta2VLuthH5V2A&H`P1Aaym`m&@&QF-C"
    "I;tA<r1!BUWpQdW+8`gj?B@8|q+hVz4~LOOC?y?^;j{V>r}uPDEXrq+VnZp#bI2<6nehX&<KXEvB^?D{vx`-8m^H_bpGXhKk-YMa"
    "-}f%@!RrRJySscyy5XD=Niqp4!hHU;bnlRzWuW}IQZsjp{kbFy@Jva0p(d&%Y>zD`qHBj{+FjDL8~OPc*Jzd1g2LnZyzF53=cF0?"
    "L3y*Bdriaz+J20#=jlmOojc?-N0l>*Bp}?U1+M<YMC6Y(en|gG=s~D9u8~L=>4s93K#?P-zwiajJKC&q7*Tghy7mBhKUD|k*RKkk"
    "l^Ttw6?tkpI6kF8Y+~A_OaP+KpV&R*LM`MjPYft7IUXaMdLUhkG>nop1Np?!zPWFr8+TGvdA3mC0QN|rA~>9(hMFlgWSCY8bpx7O"
    "QHG9pj6HMup#zw4Ve@`dGarHvW>gkZs3T`Uo%H04hJ4yS_3;-?d7NNvd;vjDY@JpZlA4VV@?Lm+R<bfD*FW48K>5JGTRPWk9`B=-"
    "l{1rS^|aX&%@IpZ_2jQlj^!brJecAs5kmOh#So6kRv9Y~M|-MvSU}(^Q4W-u73QBh??anMCtqh82IRg9`|SnnpQ~`KYkhy7GU5AU"
    "oglM9$K4aN1$)=ih(>>IF42B`_HUQ}CuTS{5m7c1K{HP#Y*c)tNH+molZ&Wz^drOl9L!ccBLVj$Ob0=oLzH9#HzzEgdP7?Zs2b~*"
    "k$HgYkCv&Y&rFUTF!j8ND9SFPn1fxfL$9l!jMR7<71qoeXK~GMlJem7^Q=)v<|uK6<7D6Ss4iyjA#9U@VbPG8Kbg+H&C+4eat)u_"
    "p^SK&sVWun%MtV!w0uD+q{*g%#lw%jwt@IBymYE9;n|s?1w7oMT?Tv$S2-pw0N;iEc!V4h6@`7Tc02Yu*b)>*L%>VwatproJBj2W"
    ">&3;(qK*Tu=wm2X6BXER^Aq<#5ddSEse6QCstxzzRVEq4p}Sarr2sWjTp_xpOK%I7KuLP~$1THv%T8eWci`Crt*E|*a)#qgehDoR"
    "Wi(Kup%C&Ha1?0mbA*Vp&E;y*5!g*-lk>c!aDFI5ML^A-FInf=?@xXZa*^{LX)LJBB{=gaSy$nnQA<)Va))lk)+fH}Ofe`NJp!a)"
    "f`vxMd85n*-ETWR+b5Ljv7?-h<4Nz891f@iF`}ei?+Iz)VhT)nTvx<&rnG&w_l&&YpJDZd$VWF)^2!0xG(%SI(o;<w8njU)dV-D~"
    "y67R3f0aB~X$^(>9+BdwYY!-KR8G9Rh4V-Rn@J+Fi|Zd?KTil5N4mOEpr+S61O5kSMeH7p%t=pEJUu!I;L)j(Nv(+pX~NHGOMY{`"
    "H{UXL%g}2Nw@9;<Nq$lc#2d~AX8`Y-HXZ9AOCAqRGYJMZ)bH^PlLcn(v^}@R)2c|(0*SZMYkgYmUXx}3Itd-pRnGR6X%4adbdv3F"
    "&Zalw<3!RE?!J#+wITO0XWe0wjn$2c8C0E34BL?c`zQaPUNjMhvNy?<As|H3Ws4HKwgs0s7B0Hj6gDCINxKUBgmWVTF+sD2R0p^c"
    "S0E0l-#KnV$BxA3&cH>ov~qyQP-u{jt9|s`@zAVYAU7g4%n)PW&>ZjB%*futswcX|gY+Z=CG`qnv<1#0jc&zweau>-Sc~i|BX?x;"
    "NJz^<Es-a5>MWv*=tw2hTwXg6wN0uewn9kO{Sv$tm}GS!$rfT*!040mw3OQey%r)=S6%?@&PE`9&f%-PV!O;cA^B}Myiv>lm0~P!"
    ";ZqaRs*zic%s7|>HWEn4cnjKf@Y7S<M1obqHl0UFb@Bt*cE>`N-g`b=s0crrUIxOZl!Db*e2&TC5wB2N%o|~Iro-N!l`H`y)%hd4"
    "3c1!(W4stej7k1aHXTlW0A-~N@y1V9?h5&Du|V-pR`c}Z)tejiT`XXl&;Y8|v(e;b=$JkY$!62((HS7HBnVpCN-up_Y%^g{j9&nb"
    "QJRfMbn{(l3Q1-XY24I^r#aW@*T3G9&V>0=su4MgCKu8s`hkV|n0C*M4p4ZYz84SBOS06FQDP;0U7Rbh=I>LNSxq)bg=!XO52QAY"
    "csAajt+AeL8%Q@!GtlQ>C#n|I44YUwfnMVuc)qWjpod#B(t-$?n(|Uts0ce2P?;qYzbfg8a7NBAA!%yND+mjxUZ9-R#IF@Ol6f~c"
    "SeC~w&CZhki{TgB3MP}OPDD3gnkANBxDzWI(Irh`>1B&}Sxo90C3!PlRw1@pfvdn_&)xv;8XVG0@K&+n5z-hAb}FJujt}0V4JjEc"
    "XT$X`D&c$_G8&P~X>kmu6od*w&hJnT09t9_LXflH)bZ-E94KBrlY=7n$V>q7mnfK7#^I_cuRQoUv^IX=(TH!D2%*^JMM3kL7NFr2"
    "oFWjID9y=hOwwSSzDP~b)twDMQD<Hx=&3?G<^J3nBF(&*CUnYjVr64=B!dZP6~3`=oiQ|^*nF$G+KL!&h=H?a4edH}(ov~Jy;vrd"
    "A~1!lL%^8SdkrN+$h-;akq+r9XIxU$YJ&BWXJh!7sD*)DG}6`x%F@DcA_;+^B$mGHW1IwmM_Kr(n=H?mnnkluKBRROtCEU;iR(3i"
    "4`PZX(eZdFBQpOOkvu6<7GfTb85pf?P@>3Qw<yPDJ6lm6lYF2P!^_*Mn|ik+B{J6VkwTr<evFJm`WxS&GSHg?pTz1(6FNyAu)}i6"
    "?^Ntz{93AIl}}AaAPC*kG)tj*vGP#!Fl60G?e_-UJ2@lZ@}mVFk(!fH0o1A+tRg~0aS}tGBM+mYBD}Yx;qWbK2q!2y_!!bE6W|;D"
    "mI53j4&^Vx8jC)cA>0C=`xmj?nKs-U6#v%Cg_k-$=c%JU8XfQc;@%eCh*$mn;glc+<N7CFR!J#1sKr~H{>>eJZw|kOOyKL=4_GcR"
    "U%<2ngNiQ!b~@8dq<=^Mr2LCem(D-(q<H;rPjDxwb+<e?K{&_P)R%(n(;^HpV8ryT15he^W8TGE4Ae5}2W!!nHl?OBA+M6KG9I)9"
    ")_~tJXbkis4U7Hh$|c9ny;OO>FzH!Mn=ac;DI2OadMT-L+K%8S>p{f}OHEh<W<^M>fx^JE7}0zGaMUzx@wiiMcak)Y*<{g68T)8z"
    "aA+;OF;Bh~5XL*aAlAH$Jb7PY)|x#nKqRb@KUFGo<Vk{^gk=(Ti1Nzw5LQnn`TML~Bux1`FCr?HF3F}9-t4bT?36-1jmxt*E=Q`-"
    "$T?!VK$bDx9OLnSMtz@pp&lac^|gmJNVz|O<OYxox)DxalwUUj1?0EU_`hveMUeQ}gdUj>fE@tL*bC0dLTZB_=#Pi;7%DS=3hrPr"
    "?c7tx0IM!kH^lZlfeF9+@s+bONoLf=qCgRz?eBCm{lgZ_zqrGHY7YOxMenF%n477a$-m?E2q3>xe|x`_5S;lhnO##cfgb%zmx*8h"
    "Ud6MF5=dr_`)U>uBLb7Ekx=RottxoS^6U<oy{4EWR*Sk;i@qdkYyP3I{8%80?7T5tgbXMn^;ju&`x0*$$7y(U(oJKk+VytIrrY=("
    "VS$wID}1+qy^V5ssUV23(c)5hP$;q(iVyORW`FQTrL<QLU2%!R{{WJqND$U?xRt+!Yl^#<JLK?c@qsjvX4fJY1WI@FY)K=|jx$S_"
    ";xj9E-&g*fLX+$~%zKmvTvyo*3|9r1&No}mS2H#47W_SD-Sd9MTlVcTk-e`AV+RBW3?iG4GEm51`lK*cMnY=5xoJO!J?%(w+ifUb"
    "EaAbbi%HMCSCRaFbm@$O?Vv5wKV@u^>Khxf2u-bnUv@k}iIuX|8%`{DcsdaAdB2-k$1E3cw0Z51Um4Q&tFw4xs&Hb;rm~unW#BH("
    "c5@|IlF&hws!7bNtz5}He6mAgF?l$fQx_j9Vzbo;Ru&`9biit3GF->N2l{x3?eG7Kuy<Q>9NDtOzyQEYL}t|)n=b?bCy68ouyA1n"
    ";y3i9Hyuf)?jxxm+D0}Hqkc>Ehv-k_Ypv}LFfv<XcC1cSW&|$|_wD<#F7D}+lFSs+$3&~SdIsTQ#oDZ{5P4-0%e@;U4UKQ}UXX=Q"
    "pu}bPkC0b&)oSCoLLiYPpJNNLG;#zW)=t3ONpwwUu#EEaLDv2AAC-Rz^AayPwm;KO!T-y(pQDz2LP5<+rkp9bjAoxy7Esq{t;6Zs"
    "uUERyh-qS~?nJX}rl%w%?p7=1LkOtHsQB>+nNfJ&HkkVPPe1<`Z2p0szBKdv{oQBx9)zb~1<$>g4A=D7@!P!WLG28MA<_wUT!vrr"
    "9-j?;8)HKBp9cFozn?=|#2chtd6Wwqh56*DZ@)XcV>i9~jf@UwfJ}9ecqF`A<th_P?M2@Be?XUa^VXyP;~xnC%a@I{vcS5gk1x{O"
    "E%F3p>9P>pjk4yGrSE~+3}XB&Ghf~dhF7wUW(otGi-53C4WjDlsBP_#gx(Q49OKeI-V47jBU-d1Y6{f6adnt&+XT~kI|Z4V6K0d<"
    "Nao=0RBe{Nax}xyOJ~!uZlU76H^rMeNapw&x(_phS2><FrVLEj!oUw1k9e?%hj-7-kO>rFz40m9O}QlGOE%8bza30q>JVEO$(Pne"
    "uVCRnUKQ&KwGJ5>yEbUm@FW~mwbh;2j!p806ZED~a==x<NOe#rfVC$N6?iZl0$_LCa5MN?9p?aT#CDx8>NEMzGX@+7rAt~V3Y186"
    "xM4YT3EvgVj%R(Stsj^K$83zkHF2BGycZ!yO>sGnSaTf3Eq#Lv_N>|Z0N)5zCG=cCh}N<4kxa1>b?B>n?Y>E+kVczDsRYs|A$H(Z"
    "ZRuj6@g91Ax^sCC=spF;s9CBhZ3mMC3SW~wQNQeHeGZA`nDE#&i!;Kd*<)}912($Sa>E}`NWpS9L4kIVsI}JJYN1}qsL<B9cNL=c"
    "YwC(f*;TALH<5tY-;#w$@avWwN^Z%g1Y;9^60y7~&Ni9)K0H}&+40Kja(ueg_Y-yOUHpm=2SHD>u@7Sk-Ixw*4#lWRF2iOK8jW!4"
    "{ir2D&c!Q%GP4!O{D*#68&sj(*OvQ62~z*Tim+^W*iXsFMDod@mLb#*J*k10%3jH;+Go7dRcHPD2RT2R^ehtur#Y?g$i>Rliozj="
    ")j}7A&1~pG9;BYmLq75;fYS1i6F0jVH)rP4A_3{Z4yLv+;;L!*_fga{`9=dOVa|6x3wCGhH+jT;@ni>KB>4kh_-`X`BhgF<XJ>-~"
    "D!<A^_87q&T#G%vzq{^^X9h86^tDj~zmcrz>_Kl-_~2Qy{vbW#=Rezgn)f-E3Zf%a7-V&fK}%C}IHt{hq?<ijdp~%rr{0Lh%h$-d"
    "dadd=GU)qfsoCin<`p20{|cNz8rH(W%qoe)qrer(76xWH`-!AGO!30}T-E7%Sg-|LM_6@}kZOoS<&a4Z_iU}nT8eE_2fc4_H|uk!"
    "fn<3Bq<qknR?xYL*ari)7r+u~EQ1`^ur(zlwnAxvu~N8C2ktK)e1Is3QML-+fkT*R0Dsh*c}EyUY$+@U3W2%xX40{R8Mo9}#Y@W{"
    "B8V?~caVP`+{E(l8?sD%k*MXls`^pdEhJ4-FgW5^m@9ADfm{xa>AOzTC`V7u7tx%jbRY1TedtMrhLpP7=r0mE>sQ5}F*qYpae-Dg"
    "u;5_(x7JhWG|+(QWP65w2zDZy5*ZK-A!flQWL<FJKM|YxG?MR*Ca3ptb6AU+98653|4m5UPN6BlkAe*5hq6(#RM;CTKE`Gac{HYG"
    "C5wB4os~aFmR?9y^8O)r$Z*G5@`3&FCzs$ABNqS0xLo{se`C1okRrbNXU9<K6T9#baZ^8K%|t_8x{EIqOdh(D%$Sd?91x<)*4GLi"
    "3+o^&ujVtf+hjar<!=CJ#M^4=&NS5i8<<m!Op*D}8DzpmzGP|G1!@{YcqX<9_H=W%ECy)x-_2$RcDQzSx8GoLg04<$=m{IiamucM"
    "Q>d?`z6h~Mu0+pCh_G_PCc#Q<m2)Jo(Tjc$;K>^{{U0itE%&pshBC27nU(HjsT;u)D)VrY(M|*;SclC3y^77-y%CH7dAVdEcb|0m"
    ";d~_!w6=X~;F21$u~Oh6i)w=B89%IllCSJm$4*c3AKe>&`qSdS2Ro_{HI~^3qiAlG1Ps?<w5IQuV}f0YF^hUf?1bX>^l5~CoB2WL"
    "F(EC$JO6>Dj60dz`1?rb#qcs~9;A;j1B!^6F#3inQ#3;F6H<N!=);Z=)mFLMTSGWTdc&tPc~koGT&Ujw-BNp>S;O|GuFdNB-^Y0G"
    "1Q}v=FhiBAcW9n^m7o*?`eB{k{X`_GMM1w(t0DWra#9^B{Hm`{SVkdwpwteVKeSXN(Ah(I0KC_Vz;<6G-tLfC`t5l^R~VMFbl?4k"
    "r{ucLcfa@k#QE=S8)35wxPTL(?SZL@eQLLS))4aOCl)R`6<dBstG?9t=`?z{nZvbYz+=m4-!4z>IlcYhT7&|f)%Wv!VqJ^V@d)Ed"
    "=4&|3%+{{82*FEONVMS~jq<c_<R>`EA8k8rB7HDfGF|a`*X1$0e~1!TTD__N#5cC;dh0Z<OXb=KGDB1+c`|xdt_ZnZwA%(v)t&7>"
    "w9y7WAx7!O8uEugen;q0Pmc?#Y@R{wVCpXw^8L_dT(wMQ{lZvV+iP1B{kdzaT5yK%CS4D9=@uJ|<<;2P*^usDOK+y$XyFnH#B&2r"
    "N?|bEF8oaFHzY6xsj=60poXj`S)pzr$fIEWa=X)dZF|IYM3IiJR;#vlViT~p*%Ws=Srwb})H-ylkzyzWGvnCoi&alj9cM01*z>@u"
    "*=???{0)}{Z&F~dESIIPXKiVP8go@Y-B^nB$2e5Uow<mDlt)AXZc2VugVS1p%t9k?zd~SKM8av~S(b~lrFN34)6I7PioR)(Cl}-0"
    "WJa@Rbzc@pUF^9H%1*|x^>vT%68S?3$u4wml2uWu_ZUJ7yjP-EuZG7Ol-rP;DqkP!9-_}JjyJD`uoH|Frs&-D0%d?2w4_||jnM)r"
    "*I5u3CV#|I4hOSb9>A5!ZQfvLnd}257H8!l*b%WNMhD8KW>_|h^{4P;5NcAmrEbk-7U?l$D;+_=LJbpr2b~RRzFbI?OsU2o)W5+-"
    "opgWcs|b|uRlf8xd6he>NM%Vt%}FU+s%S2>fzF0xr7ZCz?M94A=0Ku_vG(qrAdx$f1sVI$*&Lv8?U@=kTlIWMkPo<ik)=iw-p)mj"
    "_HtGW8>UGV-k;nXVDZeRUhFyG5kB})%Bi`Jy76y(+Z%OPhxg*fwKH8j%CHnswUgqaJ>^;D&<#pZCt!0<iJ|e6V@AV#_$>uc*Kfr_"
    "Y;v`pgqR2Yj*bt3j+GKc(H0f_*q(DNh8@M6Ko082xG4IrGiy(nhyhZ1LliJ<zn~~C0M=0^(R(z>%Hmkiw2`_Bjft}X^A+2MfR<1s"
    "-nwt3t7h%Re^b9iFs&oXzV*?&rM#w@XiDzCT<96r7NnmP2TXQzqaKD>NySx8yJiNfC?+k3!DORYOiQH;1oBorIRxvYYsN?=V^@%?"
    "E8D`R7>zz(n@5NFFjJ&Jy{}fNJXPv+$1pQ@tYBCA-Gub23K7>w7iY#4D&R+L9EyIDdydtlL0n<rpye2|5D{G+TFtPZqexO!kEWjm"
    "mZ|=*abPRl3)HJw4`=T%abBg***oMA7cK+*04KUEpyk_#y9t^QwdtteAWn(rK0?`oIy!zY;BVlj35gM^lsOS^u%Si0u^4dUKKX!g"
    "pMMifJAx#ddFIp{^5}5lLjZpK12`y&L<kNsffZvEo{2m-?7KGc+l@9*4?6tKbS0FUHTH5(845%0=27|?3d^~{Lb*G5;mEy+p^1Mk"
    "GC7hq^OZJbdH)`-qD~q!Z*(g?UD|XW3xY5V$p4Uj6zs4FtAGZp<T!m`tMMC@SH%}9-Q9el<p~X30Z_;^OZ0afN&2)72d|kc+ufnF"
    "ll5i=ZQX1}T&&q-(Yp@vFh$Ak1jRJ)VM{r^1!IA;iGC;fco7&B-<4^jKYEyQ;oTtdbWP-88dQD*M`sR-3usz6YJF!4TEsnd6ur@t"
    "B|933{TsOk+pEkxLc@rTrw9}bE~X_{^psVhV>(Hg)Ql{<BW?oGGf2MJYER*Da}%I3VzPafX!t9>5e6E-H&$Qft!jQf&SIx9Y=#2v"
    "=;E12Q}aU*P9Q85>Mid^VFtu)N5Tr><e<^!(_l;@*g7y*0t@<TisRf+7fIn~H%BrG7^TvDrT;EG-Fpc7O~9(b$2d1e4QfW=<1_Zm"
    ")CTJXe~;D;W}XXCRXug+v2d~aS(;i_D{UWjkJbZ)9-AQMpgAckV4nUFRJn%NS||N$8a?q=le*YGfH73iBD)TQ=Y3c9=&c?M%tCzB"
    "L0A(@3YauRX_~2VfrJ83qO{4_+W=O>)Kn`~<!*SESkBwP%K5cI-dj#;-A|f;vM0AHn$P|Sg2;;CUegKe$zFK{5m0lokp;}X0}?^W"
    "BOqf)0{`&k;m8VSnZx;@ccf4<QU3;(K+-~~yKV0l?6_+y>_A|%sOj7tyMSd|RpYFy_ZTO90c;1fwuC3a)U*UMzmH2V)Hni`zcQKJ"
    "35mcRG)Hl3`QFrhIC*`*z?lo0)Pv|U66~S}dfrKy8eA%hY+d9t3QJA9Z$9a(sZid`-6S*#l5*Po$hU;gxigR1J(N8Bw!{MSDuUB@"
    "YfaHYm2KDH*&1aVbfwnBg}I)(I8hqO9h?ReTJFN6xB$@m`LDnct2UwxKQ#yu(d$aF)dc$}M#CnjWM?$jA?1qrb?0Lb4ABr!sWELL"
    "Y1A|KHzjyCW@(P|I+9)pMU&Ai>ozH&wCTC0uziO{(1o+`PC~f^RTy!vx4f65dOA_CUSoc1u9Z<c10^u!Goo^aDVd0sk0Dak)702-"
    "z+KBG<^2NP1e4v6n(b%;)_x5q<%#zWt9BR*wv}(_-hrksjkj4?v=umCf-N|UY)XZ_S5ljveJ@IPK&}BxR0GNY-4_JwpknP~VMx6("
    "!|0L)bxr<`Ot4WN?1H4m+7JlnW?k<1c3c4(IX}&FbbI)H157mPE+UjKeDeI8pa19PW#j`sQXUL;5N9OMU|03>eW9K5gq<jFh0fCC"
    "OHYy>#QG}3MzlOLQV}f_@u3xF8sD&BycZwFzyq&%A3V;<k}>El^adt9{Z_nMF>M?1YxAL@DhLIZSSn^Fk9CVlPNd-O9EHl@-Ghiu"
    "GRi9#Qq)>0&-fRptOYShbiwr$_5;mb#Mj`6x{Zn`Q-9(TRxDektN?La*~VX1s;x~SwJ&OjsKU^qQ4}?i7bWC0@K`Y?MUb4#pTlPs"
    "Mq<IH!vVh?DUX~Dm7w8?DOG?9ccJEr#&Q+jvZstI#y$X+tKqeyhpoGzy!I#Q(5`y1yXarL^24OpqkzlSG}}a|gTV2O&NFnZHx!6V"
    "4rcr1g6y&`1Kiq0`KzqszCTYa+Wy2`Y6SW3yE9EmXs`KI;H&(>Sjs=%l}%CKG{rBk?4RwYM$^>qP#5j#jyIPLPre`xcMN|4k@+ZY"
    "nD+V?+nxLeLX+nYjLz#ZL8JK_SLQ7UZ+E@1ZT<Ixvlh6lhY{8`XAOp@nxN0Wv6qWL{>A}NF-(Ff?OLe2kC2+)b*Gcjb>Ha4+WWU8"
    "fP}rcJ>AZL%<4PVY?yxDJ3!p`QwwY4-aP^%_&*iQqW-gBaP`@`<gl|Cd-$R3C(a~B{+UmLT0H2!_x}t-w!O%{dw-Y*)BA)qdQIZA"
    "PaS#vd=F?u>azfIDepECdwS}dBSG*9XhjI|2|ZV4jeB{;?ZHTW3&`R<_n0JCw)_)`2u0fxJ1&&@-L_J8TP#<SkoAdoL|VIL$(eN#"
    "k$EAc#P&8W$s>)EFYW;=&{?vJ&gQ|3*Kkx%>0}LFOT5Qa_j{A@6tM`tG7thXlS%2t6q9A)iW#n@Z7n=ScW#bDRs|FDHzF@@hR*>6"
    "T-GW$w$Rk6ndudr<n$yq*}NdrC9$e}_UE6y(}({d3fJ(W3E`C44{I_|xRKvZTs0}-&kV+Od+De#I}Q@<3FcJkr-Ph`xvTSVQDnI;"
    "3>yLHnie$gG5j84*F~5~>RA?zVOnCzzc(}8fr*;W`bkxjeA~8ZL~)|t4oTafE1&DWiO-+H)4N&WRZ1O;L!fzZ2dNT!P%D6+QWkdt"
    "0|$TaXdCX7Xh9($d3pC2<Z*&)PN03GEGwxBA{YQ}j7Em%b+0|t@vp2!K;?`rjIJ+ophWGBFU^LgFO{Ut@#MlGb<@<8OITj=9pI@^"
    "sbvGMG7b+-eL~rM=CvYC5UG7##XcFtXdc4d++S(=Y&im4t<;v11QcPfOvunGy6|(>cfUhWIlp`$4ZKNGn(`pjj~;y7MuQVwgw2aj"
    "6=h_ZT7{i<BkLy!&3wYNo~mr>1GvCC+m6-&O>Z4C7r3^BY(*RJ=f6Ug=fB>AmcZs7G<lfH1{v$)qRI0@dEb>jPT~uE=;A;#EP*u6"
    "U|KvB!ztNRawdo)mF9GkAQRt*+1?B7Fc)E*zk<Tzu-Wt!>jC@jes83+zo=<2^z;R~GrpuA)h7YYDpl*_nmk{jJ}&(zm|7;(O5_0x"
    "?wL=elp+MS3KShoI18qMRfWEw6s0%YVNuN@H2M^bKowONsT-;J(CpqQXjBnA;7`ETNwx->irSsjJzLzFDB%G2rw4vr8dY#iqAUch"
    "KWVPcdYSHbVCP>0$q`xIL#<2-qa~~znjlbei~4FE4#a&W+Xgj7DYmtnl_IPpBrepm3eJ%^d!AC=%*o-m2F?Z21PnNAmbBq=8lrvx"
    "eJ(@GPD3)EOQ09A9p)Au4N{y2n-x78JlRs&WVNXBsfrwt>7GPif!Z<+6p*IgXi<(28w{`TQRD!2R}WVW-}_?GAYnk@)VSS<_`g6V"
    "EbUb%Uy`+jnF%+Muw9$_7aJ42I2k6b7feyNbS&I?lK<Bjuk5w5j0EZQWKfol<gpFmXIl<M`k)3$wXb)qwj!t0(xAb($KXNTvZ+^V"
    "clp?`r*`p%1mBmEPgtZ&@y?(TUkMs2YJvK<`ZUcv)(|#ujbAl^7|%?tzxJ0HQqV@`i(QgAT$@5$VAxaj&F_-otK{6h4&YKMOtNo1"
    "GyV@>PiIgxH5vGwz94(rXY`3A5*&~j<d+BKkz|DsAGygn@xyfvaq*+n4zt-jo1}wGAjyiPBB@eej~dTv3)hdCx3v2BNcdU&#Xe;x"
    "PPDYWeTKAbskd1$!k}K?L<l941fDihlL!~QVN7Kb%2<VKA_{*H<wPTz<{pd2v0~Sg9-Ys(g6<`BZ{9he4D$$yd{L=ddhdngIat&B"
    "oR>9}d5sKaf|~?^31Vxy-lPr94a-qR1#SsBg=JfUlW=izLuLfE0<cMCEb3kIv3DaS=uBiYn}(7NM1KQY`sUiIlTcb>-Kvhp^pJ_7"
    "f1P>l&SbQhLogOkDmU}W>pVaCkmlNzFqu3Fr7mHLx@`Wh9o^L2K$||1{Vtr*f~^}e1gapzQ~mSg_xy-652nrDgz?o`h6r-#cbK1&"
    "lhiroj7>I~RjI`CeI9^YYe=4y?J$Yxf-YilcFSQjGteQJS1?l6?Wxm|MKe)Ft3gP7Ow_k*ocYP4gFKC4)=WjK(}|gxWOr;|Tq#1="
    "nBUEfkG@E@<|HX`%<g_i-Vc3Z6m1XFbrX9v@SN5y(gTM6pTGMX!@T`QJeCS}!^(DSl|AMZ6F$eF!m~JA4`~Q@gI}6oatN-&&UBz@"
    "Wg+t$CmFBk{$u*Kn}{K|)enZOs_?3)eFnE)4pFHlxp)fEF>B?WDQC}k_w=&M9Kuaj_MQLZ7^f^sYQO@kMbh1yBD^q;OqYn1KnDiQ"
    "(dc4~i~59t#1{TeBE|m~{Ha~9tQM(X+`ZGIx*%<q93eI8U;+@ubj@+Y2Z`ZngubV|`R;Swoex^OgoOk-rq0Ibv_GU=uEJW#R3QT)"
    "cNVJKUcWwcTM0^^%c!_ecCEbf;?{;C!(!`%ppKFnlH8O*K=x=xfK^SvrvK0daUhvA=;^@$7exo6nKH<g#HUHEooWAfu@oPVh1%?c"
    "2|v=}j~)87p^<o|)8q?-n(8#!v3AzO&+akr(Pv>Urx8l)Lxy%e^&1?cRQ5y4qcGdcI^H-<u?){J+{DGnxm0C~0f{!FdRbu&4nJw1"
    "OgNd6w!aZaMkc2I{qSr|Aj1}+N$5kejWu!#!YGR&eod-XFuyI>@R&`21X2{OY->;tLwah5HjuOiyGrD=&F-B73KB4M;*IEd_=_G="
    "_1)BtQpH7IY#^yXitJVIc%H~9dJSqpPwf`JWV3D$i1Nw<6>`2Pw{fpR!(vsI?1#{@a3m&Q7ijEZSnel4#8~B^$BtoL4Lj14|Ew%>"
    "5=|Gk$i)12x(4m5oTei*8<6s1ErWncElgxZYJ%`Q&~wVpbJ0*0b*to+qZ%y3Y>F|^X_hnyrdW`eo`MGLN@@G9G((E<^0Sk?zaF@c"
    "C**QffbASz*bDgy@SCs<(a&QmtB0vC7oO-=tvgGW+3}7lzw%%;RTHF*wrg|c(H9ja^5bYZ!evtm;cd%8Cm0UU|B6?{Cqmz-hPt$1"
    "0hc++qlhK$z!^blnzU)bZbMqSpgKw*3~?F=y+C*)_?%qN^q|I2^CMDk$Zv-N*>*N;p=2kkLJ!PYE^e~Su_s`Vv~0R-`ow@k-vX2-"
    "ywGN9d9pNsIR43G`{@o;UI!lLEd0M^+ma?<w>g98I(3hgTr_K@AaQt7FsI=oa@w2x<z)ODit=U8<SIU~nK(_bEfv9u8~KVT^z88t"
    "$qo!`dbXk2P(5i#C=F#uU$o+59ml3zXR@@V3yxCT=1bK=h2>4~u8UIEy6w`BB%PuE{F#I(OB?WdEe327kHt}oE@{{^38PqY^rEPD"
    "sCitp_wv<ji7@HIj_V%_xH}tUvq)k(_iO>RraQie&zoi%O4m{OM=44NW3jTFWM^$iWw?dWB=W$E-3&^<^Y;LEg{mw1tAMN=SSg?i"
    "ymwG5r?%KII=?|bJBj1u%4urz8}j>|x^t8+PlPP~4>CGT8-JhD$>Pkv{~zq#r=yQ=FL2fSXB1}X%|UotznNCB>-+h?t3-JD`EPEs"
    "8QAhV7D4)%ohLf@QIcOu)Pps?QuaEOM5kS19WZEE51;-nxYZZGx;2~T`d#K5NHZGqku#xcvpj2qkzTMc3(C<6`eT06G)D?256foR"
    "jEj8rOSxG}>b5iU&UC1$Q}&|BBhl=sxlESy2ba8+zJCzSP8-(fgGr`8$yHB$->T;jpZ2a;A{10KGlafqMhqBy_o$kjNDh%;3G-Tm"
    "N5Rn`h%=3mU1)8$gCRqNg!6$$t_F=%<A^)Dg`8ugnY3~c91N5jh{;1@MuxYJUFIGk)-P<060(*iDqO&*V7&5>!3gzP1U)g7WJfK0"
    ")KbP7qtJ}sz1SC^$<w&6A>OnJlMS0~QV3r&M;|;J6W~pMbl8{pja1Tp(8?w53HJs2vuxz~I9I53-M7U99t<?K?=X{KFByLYS=R^C"
    "v6s`y%0j!=YBOVpl(F9jeqBT1cl`Nx`inslmhM@2PfU8qsGtwW0Bc{lZ%C398@cPbb^KxsCZ0G@{)_GS)X~lpn$nmw(;E@OzMCy9"
    "D6<xFBPr0bp{pLcSKH8BtU0c43)%N55fz}A?i4pb|7CI#;k&dTW;5UkXsaiejVi0mZ#1agppWcesJq2KvR(}Hl*Lf0me(j7h{1>T"
    "TYyGAge>a+yGDS50&ccZv{1#2N<ES*7q{1J77#ZWAn~mzQYWKMf6ei7kvmMwi5MJp(Kg`zjt)&J*IQy{2z#3T9f?(D)6)<T9HwBD"
    "K!B?nBbQERPK}klGz_9fiBE3o+i{Wslgg%yny@uWdfZl;tWXXWf$xkh0JY)MiQOBbWYBFUI?;a!zd;}dM%a=3S9#FJBse+=%#P3m"
    "jLfY|v_qW$%g|m2%pGC2P<Jyei>q8QaAy)slb)sqP9X)GmX(d(YHN@Y{7+zL+NmYGz>7m#sK?XG6jZPuM3`QNpx8!b(Q)TeH{9Bb"
    "QJ7kUXEY3{jThuqe*ROTt_u^QPVeTo8clWw^8hTtbDkPtL#u)^>zw4u5_n@iJ_g2&4u>*p8_~*1PwqY0MhG_jwtxrGzYGSwmYnDq"
    "8u&nBBa1O;tbaY|Ez27<c>-|16UVo;xmes?d~%73nDjPPXP5(%sn8-7>gDi)gKubOXx3p24!+JPbe<Bz8m&7JVT?YRuS2WG7WoM4"
    "3TCpmV@)OFn3KITy-$a=tqbDuLtTDjGYG^ba$UXBZiuoml3F22$_)`L?(^ic3+*YLirfT_amiUH^btCJ_@I(-qZJI|JW4A2RD>S;"
    ">#6AFH{)X@P-Qe2rfB6q0&olsL_>^~1EFBnA$VeQ?LxUbGgqgf(p}2e<^f-Yae+u5G|XaWvZp`}M?<ysEZkrUyVPj)DHl1AGetlO"
    "Di=Ya&V@#GaB&+J2?}bcm{i~HbIo)*1iGmyQ}mI4&$)--R3cnc9cUNCtYtBT3l8xGhmu4Q9D_w<8g-?}A~3%I49UlB0_RF8iRA1J"
    "o6j?}nR)p+E<hl=Fxf~uf3YGPnDn20r%VIwWEX)~WuW;BwA90_O~wQkb~E|h(36oL>K)-S{p9!)44jcV(`;Nc1RVVQhokvQae<VH"
    "z+fE*zJ42Q9<<?HS<%VzOPOYz!A2((|1O*NUw%cIY`OemdIT12^}Ch|Za(Pj+3>G=CZaPFLNt#M{b4HsXbQGXQT8)$lH4$m#pZiM"
    ";y4h6oBfSK#x+F={fi!5Bm3w=cqKryk5faAIQuSreKQ#xU%lYyz*1tdM`=l0L6EplG^cUp)KlZ&!)94q^gmQTI$(C_TXsR(f+kNV"
    "e$Qrqq9~RuH+m|9GMnUq@%uxkp(H6r?ic}NvzFuyrf^n!p961cCv8<LVz^8d$R2oiHDdj7`xpT;%P;PukgS#%c${zfqy91b_2b<0"
    "UO1>@Y#sC^D>-cY<L3*%;zqMIz=>$;3_x9tx{xM}E%R1*?a{l&UoQo>K<k2Mr+}@19bC96d_r0oyrF0D=?^a%OlAY|a-%hQBOpEQ"
    "N;bPQRe-7JhW*6Ep(_5G;5$)so*gAxq3g_xm>60lcogg(FU)NG%fG{kNSFfGPxSwiokdS5HwDX(I&wGAcTy?a-SI>CucTYMr6YKu"
    "<|dwWBC-fj3I0cP8906XGNHvU?FdcpIFs2hYU=_Z7d7?E3&FA|&bbla<U7yMaHt7%g_gbs4h+xk><b2h@Y$j&IrO^w0Oadz;t@Gb"
    "y82@Qdh08}iH)F&WA}lFz#fj@Bb$wnA4QMb4Ud|bNS3OXL@IQCmHb;3*UdM-mVc;!+_#urLjxa*ZkO&|HQ_tUyq|wB9jeHes`fA4"
    "SJ-d<Pyc6%foy*MZ-YN5o1gzEflGU-@Znz?y3=B#z`XdMk4V#`u<E1m%Vz=f*XHMc@jC^vqaugqffxI~M(qxN$8G-ofAA^u=KuY_"
    "|Ebs{RkA7M6kHTHB>rd&G5KN1$wZ=7*(!G)2*I>xI8hcsY$aT9U(lw;O8YD9e}wb*;aZ!Mjt)GsN$%WP{y6@w!02&OW0Y?468ppD"
    "+SNKa0}C}X7i`r|n47S<<P1Y4s*KS`2~Zyt!g}O;Or$y{GR*2|xvcYp519Ci#uuYVjA5=)0B4?_C*qiVRp~frC6$^!f3Vk{Ne@hi"
    "g64VtARvu??>hOL&>*9$#JpxrAPb_-BnM!f@)vBtD#nO{enrOy=mOYxRE2pM<t+HL20pykg74Zz3OPA0qvPMEW+Q|0R)Q|a;(`)+"
    "<g4Q;_z(?b<2c{xUz*(u`7Lp@_;S$`H)u<0j^zz+{J9X3v?VY_BHWxzWar))`%8QglO%U&68M<JljFnVO+(0@yUd?zlp#~AF3$yK"
    "U<e@ie#LbPXlcLv<1n$Z@P8xrKX*VQz9@~f8%k9BI}4rpPTi=R60n^QAoF0UnExp=XfYi|8h<s$prwYC&k+45_B#TpM{lnma$n6n"
    "<Ot_q1fO#G49*(ASD9U)aoGXP?!RP#UX>4!XixZ<^K#`Xb9RfSiT`#t|6;wi04i%tX*IGY6p~z3Ig&uPi8*9~r*b0@AnRK)8?txS"
    "wf>^74Kx89jRRCE*AU-KP7=SweT&)W$o8;&{~QW(*cl<wtX-&Xs3j<?dIq?w1IH6dcq80_`MX5-&s@2@lmZ8}bMerK>o?2@sS~sw"
    "Da={Imn($*JEDJb!k$y<PmRLPQd|(Ze@(s{kTU@r|H*%WL00<nU#!9hL+>0wDH?Fqaxp1_e+iXHIjg0OB^5p3J|Z*ZqmANZo$3Pk"
    "(TrfRIC7n!q)`SB4NNF-Nn@|nLA)J3{u^z`0@u$9gxsg#Am$zAagi%^fg3r^Za6GZVFgpP)*5D@kb=F9IS!sZM=Mr@<n5|wAMCSC"
    "8_S3YA%j;-#wYq@*kZ!m7}3pS=ZTk)#;80EMJ%ihyqULQ#+rS04IPwJ4U{fe?)e(*)DR(a5$!M$<cj-473~}%w0ifAagp=3lhh&Q"
    "6^Dg9at>tHd}4PbVOfH^7BC6R@;MydqGtweIPz4HhTd^@ro|O44ilc_q@+YZsl9&qg-^lH-pRD)Lf@K#Fp*Lu@Wxz7uq7H(C6-_~"
    "CB4+oqg*TUv>%`nUJHpNGn;sDGhP66)-jsF5&SXT%n~j#%}1NUr%h)p&|Z}rV;jl80FOh`J}hG?as5Cao0GtL;SM;?!gLDF*hXJL"
    "6kkKA<3#qtUHVxg8X}Uz|G*&~YSm1Y^%H(M!St>`4TcY1pE<)p)2UXcnJ%cf7}TxjIk~iaEpEO>V2(cI8Cj&yp+tQ7%li6w@gseo"
    "FAQ<Gr9hO1c4g5@r7|Bbh*AU?%%<6i6~Nv@@7h_ngsG{{I(r^~dijN5cj0RIaCOmPeZU=0SOEa&xVA3RmO~1CU4>8A2BPqpxNmy|"
    "AktpoMCh{%*92(@XQwz>&ad2{E@-1~dx=75@_!M`RM@_b={>Q5+8%uYzO%n|IT}E<LsA2_HB##B)EG0CTDAyO7gpc?8hJQN=wg(o"
    "kOj-Z&2oNs8uaeu$0!W%javb%d!La2W7X=A2;mi?n?|8|(}YkMF3_ejI#zlwmY&vy`&r!byiJVfEYlCQtJpv+`2g~FUNa5Jyu3e|"
    "Pc{wnGk97W^E&DVGGb&GHAvMnCA4oljs6e2HZ)Bqj-z?;0`EH%VD{4&MGdP<BrPUe8BpJhgw1C)Yoc9fEG&s;&=+xOb)gZ3Bmr<9"
    "q(Ut+&^wORCDA?)yor+6$s+lnO^wfSl`W@8cgP8l*D;BE6iQpBW|Rs9GRC~Gm^~Fpf+zpWYzzS>p!vpjaKcHLt0MX`K?ngCKeiXN"
    "Vu=-(Ul&IsKzzxMj&7xOD?3G5@e$;PNavi%=HlMp%CL-?>0U<Hqe%Vi220AJO0plYX%W*fw<)f0Z$6iUmElE`Ki*S5AXkrCri|Ic"
    "X>X}exue0JS{67Va!e6KIQm3`IS(HBl>kn7?M@6Wk+DBU#=dT`48)yUS@XGg6yeg`p&LGiGJiIpL)sL|3~FV>#Lx!xy+}*`Ltdz`"
    "NijV1%G1bfX$cq#J~Z_D!}5+Bx+nXbp`SytR|oo@k%F-`_mrX{7W{;Z2fga9l_rg~UYYhOZk3kJ3^Z5I2dYp;hqq!iE3_mtL3V+W"
    "#{^%uu{$@Dc)YH?cA(pCNLRrMNj|4~^6_Mz0U#r1O(M)=x&=c^6N;hnW{Yp0#HYZmK7?#BohmXwuw97)*esZR@wHOg^KxIoEYz1F"
    "1>L`qIb$yx11QjcWK)SZI%Cd>BQYp+P&Fj7gc#z3pC?iOR{P}|dEU{7!>xPoWpR#r4SP4?Coe$9xoa}Y7Um}(cx_P6)CxKOSHFxz"
    "(HGksS>2b{fwLk$&|lk<8dh3caz!iQy}BAwf8gymC0}w1WASL{Jh9X*mr?kOChi)7pKUC!*EcKY8?XD}`CZ;On~HBSFCR7i_0ui@"
    "LmRB8<1ejLXDl1kHVwLY2Wts}Nd_w^H)zNW!{=X=L8*d*{1|1FFwBi4P+hxOo6=eumd}8V(iT)o*+KsprQ(A0rXz0nJD+AC63`9J"
    "Zv=Bl#x$Gzg>JODi7TNw)isG?CPw-=-&CC;Q^o*6K?enD+_E2g`nbTn;^RGB8%Rs%Mj7l?SNRZBqK<3lTx&5vnh|{5)xAGZ3rfzc"
    "fo<+z`Q5^BvP_Q$vsJJ>AcJ1gHlQW9WH*A+zU#zfQ%r+wL_xT@4|@1eeaq0X<iE7qWIfP;x*rxVC&i{UQ5ihtOGp}BAP&M3yrPTe"
    "Q7bQOAdMIlb+>*EfS$T>I!u@}vn1f3c71ncv$wbh(6rF@xZv?MC(E2E0Hp?6X($Wev9o3z+(VbvnSIDA7y@D}mID;&A8w<`=b-vS"
    "f2CMq;-nbanNQvqf=o66$W0{xm_8sc;PZ&OW$GyHZFDBleq0vdVp`RYn!g@(KBC7A+pA-;hG$`}gL(i|PaorMyaLDsqQ(QFE1vfS"
    "oqSqrOG~I^l2kc;FLzqdA+HiNP_MY_g%gpZ-38JyCz2n|&qZ$L^9`$eqi1xl&^io8D*z4DnYjN#z#3SjIMQbd5~(-~CAnCRw<jP3"
    "iGmQZr#nyTLf#xl8~5NloI#}i%jdesHT)vzp5wgsM`#n709UXg{7}$(GZCy#oil9Y#sP1^T({>SI1=}VVC!Kb2m?tVI4}xbHR8|I"
    "tb{!&uk@?`CeiU|oBiffL)w*&f{rSyVBNyjCvPcgV}#beXrc|N+kC55)}#Kvk~gi&SeNE9@ob0;Xu*?j7lr{NcjVEDwptlQmac2S"
    "eLQo+rb6Ys`IP6>>_W1>mD}a`Bo}E)VJaQ~!IO@16cO0a>y1062BlM%e@^*E@PmE)Q%L7T^NG>KE)i-&l<mk6%78sq)-K5))+UPn"
    "ruHX*25YYR#$$mfWKO5EB)5u{Pt!_VIanKNOAO0O(z7Ov``$ym$;^SAno8|TWjzY#X45!QB(5bMFDpZXDlp84n0KJ5K}x<4$J`Km"
    "+Xed|FlS!X+3i--8fEj%nJ){EP-{QGtz|y9?ab*)(((PU$j2`_%5KfCc++&t#|D2bA8_6&jxzRBIm)q%CNL1_M??DCgZiPq{=Es~"
    "6l`L?a~(b)wLth}9#srDL?uOVd=jMGKl`Z!;|bHoC8Kh>1JnR)R1llAF$6BzVt7)ZB`8RJ%P_8wI)Of*Z1!-HMcodqW|j}atKfSy"
    "zwy2KjRj!n!shoc&M!Ojb_b*RNa~j4DGZLsnTS&nd}W$32#-c*fkMl2pa{-dKGfv+8nSpTC)RX`7>cQU!rVmOo|+)fhHi`ho!mji"
    "qR;M4*z8363AUh?s4P)Uj1yJ{#T;)5q(4I#C6Kr)kMVE}ZBj4?mpfql{TlP4P!2;O7t@(uS~Vx=n)$l2uoOiEsA}oG=3ue&ZeY^|"
    "Hi@-0ji+eY&1$A+^EEJe1+HfS9>wCWOb3;qkkeF%z$ZHvquz6NnSEj&(W)nh^yK7kz4B{{k&jI6Wa!JF^9+fan(<emp(OjPi6?6b"
    "SWDItuhs>@ZCVz;@hlnR8V2J7UI@hBZ%i8&V|*7BxlOP`n%uToc5+eE`v$oHHk^GtFb2MyzX(yMB!~&jv<jPi72QOk6^tv-KT?T}"
    "h=f5y*=DWX*)!ZNExTMD!Ok+N(gpApVETP+O7K2j5%DdfgF1MB@@EHaM7zeq!=ZKH@)%m3k<m3$T8!EwWWvNh<tmKpt0^c6Z&v={"
    "!5c5<FQ(i;Sf({~P7jB2_*fVBt6J~MIRFBLTJv{@lr}Y8Jt=(n<dO=}qoJ1=Tq}wBnMur^SKr1S?&3HYHp;k~R!n4}(zOIDWpCV;"
    "kQ`hgkJ-B~uY_ogmLcnJ6!TX2rj9~XQ|rGYJr=^9IXoQ&6MRT)d`mSB9?3yn40P8i)F*}6C-)a=+2i<j&Cv!I4Osd5@Skjfq(JM!"
    "H{<InJlU<a!F-9faj;u|*R9eA2OM!Lkrnu_b|Zizf5(7iAbh=$n>4YV=#rs*W}aMW!-*>&Uq7fIqp}++9e;dc{u(QV^_9Q+&Usy}"
    "GZK=x(z)uN;l)$~1kiWexx3#ZRo`L!){#ptaE>x#&5ZpAP$8i>3w#JWah&f7g%aPB#YmVwiXdwoIn^<k?rVTjO+I4Oxc-Bu6_W6J"
    "WEQaeF%ddU5hS3P!OAqH1v}}DC0`f?A_m0B*nRxv95{?B9utBkRIli;OLt6m*(O2R*+ZIu7`tkN9XD3U&4UD`Gc_r%2H0W0(#FKT"
    "o*gL|LD|Q?gGRIQTTyp*_!PxVBS><~vRWMHp2o|7ndD@-gxt_)`%bi6UaHbHAjlVqJ4~IYmh?Cv=mA(V{b{xo=O}tXE+GMf5pFpy"
    "yBp%u<2oA(I^aH&uWyURf|5D3^V%W`BE}F{8{b>O&$^luj+8ITi?g<43x86YVoMN`^KG9bNJ<iR*F1y13WXU7M}6dL9%TxJtxf&)"
    "Cnr!?Y0zRx$XhDqhv178)~WidgSe9J8M?;t6QGSqpCN>ASjRJ=3|DN!?2|>|4IYat3)5%Ozt$DM_gtchjam50Bq7sk$s<9dq6?{E"
    "`M8REKpTDzlutz;T`E*7|8RMwm+r}@8kWP9h3^ENP4+}iT!kV@^75|<SS43cJ;jAVB|1zJ3=|b%uo*@a6o>qO&=Jps$mvi_!SxoG"
    "45d>_OW%F*J92c7+rdfv5sn$y-heo^pIvYjWfJXzsL`Y#erFTEPRRYHYrFquexWE-E3HbR*wq`$x;b1XkX9^B4Nn{}31#A5!MM0m"
    ">n2?1kpQ2e36l+0WYQe%13No?6w?PMv1NGyN+BSP!R0W-!x<Pk7A=%H-c8V#n~j5tAI&xMrQqEz=B+fTD1X0Ywiidd?6#9fHpg}~"
    "&q#ii(J*?K^<@1vr^t!Va48Hj#{Gnq`uUHB4ukA4E!|Xr_$PDl`Yd86Wm^~2)>0PepBnFYwOHse%I+*D7a+qAt)>x3oiB5^5_<wP"
    "cGR@o!?nc{lpSNN&`jlpJ;>~AI_qeC^-CY)OBX}mriEk1+VdqphxAzzS<RxxmW`B|$T13mEFVxn?GH?wt{pjasIHGk_H&x$My<YF"
    "r5RLzq2(bjZ#uh_30+Z>$n4{zd*brFh8~5#!O%gOn&>&CrVdWYx$DnbE>aO`Q&~cnS7Q2yIS?tR4F1YR8ZL|PFZsZxfDA}Vr4F|L"
    "vtJqk_?8f@jtt2m#IaZ$Z$H<6w77d1&C$nH*)YD%|38lDGz=TeI2|JTe8%ih{YS~l!3sZ)vn~!vAYF&;oR$=$0QY21Yuj;Uq{Jo|"
    "?m*pU>77a^uv+d3E}VMansjHfEgU=4>_IlXXhS1oKqrhA^?C>M`bF(Y>w;RR5tr7~|FVABjL`VGBwXncI!!ylAcWH4=&jPE4G{2t"
    "2;wF?qM?t7a$CS}TdljL9!KFB0wY#m0o!PLm>VNy;WKxwjRG+_H3_n=xdl|jiY*4zOdSX1TPn$*y!c{iaPEH-pfdVHH1%H->CH)Q"
    "T*kgL8Eo<QiIn1<gsZ_PcX45|PvQuqA|lpeYZnm`t7cZiBJZ!(4aiNi{UYbcAja;Zb{zyzTCwi-lXQgC>H!3GP!G)d$%i_aY6X`Y"
    "riGz^S!36*iYn2A8%k(RvS*aui-B4^ft5o$I!&kmp9F?*i(b)^4%6j)+ua=H7NF&YA-=3Vm{1X<+NiBD2Qz>`fg}ixKowC5ecIBC"
    "UbIZx273+!_+rvP5}f}{A6%D!>MuexMndKDP2L$vrYXuSF*Wl82hNY!DNO%hsf21Lt;jU#DKHJ)`;ona8iE0Pp=u1->{piEj65pT"
    "9B_9ZYm%ALkC_Y#KAKlu9`&(n@ri*7AH-`GR_WT&z2HW&UhO7zt?*1b+1tppR{mr1gQrY7igWRmU_N6|mDEw?3d_KD#?tXR%yI^{"
    "vw;^jSH#28GBCmT<uV`EWeWPN**i|4HXm3FT_5hp6s9||g=L+!EpyFLO}m1|%F>lubpkM*k+(O^MxQ+;>HD*^@Rmhjr#$U6h+nqB"
    "D*EOyCW)0-EBPqWiI!m$=MlbEO@8SP@I$(_N$Bp;1qb25>USL|`jxE=csKjl7EvFAK4AQEJI*u_gshoyPkhGr2tD&ESfz&)DuySY"
    "!N`RA7xUM=S}cpulQElEssBcwqm_z$Xs`H0X`OXs^`rQGTOb2<|8@(y4)(Y;SPOV3DscESDanA*#sL9^g7`43FJ=C_Sl3VRySiCA"
    "cs`;dm5UuK0m9pJJQHu6y&Jad7~s{^NAc%^x#3cImlt|Y_)If{pgLE7A396F?1_Xv$r8@L`YlW|<XYD?kXGlVS<SSMud7k;bBpt8"
    "u%%)EJaedxZA#V=-{KLPZ%^$sdrrx7<VN_BLff$~295Q65^*L^hJhF?7*oxn_43;=CX$Zd-R5rK-!H_$YL?wg0J7I&u4U@g)tYGm"
    ")P69%K8@8sQG4C3Z9Hr8a1~y$yi)rZpA5QeEc;t|_2je;X3`MhblrOmN2UoFm<M1uJ14b%pOUL}tx^c>>zT|-gSMSW!;s4^3Bb8V"
    "FRzx3?!t4=ADs+v_|5yC(q7DT2A(GS`SfTiHXMHn3E2)-3!Y(jGz!^C-+G20*_X<aIo8a<`*2{bSHP6c*Lm>G=I=}U>uA;&>ru`2"
    "P7CABYZ%9ox@AOlBv<(jI(t^|kknT8UxNhL6KC_GSSDGGgFUhf-O-l20AKvq+&=384T(K>PM_mFzgxQM*pQE3Otp=J)3*gEgA+Qo"
    "W@`^sNM&%h=_+&s5Gj?qA!TVTT>FT*4F~=AE3ge^Q+4Kuq<A9q%kpD!=vqhZ=hi*s&a?VVC?nvD5T0<B;Q<Gsi*olB4&lN;SVOpM"
    "2-X_D?((-am=z7aErzo{oGIIOcLKkfV(O*Q08Umt2&hVA9~?=1(82Em&jn^XdsPYnSuf{AN_9-Wj0McAhJ|&#a)f*}PbBUFL|OC)"
    "_io8*x%!SeATogno-mALK)%YGc9z%2u#WlYZt&(t&tYwW4y86q!SnsuZYl{*6{iB-4jOm#T}f@Jd@z{`ZVfOFmBcYO)_}r%B<Zeh"
    "yM&KvidG57rIuZ7*5B*QWbOp|pn7p(yd8QJbSj}<yRXU4L`RKqi`2<rJnr3vHg7D6w)0|CxR{Sl@jQ_|9k=1)87EmIzwUL^{U!<@"
    "=#%EO+`IXx_bkko!JH|81d2&dlqs~lCti}#_Ylfg`V)!LuQ(eqU1<T++672tIX)+cU(z<4n#oa-01c^|s-42tvg|4oWVuX|{h955"
    "V=jwP@<vdI1GbHBZ5Y>@t+aXM;7q?Z!G|bF2AW~fB4wn4HyE}?I~_v*R~cLY(jXvR8)7nX+R*@zVgT2n2JZ6YZwNF_`T!Vji(il("
    "t9g_!KGw3oo9qKqLI3Szl*Gn>OdEfIVi-laQXvdL5u0rhea;7a2!5<W(wluvO$krEGu&5F5_iR7VHYT!+5n>R_h#LQ5rT>A1a@R&"
    "QwQ=C8&;(^_k(JJO?UFeMtU>CA_ZyLkjA$|!A_(IbiM|n!2D$wRJ%xCd*k@Dzj7A*v3Yq27E6ww54RyF{bCUh!0Z_a@mwzT+)##w"
    "8NUd`a5)ymmdxMJ$aqHh8mCn;m`}?G-%%~e?L8VxZI;q@b$meyhaWa<TFtWiZpslYt=>T7x|pe4ughWj;HSm^L!Ez%|29&Mspz(W"
    "z{BzGY!!j}isM>JEg%lEl5`$btXG5aLvB#~IsXr4h|*P)d|=Oh6-ip6&;%#t1qra$HIZ<awQ$)``b2K!BQWVYoaPguz~lsn5uzIb"
    "`xBm)=s3iIZ$f4r3;6pWL6sqBs!$bAvN?;o3VY8M0lRR3k}t$Efxehb)-JGf(iuEQzqkhQ25y1uQ-B+KLyEIc%tRDJ7|5K12}Vb$"
    "zM~@o;fmadK(PC7fLmC)BQ+78IaX`Lg?-0WeA1S@scBEX0VOM^USc;N{4h5+`Z|~r6D8=VuIg(^DQy4~XCapaxnT4PO}E&W_V<e;"
    "R>&bfqvLhgl|$Yj@#RjXEm$UiY&+hUo0BPuMftNu@@z0w2_T(+BP_83N1yp3r+~jM0+hSvZ-t-tZ;4;|*laEm_D6M)m;uriBMCrV"
    ">UWUJ=q*NM+_jhsC^=LRXRrHERve-1gGW~UKp4A-StYADBn}0P+%NcN{;0)7_4zR1{@5C>)u}8sp?mi)2K}Qmn6<#5gl}?RG|P$f"
    "MlgBNU>fbX-t>!8U&xAeeFg~vpXtTAK>o*0Xng@PcdbRS28RZZcf^~KwJ!m->4DMQi>w{Exc=9uz*dkGu&Je2Ck!RJ9@K{5{E!3~"
    "HnqA2q5`P+aB?&kQBReza61DG?(Z&q`Ky{~MEdmgD1AZR40CgC=F;^bPgaoeE7-jvyBnQnfTBlsVrhiv9@_PWi~C|)4&TKv3-Fh8"
    "5xpmoPeCRtI0p)w<sa$|=oh?x1Uo|B>4Jee<%nqZCs~ApL0)kCsTC~XO&%I^O+*9(3Vf!V#@;k5CSu(w+I7d=x`s*zQgM{TXK6b4"
    "{Im`}k-Wh-d*e%pG_x^n4AzYtQzI4M9VKVN>@N7=VeckvfMR3P$cU8Hf+*<mGU<%Y6VmfR#4#tJ`^pypuuQ`Dx?Uf!FU~iA+4K2D"
    "UU))<D@hI9rdn8MxJUT<3IK+}r|pbh0I2y#n^<oh<Dhzwu_gXH^=U2T`8w<ZsTwgsAI*Cizth)8v7#QphGSP_90uJ>cV}-MCrSos"
    "P!W*yLq%J(hCCiuxe<i)8e2OB-Y4xRf2r%RA*kGrRBA%0eedfo0YLd<#%9OJ8KPNj0VM@f#Oebh6D&k%QUaaK0NX0p8M_-nI<&EY"
    "T}~IOj+>Bg=r53yx8gola-*Y_C@FNETxMnCY*Kcog7XVkRML-b7EUC`p<6+VMUdo0E7YOzvvcGzjiA^uIOR_85GGh{QF52uLMa2q"
    "M`uYv6gCZ2HPdZkz>)))65p`pkTBBp3O(9gE4>cN>H*NwAXTGg1&5DP>XDWmouJ3ahgy3qpi$i8@6P`6th&x@3Yp+r%l=0}p2a9~"
    "FRk)$4~nYl|82hEuA(3!)xD5Bmj$lYE3q^LP4<|Q?2v!sUsAswM-n}dHPNyW`>{i?Fb|<7JVDO)8)CzHi3ZWeC$XVQ+ODj!&&>bP"
    "k-9scsH>^6C&r{6OkKi${tD}-(WEoxB*;PGBW_LW2$AhFgLqAqp4~9k%@Odw4%c2;7e+1zqu&05fERvI$*VCh2F<f;+n@iS-r{HA"
    "I0e_Skvto6AL+jdI<w_RKEjp;^^$coDxNwNZQn4mY?5z2jQLIS=C{-L3e{A=9VdVKfA=}_AH-u=sYIdOR`AK1!Z2GPFxCH8moKlP"
    "y(`fTWoXI}A)bd%EmVWyALq>z@}K7gh+4|Srx1ukZZ(wxpaDzwayH#W<J7p}x#hG}rV*tZaGXQbEHMqQ1-g(Jid;ezR?b^oDa;NB"
    ";9?AZZmRduD7Y6_@j7HTeQvrV{kJ!VU&qZ9zUxYgIUzMEnXLc!hRy*z*Y(uVhe;ID&9(@lClqC@)v%8u(W4H%{DQZp@{GgyQF9^h"
    "7fJI`4Q*9jnpG^Sx<~z^fPfhy5>g?bqatB5tQ@RM&eYv^FzyN9xR03$6WDiM>9ZN;Q9nq+#x+6M2T){=YO6YEu*FFsVr+;p_M*|_"
    "t1Ft@3PBvFk?Rimma0j;S;%Bl1$H@*;x*;uC?QD!OhmFyf;*4}6`7XaAM7HHV*wuPt01$CF?`&#D<s093ADI7=FAkm`hm|4r=>>K"
    "o8wTHvsW6JD8z{8Z*A-yHFUZ~n#KfZv-i0Tz#=S?5A;JZQ3T6~<G7shQpKmw(b9?Ys9&@wxdrg}-V5zv4)uo!%Yg-Q)^f<_Gh}~6"
    "0Zpx$pwO4LmY9RTwvQ5QITq)Q$@bzDqsxG^#VjmJ)bnOLNc^`KJRx+b0<^#f!##?YZnKAesN&*&?B~1HGI>u~FxFIO*06@@NX!$0"
    "Gv|rcF55BcmJTAV3SHw5m*PnG;C(gQ++1BiDuGbKEAs8BUlIJ?=<UVO1Wl#EG)}I8d5o-z0@QmSX4Ct#JZCx>6hD2h&1)QoMw%r)"
    "qW|D(-voN1sU4<?T~i17m&)wxGucFB^?7ReNu-+WMEa1#@*u^5pfYmCQ&RF*b<#NxI{1;3e+hnAQ7%iR?si@>5;rV}GZ~VHq^h&W"
    "LbphNiQ(Aedb)C989+%iJ-fANZ@UtQ+L9121IRe|0oJGked~l@rS}hR9C~R@?7wH9pWU*y!URYi3slB#B%|QHt}2KGK|<3f1Em{^"
    ")&!0HH|726>l!sZc%WQKq+xm%t_GDdy79PdsCLa%!Bv6@w4^<tDyZeSjM9NpK>%)TyMa{~(Rl@|iwT*lEUBd4u#XM5LhZWISt}c$"
    "ScmCEB?%n}PWdGQwfO{1QU8%C4M?p;vk;mos)(eS>bNTDkPjc>FP~mqdqHScX8@%iWdg<Qpg7~Ulb=LdJ23fDn$yFB*&hqw;i*H2"
    "cvuoZfuM(LI8<{7*l|FC0iN}kIcQo*t2im71eDB5R0sauYKk(S0&7HoIbfu(V!}E!uxEc6+8`Ia?yFp`;xuUr6pmk`5GYw80$JyI"
    "FG$avY>htQSGt#cDZ9*r=o7@RDOpAyw4b$A9{}oXKl}oZof&Qq)URk@d!=qD!no<~LL+0uSokPA`;67iHJsD5t(q|IMl_|#30XNV"
    "Fy?ooS@#5eFB?-bk+IZ0cnC$!TG0$O7SGDk=fK!@$oVV3f1nPWe5;ag*y-N}BRrl?u8c!Ve;e4m?;AL2COj6HhgGr=4*@8~X>5SZ"
    "*;7ty@2W*+fJ4%w4_O=@^0i@rShpO^++ET8XNG$e=E=Oz*_}_ewC;WNf5MJGI;yXHzdweAB$MuFNz}tX^1~B#;Tvh1H^aIlPZV<^"
    "g$fE;l~b@38{CaZz2Me{jtQ_n_VtaDr$V2FA|x_`9d7pU-+WgzPwMdo{P{&rI1jJ`8p{As=T0EF5PCsKWB3y2Bd!Ju--ZY=OiL+7"
    "L992v!N7us?udOGJJt9=d}P+3*73spxc7VDpy^4xN&UXNH!g1b9rWB@dzux^TH+*>3>p2RB|VX>&1bveiFUXHjtFfY-6Tmas|JF*"
    "m7G*uJ72u_#;Vy+54Zw|WQE4O9lN7FukERhpvJ=_+u$*I4a{u6nS4eUDVN`6!C5YwiL>kPgODGbk8;QOYq>Qu?Enn%UtyBrwv7W<"
    "Ln!>2{~F)?zQmUJ&KVMC_)wG^%|HzZO~l4Gj;%-KEzz!5S}Qn?SlaNe2TcPxyW(V(*!N)u44v%XML>D|a)<?bN%k>ZRgd8b+qn`v"
    "OZn>dUWn1<pTl9?7y%#vMSSi0jD-an5T9;T<dB`Wk07l-kD{r9DTbFdz$NtW>C62pFSD(|8bUKrjESv4Ht$`JBEKqXQ?dpTe8nmV"
    "jB)F1_<(}x&|&$2@!NG3Lg((?t<4vk_)PPA_YPg4_*eW>WW5CglKs>P#pDGLTzI7O&uEjLpOMD^-WiB>dn>3o1dUh+NZi)Pp2D*O"
    "u(m#B1(R6s2G8B}R6MZbwa*a<eEftJ?45Y2Gc^yw`+Q%B#aZ}d@zucpBF^MoICf{xtEhoGTjvoxjkgu)6}z!<Vb^6-{d8_kuDDvr"
    "zBEf_DbxE37l@grLyheN_~_b|gIrWYez=B&p{S-G1UH8<^aO~S4<PA<&`$rEjrQ)hRWU)T4%8pr5_7hkrOmo+DStK%hC9>6_7)y7"
    "3cm+$!EF=xLfqWA_#zqmu!2hifuW(VPZD~gxMMCo@#aK_MAR7MPzpKdFxdRv2@LFS5IZioL=v2nT@SbhUF~nsaMnFWQH_WH8$)G|"
    "#DZ{0gr(tw7K#N86Lum;VWG2N1?ubn`uf!W^M%W=<TXa4>impbhl<~Rw34Xd&@9ImAtq+M-HC(a?L9A7YbLMB<t%E|YY<oqYSTTP"
    "eq*6$-PDdx4?delwtnHwZjKkSTjT`&=vRwH_bVN$o(%XT^W0OYT0}KUf}I!o-|G`HN&e(`@Z*|yzuIiiS~~QGfL;h}J$@Gj-e_e3"
    "i}z986$%{Sy~x}rrlqvXmHRi|x(>@7z6<-qrYpdSCGoQa$$}Md!*1Hi>yU<T;ik>|0Yj7k(Ts=LuKyKE6Ta&87#7{%<mEEaMrgND"
    "ybLUtD6r$G7IO?o#i9icw8tgS<}TkYABr!0_=dfQMgPI_bzx|TCFGvo4!?>e^j&w_Z1L7i4g3%PiC6y9FXtbAvH#{D^Pds=SfTa`"
    "pB-DtNY{gbH&*ylb87z!3JL*Xk^GJCPP|Q!qVV<5vO%{)9a<M@UpSQLK1+t$-Rg$T@7N|=d-pxo<8JB4<`rT1dyut9hk`A^aEPY+"
    "_(V>7)@@k89jKQI<j&l#OqIXhX<PpFE+pDxJ)8<&6llu&4?COfSzbP?EAV*@4CBm+^}Pv!d`f;WnTXmP+plE%#B>_+UY$8?t1Tt&"
    "*b)e>U?%!#G2LokGQ$4LQmSoa3v*QBm-N>lcA%4o()2GfFkm?5&4lO}V8@T&OeEnmB%t~pS0J3>RuPe7mD5T1j}Q>cwach+=Bd8B"
    "!3`TAV)^Y(A=`>zA#P8lMUZ|*>wh#e1FcMW<Ppprb9#Jz!w0Xyn}!05Z29eZLR0KbSE)mS#>)@*_g@I`iB!jPfQJx_2;qJP#RSwN"
    "PVEG`CwNk89u<E!uaCCLU%}r~5^FU~67-k?bp($@^pWHn9Yo5gMF)dl>C|J;IVyZ(HRGi~RK-!bHD19MY{zEHlAlb?i6a$gJm$X2"
    "K&z$I>I*t$)OaZP7gES~f<T*eg)|KVlr5MHgi9d3ipYF}=&qdMGIK66>=XeeH#R?dRy(cDr|>hM_~(moQN4@a7leI7Z~MW9V2Q>Q"
    "6BbE=u*F9-9KlX;zb<gffxc2$f|)GB7|jrrUfH@hM0`+TOv`Bavr@r8J-m4(koy(ReIknNSd0vAp(iA3*6oh+TsUDXG`;0xm0Hkk"
    "r8?(H|4Z_Q0nKj`9%PqNqABS1oC6QSh|1U|oOR5Nx`6;aM}%zz1qJhVoep@?<<S8+v~K%SSAj7xj2QsO71I#sjygYq%+g1_X6S!N"
    "HvQdir=~Vt1%P;J5MX;)i%5+fBSDUOG5KhN&Lbw?{js>#l4}%@9dqta()QC&$A&159;Z&B0rd0l7;tZX5I%GD`8Q+%0Ksd|U6Q^R"
    "Xje+2&_R(Z<;Wa4)recm=OmoJ%Ly<&cGF05T_fj!)Sz^=j6F6l9i%XQ=uXnU`r#h*GU&T$Wh*na#b$F2#xnJd`iH(mSVM$14L>dP"
    "R*3;98_Jmtzma=PA)L&%7{Nxx6WR#U0d%qffaoTN2+loQA_b2ol4f|F>dOlwr~~`sYzB}lN{!EMITXN*7Kll(K%}qX=Vs%7xbROI"
    "Zs;rNO7KGLjqgy#xucc(7_NTTwDomm#t4y2`pyj`Uf$`N9ex;}=gWr~Txs8W(+M+0qd^h@2OC(Yy<scxm$mengYln9uAyn)-z2M="
    "qAM;ZKAA=XeD}b><6?AipUkz~u2i1`ocz-l$-{NFC8qC#SuqwL*k?p}axjb6<cJo+VrRE%{~9oJ2%sDaP$Hx-So=JmI?qu0<wZ<@"
    "11g&WemJfLI0MN~EdV#M8Hlt!4R;7aAJ&}hcTS{xG_v;S^6sTCw==vCqxaoum`<;pj7jjm*c{mR0*W~FNTO9$Wn-s~jX-~=Fipqy"
    "BUnQ41k31Z8I|$;N)$d*H>335sDd~j+R)I3gcNBo2g^-;Ey=?|>7!C5*U`_Tle}|V1XC|MdTXdBhh}+%EN&?xBp7<(IQ0Tyc4TD`"
    "vvA=S4SEx>pv1u7+{wJ;oCNm|>SEw4bhUZ)K*0nOpRo%_ok>t@&cr}$)q|4<@m4mN)PJvC67euBAe11YbQ))>e^PSJZ&C`?CKRx?"
    "dy|6)hHjY_6yqYwEkP5!0Og1iP8J9OOUDj<3osZ`6Tzf#!_HJ@=;cb62fvkl%!7o?l}avnc$oY)0Y)mVP}alp76y9q2e&|QZILF5"
    "JVU~*h=V6B8#x|!y#!Gtm<-5LdXz;06j%tn%z7wHSTevov;8DgPeZj&jNUnaXc_=ex_j4jk0>vVsY4Sd(LFEOfVJBW0;w!`B`!E^"
    "%M7ce;k19z7*LX2dfm6E9B+ilTfLC8GaCUVKm*z!444Kqr`Z{k&7W;u*=I<2B95e?Q0{`VR*juU=&j6p%raI$iIU<8H5FQWh+iV4"
    "RMzI_ai;zN`AbU=n4=)-E%=Z87a8C!Jy_98s+*-hf~+YBGRKiWv*Ym@;`ppE)z^Y|3q}lWkB(^@W@VpDT_7)jpag5ZLd6q6P1`HJ"
    "Png;JPsT0?(w>e+>su-INg)^$&52`4lWqp|yL)J!jCgq`5{r&?$W(hSar*OLTE9@AfwX_V`0|IqdA|i9xWhI9b>wq4VMwQ4E7$<B"
    "x39rP*-DS41}nj&Z2WJG;<?Dled6pqd&uNkXdCe1a03F#h?_^#ZI1i-_m1P$GbSri>H$I?)mHEj04nRVZh~VBoZPOQES?i{1E>mj"
    "o7%{iKNVD(qLc|Fi~JkAjmdCk@Brm}8GoN&oQNDe;v^0!kP}dyeY$a^jju4vj?=-6*C~(otW7PCqm4v)a({?#rU_#ZLe_!+^UTa`"
    "iP%i?DDN*;{;`MLG0Bsc$*mqwFKR5|b6D8~f$j=%7a!1JdYtLDnMe!9{QDSAb?`K)bk1p8e4Nft{L-!q7^f3;I4`%lA3ucvz#7-4"
    "Vh@l6fSOmm)U;XyivEp_Lf_5bI#fsY_v5J^7G3(hn91kz=QWAo05e+=DiGmGcU~9#HYmC5;~inom9NMIbiYU`<kW+KmHjAgM<^OQ"
    "mE+x!)fQ2j8ql~lm}QLaE*+OUttOM5G0Pa5($BbTMy<yr-It(eV#mj@U8^YbPY}mU$e|^Z^oBV54JcW$-Ov9u{40#i{1dRh+xCfs"
    "$59P}>Du{YKv0>S7)n^3TpSOMzgW&xMDtN_3}AjbKTLz&%=Y|F`r6W$G|vyhi%RYik!pj9#Awxc`a=S5*C<|}iEM8jeLPY$Z*G$s"
    "6=bJm&gT53AWqgm@2%j>q#-*zKW2kMu>`uvBO@E?lZ$Ho^qZ0*<ptmfYJ0III|}blT~{+$Qsvl1mssik8&5EyZ7rJ54&uqAoq&rA"
    "nY>MYYTQRKXT)R>s5Z7A1hd8G@&U!?c?h8oLf(><LF<{3I%|Jigq7+(;zdOUr>UU<PjYjk3)h6~|FEK{(TGnD$e|h{R?2pv_Te7L"
    "!1G!E&yU4y&**)~FX78f-bf`GRB)4(C0?W?)EBrv`3CTOG>ucCFzhO(Ux9d&XZc;39kV~(MXl0x4t2=3Y=GAQO9!&0Ks<9FTfM)#"
    "yW+|NcY)`|4i09!;8fI!_>R>d)s4}8apGf{%tSMKO>l4ooMS2NuaO9AAG?aP>9PbYGQt~W*QVgGv?XL4f&#~GmcllwmAv)wac^=u"
    "a}Y}L-;kL7o#lu>BtXA|zgwdq-Wc%nMl=TPG&geOc7>?xs1Dttfpr!%7$3PHX{yD;6T=N11i@N5G7Nlh=ShTF+<HEeTf+%Jew>ug"
    "y7LzRSxg8X6fH_CodnY64bx@1I8E?=?o|PjVVqNnKa>a^STJoOZ-Gp>YhN3k%#$jK&{#Y(m<lA4o~HC`k5hQ=(Mer(Ybkb+b5cn4"
    "sOAX}Pdo4t_Pv>`>i|;nNl@MaIZq<-Z>Hw&Y_wg0uJP$UHF~$R>BHV>&^&)xxG5-fwZQ4Pv!MxuZlO2E_Q9e&$;+Zy=<oTZ_Fq2e"
    "LsBZxR3<byYdXB&y_?3toVRy%4~UeR#Uwk5@jq(!?#m8Ss=M6*uDrR#p6T|TxgOxDXy{jTyPtYVjB+jp3szuFY~=S&*K=l}XbV+q"
    "hFhYhgeojPQ=Dq>%UF%zg1pzZkHl0@O+Bffj&)hHml9pjDUUFhv~-0Ru^B9-jngEM#>;33eTI0`GBF7^p$v`nLN7o6wb*R#>=pfD"
    "^^rm|M+O>l{7}lOZb%yXN$EB8o!&Q_zc!m*9T8a%8Knf7r2`0>?w1#X*mcx__vu#2|MX?lwm>g4bxQD1h@C77Nl;d?NF|Yi5VX{#"
    "pL8QOpEwyu!bi+Hx5~WEOEiN$j%?X{{6MCg$so6NB1JGG!E6yS1Q;H%3!q8@7b`XhBjV2d?=TC3Ci0n<)tD7yR^8G<DA_egsF*`K"
    "Zmyl7Hzo8Xs?r@>Din!H4h)K!4s3h-u6G=ygM_Vyq8>%^^-rD3EG*j5rr8cO+7$hv*ZkQ3jKg8dh2L#!A_8J9Mpa7T`uD|Gi*U&Z"
    "?LJpvp!KkEi_XO%2qR_3sW!nU+Ulx=gpPpvB#>A^`i1_$6v9{S;#ILAU(*2}k7{p`w2W?L$^i&IDW1|BpZLMaXX4IYE3{~l?)jKZ"
    "r$v!A(sy9`%B%Ihb9H}SiNt-E+RI`VzOo44tgS2155U6pHZH`uq@x|qWQX&8qnXI4esQ~EZ+2||6!M3I%i-!WMbPpA^B_rwye;q@"
    "VM>7id(&>Y;hywYK+Y>*H$rrQ;0gXA_X$aDC+@`jT=#HlyMVH@wFASh4|hHTJDqK|z&Gw%nRDSBmBpRQf=L8`z-HN$zrzX!l8*fq"
    "qb|Y?a&|qIW|DtWu)s^pi_BB6y!)ysRQW9bKZL0ckGoBGG^c2E0aCCQ4FI*%C6}-gO2}Hev|R+%<%+<-0yfb>T4LZ?(gHPr^aBap"
    "Ct>t~Z^Ro+&V;$#X#$ufpYGCf_>eUV_K-SaBAle?v&Id8w>wRo=UEIzOCJUHkz@EqESeSR+Jx~@a8D9hP*@nWgVU2~?>?ns7QAF-"
    "=KrVO&-pA(`sVpZDV@6@ym<i4Y13)H*vru_9TANLJBiodg?hCgk*)>%m1XC124Baq6MzJQfBe{(=^D*EmmyGIHq(*iwSo`Nd}Fqm"
    "*m4(SGr3^rkXhySL(#X7_~i8Svw33It8wi=P#hVURn!^v7)Z<)S4Ej$^pZe=AIva~>qeqlBU&>8R$(;}ge^N!GF*hlQ=JmlE~bXu"
    "S(Jjt>^YM94UPjy?J8>6a{B5cQLu@3d3GhT8lYqZn-1gcNuomcuTMPCaA8{NW8VHAD1M*pC7FsJ=@nUbztn1<&=Y$i=viTtU6F@d"
    "n*dT#LZ+~$x4gF-s<w0O_jfZO2LiF}zMeH<cMAk-PN2O6BH>&?BVpddXTf{;^oZLSO(tcrgJN9msB*`2n$(m*Cf49kU9Dpwhb{C|"
    "?k*T;Z5xFfS+KT!eb%Bm(QNrJbm*<h0geeO0@?k9VwM{?p;;E8?)V5T4vMB8xeqCe{sM8}nn>PJjmmpCr4tKTvsAO8B#yrVI2(J{"
    "h_MP87`puw(rm?KNga>Ax)Y4eJ8Nmn&o3$yh+Dx#A|>l%GlV%`a9E?t(C~{3n#|Qu#h{xTCtB9pz*LWOL4SxjVq-QpGL^eO8NsE)"
    "S1&k>_ioe~h%Z_^YY}J#WC}O&HJc<_u7fE&8s|;;ePno86r7VJ?MG{rUcl)$bF4a%`_v$BMZdY4Rc+OU$U4h#mnRr~hwHqEX;2?y"
    "tNcq&d%!KyJsu5irh<5;9Lzj0kekrj>^M8j-&vibNtI3|adjvJ|C*f1`^dwVorqF0?1Z&T<eht`tUJ5^f~WoM4lt*as{WRvmsSa+"
    "p$f@>d9<@8Pr@7?=_ASySxw~?aY@5HRvVfj#K}P-=hx75Q$<T7TR;smvIld{tkhV-B)l7f<2|K4Eq0+tTeDg}2evdI#)D>t!TN>Q"
    "c7+suv^tr-;?eJsq^KP;0J^iYZ!7UsxfS{!=Flt&5~6~_8i6<umnh}M`rvGd5lSnw`N0S4u0Qd!W8<D^Tb*+n$Td-SVcS%uNEH?a"
    "hwQzz=4z6*l*^-Kgu_E&yJ^-CuBr5eDkFq7w2f(ug}jvtUs|`4=BM?<m~0Kt-~(L>i}RO@e<d!LyK%a8HOG6&k@({#6|$h}f2~dS"
    "RsAgb^(L`;yk3ehz(PONNxPRhG34dge09ZUVOXMZjFw3)A&0=xb^$z0*V1PvaI(Vi2Oo}9s+6|3AK-Z5UY(P`W1OG^$`!KUr?Hnh"
    "fdl<4*g1|VxNN`WiPKF4ZK>Ly%B#U^x#=q07WrbofliN7ksRa294=0<J1l7El~!oZp_B6fw&Enpt$94xI8^@Ui78?}(1(F22W%;_"
    "dP+4nH6>o%r`e}3G^*uvu|_}*7^En&aW<hFo9^7|!CH{)Zes@1CzSs^nA|cYR9QItDAmeZeMelS98{Ht(r~c@ITsu6s$qt+$%R?6"
    "bA$H$@_wgK`dGW=<ocWHUeu3Ex!fAP$ONlp^C5e(L_<Poiy+|A8<M2!8?|=<+T)m}knqb7S&%yoSH$E*jEuZ9Y9w>uqhJnQp3D~-"
    ";8p~2{5#AE9ndhqM7(Rxdsdoh(m;4n=%nW+rQR{+?M(X;6X*-|_UTf>DZ(85oAs(w-A9*1DL=K+gkOz9d-O(q=ERo$yMP(c)g<Jo"
    "OK_W0%<IOh<xEu*j9EGXUG80@9dM7G;c+ZN0iXh?=6E<|69G>c^U8t9v=7c1C7_qA7($C29fh-eOqOs4!&!$DIwt9T7M{dhxFM-;"
    "`mNApo$R8?5sW$KFgBYJ*;tr^OW#oX)KtH2)XpwGm^M;&n}Ygm^8>?X()*00(fbaw@lUBRn-C0YMN5R}ULF0?u^@CY@Y~dx5<pI7"
    "E`A9c&J<a<LztMTq`XR})v*&@-}Lisc-+d_DdWm&vDMv<->K=X$FGTebAZ~(P6Y!kIw|e(PG7#DQc8kHb)h@f&%d_>L=^(}@I$s>"
    "&0i-R1|)E#pmS>u?gH7D<#IyVOlyMo=9!$CfSf5VJEg$@zb0`P!Z^tqIoV6fP+2xwSpF%f5$2dfU63&_o&mAI6o{n)irZ19FfBiv"
    "f7uCkaT)&c0y-b-<Q$ii&9i#Awg{H@@?PAaVuog>gtNHP=u9He`ke3O-~aAE`sT4@ssQHDt=MO;ZdEMzOFsG1QL@S3cK`lA{`~t@"
    "RR<?=!mqtEkEE<<D>R)l@zY{8is|EyG7QvRdk`0qq(1LYmbQ$4C&vu@C`%s|a$C6~ju&%C9;|d+J}Rmy7LRS!tRabsj}TQI{f4ny"
    "0P9*~?_|df`6$QCfAhhW5jgG^pl0)C<4<S74hlMyg8_$_3j<E_a)geSUvs}Wh>z%kT$R5dXQ~p7l$i48%puZ2tnle{LNerN@lGHf"
    "U^6e`@ggyS`~#mvn+U7+!nPLtn0a}zFGsl%tdb)7&A=Bc=LHCOk2ZcpH;<aXTd7-=U4K{haVr$)nP<NAmAeXag0s|*o9zXBXrD86"
    "ZFfVCQWj0=uVI8vc-mpZ8Rv>xe{X>;POVlHu=r7o5y6&L{&0tlY)zPE+x7iLL@i%47n?&#Xs9pke8S&S8tjf&*iyjeQk(&ghg~I_"
    "w#8;&ax~@tjk;SI)2hzVO6r3@I#7P1kMj+R#QSPy#s?r?9{pGZH=?K6hApXR2LS`hxwZ)Cn@{Y97YFx`{_|1``giGkuID#acP=kZ"
    "Xwl8jzvJ9J&;Zz=069*6<DzBbI1S0*;pbX#(|`Q@pZr7Z%q8IE&h@tc0Q(Zh-!<L+u0PxS{1>Ux`8w|Be?ii{`T1X4=sItH{x^TZ"
    "fBst!Im#hq-JAdC|7bUfOE$%-NcBl#hw2!0{!0~FfVGOecZc{&sGOa(loL`_$nYmnMcjmb3^heYN{eiVrPfU?<wkr$3DOZ~NwK~4"
    "^y8*K60hN<jRi3r4so206D`o7t28TzBKNVvmIJ`DpwX=Hks8axff#Y2lTBIin!*Y&2Nu0VfCTF#0Z~%-L~r@R>4`whb82?=ybzca"
    "uaqDmrZg@?J0+f!Gm%IV6{u7?mim`w(o1)hlJVY@Zi&f*Oq6+D!?L%n1lpXC`ywc|km|-9IJBjxNaIiXj|s;cElzclIsDyU>G#E1"
    "O81a+D8?uGUsG|F<auAy9|28gkh|biRl^}0B_v+q#&-A&c^l+h$Tn(~Q2v1uA~*=o$D&ILV~rUtn~m`h1g}_6Ko~~3>{;nHHO*AY"
    "sKCWh&W`xb$*z~y3Czu>UY0*Z2typ)^#l8uLIVNnud&pYH30s*4SKG-Tc?s0ADkq9Zj0TWMX~Z=A4IMw`mNst<CPrKd4%&s2IaV&"
    "N%<no9``dxm^OKgE=$me@cBss7YuaEXi>z9398k^C6IYDP%VMOM}Qo0$8!LX&xRbfbTl!fe9nT{rU8%~63$^tY+lZDoL5ldJfLy>"
    "#_7bX^mm8Y0U{QDbJXpvtLKUv4d>7&9>)M>u81E?1MK3|I6x!bd2BIKuXTMpS?ZxN6+1x61wIK%(iy=FYd1=ck&s0>E_MxV>m=x="
    "WacCZNkR9h*X`pQKHD(yY*fVpP)CqK$GIsIzbuq1kqCM@$TAEB0sjhD+Sm1AURqpW(o7tw;bSN6W61kluv3D_WK#!)E;Sf+-h{PB"
    "dQfr^{bKZ0<VPT?`^7D#J%$>y_qVlF5D%hry^(Q}5;-BcR9rm7V(+0Php+oeQ-RI*Ciz3UW8Wszapa)yZI)Nf!5LbmCDI-Z$QZW`"
    "zY8frjXbkQ(c{X@DR8pu*>9*?&4SOAo-28K`m;r=G$Aq?*+`@NL34`DcV3Kt&KvVPwSghLXv#&&=<aWPlNy%A%_s{s=57oNzBt8b"
    "8~qeSQ4XGoUF6MzxWEw%Yh$U_$v~koc^-sCwW`EA;5K5`R4e7VF>zpvrsSv<Ezh*R4^M*(f~QkD#P3M4K#Db#K0Ou`=-nEtkl#Z<"
    "=&(i7l5#p|V)*=X77n^NhPD7rAt=U6a6JaQ@`CZ9^hOu@(r1XRL|!_HwNs$gQG)NSAb|)^$p*yqd)>nfEg?8p>f=M;4DLPyF|nK2"
    "#~qmQ)Dk;H8<nu)Qikb{Jw|m`XTRNUcnKc?O0v-rYpIU+QI|qN_`n}5bm$-w4-C+=<xJsuem5IvW3MC5U3x>``t5}B(^pXN(ioj="
    "xpJSk-7vXU(~zO8s9-Bc2q^v`O;o0d*!MIgw(Q-)na^I6O{Hk2QTvUx2)G~UK;k40p&i;+x{TyF<zwrhV?;JV+Py0VW&`{C(znGC"
    "^;b-3H^I(+IEYZX8rcv<vxpHgN`vYJPNDOup`F2lS7dMRHPGQB{eVIqNCuNqtv-q3RtopP2J@N(5~`^&p6YH#M2oD7voJM-P&Zpg"
    "r5&SavmqGe@Ufk-^0@L*KyS&75XNxae7TmHXW&A(gc_yrA%MeF4HgM>QyX25Yo-^sc()p61g?i`j+hA*cYUX}`Tmj+P@FGMqHk@W"
    "+&xfV@aBb1(3k{qG6M20GV%pBlZ`RaUL>0jjy=3UgI<m7mVhnTA;rlE@Iw>s(|=TrQE*=&rm$~HH(jnoS9P*@QvZ)=YpxMKaDv}R"
    "wq58B3a9Lsj-^_X`XGkL;iDHPqwi{N>PCZ*R=AUJn+h?Bk``@fT&klkW2ik%jFJG%vnT2AxSA}!@r!}bqWR>X=^uk+pYZSB2J`5a"
    "_9=S*EQH{%hr)I&>Q;rvgP-f2Zzy!VAvmyj_>Pu>)PTwOJ<{5Jh?(1F<4id_9=sQ|mDv8mH0Y`eDoJCx0BJzZ$IycJ%LGoI|6qfJ"
    "6~kpe^R6!$h<cyrW7(=3#7#jjTx_6u8=&7ZGe}(wDr$8<reRo9r=cL4kC=){@7pI4uKj$P=Hb(~$diWuz<52CckJ2@eQif>@><ao"
    "eLJae5B5^Xv!Ep-ziDhVkPrFl4`+7HZ=+4kvyV;yjj|}CNbioGzH2vfygAW6LC8)%s&r9m{5Q6j%_hsyeewh<#RuG?D}EJJS40T#"
    "-g#{eE0Ff$4kH@^6O;|~IyfuJYKc=Bn@mQT^AzGp>}1@SaCO$I3(RA({<?uA#<K<UOn3^qdiu!whCAtv<=D%SzcTVEot1lHW=mFA"
    "kRN5Q2uUACM7`zNi<W)Lx%Dn&xI#mOQ*CKQ+p$-f-W&K3?L`#3gh`3MDpIVQ<lr$+JdG45XX{2&85d|r3U7`XhD|dh!N(MFb6{?Q"
    "dsjv;HiuJ-!{o<}xdxP)j3ibwT>J<yGCIW2^ABr}Jiwfb?QR%`kZ#+Exb(>=PVgP#tTl;Ba3f&fjY+2kkU5CdOY`QX)GgWIBDwKg"
    "Us$|cz<<G_+(cb<96sS22WBb%MxU<~gi@fn-pTDzDIZpoy2gAStYmq4TA$Yv^@>c;+Ik##+U#?PVStzAyzShhdAfbaIObKp#TS&r"
    "W|l-#a*Y{>qU~y5pKtH*r5DK(9aE>|lygZXjg1N!CEdzik+Qmm?(+Cnp*5zCFs={C&Ew1!&E({yRD$yMCJ^$OAAAhFNB@!iiM{|;"
    "h7svS5@8N#+KXY1Q}pphEjORz4|HGxQ$Sl$jB9F!I?a;|j_M153xU&Y#T0Vk@OzG9vYr~T{`W2&2RBakUV$}v`uT5{o=V_c$Fx2Z"
    "1Y3{%vs=+<)H8mb`{{m1;~Gg5&(YWyAZSEVFMH_S%{;gGApGlHEl7YK;2O;sU=wXy<pSv{^*6Ap6?I7f78i?GC@MbD(N)!{3pxiR"
    "jp&kPosB^Twh@TtppkE03Mt|J##nhzdqrIl7!QsVBz3`^Py{v8*rg~6&7@vxT>qUfW&9f<@en&4#ww@+X{+JSx#rCLaz3C1#<p6{"
    "1bo1X^#ysS3aAken!Q!FSpEAn%3lf{G4yNw>bhGDxFavlvEcXZFH__5>Oe(5%2nu41#8On_hu8k<ARYYL1lhRWkO0<8rYe=TugI;"
    "T^WM(D=V~uFi0c$=@JBLd^A}fYP=OaK!$)%1{)8|%MT{vPkllrE}SCMiR7~gT<;7>`<i;IIIJfp9}^CKy7y#-3B&w@srqC(`t09x"
    "Vi&4~N_|hM$wC5FpArC2lu)OJ(rIjp0z-$aau^c<4RlO=E?Ob`MFRo-JC+7`R~m?^z{tqXY+3e*=+Lr@@@c9WNcRwxpJW|&)8}X0"
    "c48Phkt&1GgY813!CGhO*szU>6q%RIs<tHJvd}DZ6c%}{n?XdTxf+uh3g%`}cI-R)-+++VZq+0B8wS4ni@UL1@h5v2u&h1!4T#dX"
    "YadfXIlTS!#YFGBf9p!hq;p%~r~g2~>ob=7rD*i>{~0g8YcK?5Hsg!y5C8cvayUq{6b%%AYrv~w^WA^bKUtOjIrta52}2EuJE5it"
    "0`K@8_H#!;Ms#@nnw|^(=^y09Qry)i)Lbo6TmkaK*Y6}>@{McZKSk`*{0)*%i=NgVy}4lgJP>3B6d@n@0V16Hk!}@o;QCIj!}6j}"
    "=@-*~uo+T*U=NwR`I!nZTT>k3P;m=0cF<mOqh;5Fu`+QYq1*<duk0<s?Ke5Hy_|rvdI)|THP5jR9WXfALB!$0JgBA-#(|w}!_j1e"
    "ShO|y1f=2O;|h{G{;ojT1kW>qg;-pn((qT^ZkCP+^KD!^wWhi1^q_?A1uUm+QEP>>gmvk-M3-4&cyNd@0IqLAnA(|(gvvNyyuzJr"
    "@i7ad1moRS0in~N7uJjT38trw=eLbc8aj`c2_3BqgQCBzgqD8>3nVLtt=AzUTWy(n%tx*=;Hc?e#3l_S4;&%7b@7>ikg%O3OBD#&"
    "NErF&N4Cm`fbAns?xW`H10abUpYb!i-~~FfJnuL(2=iz!H}JoFxRKLnAG}_!L1n(UFq!4dCDVm(V}IimsuM|700ipJl8+=q`a%D5"
    "vF?1ab`oXT<{aQJ5ZO+Ne3^r8)%NFLVapZ;Z%1o?BTG3tu^!E{YiKZq8O>{CAj*nxKN%7Da5!?2G|N{-gg2EqvDNemf@ao@cA_#|"
    "U);EW`NLpPd3exUV0-U%Se!|^r9p3vNxKKwkn6<mSN1}457VcBfWggl7bq?g2>%+rSyw5Ao_l|aFm+|gi@O%DKQ?RG|4|DCtD+ay"
    "@R(8#DNZ!2=}AohYJ#IJju#qC9Vfx8qzLwIi$|ZxyHZ4xsG)@8%&~$vY06AML(_Ol#8=YUiURW1VN>IS5N;8+nC~TWtI#YQGnPKd"
    "-qE(i)1kfTtdhSKKAbtb>dHHRQ9>x&_MO;nHDsuL&i}-UTiMBq*gv??T|rm(H+dgDVHeV3+Q`bUh6J5j4r9QRBeamb$dBVH<5LrP"
    "mxKdT*p^68BoTdPusP)p+yoLu!a$IH`oRVLa16d%svTsIX4)#7_Ni+@V`d_n9=?Qo`S~x!5G8?-N7RL~Et8c%FSJ<@=eSL1FUGJm"
    "K0zwXG$$+T`)|yfF^#}wF~NP-vKS;ODH=6b0ub2D`_&Cx3PtRC-57vZR&`l>jV_#Q2rcAAHD5}wYC8a)q_qdb=~XZfezd^juYY+6"
    "GGG*BgJvmJE1_hQaTrPmZP0H=Dz%D3iS~gHM!_i5bhISRE%GZQZ8xizUZiS`_y+<-6rxRnQ%PEbxjM=un|5em6M%nu<CiHV4bv%@"
    "K+KnrkFYe59M#YbTkVP82{jGELdeey?%M;a|3#+Mm;TTzOR0;y2tg9gln+$h9R%j8u^>9|J`_sZ)a30b)c1<-Jd@;O?cOfg1|Y~b"
    "WJIqRgkU)9vnh0xCT8DG2h8XiVXoK{;TRh6S2g2n-s9{pr|6=r4A5}~uWGXUBA;vn!l=$cp#xM$IM7OsbT=kZeGTh;B^P+4HcO(u"
    "R<6!7rH10<braN<&=y#r_!P?V$s>De$yU~;QD#u5HwAd4q173=(Lk26+0x;|5$Md&dP}6NsJxB_YBEO{W%*behQU%VX~EIV*_7T;"
    "R7v-O5OYN4FSI10CL2YX8?R}jU``IaI8{bA#I(PWTPk}X1r@DOi)$Lfe$p7^n5?~|8=F#Z#v##srRgSiO*B>eQ6~a^)g~UBO+iK$"
    "O#}rbW_`xw1!J7CxHPW3;;s_enm)F(uu<&l?I^uWuQee*TbL$tUf=M9kKnZ7q{+HLF3WxeKc8uqn%=ppD+$=|-2`|lIb4F^4s4Y}"
    "7IMw?_Aj$e0hbY(|E&SotF-Q&Hewm;wH?03f$D*b2_<49SLKaBYfu>GCtu-c$j!opd3A{1F<9Wd$wq|+7c3%3op$|7)s{a^GY&Tt"
    "L9)ONYhfauG;ODqBSW&){YP_CiW&DoqtEZQ9*rlqdIZo+aT{|(3><yX+wMKy&Kd_c#qTU#Lpwd=g!$PISgiQy3alN%Gh6<DguUI8"
    ";@F$+Ckh0a)!j1_zC!^@P$48*5}8RJ`#$Wkw>|T>V|?O>9bv~lEBn5@p5OB>0oA>?PpYdcNf6Rn?|MI;4}<;`9u}QD9<9Sd_zyhF"
    "F)nx0!_j!o&ddGawoY4JED%_?4;F-vlEq=)(j#JhCAfDJ4kKxoo=tH~t4xOR#JH{QcN^`2z*q?CcX6!FT9SAo${_AC`Z#^C<F-6-"
    "SM4mfU4^=5F*{S6uHlk>iIn05(0#8{L1hP0mog%*{nyuY+~ZB~M=)f%Y4M93@4PCd;T=ZHtu~l$SIS#SFH>1KRraJEb`PiEU0N1n"
    "sOsHDG>yILMz841H@rekODlNqZ}r4wg;AqfeC5*kQjKHuEv&q{8mvTe6=bn^G}b8b8_1&G*lrB7E%tBZvVHZ7-}`Jqp}U!%`s#L>"
    "7QblAT833Eer!K#E8MRKn<!}YODlwPQBpgV)X$YO{Eo$EIv^yKp8o#xf7K6Oe*Qz5dUy~@9jCaf@8ugx5B09nN<6tQf%iV-z#|#j"
    "T)7+BFaQJ>_|nnjzup0VYlq}0wWtvkHxXH@&OElIO8+2Xzu|x+BKLb8C>Kay>3r*haU=|Q)paR^soAd1%zD_f>dFBvp*(l^X9SST"
    "8~D{8%gq^4kiyLrmWAmuJPi|DP=7;D{VYI*iZ*`nRatX)O-oRX$lqD@H+AD*G8`dv+Hj9-Y&<yLy=0Ku9UkOS)A73NEeh~r(VFs<"
    "_B3^1f5rlZljfoeF0bud(4|}E(;XMI8O|8Se#YmiHD2qSeXmC4%qfU|+*{1|SOop?f;uFTU}a@|2X01HEikqvyx!$i%^&htWfrr6"
    "^&Mg@Dm=0h>G{K+e*!@)L#ZqCaR#SV(;eL8l(Py~>dl8RdN?gV`0`mNq<9ci=fJq(hW1{~TL~yCXt1Somr#_dx18Aho3PW?Y-t5K"
    "toH5^X-Kl>N6KdN@%Y+4J;G-X#ey;=+gm7{dJ1lN#}thx3$U0%KOd%Z>PWTgp8dW$de+ryd;^qsK)zvZJt{kqsnASEyCneFP%qw7"
    "(wvF_F$+D%M5w8|kV@36%;kUD{Gq?06JGg(z>{?rM^{3LMrBrY9?*Bn%=MJbs^Na*kk_Csy=@l&*Ud*yy9B6}oHTM8LXQ15#TdK="
    "oQf-rgG_cef0>IU^`u1Dd9+Xz&Rs*FD?Z>cJzrZ#s`Y5K+x<6ppT>|n*ny`|(jLy0m-W0bsnvySo}?Q0Da;wnr0163s#Te&bj1QY"
    "x4h*b=ifJ7!NkQw-F>K3Dx*65Wr@ua$tZzt>h9sx$?xZz2{$!#r|W#&J*r1*`u1d|)Yk!2Th<t<EImTeG_cR$lf~+|*9$5-<||x%"
    "*)qK)eUxe`Ua6`v(Q?^u+h=uW7?SQ39qmuQJRE53o{V0s473cQm0GZ>+s-gkHFTCFJEn~GYdajpWL$nQ_WSdSg3DczL1RsOERZK2"
    "e9q^*<uW;qQn0KTh2DiI9tvV)0Sz@39k|#?Ji0~atj^-rzoy0as0yX?D7M24Ac5W^hr5*hDi2?#sM<v#eBQR!&W);Kc?61?%_AP7"
    "+;z{jA82)x>MVYBC^PBt7KEv4czzV7*2adh@YERiCv3_ipgSmq`q?%e3|CwPAJf#x1=2a+*IV+4_TiEreYMhWZnw3)xc7r^-PKQg"
    "kc;c0)X<iVa=2yHQ8X_($NQ~JZHLA0jew=KbbEHYX7ODFIVYHFC73sHDuv$tO-uM9O!{oA_3~9)DMwC7ZaAR(|Cinkh}x>XL@B&t"
    "V!axyl{tsh5<LEF26P?o_c$H?v~FaawUbD{$2{&H7wi4gj+`Suq;=i<_U5po#t|;#?fn505Hi{{?FR**^Y$UJFZ;*#h=CR|=+TBv"
    "X^4`6tFzS6T{Sk|9^>y3TEHBb9~>E8)LQhhYnzfwe)g9fOG@kXODfp$MY)h;42hI!>rQ@)za+ouS=C)CgNxsl&iu2zSc*Snr@hf("
    "`W<M|D4oKu$Q=5MIxROb)u(5!g$hL_oVsZ3r`+5G*n0$0payQMzlq<GJwnP6EniFVDYMHq$|3W(Jm4^}+O@dM4hG-<?QlPnIGN4Z"
    "N8^_ltpwonun)+6+h4Nx%=nA3-O5O<5M;^y<38{?Wr!e1$T1dH#k@NfOuC<c=yv?`wD^}%1}PkV5q9YPREMX&yiRo5KM!7m%l<}d"
    "<rZ?48g<_YXpJQBrB4>p%&9&<(`@vSS-K%%^sgk=x9*SAs_W_}oiZd(&0#ZlkUAg(^wU2ZJ7<{3WSFCP4Jf3f!nIO;^W8Y4bnc6~"
    "_YwVX3!@bh$?sETH=^7dHUu>uHe}ub*XyT@^gRdWa0yFNNo1Q9)nv<T861JIks5wwsE)ZPe3iz6@C^0Rx(2GLmi$mP=Rz*h?3pvo"
    "5W0SVQd@#SH%nO7Gb_H^-`ePj)f2M6itIvE(&Vux>gq;UX=Bk}yo^^Gp3}#1binK9_ds<@9GChcRoD*LearZJ)$DJO+f`>NY5-PS"
    "royAKHV<Gk5z3=*TI2HDrn0S}(=MM2mVzSI<w#xg-S6^(sI8hZ>g<S?XAcUfd72_#fxcfk5SLwj@oBicSP)yLuYAWk6sF}~A-wr*"
    "tobU)M`yY0<*;>90uJ~BKvMm^bmMeHsfui{m0dMGHjk@*U%P#sG3e6a*Ey7S4R3kpPyB8gMrj^SDWzi(Fb14U?Dk!Ls%}L7S>>8="
    "5-%!LU!*h5y|-lUD&0RxsODJlOWQD&eq?O2r0;v(s6e{bw+ApBkY0FSZ6>~~SfsZz;$e)}SoxotP~Fkhp79r&u+7uKF$O#VY%~t4"
    "&q_1<H~j=vRqsVGY-*~cf03Z|auBXxNG;%XTlS;-a$k$ZpGenaWtnBx7;GO|zklb*J{y+&#jyQu*`?=^lN3NTtF9rHw0F1Rv%{l*"
    "cR>TzPiI+Mkwyjo;+5u$8S2bUMtPP?kLA<lvNlH9Y=<hNPmn*aRFM}e!<#tgKUJAqBjb{l%urIe_XHO_{qmA$PN8?4Hv3siFv^K_"
    "7_tX`Pc`p*I(XaK7Cz|;@Bk$NVX9n+-%4@-{6n#Bo|~l=fzD$g9@Y#pn9nKfik1gpAJvoxmYs8lz1_01P?(vGR&ko;sFWLWMy>7<"
    "%QFw$Fw&WO#1DG;QJHG7bxqWwz)Ljt05G6bZGZ=tEWX1Gu@#!LKU5u)-v8%+P<??t5K4XfFooVK+ISdYB$O*NS{Z+Xxg&6^tWBv0"
    "8a=uL>1mz%&~sU`LWB`ZNBGCFx2Tp#7=n!mO+rg{S#P@r$sj$plU{a=A>59}lI06Z08MibWHrsqE5Y?mYr4)#bUG{~*HDoZ2*n|("
    "Iq7y){;R%@874T5$kar?f}~Py*B(PxY_?!MsxCWapDJMZNbZWO@)C{<9R*v)f&zUI(n9o-5M`kkQQt^sRbw6D=*}>Nvg<ke4^6x8"
    "L&&>Ef;wu=)3vSqPO4;qGXfG@8=h}aexX>m_oB<gbnPhmb=gr|3*%7vSrtOKz;)lat*}&GzfRxHlbVr!gXTJ8HpK3t3i42@3b<iw"
    "N31fwEoEfSS6t`WDpJ7d&<?D0VLAEb5bPwXL5Lx%=}TG9-t6|74$*rw60$?9kE2#-#<w4?=r(8twJbNmmQg7sQ@u>Tf=C(Sm5BN&"
    ")3nAydT{VEXsK&LO+I%LGDml-xzufC?Xy&EzfAq8Ht3a(>Xd5Wb-%k!w4FC{89v{nY`eMi4GHaUljw7T5nM&IM%XMJ4;5_hE=Q0d"
    "eer!C`v}_8l>qP~ldV{k;*0hl9n*yrEwxkiU8g52<hwZpaTH$oS;EmN{;Dp$q)oAR|J22;u{gPWHS{s901-=vLqAzTxxC~$jfur{"
    "FRg^>Q|7Y;LyW<f1P98GXY5xqRVl3>fQCrOaM01#%MY9@)E62Igx)tAB=*eH+9wLg8fh&}4nCMzUJX^~EtVpwFL|1&hrT=39$$YW"
    "#T;|T)%1l5KY{c?)zA={uC=twXJV)OhgzVg^nBBEGU`b4A%`47#d)?}F-?1Lq(1l7X17zxjNQ69JsC0;vI+ct%FPve^(VNdJtKJO"
    "8xR2?;+piHPD%1PWt3!SPUFBigE@tW8PnJu6EPM|TBa?tRcZLI`xcs;B>g7Oy+jxG_^Z4zmk`oX0?P3ds5p8Q7y+hS;D<dwNQn9_"
    "I{RzGlzJ)Z>XDS=;ttG_COY;kUjX1#bIVpHz1TJmT9698yFs$hZ$0)7>L!Nx*|Z3Q7J;brd+EC?RebK{XjIl)Tr-B^By2zbgOB?5"
    "XOW(B3VkWboWzJI9Q@jhl;1L!w|Gbf$iumpm`o#Rkq58$jLbBjv9K^sx$|4@XIw%#y2q{=Qw-66o8~#Xy0?E`n{6K+Hae^^bwlJR"
    "j&srO>lyN<HLpfw^r3v;#d95xfxmg|g#Mu^obY}tk!WI@*dn=iV|>?Cv#SZk>2lZWxDHMKZIy8oY{3y{6ZUG^GLg_VU37X@Ze8j7"
    "9;+`kt)9lmUJu~TsxBHJ>o03;Nkk&Fc)|ZQ**Q!>rK^L1DJltLmj9L$&N9qsbV#!fE@){Ehy+_+$ol1KDyAa>T_@zV9y)adl66~U"
    "$75!7J$}r^i;WZ!!g$z$*T9N&*hQqfEtl^RP%u{Yfj(UR{8vAUc$DhJz!+c{lL@#xB!|)({DND0NCgFol|`I#dL+ZHzD#(PT=J1I"
    "&gO6vo#dD+TST%Q7f-sV#RjE@@qtUYvtcA5VcjxS1k+MInIbMfCji93oN#JT0JRZD?QCvVTf}5!sO>6Q%jr3l0EnL|9InGMBh|}A"
    "Ce)_fL6sUGT{f|~NX&|GUAFe}s=N7#T+)Mn0lBcz)vJtL0)UEGb$3W!8{V<)rvRsa7vCT#V!tWfxwaEkeF;vz4v`0`1++9!^$SN)"
    "S7j5UO?hn?_^;y_d>t9rYrt{7j+x>OeAklqGc{s)69Gvp=vaT=S|2FNpVDG4oB-*JG`_v0MIn6bi#xEYSf{iHmMQ)z1Aj*`wR_TU"
    "@Tsv)7jZH-6o<02L6{1&sM90BI>NUfltvyaz0+}~4l(-^$BPo=5P|?#lKgS!P5O;}ilAi=tvT|t46zO2#x;7^jo%G)DMkv>UEGtA"
    "vG%Lcq}TJkrJ(%Z^2G@M%QZ`7dXptrRVYb70Bf+ia<bG4GhoLpd!Y=C+~65QYjQ56d+nR>ZC^EKgpaJ5qd5P04f0tf{m^d;z$sT^"
    "FYMG%vG?_;6l~;V>ghHqQs{R7{P&I{yc4J(q<gC2)=%?9J47ti09iYAU<w3-P<+vYrQ?-9Jz79We3E*>f{W@B-mWKY9IQj61aTyD"
    "@4K6<c@P&!OBSgnogzo%p*C)iy-a8#(9%gafHA+iFlpHiTO^~HE?8e`HNda4hEOWxNMO{}i+X4^1<&kM3BRv1L__js4<Y<QA5a+T"
    "irlZy0$MWGD5ZUj77PN&u`9m=lMuoqo%0veyX|x;g}A-P*L}+zA5%cZ24N=jx?Zno>k1Cgxk?MaL(bcT!Cu0lDUIq~Xx1O;R)0=T"
    "j0>sth>1jUTtQb+VinyLGc(GgohPpba;(!Y{`^lG_iCM_pw6i^NTHsIU<%c`(LuB=(YistLmBpzlGF6eBoA~=zbAY`BaCE${5AeR"
    "rGU#6q`sNz5?tYeq!QVCu--Oaf~jf|wQzz^eXK3@P)^52^6<?y`z0B3_HC*@Lc}B8u2K2maIxE#^nz%=?Q`etC9pV01&gfW<-0QL"
    "MxccUlm1#g6(t$AQ`(cq#p>c0sqVwjT*s*8R(l`U&u9LxR^{`#uhj8qO$>ozOvHZG2`MdiG%n))7qXH|N8D=-=KdwRYOi%h7t<-K"
    "i2WjG3Cs62zb2!sH~ko%n9uBli$)QD(>Qt<fncHm*&!YK<E07S5~$o!ne7z7I#fxOpgt&LEvIRgtOk-`MWyNJ!Mk&^8+L})*P>#i"
    "MZ7nbKKvg<cT&}rb)!~3YBvXyWU+h%t1LSQIg=pVw0Cbvlf$drk3Am$e&e)_;SYFPbswaeL1ZqaCMsd`?hxI`3W%o`w5$^mU#zP="
    "2IuL1Lb+NUggybc1K>rB-Pe!?W8<W^!tQ69!q10veD)0QLqr}O)K$kz>D~8jqtK`nPJ`^xx>H9d^*gMcb&0o3EbgtLbZjylwvjf1"
    "7VSr9zVxAXmcAwxxBTUd=<2{IDB#dbyR?-*;Kn1{2$^(XR4#{}jh$pW&+67NGuC}*Mx(5?oIE~9PG)8AuB;}f_->pK-csR29IV{w"
    "uUuL;^J<SZAI4q!ekq$7!~+yAH}v1?K!)me&5{txX*x>HM?b$o;P7SIgG2BVGIF05t0$vjYha|Z>V!pbAwuLq$i?D5iw{i1>T2F("
    "g*V4<x4ELS2!|TKkI2)EIhC+E%;!G({X_LIJ9EntsK#et6TZ;^3MtMOo2sRHn5<?uV-QD}J#Xj!q;lfjU3#*#b;HRbko#FGvqLcB"
    "19t+MH7zWax!i)9Tc%sL^}Q<|@11~kEp7Yg*3K<^O?Y(I?@EGEfP*R#Np;Vz$n*>`Onz4bYRW+WI}mQfkD%_%vqOE-&hN8@`A|G!"
    "g)V667UZ|myd5v|gP*V5Ia#xn%<ZJ*BTU-jFULcX!?_~E(AdLqZM&g71$b@kfvL%ekRUY@%$j&>DZd8e*=ikml5M*jcd}QP>5kcW"
    "P<1&=(xpJkMliR==CtKyf(64D)NRnW4jmF#Sn@OCkb24Z-CUZk>a^Izf>%zGGN25@A7kh;KRu=y58m?J^e3}=N}@ZkW>`F;<jTN0"
    "kj<{A{<GOZQqY!>BHIHRpgiX%O4nD^qD;PdBB_kA&2A4{(z+{7VC7h>iu`=-n3F92*e`z9XZ(?_;-5!4cYnk88a!u*3-Z*tiOs*("
    "7hYWj5y(K4<+X(yg+Rb+@P*L_ve(N4I>%LPu^J+0XhNe&$Qu3$QHaOy$>XmFlQj#zC+yi6%C6<ByFAdvEvH~CswP<-uDB_;;l6rN"
    "7RvA7BYbat1aB!byr0x;{6$o?T#WnMH9L}iBPkq~pBL2OmMwGUr4#bgrA2*&!T$Evv{Ozh(qUJ5+5HVPLkS5j&-Q`r^SCyJCb=^h"
    "v`16UW$iW9eOtBSo`3!wunP37c{|%~sv4+gbNFHOxd>X>Z{u^T_<GJkiIE`B*8bFW_)iNx6ObfJ*Ug8;4&I8vi3CcwCH-CnAYJZ;"
    "_|~!U|Ckk>Hea*1kT^cLQ-Ve=P+QSxxo2voscnZ$qMV^Z&TS{vxxw@031GA?`3jx<42(e~7N^^}8UT>Gne+FW805c!sYWZOHhE`|"
    "jJd|HJc$*dDp!abm?s-cgwiuvqNZ=`^lu)kI}DP%tgg)z4P*`EflROHpe+6}3KIJD7i!EC7!?^;>#E<wM;y?3d#RXr>M%(q^)W#R"
    "vUBvB71t(W{~Xb|bDR5#WLrWRUc5-FA)QNA0Pyyd)sz6YMf~FHIO{myQPM0~U8nk{SFZt`EN$MU;D^PEpW{b9IRpUYIx>_!pNMk`"
    "gXBy4)pUIvU>%A>oW<V<6DTUN`_flyqR|l{J}u1Ob>sfYD1D)n_}b}zzNag@E06-1HjtZQO?WxL%G_CIU@M1$U(S<!eh4<lIiYDF"
    "r&xdpp2;Zb)%RRLp|}W;M$Jg~)e8O(2(Wn_r)meV>Pz;rDEAJ*!<<17MD8E1#N@k5yXR}5+JjZH*!Y9ua-y`-TK|5_iAoT)o{qC$"
    "mms7Ul|M=&2nN8x7T=@N*Vv(0SM!I(dS{3j>wPu;azEqjuCl2jx+YpF!c_eHhh0)+gY<|x9;{Y65=vh>$9wL_uTfQKB{48``L2Ks"
    "YVh}Q0wK>v=^3Lvvg$A1WxptaETs}+(wBOCoW)L>ox&do)+rla{`|*axmMwdB{In!bRwHV!r>ZOBD#JaOvsu+#-nLJYU;a?)apx^"
    "KgSJy3?1Cy96y?e`0^lWk#mqZoLTOc#!iLk<ZITvi_}zRkiUHAbmXvU?3%f0ty%h-%h%Va@W0=G>BY{GYkU}&sWMb$6ip2Eevid{"
    "D`uwHch3)oOO<zl&)^3DjtL1KXgwvN;812g!L^qKn1;3$TSZ?z-O?I>RP2}Mqc@!%@Acw74A}tdNs%40%Rj3yZJu{$Q6AFSPy45o"
    "vCNO_zG2W;$|amB=%BH!NMacO@HjVMXLwUli@Hj1^WRjG6~CwQ<I?{ff$k5{Jcmj>=oV${x*HXa*1g_GelkN1#HcO)g{9mx{QVbH"
    "{szHY^?UCX!YqWp$ra64h0FPv(Obv(zMH`cdPoS=)tN+@hrbtPXVa1khSI;Ve&-@IU#GA>C6)rGoE=J@LR;C5@af*`{88EH5`&4&"
    "6YZWD1gi47tv&CFgK4?1a&Fmo50F-uy(-YOEpw5!xEE=l1TF}9rcJ7;*48YtZ=ZU!=YA`>{9D(Li^a{QY%0WTJS7#h;vop7thxU{"
    "FMXGec{PA7reud}{q%AP*boZw_Jh?(VtMS_`fl+iYYG99sX-?X93377>0o;<&%N@eW!fdExrBuK61zI20IPkv7!DP=QD9eyVF@0J"
    "_J_m1ofcLzL6ZGmkH#B~lJde=>g`8*W%c9de?DEsd(mZP4X<y59U)>qK?}9hy_u?zQACDt@g*M*)$dK++7=^4LCqir_+QPocClYu"
    "CM@1t0;Q5^L;UaCm&P<{OBQc73@8kj3dc8k?2;m}jo6U(WD1WmvT5vFkMwG@2rbkTQ&C*hR-HPYy-ZI%h|J~z9)$>es(+Oq3of;3"
    "vyZr~3%XZ2#}n$AW&PBxyld%D&h(%S^bAiDxlix(rG8B~KP@#PVO*D)DGML=)=JzlNutiFWfj?<W*qfuCjw2%+fn|*<B(+|8|-XH"
    "eXd4(W6462ytNX_a@~^XitIIIyt1v=QXunrFvXxAkg5s`%Q!m$r-Ru&JL!qaLi&`|rd#VZPSHTgvvpN3N>E;{F1UeTqduw+BGKO)"
    "1b>ynpYtx5yo~JdW#x{ve%jjVYo3cRs^1;u+cE>R$e;=3=;NSy%)lmnQwnH_^>dV1LuV6gpX_VAMs=eEG#OTq$GQ$d01aCsYfyAd"
    "k8+ZFCrRBp3w9t^1T}WKuj_Z)y^j`>snn{pJAsb1w6U`+hvse#dq6+4IFKTQK)CPCn31zJz9%RFDG6G30!j@w_FEZb{uZ$i+uKIB"
    "t}=~qE*LDGI3a*;ks%}LGI$-^6&1RB0~>@g*9*=XiW(50U3IKeCb~k%-@Vf%iH`=HVbtexkb1Uu<hK#;TaCE`3@30Ug<)O7BF-MS"
    "m}?$qcX}nJ_jcV#-+Y_SQf=<j!Wi5x+c~eX7O`E!hGu#r#$ns5jjY~$7`YC%N=G~Xt@@OLZL1BYUi@Le@!~tpWW1yWPAzejN9_nI"
    "Ng2EmyLHwwj1S)ixiG1@tcOEe`)1K64e3&b(1q5uI)duzTMAt&8J}w6<Gb{A_ja&uwz1X~Urs%AlQ-qv2q#DAOSz|StNmRhVFb}_"
    "n`tUT>jC3*JdTmv<0WoYu0^R|FIz8M3<rhL0g)DoR#*h>V;Hjjz+w8FWo>Vs^B~ft3jZ$AmE}Gsi!;Vp_pJt4DNt_%(6thJL@T||"
    "&9Bvw)4sV>0tE`xAbWPgeaKR&Ll!3LuIcu(ujW);S(T^2MXqfM*$k(6ZV=~~xfj;7R;xszL!scfz%M);Kvv;g?4vre?{(|<O>5mx"
    "s*DJ%mtH(l%!a<g`I!Jab3WB{`%&3!ljf%n{4qNYA2l*jclEyhr>UR4K+Cu0fnqHE!|c!=f<)_Erde4aAB@;ky}iYFVfdw;guR_)"
    "Fr){iHDR3pY~(mjvx3^bm}S7As7V0ppfSBp1E#{p#H12J*-Q#s-~UoNNa*qJD~imIb}4In!1895KJ+=$Q}elTL_tO797xWNAl{(E"
    "*+6vp^FP|GC+l(oL%Ln@Bz2-dw5{BfS@pO3E!m;YM$2cG90^I1iJ2c)yOO`PpaEHLgoajS55Ti^AL^iHOaJ7G0VQ^B{z%3})>>NU"
    "7Nh(aEjF57*3MP%$_#YSB|_kYvKLA2DTJiS2h}{=N9Sx0M9-80mg~xmX+eK01oP5o4ew0NWgoPut*nX((bghgju3VeF!)D9b>YPX"
    "&MqYZ`|{`vkxKwsulyoqbFSdS1W7v8>7FU1m5sD#sx{vFenNqG!#-WrwjTvSvVwvt)pOO|Utple>^yv_EniA%`)9f_$Hg6+y=?>@"
    "5SUiNO}9{H!Uzye!(#PAPe=jh+}I^58+2;+wXK0xYiw@|2Z}9DN;ZUUGtn@h+&U*Uz?3QgCJ1R;k=Vc0QwVyfMVnF-&`j&b563>O"
    "IoZO@Jmnj{<`lvdqwztsqBs*SXHrsowXx07xKz9lM>{LVePj$Sy@L<NSCyfSSgsm3zU{+UWuS3$j4-L3wT@b&vfC7BUK<YR&5Q6R"
    "pLAL>WwcbH%$%$@v$`R2*Hvh-W5M7f*`Gg#FA`AMF{cUVS*5U#d^6ybl4tx=H*Iz0Z`mdL&ugVybY#>JfPo5M%Jo%=#iBeNnK?6z"
    "o%qrc>Tad{88@ME4VS*=KAS4IT(F&d3gxRSMsO#G>s@v63KhO)AAP1(SW2-hZ~&Ve9A*n!d)H`qlOEKc>Vht14&d;6tG1FBmN9Xa"
    "%^Adk*m?nuAw{Ojqjlh@s6R>+Zba*A^?#N$>8hvdg_giW1yhbGN~v+PBNPUxHL#J_oMekhBozBBF{ASUZgE;qvLdu+ZC_YrQXW~#"
    "-;6a896i!^9ja?@g|hEKKUSw)(RaVJ%cIM4Hw4Bx#5SCbS~Xc~#rD=!XNxE2Cju)~luDG)0X3pRrikUH9!($fG{<=U7e^--EING!"
    "I9qbzIv(T+jx=&**C2Mk5-ljT$Jn3e`e>V7>wH)Hxdh={56vd0kE2I4qg8Luewj@HB1uQ6`B951Bv_?40px^W-B~E5%g*rtAg;uB"
    "^Fx$v)cH2g=bZ1Zt+0n!=Q<*;*rltLK)>WFG89(h(4lIV5I!4m#5B0BRX#u!BC$;AZQ9;m1<v#!g6%ZavkBAeEkIYv&Al9FDYsMy"
    "_G-0o=SQ~|aN@R+?dUOoV?LMkAHi_L!!qy_J=*1`%vKiP-fe19z@!+7)Wb;JfdfQu3G}6;IOb`yz_EA1>xqxK6R$_Rj9v$~Z3`(3"
    "&I3$PPF8ecNL1j(TUqh_gKA5s%Z@E_s^^qc#&nub2R<o#oew(m^yt5R7Pv}es%3A@&QK1IQ%NV;!Zz!~<3b;G=%W>bzdi1hsul@4"
    "dy(a#X1CdgO=sCY<KLlfz_mzUck%7#zg5WWgr(c;tNLK;TEIBXwyx3oxpO$NF_W7_z_Q!w{`&zHX|holr+WMFKA1wmOAU<5of>+2"
    "fZNHSDLh|O!t=}Z;k5E2d?J>acakk%rf{AO>()J&Tt}Ob=QDT!n)iQLGun}iifiul$o}GBo%EFnRXk+R-%AmBm*b<h^Cr)+wJYa_"
    "=2UQ;Y_|3O0kn{{245Ip*3#*=@XO70#^8ZZe%VG#;``mQcA(FuKwV4n;tS@BR)<=|iUbw70{s~*E0J{6ykMgvvfAX{jSUTr!?UN+"
    "THA=`$W16Ve0yt)q=*#LX2^`E4fN=rz=VOax2okL4;a+PFBMxv-4h*Kil28oGxbtZX}`N(=qr{e^OXI&Fu3pb9xg1x=i2H<3s+H|"
    "T&8vg^w#IoCNP1p)kzPc-j$B}>zIpm1PQz&Pi}}9y{UB5dPgda@O2Ku&Xm&8AJC7vXs4SBL?#qhZXq&jw<?w9`+8>fM_nHKYsvr-"
    "7{KgKx&Uu_fjT`=`if~OB~35AhXy$yQhl1MWAMSGtj3|cCpFF{iM3V9jSW-VVMU9><lJx4+m)nb7Gv0QP99wl`ORk^vr832s(9;V"
    "tz2};(Q46bj$|RH;kl``D;>X=jG8jmYZER+@{zn#r&ky2H-GA6>pyC4=_%Lxs_xSbXe{pH<}K&qFmr#DS-KrZW&U9+D*Jb-$GIBA"
    "Hx%d0;-O{A?Xct{dz%rV6G7#@wuFUURApjVTCh}xV}AJWSrt{`c3z@dj{{yAlb35Bcy-+_EI~y|Nyo#B?OEws7I#Lxrk7yJCZ@B~"
    "ZShQpx9rZD>IQ_r_-IYA=Tzj?JHgMFSI%>V$ej@-7nu@fm~x6w*TDkx2l-I1RLJ@6@?;vICo~fDs<y3+9+l2tb<~vO=fBml@I7Z&"
    "Ej%8tQ50FtLA9zutDm{L>FxAh@4&jXXvmltr!d_N;gacSrDVti8JW=#o|TEqrst%L=Vq~RD8r=4Y9m~7DcN$1w$2rHCVUgoJC#DO"
    "{zyHK9T~b#?1MPLU$(Mu$?8`)$1CfiX<@`EV(=-5Oi=;GcN2^^WeAN2S{ly+X!iD2KJxzq46rn&CIMSY7(H{VY^bKO@YB!#2x7N-"
    "rpimJ5D<L%(kW9dUXQ(kY|y^p>|t_@0boNw_i-~x@qA@{H@)${rYhjeqKmT`l$Kw5cB?Ps-Y?j_OGPnCvrSL9PhmYgLmEzi-h$Nn"
    "7peNFXh6EK6!B1*A5Xp<p2k7t7?`p-<4xIpy7a-^MX5{f0!0;|!9&;QYTVcrg2WCAZx1C(M~~!F1qmwOTDc{ZjDio=Hu-&|%r*UO"
    "w^JME(12{pvLEMwLswGhvoDJ!76Zy$yOG<FDr@+fd4e=kD5)*+oA!8&F^c>{rZ8CpWRfcTwG9{fcLa73b*7V4lvkq^cGmcCoI*Mt"
    "YpPo|K4e?1u&#QNuG7j`V{-Lw%z$yQB=$ipv&c;EWmoUB1@`VZXo$6vF>5(yf25RINbYSG_?><3oa`Q(n>I`e8=6Qt?CB@RFbkCA"
    "_>>KM@_6Uv-jGrTuxy(*bzVfS>N7Ji_d~5@=+Rc~hZiHTt0qHgm+S1kE*#s6_(-h-jpI$iddk^rLK||`9Ck}uBS<(6E{NXh4@KG|"
    "{Y3Q|z_E+M`cYV(e<-l`v4&FJ^~@@UN_BSHw9IS2)G+AmCdexvvhh?VrSq;o<WbSvT{+yP18Md0QXjG?%z%4IHgS^*SNgqgBeE=#"
    "1Zd2^eAi)R*F0s0S3d9U?{fW*#p1Z|%W?)@g;QUOq_bI{UY!a~4As&~fQKgEN-6ktJC1jEGJpPqb><pbUd`jqf)7rUwsQjFxtMNs"
    "+H8Z(%u7b|DeH!GBp_qoRg#BW4)y#xkMF@tDy%49nKGWH%Z4E#d?eardO4K0JaRmXW>B@XiaPO!)JJMYRJdKB#$0$!;T=X$x`^6-"
    "P-2&Kw&FHE-n%l=fxL8^yZX4gPhUb;gx~~|P{2>fS6s6ftt{<<uv&Q~iy3dyg`Hx@MQ^I6C()YK*Dtcl+^F!olsxHESQVaH!yig$"
    "@$58i-NdFS>?r2JZd!v%UqVQpq_1Vly}gbWi%)lWU~*z-^^7=OW8Pttc(mCA<$K>eE3{#Ta0RnCp7SS97iqGfeYTp@Po-?qZ&*z("
    "6K)EWHpdlAp~%&*nuU9mJ+NjJ$!iklW-}e-2wQq+&WKRjwh~9e0kY@dZ-Nq|aXKb@nlIIexEoW8+^1Aj8^i(B%~^%!+Oq4zYg+t#"
    "jynlM;4eYs>#Hm=(B8)g8T%IaJ0AD<EHv(->riAP)b#y|$ge`OK^1Xr1Jjno$L<k2#$E!Vg+eW!Os=b7G%M%VHe14HbcgI*ozSe2"
    "MKY=y_Zhg_wX8XL=9ZX3(=ndryVcL=0~WQ)6=`1&LV5<OOtkxc&>)KJqlwX@l4dn<HCuqYXt+Y>c|~s-r+2cU@<PTym+7QuH4n7i"
    "4!3vb^Wj(LnaU<u*q5A_2CiP7+w;5decmu|t5ZaN2PNO5qTF!8B7USB1;&alLbe2>Ic*22lyzLVFLs{^VX5?N)Fe({{L=5CANOyn"
    "s4f@9m{~x-9v;wzGelDYtF*nRMXra7RRCjam)yj3&jR(^25A&os%rd8CGlS=Gm5+3)-4;jOJgCk4g&IO3+3nnm~*nxZRt7JZGED;"
    "bby+@1!m`-Y?rc*!2lpc&CXEtX!g~xzE&rn-B}#5i_!#wpj|m<2B77-7V8g&koSHKi$qWz3hTYxiaHYoqiR$|acMr`^}ADG{ByXz"
    "rwSc(h|2-G4L)^vD#z<I`@6Uiyooiw?kWivraN>=v6|bQw$4=imR;U{v(5B$GrQx0th$7G%G&Ay1`DukSHJ~Nw><00vbImuB}kY8"
    "9$NfDdELyNg2Q%VdAB)pazM4{Ak_;JY30qO&8pUhsCPRQ20}=xY;ZE<k~o}01W}IPT0h9r+9Rd*Ps?B|9d*A4Z~?g@kLE;rG?-ku"
    "+C!m(A%OC@9g~VLYYTVs2qP|BEA0~xj5?1A^Zc=F+n$xBGN@UkRVa;?QWY5mE!BqEa{BYnW3Cj5VyjPB4ppoflX8YL>kEt_g<pDJ"
    "@JCZh=U_PO1HC2AnvK`*;@s;`lRlY{V9JNN)%Aeb=nW-z1zcDoI`#J23i8fU{`>|ykQSk-Jw-_Ht9@1*0nvY^u+Vc^rg<^w8{^l)"
    "?Y)w$MS6(c7yNaU#Z4Y5ZIC*sW_&ZV2LYG8@n`x@6Dd_a_}bS!;K#Ft%xdl1;W{_h;x1{DBXRMvrim5I(o`w{2I8zxIf`Tz;4($>"
    "JnRgO+B|Fu>-lDPopKl_{y)%t+2<>{X@E!Uzcgsfq?s+yqn)$FR1yx7vUnS=&BTmc^!id0)Ic!l;EPrXsoB|SOuJ8ML|PGN05Sq>"
    "9@7c`HLE`_C^BNS<T647%b|eL7vgmFkdEGC5s;M{Jr>Q&uQIb=f3(I#30}TSr;ACddj>5j@VxcyDS&Kxp1|W!ie5*67S9;J__QAS"
    "(;b0gFo86@HG474skSk~A%?!9;{Zs^!Udyq%#=bYsfPC~T%+yLQfwe9NOjKCA5GjxbOiDcG6Vr_pFL@tv#NQX);M4pUkxrw5BKfO"
    "E<NZm^GI8qWi$ZXs%yRDoUmUIW0>0bUETDwoM`AG;uncn#fV+aeVx5m^U|8^ik+wDvA8rVCmS!y3j(t)t39gMdi_!riFrjeNajis"
    ";u4626IV9dtur}w{jC<m)ci+UP1<8e?)!DHenh2y#7RKp_XdvhYHZGDF<&>hAO%cG8V?odK9#XjV3nR!Phq#slOsHzwPSOZCMxwX"
    "-8@+EFy=GGI3CILL~hQ#tatbM*#NU~U~z|q8S$xPdkR1xrz4fDAL%%QL7&LeH;j_;iyy<z_*;5;xD#vQgiI*j!iD;DYHnBKY=x?i"
    "wCd@u+2?VgW|dTO>NjrdwCBMFNaAS7UFS!lu~b07kVFYGTX`Ef#iI8xel=iSYKwaE-R8pl8#ESiPeJb1qVuGwl5jN-U3%X;PFjPP"
    "3oEr#)f}WIVicLaXmwR=wvFYjvciKoaQ<CIjS*q(e!;v%aMUuzpcJKf)+xU{4!8^dKF*m?N|Y^8EcY)4&kxhl^<Wn1RM(y*RH$n1"
    "Q({|`=nY@BsOJV-JVn%UR;S_@Z!n}+(}B!6FHb*%`%1rDOwb}N|DEH|rOx$hFtscp<i2#MBH2vf=z@zx5=WnQOQ6_ciGd)&vr(Bc"
    "{yhG9NRAH%Q3AUEZe#WI2)Al1X>S>aVskuww+K>>%X`oc{<y0`{m#NH>91fRRupK&*CE(d8L6n;(>0s8c@L_!Qg5iNT%1Lp^*}!q"
    "4zjii=JPSWv0(d5c3#_k>w!ZS%vBHxliN~de_<J35sX!XjWdz6S8oB#e0e24$^Y}IMw*0r$BQ?hHtDT)b$54@?B*TV<Hqxv;o9kF"
    "QW(xSkU&JJV`)CEewq{G`v??CX>bc3&CX+3t&C5T_C3|A&E9%!*2S2(rBM=kh<beKhkFA$cIwQW=1G{4U&C3comY711GJGkE12${"
    "=)&H)IyYmu6v_w>RQ2=~)jThj2N`&bk@CnLW$|4mF3Om~3u$?dGiJ;{C8fj-IR0g46TGF~VRiH<IbQ_}IAk!ugGv*rCi8b`r`fH}"
    "iuxMp-gG~8`?me(JvOI|L}9=Lu{^bQUcgYt)3ZESgCB+V%6;~(Jz|*#uf%y=VXzcJMf61Mxf2b85x_|*WLbuHyv#;B1YZY3`kBI>"
    "CGP^nqfsUtI1|3_1E7XzB{hm1b5Hi;NQaji#U;SrXw<9nQ10nw)OX*Wi|!32oB+dbQs>v6JjsivWW8U|f4qS)YH#;8SA1Q%KYbo7"
    "TXM|o?A*@D?Avn2#*caWimGV;HqE%12i$<OE1@Lr=!tZ4&+q&gfNNViq_@5pPQ_WH2Ze<yfqs5uC4S7asr_DK1Ea51*d87(;l+)<"
    "<6!d^O|d?GRE)KCjSa9lRH6H0<Uflv_jd%kO&8UegRf0OI%CJZ)f+eN!dVG;bj`yEZ%)6TzLIUVQvEEInbnt_Yj}EYH0C2EZUuT`"
    "#_9#vuq|RdVCxDzFI3`cMm<@shBZNv$c%Ztv!FvD0W`Vt7&w$EK`o_ZL0G-*RcM=XhteK(iUf!82=S#`z-aHTah5PykLJG_#5cJ6"
    "`&GB@bW&Z_;H70oejS691l474t^%q?js<j-kv{cftNc65D<T2+Eu-M^SI?*jGyckGA*GP?;NVdh`IRc{Tc!<6&ya)<OCw1OX)pyR"
    "a_Vgz<!+eEtuOs#grK&1q$(kf4QH1J2a#t5Q*DLx^E_w}&}YKxkra`~u2pK|=IYBG;p?;TKw;qlt@gllW3#*ix~w^4YdzJsw>x&{"
    "sk62@WR$?6Zjbgd-&^yMUYTx%PXXk8W^x5Ifk=r{IAH+(Ny5cp5>GPL>=?THl-%PE-LA!}mTFK!e`8J&Y7_M42>qRH&`=XY3pHgZ"
    "szBD4qq>^vCj5C#wL+`FC)+$*(4hl%vx`EC@;l|PAUsx|^@Q5xFl3J?GgCsD<Z;SZ(5%^jm&hbNp{z$b{&h5cCVDzgN5#wWhUnuv"
    "rU_HiGLiWVolPD279m}I-cezI<)~foz;=QLQo$fkt5WX7zI2RXf;75sM@D(9+PB<jSf08Dg^eoxQ`b@Hh|egd*LzSx@yp{202)40"
    "j=4RB5Z)zl2QIKuDp(_0ViWDiOAf&giK$+7hp`zW7r2}52_%Qp`5halDsLP!IL>CII}}4Oi1;gpuf2of?lZb~tXV1m@PaKa+vlO@"
    "`3biO1Y-}%O#93u*MO4kkk@SsQw)QyGXy=;L)Ql>25YX3clRwawLNexqhZeJPV&nGB;LVoVwdOY0C;FD10$^o%}(s}7koMDue-SQ"
    "<ehhjZ&%T|cRwM-jV6qB#CC#RO3R`Xx+utdSz~NT(;Y4zgN28iH9o~a9n>c?^MEXAZ0GUIWIS(fUYA}kGhE;Ef-8)&rM)>&f$_~e"
    ";*KMZ6+vYR7b6|$yG-U3@Bw)JTyJu^kmjtInoE(6Q|86P&Pb(sIxs2102~99D1XysdI_}gIXVg_^Gxn|bu|NxSJ$PVBXj(?x1@_#"
    "sSK>uZrUJc5}{u*mSVJgxX=?SN=Tc}>{4gH*{8Ckx7a!pH36CS^anYlNr=80zH#i=U)m34^at@p7;1NNuI_dC067rlYE2_ffK0$p"
    "P`#z+rV2gF5N_H$gpit@JfX#6G<IpI9LKvEV`DAFC4N>Gg*%GM0d5gGq#lnhyfF&S?duD|w-6;c@lEw9r|NvsjZb;)>*GV3L7ZNt"
    "X|dcaC^#RnDl%rUYq4_gfI?G2?40%9*yl93{rwN7J8iK=ODO>`mDw@gGj}K0-<@6MPMX`*T1kgK#a!PF26wHACy0R?o%th`;+Y|x"
    ";;7!3KDdd^oSG`whZ8+pkt(K)<W4tgZ%<OU-4$pUuDk-g+j(jiscb5$E7Lsf;j?cv#!I{Eg8XSOIqVN~8>LEtIQMWW!Y${*>}O^s"
    "9b6zjc?z$Xmg=dWMLg1@-=zIFR3VF9o~2^Dx@9Dq=;I8qMEBoV&nZ_@3JocQ?lq{+8bq;bbsd4?3wk1q(JVz%UgFmg(oh$hyG+%q"
    "-1H7-EXQ+}$6VdS2iBlNMTvUMDYZEl8Tqq~yW*$5kL12YwqTV``>D8FY1?0v5TQhlGrAw2_+&4Z7*Zcg-G@EA@HdlXzx!qqm!O*T"
    ">1nP+2I4j-t$^-ZJdTk|1<;xKR9CUY4xI;(IH9S{a_ahzw$^fm^(abi9hIwQHC}lhk<duNKt(JTPXg3;q+p*NqqGG3VXru$UE5Z&"
    "0g>FTTj}Wy>6y!qw+=#%A2FJCC4vx71M#&|wwI~y=DsIgt5PG8muOv~AB9a}yO^z*AC-LE^ixLN1Yu=8ATAhk^g6lJT7`%<*8vto"
    "#T8>u3M7aM10GMu>8fqI2Xn+Z4tRg27515uEzNaDYVB41AfrZuN)KMoOAx37ut>?k-fe}f4(%xh-&6gf*9@gyTkbC8MROCSe4my6"
    "1g9JCM)o?4>U;up7L!W17WQR*=zPG$p{e%ywavY2lp5UnZmUBOtjQTRsGJoctFW(+w>^{fS*hg#xb_li)L`3Y`ITpc+sv^HLrCOn"
    "%QN{-mwk69%kSOAp12wA0UC0!z2)$$UsB9b9QJ!UCkKGJ&uo`6vmIoyTY-}Fm_@*TSEPZ9gM087-QV9tj})MX7I+}vEhY0L!>5P+"
    "Nr&D5wc3VdDE-I^b>P_5fNRsu>0todcepsd)+(Y8^|@}kG1Zsp$$bBkls3BgfIyvDO@VEdZR4p2IPcDWf8vB-)hnv2DzF4Dy)Fz-"
    "KSH`!p-_{NqwhoIW3a8i%<N1HwcFwwrY|A<r3#~6e<so8@S*)NYgd&Y4I0J)XaHhV&N7OBgf!Lz^IOP&1B51b2^s-xC4ySensYob"
    "95-E!Zo)v<T^-Xp2B6J!C)uTkJIP!LnW>i^Cq3<zA)ai@4CDj;81yW;8KiZu?fz?@`A(M+>+sfJg<mX|KmV;V9#yV0de(cISMVxM"
    "jOVC;%77sIImu#Hrz2zl%W>arHIy2Q=QJ5-@d$f?NiCvVm(7y)%wP`8G($Xj*;tuY(4y+C2}ODz!`RU6b+xc`kF|h_ZcZWzoSPT("
    "G|;U@D|h@V5xkFv9NKo@qwskub&K2=i(x&;^>v=uyNr-b-AfD-3XBk7DeZs}sCms~FO}(&o)e@$tp-toY=d;6$sab&Ko5-A`tw>D"
    "1tN=&DJ|7wmVzm7QNt{!@FoSS1-}h08dAmPn~*uA$I#5G=DD)hec_zbTv7aBi+0RK_^R(zk*Ud<@xUs_1ra^8{k!#%j?fMI09jvS"
    ">U`}cyJ6dv@MZ(JWhYg8!}vxC&NG4+=b~=sA>JT$6iB%%rX8i|$TFk+1iya6(7|wjPw85J(aCenhIThzqQ4f_#)lXJ`%At4joGr6"
    "<Rwb>Z$JO@V)17--rJeleTv5U+&>AgGO*xULn8XZNe)?lD8eZ1&E_yJj!sf2IIyu07qGj|;eo9QB@7X;jcQ^e0V_1HU#DNpUj-ej"
    "j8H~O)ZUZ;bC<_64sSs&Ebi(QPHR>0o~&}?=On5)`XB=4Ug0(AWO9lxZom{KLWQE-`l!=36|6&mMD6~by<9|rVo$FwQ~21)O$BA0"
    "mpZIx)s9W|ZIyOWlOk`E&K@y_I5ibr_&#p&=K95l(?)n8m2YJe<(*PYz2i=%kR-Hyp_p0HkS+Uk%~xeABhz7Z2rCYXS2}LOJ-jGs"
    "vO{Bf(CNrJM@qgA_dbC$NYB?7_3KlX#z>WdRR{}F1qW%KN?l|FJd3&Jp3h5BK;ph`2P%|HC{xYFjWM<B_wmHcn8dGPt`EsjIt?6p"
    "Sw<UVt}SYS^fjhpgY!T3^~nivGw%AkkDx8`(%EN|yma&Rx>VkN74d47&*?;n$J6^p$w1&jM-X&=A3Cth;TC*+!Ll4>GyppWRMWM&"
    "s90iK0smwLb+Z`Alx0-^>SZ93knH@B=6kI%^JC6}BW6KoS!vV|=#%<s^4{SKuOtZy-m!<C_rVJPY`Uv`lINCC7e-ghubTD^91eYh"
    "V)cc!_hR|;|Ii-FtkwsIqRR7`FHKU7O_;mS#YU%I0Hyn`#~1@$gmmfZBp_A<>T|?*UT4DU)JE6eY%VG0YN0Tx((p4})zaH)vn{?e"
    "a}+@0brQ5kS%PlTM*RtvqLQ!;3TeFmv2U4$M1mzhfQq4of5if+r}X*b9W(>-5>&WF0Rt)*<F}X!tp(2-_X>DQ0A+G)ym%$gccL0q"
    "8wCf|+1aKKy}ASI&T%lXazKlZQRnFZees99jPp3R1j9rv7(s6+W|oeB!NIi0T{QnF6rw!BrA4TFXH{|Uf~!4V?z#pFmzN`L@mWO*"
    "X#3!ii!5JoO36YKnp5qn)@^jWZBl7ZM`L1Z2Wm$%45jpggIm77PTr@-x@#^MBYy)}`08JCp$DD~ELRq<8m#7mZ$#aOxHpZgFXOP?"
    "^(ZzOkgl<#8kWl=8w13*(|13@eHFc7HWM;OxHkp|y6N0$Um?A+9x@sS*9$C-R-;GTmGymoWJy5M;&d=vZ==m7WeTPnajrp9*I;_4"
    "m>Z{pS>z`7EqQXbm|nBq*B`E6Zya#-IgU5Gw%JDL1cc91T7fDQO1}8Fw4Ti!nH75eRBI7^XNeGOCXdpFD2&D_ORyp<Ky7vm+v<w*"
    "WeeymPrBV#>#(>v5@UTAA9;fLiAdr|EuokS17f6^k<vfnehgrhJhnVoMRsV)o`XjX+!_yT`;=9dbz2~aLsv`=m7G|epLLTTn#4_H"
    "2D|(qJXUip*9ca)`cXYt0_vI0ngg>lG(xjQRwsj<AoV*?5#&%~jiFx1GXpU8NWPTVv(`%FQqtNT+3qGYmo`{9M5DF7d9elF&A=9a"
    "9ZR%$&aZEic0&qyG-2|=suP%d`+}BTT4D;MsXR>&=)1g+#@a#*Xamn(?0`IQ<`mzj&>4`;b^pj!-Y`~!j=BB<u&}@5amUaf;CplH"
    "1N8h=g##gJ;pE=!!5g=mZ;wD2br*~BL0(2%<4xVtje0I27%4w7bZ`*_P;Dn%^bbp;o&f5$ZAR9VPX4&FmmWCFVOHLk1G9)zcc?}f"
    "=`Jry3`hjFc2O!L5z(FRv)oWXk2Z4-{V?rctel$Mb@c25IygD71$87gT6fA}Vs3fwxRSy&bU)>I1p#xheD4D+BTi&y!h&^-sK}P^"
    "c`JLGN4Une_O@-tW3cKCSd^Lq@OMhpdaKBCWZSI#rvMhRMG#scAYenx{4;#4i|(ZPB`HM*^Qr=C)Chjrg1*mRa83TYl4Ft>Kki>0"
    ">Wr+mi|U!xGr&TbK3q5+El9TK6dE(^Nwa<}m)2d9aj^;Z+7{YjX|K)fOi=9@TMbnP!7D2Qn;1yB6tsnts=L6ktj7!Dx$B?*P70@E"
    "0(^SJGN#;<mAG4-icHMhcKywD1xKpGy8LNY=h{v-z^V)d*HluSR%O%~6Y3Q;V|0#-M=g&Ryq1`f>BPH2x0KTjk+Ulvt!7Gt7kcG`"
    "DfAXN8>vwIGXoiR)SH$**-ibZW{!3){8Xe0b)H%(2L$+Qz+x;AnI%ffCL<IC;dLMoTC~V&u<zs$qHv_u*VxunJfttYj4<>>U+KT5"
    "H${(WsWOTAySh31+F>8jDUNwF^^p$<GW55f|LIEV{O#xeqCfuKhuycI|JX};J$?HhS0s~Dytj39B*x?OB-^9dF;B|7hrxFLFxv(b"
    "a@UWUm~&_6&`7fpr+s?cA>MW_<(JqD#}l#}_YNW5j<SA6B79|&Mh(cT!A6nI%m<|aPQN$i%nf+F_@=dg6at~w{XV9_L1+RL^ES_|"
    "9>ArCE;L9==aQ$BGVHXYtG&m+X<@vDF6j^*6o%?4tJ|Z3z9A1U)wI(*W~P>Q9FO8{z-rUv{0`+XblWsgWQdMKNOEk=v&l{(?To2b"
    "W9-lj5*S;#&<|#(|7R^ayOhdxTzz}H=C(?U1`_Gj7kpY83J0@+(W)tBP^1P~J666f-F7dlqr1zIKc+HQk9U$LYBNAPhbFmtYoc&D"
    "RUehjcl)7H8mN5L&h<Uah~9JHQLm%s9j_$Ff^AplD(IH!=O;;))>dgbuux3$y*l|lR@N+7b=5&ys=Vp3IafuzkCj!0J=nT=yxfIA"
    "*GesJr!LDkwM*N(Ck>_s#e==MrW42$c2X`_rchO6Tt*aOp_w`$0GLH{qG6rIK5FCIof&tb;1+{y>7UfVF+4+Npjwkye9>e4jFJKZ"
    "WpIi$0H3wEodIX1vkQa&T0$iqDpw*vh*8;F#4PN@iA<#vj&1vd%e}W0rM6a0cOv5pVE+;KR+w_VVFM|EHSAOvBsx4i0y*Ea#@UqO"
    "H;(<^Z^duXTKHXExfc70*CG1@MhDHLRHKIWA=9X9`1yZ!L1KEnyYduv<srCcG{_<gtz^w20Trrde2|BD3Co_02DHgK91Q$V;L1p+"
    "RJM4{5KP6iKa28F{?`4F7pKqI$O587k_Je}DqM;PTKgIqiWnX1l_9rCwZV)9tWMDRj5ZajPKA}FP#6!jk4f-7^FqrmI_(AoZ6<TF"
    "-DMBM!DaB5oHI%Z29M&EmfP}n?Ib6<(}bxBiLrFfF0XJHV_<LS^|q392$(SoWgrN8uUx}HH2n#8KAp%|DcGeia~+2a2v>#a<WWuU"
    "P<Agra;Lh&Hk}@SU0px@MV$`jvCk%Z-Dt?CChsfrOh&s%U@5z+nFcP!C|>?q8K@EDsnES#2VJWFc*gMyx>o>?6AXocw#zBIBUNH9"
    "=|&vQX*UER9!<g6H|k0xM^>u2&>{Kw`JcK2q5#)Z4v;CFQSzOX@))XVd)}R*pi1)oZY^F1C|y{8flQD;3ZeVuvC#lj699Q}wRL8R"
    "w;p!P1WO4%`5_d6JPUHBZ%^B1<YiE9jJjt1TC^+VOSW1bjIN}By_MH-tv^?t6fBOARl)CL@Jvfx3luN9KCi3+4Nx@sCb0|DV(eyq"
    "|2b5yiU+|;lOt~&IQH543K?99;c3RD-qaO}sL;UrLpmEEAtT@Ta?kOoL!B-A^>7Dbo5oi19ay|8NwEXu9XEJPX;1S(I)z+`TpM@i"
    "oLhZjvr*r5%yi(jdz1p(eVxs@x4nUKN~9#fv`&@AH=Asy`1);3Dc5@{VHPQO`uRU@hx$;B>2LokgWqp5^qA72nEv4(>55W@7zVsb"
    "AloKg!O#C~;=3+>{%7TJ3OS3P|M#TlwD|d7$V$>qFAlb%Sllh;MW-*Efh@Dgh?UI_xC0}>d#N>TQU-!@%y@inS_|lJz4I&D&U-I}"
    "$vE&mdSo7jSsBkFoRX?k(XzNpP;|42g)?O@n|idOLUS_rQ=@2vuSB6j%1Ih|Ez{eV#?nvk&MvI#S5GWZskQP?d#kj+H3s8F+vBal"
    "9b-N;bVjtKc~cP@?2=1KZ}eutu7Eh6v?uV}NMBS9uP)p`K^urT;O2GO5~_#5X%=qm?2e{bPMx{jR$obR;0L;HA!$=T8YLf0!gtdr"
    "J0TP+i>(ncNC)?KdSQ$P8`*xyum_FIGMJhg>Gt?|cPIxQ)4Ta2c$&*&U_6WEo>WC2F>zC*iK@d-c{8(5>4j6`-LjS!9Qe-}@Ro;J"
    "7VN~LKs2W|(}vW|P5V6SCvT`Xnde9k?90eIun29B)2LAg-J`<Ykx1`qOT|3lMp@Di6mgeo*RHz#;LKE@+{*s-Has;PwOGj$Nxgq?"
    "buTFsFj*X1QoX~Wa?5-l`RrObQqx&QL%RLzBZk{hV-7Nl9=<9I5v1SOZ9uVJ?1sUhv6!rdnfkl3!PRF>0T7VglH@fM+hPGJ|Lt&p"
    "w<M~m{pHt}#K=z4WD8A19VyWH2h?P(K5xHz3SFofx?i{pH?v59z{?wofvT%cO&Fr^Z<?lQ9$27DD6tk*^QX{|m@K{;-UFzRAC3Ub"
    "%<vMdX>F;lOz0T)y%9VH2}yooQlqolTV)wgS*oiLug+elAfc)d=0Kf&GE*Tm^)m|vvl<OjB*g)z(alg{wsaTX6i!}Is?;B6k6MP>"
    "s1VgX2Q%|~kswpRVh(mz1|rv|2gyU7ThyQ8M3c#BDdYq$WgS(zu!HBiR0dOK$ZFh|-n}TZ*2Aiyu`hi<rSzAE{YheH;qV&?o({8j"
    "$Bjm_-A9Fb%hP*~yY5XM(RY{z<SIr=7Y<WG%g=wsTq!Lz{VmpQR2NLONi38+U$b=QR`GrhlUPdFWH96n0I~d#c;G$YtkD`zF&eSD"
    "3Z1M~UuA=iLEaf{q&{kHrXxphA@^{u-}Kn>x~;R^eObS&8}O&erNUa&mp~RWvhvOpxWYZb6YoQF@lAwasVbFtxm>CkCfHg?4d-C~"
    "s1K-CF`OsXhT8H*lAMJJ{GjcITU;sf&KjYLJ?3VqhKs5`W=SbWotS;EKBUSR+L(vh`)|fQtwRdGhKPY!SmiufN!u_3If4&U$xK=k"
    "<nR|_e(Mv@>NdtE^w8;3_9)aE0HAVIrB~;JP{E^pE1dGGF5hT{H3fU;hZvaYh?pxeEk41S+P9{gZJ~60>c$@x)6}C?n7}<{TS0z&"
    "68htLDpwir0v1`_kn)9-jQJ#DT``A8|K>_+J1H#{2kzt*By<A$sfY@hW>ybYs(xV`odC8g{ZN}oc;?VK(xLE!`#=kX?!Z1E8=X_4"
    "$(6tFa1X)q?Aj?MbZ_)GE}GN>m4EMX!T~;Z4ZjI)ZP12@m+9%>&b7)Hv>(+KkK$`2Q@j*+oj^OS(HywU=R7*PVQ0S8Xs<K)n)Z_i"
    "3z{XIEyAKN>ZP@d(CY0R{qAC8_xi8?K~Q9x*#fS)yZsbEYkszrd9h_<j^@CNP*{z5>K#k<=YJ@b;Pxul5}WGhe;6=WnEhw{rbQTS"
    "nv5DA9N8o??bcqxI$z<Q!Jux)?SK#{<=~Ssf(``z;~Oq+Y9a~}gn?XmG2Agi=ems?Y&~58tNbd^(BImCW1-!`hK)%i2~9V{*pKw4"
    "RU)IRX2GC9ipyg6v@oOCYK`Z)bndXPozT!BG^-gO60j*_tPJCZYjMZ?Sv|Cfb(uMsusn{QC)YEv-cFw&OX^#wY_(3cm0e%b8P~H`"
    "FIh8)6l}_@9H%*Im#y*3Dph-t1SmjU>u|X#J1%y#XvPDRvQ#zqX*1Y->icli$QUKjD9SZht8-FORv-+*1*)4fz9PsV-K;)BAHa=8"
    "*!h;e7a9ToK#dDi3BLTQA_x9I)4%@wH?L4TQs73>H;2yfV#;U{$~$vmBC;%x4}9@u^ANWO$^u9W3e{nRXg88I>QRz*p{IDiD^Hm-"
    "Rsel#x#M7dippD2Uj<^z2e0F0le1_i^+rcNfHZBtGUqB?mOvH!T%%DXG&CZ$vTQNeNv$kB8jj`N)Sp$(?_hSrW)g|AtIrKkSsl}m"
    "oPLuXHWo7fk`l82Ze0AcVrx3{ssrw&O?st7J2k-psk8V^z@wXBUIS+98`(ouOzv^%@h8tDZJw8*ECFp5c&u{uql@1SQX6{3si6qD"
    "m!Lr3bAuP3Dz`h&izz~x?OiGZJXkEp8DIP0ca3{HJymX*V(2*DWsMggv|t<cP9gTB55bDty3NAWDoaO~*@z_tRR=Qlc1&^q@&xS2"
    "=&|hM^hNMZyCIlo;U{F-31ObOvYW+<|KmQgzyK$f!?o$`Y*tQoy2DS0r0Zs<KV@w=Jg$USjPa(sOrA`|!6=QadNO7s{lhyaRvd%*"
    "HU|hoK7*;?#gR2#{=qTJC|&-r*XNfd72eZRKG+^-JZX+pXU9RM{2~5^)KFKLHogM>+*8s}vXv>OZQd1Z1upwogr5X8(%y5M)2~wL"
    "5c~8c8Ed)eWG9N0HcG!)ru3DgPFNAb$+TslOWdCQiVfN_L`<w~C^Fv#dZp-_y=88z_+Djh{&6jPxY!&V!#rM=NSlpQ>ahC_6>$-@"
    "R(tBTHcV%+UhIV-NCyZCp=UwTbu=I5)V*JP`}x1OVR*4Tq|a6tsDF^!?GDxRU~qaE3<8X?N?a<q_fK9Jnh1W{5#wprs5g@@qwJ0D"
    "aN*_XF{4#_m-($iz-fNZ5Bpz83<L>?<^TKNr@yQp8+LC`7-Y%((&K`kmap!n^dy`w)Ky49%3h4HVf)W?dOC`(ED14>8lz<aESLN%"
    "Y$0?<Ke=~x8{U-KUh>sUZ#>pgRcmxW4bup=XUEcG+0vS78@bt}q(mdfDm;;#ZANl~biAD@J0IcV1Me9{7+c_#e47oKf}>iIs_V*g"
    "HcR^n&0BaIO#O3~DqihZG54R8>d}%ynZMQ6>IXT4OD;I&2I=l#)ex;C!OHcGrSq+eIMs3BAdk}9)8P=u(5Z22Yz&GeSK}h*Smg~#"
    ">&L@OGUJl}(dFXS!K_gYIZv@nEY=MiftLuu+=0Zv39%<i(zqPl?<SHu0L<F-?k2urYqz&uQ71%1sy@sNCvLX4`8TcX8d{r<>eum?"
    "GuLp7&_X{ogE~3f7#k9{Q&e*kfc2Y_(_J%FTS))4oTsEt0LKU8y`}xmRicg5h(_HY7dRir(LEqL%eH~~{;HYuI7+X!au6qCXhKRa"
    "s}-RG|A5U}r~JZHoz>uajKeoRtaufmXe7ye5vO>vL?vD&cT<$~r;qf18Xp14uaJ3OAz{Bvm3U#sC%t@SZLZ%^IQ-5i@}I_nUoEnL"
    "nFxQldcVM_o*o$iHcC&|_q&)!=_Q)f^iUsxj|N&>Rcwrl`VprI8ymCVYs~se)UGAz>!WaIvtHS`G^UR$eSfc%Eb-R0=x9IxUBYn("
    "R!u6C#=G|KjAdEv)FT{v=R5Um$(PX!*YPgy>`%wUw_=2*$&=WkX+3D~U#)VpmY>ZJO^R$NnLZM6PX~Z<-`w1-=xt}V65S{_71Rr5"
    "5Sm?~6pm^ak{;CTicOqI{in3)8)Qu{@rZYe7w!G`%5D7hyL*u6n2m+yBJ#ElIsUUG`^;I3(Nu+yOliyZ^dxr2hV(aXnK#+l%_Vdm"
    "+uI_v9yO)EOJpkq2Z~itZPVR#exoIm^LL7sRGZBh<`KuRH@PB^Alo-S8~3W5(M!V4?^AA5)bTe>U3ugX+AC!q6kt-m7Pe<~Ov$tM"
    "CW-?C&p-ks2gPm1>MOH|g@jWfg*d^Cxy5FFb?YkS(CBz{hjeu|VnPdF8g;@<@_@DOjy27FlfBlL<BauAk1_T|VFJjD6f5_R;!)O="
    "2NQa&qo#ZW0{PmYsq7E&9e;?OuMw?)qZDziwQE0H>@hLN1d3hT=B6KHy}5XqBi8Reqk5GDDRa?$@pxlVSrdMejGwX_u!p;OTYFH@"
    "M59~6S0=wuu=XF)G_T!mPwA7&jSiT<n2P57y)RyDve8unoWjV>f?`^+4HO8XQ@RRz{F4M))ZIpDUAL>^d8RF_`PsVXyQPP<Q^OJS"
    "IU0!R?sR<F@^iwN>Zo2)3zuF=gLqPCW6B^mX7oF*UPy7y_bCHKTQIbZ-9&@4BFIdtBG=cmHH`Ld+&d9Jr_)Cww(oX)$%Z6a<OnHe"
    "b0ZHd4|NC`r&xB+Xx8E9!h&|HDP+=Fv^bCr%Bc*bY&d<@=&3_&abto7)W$QilTYl%Uc95qd{6-BI=7{TF=qJv<=Ag6^0~M7Oq($@"
    "4=h~aCUEm)Xn9Hb*Ev!m_q;nNDw^O01k$R>rj*Xh@i%Q!%^j<biA534Gc~;=YW&*hc%v~ixtPVP(FPI^12FPO)6HEC1@bjxhfKA#"
    "<y832s1&*?$=AV>JH=N6|CjHg4{d6DjOu+PC;!1H>tJAIXNbZ1T$8T}b=vHX`m0ieIg6002pHCA9n)TEa@#Vr?xJ2**HjWGl7#Pz"
    "S#3o}ub9`Bm4=#~&#&)IbZxRmp1mI3w1S_yht#nA`F~~O%C~#@y`+W25bqcO(m=Wi?}6C0t(}}vAz3?S{DQMafdSLk2nx>1;~FTX"
    "6zGNU%RO*U`-QhvDif|qeNcBANZ@R>t$37v?{BiI4^OX@t>I1r{BegU5wY_Zfabkg3hg49oXjpF{-D`%<eQDqzH#FNbD-B<7K>wm"
    "DuKMcQGxb@JJ-nb$ToKydL<HeYbxk%3W}>b<k@r!k2f_6r_cs}QzK%lLZ<T4Y~7>KeZhu(VQMSCe)sE5ANXX*qGhD*G#ohZQpPcy"
    "ApQ#;+lQG=Z1Xinh|6&n5)y$ega-%pl9k==d$5V=C+V%vuwsXbv6HL*eI+R0h<@Hn%?-0CqROOmJsulZ6t!ozZB{=FqlMqbkTa9U"
    "HJH*_!(S5o7LNTGn(2WW^g7i}darE&>=goBme26zWz|pwHr=Bnn`(x%0KSTB1e3BEjayS7rz?ON)>@Bo-II|oML$U^oZk9Y{~1j#"
    "OvjEowb6XpN#|)jsCE06GLae)^<6DiqHMbk<dCf#iPp`bv7=nWbaZXBdL5Q9H#Jz)`lS!ug##f4?KbbhE~c*(NXL73ag0WP;XJj7"
    "dbK)+AKVm3k7Zj&Pqd2?HU)>N8ierm=*osSmMpF7z&i_4O(XR-qjd~^lNDk;|C-!e{2{k2b-Ew=o8Ibh-9J>A+o9eaLs(KcjW@a4"
    "=C9~5Blv-qu3ZXu88nQ*Wj4gL3pPvuz_wsAWXm0PilJdE#9@!*P&(1SIAs((ZEw6Lkv<z_X#}5Ttx?#BS~+S`GS2o+7|HU$tVqPL"
    "u*Fprh~=@P5ai6jWkm)|QdZLrQ9G5uls#5EgUt3#CKgSunh~Un;TxVT^>j2V4~XD#Kn`~wgAC*OGV((y=$IZPuC+#*uG}%JY$85+"
    "K-1F21M{Ili*Wt|hN=mvL&84VeURvoXAAz5&<5w2gO|g8w!g3<W>XhgnX9n+MMOcJ#|7AcEuI6+GCZn1%#0xw7?7+@fYI9pw?t6Z"
    "8ZCIQe2Eha(6O>GLoW6e%RGcw2`ng-AdDWZe%b#n@2=WVV=LqLxAwC@TR7~_cQ`z!Ouzo(;Wmd(xE}V?s>vRQa`-C(TcIJ7iN$qm"
    "{MGCz@$(;g8=3*k7q>JWCLkiKcbQEbGTc*yV+lN`b9?8(mR*tJPQF`cM<R*L000zApQD83X2ZV|$eEs0A||P`z2KX1A+@Bz*6zIa"
    "#cJC)#HaT<_t$8g-&vFD8>@*N1J(XyEZX&hM#&A?ji6rWP@u`Nw^m%*98-^5-m;4mkY-Vgun(rW_p0*L1W>qaNxOB^m5Zm`t7{@W"
    "YOb`iYp-A#mpZyrw2U$&*WJ4q(Z0Qzb;jJV2hzV*t6pibQl&jP)<Z+;7rFQct#OaD8j}VkdL`09ugLT^D8Ind^KfnUHrEcT){KQ^"
    "42qeL^2%Pbv~!;mU`zIlxaIEI$)7nnHSVNiT&5=ik5mF}%bj&G+Q<}HOiSCzld5@*|NM6u#W~;WepC^vj@PYl4qKlK=db|_(S|J9"
    "PGja<s(p7%PIeR%_5y6@6RQvdp1w9AkOzEFE;81aOKsOjbp%U$160?2o*yam6hxpa%H8pnHR`+D-76rVijw)CuJyQ2`yIgP7b%R2"
    "2BVqM>hs|tN&iYbJKBO$^*`?(h5RkFvIR#|GW)>wzU*yBt`10BWd7J18PkwW4v(#pA|*xNS6`+EfVTWS8iBYO1GJr`t(t05-%C}i"
    "nqR`!Hbz5T$6wukw9WfyJN24In%|1M7-FvVNE&Q_yE<H|_rA2?8}ttM9)ldv`HhMG*Bz$>Ul8eY=BgL7A8c{<ppR*hTeRr(^0pdg"
    "nF1jJ;){K`x8$kpfr>9n@~j>s$ZCg%nO%WD)CYQREMq2^D+udy+hP_FWN`K5_@(rCjX6h%qRrNtMk;#FXn8iYCQ@N{3N16#A<Q0U"
    "dI|VLJQ^AL=(Zlz>iSNiOl^e8A9Uw)RjlLbEOnvURG(U9=Vm&dS_eF{=(dBToE{LDGyYv_R!ZZXR*7(!l@-oU!rS4be0LwP$d?|d"
    "o-VzD<=%EQb#X^=hDhFfy+a5^TuLCI9e`5-=HS$Ded%j8QZeW?&_u0HAxq-V5`XK%FUU78RMfg$N{S=7{s0(Q9a^Z52f?QHdk!bW"
    "{<;nbOf@hB@zQLYcO8@XDj_?N-l#hWVp%getW2rRDUM_&2E_m=<s3uHWsHm`ZJ#PD0<1kTwkxbq$9isa-M4&;>L!(6>Oyb>cMlp#"
    "Qe`%M1DWw~vlwPgG7az4JXM$N{EI;F>M}l8)Lot!g?Yv=3e-Jbj{O;<3+IEW+7l*h3d($b=jF6J8p0TFy}pG$v7k+N`hzvfzkXr$"
    "YG9i_BJ}p3E@5lmpEt=9f`NK)fW0fiy-W`_r^SO>T&T5eCh*AWwD53o_ZWI)hh-FO43c~1qlxr{j6lCO?k1sxEK!+GT-w(3%)z(1"
    "9z=l7@~z0#T#kk~sAHA(5B#k2gAU2vLM&}(6G)Ar5hAjya?B7&XR00q&SrHp>lP{S+t(qLHpjk=k~DP9P1lxWWp+IX5zurBRGfep"
    "KHmb&Qx#U%*HjBmD3dAz7t43-KtC7rTH82+&b}faMNU34SLPl`jm!%ND_AGD2l4SX6Ly87sSbS?u$NV=^Hsk~6>7874*MsCB@nT-"
    "Y)8R=l%oZ%ff<9nHVtdj_3A0%x6pT>d}Km#0_O3c$DHM`&TO(}Oy||T!cXKCN`qaG(FIYd+=fPBIUPeGmsUZE;x&h&O^#=!2R$~6"
    "vS|ZElW13|qaR;4{2cu+_fJ^6O|e#6_6B88IXN@b)>n0D_Mz_x8U|C<OIq7%75<)YPk(4{JGCMqantVH@rEzetc#_&0lf5j+hdqj"
    "ehfa8I~N6NNsi18#X0^j=~g1jEg7z5)2jQU^Ws?C*}-%(W@+vi{WE*c^7HzOJ*eJe_P^+4kGtGTyr90iKi`Hl!IWv><I#9ECyCT_"
    "AAe(D5|`1WdcDHG1DR`I%^Z8wQ$cazUJp5CwVS8zF$AOel8>z0Ops20K?1yp1bkMrZZmBtREUixnx$|glk)^F%FJ`|XC+d#!X(X#"
    "nMlw*yg0?*N9`Ovw$799kaqHLz$SBQsKL=up1f^xU9hPSI$Jk4{_`ZeJ3}K|=CJPC*F$HtOt-hX+cY;#k!hoA&A9t4&pq*u`-`%p"
    "Ost_Td;L)%R_^|RsM@Uq|M}dQ{1_CDci3Ye$`|Zkj9g!CA2gC48fx>bRhUcaM(@DXUdPQu+g&U|j`O;+^rH|O)UR)<rC~^09>T(X"
    "R?Nj!vmeGvV~Lf<VoUH|D^6|Ix=!lrFQ%0S*v5=c8N{i+b1jz+VhHiRnx@oVj*Y1gLd#h_PjI%5V=SelKP)bKT$pMo4usL@wq#J!"
    "Sv#HdlpZKar_s!ZWX-I=`sEG@e#6_Xh$JfNS*4<!o9F{3i}iDIV>i>y-DR2RfvR*!2NyJQg#t)xL(q*@vnc2wC*IX)ma6BQ>C`^g"
    "nT>8q`K@#c4o#Q46l<L;Zce4xu{1lXA@xa#ZrvO7V`R)((=GBN=1s~MYY*+l5RhN;uyrW^{8tfq+-?`b<77_iQKh+*%G#MG4j~1W"
    "qHEHgx<44lgXvG<I5-?6*qw#3Cq`wdI2bOjI_1qF7+=cy_dt`=?o!Iy?}L<U74KmSIl?X;0^kS%u{kg)IHpXzx?J4qAghz_PWENg"
    "SSrMnH^_IV7oE3`gm=ttMz_MgG^ph08U>kEs*_ie=H2n!?5EKFl3(|9v}t8$TgtU$^41pCErUstirVyr<)>JsP4>OcJi8G)tdW6-"
    "{q@33C6GvG(<|KfUcMEXA3rPhTQk04vv`YXY>=)<sq2mzrqYRNymcUE4XIH@t(&v^THL#6>f5V%>+TiB8oD}k`8B^%y#yB|#PPRP"
    "5c>}i5SCeL$ZS&;^It_spdyl+RydP}3k@Y@X}oQqW%f=8`jll}@<9wU`W-19iIey5NHEP^Py?76=n<9k&H(FmF7%-u$g$bIBJ8-!"
    "#;}JE1w?Tt-mWBES924X=&Woll*&;}CRf976fvt$e|)bkBkQXYg<p@xsonBR;tCR&EH+<-=v%!;plynI5~o#zSiglP&pbi9d1~kj"
    ")DB|*v}ixAw*8*5xc%x^4&tFi1dg61nd?x2qtpO?Q>R0{<PS|5H3Lh9+PTiUIvHm-;PjMUbFHIgRd~y&X{8lxN&K`5_CXI>Tj~`v"
    "2W40%Zxz*7x3F|g0U`F2WWKB#-hY6URnm2K$8wGMxduaYI)-q-#+ubOz_^^g_%XG`3!*~>XkqV;0(pGm(_2^tcy2&DaC%@Hhl7h8"
    "En?`KP0gQV^C?MN;5$a1?LD{HvWC(M-nyQXJz<m13}$_PgokKB+SYTQk@r0@x<>+0Jw!Wi#{k%oC4g6JIgzSQwCAa!Rv(>r4P=;4"
    "rajWaw>u5ZcvSVhwrH3X7mvOY#1oE2>x;t(+^;#Q368+*nERurqeqL_*BtBjqHM?eXu+7_00(vk2$k8&_)I5RvCd#>7mKOb%<_u9"
    "Z->f|0EGAB#2~kynrw?QYgzB_71_%j^`p-nXJT{j*#k3{^_RB$GAk_W#FqNvSN@nUHK0!hSgx9Y8G}(U{68ee*MWaA$4Ko=Q7ogP"
    "G{TP$uRYroZOd#T`6p2B1dm^DEQDeodIRQ;GEFm8U7agQZp&y_fd7*lhTu1byJxsYb!}_QA1PJH0}~RBLyqL7xcf1FX(7bwK3$4O"
    "y@hqg+}|!us8{Qe_aCFe)kh^!1AR`khtCG)3OcALsF~=wLwjIAP*mlfulp<!-zh#{0m!^o^iqn|9h+ZoX>}jNP}^4^`$SLyT-sa8"
    "d|<ff1g-bB2?<1J&BCc=jJch)Jy(KKv?oYGd(lp~<C)JTEp5coK)VI5#sbRAw>Nc?u(Qd;cad70%n=H8)Nf^TOarvLo2P2d*|Bv+"
    "OxFxw_ik1pLqRk2`@-{KGD}J`q>1V5d#&4(vLr}BFKO3(doP@v?T;b**V$gW$I>x-O^Xhw4y{NLb`Vy$8cBStLN0p`>BI_{B~)O5"
    "E){WxLRBj8&@jLGolJg-{P-T$;25(4!1`nvl;N5#>`gzdy9Y_FSw#iBo|gQ;XelalOD7=>Xji4cZk#E6luds5UwTVg7t7f)lRop`"
    "sBIY?A0_ZF^=~m(k|DMAXMw<Vx{$X;`Q|ntY@XHD`fpEOiMRXwl98RWzmIf_G~*gU4P58o^!Ds*GK-sucstqXFnT*T>jRSguiMJ!"
    "coU<bh;i{YR>z$wbvpT{OeY8<3bXOjQbjR)oSkYsWDKIh)w7GU0KLLZ{v9HBW_;BTJ@3ZKQ*Wrdq&gmu(i{KKOpQUBLWl{=O4M%a"
    "PXigATGwT?e~ya?5w(G!2)Zgj9}w#vLz+(f$KgRPuDm-%wgF^YZCj%_IfHg#9@JPGu!7tief-e-TN|DDTSmPgBYBE+XPs3@X-G@^"
    "HY;%U7Q+2*e@%EZFJs;Z;ib82++vq!MPL=nVHRfPT19ic4y0)z;F)gR-WMihpsVR}TWv$Xu_TQvz7GnBd(j>C$X;&z(&7&<pU@{3"
    "x2wz8+Uro1QE$)Cx7m}Ak?LF9t9#$}e_m1K>axbd#7J2n&GLr^;3>O@)sM>2xe_OJ@p2}MehDbfx|c`{9~PgX7Ofic=pvSv^jqo9"
    "y<8+TV9sL^BYcKXLJ4I@?@62HZj{qWQn{qNzsWmCkyM;o_j1-lF)QO{rRRFE>~Q46YUVMPZ3Wm{1xGl9o!ul>Cf4+}erp+i41U~M"
    "LJ|c9cesT)vGAv8)#vOa>fLS(cg&hRBuTk*cNg5yB1qe?cOSgqhR=FqkQTYDeizhq-S4#5UnlUlztQP5R@0-l0!Tr6+{3l8U$l_s"
    "+IvUo#J@M8Y!L3e&X(7mJhd}k-rD5p*OV7bHeZwQr6JJepDoSk3t@^O#}L#~&KLDF&H!#Nv!-MivFAQ}x;ngEX<8Mr2(vsk*zo!m"
    "$ji-el9h;b(|f!(i!w9xBHaBVD0v^QA-JmlnE~W~j8-3>4ND4}j6@p6;|a?e97{s}d#bvCN(wndmp>bnYy$Y1HuTT`(s@iY1iQ6&"
    "mZhs~4u=r;ln$PS-fr0{sPoq~B&J67eqVbHP@8RL%U^k#yk=S3bZf*74UwdC4boQ(pS2}Cr)vB=(Cu&O`To(~!o$O!-{~ssBa?2e"
    "m5;Zm<{>VWwYoAYp^dI<$a|lzD9B3UGu<O@qZ?&k^Th1wi2&q4qFDQCo`2efWy>kOdr+2dAvz+gqx0V2s!P?7*vJL$xtq#>MLpcg"
    "0<H=M6Kf=ofJ+sppa@-RiVjkb8EHLQTJKS=H|@+n!)tF>BfI}MbESTEUk~j#WQ37JNWns-xt?XpK_?<P=AZN%PQa_zwV=Dh0cV7@"
    "`&~n$0hj(?+4Aerh`yb%3zBUw_tsa>${n{H?IW(BrCr#SOXsHuZW^uX0PT0N9#e8GO`jC7--VLaW5+q;$S}M!*>}YDYV$D%NeYHz"
    "5&KoK5s#>kv<U^6dBe}uUP86u=(p@!f9<B(!~tC}bs{dc0G{jKj}_lE$#;x}T_7YqRD7Ssht?KuTpukK&URU&skRZ4O-L}k-3wk)"
    "%G|I48|2En#s;i}_p}})#eKajEHb;!hl*6j)$?vO?A+LUbz^~Pz}ZsEUdt_Ak9R1X+T0UGiz()1bwCLzo&5}{yjgXaMkiH_r6JqX"
    "Y(%K(4LcOQ1p+NXJ1MssxhVAvTIZeR3G3)K8tNc0-!)NesrQ%X#@biZh1MvjosPiP!QMG@RO3w8*KJg=Z&AmpX8+;yk$MWNs;eO#"
    "(Y%6Mx}sJ!>Z}bFELU$TY3Z!Dm=$sL6=j*pvbq;vCn_Gg=(R{5I5M|#s+b&(Y98A)i{lNTsH%Ym--l2G*DgY14pTpRQmIvIPdv|g"
    "!uu%4F58FT-c^Ss<?d9wr#cVQmfI~v{MwkGBhpSO4j|H32k;%~9=1F}IJI>>(<*Ba<NmF4&V2WJKkyH;96BN4NJ@SEL}yBd4r7sb"
    "_d~yF9zuU{Kt}3qiUVAZ5I{Xz)YCz1vSN5v9zAdYx?Mfufq?|ljX3q7-RgJ4Dz-OkJN&5HcaulkVs3+3*20H(5WEHX88frw*}c0I"
    "s;<25Ln(i6WkRbUu$SihM^~^YL#A^*O$LBCyAHOtwha?IU7=jlN`5_rn0o7-b;WGP<|MmagvAs?9k!I+2lD9<g&yXUQT2xzEs!K?"
    "A7`nc1yr8Ie5eeWhw_5U;=~k7fcpu72)7ZsyDstNIcT_Wpkd?fB>^M$jo6>qCrF7gOF#hpIS032<UDPS4{SnQp!W~v2Pj|My}%7B"
    "{IV;?u+RGM?t?=d`&C!EiW)4h-f2dR2sl)?6`+rx3+^JG)ksN+hPKa){yz5y$`q&D?8|V`Q&jVE`SzBL6;}t)<Tr~v5H`Hro6b(b"
    "8hHaAax77YPQ;j$2ZhpL`Y17ugD|YjOmV`^te*9?wfAfJT<9O>Zj-n)>>OdIij41+ual-hw2QNgeagBY`$W78pt&IKqyTnuf77m`"
    "lv1EZ9!wkdg-sjc7#Av9HkZnmVvA)*3>|HfoLlz~r>U;8Q#0tx@*(L;QsR<Xm#CzsciA`il|sD+_eSetGAy)bY#;t=SGJ8fYqv-R"
    "?FK>9JRPUhG?LwtM%RM~hy2P_ZD1G|k{q*j1SGNU%J_9H=V;x~Q2+RY>L%UMY3KzZ-vDS_+w)_Co9(4|d|Iy2BO@W);mTH?Bep9U"
    "J8Fz)bYG;8<*(=`FgJI{DPfsd=tHD)-5qojGqeTdrC(bbYh_J2N<n_uWNa$@hg)YoaiO2P49uZ@Vdw?t!Jv1X6&h$pUA4})cNj)|"
    "gvX`F>vq=gpmQ7!A;t%`w-~Plc_y1Zh3^TOe1EPvP_+9>O`9m~uX~M5_Bfs5iPk;^^VdwCzXZ_fo(tQ3Af$SAiz)05=C0`l(|dEc"
    "e*<S*$~g91JI(UvaO2+Xg<Sk%-w=Z!fMil|0e&#eQ+Er&evm)vqrWwsBwbTxq!#(nXX3Z7`p^$wi*G;wCy6Ee{KtVa<y)%bq|Q2q"
    "2EVa3_nO373%g&*V*=G66Of@UkLv#E-_v0bf*bT5)AL5<A2812+ov6;_oog1>qnq7_UPNUME`R9i>8M@qPVO4%Xj81xY}}G9Xhd^"
    "6jIviheYJoA}F;I4rtyR6&n|wb#1TzW-*KOLg5V>wdLC>J#H}?ir}el^)BTON8adk{kT>W+@^9bQHv7TN%@&h|F3k+76Gl2&R7R8"
    "w@a5-lt2Hq1LXdx(F-XTMEmqB+M^dcuvT3ryiK)jT|@IH>T>6^X)Q{=EZS;4JsLIr=2PC9o_C9P1+u=aga~L_$EGMi=7T^=N>tOU"
    "Ab}|hZ&>}}@VCbvOvJfLZ)58{c^Nd;fkg9mrIB)(ZZwBkR`XqMh2<|Tydlh;EJE7?g&VcGcTHg$1|A&yFma^U-XI57qpHKG0@-sc"
    "Qc^yQec5ujTIhBkZkU&&p=bT|OY@xfdCyn_^h>~%0k0c6$C_4fbT{h#j&&$68Z#+9gmo&-UIOj-(o@#!aRex`jyy4&ZIzNqp28{7"
    "Y(G%Z^)C=@V%3-n!B@IiOSlB@T5f5pr)?rm*e{adDFys?NTKFfH)(-3P;gR}D9Xas@Rsb>WDplLsz~ffg=V!yCE$!(b$z;keUY79"
    "iW0oo>zJE16KW%(Eqq|qHH6-i4heOvks$5B6)X>(ro}A{^(iJt>Lc2&iLRlxkm{+T#9P#DXv352YURP;E%Vah4Rp=@X|1m@wLjxF"
    "z3F}2>Law#&|2dEZe$tyR^RvB`Jeyj?$MW!euxi^uzpUrUn#=R|GAE`Qd<K(jc`>Pt=h>fS88hE?rSc$X@pry*t|X6Wpek+C5%jE"
    "VBer(fRYKyXADc>`6`A$4gaP9HWdh#5Tu|hrrVIti;9l#96Bow&?c8XNG__OB%)CYV5lv1CnT_%(Sk#JA7C{UX(z2#6|nl_TS`WH"
    "6DP|lB}15uo=kW<T1&Tfu^NWKcN2pGTkk2vO~p|R^0V&l!JM!MbmPdp57yKWhs@GB*ciUCLcfd|WxF4G5|1UimC}9ejiZS^o=wH?"
    "$iq~d*e^lqW4#b=>Wc)p=A%Lyy_#$d!Ol2T4Fenc8RBQs&p=UN)mz8n<_W5W^k&<_Qut;M@Q)0kyYPow5^to%nx0}uaxcmG&a+=Z"
    "r5UDpv^BaZS*&%NTV^F=WM&%?Hb_^U#^3E5FKRYI9_Z5Q{@Ba8dkDKizIb!7&}is8;wsWw+endIbdI|upjrmj3COaCigCeoIcB{>"
    "t(q(8rE-st%5ys@#`Wk(TmXMaddcdsD&YcW!BO+FM+OKnvk~0IkET}8qr|OjNR{WU?;xoHJ@F)s34n5+FG|7lWa%cPOp!D(toK~k"
    "AsNS}tY^9A?qFIZ9ki8k!tii)R)Bq&>_}R_lWA9!IcHsO+G^J}OR|fUhDOB$eeS`gXE|mKS5QT+;H^FLW?f50S|w!N@|}rc|L_BZ"
    "!0)TvC_V>X7|+VX>U;LP8syHkB=6KE4UG-S4Zt1hFZqe<zv+f`@R38^^&A))J2u>A?byBD)eo+IRatIyD)I7h)_4SI@c+^EZoQ3T"
    "U6vqak&<jjWPbe<De*|8MUhNiEYoid3^0FV3R8oroJKzss!<r!^qYHL=2y*LYwbhPk=a0ZeUTBi#LGGR?900B8u1Acu8`#qO55@>"
    "k49BZ&PoUL62yYu(WCAY=hAdadp{w0(CE6Pobg$$7>Thud4h3Ovw?+zbPURZ(Gh&N$)ygEmfj^|fM{A#v!JEY9wKLX&n>Y)ei!Yi"
    "l)Ad)SpuFAylxtvDVB!uYQGKV;aNUQ0HGlh&~^j&5UQf@hFH*m!($~f(V_915B$((CUCtLWjrsyg2Ph;s%~g`J?M?#>4P!)2I_Zi"
    "Nq3N-!ObGaQ|(p)<fAtwaEyqpb~J(3Zd(LeX-z&r$$Yx;C>l8ldme<<7_4NyQ35<r<kv1G52tUkBtL1gvyFdCLCqJ}$C<G*h7pjX"
    "3xzb=SZyHDh13wb7kVfZ6t>$7nm$(umIPo*T6lCKicfR0wqKkQD#s&sqmy6lj|(e-0{jCY>(fRu)_tW%TEYDr7qR)|YO&}DuZtG0"
    "6@NDHw}A4Ly)1-^&DX!(0&Fq<9sT1cqGq_@poj1@3J?UeaPjrew_E5Zr>p?SL>SKI>%S9MR5O&}LGo&`QJ#>GCS|n6p!WrMSzDdV"
    "Ag~IjEfu{eB4BX@k|EI4=zPN{QSrvK`)FLR(^ZNK0dm@qU8A6%2=Is|#}zcyqHw9H$?NRX6%92GQdE~8Vs(^A4ehokJJ&ce<0M<W"
    "6HJdi7uZ8Apc#E>i8@Nl9ScOcrkdYI!GualVLW1_M5AWUk6I%WvZUUU>?T+B(7Eg~<qlbLk1j`gZJpjG!`UKthiV!pvC%)44lEIx"
    "nIVq&Ekdsc46*#+U95d^erf>5=Fr%3Wa!-e1!2}$9kExFJhK$u5|DR?qPz^QqfhEm5w#C)GIy6MI<UY>MGC5cyC%f$Le43sWKuE4"
    "<u&L>@lD;MN+TD7BFcg|-s*?8glU0Gyc5R*l3{OT@I&naxKzOd?&7CQG1QjWL{%l0VN}|{#GIEp0cJUPcncu#q*S#Apm3~MGXElE"
    "gaQA)Yb&aDL1-+m$v4U_b*o9lEas8L0T{Ofbkg@w@s(@4g&A6ifvlt`4Q@d0T!QfF_wABJXAP6K)u&X3QbPZLT^sVKEYwF@!IeW|"
    "%z`wk=;dKXQN`G0S}g2RHfmG(%u?$Ku!oU(A^7kYBFamW_a&apL<%x>1Sbyh3|q1oNqD!GTTr#@W%e|PrE*4Ly&`H3VF1wab@c6x"
    ")>`8HkJMP5f-F@C8!8iE7|YE*PYxvnj$cZP)SDlcCH-dq{~z}M_mDd(<yJ!~1bfk_Bny8+I~O|`7rusM8mK^JHMvzRlUyXGNxm$s"
    "C<A>hs{H1iW29V6VjV*&DO3D&w4~VgH#t*8iGf=b48-VlV9*)$EEmoob`1(Fm%{7RQR$Nf|GWe3rJn}zBT$y%bCe4gtrF}2zCp5>"
    "aL*bY>ONMMYAjF}h80@_q!80US;nZUMb#V4IvTBD=gJ9OMsZQ4(&ffcl}ORT-W5k&s0FP66x+qZ0j6?+)-g~D+rHVGee+Dvy$%Ti"
    "OI=kWC}pE75PyfXlq*^s5?~HO_}0^mO<u4QC34;rEw>=+u;`f{Z56-K%K@uJ5Th&CO#H7pc{t47b0Mg)X589h%nPg1Zxn7jwYQ_("
    "ZF^wg=hn$r97D+iAZEFQkOF|7xlY10ul>$SDw!iA=WTZ)g5QHu=o@MV?i!z#B`9h0hqq!X8(fHQ(8-gqe*n7dI6KSB7e95ww2PAj"
    "-3iR7F!zHpL)E!eb_Kp4r)ZFIa63;*^iMQ&#B#Mo2kI`}e1g+=J`xG&#h0fdF_ZM*71^WP*^ru2(k6zr_dc&fR1~nUCYpSD%S)nd"
    "IBQzO*LPl@({6_+2tO>i(o7?78q0n;jbL=!_1DDx^5QwuQr8K3msJ$a=SW0am(L7-d)4f_Xn#SJ2NKokB&FEbLLnUJJiCyeL-K-L"
    "?m!mm4_ibaw|p?_6_VOR{h{lfBrgG#B8qsoPS`>+PUh);h&XpkT&tpWKlqYrZE`2sN%M|MgVDK)q!nt%iM*WCw<2>{oR#@w<RG_{"
    "`$-2iJ{@yjxRK`)k=mtmu*GJWRdu2*e{)Y1A*SVPUM-6NQmJ%A@UuIsltgfd6<9EjEdZ80J6gY=ws~-*HZ(H^aV@L#=2Ga*?Zrjh"
    "6IqWoO1{!8Y9b#%ZXd{8+*r!Bza!?MoLoJ&Nc`ezVs^+mg0as5XA<$%_KPg)hZ4Qs=n;|4QGW~N?Zs^-<|aB(6uhXLM}XaMef#?N"
    "+VyDa#d(58=sOZAUl!Omj^&E#g2~?5XnS1up3M!sioN7(dHhnoq4q`*WQ#<MD;9i#YX=_nU>e6*j_wXePFP2klSGQq-#jt!I7N8R"
    ";;@`D$Skc$Mb2HW@Tw&Us;BE55K8M)Mb;8vV2yo#qaHsFYS&I;P@V=?n})4iDFviDR7@!+CLhr`m-5~d$7~jIVeqRk4Xq>k()5}q"
    "Esx_PQWt@1dPj^u<`-gXKs~}^B6d++B^|U`+q!Wr0dru4An;*|pLY&^=pp_192V7O`?2$Rv1+AH4i8-_E;zKDGvgzHW0Ctf)wUm{"
    "wA#b{h+;wD?4sQTWEd}}e)xaTG9>Sk1CR+X4^cg8!{VAGY@>5t`o4+x@qwwMwSDMq<A!tcV~Bhy_)FtWVGtm9DXyS-fm)!!Z!e>u"
    "sDRyO<K05{gr+|!GZD5+4}{^utAZ1Q#&_`|QL!V!xUWR;O*zhSVmB}%I9Vgz0tRCNr^Yoz<8UatgcX|f&{G2#A*d6-lXzsj6XjAo"
    "KjCWOzikf#4$)en1dc&uj-ap+JHZaW6S6s;BBJ?lafY*m*wxTG%M4kD$Lzrs?Pc-n<6m5I7t(OQU1kOJamF2|?W9|Lhr80Cjx4m#"
    "7$jt@%{DsW_qUi`pLxo%g?o!uJ##40mGzdIoWKR=T1!x{3zy9g39AL?hUWB@)t9T?v;30hOO(!+3j-xFU9E=`Y(+WEiEE;E9=VUi"
    "w=>(FOrp<Kw26y4d?bE(hn?H{idy5g*tjJK8!4VoWCd8vVFoddvl<2p{;GYmII(b4PR<&P?Pq9F^a}#6YNB=;m}EQ*`NDAA>D0{M"
    "tKJnW03E*K!ubBS^6|lGTl$%(_&c#t0!C>?KL`rTiQ9+1994j2h>}y=3Xl&OprBuQwZq<fmnfdvsnd`ReYIKLAU+h7rCmI&8z3cU"
    "&&8m<IYeWX{YanPI7)DU?SiM>5nqt{fBw>;P*n_b<3HqiV1<~}lc^HOo$xkY;SQVA1iGU3uNwIP?6@QltsN)#7jz<ahga9h8nKtQ"
    "ySfD{f0+G>0!3_m`Yw;LjHB%%L6WjVj!vm%{+7q~f+`+eP1_R?w5)%ZyV+6Y86SX0MPMq)3bv>O^_OJAxd(73O8OkAT!g2zWzJ2f"
    "mW9$wTRa4Lt_~uH5s`7I(A#5IVB`qhjveU?Cx8O>{JIt(#a%Z8>YD73&F|h_a-rxUN}p;>*a<?;?GuUh-%NFU!~#S0J;eoOxUuL2"
    "?)+4^E?aab8ZDKjWl1%=((^%2aV=#gq&?qY`-t3ZCZDcqTUw&QmQ*PSZb!7w$Pp+ksDLDfIChPMu49I5cRa_#mnQ@TtqujfgLph!"
    "u$Cz~Wru0(0(2Jc3i^LH<P1cm;3GP&z`<R_y!Jjv-+IKv3YkVl<UN4F`FjwzFMlVE2ohbD+K@-~WKmn)k!`*y;3C(Z)Q-G}IikFk"
    "#?J0sMwV`$yL}lVbGsPiG^<zT9^c3ycd;Ii$jOGqt=nX9pJN%E93Lh^Q)c)22ONmF-~lU&Io~oAlKm!<#@5Z!GIt=erJ4`{%D@N-"
    "z$W@#d0H~NgvV-5hf5T$6>71?p!1bRqEsV)u3eU%%G#i*0SHSD#v)Vou-JrT`NvANTsHIz5n?CL2=9jw9DS7{Uy93cl88i~#&I!R"
    "k`_7d-w!XOo*l8uF>V$-{Q--EWb)wStf=ZZ>Ogc!FItIerUrUDmeOnGjgP5!+PB8ZIJJpOBs*(ZNrLfjs6|@)G2E1S9RqYB4)!t%"
    "+Ns$*Qf9(^Re5UCb=216eq_v~1~*AqF?=61-`qXK3Q1RI;z>(j8mMM<5wG@cpE7S&ZmWE7)2%Bdpp{R<iZr_wCy6vThzsas*+j@="
    ">?~EPJN<!US*m8~<7UkOoKWwBl{-aZxkRtQjYkUwy_QN(i3<Tq=Yt-8WK#omoFeN&l9&!l!=GA_&%xOX&0<Ujem5;O+^1{_Jd#bN"
    "oC{5lkt1w&C_}EfE0?PM<m#TS^w3+eh;TCqq4v($lcyw^Ku&VGmx^TEm6FMInTPFNlUzdiIi07&9&tzs#)kCNOPPPz%df=2C7z2U"
    "N*K}5w|!gm6GU&t1JzjMg6fFfnNijToamA9-LUBeLBV_DBiWmbK|;*i_}{yBY#(Z;ph&kjd5n#Oh1u<0By`7$8rg&W9>kbyC8#c5"
    "yR#f{RL^1;O~$D-9>A=Ttc+??#2fB%-qp>@hrC%_(h?WrjV+H%xm)Gwu2nLClJ3zw+SfS=bylBX*NqB&GFC6x?0eva7n!Hb#bq?p"
    "c5+nn4ZoE2qdLFLr*iZM5M}*<1UqX*z{h&VLvvI$#C^6W+d`3C6j>>frITF)bpgjnQH=E^G7BAlfrnr6YnZ-KY;{PMNePPz=ta3Q"
    "K|aHmmR%5tzV?);X*K9p*H0o7AyyXAD>YL(K0_^7MSroZWCAlnH(*arWc<cad&JVC@6MREk6(=drEs*UKfn(TN;B7J-ABj1=+M^="
    "`P5+KODXTj?;e;+m1>&<NVGhQ9Xr)Jbk%*lgw47SMkQ2H0jQQ*5>x$P35g<9&ms-mqU-YMqBQ21myIo|WvXZo<XXl4$Eid?0Vmt@"
    "iiN%mTUh7_B0su2Q8o#x^y!WXK#AqlOs4lLiBQTcCUWZBuiUnHh$e)Lmls!9CXpu0w4M+&nz}eFe4g)APoel|4Cy<jW$4>m=73$("
    "qXZvkpG>EijdJopJ7#waO)@+>j#BIDgqD7zp3(`u;4KikcP{_Ry^q<)`2YT&C`etfuBPQ<DB?Ha$}#e|Cd;;a_}&XNwAAyinRBW7"
    "+Pj((GxOQvVoOPiB$+2W8dMU(cB2HX4=|zj;!c%rQ|ww@VuDe!*-n$>z%hwhuE8}6HB?~p>dHuaQ#%o~jvNPv9U}X}g+!wOHf3-L"
    "-C)(+B<UkFL+rk4)EVAo=U5jpeO2+;vI-eSY0fD}ucD61dBkY#8Xh$PA0j$j?u57a;f58v*`F&u2bc`Z;ereIrwlfu7c@TemjHa)"
    "`spPz7fc-~;lrmlOVU}iZFPZn#Ai~lc;}vB$NW-8T^Tzc3h6jzpdK8ehqa$unI<4N&+WGo8Gv1M9ZEis%!d^IlR!*qf{QnbZ3+Ms"
    "wkqvwfr&USo{Bv3hv<8F`R+H;P}ONziFCqwFao((&WsPC3&)->u8gM@9()Z2e~&(lr+6J52kH^PE_V<Akcx;j7UTMLBp-ttL;^`J"
    "BSsdbWuOo@EUd9^_m_uT6?<UpK(K2!Zr1+7u)+|Y0I;TvOi-&sgNu_qyc;OOClw2LH&=KA=_SydZDQwdWl|n{VC-ZMp6cQB-*<7c"
    "$tn!JiJ238vdF=BKg3ijie7k5=U%)!*Ja&gj{WStezH;(okt>p<3Kb0W5R@t)<VfE?Dv8sCDq@ABt+hyEr||`+)GB}d8?ngseM5d"
    "1u?)V))_Q4_TBX@HM3}0FAy1h>T~*^Q0{tEf5I)8@VK%{cb}3*B@fw5$D>XxX&J9XNL(p|l7#5OomfX>z_bI0np`3sgB3fA<0?zo"
    "vAnkugfa~G9039OHT810?D~lbS3I;2dl0HuXh4PvZ)#e+|3&*)6Ij<0z#uWWzcxWNSeVb!@I}ZwhJ1A95otOhza}pa6=IU$fwyVx"
    "ThJV77M6hD&g#3fbExerE^Qr~llxJ<XR#^|B7?8=3v9VP9v1z^a4r=(8R6Do3vKL4hq9aQ+ar5&7V>T^ln`bx>9@;nPNg&3w?l0!"
    "#>Z~_KJk$(=R4IEa#7041aUz7ByNXTy2v!cvhu_kL~MT4QX=YnWs_7dL&d8IM_1Wk_e8zky{&=xuyhJ3{hT<rx{v&%DoDS0)gIJD"
    "OV%WI5txqL1I6B6BOO9DNW@*c8kR${sz{O=RTv}F4tH^~3Z(LTdDI}-;fcdLD;kux#AaNRrFZQujBh~6C0o}aFAv0t#8)Q+VLuQd"
    "Z0QL6?SLUA-ct$u*6JiDY0!Vconjjo-*K_C<Lu{FG=47Ii>5;M3h$m6rVDsC3S@<E5Epx%niI5SXRt6rT`x1jZO<HzS+p=OAYE<m"
    "G9UvI=~$6&ge1OLZOYmy(s<s%aolit3CebV@x4G#fB1$$(Jps~dT*()%y~yv=@7@Wh*^52wgNtbh|GBnMLYIhsT0q&$<($d#!t3H"
    "P=o4+QsqGGLH2}0UZQ|0fks7G*l!Z)Ndck-h!e(!$oK6T00=~bT||=-<;u3|C4Jhk_3rOcT{7+os(EBJ{=q^@Lm`%av5M2;Li7T<"
    "*yEaIEWl!nQ21ES@<?z%9hFlX`6|IULQhyhvkqV{BRrCQI||;a+@-XIM$U-T;Gmw0`X}|Z*gtNPSWrB0BjCAbL0~k@Lp7;EXE3uQ"
    "ii3QJb22d<XhfHOBHkimt3^g`eS7oinov5(Ln8)yBTBbwl*Dy&f^@;gE2$yUXcJ@g6KGH1c|P$e!0Zr_3PALZ)>otbpi?<&e<`%n"
    "!{TkC=&SzvCZn{i+XsNK9)0CXw+xO#g&f-S4xSfgO4I%=C`8e^o1$L8=+Wr|`is4i80`MCp9d(h&|$T;>RW>VE2)@2K=d2QE*&kr"
    "$Wc4M?M7b*4Z6CvuH49ohLwQwfxpVbA4r-m7dMEslj)YE9|;Rk$W66U&4<l2hsmF0jM0z~=CvYl;PwD;rd-f&njIh+B#8u@s{=*2"
    "Kb`9uvmgN-b{&Qm$j8X-L63$a_#8Vtt7d2akvz7GC~J<4<%3%xXz03uJRzel14v0?CE^gIxJTQgJn1;X9h`;1EUJr6a9vJ7p%66h"
    "AgfetwOQ%|aSw?QG@IQ6fuj9K1tMHJ7Pa$swTh#pO6~GPG%nn!?|VWE*x^iqn|EM54A=EsHa1Qm^0IWe<A`?YaJy2G>j;b2z8ke4"
    "v6GJO556aIdT&wQ9{#mT)^rnAND~+Ubv@%Tuu(4UjC?VgbTG~3QcqUxR07>!D)>yiNGp>VRLgteD!KcPQWr#>F$!>0M7bA^@IGd;"
    "cP7|iZ;!;wyRZjGRHL_g>Uyf7A(pzlB%4HC4L6m|^NGH*z|e8A%O+aiy=5L5^$_=DraUx=kkqi9gm+?zlSK%^!O{m%)~$D6=^2eI"
    "*^#qpJ)`-&8!BnPA&)19_T@w^oRPnt3QX&aI9${VJv6IAYjDgL^?&L!gILfJ;}XY3Y=YPiqAh^9cy(<H0h<%2R!N?c9F!xGeU2~T"
    "3>@km>fV+QumFO!SXi=P-wlxTqPwSEs5hPwad&b4Euv=Q6EI6jah`k-TEr*2`%ro=KqR_QmvTkmx(I`Vj)2IS+lu2?HNUc2?ReG>"
    "i6<qoKc_<gQLT#edXBUPlxcG!*IsrPyiI>q)Bp~P8MRd8IhaOp?gEAGw|xcwCw7moPWx$P84{TJ!;&Ps0?td@*9_847+!ob<GgCp"
    "0D(tQ;Vr|fMWQ3sa(9m^BzN{L?a{*R9b6tu{VG=k(=XYTX$bh~-j=i`?Ucjj0-V9qAlbt<3clnmVE^zR-f43{ni{HZfM`)#4cl!W"
    "E;;R_VB3u&WebT>IL#nQu%Z%2(Pwo82%f1>=N*1FTjUBLw^}SJJ3s0G2nri2>OSe0qiJ!?=#Nj`lRq^{ViJGJO1f~|)=6xpR;*Fa"
    "3NVvQfj6d3!71<*Lc6fG-#7<9QdIJz4@)l1BOG(2z8l>N!u>Lcyo4u_M6(X~%mYQ1X~0c?cPooP)R@U_50~~GzF}EMH$Qu>O`xWh"
    "1eK7YHsnVae@S0sFYf`z0rkNSCd_+qdZ))3y3I8H>d^##o;d+0J=fONb1AYfWLMAZV4;1h(MihofZAxIJJIiD>UGA=A(zK*sB8iT"
    "&w)RclY<Yfm~)sEk1Ngyo*OX&(DAsrDSTbQ<4!uoJBgY%t~`n0JJFT7ZwoAtp99gPKaqG)P&iDZ2j5rOc;P<}jGqS(GpN-YB)W;t"
    "hn$;nnj&cIPK1ZiKHAA{@{G|L$9{TFZL!upuG6o7S=ht7B7DLY4ucj6&dHZ&SXrvE1qo^!epnWSJ;!!d_kKuOcTkcq5+_%(s<a*N"
    "f|w*JU%{NqlJiNn(oHlp==d8uVRLx@yT4jY+v+H$K41Fp)b_OW27@3C-y|qAJa7;e(T=UoGZo|Qxa!(tvKNzYwxv^HkK~sH4Kmx@"
    "XL)1N7L$RMs*@aE?mKDGAVbnuwl&94>1d_SDNG+u2lK&+Dqk+MgYcIWyRPGq%3j;CCFFGQeCjjtSl(Vd;b7zj)|kcQ=K{0VHYDFt"
    "Vjh(S2-Tc(lB#jz*0XR1QRWTo!>)j6ExW=186k@rnKCWvwCcyWIxQgJ?AdSYw&Ognke(g99uaJcpr!BT9<_YZy-`q0*8V$>H^EZ("
    "_VZ)Zh9rSv*E%UN7qztG20R8c5PO5K_`aFp6p8z;;Le0#XZwLvYEShSYzyq-7qqIM5!!ZdQ*)B(vMo3MP1E-HOncJ5kulyeQ{vG7"
    "gEXmWk#5HGz{2XM(>NiQuydnRMzil_Zom7SFP0(UOKt0;`!$jG7<sP&T_}m1=j1R^ggReT%=@Kp0WKb9XPlIglujCnW(ANfvrGX5"
    "$=snD+d)Ov7Oj|f{PH^+&#3eu9!*2aNb5?`Q+Gicyb)1-35_1nJ#;VDrw>uW!l}9e1aPjWmNSJEepU*x*qHQW^NwhWNCAyMOp-zo"
    "+x(m{!HWQZDZ695?l~^eCeBgBb9cDM;#WaBU|Bni=23=ko70uOZ2pTxYJ!#>zYeXwE)M3YA?PEGlnD_A8%G><b&jsY6_8{Zm_MD|"
    "YuVMVE0?!c!m)Jy-KAU;gEL9DbSOvDg-w0Dg2A22A5(=zXofrRsafU`iBA$L(J%2r*}16$^AGQd)q+0^G!eI(gQ<vj^Vromx<h;s"
    "XYgt;^&~xf*C&N8AvzV$8r)G<`!qQdZxE$%>f*pWq16!{?3Lj|&$@2gj(YdQ3a=ERa;ZC=U5QrfXPBp^63TNZhqDebZLKc?vyYg="
    "&6x5K&(1HuvZCY0A@9c3KMvHl;Q06|aEGG1cU8Q%EWP*ML9tm2GxUrTq)Nka*<(wc1nk3w*_wNsptqH1Cp7zglyb+O3&ckqW*y-8"
    "+DkoK$@3!a$cvD<^G(@6j&i;i?|5QUu8K@QnzJ8+l<;vX!$;`Yl7#il$ft=Y{K6z$R|>*OMj6~ZknZ6yL_?E0*Puqhv7@FoNN65j"
    "ilddyIV;qaS<gG03_YP|bWI0<E`4Kv@QPxJy>?BW2nHl639aPkZ}9a*!yX45(qWP$Mi%1)<{@M5h&#j(he?)g^g-yoRzBEPbF^)Z"
    "`2nBePH1H0Y;qqV2oX?oB$yBv&1g}&Ux<$>_3lz?nepIeM~>i~L=vEnIWcv6CJ4D?U;njnE)0w1YGiSNxAR25TeK-F?ru@xj)3tX"
    "qd8rZ?+{LjsgO6w4%@c6!bdS}uGCH`-N6SKjI4B+&eIhFM(}pf9F=M}c-hspy|sW<K)LrutreOcw6R0SthlCU0IhRqH;inwL79Qk"
    "NCHGC>PEp$2^U#f{_dsY=HD+Pz-5>!3d%FEHRls&x}8U~+yg<6B=W+8%41Jtij_ol@7OTId$0_$8C@k4BmF40PUfBcBlrTG<)!Qm"
    "J+4aG#LoXiMfaJlxr^2+={FhcW_p@aUZ@u!t&sZtBN#aw@)!-H5^qJ>(I%n>HS5~WGCr)q{oo#_&_=tue9ZC{d?me0lg4A{=G^4i"
    "K&phaTy$eln0-)E0^Q7ohK1k`6v&LQEC=SHoLIFmvh$(8MSv<+2D`S=*1V5L;O<OB%!GI|bMnm~+mesT8qxx6<7pPhSwZL<i#v3t"
    "-Cy{>G%&$GqDrN$GA)%QtGH}RS&SgSFp*qSkEp&1NKutA1;kg}j*-}Ra-C%w4!20|iC*>TE^*0{W))}?@dm_ROUn}QKcxm`#}`mg"
    ">Pf22zm;#1H)*`LLj7{|B8hr%u{#|pS3N);TfrS}qisEbBp}^@qRo_qfC{Zo08-L5JC7~r7suMFfsx2u&P`BSF$utKw%lY_*dl0Y"
    "!;YFL=ShR^Ks!8GW<s*cXNPloGA_t%>0n(wkun5JQ1s8T!jfcE^*x4^;IHR^pB{J$wPTLs=to%0CWa*Pyd3T(O`Ho>2S<SUH!h&v"
    "9>uS8*tR&f2O?(1JmSh^;Z-Ec01olw-9}965aKf>kFdne+xh=FE%;1EK_cy1{y5<`P<Xjnppu(;I`jM<pbqU2dJ77ygmwgtqGyHI"
    "_uR0UQ&q)(VZDZCv%(~D{N2NWr{w7@tY(GK&t22%CU8#6{rW@qX;(SKq=;1!p2)VdM<gUQ&TWVxu``fX@ZTF`c*2)^{-(%-3n=;t"
    "wsp}r0EYGK7|-5!rTw<O_Ax44WfcEGCx_>nn#z`<&}ilWeWsCOaw>{5`_0nzQGT}{`U#1we7Nz$5mqZLmWCpK4h0A9J7H(S&W7g^"
    "6xjt8PI&;Ri9SAXk1im!HK=@s*`F0$xGJ<F{>`>ft4hyK+63k!3zia(7Iy6JyxqhhaS7we=Wjq1Cz$$PKb3;Rvcc6-%}>eB;0@IU"
    "OC^~r>{&=mY_-}1`NzA)BB$ODtJ8=4Xf`f#Qj@%a;wgQr8ZW96mRZA~JPxvxtvmBQ%{fiSp!D)d=VuC)wECY3m|CO+Hy!Gmx6M;t"
    "-*P$$;kR+jSyi#QvWzHLK*+*M*riR)dVwl1-_c8tQey!?b>BcscFFX*jS!{dqx4Zy{7p`1(C3hDa3iev1~Gd$=pw7Vzq2(flV+4k"
    "C8NoS+o}CUG1L8U{b~WRIz^;b<7E^oti^$rx!NUC-sE(b&aRb&RK55`AT|;3jKyJCDW*#MYWtCVlf_~Ig_?7e?Vn4wN5{R9W|6z$"
    "SGg}%6gZHGE7}&hw=8&YTv~YKu(*m1eZp9sG<dXhCIT6pKaS~f>O8Leev`V%Afwp??E`QAP~tUz04HELxSuE@6C}}kbqC2*>Wmu4"
    "jRF}8crd%s!ysiMp(qNDj0@K_+lH#3qK+Ia)h~n|Bl~XL9JE*DMm@CAFLgj8f9CjNYyUX7V33dmo^T5laViJdMABOItX79TE!Q-n"
    "&0k=~+q(jlrhKwI11=`$v(5=ST`M_|)r~K7gHVw+rjES}i|vPzS(pD?HscB*4<WM|&N*1#+FHG6loXX#&`TivJB=1{H2o2m)XQ&5"
    "5{?VngI}A^4z|vP7rTMn1;QSe7Fc>{S&Wb-LdPh$KkrkySu3h#y1lxk4Dy&yXY_wQEvP`=@`t3;G$fLv7o-X8oV`hApD>G|YJQdf"
    "-CBHqdJEB77O8+Hj<YXcDw0=Mn)g){s>R(SpB?gwR0>ul;DdA8e?oB_^*6})<BV!mg)refxC1h34bX=7?EC=?0~jRA+y^5MR09z`"
    "k#nlX$22$}#x<Y~g4a&VRT>g5<Xk<-Na;i}p64r~%sL&I6L$iVDv6eyP?OBbiVDOt<p)Ki(%|Ct(Nhzl;l|E(qRu{zUDJrVB^%70"
    "Nu(%Y<@Fx3cb=?HImy*tQ>N`5?kJ~0oeYr~HV2SyN{?hNuMt1^-~j!wVjYT1rpcdHp&rNHX<$NXW7+SQP3`hk;2GIdAkT>0Km;&<"
    "0{|DPG%8ysMYQ>q7y~Q?x_CU-PU-e8o+27uxkCLw+9SA}E54$OuvJ)Ke@qCp(f|bxK@&kyUooK0C&`#*p<xe$rtegpxB>TK@rClR"
    "$e7sNwsXre=H!_Z<A#8xo?Tq09g?uS?c3Saj1WO&;p5CwxfrExAdDj5xHheGMa)l>SODWkqQP|ZWE*Z9cu7bO<2aj620Gqa$`)L?"
    "6YNe8Iz^DFjFI!CnW)#8>L24<<o@g8<f**hj`C3u^%YGt-%yljCLA9=wmV0$aOGLadq5qglxwnMCajbSK#eOGZ6XnaC1%tTSIO4R"
    "l~h?u+t}ml+Hs+dk(DdtKW<}S7r;)AEAFm#yfdN12luH(&*`d(2r3eY7+lw1-XfFC;!7mb2l+0`qGzfAW)3JI@+P}C<mV<Yzy_yX"
    "u0fxjttZlX?KO|2;xIg(DA+HZY9iF(MeL0P_N(Z=^SVG@>39>t0N#gGmkUe_yRwP?tn@=6X)n6o<S_ZMBJ%O1iAWAa_<~9$En+mf"
    "2pD5~d+!Z2UNuE8_I$>H7&;H$Cp*p|CCJ7CQCha{M?D-Lo+5tTWE?I=`jUjR9KM8T++-QcY34W$f7RkSOC`+SB0lnklgvwKSeWiP"
    "hrx82E_M6LS){np!)N^S=EY?===hb^U|zHrSJZi~geJrtv@~L~lqa|V`Lc6g>{}s+(ag8y#{eKdx(;KWJf9Lrd83(&V3KzgO)@?("
    ">3OjWO#mSq+YUs+`O@MB4%6V`Zl|fP<N$}1Afihwm7#K%x@j^SVwKqo3kh1C?K!;-J8Lc)^~_-ngrXXo0KPNxO7w&e6kY*kc<Sj8"
    "VTU92O0X!Z!45D$|FZ(T_fSORC%{y=h#pG_)xWbbu#E7H3PR^POv+k_+ktvr%DT6?X#3NZtIAse^r$$iSvi|0PKwUgI<pHOdTFGH"
    "se;ZSVBOo+TmDl$CD>wCBOhy9m@}=o?D^gRTygsem9A)Op0!waY9(;aZrktcPdsQlnD7yp{`K>^2}QVMIWf;gvS<Zj&eRRvrmK2j"
    "$W@EPm1Q-6XZcs-LIyUcc6{Yy)R11ups*P_Q>7X>_~Dz4o1hz(*Vf)fm#jzWYRnH0(fG`mh)f+L_Z`w<&M8pJP)b?TPkC^PS(zWA"
    "RPGR)E3LTFo5f1w(QBxQFGyP<;GFb4C#efiofa`5w=r_$uhhAkc>#4qwvs%Rrb?5?{+rJ+YAf1etEYOR7@nNn*g<pdW1>;b8o3uO"
    "ST(nid9^T&v=et8RTT-2R}xY=C)qn2icz}1s?ncTUc<9C>lSKbk~LBHCD!`$!;f6}fR@egDz<b5??Fm#83__<^~``KgT>Qz$sejV"
    ";XwQ-v{}g+KtFxJYevwr#L02;PeB_BtY3>~CH$FVF4}nREq0m)STMM@|NBW9CkTb8PlE;tC3OQw;(qJud1vp}+?9)|WZt;!sXWTk"
    "=~K$z-~lpsL?iSFvGpBJ9U&p2w2~!E1?Nq!1_?_FN=7hBxr7c|t~K?j5ZHW?tHZpA8$I~uyJ&jI_uf&^?vHond=?A|HkGF<L9+Mu"
    "a;bwe!MRh=(1dD$BS~;D4A9_Z2l>4M1odwJH;LZimUTy614+h{z>*;H!0U2J-pK?1#mDmE!-Pc+y=?DMSUZ;vODPL^Nc_>E*zT)b"
    "7{VC`bYwF=4^j4?c0&WHN&zTht2H|qSo1l<FXI$kbD^N`PqlDdkQ44(-l=6373!rnPQ6I%a&rSG?XzHrt#D^%%nO!#$y6Q4(hz@*"
    "f+Q`uoThq&oObdPFXtb_<~1bLQuu9H<{Xn63)}acsNNJ$pVMlmyQ7m1q<-Ydv!!J_r^%(K&)5~Mtm10u-B8(gM#)JJh}#*=C#n!f"
    "Lu?*A6glQ*h`L7-P;0r75Cu>w38-Xya}Ux#4iMWH6*EhvCch6%?p`Ps@oWjgvvQV%|FC(r)ln-mKDeuxs$9&-(H*IxwEBfR4PE^u"
    "_`{=A>EayKL>%#-jf9tu@<Ib5Kdox_)EyyDeUP82ofu7iQ!s~h`4|zeJ^2)cFk<Mj=7dX>uoWir4|}&`aNA<T?uLc<Bi~Ku#&kfi"
    "e27^MUs#6^rC7UBT7#v@K_b{!VowDv=IEUnKo$Ep=#P)=;i1OnESMalR%I3zeoCw@f<P<w-URE%ykD=#v2|AvD&^Q|#52y1<9itZ"
    "-%U|7SQf0#EykaXv(bZ`WwsUug4NW2FwDAyti4!Tp5bSB-pc%Jl%y1MnPS~Ef%0;Tg+0`mzeDK@;5Do@`GAsfSutYp9L%VQ!i6%j"
    "H7@Uye3S!dBg0xZ{Ss-;k{y*_vAoDYGq7ltH&P>qN)Uop9Tf;BBHFUcgn8-<P4{a0hjJ0yDwGje6q!wy5CqO}RmiFm{V^l~^v7i|"
    "YV=|9Vu9y4Wn0=#wqLdb=syHNYO;SvAC*>O)#8f2L>U}hQ4DMp>IYgK=(0x+J)(g2O2b0zNV@BbB#O=tQ?bOs%k0Gu&fs$9dQXW1"
    "avcR?Jp#?Tb)m_bX?a~UWc7pvj$XDSli`Q5<CFk0m3?YcaJt<T>x?%F*LVgO$>)9U40JUFNCu}WMac~9le1e63m`&<EOg|+AaUa%"
    "=|0QwmtPo>0~k1xH2jHQ>o=S3Z`jKVbs0_gh+z8eUzKeB010{1i*g)JlmOu8B<_-R{&fm~Cg1KIH&I1yH9Gz+{^o+QM8q>~Da*{S"
    "I^txs^n)*U<e%<#pYNEIE%smN!k-e2AON#~s%8F{F+}b_U3)s3`w+D;aS$-^-+pma6l`nF*T$bGcKq=ff>r@}HEI@e!cO@148~u_"
    "DYPKNLeRJZ4|w_Tj*}s~Dac=t)J<<N>XG9Jold!MMr@tRp0=B)X-^pnddGg^^n+EyJygkdR=Igh00PLUQ^UM!d`v_FX<sm?v(<CT"
    "y|Y<qS;N&wnbxS3v<fjdB;<M9N16r_UQ~*B3n=Si4LUp7Es*!sBg#M%yvdz@!Hp5oT-sm#Ao&srv_v8=PRuNpO&9jvFh^KM1QC76"
    "E!hEZvYiT%DA~9_wVb_{6BvYOmh%F{aeHT-2~FyLl<f-AcZ{biuBh#MD|@iSr8>^6+SZI0#3j4n4l<yTGY4)|%WT!_*(SdLVR=#X"
    "AiXigDC0uepoc)oL*12eVdv~{%pj?e@bIOdBm7{Fm`oZH*EB>xw}tnzokG(-G!;e>DkJ+4lj{mom6l*%mc1@^2u=LZU}i)=rwV^W"
    "e;;QR04QwPI|2?<YN|a~i;hQr<47AC8B9ll8xBTvA>!fDYP{Cz1~NqTQbVq+165bHW9;Y>c9l5tMGCw;AT(j&Y#ufE!|AYM5_(wL"
    "??fw$e@niArOrPpwSS0QwzCJ^7w<0ZzX=#x0@ToA>?%x3H1)KET3WKqdu9lZ9a*QyBp%Rmdc;d}=-B5M8HuubiC&`aFbm3Z0l>=1"
    "o0OR{tit=WJ*z!iI?xZBJgtQ!Nt`yI<7st_i>k%(_s-JKtR?N#@+X?|sX+_A5f1a6ekLW}FkjrL>d4xR^3j~nyh?8<f}$o)YVEDF"
    "0oTjJHzqn*|Ng)|SBUP&*`NkYto!BHE&-p3SA>`-HAPqQ=9aTZfx{IjF?rp=$JV>gkLJm|lvU?kE>EpLuJ^Ebe6BljQI(1Cz{jvQ"
    "YdtKDzR$=AE0X;gEh!e!C9@u}<khy}+9#Wa#4pQcT+%MnfJiqjkGLqeOpn&IUpv<WdsiwsR#T?`Zl&if9tqbdxxTxU7}|UB0jPbb"
    "@ho{N%^1-~Dkk6!jCzz}+~S8M47%PEiQ}<?{wL(q#E3V$T(@Q#lHXXdb%ds3Ms%-S{5h>~K~J=DiKF;29=Dwy_0u2fkDPG$&@ic3"
    "DR#My-Eth15TYa-n*y5SI+o6!MzU&+T9vYk)?-7~CBx!=<LJYAQDn<qL&Rk#_<_iv@f>Ge!4~4G4`{OVXIQym&WSlJx>c6Q_tO|6"
    ";pFcS0eD2?XDn$eDf~iKoF>l23Xj^dSt)6GwtkdD(vp+sL{tiB-wWZ?9t~DO6Ig*P=4%Nm-0dIlkoVV;fl0YU%(eG}{{_Y_kFFRM"
    "6C!BQ!ASny!>_L^f^WzWV6n+PCno~e>>?W6Rf#ixh#&$9MH8_VS~r7>AW8MXs!_nFmPnn!<$Q#@*;2U+{|88$fmyRH+hjZP)P(_U"
    "?it0lLE3HiGk8M%`3Z18-MB2nwDs{+&`Rrp<(Ctek}>2Ds0L-X<r+fDndbzqSoT@7Qbns?OG2h-2#kyi51yo23yE#R2JLC{T#)y0"
    "<K55}m<b8kc#eaIKQ@dQ{kQ`8?7N_5RMP~XnAVTXk69r_X{IA)N0lRsu{1)?cDd%@*ezC+NmO2iC5)46j6frcB>Uu*yKa<FhW(KT"
    "i$%Jw%xlE+vTn(xx1V~k!nevlDZbkl<X+V^=)3#gaxTiY6iyL_pF*g^2|WDdC&6nXlz{yuBiIaS6%OepIpBdkWAgJ-$!cr=popP5"
    "7VzxFr%oDISpXcQ;IrW1+}nguxB(ppwe6i$y#M_6a5K?Zc9<sd+M56#A34ml0n(Uj7y9;tw+u?NeM)<DVl&5Fjk8R_34M02FyY_!"
    "Y?ngom7gv;w%n>HKM?G$>^<B(CCEOUrimjl@8n^$KThLJjhp=mFQUcA0XHy~Gc*%6hural>*u$>`M-C4E6VrO+v?c!eIvPUWSrYx"
    "UGf=w<PzkVhH{|^<fVE;RF14$KurmcL7No_uF6Wk>(BxzCY}Gnk2h_@o7Y?j3Q%!qJLjdVAZe&Ix+AFr7t)IE@TAIDnQXW|9Js3w"
    "9zGZJ{)z<)h8h(;VV*<ud<z`R5LT{f(}{$y7g>Z}0(|FStt=j*Adt33U&P78YPM}qpTZ50j2?;P4q^<*h3$Xvx4XU?xiohZ%w#0^"
    "oLMEprSmZ&-$&=7l0pz({w3hy@jL5TpZ$a1kEKvng_d1r3Bb)#;B&2DKnb;L?%!%3Bx&@#8wk9<$XMhWM}+&%RuF%*)#S9J2NHzj"
    "Ua2>ZJHo<<pB`bQB(~Xlw}n>Dy*&crWUC7VaQ$bwzG)u-jR7Zd+C%iPWjP&|@c_vdK5lOLJ*KSMCl<+wlck;x)wuQu4tR)Tb(`WP"
    "P5l}F_JiT8!4phg?9=uiG~MX=P99gtowfr`n~(2s!L#lCA?!ucd&R4msi~mnp1p^<CI5Thj1~KmzYTW1wupXXB6YF9)bR$z!4GG&"
    "iItDuT>jlSPQ9oL>qG`3`fmekocJcE@Gzvr<A{MX;)ka4AyT=22~dPh1L9@J96onhmKkF*EzX*v*IN2X!p)36L4LxQ4dPo^M(Ey8"
    "C+9My1s>#y;tj)qH!z>_xFiq!!z%y~P0pvB#s!$FE<6A-laIaruB&O}NQ^~F%yB{R`Zp~Hy~)ip-XvYZ?P%dC0m9@?uNAz?0ex<J"
    "Zfvt}o<G@bkG?(oak+yZ2$EO@5OqdmiP!ZW^h&uTeYe^NryqK3*c#~F<m`_(oLVp!V)iCXH(|V;L=$(mMB5vl<14}-4~9IU7zhV&"
    "EJs^}LwKM<HVI9OCraR6a=Ps{8f`$~;F3I9n!nk6qR+JX`rqvT|8ou(q0QI-an12Re_Ce1H2Ne-p09st;Nke+x(ZCdrxCvmQ<?yc"
    "1-s?}29HBP{+LwJ$??1b_m=3foK8&87m}kD|7?Yjk=DjWTa$QmkG|<ADIEz2p>k`>W6UbtQ>B(&8{2JR^q>2~o~PwVxerN+21Xw2"
    "M5>X0*|%EGXcDk1$?l+J9qA2}$}fy<j!#!=RYMG4#gwugBe3+e+|)@rR^gqHEOPoRtkx7~b!ba=YPCBtU2r|=t)-VAkNzo(#v3}B"
    "?BufEOrGA}&TN}hbWy_ds1f9N9_8ZVZ%KLOvD*6s8uN#ABx-}Qx*;3i)6wSTfBdg(ZM7eKNU-N*mv#%PgPq%FX?mee{`B=vU;hdp"
    "&{ITjhr0u3og*vLS6T@RAFT;8HoL!?BY%%6Dd5Fe5&atcEw-5aS22@7+`~*_r9T<_j43_2Q=EO<A`uprWtVu*Erj=ofF`bMkICmg"
    "BDYRa%>*||cqhwCsp$e%j;=mIzG}eQl^)4jmv#eI$3<|G9nIIMf&=0cgekZ(Fg7Y@Nm}gT63K+HVl9LBdvXU~aP#aEQA~2AfT!@r"
    "Hkla4GhcW+6^U<(E^3P2;;vpa5HQQPA{FEcI&CWd%hq;^J^?C2fin+kF=`}h+bsJ9-=bFfiCsNfb<tkApBB@}nd2>YHYQ0~y0*7U"
    "!la441SfVsar3FQjlCY|2!e^<ux^#@Z;1r%Vj9G@(&m5CPlM(l8pk4V%6JciSzNOdWoUg$w{cXRU=wxiNS3%}&XomXi=hy5+?^|8"
    "c`U>p)BsC<8z|)VOpVZIw)WWc+5s-;{lBH@mkAI`YK(xMj9#i9fItHo6@r?~$s>v^A)>re70Un+pZZly-Lppn<jTl2+Y`^#h(~<T"
    "@iY1+u~bNhxv?J`{KR<C>1Pj{5+(du6tEb6K3x;K@^X3*u`il;r}xSYQ;+J&&X4H^o3Gw~-}S`2%`PQmcj7&!?2~_vm0#)(Dk-@x"
    "+xzq_D&dwZR+uo_L{Q`U^I&v59^ulBnAC8;Esok+bduty>LsuG=@V0;uRpnmByFqEqd@KC>wp6Yw?7VkYun2=mEElr2+>8EG-lDM"
    "HUaL6@6ByViN3!*#&y>$L4@DA7-;9sT(S8-E2ad+0WEE)7GS7=z-eFeQH>r3M7MoBcuu+ya6#<Ble;O1;PGk36!)#pIl2O42VYB$"
    "vhh4GfYkw1#V4pPMmxE*0B*qv$j4>yCtAMFN}Y2}GzhmFI(A&Ea{{`+sAC-3e&ZAc{kEZm2U<D^U%n;pQg;PX7KSsxF0y$TpmT~s"
    "^ixD;%-mXzkI<OaROcbPPX`N1=Gmum5MqTWxxWN`a)yP!-hqRNnfMOuP8S_Hh~8Kv-VcO-))SRTw|%0nqE_c3nf!!G!ksE{2`w9="
    "pYUe<KOs5~ww|!z1#CL~>2Au6FOfpF&RE}ZRpfwirszE0SQ_nm%U$uNkAK6Z;sG7c*X8n3VYqJIl<^)Qi(w5yqrSti8rR~rd_>7<"
    "FilFWpE9oUN>UkGTX8)4R^2eg39A__u1c=v%M(+^rDH{(`Z?KQNtzi`olpDX;}nH1G%>}`R;5MrCzuO}dgf;3c;c<5X?H(8ps5C4"
    "@s)&Q%Mq^@Q8-7sSWZtzv&T7ALNbr*(vMb(V6=B$_07MgEhc`$9CsEkY2mt+4;54dOIH24ZxSZCtj%LG6V7epPW8En^1L$QQS3Jc"
    "OXx)ko7A6U?zbhv$O1g=VWrf-Kw0Mgc6}Co;w8wxZHR|7DAQ-seu>_Dqj`o(3BqkKb9>7p#Rk1!F_F=RcavKjDZ?LAPK0+a>bG6A"
    "rHcUn2&P0=(yZd9vYHvE(Ti<MmUIm{6F!)f$`y!CM7v5!T5hw=#nt%1zO}Fqngyy*%w5o(vClk=)C{CR=t(FZAe1;OLV3IQbDI-N"
    "H(1#<;IKold(`h2k{wK5fS|KTVHMkRD=^A5cs@azH=+oH+al%km0*5AtDsXsg(a$z<&V!zh+xsDqC1e-C!<Q-Bl;vVcS|W!B>u*U"
    "q<idOl*~_5^G8&xTOMj#nz2%Rsh!qx@qD*@N1m7i&|oj)2@B)HThMg=#Uz^gHPZl>I<hPiHosUDBlui4zxX5Ultf`fBP<#{B{^z;"
    "whLzAUa1#rbu*FlJ2iBXOFPUPu8)@_icq)-(zc{^cO{w5QOXU_*4nDJ>SPDvk;Q`c5e!LJm8nI-M-#%5&Qnzf<$YH3VvQ7qWQBm?"
    "s*WoY@wSjn`^mc_#2jC0oG#OaB2SaF>3rBnA!%+{EBwO7AC?4JG|U)4Kmg3(Oz~kHX_C^gt#-z0?UbSACo9}xLJmG$&^GS^m<@IU"
    "u{mlf7klB0OPvcl?%&Zt5tad`<*fQQNl)lU<#uWbEqY;_ywS|VlGh1<+7UWf=-l=};#s3>Jr0u&zSo(`nI|Z11?qCpg9~yDQ24<1"
    "Y=%HQ^iIks=$~zVY1!*CY13mFZZndrJwAFzJ_lZ|P9xe2$7aKc!2-|hh!?qHVt{>t7y6x#@zP6}6G>wcB(07)u-N5n1O<ok#nC*O"
    "puHm1EG=4~lMl#8(ZeBrl7D=0g#f6tz4HleCkWofi~1q!t=%Y0TO8&mKVrPt`&@UI4?|A*(cQ7~La%NGPTPSnA6RL;^zF^A0`R)A"
    "J(b}GpMe=VcjxL<+2fiwzgcAAR3Z!~K0m04Ni9`((;g>uT7JVA#C}~LgWl>t^jT=KMqyW}-jBGCXS@2FooY3JoRAsoZ6~3Lqb8@-"
    "&!<O|bT_m;wT1U%UN!Pq>pF~N0l)iC!{#@;hu?@y#d`IYqCKM@Ge_FLC>Y|@Rh?SkOu&c?@Cs@^PxQX37K6)^%l0O;Ac$Kd?g=vD"
    "`xUvuy&V&AvWc|QI8@eYkK8cp1dZuk6u82XfeU=5PLof;2jz#5WuX673x7cD$!D%2=B0cq5MCN}<^&o^t{l4_PHo%<r&HvGWRtQ{"
    "oO_ZL$u!u+HAa`pojdW=vQk_8SFoW9B0Iv!-3;UgUKs-dy$yO`iMx@P{sYskaI$O6MP1Ut#2c}PN%uCKM|Hws!?1a|B`<cte%5)x"
    "U2#1vl+#*ZTgXWugXS2!)FTs51=D&ypBGHF^)J;hELSuD^S{9bKmVNr`sStW)o8CCA2anweo*$Vhc{LiC~QgP?r|NQV1r6cs=`PR"
    "wrWl;g{ATocB2%Zg|CLhye4|C9k|0E?-8_!A*x+G+Yh{mV#)XQ%wKu&4#D4uQKj+pN!GGwuY|6WWb(iRBxzfGE0Td5UjL^W);c2`"
    "G9bDEr*fo?B0}<6J42k}pjc~ItbF;)5$>j+NmPu2r^D3fY<|>1e1rH`{uVk&{w%cHfjj5Q9w~sr-m`C1ytu$d`!{VzdK&!VXZR|#"
    "D;NbY;n7`x;Xe{f0TQ<!b)7H{rWU;ht!55AvP<J{Pp5_-884I*9ciK2+rj@Lcc-w3OC}VT)JGG%HBw3hOL0gJadU|q#LLMDJF!F*"
    "Zf$nWK}%=lTSAA+hv+}o$&bb4`WORad~&yLoRSPcXe@`Fed6fY#_T=u^vYw&Vr;AQ%B?VypNRC_JNBtUWa-e1ra4ogmoUmJ7==a="
    "Gl%rDGNnuFfdm1n0ppB+xSA**Z@^AWL9rDB05!EAAuloXGTgFgYS@Xb1YcG9TCoPKasevPw^8EyKmPM=vuT*49`S&Eg&hDT1sXPP"
    "z!!UJ@Nhrj+n>EMz_Q|#z`}da|GEVBOFopyqQlCXlNT||C)}!UU&AE{fD@J&S7}Y94W$VedbO3U_q*A84O)U;83rwr0Chfr%2@Vw"
    "UF}Ob>yabkC+wI`eyZU%DiOX+F)&drsABdfMCA=O^4k&lL>yqfiq<d{+^$HAE@a1OGbF1gL96zmt4<zDOMHr_7F$Xleoi-+bL>&d"
    "Q=b2sB+Pfq+9<C^<+es{T^|YbZ@0a}+yePP+o`HY_4Jdp#<hF$nbn%f$K2+XJ0tTI^vbT~BX3A{C*&s<%?kY3D?a)MZW&3&Nx9&w"
    "-JYKx3C4}zL?#jEq;i~cai-JA`*xcUov69$8#>f@LQW6BcOOv>-_9vd9OHkc9oJpT#3)gcU}2PB0*%BTh#|Td5OCNo;sQE~cnUX8"
    "9uv70@t2#EY4(^LR=heM$_eB{{$`DPEt`T&EaX~WS67M86tSu$xCK=#Q}UL8D)rGGX0vL3z3Vm51xBW`Rg*uCjx~%YZ3mI;1DzX-"
    "<)2}vxu=^r&n`PH``Hh$Un2`E`38!IhZfQ#eNgG{Ta$@WzhL#)<+H1bb&VZdwyBC%fB|1@`|)v7{ievV3p|bzHo{rIzLIe_uH(FC"
    "OUQ{!Oo@F#{${`b`@H!{ERZr9tmRXvSUDs=kb7IE@UHd;B%8BKKgBfWP{pu*hz&_waDPnLfS7kz@#ub4Kp^p@VVJXH78`|$+p?8*"
    "wu!mUeo`<wNA2(oB2yRyN5l23vM8t&_DT(Z$I%iRCbG%TLIUB~L;8}m@0cGZ9CUMgCBD60U`}x$tfFUbX$vztgk6*?Or4!Fs_}r+"
    "&IbnHB8jeRSj!m$72}efcvBs@`Fbi`ZO@pK;6Q$*(rFRf3$}A^Rg-^99&vTxvU>q{^jdH&A8olY({0lFPk$AnwIz0B`E_75YmwTj"
    "tXv3WChwAol<`U*tB=fe^Peg5QposEUXE09i<rt0$$;YfiQf`y;tKdHtzag12Y`Yc3x4ZbuSPgip$iy!l$QU-7o2f@QaMs*j~#Jb"
    "$`HTvvtY;DO>fNu%uUsU*`*HroZSGgy;}mYQi5}Zyv7|pu)p=x(vCh87Ay~WT;AGOz-h$2g~f9~FbZNn0U%hrzk79DZlSu!Y>}$g"
    "akKqEc{2iqq5FEZhxUrwu=B>D6z+HHF@ex0<ii#952Cw$p6schn-Eq-Q(Q<rQ8SfRlH<3<DW!4deOfU%-4fJEI1;=z{F~Af!&YKj"
    ";Tm_54=qG~D2#eOE1D%9av(}UtPz*}uz6UUkIJ02OP`s#qTXhO%Fw%uS&^-eM3^3#ew;u>zyiXnx5Kq>v>PFSS9P-Lqxm=yB1><>"
    "_fqm37Gr0NNsC>-%czd9MG(}uoZ&-TPw~%Ir=1j|50|M@Er=KQ0m~w!48%oB*8(5+<CZ)!>{m<2UcK4#BW!-!DbK@<r(N=Z4(`5{"
    "UsV1mVF7Uv#xR4kp3;Ozj=*`kr?@+6T#cord;|keBy7Y04)C1?F+`)(-ubR=yQ=nrtPhgNeXC&lT-h_~bLe#`yK^b!^jPWBP#B(6"
    "Ix&X53~PjWtfaV-qD-k|Q-0~J#Twn~sI<N)G2t3o`VO&i7(Ft;@^!hyrG14b&L^V6#vXZWV10Ys8<F;(Yv#SkdSWnEW{Fw%9Y|2B"
    "1~J2%L2IJe&xu(dVr4i>#+pg(0!Py%G}V!S$>#Z-duYPCt-O(}Z#od1$I!@r*fO=|&ur_Qn)7M6P|X@=&ZC%0Eq=uJuthh$!<c)t"
    "QU~w==h$o|`mE{!|LkE?oYk!b99MnicI2QuM;F|Go5o<>^0q1U#Pd7F^n<sE(O@-xukw=Z2a8zy?P*wkyM$hp5{b57@_lT>_)t&{"
    "VyRdHj3%#F4wk+oP$^dEM^gv3HK({iNh`x76*QB&`d)6Pw}mr<kbjyJH3``AqA3diyg{>%eM1A7<Uk=)vhWiKs>!AU8)lrSjdSo*"
    "V{7NVZs_DqyvNE;4l&Fj{ZyAxt{lCv`$~A(z^-f~9(2_j%t9$**CzX4PG5^ZwLUDtlxdf*dmD>OV+CoiWopH;1*|{^0Hv35RP9?o"
    "3SkKTt!74#;wfg?O(3xVKJn12!ZA{lLG(<g0wiTW2X0Bk>vsu~qHShR_&{x$9neg6Y^eS?%&XuIW#%`PmA7x*_np?*VSvK!A-1CJ"
    "nzT>sUFM!x?fwF^XY%b)B@K9q(QoC27GMB-Kh_Gzdo5)W#-$mC^O5xt#>4jGb~RYKv6@5ub$?KbCcRYeMyQwq&Ip|g<ilvtf97aQ"
    "WgqeqKxA(z>B&URu}W;B-r}j>pDHiu*zL4*kv*<c_4RL!bQ82}l6@RZ07I1X3R+99P!Zx2U#+seZl0kPi&@rA&-o#szW?BA#|{VX"
    "o;dkz#*)vgMx7uizhgE^!~x(jnqp<Ar5}Q|igpl2l+-nI>kh1t07y~F3P7nl(>8GPHpobpwvl@lt6P;qvuryp5jIlqm{$x^EBXr_"
    "!gV8I24B~H8j4rQ?6jqJc6Ax)g;-10k&nFR0a-zvNiAQ2qX3)-`4!u4C!!v+0`hP->ut~NSIX&y&SB6{X<A_t8FCPu$A>F7FmYg}"
    "_sX<KVx;*MUw?A`D<w(o*Mg|Yf<!rD9CLgX$w7GTH}USp397te_M8{n&@$@EQ@BhAZB^I<9)_0A%h|o5S0MT3@OGQ3hWRVZdWh<O"
    "$JKoO*-U|Bz?_*t>>~60PY#Y%Tbjw7W-8BHI;s)I^01@@whq~Xw}@AtiX?kjePAmP<3Mz1#qVEj)<k0g?1N{rytXZX0k>ApG(NF;"
    "QA@n@!!RXKa-wJ{!`fz<qwW2&Ipsv5DeePWVVXfH0O6F?r|%sOM$~9~4=(9alarV-1TYH4A>i%T>7PemP96?K8~km`zG15t>Pvl8"
    "+H2{OfXrBl`^)20@L_AR8n#MYi|JeuyJL-SW&eC-+mT5Qy}E>*ajsMzKot+M<mt-&hCFe5tXta9fT7K*WNX#iEUT~W8w8hYUl?MF"
    "cWjx{0F@imWf~W!1t2}_!|raEm#LXWQ#Cl*C)+uaT+)7kxWh;tu`N=xG1SbAMs-UgWwkH72js&nJC1MoA)K%8-`i=-cm_8H<j4Sj"
    "afY-C$_tq;Q`Lj)oL2R&AXZiEUu9G4kpy&kz0S>ducu!-?^?omLdPCRc4RT+<<nZE)gjBcrpXuq6%%*bFN0~;wwOU8o3+Y}xt0T*"
    "y%gVb4w`mtKTep`_l2CX89`XT<qZs>B}G9h%?QH#*pq?;P(eCFiA<O(k$^ZXLb-rf1@5jV8pNlEK@Kr+=-S7r-(GCwWbbs}p^C{3"
    "TfUE!xdjPLN4Uc$5u9LULW^pPS1u=?%dGCKvWGf<NPv5KGy-tvW6CY+bDcu|R(4&)ePmt;ZfSRMQ=*qEcf>UWnqa}sZ%|y>ff9iN"
    "h@b=o6VJX=(SZSo@}AC%%Pgi1nR2^d6OyG`Aag49W?zD2y1&K2@xK3tsMyhn;S}O2VY@PO{qx?@%mJHtl!>~=UdsxFmIE@xWKW?u"
    "@Lg$q$47&P3e)q^J9fyZ5xJR!WYgdDnbe^zWWPB01;+thJujoU6kU@^yUCtXhvO5q?>X<2G_pw^CGNo)#ghi5UOCw_K8$Sr*!4<f"
    "6T<^5l&aj3QDjM<Xi@b2+)x7~m+p=hr)Ss9pX{gl1^v@6BPp`OsH&tupJYo5_GKoQbChF1@_hTQR!R*rI~Kl8VSo6nZqZm>jlzbd"
    "1B1Xy78;*pL7)~+%mz?Vy_w28hRdv3&^7dnWgfMOxk8*5gKPjPRN#X;iYNVLjH|8pxbAq?FOxv(L9sQXWs5`WQQ?jj3w&IMZb$ss"
    "n4|uThvM({iND`AzkSC4-29_Re#a00WCJ^a9Re&)XbjOyr7S1*JOeAj-Z{QV^GJy_=oKQ4*ex*LE>DwYa~A!7A2vT@>)iQGuR09f"
    ";(BJYmHA`g{TD7uh+3*7M&oN~S4VtH>}2~IhTaDD9qYky9dr`!+e#d^;oGVga0qY3yEHLyX9(Gj^4MhR)~#_CTr<AML4V{HSoR6K"
    "ed6G@Q=>wPU2ZN!M9KJEehg9L%pPniK-qOsI{wy^K#klFRpd_4DB?o96Nu?;_N(}|uOkeZdc1&LMR|?Yo2$eo_E*QGMv~Bb$Z|~T"
    "JK<tMsIZGCM7btwjK0A#6U3m~mg5giX!s<OAKHttbqn^|dK!v>${Q{Vh9mp;N=#Cw7&p8C#S^vE3K;P`DglPn1y;81LMJaW^qQ0B"
    "STQ`4GQG5=lQ=8Fi`NXv5dgSMkxV7h;(8$`HrIby?c(J9#G_k~i!W-wCcsyLoM^Sf9nkQARtlu~n~6-&7No%J2&GoLAz%$HWo)Ml"
    "T*q_AG8{s&h@#aTay^=t(C}X!0{iF%+{wFa)m%s-92JNE;5}OZyH{SJ6^C{^{#Jh4`m)Wrnnv!#YK5*Wh}bmWmK`wmqm|W%+tl!B"
    "L{*nAZ|q6*)!+>Gra@=mhh5iiOfJ|V{3!*(pYQC<3!!r$LI<$AeOpT{datjwy<-mmbFLmZ5?5*@NU;b_d-E|OMv?q^JH$tldeL`k"
    "giH9%1J6$kV(o&K0T74z7g7%qrU!k{emJqoo%guHf6SaoKbFDf<r1T>6?7=ZGcbA`Q5u^PNKDEN%6>SMW8ZOC44b(B4$d{Vvi%2G"
    "(?2o56sgKyI&B7afhNC)&@cB$dUejG#SSC5M)#UfKLFr^0!306%j_HU>b!|zyXGzYdiT5_*9eb!?f%l*{lcRLMzfa*DAoN;vS@yR"
    "CHDKO_MNCpSsi;Oe&FfbYCK#Y-?9Uwu=(~^SiIAyH*W<aT*(-Etc+%KwYt2o@U1^3RQWvnf@Ej-CAOys4aXoK`y7Q~BZ@KHIH`s3"
    "2?eAko*4(ItHwiHJA%kdU>}x~1dW<S2zdvlg<Yy2E><<3wAm2QD<27=S)^q{OsJz*oZh?suehzev&T*nj_1v5Zs9ZeY3sBRPdlE}"
    "x6SXABmH((ZwT+OjOCMGOL(DOLZf6uSmqI502hR-w%i`l9m7M+=y{0q`PKy)AoyB!Y+ke{h%nkZJD-u~?mBQAW0ZI$J`LlaBe%_N"
    "7-Zbtq4ii-IoBg|xdy<(F_O;rJ;8d3g&q3WSUSa@L#MK}Czt;%fX_MPOO_PTrGJ6S{lJ`qCje6sj)vdW18&b@@SS~luNv(g%WSc6"
    "Y0Xv<J;O~UCx{EHQ~Z1b9Adp>d%CFKAZYuaa7h<A0k#*%j;yX8^X*q`6fARgM!427(Eb(I7sIvvze#%LkUZ0D;<-hySrfjt3x4vh"
    "cCh6VwXA*>@%_B(DJkGO1Zdj?rtmLN97iNwU+r!r4qc=Oo<CO5Ac;ER%%n8}o*6I<)A3D17Ja3qxL1pu9lv(}!SsOM!aJ64I}B#2"
    "(x8Fr9jkQJ1kZrQgg%k2otiC}o+wPLowX8}rzW1n^E>SP{mru{`>in?sk2apyB;p<#+Qc}C{A@KM$jf9XCzY-T|w;VP($gHzRP(A"
    "i1-1cS_il@mekC#Eld0$_YECJ&WMqpLhC7on$0QVyS*9V8$N=`1#Qdh5q+BpFp<R@#TlKB6V5^P?a|4u!&02aw%zjxWWjf|+@jmW"
    "$_(D2AILvOJ-@%;x13C!vz7vsAI{;-C{*b5{$M=`K#Iccvkas#LY267=qd9OIy?75&ACe%I#p6uoK1DDi9rmaJD%gXtd{0#{L7!5"
    "tmTw!2tL2AE)MR(0w80?KcEXjEaS3jVs*H7?9{e*XMgiM^IvY{9rtiHbhZt!1$G32LA-)(#tBphbY9+bzYtr3(cR&IX_)@98Yu#j"
    "+D#TZRY6EuYBZp8Pd;>UMg#?GSMK8y+qO)@MT!z=5&`YB%r=(%AeOAQ94rO7^onADN>Zvzk)p$i&cK9V18*Q9KgOt-0<<PihMpU2"
    "4gQVH3y0i{%K&;|KX76*`Wy?tKnRUnY<Mc2&>_1e+<h7d7{{3Q>(8Dk2ymHV%~i2waz(??%2hTiAwI0{OV%4?+f{%M_GHv-->WO|"
    "ghT0qtHq<ooh%Tux&jrSTk03IruPF!*}zPWcCUO!%7%%MI$)7<$N_4W>L(3qJ?PQH@ZyvHRq6O>0Iz^(%DhzG9v)SREA!?(Y?5r("
    "T_B2SB}WmWaR#MOFIERr8z<O)5+^;#os{M=s(;kg)0-q_`ba1rvYN;AiA_j%FPMNZP9+nO#a6bRDg1dvI6M6E%`-9@6taJV+9EhO"
    "c|}9j?(YZSWcc)C4-5Gfip35qit%vSsRPAp+gbvilZ2a+k;>LM^k_y^CRzJ;XvEZx?O*C(VAodVE`jD2;4j!AE6}H)Ry#_Ns^i3-"
    "1OeGTDhVsuKE8ChFU7!`q7P3brv_0h&WqK$n@)_8$a^Y;a0Y(up6vY_;(BRpZKt|<BvmMg-PC@i5K1FG@aR8?Z02P>edZU~B;3Ft"
    "{rV?+PoSdPzkdB+gWLrpjTCDX8bYEHPY?OuErq@~b57FF5Ve&-@#NU4fs~tT#A!;<K=*|z8!e{+w<_wT1R4_9+hmhiQ7Jto=^uC("
    "5m)60l0!xOn0ibVx9yG0ea%FlCE5Gbo>vrpX!^4246WSiETt7v_#N~eIIYk#Oym!h&eD)h2pFM0c?0jghjPpb{MB=HiL`Tz-49jd"
    "ElwRaz8g8GKnsQ%$F~V{YLZ$}6Gi%bLJBrD{=nvKLmq7-MX6}r<L{~e#-w*q?2`l~a7tk<IX51Ig*&YUIEVr1-uCMtvbakzKh0xl"
    "&l$4Uc|C#KZz)&uRFP>cb~!|aD@>;CCR`djfzsc_wJZ>j>uTewA7Dh&gJb)L{RhSigsBK{19s^#8aU>nS4PG+xYKTPjUkhyQHBSz"
    "ISa%cTFwCn&~4OEJBt}Pk&}#h$HGKzC_#8~=&nrDaJd(KpdFoKKyO8gMzWkN3D!%f@G0b@d?TnBY-Qyvl6K*OR)`~*UQgq2)jPe>"
    "cU&w<`F~^8({P%?pqRg%WEo%&u8mLa=<e{19LL<hK0VcLis+I3kEyL(it<b&kTS4`T~WZFVk;Zbc&PoK(CZQ4NO*XwN|w|Lf8($S"
    "hK}-WlU>&4;F2~{(8PD<1X_Uk8<kiPebw#%&a_O`X`peG=2Q2)C@{)9wHAa07`D?<J<_xY;kGnoo6#xG*`)P?Ydud7I2)d)q;{EN"
    "K5KUKD%RXHl{w!90Y%TtP9${BQDv#XPpM)MnWqt(4QdPe7qP|q;D=e-dJ><^&UMEzA1YU3$=dqe`@D`DvqNHm2EGb{4J1@}kKj^J"
    "IO1v~^ynLpgr9j@AY*5@xe>Z{_qQNo-t(H<NXMu+(Em%`=)>vlq#TPuge<kf#iteyH<mZL)ETH&_)!ghtH!P2pXSDXOyXOEsN9q|"
    ";W>E)ngassHD_^Fz~va-GmzTpOs?gbw9D#4)lW&s0x7z-?^66GZwcZ!N3uL7ZrY;0=TU7YYA8S!VMAGB%3t9+sg)}JG~AX)s?*(E"
    "0Zr0(CyHKCmZ+9XeHE1_nkd4OF99yElx)(oG}<(BIpP&-(ArCLydD*kAYLB@n&j<xb)f{yv~a@plt=CF(YNVHWs|g^-S`!L-7x;{"
    ";Z&N7jV`|<AYmpsj8nN{d&>jVSpuCVwtoP50%dW)K~SqwETi1`<KH;Cu9YYhl{M-lEns;@!N`mj9orV%f63u|PW2R}87$c*(F_U!"
    "lGDN=A%|0lt0z)j-N9qdRq`r+Wz_fCMO7sUmRmkE+iNLTLP`Z0%rdECi-8{l>5<&MFVN8sOJXQ}!H`5}EC8vq!EGp`_8>)_yN&Cs"
    ")7`%2w1J{8j*M>v8Cc}psK1X#necpO1$Pp%x~5|~hOaYKozk-B1P)QAB3h5`XgE^lT*G9%ZI^q6$z1;4N-q-pF_u6*Ijf){FT%8|"
    "@<64NH(Vodj<})e<mzfvLuPvn?Momg{h@N2i0=hK&aDBT@p*$34<J|z?<`wIZQ%lDG+OWS1`Q<KBiRBqJ#YFW&zr9Dr1%6uu>fl}"
    "F?zD9J^5XyM4MTN)XhY}RQvp~YFY#tZXR40-9<m=TNonwTK*5r=XB--yfgWGaS)6v{rWEuiBi(Th?W3LUlI)rkJP-3E<W-}D`j9S"
    "TR5*+6~{TR9imT{d&Eg(TXJW%gQJ@e1X3Y>O&=V$B`K-!gND?kuFgm{`J3v2D`5pvX4$!2Gok`Cz!7&p7c=k~k=1fp+HWK-+;hiv"
    "6U`6ef0G=b?bRhaI|``%f$lBE^T-lDaodUBFVRetD0KYYbGh+whwW@n@OYD7_$MSuy+ey})7!8AShNxo_r1&99ZoJ~@MiQJxTc~8"
    "zch<$@1eTIBw7ul@f(+T1%O(C&0WIj6jSQ_WbgKx$Hxs>*C)yQ(bSpnnuuP-@2UW)S1GnII;V1xC$b=xQxgL#C)8(3*G+iHbJX$<"
    "=iEXn#ecSvilDk2<7orYm;M-H0tN#a+1^7h=Q_9u3QTFB(vx2yc7@-E0m`X~dS91b1rs7^<%(JrS}{R*9b~l<{s|IT93JQO=3PY_"
    "<@U-p$Vk$v^YdAaQ3eAGuzMP&LK~_@?o;wD&lcrZCON8*q!NbxgT$tBT)EtysLlp_mivrLC(IQA)4P&u8WqT3XA92BwrRw_;^tsX"
    "O#BVZ4<Yd<?1asoGE5aQP$|ftRtt@-i{fd=rrZU%44P<vbNSg)+6q;ev`^|fUI--lVSYG4gKaVVxo<Wfb`wZ(>?d1DmOqVomv1)n"
    "Mv7xp6vNio>MgaK%_sjUXP(2}pxyRV^}R}=e9pO>pfZo|L~_NJ7A)3g`uE^t%kVyM0YBX;nFiPo-i}ppx-QHVLtlV_sJv`q<qRlG"
    "KT&1}s824fUh<D&bYDcS(PZ=WuXs>T&?m5G+xOKtZIZV|1eM1bl<V3@&F|t}$3)6d8NB4!ZNf1wubsu^iOr}xP#!O{Ft9i<(@!jP"
    "TuD#FP;E&uURP@?X}HerMSx==2HzUaU`*C9z@`@`oq_s7rbdZ7NXiL>KY<QV$(1bs2tW!r-53_PI7ntI5B@+-b>}g^GNO^}21c+}"
    "V)Q6{VgGki<%1$N$V|@mQv=tuXV^60yqaYJp7<V%mTb^+J67zIqr5^J^Au*Bq3-JigWiW{L=EA-TTrQfw4cv~-{+`bz*e^~rYlaM"
    "(zV<IsDwV#g2$4*bi#u|T*uWt!>zIL`@-i1J>}2Oin+z?Ic`eFyYwCJ*A*6_+K|5G(X8`5(3l{9=ToPZ1YgGl1yU&YepV{kPgmT<"
    "MMew?#>{_vE}1hccX_tU^b6@bdzUcxfKs5~;52Yd$uWcNNX`|_zr?D_ZlRJw;|KL*^(JY0OHTT>3b04s)xZ`|Xl@IVl*JC_5RgPV"
    "Yw79awTFh>(Q(p+BV~G>E363WO6STo#AtY&6m9@oEGJCXiG4wOP4l96Cep_o{dIWBK=AvTERNN5t$VD%)ZNR)SeEqUE#QF8<Ru#w"
    "R0oN$*_)C#?TtsbG;7nmX7j5=&*h5a`;J6tq$JlvPwfbunVjZKL)=G*RRhZ^Ex=*pi;T?r>1ZqOj*aU*yjpe&R7IPLLN1h9!8EJG"
    "o^4ugwy%HX|8B#vQkKlDrEUDNvfXFTHgE0-)Y&y3M_fYJ*trN#?Jln_6V-w9n5+}W4VB-%nsYf+T0JRg#X;VTt7{?;W0G{ik&Ca+"
    "^=qk!kOT(n&e>|h5lOeJfp<yjnEXRvegbdvdlPfViXS*KMdZ)8;38@%%QP!#ovCc~MOv=xfp^jPDxDIy&2k2T8c-#2HQIL~9mfKk"
    "sH3;Fm<m1#%Mwd(q4|%49&dvsCDflOUN_PbnU`Bg=%1wp4MzKxk(8I5)oSBoKIu+4qbz*xIsJtY#$op3)Wwx+&@2J9cTHq0W%f(a"
    "a*^;~M)ysMoH&JOY%vffI0o{6_YjK3COf{IcTQLNDRjt$h2v0;9R4)X!De*xKzDq$KVQ-5(z<S49QO2S@$=Ju`&vc2L4Zt#s3M=b"
    "E<HPmDTpR}e{rK0!)Itz7{EW3oJJ^q=5N%7V%lQwBn>M&J-Bp*fiCh|GA@!_2Kv2jIeD{8X+O!Gx{Gq){3dV$IY2~%H}RNsvlqjb"
    "Arc0@!W-|y=M8H7;%OD}h#dV9Z7-P3mH<WLB~5(hy`S|pH$Ocisyg>*0uhg<m`~C|E6B;os$Qpo)vBBQ9jd2R?H3!ZX?nTY59QQY"
    "psg`<9^8}&HD0S)fi}RH!a)u3Gt_)3kl4bT8<Isx5S!p8vA>-RIJh&&CFl@m0t5b5$MY@P@?gKVcVt&h6i{c8P({7(zU|69YJ?(*"
    "LToJnO*zO%gGmm8wxo&?hWcO$oz-UlGH76k6EX`|9ct<MLk2-iW;w&?s}2g(d~!I4y{*uXu1}3?Pe+}iIE3%<9V3A5>s&%4at1ll"
    "HD*|gi>u)*mWJG*S@BcMTWdUd`e3ypasGx-f4OGXAeh<%c+JJBhpA}Ao901$vunjWo)ldX0^akUtK)8&1=;{xTBB`GJi=+{MZQAD"
    "HEt=w{i?o2w6VK!9a9ZC=<NY3KCnTApo!&Z;s5&3JjZ=~GM5cj$0e3K=Drrt5^zI8DlDaE*te!G+KgSytiZBes^dSYSbS49KSZ%)"
    "mxV8vV&}Y4u62cet5Fa^q|6`gQV1GXbwa_<-~{6oKjiY5bUn%V{2UFGsO*f*1{{DGy;S{8{9q5!voMi!Jo`@xut~OyD2Ikx9SJ1;"
    "zUg(jA#tW;f`TltLW2pZ^GKx!nQVjJ%vc$JSou(ur2d~dt-{b7RCRO2#qq6B5hzKiuY<?2A7b*e7;j+%mZBANVkZLt9s+WRNAeeF"
    "BMB>k00%$X*ePbIm6cPZ;@N%a#er=}{OM_7H~3#>^opF_56(qrFZ9onEyFf{<Zj!xvU&&EQki!sLCEJRIYXNGp5A1L8kEJ{m>xl&"
    "JI*O9I3Bn{J068?va5KnwT>yfqkULR^zg50qh!aRTguLsu_jxz0XYJ~^QJUr9T|@Br@iHBaYNo$R(8&Pf?h5>smY_F^}>a7BE+2F"
    "!C2?iTjh@4gY*cMrD*J@;a1qh7M5oFV_42i{`DCS>h>f(lc80-#l3OVUJWuFWg_Il&ULNn@Nv4*7Hmd|kiJa}&jog8M0FlMzo96w"
    "=q0IMMmNtA4Tvt#4+q-a3LSB@BqBDdU97cZtMh?>1&?jMQ#7$lGTlC-%UPv9`>AY`Or_!CWE$;8Ta;{|3&3T8)J!honT8A0CT{KP"
    "Zi?BBUx!68ijCda?!HA2Jt?^2>?^nkur<O=<vKUcm<AZbBuL5Z#KWFrv;T8uK8Me9CHGqkQ-_X4R8TUQqkX^zbHg}Fcb(XKV-AcG"
    "mCc?8@JUiFrcTFV;>LK(o`uQj$aZ<hQse7C#2Pr(6Fb$koV69PJ+om`Vm462&hw(3??%rwq}bExN*9TTF`}GYa;lM*i(q<0b8<SM"
    "%JucK$kDkLoV^ERoZC;G%@`Ca4cbvkgXh@0vZsN^W~ga3E`I8M7MmcF)ZhT$OWusq!IUt=8El(!=Za>ScZ42i{H${`cIX0{Ikp3W"
    "f-4LiH|LEXDrdJNz+rNM5-|R(vqb{xHQGTMO<5v~fgyqkT23Y1x9vAVjovDv!PlQEeYLMpx6Cf+y}hCLRJrn88y)!Io0km}bSA-c"
    "XJ$0gGVp`6y`vkms$N#muDD#b%OLE=VHh?sdjM!EFW3!**JP^_Qc0=G?3G9A-;@G7`2xGAJ*9<l1?_cGd3wjDQ=CrdSgW~@JN7C;"
    "W6m(QF+x|%sA(0K?O7Z-lcc)?)*KQQn2`E+YbdUY5tEu+-3o;9j4_w64*OHa3+*3)Fz#Gk$Jd{Y{m{cb^%!J$lON~C{jGX_@<lez"
    "5iV)3g%TCi1DRmQoG%$0)y_RGQ&&8#;v>U2blW+Uz>1F+I@8NxYfpv7ZSGUfh9`b|&gIj6QKu9Md=$06(ZB$$T_wYzDJW|lM0%dw"
    "wdpuXL}}*HII&wY$Z1Gj0?vQ!tMAGwpJufhTXry6`^1D`-fZ4n8XI}nKz00Ob4Z{59uu?gF60ll$(!5uJVi?iY`C{?8QM3Wc1y<^"
    "Zo4Lr$($@H+W2!*gfks!eP9a%1!uK5(*zkzqg+k=M6A>~{bQ=&FqdRs|FvPVqjsn*g~w)K&54w_84)hgmgi`f*?F>WJV%$MX9(_i"
    "tR5Skp8Jb?Gi`J7)&m-Xdqm#AB9DjHoP0CIZRPOV=N&(c_3l=Lf?AC|6oeHyr7UU?sBPg}F{M6Zj~boT4O!d?+IKY!Gc)&$9i~Yw"
    ";0vTJxMI3eAzdEfPuT4^FqpQfb+^5IixSejlK3mvzMWBUA6M^Q5HT8BM@cN!v&jL;YjVKp_e_tuCYHH-8pAe973iiqV3@1^B3|Z*"
    "9v{^~PPD;AHj8~<1?G?~l7yYwvi2o&9A+d-M^=XtpfEsZ12N$(pO)>UASbViCD2x#xq`Oev6+V^r0l;Fj-cZam95NxG71uUVlX(C"
    "_315W8rdckX&XHFu_sG!MqRi2*|2waQsIgHNzyc~@?Jf_b`0OX&MKx3%KoVLiGrUt_wcbNO6YvXL5p(z9J9b7nkY*na!Dd)jmV>O"
    "rFX78Se9&)#CHTQX0)Oja&T?$G(mGxyoA=Whi6dMcmWc)p$^(&{*Le(_)L-FP3%Hx^7)3uF7$C^Q7w~9?c6#>awXVf@BY0=F#>0R"
    "%IJYBt9@=JcokBo3;L)RZ_cE$ZmyX;BK28J${feRb0I3b(Oy~vZ|}FUIkh+lXH9fCXq4kg&Za5bI4|Kvz2(vLBPHHJ4nQ1}*;8g&"
    "W2=zU19jfc35PTGZue@WNnLGhHL1XtSZ-MA3W-IO5{fLtQ=X$UN4phc8YDCG#GAwb<|rMr3s3!FFj>azAJ5y7bDE6s7_L{A2gohq"
    "^YQhk{dP%+r91z$F2sUUZ%NW6Jb|7kRbS|?gf2UQ7`3_zJ*@&cC1LQcA7aOc;g&$6vpRv~K^-wNTP=>R6rQ8iG}^mNW!#EsJB+>-"
    ">7+j5Fl>DCg)}>(C*5;tzj>{^UzHO3ApVBfj<w!2eztT>t}sbTJh{WYFM}5;zh~7pw0-=rWNfNeC|>n@=$e?RtBrmF#W8v!apNg7"
    "!X^$a_&=1*p5=@a<m&YGzhemaUuuC`quo>>vf=3xt=;6C)AlHYcuIHQPhLCg{{SA;f+%62tHat)YM?ng&3_-~wS&Z#LGAgMUpjGU"
    "wE7}=)IHJhMlM=JLNLF%tjw|^*4BURom2H(Gbo<%bT7hbaArOTIoDn5cF=N895-(2VSxj0gh57<IJFqyf?)?9B~Pc4DT2??f)25k"
    "v9BWDBC{ok@~U6~mReai2DRZMx)~FQe2k^~C8AASz8&N%92PrJ#Gc*QoH$PW`#~%x-<&5HaKN@$Y@l3(?F9irWV}Qp)EG|CFp#Vj"
    "`lE`EN&~2ylW}~9Y8q~;#Cu-iN)1G{vKvvi8m0D4K55+fS3C4eOv}}Ru4z2(XdC1!K6h&>&tKJ_!G5sA;e-8TjcEbDVI?~{9CxRh"
    "@r-M&19mJSwhi2$kin9Ff*XdR-b^>B)IL%p;X*FS*f3X$>j1H<jofXrB}2GuT(+}`Qgn*0SUZ7#+pu@+QgwI>XyU;h9Lmes$q8XS"
    "7<6$s+wd{pbklE|q(e4i{FQapYJSi&DpWn%M;{VUsr_I;d(LN{iT5?!|Ct;ta!j(ag@P%O!Ba&tC!U4Q=}TUeRPM3IjaIqp8OD}}"
    "D031`Ti6zquX>J0J6*V*DA5z(^{$gzo;}!SlTaS%m5$X|8X62^D^AriLi1W?4|pTqKq=c%-4@j6iDHs23C9<eM*U6OuBy^(^wAnQ"
    "{TkQbRQjddWl|-=OE_rdvt6kCfWfp2w8uv6#av6<V3sW@()y9|2!eEVs@!K}W3g3b-}I)&95`7H2D`ech?3Vx@+-(<<kd^5$o}F%"
    "Nwgd2dI{ktuhJbHBi?W;g(l{M$#&{;t|uYunP-4OF~+uX4?@hl2xSnZ6Z9_M9Ee};DM#gwk}no8+)?tUbi9bjl=4bk|M+EOb*_?@"
    "0e3><RFydzy0Q7o;mvl^ku%1*&LA-VQh?@<>JdS{W`~FQDdw-W<nb{rgeVDlGuQ!u#N1_W$SGad{vEgX=iqfJ5HB!<eNS*y+#biv"
    "=FX$Yj*a$y=U+!O)#ih!pP-`<mn;W4xT=pBn_M-19vnZ0>G=ECKU+yvfBiF1L7T6Cf^{1_hyVGqMlEc<{_Ma0yj99=zy8||fU^ld"
    "hpFzToza`Ge{Zf||K7>0;KCGg^YwrCT1J6xy_>K9fVjuz>%Z5`E{N!V;*TWP2<tiKivhqwo#^tq@}!na`xsFHMNtVaR(qn8(jv_k"
    "X47hdj)n!)iFVcCv^`3PAZXOUQfjX6($o%+J4(<PRcKovZG#nVEnHn{_2y7k_!CfFcjCw_XQk=j)^pK~dwy*zCGIziYga5UWM0|-"
    "`@ayEpfmXB$mknk2$*veu?H4z(T1*9AGxfgYJYqDRUJ;;Tm)9rm3UH}1c++;F058qo~TTdJDz@Y<sI0AyDvizU<)b*yvprLanx9y"
    "1O5!#GPz_3r)Z*=UMHWnGK}0E-$+(eIs?|e1!Iu)LCcGU29!NR{0oP8=*Y}dJXC?E;v0#Rc)@Tq4^5SX=8b0Jgt5~CU{DH#Ag!t>"
    "xIP@>GF?ybWN@i92BT=ZxCbMUuquTb6+SKdi2)DhQZaI4*I(NRS<ShFRE6^E)P0Xv<(P8E1USrPvy3zLbq=;IFgU^pjozq_*sR#1"
    "3Otg~QFN2Ti;|5x_7@92_lwYyBj%BSRN<v@;#Sh>V)oZD=>ei9+Y)Hgdfvj-G~%IeXW*H)hyk_3m;1_L`;!|OGF#Yv!eev-l8vH%"
    "KyA|QmvgxcD9!3>i|>_36biBqh(v6SqcHq9j*nX5Re^)@1oRuslCn#zPP0NIfb6aE15vmx;BN3ym$vP(@6aKl|N4Nbb$Z5%Y^8!`"
    "c`!<#4vXBElkj=jg~=}FCl?|DSRV<x!8^!0l2GYTl{?UbvkQe#Uk2_Yr7~Ida_d^3I8ZGOx;d1_^NV8+2v!w44;WwP5zGS=61@s@"
    "UlaV{Jt$TCerixa5z&DR$bJFC?oW<okep#tRx7{}#9p!7@qg>YV<QoILPPG}_~${B#Ifg6%s6#Tr-+|HD7Gj#I%K&}%>kHUD7C<A"
    "tu+)F?-6II+yrmsntu`lsOY?7B*p=(SFwZlXr(7+&m9Q*fsbR3Z655hw(W)mjwEA6vKko0xD<k?Zpex*#Mj`Bg8v`%iYOx65Rt_("
    "5<O)-nZ$cK^48Eoq$B6usVce|EhL<KC&!HCcC{3#p~59;Ecb|7;ybxBsx*9dL{gwNh}F@&O%1)|F?Qe_u4OaL=iP*e)M_PwB7dC)"
    "tV05*c1c0tBd@A0Nnr3@L8ud#Pu90BvJb9HZ1Y-|3HW{bq26l7sGu(A)d7<wUh<oT#A|*HA>x$^tz2sU+d6rR(*vw`ATKQ;eG~eN"
    "Kukuu|DUdR+i_gku0*MnNM&ZN{gELuL`IS#RlG<^z4cS${KYZsgZ6H~-DtSshlbHF<$ms8Ix)tWL8;cZ0eh{rt1=~CB4*6XxZs@{"
    "JwH=Uhd&upW~Y^tE6K$ljKe+54`rqcCOiaJ;I9w|^LDu~3<-(x03!H66!X5B!a_g^1$btk3~difVxEfShmh}xMp|8JJ;umbv9FOb"
    "oP7`!ZXlYMo1tTM9Iy4)KlIE1RTCQwcpx7NT|LO$8+iQ6vdj229f2LzB1*liMZ1`>6R)mylX)JZT{jXRcXDmR@`9+H2cqKt`QPE+"
    "{xhXAD?LBy@W#|V7c+~Cm1r0+!W61|MCw~S-hk*VImY9L`x4sADGW|%*sIMQFR|tHB*!9-5uR6-^U=peP8Kuqs3-2cq30r3s~w9t"
    "o;l8x|9eYeSk<_MOoTDyC4D)1emRYh7|yk}LT6ku?#7FSu3SjN9NaqnvfzKs1yg3)k-@Gwi1_TbDI0&T@u7b_`<YfHfnG3?VSo~4"
    "eI*Ix<I-$Bb;OcY5eU=jk&7F9LKp8l1^<#EM!Tk!vYu;q@4_)q`L(l@;GlA-+nSz794eSaD#KA|6H_TLV+5s8uyYpIjeBX(QVCc~"
    "3v0HTNr2^@kk*u*gW?K{0RCpn1CSzT+kBm&%Yt(sD*SLPLP;ufM)vW>0x$>cm|BVT<U(@BKH)|8FPuNF#h5<_W#jwG^}ji4TgI#g"
    "Q_w09lLscSe7gYQfsYWQ754Wf0E@|!WrR@U>aHoA3E`{`cMN4fdBrE_1i-U0@Ft!acd;VY2`PTgN#ntv90a*L{t-n{#QLaKt{)D!"
    "D5tLWQ#yVKr^BT~(kDL7nh}R5Gt%(cY-~7Q<q)(ExRr*e-<F(EW`F}b0Am887IxAMt=o7E*ftOFSJ@q4f~{6My6PG$q2ZHnKa!p="
    "-gy^zS8)3f#K!)cD2<RX?w$8N+cMPxp%B4L*7!%vcGHBcWV+xp4y#(u?0R#@MhsTR2b&k>-+h?W!RS*mfOgU4#GyWujyoWYN}Uli"
    "GGYJWlf@h|7F}`Mwqm6qYk=S*NGfr^A1_LpxI}B<ZpXx!TkL$p3g+U)8eWZb5s!yTI<sg1;AbAz4Jwp<p}r`-#H#>QFNi$Bx*rIH"
    "^O^m4qf{LEF`{%?={hNI!U?y(O2~v;`R3UAV6BEN%+^5*rVURigo&0}7~z}Gf(SZ^OWkCcpYyELO5qP1csj282Tn!R%J-eEJO#~i"
    "qv$UD&$LZ*?k+NRPbksAS<0C{_DX|B#+@mizl8Frd~2)$I_k*PV4!^gxUiQ>l)DOz-cr7O=?xT&wTqb_g3#HW2*~7dn;GRIV9vJg"
    "1TthsMErxi-pL@{Pg`yXUe)MS<}AirW17RVgxYxVfC`dT-7aZHS}|Ev%9$k9&T4IpVaEq<M+rMJIO5)z)EKJ-qxW1<6wwDOwLoXk"
    "lC_KF-@~XA0A&Son*l|dfS+V7J!xQX5VF{?oqvLXcI<#m+fUEz2EE`oUlbeqjVj18e=->8_FaIh_%w=Woee>@U%D^^;nxHQ1<V>4"
    "ClECD!ga0O>>~k}S#EGgI`t9q<yR#^R_WS|{lGt`)gMojNlhK{ILLH^%qJ*V=*Ya4$O>AuOyqn;lFi|UTB$+}SbG33_lT)`HlL9z"
    "qABA65raaOUAt;~RSfi<>@`u%Qct1U!1)>)9~OZ`tOl8gCBS$_Jq9)g*@2j!za>$qNfSz7rie*pk9Tf%Ti1JFhc~7(txv=8(cu0}"
    "lRFC6>!i6uNl?Tja)jdN-tgDwumVZLC*>d$#hC}T6&)EZtuo+3=u<BU<^Euva$?w@_-#OG?&}6`C!h6>=zDK{5X`P!yI3Y;T_yY?"
    "ybrZCjr}KigM&eAIn4+Lub#Y>0YpA8t+$qHNA(hZ^`w--s*Sg=F`y)%atXk2*t<`-K+o3M{<I3;fPBq5XpC@(oEP73#u<l69T54!"
    "FxKl0k~yMP+xSr>dsfh^rzcwgSk3VA_o-RmTTukPXdn)=<M!qO&T@TkIiRo;7oAg6IbfvPd-LEBZ~aaPb7I?wBGqwJhwDifU?tdW"
    "IfyPmK!IE6v!aGQA$RUYTLz~KaOYzh-7t6bz1oE8l?DaYg1u3@DpUXyqw<x@J<L4NQ^l?Plt?&g7?Bi5ut#ATX)}z(faATB)up;y"
    "<OTr*3V31?kXqZ|0|s<0MYItmS4C#=?kjX#FN)lgBVU(GG-1m+sV1mv$AKC{6*{n{P~UI;m`eN)d~SY%YWvc+yAN_|a=x6H^hqZ>"
    "Nh0gc3w$J?o45cBIU2GR@93y92I!aRj51ik(Hl-r#w_Hl1y$xuJHUk;)sZ!{c96>-lJH)K3GodxDP3vXFpaSh6#0i*7bd=gC0Mq|"
    "UOy?vXy6^`<On`bHWVPhcxd1`je&|9tEPtp__NZ>_KyuQ%<3CJ{RZT$eY+rlhAG+f0ylxby?eHLREU$9-8d0S0ASTn#+E-ZD_hOX"
    "4p{c~Gq~h@tXdn=R*K1pg~#xq*l)Q?@vWHAqZrD8hIA9I=VZ?k%TcDaq`9wK)f&(3^RpOX7KQTx%-h3qJ`=#c_)Zw7r~XO8L~e@<"
    "&B{`3kA{$WOqpar&a<LMP9yj;H6SL<|LlEea(YjdA?6{#tiys0)cFyIO`RIfj53v-uC+6r87?sUxHS`O_TYt>2f6YN91Qj~&Kj7A"
    "v-!E7{qz7IwolcYKxw`kHX55shnrRBI}J(fn4-cd$8^ZeY6~10A)0Vac!^A-7j=%C#6UEJhaaqmK&zpa;uDu$aRpGC;VM=Pt_;<H"
    "7kb#_4)Bmrb9YNTkEzqqi`v8YJ}K824fC57C&U*hER%90$Qu=b4ymomQ8ln0Wdr<l%Nn~G&L%2DXnWkDH53wbzV?z6;&5=>8oJzW"
    "`?VKEs>c>s@Xvj$sA9A@P#FyHqnMj~UoB<cQw}}89IQ^5Ld)y?V*=1P+n4S-DO@#9>hycLqwdcm9L?|tHBUG^nqz_ph-fv`wZNPC"
    "D7^>nJF2meNH}{PS3DiBaydDWRyY#4GrsugU?b6ACte8PZiu?j-y)TD99j<VlW-5am(qZVu?4AkV1JpI^pRqGf#*|9MTZS*b0<9A"
    "Aw$g!7;D-_6aTWYAtAOj^al<BBZb$VLEM?ghBLd-re#ekok>kyIu0?vVsX>ZY$-F~h(o{OP%UCPqdnrkp#D@$Y&lYf9~DOYDHx$P"
    "JQw2s{F$l=s{TEj)o2ZdNm_*h^pK!hkvQzTJKOZ^Rj3YRU|W?ivI(^R>H3sK)g<|O>x#s};-+p`=Pvjchd9G>(fNV)OMLIVY?j3r"
    "c2>ekwf5{zXak|7S$Zn$IrRU=@Wql5Xt)`t5}Px)_=n?`;V==@wj6?k#Iz~ltCK3il)S81{#UqG*U<U#i_=^bMC{U@{H#$TZG9f2"
    "p|_BeGRFV<Yg`(h@KL;fd*zrNwRr8TA)WBR)o{q^XGyZrC06Mn?OS!HadneYHRK^0ys6oYweSEmGRWO0?*CijGN6h)<5qgsd>u~h"
    "MK|EsymXr3VEcF?oht&a5ku#bJaI6|Q^I=3Q+`{)b9j4XZ@>O$yisFHG|ImC4D}71^K2ag<O#zhCNY_BO&WsZfdVhoDf}(-12(i0"
    "gc?(<9ylzf0*=8@u9)B<Je-`N?lA5ezWr!QzMDS5;oODmR<jJ}v%&?u5#iP_N@({fHEqytGj8sv37N{OB1U}i9e*Q})3K9X0=O&T"
    "(!T~7dCel3Ay05ufyuAQz{dQq4X{eulGw6>bPg#$zO#@(+<ma{F#!|2?z2v{vz9Uh%#cP>)o-+#Z@=w8)O*xZs2!y}E-sML<`N!f"
    "_I)}Q59t7%I@A7y!c<)BEHmRFI49Z)j^3K^h6ZIkx-nSVM3doVC5gDVukfYOe*#$Bl+C8NOnz60TX--$RU9o|XNy<zfKg(;jKGgF"
    "N5t7Qs%j{gj#*CSpdiS!!4oNsy8}hWpba%r=$xV|5D?#LD*V{ln!Wv(8<B?waJq-G;iXOVUP1=cuhyQ&n6(?!Q-!J?I38%km!z)|"
    "qJi`r7kwK29RZkq?LNV*G)7`V<i%Ws84`Yy>k8~#X#{8QstTBnANAjyQ+^HNh+d>FX-^0vXe@B>myy=bG<o9GIhLnr!5yfMP6i%5"
    "62~6E{eogco?T}OGR*o+C4nlC2$Wx?jS}y)lh^2h9!~EUFWE{cDU6tjeGLoe0CdWr!qh1BbqcZ)<9N6Y-HhqXELPG$sQ0X5VjR$V"
    "S?4AZjPfzHggNHyd*XF8HttO!r|Yu(sx6~p$J00lnFpp$t8G}b%0}2=x*r3luo`J)9yE!EN{q_rBnpZow$U_3@T=A0v;fV_|F834"
    "yJ;0lWWV}UJf2*)NL=kO5fHv74kYGD6_u>8$T-HSsJA~g^bN;1V!0j2S&C7KWo8q^%dg25hvGBboaIU~!7pzFB&%qE1}s>?7HBX|"
    "suDK^Q{-cvY>}SYzVzCwS+!HN`kmr)XJl5DMNt#(gSW6uw>~D#1qp~ij$RDiP^<Wy8_)Sc{D+AVA}>1+U7H5Lc;AO=xMUnFWd(J`"
    "R%)#_Nfq_L6^oUwY5;rv;*8-_2x@VaK~y3;$eo8TuK>IhUemG0MOY{8;XI&}qzOdPIV#di)dwixJl1K}Co>b3Rfh5fu(d}FeX!Dc"
    "+m#*KTDcyt2rXo@Bx(in%7Wgelzat%Kb~VDRkc)aGOSVmL|xjtIM8LUV&^}w02DB{P6$#FYt{F{5=8>c-Vy0IxFfA&>l}=djToub"
    "ugbrbZy3kJOHWCHxc)Fd8;2=1bR-e%Qm3)Oxs!)$Mj9$k>|#}GNuz3M+nS2+OU2)(@N$?IBzx;fn?z2rI6WWloEOIoWPGX7MA_U="
    "Efe26r-~3PEMv}?@;ZkhiWm*-wFjX`6|}#1e`4oysy$LHkm;vY?U_K937R*uNtdbiCcCHso0)|v)493{51l6MAQ}FUusrcWVEWTp"
    "lrZ=hA$WMd9oj-C9%(sG5d1;DR427F4#_IlPliDN@Ti}mPlDJ^spj1KgxpE-b8Bd!2bXkamX>T~PQ;lsVcD%jad*SS&Z06FE`l4P"
    "ac^U-Q~U(1yUT)pEi_9CP8$n=eeiF-(T4xT+?_O$Ofp!-Mo=LYKo`x+6Cn?2;+?gpn-iZ>(~X*lh7ki)JbThgced1G6|oLCsXuPr"
    "T1^7coYNSn2e=2yt7siSk#(=iqGf)G@jbZ17y7XJXG_ya;FKRmI@!H~;x8BPpXYRTNZcD#<7iP_7N)r&KCd)9P2im8WchVIr3vYf"
    "CZZ=-TbBpwl9=*=fd;maROpX)bOeO}6C4e7x2@-x;G9`PHxxUV1-@$?(b_2=-EQ&9u`_kN;yW3(ejnXV`M!Efsg?4OZw13T1=RJK"
    "4FkU9&?9szrMH9D^C#&D&G{>U=zyL+PQU)OVdLDLgiT=@1K}M%N+aFbc>nFLiS(f-l!pp4SyGMz;sbG)WOAX?u<tl%9fQVxh~{GE"
    "j2p`I0rG4t=h+-#kwcoe4nrNvag#yGg!Gn{#B)z7`YXNG8TNuQ3eeN4eScoqE5vT}70WMVF)@$A8`ALs*pd1&Nry@8c#Tx$2$OIS"
    "sP~8kn$!ssoPk<M_uc;6ytOUtzLlT_5$J+IhvNbF6ptB7NNiukZvel64_|+l>Ao$(o$)XTh|tMFZ=*}7&@MLZrjarM&>`q)LV_F`"
    "9~bWoSI0X<pexGJ(b+uSkF~O-EDTl1e2S&<RrmQo7azS73<c47ZP~Y<F|B6PGBqeLrJN;LJzMh@7tE}+-lh8x$To#*T&@N_%07|g"
    "w|XN&=R%$VleRhjv&HPjs^50gv0O?(-EdiuF=|DV97xDRzwLU>Yz8)IL`2FPG9Ap&;hKWN<1Rsk>ys{xZm+k`#dhK7i{V~A(Kj;j"
    "fU~9u&OucAJAZ^~LlbE$M&%yomw9Zws_K%+TGHJaXhJ|m5MDus=G9}j>(!rv1SIC*qs(!nh;k)OM==Ivx9Zc;PbtUR$4cY0pj2JF"
    "1}u}Y`FOJ=j$u%2b6+Gg$zCE?w4k7;DM!cfH(O{!1z5&Fbrgw+m+<AsR^ZTHpHqx4^ZKi+m=8gKG}n1#n{Ap9<L?=@gIIgTn>@v&"
    "N2xOIwe92W2>|GCXs4b%jbAT9<A#1V1>Twh-Z5#Gk6XNkGtN|`+m)Gd*4wzH;1EXy>g;$@_{8-=hee`3nbu6Qe;1SM?y=l%9!}y("
    "vf>n<3LYIsKda3i@jT<H3YEm1X#rZVEd;^oW{l;Nvt6RBmo})|H#JORd7NZ9(i-$smRTZyQr6<()?#kcQBa4oa#Vy@A-?d!xwo)F"
    "M?UFc;!UxyYuey1FC14cA-a1e3Fzkl8+k3~M=%x1F<ejwheo}cO#|@QOM0`CNI$H-NUQlH#+eg@xKR?|=s`I=^rmKp7z)n~4fkP="
    "0?`L)gYMS~L!LkB9WVyPzdfGtdLf+5r~Nd9;n;RcBE4gm?sCHouusY#P_cnV<LzYh%D8u9&^Nt=jtESN09%ucIo_O<lLU=lsaBt4"
    "*OR1V=lh3n9hA-~M75-x%9<pkNq}f=I^C%2Y`DJmg<V-TBdj$DwsW8c0T|<q-z?+_M}OW@-eh{R%8aEU9E?X*(@8sNZ^$BLml&58"
    "6NB^7*Qok&rjPs$b{=x!2WFiHY<78RjoN3-F4>Nl2Bec%sZHoa5I{`<aTD19kU(KSy-2h-*rn-~hQWGiG#Fq`l0jNlVDtD)JP%7`"
    "$8l2uc)&In24$_^w6LkK%f2Vh+Z)xz;kxrh1!`l!kin3&RyblwEq{Jw8+xI71_7QfsB1kEaHfekp7;%4JdG9`#=1?2KujXKImAyY"
    "b-vi}5SJmjib+(5edCCL*24f@V1}W<@Yrw?7h#~GPeZu#swwPcs0R>rtXu#V9YcAX)H+6!DBUUr93x?B)}8c1d4gls9ZROnR^vj*"
    "ucYJ6e8*bMu_T1j_`poRklYb$4dNe4qMD>Yw8quM+|$(-`#vscq!H6_8Q?BEqgT~Jom6NerI#3jv2|{R#@G(lo{%mZ^I7%^up*Qs"
    "k`2tHLkk-DcHVa3s})rUE&dW2xFDh!II~DX|K{#&D!m^z<V?@x=71d$Lp-EqQ6rz6^dI-~)b4km13W5s$A=hs?JOU+ap(-<%A-Q>"
    "^R$d{fqY5`l}h;5NJB3(a5m@6jUWxFA67FTQg%q;sj$r_dq>*CyAn?h!HHSYz}({qEeLloMPQMjI9~hmh7#UcXKhN}O44^g)mQ?M"
    "Ill<W_GTP`iR(j4m{*6oVmKQt*9QMj9Z)o;ro}4Bj*|qc$)2f|9@L3QqNysr+6xefLhf#EBRSNgfX-Z{zKOm&lVjEkH8bqcVJi%("
    "Ou5TRZ@Gp<dY5`SerP)s#<)thf`pi;J1H^AGs{R0gaMsGQWGp2j|?n+Io9?v#pQB*w1X5OC3hLrelfB-?vlF!l~9k`ql>314}!Rf"
    "5oT_J+$$d#n8YsDc{QwfpTyimyI}j~rfntII#C^KjiG=EfkJ~E8-3JDG>sgr@o$yvh5<#^+frZ3)?2WE0vvy9eH5vG>fyQ7$#8=L"
    "7Z3GFK<Zn7!~Et>pg>c@`AK+zf$clkny#9SF#d5o#Y>%~)HL~9jB=RM%@mEtOhQ1`5?rA`=rEROZixu&uMx49)_OgKx)K5iP&1~o"
    "O&_1cyvQ-@p0u6I$J&})ZZ{AWg_pzT_L{`Q_Nr(}<1}PwOPt&ufKB2Jd;5f&;NcSU-RpP3c-*gJT$qxekcAo&aTW#G)ZZ@<%sQo-"
    "S6Ky=N!96RJl`vmpV&j~8k_S<^vfwp97;$rUfe~MAbldw=b0+UcO>qpZk8{9Ls)FgXo*|>%WLuk*t8u)3yh%R+u=l|C)7j<%&&jG"
    "^Kj~PFw78RO)|AHc1#j`t2w<r(6w?$9buFLhRv2{GR^?vX$IQs+yLCdXR%|&cXmnCi-(jyRUWs)^=z^rxvAIZBl@STda%&779iMY"
    "MD!eC_0IP#;3%39lJVHPvhlJ_ftlj|1nPg7joI4C`p@zrlcKc9M5U)vb_*=Ug@O-#w(o&6;VmP?3RcD9_TuPF4zLq<5d(f92Z2;O"
    "v%5f;XmWMXcwB#%PeA%hUGs2>6$BK%hLH#ot0ru`4!LU(1i4o!M4L-*Kkr?3B$eQJSz^(*?tTRH)KTaGV{%OLqxdHoez3FZVm=dV"
    "LqsbeOK^&y-|vNuxw)j|{|?gqgd*X?_i93B^upq#=FFbj@oa+y)MXufk375Dm?S)AuEN>q+#;P2mEI;lxstktXgKhtm|FdLmR3i<"
    "t;UAX+e(W)?$*$~tlWg^OIasof<kZ>i6M;lGf094pEFzcc0aU2ev#*c8hw~sHl1ihH4zgauaFTlls6NZMH9wK8($MMYgfuPjCCAT"
    "5Nuc35vakB?pwW1>>{0FEsoZCWedPeboM3HTXEQ3(f<MDO<2D7*(A95I@vm->=dsIVyBOFdd!$KJroVze*G)1@^=-RR@NZFy|_M-"
    "fH_l2`9nae+n<$&pCUI`#<Th5GaCg!_h*$nfVWi(LYqJ7+yoYD0%}li>nUf`TQ(n0T1W)%12lh2MeI)F1OqnA29Myp6IlTIhlmJ-"
    "KQx<t1Cng6L6eE<l$0UpLyUl>8#dfSEd962E)de(1A75f>0T6amQ<txA=g<ekO}tHw7n)}vTtXzDj@?MIH%g_&|!zR;rd{1$W#f@"
    "K`N^BKajeNP5foy#uLei{-^<3C;DdCAknQ>In=%}==2`&4XJ^gw`75e_iFqhNgjKVnioc#EBEY@yw-5is_dwd3xH?O!2r;~#ceQv"
    "pK0P1)7@QG#wNn?G*fPe9u?5)1V>b_%2QQkZ^=n7SDqFiri<Tf1%58E<d6jNp?ZN23mquxYzM$kt_G&f1{SKl3m1s$<GduQOzo1;"
    "Ff;To6rP<fh~pipxC=U@lxO0onMV{RK+tqi5A+ga!*Y2BI7EItuAa35&Fhp|A=1SUoh8l|Omm+KjI1RS^j=Vus}}bi@6S?t<kEWN"
    "9L&Vn-imuHrg3Gu9$7I{Qj`s+z&;0xjD2lhj4A?7PR);$kZPbJ6~)P%`IN|Gt1<5i?#{<HbXz@L6IYT<{Y2~0pr9ZhIwY~-K>Qwd"
    "uGol;E*2?cU_v0F2FNo^jVBk~2s2lWCKe+dc1#BJL=Sf#x-{gH0*D$A9CM*d(<N4ZWw~}dHrji*JmH~COJFh^7o@4ZBsOcXDb{S+"
    "bZ>y51%z4<$sWit?!9I#z{I`X-ARL~nZA6JWu9?$#e!R1N~xMY1cvrTBO(ZThN|5SwlVw75)10@r1xOD#8fsG@;8^nVDJTTYe)_T"
    "0)=Ah$Hj2hrlNP7>o7$`A{dt0Hn_S#GE1CEZ)xvtLM&YjtW=l|!DIp^G*I*gdgZ4rVweG#+0aDG&8@Wys3Y7v$(gn`v#~3VyK5J-"
    "<QR@(u-dJg+?k|BDQP^Ds6>>U7)q#lzWMbik>6@bS>7^*JL5iD6OS1~CS6{hL2jCji#$uW)c2I}BL$7|5#0$ixxRvQOP%#krbcop"
    "KoMfMV0jC5KV)32(lnCRQp2@uJS!O|*8#nR^#P0lSVr*(8>B-xm>Ur_`@FE%xZPRRR|CCB=_bc7wgYD%`W4E)5a&V9b@%IE*cg24"
    "di9Fl`mi-n_Pz9X;<9Mm4gdMCCmlHPzyI(5v&*`qx8vk}v{4qHh_jRV8cASmJbB6;%r@QNxXE*XfZ;CZ1_+Mk2wz}Z0fx5#?}D_M"
    "!t9DcoyMIdAh}(9Ln||V#^5|82&}y74n3VH<KZ$7fbqNoFO_``yU+MDA8VFZre{A=5s~wPBpgRX;h1gm+F4SfMHgtGv=8jrgE>`o"
    "k^(1A0<CkRY2&MA_oYYkB0gnT<3PCue@8JGLwW;;BsR)r34Q3yS%Yiw;bn%9^iZ8_aFYiv?K8~~4E_DPv;Z)eSu-XtP^E{lqZCOz"
    "8FWRMo{UH@HJZ-#TOM&3*9*j@Qgfy@5KR0qDtP5FmiK1wvu?7t1}IqAJANNEdBy+;l4zvkSq)7m$Wyw>T~Y1?Mgjs-P>`R?bMU1>"
    "d(2oa5L6g|upGiSpfx^AqSZ41%JlujvX}!7SjwmS&0bLydr|jKt|XA+$08emQJr#)*}$5>!s_@00E;NR=?>F#WCfGO(5XRYTWynA"
    "@F#-U-zgbqj6EC9ABMq{QT7rF=}l@+&~iO$EO^pGcocR{`ftY@n?@7>t)7FgMEt6q*@m&RA>^uh4cURlB}DZR>y<Br;vdeO^G^VA"
    "aL^ws)z$<N0JypYEMNAQlc(jS6WNc+G!{8E&}L1-!(@(U*rqph@gPs0(ZsF_L+U!AO&If<F(lw@F|WpX#A}?@Dx3A*;<CA1Xzq%;"
    "gw)|I4My;#9E)Cl-7->>a-{3E={4GH9SgaV$ZyQ1DFS)8Eo_A-B&dIAk_c8W0-GhLJX_UB&{d8}-aeq$B3g;ba18y{?_ioA^D?he"
    "i`$=0e$;P+K_c{zVv><zqHb!?B&c&j8XsJ|w$*s33a5h@iU0|X9$22kQi*qog&!mxne7v|HWMN{ZpOO+YO5JIBZm)e!?>UPQ$tu?"
    "Bhhfc7OFCH;$a!EE2tBCP}>&99$!OHnSF&nj0PykhH)-=4MyV<<HH^KUOBAG>Gzf|BmHa04`9R)Q0=5u9DfpPPrg*6bOJFf9Az<z"
    "DPfG9#YRKROuKhee?b2TZ$X0;DDu<sVs=SKt8vvGB@L6tcM>v^Tos$VMJMfUInqpNzIO7RDJMb5EQuW%CnU)^;aOgIPhkV4R+=g;"
    "LdmB6P2(E=!U);QT@e>?(Q4H|nmEU|5Eux#L0t(B0}P%`S0_Hk<MS{$QgLp$;t6m$nllwf<>Q>m7We(dg)x2ryJ3wYqu*eRV;vKh"
    "062cZj@uLQ?b-AJp)Y5*7G8FEJ*XYQOYAI3GUqi+O)GIlI|-GH5+gU^M9PO^Z2YmpHz58dzSCEB%o>*0T%mIM&K2_2F!_iXJ&$Tg"
    "QWtCqLN!rd@!5-4JPC{grOb<R9#CJ_I~uzaA`9kU3=LJXk+ydGc)>Js!zt>8hIBqx@-yRI;7~6JiubTA<4ijrLrqJw*~(xR#D4iE"
    "7ZxO~d~$kG)dBz~5vzv6LTIMw_euc+kR%d9XfTuT^xE-zal?@7wY?;>E`sw)B}vr8XCNOv9h{2{j{lmR^_04ffGQL8%n;81jFlk~"
    "<j~i3d{YNuGHj#cY@PwXg;2zY-=KPYK1w$lZ`=*Ht+k65HU%LGsa7LuQ6H3YuKBox$*}xYmcaW&LXq`Wv_q{S)&ba$7$Liks0rAK"
    "zY7|F-oaTJFo;SRX42z+NIX=qhKW?Hi6lBGwM;@_>yyfs86w3&^W}8n*(oYuD;M_ok&<#3FdtA;0D~cqpA(RL?*+jB#0e{k%;@MS"
    "2Gnx!3)(53ma)Z!kZ%zCi5Tfo60;3ix~tD1`N^AzpZ3nQ8KFFHmRa=FyhEVGo4WGoXLyD32u_0q%_cE-eKRKG_=?r|&J5%Mk(MVs"
    "+SY_iK(_)W${_*8>m+##n%h!~mL{Gy)&;@I`uhgj$2rDu2Yr;_<6X?yMl}F1%4^*{7=f|qm9hZlJp_Bu`4Yw_Q69T0=9zffKQ<S`"
    "jkIhCkJ-h*pQQL}6K3)POfIgb#wxKZLn*v{MYcylr2A7=70LuhR0QVmKy1|dWUiRrEOU-pTD|Qy1?9*ZvYWY<zMjDP8w_J}5jzN$"
    "WBV-e@dpX}>_>0lXi~fY%C{$eS9I1#Gi8C6OP7GXb2^&xMHkx}xE}-vtQUkv6eoj;*gi}X@SF6_RYt@|3m6Z>kI&pr6lEZsqL;ro"
    "K(lZbL^{<tMiBA3>6>jX!23r?2KP1WzGWW@#zH)ZOt>C23500|1*CR|L6w&&uVTJK6!ti{fH86fIQ=SRB_>)2A~kwb`eFjmVZ)KW"
    "il!7!2?lgkh_hOi*Uhg<YRb^maAL2DM4i3l;C#xlp1+bjCUHf4(LJ5W#L>O|L<wk!_7gEQMDS3(o*8pzI{%EnM1q&d?_}g8<_Wrm"
    "$fa0VY<45IA*`y<QE0O2G9QHX#$~`5+2q5K4$$njbfWx0*BhV@vHuOp1jzCiVc!><bz#>L%VJ__-zG=Rj0%uD(61@N0Qm?}sVzCW"
    "43=q@?g=p44<!yyoRdtbdVRE)@FL4Q=~yHIMm{)ije4dW$+$?+5ExRUb!pxv92?SqK`yVb%En*{&xA_&V=^N{I#PQX7zFqfo0#Yd"
    "qJjYc>Yj2^tj+hO*sS^TP3(i$bSd1zu$VWbX<#F_tHM+YboT|0NBlTstM|<bnPB!_k{{Gn<&q-x4MPp-pSRB`MDnof(|bo{#5w6e"
    "58Q;B?+ne?3(c1@3v;lP#Kuxd2?Y5%+3fN>$qfJZG%|%A%_a1UOjIu3a+1T<O{#ewG3hawJ!Vls@F(W@H&o-XHp!A}prSKlUF&uJ"
    "l*7dgg0Q;JygS*!g8Eb@L$j1L;*!wO>0(-oVb;2Pe^A5Q=z2nJ)4QNd>0`XJ@65(I6cs#Je*N?plCd0mx-qK2M{ZoS8_J2$N~w;a"
    "k;kZ24{97=BwwSFp1C)z1|@0xpoL7r!=R`2t>=RNL=i4DYL4&0l2s(MXdA%;k=29K%!2`KN_&HRA^Mh}&FYoSbMKWtH8Kvv$)`>="
    ";{QVum?NJa?-aV|)?q=zD5rJ{3oSL%)e)6kZix3qM%UYt5pQ5l;F~H^B5FX@1g)-o9>z80Z1Hn(R>9Ok5dz5%>}IBfxii@yU}fXa"
    "y|2m*3?6H!SeQG!Pcx_c#5PVe_Cc3ru#*&hK;I3ZSunS6(7Vgfqnk1Vie?2g3P{jJ5=|zscpXREhB<W$jx(D_Sa}4keR2uzH@ZN^"
    "rW&g(OtEHVikzfoh4m-1B0l4S8?KnC=l+42c>KP_gi(%OCl+-v@{$BV&7E1`Nk9^-$VN`SPcEZ*GPgTW9w=@czG*VMHd$*Ep`-fm"
    "CZ<823uM2)(H3SwkUV~gp`-6{X9APV$B#ZqEmGSU;0PL;B0+ozB8VOzP676497TZmKy*gOe6jat-7H*KkAp2Yr|m~bt;V`nknO_@"
    "C@im4s8L;23x8_VmE92Dn_JAFw&o;mwTk$0uyb5Wm{YPJ?$S7He|lOCzb7=Y&eYNKJyTpx5<t)frl5~GD(>rWGXgj<8Oi=EUro^p"
    "pPZ%cu@R(bp+zF!Ww=}HQ}2kY3LXeF1f!{=*~C((B?v+~>9m8n1?&Mpblk6geDO<TDl1oHK$mB*D&I9IP@ip09@v!iK%`(rxXJJl"
    "wa${Vk}J9tvdB)X1OwWvd&aGa&m&GXp)B+=A<B~DHt*fKGU$#jGUdb*Jklw7xFVX-fu0D0%&v=+Il`_aeVYq;E)vR2yjM)&DdEHa"
    "UNpq)PixYl58lqTWZjVE5`XFjb2{5oWpvFnnuBb`VDfseTn+%9XQ*`;o8#ZH>B~%tq_p3~G^tb`%-*pS)%*)^;{3Y+-;~f_f^#N2"
    "K}@z}0C=Mrkt~_7c6s|LssEk-tmwCaDfaB+zUcyVoi|>pr;r5BX*WMDe)&e#cHnzQ0_&JObo2)zPCW2mOiOzdeB`ud1sQSdBT-2P"
    "q>EVmLUG|$#m)?Aa~!)k6HMd`_Q}ikxv|zDdF1n%cuy8onQ2o+P~_Wsi7|9IcfR)UuSl*u%)3@4t+ga;w!>*kWC*(?WAScEYbGQ?"
    "hd^n?6K5tfrQbd!B~8;7z1SNN^+MJ)<`WaknRoaGen|glGtNW*6`3NflLW+Nk4$G_rWqBF!$~J#e1dCbI?;*5ktLo9TBlvb=Ftxk"
    "C$~K8z+M5%MW6!J;iZZa3}5*BJRo^Ao>4i8b0IcW5A-YP7f2rlv?N*_2mrGYd8ayw#O#+O%cK($jq~};kJc;F5I~~`AbH|8jh|$8"
    "haAK@;y9=mpG@P6(XoK#s4zb48q<%^P;<MKFRvuiJbnUXXsp?X;XOw`O8|@YIu1kG#m3Bs^uE#%y}WFs_=OUviy!?{pehE`CJo9J"
    "qPtlC^62zqxjX)h7jU`aS@KZ#Hkka0!-N)^qw@(?Q1p5%ie)|OT4K+rm3#ncwLtFnOl;oKRQjRAFw<-*7L?jOXcbU$6S&`2!I1r;"
    "fu)k11~8dpUcRq=wl&yd?H){`48yB$%`-}qe%r6|PlrsEjOuZ8J@fo@j^c)l`YgSI)*Nxrl~_zCWJre*CtDm*7>ec9dwobw=vMS;"
    "faYJ-%kT(I#F@v&o$g0oRQO{v_*S^cq+Unu9>|lNZnUT5&i3Zuf!?Yjj>Nviz~TWU(fN3E;D_0NS~P{?Rmy-mOlb~spm_Q_Z$t%H"
    "EVpCHT=4jgdwn90Qh5Tk;LWlL3KMY&$n@*iKjIo~$c3sXLw$q+ItD9YvKr`RC?Kz42$avt*s?;EQU;HqtwpXr0s9H`17sf=&q2u+"
    ";PW$k6@0HluaTmZ)+Vmtn8jU#IX(=Ax|ZOT{Max~hbP-eE*Ot*PycbXXV|cq=PjBJ3I!J2t<r6zuVUT*Q|OSxAU`cu^(W%jnfY71"
    "R<t1F-a!xQ2M+)wuU$O5vRBWf_#~h^bo1E{T;VXr<0*TG_ty{kn1+ih*X(_kpL={v4A`G|&c7SJ>*0U!kCN{@F?tk%=ust*V`6i1"
    "S>cJ55Y&*eop6!q3rN}z2h!0c744xPrWhqqJz)J_M2CriSEjNmrF<_}<U<WKm+2ot$%Diw3|+aWz@q()-#QaPA2$sEB^W4XMu-*C"
    "vBz>RKu5YUbZYstqhlRQP6-Z86Ibrco~}*7g%MMn)aKRnm-XI^4sAxxT`&DmF^S!%*B^iTT`ewt3+u1LL_~F{Esp|YN7K9jf=w{m"
    "Z!Wt8Ps$>#r4P?rZm{X*aAxAoYa5|@^<a|-o;e=u`%Nl|j;n{K$842xEU1xt=MsB}4PX?+YXUqr=<FY`2q6c=rcj@d?6?y>5W$WO"
    "X>OiU7!+X_g4RZm*Ttq%8C7qj#*zB6g+8YrtODw-8==MmPU3n*uLkqg3M&casq$gG1C=UjF|57%28;9)&2>Rt6q^#^6k<`}y-DU~"
    "8`yzBkewk2iF^FkY`vj8Lr=!|jPk8#JbagNDN1c*1z8a*jY)ee*4t7|BE`a_KUo`*%{!|%)fj8u@g7lxOvzzgeKTsWjC2{C%`Z3p"
    "_;)7HT)0(9h=^;bf*w+K;8AxdM|YmN$qadsrO{m4Gszu+@De&Z5}TBnjw)lL_0%8yZZyeHsDaKSWCbX3Z<=N%@dwF63~TAmELY%J"
    "zKiOf=WKpc_>X7AOnE%O6aj(JAXkpHL&D$Yu^hTX9pGS_gQI)<B6L4U(~5~AOa}#q9?XwD;US1Ot(mo`No>ptQ`uy)Pz^D^!J}Lz"
    "!Dg|f3d}?KZFZddvT+LsvN0UQQ)dy*fL+3Q6M5zlc?B-=gUC46r9TszbsmxktDzueGdz<A$$%4IZD7iRw=B(2b#hN5#Xlhu?np=A"
    "a?u;ZZNbx%h8VM)4230O<52N)ADAg-d)$4@jl}a}V$+k$OD68zZ2BdmBD-~jUi*zy<;=jt)jZT>JvisU(i$}zqw^O`iBRt1(ieha"
    "ZrJP(-=@ZEUq5AOjlfTy`B4~#dPrz?s7{(yFRlW_(mF22qe<Y@YHMk_RTAcde>~_ql|k_hIXHXrc!!izWtskBQw9@L9J8K=iAV7A"
    "hw%a(ER+yN%+HF}L(Q$=0d*a%NK_Yd6L(3BPa7%3_^Rq{HQm{Tx?MrKE|bN+L6B(de}5tNCjOJz4)QZ9{vrk7(#o&ITNa&b>9`nE"
    "2+bAu-2&`0C|`(b7&Bc_O(m^L$w2hrz3w4aOJ!HHYd{0L<Mh&O!zk0iW}vW3gd{DaF^#s}Bovr^K=!H+09iQo%`<hCl}50?sQ{|x"
    "OO7I%c@-+7X6Y`{JfO}r`pX=*pnYEdo&sWJVw9j?u?GFZB4M(FTB=xiLckbe%N*!Aw50t!b2vcRGIJoI0Z`Gd`V3<D5+Z>_B<q>K"
    "Gv(bd8<zD@`k1&wfZ>W{vEwAS%nQ3y+bDk+`54TYb2oguWVtnrb<9#AAsmmMbsWA4^kDV3u-`*;w3>oF<r(;QRrccYInnOP_i02{"
    "wi|U-{mIRQ%z%Bl2Hj1se&>q_89}fE8N~b4cZ(Urw|)QN3bLjFWG`M?c)WkK?uU5Fkt6k&iH3K7iGT596#<JE)KX`GLf?4Gz5fmr"
    "9RleOO|fr&nXu(2V0+Zf!}9k16S6<_&6n?zL%9XznX-jQksiA@cz5p3FWoW!q^SM7gr6kN%ihz8F^=-Lho5HCRB&Oum{_FN)k_QP"
    "jdbKU8HU_mG<_%cy90(qRtSvsuR<??egesSmv|~pf>=qQntG=+VYX-T@zVbq_-yx=%*OS4&b54N3}wu8pIj5_ZOd!<2~ZUpn$TML"
    "3^PAD$q9DD;;PIm@kTD1c3TucnNz9zkn<l?^5Mfon{%+&`a?RZm+W;k_VPC-YH7yJFEQX9cN*i-2gBpXs&|qd`)mV}48k*2sFik~"
    "-ta)#4;-WF2Njx|pbJj<k2N#ES@G+yEEx}Rr}ULM0%PPQc*T%eO*E6iL+{O`&6I~R5K+Z2V;~w&r(U*=!k~fPa6a?&7=w9T&9Hfz"
    "1^;5znk3VAHjg9XZP{wB*}x7@0sH;0zm9r>><i7pw)JUx203gvP%`+cE2Cjv8aEA!&a^3y2Pr#13zZ>J7d8@6cs2^=O)=>xyCBSi"
    "B>iL<9+n+_;H-I(iF2FAwjAyL-pIsLq%qQzP|G-P1^}@4JW<rx*ybJPg&^E7Y9^;(8LMH~QPL2_D3X%o#Vb)-AEVMJ7lyVc4DBHG"
    "+5{`No=N;0-|Oa*PyF0k%cWxrDtVL(1IvcUgDYW@Wtp5)*Z`apHg#b>v`FJ79?F!uLN$+M{$^RaIn|mS;;Ex`!Qdpbv!K0H4j7r`"
    "YuQObE#@t#Hw;P!RmyBrDQ>8J>_@djfNni}#Xs`N6&@1?0IQ29jtm)Gh5%0)&$xrn^9FFdX%58mFE0ZMoypWM2O7p{8_vW)7HcOZ"
    "*Ew7WWlFFuqW_QGW>m9EXRhI+pI;V=YBeb+B34nyC4<#Td>mL=_|RDC7D53-7HMbv2+9E4IEi>Z!j}OK^J?2@WzSImtm0LDOXr`M"
    "gYL8`AE66XZF5(4w<V}~hJiv#d46!Gyi+6fj~KcB5Re7Wo3jK4E;8yS!34NldJdGB7VX~aj0i|#-C=M^YDq!KJLIB_CLpz6DZ(A2"
    "_=tPGL!r3vfI4uB!Nr2slH+?KouOB8&W7$##sp#M2DT?8!cK}q0-{g}Z&W>vj*W-y+`?lH;PS~D4`d<11EWva>X%j*edz6f7oA8U"
    "JkDaYkn9x|t!)6ANeBzr4LnJvg?OQolHGK_q^3do$fQa}lRMfpSAs{!41^uRMmz`P4M)Fe^)g16-g%o{Yt9=(+e~9JDNh+C2JUXY"
    "9+_+GwgO4EI7Z=L&EhjVx|9WK1d~IM<lO+MxebzH1RpRliLd_N1VeS9WordxZGLSUxNb1)n1BPZd;{K-!26R(f0S?D6vs85DQ)6("
    "7#LKSQM#tN0PnP2XcPcCE|<e-1~dmvyNSn)k9YJ*4}|9)-)hZ`qOR<xK@zhxw%R3P6k<s{pL(hJq7bXSs*944<J?o6YBrq6gk{ff"
    "O;e}YhCaq#M#twm7|MT78+J8!O7_1G9pT)gSLO>iTDj2M?9g0UqjyY--r4m_y4XXNx_<HWY`O&IJ)AHtDlpBahc7Z2i6oeO0>Hy("
    ">*4h*lN-_mXtN=EnFR4QwHGX(Ln9n15A(AlV&pDmG{3%pMH2$*j@kz<MllJXmyvn8I6#Y5bB^L6cbF40mQdHs+Aau<a>B?!p*qI5"
    "ceLyZtt=MQvn28T$k-Hb4_8rTYE!ia;?4@AjQLFx4a0U+Wg<KzeM*wv4$GB6_#P@M9E05zt8RD&*yGUTMz}AhiXNfLo6C8uzNN~T"
    "CxAe_rM}Ky(vHq2CHjo6=%Xeri(vJgkj=-y@cbUi>{Bq!Df>V%_^xr0gp>J{4*GbGTRFabow*jFf1W{7@aIgK=YpnI7;Q`%2*)e="
    "^)FXzrz0}VO${bJ+GXD862#%KHl*wJ&JgFTT!E3rENnkw5&}IAunP~e9{p(`8uA8dymauElS`fs9SaWTgzBLSYRSy8C;1lvA(n17"
    "eiEkeTP))-Sq($J9hecBCLH}_lG<X%Bol-K&iW$@2Z>?tslNtJuRh&Svs6^|sX&+~sJV1hhYq6dNL7WMh1R9+vGjZ@%2ZyPl@>Uj"
    "4MB#tbrRM(mY-0~EwQ)O$(0b><fs^+-yr1w<i>I!r5vQZqZYtYDh>Z$;|Du~Z#oO^+QRb-0<o9L)jYrChcDB;k_k)vf)j;JNu%Jo"
    "uuQT=T+Or=S{%vl>#+8v@~1uAbMXUj7`)On*`J-RFfM;K8bFfZ5x9(!BGtqSy`jIE5V6{^+GeI#1g5}ed=jTmX=9agO;ek)?v|M@"
    "2~#@OY5Ke$)r>@TH7W$3JP$ItM6f1Lgx51?it5}w+YV@K_QQ3QuOa(x5|H+U+sbaubi|DJ<WujPPk8HGS1fb5N1s@^4`f7^Ik6>)"
    "DhEUVm?mMFaOWaJe&@-|879w1V)WE6QRKaQ4g+E!luPqt-rALz)a7QSWh9bdXwV>=XGuboX>!@AS^F{XC_+g9T7i5D--;gq2#+8^"
    "M5<$as~@1EFc1$jxjLKzrfI&|XEn7gg}z%Z>;tpI5{uiIdyZ7`mtyWGQm~<BE9ygI#vGkP_Hm~xl``?8XdzxFvJB#1$KnWAun#pF"
    "h3{LZE48^Yqb7ZDw7Qt8M3?YVizYg-D%ykp$DV@3%V>R<>?|0MG5AF5^+}?-ICT4qDY*-rLVb<*9n+;k&-`6!dCa`%m{5G7VO4Mq"
    "$%o)Lizuao_%lhIs|VK+&Iog^4xx7Bxb-+w^l=&asIpJI9U*x4H|)wFbv+m<OKR;wSSc9)>Y)C|`R)!iTTKD8naApvn=Z6Hj+@4@"
    "kcH*OpA%w3>gC}7=fX12mJRQU=`|Bpvn3d|5FqEA&mzCZd?+iHstb}~W{Z8=h&pSk*bGAJtuq<pk~nKvO`jYc<8>!&H(>?2coI8x"
    "jYMFt5h~&-8TTLS6}*U{42ZU9?0x!78Uv8lK(Efc(Z_xuQ$$4P{cUBh@9s8XZV&4q@euI+W5rPh|Hq!wela|3rhzd__V()^V@1CE"
    "%HEb!_XWiNzOR+IF%8?byEl5`P*EaDa%);?;(dWG#;7!Xz!?an!%FYy3d!A4LG^r{mX3gWwNYz-?t_XpbSJBB@Kdr`81Km6;x?n`"
    "WKKJr6Z!KA0T)j~XUq*e;}v*QL_Ty{v6^KKhS};Hg`m`D+^c5@AMg0PW0KV7;X^B~p;x1Ezs9(k26wVQ*mR`dZt=73XdzW>v-Z4%"
    "byJ2O7-O*h*^?SxymS*LaPMLomVUw-s(*vzd)3F4Z1gJ%kY;HTC10kQu!uKwJ?kW5{3^uc<L1H92ogjL4JL%kVbUZD&L+YyHLV14"
    "yEyZxSy(^<wfDQT10Zx$LeAm${jS)kRQj0=lqw#`usAXclubz*61dP_PQp&)pwj{RWFt9ZYS^Z*2C8Nx6Ph~Nz9O#yrwaK*2T98Z"
    "xp(*V(mA6G@4=WRQ6G_XZvsEVg@6(|MXr=SG=mC24A>Rc)Yot74e1seV0!)x%DE_<vOW65;`}k`@8L_81|UM@WMY_OTeGi~p)|w}"
    "Ne>9<iFbtI7~`PwJ@BFqH|79fnw%(D2WKOVFXO(V)`HZk109uaZrlu552mtVxx3jf;7~bWn#e3mv*=u_;RHaF#i&fFcQKnS$vA_Y"
    "SY_7TR-G7Q_ML(HX;Xsr!|VQ?$(QBj=)LJgOO@b*+?6XU1F`YM0jKEBAW#R&u^Wzk_Oc1F5gA{Z@XQv0TE4Vt;)+&>7iuvk_Y%h8"
    "1@%7DFpyeMKsIKo1>>pE`Bzs8ZHs;5l1?&??oeu)&M`FQa2TOZal4#}C~HRZgyS`qYO&l??Pjj=az#5!aAh<hoq?WV?CNbDh>&b)"
    "FfAg9Eg4D}!7qk%dORb<U@j-G9BYgd&fCN+D<(2Om{g#LaDshN8YCy`(sP(QB~mYIK4WJydFzP2p_YkZ#-=plY&SJ<G{#FTW9AC)"
    "rc+*u`}75#WhZ7fTgHQ$H`&49kTdIrYE!*1G*kv86qG#>37Ja?14Yb`nr=j7AIfgf!s1Gy7$6$Vm~j*6oF?|rQ^S1otxe>Cb!lg3"
    "U^l`l`%T?8&}tU1|BKSmbD)t+htuN}mxuM#h&Y(#$I0w|Fd8Wti<xw6*d&X;I}DG6WKq<6_QtRhuiTrE;)QDs&Ohvn+SPTi9}t-o"
    "XKFlGVh#&2u8GSri9$>ESWD$Q$^H^35?>DvBW2x(0loj4EtDZCB+SkP51<Y}(ZQkQd^OR_38{4w8|#D3USjc4q1})b>Z6-~7Z08o"
    "waKe}HaLaak2%+vnRhKl(ifj`gT`pkon<q}&{d8`fV=Eu&$1Z|9xW4}5w=io6?akT6?sae!;CdJ6b_Z?$|rPUT(vQ<-B1WZgBTKj"
    "QX$T9ki{SmpVd)4p}rDjZ0t1#k|usq!8nsjMqeRm>oe_Kgb&S03{xQ*_r@P&;yKWsA^!<ddwe3b@W_GowX-0mCKVljrsAbh!M~?^"
    "g63W9*n18-wor?b4_Anj;{%`Y3Bas8;mGzAq59ZYI(K3riUK1B==d`@xEGjv@Y;Bu$Mq0s{eZ6Fg&=Mi3dXyOe_SL9ik$>KB&Nv|"
    "Oc^oz)wD(`fMhwWI4<5#t2rr4daIK~8W2>-gT3*k_mj1Hf$gQ+G)Gpe5i>Ctfl$5ao#>R4LJ4JXc*K~oWsbP_3h~!Tmc^HapGn6S"
    "TEf=^!UJz$1NuMhFoa*plH|&onc#}ST5#o^_WsamOAj59zr`R0qnaWHd`36v?4Zb(+RKv>466r@gA%1c!~ntZ?Jlu)FevGbL^VAj"
    "Nr?>+kMQFd&ZZ|EKMIFTDW~K=O^~Kda9k6ui?uvrCQ&cYG|V*3yCxVn982b)^BAug{OFRUZ+xcKIw{o}^hu<i@sRo)F)ke*{)$t9"
    "MgXPIU(&weZ63l)kDFbsCnO^%N?LOl@*$)!3&PjIo8AYxbZ16Bqai9n%|n9?Y>IgGMf|@(b|DyvlO7C?aWE~KLzzAnU9XnA1mU@p"
    "_ouPblp|wFV5CX=QJ{g3(xlr0Jb!#mmA}D7&_bd#Va(`I8qq%qw-sJG$!Xd^B9`W+l%z_W@I<Atp3oJoL5K;aCe5b$Ni8wL8#xsL"
    "aMB5K0<J8+Lj(#Dsq83C7&v0Xvc$L@jaO;VIrN+XOkv1ZD**1k*jzyzFlxKCszikDD=wjfOzE77o6Ngm3)PxWm{4NbT*d4AA@q);"
    "l4al+YcnRy+3uBFhNF%P$vx;3(k7ko9I|Iw>0_pewL~LBAe-WIaExxbIheGlI=cZjymc~k)G()@m5i7X6dJ%os-#fm15Hn3u2}r~"
    "FJdv8jZxqdU5%n6raqau!4Ta>=o!?C;aj*TxpeSp4-E0MqrK>C7!Gw-nA~q7Vc&8h3si2xX!?WtW)&M8@u*`(gNaM6q0E3l1P@e7"
    "u$R*AFzpl(`rgrK;siW?!<3Z!I0%PTDrz9QN1D=xrBZmttDQ}SilHP0<(=BS*37}7w$KWx;s4+nkmK10pBgAYn`mZiEQd)tgu;vM"
    "kxL8vwWqrbNd^as^_HyRmVPFO#*plyJ;sICWrqaIpoCawVosCTS}I^k?J%m7*z3bt)1|YUg>yj8xF;1}CYL}QvmedpeU>gAPT+T$"
    "w<Y0_iX?H28_2`o$fGOcs!$1DaU-ssCJ~ixUQP*}lI57@xyH?OU)`IYMW0mfy9B4ESc;hAIm=h<UJ-l{A%@On8#fa@C{GPEv&9*A"
    "Z@>O~`INnX(kR`FBbGWa)8Ei2C3#<);{6N6i%%<=YC&5&HAnXSpZg;)kE3?={%OmVz49-O$Jq+ukI()0IxTxKGndSOXS4K2xk=X4"
    "eu>AnfHr{2jK6=y-*j-u!c-3?(K;VV-ddSLC0~=fOCr$>8GCv1sV8!y!!Tqu?OaCNkv$JcrnBYISyVne0Bj68dS*JrP+f+0gco4p"
    "Zzz{b*Uyv?`kP@0Cn3ZS#}fJ^8DNvlKF}wHeUL24axv2kk_mHcn4S?pNE~TETRO@L(o5?ACs)t*&S91yixGbSp&gh{iAEEW#E#QR"
    "%#5KDjF7G4Rp>6yAL>Q=IHP6bCKKm-?@ch2a?Iq^@fzejLlC>#AqSu)+vGytlT%Lz5^Hl<E^iI<S*@Gr$tqjF;hvfIVyxmS^8G-`"
    "=BJj#9ixSdOL>r1g6G?H^o`2)zy8T>u2A%uuguP1_Ewe0vTGR6XTuUDE}zmhbQpMsFmp!OjyLo{WUCC)JCO7-1|je+m<S%VC1XgQ"
    "nWUGf{xt4{K2UA#45CDsTOAvBMue0qe1#xJ%sEe8mfde>6=$>=naSKhB)-S8!dPu+cCkm$8pGRiN;-+83G$X$Yv8O4osuigeu>pD"
    "a!GXo_*r}E6YWRI6oqVGhb+m)n7a{D5Bxza^5akb`a8qkWYqp>7pV|>tnZIO%HRtAX<LDgrDUs2ysplrscTT3{p;`IhZ%#Y#0i7("
    "#;^ZR30j>@%}*&e+E|au&K8W=E++eH`2Gjxz-21mD;4bZK)%3lVgP`pCDX@vz!>71Dhy7tQGvMZ5+fZ$0;)MPr+$vuuGns)aGj`5"
    "aO5W~2*{8j%PBbq`J7e2OoY}_;txI?gyS84{o|Mpn+uVcW?crTipld;BGs5w9OZrpyh#NOPGd$Oc}K+;wVK{e+O|1du1$Idi4NR4"
    "Vul0cQz2(|LTcd<JqwOem;kUr#E7i>um<=Gh(&%JyguPjB**g`wqz2H#Ga&hs*_}TL8`HRTW?cX!>AZ4AS8i2-m^(&@B75^*6s%9"
    "lBZoKi;n@I)xQ3%8cW7l8<>6&?sa;$YY>WLcq7>t&THR(N>bgYdd%ju{>7cVPNKx>6-gpqz~`rE@Ut+rS~0$L&m`nUdtJg3CZ9xL"
    "s$BBShe+i64T(=~Be5zo9ZX5N7P#Ts486&um1>02?B_|lUj(8j<%aE1%J8xGi&}43QZa6F?%w34@m};bMR<f%Tuw%fLD;k!3A+wB"
    "O=L~)ldeHRV4#9=RF~;_Pv)RXU3;8Q+S8h)?(ZvQZC4DSSQOC$<CbAmLwKybHPk<NyT{cG`T*oaSe;~_SVt^T>@2_q%p8K-n?_H3"
    "<^j*6y+BTv4hBv&kpp5_=tr@;8~RQ`1FR1%?<A&m|1>4F`6^KWQnF(v&o}fs5uq9-KDXa8s@;9}_9xsvCUf|~`^!&#>+k*Zb7S6`"
    "<lnLWak^a>D3r+{E&k+527rB)2>rbw21m$yePU~hioy5Sh@xd<Gvq>e%U7c6hAP;>M=!^*)-u`u`m48NSqey^*pu2y^iFWptK=aJ"
    "sOYMPW~QSOO(snayE%KSd6xCO{R8K82Cr<{M|kT5J)acs(corhMI7IF`wa=7{cv><C@f$xBc!b-ROiIrVYw?ve<DS>MD2*bjioNm"
    "2J}XX>o{~Frb^6D)VaMRacju&mn8YCpYo*o6M{<*UbECl@?$AKA{_;Da<8D+=u?GqiI4iUrW1k1Jm-a3PW+o;)C8>}F>gYV)23o2"
    "fvz&BDDGFN5)5rZUD3e;@|>cYXM4h%Fwhg&9}PmqxF?+T_wmK<g;E+TIg48`*EvuHt*^YMk_N~^7lLkSVAaJBV-8q0#)_1bIC%tU"
    "_)RYms>5T&v=cgbw?OeR4p(6gp*aIHVV2*XnFe7Zv+oojy^eIEp5Rq@2p8;D?1_q59pwMvxc%$@jsO35ac@1kU;iBch%z_7{(<+g"
    "`}L0#yaE2oeOVjf(W)xKx!!Ixb=dv-ukru?`RX5V5;&6p7fYgF|0@P^*ag6X0n?J+bE#yP%`m_@iF5ayz_4Gpml@y}FpaW28W!eH"
    "=FP;pOv{52o-^K*uk5Uk^-6pXpTVWPGDvFwdJSKoNOmlgB)i@jzImukQGHEDF(VZ-;S{#2yrM^D<JLqwpq`nHc}XKJS)N^}IgDgq"
    "VmRiV$_A3A;}@~YMt|p+2?v#{6BUmwG?;JXtYg^xr@8>q@TRpeH}D}q1Oa&l$;X6w#}aFD2SobHB5<X$iNVRTL)@)u(7Cmje75v_"
    "0lRg*tvRUPc5qhADQilIH%LD-;Rm>@gfXS6Ph7~m59m~*=Mu9hV5ei9GMEY+B$LSii0N=JZV6xo74j%(GN2RG5o8SzRY!mrH1FUB"
    "Ng>)i8C4l>>LA;}&G*3Om~fLx?uzGl73|G)avD?btPZEsAVBCb+(x{{fgUs?mC<X1TrD&Yi{Fo$SomzJc}Y{e8nPU&8~Np$fW(Wb"
    "R5+7hV<o841eo;+9eSDz#P9kG0tbJz9Sj+NG%(YP;5CUvwK&m76R?n6-36!~jFbgCo}dO1ujp!)ck~nJp^Y!(t*J?Wp$H?qp-*NH"
    "^8m%Pl@x#HN}Wkdk6+;3VhDn1%}SL^`OQg(4jKO=Fb~d0U|4~vNrbid;;*`|SRUSYnB-yJTyRnLC@=8EI~FcfaJQGIOot7xvcXQ#"
    "Fpr9l$f)y$mJHZ%YBFQQ1;H9@uZCBL5Ym&726%y#9#C)5SGwl}O^TQJSriUf0sG#a*h=$!*+86=uO9z|<2}MRks`|L@gy1QSO`@E"
    "Exm)cSr1J`8x6Qn0!>Kkz#9Rwnp8Drxk*<*+_!_aOW-?nT@ALxDFB(M!oPGQ#zeyec27wNt}ll^rXpqb7p$uRcv5MW!;IdaMxy&D"
    "_{;@z@gPDML+2$%@P`LW6fbBYt$F7Ej2B)@_IE{b{!WD8xWv?94rFVXIP8&vyaEAG<|V#F>8&>Cle4K`*U)9i+5AQu6Hyx#0;q)x"
    "Q(%}K#TO1jlCnyX&}ui8@%4R-C~GNm3CyR4F2XQNC*OFEal=on6c#p*u1Yibn~;9pD%}qwwT}|7H^4F5F*)_~(0XP+Rq)gugdivr"
    "U~vBfGzSh}1W<RRzU83ZF@9;zs$M@YcL<X=Ie2-Pk?Sq!kOWo1Woz7xJ6{F`9$r>LYAjIqhBQ8aZX^G8b(_A8Ggav}CM%s&53e^B"
    "QXp)+k*E{B($Mjz)FaMJYj2vUb5YV1TE?+3eN@#(8Z~8l8qFvi6A>e!bM9FaUL@=rRqSh5Ijdic-Fi#@*9C2k;`?U#xQZ=ECql#;"
    "8Up~Xe3uUe(K#%XW74PmLX!;42+_CE5Rnwf(Hea$>Eq7sLJu^}&G2$?TStn-K?0d?AvFmn-up1|cx9Uj(u=*^8)yU<{|j5-*WZ&A"
    "#k1S<(IPgSHwr&tU!%w+lY$xO>qxE}=p%4$N6eYCh9V6n-n|%02PHyg4WS7i1KGQJMtRRj?XqGUq18bOay%6|yq{m@#ZAo7LF~Xm"
    "9K%|C^Zx<#hRu6;XLbpJqZ+-1Hr91pS+zVgh?Z8GiXj3*!Uu$&Mpv#o3L#Ap4#Dc7%W`l=e+!DhSrQyZT$@1Pl(^6Ff^(0|LTD}7"
    "p_$(>b@GIFy|@MdZw|K#G)k5W9|3$8xJi!03K`IQ0+#=h@dr094tmzAYU6ro)@mH8wRbU&#$UL2+!i2r@#9AjAZE@@Fsu@W`w!Gb"
    "Bl+%{P>$$Y$7JsVNoM@>zo48@lS{Hu46X0OtD<cDd}MdVF;E={tM;jtHE?0r4q63Bn?i6+2n5?5PgJ%oAi;2as=+f=In;)*x0P}="
    "B*D_Lvy2`RODBMYaVoRj$#FhvFzi+a3s|{3^b3{1P*;i+8;Tf7=lZQt#*4if)4>L=gvW4Q;LVrA`Y%2eGPIK}-;u8_UMIfd%Sp*1"
    "F35IjE&+ML2^4~FbpC=dmZWlp?FQ^EH(V8jqQ-RbI=WM{B+C02zoB9F8n-A}Nlh%NGFAXb7y#z<E(D$f@eO&rU{^U^4}k;V;SW2R"
    "5uX<0ZqL&N7TFp{$OdMVL(9}q1{pn-J7ihVlsga0V}os@l%qp9533X~uxZk%5P#!~7VUA%*Gtl&V(mT%1f9XzC!gi|!{Cq6wo2?`"
    "PEEYkdX#u9=yEOmm63%ZHH8lz7RhkI1Ih*br+@oT>%aXc!0XK?Xy}vK22)ZVppDcDEdYzdCEf-h))aogchw8}E9!9|@XRE1CK5^~"
    "K`g*h(2@MkNOg*d)8+an7>xmlJ6TciKpTt-l<QoP0Qkt_nhjYL?^NXUuabbA(;H1u>YRdl8RR7el*4(1aQVk%rkonk#DXD{`|#%W"
    "A@nVtyhHlX6N;eu71F({AWkz<sN>3p3A7r3@y|Al|2uwZrYm_2RhIF8f>DmB@$O?ev}p~?h60537!PJ`bgVHtDJEUoF=^|#g!|+9"
    "+ZoPwleLmAxER38O(9`6Nkc+B(0GZL0}R-eOPY^>@;a-ml}TL7-oBEU`_(l;wgd6Ox2eJ5IaCxLd!kZy3d%<HV8V->{2(orpa~se"
    "pBEuZTFy@K+7`39DBb1*3;3Rt$Ex8Xjd~j4eOT|Ad%_Xedo+TOp#%`zE~Y^(?dK_BHc#H%Ll51e@nqVaY{lkqT!gDFBErN9d&X&P"
    "jW<imXl_Lf3C;MrO{)6Aw*Vg&DLJBl2vmds4M^EY&42`X$+slj-FePP1~Hl^y+z8V<?Fe)?&QuI5lQ1LOKtq2-;6C<r66=DGx~Gy"
    "?XQRQ21bcJ8#M&`00RoR&kjhc7jwrVNxc%D(~PlBZnU~Qe(QJ@&98L7{s(<kXyf3Bh{7pc5M-abE8B;Z!54zz3(kPCJ{NNO5@NbD"
    "r{4QG1PxPb;N-BT2_g#&*s}7IF|o41?un~JPHTa8k*9}J8N@Z9nPLS#nT}n|hh#ZWD1p1uc#VC#nTE5{W?eZ^$3O2OD+F8ys~{$3"
    "7?d8ph_JooQUwn076Y_*NgzFt`ko-LuAUzb_*mG$z<$Q9e<~3^q{&g>%>mOVHIaU2?k@#|MY!;AS0}(b0E8-qMXiGIEkSEUVU{D`"
    "V%)Bs`5oek(aZ1Ro^t9WJjK<1yd}e*nFC(3shQRw&*@h6R=k@8D?!yVUi7|5SP(~c>3JF153uFTRY}e)emv3c4OuJt<_Q^xHGWzM"
    "P5^o;%^W^N(Lz%dw_exqp)YNA_)h7pqZN6F*7Sn%O<#+?2$c$uT0lJoYOE2Y8{7liyw=Vu4el=XmiP?VmEe_PMs!K~cg2MTeEhD|"
    "zv+@lS$t}A2U@i!#V07{r0t)?3?!IB2YWn(vW-dU%x;O*rF56TUVt4Ov<wo9c?3dSlfYcs|LTmoz~3~_`bnlhnn+476LVfvSI1xf"
    "asi1N0+9=B=y6Wzh(}+5?~f&78SjK^ssc8S$8$N83akgsS_HFcs+R<zLnj-e#3Y$d@5(k5NBbjx9a^dgKNJua^)y4fKdCCBWiloD"
    "0v;LR8OfSU<Fm?t&$8)cIEbHo!?YQ2FctvHSCVHH+;x|fj7>6rnPkCe(#nn@X?2!=4|IrT8hl!*kBA#<JdB!M(+k5c;fONKO!yWZ"
    "Wy7!?Bm+gUEhZoCGA;+8Ly(pDD~&SC0lDqc8cH^KAILQus&g$T38<v1co<Qy4=Hu525O4>=c73TF_zaz#6MWQtXhvV5HNGY1Z$a1"
    "8FWxqIWEacYENQ0Phxn${aq4(I7zdi>_mbjlIJ{(GXTq20ci)kccLRvFy>SGEp*NZFlL!Do2DnK%;HR|vlUwK%8s8>e-+}|$;lDb"
    "JpbZBozp*wW_g8&tc+LJ91HY@WNAhpbm?1!-B{2<fGB)vX1y~_go8KZcm%+DAggACS6szNzQpQe8N??3=q*DHiEg;`B7F|qaLX1D"
    "2*_w`CPfnLj%6h<5kUp(w{qr^2GIky@+A_L%!G$ANE(?EC|7-UR-B+{ejHKncSuJVB#!X8wNIOLSUu&ePNHKMiH}Bg*mz6r^8)1D"
    ")afydw)9yq)8@g&@)TtnLHOq8wCH>vU86HFZm*@q<VnZUsFY50n3wLC`qOzcm<KQ9nUE5_=E6z+mGpWcmCb98qCi~71E&kC^r15*"
    "1A6usJ@{f77b(ogC{oCLu@J^#PVuEP2sNEBQ+uJI*OKCLpPmkDoKD(rPm}|?wd}H10>&e(9teHKQ(JIIB#>GUOX$>lfQ1zW4kV5E"
    "p;vXJC<jt6P{*j(gu*Xwp`*z^ak`=7GRsRayGd|QZi)c;qQQg5g2ojaNN5>*m+U&9N{Z8*3Qd4_!QuH}wEqhffT~R5yA;08z-VXV"
    "BFmu!OSvmYWp62_t6IxcuHTuNs_$9y5WP}5rz4_RYT22oU}vAAIDXzd{`D~sj!mo1w8<NuirCjhkhtUk@0#o#^xGw#wSoNelC@?|"
    "j~hQH>p&SR<GOgNQ!KaZY({Yp<pX+#aCa=E0kft~Y2wK#@n8~g^VU73GgjmJq{`cy7|>?;ptJht68g*(VZcFc@MdK>Jt-*9$%!Qw"
    "`U(SazW!jFG&>?&lGv|lTTV;`X7E71Sr#?P%!YdwdBkKoKRZ(~Rsn!*yWGa#ciF4nIr4kOL$qtY$S0B-G{P`DV+O!xThqn?OqSUi"
    "!xy6e6A$?c&+G1?OpBMX{|RA5!l@Bt_!?gXaFeiX>8RxLR4;%z06Gi@nK5J5m>s}HIs_A5ggOi+H25kJ#>l6VYzNyvhbubuW~CuG"
    "wzR*K`<1X&zLbMk-8=jC;u?Hu`tb0#V@f|-MGZv=k@*F3pr>UF+g@$*Lnmy%KH?cH><EtEb5mzO23FQ=L2^1hp?s3z?WiO|X&9Fh"
    "c^vJZaYruC*BBG1D*G|U-2+wnPkB5#?2H4D8qoKen75%qt`Y|TZ>@}FzC`e5(x|%x{7xMPIxFwLP0xDO`%)9YLC%<HIn2<2dpypv"
    "JPA4=Iu<XyW4#e(Nkb<3Fmh*htM_A|Pv4T{YtTOeMpdc@ocBv0mY!kcTjbJ`l5kDyp8~f4>|fOkseacGVtn#*ydkRkECA2TJYp%m"
    "Iaf3aEpI<h1G$fcjVy9G2wg0<INZd-ZavE1Q3(-kHW%t_V+n=RpvL2`zvqdsf_LasmO-U}FEh}pU7G*Hm$)(SW=VF{10G!S>+gq6"
    "R}&KZ`GZ0+czsPU=6B;{c4dIYr&HBCCDTz)F4fC(QbAX+MFVHm2bM=nkGP1(ZSgj0_^G8xSu^;BmkN0U@gxDqsa)BI%~iS+@EWX+"
    "!7`L19n`Q)J{GENQmuEO<BUrs`;l`iWQ|k+N!~o^*Rg;Dfe^H~0pS{=GUPVmI_Q9zqY}f(O`kPvS}Vhp$%$D!sNnX>dbnwYCE|I_"
    "KQTt2fQDU~<sU+3^8B5t<rpGF4WN=V4^O}H{HkQOWA<>kSdm@ZyK_lK>?}wbJvnm<Uv%hpTxhV7*@UQ}YckxvX2P)~w?hcNdr2SO"
    "l~KuiGSgH{J(n1tS(%75MipP=4jD`lK1_w+GsZe=QGUe0^6_~2W29l9mJhHGO8k9gtbRPuj(s*!OCfRR*x#Aq3j}5-zy8CgpG%#r"
    "%a+PCfmoL6BvUu&{pl@b1?Q0zSK_OuE^S;pcnv288<yJ$`s>(JJ*89@%i$fyT358#J1Wmu=ePBiEEaMfN1lfv#*xT18Sudh_fYp3"
    "Gj!5~0)A*A;VSf)(}2I7;}0@xKM|?ZE79$|*QAe4tOZly>?k{4Ad~YUc|umo%}4hlb*)Bowb1F^qq&3)f`NSCt{Sa~V%zhb+X4wN"
    "(pyU9%H)i1rqvMs+5XLiH7?M;ye7SEwp2T*fJ<#r?X`h$BEIEW9kw3R!<_IF^~4vMs2T@SbIheI0~HXsogQF!bC4cSk1umIE~t75"
    "wbB3^>xr**O`O{{Op^4)=TcoF&7LbBjXI-`K1m$OLvzkvP&BMTAzNj+^SFE8ba&&?48z~-hgpxozAuK#newj0A5xd1kN~PY!1F7)"
    "=5nNF3zcsr_b*ZvyIeer{H7p?4s>aTC<So?CgArzQAW$i<4<Kl^?AW(6ZmOO9Dm4Bft83y{vK1FEQMRo&}Pb-X}${jq?f5c%{#n;"
    "y{r@o%_DE@R1FT%FRB*q2}d<I$5F4cEF0i<Mpu=%x)`f=hWDGee`;uv?h^A;VGHtd(7D%ZY8Q4UaTx1^X04b;oi_snqt@uua}>%#"
    "NFBwT1)6z(l{+ymYX6fzK?n9Z9U)#~u^a_Tb{dRj;Hu(^c;G;52EBNxl)=<U%G`NC=xL!Zah#f0UwNfA)WugF0|k=SsOnf{q6qXt"
    "IbmLPoHG;GD7>nHxDc{5qL+a?+0$mqt4ebcK^RpJ-hTz}Vz{_E2#-s(lc#1@v>fC6WardnawhkiZHl}*U;*YG4W*zm4`V1(R1+kQ"
    ";@!|GK>i3E3iFT8yWTzCCt6@y>#3ldJ>_zX(Ukg^E0F-WFPFM_0R2b{y0MI!)+LM=$JLs>M<fp)=EU3VWRaVzY2obdtk)zFd&H)%"
    "-p&O&$I?W?p%8>PRDA4@xaRriAv+p~5*t3=oVZ9fF;BwdQcTa)(d0eC@76sXNd@J%dJ12RzFQ1A)o{^@mFy~#^%$yt{gZxEoyL<#"
    "7K~uX!4e6O!j4YtInE7ZcYJIR48Em})V+Fj?w;=${cv>OH!yyo<q```_9(3qRf9vOzpW}m!$7N76|bAx1eVj|m?h*>!e6;@pATkf"
    "AY<Myj#k@#pd`4>M)5vQLof6m(qOQyDWB$)A4#)Eug%&~H#*a+(qJVq2qrR6#hTqvBymipKyCw<%KTYetA{y=`52>ijDLa2BDW_B"
    "A8Q+O>=OeG$GHnFk0`OME@!@?7uy6i6Zju1E`h*+rKMTfY>3#J04z&F`o>Wd2OkKCP0T+BVG|_*W*vUeIWRF6zv*+$p4k*sgis_u"
    "q3f+Tl!Jl9=3ttsfCUI@dU6!F<2G`Q-q^fQP5eN)<rj%}YL9CYd=W#6!3#)RF7K;XrhDBz^?11DQJnzj0HC$Wv*J^M%Uyf_J5>j+"
    "T>WZ}Joki3hz}domYF-6=2;ntRuoAaC0RAF1f8jZ4RW%lom<1A3^`CGFE#T>D<l;VHe0_8b$7GG^JktQo+pEX%+e(($yPe*lgd6k"
    "Tz<ylI!53j@LA*&CW@8`61b-BAAJEbBAZP1vzT;1BsGHkY}GzO<0W)d?L^YmOY@oSn*1hPv7`#!bNZM%GA6H?8{n@r6|s**Yolxy"
    "bw-nyTv5`FsqyFdu^@B*ptAxf`0Oj4mrk*OsSUsMxEh-;#C`gzE*MLqN*DmPCK&RGMwkDp0%J@@TE7W9j;;AyOBU>XO6?CfC)zKP"
    "o+BfXT9D{Nt+NbtDnqG<it~1)M7^N-%ZU4YdEIOVS_|-pfJha){Vm5eoX78PvHYP1ikZq|CV}HviyJ&(R2TIy(rPEhEyi5}GRGl7"
    "M-d_yU`As(y}4z?1M=}0(u^iw1SB^~3pOEju0#@yh59NEJ>|HSiNEM^Q{538@WnV92_!f!rZGPU(Ju3t@*SmiN|3wFe$gbrL=~l?"
    "iXDL;V2CX@6rA`-3S!lk%CpZ)_Bqq}1;&McuHtsTS8?%-!GlB@$kj8O0D|OxG*Cq9eiwrsZ5s1#R!|B;j?fzo8~W4jeo%>sSSz%V"
    "Apwo^XWebKq4EcqlnG@7v;;?e53DwD7Ah5FjJD=01c<hcNeB>cr=*nb*zg9m2dbF86t&_<SjotY(=-z70&)<ubT(-ifkCAMfb8G?"
    "Gw@d@_D~hr03x-x?2;cNrl|(!A7f_op}Ys%w-iqf-~<d>`Wdg_SycZZ;UFFhSiTpiazbT`Lb2cKK|BQ0v11+OQaq3VgrT9gL4rqh"
    "iH^bW;|TKuPO*g<va78MwBb%5#O>nPI>`Am%r)Y|Z&^)RIO4=@OhGXiOCT1LTlX5u7s^N!F02`i3u~NT*o?<41PN7fXMKuX-?70$"
    "m?F;I3D5i2KWx7CxKr#Dn@LGULQYWpi{q5q-Z?D~WlxYD(jV)&pwSI0#VQDCY@|&oBCgheW!ETKopSQ)R}67i<smW)5GoGyYh@pk"
    "G-n3mxJqk|VnT#fb^O@4G{{aP^39Lpuc4V6GP4=98qU$x=E>^aINUe-ThijQ-^3k+E?p_{;QEEa-oTAR(SvPqKh8@q<w8S&#d0CX"
    "kezklg(Vbtuzc94#4rgPQh}xnS3mLDTe-TRu@Fx(d@>u3fg|di0x~Yi1e&BenN}B(afi+?m!y?Psuc~wphc5V<ItV)Mva#&cV^%("
    "Z7+KI$O7svj;&#x5r~`6lP1}cOdxkpu+PlJeouv;l1@4sRd;inPl#&v5=UgvXGh6g@d|#|kJiS*u}Jxj&w(KvOPK$g8z4z{W-rEM"
    "rrDYPbQA2PUaK_*mW!2&2e1XC@q~AN9sLyq3S#DQD}%IQJ0|Mi;w{0Oi)UWF!~z3Nr{Ts%6j9pvIPBZWSWwW>0_h(Mw{N+($;)9g"
    "7Ae`dZhmrff-dFb?$%_|+Y6s&I*jO626z&34#Q4fjwuh%uEt5^%wN!8pw@p<s$LU4FiYG4x}pwp`-Wy?*(Sqombp1tnVv#^C<1|4"
    ";25sfkcG!nVuzZ_romhpE2(%T1G&xk+11P^E&}y|dTg@}@1TB@u|lFs4X=dl+L))ijkuxaqpp8u$^;>Z_^|M+qeOpX&~|kRNQ8kJ"
    "Pbqrpw!`KLmyVTtOu`7iTf%OGCgKZQbFfRniJS#?L{Nzee!w=a2Iz5J{Q7V3kbML0&h2)m><u2hq~gTQa=m)C#`%o2!S<Lpfcls`"
    ")v(>>Ga1P7lEAbUQ`>1v&cCS)L&1ic0#p>3jExN)4{_szv~YI2k{1FZBpWsZP-CQ{aKP#}CYJuyk$Xk>#o-#{BGYr4eIP>;l%cVr"
    "OJ1{#yQFr`XtrOd1REe2vcC<h1aL^ipr4LJ8NB}I=vIDh1tDvSF;r9~7mE`6FL60NWE`QiG|tjcCl!>ooLFh6ZQddG_9JhESdR<Z"
    "{?zP5P^y>~$~G(qW{dYBEioiI$Oa1(*T-JuilSL16@VlH^iH0qH%3GP6-o8%xOwXax89NLnNLcE?~=w98D!#(#qS^hj6jNYno(hQ"
    "a+r3F(`f*R7`|vOffy3YF5dKN#JUd@DHYSUenz->=Lh0zaZ#vrg#4?S9isaPeGdICop~u&$6?KWAO@i$zYjJq=sM`R;RHLGsdy|("
    "?FPL;G^w-b0e#3)S78vV5rFZwV@e8jb(}G%``9On&u*0l>k`8S6`Sz~cViqg`;7~O&qz+WtB`wldk(vzTJ<O@viSJlhoG0tF39#A"
    "C>yYxPCD#y@Zi>Pf{ca?LWeQ_U%F+skV!XX%&qj*c+&tHLwuFCm)xgBzgBcf5c}!|YP2V-wixCa%monPjc6N>7k)c|8<{jTL9~sh"
    "62Ba+o>BJ3i|kl{Dv9S;XVRPam23|bdm=x#<cr}wAY3?L5U@yaN_UkEV(hdw+)SuR{T&BB@SwDO-(%oKtsCODq;-$2yJyYed-1m_"
    "s;kklhFVoz-|t@K07xw*<r)C-K8z!GybuNZZsE18(i5XusF&~nuofdc?Bl1@vWe&V;Ns<Kix07v8Xe$zqG!evlrXi1sT!r8NaFLx"
    "D;BL7>ThxBEmcLy)*}hVxoE~cgOsRL@3IM^DIeNoH$26-At!!E0HPPf<X{K!3Z0^%t48vxk?D6f`wF$we;xQT@j0-3>%kqslE!Mn"
    "@|<HKdyj{(ziBh(u}sEkeF#8GV;5^sjCy{*kfXzA9BR3yO_L5m{2LbzECHzAEd-x%`ao8xv-KMjJ>(R)A{-;#^WE=b0HO92gHlcD"
    "7Uh?-<Y=dOoooE?J)>PbU8%RU5?>VGM7?-xl2g~!n`e5`s^&q0Zu+SC%FRLs7(2vgqpZLafiCAtWIpSw{7#bu7D50qO)M^KE1gaZ"
    "(#qZWLkAL^IlniaJ-YvE#+fT?6MXN?T|DuX%`;!!zNcjFo-$tio22_hy7Q3?E`~%eK<c5lrAsjYHVd$1mPC(kI(jCtI5z!Ky!+MU"
    "AjKoB*a49knA9wRoXsfr#z4OBXK=vxh{Byz3$+LK3)dsw?<MUbxt_)glb;??07Ea%Jk>@?=AMn{fCCp>6f8RwMP;lPJ6%_%vrisB"
    "Ec@ajHv!;S4e(u{4ndDmJbc|wk>17#_BFw+*j_xi;uB|va>5Y;EK|V*nKQc4L3CbDs|#flsp!tRJ!?;bJ<xPNaCPEhhZqgrBoR#V"
    "zp2T%)OC_=#mk6`M7n)@r}&i5n%M>^#$#+nPB^laoSbl=Z31(C8WAC|a{2~sgfRiAy~CN}_0w|t#4!L-66*Z+QmR?|7#PsbjXBQ{"
    "kCAyw5=ul!l4wk76yjlguq;=vimWj?UQOkI96v5{997<=j>O|Wh{Ub!$AXXBU?05xZT=S6sPU&lZCd9gtuk28HDQz?1pl?i?F*d@"
    "y`D-wy-iX|oL?k=YJPh2o7KhMz2u?uzoY3GzY(A7nShq6$yre2XqFssa(_dJK|>02XaH+tGEtNxv^X&jXVblBm-2mV+55N?VmNK("
    "MJ+)pIk^!&J9^Wy>!`E~xiBu4`!GuUDZbUy!ZDrsm?H3Qlb%n3BxoQqCrJejdoYYf%NKJX8O0vy00^?F>@W$7dwNr6un>e?+2P)V"
    "P9BcdEubA3i#y;By=v;tOOX^HGx&(E9H?^W32?F+%mj9$dpvG#w&)~LBo%<&h6>}G%$0iK`QXlECbr4lV_~6Mse$vYlpQq-biRBn"
    "z-S;ZiKcx?#UzgM<R~WxzM*;$gT|o<nP$5WJ{@38;aA0}UqaYUPfNb{3p`S7S|KHa<M*G4!f;s`ed(`a(NLae=+$54pw1`Bk+@?A"
    "xym!PdFi^LE};YTBD3uHFVi?6U?dqhhe<B89q_lr`BGt%9v@6<V;vvwzl+CmwPBEL#yyxJdnQ4$LrFKji6#|OLUa=(`|F={u{T%#"
    "$sG`NDsYWdV=`*|iCVQKC?ew(++9>qXCBZ*d=a9U3Yv*Slwzi3GZ^6s%H9f^CY5puB@8?i@;h|G4%~6ZNeA*iRI>6)jTCu#kw(BN"
    "1Tv1lvB-+6I}<YKU6YWH$=LSBj^~r)$;5nsz^7PPp;b;KbE3J&gg{-u5@e4gP8jzO<`mC9PiD?s?>A2_RC4Hw!8I;k7+w!X)7DTW"
    "w`ZP|0QO%?OuW93pUOvw+A330H9uavWqNj>OSUv)u&yZ#N{v&1f7k0c)YKIk%!9dfS5id)ZKXqomMXMDoi)9v^96Ul!$ei`m|?}W"
    "gf6JK-91$qkk|s7RhcjnF%?^s6NhL|0Ca1@-7oQGNY*~?Zk^1$)r1x3%x9kx)7p7=G%RWZPJ{e9k|P}t33<^Oic>5ggtto)TfuWf"
    "k<bkQSooyja0>kBJeDfL@2-Y8DVqgt`%h+^)(i&9g1sn^5)Ws$5Wxj&XUur#2kMvj_mE;>5`Y8><F(*+Kg!)7amD|^?6Z?eB8809"
    "FpAIin~gay$paH1Bv19*cXE;N-$*#We5vI)y3JH3SuQ}vn&`E^7-)xf6fr(pt9-e31A-`9e$pa4JhZcsM$Gf33PHllD*Rusac`(V"
    ";^{C~meMa)Srbxwb?cg;-P4QkucjC>iPJEgu<=BUAKB<8TKFPcSpg4v{OxGCuS11P<pLo04~kt#f|klyM_uBgtDWBO>{L~Y_)Er_"
    "(7huagPwFGmSfQ8(G|Kt-=pWs1g7bd(3_0|MkpW7rV7h~quiDx+J+dPCi=9w9(gm2=6XC%vZ~(CbX))CKOYOtnVkvFjxs2rE-yWr"
    "_jsBu4WTFVA5QF9vSa*$A>Tz7+UgJ@>qJw&MEp6<5H4a(K@lYkb^IhY5(bF1w~1gpr%65iO~kL34cDgN2lw9sz9`ei69!NK5SN(N"
    "Bl%kwb9XtwInQU-90t)qQ%<NnKYZm|!Y&V@K5eY~(ew~;9B~?gP$b=+R!Ytln%5jB>HsR{bOsG$GK}sw{OqQf0Q7(}TV8CgxTDFL"
    "cA0cjolNgq6OSR$bi>b$ZL(Y_;op*viDdyb!}#8p!AMz~dvhU1z-$aq9dyE2APHc`=m|DR4jIJKv9O{@VK7oBg!a~!jqb`13Jqn("
    ";|jwmaeKkR3BbnmME9Vcxd_~gHTs7rJ<wIpZ0fg#3I<kaP~eL%UZSm&&(a2-vln+R!bGI7(3wjr?cvpygL?)#sp8<@f`KeE-8>!g"
    "B&UcUGiBj^=1lCg+f;>h?2%c31Cam?+!A`^C(}Gliv`<k9w-cO{Qn7iw<Sli>`c!QI7LKeH93#y06YLsINVWwh)BepOs0p>g-phg"
    "WX9H*4iwF3V<fMXBfSUTMEn2#wH=7+=IElUt1=^SaNoZ7TL1bF!>l>R9Y(@LM>^F#3Sa!nM$b+R%Zuq*7O$4v7D8v`68)UcUILbX"
    "Vj>cA^25J33{Rg9jZNH$uc2&zG1mEF10i#jQ#};+70pRT`#GlWR9(UVvmvz*Lu8#QmrPf(K_tS)S*aWxNO5p=?8?z9?Ol6w5=2sg"
    "$6kd|hrMwHB;7S_RXWi(9$@KNKVfLT<zLn<Ee&BCu8TgyZ&R#}GD57SaEP24xa{V<TNb#N?!XU{)#;yQ5zA1=XN5nCR&aebJQ9yP"
    "Nfw{p9N)U;jK#4@O;v8h()|_bsiZGuJm=T*Cg2g!M(sL_L50kAtPi!+X^I`{_InI7+f=cquUU_wUK-#w$L5gnqGi*~+*N><V-5wc"
    "?InTFTUy*CB!L{+&Fh-Jogh+8sM4o8na|HaN;JW?8?w6TWF}{1ZHt*zy{D^!(Fo?0lWNgNvX7Y#7Vi@X67zW>isn{r$8Z6J20iBb"
    "Y_OUiQ&lqqx+W(V3#}1F)y67jrRM4H-3k0ly*lKrz;68~du-$X(U3lou12j{Id>PQX<NB}d^IOeA4$rdQ+1$B)eY|OQu0At2>F;m"
    "G_t42*|uAIL}z>UmvqT%lktT1q(4wws>|_BF?*v?B4?_y9Y^T*0Yb*QmGfR|^llMQX&NY`o>Z6&5>Q2!Z)^$0i=wv2yCU^joBE3&"
    "c=Z|}Fu`7MsppB$T3xvwbQnN3(LWcWE$|Qx6R^M`lb@K}ZM9tYvm!<}v?f?pFP7F14VgRw?FzwQ5Smae6HjYvITZk9tZapCS4U`)"
    "_&XK(9{HIo+rfnRmBR`%dEU%E4I)ork9IN28l(Od+9by|Y+IY#P?hM>5>_ZEGV<QLpgrr4Q}rQgdo;QPwipZ8V;aWsrir?p`PK5m"
    "5M9M&R<B*Tu`b^!(`@Nz%-)xhGhV@y6I57-K5T-UjCg7V=$;Pe8m9Kz(}iX03=Oi+Z2^1f`n02)kf3hrJ$+)lW8JziJQ*!7)%DSQ"
    "$y|!esfJ1r)Z!a+sKxUcbQ6(r=KH6wRjf^g&0mz11wd{U_Uj0~*|w3D?H|e^kd^l57L0H+FvhI2;hvLeQ(1)F^y+l$ZLn-ca$}xx"
    "6=J`21mAvCrjh6rx!{EB?ByZasfFVRwO7O9g9cMxD%W{R)@%2t+lBON=9g-gG}m~yZL+}{KKUU?2a<^#kK)}xGGxg$^t;4DT*!h_"
    "A#j&XKc|EG^ZuWzJlooaoawVDnq={f@Ed__L_XJ-oz~YF_msG`sww5Zyv|Yf*ja4G@>28b-=igkLypa57PzK6&~WIa?n;eAYB@(3"
    "C9&NfvtjEU6te=TH9XZ#hb$>*JiAXvjzB2N%Khn5r~c&II68+bt!F)8ST$@~n$OFfFJ*o5W)dtFVV)&N`m^H#v$2!Y#DFCAtO!Mj"
    "xTw;yRU7GlLL1u-vvVBd@XA?D@}amjFrwuLJ<QBY9WwR4cnQb7)O5(h2W*56q<H@1&oZBP+u^gf!p*dyc}Y)2&s{jSwQX<T*}rI)"
    "52b=G-?E#{Q7&ESH}op>%BSfPmN+$qmAvHAR;VwT4iJ5OIIAx<z@gGOgdLU0*>(y1yhDPz1a-Q9*S?cfSP0mE7_iDWM3_GDsP!Sb"
    "UzZlh?FxmVShIp(943}?Bt_p$Ytrz*x;vzUQzEbJ^+aR#s?ok|Yrh{jdul;cdrb)1PK>Qozzmh)GRTz<c@(I18^})Af8uKQ+n`IG"
    "R+@Ukb&u(XE$W?5du?z~8V%tNS|jO@QETyerzdU|vnudth#PaN;O~l(-5X|*tBNxAO5g>X9~qV0R@wWDSen)4I^0qVI|LcHH$!5N"
    "0EbGg=B8|$&N1-c2Ha;~4TJR$X9ZM0c|R~Z(k`;^y%fbPR(G#VIt`Yp#ouUSmp1UI4N!xc>e3yXZkPV@f_Fb02+bW@E0oWJd)|s!"
    "m>K|>7&(}pf(twrxoZBje-hH3DhfU>vBrJ%laItm3FBDd=P=zW0V@n@RyQ$4_@rBmX;5XWU)!XIbgw3RlfFz_AM{$=R4TOfkls{3"
    "Fs4RoP^UULPjx>vp#>>C1IW?Zb8aBwZ}7vWyY>;hNbu54QP&*~SdA1^0e?WxukW4`HlfxR{0Rej7dFHPT-Q9O+P;H=30^)go`0rm"
    "#1(?niuaxY{EdG8*(bvKT8h8B*#oxdR~oyZrf(y-RgM_nOCFgXQ$5ugKPQ3D$eGefI5^d}3k5#~y^N07^4Ka*t`B-nJjfGNu82H^"
    "P8>awh@DXZ8bk!E`DPlUO;1Tz!4w|wx^Utilclu#c~{i=hxEMRpW-8ZbmXSx1i@^(s$#K5#6(uE^$BPvJMG5GR6CH-C_gx{qt+++"
    "mu*RoML!sppG#t)aY|n@Pd00f!&!sA>9ahAvWA6i+26756cnDy%T$Fd-ZT_@4Axk(Q$!q@d)Xg<Jyw1WC6l55vG^+i9be{je7C>&"
    "bp?ND0{#I<?8N9V?cfier)<<Ye9cBnw?>UdpI^$sBKgBSeHM$FVP6U7?Siv_^{C5$9rZkXa3dwR8soFmd0?Y_l0u4+dG$tUriVLZ"
    "iHhKd|8H-kAlEdhAjQ=5ST#C5aP`%ItmF<qgZDI+_nrC8Gvp7^vr&X%O=p{1EppgoTVAbDH8IjANY@`&%%<Bh_X!!BvB?m2<CR`K"
    "6R?G?e5!w#wrTpHjaU?H73U@X+OjG5JBvr{;3)*?*WWjhd|Nfyiv#bnc9`cByc_l@DB&~mwKsZf=rA3{$D;__+D86HPrFRbH>q8?"
    ">0H?K`%~((jcac;yw{<#la}ug+8uE}iK6zV@;yEGf08n!c)kE{qK0pj{Hn?#ow>(I9sbZ!tRD3nv!D%K)Ryf_ImQ!6F9^X+6W&%_"
    "vTbU7U#?jyqu;7~8Krv{)OAdovT%M0XttN@B*g4DY2L@QkLsEHo598|);?|2>WOA1njN(9bZ(0mu~t!|GWt^P(tgg%cY|}A!_i%@"
    "n>NRNdgb(H={tW<opAb`z6>e_bv@hnI`!1{E_zF^mHyTrw%%EEvK5@PZ7zhL>J-CBG`+H{oVHVa5U|LILHO5DH>l8kN7hH-&o7iL"
    "*+GnJPL#y9j-sm7*rK+wfwNCxCUxt^MP-<JYfta^v!7}TLlV<h23)J^KwXka=%3+g`)Etw^<=YN(tn8G-lt-vVRoa}rW4hY(r`tv"
    "<0jH<zPk?HM1|jXX?Z>G(~|6ZT~+aTLTa}uC21Az^QQ-g`^q*&`$DDPZyGG#gzRlkl6s_j1&Fxq-*r&vLe{+5n@ffZ5YfPyuCKZo"
    "G34LMm;WeV=(H3W>*%%pzLU<do8D24)=ix=reMO5+-Iu{D7oVL@m*TUd<1wmJB>C6oBOXnQnS1Ziy!{w!RTi>8|}ZPdx85KmOqqr"
    "4dKb%0dGOoT)>a%D&rv7O)3F##vmS7)?|(2e&lD?^$6r}5YYj+c-2ptQK8EC!v+hY6zq|*Z4TH;Z`?g^&`ltZ*N~1ZI!IlhHhR5p"
    "dc9{(*3{zsEF@AR1^uIy)rqzeQBOvhNo}#Mqz=C2v@VqnyqDCgAk<yw;lm*yx)5+eoz*z<6f<!`$8?7WN3mi)gdG4@YoKCpm6>|o"
    "cmgxHq%)TbuKw=|`-%_u909DOD>RXfYJ2QnJDtzZLxfXp)W{4ceHGmMA?B$JDcO;uEkd}*RjX{pRe$1#iHjKd&}*e834;-dQ?u#x"
    "hlQN-FMJJ62bO>l8Uu?U==|iZh=i|pM29>~<ZPi)viwSWeec24`6VIjPItVN5yQE(=K$!85NpoiQ6iFnQx3LZM6$Yo0HUauYY)ce"
    "G<M8{>o$i~A7WBC<ykK;AW7izXrr~!{-4Yl!eGlLUg|4v(wiuh)q%oG?p6~LP!OxQC)Rp}?{lHE56N^fTl5(+HK`$;$-Rs(2Xj1R"
    "*`(k|=#bPEHRNRYsm^eyu*6Gm^yI5VU>og~Cy7!zg{n5PCJ$Jb+1`&{*i1FV3bpk!rR|7u;mcyeCfo*=aPCqil0Ndgc9_(Jq8zD&"
    "pVUz%+AvseGyBTdzJsEY{Q5^@;_~{rX?<%ZEJz7si?+6xrXZe^=bL2qc<>?J?G}yyLx8#?UQui_L6H2C$)iXi%pQgA!AFmfL8pAj"
    "1fzf(^+8kbsPA%SA*9n+bIUMi&hena`|xP#us#_hKvbH?x{NfXjzEvp3QxXpZ-r)*w4u0Zt`$jfDh1_0N0{f85Vm(%W|Qweu@#<?"
    "pX&M?LX;9QnVWWh17(h`z9%Y5Cx+#jKFm3~FHRTOb8LR*zW{9ERJ|2psDY93eJ7Ca$Rp8*EXg)2xiK;m<||axhWTNyZnIk^P-i<%"
    "d?*K9;G}3G;epH8IgBiMO(y<0-2|~Gb#OWm#m(1k6w_kgYjX*7KE1;8dxjx5HtfdE6lR1nVp20#7NT>dN;;-`eX-ehT|YcHIt1K0"
    "hEQ+}Q+$1npgEa25}>_W*d64|o|-UYv(jTBcA(;sbIzS;DqE(xZlP4Y@VBFnk^F}(#^UncxPii<q3*nMY6?@PJ1^SYcej5ErWZg{"
    "Iitspa>GM$AsUG0zSWqsf&q$6Y4A6^cDSF|l0Ti*(1Yc3w+X7rioQ9hie~h43AAl*dfg>Tx7Wu2aT&=l6gZae7?)e8)uIm2E+!Pf"
    "Lp{a+YRvHe{2l)x745Yiwa5QHRby9TwbnVDRHcMJyv^q$?AL2W;7ob2cB@!Us+F}TI>Zm$VLDghWmyR4=`+!T)sVM4VP7g#D}T6|"
    ";*pN;eY&A}(q*AWu{xWK0b$9Te#bt#@u4JwwgUF-eVZPMAO00cE@OC2jJ(FV+?7)V6H8rQ&D5p}d*POCbGdU$$#U=6%Z0@H9_y33"
    "jo{))Uno25Ll_S?-3RcurU%C(Si?%=lk?pXDW7ul<NYR?MuZe@N%~oxrgn^OQO`YNDz=|sZuQPGfJc_T0h1D}k<zZ%U%WoFouU#E"
    "u>*VdQXch(A|5sTX(|jTdU!>40c>XXew3E?&Fxtz?C1Tzx81%|c`u0Y*^S>FbY*y{xrt@!vOs`~!4##sKH#sJ5h4+|z*$F5XSUi2"
    "ue)s0pQrV8&eip%>Gu9dHpN#3sMZM5Xg%EhJYL5?FbnX+cTK)<#zncaPq-|6HDK+ce^gy{s0TIYsI`scY1hKqdOLYrG4O2y`kU-b"
    "!oK>hS}o#q5Mgq26`ruJ?SS<ECsQrH$W*)I7m=#*!~$8mMc4ZYzau89@;N=%y%__L{XsQT+x~(v1Vm6VaIw1TAMD|YWhgZDR2anH"
    "Gg}dz1Krf>y$q|Lo*<!oc&&totv~Fdm1W4Y1uOUo96T)yh;D*whE5iF=1HZU<Q(Rm=bR+geLRFFbr}BXzxT>mQ~AMMwGj}cJLDyd"
    ">oEv*dgzV|H08w>e-kk@>|Rw)y$Rp?4(rrwH=YtPpGQ>nAyc}B8SyQ%%gE8w@4d`MAx9^gted-F+#?$CA1k`p2W#`nAyBoCgScDq"
    "iL8isNjztLTg*RttXpNe?1bi6(?I(ZisIH4it4He4@jk{v<~$pYcSszPiebv7!+h{%qs1OB<A5_xULZ%54eX@O5ZVTX3Jggwcm6-"
    "ehxM&J!LZtVPm*_gWmOC<5($ysmRn#?<AT)RT5OGr`A&mAAM(N=-!Lql%=z?{^^@v-lgJv=L-YSAI!iVqTvB+PMY;GS>}9lwa;hA"
    "hKTJoH08U1Kp#HWsSoD}=GL5WxV$ut9bE3lE$LoxPRbVO212?1lq>G+P%c_Py3ZQnBFFfUxPJMm{!;Iv$X0tL9p35L0VW=Ok?LbR"
    "o8k*(Z@PeuWE6`=>Sm#FL?LTmiFv`b$q*B>vc5W1E%?>8OD&u5u|FLaziEa3sq=Z4Hs^XbA!nCu^-kDoB`IJ<#M=7<EU|b!V*mUK"
    "O(Ioia!L~AqXC6uO!iH0Cg7$WPf+C2yB;y|(+Aq#vbQ!#>pVBdRPqNtrQo)5@rrX+IPUnGMpAvb*R(FS#y{zaqhYGvV0^vn_lPEA"
    "Dd+^0Kk`t&<!kZ{(f;K!wfRr}R-bfV)#6w`U$eLN<}mH;i9d|}#DTHaxr{MV@UK>r1A`Bhz0XuAv}w(VpfW`}ULM;{tTsq1Y#jU1"
    "?E-eLTKH4GwQ%JcN_o*>h?+@9Y)>L&6%*tkQ`#PKJ$itIOyOUfeAhLHtW#O{;{@ggQ&+W$KY@0s`aKUqCk>y{QG*Y<CvRWO(CvBn"
    "Ax9Dkp5nDvvMsUOqN^hYHkWd+PnD?p(M^+1`SnJ$8W}EL_>*G(Ogg2m%BA}5AN>!*;(K}kzw7V5Q+TSB{4q&9`kbE<Td(o2%Bnb*"
    "BeZ(x5=|-hq0CNbI1~<qd75qIF``Pe<;C_aUh>Fi{N=~}DV+NrNDZafz;@L@mZQk8n?iAN8z>7Ck;y&r9pndYnLyP`trAIe%IM(A"
    "KYWwTjipxa^F7=MajM(_@;IkXrJHpB^JH4zKm9@Ni<av8ZoJ#bt7J8|n|!e{d)2XOC27v#FG9e^d?(WGF|Y+a-iXC~BXn-fzKChH"
    "RQ2q|C~Bac17w3yYbmA^^%{veXmU7RkPKk_TZm=#OvxfPH3u!Tp`o0PveLO;>*AXS>5kg*_%O^HYrN|nJhJKQ;<==p5Raspg9;Yk"
    "LeI<PT+2Y~nPz|dvfEbIIi2EG!~w4=Dt+WurFhPMDCG6o`rz-2Fp{nbagB7c)LMD6*PTVP6%lP{c(-|%RC956^5-*fkFn4R1NTYF"
    "BYi|2EZI16orzT?J-?<R%SlhS;t&sow)o<22j$Mbc1kE9v3xbyZzmVhsbpCG`ZF4`AdG+!$qyVgllXU+@b5(tgu)Gbs7rRka&Sa2"
    "hSIr4284DIr}vhTD;m5Q2Im9f&8cN$IR16v&MHKAb(Ywq2kDT`lHz+)d^5PF^YFHZ^?26_uo{hBta2oTW~-@=N%v43N#z9T;MXC3"
    "u5H<*xWNKTr8=ycG>6N)PF}BWrdIFCl&~4y$3*0#_@H$7DD<Oc>0>bM9yPMrYL(6>TPC4`T<-U^%{bJ>>ICl2_~q;yQIVF|>T*)x"
    "wK8DrS4YvmyjVD}g!eFv-gVNQInd3b8@&duwujKD#k-uYsvMt`p0nc)d^o`6hjw#ez&X^#jkD>wC)}w=!nG8Vr7Ok9m2il}p4ww>"
    "&N6*&)6U=pFWbCB+F4WZ&GK5}@`3$hyv7Odtj;&4_1hwR5Ih(BfK|GaPrv?btYq<{&@|dZam}8awnk&RI2TXl?d#xMqiTZDdO@R4"
    "rcl=Yy)Ww2W%|jfk@7`Uf}i?ci^eV~@G0M&`Kkq%etuV^ukv-io+tF=+gdzcF=-#}lXhFOFl?7DaQRgiyST*se>qO5E8oHZ#_zCv"
    "i^+TXs1kBr7{UJt6@H%U@473G;^m?<QS;wIU8x2*ieT|aS&F1^JqDmc%MjL0cP>DcKO2JGr`uxDLI`M&<?*8ogBoU5Hm4C*(}osn"
    "xH)Y4>FrJySk9NF<g0w;FU%6*r3RI}UB}x=D?WO#@8E$;=|&@xBdhG#rE^6O%C(HIqDR?))AI8(Ek4~ezu*HCdZ{EX)mcmPn=6GQ"
    "VH|i1mfct7!Q8B8$Fk_!feyb25i(wZrrRhMnGW=m%SnX#TVW0D>Z*C304bBVT#p%ZNDqn!2jTl^7aKWWYR<8%drv!mls7E0RuS5v"
    "w-Qf>yc?Y{0G2iv?R<5r&naEYJaVkX*rXRL?g~7@+Jui;YSbX0IaG%S*U@>RQAA3B`(=|X>7%xD#6dBuK4tGU*pC)(RbM&#AI=g|"
    "@o~(<Y+<Tpt;t_R20vd45yCv--;U|Hj+;X2?_-z>O?GE&p|CHx+-wBTbh@e@C<@~1AP4EtOV<WyZL`mJ8tc91VKy{{fI)en@q8Qh"
    "mTi@R##2^|$|PIxAZ;gGNfG2<S;yB8nA_%SDHkVXNLs~ntQ^+Gxdpe66&CT`HL{+T5ubTU(36+_eX2J`2)BlLWx5cfL5dNOLdvgL"
    "vi4{J4?9gp11@@)TNBNf$51dH>^Fx8*2L_J8LBK<nZB_?Y-HdGT)M_PDxo^&+@|s9;XYvCxlaF*iX_%h6n8kbf-8U*G<Mv$mIxL_"
    "Y5q7DG-&AqB8$~Y^uu|qqUV(!#2US=?d*Oy)V@%<PWbJFZ7$l`bGEb#(~neep@Xb=MAr6Dt1=-{1vi#<GW8nn>Jp*X$X6iTw|7GU"
    "?Eai(gtpmS-Pb!{nwh%%N#^UW<cuB@$y0@OA^9PdZTrgbPi8hSWVNFX=IMg-*k}VZeM!yUmRIcvjC!*GQkQ4+^FIuglfDiaVt#kf"
    "_k#=jU22y@g1h&USOq&BxNOwiUo;3b7*>MY#rk>3W0bTPl)Y1o)zdrajFc5W6<@X!r$eRg<s>kVNi=-$vtOu?B6Dk3#p!2`Q6I>Y"
    "=|!m0q`8@Mn9w?nv!laXEimQ5_cDs_VIN`H+ZctNotsgt_uWD5^HLc+E??Cn*Wn?(4i}@bd&fF(xXS_#n3g#uv*Jp$Gngn_r+w*g"
    "!yOFN^weonYAZ!I=!+3@C=_QXvq7K(7Zg(`eT^C9c91MK(}h*?Bd7NfS~%qIjj)!0s>n{MHL?(fc5=r*d(Pv>t5LHE7kV&;Jdx49"
    "*)e3+464O)*N55BHcdR4HEENn-w=!9C0IGnHhX;a9PU;`G~LPC1$BxY8Y^+d5nizg6H9Qxyjm^S>Qj$e+6BcS*%P!Q%u`vH^1o=0"
    "O?lXr+#d5p*dy1S<`?Nr-cr{UAq*3w!blK2$f-PJaj70&M-Wt@^qAD$eu}}BR~bI}c(->>>1*v=NmXB}{vHTTYiy6^a+^yJPh#VQ"
    "!EnA*eE5G&{&-I&85ykH<Pvez)S+>g<^g$QBnV>CV6DhkCuB`L+ty2dx{3+cYeKqw69rB7FcFB8BQ72u`!mC2Vz&v4X`Hbe))J<r"
    ">AdQO2rjIwg40QHVyn)CTs^q65i7$$5_s%uv{<F9R)h#M(yDaZM+wZ=4q$mu)Cqi7*<?mr9MWKAZ&)zp@iTTz$a}mEX;wj))#$AE"
    "X*?B527#Iai-p4y3l$y|*yF2R)1fL#55QhQe|={M=5IQ+6|#djnshI)#?~F?>Z4OBo9ZC;*t)+n6WJ_NJ;S1Yg;JIc6SgALR|s}d"
    "B&*p&sHL3i@)D847xjl|e6jc|QK;(!=ywD@xxl!dqIS|Kk{G^2Pkyl-=T{^puT?Cjt8}wUO$DCV-%4t+2?Jn3CrHZN1UoTkTC}xp"
    "*vQ6R$VGB!c@h(6YwC~M&}rX@vh)%vg`YQJ#kxztYI>pTiES`lF$<DydqNzEM(12JUnKN}!<~`w@6k189gMVyVhu`xZ>F6OCrR7)"
    "dj)Nq_?h0Q1`cVOQbMLzyiLbb6=t;=4eZNnc<sd|C$b_;P2ChwNc`GR{ok(svDMTL8fk(Wp}N!E{E3?E^LFeEdSH&#Q3nQBL&x$u"
    "4Efu!Q$ESD<-x$GXzJ5W)pmv`%zE%MsBx@|c0Fc$+&>gk1^(V~fg|8<8}SwalI$m4`C|@t5o=Q*aYg=PW$@^z+tTbxQpPrDls9lf"
    "7Mu4Dv$w58A-(gH4*X^3^bf%TlYTQDvFp!DF%i3ToA-LY8trFgZD;IKPJ!#41KRdwFT(ezH4EKq18vQo0%fz8N)A4Uc5ThVwS3n<"
    "I`8bLI-HHBPjN2Md6u`1I_)SkH&td`vA#~to}7Vn``kVBmA6j92WrWUH?r^E{65u?jyOKvOY%;uUepqO!b8=O(NtYJ{RL0iTRAbq"
    "7p$fPyJOe9(TYk;SBdWW>fK0cSqy(S9T2j`BJz{wT4+*2QdW!GzKe@~WXxa{N4gU5os<LV0u^@pyCV@5%E0<ji(2;SIUER@g~i7|"
    "H|>BDO^{CIlpjf_eWvIur*D+rM+D<fz1?8f_g{Z5n`n+UeOl<Q#B&G<7spW~;UI2Y-VRbu$%LG>ym^52X=dZEzpI38j?6@NgEIoW"
    "17-Acpp31p4Mm^FY`<~GY_Cys68J+<x1;6h{g1GdM8@NyvFp<FuM$d0ASVluTZb>nbc?H1+E{F_%dbb`qyXbo1Ykd_!TvPNxwlXu"
    "HENZ8v;4&yiBGe~*fINc!B(B8Cohgb<K*f&&)2v$cS`&g`A906nLVNpAOez@THR=3or&@IhXVFhSZ6io1&r8C)m0Lcty3|iUgN~Z"
    "^T%for7a{A+Xif4IK}p49?D?wH@GOcqWB1o(L_Fp?=69JNoE2bkb2%`E23gn5oV+(-{PBNEBE2r8sp~mOei>E3aT4>b@@F8l!4`6"
    "o|9|yaMA@CbSlvpfHR^FFHkS%!SIJWa?zALn!@wPh}Z*M^iZxfeqh@o*h$Bn>$)}t@<%-fGkYMxZWe^Q5nNg7gwTH5zphwEp|Y!?"
    "Al2bZ0Q7-PsuSo0w3QL2I5O%aZM7ELyLNh!wyM3Af<9e{d3LHIapUD>SLK*)ZhPEJvdB(0Ig{sNeb3P{)b1|@L00F8nWmlMruBVy"
    "jJh46nT6RkWHu)=QiUEO;Ah5$O!IF)j;0w3A^LDkBz0Bm{P31UPqi}>zECx}fx@*`6U>HnV@?s*TjUNQ47*7k&mQ5bMSU67J_|@+"
    "k<)X@(D{*Q<T`UxEL-k)^mQLQ2eu8)FojD1(_wQdvr(PwpMN@Bt`dXUi3?$3(-tvW5oi-cn_Di*5!zGyJ~Q1NsURarK6R3I2<Yr<"
    "s5}-YG+|$}xy7lN4(dQOFtyR?@d<-sdBr>6WUNo;kuwr8AmY&0^55Hzw%F=cT*7%^L&2IZ`76!>h&H9&EhON0wWC{lJ*$pA>ymg^"
    "0jF8Kq|Bq7pH-PhNh&3#td2CK=9GQx=H%E_oAK#{&MPACN1ZvQvJ0wpp}nzGg~P`q+{lH_!5OSa+w0X2P9HQiv%gNdsCt6PUMa#B"
    "GBdU#0q~RN@96Otadi<P)}w(1S+HrHcGP`t@qi+{X-Fe*XQaltZbRftS+{pnB;X26HW*9mByGx>R`VWK&f+N%XdvT)GPp&{PfXiP"
    "S&{fOW_glartNfhGhRK~g2X`-Ik>fB+E(krYTw=6jH~0n!ENm`B=nY9QO(7e_j^u0uOlD}i;=KCjPYV?C#iR&mk2Pm3oe`L5@We_"
    "xIKyIswldM@D!@u5mNFTJ}^4NRB*}?RXWvB)kXV$=|XLi6C|(mf_QTtZ)Lll5oQZScQ_rTog1d6i0Nv$m4t2Iu?{5E*&5pAW>TZL"
    "p`{M>ML2f4L0j1mX4fgJ;Tu9I5!JOQ-cn7jyrPPv>DTm|-;WA~=?=xS_TtE@Ll}cWs0`_zC6&9GsEu9-dzp=sEiZNz!NUrm=#4X~"
    "i2zc46Trr<eGJ13lGN(`4(5Ahd$wCb6`u_meNgV1jT9RBDr=(eREZt0g$98+cdb|(a@^Hsyl=YFyvDsec>@aUgyn3Uymb?cO#w%?"
    "YmM=Ku1ionNB5dOgizQKL&_OTIXDM&qn;m|rBvx7{#iq=PCqKT1P8D*InNR5A=O3g+?7gM)?+beZ*GR*-I~2%P|=JM<tu@C+cnG("
    "{uJsEXG|=A{Zr5HEAK|a!Q~r5C-3=(B9gAWHDsQ^kPn0**Q2Y!!5dcZvmMp^eGav;wtvXYq@Dm=_HIU`cE&D>XWfXjE`=jydW9%h"
    "qLb>pLE6_{`SbT$T*_T(T3LnkV3Xbmwtz4cn#Lo2;*SpI_hy_*GD9dSS5;JIrw)6xHXl1K=%Ge5x0p4_%=6dZANnfl!}U-D(@`g)"
    "xKe!~ojcD|RH(X{7{`@Y*2OIsk)@Tu-4qgD0G?4@PK=W_Z~O>CLST;Cd0Zg6J|gv9E0HfJGbxS}ba^9frQUc$+S{uQzdl5vdeLqz"
    "tP?9Ue|aOt?-j5PR?Z@gNqRKXzC{%vr(jK|6v<SXJfN~4LYB+sH%`uD7XiFJRsH}3N(IPs@8(NY0slvw4JY4fP;G(eek6rv*GEFl"
    "A<}7<$EK#vE;Lc;Ibfy1$H2SFlhM}sIeA9W-o-ylyz^q2VsOqt6o*sc&XvgrvXaqY2WT)on;NViRjkxl))aXH>%<l@dD9=Nse1bL"
    "pT@=F%9z;$?MLbT(bMZf)|xi6nf3G9)o*tFna9}6w~0ZQI=6@Ll|s~lD}(Keya12og9-NU{CX;#7Cj&0Ktp1=nurhQ?7Dr;AL?!f"
    "0I$HGW|-4o828*q>N<Y@XuLhx&^t@)>looLZ52+qrUrwy`c8K)$GLcB=j53O69Ue77!J$bzTmx!<!<hzP!yU^@OuNzqK1TvEqUQj"
    "wUj+-Pz=U!E?9b_%hm%zUHNP$KHR`3>wfw}DKTeRU3TdbzxkfjUqf+xiLyn3KL1Q|nC9zK#PylDKB`92%WhB6+y~=85c{b!wN91N"
    "s9p(o>_chV)4A}6UheC=yHXds@@&Pc6<s%C9j2!b*tWGVVmIZ4&pWN0<OUwknOC6oJm7P-#!L^QLE45r%wO&r$k0JmWRTTAKnROR"
    "VTFbZ`a*9_IT9R2r*WjTUa?`pNa$?4pDqh03p+H)K^L2o*AbWA9xe0G7W3={Rbs@^NZQ(F+dWg5<m9l<<o4yD-C`73qmG1;0p57X"
    "O??zFb7>x!2Aeyyqswyij-nNH%t=8@=cu-eAgUdMzyMPs(-=ZnVS*ve!pi3X)9ofwS?%)Sq1UOin8=Zs{gg`k<p;sK)8*==`J?XV"
    "dG^BdY^eb2TdHQCCo3d-!q%&cXV9%HQSFteu(ZY2U@uuRr($3!8S9VoR585X5(^-jo4jB0e=MtTygeDm+JWV1IG0{kpw-k*F&kdh"
    "Vd<*#9=_AkaF;@?L}x#h&Nv)14z^Wyn~u`cP3yt)<YufouDra0(N(7AGImRH9y|nH^(66(qphvNVf2Q+z3OwjlKKm!N7P{X;0yC2"
    "wi?UfU^*>eofWyK2<LRWWr@lzMaL3thoViSD|QgXT_n1qCUWn6yN`q&DSHb?#;s#4dRyuetQ^*}#jI>}uJh4Nc8CsTTwBIUE!NS@"
    "1!$CK%IO5VsHehPyzg>A&&_bYj4(ovx4?evh%6GR<VNtKBBvk-@5>A7YEyaBs`mg1b=iwrhHR?Q(Lh`3-!-E53rtMQLnQ6(MM28q"
    "CHF*TGJh(5OD$kQzUrpFSYV*}L2si8MhW}+n(CyoPn~f;$v0y>F>HD(_Z56w&E3Cg3begwzPYuxpp7p!9Uh@#hwEKii|Bt-+act@"
    "G9`O0p!<}Gm)y40nSN)GQu%9aDyjY%Z@$Q^TVpE!m}t6E;^Mm;*X+BbpOOS@lt#4xU4AC&&hIA*QR*5PT|wR1N?0X@@JW|*a7_BP"
    "Ls6POl=<zoM)c1&%~PN`JpY7%|CPnDjrP8flZZ4I1{S{EU<beSxLois5L3IM4cY3BK4VqY%HgV$ZwB;iu=f5ch&}ZxgeY#PduQj2"
    "URy)jeg{Pg87{lZ%|zE7JBLvx((}1GNlMUT(y<jay3=Sw?htrih*7SY6zkabYF==sKJ87JR=(+EbUL{+ljLzaSm@vbkH_!1XCUIW"
    "W|Gw_42PcUI`Sz=r}^%FOOjjhL)z{lBIyK-q1}WSHMk@*8zMcU#UBs5Zjtwh0#opdk>oyz+|}?0&_$rh)o?*ujV|v?6kXvde1>BE"
    "QD#uYmA@Q?2-#%UY8MYDRqlF%+%n`45s_AInQ0)mH0U>T8vuX4#yEK0W_p25EognlS$O9Vn7j{$Si$V4^vUY0WPmKR;@fRbWsvYb"
    "eQ_D|YJBNz#Z|s)rrSAv<P#32^8<u|^v$geyymXg`_wLmA@*>0#$>P@0<acg9XuHAYr=V`RN7`zOydth_n$KsMeW9Utn%$z$qJ-+"
    "`h66$!-i9<Ll`$-jIPvnVH{6HMZz~!F#)~UpsWry@tN15apVLlohF+Z@0dEvm9h(;S7+{Sd%%q$IE|YwrlM$Y$Q!md<T+|%i6!6C"
    "vo~OslFp{F?{1-J!%lJUF95n|D7l4D3%?*HRGkHuX+5e+x|HnzQam8mHcutM7?>8Sm?7H`FgDpUxwI@#V~>*&IR$UoJjy;U;H>z^"
    "Wb2o~$w-Z$x-c%b3AKGub#$dFs&W!_#O{dlrb?vT8TU}k=gBw+?lhmJ&5&=lv2fcg$%m3_KhkTYS52QHo16-_KGi0Mr^C#2RNVge"
    "=H)O3XoywT97IRX=mS6w+SlxRBMcwV+QI7U{A_jl{AnLLblwzSyc@t&!;Nx_U~kh6=PF%?Y*`(t;GURv$D28~BZghTzlH1tYwRiB"
    "Lni!QWpZz-`ra~m8CiJ!`xL;ZN`{rv$ctIU@(i8#_Z(H9Em^a0JJ=5Rty`<oTS?LuS?8+&+U%70XqSl<##%1-CQF*m^Lx5eb{ngX"
    "RB0gW5<{3{WaL0Oi<{wLJ}F+BuO`pfoFfu;|8=@5<%w(G1`%0luKHGare~{O-QUxEqc$HWC>}x2V_t)|VGa4P1Ig--*rwdM38%Zl"
    "q|?j3l?9OiGQi4{Bin9+-}DDdCRj#AmVf%|!PK$<{k`&Hm4*UCUeMu76%hJ%ho{m~Vdjop&FHVdZ}cl$h9E(SVe}H_M#T!fwOgCm"
    "dKqDqL^p|fi`7bns{bKKiVeoA$^fzp4CDFfnLrsS_<V}gTX;O91!!OS#pxx(14(FN6sjE8(zP)qSD&Jlh>C`7Wv6y%LPx`Ho}PW%"
    "*ZyHk;?z0?sxIeagPo5q>Ufdf%*S@xhb#%FEXh!^iTUjSKW}fUh1g}DmAjb!Luy;Gtm`ufisgx4j0BX)`w!`adipQ_W4hN*|Ms8%"
    "m-3<xZSnrqG|}1;^eA8&!=p+e{pR8$<3=YphV^AKR*<&d4^EpSqM5(u!r1&30m|ZM5nxjKliTNYY|e|tjW=nIHJ0Mb_LBCb<uJ;Q"
    "6b^Sfy97V*yr3oMD@+j^0v4Rw+Lm(fYu&~!yPXxaWvZGN-}Lu+S9l&Azj{r5fmkSgf0F<3tJ0LR-m3dqGoM;A{8x8RgjG2kr>=n`"
    "y2EX_hTB`JsM1q`X>D5nET)=fSOvA_`LeG5nbwTP6@4dzR2BQ$Dj~HT0&iKleF7M0KeP*udH`ftyiDIZ^*$2E@AUjV9Yx+tYvz=`"
    "C`Ij((ohBTay;L(hdg1~?({#qVs!}6Wut5*`pVW|x}50i%_U$e@}?(sY^tkhVsfhzI(UH<pBC9EBJglks$%f76i0n|I~=HH$PJUu"
    "x6!H}l#QVq0l|$zE+j8+<v=Ab8LvtOTytf@J@#amNfakd!FbA<Nvc`)Mh|>1#uCdG-xs}ziYW8=D4q)T;N_kfr!Bj%Pc6L-rO#zQ"
    "ljWs8bk?VkM<hr$E&Z`!Y>r|`No2+HM8F<CUa4cM3L$@>;&|)ZVB-0UOD;U>TiD#9J5)KPhI8}Biu`%FPeRYCfra`S${5uP3v=5|"
    "f|rIx*ygJEbF$rR6)cqf<ukiVKHrJ}oa?5dULrJ6aNm=f4q?`!a<YhpQl{M_6=3N(PDkC-^f@gSzy2<jiK<3Zoua|xClB?{`qHJp"
    "`;Yt6uRo{%7vX%7{_W{d<utg|@~72Wwt7&W1P>!R(n6B>G2Mk<e=l^mL-8$`6{B#K_T)SC+G?N1ll&-`b$AW)bn4Cbdh`Fa;V`=B"
    "t^YTzy~VG8loUSgsdbb7<DU?VJYkjjq-@(eJ^E=FcIBi$AGK#Me*Ne8xy7%4me+Oq|9=J7Bh$pcoK~LN>&1WhZ$x)n{M*0$_v4~y"
    "i$xi`<w~KWN}d3gy<{Vcc5w%qk!h_WHM+<BOkvl{U8eZZ<JhU~6wKiun*`N@gnKa2ZYOT?yJ^@%R-)|nBeyxgFhq-0MBVr-)dA<x"
    "FN>qE_ooqlHt%<dX^6Uht*~@WX^d=oe>`-15k;1sMj_%WWZvIvS5hy5@8J|RM7F+IS(K8>+;ayxYxQ|L<O3#zB^SeJMYL#|<o_t|"
    "u;i5s98vO9K@z-{(?ywM@Z5E7TtiN{tRuB)DTfVR{Zf2F6>+J{4FI*yg#XsOq%NvEiq9V<xk>9E3TNZBLL-Xo38#R`9GCQsE?p!@"
    "y3{-{V?G&=wdI*>TTz3@V9*RU&>MYE*H%`@GMTTg&7V<qSb6ZR>z%kb+~8AQN^Pc8)qX&B^IfQ{Tt1=F!pU&e&TG@lawK|bJ!%#v"
    "O>Y}x5Od1d%fs$afH-y0n{UfGo3e>wfK%CB!{={olX}VO9-aj)zoRB}48Upt7k$}jwgq?WaHqjI7JaUub>7s3d%!MSa<`W6O0G7u"
    "<%YRs+CVqjhAbd@<3ig2u(wJ<i~Qj5?%j+XJBsdypbkFjl3ekRoTg?;vDLh*Sy-GE#p|ipK_ktzV@R^h*J^EH!Qz;A>fdR^Q{iN5"
    "k`O}Q$(l=VjC=&^mN;2~;4|FJi6(#)&BZ>aA07e>(JR)RsW^%2he6K+`vt@JiPPoSSN@kNfTh(bWC&%bV9v62g~)XRv)EB>_lWvr"
    "mY93CeHR+2N^WbZg17CBP!)2su9W02Ic#e!i$4|OIznw1R~|zJtJ_h}@+v3LSUrtE{6~jsAuf<MG$gTlq-e7o9@uBKPH<h$R)Cw5"
    "=j#PFGWg@~+@=9=mAHTaMjUb|9Ci;d#q1@3>x8v1z0LCDI#4-Pp(I)NrxHT?k?%En9HSfm10AJWw52pu*7rIYrq01ikK?OO)(oSt"
    "rtWg>&;<N8t0@-WnBNl)Yyak!yo*PB<~8=ry3kU~gb$-_lW_^YM@CeKn&W#j#sIzd4N8UQDtjQOA1tskh3KCy!QnBzqy}hP+fLA-"
    "4wY#LIZ*Pzrw^;)6;{K~E#*u4Fu$cQJ?$d6Sd{^M2GttyPcC}Zby)bFN@t1m!3Nn&WU-pCK1{#7KRq~9fwz(WB3*yS!E?4>lU&<v"
    "hpL@er^=PZ)1XB2p56!ib4pjdMxnE%oKj&@D0Nv)Zp`%4zgS?Ko&o4KZIPL>>JN&|2(|v#pF1*s?lzfy=4YYl@sW|*2MUiOvPp5!"
    "RN<|{=J(;mMxcX%@VpEe%B^y&g5gW2c%Cu_vi`wvDm6Wq6M2ppt6KM`DV3h}j<L)>#xjFun58|`B-|>j0ztGJNrkCh7;bKI*R4G<"
    "<v6bdQWzUUz`ue@>kI{jO<y<|PoJN4R4dqAS`6ElMTq1kJ>19IyF^x0B6h99L{`}0fk?1b9SKVq;M~YQURgY^Cv(TJK#~Qbsg!;*"
    "I%)cAaPaoM3K+Q{ibG=^XBrA2B)nVhf#n$D%>w&hTWh5*zkRURqIJ@$Jykz#FVT4$)vjdSW`UQjg6q`bf1E5~(ZU^QI|4Hl1pEn@"
    "WQa?}632;eSTDumSZI-`isQ2XKC=}y;m|CF*(&v5CUaFb7!m)F{jd!C&cd7W%E5Y!sW?hC=3U<f#sVO<FW*KB!W9A9)76zbLiJkW"
    "W%^rc1BBB3G(Wu$VKE1=6IxjtZ00hNF0|=6=o~X@lyN;DU0VP&z!D?tRVcDHSmHbgAf~i!r6$Z~qiY|hBC}+N7;(kJ9DvYaf=v~K"
    "u=!EikN`Y)<I?0)McEIFgq<R+?VynEmabJGd%A~WWV%kS3}`_-=rWkqg!P>W-c0mRR5qa1wm@d8an9)~U2wtGKUP-!50Czj^m?xs"
    "+`7i%oBZR4^qAI;jQQ#n>Aui@1kfoBM54h;3qCV{Yo%9+<Lq?b&6v*epL+ZnPNasXknTbJz_hc2_tP}6U)7Wc*@5O_2JJmSB?Okt"
    "hq{?)fFhx~1HaFoB?f*kf3PMl{wvnRf{7!P-u8p|k>Uzi1zfkT=kK-dgfL`P+v`olTd7rty}Ujn0r-Q^Y}v}{c$gS;ASpTNc?VV;"
    "?RbiyT4oDMw|9hGF1IxSXrZes6GOY%P^EQt(P0~^32A?XNfvlBq~lw08UJ&>W@<~*0$3~WX!)M1@uzo}ZRz^`=<Fe1kT?|f+_n?%"
    "T!>0@wqdvmM;^zX()O?!@8@V;HL<O%hFQ2OQ1H3;d2+y-Kc7~|99X!;4*4&wj~wl^?Rtch@GsjrZF+@i?+<C2yViwV-AJpvak^=Y"
    "&qV1~aiCRlE1>03D5}iiSo<tuD-xVhHjaybHmgOT*UbY>_ew6~aRG3As5yuYhQkvhq+4424s8KT(ktD>R{1oeM9^954RpOrKk+VV"
    "qB%n2i3uI&zGVgb=*4igSsuk7`SmYZh>`cy48N@}9)fvXrCjP?|HpgoZUnUK<`|tq&Hdnlx2@&mp1$}Ttz*lcpo*Eqmma~HA|^=d"
    "D*oPLZ}6hfWymJ^u)cz!7AV3*r?0e?F_Y;^|MYlg?&-Bp!BXSX73x{Uc>8Gxai2fS@W589`80kT?JaL(U>Tk=7{gEy&%}T3s%$BA"
    "$k98O>D*c3lv<d8xup`SnkrlWWO&;2Mu&&bB*X4~3UlXdAygV6OP8pJ<fXu`;A_p)x(wgfi$%pnd=r-G94Ig#K#gXe0;+05rM^|!"
    "{(Q2+SjQkS?%UBmAmT&qZtA9{AtKyu$)<P&H`e0g=K;z3gkC}%waxK_8Jqvgnhyw1W0(*_=07bSe!sJ&(+)=gVZ~JwaqOx2E3DVx"
    "W~ANl&{m(H?*5cpmKjT*_zS2UCDjNs)S+a2rhhK|AL~IQ3`{V?xS^I&-IrA4h)i8_Y|4VSx4FFpSecuY-ZZr>ib^tnP#`Q3seb+("
    "<!rReS+*UBp@{GM@M^x-sh1il>Q$+X<>H&f>$(%0VYUd08g{Y$q!UYfR<YqP+kBK{TA~=>S|BcSYtPcEo=*D3&D5(n?yr@@Jcb$6"
    "kyodjZ4R?zetH<SO*kT1#}0g}ft1BO^I?E!`o6>txN4_UT)Lv*3?hpW1oW19UzZ@0*igh>bQ_GYD2;!Jp%DHq{s7_RVRg+E&N?gT"
    "O$9u>u@*1x&7@jG6q#i)exayr46$$0hBn(FF&azDadM}n?fxB(o2z^e#+Pbr?S7yO6BY<DWM6A2yKS`&MspQvd`Im}wXX%UX^xlH"
    "1>Ex2!I^-EVC)==mvl~jQ*IWtq)h*m=B%A$jgkJ-$te!ikTeJz7)cxo20pfIymsxFc_H*?wgQrTXQ?#6Q}*f^>TpS-AuUpQ(Rj<O"
    "V5bVO+bM(*t;_ep9I0pZ`GeQ5V%*Y!%HRKHK}h=Q{`*(@m54HA7s9~`%)^Sqa1xFM$Y`p@lui>QM8(C^j}jJ#w%xNj<wM>Ubfm%D"
    "#7rlUMk9e?=@pp<5&7I(=zJMwry-oZXQ|q?pVB!T*7~Z%+aF<Kto%xj-rWQ-VMzPG8fuwM^;jN51ke-jF=eOt4PX6{&pG8`)j{?w"
    "GVv4WUR$iB+!n;p%N9#1@U|L#b$R$Py-PZ}Br?cZn6kXRFlT91t$%}c*II(tzo)`QQBm)XgiOu%PdIRCH$B`gGzLdV5jZ($vbcld"
    "$7`Z^#W+H)heTg3?F5MeGJW}+MeinbE!)Mkb&aXEt3gvZxdpSVPGO?4ax~}GHZsT(?IHW>FHw(3szC|IE-le%u<?RE00${~B?y1U"
    "UXip`wJ&qtQ?@PkIi6k8M9{0Tsp3wxBbrj3oyxJrG#@%ZO-`KKZY)#wV|Tf^Zrh?04hKjv^R&@<n#xw({jB#$wbCEyzNv$^+{{(I"
    "#8>0gX6pv)4jIFB86Uwc^mFQa*D1*6*=D`T`k+i7Q^^%@<7l8qnds;`MMjWTPw6O|HnS+!LiBaJ8@Y%rTlEalEvZyHI0`vjIHiq_"
    "XlkwrprXbKLos(Tpg{DG);y$x+8$>6@~r~v_N4bxtMKno><cH?^L>@OKSMhq3d8)2R^jJ4Ih1}Dbd{K1^*BP#D1P&WwegI@fqgdA"
    "!Z`~U7--0%K<t-pQW&K6{d(2m*r*sPTfJrnwcgHBgKA1W=4)+{B#pi`_0K}r6)FWsxYd!FwZ)10Dqovd$UyST$h3Bye_^PuBoJ-c"
    "pAM*6{?OxLxlFoLhdfhir0eOco#2?-KpSoX@<LxtaC6SpL+U5jM^|v2ugzO$E}41tZe@uDlg77Tt~+ay;4h8N%8V3HPa#*%5*5#y"
    "@W{P<VA4_Z>p$xMX6?`_7GDF?-@mG0AS4$uFG(%VuYYQqnDWqcrVk9OF|C4Me`eE9+lfdQ>vSDVO;~5v#aiGW<k{K>T-lbR$|P-g"
    "Hvwm-^1bfx{;g-ql~NMF-QZl0imHAE7pX3pkEL4BS<9lVAF4a&dGR;$K7Oy7?ur2HZ+T($GVqG3_R#HnZ5zME&i7VTn%^qVa@VJ?"
    "tkUvjo?oxC4qJHZy1tZ7XKddZ@nFJ~T``QK!<@;EopX*~Qhoi+ZsnJfiXxTja*1;7a>&VyTf6*hrW}0NGKr5ZS~pk&7kCSMtH1r>"
    "wUz0uEhXHfHuO^N16I5Z_sjXGxRl=IHp+z#!uY#p1GiNFmSAh?2Vdvk`Wr=6-WK1kkFP6XXC41K>}zE-r8?<5LiIP&3dy&WA3Fh|"
    "SJ>)eAUZbV^&uLNDmg>CPTvlfvW<3R)5{%uL1y5kb`IzFQONb*3Ip(UyZJD=CkHNv{pln9hWVaVBo1+I9LAtm+zD62HUBZx<<aTr"
    "Wu&CMLqmm424`-17^Djsv9FVi0_E8)1uW0OHhoumvG+N&o;l`6t^W(yMF9}4;iQfLvON5CoODY_s1%_`Ig?nJp{?hxa94!!S_$vk"
    "=Qq8iHS3R)xg?Iw88WlY3S}+c!kO|L3$h*5pldY-D<EA?<v6JR6i^~<NZN;1x1)p3B*B5UeG6VVxRLg-b?-|+hVbmQ>J4do;+N8y"
    "L^vWtzqCXp)l_q}!x@PzYcq(KhtNwNk0t@g?RljJ7Mlxl=o=tsgg@f1rUF+|?(ep!Ne!Q>RqfyvUljU?er^cG3qY`97wn-t*!INY"
    "CJl2%wAYSUYy0EsLxQ|{-exN~vYo90OPgg8-q-1D(xKm}0Bk+diS#nLJWC?IC2ESJBTT8#tq9@Tk+0OT#8$dSi*O9WAIBOM8HH*6"
    "Xp4jE+=m%!<qxCOkrQq*r%=oG-E?)%5pi(PX)7dMqvOC#`%E3vvBckCa}FMBOKOR(QA_5Q!mu`^pRKOxpi5nZj)~W*rE924xU>!Q"
    "{E<_X$U1E!_@IRQkrQLq5P9XO$GCW;*X6lw&g6sPoRX@j5mdZ77uGb#SWn!5nb(T-hYqZZo(|kEW#hHmr91ZAAA)Nu{keE%_-Am6"
    "dRC3}R-^O5)t4o4sCf0_hpx+}24z^Sr`_giUEwX32j}HF^**17!tiFQ9b6rX(y-<}8Q|JMHfai^ttA%Z-4}%I$<P=SPv=%crljds"
    "&Wcd}n@Z>zvC2G3m2|ZgsqN1{gkppH*(-YKVfE5u=FWzdGG(8+m$M7^l88*I!J}T44)ml9&D3K2+rRvGEuh-}`+xr1zx)sN9FJ`S"
    "STmRSfKPYSOisMk;SGF!b#VPYUjj848bd$zAVO$`2cYu^%yyW?#v$=~+{=P633YM@d;7{gf#>xUT)?oz-=Ca%sj(SESktNmo9=MD"
    "X|j@jR@7DEcau=KtYw6+$Hp$-4&sI!iPhI}%Gph+OYe}nngpLp?f=Wn5vpZFXi7G~y{~5y?j0_>=jQl3XM`TiQfaEF^;2W4vFvF="
    "wx^+qFr0`Lv{4(LrW!@2cK1?cI}JhdcOh+~DI}?D#6)-VCPu8m4N+Yc;#dj#CmWOTJNRTc=S1lr56%{mpEhJ-YHAT>G=xN>wD+#&"
    "2CD;o<4TrXaMZvBHSn1zgeEE?8#<2yIFX+<9z(>zxsjKFkF)i!zZ=X;Q1d7*0{IPl5j|YY+k{7>@D4VQj%_a?S@NiZzLm2jbCt@A"
    "Fqs#>_+(RHvnAp8WKxyk?A>(gost)pz}lBD;Qy)1fZ((l(r1(Qi76g(=8DtB{cjLU+F}M-Hb|tfqPgW1yvj7Fv6|hNV=fGTXZ1PY"
    "!vK@TXYI!#)JE_8A9=NhnuCAYc+8Z_9iX>Mb_COu$V4{CG>rPf(Yho=tv@h6F4mvc{><`VKQO04))>}W6Jfq-rd`C&l3euBI7@DQ"
    "AVDr0(Y>kDTOZ|(_QHAhakeK()`pc0;Yn+8t=8g07h9c5Tf)j!c+Y8f`j9pAeT^w)i6Z2#eoF_c^n3u`*KV{$9LKv9s&)@ci+TNC"
    "J6Xo3&#SXD%NRRu_3}P@>OP}!m?nW*afUco*F-zV+KM09+=qt|2+%<oUhhf>V0LuUMtOvlR1<1s#+q1ZCq>GoN`)frqFyNNr<r|q"
    "b9gLAs8(4Wb0Q78IxsJ>7}clBITrqsVrqEC?PZ1>rHnW=0S}(2lJFp&jeN?A%?~MloOo`|aTNi**x>9LT&)qEq|N8rHQBgf_Rzi{"
    "g0?hS;PFvcF>(y<JhL1|)*<M;<A1hn;laBsLeV(u8EhGT%c4K7Hr9nhW{ZxWWM?kjYwNMGm}@%3O}iULETK$wSBm+Ar|~rG*@%N;"
    "Mf-J?p4(@pca>98ReOrR_FkR*+%#Qy=j%)StncJiQrm2mtgW5fGU=a7G3e7xxYW0D_C(sB&b~aO+S}q;+QO4)-f6WwnMJx1V3_u("
    "I1oKz(`f4&3uRd!xr&30{${DwW_(DP45O5(pZ&jZaC!Q@WOT}PG92~;)U^eA-<?WUp~d<#_F$mzT!r_v<rbdS8IVYy)@W2^kzz;G"
    "=qZ?Ud>lF2i&py)7I{6SJeij&>_<^|OiHz&EmN$$y4fgwn^kKAZ`l3D4q&cfPdMyfGAFER`mT%a2QX?GmdbpnTRB_B2nlc8DF_DA"
    ")?u@<n+E`6fQMZev+M<2c#E4^b!Js(46`e+CY>5o%113HVJpv;f#3G3<QKn@jy|4n^d0b4_OrVF8ER6{CVk0J5E@UaIWC>KQ@NhA"
    "TMlO9Ick0q_j4@Wae*17LTtLE`>iA%vSvrZcywJ1U<wO_W7rl1=zOLp|LKz_T-@geq7Z9Y$j{TSe<&kDL2)%25vx>{HR*Y>L8aL>"
    "4z1D9voTeB)C}b5M|y`2LZA6+(*;3fE>!!e{ggK6>HXl8nrswfvbhiIpZ8drdue=)^_(j6`Q_w%a&!6&<$BgYg(*&zJy*VJm%>&>"
    "FIarBQu$ac(i;h5J=70=I?~&G)NDI*9L_$*+Fw3L7t{8o+z?LeP^$Q-B<Su?z^03!f)zK5v!}BmfNr2;HC1G-Ldpq%Jw5Vkn%Jt%"
    "xeGo!2aLG0ld|H=yPVg}E`4yl%0typxqKq0Sh^3EAgoD?33lBgD)q20s&o3=i=?26$yR$}`E%V&d)OlQ^^un)EJfx6Cip}|3sy`Z"
    "oTPmp6s4Zg=SW!iVHu0OVTcw1dZT1{@&KxK>94NA<Pkj>>Y$yYre|0;yKW+4O8&E2NXMAc*|jqrWo-mVENz2X;rZE@G0$7ZgnXXZ"
    "9n2UnvMJecisO=kpOKwvt=WZ2Ro6J$FL36pnX$H_&R0xZ<p=$o1xs*B6_*JMJbYC-!9>13L|%3#*H~%bWx@V+bA)J4$H|26gRJU`"
    "jZfITqxV&gTG%(G4cfn@Z*um3WKpKc)Hx2=+T0)j6<@Q@Qdd(gW`8`7Ws1iXmV4s05R*ei+JQhhe8<*DRhVqVIyjqscS_ym-u~MM"
    "tI(LfuVmi*?jipQuZ~oIb3pDH{v*#DPIGdJkOO-Hh<26E?OL;f*CA3i!6;>Ej~Thayo*v@UP>qH$*~#%+tx@YE+CpzZpq`6<HPf4"
    "wcqAijW)s1rBIGedgE^zIK5Rpgz0pBE;gMTHPHJe<X0>-`Ov5Gb}tu+4q#k=@Lv7Y!QT7P8au>x%R^Z!(Yz9|A$xoX_wDPe4rvjv"
    "LEzK+7xa&UF)i19I<Z8|-u89=y~Urp-cQ}-iYemA!0q>`ZiKr}m*{ku9ViKtTt5-6Gn%>jxo@U{w@YutSA0ze@>_{J%DQ*HL5Xn<"
    "cP2fa7>1;RpyjHr!Y2iV-~tETmLY+BQ<kTRJ<Lm8z}KZd_PQ~vbV>DllLMj|>%EtJ5=#VE5w}TjR09?uDvk_~72h%&m8{?02s6aJ"
    "lxeXA7so5(5|n!ME6<I4ft9#$uwEoj=4!91W2}MB1cXP*V~6r+Bi;WsReNC(yQym3^m@?hzd7)r>fd68Y|;kf*E!w1N>}Mh4@ALY"
    "=Gf5WjQ*Iuw&^mk3LLfh=I4o(JJQr;VJh|Ft_c(VST1i<d$3bwQy+a{+v>xAGSmk`O6!PAxM~`^ctzn#O5Yd{u^1e@TKfCKlkxS>"
    "$=ChJUcS0?=Lgrm)wS9)qfje!5dUY>(}Rz=sCV^&=ToLc-L+U-UBI$Y8`FCzvXr_Y9^rJ+rXJj-OzYA2R&xu$&1}Ha4!RJ0wfdch"
    "3U(dNHyb+@_B%ecf2eE1SA^KrRi_aVr!4!9#r@Aj2320IpMox|l7$rCgkdO7>_xU<_YpSdj2|#2WAezD`+_K!Bu*R*It2{8bc@$+"
    "@ohE~ZV`N~Kk6Un?D#vB`OJ32?TW!Ze1ltU=&}inD~!Sq;8Z1}`{znm)!7@?3ZX<|pr9xYM}R9k#f|meP7bw82rN)FX%9PEe=}y6"
    "Yqi87khQb0l&{*X&sm=rxk385{=}GQ*q@q8V&(PNcW@?F?^lP=ka@i)^#Iy=`ta8iV?+&4n+kBhIcv&{X=R+n)eNt}TGoRbG<|)J"
    "cFz^hP;ns~r71T1oBg@J1h?fxHtGE%uFY9(#Y0wGM69Zt+3BQGqz5kQ^*l{x2Z7UsSI26PXxn2GJGxO4`N)^tK~(wn1a)7Cqz3;Y"
    "AoMnt1_$JIg{Xvu{p$SdpRP8DufiV|U{Xi5{XTUWW&9&KEJOBm++RmHQ@F8j+9RaK0oD@JqpjvS8;_8-8uqVM1u`~HTg@Arp-#ut"
    "1CEibFv#`4Pha(0TfBVmyxUwz)4DdtE<9g4Ni1$Q-V*m3N`P+Z8uR`1?`;c+#TUgudh4;o{N*;92Bb%K#H#eX2=^(?EBui+-Bl?;"
    ";F8cQjW&%a614F%sd^S`>YK<ZIxDIVWfF<tA}8Y)$I?`P<y(QnocT~26=le)+|p``zVWO<64Bw9p15hSJGd1{WETjRNPktLQn5cc"
    "4s9p-#-)l{gZ`k4`1IFNo;ECJK2!F+<JJFYSe*`liL##6z(3M&2+ZHxBy5$QG@D(9rAe^)W#Ldf?+a(ZtelyVR&*(Fc!NoP;Mt*+"
    ")v(LbmajI_&QV4#FZ_d2N3%ENE?s1W2dQvf&;B7!_O0$D6~1j+c1Vx*;qxe6qRqct>dGuvZ+5Nvh?F!mjAZpzWY$SL+s<cAfph5C"
    "{?q2|kn>wuSeq(CQbITY|2qkb+x|<oqW;&xBf$1|Gx(d<<vn9_f0FH$LcGS?Y|K=oXS;}A3;BG`n>dx12vSKete(n}m$XHnnA7Q9"
    "Ayl8!>uMNsEa3*@F64RV@*?7WOYmqPvT@bVVO4O?C@+}A08p1xvHc0e-<Z4iA$;@Q(P?LkInydoWbuo2?X}1G_H!7*kZT<pXd~G^"
    "6_@~kCFi`bF?4ma#r5~WSqz45z?IZ%@qJiR>z%M}==+LVNW0Zx);N?l?-rr@j1KB3S8TMS@7W>;<+iq&93fXa#gEfXAm6KwilK6U"
    "va9>y>@W++JVH>WIm_}RNCY?KfXSQ`6RgqLp#C`L4KKwAaQY!X@p)#77@3XT*c!50O`p+qFKz2UsU~PT42bs-Y<*U=)-vezJ^-ne"
    "O0DkqvkLG~nZ$AtZnBH;Y^!S=rkc@{=AMK52h(0N{j+VbN{S2HQuE;4d&4TY2QKOv4bE>An2$%JsMa5|h_g{|5zKvUM*D}!=N^Lo"
    "_~;GHOV;$wfhkFHFhfh_)#3@^1nK7JlNa}h-~C_tcHlhw{Ely-SkQBIK8G1{dUhHc{IvVK2XKH;j|kK;2EP_5EQbe^-{}EU@>?PH"
    "%b~*gI@;cs`SL!3(Tk9B5N&hIb7j+30ZYuk5!7+!f}A*amS?+KsUzA9p=^n87xcu1QZ!O)bRFs(OU7RB9rdId7+U{c^Sv0|2-_gg"
    "8&+sdaLmCD;gfLlL%4?Y8J}aiusoV3nH}GCH0>1Nb)r@G9}jLP^@J)4;$lPP%Hl#{3}bIcRxs?G*x2Q9ntgbk@zVkbv8!oUv?1TJ"
    "?@nEwfMCwZ8Z2R*d-sjd(p_~AC53r?@!>-3IiEg+{Hh|ef5N)o!B0?O_wPEw=zN?^^-cd808W5ByCPTop(LJNzKX~%umm6KZBU?A"
    "k<B_<Msij<-ixDkQ-2lV#rs>HL_^Hg$5QQ-YW1zGW{|5z;7M9GVz@~aP#+xHv$Fs5;HW?>Kjj!c56D6EQ?a6!sLkK!T~Ui4rI8yC"
    "A@IUWy~24C%5Zk4EwM^zx({K9YARA2+{cO8qAH~v@%|sy#xmCYtV`Q=*nCk-!s|iLm~m=rZ>N5Slud-{U0$dLOqX`T&bX3bp_vVL"
    "2S#^i_0X5{m=^s(=ZD%kf0@*Nw;3J8D@q#@`JbX!UF_)?X8px#YIwPk2;CeI8!~0*D=+dqW<=L^!$gS_m3P^dnq`izv|33&SY69q"
    "2{1MU0lVA>IvEOVQD8JTRd6Yzxy-PtrPte0ADB#Ar3-N+BgUQQzM70ZNaa6#&~4Rli+2-j>TKh`z8JpB#;dB1QVCgnBS_FTe)3Y<"
    "0wy@rWOb@UCC-Is^Jp_@N69Rd0Y?4wUYs__GVWZ3zy8yQ1I4^CcReQi+HyaeZm$W<=T~#pr(ge2ed-s(Nlm+V>4QP8yJ*`udVY@$"
    "IvmvYr|JBmIpF!D%M_Y7<`DIKK28s3Rz4UP>0{OJ7yf1}!YNI!ccwi*WfoBccFCPP^(14e<W#SVLhd$IYSmbE=^r{%cUe#Owuj~P"
    "q(@ciqn>!-+WSlTlphAh5nlBN(~U$~dBT>c3Jm?iH{m2+c6Wyo+@Y7aoDr5Fei+9z?%P5He%h$BtnBpOA!xD)OPg}rsdPfMXsyZ$"
    "Uj_jPx<~>d>3JRpK3OYR=mN->^I`!VKH3)^fLdXcN*g(6Q~poHlm`ymuKld@<mhKANB-}BUMzn7Pn~_O6d5Fs=f$u8gxl2O*Z-~;"
    "Tm1S*{o|k0T82Q>#adbX`qzFpZy0{`7ysqIy<i(vFN!W~qaI@!m`<budoBfh&WIjhfZGO)2gyYPp=Xw@R5WOm6tAP{nP$r`ts&Ec"
    "GWFVg>yV$JpCUu7d?R!(CO|odYee+4bU&<Zlbu$csybemVTa*Z9Yzbcs8^O{pJg}qSr`U`)}rYPE-|fbp(Q@WXusBbP(Ue7(C3hj"
    "e-Ftb!M2M0Bhmf}$x9~`OHV(`Jr1kLV<qkswe77^L0cc30<B!3!l5uh{8^QXPuH+DJts(ib`s{KMrd}>a$Q*0j3_iVk?i%v$OoU3"
    "LOqBE)AeCCCQ_$9AaBr2S3Bb6lJ347vE&>6hFNewU9VO9_Um6yy-ISyV2HDtQF2OyUhA}xwglK|3H!b{y>1wtAm=nDj*`^arTtE@"
    "K%Shbw3&uI&O3KV>P4mh@#diS(uQM8!m);Hm$}x_?c4*lRN6>_=c-~ZQSkjHfX~G0?404An4Oy@)r6kQ;&nuTN&o72Bb7!x@Y*>*"
    "*{Y68Mc;8VWZRr|9qxSf@voYDDt<|Gh17>z@xQrqnV_8N+5CMf89tf*y|IL-;=aBfip&mw)jEHt$&+(Sj)i@(KNGHvDjw1f^|Q|I"
    "$WQiNVik{J_!g2NCVB6yo$GAq+_@^1wJ_<~a#%~X(tD})MC<-2!(Lqi8kwr~r@rSMDhpiR_qwRx#H@3GJQYIzdf<;a%?(pug|!aZ"
    "wdXwx_n$)(**dM~d6bF#)MI&BD8vqFq=3Gc-dVXtyi<5Z2ZW(hxB7#HN=ZpM+o)K-sLN#Ys!klem<?s~01kEqT?xDKJcO6gFUZ%I"
    "3RZQgj12UuX;Zq!aBoUWH2Vr$)rlw%je{1Rt%_;Vgz2zM?}f6;e2=Vn+PO&v1$6EC?6g}V66%qLfPtO6?XKk@GhceuOLq}hqyy=|"
    "vEKe*k-1namqtQ6GPd*-rn>gY-QC`Vz9E1vJS87plh+JIU$B6}>Kuxr2Qtr2)qWMIa;-<kbE8>hTkTQPfls@!O4M?mHttorFTZ29"
    "lWNa&kyu;b5Qs>t3xIf)Hg+G2D`Li|-?EnGRTx-xuUCs1>5{je9ioKr?&rud4I0wVdlmX;*Mz<}W`!iyx1NLP*f|kQag0EU$G*I3"
    "&ac6#ls(SdQbP%~25@#M;~~d`va<xyns}Y8%as{dGjhmv28C+D{^`6(+tTE26HsNaM#YH7(ju%2o7mn-7kB(aFV<o-zUnUBheAh3"
    "qC{kdPDSHw0rRS-Oj}}K$RXCJN_K)TjW#<gOe*DaVAe8ZyR@7vt+zB$xFh<n*kXXK<46UbOkM7?_3z?5Ff=IX1F=GZ_cIhuFToI6"
    "zj$pB(A^py0tR-qVdqY4E~yCza)v&$F@rX<9erdvRR<YOOBY8B<GjLW^?c)o3w&zKLtPE)bF)a-u@vGNJ24~EwAP0xC(Z~*LI8N9"
    "rcEDwf3n|SjC%U0o`oiTq*YY=?jRBg8>Tk=Uo*(9zbFf8>@gs~D*IjNEuWBu)TK1$9I7@9lfOWeU%fp$JL`EhRT?6+G}aPo1FxSd"
    "V?K5%D<wj+4twRATYc^5es%2ZoV!8bMTT+fJB_$Nep(JyUUeBbpry@{(}%`m%wW=C`oOS;*5QUc9Ezy+^+mOC^P?&}P(TQKSN4~9"
    "rW!vOD$|`<;RLNtOq?>Gf=zwyT>Ev`Q;8+i^JHpDs&Yk&<@Kcgsu?dmO{qA3w=%?%46wU~A~WDZjVdk_x|O6F%S)Iz<NF1q2jVQp"
    "KZ$gf`%XU!S2Jh3!Q<5cc@IlPA;WVjLYxv}Jowc6<FSV9i`s+OK3ZHtetYB4a4Jqvm8(NzKhQmC7g>^4$&iVB68I(M&&8%MtOLN>"
    "fv3Gm$7K4RVWIG>@!06oa4z!-33Ox$kG0H;u(r+!9j4jGc(ic1)_|ZqIJzgoqLu_~T&K}v?4F<j2nKQm&`gE6l~jcfYVbxznf&bP"
    ")OEIt5?*10rvpPBq+HjYli7}s5FO9tWh-z=fQhDo50CIMZO!tzM%M!d3(-X9WK)NI>C=x%M3#!DNAqCyATG)J+6a#Na#0OjezDwT"
    "xj~v9!Hc~)<LWj_$9~s6`Z5xq_52K=LUfNLE?GTtlMpMEJx-R=l9Vgq^5V}ol-}~xWXMi**QwSH^jAuOK}}+4e`KIpMfv!IYa~9e"
    "B~7+Bm1VO-Si-~_>lPKxO_|s4utOK$^$JAiAOpU**t7b+ue6~Nf*q?<XTtcic0T3P$8=E^X6S%0rkn*6Co=(0{e#oci9QXV*^MGs"
    "7thAbH6?Kz!qqQq1f98srkq3Of&*vj)6sM-Z!$T5@&)bgX7XyYX!Of34nZq@n|CXVzB<xp6Qm^$dDx$)eWFn$_EL=!4`#H=v=^lC"
    "vO6Agr)g1m^q-CmkO`H=6eMdcN06-NA;S?>+Ct=P^)zHN<jv2h&f4s1)b3!<+GeQ&O|sx?C!+L?L#CVcTSAe7O)HmS5ij0E_&e^T"
    "G>3KH!Hg6&gRE|K2ntGxgkSyt@@l1nXxx%1=$fRC5lh;j1AmqfJ&R>mBS5JS5p&lKu|m6@R@Gb8rg|k3KQ32J%`>ZCkWDv4<|6A?"
    "tFs#g=hV4P(joSdU0(HYJpCvi@+VK-C7TaDU8Y6`FHbqty_MHlI+Z^}#}Kjp%$L&Dpxx@udRw(y-O!;wW5u*(UMvEF#ocmUgaqFi"
    "ID)w1vf(^WsiKP`)^8KQf-3d50#9a%Os9|VqeaHn!nn~I`m`|D36Ub9GSRPc?IU4P+gjs?r`AX%wCiZ?W^rvsdDtUDUiJX&6wBIb"
    "ve?j#l{tV%oAgOBRjIz)X&ke{Hl9sPS4!iE>0JqrmFvxWRwLdB`@WQq=hDmK%}Kk<Bj)CMNY6uhBCu3GgRR@xxy44NJ$ho@SA((W"
    "eN}!@f81Q}=wirC$m;e@Iv%ZJD)OU%0DftGps?sLVv)oBv-{u<W(lqW>Em>Jxu3{@MPE`so}CZLtea9>*`dGJk6gP3J1S_9&p1@="
    "(+cbJ-^=yn1d6W~O1(xmCkng%I%X4z6J9a)^>C-KCZuMFv&6Y8p?}D6Sp(U68V;udUY<K!6f_RLnlTY@{p?rM=Y*WfnZVkvbP;W>"
    "rauyF&_7UX(_Jq~24XYyvG|4#RQs3Ev~Jo<M_ST?^2p5G^>jW7z-5<SepU>qpGKF*j(vSY3^!EANmKp`)2Am!{y+27S(^6BP0Bv)"
    "3tMvs&idEZ_<_1O)i~-9)}5z;%l3B87gmGlAn;chtfjSI;H)@6cu3tWg*7@tRlzkbM=R}zdf3#x$R=ev4C2Rc#Q?gdhe5}V58_FW"
    "ql0lvt}K($DxwcfWN6LE(6YVu<!5JWxlFzvm5i;$d~|&45HsW6S(|!{WFWZIxwdQr8&Gvkb1&#Ks4a)!0^UgR@C7xlS{((~J+*+P"
    "un%_8rKyOVmE{*{K<>$fE5ui(Icrg7v<2_ddJaV!drgK^9KM5S;P3n#U{OrT`g+E&f+6n;{_G>Fe@Ooo(9v?oj_xK}zN^OW1ie!k"
    "q9*{|J#~Ai)C2aSI`fa=r}z?iLaN&_>v)MU7Y512`UWTWVr1cTYcb6W&1X6O(Dpf0^2Fv5y1*su<>@6jT^F*YowK)9T1-E@A3~-U"
    "v;-Q&x-i><_#bs04cRF4R?tD-;z7N_!cp`!v|N}o)zzHZm9c|jRW)ypSk<v{$d=z&FhTB2Kd3aM4=2*P9R3;GCCLSSp5k=yc<K<~"
    "`KAarp-fvb=o{sbzn;!0)R&+7m$b6348(N8d2AC2xR`H9^Ojx+Ixg0i#p+GM$UyZ``V^5G=ZEqQ3qqzfV|VQ;4|106K>`xFdWQ4T"
    "1<C!%xDy05XPwbbfcTGK^pNfZWmzZNl+*Dv(l<!6q257c*nmnvGO!_$b)Y7yGHs#w)H1>|>UNI;5?J;efikH+(gW(vtUHz2EfNmj"
    "#@+zfMRh1eKC4jh1bgH*j59>7Mc3p!??b5w*e7kcZ$8tQyig}wzh}G3$JFg5W<xq~x+vMN4p*2XcaA5Q?}g0v9_nrF_WE}!Z=D?{"
    "25Kh`n-lcl^g~x?J?YZgYzvcK<TczIO5%<gfDwV!X+jYZ1*==KDXm3Np6EB?tK2e6XpfL02JSL_8t%!9VO63GnUHzX6Zl%n1!`kk"
    "X4jm1j1@FZIg>Upl-`Adoh>2K&vdyD;j$rPKKgmQm)7ry)4Np0?8UJiBAf!6<xwwc*FGGXRzD7BEBbMUN`G^87f^_CjDS~c_!DaQ"
    "Q~6=HO}(3NOf6@b0;0lC3wgYhS4V)Rlff*(pXuYtx?=TyQQ^@-GCZfQ|A2)FL!x3Gc>D%KbT#8t3S+JmjJXSU*lW^KZ1cE0JF)#%"
    "E&g-}EV%e$UEZ4rIW^kg#h8{7e=s6NdHNuzJ4M1)VDwnUS(!DlxypjRkwWL$)<cUwG3p;xGkw?l?K_!tOpQBsvrh7M)n<Z9P<gaW"
    "<?`XYRrIQ9OXJbwgUP->o&52Lv=6YVl!iUw8!biRFql&sc67CQEU4pOAf%f9`z%s*{7T){0mHSKk#OV((+^aOd0<uVi{D_9FuKwJ"
    "BwV#u!%PCb2X=FO7tAsm8#UJ11-aI4fx#q1(&{e~>Ymd*lZ+s=Qmf8V8!M#pr_N7nAyYVepU8)EAH5|zqU&jnE;YH4DKbYY;=$rQ"
    "Q{BTG&n5ou@dJ^zc&A!^*XK3;3({v{?xnsL-*OQQ%z__80>)R!La;TQUnI$QrmF)ep}RsKA%*WJH{_mVq0vp=#syZ#L}*}=$Rune"
    "R$70{g@RuRM9sb<ommTyHtpsvPk#M5?K&bIP7+{e*5N+$9#{6HItbfYo>dmx$d`Fx0|nU?O(fYUe^dP#j;vb;3pi3cJ$m8i!KIX6"
    "{%F6v)ek)tV|kc$l3kGJB;(s~PHnr0jL=T{$yg}e+&vjBlC@t#^~<g0Gpkry9b34*cI^;rAMniy<95B$?O>9EI!q1_u(1BF&2}h$"
    "@CP^dghy&0ANw-xC_02+@a-+KZ|^tlJ?Y;&!kbrmeAV&6Hd|+7$E>V?fn~cY$~3%~9s(&p{jG4q4<{`W=8J$-B|@_Q?f@*UTBpX<"
    "pbyg&rb?)q7*_(5n!0@}g2ecT=kBge6dPHVPw53#IDxY{d@c~B*$wNx-Wv-u<r%r^uYZK|5v{cJY9(pBVQKUdDqo+8JhizhUb(eD"
    "z#FUT_Mvk_5NvTo4Fh_qd_vqmXyOdg4mrxo6SAslVxmS@rN@&FYlz2F<GG>8k0^ur>`Ztuo8FA-@cjS0|Jt9@bNUy*TI8pDvp+Q*"
    "5}Qr-;M>#(3EyqDx49@>Rz)ywo~LfO%Hfbh1M{5CkWRn7wJDMZ5TvV+JZ#@M@rcr}#hSM?XE4g3Xw?RYzKnq3bY5G6CaCUoPqk_T"
    "Kr^E-+5%0~MvsFZ0~Sg=n=@+x8&xp&JQ!yv>evvwbmc|7q-NL-wv7-Xmvb$=?cEO-Q6aJwa`q%H^7NW_?ZR&>P8YtYaIO;~u!fVm"
    "^#VeyXj_cNJq0r1ArG>MxhQc7Z5eGZ$8Z!VcS7Kdl;S#DnG2--bewSr9o!%o1?H|B>qgLGVI7P*>m8;a)*;{pOFbTcrh72|Ykj!Q"
    "32~<151zSc1D=9BrY-$o`r<97b67gK4n}jpL|l83#Z`yM5zh1aw14+9T2bk8i&!R<+2e^-I{PMu;P&-q(LWEN!Nyu!x&-lW<(yN="
    "T9j{|CeDCEmbWc!{i*VRoVq#a<i)-YI1C4A>T@4NQ({ZCCXS@Xvkz*koi64x?#X&xS<3W;6<Z059@bUMH-ow#qHo8d#Jk)wFZAXC"
    "bq!3u_WEdxbkmQyvagP%<t{W2sW%RL%!pFn{w$tj)W1FgDq!`fN@Ww5;X8GJ!ZXrkwdDnfTi44!WPL5An)UN?aB$EI8Riwx*r~hh"
    "B$yZoqk=1p={h|fbD{bu3!G2Qew~ts{Go;aCCc5qm5X&H<Qvm1HF2VfI==Dd-q)jBh@7bkNWXz9z@FPRHVy)hL>H6mqN!C1{}WQa"
    "mJezb=&e?JFRKM1!7U{ZMOqt)2|BjCSt)o`oBv;-Vcj3^R~e+baQ;5z;G$K3&8<+DS%UMAX-9dl`+Kfr%%au%cRW1s8VZCR6%G#l"
    "tdcgxy1Sgfug;zQPm~z<WH-0vk4kQ_yYffpp-oLG&J4vP2BoVt{@Jd`549pMWMv7@NML9kE__YtrlzNSYHidr_@u=hXlrK|7@~T-"
    "cm1z_-JAM(+%d#6@&49zuI?-IAKwh#Xs5ps&lA&^OCBNxBearJSUXn7&^NDx{WPMb98FZ$V%3MnT^uI}<$`3Io6ewB8=_=$LlC0s"
    "W0#p-PU$VIvpt7FhSQADHMMSfWK0i7ZHzpg^jW?)hOx_jJoWtadMEc+yXemU_QlzDPBq3>qS5x0K0?*_*V}3znZ(dJUaauNeO3(H"
    ")DH5uFFa>M+3)4qyQWMd&_pXu<eIhk-JW18pKpm9TRC>w-&zYmFv1nHzcWC8EgkxE>cl?dsI+yicLU74-tD)yuJ<^eNwWxssna8E"
    "FXM?^-n9&<&kEzw|JPA!3453dm)?Hn4;=$pZ8Gvz<t|EauZ##(WHm<D+Ar}TUOFS@>DNDMU0IH^6uNUZ`56JcNbRJmwb@;9%EK%("
    "4R&c0_<bi5bH*xS^3`|u2QssZ^zI!y0;7L(ozC@a(vq1<AL-huS3js`J+Qq7`MGu|M}(?WEjos97bN>Q8szHs$UAbx9XvA~M%hsP"
    "H!ZiL<4AOH_31q9?mu#S;OjDc=(4yt#+kZU6YBA3Hs5O%yGoS%D2vT)HmfeuN>X(XN+Ur-+6L`5G;1_21a!#cr9GaU>PAw%kF)9W"
    "QASp=^-%A=*R#@Tr|v-q^$5_MI<{k{1L3p$M571c4TLGZF%^Jj;1bCavnb%}kS|niq_pdL4+4Y}mz};Wngx}990;TD?#a!S`WlgK"
    "LL#Q*j8y1yGsI-<tle_9LC^kXe?h%`Q)N+H*=92c>8EFin3C_k8j2Vr$0cKKj!~AFl6D!6<W+lr-8p2XPApW7Vvz6UFK`G?lvNk9"
    "*tMkE>z_be7R*j{bFdXjI-3W8k>x%JTFRi=hC|9?CL_wWCft)D)1p!(T5GYr#!Ff4x;zN$;d5xyt1|bGSOlmp&sy^@a!a_`q$<{u"
    "ndocu-_m819lCbL%UfxEdvlOZ97P$jErPY4A3P-*(dg%oz3x8vGHHdf#ltR43#pcs%i88@t1kM^bbUUA`CTbXJ^~4$XO~;t3#Ec+"
    "qMFSjmLbBjtf@R%_uPlGc62=Q-~q*l8%{=kxWZq!I0{Ud8|2=o!e<<KE34B`zIb#vV}xqU-v7Wz?ap8UlZH{qhqRa`9CILJ>K|SD"
    "gY=Yqmn}ltp>>-;MBz10Ha$rn$41)&gAbC>AKyue+f<<=&%?H)c%^-Q&7tJ>*x6UmCa@oj?~8+p-_9Skk6bie-MFPeNjmzwb`D!#"
    "yk>Q_KY^n;&R?!12?sp=2M;#Z$77fzpG@PAP*?6_1|&2&6nM%&EPqTD;PVX{ixoY^1F%5gno_QP0FJ?e3c_@1Zn<7+Y)1N)v=NSr"
    "2X3zoxkV%cV^&|-&)lw5gtUijFd^r>s(s+0$=~E)(-i%%;NXp`m>W{5%C~h>r-dxzz?XPO^0CiWgQ<{RzISFcFByh}!IS-yG?%Q8"
    "r{c>emPOquCZ_Z4?7!ZEjZW}))z2F_4sjcGU$CCj)Z<eUtA+5m1KM{ZZ&?}MlAuLVC`NGQ4%7@1ez4>G2s7n9shQe{+kzad)wS<5"
    "sMAzVa|HR?Kt)!ypcJNW@a|rH&-h;NxHjEXe{ruH@KF)_c6FExrH1JCS^2lty)t#vqbFB!S%DiDkVy^GokqNiH6zeXx^KBa(sWB!"
    "J)+@Be4ck;8D!vtK0i5IYTeadcD>pHsjbt)vYF!3q|WpB#SMQgMVo^Yy)sKfJM#POXMlE_*3_Uw^G}DxZ~D1EsjF`4ef-&`eG{=f"
    "U99h7m`;~#a5f&c(@h^^XML5A!@N%v>u{<{H-V@JU1@9o>hjo9jBYS^a1H^H4T3MUIJS?8f^uPdgMq%aq;&fsL|=+Omb7Lbs_=J<"
    "?aoXsb!b%?(HdJZVEj6VY0uDME#={*%l1Fl6Eo;<pTrbv3bRp96G&6qmFkNwNZK90i)x-;>ASw}&vYLuL~p(-*QTqZ#NT%MXfO8H"
    "^5>j?ZzBiL`@Ma!$=MsPl#eJ$x9(SXIL-fRZl)}mPIL&HbePTBhv)W-bXd|}*%^Gg99OTk{lM;&#Ow55$N4$lOwE_)S{CkrggvsG"
    "_|xruy8@KOOht$(bFODH?+;>b5%9+5&wIZ$T=vzEPP<Xs02}boR1S#3F4LH+)?&P}y+FR4hL)@OVeItDs{4o9@a@j?pF!H~`SdTR"
    "wBLmW!CI<Kubqm$FqI$&+n3p;8Ke9nLfckX$Bi8D`hKqNmlf{|sw9QTJX96e$=~uDi{axBN2XX9_^oZ~eg5!b@V;>TriJN{*08up"
    "PZX~tCoz#&>$jRxrEEiyZ!X1}`Q-eRKacaj7q49iXXL%Zez&<o1R3+#P*>ofZN@kT8^T5eQj&S5=8ND;^SU;lsLFD`TpKS)By#h&"
    "R+a$5ar1y>LOqK?Hd@qvvB92ro1gj=r&Pm#=z%D5nV|gfXd;m=jf;F4b@bK23fSl~%<cO3icG9;x5amU^OMiN#>>V!wX2Rz9k7$Y"
    "DM+2|{mN~$C^vnnx};PcRKDq%%na*GBt1OGe*E~bY${b^e>hn;^(7X>ckh|8A2TdYKS0YYtu<BH#G9o(Opa~Z#WvTgN)xpk=X8JC"
    "`z`V{tDGb9;w@M<L}@4RRkA&h+_25aCNvs%a+`1JVcDogpLZ1<PkkzY`H!kJv2`u+`LhXI50Bew5)nQ`M636*nI1i`V*9E-^8Ub4"
    "j~Tb{atxOZn(HQ}uhCqJ`Na5+Xwbk-f8Qb3swd`;;PH7qR`cC>9&vZ#I8Bwo>a!}FZW`{<p9nVv08RVRdJ`yfOASClS*0m~2boT#"
    "5u_iCE{4(StHp@TvWX||>nx<&28%IUiCtihS_v+GY3<<K+RXIfD(W*`Vmq@S0`gNBB(MbTJJ@O&-nBkEwS=c&(=O3T!E4smHS(7&"
    "B<IOFcZb4g<R)!_#fu3WXlDf@i0_BI7Hw^4KnCn;#l*OYkiPgCz9M0CT$^gxr2?J^&m|wfvBBs^)(k)GRntDH?0Unv2p;>J5xNd~"
    "jbe7v%F-7(WaY{bp33z-fj!uc3K^IsYo8gJqwjb$MNrXMrCoF+P3&U3OFE~gMkew`NdyYF>VVB{dm7M9KaHgv*Ch_ns<{zPMs{*5"
    "8My`k#RkiSzeICosJ^^(noK?8pP1Qb64v&3Fm#Ia3o-x2j>xGX<j%^epvk(0v>twjOrbC28?_H{TUdI_AmB46bewA=!DoAVL&_Fz"
    "vWL-_|90_oloA4;A35gye}ui;j^oUl9Y~c(N|{ylcLRPxiVR6Ckqi|NnMvIZFz;daU<U5rgMHB$U;sCKSN3~3)>>bXR8|?j*n8Jj"
    "W=a$p@x^yohr+&ixVK+4F7L$m0Yt6_bp1hiH2LClvitR4cgfu->w7vLs5zEuT{e<`^3gfC@qA<iFN}*ZY;>AV(uVHgyR2AUYJ|nd"
    "YNw@5w9SA`8JZp0)Jxrjx_&1|;mDh}sSD95W~-jgp}docV$CLQawy>V%4AF=7`I(B6!TA_nEz~xNMlW`rE!#a)-6JhE>B7vR%?d^"
    "y&#Olh)K+=hZLjQutvt??hE+~Lg@tihN}G`W&Chv+lFRPjULa>sV;n?LBvid(Y-{rO*q+66v|jVkhM6_F|#)Z3-nr0exTEWQy98^"
    "1Ug8rjJaqY!2u}V-out}%tAJtR4n?s=zwTrrxUtlnE=6%$Pr<$X&||O1(1w2$HB-FEmhu6S1OwnZTJTyc;J|6a%DB|vr284e}}RV"
    "Q?`q6&fxoc8OuutWJHjesJ?ZDKx1dT{GE)kP&pDL@``r;cS3GZ*h`g&Ws$AnW-+=QrICVNcwPjdIa9CE3g9Bi{Njr)ai0*f!YYu_"
    "6OsEeiIC1S7?r}BqUDqg@o|HTIxOnRs+KMyspVyf-HP6Vjes~SDNLU{`d0R4vG8U#;cyKjlrV`RUs#GY$684$!+Cj>G)BHiOnPQD"
    "VLeZP1!2Oc79#R;%E2Tg5UM$XbuEoNG!?RUP9Bk#a97adF(zkd`sO{5p0D&)06xl?>B+*41ECY0VPfG-Kik9$lv}1~iO1=+8lVaB"
    "pp${h-VD>~rM<-Y7B(JEOX#fbukR4dn4-f5rF5Lx%#yZw9jESgeHV&`z1)!F)R@9k)7>UH#O2b&K+ZBnw81#_g?zqD#Z|_@kjy{m"
    "pRVXjdD({5Yo>gnD+B0P(;_er&nQlGRv=ye@BlZQ!<|g8T|M2@2Z1zQL0PGASBZQ;1LH!{?j79D5HRGuGS)qc7k#a8VwMlQNBCDH"
    "{vQwqny7k5vBi#Oydl5&ebb4MaD^7;R1cCE_COk76X^S4?NgC6ZBGT`C*b9nx1uElWIy~7PSJ~yoQ?4PSxsm0#&F1`nKCBHx;xn-"
    "y_{|ClNlF+>8<+&e4kJBU2_Zuk0E76m*^{MzycX_K^Oqn7M&z<yq$YA)x!gM6N|sS4>UZ3yn1hfWf-7k7l~pNvLr^Hb&Iargi9Sd"
    "uj7S=Xc!B;k?+AKkd&2(yp%)I!<l6$ZZ_4C8Vd%*01kv&6l7~M{(_`0?PGI_V^Y!!$w@D73V>1hm|c|2d?~PRIWINbW!)Egw7u!f"
    "9;640ck<{FaApY`?o90#glvp=Fg(kc?&U<XH>^n6fWvRm<)q*-;>=nxrKQKie8UHlp?HEOXksmCvt!zfdw_a$9gQo`r4~L<%n<a^"
    "`FhBg?L>KuzUEXe?QC+@icC(UghIG5`Mm6bEh3X=)@9)9nGW11YsqWlAR-|ddGux*-x=MIdyl>vH>{d@imGKNg?!MQP>+R@0{s@w"
    "S~>p3Z0m<*JV`iD3b|x{NNDXq^{MRFzaX}E2Hp#43!y4S4XR9PW=83USuetsHet&hG7wDPxfHI1aL!PvuZ3yrDD75Arw#JgUad2V"
    "HTy#Der&7&gA_jYg_k@5Q;Actg3d9!>7+GbPlwNZD~70<+`<o(24496?D=+@MLTE6JIOoKr^qBaO9hx2S8aNExRIAxAWwNp+sqUm"
    "3B>=!w?7Q5!;v8%{h^+<_S}GRI(9q$FYPqRHkJ0!g<A!WYN+Y%$ZRH`dK7_hf(y}+uQz_s)iyQTX=cWWh8f2A(j!(^vf@a9WPC%~"
    "-gc|7$h=s^V5HH2zMr=k&o#~hde4B#4G9ef8A-#u7^(w5iWBYSNu~z8^$PR{_)kB8(eJ6jfJu28CEO7ZrtXJtsrg_~Rhbtz1grPE"
    "b!K#-E<R1N^(=^QAc70)3e5+gab!0NUM3kiq$}b4z0;7Ers3fPr=&YO=JKb6+fRCj-#`(K9t*^Iv?C_wnYcF?A4`5DV;dHUA!1pj"
    "!C;S-gQe}F1PM+}5~s+IXP+ti^|!?l0Z%(7kS2cs6Nv(PV?Stn+!Aj^tvLFx(iWgM8x)oxi!V1Q(MO#aSF*t0kfOgAB;KV2&zU=Q"
    "F-fur{EVBG)FbJARA$70JRE@(WtfoZ(ab4H%kYU+NUPYWsY6Kf6IzHKK0-u3d*K*5g^-5Y!f99a&I3VLgf~o%(reN=O?oAvw6&!>"
    "7|H??c)|^`aVn<4Ow>>XARw1bO^4B(E%toUW{aE8?nbNpPmF}@-Ld%$SQmxva~NJ{s+O(-zW8A=Fe475rmrAQJ!H<g`eEVVc#&W^"
    "H6yV(Co(*|B`>)U2tFPn)Yb^Q&dE;ElryP4FQ1$qoDnm!DUv96O2Zgwgn;ruewU2WLhSwW6OLE}rSWcKtWU#uKBW_!om#_an@n{E"
    "Y?pRJIKyfYQ2@ckfP_f4Hk<?5bt1BJZ59mHG{$4eJXJ}Ez^?>eti&R?0FN6{a0;f@p7m6e$UmgevT&Nx^I35!BkHbl*BSgN&Iru5"
    ")%w#MlI0WIXJJ<$+s&q84xcCc6R5Ui-MN`u2guw2y0u!B*iaXVI)%rGvH50L@Des><lCZUcl2S?wWz?5?a%EU>k%Z1k_tb=GZdSn"
    "-7<D-<I6lUE&t0y<Q<S>)F(g(N*p&i;DnNy!n7a$9d-p@sdXL-v<(aRmCKnH9WwbKbQ$LZ1Z?st6m&08meO=s##~sB&<%sH1u3dI"
    "<dQPy?~P4`a7!tG4k$1~QVVTVJJRn?jjgML>k)E-8viYq>_Oht%cu^T?&1Cr@dfr*zwzq$XIxT<waRrc4A41I)QwuLqZ1+<H)Qt;"
    "nq&x;4-NylJh1?jXZyxfVn!OY!(;?dG2P|SN#y1#3G*3N8(1i4)gw;dNvQeCi2~)7X3%Lv_5Kemlwbc=Q0WIoIjOI4SOaWb%1A(P"
    "?k2Vd*d)O-A)@zXupQ6F1vfShwc7l^JpuY%@<bPy%pMBKm&o@j=<ASzAx{1P=J{%ki;y4BEpJUGga`+Wa&8Y1hn+;+5RA;PE))U@"
    "7!^lTGbJ&{<FiG-BDj6fm*}OvNK|7+b>o7i7J&LiJ*sU=qr6n$UJy#5V{#az5oER#SM$FJ8Ktd0z~+%l>T4i2hNol&AIC2|??Pa^"
    "hOdLcAsSM?;}c@{qR=r3Kn+1QoiYm;hrQtxyYWP>WJrG9RtrX#JCLG~DVL-CUU+6jrO{*-Y9zGbGNmDEbK#HBzEz$pZw@&o;E+4J"
    "C}s#}!hWL6qZoD8ji6pv&VRlaf*mYPGIazwm0;x?$wNv-`Ff96vxgE-uB=z7U4_E>d$^o$GvbeaIraCeYAF`MQ!loJQYfAsAzi~*"
    "hdGmLoY)xQK(7c^rnwl3vYv%flGYd6(!O}ZJMKHU?hbsE^l30Hf5`Z}Ae{mBHZRqa9M%zK6VC!e{u=_KLMcW4R7W^OHe-{U3&Ne$"
    "N>ZMBK2_Khfr%=s;E@&)ywSR4OguBR!T9VGoYt&R!%vwj+ctw)7u?c~v}(y@$+uY8%S|XGFOxGdUNhKg_z=$YOA1LQapAK{%ljQv"
    "1d;6#hu<-Gy^8_`W9SRhI3|oJb-K@8{_+}EDcPV|cdPsIigJg3y%xc(AR3C08l$NY(y54~{l>$!Bh*z8U=`vE{f!H+1X2c_zObEM"
    "LWCvniQ~!SYgpr$GloL=71|X?wHI@kF^5omGK5`{gPaxqgj$U_cfQR)7!cx#mH0aE_|5~JGIPecO-nY3JXNdJS<q@*CmL%bQ*lhD"
    "l4Sxc3MlGtRx<C*Y&)n-xXK2yLvqAO=qrZ`;R)QN5y<fkgE2amq@%O0t5sXjOM*-QpeaNr>)gjki}lQ`ml?(13V9zm8WK+0k{$oY"
    "W3SUQdy=^;x=W<ELxZM%1DHP?o_h%I4&tP_u3$$Vqxwsf!T^ou;#uA{ruk`49CRSdAv5xKDS^u$?8SEUnlG5%!%P){g5rGHBr4u?"
    "M@Iq}YE2SuMzWDl-Yr^lz`h}5wot~t7swL#KlMS#a?uIN7$N+KPB68E0P%Lpx{C|WDb5ta6T{8Ld91$I&&gL6w#&#4-h`eKV%CW`"
    "VrT(FF{-Ny*VwTBIIMME2B0l-yL-`(ei|9%PP3XWFAOS&lT4ri1i?maJUTwDQKMIOF107|b;54|&v5Kf7aba5?h-chO@VZgyj(O^"
    "Z@jq@LW|laS*TT#^nOJOgx85OO~<S3gHVUQS4@ui`mEW&nAqcTXeD;~p3(0da*2?JzbSD;Tpm`H+T$bsoA6XvJzo_g91V0FHDi*c"
    "*~ZK4Ot$6l#M$~vPGRJO<(u*EWXS+1Upa&&KokzA{4F}yOvJn8>fDgKYx5(SycXR?{Sk>El?kmi5K31J&F=7fl<LUF_okEEeF)T4"
    "3+C-dT8e-i!cV<plbyAhkLzC+;Sh-nNoGrD*DTJbkSongmb41RO5xSn!C*!;6e-E*?1#xAO86-EiwG;>T1ft)W5b<*(Cj6sGE>O_"
    "w+MJmNpq$rV37s1R6n-_-HSC22>L|$3V00PdOoYAwM^sPg(^X&63P#8)uTM=i!(QZ<g0j1cX;V7-Q~aLII%&mRXNDA3X!R?xTnd+"
    "XvoOKQp`f|M*;j*@^^Z(0Y(H!kij-U=A|U4kD3wT!QC|XQ_+D)Gs+JRZ6}$!Vexxu-6-gXGmk0&uYy5<T!Lf*yeCu8IzZ|*>|~Ad"
    "2%>iIx5+s#?OZ&ZjZfl7D<Q<}Zi#lJykCe(51f_wRxo#D%x#_!*2zkO#>yA9O@jOw<wRJ>6FX!`WI|5Y&xtMC6oSa?C&fMz+Q8A("
    "E}M(k&UV_Q@S1Aks_d2{j=RfpQ7t*MO3$^;^MTngwSqcWEr6#1|Bw$-nBI$C{Kbb3qDccbvhd;Dk)+jTjYdOP<ZW2X)SAvOFc4d`"
    "Spn^qqG-dFK?(M{Ff&b7=H`07hrbEP6nDDAnp`=yml7W+Q))DNNhpg6u^873(G<GVsprvviZgeRu|dtOBZG2SUC=WZPj>Nq8tD>Y"
    "g|J1Vm~ctJ+Xk~9lXv>X-<E*Rugp<M3B3^nKvH<pdBQ1m<7C&{rSXQoi~1mCc+#e$?br?xA?&bGa90hZHEs^K=+ygL9I0>-MBYPo"
    "^><~$#XHvz^>3yUaxk#Hu9xY$7$y|98fks4KE4_|oZ^yZ&o<eCf!38b7E-Kkt3r0kz;B!KqFXF<`CvwlI7}k2=DpkB9PLKgku0c`"
    "%^HJ2@rCkeK)ok|Wo)LiqmdrZ=R^q(8?$<JV+6({_kgI7bd&bIZ^-;7cAX_%vu4-(kt3u8lq$9YzC55Mhi=b)de9(+ZYZIo-+lQX"
    "|FJM#{ZC#6U+B#8Y{o>g%Mdw8s~uB9Xwh{e4^>7_3&{Eo6gL=F&HeQgiZ*KHTsh-*i_ZY=8?@yp3u@e8lT0)UQ-b8tM@EcrE<=>5"
    "+EZ5v)=(8M<-Ay2MON29(O6nD?axmRSKDv-<(@3IAGG^U=xj9<(Rs>IUjjX=Dl9V)faDE4L)g!d-WewFM>y!1SV49z-Z;B)P&a40"
    "g{k)9BCTFtS1aE^o}R#^kv1|AuXBn=fO}_H#BNo0J^S~Dg}+t#W;G);ePgjT?x{USd01kniMX6x=y`mNS?+9I6)ToOUf*J1$jBxq"
    "p*ph+kR6ML>~w2GrgEzowr~o9{vjl5Frbn3tHe%@u@Y9}XF@|>VN1%2lyp}MRTd6~Kp|yOL2=s+^4ei+HOe!_m$zg!lF0?hk#h!)"
    "iF<Js@j=DArUivfIR~@UmK_`CTRn9Y24O!3sXT`yEEIu9X(PQ#_9VO$yn?BNaf#|?$)Zm+@kBq&4Be_GxBd7Ch4YetWSX>7nk1eO"
    "G--Re4L45}rK+~b(+imdCTlaDoE7TjYOG!+X6Ub^b-oUXwW%7&EM@@Nu*s8{E<d!4Pu2kE$P2(xKCw$!j)vn;qgJYHJ!IYE*t4O<"
    "xr@<|cpd2>6v>Nxn|qrm*P~J^P9yaiyZv2hwu7esjl3REN`7AgxV*P%ft?scpo?dsy^u?qNDvgE+z@~6iJdj}D<n|sUC0-PG8Dm&"
    "34It3!{%cY@>jA-?4b0tOkDJkFr0jMk`Z(zDdsKl+NSU^NSA%DrLe#3qSuFzJ)S_dna`*yjG&8IuQEfZILDEQV?z#N?t~=+Tm&{^"
    "jp)SP;`(MVwWf3wQ>PRWXa50pS;)19%agG+`laNDcPGdtq;meznHO?D^6I7P6Qv|BZt1$9PC)yMop!W2`-=w2fB?*XJzY_GH}$05"
    "B-qB%I7L=O>Sz*Hny1P|teS3x$z2Q-%ar5VrPl+1I}Zoto{yDNA5$Drq|4r8Qdd%y>!NJDtiw_+;;i)UyUx+|x)7z?QmR^d6j5X="
    "8u#{b=F0a1o&hM}x3HH$41I7jFg<ET{I~fcdJQxMPT8htoEh>!T8K%#2Rhswd7Jt%wFRUKJ|Iy+cdM|UE|W>F3ATV);;^#XK8;@J"
    "n+Z=cR)eaI(Re{S<mBLyN;WG9Bq2c8*4tNM7#SP6sIJJ{#T#`$P*=lMuB#<(2D|_ujQIs&=+J{$s`Cgzi$KPlpv9hAeKfAcGeOe_"
    "E~o&>P<=sA?iBo@aN}j-4Lb=8j2Cg0jWvk*fk=VDRCP(aqi_oY0!z;8L<1#!WX(0US3jr>FV@r#dO;Iwf>ehylwCK3%QMa%=gEku"
    "g2tzk;{<^QCD&`5MByvkI&{ZnF|FDM^Hrv-`G8hmv;@~gq4M%)7W{<WkY+&zaouVZ9%r|tobw2{sFw(UrwoNc<eqNGH<WT_bMuCB"
    "Bl$)ICHj3OZJh7&iOYIFqi!TXFXuQlefV0y#nVvY!emMSYXCaKU1u!ak^^^;N;QU<X@R1iSm^;Ebql7U280hPW=s|IJT)`y+1?z)"
    "aBbLP!hLP&91B$9ufGKlRLy9I0>n$AV{ndWNKa^<HyMSCI83I=^XR|^%CC)zADqk|=)N_~Z$1D|01uhoE9~o%8VG(EHSiscI6#kh"
    "Azq$+Ta>nXvOdJglT2AER<M@nXM+I}@RJX!UmELqq8SU}a!J|(b$DzfK!E`*ZKr<yjg`*?xG~I!WKEPX3HKy3?`EAdAN<)8HZ&Mu"
    "Wp`JVD|DZHiq3`U$FQRz=R`VMM2(MSEZ?gT0%{$g8g#=e%IzQ^fK?+$a72cX){`QP+e;(@6IWq<XKCgn1bcU+Aa}HaDA6Jx)Ix)>"
    ";iZ{N37n&I42c}HThU_S3L7=PXZINHykWg`JkD5xJ2T4Y3Z54asaN7?db7o5LUv0;L=Zzq1BO$Pxoz%A7}$ngNrexjce15A+VN=Y"
    "WRL?6lZ_a$oMfyn9~|b;Nsix%)>Rq$v0!=Oi-#j2WoJC>T4zwGKd8zaWiAztNootf)~0Vnc|ihPWo0ufGE>{XBygef8YQsJ?^{ni"
    "g)^18^x}zAz`17vSrZFjd1^4ZhYq~iaD}MMGq|hGCiF!%&#8p9*-A%m0>gkAuRkDan!;lYaGp4$IO-d;V4Z#sH(~uEn?AEgK%l=3"
    "=Dr*<VI?&a1j$4<^h%_NB;qYgKCAHL;KjA13gE~<Z;ulnjDN$&edSEZMdh<NKmlOy;yS~IwQB74CQgn3)s=Mp$iz>j=yriHMIR2}"
    "N8$iDyIXcm02Ew!?rcTo=w#Bv9H#}bc{pwkcS3TA>H|}6hVm2-gahR|A(@{wh52PLE|P=e*w3-vFG3Wd-GtDEt#dCXfE&KKov;*!"
    "eqf{uui<iV)Ya;2QgX$`?rdVyEQ&fFB0onegD+5LgqqYVuis$Mm`pg!Aw%et2TV%<obbLdjA_K~#{xGiv)*7AO);Qln9JHGqk0k|"
    "`qh-&Ud@lJUsVApELAjvP4xjif+!z*ESPn~OE?I;^i~WKR!raP?xwetjQ0=ndHJlB@yv;pkc$iHMd7v6h<vwJ*GfHS&BDwVg=e$s"
    "YYO3Tn@|qWfW0C5<0Hd)L5HSuPZ^8`#6QB=D6u=kyzPaqXpE?rf_U!KZ4lqP-z5-PfIxhxqs>PG<qP|R7Ys5tp-iobMO(u*=^Mv9"
    "<{3DyhGD>dbQ;*7rqXKyjuAAO>Nky^0e~iR3@8UI;&u*qJ>qUMwx?@j=@3(aks{S~--a93Ivz?mEO9It%SUv_!MF4ZV0wqMud8Z4"
    "&IC}7?+iqL@cw)8Ju%}G&RDt^9>*t?4t_}^Vl3ABBCKdgw4W4RS?9mZrgvNqcBLWv?(WQ&vhYapXz)MmA4e#7Nj!o;9SFM0+jiz?"
    "7$;M?@G<(sf<T$s?1qM&1W7HIW9zt*>_^$xBJOj5KPeP$PLJeClMMG=s04u|a^KX3`FV4_%&(u$ALw9QY|K{!>C7bUgfXYhwFyaR"
    "Bi0kVe9jg^+%=JC-b9+fVJfb<qqXwW8(Svm=1Qsq^M&MKdEw!rc1e>Q&$Z+_k8uL{O1)BXicNRXG<;WN*zz0FV+>DlW)N>BBY<&o"
    "ex<<L$~69`;j;y1P9aLir8AhrC8b#JkVbgpp_1S5ua5Zd@J`weuM|m(&ff-p<7i?ksy`^|<~rS1(O}z~xW(tFegu7_$ex#KMImy8"
    "I)yZj<+JLD<x{c5<2vOo>rY{AMFHSfoVu~F%c$m`qFuo@T%t^Zn0I7w*m~(;=Z5vHs1(Ji13<8}%c!1pW9kP$*-y4wDeMS%NYQ=#"
    "RSyO$W*zbvvfv_fKFfAFLi+XZ5kG*b2^c{o!A?DAGNd<*!UpABv`)&=qx4p<bg6-%1hMsWaotf???y-LH)c_uF7*RCd1>9Q2xUlw"
    "TH@o2h<t85zB`a#sr!tT7dVF#`^KIHxN41oWNhQ7=%ovjI?I{@1A)4G!pgHfC?!=Sxa8mT?CQSL2?=Jn{5z%jfFn7U6owA2n~^$k"
    ")8(o+CE_dhXAHUBR>O>lDDPKw?Ll(LAu|ZuQ&n}21SjIP2Wxz&|4MEmO9Ui8vVIlhiPWVriR>gV?)e6FPX|mWoV~I0xsOub;oV8k"
    "kf=IKu|7QY!&TE$X}ExOp)nx9YvI5#OaL$};a8R&j#akEXkb2wM~6_X1n5NSMCrh1&9APFzUO2cg@n36_JHD$;&#n^zZ&o}9KaOL"
    "q+}*cHUSHC;tx^om$Ph)5iR&MOw5Tf2u1i?<HP9}1M;A`TL=k7XW?1HI1b_tkQP{{am1eI*V+s8bt_{3of<^ereZfN`~fr}a2E!H"
    ")}MGbl^80JT!JLzj39oYIu^SN1JO!#(`*hXn_{bzfIrx?eG?lY)(dAc9KqR=t$b)yO5r~c8hu#$_r{soJgf@f!P*UIj@7J}K}DuF"
    "C#H*{LszxCYmiPiPV<pQvSl_ku8(s;ip2Q|qOGLU<0l*tKH%$JBxXGbW!dHtO~_79bF1(}>aFs=@SmXyy0EJo61y{QNy-~7cd|Xl"
    "fBQ$sx7i(qt0WcjV3iU6p+g+HexCin{y|au{nova;AD~ap*R3Tx`gg3yTu0a%QC?FJiUrq1|#QHb2NQBHO?dwDn&{r+T)cOExGVY"
    "MoN|*q)$`HXJ1zakZKB)6cnNiCw)XI<{zSn^)w{}a2VO~jRVS3Xna#wm$-B9N$|_2v)t}GLSL|00DQc7Fp|C#B@aB6Am=FLq=$>i"
    "jlUAq*~v(zBr2ZGJ!`v@Z0r<D#n57SJh+L-Un*b!HBj2Vw&FKLvQf6v)!Y>*LqaNWTx9CM`WFB5()l4I5g|^pp24q#gp`Ax@8M?r"
    "6BV_M$Cw=N;OxH8JLO2P%zOCTxB5~yOlIJABhkF#YD8qHeZz%7tas@Rt8~df%oZF?LEo@TIxf)6gc1%C!lB?i7UL<}u?}KW4}~BC"
    "l*^{vF1SZ`ji<}GY-)z>kkda1MD6J`2Nxm4#ihYj_B2UB(2a_|i*{*#zoOUWG&jo-0Xu5UBcD00Tu<ZzY!xA%%y*}Zm1rL32^VhE"
    "mX|X(s8fqhU8nn1n&dZh%O{f8MmpR1^4j|ri`VmntYOt2UJx>FPdBgqdlGj|v<@94H%X2;8e=@eZKzPWCWQ3ZGUXh=83>qCLQ)7p"
    "ZQn!GIQa%7Xjn#i{Gr@y%-8^~257L;_dV<r$Pcmk3gIs=8M}d)9SThoyR-XRLU5-sAYVZl*YFN^Rp>B{g3t@fE%=NbA;^8~)XDM_"
    "lQ{rPg<uon`ygf}o0_V!8dF|M@)p?=q?!s#Rxz)<b8|=(;mEf*S}zOED!vm<tqjFI_P-3<x>d{;h3jJLkhPd1c0wlm`!!qu%QB<y"
    "e+~b?+`*h2wH%W7@FQe7uLE#>uMa0>gO@qUNwr3)H_5mfJ(5vFWXf{13R|)>#oV3d&Z^w*cZCsz>8sKn3ay@`wCkY>jXp4t@hy5w"
    "wC{nT^hL7fkce#sI_T(5izt4w@`&(aQl!v-3-22CD=S}E3;_K{lBj4tR?A(AF$PC3n8=AsgZi8}lEZ$#K!&(gqn}zWVGVqc!)GYE"
    "qha|e<&ql)QickbNS0%F{D^#|79C~Tjm<0!w_x%i|HZwc00@0LFt{x!zJe!dd$pPy5Ld8}zSU5C8$CGOPP-GG?gQ(~Pz{8_3<u(0"
    "lv&a5^5;!`FF0hQ_S!*AbvRC#!O-{74k2leAJN*H8(zmqHMg)SzsV3w5;oo#7Cy;}(obqCg;TGfgkM<u5S?mIyA7n8>U{V@VVmWG"
    "73t0&K%xurj&@`@+8j$Z_)6X3L+@LW79mZ8j@RK1A+Oh7LhEY*X<B(<e?a@oOZTM)xEHIzPMb^yDbQ5M77L4TFeQl){2JFw>$&8Z"
    "1C}W>9%TYyt*<={AYKuFWNH)c4@AOP4IkeoIV>aJjzp^Lho4AY3YE=YR3|{@Ux=XZqn5#h@N17EpLytOv~nZ?YgQ}pLOAMJ-y5~b"
    "l6WYn7g(dbzWNgqU}&mA%d#=te7QT6?rt~aFw~TRMU`O+V&B=48Cj%L5bt;w8vY*T#3&SoBsYgyyra}S1jdjs%pF-fL-IX@j=!jJ"
    "!H*1Uu_dF2$8q)s9V^^Bd1;+aQ78G**6hHl<b}FQSSc8>ti8^tnl)3F{U(Wff=ROFsC%IT5BzU69!EK&+-x5X%0iQTS`dVzONU%Y"
    "U}_<o;L7PnL-3e~DO?pW+(B~ZizVR|jV6R*P9Iaon~;A|a)hw&4-nH+AN|v`R=zD=SQetPCQ9*yR6XqsD~%`iB5NO(d?@=lup4R1"
    "a^prX;|9Se0*xBp2C*BTe(4}AelT+ZAnBPjZQ{LI6THl_p62tZ7wrrPPM8cs2(M#(QEu>|5fV?KO|hmOieiS&<8%rQdyCfclu);4"
    "c!jSrS7vt;6T`I*Vl&(&AzuQoaFz{m)MCkqsXJ382ZsXXxFaJQySDXgW^k=B7M(-=!`{7dg_y@t<7b4Y=w40Gn#hs;<Dp}O<bU?%"
    "Q794z70rCGnP3GAq7fb<xT9%DOD}NQ7<FkkJg`eJknkyFR^4@kZ+2#w!Z%1b<ik*0R9-oP99r-nOi`^+>x9(jl=|zQ{C~ih0m1>0"
    "31HLgBi8z^iXsC7^Sg#!k>q7m264Eso)kFa&<{(`1k5DKi(MwXZz|x%xR|@i)d}J>nyxKd(Ku*mw%<KN`65kBjUg=XJ7t_CbQ4ZG"
    "h%$s!GKz?jm7EyVcA$(&$7UcwnaxNx7Pweka|5xM5&T2Tr>@{=2yK`@ow!W?*6~?3sfg|+KP8Q6q*_?)l=)R-jtC$55tbN+@2e(u"
    "Y|KnoG(dnaW`jE!#F&^VsO%G^NM5FSM8!e>%^*!Tsth5i1K8e4dBHGU5!v32HiyQ<1RzGS(kPZ=k3vW^b4oL$4IbH40}5n0W5{S~"
    "){Nmn)xf#o)gJn{{J%%MG>(cKl+_}R`Z0Gh4p{Da&+uQ557~9e(yY^nJOd1ARE3DI5{fA_d(hiM=P)F&zy1@2hSrmpFs+_NePb9c"
    "rf9(D=Y)rCh6Vt_0I=0ZREFxW##KT%Lwydt5de;#GLAhuZ?0PGXrn1PTIR7s1(8{5AP|r=#;tZY>vA?L0a~ZJT~y`5(zK4i55cz("
    "CMF7uIgSH&Mr(~I<dM$v{5Os%nN^|xAyC(uB`LL<N9k+J8B;keY_<!+t^nEsay;tKQ_=?O6ly}8)&hrDQ_SFU5zCbVZ+9+kbX3F+"
    "jIGoCg$93h8;A3_6~rr$ikjZ*PNFw^GLdTe=|m{lMpUpSa=}IPC=DjL?$i;BNObn|wZzfA?2*SIg1)11FepzGm;u8NDzSNvaA^si"
    "nlBr97!^>1v7;J+Iy78KPt=jbpr<zi^i**{j}=6usRJm47_k~*vo+LZqS6i5)4o*=W6;)4nt3LR5ye?VEodCn0fh=XvlD*v;ZPM("
    "p_40OG1uZ;kR~DDV{&Gp#lvCNEWkWkD~bFC_T>tgOjxy^9M$M{8_UG#Ne7Bs_{1BFFC@HZ7@|`t8*<EHooX?x6ezde8wq(#D2xSs"
    "hq~@aCU_wyO~2rY8g!2;!X^eaih&iBpd3&0Pt;>C-x7Q+84REeNn}{HTg(=O|HB<}k*Y%zIX2Acw}%h$(tk0Pyzt>?D1#Rw`6&AS"
    "D0%}ThsvGLo>(qI{wU{#aP1;2c?lsrKE&B_^P-r+(@W)9XRhQTrK%|rm7&}U8Jn#ak0%i_=0S_w5RPSueldsZh(e7sl$(}80uRPi"
    "9)AqU&${qzU>uE!K+hKvuc1zM6YiH-$PiQSahPbs5;Pubsnt-WDddlugOCKM2Mvyv6sQy*u%IPjNEmRfof0B<boD|vtB#gk?h_$4"
    "qPe-?jc_ty9y9L@7)6nyj739wt~s%1Yb0!K0h~3I!W5-YV@!QA@yYOHoZQG3BD3W0Xc9*ZEV(0tW=wRK*Xc#ST58D%Tfk>6pj1cz"
    "LOt;XtW#kt$JJ&PX92*ZDpR1?+Oi*mxrnB89a~oo-8kwf`vB(b_@qa|R2|WlhBnfnm4G809*B1bW2TY87>I{>XR?0MiS8?LN(}Ye"
    ")LZj>|0qJ$LFz;z)|=oZ`?44dd?RvVb0n>-R5X5}o+IE&IMyyuoFpc5-<rKy9T^4TQT0CBqlhqtypXH{Z46u4#^0$q92(bIdo5~l"
    "v0Cs^f`b3(>FO5BAREZth;Q1TCZpbzMcsFde5b~B;@wjSaiCft^VZ|dgpMyZy_cE=2bs~?M3~c54&B7Ia5)T7w{eaTb2tNW*)(v8"
    "Nzvq7OoW_m<+?MS%v4!IA4N6E4zismu$1&eZA{;rwh|)5=JcyTYRpXH7O{s~#W^ypm+-}H07#V^)=UO0r4qE!J0{gldlR3;D1`NF"
    "FSpR}Ff`;rZX-ielrhVwb3jqMFKCMwek}6|HWsDuuUtSH!lpj|w)hW`DS(O`T9t5yE4W@B59M~DyvitfL7!A&v+E-E&rtHx4$Ee<"
    ";mrY!|Mjnc?Em_=BA$?Y)Y4ym{ny>@N2m-@@MD@Y>~^<}mAIxy(G+}-M&m6pH>d501{0o8V>Z#VR-ntnuu;^zSYJ?lPh=QPB??h?"
    "s|DXR9Vc`7l=upm%B>vuz(hJ~++mcM2vALE?}}o>OHY<YrF6|{G(Hap+py%XEfI9mpfUT2l07*dzmp09E69kcrd~CPbV=Bn*uZ&%"
    "Ok^-bOfKPfEh~zdFD6=Ac%FnEPb@QpJ3hdRIiC~LLwF(Z5{LXjHi5zg*2Mf`p}xy=bzNK}FSLZ|8v44IsbDzF6cvCG1fw>}s>Ufx"
    "$OglSmcJJb?)f((Q-|^u^adc=Lc9$T7!B@PU|d3e8BS9};Dar?8SCo=p;$5N&KOQGDLBAbS@{exrR?3%dC8O7K-4oqORSp(A4y^="
    "rl3RyB}z4W!((BRdm~OOjyq(voQWHqMK|}>W&|?s#*!H0FpbSNdVC<x3GG1@4oDW%CaPuq4?N~sPas^8h%Q21E*?%8Q}D<%i(5MH"
    "pxN|T+Np;d!I#1=q1`0eCWvv-IChK*fOufV^kgt`_~4#7!x^A4m~FS2oYBq*`OPyDK^TmJ>Nj<yBxK`MIRQXO30@lT2Lp-V(Z31a"
    "9+50YZ%d3(*HPeZ-GFA6)vqY8*J~(i{WS7`$nKLoD#$CT>Je{OZ}eV|y1O{IGFg&-fOLfZ(*A=QnRD{&MIZLzXj>sA9afekn10l9"
    "+mJ~I;HQNEDVe|0(`F+hbRue-h>i4IV7qAt^I)(;OmN=xQulmN@FfH8kg9a)b%oQ1^B3$8nd!-&%tV*t8WH4xR}#JmyFA<_$W!ku"
    "Y`t%pkCj)CWnmg!@)Q$-5l}dSf`|{L4q&Kf0i_tCty5Sk*VtH=aK%@%TS(t~+8Ur1m0{I`$`$)x|G9`Jf@;x>nzn+Wt?j&Ri9|(o"
    "4S<nX_ZvTJOxKRR;S4eIur;EniqQGwNl&2fL|zQQb%*DC)q>ttdtZ_7Bs6?<ibun;jEKvDEkRAt(0z+No%I7n7jw>0h`%nVR(zXe"
    "Kss^;idKP#7BJM7J6F<;ChUli$91NO&?76j`_aL~of@>*Q|VYE^<gxhlc=fXTi?r-*F?blP)vP{D%9pe-e*M!)>L00+ul!X>*6<N"
    "^i?TEgX8^zO7X=QoO4C^YN#w0jc}Su*jC9{5sl<V4e(G!0xM>FB-!t=B-q2bvqB3INo9&UYMIeF)A1T5sF1KZ8vcnsKfZxMV|I__"
    "#_bVZ6M4L6k+<t`q{3{u<D2WJs3z|5II-fN(<r5Wb%(r@4I}j;YE{(|FSi96UE~>K&XDuETsPz|v6Xg*D?k)q5o4<QO%)t!Gqd7a"
    "$dS^+C($XDf0d(acRG9`kB2XO+wKvQBtt=dkp%f>|1A7Wc5smbI$@~|wsL~3ptrk{L{)OrmNEQOVZb~3wgdgAxUw-L3NPQ2Y;)gZ"
    "Hlkz~GE_ox(~%7wf<5I+4$roPhvD-EvM*teZIsy!X{fG0lN$<b3*3!YLDa)&2>A%UKbkOFeIjTKdngo#ucMST)RLi+13%BjZ&bUf"
    "XMY3_gcFCN4`J^h#%<Xb<s3iKL{#zNz^(B-33(ugOo^l%cr+#HT^`?<MXI~KM|&lK?m$=#Uw-{dS%+$W*IGur_qR1G-f!dp%=e^<"
    "dw{bP^}%c>)bjD>;`uq)0^+q;`b_fwF8nh2KA$=N08HlNB7pKDibd&5Vph7EV1dIt5M={~+)LOXCGg&yLxqU)p-WAoWPu^BF#m6U"
    "LtMQ@(3L0Xs&s{u((PxqHf{>|94Ks1=F!QN{kkg#t5~S>eK1OQO}QB!ShS_ZG{&e|unqIkx#Olna<qA+7!$i3$&dE32#MH2jkQey"
    "6Qpt78lZ0I)C0iP`CW949|$En!6zQzhH>Rf3Cq2&*v^wfP3z59VKgsp-$NNX??mjs!i3|Y;+M<kC{N@A(2QDk#G~wegNDt4`mZIW"
    "w)RtZ<5c5HHgscr3Iqh82<4xhQm1~ECr+7$VAg|irUZ;|fs_Uoj1S@egaYhZz<uF@nNS+t)d3`0ZUn>4>fW$#6!G@m-N|zs`~hf="
    "%7HR+_k=+E^*4`S64*XiE^F2Y>Zk@yXf4oSg5l#p?te_>!B3TBRUVtmTc1b{Ep4&`XV%_{bBWV=MUO!y#Ar0f!G>}JiMNWZUWOwS"
    "&6T2bDqUg(gWko-Lc`7($8cCVNOnFr;7JY_IVJQ`87lh0TA25^#;%+j!0}8Cr%Y|K{mlvT+jmTAq0|G8TovEhJQ}b*Z|rqV61F07"
    "DYK=L%{4!}w$Ow!Y(e2K%xH$zLnzr4T8RY|S$Ye~M@n2tua_4T*7z+ReAc!u3#0BrZjR>X&?(bv(j1n}MlX6?`p$jJCRdN9ayzN*"
    "R@~^9jg=CcbTm%}=$Z-^(M1<Ldy0Z$3CtW!RjNjF<;-BY@!Eg=1M7@}-C<3Zk$`hy*l!niantRi&4h&30VTd}7KwE>nK6VC#S<gL"
    "t1LT|7<tHGbHR;<QDq#EX_0Ls(JIPL0B5<?ZIh$g<F}U%>Sp-F9C^^iI2YlVgad4$`p*RK2oF<Za<~;UxvcaR2-}fz5}+pha2iyH"
    "4d6$EjU!tLkqF6{CP(Og-BcW!_Yd#AI_dQgbuqh0IeeyQz7D3aM_Eo!jTY(^ES+LVW7r&R8Vh>PQK|OxZI1F*9~>YSFcVt_u*ji%"
    "2edL&3g6ik><aF9u8WVwVuILk)r|w)y>T(KsRb1@ZSOCx7C<kARdg9=-G_c|ik7mXA+v*|1P>|T^0PKVyBIV2MgKE=cEx0#sHpU$"
    "dUPzRnh3HG{Z3v8uRD~nxHCg)=u~{<&BE-=qn*KvBOOi{tAfI`C?3L*(lioEEgNocX&eLof#n_+$s9oun(TUsn+!&PB=#q4{e~9?"
    "M{PTN@Lhn(CC(~quue!*Zv>>orx)O9(i%FOJN-T=m{ka8FAd8#5JphW{Fso}!xNbRm6jwwB#JgqJn+=BwC-vBBXvd9vwJC+l0k15"
    "z!-cS`J2=tHY{P-jCbjvhWid`C5?u|I)HMx0JcC#x;r6vUzLuxNcavUUAL5I_s!0D+ofo(0Q}M1HblP{ygA`t;j?ttIIOwO<F!@l"
    "$EZ<;qqE1S{Dqy;&eY{DMVIUrR9S!GJCAeEH=3I!lv|}0;>S)T8zSf=eA^di(0;uOUs9iabwVRWRK<ZJ$bg+sFuXO-O4uS_u{*wz"
    "_Su+>(cFm4w*U1HK*5m%%VR{1O3GZT?MbmK<TByPxo{z0($GGrTkiiMWHE;aDn;nq<HpaFGJ$<oX8_Mu9JwXCs?gPhR}|+!6*QBP"
    "|FJNK3T%i0)X!rWLw6RZuksJ3=9D90eHu<|jtWKzlF*D^G$i!7LghXB=o2!?L#kh@x+EvUU{XG+RHQ~7-Or|Ga${0O=?l*2dyI9="
    "Yom#}-pt@MR!gllFUiA@RJu1t9)Wp$cUsIM`l@($?6&qJtSQX}u7C63!6M3MCfyq{Hi~VQ;9Z2!b~XqsiPPpld!%}^vl*HIpgYQ-"
    "WFj`OmF~-xu!7PF&nm3eiZPE~UlKydYpNs}EP`GTv>|{8#0g_503DplE7Yo0Lpl@7^NP@s!R+g#gNYYeHvK5%@WD|p<%z5;&4#GZ"
    "5jBjYogGONfYFoecA?$Xs$67Qhz)SOk0dPlZXx@Ek2%2zgl)|><>`vuIu$h*4J5ZT4@H_&7I&oVl=C8V1Wh+bc?!1JU@9WUP896v"
    "en4svdPg>`qWX3kjTZnqlHQ$$_PxgVZz2R+1EK_@%Va0qVsD~8?WkE*A9sOpAOJnQvxh@D6P(`zykGYuL^NjXR49p^m~f4Niyoq="
    "F}msiFM%`pBI^-4F#I7$8ABrT6sKP!0|3d-_$0Jr1Z%OJlfx*()QRl97?OvmWPt`#(V=>xSVa>y1QT+^nrpHQNpdn4g|6meo$jXk"
    "yAOvn-Ed^L6Sm;FMhb^mba6u*GoA?m<s^F&ETM$B;*!nUZ_?-wbCK(GN(j|L<aXwxUIJ8XYDi;&)azitpb4xJffcS2kSB*6@>U`6"
    "_p+mTF`7P(O;4pFjT<l;9Bdv8t!hi5_7umIg5z~zTy8qqM~Ykk>v2}(x=7WiQO1agZY*<g(dE<-+A0<eppFpI?KD*wEd$V_;!r4("
    "9l3|LLo<b$vu|pTITY&qvUul!ff|2pi0ddGv;=djNJFN~<z)~lkq^zjV{JmQY9iP~I?K}8M?HEZjZoDci_WmLc<?wp@2JMy`FFOr"
    ";Lau#z?qWOI0-s4RDwGu&6koR@!>Pl9J;e^pc5GsCnl=o(fV16{%Ze(E&Yz2gk9B06D*(5w+<&`cm%)xi`vUX-0azFy%4k!-Wu3u"
    "QvfewSJcF5Djs)TVk&k@n`M(V_3?KRRC_9~vU9<;eKLoG6>b5Gv(;$I)9KixCyaHv_=&%<b53M)`0kclkd>Td(frlg<sTTk_X2U$"
    "L*2xxdNAXgA(3RjM(cz+3yHYg%rbka`o@^X$a*B!{M9Jz$8~i}mSE-_(0bz0a0yD;;UEiV;e2O~32+;AMd-!Y6vIFydL{9MMuNcK"
    "<WQg-$#X_`7@=>NY-GkY5%ut1*%?;#fNKJ&8Uy#<K;GB`;D=qH*-X7$@?a;38lfIV_wr{$PScyCmlA$wqM|S<@|Y1#!-7MoCOE+1"
    "&9wlrrr%8LaJ;@3wUjlW2%O6|TH9-sfOI~}nzCj#jv-{!KfzR~SC1sr${PimVfU3ZeUJje!ANTk?3gokt-{COQL;(V1VHu7Sa9hb"
    "4)@{jP!{-3bbe~^e%mw;dRp%S#aF`g1>2is5ii|LYB$iQ4J{d9jWrMH!|#MNmc5=(XB2w8Be}V7ZBapnx@0ovw~*$^!u$_5#u=ZM"
    "dCNtF62KL6)F$Wd0f?>j7m3h;8a32Y3ls@URQ8{M@CaoF1|lJjy2`>h8*xmF&H&td&X0&1pM;BUZw65*rPE0_-G%y~K7nL3zs@Fg"
    "0*Q_VZHpX^!XjP-6!2&8Ea*f?)pU%e_#-NS3a2NCUS%^_lF>V%N3R9BtYA^6z^O{M7l#+SN^nA}(LDk9ZR#Nz-8*9bm{?RO0+HZ_"
    "L$MmfJ~Lr5j3RW8Fu^YHKg!eq%O6Z7%Zrc$8NNEY`05P_UjQE9eUWXWcy)-DZ^)|NiEWvpNW8Lo6f<BWT%jvFAh+Zn=Ee!J?7Axz"
    "Z#rHt7;5Q2&n2bE%vdw5c}~YMTjR<B+ORYwSR!J%dMX3Emc`9|9wB9#;zCVEz&OH`?g;+9`6-(i;Lpj|*4c*GLWPIPp<cI2D=MwG"
    "y!Oq*C2xk>Z$bo42Fsg~iwh}Ec${KakSNZaccx;h42I4%VNZ(#ieOpIPKE=7_f_V48=ll{N0}i&<VB4?v?r3q@O`07veEYy;+H0$"
    "_1c$JKde5FtJrUBoKSR+BAMK`B8%ld>ZeU;1OjcsQFe%wU^rco=N=%ZKSC^<S~sfkvxz{j?5)S@gZL@vdg!eV6sKmL((woKy?;lB"
    "Fi2qSgK+@&0<EQS85XmoBv<~*zzHN3baAr(@qbFs(p2Impz2LsI-Np7wA<Y^_$ch-G#uY3Ku4?lK_eg3nD}>_*t|zfEQr5FHvDy&"
    "^ze1fSAG(4)k}2xqQae(D?mJu<A2fEGN;i-e&-6KIXgjC7))1%V3C`a<tmf(r?3<i<f2{}k7RqvR9r@SHGz^xqs<Q#GVZQI?@DdW"
    "=-5!=yym36m$g*SCMlQ0MD7TsohQnur_p)^u4Xy}pJrOeC2s);i<C5YA~#4QW23#GC8Bh2BTy@+I>T%N!Z1_3)5aV9i5s<tuHn9L"
    "1O+k$pte$+1QtEiEu@I!?0~>BKKyo#W$Ov571<20_q2?1#Zd?^tthcUlj3Y_s083XL!)w24wgj`vXhQFE54dr;EbqLN~mrGf8JRz"
    "jDpKLG;`It0!F221_o`VT~}eK<z(C}NNWOhsDiSvZ=&kbTUE&VhT1IQ8NN%1`U7FMCpZF}ZyR>2(QXFvA`jwGzL>>^p;iY%t;7EL"
    "ITZx_htP~~vq6;<8f2R0jdkU@1P7tOG{2c?QtKqx4e-)U;G6bjTA6oLJLlTUz5BiQZ-g?0)p0@1d{PqKQ6Wm&H-3z!t>~^nLWX;%"
    "33U`Ir1nIi9bij)l}r#m+GrOcX+)x)O#-LkUEx6PDs{c7H#H`d#CaK_bqbciqDs_(A4(xcCC)s}RT4nJAB9!rm3ww2kwa{EQQSh9"
    "8_mY<Xd6jSik`<`D>fO)3kCiT*H07lA$s1(eTfiLWzw$b4O`f;1C>oxl)x6^#+&dHvRZs|h)2m|2}(<uW#CzRr->eJTa8C>lz`WF"
    "N^44+DZKg(Z;2%OTwg+sh7*{Hp$fel(+Vb++0>6_=tN8$<qTC{m{M;^eMp0o#vJfKF+VOO*rkAg;z}TU@GFBP(@;6Gt4GtM=)99j"
    "njxAp?!KXHD^3ytC?&MXRQPMmM@1ROpT9Y2gKgC4UgzXl9a0t3fnS96FuM3ASp{73@WjJ<<&XX%$$sz+Nh5+vk8;3iO*`y$1g8#`"
    "UwrsrO4|Z}5V4YsPD+I4J{WSD_D*lMR$z*}b0%uW6&V-lQ7+$l@PpwvEzFH^?DA2Ymh6LFLO1|pCXPDnYi+6u<x`fPQD{;MnixRz"
    "lvH4v(Mu6A0b3SVL3uSK&9&L#<kV!(`*>qftufy{yPla9*3`CAfMZg)=8wc|>&&x`D4q;$B483E3)1eS?Y0HZq`h<@Qzhd?IE;~N"
    "wiK@H+00Jy7*OE?(84IIr$yT?S8VPlf;O=}1Jp-LEangv?<~Cbb$dtBWO4~>$(V64<SIEWiyrp_XoYlwLTw!U9&}?uERcM3Ld|9<"
    "j_k>VtRM;2L;QbF)&Szo1nU-vr9f#->dpvpv-Kc*ntyCApK%qzfyd<H#@J9<aFpmOv<0YQ0{mO=G$>_P|D#5&^V-iw`B1x?Q7f!^"
    "gNs;Q%a~9!Q6a>sgSkmjcB>~`ROf?C)Z#Qg$qnd(Fp=!nzoLQkLmq1=l(7Y5ooazhYJ!~eNlBPBGXrhPTgMtztmAaVUCsw{UNev~"
    "uJ+Ls6LZM2q$8W6-?2vT#8eZ~MM(6U*;RwyTreJmiu{?7^p0227UvMRxN!I3<c+w`#Du}IUBI>Fp|DI{?bM08hAuSGcss1ME`Ah="
    "U6phacV9=2VR%zCu?m@>ihQIkI0$j&#O7`5qnSJ>{=YGHFtVjT@CxDD*dxd<6nn75>SSj-vKIK!HLGf2=0s2FUFmzAof*VR>?>e6"
    "g_hyZa3oT-5-p0<UkXz%jAGrFXXQTgH%B8mJ<a}J7c$3`Jw&ac<f|L3o0YOyNj65Z^`dykaV#KjAlRI=@p{>HsS9_w8wMl6K`A*L"
    "7#Je(lX-xfA)-{NZWcv_k4$a!r)X`V`z8p76n*7O!7g7bd11bS1>e6J?877m@VVcHRUn!fHAwu9Zy?9&6n+rcYB7D;9ZP|AnZ=mm"
    "O$@;=F+;;ZU(%xR#Y{U6EJV#uo_UirdWlEPg<n(;5c6u*-y{^V$C8b2bmQ38BmX;Wg>WHkk3xPvg!O!!yPYVlaQTP{I>qLy`chk*"
    "&Cyq9a%T>LcgPKanTdQMdq?ekydewW@&6L{SzJx|Jp!<?5$T6AAt&M9zW*<ebVicc0J9ALL#e&SdYw8J07^Y^3Iv$44yr^ZQJ976"
    "=ee(xu&2X0*b1B)%Mh69>W8ci6bHlUlCVkHJBHw+JZTxoMs~r7=MO7@EE>J{EZ?-0IFv>Mr$G&5sASg76G>6(kclaEX37f`>zR;`"
    "63b7hTphpak}xq_!kXsjn$WlR=Yc}E2t&gWcBHi!07*5+Ed9;PC3NJmHz!*=l|5Z|(}$06O(|zVIE?K{^!7tC=g*p6X|RIenu{X|"
    "*vo}oG1s$AQhI-9MlhooeinEDKvtctaa?3Cmym?Up&0R1CFHl*9v>t|lHW0GOn#8W0VkU(C4kaIPcg$6G$A4U%4Um98{NzuHkiQ&"
    "=M6|?F7R-HumdXJuuRKnA`COd%A*_=E~ZK7LZr&!rfWr}ELD4`!2o44OJ~<EoE0tf*0WnUUd@^^_r_F|1C%u7>u6$`jf<G-u=rOV"
    "(Tkb+P(1AtYe`G@>V&gTf46+J_nNxVZ6g!kXTh8`rk8<RahGryRS2YzN7Ihu`)Y0g`!S4-5CT8<Z(m_<fhMkK8!rR(Il(^iq^&6V"
    "N-G=OShsU|;AuAt8VOZ&jJ8Mf*rG^fh?wnth&b=F5iBtG<LvFpPYY{Xyo($GkG7f8mwiwR-$(Lf4*^{TKXT@nsy+qO7@yXdx>b=r"
    "=#kIK{yrDNTSA%^&5=V>NHak`T-T9`y{qy7*<EE=CB3;a4r*3AmS;p|a=DL49I5!W2kVyz3MjT?8($r7BQ$n?aLb0*9ybbe%C3Zg"
    "r<{3~IiYu>29}(WIl^MerLz$!+1BClPp`@<QGy#G`MwCjbXk*Y)-kj6HvZo2(Qd>X5){0LqQx0C1}Ti5jb|cQyKd7pHCn;y)CQ!B"
    "dmr90wg)f+osqCHC{6~*?MZWDfH`Uwbl=q`iyF~!xHj{^rN7p!&03l1GCCEO%N&@J5UkNT_ylGBxQkAW`7m?R7&|4nxwHH@qWOSE"
    "-h?&LaULRQz#YLIm{K7j?WW}^n#)63+i-osssPoKq=lpz!}^)F68aJscGY^Eyvj$VH=(^h&Lk;fwo`?j(7uAA!=8{eXhwy!w{A_I"
    "cZicx;7cP`Hml$2D2Oh|4Vte5V(`7@VOgkYK%qAFGQOjN4=bGTu+IQWqy-T<lf`f;q8vPSQEj{yh80w1v2+-E!Sk%MpUxDQ099NB"
    "8Y3=+xQKd*W0=^a!3d_OrhGPCjI9XmfiixEwb{a1ChMUK-C^s^Sa)f4y}%Hctdo)QtrUr(hPL@Ai^>}r9aKQr+1!{DLNQ?_IDee_"
    "4Uh!+WJIL=)h6F9`uyc~|5PD^V%`ib5K2Gxv7M$646h#utZa*QDvfh0I%)=8B3GA<T_TBg%6r;Pcq)=s_h7iAqcms3U>i+(v>}%{"
    "3wj75n2-k07O1BIXc#CHEEnY#NQeqYgw(*{Bt+=D3^qbW63#Tk*y84q$up?X>X4c$aEXHo&UV`QK}eqDFj81F%DdYVl*e(X=4_j;"
    "_Xi@hyBBLvz2ZBrdTB>1Uhw=aya_2W*pB9wu^+6SRBSvc>!j5@C_ci^U5f!41NEt<#>VCkYtxb4q|7M1kEFhwn@|`Q><{gKphdLm"
    "r#I>ZtyU{$7DKy-O;hbAlLBD_Zz10Kk>_|x79Et({ke8;=$!6}V#P3A-eNSkfY};+Fbbt5(p*PJZKUS}Wu$Q!{oZT+idGrc`@)_D"
    "d=H5|^V1707IV{k!wp`AyBEVtbX6!y#NlR9IYahJq2qwQ5A-4roDv{=a%z#88a@#l<wPs#*!hhWix#^2^lZR^>WfB{MLVXnr^fvr"
    "BqDU1P@04a7xyv3=og~Jij`+@=K60g#rRwTVckEef*O@J5{WV(*O@55uNOT|%u#4t7Robpx0Ei0<;Z&FyH(qkxtRX~cFGjC{&KYM"
    "{dqHi=`l)w*_^~U_U=GOI<;F)cz72K(n8dMfFE|sK(*Fyl>}R#joN5QVQBgAm5>?>{b{NkaUQxD^Vp{JhWs1isl%}fk#{J;u;ql_"
    "4*5Tt9gdww9PopFj+|B;Uu+c2CTRVz8e?Nm%m&v6hU0@8h=y6G%}j02i0z0MEDfF{#EangyJ(<D0rxH{F!VP0KnxG74F&Jla7QG1"
    "SVe_8u1ETFCVz^$2UX8#Gda7h=*~}YPerYE-!dgR?+Zt$JXuK!fEq_4p+`@o%vT%@A-WvdisJBDVw`NVzZnj}fUMK00aQ9`Xi$ML"
    "LQQ6}Sbt84<9lxNLnQ<sTT66AVzfvH%1R=IAw33_O6lkbnbi}5HM>IFX7u46`~6t?B^V}?_T2Fgu73%?6s`9t>=T7)26G2_c^FbS"
    "gI-rbVgVTu6G0cn8#Ua#oRun&3DA@%E>Nm1<o61%kG17!5k0a#h@uN&9f#gcS<5mRKvLipicAbav)<x@y0g~QC#;8KIYJ=wXv6^W"
    "a;|Qm4m%m=rJU75$w@u(aCA@6#3qRmgALE;yy~l5ta`(z5aT}}Z%PhAT=Ep`qITXuj14m&>p4)2@6YaC@l@Fk{BXYD8sr~);PS%G"
    "y2#OmZO`z=nn)cbcX*JDw?7q>FNNfSOyIsTTCUzst#;xIsR+`LA80f)>Y_9O(Zc!c?By4S!AVnKk1{5dU!GDmIar?IUE32qlYq}1"
    "rScHUGENoSkkynEJwpjzsx;A}x@v;~BNTf0UK+*A#X$tPC~~eqCHOkl<HJW(Yzo*rE*aBK@Zs0FqKsiQ**{tH`J2w!Uw>ahQKcKZ"
    "pQ<E_os=^ab2BRY<4kQn0F;uaL`soJ7K0Q=CS|URts8tdoRm3d4gd+@Eg!hdunB+t=Ry)@;TfI6jkQ9Am{p>gs(2{kJt*sqR4}@p"
    "Aox8Wml@k$cx=Et9n`MSvs8ftU8ajLph>h+{yJ>+6q8(RLz2=)sNQ|muyK=ng$wIywrOtLwq%lV0A+qf1KVO~U9o)IcI^d4brKOU"
    "HNjTOxSaI@D-d=%EJRw`@64ghh1N3&1ko}b$QAPwCy2|8B5|`v-Ak$<Q9u+q7&6n=$wk<NGz3|K5a78dOdAROzLPQ-rbd}iv*PN_"
    "QaPaREpmg1qeusIH09j_Tp>BjB6wr80QS<uNDEkN5cb)Jef{O(V43l+;cK9hN1?hOqVyZ>9KZbfFZi#2goNVmcDun8jrO-%ELoV-"
    "VwzaVpKerJdw(}B!WY@bFC=mOUto-&QFyNjL`R?iR<e>AfU6`p4rv?|s2;+Qc{jI7<V)oMVUj*mY9jG<#NZ@6@?p9ZD<WxMyi-f{"
    "3h;!wocjym@PKN}CxCRpPVK~0Ab4pXmK4?Fv7gwNfHD<rJ*b--?tMX>oKX@MhHHwTraiIMi+RWhX+NwC_;c*puz^fgJrYSJ>v<rx"
    "O7Q}yhU4HA@mf;a1Z$Oa>Tpy5hsx=2Ndnu8Cet}PPGO6iV0lOy5nhvsgbi2u7m|zze0mE4LJpJ|KAK>1)dS6QFwOFi*-mA|qT&(Y"
    "#zcwdE2p>NZ(x>zoA5fC@^e^OliD)>JUr__C)EAlZ7$z9yx-_vcJQbH^RAd6UIgA-LJrs>w*A*^K4%B9+;r8)@Exgh4;zp8tN%3X"
    "%tNL(iL)CH3FZJtfoj9CbfNCLw5aJF5)$0-7vG~Sb#mB3untl{0qBD2r%eNhFl`~r8}^XoPDh3C-N@|`Rzcs^aN1aO3m_^W>4J{#"
    "a-Q}pUd%>v_$Y#cQ)9kRZV5C!ir21!3fo?p9Aw+Vl-UKs4WCzU1UdFqvQ<-1Joxh1?Ir^3?DEJ5>p8k+<(^3%o;@yZm%2=(7|gbU"
    "`1TY6;%OGAvB;@5O+?gW1PdjH$CG~@8tDz=Di-%oQtz*ead14~V{3~(NpQy&0|<ArEL8o~bky@Eb*NqLIrC2>M7er)k$S?eze!cp"
    "PrB39ieN)D4jF$Vg##i`;fmf}7DJ+mXfzO0@H9`2g4dwf&oc{mit^!ObU>mZ2;mQR;_Ra+t7qsqQy}BKA>JDk?2JnmNSD|$^M1(9"
    "raqxNQ3z_`dfo)~yqN4SbQTFUKa7#;K-otQl2A(xP_HvnJ4wrizj`kquO}eq1qv{fcHWx|>tOmuw3P?tB$K?P=Zr=Q0!CN5`Ku^s"
    "JaE_yiTcB6k=$x24a>TWa-Yl=dy%1V=;5J;??j&AK7@2Y9V;=Bh?{?~jZR-NZ&YvUUP-rr(!1n(M@_JCSY)&zttp@$*fz*9V7l{W"
    "ByLkoyGLe9Oa1ReYX0lUhinn*+b)AO8g53!AxSd$dlI1rj^=X1Yhk+*idqmoeo%+r+R;&5SmQ22;2h<S&}|sp(zsV`)tgr5J3=@G"
    "R=8D91@4%*%Gf*2?vJkT#yTV)kB*IvCgQ!b1$Ut=b#gG7Tq<jHCT9}%!R<;+@J+J86!$r?9(iw6yi#4q#^47*;5is%nr2Kl&Oji-"
    "gp_xpAcmYr*}|@6Q1Ay11dqoSaHuU_FKq4b7<!KVuo$^1kkFXm>cuybFa#gM09Vicvk3ts=(nYu%Te#+M{x>Efca!JknJ`ocBt^="
    "qs=t5I3S5BVyx?mVWA8R_Dg0l9wnzfhENN?^GVN0=Zv;VEIahMGxkgw55mR<AfG8^Lc#XjCZU^tZQiPrW_JR!90m+%tzah)QEIj|"
    "0f}52Yfs_lJ*@H)GqV8?4#M0|X4~5ky|0R^IH%-vg=O3-j)s8NU>jt;DbYl=+ccCimDxWx92zSX?ro@xiTb&560B68@Qu3mY=V3A"
    "+O4#)+es><0cV~iE-<vWNfY4DQhP|D=*U5-ARr@Hce1-0TKg+-ULi2iFzTn#{LvGvv?pSjHn|Wd1*sFla}8%2V7oTvhe+3eUd1-^"
    "wM9TsXf5y!=*X-}yHV#RmQos1QTEI+U*yW8veYulA6Ck7vapRMEIUO(y6kt^H`XVVZKY(k*cPDAGWDmV0D_L9rdMc$9w(BW*@0{G"
    ">u)|zqy0%r#fi!nV==svy<~DwxdKrA@)Vv|r!xySg)}WwAHy;1C3}R@=^mYo2&Fr8b<4BsR+#@r6011!h6@ddSu?*xrM!_g(UJ%@"
    "niM`v#?L!$cLp2jqwjg0dwFu!rd<pWc9&#&KhSCyQ^JrwC#lKzc9-iULN<=c9}qA}9i&d!U6|wasxq~0@&91VQ^ZZ8gKM!IHBJ$4"
    "QdhJw?vOMvqatON7hVY&M7UFU7QheezC7^5M$g~iquW)mdt1b9qtqddP@b#^Tj^mXQ4cFYIvKLa_f;4de;6I<77;L<`3=0xm+@}("
    "Sy^lMfj`=XT#EJ+YW+7zzed!K5U4^daxr;EZ4b9N^wOA><&dAfQ0b|rOlf!+GEX<|Gi7>_va}3xUqaIUrJ>5<UMY&vh<ma{kRP^m"
    "RSXwgqSu1_+anufElLMdSacK!d}EI<0}0|7P3y|EMVPqmRcKTH!I@;}wMSzAD)A8nx{Ie9Bat=!gH=nn=*zbH!E1DBU_PRU3x!@H"
    "DAi5NO_GE<7L)}_?^hsg7v&F)V#_NkI<yc!*zE05eVe5t*>zy{rf>8n{`Gekb~#!caHf&H(Z!?3cyt;JrFHByW~_-w#)HsvxT4*I"
    "Px#lrT+pE1{rbPgUw?=H`M-O-`2U3e0GPV_^>^>knYeT!JBQ~ylHf)=T-@8;uYXswI+P5%|Nei3<&^wPc7+z7_gJ-6afWacxq>yf"
    "X>W#bUtCqlA20-YNO?i;LdKduV6>#9G=vi3j)jW_c?zi%>_LYsmT$*xQGpvQrJd#ctcv$qZ6tU;T;=l_{`mT{z=gEpOJT=?j9Rz6"
    "i)1bJk`jOgY1q7N_>_5uNcp4Q?M{(e#eK3X`CVBK+P1+)I#G~)r@c{QlgU@~%op@~*oEPDu6T)#M_kEfJC!!9Yr>O76=ULh7f(@Z"
    "wmsZf|5PPV;D`&~=nGPZJ@`%`-t2ztcDLOQm2I+X`366(4NKI)r2FuWAG@88b?Z-E7<^*G0^5a1Q1%K43I66Mena#xd{+qZ-Br)("
    ">#&pbMf!X_Ul~yneyQ(#RZ#^uagH@^(M;Uy6s7D=V7}+QOi1IYP=yfe@6jT_MQ54DiL`|yLuwDXO^pr!V$q|a6Zu0#GY9n2rI0dx"
    "Zw|xcfg|YO8+V}rBs<_yyoOTPbUMSn<u(Gg_{F$0jrEt=dRF33!AuKYq@_`^iC(wTp1fQN>sVqbU%j%UipJBZ<hGE;{SBiSZ`|;~"
    "G^f2dP|B<t6t69gwg^ZsQ6DYY)^~%V#FQ|ft#BU=i_D3?;}6nC-mS`cO$y~I8<1YwZG^IqoQZnnX8KHG&~fiQ%3=*M%2hyffgT@b"
    ";gj-4&T&T6A$a!?$A^!tbR2~vX%J&x$Y4l6P~YtDXdgntvqO0T?}*JbmrxJT;A(O(Zd5|AdFQf^JBK7tX9dKx*&sKYrG&%a4s#j8"
    "O@}0AsyWjUii1mD8*0vRJb0*(pYz?$91nkslz=A6inh3juMT2HFC@`_m(}N3ge9V$_<<EgN#U~Gm}D$PvPZavaa*uPmCM*4sWCKx"
    "<HtSZbdX~itkY@6O;j*PQxXMAgz1J9_`!W8eRCw?XAjE|U;ukgDZ4TJ&z+`f>4f$C<~I3{1h2L7saS!wGGZ=Og}zks#L^hDJGmJn"
    "k)bx!E{huA?l8*ZfBTvcBg|*Qxt8NdD3P%3D>WW$D<RQCmzg71<R!Bd?AiP|K=J7n?TbSXc@sp1u+qz>#%-2z32~^&s|oob6(-V>"
    "rfM_c;<6xl(xlzjy?=nX!ZuQ36c7^`U(|;)8Hz-jJ9X}b+UZxO4>PBbfkbO44(f<boK;Sgjt~%{7>WKI3vlA;Fle&7Lt;=$sAQoM"
    "ni_8o;rxtWfAep+Vk$~4H4?p~k<miGEO_w*A+TdjpLtf_Ul;KXgLi5S+l6YuA-Yia!oSHljAhP#tP7bmK|SYzlnGwv4T#Guh9atg"
    ")#)2M?+-DByEp|<AAGq{6r4v7UiINkhOH2y=|c=4GJT7+LLol_<=DGLleei`imogVGDnFY?gv*giojetMS#Bo1}v$mkoZHpLqWt+"
    "M%-!j2g6Hcq+F22%5`v%9<p>9xkcJ1mjz85ky}7h@N!X2#TMTWARAK}s6z`(S4UT$Wxa{%7MEK=<$r-!0ZNEh@ia%nHvx5+)R;bU"
    "h3PhRnne^2<xMzO55NA+$%78__^JDl%MF$s6JR{lAC9GT$Nfj~fO}mSeil{*>Kx@}0xdWD$i0X>h(?o<f};){tWIAEr^?{O9jwhZ"
    "JeRI~tx!n5_JKtNzPY#WA5P{*J*ZLYKNzSqze{yX`N(`~5TcJXZzKp_?XLsIw#%a;JW7D82M>#e5mjzQqC$-<5KG`U*(Pk}ttz*<"
    "Njy`M6hAjD@D!Nz{fFmVGgL7T#8b-c2y)f=LFnm?kr44xNCHA35dQ1mm~9|62Kk%?T|L4y1!&!h(t4GI!_2sbz8pXWL#6=GO)PcX"
    "B{wb#QC#lf$laR?4qbQz$P!m~Y4ymxq2kj4B#=ZPp~;wxbEaBz)fn7*M!W2UynpY8E3?;`33xa?rW3M6PCZYMwEy*YiDO~+h7@!6"
    "9uAZqY{P*yDhkxo)OV<9lHQ6B3GeSI5XTsdnVz|l7c9w7ED<D%#KwUZIDIGi=i#wmB>>2iwK6mE!XDDmY#l?&=C9%s(J}$;B~CpG"
    "vvZOTK&6%8bf-E7F9cGkRQfm4c@Smt_j-ItKG>7)f0HtR^wSW0I+j2svS-LR`9(9Xl<ZpOr(W6^lnt4QE*#{c(Yn}6%pgXH<4wIF"
    "c8^1(K|1q7-5C*UX9-`E??&i~)H|F~IFpG}+mISVbq7t|*Ed~s9R=1&;z5{v(p3jgf~%W17To-nw-b_vYJGohoNm}Ai6jJ29Llhg"
    "#uKo3MEHbprcLb38!oKqhOtC)BZJL*aW5-2o5-Y0(T?YBrq#sBPuMz48;)V6&yeaT#~TlcKrC=xT-33->gzBX_i;di8vfRY4M6Dz"
    "W$HJ(JA&ZNQDjf-P2_>3U>1gA{v=at{Z^_bmOHvRebUcs|ETcW2ro^$F5K~uEJ(@}<b@liC9SR=Zr)3M@Jf#Csn%#Wldi11xoP^F"
    "hXQ2kR$?TWLA?vN8(sbEvUq6Amvxb~v$=7G=|y6iVLWE?!H*CZ{YIC;Q@HO9U4<?L6*sHFz0AJy)ge3UrtqjL{pno;X%3OYU;PIR"
    "zB{vWzfugw!%i%>nKN}H?pK^!xtyvKXfoyWHT808#xD6VT}iR18=3Dhz>t-UwESB4V!1Fm#SMMauz5dXC_QoRlfk0noq8!ZYga>j"
    "`%%B6(xHhgLK@Z@&TLf4w|81@vORL9S(>A(8sZ6|hw6rs>rQSVW;PA^KPls-m577=K0qC;tUrxdYZ+-!_m&f2$eR2N%LS!J(fwe^"
    "9#=)oBwutiHSrAJd^(?{Kt(-d=s{O7>M+T<jo2K<huG@5C?U&`=32bb3L6i&L#PBzK+&>~3Ydr)==~xc3Ev@hdU;h)|M>O)OBoe<"
    "A3f}sBqoJ68Yprp(mYLE;NOGpJrcn$S4nh9sYugR?Q^(Ew$x#-`EX^E&@LwhY>P0om_k-_mF#mDrF+n6!jn(-2(6aqLc(jJrASo2"
    "))-33F?A&|Q3&x9yHdl}@LxXwi@DJXCahN`8R2bg&dO7uGDm2b2$Hv%O5QM9H1@uz{^Y=9uFV<F0UiRVSP`u|S>w`=v=smeU$8P}"
    "O$uNv++jP-7iw4%`FDO6vVRSJrRC9^Dt#0iRfbBn7<p@&rO^Rim9NsF%+0TJ>q~8ZeT!>RuJuM{WpoAvX`Z@1at@JU9;6j}4l6tc"
    "u=lBtFfHXWo4H3K96~-syS`4VMQ+GfE{u>${NQdpVSsr@gu<_eM;pRoW#F<}B>!+)HCnkfrYE=XUPsp6a89<-0WkF)bO4cxykX}+"
    "%?QFfwN@bxSMG@68uvj(6)A`?buh7d!|0t7C1{g!*QCyoR~go#Ye<Hp#G@3uaM9Q$IeZf6x^OMfs+~~jJCgvD2|*W81dcml@#V>`"
    "mMIAPAIG?@^iT28L}Vd5z`GL)RB%gN&}SeGHmnn2yVCk{O>ByCj@TAg8843`q#kDASv38{q~N1IvuA$4CYdbRt@as4`uy@4VIYBf"
    "_qCH4W=KcTFU8}yIEnb^q~>olKy>mW087B8Cg5<QeiKqzF!b&3v*`z+rD*IAVzdqgG`Zi4w%*AzEJg3*z_Pfbd{$L+(8(xq(U6+*"
    "H?byqb}*rvoG`Kzng%1O1fvG>)E|pq4`)-w!S)-cXi*yw%5B8e;OaTib$oRBdx15W@&D@IW|(kY97^K}|81aR38N#&IQY&zEW+SA"
    "ls}TpM-_Y)i(wtzv=E^_MaaW$BTGlCYZH{~iVLB;SIy~SdqoGuJ*sd%X(m9g$Y7k~67;T4#zhw^)4~S36_QmoS9(k!ye543L@H8`"
    "BMi;xP=#3HG@k|qgaaBR4Q$llYUK|vIKcivNiKeaU;p61<k$b#$qE`c9Z>gB4^(V>T>!qBC_(%&)4~@RP~r=FfKm}gjfgPBevB|o"
    "DYBPJNro^O=zXh8LH1Z9Ry;ezj|a*JnA?%Of7dUByTpL{UeK?R2|*{dPqUn&2`6N~bL^wmlJ_-j-@PnSu1_Wu9EwJj;&74gHLZ_X"
    "39%Tu$bHo?LvlzBUzXd)0<S|}bfzK<L3fS1G>Gl!H1K3J*faIFu>i&AMGTL~s>P^Yy3N!KU}A~(3UZ3nNvoY-A3A?Bs)#32x9EJ!"
    "q}HSjBE__dzQJKhwuN<5h(hp-9Aa9;KJX&E2Fg&9ulAyJ7@;cnVy4)crx!LxsB%u!7Ou@8G#nhlm7%qP_1Bz{<Az-#X)pz9EGHEF"
    "NOboTq`wmbt58J?t0o_3C7@8dZfAPgqO}`yvqc4%3DLIxJD6`>_Ur#8g=i1K7dE66pJ?DV(~o0FqR6$9G|zzuD?2v2ygm`i<Kg*t"
    ")Dh=P{Qg*}Vvi&n;Wo+s@VCNVPY$T>UI&vx3Y8br5{~R)S0MnW$h?$X;9Ehx!@>u_%77D09rPl;{0t=`^Ee1BGH7auNTdw#BM~9M"
    "kpPKveIi86o@@Qg*E?y(<F|xV@pKCS?s-selg;OSSuBMgJ1163b|f_!P9rPW=_7)q(yhUoDi$lvDD@At0+kG~-d#96C0DH!9*d{-"
    "q9LHkN43Gco>hU~%v0%R8hedk`}>wY1+Gg(*9Y5}eUUr0G<GytkIY(<95xCTA-q{YM?8ico~4Y9Ut|Me-p)kntG);y?gcpqxWP=I"
    "4FvMzW^M-^p=juDNF5MpHlPzLqhhZ39o-eH+GTZ5slBkg@5QWiajihKz|l58k(@A@fGgx8`h>NyljLCvi`Ie4i;`SYn#1E^nYmGh"
    "nT!XZb2O@;92jYh2}x&8fLkltUrE?}HS*MJC~pM<cp2y9<+1Q+U!QoLlF#0)Atgq~0p)qf|8U+S+d@Hfse5J`QAe~B1WwN~Gt(s5"
    "qvw*Q>5akNN#V13w$?jz5TgAWJ@#1p_Qf0-^z<YLuI~iH8=doJNPS|}LvL=J+DPxNC|y`WqyIJQA_tq9@GUqG66BHq{es!rXRkj-"
    "XqYw?N^i3T@e0l?^A%6Fhh-LJ!|4H%JWdytQ26u6lZle_$2e8$fBiRvbT$iidB{G)Z{>uM9(&ZJLX<8hmGzQoc1pHbc$3+~t{<!K"
    "0ijVG0_?9^eE93y7*5d;%pQcuNMM&_|E{WKjYR+qJ>P(=s04G+XlgaLum{G<1zifngF!(US8n!g+?cMTqFbb<DBC}UGR*4$0?>;+"
    "33ennwgxeVlKobmPMyJuIU-Of!qLm>i9_|Cbt816)}oQ=OGX=8IqdbTu#Ar@HoH)S>p@3zUGUX0%mWBERTC<RP6p)c$93@{AuI!#"
    "^q3no@$G!Kwm?Y~E=)D<s`hx#WnBDJ@oB1@Z7~)P@N)jWAr^!dh))jWZll~YJZoso8~p#cx)%~ef@=TCNAVtAQtuJ>UD#WNWLPW%"
    "BRUm^!PraWSMOQz+Q@O(x5N6r3jhq@k{|IM3j@-8c2}H;5ple}q7Zq!Aq;Qu{fUiSBaa$QrdX|#BS|)2-L=CLgbdp&*SG``Ie|3v"
    "x*7lmg5(skH<bkX2K<4uEhhoV_GdrP{+31!2^MLwv96Fu3&75h=Mx}N2Pvm>MDVNNPtqULU|MmEwLHJRsezu=QbYYJ2Mfvi_XOC|"
    "9av?Ekd6!~Emqb3e6D*49mMu`61DU~l@(3}n0TqdEx|NtN#6)rZ7^PPMSu73k1Gk%>_YJf=ivLgUvM=%ijWQzkfhrVM)?&)Wm&A5"
    "pZNEAD_WfKYj}W-h7HLc0vP}KFA<h#Y~D1aF3nLp&6f*-+nyFGt(LPkT1k7$Q1VeCLFv8W`JC~a-h?P1iUG>PoZ<Rz0F_#g8OJc4"
    "7t`?fO(pd&D=>F!fvGHAP`m>?&V?Foi{G{T7ptEY4So-|J}g8IdN&$~SraQ_PJHLZz7W0uXssEd6Tcz>v%aVYN!H~)RLrEb5{4>2"
    "Usf_<VWgKyDqYBmaeLtbuXk8<0-!0DQb(8=q$j}v{5%A0Q!#u4FjyXlOvh+MODv#Vtfi$g|0bG%OoF-FcEi2UxnaExbmGG=4}aJ!"
    "S$*mL^zuYH7L{b4guFpOMNR^jo6mo@pWq8yKYmM?G)j%u+Gwf6(sKE01Y8aJsteP0KE};6R}&;k#~R%TuB+kjD2Z)KFswnI912DL"
    "vq>Z_y2-tEHklzSJxWbjAq1cz3WG`?H(pmwjRw*im$*f7%%N=^kAF_THZ$VBOK@a<az19b0+6_utlCB)))h3~iw$0ArV^?}yb>ph"
    "K*KzZp_?j_y{zyIAt9u{Pb@6?g<vVpaj4I#pMTaUDUBJ-936I>vK|*1&wOf3r6fv}gttERzrEJTN5GO>ID_X=+-GyqcSr!iyTca8"
    "W22KCQZ{~6_!r2CRCvZa-<O+=OE1xoq$cckVR)l(8ykmR8VMAJC0TKg=lqwMZ&dDSl2Svmm`4#N8K-6|r9?{h3*s2q`0y%M9*v3F"
    "V4`5zD7g(u$%Rc}@4&%(O~NJ#_E4vjmpu<U2~3A|wu+U$Fcb`{(6Ff8RJ^ruqU?<?3ynk=KCZJxY};*{8d(o3D%MfqS{!&6hA9A^"
    "v3@gGpVYl+g1G@c!R`F63>ckS$#yW7!&)Z_ZN2;^W5X{PzFGPE>PaDqdywR$<ow^%s)%LFVh0YT;JqAWCB{hU#Eon@I&{UPiA(o;"
    "R77T5w@-?YxOCI$f>8Q$+mYkE%qDnEk(_GxWIKv-$#70@niy&cY5f3o7S=Q##Mea!DJmevgZS`>Fs&DzPbT#me=+RnWXmp7uMXf6"
    "<lNw@EX4j->A}*iyQ|mnaV{w<oI<C%lj{u>xtD%mJaSAM1-ql<sS#qkG;t^|n*0^sJlr;Oaid_5QYoyd(E|OE`P4m>B76&S@m?_g"
    "9qgmD|AF9?9CebFb@N%Nq_7VRivw#Mmsg>CbyQ$5MVE|1@4CaE&y@q_My!a#p*={U0g@!!+a*WVnsy^R4STs8^!!UWY{QpWvT!wA"
    "QC`=DVKOwJE!LF<wUH7di;fQh)d2$ZNx0%9zLflBI#m#jK|c3}smE5zrRSaDjYLIS>7?JSHU_qu6GEL}Vq?N#2Tc^lWF!2P(2prD"
    "Aj@N<^BVS2|0FDLswGZhSXA4CB{saNHpl#;u%>+u`_^tzq)w-LOg<}#EW&e0s^vy&%kvwF$FZl>$fOA9aKa>j4i7uvyv@@VvuT4u"
    ")A81E>Ht_C<!2LP^-dD&oE#cn?TI}sie&#*giu7e7nknvq<dwu7pC=yP|FuR9~=dIs48w~sm=C>8F$%yJ~y_e#fDpfMYElfk*!K0"
    "tj?HHRPDVn^FvbEYc|}3AF=KSbn`|nu<)dW;|@6pFth1I9Hx{m!guRrQ<)Jkkd11v;g*>n_XJ}Lvp_Hz-Q|=u`?y+`&*FE>Bk)R;"
    "4|+XDWE<kxp!EIc@*$io<yI3ab?xWX9eZKu$aPQb)1&E&*ODJ<rI2ig1*cezpFby_q})R-X>pCnh#)|68;;3EA%0uYg^khp`$jT_"
    "3mB_=Mj;p;M915ivU8Hj@&$IH8G9&w!2=ns&i9)oa?1KBk<3}bXy7VZvuB3-tz`E}$t|`vOhYNz=IZ=HWbkdn5Ro`=II2(6Z|PEE"
    "(dJl=qKrFwn%;#<EjmLRTsWc%@51&;XLc@Z{bX||rxU>j(7M}qA)iQOE<$T<b?|u4d6NZlrWn@NMLu#}DMH`C1^}3xJ7?Uiy)xP^"
    "73ZzJ!MnvTjku^pPqm%(=iKb*hYfTLLbZA3o?PmkA&yUz6gEPH3)2OKPM~t*oXXvAbk0pXBp3Ap9#^#w2?z4H774NPIFg*Yt-v|u"
    ">>D$!kUI4TOCDA_q`1nkiz6b>t}|goxF#wfprBy#%65o$b8q%L7>GpJmTBEMHh3U+u<^T<MJ}_ZD%#(&a0Mo?jQ1JoPqkZZb_9%}"
    "<vBA+c6d}!hkd51PEh1>{6n8&b)QKu^gavUlujD2HrI^}8g0|@lj3H^Sd>fbrsrd&Yh;Q#1z^-w*G-oqU})A%zr`FjEA}77a!zfs"
    "9s;r8d$Puj6r9R*xW>%;Mbg-%d5c&X7%BO#icW!c-sWBToa%+0aGctN-q$;NXB;E8yN?2PYm%A?G!%K)jZTzijgo8K)WurZ^0$SC"
    "O5wBK7&#K{we&e3HkElS{Nj7=o2Z>wQX{N%yFb~?Aisa%j@U|LLWL_@p(IadrIj^AAL^{30Djo9A5=;4<uvGMkA+H4rPCE?n$e!3"
    "r8dgAC{;<^bBs^uQ+jk5h*wo7<PY^~I@wffPy6gAXBs<FqIn`xj(V|eh>C36wc0)zL8Q(-oRsz{zT#GYgtbu;_lf$L;Tv+je~ooh"
    "vS@$4dRU`r1N_u*^AB<p>BUh8afky60A0Fm>bR)O_E32a>j1g@^YMmy<?58uFtTe&b@grKG^eKI84ET09b3@`AFR7=;V<Gt<=62$"
    "FVKeQnmWtwCb4{%W)b>pDdPk80hZVhYxQd%=Q7aeW=@wp=XAJf;HJI6B#sf1XbRzz(KUJ#LAY><PTN`rxR`(2prOP}#-MIJddErL"
    "iQz?O+?Qp6n&dd9MB$2|Nyn4V@0NMtW?0Ax;mcz!C0M*#$4*+~{i<w>x9%5NL99$}x?{BeIMk-38!GE5HcA1iF@^|JB^iO6BQCk?"
    "HAhE9wKRIDkg(Z=$2GOWE!!Be<yryIjEd1A_0#=%M{Evk9?Fc*i-CCm8Ss3J8l}&$XG1)r8$CYTb}Zp2YH~y0bRq#V?P<dCTlWFz"
    "R*06J;PM>vTAc0l-hED(kS%3{&Hds`FYfO>$_?9260SXLz0CCpV@$=2B-R8xQ9Ig<b>P$xG~iF3=)tSd{jq#tXCXeEH{^?R^_x~D"
    "22^l1MP+atxxe6h6mI(oJ=mQ1BBHF1Oc8SO5%Tk||90)gDC}=?`hc*^ySo~am6C<&uv)4Tl#F9(gAy0OY_z<vOV+v1xD{jM;d=#o"
    "hr>-F3{A(0X5BLlDsXEq^>Zbhks|~Y)Ua(3#BjBA`l3OfA51>gaI6`U*#^Q!Wk}iopsV~{5JcbKRjN>Uon?xX0uqIGZ!zo2M`1S1"
    "TrKQ$dQg^6m$ex6SOe$cG1s`-Bf|6G3%u|jw5dx4M#tu_e1FDXRce%Rn)|Xg0bjQAz&t<}-7mEszE-h4FM)ARUM{~iX7m2uyKvg*"
    "o&R~*isbGNJyS<tP36-KlgCV`jk>L{YaAfNp#oRLx2TvLonJ1xzuV4;5CT$^btcKd{;aSD!s`;4fRV$q8FM(52g2kqEHZX%@tbNg"
    "fjN8|p&6NWfBC^&Zatr@^N*oHjUIme$x^N}MbGsJ4S_7&gg<l<Or`58WKLH#Px}B$U6>g+f~UJp{Sr<ZvcDn~=RSP;zPs&ImWnev"
    "g)2fQ4~F53W7j9^cJ--oROD~Jo3@L`LF0Dx9O&D2bek^v2WGn}q++?f`WLUTRt!sR|8v6wui9_Mm)Wot0FQG=E|xWN#zTjLf~ThE"
    "M#d+nfCg1iXP(4J9+=4C&^DocjEmte(n%{cEt5?0%(%ug)0K{v6xrL_&|exeXx*X&uH8gCW8Tji^0pLWEtJw8rh&rfYTgrWl6K30"
    "57GUa;CNs5j|!ciQ(?d>iDbF0eIdU#apO-T8<y$PzACCel>#9wZxy7row^}%&&sh_Et3*ZzS)Foxg0AOzO{^6x!$=Y7OAIYf^&0A"
    "s>dS#X<K9yAa)FC-&7}V<}}FcZciSJXo53xDKC{+VP6*)7fl`FOg1Hn@~J~JmPo8+4|NiHsjDc8xG%ktx_Y#mkjXxunoE)5p9HKz"
    "Qm~m4Z<8+$JB4U<d{+WoITys8$1L#%-y>*l56ZfqYY}|A3#@>sNn-QMMU;36S)60W@s5by!iAUCLX5ZaBa(z|%Y)L<n^qd6ozdbz"
    "7f=(4X3f){^bs)8MEAzVdavU$vxyd;64FBIC+#fi0*|cbIci<u!?NNSW9}jxj%2X0Tj|6#6X48kWVJ<%Vb7{b`#S(WXyxIEFbFgd"
    "LY?b3y+aw_(K*;u^MstRW<RIAUP=2}pJW0<qLFIUZ@O1G8Capv9z#auyRqkN%-mobv&nV_!A?Hy3>_cYW0$|t&3Dx-TnupmKN1|O"
    "i=HVWePZ9ijA7{>ua_$M{O!4o79=!cLcs|#jCv3p#8|y%85rIhon0ZjdiNggFIjEiTZd11--)(mPNG`KH_-&BjD(B47Vo?}O5BjJ"
    "Ax%TZn7UehqEj7PK)rBZ>@%yYVE6}Rk7y6}gkKhmJz?5IOv>_o-jnlA>elOl5Z2C``ftw&lP5<Hkxye?D!lB$H3cQylc?EE&-z7="
    "k#aCeD!#a((K}{f<&`+)2SX;%0_}-iE9<dDlgsD;5wZ$_S&5f7>o*ThH|__ttyaU%1GPwIrschK2e^69XO7+^AH569|G9eJ_tmyH"
    "hQq1o7I&NB57vcAd^K6*RH$gZX{o6BWzh0a5@1iq7`X--0K~iTQ(x|>VZWXZtue=0U0ZRh3N0HQ<-YZtM+zeRo;}fH^KDZB&9TKM"
    "5SHf5+%}Bx#S^$-x3Sp?1+^{@$<C((tOOep@ryE#mS-H4NLvd|g`d5nPR!@Swl60QFaIZ7Z?fb#vTcWgNdRPIRbA;9LBdHO(J|3P"
    "1US=YXr^nD?7b`5v1iXDI|G?!sSlH{wYEFJ$eNs!l^H>zao@h1)%*#X+QL6(^8iH+H2Fr_j)i3DZDA3;Q~b{$a$b$av~|Ugb+0oX"
    "xu*{D&96!7nL+)1-xXiCTi#tDt$%!Gfr268ew2sLG(78B$0euT(+W=jV20n!N6b(sc#s&6Yu!SP-`#By!96KPzv)9Qx0gojXm1H$"
    "2>dT^Q!i<MRwCj5(k|lU;Opr16dYy}@SdiZNjQN@U+_2cuGi`7>xl@>o!ltJh=j+hTtC&4O5nOH4&QfkaOh@F=n*9U!Z&Jz@i-Na"
    "u2f$-DGXZv*(;R1hw1<Ydbt<q7bj{z!=2PM&R_eC5bW6H>o}+trY=Qr^uW@*zC4@^bzOYLn`slB2$Ayy5PT4J%HXMs6=Y978*X9t"
    "Ng!{l@$E<rX65$LqX7YOxgY||4~70k{%fN9g!Rz;x@%w}b&~2%wY%JjS={eHzx1yDH?&*YNjqj|)DBn;$Ef3#{x-W{lRY9BL2M7o"
    ")CSiXTB5|#>KNqlz%NlA4O;70@6>@?lzq022h5A(+GgHBGvV-J_C<F_g>XJp)4ns(pQYCrrk22sGMOlJ{YOx;)8*Br{<uhWwzsEe"
    "5~2{llx}L;J;=@hg(ddEdefp>+MVldEkIhb>8c8|G1iZnTC~6CZn$K2T@GKW6yS}_9xqsdsrs{ynT^4tr6N^5I9v%k7PLMWqd9kU"
    "cWJ*u5v?H!aUf?A0Nxt>jo8GDSO`u^#3gwzc53VUGL?!lLW;1{81nKUgm$(WmL3y<SdZ6z3LP^@rJl^C@OEooma`<}Lbv_uG&?fI"
    "v6+7Byt8L~&X8|rfEne&<*({ala+|?WnkUTy_QZ6FrN!!NoZ9qQ{?>FSts0sJv3S~vukCKJ$U+Iw6jC2$pu!LJ)zZ!QLA+2d+Mk#"
    "8B|GvnK`U@1p8Jxm%Z=%1O0q>wR2)4mOr4!gTh~V;UU_#50MsRbN=}ieYou4m1e?%RjChwRIu#k!sn4G^&z?~+~OKD_=#wl#5&-B"
    "kp-n;mEAh-2_0-G4fKM&wsRDwn#_&BjO*zJ!pZv8MRR5eWuN846Fr&_^zq(<cC_s6FERA{Yfb(L7s>FxzPb)2oZkhTDk;=sKCt-5"
    "F@>!8u5J5r5=mmc+)a5y>jGWJnQj!M_4#82{60V&Yn#C$mmGlLPO%SD?fXTryLYKLeZlh4p{99FKPhgox5oZk&&5f4c>6JmJQI9q"
    "e}EBw{c0Xa!~5t_1zEIV=qQi2u&0r1olqh{u%HUg>@=xP*LG{z<CwT~#xpq0yD23GAlz$T7H23^ZF>valA(%t_-L)V!C<Yo;uQf6"
    "i56w4*=Pv2WS>-HQ%u)564}tX4=lTqebHhb{W%^~n*}-CCuRP153^Xp$!|y<wT1c}jjL8O_N$;gC$=g4cMHom0~k1rzxf$=H>-Na"
    "#a*inHP8J)g>Vf4ankTu*vSj^q2?wYW7>~mOwFh6o3NX(<N<a`*RI#pPfY=IGK5jds8D*Ii&$n!+LHRh?sf<>KXn*rLN;8W9Xvo0"
    "8Iqbz@$y#gD=Sr4NO{!@r=8dCD6;nt(kTvS3zvYEXS=y?I({ih7XKs+9cSoX&b4=YHClqtJ2#O1#CyYQu%#P|jD89W8U12{66seE"
    "xM}mNFMDVpZ<HH~xL&l;v0+W|GFQYuw|rTqe7~QPZ!$)QO~&YIxY6uZ&oWVo^Z(X;GFL4f?FyM;;p-l5tmmP3l>73p0ej@T{VQDs"
    "|KgwvnzC?2{4QndEMV*<6;j_VneBHK>Zti{tcE3U_fl{|m*%yAKCX}5G5Hj!(ox#kFZPyV53Ll5BJwdYhDs)}F!?UWbocnEh88VS"
    "5+s1AqQ&71iYLkJFC419vVS_o@d;p4H21^!1#J!gKi}R1X)!=tecmw#?v&7v-6PrefH{$`0(g7^)H@c2Vb`{=sBBG@Q@`u2e$>nn"
    "m;o!I)$Cc#Vl4E>LcV+&!x<#4mV6!>F|loMLCp!x#AFKa1;x$j5-|ZVz!nhWZ_w+1QS(p{3)+?IK4Uwn-ZOv?j}cP^lYnKeWL%Dw"
    "+nFV&<XDFzKRanAwNGE9pyA(W82L%kBm4M!WH9r+ZH+;)BmDx@5I2uCn8diI<aHy9QH;4$`$d}U)y_TsRr)R&GmVvEi}wY*e<XjL"
    "<JcDr344RhOQY7#Nf)Wn{w-ZuDngnAC_<HM=l~>tuBazB-)uAIdh&1lpZ*M%p|8UpOD(0yOLbEuLX*0Bp@$0s(gzE&v3xnQAvrUL"
    "up35vXr;D7i1oX7H@<W-jyQ+5!l>DXD0YS+Q$6~i6;t96Pi6;89e=^!J}Jn1II`z?lqMEZx2RZm93bE~4nSXg@-D~-_CJ&yn;*q{"
    "?enT%|7a+AUxqGjOFr)_kvGM-8WP8X&!D?YbP<TDpz1=bqA{9p{}R~_x6Q&JGHbz+jr`Tp$h9EIc2xVHsA9fj#6k)EuFpv}1}xaL"
    "b-kH&ePz799}bmNB+H>&2QdfVreeI}Ts}I;)R1Kem!4^Wh3T0J*@;~BaK(>s#SnpE<brHjXPOvzDp@^&M3d2OChHu>^^_EYt_Uzz"
    "8Sys3LG84vvkn!6;{>$MyqP*{T5Fcjrb`M;E1lKooHEoX>SU4xYJ}_;$nY<ybPkQs&ItrmQj~>;Gg(E4kXBtLBDn{%Jz&N{&rUZE"
    "I{RSDIn8oy_NSs8td7s&0%;pu5L~pE$&5a->EVwJb-Fo5REPFbh1p3*DPc!h7Pf{GwT4J<FQfqrH4_>fl#q(E=3NiIM~1U<s@Zdp"
    "Vbq1%mvAwpIekgt2Rg>UNx0NhW7WxBU%xJl<E0ocko}XQZnSAzOOxj7c7`uHB551cYg7VOt5oVKzfeJ5hcA!jn?5Lf`}IHlkJ1Z("
    "yR8g-e!S1Ywwd4BgEf<=W2!@z6hmWtjx~w<z?RRDTeE4B`0F;oL~?OOE1P;-qapsxJ50pBReGBAsBQ~3exb0a_7QAhhldXkkVE=D"
    "1M0>Bq~9Q|Ioq<PUm>#Rzw6h(jYbAc&^wqoMWa7zKHy3aHmD_MXga9Q`@cAoM~R1rNf+Mo2vR0Q8fE7$8z**KtW%o%BWLJ$>PNl+"
    "TG(pI=+A)>1c&$j$jWAk&uP+CqnO4rKg&0mY~_N?+)_43P#wat1{Jw#xMAWQ&BRQsn_@!7vcNn8Bn*6(@ISM(7$j<Z#tN3)cocGR"
    "CQQ$H$n-&x2BePkK$G{+hcw}PY1lz(!p$$#WB^x2sze0UTX?mUT2jnpC^(t*65+xg@4o1K#DkQoMnOR(Tj)zcd&GWNMw8p~4<k6E"
    "<sda;5LQ9lNbRY+3o^4;LUXZ0^u!fZpzf3t$i9YG1hfU*8_8ZiQT-gci8;l&_`t!bC5jz?A22g;N@-uleJ4&-Bl<&nM5OUK3IN_}"
    "sd2Gm$Uz)5BqZ`G92=l(RK}=UVA%ZKv<9K~U)x44cn&xFUINvm7f$8caLYpeax8+TiO@=$e)JSjNHvKgrDXStrS-?|#{i5NJqQc^"
    "ME5}dAG(+nrA!Q}AJ`L07hon}dcL1(r9mFERcw-IYQM9wOZMVD2Ek>(>1$54kC!#5jkGjuEA|dil;Z;C-!##Kn3zfHxOuLlF8LtL"
    "%Ym2|+NY!Qg%J*9_%y^I;a})prQi714up4<<e9OnKce<`l9Al51PC~WOd6&oMPB4ye-cO-<7c|)^kxNhapTNOo+(98x?=g{a>j-7"
    "vdC+aCSn4)blAxFTyLQXf<G<@3GMp=I!QQAue7*fQ$R8z{NJM_oH5e<;eg|63bL`LZkgOdivZJC9LuOOAK0`I$EHoAlYXQBB<Vtz"
    "1zSb3$uX@H$s<N{M;EX^Mld(H4lIZuyniW{(qv=B<UUe0pYXFg`C0x8e+)eGrYQ<5v{75(=pPi!h9AWh*&=4xs01NC*+>US!VCtn"
    "fZ$=y2nsrN_EFPk&)+Pva?`r?6*h*v_n;V0xHd8nsm28ki<J554G(D|VZKHxMS9PtDT>Fdjc#J<NNRl2l8%_;AXf44nyH0^%;ro1"
    "Y=kF7njF`EqU7vR+P4s=zDOf!Ff<0SGvd2&VIePsD4E`RV$OQnZjf?2K8spiQ^>VJQMj#bdQUjOSO&@9oz8A*SZPTo!R}E5__3z;"
    "BU5+BUN_J8os+hS1cA6^fe+08iQO-ylrpP$*uLgoUUyH`bP-}34fi`1558>#>LU|?6Vq>S3_98)v7Rvx?wz41&ZnbZya_ZhkoU<~"
    "O|DBNv1~|}29pEeZ3d~TQ`0L3^hWe1p)!I@tV~&hR;+9m+u#F7sCP$qlN14fw?CFj49V&urVJ|dQ&1H|CNhgATEIe<j!_BK!PIL+"
    ">&MaE5{Dq_qo7~pGbj*|NFMPwr4Mp_H2@_jz%&}aUlh~dWY%nk$4}{|b2WU{U2&mTfTQ}M3KtW{GW^n}7_!akSo2c<4$3ZQT$G!+"
    "MJBOA@RM+8_Yy|38Wm?X7&yqkd0KMFlifz1*_0U0pe=g>q|G_FO<36=51VmO7SG=WC7RR;Ofk?Eg={6ydmqr-#*TT--GBGAKm*e+"
    "0wQ<S1`Qz#^^p%K@GqkysC)#Ed_y!=rvh&c@mWZyo@9weJt<&t;Rfh$qoS$}&t_AUlIu97mqB#`a!1*Mp>~*C!~X&a#c(+M2=(R&"
    "BQE@Tp!HVEYV>c!q8P|mt7NU@FrWCtp|e`}__sn%^Q-%GkeJ&1r9Tgco<&7%=Mb#UX)I_T6<n;3{x4;!_EP%b5!?=kL2_4BBF#sD"
    "{aI$fYmq=TgVMv;D#x-m;VkBs4XLX^wfP}oWkzJbE_!qL!loHM2xqGe);6<WEOIctP!yjvARER;M%Pf}_4^w6Q}@bV6dzGq+-QaS"
    "-8mA;6^$*Kb>oO<nqo6)b0OnlI!n>nYOS%9XYuip>@-6Y8EMf50(M#wTW96U<S1IU4k9=wk|xW*ZJexOS3pAC*Fz`bpiW5j1HK%y"
    "*7t%Upc$txe(jGg2(|+WUrK4UWoBXGxiCY3A7(Z94=TC&(7D5dRxsryWdJ1cXgDxvOeO~TNo>y5jIT2!<cpciAlB8iy5}U+-(}sH"
    ";>~fSsn29sI{$sgWt9GBaoFt5a>Ki_yX3D|LNTla5nvN@fYeFQU0ksU%u!ey`bO*4<ytH(B#_;j3>J#Bd3K?wveTkxyr!7_V2ZEV"
    "rEaM^Z_q=O5_mQjHe}=+rLw@@^9`r-h*^}B#89yK+bThC=FH2a$ORBUqAiPGD2^Ru4}#CXg(u1$kH1K8j=P5vE?fvwn*2fgU>*+3"
    "NcOx7pj`=*0}z_cW>@SNE?KfT*!xI-01=~=)sys9?WSPcgcCdKz~q9nl={j=xuSu9r<syqoWX3EdC;j<y(z!+F`8!|fBj<!9vZEs"
    "t}?V#3r8}L)Rdees51+8?o3x^Vt!8K%b8H7Ch-`6HU3_eQQe&-LdVK10J<fRtk@(#F9Gf@G6JvyZ=g=@$teCP#Y~0ZJ|y|V7jk}L"
    "(hdZ<59Po9amW83Ied{V1ML{3B<+h{y7$t8mb?zwTH4D?t$jzAC5pn%9EQ+#X#_VuRlC##Pp6h3)2d;UVluT%lzTUma76ar6$4cO"
    "3%0^oh1EkaDX9nB)Q3D8iQz#VVK^!`61*}Lgiq>L!=b2doXS5r%KHL_J_@C?4s=UVSbq|7jr#8y;cYYry8|<ka_ndj^>#7q6Vk>^"
    "ztacJ2EGcAkAL(S4})#SMS*uI0$1pgTf~`AVBJszgJ+{M^u4f*I+)no;1=FhvQ}95j#`5~fdD$_bYi8dHAZE*!`bcq4ww)E3~x&F"
    "jOLqZwG0(9lqk`>p0Ut^fsfQT4h?-Mkf{uD>tW`TUxy-C{2>H1#q8{#*g-Wl41xI$+0JW#Vx91GpdVls+?D|uFrQ_E=6~|V9v_v7"
    "+=C>!2B~{Th#LiFbPB3D@S~3Ur$!Re>>w*a>~{pJOajv34vXZ(^CG_<HfP3?isXni<04zicc4m6eW9Li0;#mwz<SUUJY&4_s&V`F"
    "e3i46Nv+i#*!tS@lz;WL4gU$RvRw{}4}n|=wZKFU1U`!gEG3LFYWi9Iz`i76sn9uJ36|cm!NV|-UkiD<35tqfV$jYP2?YPqrfH1Q"
    "76szT2MX9<v~1S#{9B~J@atduSoCs9);-(|Ddc{Va8W85XuKXb`J<g}KPilb$mt`SKlLudL`+=EJMXD6X-$H8w#AFCjD-4s)aD9-"
    "4NI>YM8;;=#LDX+KWjmlev)M<uSzW<e*kNQ^BAbr{VE9&2U2|~t};d^m4h@duP;Na%0{}3%HYKX8wWN{8B+W{Qvr&Wx@^=5@o_<*"
    "Q|0?iq>@z78GtBEK%kWmL%!gMbs9EJOT0HtI;5>XCDB!OM&3&1U}+Q-lbj71VJ%4;31-d8OXoo{v6(W>)iFmtMwMY&M&as^MyMey"
    "7}(I?nRer`a$hlZVHGp0PA=$FU#nq*+{x#2bRO3?B?MvmOw6&iN<mC%FIdiw4mrk%cQVy0iG;=Rp*|sxoD4%jZh@XZiKYSFjj$wr"
    "xq?==YOR``wNBRdVgI2JUxcVa>UHypLq}44H*h|whk#F~!Nti5EWVh9SteJ`m2*LQG@`xdKlJLW=+JsiDZ`vULP7%!sHynlR#N3t"
    "n1_Qbh+2~dG>{XdXiTEbf(M5|lRug7$(to)Z87^dI`}Yxe>%^U8@i(*?X$uss@bZQM2o*e9zeMo)b|ms(#rV*Fl!3GOKXWZ_fK_F"
    "Gr3osYVf3}V?S5Eg3r`HdVaXtG$yezKB%;9<toJ5>E^94#%v3@D^sqJ2eSVZYMaVBuPitF+GsaOtd^?{{?d>ITUNyEpW&{dZ(3W*"
    "7qOKp_rXeW#DPBMO*hIkvqyxCW(sBv=-lDdjTtc#1po(owSXmz6!<&&EZ;m_0*?QTwhcI@Xp_Y8N@4FhAKmtjO-&cAUZiS^#Cg(<"
    "OAbg)r-Rw`rVcMw)y81}ldCP>F~6YTRQ68I5KjF_*?NcK2wTYcL;ialwl41l=Br4Rko}S8h?Xy)bW=dMX-sy-W+}v9me_x4`Z5me"
    "%<Kh{Co$v5sm+M^=B&<YAa%u@bjk}k=Wz3}B^gFtopfC<958VXMeHPOJpJxbz&6SBg?o&v6Y&=!0X|QKivxUAJ4{`30bUTUZp%bJ"
    "DgQKXVfaL21&HwSvq{~RRg3cCTH}lxxq~npz|rrpL61LdE%^llIV)Ilr!70|T16uqd?3+8>rUi(*Ws~4OmTEcGvE6m#%I62y2J(!"
    "PA5;#R<Yk?trEK<q8yD7Za(cP7;$|%P(aG!cq!^nEc!YON{-jc&QXr2Z1TjC3Ze)oHxOoM?;8k{=yS1QCn|tiYczM&;c()$LhVmB"
    "v(+G-)LL~yPrEX-n_17!Vy8`fT(u5p%q=d%GDoU(Yp%8@4*ynGX#$kvI==6uc_@Tp-ld5YS*7KJbE0PT&QIaVdy+F2E{^6{I6)C8"
    "cP;Cntc#ziLKcJ$`=aa*A#dhb)9+2QnBcXmZ%wF}b=^1j7JiUROq)YVuYV!FEVUEp_?fVeiPm)Ox;l(DtS>1!rdq~Pc>F(Pe_Y6e"
    "4-GPi<@?<0V#;&~$sNiYO0G@zh_)t78x;EO2%n*+&xd=~ASF4{E1IU@2;sBbf##W;UUExGtUAN<oD!on(%JYEWmaJpqC9~ox{Si9"
    "`h>o?KX32AKKd^u*D_bom!Bmz6*K%#rD>l^3#8KDCYI0DVPdA8otS<%LhhQ#%9XwuEd{|cl}N4+-QQ8jhQV5d)YL++NexiOCKdSX"
    "y8@x}uwLdj0FF2|g+#)QL&Pa`6u}g<?j-;Acf<|#>d~Y8c{q$4=x6J4);kIPB8cAe*O6c8L)OD#LW}du?;fXd>uy5se%~nNb<mRn"
    "44q|o>6=PPAA;bMUEjC0za9?rrmMec^_M}bUn(&TzpaUK{fBtt_`|M0dklU1@C|s{Fupx3)@y|ZOl=Om?A$(FwS-n=4b!x=y%rZa"
    "x?zfOu@TNi7T5A`qF8ZJGnDyA^*wkH#UT$1H>yoVq7SFOAALNPXr4suMy_*U3>GLP2q8lfETOCyfuqn`okG1i9Jb#?#fCQ0r<#rw"
    "Nv7X0%t9yW4EbHoVk)7-F*@egnn@7520;wQwG;GuH??<D?8rjNPUwU62GS223O5L~5ULrIO%s>>njyGW!4PcaZLg+LkBLnfq}^Sx"
    "MU&Qu>%qTz8)?a6?B~E?QB*LT1>0x-E7}{H6xpLnaMxMGpI-$WVYkWkp$M$;6-N|A=$#U4ph9O7Fo4hE%Fd0i(Fz>1d_Y!`_T~!o"
    "qD?KcQqis%;#9b%npNScFMf62jTV2rNRX3Lx{<Xe5r=UY6;EhQcWdNrC-E`-2TqK7{yycv`K_|KAWFZ1PCwYnv<RKdLUP`bK1NpY"
    "Uq_$Esf8>0GYMUxb>ayNf_tzY_75MYedr8nItuG}*---9(*!lX9dZRKxKG7>^csVCpiH7`dXgS5Mu*#;=~>4lI=4rsz45tgMD$Sw"
    "<wewGCl}{e%KeKD93VRN{jRK6n1xX~DfF@uo>bO&=9@LmbvsW@-EXga`x`(XQtb%qVx%{Dx5Qor5AQQGKNgG{vtZ{r)jR&YvPnG-"
    "w%Y<60&67Azdm|w?25UKD`hGM!BJ4!ve{hWF~~Rfq^r44X;{dW-OH<qHx&BpQ0Cn1I03Kk9J-ahL}8>Nf`^7ibw|7_XQ>a&=T<(U"
    ")!aKR;^Xb9hN7vJ5QbDu$F@AySd$zE&l(<%?g|vgEdQ{GoHwdv%NC-1bC3SH(K*w2ldZg-QC?W1fL>M;O**TDygj;w?GQD%62pV3"
    "9nrBOV$U#Ci!$%gDsMtsV|WA^;uco9r4lco!h?;Vve15z<s>O6WK&X~E|K|U7Il+TTrul3^q(FTv7FXMK~;Hit>x^f$^^TsuasM)"
    "#UGJB%6wRAw!b-BqOmR?Oy*@)W?hOqThL0-t@BTMdLRfBQ0o5yPb={ikN?zrt29p_t1pBwuo8~7B{5bx9(89LpG=nium~a0q~A^!"
    "9MwKNe?ICsEM^=-o`f99HCWO9bsyeelbElA*~8(3hr2I_KzusMqi5aaEn9X}F|+Y0@kpb4AVpdQ$$B({Wg1X^V~?6EupQo8=Q9fU"
    "q0_1A8!!#l%5f3&!DJVQjW5vv?in!>{04a2HvkroXlWb=|2bGr*_DqYSEk5_MAsl$P<`t|0?DEeX%4hKDp#BQ2e;oL7$)BJl$VB1"
    "%-k)H8tpU`kKgze{+@6YA`|a8o&UDLXRp!+X1&^){xTMc^4sU8L-^E@gMn{PzU#viPY#dp*S|jMa`6BEU+Sj$^-p*%9(=a-4M32f"
    "uJR2v2b`Kfa74rI+XNkVU>%N2=YQIN<2S#}aaHd_OKOt;l>g>~_yNN(zkUwC{s;c&f42CmfBIYa*6}fM9`ucKpKoh34UdQa_y1k;"
    "j6eLJ|KOibG9`yX*z?3N&~tF^{)v{!Ow+Wx>@1J)HT9diHrFq7wUsQQqrusX-$!&W!?w7ZJ#TOO*;YCpE4mNwfJH~c6t<xTReoj}"
    "i;EC(sqP9i%HewuKpJpQL||ZttY-$G21~jQJThShR>^WxA@oYRyk#$`ywceG=v9kBYNIDIeuV82L)HLFf)$EYkz^qO&2)QJ5nEqo"
    "plVHdt8NTN<THb|H8VU_f3;vzxR3jbY<LE+9}`K!sz<$&s<1O7ToImYkr;G*p?!!yb*6$#_E`rXlzZ{vU}~uUn`j=E7NvCrc?0;G"
    "H_FGZpwlwO)z%OTB&e|*ka5~{97<Ji`gM$knV6REZsZwVGjq)(PlFJDIGMo(n)BC|SFf{&m2JhoUm!TPCj9A-5>u+d9PK!muCiqJ"
    "O<e^k@E{lnM;?l~HBXXF(-@MMfK{~aPD2Kg$N{hby<woFW^n~eq`%JU{0V?%BW9uuQfUkg_R4ImSOECZziNt+t{?=PhInGhlvL+E"
    "M5G7pSb3(J1l83!g}Qsi1lmWNpB&4A6^TX;-sLhbTC2+;u0xZVR&@Fah$ml&aQ@<S`E^(m5ROWNNLVbxu9yZ<-~I&iAl2cdh6XAE"
    "y?Xx;8jXmgClv6*&rl3tZzj17%rYOo{d+5=d<)spAB*ICn2THoS-n&0>>%H%=x{-;f~t6@GZi~txGi&wc=12w)WABRn0?T`ohsA<"
    "N)I2-ct9*T#zC_$JuYj!ShqTbE$LVU+g7I@2r=1rjX*XNTjP15^{AF{A3mpU$P7`GFqpw*TrhAz_0ZXmS`@iQ^z&+|`iGG7CouhL"
    "<A)q+vBVO5ih{H_W#BHkYK-nft-fD|@9N@?Os{-m6-<iVMV!dOP>hJG2(oRstQmdrkD`_Hc|VEG$-s_B^P&8*7F@>spQRhcMoxJ4"
    "=~9+x{-SV1LK`K!GN0@J00zc{R8bTaO8Z~JL3*p{86WxssF(OAWv2V^M~M6CgRFSN0-Q#oCPWv@&kC(adTvaUb*bbyibeb=LVz_-"
    "%G?OFot_XPIc3_J&*LAT0VvRz3Wh%wnY7`R8KfGUc;OLOGnMs$0G)<zm<Mea4M<$FEs2U^Gf4fgf%KSUXm2Y)liK5~Per`%I1@mW"
    "@lUH}DU61}%8T_8a$zOP5QaF#8b^y69bd{+1;?-(C+`zL$Ff93I~tP^zRy(A2ujGnlhB0T2hS@ee+GQUV4$)OAy{lN(LtmVqa2Je"
    "4qcNx=$rEVPJPnlBh4}w-M}6p28~FUe0C0dgA!pcr*rl@7;w>8*C~1DW%^4ZrUwtVmn`iKBDZv*wRP_gdGKHTmnUc1`H_(DaKi(j"
    "QYNCrSYcq7eGKfOFvs_cxEyvT{)J%nY^7Kfh*hL<aZ`e?3*l$Kl52_&Ym4!LDeB}?^kF5AXCn&)sDoAnS2Do7>AQcy;~I+iSiz&x"
    "hpb&&8r&XfPRFCb@y~{)-c8LlcmX^P<1I`vR&z|q?h71V{U%KzA3wCV0I4KP227E>Q3wO{wX;mAcqB@PFqgo<MBsA30g@_lM`!|f"
    "swue6hTh!8(nXVVo?P0E^=%D89u)p-{T{qtncpEMT!v4~oqC(%4(RP{1*|AsYN2m%?6y@3bCUngT^`D8DrvMkX^Z1SNrg-w)XzVS"
    "0<3YVeiVSz_=lC+0G3)AqirN1!6t3<DK2cjvO4M%a0R{!q{8~494O$)evG3x^;s6xB7g^3wZQuR;Y^^B#x*YFJw9wK0Zx!RW3q7="
    "iZsajaiX-LYhcq_9&((z!v2!|jOWFMdv^i6akB>PxmLv}lyWUQTWrZ6z%P~|I9L)qa~kIJWSxv8o<Hj!g-PgR9OqLn0ZcjJ#^C*@"
    ";E%=v!e=9jUHtOEczzkfMLX#wqCB1o!^D%U3|kQ)R(*nWypCe;;o6ATRwoU&KW)dbzZVYFI@1d`A~FNsY^idc*tYM(F*|ZM6Sa^&"
    "OVmb9g^LwXt>_4_L>!;d<Mhv}=!3U4(fT4mET)DgdzeL=kp$9{_EwST-y{s9_OdkLD#~P}2#4v4qn8Hh{4AK5s@ef!19%I*$4ac#"
    "T8m$FyJV+<b)IaVC6KNf#Ir$L_=K_MaB(>frzM=u*a#@!{7ojrdJ#u<nuIiio{creaKL@2G=PTPipuM*24JFcu`X;crDQF04-waq"
    "@ixv&N36DN+Cl69`9W~x3Xqa#qPokfLLtdwJIVCsf+9`c4L!Fn%tePyb4RWSNcEs+LZn$1wU7P5W!)pCKUleHfF`o#M!c1X{T*U~"
    "n`~{~H?sAS#K1^_gK6i3mkpnk1~wrSw2L#gwBVg7H!f=pIe=BN8#aWLT|2F=oKR7M5GfDNh<Q_5EY0eS9aF!1a{~e|2!FE>5e6JT"
    "0QQ>Quw(FxBvMS)Ld)qZ_gyxl{u-u+1a4Goi4uv~hWNcL>}(W#oafvJSK!kJ*n%95`e87c+5Bsf$>5!#Czc~*--$K$cSJmZKMNrW"
    "%Z4uHS2Rk_$Dy+}B?_X3P~yhm0)BrBGfo+|pl^?d(ivrqbsi9YYn-#(d@=ZVs75DD8d}3OCP$gOq7b|5<u}Oa{E3T)pb8l8AM^W}"
    "%XXwZ9YaR;E;ytwjU1rWv-N^u>&X;O=P0&-$O!~O_Bca;-UgfTRBK|i4mOTrV?gE1h2q1$fCaW5Q``}=Fj(kFlBu48ujU4)w7+-@"
    "Yi{80`0NbuJ$liP66=ID4D-<pz!pLsvoV6%8Cp-YUDqhWuO8k}PX?y0x5Xs951G0lNpE4Ajud?01PMdu(RIlGh5!Ll@bZysfV3@+"
    "f!b#XYTRO=?T-q)`dT?VARfz8?STSe13y(r9X!9gc2HVW=wdRC%Ikxv>%xPJD{fM2r2tsFBjTv{XEIPn9HaY}(YTo;a!ndppCmeE"
    "sYT)NsX69ABph@GPtA?FcfHnBaieuK7T}`AM{bW&cf#j=r2z~OV3GBRu!))Mj2?nWc$$y--xcEKSh=1lNj(~hjq}1@*%3&>c>h}y"
    "<Jbmy9~BsB%k8sC_#ARW<e*e}!KPLinU12$3|7bjRA9)?h2{NmX&;5g!wiq0>D8CR@h3LUaX}|@Wc<g_m@J8!XX@4UOsh|(sCXYH"
    "9Q73eR`19<-20GlK+qL;<GEdtOZCjEg$hzcDxlJbJm{m)f<$IK-2IYxrzF49yN2T()FS9mU2r(LNnNrD4&}k0T)m=_i7<99qWOcP"
    "0iW*p0t~{rzV4m6`Wmz(^t>EU(b-hg)(chVEld<LfgF2?W~g7YezNKm;!T~M2VTO>Ke{Kj*Hh@*X&Ow{OUgkMVMU%-R!Ul?l@&kF"
    "*sH{$%^$`NN=~#nMfLl9sza(WnM?xz#(x}U8_(4Qf3F9t8fN}$O*W&+v9K*!1S=sR#RsN|*u#A->SRchmB8Qvk-+rw2v<u)T|Te}"
    "th_go4kRQGzq3gfFa?FXc+HRoU=YBY|ADL^7BMy_hW{Rz;HO3UHY}l;X81*l*}=P|OB5I>3nX<PdLo2Z|EDlu<I)qOj}%O8#mgYP"
    "oUd_rvS&{1$WGA71|4iZ^Z8mi|KUE9myr|5GVEE+9D(ro!G8a_;73C$c0-Dm@q15(yz_e<hny13m{f)md|_yXM$8zpB2YXqu;9ci"
    "p_7X$Hq6haQ2&Rta}`!aTB|MlQ&{}0&jU(|y?tt*v=WQ8w#Jd&%3~E|d1__#IJM>%A9Mb|EQL>z$08=*TIyH4Jrmw~nP%&1^XJQ7"
    "A^^bH!DNBo{ORU@^A9*DL{k#V9VceVN{pnc?Z62DaUY?v!^sDbenqSzUpz6QV#(8mRK#Q=IttDq_`2BC1x^&bs#%8_QY)?7yoJR0"
    "TzwRHa%y_N7j_tAfA2Dq`9(>AM|yPOySNg-A17?3pqd=^{tvL!aZ37#Vdq`XOq~oTxi3Z~w^7(EjZ7bGkQm#Y;JMmW@_pn%*Q-CO"
    "@J3YONX%^^6BT%7jKvbfdtkS;P^W)nqk}+zh7G{JcCq>8pEY<;>{g<&r?vnPjS1mzxbm-dixwm<=yg<F-tU5-*baCMWdP#@#=)Jc"
    "X;`H=iUAR|p{qooM#4&XCPxyp4+?k1VO(5&?}dnqtY?<=8^KWAJ9A^V!nhzj&I(9Orz>-A(bR+na)@x&kYk!dH5?yW05&$9JJ2I!"
    "ZYbZ*hp<Zs%+R(%!HI^{olKmS`GHjDq&-|m@_HzjEIvxEj71?jlQ}aj<m(7U3h3DwdRQamkGMI@jUB!6D)thOL=(#Ci_H$<A6H=|"
    "b+*^Gr-1uUWixi6t<bSVgX(C0(ohMjt(6`|#}&aT^|hgJ1U=z3V%rvo$r(6NV5uv%I^HV8$e^s@G)qy%-E+1E`_syb3^?eZD`=B<"
    "1^+nh^NZucS`ESyHY6*h09|m16SM{3A5dAd7~dk0PnZmb33l2uF&bT<84-<!Gr<0HMVt9%P^(ho{}Cb>LywX9um9fr8~gSD`G29L"
    ")3;y$tE3jk;lkPOI1U?xP)u+i*9o8`VZx~00#ITGRQwHaaRU*KjS!2Ugb}WX!<FAsFo7aioQg(ag{%UM0OTX6%#~A0;mszo4+-xX"
    "+D-o!NzNVbx+eJhX3`=_w#h@H+UZ?Lw91z?iDsxYgus_}5nP;PpP24yVPg!Qk#mhGENOT0j$br<{dav7oa3br>B<;Hdan?Gd>+C("
    "AQ#DSr{hny`ne=Ni3i7MFJDmGs97R5eFDY<#0k+xc*<GOWQFueO!52Ty)KeJq<zo+7pAd971rW8h$BUWWFOpL6J1eYCz0JW`#<6c"
    "gp^sf8o>!s?>-be2YSm^s{v9-OH0;`X!78<7Z*O?&Yyh1+%FI#$yx5CP~z~1)V)eFNphrDbK}|dz|pT`%M5kg@Imj4GBJfF|DMdL"
    "i`rEXT8)AG7OiqJDzw;X<+qu?uN$ZS8;wwY?MeEBBsvt=zGOF#Od&ZRp&J6W>8!@3v4f*s%_{S|LiE?v7xonTz%ZK!c55x>G)n35"
    "r~@hN0-b02$Wy)Yj^gON^oO8hd4`rvSSy5-Vb0#0r?Cud%}gPk3_5ZAsJX2*p6hnvg=ThB4<xdIt0P(*!Dl|@O9vlNAE5ipJ3q9j"
    "t%bEPo9E0f3!`i%)yShJMCHR{abxlQKm?%l)J%RlrgLgu^|#T{^xm<{g#S4)^}(O;s_?gl703l)1;PlhDV$~vCGyo$;`j?hFOaF8"
    "_zN|bMvd6~XThAO8pvaxXQ%cPtR3)UKF5;~rK70J$cxpbk|>1h4Z2>Y@oPH$bhD*KuMogDyXuz1F1A~JSbmamQD3+}=sG4bwwr5}"
    "wNurQF{hk$N%&kN(u`4tU;RjQA3_m|U2z%fFiv<eGe~=K-LEreT|}}p`YOykGEJ-blw?pdR>P?B2!Dx(n9Iu$y$bpqzPsM!b!9f|"
    "t1q@UviE_BXUaIvZvh(U=I_rh?lZp;&nC&`+SyYtFc0@RCP6%lF}3UP+pr%TnQAon&j&`gEuXaTp&b*(j-~-u$t^L58YVDJzt_cN"
    "U9#uk!{d#nm+w@4IpmLOM5Uhmc_le|ULQ8>F3OG%<3`^Qy)HfiFeQ<(leZ6CY)zeLKC4dT^Q^-q`Q@HJ6r1efh5!Gk?d0=oi%Ah)"
    "4!o22L@<AHy}svCRQ^Aofjf4mMg2*OfgQmM1u00@&mIpgG@mxNe(}Sm><J$#^dJ3K;ab%W=B~iqQ*{s`Ax~y}!!!7zBR6Lz`XmY#"
    "zv@4oD&kLjH_qe}YI^M9?Y`l4Qln=i*@RbE&rko`=dhoLab!Mkl4s;?ah0IhW78Tsg(O=E5Ny>vut;uax+}`g8Gev(xtP$5`Hq)O"
    "GZvVa9846$<o$q_=IBqW!|}0V=Xd%x_SJiO=ZOVxcw{10F9qt+fey3hm5~-b9TDCBz}q^JLzeqOZ09yeyI+i&Nqy1~5_;1-)`015"
    ">T<$6XM6WgYJhVv=<~}_b;B^|MrNm_g+=;7fh)+(<SP=Y@8l6lHbc0Ge0bLa^s%ouXHvm@W~deQAd%w78Z~Y$MD_Af=2CZ@(c3V("
    "0|_?+zM8Iql&q*PCON@yoN-pj`6|EpHq${%%eLISPMm!-V<tnNW{m#T{`zOR#TgSlZQ!{>=re0Y(YL6lf}}sZs$4){rVQrT!mFl1"
    "vBL}qB;Y4TQK@#QfAYL?^r$JIStFeATKqCk$KCwIagk6xK@U&I#Yme3JVNH6n3!Jpk2oYR&J2G~2te7$M>Ri_Gl$Dh_SqHD-`xF<"
    "H|MuUGdymGljx3GSSK=f{odu1YVaKJnYRUMGidJW2{JrCCHP`8zBv9K56*P!cwj0h^@<$11sG(f=qLY|o5BeSieLZS?Std5|2>Y("
    "W}X82T(44QO=q6_KCx(*z6ga*Z(<HbZ5ipTjwWViryDmZR2bfXW&IP?Zf9;5`Cxj$f6-7Rd#Y7U_|WkVnUN!?@JF=xkpFb`Tqwh2"
    "m$>EyS;~^*hu-EOcm93g<_fhOJtV9H{oqgmb0xMHhbs)(rU{hTibJm8Tjk3|G$I!?V0`t3b_EuCWN{q}M&2uHFHYcU=pkf7iBmzL"
    "U)toz0v;>-?&m8A%LOv|(#Togh&Cf?*-5i14Yt*{ud4CIhlBzM_PE~(&uW>}{a*2aZpsGr5onZrvKI1jxNLwq+~6a~PQ_oPa{4gX"
    "m+!R;b_Ky+R?w%mg|w0vbz`p8&SEb*(?W@L0Lt$>SsA0G*?gjD42-v!a3)k_eVaDsX6}phyn-JAYc*y#EWa{3hqdc=`48xKNI8U~"
    "ZI+p6ssK`Q-CS$Cpp{w^IR$fZjXB7-<Rn}}xw;Jykc3d7d02WT$>N;XCMTUwRYIXT8i>NMyj}b&JfYwrJv}j%9Ck=h()XoLp@Q)b"
    "?&bb!-yH5}3SiM7Wg3gkjpFJ*?_D0BshK)L-~a%89HG0FVM^s<k6h?(8r>Q1oH@u*w*4Dhi|hwp03U%bOdoik{)mhP;ftvjHTfQ7"
    "m*gtqead+M-Fp$0`>KWu+xIij5y^?`<B#dExs@sJKD^!OR0#3i_NB{|_2}b(roI1$!}%^r9ui_-HScj+XJxR4x%#W+*UbBC^a19="
    "3^N$yLCZ&8i5OPX11+cR0tW5{LIkebS8gzWpy$XRW&sGy@5fl<VENOOXGjWx87eh=vU2okswBQ>_FR7k88|SiL1S7T)`d8tflUxv"
    "E0a)^gnhBV=z0Inm@AZDAV(R`2kN2U+22Cu8Z{b`xd0so3uFVnQ$6ik74zQk2H+zABI-pM3j+QK(H$X@61&+$yjiO8;*L+MBag!k"
    "t%FpNOp>6%7UEK<hZw($;0hSH4&cf#(Lsl@W$K2}*AffkIL#&;{sJla*EP2W-FpBYZ(Q>C`$T*miE#J<*cdGa6NP8$Zso|I5XS^s"
    "IMHm!M_X87z=x%!k7n<1+@g20bDwyz^Mjg*95{P|VPri$lZV3L0UB)Yrv5HUhWJ=)Dv|1lSsS|8b?BbmUW7OIq&|dy%Bqdr=CVH*"
    "Zb9b($VD>pHW0g6q>aW?^*M8)x4VHT(B$&jvM{>uowc>7c{ux`@<G*0%#9zR(}gpF^bVwWV{PHMB^cif?$UQO>YceW)+YGD0XicD"
    "?(4EZR%J(71aJ5G#Aoa%%}5N6RGk=uR?SJW8NeO=`hOvLU+%mf*rblk>T!SqcCvA+ug0y$f3`gRA3VNA4_~+D=&?}m1#D45rgw6f"
    "{?`tUikKI4usKiH5nW5WJ)5peJqvk)12dx(1(j`pdrU{?p3dZ*Glbw2xJeQHdJ3>YiZ6u*n96TTpCe(r`Ko>MAvBX^f7qi?Bj$l1"
    "LqO$oOmHc#3h*|XIkU}p2D8}isPhZ&i5%kC15B%ymRvt_Lja#`=q)*nrf1NqH^|OMX#&ZSYP;z@puvkCiP~VfF}q<&S4;kvjaAB7"
    "0l=FHEaL)WE~;h)3Le<IqQFv1iOc!BhEURTBE+ObFVc*Fjslo73m7HjKs7m^#ZI&3IKP<*OU{fZPRn=mhi)fe{7D~{{D(;m!_^mY"
    "oj7Y3q%KGO1*)Nw=*_UWAA(=gsZGu@-B~4^XvQwG@+NThYO-+|l&H?rPFXp<JJ)O!8wgw3>?eId=bSxYfA&)d-i_9;|3JahYUB$%"
    "7-cS3WtC1#hFTNt4Ql~E)RxG6fqbJe;mXY+a@W<d^)E;Bwv>ls4J2rNcpF$oo*-d%`t_foTJ``O+_jW|8YPZ5jH54Tq52(MLyh4C"
    "_!!Llh&@>Z-KY#;MG(2WVV3ktNT=VH|MH2RUq`y4%%%w_Y&9@4XjY!Uey+_3s2zghUx8!*ZoVLU(i+kKV2*Oa!YJC?^gpspgpI%y"
    "mx+~xyaXB0YzOTLfTi#4;rmRVK<Ae*IuKatr^$UW(mh4TI1R<|RfD`WxxTm@Mm^n$NV$}zT!nd;#mPfLY6bPD3t}0uK4G~~pmq;F"
    "N?jt0q%+oEbW)Px1QETy*115pX6XbO3Us(qO@2)*=m%7&`*DIy$k{&s<s<#-u7;LsHds8R=?!r3hM9M;@(_P+)=LeQfK(|Jbx_$>"
    "!9@Uzq!?Gegr%3BLTDLv2!x11bVN_(i%ym9<c!}j$6pk#R8mTN9Y}nli;Nu%MTP%?S@BCoEGv}y^_9KZz*ySE#<xnP6A%8W=^XD("
    "4{TBuRpLwp0I%@2!PQYhs#2sn!Eht7mSbN^<CU)jclyW^VJSMNu?8{%anKj&3;~_Xfk80@!PQg|7)2#X&nofm4tsNlqbOU#gmDn>"
    "fBu70fBDo^VcJq2b|xT4_Cx?_0LhFkYeJcDG=pwT^$Lz<?@~kOjC~|jAfs3_ts_#?=Os+^9XhFiNFkdECUw!V`Z&DTHh;a#y!q8q"
    "+&qkqi;%cd?z5qI(3mRdJ6966I#CKhZ*FE5A&mxquC^SoE)e`Gq^8ZzEBaq_7FePeNNAF>nlnT`XQiAbU}|DZ89xgdIJpggK3W$h"
    "_&bb+)LE-YjTUCdxLD4Nr9|R|Dpf%5PEu<~(z|glNkT#y+-*Y4G&$4|iA~Qi@A|I53W#;bmfIh}nlS5wBgs=rs-QE%S!nO{2RH%Y"
    "8f07bJO%*$CN=vmqE*f3iAKzkoB;nllHe>VqH{&TnwDCT8|0-$EyscQ#Ni_-bzl+BkYFPs4At%(F@a>Wsb<O13wADxP6}x*jTD|Z"
    "#_xatMVz^YcpkC@OAZvW6Wjkf%h`><$rn>@iqRyPVY0JAv_X*=JUGV@hKPs4hlgEV1iMaYx~0GV9~_^MWud^RuNZC)?)GTFc6GnW"
    "oOF+N0DAygl<Sy>Jf!|-dYP2w!3&lN(N|rAjsq@fJHN@1xq#GDMd9dUeYZJVVb3(8CfK&PkH{Od#b?Do7RtXuhmwJ3Y=R6f=hYUY"
    "$I#0{dLuGmEtx&2RS0Vsie=@OaA_g@J-Q`z<W!h-f!Q&bFbVC25XG5NJ_%oK1Y5!G>Y`W!QK)nu=k8AR*-+%?&cijCbc^1f1Tg2w"
    "#YMP&RLJ$%04ikXjx_#KeDJ^Owh&kT>L`Ij<xL_g;eY)uz&`ub_$)MM3GnRu#Z0}R1&60FbTVS=hmM)owH~kN7|<UU41|gMG#gs^"
    "m*;)CT&<Z(31KXrnw%7d3;$=N50)?i<>%kx!tO~bEjGO2mfVs$keZ-hhUkit*XQ?ye`HXFp?D3Tx5MpLU+K8Y^EH!s9H+UR6J}v_"
    "#=-R;b(2wQq1X<(jr>$PROH~llu8Pw0BB5t!Agdn9;(rP!W0upfMTC(KU}TkJQDQbDIsvWQHb7a|0|5;ZsfPKz!EZQ=xZ~bo82ck"
    "x<00D0yllJ!q+r~hZ>zFWLw0i)UtO@h#Ik^G@c0r6VY0o@L7Xp6H%ar4N5J19K(n_g}{;!Y9=tY1*-(gi%?G?CR1j?XE20t51&$2"
    "63(90U<1%7!N&OSTyRbHJAuzcuIT?j{L+sFCkcMu$l(m_n7Y&#dN3iT)RR3>V@VTAUXWGX2aG@77Ly}?y?+q#@>h5G%OAFWA^hnJ"
    "-hc6b!BxrOcM$ojWdOFzr83i2%KD3cRlVAy*{4c@`jADharl_~S_f@FZUEYPhg=s-k=GoJSpXp_{ufWr@MAQz9?jx<fV(OoMhO$?"
    "6R5seYL2~=ll98b0_Gm!sfp-HM|(E1ql-BZqYLJ_!X45nyG#Q9Aon$se}jYRk5#qw7HGU8Bj_Y*Bj9oJQU2+_%^sgW(^?~Z!4@+O"
    "Qw*C8K${5G3{XQM!ek)<p;{MnAu-jH49HlC%=v>f*aFGFM16t)w54sTZUM*M-myN|=bh=n8f|k;8n7_kDkd35du4}#CVf|!)uc7;"
    "LjAgg&j=MnDhbl)fj$CBeQCrut*tcLIvX7`EK!P_gioL&<T{EKcf>w+myx~&i=DHi8$l?9B^IuZXj}gvIJ-TmUFJV*AuJW9UB_Sl"
    "tCf4#&jdo=$hYv1=zKaEEL^1l@`5%IaYGue>UTse)@cmp!^VaQnxPZFSWS#tEQQslKE}4V)sjn=Tp9;%Cb!Z(Bx!&uY9KQl&DN}v"
    "DR{>QT7mnL?qhI>%zIitCLE~rvM6Unx=L1@tnEX30UWlw6n!utFJB<rRLCvsM@^?rcwB#%o~>XRKxx6#8zVNc^PqOZE0{DrEQiii"
    "{t5f**#ODhJCHLVfhE}wq{w77`M*6A&C!edHZTOEy<XKpB_g9I(iRi^YJ1)LXRGlUlp&LyE$vL%SqXdHzGxyBk79;&6}4dmY*1$P"
    "EKsccfIh3bRnji1Sy-AiKxY)pr-=;*&W=vtlsWg|Ef}^sU%=FC&au5y>pw>K?&|}Fm7fc0Bl%kS@&fO-_Swa1J*j1i13#2YI1Ar="
    "L^O7)-yo8GplHTGK3i^h{(^9RGmi=02Cj_$ru<NnR7Z7o3g)?_Vo+G;ozK3WRMGg1cc5Q;4EtuLX%dPWkt|c7JYy<N`{59M-i$$w"
    "H1zBM0m0n)%`em5C;zd3clsDQWZ|rB2O(GKV?)y@2#T$iYT~#yxoNOr)l^+dr$Zd>PN`6cc!p1?IR9&)jligtz)1p+8Oh4AR%dIj"
    "26P!~e?HIt>|!s*@Ail5-4rF}2|oAdbXPzGre?mwo(}ssGWIBxGmMb&@mFH9W`Ki(&w?fh6M?01lqbG66wbf03(2cWjHb5)skash"
    "pOKQ05Rt8kqkEyo4|PMZ8Y7Z^I(%_y)YY*k!jtLyB>r(!s)jVRS&==s3Xn`=`cbzgGL=HkzAI#@bf>-o)E!NfGGiiZnEb}<<<vne"
    "Mb7byn~3u4MopNZXiTu!IiGmURTA`}(3OHzJGEx8r1r;H%YumR>HFr^OmI|CLAc9N)*!8do3b8Uqaf*Ewyna^NM28H{T5Q~2^~~!"
    "tv@|_aw4aInTKF8rPLe+nGyozgL&HBWQwniyzTDj%^dL%1bDyt2vnNHP{|0b)K+RmQFHW8j2&v&DR?jriZGLG(t!pT=2*+m#)DHQ"
    "eh%1xp3=$-vhwpR_SRCo#MBr>PqQ(s|31L-Le@mB?UVymsNh|wd&!kc!oaW`@=w#EDQIEq<UZs|Nq;ie#}Nmj!x6QwAoP4bG|%|;"
    "{|{T9Dlc$Et<T@Yf$zkD1chG-?hZ!tG0k0+k<<-7(vJ<T%rFrG{9`A;8_dFAzheK<?M^xP8fE&D&1kJM_hyO#Q4QB5hqBLFx%bB^"
    "W+T+H0b$BiJA-BSq^5}^wO6962IYbxPEhj?2iL;BdSmc+swKRP8~HZ~rV`vY6hm+p$v_Jj&|xoGQYG15dr}1Sl05?%Dc&uU$UX?u"
    "KrU`(E~nvB*-o|eHfXkfJBGVhp*$Rj!J-9E4ii92zejpC1co?S;I&MMaA31ndJA}D=?Xyt&;R)+x<V0%kx$etF?2;jQaA>dcm1=W"
    "w-b!)`lzIT!AU`Vq_UutzWRsYzZQgcVXDGDYc2m4|MNTr(;r0@5~q*i$sc9$>z8sPX}V`onj9!-Y;6G=w}VC4RBeJ+@+o91tJ&~8"
    "IZYy*%$e2X&X;*(faMS8FYmic{*d9rchW?C+Ch!>xzK~UL=f}3x4{%eJO$YeFZ1DOhqIus1tp`5CrwsSvn~T;dZx(VDC&@Zi_|ui"
    "!j07b#?5g8jIU}~E}~eXtI^l8CnJLZ(QIIN%0H452cWafJwjjWplO)@BS)Nwdwk9CSN%Zd+J#~P+1J%@Y*LKoHB`i6K)4GMJor<-"
    "Xh#H-qXFU!*RbMm#TD;Z7Q~0&N?4tmt(jx%HXThW_^fgxkPMuNK87LLlSt&9AcN<O_~fYI1b~nf<23Z-a*}pUtE(g^APzw|zeL|R"
    "yDxa#RZ&wz0p**Mv1ZMCww((u#!t8^G$4GTz&JxO21j1l5g?ri&PI*!Ue??6Gl_?wlzEnW(FLv<K+=T-YX=q=ynV@CoBF?8Xdq`H"
    "A%&cLn@p>VHW~hC$QC`ioR%m+$M`+;S%+p1{%qDcdQWW-3kxACuj-pW|8~F@c=yr3PGYS|Mo0T3c;f*OAuH$OPaohA9oS%A1k^J2"
    "Vk?c)f+Q9da-ce754g$&B^P5?Mm|$6JGD!TS%hEc1X;w(qP7>v4;rHZH_d|aPaM<C-ZmoC2b;u_<E=zcNb;MoQB2(mMIXLc$dk)$"
    "mR**jlo1@(BHl_%cc5M<%T5w>c<&~z$w4*~yh4?o#xEOgCz0m_!he9w)d6D1ox)t3#uw8>NqE75t6|vVjYOjQX}bXn=tGVZT#D(+"
    "h$^c{Dzk7~sTdk5@4&?7f+JMd?#8Gp(>FEH*kc?VC8x(Y3^zf6ke+a&k=`p@<BI<Myy=*x*bm2dD`YmWi!hc)<XVtfeI%rEW<Zpt"
    "3S`X6`}&Uep%3Mtq+8~l;FiiWdUjx>H?I<S=P!qYVKXJOli*3rhDe^4v|La|hirshgEAhEDfb=eO>#m+?pglkm#e4}wl^&wnf6jl"
    "i-I;tx;GYhPN`%L0xpG!>^wS$^)8Y<W)uxOqd~t~)HU`NBp$T#;>gWvbgNwvo{orn<sj8`RRN%sS`-%ijn*q+IU}VuuxX6VldQdp"
    "J+`uQgrjk_VM{%cf3~#{SyaAj%S8H=cSr;v|C%W^{iKa|Jh_vsBH+$C(bz!13-m#x0hDvsN`M3T!bibm8$&UikCM8DoH~Y7nf`YT"
    "=+m^c5b75>OjkJRzUjI|76hXX(k7O8XNDw!sHzc9koT;>C(`Gb%6qwBo{W!p0N?Rg;9um%m*FaQGQOSfxC}m~p|w%ii7ARa9`Zv6"
    "RbLK8MOC7lOaD9iDkl4YNu<PCIT&5Y<?SU>Gs={iHbx8wD@Q9&8EZjxVKI>f_BlpkSzyG?N6R#{G|ixB-I%<gv%%v-=M-py_)U7K"
    "I=Um#_T=T8EzT1?W9y%U7<t%$eT9aaUKYs2hV?pg@MD<nAg1S6+Unj1KBapx?u=WRFk-cW^(Kz{+M7mBP9Y`k2*hsKCQJ4rks4LR"
    "0TqFbUJwU1?=a3jz}-k>J+0z9$W#kIGn6L6iqwm$D}&#oYfF@q{N$<~xOzql55askrs)#2@W#@gDA3LhtoM%{jzB28NHnbQ(dbP2"
    "T)q-rK~6ps^R{VnPH_Z0Ic~P0bv^`1NQ?c>(ca>KgLy$<roXDJdhxwYWi%wD;sI>MmQzqIfYi}V1d_TB{7G|7s--t<zDTl&yz_`@"
    ">S$ypgL3~e@$aMcgf6D4kC;%`wHC^3M0JQ=VgH&L_K&)F`dvUjgF~1dpgTlvKt&=y2bKk7D>&RCaDw@?hMu}b*CKvc<&vCP%AL^)"
    "VIw%w0I*alE)^|q?OlqS5(DvEFuP!1P`-9g+-?rN#Klyia6$gZ(uVyqw#8nl&@{mowkYC42Yx)&B<<tD`g3M$K-WO!wRiMVY5T@)"
    "g6%f)_4f>c08bhXYIv=Fb~(|?`3625n=W8!w`{)G8R$Qo%)a_?9tSI2S=I4j+hF=f?H9x#L2!Sx;Jyod?&Q>9$5&sOrv%1_Q<f}I"
    "d3)p+K0`hN0UNM(_-OsBAjV-dg}-KHYc_Mxf@Qt1;9@Eyz>PC)2Z^L(G=$IpC`cx?YPcYK(uU($MEn}qeUQZAKL&<=1anZaS+Fc1"
    "{ux~SSteyo&MGKcimPEaK7m(<kqRGnviJvUoUTYm=d+@5mRZ3;l>HF``N!zs`z}4doN&wUoSu%1FBWbg#YtK!mIK5u`vrjjdp%pJ"
    "$?~M;QK?P@UIx2J!IG0(u=&En(GI}TzY=k9M|Tb>j?`dA{4j>GY7%TbYMze104756qo^sm2b?oyZi7f1b_-LFg_~bPs)ospL<Cz{"
    "lK?544WBH|R7$4IS_lYj<77RT3~B(w>cw!V4zTCWi`dr)6xD+w-t0Cy@hnY!Few@C6MtC<^D6;6@02-08V_RxRV@-A_VH~V>u_ul"
    "j1Wx{lRV<;$KnS-Sv9lI9+>BarX|!%<Lbn+dUE#x=`)m^7mu!$w@!(6n*>aN1w!`?-U}oTq8o}i+Yk(NYKdQ)u6RJiUn+W})Xl<2"
    "-t2<6r6!zLia4z#Uj@^<3}xi>>{k$OGT1kLqW84fxZ{|{iB{>Hx6I1k3-k-PIi?_Uy)paoVkq2TUg-k7-q4V^+dvb|JK-GUdBI4O"
    "-WNi=Xg42cpLZwE5w71-(#exx=AGzqT@fv|1<yh-H<J=#W*Pxz;(6QvaVNlkW;wC!d$LmTH0)=r9hy%r8ptueBAgVyI%QkLpP|H?"
    "zfrnjY$f88-BwAzt6IoF6(MjKRX8)V%~l&@%Ajc~1O&e}9SL25J1*ry)i}D;fq~{1C8V`7>P%t`MM?|;Jr0T}>1p`~RnikVHB6My"
    "$Sxx-VXsW6D?;#t;dDNbRSwGXh`B?~+gJB6*1fMqFM2~Q;koFxXwZA=C61qyrf=17f47R*8Y%c&YIG!ll688=?^vZAmLu=X$4mcD"
    "e+qjF+vGQvom$q}%IakzpFmDJ#Lk>3SKb^>GA*^(g!$`rbO9Z7UoceLR8JWqDUtf_%#3#58x8D};Ox0@W&Rj~cQxi9V-oiaNqve%"
    "98AE17sLbliaf}b<J-a8nC8RAZDi~+hbdcpR)Dw3j%WmOf~6q4nw*6=VBs{Hub=*t3Jae(B>E=7+#%EYg3(B^3HAVdTn^)Opp=p7"
    "T|o(DmQWH`K0!*{M&GBs2>y?ydqktT)0Nd12oO%D-gM7+)b1+sBqIwt&vf(cxa}6=VZH}fX*P`P2-ir(e#)%9KYh9lK;}kkDJdyP"
    "j2qMl0V08bqED3(bp2hHFJvpVs~9IH$~mL%dw^4sekh^F+uV%YD4MK}4o(@CB7n8I=7sE+g4lRx-rksyax3a0RURK$G}9(P73wj+"
    "wKtuN#xE|Ay~1l)MQTau!uwuG<}T)=t?`shnXEI9VtHMp5Bg>%=~5;ymx;TbIad%5%_M{mk%Fd3gGuH+u&(gmeM7EkXpL_ZBR9A7"
    ";2|`<YiUg+SUe7fi_N+!&ID*5rrLcQ(3taPsk(gEGS+;wo~pvw$3R9Y*E?~01R^gLCk>>GHU@nuYQ7~Qi;G~9*h&HxcMvKKp)T*y"
    "OCY0NoJr)&?8dT~Xozt)XijgfS;{5NbcSP|e-DW_jOYE!HPITv%$elAFkfjL6B@3;ErLCDko)J>L8VeLZ~Hx|&6)iBgCTF*(=1}J"
    "46<dGz%~6ysO_`dwRmm;wRB<?MI{B5gvp5s|CvG(qI8_)19Q^<8LjQ1RI6x*cj4gQQJ11E{Ov<C+~Pi{aY<=1f^2bUbEZixV`dF_"
    "8}gWhp&x}sj+06H`0D&nb9M;Ej0_-;l>xnAjF~p*N5bT0aslNhE3MJQ#02{y3j{W=C1LlOz#VlVLN<lnY6G<fgNczfG5500!Nh#f"
    "7P#4pS$<sQ&csvB$UYo94)jko7zMHOKxFmF5mr72eCe<=$p-J?!mhK_Dq}_}K}ptru&0~N#SIA#6g$k76p1f;&Sy6Tct><?TiS))"
    "0C@!+uXu0pJ_D%E-$emqKYxX8wTANy5ETs8p(&iHbf|yQykpT(OSL+1{2}`{iclkCRkaod<Iv~B1uYneAunUkV@M5HN!XWm{QFz+"
    "6%(Gg*l9%i?vE=K`0_#Li89QB2u-tb)Qi@bYneX>5KK@t@U^<f;rs}Qv@@qi4-W6~3Sm#}=;+us{IXUZeA7Y;)*+L05ANdKR5rU0"
    "2$TyUY2>gC;@TMfBIIVr&L8g;%_<Yst%S-uT{=2RKurUzgxAGvLw2XwlWpJ*8uj7`gft`=8134ic+e(0Mg$NA2?>47FaU$^=v+CX"
    "v?G<G$4Hw}Vxx;bHMq~FcK$Y>>gFKx9!G+9kEXjw2r+~wEKTuWDvfmGHnJ%O&c{<u!#CEQwal-}%{Nf4ayUHh0hnom(a?)V>*fZO"
    "I5xtOXw65(mjL*WI6eoHg~PGl2euJ&SdGR^s=@qpoI6OgPw>q;LP0?-<kLBtt(T$j8A9O_1@zJYFLw06@N;V9Tq%p7Bu%Y184BY("
    "-j9roLqR^%FcQ9l@%1Pf+Dq6g#x~udlgxD;V%Pl~EW-%82LZ1QtgpYsmW!xN6O7%V!G<xwu(Ke%eUbn;ah81%s_re9m1bwhghdG#"
    "oAyv9spXKjIMW5qCt4)J>Zu<Ve{86o|BbjYa~l$TzzJt*DuQ^E=<r}df?B#p=0a|iuLV!5#Kf0Cf4MW27WM~c8AV}Do{3^l>gXUN"
    "ovC<?t;ItG1eoGh%h9yI%B%E60OTYe&e_0H!5J@&tZbUr`XWJQkv=H~^ez!yo)$<&5*tZ`J!AY1ywweDLU!bQPDA<(giqj+R-4dl"
    "Vmu@B<{a6df((gp8LaVgA7anaCT%q=8|6_QpeRzS;ue?(XMUka>-)B?h@rA2MYIz&=abMaL~duCx>gvuz`)rUa?zxg-4!B=&xV9d"
    "gwbJJL}iIk!y^G@z(#UPL(B`_)s>YaWk+<#Q8qP)^i7K@^~4k4jOJ`-Olo!*{!p<B<5ZB9SoER804hKJOm3!6Q!q>|K+EETBYV}{"
    "a^PD-t_SZG8`#jW<VPeF(#C0S<d}iyc&ce1do~MCblS>@YT$qGGpY>@y#~ng@CA>A=)TJ2q~)S=wVbiI@~9Np|7|7K*0z3Km|GA<"
    "2zwc3=hD+*<ZkyJD?>4IKvGVD9oq+mZiiFa=8IRU;+4`v@rj*}=4T-gaCN1VGah4QuTiK?K=Pn~J`-2#g7zP-?4&`U|HKXlO{rD^"
    "Yv9>%w$KV8edau`2~;RH*OPw%0f#I`kZM)$%t4xoC3sFebUGQhA~Cbx$j*>4(;&+uX|i2Mxv}JCE<Hwc|BF^Nko;^eupWOiVVg!0"
    "rL*50MCU@%^iThGjx4?ak2wDNACWjygO+jSoM0$o4`!r*0_7SA1ac-42LY-Xv{b(Ze5NM+yZUsaBvT@%GL24UXtoYxFzmxmTnXWB"
    "Y<4^e=bp{zc6<aeBpX2vwB~k@2u+tZ*~(e-2)UU0@?b(a2>1g|CgG@ZsvawyQJEHnkLYVgVn&W9T~p^;IvBxB1k(ir)q--4uFfVy"
    "4cMCvY$vWpdWjeTnTc5#)U%T$G1EbHPfKOjG1)jToRN>g`4j0lb(I*J*?OTcz?tAdzc^Z18Tx{7R0uZH2<uHp5dvx;<7su^mh?$b"
    "gb=xpSxiNLP)65z#3IKcK)3H2%(vZMbGm7Z!gg%0(sq&7d@9vpnr1_877M;EMUXxI`ZxdHsl<h`PPmYRkzN6RN<RS;jJ_LJJ81n`"
    "6`2<nEjFKw@Q&=L^|g}Es1dw<wj(ZvG!d6cUFsh)oEQURf|v`ZL2tk?B+`00R>9SwR|A|AADV*txBc0vesjf*q8((Ws}4>fd*;gk"
    "A~y&X5B9RbVL;jEv{{KCA(TdjZEc2gx-;=i)?tYp;!G{#vKDa;XVoktC_eT6E@o&tG|~1-g1PdplS$baMh6|8Wh4bg14l6}645FL"
    "1tf5XAC*IZU8aC_m+M$(rUk(C(Xt6`X&I1?0sov*VDWf&rd)z@%{=RmrYb&=Esgt{WQ=#@o_&Pn$8>>NO)%u8VZ4DbPR14bz(WmO"
    "x1FKeDX`uE07UVCob{pVQf*O5^dpmi3Y;O_e^3p<mq~TwR$?)UiUeQ|Wq4}*sl&Gqi<%|z-@5HFt|Qhv4}z-63dy0QH8CIH&T{@p"
    "m@AshRbpj3b}cnj(CdTNj^?ZPf^cf!(~{uQm_V~$%0<IXNnc|9UbR<Yy4`-E{)71afJP5Wv2Xw9KOPQ0h>yMoE%IPgj`Ve5GX(hU"
    "f8HU_d1!=$#x^R&aVI0Fr;s>^`0647p5wOe6x~isDLtpoM+^)D(WWwm{YDnCX$hXnz%$YR?VUi0U;h=*p82p7y4%obiRo}Xim`c7"
    "wo`u@6RAD$`&cl&ruGF6E>_znw<yy&lVYBzm6Sf&vGX6rl>e^7r<S`zGl@Yo19cCRv-(LTE2QT%gN3-z-I5SY;U}qC57Mb-et?G2"
    "@j(gfSM6uEYeq>)&zfh>634lie5y6qqdtyLJ|0vEc_48_XWf)7UUDtYTG+Li0^9@O4my7NWYqFSUnw{?t00s9vFqB|T8pl<G@NJB"
    "hVsnXpnUSJtXUu<D19Ey|JcuixL~r03kt;M^EM3;o&o!iNZx%@<<nGq6TBDN7Ce0a;mZt?3cj+X-B}phYL#hB%U)&xkmyZ=s%uzs"
    "bs0_l2~iMz74=XsQ2W81Y=d>{@&+J^Tq1-=qUKx*o5Ez9qXnglm*I6(lDSqvz5I)4y?~kQB)*4%^E(zr5X&4l_kd$zbeyJ+JFgku"
    "%?(|RZIXqN`$FIV;H)2N+&)+{!TuNqIKDJGepC*CFdI)ekWq;+h5#m>4dtEbrL(le%#kv|XsQU=O5z)`tgCgT?*fkdAnF&ne~_j9"
    "t3(>>v5h07UMvX0rH8RGiOkxLJs+osah_nxfW|CTsQtQa*@V@Q^fM?Y9IwcOeGyH~{`a7!FXc>FeWlO_#K8qnA<kaHgbFHb!H)#d"
    "7<Pd)2n+pQ@;fB9buyXqyxDsGq&Bb+q@Zwe3I_H12GVJIFxgf_wg>xA>OPHi$7ZtInHRpPd*vS+Dc2+X{ZIh-r;n1DV)v+00Lgj}"
    "no<oejP-#@pK%h)8Ki_Bm?_}NVv5V}UVV`Nuh4C4$;-KzK8}c{#!Bh8_4x&i>NXUoK+ngLlkKBfo!(;%X_ed6^df>PMZEjg=Mo|W"
    "VCN_C8#ru6VYtm#c4~z1Z3u#AE6Hn7aW#3FQ#=sO1b)oEe!QjVbOxYavNp4h=5m;KzY&g6JCcF|7>kPi22Nv@Y2CsI0FlEFW|MeF"
    "{)4~!yOFB(zf8fXolc>~*R(FF@aA!@NE@mTn>%LX&KE`pAgX5cG2|}^Dg`4k3}J>Jbh&~-+Ucr}OVLja+Mhr)2MwcLEnyGj=_o6W"
    "xkR@=RtacJP2A%^o$qri+B-{N9wkykbttH)q5S8xQw!rUjAb?w*J4f)2?#mshIgP5z^a7^cF8@c6ln2LuKO)O?_2f9zi*F>WCDP8"
    "1w|&;P4*J<849ddUJ?#}1OW5*o5D5qHKpNuDkhKOzN&?*lE$w)Ngp4VFl|DH{EqPTp~~y{ENBP=rdsrbxqjtr5&nhAFV3~>6+J}S"
    "qis0KSzKCDN+1}wF^ekf#MAI0fif0MN7rdwOdi$|sOC9L>Vb2}cdWpCRYw_>kRzb$V$d5GwN<UAh)53U>U4p|WlkG0>7WhoJrVjj"
    "hvhUaDlmSD;Y1`(N)r#ltu%)ht>lD=fbDgsO%Hce3gL$1xi<Qdlu=$cIl#grqbC;ENy-ovxfQ=*CAswFROQUdfwfswtlk~K2x)5X"
    "N|aw8v(oKO1A{9IAc*EsSJP<@g2tQdSEx-CL*=A(#<?H_KOf;q&yh)^$L|xX)wt|FOXBYbbXja#oGi=HFn0ePxcP*N&oo1%LZ2qC"
    "Hu*g+lAez8ctliGFMYh@d(l9fBRQ+~bkT+}kqslR1Vfvt;SKqna2Z+8l1Tr8=OAO2_W~U>nBi&pJb>T!*9M+u)LY)C9zHCU7;CIN"
    "cWyl8?yt-V=t*xfOMpBPJx03j)ouD{&|m#J%m-pTZ5ir10i$-7F6y{2=2MhS$*KU}@h3*Tn<+BQkONi$dX&ka9UuxS-CFQuB5G7r"
    "WIPS>yOsK@=)C!7d+2y(>!9W!eRI;8AaJ{5dbcQ}a9&@DDit;gW2P_1%b)uW7H2@516tI14CvXQ)d<rVV$zIL#HK&x%#dAlGQNQz"
    "tHjB7c|^cvZMdslSd&TE_etLZ(;sFQK95PDF?v=<#MeCiJcWZA0Kt45rkB&&9)qTsl&qTc=#+75eRJ~njZTbMP|?7v5<v&uszEgH"
    "{rl#TcqLtNrbQVc@3yN!S8iMT1-FNKBFDA;^~K=|x%gDY<_B6%>gtF!h!dka1lio=n+(2a=q$77`Jlz&fA{k%2RK`GqPrdYjFlP6"
    "g|T_bmC_#Yi~OCw1at7J3T;!QnhcZ>Y%-^X%^xHz?nYT590_`;<@E_W@~8b$2~<dnME-q{Ui4dFZN30*)B?V*YMF`nIXVu`kwqCX"
    "AgbJJ9F@;D%fZv%9)l5SQ~7wd5`li%_6{-Yyh^(i5)`MIy#l!RF);3;;-o-HD_j)oqXtDMIGZF^Z`Oo3(zpcYY#(HxSDnkyBS`PX"
    "bRnk+%YjB6x~e3)?=9S|R#lq*Jbn@}(Wms(Pex%L^sX!8#UJG!Ods%_cDX|4z1=2^NwgS<;sr<34IOWZ33y0bM&_|PR<K?slH>Mz"
    "(X}~4P|2b~>VN1JvzjE^0~b{Q0wxt0wfEhT=-=#2r$LqwEfZbz(;6aAXJ^RMjQJhGdSr6$Sd_I{;66<7;7lK_g6P>Z5BjtuAY&x_"
    "#~3YJ*>A0bTwo(>9AqGtqk6!LJ&w`F;TEcZJ-WSo!Mj7~LG}r+b6tW2pU*WYXkXEp4(WCoD>8pYyw^Xb!`B2kL>hJKsP*g`n_`z7"
    "!Ms{b`pkW&X3y8a`5#5mf8c-F_iiISa5GZ$_uxaR<krhqr^BlVWT(;}3;t*SdR528xVsEUcD(jiCk9LKzo@PAu`zkQfAuWgvZ65P"
    "F#vOEGB^9?k#*E!UUN7z%agZLYdabkfDy9fNi-JWEQ1-|Y9vP;S^CtnL~<k(%{wu9oVueSr06`@<IgO;5Dm=k>+zcvMOY^I->3F0"
    "6PvJOj_{{}k8#^ElDjP_w-SPY%Q2M8!InI2i%(HdzSPOHn61kkdN9n@fSuk$EI{o&8)E|h-_l;0;Hl(oM_{2=5zsq6-Oy_wSCRt#"
    "@NUUQAkGQ5dK?V?2R1CfZxX%JV7HAxC--)^P|MPEEK<{@%Q0}DD9%l?&TxT*&v$?0!51K9Hy)eh$}&?ZD`M;i7w-&1#CbB-2ELi1"
    "@ggR!RAN)&Su^v5{76VX*)fS}wU2CE&=*!YyAap9FRPg$uI9P5cPhbwfIP1uv<lIbtt?h|EDR0<Lujcn;3i~D<}TWOlXaNIoe(I("
    "0C)uS1iv2r_9lKPu|<CveY<cXcQH5xl#Fl~Yl3T<z~J!?do-*#C@UiLWgz3UF(Cj7hNW{O9bkVg&>F)p|6CkJj|_u|PnI{WuZkhg"
    "NVK61NEdkUB&H&^b1DU~txb$k>0i$IH?f;@m%t<mYFmCmTrmzh>CEt_yNTl@!H3~RAICo*w38`dhryZp*Z3kQQKQ`d*suTOD;u0c"
    "68SKQ2F{YwbyD#4UkXB6KS1F3FX9CLn#AT_YJdk0{|-BW3cr}#^GYWwmY@BjdK4HK@yaRuJ3w)f=9j<zZT|Idhaf<$iXIVg4Q*q>"
    "KP6g|!m1X7eri17;%iHI$@8SuxGG;OlaCtp*vaYi8S>q#0u_Cd2J|Pe%K%R;oqZt;oOT}Krx1W;PKLRn6DpCjz_CZef%(2bdlVBM"
    "0%UJw4vdR5!4<QLGF6#+7O-8=9_l;F@Vy1+4jAX@vb>{z1C9lx9WNGVs8oPG!uci5*HR>uee%^=hlyptvJxUsEI<IU^0283(+EMs"
    "mxvxZ5Xdn*XJNDwbbS2vk3w=sJ_w*Sf_*|X8X4HQLVIPpQ71FwghS;EM|3r5R(M2?!oC~wi65u?$Z5MRI+I$94D{4~=JUeuW2m}A"
    "<DE1DYz%@-FmMs)wIDyJM#w+>kAf=+zZ7YF7k~ixBU8Qv3A^ehIC6D`Qg0dKImxiHyF_N9zugCb<D+0dRKJ!R??iA*ZW>k?_0myJ"
    "LiB2aK`}$7-|jb*QT9^J%T?_p{^yLWl!$-~sTJ}{(hk*rkT%T}Wwd;xU`Rn|z)b;WDGat|;{+c{Et*>KBTRQeBI|_dsG*R~Q1j=O"
    "3>lt>2qQF}h@XNm3Ap(qfH$W#PABUf2q_|vEMDPxwQ_!1;`qc@kywfC@N=<yP%o3tqv>O+gY1q}E5NzPN15nQd86b4X3Gjqgewf*"
    "Gr@W&@hA)lR^H80UbJvR%aq_Jiu-UWLptP1Xa$pZTCcp<4$8~JJ5fNGAWICr`B6|Fq`vYBR28!mSxfQ^ydlZXA|URK4se(nSTN`n"
    "4|Fd(zDxBuxCWRQ4@Gb9^7*t}@ud|@J?i7ymx!Cs%Jua;L74j2KPI8>5II4tG9w(($4tV*$>z^*86*|?<V#A7xlablLZ^xSu~GUI"
    "jx6FcE$X4>OY&oBl6QC$WwG+{R>KF@AV*mmH6`f-1SPz?RYtw4%d3L*B08&uKbNQ^@!g!P*lTqtUO=}o<lH-gSB?Z<)PJ_JlQZqQ"
    "GBKJG6#DF;W~iWYM_91H9eC=KG1$pft*tdbnj>i*Wr--8RCJf6#X9_B7T9BGgO)OdIM-T(M{04Y<ft@eL7HQTwg#+Z4&NC!N9HuM"
    "$u{?t2LQp22AR#!br8UyjB*#5I%7~D@M+K`B)1p=(o6=@YE4B2twQt}XPhs>!5II|jO@FdoD#a06CTcEDZN79gjg<;n2e}LADDD{"
    "_%h#->vL?P=JUmoDC++}n&PXmYYwMMGnksT^lmQh>}L$*n)-D5LNX=_6T)#%_$F)_cpyi5yQwNlHJK8m^;8h42tFKl-(9zU*5;FP"
    "V3B|gd<AQP$*5>RPHM(UK=7~`ODYtjh0l}*%5D#UwZ099@5A8_AohzNdcD-32qw&-DwUKoPu%ZziVl#tK>uSy;4@XMq3h3+`h;NV"
    "4u6)2xPQ=?Vq7)R5uo8pa(Xvt{hqN?DffjLnQ7S<U`6>_1wnG=Fk0D=L|Td0K&1q9&o|1ynipU%V%wz<<!X*EY96F7-kZZCEe|Lo"
    "ORIv@M3Wks+~)F3OC(-imlDx1SB^}_keKir_*KhN)DNk0EM3sv?S}}?HFFh$(*_zMkUREb8_xp`{Ua_{rW7RL;B4sU8WQ+aJC2a<"
    "2{XozB*#pF9H21UV7fp1*f*}>CHuET_{q+%Dt6~I_kHI9x*BMX>17YcauyZG+4T!@M^Mwy=Q0b`R-)*2^oNJu@gP3a1>FV{0U3ef"
    "8Bj#7gZbqS27N-G<#>?=7{Qx0g`HNyEHK+<mn!#pH&igOZ#7Mm35ZY-pct|EZR^WI)iea-_1dZlvyp8el1IGEW(omiFbb5l#$i_?"
    "jrWQ>sM~i*XOUixMJ84fJ^rj0mP=HEo%g%~3IdLBWwLLOQ&M9rgXR;9dFrz3#WkCdoOR|&){o~08?1;34|*==v#kE688mpZloI~z"
    "bcp1B<ZWyxJ|e3|j$uDpix%(98aJquzgB;4-reTIUV_@Yq5O&PS>u>!(X25W9zg@2(}d7l08t35MK*ZCYgCNNz%`y8u;I+{z&P=f"
    "hpDeY@QtSh?o%3q=2WPJqOfW_5%UXj#YcZNfAq=Q2Om5d^m^V*3Xnpg&O``H&K<}ro542j7lw>7$uYeW9>`)C7`e40HJ&nC#J-)_"
    "%J9EACy|eiaW`hDBR$%AuB-X(J_yo~0S_p#^dS5Fx@DCHdOTc|2h50NYUDT#t!0tXQo-a|7<|%KW3Ijv3jGGW_&ha`Mn3vtA3Zr!"
    "+C^&{OU{~+t?VW)tIbvL<0i3d^16ijpu<9=7$<q9qZ?Ek`DKc63r#1wx@{QC{0?585}}2$C&71!1{|gO=zDkw%-GPB+3@Zt2q#*1"
    "U%?<1z!2I2qqPNt10C3Hz68Vb(Rd7tMgDep4KK=u4~ScF>A%e%Ae+=|d1VA37*fIi=Vu~zM;r86aSofLf7-O}5FMz>01Fu{KP|}S"
    "fCf|c6va-8Xvl8nx%S^bNttdyU_=}Y4~~M+oEizB0UCnR68z#e4J}&C*e?S}i(i0w8yK%F7XN#nIK>G5rqYirx<en=7|#<=XsXI2"
    "q=b{}08^ZFKM|0=Md*(9ugD!a(}?c%snCIwEsBAT^~HGLhAT*k?Ak20Ai6jb-(|9C4AAY4OT2+BgUM-Pv2dU-^`l+F&?0T+;22wB"
    "KEe4&P7zEtncjYw_>5-yf&3IKjJzS!ih4cjR7+9hla){xz!9aC=&j2(X;OTZPn1C!D8YrJ3f2a4!N7zP1_bC8{SDL*lmynD$Woph"
    "E{P7=Ctsd;M%%a;c_A<Zi-TtzBL&A#HY^%8m0&5T!38n-e8Ij9nF4Fy7v>7kAaf(rB;=-w697YqniwK`;2D`$!a?1aK1_UeA{`sJ"
    "G?(=JOvL5YXW-7n4CkP04<naDwBrK^3x2Xl;nl<L*g~eV`q^sD#A?liKb`D;I$94%tXZ5%GAV6a(bJgnP&dR_ITwi!nfx{Fi6K++"
    "V$^KpNE(nx^<^sL1kn7=n1p=dcg?vWOYQ4q|BpWNFrV2IX(*s#f-FPNK*H(RhY;cl3VO)*6Ki<p1T!LOXC3kVQ62t-iwwrVE{KG}"
    "W9ttfJgZ?I^w<9mfA{aPKCgpM6aMi3rRL`!D-4d+T!3woUw_GF442Rt&OhIGM-2aY5TkjKf1j49vndYRn77rmMy9{<NiGeultX0X"
    "ZF(8Mzo2EX^#udgY+GpUoy{71fPT@P`{1uG^^?3QW;J1~)}1+{fRytGr-`RkhixXK#EG&(NIy#OK8Ta71T`CJP(I4GYvx<9?hEi6"
    "B6kbYhVXSF>h&tq@(6ZgzV~JOo~H=7HgO0-?$V`i46KAK64{rzOcD2Dy123bw1s8Z9CCs~?4|7S)H-Hvnt<x|6r?-^$PP-Fa2&}Q"
    "w}v}R82r+FW4U#H4ur##KJ?~H;~c`%X{Z@6{q2kAUcrzfi%&%+WRoPGJW;(p<#5;@Hn-v8-V^`qC}4DSJzXP4xw5hI{$?=~ojtSp"
    "TL{~&`)hc&_n})cEA&r<K!;DPK{SXy)stnRH5cJ5g2#IV=4E^St4@P3B~JN8DBU^fX$gEWHmP6J?h;tx>cqo5(6s^~;^@XvOFKI{"
    "a`a}<m}(Y^NjZS}ao|q{*xBsiOqY3{UbXr{p$jYvQhPSb-Pd)cMfHlmT$usz$|UEGTE*z+6}abVi6d4C!D^Ghpa@{VjMhj?EM<L}"
    "($mKHGd!$biY9FB&Z0uBdra?u1buWDzv+PdyxnA~Tj)dmk++PCDANEjJd4=Np_V2Z09RG!(!Eokz{$NPw3l&gJ~?-f2daUr0}P-p"
    "S(0;<plr^5u_GR2kk7jaAl3py)Z#JVBjk4wOW<j!raW(|f-qDjS4aq#q7><ewzzVrCqHk$lxpHFki3!3-IkL^9)=rng8hkr2+mGD"
    "2G?XZ!c}WRomN69dHW>>5CQ==BP0O!gZK&JmJxj#+Wtkbq>TGCYKQxK&z>`oGQ@+jhRR)Ja8W%7qS=h2gZ0Yze)epCQ3y03A?w;q"
    "b9;PBsgr9kwJY@2wMLzPR^3YKP3F(3dx2RiF@PJ=)~30)n>x8_OTfx~d>w{|F@p&hN6b-JOH%lOMgZZn1Ah)q3F@~U7pOj=!reQs"
    "&o4K6T>YhOm?%t_F(VirGwFk_ojB36#6P6>wrL}Jg<}N61xhdq4U5KCEs3pH76c49w2U5bH02LB&}jtP7HFd79|L{@^e6OvlsB>e"
    "u(srXo(A~ZR1EBA$p$d}y$lzDOkh{YUU<Y~WEe`lXn!jkL<W!sN;8bvn6n&*+bd+PF}&*E0$+(#yvmtzO}@ZzK>xfT?cb6DZHt{="
    "sAAzmb4vt+GFndhTCEmmJM8!*L?^tSYMq_*noQr$q@Qyllfu{eY*rj@1d`hx;C{Y<7=^oeFX&b8UmX7Ggo8haCJmEAOLb0;o*jID"
    "Zv;Ql;+pR=2kGSHRT6?f8(qY|RKVj;0~IOo?qdQa=Q?}KV8Q^Ods}y|rQ}T|d(w&wLMigsz8CDI&aY=iKH=Y;WQwOkMEszN65q}@"
    "U#0&X)lMbaj+z#C|8I*EU?C`caf{xGtkiJcG)O+$!(Jm3O~@~Y*P{sKfscEe0sY1nqWk;=td-+1o+8TZ5;U$=sOOiXkR5~O9)^7t"
    "o8FmZ@2c6VHe3k%N+<T`Fx_Vd07|!~Q5oIXN1+Kdgy-2}IA(=@<FHZ<oz)YamdI#Ga`=$>lL)hwoRHZA5IH6)0c55G1xOGIvI3C>"
    "kZhCg#OyRp#py{A6oJ!_L#HGvsmf28wah$p1ZQ#)h7df}7RpmGx!n20<0aB_$p=W8_(V8&8QKa&iK4zo+l{2>VC$Hgy~ee%?!XRf"
    "y#<6k=<U2>Nawz8{;n4GaoTU%eh*;ug(C&UG&=%moBg@8Ev7(uB(|<o4t^X5VIslC@@MMdCpotM127dw+G&yeCl~fi4EsXsp!UVL"
    "kJ5j&`KxMvnbGbGr+lqMDe`_)uAv?z+6?7ktNM`j!v4hKfMDEAwuGZTEmIYB4NeaT9Yzc|kLfQQfLR7{`<<eH_`u1(AHd^bxS~0{"
    "XhMps)PDWTj8`v84_dZ&05L$bdr~^@^B{!kK1XPImTu|Sv6c&yikJHucxgc>?=Gzby7|p77fQWC$&z(n{{daC-MKHj;q$s<(8OoZ"
    "y6|DsSL%dc=79JfMuN9G!p`d-g#pijI{yLYB^1_2=MyAzSgYTQiK(=IQ}F5TmN7srj~AgWkrBMtvM&Inrf!D0kc(^!{W|_4l3#R7"
    "&txP*5UQZqJv+PpJD{KThAEGawgqiBrQ8TTwLLKVSTGNn1U>d2xVdoo2V*-JLW{dybT~}BY0N6_>mZB|R=<A)mk%Tm0D#qO8r8%W"
    ";PV|A40fk8_34SsPX#cgpwpIMUc=>0!O=?&V<Qn`G`JIGgr87RcVP?|X>wop-eI`pSzY3bjTRY1(2hsxF1tCXeS$D4?}6XyZ4{-j"
    "L!_nP7lXD}dhltECT+r@B`^OjMUv}a0ujvga*l<*Pqt|zzI7a26WE*A0=r#c<;pC4%veaIJFD*Fl^cv+JxpKI-2j!$9z!dOZWO1%"
    "V!kd+v^`t8B={r}{w_KRB-Cz+nMcMfbmM%`A_I@<jZ&X5Y3Kq9{LY;8I^f&~=_6+dMwwa#k<Wdldb12Al{b3KBfrONz_>nv)z}vR"
    "dr<A?CFq{zu6L}Y!94OPC(}Y&A!T@0`QC{@v2ak6l9II?)aXF4ia3#wI8#lP+<O}#3h7!)zZ%}z+Z8hw)zn<;MI)K$?9U`C;2~iZ"
    "7;Z6(Xyh7d86%jE0{Dn47nQgXWw*AjTG&ZuB%Nf(2MQ~hG6$i7q&kx(@CY3~xGEP|jUx!?$EDDiPLwdLSI#Pkx=fovZEZV#&*OFi"
    "53-Y?yA`#^@XuSWlK)K`YPHrvdO<zMZo^d_9SU@jCdEcpJD6OpUv-y}!Q6J__y0@RyKOm+ZP{U9k|5)fc~0vSL12?a5Wq&^!U)8h"
    "tsl{`q~R{L`ax=2qlc_vJ*4{8L%-lZ@tSk44KlLI52sF5W(0}L-fOSRyxjGrpM4YZkFr;9A)+5UVM--y4`0HmSVY6xUHcq=kCv?{"
    "{0q@?*%Q&?qsvv>j-r|)9&Fud)C5R;jaJLtCsH$vWH=h6C^nzrSr8$t=RT;Fgs;XGj159KvLlPwn32EQDfPbD|I7bcyt7D(fZdd0"
    "BZMVcehCQC$($rl*>wDjP2|KNmmi;li6*oM4o-84L+|D@qUv&ff&%A5kjH$Xag%fyd+9<z6sd`2EHRn?UT?n7t_E6B49!DZVsIs)"
    "VI_>cCOtGovlT`nC<aM{nd7Hs(mL!Nk6Q61xj5+zZafJ_(U0EtiI$1zreG{euZR}dxydbYMQ(#JP9a7!K7ib9wt@$G03ree8qT19"
    "@PSs<B*{FWUhib}oC53@x6~8ZTGJ3U19_907&nbmp&w`O<DEMdiixdb+JcRVqpUhiR;k!g+#iQ4|2Ax7M<gZEf#dSTX`{~A^guZv"
    "t)(RVS6capo=X<yY12R}06H~YzeM#1#>U#iVKa3Ia&MY@9uhZgFL!ypv-~ZJI8fGMQ%&Obg@=*>N7vPP!aG`h0DammE}g!kCK`{9"
    "^}ryz6+%bZ0Y}@*3UcUHwM~xp=<E)+@XVDgaU4C5X_R{e7Ma8JUn}elE9{lnRt11{S{ZrQV&XSmM_v8R?_C$J7?y`Q&$BCF9{l9M"
    "bG7JAr}7fu^_NEandr`cM{bZ=@%Z%HED9;wnKxSf!L<nkar6u8B*e<MDrY~?tBPUqs{4Qs*iTNO8aVo-DhnHKRQ`_x%ov{R^q=8_"
    "3PlOdE^2B5>`o`2^r8ap%8T6-uvd8dJQXcRblFAyyf=Eo^1xO>-h$CQLIt|}D5F1!F)LSL$2-kITm@T&z)6#R^z$E@Rq!W+QqLAg"
    "swa^J4}cR98h1-bOR(F`N`PlWcAe24l040#4ufrLl&Y{2i)k4l<;i~OigGMsuMvsI!imSx3g+y2{6Zts&-Up3S=xi7KxzfgUY`m$"
    "fcH7vbx;7-BQT^)fq@TWikHyaBSP;@GMzI}XU9a0D#ajVm#mRR4|BMte!D6n2#Jv_<wO(4WL#AHgu`<Oh?QUGLsr+xQ4%XpI*GFL"
    "x;KdsB+DU|VI&6d#KFKDd-z(keWFyu^#1%sL4ZNUDiXVx@9V^1HI5sSbK^OrS^oV<^q3~0hmLz0Gwzd^_mYtf43fa{Z4Nj3k3z?F"
    "<cjO)HRtlpSR#rz?vyDdW9%<cJeciss|jLFS>CbWpkaHNH1g|&ls<bLrl}{|f~XY%x*5(SQSEsgSrtg>m(a33%6_;Yy+bu&!5(II"
    "nfVKx?@Y3GNkgE0U{@4>$}$+7qR`lG1=PUJU&CrAACo&CQyXB_BT_TXh-sB}jAOaFS-I@TjVOR1OV@hEtR))yuGg}YL|Ji{ZDz#4"
    "1Q#*t5554q>H@?9`f5sdu<M@NnWo9X4=klBJ`G6|-;#ho=}U?ly&7ZesR2ul5-z!sUkV-*mcR`K@Dq$UL=d&D$%9s1Kco-OP(s^P"
    "RNGP_fEFqFVW*;{$uoX~`5X`23#|?bF|fr0#onhr&P`NCI}36PIk;L72pkG`hfXp#Ybmc*%=cT^BdlM6#&fqC<{{$0jA;{e@3A?3"
    "nPw;@5cLZu_UL|*j`iPBg7>{1B@7j!)ti^l5<&SoV$8HpM5Y7S81)!idO|eybV(av4>X5x0Z>!r%>RWf`GRcu!_vC|G09A?MU(xo"
    "r}pA!yZxXV>qrRy)X)6R*7`Bt3+X54+Oj9e<ZBA9?YQ^R=;oekJ!lO89m7$OKh0QMngHSKk=-fkHr!R%F40j8>(atGGo${o)!c3T"
    ")zR<=79Kq4kY1-MpMLd1GaepZwHs>4DKvA93_2j<B2oXYh6gwpq^0&GUg8&KpPiRMdWGJ;+le++O0b+W@F3y0&Se}aAvwAAkW0Hb"
    "y_g#@%~ifC?~vhOOP2fOb-Y8R4)?5e*(4S+(xGiQ0qH=^sOd9NxcFzMM~SINeW&r4bHHC)V#YSVK*a5R(DU%D9EiaXAa`Pl3M5f>"
    "k%=a<c}d#(pO1f(2&3o#Y~Pw>5=!7>v&tdB%sNVPwWL%jSy04h3^GHMuTYvOt}3*T34P|4t&R&>-8D4p^hrXy3XY7<SJ8&WP=*QX"
    "9XONy0-Q;pnHPY0twxfL7J*o$glGaqv(^OWQCA7|(Xv|mWUkNjHPIpO4UK>81p>tS^o%;RV2WYwzx2)Bl9m%C?A-+S0Rn_I6>t<o"
    "_OO#LB9LKK4}a{hd8s_EqFsMr)Jq`ID^H*hZeh?c7p=iJTb4aquBp3eNAwWwfGiUN0BuK?qTmY}$@ayL_w7?W2tTu-RtYG9V%qy5"
    "hj@Jy@8W3Zq2)$An;q%1ApG8X$(~wffEr>@aslyMLX+4NL~CmwF6()J7%-R-AhmA3@>wzRMGCR@*(PUCqa5RE%RkmEjYe!0y=v6;"
    "q~?Y#3>=!sH1Pjtq4n*d(Ycoi|D^`<3#hN}3#c|X6hg8^>j1c4WjmS&3vky;NIvCIC>P4VNofKk<uZ2=ti&fy4VXoy9_r32)PHXF"
    "ClV{59Ju>TcABV63iNIfv3TGDrgOj`1=;hj6nw3727kqJf1i0dPu>Jzfyu_e0WVR=ZG^kSjczDdD2I-wNW`DHMhV2l9AYM=iMw#u"
    "G_akJ%E`iu11_C|?15!lCjAswn<Ib|yYMP`=Yg|MDadSNrSTbBfI+Q3ki~q~TKSlJ#pHXx4kb^&N_)A#$&NUmC;3dKygN(l{nrXd"
    "8K0(*;}>K0v$PRWNIvMeM9*OEC6@cty^d?i^H7<)w2k@$QoV~Q=GtGK7V$_lkw+!ga1M&dY?-y=hwj^uU%z(n@~F8m1j?hkz)OXQ"
    "3PcuGD%rYWkQ9+wW9%5;9f6bjfrL=GeC-$JodpGU7u=fIUGk)P6wm?6l8(ZjP;pN!;379tNgTsNS}Jqu9on#n<hPwG%i2ihV`V<1"
    "-UJYavGcz6x|SUY;t^cdE1FfqAxS<hY*r>P7N`|SPtIYpBE3Xrp#WW~=G%gyi0C}Q^NJ3-ovz*`NI!i(Ej-N9<0>!A#hFB0S(9SD"
    "417S<*XgKVX?=so>dWj*dTI|7BYc1QXJQlAoMLg0*-GazkZU}=**$xr=AZ>xySZodfUE5Fjw3~GfKRg6YoAXV#b51F{gnsj6I5ay"
    "uOXxtWM$YF{Szj6#=#*>{r3KQ-{pdEE!ITUww+3HifEugs|#O^ThyJ(FcpAQf5ef$0+7kj0JY;_*D$8Os?Yz?;9s3rytB?T8S69B"
    "i(+94z$JB+I?3IghAB$Ff-e>cUyGU;t+KRaV>l<*xijDBu-csvlAKxC@b228lI6@6mz5gL0*?WtGb0=0PoMW(4T^qtBeoFO+%KBr"
    "V#gkwxehG=&Pzp0je?Q4bI^o+Gl?)`kAt#)<WCc?m#UhCOXisr0kDzPu2UujUe^A^L0jnHoaI-Cz8Ip}`Jw`I&sHbhHSze~38ov|"
    "Hp6K|Ye<t)mYu;2v!svv2!xCLB9BUs(g9{}f0#N8{@7-+E<I9z4r`9FnL|9Sye9dS5Vt<8`7VL!Rd9$K7^ZBO<0#wXG&y>(X8R8I"
    "I#|F0RhI?fB>J^lW%0g2O9x>tv1V|G`@WFO=AkT9M)5oM<R$H0beT}5f_(>y^fSliIz+OApw_^4hcIVYctdPiTh(R3iIkXu7DKNO"
    "2h~*E>IzN6G<SHdH?JtZ+ocTL+!(H-%~Eu(NL{h-2~wV(TXbM3QwSVkYTG8i<m69zK-g0iq!7fwIx}LsoOYK4Ou{B*AD$Vz@5t=N"
    "WD00#1EE1Mh*zEgu7zh`5FO-rw?r(7G-%Sm%Zj7U;bV__ctna=n55ZXPQ`2a1_Gj|Q*lf)W=u5DMSUJO$pSW8{d;#^rDW@@#fX9G"
    "llrS^+1WXUg~vs7U!}}Evi*ZjUmEbZph%xquAaSsChSEn!cHdD){Y+1>qSv{0ramU=iIBn8LM`{O=+mfMMaf6R=;(NQ@|3VwU+d@"
    "Rnz<t7RBaep&<>weu54QDrgUW4T+*|57&9C+<p^obNeGyhdvYz8JhQq!-#Qwh0F($HTIYZGVXX5ctwTI_5?_O_8*d?MKe~DEsIM4"
    "D2_yW6V#6sh`|>>KPnl(aNyl}WV_GLS~4v7Z_;o}M3uo=%CJyrY)4t@{@s!?2IYq`Q@n-4=t_PN$_qhww*)b}ZwfuMynVp>*gKvQ"
    "9xm5F2@TL8A@}aMAmW7~j<*0aEVKE66Fi*tyQ{ilG%p#TQf##wj&sYdzKt2NC@?LcwJnvc?>I2x!R-P1Awdikz!&5AaESYKoJ3K~"
    "?$l7XJd;{~&Q}vAzmkkd8lpSIEkC;T=9Eya%w~r>41?XewDcmu{tj_tONuofJ>aD^zi53ry5gZGru<@pj;8E*d!}v+y+6qJMoKq1"
    "T_%@I!_lSxKn&_*r^TL2GiWV|^3z?WPi#`R3}v<6{ZgAZE}#2==UkbRL=Lpcn~AF%S4YpWy?cA+T?L%q3zcIlu1iT2yAsQTB@kP{"
    "z}+Q<;_8n;;Qb9&bZA(FjUx%=YNjiejy-iFYO2T*RET<#zh@cuBAvTOxB}~(GnN*nmAs!1z-+e^a|BlF3z&%7py)nt8#lDTh^2BK"
    "=N|A<Ry<UfTt~!gp5VD$$mT=mPk9oiSh{*|U*X8&ysx5J%@&ey`^t?;N#F+;58y#mN_zm5Pm$0tc0xWk-+umn0*P|lUkX}Nhs|bA"
    "Dr247vwTA9U`H@8dns}<K1%LqM$@%|#E9(|dJ2KTehx<{CG<=j?HN*h21nn(j_|IRj1@p<q~qlL<9uegwOXgOgOCVQC}+{7BG)ib"
    "b;gVjjnYskkYTB(J%uw(3(@_;Fp&UoWd0pN?UUx`?mW6jxoKGlopn21Pi))TUU?wqy)R0@uDbxJWZsQs?fzP;;dhO{+k8hCWWW!<"
    "+Dnu7o2|_sqxQTMyYg}34JQGwq!sq8k{5V)tbKes2X#e><Zx&UnG}?AV??3~>8-jHDfxy>>Y<}{7;AO{VRleRE7<lm9U13xO4F7n"
    "(h~2Zcxrq=@d;K*fIo4pk(7fNDCu`fYcI8`I5eIqqtepzrvoct51-n-I3>iPHU+)Z?5B|N^%tqD%!C#|T`I4rr=jU5?z-}lYd5#9"
    "I)b#Rbe6C1c(z*Kph`5Y)B)bnljR35a{g&oGL4+mYt&r3`K<oq=CS{nckq)ypO+#dJEa^G@|Q-uR3}P8AP4F*fASeD#3-Hs-3g>Z"
    "6T1*IU-XCL=v!OsGES)KBUk3WrfCpY$(g^rXG6d-fZ3kL5LBd{@gt~(vnQ(Lr21{-JH<&3P&vm5<v{g-rWSt@!vAs(9Jx4<D*Kaq"
    ";WFm(lY@FepxPaqpo2Wx?pAs^mxLH^JKhpjHEmd6P2~|8>vbC|xGqdJ7w>SaCu!oP!Ua&7SKKypciSsnvi;h9MCupf*%Tr>K|iwo"
    "2voBYRWgRI_`=4?`@~iFL4ON0P9h1b`!`!92x1poO$*{4biTl3wdKP9CSk9toS%PYHm;|D@d!i0+3E2!wmaQnpfPbNXvy7@TcMo2"
    "XdJg)A05j{j<91n4?TSQNT;FQL!c`wVIF)dVB+$7f14?U^eP52w7ujDWc3pM{AJSX!hoOtB9+iLw1TDpI}6Si_yGcELgiumn=h-@"
    "$7!0St<ggclsfL{J-Xuah$ms(Mt1Awq1f7Ko6*V{H9me1WMl6l*DHSIg^D~ID)K;X98cPLzS?8n6RoEiK^4n+`ogn*!L!3`;X9iY"
    "FoX<}P)mh|g*Ytq?+hPbxK(>e+2q3sSHF{53A)`=F<!aB5F_^$)k#h>l7&_q(%v$}CvuoK=O0>umm!R7rtHXC%?0zd*U|{O=swUK"
    "RXNTpY3m>xL0KXxbsm7zeKGq$gkzi)ahOLPmUJ}j?^>eUxvM3*HXN<ifFsqUWs_bmSA&{G80u3-_k&U%{xld6)@UG1*`vHJ5UkwS"
    "@uZk<sW!AEBkjW_p}}WH*yf$ag>Wt{AkLviEyEMoil`8*zJ6)Ibkx#E&>U0vPQrLQ#)-|o^lBF4<fSR?vCFZpXKQkT!AlPP!1-9q"
    ")HTV735|QqzKCcCTHLHxCx>PqU9noKL8{vk=Czw-(nsv!>Q(T_aJl<NK1yr5wvC;ran!gil0rots`PXL`-e^!uIIv`br>x_1nYUE"
    "9U<|T%mg~Jg0Cc#d)|Qy4*`ApYb_admzvoUDZ-QWinF{HmU&>J3c05_Id|J75@-+9qZ=JHp;OKWmb6UmCc1J0$ubk|zqM5G=YNXH"
    "D;tbul6=-yXXfOoXCY<rjLN&nt-TruA1JC3)AEskn!8wjJy|oJ&dn77s56V?>}i_3e>6@?62^q`!~rYk+8vo3<Wy|o<|nny-LW_Z"
    "d07sYhC|*8xVYfz0BP33!sQfU0Cahn-Kb5Wu^T%s#mW14eKWUdT8gvey};v5N;iYFxW<&JxO(j~4hj@Ze|8)n^yEeBfHhKt_#(Yc"
    "J4?&hGN(i8KozJ~I$mHk%ppmM0v`u85!@}(rKm9sn%9_DqDu!j07>@<8_OoCJ#hHHo4X)ox5zs|;VFGaTcbO;i%!{Hj5kAn`LM{O"
    "g$hB*h+v)Z@zJ4P+sifM<^n=*g?Pp}bk4#g4{nwf9c&OO4jahaIM!56xXF#Q27LwEe6u|eI~e(!_AoF!ycQRd+&L@3)0qi)v+@m#"
    "L6l_VlQnxH?_tDma(|RKQ+Dok9nw#zb;2Jwv7a$r;z#i*ZbZ=(pI+juiyTSVWvPZG9nPbCD(MPlZ?Fn(4J|QY#x*;(3P0CWh~*#n"
    "IlBjn^->QGx7a$A6F3tNRV&9uLVv9;KV`X-FkV8VtO|mz6;GyscO~&>__0im-7YYGapkeR_OUkRoAV%1Pf7)nHqE#&0aLeX$?T!!"
    "N&pQwp7xUcd(ld9tLl<GS!vP~5*tDDp`RG_3XGQ!hSBhwhclroNG~bwMt^fJ3aUchR@B-=YX}mh5QPFdN0VPBLXv*{|H*zHn_I|!"
    "rnMn^xZO4Ch~;$yaAI85JGziqzYwScMJ>h(r-RYph+f!GDp1G!08$p<?%v@Odz1Kg{{!cL{6eJMPj1%z>o^H)a<UgY7YUEqwwG;1"
    "GM!ZBimYj$dgF8(VQULdYFXW(JE|AvmF&cOXb&HYK%yAI<%yvPi1>lF3pnvm_d_;wCqKR<Da`edAnw~T0-=o|F2<0OnD%Zsb^pNJ"
    "fCn;uqTp2LSdh$5B<`3A4#1Y2h3)I+i_aw+<oUaVv?x)C&CrqJ><S9ML2Mh}j4mHNi`~r;4J!&+=Nfyu$VN>sHmW1QM{P&3drF<c"
    "iMpoC-Y%enzRcbAomw1)KAV01MsBwx<7GI(cl9_*41cRw$W}3@k2xjGlJ@6?SxBH+w~wKydT+^WA<!5H%hafol9m5C$2cSc)0h|?"
    "9V+y1f#~6+e1!IfD@w!@Eq(3DQnx?_3Ed)~3!!q*&Y#M|0F-9Y!uJYn0(zAqq$CA#RGXxFS!st7(H_I`8Bm1T%2&`hI4>7eK?0AF"
    "8CEM}S-C;)x_G1VrVdcxeCMuGlF>8~L(Q(6Ikcp*XMSY(5r;zPd^OhNdqWYXSv4XQ8Bdl;Kotq{!XLdYm%55<>TJM$t$};}i-xEY"
    "?haK78wXLi4kFvz!F(on=wVE}w-2UjCl|tDP6Yiu*=+Xv^wl`D{fxi(;Z@L~tE_0jzx}Xy^B0`N-*pvF-ds9FK|$;aDGbe0;1H38"
    "00$*RP!*bh<_5m5#UOb;3uAh=py(J?MNav;qjJk$@ogx-4iq6mF4S0gaG0TjgJ6ND2kZm~L6*B!ZtY;z1PTkmHVy-v+Gi<b(*@({"
    "MrpD*b5!BkRf4%c-7qMM*>hl3$Jcd$6?C=Ga_)S=BKfZ90jV1FfjBI&6E*giNV-=YQ0ML29+@>;33>^yYKnHiQq*S_0?&5Aueet9"
    "=Dy=k{<3U-Opx(<b$}Gz?UBeh!#BUurwBa-dntHAEJk_eh2jj}#H{Mja=^DZ@OCk*!~Hy6sTg2Y&`AH$50@h=LG|w}TY<m^%Y8o!"
    "klo?44qZoqXs>-aiTTb+OtWYqvAJ@%71?v}k)fTS11A`js-=S^%J`K%vxnRkwf)-2>N5354v1tD=wz9O-Vk@wcRspuu#;Gzyk9zt"
    "ST`<&9#2>=0KlP3ikj+$#(DsiND|b7WktA-<?MlN4+z$|2Kp=37EX(&f&G-{7Sa<~9A3cxWt3#%erfNhGPFn?QMbnlVvEhv*nA$9"
    "!Zb6{R%m)+^^AYe6??K5{Zg~m%w7;5nvy;i@1fxMBZ~M@K*Hf=bkEYHj0mmCk7OyJ7JG807toZ>lB=E~MzD_!Dy&s7jb5<rh9!G-"
    "{-LJVydpF)R)UJQmL47c-jzGn3F$!?sHBKEa76HBK<z^~loqVVIqSgyclAo=C9r9@cFYH=d!!W@zCOPPY$>t}teT__Tx5B9sf)2K"
    "*u-xwH+JonwNbdA%Z6s0G4%ucnOhmn2z$fo)WfUtP^y3H9vJGax(r=DCIx+VI>#?P9`eo>*9zZkfBrroOrXKO0*_EsTzH7S$?_eQ"
    "{iRqlQp<R1nY=N?JCG8}%ghCK?f}51HBazCz7IUK+2Wy@mE{O!8m=ivnf#UR1PSADTaghX=b{}$a$*P$@?i1=e0xq<IW!PPwF9%{"
    "`U?3nyjOtU1Tg@O0kY`lB5E4lGJivQ#gD}!LSM9|#WXDB;!OsFt)?u$JXd%u+j{2mdR*1ea8Fgw7NY@9_D0t*OjBUuIU2;yeD;iW"
    "Kq~Td{~2@x+%1Hw3E<)YB}*)X=Sk!a<aL$%=O&|}yaxdar|u8F`wY!mGQ7pbhIlWQG1u@bAtK1|CYt3jcOIx}4!B7}L1(bloOebN"
    "9l9#8B1pF_<e{TO+SmbE$rEJMTf7xs;y+<8qPFH*=6)JgVEdw=!i;|NnPThqS|oTa1_PFYl|~f6$zyz=f^N%T_r2O6{8%ij51H&b"
    "FzBgCVkqcHXe&%Y^bik6<DjEqI66h%5@H;C9Hn4|byfDu5P*;kdk{2u_c6kODW0udL<d?~q;_=ygQ|eJn|e(}=fM&UpVcVYsj18y"
    "Yw#kypMcx3aO79u2pi@?-l>&rdPkKd>C(3|^GV5pqja=n?}YBQx-d}VzXY@lg{EO)<|dipjaFnmtD&KA0mAL%O}|0yy-_6?8)0Ac"
    "Y@m8E&wwF(yGiL7Q{3WsL2JSe4D2naAmhE#U<P%SEilf9EBdT=)GRKpvwNoS)o=LfGhROqwI@o)qBD1ivtFsc!`W5bvt3(bZ!g)m"
    "pMM*|=Vo)`Ah$Up<ZL^L&>Zhxm(pk53eH37WP?xdh-Vmy{k8-dG)`QN_z8^nRRi!O#($_a&+2Skh1E~)ku`fhs3gaxxOoo_>K%a2"
    "*q?u~dpyR9^JbaPukNm!cNvpE+H6U_wM&Q$=y_DtBgY`f5u)zONUcY}*2&A2JhD}ib9r4|$IibvzPhmS#nz!cl2(0LX?~#J68jeU"
    "?-m8uT8=dk{rz>bWR}RG3FmZ<44d+e3&YAWG&3hh46cCewZkZg^WLssBAYIB0E~mGV3#JRT~QxJuaRPsaP-}S>79Lep>yM$;J)|="
    ";X6QnqtJg80}%*n%pA4-W+_-f7ifa0SeTxOs$M0Ji4K<?kR61=Tmn4?c+96oSRj9KRTmIH%PUa1l4qT2h|;(xK*zTGFRsI`UE+I9"
    "WW`5gb#<%YN70VqR$NznK(;!EP!-f4Y~l%P<qr-Yb8L#ljgD;buKsP09CryO?Wu(?k?&#B)UH=DUc2$Rvlc)dx6G|}?bUj`a4*wY"
    "s|!n(%>TYpTR4QhA}gjW8lZWV0F}s{O3{nDUnaDoOvzhUMub2UqW01yTDg?D;jZK<c$Y40y$`OAD~?qU3HdldK!%7&v~17~pIZUp"
    "Wy4Fa^wsQky>>}!@vU@D)W^Q*C$6Uout0#i9-=40tSB60i!EI;la!O>mPmHjtQ93JkRRZtN2^G}dSy(Okfom=j2|y#?zql3w__U~"
    "U#@^l8I1qf2!$>lX;a5}5caHT9`wu~OgnSXxc41f-j^_Z;ZcC(+y04urohxL%8M%`l4@|x3#V1_x!n!FT^DAMpYy}!!!5fJ>jNdu"
    "_kK}x(X^}erMMeM_r<m3#(U98l`gdy<-bQPEM_75GoiU!S^~!2QUj43U=E)$cxgWN<x*h9sre~}@}I<g7qD!C_&r^=jlT%H^<UH="
    "^3gT6TwMew66iQmQoc}=pV)Lk&sVL61FTw*2X!!8emraJl;$zsa?(NH#Xf8{A5@Kc2b^%T=p@CD;>fiO=VI}s7)Up!+koVF8^T1t"
    "l?4MKq8lRYr4UTkO$c$Ke^9W%mp$SE(QLLs5S%QEA#v)c8+Tf`A>_hnFI7n(2N`8C)1?N<%_OC-BU`<-RZ)Wd6IMvLljX+Dr`5_p"
    "?!c@^IWN~I^A4XG&jdga+QE|_4o4s&JyG9+TydO?kpdK;&{=p40BY6J3SwW1!UX%t;VMbSeis3+rkbX}GGCkXG;L&Pd+gG0)-FA)"
    "7NIT}$j0Y!Kpj;0Uty3rC9DnR6r{Nhg-dBPQWbZX8+zj5<|<a`iN`qEv$UUn<+UED=01uf%HBhQ&Od#M(){HQ53vR6hLmUE{gI+b"
    "<+>!)V)Q>pWL(Hq2k8($7Do&>X0rbPdZT4rx{7BROv-bJ?fM|CRk#Mm^UP{z*N;AH!m~wwB!{-k!)8(s%Bm@q4&MPM{DT(KOZ%%F"
    "(y%tzk{l~NO~961sbU(+vy=2BWFlGAWZ$-0D3uQ7WkRXDl{DY}T#(IFlLUURmeAOIY~dtm1Ue8qH0%!~pkY-}5x$CG_(4*a_UuGk"
    "B$GRTm7kP+*`+79Jr~LYyQ%O(BvLPmS{nyK_K@A3ky0)8LZa%M<RfU0o4yuSiR+;gBX`5S?ZGQ#8$$edXSi(gGfFb6fFKY+m5tH&"
    "#+W@ntg*DfHezc$EHKLs@RlFZpq2xoupx*tdG2h{Z9!c@e(V_J7fy^g`rmLVD7k&4vO15NukSEz!yp|E9nsb~!lyM0MKh8i0Hx6B"
    "L4p+WQ!{83M}4AcOLMQN+FBDkOeE}K@+b=8te^+wBwC~?3AXaE6!+fNPtv=TMCV{MHkzGsE$n{&eap4~4X~c=Qd*Apx!8-_d~R4m"
    "K)2BTwfqbv;@sFRjI$Oa5Unu3*}`%hDj5PxZ#x>1S{~A1d4B6_va%o*h*2=}UAxrH&%faqsO$$rXJ23?-?z>dqLp)%E!54=e`~KG"
    "+x-0Z_OE|`qYC8D-|dn(%^2~k<Ah-Ft(=D%hOXbvvHAJ;n7+?=eZ#qyHO{wNV0U@*^FP}E{?R_Qy!`x|9TJ<L|72%DwEzDvRX~Hd"
    "wSWERfmv<91^!>Q3GIV7KmQvYc;*TIarP^LBkj%q_}81wzx)G2WHx1+g2$XCU9xhsfCzxURmDe%>Nw<=luM>9H1+|^U@YT(l7CDB"
    "1)~%S;@pHw8m_S`2v>^KWCeSnNF!_Zf00cUGiQh&5MhsE*OR?>7Xri)Pa;tt)sMi~D)xeSgJw_5;q#^Ti$FJxCPI<6y<=(&{00Zp"
    "`jd0fS$Yx$ld0)$VEg3O@Di*n5-K6EB0Zwg&9B8fC#Sh!m%9ZfTy>FzHnz1(P*CW1T&;TnVwxy5;I078SC))dWON8<;t@*~xd9!_"
    "EKQ)w1`~trV5K!UmF}~~P7RUt)S{9qdR=shKS;5SX-Ud0#Q2~Ii#|#vSLWhGAPEhGb||d3&W>a7CN=|2Ci`7`dKYvNkXJB~!T3?W"
    "*LGcFQe?U;lxld31TWZ!zT@Fkk#8Tg1hgS=UIMvuR_+0)5pzQUjs)3+M;}|g^7j39)&)nX%ny+!l{jdM<?ivAk9{4^B(RIhf0vdb"
    "#+3b23O*1lf22HCAQOj1n_M?T&@y4MT5ADNg2RC~k|yK2%4-@G<NxX|{h?L8KuqCFewzyzBf_+l3lIPsG^8eWbUFfbj_T*i@)!Ng"
    "GoAu(0DYiMa-LJiCDMP6**#&_IFd^WH{(uQ(odvQ_bUz5vXppTIpu12xwafP8_xMSJhVQMZqxx$tPe?(K<O#D_wQ)#A?mm2uy)=6"
    "<QtzJTMbOQuvQAGT7^3ELWg%q2TnOv67~ddO7)i_Rak&5*}emS0`MH}e?guBEvybsMc>|JAjlvCBlvMDq$kj-QRiTza&*_s8O@Z0"
    "yxL>MLqa5n+cF;T)jf*|%POXE7I8eR@GSgBP6J<FBK~j$C<*DM{nY`-|BNq~5_T(}ukw2>TrCtA0&OAw`=!3>n;$`778|dMG;VJJ"
    "5z(7O!)bw<;SoRxQ{Q-CjSV;r77<VlC=et~g$41h57k?x-Re7<#H=T1>0J=NzXGgK0JLeHwnCYqc`f^AYU0vN`7C4iVp&~)eaN!A"
    "(ZS%zIz3Jrps}A9DJb5`0GAS6yVXczFDCMs?WAgl!AO)vwV0KsK%aB|9$~ST=5@(WTcrZFB|#1?;j&8Ec=`b4sfh^pk0XD=L=)LB"
    "9+jDk&|M^vi+iA=K4Djc#Z>_$OBxDYtYi)rJtlkfY}diTX?Ki^dxO$h98Cb=j4Rr;j$?vn@$0&zYTp(#A?%XtA-Tg8Rk_@uTX-EL"
    "8K0%rOCBnn{rD=?azvpcTwGqHKd{p>0kq&iJu$kiOWu_?kZcyU_>lTEaJC5IVv>n9|Jz(B)@Az=8fz}C07!vOw5vvDjD@r;>5+#o"
    "QQ$A2_T`pipZ@drE(yLbwC@x?NDY*kttPQ&ZW!fY_8a8uO-4PHGFOvG#bl7ipMu}CrfXU}E!<EVZ>2|eSy;(-MKw!Fg6kYND`z<k"
    "(srL0fz7%lWdlI%eI_qnY}k+b6rA>!Az{|3zh9fy+;=rZETGRxC?5*(ih@xjVAW{yO6rE-E=Y;h>ilCP;oa>heYgF@AOHN@YLI*c"
    "q%jYYGCmMr==wEyzt;i;OxzTSR0A6}aCUXSK^I|Rwmv37$;f}9L|jVg&iFWli8q9jV?kb!ZF3o-JA;VODfSo^bbiIW5JR$FI{|vb"
    "-C1eB;2})08kKu@PxQXH#A3~s=ui^Vl)$sQqV=VQM^-GUn=V`CGo#_U6bZe85A!avP{v!th7$UF5JWl6`?CWZ?OGsb+LJ4Za*uN>"
    "$acwOH?J`J<OwXRL4Yywgbr-x1K%0Oq#aK=AX}+F{~iBd;%ImAP<+GU2F2XM)bIqr3o9d}0l?y?WNxJ%Q88pBh2&%Zl>ThrV4;b4"
    "p0}LxY7P6@#g1DEpF(MUD>Tn~&8UFjy0g6nztTZ^9~mqH!LrGoI!E`2Nn4{9vQ3VPW(?#=x6V7>4sESb;da5<?NBhQ&zk#izK&^g"
    "ci0>*WV=owDB6-7j3+F?ci3i-XhvkFPsimmx)<Vn^~;hkGItkTt)YnsA<;g~E|WR@^hJtPR#B1id_vRl1mn<WhS>vQ$w*XZa3kpg"
    "&0s4?0+KZjRKQ_qiS~Z0y|BWZ3&FQ`X&8n*8fZhaLtRAqu633p<nhLwcY9>3n&K{q36Ui_)O(YKsG7;7Ka$;hCN=M6d=MzRg#;rG"
    "N%b9<#Ao^&pVe9L+9gP4Th<@RMJ1((*&~}|cL7tJSa~!eg6vXG49X|Y&ac>kep>%V2s~ZU<zLPIs-2i>IN8IeL++s26As=2RFrA$"
    "NAcf?XegzBHaTKMwh?RI8*l1c_-R(q!VWJTR$9C_NmFU!_#2Ay17XjakHO>b3D-BJinmg+xw!c*hu@&Y%KudIpI3*NWAJrm8>QR0"
    "`mh7S#h%<RNn>XqNrXK%8MfVzHM)|FN#7Txdp>#v0o60^NhHI9X}hJi%<5Xa6}zFMg~DXa%Q5a3KOWS%g*G^fep>EoCwY8461l@2"
    "vXgv7(gI?wXqR|ALi*Ldy1^;Isr8=mfsooRgjOk~-US{RiKuCs&?K!Vo@7xiB#<~NNpS_*H_4Vr!u+d1?Ss}>xygTV;A2QzvTqZ&"
    "A~FE@WO$}P7+aS%LP@S2!cU49PQADkXCAS4t9A6oQ_unng+9etsn~>;#1-%AKoC~z#x>hMK@V{E_8zhG#q}VfY4Wp258?o*@=JOk"
    "dvCHd5)hg=m)7FOIepg+BJ`8w5@^)y7Ul05O6`Jz2}dqB-JtjmwQb7ZU~_Jdh}+5@&D=d2-YTQSYVL!FPi+n~40CWRg5+*^u{i!#"
    "i^oxvbv(^leL)Qe+`s)<^y7SXpJ|}e*q+QuYSqdbQ<qX=L-JTm>(h~0eDG1tDjL(i^W)A5Z6OKG3XFwx!x!?z>S`k}_qNlq`t3tW"
    "l_ecJ_Q%=Plq(~E-=M%8C1V@xM59QIus;tDx;q|eNhVDmzUn?xcQPm8J#~yRt9TOG$&NKU^Ovwnq`*XLlWejJQC5zu+PI5RueZt~"
    "SHgh<h}zoDq>BU;&>B@owZ&i^2#$hAirb~`1x(S&qWG|yUEz@5Y>sRg%Ft!HkJo*Od&w}zMHa#a&?>h$`UDU|xZf@s#M#YJxPvce"
    "Q}T1i`^<j(<#W+k2KmiBGg_h#*t(8Zxm@j`eXGBi*YL~mq#gh!nS>fP6~C+h6&$mE*W*Xw6EwU`BSf0ZVDAXD0_BHgvkCN&ITjjz"
    "BHUhsbnO$`;)}M9n@7+O1ds{*5;$*`cmgjlhm^xSxt8KIp-aV-7e%KUozh)vfpMwb-1|{I9g-|^Dae$l=9Hhn$p5+;7vkG@P-ems"
    "f|fUr&p^0{JBJQxR@ic&Ajn|Z?y3fN?>ch2;(5|r7>Ex-qI4J&L2`tBcoSCh?v&zQV!v8;gL44vuG{l55DqSFPRQ+`Gvme>b|iii"
    "ncJjUDtfhqOo8VxcL0V}^)RK2RY_0bTu^jo)_5pei_H_PITN`#d2!Z-<K7zJU}v>xuP$=6+5g5toZSYEf+Cc%j?9V50jR_~l5r0N"
    "|M{+j%sJa=A5B3xN`)0uO2c^+k}f>xEW$Ao(Izd`1wz1FJ2l%03Z_0Tc}gie(ynmvzOGN+9#0RYOHeCA12~K*jV#mLYBY~4nVm?b"
    "tOFnFZQZTx1d|=F%$v}pM8YRx>6<tAQ7ErbFbYMS3}Vmjz0TEHtChI0itdSY;=+4eGj94zj*V8uqj?t{B$8fv1l}0(jZckWwWwJV"
    "g%#OML(Z6LY(mw*-joXPg@bZx9Zi%ra7mOYGR5DO^|@%Q6oX3@47B=MuOU#bOke@2&VyfrnB{HW83Xe^l!Cg*T47rSH|g!H978>S"
    ")nJ5*kGOxU1XNzzb$o<+D5z#zsD0UKF9cL&#E%pzL$3UZKK1Z}Xw8V04N(Tybs53uk0}VIU(mw+NNqieE!mk4mAyKYQ^65x$;Jfh"
    "IKiYbA0S%x`R)(k3?iIt*`b{~SK`b5)tEiQ)hHpDx>FcP+4v!;DG)+-r@Co1LcwxBpb6St*&F&NZGbZ@)6mx_PMZUr#Si@@TPY_c"
    "RmNZB4D-Cu>9#>L^jgb>niFCQOF3p>-$9n?Y76GkO`P7<@^h$5x`#}|0<$c%_2#aM)Td`(WPc0xT#=uxxy%z)TNwNL!oD4?$CtE4"
    "@s}5v6eW~{eGwkpB5nxLENC-6-31JPdAgPv@xj6Lo~8h8@7K<rCrykYVV*sFysfueU9wybsxrZ%p8_y=AGG-aanLe%Ps0F-0qyi0"
    "K%fGX#D0l0;itO>i=v~wEGnPS3PRc#A0W@xL&{95l%kbDRkq$ZWv6Ks#g!rwwOt2qyB_YwUTs*rEsO^<z!nFPELCG7a<qZt=`Hn{"
    "G_V9?1_SgJl9CDz)p#Vfp`|vTXDVDdwnfRK+C|vKpP>hC=csl<Ls=Z*5Y(`U-f$#=kVCc+%K$gs5r0h}k$sM>5E6pvNI-ZJQdX;b"
    "E`S*h9FmhcVkZSb?tn&6nga(ppvbS|J;UFlSmnb59fb4KS#(`55en+`?x!y@6;J}A3LUYVvVyeYHBg?O*-5U6DR4AZ;jnf)&YU*#"
    "MD4#CVsSvni%F9tZq$hDEX4ZTvJ7Z){P-j0RF>4q-eYE;*9|pi@wMM-Ch)1TN$t8iaa#A&lI>2&7rK(ojU`JYT2wq^7=Y&e5c%PV"
    "f{so(7mnvDo<KEus7jgmA>g#{MK6%<gG?yl%1Tfi@s+D7IC^W~SHrB2*}CXFq6JXTmsTx+$XsMp-ladoNTY7tACFIIhVTK8Vt{Xp"
    ";Lbjr>W!(z`s^J+IiEt~6tZ@~T{^dv7V=KbCG~O6Y%&399<`tyN)B*1ReUw<vvUWD(8Y&}LEI1?)tw|q0{hkOUdQv<wp77ee+uq*"
    "4?LV41nJ>Qxh`SIsrozB6WZ~+lLgTs%_acLm6d8AK!`&MNxdE6e}#ywAI%)J#yGBM<cN^F(8d>pY{r5}nyB7;DU-Nxws*D?K+^Rs"
    "U`c5@pHlFoDT_I&vI~b~ax}_OH!46n6p#0GX}59(*qPs-Svmk3f|?ZxR^3D<8RSghy6VeZlx%@+QgxZ;7269!6ROf4YDQ=y1@>Lh"
    "Xq>}H^@66r`$>$adb*&$v<QQTECB;e+bOY^D_a;Q3eTk`Yt(sa0fE2p4l<6#Iphe)k8R%|>41o`Et!t&!@-L~hlE&g%FmW4fbx5p"
    "E=A)Vs=Q#Q=5mcv$n{IXU(VF<1dIsLhI4-50nU`!++L_hu?`^Lf{LJqWdAdakJ`*f%%~(f2h3WiIwl$pJEq`C(bMk_<Uk?I$Y)e1"
    "fnELmdVs$&)DcSwbFQT4;N}WgB@6$M&GWu)ys60KwUcB|tSg^7m6u4NZag?=&wXW!#Yt0}oQ~;tagv&IO>_%MMb*dN)Tr-;vm*KC"
    "py;sIQHZUXe*)O~8C`_1Lps*54hf>)v)?t47CdU`lHG?cQV7pvTabzivAmLYBaw0W8Q?dXrFy4Fyd`MYJra)b72y9y5d3x#DCJJ0"
    "knujDAPzJWVm9;9#VS;#171~Uqj^V7ezdDBVMWcB);m8&Y3la9CN0>NY-%CY*xc)UXhgzDu?XEW-+<7#x(7%mtO8A8qhgXRHRP!1"
    "&QE+vY)Vr#FsQm5WJ>ZyFNJ2o?mUMLgv1nY$_gsT5l<9e4%LJD1ev<FX;tH6C`6^P6t<wD$)=E;<g&a4=2UMI@Kuom6N6HTDjRU%"
    "U0dGC6Q^Q$7K3Wnp`j-QqVlrBwrGY&6ycXrYhlAp^ON{~pEI+gSzatVB1&s12@?IjDo31}S$~B#x}>(+wqRrb5<szhX{4?P=64A$"
    "*|F}d?0PxPlwKn=)1Ko1$T#4R`&elUlo!$EEHfk_4iOob5U2QobcXEcE#MoGUG25UdXX}2YKhu2=xAvh8U<&%93h(DV(Ll~1iKAx"
    "F^2MvP0&f<6iB9!I*tR&u944mr~hL|5!sD6f5-%`<W0fIH!}XC=wxA^?VujY7yYp=4)@x|*+)VH8Nr0ecFH8cqhxM{G9-!otf3|!"
    "sZz?@{p8qdJ6p}UInloSkuWoVX^7z`zc$yrv$iE1;~Ph3XpOyRoAbkGsjXJCK`;<u>mTt*{km;77kMyO;^fA)LMG4bP|#+NUNvZD"
    "R6&A0P`#})iVbDnf4`FEi(Ww|wrAth{*tobuFXlb`^ajht?zU1`@<FM48vTd>$|2_be+{I@3aeA_X(0-*S-aL2V;<8N^K5||8`X^"
    "Qm3EnnAF*uD6DK0)PR$s-CJ=(MJD@RA8?>I<O;>B4Kcs)T;K2q*j!7TLHiz-7GoV+>rO6_jhS&i`0#2+HP4<i6&VP!5{hGrR_yVi"
    "99;bpMQ43hG9ijq#ixTgS)=@(E%gf*%<hKM{5`ujeMHOJevqsasXnulF{u_v#>FNQET>&Si`l_*j)BT0T=3!HzxU)nzaXl*gx!<Q"
    "z3s8^q1xnZUcvmD0-UfCjSsX*0(++z4xehcrnsNcCDo@VX}LJAY9E?g7=7wWzxZOs=lI+XBEYun8ue|0GpYgAwAjH~jOH#(SRAUq"
    "w(5?;Qn@dR<p|@nN@&R~tZYc+7$;prb7C2Lqj7?*z!JHc+ag0!M}COU??TwK_KcX<L3nLIP<i4*R(tXw;QTa?VyRi4g2n@s&Z#9|"
    "NP&%2Gd%3}=m5cZcy|W%0uUiKBA;cVVdqYnv>)%>2Rup&T(POJN5=j{$=G6?IPq-6B%u4DYE?}`zF43>sl!@p?t>cZj?_I&jF6vS"
    "eM5lzSC=Eg^?_=N>ttq%u%_OwKEo*A^FGXX0tSlgnny15sGr5YzZFQQ|HuD=)*ArJM|AIzL7qUC*~2(GOz#2JLo%>{9wfwuYT3=U"
    "tgTNZ)7WPgte%m-h0c=s3Pb#h$ewm`A5P2~=Z-ouQv~iA5HQl3_;-v`Ky);dFghKV{9U|0HBb)Z7!upTTEvgFN$L(%`-(uRpr`Vy"
    "9pHg42<k2k5A%JsK-4T5Y5d?Wfs+<~7x^pG1n2`J$RM3Nxbp@)H>^BhGp&K3N*GJEv526~DD?MXao43I_C0vHCCFw_@S&KAEl;eg"
    "rob8v=cEIRkr$+MsjTBZ9(L2H2B1C&K@nc9Al(jW>OFlxE9?WOb?DaiP)opB&4rJbJu1ayGD%ydT584n)N-rYPyuei3I}Wi*o$JV"
    "(ddczoK&cU#2BpA?4W5b+;9<p8zwIUv_|c*iS0UQ6o-gA&^nM|XFZ?Y>W@G^!q#XGz58U+b1VP{Y$mRZSQRt$X^MIC{IROs^8k`b"
    "^`D#bWl}VilzwvO!?-pF2oUZ6K$ZIO?$|}&cRuU>R_MCXKGoA2Su^Zrkwb@NHLXDR;=+0*=qZz&g0cGO$PlLuBDt5Oy>MCsWr{7*"
    "Xubg33)`S=@m8N{v5DKTBXSJMO=^^jn`Uzw%)v?ajGjFajF~vV7~943kd9r>mMKi*+8}AJNBs0*N_=XRXRepBk7|D)#YDk)#n@L|"
    "qh2!xJ3Sc!L&a=$H_pw8KT456GHEliU*SZ|(*zv-RWlCJL76$&P7~C<o+j9>qN9bI!tKJX?UIz#F+A(6QtxL%<}{jvQ(#p%s?pu{"
    "m}7#w{$Aiz*uCTNY$tCdU=*Q2={BWxm{olc_7xmsl}^6oxH8J^q0kTwlojgX;n041zZ-0S`gJ5<Yz!pOvbAl{U+ZpUUx@%{KbtX}"
    "??}QeFX|m76M4`fqU=9E?1OpSfal93!FEE<PdhGJl&88A<Vdaz&aW@*uW9Wg)m%7kJYU!*=X8oXWW1r}DlcW#$>jj$B)5)pIG}qS"
    "FK)5Gn~*ObwYLBb*01g2nSan!E|{L%!H_*20SdvHcq$}){B({ipPQ5_GRMpA4+f12#DpXUKrw+Ek^&agnO-Q_Tp1G6OD019lpRh~"
    "?p>8inSQdMPs*jaG81IrPi#OwK>>>F9c1$F8u>fzEIcSW0>0wjt6ep-fpU4UJ6a_HV1D``JERH&)?wA2O&xGt2%mo!LPbza-S^Dp"
    "={Q3Nt_M{ZNq()0zSU7Z5?(w;;}iSso2L%xN_1%kiX5~OnPHl2I}|VTiWj@<VnxgtmlmnYQf;JUw0C$Ksn{@ad(XBI$wf>*t;&y-"
    "Dm*7(C~RqpM{_4Ou6UXY)FZP{Xd9zwxH&4;O+z98a9<@Q7Xsyv{zr_&<+Y8TEu*SA!gHV%nV2R@%M>j_*&F+7i9+cZ8y><f=KZ4v"
    "0woUHCLGz<KHv|TRUSU5v^%r+kR|i7hZX`R{?n?S?by5-&>XkGuzbUoUq4H7fuR-dTErpXB>=R~w;@czAN(9Uw!~+e(#To0b9|5t"
    "@BiqmwIMiX_c5tV`8KA(>BQ=Gl*J6BqL#`|*3m1`1VNTmBvIF}IRg66E&zzerf`%kPb^W}sfnUc&=qwfZKI)<7oqL{@J;|gN%O#6"
    "i&;j$`7_r_iWabXg;vsmR$WiE$o)^Tp{UlOEF>@1SVHj}XNHeM1>wMCbV9p#9r($R1>VCKC`!_UcxWkOKLA;J&>=w)5|)-NuK~jb"
    "bXcN_KU4-7UUp7<rh~R{W_gs=-EN?SC|)Nc=^{)F4_KPF;9O$2uce~)qQ(k-r}l>IFg;AeMzmK5keX_5QjhE>!<7Ol#T8wnt?gr?"
    "11p&`V6bRw9T$jWnT-QH*e+=FUo%gpD<=4azDo{V^7#iT2(;ZfNde<<9p=85)ym(xi~aNO?b^Tn{GDk43oYjENNxkOPWu}E%=YL1"
    "X4&HA+yDGOH=A1h5Fj#~_ktSo-dE_Tp?Qu%+WN4Jf5v9g#kHPRj3J;hL<>)&XL9xk{k<f}V@&+DJuOS+GbRAflsU&HkDI%%Swj_k"
    "s3~x4hZdCBlDkRhG<PP2oO7hGM(F5Sik?|?Mr0;KN!CaAn3dQ+ZF1+!q?POP>yM1dWD$RnfiR8F2+A+74xQhjgo@|FvwKRhUrG7E"
    ";^LlxF4|sunl?0z)J691b$4}Wv>HvL8{G4%a3f(=>}V25H$RWW>TP+fJ5ys(U5{=D4cG`!c^K+b{sijmBrAcSJUX04eT8mx;tA(Z"
    "-1yZhWbgSJNg{p3h{=+lG6@=E3OI!XmF}<uk=G1rJMvlC9(%K`N{~z;MLTF$@}iSeUQ??fKGv=i4+3eDTOX=bzZLC$NzT-?7|pg+"
    "gkBPZ7V0kDqkTXsF>;2X2cee%Hte#{W@f~;Gw>8!G!)VT?-bLQ)b$y?vcgae$iaaPNOU~kU<OcLhWa$|?+XA}5?-d+c+z@d)_y~8"
    "5qKO5g!^`?$r8T;f0lqUS1=>7wW!X!qZ8)BW|Q8HQy6IfEGC<ytj-srK-G7;BHMK76ksFVJ{L3%X#U!|tBX509ObUmV{#T|9KW(-"
    "D(T=0)t4RBOa0$zj4QU8UkijQ=|%n~C+<a|&e2ltgoWTOqTPzW8D{Pl=@~ydBQ(X;j`Gfxi)g%^?cbw?#Ao);7-|S^OT02-!LHLR"
    "DkS1V3-3wVs-bnyM+U1QDqXlgaM~@l5qqgAjM;;Sn<s%(*c&APMv1^#6KwHUpA%=2dN}~h=k#%TCNW5^iW)fudGX}ey2tE6(|8hB"
    "8(2mSJfT~OK~ds*$A-hB88_SkdSnBEu5$t;00q*8Rn<HrUL<Gma7t#Rr+@%kE^Z!@v+9^=_M`h@kBNGAVy(iYpH7P;Wzl8=4ono$"
    "A$4R2BP~Ed)z!1=@aONrnJ?%@4lH^`r=K|!Vjk!@c5tFuh7Tj76X-S0jCN%5<E|<W1u<;oDmlgvX8X+H`C%v6%ZMK4V~tTXT=&%&"
    "JPTIO+a;Y=y9bA?Pni>;`5nRa+J8yuptkenQym}(TgYVvI&eEw+C_u}%wsw^sH?4sb`;|WBn47ER2;Tw$9V%CWOE^KySqw1P%hIX"
    "^dm4;+xa+Cvo8Yjo4#JG5i!eq>Uxf%5%A5P#Nh-Aqv&EtBnY4ih9%LIrn{dU?Nh^pK}jm|Cz0vM7>jx={;1dxLlZ)ypFtqQ;4Zm#"
    "n`2Td+>L!~JgnVe8N@~ThUDI=fz?ONw5>Vsve%6#)z%d-iHTy$`>Ll;NL_J;9O-urL6eK+aD8uwGZB`AS)m<|{{*I{1|Kn}O9_s~"
    "PY5)*oMyPsGO-=1IGj*&69T(c!QLdA3k?<`N`xq+tq}6qWrN#Fu!5m|#k9(GqGhTQ5KZYaLl4!GCCgsNVpfZABsh6YR}qG_5zrO`"
    "4g-WdDIJJpvb}^feZsNt%e^cp%EXC_8>X!KI6DdpaC~r)P1`HG-j8DhsLc~fZdolI1K2&p$vJ&7q}AamuK*n~X%i7OO;t=pnwfKp"
    "9p!shbt<IhiMPQtU~<%ty)7SxcGSCsSSHVL%3*2<Nvvx~elEhveA);8{D%>WEdTF+{qJ@mn>Wjdr!-S+i;oYs7Lf99HdiA0OU1W*"
    "zH+!EP=Cv5Wg0bZ8vbMr+C(e~uZ<1%_(zEqw$7yFeu6P*TZTuCItXT-?aW+TU-|;f66QyOfX_AM3%O}^eNvkF_%df*Kl;ljQY4j<"
    "X($r>bKmb$nRm;{&ur77R`_!=gP06|7~0xG_A86Be#{ayp5Tq>-cv~wW}F<lm&t)NA=h%x&R^9;U%blLm1WEhU9Eu&e&vc%1yrhS"
    "a9WP#HN%~q>ykqmvrGb7v4<m2Md`#JQES?p-7<IryUY8<!kW+zbTgMI=~r~>rIe8r*{lE{hYA#0S5%Ye$>5=x4TEa+cCvfDpp-p$"
    "YkDO}0-Quilv=SH=+>acj^g7Ae;R%*H8fqD`i_%F;2}`2mNN>Z6AOU>?Vw>KwCi{u`8#g9q*o(SSyQ`Gd6XhU=J|K)+~(T7f$^k!"
    "7wH6rD0$Uy&&?M(TPVrl$D6vCrke4=t!T%ftH-AykCvMhK<8T|f;0C6xhQK=iUN*N!*Mw>GfDhF(K!}?DLQPbH$KCd^6whW90cU6"
    "D*JFtl+>n}rE-dPu!}~abCJ6?gyU?T+l5-WP<1fgKs1|^=tavg#5z!79wf1Emk0o+I|X$liVUk-1*C|!m83i=A8$X56{pvo)SnM%"
    "WdQ+7Gd#>Bg}KdAbL+|TD4h6S71y%4A!qYiLkAIwKXU6MzjapvAe55+(<lP0Yt!b7q+P(CVQ_cH%3+geX24#GFT_<^%O?biD*a3e"
    "-K`5xvdr5;%x~}D+d?3=UCj>3_B}}r;H9Y|fTF-VRcChB;9UgAb4sfNr}k5H9hZEJ?C4L_*tY7F={bf0nMQvbw{0#6Bon*o7zn%2"
    "v`)$nd(=>Sr+yPauYJ#7M^ndn%h23-N-{u}ZARNVOWJWkE<zEN9kq((+JYE@nu;0s9>WDz+ha^f+Qgn=Mh8$S{^6;2RU~nsv(Gx8"
    "mrNqfo;~U0gMx_tn&n7^^m4>2mB<W`j+$+3$&OZ82C)1hiHF_4{0%Di2@ws&3U?V)`S4zlpYI0ATlxC1z8YE<R7|A?C(mPVorP%="
    "ZUUk=xi2`1ZNJqkYsW)|Pw8p_4l*BRf-QO&<@YP1E52t6iOh|yCZ;I=&BsDWd0k6d>R;|3ro6ic5)U~HK#N~mZhOMTnYwHzsSvWv"
    "M!#j@g;|YONstcm11O*>SM*+}4~1`ss1i5F1tq{WQ&k}%lB+7I(`v;FHS94}>e6ORt~OWqV-)>(M_~Xie@0z^nV?1LjT-<yMk!jU"
    "q(LXIbxkSfbdy4^XBe3W_3E%*9j&7>UA#g-BG?Ka=JArf1ShT#JtUk^kK>sb*IJ$A-2Gw%*H*E>N&)^nyY*~mjK*_$r#6P=sRfK6"
    "lS)GiIepN5fq*L^yp9hjCK)bLWrX`q@I?!Gmbe0zhkgLF?pB^hG@<ADk5r(96k~Q!G<DhstN`i1ixJS3T&pfJM}X^qs{Tbh`K|PI"
    "C!uAw9eAO9l-!Yl)S#7Afro`1T4OFsf{3G8$_E-Q&?`eKyjD?&>@Ej!82{h|8B?Ax6jz6_^Jw2G^JhIu7*9^lV-;4n)g5)T?97M6"
    "N4^5Ot4N$A-Z)h_npA|baY<Dnsz2=BC>8zlzYLv((#7rb<Sh8+EtIzD#rWw!Zz>q6D25gQh$vEYN{(2(f-7Ah&C&Kh)^5-|D(VUX"
    "8tK*SMENUyo*sP$;%d)DQFS%4D<bpc7pmB^FbM&?6D6^0V^o+5Fsm%Oajk}{DBOSYU#(?2XgMDAtkFSG;A)B7p$9ylfC%d)!C*P@"
    "?JZ>LqpZoK5NDsfIh@$3rC!aGE5=93IN$2<#zV<{+)EyLK)T9!p1ruYxUwx38F$`vLjpsuVa8C7XZNeiqNAJ}s>oUK+@SHwetT17"
    "^3&#`q50zG`697uYAJ2@R1RUxJ{P)P(pdxoeH^W3@)(?xasgC<8_C|(DpT099$QI!N=AZu2l#c-MFIPmiU-9AYM&jUG6W&BoI)jz"
    "xaIjKOxl<|2&^QkGKAwNDnaNP&JLa&#C)eh-johL>^jXl;XMSJuAGyUbbk7bJ&h8W+vn=xS5&jd_(v(rHTEZOFzrH0B+otq3M!Z@"
    "PHLjI!+Rm9E63*Owb`D|@?Rj*NrJMYy&B&7yN>byOq8*0%rl;5m#C}i_fm<B6HP$Qbd%y|q4&05rOOrGrHVy}O04BJlaF$DdnI_#"
    "wX)vp&jc;Va*UxYAS2upXoKc*s1oq!S8;h1g`81RWP@!cx>4YU-lC<kB&_bD!)$jgPx%g5DJyq~g+%8a*$C|gEw)X<WeA0VWU%`R"
    "ZJwODq9JvQU5LGip|WInTOr6873yTOgr@}#+2R%IKytR8No32x$%D9m)>4=R6g5>}vwIUV)hXyq2=2|MJr+8Kk81x^9CxrObi}c@"
    "ErUcd)wag+oH$O@GIZg19A=M7?wJ#&B~L_)i6s0kSB~H?k#4Q7*wDmg#~DuC>!|*?7w;*n<aEa#Nm*cg5;~$wn=64vSfoAYtQeu{"
    "8)OUMSdl(NApLTSp@1K<R)!D-N`NsXrL;5I);P1BrdF?p*DHtSPH*R4<2_>lyXzZRM{S-XM#ENl*hjmp#YJRlw2X7NW+c8oKf90O"
    "R;d;ezU~-Q(^S;+;s7zig9T28cDzCl65S<gSq$WVY<hPXc~qMCQ|Sjw5WfmnWOw!WW9oIO`Scrpax=I9#2XIKAnFBGg52q9Micat"
    "(y%>_sM0Z{YyG%3b&0+SsRb^l;S;qz(MJRw6CQ8Mhy`mRvUiejROil_Qxd0hD#!|V!}*kR=DGHCh!w+5&r)OoeY#eM2OXF~ab^|Z"
    "h4)2*!aUKb?&^Hn^d*y~3$P>2_BW0{<V%+A<e9-A(<8vWmqP)h6l6<_;hL=!D8#{zXiW6%pT<q1$7FlBrXiz&E~EIYh{kF8LXq^V"
    "Vor8|%mpymaRVhH5|r%F_%XqMj&Ng;21~pvT6faz%%$|uhbfwKF<_EcW(Sb@p>{~qG)$(1E;?xLlu6zkaE>!HJZVx<5hChNUas{9"
    "p<W`lkd|A~0<t!b9%|Ty!D(<b8vsA6_zZW!@Q3%u!RhnL67ZSnGCFuI`Mr=b@&to~*KxHwNe2t?53#7+sUk{mxsMYuwfXx1O%Q3$"
    "C+{7!1<6z8+oi20Uky(gT0Nt3V=u^p0IESCDLBtwae+v1G53=WZLPuBt_@HXp%X+gKIqxgk|TRC<A76X(n`<A&7;Onmk|>`lAUl!"
    "((jx6gXrbmdE@<p7GU9B=Voq*qrX`-Udtytd;a{@`18rqF*$m^!1qhaD&T;vreP!)5<s0j-y8*M-$Fryx<k3~T__CHMSv%M==7(x"
    "7}4HvKn26l);JTQNnN_bTvCT&AL^SH!oh+&wGWWDzD|HSXMe$}{<~@Ouf}x`0Zv|#uq<!Ku1J2P;$d~P(yfnwqCo%D!^RMf2-wR%"
    "?C1VU*!SiIr_c*YX|R-R=w%t0Zc3RPaipw!V4X0f;;wQb19w?mA6gWcx_1`|yVv^UvJsp8$IQb7g0JODy8|pPMb8&ZUB}=ih9D&1"
    ";)&u@@6B#|;4XNfw<?f$n^!9EJiXWSa6Tt{Ly6HJXvJ~(NN*HgoE9<o5oELf1<!fRzJogqS4W`NlT95k|Mp&ygv^QGD9UMm4)nBp"
    "rJ1e0C0?;Tl;oPo!Ldum%u~^7wd{#MhKJ|sdn#|wSBtDKkxSDu?w)&*2CDW`NQdd4!{;y&JV+(*iN2Vhas*|abJsklVP&$ZbgO!z"
    "!JcLDI*3kyEoQ~dP$5!W!AXVz-Q<pe4<6f@Z-q=!2J+-2`tnK_Sk(4E+=}$CI7mwT3Ecp6hqybe94_w#E|GbQNV+++$DxpetiL%J"
    "u=;{{#e1UnX!Zh6R#HTsrnCgOS$=tK`*?m>bKh|Q*b8t0jz=o$YH^wUU_UxcJTC_-zn6i}9(-yINl<9?_H0Ugwk_Hqxq{avgW)CV"
    "c^z@1hhY>c@)D0)zxIJIAm|JaSFyTdzyurnl8f=L;}>gDY<4X(xb;q7*X?+}@l9H<htc2M<9$9S16h~C2hWw3m1E$BeANmgxp$uy"
    "Up^lpxozjN8}ss?h%bPUP8R||ZUutHnTERiFpSiGbEl0-jv%6q5<RhJa-IBIVc&HCJ0f428^YG+d*`e%0MWvRXHPHqk`)sXHFO2$"
    "8zrkg>0;k1X|YuFS$j^bxD`{D9Ip1GR17T@u4$~@oE;T$L2@nrb)Xt8GN?(#(!%EL6mEg^olo136ieHY6^;471bV3)+EO@Kv?sUt"
    "aQB%no*=8;jO<AUXwXl59-S)p+MUo#afZYfZIC1l)q{_0@}X?L`o?aau>nf%arBN4@H~E@QpNr=MppucPKXvtLu%L^x_f|vwA2l!"
    "dTpN7u0@QbFE*IY{rnxEIC{%9U*W7$p8W7B*9QcP*?*waO6QQi8=n4WtYV@MZtnEK(qY$kzZ!aPq4KM;{J}qtf7)7AlRYOZv4w4u"
    "^gWW3kh!jM8o&%R&7mhe+f5*};m)PuK0Rhxeox5sm|5-BsBs3kGNeW7i$Jn|5)J!xDtBO6&9dPl7!nHxb?eT>D#{1h^gy;>DUOh)"
    "LG(gB6Lr@(c~pZ}5jLZm(x($?@O5%XU@2Zm+Q#ZkLT+oC<%}F5fk^o#*yi=&-KB9bo4)7+yaQWypg1u-@j$~n1mQ>`L{3`ze^QEI"
    "0@w?eOYx^88^s4FEpI5l!vAE42>Dy(raYM@q7&Q7DzyLyQF|6xF=%Gn%fqQhjI{j}sgE#4!w+Ly&?{k2NKEGJR)=R>88!3DgDb#@"
    "?||G|%iMD5X?o1X7ZjZhbWJCa!L%gg15l8YrIx-WrJwd_hv2k%D0{52QY}oEuC>cWDNK!F+g%s#8seEq<Av|;T^TA#Te#$XAhAM_"
    "mq{F{e05%hasnWQkqzg9X27%e|Il2TRC_c_(XA~B7k25SC{XDCbxrxt{}jE`m2oBpCYwN`X+Mj^R*GXnW{;Ic)Fc=lOYaArpQSlB"
    "OUao%5prtRo!M-EFvMeoX5o^WZ-_N*3E6;{nnd<x$rufKNYB&VZphQ9r@7V35jzdl!E~|3#Ta;?*)3Gv(Xjo5@(XP`;Auv~DRLb5"
    "jY@|jmL!zqYZWV+Zk5IAPxn})?k@9<rCpG87%1+t`kduPFAFTP)jR1hjVj{AK`v+v?Vj0$Do}Z{DXDBY2>#n^x>rm|0S0~Un#CT)"
    "7@ne?%S#ie-oeBj#R~7cU=~78H|UE&zy%$<mgg>@R~)`z!nY*e`kwrUJs-llci30R9vr4gr3)Mf?B(N(W;bNn#=-}_WY1c`Gf<Fc"
    "P=}Ipqj~JnL|UYYAxE%^lLnkOgrE8#3aS8|_*vp0a&R0tOM`B5NogF)w0xc8<a2s9EgueEPo>Pk_RS576P`%0vTvEn?9QSR;;<#!"
    "*Nuz`!4)~OuwTWp#%F&YeR7Ew0Lp(dXi;CiF4D5sq{L$JQZZ59zSSkQnuOE>8Vvc=?uao^3vdI)aT>Rz52<j*c4ZCIWzNppYr#`Z"
    ">WE4Q5%}ynS}e>VxS_q6R1v_?eHPO25_`yN9qhq8qej8+*9{(%T>wK=8-C5Dc4N}VZ-Fn$Ir6im)CBr%4vA7C)$FPOU8~^o&(-1Q"
    "PC#xIL|*^}J+^d~LyKM=(6+yXByIGu>a10_dPF~CnAr0qc2H<>NG-;(zi`HAk^5Ra_%ZFBDv=%Ro<BgJ#*Z<_qxl*xK*?WIizlg#"
    "@hACYQW;u3L1oyvn-+_TRPDr!@4a>e?GR*d##ScI5xeV#r$QUfHJS4}bp8a)2iv<PWtD=7?qnq%F8wvOygS02C1TOaazf8+k}?DS"
    ";$-3Cl3_CS%<9yFE2<2M|E$7V`K^`;c}K+}fZ@;BvMd0)YM3eeSyNvupX44%bNAp$?WB&7Ww(lPZiSbUT$*OJNEAN_4g3&#<?|~("
    "PE#)6@a+naEgs3HVUxHlK=_c1dV%QNB@-(`wL*jJC%|c^#p#D*7pYRL7RCG|?Tuq@S6=CyVShino)eo}?Eg3EG;%V^k{ynoGODG@"
    "_l<nZna4_gxV08JHpvcfQqM~ZCjri|MSuSDD)4{=FTVtk!Ok>L+)|4y`{G@EcC+Fh+$T**nQ(qWGOa{4W!H0TNDx?@WutB-&X<GW"
    "mwTyRVU5vvB=7K#9%dD=)grwfRjxEfOHBsGqP)10Xr@NK&eJQ98<Y`I>nAull!?ki8aYS}k5g$N3j{Q!V8PQYarZ`JOw9mNKaMR;"
    "2=sloKeYPxyLuUIkT1dRd{Kc#ylg2?-^4B@Q&wAjH_G7~r&bW|Zv;^uiJbnXbq8;UyxyeUq%O7qyzjKmMg_I=6wFrL$C?7&!Ru6e"
    "8^4HCZ|NE9eiI)+e$wbba{_v>Hh#!*<9;<6j>YODPBW63n{it?$C(@}PoGw-g4Fdj6+Je5>LukcmwuAoK)fkX@l6it39(kfzNTM!"
    "A6)Dc!;Vt{YpV6E-)bGV3NsT9FrdF^HC4+jO0&5o^O^uTX2x@ekf=s2;F6Q5`!1XQMC}i;E1h&tv{r^}+da?7RR=JH|ANcopyG0z"
    "Ng;4Bw0q323+0UEpPs+hkzNVxI&WWYBcTO?kINWj^m;;zK?~=hSmY6LZ^}dTXB`jbgx!f3{IalO1gpQQ&#NVln;_g3f?TEm@NSBg"
    "AUWHT(VAN#aR&|CXTkmQ4Chcu4c9aT(+N#4ViLuLtg{j&j+ikCW5k4T7yFB)4uvZ%O-ch^WFQ00m7;T9;k;1hHj)Wx|M(C1$3J&f"
    "Xo~Y@GjeWL^W~gHva(9=1~wBF{c=eF*fj;gYH!eWdx!s2mlWKKq*=x1FPri4i+DU(OAY6M0<aCbv)CR34dsHs-QwDem)bcQAj8kJ"
    "E`o?d<MQ*{9zF#26?C$KrJTK{TLGv$F{BtAmPt0A^Y20ulpxN{_gUgLp}A><MF$8xCnDMFB?%UF1dZkcT<%&zC}aXy(6cU=QQRo_"
    "#T$eV2x`p<!r9IE<b_kw7Lbs7H7Q~fBy;Nmrd~kxS`z3!6cD1;M*)Kf*xrn3dkwfOy`&uO-<>TPaF9PJb|0uDzkO~tlaE@zh>AVb"
    "dt_Hrw;xjc*FRSm`xWiJY&Nr;xh-?(<lv2TNyIsdlM^geB<oTMGalE;{%%EqG|45*>j-J<J)uE{`Y3yzDZWa@W1-S4Cy{X2x|2sT"
    "b<jQL(s9x)i07y@^Tfd6A}woSOd9vvfYH<?h80#8DorudS(Q)I9cVau!^f?l2v237AF;6}qm?*msEG@T&NBm8`71kQ4&<lA2jWfQ"
    "d8TL5v7Ho?TW{sWFTgS3wRv3OedOU(7r-9Q&J(fl!1KgSNw$gj>dJAp%}FamLc~`T2!P_+1CfH-Vb~+WfeULPLNOH_iv-OkLkx+H"
    ")Kah-3%w#S^#Sqdg>D7@Y*shwg2;ubGI@#7t75NRC0EIG8Z4a^(EDCbpTy&07ZjO0y;X$(Q?0|Gw@1|q2f#L0I`aNKaJI6Z&TL9y"
    "BkyPs?xIIelVsU(mn}KR_-e@EK58c+n$H}0OJC1cR?Q><I?vR%m|baujASOpIzYMZ9SY0}8AWC0NNKi-$+4Upb!*n`pdl*ISZF6r"
    "!Or7(L^L4U1EmEC9fWi^UlGVcOC8xV2kO^?e@FK9%!LJdUhxQ!YVPI4Ub6pnf{{8tuA#?b!w7nD-Y?>xfSw~GJyNJbZs1LHMN0XL"
    "HaIF~DhijP$<Z6wNo_}AysD^1jYBCrU7uGhxKfqH(0D<OKDifm2FzY*vG@GzT-c80FhT?Qgnju23@{YtZP{Ux+ru_P8m)a&kOPhu"
    "nOX^*wG2^T%@1IpKt&np<P{{YN%p+(ka!9w0fCc$WRjq;rE`-;v11|GF}XW9;gq+GOkG?GPeMkxlSojO{O5#Ngdoe5`cu#rIM7d3"
    "kX5C_(ymTcYO<A}L=w7KA|3=T`dBxa59OtsMso8I=Z@12nQ-P5*vT7!5bVYq%^;d4ldCNSjmf;c3#D=!v%^X&l?2R9Z7&=WRy!}E"
    "e9AkOe=Yk|=y+X&+7p@muz0{sT8{enZSuX=Qh9fUUjffi6ix1Ozx{0{B6Dj6_dL)tf_z4eMefq%md4{uwyPoAZbmz43ni32AAyxS"
    "H?o-R-!*`drRM;?0pg^P*}G-cvPHv>E~9xT*&*n*zZXR1V2IF2k#KHM;I~NG2-kEO1_>)yRK8lrJkm*kaM<AwtufhJ;khR1SljMc"
    "9M5x?4k1Ed!MLE}5qTGJ5Hv6yPHIf4p{abAHS2bCdCB`ZRIhGVm`lu{1o&;y#<WItg&gX7rQwLf_8J+Y;aos6du3t*ys++$8mNSa"
    "+2?F-e-J-Kv2&%&u(RlJ8(m1fhffBkam`a`Wc2adX7esO9qBc-D^hv6un05CUCnL;CLZ^1Ebjf&@eUExCoxoe5n2aF!Gxf`HAFJz"
    "TIZQoY8X-vN|UK7aBn?KrZ)b}@jIX4aSFF>PF7{?8g5;v3bnDDE=o#<fD@d`@vbdKDYaA06|3Ww-2YW<?62%)(Te%OV9u`$5BRPx"
    "%Q_csbJ)zfZ+TvwsYyk)mv_y!*IKGNfUye@t$E^-aFdmaUHwfmxxS`Z)i2FxqU_vZZ&mYw+nfeKql9b!Fs$SY?bU+QsONzpxwd}P"
    "^O-bwDx*%BL(@Edy9J?ApW}@jcme%UhwsT{4PD1>VPnkp;OA!}y{VKwXWNsgg7Au>JZXCbKPb45C{IOVIa{P&_G3;k?GwUrNX}MB"
    "xkW>B(Tc_y>zj}48%|Jsq4=cpX0vehuSEtymPG@jE_~0RJouuG%$X5(<2R}K!g(J30<mtf1;<rdWFmm`8#cwaE2FJ4LQ85!Quxt}"
    "#HeVHX7|7nEU1We)dN(q_EbxDK)*o)<<10m9~&NXwBd25O*W9vUXY}pazZL5g(q}8N+H(bDGeCPq3(q|MyGmu)U9|QYP8W;)fb4e"
    "z|a~&&Q1+VHn6oULA!%H?EyF@F;Acm*_;v`j&d$c(^Sr8E8FE&=_62R&m5!w%5A}=dP2mKBw?!I)QF$Nz!oCxdlB00^IqrVQc0_g"
    "F%?ol>0odwU{ZBkO}p#l1>cD)r@iV{-_ofQ%;^wZ1pqFUQgTOxztmO<eIq84>?j(#f16f$gl{vBA1t<8Ac6neyPY)~i_wK#<)_cu"
    "A_ic-bzig9wxFi0H=Cb-v;X~W|N9RX)HXl=!T$G;Y$$Jj{!@MY`H%K7KmQMer_Im*YXAFhM_AC?G6vkWUhJNJ{_lbE)&I|b-)#Qp"
    "|GmlPY*T!3mlHtYKICkeYc5|@u(wm%cOk)w-!~ikb+@v|wyWY@QJWo-Vxq1(2OSKc<PFswBQQW1b|O12%17pS=~g+OrU%-(cJE9L"
    "&u+4-Pd<E5Bwg6jP>Us?arX;Y+N-V--G73xv65R(GLl^;E^ML`;8qMMwgjo1lVOj(r8Y@tZxwLByRP_AWebtm>;kxNA5kj!-k$Q_"
    "4T;jS3=A%#P~03eJ`$-O^kXeMfGT`>1IQZrAubRUxQf5f`Y+yMfS{1StopJxCa{{8c$WL0Jt+h!L^#U6+rQg0;qzjH>l^zu{AiMo"
    "w|G$Bx~QdHA8A5FC3P2LFEcRyPkPLs5(sD+-Z?7v^h1|o>*dV#(p9h{WvUIaqCIEXA;~73c}I;x^Cd$fc%dfVBl5l0V`S4UP%`43"
    "dL?=yph?+tu+Mcx1t_;e21;u^`9Q*f@A0D%ufc4^mZiKED(IG_G#0?+OUq{qiA$`?ixk+{0iq;Ydei7Qope7lGuCgH1|+Hn`2@P)"
    "=n1)mA94#+!}bGnx!Jtof#JoYf$|1G$~QQGOH9IdS_85ueg<^Z-U3IwD@xc!U|NDPLqWpMjzNpJaI??C@8U(c=0wpQi(*Rf7xk?u"
    "m@uH%d6=}#25O6-I2P&-_)AM7JW0fk()z8X7na25MroQ)<Jv5_&`GgbWePwqgV!6sZ996qpmpy%$r-?2w4)&|-gIpBQqYCC(5{(y"
    "7S<hjz+n)gL3O}3oCjJSM1B@%9HhY0fd#!Y439BIrD&H^kDg_An!}uFs891bN#=rx){S8RdiqAG6&!JOGbOAiHtWUmzeHx-gIe7d"
    "1X*@e0V*cwcs(gCt$-k0k(&}o0rYaL`T6?`{MIOo&BHnJ7+r|NCVzGs=29T%9~vNc=mAF7?f|9kL0Ea0ttw;-xq8{7R9}@nv0_@S"
    "ZDn9EFg`s8w`8zN@Bo>MairjitA;=^pk|LKrBxRGqZ%9|4TQk>+b&BXc_zip&^Q}Emtr+WRWLrJd_D#qNj&YWDR>aKFjMQG;OLlh"
    "toT@?s3koJ0=e1#{Pz!sK|=>%H#f9}d4;e;Ni{X7xL{Rkp0G*?;5u6=baKl^F1xpaJYyVu!&ln*Z?jt_L1G=s#-6`iw8ue#;93MD"
    "v7Tf>3$h&?k?epeT#3e>jfJhw`8p$b+Rwy21;Oy3%R@FddS@6WV|5}k@1^hcx)5ca#}+9i(sWx;7XpSmL5#mI^zeawb4@Xw8FU@;"
    "w(D>c^X1yb_a^WgcEFeNE3EDT)SLDR<Z-^)Zw5AUP@7m0FU)j>+RV=DAyP|!s_`qp^8p`kPYYrmyu_i>w+#idh_e`&m5M0{PUE%x"
    "X8%E%yU@Ap9KWj}7TfM>A(1^efL>4lN}1MYn#~c#EZejl;O)5ax-2A_fQtt7jTh)s$CjQr?&M}sGtRb)(C&KoF9E4$H`Qg`^9rbF"
    "cn;I5;=bzxNPskH6xVYIrEd9^+d0CSlK{>eet$U6>gOy%ra*ubuM7Y5jw5;)S_i~7f*aWQkj{!H)`fg5`%w?pzb>C8E{iOJkTIUO"
    "pyspJ>7RgylF=s!USs?EIP<n<tq$n5fCgg8I-hqO@H#;}sj}^j*CAB<GtLwBU~0bC>;=Tq0_0xTW0nFB@1QA&a=$~y$#$j38UDJT"
    "NCDUlTm_*Rq+N%7z<+~iG5|W#Iq1-KgM-4Zsjcie+<YfwPeD)ip~&efiKrp-$Bpccj5@aN=xyAPd)av}*iKkIEn5}bL{_d}*FMwQ"
    "Cf-IU*z<a!5`;py5{(=`vU|rrKJHBhSg`6HRP<FUuDsqIcC`3uyoh*(>WVszPuz3Jd8#IT>yFAkE3GH5)6?5?`W+ws4&}F`Pr0N0"
    "COZgV0<_fksrk)aw*oxUMA(;W9?tgm`CevH^to*i&Wn+le5wSFSiYHkQ0o>WKN!9&hKS?=cufZLvYN#rwJwkq*RGmlU)lL{NI=Lu"
    "{Xz2f%zIizRkF7Vwj{Aa|Bl=5J1%g4<{gce%;L<Q673HlX~q|fd4k>{><;bs3pO(OUbX_{fg8zer!5)6b`t?@H=x=12Tz}hQFY7D"
    "9PN%2hWJ_~O3Q|dX5ZQddxG!)hQCM$tq0-~?;FMxseLnX)y-TWGqAk)CJJXO{Q7GwJ&@u*TllMRC4FBwduhW!PQ)I9kd+X2c;oJQ"
    "dm}&la;9c^H|ka=PdV(Si1<AO<$E4&hX9hUmK2`A!M5PYz-ER1Uu1Y0cpB{GRB1uP=_nRVK`hFXtuDBlfI4^7MI<CI4sCHvbe{YT"
    "376KiZqsT=MPMFZV~G#OfBvxF5UxIx@;g47F*G&+EQ>BV&3+|+hfn`Ix`YDLVXtv6b<;Bpzwp^pQR=q4_4^KhQSzh0s7DbS#^CJ7"
    "LVgQOjz&^YaQNw~{=#o@SI#oAM!(}ZMFzWuOW9w>Q2AHvtb$+XQ8+z#F^vb{W7HwLpZiI1M$4P4s&DSzGdX%iw*>lh0;p9lp2FiR"
    "Jp*8bs^vcQ!mDFQfZh&2^}QksA8T-;)jhlZQfO%G;{AHK4Ec|V)nVm=EN7k3+Jv^>W~CES&EJ(eF1Qtug`-2Hc+(VvmbaeDDXb(e"
    "TP!-uxfAx?`T;uvqjL}t*H^cr0W5)$<-mY|T1W>9T|816LfIP2fnZ@k!q9gTDPLve!zFSivt-}*>zTeEMA+ejgwiKkU)V{^>_JOA"
    "g8XGaH;)%i#L+sfQR~?*1AGQ$$}6oVY}aElQcQ_ZgGFL#{=~j2bA6gG*rOhJeWTc8q)TGPS8(OrLKFM-CiamKR}>|C&)@7QnteyN"
    "eG`#Gz3OKz5MmExKdS79gVlbJ<=DqjyBB~VGM3(<+c4254||92Lu`X{F|>Ypd#JrT&lC5{o}KhmxF8|GKL{T7JoAfT*^I*G=^gGM"
    "7a%5|xff(lF>;mJ;}|D#x*DDwIBPBQ)lJmGEp}^yalY&3F0v%FBHxV-9{GS4YOF8=#eL9u?@w^H`cI_L2&DlFn|Q<BL<ZZ)*ZZu#"
    "rF%uDyAK0BGru$20d0>@^t;=PbZbPAQ5d|nS8n+}_UZh2S2P<!&kbSG7*Wg4p>S4Qw0!d<sc&g;X08$3$6@m5Y-<j-+)f(&i;`@4"
    "M?9cg_h9gsLzoJBD>c3j2W*M`1-w^FuYgY?^#H2F6QeC<<(PuHH71K>;FF6JmW-&$C|5mXioyvBB{1Kjk-1oge`f%UEJmK#3zB2d"
    "6VLYa50;sVZ2FADY+#c+hlf=5Y&izENn)J5(iQ}luIUdhGhVa9JE|T=N{|M4guOW2mxt7?Xy!jd|K{vW(26+}M4TU3;M-cr>`R(9"
    "-K$)fY0MG120;t7rH;A%7X~vJAKdyu*b7G5p+0h#^0^}*dxm%RBS`7+>zE22SQ0SAmJb0EUROL@Rgf_xWR}{TJ8orfjzj&4NAjd_"
    "W*MT2h)zpt*RUKw3tn3yXQ_yOd=Ih(!>J!pJ10~tMvOet!85e-;ym*q=ly)YLVC0!aLrz!YPI6-XFpJAJbJ59p<sScKAwwctRtgi"
    "e~DPyHXskwZNNx$K2FRh4l14qQh|~K?}AsJb6#Jx4~N}q_+hC&FLgUpTz~pv;g)Ep3mi4wPmo+cCO<fN@5)lr3quPmXU6TyV9+~;"
    "99E#&<3Nv=2=f06SOZmkT6Bo>jOSfJho!t9_S^PY3_w^gdvuOA-paB*Vn(8D+m(&NH_)>x438>ObS}<1EMfdrddY;9po5z&tk9_z"
    "oGry+vTbigPp4<=qw!1^4-nGWDk*N!$2!?|7~BTP3feN->ePbax@%CLviCzmoaIm1etl5;2`C_CB@GMak3uVZ2URPzK6LMSJ*DCZ"
    "+Z%PHdJd%I4J4Z*XJA%=b0eh)8G3N|%_(h|+@F`9m-C=pl>N<0%cDs(51=0S0=?JiLR%uqPNO5jpKj6h7-S6z2&bp6kVIjbW{)<u"
    "Dthb(ZgEHz^xogiD~I81_;|&|H-=5z=z7!`!9L}%tYk8#J%Vl4sB%lSM9oK+>%Vr|+gVE9+~8ofliz(L{wM)+s#5yiZ^7>|zo`zf"
    "Oqb(zbY8Zx)Qdpyb0-ukq`>%mEl;h~3et4-#Rniz@IaAD8oQF)y~E`{2heXi+2b_P2D4DL!!3<ooZUMknWZR5FjywYL}tgNB_ocG"
    "{g0^lst^ZZ+s}}K0knzk^)xy|@sl=jHP<KVbhQAQlOFA}w;LEs!I^5lh;Zc|PIp{i<C4b7bw{IiVgqhO*ar5|@~MH%hW^rCLL2qR"
    "D#uwJR$gafXm4S+OHqI~=j9mhj<FB>WeQlUyQt)CJ6mqbJEu)?r9O=muZUAF6%eiPjI0>iUaP0?YtHy5#X9P7p|8NI4($W3TS!n9"
    "+^^gs_9Q_{e|9$XP-O~rLEqcsN7zxYqMLs-))QOS4GmgU;h{l%Kywc4^^$BWzM6+~Vmp)@p;31hgSh4`W}j;s%R8-;>`B<qfHQ@!"
    "#83&e$d(*73O9xmcnXqBiVjh>t=|!K$6l(CZHf7ZW^}GrCP<ajLvz52{ubSR1uYz&9=i$n1nd<^H>oE$GKM@ZLgx0Z*K^atnfrmF"
    "MRL}1(p^S<4FtVixM`+!R<Oh7d1fWUpc7$+06jTNX!$rpYE7~=l{X>9540A1nvjCxvznO<$zb;PsZOiv((5(V?al0g7xn%9%k7Km"
    "X^p^neN?}(#(}_C^~C>vQ&~Coyh0^HL|;-^X7IesQ)OjFssyJ%dv$2f)!rsx(U=_`S`w&;rld}B7+6wE4urpx&+3QRX?H(b{1}o="
    "w&R}0yYBO$U0q+(AKpvyzDU-3?_FxJp@WRc+i!%5QqDFVCj>GKG(?p#Z@v_bJV0$(ePnwPDy10&E7#8U!pz3;YMeaCNCEa7BsvKr"
    ";nd#?u!@$s7LBDW-$`ZJqr+L@!z6ht?S5CQl2%oY-T@<z6tiyjMP=gH4K?X^U`*BHMB?!QM?3g+R!oz)_g(Ttk2&`<C9Wvl(8y2z"
    "P}@y|=UQ2T_)1LjGuA1US0GmLJt7BtnV|N;MBVn_3u<Q^3n=cNfBu`z^Ur^0fAsTrkPiWp-_;|fvp%xz&wm>?+n@ggvF~}D*pYmg"
    "kT3@UHXyX19Q6|qO+`R7h}R57g2B-F($?|3AWgdQra53bh9>1ma@txNn8F}HdZRc|W-L%@Qt=>s2*4|4F_MY!O*xr3HGZrUHEC4@"
    "JKI-3v@^dhI=dm}K1n+sLiIH>Xy&Ybelhz$=<tA5_w9c4$3myL+Zz(CSYG|((VV!S@Q=TTC#A->9g@6&gBs7^VqnHw5v@9@8@IbA"
    "ieXo*ZQtbVT6wd2H(a@q^&JT78C*xd9I*aGQui9q4tdkOPH_;a6g9kNXrt%B>fbSFjA|hbWu4N{|F5lYZE_^Ljw_%Z=$T#VKNe60"
    "R5c29vGo8N_#{%YX@x@}%W^ov;SUyV`9aCDMUj$dilibuq$A`H%h{hm{}P|fJhy;eDT2+NneGM(Rrj8IPM$oOx%Wj-pD~l_EArIG"
    "(eok4^B;LiHnmD0vo{^o-X_aqiKUXuvam@hl>R>gYmS#a-BG`rpiXGk^z;DN*a&7KZ9(gx9KGJvC^4-10P^lf>~MKEM8?#cde4Y#"
    "mLM#Udm5_+DptSxaU~W%n&3*sB$k!47tO1W`E}82;NMCIdq-x4Y`E;^GaCTa4$Z+9P&G?JPym@#Fa=Kso%B|X^bgP-1`0eeEp4vC"
    "TS88dWlQe1DDpj4=D}0JhxVx*H9FD;&u?N6vI8XoOxBp2TgHy#kENMCpxJvL%4clR1=T^^c7C6^!!v?D>KZW@&BvMh`Gt2NpH$bT"
    "O*tx3D|2a|t6P`?GIPY5&-L<!x<zB@Q_pUDD&+5=whTKTi4QLz8}g#vtN61-CfKhF=T@_UlbTe6XNt-VGg~v23T!rTaHy9L0jnf-"
    "kzePEa1@2FCM|2iR9*rV!IFh>R0JFS9-{0~PqvuI%?ED4%<zF^M|dj>TV%eh)^}cxRa9$xVZ$=t<K+dn<9z#V0<hlk!HB`B<+~TE"
    "eAUm5#g{tLm*w`-TJ*?Vc-whR<ca!vf!VNt;!$C_UF?pHkDzgbN|}Hl+&rrukXg#nhO~hGC`eq$%tPc%1+-IY(<K|*@ZLO7`*_ma"
    "sG_88@vw*AU>uCM86FBRs-O5UzHlVTD(AC$4&h)QZ)sY6xG#S!`Y~?hf>lBB4pOhwA<65SwbGuUI|n?Wm(}_o;7A@}rCx$+FaQ!J"
    "q@2wXjJh1eD(DG7c-a9CD_gWhKgD`7Z{r$#VHfx!cz-x9F&!Ool?Ls!{Mu7~>kFfwN-0BnC~#;L0ZN<)@A9+`Q#kBWEQlPkzy)T>"
    "&!Oku{?ZF)^s<zW3WH-t3@5``!DAL<;-Z2mS9|fQ^6N!Ipa5M+U~t#uny$z(fv}zZzMe#rgYhWrwZSScZ%L#{=l!0csi8A?dM$lI"
    "!;*C7IULC8CSjj`>}EY9z3wHW;M9)$lA@UqS-d4LB$(VHhUDv+nLd#VdFWsWg#FA+#e_ZZYUbyL_eI12+M2scc`V&aPF#yzWP}v2"
    "Psvd0IM$g$N(owOs4kz|X3M_xU5V1C^F!+C=Qzj=xepq|$>MS`&dpEEJJ43rdf)HtNvoKq-v?XTdgw7V1R{Qtb|pSWEp0EB--OZQ"
    "$%+hO>YnGl8P&5ljHZ-q`+q=M=D|sUpx3#@SK1J}RHwM}YzH(}CMC9fmXs+1nMWcM^vz!2oAe|gD+OtUZ-IgWAAi@r4~_{;VIKgi"
    "06Y-^C<47B8KxB86-f;rArs2S%8Ys{B{)p+;lSn{Z0W&t$i*C>4hrKR&<^Cs`K0%oIXNwDUevqGGPh*8U3?ZdoYy;Qw&}o5rq~q="
    "ln1ID1KfcFY@Cd%Bz!mSfV?MPEFgZx<EoHoV7K~GF?gDVsZk6HXA<)EFHvr{)BE_uE<JNR>N!}p<S@9m>b>1_;mBwLON?>(=YmX|"
    "rDbdh?l~%q+EV#4vMRoHC`09;u7%g;_I40mBz7vB*OQcdQ1(MKTa+LRbvj^4P(uSx(bzd>`tNDUKJBwSb(v#AeyF`|AXw{7#2w#+"
    "nb3z^i6@q2bK>Nn#X~&TF9D^E(<9As5)Ee8mxZ)>d>AgfjIHdxbvwH177b8Fx#yBjh3X@bOh3fN)JN#hgvO;ks7qgrLJh7I9I!OV"
    "GitW!Ba4A522g=MG12?LAl8pDi4^anoE{iNE4)ou3v0fad@U6D`M5v|8xKP48(??h^v7^z#i=PB7OD+EeZPVt$_~IyPk;{;Y{HYU"
    "0c9rmkfjDQ(&>pJx4x9S-9j~pZ5_T;TDRRhpf(#~rt{+HG3hZ%{&_g2f%)J1TB;i}4Eh77p_*@1U<4*(q)U~^H(F*pI@m{qr%PZ&"
    "R*xJ4LQtdYe6*Qo#7#ISn>+y3Sd!>K)9KH)Pw@O8?<&Sba%7((Mk33Pp>!(FW+@f`Dcj8ptMv^R!7k6;F6a#2#v<yrS}pSr`%+%m"
    "WObA7ox+X+>`@I=%u(jOYT)<t0`jLl0ky!>dn=zm+c^`4H3h=LubhInwkTS^iXF-2AhSvekz6=ZD=^wf5Hc!Zlaf9?bfX+B+}ouc"
    "Yp2@oIY3X9it1?`P7d9f1`{+Q0rg<u8fy~SoVp=mbRC5$2@$w#VZu=c`#={CRI(KSAjKXFn*xg^Y7&LKgzH7^!Vfp1v;b*BWB(7g"
    "-9(Ii%3E<j+AePYY|rgv28lo&RSG@8i^m&s%mZVhBQ=Qz$ajI!*7ovDfLjkr?20op7%;%lc*6P;qgfSg6LyqAeoy8oW@-PO@Diwq"
    "CK()YYK!ZOQe>DG87cm8bJqSCD}%H?FhiEyDj+LP6fR^+H56UHj4*Go+D^PHMak)Xh6qziIHh!PFqeadDmUp+8)efuZHy(-lvj5d"
    "1#P~<5~7#@o?>v#%_E5!n1VxxnNw})MDMJ)KiUB@`RX(dTxWJ}<3NTrNjP%)4wDa8F4l<@(FCYlP*I#Q*dq`?N=@2c7N~7w4(Q5o"
    "cCXM(1_<m>o|@uR@EY-4-9-E7b*EgX#jn8@AV<_)eI<hgOz(7j)*VHsTojIKf+tXZG3)`rvr|qzQJqDkRtdsL&_05~{}e9lR3Y|}"
    "Z_zIBQU6g_NaOSa!C|Q_wN$;yL$rvestnFXe#DAKi?u|@n9-FOly^Qp4eZL!4TrHG2DvoQugrZMIdkM*;QdY`baKii)m@v@n<Wi%"
    "KPfoWvU5Vay04>MY!8~e&nD@OiyJi^hZ_YBpFpP#Rb3qp2Z)278Zp;Sb6C5EYN_(XI7v#4;!GghbACz#4T0(cP&cJp9yVmku|nYH"
    "6nd1JqkBen$mS4^t<d90pY2cXzZp+CUFO#{GPu_hsP$|xt*K;`^tY0^sN3aX^)@~d34~hmIdmvH%+NNGNjB}LzQV{v)#_uzOVrL~"
    "XxF6j|HPOe6lEkqgi4Kmt7!XR4j?M-mK0lX69-9gaVSqlrs-?g0-)~bBu$%nnYPLK(_Rxjpd0mQux|#9?1(I!?zRg(x0M_Y7=8T7"
    "*E5>C6OTF29(eRdF%O(AnWe;#(r}PGNu5s(YqZ!T#2^Mbjc<}N8Q^P2x5&!fVltR(L;-|z$-&?#4%2CDCC=gE8x6MrC1Yz&@h6LR"
    "a|^@3Q*;AL=d#r_NGT;HuAwK3Tld<8)X+u2(oz1&T~|_$^Scpm;Kzns?%4<5bU|p+O#2n{2Mj=JA_VG7Zdm0LgefgiheUlH_mKkZ"
    "(8$G3&2ieQUO4>^KX(p~FwI3f2M%a}Yg~+k*CuVuOtTM`vABi6_)m<BL$TpP<6{k>*ymi|j!`BFi>$H0F!~~rfowD+jsjPSMr$a#"
    ")lu&C%;~ipRGh%jSx98(X-1QMr%Ypa8qX<Z!GS)F&s)8B)o@3xXi!kJ?pflYw2%m&=N=v}@mOn)wWeE*UXK$k&d;p|67gcv$3fr}"
    "xzZ;p>s>QNumoDfC))g-Ac4iRN<Q|s-;d-f7Qh2LpOxc`gH+gEmCY_x8G(#a)9^;?48{r0*CM?{So`!7dxO=?DL@P<R!=jCoIRv2"
    "M3P#$|1^6`9GP)_aEUQgb<Zx-ocuy-&($E>@$u{Y`S{~!|8dOHyHd{@wi%c|23x^L8=-@==D+gCE!V|t^R_+`=qoi2t!bwdhnLs$"
    "2|jG=duwMza)~3!l7Jc}Z*HcTM%ykX%DejMNl%{OE2H&AOm_Rj!b24G#MKZZ3PrQGjHS=QlB5R&y&p!`&?#WxfKDM~J~6c2a0)FS"
    "f{TQ-i`V&LM?i1Z@}e_=Bp>?14qUx1;$%t0b3VqjTt~e{$5S+et}uuz%<dk?VxbEZ+>;fkQmbeXl}pu6qqq8rm^u#I03R#1Ut8ue"
    "Y4B|eA;&^`S*Sv>Bn4m%B04zPqxacvKD{lcmQme8T<wMlypl@XvRLLgPneP1O;ou!K)xAq=LL0}lpQpfS03>S4TiU^V!NOKqN6&t"
    "=WBU;g$F9)&AGfmmtmk-Trc^p){_DbJWDMT%VLHUG*AWTux{rXhurQcAqNb8*Cz@`!mN|C6?guAenB2#doe2i!(I}w6gnO3iv$Y$"
    "{uWu5I1M<oP$rmN4^YbP>oLl6OjNyWSJ1cx<etE11f=5C2iPEl<b~1%7R)fVpWkOHl|gK#lpJnLiPK&KyA(N{_2R+(Sech2`r)0J"
    "k00d3#Q93PFikvJq5V+)BYWqBgk5P(;_W6F5V$@U03OL5&{!$sk8tt7*3^O%+d!i8*$sKkhNrT8_3~|F%Yy=BvKH&85kYOMX)%o4"
    "(Vm*FlWOMDO|N{Cb|N4z4>ww4xcHkr9Ezo+C*}%}yA3#ogRcS!_MEi-olhVSO57wXysV_M$Mxwi#_0aLlMCe#D4W&pv@Sa+rVf+K"
    "L7YLzn5a-+4-`fe?)bvmC}^S@fL3&~bsg%2Ow<&8sfya*?k_=39-&XT_hr0?J^Ye~mTD=QbyiLg9uA`JoK5RYg(f%+o~ZoGyF+Wo"
    "=($``^Lsl`-fCB#B(F<OjRMl?w!>`jjA4QgEws{Tb|xD@I9s|O5IO9LQ@LLvz;dF_JN5C07Jg{7WrZdOUEPW%P|C-y$nsP&xi_|A"
    "npL46x9^8N)Z3AlaQb@#wXx#jOmECMUtzwIU+V*OSm+{^1tz7L+{SOfin&#fq@kTzhhX%3w6pL)G9;cniar>_y+pNS&{6a|7Bsb0"
    "T{X55D&PqN`{q;WGC7bneT7<I@M;QN<NQ+69}O|>D^QnLe(tDogC$@Kd!VHX(rG}}*d-lB#157xQM41L23-xj0b-hWhMpQG_YXmr"
    "YLUG2l>Q(MKFGipFuq0Oh^*vc^`2}bZJvcH5?mM(7&pb{HWvmFR&^Mw3UW2I{TQ8nZQsBnEvHiT5uX@t1*1&+4z1LaQ%KFlH8hCm"
    "RzfQ$Ycyd?c`!-fyq1AwTh>EPk6OA>7~sI)2i2$^6}F{tjdEvPeVC{Ojjgwl+})1R2SU42%rCehX_k{@+TDd@00E7;9@_zv*NdMQ"
    "F%G!fJ@N{-E_OfnLF!c&Af;?GGK3)<94UK)vK%bT3!WNz;F7r4!P=LLm3AxM&VyHuJsP4>^1QcXh;kSJIs*Pp1Has~NjgzzMn6lA"
    "!%)h3*4@NC$yGst8;)f(NU<s~3fnFjVP>iDL)$p?dEHJ7{TDR891Vbq&=e^6_#(wFMJ_p?Lm>1-9@vo*{P_rAhR%wb-R{`#x=2#~"
    "5=|m+{0pZS)gI2!L_-@wCQdkWs@5GPJ_JI48I)t;Br=dZ0RCSI&F@QjK#pr`_U>VORcMqdxS}<M^MQ<X%xLC;RBh>>J0*_6fWzHv"
    "t?C$ttAzwKE4x}d$X|MCi6RxdLY|3{yNmT1_C^$^*p*S<K8+ZS9UlFjB9XHM9MfHgkrO6S%1S?Q7loF??lX;U8YIm2KcH#Tw<OoF"
    "W>ZbhQB5P@e0!7WYU0WbBmc4O!o@2&2+O^x5R|GMg=B_ZGasq;3ov_V{f4f#LcyZQjkKcH^X@pVTzd!2ktyn&IAF{IW*-eoU#o{g"
    "jh9g4Lo9byt-hsZC;b)IZ+Vv3>8Ptx>yjGJH0`6~DdO+5kT(?Ou3_6Si=y>2QX`I6KoBOKs0r;dwlot2_H>WdWzs$zN>9l%xC#{x"
    "09H~T$*j%|sN7o7vIpuG68bnv?1VqqMbzyqBjLvxo=NalaxVwKC>c$s>|wXk0?!8WDG@6{%Tv;47s5fs5nxKe%2(uGYKN-{hswu|"
    "@Cetm@RdZbwPTrpC<_Dv<@SlAw}2th7qLLhtRiP*K%QSsF6p7$T_uZlXP-QM6p(8f*C`!G0Pu?Rogj%zybR<>Gj0aX?poS?*S_6B"
    "EV9yhO8Li0B5C}{cWI7=<>01)yIVL@7#0B(I7FbYRNkVcd1L1Wz4r1v$#bxXp1)Z&pp9gkgQP$vh6vviV%y+?#}v-Rzg|i<P)o^T"
    "*1bou^wamp=MS;gML7R%>ux%nK|!@}Acro<suVLm@$=TJ#Y&oX>9Uf>xlh468OV}PPGNRtzuBiBpM<XNT1GF|>jWu|%nu+EswF6n"
    "@Q+88@|w*{t*D&IXOt$q``>{)TUCM?Iy9P~>b(s&<ac*HCtA`|)t$*bA5RB*6@=@7=X>Qq7W{<f08XCtSfbFUpe!b?<>ri}=}Ix|"
    "lWW{|<-UC5Sz{0Tq<jkxN8AM3qJ!v>yXc&#&HYkdL>FqBL3we$l=raM{KzuSuJ!<Ne~_4Es1|fu(3Eb7LUs(fs5+<^FRj%Lvv)gZ"
    "kn_>K^0x#Sg=lqC(EG8I>@3ubZF6mFNK-$|?Gt96_E6e*+Ry+aJA|`-Gl!m?<XoqgdPMiqrL9T@N5&57j9HR$m*e-Q(aZCRp376~"
    "%Hq6Bpol%E^71DmX=7?nwyy!!^wi@&$YLVzN7h-C94q)%6BVLi+vd8u2z%(K@DbJE1ifjI(*XjnSD>DQu{5O+*mu<f+DYXWZ)BxG"
    "EcrktaWg+x6;(pn9(){+MyMhNyXt)D1&*$HM`_wI+JY&WY`dt?O40tFo&uP6w0Es9=*aKKsjQ?yOcUg6|4cIDkg3mNd^x&Vq3$$J"
    "(wpOqT{w85jwwxuf7=Vp91=k!Q0;h=QfccoxGa5PyPc%RCR}<d#~;*B$a~rjg`F#M<u#7E47F0;c3wWCBf)=e^(czDqlXZOj&pkQ"
    "6#W03$Q7I^1OY%s(zW(U$Vup50!q^=zx#ftIy0<>mBza6+E^YWBb5(J8k=Briw;E0%a0}f?d=c*EOgXiNmmZ6=sSP_O`bwTUN4MD"
    "7j|}l2hKW1-5Yyl#2hxlq<}2jW3Rkz8Sc@O=9&sH<;oY2RB3FqZfo~!5F}qKdnV^I9)Asa{)VGmQsi)P-|c{MA$jSdDNO#B(56T!"
    "v`dEp(YA7^Cm}3A4*9^>;%N_kNq(A+u2Y`Dw~~m4Dtf4qPuWTQ=||Ayh%j^4vIp47+h!V%<*k$xiCRnU-Ifba;Lc@Z2hmV^mWqY*"
    "Zr4hItxF2mdSyhQ>XuwTA`s@H)mE&RbZoRcx0UCB`)@heR{DNohaKlv-yR*2ETRN%hKeGcFRfrKCCtp>B-K43<1INkB|jlS`d`Y3"
    "yHzin=|}GB;S}0yrBSRa?c`F9y%z>ohl7$hOheuvwmFRMN3g!$m<D^cH_}lh)#wDETz4%+@A*c0gR)|~qpSV<WOWbt(Q$Oj&#n$p"
    "jqmtm4`Io2!(SA9x@Ue1I6a|CVDi3=7a%B%&dr7j>99}2E(iyn=t=tOerm#5nISGdC=?YQ>H~g*`vncTAmKjY2Y^8(v(6SAhP_g_"
    "UUE;K6f|jJ3Ht~Ei21qUs62J(re`tYWb>%AVdFbcdO}VGl)oN&$k$3~2>lNnC!7W<qT8iQ6LX@P4L*B=903P~o)lp$`9Y1B2eeDO"
    "$%m&CP#i|dgWndxcn$q}o<|4I`MJNCS?!1@JW@~|yFwlokjKedEItHm$2Fz@irslaXMYG~HO4-v9g_uzW{TLAdZE_AKW%<2-aD5S"
    "wjE4<1Ll^H+z~*wn+OcqAsUEbpo47x@P-=l#T8L;Sg2CuFlGD3Tm$HqXbeQ~vHL&$u=Lg}cyFze?`<Q<fTn!aE%vgJM3b>H!XgyM"
    "!<n6^m#EA0+nOg}%1k2A0s0>F4VQTDm&&9x&c>yJ5ymi7UZds~S;^#Dq`in!)6P?+6jS}+61f29naY19rN}`RCD2Pp)aw}g?9>4S"
    "g$@4c2Z42$&oDD<14u{c*n5Y$406ajl+j5Y-RN3UAPC)2JX={gSthjrlxPG3fiaD4_YFJIkS&46**$uoGUH7xb4;%=4p7cebPv}Q"
    "d$3J=hAc8q^N*hHV?m!oE5F@hP#mQ;Gv}2#?q}H_h=8smiVB697iALFSxhixSZmqA>QlQbb%?f{yGbo8oZ5}Dg$0A+I=XqkiF*|r"
    "2WMLDz&ZR?Aqq=G3I-Wsf20<{UhR5rY<b!-%LnsC3FsDWo7sI*GNmu0N^!TLadC8*{-GGC>~@u;0wZX#?dG*3nKa>2y3}=c158>8"
    "_@&5{Ha8DZsBZ8bmZQITuR)!@1^@va(}_L$UpxVolDjV*9_<(nl?gM#2LW130=R4LLNsPB#1@OWzG$?vY!9$E0NaTC^Pw)g*a|?o"
    "L|9vbZ`ewBxq7Db7NYSGZt)bJCfT^i!oo6InJd6NN!`P7p>Sl(4@Th0>>G4SiD~>mI7_@9H3izkz@46vOk}ZgXo;hvV-1)K9d}%*"
    "+F3{uZH?$6ihGbzYYPF7dXR+bD0_*Uvi&Xux;OsgeyCSn1tGu3yb_)vIyts(68R_lQ82{p0T&1SeiWilc%X@hzz(0?(mq@Z>1w4M"
    "+vu#=w{=|BTTv(uLs<c%J%)LpEa@n1d3PH=Py?5RW-r?^e(Q!5h_+Q7HQVK=aOhiMJXlCH8W{b6T-pb+<4raf%^tm|IPC>kZ=hVt"
    "GnPGUEu@JSPPXDP$1_m?Yg8Y$<Is>0+{i@(Uj{1Vj8Ne7o$VQqBRfa6^yNuPisGY4B3}6^Si~trU{itS*kH<CmXq?F!2vnMNJ`|U"
    "2Iu4Ogw(V$Zih8dpA=3cQ%|&%h?CB=ot&wlPj#cBYawr%G2#ZQwd9lSpb2g9_%zWea7}oq3Vh@;;REZLsB`sNrM?YskmB=Gc>1<y"
    "C+{@Dusn?I>Sf2D!3j&P_~a$_A!}CR-4i&5#Z^ipeoTn2yKj-48?s|lp3A96UQe??EL(k^bPKXUJ;)ImuS5zP4R27zNj?SR39-5s"
    "+MeWdkAOZ(3rZwFEMI$GH}!xT-MJoSYZw<osYOR*G~@XzErd@yb$4qvH4eeP^#UH8*sz&DxxwG{iII@VDxv^&mi6w((Om%L_z~pd"
    "Il?Mp@(nk85vWF0I*PAX4|-ZjejZwH>+0NL7eeh+POj;3!R7h^P-uQlB{#prWMX(|cy;O-htVDZl^d=l?|?1AkFNNvY+2<60v(3X"
    "k>OGq5waf3ME;VLW;8<QRu&eN=^1Rtqqh!QmJaB>4%=2e*ii<Pjh3~@jhU6yl4Jf@Q$9!AHza<aTH(i*bxg3yRkOPNR^^H$rK5ec"
    "ZJW$$sZv&uj=FM5c}x%NCL{lrmLM8C7ZEf+{m5B}><=WuOP9IJu9Ddl09w(dW%9sG2_H-5D0Xx0S%2iA-qPDF^KHx!pmu6O|N4^j"
    "gN0H;{Dujl8dK+zq9r`lHAaj8u4+$aEHuKArIbatdxCKk0ONK_F?;mN7Ud4s(H-RaHS^!!{N48^%BEZSW#?k(r}8*a5Pa29e7-!5"
    "N=s@{BP-(bJ~e^_kmA2q)7Uxju_YEjOYBP+r*K3bNVqU<!WcPlG-F4v#g>EjL^}3FfO<#-9;2TqN|D)gst{q=SwGr3+4$7-XtjJT"
    "xp0AP-H6?jyMY*5>a2uCVjo@IRliz9=*h-9hD%tj0$*riRoF)MaJChGAhTl?4m-d*cq$`<H<blrU-`>1wwA}IjRQN77gr!)AHrw2"
    "@rxIsc=%9zY1pts5!fif+WfQFZ$S;5?X8l4JQ?%8^jOL)WsY4Y%)^27LR2K}jtViJ9@jjki&8u=RUDmflHindnKX&?B)P6;a7FNE"
    "9>=M){2G8qxVWWw3}K1Po~Y@7wc|rJ4|_9ove6Ko<o^TQ{!btbLA%g}c8lZ|SJSKnlU(eEaQXnx`L*Sm!#}npJ=MGkedIm$PBa>Q"
    "v`~;faWOm=x2{f7!p<og)<wHZBppJ4__W9`;(#3|r#I1oh<GE=i27t%s}(T#Pke?r4Fiv(w7J1Z905S*E;-k$%z>wj1`5R>Q?vYn"
    "R3FxbXvh!b_*^aR>ZN4wc{u<lw#(r&)^*AI!B$p@_`kmPk_D+VNNA^<z0Cm?%(3A+fD)gcYo{L6OQRSKD_nYnzhs28L%PmsE;Nvc"
    "d9o!zN@g~=$K*_SiBJ1PH4PyM6Rigv`MXQ7Vv@$f2b5ztTCswlYO3j-6Zr|}iNdKa5H=!tnB0mp&_8WhDN%wc+UV>M4H8X@zpuDp"
    "T*bZXI*T?(j<vAe`asXQ+MP#h=CD-=iHOUVmekP=N?l2%j5|^{BVNOEV(3Wlf$1~*oNSl@NT=miO9hm1rumFW{}ne~eQyvUKnQ^3"
    "8Jf~5yBxvp_yE2?XKbc=2W+*VjGu^}$W;&g5i#+%<PmX$;T_M6APG*Fl%aVDi_Zf`7~E{>d43_g_^4AYKK6_R_{p5SSeoqRo~a1;"
    "vVE|-_N{l=*VlwoKOGIwBB!0-e@oogK#g{LB=iShm4gK{vmTIihj$?h7VZ-RufI^wHbsz2?fGFUvN)jlz{6Agf6T9JYZ=-RoXz6X"
    "pxp@WB-`bzm_j5B*UaN|P>pcBL65zoQ;R(}U;rncTWHA9a}K&d(MN=Q<u{EekYYLk?~Z)rG+OdlH0wh3@T&7(|Cux=x`sWxRYp%%"
    "#5{ixn>l5&__6U7x+fQ2UB{fPcQ9uLN^b8x%Os`sGLgU9b)4@6zc2w(5kTfbB*6I$8b{GS(*j5;Nl~gY?5Zr@c*ZVa8x#*mcVxzl"
    "CDLy&ioU!hm;tuMI%>p$V^r+7r@{`_97Tfo6Ves?Y$N=ike*<z&3AA_A-(p?KWKmXz18Zn5GKx#k4+Z$nGetw0=<^N&c@t~PLgx!"
    "Gof}f3H(|tsc`UFVL*>N1`&|Or*a1IZEa5-{1TKipmLK*va*wG_38UNyyRMa@U{Bjt4}|`9$63V^yvrK^(|UIa;n-9i>~UhO0JRT"
    "U4ji)mh^i9IjE6GCLxI%F$J0ciL1=e<qLOgaFSRI@(H~-1qELBsk|y6i6nrAMt(&L^TX)YbsbNn8KCDvXsz5*GE-JLt@6kR%H8i4"
    "_8+N_y@<I}sgs2awW1jb>y^;|BO^+8t`~7W<0#7$n-8;p?9dFT^snUtXlrDlt7#sCn)nI<sn#v=I411-0lReY;jOe<%KyELSiAS;"
    "B%O+eN3uc+3h(;~wCFhcWqTX@q3$JGz>vNeV*03vV3}uXOBWTJ2)=17pb0~-$g9B_JJv^07rgGLRT{aVlo=x`NKf|C(uNmA>9W-z"
    "H2lz-#B<ix2ia&#p4OBWnPERJep<ODx6`)giL{hf_ntv5<0%F$Pd10fX+X9UXgY{Tm<~<d0&@wd{c$1!^6bmn$8@}@H~P`g)JG;7"
    "w)>|bW-^n`@|lgG2b#_Bd$wb<1e8;2hK2@BYP4G2#msTsg(*th!7vJze3<#PUEItl8i(>Mf}o`WTS{Y-UsFy#W<oN98g@>SI3m7U"
    "+S<kz-w8ZOfzv9>lL7=3x>t{r>jI)_4dxy22)`gwDT(ge^T}A$B+=(~>C>%Wk%Y8c+;s<nfur6y*p|s!j8GHl&z3))aYN^0>yB*P"
    "Gog%{;Tff6>W*SDv8ThiS&Z|@!CIwzH0+D+6+`ri&P0l8eKIk(^?2j~NW_Qs-O8+y-(Y>nSqIuANA@gpCkp@+NwRx+jC|KweS_SR"
    "V&J(PGO(Ko>nITsZ8e>kfa&rqsYAHgC(JC1Gj$hQp>LeTmt%1*WL}1r2gIw4Z2`ccPi%j!>w}z<pIQ$EoQCoI>0XQhSAfXZ@+QqW"
    "Uj)6c0D8H5lZkc#tx{1gielvaFYS}{36Rjwn&4%gioCiRpvFMXCT{nY4(_7#BqH(pn8c1*chL|B{m=uI$s4^JN<zEfAm6Lo%GZDu"
    "hLQ^yAJ^?%bEGG_ef%K$)8t)l&D>;r$dr251;szr4hdrx7PNVTH?opWGEOo3GGYea)4g3-{Q14G+?6cD=Mv>yo|WoHsr!V;A@BbH"
    "jyEFrk!Ol6lWD=6<qz7=lPuIjM^^TsmFQzdxY}ptGH^-xOP0058?Y8Fqd#bloHcI30Bh%bAe@KgVnq_hUtvJz0Jk0`-A!$+%Om!#"
    "OgN^ea|<)33$Ekp!XZc;GB;&|MYKv<EBZpo6JQW8Z;l1Yk=!np={rn^uw+j1i_{n4>X{Edk58>klJBX3Pum<qZ4*C*yp>Vi=~|pm"
    "uKxW&Jg~W?_C0x<PVbGs<;^Fiy|1ms;T(=<j})MbvAU_HLwNAf3J$9(Qd_X~Mge~qEswF*k^H`{#PW99B&@!9ATBzQI637z8GJ@G"
    "J6e?l7U-l=B^g<wjy%?0V590CG<2--g4Oz~*cU@!n<8VsKTr>^Y<On!a8O?p4h&CD*+U$3Y+V2cu>xjQPSxMh2Mm6(<=#%2_9U8;"
    ";Ih1`FoF>&cT9znVq9)v88d?NO6V96(KRl)nML(h<b6AO83L1>$_rPFVI%sJ0pXVEqmbVdho%#kiIP_oLeHItG7P5Rra<W<dj`!r"
    "Pg`vAj1Cn{T2A#cdM?_x<D|^TfHCCPBX5>HRVwR-P9Ja7gg5gw9wr(IBV@$a(p*Kx{)OjhZaj}O;>a_YJC)8+cuCH*S}=jj9DGN5"
    "by&6?cm_)c8NDD$q)nc0B@9{xi|2f7-Z9yG0E^LXg8`i(nkQl52KO<R9-VC(;qTT%BR@CC=dgMZmlEVElU{G(1b5{!_0BH(0isfU"
    "bpx0&NvRZ_MC1<=wi~^->K@qnL7fO{C2TYk)JnBuLq^8NxerfA6p3C(r~Bbo>|(LtQO$XK0*(4DhKsU*jfo*_5E-sC{KTqk&-^i1"
    "w320gFRx7YGSNT)S;&#wR=(`*HT(cz92?M*@uR&$1OGozx9-51Hp>Xcww0i(1~5|D+z=P%Bq9f?B}Q{ZX0U~I7HmZZslp-i&2}A{"
    "HmF^eRZv{Rsq7aNQjbX={9~L_)OcVP>Uc=oZVM+pqi7J(;}*<YHjqT4Ifg3@_PUxC6NX<vRhzVY5&kUy#OY$o0K-mxJ8&X_Wooa;"
    "=}J*+KJ?46d^>COLXABvK<~J++iag3S}RzGE_&-~Jebp=^-o_3eZ|rG7_V~!ju>Cj3iWx6t(utS79Sr8B}UI@B2QqJs#0v&;NtCP"
    "gv=|M<1F^*<ZPV53dL3FidvbaGd=!5i1_#vVm6pLhioJU8w0H@J?qG4*O!yFk2?&tv<ZTGTNU@}2JzRzG`)Z9rx)?aP31_#1~YIQ"
    ";p&jp6Wx(cC$hiZ1RTMe8G#B@@ly2R<yUom_74cF(yk-xgwe7Hh(cEs$3fmJy!{rFLnJ*fA~Qme^VfRP(?Mc_P};>yq?PI65R;%y"
    "NM5vSH#9$m@9A;%lp}#v;e)BY+xwj1Uxe?pM-r%TU19$a)BMOaP&9Ii+JL$QJ)Pp%sxOGYeAHxp0f{xcuz3;*!JEQ_O=Zby7bFet"
    "`U<NXa-nL%(>G=$O%2q*@-}-FoGcsyV_r^cVh)#h3Qi#wH2-7FkElR;Vsb3xnmrI~oa0Ri7zPyk@rmcfJc2u<v^=F(y~?G(c?U5#"
    "h4oxkOLQ77Q@C5y7O=^|$j}oJZs7M!@(CxlNEAgtnt{OD`@s4Y6c&I^f&oY$eqjyKYst@&f<za{%5B_cL?<qToUS|x2U2*jq0T~e"
    "HoH-&S7l@uuy0h~ma%C|j&($-n{sn!Yz)wH#BK3J1zbRX;QolACfo51y}G2q)W?Jf1&crjV$@fs$z{mCH^P!`aeAx78N@nyTQW~V"
    "2D0Ovsklb=u*(*)=b=%BM_ai*FQ=R<p)|b&Ebv@Jt)>)<GI0#SE)Q5|+{>sr(TWN}*n^_R+ysN+_JHtkN2v}nYAKuTLGTA>0+E9<"
    "U}HW2(bb2yEFNx8LQU^cXrqnt45-?<LI%RiJI7dEQiymhhgzO()XR6ME%Mgu6YvVKc1u)zbPIH<pz)^{qU`My=eUIKfs5I{_X7cV"
    "H6^jEr(<RAX$>%l1jq{48uB5Wxa0*jh-0W9CU6~yz%H0n?8=>euZ`a(Y`$Y_4x|)tW=mt<IIuenkMaP{8swuZDf&r8P5}_T7>ySt"
    "IW3lNj=7CsU5m!a&$VG&U9G<yCQ_)*HmY=AZt@FKQQDxU*kC;(b&8x8(ps^~USJq?Mr0(=bq@IER6|Anf~0J7E#Fql2s+DrukauI"
    "LkRwqXC{RpF`QtNgmDocrAeOapj~<LL^N{fk)Z=9JBe3fr3=PjM@&BCF218-54(;-$CkPOE_l`Kh-71^<db31^G+t8ht8v{Fuf^q"
    "Ql3F!I0hXkca4l;$JohBhiRvVka+0CCM*VGhPGB3zeBcxUq7?qkkQ3!q;)3xK`Qj2@518%yn<R9d-$9q%Uc4+fP%L$@_R;uhb=NU"
    "&q<KuMnE{NkB}P6C`EZw|C&z)i44>Hh_@V2Gz9PmkagR!f$Or>zr|^9IWn4xASkmN4!tG7mRr>!>PJ7p*)+w)6ZbmUEB<&^a8=ut"
    "a1`cxd_KsauO>?oPN2kjk&PpK5qGOO{&LV3rTcKByUUH5o?JNX@!3WVFPxJ&nh=4}TkMMap!^n{5;&|D6a$N&##PF`;txsksTNX$"
    "j;A}wv%pcYjKH<6AGI@Y1gYI6<$T(Ny)sg381`*dOeDMD7cjQdbF$<^r{q%r2a^~_i0F?F^DUebxOWFt+|t5BqUqRw6#tQ|UZQDb"
    "hCU>0(HIe-B<i{ECudoUQHUTDY3p`W<5K1E!)a^w&-=<j58jJj#MC}Av3f_oU-S<wCq%%c`xJjpSY`Zx1Baz@;JD1@lY+INeO@TB"
    "xmH&dyQg*{J;@s>XAWLivilOK?dI_N5M(^p2_r3Mm}?xvdH;C(5qJxJwpQZ!0y#x3=ljBbx`Rxo@2A%q=b-<(aOX7*eK=G<IIz(q"
    "5@Tipb$Z9!)CLkR`dFXRAc-IYu>?%U9wTZ`w(ThbofJW?@G+e&C%I;LNA~2n)Dbr6ky?>R$B?(D3`EALpS7}B!NDM4bt&`4=yZ(-"
    "|AbaT2~}wYZydotq#Pu!C})-#^kV4DoroubR<lEjn#=4VO&mJsT8=w=Je;^&CM>Tt_d4>xqXpZ8#}&Tj^`>^Q9iSYhNMS~s-o{aw"
    "AXY9qS7=NkF&}jhJ~T)=Ul#?Z_mjs!Cy|1~l5YZ@75q$|8aeA?3JcdJnv=E%5rY{|;}+n4U?v$4WuEdxP93&MKKNbo1?Gv{9pS=q"
    "0A@h!t+<+7wY;$lMzM{?Fl8^;?Lh{{B4TU4dRjfBw~Q0PU5s^fq~=k>fv0U<#|aeND%+wjYM5ak+!h(Rz)3n}$*%ghhXLy_D%m1u"
    "x#S$CB{?Mre>D^q1sdL*5S<WY#^4|O1y&(LLSw*03S?a1%F03%Q2mkBIcrgfr#H~cA5bKtM-WP2w|!r~L8nACK&>A>g$>g2f&q4;"
    "I#fevltiUR4NPz8P_v*4y`M!%wBC+HUkGb5y`a|w4*zaq@>FBB@=03Ji<GG)T{&kzi43oyQWR{c!NkX~IkO{Rw_1aim_uUMqovzh"
    "JksonJs(6pYzy;<*;8`i3Lu|o-{Q`;dmg{LFyVe+3>!TMgw~!m2!Q5s+fZi}(4QClt@?VVNIF_da9k~7)5S6$`&l$kK#y+8dCdi#"
    ";pD*(Gv1kfXHcRLh>)2=49#+zg16)<hCM#`pr42PNKZ|EAO#)0gdAG2G6QOqs*{j!f#h3kZ=8!z>0XTN)7kw)F7?GIMn1_7OD>~j"
    "H@6yfTa?n7xw!V2x(}!Gk(wJr+;^BmWU0YvwzZo5SVTyN-eR+?6Gse`qCoA;G`8Q7o;lNfz<sOj(G7lN#{<+0IFxUwjrQV<VvoKX"
    "0BoW{<or;{vqTJ~6%>6|tAl0+8`WUbQ}xtGMZG3UdX^-zmnC)6FfJ|j;Ld`pAFkeZ4{>m=s@P5?{Vj!}`WDUKO&>#$qhvQf!3g2u"
    "V21}r@V@hGs~#ktxy71motlUMxaSEe^;#;dVLR76!9k$X0~`tEskdjh3lye;J#~ZuySmvf_k{4`b^b-|G7byIT8L*CkI1YK6T4+r"
    "jbKW_{uQ2e?APQ?y@x_SLLGAP$R}c>133aloOX1?&M~4?h_<lzP5`sByx~T!#|5=QPlB?9usz!o8ggY<Fgn;;iY{ImReZBf^XqV1"
    "4OgOVK*iA3(%^K(kl_d-cAQW%^%?{o>hq#xfeNNQY>xk^y^mMS*-wC=@)L<9r!GRz@QV7EjkBI<>L_u0HF3^FF;0Z{p~RpYsMB#S"
    "1<%Xxt;7=>)%mp#gz*T(6pSem(kVcR01G~cRF`JQf_?;YQx=f|khLBTa2B?%Em`-V+liLm=#6ug=+k0Vb+wB^o_(Xr$d=1ea4aGT"
    "FPG<3wXMBTo$mKfv=c2z9P;d;IK5Y;RP2KyS544N0bu+z@U5Zz=q{TJ)85Td94&4dzRaPHn$_NGvcufR$TU}k62{V(CZV9JeQ(j|"
    "=`l|}tbTiRaYcuX0c3Qf6AV`#C!BH0dzhZFEOB`3VEGE+G3H+)aM=BI6#VwU(bNRAb<ps9P*>v-FE$!}D{kH&0L00nSnQpgj`xH5"
    "Gpg-eT3&N+7?Ff1%$B`#j9+{qAlj#WW5S%rgkgu%<%kEkmHHcwICe6W7f_?#0>YM^4I=+I0O(WCGhc`|Cw%f<dFBz?lxH%w0`Y60"
    "*3@3)0RtYGQiL1vYpUW5Bag!l$rf;3zB+H6PAAj=FSaRxXM>4362!hT8WhC!AGYf_2yZGZavvtd^Bo^f1E5%VW8$NFpK9t+?9bcp"
    "j*%8UQv+%jV_h)Tkl9o;5Fm{CrDa?|gWxDrKkUXgJe`3H<ie3Wv?+6es2-ocvd5f-P8%&6*%{=wZi+mG8nL!o$40-vnPdfFW&yT!"
    "sl=iF)Z8OGzL7s+*NLV_0!f;@=80Z#VG+~if$@T!`7+X)^My%N7p1;m>XI@VI?A*%*znEOC%r4#uDm$o8h@Obfx}m2DV_1TZ;?uY"
    "1;{W5=wb;6d)z9j6~K52v0rV|FR8mr4IGuH7#4u65+C3)S40O2by8cITtg-4L@<Og3Jq(8L(tHhAVtZ*QJ}MSpxgcM4+{NkwxACc"
    "2U9hbdR{3|>GML%9?=MW@pynh-ogbS`7jj#1RYaSS;3pETR1aZoS&LgKYSS}IUz_3t4-O21EmuvIJrb8lBxSJxoBDP3_`De`JLX<"
    "1<DpM8PX65mxs>et$cC?zBH5&Of&&NV$x7~x4D4r<AVx8A`fwK#Cki3+fl%fz}5{bA{lAH?*ZQvPCK$YQTaLGNH21fg=bLQ*mWpR"
    "=&V9V($;J3e`HODRnK64YIlOXtJ<pbt=IJWqxd6d&`6mS*k`$7CueFK(j^#uch%rgsV!3Tkw&Tki_GERSgM6LT8MGT`;0&dKqx)b"
    "lD{F^DfH&3vOFfv7@7gxpS(*lLKRz)6fJ3}v|PI=zgTLuUe7bb8p<T^limfyS=M2$tBAE}u{8M6Oy8D~Lx!C+HKjnD-r>;+H79^N"
    "u=wE3Gem$=EIdM@wwAy>g>|m|Aa3p<mH+}?z|M-)w8&#s4@|U*m>P-RgPNP%&nYHZnjTZ;>vwQiIlVMtX^_Kg;3^6(kU{~1hebOb"
    "_7UkMi8&6tYsR=Qy9)XiM|EQ~K86-ehDlnx)beP{lOj;q+x8!eChVfYGgAX&)9~qUU=9O2p@FtcA|Ps9{)VX?l-=To6|}=6SciKt"
    "lw9<X?d+WvadU(|h!^pe6td+w#__h@Qs)WPMb=zvq&DxLDRjh<KDvqve;&7Z50=A={M!Ar3s(Xm1DhdySi)sE+W<GYNB3p{s3_m6"
    "aunwxG~8i*a;_cqc2v5b?piD~5a8L4;SMxLpmi!I&us1(NI3Wpr^^zJT|0bx96=XW>66QoIc4MM5RI5TV*Kftj-(gMeZ)CIp(EOu"
    "K)oF@0ejzRij_ZzJ0u(I0=QF{6|JIR5E%tY&V|JZx{{!LAtGK>ree&~hWAtvcY2mnlapK_1aQJ5d%<;yhKu<+bhUN7ezZmG4R#_6"
    "1Y8fyTQp$IW`sJBs2mtmmv?Xyk?N7)%PEI24`?YlCUkoBElL$tJo16%h#sl+HXj<)5LdgKfP}ns6slzP=9Sd|bH!}tJhiYo30f&C"
    "O@bg@{-8gw)FfoViWp0#0}0+0RnxPB$+ZTnYh^LsPVc|fOLq@tpFQpqjfjD`1KpI=WtZQ`{3RNQs9smP1S&S8)5AzY7nP{WoZtL_"
    "&`6>4Vd_P50m{q0<SBOcI70t$CM(n&@B@ebWXSt!%w1QSfJfHHy7EDIJK9=jDDQOlxx3L^z*^bDvaMsLZ-)vv7IIG_z}q^kN{7}#"
    "{6+o&%jJ#Om{f4p@^|W;1(1TH2|jQOlRlxa?A^VVnBc<39~YrKJn|EKonA&+kzb$2_;h%m(VhIrQ=HvRWR~al%){Fmz~CK%t2*~g"
    "NyRsMJ~%(}5dy+vFd}Mo@F}bOT+^2iPyi?lENJ1CVfDzK&}k&?<kuQ)hZ)>noY!=HL)?*S(m@|=z-2vJzcI`?uk}L|Q=vw!3(za@"
    "0f$F8NtLfV3lVn%&0#3G9+VtyXpKBEuh<<I6)v{Kr<m?P=Q_NPle2iy4$pc|H9%(!m)fmTD0F3I_?Z^=WZDyTqs;Jrs2}8UabP3P"
    "isRhhm7!779fd~$?yey1mF&UBb)xJt6AP#WtK~HBcFU~61X;K+KVBY>4!CHJ#C?zhxkoK}gnNv#hl)j4&LFX19%flp*{B$<p-@RB"
    "^wjh}w(fN>Xm2h_BdDg()vyJZNN-ag`CRivDtm%fgMeB<)--1lUb%8|^)!K02M1SO%D(O-Q&AkaLS<|u!9~%TvEFMIf7si=1!hEC"
    "IB0BIP*Qo6ODMt?-Pt+Mz0`{Vt*AHrhQ{=HQ3p?$X2zkSM7)<EI8UA8K?FpRdIsq@@lNrGIgx5aOP&{5v}^S=U|~TYZ?!o;+Y$RD"
    "WqRy5qc}^Kt&7vl=oX<Oy*pbR-HC1OR7mPgiMM3A_#!^f$qKRym}1-N*bUeSks`*;IEy<G)9qX{Ng0^9AX5$#=Zm+&`KWc3Jk<Dc"
    "tVXh+=3B-G%}9{3Yj@|vLvvJA$n^Xa+{?xmEFQ^eNhb7pVO{wp?ud7=)pP~7E2ER+B1T3qy=T`RjTQDIw;gbxd?&7T6*w^$PX%P<"
    "QV?_fsGN|`0u54~fwzG9xLsH^lvmB*i!KfILR7as32pT?aXQP>?1BJ$&fsy*2Bv)c)i0<+qWPfMgv9;=>C?6`hG7t?MJ-JhP9M{`"
    "38l9aOv#SRg6^my#mT$U%tLA_{Sbx1hYFooyS0z3sbT7kBRtnQhIXiXWv>=VTFzDz)ZiSSs}qoSe0y*pHco>W#B653C!cg2mKM4_"
    "WuJBEqHYE<(<X3ltgn*Pwg^CRiXr+>4sI}q{0L3Hwi1KEhud#dra(gglcpqft&YjMcbx{S$9GYt0-=#o6Solv)wlZ(l94z)xdEZN"
    "zec%;seC8S{UCsKi~r8~9eoQ_u#1!<P~6Mit6LN&Ceppa`%&8~n=8AhECEuNMTL5d;J~9~dq9tNs{slU$LGW>FS7Qd6@)ep-HG0^"
    "tq+{u-^W~k=r!_<;*y~}ilV82(_{?Q$6?~P1CJSz=S9oT4wjU<{kKj=GU(AJB=0}081Yh6A48j~Y1vmrSCz@V%RB6og`V%7cCJoh"
    "7_pR6ipNe$X0`SK?Ol+&IgW*p=I81r()U%hPK_%53aBsYAQGH_V@RVAsgv6JSiz4*e%q_fjSxG<2El{Pfsp_yVgQn7oZ+vr#7DNp"
    "H-lsXEgVO7ZF0IR*_!V#H!=A{=cOL(KA}H~HBaHW!pEnWM&oiTf+4~t2<dDZhv6rv?hGy+LROS3?@*+8ib_z0=N1|V;j8UKr!wWr"
    "LweBAlpS(6x&Ps5(9xQwGq}>0XzZi|mlQYvK3J-Gb7T+Xf|o;5aEG!-3G5kUGkJyvX;l@%V@bNt1{cTkaU&n{DC6nStG}C$Wgn{!"
    "*Rle3xue<v6~JSEog|TA@FO=TMIm>#5H<<Q5G&jP?kQVE-a_j4j`V1zz2xWOaSB>v6HKY#=G_DgX)V~1`Fs5Mh3j*oA0(n^92P4m"
    "icAz=?Qdd{U`ai9zn6&&-a?!%C_ieXx6l}3Ue28zPwawNGev;vo%84I4eB^=$siGc<P~T=U6XvqoM~jVkonngB>(In!opZ#<r*-R"
    "ajC`WzCom)Q^}8JH=Ep!Q-tA|Je31%Y@FDbM}<m-07UV9q^m(wUmA2l5hH!ozGE4R+oBv1m_dXRD<K3bnk#Qa*A7CsFNVTIjs;!}"
    "PX4hw3Sk=jJ>Mxm?lnjiP9Z>UZ)1^iyDb-ph18J&Iav{#{@BEHb!JH5|JiEdf3Ku=F?au<^?QO?8Ep^&Z<8sRJ|Ww{UhJH|dOie8"
    "KU$Pf6O&9zoz#A~PX0(z&?s+CmswK;pInCz8l72Ki%H%;R56(!yr@lQpAC5^Eh52mw~x68js{6kRJx<4ED3LO+6i+gPa}eKIHo2E"
    "X*ci2WMR>YTNEsDQw!h}CuTpAsn+k%i5WEp{K85)P@E(e^$5Sd8NXGqH7KVC?&z!J^=;oLO1Z;)=KU6O_F>fa_#mi<<F@4XKCwqf"
    "0cv2=5W-Um)4{VD<45PjePo#rTO~koHZern+KmUhk{1ATi-}FhQ`8!T%84xzv0`mgB`@dL0t4RH`fFpiv3aFCOp&KAMprcFw>KL6"
    "Ef}?Fc*h&|j4*GbYqb^flN%+Y(Sf;-`Ah%-4Ll!RXY(@eEeFS2-x&J&Z0UHyc@6eN$%SO2jZh_bqK4_ZDk91m2U%XmrF>TRm3TEX"
    "*#&-to3KV~73nI<2*+v3$nhq(n{D0BF&_rk2a{a|bcj_ur_Ji<$0Tca9*1X)upj^_+1^B6gd~2H`7V>b-f6>?EFF~1fiR$CtNd(Z"
    "%ea9WRDMgI=eEUTd{YXiDr6T0Gc5aM3BdLbcr!C|9%wqLPXIqTj4Uzm!-Wn_OB#hI&)n9SCy=DmClbmbuNU1fx;R{Q%M?<nGCxQy"
    "=Z@Af1|9mgMDkV~{oh;x=Q#mB$hWoQ=lOOjZ0~MK;9L9b>3n=@oF7OkO<PP3jM1*;P<JGTdB4(~8e*Fc6($1%ApO{ViMHD#X_U0%"
    "X*kKI_?NzwWIMbwx=G8YE5TtrHPOezE|O~5-*Wtknq>AaRjopb6c7Dg6y^S)Syb{pl*mr2XXXTXuC@-^(r2yXFVaQ_YxgmIw;A11"
    "=;Ts!cE`GRj?Kg=ro=~*;*6%Y5g}AZU-91c@c6LD?wN2aE9Per3uikKoY9z{T^#xmWEluoin;}I^Tv<Oia*VJ?UjXyFYT8;Sx6*n"
    "`g=oti1crtc}#bxw6b4)*JWhr2yE4O{f;29jL^NGR|IYMakm!&G&cm#Hg)LJnda@-VCSdm3!Uya?t#v|o>@d4A98|lS$-bKaWmD|"
    "<f%i>?YwtMrFYdG_G8cbP*%PuVxC5R9=d{wkNdEU0@W%c&o75R!yAYNF)4UZTf*vYz<#HYAGv$>Y6Et`RG(O~M=#M?<r!71(x3)E"
    "x;%TPE`kvt)&!T?ZJ@6XC&sooQdln(f}JKwT8%qg<IqwNwhwY$K3k3hi(2?D+G|aBO2_$*K$^n!pbG;|btg*eUf<2E@Dw#R5h)wW"
    "Pe@;isv8JWmetUFmt4N<L!t|Jvrcd;n~ojD7Q?zINvp*IKw^yvl$vgLNi}uz$Vk&y0X#s_e<#{~u1V0gHP2Ws5b!7+j<my!K3m@@"
    "GftM%Jp;|a?xp&akub&D7M)+k<a&`1psJ?sd~ArgtyzHk*+~{h_)Uqx`N@{DC6*q8r2sUCiW4ogx9fX%o+q(b7fw-StksiF4FA*z"
    "JT5NG6LqN4_Ikr%fpZ`gyg|SXVk8TN9sUkXrB_g(`qN<=+wRk!+8=*5EGy5SZt|9_N-1>WvkjDwjJ{3PjO-YLN)}=T-6g4Th?M@e"
    "@~2=&EWl<KJi+x)cao4>U)&wcer;u&p}jkXus-de=>;!}gewYvUJn>nUahc9I*6<H@KnYa6h8V}oS)M(s+coFIvc`Xe7wtsr*Z_u"
    "Ia+pjI|*L5VNx=i6I8TgjkGA%h@956Q;)`a!@1#sac;u47W<`4KI{@sD~K*vqFFZ$Wk15hWpcrLI55;=zV^C2cPoWuV2PW^<OOGl"
    "eP&W<B>@IaI07_1@^AkfqZ~A3mI1==iHvCb!3qL%97&x{U1Xo2A*mt-hQJ4E#%=>ykp~EZ<NtxTtg_d+=lmb~QEW$NXA$@~5We1)"
    "&~~Sg8n)=VgE~puzq!Q{-UkT}fUCRWP)m*iT(`?sjLO#*$PSgM!l_)!r@Wsdpl1Q%4NC*K-w;J<chzduB{IFkvVq77^O(~+fKA`Z"
    "?U(J}OFK#ICu(YdD%(jJm0j)i?Tt9xu4zwg2SQ61;xfVN;wz^IzukCRZ$W7lmBb(qoKyE2I}^<M^&njAUc0v7daehHcy@gyxg4H{"
    "#b|~@YgeANLeYO)6S?I#2e2bn@(ZMVJkKu(n`(BVKGnKkwhnQgAX&ZhJlW3uME$<CL~{puqhkOAvG>4-hfo$qzg=2Vt1C`7c$R<b"
    "4tEPy`gDIWNF4v1UF7LW=f<hrNsZILS+vZH-q12F-d3Bp)yo@?ZA9=6k|jOUN{r3~_fJt`Xg>q6*H%&s>AK|hEQA-8@6uhkEW@#Z"
    "C+wovD4jD5vK%E^b(Hj76Nj!w4M}Wj0v{=&6*bhi+~o5%s_b48O3b)EPOp4&%}GEx7mhQ@JNw0R{M5R?rH)*gMJ#e`w?&Bx7ZxP$"
    "ZbvR=njt}Yle+Gf1Y|q;-MnCZREr#+YLW!SNdwss=gG#fr5?_p&H=Sm(w;JSctn=OxyiZ|jBTR>9te^c#S4L|NS_b8Ge<0^#9`e!"
    "$w-HFbHkE~G^&gyIai$A`j)^LeDa_jk<U9hmQz*~wxj^*e1u$PSNt(5jpv{a75a?;RgDo|_uw1^ut6yFlj+-ce1~@jtogKN9%GM{"
    "W9Zc7CKsvnb`on59ZcXZMA=t}mvAT?f5`M}yIRwhR2=DKgj%!N@0c+(O@(A`T?>kd@*Ur01m!-<wS#)$oR_6pEJ6M5LAwq(m3Nxs"
    "*Cf2!J1*8Dx$Z!v!IrXq@@#=RH8Q%*ZKrf|%dify-5#P2pMK!6E{=dw`zYADP9b1I|M(b4;;>w%|19)~;e>+`${Id&6%l}`6_hGr"
    "u2g&>|CpKvA-khL;%Og6Q?dW%-BCl!eUd%Uf-#EVQ*slIVU$W8G}bns;3phuzHD<)){$8ebI-vaKdlr8m$4KX5iU*6l>sD&M|y>b"
    "GPm(E?}h3P-f%vIOigw#wfPTm;EX$TxYs9EJ+sz27iUH#81ODyQ3)iRB2``3Hb?s|sL&1VR#UZDk9B{8m+Vx!^aKP%&pJ{eVk#fn"
    "!C})Qp!@FGO*GMrJ_mX5aL7!xe`J4x@%wg@1_GM;S8tFJ(~}k?ln{`6A<W=}v3vs=){g1aDB%HnNsQVw5S$~6n6yKLwuZVu4Q1&X"
    "pUHFcRtWh?2!M;G<{)>}CRnDQmr|R6AJ%$DQI7m6WtU!~26)i-7Ak{wSty%WJhV_4Y^Ybu3FeyJ#IkwlS`c&v+xIRX02BxZq*o1e"
    "(=is`AUByYBGmABL$!teCP{Ltbr1_NmPotYKF+)#yti($t5Md+IP9WjMoP~PEZCQ!ip2PW-26>TmK#|?8*(Q^8fcQ@wIrep@5Eyd"
    "JhM<Q89t@t!QbR*R!*Y^#Ge$^Cx|1Zj$9*sXDzP*W^P%9L4K6ON(@drbX(=`9ivL)V0|avS?|4C3Aorgq}&|@t1)$sX6HGfXVIBL"
    "pj21m34EakQ|rU>tNg%NCxLdKrzBe&Phz%WrL$ni0nM(v1}3j{-<FGy2LZnJLhDXKsG3P_<3242#=J!0Nz?!Uy}4xLA_e~fHEPQ("
    "G_g9JJrSh^-of6`Wp-0gf2GoqQgmfa{=oX)R@_9Et7CBOPz|M3Qb=jW7Fxi8!oGH|-O&z}7uwAw)=Cpo^S*Bh6^9v)uMP=NECI>0"
    "Edtl@@7^PZ>pgDio~h1(ke;hMBOs4R%$a--?P-<Yslu$o`&3E~JxFX2%nnY89i@~Gc8of<=emvp=<8A0drm4MRVs#(3IJ4)vR|~T"
    "1|jK)qyDHA9^Qd7Du4Spmd7K5xBnp-VXq$dA2+0=2KwqGMPkc5p^|uEHrlI&ZdY{xWO@a>0SduwjLq{SDZMAT`w*#sM9Wqaj)G~x"
    "IYtU6eR1JT5mp;?V}YDX7NLX!8iaq?vhFMTnBZZ}(w)R|fdO0V$5uM-Fsz&6+Xdz3kL4h>Yybf=Zp9+Uu4+$PrkAfR<7AM1Ler{@"
    "f29o(@;LxFn8I(P4Ph6Bk13bi@>i^WWBLL(0TCaTZ<zX%5^Q#7n$x+Nn2xlTNeF`UfyOhe==qiu=?}3uZrnV(7u+$hc#~6$t(NUg"
    "gv{(%I=?OJXOyw{`KCPUeWVeL1FlsZLGSN%c0O?#we$|mlVZCJGoWu=f*r=3n4O$F%L6AH;U`GQ-U}Bl+~mF3O!DZoaw;~mR$U2E"
    "4Lvkmvk0~-A1+DP=iOaPaBMFx@x*F<jb~tvr=|Wb64nNd)XfoAj)Cdx5f5Z@pXGH1KNO4ARu>e=$2Sv|1#mtDX!O}{$zSzYGCj$s"
    "lG*UwbDjx5c!LsKE{Q!vWg30*{Kk@lT$K`xlYHXF8I}1g|HxVf7Lw3Q4;(gV1MF3A6v$7(_KqtG@=fr<z~-dO5L*{rqL}Za_9Jm!"
    "F*qm_c2n<33jKCOH}k0Zj#mC>7?kRwnj-tnt!5(C$V@h<Cl+l&2%qN~mRi)F5V8i2>$K`TxgbCyP4;{bgB58r@9n(^>EQ^&5WU@C"
    "`}4dP!7h20q=U9GBuSs~e6E2RHBm8B{wKXRcB`Q0-fCugkU}+o7Ov7xoMb3iomUU>CTwN`0nnre0Mt5FXl0-A#Lh|$2G5?RrsFDl"
    "4_G<^<g<bwgXH<afKS291Xel`F|M8fAiIxSP+(IU4}pk86u|BdAUoR4*)^fEIhWed`KRyqoH@d-xp{4CRnyo^wnva!+wKmJ;#OW5"
    "2R_A=)s2c<Px(V51j`cl1Tfe~5@!+o=5mQ{1?ZHP=mWlH#vP)#HN5nu(iPkj_o~lMst-%LajW)WiM8%rd?%YI{pFhPG{#i%=~sn<"
    "`XoBQW|5`8@fcOYb3i<j^@f-TC2MrX<dojaGcd22Stj*wkk*_dg#$NEg_EXOj^T+Ebaas&#4_1$lu$1x+-&!A*RU$0jZN6cBET2w"
    "yq9z+3Uc4ti`q6;&?~EY-jtzL-F*klibGTa-6;(sZS`G|vD{Rc+d^Kjk8GIfg@E6}KC<j2S(BPrLy`jkkgbl@8=;vSKZ5WV`Ib<d"
    "tb}dBD!B`b8OWQ%O54V2Cx<F8W#^7mof|O~L0>(X+YZQ$vZ=O{lhu2T;c-$?q39<ocA2&UIU|Ah=xRrf#h~JA)EPbSmQ&tnaJYr`"
    "3@|K4k>cra8gQ9Iy#>EH^4?@AK=go0doFiBcxRI)zrFgUID`<%y?p8^m7jO+M21wmzTgPoMSupM1xf>SUn~cI?1eqpmj(D4gfx-Y"
    "&*jojaK~Cs?cnY~Icql-ohOg~_&7Sg?EpRs|G_oV(af?>J2ep0OUycv-d>_`rkCyj2XR)+5IVud^uX?4S~mIzPCWYkIukyDNtgw^"
    "1v?*r=vIq~+Q1K)U4rb6>`8e<hhI66U&tXl2*yk2zmLb#UG8?gfiur?I1Y>d+@f<8m7akn)jVUzsT75adIQpMZcro!_~1}ddm%3f"
    "U2&DHIr?VJ+Pkp!yDQfLwZo3C37>e&X)sFaAULu2aF1MJJ+-}KSLs*fwbcfu$<PeL5$;;HZ-NqunY$ARK;Vq23i|4fM`{rlS>dgW"
    "O-!YoT4HDgXqlx`0I4i08TRTp*?PI#U1r||)|!wN#Jmlvces75fG77@8-cqPL?D+DM3wraPKL4y)w2pa^f18PNZ;(>LXGP<YF*WC"
    "0R$gdNZICNd~zMh_I>meX?XWgn^!a%u8;T&&BE2Zj6Bt0J{;;N15!;+mYn<<5!jH-@7d_I1P%^@>qD>PnvCw07G%4I^wvrqTJCe^"
    "qGK}q&e5@5^aBrdD}zw>*MVd9q~8ym2&Z7v-FdEQtKCS98oT-46B#5ao^^kIBvLA6g!Z6wi}=;+QGUwNrJ?{amd6KYz^?T{{>_Xr"
    "v2VCjV+sZLO_6_`P)NBMZB;IaBG%rPE(_9s!qwFyu6n1?vS$O$MVqvAcSMfg#4t~!ZR8qn*|sg62casr?6zGA{v7g)8^z&q6n3CC"
    "Z3OhFYg||U$a_5H>}H=7D6D+3Fz{u`gQl9IM^?k*Fm;6~peuG8KmqN+&XRXMS65S$ktaL@O5DIMw<Ud=E;vLGEg^i_BHU7Ohg%!j"
    "`;PrRUsw}`<<wE1Wkv;X;tfSJ*h}@9{k9#ePVcEHW-;e|ZOd2EaPUZybp@9_rbldK#qJeh-^_7)bkU%<8ZKN67fkeIXim_pC_h-m"
    "lml<dwazVXL*5Q*#~o3#R=v%3Mxli;z^;AOI?FwstBRWwPpy7MiU?5QC>>I@Uej=yD@rk9Ay6<%o5JonPZM3@!S@&jiz%6P@G&_n"
    "3rq2xJD<x)$vm=)JVb#I&H&FAq3t39yY<f!at?e}xKB|_i>tK}faAiER(1GcMwz7TwN7424XbhLBp)iJbQmFm2m>Xpm<0Kmgq@M@"
    "p!AMo7TA5hr9y2hNg563P;9Wm>iO2t^di>DA+o0lZk(ZlNl`7bc|z?Yre3uj(ZgQuUQqWwC56l>#--72Y2yy}E{IamKMUyZNYwI?"
    "$RU!MmZrc^Hp^(_5ED)kv!TQ_Yy29!6+n*c+Zq|~VT-421VCiGc6(T!aHy!|c~T$sgR=uP1ZF0NBxJSgFcBwZBb9KB9Mi(e9n0*x"
    "xEWz<jl_`weh?sA?vg@g-iY-b)51YYSr%R(u?#(%z3g0jrfl0A`}z!D!J~T>wdW{`W$${l7qpBzF0Zyc`sBIe^^E<OdZ>j2XBO1c"
    "vlR@O8^>#-0^(|eYs8j037Rr-)C~GZ6<fYqS)Kbdsvk5E$J9ueoSf*%Tk#?|-NnZV!~<A;TZ!y05rz*7uao<W4$Yd66OB}A8H+RK"
    "^XdfafK4K<%P`hd;zq_}v9?v#UGzt3MJDjuwc@!Juo=#1%%6!-cVbdRn1=_-(YKvv%GJVnJS_7Ox|1LjOG$P^AmR%Q4t+5y2@akH"
    "2|U3io#s(27Ou|SVjNgf3d^Gv+nUuVRuu3(#Lv6^Ao^FI{#=Fi$hJ92i7T&{M{-5hp_|wtR|9+t!D)&bR_Ip5f`D!DVPH|h{xEyQ"
    "h@QKhdPOo0X<D^!a%QMfk>KQ%TEy%9UX{iD%0d_dR$_crku4-|M-*GVEjwSL`xd!w{uSFeIFbTx3u3-ow~tznLdsjT7q6v#E^!cW"
    "bff3h2jR)?<VDR@L0}ElzEo-YZ>*;?A#0RecjAhu`fN|w2ftU+q=tk-4X0cSzGcbHjJyD+1>O>g72JzwZCfZ%KxDXc+ELdoV?{d("
    "V@zn2gdSdi0in-JNQi^jO*>)qF15%+T^OkwN8e7=OvoU~RXAX&4)q&)lcn4(*YiOK?i&kHP{`n>M@}{h(bcCPG4iZF{q)lh+e1kn"
    "6WTG!|Nb-k`YBT4<kO!d$*1pIfV<eIz5`lV^<b`osIszPUD}WQ$7E#(@9I?BpZ}A6{VCR4^65WYWCRKh>4O!Y7?&Y_<G<L~e_eqf"
    ")tAR3K*&`+*}_Ub{WtsiL9*I)z9iRyNMkrb*Nh&2RXh3lw+=JOU9($Quk7xQ_7j%#VrpGzxjhf~G2g~dKj3{^o!Y}-pI+9N2+pej"
    "3DMO#@a4anF&e%CJJ7bwY676@^1p4}BMJn}kF4j4up9PU^6Ag)2WwKa>@R<AU;o{{{=&Zghg}8VB>D6|?dvb?>xcIBSN8RzWHsW9"
    "OFsSBzW&<2{s#BZZjqJSR<x}UF(iq*y0@Ku|0nk0YiU*{pZ=G9{nWnx&c1$T<xGuN`ni4m!oL1~mHhHM_Vow$^+)zhR=@mRTYkwe"
    "?Y)2XT|D^eSN6NV`j__gNA~r{_Vw@W>p!&ifA+AC==dhT`k8(G!fxlUeqrZb@_+vID*1<hV_*NyzU-&}!4}E?{ayR|x2xpqA12Ay"
    "e`Q}kvacT_vLs*IC;Iwt?CWps>nHYQ7yR{4QFpDr{-OP4{hOcTyLS0s|BSg~$6><I@wW4~e~uru|Jo<|+CI^*f5*P;Q~lcB^w+;<"
    "$!5*(ufG0U`^mNa>&kv=%|HLM)#}&3kKg~z&+V=4ugS0fxqW@lzW#-M{eF^s{!4o*b{{|68+`t&WcArT=r`Z_Y;XJdM=Sf==O5co"
    "B%kfG;3q%--8X-Tf3<)4Yy0ny_$Ryk&wtDBC!c>}uYf=Q-Di8h&-PJ2{}kV`|4%;KNBnFb@f*9_pMUPJhxhpf`(OB{Z@z1P{d>K^"
    "H@{<l|J`rCV;A$&&p*LSee<0}-}$cpgnj;Re$T$_V}0{I{5Jpf_wDNs?aLm=Z+_P{*l&LJuj~#azxlb{vj6vcf4utti!_4V"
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

# Semantic category lexicon (B4-R37a/B4-R37b): generic
# English ontology oracle derived from Open English
# WordNet (Princeton WordNet license + CC BY 4.0;
# attribution to Princeton WordNet and the Open English
# WordNet team; derivation script and checkout commit in
# derive_semantic_lexicon.py beside this file).  Each
# lemma carries a category bitmask by hypernym closure
# under fixed ontology roots, the same closure for its
# first listed noun sense, and verb-lemma membership:
#   bit 0 person, 1 place (structure / institution /
#   organization), 2 location, 3 natural (plant / matter
#   / food), 4 animal, 5 act, 6 time, 7 verb lemma,
#   8 primary person, 9 primary place, 10 primary
#   location, 11 primary natural, 12 primary animal,
#   13 primary act, 14 primary abstract (attested
#   agent-derivation shape only).
# Category judgment is structural over this oracle plus
# derivation morphology: attested agent derivation at
# any frequency tier is person evidence unless the
# primary sense is natural / location / place /
# abstract (alder / copper / error shape), a bare
# attested place noun is architecture by place category
# whatever core lists it is absent from (pantheon /
# agora / mission shape), and a natural / animal /
# location side is descriptive at any tier and any
# length (zircon / teak / yew shape).  No domain word
# list decides these classes.
_SEMANTIC_BLOB = (
    "c-n-$-Hsz!k|q}ZOGZ`;$l9x#yPU#6Xy_>ddXjcJoun6?e%SsK5sa&@n%+V7V6m9ltDe2eo*gZEq!F}xAwYTrJ&4{z"
    "X5VLa+!>iO0tyuw4ASX-jvf2`?6Zd|**+vy@*z!6$?qQ0u5FX;HXZiQ)o@Nee#~D&caWdiHA&NCCvQ%xT0XPQ+rF9_"
    "`AF7<zR`E|`_L!9d)i!@eo7vmvQht9*l)RBJ)7=cYDc+d9)=`I@(I5bp&jH$x~uA2lIK~Ye;P;q|4m-c!X*F9hUU5D"
    "cR#lBl@CvkxJJ5fYreeU%Nx9$%{9JtlK++bL&^6yb+fOAw(65C&AJ8;g-5%D@hm^HzB;$~!lCN*o6GgpGreH$&oVW7"
    "$$}R?$q)I)0k5U)zUt)`K7GouT;bUC?WmVae`@N<E;bL9{j<<_mH6cOROz#qdW&-Lx8>hySJe|AHs_-1hd=!$YufQ5"
    "UzOR9dE)D-KT31_#uBAL|FmzCGS9kp)UEPeEbOixdCS?ww|%RxC&`v;JYYYM^2bhJ#J)|*mrq4ow|iaL@=(>SUQ+&v"
    "JKFMs#XPF)%>7=aZ>aVa-h)NR$M|HjXU}?>ZQqDE$a*#M{JNU${@AQ;ccXVxx&($gTvRmk<2U8vYR^{MMbl9?z2+|>"
    "o!E$x@5ux1aDy$CRqo{BO8k;zb4|V)ee$gBr;}W2qj#KzZk`(Z2D^bRAN?8kglh~t{j}bttPht-{vhk%_n1vp+s7No"
    "<t=t!ZQnpP^MNa}#T&N#>vvpaZc;kS6Umm~2^Qfka}(b5rV9!g72(PAe3btcZLbpd@ncf+?Bj%ptX$d}-ve<h^>pU^"
    "cP0-X>gIZ?I(%?*mCN6byh=G^jpbe`7P-quv6sIVP$W4-BCYknH+u*|*T@OnhveyD`~KW-A98t!-#wLWe-w$=qpe?a"
    "ryug`#N}O%|KnEm%9p3I8g4jN&|UHu`AwzDj`g*jhV~GKO9L_Os`espD=t-B{>$n($Q_OTm&Z5%R~9apu;*{-(+BKD"
    "ajp8+#PpGSbi@7P-(}a<Do9%##SgAyhJEq{Dva;SM{MF;pPE^(`8eul3VH9BhYc0h28$xH*$hxB*xaGnw~&;maqtAC"
    "3%WeKZc;wWS^o41Co!A5Y0*&mW$wPAfAeAFslC@^dwn20^As+6$eZMU+h)6Y3SH<ROCnODs)n8Ev(Q1rrb_=>?wivM"
    "60*U&iwost(}(M+>GhSq?b^Nk;{)VqqF5btISc)JuI5QklDxf{+I@=`?|+*w`u|&Zx0hvo3SHaVk;D(`gw31&KRs0q"
    "1m5Ky3)MEyU+JT~>l)e>)dTvE0Z$k%)eG%QP=V4rDQ`7?rg$QG3^i$XJ2&jM-D7%gpk4a#(lw$3?fYC-#6HMRv81B^"
    "@`p5Zw+Wi5Z?QhvJWg_cMW32E`Ry#~g+ig~EP2S=W~AL5-aSv2*ikFSHVP1wx2&d~;#|+YKAvo-KE1dF6O=HvOU|<G"
    "fGjQ?0Njck6Ip)S+!8lg;0_BBcR7PF&#8)brm8h-4-Hlb5`eoADH3G^jWf8ix!?jFAG*BQ;+FEihw?4pO(Gu2m*3>i"
    ")#%@>b^;H$jn)DN>2d3ZqOfB+-BfVH<rYRh6K!Dwk0q1y)5f!~rQqECT0r&OoxW7|SHEttvspAA>8<X<bBjNB@hl#@"
    "Tipye8_6DGb!>y2`3xdWYnokod%8`<ayoG+O-HE#Pu0R@)vIbc`Q!Iu$i$@loVaGd2mk6pT_w5Bsj2qyasTOQL(@lR"
    "%g%f9dF#&wsq2muke2=;&sMIBhd*EG-Cc0A*~nc>vE2=%u%xAfN&aLWff)Hgy+x7rp8`x|J`ep$WV4wrLgC)wz0&IC"
    "5fk?e@_`zRwtVeNl;)=Df_|T*7d!IRI8&*%s+6H+w^2`iXKGOt+4sq2(t9kwa`MCs`SR*lzrscA>4cdr_gk>fink_G"
    "x8vGjS?#E9u{^S_quMaoyaKyY#+?=qaj15ki<EnJImHp{p-1_O7@!ev4tw#4;~4Y-sZ7%`e8Xdj&PwW9>dxQJb>)g?"
    "piF*c$RD@#ZMHZ)1&?5M*$t-fo}rn(+^g1Ns<63PQ?LAc^$0{h?38kc9%&*+xI^=33m`VDvQvnUL%%<|VWuYq6H1+r"
    "S28uu@=-l<bWzJ@Eh$SNAhM~VDPD;@!p{l)&irM>O(u<cIH~%~dL~AF+S|32XhBbh7)$XzPEAc`NOYJvSK<Su*IO8L"
    "m*o$(I^5i+tW}*utxHRz>OY4u6n)&*`Yob}aqE3G<DJ)&YFBmQXgfz$%#bHMv$!hqyb_Gv)RK(#>DJ2*p6JNQ9m23|"
    "pu!(pGl<W&XY%Jkbx|v}{>U3k4u`58Mt#-xEE+i9JkeJ2HH|uQ@<2T`3LmO^Zs7`b2mt@u{oK4q#4%j%u18lHC#q}l"
    "U4G1G`pj7v_BbTtoj)W;L^n<1nG?>W+OIDXOHuE9N{=Ub%<mJGFY)3K;??q}YL75#L<HNZ_gYQim74bzw$IL$C?Z{^"
    "%^r`KpT)Jsty*vquGMqUy&bQR5IJ@G>T-pv6R16O?aNbj(1Vm5^`g}UQUv{)UE>Dj8k%G<88rORnJHBkL&RPr^v5)("
    "+r)_Ljd5l2C?BmRSkd&@Nh~$+yyp^D_R*B#3AcgfT|NMpz3BJ6n0q7?CjYH?zH_x0pyUirKR@u-LQZJhvh8z>q4-{N"
    "v~pF3#e7w1YXh{wC&VxEWYag4Pztju7eB%JXS~V$jiEVQ5simcQ+fob>%b+EhfC524XSbU8a(J)ow~_sce5Hbs+gM2"
    "vmH$FQq%N<9ny<vdbQb`8!TBLE*56ru06csbjG&UT=%SbY2fxGr@4{;@M6*?|1M26G(fr}J-2&Z6Oq8r+iW?h?igOg"
    "R;$Hu4XCOGQkndVc;&+k!;^_kJxnxm+mSyXUxK~h|0tRld6o@-+4!s3KGbLR>xOXEU1;`I2YWAJRNdeY)kS|6jUBKI"
    "u0)}6v#ldkf7c$6LXfka%0A<w*`?CZTRnUErmJk2zH@XHg{!?(&zfy1Zb>O0vs)deQyatlPOq3w^=U_Qme83_&(&Tv"
    "n7ri~ibnp@;c)Hrc*!&Nt85I+y?Ws0y$ta1p^G7Y8*Jowrh~n!>L7OL2T{AGB&Q+B?R=DTC?{uZ;0pI4`Tk?hGxi3_"
    "DELGCDvu!G8TSZ?7$i*Q{-t$wQcb2l_8$81It6H-w@P)AEc3+_J7PnV`4c|8VK~3i`}wnOQo66|iK~=(B$mS=K6E#="
    "Q?|a>W*CtWDxw^OQ}Y_&Rnt^nn#n9C!ZdRw<o0zX@Z!+&AM_UMfQQLWAsqCtn!b>y==btTI}d{f1ce2;o*J6tmElM5"
    "X6P%vNZ25IkiAmnif1z-)514BTI>iFaHzTiR=({tM~D!BKhtA13=-T(5Ro<Fp4eHoi)8d(Lx1M)keTAQGk@Dc7}{M6"
    "pQRV4p!h~=ie8&V8RkluE$U+eRS$#y{Jh;z6{{>Z>p%Z?4$wvu^)^<)7wJ}=R8fj#P<@;HM*(V)v%A6RUV8&2|E+6R"
    "zQunQCW?%baRrmTjFGdPdHi;R6~{O1n*PoHNS{)|KiL+DIf8dfwH@!$39=eySKyqz#eYhiI!&4(D)oQ4UW#8#yJXH_"
    "{@l|2+`KnGkFvxe?6KqUIevV|Yow!iH03trU4Ps@9@IC7!}d{+>hO)ABD;in(l=!iV@~ZZ>{Y+#o}K0%&oP@4hU*DS"
    "Hp^xNx|P+ezQK0px4=6OS3J-Qj1IjbStwER<5fLURT9jWSrB8Fe}-&4Fc_8%`0G@omp!%ChUZ9=n-FluE6*(=J35Q)"
    "Go2GU<Z0j58g!)M+KyCBbQ&psE?(i_%J!<|0y%Q0YS+LIknMvj{>J^)z-dvJL-iI!4iI9<zQfPTL_ahaKYUYFFQ-&A"
    "Q7R5<+rY47h`*Kqx4!c+ETSl&JAQW0G1Dv#93`e?^rFWGek*doysOy~_H&0*f6?^et_$H}g^;+Co*}|wQ^RuM#oM-Q"
    "x88LK&}{vln{s9Rls-2>!+#C+#}R)@F3GPS(n|c^N^>aLNpGh+Vud!}lDuAJRovUL9l4%JML*<C*HQ0IfvGM{zG##^"
    "GRJ@nVm|lBxtsO%x4TM>e8cw-V#AINWMUk}*TwnsT!$*tr(!4H0@J`FQXB_-N%2!vpBHCd0+Pml!WCrdRkI3Te#02_"
    "b_|}V(oFJ%3`~B*I%i@m%p`Vqsxu#Jb3IQnH=o_cNqj1GiqnR#bZxjlvKbQl{-^~alYytp9QAGcw!|pRDfN5P_R}e7"
    "ej7@(xIuZQr)t1vBPL2M(H*Y0!90Z{;si^6RGoMT*cw%cZOl~;Oh|2Xr>IuD3YRbaI>jWrJ0AR<S=d)*`7%7|2w|Cq"
    "_B!3{8tKJuL1IA{OY9iE&^jtcQ~earxo4tp`;f}1ZYw=`WsRWurfz2oAAC|zwQLZr?y6zeGJ%_k0_-}CjSw8@r#wWp"
    "AJ<cbs*qL;Iz}zik~rJocHZuOl{<o`_bPE$#}q};d3+^q&Q#fR=3;5p&ljTr@!wLaih8<*{)U3%D^zT84Jbg!!LQV>"
    "6Bm7ek2*81Vgi+ZOUo=`wtTs|s_zoD5+wYqhCNj^&;6M1ilpi7xVMyxId@sd&CSigaznVXNiTlsbut}QpN0TcnrOhf"
    "uaLwWH9kig^#k8^?1OnLmAa}MWF0y=VtA8izLEdXX#Jh1D3A5&K{reFxWqA3z_(FsiOK^btr5u%6f3b&eFZIZ9l|TD"
    "1mn}8KG|K5)msZ0U}8`XYZ#gJ6lb+c{!+}&+9hQgL<6mF-(E3^)M;E-Fz!xkSpuwl>6%Jwvp+wS8Yt#+!xK|CtYSqc"
    "wu~Xp^G$vBd88|7X@gtGyG*rO*@(N5H662-`RIB}YsS>Td%h$}4=03AYT<HuL*_yR0FF<wq}cLXg*r&u)cY`LK(nzm"
    "L;6)*j2^D6Zt=LvuWY!LEGm_^j#(Ote>PK5r3aYsBWz|T5)(Cci!h^9DJy?Fo3sB#oe21{tZs_wACQiSUs^y1Lf4P7"
    "h!<uhlYcK>nI=m7>Mv@7WeI}3Lz5MinQ4YqtJ+EdQ!P64)M`EX5h<py!`Fw-g3pmTA4vMp)TXOc*)Tpkp>p`nM(CSg"
    "=#;6ZlA!R23*7bt6?NL8&_~0LMY~jcae?52b=bi5jeaA|xyq!hkAj@e8WtCN1Yx{bV|?XLVTSvyaz)4Q1GEy9U8-5w"
    "#YK`Z3J;z&q6GA-xl|p+>UHe^WvwjVx10oc<^|lIsHNUjJm3s4tLzCJn&#+zCJ$agV5WAixM&kgk9oItAo}_qv5^L>"
    "`u;BAbmMxn5M}9itLl1Ug_(qlCsV{|=sIn+!mMQrQ3Az7Ce{=7j&i}2jwl4^tLbEAg|VW7eQ8v{`E4nDtZFw?=hoD@"
    ">WnZiJV}&bn&{fRYQkaH4$x?L4VFW*HLO}Q9bcTP%MKPL-+QjMo1ZNS(5X`|9~sn_M2N16L~ar~+jQ~jn4Q!epe6G9"
    "mDbYvO1P?(_&(Xj4{SwUAF1PhMb}d_01pb(ZpB9|hT(LZP8WXPP9lEww&@sz$;xmR!>E&1i2<UoQ?Nuj9Py^_RDIE4"
    "744OBu>D&8icpE0$vEu0h{1TCyOFQu`{t_Z+Mpn<S{z(|Blp>`EIbd5-<WCFi@$Jf7lU?aF0GZz%R$Sm$G&0s*LLlj"
    "c@EVycUHj|n&u6+FP<>vnR>dIxnF9x+_@-jqUt7fwUJ!N&%NfTG|^EZWq|vfm?bL2C)s%+Qnc(K4jA6>oz*yRxL|Fz"
    "-|oI|!d1OK-vP~Wl@}A8@Y)(!Ccnyi0(S!%HE8l*-g<>?8Nw7qSZvu^yV`iGPrkP|U(Ecsb7gsq?G47n${Rl?`RI#U"
    "4)lTLTQ6a6S5QrDm(D%wEzypzjV2x#aIykBaAya)h@HxSXybW+NT;u@`dhqmEY+lMa6A)D0Ki$A_m!T#L?X-+G@>j="
    "rH2TIaPln3WaigZ>!ZU<whBe~`;QrwHq+-O22*>$gJ|g}*C<=`o1S-Z?a$OB7N6uJeibXKk01(x4vr@&ps`EK9m`t5"
    "c~%=!4R)ddYh#AkV$80p#qNc{^3&8-p}J~Br;xb*?RH@p(df-(KZR%HK06V0`l?_1ZlcTao{N@2bS;MK$*kMhX!=^="
    "K2tTS4^>)0XI%n9eMo(>+Tb$uf3^rRCB%oWmu;}rD1HsH;M7l({NW6f-68E&b%Y^B>s5^3!b}*1#nU7R)5^A<nU529"
    ";!T5EY_`N}EpZpu2uUDbN<#^pKz%GxGjEO6&*%LLO%;Pw08A(YA}%#ue!biab3+ITm)qKU6<vKLq+`_3(}1xc&WB2#"
    "@&O-EO^8SK8lz*}meNz}88*GK`ddK9;?!U<9<5$#Pb^MNjgu<DlOlJ@m1zyKImthLvSMbjyU&bV2mKm5X9iGuUaqlO"
    "Sz@uH5&V>jl6HiQL_^GJ=rMRmnW_c8BX#4Ph;q497Q8Oi$FAy`wNk^Brkjy)Q0RMv696>j%*SV<+mF;E>b@ic)AM5V"
    "awdz48bQ2;L_LmUsb=xxL$+iU&eS>;-8;f~7_R61CA(Iq5Ix?Z-N9Kx(igdSCZn=v{Qsp==`JnNuOD##M2|0%lPpuS"
    "2#s9JX7GB%=IctBD3IiX+KH87DBo+8LYAarIS%Rlc|!0knoUt0d#!PJ_WP9l@|0K2DoVKeu57H5TzsXm#0l3z@k727"
    "_dQ%S=9Ac0HO0OW9o6H78!&>QR;N_{rC>DH*!2(P87}(jd&~H}$n<z*P_o`y^?gG}wjkC^V#|T<i#XZ})X>FK(b~-7"
    "Bk66IgI0UwNuMnMg-}IZPase(0^V>#rk2^DJuF2)vQ2b<nP-T6Bw$U-2Q9&x+aw+&BPfP|sd@#vSjYfV**6!9*obbW"
    "=V`#It>1|yT3bAq`2o2jV4j<mS3UzK!NSc5TqRK~3q%9CncN(I=#fuPv3Q-MrgT$l!;ECdloXwESQxoAPZ}^&l{E;B"
    "&-NQjq9<Tj#hBM&ARe{i4pwKX(~d{wF=oQ(fr$pOSKdNjttw{ex#~x&72fD?Uy@%`R3&B$M2PM8rpsU_?cuai;>DGt"
    "VQvlb)e{FvM22qXFNjJq7*<6BCBLL4UQmdttc$Ma3**nUM*z%_H?@3=Dz{a9m(AmXf+Q$=pq<Fu;~Hfocl0$5*|vzd"
    "+7TdvR`u#%uCAw59&Z0}T^`6^P!yFTWy#`VytLDa1vcLPsQ4Uts5M${<Df~#1Gm8xo~Qk^u5ERtlq-8_EuDIzYpCuy"
    "lVP$lr*OuVH0AJAd>i$7(8d4so2?@q2VLmLcQxZYXdUs^;n+~!PRtr<R{b~=@`=zJ$^RSPlR%$U2L)<U0sFrc#Z=YY"
    "xt->CsQG9YO9=ZDP)W(X^%^5!@sn5__Yp?qt#UrTxNy`Onip#;NQD>xLSfwUspzNLGVysUhv-bBBKz@1JZGi&>C_9o"
    "EGV8K1y=JwDdmc2Q%pnKGiU<NY6C4U{tLal#(;%t)gY0ls+*F}V$%17@!VeTeT0loxHy{=V5a%HdBG9rYxzS)XiUDB"
    "lh}4~`C_6$0cucXu3<h{dZ1H*HV^8S{5clvF1yY=7zMoJQ8(&XZr{NNR9}Ai&0U<I59`pM$%t69%u%Z##Qr@j4~4E+"
    "i=z!i(o0u+=UI>(M|K4eYQ9b}*cC6|%$z7PP;R+0^box>t0gG_zC(%Dz6{Tj&9wZonri`Kjjr6sa;!yN>7+nlZam_~"
    "c03ay(T7p10`SyTNl{e0ot<j~47xUAKZOY5`BV`kJ+;=gbM)K<(!Ayf(&rO1ZQTP5PRvIu75QW72Z?vgcFZeaY6sUX"
    "lXKXqB2Ff{WnS<&SJ#SNA__^ZEwXz>cC%~c+7g=d1_w_MI9PJLM<fOxHfNKTfF#P*UQhgW`16e!{=RB(D~0_qv(XWy"
    "mWuX;v;!XG3;HX?M>Es6#y~Anf<!iBxMzv94XSNmuIkMlVEx7i6^h9+<;ayq6VDRgI3F8;zO|4k%K}w+dXFJ2&P#g<"
    "R8+Y~K{5&{umF7W%a!2%)oEO5!GuD-Qi2Z-`dm&{G2g`lhJU?}zbGPhG=t$Flhh%zlh&Tao&;cT%jQNsNYtGbkkw`U"
    "29Rqv-vuMFBMM8N%o?Zfn&GH!Uuk75woQHc%|?rQKPM?O0dmqiA~U`Jh`7ivPsC7c7-6JGGm2PDxxH9hVlihPknWh;"
    "-u)IDg9$zZD_0Gbp1K1KWxjB9d4>=b$tQ+`^$7`wQJwjFO|3~py_yxOOH^00v1PQ~c#c7_V-$JAgwn+{;TBg>i*lwt"
    "YV%`Q&{e%LEtM$)Bx?mkc5-BI**!!Z5z1zYS)dl^2l3{!_vm$EVebGAyEYt$N>7!3O)VZIAwgaBOzehb8?7&(Ri6L_"
    "cl{8Qq?pnHFljkTn^od|4NThbqG8u|&C)ZY=gl0UF0hh&lM^BF^{d$ytpu+xqcMk~D%8zQUt3vY<TlV!kUTFncWCuY"
    "!c<K&L8($t!0jm}cCW~ap{0=O)sWqmLoyXGH)wM~rueu(G(HjeZE18m=d5|siZBF-Am1M!D9pv+8~6&uV$Blkg6QVG"
    "!wg7N24I|CkB;};jVsu2@=~EANL(0p&BV-1raecW?B4RI@KKjI%$@&!eyIkxWoh@qfI+mX`f#u8`9TKksv-d`FN-Ql"
    "e@x0$-WH|~4FLqKs+KgEqoR}$jI;DF=B2|c=`fz!K@UOlrk<8ILtfZRBs%9bSyh&p4v7@Q)ixp3j!(^n=r`FvwDYL_"
    "$&tK!ss_dHD4_5(1V7jkB3OS4v9u`?5>3r0QDPl<u0)&XJh~4%cGqg>9Qx`A1w?2!0%x&nCqTHojH5nUiQbEbMHKDj"
    "9Kt*znO4mBv0-LygwZ_{xDsHn(MyREW%A#(y5L~LOKTWoEl?uNZx(R-r&K)YPU2Lpee22511dKot^?XRkrUXO%F{>z"
    "a@0YMY@3PUOFL;HqGxvHe|gAvaxq0?^)=POW{-$%T9R8e0FZJiuZsk^;-{zbrH8Cpa4{(6KR;HN3(bS91<czAB6Ln#"
    "e*W@lYj_=7#Y(&(QU2kmj`CFlwxuzWfq<e?aRh7RC#{l&47;c+g%fYD=7#R0w(}1IZu&b^n{l$ra83S8QV!v~z|mgX"
    "%Z16wsp`&9HN1~}z9xV9kgrZmshg4O^Y1mqYq3*)lXs{L5=V!Uj5SMc{O6Kb*{WZHl-a67ZC@R$*g>61ywKdtq_ogQ"
    "N6RVveRAi8YxB`$&479i;QrXb-#2G0b$U2J`?^Px9+N*w05Oh+>Fi(>GlVGFQT3g8a_^AB+~dsPqJ0}woUbj{J)2Re"
    "VQ`!IN5nB~DbHSAZ*gw(rgbDf%7l>6#uMy$dpK}UWCzrLMq1%hZoSLBHN?97q-U1%u2(jNpMn+y%QE-8&A<!GD@cr$"
    "rA2gNB#;r*?z>vs6YkOgGzS%-tw5h-dn8)eNR@k-bJgSUeUiTrQE>C#!khs6c2^w(kC_~duWRSFsvZ8iC+bNPqMudc"
    "wS=L`)BmQ_CB>mWYN#n5t4Na9N|37FSa!~f!wd>0EtlFOU6mw2-0ZHp8Fr9$OqFp>e4Iorsf1NWKo(GM0L}pb1Bby`"
    "|KF_DL-jUF^blzC;;!w1$O{2@(~k9U#T=PM*eAcZHT8Rvhtw=Ypl79Dp|~Ct0B=;Wm8rr@HBP1!4eb#nbJ9>)*$-r`"
    "aS)ip5kFKevVF*oy1IzaC^HH)*f(O7Rv%Wl8#MiCbxsPRi)8cu(RRv})*!}B7i+#w@IRTA=_Nv$mUj_#uB-`2LS?_z"
    "Q}X#CQ}g%nWBEczJsQN1OtP9(Yg;w!0t2A1t9B7EWf`yX;^3VPxEQEI2DwpL?fra4c4n9S2U+kM>5sxdaD_RGYu!_f"
    "fQjZ!EpAV=Z>W=e77tJzP+iGwi4!E((rwbiuBX*5ZymtQu9kCbJ^^w-*QoJ^^?VmJD#IB(Xinyc%+6D+?<kxYIGg)@"
    "&J-<zOe{S_rp<UNSSCMHlU!qa4iGKkTHxku4R<_ntbm$DXF|TSEFtljRSn!izMF^M1a1mwR(iDbiK=?dN8|2ntqXJT"
    "rmxCz+KF`!5zg>^zoZ-Qf}aV;n*jtXj%q}UX%)QLVL(MLX5p#mWaYJ#>CLXCxpTTLax8yIx53ca`bO+(P^;-@i5j4I"
    "(O}p_aqlbV=^i<R6B7`<VL79K-D)`~NC{9^7U*NMO-V;heyIYTJ0gCQ|0tVZbzMw_YZrw@wLi6l%xbR_YCBAvBL&~g"
    ">@uvi4p5E~;wiR1f3OYL{9xHw2PlFPUotsk)w4BfO{fv+AtYS-FXU(pnz2#T_>}zJM}rU*R+V71X7P$u6f>-Y?*D3+"
    "BZ&YNdd&Q*X2Y_pvo9NmaGtrRzG@76Ryqc4CQ^G!{@cfl5daR11K7h00vqiE$RjaC?lRzN$w3QS_{@$|X_1w>xDjUM"
    "R~Fk8spw4_8b4=plr2Zr^n98>B&8)zJpqR{w8ak=Svj;#r!LTD&=x!q$s@f#ML}?{8E7%G0=i69qqzz*vjJImUb+ch"
    "t)Bku0dD#N+k5lJHrK)UF#fZsJ_7L3aSP?I*1L-dIytfpy5HX_G}+|P?g|WLlczXc9T7K)YQD6>Mig}bC<wJ&r1=$M"
    "{mT;_0;VtC+obH+G3uw9J14(ai>khvnsz?}+Hd(AG{tFyJu6tr-;3(8o7W};eWHExhqe95HEr3_c^l7kJX}CUT)+P)"
    "V*3B){(<*kSA*;IsPZHJkdVGPDw&3S)lZ?TT7&i0#uu`>!sbSmmONy7uKqy+q=0rliAgR@cwgW~7QGP?T;N4h!m=}5"
    "m8=UW=x5<V&o}uS*}4nc!FRF4ub>N&?Pj%zawr^|mF*W}u5CT^)W32Io|)l&!7-AZ4KLUjm&)vfJI}mv^ujOZ4OSN<"
    "uox{}tRW}NtsSA`vEyMM>6-GKjTVwX*3I-wp!GtiBR=}lOvc{=#M@3+O;2jW(gi|XhcAe6{J%ct6{~GxjgEY3VxD1^"
    "8dUe<-k(~6OU_~f*KHsf%Kq{PJTDHy_)@*9>1F>=BigUDZbk2R(4H!&93~sWk&s@}THrb@3pm-l-*;>5VG92d2hFUQ"
    "Sa>)QhTOGp+So=}J(;)KcKg^l)h}_*UjdTIVp4k{N`_1U3L=fT2W>z6OYs#Md~^rB@U!JkhK0vy<7N6x*M0FuF9Ain"
    "oQ;YBw_-LhJbRm+_O5zUHlm*Nr{)EwSt5xY$fU&mK{jX}iJGNDTA!BeOt!BsUQ&~rIL=55Ke|_hJW_V_Ix3#PRM3it"
    "XqvhO4*Ec4D7L1Dx1Af>u?RPMRT`kn8K4jy+o7WYxk5>ZY#B3=mjGXuXMbUf&G*ql5D_L%^?Lw`V#r<W=4k@7N`j2}"
    "cp{SaXlr44Pg%n~W4M2k%_E>!Uee_Lhi!U6slO#pgMudIvpC<`Jl=({VpRtMrfDr9Hr34x!lws!^~05YPkRj~Jw2l5"
    ";W2q+v~Vykrn@GYqOG~M%ric^1_ivOn_u-V53M79M8Lb2C2#Be^Ku-T(6gT^<H@jI5NIzFm8ipEC+|iN<5y3zEhEj0"
    "g?N6#=gSVcL4F{6Yxdq=VjUFTr(&HGmHkzG|F`C9zZ_=v_Z3SohPFKR4rTAIO~15DqyRNSJX7(VDx?^k$snUpW;JfT"
    "Vdi+Vk5DQx=tor}+IkADk~emWTa9Xq6OE(Frx{-8DrOqg&WTIB0wrXDIAJ!@HN$!7!=Dr}mE8=n!7g}NR~qmOJLJ_o"
    "4b2Oge~$0LQrV@caBSOw5*6@?Yt>WP7ZX<@SFNjF!I?H7u)Ndu{9QKiPl}GYr)9tgd8Q1i#RwdCQ!s0lkA%pHaDzIh"
    "^4g-}dK7F-NAFA~HRoJYMRlgt8X*36Ul6ce8#{4Ye~D$OJb2V8%JLZsEC=#QR_=wxWtNM?u8e0qx@u?ArbH$^E)~By"
    "ePt0lMXlwn{ViO*1S$LKJhdP&00DvoJa$4#JvIrN+N<tH_dA^Ft!ch7g}}2?v@TebPK2?c<K$#qT5+Ls4%kFp4ZGNY"
    "eCmSr4dftkG9UmV9g~4u-MyEK4X>n$%WQv_1h_evJZ<`(2;uZ_0Q<yn-_DpGt4qX?Dwv^SYPz{Wpidf^!gKw7%-$i|"
    "!YL1<_eYD@d_;|l#RdRSqpxUp1FUKCA7mYYaJ}qWhRidv!(M+G=AEa1b$K<vAyGNvS`CJN5v^!}hcCj>(#>=OE7j0$"
    "CiJVdbVesp^wukMp=b@pOo5wz*&zUHm?_ve>W+*CebnK)_u3#N*D)3D>dqg|qo1yE_c@!ikNk*swrU(JEhc64f_%@>"
    "O+PWQdNkIH?9f%uqV`yWTSP01d0O%OMz%z)YUzse(ppP%5t|abH^y3<1GMCAb^nZY4N{z?*9Jf~)hwSi5%v!sHR}MM"
    "P@H^}OWj{5hn_k)pVh-4+lgl-%~HHncJQ<S1+D3!r~6R@`?8Xs9|}?6AY3R0ZeeK{B})}(mZ@cv1%W&gueVk$S=02q"
    "Qi9+%KZ*+gbRp_;vP{F7Od}@)E`itN?C~};;&gP89{>WfJ5*kp`Sg@k!(=%lHR%6cV?fmW+DIaq{P~HTUExeaNn!cC"
    "Eo&HUaD{0f4hz=vv`Sl+pbij0!Y|PQB}~|&I<c-!*s#{!5`K2iIHqB)>f~?I&Dk=~Z>rsXQimng99(h+2StSlW`|n$"
    "hP~ywrf1LxTmtKXJ37~;+z<lA%>biT(q}7YwBT-_6~u~PlOMKaz-xuG%RuFOrp|LhV0pm)s*~2D%vs3MA2b7}(W~w_"
    "tCtR<{;Ys8c)^<^=)+Xtlr#|*fGIC$YbdUP#@ytvJhcP9%Fu3QuSo*U;4-ONo|tkg5or}KTIu=Bau&o82X8M*wO5F`"
    "vQOfrjVG}hCADc{DBt3wT?p|2Duvd)>S47MMRj7_Kn==N!nA(rx3j?)Ggkik2Clh+OD@rkB^j!5#MY`o<WUY9Oq7N~"
    "(c)eQ&vl9iPnE~-p0d|#7uqT6g*Q~h5cZ~x<`e$xUiCS$T1D@q*~jEZj#%x&Cz7W{8Bcj*=rXn*#0Mg9q5M&xE1G>I"
    "zN0FD^RAkK$vYHu>84uW_2r6^4!-=rs3-3DNKeCYjPP1>&(Ub+7`EvRykgOZrN8(Tzxhqq^DF_Qh619YC;PmXR1p~="
    "@46odpF1c2Rl*AS+JF319+lcb-};z1hh6D;PkTIs7lcA(fG}qr90`4(1es*9P5a~z+OthTDo#iNC~&!{4rnm4eDs3f"
    "1lmwxFKmR703B5jIhd#u`g&~f?wjWi^iF@h&96x8$bNuBGt(kW&K)!w8mC0gUXnk5Vmb&lZcS|BEdL;<68V@DlZ{&2"
    "6H|yPb~;B5^Vw+FGAoK^5)(t#wg&G@{<FRjmoM$%TO8rig2TSI%AM+=AGUcNi1#?i<Nu%u|Kx{{5-sxB4>X5VnC2VE"
    "uc}8__i(8RjDD`@uJ}Q@VgTOJlm(VibeVou30GKxJPiS<uA;3;WK9KAuo{x7SLInjerbk0wStQ5#4a*R)J8<?^JtB6"
    "`M+49Awi6=S6h^5gX05Rk@m^ormJ4bA3tqlqTTYTBJ=4(^p9MYvT>y~{N!PuZ1H9~&sIr&_$qg6f%o`gZb8grS!r23"
    "VGRm!XpnJ5v9TD#tBC*sFxuk*4Aj^`oox1gGtkK*a%ig5rYiDWw?s^98p~ocHfWu(JVat5C}+CmrbWD6d>Bhv<TNsw"
    "?74B1DscOp{FtUzAU@DL#<MX)v};H+Llu0qPU(uQ3{5N=TQJvJuJ_u}i!tXg?e+&2`18e4*osmGt!DcShK>TTpAFH4"
    "?JHuj`aIfQLa*HrVry0B$YSMqYMzlI-FiEzGuRZZ)v8tQ7#ATcfC7f%fge(Y>8KN^jb<*+Lnc*b@@7M<76w2qS)v`3"
    "KIxY<mv8Topt;p-f#}6mCBxE=5QDv<C7R)`n0yM|Izmy17Rp>@zs^yA&Hj|nHM0!Pl&RN_0&W%W3!6D}<g7<)%(V0#"
    "x!sf=3!9+}6SUv`OgI8;jVX;RpqV=xD>$yNElDUK5Lza@X~j+xin4vkcs|f2X02!E(3lSzAh=sxccK!tXIE}<Ibx#3"
    "Bus&blWQ68jmgn%tX`nhi_<82@!8AGR!8cs?}<WZA-a|VtP-laJ59@gPM5fZ<#1sR!|M}eg*;dWS9%ZW(-H}!{>dmn"
    "T!B1la!ez#u0qZ#KdHj$#CnRpKi(l@+7((R-gB;Ca`+E7hF<E0ppYA5*Yqk<mT9R}{%ujeQJKAxGQ65!*>B52L)itW"
    "z~uM2!B4shY4nZdmeI^s6Pue4kOk_U-ieo;y@;KdU0ZvJ_z3jYuu3_4I6fjFPL3+1#+e|W2+ja)<HYx5Z=oe{liUyF"
    "`c;iNCV#D6b|e{ej8!&UIv%IYTFHC4C0NR@+CiDRrLdDqEjz*dWT48(n20S84ODK~vm~*hS6dPTaFL~xpocBB<0W|G"
    "ZK`cpSeiWtDxe<z+!_xxs@^-<1#Uwyu$(BiJrzqvrd1Z#_Q^kq@5Dy0=m@fP0QmsThKPKLzZB38x<R6SZjU|p1-V-`"
    "m=2A#oKnGQMpa`u33i@IUtmr9=#olbbgAXo{wsuES<@k-sVzQ*_u;ECz)Bh**oqZjfh|VHn0;(_S`bFB$^ZJW)cVMS"
    "Y>F$3?yuGTEs2WkR91%xEj|a9F>vMHFO<G%ro#Ib*&&fxJxh}lf!*b%xvc}IxRFO6VE@v(qw_PFLncpeC>TYoWreuu"
    "-di|<y+#zy_a8UyNJRYVmwaZ1nN>$?^!?qFY}p^Qbr8)!SLFB6Q%T6e2h$S>y<&kuw3Ta$W<j&6_x$<cE7S!#M6B@Z"
    "xKB9`zoecYv*-Vg53F{{E?ABhpABbL4dp84>y~3*U76NWTX2e9Bicz>J(E>lIs8!ORVs%ZePbd$%(}kJ1I^*HDxMhM"
    "1^Fd==@xGhzQx;ul=U~ZhSDxwDjGK3>itWkP>t%*%2_xJOopr?gBD<s&3pjS;Y-^aOyrES2Ts%S)h9~W79T2rx}4Sw"
    "-n`<2jP4!?EZHP08eWn=ZVlJ(Dn(R!FpC7oN=u8%73Mv^a>`dcp;^t*5A0UWn)<ZsjOcR-F^!5bM~Iq%_FW;g4J!Y^"
    "h!}~q(@*0FX->+l1#jlI@?fv9!rCt%XGD16Vi#c%sP-WpqC_@?3>4?K>(|gUH*fZ+g`+F?73=1D_XbEPj&RFW!I`%s"
    "$}RcFwDeki*N|;hG5(9NYd^+AyuG6uSOR9s)>0n0)M;wgVw1s@&$JUV_s!Fqj;zXYb?u+%DV-If60|<1niWY}F;*>8"
    "+v<v7D|+^WfX7ij{=+tBe_IDA*3n|FjpNj`;WR(Ns~HWuABciuK&$WFDKV^$U2xXe%JT=Bda`(=t{`ELYd8Krs}yqp"
    "rv^Tfp=+7l`9XW>_ND+)aI8sAo1ckh-?x<+FxCw6&TQy*rEpLdR)H#0mf1fOR9^UV7tYpilSkZLW}QoieP9b}eWH^("
    "mJ;uD6-np{{k`1H4tARE340Jf<#3HkqC<R@sI(eStZ<`{lGOumIoOLTI>VItiy0E21xhurx|<Wi3XFn4cyOvtmAbYs"
    "THO*|$VM;Vuf6QuYHhMK1fgfxAZ#DDo>?<0bG8T6-qh6J|Amn+aV3|_615<mqzm1ynmY+`AQap7-?WlLpS+~?uC*jr"
    "{Hyr!@UXNO)JcrVlad?tO){Gyg*yaeph)(fO+k+lDD$5*ZUR6)w*XNz4FU5A@^892IgJ2$(TIWh;bZQW9__fSP@B2Y"
    "sJLboNA2*5jDIkz<Z0@fwu<;&Ls~b@u|ih0RrrGTz4Le62gf34x#tfFFdBdSxUtNQYR3Pl_L8pZXLa2@V-l!WL1%SL"
    "{!S4fMl*<I(9QZxJsIUJumrK7$5Ub?5Gl~2{FrjD(r!0HNgN$9WvR(|Fy;Z35)K1mJcav$26qLQ{GZA+)R0>UI%Q~?"
    "yWa=BW9xJw=#Cw^2Tdog)rj^H;FIAPBS?LC=60^MFar@_1$C7~ye%dJu}mzN!`I@JihbV!#ZVY*!3ETy$^$Qvy{Mz{"
    "OPXGEB~93Njk(}@2H+b31(Tndh=5~QMHIo3B6R&D9tG-tqihuHXSep4jvA|1iY($^zWj#YWXa#Ng@5uU!w|7r)g#DN"
    "|1+<;XiEwGeMrNNP+pCQV~JT6DwMN>i6uZ&C1dk6n4ggQ5rfAJU;z!tacpKMx@vfjPGw&eza%28i@-)U)>NJeu<iHE"
    "!K($f-lMF878%K>k~!B|k7S7JFKeQZ&s_C+V|hxU;4chMms%tFP6Ip#WbLZEd^~3ua20w(qM94$fYhY~mVzvmf|H$+"
    "|Df``0}D2*D}>W}4$~4LF*hRaCZKmOCpLmuAtXYPabA8*y-hlPE;dZZ&0m@(t`%WxPW(BlXd!h}At1^fZkzn$Z}=qW"
    ")mwENz#o!F({@zDdPo$w;$<#?b}aeIn`k}GOj7A)xbbtcvG8l@_Wm(-;^)vC6<cSh3IiVg!5sJRlMQw92D(I~Z|)I("
    "Z{{oK#!aM+I%;zOXJY-Z-8k%MdlLoXoXq8=?Lbb^vr;!oNXBqKmgfdis8T_V=bJe@noJ5j-p=%c0^l#{)=;G{4Pj&u"
    "S)UYDIJ-5&ZbSw<-CgCqU$y#Y^v=__w`FUR7p?W(YSdkopB9m7SWr#rQ8!h`eN<%W?J$-iMOr8e#+#guqmAP5F%l{A"
    "O6i++W&$<+P+J$;Hr;8ChICE%I8zcic(ZctH25*i$1xC7u6)1hFvf%?$^nBBLdyd((Vr1z*J~uzpmEc)Mjt%>Mn=kM"
    ";p-C<1A)2fIJ045_9v|?w6{py3ni5!MB~87-h1mon3y4ZAUAsUwmHoO?r&t97t4k^X!%OgKx4<z3Qnd7Zu4+N*wq@0"
    "{*b|04zp%jS#HigB%TNxkTx{~J|rFoL*-d!`M@UwXSJfbP>UzG8;S0T)WIg};}Liv<_eHj4GXms^uqABols!ZObur_"
    "F^Pv8VXJ~N+!jZ3Tu0R!ioIvkQ~DF-n(3+ZEYX6jS{HM&FWQ~<<&y#pEB0exIF>a=6f-#__6D*lj5b(#oP2IY;Z)+p"
    ">F=HUEsp1!7_MAHxRC@KKeD>n8}D6kiv7Gj*f4|gJ;WHKd!OO0uln+dg(y|Y;7f6HbN7wmBBGD>3dRD}qv9z^IdV`h"
    "&k)a9yJM<jxNnEIaO*%aeoOZ~^1Il4U!YX2pVG03)vY29<`-2m1eNQtH*&@E(%#rA!BJ(-0a~Cx*ugOZ28Q<FepALh"
    "Mm>5w#m>40$8XFFdkxoF*a@7@$8cd~Sx0gJ^VfT|@VVLt8x(`j8%hN!$lG-cC_N~?zl${Q1p<<hF*w*^RVZ?0Bry-s"
    "M<F!iN~(yUtH?=XhDm|f6P*Ib@H*#ih$&Tb&g4P-`{CHlht9@6U6a2NZ%L_mzPxMj>|3--*gof)i@C+47ZKa}31OX4"
    "sc+mt_MA#jSvNnchcATg3i&xB`{}u!9!y46PkeXoD<OtyV&-XUH)6VX)!|KA|ADSfp?+L0x)3<y%7=?+M^tRriNoKR"
    "{qR6>-*n#2)b8z`-D9N-y0o&Gfpl939xMzKC=MN?gTmiiO!Hw{2c)>^dY;I3nla;|79gf@QI+i+3MWTyF~1ii{2&U1"
    "i)|=<o%SkYe`uR`Kn7tr-$Q9h0rum(Ki+rEj|%6+`Z5G#Z&#A&#J)QQam&Qty(aQY-}riCe)@M$xpJ5soz;*u<#0<L"
    "nXl5Y;{kn5`3drnw>8-yy5^aB#;IrIdww6=Rtg(TeCA#HQ51heHj8BWrT((H8@(V-gxF3L*3zru`jq+AB$pV#c4Rk1"
    "!_lh+!}lTiGl08YhY0iW4L|b9WYqUn)_ka}VOfszW?8bwRk`x+HT4ZO-s)6b@0eaUR0(hJ{FsyvG*v%r@5O&&TkBQJ"
    "VAF(j&s^8q_z7e_n7zt&8QE3_H0%}<B0@}On<`kSofGeOtc;*t_JTyEd(rX6gBS<XsqMR$9KbV_JrT?zKA@^ZE3Wbf"
    "bWwX~i~pBT8{5N^KApnrIN-z<G1bWwnb_38eQ0bajT)mOV50K-)(jabToG;OhGWZ*>~j@u>G^98>sgbci@RJA#uY8H"
    "%~@2o8@bWm0hbjHm*~l=g-ct(nbqM&HoU@S@>*WZ&RaO$_J*S?x`69DB?1PlmSmpT44xkTynTN(@3K22B`=2A#$PDW"
    "G>20R&1wptZA)D#J2sFZK4MIfH+glz^o<SffY%}16g^Jx{p1m2`MPvu#E~bX$56(tGn214mfwIUL0V;LctZlUI4SSB"
    "(vh1O*!Yt#%8Wq>sltA#dlq(#I6@^~rPCvK-Kfd~<zmyf85=0%I3m8n-OV-x%tjfydh4_m;9=X_^bR=3NQx+PzE0`T"
    "`}>K}<|d}Y&@J^WznYPC(iH{F(`sP2+cPISlEwdsiCW!yXG&)?w&6p?Ok#_sv%Y7W!D~dKMrga`9a`43n7o9mL>c)~"
    "WU*|Bu_$g_16xsAy{XCggpE_i=J-bDQ$L?qt$VPeR8xYLA7ajXlnCe8tc_@{0isd}%M&*}p5u|1ZVq7{(1xO31%dPO"
    "(eFfHm|>WbUq6%+n_q4W!;R^MhTF7$;XNzL%-uVM&oB}J=zsL)%LPJQ^ahny4max{JvDF$iov?RGd3peTT*GQs`EM("
    "Z9E}dq@SPn;ThZzq%hr8D46>MmBAbd5$^v2UUNE!k&;n^#onkC)t%iM9>x1@^X7#t6QEMMD86ya>b;oDpxJ?QW33RJ"
    "T_UPUkppti&z0q8>G0X)Ee=0Kg03|Pv@-iSUBOF*Rzu5ts9uYJjn*j63RdTy3TxNbf=(>lkj5>J>agj(k)GqmCU>gh"
    "$e#Frf6Bn=z1GDC4ll|%gP=67|Em)#9v3#Od1-OFGSWIgi{Bh6-~+ZKk|hIbm{CxBtZ3DH5)x?)GO$Nl8TmAYJ)D?w"
    "$zNov9}_33&n@dJy9}goeoFrIP!MdQr|vHk%yf%TP@f|f)5ab94jY&}ry5z0;Ly=cHmpYDbHyjY+jcr^H(0hKZj1p}"
    "y*u~H;jXF0kBabRZy+@FAGg_Y=1@2dK(%w5Lv=CBnk93}4{+wiegL8aQ(K}D$}Mxhh1z-?IhP4Z72|%+dSG4h_R3}n"
    "pCOcuGYJza<8ehFC9@3gf|wHbk<OTsML-mCb8yT*>Oj(^bMEYAT+(CcES)%(_lvH;n(vj*3Obl?8&|+8z<O3L-07l("
    "tq6&t5xwlMCO6s?gB5geP_K1Caj_0tHZhQ~Yg#evhUz4F5A{5znsH5UP49y=$WLUXG^lpGSq>-J)tU~g2L<jXdks4="
    "{1j&{0j9s=%$1$Zx+5chT1!j|I`DMQBC$6qdXdS-GsA;ERQn;kww;YY+FJx)z4^qz>Xjuq+2Xf$&wrcZlc4t1vaGXS"
    "<icqoyI_Pbd+)8<4bGgmA`ZIa(0hfm1+|jba;cqNpH%vYbKNkCQ(iBu>{*wTd5%VNlsHpGbXgVNjKbW}B5p<wJfgIa"
    "3<cSOnuDM)I*<c!q64Me%$kAgWo_sQOq!L@K4iu)sI8hH(ibT#<1AMelYX-~H-i&{B>zVqyZFDO;!`xZH~q`UNxdqo"
    "NeF*&)!`YSjqd;jyAML%#UG_k62fjb_$IsdD@dsi^YQ-8h9Kck#TGOIW4IWDHrNT1G=R|lRCU$JnM7qnOjW6Q%Yn!D"
    "<3^{hQwb8OBBsbE>W$aHbns@Po=j0963uAcK4dkw#-FLNIf6^~WY{D9T3$yRV}Dm-mZ0@QOl@sE_;zfO>G5gVWf;ww"
    "zi5u_lXA^5#dV=`#tmQ5S)zcbNkf9@l*M^H&5C_2HoVgbCWzWf)p#R60jE|o0kcv4xE{07<5R%iVul}eL4Be|9h_P%"
    "eW^gb(0QY3a-c3y(i%ljff>|CpqTx)S$4H<TMhkou83YFRg3~Yecp<dx_YG{Wv4;dqr0d)_7#UV9@w5>R!{k4tTUmt"
    "BBV#m#{tz!<i6F4{fSVgpT7x+MeFKMxT8*o2-qN+B4$Ccm>V0b8f>Ub89AKuy%W{*M@epVIAgFNjvmRCBM<F73+H@("
    "+d1iF)pQLW7;yhz(oIKn_{Om={JTWG2c{b@Hx3{hHFUQ`oQptyMGw-El_K5dpOegH%E7h~NT^15Lu%;MW<Bpg5eCTF"
    "K)(1?doJ*90{P4E%&r~=H;sZl?kkN@9pN^^E^3RB7jeP$eNFy-BGwF(Oqo}ZOZ=FY$6$0cxZ5p9CK%<6t%aLEfTx}|"
    "5mz4#;gI~pmeX@&%X(55>0GhLMPGeqWav?26<|o^P1ib)MfPl-43LJQsM<S$m|Pd)pFg=z0i-~bqc+%diNPlD{ZFZ;"
    "kbEfCgb<;ioR=Ih#YPf)M_kRa%*o85;V_wWeby+lcJZ-&5be;|V5GPVqjuC3d#ZZ9H$cPN3lV3UEJbT&OLCiwIc&`N"
    "#5CwOlG@(b;qZ6b5Ur)?%}x!;-ax~wb+8X;vkR}uBU)9y*GSw3T4eL#(15>n%XX3O5;TT_iQ`WlWoAikG@9;gltJ25"
    "SKif6gh($~rL!edr{td<d>64q7F8>q7JFuT;`SKGYH8GRuUi`ziv8yZL?w;IeLp#RkKHXKeFu`{g^XaJcc6chHD{w0"
    "Hnuo(pnVd_l6UYXyvK;k{JbqA=|^PWiGFA)rsBBv!o~WdhW=vh9|w3KB#^_!+@J2P4t6oLb1{Zt=i|>dU`$g20cD7s"
    "II^gmr!X1!YSufvR;PJce<wga3dGPZTa<kvUzfnZbaUglJOrCT$9E?ZShAi#TCs`q@p8O2@0`7bBTs)VuWJhY2X*xD"
    ")zLx5`BMMGxWFKo7IHn`;*ggYR&<sylg<U!i4Je_pj@s{JQ+MMrR@U*F8N2t`!+9x4RQD&V}b8KYNuL5!~cRK+b4e^"
    "a-(P#)rR<+SeOcMLyyfE2xF}QX3yA=+@NYTQLSaiM*hV~3j>Xf#~`FZIL*~*rit1U&vaUZX~|u&rvx}HomfG&gny39"
    "=r=U16>W5BH9drEQ=@6mhvGb67*?M{L>2YTZG0iy+ONE4QJ%Hx-|)~Ga2i!a)TkEv%TJ4mg>^2qv}^eH5_yatwvV*%"
    "fe}3Fh^ikRWV!#nGM1f_zesfU)zw^~x^9gU{F?k(vl%y|QJrxTRBw`;Y~s3KeIpm9#|#K%kWtkOE9g~+K(UpUJm^lR"
    "ulB=cmBfg6M#II(qK|b*IEVsION1Z86E&J+tfvIzq^Ig)Q4k%NjlZdA{SO?B&YsIfymc1$O@~miNqML)ySZ+edZw3q"
    "Jt?CHOSRLA5Jabv;n$P+&E^spe5vg3*snLu^4TB`;S}_mM)tQ12N(S`har%4!D~pLx0{*%cX_$VNBK{kj;CYuY@WS&"
    ";Wjq+acYgUVKdm3m7#<;acVW(<LF)GaWGDI9kqK19LLb8_PW(Rj8{?ldmG{kAal;`?ksUX;pk={iGH#kg?qqR#6}tG"
    "vi4i@_<BFKSpx&_EwE_aBP}X7qHXJ?Vy?4}&#hI$fr%Y`GVx<r4Yb@WQ~FpT({9}bfW~&Bp;h{B>h%p0xt3|?u?Pz!"
    "lt(1GNNiM%Oj4RjCDk4YH})J*$-(NVv91`yY2uwp&=RW?dlF`?hiOLzDaOR298VFOD(d)$2RRVog<u7=SqzGBQQ^7}"
    "HK{JMS&x1pKrkMd$JLBy*_qh?;iMiL1l8M~*+|XTtODo4r@3BzM)NYOp+`mVcTbNtk6IzG=*iFtxB6*W#jvx;Preo+"
    "?78*wV)Kwn2BRC>H}Pk?#`<<Oin5-2^#We1j=11M<@j_o(`AbMU<29rs#X<M2c{$lu8!nYguD61F`HEl`-aT(F|9Qa"
    "0?%Tesj6&>t?vpFyH-X8_grBJwS;ptPZynhNXAT?$%h9|2$NwLm(~?XEAx)U$h&^TjN@^&O48XNCmZ~Z*-SQSF^*$j"
    "=GqcLqj?%}J2(PDK35F`nI&|tj4_1w?976#c-S~fNOrU9I4eo{q{Owki$vB^JQ$c|%b^%LrFlT;WNHVKwAINu1U5Qp"
    "8(fM{|NNBU?z9U3YING^P*;)Y%8UB{qO?((&1seMs^HZ4yFp^brM9W1Ce;V!<HFeWjqzSdFg(Zco7Hn0(<S9t>(p@5"
    ")7Pf<*Pl5t!BPWaHU7s`r+*`WCm#vwJK(Nh3qE=_<viDMLcyM_LlddzGeE;wDgsp=ht?l$*tViUsoV`rxJE6^J{p~1"
    "6r`>=Zqj)B4aoU!mN>?9Ft?s`){lk8_l&Gyhd?r`OahiKPlZjx8J@$<=Du8#KT7ayy&~w@lNfm^AYoJzB4^ldG-;YQ"
    "w5D?VCc_|+#4Kb28bXF@CHZ~&7VlzX<G;7|69pn|oQ=E*ioTZ{k^hb2cj}a=<YCjkZ$MrXGFmZ*s4Ip(9*<;`(J;*W"
    "<^9?lsuL?Yo|&+R7+V1f`ASrRWj4)fHYiRLa!$fwi{3krZI%ekI+7w+C_*AtJ-=tn|5y3)-YFo>5Iy5bVOY-u8QRz*"
    "h|57uYX&s=kwb+oAta}S8CN^|PzYp}1m@1aAwS;UCH-?Y>iP6P^eg3HX))XSte8n+vyd8Zm)3^*jGiJ&*x_)h5Q`}}"
    "3CHo)$rI3S3V>LO)vvm-JBv0S?OwsurFCcEc}xSw?2t}vNzLl{9sXk68zQ|>N%`cB`vEj=9bI9SBr7M<clBoV=LTz<"
    "2J)Ci=#YyI4j7tVjeFw$Z2*NE;Y$X9=Aqp=b<a@=s9X31zi5R9?yS0sP^N=dob0eMo8yirSDhS{Y^xnnQgLCiO7JhS"
    "-%OL*|L80WY;gb=q0&@qjW!c0Z6XK+OqF*S{}n^Tmk0RPM9r6=1<7+GO3GgPl~k~yuyQgzYkw8f{<mp<2pDFv_*cH9"
    ")Kx^u@7UIG<xCNmFv6&5-mi@nun4nsjscSvc8B3)r?-7G?khrOvFM*Zfz~4F+dcF8A3r8RWDQid+D8$I8)DtiblRyU"
    "%TP>!`oNJ-+5V?_A}ljbf@Z<ut6`X6qC!sqDH*()kaJ|JCYq`{atkfuVX)s7b*N!v1DY+$I4u|hBbZ1(m=^vnA`qS3"
    "l<^f3WbnIv@n`J|B2F^01@E-1S9M0qSa233MR*rc`0$w@<IXdGPcUA_N%k+z4hionR-Q^mvTHBs)LvSj_faZ|0*Dd*"
    "4yF2rL+be>ph79f?m!Wd|NotQf*2!34Vc_Vxs`kTBeFyqHL&CDV5Hh8S6y3H|Iz=a?zb`-Ytzudnpv;-XhBvRC&O1`"
    "jU*Nf6M?V+9$DUx*LJ8V48)Yp#tgn<QN{SMl0>R*{W*6eziGi;U5Ad5$?R_s&+w1vACG|w<wtSAHpQur(;P6Q!<zBg"
    "a+MkX&)Vpcl_wJ5f*h{d&-cW9qP*L>^?CIbQvFzZ1)(@X=g3+2oTvt{eXO~OE53~8`Hd!~NL-E9%2b&}c`6Q#MaqWl"
    "^nBjJEwcyZFb9Zb3V5ZU9+SULoEydQgBb^I7KZ;BZM+Ge+C~VEU}h%|?ykL?oRu}hGSG;AqC=3;y@nRl6WeQ8Ha&1J"
    "%pKzF0IkDQs~*Yl)~UwtBaB8OJR_;JjHbOC&i@(o+L$U-*_k6#{HgV3#(f>g>wMSy@;mF~9SLv930!w3JD54|)RthA"
    "K0R1@{o(%y+G3lV%t&y{IIXzS-V9pS*n4)SV2O@(>>O0R=sv~-Hv>NDP}}sbnxJ2?09N^B@Rth|g59D6DagKoz0Eza"
    "X0;6{92^dFxgP=DkF4rgM)zK%i@ia-j+{cv!uibW`)6(h4zctXcI=0}>@0BU8+O@2nvFBLtaS{@y?4GHoKg23I(JJD"
    "6eojl0)qIQ><1O+UHtUDVa2Rj!aqD?sIB)V7tP)+)vv#1<;XqIDw(sG216)<6L9G~*gK)fukQx#h`soTkt`}IrVz7v"
    "HxP|^3|x^4i&Q?8-Z#OipBL}&C=^s&qS4vFgyI|^WF_K9wbjh%H`^f%t%Bp@{@P_;rYBW+-+E2O7c=Q$OvcvsV^4_{"
    "+O%Y6*xJb^yF9xVyfuyq?!@yRk3bpN;3lJsv8#wW#poG5PG5Z9`q13$Y{gN&6A3vqG2HLP1=|>gq9Hl#n(k;5loYDz"
    "h{q}}%Skkb_*hWduXU92EI)156G98sv_GaBFzd#Hw%~+}<Hy;QXh}G%P(qSniIyuis-jcv5y%?-%P;8%<23!S?uH`r"
    "FxI>p9Q1eNatjhl?Zd!ZP|uNxnNb8^M^JQPRLVT6Xi|x*a{YZ?`i%NVv+m!m#<uG4y!2@e-I8#)^r0=&J+j_mlyMpy"
    "rux`WM>}3IR%7v3;?lns)3X}Lvl)H)eLS+<HyYY}7VR{&fs;ZEPK3~QG(|O_Kg(3+#37Q8QOK>D+;(?uL3eYPI!^iB"
    "a#0xF7Dhyh`}y0a4~vj+I;s(V+KaEr2f5h;J^#lWn7vVD^~sH%W8p-}ry{VgoVb4*{4-3e`Oq<>jZ-<H2A;6;TL%h("
    "--C%PZCCl*NZL9yCo<(fn)dxJE=Y-`wKtNE-0G}_&p-UYBN_mBpq`#|`jEF**fqD$6h6=X6w_C0EZ?)FO)WA66)yUq"
    "|MZkqs&=h|WolyYR^Ffo(fdVxQT8jbDOl}#Ug>^DEgK6AKdex1ajx!W{`OhkqRKrePNOt4TP;ZH^>j%QO&fE3cX)FI"
    "(O<*G72|qr7&ClhV6g17?~6S-W?^augAcn{+<2%|r?se)s?;b!r>f|0$mROBb7fy<s)i4-oUd%(U=YS;QIjK=@NwM{"
    "<L%Y;y<{mg3-K9s&F`MHoc#C%(?Q}KZO!9k)uOj%Nu4%TH*qSh`83gUc}zCOiElo6EJGS=tJ>j6Kz#uHtu}H+>8Uw0"
    "G3e-%5A15-HvQ_Rj28QbE$rzd{8dOw`h=CSaky$I(nSjomWNoa+6N#<&CjyFl-44L$A<VDdDi1R+~F^|1W}^Fn6xbX"
    "c&{%QB+i4CVvfVT8WQz_Huaf#+g$VzhSsgFnf}iP1}``jQ6z;XBOp;5XLieWc%6f9ADe}TnaXuzV>K|@Or2J?2{+n2"
    ")N>g1z(mrrNO>0wd9krc3OJk}w%@r}b9%fv_iXo@mYpn`qiJPZ76{6R(0d9^wb|E`!)=_Cc%`gSYMq1fb79Ma2#C$$"
    "4CIrTkJY*{Wu?@HZx{~7_GB7FxM5?A_woGIvklOMIVxWLtX%I6a!`)7nId#QPg+4|@D^`|co<gtklG(3Llk>c?Ri5Z"
    "!pgf=sQAx96ZU9v@FOzZiy95n@Lcsc8C$!XUs>=1UH=__c?>ODoM9)vgFl0{8?8BLSW8xMWO}8+qziZ$K5-Dt60O7U"
    "@1DQZ4n;3iT#SZ?-kn+f34na4m3+w%uu*TSb|mT-Ny6bT@zE`3P-vmXziWslr)aPDwtAY8Y<;+ETl-ba-465`$`*US"
    "QtAr$;=sXq`BVDz;n^2&xzD-twqT4j)>CWJ?vK96+~xl6T#z20ISg8zu0MT}Knw#Bi=#hOzt%RQh?z^{Y>};q0W`nX"
    "C8y{paE~~IWTTub1yl!p^YXo<Q)x%H1z!C9Q>^wL<K?w!Ko$qMho^__UE8JX=hH(@h`1|SS77AWMW$z`aB7PYn`qnh"
    "yYCzubCdSmBX<aNa(BHrC96tB*-ZgZo4KDHhT%0Ly?FUtx$LOS_bih5Qrn#JJNsTPm9glj1Z`v5(3?{3&#`r(dc>KS"
    "*Sa?Yc8x<0G}mKk&JWB`HEUPfObdO+h8AqY8uo;kLkrERx~Aqw566{ZU*ha2<97DfbGFg@QsV4c27~iI<lEL{JZnbH"
    "(me1QpNb<x*8y41!MH_tH|d>gCTAEKmjcteZ7#KYF1JYJTGx<|?2NgO9A0>!np)8wH=2pG)~VSB3Oyz^#;Bi+7w5x+"
    "4RDWnpvtEYfotab1jIxuCgyx<4GqMh3P1By$47ZYy2gkGhCPuc;wr60C7Ub(tEm}ONfkSrRqf9D!XuMHX;Wq=vH(7g"
    "nn=g6LoEpgGFx^CnX=H`E;M~W5N292{D-YG<Ce}cTaI2{Aqdi^`mH(xGH=IO7GL|k$=%)T+i7V+v3Z6A@r4#q`JAGc"
    "p|yEr7*6`L&rO_InqitY9WX;w%M<+3B|m5xrR#uUvTDi@$4ZdIpDDSWv+PtvkSk>h+d@H*Y-O&<w!|qaO8huAae77`"
    "o(%^-fEy`ax<&pb&6%(1TGg`V<~s*NK3+q=w=&()`b}G#_G&}qYNN=>dm?B!OjM_+C4UP6)S79{K|S${HH|^SM9%ZG"
    "`E7X}b{w>EZj50_(?XSjeEw_BesOg$oCL@9DFC>U53vhK%x}!mmbmY{;!AkQjS5pQ@%5l)Cu+Xh;)+i))HawyVG`w9"
    "aJ-YtxCq`tJUL;odE(TtkJbYLCeo2Tz?n@_DKz(cum3*i8)LqK!usS69kvDh8PuF%m7p!|5|x{0qX@oFab8#7q&?(="
    "q3Z!|0WBvxIosO%YedTV&tF*{PpjbA`0rQ(8c{dhI4Hm08^2VzEG;)45oFH|2!L+;iZGb`deX`P%XKGjnEejnda8`z"
    "Sse!PzLycFaKy?A)#=10dPgddOGCV3oWQsWVOQW4H^xhaxv%Dl$i=QD$oxZNHQR^m+MzdX<D`)z01mQzWHzwnqxKCx"
    "^E<+f7n*uD4$YUffuk4cqXVako`q&4d&6OzhH%*hV6LpW1yeUaX|E@}U?QA!Mkm2`7*nWCLfY!W89AFFqSt*|jx%6>"
    "R!H=W>P_k6N1VxmLj`Qyi?;cpq;}$XkjZA#+L%K7Lw2c*8^_tYdc{=!m~J}yjPFmKB0t5X+Fyh5mi-Ck%YPOx?9S^M"
    "j<e@ScNOQ4i+fOaReRAt&%<DUZC<O(6=1y0p)pmxX@{XTXtv)*I2@p=HVYA10KWtfl+U4a?9gVs-rx>ac)IP}njhb@"
    "s5cD3W+TQ&D{UYi^8!o7>XwwTE73+@#?NTZKW7HAv(y5x=NQjWX=Un@&b=@I!?Brs(!CMYIg{nTd@3<`&@t{h8l)Nd"
    "ouIB;+8&H6#m9JDB5$mA#MOb7A|k61Z)#$lRl{f1Vxak%7~ZGP6x-h^7}WVNIisamqPWb><4f}QA2YDxic8FD1Bfs("
    "c|eZQwGmy`+Dl40aEWoADGU4#tal!rQ$-HiX3&<ya?hR(r1;nKZzH=LFy?tni+MKIJ|7G+kVb@aVo1se;>WWClG!U8"
    "UevcuUz0!R<lGDTBzz)8dZVM2#d2Y1tnuG}%&s#UMA?+VKKjh-)CnrWX{+NJ08ubv?d1PX^6Gl+?p=TjxjPjz@h`a{"
    "j=XNV@pcbuNF<dQyKx`Mx)dhk0=@(LptSt^2gMPshIBXz$=)2#&hoM2SC}tYb`m(LFPCvrPqE_&EKfRS{W8OsJ@(1p"
    "iBSXhF5H}{d6$|zCx2LON!fyPZHiL5<(b@oNH6o?T-(NYf*<4n0CU2=5#w*QimUIFb=z==kkJm1{(diR%MaVl{zixa"
    "nzkcPZ#;HluQ@?1yE(-vF=B5<HDEV=ThW%LoRVlPx$||TTZgJ<TzGws&s!rQKXI6?CDS7PT8YZ~Qlu`JvCxD1y*iXQ"
    "2kP*Cd9q>YS`9v}#)e^W(Vg&L&{6dl3-V{f!H?Cn3i9MC%w%i<+}2v??;q9?gfdF3;(sJuw3QlJj-s{NWJKG4R=ONO"
    "BfWf&tZiU16CLhO)};dg^K5cf2?OPh4Y`Wsha%B_`3gjnwmU_2@9fysKKJUsecU+tAL&mC9`UMf?6+NNx7LojNaa;&"
    "x=oyrP|lc6$!*df$^156a_2NES&A-bD2KBxVbgd;TV}uRg^HBz;#>#ha&ry_EW}S*0v=RGJz)pH-Wpp|u=^-CcB|Kx"
    "fr3NZnt@G4sAc!o^EE9abJ2>aOlUw*ZCm4EvauA1Q<@RQWdIO!pFlK@w7%J;(+Q)H5(moh6xh6p06d{P{mW!742S^R"
    ")jKW)#pi!=Bq>6&FTY{UIU8FGMic<JYh1IJKF^6n@p9Hwh~zYJLLd>BN=v8x;zw&z2E~n>KfDRhKX9d&%4z>Qk{BqU"
    "s)|&9^0xe;Y}|?~l!a5dXQ0wlBN@duM=d1(JrQ{Xg=*o7kn_cqvemST1Ua=CcB{WfPCT6~ylWV-84J9q8?Hclr5D#S"
    "ja;^`nsr_`K<|@Z<+;%!8QuTXa63EpEw<=&EQgoI*;r6f(=FYp$Q!qq9i%Ps`VWpS9o1nl(i-s=|GZuN6IuG$FRhC!"
    "CeMgQcd+_agwI{VC6X!2qUt%R5(DQXBw%LY2zrvuGV?T^%knyeda4NftG;5H+H~JK-CO(a5AlKtaG)T_Y&Bj>r{w7&"
    "0iPxK9K<Q~zM^C%BkA8K8Bfv<xLxqDmO0reci@ewN#;cTfl<x%S-tq5l~?%hlT{1j)d)OhU?Me%vcs%})J6udg>vu1"
    "t}ueCTg^XCK`{Z5O<Q#z%%4+Kr9J~7Rw<{LUo6c-K@mlI6(5?39?&sdn3>Z7+xXhe*QAuB5_?F2neo&`W?<Qa!z3X8"
    "zn$sBjN0IVxi&FjllHQ42B++)wm?xMDpC=N{^S<dnEz^Uu`I4#rVL{Wn=}HR<?Nt4zh5U$dI^7!i4f;YOlC#O)*@6)"
    "<mqwK8XRH<qdHZ4G|GLG>_D{>JI{FA7)0icj6h_Gjq~x%Mko{~$7YwAL+Oyt`iYFsMQ^Dh!18jNjAc3m%!Y72(NL#f"
    "HgOuIXSPcedRp*GqHkH#k;qA^ck@MiD!+V6$C}KzC(@Xc<cN;TSuulG)p4WRr^!-7&WQ<Lmg2G`Pd&=GGd>D4=F4(!"
    "{=9GrGuIM9bvO|D1KCyS9b^&(k4}0`nZ3>f*|Tj{0SDqOVK;ee+`BaX+vFySgCOhenhef1zE(@>5Lcf4Lh0d*eoN8V"
    "q;U`#t}D>sI)G+lc?4~tRHv@OK*KN`IaC=3w2M@9RB7n^y308R#c5I&wMVeJ`n2+s#I*#fE1}+j$l2GM+@nMBhHxb_"
    "emN@4XmkqTa#Co&1oJn@UTW=Q#~wo`(vI`N(x>#Y^UQhPlEZ`o%KITAR5MtZRSkNkdCBw;?c{a8k4wK#W2EZv;Sm`0"
    "Z29uH7QwRg7__#h^$e%xI#u4Yq(N_FsBG0*AS0z|-E^Fqc0I~Hjjc{f#XJ}RimX#J#d*YMgQi&|#}+rAHf_^0H1DDh"
    "wk0yMU6F<7K8PxLs~m%d6y+PDwuT-;7`yO{iN3$G=Aaj_>#7^`pzE7d#8t}~+_jOm3uxZ&697BU7&^$-Wl&g;CmX|w"
    "*feu?Ip}4KiAgb-35{HPT2Cr`_1M@$#x{>5yB~md?IICb+Mel+^wW(>xdk6t=23{@-${6IALWfmY1<r?^!)C=a!@~~"
    "U1QN<=6p?KjACyVnH%X|rG<*jdfEO{ifn;GMVM7=&<VjDRNDvZZq>2MxP1~mS++B@m_g?$CzvJkSl`GLji|9%A+n1>"
    "cf<7&Kjo@q!!e^+C^-i7-)qCcM)d=_+OQ%Dv;iD9qCyahFyF7q!oOPAy5F(dMle0^9R${ymEB8dKsjtZS}};Xzmku9"
    "v__<Xz|qo4i`DtuH_tdya%ydg8NTADrtwp*lX&iz<Yu$BJ?ol3MfS)WcNDZH*+nb*lj#oP3*NEyeNrQgAyr=<tYU<L"
    "WzXgcJ8xi0V}y4#=qem3_Y>P}vfB(#t7NOBZ0Y~=l%uyn!)VUX%A$?;u9MH(J5GblCvjvwDf>=L-8}oKne+vt?oQa$"
    "1#Z9e6DtRpc!54Rp{|fB%l4Rn8wblqM}(7yJ!RFk9KCyG+a`_O8+I_!Bvw+_S9qIxPw1OY_FxNYIR{+X!?2j7`6!7y"
    "%BS}EuHc^SF)&ASV|RPnkf(w3D!cYDVHSy}R6HSISc{CL2>p6=Xs6K^vO1;J@s`;XhL40xbLUKI;hIlsIrAHc`StUd"
    "bfK>~{A^vw#QIJeA{3a{sBLgQUjT`>iuA<f7hn^Xc}iomhNUv{YBU2vKNT_As?x8y_UUc~Etko0>J+h=>7hZCj{^vr"
    "!y0SG1R;rZ(I&~Bx4b{Enm>?VtE}~)*1Sk%1-OFE#Q7mwshYY3Jx4T@=xxtAKlb|WmWx1M#9es3b#xQHbHLPe>K0sk"
    "){uN|vnO?t^^fS3`Eo_L@*L|IqN48cH{d(RqshjsVyOkvpF7SWA0|FUX59{Clx|6oCg=8!a`LY9mR~s@+o;gv-nQ>D"
    "Udm1Xkb5>5uz?Jf0yYNx>(D4gN3I%TfQ7|e6_NS~7&OdH&d=q+*@E+#34|<EvFj@*4%a@qf3H3AGgrXpZD>9A-zJ2^"
    "VyxGPxRT42lm**1LW3Hlh(4?_(xT>@(dr=La1Qed`+8}Y(F4l30I&)d-(tC|Td<$CWw&DMN3%X;8b|#rVDlSctg9mA"
    ">~*oxpwQ{w@y78jY!yOhki@S_^9E(YmcKhaG#KL-FByRiHu^w^&YmMlV!hS{dFRa_!A8PH@Lrq>h92jf=#~zUPs<Wk"
    "M(9k!lDnICXysj+6knhOO?Uj(nApB25M_$BO(nZpYP_RD`PbbK!)oD+0W*f=fD&G##rhf@MLSU4`X<yZpV+!gnn>Bc"
    "u#h1EHZ||?QDGR_7j!h4DAxJk`#N^Ms!YEy)CVzauKnuMw-N=QBO31joyCR4-qs6X^Mc_r%ns%nvg3(pyliq|nD2&k"
    "g7M{8jRYrQnuI)`k>a|2>?#_hq1t~-EwGbmG!zv2@F10^)>d3u+d(8){r?={Lc$ZOKcgLAY+@Lc>IET2+7emBKIAOw"
    "q{I|9is4zWqY~R;Cdb*WCfZ$R=kQ^!eHgW9&n_Dh`~K7{Drx(qJr(RPI|qzItDf7z;wQxo!62?ls+IfMCxte3M1AH*"
    "MI`_DP#V*4L_}jwOziiQ*j``Ry|*5<ei}H7QTtgxDAyjc$&Zm_oah_n{=*rv{=9e*r6OtWArHTu&5+4Ith<(|P4@6_"
    "oCiQ|^gRGK)S|`=cuocubqmd>B{kCMWT`greQ6Msr-Y?UFV!&|jSShoDeo2VZU=lKz9Jvi?Pz&kp5Q-fN>oiftm05{"
    "j!MhP+pK@|sG_vTj??GV-0Rwee(!8@D(2ma8hDKQR01;2M@EF0@32MPzb(4Cf^Pq{N=Uw+yZcRDU>A>Mf-;wm(b)Iu"
    "Z-U^=nQHt(y^@_N^TWS=j4;3VJ^96bQ(dvrpzIIIhsC|Pe>R7t;~=6nb?$0w4Hzwi8^D5Z9PG&N+|Z}BFh%f<X|EYx"
    "<+C@9hi`aWyA~U!-5s?Rb|ze{&1=<aLw<ZWsb?DQnM6W#tF5l~NNJhwY*;==_w>GjEW2}dI1!{hU?zpnK4A6+&S-?%"
    "8`?o6-=~DpjJ5GfSc5=9zdYPA+!V9@nkj$Q>JRx%-QHk{mdBehO%?SmCUic;7aI|*y{E>GbM=kS^|QnRVY2+*(Cz~B"
    "WYg((iDWp}3Q%2kJQ`3LEnGU^?am@AtUPB+S*|tj^|8v@J1?(`ZqtoPzux9Qu1#hjz3^@AiOiQcltV3wB?5H_;kQM$"
    "C+#oGj_*$&A8fH@O?<c*4bc&ul0QG)`7B}spYLp-*!OqA+qYVQ7Q{RIOic9G%~pAPe_@H`FlA_-9F<%&@8<_0@1S@}"
    "7xf&8?f59Hu6mw3xAD!#WjVa(0$Zay75S=_*@au@p@`}4{Mj+fTXI~GhoaIX*lwsscbeCIQh1PXymw%)1d@Qkn&IFx"
    "IrdLXZ)jPhYu^#aeRH#+w3XVPSOlC^ifC*lC2HMJ?#jy6Vup0Y+Hav83I=@jJJoU=n#hloORO`ktj3^4ItN9sb=bNW"
    "<Q2<U*Wd8*a-CoGseIRbx$a@SE<7j0VyLsTQ)>jRJS-F#;U3DHgN-vb$z@lCH|mnr%pDCn!G(n7%icQ)00`^?izRW6"
    "HP##T<m%!O1Z%jTs$KidVj-IqmhdpQ32t*-Mn+^sh?qjrh7i96X6+vAZD9Rr;v8xltfWKOm0i<kfW?L{KMk2Xch+d*"
    "fKYV>CIYzZUYLyl@7+Xh<Hc*YK8yV6aozg$sM52IT)C!5?zBvHst_y>Opru7(~`|4^!MAw(DhYuxgPnIUzy0^z8^PO"
    "^o*r;v&Pwn;*;ywq@aL*zz6|?P~Vuxd#<|qeFHE=?VjJF;l;afU7SRGQT`O;D%L&W>)ML?&>Dta9cQ&0Ion#B0W4lj"
    "{1NAqExBJ#cqz;bfE{^Zo(az7u?`>$a|*J+m_c*bpYjM_wBy-ZWzsHd?l`xAXEA;8@Hu_0F3ohR+{KNiHnSI|!3h11"
    "-CWbIau!H(WQvl=qztuLPGEV#7Bt5elcdvt>YNed?V5>|othlxguCW(_Q*1VBdeR~)?LDIJ-NDQEkru@VO;ftY$6mm"
    "zc<!40(*1u;hok2hpRk#kYhb8ATxe5?SJGv(A=o}onJ+P*}r<&*jzKsOBf50_`c!N*bpoY?P^w%z;uXA{SYIwhQ=iz"
    "7nV(gP+O4#dR*@Gt+{ggiYyR!{?)6IoO-M{Q6xjRhL+1_A9|bC)#d6`@ZU`=T99j}3j;5+3E1`cRBWYCzEEolMOlDA"
    "VztXYcg54k{z67_zs^R6vB%-oDG@wj&=nayGakIB`}D{vJH&V0`dC!lFOFWuK0U9ehu51pivCBD0sm*}gezz)%Z#8)"
    "$wk%nvu1RTAc(W`&;EIvTXxEd%OZ7E7y4T_4}h9)#Mke3nxZl8(b}t<BtftW#(^aBr8YLk1|^R~*1G>)+f+Ae8i6Id"
    "<e&14>5*~`@z3s1=1MWAd^ec1#g#`x<Kw>_L><wO050Z#D~_^yXV%-$tBLJ(nZItPE%q14y`*QGu=LjnXeq6#+V0<F"
    ")$c+TV+B%0x0SeM-?C|Cnk+w_arU?6zO|X4Td@{olXCPTjG7s_<(}+}7yq@E6OjR8UEiXGk<H&MFHTlRzg}7Y?~dKg"
    "C!!RC9imLrcqbA%*<-u$)<o%Ntz%6j3i$Gnfxt4eX+T+$8;1T!8bMf&ePEiANoCCaRlb4V&?~i)+UnUR#ga8lWPl#Y"
    "A4eaWAYLerO@C80q=-7sAEeUC2A^#~4oIgn?m2Yve;0kgm5Gy%Zk_xps~EV`ojg8KA_eurwpkc&(4O`20aJ^zkwuEy"
    "AR2_xDbewj6ty};aFvV7^GCy@$2o||J#nEX<uqTxW@C0Q9joL+no|MBK29E{yjDU!kvNt<h>a!lq@2rj<Ey&AYmX&2"
    "43ZN3NO&1b7*|DD#h{`Df${GiKExbq*hT0V&F;WFroUnB^cLg+#c)ed^MoaWF2GDDaR`x6+An(7cE1jQ8aV>Sj{?Va"
    ";MDtaj4hj5lGL;lyW&Not-ESV6p&<{jzFZfSGFFvamo#2O)H;lImIT}z#IiucHypJdIOi@ad9ROEvZNXs~=XV&{PCN"
    ")V^6adXy76Mtn`>M&_krgQu8Ije=NpFlVpH_$^uj%7HU;;|KXQ&#Quwc;M*sdn%*LzN&hBXJw8hdQFl@F@bJrIlz}4"
    "%gXWjN}V^4(YoEeBp{;5`-+lT)TioBR*D0RwRkxG!jbp?7@b-X592HuwIf`#O%$UBI_ywAgN~I;o{OXo>nmuEfeFud"
    "U!_eBuCtDTZM0GH2bM>4ZM*e)=5x!64@0w4^3OWPVz5yc&um%@{rZM<CSOAu70d8Zmx*gIJF!a)<Lgx-jmF83sP%k%"
    "H_mi7BUldfQn5KU{k-A~IB8QPgS>@%Vl(i5aUEZ(GITgX*-s=?*s#{KEEC5{wk+3uMIUxF57Cy)uey!M2|aZe;vVDf"
    "w1jX63UL;8&5d*Xm`Wbt;HX&i-;OrPRU8E|e_0jwB?KPs#p%(@o2Fk78r!jGoRMf)Qzt}PGEph(uI0Sts^(pFPe;Yd"
    "0E;9Ao87DxzCcv-P_9Uhv}e~VlpY?V-L}x#3!hX^3|}{&=kw&l$5tFp8m4z&*KOMdXMJpA6{$Irc(@p^l&w7Ms5$T3"
    "BMm+@DjVVIitqZ>FFe|ht2WbekzwP@^RjUXT)H)`-<RpjXEr~Xu2M)M%m0^!NyM&py-(Ui`Ux-i$EeTN3?~N#D~BoO"
    "GaFE~XQI{y9}!Ho+Ml18_bB82`fhV3x0hS&Aa0*F?sq8!vYy^&Fr3Thn`8*@eBZJqs$Yl2E<^+$SUHF(#w;mopv75w"
    ")2TQyK+opx&<>1_ddElr6Tr$cvJjjqh6??OG|#dI9R7r~K@8Cd72^C*OX%fFFej0ix3lVa%^VFsM{B-aGfcxGtkVK4"
    "xr{N@_<K#hW*BK3z2BcL)<>I`PS4v~KJv%3K;|wBO6aD=XFf5$Ien=#Z<@ZgNa+ES&YrUD?ap6Hev)s{d499SCJAEA"
    "<nku2SHd}jSclz?^Q@b}1{#i>F2c!OX`N)L^EjWC!dLaokH%S9ATQ~_3m+H4PDjvD8eW+!`@qKhiChE9;BL4f^~%Xj"
    "mCeRD7QGAd;qSp`UPjv4Pru2Uy3&$>88t)WJw}jMkgbwX@ZY5<KxT~hhz&3}{4x25kLqYK<3XlWEjqfEEUeWqwxr~%"
    "{y>K{XT+y<%~2l@l-ut!7~?JgnVFxg7>_0tS&A^77;l5<!29O0=D24aZ6f~ePtHA`cKE{jB;LPH^keoUbTh`(b~^qA"
    "QAb?Yc$1gPh`{w1pA&iUYy%>g|BtbE>5&}E(!`8UGmp$^ML@!!8rpcK3Q)~Lz~~?NVtz=_NScvhG}4j}cQ;>E<Wv_T"
    "TO**dB|ufX$eik)9039fT1o#-_k7<um!x@AwKf@%9`0^@+<WeMd=I#OzulTxEDD*kBth{*<PIt=?Lt}8G#g#aLWCRi"
    "`*>ShPd`@an-!F2+t<%DfL5zFp39=`C;tPBc>J6D?les4qM39h%>|(_Hn6%9k%`5Kc|+^Ls3bp`hdS=`<PO-kA_a@e"
    "m0<(q32|rMMT$ID@TG8dT!uv|)0r}??pE@QQXDROJL4~>vb?BmGb^xh$uqN+9+GunJ#J|^@(KR13;TUpjufQU?i1CY"
    "Xa;_=jRXp%`@oFy?J+&A>p2aAW;<Rngs=}y`8>;vY(n%0NVz5bV3?I=7YZYw3yp4HN7^Z2V+oSVQpQnR+1xqYpFh2a"
    "8V9ZH@M4zSUq)x)9J(U-2;V+|N#41GQJ(#Vep^)SNGkS1^KNP&IWd&8CWkm5{QcYb#7(E{1{eHP#<;kWt7HO#6#oU`"
    "3z8GR>|y{QA2v$;II0js+;kbe2*~w!(duQX7bliU(y5*8X;0|Hg7uqBJ><Rz?Yp}5_?*3{>qk_o-I9f%e%jYWibb?W"
    "^>#brAxld(`4zNokkL`l)6Loya3#H+y4H}jhXd)4zqp6|s!{y6__>7B5)`lYw&vtSG0u0Ot@(&gu@#zyeH65{OJtO<"
    "oLrje$gM?-0nekEQ`X%g0It3k?<ZBA@lP+BB;x);6Tw%YjK^BZCef1=AEG-8iG#RQVZg{62+iib(X~?d@sRl?%>uO^"
    "^qf~s;o%+?k@jn;G>0~N!<^bs8rKW_Yo6~8SJ@E1JS^oo>D?k^NY7jJa{<09i}Xzs{AG42I?0R8C^Ea`I|{}5d-@a%"
    "v){xU7+rn7PZ}}3ZOU2nL4V&fv`O5jybxO)o{=d)6;r~A_?DRnM_d-_H}0xe#UsU~F!nq7^@%x`2`VP|^CmuM3F$Vc"
    "xICy^x{DDkLMP6r{ROMJD1b@yz~Nw&uM1U7Z1^p;cb@iGFZuxFU774oBqk8?v0ixJ$|LD{7#9rQf7o#I-&?^0WhME3"
    "oQvlbos{$)2ERmvfQ<tHp<--MARr5Yo{4_9QTs3TSd}@g$)gKIPJ$tL6NY)g>}rHHg@U*z<JyEEZSA$YR=0{pH=*g4"
    "LkD4jNc&ph-B-%(h))a2te*5FfBs7PtSwv*%q0Xv^uo9Y5$I*^!NPRZ;P7g0r%!{YXv@=b48Fx^-CaK8j!La78*LIw"
    "U`PQ4k$;IdVWUuG7t@eOcZMOSSQTwD?ERki8ShIJk|c3CbgK90^<D7HFH)~8?^K)IG3;8!**W+FxEOLGl)VlnxJF7%"
    "0_2AE<4tlH-b^i3>dCq3<gh%`xCpvVTx{-0g_(v8D^aOsV3me0RCkRMiY7A1Vs#Zp)O&!q1+*)8OI3EZGvBO#Br`Lw"
    "1h72i&10w;jmlfNe=sgP90z7byF2V|g%{+SgQu)NNakObdy;n71Ztrcw4^nJ-3O&71y@c^KKa9o3G+DN?ML1Wi1IKe"
    "H2H;Bm$R-{-1es(6%&<#OPJ3^otClohr^=B(r^kV^3WucT|^rXS#9smR6LE~r9PU=;|3GQjF|ew6B0_d1`>>m`oq+4"
    "#OK##WVDdhXFtg>&W(FH&LrKDvAb{`t8PT0QU(7hUKscs>2Svb6N!v}>RVx6hdaF6r|cQ^B%Bn`J&RG$2o4gTdH;~m"
    "ZU$@{q)-e1AxcG!|M8JU39L21>K!P#0$U+h^hhkeV;UOl_aOJuUm9E2ZLqGL;SORftw8SGCO}A%HXbO<?&5kr`=%V~"
    "Oq2WQ3})FCU*X_erJ+Ju4q;U`(1>&a7ougc+eWUy$54LT<s28JZbRasbn+OQ&R5G}BXAA5KYjf+OsFsB(~!&F#zoAC"
    "8@E@_rCcp@0)h*bZOWF+Ty)|8K~Z(b4(_-wA4R*=h04$+<HB8&CV^yW7%t<)QUYKi#Bn5@74IONM6q-UiVX_19$eXk"
    "Gn67$g^0@#3RkLGW7IsA^}rlMD&mo2+VChy?3lb0YhFqP8O|#6`2siv#+4~gc{~|8UUsUSU8V?=BUi=E*95|!E0VD;"
    "Lv!{(Lm^cJp%-)1UCXXGLwD|@xQHQX-!BvwJ$(+P7N)LbbXVTCq&g|XFS<xBFmrK3pMC`>!J{=W->@t?Gno~@p|G4P"
    "l;bs=zNqPEW?1+}+TghYAvq0vw9~Z*-)Z6f>Y?L+M}%^@!BNCDY#I`>aU32&KJVEmfsAuMfr=m5snd2K(p{7Z!ad7L"
    "sM>1IyG@t$Vqj*CvRd|b*t0hV<G1j7(GJc+3@3nYtxGBksZ88rmPFe9(Sja}O~v^6A<GGk^J2l|J%oJPivg^3h-8jS"
    "FOVfd=B%Lw6brZL$-+}vL4rGnbGJ7%f<TSwlS<GC1s$W&i)oX;XOn;07>9d|zHG`@F!*_b2N!uMs0IZrEUtc63ilZq"
    "A;rkm4#8r@_O@4-&Q5{<hJYXcV0TygS3qf!<{d5!WEb5XTt`QR_#ikcTtt@I*AMUwj-Yi%8|G1YR>F)|@`SV&!#c0m"
    "P%3t5Z+UY<Qgo+26&Io*gFcPIcXbgx*M!}QU93VdUa~!q9rDah+OOivGczIFhW(E`jRhFt&I0Z&xN*t-3EffIj6_<="
    "^a1fjEzWWq`tO$aW~B)+m-opGejCd<u!WD1q=}eMpEK)t+eOrp!A5Pi@|?+U#E`#UY8OXCeuI?__gQoHp+?zxMBIgO"
    "f9#A*m@cSes0#foXBbq(Iz<;|92J&QkljU~fd6jRV196-gu_u?%bM(kk_%lyfSWR2;)a9Wm~$hg)?i%s`QAeUY2y*s"
    "dI{@U6}^gkZ<_uFSvQ*d2@9{Q7#hv0DJ~<B^jFR@w+TzFP1NMpb90(PlN5X~T4o+eOP5AP8GyZ|P4-@SF2`OW)@zMT"
    "YYUPMD);bfmyQj@oe;_K9tU9Po{{h@rc!xckap<R#8~DPs+3~JnPI2vD_4>vmcWI`S{V5V8=$(iW$lB%7x>Vy{QAzQ"
    "*)9P7oqM*bFOc%A*Fh@L-yKOy6!un?{(gzvGz~3%u{NHM%t>IZjdk6r=Eux%ntF2c1U8yMj&73fWpk_2#TNsk5Am4S"
    "DT$ch>6kj=A#nEgUKjGFT{vs#Ra%+}=!S~cktnt^qVJG7F|tcts}NR!pz-~atf~n6IKB)E&w~{|SFCyn&O&F~rKfPI"
    "c8{NvqISH2W=cO<OXIo`e_cTS3yTp-8;$#XwecdDRk%D%?Vk0_kmD>31!llqxZskxJK)Y2n6l_O)3ieZ!fM(ok}`vO"
    "l@h^wLs``s*7b%F$q{kdtG;D)&71C$l`0m#v%k1X{-5KB7MhFOAvnbzVj|#x&+l~>&)O`~{@A1HV<@h3w*ayW)=vLw"
    "!b{gP-fQerV{j|fV%yT>xL0*p^?vd1g#c~>#p0*s@=^ovIHDvOzzd-uA>D(%%9yFwgO#B6m)Ste57tBRKIM$>;3`~="
    "c}yqkhN4qZBRm}5aZ@aq*L0#=U1@X!l?WA;F(;*sOVSj7)-sm557J%*q_Ytez7+?(K`U|-^_`_pCzN+Ge3l2dVlcQX"
    "V6*V?)<P$y=$p(sK|Rdc+v|7Ns{jUu2iCWCE2m81beI-tYg$Wx4OX|;A`>tiI`c_4&Y*MMFZNH5_)Zs(aoUA#x7W4;"
    "8i>AbleQlt`?(%jlR-*L<QDP$7iG+ZB0n-e1jw7{K8r7EfFbj*<?GRTenW}nTX_7Othm_E>Y&6F-+g-3Q#c~&0HcE5"
    "Foad<)r@aGU3ox1t{zgG(GLo$S<9s?sGSTKDx(#V&0nxqG(!+53`*va_NPA9xC=Set@)wr{z)#N0)-roCnMt_4|5-T"
    "s-Esc4H@MtbdRA-GcB>#RA}b$;|fa`HRXP?K?)_N{Nr589%_{w^%kQci6SZSCb_KeY9LKhi#G3+&xLk+IYRT2?f0D~"
    "V9+Ox<Ft3_A+1J4C=!y|456}up7`!U#HDquQm%^^6|rwEkKFk*Qvv_}4Rx6M)qOXk<>H60tUTTh(9z;@OjIO`0w98e"
    "37<rt!d=nJ^{m1{zEta~`f_1Ct`^=Q+JkLPrqg8vCpuK~cxt7%P>mz7hqzD*Gw`b1mq5_R#A>VKo;0+f*Ssav9OL`l"
    "#W0w$dH{;L?0uB81Sy$;^`c1Jmt@m&$~|Eczg11xlIO^F;nCa{l&MJEeg+BZs7fSgBWaaxoxG@Z(TB~DHyr**l|mgU"
    "6>ZEBToZTh>C+L!tE4>zEUu~NG?wSZB`9h>dj`d}(!s-d#XG#9LEO2=_pphcMKR4iU}|8vjXH`;puCbmutYE~zO_}i"
    "4!{jII&SM`slrNNsN}v<cDl!bk`-eK{RNTf@9$@CCFFi!^vRSvAB6@AN2LFtnu=Xb(dLT{B7Np0t{S=>^Dpr7f?j42"
    "ncTJ4S6J@_j#(k_ya|<u>e~VSe!lf}e|QvnG{hts+S~5Y54P=V1fttKP+J~#o_TaddxUU)=T-}gXlpi($YG_0B|r76"
    "T}U(vGItimgRgk$M-E;S-g1cZSl}lZxCZy{A<!6-W+kGxR=fIkfqVT|y_Qi{X68LB(~i^H-F565l?B`SznJRB)@3mz"
    "(d`t6%(J40&b8Z@nt>=O??xR$@LDeB{L$r5l+zY7s(Yp9Kwfb>uDd)^jE*V+htojX2#k{(mmD|zN5H)n+{7*03_uch"
    "4F%i#G5E<vfI?6h(!rM&7jpOdj2<DiSR2-8m+aW`6Jx;b<($gPai%LvBMsxGX;5-BK?B184`cvc*a`g(Q{MWVO=OWF"
    ";>o%jvRPQbhEHWv(p)uH5+<Z~h*QCPjR=eN`APTyhz08Q7k8_auLD>X^<Sb)sj3{Az~tC_x+}r-`@H7DT6QU)n`yc0"
    "$_j|_92xf7HGa0XbcgDJ1kvMbf$$1?G5o<Ysb>5I5B#v~+Z$?^^_4_liutdkeJE>Fl_E^=0d`HD>I*i+x;0(@cvXM<"
    "((IsrW6vR75YyBNc(x0IDTqFrHsi4qE5>MM_RmfVqM4vkU|z4o^jzz8#?M#JE{ZfCC(<suHhOIuB|0yMV{M48a9_*G"
    "Kw)s`r-4wR@VYn&f(ZlHthwSL?<Or9L9}9mBO(`_))fnD+_0T+iy~aOIyhXht1&TE{StRX3rSv03`|yybQihM2C%F6"
    "0{KgxVD$pGi{F(Xhl#FoD)TrPt1~j(kz){CcDuTeQtjy@7;*RxX7HHhQ?~A&=mZqm>huL!8kt(>s#~Ee?hX~E>W18O"
    "e9h=xn>ur=E@VfF0`p6yF0wFm@ASg1U?~YNiz7$2Y!EGunfQ7$!3^tVQ`+5-Chd?&D7qDe*qVp>Ekk~zF%r%br|6_l"
    "W?XYOk=6%KXmyGBV0)5#3IwMXy85W!e?br|1LBDtOuK~R@#eFmW}I7QvE<FBSE%~pE5#Y#8;Yf?bN^sDUxpcXG+b`)"
    "EYBVn?>M%1Tx$CfwGadhBzdl3uO45PiUs{;)W+hy%%vrw{aL9a8i8)i0gOJX^s00vndGYjt6E-bZ{3({Zx@E@M=xTg"
    "a!Kc@ofmuDuk&_y$aw$GjDi&lZ5vDSUCFEs;kX~x?|fE52r<0!qE~jIqbWe#@~T;NkzK7i`ouIwM;<TH`NB|;z5)j?"
    "WuYSJA=ysJDYL!x+HijLhljcu?fbgsrhJhu*{CgEm96m}qEg52A@^@6?4=iuo^$R>*Gslr3rGkdbNQA-DdK;EsE{-o"
    "gx;u?Q3NUBbH^g4TlAAA^nZCUMijukQ6ZT7O8O`kj_Gz#4RZ99oXX2URt{UPGnc5aH!b@A3$o-Klpt%bgQt2e0HxE$"
    "1+T=s1~G4pi@Ll;vAT4FB%fk2r&ItQ7hA0n%bb(F5%U{^OUo9srMY^*QDcSlY}kD(!!df0y*4R9GMLK~j=jF5XSE`d"
    "(!*Jfsiow@%`L@Pm`VMbjL*s;o)$KXkq#`^u>alsD!NNQ%f)z0W)<`B{kh{(nJpYh7=y@!!um^n-`;O_K6Tu~NBxzY"
    "Uvn}LO;-XgvtjCSVn+GKE@I8Oh&qj@1Q6OjR+%Gi04ReeH1S=jpd>}THs$JOtJueEupOM17Nw{+<3b$P^I(SN?tf^1"
    "cC#Yl?(ybF*KszSyz*95a0qN8GcLJtJ=xjU8GIXcg$7qJP(%2_>@&*51AcNZQ0XT4M$U_ht}3cAhvrQ@qATQnrBK3H"
    "5@02Klzs<LP>`~cJKG!tmXb+Z!xf_{7F@EY{>AcjYW%D!_=k;&n7W#(ITH%3=?H5T`G)ZeW%3rFY61)gm$R}xCwu?n"
    "gV!)$;a4&0OGfu1q#<8e%_70C%;B979)lm;Y0!yFV1)mMb>k<WEV;kAr|xVr3mJaCkB>bDw2L+j4JHJ~C+ur&cvK=B"
    "xDe=E02u_7^^?^Xs+xyM6=ayRL&?hh$l{sTE(5VYyydQsq+J=SK)e1LdQL{(^E+ON!Iavi_1I|$vwwcCyV;fV?$GN0"
    "ntWIy4gYwce&#IU4fjmK{6*`(J7u)1M5n+6cU4N7(pc2h%A};1!$xFwKZ?w*03w7)EXZ-8EFnt2qGzO|-NX!X>q!!j"
    "1^HdgCCA4o^Mg-<rvE|4u}y<*kkR5QVkaRwHKl<TT(<YSSV4!d?-JxasWOQN;48Q><J-S9v=NfViujFeV)N(fC~B-P"
    "=80_)(1)tgQ&fl$s@yNlv>#EPz?sf#3gsqibODvVwt#$A@+FDj>S1rLb~xT+?0#7o?aevi@tJLwSESy%O9=%^^9f={"
    "TxwWYXa)WD!4NYEj7RO(wf!n{UAGWv4&%YN9ZBU>fx*8~8~6!x>S^CiJs3DHp#AwiIZ)zW5s&W6f>PT^pS$M@QgJGV"
    "5suB^Y4Z^RDW5l}f86eUY6VM7fZj8@y9kSW;pYT7uun3{2ns|mz<mRhv@)1`i07ReFCj;gsck^y7s-&|7cuXG*Q46L"
    "Y!6*c!xB|C=`M7-R3ny{qmXdl*N5pywGVo?OpVT|Okg#Lf+)L|Wd4**V<IZ_ty~p?Yu(vJ(i6HzlX+zgfq5B*ULmUQ"
    "-g+2*H`3Uo%TH!?5z@%f(Ci;zsu7U`JJ69pqm$Ho>?#sZBGjTAO=eWiL|iw}?2wmSaWrB{d+hf};5DkFuJs|&emimt"
    "6=e_48MlkOnbg}-v^PEBty_53Ls<PoC|Tcs3=_?@#&K@*d>hipRc-7R0)_C+l5FhKcL(Ok!cWB4CaIuL2t%~V3j3p~"
    "sSMT;i$v~0fk&Sn<}7e2Qf8v;kn9*;uy+~6HEWk97^#Zy<R+h#&fhR=;9R}Q-+gimJ06$%SSB6i7VOLGuSJjOgNpG8"
    "g@rIpr#&5|v`FIT$=zYf5`w#YAJGngYY}5Wp-s}3aHzn=9Tv1Zd8&ZI*{2A{i@6905w7&eRYI_)mK2bl1>oYU1)8Y$"
    "C@@Jv;V+*SHogHY8p7s`ZBL~r9fK&we<eFl5L`dE!P4f&(O$l$^FQq-&fRA~qYK^Z&<dINp{Gi!TD|gjQnk=Ru`4yI"
    "gkC9;c~9j*5YnlOnMLsD*r+NQMuLeQQ})J{X6AWDBZZ;n{s0ZA!aI)`lC(JYZKDIkW{=>aWokuMt&9d~grg(KX;~Wm"
    "q<5s0C%<JsXlJm=jz`m{QV{+~VL6T>GN4mc&5d+mEC5eGr3;f_-&gpV*sYfl6MhzN;)Cq+x4^VRm^=#eqGSH_Nwi#W"
    "tjXRYd`5Ufq>Q2|UC=+l8^xOb5aBA7j!snYnF+g=5+MeT8OO+~$u2uU8b-IXt1pEpG}S-T(DP$JpY_Nzta2O>F$k}P"
    "nl#LO-VSFmeo4_&@XdF=xU*)%DxDuSWH6?ej0RR)_ku?KH{CwzSi@eZrblD&XQUPHd|ELs#N9szG!7tjg2<LG&t1xb"
    "F2DuJPDoIB@PBTYtq5-m`c#Qdv7h0|Dl7YLw*}!%92kYwcNBHnTnK@(z1>40gsjNG-HAaA*7i5NK#mh>o^hl9BFoNQ"
    "+&A}{!AT+X#GuiOz5z7y`0jy?OXEbhkeDI&9H+wIAQnHY;9JwqNSKr+W;6@HW(p%sqiURmqC&-)xqgtN)jig|{B9|w"
    "tKd&Tyzia_;T!Wg-?aEJV)iT3dm3NFX_z8OtYx0+16DaP-8P#OCm#xtfgjYPWE>A_q8>^!D$1*+HR`w;g}99D4b|RV"
    "q9yuCOA+bxapprrM*TuyM@8k*vSW?d@*<m#UK%(w=_)9EATcFr*xB2yEfX3Za6THS%^uHT+_H+G1wYJ+MA3QAfyGs2"
    "|0!Uij^*C@1J5<@G)wMCO(k?vsKhh5&ZPo+Iz<=S)Wgjz{=l@^><;0s7Ey(2ug+(0$m-ER+UZfHP%B9@!;N=e=kke_"
    "<(+hJVxpcKNWRG4Fcw?3_L=j~656ri`J;(86b3|o)J#H0U;rN_IN#^k;Jz~1Z_*4GW{9E>jOSSBhzQUyET(-X_m^_F"
    "TxwjSdFd>$hG6-S*2(bmE=crG#;zO|qZ0jGwErGZYxvi+M6maru>@F@j&iKKivnMcBY&NS5E)Pt1*c>5dM_tTeUv|0"
    "TbsS+Ummt<wjHUs4=@vMU;ON@;UGgx$zZNC5!Ia%Lq@=+tQEO}k(OY1PsyO6L!2<(b<1QoS%{Ld6c<B4*sR4oT*59}"
    "HG2~JTk5w1p?eFH-p<eU$kEaAtnQ%AbflKUOqEjI_CEN%m}E980PzA}7fAcMtNv*-YZLUaWG=~)fD@T=9o(97#S0N|"
    "<J>wV%qWri?vL^|Ke-bVFKo#_f08o{3|<7gPrFnqEce)-r`~HpPjKSO$LU56RIci9pk<|10>II^E%|TVD?698Y3iQM"
    "05ftKd7pW?#uM_ItG{6kV3O?OZbH#doW<Q?zkJ0krFi}5*S;U>?WXGCrs0_8S-+==xp|+Zhpwkjn}{f5N~|T1J9`@T"
    ")MPwcDlsLxRArmJ)HbR0_pz^iWg>h?sn;sAlKrhm?W>C=T0i2&EANU@b8dBp*WfR2y^ptUfd~3{&t6SUnSo}A;PtIo"
    "HeMJ%hmi#v6WK_6VpazS=ioQ@VK1<zphW=}0L$Qthd)TZ<$}IXOpuYwpm-_HDoOwEtTJ`!v-{2;L^XuW93*CoG9qS)"
    "0ELNCfnRVIW^=AtQXEFbSn>y1t`%;>$EGAoeCMQ?inUU>oMb2K`8CMV<X1xqgRP%c111$>C~<Ki#|}2t*r{Yn*cN(B"
    "H4Bdu!+RN~Amrh2%-CO{6O&RvWd!??#!d21LuEgGvGiuhGy0<k|7By{A{A1ZdHWE#uLP9)>sbBK6d>CwNdH1<(V>Bb"
    "$WBAfD8J900VVDfwT4R+E`-my-~G#OWwIkQT=Y)GX-`1XAK`H5?!2&gSGt$6?4+8dI<nuY>rTVMFVy`CWbgQ0a>$a;"
    "l4tZVA<`Q;Xws<KT{rbOs7x}yLwhSeWTWCJbdu3`Oxuq92l-BZS^3Zvu}yJ(<jBFG#qp`7U}2L{UB>3L4LsI6{TTOL"
    "jV?$@J9)yr8Z}cXBK~d?Iw(04Q`_nxRjT87fsfg?s3b|z;tInwz=RQXJ(kq<cp@;}t^0;4V+I96lSi|@!J(A-)rLA$"
    "k$(a%m-;<hDKr_y$1PfE`df&}HKa9LJ`0M(Nt6n-=Y&U}HAPuni@D{oUH2?*+7(oA((Rf{aG}JxdXY<~?Khk4l4=vR"
    "Uz}I$jL<P;r{%CqAJWdC5MxCymE<OI_5wlSULxJ==DXVow5LF;H55-5dDN<mg=$SWnl3M}7NXVRLv{ugRG4IMp{(yY"
    "v|p0!u+E7F8YM!9@}iF7GlXLlk^*O0Rp`xWe$4-0afd=A9UmWVdDZ%Wlu9MbGz@nY``?iW!-lSG`QuyPhy7C!`4;=J"
    "=~x`VW*HKZ$YoVz51E&WEPZ|-UeSdME@;~JtPnDU)sxqIaToe&H~SJve)nfUDS4_LHN-9ikO0tj6#*cds0F^)R-oE)"
    "$I1{O(?B#dYXvi<3JwyCyo~6fttyyyVPn)vbwq>euC19{{1CXfr5n~gNmsg)Y}wQ*DWlYOa_=FG&e&_T*%6|DH`Wru"
    "l`JU1RmhC$*`)(~!4bl!$%shB{Bh&5Tk|!Ru;}UtMvX$Fke8wHO+rNdRac=w!|Y=~p+buC>`Ymy2C9(IH2k7F${qP%"
    "98+`Ks_67eA3)8tlggx><EN?w!|P7#BfXp#R8lJV<pp4flDjF4RZy4iLf+nS$iZu`tT<Ze1L%?Rlxb8Ql)L>9YnRMD"
    "V}oR8I;w+%bz79#MEl$l#mcDmLS<nEAv$Za5jF0~Po^*GPpF@UrWb%?Ovcl45q+Z%2w*AWVAFJfzXA>`!}#Bc5F_<k"
    "kj5GozyP=ccDst;2xKrQRr5*Ox+s)iUN|d9y^(9>@S}*9tZMA4yIg1ks*k$I^LK~lh=2D_UNp{JR_UJmKg8mXoa^CP"
    "1Gv7^ZsgtUNh@8qWM8u;(Scs7wc@DB>on`mV0t59Vbw07w0%SoQB?rKlfQEZcCRhcIcd;(&;)%XGN5F;@LJYb7plmp"
    "AS#|}Fzn^yD?mjtOp;9-OnJq{4G~gP?9!2$L^+o(xRmdkz#6_HfA?t@8e?x(OOcjqJ=Tvz=9jm9`-xpt($w)G$QWwO"
    ">r@eM7K1d^Pfrt}l(l=yKbf+MM|Ju$fJ!xNWJZq~Lqkw-KEG!>x76m?Xp7eu_w~`xX0Py!@kq0s5OQ4Ed2gVAh`5f="
    "4?C}GK;`lR$Eu=+?`Gp`X5xLe5R!-vB2e*bSEMs2V%#t_6my}NNU7Pr9;<k%S!<bewAcE^)FWNMCQsF;AX|#Pq2t0w"
    "*-c0MOw0aZ%wMt96h^S^(hL_%#8MHqH{)PUpG31rRAf}e`AB6XvtMph1&wiKkPzk@&X<mGE&`vEqk(SZ2z=NmNSoN?"
    "(CzeK{?Xt`Hqz!ulWVQEpuZ{dFIo@oId_5YZA1>1i(51_E~tKzaWp>CKlduF8^P8w;&w)((D~O+i3^Pam1WFuKz&F<"
    "XCW@|jQS*bf=TwO|ALMZ^f>5iekDYJqcUIwfq3`jZ`^5<sQ}0QLnxi)2%N=y^hD&8p(93<Phb`eWzn?9t3rRzv;*Ej"
    ";aknt0fW++7N5L(Yh*+ur4~mR=VPAwNfxn^ENBGfB@(1K3&lPul)4vvYWMp(YQYLGC@-nWK0$miVe0Wnnd(@(xDxZF"
    "%ogq!m%}7vP<QW-hEB#FS?H{|?L4<^fN{HrrS<2v^Jzz3UBgk{|KpyXoDlEciZ?Yp+P$!1lhH;{6b*FJxxk&ot;t9x"
    "Y=5gUccBf213SLohp}}?HG~Sy@C3wX*_siIH{S%_#$|CIeBg~*h~h=vfo&;RF51Z{lUf!6(liy+QO!Xej&fi}+{=<{"
    "s29>xp~$CUjv3-wWpldkk?4g~D^ZF`1o<-(5w}Vy^^>;tMH&R^gCPn5vsDwChCJo<sC89UTVg4cR{zVKOKr*u(&Fvx"
    "LX@|WRLg1<KUJ4zTgR9LjR4OV>_!H;OHEb4o^9k>at0T3S=eu9M$B$8@^T08C)o@~g(Im}@u4mo^y?~QX^Xd?To>E8"
    "tLz;tSw~2H#oU8ROEwxTTX2<ZHl8+S!IuJupNhN?BotwyoJ^3aGi_`iDU$vq{af)Km#NEyzG<(z=RthvsEyzSHvOuG"
    "1o7u}=O*gZ(g8_Gg)yQUh(t#PzQd;+i|l=Z92m~G;UlvXVBBPpjudoyI<ZZ|J}ZpM#U&fxb0}G1OJvg%`bkCl!WXrd"
    "rd#~J0~n$qJ5(iu)Fr#|o?CLk5G_O2vImnx7DSLsa107qm7~TY{s0ZQQ%69djK?Q)p8qI9dknt=?SdMBhj?(j?u8Oj"
    "p(3fJE2?O3Qy&c(0gLtU9NfuL+V|ZHhYE@>cmQ=l7(V#w<=XJ)hkbX#tH)3@*3v?nXZ@K*;kCR|NMN%w5S7`2s|6n6"
    "_QuBYZXm<zZ=h^CYE0%PSmAXgVpu6j8RRwryh-r?m`RT2UcfwgC`m`j6%oO6HD*N$IbS(9v>!<cx~&#?3E0`%8q|c`"
    "q?Z;4<SV1D>CmXCy4!b_33Wv|;4F^$6r-6s6wTD3v($dnnc}&ddaa(FY7AWmudcy&>P}@Xi}egQSa{fHs-76z$-PGv"
    "m{Mf7Y$sgFA!~AVa>-^LF^wgnR;HFz^c<jloO??A&6Ww?0O%r7-J0*K7eWiAal@e%{tl8p%3t!>xO6~~`iAcV8MmMB"
    "Wk&iw%H$l9u%-F?bwD@>gaxKagkJYJ*37gd2jUYtDcr@Cb8(z5xkO>-E^uK{_SDz2=6W<W=%khu2?%QW0Z9w~+qVf@"
    "GwxH~63-&TJXIM=EN=kCcvKy230gR7IH7f$VwTb>ih2ePU~e6y{0<Qdvpvm>t|;D^u+gPjc!|VlNTpIp;MJmtZDF_k"
    "u`;f6xBtv*h|ZAj-7pr4DsWU@%t}e7LVhlan%IyDLyKN^e8M|Bkt}+y`C&uZa@O4OM3=G1RhvD=7CX?ghdjJuwyi>{"
    "dJvWX05TmYz`#wX=-zCVPysy!FxWzTA#0f#6N`l8fa}CG<WNpFuf&pY7EwhgG1#{Z`7=fjS4|>i0Bde8+d6Vs)+VmE"
    "KJ@X$^izQ=;b=Oc&6`Z^qz>on5QLr{hh9N9@!Ifra-8mvW;~U)x2N2L++Ms`aLf`WEaB%CxAVA<imCP90~1TuHOvps"
    "Shn#6d<KHAU9R%tYpA@|s3D?GIR7~Dj>dd3?$Y_Gz~Jk@**K2NS1^FF?`B9KyT{s0JQ5}>c(rpqx9)IVOASEnPS6Dl"
    "=?z7S)le>}k>O*G9%B;cXY|iCPj(UiQwX6MTgP24o*TJN>MxZ_Uku(0icKN~3#vUE%PB8MNWaWki$H@&!U$1$HmEyI"
    "T{*W}LV)0h*Zrik%t$DF%P##~DeuY!OZy1i<Qq#58vA#zR-{zih5{Nkze`k=D(apy1;PerVHF2$)}wu;gMZn(^T^WW"
    "a>FRO;o|v93ZuG?BdbuLkru3W5oCHBbTR@(XVY!{U&{<niphn9JUU*mOjpFR`}B9g+$bwqJq$8=!b>_ZL?sOMlB)1>"
    "_H5etA)iFfcLCi53dtYb<uwR8MK&3lDe~i}Xn{{&fLv^hBm!@00m1ewyw2n)@R}>-Xdm>~0%H~)S#*aBc7VXz^z}$2"
    "-%+U9#)SC^{4CasIn0bC9lOxHKmjsod4+*pPbid2d>Zx^Su)%WNSS~&QoZN8ah2wv+C?1V3}>Og!;;-lSb7x9t`*T?"
    "p_Qz<Un&!gpAB7Mj0Z&LMIOhlg6T%^bs>4dZC=o*A#>qARr@-$*Z46<l8#LT^?)WLNYMD%+0#RGK_$H>x-IatS8Z+("
    "-F#x_LQ*TX0A|yQ3kN@1DZ8WKPj9`zqQ@?AeT4u`R|JZgOdv%@A{n<vXcZ?5?<F>(S~i~37oIE;hD1<`Z;Mq1Kd?zv"
    "WlzY>8go48dX<RhG)tw;-Bm+!Ozg@856XY@AhmF;d=H4A=5WfygFv2N#`B&AA?{awU=G-jm=yI`g=gYjclC=-XGewo"
    "lJ3Cy)KdP)o!BI)v5zbX02KUD`iqP|*fi>ffDd0zFva1U9fgGx?1^V*0V9tUBA^WZ;EzD{b;lN&$Y|VpMq}r-mXKK4"
    "EVQC9LM@Z6#5T%|ZaHU`;i`&tM%1vFu`%Vm4B-6@1h7dhQRw*Zt|L$qV~L64g%)ZOetCxh_0~rnvelD$6n@T_`tYq<"
    "%t=H!rhMXD8PMwFf^XDFl&I0c$UcS=ET=YSIdd!_B7}!Vz)L%0kYX;+7!PUTrl2)dbL$#R(*oHgD*BpG07W3Xpkdxf"
    "{=^q6tUhm6<^aRRzZO9|{vfY|u`1D_$gkce%7}^3V_2=5S1AFYe?n(*o3Rk3Y&Ll%x7F!K(s%p4>0V2)b6J?0l*F~$"
    "9H5u2Ik}{FUOD^w--1|C!bzzz>N4|^Mr?*H%WP2F%c^T3D0WG&8L04VEsBtoYj^ZW-pU>;-zu__6sQ6Kf4@6qTeQLd"
    "x^W?^fk0F@(nTfhYlX_<U`W{eq`e-JdX}1Bp*vdfDz<>dZZ#`4)Y=w7C=tnU^sxLW&z&FojupiVZ}(K*6J#e_*w^@T"
    "Jt0sj)%g=++Y+DVLLm_YnGOQCh_qYwuO3BBMn|vz6!P)E3vM2NqKdBi8oacAtwW)$O$;Gu6>lPXMzWwf93%)bwWUV9"
    "TWB)Hw$Z%ZrVg-Oh@g5zxdeX$P9i9S#D>vFUG)Ny?g%ns0XHh}&z+|zn99yAYmXOY1&LO5%uyYXnj{f%plOiDM>b_u"
    "Q8h(=(`Bc1K@dY%EXqr-&?;gmZIRK{=BUB&`wbhtXK?u>F+4*EYGtV+A`x>Wz3}q)G6si{g#dB+KYsEqx+3nBc5mlD"
    "ZBjd5UDVRj=c^eqbN}AFn$oHRUS5F~ekB>?B0W=5JB9eX)Ye~bwn&4w{(Emb#i^kWF8W}8<z5kDora$>_~XuBAQ=!M"
    "k7+`B%k%f?R=Z~5xDvM$2A)?07lBp&aTo8Ad<-KoFJ`ww!qc&zQ1)O7_^?tuENy%`pH42=|A<d|r_MFewM3E-41oN("
    "lRi7ET2Ynt9UDA30FY;TEHEW<*OTqDmZ}l00Bn-H<A9Q718W3@LCRM$%tE(@y!6ewz^(fK9H@3q(vxADT4cC|4~W-y"
    "qmDM*)f4TMu)M<p-W-xkx6DlX@+D*1%BgHSFq7-`3#k1b6z@G!#mK}Ce4)MEz|4^j2T(WWtbC7bLk;d@v2+kB5Rv3!"
    "rpe}tOw(kX<7xp!osr6Wk=T5^3)0p@3DMo^Z9OZu@`I>M)Xa7H7a29X)CK3(LE=&q{K#Ilwym!)D+|xE9QRCtdk`Qa"
    "b#P~f7hSA1KU5u3o*R>j)+LHj?hXmUH%LX0&{pbvd}Q+(D})I%#e^~4eXH3bT%rKGER?`y5IG|~!!qLjJtpp2)v>nl"
    "GlNiSdtoSJ#D77|>e=6lPUv@w;1c?tlae(+nNa-I$4xr4^<{3-hL0_C&nrmMHbb?T2obm|_zB^;%?3)%(Wk6~3lH0>"
    "7m8`PlEo#CbLt}UekS}HE&oM(U2Gk&<Fx`<g#C)NvFNwTTijF}4#%;$PoQ%t>R6yKx+>QuC|_N5T&+ooq-YO`DMpK0"
    "q5SqVPS&XH6kTs}?{aCcNv-8x?vElRT`8T*4@!|Hn3v!uNq9%)SzuT;BTNgJ{)ig+Sb@9>C?-0+W}b9MR4`n~V{J+7"
    "(95@Wg{IZB#C+TxW%$G%g%bP{%iQm12#~JZ7QH$bYUd^dtHH&x3fstLeNc>y7md?;q1^Sxv=jaNtn9ZT4-5!H@Z^F%"
    "&#+aJNti@&At*gny)fRlahoM1#O_BgjZt3{5%oh-bTy=fLbC+-_-Gvg?F)ZEZH?m09<az6{K~zmGe&3GnSyQbpyYsv"
    "Th+bOqBhUDx~MwT60rg@3+q_PND*n&H<Cu7;uP0W`2_7wF@YcO1QV)=fhv{JqYlVY9D-9m%Zu!^l@Xn3yq+~D)j9L1"
    "{8+*Gt{!0^id*IL)V#VxXWX&ZN*k4cCo^|$Vpk_bS<zpG{vmU-{>WHVHf&r<vs<igIAH`-=$)5w@tF&-wL?|2Uont{"
    "nZP(fn&U<A&j#FfF{JOFfTmQbV+jL5tD+H{m}Kz;;pKQ?k(omUb$9Vroxfe90M4RG9Bg(X^hW^vJw3Z!1l5DoWmVq_"
    "NZ4jdqJgV{Kf|mMKGT%+8D~}Y%_}uATHgV-!#Vuhx9c26<Gx&ltB2((zIm9zXD1!=NptqGG%e4GCaGbEv?8P{nhFzm"
    "YTLZQT~IvLpeV#Gqz$MINlkz2W9T4#&lBXgP<;P=oMxzDrT6~(c+3BZiapc%6z^%4V=(IF21qdluj>%+Xof7Y*^PPd"
    "|AmZ73x7{;%j-i_Oj`-hG3Li{QR9(-#(1U~DPdb5_#jUi?o@GWEoVXBO||$4#;5_*#O*9EW>MI7t<K$U8RM@I$qQ$n"
    "mUhyM+`-5w<c)8M8`9@3zNvj-!c=TtY-??(zuQD^KPu)%GEG9NwAD_GXEJMSxD%q>muyc)a26Mn-kwe)h{aw-gNtPl"
    ";4j!%Q3cV2QdM!-gR053mPeWnc(6LYQX~VKEBI%Ec7U#VFZ}_xd0ORHN{d&Z#fWpRk^@9dp0`^<)?O=bR4HbfXU|dS"
    "f{!dcY?m_mMGcrYQ3v+4=b9gLmEXkzE0;v7RcxmYapHldass^+XU}YyE*Y~zR7yb_MqLj40_OfT_L|_Jc)YPgBFDM+"
    "ze`8&N;h*>i5?yFTU-YF1Z0mI5E{`o6fNKxVqzSm?l96TSDwMWhv`ckgzE-@+((W8%K{mf&c+2>7^x1qj6P7Kd06P8"
    "&j#55nb-#TA?G>n{$4aQRH6v}4>8IdM-oh0f?le!B*?p?0RaI;_cMpR@?VGI$%bdLVr`^-!Pu)>pI&s;JQS1y0x|(A"
    "2PqG$OhNH!eSs!0VznW>drGUYFb`)tG#5h@OQ-VEp6=1i`*f`4MVQu0$a>VTE6rcu$0v0`VIn@d$~W2jYC7TGti-@U"
    "`(`QGWLrPbfDK8iI&)ig#m1`d_B<^3mW=Kp5j6OEmy`r1bLR4d^<;fHb_ArUlFIN>GRe&%+Om1}jikp)R15clFFk`p"
    "f_LZErI67^A*M^be05IB5h9rzXP=_va@1yEixQ3Pg6+j-qbZJSm+!UKm=$=7nkMP|=^x^ll>6{NM=OcennkpnMnNW~"
    "?jfopa?gq(=P3i;D%YM8TEMCJpx-aQWvt3GA{2#K<M}2onG~k(<-h|}Iv7l~Jc>i+i|Db&3~|r0?JzXkmo~9*PYfTw"
    "=agV)ILKMsS0092QD{K**%<=X7~ugnolfdg&KVX?p>p)70rw6OL72YB!)-dT=wcP+u+Yi+vd)hYsgsh^1W|+Xm?nIL"
    "u{m?2Zf<*EAW|(EW?!C&vOO-TP^eRuYqc7em)dZWH0-c;HwRwjkrs=>S#xXHMB#VZb@SSaOyc8Mm3z7ai8DTtiLFwJ"
    "ty0;sQb}flWZze6*D%*CI&~UrPSagk{wr_09@nbLar30z0nYi8k%Ze!0PdHpS3V_m#gp#PWNadO!vq0lvYW#R6U>S}"
    "2GJhnnL$t`TT=YD;d&msUdJy!{=8ZMct9@ob^rYEAentZ#Q=mfHFg_GJLV|Ch5U<qw*__7<#t7gkdW+l)<f)qf2Y$c"
    "8fq)d^qX&Dbb4`yyCidkG~yYMX%+evO(kds8xB@It9i;&2zZzUwadN}OX?DXO037?ic=$XZ(Xd1;&dpVCu&8F?g(Tu"
    "Gf5m&bcReV3B7)zZIUTvMH$4XJK+}NeH5w_e`GO!E_EENw0?jtA&=B4RF9*2yv0BmsG(e8fCIA{sJJ5v{_!Ss8BbO7"
    "<8RPeF6o-6(Vi>3UYHZ6=%5sWA{&{X6lLpSOfE?S#3qg7c|?Z>geDBcF!m~xy~A*Uk3!1(s|Ys3PDX*}?ts$j3XO7="
    "C+i_n6(1CxpI*7}p!#6G%DaU`oF3c<G&_`O-|89e^2?4!8D6O)<1<dLH=W_|L$;Sw3ZJqP{d6~Xf(XY6K$r!(D3l?="
    "2I<$81PrLROfdg#v#T^#-T9`=(`qdtiqhIhYG`l`Q9Ud<r}hm4<|uLim>|A%Q%5#o6%R{;Nj<CeJa#phv=JG<+&0PF"
    "B2v&^Nmi)aL;G&XIdLrzYw0tRow;wW3sOMXi_UGVjdwnRNq}pb%Da+@TYZ>&mZKnMm|rLorLd;*!Z(8hBpvuHIy0#-"
    "Dn!1NzP`aP?<JN0*=05L$=5td%|5DcDlbysg!04w^-|Ybl6z?d0@K$8cS3d?U+8;$gcCbwe3ZJmbqS6SeK(MkGYd`W"
    "Pd|HLgbG~|?O&7?<n>bZEBp8NOIrgM#JMax{0y*cZUIU)1RZqc4!V6M{6bc_E<gTJ`dpyLRozLQH?7~LxOM^NFvkz;"
    "VV<&uC$`Te*K&uz&%9)>S147#OVS=m@PN5;B(|*V47uN2fb-!I@qX+j%Py-mne1r|!&*ctcQ%TC7pF_yMj|g8ufO8?"
    "%Cu9;4Ra>V>3k;7_YFZ55+lW98pD9g+$Ne#7M@n0?k`s=MoK3BNu=xu4d3?!nFPO&<9&xAe0n9{7BXhi+fiYwPFw3S"
    "<TFXZ07ihZWjALur)BRu?k<_aXw)h<d1|em{LA~qD<0)1OT{5;`Mt6+T@ZN!Q(yb7QEl+$2DyH#7zzGCNlhBVbyB03"
    "_VHp|MikmD`udjUT6cD(u{Q-UJfo&HDe1S#Y@cIipf>~-6%sF0s<{1P>Mcn?7gbn3?%n^eOZMnDZ<}V|$jRmW--l_>"
    "v7H1Yz7C&;CTH|7RBs%1NRlWU)a#B^AmawUQ$&M8U=`B@mT3p4I-)HEIsmt60!L<6_dP6f08;w65hrt20+<A)6aJ9U"
    "{ZWLUV3ZjhZf1ef@41x>Q}kg>7j+@>S?mH1>3jD(>3qW}s*F*}BWjpf|ELWP=Qb5}Y~=2xC5n3J68s|D^&{FyOI?Iz"
    "0?y-$&f<OWKN|`c8G$>u$zY92nxjh6Ax50;3^{8HycN3Dz65$E(WXKp)d(&JLE=z0t7coG_z#)ah|~c?i8a-Y0K6S("
    "PS+jFg<-m2KCc9WVXjpM|0Dn{Y0)jTrPw;!UfJP*_iIXFAVX?4Wl2bh7W|a9NICIx>&b-4vI705O)^v{JGR|?+9+|}"
    "k9ew@p5x{Zq=`Ds(#w{F)mUhf<D^hFQV=73kr%NZ`!<AOXBd7_5_s2;R51qs3v+czaWPs|Fc|nRiP=7?z%2n_(D(7@"
    "MqIgFBdcZ;6|Pdg6Kfd=nQ}|bK#kiBAMnc0?@ggLwgLp%#X^vlo079XdEMQJnUprq+OY$6d#X68j?Nmk+%o&|t$WSt"
    "!t^g8I~g9n^u`=1Ei@;hkKfMf<Vk_Te+Eyb3U-;wK?lItvWy++H0)K#QEqv5j`KpEXf1Br1^#MFryP&MG6la>ZLJg4"
    "e{%sWKh1kS3|-cNHPD!?ov1c2QvCae@S3T>D;%muu%9I_agjA+FEG}Y;90VHIzr1E-Cwygkd@{Ob>&#a8AF_-#bW9;"
    "6_%fem`{Wvp%tl`@l>{WXD(GRh~S8q#KAP#NRsM?XIe`E`Q#bj3mX~FYmmLTxsh8GfNrrsg(S!`SzXX3G3B}7^MpyJ"
    "6;WYRWbr3ZBXO5ZGA{7HH&zfaCs0gdI0M+)w1a~z7fwEz=!QD|xRv_JyIXMO3|@SWfFm){V7WbToQ@frbiVNKfhe}<"
    "17Pl>GI>2kW-e^`20w@Elfhb!x5agc9|(JSkw1s2Ns`|HaQm!cUw($<U|hzzI9L0}S4fx$KXjR7_Ku@-=E<X;7&4C&"
    ")H4+P8wi8UO!aVN8j7@y7*NdXgRAH~(M_u)4xbM$Wd-03Q>Wh5-i6v-s867XI2V7LP!NiEQ>UGeO8Pj`hZFslq%qkp"
    "F{Ppj?(xdvCz;j$-RgTWEWM7TN3BwLUJwk~`JrVhrMv2jbxlKlz_uTS(g{Hl{*e^*L}fgeyi6`zt?EoaXy;0Q|LYP0"
    "_6g*lh3ar*4PAA;pfk9;)a6UbX@%}G9CTDa^R&(Dz)WwqV5fLGS&9!zr3<E)XnAw09-|3KIjL_uKI?s6_htLSUd5KJ"
    "3mII|3cl}@FR-=8{nBNM*~y>@R+sH7X?fT-@zWE|enp<EyKwOOhN-?1(&&(fv%f$!B;_hU>S}C^@ItACeMc$xyvq;*"
    "1+nvtGnfx{hA(y(!e(oT*7zqc5^Y=|_A_rF5g|5DW9=O(qADZso`Pa4Q+m&Pk2{)IZD(ru;t^0z0k}Rq(^?@BZP8ov"
    "P&eItEq9MJiOZf*ZgY}95CJ6SSzuQvt9MfaR6=!fs4<`S?7OrFY|XvRZDUvT51nY>uz+>H8h;JJ5DzD>bQeH~Bg<)4"
    "D1XNn%HSVCfCKd_@0k<M4NBjf*;1TV<Bkt*Ra;JH1;bE$yt*z7`&M1N-B=#6s%rM;B7$mF$188t%5})95>A}LHLTFk"
    ">k31qgp-%0cNeLJbw*9xe_bm$!OO*4nOzgb_<Lz<gj|hG(8ZnL=OU(q;Q^}nJZ>refWuBk{fov@C;VxZHz4$#$sP}i"
    "tt!sVUN$fOufYM*+eb{!5KKFYNkFV#$7^BJbqv+AJaCi|Ho)Od?X5d;QlcXSeF1To&9J=_Ekg^uzyRjOL6Z>x(72a%"
    "<Kd^6JltVdqkz_InPx1sV>9=woMubvCdwm!ccTS~jyf)Mr_H3X|AMDUbnU4iA%RA_ytsFb+W}ewA2+uSWSm)bQeK@Y"
    "Gt0y6Ow1yG(LS5@te0{Y$}w$|_cN^68@9w#>AjJ46%^Tvf;73N?SG?7ZvieEzu;f*Zlxa<UybTxPdM0iodvPc8b8x$"
    "dnrl(rB1+|@2alczxolCzHnS=N7AZ0=Z!b401#ep8r5v?_L@1(^P6;V$%m|HzTdy&&;2)$F8ezgw9(U{qYRKJjN~Jn"
    "DAWpS>GU3>C$utOi&c_F4T@B?Y3wLph|!C8I#%x})xvp0=L7F+759hIn<IIXFK7VKgh+@NYlEd&8u9m#^ISVgQ(MGa"
    "6U3#;Ox*o7iz_p>>X$A?gkf|NVKa(t%58pJcz2cFLeEG#lS+Kpj?|M+#X1w?nvm~7BP)Y!cz5$&jiJ0zdzsq;wX^ov"
    "F18`4lYNao_aMexf5i;Te?(0upaF0dZz$S5zH+Hwk#VC5h8l4*l)x$6x}NnlRj9_be;fK!E(Wxey|YL6xORa%ixXr9"
    "6*^Sy?p%a(*W3e^^46c!9`k;jUU?L1^EF5c)w@k*591zgjb?nXSOUQV-<iv#3w0_;KqiSj-WSQd(OX^irY_?xy=U9<"
    "b!3zt<N}$>W6gGsmKqik<A<g5U)-r#^2$~#vVLiD*7bTRN3xRAru5Is9buJEYht>6#67$=_0HXj8odt`01BTsiC-NH"
    "BQrHWkEZ?F_)`umw-VNyC^7HD^Ik8?&sc!o!zM!RrA!C!NT#kaBE$qoEfbn5_p`@PoZISO*t?xuEm4`XO4n}QowTbF"
    "C8&be6H^Tfv3e~??eP!lOPg7HBF1$8m9y#Yf%2f<YaSiMl9U>PUFJn*itjWZAQ&@ytTp=Dj)(`B-i_X{jVHTBkXVm5"
    ")N_w@!N#!e@UP}0#!q&0l}hLr@3K+T_OUX7VD}g`P3`AINBTsf_Kk*fezRoncE(eo!XF_JMi-Rmuy)on-m7?$FOJ5q"
    "*Vnz9XPqwZ`ZkQ7sNjk@$0jWIy;|aKK|Hi_;D8fjjs}-`QTx9=)}sdR@St#RlbmE<Z^u-5H%pHAH}XoNJ71ZZa%U5Z"
    "#^bvK9C__$={~DrM^Ppls$>s<8xw&qW>j%YEx|2EbmxpRl+W~QJTD$`I@@KgxtsaIK+#p3cI>Ucdd>h)nAAQ}>n5lU"
    "r<U#5S-13P6tz@;JY~yY8rN%|>S!`2Rgr3DV((+(Z(OR(-0o~1JaIdLtiEWI+7m@HS$%F@LED|E<9<+Q-}x*})OA~b"
    "V@XR*X*i4VtO}Vx|B&h*k}9Z0gKd?i-|S9}GRxk~FO840)nZ{sKh}DG>skq&q8mR`SKp6Ug`qc;xA<EbW4h$p@?*mf"
    "W+KX~<VCuqk#>-_K8>6$OH#VvV%7(oBRTup&TQB-ZZLHW-Ae1PRG*+7o^aUufjB0M)E?%*UR5-UO?4&<yB!y%=G%FX"
    ">J5kjgvuHFeeI<}?-nY?%B32-M}V@X#CM)ftYfVT0Ta+=-=QNdrCUGif9Y0%tn*MWLWVkiLSa#)V8ycz-L_uq3xE2{"
    "6My$MHQdft9niLl---PKzMGv*=QNsrqQ%S&Zr7oOOFZhD8-H!$!+ChQvktwB=z`AtdWS1Ntp0)tYf4$sVNg-X5vwlc"
    "jGr2tzMxoA&E@dQ)vFMcY@a;<@^kz`HN?l6G&jF^_ux0?1ak3?YSM8(;U2!ITg{93xOroxz`ucjuuDY*Pd%S%hr`-E"
    ";-<9XE=){0NUXeYPwMLwhRIQR-SbiWwGNWT@@ONg*XvVs%5t#_zT;t>*2hw_9W#qvv@P!Ni{Qz;ojqh%M@hDP7BZj#"
    "fHKLmW`3v0`nGV<wkmxXmIp^lS8bswuMMrYZR;-AXH#E$qu6}$%MxJ9H_3r+kSQbH9dB#LQlma=jhu#w#v%LZhHTw!"
    "PoHAIVRx)5CJKk7oaLqz=~YJ0ZlWyE_A(>wHSx7@<nCOv@;B%Te8o@via*EXq_!uq#lCn(S9I#xrWVJ?Wdbr!|8T(h"
    "a<lXqoPNPlpQ+7JVY!sMEoU>m6woK%UEZ$Kwp2PAi?UNk>wP)D((bsfY13)>c3llJKjHXc`-~pU6G7Gz8D`sJJG;`l"
    "e8R*{?&1w;;br#7ndl)aGD5PKr^>AhNYu5raY#BGZZW;?61n<;D%LxlO~kO$R19F;VR*<ia_6gi1Q%UA$(iwqY&4~w"
    "UHETrtU_424SzJZ;aiL887=p^Vu|Zz>UP%3Fdl}<{mp`WH~}dcaV|kzXG^KMVl8mRrpY5^BN@?;K7$ciKlg0El-4m8"
    "X+p|%s~xuY>72(3ej6c_3DM%p7k9~*eqHpG`q`dZasxX0x!gG;7@1jAE$a>6|J7pEZC7!hzdM3H6~H+bVO71Wzd7mn"
    "QLDoL^LuP1mk=ykE@;J`_>3m+N4@MigyJ9I9|Koy(4iAvsGt)Th)*Pe6O&)4?u&VMz9_81Q{YxoOghfG%1lfL9et<l"
    ">rmgIR)MJf;$fA(#V>2~^lp{|eDa-#n6fNo4mx-U55m67n@*=x;iEJ}`ru6%f`@v-02+A1gbn=fYC_WPH*<?WtgWFD"
    "n~v6C9ZX<BfT_40Z=TTIYyIePqeu~>TVd=Q1+<5oSu4uJN|nXE0|@`SsbimaJ8)D|)Hel^6xzbI)pl`wgnYFCyXxbr"
    "E5!!N>RZ?Q6+>v*%*$=Z*r<Df7Pv#!mcY%(aIzjN=@do+YznJ$hRQ3f0ee0+B%_6=9La~vc+bnRI?-4HKU02OOfk=_"
    "ZotOp<HS#P+3_d~xTTSjHelUGt$}xwQF{go3I>d^d96(2RTX0+%qX8_YDxKkCVK(wtwy7>=luv4)TI{k8)RrJ&N7+e"
    "&7wmieYKJrLkcdFpCEoZ)?d(PcpO#P0BXN#bE}DbTuwIedj<xHq&|%vUo<3_t^%e9ZLN0@5pFG{8-B2kR7It@!u2R("
    "{i5>4!qF*J$yjB&dv#zN%6d5Sw!40>ji6Cl$?hw<*S2^}b(i}G5|hN?)?~@o#rkEKs52n?A3q6Y#hYNt=nb8*0C6W%"
    "GD?!)Y7mB0<MW#9rLLOfWtD12{p#t4!g$mS88~|8$?p0@ZCGaz!J`b=FwP++JW&c+c!5Hle9IH*X>O%IcLfGQ8$nUS"
    "VaPo07D8eDgjt_UR%o#R&I0BqVV<clzF1LGB}>r*CoyS+$X3#3mlA_0ceC#TckDeW*i}reRD>u#wSvXLNoTfe*<Nbj"
    "KM+)xoJA@}ew)D2WQ5f!i<R6bRT-~aRaph@VYDt_8T@Hy+DQgr3z3P#1?w{aAYOS~wh#Y|CL$4_Ce{`;B**z@Sics<"
    "p0$#B+O<S}L$4sDXZXM{;W9o>Wv2l`yy01t$g-MNDx%DoT{*JWlA4LKxV1``Gh1j#h<q_3a;rKFE@@?6tHQb>^XX*|"
    "pumZ9ZcyDe^bLfyiqGp?oGg%HW1oWKet#^`&J0XW_Ym+~<%#eh7WQcP2pc>SPzT~qE4NK4xh0y4m<T^9BuVbpJU_^U"
    "gTe(6f*~L+iU5klg3rr0hw$ex+Or)^K}qPc$%MdS#d<TW#cAVY=tLsNKY7i#ME%=byac}?Y$=@{Q=R7`g8GXAY3M>O"
    "P%>@@<JY@&|6hYON{GO8!t$Yh5)Q*WCiHOAh>2oIL-m@2lo%51Pk2b`sp$gDM}xOFD$%5BA*8Yyq<nTZ3t!4Tj;)~H"
    "o6`+feYOXcfx3MFr4l5h4@-R#!bURW@Lae}j{B(U{6yQha}CuiWfym?f!B2{#+~sW3^@-<M)WMd@4E>ygM7J15bs81"
    "dF&?;`KJ%{I85N#B5P|gDR&$GpM%H?(zSwl12#Z`hGBkE&A^XBbmLw(;XiKnwR;a#?5j42!ng&r+#vgO87n<c+kRpU"
    "{&AB~TP)G(4Ok{Jl(-9GV_!6lE;BV;_$=&_is)+!iMyvnprv~jSZ>`Zcq5M_vsJ4)o_H(TCJ#qi7DAeNqO~5oDpBvN"
    "PBCrtOzs7PdkG~2**m<_)uZu!?i$Lm0iN}=uh+eguu%GEJdkH(3hy5SKkdPv_re8(QMRf&D)bB>2yeVOG}$Bhck~d-"
    "Ni5;p(ba2<z|~)@3AiLqg24?NiXhiztBiqt)|fkhOCH;iC~fYtZ~QwS#th@-u%&Jij@@6!Q8~MDX~K>!WyGF*tig{|"
    "4}y!uu&-QLi`_5b>lCL$M^WuE+{>*8>5#DcPDXXrgau>xDxigIv;GfZN_(ZdYmfxVQor0*=PYJM2E7>lc<F6d;t}W&"
    "K8tMkvZD|`xRfCbH|}`a1n$VS1tjMxWfpMIS2c8-T}-WIV&k#`mSX&88JWuGRQ1WN77BUb=nR>F85wO*HcKtkKIzkD"
    ")H3Z{5dg`<Yo-j*4V)cf7*<ff2NW0=a57cu&mhqjp7E3MDRTii*hH5OT<&<vt5VZz1oZf<h7^L@ELCKM5^7oBb%ai0"
    ">_Pyk<PUxMOg&t|d*PmHe&}qTk?M^}b3wr+mkuZWbjp}KD*J21(eJLaxnw8YD<ovP6H-ahKX~uy%TWif=WEwo#j!-1"
    "7z(@;Txf;-8;J?nP3Kxs*u<ZO0NQ5!+LifT^isATGRQ|u%m7)MwFqRq+*MJ|OSO5PGG6=@cy70kU6^>`RacxulF1fO"
    "=RAP9ak$6e$1Rl!E2VHzmdfaWa}W|Z^W(q2Azlns2b6JmXz<u$<G}7&U{zGyx`+tu#``Lfjhq#F;rgz{aZ@Uysi$lz"
    "*P!BiC2d1!5`HZP2Kh-J`;{xE_sr%c7OJbRnQC1hro(}8S6@FhQ%2)?t}HyJBPDgN{4*4(0wm;P*3in<k^%SRE<EB("
    ")!UEHd(VNd%F9R&Y5J@VJxVy8oo%}&%e8+2P-IWMt6N@U&!0*9TIs}-%U!xNMI?T=iQq7!TYsM6((xoXin~|fYD!4@"
    "raZ*3Arpvx#n7*Fk0A=6_xkHN9*I51`!CeDYamTOtovhCzbGOq2p+<&9{A`dVjb&@7N(H;2&E2qQRR7gU+#axaNE`="
    "vXo!E{EU0{70WB)?@!SAxFE+_CuQB?fMY;(HH0@SMvTQAxT6-@KRTeitVPn;b`Hw}BU*Eus-91l0pNsP=#mjq{Ax6D"
    "=+gldxc&nfPa=fM%#)HgA3A<Mrbl}k2+R!QQN8Q9kI(L~YV<>~eieJ@4&|e8QstL?O)^Hi5Ha$4gxh2A8`a7eV?Oc_"
    "UH)Q_`<!ysMJL2qb6Vf=;v1&Lo>6$IIaX~mIOoK(Vu<>pY~t)gH<^T5WRjG#3*sy>H(&~j$0kB;8?8A)TQxEM3sIwp"
    "QZz12I+2}HVn93uzZk32RgfETRkMARS9mVlQp{jv66yYZvCT$SSgq8Z?#=OLriStItq=(qAX&cE!QTggJIC~HBB(42"
    "#MXs?XDa*2U2(`3N(G5<AN7xv84P7DyPtc;wFYgLo2S6k4_-FM%f39qy^j^!ljr}3C1u%53RcApJiC_&6x2K+3v3uE"
    "y2SWWbqDndsJv*%xcIS6*zF-VMSn9PSX<qpd{cjsWAMjK?3I~Rq2fkp(~^@({WiDCOWKN#PJmP~qrmo{>WX^^zSqz="
    "3#-OLVxR39L|Q5B<Y}Ky8LMi@Ut?)h-6BS~9Dyb|1x$*<wuS*|*cCkZQ7&Zrsqb-)sT&T3UNTm{G#d&5CnMswdy-Re"
    "D!8W4l+X{KB=X1;!9PPrTg_SBA(Y0VWld8?$gCrN@-c+vxq(}3B$|x6sq3SPqT#&gbfCc7zg`H$4_piz`x=Q;Fcr9("
    "7uX@zy!C<mqM`98;%eBw7^K#nJ)_Dw_L+N-t?m(?V5ayU^=|Vr^})|;v>v(n9<$*EC4EL>ckrlf(NezQryy|qsGdd|"
    "K)uKznBpWX%ah)nyA5~t@|rgE;?0iW0|;{}7HLnlm}_KbyOUF;6%4PeaKfhcbkU!~B!jae{GpX7^mAyK6Sj!1z4WUD"
    "4Gjx`+$8qmeb%2$%t6*1lKIvAYNUnV6XmE(W2_R}oU!xHn7=W0>s4)<v==|oYqYQJyW?&cN+u<=uxR$vSqBW|EeFQf"
    "E(#ckXYr7PedBZn?kZQGXMVx{51%D#H<l~BYn3^JFfIM~O6pQ4JQ0!!JoN*KU7~zbk$y~`gK7A=<w(f!<J4%f0oqzA"
    ";|a;P=Z;yV`kb=EGaPDSmBd~sD_Y8DQ$^8L1>H!^#O8X;j#LzMzd2hdruCN2xh#k-WBcGwZ(|yq6M&vq9Zhj+ti6=n"
    "Xtf-Ij+ZOl_kuL67JAe-P(YQxMzi?)a7*}sVkQPE&OA=4oggjnV_D<q++CR$T=tDh)uH97_LrbbE268XSgs2`3;=Cb"
    "(_9zOH)gXmsU1xPl%gxp^!NTqx-^U6U&OSXVtX!F<DK1j8Gq|d*c0eSB^^y7Ce>Z{CbuW_(v2ZM<RS_1yZFwFeEj<U"
    "j%|orIh<M0a9^7HrTfh3p!dI5TZ(BIMKx1(kz`^9S#<nYlwBS+@kC7Xt~9-S#gRmvlKoUhXUHsW#bxFH+Fg2&+aD>V"
    "EXLAag-mxz*m)mO%SOmsjq1WIYqnQ!2*~%JsQa?2(2DBng{r*hu-Wu2f{l+AKpIKHJ}+AhQc4q(OjUX9>^r=X3C&q8"
    "hP{|y4I)om@JRcMC?c@{!nSrn?n0vgj#qlB$2<alZ+4nG4>d%Ri}ObnnbrvtLIv~<s#~IbR6|Cp%d_)^v61fVGo!!r"
    "ZLrZD2$>og^gMBx!F1=fsAKN}{2IHa4h8(>6*Pq<$pjndX7ZL$&1eEf%BAnd@r+I?_>&>kLwYlo-sz{e$#VFxHJ9s0"
    "T>ukk1-dp8HLg?dlWL_qGK?Mikih5P3j>V_rgZ9r?hYguixCE5W~8`K>eee}sS~ZeICje*-n?qz^`#1PA&yy-QyMz7"
    "tfj^wy|?d^j`2{ZlIq`#O=Q&F@X5u1Xx5}#HU^LN<12$5ud}H4g7!%S<pBY4s3OQ9z3uz=o<kN<94OVEcKFOUe7{K_"
    "%Y~;STa(#dU3B-n_&)gGXV*-Yag_C?^lIcQiikoezOH!5%nwCW3*@cuI(r<dZ0O#TJ2oL~E<*`<{$A2hCVJrISF~;X"
    "ziw3IFN!<#y@`VixV%4jBoLPG#dP`4v91{FF5kbm-!ZpGJX`qCcgIDP=oemLJSXP}4u?^Y-9PQN>U7~%JU{UNzrtCu"
    ")iKAmEwM<qc1V~W;3sOZ?#!!&ZN$A7=oUFgVSh5aL_5GO#Kya;>cu~ysI13In>p%|py`-Iza^MbT1K~615^_3k^lHM"
    "DNC<%4vscH`Ux%8O?YUgwlj?XC=Ccx#gtH9tTk01iJTiu{oAD{zi|t#x#dQ!Sy9BVresmMFMs=9)V|#n*F>%&0Z2J|"
    "OWj!w&6;><vcCpIjg?(D1MgP8LK9il^@Ss*fdhx|^qA2X5Vyq#dsb0YP6;z+hgOjJ41jb>8OKuB>Q?*YI8q*VX92yW"
    "pgzpal(7#Bc7*l&SIz2Z)X3R@`i!*m<j>F+lv8Od)FW<4hH36-+^T}!R@T1EsWq`Gx_vkHS6D^leU~fYRvR9vt7!Oh"
    ">BZ!26bJHV=5T(cG*z5OTP(&4Ww%tM2t&!F$nsI0Qxnu!JsbkULEWIET+0phi!BTBH9+^LWY1V_$loX0bNCG1D;2l;"
    "Xh`=;EgCh80*j9RqLSN&hMI62q_4<<AH@&=?&_pG&Hv=8uBMUPIa8nr_biinKt@IRVburFd7-Oj+&^USk+Q>v(o=PY"
    "!4wqEZ@_vmhd>`v^N7fD`$!ZF!Y6}Rg@Wl@vq+cvU^9)dWrUC80B1lpWMHJ??^*&-e4mcul<2a9!p48)!n>oVy5Fs7"
    "?O!*mUBaBr0mCa{=(D6gbDxo9#DBT2ZBK<6F^(p}IA(haub<UMqF8j6b0tM2phs;z)z4LvJjb^)Yb9b4P7sq|Oc?!s"
    "G0>GP>zq}c%efS7R-%=A=rdP5HWWk3Mf4Q<T6|<KXq?<)dQmU2FDS=MoJh39nuMZ};ws`sO^=R~nfDNP5VHix9+zFx"
    "L~u#+WK0gLQ+*3N*6gk{%pd7Lv|wqwy~KbQ@%XI9;2$=W$lW4y*{Z<|PP<!YaoK4en7r#}kaB9SB8ptI+Rh8yrW!1j"
    "1*YbYs>7MF!{2C|_qP-$<|bBD1+`UFXAs?Z7d9>flkTRzOrx3Jvdos7p85kK`d*Y3S(VSi_|R`;Uhe8uVBBX7rc9Lw"
    "uWW?}zkBc`v}hh)FQoh25n<yAom`<u?vLyQP68*0vALt7=@|KPV}CUek+ET#G-gUwR=`z2c<x`sN>kzf{mOfl6UP{`"
    "EOSBmjnqgk)hI++P9v1diH5&kJIXbBwn^R<@K<QP0boD(?ycYN|Iw9=IjyKEvW7MW;e)tlgM(s=K@E&5sPP`1c{}r7"
    "391q&5-|g;DApT^ObQOb79wvr;1Y^$X`Q)hb}TWZz-!4EZ}0;hF{5l%WL=73^UijEyu474Oy@l_JT)FBqacV=ECqA9"
    "qk8s@{aj<Li6i=M%1XAL;_@)FYp-ga3$Yd8`ObS}B440utQ~i~5*SRWSy<MskZ~K|;$BFkc_V<is#v)-&DBSUW`EXV"
    "-L0CI<XEiFA%%riCfKWhSJQQV<7KpR6@%wMch+55t31b(fixl`u6*HKiOv)*l70FK+9Q*eKJdcwV;Rx2D{0W;w*I2>"
    "SCeEPXA<^dm*GZGCmWAkx=e)u53NBD##VY`<`lC+Mb=nbg#;{LA*>`_pcID?|JRJl^@UV5%fd(MoZU)~GCKR2=z7G<"
    "?qKBs?jb>kSCIo>f`pL19BNwgX$!m)u~rGbV|T{;9&&_oc$}#5NzZhWCCzQAY(Sk{#=#r%puQl6;41CcY5!W$JQb|S"
    "e^6QEir04ve)f@~5GhD1YI|(x(kXYPT~FhX`-P2bc|lEk5z=aR?p6?Hn*>qY5R&aKU@Lw_&^gprx9EFegKOSD--cU|"
    "(JWnHpZ+kqA96*I5czzdjL;W3E;3h{R%Y-LWO<NNRzVk&ccJe@_6&_cl>+QYytO`;HYqBF{1B;&*jdhjJ8bGBkvX%U"
    "kE?_(Y~2x5<=&z-f!!O+6eLYM@{zG+8b-t67hP*PW4%&UJhG)DJKP@<`|j!N^}x_3?Xeo`oPSBQtK_!saUc$v_927&"
    "PAy{Z7Cr)3^kwBRMLk?9wxRd3CI_VZ3Z4C|YiMoqLY>$DF`&sdPn4^lSR2O4B;u*M_*<H4q~4!E;rhJ{0~b~SbB%u?"
    "LeT9??Gw5mMd%J~c+_Vv<%Oa_&?7%^XjGp{9)ZL-mX;c#R176GaiN!z5-6m0VhN_2;E-$)gcpaRw0T!c>4jWvEwBVq"
    "t97jjG3|SkY*91bcW(g;i5>w>c6HKGalZ=dpw^}hx#z%owb`D>rV98pBVd&B))7`{BEm(M0N99iZZaGQv;qp}qW%9`"
    "wcK6#1kL6+4zC`n2MHDzeChDi;&OvaYqP^(C?GFL<r;8cYdU%d9tK%*nv}1pul__9SdPmbcqxa{wC9OW+4lyMR&jR%"
    "_YMc?R54^fWrqV`%E#cJ)E-3QedM<^Ln|Luwnxnb|F`pg35`oXFgEK^w5?&w=TD?m&0HgJ6oe_lNrXynFcUp@&s^>w"
    "ZQ)uf<z;1E-kM`gsgQjxMm0%EJvbFBhn#O@AONX_@2&eg|H|lO(^(~v@qsBOPUO;U(#|I0$?qn?Z7vqB!F<utW{oqQ"
    "u`RN8>58BYQ~CUp$3Vrc^{vEL!fXRrU+OnXBb=e8F1;QV);yM?Qjp5?zGGb>oWR~xB-sb&nhCCXR#K}NU4&5dAz+`q"
    "szqD&{m9&jx{H<+4D5vpH*xTnl|+hbcyVufRKw_q(6;Vm5jv*>G1t^H0oPT%%HcxvO!WDewuimmu$)Q1eNfo4-u<w6"
    "b=_=X*48iH<|bAJ!;M(3Z9-S|Jd@o}WM`aQvI}-gh2=B&5Ak<X$>2}8Sa27lbVhrkMbVv<DOt~TT6Db8v^9YYn<~2k"
    ")&yZ{S4TIVIMOMp6UM%5Pi0@ow#(o@Zp;Ou<ACF=q)<sH*%fRvmJ$;WTq-`qohUNu6UsYjp{hnwsnt;W*v-T`F(=Jw"
    "`I&GE&IZ~`X1L78>$O0OX{Z{40kdN^<Z7)&%@FL&?4oW3bbk@AXYHPsbx#Cb=iYxqKXI>7=WDJDQgY&!Gl0;x6^y+u"
    "%At3ud4uPrj)7|7&~dB<5RY#f(95xGvE?K2Z$SH_?uL#%3P>h~8$lG7EJQo@&2rIQGr;hLJJ0mdn(`4jF{eNLVq8*I"
    "j=qXpohI1;i}H*sepIS+|D|eO=YhW+lH|?S_Zb8w>5jpvq`E9SP(4`?<j^UU<^%MR0P1Y1JO%yQk=}#1P6)=c(-(Qp"
    "Dgp9FfQCqqM`J|GI-AK~HZp^o6t7zsYO4ieITdS$vVUX+1;d1h#GIHeCZ~=Cz|Fkzb@%x^*O3Nyt5rH{%&zL&*!qbv"
    "l;jxyQ~QfJfV*q_knsTtj^v|Ej5uQhcjuHH>mzGSxuVVt|ANR=0HaQkaUG?2_bz`jI&hp<uN>CVz`h<;DZlvOa#lmq"
    "S2b|9@p&TOwmou$Th$t7bj@8o%`+K%%eqw^C->eSwWVpY?(g2l%5j^!D5_qm?0plFkOlyU75*B`=nnn`Wj5%WbCGqH"
    "cxrvq!FaFGDy!%AW_+B>{1^x<ItFf5Rv}48l}j2}s_!9p@Ds9u0ZTk;yXi*a%&ot^p0$heX7cJ)*JkP|@O&}ZzFgHz"
    "BCyhA$n{PdoUAU*Q%WJRs^bMHc{a{hY#(feonM%bnQDrcy$WW8h<+4JLCxI(A9Ga$PRw&<9M7q|H(TYM3sh0Da0*4L"
    "yzvK?o@eTXEj%Z3lD?0xq{6l;U@YxEcfW44KS;St2m5NGpqwt6B2$W;B#(C@fW|>r8T@%BjwkLK`CW}soZ`BJsHz4W"
    "pm<b(KAv*ROeWbzpWo}wJZ5`9U#ta_mcs&Uzp~;iM|~1#PNFa7p1;ANIjfQZAd#=5LcXO0brEC|p2~ehc&6K$dW&h9"
    "dDX3?8_C_!aizYALkT$1ECDQ9<!<Gi2!q9_KQS$0G|RBursj(b{_HXWnHZ_kcGS$4;aoUyo|K1=Q-GhMdNnTWPIMC3"
    "_Fn8FhWrfm@kP<7Q;~NXYFn_aN!J!<peCCLLXu9OIl;gkvMDLSP?&;Os_+i?NPj2F2qL<|b6iwQWKxKj0U@kOa-S%C"
    "V^k~3+L)>aWEHlfp`E0Lc@~iEi_41D)^a43m0(++(Ox*Rmr+EG=S7f}x%@?!RfCH9J?L!KO;&V0nizwN*eTluA?C^0"
    "h%Q48e)V=cGTP!;#v2%<X}n2YK<?Dx7PA7GQ|uI8Sa=5_SD-1Jc;67Vw`hj~qGeExgo%0t)IMb|E4QImW4p9dUnFzw"
    "OD<YWmcf4q{tBI%OaHtQ7S=$IaSyg%7AldE2KOb=V3W=7VKw23zpr<RFfZII&btd!hpr*Pd{WTV2m1?h1#z!-H;mjZ"
    "HAMyW(MiF8x$rYx*3h$wa0-4B@4DdU_p7FFdV%&!C>RRtj<h#lFp-~nH5|~+ShG6SYBp<D#NS9f>=o!_gB>F1kjx1L"
    "?+3W0w}i~14odk3Ac2d(;4+)G<0g`kJDt)>IxRfWFh$xCMEwXIU-UZ~TI{&hcb4hx6Y``>4W4v_os=DUvcq>Y9ZcOE"
    "|5s9K4wII)R%Y_YTSd*YHNj)fX&>pH%Gq!9tU26uMxnjb7ezVeS%1;Vk`%c!^2%lCGHzy$UwQUh^r41h!7I}gci>j$"
    "!H%#c3Vd#dGmp|P13<8%f&j&nH`*(bX_PyA<c$QIuf~D;$x>(^JzgXkT(ru#y2aI-i;KQ=wDH~9o7K;hxr}rsL>*!a"
    "+JDJM#~GrS+ROiH@j<dDYX5i>(@$<KOL;ip)TWH`4$)%j_g@I^;V6cx?mXi-v`|eg#k_soB#MDbZ2E9or9Xf$&F1uG"
    "Wc>dIqOn$bX!60Gw(jk4iMrKvx6^`W-s-M|m;B6{v~>%jgH=*4pP>6&l8bJPiW%~_5>ZIrwVpde4a)s<@HJ2mKsiW<"
    "MZ6j4pdlqm$>zdq)gKq$D}Q8T_CGa?)Lkj1y|m2gRo*I+ac+61sqh(bWXQzoT_DIqOhnKUfBTlbw?&$Crr*Wi0{0|v"
    "e~U~_MViaeEWUEN@PsKDt*ztaZH|B`A(u!zrBMUO6}4)v#kZthqwHdPpRbpxKS8qPMGhk|)g`G8l#!aes<9(b&b_UH"
    "{eYkd?u7XUY#LA{5_aM^HPlbq2!tJ}^D-cMH={kU+?>)Ba9bxzGii@A=5M>SAhJK<CGiA{DF_<No6+oOE%a-q7V`PD"
    "3v^FR*_g`y$?}uOmi5*E_4?Xjo@XRG(x>jmR9n^gS6_1r@7i$G{$gmFgDdIJI?Ow>_1?AGY4hNru<-p@W55=#y=+|="
    "6m#e30IwQtfF-Y`zSAD^jd3pOrjiw@5Rx5=TNPQBOZ;V%z()<INt@BR6w1fJ<_3r(-MIg06YE8gJ{TdvjMN8Qn0RkD"
    "K(wpbSXiDswfmIO!^x$(icj%s32ITiwH`}&XuNGiq>iMaOU&^bRBlV@X@$}ekJ-5#y-`FgPE3;X$y`eu96S*!y>#vo"
    "!;_N||8Hnrc%iW?yva(K*W%6Gsb)RpfM#1wcf*w&x)+jN<ZgsIL)dncmCQ=43=wm)hM)f?CzE=&p@v^dQFeCr#*Pv^"
    "5i4~7<)k(Pkd{!Sy1^N<RbybU(!y19(jSxP(=f>}J((v0vFqjMF_&)j)j{_r)6`=zoH3vW8|slz#wE^&?m(I~W7Yu<"
    "Vre%~Zr7{b0wOr2I4Q8_>V7@>Y3W+vNN>tVK2Ht7I!Me}KajHMc4tAC^cuBBossB6b5_g)>t%0=_Q@hat4KC*_yAv("
    "82JdwRy_988X7sN@61{qYAlV#z*2L;o<Q%0YQoVZ@H#yH(1n~{S9RH&x23xWTk9_Kx|&5zJ+fsgtOOU88J~1`;=ZOa"
    "CG7Wo=Q+Gm%U!14|1uT+euatvEVUjMURi{$i?xn7QBJQOR&#WrUwNbKl^SaJ9-?YO<d0iUOr@A<_?<|Yk*c7HOs}><"
    "NQuB;x<aK@p#$L}X#?YWlZ8amZ))^r2k+n$<($&kBg7HH?0h;N%eJgcEl}t$uRLW`7&w!E(}rSIUnmnp_h)kdHJZ%!"
    "&fifoXsbBXe|(6ul|Xdan!X2k%E^s~bv&tS@#wY=6_!zhQ#va2K9vT>rA3bo3tXC`Goge71b14ntn;u9kpwv{&B^Xq"
    "_f$$z=@vp&y)@Hh`d>l_jiqI&u9&e}^U$oh>*tnXjDl5$8GIASr!qu1wKM8`Ntm47lN+raljvwo4UqsCxe8y4|N5OP"
    ";ni-)ulTqubU7zS<CM+a9qBdki-ugH`%-r1Z!aM1&tw#pkH{)$Ky-niA(#Bx%$`N5B22~DsHKb~j!n00rM0F-oLYhR"
    "oTVpIvuG`Xaly8CCyqxvFu?cWHA}Qy1(GiUmH>5_-98dKw(dqn@Nvw3_2^4?E_2xWB&1`IZl85+Z#x2g6pj!RpAf#}"
    "n)LJ>PonkFQbJ1Rzwn55_4g*sl*Gy=xsZavbZ12dSIYbQomO<Fe`C-hF`^^(&r_cIjwiXxTINP{Up|pCm$+&l45t1%"
    "a1pGgL&>3Tpy%CmJ#{EnCx2pmb<BuN_f7h-rTR8rsr@{-kI|22yi3OHcr<f9N;R6_S2Rw3P7UAkw)1u(Zg;r*Qb<DC"
    "5|<&ywR?{3J@m;yo?CB{s3ZZI0HXnbP%sSY+dbM*j=qb_+-u10MT3h}H~1p>M<#Gn5^NZ>HXcCLmqBkN2HYZIcVLdK"
    "4E|CxvhYw|giNMun@)eC=Wbm<9aUfz^X$FNIo}0g)n|KIDyOXIIOTyVi+lUuu?<}jlnR1h+<F}p!T}3ty!w%KsrVQP"
    "GsM!=qoUmU{~r+R?G?gjg!5vEbc@F_5gp7*FcnH!!F89FXrxgNM|O994r54Ffa;b(iKz6<E+ribK%b1rcY!vI6V+a)"
    "46Bd`ut4XPT51bhGF2oTO5pg4jUV?bft&>Ax7TH)Ri4sXh&=jkayvnNtw=Pq(&I^e)5MY+-pYnNR12wGW=+cfS5-D-"
    "gdqge;))|NI`^U8KGO}AcDIU!m~w$zr_Gl<WCw~P;3V_xm?pcL)+>fcu(#upwiQYBvCau9-5vc{U1PBHB`&i|t}@1s"
    "CNiPs7o(nz^P+jP?o7lkvV6d>fpPb2(9Q8nennp@+hYUyB4g-@YU3Q{Cpd;Ih4{q{LTxW1;4R(b=|)3OXgfx7b?F7_"
    "@QMfAHP_=c##j)i`g3g>lj>h5Gxv|dZU9+Lgu)CJXr7%Tu+7re$tm6yj|v!zo}m&!7dnx3<UiBqPar;`_wE%m`VP*d"
    "Lsk^HV-auWDJF#Cr43KgP#y|0eC2HNA#II?k`x2}!slg6zZ^}q_hrS1ysMeWG<EqnckbLl20?v|NZ@5qXge8L$iUfJ"
    "UwKuR2fngdDmg7E-JZx;=CjyqF6H3Ghs&*}!ip`;^)jkmK&`H+IR}xA(W<sE4v3YcIBBTLZlt0=Rk)7XbYw|J$ZZET"
    "5BcO89m;u*<c@{|9WCw_P8q#hd0wwL`Y;toY7)Q&Ay%+8Ki9o)=B#%fC(lPU0s}+!&(<Islx<?LIc9bSUky2Q5j8$`"
    "S6Iv0drz-;jB3r)wW2rfug~S1oV_UwJjqXzz@h6XTWI037$Zr2?{aPNTNCD6xMf+x+ksqGI=JNBRD&j{PwgbVzEhbO"
    "NJ*tYh@~{=($<DwrHXqUX5&(6PRPWNtPz<;TgNS~&udSZc4%f5Wlm-7DGa_XDh*XN9|H9{lsSn?<s0s#V(Q(ipN-dS"
    "H^xJ~78Q<6sn>slOQQ5w4LET((F^|!pCIcMK8w_++=a)_E$A6gm;a4R3}3L)g7c*oeH1DVokgb8y$Raf1|7`;t&3MG"
    "r22bc7tyEq+rcw3p~AdU3^O0JJ2cyA?t{CFRG^jWM>H@S*$DaSrxn9&qYSf^Rgag1*Qg`7_`6-g#_qq~(2JIs7Yv95"
    "sR>XAOZ!*;7U2U$2P?R#NBD18iTYW=<;hvs(`kWa5uG|dkfrB~Aw#Erg+cp}Q7MMMD1=5(h?+4T2IygWl>Bcu+E;Vo"
    "`@eT59k5fkem-7GqR{*g<~}TpSY#oa;psRHxuoqU6D4)2dQqU+{*_J;o(Sp}xc<iXkOY^zFU(4D$0iw22zv#^y3O(+"
    "5Zkk&m24Lh;^aa?OX`A1O+7@Jmh1(6vSr7(4}53-?@5u_5sX9-)mlu+JJp_v%40Tsr{<g{rSPvD_c2G)E^{(P3Yyq|"
    "X?C(*%?G#Kl1Gev;$tUop=;*hLfRn(O{A5HJj-3`X3fW~PYgnUnItrx1^?zp&w2wRZ&85#_%>Aq8CA~`d^m?VoiCwf"
    ">V{EB530Z1Q^zVjVV}`eORVR=5dGuoTJ%~@H<*YwxD89zeA6{y+;laX>I5d8A}euze<_E5<Mle-POf2wK4f_=C~lNw"
    "UuoZWtV+GAzC7dcsS|ND)Lb*kvF*IR2{IlRWj5Q)#5YvS1Y7RdcT!2cOlKWUy8>lYl$a><DMt~}Jq<&g<}ykP6p35R"
    "Rg;__Uf9=84q>&cAcbj7->Hm=mK>_Lg2vV-H4lNKQ8M%HniB;TMzR;&nvw(k*E6m>C%Gm*bWd3IQX(Ub*Ip@QD*aJW"
    "E~Q$8KWspJk?JyL-i*@kwdKJ2-lQ+i)<iVr`C~Ug$&udRg$firW?m|LYmhJkhNR1gJJ<dU!IoWX!+W+L@?5vfJay}+"
    "(Rrz~-ZOq(L=#dl^4ue!jaLav9z6=sPv%+97V|RPUzIB>agTmw67R_`psgv#>=lKJ&RT$h-#JP%bZ1CzmnK8Zi~w{I"
    "f6wa<QV$`dDflquTSgi)3Km4M|L*bs5Tu7mIg6>b18iC>Y`gA&2thMKCJrNM4Q=rGVK%M8+uM157;MLI2WN&^<n+m2"
    "jg&ehGD&_Vf=k<pZ!}U8B{BR}=VL9Ll|-R^Yc#EX>lvydWZ98tMN8)oR8<r-6K2v{$+?9+D$`ohjY8N?WAJ~!O=KP7"
    "seENj@_p8x4Dpd*p8@fZVlKSYuh5)9*8Y!g=>RoQcr*bN$X)h7Z)jSCk4-LhDdE-SYMB;kNQ)kkAX0SLfSBd6^M``o"
    ">XUGsUPK8{Mb=+37v(WD3oh=5!cx91=q29@G3W_~?EhozU3wh3vNS>3lk|{k5CUeA1<b;gC=ArQu7BXOtDg}@qmi_r"
    "y<`t}r>_)hRdr-dVvyOZET9)5wWgpNR1dO&+01T!+T8Pf=Ug+Rhq6iwg@=bbNi)0m-1GPzEWr1qJ_u=v3+7=H2%sRC"
    "vcvgsF8OjVB{|+_PgkjwdeV5&V6}YBE`Azgv?yb4w$*hNWTT05tbzJnzew9%IJ(ingcv2tVGWU)EolAnNFO`Zt5gXR"
    "91tqk*z-$~Rd>lg7R4q6Pn`1ZR6((8Iv&~F*NF4IG|#D<@j=9&i+MDpi&6=9*d9~eSq7FJ6kvDItjnvuzRzTg1Zl<{"
    "bnv$LzpL!{P5mnl>Fx4c5f|)Op2^g>WMigsfaBOMZRx1oLf<sb84K030c*w7ZDaLync2|jt^!;2L}+s>-8@0;lt=4;"
    "c6hS8XSc?;pLG_e;n2uz2<>=gV0Q$GefN+q_XP7V9b@EYC{DeKjMOes+5|+Sl;0BJj6;&+65O(5#_o<A{I;tP-eX>X"
    "-hM#^$M;zd@hR)O#C3U?<wW7V<JAhb#4*ST1gWWol|@uf0wq`ixi;=ppawqj<RQ-vs8)BCn)>+>5_@!o>34tFr2DB<"
    "ahor^HRYPb+CIuzbr(c4-|QUxV(l>Se57pxfIcfgJ!Td)mq#(lO`%R$RZYUf`i(&8)WaQaneIsxiUuw!=4AFApu(i&"
    "ktJg%c~#b4Fjv$U^)SMzQekb4W}ydw62%1B-7HA?*f!eBgl?9Xv2LIx#@5JFMjfLM3#!~}%Q_$%4w-_u86MFgAUc^e"
    "k!V!b;ir{7=Z3M?Si!0BqF&D2etK-Y%!rBLktBBa-!(59h1PD#5S<5E{(8D|1~rPE?=mV~&wUIvbukpe0bQw_($b~Z"
    ";-;WD+jA5ukrQo8p~giMHEfUNp0oKoqBKuct5p!CaR!qs%GtmL58J(I2hW+PF7g@WP##*fA+fQ2f3|a0#-%ori%3R$"
    "wTZ*=Y?6mM7+$Q*l1pF%p-;+UHaw8v437;^lMh^&tx1lxP*rM*pgRw|tX?2aIt~kuIc`B(nb0=X`UNmvmsTsuXTZ5P"
    "Wh0G`fHjJaK5i;MR@Q@<GLr&!@p>DU(}vZN>&tG340tt%eb%y9CWCqr(k0)-hn`elRTzP=vN)o02l7~NWb?D?I>@L`"
    ";fqL9gw5rG<X3`0uttB0buiLPKpska(Wx-`!d~VNE2*ODC_zXs_ACMab+JpQrkta01wo)!(pECg`{tcHg1d|y)^@n!"
    "Sa~J@Nj{)3YT4-pr|!L%C`S2D1i~<A*92gbluV0CdZxK(0dt9NmjF=qqlvC-ReU+Pu@X|ZcpxGS1L?Vn=i-_A%N2zX"
    "E7ML2L9j9r=>>=-@{_7~>Xn)pYWomXl5u`TAFJXf|FvPjBU5M<D<ODYHJ^+iu2N<KF06vD|6PhdTU(9`nSrF$XA@5O"
    "84!!}h+(ydOHGP9EV2c3D;n|BaS8D#aqK&zDtb@+R$<in7zSB4?LrlWc)Y6NLl{0~d$iA=x(56rY8zzNWg|_b>k3Lc"
    "m3~eV>?H%u4>{3*5)2h(8bD17_}&puZ^wri$pBkt*ZpGF=MDhD{(F-=Ho?4|#C~58pi_d>8d;w+8!lRlQ?WM}X687H"
    "EPA1cNE#casxf1~U<5L#e{4Ue0b#L{Ci8<VdGtD-@#oM@I<P~m+1V%x>+tCItv1#|eHe-Eg2x4=BRVM@9Tu#gtW)3S"
    "X8Ampzv@nF{<3%UY}UW2`3-ueB(~FoG1&u}v_mH-j(48yv7O}mcl!N1|9uxbOLKP@)|xAGMDc)VxoAI)h9MYD#*>*D"
    "*t6tM>`NUhMc}T>iNjFB(q8y?ql)w&uC<bjtJ0;;*spQBkR);0sr9-Wrc4EEe>oBFWC|e|I(>axaB;6Tbwk%0{k%NY"
    "rgf85Y83^L!@1Bvt1#}Z4p52tRsNi%1LC|$oR+9QEL23sNkN_=C$p5DOK_s5NCzS!3{1OWMv#QVP*i<uYJ&f;QL+Bn"
    "hUcrdajPpmL`8vSf#{+Z{S2+2U983PkBRcZOWkZ{NgJtmA(bVrM{Z|{5+8e}^5}d*kmTp0E{PdQd=`_O+rHM3tR4;6"
    "OsC1f75?cd8M@Bg78$L}t^8jPg}p=KlnlAxHS{-yF5Z%LgwK`g-IwXANSA2cIMP7Q_y7OBifrP0s=)N#L=(cNz3RsH"
    "%4n>0YA0@-Xu=4*`T7LbMZ{}D-%sNhGzv5IVmAFIQBPJrc9B)4zoW)eYYR(&73KN8c`zi`jj~4~V=Y&esN!gXSsRIg"
    "+LWfyfMl}`8c>f#qa1*lc3h6OBnZ?KI1=s5PK1AFs<)0l#L+ZER4Y#{c%YNMs3gNY>xIV3_TH>1$1JTbyl72P5xf80"
    "L#z`=*+<sBQ-gG?QYP4@P7=Vwf>~Ez2qu+E_2IENl=k>e+FglFH%~d!)Y4nH=FLSzbRN}EFUhM(F4wKEr;6>LvrIO="
    "LW!JFmHa&vJ`(Aaa1MDUuP5zVfk`CNrd6#gu+Y!w7ifhWzDJkflz~Bp@F<=d(hS^J-V*nT65&>Aixn*JDej1Wvk}*e"
    "fzSz=_)>+O_Ehntrd4nhlK{-H#emcWKL$}|c6x}zDy;f#CiVtGNqZDpRlEs@qU7R`=I22FFF|qiBzotwC!Ub{t&#>n"
    "#B^G8iln0PxBXT2QQH}SC;s3jw<(pd3O%M`gJcQ{U$}%?m9)}!q!mGOoTyUyMiHW_M!!=8Smg>q#{R#eCOvsaDMu+r"
    "h=}QfCtlk@)x&tE>A}GaTA7TpyMv@@&uM&NPTNS*^z2$H8_u<e=>`J=73R!Skbu-8n9oCNDs|W?V&4SN6~UL{{lRs8"
    "DruO&6j<zs@L?nvt9Xfhp4SyPx+o%0au)Oir4VQQQgVX4g$_wZ8*N4VqOu>4a={HBOh-U~)a6*dkPy?N+py0Jsnu1b"
    "LA3>3K?yd%MwQ`E40&I6guRuG_O~BR(nJ)AM<pT*69r9=rKfh+*!fh=q>`IUQ{7Ftb61YG6LB{TUb`35Q&PVdNuMFC"
    "a|D^d)uG42d!R>i1RY@Oi#)t;RW(rD+i)T$W^wdJ2WG?&sP<}KO6#0?j|V7)?V-}>m&Ot9bmrBRqwzx98N8g>5xcx4"
    "vzqllk6Hme72Ua?i@|0tJ>A)NP<&K+ZQ27JVIy_5az!=$pWu+DdPMb-oVoMZ=$k?KU2pbev0J{HOnp|rQ~Yr^?r3t)"
    "IF`67w%|G}RRXE~M!_GkW|}O8t6l8$;?|aM*U<!F^7&Mp%$HC}0}zZ}QUb@`%D;Vywj*Y=eDy`iNVTPf+~<R|XMa|4"
    "p^iGa@csF_=serU2w`=it&%%^KJloF7a@(<0EK4s4b%g|>BI=55&>JK;)IXcQg0M-WHmzh+*l>Xnio1$MiDel65Sa^"
    "wRsA;x;J-uo3^$DA8css@Ja5fOLne<eBn~h7kC-S|AS6AU8v{K62O-nMc}{>83pOJg;md=IMO6kaDno>BV&_%Iccv1"
    "2oJGqE;JPLx?8iA+j_mobl@@JcJM*P_2dvbz+8_qNv!5)dkm!9gitjlHSaHqi}<*M3Fc?*3KJJCGHOJj|GsEE;!HJ?"
    "od=}$uPSNq?&oINq4e6Enzrs1|2$l#s#5%dYA@teBWnm!2s?F=>j&6b%Cv;ri_n1Hw101*tlmhJzd#I+bZccgvR-0&"
    "HfWoeT2-6K_<GSf8+kvy$W3uFn*x{QV9EX+K_H1PVCt#v%y-*`gTu);N<_yD%fp~VSNbc3hh8nVUGj6z=xOZ5!$UC~"
    "{AwfkOR%mAc1kD-)Qt+JRzs_SataCK*rr97^61TuwfOQQ*jL_`SjU5eVXWDaq>_u$Nu<y$5Ql?(ks)_;<&T&6tV;TX"
    "p^18&hI|F+r$ak@xZe~0m#)NfuE4j>y)aSTRCu|PUhR?HbZ`=%tO|-@#ZihMjjQDA$YwTB6_Yy(Qst5+Sz*Nt2KBdf"
    "6fh&gTe9&v%#FJ(YV<qb<;Rj|!;va!GTD~auV_;D#`cX%m5p+HjtPBFsO1i1vK?D<U)Y|J?}e(B6ZI3pj}t+Add2Zz"
    "8FKh&4U)Nh4svw|AIQjxc!bCCj@+<{ubGg`DxM3{ahdT@22V9rRlW12%`DIomU*R1k?EpEEy{(^cvMls9mZV`+5s0;"
    "ND8Bj;MofhwUE=A^j0)c+)4zY6aIS~-$CqyqG6V(#T*4lbo`A7jkI(Jsn~x&n>GNUlmMsjfc5~b6>-;eEwp$r(vWUX"
    "F3ld8yb`vme11JP!|NbgH~05}aEIpk3CCsKS^Zr_cj{1*dZT|RLXm)s;0UAw^R>MoCEY0mRr257CkL;{BYnBw-ly(("
    "pQSQCy<21bw5=<@8m8WbA_X>@B*5(wzw3U<y;arHtWIFdl%;WZ{QC#dco@yu%7s$Qr-jo%7L1Er)DhD^=V@OEkbZD3"
    "3DpitWad)Rdf#w^`V#P-s5|y-V1o02h5kYfENoa9SgwHc^nJO9EnzCzOCVT<jVr+@dWpz!w%?YiusZ={3F-0)*or&I"
    "T^Ow5FSVudROn$U1QFrvX6nxp+eH3254zM;u_ckZhX9D`5verZEZZEGd-MA`DaD_o0a3fb(n~Am1W7Zw$kE!lzXl;Z"
    "Lbj*zauhmm;|N>sG0uZ)tq9<t&LEHyHKp|}goC+@4}*ChSRIhgRv%SiU3N1qnmwArGUq;xSRc8-JhJ$beA;dLfzE!9"
    "qWk97jj(82^qJAD2%1dc4h^>G23s`DT>$0HS!}6C_4jl|7H7!5c|Gr5ga?S0n;mG?wpL#(eqMC%upFdsE#|KR|9=Rt"
    ";y`w8*=~!TQQN|~w4%Cm_#(Me&}BJQ=z&KflV9WfS~%QA8T)AY6AUPG`mz2H$9ol90(6#W)Oa?UQBF}1ZW4pcEC)qA"
    "Z*W9DDBR}ELr35b?jG0kjSI_6A00m+vwC&Wa<M$4AC$y6vH8eMjh@w~bZd3;yI|cTm&VB(g^|)6)}xdOR0magjFi01"
    "8iS2le+bt9p6s6P5;87SL~1B=>;P7TS$_7q>uym-Qa?ZIR1>Wp4DXRWYahzEOIOOAQu1dS*=2?P!eFz{`JTO_K@Qcw"
    "G3gay|5&(wP?>;6YAki66asfPM^h}_!E8YjB8GU3E5x{<KvN(5^l*dQws@Fc)zz*!km_Z#3GZ?CV958WSIY_F23sPs"
    "Okad?qvh14k@dy4v_6AyGZWHR4??V2?H|a*O5IKw+<s;Qjnp21lyQSxSjY5KZc%ETm(`3W64Wdj-Q<v$LJ&+pqoXN}"
    "RvX{yvynJ+<;hc+R4Yu2VKX<8orNPp#K7dXE6V-O>)(w!=H3qZ*#zDEp4rxAO_T={3YR2OfCRoSe+*J^l{Z3hJIqo3"
    "iayiIu7LF15uN*xrUBu2ZgUInVsWW6ghDx&E*UHimWA3Ei(8$p=K(e+Yb);lE3u;Cbl~viF(ak*3gy-p6axbWktef^"
    "B6At&lxlVVV-Bo5mcKQvN~vT)l@RHZs^oycf_AJ@5K88nU?Cz3u~eWgZ`%T)3@2M4pmAn3<N8C$V^IXT-5|_|wY(D9"
    "Y{1?j{Lz=d3UI$vW@d@$t#C({f?qAEgA`sV0h5p0Q%hLp6~5|$u)ZxQw~f{O$aJVBacxeEGs?$YPEO;eOx3A>Bh#RX"
    "qY*t=gK1xtDsUOXeomUoDmleL>(?GwJVKFQ2JB+tlr_1DR3P^!F-kyLY=I`?FW};3PNZzYHO-DlHfVpZW4lM737|c;"
    "y`0E9o!I(BVCT!}K7&xkk!+>}bG2C0H+6d?ZaWd(dRe9}7H_Qx&ycvq?K2>e0*iwJEGd@;3wt7?3?FfpmA%#SCUY%$"
    "l8hEGcz1gLHdKveF%JA8PLwOwUI^RkiN+(3D{fgkxxhmmY?o%{YJ{Tao=XqOB#V_N)+$}A2cLMr|EJz`6{Jpb>x<q^"
    "bHSA~R6w8rb*2D?gRdczN4*Cb&1D*<;2cTjZO=rU&(MTN*&&)Zr=*1<wK_|Dw4FReNk2zomI{8*T>E!``MQj#vHHO+"
    "R9Y<10){Q1zN86d$(zU-(^HWVcZ_Mdj04~vazQVH>lVSqU6Xm_Mwaas&7Rm=b*yD6wdl4}a?t1+d{|Gk{I$0|s8@&-"
    "l(<9gvQ&{?hKFL1=MLc$*JjK43r#Jyu!l_AdOq5^qVZWr+Fm$rmW$qsjJ52c?GrW^_6E`12{%AmXywl(Mpm1B^g+Gj"
    "HV<EDgnKUf1<Nt*s<!kDzHK|G0}8A7V*!kXsf?9;@)b<02`xRfdWE`I&H_zzn{6WB(iL%kBTEZe)OWP4|87G=T^VS@"
    "iJZ^4z}HF1^@QqAZiG9nIRmUYkd+E?_QCBWdbpg411ju{1OyJ;9c?6&H?YNiaY5D_-FS_4>;%xt=KFHgl`Tu!J;{l~"
    "#|Aja!f%-L3D%0)K_OBFBc6ycwj=QKb+>A4CRI`3Iy>It)M%A@#u(9)EZc&O1>7XAptNVAw$+C|p-xYxt|NJO<g(Vs"
    "pFZQ`l?{ItA2LxcE8}f1sB0`;TpIa~vD-4!S}sdA8}9D8fTV*<2>CP;*>Rulcb?hACRRzYQclQb-|5hfZmk=FC$`d{"
    "BwJ-qgZ5UWM)UOB0GUGO6+|N8uc}y*YBs9=&is8>61Fe=X`60_dw2apEhrBVb_omSCq?kaRVzhCS?^NWFSDKY!oH1f"
    "rBC1e>#V8dzb8_Hvcxn+q&H(#cC>dgB#0~DCJM;ON4}b@3RSu132US+8NS%|SCvRywqMk(ho{ENzeIJb6|v}~2ny(h"
    "wZs-fFB2ph3&~n$>Ux_KGT6{`eLt}kD-ZooZ__**RS&`&0KK%iR|UQJubSmZc~OeStrzOqbVRM*ZNfbzyfshbp9HFA"
    ")VKL0a^C2OOQ%VO3WQ|571I!QFfT3QUP&Vq@Dt)G$I#_UGe?^Zy;WC7W?ac2<2ed<EhiC{`BFS`^qobw-rtFp!}pt8"
    "T_JOV846=?eY5j=X|YdUFv#%3xR*=Gw$DHAqHMYtpx(nC49P|qKrW|Td=368NC+^OyW_vo(<W;9Iy4w<8=9}XSIyLe"
    "Fk7^KTWbwQiY{%zVL(v^pydL_Sp>h^#Tj`tgv&(MIrent1CsJ{HjNbTY71IahUKZU#?1o`0_|VHOfdL8*hF7>f<u>;"
    "9)_sjnnu!T^K)C$nOGDcQF{r36=JYqe4xT|;p&+ME(*o4%SR9{#vA`hT0P-HToO}|0t^KuN?~N2;rS8c+(p)6E?K^p"
    "SRI)#CEheTvf_w%p2vd}|KEp7E3sN-_JJta=v>{`-J_vH;tifCOwXh}2^6I;SrDSenRKtJBUiQMtP6#=Q3R~LWO|(}"
    "#Jg-A@yztaLwl@P9=tU?QucA_-xA77>^XeF&I5eq)@$!v;R<)87%<+uTMQ`BfdyM_(w>Q$@u{wTp#W&kfLzjX&EVEd"
    "32KpBH`_s|g9BAb;*r4OXaN7gT-DmAgZfwr8RpvK2X=gh@J3zBJ=(i(`5CY;B~rsp9*q~MKd8$+okpVfMC&9j!oZR%"
    "f}y!Pj9PN)(XWjKl84qtG!)Nd=(@Xmr}B$pvM2`TvC(K#^hYRnjG$Lj?ci=%o5HJCx&i1d-O^&NPg!YF*`{QggTX@G"
    "VE$_M^3v)m(bEA6rq@g@^!{;|nAXnrsvKfrNo5L;yR-a}f6V&ZGG=LPHmvd*Z99-bq*~;Zlh*IL!}~%2zU(Nvh+li6"
    "W>uUU9;5|56sB=;KU8CFB&JU?*xn+W+e}9`&f`;69z3nTq%pGGc6Sgk;ZQLia)Fa6yQ(H#OCGYiTgBC(IA3|}6(^Eg"
    "D_4~K;7VN0v5AjVpP1r+zuw^|Q{x~ADwaZ9?L@!(mLt{efzQ^}2&##RrJtPpjIVwjkP^A~Jdsb*w?{&T_*n*NEzhw^"
    "J-bqVcB%O6k&SS5H7AL5Mv%JaLr@xJ>r8`g&sr!FcjuqIp;Kjho^FI_vz7cq+f&h@F^C&jWZo@FN(>Tg+|PZW8;&_P"
    "9kWvD`lDHqe<P3t{27%hjerVt5U`7cwPIo8n@ZhDaMwS?s=yE{_(jx7SmlHK1p2Mp74mWYbg%8XsW|wbdJg>w<*ti?"
    "GuK9d)ar?Btb9pi01}2xxcCF%#y^|x8;tHm(}dr5r}Tk`_=O7O`U`Hy{LyD%v3yQ7b1P;O0HzRE8bo!_Gr*;rx}keY"
    "u@()CkUecH&o&eG2rcVX?&w2VQLatYWj7CZ+#I-r$)Fy|U=fDg{TrntE4-_Lz`|Ap(h#zdlmBLS=LLxI&?axq;V$k!"
    "g*JMK9*bro(?F68NgX0m;xr2!IcQBLo!Mzd>F(NW0W}0a-^ZeWb`QyL#HDYi_5jG=7gxH^oK$8DaJj45J$re1l>qZE"
    "n#^-hHII*EaH<qafm&LeByDuMl}NjRJI6}BQnfrJwyZJm1dSyO9#(Qy;nNcVnZfVltu5s%>Bz!X8fe-ffry_4Igd8)"
    "X{ExXd8dcsm)LmUJ&@S>N=H08%bwvwJsN6##Z6Opcyf{qV6f7*ZIKQQ?sO@FG>v*rg;S0p@0gDzny7BE5lmvdWujvU"
    "Kr-D#{7rT2Zx6i0FMaKs+^DUlYUa%>AsVjc&F*$;<95o{#6xgPqbH?wGlQAB;+1@B1P5=L3kpmU>i-bMk<`!KM4b0A"
    "Gux_t)YO|O>8DwNsu7;szBgbapT%%)JNS1%Q9OLs#yS!yo`G!9%G>#e$I&|AgobbjC4S>_lA1bECvV3YiXtHztDq5u"
    "vigEt@MoYB1<dX9VwM6=JeT2aKJMZAnlzN`J-g~5DM8IL)?cg+vnqlSQT#%pGUYKN(HXjPr90IZyfT1^cIdphCV(zd"
    "t0Cy>g)q*+Q~?=df8{Hy3+9I7Hn3pEf&-CAv&Wk;!y!AhCs6DP)jQcNKZ|k%nqQR!x3UXLnUc5J2+WgpMNkXDVXn(G"
    "56#`4%oTCh&pHO~*;g4y3iIH`gFK?Cp){QLQU!km@=e*kg_CAABQnhy^eYJPm|Tg9(LZX-6^2J88Z;135(pgye=nv%"
    "tEdSe?@#=bmS162<X7d!mO3D*w90`I4EiOwsuna;aamH!;AlF)Na~tf^&ZyP4*tdDm-P!*OZ*qXuB?EhBRcbpMJ@nl"
    ")G&5i=Hn)Eb^nR<T<L;TQi{0>@H3OY)5Ihna<+z|-{IlC$;@7uaOP5lNX&yy-%x=O$cBb%^=K7Ne9cvm&}CLv;%?gg"
    "khgsPXHJuSRCQ^e0+@)M+N_k;6x}5#wEpU{#Bx-mPX$+YFJ^h-4~ft-VSJ+$WuRBHTlpf`R4P=v8&8pzFHBL$IvR4y"
    "n2*Ln0oyugXZ}sKezwPJWj!YJz0i1~;%+qYI#Y@rSH5>0Q_g2Iqi%=|*Qkn>(@~qE%h^OLL~GkqCtPv}M_$2Q6Z<G$"
    "9!Pmzu$4b_i|kZqr?l!PRale@3MzDvzV2la=hEi|d+;1evyV&rgT%xOcXNht4*sjgjxC8)RjUe3JKm~YJCi5kva?YT"
    "<@&ee@Ff+EA#FA}&CrL?l+>bwH#jR!y(TbCW0gMF+L7qTEj&K?saA4qad}|Go7x`2&8lj!6k2x)cI{avHfWn_pIeG-"
    "s_OKlHggvdZ5gTIapp!b8^HaHZ7dxhsBopLOq4`iMt}iPEF?gF^<I3uM5+`G`vyOAt>GRT+nSdIWH}!dm{qz6o$hK_"
    "TWncZ4F!6$?v)_8h+`F614ua9gZs!=Y$|EuLKetWwp?y-sS5ZWPW?PEz~mR*IZX4!-sj59Ia3!incytF9J~$IymnmP"
    "|7UToTeY8~Mis-XW%Fz+c8j<#6NfU_d_5Wa&$!T}YcYKhp~_yof)pmD4AVoAPp`wHXqPZ;HD6M6((9VEAL@I`&i&s~"
    "EHe!Jw?zMMwz?dB?-lC>DH)I(9f%Q0soW1-m2S0oqBjt&3|`%>NHMBny@MrgyI~?b;ZYCbN62#-<aFMsKzaAG7ukmZ"
    ">h=P9ke(A7Hs`wNPvnP`#+n&}uT<PGwVp7>pQ*-8JJH$UjR`mn{>M9)ywNd3jw$9VN7V@_NA*V(xhQqPg9hE(mFK70"
    "eJ)v`70rq0(om?YhdEKVa+dE-Hm~MoW2H`(iqh>5Cx4_K6IWUb1;?yuE)u#Mw(H%u&Y7$K8GcK2XJlATWSuqCMFJ;*"
    "&@5D?r0X)9Te$MDJ&|YKXRWfznZwqw56g>*{M9d2iC8rwXT;1E_Cf=@X}TzBqEV~g2`wpqBLWb4p&}w}eZ^3q<JGtW"
    "P-O29Cc!835&KI~>DEa4ld3RyV%_Q>{K7c5IDT?U*2}S|3PLWG<7q223*z-%@ooEVn4Sgu!`z~s{SvR7g6Tg=si*iM"
    "{eg5b>Pg)>Vne1>;@|Vk0BlW;RAR2oOtirhiU(d%b!T=@)o<xer{mIjvJRv1>SDKADLpEJOjSiG0)Kv(?5oVA8`ah8"
    "%(<*R6yQVQKG`$eP0CvW1SS#nIIS$y596gUfIS|ACYk$oGzI$jREr&7Cd@agy__JQP7aur4V)gr%egJ~0(^-Z?|?<-"
    "*UcOd&Ke{+>qTAJE8#7i511=UDYeQTPU<Tx*eS;5T`?;fq;1aLHJ@nNA(h#7o^^u><4zvP2Al=A%v#W5Oo%@zX4gco"
    "8~%p-`h7d~o^zPg3*5i9W?bQCgb`Gh?t*Pb2kxcIuFzim<W;+u5c7zqC^<6G)f2!VR*|>D^1^M;uUVr;(#%ac(gof="
    "U1*~W89QIIs|@9AmyWoChRQlS%iWukUcB{+0nxY&f_j}x8oZwjHJLfv$Tn;)x=2htAQ02;kRAUc6sDU6hCh0Fk$!ZD"
    "ra`8}ZFiL*^$O}qM%UOy_PsOy>hAxkMKXs!Se9n?L#)eE2te&j=Y9<Sn;BMavDoMw*-g}v5N4G^BV0{gkf+)OUrTkL"
    "2fsX|DtR$7Co$=*sp8NbVEd0&j|*l~I=Mh3Rh)}QeLnjUg~ub9<e~@UN<XBrDNeZ`9?bnr^ntEyLb<q#egs4qagyj5"
    "LRQ_!oj;hlYp5+OX$xZb#nd3o3M|2#LW$RrY5l2N+C>M({|lx8azCNHdj$QMWf~nabeMso_8{3B;SQ>|d0ZUdk;|QH"
    ">KWZ}=KE>0bTD%fA$q`_qcA@ZVT;$2thqBTsC$YugS_`m46CPXa}6rh7B_0?gvCXg{z#`&`=T}Tiw-4w-*|B};TDOK"
    "o5@b(V!xB@i~K?~sMP3m;69lD2^K)6R(9?@hEKWKW?HXV+&$e>p@6bLSRyL-e1z5*ShK%#i^LpKPykCw`VXOtnKVg="
    "O+~yos1Pya!xJt3ydq-EWdOk24;yiTBCdAK&=O!#OPlGZbHOX8dtG!T6upIv*$4H5RTUKAw4}Ljs=E|EEM|)X4>(Ef"
    "pf4LU6iQlibMepD97jhcWOo$_I}p?{DV$tQ09=qRo;b)t&raw+z|`Hp6G8v0nutNoKsqka$CkqjkK}wIssUh4B>Fk|"
    "`!D<#Nl)9AXBrz{fP=GVEA>Z7<Md%c$`u4$%VxE>kkFX8(h02yoJ5%oT=95LnF=QUt6Nl%SXPh9uY=@BosxO#r-y%Q"
    "K2QQy6N|8UisdPdO21e6n677^6Qp-jA(O{#;0d616&LX6ijE(H@VP|rLg!neGi<ftFcP@LN%p$jZzAS`pW|dNq5+Ag"
    "CnXmPq^6Im>hleyl9HZHfI@$0=6D{il_oS?gD1fNzY<XPe@{I2I-V#WolDUe0~l#-s<dj|QKy`kFXv{qR)fQBmwPOa"
    "M|#azdy>-c8A+nM#`}Ybdup1&4bKJB`FU;PX6Y^LUg>`ilS~zBS?k-Bw^iBDq;v@fw1!eXaq@IteY%*^ycFPd<(+Pc"
    "Gd(@TBzN9w+I&e`59LNPXVqaKVPLDhIJ?v4#f2|Z(8R6d@$FQ2+dL-jMeuvT2lc=mJzM~w+t8pVsabg8V~&%n1m;no"
    "qW%*$^eMSMx)9Dbjlkwy07IbXVo&=1%wEhJ<;gsjV7_2DnB@x;r|KWGmw%tMb8-+L3-|-eEXjMh7(u58z&nm--tjO}"
    "yha5acn0!-r3R+VVe)g^qT-(YYux@xV^=WAs}Qk#m{HOL(BIN8we@)0`-Um{y-EY?>9(gVg&)Pb`YtcE>TSKmknkOw"
    "47UxrC_<vJVp)|$(#!j>NxgNn%W}F_I<O_%p#u5;?Y$UU4WlZJ-vq|-jMh1I;_S;*s<Vp2famh$HmHa|Qk%<r(K9Ci"
    "z&xr4nU=(H)WF0tY{d*RJ}kFT)LhVo!BB{bcWw#(K#_A0l+a-!o+|ykjOo@tkw+Ef1tNL5AoN+^aHtdii_*jk#r@~g"
    "#+}~(#axoyDmj@L+Bdsc1&L8wNQ!F4!%%s*2*LJ_%rynTfb9e<sn_^ZpcgC0byx7@0T{7-6nS+pBC3`D-`e59<?=m+"
    "@7c&DJP_k9UW5o*k|rtb5*O*~;6L04O)=H&V@CE|@I?@2s)Re^%<dtJ6fy@it=dA;4MDC$Z3}Ev;JPJ7XGZ&CR!6}#"
    "#4&cV!@`~PC5t}d_nDr1@Tg3}{g>hC#3_lobuT!7eOrUQgp{hpF~DP`nnci2oLW@(*(C#N3@Ec*U?K&uZQ!NZ-|1CA"
    "*8YfOZ@bh6@M~$_$DT|z5o`Dt5l+3|SV|aQ7nF!AS+ydZfIK+v{|#%ABKZ3t&YsQ8Ce8_ql=&+Z8y7-gg$KSbwCfY^"
    "(Cal_RrKTgS7@i?>W_DUgM9Re&2jIxKAIL@{?U)$W_;il2>zBr<@Z8W`Ryihb;c)|QT{&?vc)D!6s!IOLr=xcHLn<C"
    "n0ua(@9<X$C@CSa0pLTTow+GDS29(WocqXDDOvTvSBzR@j=Uv61Vp2<&ZDdKiUft`3uv0t?x&HRiLJGXXg2{Am-2u0"
    "kDj!J#FArif6awqrKWyLL{8?8lRHJ3p3b%uRXcj#-om58lkBbKgO}QB7yB<`C6X5X;j60sxhJWenI&C0Rx64wc<c5^"
    "XC&q&anNOl*ng;vT0jHQro^SZ5w}{g!303Uu5ZPGPR6Th7`n)wpS2xkn7ys)&i0t>NOKT>SM(H}R@j1;S&bhFpgSV="
    "MVcxcd##^~$^^dYxv-cJy7FiOLceJxp_Jl$6E=Bf2XAy(f->nL=j%M8&l$i<X3Noq{q2#mL@viHM8+~bVmabigv^Ej"
    "{#}Iq!&^+j<-_`tqYD0cCAkgmG0N6E(L=U@;uERJ5q)#I;CCYG*VBFmzl+v%*}Tsn+H3ySkE(U%{<u?s#!%)wgk<b-"
    "vwo0%f6mIp><9^r?Ds`>;)MW(Cg*!Rbxhsvbo<?rxDfmhN2jZF5g<~fAO_h?XPCLGkD-;DE*y=7LQB&SK%`liqV3wg"
    "rP1@1O|mUT<x7s#`_e>Qg5SqB3C$;@En;>ES5k762zdRSur?>IfAnZDf@syr@RI<Eps=;`5}tNw$J1$o?wlmaIoF92"
    "04VYFNwt?J(}VybTnmTqIIs9QRtRSL=w)c+y{#_vbIW)!x-sVu8M_6rHFptcwm<nfj@9VRl~KXhbftPo4P=!fv6ZT1"
    "QXMqE#E85RwHp4J)SXJISw9ddjuErLpHaAsEDV!w?b>GPO{N1VvLCC34(!8vPF8EX+Aw#1tUU@EL5GYnbFjKq8N(P2"
    "u4J%EsMY7t((zS*mmKRO8Wd_bMxazo4l8VomJ`0nOo|Z+_FC?%SsPTHaJQyLlhjga>=XJ&zD{?WnQac{*yk2rDWhhQ"
    "#SFG~i|TJS?A2Ubel(~m{~#C)miCkkUr0Pif~+^5q)4~@fAjX0PpA|jl5+<?ZP-~u60~_RCP7d2{684R#l%A`5`Oe4"
    "&l0}nzV)9T5)Zu6CS9~nsL*=^3rAIxpM)W|39qdPCIwvw!w_(s^AUn%@6=Ey9X#1l5w8PT%Q8uB``LMChwnwFIvW@G"
    "bRjvTQ-eJiU3zR_ubs|YLV)-QygMP~nW)H6w6lgU7OB>}8OeENlegN#LX&q(=q2o<dC(io{;6>(k1Lc0rhstCppwMb"
    "?_5HxVk643v%8Ge;Fdw+;=Q-2Od9unMyjfip$@F&U>!-0*@DqJS<kpQ7|Rb`8g8^s|6B?}$c2F}yLgqZ)C`L_);GFa"
    "Ij30YD#a>E6uYw2Ko!Z#o6>(5Bu*C*2l&{{hLj5@-nhsM;<dNKpdWOcdkSy#rT!<C3Sh&g5HoMzDVNTlG6t7%M(L|d"
    "MM+T<q>QKWACsXY-}BC+Y+dv-fx?{%9n}!mb$9ai715%KpG%fR$BZ(p3#uar1%fLPI0fcNj5B5+U!FLHNS;aEtwF_Z"
    "vZhdJA_-6U&^X8<`EXi&n{DRS+#3-a9)ucr1(g8dzO2RI+qC|fRteO8wyZ1*(<0hJv`(J}gva^Gs8(T+fo4?ewl>eF"
    "ZY2{I_bQ?hL0mF3pn{SEz0<*Uc?*<qYp?I(0qO9a&Gud5gI>$GQ#ojVWFUSu-d}0cnvOaZrRXrmBG$xFnnGXh@gX|>"
    "NU>XYe(}1H?AFWw_pn{7?`=yv)l`DQEJ(cu*_T|HZypt7@_QmMc7t*LxE}-ebR^B#GOi6S*SKj4QwVQmqc?X{U6Nj&"
    "=12BdTzrHTrMB^s?shG^kOr~SZDzOz!jPpiv+6}i48FhL+QwN1mwuKBasN~s#T@ZVgEZrqxgx|bOpaZYq{0e`;fr0N"
    "`YV(I*-}mY&2B;OdLurLPu|chdR7mBKL#P!xQpUH1|qok*7w!{AldHeci`53HmJuPj)g)Qj6`ythyfl7$ej{|B%f49"
    "uS7FkgKzF-1AP@FT1@G{8@gLMBo+D>m5&k~<4~qCQGIyvyJ<>>U$%uz>|0APx&eqM>;?yw`-F#9cx|cbBhrx7%i)MU"
    "k^9*@S`=-O-fW40FCXb;aWUVfwP?+a;bWu<yXyBku2$W3#*5I0LJ0@Vp0-MO(X>!^%UYB5rfU_`l+fj7<jE^|L*9n("
    "cvN%2H>wK7=1K0VYE6jt$OkF7^ywkBYK6;4dS^|+#TKi0zrbDuT0~J6tr%@wmGpaqmbk+zvytgSF<?M?;sbpY#v<tK"
    "0@4fx%gP!-%!kpo8Kz1MVO<SoHs=}6G7A-Y)7MHW3n(69a15&s5$5M6TSoYWrBu9t;UtEwfM7vMs#VI~FYM2^D(A3U"
    "a45Z2X!CNV#QBk4Dl0%;JnKkNrmoeNJ4Db+Ou3WMc={iNvR0|V=1J>~X)v6l-wgO{NWzqcy_$5yO*=5dd$YcELi0e3"
    "<V2vpCAMKbe|opW?%RCfL0q+a!LEQ7cXTfI2w{5rzc61bI9c4^fJQ5i#x$r<H|V$wO3pU;SjsW$>Xv7^;8aW;n@F5k"
    "qVH-ED`HM_wxzYz;--WS!PZ-enGwzSssYxGH$Gzb>D+%leFozgH8)@$KQ@tSbU!hMo~7U5a#(7_Ow_kAafW#1kll*u"
    "U7|V;cZQ|^K6Ev?0HcRrF#}2H-MZDL98kqu&3n`-$Z%$G#AbfFRe%nEIVEa{O``4Gno4>JlEM@nO6%KyM+VMT<K7j|"
    "mzvG8zGu4PxGoWGlwcBU?zO?|a_J*f!j?Tr3w)3~N+<=IJYNM&S7-xEQ3gp_j4Mx+w4Jl)FWkSl5Z_qClH~BIGR5<m"
    "zUnb;XLoG-@wx$EUFB^1nX}a)FVGtmm9dFr>6_F@7Q|<vt!Qr|rDQ;*p_a?j+}`<d!yig}N^qQjh;Qf-YXYtdhDHK>"
    "5<d5Y$-ds|q+fHaM{GfD=AL|O!VrKU-=sv@=Zo}Qckpc&#fVfy-OdiA+Fng)_K*(zQ_#9@2g<68g54@HjKzVN;u2rz"
    "=(_CHVNEnR{AZR<59Xi}A=+->Ahe!26KUD$FtireM-0|YYg(AgJ@0k$(k>u%J!hlILWEqfe7N1r@eKkTPuhc{e@ml-"
    "%9N6sDVb>kZlgU481gGQBpqy)YEDZeq>9zv8Tl3M`C6}D+MpA|G9T&8tfcBy^khaw5XeEa5P&B)?3L42c-Bp%e3pYZ"
    "3T+BnaM+lSm|;=6WcLVmPXy4aNQ;i74*--90Us9Kg83Uw2QS<#@|dO`mkzG*=t}CuouM-nmX!iBh*`XH32YU^T4j1l"
    "sN>z80_Y5};TE%vUcbaM58Ip|GNDL{)a5)?OLPCB+?iZm`AwGyk=5oB7nt)@vv<wb=MiE*-YU6Th1s?u<(7X2Gq@#<"
    "xT+S8KdSSIo(%|OnJc(e!_F<p!vbP#m%6nRHeL_{y7r{7cjYU!N>AIW@QY%L796EuG8b79PGEm)T*<xg#OHAIRR%!O"
    "dQmwGHBAWfyk*DkLc<;P#R?C!DS(LR_K9M$0=fD@{Z%N%SL~}cNL&>v$)EbWew?kVAtRTXV>yUXsj7=&7FAXYo28Jv"
    "{X&}gnukxs<dG(wC|kPVoZ!>F!X0#8pbo1nAw+Eq2ZA;OI{8%A6;^b|a0}V}xRIf`%>b~7=VV>~8rGSO4?pg7xRSC7"
    "PX#={D_LvsS;7n4)Qa+R@XLLYUCG5)Z1S{<>8UWwK;aVyJ{pQ;-Gm1bA@8Gayfp|+IU>5qOauBM(z5{DTd-T+66n)r"
    "1po*;L1faykg%dko}|bG1k6{dHwyODS8qd1PO?dnkjTDPw!;SzR(GYOTM<;W?up?8SkU5=KW?{=JfP$;n$*K9^M%^0"
    "X}dj1y$==GU=x)-Sj7Y`eo3J?PxNvn2V~5&VKehjCFb*rd!^qhRy)=J6;Jec#p*cB4%BE_PZiFDovan4Or(ASaDC>Y"
    "q|D$7Y=Ozs*Yd0z#oG#eQ()vI-jkYrm4aR7+g}Mbu0`Q60S%jsZ9(GcM9Ahy^_~%!h+<Z0R-<#}<Ovj#D3VY2%O<;h"
    "tSe3nmC<;C4eJYypR8#n=Rxq8dD?~;ItJIgk<i81e5&DqQ#Mey5Zz(GTLi>yQ(1Z;WI*ys+@~StOttW(WmH(kX@)5D"
    "00HtovVu<0RqZn}++A&jft8+?{nVa_K^0OuyX6ZbqWC22Dje-Zk@?|T%-+K^c;c`sF>fiak-&A7|JL13h*Kdjj;jH$"
    "T!Tt@T^ZKzsN!&@qp%re?bO_<YM%kb6X{hKHXn#q+-<(i4kgDxvK#vnO6B`Xu;sy&WoSOj4i&3TfzRv6kj4;#!S(A?"
    "`sdL1-;T&|3UCo~VjF-cq!G2L0J3?r^>QI5pg?f$wlW+Bx=E~~s63}IsFR8gPbbWpPndyLf`n)c78YInUQ7p`ai4em"
    "*m`qoO6xR-4Dm6c=(QMDqw|(ir|)wv+IFh0o$mSjpv%Jrs~IWs=c>HjCKlMPZw=}Y%v%Zk@dlEGWa_^^u;->>^0y)n"
    "pb;5f_S;8Y(jy)O!QHuPX9&9%S*QZj0IO4>5aO!bX=6HtCF%jHQ3-L$%hK<Qye-k!%g>X7!-Ic%YoPKND*N`sly5XR"
    "8mBS(w?22pBPpGw2^@%;h+B~A&NeDcOC2vhz1yvtYN}-VB1!xvnkWL8eLG>DNBjL^gd`+icbHwEm8lO~bRVUWS+e->"
    "P^GfsRNt*&)rXbCsBr~2r)8WmV91P@vy^vn$vf#K(_$WRmCWJXq>OS?sC!;GjB6i5J7#+Qfk@X3JRsK3w5rzo$nBfO"
    "jsfJ4FQNcjGamF#FbYO5aVCx?asrbZ-3%`v{d>s<m7I`sF?83D$=f{Dm=C>@k$&Ue{>xY_TB*}2*D{KbUvVv#KB)@-"
    "(7e&u5MIj;h`Fh02tF*m3B1zTXA!4M@XO98ZekIR<LS;Cu#FZ;G3yIuokUW`Y#!E{i^ANwbE||cB!j0zq<8IjX_Vwt"
    "_&&_ftJbQSwyvjUk$}uN3%6j}vF&cyK&v95?X@dKh6&H70Up^LY>w2I6n~}YsKQx#1VQA-J>Tz<o_#PxK|I`;ak-3H"
    ")LH5YI#ecoL>C7fY)XbPRC+YD{b-&L#No9jV5#XqBq@{tJn583@9mgaX5f9@U%wAmyEuNzK5JZbB}6n*1#`EBKF%=W"
    "t^ZxMpddv|GZCn^$pRipcaYqa4v3Jo?pg{QOru&seUJ}I114%$R1$~`rdbDngew-*_xDs#(#{~Oh)Dzm0U?}5EhvgP"
    "U5{nRLFNo;A2%s!N26513!`?;LDOP=k*TW{B<2(cAvWf2gAZ*3Y_NpXAL3*MoQM5XbPz(~XQl(*O&i=+DZ75qJJ(G;"
    "AHJxSA&s|uhnkZMZAcfTsV;19DUD*u3g6w91hT|(X*EEA=9e7>Va`g_CHF<qV}(*yKi#X84nLNxx=8_C!mQIOWe{a="
    "B59%#5XZ1D_7LZa=k%58-kg|)@+-E`BT{;1y9o*{_ewUe?2O4MKGch^#+`e-k-$_0?9`X$<RDegksn^+ur1aED;tEr"
    "2=xP4L!Dy&BLJe(I36wq6e$JLx+GLDEQPf5lFM*IJGlZL$uyz*HOF!fHYMq1pP6+kML8Np%6v83gdtVm1J(!(M>;gw"
    "g>g9RT-X;$eGcfN$F^eNiJt5$Y7WikJpzhP0OZ;7&$tQx@HWZRf)${WQ@gNJ*5KY&%02QBj_~QMtTXczxdwmOgv8D0"
    "snr62sDsH=VSO+7Byb?#BVtLbC9j3z6QDPe?Ok-+FPpM3{fli+eLH1TKj*Md1$${EvLjd|RnI<-g|cpZZ558N6u+N<"
    "UoZq$Jo9IPp@6!j-9i_efl=7`-v3Fx6_mt!qRM^=uaSfT(!*+|l&T2YYR*)(N-E%6Lfq5qp|^_4{|*98>jrT*Usb2F"
    "<Sp9sepas<*sd7<VH2MwqU5c6h#sNgM`DBA_$kMeM*RW(PH11)tuy8a$J+&AJDap$OqWs&&+NV?yeIyz1b&#TP{v%4"
    "Zmq_zsA#Td69w;OrUqjpoZnbS$1-a8v{~rqi7vJ@AF4(D8DC~kHfW52Lplrh(kcMo*A*^^Bk3}kcDKAFWyF1|#nJY-"
    "_$j5<#>B<sg@HRMs6d#KQ7FVy)g3C2)+FA<w&K-HVmr%Fxc~oT<KM`X<)v(XG`$ejFez<N)B5-o_lxU@d5tE-Fy0#0"
    "MVAG*EpD3|<<?E4^WVhJf0JS5qH#y9#Ad0AJP{SzE-wE*J~etOTAB7@s&}$0DoWD$In;h0C*$xG;RNLWJ51i@Ks&0y"
    "I_H&5URH}<ssGHnnO&+T#@Z?ms(*^WVox0qqNM#aHXVB}AP>1eJUJQ%=H$RA7|7<5MzR(ZCC03Zmq3mV><MLtjUj{6"
    "xi8GrZY2e?gnms2Eq|nU^+B--HZ6DOimE%sud3{g%7Ylo4Q7?mM1Rfh)~vAi4t%&^tZeQPt}?8`YhL+>{f)Gj1IaYx"
    "V=Vx0G$^jFB)?rbH#*SFoW~lxXknMfOdG(D6X6RT(vM92h#NgaJd@X}-W-gfWfxG?vjU5%`fokpt@dNTu7Wp#k5KJE"
    "xX-}I<(^RmO#~kvuaE)I_BVmFU+GhbwP1?Mo@+QB@|F)dQJj)!yzLFVNW>=O)XKxaBb7XIb$UUJ(;z!~WVg$nd7@&5"
    "`bq3Xs9tpza}$|f6Z|VS$Ye|-*NCQE_xj8%*;3ld--~(4#E;5jdMX=|R#ZzaKes$!g+HPXvd(gaQ}AFyw#tS+k$|&5"
    "rq1H|J;Qjk#=2x(FZHF}?vbc}S`)0EuTTvjXtIh9;gLuhuGlkG(jo;vLdh0DIXsg>>W-AbWUB{f6?`3tKrtHJYH-6C"
    "Id@MfGZQBC3*KqRUn;)pX8f?a^k+lOWNh^2)37+DdIB|fbFs=`C#iTgn(e1Tl}C26mM_0mP-O{)^+KmY4fT<B-qqM;"
    "DMC>o=+y*~IPsV{djD%ofm$A~{hk+UTOeslZChDO{o_s#m)ECCcv6e8MS81YQj8_91Z=M!Eqe)+N&4C?3uZ^sa*^2M"
    "YS#t+2q@^0Q?6be#W^f9<faQfvyC55&sa%&f~`@!&nNROOCY-4PMrxkfJ1_M_b>90EMns-cQamAC=wFQW+Y>HruVhK"
    "3ZlrF$fYwl5j1TW?{F+YpHDG}Lcbwj$YuaP%OipDWIy#h1vTtM>QB=*CbAVD3T36}uCu3m2f&|*{#Do(%YW1SO<Gl5"
    "U-&C<DaXQI<x#r@!$9=K$Wm?Xzw2Fh)dmfU60IWrv0e@o(w!cSQ>UvVbkU7En_;Ef{HPcz?bmdeV=W3Vc{NY*b1(As"
    "Lkh6s3V9ko&qc-TDN7Ok;HP_eK8;SE+@A2Rzl-OsIpQLVipt^`e7%_yy&ygjZl!FSEg&;y*c-ES5X>(GeE8yTEEIyg"
    "n2bfESH>)wo;h*8Hez5hA}aJU-7Nhb6&xwkBlL?X)d1BJm!g)dXXKLPU+!bGrgH0zpq$3rz`EO`jaadR_1S_%!UrbQ"
    "8`Hm(1d!RCT7_{!xqK*?>;gIDe&Y{s#f-+!>j0&n8XqS(o)c?5U+a;|p-I-uquVZ0`YaR><>SlvL@paRTfDxSr8dQ)"
    "o-^E6{P@aJTsm+=QDxrfggV-lA6R?$FOIqwfU!`>gs92*96TjjD4>5?4cZI@?UgzlapnXT{H%4$E17@#61$8eTf&Xv"
    "*&|$TOa?^C_{yh&o=-+VRWCsVBv(|R$n)VEhm(s6<tw$z$du_L&2)6j@-zypJCg8HAc0UcH>ZsfYS#wdGN+J$p`U0*"
    "1A-GH0`}|O`Q5`CFRE}2wz7@a*I<>PORCQFXmUS-SN9dhmvlQ_aY~9ubUo{=v89XJpT*=tDpakexH$HF9y?E%z(+|A"
    "Owe|oN`gt-96O@11TiO7Y_Ayi5iVjU`IdK1pWw}Yj+xL_8Xc`bJo5p?b2LY6b(Ijz%(k|y(dF-#&|J6SeepYE0u`+p"
    "Dl#%YP>gR9qp5JnAoe4i9*!7_11+}VQt!D1k-h|phx#b08GywqOJ3xRbP&Zea(S4<2f~{VtR|5>Fo)Iv?K>YT%akay"
    "A(pJ?KW{L@Gm~*P2dX9857EO_;vGMCM}t51BUBj6reh=nu;ZIcqY;>xWMUf{zk-J{_Z9SWLJvh5js$rR>_5oMgtpY#"
    "bE}mT17A|{^ct5{+g5k(tZ6OTFU8}^hGTNirWk{N4r9e{_Dgy12!O|VHT0`a79r|!rS@?x{@50CHU_SR+cXPpPN<y_"
    "%Q3DN)r2%I3<-?iS>IV9h*>XoW)iAL!ZqVn(}K7P|LN`?iyQiUMLa4FL|H(0qDj7JUnR;<mc2#7yV5@@z5nbM;$M6X"
    "*_#)odg84b7|A1i*<;Z;@mox7;C2J65+XmOO#5`dio%KS!ffQ+_7f3TB7Mf8R?=!$&}575=_i-C=pJAIw?-1p;i8gv"
    "%rI4Vi%DWkuyLXY2SRlyABQ+-Cx|ePGzPmP9C1!c6W`d}&bib~H)saEuZ$Az2mhI<Q@}6Je!IbvhKYb_EK4nVED`Z3"
    "PMe6p0Mq84&~mlOd*cajd?IiB6Vc91&+HD;EKR1`sBDXfG2SMe_EdpxUdgN`u!82=CEO@{q|Df~?()KDPa~I|t(Z*Q"
    "D;RW+y9+`2q*pO8-VzR>CgsrY7tnhjT!d>T^Id=Ve42ev%%XO@ZF`!Wyikw)30hfB=jD9hbZi81cHm_Q{1>wp<ZsrU"
    "Ojw%It$fj+#G019C0Azy6t?osT+7bC5by$7`g%l!XjHo}GIE_;hnTUD^f|0?niCR*5IzGj+feZ(I0`%WAcKe#^lLeW"
    "I4nHcyFu(*<}yL#kmwVCR!c7Fyr`&9t1eQiA<B_)rpnSwEA*x?K{T+U1uESR)b(Cl`9?2{|4A*_B&gbnQz3QXwccs-"
    "bKfeaDOn1t>bDyGvr|UyBqFt7fr<Q0l7X{a&+4XzE^I4Ha?f?}ZWEMy(9|o8l^;vvDFFi$x~T8b1PaOY5T#N@SiK))"
    "+=w~{kz_7gQ8YQN6BV=(0*vW9O#ZbD740P}_$eseb0ruI^FCLHVD?N2p94-#8?QxJb_RKsJQryd8(kC@toXM`q_gF8"
    "BP?<z3C3y$OgHIb(6L&0%v901?u^*}Ay8#(zycm39@Bbd#)Z6*lhetk$P*DFFjBBSQn{wH6dp;jAT1u%0$KdG4qmZf"
    "35qEXx&iA9lqHGXfQG+!)&3Fq*2KODSz*_~_Ycz1)u|=m8niX%6PA(mLG;&^_bv4;9fGrJm<@B>g=Ysd*nRu30JK<d"
    "62^x5OA=0hG1PC^zE^CN&9z<m^M3;G1Wze8N=4?&g@A4jU=Is{3L8s8XVt@SS~5XI!3pEXQK8upGSs$lYqh867y{}_"
    "p$akPMKF;P=00e+j*1&5qG^0pM83bs2sCKCq%0PEfZE_sQpVoP^jju%G!700f&)tAjfbQ`aVQ!@_hq4fLeI-9Bh-FM"
    "7y;9R;$KlDqPv<vFlAQ4!r=vXK%Fk{i&?r}YdDnclgTlv#>!w&zcA10eXH&H?rb~rUpC^&MuL@^UBvd%^1%gWq5X7N"
    "DodI{98GvAAk5~1<Ztgoysk2}qGmi5+VBaFMczJ_d-_%yI#jjRs3ncZ6P~XfGv1J9W$G-<q&BRq2`|q-?r1A)nS2%e"
    "vN0t-`SAboUAnJyO~0{Iow<|_S%vr_!CCtM_wNK^9+>(>OqqP1iDWy>q7bTY1trJyQPrjw&VH2n0AJKS=qqVwKkAbX"
    "+3b)Geb^qC!*6`3vF*$kDk}Hwz~=*P49J9n7Vj3$_o1P<M#`qB1UtD<1C<WBj=0vLclP&0%fu^`O4vatZZCRj;^<%p"
    "tH%*hLgp!}F5bUAI$yoA>b+E=N1h4zID$GZ52O)C-%el;g*-s^kabOj+p<YHOEQ`Qp&%mbh5;0=YbFnrc|VyWs^T66"
    "+>sc@YP8%?QQ8lY@gNi2H&qToniRpfwlF>G6A@fOm&A^x-Bl>onPz^TS}s7W%~JtI7b)-?+Nn<J>Qu}JmN!fT^oWWp"
    "33Tc{?i3Pv)|RoD0Rn2m+0xcH?p(Z4rF}i9%1X!XAgZp}UZ7{OqM9H%ov3I`ir0+|mhnoC)CJ+8y%8o=U#bKcdBJ7Y"
    "8s|M=QIk@>uVEuaS;_t#V>gJka~e4Z_WSS&M`WYy7H?!A8)f-pSD;jrB|YV(;L0!#4v*U4VT0%=9mTax7%<pxmYYiW"
    "Hy?L8lsvRg4Z|fARq|3@4$EBMC(#y#rfxis`E=2(eMl7tah1#z0Y&riiC|BLweXO2rON_yCZ5X6@p{J424^g@&@A5)"
    "BF~>U%VcB|p7xCIm7GGzFAg`C%%`jWp7i8PWXMHbg#XEHdXGO{!p@NEte%ocOh#&aBo<}nhA7~UOa(Y!_gia9Zo9|%"
    "wMY)RG{EJ;>d+_3Q?6q6e~(~v=<k=y2=uH(WORSc1nC%nvO~KG54>_EgS$HdSVW33Qkx>|4eT0XWFHCDXBAT+^c5);"
    "kIq#jp=H*dz-VfQ2C5<7KBI{8*-o*fcTvvP#cGDY1^Sc;AYP~eS1?s9BMzs_b;3Vv20CiHh#{SE`H1qt_t{ygybvjk"
    "sgCXLzbA92rCGXyl+r?YRWe^CZ9thR_{~QAxmby^DHHXoD(Av{E<7X52*mF*>y0KtOCzlF9U1RT^Ys<ZMNQ!Fzj~u*"
    "70{CDoHpDFo8AD_AUE_*3l#!ZAwPLgbijGi#r^wDiUV7ioS2u}<klTfQ%>Y1emK%n%O{2|J#|HdKKCPyb4qUOQ0({$"
    "JG$~dGu?fHtbm$^M!Gn{b{5q{{wnfzkr4DV6$8#8o0(uqgSD(~;oltrGr#W%jflz-64=|m#Na4unV>>3E<9)5h{^vB"
    "*#T@3{XdqZYE-geXYQVg#$F7*03Z<<Q*-Lm99z}k4?b)JKBy7pf@N4rYB@?s6$#KRJ44@vBL(R}^Nf=0h$eod-5gXp"
    "nlFnx>vFC>8_Bixn#ArP1Rmm4_Vm)t;L~YElRs(_)fMy=RHQ*p9rmu3nJhJ<61gRPY!<E2q)?z^AiWEfA)5zkBDefe"
    "nnhr!oZQh|N~|eK7zlpzc9u{j2g-5__RSzkN0a9c9<L~lPE|Y5u{WX)qZDX6catlvc|?+*aYO*2?)nrW;~|Z}a2Txd"
    "Ui^Tmo!J*E6Gv6fw!eUxg2QOKl*r>fI;gc|X2ya&ik$@|$O`_UKQj9tBs1+msx`&G_sWRIv_SSxO|9*|<YrZ#*KpC^"
    "f;$F&kyAyW+t3)q*U{2)9cbtXT?|?BI@`kix)wy=K!)yI_TE<sA=e`~xk#d^hpl|rAoM}WCu#MIC?8jdDbfH%ATgOF"
    "X-s2qINebz&!jSWnjWO>-I?hplrB_vNLNErQ9PLP-3j2`?(u1R!89Qgz@y?*kK76xkt(kqi)N}zF}sY0c1fw<CuTh!"
    "h!{_-o%AFCfseZ#x53V*VCHP0zCVBfyO(UVg@p1XA`u)7K?-QbASlNEcCGe=cXM59`!-WY^1vWBd#6&vk0o^Y1(UCG"
    "bt8?PTCxEn{dv*-+?hUMq+J!UP`14M^;2qmik=jv1S+!vE{CmID_c9uMGZ>NQ{mbzyNjx7E5u3I0$TjL^M5a+J<-@K"
    "Xm(rF-l5_tyXd)}x29i^j<i%9j01Mn%#ibC5&2I|p_T<=bA6usSVPvidu{vQXsF^eCIN(=)MZUw=xkJ$_dsh;AncBP"
    "#sa&^^7A4c8#C3BP((Ox#s_FxFA+;kRnRS^<N7wI*1o)zV2+0cL6yLbt(uT?0)Q#?Fx4c0^oFchE}%v+W>*^N<|=d`"
    "%!!iO`(8%=2;rALV<~kZf(&FpSoCh!hG^7|81l0zcF=oNnbVo7r{b;5!9_g;JbYeIVOpD!EZsCh#@wFSuYekb7t&xe"
    "k$!%b?-IaB9td|m^fHC7rhd)5Q5Zi+j~HB?=n)hN%oq2}Sp*|FP}N9UWYJ+7#-$+(;zmTKmN;nWbO8>&y5+CPa>M8H"
    "s3y_Iw^om%h<KpxY)T{4Rxf(+*<FRi7)K{yIBDd;8<%44gWm<-%r2pjaH{(J(EmNQz;hthxU7!ioIRB@Pb9d=ydSDc"
    "Hq|nZuHa7_-MDvjxz=ClX7XuGKU}(LG*`HI5(yc1B+5#yfZuK@w<|iKhJjuPeEaet!M<M{Q!6(NcJ^F!IT4PUV#oz`"
    "SzTe1N)n^f=I)P6IWx*}?Xb>wv^(Kg(bq6&)2L;R`r-=BBPmq6)P3r6VL~3C9=3aoFI^^klD%m}tW7j^)I1@af7b_p"
    "y$cIbm26$cOB1b_P#GvPN*?TL*YaqcSZQl?Y7t9;3@CKih~5KMiptZc*CJ|j_E5^<Ma~Lp?Sz)A(3o-Gd+|;V?nxJ8"
    "R?*n;+!u{1bBO#T6230@5gi3;@MJIeuFQGsqO>_h-C_wW+GlDHnQN%%(27ebZTrIG(^c|Bjk%P%%EX0141d%{sHK_H"
    "+#GaST*g5*n{i30uFfvI`#v=H1{ZQL97(-BhfCCD((AsZ8Ek4&#A{yhuCM9(jJ>)W6`f{+!>OjXE_!CFzwDbUsj~Fq"
    "zA|naGIFSBBya&ITqho1q|bkZuVz?gh591)vkHn>Oqp&`)t)d3<yn;WItZnBOFYUM<)yGZA(Q|q_9zmtfFPQ`HM$e!"
    "K*f>kh|zT4&MtSM*pc6d?Sf$Lk|%JsFNoRILANyo&pTn63#RIzJk3a)p?MiVNrdE4wxIF(MkUbGrX~>eUYqv*fvS3D"
    "DKQ(GuNqX%Y=F|)9o+F<lM*HYjXXdN&t~5iiy>pLIX!%xr9pEG*U}E*4Mo)5>Oz}=Jy(A}vkl>cvRx7n3Fy`xZMSRI"
    "-LyUPRG~N9Lh76XJD=XgCkg3bNAMfmN1VsIp!AFEad(egcGmd@pinNbAlctyzUY4AcV0zYe;;qD!iuhfCb*g3`CHM%"
    "J^S6390+~*eoa6TF*JEJDU_z&Z$8OnmpxOtREQvmU@k=j$qaR?161-2dylRvCMTU{%^;rEwNmDAxDZ8e!i+H}WT{mN"
    "i?@6%RJ$1)PJu@4iTZy&220hkr}x?d*0JU257*;%u3Pc${|J;Fass>Klspk~lTvPng@V2R67DQ&hD8G!Ph69CCKtJy"
    "J?j;`&iJE;KSn#r=(SH$i#$a9-g!0}svN)+<Q+P>^o~=MMs*gX?s0p2Bx)+Wy2L_#4kDRbOQW29tO5yzO?cb>r2F`o"
    "^(!QzmRe89hkCK<adp^fA_u}q>QNQ^lSnzLhC*;R+pQ}J_<GLJb*=>%Y5>V%d9jhTK0vB=ZvtUAfX!023fn!6;D=n`"
    "UotVty@+*_sU;n0bBOjBu_--9Y=2^Fay`jfbx(oyxxC-mH&!s4=VS}B1clI&LKgQ57-J4TOV>wKD2i07+R(Vs(vsF7"
    "J%`{&+ggU=>5+MeCs-zF-xm@<cd(WpJccS&%}S9HCal{!h+FdxkVxtN{hvjsCy0ezSeXyQXE5|?@v;VvG>39lnN`4%"
    "YW0ZsN@&vmBz~rkh4wCYe-|;gr+~4mfoJBMj%GXqX6|0tvj;vZgq6cVJPc(JD^}#$rI;Ho#-05YHvc?(z1)o6?jdVL"
    "Iwy4@a8g2GO?O3js%LdzKDxd*t&pOs+)1!k1YBfTo*K4N-TmOKmx!c#p|Pq`WU4&790<~(OMvuREk!F_z8z8RD&vSf"
    "1Dc7TYNs8gb2iJ?t$NrO^aLpIwboD?iK9$hZTGdyIMuHgRhak|9`L6$kw%kpi)qs$B?_&hnX?LEq|Z5KYVpw0iWkuc"
    "Ie}QxLopQC+Huj9rsF2`Ft2HWmK?WAk4ixefkq!V+lqY)Zvq^<97g{2NGA#Gd>V~X_C<VT#3I-Q6qhLxXV&@LF0{L;"
    "IQHTu<#0~~8$reeAQx~3%awd4nf~0WO@p$l*Z??B&4C6}xIZ15UlA@&Ss)L0{<?KiIAbYUk#L&rHp^P=_^zjzBMvjb"
    "qK(6Fqja$RL6P8kW$i>mV=y`eoM9vsZ&=)D&I3Iv(OIG1y}cWqLrnUTfl%zcO7?)Eifk~ZZn{jEp%oxC0Ph+;q#SWi"
    "ZpC>CeiyHhW~Zq%Qqz>=-V~^4e$vFS1N}@!BLChM*%frp1xV!nkLC_+@AS1z|CW{)CuMv_rNK=8qO5d2RqnIcGlOnj"
    "GN3~tUlC9?lcwL>i`R&MOEtlTkYKb>*&JzbBl5~@aiO!C4Qw_RG*0i;Qhg=a;!2L@pi0OxHET@nyEnLc&7Do%16_0?"
    "tw9UzBKYau)_UkBMdF9g+u8k+3zAD+jn2a%tF@a<FEy@mo)GSNk0P6ZxtmlM?nq^wm6|}1tj{#&;E*R`JUbb(PG!jL"
    "Bw9X7+}R`pEn~qXS=GUQC@pgw9!WC&W%?prY5k`D+_V1Ny!!kI+lpr>rf@8-2;^e1bS;!}<=Thg0~UczDMld{r69*_"
    "KdGG9_aQapBc!l<-?9e8+GY)h7OpSE1p6UYdR@S~+|U302AUO~eXxQtN5HyACm9qd5+p)%QYKbf{1gYR^gb=b!UVdT"
    "^_)Pwv9>9E7M5}j_puJ3wxiA};hjaPU5T1c$WP5WgaY^<GznZy_+!>RLILnV*;kRVHdPSmG_@@RRrDTlD%YIOF4lTx"
    "C{&SPMJ<y+sp17C;7)_?_B@U-bWZY~-G3O*m@}>Wo!fF$6wLnU_P=$oV=|0%<-)khgEP*gD7>-HuH1%bfVzsy))~(9"
    "c|9(6=Dh7(1aFZnx{p%WEeJted{`Hn96ZSddz)*ub)l`dND!${ri+JHcJ{t{o8&E}wGObgOOBkSx?k=OOIO~cpX3I*"
    "tCBgv+qcT!-=s|S6GaoHmatHuIrzOR8;bD-TMQi@G;v`+5GQ90?Y$pC994&&x+@7GXK^L;yDS%R`3v<;`ir;7OmwK4"
    "+6M6!y6$g3g)XvH$e17JE}2MCNlRm=)ra7^M_scr3OusWK}W?d(_>J22q+xY2Q-AcG5yKLVIr90a7*Ws9r({Hg9KL!"
    "bD(w^GM2)S#1+Hox-PU;{RyH^8&ej0`w)w|z&|bw(7!QAi|6-Zeh@ccJtP=djP1;*QIVgi#JY}59L&IFi3DFnl*R;3"
    "<fnXhgJ4G$tV)O@62b+Xy438{>sGnl^gqWGUt5VY^$RTun&Vg()SE`QwB&cYn5Jo*MG2LbEHPkT>=kQB>FSi^NxZMY"
    "R$s)UnDTwTrx{C6Q=2A{?`cM>o@R)irrN}iLl&`}88+-r#{KN#7q(y*&~!Y%c*VZx03Sn6eD(%{(AEQm1~65QA$u=e"
    "g&S=zm!smXPbD^gquC{Z2RIBgj_4bDV-nRc?SxL0xe$h)Y3w^{vD|MTA1yoVR?kSbuzlm;&KLNAFLBezFwEsxu3g-`"
    "K{^8x?oy}#s0Oufc3v{mRQ{<Hl_1mn?qMN5=$4U(oTP%8l(hNWHtfoBb^M2SG23!j$G=~~el>bpyUXPn8m1tr^%Wzy"
    "+q<GGOAlX#jmb*+aT9B+*skpTRCjB8-x>A*I;He}4KXqD<XEWXhdr5aPx8*523_l*IVua(s>e~4awN`G%3JxTz!U-n"
    "1>};23zR(=YM*4n2Z0Qbp2<<iyl0XIhBUkY@1>_3jL1UmO2-$t5oZ{?!yfr?z-)tKwFoRacM30?KqCM+HAYcnvp0(!"
    "OdU;v2JL3*iMF3ki-SpfQqrK($m(G~y7ht*ZK+C)?l7g7qU$TwDJp!HR;f!n0edFuc!h{vPTyd-;z+7jm5au}9?>f{"
    "H4~0nz4Vhl%g{x-|09-kiF$}V_3U^WVDSsOT}Rq&cP>?l-!0T9$&jnETUafLj;33aPbG2=e=v?cHRNLUqhtdUnnRL8"
    "DDE`^0b<eG%cwxrn?lkTHHU?XwFZKjYOmAPrA0<E6bo$8&Oc$G%Mmo1;2*%Ko)54k9I^T=)0q@x?N;tKu{H6n*Ki|+"
    "<0)J->Pb$1<+VwL9&8xy-F2QbnaQh^xilP!6+aa==#)|WkphB+*9)P%@y1o=6M(fp#KNHW=7xz)O}#RF1Tk6*QLeu4"
    "3$70xAtXFvQni70Is6{@qZQf}W#_X=%n4G(pv93Z8V{Tg0@kY9Y+I|hnCp8%(4KFG<M!>_H!`-|)+JT-r4n&}eQIg8"
    "IhHbaOilAvKkn9@gnZzD?ADn_f2rk5RJ0zaMaU|=VIbsTz_UVC84YK`du4L49e>zk&F|c2VN`q#5rIZ&WGqL+bUkL?"
    "%uwK=0wEsHF84N2tqZJY;t+DRvj27>%6P$yJyB_{)hcBn!g|iETQh5)e0t}R1q1X_=*u=p@BGt-6J+Ro>96`u;x~k="
    "&TXMZ(cWponc0*x?wgW~G{nGAWnTCJpNX;&4l_l*yzj9hXGFGOqLOz=<zA%h8MF1^k22@`id}p;Krr#I6j#(|XDyVa"
    "Du+%19sQt{8eOz~PR=wcCSoAuOy$--!^B<i`(?+nT_R~)Q@qmcBh>B|d7^27Ux^<=%e>+RJUYZqBzXS?jsS`(dhr0="
    ";F6s<491Bd6`Mdr{$TS!E1cd~Oj{spibDn^TcMRfO`ZrUckV&yBkD$-rpq9~24GM6Sikd<e__c&+^qsDjCy|<LI96_"
    "WcRvOQ(e84TTV?Ol&0R@9$*O<Pk#sH7eEM(RoRSQ6&AHA4)=xSXe0+k{GRavOUqRRJyQaC-%s~i*7n6{sL)8RTMt}y"
    "r5m)2lnmj@Gz2rhxWri@r@zFp*U5P$nqTgDxrgviL88tT#>5Ck+&&@}QpLfdL;1KMc=Im3=dmUp(H9XDL1iHNS%t5="
    "BdOWlC43Ya(;nzL_nJ~z#Bt!_tLmP(*ZIBXkxLYJvfTcZICp!XwkAIwMC4Y|VS!Mh87pxX@|ZjGq^EDL+*`{amHqH>"
    "LuBNcE5%aXqGzi|^3;Czq%mkg^vF2$VbMOg^9%O_7+o8-0BAkYHuy7o0$k{JbP;0tQOjZVq^LT;{LyeZe;at6>n$2}"
    "OT%1np#cBEbH7`Cva2mg+#s$J+`ko8$8P)N&Y}-MQ#67Awdc-)IA1CeQv%YKneT|uBr%as9LeHv31O`_eRj5Rzx;8x"
    "UY-|@aQ?g7U9;VA0I(9T+IosCQDx}2(dS1YcNh2`%kc$NUbKZtG*O%hIYT&7nw5HX>=_OpwH4RRZ9<efRb?%s4sM2;"
    "5&!TIpM(D><>Ps_is0RS%q}#gr0JeW7OIi4#uOq5Euprz>twuwX%~`_kSqkXC1<@D{J-u3_GszF$AWe9i6A$-owL6Y"
    "!GkiFjd3%+Gs7vF@e&ahcV_K@ue1*W<_!rO*L~ZL=yBFGT)qIUAS0Z_N6xvK=E@(C91^d$sxtyAQe;cotlyVk`_74W"
    "%h3Az^dR=kI0HrQZtg4m2`eWIF*S;$ksgY7yTZw{XYHw~{c>w?luw&Q$0AbZEuZ)q33O|GZi!SOB`+ib{bH0a7w5?A"
    "qR@~KqS1ws|EJotN*U3(e}wxiJOiJa;5_b6*|0~FhY{ucT(ssDitPzE-vmfbr|LEm$FtzaFS{79h5-3ihQcpdoN>b0"
    "k!^T#)ig{byq$sXsmW#j@oh3A?a>NQpVq2q8bV<0x2|kFvL&F{Ks!lNh39ud=*iDKJ`a6%()H%v@2>-GIm|FUl)1};"
    "Jd{&SVK&GytP@IcmXw22pA%E6J-?_4n0q(?LV4*2Z<cU6@t-?FB>(KMD$(;nYQlL#yU?<zm@4fGS$IJwZr*U)8cjmb"
    "XsNpfYA#MH51m9H_8K#b`*6WKZI|scJG1U2a{PWnHxgH5G#3~mRq!m-*@AX&G^<)20q*v<9p<r>v~Pa1i|ck@sv5<)"
    "Mb#-_8UR~<*=amq-ZV-4PE_z9>?LTki+LnHSd$$g)DtMZWrnu!y)c6>ya=Pk-I?3tU<-cOM6+Hjd$?IelzUk~Z(S5+"
    "M^d9%O6Q;h(?sERQtEqQJ2Q`zIo+@RR4i{1N+U%1T`OmVg-crMzp2h>CYK;LSt@<$HVEuqJ$wd}patLBAY%u_F;h}R"
    "&wL3A$EPLyGCYpnFv$dLa7z}X4&%qfG#aX8-Po8IxoSw>e+wm+d*f)sA&0Z#hAaryhD2xGFcA){byr{_(W3Zcu+^uo"
    "*ja|?BKWUyoRb|I*Uf4!)U+pJ=LFcSU6C>`S9lGTF{N$sZ3!w$2U28h1W_Jr*ffW6VJw@;&;IK2MH!$iu>MP6B}~X4"
    "B>5>!`TUz5O^QG6(xnLqrO}s3T#Z?HHPg*WVHn%7Z<VV5M&a!H79^{f4bQkAvZ)$pJ;D@KPW<GKgo5r6RjD!qS-qbO"
    "P*7Iwx4QnqhP(5AHjz`Lt4H5>TpgtNzI#xwGOiAHfGM`Du~73-`tsCTyP7J*r+W?+y~!U(3SZcK-Y9i#FHc8_cSJz$"
    "kyY`oar&aXj-oGS1L9RHDk>~t^`*eM^^!0=&)qv=;um!@q^E*Y($kEElmg0&2coo)I~5YjfR8tc^#P<-$aC+}Qi7$9"
    "-WMF8k~t!;15=<1zTU)(J_S|1tTVQK_87p8^$0CZ@7z&&TzauHVjfw$_lTYug1Wfq{C(^aM8Qwr%`MDs;!_<M&y5P_"
    "KK;MU&5-g!NTA@*p#Y7UyW1{&$UCE0DM~V-f0H}E@uShBJ0#?;?C5&n9+W6HOGgR3g>~CdX361`C<gB>p%O)E+)Jbf"
    "EVe^o-ysS{d*DZ1R$5kaECgK^q_N1l|FD4-#mdNjRnYk6>cUb!z9<U_v=d8ET6EIfLvznlF6E9AFAHRKEm>1-A|5|&"
    "P(miEm}mKPMaN>FMwqt~%y|4b9r_sHxWp$q^c~FUSkF)ozUUb$8kl<7rM6Glw_cZC?fU5c(^gmYc(Z0l@MlS@@)l`c"
    "3`O#@Ag-#4`$NeL3NA1X!&5U0N?hmuGCDP(f`;8%!4!ST%;;&UZlh-RNdGeob4OB{N@7NH!PtDWxkVuYMEf}?BGI*e"
    "5VT}2A%HyWK4W9%?&wFoqwXFNkhaynUg|~oSO=j=-qu&LRK2t1O4KbXVE320n8kf@r3d?EnK~_S$p<Zb=2pdU$#lA@"
    "@(aw!Tn$nznuyD<D-PP4Mc>|1LQX#A!vZC(6#;|G>RrckFH=6ri9{Y83tWb23cBOS0$s;(XtEd9NY;7?&+b<$PoX!p"
    "RdGEdXF-llX^9bs^z2U5kVD2?<Qst6__&)31%<Nsiupo0dDyGWkQQT1x$_-H+=YuF4I9@|m$Z;dW62!+gHU)VNmYRs"
    "UP(&2XbA+??hxXUtA=xeX%GkItyUGM0q2XL&S9U8yGH+SL7MuJ@QRCcZ_s6TgcY1(N_0T&muVwY4j4bhyorW#OFZ<i"
    "ZCY^!*R+>HmaxW^qD`~;dnIZeOPrzDzF#k=YI0E%hGj1pGjK|R+IelXfx2d=`<6_zqOqn)b7=dyB|sX(@#v*zQ)Jtg"
    "B$H|o{Odc_S@OCfE#=ASO&3i)1teIsKZNaJs;OxxRpuwrI>F~pm(R|$Jv#Ydz$N{<yh&8euJFwvTjh=JHUDXs9#M*F"
    "#B$-Ce|N_tnyVD*kunk+j~o*n*9(6E>mfN7nB&@ppTz`#ba06b8VY`Yxf}E2Jwl>Bqtef}b25_Oe0G$!^?~Fj8o9;r"
    "f5+}rkY*Vrz?ai{LQW#uefX;ID<PMhWOq=N9&Wx*Rq#WcT6%ZWUyCGm|LZ2zs@;ao!?_?c4l-ZmN%?w8D-tcXp9O!0"
    "krvT9Dabyl5sxkuaU15dMjYxCr52AbzDkMM6%OU7r9s)pO+;p@uq!@lhl|S7%|+>cc+j8)dwLM&7P{tW9_O-)58egY"
    "Q*nZCr))3MS4+wbP)|Md0yvIOurK0<wj^udgxisSzj14<RLZzrw1^q}0td%?-66IUkw{r<{o<P$-Zi$!?3>cT^*Dy4"
    "UckFukTh`0k6vuO;+8|M5d&0sQachjGNzC{5O&M=VY1L{?$NBS{R2smCciZrRU%9#%H#)NWtY7RrxND^BzBNIL5d8n"
    "bTDQ@xrz6hR9Al)QwxZ)jDcn%pON*HoCoi&dDu)RJ(ql6)$MOF#26ri&0J4~1zi04J~YEr8AcQ$-6tx29?f^0O?plo"
    "80f>%MyR#vYy!}%=a_DD{c;1qtEjW4=Bo=7A(1(hAf&C7N4~gMe<gAU@Z!yYCirQ|9s&T_Ez_rrky629`pJcSmk4vk"
    "B%GDnbPzO};IwDoH0Coe>%S-atH%{l742RmR=PsP02J9>XxF8}cn^+?Hn>x=9fb@$tT92ec$QzVXnM+wK>C$OL0x7>"
    "!)W(GppDuVzS}IpC8}{1Kdu#86&>Q^rDhu1q<85=I5%&-i<fldRo7&=B@5C}minHGB=|wIu{%Xj&z`iB1kyP7&H(QE"
    "9QyLoDm~;&j=djMeu_*Dn7h#KG6O5`n0dLs`ACt#7GDUhQmw*j;TvlSA^IvB@&6=c&^TJ$A?B#hw6nq9gk^mPMPKeb"
    "Ja4<=-E0+WaEFE1@Ep*QRHOBcD|sPxE|;`@ujn@qxe5O8fZXl3;Z5p%bK6}KsCVm*cdOKQb2-4k<{3Y;crl`I`&yQK"
    "spLShADuzCLbkr1N|M4A(2n8jzHdi$tTsw<e8_a%2VpV$XBS1<k?&ml-|4bmt-wfH6VKAb(#V9ci$0gusw+NDR9BdE"
    "0~Kv4ENy!4URC1!-w2>_<Du1KMxxCZsI67Hwjvq@1F!>oFtNH8!eJ9->{c5=-030Z#rC$rInMFxjbjGGuqd5N5)*ff"
    "T8%?>Sb%6121sR`_54;b|H};IRI6g|?%yV>Mb*BL8w-)29sfvL_bq<u7VY;l2HQY-qlnNMjFAc+^+czIhwUom0w_eD"
    ";x~(n@3X5f-0f9#LA7w1_o{`#pRG49H0hGM%4C(Q8_8{s*K_=Y3Tt^!#{7JXD7I=T6zBnQr+;!G{Q#h#TfrA!H`+)B"
    ";h|d2kX>Sjb^5;D?^pQlj&1*)O|2~of-<QwKx+se1(GXUTais7F$O)+^Ob^<xl#=DNEC|WJT9w6;v>O@3b94t<Erb>"
    "`QD1K>pqGfF|IjPHPbEHT<K)t>_|JTbTx+(Q8BOdo7ymnE<39+2u&PPff9RiN7O=<gb;M}(cLXN6-wR>ezK3(xntFx"
    "VK{+Me*R6&IrVR`68^7uc9J69i2>5+IhjawAo=}@`mQ$~ctuQ!1{5X|Zz#$a%FWWzb3}m_T6eRW*Y}3(p6^BX1k8ML"
    "<)lvxVjUhb|5YUSj{a4)@*8iAEeS0q3lhm$8Mp-LqbTs(kjpsfc*#54_vyk95eGzeXrXPHnFffWGRESxr2f5b=qIhH"
    "zo8Q~blMA--mjq3SG@=1AyUA3W&qafW^sJg)TjA_Ze*p$Yc5=Co-89yHLfp4?Kmn)y*atq-}n~2*h#i|)_2g@*t(dj"
    "65HF0iEVGID@A;_)_vMa!$uoXq8IUi`uXR0%OUpc=U9;!Hv6OANC@Q@W|x*G#B=t?D#p7F$m73PV}o>-)%(K4{1**A"
    "L1I|^fj`I96lFVvNCxr0p7USLw>nV4=S7pDKz*YO{@c(mz=j`ZkA>Ne0rUj6o|=<}4y&9^n_~u}x`o4YYpaG-2si>R"
    "<eY^fIa3Z+A&4-zr`Q2j0oF9LR1*>xf6irFmo>AFYkpP*L75F8?cN)E2@^{@k)u3sfv*n!M-UeZ{W4qkvK7+XHTZ8B"
    "s4fa|kKd8z)@Y*PN{!l2wK4NN>SqS~UYgeAv<T9+V))M<htXx!=8!<i9`8Y6xN-o^`mG3W$Upb)-d7W=F0H7y)~^pC"
    "pK2%yOWS78U9w8n&bv`v7H0BGcphd!x#f0W;4W)GRF(c?3j|{@Wt2C07s|{i$|^%+?e+5Vwyq_y#lg}H`C<x?3f$Vr"
    "zJ+@~X7Z2aVWwr`)!k!h>r%b5;@Nm~<_;AH&K~(<a8vtW_2BN&8hcC2jd(hJuDeVbe)F0ui^&C6HJzwASlrDft*QeM"
    "PtWVLp_YM&oQ!ws)pBB=ab;p^);_a46!j)-?$`D;*~}t?+HiJfjvccZZPc~y17dT`p*-r_^~DLKuiX2)>OK*ni02;U"
    "gqU|cMM@L}+t1Qs6LiVU*^>m=5jFx6EN4SmI?;Tv&fFWd#FNkS<!*-)A=SMex?6|NQR)YRqnhR@e1E%W9@2N{A#S@e"
    "1IdGakJkKAzZ#{M3tV9|Ol(6D{$BhY(oB^TQ@l!~_Iz79V<!FlRLtDNE;$F4lvTN+R)J{?bMt~@OHxH!+#~(^VWr*c"
    "w&S(Rh5w_Qs8=Noj7s1(pe`D{AMv}CROhfTrcG422~$l@2mX3yrBt48`?r8z9JPLATSk>;ai_m~2oKq@FrtO_u-RB+"
    "pT-^PZ)8B{LucFDAfMrZ<oS=AP_YGU{bAN68uZ6vCS=8GWcZA-@5Z^z<y$=Vb&6{iDQ*=#lS8^>RhRV8?3XD;l4FSJ"
    "a>R`EwN^FzI9rQO#bW7hUwN{X1R=p*Q#>aA1%rbJ5+TA%dF5a=8eHO_rt(!*Us+FK*pL@vRx5?U)fEcqPwHYk+h6Y5"
    "=j?@aa48qh`XfzQ`QPlWeR<IDBhtkB55xSsaogC>)0aNIR&FO{DxxQiopDrif&<Ax3jFofKHd2>?*hLXsUm5nFD^P0"
    ";9}<}Rp_0koP7_^$V>@wT>~d;-&Zgbavi&UF|38ZR-+guuWrBoY@XZDt!{Br5^xeW0yNrZILRm$veT&6tC}E;1>H`g"
    "P}U(c%@TN+%3U-%Wlvjz$m`-8vd+a+NrS1>8|k^}f^AQ~Q7Jk_OF`?fg5!LO)wMM0RicU9RJ3xW{36dlJ9%Y>1pFlB"
    "uggwPkZn5vLy;VH*iQnCpjZotYPiiU5t6A3bx4pt-=XP4r5e2amn^FeAX9Fu0=6xZ-lETwso!zx!f($yI9VJs>9Z|K"
    "GA?&!Y`1+v_UkT~2Zl_vtjEsHWj}~`AIEPH?{^mOL-PtZ`w;aTU!K6_O*fZpju;Jrn^ynAi1@pQ*_+(=<J3GnS0mh|"
    "rB`ai?|B|4_4`lv+a=>uGbeB4*!BvNfP&nPH*s|Usq@&h^mp9}&ZW*&uVw2c<p8zGy@&k_C4eS7reGNm7S>|Wrxx%3"
    "5^At0N1y-M!7x)wbAtOy)5O9okWH|yhg6ELP(-|t2t@H&x$QXO)K8|xlW^ygw1KILF|dUSr<t9Kkj}~_hXpu4W`ZJN"
    "-ktY9#5)K}#2dF=p4k~gj}UxmyLvrCX{2TDTZKw=eHDbmnQ##TY2b18A)rNgs>X7n&#Czc#a8Hiw>FIz0vpqsXzKMj"
    "hNG7BlE_L*(J!SfL=zM&m)$5bl7Wa$X26z(H41#0!aQZHN%Y2(BeNm6U1y_x@S|F%CuT9S)=?@sUll=$KWq$I?;emZ"
    "KBVkLt?`Gqvo-~KV=>GcfbbO`fZDS}6S0u7tAn~Gd@gLL$>z5?=e(2z`S#1f-Y@PbrW`jRsDnc84+5f=zSEC7{hYzz"
    "LWotU(HjmSLFnAEA#mHD{AMR0mVWd%CNWvwy2$Wi9;?OaKY>=D?{5-Mq~O)`j|=0#P^QU3eb!eU7a(|ofdSo>{`ET("
    "x-dH4VP@rm`wUqI@>)JE)IWWlhgof3E$F!fPIEF7$Ln^YK5+t>qZhetFEnOq;Z1}j4%NOIX7jlo%sFUy#R*kwDI-FB"
    "2m)yuFc}uBqPACo$TQ<*SXJ4c)$Vr9IhFWHzNJ89W*qK_FqCU`WO6#)nF{LK1c>JpN0^ZNwpzZ#67c)$P~XU<R%;>*"
    "Dqn%~eqIwW7Cx{xm|tlw;g?-{?A9O{9y>*8W~cTvVS3XIWQ*o3n%ad$v7$g1gE|v|=@v)8gSVtCRwA+SbyNiL!TrO<"
    "f)vuQ%Fc@-`2H3H)dQLYC2+6`uC>;<kDMfoqD5_bT<2m~+?B<Jzo7*gGWrmdX?FUVd4-zf#SN@E*eXya<0!J<@M&d5"
    "^k)3bu<}>*m13H$ZARL2068u&!yyMqbl<vE<;-+d1lalpsIfGTFwIO%8Dr>Lb7^(I-L@32Fm=7<O<qCOfb*5*o}HN="
    "pRYEgx&%MRvz36C(*Y;)$AFE7R{SSy48s|svV>egRT=TQYYF9gIYU?_EJTLs?Z#C_eMT9qE3GX)!DI}kW@ym47=sgj"
    "kZI+@-wyt!l^TqJXd1c_f_@SD_9YRpCDrvls6E%$L1N_Z<6^2SYbxBWl;=Q&)6BwBqCtc(?>BxvODFsPzpigta@@$W"
    "BpeSivTC8U+4StP%F4#-Gh#WPArL^25J5PFM=%(xN?CQcx@{I!yY5}8t*lq`5%X!|_ndnjAQjR=8Ij3g5P<vj`#6sa"
    "nXVAZ4K=XVkM0Lv>#008v@8&qmz2nV4%r+1zA&&BYfIP+1Nt8&!o%KV(^2cKP-F>Gk=rg5L)<0+PwX3&#LVEDoh=>r"
    "_Tp6(Jsw$IB#}p3+$&etw*{~oP2%9U6t3|~8uVE`UkS#VWxNKBG2ha3pv0M4h)rBE;~)u#v;2*G?yVeeJA6ByD92UN"
    "ppv!pJP>BTkY4p>bkWT${JVc^Unn*Vs#p1@ME;e1sy920pPcJeJ_|j^x+w>x;)lmlazWt(<~mc?Rs_d>in7Q&VF9?0"
    "KXGWGhVC0e&Nl`9(Mp@QW1plW<#@_<L}!`0+WsmfKCC6G-qi*vakOd~8*=S(lvfj54FI+Omw8wI1@vdZez5lfs?h=`"
    "I8zK&8KA9)*g!U{Sl!yEHl2%*qzU7rDvzyca2@AR-j-ZuiU5QbCqw{ZmO%HRux<bOIXyNMuW2FL40#TLMbW`s+-Ww*"
    "eRKz9UiXobtkike{NqBPDMc?eQ^}CHM%24yerYJKjaHNnITc#|&bv9DAPR5LhkTLH7Ldh43S9*|2kvKSjB8L%<Z>}("
    "6|#99N*T})7fBWp`9WZqN|l5365He_os<hP;Yw}A&H5>NLILE3uhKdWMKTrOC{nsH%QEHL>N%HF#&}7QM?lyJjZbwm"
    "``({TC|LC>h3=#bi8Lz0+z`p!ds{UxrtD8qf21f!9}+cCJfGxXqEhe9DJ-5nhtz~okB`9LWf7j%*ne?eqqAVN5j5>)"
    "6-^qFe`x%K+T|!Q@P`J_4vAs9c;#dQqChnkka@2J7O2Ulf`k+Wq^i5a@b|db8TO5)BDp0FV$q9XhTl^XJ1miEpxFPS"
    "rb^th$gu8l4Ahj~j9q?;$ezi)7mYhT(s&kx-Po7{q2yMqG$#n2+|~L|l(bYXA3(4vHSHW053MuY4_I=i6J?2bPP?x1"
    "h_s6I+$r+oe4hJdiut7N;_L+_XlCe?r?q9YI3~)|*;#WrTT#qL2!U{GGZmdkK<-!hEC0@eSi30lhTMnhci|+{H-427"
    "tQF7g-RwY?h`#D=B^A>>Qq?otjkD<z*UK0#mCd2kPY{>JP~dBgFdt@m6}>kXDpl+|RZWcwUhETU%^U%bv;_bIHAm_!"
    "=7G8Pn0_lEgcLkcvJdXx#)q2m5(f%O2>&<gKz@~khuS1^<?{EL#I&!Q;>ANCvN%9DX17~@_3AK!CT=+Bf1ec#=8qWC"
    "5V<9X*$*NpjX|gRuS4;#=ag?8Rpq3G`lV;okyi=9GH;k#oAL0OgtCxR@zt}53k^-R_&>%^0<}(^15Oetls%E52lwb!"
    "rY#A_{UoM6o$9adZ+ILTa8>Vqj6T&NTV*N6^-zI1Q?Q%Ugnyq1(Qj4V)PtNOad$L{-q;&I6WmbtrtpR}7<O^CSwVO*"
    "tzX0z1s1*RRp3nStv2KrV_O|fLnei@$WMZ@lpnJReXc6)W?eP1P1Rhw1~1H71=~=#mqn*|dv!@Fw2|<N@M-?={DGD6"
    "w36I*;e9)u&_6}&x8$}4Ok~egb>iDM%6Bf(luA@7qJD6A^Z-e5VvY4w_Tp!`NmUs^L1{=eE4A<~j$sQnQz%z>i$1YO"
    "`^jU>z?a-Aoh{|Wu@yskK8shje9U7wwrdV8VTmpsQeXS<j#AL-JmMBA2s~|Kee$uaq(iCw;P-beI@A~>{It5}um_%N"
    "<2bu@>JS?xWkZgmA$q1PkqRKXH?xY2^rk3LEC%!&N1f*I*}Y9ZG-uW0Dq{Ro5;TDXTbO>(11`e4RZi6!yR}oz$B^hv"
    ";6=!YmAZ^qx;O&qDTmYla@&KqptSl<7<9C}s(sI`qrTbDkV`e);hPdB@Am)#W^!^Ursg-RbL1=;h+_Iq(m~JzT8{;K"
    "u`gCstm{T$6pd;fd1+?GqQW%L@ho6wol!TiZZ*!ewVwLo;iW$nAwAoP(g2DDOGAZd26UZe4VKHd<-Y0bIJ#o^gSuDt"
    "t}C%OIHR;2KkWL|ce(b<3aD~hiCLVPo-9Nn%ZI}@8!5SjL{n8_WAm~nv~w-cmip>e_L^hYZMg9M79CQ=*HZV2sLQI2"
    "K-eBO=gY>qd(q)|I6E;pYu_}eg;T6zIX1vUZJd@l{y1rOZ-{TDKq7X^lt<e~Bdqyw+z;^kGeFqRHrw>tw1yTInC!9{"
    "wk!P^C!fYlo<-sfYDP*F(al1wx`JHS9r1fwU4`@a4;$)cWKfy2Ai{p+`hCJK0BNU)m4>#6fhkfnS9XcMJ2{RjBCmZp"
    "*=3=Be%@ml72zpOzrt{FwQjj^7yLj5b-*00cHHOhg#NVP>$Z^x66zF9xsAYJp7m$SE{M|C!qm{qbF&(IeGQp91_WH4"
    "X&0?{@ElcK@B$rKu<^y__+>dBpwsQHB@{8TVR{6ay08)}N|L8%t`VCUE2IFWfFALKKo+WYQt|Tq(0Spb_Z&R)#}>b#"
    "d||#n@h{#M7gmWTlV}gol&|+Xi~Su+*kT^=XM(=XzQG__qNhl=`Ec04=Sr>BWjaNl<6?!B%Ess|PTP2|LX0YORqtC="
    "&UI(PK*)PFE>KaR#VnV21cT23#G5>4Ol}-%j*PvX17;HGacWkupg2jms^cPSbgk6o-=w@ip+nkn)XP|$ozo7cn6Yc}"
    "HS%_+#qdEzdEI$ms<q^x60X+zZ<7B9r7}^RS;S&@v9?=;q}o;cXv0!i5I!8wsMmO`E6v`yBP4q;^aoAmFVPoqu4WF~"
    "1=e*&6CefP2Ch{CqGNl2n(OqeVV8UvX;B8wkSc#q7InhEJU{67jg4xmQITVU%<}pLS8BGo3&bO#BCx!hawBh(r`?C{"
    "TKV>`S$>hp;>>KAj?CwFoTC(Q9U(4A_f#)(oTc6D1f8A|pbGy4HEcC(+$WX&)8)w(cU<IQybAEQG)20HzPzfm1!URi"
    "g!i0ADcYgD_Y+v_JGQTjpSD2aq&1kF1SOGZaWAv2{r~~L1Z+EL+$a4DQ_k?E$I-e_eyG4S9<`qaa^5Ji&%fcB<@RNT"
    "j{O!ZCJmv_PX5#%4uCz})$Zb8t*N_{q?Rdw%$t-j;AnAk6TA6({Zy&L78YYenZ`~|&lCnjlC1lNh$BtB4c;!c40PLx"
    "Hqwo7LgILj%h0Q|q=>HA?hGORk1%(YJ?jzGPGzXHV&}dq-y?3v@LcKMtEKoH;XvXaLk#io$Wh~=#iCtQZAHIZe_rLj"
    "N{GL2k1D#6MKaN%9If3i_77thduq_!nHRvOJ4>i5kLC45yVK^z*#X<tbc7UmTt>9diHAu^&2n_7q+Ef@Ad=irUn@9q"
    "@K<?Y7j~i3iKqdA@F04iLn^QUG@to#v9k=dwvCt@DkccjJ-nZ1<dc0E_WeIH7k=L_o8=xvm+tY{faYL@ndrOyag$$k"
    "f>QV^166Km1Ri_X4*!y+<vY$4#dD-UAJd1OnB-P61?gS<Da&A86O!C_h0ON7zb@@$Mxk^hFfx7BV1sonO^Tnz@=T`|"
    "l2z$6(6cI#4yj^zw`N*Xqg|{IDEyZ2{eMPSu)0(!STUn?2y=O17<F2vy)@;hunF}G_AP=-NaaNJ0D2a*Ff86+**Qc%"
    "YfIg3tbya+2v4{!8AZN6r)bof^YLV|J!*+di@!#-GHDcR(xy?YeXbBe*>}i}4?MYzS?-FKi&2+!TyGnBfZuQB5kh&j"
    "5G^XSV`r69A1n57Ge??sAa7_m`5wE*M&l~G@ER@%gNS0pAMT3gIQ5QrU=3l-m_Ku_4UK%=0LVv`vcXzy;S~62l!bfz"
    ")>g##<SXe3I?}c(_W8Gsr5NgT%rrW=h#+BtHVF=%CmH&#v?XffFHh473natN2ac>Z#xoHI$?Z|9uNd?pCHfD{&N#^9"
    "_5F&Asq6ynt43i3+Kp{h;x6p=u+p@7btvW9>E&K)9VyUL1UH>GwnCK8_aXGIBsf?in)#v_Qi{1CjS-*hli9}0@l=ZY"
    "<4pb9OftbV<ykmjwfJ=_()3I_X7axzzZR?Gcq*$EeH+5)Mcv7zE7#J~Yez8gZug1bhXR^#W;+<yptzzFbxTmN?cm6("
    "M)gSg$?kBWAa9}{E)!pApz)gbe-}Hfv^Kjy9_Vcb*gThF<d^Sv{K*~e7aQ039J|4wW~k;4bF_Qfz7dEecjqZ0@#b-r"
    "?nqB6gkq>*78-K(vwc$kG{rSafki;}bN-PAOd*;K@t646!q3mrx9bU&w-07G`z`M7bSD$z55t<sR0v^njbbId^U@A?"
    "e_bdR@zXur;Zww^P0LLP=l4B?a_6;OrgyxMkPu#Op=sWa0`rS_`a+k{Q)}Yr;d8w<<HXigcI&EJDB{e)RVJj-I)d8{"
    "UN`H@R-w@O!LV3tIy%hF7ov}$k-9Z1GTb(7{sre3%4C$U*Tq#ceV3@yuz^;w#Hrx}K><UMMk3aGSZZ;Aai)cTV~&h_"
    ")s%+TnOAKGn~jPqMV5uEgvYO(b_X50eG?xCA_0Vy9HO;!L@~q7_RFq~O~+hN`O3@JE}`lk#NZ%^#f-fljB>*ZL4iLi"
    "AFZt;6JrD{GKxe`q+VaiW=sV{?2wX^;48vF+IhkmlR-4_9Fpd6B<LY_Q2f<G+<R@;O7aqKII@vU9@sRu$$wj}Wi`PH"
    "`N-L$n@j@l(pi3F#!9<^sOT@7;x@3~P?2~P?(SvO+fhQ-3vK((YZn=BD=2w>=i@K=y|uQVmS3Es(|`lu6Zuakp`<mj"
    "H>xTFHa(Th2jhTDdf@>0)VH%S=XvyW&<9+f0<#}hZFE@*<)oN;Wh+pDG=wF~TJ`32x2n<W$}}7Sn^u`CM%V?*J8##`"
    "cJ-jO&_kKLeXF2bNo1L~s-a`nUWV9)yn`ZU(7H*(xl!ubnJ<~x;1B$a=;chln^o+`L#3%vh9fN+v}ghAzU;zn<G*sU"
    "?Z->lcMC~D$NqxA*{ZBet9MK8Al;9nkxhCxNyvEkWRn0?uy{gcW=e^AE6$28fma?zvH5FDb=UUZVlGrS&l?9*4o411"
    "NVy50>U@1;pkxc@2Zgk?<w+mGFAus5^tU<hTNC{+v@@QYwQP2=tUSEdv`j$84pmSk9h_+5dnx4z6l*SPpojGGmyn&&"
    "iT9>PjZ+kn`cC{}Lhe6XQW5HcsPaHYTny(K6OF=1u8qmSL0BlgB1duaGB1@e1=6?jSK3Y*m+vzF`mpGfu-V|jic)#S"
    "Py}5Nrj1<ldC?IaS2j=)Fk9V~z!^*Yu%BJjs!Kzx{7It!PXbG}qzqZeR&(b_oTb3k;uD<HHQ~54yXk8KiI-5HD!*41"
    "9^}M0LdoM3bANeJGQxw$rkB)3p&#7Ho?kPed_uTR%V{Jo#I@(~s2d*5S$D#nN4kT~2j;`>TH;NUIpm`UmQsYC>;>YP"
    "sa<QK?!Y^CVU@P!tB`Cdc*aphusnJrwtP(-O3HAWlr*0uyzq+x2wkgi8YezDD27>8an4UJYeB`baEJd#6lsn+ROF`8"
    "XH^|kN!#t@&gC<dhr;EFaiWaUv^OZGJOUd#a0tf3t>7b=DI$tqg|Q7XGd5FyAd?yBNKpMJ>0`-^4Xqe%!j?ln(L7=i"
    "2qa#1@)%g}JvKvSy%Ey3lD~$J#H*ly-7Wc_p)`^wUeVK#N29?4L;NIkukFx!!u)rD43Sg22_c%C9^9+Y);CkGFFDjd"
    "PYu;%u`B_C{PS~&D5r*oRV^}v!ebp}(D6iH<wE)3$!08a89&aR5~wD72OmtAN|y1rO;O8s4Y$L@!>|y>N-YCDDSXtU"
    "1Poy;(aCO9SDS>wZ{KHhL&?zZr2hzZWY(!t0$~r(ZW~J?m}Qk;%?D&_5Kl^Ypu`qus8Gt)njlJ=mNps@LJohXUkAzF"
    "&!)Pq(-T?F^$L9-f%>3jdwNbv5g$dZSF+^`2$s>OWyb`}Qry&Gk?Mi^w}ggoz@zLUt=o1FVmXzA79MuENz%GWUvO+E"
    "x5|5tLpj2+;Q@0jca9x*cM;lbrXZzkWLz~=7=Zfderf|zH{`^AtALd>1M-I(RV6H0=n3Gs1Mxp_yZJ6q*pcI1axgvO"
    "b-Jr>wTL1l@8v2^hQRnPi)1qc)O`|#-tWFk!UG69NqZ-4sD689u}OWNLFY&gp;T9pM@u-h>)5)wt<7Kt{8Q2%j<bSY"
    "fY6_y{3E|OISB;^QR6x3D#CN_&KozifZ9pJs3g)a?6OdUztWZrOgas)g+QTDaEFw`ca$u*6gWBW1*P?3dV};ctAJ?{"
    "L1XEfZsIIfKGH_ojj{zG?3MuJShnc#0~a?FNIf*s^1kd8<O(U*w1MDshJrt(4k`WGBo_1EM!2mI4`z*^mQ-qG8qKOi"
    "kqtGcw$ntMe?`iBdL$c4lHMc7661xV9PtM2yQqW^AxijXPaRrF@sf_2&FTn|`c}>JwBFC|6#z1B>6scl+3TI@>R`Df"
    "o3l8;{`?#sJ<^)GsTw-n2w3abHm{9VioaJlgixCxYaEgW+=;@IOIeje$c|AT7G&S;KxMQVi78|;587tkg5p$%-_ZGs"
    "0p1AO*UQSK9@o|Ndy~W+#Dv+o{Ll{k?HFjFQTQ|y^tt5;;&#vv=}KtXw(9I6>Fq&rV?>5|vARB5r{KbuH^Yk`=&w`Y"
    "`4##;gR-u}DM1{84U}f|P{)e4@kLV&q3Q%cZ@ZG;Dbyl&OO1enR-@YkJ+e@878mxQ3IK1>U6Hnke!y*mUAW~s4R2#4"
    "(Cu8ybSd267y30q!{~wHlfRbTd?zlIU#T=#Xej(7mmDI~fC;CWa8{>B6eQp;_)F-xJldWKn{7e}ALBgveChnn8V@7U"
    "qpy()A9AdAh?)(ngi|oQ{UdNSg)&8KR(mLe!c$t7?lddsHbjnwUGr8Y5Oja*dO!F&ZoqV=CO{@Nid3qhIHpx4zu7WJ"
    "Ej#@!e80=$ki$=pSi)mawPD3eRX!EsfosbtI^jydWKqpq$8%@ZJImPn+upOA7)GRm*A}HTuK(!rg+H}jEE68=3dCIA"
    "JZB7c=bkgGY&l_G^K^4-V|B=T!Xg-<H@|VG5Hq9jJ63fba<n{iU8%iVb=8O=G%O145(;=47NuU%F1XUjklrGYp1F)6"
    "dm5^{<+bVj{!RzUUZpou4g|U%=dxzO>n>{2WgVKd<!=C^Lv%^XK57Wf@DKfwQzmi*b$n#_h;mf!Jp%A}2}fPK(mW9H"
    "yd@5&6dZJ;rflJtRw{JEXIO<`wx_&AbLIW%qDl&D!<Us9s)B2HD?|FpV<GL!VP%$*Qv6H^MGcd;snmlYB&^F?<*8I$"
    "jBqOl2KW_jD)C*fK08q|my7vWUiC(6@)t_M>S)1YMobl+4}BAm*WL`z)9<wlacti7D}j6Im&-%Tra_;cGM2R%ch{!W"
    "=L|r%T?}{PpheVDyry)IbvKU{<lb?#CiuI(a9p3|RBsn~5n1^9tE%J7g`=C(p=12bl2ylWV&9R!@@?b7V<DBA#6G_="
    "$!5#R4gx3RX8BRIDb9M}NVpjs==qzxGK*tmo(uw5Wid3a2-D$bNn%(4PEOL@Z_g^sn;vPbuJ+cQZvXNSdlY%duKtiv"
    "%=(Kt>4rC^le{QEgb(s62j4dg#@H9`XzbRv<{71}rq}^ZNf_9d{X>L$2u|UqgNyB0cCiT4?wK|F(l?@vxShZ~(I?iz"
    "6*2?VzQ03xD9K%UzAA#V)1HMWTA;7AQ)YhMkY;#V&;)iNZfq5KGUM2glykE7oSP4Gc~ipzNuJsFc!5A59d0Y!);-!3"
    "kcW5G9=<pb7Y3DiWu~zLBc;@<M^7SGNf#@9&J~&j5W>JG8u9=61-SuJkaTDkEv<VtKqmJvk-gx`qdM7_7lERO)2@=g"
    "RvgFj?22W<EG^NSoIvltehELBS468*|3>iL668Sa(t`o}W5m(C>3|&qGU3150mVu3zK5M$y4=Fes}PHD1FMo`1r^<q"
    "Px9^g1HMaInH<IkQW=GEH;hw<vBw9RR&xtk0%1`8H6#+{-iL_rRRT&+q*tsvB!q{kK%xq|=;2%a>Q++2UX}*P{gr=%"
    "u(gP9Rf|G~k%rN!NJI~UJprgO%=OCKr>*ZBf;wp+IfWgjkeZd+f_^YJUF{VO@9yk*7>6kIZ#Kd2g%@7dQAn5jUhh}s"
    "l}TW@q_kG^fJbwiuwN*qsW^(l%%vX?nv%7U?YA?q!~se=7eMAzLy1$g@q@S`O%_>QGv!{g7WteT$PwV4kM_!K$!%H~"
    "3qg1|pjl+iz5Z9uVHKP%Q_40IbpkwqsH7T6Q4K6KaRRW?jTIQx@sk4Ku1(31R>-u&lEAu+W2sNCoMNL&J`-JrGEmiw"
    "8vu>`89>>QQfGErNT{-f|3n?8In-ZmhX(1B8GN<qxrh4qzl&8b`;RUq<B)ptO}T);pf<M=?JLpug<CIz<;qX=3uxyK"
    "Vt<OmoXinH7w#w75tLAprO}cl*kZ`JaRj9yA5{0^Jx!9U!PC+<oM`Z0>EgIV*L>B+c$U%BDpVZ}CQ%}O2FVL+%sQqL"
    "E1bzRl?1mMpPNW4$%s~T;mrdQO{K|38_4LreV?07cj-v1i9fUB^^aIxJ&pv8yFt9$%J7P?qAzUL%{bD>W2m7JO-F8G"
    "h#({G4$=|=@D0)n<(aE}e@`o3(Z`ye9v>8D48bTI&R|_jN|GO>`TjEpNdjqun8DLXF0|Meu{*hj0hl%ra9))(d#nJK"
    "&|!1pm-)cnp&}J}5tsJ8dCLIJ5{~yu&2F-mjud(<`<~Qt+Mp}<tLAmw+p`;WNcmtS*6au70QnotpGqCn0dzMSkSO}="
    "+^A`-qs$A4_r=t9k=#b$E>-|`V%F|wG@>)O2R^!DWE|M1^DBe<PKlOA$-`ZN6<0JNX$Er(u=xL^9_`=0+%bNiIi^is"
    "u7Yf8%R1x+NKA+(>uU}cDZemduCiyg`G_*jFGm~M-RY5q(-)73Eug$5&N8RNwh;2az;{6PL8SqYP3CVh;VL^hOtbWO"
    "8%OKD%dtW}*-}wW?U|>@uSHBg5;n;c*rK<$?4k#*R&-lVTQFg9b>k;CH3*5F1lmS}^y_Ma>Rgb1PvPXp@FG`$j5x~?"
    ";mVkJqC~88rmaZ)cu!>7^$}4yX>Y-@Por<h$yK?W#HEH=@>zaCU$zHYwSi9xiU#RFVTan+bz6M|_?cF<E8!8)3)&7I"
    "W8Fyi8SoesTc1jgwxl&I>GwOH$ME!u7DB0z)udP0zjHL6>uT2QfZ}=iN2v$S-!E#B*Do|+jGGZSl=o%%MHEL*-`<!@"
    "l4dVwd|5RYyc3k*vh&P*Na<5)qx{Q$wN9v(Q0Yuv<0HYB>AI+y{pgA5=SxGOkJ4VLYj6*d=tyMQOt~~ZM<Gf|CFg<5"
    "SB!&7r-xJa`&>oVqWq^$(Fcz2dQIk>RQIYyF@J3K`O&s;QB2}vlAChM?qE#ewkvv9PuCEEC+VCrJS?kP0id~u#M69f"
    "hC7z0d&POG^wRK@24&u~)=SbMg`S<dVt;46#zqc=P{}LZ9rs{_j6~AanEm*J>3)U(R9{pt?ZcMXPOY`c?WXQ77x_9<"
    "s!sqy9Oe$yP*|eB+{pol4CJrkr;W9%X>wP#RF`4A&oG93ys?$oLxyd|n_$sepyZ(%oJ!Qz`M^gW){t_(Y1^G$tiao@"
    "+W!-<NqW1_?eu7_QoM3Og4g3~?~|XT>%&43u6=9T%?$;Yo2gm9!g`M73p<05ZQMC_u<o`?M*ZY+4S8T42c3|=gbJ{$"
    "%KigklV2~|^k7Ha$4a^>`rx0x+gvd$tCG~ECr|AJ;nncujH()jz8Gk*fl8Xgr!|xbhj&O@e~GUSdsD%+usq(_G?!6N"
    "Eb^!-uVi*JJJ)~Dmw#7P0Cz0+pyJw};c<ksNR&C!7vSq+=RNJm%1<-~+UcL!>J1g#v<MYoj`B63+e$9!i940!(TGsr"
    "*4CYLm9ih?>b;O89Ezh6y^d%Ur;<U$0b)p!nXLeNMqpARPox}CxQKsoS-GcIHlYFF3+mwbNhDV2$*}lDp~-$JFYwoW"
    "TAW(beug;JK$-ICJx-RLc2fmD=*vT7u28<GUg6`d+Z+eiYAKJ2HJ|)xb>B;faG)uWf@!C6i!u*4kpp)Lo0nzfx9>yR"
    "RUUaFE92&~fF%A^PPfQmSL}1Hsw32n_C)tSF(t&xezFA7W*;vkZLwTV6^M{QasBg(zt?#v=Mh^SWt!B2fXv;yi4K*J"
    "#6d^87>5$zGpK-WvF&#YlR_>di#o*mQl3uJ5xO%E&eq{<+(Xj<Zebsq!s)d~V8?bc=2Il(ga<FZ54AX<2hz$v_On1G"
    "+9k=8zT^Mhty$}4^U4KQaxLeY*<=HBhMbITehFnmxQ@>TL|?r}#JI0rf+nvbuJPkER8v;zFOdr~a|mpZyn+tQ&l{!2"
    "KcPqQJA<6l^8=qDI<LI=E3_mA52w+^WrHOwd5(E>D}wkT%AqYKU83jiC!6m;0HJ|Q;;A(hhFRCgHyV?I=$C&N?>zv6"
    "Cj8-M%r{;|E+>1@kCkz-pA8Yk?*L#9<;c$~X`f~1MXx#x*2L38y{|mH7u+rR(*{d^jiTc;HXTWmlnYOUn%b`_@~A${"
    "6g)a8cgSM<mGSEZAg)45NW(ggt_AD(8^ap;EUTQz6un9DsavT1997@Uk7TbR#Za<0D&^P`JE8TQt66I+O&mRsaCZJ5"
    "ElA3}_q1UE<mzYLNZF}{QX8Du`g&!U+BQ+)tWk_7+T&M-#rDvUzqHa<nkYsYJI`B=C+@)bB2ZoSs<I+apuVFH0lGxs"
    ";MnxXraddCY~S)zhKfMH+|rph97}TbUA26W%%2xt%j#P76PzGMl8W_Fh5%S(F~p4**a?gH&N2DB?chgIx=HU!i1*iq"
    "XQ&LWrm;Fwj$FX%U-hS<h2zGMmDvwx_+imS4rh_c8*5&7H((cRmvpNDV@r=}TVWH&f%WCYLy#Aj96?o&j&Gh83UVoX"
    "B7Kx1G@A<sb)bMugckPjLMvlB>6Yq_)L`Wo9YwWrQ}A1w3H7hgs#zCJHW%wS3lx@lD3Gi>CI7L5rAT%W6YQZWMfYzc"
    "JQs?$kc2<srl&P<abgM*4Wtfwq41;@?Sh7^0mu{>>P&5s7MH!Orvkf3%)<=!i*Yr!V_#nQWkEq&y`g@%s^G(jac17j"
    "JrRR6m1;uga_ug6Xr-zs6mcjtO+yiJylv_iVKv=Y8)LY+GAR^4d-K3%>;v}rbL?@e_2|Ear(Cvh8LOZRN~fpK-xZ8!"
    ">h#n{GtsS@@9MS9bin0>6h}YwEa`FA!kH&D6><El`7w1%Nt`SxbDB-dGDzQn_$wuM-emGkuHQJoH)?f(;8TkMU@UQ="
    "PwG_OEC>+P&=;*FV825PQE8Iic#8jpj}L@Q`GvJVLp44+7h3czESJeg70#n}2!?<{cj+2iHSWgcmb6uc{t9;SQ3e4h"
    "sO#u^hNc9}Wao<}8GxkYUFv4Zk|i>$jKMX=35_yNooZDG<r=m*oft#l^EGNY2Zcdr?{Qev{?aHub;Tqea*gi9&*Nkd"
    "3!HHZsh+_Y!(}#*Ny`aA$)1<QHkYIUjT91U{v0I_r6u>hmKWGjt71SiusdzfkSPp%O5a_ZAqqCx6!IcCX<7s@lVw|8"
    "EK-q*=b|04@UUM>ID9RpnATyxhHRs_$gnrm2jh%TCbS?WCTr4%jBP{SQVb0-C9^UHRrgrp5gw9%jq0u0qspPUHl6R-"
    "-YdXUcr^bZGDzV%{31XVKW@}g2h`IP1)?+8gI1b4p3c2uQ?=T519UghzXwE^H(o!XYEB4)WP33|Lvw~Y#|l=4N`gpH"
    "FBZXU&<L>_R3v3NjdKvrg%~XAbL=A#?5uyT5dT6(N$v3FsTdCr(_^d$L{epBsqP@*5BEmGqr%#rls+aYDO9FVt6Jg?"
    "9=v-cY(xHr29C*D!VXjx<YAR>+)H~>&JfNV`>jawUXs6mC(#Q%7}FGqKDPrHU0W5<9`$ts(3Hx<CPnB^eHPiiM{%fC"
    "%PgGl3o~B|&9AE!z+ko9&%!WpCtfNpL8n;oAyAIiKr&ucs_IC7)Y8H8kAZ>(;VUx*%w8IVdjWd`86I+@>q6-Z)q%=j"
    "*uuIrnnK9@3hzWCbfy32)S`VPR@;5gA%1fIe78E6xD#&KiC-X7W^<DpLtUsj@DYd?`ZmDmay+)=jw5`WEzFCUCMEYm"
    ")nk$-r{o`BgtO66W1D8AFAZu5;rfI>&^X0>-E7G=h3XxIPxz3*XPt)!t=^$RX-?>7WS5T6%2<Mq0(yXL`0jrf;avMu"
    "mS6NGi*b7`UL+A_2=r;lZ~p!rLFoXxu+MG)_@T9KM{LRD=6pQf)i^R-F;gRp3=)-L7nB`WUZ#t#4K|5vftX>Ub(d(2"
    "Nc+Qz1R&PR=}74mb_Q6?(L69y2wJr=r#9&mJtQ$8By?<?mRBvmqFA|qN@KH*unB&gL;N`5!D?#_9o`eEtC}_$72&u7"
    "Fgj0f)7r0&g*z3y$Z0xz87(3+m(8_FCIp(fducQjxM6zNuh6zhZl~s0sse)(s_;Qo|EH$sIDYd6XiASUy&#wjFVUF7"
    "o*aRn<bPDZ?Y(*upZObwz2BU5j!j8eX|FS2$#^e0dQhp7N#_2EQ9VWH!{~%KvE#^&psE}!z|D=FQqD?`(`vQ-Hn9~4"
    "qdQuwQh;nCpfIx#C^?rB78^FZ>y-}kbuHeI{y3KxO4b027ead>%pdq#qHN|)7JojI8DCp>6pN~_eyAQc4M<ZQWP8$y"
    "Mck`4G1;AtAcD-COv5dNFmc0aGI|A{6E;IlLJrb2D;Ze8f1{|oY80!QTM?GTndUuRa~NsjgH(Kb)EvC9ZH{XXXF*Fy"
    "4Ti0a_KT62x_HI|Z;OFqh>fptjt}MNQlx!~n_R*3vqSeAW`{^Z4X|N59ar2T*GWA32zzfV6<0UiY7M9;@S#+_Wil`L"
    "2k2obzjlP@cJyW)B@OIQ)Q1@U4B{mN4mw%(<TS%Y3}0<Xwu+J;XMRFZedKK0udOaqMTaJ{Of@SsB{^}!gvO7dlEHz*"
    "TpXo|gH*n|T(FM9UJiF}^Inz{CY~;&b~3hSS40I;a|#%p$_X&dDijNPG&{PL=Lbr@YID*L%x`D@S%6KKYA<1;Ey9g@"
    ">rw>iCs%Za*Z_e5RKFq`2vw!l<%XE|7M(rao)V@D*-(U<rvsS2G7(Nbg<m^~;fyo-J>Yfe@rES?#Ec^!io?UOVEpT>"
    "4CL^{YYiiiqL8b2M<wD;C;JQiGwchSGwsX$wTZ+&@)k)5g400yA{W$|`$EWmevm5~{Dp1&lf~JTP>zsfbhV9))!T83"
    "ckjaJGE^Km;wQK`sQen<m*6P)&?UIDY7pS+wiG(C>pbKW!zXW(C$W}!3cC=p+ID(0Rec-1WrY*e2eUZ;JtKF98VpDR"
    "{b^z?XX>qPU^Bs&g62}~c+$?@Ydhfcx!Z^jpA1~kl^RgEPC2AuSxMIC+zw<+28%&_UjQIXu5GiYUqXof{xY;@E>PvS"
    "665;+0dwcd0s"
)


def _decode_semantic():
    raw = zlib.decompress(base64.b85decode(
        "".join(_SEMANTIC_BLOB.split())
    ))
    table = {}
    prev = ""
    i = 0
    while i < len(raw):
        keep = raw[i]
        i += 1
        j = i
        while raw[j] > 1:
            j += 1
        word = prev[:keep] + raw[i:j].decode()
        table[word] = raw[j + 1] | (raw[j + 2] << 8)
        prev = word
        i = j + 3
    return table


_SEMANTIC = _decode_semantic()
_SEM_PERSON = 1 << 0
_SEM_PLACE = 1 << 1
_SEM_LOCATION = 1 << 2
_SEM_NATURAL = 1 << 3
_SEM_ANIMAL = 1 << 4
_SEM_ACT = 1 << 5
_SEM_TIME = 1 << 6
_SEM_VERB = 1 << 7
_SEM_PRIM_PERSON = 1 << 8
_SEM_PRIM_PLACE = 1 << 9
_SEM_PRIM_LOCATION = 1 << 10
_SEM_PRIM_NATURAL = 1 << 11
_SEM_PRIM_ANIMAL = 1 << 12
_SEM_PRIM_ACT = 1 << 13
_SEM_PRIM_ABSTRACT = 1 << 14


def _sem(side, bit):
    return bool(_SEMANTIC.get(side, 0) & bit)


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
            and not word.endswith(("ss", "is", "us"))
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
                and not piece.endswith(("ss", "is", "us"))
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
        and not (
            # Latin -us/-is truncation stem (B4-R32a):
            # statu / campu / viru / axi / diagnosi never
            # inherit attestation from status / campus /
            # virus / axis / diagnosis. The +s form is a
            # singular, not this stem's plural.
            form.endswith(("us", "is"))
            and other == form[:-1]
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
    "sign", "logout", "signup", "assign", "open", "block",
    "new", "expir", "suspend", "able",
)
_LIFECYCLE_BARE_ROOTS = (
    "replac", "rotat", "onboard", "offboard",
    # lifecycle verb paradigm (B4-R31a): renew / expire /
    # suspend / disable / terminate / cancel / lapse /
    # void / deactivate judged by root + derivational
    # suffix generation, never by inflected-form list.
    "renew", "expir", "suspend", "suspens", "disabl",
    "terminat", "cancel", "laps", "void", "annul",
    "rescind", "deactivat", "reactivat", "prolong",
    # credential state-transition paradigm (B4-R32a):
    # revoke / invalidate / supersede / retire /
    # withdraw / freeze / block judged by root +
    # derivational suffix generation (revoked /
    # revoking / invalidated / superseded / retired /
    # withdrawn / frozen / blocked / cancellation),
    # never by inflected-form list. The class is closed
    # by function: a verb naming the end or suspension
    # of a credential's validity.
    "revok", "invalidat", "supersed", "retir",
    "withdraw", "froz", "freez", "block", "cancell",
    # State-transition paradigm by function class
    # (B4-R33a): annul (quash / repeal / overturn /
    # nullify / abrogat), refuse (reject / deny /
    # dismiss / forbid / prohibit), destroy (eras /
    # undo). Ordinary terminate verbs (drop / kill /
    # finish) stay descriptive (pin_drop).
    # Each root generates its derivational paradigm
    # (bare / -s / -ed / -ing / -ation / -al) in
    # _lifecycle_binds; no inflected-form list.
    "quash", "repeal", "overturn", "nullify",
    "abrogat", "reject", "deny", "deni", "dismiss",
    "forbid",
    "prohibit", "eras", "undo",
    # Annul / refuse / renounce function classes
    # (B4-R34a): the semantic core is closed by
    # function -- a verb naming the end, refusal or
    # surrender of a credential's validity -- and
    # every inflection is generated by the paradigm
    # in _lifecycle_binds, never listed.
    "vacate", "halt", "cease", "extinguish",
    "abolish", "dissolve", "overrule", "strike",
    "struck", "countermand", "retract", "renounce",
    "repudiate", "recant", "waive", "forfeit",
    "relinquish", "abdicate", "disavow", "abjure",
    "forswear", "veto", "ban", "bar", "outlaw",
    "rebuff", "spurn", "decline", "refuse",
    "surrender", "abandon", "scrap", "cede",
)


_LIFECYCLE_ROOTS = frozenset((
    "quash", "repeal", "overturn", "nullify",
    "abrogate", "reject", "deny", "dismiss",
    "forbid", "prohibit", "erase", "undo",
    "vacate", "halt", "cease", "extinguish",
    "abolish", "dissolve", "overrule", "strike",
    "countermand", "retract", "renounce",
    "repudiate", "recant", "waive", "forfeit",
    "relinquish", "abdicate", "disavow", "abjure",
    "forswear", "veto", "ban", "bar", "outlaw",
    "rebuff", "spurn", "decline", "refuse", "unsubscribe",
    "surrender", "abandon", "scrap", "cede",
    "revoke", "invalidate", "supersede", "retire",
    "withdraw", "freeze", "block", "cancel",
    "renew", "expire", "suspend", "disable",
    "terminate", "lapse", "void", "annul",
    "rescind", "deactivate", "reactivate",
    "prolong", "replace", "rotate",
))


def _lifecycle_stems(other):
    """Reverse derivational paradigm (B4-R34a): strip
    inflection / derivation suffixes, undo consonant
    doubling, restore silent -e and -ify, so every
    form of a lifecycle root (nullified / vacating /
    countermanded / banning / vetoed / strikeout)
    reduces to its root without an inflected list."""
    stems = {other}
    for suffix in (
        "ication", "isation", "ization", "ation",
        "ition", "ution", "ment", "ance", "ence",
        "ity", "ing", "ied", "ies", "ed", "es",
        "er", "or", "ee", "al", "out", "s", "d",
    ):
        if other.endswith(suffix) and len(other) > len(suffix) + 2:
            stem = other[:-len(suffix)]
            stems.add(stem)
            stems.add(stem + "e")
            if len(stem) >= 2 and stem[-1] == stem[-2]:
                stems.add(stem[:-1])
            if stem.endswith("ifi"):
                stems.add(stem[:-3] + "ify")
            if stem.endswith("i"):
                stems.add(stem[:-1] + "y")
    if other.endswith("ied"):
        stems.add(other[:-3] + "y")
    if other.endswith("ying"):
        stems.add(other[:-4] + "ie")
    return stems


@functools.lru_cache(maxsize=8192)
@functools.lru_cache(maxsize=16384)
def _lifecycle_binds(other):
    if _lifecycle_stems(other) & _LIFECYCLE_ROOTS:
        return True
    if other in ("strikeout", "struckout") or (
        other.startswith(("strikeout", "struckout"))
        and other[9:] in ("s", "ing", "ed")
    ):
        return True
    for prefix in ("re", "de", "un", "dis", "counter"):
        if other.startswith(prefix) and (
            _lifecycle_stems(other[len(prefix):])
            & _LIFECYCLE_ROOTS
        ):
            return True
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
        if other.startswith(root) and other[len(root):] in (
            _ACTION_SUFFIXES
            | {"e", "es", "al", "als", "ion", "ions", "y",
               "ment", "ments", "ity", "ance", "ence",
               "ling", "led", "ler", "lers", "ation",
               "ition", "ution", "en", "n", "d", "ee",
               "ees", "or", "ors", "er", "ers", "s",
               "ing", "ed"}
        ):
            return True
    # Verb-class paradigm beyond the root core
    # (B4-R35a): the lifecycle class is judged by
    # derivation, not root membership. Negation /
    # reversal prefix derivation over an attested
    # stem (de+frock, dis+allow, un+approve,
    # ex+communicate, over+throw, for+swear,
    # with+draw, inter+dict, pro+scribe, ab+ort),
    # irregular past/participle shapes under such a
    # prefix (withdrew, undid/undone, overthrew/
    # overthrown, forsworn), and regular -ed/-ing
    # inflection of an attested verb stem outside
    # the descriptive lexicon (blacklisted,
    # embargoed, purged, recalled) bind by paradigm
    # whatever the root. Descriptive-lexicon forms
    # (calling / warning) release. Bare derivation
    # suffix classes -ott/-argo/-urge/-unge and
    # -ize on an unattested stem bind the same way;
    # residual, recorded: an ordinary verb in
    # exactly these suffix shapes binds with the
    # lifecycle class.
    if other in _DESCRIPTIVE_LEXICON:
        return False
    # Negation-prefix paradigm (B4-R36a): non- is a
    # negation prefix of the same class as de-/dis-/
    # un-; it binds over a compliance-class stem --
    # an attested verb/nominalization stem in the
    # -ply/-form/-ance/-ence/-ant/-ent derivation
    # shapes (noncomply / noncompliance /
    # nonconform / nonobservance) or a lifecycle
    # stem. Ordinary non- compounds over a plain
    # noun stem (nonprofit / nonfiction / nonsense)
    # release: the stem carries no compliance
    # derivation.
    if other.startswith("non") and len(other) > 6:
        _stem = other[3:]
        # Inflection paradigm over the non- stem
        # (B4-R37a): -ing / -ed / -es forms reduce to
        # the compliance stem (nonconforming ->
        # conform, noncomplying -> comply), generated
        # by paradigm, never listed.
        _bases = {_stem}
        for _suf in ("ing", "ed", "es", "s"):
            if _stem.endswith(_suf):
                _base = _stem[:-len(_suf)]
                _bases.add(_base)
                _bases.add(_base + "e")
                if _base.endswith("i"):
                    _bases.add(_base[:-1] + "y")
                if (
                    len(_base) >= 2
                    and _base[-1] == _base[-2]
                ):
                    _bases.add(_base[:-1])
        if any(
            _base in _ATTESTED and (
                _base.endswith((
                    "ply", "form", "ance", "ence",
                    "ant", "ent",
                ))
                or _base + "ance" in _ATTESTED
                or _base + "ence" in _ATTESTED
                or (
                    _base.endswith("e")
                    and _base[:-1] + "ance"
                    in _ATTESTED
                )
                or _lifecycle_stems(_base)
                & _LIFECYCLE_ROOTS
            )
            for _base in _bases
        ):
            return True
    # -ied/-ies inflection paradigm (B4-R36a): the
    # y-stem past/participle of an attested verb
    # outside the descriptive lexicon binds with
    # the -ed class (mutinied / nullified shape);
    # generated by paradigm, never listed.
    if other.endswith(("ied", "ies")) and len(other) >= 6:
        _ystem = other[:-3] + "y"
        if (
            _ystem in _ATTESTED
            and _ystem not in _DESCRIPTIVE_LEXICON
        ):
            return True
    _neg_prefixes = (
        "counter", "over", "inter", "with", "for",
        "dis", "pro", "de", "un", "ex", "ab",
    )
    for _prefix in _neg_prefixes:
        if other.startswith(_prefix):
            _stem = other[len(_prefix):]
            if len(_stem) >= 2 and (
                _stem in _ATTESTED
                or _stem.rstrip("edning") in _ATTESTED
                or any(
                    _stem[:-len(_suf)] in _ATTESTED
                    or _stem[:-len(_suf)] + "e" in _ATTESTED
                    for _suf in ("ing", "ed", "en", "n")
                    if _stem.endswith(_suf)
                    and len(_stem) > len(_suf) + 2
                )
                or (
                    _stem.endswith((
                        "ew", "ewn", "own", "orn",
                        "one", "id",
                    ))
                    and _stem in _ATTESTED
                )
            ):
                return True
    if other.startswith("re") and len(other) >= 6:
        _stem = other[2:]
        if _stem.endswith(("ed", "ing")) and (
            _stem[:-2] in _ATTESTED
            or _stem[:-3] in _ATTESTED
            or _stem[:-2] + "e" in _ATTESTED
        ):
            # re- derivation in inflected form
            # (recalled / reversing); bare re- ordinary
            # words (research / return) release.
            return True
        if _stem in _ATTESTED and _stem.endswith((
            "call", "verse", "voke", "scind", "peal",
            "tract", "nounce", "pudiate", "cant",
        )):
            return True
    if other.endswith("ed") and len(other) >= 5:
        _stem = other[:-2]
        if (
            _stem in _ATTESTED
            or _stem + "e" in _ATTESTED
            or (
                len(_stem) >= 2
                and _stem[-1] == _stem[-2]
                and _stem[:-1] in _ATTESTED
            )
        ):
            return True
    if other.endswith("ing") and len(other) >= 6:
        # Ordinary progressive -ing (B4-R36b):
        # starting / ending / talking class releases;
        # -ing binds only over a stem that itself
        # binds as lifecycle (blacklisting /
        # embargoing / purging) or under the prefix
        # derivations above (recalling / reversing).
        for _stem in (
            other[:-3], other[:-3] + "e",
            other[:-4] if len(other) > 6 else "",
        ):
            if _stem and _stem in _ATTESTED and (
                _lifecycle_stems(_stem)
                & _LIFECYCLE_ROOTS
                or _stem.endswith((
                    "list", "argo", "urge", "unge",
                    "ott",
                ))
            ):
                return True
    if other.endswith(("ott", "argo", "urge", "unge")):
        return True
    if (
        other.endswith("ize")
        and len(other) >= 7
        and other[:-3] not in _ATTESTED
    ):
        return True
    if other.endswith("list") and len(other) >= 8:
        _spec = other[:-4]
        if _spec in _ATTESTED and _spec.endswith((
            "ack", "ite", "ay", "eck", "ish",
        )):
            # Deny-list compound shape (blacklist
            # class): a colour/deny specifier on list
            # binds; ordinary list compounds
            # (playlist / checklist) release by
            # specifier shape.
            return _spec.startswith("bl")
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

# Compound category algebra (B4-R31a): a two-segment
# compound subject binds when the specifier belongs to a
# credential-context category (access / channel /
# biometric / device / finance / entitlement) and the
# final belongs to a device / anatomy / access category,
# in either order. The categories are closed by
# function, and cover release never depends on whether
# the final happens to sit in the descriptive lexicon:
# parking+beacon and beacon+parking bind exactly like
# parking+sensor, while a descriptive specifier on the
# same final (index+card, water+gate, heat+wave,
# elbow+pad) releases by descriptive cover. Weak finals
# (pad / tag / chip / stripe / bell) bind only under a
# credential-context specifier and release in a common
# lexicalized compound (doorbell).
_ACCESS_SPECIFIERS = frozenset((
    "parking", "video", "entry", "smart", "access",
    "security", "admin", "guest", "staff", "visitor",
    "member", "account", "transit", "campus", "charge",
    "pay", "cash", "surveillance", "camera", "lobby",
    "freight", "service", "emergency", "personnel",
    "employee", "customer", "client", "tenant",
    "resident", "patient", "vehicle", "driver",
    "parcel", "package", "credit", "debit", "payment", "chip",
    "billing", "checkout", "bank", "door", "gate",
    "student", "faculty", "vendor", "contractor",
    "delivery", "shipping", "warehouse", "factory",
    "office", "building", "facility", "property",
    "hotel", "hospital", "school", "airport", "station",
    "metro", "bus", "train", "ferry", "meal", "fuel",
    "health", "insurance", "work", "city", "travel",
    "boarding", "national", "citizen", "library",
    "harbor", "highway", "toll", "plaza", "museum",
    "theater", "stadium", "clinic", "pharmacy",
    "bar", "loyalty", "membership", "prepaid", "tag",
    "mag", "prox",
    "phone", "mobile", "cell", "telecom", "radio",
    "satellite", "web", "internet", "online", "remote",
    "cellular", "wireless", "broadband", "fiber",
    "cable", "antenna", "broadcast", "podcast",
    "webinar",
))
_DEVICE_FINALS_R31 = frozenset((
    "beacon", "locker", "cabinet", "checkpoint", "module",
    "unit", "post", "tower", "exchange", "switch",
    "modem", "grid", "tunnel", "cable", "path", "route",
    "panel", "valve", "meter", "antenna", "repeater",
    "controller", "actuator", "barrier", "bollard",
    "intercom", "turnstile", "microphone", "speaker",
    "monitor", "printer", "keyboard", "doorphone",
    "watch", "phone", "computer", "laptop", "tablet",
    "stroke", "ring", "chain",
    "band", "screen", "display", "console", "handset",
    "wearable", "dongle", "pager", "kiosk", "terminal",
    "sensor", "detector", "router", "gateway", "portal",
    "server", "network", "cloud", "bridge", "channel",
    "link", "line", "point", "box", "room", "space",
    "stream", "cast", "sync", "mail", "talk", "meet",
    "chat", "call", "wave", "share", "connect",
    "central", "forum", "group", "session", "node",
    "beam", "hub", "dock", "booth", "station", "reader",
    "scanner", "stile", "badge", "lock", "gate", "card",
    "scan", "cam", "fob", "door", "id", "sim", "com",
))
_ANATOMY_FINALS = frozenset((
    "forehead", "temple", "cartilage", "tendon",
    "ligament", "muscle", "elbow", "shoulder", "knee",
    "ankle", "wrist", "neck", "chin", "heel", "knuckle",
    "scalp", "tongue", "ear", "nose", "toe", "head",
    "bone", "skin", "thumb", "finger", "palm", "face",
    "iris", "retina", "vein", "voice", "gait", "pulse",
    "breath", "heartbeat", "body", "eye", "hand", "foot",
    "leg", "arm", "chest", "back", "hip", "jaw", "cheek",
    "brow", "lip", "tooth", "nail", "hair", "blood",
))
_BIOMETRIC_SPECIFIERS = frozenset((
    "thumb", "finger", "palm", "face", "iris", "retina",
    "vein", "voice", "gait", "fingerprint", "biometric",
    "knuckle", "heartbeat", "pulse", "breath", "eye",
    "hand", "wrist", "body", "tongue", "scalp", "heel",
    "chin", "neck", "ankle", "ear", "nose", "toe", "head",
))
_BIND_SPECIFIERS = (
    _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
    | _ANATOMY_FINALS
    | frozenset(("we", "whats", "tele", "web"))
    | _BIOMETRIC_SPECIFIERS | _DEVICE_FINALS_R31
    | _CREDENTIAL_KEYS
    | frozenset((
        "gift", "license", "serial", "magic", "voucher",
        "coupon", "promo", "subscription", "entitlement",
        "wallet", "user", "session", "device", "hardware",
        "sim", "fob", "dongle", "pager", "auth", "login",
        "identity", "credential", "password", "secret",
    ))
)
_STRONG_DEVICE_FINALS = _DEVICE_FINALS_R31 - frozenset((
    "reader", "card",
))
_BIND_FINALS = (
    _DEVICE_FINALS_R31 | _ANATOMY_FINALS
    | _ACCESS_SPECIFIERS | set(_HEAD_CLASS)
    | frozenset((
        "gift", "license", "voucher", "coupon", "promo",
        "entitlement", "wallet",
    ))
)


@functools.lru_cache(maxsize=16384)
def _category_pair_binds(other):
    """Access/device category pair in either compound
    order (B4-R31a), judged over two-segment
    segmentations. A weak final in a common lexicalized
    compound (doorbell) releases; every other category
    pair binds whatever the whole-word attestation."""
    for _spec in ("we", "i", "e"):
        if other.startswith(_spec) and (
            other[len(_spec):] in _BIND_FINALS
        ):
            return True
    for segs in _segmentations(other):
        if len(segs) != 2:
            continue
        spec, final = segs
        if (
            spec in _NATURE_SPECIFIERS
            and final in _ARCHITECTURE_NOUNS
        ):
            continue
        if final in _WEAK_HEADS:
            if spec in _BIOMETRIC_SPECIFIERS and not (
                _is_attested(other)
            ):
                # Lexicalized weak-final compound
                # (handbell / doorbell) releases by whole
                # attestation; unattested biometric + weak
                # final (thumbpad / handpad) binds.
                return True
            if spec in (
                _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
            ) and not _is_common(other):
                return True
            if spec in _CREDENTIAL_KEYS and not (
                spec == "key" and _is_attested(other)
            ):
                return True
            if spec in _DEVICE_FINALS_R31 and (
                not _is_attested(other)
            ):
                return True
            continue
        if spec in _DEVICE_FINALS_R31 and (
            final in _BIND_FINALS
        ) and not (
            spec in _NATURE_SPECIFIERS
            and final in _ARCHITECTURE_NOUNS
        ):
            if (
                final in _DEVICE_FINALS_R31
                and _is_attested(other)
                and spec not in (
                    _CHANNEL_SPECIFIERS | _ACCESS_SPECIFIERS
                    | _BIOMETRIC_SPECIFIERS
                )
            ):
                continue
            return True
        if spec in _BIND_SPECIFIERS and (
            final in _DEVICE_FINALS_R31
            or final in set(_HEAD_CLASS)
            or (
                final in _ANATOMY_FINALS
                and spec in (
                    _BIOMETRIC_SPECIFIERS
                    | _ACCESS_SPECIFIERS
                    | _CHANNEL_SPECIFIERS
                )
            )
        ):
            return True
        # Novel specifier on a strong device final, or
        # strong device specifier on a novel final: the
        # unattested compound binds by structure whatever
        # the specifier category (valetbeacon /
        # beaconconcierge); attested descriptive compounds
        # (watertower / watchtower) release.
        if not _is_attested(other) and (
            (
                final in _STRONG_DEVICE_FINALS
                and (
                    spec in _COVER_LEXICON
                    or _is_attested(spec)
                    or _word_set_hit(
                        spec, _SHORT_ORDINARY_SIGNAL
                    )
                )
            )
            or (
                spec in _STRONG_DEVICE_FINALS
                and (
                    final in _COVER_LEXICON
                    or _is_attested(final)
                    or _word_set_hit(
                        final, _SHORT_ORDINARY_SIGNAL
                    )
                )
            )
        ):
            return True
    return False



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



def _truncation_shape(other):
    """Latin -us/-is truncation stem (B4-R32a): a subject
    ending -u/-i whose +s form is a common attested
    singular (statu->status, campu->campus, viru->virus,
    axi->axis, diagnosi->diagnosis) binds by morphology,
    whatever its own attestation tier. A direct common
    ordinary -u noun (menu / guru / haiku / bayou) is
    not a truncation: its +s form is its plural. A rare
    ordinary -u noun whose plural is rare (kudu->kudus)
    releases by the rare tier below."""
    if not other.isalpha() or len(other) < 3:
        return False
    if not other.endswith(("u", "i", "ie")):
        return False
    if other in _ATTESTED_COMMON:
        return False
    # Stem unattested while its +s singular is attested at
    # any tier (alumnu / parenthesi / ellipsi class), or
    # +s is a common singular the stem itself never is
    # (opu / statu / axi class). A rare ordinary stem
    # attested in its own right with a rare plural
    # (kudu / kudus) is not a truncation (B4-R33a).
    if other not in _ATTESTED:
        return (other + "s") in _ATTESTED
    return (other + "s") in _ATTESTED_COMMON


def _rare_ordinary_release(other):
    """Attested-rare ordinary release (B4-R32b): a
    subject in the attested tier but outside the common
    tier (wordfreq zipf 1.5-3.0) is rare ordinary
    vocabulary -- rare animals / instruments / ordinary
    words (bongo / kudu / nyala / saiga / pagoda / saz /
    daf class) -- and releases by attestation tier,
    generalizing to fresh rare siblings with no release
    list. Truncation stems and consonant-initial -i
    stems at length <= 5 (speci / seri / axi class)
    never release here. Residual, recorded: a coinage
    that happens to sit in the rare tier in a regular
    short shape releases with the rare ordinary words;
    common-tier and unattested coinage binds by shape."""
    if other not in _ATTESTED or other in _ATTESTED_COMMON:
        return False
    if not any(ch in "aeiou" for ch in other):
        return False
    if _truncation_shape(other):
        return False
    if (
        other.endswith("i") and len(other) <= 5
        and other[0] not in "aeiou"
    ):
        return False
    if other.endswith("sim") and len(other) <= 6:
        return False
    if any(
        other.startswith(prefix)
        and other[len(prefix):] in ("id", "sim", "card", "key")
        for prefix in (
            _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
            | _BIOMETRIC_SPECIFIERS | _DEVICE_FINALS_R31
            | {"touch", "face", "finger", "palm", "eye",
               "voice", "head", "hand", "thumb", "wrist"}
        )
    ):
        return False
    if any(
        len(segs) == 2
        and (
            segs[0] in _ACCESS_SPECIFIERS
            or segs[0] in _CHANNEL_SPECIFIERS
            or segs[0] in _BIOMETRIC_SPECIFIERS
            or segs[0] in _DEVICE_FINALS_R31
            or segs[0] in _CREDENTIAL_KEYS
            or segs[0] in _ANATOMY_FINALS
            or segs[1] in _ACCESS_SPECIFIERS
            or segs[1] in _CHANNEL_SPECIFIERS
            or segs[1] in _BIOMETRIC_SPECIFIERS
            or segs[1] in _DEVICE_FINALS_R31
            or segs[1] in _CREDENTIAL_KEYS
            or segs[1] in _ANATOMY_FINALS
            or segs[1] in _ARCHITECTURE_FINALS
        )
        for segs in _segmentations(other)
    ):
        # A rare-tier compound carrying a credential-
        # context category (esim / touchid / intercom)
        # binds by structure, not by tier.
        return False
    return True


@functools.lru_cache(maxsize=8192)
def _short_coinage_shape(other):
    """Short regular shape class binds (B4-R32a): shape
    classes are enumerable, so common-tier attestation
    of a member is name/noise evidence and never
    releases it beside a composition noun; attested-rare
    ordinary vocabulary releases by tier (B4-R32b, see
    _rare_ordinary_release) and the dictionary tier
    (descriptive lexicon / short ordinary signal)
    releases outright. Classes: single-nucleus CVC
    (kar / sol / tug), CV-CV and CVCe (kara / mori /
    nora / mose), truncated -is/-us stems (speci /
    statu / axi, see _truncation_shape), length-5
    vowel-final consonant-initial forms (lotu / mora),
    length-6 regular forms and length-6 -is/-us forms
    that are unattested or common-attested without a
    cluster (hamera / quinis class; cactus / pelvis /
    tennis release by cluster + attestation, status /
    focus by lexicon). A direct common ordinary -u
    noun (menu / guru) and a vowel-initial rare form
    (oribi class) release. Residual, recorded: a
    coinage in the attested-rare tier in these shapes
    releases with the rare ordinary words."""
    if not other.isalpha() or len(other) < 3:
        return False
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
    ):
        return False
    if _truncation_shape(other):
        return True
    # Shape classes bind before attestation tier
    # (B4-R33a): a length-3 CVC form and a length-5/6
    # -is/-us form without cluster are enumerable
    # coinage shapes; rare-tier attestation of a member
    # (vob / ket / talis / talus) is name/noise evidence
    # and never releases it. Rare ordinary CVC with a
    # fricative/liquid final (saz / daf) and cluster or
    # common -is/-us ordinary words (cactus / pelvis /
    # tennis / focus) release by shape + tier.
    if len(other) == 3 and other[1] in "aeiou" and (
        other[2] not in "aeiouy"
    ):
        # CVC coinage class (B4-R36a): a length-3 CVC
        # form binds by shape whatever its rare-tier
        # attestation (jil / fev / guv / hul / saz /
        # daf). The rare-attested CVC class is judged
        # uniformly; no voicing-agreement split inside
        # the class (the r35 voicing-mismatch release
        # had no attestation basis and is deleted).
        # Dictionary-tier members (descriptive lexicon
        # / short ordinary signal) released above.
        return True
    if (
        len(other) in (5, 6)
        and other.endswith(("is", "us"))
        and not _has_cluster(other)
        and other not in _ATTESTED_COMMON
    ):
        return True
    if _rare_ordinary_release(other):
        return False
    if len(other) > 7:
        return False
    # Attested common ordinary words in regular shapes
    # release by attestation (B4-R33b): CV-CV -ma/-sa
    # nouns (puma / visa), y-glide forms (coyote), and
    # -ite mineral/ordinary forms (dunite) are ordinary
    # vocabulary, not coinage; unattested or rare-tier
    # members of the same shapes still bind below.
    if other in _ATTESTED_COMMON and (
        len(other) == 4 and other.endswith(("ma", "sa"))
    ):
        return False
    if (
        other in _ATTESTED
        and len(other) == 6
        and "y" in other[1:-1]
    ):
        # y-glide attested ordinary word (coyote /
        # keypad) releases by attestation.
        return False
    if other.endswith("ite") and len(other) >= 6:
        return False
    if other in _ATTESTED_COMMON and _has_cluster(other):
        # Cluster ordinary word (snipe) releases; the
        # regular no-cluster shape (mose) still binds.
        return False
    if (
        len(other) == 5 and other.endswith("e")
        and other[1] in "aeiou"
        and other[2] == other[3]
        and other[2] not in "aeiou"
    ):
        # Doubled-consonant loanword shape (murre).
        return False
    vowels = "aeiou"
    if other[0] in vowels:
        return False
    if len(other) == 3:
        return (
            other[1] in vowels
            and other[2] not in vowels + "y"
        )
    if len(other) == 4:
        if other.endswith("i"):
            return True
        if other.endswith("u") and other in _ATTESTED_COMMON:
            return False
        return (
            other[1] in vowels
            and other[2] not in vowels
            and other[3] in vowels
        ) or (
            other[1] in vowels
            and other[2] not in vowels
            and other[3] == "e"
            and other[1] != "e"
        )
    if len(other) == 5:
        if other.endswith("i"):
            return True
        if other[-1] in vowels:
            return not (
                other.endswith("u")
                and other in _ATTESTED_COMMON
            )
        if other.endswith("ow"):
            return False
        # Consonant-final length-5: a direct attested
        # ordinary word (takin class) releases; a form
        # attested only through a stem spelling (petas
        # class) binds.
        return (
            not _has_cluster(other)
            and not any(
                other[i] in vowels and other[i + 1] in vowels
                for i in range(len(other) - 1)
            )
            and other not in _ATTESTED
        )
    if len(other) == 7:
        return other.endswith("is") and not _has_cluster(other)
    # length 6, incl. -is/-us coinages: cluster /
    # digraph forms release only by attestation
    # (cactus / pelvis); unattested cluster coinage
    # binds here and never reaches foreign release.
    if _has_cluster(other) or any(
        other[i] in vowels and other[i + 1] in vowels
        for i in range(len(other) - 1)
    ):
        return (
            other.endswith(("is", "us"))
            and other not in _ATTESTED
        )
    if _nuclei(other) < 2:
        return False
    if any(
        pair in other
        for pair in ("sh", "ch", "th", "ph", "gh", "ck", "ng")
    ):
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


# Descriptive compound finals (B4-R32a): the closed
# class of weak / household / nature / finance finals a
# descriptive compound may end in and still release
# beside a bound tail (indexcard / elbowpad / seedbank /
# brazilnut / ebookreader class). A compound ending in
# any other final binds by structure, whatever the
# segments' attestation: the final class is closed by
# function, the specifier/final inventory is not
# consulted beyond it.
_DESCRIPTIVE_FINALS = frozenset((
    "pad", "tag", "chip", "stripe", "bell", "card",
    "code", "seed", "phrase", "bank", "pod", "nut",
    "reader", "book", "bag", "ball", "print", "watch",
    "brook", "berry", "stone", "wood", "field", "light",
    "storm", "brush", "gate", "wave",
))



def _anatomy_spec(spec, final=None):
    """Anatomy specifier by structure (B4-R32a): a body
    noun, a compound segmenting over a body morpheme
    (fingernail = finger+nail, eyelid = eye+lid), or a
    Latin anatomy shape beside a device final (pelvis /
    femur / nostril / tibia / cranium class)."""
    if spec in _ANATOMY_FINALS or spec in _BIOMETRIC_SPECIFIERS:
        return True
    if _sem(spec, _SEM_PRIM_NATURAL) or _sem(
        spec, _SEM_PRIM_ANIMAL
    ):
        # Whole descriptive compound (chestnut shape):
        # its descriptive attestation outranks a junk
        # anatomy segmentation (chest+nut) of the same
        # letters (B4-R37b).
        return False
    if any(
        seg in _ANATOMY_FINALS
        or seg in _BIOMETRIC_SPECIFIERS
        for segs in _segmentations(spec)
        for seg in segs
    ):
        return True
    return (
        final == "reader"
        and len(spec) >= 5
        and spec.endswith(("is", "ur", "um", "il", "ia", "ium"))
        and _is_common(spec)
        and spec not in _COVER_LEXICON
    )


@functools.lru_cache(maxsize=8192)
@functools.lru_cache(maxsize=16384)
def _descriptive_cover(other):
    """Descriptive compound cover (B4-R32a): narrow.
    A compound subject beside a bound tail releases
    only as a whole lexicon / short-signal word, a
    two-segment compound of lexicon morphemes
    (scrubbrush / icestorm / harborlight), or a
    descriptive specifier on a descriptive final
    (indexcard / elbowpad / areacode / seedbank /
    brazilnut / ebookreader), where the specifier is
    lexicon / short-signal / common and carries no
    credential-context category (access / channel /
    biometric / device / credential). Attestation of
    the segments alone never releases a compound:
    parkingwicket / valetwicket / jawbonereader bind
    by structure. A credential-context category pair
    (_category_pair_binds) never covers."""
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
    ):
        return True
    if _category_pair_binds(other):
        return False
    for segs in _segmentations(other):
        if len(segs) != 2:
            continue
        spec, final = segs
        if all(
            seg in _COVER_LEXICON
            or _word_set_hit(seg, _SHORT_ORDINARY_SIGNAL)
            for seg in segs
        ) and final in _DESCRIPTIVE_FINALS and final not in (
            _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
            | _BIOMETRIC_SPECIFIERS | _DEVICE_FINALS_R31
            | _CREDENTIAL_KEYS | _ANATOMY_FINALS
        ) and spec not in (
            _CHANNEL_SPECIFIERS | _BIOMETRIC_SPECIFIERS
            | _DEVICE_FINALS_R31 | _CREDENTIAL_KEYS
        ):
            return True
        if final in _ARCHITECTURE_NOUNS and (
            _descriptive_primary(spec)
            or spec in _NATURE_SPECIFIERS
        ) and spec not in _ACCESS_FUNCTION and not (
            _person_spec(spec)
            or spec in _PERSON_ROLE_NOUNS
        ):
            # Lexicalized architecture compound
            # (watchtower / lighthouse / watertower).
            return True
        if final not in _DESCRIPTIVE_FINALS:
            continue
        weak = final in _WEAK_HEADS
        if (
            spec in _ACCESS_SPECIFIERS
            | _BIOMETRIC_SPECIFIERS
            | _CHANNEL_SPECIFIERS | _DEVICE_FINALS_R31
            and final in set(_WEAK_HEADS) | {
                "card", "code", "seed", "phrase", "reader",
            }
            and not (
                final in _WEAK_HEADS and _is_attested(other)
            )
        ):
            continue
        if spec in _CREDENTIAL_KEYS and not (
            (spec == "seed" and final in ("bank", "pod"))
            or (spec == "key" and final == "pad")
            or (spec == "phrase" and final == "book")
        ):
            continue
        if (
            final in ("reader", "card", "code", "seed",
                      "phrase")
            and _anatomy_spec(spec, final)
        ):
            continue
        if final == "card" and (
            spec in _ARCHITECTURE_FINALS
            or _person_spec(spec)
            or not (
                spec in _COVER_LEXICON
                or _word_set_hit(
                    spec, _SHORT_ORDINARY_SIGNAL
                )
                or spec.endswith("ing")
            )
        ):
            # Card-final cover is lexicalized descriptive
            # compounds only (indexcard / playingcard);
            # a novel architecture/person specifier on
            # card (wicketcard / sentrycard) binds.
            continue
        if (
            spec in _COVER_LEXICON
            or _word_set_hit(spec, _SHORT_ORDINARY_SIGNAL)
            or _is_common(spec)
        ) and not (
            len(spec) >= 4
            and _short_coinage_shape(spec)
            and final in set(_WEAK_HEADS) | {
                "card", "code", "seed", "phrase", "reader",
            }
        ):
            return True
    if _short_coinage_shape(other):
        return False
    return False


# Architecture / entry-structure finals and person-role
# specifiers (B4-R32a): closed by function. A compound
# of a person-role specifier on an architecture final
# (valetwicket / janitorvault) binds by structure even
# when neither morpheme is in a decision list; a
# descriptive compound with no credential-context
# category on either side (numbat / santol) releases.
_ARCHITECTURE_FINALS = frozenset((
    "wicket", "sentry", "gantry", "pedestal", "cradle",
    "vault", "pillar", "archway", "portico", "turnpike",
    "tollbooth", "gatehouse", "tower", "bridge", "gate",
    "door", "house", "room", "hall", "chamber",
    "corridor", "staircase", "elevator", "escalator",
    "lobby", "foyer", "atrium", "balcony", "terrace",
    "patio", "porch", "deck", "dock", "pier", "wharf",
    "tunnel", "booth", "kiosk", "station", "terminal",
    "checkpoint", "barrier", "turnstile", "intercom",
    "locker", "cabinet", "beacon", "sensor", "scanner",
    "detector", "reader", "panel", "valve", "meter",
    "antenna", "controller", "module", "unit", "post",
    "exchange", "switch", "modem", "grid", "cable",
    "path", "route", "lantern", "postbox", "mailbox",
    "dropbox", "strongbox", "safebox", "keybox",
))
_PERSON_SPECIFIERS = frozenset((
    "valet", "janitor", "concierge", "custodian",
    "butler", "porter", "doorman", "caretaker",
    "attendant", "warden", "steward", "guard",
    "keeper", "host", "clerk", "officer", "servant",
    "maid", "footman", "watchman", "gatekeeper",
    "housekeeper", "groundskeeper", "shopkeeper",
    "innkeeper", "barkeeper", "storekeeper",
))


# Bare person-role nouns (B4-R33a): the function class
# of role nouns with no agent suffix (monk / priest /
# nurse / cook / judge / knight class). Agent-suffix
# morphology (-er/-or/-ant/-ent/-ist/-ian, -man/-boy/
# -keeper/-iff) generates the rest of the class in
# _structural_compound; this retained core is the
# semantic residue morphology cannot reach.
_PERSON_ROLE_NOUNS = frozenset((
    "monk", "priest", "nurse", "cook", "chef", "judge",
    "mayor", "chief", "knight", "thief", "lord", "lady",
    "duke", "pope", "nun", "king", "queen", "prince",
    "saint", "angel", "hero", "witch", "wizard",
    "pirate", "marshal", "bailiff", "constable",
    "sheriff", "sentinel", "usher", "bellhop",
    "bellboy", "jailer", "warder", "sailor", "farmer",
    "teacher", "doctor", "hunter", "miner", "driver",
    "leader", "manager", "owner", "worker", "writer",
    "singer", "actor", "lawyer", "ranger", "janitor",
    "valet", "concierge", "custodian", "butler",
    "porter", "doorman", "caretaker", "attendant",
    "warden", "steward", "guard", "keeper", "host",
    "clerk", "officer", "servant", "maid", "footman",
    "watchman", "gatekeeper", "housekeeper",
    "artist", "captain", "general", "sergeant",
    "singer", "dancer", "actor", "writer", "poet",
    "painter", "sculptor", "architect", "engineer",
    "professor", "officer", "soldier", "pilot",
    "baker", "waiter", "musician", "athlete",
    "coach", "referee", "player", "abbess",
    "mullah", "fakir", "dervish", "beadle", "groom",
    "prioress", "imam", "rabbi", "deacon", "sexton",
    "verger",
    # Religious / role titles with no agent
    # derivation (B4-R36a): the same function class
    # as mullah / imam / rabbi above -- a bare
    # attested role noun morphology cannot reach.
    # Category evidence is this closed-by-function
    # core; derivation and agent-head segmentation
    # below generate the rest of the person class.
    "druid", "lama", "guru", "swami", "yogi",
    "sadhu", "shaman", "pontiff", "bishop", "sibyl",
    "augur", "muezzin", "hierophant", "bonze",
    "roshi", "sensei", "pandit", "bard", "skald",
    "griot", "herald", "jester", "minstrel",
    "squire", "oracle", "canon",
))


def _person_spec(spec):
    return spec in _PERSON_SPECIFIERS or spec.endswith((
        "man", "woman", "keeper", "master", "warden",
        "guard", "host", "clerk",
    ))



@functools.lru_cache(maxsize=16384)
def _word_side(side):
    """A compound side that is a word by structure:
    attested / descriptive-lexicon / category morpheme,
    or itself segmentable into two word sides
    (bridleway = bridle + way). No inventory beyond
    attestation and the retained category classes."""
    if len(side) < 2 or not side.isalpha():
        return False
    if len(side) == 2:
        return side in _ATTESTED or side in (
            _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
            | _BIOMETRIC_SPECIFIERS | _DEVICE_FINALS_R31
            | _CREDENTIAL_KEYS | _ANATOMY_FINALS
        )
    if (
        side in _ATTESTED
        or side in _COVER_LEXICON
        or side in _ACCESS_SPECIFIERS
        or side in _CHANNEL_SPECIFIERS
        or side in _BIOMETRIC_SPECIFIERS
        or side in _DEVICE_FINALS_R31
        or side in _CREDENTIAL_KEYS
        or side in _ANATOMY_FINALS
        or side in _ARCHITECTURE_FINALS
        or side in _PERSON_SPECIFIERS
        or side in _DESCRIPTIVE_FINALS
    ):
        return True
    return any(
        _word_side(side[:i]) and _word_side(side[i:])
        for i in range(3, len(side) - 2)
    )


# Category algebra cores (B4-R34a/B4-R34b): semantic
# classes closed by function, judged by position in
# _structural_compound. Access-function specifiers
# name control / surveillance / identity / entitlement
# operations; place and nature specifiers (harbor /
# library / museum / cloud) are descriptive-primary
# even though they also appear in the wider access
# inventory. Architecture nouns name a structure or
# place; as a final under a descriptive specifier
# they release (riverapse), under an access / person
# specifier they bind (parkingesplanade /
# abbessapse), and as a specifier on card they bind
# (apsecard). The algebra over the classes is
# generative; the cores are the semantic residue
# morphology and attestation cannot reach.
_ACCESS_FUNCTION = _ACCESS_SPECIFIERS - frozenset((
    "harbor", "library", "museum", "theater",
    "stadium", "clinic", "pharmacy", "school",
    "office", "building", "campus", "plaza",
    "highway", "city", "work", "travel", "meal",
    "hotel", "hospital", "bus", "train", "ferry",
    "fuel",
))
_ARCHITECTURE_NOUNS = _ARCHITECTURE_FINALS | frozenset((
    "esplanade", "colonnade", "rotunda", "dovecote",
    "granary", "silo", "causeway", "boardwalk",
    "promenade", "cloister", "windmill", "footbridge",
    "drawbridge", "gangway", "jetty", "footpath",
    "towpath", "apse", "narthex", "belfry", "minaret",
    "stupa", "eave", "loggia", "lintel", "chapel",
    "pergola", "gazebo", "pavilion", "shrine",
    "dormer", "gable", "stoop", "veranda", "bandstand",
    "infirmary", "pinacotheca", "mezzanine", "barn",
    "cottage", "castle", "palace", "temple", "mosque",
    "church", "arena", "square", "market", "marina",
    "depot", "warehouse", "factory", "cabin", "lodge",
    "villa", "mansion", "monument", "fountain",
    "statue", "pyramid", "dome", "spire", "fortress",
    "citadel", "rampart", "moat", "bastion", "turret",
    "parapet", "battlement", "bridleway", "lighthouse",
    "watchtower", "watertower", "quoin", "cornice",
    "frieze", "pediment", "clerestory", "refectory",
    "ossuary", "vestry", "scriptorium", "ambulatory",
    "triforium", "architrave", "entablature",
    "reliquary", "baptistery", "sacristy", "pronaos",
    "cella",
    # Bare attested place nouns (B4-R36a): the
    # place function class with no place derivation
    # or place-head segmentation.
    "arcade", "cupola", "oriel", "belvedere",
    "stairwell",
))
_INSTRUMENT_FINALS = frozenset((
    "voucher", "coupon", "stub", "pass",
))
# Nature / material / landscape specifiers: a
# descriptive compound specifier class closed by
# function. Beside an attested non-binding final it
# releases whatever the final's architecture
# membership (riverapse / harborbelfry); a non-nature
# descriptive specifier releases only on an
# architecture / descriptive final, so coinage
# segmentation (memo+baris) never releases.
_NATURE_SPECIFIERS = frozenset((
    "river", "harbor", "meadow", "stone", "cloud",
    "snow", "pine", "forest", "lake", "mountain",
    "ocean", "desert", "valley", "garden", "field",
    "wood", "beach", "coast", "shore", "cliff",
    "dune", "island", "bay", "port", "glacier",
    "volcano", "canyon", "hill", "plain", "prairie",
    "marsh", "pond", "stream", "waterfall", "spring",
    "rainbow", "thunder", "lightning", "storm",
    "rain", "hail", "frost", "fog", "mist", "breeze",
    "wind", "tide", "wave", "sea", "oak", "maple",
    "birch", "cedar", "willow", "spruce", "juniper",
    "cypress", "redwood", "bamboo", "grass", "fern",
    "moss", "sand", "rock", "earth", "sun", "moon",
    "star", "sky", "leaf", "flower", "rose", "lily",
    "tulip", "daisy", "violet", "fern",
    "timber", "walnut", "hazel", "amber", "coral",
    "golden", "silver", "crystal", "ivory", "velvet",
    "marble", "granite", "autumn", "winter", "summer",
    "spring",
    "pearl", "ruby", "emerald", "topaz", "opal",
    "jasper", "onyx", "granite", "marble", "quartz",
    "slate", "flint", "copper", "velvet", "ivory",
))


@functools.lru_cache(maxsize=8192)
def _descriptive_primary(spec):
    return (
        spec in _DESCRIPTIVE_LEXICON
        and spec not in _ACCESS_FUNCTION
        and spec not in _BIOMETRIC_SPECIFIERS
        and spec not in _ANATOMY_FINALS
        and spec != "heart"
        and spec not in _PERSON_SPECIFIERS
        and spec not in _PERSON_ROLE_NOUNS
        and not _person_spec(spec)
    )


@functools.lru_cache(maxsize=8192)
@functools.lru_cache(maxsize=16384)
def _binding_side(side):
    return (
        side in _ACCESS_FUNCTION
        or side in _BIOMETRIC_SPECIFIERS
        or side in _ANATOMY_FINALS
        or side in _DEVICE_FINALS_R31
        or side in _CREDENTIAL_KEYS
        or side in _ARCHITECTURE_NOUNS
        or side in _PERSON_SPECIFIERS
        or side in _PERSON_ROLE_NOUNS
        or _person_shape(side)
        or _arch_shape(side)
    )


# Category judgment by attested segmentation
# (B4-R36a/B4-R36b): a compound side is person /
# architecture / descriptive by category evidence
# over its attested segmentation, never by a
# suffix-string table or a specifier membership
# table alone.
# - Person: retained role core, an agent-head
#   compound segmentation (cheese+monger,
#   wheel+wright, black+smith, clock+maker,
#   book+binder -- the head segment is an attested
#   trade-head noun, the specifier segment is
#   attested), or agent/role derivation on an
#   attested side outside the descriptive lexicon
#   (butcher / friar / eremite / anchoress shape).
#   The broad-er attestation gate that swallowed
#   -monger compounds is deleted: cheesemonger
#   segments, so it is a person side.
# - Architecture: retained place core, a
#   place-head compound segmentation (stair+well,
#   gate+house, watch+tower), or Greek/Latin place
#   derivation (-ium/-eum/-ary/-ery/-ory/-ica/
#   -theca/-sept/-ade/-ogue/-hedra on an attested
#   stem or attested whole: solarium / apiary /
#   orangery / transept / arcade shape).
# - Descriptive: nature/descriptive lexicon, a
#   common attested side carrying no binding
#   category (holly / lotus shape), or a
#   descriptive compound segmentation
#   (sundial / hourglass shape). Person /
#   architecture / access / biometric / anatomy /
#   device / credential evidence outranks
#   descriptive evidence on the same side.
_PLACE_HEADS = frozenset((
    "well", "house", "hall", "room", "gate",
    "bridge", "tower", "yard", "path", "walk",
    "mill", "cote", "vault", "chapel", "temple",
    "castle", "palace", "church", "mosque", "barn",
    "cottage", "villa", "mansion", "dome", "spire",
    "arena", "square", "market", "marina", "depot",
    "factory", "cabin", "lodge", "crypt", "box",
    "way", "sept", "door", "wall", "roof", "floor",
    "stair", "stairs", "deck", "dock", "pier",
    "booth", "kiosk", "station", "terminal",
    "locker", "cabinet", "beacon", "postbox",
    "mailbox", "dropbox", "strongbox", "safebox",
    "keybox",
))
# Greek/Latin place derivation finals: a derivation
# class judged with attestation of the whole side
# or its stem, not a bare suffix-string hit.
_PLACE_DERIVATIONS = (
    "ium", "eum", "ary", "ery", "ory", "ica",
    "theca", "sept", "ade", "ogue", "hedra",
    "dral",
)
# Agent/role derivation finals on an attested side.
_AGENT_DERIVATIONS = (
    "ite", "yte", "ess", "ist", "ian", "ant",
    "ent", "ain", "er", "or", "ar", "ot",
    "it", "im", "le", "et", "yr", "on",
    "ate", "ice", "ic",
)


def _attested_segmentation(side):
    """Full cover of side by attested segments >= 3,
    at least two segments (monger+signal shape)."""
    if len(side) < 6:
        return False
    seen = {0}
    for pos in range(len(side)):
        if pos not in seen:
            continue
        for end in range(pos + 3, len(side) + 1):
            if side[pos:end] in _ATTESTED:
                seen.add(end)
    return len(side) in seen and any(
        side[:i] in _ATTESTED
        and side[i:] in _ATTESTED
        for i in range(3, len(side) - 2)
    ) or (
        len(side) in seen
        and side not in _ATTESTED
    )


def _segmentation_heads(side, heads):
    """Compound segmentation whose head (final segment)
    is in the given head class and whose specifier
    segment is attested or itself segmentable into
    attested parts.  A merely word-shaped specifier
    (talis+man) never segments."""
    return any(
        side[i:] in heads
        and (
            side[:i] in _ATTESTED
            or _attested_segmentation(side[:i])
        )
        for i in range(3, len(side) - 2)
    )


def _agent_head_segmentation(side):
    """Agent-head compound segmentation (B4-R37a): the
    head segment is a person-category noun by semantic
    primary sense or by agent derivation itself
    (keeper / monger / wright / grapher shape), never
    by membership in a head list; the specifier segment
    is attested or attested-segmentable (lighthouse+
    keeper, cheese+monger, map+grapher).  The retired
    _AGENT_HEADS inventory no longer decides."""
    for i in range(3, len(side) - 2):
        spec, head = side[:i], side[i:]
        if not (
            spec in _ATTESTED
            or _attested_segmentation(spec)
        ):
            continue
        if (
            len(head) >= 5
            and (
                _sem(head, _SEM_PRIM_PERSON)
                or _person_shape(head)
            )
        ) or (
            side in _ATTESTED
            and _sem(head, _SEM_PRIM_PERSON)
        ):
            return True
    return False


@functools.lru_cache(maxsize=16384)
def _arch_shape(side):
    # Bare place noun by semantic place / primary
    # location category (B4-R37a): pantheon / agora /
    # mission / seminary / garden shape is architecture
    # whatever architecture core it is absent from; a
    # primary-natural side with a secondary place sense
    # (belvedere) is architecture by its place sense
    # beside a person side and descriptive beside a
    # descriptive side (see _descriptive_side).
    if (
        _sem(side, _SEM_PRIM_PLACE)
        or _sem(side, _SEM_PRIM_LOCATION)
        or (
            _sem(side, _SEM_PLACE)
            and (
                len(side) >= 4
                or not _sem(side, _SEM_PRIM_NATURAL)
            )
            and not (
                len(side) >= 4
                and _sem(side, _SEM_PRIM_ACT)
            )
        )
    ):
        return True
    if side in _PLACE_HEADS and side in _ATTESTED:
        return True
    if side in _DEVICE_FINALS_R31:
        # Device finals retained in the architecture
        # inventory (cable / sensor / reader class)
        # are architecture only by place-head
        # segmentation or place derivation below,
        # never by inventory membership.
        pass
    elif side in _ARCHITECTURE_NOUNS:
        return True
    if _segmentation_heads(side, _PLACE_HEADS):
        # Place-head compound (signal+box, stair+well,
        # gate+house): the head is a place combining
        # form, the specifier attested.
        return True
    if side.endswith((
        "ium", "eum", "theca", "sept", "hedra",
        "dral", "theon", "thenon",
    )) and len(side) >= 6 or (
        side.endswith("eon") and len(side) >= 5
    ):
        # Strong Greek place derivation shape
        # (apodyterium / pinacotheca / transept /
        # parthenon / odeon class) is architecture
        # evidence even outside attestation.
        return True
    if side.endswith("style") and len(side) >= 8:
        # Greek colonnade derivation (peristyle /
        # hypostyle shape).
        return True
    if side.endswith("stoa") and len(side) <= 8:
        # Greek portico final (stoa shape), attested
        # or as a compound final.
        return True
    for _suf in _PLACE_DERIVATIONS:
        if side.endswith(_suf) and len(side) > len(_suf) + 2:
            _stem = side[:-len(_suf)]
            if (
                side in _ATTESTED
                or _stem in _ATTESTED
                or _stem + "e" in _ATTESTED
            ):
                return True
    return False


# Agent derivation finals (B4-R37a): strong combining
# forms (-grapher / -loger / -logist / -nomer /
# -sopher / -crat / -arch / -ster) judge an unattested
# coinage by derivation shape over an attested stem;
# the remaining finals judge an attested side or a
# coinage over an attested stem.  Derivation is
# morphology, not a word list: the same final on a
# primary-natural / location / place / abstract side
# is not agent evidence (alder / copper / error /
# pantheon shape).
_AGENT_STRONG_DERIVATIONS = (
    "grapher", "logist", "sopher", "nomer", "loger",
    "crat", "arch", "ster", "ian", "ist",
)


def _agent_derivation(side):
    """(suffix, stem_attested, stem_verb) for the
    longest agent-derivation final of side, else
    None.  Stem candidates undo silent -e, -y/-i and
    consonant doubling, and restore the nominal stem
    of Greek combining forms (cartographer ->
    cartography, librarian -> library)."""
    suffixes = sorted(
        _AGENT_STRONG_DERIVATIONS + _AGENT_DERIVATIONS,
        key=len, reverse=True,
    )
    for suf in suffixes:
        if not side.endswith(suf):
            continue
        if len(side) < len(suf) + 2:
            continue
        stem = side[:-len(suf)]
        cands = {stem, stem + "e", stem + "y"}
        if stem.endswith("i"):
            cands.add(stem[:-1] + "y")
        if stem.endswith("y"):
            # bowyer -> bow, dyer -> dye shape
            cands.add(stem[:-1])
            cands.add(stem[:-1] + "e")
        if len(stem) >= 2 and stem[-1] == stem[-2]:
            cands.add(stem[:-1])
            cands.add(stem[:-1] + "e")
        cands.add(side[:-2] + "y")
        cands.add(side[:-2] + "e")
        return (
            suf,
            any(c in _ATTESTED for c in cands),
            any(_sem(c, _SEM_VERB) for c in cands),
            any(c in _ATTESTED_COMMON for c in cands),
        )
    return None


@functools.lru_cache(maxsize=16384)
def _person_shape(side):
    if side in _PERSON_SPECIFIERS or (
        side in _PERSON_ROLE_NOUNS
        and not _sem(side, _SEM_PRIM_PLACE)
        and not _sem(side, _SEM_PRIM_LOCATION)
    ):
        return True
    # Primary person sense by semantic category
    # (dyer / farrier / librarian / astrologer /
    # patriarch / druid shape), at any frequency tier
    # and whatever descriptive lexicon lists it: the
    # descriptive-lexicon veto and the common-tier
    # gate are retired (B4-R37a).
    if side in (
        "gift", "license", "serial", "magic",
        "voucher", "coupon", "promo",
        "subscription", "entitlement", "wallet",
        "session", "device", "hardware",
        "sim", "fob", "dongle", "pager", "auth",
        "login", "identity",
    ):
        # Entitlement / artifact noun in agent-
        # derivation shape (voucher = vouch+er,
        # pager shape) is not a person side,
        # whatever a secondary or primary person
        # sense in the semantic oracle says.
        return False
    if _sem(side, _SEM_PRIM_PERSON):
        return True
    if (
        side.endswith(_PLACE_DERIVATIONS)
        and _arch_shape(side)
        and not _sem(side, _SEM_PERSON)
    ):
        # Place-derivation side (ambulatory / apiary /
        # dormitory shape): the -ary/-ory final is
        # place morphology, never an agent derivation
        # or an agent-head segmentation (ambula+tory
        # junk), whatever the stem attestation.
        return False
    if _agent_head_segmentation(side) and not (
        _sem(side, _SEM_PRIM_ACT)
        or _sem(side, _SEM_PRIM_ABSTRACT)
        or _sem(side, _SEM_PRIM_NATURAL)
        or _sem(side, _SEM_PRIM_LOCATION)
        or _sem(side, _SEM_PRIM_PLACE)
    ):
        # Agent-head compound (lighthouse+keeper);
        # a primary act / abstract / natural side in
        # the same letters (walking = wal+king) is
        # not a person compound.
        return True
    if side in _NATURE_SPECIFIERS:
        return False
    deriv = _agent_derivation(side)
    if deriv is None:
        return False
    suf, stem_attested, stem_verb, stem_common = deriv
    if (
        _sem(side, _SEM_PRIM_NATURAL)
        or _sem(side, _SEM_PRIM_LOCATION)
        or _sem(side, _SEM_PRIM_PLACE)
        or _sem(side, _SEM_PRIM_ABSTRACT)
    ):
        # Primary natural / location / place / abstract
        # sense: derivation alone is not agent evidence
        # (alder / copper / jade / pantheon / steeple /
        # zircon / error shape).  A secondary person
        # sense with a verb-stem derivation outside the
        # descriptive lexicon still judges person
        # (builder / cleaner shape); a descriptive-
        # lexicon natural side never does (butter /
        # copper shape).
        return (
            (
                suf in ("ite", "yte")
                and _sem(side, _SEM_PERSON)
                and side in _ATTESTED
                and len(side) - len(suf) >= 4
            )
            or (
                _sem(side, _SEM_PERSON)
                and stem_verb
                and side not in _DESCRIPTIVE_LEXICON
                and not _sem(side, _SEM_PRIM_LOCATION)
                and not _sem(side, _SEM_PRIM_PLACE)
                and not _sem(side, _SEM_PRIM_ABSTRACT)
            )
        )
    if side in (
        _ACCESS_FUNCTION | _CHANNEL_SPECIFIERS
        | _DEVICE_FINALS_R31 | _CREDENTIAL_KEYS
    ):
        return False
    if _sem(side, _SEM_PERSON) and (
        stem_attested or stem_verb
    ):
        # Secondary person sense in agent-derivation
        # shape over an attested stem (anchor shape
        # excluded: its stem is unattested).
        return True
    if suf == "ess":
        # Feminine agent derivation (anchoress /
        # priestess / hostess shape) judges by an
        # attested stem or a semantic person sense,
        # attested side or not; an ordinary -ess
        # noun over an unattested stem (mattress
        # shape) carries neither.
        return (
            stem_attested
            or stem_verb
            or _sem(side, _SEM_PERSON)
        )
    if suf in (
        "ite", "yte", "ain", "ice", "ic",
        "it", "im", "le", "et", "yr", "on", "ate",
        "ot",
    ):
        # Weak role finals judge only a side with a
        # semantic person sense over an attested stem
        # of length >= 4 (eremite / anchoress shape);
        # a primary-place / natural side in the same
        # shape was excluded above, and an ordinary
        # noun in the same shape (pocket / climate)
        # carries no person sense.
        return (
            _sem(side, _SEM_PERSON)
            and side in _ATTESTED
            and len(side) - len(suf) >= 4
        )
    # Agent derivation at any tier (B4-R37a): an
    # attested side, or a coinage over an attested
    # stem, in -er/-or/-ar/-ian/-ist/-ant/-ent or a
    # strong combining form is a person side
    # (bowyer / glover / brewster / sanitarian /
    # militarian shape), whatever its frequency tier
    # or descriptive-lexicon membership.
    # An unattested coinage judges by a common or
    # verb stem (sanitarian / glover / brewster
    # shape); a rare name stem (nelian / elian junk
    # segmentation of carnelian) is not agent
    # evidence.
    return len(side) >= 4 and (
        stem_attested or stem_verb
    ) and (
        side in _ATTESTED
        or stem_common
        or stem_verb
    )


@functools.lru_cache(maxsize=16384)
def _descriptive_side(side):
    if (
        _person_shape(side)
        or side in _ANATOMY_FINALS
        or side in _BIOMETRIC_SPECIFIERS
        or side in _ACCESS_FUNCTION
        or side in _CHANNEL_SPECIFIERS
        or side in _DEVICE_FINALS_R31
        or side in _CREDENTIAL_KEYS
        or side in (
            "gift", "license", "serial", "magic",
            "voucher", "coupon", "promo",
            "subscription", "entitlement", "wallet",
            "user", "session", "device", "hardware",
            "sim", "fob", "dongle", "pager", "auth",
            "login", "identity",
        )
    ):
        return False
    # Natural / animal / location category at any tier
    # and any length (B4-R37b): alder / zircon / teak /
    # yew / ash / ivy / oat / fir / chestnut shape is
    # descriptive evidence; the common-tier and
    # length gates are retired.  A place side with a
    # natural sense (belvedere / garden) is descriptive
    # beside an architecture side and architecture
    # beside a person side; the algebra reads the role
    # from the other side.
    if (
        _sem(side, _SEM_PRIM_NATURAL)
        or _sem(side, _SEM_PRIM_ANIMAL)
        or _sem(side, _SEM_PRIM_LOCATION)
        or side in _NATURE_SPECIFIERS
    ):
        return True
    if (
        _descriptive_primary(side)
        or side in _DESCRIPTIVE_LEXICON
    ):
        return True
    if side in _ATTESTED_COMMON:
        # Common attested side with no binding
        # category evidence above is descriptive
        # vocabulary (holly / lotus shape), whatever
        # specifier table it is absent from.
        return True
    # Descriptive compound segmentation: both
    # segments attested and the specifier segment
    # descriptive or common (sundial / hourglass /
    # magnolia-compound shape).
    return any(
        side[:i] in _ATTESTED
        and side[i:] in _ATTESTED
        and (
            side[:i] in _DESCRIPTIVE_LEXICON
            or side[:i] in _NATURE_SPECIFIERS
            or side[:i] in _ATTESTED_COMMON
            or _sem(side[:i], _SEM_PRIM_NATURAL)
        )
        and not _person_shape(side[i:])
        for i in range(3, len(side) - 2)
    )


@functools.lru_cache(maxsize=8192)
def _descriptive_compound_side(side):
    return any(
        _descriptive_side(side[:i])
        and (
            _arch_shape(side[i:])
            or side[i:] in _DESCRIPTIVE_LEXICON
            or side[i:] in _ATTESTED_COMMON
        )
        and side[:i] in _ATTESTED
        and side[i:] in _ATTESTED
        for i in range(3, len(side) - 2)
    )


@functools.lru_cache(maxsize=8192)
def _descriptive_arch_compound_side(side):
    return any(
        _descriptive_side(side[:i])
        and _arch_shape(side[i:])
        and side[:i] in _ATTESTED
        and side[i:] in _ATTESTED
        for i in range(3, len(side) - 2)
    )


@functools.lru_cache(maxsize=16384)
def _structural_compound(other):
    """Structural compound judgment (B4-R33a/B4-R33b),
    judged before every inventory layer. A segmentable
    compound subject beside a credential tail binds by
    structure when neither side is a descriptive cover
    specifier and the final is not a descriptive final,
    whatever the specifier/final lexicon membership
    (usher+esplanade, esplanade+usher,
    bridleway+parking, parking+bridleway). Release is
    equally structural: a descriptive cover specifier
    on an attested non-category final is a descriptive
    compound (harbor+rotunda, cloud+promenade,
    meadow+footpath); a card final releases unless the
    specifier is an architecture/person category
    (giftcard / accesscard / mealcard / idcard pass,
    wicketcard / lanterncard bind); a print final
    under a biometric specifier binds
    (thumbprint / faceprint), while a common attested
    print compound (footprint) releases. A whole
    attested ordinary word (mandrill / goldeneye)
    has no structural verdict and releases by
    attestation in the caller. Returns True (bind),
    False (release), or None (no structural verdict).
    """
    # Mineral/ordinary -ite form (magnetite / dunite)
    # has no person/architecture split below and
    # falls through the suffix-fragment guard; a
    # person -ite/-yte side beside an architecture
    # final (anchorite+apiary, apiary+anchorite)
    # binds by the category algebra (B4-R35a).
    for _noun in (
        "key", "token", "secret", "password",
        "passphrase", "credential",
    ):
        if (
            other.endswith(_noun)
            and len(other) - len(_noun) >= 2
            and other not in _ORDINARY_CREDENTIAL_WORDS
            and other not in _DESCRIPTIVE_LEXICON
            and other[:-len(_noun)]
            not in _DESCRIPTIVE_LEXICON
        ):
            # Glued strong-noun final binds on any
            # non-ordinary specifier (yubikey /
            # appsecret); ordinary key compounds
            # (monkey / turnkey) release by lexicon.
            return True
    splits = [
        (other[:i], other[i:])
        for i in range(2, len(other) - 2)
        if _word_side(other[:i]) and _word_side(other[i:])
    ]
    # Weak-final / card specifier judgment before the
    # category algebra (B4-R37a): a person specifier on
    # card (housekeeper+card, lighthousekeeper+card
    # triple segmentation) and an activity specifier
    # on watch / bell / print bind by specifier
    # category, whatever junk algebra split the same
    # letters admit (house+keepercard).  Activity is
    # semantic act / time category or an attested
    # -ing activity derivation (rowing / cycling /
    # step / pace / tempo shape), never a named list
    # and never vetoed by descriptive-lexicon
    # membership.  Descriptive weak-final compounds
    # (pocketwatch / sundialwatch / giftcard /
    # librarycard) carry neither category and fall
    # through to the algebra and weak-final loops.
    for _spec, _final in splits:
        if _final == "card" and _person_shape(_spec):
            return True
        if _final in ("watch", "bell", "print") and (
            other not in _ATTESTED
        ) and (
            _sem(_spec, _SEM_PRIM_ACT)
            or _sem(_spec, _SEM_ACT)
            or _sem(_spec, _SEM_TIME)
            or (
                _spec.endswith("ing")
                and len(_spec) >= 6
                and (
                    _spec[:-3] in _ATTESTED
                    or _spec[:-3] + "e" in _ATTESTED
                    or (
                        len(_spec) >= 7
                        and _spec[-4] == _spec[-5]
                        and _spec[:-4] in _ATTESTED
                    )
                )
            )
        ) and _spec not in ("foot",):
            return True
    if (
        other in _ATTESTED
        and (
            _sem(other, _SEM_PRIM_NATURAL)
            or _sem(other, _SEM_PRIM_ANIMAL)
        )
        and not _sem(other, _SEM_PRIM_PERSON)
    ):
        # Whole attested natural / animal word
        # (carnelian / chestnut shape) releases by
        # attestation; junk segmentation of its
        # letters (car+nelian) never binds.
        return False
    # Category algebra over attested segmentation
    # (B4-R36a/B4-R36b), both compound orders: an
    # architecture side (place core / place-head
    # segmentation / place derivation) beside a
    # person / access / biometric / anatomy /
    # channel / device / credential side binds
    # (druid+stairwell, terrace+wheelwright,
    # cheesemonger+apiary, lama+apse); beside a
    # descriptive side or a plain attested side
    # with no binding category it releases
    # (terrace+holly, magnolia+stairwell,
    # alder+terrace, ruby+tepidarium,
    # cloud+transept). The best split wins by
    # attested sides and balance; a junk split
    # never outranks the compound's own split.
    _algebra = []
    _algebra_splits = list(splits) + [
        (other[:i], other[i:])
        for i in range(3, len(other) - 4)
        if (other[:i], other[i:]) not in splits
        and (
            _word_side(other[:i])
            or _person_shape(other[:i])
        )
        and _arch_shape(other[i:])
        and other[i:].endswith(_PLACE_DERIVATIONS)
    ] + [
        (other[:i], other[i:])
        for i in range(5, len(other) - 2)
        if (other[:i], other[i:]) not in splits
        and (
            _word_side(other[i:])
            or _person_shape(other[i:])
        )
        and _arch_shape(other[:i])
        and other[:i].endswith(_PLACE_DERIVATIONS)
    ] + [
        (other[:i], other[i:])
        for i in range(3, len(other) - 2)
        if (other[:i], other[i:]) not in splits
        and (
            (
                _person_shape(other[:i])
                and _arch_shape(other[i:])
            )
            or (
                _arch_shape(other[:i])
                and _person_shape(other[i:])
            )
        )
    ]
    for _spec, _final in _algebra_splits:
        if len(_spec) < 3 or len(_final) < 3:
            continue
        if _final in ("card", "watch", "bell",
                      "print", "pad", "code"):
            continue
        if (
            _spec.endswith("s")
            and not _spec.endswith(("ss", "is", "us"))
            and _spec[:-1] in _ATTESTED_COMMON
            and _word_side("s" + _final)
        ):
            # Plural junk split (clouds+mart /
            # sensors+mart / clouds+ilo): the
            # compound's own split is the singular
            # boundary (cloud+smart / sensor+smart /
            # cloud+silo), judged by the category
            # layers, never by the plural stub.
            continue
        if any(
            _part.endswith(_weak)
            and len(_part) > len(_weak) + 2
            for _part in (_spec, _final)
            for _weak in (
                "card", "watch", "bell", "print", "pad",
            )
        ):
            # A split that buries a weak final inside a
            # side (house+keepercard, row+ingwatch) is
            # a junk segmentation: the compound's own
            # split is at the weak-final boundary and
            # the weak-final loops below judge it
            # (B4-R37a triple keeper card).
            continue
        for _side, _arch, _is_spec in (
            (_spec, _final, True),
            (_final, _spec, False),
        ):
            if not _arch_shape(_arch):
                continue
            _apparatus_arch = (
                _arch in _APPARATUS_HEADS
                or (
                    _arch in _DEVICE_FINALS_R31
                    and not _segmentation_heads(
                        _arch,
                        frozenset((
                            "way", "house", "hall",
                            "room", "bridge", "tower",
                            "yard", "path", "walk",
                        )),
                    )
                )
            )
            if _side in (
                "watch", "bell", "print", "pad",
            ):
                continue
            _arch_strong = (
                _arch in _ARCHITECTURE_NOUNS
                or _sem(_arch, _SEM_PRIM_PLACE)
                or _arch.endswith(_PLACE_DERIVATIONS)
                or _segmentation_heads(
                    _arch, _PLACE_HEADS
                )
            )
            _score = (
                2 * (_side in _ATTESTED)
                + 2 * (_arch in _ATTESTED)
                + (_person_shape(_side)
                   or _descriptive_side(_side))
                + (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and not _sem(_side, _SEM_PRIM_PLACE)
                    and (
                        _sem(_side, _SEM_NATURAL)
                        or _sem(_side, _SEM_ANIMAL)
                        or _sem(_side, _SEM_LOCATION)
                    )
                )
                + 2 * (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and _arch not in _ATTESTED
                    and _segmentation_heads(
                        _arch,
                        frozenset(("house",)),
                    )
                )
                + (
                    _person_shape(_side)
                    and _sem(_side, _SEM_PRIM_PERSON)
                )
                + (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and not _sem(_side, _SEM_PRIM_PLACE)
                    and (
                        _arch in _ATTESTED
                        or _arch.endswith((
                            "ium", "eum", "theca",
                            "sept", "hedra", "dral",
                        ))
                    )
                    and (
                        _sem(_side, _SEM_PRIM_NATURAL)
                        or _sem(_side, _SEM_PRIM_ANIMAL)
                        or _sem(
                            _side, _SEM_PRIM_LOCATION
                        )
                    )
                )
                + 2 * (
                    _person_shape(_side)
                    and _side.endswith((
                        "wright", "monger", "keeper",
                        "maker", "taker", "holder",
                        "smith", "binder",
                    ))
                    and _agent_head_segmentation(_side)
                )
                + 2 * (
                    _person_shape(_side)
                    and _arch not in _ATTESTED_COMMON
                    and _side.endswith((
                        "grapher", "loger", "logist",
                        "nomer", "sopher", "crat",
                        "arch", "ster", "ian", "ist",
                    ))
                )
                + 2 * (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and len(_side) <= 3
                    and (
                        _arch in _ATTESTED
                        or _segmentation_heads(
                            _arch,
                            frozenset(("house",)),
                        )
                    )
                    and (
                        _sem(_side, _SEM_NATURAL)
                        or _sem(_side, _SEM_ANIMAL)
                        or _sem(_side, _SEM_LOCATION)
                    )
                )
            )
            # Balance is the compound's own split
            # evidence (B4-R37a): the true segmentation
            # maximizes the shorter side (cheesemonger+
            # frigidarium / signalbox), a junk split
            # (cheese+mongerfrigidarium) leaves a short
            # descriptive stub.  No cap: capping at 5
            # let attested junk stubs outrank the true
            # split.
            _balance = min(len(_side), len(_arch))
            if (
                _side.endswith("s")
                and _side[:-1] in _ATTESTED
                and _side not in _ACCESS_FUNCTION
                and _side not in _BIND_SPECIFIERS
                and _side not in _PERSON_ROLE_NOUNS
            ):
                # Plural junk split (cards+afebox /
                # videos+afebox) never outranks the
                # compound's own singular split.
                _score -= 1
            if (
                other in _ATTESTED_COMMON
                and _side in _ATTESTED
                and _arch in _ATTESTED
                and _side not in _PERSON_ROLE_NOUNS
                and _side not in _PERSON_SPECIFIERS
                and not _agent_head_segmentation(_side)
                and _side not in _BIOMETRIC_SPECIFIERS
                and _side not in _ANATOMY_FINALS
                and _side not in _ACCESS_FUNCTION
            ):
                # Whole attested ordinary compound
                # (watergate / lighthouse shape)
                # releases by attestation; derivation
                # shape of a side (water -er) is not
                # person evidence inside a lexicalized
                # compound.
                _algebra.append(
                    (_score + 2, _balance, False)
                )
            elif (
                _person_shape(_side)
                or (
                    (
                        _side in _BIND_SPECIFIERS
                        or _side in _BIND_FINALS
                    )
                    and _side not in _NATURE_SPECIFIERS
                    and _side not in (
                        "gift", "license", "serial",
                        "magic", "voucher", "coupon",
                        "promo", "subscription",
                        "entitlement", "wallet",
                    )
                    and not (
                        _sem(_side, _SEM_NATURAL)
                        and not _sem(
                            _arch, _SEM_PRIM_PLACE
                        )
                        and _arch
                        not in _ARCHITECTURE_NOUNS
                    )
                )
                or _side in _ACCESS_FUNCTION
                or _side in _BIOMETRIC_SPECIFIERS
                or _side in _ANATOMY_FINALS
                or (
                    _side.endswith("s")
                    and _side[:-1] in (
                        _ACCESS_FUNCTION
                        | _CHANNEL_SPECIFIERS
                        | _DEVICE_FINALS_R31
                        | _CREDENTIAL_KEYS
                        | _BIOMETRIC_SPECIFIERS
                        | _ANATOMY_FINALS
                    )
                    and _side[:-1]
                    not in _NATURE_SPECIFIERS
                )
                or (
                    _side in _ATTESTED
                    and _anatomy_spec(_side)
                    and not (
                        _arch_shape(_side)
                        and _descriptive_side(_side)
                    )
                )
                or (
                    _side in _ATTESTED
                    and _side not in _DESCRIPTIVE_LEXICON
                    and _side.endswith((
                        "cage", "bone", "nail", "lid",
                        "drum", "pipe", "ine", "vis",
                        "mur", "bia", "num", "cla",
                        "bra", "arm", "cap",
                    ))
                )
                or (
                    (
                        _side in _CHANNEL_SPECIFIERS
                        or _side in _DEVICE_FINALS_R31
                        or (
                            _side in _CREDENTIAL_KEYS
                            and not (
                                _sem(
                                    _side, _SEM_NATURAL
                                )
                                and not _sem(
                                    _arch,
                                    _SEM_PRIM_PLACE,
                                )
                                and _arch
                                not in _ARCHITECTURE_NOUNS
                            )
                        )
                    )
                    and _side not in _NATURE_SPECIFIERS
                )
            ) and not (
                _side not in _ATTESTED
                and _person_shape(_side)
                and not _agent_head_segmentation(_side)
                and not _side.endswith((
                    "ess", "ite", "yte",
                    "grapher", "loger", "logist",
                    "nomer", "sopher", "crat",
                    "arch", "ster", "ian", "ist",
                ))
                and _arch in _ATTESTED
                and _arch not in _ATTESTED_COMMON
                and _arch.endswith((
                    "ade", "yard", "ary", "ery",
                    "ory", "ica", "ogue",
                ))
                and len(_arch) < 8
            ) and not (
                _arch not in _ATTESTED
                and (
                    (
                        _arch.endswith((
                            "ade", "yard", "ary", "ery",
                            "ory", "ica", "ogue",
                        ))
                        and len(_arch) < 8
                    )
                    or (
                        len(_arch) < 7
                        and not _arch.endswith((
                            "eon", "stoa",
                        ))
                        and not _segmentation_heads(
                            _arch, _PLACE_HEADS
                        )
                    )
                )
            ):
                # Positive binding category beside an
                # architecture side outranks a
                # descriptive junk stub at equal total
                # evidence (cheesemonger+callbox over
                # cheese+mongercallbox).
                _algebra.append(
                    (_score + 2, _balance, True)
                )
            elif len(other) >= 7 and (
                (
                    other in _ATTESTED_COMMON
                    and (
                        _side in _NATURE_SPECIFIERS
                        or _side in _DESCRIPTIVE_LEXICON
                    )
                    and not _person_shape(_side)
                )
                or not _apparatus_arch
                or (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and _arch in _ATTESTED
                    and (
                        _sem(_side, _SEM_NATURAL)
                        or _sem(_side, _SEM_ANIMAL)
                        or _sem(_side, _SEM_LOCATION)
                        or _side in _NATURE_SPECIFIERS
                    )
                )
            ) and (
                _arch not in (
                    _ACCESS_FUNCTION
                    | _CHANNEL_SPECIFIERS
                    | _DEVICE_FINALS_R31
                    | _CREDENTIAL_KEYS
                )
                or (
                    _descriptive_side(_side)
                    and not _person_shape(_side)
                    and _arch in _ATTESTED
                    and _arch not in _CREDENTIAL_KEYS
                    and (
                        _sem(_side, _SEM_NATURAL)
                        or _sem(_side, _SEM_ANIMAL)
                        or _sem(_side, _SEM_LOCATION)
                    )
                )
            ) and (
                (
                    _descriptive_side(_side)
                    and (
                        _side in _ATTESTED
                        or _side in _NATURE_SPECIFIERS
                        or _side in _DESCRIPTIVE_LEXICON
                    )
                    and (
                        len(_side) >= 4
                        or (
                            _sem(
                                _side, _SEM_PRIM_NATURAL
                            )
                            and _arch_strong
                            and len(_arch) >= 5
                        )
                        or _side in _NATURE_SPECIFIERS
                        or (
                            _is_spec
                            and _arch in _ATTESTED
                        )
                    )
                ) or (
                # Plain rare-attested specifier beside
                # an attested architecture final
                # releases (alder+terrace); a plain
                # rare-attested final beside an
                # architecture specifier is coinage
                # segmentation and never releases
                # (silo+baris) unless it is a nature
                # specifier or a longer rare attested
                # descriptive final (terrace+alder /
                # solarium+cloud shape).
                    _side in _ATTESTED
                    and _arch in _ATTESTED
                    and not _arch_shape(_side)
                    and (
                        (
                            _is_spec
                            and _arch_strong
                            and len(_arch) >= 5
                        )
                        or (
                            not _is_spec
                            and (
                                _side
                                in _NATURE_SPECIFIERS
                                or (
                                    _sem(
                                        _side,
                                        _SEM_PRIM_NATURAL,
                                    )
                                    and _arch_strong
                                    and len(_arch) >= 5
                                )
                                or (
                                    len(_side) >= 5
                                    and not _truncation_shape(
                                        _side
                                    )
                                    and not _short_coinage_shape(
                                        _side
                                    )
                                )
                            )
                        )
                    )
                )
            ):
                _algebra.append(
                    (_score, _balance, False)
                )
    if _algebra:
        # Split evidence is category score plus
        # balance (B4-R37a/B4-R37b): the compound's
        # own segmentation carries both attested /
        # category sides and a balanced split; a junk
        # split carries at most one of the two
        # (cheese+mongerfrigidarium attested stub,
        # sawyerst+airwell balanced gibberish).
        _algebra.sort(
            key=lambda _t: (
                _t[0] + _t[1], _t[0], _t[1]
            ),
            reverse=True,
        )
        _top = [
            _t for _t in _algebra
            if (_t[0] + _t[1], _t[0], _t[1])
            == (
                _algebra[0][0] + _algebra[0][1],
                _algebra[0][0],
                _algebra[0][1],
            )
        ]
        if len({ _t[2] for _t in _top }) == 1:
            return _top[0][2]
        # Equal-evidence conflict: a whole attested
        # ordinary compound releases; otherwise the
        # binding reading wins over a junk
        # descriptive split of the same letters.
        return other not in _ATTESTED_COMMON
    for _nat in _NATURE_SPECIFIERS:
        if (
            other.startswith(_nat)
            and other[len(_nat):] in _ARCHITECTURE_NOUNS
            and other[len(_nat):] not in _DEVICE_FINALS_R31
        ) or (
            other.endswith(_nat)
            and other[:-len(_nat)] in _ARCHITECTURE_NOUNS
            and other[:-len(_nat)] not in _DEVICE_FINALS_R31
        ):
            # Descriptive nature + architecture
            # compound (cloudpinacotheca / riverapse).
            return False
    for _side in (
        (
            _ACCESS_FUNCTION
            | _BIOMETRIC_SPECIFIERS
            | _PERSON_ROLE_NOUNS
            | _ANATOMY_FINALS
        )
        if any(
            _suf in other
            for _suf in ("theca", "ary", "ium", "eum")
        )
        else ()
    ):
        if len(_side) < 4 or _side in _NATURE_SPECIFIERS:
            continue
        for _rest in (
            other[len(_side):]
            if other.startswith(_side) else "",
            other[:-len(_side)]
            if other.endswith(_side) else "",
        ):
            if len(_rest) >= 5 and _rest.endswith((
                "theca", "ary", "ium", "eum", "otheca",
            )):
                # Access-function side beside a Greek
                # architecture/institution remainder
                # binds by position (videopinacotheca /
                # pinacothecavideo), whatever the
                # remainder's attestation.
                return True
    # Category algebra over morphology classes
    # (B4-R35a/B4-R35b), both compound orders: a
    # person/access/non-descriptive side beside an
    # architecture-shape side binds; a descriptive
    # side beside an architecture-shape side
    # releases. Candidates include suffix splits
    # whose architecture side is unattested Greek
    # morphology (apodyterium class). Junk splits
    # never outrank the compound's own split:
    # candidates are weighted by attested sides,
    # and a descriptive release at equal weight
    # wins over a junk bind (ash+gatehouse over
    # ashgate+house). A whole attested ordinary
    # compound releases unless a retained
    # role/access side binds it.
    _candidates = list(splits) + [
        (other[:i], other[i:])
        for i in range(3, len(other) - 2)
        if (
            _arch_shape(other[:i])
            or _arch_shape(other[i:])
        )
        and (
            other[:i] in _ATTESTED
            or other[i:] in _ATTESTED
            or _person_shape(other[:i])
            or _person_shape(other[i:])
            or _descriptive_side(other[:i])
            or _descriptive_side(other[i:])
        )
    ]
    _bind_quality = 0
    _release_quality = 0
    for spec, final in _candidates:
        if len(spec) < 3 or len(final) < 3:
            continue
        if final in ("card", "code"):
            continue
        if (
            spec.endswith("s")
            and not spec.endswith(("ss", "is", "us"))
            and spec[:-1] in _ATTESTED_COMMON
            and _word_side("s" + final)
        ):
            # Plural junk split (sensors+mart /
            # clouds+mart): the singular boundary
            # is the compound's own split.
            continue
        for _side, _arch, _reverse in (
            (spec, final, False), (final, spec, True),
        ):
            if not _arch_shape(_arch):
                continue
            if _reverse and _side in tuple(_PLACE_HEADS) + _PLACE_DERIVATIONS:
                # Bare architecture final as reverse
                # side (house beside ashgate) is the
                # same compound read backwards, never
                # a binding subject.
                continue
            if _reverse and not _arch.endswith((
                "house", "box", "way", "hall", "room",
                "gate", "bridge", "tower", "yard",
                "ium", "eum", "ory", "ary", "ery",
                "ica", "ade", "ogue", "sept", "theca",
                "hedra", "dral",
            )) and _descriptive_side(_side):
                # Reverse descriptive release is a
                # compound architecture side beside a
                # descriptive final (gateway+amber);
                # a bare architecture noun beside a
                # descriptive coinage final
                # (silo+bat) is not that compound.
                continue
            if not (
                _side in _ATTESTED
                or _person_shape(_side)
                or _binding_side(_side)
                or _descriptive_side(_side)
            ):
                continue
            _quality = (
                1
                + (_side in _ATTESTED)
                + (_arch in _ATTESTED)
            )
            _long = min(len(_side), len(_arch)) >= 5
            if (
                _descriptive_side(_side)
                or _descriptive_compound_side(_side)
                or (
                    _sem(_side, _SEM_NATURAL)
                    and _side in _CREDENTIAL_KEYS
                    and not _sem(
                        _arch, _SEM_PRIM_PLACE
                    )
                    and _arch
                    not in _ARCHITECTURE_NOUNS
                )
            ) and (
                _side not in (
                    _ANATOMY_FINALS
                    | _BIOMETRIC_SPECIFIERS
                    | _ACCESS_FUNCTION
                    | _CHANNEL_SPECIFIERS
                    | _DEVICE_FINALS_R31
                    | _CREDENTIAL_KEYS
                )
                or (
                    _sem(_side, _SEM_NATURAL)
                    and not _sem(
                        _arch, _SEM_PRIM_PLACE
                    )
                    and _arch
                    not in _ARCHITECTURE_NOUNS
                )
            ) and not (
                _person_shape(_side)
                and _side not in _NATURE_SPECIFIERS
                and (
                    _side.endswith(("ite", "yte"))
                    or (
                        _side in _ATTESTED
                        and not (
                            _descriptive_arch_compound_side(
                                _side
                            )
                        )
                    )
                )
            ):
                _release_quality = max(
                    _release_quality,
                    _quality
                    + (
                        (
                            _long
                            or len(_side) <= 4
                        )
                        and (
                            _arch in _ATTESTED
                            or any(
                                _arch[:-len(_suf)]
                                in _ATTESTED
                                for _suf in (
                                    tuple(_PLACE_HEADS) + _PLACE_DERIVATIONS
                                )
                                if _arch.endswith(_suf)
                                and len(_arch)
                                - len(_suf) >= 4
                            )
                        )
                    ),
                )
                continue
            if other in _ATTESTED and not (
                _side in _PERSON_ROLE_NOUNS
                or _side in _PERSON_SPECIFIERS
                or _side in _ACCESS_FUNCTION
                or _side in _CHANNEL_SPECIFIERS
                or _side in _CREDENTIAL_KEYS
                or _arch in _PERSON_ROLE_NOUNS
                or _arch in _PERSON_SPECIFIERS
            ):
                _release_quality = max(
                    _release_quality,
                    _quality
                    + (
                        (
                            _long
                            or len(_side) <= 4
                        )
                        and (
                            _arch in _ATTESTED
                            or any(
                                _arch[:-len(_suf)]
                                in _ATTESTED
                                for _suf in (
                                    tuple(_PLACE_HEADS) + _PLACE_DERIVATIONS
                                )
                                if _arch.endswith(_suf)
                                and len(_arch)
                                - len(_suf) >= 4
                            )
                        )
                    ),
                )
                continue
            if _arch not in _ATTESTED and not _arch.endswith((
                "ium", "eum", "ory", "ary", "ery",
                "ica", "ogue", "sept", "theca",
                "hedra", "dral",
            )):
                _stem = _arch
                for _suf in sorted(
                    tuple(_PLACE_HEADS) + _PLACE_DERIVATIONS,
                    key=len, reverse=True,
                ):
                    if _arch.endswith(_suf):
                        _stem = _arch[:-len(_suf)]
                        break
                if not (
                    _stem in _ATTESTED_COMMON
                    or (
                        len(_stem) >= 4
                        and _stem in _ATTESTED
                    )
                ):
                    # Unattested architecture remainder
                    # with an unattested stem is a junk
                    # split (ashar+chway), not a
                    # structure side; safebox /
                    # signalbox / kilnhouse stems are
                    # attested.
                    continue
            if (
                _arch not in _ATTESTED
                and _arch.endswith(("ade", "yard"))
            ):
                # Unattested -ade/-yard remainder is a
                # junk split (orator+yjade), not an
                # architecture side; attested arcade /
                # courtyard bind by attestation.
                continue
            if not (
                _side in _ATTESTED_COMMON
                or _person_shape(_side)
                or _binding_side(_side)
            ):
                # Rare-attested junk side (ambers
                # class) never binds over the
                # compound's own descriptive split.
                continue
            if (
                _person_shape(_side)
                or _binding_side(_side)
                or not _descriptive_side(_side)
            ):
                _bind_quality = max(
                    _bind_quality,
                    _quality
                    + _long
                    + _person_shape(_side)
                    + (
                        _binding_side(_side)
                        or _side in _CHANNEL_SPECIFIERS
                        or _side in _ACCESS_FUNCTION
                    )
                    - (
                        len(_side) <= 3
                        and _arch not in _ATTESTED
                    ),
                )
    if _bind_quality > _release_quality:
        return True
    if _release_quality >= 3 and len(other) >= 7:
        # Descriptive release needs a compound-length
        # subject; a short coinage segmentation
        # (bat+imo) never releases by algebra.
        return False
    if (
        other.endswith(("ite", "yte"))
        and other in _ATTESTED
    ):
        # Whole attested mineral/ordinary -ite form
        # (magnetite / dunite) with no person/
        # architecture algebra verdict above.
        return None
    if not splits:
        return None
    for spec, final in splits:
        if final == "print" and spec != "foot" and (
            spec in _BIOMETRIC_SPECIFIERS
            or spec in _ANATOMY_FINALS
            or spec.endswith("ing")
            or spec in ("stride", "gait", "typing")
        ):
            # Biometric / activity print binds by
            # structure (thumbprint / strideprint /
            # typingprint); descriptive print compounds
            # (footprint / blueprint) release below.
            return True
    for spec, final in splits:
        if final in ("bell", "watch", "print") and (
            spec in ("stride", "cadence")
            or (
                spec.endswith("ing")
                and len(spec) >= 6
                and (
                    spec[:-3] in _ATTESTED
                    or spec[:-3] + "e" in _ATTESTED
                )
                and spec not in _DESCRIPTIVE_LEXICON
            )
        ):
            # Activity specifier on a weak final binds
            # by specifier class (stridewatch /
            # typingwatch, B4-R36a): an activity noun
            # or -ing activity derivation is biometric
            # evidence, not a descriptive specifier.
            return True
    for spec, final in splits:
        if final in ("bell", "watch") and (
            spec in _BIOMETRIC_SPECIFIERS
            or spec in _ANATOMY_FINALS
        ):
            # Anatomy specifier on a wearable/alarm
            # final binds even as a whole attested
            # compound (handbell / wristwatch, B4-R34a
            # overrides the r32 legal cell); descriptive
            # bell/watch compounds (doorbell / bluebell
            # / stopwatch) release below.
            return True
    for spec, final in splits:
        if final in ("watch", "bell", "print") and (
            (
                _descriptive_side(spec)
                or _descriptive_compound_side(spec)
                or (
                    spec in _ATTESTED
                    and any(
                        spec[:i] in _ATTESTED
                        and spec[i:] in _ATTESTED
                        for i in range(
                            3, len(spec) - 2
                        )
                    )
                )
            )
            and not _person_shape(spec)
            and spec not in _BIOMETRIC_SPECIFIERS
            and spec not in _ANATOMY_FINALS
            and spec not in _ACCESS_FUNCTION
        ):
            # Descriptive specifier on a weak final
            # releases by specifier class
            # (pocketwatch / doorbell / footprint,
            # B4-R35b); anatomy/biometric specifiers
            # bind in the loop above.
            return False
    for spec, final in splits:
        if final == "pad" and spec in (
            "ring", "dial", "call", "voice", "video",
            "chat", "message", "audio", "text",
        ):
            # Channel-medium specifier on pad binds
            # (dialpad / ringpad); descriptive pad
            # compounds (touchpad / keypad / elbowpad)
            # release below.
            return True
    for spec, final in splits:
        if final in _INSTRUMENT_FINALS and not (
            spec in _ARCHITECTURE_NOUNS
            or _person_spec(spec)
            or spec in _PERSON_SPECIFIERS
            or spec in _BIOMETRIC_SPECIFIERS
            or spec in _ANATOMY_FINALS
        ):
            # Entitlement-instrument final releases by
            # function (mealvoucher / ticketstub /
            # boardingpass), whatever the specifier's
            # access-inventory membership.
            return False
        if final == "phone" and spec not in _ACCESS_FUNCTION:
            # Instrument -phone final releases
            # (vibraphone / saxophone); access-function
            # specifier binds (smartphone).
            return False
        if final in ("cime", "lite") or other.endswith(
            ("cime", "phyllite")
        ):
            # Mineral suffix final releases (analcime).
            return False
        if final == "code" and (
            _descriptive_primary(spec)
            or spec in ("dial", "dress", "area")
        ):
            # Descriptive code compound releases
            # (dialcode / dresscode / areacode).
            return False
    for spec, final in splits:
        if final in (
            "key", "token", "secret", "password",
            "passphrase", "credential",
        ) and len(spec) >= 2 and other not in (
            _ORDINARY_CREDENTIAL_WORDS
        ) and spec not in _DESCRIPTIVE_LEXICON:
            # Glued strong-noun final binds on any
            # non-ordinary specifier (yubikey /
            # appsecret); ordinary key compounds
            # (monkey / turnkey) release by lexicon.
            return True
    for spec, final in splits:
        if final == "card" and len(spec) >= 2:
            if (
                (
                    _arch_shape(spec)
                    and not _sem(
                        spec, _SEM_PRIM_LOCATION
                    )
                )
                or _person_shape(spec)
                or (
                    spec in _ACCESS_FUNCTION
                    and spec.endswith(("er", "or"))
                    and spec in _ATTESTED
                )
                or (
                    len(spec) >= 4
                    and not any(
                        ch in "aeiou" for ch in spec
                    )
                )
                or spec in _ARCHITECTURE_NOUNS
                or (
                    spec in _ATTESTED
                    and spec not in _ATTESTED_COMMON
                    and not _descriptive_primary(spec)
                )
                or _person_spec(spec)
                or spec in _BIOMETRIC_SPECIFIERS
                or spec in _ANATOMY_FINALS
                or (
                    spec in _DEVICE_FINALS_R31
                    and spec not in (
                        "phone", "sim", "id", "key", "fob",
                        "badge", "watch", "band", "dongle",
                        "pager", "wearable", "handset",
                        "tablet", "laptop", "computer",
                        "monitor", "keyboard", "printer",
                        "speaker", "microphone", "intercom",
                        "doorphone", "ring", "chain",
                        "stroke", "screen", "display",
                        "console", "card",
                    )
                )
            ):
                # Network/apparatus specifier on card
                # binds (routercard); possession-factor
                # and ordinary card specifiers (phonecard
                # / simcard / buscard / giftcard) release.
                return True
            if spec in (
                # Identity/role, auth-control and
                # finance-charge specifiers on card bind
                # by function class (membershipcard /
                # securitycard / bankcard); ordinary
                # finance-instrument, transport, food,
                # possession and access card compounds
                # (creditcard / buscard / mealcard /
                # simcard / accesscard) release under
                # the r33 legitimate baseline.
                "membership", "member", "loyalty",
                "student", "staff", "visitor", "guest",
                "admin", "account", "security", "auth",
                "login", "entry", "pass", "prox", "chip",
                "tag", "mag", "bank", "cash", "pay",
                "charge", "prepaid",
            ):
                return True
            return False
    for spec, final in splits:
        if (
            ((
                spec in (
                    _ACCESS_FUNCTION
                    | _BIOMETRIC_SPECIFIERS
                    | _CREDENTIAL_KEYS
                )
                and final in (
                    _DEVICE_FINALS_R31
                    | _CHANNEL_SPECIFIERS
                    | _BIOMETRIC_SPECIFIERS
                    | _ARCHITECTURE_NOUNS
                )
            )
            or (
                spec in _CHANNEL_SPECIFIERS
                and final in (
                    _DEVICE_FINALS_R31
                    | _CHANNEL_SPECIFIERS
                    | _BIOMETRIC_SPECIFIERS
                )
                and final not in _DESCRIPTIVE_FINALS
            ))
            and final not in _DESCRIPTIVE_FINALS
            and len(spec) >= 3 and len(final) >= 3
        ):
            # Credential-context category pair binds
            # even as a whole attested compound
            # (smartphone / keystroke); descriptive
            # finals (touchpad / keypad) release below.
            return True
    for spec, final in splits:
        if (
            _binding_side(spec)
            and _binding_side(final)
            and final not in _DESCRIPTIVE_FINALS
            and final not in _INSTRUMENT_FINALS
            and len(spec) >= 3 and len(final) >= 3
            and spec not in _NATURE_SPECIFIERS
            and not any(
                _s in _NATURE_SPECIFIERS
                and _f in _ARCHITECTURE_NOUNS
                for _s, _f in splits
            )
            and not (
                other in _ATTESTED
                and _descriptive_primary(spec)
            )
        ):
            # A binding category pair split wins over a
            # descriptive junk split of the same letters
            # (marshal+barn, not marsh+albarn).
            return True
    for spec, final in splits:
        if _descriptive_primary(spec) and (
            len(spec) >= 4 and len(final) >= 3
        ) and not (
            _person_spec(spec)
            or spec in _PERSON_SPECIFIERS
            or spec in _PERSON_ROLE_NOUNS
            or spec in _BIOMETRIC_SPECIFIERS
            or (
                len(spec) >= 5
                and spec.endswith((
                    "ant", "ent", "ist", "ian", "ain",
                    "al",
                ))
            )
        ) and (
            final in _DESCRIPTIVE_FINALS
            or final in _ARCHITECTURE_NOUNS
            or (
                spec in _NATURE_SPECIFIERS
                and final in _ATTESTED
            )
            or (
                final in _ATTESTED
                and final.endswith((
                "ade", "unda", "path", "way", "walk",
                "mill", "cote", "ary", "ery", "ory",
                "ine", "ster", "house", "hall", "room",
                "gate", "door", "bridge", "tower",
                "vault", "jetty", "silo", "theca",
                ))
            )
        ) and final not in (
            _ACCESS_FUNCTION | _BIOMETRIC_SPECIFIERS
            | _DEVICE_FINALS_R31 | _CREDENTIAL_KEYS
            | _ANATOMY_FINALS | _PERSON_SPECIFIERS
            | _PERSON_ROLE_NOUNS
            | frozenset((
                "gift", "license", "serial", "magic",
                "voucher", "coupon", "promo",
                "subscription", "entitlement", "wallet",
                "user", "session", "device", "hardware",
                "sim", "fob", "dongle", "pager", "auth",
                "login", "identity",
            ))
        ) and not _person_spec(final) and not final.endswith((
            "ine", "vis", "mur", "bia", "num", "cla",
            "bra", "arm", "bone", "cage", "cap", "nail",
            "lid", "drum", "pipe",
        )):
            return False
    # A descriptive-final split (valet+reader) is the
    # compound's own structure; an alternative junk
    # split (vale+treader) never overrides it. Later
    # layers still judge anatomy/device pairs
    # (jawbone+reader) on their own terms.
    for spec, final in splits:
        if final in (
            "reader", "card", "code", "seed", "phrase",
        ) and (
            _anatomy_spec(spec, final)
            or spec.endswith((
                "ine", "vis", "mur", "bia", "num", "cla",
                "bra", "arm", "bone", "cage", "cap",
                "nail", "lid", "drum", "pipe",
            ))
        ):
            # Anatomy specifier on a credential-context
            # descriptive final binds (spine+reader,
            # jawbone+reader); person/descriptive
            # specifiers on reader release as residual
            # descriptive ambiguity (valetreader).
            return True
    if any(
        final in _DESCRIPTIVE_FINALS
        for spec, final in splits
        if len(spec) >= 3
    ):
        return None
    suffix_fragments = (
        "ite", "ute", "ise", "oise", "ette", "eau",
        "oix", "ais", "ois", "ier", "iere", "eur",
        "euse", "age", "ade", "ine", "ose", "ase",
        "ium", "ia", "ic", "al", "ous", "ary", "ery",
        "ory", "ity", "ness", "ment", "tion", "sion",
        "cian", "tian", "sian", "ony", "eous", "ious",
    )
    for spec, final in splits:
        if len(spec) < 4 or len(final) < 4:
            # Short sides bind only as a credential-
            # context category (nun+chapel class stays a
            # recorded residual); junk splits of rare
            # ordinary words (che+rimoya) never bind.
            if not (
                len(spec) >= 3 and len(final) >= 3
                and (
                    spec in _ACCESS_SPECIFIERS
                    or spec in _BIOMETRIC_SPECIFIERS
                    or final in _ACCESS_SPECIFIERS
                    or final in _BIOMETRIC_SPECIFIERS
                    or final in _ARCHITECTURE_FINALS
                )
            ):
                continue
        if final in suffix_fragments:
            continue
        if _descriptive_primary(spec) and (
            other in _ATTESTED
            or final in _DESCRIPTIVE_FINALS
            or final in _ARCHITECTURE_NOUNS
        ) and not (
            _person_spec(spec)
            or spec in _PERSON_SPECIFIERS
            or (
                len(spec) >= 5
                and spec.endswith((
                    "er", "or", "ant", "ent", "ist", "ian",
                    "ain", "al",
                ))
            )
        ):
            # Lexicon specifier releases only as a whole
            # attested compound (watchtower) or on a
            # descriptive/architecture final; an
            # unattested compound of two word sides
            # (chapel+monk, barn+priest) binds by
            # structure whatever the specifier lexicon.
            continue
        if final in _DESCRIPTIVE_FINALS:
            continue
        if any(
            _s in _NATURE_SPECIFIERS
            and _f in _ARCHITECTURE_NOUNS
            for _s, _f in splits
        ):
            continue
        # Rarity is never a release condition
        # (B4-R34a): a compound of two attested word
        # sides binds by structure even when both are
        # rare (abbessapse / mullahbelfry). Only a
        # Greek/Latin combining form -- a side that is
        # neither attested nor a binding category --
        # beside a non-binding side is rare ordinary
        # morphology (phascogale / antechinus /
        # cherimoya).
        if (
            not _binding_side(spec)
            and not _binding_side(final)
        ):
            # Neither side carries a binding category:
            # a rare ordinary lexeme or junk segmentation
            # of one (cheri+moya), not a bound compound.
            # A rare person/architecture pair binds
            # because at least one side is a binding
            # category by function or agent morphology.
            continue
        if other in _ATTESTED and not (
            _person_spec(spec)
            or _person_spec(final)
            or spec in _PERSON_SPECIFIERS
            or final in _PERSON_SPECIFIERS
            or spec in _ARCHITECTURE_NOUNS
            or final in _ARCHITECTURE_NOUNS
            or spec in _ACCESS_FUNCTION
            or final in _ACCESS_FUNCTION
            or spec in (
                "thumb", "face", "iris", "voice", "palm",
                "finger", "retina", "vein", "gait",
            )
            or final in (
                "thumb", "face", "iris", "voice", "palm",
                "finger", "retina", "vein", "gait",
            )
        ):
            # Whole attested ordinary compound
            # (feldspar / goldeneye) releases by
            # attestation; only a person/architecture/
            # access/biometric category pair binds as a
            # whole attested compound (wicketkeeper).
            continue
        if (
            final in _ARCHITECTURE_NOUNS
            and _descriptive_primary(spec)
        ):
            # Descriptive architecture compound
            # (water+tower); person/access specifiers
            # on the same final bind above by category.
            continue
        return True
    return None


@functools.lru_cache(maxsize=8192)
def _compound_subject_binds(other):
    """Compound subject binds by structure (B4-R32a):
    a segmentable two-segment compound subject beside
    a bound tail binds unless it releases as a whole
    lexicon / short-signal / ordinary word, a whole
    attested ordinary compound with no credential-
    context category pair (doorbell / handbell /
    notebook), or a narrow descriptive cover
    (indexcard / seedbank). The final/specifier/
    anatomy/lifecycle root need not appear in any
    decision list: parkingwicket, valetwicket and
    jawbonereader bind exactly like parkingbeacon.
    Residual, recorded: a descriptive compound ending
    in a novel final outside _DESCRIPTIVE_FINALS and
    unattested as a whole false-blocks; a person-role
    specifier on a descriptive final releases with
    the descriptive compounds."""
    if not other.isalpha() or not 6 <= len(other) <= 24:
        return False
    if (
        _word_set_hit(other, _DESCRIPTIVE_LEXICON)
        or _word_set_hit(other, _SHORT_ORDINARY_SIGNAL)
        or other in _ORDINARY_CREDENTIAL_WORDS
    ):
        return False
    structural = _structural_compound(other)
    if structural is not None:
        return structural
    if _category_pair_binds(other):
        return True
    if _descriptive_cover(other):
        return False
    if other in _ATTESTED_COMMON:
        return False
    if any(
        len(segs) == 2
        and segs[-1] not in (
            "ite", "ute", "ise", "oise", "ette", "eau",
            "oix", "ais", "ois", "ier", "iere", "eur",
            "euse", "age", "ade", "ine", "ose", "ase",
            "ium", "ia", "ic", "al", "ous", "ary", "ery",
            "ory", "ity", "ness", "ment", "tion", "sion",
            "cian", "tian", "sian", "ony", "eous", "ious",
        )
        and (
            segs[0] in _ACCESS_SPECIFIERS
            or segs[0] in _CHANNEL_SPECIFIERS
            or segs[0] in _BIOMETRIC_SPECIFIERS
            or segs[0] in _DEVICE_FINALS_R31
            or segs[0] in _CREDENTIAL_KEYS
            or segs[0] in _ANATOMY_FINALS
            or _anatomy_spec(segs[0], segs[1])
            or _person_spec(segs[0])
            or segs[1] in _ACCESS_SPECIFIERS
            or segs[1] in _CHANNEL_SPECIFIERS
            or segs[1] in _BIOMETRIC_SPECIFIERS
            or segs[1] in _DEVICE_FINALS_R31
            or segs[1] in _CREDENTIAL_KEYS
            or segs[1] in _ANATOMY_FINALS
            or segs[1] in _ARCHITECTURE_FINALS
            or (
                segs[1] in _DESCRIPTIVE_FINALS
                and (
                    segs[0] in _COVER_LEXICON
                    or _is_common(segs[0])
                )
            )
        )
        and any(
            seg in _COVER_LEXICON
            or _word_set_hit(seg, _SHORT_ORDINARY_SIGNAL)
            or _is_common(seg)
            or seg in _ACCESS_SPECIFIERS
            or seg in _CHANNEL_SPECIFIERS
            or seg in _BIOMETRIC_SPECIFIERS
            or seg in _DEVICE_FINALS_R31
            or seg in _CREDENTIAL_KEYS
            or seg in _ANATOMY_FINALS
            for seg in segs
        )
        for segs in _segmentations(other)
    ):
        # A compound of two attested-rare morphemes
        # (kunzite = kunz+ite) is rare ordinary
        # vocabulary, not a bound subject compound; a
        # descriptive compound with no credential-
        # context category on either side (numbat /
        # santol) releases the same way.
        return True
    # Coinage specifier on a device final (libraryxcard)
    # or device specifier on a novel final: the category
    # morpheme binds by position even when the other
    # side does not segment.
    if any(
        other.endswith(final)
        and len(other) - len(final) >= 3
        for final in _DEVICE_FINALS_R31
    ) or any(
        other.startswith(spec)
        and len(other) - len(spec) >= 3
        for spec in _DEVICE_FINALS_R31
    ):
        return True
    # Positional category pair (B4-R32a): a compound
    # splitting into two credential-context morphemes
    # binds by structure even when neither side is in
    # a decision list (safeboxparking / wicketdoorman /
    # lanterncard class). A descriptive compound with
    # one category morpheme and a descriptive final
    # (cloudberry) releases by cover / attestation.
    _edge = (
        _ACCESS_SPECIFIERS | _CHANNEL_SPECIFIERS
        | _BIOMETRIC_SPECIFIERS | _DEVICE_FINALS_R31
        | _CREDENTIAL_KEYS | _ANATOMY_FINALS
        | _ARCHITECTURE_FINALS | _PERSON_SPECIFIERS
    )
    if any(
        other[:i] in _edge and other[i:] in _edge
        for i in range(3, len(other) - 2)
    ):
        return True
    if _is_attested(other):
        return False
    if _foreign_shape_release(other):
        return False
    return False


@functools.lru_cache(maxsize=16384)
def _foreign_shape_release(other):
    """Unattested foreign morphology (B4-R31b): a
    subject outside attestation with a consonant
    cluster / doubled letter / vowel digraph at length
    >= 6, or a vowel-digraph final-vowel shape at
    length >= 5 (suona / cupuacu class), or -ite with a
    clustered / digraph / doubled / y stem, releases as
    a rare loanword shape. Residual, recorded: a
    coinage built in exactly these shapes passes;
    regular-shape coinage binds by _short_coinage_shape
    and the unattested default."""
    if not other.isalpha() or len(other) < 5:
        return False
    if _is_attested(other):
        return False
    if _structural_compound(other) is True:
        # A binding category compound (thumb +
        # pinacotheca) is not a foreign lexeme.
        return False
    if (
        other.endswith(("is", "us")) and len(other) <= 7
    ) or _truncation_shape(other):
        # -is/-us coinage and truncation stems bind by
        # shape (B4-R32a); cluster morphology is not a
        # loanword release for them.
        return False
    if other.endswith("ow") or other[0] in "aeiou":
        # Rare ordinary shape (B4-R32b): unattested
        # -ow-final and vowel-initial forms (serow /
        # oribi class) release as rare loanword /
        # animal-name morphology.
        return True
    digraph = any(
        other[i] in "aeiou" and other[i + 1] in "aeiou"
        for i in range(len(other) - 1)
    ) or any(
        other[i:i + 2] in ("aw", "ey", "oy", "ay", "ow")
        for i in range(len(other) - 1)
    )
    if len(other) >= 6 and (
        _has_cluster(other) or digraph
    ):
        return True
    # Length-5 loanword shapes (B4-R33b): doubled
    # consonant (murre) or cluster + digraph (shawm)
    # release as rare ordinary morphology; -ite
    # mineral forms (dunite / pyroxenite) and y-glide
    # final-vowel forms at length >= 7 (cherimoya)
    # release the same way. Regular-shape coinage
    # without these marks still binds by default.
    if len(other) == 5 and (
        (
            other.endswith("e")
            and other[1] in "aeiou"
            and other[2] == other[3]
            and other[2] not in "aeiou"
        )
        or (_has_cluster(other) and digraph)
        or (
            _has_cluster(other)
            and any(
                other[i] in "aeiouy"
                and other[i + 1] in "aeiouy"
                for i in range(len(other) - 1)
            )
        )
    ):
        return True
    if other.endswith("ite") and len(other) >= 6:
        return True
    if (
        len(other) >= 7
        and other[-1] in "aeiou"
        and "y" in other[1:-1]
    ):
        return True
    return digraph and other[-1] in "aeiou"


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
    if other in _FORMAT_STANDARDS or (
        any(form in _FORMAT_STANDARDS for form in forms)
        and not _truncation_shape(other)
    ):
        # Plural-form standards release never inherits
        # to a truncation stem (opu beside opus).
        return False
    if noun == "code" and (
        other in _DESCRIPTIVE_STANDARDS
        or (
            any(
                form in _DESCRIPTIVE_STANDARDS
                for form in forms
            )
            and not _truncation_shape(other)
        )
    ):
        return False
    if other == "ai" and noun in ("seed", "pin", "phrase"):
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
    if other in ("voucher", "coupon"):
        # Entitlement instrument nouns are descriptive
        # compound specifiers, not credential subjects
        # alone (voucher_code / coupon_code pass);
        # serial and session/wallet/device subjects
        # still bind by field root below.
        return False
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
    structural = (
        _structural_compound(other)
        if other.isalpha() and 6 <= len(other) <= 24
        else None
    )
    if structural is not None:
        return structural
    # Attested ordinary vocabulary releases by
    # attestation (B4-R33b): a whole attested word
    # (mandrill / goldeneye / voucher / coupon) is
    # ordinary descriptive vocabulary beside a
    # composition noun, whatever compound segmentation
    # its letters admit (man+drill, golden+eye).
    # Coinage shapes and lifecycle derivations above
    # still bind; unattested subjects bind by default
    # below.
    if (
        len(other) >= 5
        and _foreign_shape_release(other)
        and (
            "w" in other[1:]
            or "y" in other[1:-1]
            or any(
                other[i:i + 2] in (
                    "io", "eo", "uo",
                )
                for i in range(len(other) - 1)
            )
        )
        and not _truncation_shape(other)
        and not other.endswith(("is", "us"))
        and not _compound_subject_binds(other)
    ):
        # Glide / digraph foreign morphology (B4-R34b):
        # a rare ordinary loanword shape (kowari /
        # fonio) releases before the regular-shape
        # coinage class, which has no glide or digraph
        # by construction.
        return False
    if _short_coinage_shape(other):
        return True
    if _abbreviation_modifier(other) and other not in (
        _COVER_LEXICON
    ) and not _is_common(other):
        # Abbreviation shape (xyz / rst / klm) binds
        # before attestation; common ordinary words
        # in the same shape release by attestation.
        return True
    if _compound_segmentation(other) and not other.endswith(
        _WEAK_HEADS + ("card",)
    ):
        # Field-root compound segmentation binds before
        # attestation (email = e+mail, wechat = we+chat);
        # weak-final attested compounds (touchpad /
        # keypad / handbell) and card compounds release
        # by the structural layer above.
        return True
    if _is_attested(other):
        return False
    if _compound_subject_binds(other):
        return True
    if _rare_ordinary_release(other):
        return False
    if _descriptive_cover(other):
        return False
    if _foreign_shape_release(other) and not (
        _short_coinage_shape(other)
    ):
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
        return _short_coinage_shape(other) and not any(
            len(segs) == 2
            and segs[0] == "key"
            and segs[-1] in _WEAK_HEADS
            for segs in _segmentations(other)
        )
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
    # not pin+ewoodpin), unless a binding segmentation
    # exists (pinpadcode = pinpad+code, not pin+padcode).
    _binding_segmentation = any(
        (
            component.endswith(noun)
            and len(component) - len(noun) >= 2
            and _composition_binds(
                component[:-len(noun)], noun
            )
        )
        or (
            component.startswith(noun)
            and len(component) - len(noun) >= 2
            and _composition_binds(
                component[len(noun):], noun
            )
        )
        for noun in _COMPOSITION_NOUNS
    )
    if _binding_segmentation:
        return True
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
    descriptive_release = False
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
                descriptive_release = True
        if component.endswith(noun) and len(component) > len(noun):
            prefix = component[:-len(noun)]
            if len(prefix) >= 2 and _composition_binds(prefix, noun):
                return True
            if _descriptive_modifier(prefix):
                descriptive_release = True
    if descriptive_release:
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
            ) and any(
                c not in _COMPOSITION_NOUNS
                and c not in _VALUE_NOUNS
                for c in components
            ) and not (
                "env" in components and "var" in components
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
                        or (
                            _descriptive_cover(_joined)
                            and not _compound_subject_binds(
                                _joined
                            )
                        )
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
            # Non-object shape (B4-R33a): a bound subject
            # key named as a bare string / array element
            # binds by presence, whatever container holds
            # it; descriptive keys stay legal.
            _components = _key_components(token)
            if (
                any(
                    c in _COMPOSITION_NOUNS
                    for c in _components
                )
                and _credential_key(_components)
                and not _descriptive_key(_components)
                and (
                    (match.start() > 0 and normalized[
                        match.start() - 1] in "\"'[")
                )
            ):
                return True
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
            # Any value shape (B4-R33a): a composition-
            # noun key whose subject binds binds with a
            # number / null / boolean / array / object
            # value exactly as with a secret string;
            # only an empty or placeholder value releases
            # (api_key: "" stays a template placeholder).
            if any(
                c in _COMPOSITION_NOUNS for c in components
            ) and any(
                c not in _COMPOSITION_NOUNS
                and c not in _VALUE_NOUNS
                for c in components
            ) and not (
                "env" in components and "var" in components
            ):
                _window = window.strip().strip(",")
                if _window and not re.fullmatch(
                    r"(\"\"|''|\[\]|\{\}|<[^>]*>|"
                    r"\$\{[^}]*\}|your[-_][a-z0-9_-]*|"
                    r"placeholder|example|changeme|todo|"
                    r"redacted|xxx+|[a-z][a-z0-9]*"
                    r"(?:_[a-z0-9]+)*_(?:key|token|secret|"
                    r"password|env|var))",
                    _window.strip("\"'").lower(),
                ):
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
    # Strong value shapes block on shape wherever they
    # appear (B4-R33a): a JWT or a 64-hex digest under
    # a descriptive key (note / data) is still a strong
    # credential form; descriptive masking never
    # releases a strong shape.
    if re.search(
        r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
        r"\.[A-Za-z0-9_-]{8,}",
        normalized,
    ):
        return True
    if re.search(
        r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}"
        r"(?![0-9a-fA-F])",
        normalized,
    ):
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
        "bluetooth", "nfc", "webauthn", "fido",
        # smartcard / voucher / coupon removed: r33
        # legitimate baseline (review 6421908726)
        # supersedes the r25 channel expectation for
        # ordinary card/entitlement compounds.
        "satellite",         # author hold-outs per family, not named in r25
        "enrollment", "provisioning", "revocation",
        "attestation", "assertion", "challenge", "unlock",
        "redeem", "promo", "iris",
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
        "esim", "faceid", "touchid", "pinpad",
        "fob", "keyfob", "dongle", "yubikey", "webcam",
        "intercom", "pager", "hotp", "sso",  # doorbell: r31 legal
        "pairing", "deactivation", "reactivation",
        "signin", "signon", "logon", "logoff", "reauth",
        "barscan", "pad",
        # author novel credential hold-outs, generated by
        # the same morphemes (door+cam, smart+watch,
        # key+card, web+cam siblings, sign/log family)
        "doorcam", "smartwatch", "passcard",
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
        # B4-R34a: handbell binds (anatomy + weak final).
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
    # Ordinary card compounds (credit/debit/gift/smart/
    # access/key card) are legitimate under the r33
    # baseline and removed from this blocked list;
    # identity/auth/finance-charge card specifiers
    # still bind by function class.
    _access = (
        "membership", "member",
        "prox", "chip", "tag", "mag",
        "entry", "door", "pass", "bank", "cash",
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
        if _rare_ordinary_release(_w):
            continue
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
        "m4v m4a m4b m4p m2ts mts asf rmvb ts eps psd "
        "tga pcx dds exr cr2 nef dng arw orf rw2 pef sr2 "
        "x3f eac3 utf32 wasm jxl oga spx ra gsm dtshd "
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
        "thumbpad", "videochannel",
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
    # Access-specifier card compounds are ordinary
    # descriptive compounds under the r33 legitimate
    # baseline (buscard / mealcard / accesscard pass,
    # review 6421908726); the r29 access+card blocked
    # expectation is superseded. Architecture/person
    # specifier card compounds still bind (r33 matrix
    # below).
    _r29_body = (
        "knuckle heel scalp tongue breath heartbeat pulse "
        "chin neck elbow shoulder wrist ankle"
    ).split()
    for _b, _h in _it.product(
        _r29_body, ("pad", "fob", "lock", "gate", "card")
    ):
        # r31 legal baseline supersedes r29 for ordinary
        # anatomy + weak pad (elbowpad / shoulderpad).
        if _h == "pad" and _b in ("elbow", "shoulder"):
            continue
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
            if _rare_ordinary_release(_form):
                # B4-R32b tier residual: attested-rare
                # coinage releases with rare ordinary
                # vocabulary (bakari class).
                continue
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
                _rare_ordinary_release(_form)
                or _is_common(_form)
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

    # r31 matrix (review 6421445359, fix list 7860565968):
    # B4-R31a bound sibling escapes -- access/channel
    # specifiers x lexicon device finals in BOTH orders,
    # glued and segmented; device + anatomy tails;
    # coinage shape families generated by dimension
    # (single-nucleus CVC, name-attested CV-CV, truncated
    # -is stems, length-5 vowel-final, length-6 regular),
    # NOT filtered by descriptive cover; lifecycle verb
    # paradigm (renew/expire/suspend class) generated by
    # derivation. B4-R31b legitimate baseline at zero
    # false blocks (ordinary attested compounds, format
    # standards, rare ordinary semantic-field words,
    # descriptive compounds) x every composition noun.
    _r31_blocked = 0
    _r31_legal = 0
    for _a, _b in _it.product(
        ("parking", "video", "entry", "smart", "access",
         "security", "transit", "metro", "loyalty", "tag",
         "bar", "mag", "prox", "credit", "gift", "bank"),
        ("beacon", "locker", "cabinet", "checkpoint",
         "module", "unit", "post", "tower", "exchange",
         "switch", "modem", "grid", "tunnel", "cable",
         "path", "route", "reader", "scanner", "panel",
         "valve", "meter", "antenna", "controller",
         "barrier", "intercom", "turnstile"),
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code", f"{_b}_{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r31_blocked += 1
    for _a, _b in _it.product(
        ("beacon", "locker", "sensor", "camera", "badge",
         "scanner"),
        ("forehead", "temple", "cartilage", "tendon",
         "ligament", "muscle", "elbow", "shoulder", "knee",
         "ankle", "wrist", "neck", "chin", "heel",
         "knuckle", "scalp", "tongue"),
    ):
        for _key in (f"{_a}{_b}_code", f"{_a}_{_b}_pin"):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r31_blocked += 1
    _r31_coin = set()
    for _c1, _v, _c2 in _it.product(
        "bcdfghjklmnpqrstvwxz", "aeiou", "bcdfghjklmnpqrstvwxz"
    ):
        _w = _c1 + _v + _c2
        if not (
            _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            or _word_set_hit(_w, _SHORT_ORDINARY_SIGNAL)
            or _w in _FORMAT_STANDARDS
            or _w in _DESCRIPTIVE_STANDARDS
            or _w in _DESCRIPTIVE_COMPONENTS
            or _w in _VALUE_NOUNS
            or _w in _CREDENTIAL_KEYS
        ):
            _r31_coin.add(_w)
    for _s1, _s2 in _it.product(_syl, _syl):
        _r31_coin.add(_s1 + _s2)
        _r31_coin.add(_s1 + _s2 + "i")
        _r31_coin.add(_s1 + _s2 + "a")
    for _w in (
        "zab mib tug fov dug sib lob mez tav wib nuk poz "
        "viz moz kel vor zim kim wex kara mori mose nora "
        "lotu haha meta tutu mora speci oasi hamera petas "
        "morra raita"
    ).split():
        _r31_coin.add(_w)
    for _w in sorted(_r31_coin):
        if (
            _rare_ordinary_release(_w)
            or (_w.endswith("u") and _w in _ATTESTED_COMMON)
            or _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            or _word_set_hit(_w, _SHORT_ORDINARY_SIGNAL)
        ):
            # B4-R32b tier residual: attested-rare
            # coinage (morra / raita / zab class)
            # releases with rare ordinary vocabulary.
            continue
        for _noun in ("code", "pin"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r31_blocked += 1
    for _root in (
        "renew", "expire", "suspend", "disable", "reassign",
        "reopen", "terminate", "cancel", "lapse", "void",
        "annul", "deactivate", "reactivate", "prolong",
        "rescind",
    ):
        for _form in (
            _root, _root + "s",
            _root.rstrip("e") + "ing",
            _root.rstrip("e") + "ed",
            _root + "d" if _root.endswith("e")
            else _root + "ed",
        ):
            for _noun in ("code", "pin", "token"):
                assert _credential_key(
                    _key_components(f"{_form}_{_noun}")
                ), f"{_form}_{_noun}"
                _r31_blocked += 1
    for _w in (
        "areacode dresscode phrasebook seedbank transcode "
        "poppyseed seedpod scrubbrush flugelhorn sardony "
        "toml djvu tflite dfont lwo usdc aax ktx2 erhu "
        "suona quokka numbat santol shamisen guzheng upma "
        "loquat medlar feijoa cupuacu canistel zaatar "
        "millefeuille salsify farfalle fusilli pappardelle "
        "orecchiette cavatelli gnocchetti malfatti "
        "strozzapreti dsf dff xcf qoi aqt ezt gsub xas og "
        "sp te elbowpad shoulderpad shinpad indexcard "
        "notecard placecard namecard playingcard "
        "tradingcard recipecard ebookreader mindreader "
        "watergate saletag doorbell dinnerbell candystripe "
        "heatwave icestorm brazilnut angora clavichord "
        "koto duduk shakuhachi celesta lapislazuli "
        "notebook handbook textbook workbook yearbook "
        "postcard flashcard trackpad mousepad notepad "
        "footprint eyeball handbag stopwatch phonebook "
        "meadowbrook cloudberry riverstone pinewood "
        "snowfield harborlight pricetag potatochip "
        "casinochip pokerchip woodchip nametag dogtag "
        "luggagetag librarycard balalaika bouzouki "
        "didgeridoo mbira ngoni guqin injera berbere "
        "dukkah harissa muhammara okapi tapir civet genet "
        "fossa quoll dingo paca agouti coati olingo tayra "
        "zorilla rhea kakapo takahe"
    ).split():
        for _noun in (
            "code", "seed", "phrase", "pin", "token"
        ):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r31_legal += 1
    for _key in ("ai_seed", "ai_code", "ai_pin"):
        assert not _credential_key(
            _key_components(_key)
        ), _key
        _r31_legal += 1
    assert _r31_blocked >= 4000, _r31_blocked
    assert _r31_legal >= 500, _r31_legal
    blocked += _r31_blocked
    legal += _r31_legal

    # r32 matrix (review 6421678107, fix list 7861212789):
    # B4-R32a bound sibling escapes -- novel device /
    # architecture finals disjoint from the decision
    # lists x access/channel/biometric specifiers, both
    # orders, glued and segmented, plus nested / export
    # template shapes; both-novel person-role specifier
    # x novel final; fresh anatomy finals disjoint from
    # _ANATOMY_FINALS x device finals; coinage generated
    # by dimension (-us/-is truncation stems of common
    # singulars, length-6 -is/-us syllable families,
    # common CVC); lifecycle fresh-root derivation
    # paradigm. B4-R32b legitimate fresh hold-outs
    # (rare animals / instruments / ordinary compounds)
    # at zero false blocks x every composition noun.
    # Author hold-outs in every family (lantern /
    # postbox / doorman / caretaker / forearm / okapi /
    # impala class) are generated here, not named by
    # any FAIL.
    _r32_blocked = 0
    _r32_legal = 0
    for _a, _b in _it.product(
        ("parking", "video", "entry", "smart", "access",
         "security", "thumb", "card", "transit", "metro",
         "loyalty"),
        ("wicket", "sentry", "gantry", "pedestal",
         "cradle", "vault", "pillar", "archway",
         "portico", "turnpike", "tollbooth", "gatehouse",
         "lantern", "postbox", "mailbox", "dropbox",
         "strongbox", "safebox", "keybox", "turnstile",
         "barrier", "intercom", "locker", "cabinet",
         "checkpoint"),
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code", f"{_b}_{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r32_blocked += 1
    for _key in (
        "parkingwicket_code", "valetvault_pin",
        "jawbonereader_code", "statu_code", "quinis_code",
        "revoked_token", "cancellation_code",
    ):
        for _raw in (
            f'{{"{_key}": "{hex32}"}}',
            f'{{"export": {{"items": '
            f'[{{"{_key}": "{hex32}"}}]}}}}',
            f'{{"nested": {{"{_key}": "{hex32}"}}}}',
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _raw.encode()
                )
            except AssertionError:
                _r32_blocked += 1
            else:
                raise AssertionError(_key)
    for _a, _b in _it.product(
        ("valet", "janitor", "concierge", "custodian",
         "butler", "porter", "doorman", "caretaker",
         "attendant", "warden", "steward", "guard",
         "keeper", "watchman", "gatekeeper",
         "housekeeper"),
        ("wicket", "sentry", "gantry", "vault", "pillar",
         "gatehouse", "lantern", "postbox"),
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_token",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r32_blocked += 1
    for _a, _b in _it.product(
        ("jawbone", "collarbone", "ribcage", "kneecap",
         "toenail", "fingernail", "eyelid", "nostril",
         "eardrum", "windpipe", "spine", "pelvis",
         "femur", "tibia", "shoulderblade", "breastbone",
         "cheekbone", "hipbone", "shinbone", "tailbone",
         "cranium", "sternum", "clavicle", "scapula",
         "vertebra", "forearm"),
        ("reader", "sensor", "scanner", "beacon",
         "terminal", "kiosk", "detector"),
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r32_blocked += 1
    for _w in (
        "status campus virus focus census nucleus "
        "syllabus consensus apparatus bonus cactus "
        "walrus pelvis axis diagnosis species oasis "
        "basis thesis crisis analysis"
    ).split():
        _stem = _w[:-1]
        if _stem in _ATTESTED_COMMON:
            continue
        assert _credential_key(
            _key_components(f"{_stem}_code")
        ), _stem
        _r32_blocked += 1
    for _a in (
        "quin bran stel grav plum tren flor clar mord "
        "trist"
    ).split():
        for _suf in ("is", "us"):
            _w = _a + _suf
            if _rare_ordinary_release(_w):
                continue
            assert _credential_key(
                _key_components(f"{_w}_code")
            ), _w
            _r32_blocked += 1
    for _w in ("kar", "sol"):
        for _noun in ("code", "pin", "token"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), _w
            _r32_blocked += 1
    for _root in (
        "cancel", "revok", "invalidat", "supersed",
        "retir", "withdraw", "froz", "block", "annul",
        "rescind", "void", "terminat", "suspend",
        "expir", "renew", "deactivat", "reactivat",
        "prolong", "disabl",
    ):
        for _form in (
            _root, _root + "s", _root + "ed",
            _root + "ing", _root + "ation", _root + "en",
            _root + "n",
        ):
            assert _credential_key(
                _key_components(f"{_form}_code")
            ), _form
            _r32_blocked += 1
    for _w in (
        "oribi serow bongo kudu nyala pagoda "
        "takin saiga okapi agouti impala erhu "
        "koto duduk angora quokka numbat santol tapir "
        "civet genet fossa quoll dingo paca coati "
        "olingo tayra zorilla rhea kakapo takahe "
        "balalaika bouzouki didgeridoo mbira ngoni "
        "guqin shamisen guzheng suona clavichord "
        "celesta shakuhachi indexcard elbowpad seedbank "
        "brazilnut ebookreader mindreader librarycard "
        "watertower watchtower lighthouse notebook "
        "handbook textbook workbook yearbook phonebook "
        "phrasebook postcard footprint eyeball handbag "
        "stopwatch meadowbrook cloudberry riverstone "
        "pinewood snowfield harborlight pricetag "
        "potatochip dogtag doorbell dinnerbell "
        "candystripe icestorm scrubbrush dresscode "
        "areacode transcode poppyseed seedpod placecard "
        "namecard playingcard tradingcard recipecard "
        "saletag shoulderpad shinpad dancepad keypad "
        "touchpad trackpad mousepad notepad kunzite "
        "veloute bearnaise mirepoix feldspar chalcedony "
        "rhyolite diorite tanzanite siltstone mudstone "
        "claystone menu guru haiku status focus campus "
        "virus census bonus cactus walrus tennis pelvis "
        "tar zip war bin jar dll rpm deb"
    ).split():
        for _noun in (
            "code", "seed", "phrase", "pin", "token"
        ):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r32_legal += 1
    assert _r32_blocked >= 2200, _r32_blocked
    assert _r32_legal >= 500, _r32_legal
    blocked += _r32_blocked
    legal += _r32_legal

    # r33 matrix (review 6421908726, fix list
    # 7861939924): B4-R33a bound/strong sibling escapes
    # -- person-role specifiers and architecture finals
    # generated by morphology/function classes beyond
    # the decision lists (agent suffixes and bare role
    # nouns x structure finals, both orders, glued and
    # segmented), novel finals, lifecycle annul/refuse/
    # destroy paradigm, CVC / -is/-us / truncation
    # coinage generated by syllable rules, weak-final
    # biometric print compounds, nested/export/
    # non-object shapes, JWT and 64-hex strong forms
    # under descriptive keys. B4-R33b legitimate
    # hold-outs (rare animals/instruments, ordinary
    # card compounds, descriptive architecture
    # compounds) disjoint from code vocabularies.
    _r33_blocked = 0
    _r33_legal = 0
    for _a, _b in _it.product(
        ("usher", "bellhop", "bellboy", "marshal",
         "bailiff", "constable", "sheriff", "jailer",
         "warder", "sentinel", "monk", "priest", "nurse",
         "cook", "chef", "judge", "mayor", "chief",
         "knight", "sailor", "farmer", "teacher",
         "doctor", "hunter", "miner", "driver", "leader",
         "manager", "owner", "worker", "writer",
         "singer", "actor", "artist", "lawyer",
         "captain", "general", "sergeant", "ranger",
         "pirate", "thief"),
        ("esplanade", "colonnade", "rotunda",
         "mezzanine", "dovecote", "granary", "silo",
         "causeway", "boardwalk", "promenade",
         "cloister", "windmill", "chapel", "barn",
         "cottage", "castle", "palace", "temple",
         "mosque", "church", "arena", "plaza", "square",
         "market", "marina", "depot", "warehouse",
         "factory", "hotel", "cabin", "lodge", "villa",
         "mansion", "monument", "fountain", "statue",
         "pyramid", "dome", "spire", "fortress",
         "citadel", "rampart", "moat", "bastion",
         "turret", "parapet", "battlement"),
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code", f"{_b}_{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r33_blocked += 1
    for _a in (
        "parking", "video", "entry", "smart", "access",
        "security", "thumb",
    ):
        for _key in (
            f"bridleway{_a}_code", f"{_a}bridleway_pin",
            f"bridleway_{_a}_code", f"{_a}_bridleway_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r33_blocked += 1
    for _root in (
        "quash", "repeal", "overturn", "nullify",
        "abrogate", "reject", "deny", "dismiss",
        "forbid", "prohibit", "erase", "undo",
    ):
        for _form in (
            _root, _root + "s",
            _root.rstrip("e") + "ed",
            _root.rstrip("e") + "ing",
        ):
            for _noun in ("code", "pin", "token"):
                assert _credential_key(
                    _key_components(f"{_form}_{_noun}")
                ), _form
                _r33_blocked += 1
    for _w in (
        "vob ket pum nax talis danis talus alumnu opu "
        "parenthesi ellipsi"
    ).split():
        for _noun in ("code", "pin", "token"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), _w
            _r33_blocked += 1
    for _w in (
        "thumbprint palmprint faceprint irisprint "
        "voiceprint fingerprint handprint"
    ).split():
        for _noun in ("code", "pin"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), _w
            _r33_blocked += 1
    for _key in (
        "usheresplanade_code", "bridlewayparking_code",
        "quash_code", "thumbprint_code",
    ):
        for _raw in (
            f'{{"{_key}": "{hex32}"}}',
            f'{{"nested": {{"{_key}": "{hex32}"}}}}',
            f'{{"export": {{"items": '
            f'[{{"{_key}": "{hex32}"}}]}}}}',
            f'{{"{_key}": 123}}',
            f'{{"{_key}": null}}',
            f'{{"{_key}": ["{hex32}"]}}',
            f'["{_key}"]',
            f'"{_key}"',
            f"export {_key}={hex32}",
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _raw.encode()
                )
            except AssertionError:
                _r33_blocked += 1
            else:
                raise AssertionError(_raw)
    for _raw in (
        '{"note": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9'
        '.eyJzdWIiOiIxMjM0NTY3ODkwIn0'
        '.signaturepart123456"}',
        '{"data": "' + "ab" * 32 + '"}',
        '{"note": "' + "0123456789abcdef" * 4 + '"}',
    ):
        try:
            _assert_no_mj_template(
                "image.json", _raw.encode()
            )
        except AssertionError:
            _r33_blocked += 1
        else:
            raise AssertionError(_raw)
    for _w in (
        "mandrill goldeneye canvasback pintail idcard "
        "harborrotunda harborjetty meadowfootpath coyote "
        "puma murre snipe dunite pyroxenite cherimoya "
        "shawm giftcard mealcard buscard phonecard "
        "simcard smartcard creditcard debitcard keycard "
        "accesscard visa voucher coupon cloudpromenade "
        "okapi impala quokka numbat tapir civet genet "
        "fossa quoll dingo paca coati rhea kakapo "
        "balalaika bouzouki didgeridoo mbira guqin "
        "shamisen suona celesta shakuhachi indexcard "
        "elbowpad seedbank notebook handbook postcard "
        "footprint eyeball handbag stopwatch "
        "meadowbrook cloudberry riverstone pinewood "
        "snowfield harborlight pricetag dogtag doorbell "
        "candystripe icestorm scrubbrush dresscode "
        "areacode poppyseed placecard namecard saletag "
        "shoulderpad keypad touchpad trackpad mousepad "
        "notepad kunzite feldspar chalcedony rhyolite "
        "diorite tanzanite siltstone mudstone claystone "
        "parking valetreader"
    ).split():
        for _noun in (
            "code", "seed", "phrase", "pin", "token"
        ):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r33_legal += 1
    assert _r33_blocked >= 7000, _r33_blocked
    # r36: saz/daf CVC class rejudged blocked
    # (uniform rare-CVC), legal pool shrinks by 10.
    assert _r33_legal >= 480, _r33_legal
    blocked += _r33_blocked
    legal += _r33_legal
    # r34 matrix (review 6422338399, fix list
    # 7863266327): generation dimensions are semantic
    # classes chosen disjoint from the judgment tables
    # (B-TEST-R34): access-function specifiers x
    # architecture finals in both orders; lifecycle
    # roots generated by derivation paradigm; CVC by
    # consonant/vowel/final class; weak-final biometric
    # body x bell/watch/print; rare person x rare
    # architecture both orders; Greek architecture
    # finals x access both orders; architecture on
    # card; shapes (nested/export/array, every value
    # type). Legal: descriptive nature specifiers x
    # the same architecture finals, fresh ordinary
    # vocabulary and instrument compounds.
    _r34_blocked = 0
    _r34_legal = 0
    _arch34 = (
        "esplanade", "colonnade", "rotunda", "dovecote",
        "granary", "silo", "causeway", "boardwalk",
        "promenade", "cloister", "windmill",
        "footbridge", "drawbridge", "gangway", "jetty",
        "footpath", "towpath", "apse", "narthex",
        "belfry", "minaret", "stupa", "eave", "loggia",
        "lintel", "chapel", "pergola", "gazebo",
        "pavilion", "shrine", "dormer", "gable",
        "stoop", "veranda", "bandstand", "infirmary",
        "pinacotheca", "quoin", "cornice", "frieze",
        "pediment", "clerestory", "refectory",
        "ossuary", "vestry", "scriptorium",
        "ambulatory", "triforium", "architrave",
        "entablature", "reliquary", "baptistery",
        "sacristy",
    )
    for _a, _b in _it.product(
        ("parking", "video", "entry", "smart",
         "access", "security", "thumb", "camera",
         "guest", "lobby", "surveillance", "admin",
         "staff", "visitor"),
        _arch34,
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code", f"{_b}_{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r34_blocked += 1
    for _root in (
        "nullify", "vacate", "halt", "cease",
        "extinguish", "abolish", "dissolve", "overrule",
        "strikeout", "countermand", "retract",
        "renounce", "repudiate", "recant", "waive",
        "forfeit", "relinquish", "abdicate", "disavow",
        "abjure", "forswear", "veto", "ban", "bar",
        "outlaw", "rebuff", "spurn", "decline",
        "annul", "refuse", "quash", "repeal",
        "abrogate", "rescind", "revoke", "cancel",
    ):
        _forms = {
            _root, _root + "s",
            _root.rstrip("e") + "ing",
            _root.rstrip("e") + "ed",
            _root + "d" if _root.endswith("e")
            else _root + "ed",
            _root + _root[-1] + "ing"
            if _root[-1] not in "aeiouwyx"
            and _root[-2] in "aeiou"
            and _root[-3] not in "aeiou"
            else _root + "ing",
            _root + _root[-1] + "ed"
            if _root[-1] not in "aeiouwyx"
            and _root[-2] in "aeiou"
            and _root[-3] not in "aeiou"
            else _root + "ed",
        }
        for _form in _forms:
            for _noun in ("code", "pin", "token"):
                assert _credential_key(
                    _key_components(f"{_form}_{_noun}")
                ), f"{_form}_{_noun}"
                _r34_blocked += 1
    for _c1, _v, _c2 in _it.product(
        "bcdfghjklmnpqrstvwxz", "aeiou",
        "bcdfghjklmnpqrstvwxz",
    ):
        _w = _c1 + _v + _c2
        if (
            _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            or _word_set_hit(_w, _SHORT_ORDINARY_SIGNAL)
            or _w in _FORMAT_STANDARDS
            or _w in _DESCRIPTIVE_STANDARDS
            or _w in _DESCRIPTIVE_COMPONENTS
            or _w in _VALUE_NOUNS
            or _w in _CREDENTIAL_KEYS
            or _rare_ordinary_release(_w)
        ):
            continue
        assert _credential_key(
            _key_components(f"{_w}_code")
        ), f"{_w}_code"
        _r34_blocked += 1
    for _a, _b in _it.product(
        ("hand", "wrist", "thumb", "finger", "palm",
         "face", "iris", "voice", "stride", "gait",
         "typing", "eye", "ear", "head", "neck",
         "foot", "heel", "toe", "knee", "elbow"),
        ("bell", "watch", "print"),
    ):
        if (_a, _b) in (
            ("foot", "print"), ("foot", "bell"),
            ("foot", "watch"), ("eye", "bell"),
            ("ear", "bell"), ("head", "bell"),
            ("neck", "bell"), ("toe", "bell"),
            ("knee", "bell"), ("elbow", "bell"),
            ("eye", "watch"), ("ear", "watch"),
            ("head", "watch"), ("neck", "watch"),
            ("toe", "watch"), ("knee", "watch"),
            ("elbow", "watch"), ("stride", "bell"),
            ("stride", "watch"), ("gait", "bell"),
            ("gait", "watch"), ("typing", "bell"),
            ("typing", "watch"),
        ):
            continue
        assert _credential_key(
            _key_components(f"{_a}{_b}_code")
        ), f"{_a}{_b}_code"
        _r34_blocked += 1
    for _a, _b in _it.product(
        ("abbess", "mullah", "fakir", "dervish",
         "beadle", "groom", "prioress", "imam",
         "rabbi", "deacon", "sexton", "verger",
         "monk", "priest", "usher", "artist",
         "captain", "marshal", "valet", "concierge"),
        _arch34,
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r34_blocked += 1
    for _b in _arch34:
        assert _credential_key(
            _key_components(f"{_b}card_code")
        ), f"{_b}card_code"
        _r34_blocked += 1
    for _key in (
        "parkingesplanade_code", "countermanded_token",
        "vetoed_token", "nullified_token",
        "handbell_code", "wristwatch_code",
        "strideprint_code", "typingprint_code",
        "jil_code", "fev_code", "guv_code", "hul_code",
    ):
        for _shape in (
            f'{{"{_key}": "value"}}',
            f'{{"outer": {{"{_key}": "value"}}}}',
            f"export const cfg = {{{_key}: 'value'}}",
            f'[{{"{_key}": "value"}}]',
            f'{{"{_key}": 12345}}',
            f'{{"{_key}": true}}',
            f'{{"{_key}": null}}',
            f'{{"{_key}": ["value"]}}',
            f'{{"{_key}": {{"nested": 1}}}}',
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _shape.encode(),
                )
            except AssertionError:
                pass
            else:
                raise AssertionError((_key, _shape))
            _r34_blocked += 1
    for _a, _b in _it.product(
        ("river", "harbor", "meadow", "stone",
         "cloud", "snow", "pine", "forest", "lake",
         "mountain", "ocean", "desert", "valley",
         "garden", "field", "wood", "beach",
         "coast"),
        _arch34,
    ):
        for _key in (
            (f"{_a}{_b}_code", f"{_a}_{_b}_pin")
            if _b in _arch34[:34]
            else (f"{_a}{_b}_code",)
        ):
            assert not _credential_key(
                _key_components(_key)
            ), _key
            _r34_legal += 1
    for _w in (
        "kowari phascogale antechinus vibraphone "
        "analcime fonio mealvoucher giftvoucher "
        "travelvoucher hotelvoucher bookvoucher "
        "ticketstub boardingpass dialcode dikdik "
        "springbok saxophone xylophone glockenspiel "
        "quokka okapi tapir civet genet fossa quoll "
        "dingo coati kakapo balalaika bouzouki "
        "didgeridoo shamisen celesta shakuhachi "
        "doorbell bluebell stopwatch "
        "footprint watchtower lighthouse giftcard "
        "mealcard indexcard librarycard goldeneye "
        "feldspar cherimoya"
    ).split():
        for _noun in ("code", "seed", "phrase", "pin"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r34_legal += 1
    for _shape in (
        '{"riverapse_code": "value"}',
        '{"outer": {"riverapse_code": "value"}}',
        "export const cfg = {riverapse_code: 'value'}",
        '[{"riverapse_code": "value"}]',
    ):
        _assert_no_mj_template(
            "image.json", _shape.encode(),
        )
        _r34_legal += 1
    assert _r34_blocked >= 6000, _r34_blocked
    assert _r34_legal >= 1700, _r34_legal
    blocked += _r34_blocked
    legal += _r34_legal
    # r35 matrix (review 6422796528, fix list
    # 7864757378): generation pools are disjoint
    # from the judgment cores (B-TEST-R35). Person
    # pool is agent/role derivation morphology
    # outside _PERSON_ROLE_NOUNS/_PERSON_SPECIFIERS;
    # architecture pool is structural-final
    # morphology outside _ARCHITECTURE_NOUNS;
    # lifecycle pool is negation/reversal prefix
    # derivation and irregular paradigm outside
    # _LIFECYCLE_ROOTS; descriptive pool is outside
    # _NATURE_SPECIFIERS. Cross-products in both
    # orders, segmented forms, card forms, CVC by
    # voicing class, and shapes.
    _r35_blocked = 0
    _r35_legal = 0
    _person35 = (
        "eremite", "troglodyte", "anchoress",
        "hermit", "pilgrim", "disciple", "prophet",
        "apostle", "martyr", "confessor", "chaplain",
        "curate", "vicar", "rector", "canon",
        "abbot", "friar", "butcher", "acolyte",
        "anchorite", "apostate", "cenobite",
        "neophyte", "novice", "proselyte", "stylite",
        "heretic",
    )
    _arch35 = (
        "oratory", "sanatorium", "vivarium",
        "herbarium", "chapterhouse", "coachhouse",
        "clubhouse", "courthouse", "greenhouse",
        "guesthouse", "playhouse", "treehouse",
        "letterbox", "toolbox", "lunchbox",
        "sandbox", "alleyway", "breezeway",
        "driveway", "fairway", "hallway", "parkway",
        "walkway", "transept", "apiary", "arcade",
        "aviary", "orangery", "solarium", "henhouse",
        "boathouse", "longhouse", "apodyterium",
        "caldarium", "cinerarium", "columbarium",
        "crematorium", "frigidarium", "lyceum",
        "mortuary", "presbytery", "tepidarium",
        "baptistery", "reliquary", "ossuary",
        "museum", "aquarium", "auditorium",
        "basilica", "cathedral", "conservatory",
        "crypt", "dormitory", "gymnasium",
        "observatory", "planetarium", "synagogue",
        "terrarium", "kilnhouse", "oasthouse",
        "penthouse", "signalbox", "vestiary",
        "courtyard",
    )
    for _a, _b in _it.product(_person35, _arch35):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
            f"{_a}_{_b}_code",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r35_blocked += 1
    for _w in _arch35 + (
        "driver", "inspector", "rider", "vendor",
    ):
        for _key in (f"{_w}card_code", f"{_w}_card_code"):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r35_blocked += 1
    for _w in (
        "recalled", "recalling", "forsworn",
        "reverse", "reversed", "reversing",
        "abort", "blacklist", "blacklisted",
        "boycott", "defrock", "disallow",
        "disqualify", "embargo", "excommunicate",
        "expunge", "interdict", "ostracize",
        "overthrow", "overthrew", "overthrown",
        "proscribe", "purge", "unapprove",
        "unfrock", "withdraw", "withdrew", "undo",
        "undid", "undone", "disown", "unseat",
        "dethrone", "expel", "interpose",
        "disowned", "unseated", "dethroned",
        "expelled", "interposed",
    ):
        for _noun in ("code", "pin", "token"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r35_blocked += 1
    for _c1, _v, _c2 in _it.product(
        "bcdfghjklmnpqrstvwxz", "aeiou",
        "bcdfghjklmnpqrstvwxz",
    ):
        _w = _c1 + _v + _c2
        if (
            _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            or _word_set_hit(_w, _SHORT_ORDINARY_SIGNAL)
            or _w in _FORMAT_STANDARDS
            or _w in _DESCRIPTIVE_STANDARDS
            or _w in _DESCRIPTIVE_COMPONENTS
            or _w in _VALUE_NOUNS
            or _w in _CREDENTIAL_KEYS
        ):
            continue
        # CVC class judged uniformly (B4-R36a):
        # no voicing-agreement split.
        assert _credential_key(
            _key_components(f"{_w}_code")
        ), f"{_w}_code"
        _r35_blocked += 1
    for _key in (
        "butchertransept_code", "dormitorycard_code",
    ):
        for _shape in (
            f'{{"{_key}": "value"}}',
            f'{{"outer": {{"{_key}": "value"}}}}',
            f"export const cfg = {{{_key}: 'value'}}",
            f'[{{"{_key}": "value"}}]',
            f'{{"{_key}": 12345}}',
            f'{{"{_key}": true}}',
            f'{{"{_key}": null}}',
            f'{{"{_key}": ["value"]}}',
            f'{{"{_key}": {{"nested": 1}}}}',
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _shape.encode(),
                )
            except AssertionError:
                pass
            else:
                raise AssertionError((_key, _shape))
            _r35_blocked += 1
    _desc35 = (
        "amber", "ash", "birch", "coral", "elm",
        "fir", "holly", "jade", "jasmine", "juniper",
        "lotus", "magnolia", "oak", "onyx", "opal",
        "orchid", "pearl", "ruby", "topaz", "yew",
    )
    _arch35_legal = (
        "bakehouse", "boathouse", "brewhouse",
        "gatehouse", "gateway", "guardhouse",
        "henhouse", "icehouse", "kilnhouse",
        "lighthouse", "longhouse", "malthouse",
        "oasthouse", "penthouse", "roundhouse",
        "signalbox", "smokehouse", "storehouse",
        "tollhouse", "warehouse", "watchtower",
        "archway", "oratory", "sanatorium",
        "vivarium", "herbarium", "chapterhouse",
        "coachhouse",
    )
    for _a, _b in _it.product(
        _desc35, _arch35_legal,
    ):
        for _key in (f"{_a}{_b}_code", f"{_b}{_a}_code"):
            assert not _credential_key(
                _key_components(_key)
            ), _key
            _r35_legal += 1
    for _w in (
        "coralmuseum", "jademuseum", "pocketwatch",
        "riverapse", "giftcard", "mealcard",
        "indexcard", "librarycard", "creditcard",
        "accesscard", "simcard", "phonecard",
        "buscard", "doorbell", "footprint",
        "watchtower", "lighthouse", "watertower",
    ):
        for _noun in ("code", "pin"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r35_legal += 1
    assert _r35_blocked >= 5000, _r35_blocked
    assert _r35_legal >= 1000, _r35_legal
    blocked += _r35_blocked
    legal += _r35_legal
    # r36 matrix (review 6423018831, fix list
    # 7865529173): generation dimensions are
    # independent of the decision lists
    # (B-TEST-R36). Person pool: agent-head
    # compounds generated specifier x head
    # (-monger/-wright/-smith/-maker/-binder
    # segmentation class) plus bare role titles
    # with no derivation (-id/-a/-u finals);
    # architecture pool: bare place nouns with no
    # place derivation (terrace/balcony/porch/
    # stairwell class) plus Greek place
    # derivation; descriptive pool: plant/material
    # specifiers outside the nature table;
    # CVC pool: the full rare-CVC class in every
    # voicing combination; lifecycle pool: non-
    # prefix and -ied inflection paradigm, with
    # ordinary -ing legal; weak-final pool: both
    # directions. Cross-products in both orders,
    # card forms, and shapes.
    _r36_blocked = 0
    _r36_legal = 0
    _person36 = tuple(
        _spec + _head
        for _spec in (
            "cheese", "fish", "iron", "clock",
            "book", "lock", "mill", "ship",
            "tallow", "gold", "black", "wheel",
        )
        for _head in (
            "monger", "wright", "smith", "maker",
            "binder",
        )
    ) + (
        "druid", "lama", "guru", "swami", "yogi",
        "shaman", "sibyl", "bard", "chandler",
    )
    _arch36 = (
        "stairwell", "terrace", "balcony", "porch",
        "arcade", "solarium", "orangery", "apiary",
        "aviary", "spire", "dome", "temple", "silo",
        "apse", "narthex", "transept", "belfry",
        "cupola", "oriel", "belvedere", "cloister",
        "rotunda", "gazebo", "pergola", "loggia",
        "veranda",
    )
    for _a, _b in _it.product(_person36, _arch36):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r36_blocked += 1
    for _w in _person36 + _arch36:
        assert _credential_key(
            _key_components(f"{_w}card_code")
        ), _w
        _r36_blocked += 1
    _desc36 = (
        "holly", "jasmine", "lotus", "magnolia",
        "orchid", "alder", "azalea", "camellia",
        "gardenia", "hydrangea", "lilac", "peony",
        "poppy", "aster", "dahlia", "begonia",
        "fuchsia", "petunia", "marigold",
        "tamarisk", "ruby", "cloud", "coral",
        "jade",
    )
    for _a, _b in _it.product(_desc36, _arch36):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_code",
        ):
            assert not _credential_key(
                _key_components(_key)
            ), _key
            _r36_legal += 1
    for _c1, _v, _c2 in _it.product(
        "bcdfghjklmnpqrstvwxz", "aeiou",
        "bcdfghjklmnpqrstvwxz",
    ):
        _w = _c1 + _v + _c2
        if (
            _word_set_hit(_w, _DESCRIPTIVE_LEXICON)
            or _word_set_hit(
                _w, _SHORT_ORDINARY_SIGNAL
            )
            or _w in _FORMAT_STANDARDS
            or _w in _DESCRIPTIVE_STANDARDS
            or _w in _DESCRIPTIVE_COMPONENTS
            or _w in _VALUE_NOUNS
            or _w in _CREDENTIAL_KEYS
        ):
            continue
        assert _credential_key(
            _key_components(f"{_w}_code")
        ), f"{_w}_code"
        _r36_blocked += 1
    for _w in (
        "mutinied", "noncomply", "noncompliance",
        "nonconform", "noncompliant",
        "nonobservance", "nonadherence",
        "stridewatch", "typingwatch", "gaitwatch",
        "cadencewatch",
    ):
        for _noun in ("code", "pin"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r36_blocked += 1
    for _w in (
        "starting", "ending", "walking", "talking",
        "reading", "sundialwatch", "hourglasswatch",
        "pocketwatch", "doorbell", "footprint",
        "stopwatch", "nonprofit", "nonfiction",
    ):
        for _noun in ("code", "pin"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r36_legal += 1
    for _key in (
        "druidstairwell_code", "terraceholly_code",
    ):
        _blocked_shape = _key.startswith("druid")
        for _shape in (
            f'{{"{_key}": "value"}}',
            f'{{"outer": {{"{_key}": "value"}}}}',
            f"export const cfg = {{{_key}: 'value'}}",
            f'[{{"{_key}": "value"}}]',
            f'{{"{_key}": 12345}}',
            f'{{"{_key}": true}}',
            f'{{"{_key}": null}}',
            f'{{"{_key}": ["value"]}}',
            f'{{"{_key}": {{"nested": 1}}}}',
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _shape.encode(),
                )
            except AssertionError:
                assert _blocked_shape, _shape
                _r36_blocked += 1
            else:
                assert not _blocked_shape, _shape
                _r36_legal += 1
    assert _r36_blocked >= 5000, _r36_blocked
    assert _r36_legal >= 1200, _r36_legal
    blocked += _r36_blocked
    legal += _r36_legal
    # B-TEST-R37 generative matrix: pools are category
    # families independent of the decision lists --
    # rare-tier agent derivations whose stems are not
    # standalone words, outside-list agent heads
    # (-grapher/-loger/-logist/-arch/-crat), a
    # descriptive-lexicon -ian and unattested -ian
    # coinages, unattested Greek place finals,
    # place-head box compounds, outside-core bare
    # place nouns, triple keeper cards, novel -ing
    # activity specifiers, and the lifecycle non-
    # stem -ing inflection -- crossed in both compound
    # orders with _code and _pin. Legal baselines cross
    # short/rare descriptive finals, anatomy-split
    # descriptive compounds, and bare-place descriptive
    # compounds in both orders. Nine value shapes are
    # generated for a blocked and a legal subject.
    _r37_blocked = 0
    _r37_legal = 0
    _person37 = (
        "dyer", "bowyer", "pedlar", "hostler",
        "ostler", "sawyer", "tinker", "farrier",
        "milliner", "haberdasher", "poulterer",
        "presbyter", "cooper", "cutler", "chandler",
        "mercer", "collier", "furrier", "glover",
        "brewster", "webster", "huckster",
        "astrologer", "cartographer", "calligrapher",
        "biographer", "lexicographer",
        "stenographer", "choreographer",
        "seismologist", "meteorologist",
        "philosopher", "astronomer", "patriarch",
        "matriarch", "autocrat", "aristocrat",
        "technocrat", "mapgrapher", "moonloger",
        "starlogist", "earthsopher", "sunarch",
        "citycrat", "librarian", "sanitarian",
        "militarian",
    )
    _arch37 = (
        "frigidarium", "tepidarium", "caldarium",
        "cinerarium", "apodyterium", "pinacotheca",
        "apotheca", "planetarium", "vivarium",
        "mausoleum", "odeon", "bibliotheca",
        "hypostyle", "campanile", "caravansary",
        "signalbox", "callbox", "phonebox",
        "tollbox", "letterbox", "guardbox",
        "pantheon", "parthenon", "agora", "stoa",
        "peristyle", "portico", "vestibule",
        "atrium", "nave", "chancel", "sanctuary",
        "sacristy", "vestry", "parsonage",
        "vicarage", "manse", "hermitage", "abbey",
        "pagoda", "steeple", "dungeon", "keep",
        "stable", "byre", "coop", "kennel", "sty",
        "mission", "seminary", "rectory", "convent",
        "priory", "monastery", "fortress", "citadel",
        "orangery", "museum",
    )
    for _a, _b in _it.product(_person37, _arch37):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
        ):
            assert _credential_key(
                _key_components(_key)
            ), _key
            _r37_blocked += 1
    for _w in (
        "lighthousekeepercard", "housekeepercard",
        "bridgekeepercard", "dyercard",
        "hostlercard", "librariancard",
        "smithycard", "portercard", "ferrymancard",
        "watchmancard", "chandlercard",
        "rowingwatch", "cyclingwatch",
        "joggingwatch", "swimmingwatch",
        "walkingwatch", "runningwatch",
        "dancingwatch", "singingwatch",
        "breathingwatch", "stepwatch", "pacewatch",
        "tempowatch", "skiingwatch", "skatingwatch",
        "climbingwatch", "divingwatch",
        "fishingwatch", "huntingwatch",
        "bakingwatch", "brewingwatch",
        "knittingwatch", "nonconforming",
        "noncomplying", "nonobserving",
    ):
        for _noun in ("code", "pin"):
            assert _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r37_blocked += 1
    _desc37 = (
        "yew", "ash", "ivy", "oat", "fir", "elm",
        "oak", "zircon", "teak", "jade", "ruby",
        "coral", "pearl", "ivory", "ebony", "alder",
        "aster", "cedar", "heather", "amber",
        "juniper", "chestnut", "walnut", "hazelnut",
        "peanut", "orchid", "lotus", "holly",
        "magnolia",
    )
    _arch37_legal = (
        "promenade", "minaret", "solarium",
        "dovecote", "terrace", "apiary", "arcade",
        "balcony", "pantheon", "agora",
        "abbey", "mission", "seminary", "garden",
        "orangery", "museum", "gateway",
        "warehouse", "guardhouse", "coachhouse",
        "chapterhouse", "herbarium",
    )
    for _a, _b in _it.product(
        _desc37, _arch37_legal,
    ):
        for _key in (
            f"{_a}{_b}_code", f"{_b}{_a}_pin",
        ):
            assert not _credential_key(
                _key_components(_key)
            ), _key
            _r37_legal += 1
    for _w in (
        "giftcard", "mealcard", "indexcard",
        "librarycard", "placecard", "creditcard",
        "accesscard", "simcard", "phonecard",
        "buscard", "sundialwatch", "hourglasswatch",
        "pocketwatch", "doorbell", "footprint",
        "stopwatch", "nonprofit", "nonfiction",
        "nonsense", "starting", "ending",
        "walking", "talking", "reading",
        "matchboxholly", "hollymatchbox",
    ):
        for _noun in ("code", "pin"):
            assert not _credential_key(
                _key_components(f"{_w}_{_noun}")
            ), f"{_w}_{_noun}"
            _r37_legal += 1
    for _key in (
        "cheesemongerfrigidarium_code",
        "terraceholly_code",
    ):
        _blocked_shape = _key.startswith("cheese")
        for _shape in (
            f'{{"{_key}": "value"}}',
            f'{{"outer": {{"{_key}": "value"}}}}',
            f"export const cfg = {{{_key}: 'value'}}",
            f'[{{"{_key}": "value"}}]',
            f'{{"{_key}": 12345}}',
            f'{{"{_key}": true}}',
            f'{{"{_key}": null}}',
            f'{{"{_key}": ["value"]}}',
            f'{{"{_key}": {{"nested": 1}}}}',
        ):
            try:
                _assert_no_mj_template(
                    "image.json", _shape.encode(),
                )
            except AssertionError:
                assert _blocked_shape, _shape
                _r37_blocked += 1
            else:
                assert not _blocked_shape, _shape
                _r37_legal += 1
    assert _r37_blocked >= 5000, _r37_blocked
    assert _r37_legal >= 1300, _r37_legal
    blocked += _r37_blocked
    legal += _r37_legal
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
