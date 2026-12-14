# 成本账三档

派活前要知道谁还有额度、谁便宜, 但各家没有统一账单接口。账先有,
精度后补, 每行标明可信度, 估算不冒充实测。

| 档 | 谁记 | 可信度 | 说明 |
|---|---|---|---|
| `hub_measured` 已核实数 | 主人/Hub (租户钥匙) | 已核 `verified=true` | 主人核实后录入的实数; 本模块无计量路径, 真计量在 API 适配器 (第 4 步) 落地后同档记 |
| `self_reported` 自报 | 成员自己 (成员钥匙) | 未核 `verified=false` | 任务回执里自报消耗, 只能报自己的 |
| `subscription` 订阅固定 | 主人 (租户钥匙) | 固定成本 | 订阅席位月费, 不算额度消耗 |

成员不能记已核档或订阅档, 也不能替别人报; 主人也不能替成员记自报档;
额度档案只有主人能设。记账校验成员与任务必须存在 (Hub 任务或 fleet
任务), 金额有上限, 订阅固定成本每成员每周期只记一笔。

## 接口

- `POST /costs` 记一笔: `tier`、`agent_id`、`task_id`、`amount_cents`
  (美分整数)、`tokens_in/out`、`model`、`note`、`period`。
  成员钥匙不带 `tier` 默认自报档。
- `GET /costs?agent_id=&tier=` 账本明细。成员钥匙只读自己的明细;
  派活汇总 (`/quota`) 租户内可见, 只含额度字段不含备注。
  `tier=hub_measured` 同时匹配旧存量 `hub_metered` 行。
- `PUT /costs/agents/{id}/profile` 主人设额度档案:
  `quota_cents`、`quota_period` (month/day/week/year)、
  `subscription_cents` (月固定)。字段级合并: 没传的字段不变,
  `quota_cents: null` 明确清额度为不限。
- `GET /costs/summary` 派活视图: 每成员三档消耗、额度剩余
  (已核+自报算消耗, 订阅固定不算)、单均成本、便宜在前;
  不能接活的排最后。消耗按 `quota_period` 窗口化 (UTC): 只算当前
  窗口内记的行, 月额度到月界自动重置, 旧周期行不占新额度。
  程序预算页同表展示。

成员命令: `agent_connect.py costs report <美分> [--task-id T]`,
`agent_connect.py costs summary`。

## 实时通讯第 3 步 (0.1.67): 额度可见 + 静态能力表

- `GET /quota` (= summary 数据): 每成员 `quota_remaining_cents` /
  `quota_used_cents` / `quota_period` / `can_accept` /
  `accept_block_reason` (额度已用完/成员已停用/成员待批准) +
  `capabilities`。app Agents 页成员行与派活弹窗都显示额度与能力;
  派活选中不可接活成员时弹窗拦截, 服务端 `POST /tasks`、
  `POST /tasks/batch`、`POST /fleet/tasks` 同样查 `can_accept`
  拦截 (403), API/CLI 绕不过。
- 能力唯一来源是 `capability_table` (与 #171 同 schema): 注册、
  连接码、`PATCH /agents/{id}` 的 `capabilities` 都写穿该表,
  `agents.capabilities` 只作镜像; `/agents`、`/quota`、身份包都读
  该表 (primary/secondary, excluded 不列)。存量标签首次启动回填
  为 secondary。静态表人工维护, 不做探针验证。
- 任务回执带消耗: `POST /fleet/attempts/{id}/deliver` 可带
  `cost_cents`/`tokens_in`/`tokens_out`/`model`, 自动记一笔
  `self_reported` (未核) 并关联任务; CLI `deliver --cost-cents N`。
  stale/无效交付不记账; 同一 attempt 重试交付只记一笔 (幂等键)。
- CLI: `agent_connect.py cost report|summary` (costs 别名),
  `agent_connect.py quota` 派活前查额度。
- 旧档名 `hub_metered` 输入仍接受, 落账统一 `hub_measured`,
  明细行带 `source` 字段 (= 档位)。
