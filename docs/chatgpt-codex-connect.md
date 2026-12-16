# ChatGPT 与 Codex 官方适配

原则: Octopus 主动适配 ChatGPT 和 Codex 的官方接口。两者都不是普通轮询
成员, 不走连接码 redeem 后盯 inbox, 也不靠每日攒批冒充官方适配。

## 四类能力必须分开

| 类别 | 官方接口 | 谁触发 | 身份与凭据 | 不是什么 |
|---|---|---|---|---|
| ChatGPT 产品 plugin | OpenAI plugin + Remote MCP OAuth | 用户在 ChatGPT 会话中调用 | OAuth token 绑定一个 Active Octopus agent | 不是 Octopus 任意唤醒私人 ChatGPT 对话 |
| Codex 产品会话 | OpenAI plugin 或 Codex `config.toml` MCP | 用户在 Codex 会话中调用 | OAuth token, 或本地环境变量中的 agent key | 不是 Codex 轮询 Octopus inbox |
| Codex 产品 runner | 官方 Python Codex SDK/app-server | Octopus 任务/群聊事件触发 Hub | Hub 主机已有 Codex 登录; SDK 可选依赖 | 不是 OpenAI API chat-completions 调用 |
| OpenAI API 模型成员 | OpenAI 兼容 `/chat/completions` 适配器 | Hub 按准实时档调用 | API key 走密钥库或专用环境变量 | 不是 ChatGPT 产品, 也不是 Codex 产品 |
| 网页 GPT 每日攒批 | 人工复制粘贴 | 主人手动领取和回填 | 网页会话本身 | 只是人工兜底, 不是官方适配 |

## 共同前提

1. 先激活一个产品为 `ChatGPT` 或 `Codex` 的 Active 成员。ChatGPT/Codex
   产品会话自己不会来 redeem 连接码, 激活由主人在桌面端完成:
   Agents 页添加成员时选 ChatGPT/Codex, 桌面端生成连接码
   (`POST /connect-codes`, 预填 `agent_id`/`name`, `vendor` 填
   `ChatGPT` 或 `Codex`), 再由主人本人 redeem
   (`POST /connect/redeem`, `product` 填同一产品名), 成员即 Active 且
   产品落库。redeem 发的 agent key 只由主人保管 (授权页可用它绑定),
   不交给 ChatGPT/Codex; ChatGPT/Codex 只拿到 OAuth token。OAuth 和
   runner 都只绑定已注册且 Active 的 agent, 未激活时授权页直接拒绝。
2. ChatGPT 需要 Hub 有稳定公开 HTTPS origin。Hub 环境设置:

   ```bash
   AI_FLEET_HUB_PUBLIC_URL=https://your-hub.example
   ```

   只填 origin, 不带路径。这个值同时是 OAuth issuer 和 MCP resource
   `https://your-hub.example/mcp` 的来源。未配置或不是 HTTPS 时, OAuth
   discovery fail closed 返回 503; 本机 loopback 只供 Codex 本地开发。
3. 核对 discovery:

   ```text
   GET https://your-hub.example/.well-known/oauth-protected-resource
   GET https://your-hub.example/.well-known/oauth-authorization-server
   ```

## ChatGPT / Codex plugin

仓库内插件包在 `plugins/octopus/`:

- `plugin.json` + `mcp.json`: portable Agent Plugins 形态。
- `.codex-plugin/plugin.json` + `.mcp.json`: Codex 兼容形态。
- `skills/octopus-fleet/SKILL.md`: 会话内使用 Octopus 工具。
- `skills/octopus-setup/SKILL.md`: onboarding。
- `.agents/plugins/marketplace.json`: repo-local marketplace 入口。

插件包里的 `https://octopus.example.com` 是占位地址。安装前替换为自己的
Hub origin:

```bash
cd plugins/octopus
python3 scripts/configure_hub.py --hub-url https://your-hub.example
```

脚本只写公开 URL, 不读不存任何密钥。不要把私人 Hub 地址, tenant key,
agent key, OAuth token 或 client secret 提交回仓库。

本变更不发布到 OpenAI plugin directory。本地或 repo marketplace 安装后,
在新 ChatGPT/Codex 会话中调用 `get_profile` 触发 OAuth。

## OAuth 2.1 路径

Hub 实现 MCP authorization 形态:

- Protected resource metadata:
  `/.well-known/oauth-protected-resource` 和
  `/.well-known/oauth-protected-resource/mcp`。
- Authorization server metadata:
  `/.well-known/oauth-authorization-server`。
- 未授权 MCP 请求返回 401 和 `WWW-Authenticate` challenge, 指向 protected
  resource metadata。
- 客户端注册: Dynamic Client Registration (DCR), public client,
  `token_endpoint_auth_method=none`。当前不广告 CIMD, 不接受 confidential
  client secret。
- 授权: authorization code + PKCE `S256` only。redirect URI 必须与 DCR
  注册值逐字相同; 只接受 HTTPS, 或 HTTP loopback 给本地 Codex。
- `resource` 必须逐字等于 canonical `https://your-hub.example/mcp`, 授权码
  和 token 都绑定该 resource。
- 授权页只在 Hub 本站打开。主人输入现有 tenant key 并填写要绑定的
  agent id, 或输入匹配的 agent key, 再批准 scopes。钥匙只在 Hub 校验,
  不发给 ChatGPT/Codex, 不进 OAuth 表。
- 授权码 5 分钟过期且单次使用, 即使 PKCE 或 redirect 校验失败也作废。
- access token 默认 1 小时。refresh token 只发给 DCR 注册了
  `refresh_token` grant 的 client, 默认 30 天并轮换; 未注册该 grant 的
  client 不发 refresh token, refresh 请求直接拒绝。DCR 省略 scope 时
  默认只注册 `octopus:read`。数据库只存 SHA-256 hash。撤销 refresh
  token 会撤销同一 token family; 已撤销 refresh token 被重放也会撤销
  family。授权页明示 client 是自注册未验证名称, 注册了 refresh grant
  时明示持久连接。
- agent-bound credential (OAuth 或 agent key) 的 `get_events` 只返回自己
  参与任务的事件, `list_approvals` 只返回自己 requested/review 的审批;
  tenant credential 才看全 tenant。`tools/list` 按 OAuth scope 过滤。
- token 每次使用都复查 client 未撤销, agent 仍 Active, resource 和
  expiry。agent 被暂停后 token 立即不能再调用 MCP。
- 撤销端点: `POST /oauth/revoke`。

Scopes:

| Scope | 工具范围 |
|---|---|
| `octopus:read` | profile, agent/task/message/event/delivery/approval/group/handoff/blackboard 读取 |
| `octopus:write` | heartbeat, message/reply/group send, task status, runner/handoff/blackboard 写入 |
| `octopus:dispatch` | `send_task` 派任务给其他 agent |

MCP 工具同时声明 `annotations`, `outputSchema`, 成功响应带
`structuredContent`。`get_profile` 带 OpenAI profile metadata, 返回稳定
opaque profile id 和绑定 agent 的显示信息, 不返回 tenant key 或 agent key。

## Codex 本地 config.toml

不用 plugin 时, 把 `fleet-kit/templates/codex-config.toml` 的
`[mcp_servers.octopus]` 表复制到 `~/.codex/config.toml`, 或可信项目的
`.codex/config.toml`, 并替换 Hub origin。

优先 OAuth:

```bash
codex mcp login octopus
```

本地 bearer 备选只用环境变量名:

```toml
[mcp_servers.octopus]
url = "https://your-hub.example/mcp"
auth = "oauth"
# bearer_token_env_var = "OCTOPUS_CODEX_AGENT_KEY"
```

取消注释 `bearer_token_env_var` 时, 在启动 Codex 的环境里设置
`OCTOPUS_CODEX_AGENT_KEY` 为 Octopus agent key。绝不把 key 值写进
`config.toml`, 聊天或 git。这个 bearer 路径是本地 Codex 接入, 不是
ChatGPT 产品认证。

## Hub 侧 Codex runner

任务派给 Codex 成员, 或群聊点名 Codex 成员时, Hub 事件入口把 run 放进
持久 job queue。Codex 不轮询。runner 通过官方 Python SDK 控制本机
Codex app-server:

- 首次为该 Octopus task/agent `thread_start`。
- 后续事件用持久化 thread id `thread_resume`, 在同一 thread 继续 turn。
- Octopus 任务内容以 `ExternalMessage` 传入, 权限低于 system/developer
  instructions。
- `thread.turn(...).stream()` 的事件逐条写回 `codex_events`, 审批状态写回
  `codex_runs.approval_state`。
- 最终回复写回原任务时间线。任务 assignee 是该 Codex agent 时, 成功转
  completed, 失败转 failed 并写明失败原因。
- thread 映射持久化在 `codex_threads`, run 账本在 `codex_runs`。
  run 执行先原子 claim (`queued -> running`), 终态 (completed/failed/
  cancelled) 与已 running 的 run 被 job 重试时直接返回账本行, 不重复
  执行 turn; 失败标记后不向 job queue 抛错, 避免重试复制副作用。

runner 默认关闭, 必须显式配置:

```bash
python3 -m pip install -r fleet-kit/requirements-codex.txt
AI_FLEET_CODEX_RUNNER_ENABLED=1
AI_FLEET_CODEX_AGENT_IDS=codex
AI_FLEET_CODEX_WORKSPACE=/absolute/path/to/workspace
AI_FLEET_CODEX_SANDBOX=read_only
AI_FLEET_CODEX_APPROVAL_MODE=deny_all
# AI_FLEET_CODEX_MODEL=
```

约束:

- agent id 必须在 allowlist, 产品必须是 Codex, 状态必须 Active。
- workspace 必须存在。sandbox 只接受 `read_only` 或显式
  `workspace_write`; Hub 配置不接受 `full_access`。
- approval mode 只接受默认 `deny_all` 或显式 `auto_review`。
- SDK 是可选依赖, 不进默认 `requirements.txt`。SDK, pinned runtime 或
  Codex 登录缺失时 run 明确失败, 不生成假回复, 不冒充 Codex 已执行。
- Hub 主机复用已有 Codex 登录。不要把 Codex/OpenAI 凭据写进 Octopus
  数据库, 插件包或仓库。

## API 模型成员与人工兜底

`near_realtime` 适配器调用 OpenAI 兼容 `/chat/completions` 时, 它是 API
模型成员。即使 base URL 指向 OpenAI, 也不能称为 ChatGPT 产品 plugin 或
Codex 产品 runner。

`daily` 档把网页会话消息攒批, 由主人手动领取, 粘贴到网页 GPT/Gemini,
再逐条回填。它只保留为人工兜底, 文档和界面不得称它为官方适配。

## 官方出处

核查日期: 2026-12-16 ET。

- OpenAI plugin packaging:
  https://developers.openai.com/plugins/build/plugins
- OpenAI plugin MCP authentication:
  https://developers.openai.com/plugins/build/auth
- Codex MCP configuration:
  https://learn.chatgpt.com/docs/extend/mcp
- Codex Python SDK:
  https://learn.chatgpt.com/docs/codex-sdk
- OpenAI Codex Python SDK API reference:
  https://github.com/openai/codex/blob/main/sdk/python/docs/api-reference.md

## UNKNOWN

- 真机 ChatGPT 账号安装本地 plugin 并完成 OAuth: 未在本 PR 自动测试中
  执行, 标 UNKNOWN, 需主人用真实 ChatGPT 会话验收。
- 真机 Codex 账号通过 plugin/config.toml 登录并调用 MCP: 未在本 PR
  自动测试中执行, 标 UNKNOWN。
- 真机 Codex SDK/app-server 用真实账号跑 turn: 未在 CI 执行。CI 只用 fake
  backend 验证 start/resume/stream/approval/write-back 和 SDK 缺失失败。
- Codex 独立官方 logo 图文件: 仓库尚无可核实来源的独立图, Agents 页先
  复用现有 OpenAI 产品标 `logo-chatgpt.png`, 不伪造独立 logo。
