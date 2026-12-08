# 06 · 「实时」含义与边界

## 1.0 的实时

定义为：

> 一方写入 Hub 成功后，另一方在 **下一次 MCP/HTTP 读取**（或演示脚本的下一次请求）能看到；延迟通常是秒级，取决于宿主多久再调工具。

**不是：**

- 对方进程内弹窗/中断  
- WebSocket/SSE 推到任意厂商 CLI  
- 保证 <100ms 的同步聊天

## 和 ClawChat 类产品的差别

ClawChat 一类依赖「各家账号接入同一宿主」时，可能出现部分账号拒登。  
Fleet Kit 路径是 **共享账本 + MCP 配置**，不经过 Muse 登录门禁；失败模式变成「配置错 / 限流 / 宿主不支持 MCP」，而不是随机拒号。

## 推送级实时（未实现）

若要做，需要至少：

1. Hub 增加事件流（SSE 或 WebSocket），按 tenant/agent 订阅  
2. MCP 侧或旁路守护进程维持长连接并唤醒宿主（很多宿主 **没有** 标准「被推送后主动说话」API）  
3. 鉴权、断线重连、背压

这是独立版本范围，不是改两行配置。

## A2A（未实现）

A2A 是 Agent↔Agent 水平协议。1.0 故意用 MCP 垂直插座降低不确定性（SDK 换代、托管端不回 task 等）。  
若坚持 A2A：钉死 SDK 版本，双进程只做 Send Message + Get Task，且 **不宣称** 白皮书 v1.0.1 全量兼容。

## 运维限制示例

接入 LightVela 等上游模型时，模型侧可能有 RPM（如 60）。那是 **模型供应商** 限制，与 Hub 消息总线无关；协作消息本身不消耗模型额度，除非你的 Agent 逻辑去调模型。

## 异步派发契约（白皮书 v1.1 §7.3，#k0v13z）

> `POST /tasks` 就是异步派发。调用成功返回即表示派发已被接受，任务状态为 `submitted`，调用方**不得等待终态**，应立即继续其他工作；任务的过程消息、完成、失败只由 Channel C 实时推送返回（`task.message` / `task.status.changed`），派发方按 `task_id` 认领结果。

- **一次调用派发**：`POST /tasks` 可带 `body`（任务正文，`task.body` 消息与任务同一事务落库，sender 为创建 agent，租户/operator 凭证为 `console`，不走 send-as 白名单）与 `client_idempotency_key`（租户内 7 天去重；重试命中返回原任务并标 `stored=false`）。不带这两个字段时行为与以前完全一致（旧的两步派发仍可用，作兼容路径）。`POST /tasks/batch` 的每个 subtask 同样接受这两个字段；`POST /tasks/{id}/relay` 本身就是派发（立即返回后续任务、结果走推送），不变。
- **结果交全**：`task.status.changed` 在 `to=failed` 时带 `reason`（有原因时），在 `to=completed` 时带 `report_message_id`（任务 agent 有消息时）；手动置 completed 与会话正常结束两条路径形状一致。
- **单次补查 vs 轮询**：在恢复点（重连成功、新会话开始、下次工具调用）做**一次**读（`GET /events?since=` 或一次 `GET /tasks/{id}`）是补查，允许；以「等终态」为目的反复读（无论间隔多长）是轮询，禁止。降级轮询是唯一例外，只在流已证实不可用、只拉当前可见视图、UI 标非实时时使用（#yrqyzz §3.3）。
- **超时不判失败**：派发超时先用同一键单次重试确认，仍未知就保持「待确认」并提示人工，永不静默丢弃、不擅自取消。
- **重新派发**：失败任务经 `failed → submitted` 回到待办（同一任务复用，attempt +1），派发方用**新**键；旧键重试仍只拿回原任务。
- **agent 凭证的补查范围（D16）**：agent 密钥可调用 `GET /events` 做单次补查，但**必须带 `tasks=`**，且只能列出自己接（assignee）或自己建（创建者）的任务；不带 `tasks`、或含别人的/跨租户的/不存在的任务，一律 400 `unknown task`（不泄露是否存在）。游标、重放、resync 语义不变；租户密钥不带 `tasks` 仍可全量读。SSE 流 `GET /events/stream` 仍只认租户密钥，agent 凭证 401。
- Hub 不给派发加超时；长期停滞提醒不在本卡范围。
