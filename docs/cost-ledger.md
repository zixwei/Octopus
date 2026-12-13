# 成本账三档

派活前要知道谁还有额度、谁便宜, 但各家没有统一账单接口。账先有,
精度后补, 每行标明可信度, 估算不冒充实测。

| 档 | 谁记 | 可信度 | 说明 |
|---|---|---|---|
| `hub_measured` Hub 实测 | 主人/Hub (租户钥匙) | 已核 `verified=true` | Hub 自己直调 API 量到的实数 |
| `self_reported` 自报 | 成员自己 (成员钥匙) | 未核 `verified=false` | 任务回执里自报消耗, 只能报自己的 |
| `subscription` 订阅固定 | 主人 (租户钥匙) | 固定成本 | 订阅席位月费, 不算额度消耗 |

成员不能记 Hub 实测或订阅档, 也不能替别人报; 额度档案只有主人能设。

## 接口

- `POST /costs` 记一笔: `tier`、`agent_id`、`task_id`、`amount_cents`
  (美分整数)、`tokens_in/out`、`model`、`note`、`period`。
  成员钥匙不带 `tier` 默认自报档。
- `GET /costs?agent_id=&tier=` 账本明细。
- `PUT /costs/agents/{id}/profile` 主人设额度档案:
  `quota_cents`、`quota_period`、`subscription_cents` (月固定)。
- `GET /costs/summary` 派活视图: 每成员三档消耗、额度剩余
  (实测+自报算消耗, 订阅固定不算)、单均成本、便宜在前;
  额度用完的排最后。程序预算页同表展示。

成员命令: `agent_connect.py costs report <美分> [--task-id T]`,
`agent_connect.py costs summary`。

## 实时通讯第 3 步 (0.1.67): 额度可见 + 静态能力表

- `GET /quota` (= summary 数据): 每成员 `quota_remaining_cents` /
  `quota_used_cents` / `quota_period` / `can_accept` /
  `accept_block_reason` (额度已用完/成员已停用/成员待批准) +
  `capabilities`。app Agents 页成员行与派活弹窗都显示额度与能力;
  派活选中不可接活成员时弹窗拦截并提示换人或先调额度。
- 静态能力表人工维护, 不做探针验证: 主人 `PATCH /agents/{id}`
  带 `capabilities: ["代码", "复核"]` 改标签 (app 编辑成员弹窗同),
  派活时可见。
- 任务回执带消耗: `POST /fleet/attempts/{id}/deliver` 可带
  `cost_cents`/`tokens_in`/`tokens_out`/`model`, 自动记一笔
  `self_reported` (未核) 并关联任务; CLI `deliver --cost-cents N`。
- CLI: `agent_connect.py cost report|summary` (costs 别名),
  `agent_connect.py quota` 派活前查额度。
- 旧档名 `hub_metered` 输入仍接受, 落账统一 `hub_measured`,
  明细行带 `source` 字段 (= 档位)。
