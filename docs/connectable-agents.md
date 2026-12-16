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
  是两回事, 不要混填; 厂商密钥不填进 Octopus (Gemini 旧密钥入口已
  移除, 只留已存密钥删除), 只放 agent 运行环境自己的环境变量/安全存储。

非官方部分 (标注): 连接码 redeem、agent 钥匙、inbox 盯守脚本
agent_connect.py 是 Octopus 自有机制, 不是各厂商官方机制; 官方部分只
借各家公开的 API / shell / MCP / 任务通道执行。

例外: ChatGPT 与 Codex 由 Octopus 主动适配 OpenAI 官方 plugin/MCP/SDK
接口, 不是普通轮询成员, 不走连接码 redeem 后盯 inbox。详见
chatgpt-codex-connect.md。Grok / Grok Bot / Cursor 同标准: Octopus
主动适配官方 connector/MCP/API, 不走连接码 redeem 后盯 inbox。详见
grok-cursor-connect.md。

## 差异表

| 家 | 形态 | 官方接入 (官方文档) | 成员身份 | 盯守 | 自报产品 |
|---|---|---|---|---|---|
| Gemini | 本体未支持 (App 历史/任务无官方通道带入) | 无本体通道; API 密钥/chat 只是模型 | 连接码 redeem 只是通用成员兜底, 自报无握手 | CLI/运行环境查 inbox (通用成员) | Gemini |
| Antigravity | 本体引导未握手 (本地 agent 开发环境) | MCP Servers (mcp_config.json) | 连接码 + 本机 MCP, 自报无握手 | Antigravity 会话/后台任务查 inbox | Antigravity |
| Manus | 本体引导未握手 (云端通用 agent) | Connectors + Custom MCP Servers | 连接码发给 Manus 任务本体 redeem, 无账号/任务握手 | 任务/自动化查 inbox | Manus |
| Cue | 本体引导未握手 (云端个人 agent) | 同 Manus 账号 Connectors/Custom MCP (Cue 专属界面未公开, UNKNOWN) | 连接码发给 Cue agent 本体 redeem, 无身份握手 | Cue agent 常驻查 inbox | Cue |
| Grok | xAI AI 助手/模型 (产品会话 + API) | 产品: grok.com/connectors 自定义 MCP connector; 执行: xAI Responses API remote MCP runner | Agents 页添加 Grok 产品成员并 Active; OAuth 绑定该 agent, runner bearer 只走 Hub 环境 | 不轮询; 会话内调用 MCP, 任务事件触发 Hub runner | Grok |
| Grok Bot | xAI 云端 AI 队友, 持久云电脑 | Connect apps 自定义 connector (Remote HTTPS, OAuth 2.1 + PKCE + DCR); 公开唤醒 API 未查到 UNKNOWN | Agents 页添加 Grok Bot 产品成员并 Active; OAuth 绑定该 agent | 不轮询; Bot 会话内调用 MCP | Grok Bot |
| Cursor | AI 代码编辑器/本地 agent + Cloud Agents | 编辑器: .cursor/mcp.json MCP; 执行: Cloud Agents API v1 runner (inline mcpServers, SSE) | Agents 页添加 Cursor 产品成员并 Active; OAuth 绑定该 agent, runner 密钥只走 Hub 环境 | 不轮询; 会话内调用 MCP, 任务事件触发 Hub runner | Cursor |
| Perplexity | AI 搜索/研究助手 | Agent API + 远程 MCP api.perplexity.ai/mcp | 连接码交给运行环境 redeem; API 密钥只放运行环境 | 运行环境查 inbox | Perplexity |
| Claude | Anthropic AI 助手/Claude Code (本地终端/IDE/桌面/web, 另有 Anthropic 托管云端会话) | MCP: claude mcp add; 项目级 .mcp.json, local/user scope 在 ~/.claude.json; 本地 stdio / 远程 HTTP | 连接码交给本地 Claude Code 或云端会话 redeem; 账号/API 密钥只放 Claude 自己的环境 | 本地后台任务或云端会话查 inbox | Claude |
| ChatGPT | OpenAI ChatGPT 产品会话 | 官方 plugin + Remote MCP OAuth 2.1 (DCR + PKCE S256) | Agents 页添加 ChatGPT 产品成员并 Active; OAuth 绑定该 agent, 不交 Octopus 钥匙给 ChatGPT | 不轮询; 用户会话内调用 MCP | ChatGPT |
| Codex | OpenAI Codex 产品 (CLI/IDE/desktop/cloud) | 官方 plugin/MCP; 本地 config.toml Streamable HTTP; Hub 侧 Python SDK/app-server runner | Agents 页添加 Codex 产品成员并 Active; OAuth 绑定该 agent, 或本地 bearer 只走环境变量 | 不轮询; 会话内调用 MCP, 任务事件触发 Hub runner | Codex |

## Grok / Grok Bot / Cursor (官方适配)

三家不套用上面的连接码/inbox 统一模板。Grok 产品与 Grok Bot 走官方
自定义 MCP connector (OAuth 绑定已激活的对应产品 agent), Cursor
编辑器走官方 `.cursor/mcp.json`, 执行侧由 Hub 事件触发官方 runner:
Grok 走 xAI Responses API remote MCP tool (默认只读 allowlist),
Cursor 走 Cloud Agents API v1 (SSE 事件流, 结果与 branch/PR 链接
写回)。通用 API 模型成员与连接码 + inbox 盯守是另外两类, 后者只是
通用兜底, 不是官方适配。

完整步骤, runner 环境变量, 官方出处和 UNKNOWN 见
grok-cursor-connect.md。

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
chatgpt-codex-connect.md。五家本体判定, API 冒充守卫与握手状态
见 native-agent-audit.md: 本体成员不能改成准实时/日询档,
无 OAuth/runner 握手证据显示待本体握手, 不算已连接。


## 最高指令审计线 B (Gemini/Antigravity/Manus/Cue, 2026-12-16 ET)

标准: 适配 agent 本体 = 带用户历史会话/任务, 有 agent 身份/会话
恢复/任务同步/权限审计; 仅 base_url/key/model chat completions 是
API 模型连接器, 不是本体; 无握手 = 假入口。证据: 连接码 redeem 的
产品是自报的, Hub `/connect/redeem` 只验一次性连接码, 不验证
redeem 者真是该产品本体; 四家均无历史会话/任务导入与会话恢复。

| 家 | 判定 | 证据 | 纠偏 |
|---|---|---|---|
| Gemini | API 模型 / 本体未支持 | Agents 页曾有 API 密钥填入口 (只校验模型列表存本机); Hub near_realtime 成员是 chat completions 模型应答; CLI redeem 自报无握手, 不带 App 历史 | 移除填 key 入口 (只留已存删除), form/guide 标本体未支持, API 成员不称 Gemini agent |
| Antigravity | 本体引导未握手 | 官方 MCP 是本体通道, 但终端 redeem 自报即可 Active, 无会话身份握手/历史同步 | 引导改由 Antigravity 会话配 MCP 并盯 inbox, 标未握手不称已适配 |
| Manus | 本体引导未握手 | 连接码交 Manus 任务 + 官方 Custom MCP 是本体路, 但无账号/任务 id 握手, 历史任务未同步 | 标未握手, 真机验证 + 任务同步补齐前不称已适配 |
| Cue | 本体引导未握手 | 连接码交 Cue agent 本体是正路, 但 Cue 专属连接器界面 UNKNOWN, 无身份握手/历史同步 | 标未握手 + UNKNOWN, 不称已适配 |

账号/常驻问题 (Gemini/Antigravity/Manus) 按主人指示本线不管, 只审
适配方向。补齐本体需: 官方 agent 通道握手绑定身份 + 历史会话/任务
同步 + 会话恢复 + 权限审计, 缺一不称本体适配。
