# #e4rha2 / #dr55ju 设计 (设计先行, 待 wuse exact-head 复核, muse 验收)

AMD 二读: DeepSeek-V4.1-Flash 给状态机/幂等键/竞态清单; Gemma-4-31B-IT 补边界 (恢复vs升级竞态, 去重窗内级别跳变, 提醒与超时临界, 先到先得须原子 CAS); Qwen4-35B-A3B 本次返回 None, 未采用.

## #e4rha2 健康告警分级/去重/映射

状态机: OPEN -> (30min 窗内同因) SUPPRESSED 计数 -> (first_seen+2h) ESCALATED 一次 -> (恢复) RECOVERED 只报一次 -> 关闭, 同因再触发开新周期.
DB 断连单独防抖: 连续失败达阈值 (默认 3) 才进告警流, 连续成功达阈值 (默认 2) 才算恢复, 抖动不报.

条件落点:
- 同因 30min 窗: cause 指纹为键, 窗锚点 = 周期 first_seen, 窗内同因只计数不重报; 跨窗仍未恢复则重报一次并开新窗 (升级计时不重置).
- 2h 升级起点: escalate_at = first_seen + 2h, tick 扫描, CAS 保证只升级一次; 恢复先到则不升级.
- 恢复只报一次: recovered_reported 标志 + 周期关闭, 重复恢复事件无输出.
- DB 断连防抖: 见上, 阈值可配.
- 三类立即不吞首报: IMMEDIATE_CLASSES (默认 security/data_loss/service_down, 正式三类名待 muse 定版) 首报绕过去重直达; 同周期后续同因仍去重, 不刷屏.
- 级别跳变 (Gemma 边界): 窗内 severity 升高立即报 severity_up, 不被去重吞; 降级不报.
- 映射: severity -> channel 映射表可配 (critical->[page,chat], warning->[chat], info->[log]).

持久化字段 (生产): cause_hash, cycle_id, severity_max, first_seen, window_start, escalate_at, state, suppressed_count, recovered_reported, debounce_count. 唯一约束: (cause_hash, cycle_id) 与恢复/升级事件幂等键 (cycle_id+RECOVERED / cycle_id+ESCALATED).
竞态: 同因并发靠唯一约束 upsert; 升级 vs 恢复靠状态 CAS, 败方重读.
骨架实现: alert_engine.py 内存版同语义, 接口可换 DB store.

## #dr55ju MCP 写确认超时催办/拒绝

依赖 D 信封: create 必须带 envelope {envelope_id, requester, action, payload_hash}, 缺字段或 envelope_id 未注册 -> 默认拒绝, 不进 PENDING.

状态机: PENDING -> CONFIRMED / REJECTED / TIMEOUT_REJECTED (终态先到先得); PENDING -(4h 桶)-> REMIND 事件 (4/8/12/16/20h 各一次); PENDING -(验收人缺席)-> 改派新验收人, 仍 PENDING 不放行, 旧验收人迟到确认拒收.

条件落点:
- 计时持久化: created_at/deadline/reminded_slots 落盘 (骨架 JSON 原子写, 生产 DB), 调度器扫表不用内存 timer, 重启恢复.
- 4h 提醒幂等: 幂等键 req_id+slot, reminded_slots 持久化, 重复扫描不重发.
- 24h 竞态先到先得: 终态迁移在锁/CAS 下原子完成, confirm 与 timeout 谁先落终态谁赢; deadline 后到达的 confirm 一律输给超时 (服务端接收序为准).
- 验收人缺席改派不放行: reassign 只换 assignee 并记 history, 状态不变, 不产生确认.
- R-01 不绕过: decide 前置 r01_check 钩子硬校验, 无开关可关; 不通过 -> REJECTED(reason=R01).
- 未注册默认拒绝: assignee 或 envelope 未注册 -> REJECTED(reason=UNREGISTERED), 不进 PENDING.

持久化字段: req_id, envelope_id, state, created_at, deadline, reminded_slots, assignee, reassign_history, decided_at/by/source, version.
竞态: 生产用 UPDATE ... WHERE state=PENDING 的 CAS + 终态唯一约束; 骨架用锁同语义.

## 测试
test_cards.py 覆盖两卡全部条件 + Gemma 边界 (窗内级别跳变, 恢复后新周期, deadline 后 confirm 输, 改派后旧人确认拒, 重启恢复计时).
真机/生产接线: UNKNOWN, 本包为设计+骨架, 不算接生产路径.

## wuse FAIL B1-B4 对照 (2026-12-25, AMD DeepSeek-V4.1-Flash 二读)
| 项 | 修法 | pin 测试 |
|---|---|---|
| B1 wiring | wiring.py 适配层接真入口: main.py GET /health payload -> HealthAlertWiring.health_tick; mcp_policy.classify CONFIRM -> McpConfirmWiring.mcp_gate 建 ConfirmEngine req 并镜像 approvals.request_approval; confirm_tick 催办/超时. UNKNOWN: main.py 路由尚未 import 本模块, 生产 scheduler 未接, 不算已接生产 | test_b1_wiring_health_and_mcp_gate (fake 真入口 callable) |
| B2 R-01 fail-closed | 无 hook/不可调用/抛异常/返回非 True 一律 rejected R01; reject 决策不经 hook (安全方向) | test_b2_r01_missing_or_raising_hook_rejects |
| B3 immediate 跨类首报 | cycle 记 reported_immediate 集合; warning metric t0 后 security t60 必报 immediate, 同类后续去重, 另一 immediate 类再报 | test_b3_immediate_cross_class_not_swallowed |
| B4 reminder 晚 tick | 不 coalesce: 21h 晚 tick 补 slots1-5 各一次按序, reminded_slots 持久化幂等 | test_b4_late_tick_backfills_slots_1_to_5 |
| B4 reassign 过 deadline | reassign now>=deadline 直接 timeout_rejected 终态, 不改派不放行 | test_b4_reassign_past_deadline_timeout_terminal |
| Minor | invalid severity 返回 invalid 事件不 KeyError 不建 cycle; envelope 字段须非空字符串否则 UNREGISTERED | test_minor_* |
测试: 19/19 PASS (原12+新7).
