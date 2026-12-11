# 订阅状态显示 (#c98gun part 2)

状态口径以 Hub 为准, 客户端只显示, 不改准入逻辑。

| Hub 状态 | 显示 | 提醒 |
|---|---|---|
| valid | 有效至 <到期日> | 7 天内到期: 黄色「N 天内到期」 |
| expired | 已过期 (<到期日>) | 红色 |
| pending_verification | 待核验 | 灰色说明 |
| revoked | 已撤销 | 灰色说明 |
| missing | 无记录 | 灰色说明 |

- `GET /agents` 每行带 `subscription_status` 与 `subscription_expires_at`
  (被判定那一行订阅的到期时间, 无记录为 null)。
- 成员列表状态行追加到期/过期提醒; 设置「订阅」组每行显示同一文案,
  点开看套餐与有效期详情。
- 已暂停 (suspended) 成员状态行显示「已暂停」; 派任务拦截在 Hub 侧,
  客户端文案见 `assignmentBlockReason`。
- 状态随成员列表刷新 (SSE 事件触发重拉) 更新, 不新增轮询。
