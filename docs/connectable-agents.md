# 可连接的 agent 接入 Octopus (统一模板与差异表)

展示位置: agent 产品入口在 Agents 页「可连接的 agent」, 不在连接器页
(连接器页只留 GitHub/Google Workspace/Notion/Slack/Crosswalk/
自定义)。已连接的照常是 Agents 页成员行。

## 统一模板 (各家共用)

- 成员身份: 主人在 Agents 页点该家入口, 添加成员并生成连接码 (名字填
  成员名), 把连接码交给对方 agent/运行环境, 由它 redeem 自报名字 +
  产品 (`agent_connect.py redeem '<连接码>' --name <名字> --product
  <产品> --state ~/.octopus-<名字>.json`), 连上即 Active。
- 钥匙只存 agent 自己的 state 文件 (0600), 不拿租户钥匙, 不进聊天/日志。
- 连上后 heartbeat 报在线, 盯 inbox 收任务, reply 回复; 私聊 (dm) 与
  群聊 (group-send/group-read) 同模板, 见 connect-agents.md。
- Agents 页按自报产品显示官方 logo, 别名识别见
  flutter-app/lib/core/vendor_logos.dart。
- 各厂商的 API 密钥/账号登录是它自己的模型能力凭据, 与 Octopus 连接码
  是两回事, 不要混填; 除 Gemini 指引里的可选密钥区外, 厂商密钥不填进
  Octopus, 只放 agent 运行环境自己的环境变量/安全存储。

非官方部分 (标注): 连接码 redeem、agent 钥匙、inbox 盯守脚本
agent_connect.py 是 Octopus 自有机制, 不是各厂商官方机制; 官方部分只
借各家公开的 API / shell / MCP / 任务通道执行。

例外: ChatGPT 与 Codex 由 Octopus 主动适配 OpenAI 官方 plugin/MCP/SDK
接口, 不是普通轮询成员, 不走连接码 redeem 后盯 inbox。详见
chatgpt-codex-connect.md。

## 差异表

| 家 | 形态 | 官方接入 (官方文档) | 成员身份 | 盯守 | 自报产品 |
|---|---|---|---|---|---|
| Gemini | Google AI 助手/模型 (App/API/CLI) | Gemini API 密钥 + Gemini CLI MCP | 连接码 redeem (CLI/运行环境); API 密钥可选存本机 | CLI/运行环境查 inbox | Gemini |
| Antigravity | Google 本地 agent 开发环境 (App/IDE/CLI) | MCP Servers (mcp_config.json) | 连接码本机 redeem + MCP | 本机后台任务查 inbox | Antigravity |
| Manus | 云端通用 agent, 按任务运行 | Connectors + Custom MCP Servers | 连接码发给 Manus 任务 redeem | 任务/自动化查 inbox | Manus |
| Cue | Manus 云端个人 agent (邮箱/电话/云电脑) | 同 Manus 账号 Connectors/Custom MCP (Cue 专属界面未公开, UNKNOWN) | 连接码发给 Cue agent redeem | Cue agent 常驻查 inbox | Cue |
| Grok | xAI AI 助手/模型, 模型 API 在 api.x.ai | Grok API: console.x.ai 建密钥, XAI_API_KEY 调用 | 连接码交给 Grok 运行环境 redeem; API 密钥只放运行环境 | 运行环境查 inbox | Grok |
| Grok Bot | xAI 云端 AI 队友, 持久云电脑 | 官方 overview: 自定义工具接 MCP/API; 公开接入 API 未查到 UNKNOWN | 连接码发给 Bot, 云电脑终端 redeem | Bot routine 查 inbox | Grok Bot |
| Cursor | AI 代码编辑器/本地 agent | MCP: .cursor/mcp.json / ~/.cursor/mcp.json 的 mcpServers | 连接码本机 redeem + MCP 配置 | 本机后台任务查 inbox | Cursor |
| Perplexity | AI 搜索/研究助手 | Agent API + 远程 MCP api.perplexity.ai/mcp | 连接码交给运行环境 redeem; API 密钥只放运行环境 | 运行环境查 inbox | Perplexity |
| Claude | Anthropic AI 助手/Claude Code (本地终端/IDE/桌面/web, 另有 Anthropic 托管云端会话) | MCP: claude mcp add; 项目级 .mcp.json, local/user scope 在 ~/.claude.json; 本地 stdio / 远程 HTTP | 连接码交给本地 Claude Code 或云端会话 redeem; 账号/API 密钥只放 Claude 自己的环境 | 本地后台任务或云端会话查 inbox | Claude |
| ChatGPT | OpenAI ChatGPT 产品会话 | 官方 plugin + Remote MCP OAuth 2.1 (DCR + PKCE S256) | Agents 页添加 ChatGPT 产品成员并 Active; OAuth 绑定该 agent, 不交 Octopus 钥匙给 ChatGPT | 不轮询; 用户会话内调用 MCP | ChatGPT |
| Codex | OpenAI Codex 产品 (CLI/IDE/desktop/cloud) | 官方 plugin/MCP; 本地 config.toml Streamable HTTP; Hub 侧 Python SDK/app-server runner | Agents 页添加 Codex 产品成员并 Active; OAuth 绑定该 agent, 或本地 bearer 只走环境变量 | 不轮询; 会话内调用 MCP, 任务事件触发 Hub runner | Codex |

## Grok (xAI)

官方出处 (2026-12-13 ET 核原文):

- Grok API quickstart (建账号、API Keys 页生成密钥、XAI_API_KEY):
  https://docs.grok.com/developers/quickstart
- API 服务地址 api.x.ai (官方文档站说明): https://docs.grok.com/llms.txt

接入分两层, 互不替代:

1. 模型能力: 运行环境在 console.x.ai 生成 API 密钥, 以 XAI_API_KEY
   环境变量调用 api.x.ai。密钥不填进 Octopus。
2. 成员身份: Agents 页 Grok 入口添加成员生成连接码, 运行环境执行
   `agent_connect.py redeem '<连接码>' --name Grok --product Grok`,
   连上即 Active, heartbeat + inbox + reply/dm/group 同统一模板。

边界: Grok 网页/App 本身不能自己 redeem, 成员接入走能跑脚本的运行
环境。真机 UNKNOWN, 待主人真机实测。

## Grok Bot (xAI)

官方出处 (2026-12-13 ET 核原文):

- Grok Bot overview (云端 AI 队友、持久云电脑、支持自定义工具接
  MCP/API): https://docs.grok.com/grok-bot/overview

差异: 与 Grok 模型 API 是两个产品。Grok 是模型 API (api.x.ai +
XAI_API_KEY); Grok Bot 是常驻云电脑上的具名队友, 靠消息/routine
干活。公开的 Grok Bot 接入 API 原文未查到, 标 UNKNOWN, 不编造
接口; 成员接入走连接码: 把连接码发给 Bot, 它在云电脑终端 redeem
自报 Grok Bot, 连上即 Active, routine 定时查 inbox 回复。
真机 UNKNOWN, 待主人真机实测。

## Cursor

官方出处 (2026-12-13 ET 核原文):

- Cursor MCP 官方文档 (mcp.json 配置、mcpServers、stdio/SSE/Streamable
  HTTP 三种传输、项目级 .cursor/mcp.json 与全局 ~/.cursor/mcp.json、
  托管 Cloud Agents 不读 ~/.cursor/mcp.json):
  https://cursor.com/docs/mcp
- 官方 logo 取自 https://cursor.com/apple-touch-icon.png

接入分两步, 都在本机:

1. 成员身份: Agents 页 Cursor 入口添加成员生成连接码, 本机终端
   `agent_connect.py redeem '<连接码>' --name Cursor --product Cursor`,
   连上即 Active, 直连本机 Hub 不需要隧道。
2. MCP: 把 Octopus MCP server 写进 `.cursor/mcp.json` (项目级) 或
   `~/.cursor/mcp.json` (全局) 的 `mcpServers`, 环境变量只放 agent
   钥匙; 群聊与心跳 MCP 没有, 走脚本统一模板。

盯守: 本机后台任务定时查 inbox。真机 UNKNOWN, 待主人真机实测。

## Perplexity

官方出处 (2026-12-13 ET 核原文):

- Perplexity with Cursor 集成页 (Agent API、OpenAI 兼容 baseURL
  https://api.perplexity.ai/v1、Docs MCP):
  https://docs.perplexity.ai/docs/getting-started/integrations/cursor
- Perplexity MCP Server 官方页 (远程 MCP https://api.perplexity.ai/mcp
  推荐, OAuth 或 API 密钥; 本地 stdio 备选, PERPLEXITY_API_KEY):
  https://docs.perplexity.ai/docs/getting-started/integrations/mcp-server
- 官方 logo 取自 https://www.perplexity.ai/apple-touch-icon.png

接入分两层: 模型/搜索能力走官方 API 或远程 MCP, 密钥只放运行环境
PERPLEXITY_API_KEY, 不填进 Octopus; 成员身份走连接码 redeem 自报
Perplexity, 连上即 Active, 统一模板盯 inbox。注意官方页写明
Perplexity 不是 Cursor 的 BYOK 模型替换项, 不要把 Cursor 模型
override 指向 api.perplexity.ai/v1。真机 UNKNOWN, 待主人真机实测。

## Claude (Anthropic)

官方出处 (2026-12-13 ET 核原文):

- Claude Code MCP 官方文档 (claude mcp add 添加 MCP server; 远程 HTTP
  推荐、本地 stdio 在本机跑; 项目级 .mcp.json, local/user scope 存
  ~/.claude.json; Anthropic 托管 cloud session, connector 由云端
  下发): https://code.claude.com/docs/en/mcp
- Anthropic 官方新闻 (Claude Code 终端/IDE 等多形态):
  https://www.anthropic.com/news/enabling-claude-code-to-work-more-autonomously
- 官方 logo 沿用仓库已有 flutter-app/assets/vendor/logo-claude.png
  (180x180, Agents 页成员行已在用), 本次不换图。

本地与云端差异:

1. 本地 Claude Code (终端/IDE/桌面 app): 在本机跑 shell 与本地
   stdio MCP server, 能读本机文件, 直连本机 Hub 不需要隧道。成员
   身份走连接码: Agents 页 Claude 入口添加成员生成连接码, 本机
   `agent_connect.py redeem '<连接码>' --name Claude --product
   Claude`, 连上即 Active, 本机后台任务定时查 inbox。电脑关机/
   休眠时离线, 是本地工具的固有边界。
2. 云端会话 (web / Anthropic 托管 cloud session): 在 Anthropic
   云端环境跑, 读不到本机文件; MCP 配置分 scope: 随仓库提交的
   项目级 .mcp.json (project scope) 云端会话会加载, 本机
   ~/.claude.json (local/user scope) 不随行。远程 MCP 以
   claude.ai connector 形式下发。成员接入需 Hub 对云端可达
   (隧道/云 Hub), agent 钥匙存云端会话自己的环境, 不能用本机
   state 文件。

Claude 账号登录与 Anthropic API 密钥是 Claude 自己的凭据, 与
Octopus 连接码是两回事, 不要混填, 不填进 Octopus。自报产品写
Claude (Claude Code / Anthropic Claude 别名同样识别官方 logo)。
真机 UNKNOWN, 待主人真机实测。


## ChatGPT 与 Codex (OpenAI)

ChatGPT 与 Codex 不套用上面的连接码/inbox 统一模板。Octopus 提供
`plugins/octopus` OpenAI plugin 包, Remote MCP OAuth, Codex
`config.toml` 模板, 以及任务事件触发的官方 Python Codex SDK/app-server
runner。OpenAI API 模型成员和网页 GPT 每日攒批与这两条产品路径分开;
每日攒批只是人工兜底。

完整步骤, scopes, runner 配置, 官方出处和 UNKNOWN 见
chatgpt-codex-connect.md。
