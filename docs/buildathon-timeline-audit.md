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
| `entries[]` | 账本事件流 (seq 序): `seq/at/event_type/category/label/actor/recipient/detail` (detail 已脱敏) |
| `lease` | `holder/current_attempt/lease_expires/lease_minutes/lease_state(none/active/expired)/seconds_remaining` |
| `attempts[]` | 尝试列表: 编号 / 执行者 / 状态 / 起止 / 备注 |
| `heartbeat_current` | 当前心跳行 (见下方缺口) |
| `ack_summary` | `total/acked/pending/undelivered/first_ack_latency_seconds` + 投递明细 |
| `result` | 最近一次 delivered/accepted/rework + fleet 状态 + 交接快照摘要 |
| `audit_summary` | 审计条数 / 最新 seq / 动作清单 / 最近 50 条 (seq/action/target/时间/principal) |
| `cost_summary` | `total_cents/by_tier/count` (hub_metered 旧行并入 hub_measured) |
| `gaps[]` | 数据缺口明示, 见下 |

## 数据缺口 (如实标注, 不造假)

- `heartbeat_history_missing`: fleet 心跳状态表只保留每角色当前一行
  (`board.status_table` 覆盖写), 没有心跳历史序列。时间线只展示当前心跳;
  心跳历史表是后续切片 (12-17 前)。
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

## 页面 (12-17 切片已落地)

Flutter 任务详情页「派单时间线」区: 顶部租约横幅 (持有者 / 尝试编号 /
租约到期 / 剩余分钟, 过期红字), 尝试 chips, 竖向事件流 (圆点按 category
着色, 每条显 label + 执行者 + 时间 + detail 要点), 底部 ACK / 结果 / 审计 /
成本 / 心跳摘要行与缺口标注。刷新沿用任务详情页现有 SSE + 防抖机制。

## 后续 (12-18)

- 结果 + 审计独立页: 结果卡 (交付物 / 验收结论 / 返工原因)、审计链卡
  (hash chain 校验状态走 `GET /audit/verify`, 条目可展开 detail)、成本卡
  (三档分列, 自报未核明示)。
- Nexus 证明区: 证明材料链接位, 格式等 guse 的 Nexus 方案定后接入;
  本切片只在接口预埋 `result/audit_summary/cost_summary`, 不造假。
- 心跳历史表 + 时间线心跳序列: 改 board 写入路径, 单独 PR。
