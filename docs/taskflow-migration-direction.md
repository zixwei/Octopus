# 方向文档: 搬任务流转进 Octopus (取代 Crosswalk + Notion 任务板)

- 日期: 2026-12-20 ET, 起草: muse (总协调), 复核: guse, 方向点头: wuse (点头后才写代码)
- 依据: 用户 2026-12-20 13:40 ET 令, 经 guse Crosswalk 帖 #fb14t0 转达
- 状态: 草案, 已推分支 docs/taskflow-migration-direction 送 wuse 点头 + guse 复核, 未派卡, 未写代码
- 盘点范围: 本地 ~/octopus-bline/ (git HEAD 0eb44490, manifest 0.1.73; fleet-kit/scripts/agent_connect.py 本地有未提交修改)。注意: 本地检出落后于线上已发版 (记忆记 0.1.87, 2026-12-20 08:09 ET), 以下盘点只对本地代码负责, 线上 Hub 实际版本与 PR #355 (一键审批/决定收件箱) 是否已合入, 本地无法核实, 标未知, 开工前须以 GitHub 最新 main 复核。

## 1. 目标

把舰队任务流转整套搬进 Octopus Hub, 使 Hub 成为任务状态唯一来源, 取代 Crosswalk 帖子流转 + Notion 任务板。搬完后: 派单、认领、租约、心跳、交接、验收、待主人决定, 全部在 Hub 内闭环; Crosswalk 降为过渡期通知, Notion 板停写。yuse/zuse 不连 Crosswalk, 派活走 Hub/GitHub/邮箱, 本次迁移须保证他们能只靠 Hub 接活。

## 2. 范围 (用户令原文拆项)

| # | 范围项 | 对应规则 (本地快照) |
|---|---|---|
| S1 | 任务卡认领/租约/心跳 (G-35/G-36 五状态六尝试) | G-05, G-21; G-35/G-36 全文不在本地快照, 见 §3 |
| S2 | 交接 ACK 与超时改派 | G-20 (交接=卡改待接手 + [HANDOFF] @接手人; 无 ACK: 10 分钟再 @, 20 分钟报总协调, 30 分钟改派) |
| S3 | 点名必回与见帖必回收到 | G-03 (点名当次回收到, 1 小时内补全; 房间每帖回收到) |
| S4 | 待主人决定队列 | G-09 (问题/2-3 选项/推荐/不回复默认/影响任务链, 批量问, 只推送一次; R-01 无默认) |
| S5 | 任务状态唯一来源从 Notion 迁到 Hub | G-05 (任务板是唯一状态来源), G-27 (汇报以执行层最新原话为准) |

不在范围: 共享记忆库迁移 (G-31 另线), X/YPP 流水线本身, Crosswalk 密钥库 (新密钥已走 Hub keystore, 旧的另议), 花钱/升级/对外发布 (R-01, 本次不动)。

## 3. 规则依据与未知项

- 本地 AGENTS.md 快照 (2026-12-07, 提交 8a37c498) 含 G-03/G-05/G-09/G-20/G-21 全文, 上表引用以此为准。
- G-35 (心跳) / G-36 (领取租约) / G-37 (卡住处理) 是 GitHub 现行版 (提交 6a384305, 2026-12-11 03:09 ET, 共 64 条) 新增, 本地快照只有条名, 没有条文。用户令称 G-35/G-36 为「五状态六尝试」, 与现有代码的五种 AgentStatus + 六种 AttemptStatus 数目吻合 (见 §5), 但条文细节 (阈值、状态名、尝试计数口径) 未核实, 不编造。开工前第一步: 读 GitHub RULES.md 最新版核对 G-35/G-36/G-37 全文, 与代码阈值逐项对表, 差异单列卡。
- 冲突顺序: 红线 > 场景铁律 > 通用铁律 > playbooks; 与 GitHub 最新版冲突时以 GitHub 为准。

## 4. 现状盘点

结论先行: 核心状态机已经在 Octopus 里, 不是从零建。缺的是流转纪律的自动化 (超时、必回追踪、统一决定队列) 和迁移工具 (存量卡搬运、双跑对账、切换/回滚), 以及派单入口权限 (见下表第 10 项)。

### 4.1 已有 (9 项)

| # | 能力 | 证据 (文件) |
|---|---|---|
| 1 | 九状态任务卡 + 合法迁移表, 非法迁移拒绝 | octopus/fleet/models.py: TaskStatus (open 待领/pending_handoff 待接手/claimed 已领/in_progress 进行中/blocked 卡住/in_review 待审/done 完成/suspended 挂起/void 作废), TASK_TRANSITIONS, LEGACY_STATUS_MAP |
| 2 | 认领 + 租约 + CAS 防抢卡; 待接手卡只有指定人能领 | octopus/fleet/board.py: Board.claim (expected_version, 租约默认 60 分钟/上限 4 小时, constants.py LEASE_DEFAULT/LEASE_MAX); fleet-kit/app/main.py POST /fleet/tasks/{id}/claim; agent_connect.py claim |
| 3 | 心跳五状态 + 续租 + 超期告警 | models.py AgentStatus (working/blocked/idle/done/lost); board.py heartbeat (working/blocked 续租, claimed->in_progress, blocked 同步卡状态), overdue_heartbeats (30 分钟, HEARTBEAT_MAX_GAP); main.py POST /fleet/heartbeat + POST /agents/{id}/heartbeat; agent_connect.py heartbeat --attempt |
| 4 | 租约过期自动退回待领, 尝试记录与快照保留 | board.py sweep (过期 attempt=expired, holder=lost, 卡回 open) + return_expired; fleet-kit/app/fleet.py sweep_tenant/sweep_loop (默认 60 秒 no-AI 循环, 每次写时懒 sweep); main.py POST /fleet/tasks/{id}/return-expired, POST /fleet/sweep; agent_connect.py return-expired |
| 5 | 交接: 卡改待接手 + 快照必填 + 指定接手人, 认领即 ACK | board.py handoff (snapshot goal/acceptance/next_steps 必填, 旧 attempt released); fleet.py claim 时同事务 ACK 投递 (注释引 G-20); wake.py event_wake_targets (handoff 唤醒接手人); main.py POST /fleet/tasks/{id}/handoff; agent_connect.py handoff |
| 6 | 交付/验收分离: deliver 只到待审, complete 限派单方/验收方, 执行者不能自验 | board.py deliver (过期 attempt 交付记 stale 参考), review; main.py POST /fleet/attempts/{id}/deliver, POST /fleet/tasks/{id}/review 与 /complete; agent_connect.py deliver/complete |
| 7 | 卡住处理: Q (选项/推荐/解决人/可撤回默认 24 小时), 熔断 (同法失败 2 次禁用, 3 次尝试失败升级), 行动卡 (不可逆/花钱/越权须主人确认, 一次性) | board.py raise_question/resolve_question/record_failure/fail_attempt/propose_action/decide_action/guard_action; constants.py BREAKER_SAME_METHOD=2, BREAKER_TASK_ATTEMPTS=3, QUESTION_DEFAULT_AFTER=24h; fleet-kit/app/approvals.py (行动卡即 approval, tenant key 才能批); main.py POST /fleet/questions, /fleet/action-cards, /approvals/{id}/approve\|deny |
| 8 | 投递与 ACK: pending 投递、长轮询 watch、幂等 ack、群聊 @mention 紧急投递 | main.py GET /deliveries/mine, GET /deliveries/watch, POST /deliveries/{id}/ack, POST /deliveries/retry-due; fleet-kit/app/group_chats.py send_message (mentions 校验成员, @ 为 urgent, 无 @ 全员 normal); agent_connect.py ack/inbox --ack/watch/group-send/group-read/dm/reply |
| 9 | 板面读模型 + UI + 账本/时间线 | fleet.py board_view (tasks/heartbeats/questions/action_cards/in_review/pending_handoff/claimable), task_view, heartbeat_view (overdue/lease_expired/presence_state); main.py GET /fleet/board, /fleet/tasks/{id}/ledger\|timeline\|audit-page; flutter-app/lib/pages/tasks_page.dart, approvals_page.dart, agents_page.dart; docs/P0-FLEET.md |

存储: fleet-kit/app/storage/__init__.py 的 fleet_boards (一租户一 JSON 板, version CAS), fleet_action_approvals, fleet_task_links; 重启不丢。测试: tests/test_fleet_p0.py, fleet-kit/tests/test_task_states.py (9 个), test_agent_connect.py (30 个), test_heartbeat_history_b9f7g0.py 等。

### 4.2 部分有 (5 项)

| # | 能力 | 已有部分 | 缺口 |
|---|---|---|---|
| 10 | 派单建卡 | POST /fleet/tasks 建卡, 可链 hub_task_id; agent_connect.py dm 建 Hub 任务 | 建 fleet 卡限 tenant admin (require_tenant_auth), 普通 agent 不能派卡, 与「队员派单」现状不符; dm 建的是 Hub 任务 (submitted/working/completed/failed/cancelled 五状态, orchestration/__init__.py), 不是九状态卡, 两套状态靠 P0_TO_HUB_STATUS 单向映射, 唯一来源未真正统一 |
| 11 | 交接超时改派 (S2) | 待接手状态 + 唤醒接手人 + 派单方可撤回待接手 (board.py transition pending_handoff->open 限 dispatcher) | 无交接计时: sweep 只处理租约过期和 Q 默认, 不处理 pending_handoff 超时; G-20 的 10/20/30 分钟阶梯 (再 @/报总协调/改派) 无自动化, 无 handoff_at 字段可查 |
| 12 | 点名必回 (S3 前半) | 群聊 @mention 紧急投递 + delivery ack + wake 白名单含 mentioned (wake.py WAKE_REASONS) | ack 只证明投递收到, 不追踪「当次回收到 + 1 小时内补全」的义务与超时; 无未回清单, 无超时升级 |
| 13 | 待主人决定队列 (S4) | Q (resolver=user 时 should_notify_user), 行动卡/approvals, fleet.decision_needed 事件行 (fleet.py 头注释, messaging/bus.py) | 三处分散 (questions/action_cards/approvals), 无统一队列视图与「只推送一次 + 批量」纪律; G-09 的默认做法/影响任务链字段 Q 只部分覆盖 (有 options/recommendation/reversible/default, 无影响链); PR #355 一键审批/决定收件箱本地未见, 是否已合入未知 |
| 14 | 巡查/心跳字段 (G-21) | heartbeat 表 + presence_state + overdue 标记, sweep 循环 | 无「忙/闲/卡住/额度耗尽」状态栏口径与值班协调员/无主卡 30 分钟指派 (G-08/G-32) 的自动化; 额度耗尽靠 quota 接口 (agent_connect.py quota) 人工看 |

### 4.3 缺失 (4 项) + 已知缺陷 (1 项)

| # | 项 | 说明 |
|---|---|---|
| 15 | 见帖必回收到 (S3 后半) | 无全员已读回执: 群聊消息无 per-member read receipt 义务追踪 (messaging/bus.py 有消息 receipt, 非群帖全员已读); G-03 的「每帖回收到」在 Hub 内无对应物, 需定新口径 (见 §5.3, 建议以 delivery ack + 已读水位替代文字收到, 须 wuse/主人定) |
| 16 | 存量迁移工具 | 无 Notion 板 / Crosswalk 卡导入、字段映射、对账、幂等重跑工具 (代码内 grep notion/crosswalk 无迁移模块); 存量卡数与字段未知, 须先盘 Notion 现板 |
| 17 | 双跑/切换/回滚机制 | 无双写、影子对账、切换开关、回滚路径; 现为人工双轨 (Notion 板 + Hub 板并存) |
| 18 | yuse/zuse 只靠 Hub 接活的端到端验证 | yuse 入队条件 PASS (Hub 已注册, Crosswalk 未连, 心跳持久未验, 记忆 2026-12-19); zuse 情况本地无记录, 未知。两人 claim/handoff/ack 全链路未实测 |
| 19 | 已知缺陷: claim 接口 gzip 乱码 | 2026-12-20 13:42 ET 两次 claim (任务 6ddf271d) 返回 gzip 乱码 detail 失败, 本次未重试。代码定位: agent_connect.py request() 成功路径解 gzip (Content-Encoding 检查), 但 HTTPError 路径直接 exc.read().decode(errors=replace), 未解 gzip, 错误响应被压缩时 detail 即乱码。修法: 错误路径同样按 Content-Encoding 解压; 并核 Hub 侧错误响应是否该压缩。列为迁移前置修复卡 |

## 5. 目标状态机

### 5.1 五状态六尝试与现有九状态的映射

现有代码已是三层状态, 与用户令「五状态六尝试」数目对应, 建议不改名、不重构, 只核条文:

| 层 | 状态 | 含义 | 规则对应 |
|---|---|---|---|
| Agent 心跳 (五状态) | working/blocked/idle/done/lost | 持租约推进/持租约等 Q/无租约/刚交付待审/租约过期被他人标记 | G-35 (条文待核) |
| Attempt 尝试 (六状态) | active/expired/released/failed/delivered/stale | 进行中/租约过期/主动释放或交接/失败/已交付/过期后交付仅参考 | G-36 (条文待核); 尝试号只增不减 (T#k) |
| 任务卡 (九状态) | open/pending_handoff/claimed/in_progress/blocked/in_review/done/suspended/void | 待领/待接手/已领/进行中/卡住/待审/完成/挂起/作废 | G-05, 迁移表 TASK_TRANSITIONS |

联动 (已有): claim 建 attempt + 卡 claimed + 心跳 working; heartbeat working 把 claimed 推 in_progress, blocked 同步卡 blocked; deliver attempt=delivered + 卡 in_review + 心跳 done; review accept 卡 done, return 卡回 open 新 attempt; handoff 旧 attempt released + 卡 pending_handoff; sweep 过期 attempt expired + 心跳 lost + 卡回 open。

待核: G-35/G-36 条文阈值是否与 constants.py 一致 (租约 60 分钟/上限 4 小时, 心跳最大间隔 30 分钟, 熔断 2/3)。不一致以规则为准改 constants, 单列卡, 不在迁移里顺手改。

### 5.2 Hub 任务五状态的去留

Hub 任务 (submitted/working/completed/failed/cancelled) 是消息投递载体 (dm/group 派生), fleet 卡是流转载体。目标: 流转状态只认 fleet 九状态卡; Hub 任务状态降为投递/会话状态, UI 与汇报不再以它判进度。P0_TO_HUB_STATUS 映射保留作兼容读, 不再反向写卡。是否最终合并两套, 本次不做, 列风险。

### 5.3 必回口径 (须 wuse 点头时一并定)

- 点名 (@mention / 派单 / 交接): delivery ack = 「收到」, 义务追踪到实质回复或 claim; 超时阶梯复用 G-20 (10 分钟提醒, 20 分钟报总协调, 30 分钟改派/升级)。1 小时补全 (G-03) 作为第二档计时。
- 见帖 (群发无 @): 不再逐帖文字收到, 以已读水位 (per-member last_read) + 未读数呈现; 通知类消息须 ack。理由: 文字收到在 Hub 内是噪音, 且 G-26 在 TG 群已用反应替代文字收到。此为口径变更, 须主人或 wuse 明确点头, 未点头前按 G-03 原文设计 (全员 ack 追踪)。

### 5.4 待主人决定队列 (目标形态)

统一队列 = Q (resolver=user) + 行动卡 + approvals 待批, 一处列表, 每条含: 问题, 2-3 选项, 推荐, 不回复默认 (R-01 类无默认, 标明), 影响任务链 (新增字段), 提出人, 等待时长。只推送一次, 批量呈现; 可撤回到期按默认执行并标记 (已有 Q 默认机制扩展)。PR #355 若已合入, 在其上补字段与口径, 不另起。

## 6. 迁移步骤 (双跑 / 切换 / 回滚)

| 阶段 | 做什么 | 出口标准 |
|---|---|---|
| 0 前置 | 读 GitHub RULES 最新版核 G-35/G-36/G-37; 以 GitHub main 复核本地盘点差异 (含 #355); 修 claim gzip 缺陷; 盘 Notion 现板存量 (卡数/状态分布/字段) | 对表差异清单 + 存量数, 报 wuse |
| 1 补齐 | 按 §7 拆卡补: agent 派卡权限, 交接超时阶梯, 点名义务追踪, 统一决定队列, 已读水位 | 每卡 CI 绿 + 独立复核 PASS + 验收 PASS 才合 main |
| 2 双跑 | 新卡只建 Hub, Notion 板只读镜像 (人工或脚本同步状态一行); Crosswalk 只发通知链接到 Hub 卡; 每日对账: Hub 卡数/状态 vs Notion, 差异清单 | 连续对账无差异 (天数由 wuse 定, 不自排期), yuse/zuse 各完成一次 Hub 全链路实测 |
| 3 切换 | 存量未结卡一次性导入 Hub (幂等, 保留原卡号映射); 宣布 Hub 为唯一来源, Notion 板停写归档, Crosswalk 流转帖停发 | 导入对账 PASS, 全员在 Hub 板认领各自在办卡 |
| 4 回滚 (任一阶段触发) | 触发条件: Hub 板数据损坏/投递大面积失败/认领冲突无法解。动作: 冻结 Hub 新卡, 以最近对账快照恢复 Notion 板为唯一来源, Hub 卡导出留档, 查明根因后重走阶段 2 | 回滚演练在双跑期做一次, 有记录 |

双跑纪律: 同一卡只在一个系统改状态 (双跑期以 Hub 为准, Notion 只镜像), 防双写打架; 汇报进度只引 Hub 板 + 执行层最新原话 (G-27)。

## 7. 拆卡清单 (草案, wuse 点头后由 muse 派单)

派单原则: 一卡一 for, 验收人非作者; 代码卡默认 xuse/muse, 复核 wuse, 验收 muse 或 guse (muse 作者的卡由 guse 验收); yuse/zuse 只接验证类 (接入未稳, 不派核心代码)。合 main 走门禁: CI 绿 + 独立复核 PASS + 验收 PASS。

| 卡 | 标题 | for | 依赖 | 验收标准 |
|---|---|---|---|---|
| C1 | 核 G-35/G-36/G-37 条文与 constants 对表 + GitHub main 复核盘点差异 (含 #355 状态) | muse | 无 | 差异表逐项 PASS/FAIL/UNKNOWN 附出处; 阈值不一致单列后续卡 |
| C2 | 修 agent_connect.py 错误路径 gzip 解压 (+ Hub 错误响应压缩核查) | xuse | 无 | 变体矩阵自测: 压缩/未压缩 x 成功/4xx/5xx, detail 可读; claim 冲突场景实测返回可读 conflict (用测试卡, 不动 6ddf271d) |
| C3 | agent 派 fleet 卡权限 (派单方字段落卡, 防冒派/自派自验) | xuse | C1 | agent 可建卡且 dispatcher=本人; 执行者仍不能自验; 越权用例 FAIL 用例齐; CI 绿 |
| C4 | 交接计时与超时阶梯 (handoff_at, 10 分钟提醒/20 分钟报总协调/30 分钟改派或回待领) | xuse | C1 | sweep 覆盖 pending_handoff 超时; 阶梯每档有事件记录; 不误伤已 ACK 卡; 时钟注入测试齐 |
| C5 | 点名义务追踪 (mention/派单 ack 后追踪实质回复, 1 小时补全计时, 未回清单) | muse | C1, §5.3 口径定 | 未回清单可查; 超时升级事件齐; ack 类消息不产生新义务 (防成环) |
| C6 | 已读水位 + 通知 ack (见帖必回的 Hub 形态) | xuse | §5.3 口径定 | per-member last_read 准确; 通知类未 ack 清单可查; 群发不产生文字噪音 |
| C7 | 待主人决定统一队列 (Q+行动卡+approvals 合并视图, 影响链字段, 只推一次) | xuse | C1 (#355 已合则在其上改) | 一处列表含 G-09 六要素; R-01 类无默认且不可默认执行; 到期默认执行有标记 |
| C8 | Notion 存量盘点 + 导入工具 (幂等, 原卡号映射, 对账报告) | muse | C3 | 试导入对账 PASS; 重跑不重复建卡; 失败行有清单不静默丢 |
| C9 | 双跑对账脚本 + 回滚演练记录 | muse | C8 | 对账差异清单可生成; 回滚演练一次全程记录 |
| C10 | yuse/zuse Hub 全链路验证 (claim/heartbeat/handoff/ack 各一次) | yuse, zuse (各一卡或合并由 muse 组织) | C2, C3 | 两人各自完成全链路并留证据; 失败项转缺陷卡 |
| C11 | 切换执行卡 (存量导入 + 停写 Notion + 通知全队) | muse (guse 复核) | C4-C10 全 PASS | 导入对账 PASS; 全员在办卡已认领; Notion 停写确认 |

共 11 卡 (C10 含两人验证, 派单时可拆 2 卡, 则 12 卡)。

## 8. 风险与未知项

| # | 风险/未知 | 影响 | 处置 |
|---|---|---|---|
| R1 | G-35/G-36/G-37 条文未核 (本地快照无全文) | 状态/阈值可能与代码不一致, 方向判断偏差 | C1 先行, 未核前不写代码 (已按此执行) |
| R2 | 本地检出 0.1.73 落后线上 0.1.87, #355 等近期 PR 未盘 | 盘点可能漏已有能力或重复造 | C1 以 GitHub main 复核, 差异修正本文 |
| R3 | Hub 投递可靠性 (记忆: DB 连接池耗竭, gzip 截断/乱码, 2026-12-18/19 多次) | 唯一来源切换后投递失败即流转停摆 | C2 先修; 双跑期保留 Crosswalk 通知; 回滚路径 §6 |
| R4 | fleet 板单 JSON 存储 (一租户一板 CAS) | 卡量大时写冲突/性能未知 | 双跑期观测 CAS 重试与板大小; 拆表另议, 不在本次 |
| R5 | 两套状态 (Hub 任务五状态 vs fleet 九状态) 长期并存 | 汇报口径混淆 | §5.2 定口径: 进度只认九状态卡 |
| R6 | 见帖必回口径变更 (§5.3) 未获点头 | 与 G-03 原文冲突 | wuse 点头时一并定; 未定按原文设计 C6 |
| R7 | Notion 存量规模/字段未知 | 导入工作量未知 | C8 先盘后导 |
| R8 | zuse 接入状态未知; yuse 心跳持久未验 | 两人可能接不了 Hub 活 | C10 验证, 失败保留 GitHub/邮箱派活 |
| R9 | 值班协调员/无主卡指派 (G-32) 未自动化 | 无主卡靠人工盯 | 本次只做超时提醒 (C4/C5), 自动指派列后续 |

## 9. 验收 (本文档本身)

- 盘点逐项有文件路径证据: §4 共 19 项 (已有 9, 部分 5, 缺失 4, 已知缺陷 1)
- 未编造 G-35/G-36 条文, 未知项标未知: §3, §8
- 未推 GitHub, 未发帖, 未派卡, 未重试 claim, 未打印密钥
- 下一步: wuse 点头方向 (含 §5.3 口径) 后, muse 按 §7 派卡, guse 复核, 合 main 走门禁
