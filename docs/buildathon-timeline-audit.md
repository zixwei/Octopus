# Buildathon 派单时间线与审计页 (#b9f7g0)

派单全过程可视化: 认领 / 租约 / 心跳 / ACK 时间线, 以及结果 + 审计记录。
本文件是展示层与路由器核心 (#tqjxcm) 之间的契约, 也是两个里程碑的落地说明:
12-17 时间线可演示, 12-18 结果 + 审计页 + Nexus 证明。

## 接口

- `GET /tasks/{id}/timeline`: Hub 任务时间线; 若该任务链接了 fleet 任务,
  自动合并 fleet 侧的租约 / 尝试 / 心跳, 以及两个任务号下的账本与投递行
  (fleet 账本行写在 fleet 任务号下)。
- `GET /fleet/tasks/{id}/timeline`: fleet 任务时间线。
- 可见性与账本接口一致: 租户看自己的, agent 只看自己参与的, 其余 404。

返回结构 (聚合实现 `fleet-kit/app/timeline.py`, 纯函数 `build_timeline`):

| 字段 | 内容 |
|---|---|
| `entries[]` | 事件流 (按时间合并): 账本事件 + 心跳历史拍 (`event_type=heartbeat`, `category=heartbeat`, label 为 "心跳 · 状态"); 字段 `seq/at/event_type/category/label/actor/recipient/detail` (detail 已脱敏; 心跳拍 seq 为 null, detail 带 `heartbeat_seq`) |
| `lease` | `holder/current_attempt/lease_expires/lease_minutes/lease_state(none/active/expired/ended)/seconds_remaining`; `ended` = 已交付, 租约结束但持有者留档 |
| `attempts[]` | 尝试列表: 编号 / 执行者 / 状态 / 起止 / 备注 |
| `heartbeat_current` | 当前心跳行 (状态表当前行, 语义不变) |
| `heartbeat_history[]` | 心跳历史拍: `seq/at/role/status/status_label/attempt_id/task_id/lease_expires/progress`, 按 seq 升序 |
| `ack_summary` | `total/acked/pending/undelivered/first_ack_latency_seconds` + 投递明细 |
| `result` | 最近一次 delivered/accepted/rework + fleet 状态 + 交接快照摘要 |
| `audit_summary` | 审计条数 / 动作清单 / 最近 50 条 (action/target/时间/principal); 最新 seq 与条目 seq 仅租户 key 可见, agent 视图不返回链字段且审计行先按项目材料可见性过滤 (与 GET /audit 同口径) |
| `cost_summary` | `total_cents/by_tier/count` (hub_metered 旧行并入 hub_measured) |
| `gaps[]` | 数据缺口明示, 见下 |

## 心跳历史 (尝试 2, 0.1.72)

fleet 状态表 (`board.status_table`) 仍只保留每角色当前一行, 当前行语义
不变; 新增追加式表 `fleet_heartbeat_history`: Hub 的 `fleet.mutate`
在写板前快照状态行, 写板后把被替换的行 (认领 / 心跳 / 释放 / 交付 /
卡住 / 租约过期失联等一切状态写路径) 在同一 CAS 事务里落一行历史
(时间 / 角色 / 状态 / 任务尝试 / 租约到期 / 一句话进度), 历史与当前行
永不分叉, 并发落败的写不留历史行。释放 / 交接的空闲尾拍 (无 attempt)
归属到上一尝试的任务, 任务时间线不丢结尾。接口按任务返回最近 200 拍。
保留策略: 每 (租户, 角色) 保留最近 1000 拍, 落表时同事务修剪更旧的行
(`HEARTBEAT_HISTORY_KEEP_PER_ROLE`), 当前行不受修剪影响。

## 数据缺口 (如实标注, 不造假)

- `heartbeat_history_missing`: 有当前心跳行但该任务无历史行, 即心跳
  发生在历史表上线之前 (或该任务尚无拍落账)。不回填、不造假; 有历史
  行的任务不再报此缺口。
- `no_fleet_task`: 该 Hub 任务没有链接 fleet 任务, 无租约 / 尝试数据。
- `no_router_events`: 尚无路由器事件写入账本 (路由器核心未联调时正常)。

## 路由器事件契约 (展示层只读)

路由器核心把每一步写成 `task_ledger` 事件 (`record_ledger`, actor 为路由器
agent, task_id 为目标任务), 展示层按 `category=router` 渲染。未知
`event_type` 一律 `category=other`、`label` 用原名, 路由器新增事件不需要
改展示层。

| event_type | detail | 说明 |
|---|---|---|
| `task_understood` | `{summary, intent?}` | 任务理解结果 |
| `skill_search` | `{query, hits: [{slug, score}]}` | 技能检索 |
| `skill_selected` | `{slug, score, reason}` | 选中技能 |
| `risk_blocked` | `{slug, risk, reason}` | 风险拦截 (页面红字) |
| `risk_allowed` | `{slug, risk}` | 风险放行 |

detail 脱敏: 键名含 secret/token/password/api_key/cookie/credential 的键
递归剔除后才出接口, 账本里误写的密钥不会进时间线页。

联调 harness: `fleet-kit/scripts/router_event_harness.py` 把路由器 JSON
输出映射成上表五类事件并校验 (`map`), 用明确标注的合成样本在进程内
Hub 上验证事件落时间线与审计页 (`selftest`), 真路由器输出到位后用
`emit` 同进程写入。账本没有 HTTP 写接口 (`record_ledger` 是进程内
storage API), 真联调须路由器与 Hub 同进程, 或后续新增 HTTP 写接口时
复用 harness 的映射与校验。

## 页面 (12-17 切片已落地)

Flutter 任务详情页「派单时间线」区: 顶部租约横幅 (持有者 / 尝试编号 /
租约到期 / 剩余分钟, 过期红字), 尝试 chips, 竖向事件流 (圆点按 category
着色, 心跳拍以心跳色入流并显一句话进度, 每条显 label + 执行者 + 时间 +
detail 要点), 底部 ACK / 结果 / 审计 / 成本 / 心跳摘要行 (含"心跳历史
N 条 · 最新一拍") 与缺口标注。刷新沿用任务详情页现有 SSE + 防抖机制。

## 12-17 演示

可演示路径见 `docs/buildathon-demo-1217.md`: 造数脚本
`fleet-kit/scripts/demo_timeline.py` 对真实 Hub 走完整链
(派单 → 认领即 ACK → 租约 → 心跳历史 → 快照 → 交付 → 验收 → 审计),
每步断言时间线检查点并打印讲解词; 演示时在 App 任务详情页打开同一
任务对照事件流。

## 后续 (12-18)

- 结果 + 审计独立页: 结果卡 (交付物 / 验收结论 / 返工原因)、审计链卡
  (hash chain 校验状态走 `GET /audit/verify`, 条目可展开 detail)、成本卡
  (三档分列, 自报未核明示)。
- Nexus 证明区: 证明材料链接位, 格式等 guse 的 Nexus 方案定后接入;
  本切片只在接口预埋 `result/audit_summary/cost_summary`, 不造假。
