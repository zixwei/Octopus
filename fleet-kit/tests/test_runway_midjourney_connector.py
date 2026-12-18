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
#   not the words a reviewer happened to name), or a
#   productive -oid/-aid coinage whose stem is not a
#   free word, prefix or combining form (alkaloid,
#   cannabinoid, postpaid, bridesmaid; testoid,
#   testaid, microoid, photoaid never qualify);
# - stem eligibility overrides the lexicon: stripping
#   the -id tail must not leave a free-standing word
#   or prefix stem (monoid, camelid, oceanid,
#   productid are stem+id, not cover), however the
#   fold reads (leet t3stid, rot13 grfgvq same);
# - attachment: a segment containing an ordinary -id
#   word with junk attached (x, s, a second copy, a
#   free word: validxid, acidacidid, theacidoid) is
#   not itself an ordinary word.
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
    "hearing", "band",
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
_COMBINING_STEMS = frozenset((
    "astro cosmo cyto dermato entero gastro hepato hemo immuno magneto "
    "mechano morpho neuro osteo patho pharmaco physio psycho rhino thermo "
    "xero hydro pyro chromo baro electro "
).split())
_BAD_CLUSTERS = ("xm", "xv", "xx")


def _word_shape(word):
    """Ordinary English word shape: alphabetic,
    vowel-bearing (y vocalic in hybrid / pyramid /
    typhoid), consonant runs of at most three with no
    junk cluster (xvalid xv, xmid xm),
    vowel runs of at most three (hyoid)."""
    if not word.isalpha() or len(word) < 3:
        return False
    if not any(ch in "aeiouy" for ch in word):
        return False
    if any(cluster in word for cluster in _BAD_CLUSTERS):
        return False
    for run in re.findall(r"[^aeiouy]+", word):
        if len(run) > 3:
            return False
    for run in re.findall(r"[aeiouy]+", word):
        if len(run) > 3:
            return False
    return True


def _ordinary_id_word(word):
    """Whole folded segment is an ordinary -id/-aid/-oid
    word, by the lexicon-backed discriminator above.
    One predicate, every view: leet/rot13 folds are
    judged by the same stem eligibility, so a folded
    junk stem (t3stid, grfgvq) earns no cover."""
    if len(word) < 3 or not word.endswith("id"):
        return False
    stem = word[:-2]
    # Stem eligibility first: a free word or prefix stem
    # glued to id is junk, lexicon entry or not (monoid,
    # testid, helloid, userid, microoid via micro+id
    # spelling microid, validid, theid, antiid).
    if len(stem) >= 4 and stem in _FREE_STEMS:
        return False
    if (
        (word.endswith("oid") or word.endswith("aid"))
        and word not in _STEM2_EXEMPT
        and (
            word[:-3] in _FREE_STEMS
            or word[:-3] in _COMBINING_STEMS
        )
    ):
        return False
    if word in _ID_LEXICON:
        return True
    # Attachment: an ordinary -id word inside the segment
    # with junk around it (validxid, acidacidid,
    # theacidoid, braidbraidid) is not an ordinary word.
    # Only productive -oid/-aid coinages reach here, and
    # none of them contains a whole -id word.
    for start in range(len(word) - 3):
        for stop in range(start + 4, len(word) + 1):
            if word[start:stop] in _ID_LEXICON:
                return False
    # Productive -oid/-aid: a novel scientific/compound
    # coinage whose stem (tail stripped) is not a free
    # word, prefix or combining form, ends in a
    # consonant and keeps ordinary word shape
    # (alkaloid, granuloid, postpaid, overlaid).
    # Plain -id is not productive: blorpid, testid and
    # every junk stem stay blocked.
    if not (word.endswith("oid") or word.endswith("aid")):
        return False
    stem = word[:-3]
    if len(stem) < 3 or stem[-1] in "aeiou":
        return False
    if stem in _FREE_STEMS or stem in _COMBINING_STEMS:
        return False
    if len(word[:-2]) >= 4 and word[:-2] in _FREE_STEMS:
        return False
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


def _mj_token_present(compact, targets=("midjourney", "idjourney", "mj"),
                      boundaries=None, seg_texts=None,
                      seg_offsets=None, strict=False):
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
        for sep in (" ", "")
    ]
    + [
        ("image.json", raw)
        for stem in _JUNK_STEMS[:38]
        for tail in ("id", "oid", "aid")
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
