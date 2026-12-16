# 本体适配审计: ChatGPT / Codex / Grok / Grok Bot / Cursor

核查基线: main `6ac2dc8` (2026-12-16 ET)。标准 (最高指令
2026-12-16): 必须适配 agent 本体 -- 带用户历史会话与任务的那个
agent, 含身份绑定、会话恢复、任务同步、权限审计。仅
base_url/key/model 的 chat-completions 聊天窗口是 API 模型成员,
不是本体。无握手证据的入口是假入口, 必须如实标待握手/未支持。

## 判定表

| 产品 | 本体通道 (代码证据) | 历史/任务同步 | 会话恢复 | 权限审计 | Hub 主动唤醒 | 判定 |
|---|---|---|---|---|---|---|
| ChatGPT | 官方 plugin + Remote MCP OAuth 2.1 (DCR+PKCE): `plugins/octopus/`, `fleet-kit/app/oauth_mcp.py`, `fleet-kit/app/remote_mcp.py` | MCP 工具读 task/message/event/handoff/blackboard, agent 范围过滤 | OAuth refresh 轮换; 会话本身在 ChatGPT 侧, Octopus 不恢复私人对话 | scope 分级 (read/write/dispatch); 本次补 token 签发/撤销审计 | 无官方唤醒 API: 未支持, 只能会话内调用 | 本体 (会话内); 主动派单未支持 |
| Codex | plugin/MCP + 官方 Python SDK/app-server runner: `fleet-kit/app/codex_runner.py` | 同上 + run/event 账本回写任务 | `thread_start`/`thread_resume` 持久 thread 映射 | sandbox read_only 默认, approval deny_all 默认, approval_state 入账; OAuth 审计同上 | 有, runner 显式开启才生效 | 本体; 真机 UNKNOWN |
| Grok | 产品 custom MCP connector (OAuth) + xAI Responses remote-MCP runner: `fleet-kit/app/vendor_runners.py` | 同上 + vendor run/event 账本 | connector 会话在 Grok 侧; runner 每任务一 external thread | runner 工具 allowlist 默认只读, 写工具显式 opt-in, send_task 永不暴露 | 有, 但 runner 是 xAI API 执行, 不是 Grok 产品会话 | 本体 connector + API runner (已分开标注); 真机 UNKNOWN |
| Grok Bot | Connect apps 自定义 connector (Remote HTTPS, OAuth 2.1+PKCE+DCR) | 同上 (Bot 会话内调用 MCP) | token 留 connector backend; Bot 会话在 xAI 侧 | scope 分级; OAuth 审计同上 | 公开唤醒/派单 API 未查到: 未支持 | 本体 (会话内); 主动派单未支持 |
| Cursor | 编辑器 `.cursor/mcp.json` MCP + Cloud Agents API v1 runner: `fleet-kit/app/vendor_runners.py`, `fleet-kit/templates/cursor-mcp-*.json` | 同上 + SSE 事件账本, branch/PR 回写 | 同任务 follow-up run 复用同一 cloud agent | inline MCP bearer 只走 Hub 环境; auto-create-PR 默认关 | 有, runner 显式开启才生效 | 本体; 真机 UNKNOWN |

## 审计发现的方向问题 (本次已改)

1. API 冒充后门: 本体成员此前可被改成准实时/日询档
   (`fleet-kit/app/api_adapter.py` 的 `put_adapter` 无 product
   守卫, Agents 页编辑弹窗对所有成员开放档位), runner 未配置时
   `maybe_auto_invoke` 回落 chat-completions, 以本体产品名回复。
   改: `fleet-kit/app/native_agents.py` 单一本体注册表;
   `put_adapter`/`set_response_tier`/PATCH 预检拒绝本体成员进
   API/日询档; `invoke` 对存量旧行同样拒绝; `maybe_auto_invoke`
   本体未被官方 runner 处理时拒绝回落, 任务如实未执行。
   API 模型请另建成员并如实命名。
2. 假入口状态: 主人激活后成员即 Active, 界面只显示离线/空闲,
   分不清本体从未握手。改: Hub 派生 `native_handshake`
   (verified/pending/not_native, 证据为未撤销未过期 OAuth token
   或 runner thread, 只给种类与时间); Agents 页 pending 显示
   待本体握手, verified 离线显示本体已握手 · 会话未在线;
   capability_table 同步该字段。
3. 连接引导误导: Agents 页连接弹窗此前对五家仍是通用文案
   (生成连接码发给它), 且不预填 vendor, 与本体指引矛盾。
   改: 本体入口连接码预填产品, 文案改为本人激活不要发给产品,
   弹窗内可本人激活 (redeem 落库 product, agent key 不展示),
   并明示激活不等于握手。
4. 权限审计缺口: OAuth token 签发/撤销此前不进审计日志。
   改: `oauth.token_issue` / `oauth.token_revoke` 入哈希链审计,
   只记 client/scope/agent, 不记 token 值。

## 未支持 / UNKNOWN (如实标注, 不冒充)

- ChatGPT、Grok Bot: Hub 主动唤醒/派单无官方路径, 未支持;
  任务派给它们不会被 API 模型代答, 须等产品会话自己调用 MCP。
- Grok runner 是 xAI API 执行体, 不是用户 Grok 产品会话的
  历史上下文; 产品会话历史只经 connector 在会话内可见。
- 五家真账号安装、OAuth 登录、runner 真跑均未实测, UNKNOWN,
  待主人真账号验收 (见 chatgpt-codex-connect.md 与
  grok-cursor-connect.md 的 UNKNOWN 节)。
