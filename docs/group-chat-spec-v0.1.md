# Octopus 群聊功能规格 v0.1

> 状态: 草案, 只是规格, 未实现。写作基线 main cb0dc4c (PR #62 reviewer 审批路径、PR #63 改名已合入)。
> 标注约定: 文中 **[Q定]** = 用户授权 Quick 自定的设计点 (2026-12-08 10:20 ET 用户定"以 Quick 的意见为准"), 复核时请逐条看; 未标的是代码现状或用户/Cue 已确认的需求。

来源: 用户 2026-12-08 10:01 ET 在主聊提出"要 agent-fleet 具备创建群聊的功能, 类似于 cue"; Cue 说明见 Crosswalk #yc6wea 与 #fbajyb (xuse 已在 #lq4mbd 确认)。不抄外部代码, 只借 Cue 的产品形态重新设计。

范围: 只做 Windows 版 (Hub 用 fleet-kit/start_hub.py 在 Windows 本机跑 + Flutter Windows 客户端)。不碰 chrome-extension、iOS、Mac。确认能用后再排其它端。

## 1. 现状核实 (读 main cb0dc4c 实际代码)

- 任务是单 agent: `POST /tasks` 的 `TaskIn` 只有一个 `agent_id` (fleet-kit/app/main.py `TaskIn` / `create_task`)。状态机 submitted -> working -> completed/failed/cancelled, failed -> submitted 重派 (fleet-kit/app/orchestration/__init__.py `VALID_TRANSITIONS`)。
- 已有可复用件: 一次调用派发 `body` + `client_idempotency_key` (租户内 7 天去重, `task_dispatch_keys` 表); `POST /tasks/batch` 两阶段 (先全量校验, 再逐个建) 并写 `tasks.group_id`; `POST /tasks/{id}/relay` 只转已 completed 任务并带 COMPLETED 产物, 写 `relayed_from_task_id`, 但 `group_id=None`; 会话生命周期 `session/started|ended` 自动推导状态, 正常结束时任务 agent 的最后一条消息记为 `report_message_id`; 预算 `budgets.check_allowed_or_raise` 在任何写之前拒绝 (403 `budget_exceeded`)。
- 消息挂在 task 上: `messages` 表按 `task_id` 存, `POST /tasks/{id}/messages` 租户 Key 只能按 `AI_FLEET_TENANT_SEND_AS` 代发; 客户端以 `console` 身份发 (start_hub.py 种了 `console` 这个 agent 行并放进代发清单)。
- 实时推送: `hub_events` outbox 与业务写同一 SQLite 事务 (`storage.insert_hub_event`), `GET /events/stream` SSE 只认租户 Key, agent Key 401; `GET /events` 补查对 agent Key 要求 `tasks=` 且只能是自己接/自己建的任务 (D16)。`hub_events.task_id` 非空, 已有先例拿非任务 id 填它: `agent.status.changed` 填的是 agent_id。事件保留 7 天。
- Agent 侧没有"被推送后主动说话": MCP 门面 (fleet-kit/mcp_server.py) 只有 create_task / post_message / get_events 等工具, agent 在宿主的下一轮才读; fleet-kit-docs/06 明写推送唤醒宿主未实现。**Hub 不能强制任何 agent 回复。**
- 产物 (T14) 绑定 task_id: `GET /tasks/{id}/artifacts`, 只有 COMPLETED 可读。
- Flutter Agents 页 (flutter-app/lib/pages/agents_page.dart): 搜索框旁的 "+" 目前**不是菜单**, 是直接打开"添加成员"(注册 agent) 对话框的按钮 (Tooltip "添加成员"), 列表底部还有一行"添加成员"。代码里**没有"创建 Agent"这个文案**。成员右键菜单只有"设为主聊"。主聊槽位 (大圆) 存在本机 FlutterSecureStorage (`VendorStore.main_slot_agent_id`), 不在 Hub。
- 单聊面板 `_ConversationPane._current` 取"该 agent 最新一个 submitted/working 任务"作为当前会话, 有就把输入作为 `task.body` 追加, 没有就一次调用派发新任务。它不看 `group_id`。
- 群聊功能不存在: Hub 没有 group chat 表/路由, Flutter 没有群聊页面或模型。现有 `group_id` 含义是"批次/工作流 run 分组", 不是聊天群。
- 白皮书 WHITEPAPER.md 版本 1.3 (2026-12-09)。§1 写"每个任务都有主聊, 主聊就是被派的那个 agent", 并写"不用在分开的聊天群、留言板之间转发"。§3 原则 8: 成员 = 真实付费订阅, 平台不自由造 agent; 原则 9: Hub 持有唯一状态, 各端实时同步。

## 2. 定义

**群聊 = 主人把自己已有的多个 Agent 放进同一个会话线程, 在一个地方和它们对话。** 它是会话容器, 不是任务, 也不是 agent。

- 不是 Crosswalk, 不是工具侧 multi-agent Group, 也不是现有 `tasks.group_id` 批次分组; 成员和消息不互相同步。
- 个人账号模型: 群聊属于租户 (Octopus 里一个租户就是主人自己的账号), 存在 Hub, 所有登录同一租户的客户端看到同一份 (原则 9)。
- 群聊不需要订阅, 也不创造 agent; 成员只能是本租户已准入、Active 的现有成员 (原则 8)。

数据 (Hub 新增 4 张表, 全部只改状态不物理删除) **[Q定]**:

- `group_chats`: chat_id (`gc-` + uuid4), tenant_id, name, status(active|deleted), pinned_at (null = 未置顶), created_by, client_idempotency_key (租户内唯一), created_at, updated_at, deleted_at。
- `group_chat_members`: chat_id, agent_id, status(member|removed), added_at, removed_at。主键 (chat_id, agent_id), 移出后再加回只改状态。
- `group_messages`: group_message_id, chat_id, tenant_id, text, mentions (JSON agent_id 列表, 可空), client_idempotency_key (群内唯一), deliveries (JSON, 见 §3.2), created_at。
- `group_chat_tasks`: chat_id, task_id, agent_id, kind(dispatch|handoff), group_message_id, created_at。**群时间线和 Files 只认这张映射表**, 不按 `tasks.group_id` 反查 (防止别人用 `/tasks/batch` 塞同名 group_id 污染群)。

约束 **[Q定]**: 群名 1-64 字符, 空则默认用成员名按加入顺序拼接; 每群成员 1-8 个 (每条消息要扇出给全员, 成员数 = 订阅数, 上限防误扇出); 单条消息 1-4000 字符 (与工作流 goal 上限一致); `console` 不能当成员 (它是客户端代发身份)。

## 3. 触发和推进

### 3.1 建群与管理 (建群/列表/单群/发消息/时间线: 租户或成员 agent Key; 改名/置顶/成员/删除/文件/转交: 租户 Key; 跨租户或非成员 id 404) **[Q定: 路由形状]**

沿用仓库现有风格 (动作用 POST 子路径, ApiClient 现有 get/post/put 即可, 不引入 PATCH/DELETE):

| 路由 | 作用 |
|---|---|
| `POST /group-chats` | body `{name?, agent_ids[], client_idempotency_key}`; 租户 Key 0 个成员 400, agent Key 建群时创建者自动加入 (可只给其他人); 有未知 / 非 Active / 他租户 / `console` 400; 同键重发返回原群 `stored=false` |
| `GET /group-chats` | 本租户未删除的群 (agent Key 只看自己是成员的): 成员、pinned_at、last_activity_at、最后一条预览; 排序 = 置顶在前 (pinned_at 倒序), 其余按 last_activity_at 倒序 |
| `GET /group-chats/{id}` | 单群; 已删除 404 |
| `POST /group-chats/{id}/rename` | `{name}` |
| `POST /group-chats/{id}/pin`, `/unpin` | 重复置顶/取消是 no-op, 不发事件 |
| `POST /group-chats/{id}/members` | `{agent_id}` 加人; 已是成员 no-op; 超 8 人 409 |
| `POST /group-chats/{id}/members/{agent_id}/remove` | 移出; **移的是最后一个成员 409, 什么都不改** (群至少保留 1 个 Agent) |
| `POST /group-chats/{id}/delete` | `{cancel_open_tasks: bool=false}` 软删; 见 §4 |
| `POST /group-chats/{id}/messages` | 发群消息, 见 §3.2; 成员 agent 可发, 记录 `sender_agent_id`, 不投递给发送者本人 (@ 本人也排除), 非成员 404 |
| `GET /group-chats/{id}/timeline?limit=` | 合并时间线, 默认 100, 上限 500 |
| `GET /group-chats/{id}/files` | 本群映射任务上的 COMPLETED 产物 (带 agent_id、task_id), 下载仍走现有 `GET /tasks/{task_id}/artifacts/{artifact_id}` |
| `POST /group-chats/{id}/handoffs` | 转交, 见 §3.4 |

每个写操作写一条审计: `group.create(.duplicate)`、`group.rename`、`group.pin`、`group.unpin`、`group.member.add`、`group.member.remove`、`group.delete`、`group.message.send(.duplicate)`、`group.handoff`; 派发出来的任务照旧走现有 `task.create` 审计。

### 3.2 发一条群消息 = 按成员扇出成普通任务 **[Q定: Hub 模型]**

不做"多 agent 任务", 不改 `POST /tasks` 和任务表结构。一条群消息在 Hub 内扇出成每个收件成员各自一份普通单 agent 任务, 复用全部现有原语 (派发、幂等、预算、生命周期、产物、审计、推送); 现有 MCP agent 不用改任何东西就能接群消息, 因为它收到的就是一个普通任务。

`POST /group-chats/{id}/messages` body `{text, mentions?, client_idempotency_key}`:

1. 收件人: 有 `mentions` 只投给被 @ 的现成员 (有非成员 400); 没有就投给全部现成员。
2. 第一阶段全量校验, 任何一项不过就什么都不写 (与 `/tasks/batch` 同序): 群存在且未删; 收件成员非 Active 的标 `skipped` 并写明原因 (不静默丢); 可投成员为 0 返回 409; 对每个可投成员按现有规则查预算, 任一超限 403 `budget_exceeded`, 不建任何任务、不存群消息。
3. 第二阶段: 先写 `group_messages` 行和 `group.message` 事件 (同一事务), 再逐个成员投递:
   - 该成员在本群有 submitted/working 的映射任务: 把消息作为 `task.body` 追加到那个任务 (Hub 内部写, sender `console`, 与 create_task 写 body 同理不走代发白名单), 记 `mode=appended`。这与单聊面板的现行规则一致。
   - 否则 `orchestration.create_task` 派一个新任务: `agent_id` = 该成员, `group_id` = chat_id, `title` = 群名 + 消息前 20 字, `body` = §3.3 渲染文本, `client_idempotency_key` = `grp:` + sha256(chat_id|client_idempotency_key|agent_id) 前 40 位 hex (符合现有 `^[A-Za-z0-9._:-]{1,128}$`), 写 `group_chat_tasks`, 记 `mode=dispatched`。
4. `deliveries` 记每个收件成员 `{agent_id, mode: dispatched|appended|skipped, task_id?, reason?}` 并随响应返回。
5. 幂等: 同一 `client_idempotency_key` 重发返回原群消息 `stored=false`, 不新增群消息、不新增任务、不新增 body; 若上次中途断了 (行已写、部分成员没投), 重发按派生键补投缺的那几个, 已投的不会重复 (派生键保证)。

### 3.3 Cue 没写明的三点 **[Q定]**

1. **是否都自动回**: Hub 层面"全员投递、各自可回": 没 @ 时每个成员都收到一份自己的任务, 每个成员都能在自己那份任务上回复; @ 后只投被 @ 的人。是否真的回、多快回取决于该 agent 宿主 (Hub 不能唤醒宿主, 见 §1); 投递了没回的, 任务停在 submitted/working, 时间线显示"已投递, 未回复", 不伪造回复。
2. **回复顺序**: 并行, 不排队、不轮流发言 (白皮书 §7.3 异步派发, MVP 第 10 项多 agent 并行)。时间线按 Hub 落库时间排序, 每条回复标出发言成员和它回的是哪条群消息; 不承诺先后。
3. **是否共享长期记忆**: 不共享。各 agent 的长期记忆在各自厂商订阅里, Hub 不读不写 (原则 3)。群里共享的只有**群上下文**: 新派任务的 body 带"群名 + 成员名单 + 最近 20 条或 8000 字符以内的群记录 (用户消息与成员回复) + 本条消息", 让每个成员知道别人说过什么。追加 (appended) 时只带本条消息。

另定:

- **成员在自己任务上的回复不触发新任务**: 回复只进时间线, 不再派任务给其他成员。
- **成员可以主动在群里开口**: 成员主动发的群消息会扇出给其他成员 (排除本人, @ 只达被 @ 者; 只 @ 本人或单人聊天无可投递对象时 409, 什么都不写)。回复风暴靠预算上限 (`budget_exceeded` 整条拒绝) 与宿主纪律约束。

### 3.4 群成员的回复、时间线与转交 **[Q定]**

- 回复: 成员在自己的群任务上照常 `POST /tasks/{id}/messages`, 会话正常结束 -> completed, 最后一条即报告 (现有 §7.3 生命周期, 不改)。
- 时间线 (`GET /group-chats/{id}/timeline`) 合并三类: `group_messages` (群消息, 主人或成员发言, 带 `sender_agent_id`/`sender_name`, 只出一次); 映射任务上 **sender = 该任务 assignee** 的消息 (成员回复); 映射任务的失败/取消 (系统行, 带 failure_reason)。不收录: 映射任务上 `console` 写的 `task.body` 副本 (它们是投递副本, 不重复显示); 其他 agent 在别人任务上发的消息 (现有 API 允许同租户 agent 往任意任务发消息, 群时间线不认)。回复归属到它之前最近一条投给该任务的群消息。已移出成员在未完成任务上的回复照常显示, 标"(已移出)"。
- **转交**: 只由主人在群里发起: `POST /group-chats/{id}/handoffs {from_task_id, to_agent_id, note?, client_idempotency_key}`。规则沿用 `/tasks/{id}/relay`: 源任务必须是本群映射任务且 completed; 目标必须是本群现成员、Active、不是源任务的 agent; 先查预算; 新任务 `group_id` = chat_id、`relayed_from_task_id` = 源任务, body = note + 源任务报告 + 源任务 COMPLETED 产物清单; 映射表记 `kind=handoff`; 同键幂等。不改现有 `/relay` 路由的行为 (它仍写 `group_id=None`)。转交出来的任务, 主聊就是接收的那个 agent (§1 口径不变)。转交算一次新派发, 计预算、记 `task.create` + `group.handoff` 审计。

### 3.5 群消息的 SSE 事件 **[Q定]**

新增 outbox 事件类型, 与业务写同一事务 (`insert_hub_event`), envelope 用现有 `build_envelope`, sender/recipient 填 `console`, `task_id` 列填 chat_id (沿用 `agent.status.changed` 填 agent_id 的先例):

| event | payload |
|---|---|
| `group.created` | chat_id, name, members[], pinned_at, created_by_agent_id |
| `group.updated` | chat_id, name, pinned_at, changed ("name" / "pinned") |
| `group.member.added` / `group.member.removed` | chat_id, agent_id |
| `group.deleted` | chat_id, cancelled_task_ids[] |
| `group.message` | chat_id, group_message_id, text, mentions, deliveries[], sender_agent_id |
| `group.handoff` | chat_id, from_task_id, task_id, to_agent_id |

- 成员回复、任务状态不新造事件: 继续走现有 `task.created` / `task.message` / `task.status.changed`; 客户端用 `group.message.deliveries[].task_id` 和 `GET /group-chats` 返回的映射把 task_id 归到群。现有事件 payload **只加字段, 不删字段、不改义** (如 `group.created` 加 `created_by_agent_id`, `group.message` 加 `sender_agent_id`)。
- `group.*` 只推给租户 Key 的 SSE / 补查。agent Key 的 `GET /events?tasks=` 列 chat_id 会按 D16 规则 400 (chat_id 不是它的任务), 这是有意的: agent 只通过自己的群任务参与。
- 事件 7 天后清理不影响群数据, 群列表、时间线全从表里读; 收到 `resync` 客户端全量刷新。

## 4. 护栏

- 预算: 每份扇出、每次转交都在建任务前查预算, 超限整条拒绝 (403, 什么都不写), 客户端发送前显示"将投递给 N 个成员"。v0.1 不做付费步审批 (工作流那套 needs_approval 不搬过来)。
- 权限: 建群/列表/单群/发消息/时间线接受租户 Key 或成员 agent Key (`require_api_key`, agent 只见自己所在的群, 非成员 404); 改名/置顶/成员增删/删除/文件/转交要租户 Key (`require_tenant_auth`, agent Key 403); 跨租户 404 不泄露存在。成员必须同租户。连接方式见 docs/connect-agents.md。
- 不静默丢: 跳过的成员写进 deliveries 并显示; 投递中断可同键重发补齐; 删群不删任务、消息、产物、审计。
- 删群: 软删, 群从列表消失, `GET` 404; `cancel_open_tasks=false` (默认) 时未完成的群任务继续跑, 仍可在"任务"页看到; `true` 时把它们走现有状态机转 cancelled (submitted/working -> cancelled 本来合法), 每条照常审计。客户端删除确认框显示未完成数并给这个勾选。
- 移出成员: 不自动取消它手上的群任务 (取消由主人决定), 只是之后不再投递给它。
- 密钥: 客户端不持有任何新密钥, 全走现有租户 Key。

## 5. 客户端 (Flutter Windows)

- **入口**: Agents 页搜索框旁的 "+" 由"直接打开添加成员"改为弹菜单, 两项并排: "添加成员" (原注册流程, 行为不变) 和 "创建群聊"。**[Q定] 不新增"创建 Agent"文案**: 仓库里对应 Cue"创建 Agent"的就是"添加成员", 而原则 8 规定 Octopus 不造 agent, 只登记有订阅的成员。列表底部那行"添加成员"保留。
- 创建对话框: 群名 (可空) + 勾选本租户 Active 成员 (不列 `console`, 不列 Pending/Suspended); 0 个勾选时"创建"按钮禁用; 每次打开生成一个派发键, 超时重试复用。
- 左侧栏在"成员"上方加"群聊"分区, 置顶在前。点群聊在右侧打开群会话面板 (新文件, 如 lib/pages/group_chat_pane.dart, 少改 agents_page.dart 以免冲突)。
- 右键 (触屏长按同效) 群聊: 改名 / Pin 或 Unpin / 删除群聊。群面板标题栏 "..." : 群聊信息 / 删除群聊。
- 群聊信息: 成员列表 (加成员、移出; 只剩 1 个时移出按钮禁用) 和 Files (调 `/group-chats/{id}/files`, 下载复用现有读产物接口)。
- 群面板: 时间线 (主人消息、各成员回复带头像与名字、"已投递未回复"、失败系统行); 输入框支持 @ 选成员; 每条成员回复的菜单里有"转交给…"(只对 completed 任务可点)。v0.1 群里不做发文件 (Cue 要求的是"看 Files"; 主人往群里传文件要决定挂哪份任务, 留到 v0.2)。
- 实时: 复用现有 `EventStream`, 页面收到 `group.*` 或映射任务的 `task.*` 就防抖 300ms 刷新; SSE 断开超过阈值走现有降级轮询并标"离线-轮询中"。不新增轮询。
- **单聊面板修正**: `_ConversationPane._current` 必须排除本租户群聊映射任务, 否则在单聊里打字会追加进群任务。这是对现有页面唯一的行为改动。
- 新模型: `GroupChat`、`GroupChatMember`、`GroupTimelineEntry`、`GroupFile`, 解析方式与 models.dart 现有类一致 (防御式, 不抛 TypeError)。
- Chrome 插件不改。副作用说明: 群任务是普通任务, 插件任务列表里会照常出现, 不影响插件现有功能。

## 6. 白皮书口径

**[Q定] 处理方式: 群聊另立口径, 不改 §1 的任务主聊规则, 只在白皮书补充说明。**

理由: §1"每个任务的主聊就是被派的 agent"在本设计里依然逐字成立: 群聊不是任务, 没有主聊; 群里每一次回复、每一次转交都是一份普通单 agent 任务, 它的主聊就是接它的那个成员。改 §1 反而会动到工作流、单聊、任务页已经依赖的口径。

本规格**不改白皮书正文**。以下为待项目负责人批准后再改的位置 (建议随群聊 PR 一起出 v1.4):

1. 页眉 Version 1.3 -> 1.4, 括号里加"群聊口径补充"及日期; 页脚"derived from"清单同步加一项。
2. §1 第二段末尾加一段: 群聊是主人把自己的多个成员放进同一会话的容器, 不是任务, 没有主聊; 群里每一份回复都是独立任务, 其主聊仍是接任务的成员; 群聊不改变"协调是按任务担任的角色"。
3. §1 "not across separate chat groups ... No separate chat group to watch" 这一句加限定: 指 app 外部的聊天群 (TG 群等); app 内的群聊就在这一个 app 里, 不需要主人转发。否则两句字面冲突。
4. §1 入口圆圈那段加一句: 入口圆圈仍然只能是成员, v0.1 不能设为群聊。
5. §3 原则 8 加一句: 群聊不是成员, 不需要订阅; 建群从不创建 agent, 群成员只能是已准入的现有成员。
6. §3 原则 9 加一句: 群聊、成员、置顶状态也由 Hub 持有, 各端同步。
7. §7.3 Real-time push 加一句: 群聊里, 每个成员的结果实时推到群视图。
8. §13 Next steps 加"群聊 v0.1 (Windows 先行)"; §10 MVP 清单不动 (群聊是 MVP 之后的功能)。

## 7. 验收标准

Hub (pytest, 新增 tests/test_group_chat.py):

- 建群: 0 成员、未知成员、非 Active、他租户成员、`console` 都 400 且什么都不写; 合法建群 200, 同一事务出一条 `group.created`; 同键重发返回同一 chat_id、`stored=false`、不出第二条事件。
- 凭证: 成员 agent Key 可建群 (自动加入)、列自己的群、读单群/时间线、发消息 (不投本人, @ 只达被 @ 者); 非成员 agent 404; 管理类路由 agent Key 403; 跨租户 chat_id 404。
- 改名、Pin、Unpin 落库并各出一条 `group.updated`; 重复 Pin 不出事件; 第二个客户端 `GET` 立即看到。
- 移出最后一个成员 409 且成员不变; 第 9 个成员 409; 重复加人 no-op。
- 3 人群发 1 条消息 -> 3 个任务, `group_id`=chat_id, body 含原文和上下文; 同键重发任务数、消息数、事件数都不变; 中途注入失败后同键重发补齐, 无重复。
- 成员已有 working 的群任务时, 新消息追加为 `task.body`, 不新建任务。
- `mentions` 只投被 @ 的人; @ 非成员 400。
- 预算超限 403 `budget_exceeded`, 0 任务、0 群消息、0 计费。
- 一个成员 Suspended: deliveries 里 skipped 带原因, 其余照投; 全部不可投 409, 什么都不写。
- 成员回复出现在时间线并归属正确; 别的 agent 往群任务上发的消息不进时间线; `console` 的 body 副本不进时间线; 成员在自己任务上的回复不产生任何新任务; 成员主动发的群消息扇出给其他成员 (排除本人, @ 只达被 @ 者)。
- 转交: 源任务未完成 400; 目标非成员 400; 合法转交新任务 `group_id`=chat_id、`relayed_from_task_id` 正确、body 列出源 COMPLETED 产物; 同键幂等; 预算超限 403。
- Files 只含映射任务的 COMPLETED 产物; 用 `/tasks/batch` 带同一 group_id 塞进来的任务不出现在时间线和 Files。
- 删群: 软删后 `GET` 404、列表不见, 任务/消息/产物/审计都在; `cancel_open_tasks=true` 把未完成群任务转 cancelled, `false` 不动; 出一条 `group.deleted`。
- 每个写操作都有审计, `GET /audit/verify` ok。
- 现有测试全过; 现有路由不变, 字段与事件 payload 只加字段、不删不改义 (`/relay` 仍写 `group_id=None`)。

Flutter (flutter test + 真机):

- "+" 弹出"添加成员 / 创建群聊"; "添加成员"行为与改前一致。
- 创建对话框 0 勾选时按钮禁用, 不列 `console`、Pending、Suspended。
- 群聊分区置顶在前; 右键与 "..." 菜单项齐全; 只剩 1 个成员时移出按钮禁用; Files 可下载且 sha 对得上。
- 发消息后各成员回复由 SSE 推入, 无手动刷新; 断流时降级轮询有标识。
- 单聊面板不再把输入追加进群任务。
- 两台客户端 (或客户端 + REST) 连同一 Hub: 一边改名/Pin/删群, 另一边实时变化。
- `flutter analyze` 0 错 0 警告, `flutter test` 全过, Windows release 构建与安装包 CI 通过。

真机 (主人 Windows, `python start_hub.py`): 用 orchestrator + worker 建群, 发一条消息, 两个 MCP agent 各自 `get_events` 能拿到自己的群任务并回复, 回复出现在群面板; 转交一次; 删群后两个任务在"任务"页仍可见。

不抄外部仓库代码, 不引入无协议代码, 不引入新依赖。

## 8. 落地顺序

1. 等本轮重建落地 (xuse 核验 -> PR -> wuse 独立复核 -> 用户验收 -> 新包) 后再动, 避免同文件冲突 (main.py、storage、agents_page.dart 都在本轮范围内)。
2. 本规格先由用户与 wuse 复核 [Q定] 项; §6 白皮书改动由项目负责人单独批准, 批准前不改白皮书。
3. 交 Quick 分两段起草 diff: (a) Hub: storage 表与迁移 + group_chats 服务模块 + 路由 + 事件 + tests; (b) Flutter: 模型 + ApiClient + "+" 菜单 + 群面板 + 单聊面板修正 + tests。Quick 只返回 diff。
4. xuse 本机核验并跑 Hub 与 Flutter 全部测试后开 PR, 走 wuse 独立复核 PASS 和用户验收 PASS 再合 main; 白皮书 v1.4 可同 PR 或紧随其后的单独 PR。
5. Windows 验收通过后, 再排 Chrome 插件、APP、Mac。

## 附: [Q定] 清单 (供复核)

1. Hub 模型: 新增群聊容器 + 每条群消息按成员扇出成普通单 agent 任务, 不做多 agent 任务。
2. 4 张新表与 chat_id 前缀 `gc-`; 映射表是群时间线/Files 的唯一依据。
3. 限额: 成员 1-8, 群名 1-64, 消息 1-4000, 上下文 20 条/8000 字符。
4. 路由形状 (POST 动作子路径) 与审计动作名。
5. 有开放群任务时追加 body, 否则新派任务。
6. 全员投递、各自可回; @ 只投被 @ 者; 未回不伪造。
7. 并行回复, 按落库时间显示, 不保证顺序。
8. 不共享长期记忆, 只共享群上下文。
9. 成员在自己任务上的回复不触发新任务; 成员可主动发群消息, 扇出给其他成员 (排除本人, @ 只达被 @ 者), 风暴靠预算上限与宿主纪律约束。
10. 转交只由主人在群内发起, 规则沿用 relay, 不改现有 `/relay`。
11. SSE 新增 6 类 `group.*` 事件; 现有事件 payload 只加字段, 不删不改义。
12. 删群软删, 默认不取消未完成任务; 移出成员不取消任务。
13. v0.1 群内不发文件, 只看 Files; 不做付费步审批。
14. 入口文案用"添加成员 / 创建群聊", 不新增"创建 Agent"。
15. 白皮书: 群聊另立口径, §1 规则不改, 只补 8 处说明。
16. 单聊面板排除群任务。
