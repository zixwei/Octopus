# Buildathon 12-17 演示: 派单全过程可视化 (#b9f7g0)

里程碑: 12-17 派单全过程可视化可演示。一条链讲清: 派单 → 认领
(认领即 ACK) → 租约 → 心跳历史 → 交接快照 → 交付 → 验收 → 审计,
全部在任务详情页「派单时间线」一条事件流里。

## 演示方式 (二选一, 推荐 A)

### A. 脚本造数 + App 对照 (现场最稳)

1. 起一个演示 Hub (与 `fleet-kit/demo.sh` 同一环境契约, 密钥由
   `scripts/gen_keys.py demo --shell` 现场生成, 不用任何真实密钥):

   ```bash
   cd fleet-kit
   eval "$(python3 scripts/gen_keys.py demo --shell)"
   export AI_FLEET_TASK_DELEGATION='{"demo-tenant": {"orchestrator": ["worker"]}}'
   export AI_FLEET_DB="sqlite:///$(pwd)/.demo-timeline.db"
   rm -f .demo-timeline.db
   python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8765 &
   ```

2. 跑造数脚本 (走真实 HTTP 接口, 每步断言时间线检查点):

   ```bash
   FLEET_HUB_URL=http://127.0.0.1:8765 python3 scripts/demo_timeline.py
   ```

   脚本建任务 `T-DEMO-1217`, 依次: 派单 → worker 认领 (ACK 延迟
   打印) → 三拍心跳 (工作中 → 卡住 → 工作中) → 写交接快照 →
   交付 (带自报成本行) → reviewer 验收通过。每步打印事件流与
   租约 / 心跳历史 / gaps, 全部通过才 exit 0 并打印 DEMO PASS。

3. 打开 App 连上这个 Hub, 进任务详情页看「派单时间线」: 事件流
   里派活 / 接活 / 心跳拍 / 已确认收到 / 交付 / 验收通过按时间排,
   顶部租约横幅, 底部 ACK 延迟、结果、审计条数、成本、心跳历史
   条数与最新一拍。与脚本打印的检查点逐条对照讲。

### B. 纯接口演示 (无 App 时)

只跑第 2 步脚本, 用它打印的 5 个检查点讲解; 或手工
`GET /fleet/tasks/T-DEMO-1217/timeline` 看 JSON 读模型
(字段契约见 `docs/buildathon-timeline-audit.md`)。

## 讲解要点 (每步看什么)

| 步 | 动作 | 时间线上看什么 | 讲什么 |
|---|---|---|---|
| 1 | 派单 | `dispatched` 事件, ACK 待确认 1 | 派单即落账本链, 投递等 ACK |
| 2 | 认领 | `claimed` + 首拍心跳 + `ack`, 租约 active | 认领即 ACK (G-20), 租约 4 小时申报, 首个 ACK 延迟实测 |
| 3 | 心跳 x3 + 快照 | 心跳拍 工作中/卡住/工作中 入流, 快照进结果区 | 心跳历史追加式落库 (0.1.71), 卡住不空等, 快照可交接 |
| 4 | 交付 | `delivered` + 完成拍, 租约转 ended, 成本行 | 交付只进待审, 执行者不自标完成; 成本自报未核明示 |
| 5 | 验收 | `accepted`, 审计条数与最新 hash | 验收人独立验收, 审计 hash chain 留痕 |

## 如实边界 (演示时主动说)

- 路由器事件 (技能检索 / 选中 / 风险拦截) 由路由器核心按契约写
  账本; 联调前时间线报 `no_router_events` 缺口, 不造假。核心联调
  后同一事件流自动出现路由器拍, 展示层零改动。
- 心跳历史自 0.1.71 起记录; 更早任务的心跳无序列, 页面明示
  "历史记录上线前的任务", 不回填。
- 12-18 的结果 + 审计独立页已落地 (0.1.73): 任务详情「结果与审计」
  按钮进独立页, 脚本第 6 步断言审计页 (链校验、尝试、ACK 终态、
  成本三档、导出文本)。Nexus 证明接入点已留好, coupon 未到时
  审计页 Nexus 区明示「未配置 (coupon 待到)」, 不造假; 三步留证见
  `docs/buildathon-nexus-proof.md`。

## 兜底

- 脚本任何一步 FAIL 会打印接口返回并 exit 1: 先看 Hub 日志与
  `GET /health`; 换端口重跑时任务号用 `FLEET_DEMO_TASK_ID` 换新号
  (旧号在同一库里会撞 `exists`)。
- 现场无网 / Hub 起不来时: 用 B 方式的检查点输出录屏或截图讲
  (脚本在开发机实测 DEMO PASS, 输出即讲解稿)。
