# Grok / Grok Bot / Cursor 官方适配

原则: Octopus 主动适配三家的官方接口, 与 ChatGPT/Codex 同标准。三家
都不是普通轮询成员, 不走连接码 redeem 后盯 inbox, 也不靠 routine
定时查收件箱。连接码只由主人在激活成员时本人使用 (见共同前提),
不交给 Grok/Grok Bot/Cursor 自己去 redeem。

## 身份分类必须分开

| 类别 | 官方接口 | 谁触发 | 身份与凭据 | 不是什么 |
|---|---|---|---|---|
| Grok 产品 connector | grok.com/connectors 自定义 MCP connector | 用户在 Grok 会话中调用 | OAuth token 绑定一个 Active Grok agent | 不是 Octopus 任意唤醒私人 Grok 对话 |
| Grok xAI API runner | Responses API remote MCP tool (`type: mcp`) | Octopus 任务/群聊事件触发 Hub | Hub 环境 `XAI_API_KEY` + MCP bearer | 不是 Grok 产品会话, 也不是通用 chat-completions API 成员 |
| Grok Bot connector | Connect apps 自定义 connector (Remote HTTPS) | 用户/Bot 在 Grok Bot 会话中调用 | OAuth 2.1 + PKCE + DCR, token 留在 connector backend | 不是 routine 查 inbox; 公开的 Bot 唤醒 API 未查到, 不编造 |
| Cursor 编辑器/CLI | `.cursor/mcp.json` / `~/.cursor/mcp.json` | 用户在 Cursor 会话中调用 | OAuth, 或本机 stdio 的 agent 钥匙 | 不是本机后台任务查 inbox |
| Cursor Cloud Agents runner | Cloud Agents API v1 (public beta) | Octopus 任务/群聊事件触发 Hub | Hub 环境 `CURSOR_API_KEY`, 可选 inline MCP bearer | 不是 Cursor 编辑器; 编辑器内人工配合没有可调用接口 |
| 通用 API 模型成员 | OpenAI 兼容 `/chat/completions` 适配器 | Hub 按准实时档调用 | API key 走密钥库或专用环境变量 | 不是以上任何产品路径 |
| 连接码 + inbox 盯守 | Octopus 自有机制 | agent 自己轮询 | agent 钥匙 | 只是通用兜底, 不是官方适配 |

## 共同前提

1. 先激活一个对应产品 (`Grok` / `Grok Bot` / `Cursor`) 的 Active
   成员。产品会话自己不会来 redeem 连接码, 激活由主人在桌面端完成:
   Agents 页添加成员时选对应产品, 桌面端生成连接码
   (`POST /connect-codes`, 预填 `agent_id`/`name`, `vendor` 填产品名),
   再由主人本人 redeem (`POST /connect/redeem`, `product` 填同一
   产品名), 成员即 Active 且产品落库。redeem 发的 agent key 只由
   主人保管 (授权页绑定、runner bearer 都用它), 不交给产品会话;
   产品会话只拿到 OAuth token。OAuth 和 runner 都只绑定已注册且
   Active 的 agent。
2. 远程 MCP 路径需要 Hub 有稳定公开 HTTPS origin, 且 Hub 环境设置
   `AI_FLEET_HUB_PUBLIC_URL=https://your-hub.example` (只填 origin)。
   MCP resource 是 `https://your-hub.example/mcp`。未配置或不是
   HTTPS 时 OAuth discovery fail closed; vendor 云端也连不上 loopback。
3. 模板里的 `https://octopus.example.com` 是占位地址, 使用前替换为
   自己的 Hub origin。不要把私人 Hub 地址、tenant key、agent key、
   OAuth token 或 client secret 提交回仓库。

## Grok 产品: 自定义 MCP connector

官方出处 (2026-12-16 核):

- Connector 管理 (New Connector → Custom, 填 MCP server URL 完成
  认证; Business/Enterprise 须管理员先在 console.x.ai 预置):
  https://docs.grok.com/grok/connector-management

步骤: grok.com/connectors 新建 Custom connector, Server URL 填
`https://your-hub.example/mcp`, 按页面完成认证; Hub 授权页核对现有
tenant/agent 钥匙并绑定已激活的 Grok agent, 只批准需要的 scopes
(`octopus:read` 起步)。填表参考
`fleet-kit/templates/grok-connector.json` (不是导入文件, Octopus
没有注册任何 app id)。

边界: connector 让 Grok 在用户会话中原生调用 Octopus 工具, 不等于
Octopus 能任意唤醒私人 Grok 对话。Grok 产品 connector 的 OAuth
细节官方页未展开, 真账号验证 UNKNOWN。

## Grok xAI API runner (Hub 事件触发)

官方出处 (2026-12-16 核):

- Remote MCP tools (`type: mcp`, `server_url`, `server_label`,
  `allowed_tools`, `authorization`; 只支持 Streamable HTTP/SSE;
  `require_approval`/`connector_id` 不支持):
  https://docs.x.ai/developers/tools/remote-mcp

Hub 在任务指派/群聊提及事件到达时调用
`POST https://api.x.ai/v1/responses`, 把 Octopus Remote MCP 作为
remote MCP tool 交给 xAI; xAI 自己连 MCP 并调用工具, 最终回复写回
Octopus 任务。Grok 不轮询 Octopus。

因为 xAI 没有 approval gate, `allowed_tools` 默认只有只读工具
(profile/agent/task/message/event/delivery/approval/group/handoff/
blackboard 读取)。写工具必须同时显式 opt-in; `send_task` 派单工具
永不暴露给这个 runner。

Hub 环境 (全部显式开启才生效, 缺一项 run 明确失败, 不冒充已执行):

```bash
AI_FLEET_GROK_RUNNER_ENABLED=1
AI_FLEET_GROK_AGENT_IDS=<grok agent id, 逗号分隔>
AI_FLEET_GROK_MODEL=<支持 remote MCP 的模型>
XAI_API_KEY=<只放 Hub 环境>
AI_FLEET_GROK_MCP_BEARER=<绑定 agent 的钥匙或 OAuth access token, 只放 Hub 环境>
# 可选: AI_FLEET_GROK_ALLOWED_TOOLS=get_profile,get_task,...
# 可选写工具: AI_FLEET_GROK_ALLOW_WRITE=1 (同时把写工具写进 allowlist)
# 可选: AI_FLEET_GROK_TIMEOUT_SECONDS=300
```

## Grok Bot: Connect apps 自定义 connector

官方出处 (2026-12-16 核):

- 自定义 connector (Connect apps → Add a custom connector; Remote
  HTTPS 填 Server URL, 可选 HTTP headers 与 OAuth Client ID/Secret;
  或 Command): https://docs.grok.com/grok-bot/computer-and-apps
- MCP 支持 (Streamable HTTP; OAuth 2.1 + PKCE + refresh, 支持
  预注册 client 与 DCR; structuredContent/outputSchema/annotations;
  token 留在 connector backend, 不暴露给 Bot 电脑):
  https://docs.grok.com/grok-bot/mcp

步骤: Grok Bot 的 Connect apps 里 Add a custom connector, Type 选
Remote HTTPS, Server URL 填 `https://your-hub.example/mcp`,
Client ID/Secret 留空走 DCR (Hub 只发 public client, 不发 client
secret); Hub 授权页绑定已激活的 Grok Bot agent。填表参考
`fleet-kit/templates/grok-bot-connector.json` (不是导入文件)。
Bot 之后在自己会话里原生调用 Octopus 工具, 不靠 routine 查 inbox。

边界: 公开的 Grok Bot 唤醒/派单 API 未查到 (UNKNOWN), Octopus
不编造接口; Hub 不能主动唤醒某个 Bot 会话, 触发靠用户或 Bot 自己
的会话。真账号验证 UNKNOWN。

## Cursor 编辑器/CLI: mcp.json

官方出处 (2026-12-16 核):

- MCP 配置 (项目级 `.cursor/mcp.json`, 全局 `~/.cursor/mcp.json`,
  顶层键 `mcpServers`; 远程 `url` 或本地 stdio `command`, `headers`
  认证): https://docs.grok.com/build/agents-window/help/customization/mcp
  (原 Cursor 文档站同页)

远程 (推荐): 把 `fleet-kit/templates/cursor-mcp-remote.json` 的
`octopus` 条目合并进 `.cursor/mcp.json` 或 `~/.cursor/mcp.json`,
替换 Hub origin, 在 Cursor 里完成 OAuth, 绑定已激活的 Cursor agent。

本地 stdio: 用 `fleet-kit/templates/cursor-mcp-local.json`, 指向本机
`fleet-kit/mcp_server.py`; agent 钥匙只放本机配置, 不提交仓库。

边界: 电脑关机/休眠或 Cursor 未开时编辑器路径离线; 编辑器内人工
配合没有可调用接口, 只能靠 MCP 工具在会话内配合。托管 Cloud
Agents 不读 `~/.cursor/mcp.json`, 走下面的 runner。

## Cursor Cloud Agents runner (Hub 事件触发)

官方出处 (2026-12-16 核):

- Cloud Agents API v1 endpoints (public beta; `POST /v1/agents` 建
  agent 并排首个 run, `POST /v1/agents/{id}/runs` 跟进,
  `GET /v1/agents/{id}/runs/{runId}` 读终态,
  `GET .../runs/{runId}/stream` SSE 事件流; run 状态
  CREATING/RUNNING/WAITING_FOR_BACKGROUND_WORK/FINISHED/ERROR/
  CANCELLED/EXPIRED; inline `mcpServers` 支持 headers 或 OAuth auth;
  Basic/Bearer 认证; webhooks 未上 v1):
  https://docs.grok.com/build/agents-window/cloud-agent/api/endpoints

Hub 在任务指派/群聊提及事件到达时建 cloud agent (同一 Octopus
任务的后续事件在同一 agent 上开 follow-up run), 流式收 SSE 事件
写入账本, 终态结果与 branch/PR 链接写回 Octopus 任务。stream
过期 (410) 时改读 Get A Run 终态, 不猜结果。Cursor 不轮询
Octopus inbox; Hub 等的是 Cursor 自己的 run 事件流。

Hub 环境 (全部显式开启才生效, 缺一项 run 明确失败):

```bash
AI_FLEET_CURSOR_RUNNER_ENABLED=1
AI_FLEET_CURSOR_AGENT_IDS=<cursor agent id, 逗号分隔>
CURSOR_API_KEY=<只放 Hub 环境>
AI_FLEET_CURSOR_REPO_URL=https://github.com/<owner>/<repo>
# 可选: AI_FLEET_CURSOR_STARTING_REF=main
# 可选: AI_FLEET_CURSOR_MODEL=<GET /v1/models 的模型 id>
# 可选: AI_FLEET_CURSOR_AUTO_CREATE_PR=1 (默认不开 PR, 只推分支)
# 可选 inline MCP: AI_FLEET_CURSOR_MCP_BEARER=<绑定 agent 的钥匙或 OAuth token>
#   设置后 cloud agent 带 Octopus Remote MCP (http + Authorization header);
#   AI_FLEET_CURSOR_REQUIRE_MCP=1 时缺 bearer 直接失败
# 可选: AI_FLEET_CURSOR_TIMEOUT_SECONDS=3600
```

## 账本与防重复

两个 runner 共用 `vendor_threads` / `vendor_runs` / `vendor_events`
账本: 一任务一外部 thread/agent 映射, run 先原子 claim
(queued → running) 才派发, 终态 run 的 job 重试不重复派发
(Cursor 重复派发会多推分支/PR, Grok 重复派发会多花 API 额度)。
事件 payload 入账前脱敏截断; 密钥不入账本、不进日志、不进消息。

已配置 runner 的 agent 不会再落到通用 chat-completions API 适配器
冒充执行; runner 配置检查失败时 fail closed。

## UNKNOWN

- 真 Grok / Grok Bot / Cursor 账号的 connector 安装、OAuth 登录与
  工具调用未实测, 待主人真账号验证。
- Grok 产品 connector 的 OAuth 细节官方页未展开。
- xAI `authorization` 是否自动加 `Bearer ` 前缀官方未写明; runner 按
  `Bearer <token>` 发送 (Hub 侧认这个形态), 真账号实测时核对。
- xAI runner 与 Cursor Cloud Agents runner 未用真 API key 实跑;
  测试用 fake transport 验证请求形态、事件账本与回写。
- Cursor Cloud Agents API v1 是 public beta, 接口可能变更。
- Grok Bot 公开唤醒/派单 API 未查到; Hub 主动唤醒 Bot 会话无
  官方路径。
