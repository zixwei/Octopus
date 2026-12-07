# #18 性能基线与成本控制核验报告 (初版) — 2026-12-06 09:20 ET, main 5dac809

任务卡: #v1fqto (for xuse, muse 08:06 ET 定口径 (a) 证据先行)。
方法: 本机回环真 Hub (uvicorn) 实测; 恢复时间引用同 commit、同轮次的
T06 计时专测; 成本控制用 TestClient 预算探针 (与 test_t10_budget.py
同口径)。全部数据在本目录 baseline.json。

## 1. 实际延迟 (本机回环, 单节点 SQLite Hub, 每操作 N=50)

| 操作 | 均值 ms | p50 ms | p95 ms | 最大 ms |
| --- | --- | --- | --- | --- |
| GET /health | 1.45 | 1.37 | 2.11 | 2.29 |
| POST /tasks | 4.56 | 4.23 | 6.63 | 7.99 |
| POST /tasks/{id}/messages | 5.11 | 4.81 | 6.52 | 6.96 |
| GET /tasks/{id}/messages | 3.56 | 3.29 | 5.11 | 6.00 |
| GET /audit/verify | 5.38 | 4.60 | 8.34 | 15.75 |

口径: 含 HTTP 往返的端到端延迟, 非纯函数耗时; 单机 SQLite, 无外部
服务、无并发压测。本机数据, 不代表生产部署延迟。

## 2. 恢复时间 (T06 断连恢复, 目标 ≤5 分钟)

- SIGKILL 后重启: 停机 0.64 秒 (目标 300 秒), 任务与消息存活,
  恢复后可写新消息。 verdict PASS。
- 证据: a8-task1/t06_recovery.json (同 commit, 同轮次实测)。
- 另: 客户端重连口径已有两专测通过 (断开-恢复端到端、断线重连后重放)。

## 3. 成本控制效果 (限额 10000 cents, 夹具值; 生产限额由 owner 设定)

| 场景 | 结果 |
| --- | --- |
| 用量 0.5x, 新建 NON_ESSENTIAL | 200 允许 |
| 用量 1.0x, 新建 NON_ESSENTIAL | 403 budget_exceeded; 用量不变、无新建任务、pause 事件已记、trace id 已回显 |
| 用量 1.0x, 新建 REQUIRED (audit) | 200 允许 |
| 外部模型/API 花费 | $0 (本机运行, 无外部调用; 权威成本源为 metering 记录, 非 token 估算) |

verdict PASS。

## 4. 供任务 2 (#14 Go/No-Go) 引用

- 延迟基线: 见 §1 (本机回环, N=50)。
- 恢复时间: 0.64 秒 (目标 ≤300 秒)。
- 成本控制: 超限拒绝 + 在途保留 + 审计继续, 均已实测 (T10 批 17 passed 另见任务 1 证据包)。
- 未测: 并发压测、多节点部署延迟、生产账单口径 (无生产部署, 无法测)。
