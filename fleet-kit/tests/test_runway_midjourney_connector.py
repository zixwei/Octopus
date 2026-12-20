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

Guard authority (split head, attempt54 stop-loss): this scan
guard is a defence-in-depth hint layer, not an authoritative
judgement. Residual families are recorded as strict-xfail
limitation pins at the end of this file; real credential
protection rests on the format-whitelist trunk (the templates
themselves carry no key), not on this guard catching every
spelling.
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

import pytest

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
    '守卫定位: 本文件与模板的扫描守卫是纵深提示层, 非权威判定;',
    '残余族以测试文件末尾的限制钉清单 (strict xfail) 为准;',
    '真凭据防护以格式白名单主干为准 (模板本体无 key).',
)


# Unicode confusables skeleton (B-ESC-R53): the closed
# TR39-derived fold map already shipped in the repo
# (app.unicode_fold, generated, consistency-pinned)
# replaces the hand table. ASCII entries are excluded
# (a separator must never fold into a letter); dot
# equivalents stay as separator-class folds for host
# scanning. Residual non-ASCII letters the skeleton
# does not fold (Armenian/Greek visual homoglyphs)
# become a single-char wildcard in label matching
# (_components), so no script is enumerated.
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.unicode_fold import UNICODE_FOLD_MAP as _FOLD_MAP
_CONFUSABLES = {
    cp: folded for cp, folded in _FOLD_MAP.items()
    if cp > 127 and folded.isalnum()}
_CONFUSABLES.update({
    0x3002: ".", 0xFF0E: ".", 0x2024: ".", 0xFF61: "."})
# mu/micro dual reading: skeleton folds to u, the
# visual reading is m (masterkey). _views adds the
# m-reading as an extra union view when present.
_MU_CHARS = "\u03bc\u00b5"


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
    r"\\\\|\\u\{(?P<ub>[0-9a-fA-F]+)\}"
    r"|\\u(?P<u>[0-9a-fA-F]{4})"
    r"|\\x\{(?P<xb>[0-9a-fA-F]+)\}"
    r"|\\x(?P<x>[0-9a-fA-F]{2})"
    r"|\\U(?P<big>[0-9a-fA-F]{8})"
    r"|\\(?P<oct>[0-7]{3})"
    r'|\\(?P<one>["\\/bfnrtv])'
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
    r"|x\{([0-9a-fA-F]+)\}|x([0-9a-fA-F]{2})"
    r"|U([0-9a-fA-F]{8})|([0-7]{3})"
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


def _escape_value(match):
    """Codepoint of one escape match, every spelling
    family (B-ESC-R52): hex brace/plain and 3-digit
    octal fold through the same value bound. The
    spelling regex's octal alternative is group 6."""
    groups = match.groupdict()
    if groups.get("oct"):
        return int(groups["oct"], 8)
    digits = next(
        (groups.get(k) for k in ("ub", "u", "xb", "x", "big")
         if groups.get(k)), None)
    if digits is not None:
        return _escape_codepoint(digits)
    if match.lastindex == 6:
        return int(match.group(6), 8)
    return _escape_codepoint(match.group(match.lastindex))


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
                code = _escape_value(spelling)
                if code <= 0x10FFFF and _is_separator_char(
                    chr(code)
                ):
                    # Separator escape in any spelling (brace,
                    # x, U, space codepoint, Unicode space):
                    # same fixpoint treatment as \\n above.
                    return "\\"
            return _ESCAPED_BACKSLASH
        if match.group("one"):
            return _JSON_ESCAPES[match.group("one")]
        code = _escape_value(match)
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
    # Skeleton fold both sides of NFKC (B-ESC-R53):
    # enclosed/parenthesised letters expand under NFKC
    # into bracketed forms only the pre-fold catches,
    # and NFKC output may itself be foldable.
    folded = folded.translate(_CONFUSABLES)
    folded = unicodedata.normalize("NFKC", folded)
    folded = unicodedata.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
    )
    folded = unicodedata.normalize("NFC", folded)
    folded = folded.translate(_CONFUSABLES)
    # Residual non-ASCII letters: wildcard marker for
    # label matching (single char, see _components).
    return "".join(
        "\u0001" if ord(ch) > 127 and ch.isalpha() and not (0x2E80 <= ord(ch) <= 0x9FFF or 0xF900 <= ord(ch) <= 0xFAFF) else ch
        for ch in folded)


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


# --- Format-whitelist guard (attempt46, design v2+v3+v4) -----
# Semantic subject judgment and lexicon tables are retired:
# admission is registry + exact schema/grammar + strong-form
# (STR) + exact-label binding (LBL) + link checks (LNK).
# Every rejection cites a rule ID from the closed set below
# and never echoes the offending value. Known limitations
# (criterion A): exact-length STR-01 substring semantics,
# 3+ layer escapes, pure-lowercase 8-11 bound values,
# <4-char short tokens, descriptive prose ambiguity.
import hashlib as _hashlib
import random as _random
import stat as _stat
import time as _time
try:
    import tomllib as _tomllib
except ModuleNotFoundError:  # pragma: no cover
    _tomllib = None

_RULE_IDS = frozenset(
    [f"REG-0{i}" for i in (1, 2, 3)]
    + [f"FMT-JSON-0{i}" for i in (1, 2, 3, 4)]
    + [f"FMT-ID-0{i}" for i in range(1, 7)]
    + [f"FMT-CMD-0{i}" for i in (1,)]
    + [f"FMT-ARG-0{i}" for i in (1, 2, 3, 4)]
    + ["FMT-ENV-01"]
    + [f"FMT-URL-0{i}" for i in range(1, 8)]
    + [f"FMT-TOML-0{i}" for i in (1, 2, 3, 4)]
    + ["FMT-SIZE-01", "FMT-DOC-01"]
    + [f"LBL-0{i}" for i in range(1, 6)]
    + [f"STR-0{i}" for i in range(1, 10)]
    + [f"LNK-0{i}" for i in (1, 2, 3, 4)]
)
_LABELS = frozenset(
    "apikey secretkey accesstoken authtoken bearertoken "
    "refreshtoken idtoken sessiontoken password passwd pwd pw "
    "pass passcode pswd cred creds "
    "passphrase secret token credential credentials "
    "authorization cookie setcookie privatekey clientsecret "
    "apisecret sharedsecret signingkey encryptionkey accesskey "
    "secretaccesskey sessionkey masterkey otp totp".split()
)
_QUERY_LABELS = frozenset("sig signature code sid jwt pass key".split())
_CN_LABELS = ("密钥", "令牌", "口令", "密码", "凭据")
# Vendor prefix closed set (old _VENDOR_KEY_RE table,同源钉死;
#增删须改设计). Longest-first consumption, no backtracking.
_PREFIXES = (
    "github_pat_", "sk-ant-", "xoxb-", "xoxa-",
    "xoxp-", "xoxr-", "xoxs-", "ghp_", "gho_", "ghu_",
    "ghs_", "ghr_", "sk-",
)
_REGISTRY = frozenset({
    "runway-mcp.json", "runway-dev-api.env.example",
    "antigravity-mcp_config.json", "cursor-mcp-local.json",
    "gemini-settings.json", "cursor-mcp-remote.json",
    "grok-bot-connector.json", "grok-connector.json",
    "codex-config.toml",
})
_LOCAL_ID = {
    "antigravity-mcp_config.json": "antigravity",
    "cursor-mcp-local.json": "cursor",
    "gemini-settings.json": "gemini",
}
_REMOTE_URL = "https://octopus.example.com/mcp"
_GROK_AUTH = (
    "OAuth 2.1 (Hub discovery + DCR + PKCE; bind one Active "
    "Grok agent on the Hub authorization page)"
)
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_HEX32_RE = re.compile(r"[0-9A-Fa-f]{32,}")
_TOKEN_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789_-"
)


def _is_placeholder(value):
    if not isinstance(value, str):
        return False
    if value in ("", "redacted", "placeholder", "<redacted>"):
        return True
    if re.fullmatch(r"\$[A-Z_][A-Z0-9_]{0,63}", value):
        return True
    if re.fullmatch(r"\$\{[A-Z_][A-Z0-9_]{0,63}\}", value):
        return True
    if re.fullmatch(r"\{\{[A-Z_][A-Z0-9_]{0,63}\}\}", value):
        return True
    if (1 < len(value) <= 120 and value.startswith("<")
            and value.endswith(">") and "<" not in value[1:-1]
            and ">" not in value[1:-1]
            and value[1:-1].strip()
            and (value[1].isalnum() or value[1] in "_.")
            and any(c.isalnum() for c in value[1:-1])
            and not any(ord(c) < 0x20 or ord(c) == 0x7f
                        for c in value)):
        return True
    return False


def _placeholder_inner_ids(text):
    """Placeholder is not an exemption: inner text passes
    STR + label binding + brand (B-LBL-R46)."""
    ids = set()
    for m in re.finditer(r"<([^<>]{1,120})>", str(text)):
        inner = m.group(1)
        if inner.strip() in ("redacted", "key"):
            continue
        ids |= _strong_ids(inner)
        ids |= _binding_ids(inner)
        if _brand_component(inner):
            ids.add("LBL-05")
    return ids


# --- Single normalisation grammar (B-ROOT-R48) --------------
# One definition, every entry point shares it: binding,
# comment, STR-04, CLI, query and fragment. WRAP layer
# stripping is symmetric for label and value, glue/space/
# separator/slash runs fold, and placeholder judgement is
# a single entry (_clean_value) checked before stripping;
# call sites must not pre-strip.
_WRAP_OPEN = "([{\"'`"
_WRAP_CLOSE = ")]}>\"'`"
_GLUE_RE = re.compile(r"[_\-./ \t]+")
# B-SEP-R52: operator-run grammar, single definition,
# linear scanner (_bound_span). A maximal non-alnum run
# (wrap chars and whitespace may interleave between
# operators) containing a strong char is a separator.
# Strong is one classification (_is_strong_char): ASCII
# operators :=|;~<>&!^*%@#? plus Unicode symbol
# categories Sm/Sc/Sk/So, ARROW-name and COLON-name
# forms -- no codepoint enumeration. Weak-only runs
# (+-/ glue, bare bullet/middot/guillemet) never bind;
# Pd dash runs bind weak (see _bound_span). ^*% are in
# the strong set (comment aligned with code).
# Space tier: only entries whose syntax is space-separated
# (Bearer/Basic, CLI) opt in via _bound_value(allow_space);
# prose space-only separation stays a known limitation.
# Precedence: strong, is, weak dash, space -- maximal
# strong run first, never the space tier.
_PLACEHOLDER_PREFIX_RE = re.compile(
    r"(\$\{[A-Z_][A-Z0-9_]{0,63}\}"
    r"|\{\{[A-Z_][A-Z0-9_]{0,63}\}\}"
    r"|\$[A-Z_][A-Z0-9_]{0,63}"
    r"|<(?=[^<>]*[A-Za-z0-9_])[^\s<>=:;|&!^*%@#?~][^<>]{0,119}>"
    r"|redacted|placeholder)")


def _placeholder_suffix(token, end):
    """Remainder after a placeholder match: glued
    suffix token (smuggled value) or None when only
    further placeholders / wrap / sentence punctuation
    follow (B-BIND-R52, B-FB-R53). Raw remainder is
    consumed left to right; a second placeholder is
    matched before any wrap stripping, so its closing
    brace is never eaten first."""
    rest = token[end:]
    if not rest or rest[0].isspace():
        return None
    s = rest.split()[0]
    while s:
        m = _PLACEHOLDER_PREFIX_RE.match(s)
        if m:
            s = s[m.end():]
            continue
        if not s.strip(_WRAP_CLOSE + ".,;:!?"):
            return None
        if s[0] in _WRAP_CLOSE:
            s = s[1:]
            continue
        return s.rstrip(".,;:!?")
    return None


def _clean_value(raw):
    """Single placeholder-first value entry (B-FB-R48).

    A placeholder form (${NAME}/$NAME/<...>/redacted)
    followed only by wrap/sentence punctuation is the
    placeholder itself, never pre-stripped into a broken
    shape; a glued suffix after the placeholder is the
    judged value (B-BIND-R52); other values shed
    symmetric wrap layers and tail punctuation."""
    token = str(raw).strip()
    for _ in range(4):
        m = _PLACEHOLDER_PREFIX_RE.match(token)
        if m:
            suffix = _placeholder_suffix(token, m.end())
            if suffix is None:
                return m.group(1)
            if suffix != token:
                token = suffix
                continue
        # Balanced outer pair peels one layer only, so
        # [<redacted>${API_KEY}] keeps its inner closing
        # brace (B-FB-R53); unbalanced residue falls to
        # the generic strip and stays judged.
        pairs = {"[": "]", "(": ")", "{": "}",
                 '"': '"', "'": "'", "`": "`"}
        if len(token) >= 2 and token[0] in pairs \
                and token[-1] == pairs[token[0]] \
                and _PLACEHOLDER_PREFIX_RE.match(token[1:]):
            token = token[1:-1]
            continue
        stripped = token.strip(_WRAP_OPEN + _WRAP_CLOSE)
        stripped = stripped.rstrip(".,;:!?")
        stripped = stripped.strip(_WRAP_OPEN + _WRAP_CLOSE)
        if stripped == token:
            break
        token = stripped
    return token.rstrip(".,;:!?")


def _strip_token(token):
    return _clean_value(token)


def _value_shape(token, strict=False):
    """M4/M4' unified value-shape predicate.

    Design order (B-FB-R47): placeholder grammar (N1.4,
    incl. ${NAME}) is checked before any stripping, tail
    sentence punctuation is stripped, and the symbol
    branch counts internal symbols only -- edge symbols
    (required-, -abcdefgh, abcdefghijkl_) are not value
    shape. Long single-case alpha counts only in pure
    form (token == core). strict=True is the weak-
    separator/glued tier: no long-alpha branch."""
    if _is_placeholder(_clean_value(token)):
        return False
    token = _clean_value(token)
    if _is_placeholder(token) or len(token) < 4:
        return False
    core = token.strip("._~+/=-")
    if len(core) < 4:
        return False
    has_digit = any(c.isdigit() for c in core)
    has_symbol = any(c in "._~+/=-" for c in core)
    has_upper = any(c.isupper() for c in core)
    has_lower = any(c.islower() for c in core)
    if has_digit or has_symbol or (has_upper and has_lower):
        return True
    if strict:
        return False
    if token == core and token.isalpha() and len(token) >= 12 \
            and (token.islower() or token.isupper()):
        return True
    return False


def _entropy(text):
    counts = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(text)
    return -sum(
        (c / n) * math.log2(c / n) for c in counts.values()
    )


def _strong_ids(text, depth=0):
    """STR-01..09 over one text view. Returns set of IDs."""
    ids = set()
    if not isinstance(text, str) or not text:
        return ids
    # STR-01 exact-length substring branch.
    if re.search(r"AKIA[0-9A-Z]{16}", text):
        ids.add("STR-01")
    if re.search(r"AIza[0-9A-Za-z_-]{35}", text):
        ids.add("STR-01")
    # STR-01 prefix branch: token start + longest, no fallback.
    for i, ch in enumerate(text):
        if i and text[i - 1] in _TOKEN_CHARS:
            continue
        matched = [p for p in _PREFIXES if text.startswith(p, i)]
        if not matched:
            continue
        prefix = max(matched, key=len)
        j = i + len(prefix)
        start = j
        while j < len(text) and text[j] in _TOKEN_CHARS:
            j += 1
        if j - start >= 8:
            ids.add("STR-01")
            break
    # STR-02 (B-STR02-R48): eyJ-headed dotted base64url
    # with >=2 segments rejects on its own criterion (no
    # seg2/seg3 floor); generic three segments floor at
    # 8/8/8 with ={0,2} padding tolerated in every segment.
    if re.search(
        r"eyJ[A-Za-z0-9_-]*={0,2}"
        r"(?:\.[A-Za-z0-9_-]+={0,2})+", text,
    ) or re.search(
        r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{8,}={0,2}"
        r"(?:\.[A-Za-z0-9_-]{8,}={0,2}){2,}", text,
    ):
        ids.add("STR-02")
    # STR-03 pins the uppercase PEM header; a lowercase
    # header alone is a known limit (design closed set).
    if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text):
        ids.add("STR-03")
    # STR-04 (B-STR04-R48): separator set is the shared
    # grammar (space/colon/equals/pipe); glued tier is
    # case-insensitive, ./_ glue joins, and the value is
    # judged by the strict value shape, never by its
    # first character class. Placeholder first.
    for m in re.finditer(
        r"(?i)(?:(?<=[a-z])|\b)(Bearer|Basic)s?\b", text
    ):
        bound = _bound_value(text[m.end():], allow_space=True)
        if not bound:
            continue
        token = _clean_value(bound[0])
        if _is_placeholder(token):
            continue
        pair = f"{m.group(1)} {token}".lower()
        if pair in ("basic authentication",
                    "basic authorization",
                    "bearer authentication",
                    "bearer authorization"):
            continue
        if _value_shape(token):
            ids.add("STR-04")
    for m in re.finditer(
        r"(?i)(?:[a-z]{0,32}?)(Bearer|Basic)([._\-]?)"
        r"([^\s,;|]+)", text
    ):
        if not m.group(2) and not m.group(3):
            continue
        glued = m.group(3)
        while glued and (_is_strong_char(glued[0])
                         or glued[0] in "+-/"):
            glued = glued[1:]
        token = _clean_value(glued)
        if _is_placeholder(token):
            continue
        if token.lower().startswith(
                ("authentication", "authorization",
                 "ally")):
            continue
        if m.group(2) and not any(
                c.isdigit() for c in token) and re.fullmatch(
                r"[A-Za-z]+(?:[_\-.][A-Za-z]+)+", token):
            continue  # bearer_token_env_var identifier name
        ident = re.match(r"[A-Za-z0-9_.\-]+", token)
        if ident and _components(
                ident.group(0)) and _components(
                ident.group(0))[-1] in _LABEL_SUFFIX_EXEMPT \
                and (m.group(2) or "=" in token):
            continue  # bearer_tokensCount metadata name
        core = token.strip("._~+/=-")
        if (_value_shape(token, strict=True)
                or (core.isalpha() and len(core) >= 12
                    and (core.islower() or core.isupper()))) and (
                any(c.isdigit() for c in core)
                or any(c in "~+/=-" for c in core)
                or len(core) >= 12):
            ids.add("STR-04")
    # STR-05 (B-STR05-R51): single authority grammar.
    # Prefix: scheme: + slash run (special scheme
    # {http,https,ws,wss,ftp} run >=0, non-special >=1)
    # or a mixed slash run >=2. Userinfo: user? then a
    # separator run (colon/backslash/slash) then pass
    # then an optional separator run then @. No
    # separator before @ (//user@host) stays legal;
    # non-special zero-slash stays a known limitation.
    if re.search(
        # Possessive slash/user/pass runs + atomic
        # separator segment (B-PERF-R54): linear on
        # long slash/alpha runs with no length cap,
        # so >16-run userinfo still blocks.
        r"(?i)(?:(?<![A-Za-z0-9+.-])"
        r"(?:https?|wss?|ftp):(?:[/\\]{2,}+|(?![/\\]))"
        r"|(?<![A-Za-z0-9+.-])[a-z][a-z0-9+.-]*:[/\\]{2,}+"
        r"|(?<![/\\])[/\\]{2,}+)"
        r"[^/\\:\s@\"']*+(?>[:/\\]*[:\\][:/\\]*)"
        r"[^/\\:\s@\"']++[:/\\]*+@",
        text,
    ) or re.search(
        # Single-slash scheme form: user must be
        # non-empty so https:\\user@host cannot split
        # its slash run into prefix + separator.
        r"(?i)(?<![A-Za-z0-9+.-])[a-z][a-z0-9+.-]*:[/\\]"
        r"(?:[^/\\:\s@\"']++[:\\]|:)"
        r"[^/\\:\s@\"']++[:/\\]*+@",
        text,
    ) or re.search(
        # Empty-user backslash separator (B-PERF-R54S):
        # the possessive prefix run above eats the whole
        # slash run, so a separator backslash inside the
        # run (https:\\\alice@host, https://\alice@host)
        # never reaches the separator segment. This
        # branch is the same parse with the prefix run
        # fixed at exactly two slash chars and an empty
        # user: the rest of the slash/colon run is the
        # separator segment and must contain a backslash
        # (slash alone is not a separator, so slash-only
        # runs stay legal). The atomic segment keeps a
        # long backslash run with no @ linear: it locks
        # to the last backslash instead of retrying every
        # split. No per-count enumeration.
        r"(?i)(?:(?<![A-Za-z0-9+.-])[a-z][a-z0-9+.-]*:"
        r"|(?<![/\\]))[/\\]{2}"
        r"(?>[:/\\]*\\[:/\\]*)"
        r"[^/\\:\s@\"']++[:/\\]*+@",
        text,
    ):
        ids.add("STR-05")
    # STR-06 (B-STR06-R48): call form plus the official
    # SSHPASS environment assignment form, case-insensitive;
    # placeholder assignment stays legal.
    if re.search(
            r"(?i)\bsshpass(?:es|s)?\s+(?:-p|--password)",
            text):
        ids.add("STR-06")
    for m in re.finditer(
            r"(?i)\bsshpass(?:es|s)?(?![A-Za-z0-9])", text):
        bound = _bound_value(text[m.end():])
        if not bound:
            continue
        token = _clean_value(bound[0])
        if not _is_placeholder(token) \
                and _value_shape(token):
            ids.add("STR-06")
    # STR-07: no URL exemption; scheme+host stripped, path
    # segments scanned separately (pinned URLs stay under
    # the entropy gate, segment-wise; B-STR07-R46).
    entropy_view = re.sub(
        r"(?i)https?://[^/\s]+", " ", text).replace("/", " ")
    for m in re.finditer(r"[A-Za-z0-9+/=_-]{32,}", entropy_view):
        token = m.group(0)
        if _HEX32_RE.fullmatch(token):
            continue  # STR-09 below, entropy never fires
        if re.fullmatch(
                r"[A-Za-z]+(?:[-_.][A-Za-z]+)+", token) and all(
                seg.islower() or seg.isupper()
                or seg.istitle()
                for seg in re.split(r"[-_.]+", token)):
            continue  # word-segment slug, B-SEG-R48
        if _entropy(token) >= 4.5:
            ids.add("STR-07")
            break
    if _HEX32_RE.search(text):
        ids.add("STR-09")
    # B-SEG-R47: segmented strong forms. Separators
    # (-/_/.) inside one token fold away (never across
    # tokens/whitespace); folded form re-runs STR-09
    # hex32 and the STR-07 entropy gate (segmented floor
    # 24 folded chars, >=3 segments for the entropy tier
    # so version/date shapes stay legal, matrix-proved).
    for m in re.finditer(
        r"(?<![A-Za-z0-9])[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)+", text
    ):
        segments = re.split(r"[-_.]+", m.group(0))
        folded = "".join(segments)
        if len(folded) >= 32 and _HEX32_RE.fullmatch(folded):
            ids.add("STR-09")
            continue
        # B-SEG-R48: entropy tier floors at folded >=32
        # with >=2 segments (24-31 keeps the >=3-segment
        # tier); separator runs fold. All-alpha word
        # segment slugs (lower/upper/title) are exempt
        # from the entropy tier, never from hex32.
        slug = all(
            seg.isalpha() and (seg.islower()
                               or seg.isupper()
                               or seg.istitle())
            for seg in segments)
        if not slug and not _HEX32_RE.fullmatch(folded) \
                and _entropy(folded) >= 4.5 and (
                    len(folded) >= 32
                    or (len(folded) >= 24
                        and len(segments) >= 3)):
            ids.add("STR-07")
    if depth < 2:
        ids |= _encoded_ids(text, depth)
    return ids


def _encoded_ids(text, depth):
    """STR-08: base64/hex payloads decoding (<=2) to STR/brand.

    No candidate cap: input is size-bounded upstream
    (<=4096B/file, docs lines), candidates deduped, each
    decode bounded; >64 flooding cannot挤出载荷
    (B-ENC-R46). Decoded bytes scanned via latin1 view so
    non-UTF-8 neighbours do not skip ASCII strong forms.
    """
    ids = set()
    candidates = re.findall(r"[A-Za-z0-9+/=_-]{12,}", text)
    # Whitespace-segmented base64 reassembly.
    for m in re.finditer(
        r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{4,}"
        r"(?:[ \t\r\n]+"
        r"[A-Za-z0-9+/=_-]{4,})+", text,
    ):
        compact = re.sub(r"\s+", "", m.group(0))
        if len(compact) >= 12:
            candidates.append(compact)
    candidates += re.findall(r"(?:[0-9A-Fa-f]{2}[:\- ]?){6,}", text)
    for cand in dict.fromkeys(candidates):
        if len(cand.encode()) > 4096:
            ids.add("STR-08")
            continue
        decoded = None
        compact = re.sub(r"[:\- ]", "", cand)
        try:
            if re.fullmatch(r"[0-9A-Fa-f]+", compact) \
                    and len(compact) % 2 == 0 \
                    and len(compact) >= 12:
                decoded = bytes.fromhex(compact)
            else:
                padded = cand.rstrip("=")
                if len(padded) % 4 == 1:
                    continue
                padded += "=" * (-len(padded) % 4)
                decoded = base64.b64decode(
                    padded, altchars=b"-_", validate=False
                )
        except Exception:
            continue
        if not decoded or len(decoded) > 16384:
            if decoded:
                ids.add("STR-08")
            continue
        view = "".join(
            c for c in decoded.decode("latin1") if ord(c) < 128)
        inner = _strong_ids(view, depth + 1)
        tokens = re.split(r"[^A-Za-z0-9]+", view.lower())
        if inner or "midjourney" in tokens or "mj" in tokens:
            ids.add("STR-08")
    return ids


def _second_layer(text):
    """One \\uXXXX / \\UXXXXXXXX replacement layer (M3/M3')."""
    def repl_u(m):
        code = int(m.group(1), 16)
        if 0xD800 <= code <= 0xDFFF:
            return m.group(0)
        return chr(code)

    def repl_big(m):
        code = int(m.group(1), 16)
        if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            return m.group(0)
        return chr(code)

    out = re.sub(r"\\U([0-9A-Fa-f]{8})", repl_big, text)
    out = re.sub(r"\\u([0-9A-Fa-f]{4})", repl_u, out)
    return out


def _percent_view(text):
    if not re.search(r"%[0-9A-Fa-f]{2}", text):
        return None
    view = unquote(text)
    if re.search(r"%[0-9A-Fa-f]{2}", view):
        view = unquote(view)  # depth <=2 total
    return view


_LABEL_SUFFIX_OK = frozenset(
    "value values field fields data text string literal "
    "entry input header content material bytes raw actual "
    "real current plain plaintext cleartext key secret "
    "token password credential".split())
_LABEL_SUFFIX_EXEMPT = frozenset(
    "count type name id length size expires expiry ttl "
    "required policy rule rotation status state format "
    "kind class version env var variable file path url "
    "endpoint provider service account user username "
    "usage limit quota budget cost price description "
    "pattern format docs charset".split())


@functools.lru_cache(maxsize=4096)
def _components(identifier):
    """Identifier componentisation (B-LBL-R48): glue runs
    fold, camel peaks and digit suffixes split."""
    comps = []
    for chunk in _GLUE_RE.split(str(identifier)):
        if not chunk:
            continue
        for part in re.findall(
                r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z\u0001]+"
                r"|[0-9]+",
                chunk):
            comps.append(part.lower())
    return comps


_LABEL_SEQ_CACHE = {}


def _label_seqs(labels):
    key = frozenset(labels)
    if key not in _LABEL_SEQ_CACHE:
        _LABEL_SEQ_CACHE[key] = [
            _LABEL_COMPONENTS.get(label, (label,))
            for label in labels]
    return _LABEL_SEQ_CACHE[key]


def _comp_stems(comp):
    """Plural stem candidates, single point
    (B-LBL-R52): passwords/tokens/keys/cookies fold
    to their singular label component; no plural
    form is enumerated into the label set."""
    stems = {comp}
    if len(comp) > 2 and comp.endswith("s"):
        stems.add(comp[:-1])
    if len(comp) > 4 and comp.endswith("es"):
        stems.add(comp[:-2])
    if len(comp) > 4 and comp.endswith("ies"):
        stems.add(comp[:-3] + "y")
        stems.add(comp[:-3] + "ie")
    return stems


def _label_match(comps, labels):
    """Label component sequence as a contiguous
    subsequence (plural stems same judgement,
    B-LBL-R52); components after it must be numeric
    instance suffixes or value-carrier suffixes, and a
    descriptive suffix (count/type/...) exempts."""
    cache_key = (tuple(comps), frozenset(labels))
    if cache_key in _LABEL_MATCH_CACHE:
        return _LABEL_MATCH_CACHE[cache_key]
    result = _label_match_uncached(comps, labels)
    _LABEL_MATCH_CACHE[cache_key] = result
    return result


_LABEL_MATCH_CACHE = {}


def _comp_matches(seq_comp, stems):
    if seq_comp in stems:
        return True
    # Wildcard residual homoglyph (B-ESC-R53): a
    # component with \u0001 markers matches a label
    # component of equal length at every known letter.
    for stem in stems:
        if "\u0001" in stem and len(stem) == len(seq_comp) \
                and stem.count("\u0001") * 2 <= len(stem) \
                and all(a == "\u0001" or a == b
                        for a, b in zip(stem, seq_comp)):
            return True
    return False


def _label_match_uncached(comps, labels):
    if "".join(comps) in labels:
        return True
    # Component expansion (B-LBL-R53): a glued compound
    # component whose stem is a compound label expands
    # to that label's component sequence, so glued /
    # separated / camel / plural forms share one
    # judgement (clientsecrets == client_secrets).
    expanded = []
    for comp in comps:
        hit = None
        for stem in _comp_stems(comp):
            if stem in _LABEL_COMPONENTS \
                    and stem in labels:
                hit = _LABEL_COMPONENTS[stem]
                break
            if "\u0001" in stem:
                for lab, seq in _LABEL_COMPONENTS.items():
                    if lab in labels and len(lab) == len(stem) \
                            and stem.count("\u0001") * 2 \
                            <= len(stem) and all(
                                a == "\u0001" or a == b
                                for a, b in zip(stem, lab)):
                        hit = seq
                        break
            if hit:
                break
        expanded.extend(hit if hit else (comp,))
    comps = expanded
    if "".join(comps) in labels:
        return True
    stemmed = [_comp_stems(c) for c in comps]
    # Longest label sequence wins: a compound label
    # with metadata suffix (secretaccesskeysCount)
    # must not fall through to its first component.
    for seq in sorted(_label_seqs(labels),
                      key=len, reverse=True):
        n = len(seq)
        for i in range(len(comps) - n + 1):
            if not all(_comp_matches(seq[k], stemmed[i + k])
                       for k in range(n)):
                continue
            suffix = comps[i + n:]
            if suffix and all(
                    c in _LABEL_SUFFIX_EXEMPT
                    for c in suffix):
                if n > 1:
                    return False
                continue
            return True
    return False


def _pwd_path_legal(candidate, token):
    """Bare pwd is also the working-directory name: a
    digit-free alpha path value stays legal, carrier
    forms (pwdValue/PWD_VALUE) never use this."""
    seg = r"\.?[A-Za-z]+(?:[-._][A-Za-z]+)*"
    return _components(candidate) == ["pwd"] and bool(
        re.fullmatch(r"(?:/|~/)" + seg + r"(?:/" + seg
                     + r")*/?", token))


def _label_of(key):
    if str(key) in _CN_LABELS:
        return str(key)
    # Parsed channel shares the skeleton fold +
    # wildcard residual (B-ESC-R53).
    folded = _normalize(str(key))
    wild = "".join(
        "\u0001" if ord(c) > 127 and c.isalpha() and not (0x2E80 <= ord(c) <= 0x9FFF or 0xF900 <= ord(c) <= 0xFAFF) else c
        for c in str(key))
    for cand in (folded, wild):
        if _label_match(_components(cand), _LABELS):
            return "".join(_components(cand))
    return None


_LABEL_COMPONENTS = {
    "apikey": ("api", "key"), "secretkey": ("secret", "key"),
    "accesstoken": ("access", "token"),
    "authtoken": ("auth", "token"),
    "bearertoken": ("bearer", "token"),
    "refreshtoken": ("refresh", "token"),
    "idtoken": ("id", "token"),
    "sessiontoken": ("session", "token"),
    "privatekey": ("private", "key"),
    "clientsecret": ("client", "secret"),
    "apisecret": ("api", "secret"),
    "sharedsecret": ("shared", "secret"),
    "signingkey": ("signing", "key"),
    "encryptionkey": ("encryption", "key"),
    "accesskey": ("access", "key"),
    "secretaccesskey": ("secret", "access", "key"),
    "sessionkey": ("session", "key"),
    "masterkey": ("master", "key"),
    "setcookie": ("set", "cookie"),
}

# B-LBL-R51: label scan boundary single definition --
# ident start set [A-Za-z0-9_] (so _pwd/9pwd bind),
# previous char must not be alnum/underscore, same at
# binding/CLI/query/fragment/comment entries.
_IDENT_RE = re.compile(
    r"[A-Za-z0-9_\u0001][A-Za-z0-9\u0001]*"
    r"(?:[_\-./ \t]+[A-Za-z0-9\u0001]+){0,6}")
_VALUE_RE = re.compile(r"[^\s,;|]+")


_WEAK_CANONICAL = set(".,/'\"\u2022\u00b7\u00bb\u00ab"
                      "\u2026\u3001\u3002")
_NAME_PROTO = (("COLON", ":"), ("ARROW", ">"),
               ("EXCLAMATION", "!"), ("CLICK", "|"),
               ("TILDE", "~"), ("VERTICAL LINE", "|"),
               ("TRIANGULAR BULLET", ">"))


@functools.lru_cache(maxsize=4096)
def _skeleton_char(ch):
    """Confusable skeleton prototype of one separator
    candidate (B-SEP-R53, same single point as the
    label fold): NFKC fold, Unicode-name prototype
    (COLON/ARROW/CLICK/...), and Po-category
    punctuation outside the canonical weak set folds
    to the colon prototype. Canonical weak punctuation
    (bullet/middot/guillemet/comma/period) stays weak;
    its non-canonical Po homoglyphs are strong."""
    folded = unicodedata.normalize("NFKC", ch)
    if len(folded) == 1 and folded != ch:
        return folded
    name = unicodedata.name(ch, "")
    for kw, proto in _NAME_PROTO:
        if kw in name:
            return proto
    if ord(ch) > 127 \
            and unicodedata.category(ch) == "Po" \
            and ch not in _WEAK_CANONICAL:
        return ":"
    return ch


@functools.lru_cache(maxsize=4096)
def _is_strong_char(ch):
    """Single strong-separator classification
    (B-SEP-R52b): ASCII operators, Unicode symbol
    categories, arrow-name and colon-name forms.
    Sm confusables (identical-to, colon-equals, ratio,
    divides) and Dingbats/supplemental arrows classify
    by category/name, never by codepoint list."""
    sk = _skeleton_char(ch)
    if sk != ch:
        return sk in ":=|;~<>&!^*%@#?"
    if ch in ":=|;~<>&!^*%@#?":
        return True
    if ch in "+\u2212":
        # Weak glue tier (known limitation), although
        # Unicode classifies both as Sm.
        return False
    if unicodedata.category(ch) in ("Sm", "Sc", "Sk", "So"):
        return True
    name = unicodedata.name(ch, "")
    return "ARROW" in name or "COLON" in name


def _placeholder_at(text, i):
    """Placeholder match starting exactly at i, or None.
    Angle form must close; brace/dollar forms are the
    env-name grammar. Linear: bounded inner length."""
    if i >= len(text) or text[i] not in "<{$":
        return None
    return _PLACEHOLDER_PREFIX_RE.match(text, i)


def _bound_span(rest, allow_space=False, terminators=None):
    """Shared separator grammar, single entry for every
    bound-value surface (binding, STR-04, CLI, query,
    fragment, comment, SSHPASS). Linear manual scan
    (B-PERF-R52): one pass over the maximal non-alnum
    run, whitespace interleaved between operators is
    part of the run (B-SEP-R52a), the run's first
    character has no enumeration gate (B-SEP-R52b),
    and a placeholder opening stops the run so the
    operator cannot eat it (B-FB-R52). Precedence:
    strong, is, weak dash, space (opt-in). Returns
    (value, strict, value_start, value_end) or None."""
    n = len(rest)
    i = 0
    has_strong = False
    has_operator = False
    dash_count = 0
    dash_non_ascii = False
    dash_space_adjacent = False
    saw_space = False
    run_start = 0
    while i < n:
        ch = rest[i]
        if _placeholder_at(rest, i):
            break
        if _is_strong_char(ch):
            # Skeleton-strong first (B-SEP-R53): letter-
            # class strong forms (Lm/Lo) never reach the
            # alnum break; wrap-strong (backtick, Sk)
            # is not shadowed by the wrap branch.
            if ch == ">" or ch not in _WRAP_OPEN + _WRAP_CLOSE:
                has_operator = True
                has_strong = True
                i += 1
                continue
            # Glued wrap-strong binds; wrap before space
            # or an operator is mere interleave.
            if i + 1 < n and (rest[i + 1].isalnum()
                              or rest[i + 1] in "_\u0001"
                              or _placeholder_at(rest, i + 1)
                              or rest[i + 1] in _WRAP_OPEN):
                has_operator = True
                has_strong = True
            i += 1
            continue
        if ch == "_":
            # Weak glue follows (B-SEP-R53): underscore
            # run joins the separator run only when an
            # operator / placeholder follows it.
            j = i
            while j < n and (rest[j] == "_"
                             or rest[j].isspace()
                             or rest[j] in _WRAP_OPEN
                             + _WRAP_CLOSE):
                if _placeholder_at(rest, j):
                    break
                j += 1
            if j < n and (_is_strong_char(rest[j])
                          or _placeholder_at(rest, j)):
                has_operator = True
                i = j
                continue
            break
        if ch.isalnum() or ch == "\u0001":
            break
        if ch.isspace():
            j = i
            while j < n and rest[j].isspace():
                j += 1
            if dash_count and j < n and not (
                    rest[j].isalnum() or rest[j] == "_"):
                dash_space_adjacent = True
            if j < n and (not rest[j].isalnum()
                          or _is_strong_char(rest[j])) \
                    and not _placeholder_at(rest, j):
                # Space-interleaved operator pair: the
                # run continues past the whitespace.
                # Skeleton-strong first (B-SEP-R54): a
                # strong Lm/Lo prototype (colon/arrow/
                # click name) after whitespace is an
                # operator, not a word start, even
                # though it is alphanumeric by class.
                saw_space = True
                i = j
                continue
            saw_space = True
            i = j
            break
        if ch in _WRAP_OPEN or ch in _WRAP_CLOSE:
            # Wrap interleave; a placeholder opening was
            # already stopped above. Glued wrap directly
            # before a value token binds as separator
            # (password[hunter2x]); wrap before space /
            # operator is interleave (password: [ req ]).
            if i + 1 < n and (rest[i + 1].isalnum()
                              or rest[i + 1] in "_\u0001"
                              or _placeholder_at(rest, i + 1)):
                has_operator = True
                has_strong = True
            i += 1
            continue
        is_dash = unicodedata.category(ch) == "Pd" \
            or ch == "\u2212"
        if is_dash:
            nxt = rest[i + 1] if i + 1 < n else ""
            if ch in "-\u2212" and not dash_count \
                    and not saw_space and not has_strong \
                    and ((nxt.isalnum()
                          and not _is_strong_char(nxt))
                         or nxt == "_"):
                break  # glued single hyphen: known limit
            has_operator = True
            dash_count += 1
            if ch not in "-\u2212":
                dash_non_ascii = True
            if saw_space or (i > run_start
                             and rest[i - 1].isspace()):
                dash_space_adjacent = True
            i += 1
            continue
        if not _is_strong_char(ch):
            # Weak glue (+-/.,) and descriptive symbols
            # join the run only when an operator follows
            # (bullet-equals, slash-equals); directly
            # before a value they are the value prefix
            # (pwd=/home/user keeps its leading slash).
            j = i + 1
            while j < n and rest[j].isspace():
                j += 1
            follows = j < n and (
                _is_strong_char(rest[j])
                or not (rest[j].isalnum()
                        or rest[j] == "_"))
            if not follows and unicodedata.category(ch) \
                    not in ("Cf", "Cc"):
                break
            has_operator = True
            i += 1
            continue
        has_operator = True
        has_strong = True
        i += 1
    # is-tier: word separator after optional wrap/space.
    if not has_strong and not dash_count:
        m = re.match(
            r"[\]\)\}>\"'`]*\s+(?:is)\s+"
            r"|[\]\)\}>\"'`]*\s*(?:\u4e3a|\u662f)\s*",
            rest, re.I)
        if m:
            inner = _bound_span(
                rest[m.end():], allow_space, terminators)
            if inner:
                return (inner[0], inner[1],
                        m.end() + inner[2],
                        m.end() + inner[3])
            vm = re.match(r"[^\s,;|]+", rest[m.end():])
            if vm:
                return (vm.group(0), False, m.end(),
                        m.end() + vm.end())
            return None
    dash_binds = bool(dash_count) and (
        dash_non_ascii or dash_count >= 2
        or dash_space_adjacent or saw_space and dash_count)
    # saw_space alone with a glued single hyphen is the
    # space-adjacent case ("password -hunter2x" /
    # "password- hunter2x"); a lone glued hyphen with
    # no space anywhere stays a known limitation.
    if not has_strong and not dash_binds:
        if allow_space and saw_space and not has_operator:
            pass  # space tier below
        elif allow_space and saw_space and dash_count:
            pass
        else:
            return None
    strict = not has_strong
    # Value: placeholder first on the raw remainder.
    pm = _placeholder_at(rest, i)
    if pm:
        suffix = _placeholder_suffix(rest, pm.end())
        if suffix is None:
            return (pm.group(1), strict, pm.start(1),
                    pm.end(1))
        start = rest.find(suffix, pm.end())
        if start < 0:
            start = pm.end()
        return (suffix, strict, start, start + len(suffix))
    # Wrap-open value ([ tok ] / ( tok )): the run scan
    # already consumed wrap and interleaved space; a
    # further wrap/space prefix here is symmetric strip.
    start = i
    while start < n and (rest[start].isspace()
                         or rest[start] in _WRAP_OPEN):
        if _placeholder_at(rest, start):
            break
        start += 1
    pm = _placeholder_at(rest, start)
    if pm:
        suffix = _placeholder_suffix(rest, pm.end())
        if suffix is None:
            return (pm.group(1), strict, pm.start(1),
                    pm.end(1))
        sstart = rest.find(suffix, pm.end())
        return (suffix, strict,
                sstart if sstart >= 0 else pm.end(),
                (sstart if sstart >= 0 else pm.end())
                + len(suffix))
    value_re = _VALUE_RE if terminators is None else re.compile(
        r"[^\s" + re.escape(terminators) + r"]+")
    vm = value_re.match(rest[start:])
    if not vm:
        return None
    return (vm.group(0), strict, start, start + vm.end())


def _bound_value(rest, allow_space=False, terminators=None):
    span = _bound_span(rest, allow_space, terminators)
    return (span[0], span[1]) if span else None


def _binding_ids(text):
    """Exact-label binding over the single grammar.

    Identifier candidates parse at every word start with
    symmetric wrap layers; each chunk-boundary prefix is
    component-matched, so glue runs, camel suffixes and
    numeric instance suffixes share one judgement with
    CLI, query and fragment entry points."""
    ids = set()
    _roots = ("api", "secret", "access", "auth", "bearer",
              "refresh", "session", "password", "passwd",
              "passphrase", "token", "credential",
              "authorization", "cookie", "private",
              "client", "shared", "signing", "encryption",
              "master", "otp", "totp", "idtoken", "sig",
              "jwt", "code", "sid", "pass", "pwd", "pw",
              "passcode", "pswd", "cred", "key")
    if not any(root in text.lower() for root in _roots) \
            and "\u0001" not in text \
            and not any(c in text for label in _CN_LABELS
                        for c in label):
        return ids
    for start in range(len(text)):
        if not (text[start].isalnum()
                or text[start] in "_\u0001"):
            continue
        if start and (text[start - 1].isalnum()
                      or text[start - 1] in "_\u0001"):
            continue
        m = _IDENT_RE.match(text, start)
        if not m:
            continue
        ident = m.group(0)
        # Chunk-boundary prefixes of the maximal ident.
        ends = [len(ident)]
        for gm in _GLUE_RE.finditer(ident):
            ends.append(gm.start())
        for end in ends:
            candidate = ident[:end]
            if not _label_match(
                    _components(candidate), _LABELS):
                continue
            bound = _bound_value(text[start + end:])
            if not bound:
                continue
            raw, strict = bound
            token = _clean_value(raw)
            if _is_placeholder(token) or _pwd_path_legal(
                    candidate, token):
                continue
            if token.lower() in ("bearer", "basic"):
                continue
            if _value_shape(token, strict=strict):
                ids.add("LBL-04")
                break
    for label in _CN_LABELS:
        pattern = r"\s*".join(re.escape(c) for c in label)
        for m in re.finditer(pattern, text):
            rest = text[m.end():]
            bound = _bound_value(rest)
            strict = False
            if bound:
                raw, strict = bound
            else:
                sep = re.match(
                    r"[\]\)\}>\"'`]*\s+", rest)
                if not sep:
                    continue
                vm = _VALUE_RE.match(rest[sep.end():])
                if not vm:
                    continue
                raw, strict = vm.group(0), True
            token = _clean_value(raw)
            if not _is_placeholder(token) and _value_shape(
                    token, strict=strict):
                ids.add("LBL-03")
                ids.add("LBL-04")
    # CLI entry: same components, same separator grammar
    # (space tier opted in), same clean value.
    for m in re.finditer(
            r"--?([A-Za-z0-9_](?:[A-Za-z0-9_\-./]*[A-Za-z0-9])?)", text):
        if not _label_match(_components(m.group(1)), _LABELS):
            continue
        bound = _bound_value(text[m.end():], allow_space=True)
        if not bound:
            continue
        token = _clean_value(bound[0])
        if not _is_placeholder(token) \
                and not _pwd_path_legal(m.group(1), token) \
                and _value_shape(token):
            ids.add("LBL-04")
    # Query + fragment entry: ? & ; | # delimiters, same
    # separator grammar, query value terminators.
    for m in re.finditer(
            r"[?&#;|]([A-Za-z0-9_](?:[A-Za-z0-9_\-./]*[A-Za-z0-9])?)", text):
        if not _label_match(_components(m.group(1)),
                            _QUERY_LABELS | _LABELS):
            continue
        bound = _bound_value(text[m.end():],
                             terminators="&;|#\"\'`,")
        if not bound:
            continue
        token = _clean_value(bound[0])
        if not _is_placeholder(token) \
                and not _pwd_path_legal(m.group(1), token) \
                and _value_shape(token):
            ids.add("LBL-02")
            ids.add("LBL-04")
    return ids


def _views(text):
    """Normalisation views for STR+LBL: NFKC (fullwidth
    separators), percent, HTML entity, zero-width/format
    strip, second-layer \\u/\\U, full _normalize
    (escape decode + confusable fold, B-ESC-R52) -- two
    rounds of combos. Each transform is gated on the
    characters it can change, so plain ASCII prose
    stays a single view (B-PERF-R52)."""
    seen = {text}
    frontier = [text]
    for _ in range(2):
        nxt = []
        for view in frontier:
            cands = []
            non_ascii = not view.isascii()
            if non_ascii:
                cands.append(
                    unicodedata.normalize("NFKC", view))
                cands.append("".join(
                    c for c in view
                    if unicodedata.category(c) != "Cf"))
                cands.append(_normalize(view))
                cands.append("".join(
                    "\u0001" if ord(c) > 127 and c.isalpha() and not (0x2E80 <= ord(c) <= 0x9FFF or 0xF900 <= ord(c) <= 0xFAFF)
                    else c for c in view))
                if any(c in view for c in _MU_CHARS):
                    cands.append(_normalize(
                        view.translate(
                            {ord(c): "m" for c in _MU_CHARS})))
            if "&" in view:
                cands.append(html.unescape(view))
            if "\\" in view:
                cands.append(_second_layer(view))
                cands.append(_decode_escapes(view))
                if not non_ascii:
                    cands.append(_normalize(view))
            if "%" in view:
                pct = _percent_view(view)
                if pct is not None:
                    cands.append(pct)
            for cand in cands:
                if cand not in seen:
                    seen.add(cand)
                    nxt.append(cand)
        frontier = nxt
        if not frontier:
            break
    return seen


def _prose_ids(line):
    """Prose: STR + label binding on every view (B-LBL/B-ENC)."""
    ids = set()
    for view in _views(line):
        ids |= _strong_ids(view)
        ids |= _binding_ids(view)
    ids |= _placeholder_inner_ids(line)
    return ids


def _brand_component(text):
    tokens = re.split(r"[^A-Za-z0-9]+", str(text).lower())
    return "midjourney" in tokens or "mj" in tokens


def _url_ids(url, allowed_hosts):
    ids = set()
    if len(url) > 300 or any(
        c in url for c in "%\\ \t\n\r;"
    ):
        ids.add("FMT-URL-07")
    if "@" in url:
        ids.add("FMT-URL-02")
    if "?" in url:
        ids.add("FMT-URL-03")
    if "#" in url:
        ids.add("FMT-URL-04")
    try:
        parsed = urlparse(url)
        _host_probe = parsed.hostname
        _port_probe = parsed.port
    except ValueError:
        # B-CRASH-R48: malformed bracket host cites an ID.
        return ids | {"FMT-URL-05", "FMT-URL-06"}
    if url == "http://127.0.0.1:8000":
        return ids - {"FMT-URL-07"}
    if parsed.scheme != "https":
        ids.add("FMT-URL-01")
    port = _port_probe
    if port not in (None, 443):
        ids.add("FMT-URL-06")
    host = _host_probe or ""
    if host not in allowed_hosts:
        ids.add("FMT-URL-05")
    if len(host) > 253 or any(
        not re.fullmatch(
            r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", label
        )
        for label in host.split(".")
    ):
        ids.add("FMT-URL-05")
    # Path segment grammar 1..64 (N1.5): empty segments
    # (double slash / trailing slash) reject FMT-URL-07
    # (B-FMT-R47); bare root carries no segment.
    if parsed.path in ("", "/"):
        segments = []
    else:
        segments = parsed.path.split("/")[1:]
    if len(segments) > 8 or len(parsed.path) > 200 or any(
        not re.fullmatch(r"[a-z0-9-]{1,64}", s)
        for s in segments
    ):
        ids.add("FMT-URL-07")
    if _brand_component(host) or any(
        _brand_component(s) for s in segments
    ):
        ids.add("LBL-05")
    return ids


def _args_ids(args):
    ids = set()
    if not isinstance(args, list) or len(args) > 8:
        return {"FMT-ARG-01"}
    for item in args:
        if not isinstance(item, str) or not 1 <= len(item) <= 300:
            ids.add("FMT-ARG-01")
            continue
        if any(ord(c) < 0x20 or ord(c) == 0x7f for c in item):
            ids.add("FMT-ARG-02")
        if "\\" in item or "://" in item or "%" in item \
                or item.startswith("~") or item.startswith("-"):
            ids.add("FMT-ARG-03")
        segments = item.split("/")
        if len(segments) > 8:
            ids.add("FMT-ARG-02")
        for seg in segments:
            if seg in (".", ".."):
                ids.add("FMT-ARG-04")
            elif seg.startswith("<") and seg.endswith(">"):
                inner = seg[1:-1]
                if len(seg) > 80 or "<" in inner \
                        or ">" in inner or not inner.strip() \
                        or any(ord(c) < 0x20 or ord(c) == 0x7f
                               for c in seg):
                    ids.add("FMT-ARG-02")
                ids |= _placeholder_inner_ids(seg)
            elif not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", seg):
                ids.add("FMT-ARG-02")
            if _brand_component(seg):
                ids.add("LBL-05")
    return ids


def _env_value_ids(value):
    if _is_placeholder(value):
        return _strong_ids(str(value)) \
            | _placeholder_inner_ids(str(value))
    return {"FMT-ENV-01"} | _strong_ids(str(value))


def _parsed_string_ids(key, value):
    """Parsed key/value: STR + second layer + percent + LBL."""
    ids = set()
    for text in (str(key), str(value)):
        ids |= _strong_ids(text)
        view = _second_layer(text)
        if view != text:
            ids |= _strong_ids(view)
            if _label_of(view) and not _is_placeholder(str(value)):
                ids.add("LBL-04")
        pct = _percent_view(text)
        if pct is not None:
            ids |= _strong_ids(pct)
    if isinstance(value, str):
        ids |= _prose_ids(value)
    if _label_of(key) and isinstance(value, str) \
            and not _is_placeholder(
                _clean_value(value)) \
            and value != "" and not _pwd_path_legal(
                str(key), _clean_value(value)):
        ids.add("LBL-04")
    if _brand_component(key):
        ids.add("LBL-05")
    return ids


def _json_shape_ids(data):
    ids = set()
    keys = 0

    def walk(node, depth):
        nonlocal keys
        if depth > 6:
            ids.add("FMT-JSON-03")
            return
        if isinstance(node, dict):
            keys += len(node)
            for k, v in node.items():
                if len(str(k)) > 512:
                    ids.add("FMT-JSON-04")
                ids.update(_parsed_string_ids(k, v)
                           if isinstance(v, str)
                           else _strong_ids(str(k)))
                if _brand_component(k):
                    ids.add("LBL-05")
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)
        elif isinstance(node, str):
            if len(node) > 512:
                ids.add("FMT-JSON-04")
        elif isinstance(node, bool) or node is None:
            ids.add("REG-02")
        elif isinstance(node, (int, float)):
            ids.add("REG-02")

    walk(data, 1)
    if keys > 64:
        ids.add("FMT-JSON-03")
    return ids


def _as_dict(value, ids, rule="REG-02"):
    """Container type guard (B-CRASH-R46): non-object
    containers cite a closed ID, never crash."""
    if isinstance(value, dict):
        return value
    ids.add(rule)
    return {}


def _schema_ids(name, data):
    ids = set()
    if not isinstance(data, dict):
        return {"FMT-JSON-02"}
    if name == "runway-mcp.json":
        if set(data) != {"mcpServers"}:
            ids.add("REG-02")
        servers = _as_dict(data.get("mcpServers"), ids)
        if set(servers) != {"runway"}:
            ids.add("REG-02")
        srv = _as_dict(servers.get("runway"), ids)
        if set(srv) != {"type", "url"}:
            ids.add("REG-02")
        if srv.get("type") != "http":
            ids.add("FMT-ID-05")
        if srv.get("url") != OFFICIAL_MCP_URL:
            ids.add("REG-02")
        ids |= _url_ids(str(srv.get("url", "")),
                        {"mcp.runwayml.com"})
    elif name in _LOCAL_ID:
        if set(data) != {"mcpServers"}:
            ids.add("REG-02")
        servers = _as_dict(data.get("mcpServers"), ids)
        if set(servers) != {"octopus"}:
            ids.add("REG-02")
        srv = _as_dict(servers.get("octopus"), ids)
        if set(srv) != {"command", "args", "env"}:
            ids.add("REG-02")
        if srv.get("command") != "python3":
            ids.add("FMT-CMD-01")
        args = srv.get("args")
        ids |= _args_ids(args if isinstance(args, list) else [])
        if not (isinstance(args, list) and len(args) == 1
                and isinstance(args[0], str)
                and args[0].endswith(
                    ">/fleet-kit/mcp_server.py")
                and args[0].startswith("<")):
            ids.add("REG-02")
        env = _as_dict(srv.get("env"), ids)
        if set(env) != {"FLEET_HUB_URL", "FLEET_AGENT_ID",
                        "FLEET_AGENT_API_KEY"}:
            ids.add("REG-02")
        for k in env:
            if not _ENV_NAME_RE.fullmatch(str(k)):
                ids.add("FMT-ID-02")
        if env.get("FLEET_AGENT_ID") != _LOCAL_ID[name]:
            ids.add("REG-02")
        agent_id = str(env.get("FLEET_AGENT_ID", ""))
        if len(agent_id) > 32 or not _SLUG_RE.fullmatch(agent_id):
            ids.add("FMT-ID-01")
        hub = env.get("FLEET_HUB_URL")
        if hub != "http://127.0.0.1:8000" \
                and not _is_placeholder(str(hub)):
            ids.add("FMT-ENV-01")
        ids |= _env_value_ids(str(env.get("FLEET_AGENT_API_KEY", "")))
    elif name == "cursor-mcp-remote.json":
        if set(data) != {"mcpServers"}:
            ids.add("REG-02")
        servers = _as_dict(data.get("mcpServers"), ids)
        if set(servers) != {"octopus"}:
            ids.add("REG-02")
        srv = _as_dict(servers.get("octopus"), ids)
        if set(srv) != {"url"}:
            ids.add("REG-02")
        if srv.get("url") != _REMOTE_URL:
            ids.add("REG-02")
        ids |= _url_ids(str(srv.get("url", "")),
                        {"octopus.example.com"})
    elif name == "grok-bot-connector.json":
        if set(data) != {"_comment", "name", "type",
                         "server_url", "http_headers",
                         "oauth_client_id",
                         "oauth_client_secret"}:
            ids.add("REG-02")
        if data.get("name") != "Octopus":
            ids.add("FMT-ID-04")
        if data.get("type") != "Remote HTTPS":
            ids.add("FMT-ID-05")
        if data.get("server_url") != _REMOTE_URL:
            ids.add("REG-02")
        ids |= _url_ids(str(data.get("server_url", "")),
                        {"octopus.example.com"})
        if data.get("http_headers") != {}:
            ids.add("FMT-ID-03")
        if data.get("oauth_client_id") != "" \
                or data.get("oauth_client_secret") != "":
            ids.add("REG-02")
    elif name == "grok-connector.json":
        if set(data) != {"_comment", "name", "type",
                         "server_url", "auth"}:
            ids.add("REG-02")
        if data.get("name") != "Octopus":
            ids.add("FMT-ID-04")
        if data.get("type") != "Custom MCP connector":
            ids.add("FMT-ID-05")
        if data.get("server_url") != _REMOTE_URL:
            ids.add("REG-02")
        ids |= _url_ids(str(data.get("server_url", "")),
                        {"octopus.example.com"})
        if data.get("auth") != _GROK_AUTH:
            ids.add("FMT-ID-05")
    comment = data.get("_comment")
    if comment is not None:
        if not isinstance(comment, str) or len(comment) > 500 \
                or any(ord(c) < 0x20 for c in str(comment)):
            ids.add("FMT-ID-06")
        else:
            ids |= _prose_ids(comment)
    return ids


def _word_case_ok(word):
    """Word case pattern: lower/upper/title/camel with
    segments of length >=2 (JavaScript, PostgreSQL,
    McDonald, iPhone); alternating-case gibberish
    (aBcDeFgHiJ) is not a prose word."""
    if word.islower() or word.isupper() or word.istitle():
        return True
    parts = re.findall(
        r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+", word)
    if "".join(parts) != word:
        return False
    return all(len(part) >= 2 for part in parts[1:]) and (
        len(parts[0]) >= 2 or len(parts) > 1)


def _prose_token_ok(token):
    """Comment prose token whitelist (B-FB-R52): word
    (any case pattern above, any length), hyphen/slash/
    dot compounds of words, env identifier, number,
    date, version, numeric expressions (2x2, 16:9,
    50%, a+b), short alphanumeric forms (v2beta,
    base64, sha256), no-userinfo URL; wrap strips
    symmetrically. Credential-shape alphanumeric
    (hunter2x, password1) is not a prose token."""
    t = token.strip(_WRAP_OPEN + _WRAP_CLOSE).rstrip(".,;:!?")
    t = t.strip(_WRAP_OPEN + _WRAP_CLOSE)
    if not t:
        return True
    if re.fullmatch(r"[A-Za-z]+(?:[-'][A-Za-z]+)*", t):
        for w in re.split(r"[-']", t):
            if not _word_case_ok(w):
                return False
            low = w.lower()
            if len(low) >= 12:
                # Long prose words (documentation,
                # configuration) vs alphabet-run /
                # vowel-starved gibberish tokens.
                run = best = 1
                for a, b in zip(low, low[1:]):
                    run = run + 1 if ord(b) - ord(a) == 1 \
                        else 1
                    best = max(best, run)
                vowels = sum(
                    c in "aeiouy" for c in low)
                if best >= 8 or vowels / len(low) < 0.2:
                    return False
        return True
    if re.fullmatch(
            r"[A-Za-z]+(?:/[A-Za-z]+)+", t):
        return all(_word_case_ok(w) for w in t.split("/"))
    if re.fullmatch(
            r"[A-Za-z]+(?:\.[A-Za-z]+)+", t):
        return all(_word_case_ok(w) for w in t.split("."))
    if _ENV_NAME_RE.fullmatch(t):
        return True
    if re.fullmatch(r"\d+", t):
        return True
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return True
    if re.fullmatch(r"v\d+(?:\.\d+)*[a-z]*"
                    r"|\d+(?:\.\d+)+", t):
        return True
    if re.fullmatch(
            r"\d+[x\u00d7]\d+|\d+:\d+(?::\d+)?"
            r"|\d+(?:\.\d+)?%|[A-Za-z]\+[A-Za-z]"
            r"|\d+-\d+|\d+/\d+", t):
        return True
    if re.fullmatch(r"[A-Za-z]{1,4}\d+[A-Za-z]{0,2}", t) \
            or re.fullmatch(r"\d+[A-Za-z]{1,3}", t):
        return True
    # Segment compound (B-FB-R53): 2-3 segments joined
    # by - . / , at least one digit segment and one
    # letter segment; letter segments are upper (1-8)
    # or Titlecase (>=3), digit segments 1-4 digits
    # with optional 1-2 letter tail, or digit-led
    # lowercase word segment. Lowercase-led compounds
    # (utf-8, hunter-2) stay credential-shape.
    if len(t) <= 16 and re.fullmatch(
            r"[A-Za-z0-9]+(?:[-./][A-Za-z0-9]+){1,2}", t):
        segs = re.split(r"[-./]", t)
        def _seg_ok(seg):
            if re.fullmatch(r"\d{1,4}[A-Za-z]{0,2}", seg):
                return True
            if re.fullmatch(r"[A-Z]{1,8}", seg):
                return True
            if re.fullmatch(r"[A-Z][a-z]{2,7}", seg):
                return True
            if re.fullmatch(r"\d{1,4}[a-z]{2,}", seg):
                return True
            return False
        if all(_seg_ok(seg) for seg in segs) \
                and any(c.isdigit() for c in t) \
                and any(c.isalpha() for c in t) \
                and not re.fullmatch(r"[a-z]+", segs[0]):
            return True
    if re.fullmatch(
            r"https?://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~/-]*)?",
            t) and "@" not in t:
        return True
    return False


def _comment_ids(line, pinned_bearer=False):
    ids = _prose_ids(line)
    body = line.lstrip("# ").strip()
    if pinned_bearer and body == (
        'bearer_token_env_var = "OCTOPUS_CODEX_AGENT_KEY"'
    ):
        return ids - {"LBL-04", "FMT-TOML-04"}
    # Comment grammar single pipeline (B-FB-R51): prose
    # token whitelist under an upper/titlecase heading
    # stays legal; env names trigger only in assignment
    # form; placeholder judged on the raw token; an
    # assignment separator (=/->/=>/:=) is itself
    # assignment form and a non-word-case first token
    # judges by value shape. True assignments reject.
    if body.startswith(("http://", "https://")) \
            and _prose_token_ok(body):
        return ids
    for view in _views(body):
        m = re.match(
            r"^[" + re.escape(_WRAP_OPEN) + r"]*"
            r"([A-Za-z0-9_](?:[A-Za-z0-9_\-.]*[A-Za-z0-9_])?)", view)
        if not m:
            continue
        span = _bound_span(view[m.end():])
        if not span:
            continue
        name = m.group(1)
        sep_text = view[m.end():m.end() + span[2]]
        rest = view[m.end() + span[2]:].strip()
        tokens = rest.split()
        if not tokens:
            continue
        raw_first = tokens[0].rstrip(".,;:!?")
        first = _clean_value(tokens[0])
        if _is_placeholder(raw_first) or _is_placeholder(first):
            continue
        if _pwd_path_legal(name, first):
            continue
        header = bool(re.fullmatch(
            r"[A-Za-z]+(?:-[A-Za-z0-9]+)+", name)) and bool(
            re.fullmatch(
                r"\d{4}-\d{2}-\d{2}|v?\d+(\.\d+)+",
                first)) and len(tokens) > 1
        if header:
            continue
        assignment = bool(re.search(
            r"=|->|=>|:=", sep_text)) or any(
            c in sep_text for c in "\u2261\u2254")
        single = len(tokens) == 1
        first_strong = bool(first) and (
            any(c.isdigit() for c in first)
            or any(c in "._~+/=-" for c in first.strip(
                "._~+/=-"))
            or (first.isalpha() and len(first) >= 12))
        # Alternating-case gibberish is value shape;
        # camel/title/lower/upper prose words are not
        # (B-FB-R52: no heading-case, first-token
        # length or titlecase gates).
        mixed = bool(re.fullmatch(r"[A-Za-z]+", first)) \
            and len(first) >= 8 \
            and not _word_case_ok(first)
        heading = name.isupper() or bool(
            re.fullmatch(r"[A-Z][a-z]+", name))
        prose = (
            not assignment
            and not _label_of(name)
            and all(_prose_token_ok(t) for t in tokens)
            and not mixed
            and not (single and first_strong
                     and not _prose_token_ok(first)))
        if prose:
            continue
        if mixed:
            ids.add("FMT-TOML-04")
            continue
        if assignment and not heading \
                and first.isalpha() and len(first) >= 8:
            ids.add("FMT-TOML-04")
            continue
        if _label_of(name):
            if _value_shape(first):
                ids.add("FMT-TOML-04")
            continue
        if assignment:
            if first_strong or mixed or (
                    _value_shape(first) and not (
                        first.isalpha() and first.istitle())) or (
                    len(tokens) >= 2 and all(
                        t.isalpha() and t.islower()
                        for t in tokens)):
                ids.add("FMT-TOML-04")
            continue
        if first_strong or (single and _value_shape(first)) \
                or (len(tokens) >= 2 and all(
                    t.isalpha() and t.islower()
                    for t in tokens)):
            ids.add("FMT-TOML-04")
    return ids


def _scan_template(name, raw):
    """Return sorted rule IDs rejecting this template file."""
    ids = set()
    if "/" in name or "\\" in name or name in (".", "..") \
            or name not in _REGISTRY:
        ids.add("REG-01")
        if _brand_component(name):
            ids.add("LBL-05")
        # Still strong-scan content for matrix accounting.
        try:
            ids |= _strong_ids(raw.decode("utf-8", "replace"))
        except Exception:
            pass
        return sorted(ids & _RULE_IDS)
    if _brand_component(name):
        ids.add("LBL-05")
    if len(raw) > 4096:
        ids.add("FMT-SIZE-01")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return ["FMT-JSON-01"]
    lines = text.splitlines()
    if len(lines) > 100 or any(
        len(line.encode()) > 512 for line in lines
    ):
        ids.add("FMT-SIZE-01")
    ids |= _strong_ids(text)  # raw double-scan (M3)
    if name.endswith(".json"):
        try:
            data = _strict_json(text)
        except Exception:
            ids.add("FMT-JSON-01")
            return sorted(ids & _RULE_IDS)
        if not isinstance(data, dict):
            ids.add("FMT-JSON-02")
        ids |= _json_shape_ids(data)
        ids |= _schema_ids(name, data)
    elif name == "codex-config.toml":
        if '"""' in text or "'''" in text:
            ids.add("FMT-TOML-03")
        bearer = 0
        for line in lines:
            if line.strip().startswith("#"):
                pinned = line.strip().lstrip("# ").strip() == 'bearer_token_env_var = "OCTOPUS_CODEX_AGENT_KEY"'
                bearer += pinned
                ids |= _comment_ids(line.strip(), pinned)
        if bearer > 1:
            ids.add("FMT-TOML-04")
        if _tomllib is None:
            ids.add("FMT-TOML-01")
        else:
            try:
                data = _tomllib.loads(text)
            except Exception:
                ids.add("FMT-TOML-01")
                data = {}
            if set(data) != {"mcp_servers"}:
                ids.add("FMT-TOML-02")
            servers = _as_dict(data.get("mcp_servers"), ids,
                               "FMT-TOML-02")
            if set(servers) != {"octopus"}:
                ids.add("FMT-TOML-02")
            srv = _as_dict(servers.get("octopus"), ids,
                           "FMT-TOML-02")
            if set(srv) != {"url", "auth"}:
                ids.add("FMT-TOML-02")
            if srv.get("url") != _REMOTE_URL:
                ids.add("REG-02")
            ids |= _url_ids(str(srv.get("url", "")),
                            {"octopus.example.com"})
            if srv.get("auth") != "oauth":
                ids.add("FMT-ID-05")
            for k, v in srv.items():
                if not isinstance(v, str):
                    ids.add("FMT-TOML-04")
                ids |= _parsed_string_ids(k, v)
            # Quoted-key second layer: parsed keys may still
            # carry literal \u/\U sequences.
            for table in (servers, srv):
                for k, v in table.items():
                    view = _second_layer(str(k))
                    if view != str(k) and _label_of(view) \
                            and isinstance(v, str) \
                            and v != "" and not _is_placeholder(
                                _clean_value(v)) \
                            and not _pwd_path_legal(
                                view, _clean_value(v)):
                        ids.add("LBL-04")
    elif name.endswith(".env.example"):
        assignments = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                ids |= _comment_ids(stripped)
            else:
                assignments.append(stripped)
        if assignments != ["RUNWAYML_API_SECRET="]:
            ids.add("REG-02")
            for line in assignments:
                m = re.match(r"^([^=:\s]+)\s*[:=]\s*(.*)$", line)
                if m:
                    if not _ENV_NAME_RE.fullmatch(m.group(1)):
                        ids.add("FMT-ID-02")
                    if _label_of(m.group(1)) and not _is_placeholder(
                        m.group(2).strip().strip("\"'")
                    ):
                        ids.add("LBL-04")
                    ids |= _env_value_ids(m.group(2).strip())
    return sorted(ids & _RULE_IDS)


def _assert_template_ok(name, raw):
    ids = _scan_template(name, raw)
    assert not ids, f"{name}: rejected {ids} (value not echoed)"


def _scan_registry_dir(root):
    """Registry + LNK checks over a template directory."""
    ids = set()
    root = Path(root)
    try:
        root_stat = root.lstat()
    except OSError:
        return ["REG-01"]
    if _stat.S_ISLNK(root_stat.st_mode):
        return ["LNK-01"]
    if not _stat.S_ISDIR(root_stat.st_mode):
        return ["REG-01"]
    names = set()
    total = 0
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return ["REG-01"]
    for entry in entries:
        names.add(entry.name)
        try:
            st = entry.lstat()
        except OSError:
            ids.add("LNK-02")
            continue
        if _stat.S_ISLNK(st.st_mode) \
                or not _stat.S_ISREG(st.st_mode):
            ids.add("LNK-01")
            continue
        if st.st_nlink != 1:
            ids.add("LNK-03")
        fd = None
        try:
            flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(entry, flags)
            fst = os.fstat(fd)
            if not _stat.S_ISREG(fst.st_mode) \
                    or (fst.st_dev, fst.st_ino) != (
                        st.st_dev, st.st_ino):
                ids.add("LNK-02")
            raw = os.read(fd, 65536)
        except OSError:
            ids.add("LNK-02")
            continue
        finally:
            if fd is not None:
                os.close(fd)
        total += len(raw)
        ids.update(_scan_template(entry.name, raw))
    if names != set(_REGISTRY):
        ids.add("REG-01")
    if total > 32768:
        ids.add("FMT-SIZE-01")
    return sorted(ids & _RULE_IDS)

def _doc_ids(doc):
    """Docs full text, line by line: STR + prose binding,
    citing FMT-DOC-01 (B-DOC-R46). Pinned URLs/values stay
    legal (matrix proves)."""
    ids = set()
    for line in doc.splitlines():
        line_ids = _prose_ids(line)
        if line_ids:
            ids |= line_ids
            ids.add("FMT-DOC-01")
    return ids


def test_no_midjourney_template_and_doc_states_boundary():
    # Registry exact: 9 templates, no extra runway-* file,
    # format-whitelist scan clean (attempt46).
    assert _scan_registry_dir(TEMPLATES) == []
    runway_files = {
        p.name for p in TEMPLATES.iterdir()
        if "runway" in p.name
    }
    assert runway_files == {
        "runway-mcp.json", "runway-dev-api.env.example",
    }, runway_files
    doc = _read_doc()
    assert _doc_ids(doc) == set(), _doc_ids(doc)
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


# --- Gate matrix (attempt46) ----------------------------------
_SALT = "2976af1e5c46208cc664eab5dd4aa676"
_SEED = _hashlib.sha256(
    (_SALT + ":312-format-holdout-v1").encode()
).hexdigest()


def _mutate(name, old, new):
    raw = (TEMPLATES / name).read_bytes()
    assert old.encode() in raw, (name, old)
    return raw.replace(old.encode(), new.encode(), 1)


def test_format_registry_and_baseline():
    assert _scan_registry_dir(TEMPLATES) == []
    for name in sorted(_REGISTRY):
        assert _scan_template(
            name, (TEMPLATES / name).read_bytes()) == [], name
    # Unknown / nested / extra files: REG-01 default-deny.
    for name in ("runway-extra.json", "extra.yaml",
                 "sub/runway-mcp.json", "../runway-mcp.json",
                 "midjourney.json", "mj.json"):
        assert "REG-01" in _scan_template(name, b"{}"), name
    assert "LBL-05" in _scan_template("midjourney.json", b"{}")
    # Size caps.
    assert "FMT-SIZE-01" in _scan_template(
        "runway-mcp.json", b" " * 4097)
    assert "FMT-SIZE-01" in _scan_template(
        "runway-mcp.json", b"x" * 513)


def test_format_schema_mutations_blocked():
    cases = [
        # JSON strictness / key-set exactness.
        ("runway-mcp.json", b'{"mcpServers":{"runway":'
         b'{"type":"http","type":"http",'
         b'"url":"https://mcp.runwayml.com/mcp"}}}'),
        ("runway-mcp.json", b'{"mcpServers":{"runway":'
         b'{"type":"http","url":NaN}}}'),
        ("runway-mcp.json", _mutate(
            "runway-mcp.json", '"type": "http"',
            '"type": "http", "headers": {}')),
        ("runway-mcp.json", _mutate(
            "runway-mcp.json", "mcp.runwayml.com",
            "evil.example.com")),
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "octopus.example.com",
            "user@octopus.example.com")),
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "/mcp", "/mcp?sig=abc12345")),
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "/mcp", "/mcp#frag")),
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "https://",
            "https://octopus.example.com:8443/").replace(
                b"octopus.example.com/mcp", b"mcp")),
        ("grok-bot-connector.json", _mutate(
            "grok-bot-connector.json", '"http_headers": {}',
            '"http_headers": {"X-Test": "v"}')),
        ("grok-bot-connector.json", _mutate(
            "grok-bot-connector.json",
            '"oauth_client_secret": ""',
            '"oauth_client_secret": "hunter2x"')),
        ("grok-connector.json", _mutate(
            "grok-connector.json", '"name": "Octopus"',
            '"name": "Other"')),
        ("cursor-mcp-local.json", _mutate(
            "cursor-mcp-local.json", '"command": "python3"',
            '"command": "python3; rm"')),
        ("cursor-mcp-local.json", _mutate(
            "cursor-mcp-local.json", "fleet-kit/mcp_server.py",
            "../mcp_server.py")),
        ("gemini-settings.json", _mutate(
            "gemini-settings.json", "$OCTOPUS_GEMINI_KEY",
            "literalvalue123")),
        ("gemini-settings.json", _mutate(
            "gemini-settings.json", "FLEET_AGENT_ID",
            "FLEET_AGENT_ID_" + "X" * 60)),
        ("codex-config.toml", _mutate(
            "codex-config.toml", 'auth = "oauth"',
            'auth = "oauth"\nextra = "x"')),
        ("codex-config.toml", _mutate(
            "codex-config.toml", 'url = ',
            'url = """x"""\n# url = ')),
        ("codex-config.toml", (TEMPLATES / "codex-config.toml")
         .read_bytes() + b'# api_key = "hunter2x"\n'),
        ("runway-dev-api.env.example",
         (TEMPLATES / "runway-dev-api.env.example").read_bytes()
         + b"OTHER_SECRET=hunter2x\n"),
        ("runway-dev-api.env.example", _mutate(
            "runway-dev-api.env.example",
            "RUNWAYML_API_SECRET=", "RUNWAYML_API_SECRET=hunter2x")),
    ]
    for name, raw in cases:
        ids = _scan_template(name, raw)
        assert ids, (name, raw[:80])
        assert set(ids) <= _RULE_IDS, ids


def test_strong_form_matrix():
    blocked = [
        "sk-abcdefgh", '"sk-abcdefgh"', "x sk-abcdefgh",
        "k=sk-abcdefgh", "(sk-abcdefgh)", "sk-ant-abcdefgh",
        "ghp_abcdefgh", "github_pat_abcdefgh",
        "xoxb-abcdefgh", "AKIA" + "A" * 16,
        "xAKIA" + "A" * 16 + "Z", "AIza" + "A" * 35,
        "AIza" + "A" * 36,
        "eyJabcdefghij.abcdefghij.abcdefghij",
        "-----BEGIN RSA PRIVATE KEY-----",
        "Bearer Abc12345", "Bearer hunter2",
        "Basic abcdefghijkl", "https://user:pass@host.example/",
        "sshpass -p hunter2 host",
        "a" * 31 + "1",  # 32 hex/digit STR-09
        "0123456789abcdef" * 2,
        "0123456789ABCDEF" * 4,
        "password: hunter2", "password: Abc123",
        "password: abcdefghijkl", "密码: hunter2",
        "token: a-bc", "api_key = hunter2x",
        "%73%6b%2dabcdefgh",  # percent sk-
        "bWlkam91cm5leQ==",  # base64 midjourney STR-08
    ]
    for text in blocked:
        ids = _prose_ids(text)
        assert ids, text
        assert set(ids) <= _RULE_IDS
    legal = [
        "sk-abcdefg", "sk-ant-abcdefg", "task-abcdefgh",
        "x_sk-abcdefgh", "x-sk-abcdefgh",
        "AKIA" + "G" * 15, "AIza" + "G" * 34,
        "a" * 31, "password: required", "token: configured",
        "Basic authentication", "Basic Authentication.",
        "Basic authorization", "Bearer <redacted>",
        "password: a1", "password: ab1", "password: Abc",
        "password: a-b", "password: abcdefghijk",
        "collective access title mineral descriptive words",
        "50% of credits", "ordinary prose about towers",
    ]
    for text in legal:
        assert _prose_ids(text) == set(), (text, _prose_ids(text))
    # Boundary pairs M4'.
    assert _prose_ids("password: ab12")
    assert _prose_ids("password: Abcd")
    assert _prose_ids("password: hunter2.")
    assert _prose_ids("password: " + "A" * 12)
    assert not _prose_ids("password: " + "A" * 11)


def test_escape_matrix_templates():
    # JSON value \u escape spelling vendor prefix.
    raw = _mutate("grok-connector.json", "Fill-in sheet",
                  "\\u0073k-abcdefgh")
    assert "STR-01" in _scan_template("grok-connector.json", raw)
    # JSON key escape label bound literal (unknown key too).
    raw = _mutate("cursor-mcp-remote.json", '"url"',
                  '"\\u0061pi_key": "hunter2x", "url"')
    ids = _scan_template("cursor-mcp-remote.json", raw)
    assert "LBL-04" in ids, ids
    # Double-layer JSON: parsed still \u sequence.
    raw = _mutate("grok-connector.json", "Fill-in sheet",
                  "\\\\u0073k-abcdefgh")
    assert "STR-01" in _scan_template("grok-connector.json", raw)
    # TOML double-layer \U value + quoted key label.
    raw = _mutate("codex-config.toml", 'auth = "oauth"',
                  'auth = "\\\\U00000073k-abcdefgh"')
    assert "STR-01" in _scan_template("codex-config.toml", raw)
    raw = (TEMPLATES / "codex-config.toml").read_bytes().replace(
        b'auth = "oauth"',
        b'"\\\\U00000061pi_key" = "hunter2x"\nauth = "oauth"')
    ids = _scan_template("codex-config.toml", raw)
    assert "LBL-04" in ids, ids
    # Illegal \U codepoint literal: no STR from sequence itself
    # (schema still rejects the changed auth value).
    ids = _prose_ids("word \\U00110000 ordinary")
    assert "STR-01" not in ids
    # Escaped ordinary word合钉值放行: Octopus via \u.
    raw = _mutate("grok-connector.json", '"name": "Octopus"',
                  '"name": "\\u004fctopus"')
    assert _scan_template("grok-connector.json", raw) == []


def test_attempt45_dissolution():
    # Descriptive/collective/access/title/mineral words: as
    # unknown schema keys REG-02, as prose legal, exact label
    # binding still blocks. No semantic rule decides.
    words = ["militia", "entourage", "cohort", "melamed",
             "iris", "parking", "watchtower", "heulandite",
             "bothy", "museum", "union", "shrinegarden"]
    for word in words:
        raw = _mutate("cursor-mcp-remote.json", '"url"',
                      f'"{word}": "x", "url"')
        assert "REG-02" in _scan_template(
            "cursor-mcp-remote.json", raw), word
        assert _prose_ids(f"the {word} is described") == set()
    assert "LBL-04" in _prose_ids("api_key: hunter2x")


def test_delete_table_regression():
    source = Path(__file__).read_text(encoding="utf-8")
    for gone in ("_SEMANTIC" + "_BLOB", "_ATTESTED" + "_BLOB",
                 "_DESCRIPTIVE" + "_LEXICON",
                 "_credential" + "_key",
                 "derive_semantic" + "_lexicon"):
        assert gone not in source, gone
    assert not (Path(__file__).parent
                / ("derive_semantic" + "_lexicon.py")).exists()
    assert _scan_registry_dir(TEMPLATES) == []


def test_link_checks(tmp_path=None):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for name in _REGISTRY:
            (root / name).write_bytes(
                (TEMPLATES / name).read_bytes())
        assert _scan_registry_dir(root) == []
        target = root / "runway-mcp.json"
        saved = target.read_bytes()
        target.unlink()
        target.symlink_to(TEMPLATES / "runway-mcp.json")
        assert "LNK-01" in _scan_registry_dir(root)
        target.unlink()
        target.write_bytes(saved)
        extra = root / "extra.json"
        extra.write_bytes(b"{}")
        assert "REG-01" in _scan_registry_dir(root)


def test_salt_holdout_format_families():
    # SALT rotates per fix list; current 2976af1e...
    # (7886807129 attempt52 FAIL); old seed retired.
    assert _SEED == (
        "5bcc6e169a3eecaada17d078d9de63654d6518c815deb6f7"
        "858283a2f6e3ba67")
    rng = _random.Random(int(_SEED[:16], 16))
    blocked = legal = 0
    failures = []

    def expect(text, should_block, family):
        nonlocal blocked, legal
        ids = _prose_ids(text)
        if should_block:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    # F1 prefix boundary / token start / case对照.
    for prefix in ("sk-", "sk-ant-", "ghp_", "xoxb-"):
        for n, should in ((7, False), (8, True), (12, True)):
            suffix = "".join(rng.choice(letters)
                             for _ in range(n))
            expect(prefix + suffix, should, "F1")
        expect("x" + prefix + "abcdefgh", False, "F1-start")
        expect('"' + prefix + "abcdefgh" + '"', True, "F1-start")
    expect("SK-abcdefgh", False, "F1-case")
    expect("Sk-abcdefgh", False, "F1-case")
    # F2 exact length.
    for n, should in ((15, False), (16, True), (17, True)):
        expect("AKIA" + "G" * n, should, "F2")
    for n, should in ((34, False), (35, True), (36, True)):
        expect("AIza" + "G" * n, should, "F2")
    # F3 escapes / percent / illegal literal.
    expect("%73%6b%2dabcdefgh", True, "F3-percent")
    expect("ordinary \\U00110000 word", False, "F3-illegal")
    expect("ordinary \\u12 word", False, "F3-short")
    # F4 short token boundaries + unicode对照.
    for token, should in (("ab1", False), ("ab12", True),
                          ("Abc", False), ("Abcd", True),
                          ("a-b", False), ("a-bc", True),
                          ("a" * 11, False), ("a" * 12, True),
                          ("A" * 11, False), ("A" * 12, True),
                          ("hunter2.", True),
                          ("caféword", False)):
        expect("password: " + token, should, "F4")
    # F5 binding / exceptions / placeholder.
    for text, should in (
            ("api_key: hunter2x", True),
            ("secret: <redacted>", False),
            ("Bearer <redacted>", False),
            ("Basic authentication", False),
            ("Basic abcdefghijkl", True),
            ("token: configured", False)):
        expect(text, should, "F5")
    # F6 format boundary via templates.
    template_cases = [
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "/mcp", "/mcp?x=1"), True),
        ("gemini-settings.json", _mutate(
            "gemini-settings.json", "$OCTOPUS_GEMINI_KEY",
            "literal123"), True),
        ("runway-mcp.json",
         (TEMPLATES / "runway-mcp.json").read_bytes(), False),
    ]
    for name, raw, should in template_cases:
        ids = _scan_template(name, raw)
        if should:
            blocked += 1
            if not ids:
                failures.append(("F6", name))
        else:
            legal += 1
            if ids:
                failures.append(("F6", name, ids))
    # F7 legal baseline.
    for name in sorted(_REGISTRY):
        legal += 1
        if _scan_template(name, (TEMPLATES / name).read_bytes()):
            failures.append(("F7", name))
    assert not failures, failures
    # Extra generated dimension: suffix length sweep.
    for n in range(0, 16):
        expect("sk-" + "g" * n, n >= 8, "F1-sweep")
        expect("password: " + "g" * n, n >= 12, "F4-sweep")
    assert not failures, failures
    expect("Bearer Abc12345", True, "F5-extra")
    expect("api_key: hunter2x", True, "F5-extra")
    assert blocked >= 40 and legal >= 40, (blocked, legal)


def test_perf_and_invariants():
    started = _time.monotonic()
    for _ in range(20):
        assert _scan_registry_dir(TEMPLATES) == []
    assert _time.monotonic() - started < 20
    # Worst-case-ish full file double-layer escapes.
    raw = _mutate("grok-connector.json", "Fill-in sheet",
                  "\\\\u0061" * 300)
    started = _time.monotonic()
    ids = _scan_template("grok-connector.json", raw)
    assert _time.monotonic() - started < 5
    assert set(ids) <= _RULE_IDS


# --- attempt47 matrix (B-TEST-R46) ----------------------------
def test_attempt47_matrix_counts_and_ids():
    import base64 as _b64
    blocked = [
        # B-LBL-R46
        "the password: hunter2", "note: password: hunter2",
        "the api_key = hunter2x", "the Authorization: hunter2x",
        "apisecret: hunter2x", 'password: "hunter2x"',
        "password: 'hunter2x'", 'password="hunter2x"',
        'Bearer "Abc12345"', "'api_key' = hunter2x",
        "password: abcdefghijkl)", "password: (abcdefghijkl)",
        "password：hunter2x", "密码：hunter2",
        "password＝hunter2x", "api%5fkey: hunter2x",
        "api&#95;key: hunter2x", "api\u200bkey: hunter2x",
        "--password hunter2x", "--api-key hunter2x",
        "--api-key=hunter2x",
        "https://x.example/?sig=hunter2x",
        "https://x.example/?key=hunter2x",
        "https://x.example/?code=hunter2x",
        "https://x.example/?token=hunter2x",
        "<api_key: hunter2x>", "<midjourney key>",
        # B-STR04/01/07-R46
        "bearer Abc12345", "BEARER Abc12345", "basic Abc12345",
        "BASIC abcdefghijkl", "Bearer\u00a0Abc12345",
        "HTTPS://user:pass@host.example/",
        "sk-proj-abcdefg", "sk-proj-abcdefgh",
        "https://example.com/Ab3dF6hJ9kMn4pQ7sT2vWx5yZ8aB1cDe",
        # B-ENC-R46
        _b64.b64encode(b"\xffsk-abcdefgh").decode(),
        _b64.b64encode(b"sk-\xffabcdefgh").decode(),
        _b64.b64encode(b"sk-abcdefgh").decode().rstrip("="),
        _b64.b64encode(b"sk-abcdefgh").decode()[:8] + " "
        + _b64.b64encode(b"sk-abcdefgh").decode()[8:],
        _b64.b64encode(b"midjourney").decode()[:6] + "\n"
        + _b64.b64encode(b"midjourney").decode()[6:],
        " ".join(["QUJD"] * 70) + " "
        + _b64.b64encode(b"sk-abcdefgh").decode(),
    ]
    legal = [
        "password: required", "api_key: $API_KEY",
        "Bearer <redacted>", "Basic authentication",
        "basic authentication", "BASIC AUTHENTICATION",
        "Authorization: Bearer <key>",
        "the password is required", "token: configured",
        "https://help.runwayml.com/hc/en-us/articles/"
        "51931843164691-Connecting-to-Runway-MCP",
        "https://mcp.runwayml.com/mcp",
    ]
    id_counts = {}
    for text in blocked:
        ids = _prose_ids(text)
        assert ids, text
        assert set(ids) <= _RULE_IDS, ids
        for rule in ids:
            id_counts[rule] = id_counts.get(rule, 0) + 1
    for text in legal:
        assert _prose_ids(text) == set(), text
    # Two-column counts + ID distribution (gate (1)).
    assert len(blocked) >= 40 and len(legal) >= 10
    assert id_counts.get("LBL-04", 0) >= 20, id_counts
    assert id_counts.get("STR-04", 0) >= 5, id_counts
    assert id_counts.get("STR-08", 0) >= 5, id_counts
    # Comment assignment family + legal header line.
    for text in ("# foo = hunter2x", "# foo: hunter2x",
                 "# x = hunter2", "# note = hunter2x",
                 '# bearer_token_env_var = "MY_OWN_KEY"',
                 "# 'api_key' = hunter2x", "# foo：hunter2x",
                 "# \\u0073k-abcdefgh",
                 "# \\U00000073k-abcdefgh",
                 "# \\u0061pi_key: hunter2"):
        assert _comment_ids(text), text
    assert _comment_ids(
        "# X-Runway-Version: 2024-11-06 header (see docs)"
    ) == set()
    assert _comment_ids(
        '# bearer_token_env_var = "OCTOPUS_CODEX_AGENT_KEY"',
        pinned_bearer=True) == set()
    # _comment inner binding (template mutation).
    raw = _mutate("grok-connector.json", "Fill-in sheet",
                  "password: hunter2x")
    assert "LBL-04" in _scan_template("grok-connector.json", raw)
    # Docs: pinned doc legal, appended+pin-synced mutation
    # still rejected by scan (B-DOC-R46).
    assert _doc_ids(_read_doc()) == set()
    mutated = _read_doc() + (
        "\nnote sk-abcdefgh and password: hunter2x\n")
    assert "FMT-DOC-01" in _doc_ids(mutated)
    # Placeholder grammar boundaries (B-FMT-R46).
    for args in (["<a\nb>"], ["<a\tb>"], ["<a\x01b>"],
                 ["<>"], ["< >"]):
        assert "FMT-ARG-02" in _args_ids(args), args
    assert "FMT-ENV-01" in _env_value_ids("<>")
    assert _args_ids(["<repo>/fleet-kit/mcp_server.py"]) == set()
    # Args placeholder hiding strong form / brand.
    assert _args_ids(["<sk-abcdefgh>/x"])
    assert "LBL-05" in _args_ids(["<midjourney key>/x"])
    # Identifier hiding value: pure hex / high entropy name.
    assert "STR-09" in _strong_ids("0123456789abcdef" * 2)
    assert "STR-07" in _strong_ids(
        "Ab3dF6hJ9kMn4pQ7sT2vWx5yZ8aB1cDe")


def test_attempt47_container_crash_matrix():
    import json as _json
    cases = [
        ("runway-mcp.json", b'{"mcpServers":[{"runway":{}}]}'),
        ("runway-mcp.json", b'{"mcpServers":"x"}'),
        ("runway-mcp.json", b'{"mcpServers":42}'),
        ("runway-mcp.json", b'{"mcpServers":true}'),
        ("runway-mcp.json", b'{"mcpServers":{"runway":"x"}}'),
        ("runway-mcp.json", b'{"mcpServers":{"runway":[]}}'),
        ("runway-mcp.json", b'{"mcpServers":{"runway":42}}'),
        ("runway-mcp.json", b'{"mcpServers":{"runway":true}}'),
        ("codex-config.toml", b'mcp_servers = "x"\n'),
        ("codex-config.toml", b'mcp_servers = []\n'),
        ("codex-config.toml", b'[mcp_servers]\noctopus = "x"\n'),
        ("codex-config.toml", b'[mcp_servers]\noctopus = []\n'),
    ]
    for env in (["FLEET_HUB_URL"],
                [{"name": "FLEET_HUB_URL", "value": "x"}],
                "x", 42, True):
        cases.append(("cursor-mcp-local.json", _json.dumps({
            "mcpServers": {"octopus": {
                "command": "python3",
                "args": ["<x>/fleet-kit/mcp_server.py"],
                "env": env}}}).encode()))
    for name, raw in cases:
        ids = _scan_template(name, raw)  # must not crash
        assert ids, (name, raw[:60])
        assert set(ids) <= _RULE_IDS, ids
    # Registry root is a file / missing: REG-01, no crash.
    assert _scan_registry_dir(MCP_TEMPLATE) == ["REG-01"]
    assert _scan_registry_dir(TEMPLATES / "nope") == ["REG-01"]


def test_attempt47_link_and_perf():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for name in _REGISTRY:
            (root / name).write_bytes(
                (TEMPLATES / name).read_bytes())
        assert _scan_registry_dir(root) == []
        # Hard link inside registry.
        target = root / "runway-mcp.json"
        saved = target.read_bytes()
        target.unlink()
        os.link(root / "cursor-mcp-remote.json", target)
        assert "LNK-03" in _scan_registry_dir(root)
        target.unlink()
        target.write_bytes(saved)
        assert _scan_registry_dir(root) == []
    # Root itself a symlink.
    with tempfile.TemporaryDirectory() as td:
        link = Path(td) / "linkdir"
        link.symlink_to(TEMPLATES, target_is_directory=True)
        assert "LNK-01" in _scan_registry_dir(link)
    # Long args worst case stays bounded.
    started = _time.monotonic()
    for _ in range(200):
        _args_ids(["<repo>/fleet-kit/mcp_server.py"] * 8)
        _prose_ids("word " * 100 + "password: hunter2x")
    assert _time.monotonic() - started < 10


def test_attempt45_dissolution_families():
    # attempt45 counts by family (336 escape / 27 false-block
    # / 69 regression) dissolved under format whitelist:
    # descriptive words are prose-legal, unknown schema keys
    # REG-02, exact-label binding still blocks.
    families = {
        "collective-196": ["militia", "entourage", "cohort",
                           "assembly", "delegation"],
        "access-116": ["parking", "turnstile", "entry"],
        "title-16": ["melamed", "rebbe", "shadchan"],
        "biometric-6": ["iris", "face", "thumb"],
        "watchtower-2": ["watchtower", "patrol"],
        "mineral-15": ["heulandite", "grossular", "pyrope"],
        "descarch-12": ["cloudtower", "mountaintower"],
        "regression-69": ["bothy", "museum", "union",
                          "shrinegarden", "garden"],
    }
    for family, words in families.items():
        for word in words:
            assert _prose_ids(
                f"the {word} is described") == set(), (
                family, word)
            raw = _mutate("cursor-mcp-remote.json", '"url"',
                          f'"{word}": "x", "url"')
            assert "REG-02" in _scan_template(
                "cursor-mcp-remote.json", raw), (family, word)
    assert "LBL-04" in _prose_ids("api_key: hunter2x")


def test_attempt47_holdout_dimensions():
    # Seed-driven dimension sampling (new SALT seed
    # from fix list 7884190433). Dedupe: each (text, verdict)
    # counted once, sweep/named pairs not double counted.
    rng = _random.Random(int(_SEED[:16], 16))
    seen = set()
    blocked = legal = 0
    failures = []

    def expect(text, should, family):
        nonlocal blocked, legal
        key = (text, should)
        if key in seen:
            return
        seen.add(key)
        ids = _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    # F1: every prefix in the closed set (13 after
    # sk-proj- removal; sk-proj- itself blocks via sk-).
    for prefix in _PREFIXES:
        for n, should in ((7, False), (8, True)):
            suffix = "".join(rng.choice(letters)
                             for _ in range(n))
            expect(prefix + suffix, should, "F1")
    expect("sk-proj-abcdefg", True, "F1-proj")
    # F3: escape families single/double/mixed/percent-2.
    expect("\\u0073k-abcdefgh", True, "F3-u")
    expect("\\U00000073k-abcdefgh", True, "F3-U")
    expect("\\\\u0073k-abcdefgh", True, "F3-double")
    expect("%2573%256b%252dabcdefgh", True, "F3-pct2")
    expect("api%255fkey: hunter2x", True, "F3-pct2-lbl")
    # F5: binding families CN/query/CLI/header/env-shape.
    for text in ("密码: hunter2", "密钥=hunter2x",
                 "https://x.example/?sig=hunter2x",
                 "--token hunter2x", "--api-key=hunter2x",
                 "Authorization: hunter2x",
                 "FLEET_AGENT_API_KEY=hunter2x"):
        expect(text, True, "F5")
    # F6: format families via templates.
    template_cases = [
        ("gemini-settings.json", _mutate(
            "gemini-settings.json", "FLEET_AGENT_ID",
            "FLEET_AGENT_ID_" + "X" * 60), True),
        ("cursor-mcp-remote.json", _mutate(
            "cursor-mcp-remote.json", "octopus.example.com",
            "user@octopus.example.com"), True),
        ("codex-config.toml",
         (TEMPLATES / "codex-config.toml").read_bytes()
         + b"# foo = hunter2x\n", True),
        ("runway-mcp.json",
         (TEMPLATES / "runway-mcp.json").read_bytes(), False),
    ]
    for name, raw, should in template_cases:
        ids = _scan_template(name, raw)
        if should:
            blocked += 1
            if not ids:
                failures.append(("F6", name))
        else:
            legal += 1
            if ids:
                failures.append(("F6", name, ids))
    # Seed-driven separator/start/charset sampling.
    for sep in (": ", "=", "：", " is ", "＝"):
        token = "".join(rng.choice(letters)
                        for _ in range(7)) + rng.choice(
                        "0123456789")
        expect("password" + sep + token, True, "F5-sep")
    for start in ("", "the ", "note: ", "(see) "):
        expect(start + "password: hunter2x", True, "F5-start")
    for text in ("bearer Abc12345", "BEARER Abc12345",
                 "sk-proj-abcdefgh", "apisecret: hunter2x",
                 "<api_key: hunter2x>"):
        expect(text, True, "F5-extra")
    for text in ("password: required", "token: configured",
                 "Basic authentication", "Bearer <redacted>"):
        expect(text, False, "F7")
    assert not failures, failures
    assert blocked >= 40 and legal >= 5, (blocked, legal)


# --- attempt48 matrix (B-TEST-R47) ----------------------------
def test_attempt48_matrix_counts_and_ids():
    blocked = [
        # B-LBL-R47 binding siblings.
        "password: `hunter2x`", "`api_key`: hunter2x",
        "password -> hunter2", "password => hunter2",
        "password \u2192 hunter2", "password - hunter2",
        "password \u2014 hunter2x", "api/key: hunter2x",
        "\u5bc6 \u7801: hunter2", "\u5bc6\u7801 hunter2",
        "?a=1;sig=hunter2x", ";key=hunter2x",
        "password: abc-defgh", "password: -hunter2x",
        # B-STR04-R47 Bearer separator / camel glue.
        "Bearer: Abc12345", "Bearer:Abc12345",
        "Bearer=Abc12345", "authBearer Abc12345",
        "BearerAbc12345", "BasicAbcdefghijkl",
        "Bearer12345678", "bearer: Abc12345",
        # B-STR05/06-R47 scheme family / case.
        "ftp://user:pass@host.example/",
        "ws://user:pass@host.example/",
        "wss://user:pass@host.example/",
        "FTP://user:pass@host.example/",
        "SSHPASS -p hunter2 host",
        "SshPass --password hunter2",
        # B-STR02-R47 JWT segment bounds / padding / 4-seg.
        "abc12345.def12345.ghi12345",
        "eyJabcdefghij==.abcdefghij.abcdefghij",
        "aB3dF6hJ9k.mN4pQ7sT2v.wX5yZ8aB1c.dE4fG7hJ0k",
        # B-SEG-R47 segmented hex / entropy.
        "123e4567-e89b-12d3-a456-426614174000",
        "deadbeef_deadbeef_deadbeef_deadbeef",
        "aB3dF6hJ9k.mN4pQ7sT2v.wX5yZ8aB1c",
        "01234567-89abcdef-01234567-89abcdef",
    ]
    legal = [
        "password: required", "api_key: $API_KEY",
        "Bearer <redacted>", "Basic authentication",
        # B-FB-R47 placeholder + symbol-position family.
        "Bearer ${OCTOPUS_KEY}", "Bearer${OCTOPUS_KEY}",
        "password: required-", "password: abcdefgh-",
        "password: -abcdefgh", "password: abcdefghijkl_",
        "password: _abcdefghijkl", "password - required",
        "BearerToken", "BasicAuthentication", "bearers",
        # Segmented legal baseline: version/date/slug.
        "version 2024-11-06", "2024-11-06", "v1.2.3",
        "runway-mcp-template-version-one",
        "the-quick-brown-fox-jumps-over",
        "image-generation-template-config",
        "abc1234.def12345.ghi12345",
        "password authentication",
        "api/key rotation: weekly",
    ]
    id_counts = {}
    for text in blocked:
        ids = _prose_ids(text)
        assert ids, text
        assert set(ids) <= _RULE_IDS, ids
        for rule in ids:
            id_counts[rule] = id_counts.get(rule, 0) + 1
    for text in legal:
        assert _prose_ids(text) == set(), (text, _prose_ids(text))
    assert len(blocked) >= 30 and len(legal) >= 20
    assert id_counts.get("LBL-04", 0) >= 10, id_counts
    assert id_counts.get("STR-04", 0) >= 5, id_counts
    assert id_counts.get("STR-05", 0) >= 4, id_counts
    # B-CMT-R47 comment multi-word assignment + header
    # exemption + prose heading baseline.
    for text in ("# foo: hunter2 extra words",
                 "# note: hunter2x locally",
                 "# foo = hunter2x bar baz",
                 "# X-Foo: hunter2x bar"):
        assert "FMT-TOML-04" in _comment_ids(text), text
    assert _comment_ids(
        "# X-Runway-Version: 2024-11-06 header (see docs)"
    ) == set()
    assert _comment_ids(
        "# Preferred: OAuth. After adding the server, run:"
    ) == set()
    # B-FMT-R47 URL empty segment.
    host = {"octopus.example.com"}
    assert "FMT-URL-07" in _url_ids(
        "https://octopus.example.com//mcp", host)
    assert "FMT-URL-07" in _url_ids(
        "https://octopus.example.com/mcp/", host)
    assert _url_ids(
        "https://octopus.example.com/mcp", host) == set()
    raw = _mutate("cursor-mcp-remote.json", "/mcp", "//mcp")
    assert "FMT-URL-07" in _scan_template(
        "cursor-mcp-remote.json", raw)
    # Design-clause families (design written, code now
    # follows): ${} placeholder in env grammar, tail
    # punctuation strip, internal-symbol branch.
    assert _env_value_ids("${OCTOPUS_KEY}") == set()
    assert _prose_ids("password: hunter2.")
    assert _prose_ids("password: required.") == set()
    # Segmented-fold worst case stays bounded (gate (4)).
    started = _time.monotonic()
    for _ in range(200):
        _prose_ids("-".join(["aB3dF6hJ"] * 40))
        _prose_ids("word " * 100 + "password: hunter2x")
    assert _time.monotonic() - started < 10


def test_attempt48_holdout_dimensions():
    # New SALT holdout: every attempt47 escape family is a
    # generation dimension; seed drives separator / wrap /
    # glue / scheme / segment sampling; dedupe single
    # count per (text, verdict).
    rng = _random.Random(int(_SEED[:16], 16))
    seen = set()
    blocked = legal = 0
    failures = []

    def expect(text, should, family):
        nonlocal blocked, legal
        key = (text, should)
        if key in seen:
            return
        seen.add(key)
        ids = _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    token = lambda: "".join(
        rng.choice(letters) for _ in range(7)) + rng.choice(
        "0123456789")
    # Binding: separator x wrap x glue sampling.
    for sep in (": ", "=", " -> ", " => ", " - ", "："):
        expect("password" + sep + token(), True, "H-LBL-sep")
    for wrap in ("`", "'", '"'):
        expect(f"password: {wrap}{token()}{wrap}",
               True, "H-LBL-wrap")
        expect(f"{wrap}api_key{wrap}: {token()}",
               True, "H-LBL-wrap-label")
    for glue in ("_", "-", ".", "/", " "):
        expect(f"api{glue}key: {token()}", True, "H-LBL-glue")
    expect("\u5bc6 \u7801: " + token(), True, "H-LBL-cn")
    expect("?a=1;sig=" + token(), True, "H-LBL-query")
    # Bearer separator / glue sampling.
    for sep in (" ", ": ", ":", "=", ""):
        expect("Bearer" + sep + "Abc12345", True, "H-STR04")
    expect("authBearer Abc12345", True, "H-STR04-camel")
    # Userinfo scheme sampling.
    for scheme in ("ftp", "ws", "wss", "http", "https",
                   "FTP", "git+ssh"):
        expect(f"{scheme}://user:pass@host.example/",
               True, "H-STR05")
    # JWT segment bounds + segmented forms.
    expect("abc12345.def12345.ghi12345", True, "H-STR02")
    expect("eyJabcdefghij==.abcdefghij.abcdefghij",
           True, "H-STR02-pad")
    for sep in ("-", "_", "."):
        expect(sep.join(["deadbeef"] * 4), True, "H-SEG-hex")
        expect(sep.join(
            ["aB3dF6hJ9k", "mN4pQ7sT2v", "wX5yZ8aB1c"]),
            True, "H-SEG-ent")
    expect("SSHPASS -p hunter2 host", True, "H-STR06")
    # Legal families: placeholder / symbol position /
    # segmented baseline / weak-separator prose.
    for text in ("Bearer ${OCTOPUS_KEY}",
                 "password: required-",
                 "password: -abcdefgh",
                 "password: abcdefghijkl_",
                 "password - required",
                 "version 2024-11-06",
                 "runway-mcp-template-version-one",
                 "password: required",
                 "Basic authentication",
                 "Bearer <redacted>"):
        expect(text, False, "H-legal")
    # Comment + URL families via their entry points.
    for text in ("# foo: hunter2 extra words",
                 "# note: hunter2x locally"):
        blocked += 1
        if "FMT-TOML-04" not in _comment_ids(text):
            failures.append(("H-CMT", text))
    legal += 1
    if _comment_ids(
            "# X-Runway-Version: 2024-11-06 header (see docs)"):
        failures.append(("H-CMT-legal", "header"))
    blocked += 1
    if "FMT-URL-07" not in _url_ids(
            "https://octopus.example.com//mcp",
            {"octopus.example.com"}):
        failures.append(("H-FMT", "empty-segment"))
    assert not failures, failures
    assert blocked >= 40 and legal >= 10, (blocked, legal)


# --- attempt49 matrix (B-ROOT-R48) ----------------------------
_A49_BLOCKED = [
    # B-LBL-R48 componentised labels / numeric / glue runs.
    "tokenValue=hunter2x", "token_value: hunter2x",
    "TOKEN_VALUE=hunter2x", "secretValue: hunter2x",
    "passwordField=hunter2x", "accessTokenValue: hunter2x",
    "apiKeyValue=hunter2x", '{"tokenValue": "hunter2x"}',
    "password1: hunter2x", "api_key2: hunter2x",
    "token123: hunter2x", "--password1 hunter2x",
    "--token-value hunter2x", "api__key: hunter2x",
    "api--key: hunter2x", "api  key: hunter2x",
    "myPassword: hunter2x", "GITHUB_TOKEN=hunter2x",
    "authorizationHeader: hunter2x",
    # B-SEP-R48 pipe / fragment / runs / wrap layers.
    "password | hunter2x", "api_key|hunter2x",
    "?a=1|sig=hunter2x", "Bearer | Abc12345",
    "#sig=hunter2x",
    "#jwt=eyJabcdefghij.abcdefghij.abcdefghij",
    "密  码: hunter2", "password -hunter2x",
    "password:-> hunter2x", "(password): hunter2x",
    '""password"": hunter2x', "[[password]]: hunter2x",
    # B-STR04-R48 glued asymmetry.
    "bearerAbc12345x", "BEARERAbc12345x",
    "basic12345678", "authbearerAbc12345",
    "Bearerhunter2x", "Bearer_Abc12345",
    "Bearer.AbC12345x", "bearer_abcdefghijkl",
    # B-STR02/05/06-R48.
    "eyJabcdefghij.abc", "eyJabcdefghij.abcdefghij",
    "abcdefghij.abcdefghij==.abcdefghij",
    "abcdefghij==.abcdefghij.abcdefghij",
    "https:///user:pass@h.example/",
    "https:/user:pass@h.example/",
    "https://:pass@h.example/",
    "SSHPASS=hunter2x", "SshPass=hunter2x",
    "export SSHPASS=hunter2x", "env SSHPASS=hunter2x",
    # B-SEG-R48 segmented entropy / separator runs.
    "aB3dF6hJ9kM4pQ7sT2v.mN4pQ7sT2vW5xY8z",
    "deadbeef--deadbeef--deadbeef--deadbeef",
]
_A49_LEGAL = [
    "tokenCount: hunter2x", "tokenType: hunter2x",
    "tokenizer: hunter2x", "monkey: hunter2x",
    "keyboard: hunter2x", "secretary: hunter2x",
    "tokenName: hunter2x", "passwordPolicy: required",
    "the-quick-brown-fox-jumps-over-the-lazy-dog",
    "sphinx-of-black-quartz-judge-my-vow",
    "one-two-three-four-five-six-seven-eight",
    "version 2024-11-06", "v1.2.3",
    # B-FB-R48 placeholder + sentence punctuation.
    "--api-key=${OCTOPUS_KEY}.", "--api-key=<redacted>.",
    "password: ${OCTOPUS_KEY}.", "Bearer ${OCTOPUS_KEY}.",
    "?sig=${OCTOPUS_KEY}.", "SSHPASS=${OCTOPUS_KEY}",
    "password: required", "Basic authentication",
    "BearerToken", "bearer_token_env_var",
]


def test_attempt49_matrix_counts_and_ids():
    id_counts = {}
    for text in _A49_BLOCKED:
        ids = _prose_ids(text)
        assert ids, text
        assert set(ids) <= _RULE_IDS, ids
        for rule in ids:
            id_counts[rule] = id_counts.get(rule, 0) + 1
    for text in _A49_LEGAL:
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
    assert len(_A49_BLOCKED) >= 40
    assert len(_A49_LEGAL) >= 20
    assert id_counts.get("LBL-04", 0) >= 15, id_counts
    assert id_counts.get("STR-04", 0) >= 5, id_counts
    assert id_counts.get("STR-05", 0) >= 3, id_counts
    # B-CMT-R48 comment tail / name grammar.
    for text in ("# foo: hunter2 Extra",
                 "# foo: hunter2, extra",
                 "# foo: `hunter2` extra",
                 "# foo: Hunter2 extra",
                 "# foo.bar: hunter2x",
                 "# 123foo: hunter2x"):
        assert "FMT-TOML-04" in _comment_ids(text), text
    assert _comment_ids("# note: Fill Locally") == set()
    assert _comment_ids(
        "# X-Runway-Version: 2024-11-06 header (see docs)"
    ) == set()
    # B-CRASH-R48 malformed bracket host cites an ID.
    crash = _url_ids("https://[::1/mcp",
                     {"octopus.example.com"})
    assert crash & {"FMT-URL-05", "FMT-URL-06"}, crash
    raw = _mutate("cursor-mcp-remote.json",
                  "https://octopus.example.com/mcp",
                  "https://[::1/mcp")
    assert _scan_template("cursor-mcp-remote.json", raw)
    # Grammar consistency: one binding shape, every entry.
    for text in ("password: hunter2x",
                 "--password hunter2x",
                 "?password=hunter2x",
                 "#password=hunter2x",
                 "password|hunter2x"):
        assert "LBL-04" in _prose_ids(text), text
    # Format boundary pairs (gate (2) dimensions).
    host = {"octopus.example.com"}
    assert _url_ids(
        "https://octopus.example.com/" + "a" * 64,
        host) == set()
    assert "FMT-URL-07" in _url_ids(
        "https://octopus.example.com/" + "a" * 65, host)
    assert _ENV_NAME_RE.fullmatch("A" * 64)
    assert not _ENV_NAME_RE.fullmatch("A" * 65)
    assert _args_ids(["a" * 80]) == set()
    assert "FMT-ARG-02" in _args_ids(["a" * 81])


def test_attempt49_holdout_dimensions():
    # B-TEST-R48: seed truly samples dimension
    # combinations; dedupe within holdout and across
    # the attempt49 matrix (no verbatim overlap).
    rng = _random.Random(int(_SEED[:16], 16))
    seen = {(t, True) for t in _A49_BLOCKED}
    seen |= {(t, False) for t in _A49_LEGAL}
    blocked = legal = 0
    failures = []

    def expect(text, should, family):
        nonlocal blocked, legal
        key = (text, should)
        if key in seen:
            return
        seen.add(key)
        ids = _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    token = lambda: "".join(
        rng.choice(letters) for _ in range(7)) + rng.choice(
        "0123456789")
    labels = ["tokenValue", "secret_value", "apiKeyField",
              "password2", "access_token_value",
              "clientSecretValue", "sessionToken123"]
    seps = [": ", "=", " | ", " -> ", ":-> ", " -"]
    wraps = ["", "`", "'", '"', "(", "[["]
    for _ in range(28):
        label = rng.choice(labels)
        sep = rng.choice(seps)
        wrap = rng.choice(wraps)
        close = {"(": ")", "[[": "]]"}.get(wrap, wrap)
        expect(f"{wrap}{label}{close}{sep}{token()}",
               True, "H-LBL-combo")
    for _ in range(12):
        scheme = rng.choice(
            ["https", "ftp", "ws", "git+ssh", "HTTPS"])
        slashes = rng.choice(["/", "//", "///"])
        user = rng.choice(["user", ""])
        expect(f"{scheme}:{slashes}{user}:pass@h.example/",
               True, "H-STR05-combo")
    for _ in range(12):
        head = rng.choice(["Bearer", "bearer", "BEARER",
                           "Basic", "basic", "authBearer"])
        glue = rng.choice(["", "_", ".", "-", " | ", ": "])
        expect(head + glue + "Abc" + token(),
               True, "H-STR04-combo")
    for _ in range(10):
        seg = lambda n: "".join(
            rng.choice(letters) for _ in range(n))
        expect(f"eyJ{seg(9)}.{seg(rng.choice([3, 5, 9]))}",
               True, "H-STR02-combo")
        expect(f"{seg(10)}.{seg(10)}==.{seg(10)}",
               True, "H-STR02-pad")
    for _ in range(8):
        name = rng.choice(["SSHPASS", "SshPass", "sshpass"])
        prefix = rng.choice(["", "export ", "env "])
        expect(f"{prefix}{name}={token()}",
               True, "H-STR06-combo")
    for _ in range(8):
        delim = rng.choice(["?", "&", ";", "|", "#"])
        label = rng.choice(["sig", "jwt", "tokenValue",
                            "api_key2"])
        expect(f"x{delim}{label}={token()}",
               True, "H-query-combo")
    # Legal dimension combos.
    for _ in range(10):
        label = rng.choice(["tokenCount", "tokenType",
                            "tokenName", "passwordPolicy"])
        expect(f"{label}: {token()}", False, "H-legal-lbl")
    for text in ("alpha-beta-gamma-delta-epsilon-zeta",
                 "--api-key=${OCTOPUS_KEY},",
                 "Bearer <redacted>.",
                 "SSHPASS=<redacted>"):
        expect(text, False, "H-legal")
    # Comment / crash / boundary families.
    for text in ("# foo: hunter2 Extra",
                 "# a.b: hunter2x"):
        blocked += 1
        if "FMT-TOML-04" not in _comment_ids(text):
            failures.append(("H-CMT", text))
    blocked += 1
    if not _url_ids("https://[::1/mcp",
                    {"octopus.example.com"}):
        failures.append(("H-CRASH", "bracket-host"))
    assert not failures, failures
    assert blocked >= 40 and legal >= 10, (blocked, legal)


# --- attempt50 matrix (B-ROOT single-entry audit) ----------
# Separator grammar is one definition: the same strong
# separator set must bind at every entry (binding, STR-04,
# CLI, query, fragment, comment, SSHPASS), tab glue runs
# fold, and legal controls stay legal at every entry.
_A50_SEPS = [": ", "=", " | ", " -> ", " => ", " :: ",
             " := ", ":-> ", "||", "->"]


def test_attempt50_separator_consistency_matrix():
    blocked = legal = 0
    for sep in _A50_SEPS:
        entries = [
            f"password{sep}hunter2x",
            f"Bearer{sep}Abc12345x",
            f"Basic{sep}Abc12345x",
            f"--password{sep}hunter2x",
            f"?sig{sep}hunter2x",
            f"#sig{sep}hunter2x",
            f"SSHPASS{sep}hunter2x",
        ]
        for text in entries:
            assert _prose_ids(text), text
            blocked += 1
        assert "FMT-TOML-04" in _comment_ids(
            f"# foo{sep}hunter2x"), sep
        blocked += 1
    # Tab glue runs fold like space glue runs.
    for text in ("api\t\tkey: hunter2x",
                 "token\tvalue: hunter2x",
                 "api \t key: hunter2x"):
        assert _prose_ids(text), text
        blocked += 1
    # Legal controls at every entry: placeholder-first and
    # metadata suffix / pinned pair stay legal.
    for sep in _A50_SEPS:
        for text in (f"password{sep}${{OCTOPUS_KEY}}",
                     f"Bearer{sep}${{OCTOPUS_KEY}}",
                     f"--api-key{sep}${{OCTOPUS_KEY}}",
                     f"?sig{sep}${{OCTOPUS_KEY}}",
                     f"tokenCount{sep}hunter2x"):
            assert _prose_ids(text) == set(), (
                text, _prose_ids(text))
            legal += 1
    assert _prose_ids("Basic authentication") == set()
    assert _prose_ids("password hunter2x") == set()
    legal += 2
    assert blocked >= 80 and legal >= 50, (blocked, legal)


def test_attempt50_holdout_separator_entry_combos():
    rng = _random.Random(int(_SEED[:16], 16) ^ 0xA50)
    seen = set()
    blocked = legal = 0
    failures = []

    def expect(text, should):
        nonlocal blocked, legal
        if (text, should) in seen:
            return
        seen.add((text, should))
        ids = _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append(text)
        else:
            legal += 1
            if ids:
                failures.append((text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    for _ in range(48):
        sep = rng.choice(_A50_SEPS)
        entry = rng.choice([
            "password{sep}{tok}", "Bearer{sep}Abc{tok}",
            "--token-value{sep}{tok}", "?jwt{sep}{tok}",
            "#code{sep}{tok}", "SSHPASS{sep}{tok}",
            "apiKeyValue{sep}{tok}"])
        tok = "".join(rng.choice(letters) for _ in range(6)) \
            + rng.choice("0123456789") + "x"
        expect(entry.format(sep=sep, tok=tok), True)
    for _ in range(36):
        sep = rng.choice(_A50_SEPS)
        entry = rng.choice([
            "password{sep}${{OCTOPUS_KEY}}",
            "tokenType{sep}{tok}",
            "--api-key{sep}${{OCTOPUS_KEY}}"])
        tok = "".join(rng.choice(letters) for _ in range(6)) \
            + rng.choice("0123456789") + "x"
        expect(entry.format(sep=sep, tok=tok), False)
    assert not failures, failures
    assert blocked >= 40 and legal >= 20, (blocked, legal)


# --- attempt51 matrix (7885223389 six items) ----------------
# B-ROOT/SEP: ; and ~ join the single _SEP_STRONG
# definition, so every entry consumes them identically.
# B-LBL: pwd is a label root component. B-STR05: slash
# runs fold across / and \\. B-FB: comment prose
# sentences stay legal, true assignments stay blocked.
# B-TEST: SALT 9096dd66... (7885223389) seeds holdout.
# M-PERF-R49 same-shape local: parent 8a33b53 7.048s vs
# attempt51 6.346s (200x4 prose shapes, 2026-12-20 ET).
_A51_SEPS = ["; ", " ~ ", ";", "~", ";; ", "~~ ",
             ";= ", "~> ", " ; ", " ~"]


def test_attempt51_matrix_counts_and_ids():
    blocked = legal = 0
    for sep in _A51_SEPS:
        for text in (f"password{sep}hunter2x",
                     f"Bearer{sep}Abc12345x",
                     f"Basic{sep}Abc12345x",
                     f"--password{sep}hunter2x",
                     f"?sig{sep}hunter2x",
                     f"#sig{sep}hunter2x",
                     f"SSHPASS{sep}hunter2x",
                     f"pwd{sep}hunter2x"):
            assert _prose_ids(text), text
            blocked += 1
        assert "FMT-TOML-04" in _comment_ids(
            f"# foo{sep}hunter2x"), sep
        blocked += 1
        for text in (f"password{sep}${{OCTOPUS_KEY}}",
                     f"Bearer{sep}${{OCTOPUS_KEY}}",
                     f"pwd{sep}required",
                     f"tokenCount{sep}hunter2x"):
            assert _prose_ids(text) == set(), (
                text, _prose_ids(text))
            legal += 1
    # pwd root component family + metadata exemption.
    for text in ("pwdValue=hunter2x", "pwd_value: hunter2x",
                 "pwd-value: hunter2x", "userPwd=hunter2x",
                 "pwdField=hunter2x", "PWD=hunter2x",
                 "--pwd hunter2x", "?pwd=hunter2x",
                 "pwd123: hunter2x"):
        assert _prose_ids(text), text
        blocked += 1
    for text in ("pwdCount: hunter2x", "pwdType: hunter2x",
                 "pwd: required", "pwdRequired: yes"):
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
        legal += 1
    # Backslash slash-run userinfo, scheme independent.
    for text in (r"https:\\user:pass1234@host",
                 r"ftp:\\user:pass@host.example/",
                 r"ws:\/user:pass@host.example/",
                 r"https:/\user:pass@host.example/",
                 r"wss:\\\\:pass@host.example/"):
        assert "STR-05" in _prose_ids(text), text
        blocked += 1
    for text in (r"https:\\example.com/mcp",
                 r"https:\\user@example.com",
                 r"C:\Users\example\file.txt"):
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
        legal += 1
    # Comment prose legal family vs true assignment.
    for text in ("# NOTE: See docs",
                 "# TODO: FIX THIS LATER",
                 "# WARNING: DO NOT SHARE",
                 "# NOTE: See the docs for details",
                 "# TODO: Update this later",
                 "# WARNING: Do not share this",
                 "# Info: This is fine",
                 "# FIXME: Refactor later please"):
        assert _comment_ids(text) == set(), (
            text, _comment_ids(text))
        legal += 1
    for text in ("# NOTE: hunter2x",
                 "# TODO: hunter2 extra",
                 "# WARNING: abcdefghijkl extra",
                 "# note: hunter2x locally",
                 "# foo: hunter2 extra words",
                 "# api_key: hunter2x"):
        assert "FMT-TOML-04" in _comment_ids(text), text
        blocked += 1
    # Nexus glm-5p3/deepseek sibling families.
    for text in ("password<=hunter2x", "password>=hunter2x",
                 "password!=hunter2x", "password<>hunter2x",
                 "password&&hunter2x", "password>>hunter2x",
                 "pwValue: hunter2x",
                 "passcodeValue: hunter2x",
                 "pswdValue: hunter2x",
                 "credValue: hunter2x",
                 "passValue: hunter2x",
                 r"https://user\hunter2x@example.com",
                 r"https://user%5Chunter2x@example.com",
                 r"//user\hunter2x@example.com",
                 "PWD_VALUE=/home/user"):
        assert _prose_ids(text), text
        blocked += 1
    for text in ("PWD=/home/user", "pwd: /home/user",
                 "passCount: hunter2x",
                 r"DOMAIN\user@example.com"):
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
        legal += 1
    assert "FMT-TOML-04" in _comment_ids(
        "# NOTE = rotate the key monthly")
    blocked += 1
    assert blocked >= 100 and legal >= 50, (blocked, legal)


def test_attempt51_holdout_dimensions():
    # New SALT 9096dd66... seed samples every attempt49
    # family: cross-entry separators, pwd root,
    # backslash userinfo, comment prose.
    rng = _random.Random(int(_SEED[:16], 16) ^ 0xA51)
    seen = set()
    blocked = legal = 0
    failures = []

    def expect(text, should, family, comment=False):
        nonlocal blocked, legal
        if (text, should) in seen:
            return
        seen.add((text, should))
        ids = _comment_ids(text) if comment \
            else _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    tok = lambda: "".join(
        rng.choice(letters) for _ in range(6)) + \
        rng.choice("0123456789") + "x"
    for _ in range(40):
        sep = rng.choice(_A51_SEPS + _A50_SEPS)
        entry = rng.choice([
            "password{sep}{tok}", "Bearer{sep}Abc{tok}",
            "--password{sep}{tok}", "?sig{sep}{tok}",
            "SSHPASS{sep}{tok}", "pwdValue{sep}{tok}",
            "userPwd{sep}{tok}"])
        expect(entry.format(sep=sep, tok=tok()),
               True, "H51-entry")
    for scheme in ("https", "ftp", "ws", "wss", "http"):
        for slashes in ("\\\\", "\\/", "/\\", "\\\\\\\\"):
            expect(f"{scheme}:{slashes}user:pass@h.example/",
                   True, "H51-userinfo")
    for text in ("# NOTE: hunter2x", "# TODO: hunter2 x",
                 "# note: hunter2x locally"):
        expect(text, True, "H51-comment", comment=True)
    for _ in range(36):
        sep = rng.choice(_A51_SEPS + _A50_SEPS)
        entry = rng.choice([
            "password{sep}${{OCTOPUS_KEY}}",
            "pwdCount{sep}{tok}", "tokenType{sep}{tok}"])
        expect(entry.format(sep=sep, tok=tok()),
               False, "H51-legal")
    for text in ("# NOTE: See docs",
                 "# TODO: FIX THIS LATER",
                 "# WARNING: DO NOT SHARE",
                 "# Info: This is fine"):
        expect(text, False, "H51-prose", comment=True)
    assert not failures, failures
    assert blocked >= 60 and legal >= 25, (blocked, legal)


# --- attempt52 matrix (7885864650 five items) ---------------
# B-SEP operator-run grammar, B-LBL ident boundary,
# B-STR05 authority grammar, B-FB comment prose pipeline,
# B-TEST new SALT a4527849... seen seeded from matrix.
_A52_OPS = ["&", "!", "-=", "+=", "*=", "/=", "%=", "^=",
            "&=", "-->", "&;", "➔", "⟶", "⟹", "↔", "⇔",
            "↦", "←", "⇐", "➡", ":];", ":};", ";];", ":);"]
_A52_BLOCKED = (
    [f"password{op}hunter2x" for op in _A52_OPS]
    + [f"Bearer{op}Abc12345x" for op in _A52_OPS[:12]]
    + [f"Basic{op}Abc12345x" for op in _A52_OPS[:12]]
    + [f"--password{op}hunter2x" for op in _A52_OPS[:12]]
    + [f"?sig{op}hunter2x" for op in _A52_OPS[:12]]
    + [f"#sig{op}hunter2x" for op in _A52_OPS[:12]]
    + [f"SSHPASS{op}hunter2x" for op in _A52_OPS[:12]]
    + ["password%26hunter2x", "password%21hunter2x",
       "password: [ hunter2x ]", "password: ( hunter2x )",
       "?sig&&&hunter2x", "?sig;&hunter2x", "?sig~&hunter2x",
       '?sig="hunter2x"', "?sig='hunter2x'",
       "_pwd=hunter2x", "9pwd=hunter2x", "_password=hunter2x",
       "_api_key=hunter2x", "--_pwd=hunter2x",
       "?_pwd=hunter2x", "#_pwd=hunter2x",
       "//user:pass@host", "\\\\user:pass@host",
       "/\\user:pass@host", "\\/user:pass@host",
       "//:pass@host", "https:user:pass@host",
       "http:user:pass@host", "ws:user:pass@host",
       "wss:user:pass@host", "ftp:user:pass@host",
       "https://user:pass1234\\@host",
       "https://user:pass1234\\\\@host",
       "https://user:pass1234/@host",
       "https://user:\\pass1234@host",
       "pwd=/home/user123/app"]
)
_A52_LEGAL = [
    "pwd=/home/user/my-app", "pwd=/home/user/",
    "pwd=/home/user/file.txt", "pwd=/home/user/.config",
    "pwd=~/my-project", "//user@host",
    "https://user@example.com", "C:\\Users\\example\\file.txt",
    "password: <your-password>", "<API_KEY>",
    "<your_api_key>", "<REPLACE_ME>", "<hunter2x>",
    'password = "<your-password>"',
    "password: {{API_KEY}}", "password: required",
    "password-hunter2x", "tokenCount=hunter2x",
]
_A52_COMMENT_LEGAL = [
    "# NOTE: See docs v2", "# TODO: Fix bug 123",
    "# NOTE: Updated 2026-12-20",
    "# NOTE: See https://example.com/docs",
    "# NOTE: See docs (v2)",
    "# NOTE: International docs are ready",
    "# Note: see docs", "# Todo: update this later",
    "# FOO is ready",
    "# NOTE: OCTOPUS_CODEX_AGENT_KEY is set",
    "# password: ${OCTOPUS_KEY}", "# FOO = ${BAR}",
    "# password: required", "# pwd: /home/user",
]
_A52_COMMENT_BLOCKED = [
    "# foo = Abcdefghij extra", "# foo -> Abcdefghij extra",
    "# foo: aBcDeFgHiJ extra", "# api_key: hunter2x",
    "# NOTE: hunter2x",
]


def test_attempt52_matrix_counts_and_ids():
    from collections import Counter
    dist = Counter()
    for text in _A52_BLOCKED:
        ids = _prose_ids(text)
        assert ids, text
        dist.update(ids)
    for text in _A52_LEGAL:
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
    # Bearer/Basic descriptive pair symmetric.
    for text in ("Bearer authentication",
                 "Bearer: authentication",
                 "Basic authentication",
                 "Basic: authentication"):
        assert _prose_ids(text) == set(), text
    for text in _A52_COMMENT_LEGAL:
        assert _comment_ids(text) == set(), (
            text, _comment_ids(text))
    for text in _A52_COMMENT_BLOCKED:
        assert "FMT-TOML-04" in _comment_ids(text), text
        dist["FMT-TOML-04"] += 1
    # ID distribution assertions补 50/51/52 families.
    assert dist["LBL-04"] >= 40, dist
    assert dist["STR-05"] >= 10, dist
    assert dist["STR-04"] >= 10, dist
    assert dist["LBL-02"] >= 5, dist
    assert len(_A52_BLOCKED) >= 100
    assert len(_A52_LEGAL) + len(_A52_COMMENT_LEGAL) >= 30


def test_attempt52_holdout_dimensions():
    # Seen seeded from the matrix itself (true dedup,
    # B-TEST-R51): holdout samples never repeat a
    # matrix string, dimensions cover operator runs,
    # arrows, wrap interleave, label prefixes,
    # authority forms, comment prose/placeholder, and
    # fragment/Basic entries.
    rng = _random.Random(int(_SEED[:16], 16) ^ 0xA52)
    seen = {(t, True) for t in _A52_BLOCKED}
    seen |= {(t, False) for t in _A52_LEGAL}
    seen |= {(t, False) for t in _A52_COMMENT_LEGAL}
    seen |= {(t, True) for t in _A52_COMMENT_BLOCKED}
    blocked = legal = 0
    failures = []

    def expect(text, should, family, comment=False):
        nonlocal blocked, legal
        if (text, should) in seen:
            return
        seen.add((text, should))
        ids = _comment_ids(text) if comment \
            else _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    tok = lambda: "".join(
        rng.choice(letters) for _ in range(6)) + \
        rng.choice("0123456789") + "x"
    for _ in range(60):
        op = rng.choice(_A52_OPS)
        entry = rng.choice([
            "password{op}{tok}", "Bearer{op}Abc{tok}",
            "Basic{op}Abc{tok}", "--password{op}{tok}",
            "?sig{op}{tok}", "#sig{op}{tok}",
            "#jwt{op}{tok}", "SSHPASS{op}{tok}",
            "_token{op}{tok}", "9secret{op}{tok}"])
        expect(entry.format(op=op, tok=tok()),
               True, "H52-entry")
    for scheme in ("https", "http", "ws", "wss", "ftp"):
        expect(f"{scheme}:user:{tok()}@h.example/",
               True, "H52-authority")
        expect(f"//user:{tok()}@h.example/",
               True, "H52-authority")
    for text in ("# NOTE: See the guide v3",
                 "# Todo: check docs later",
                 "# WARNING: Read docs first"):
        expect(text, False, "H52-prose", comment=True)
    for _ in range(40):
        op = rng.choice(_A52_OPS)
        entry = rng.choice([
            "password{op}${{OCTOPUS_KEY}}",
            "Basic{op}${{OCTOPUS_KEY}}",
            "#sig{op}${{OCTOPUS_KEY}}",
            "tokenCount{op}{tok}"])
        expect(entry.format(op=op, tok=tok()),
               False, "H52-legal")
    assert not failures, failures
    assert blocked >= 60 and legal >= 30, (blocked, legal)


def test_attempt52_entry_gate_b_gaps():
    # Entry-gate supplement 7886517506 B1-B12 (clauses
    # M1'/M3'/M4'/N9): each gap gets a pinned assertion
    # plus its nearest legal complement.
    counts = {}

    def fam(name, blocked, legal):
        for text, rule in blocked:
            assert rule in _prose_ids(text), (name, text)
        for text in legal:
            assert _prose_ids(text) == set(), (
                name, text, _prose_ids(text))
        counts[name] = (len(blocked), len(legal))

    # B1 M1'.1: colon before prefix is a token start.
    fam("M1p", [(":sk-abcdefgh", "STR-01"),
                ("key:sk-abcdefgh", "STR-01"),
                ("(sk-abcdefgh)", "STR-01")],
        ["task-abcdefgh", "x_sk-abcdefgh",
         "x-sk-abcdefgh"])
    # B2 M1'.3: multi-start scan; first start non-hit
    # (short suffix / non-start substring), later hit.
    fam("M1p-scan",
        [("task-abcdefgh then sk-abcdefgh", "STR-01"),
         ("sk-abcdefg sk-abcdefgh", "STR-01"),
         ("word word ghp_abcdefgh", "STR-01")],
        ["sk-abcdefg only", "task-abcdefgh only"])
    # B3 M1'.4: AIza/AKIA exact-length branches are
    # substring hits, no token-start requirement.
    fam("M1p-exact",
        [("x" + "AIza" + "A" * 35, "STR-01"),
         ("x" + "AKIA" + "A" * 16 + "Z", "STR-01")],
        ["AIza" + "G" * 34, "AKIA" + "G" * 15])
    # B9 M4'.2: internal symbols . _ ~ + / = boundary
    # pairs (len 3 legal / len 4 blocked), like '-'.
    for sym in "._~+/=-":
        assert _prose_ids(
            f"password: a{sym}b") == set(), sym
        assert "LBL-04" in _prose_ids(
            f"password: a{sym}bc"), sym
    counts["M4p-sym"] = (7, 7)
    # B12 M4'.5: Bearer hunter2 pinned STR-04 exactly.
    assert "STR-04" in _prose_ids("Bearer hunter2")
    assert "STR-04" in _prose_ids("Basic hunter2")
    assert _prose_ids("Bearer <redacted>") == set()
    counts["M4p-bearer"] = (2, 1)

    toml_base = (
        '[mcp_servers.octopus]\n'
        'url = "https://octopus.example.com/mcp"\n'
        'auth = "oauth"\n')
    # B4 M3'.2/.5: TOML single-layer \U strong form
    # rejected via parsed value (and raw double-scan).
    ids = _scan_template(
        "codex-config.toml",
        (toml_base + 'x = "\\U00000073k-abcdefgh"\n')
        .encode())
    assert "STR-01" in ids, ids
    assert "STR-01" in _parsed_string_ids(
        "url", "sk-abcdefgh")
    # B5 M3'.5: double-layer \U decoding to an
    # ordinary word stays legal (comment + prose).
    assert _scan_template(
        "codex-config.toml",
        (toml_base + "# note \\\\U0000004Fctopus ready\n")
        .encode()) == []
    assert _prose_ids(
        "note \\\\U0000004Fctopus ready") == set()
    # B6 M3'.3: short / non-hex / surrogate \U stays
    # literal, no replacement, no rejection for the
    # sequence itself.
    for lit in ("\\U000073", "\\U0000007g",
                "\\U0000D800", "\\U0000DFFF",
                "\\U00110000"):
        assert _second_layer(lit + "x") == lit + "x", lit
        assert _prose_ids(
            f"note \\\\{lit[1:]} ordinary") == set(), lit
    assert _second_layer(
        "\\U00000073k-abcdefgh") == "sk-abcdefgh"
    # B8 M3'.4: depth limit explicit. Design depth
    # <=2; triple-escaped strong form is still
    # rejected on this head (raw/normalize scan,
    # stronger than the limit), triple-escaped
    # ordinary word stays legal. Known limitation
    # beyond depth 2 recorded, not silent.
    assert "STR-01" in _prose_ids(
        "note \\\\\\\\U00000073k-abcdefgh")
    assert _prose_ids(
        "note \\\\\\\\U0000004Fctopus ready") == set()
    counts["M3p"] = (3, 3)
    # B7 M3'.1: rejection cites rule ID + file name
    # and never echoes the value. Source-layer /
    # field-path citation is not exposed by the
    # _scan_template interface (IDs only): UNKNOWN,
    #待验位置 _scan_template return shape.
    try:
        _assert_template_ok(
            "codex-config.toml",
            (toml_base
             + 'x = "\\U00000073k-abcdefgh"\n').encode())
        raise AssertionError("expected rejection")
    except AssertionError as exc:
        msg = str(exc)
        assert "STR-01" in msg and \
            "codex-config.toml" in msg, msg
        assert "abcdefgh" not in msg, msg
    # B10 N9.1: M1'/M3'/M4' families counted
    # separately, blocked and legal columns apart.
    assert counts["M1p"][0] >= 3 and counts["M1p"][1] >= 3
    assert counts["M3p"][0] >= 3 and counts["M3p"][1] >= 3
    assert counts["M4p-sym"] == (7, 7)
    assert counts["M4p-bearer"][0] >= 2
    # B11 N9.3: 32768B registry total boundary.
    # Pad templates with whitespace/comment lines
    # (per-file <=4096B, line <=512B, <=100 lines)
    # to exactly 32768: no FMT-SIZE-01; +1B: capped.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        raws = {name: (TEMPLATES / name).read_bytes()
                for name in _REGISTRY}
        total = sum(len(r) for r in raws.values())
        names = sorted(raws)
        idx = 0
        while total < 32768:
            name = names[idx % len(names)]
            idx += 1
            room = 4096 - len(raws[name])
            if room <= 0:
                continue
            pad = min(room, 32768 - total, 400)
            if name.endswith((".toml", ".env.example")):
                line = b"# " + b"a" * (pad - 3) + b"\n"
            else:
                line = b" " * (pad - 1) + b"\n"
            assert len(line) == pad
            raws[name] += line
            total += pad
        assert total == 32768
        for name, raw in raws.items():
            assert len(raw) <= 4096, name
            (root / name).write_bytes(raw)
        assert "FMT-SIZE-01" not in \
            _scan_registry_dir(root)
        (root / "runway-mcp.json").write_bytes(
            raws["runway-mcp.json"] + b" ")
        assert "FMT-SIZE-01" in _scan_registry_dir(root)


# --- attempt53 matrix (7886807129 eight items) --------------
# B-SEP-R52a space-interleaved operator pairs, B-SEP-R52b
# category-classified run, B-LBL-R52 plural stems,
# B-BIND-R52 placeholder suffix, B-ESC-R52 escape spelling
# + confusable label, B-FB-R52 comment prose / placeholder
# opening / parsed pwd, B-PERF-R52 linear scan,
# B-TEST-R52 new SALT 2976af1e... holdout dimensions.
_PH53 = "$" + "{API_KEY}"
_A53_OPS = [":", "=", "|", ";", "~", "<", ">", "&", "!",
            ":=", "=>", "->", "==", "::", "!=", "<=", ">="]
_A53_BLOCKED = (
    [f"password{a} {b}hunter2x"
     for a in _A53_OPS for b in _A53_OPS[::3]]
    + [f"password{a}\t{b} hunter2x"
       for a in _A53_OPS[::2] for b in _A53_OPS[1::3]]
    + [f"password{a}\u00a0{b}hunter2x"
       for a in _A53_OPS[::3] for b in _A53_OPS[2::3]]
    + [f"{entry}{a} {b}hunter2x"
       for entry in ("Bearer", "Basic", "--password",
                     "?sig", "#sig", "SSHPASS")
       for a, b in ((":", "="), ("=", ":"), (":", "=>"))]
    + ["password\u2022=hunter2x", "password\\=hunter2x",
       "password\u2261=hunter2x", "password\u2014=hunter2x",
       "password\u00d7=hunter2x", "?sig\\=hunter2x",
       "password\u27a2hunter2x", "password\u27a4hunter2x",
       "password\u2798hunter2x",
       "password\U0001f812hunter2x",
       "password\u2261hunter2x", "password\u2254hunter2x",
       "password\u2236hunter2x", "password\u2223hunter2x",
       "password\u2014hunter2x", "password\u2013hunter2x",
       "password--hunter2x", "password -- hunter2x",
       "password - hunter2x", "password- hunter2x",
       "password -hunter2x"]
    + [f"{lab}=hunter2x" for lab in (
        "passwords", "tokens", "secrets", "api_keys",
        "apiKeys", "access_tokens", "private_keys",
        "client_secrets", "passwds", "pwds", "cookies",
        "credentials", "authorizations", "passphrases",
        "passcodes", "session_keys", "bearer_tokens")]
    + [f"?{lab}=hunter2x" for lab in (
        "sigs", "signatures", "codes", "sids", "jwts",
        "keys")]
    + [f"password={ph}{suf}"
       for ph in (_PH53, "{{API_KEY}}", "<API_KEY>",
                  "<your-password>", "$API_KEY")
       for suf in ("hunter2x", "-hunter2x", "_hunter2x")]
    + [f"?sig={_PH53}hunter2x",
       f"SSHPASS={_PH53}hunter2x",
       f"password: $API_KEYhunter2x",
       f'password="{_PH53}"hunter2x']
    + [r"password\x26hunter2x", r"password\u{26}hunter2x",
       r"password\046hunter2x", r"password\x{26}hunter2x",
       r"?sig\x3dhunter2x", r"password\u0026hunter2x",
       "password&#38;hunter2x", "password%26hunter2x",
       "p\u0430ssword=hunter2x",
       "passw\u03bfrd=hunter2x",
       "passw\u043erd=hunter2x",
       "t\u043eken=hunter2x", "s\u0435cret=hunter2x"]
    + ["password: [ hunter2x ]", "password: ( hunter2x )",
       "password: { hunter2x }", "password: [hunter2x]"]
)
_A53_LEGAL = [
    "password-hunter2x", "password+hunter2x",
    "password/hunter2x", "password\u2022hunter2x",
    "password\u00b7hunter2x", "password\u00bbhunter2x",
    "password hunter2x", "pwd=/home/user",
    "passwordsCount=hunter2x", "tokens_count=hunter2x",
    "bearer_tokensCount=hunter2x",
    f"password={_PH53}", "password: {{API_KEY}}",
    "password: <your-password>",
    "password=><REPLACE_ME>", "password->{{API_KEY}}",
    "password\u27a1<your-password>",
    "password\u2192<REPLACE_ME>",
    "password\u21d2<your-password>",
    "password:];<your-password>", "Basic->{{API_KEY}}",
    "Bearer <redacted>", "password: [ required ]",
    "password: ( required )",
]
_A53_COMMENT_LEGAL = [
    "# NOTE: documentation is ready",
    "# NOTE: International documentation is ready",
    "# NOTE: configuration docs are ready",
    "# NOTE: JavaScript/TypeScript/PostgreSQL/McDonald "
    "docs are ready",
    "# NOTE: v2beta docs are ready", "# note: see docs",
    "# todo: update this later",
    "# NOTE: 2x2 matrix layout", "# NOTE: 16:9 ratio guide",
    "# NOTE: 50% rollout done", "# NOTE: a+b testing guide",
    "# FIXME: 2x2 matrix", "# NOTE: See docs v2",
    "# Note: see docs", "# note: fill locally",
    f"# password: {_PH53}", "# password: <your-password>",
]
_A53_COMMENT_BLOCKED = [
    "# NOTE: hunter2x", "# NOTE: hunter2x is ready",
    "# note: hunter2x locally",
    "# WARNING: abcdefghijkl extra",
    "# foo = Abcdefghij extra", "# foo -> Abcdefghij extra",
    "# foo: aBcDeFgHiJ extra", "# api_key: hunter2x",
    "# passwords: hunter2x",
    f"# password: {_PH53}hunter2x",
]


def test_attempt53_matrix_counts_and_ids():
    from collections import Counter
    dist = Counter()
    for text in _A53_BLOCKED:
        ids = _prose_ids(text)
        assert ids, text
        dist.update(ids)
    for text in _A53_LEGAL:
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
    for text in _A53_COMMENT_LEGAL:
        assert _comment_ids(text) == set(), (
            text, _comment_ids(text))
    for text in _A53_COMMENT_BLOCKED:
        assert "FMT-TOML-04" in _comment_ids(text), text
        dist["FMT-TOML-04"] += 1
    # Category-generated families (B-SEP-R52b): arrow
    # name, Sm and Pd samples drawn by Unicode category,
    # not by codepoint list in the guard.
    arrows = [chr(cp) for cp in range(0x2190, 0x2C00)
              if "ARROW" in unicodedata.name(chr(cp), "")]
    assert len(arrows) >= 300
    for ch in arrows[::17]:
        assert _prose_ids(f"password{ch}hunter2x"), hex(ord(ch))
        dist["LBL-04"] += 1
    sms = [chr(cp) for cp in range(0x2000, 0x3000)
           if unicodedata.category(chr(cp)) == "Sm"
           and chr(cp) not in "+\u2212"]
    for ch in sms[::37]:
        assert _prose_ids(f"password{ch}hunter2x"), hex(ord(ch))
        dist["LBL-04"] += 1
    pds = [chr(cp) for cp in range(0x2000, 0x3000)
           if unicodedata.category(chr(cp)) == "Pd"]
    assert len(pds) >= 10
    for ch in pds:
        assert _prose_ids(f"password{ch}hunter2x"), hex(ord(ch))
        dist["LBL-04"] += 1
    # Parsed entry shares pwd-path legality (B-FB-R52).
    assert _parsed_string_ids("pwd", "/home/user") == set()
    assert "LBL-04" in _parsed_string_ids(
        "passwords", "hunter2x")
    assert _parsed_string_ids(
        "password", "<your-password>") == set()
    # ID distribution thresholds incl. FMT-TOML-04 and
    # STR-06 (B-TEST-R52).
    assert dist["LBL-04"] >= 150, dist
    assert dist["LBL-02"] >= 10, dist
    assert dist["STR-04"] >= 5, dist
    assert dist["STR-06"] >= 3, dist
    assert dist["FMT-TOML-04"] >= 10, dist
    assert len(_A53_BLOCKED) >= 200
    assert len(_A53_LEGAL) + len(_A53_COMMENT_LEGAL) >= 35


def test_attempt53_perf_linear_scan():
    # B-PERF-R52: colon-run scaling 512 -> 4096 stays
    # linear (attempt52 quadratic 11.5 -> 570ms).
    import time
    times = {}
    for n in (512, 4096):
        text = "password" + ":" * n
        best = min(
            _time_prose(text) for _ in range(3))
        times[n] = best
    assert times[4096] < 0.5, times
    assert times[4096] < max(0.05, times[512] * 24), times


def _time_prose(text):
    import time
    start = time.perf_counter()
    _prose_ids(text)
    return time.perf_counter() - start


def test_attempt53_holdout_dimensions():
    # New SALT 2976af1e... (7886807129); seen seeded
    # from the attempt53 matrix (true dedup). Dimensions
    # (B-TEST-R52): wrap-open value forms, comment prose
    # seed generation, placeholder three forms x
    # operators (space-interleaved pairs and arrows) in
    # prose and comment channels, space-interleaved
    # operator pairs, plural labels, escape spellings.
    rng = _random.Random(int(_SEED[:16], 16) ^ 0xA53)
    seen = {(t, True) for t in _A53_BLOCKED}
    seen |= {(t, False) for t in _A53_LEGAL}
    seen |= {(t, False) for t in _A53_COMMENT_LEGAL}
    seen |= {(t, True) for t in _A53_COMMENT_BLOCKED}
    blocked = legal = 0
    failures = []

    def expect(text, should, family, comment=False):
        nonlocal blocked, legal
        if (text, should) in seen:
            return
        seen.add((text, should))
        ids = _comment_ids(text) if comment \
            else _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    tok = lambda: "".join(
        rng.choice(letters) for _ in range(6)) + \
        rng.choice("0123456789") + "x"
    # Space-interleaved operator pairs x entries.
    for _ in range(70):
        a, b = rng.choice(_A53_OPS), rng.choice(_A53_OPS)
        w = rng.choice([" ", "\t", "\u00a0", "\u2003"])
        entry = rng.choice([
            "password", "Bearer", "Basic", "--password",
            "?sig", "#sig", "SSHPASS", "tokens",
            "passwords"])
        expect(f"{entry}{a}{w}{b}{tok()}",
               True, "H53-space-pair")
    # Wrap-open value forms.
    for _ in range(40):
        open_c, close_c = rng.choice([
            ("[", "]"), ("(", ")"), ("{", "}"),
            ('"', '"'), ("'", "'")])
        pad = rng.choice(["", " ", "  "])
        expect(
            f"password: {open_c}{pad}{tok()}{pad}{close_c}",
            True, "H53-wrap-open")
        expect(
            f"password: {open_c}{pad}required{pad}{close_c}",
            False, "H53-wrap-open-legal")
    # Placeholder three forms x operators, prose and
    # comment channels; glued suffix blocks both.
    placeholders = [_PH53, "{{API_KEY}}", "<your-password>"]
    for _ in range(60):
        ph = rng.choice(placeholders)
        op = rng.choice(_A53_OPS + [
            "\u27a1", "\u2192", "\u21d2", ": =",
            "= :", ": =>", "--", "\u2014"])
        expect(f"password{op}{ph}", False, "H53-ph")
        expect(f"# password{op}{ph}", False, "H53-ph-cmt",
               comment=True)
        expect(f"password{op}{ph}{tok()}",
               True, "H53-ph-suffix")
        expect(f"# password{op}{ph}{tok()}",
               True, "H53-ph-suffix-cmt", comment=True)
    # Comment prose seed generation.
    heads = ["NOTE", "note", "Todo", "TODO", "FIXME",
             "fixme", "Info", "WARNING"]
    bodies = [
        "documentation is ready",
        "configuration docs are ready",
        "International documentation is ready",
        "JavaScript/TypeScript docs are ready",
        "PostgreSQL/McDonald docs are ready",
        "v2beta docs are ready", "see docs",
        "update this later", "2x2 matrix layout",
        "16:9 ratio guide", "50% rollout done",
        "a+b testing guide", "fill locally",
        "authentication docs are ready",
        "infrastructure guide is ready"]
    for _ in range(50):
        expect(f"# {rng.choice(heads)}: "
               f"{rng.choice(bodies)}",
               False, "H53-prose", comment=True)
        expect(f"# {rng.choice(heads)}: {tok()} is ready",
               True, "H53-prose-blocked", comment=True)
    # Plural labels and escape spellings.
    for _ in range(30):
        lab = rng.choice([
            "passwords", "tokens", "secrets", "api_keys",
            "passwds", "pwds", "cookies", "passcodes"])
        expect(f"{lab}={tok()}", True, "H53-plural")
        expect(f"{lab}Count={tok()}", False, "H53-plural-legal")
    for code in (0x26, 0x3D, 0x3A, 0x3B, 0x7C, 0x21):
        for spelling in (f"\\x{code:02x}",
                         f"\\x{{{code:x}}}",
                         f"\\u{code:04x}",
                         f"\\u{{{code:x}}}",
                         f"\\{code:03o}"):
            expect(f"password{spelling}{tok()}",
                   True, "H53-escape")
    assert not failures, failures[:20]
    assert blocked >= 150 and legal >= 100, (blocked, legal)


# --- attempt54 matrix (7887541697 five items) ---------------
# B-SEP-R53 skeleton separator, B-LBL-R53 glued plural,
# B-ESC-R53 skeleton/wildcard homoglyph, B-FB-R53 comment
# numeric + multi-placeholder, B-TEST-R53 sibling dims.
# New SALT 32682191ccf560aec19379c876740ff8 (author-issued,
# list named no value; disclosed in comparison table).
_A54_SALT = "32682191ccf560aec19379c876740ff8"
_A54_BLOCKED = (
    [f"password{ch}hunter2x" for ch in (
        "\u02d0", "\u02d1", "\ua71b", "\ua71c", "\u01c0",
        "\u01c1", "\u01c2", "\u01c3", "\u2023", "\u30fb",
        "\u05c3", "\u16ec", "\u2016", "\u2e2f", "`")]
    + [f"{entry}{ch}hunter2x"
       for entry in ("?sig", "SSHPASS", "--password",
                     "Bearer", "#sig")
       for ch in ("\u02d0", "\u2023", "`")]
    + [f"{lab}{glue}=hunter2x"
       for lab in ("password", "token", "api_key")
       for glue in ("_", "__", "_ ", " _")]
    + [f"{lab}s=hunter2x" for lab in _LABEL_COMPONENTS]
    + [f"{lab}es=hunter2x" for lab in (
        "clientsecret", "apisecret", "sharedsecret")]
    + ["x_apikeys=hunter2x", "apikeys_value=hunter2x",
       "apikeys2=hunter2x", "clientsecret2=hunter2x",
       "pws=hunter2x", "?apikeys=hunter2x",
       "--clientsecrets hunter2x"]
    + ["p\u0561ssword=hunter2x", "passw\u0585rd=hunter2x",
       "\u0561pi_key=hunter2x", "secr\u0565t=hunter2x",
       "t\u0585ken=hunter2x", "passw\u0578rd=hunter2x",
       "\u057d\u0565\u0581ret=hunter2x",
       "passwor\u0564=hunter2x", "toke\u03b7=hunter2x",
       "pass\u03c9ord=hunter2x", "a\u03c5thtoken=hunter2x",
       "\u03bcasterkey=hunter2x", "a\u03bcthtoken=hunter2x",
       "passw\u1c82rd=hunter2x"]
)
_A54_LEGAL = [
    "password=<redacted>${API_KEY}",
    "password={{API_KEY}}{{API_KEY}}",
    "password=<API_KEY><API_KEY>",
    "password=[<redacted>${API_KEY}]",
    "password=($API_KEY)${API_KEY}",
    "clientsecretsCount=hunter2x",
    "apikeys_count=hunter2x",
    "password_ hunter2x", "password_field hunter2x",
    "password\u2022hunter2x", "password\u00b7hunter2x",
    "password, hunter2x", "password. hunter2x",
    "`password` hunter2x", "password: [ required ]",
]
_A54_COMMENT_LEGAL = [
    "# NOTE: 3D printing guide", "# NOTE: 4K video guide",
    "# NOTE: 5G rollout notes", "# NOTE: 2FA setup guide",
    "# NOTE: 8K capture mode", "# NOTE: UTF-8 encoding",
    "# NOTE: COVID-19 update", "# NOTE: SHA-256 guide",
    "# NOTE: ISO-8601 dates", "# NOTE: 120Hz display",
    "# NOTE: GPT-4o model", "# NOTE: TLS-1.3 handshake",
]
_A54_COMMENT_BLOCKED = [
    "# NOTE: hunter2x", "# NOTE: utf-8 encoding",
    "# NOTE: hunter-2 guide", "# password: hunter2x",
]


def test_attempt54_matrix_counts_and_ids():
    from collections import Counter
    dist = Counter()
    for text in _A54_BLOCKED:
        ids = _prose_ids(text)
        assert ids, text
        dist.update(ids)
    for text in _A54_LEGAL:
        assert _prose_ids(text) == set(), (
            text, _prose_ids(text))
    for text in _A54_COMMENT_LEGAL:
        assert _comment_ids(text) == set(), (
            text, _comment_ids(text))
    for text in _A54_COMMENT_BLOCKED:
        assert _comment_ids(text), text
    # Category-generated separator siblings: Lm/Lo name
    # prototypes and non-canonical Po, drawn by Unicode
    # category/name, not by guard table.
    proto = [chr(cp) for cp in range(0x100, 0x10000)
             if unicodedata.category(chr(cp)) in ("Lm", "Lo")
             and any(kw in unicodedata.name(chr(cp), "")
                     for kw in ("COLON", "ARROW", "CLICK",
                                "EXCLAMATION"))]
    assert len(proto) >= 10, proto
    for ch in proto[::3]:
        assert _prose_ids(f"password{ch}hunter2x"), hex(ord(ch))
        dist["LBL-04"] += 1
    pos = [chr(cp) for cp in range(0x2000, 0x3100)
           if unicodedata.category(chr(cp)) == "Po"
           and chr(cp) not in _WEAK_CANONICAL
           and cp not in (0x3002, 0xFF0E, 0x2024, 0xFF61)]
    assert len(pos) >= 20
    for ch in pos[::5]:
        assert _prose_ids(f"password{ch}hunter2x"), hex(ord(ch))
        dist["LBL-04"] += 1
    # Parsed homoglyph + glued plural share judgement.
    assert _parsed_string_ids(
        "p\u0561ssword", "hunter2x")
    assert _parsed_string_ids("clientsecrets", "hunter2x")
    assert dist["LBL-04"] >= 60, dist
    assert dist["STR-06"] >= 2, dist
    assert len(_A54_BLOCKED) >= 70


def test_attempt54_holdout_dimensions():
    # SALT-seeded, seen from attempt53+54 matrices.
    rng = _random.Random(int(_A54_SALT[:16], 16) ^ 0xA54)
    seen = {(t, True) for t in _A53_BLOCKED + _A54_BLOCKED}
    seen |= {(t, False) for t in _A53_LEGAL + _A54_LEGAL}
    blocked = legal = 0
    failures = []

    def expect(text, should, family, comment=False):
        nonlocal blocked, legal
        if (text, should) in seen:
            return
        seen.add((text, should))
        ids = _comment_ids(text) if comment \
            else _prose_ids(text)
        if should:
            blocked += 1
            if not ids:
                failures.append((family, text))
        else:
            legal += 1
            if ids:
                failures.append((family, text, ids))

    letters = "abcdefghijklmnopqrstuvwxyz"
    tok = lambda: "".join(
        rng.choice(letters) for _ in range(6)) + \
        rng.choice("0123456789") + "x"
    # Glued plural x entry, metadata legal pair.
    for _ in range(40):
        lab = rng.choice(list(_LABEL_COMPONENTS))
        entry = rng.choice(["", "?", "--", "x_"])
        expect(f"{entry}{lab}s={tok()}", True, "H54-glued-plural")
        expect(f"{lab}sCount={tok()}", False, "H54-plural-legal")
    # Separator category x entry cross.
    seps = ["\u02d0", "\ua71b", "\u01c1", "\u2023",
            "\u30fb", "`", "_=", "__="]
    for _ in range(40):
        entry = rng.choice([
            "password", "token", "?sig", "SSHPASS",
            "--password", "Bearer"])
        expect(f"{entry}{rng.choice(seps)}{tok()}",
               True, "H54-sep-entry")
    # Homoglyph scripts: substitute one label letter
    # with a non-ASCII letter from several scripts.
    scripts = ["\u0561", "\u03b7", "\u0430", "\u0585",
               "\u03c9", "\u0565"]
    for _ in range(40):
        lab = rng.choice(["password", "secret", "token",
                          "apikey"])
        i = rng.randrange(len(lab))
        mut = lab[:i] + rng.choice(scripts) + lab[i + 1:]
        expect(f"{mut}={tok()}", True, "H54-homoglyph")
    # Multi-placeholder legal, smuggled suffix blocked.
    phs = ["${API_KEY}", "{{API_KEY}}", "<API_KEY>",
           "$API_KEY", "<redacted>"]
    for _ in range(40):
        a, b = rng.choice(phs), rng.choice(phs)
        expect(f"password={a}{b}", False, "H54-multi-ph")
        expect(f"password={a}{b}{tok()}", True,
               "H54-multi-ph-smuggle")
    # Comment numeric-letter structural generation.
    for _ in range(40):
        form = rng.choice([
            f"{rng.randint(2,9)}{rng.choice(['D','K','G'])}",
            f"{rng.choice(['UTF','SHA','ISO','AES'])}-"
            f"{rng.choice([8,16,256,8601])}",
            f"{rng.randint(60,240)}Hz"])
        expect(f"# NOTE: {form} guide ready", False,
               "H54-comment-numeric", comment=True)
        expect(f"# NOTE: {tok()} guide ready", True,
               "H54-comment-blocked", comment=True)
    assert not failures, failures[:20]
    assert blocked >= 120 and legal >= 80, (blocked, legal)


# --- Split head (attempt54 stop-loss, list 7888305442) ---
# Root fixes land in the trunk above (B-SEP-R54 space-branch
# skeleton-strong, B-PERF-R54 regex anchors/bounds); the
# residual families below are strict-xfail limitation pins,
# parametrized per form so any single form flipping behaviour
# turns its pin red (XPASS strict). Pins are not coverage of
# a fixed behaviour; they record exactly what this guard
# does not catch / falsely blocks today.

_SPLIT_XFAIL = pytest.mark.xfail(
    strict=True,
    reason="split-head limitation pin (7888305442); "
    "behaviour flip must update the pin deliberately")


def test_split_root_fixes_and_load_bearing():
    # B-SEP-R54: space/NBSP/TAB + strong Lm/Lo prototype
    # (colon/arrow/click name) binds like the glued form.
    # Generated by Unicode category+name, not by guard table.
    proto = [chr(cp) for cp in range(0x100, 0x10000)
             if unicodedata.category(chr(cp)) in ("Lm", "Lo")
             and any(kw in unicodedata.name(chr(cp), "")
                     for kw in ("COLON", "ARROW", "CLICK"))]
    assert len(proto) >= 8, proto
    for ch in proto:
        for ws in (" ", "\u00a0", "\t"):
            assert _prose_ids(
                f"password{ws}{ch}hunter2x"), (
                hex(ord(ch)), repr(ws))
    for ch in ("\u02d0", "\u02d1", "\ua71b", "\ua71c",
               "\u01c0", "\u01c1", "\u01c2", "\u01c3"):
        assert _prose_ids(f"password {ch}hunter2x")
    # Weak glue / dash before a strong Lm/Lo form is
    # the same single point (not a value prefix).
    for glue in (".", "+", "/", ",", "\u2022", "-"):
        for ch in ("\u02d0", "\u01c0", "\ua71b"):
            assert _prose_ids(
                f"password{glue}{ch}hunter2x"), (glue, ch)
            assert _prose_ids(
                f"password{glue} {ch}hunter2x"), (glue, ch)
    # URL userinfo with >16 separator runs still blocks
    # (possessive runs, no length cap).
    assert _prose_ids(
        "https:" + "/" * 17 + "alice:wonderland@host")
    assert _prose_ids(
        "https://alice:wonderland" + "/" * 17 + "@host")
    assert _prose_ids(
        "https://alice:wonderland" + ":" * 17 + "@host")
    # B-PERF-R54S: possessive slash run must not eat the
    # separator backslash. Differential family vs the
    # pre-split (attempt54) judgement, generated by
    # slash char x run count x user form: backslash
    # empty-user blocks from count 3 (count 2 is the
    # prefix run itself, no separator left), slash
    # empty-user stays legal at every count (slash is
    # not a separator); with-pass and colon-empty-user
    # block at every count for both chars.
    for ch in ("/", "\\"):
        for n in range(2, 21):
            run = ch * n
            empty = _prose_ids(f"https:{run}alice@host")
            if ch == "\\" and n >= 3:
                assert empty, (ch, n)
            else:
                assert empty == set(), (ch, n, empty)
            assert _prose_ids(
                f"https:{run}alice:wonderland@host"), (ch, n)
            assert _prose_ids(
                f"https:{run}:alice@host"), (ch, n)
    assert _prose_ids("https://\\alice@host")
    # Space alone stays weak; descriptive pair stays legal.
    assert _prose_ids("password hunter2x") == set()
    assert _prose_ids("Basic authentication") == set()
    # B-TEST-R54 dense homoglyph: >half the label letters
    # replaced by foldable lookalikes, generated by
    # replacement rate. Load-bearing: deleting the letter
    # folds leaves >half wildcards, over the wildcard cap,
    # so these go red under that mutation (verified in the
    # split-head comparison table).
    homo = {"p": "\u0440", "a": "\u0430", "s": "\u0455",
            "o": "\u043e", "e": "\u0435", "c": "\u0441",
            "i": "\u0456", "y": "\u0443", "k": "\u043a",
            "t": "\u0442"}
    dense = 0
    for lab in ("password", "secret", "apikey",
                "accesstoken", "clientsecret"):
        pos = [i for i, c in enumerate(lab) if c in homo]
        for k in range(len(lab) // 2 + 1, len(pos) + 1):
            mut = list(lab)
            for i in pos[:k]:
                mut[i] = homo[lab[i]]
            assert _prose_ids(
                "".join(mut) + "=hunter2x"), (lab, k)
            dense += 1
    assert dense >= 12, dense
    # B-TEST-R54 dot fold: dot equivalents fold in the
    # _normalize view and the folded label/host judgement
    # follows that view. Load-bearing: deleting the dot
    # entries turns the U+3002 form red (U+FF0E/U+2024
    # also fold via NFKC, so they are coverage, not
    # the mutation witness).
    assert _normalize("api\u3002key") == "api.key"
    assert _normalize("host\uff0eexample") == "host.example"
    assert _prose_ids("api\u3002key=hunter2x")
    assert _prose_ids("api\uff0ekey=hunter2x")
    assert _prose_ids("client\u2024secret=hunter2x")
    # Camel internal-plural and bearertoken glued forms
    # already block; only the lowercase glued family pins.
    assert _prose_ids("clientsSecret=hunter2x")
    assert _prose_ids("bearerstoken=hunter2x")
    assert _prose_ids("bearertokens=hunter2x")
    assert _prose_ids("bearerstokens=hunter2x")
    # Metadata legal pair for the pinned LBL family.
    assert _prose_ids(
        "clientssecretsCount=hunter2x") == set()
    # Comment numeric legal neighbours + blocked controls
    # for the pinned FB family.
    for form in ("USB-3.2", "HDMI-2.1", "iPad10"):
        assert _comment_ids(
            f"# NOTE: {form} guide ready") == set(), form
    assert _comment_ids("# NOTE: hunter2x")
    assert _comment_ids("# NOTE: hunter-2 guide")


def test_split_perf_linear_scan():
    # B-PERF-R54: homoglyph/alpha/slash long runs scale
    # linearly (attempt54: 8192 alpha run ~4s quadratic).
    forms = {
        "alpha": lambda n: "a" * n,
        "homoglyph": lambda n: "\u0561" * n,
        "slash": lambda n: "https:" + "/" * n,
        "backslash": lambda n: "https:" + "\\" * n,
        "backslash-at": lambda n: (
            "https:" + "\\" * n + "alice@host"),
        "bearer-alpha": lambda n: "Bearer" + "a" * n,
        "https-alpha": lambda n: "https://" + "a" * n,
    }
    for name, make in forms.items():
        times = {}
        for n in (1024, 8192):
            times[n] = min(
                _time_prose(make(n)) for _ in range(3))
        assert times[8192] < 0.5, (name, times)
        assert times[8192] < max(
            0.05, times[1024] * 24), (name, times)


def _split_lbl_forms():
    # Glued compound labels with an internal (non-final)
    # plural component, generated by component boundary
    # x plural spelling (s / es). bearertoken masks all
    # block (asserted in the root test), so they are not
    # pins; every other compound label is generated.
    forms = []
    for lab, comps in _LABEL_COMPONENTS.items():
        if lab == "bearertoken":
            continue
        for mask in range(1, 2 ** len(comps)):
            if not any(mask >> i & 1
                       for i in range(len(comps) - 1)):
                continue
            for plural in ("s", "es"):
                forms.append("".join(
                    c + (plural if mask >> i & 1 else "")
                    for i, c in enumerate(comps)))
    return forms


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", _split_lbl_forms())
def test_split_pin_lbl_glued_internal_plural(form):
    # B-LBL-R54: clientssecrets/apiskeys/secretsaccesskeys
    # family currently escapes; expected blocked.
    assert _prose_ids(f"{form}=hunter2x")


def _split_esc_case_labels():
    # Case x residual homoglyph, generated by label x
    # vowel position x case pattern (ASCII letters only;
    # the residual Armenian letter stays lowercase).
    # B-PIN-R54S: compound labels among the same set
    # also generate underscore-joined (UPPER and
    # Component_Title) and camel-peak (camel and Camel)
    # forms, vowel in a non-initial component
    # (API_K\u0565Y / clientS\u0565cret family). Wider
    # compounds (secretkey/secretaccesskey/bearertoken)
    # already block via a sub-label, so they are not
    # pins.
    forms = []
    for lab in ("secret", "apikey", "clientsecret",
                "accesstoken", "password", "token"):
        for i, c in enumerate(lab):
            if c not in "aeo" or i == 0:
                continue
            mut = lab[:i] + "\u0565" + lab[i + 1:]
            forms.append(mut[0].upper() + mut[1:])
            forms.append("".join(
                ch.upper() if ch.isascii() else ch
                for ch in mut))
    for lab in ("apikey", "clientsecret", "accesstoken"):
        comps = _LABEL_COMPONENTS[lab]
        joined = {
            "_".join(comps): (
                lambda s: "".join(
                    ch.upper() if ch.isascii() else ch
                    for ch in s),
                lambda s: "_".join(
                    p[:1].upper() + p[1:]
                    for p in s.split("_"))),
            comps[0] + "".join(
                c[:1].upper() + c[1:]
                for c in comps[1:]): (
                lambda s: s,
                lambda s: s[:1].upper() + s[1:]),
        }
        for base, patterns in joined.items():
            for i, c in enumerate(base):
                if i <= len(comps[0]) \
                        or c.lower() not in "aeo":
                    continue
                mut = base[:i] + "\u0565" + base[i + 1:]
                forms.extend(pat(mut) for pat in patterns)
    return forms


@_SPLIT_XFAIL
@pytest.mark.parametrize("lab", _split_esc_case_labels())
@pytest.mark.parametrize(
    "channel", ["prose", "parsed", "comment"])
def test_split_pin_esc_case_residual_homoglyph(lab, channel):
    # B-ESC-R54(i): case x residual Armenian homoglyph.
    if channel == "prose":
        assert _prose_ids(f"{lab}=hunter2x")
    elif channel == "parsed":
        assert _parsed_string_ids(lab, "hunter2x")
    else:
        assert _comment_ids(f"# {lab}: hunter2x")


def _split_esc_entry_forms():
    # Entry-regex homoglyphs, generated by entry keyword
    # x vowel position (a/e/o -> U+0565, i -> U+056B).
    # B-PIN-R54S dimensions: a -> U+0561
    # (--p\u0561ssword family), entry keyword Title /
    # UPPER case x the same vowel mutation
    # (B\u0565arer family), and s-run -> U+057D run
    # (sshpa\u057d\u057d family).
    forms = []
    entries = (("sig", "?{}=hunter2x"),
               ("sig", "#{}=hunter2x"),
               ("password", "--{} hunter2x"),
               ("api_key", "--{} hunter2x"),
               ("bearer", "{} hunter2x"),
               ("basic", "{} hunter2x"),
               ("sshpass", "{} -p hunter2x"))

    def vowel_mut(kw, tmpl):
        out = []
        for i, c in enumerate(kw):
            if c.lower() in "aeo":
                out.append(tmpl.format(
                    kw[:i] + "\u0565" + kw[i + 1:]))
            elif c.lower() == "i":
                out.append(tmpl.format(
                    kw[:i] + "\u056b" + kw[i + 1:]))
        return out

    for kw, tmpl in entries:
        forms.extend(vowel_mut(kw, tmpl))
        for i, c in enumerate(kw):
            if c == "a":
                forms.append(tmpl.format(
                    kw[:i] + "\u0561" + kw[i + 1:]))
        for cased in (kw[:1].upper() + kw[1:], kw.upper()):
            forms.extend(vowel_mut(cased, tmpl))
        i = 0
        while i < len(kw):
            if kw[i] != "s":
                i += 1
                continue
            j = i
            while j < len(kw) and kw[j] == "s":
                j += 1
            forms.append(tmpl.format(
                kw[:i] + "\u057d" * (j - i) + kw[j:]))
            i = j
    return list(dict.fromkeys(forms))


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", _split_esc_entry_forms())
def test_split_pin_esc_entry_regex_homoglyph(form):
    # B-ESC-R54(ii): entry-regex homoglyphs.
    assert _prose_ids(form)


def _split_mc_forms():
    # Mc combining mark inside the label, generated by
    # label x insertion position.
    forms = []
    for lab in ("secret", "apikey", "password", "token"):
        for i in range(1, len(lab)):
            forms.append(lab[:i] + "\u093e" + lab[i:])
    return forms


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", _split_mc_forms())
def test_split_pin_esc_mc_mark(form):
    # B-ESC-R54(iii): Mc combining mark inside the label.
    assert _prose_ids(form + "=hunter2x")


def _split_fb_forms():
    # Comment numeric forms, generated by family:
    # digit-letter-digit, camel segment + digit, and
    # product name + digit. All are legal prose that is
    # currently false-blocked.
    forms = []
    for d1 in (2, 4, 8, 60, 120, 240, 720, 1080, 1440):
        for letter in "Kp":
            for d2 in (30, 60, 120):
                forms.append(f"{d1}{letter}{d2}")
    for seg in ("PCIe", "WiFi", "NVMe", "X86"):
        for d in (2, 4, 6, 7, 64):
            forms.append(f"{seg}-{d}")
        # B-PIN-R54S: dot-version form (PCIe-4.0
        # family), camel segment x dot version.
        for major in (2, 4, 6, 7):
            for minor in (0, 1, 2):
                forms.append(f"{seg}-{major}.{minor}")
    forms.append("SARS-CoV-2")
    forms.append("Wi-Fi-7")
    for name in ("iPhone", "Pixel", "GalaxyS",
                 "MacBook", "Surface", "ThinkPad"):
        for d in (8, 9, 14, 15, 24):
            forms.append(f"{name}{d}")
    return forms


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", _split_fb_forms())
def test_split_pin_fb_comment_numeric(form):
    # B-FB-R54: comment numeric forms are legal prose but
    # currently false-blocked; expected legal.
    assert _comment_ids(f"# NOTE: {form} guide ready") == set()


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", [
    "api\u0130key", "client\u0130secret",
    "access\u0130token", "\u0130password", "s\u0130g",
    "apiI\u0307key",
])
def test_split_pin_esc_turkish_dotted_capital(form):
    # Preview face: U+0130 folds to a camel boundary and
    # the label escapes; expected blocked.
    assert _prose_ids(form + "=hunter2x")


@_SPLIT_XFAIL
@pytest.mark.parametrize("form", [
    "caf\u00e9", "r\u00e9sum\u00e9", "na\u00efve",
    "fa\u00e7ade", "jalape\u00f1o",
    "sm\u00f6rg\u00e5sbord",
])
def test_split_pin_fb_comment_diacritic(form):
    # Preview face: diacritic prose in comments is legal
    # but currently false-blocked; expected legal.
    assert _comment_ids(f"# NOTE: {form} guide ready") == set()


@_SPLIT_XFAIL
@pytest.mark.parametrize("ch", ["\ua717", "\ua719"])
@pytest.mark.parametrize("ws", [" ", "\u00a0", "\t", ""])
def test_split_pin_sep_dot_bar(ch, ws):
    # B-SEP-R54b: dot-bar Lm forms stay limitation pins
    # (with the Lm/Lo residual family), not root-fixed.
    assert _prose_ids(f"password{ws}{ch}hunter2x")
