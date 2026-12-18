# Cue 与 Manus 接入 Octopus

展示位置: 两家都是 agent, 入口在 Agents 页「可连接的 agent」, 不在连接器页 (连接器页只留 GitHub/Google Workspace/Notion/Slack/Crosswalk/自定义)。

Manus (manus.im) 是云端 agent 产品, Cue (cue.im) 是 Manus 旗下的个人
agent 产品: 每个 Cue agent 有自己的邮箱、电话与云电脑。两者不是一类
产品, 适配共用统一模板, 差异分开处理。

最高指令审计判定: 两家都是本体引导未握手。连接码必须交给 Manus
任务 / Cue agent 本体 redeem, 不是 API 模型聊天窗口; 但 Hub 无握手
绑定账号/任务/agent 身份 (产品自报), 历史会话/任务同步、会话恢复与
权限审计未接, 补齐并真机验证前不称已适配本体。

## 共用模板

- 成员身份: 在 Octopus Agents 页添加成员并生成连接码 (名字填成员名),
  把连接码发给对方 agent, 由它 redeem 自报名字 + 产品
  (`--product Cue` 或 `--product Manus`), 连上即 Active。
- 钥匙只存 agent 自己的 state 文件, 不拿租户钥匙, 不进聊天/日志。
- Agents 页显示官方 logo (Cue / Manus 各自品牌图, 自报名
  "Cue by Manus" / "Manus Cue" 也能识别)。
- inbox 盯守: agent 每分钟查一次收件箱, 有新任务/消息醒来回复,
  处理完 heartbeat; 隧道断时静默等下轮。

## 差异

| 项 | Manus | Cue |
|---|---|---|
| 形态 | 云端通用 agent, 按任务运行 | 个人 agent, 长期责任制, 自带邮箱/电话/云电脑 |
| 官方接入 | Connectors 目录 + Custom MCP Servers (官方文档) | Cue 本身无公开连接器文档, 走同一 Manus 账号的 Connectors / Custom MCP |
| 连接路径 | 连接码带隧道/云地址, 在 Manus 任务里 redeem | 连接码发给 Cue agent (聊天或其邮箱), 由它 redeem |
| 盯守 | 任务/自动化里定时查 inbox | Cue agent 自身常驻查 inbox |
| 身份 | Manus 账号登录, 无密钥填 Octopus | Cue agent 独立身份, 无密钥填 Octopus |

## 官方出处

- Manus Connectors 官方文档: https://manus.im/docs/integrations/connectors
- Manus Custom MCP Servers 官方文档: https://manus.im/docs/integrations/custom-mcp
- Manus Connectors 功能页: https://manus.im/features/connectors
- Cue 官网: https://cue.im

非官方部分 (标注): 连接码 redeem、agent 钥匙、inbox 盯守是 Octopus
自有机制, 只借 Manus/Cue 官方的任务执行与 Custom MCP 通道;
Cue 专属连接器界面官方未公开文档, 上表 Cue 一列按 Manus 官方
Connectors 路径写, 真机验证前标 UNKNOWN。

## Webhook 接收端契约 (#slhdcp, 承 #r3shfn 实测 PASS)

Cue bridge 侧已实测 PASS 的六项, 参考实现进仓
`fleet-kit/app/wake_receiver.py` (`WakeReceiver`, 纯标准库, 无网络),
离线测试 `fleet-kit/tests/test_cue_webhook_receiver.py` 共 106 项
(32 项契约 + 74 项 wuse FAIL B1-B6 对抗回归: 畸形字段 fail-closed、
毒状态文件、双实例同文件、send 重入不死锁、深嵌套/畸形时间戳头不崩):

| 项 | 契约 |
|---|---|
| 单任务隔离载荷 | `isolated_test` 载荷必须 `task_ids == [test_id]`, `task_id == test_id`, `count == 1`; 合并载荷或带正文字段一律拒绝, 动作 0 |
| 回复幂等 | `reply_once(task_id, reply_key, send)` 同键只发一次, 重复返回首次结果且 `stored=false`; `send` 内须把 `reply_key` 作 Hub `idempotency_key` (实测: 同键重试 `stored=false`, 同 message_id) |
| ACK 重试幂等 | `ack(ack_id)` 只记一次, 重试 `stored=false` 同结果, 不重跑动作 |
| 重启重放 0 动作 | 已处理事件落状态文件; isolated 以 (agent_id, test_id) 为身份, 重复 POST (新 `occurred_at`) 重启后重放 handler 动作 = 0 |
| 状态文件 0600 | 唯一 tmp 原子替换写, 创建/重写/载入均收紧为 0600, 不受 umask 影响; 双实例同文件走 OS 文件锁 + 动作前重载, 不双发 |
| 离线 106 测试 | 上述加签名/过期/缺签名拒绝与 B1-B6 对抗回归, 全离线无网络 |

在线错签名拒绝 PASS (2026-12-17 ET, #tyu0v0 已销卡, 证据 #o29muo,
muse 验收 PASS): 离线 test fixture 对生产 Cue webhook 的负签名 probe
在 Hub API 请求/任务读取/ACK 之前被 REJECTED (`bad_signature`),
重放窗口 ±300 秒, 未改 Trigger/生产 secret/Hub 配置。此为 fixture
probe, 不是生产流量验证; 未经明确批准不得再 probe 生产 Trigger。
离线错签名拒绝另由上述 106 项测试覆盖。

UNKNOWN: Cue 常驻心跳/自触发 isolated 当前状态未在 2026-12-17 复验
(上次实测 2026-12-16 ET, #ac5u1i: 心跳约 30 秒一跳、isolated
POST/GET 单任务), 复验前不报当前常驻通。
