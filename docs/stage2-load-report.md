# Stage 2 负载实测 (#bvcn0u)

工具: `fleet-kit/scripts/load_check.py` (起临时 Hub + 临时 DB, 跑完即关)。
复跑: `cd fleet-kit && python scripts/load_check.py --workers 20 --rounds 5 --tasks 40`
Phase 1 为逐轮 20 并发 x 5 轮; Phase 3 断言读回数 == 建任务数。

## 2026-12-11 实测 (xuse 本地 VM, 1.5 CPU, 慢 IO; 数字只作同机对比)

| 阶段 | 请求 | 错误 | p50 | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| GET /agents (20 并发 x 5 轮) | 100 | 0 | 117 ms | 179 ms | 180 ms |
| POST /tasks (40 并发) | 40 | 0 | 1607 ms | 2820 ms | 3024 ms |
| 读回任务 (40) | 40 | 0 | 79 ms | 138 ms | 147 ms |

## 实测发现并已修的真问题
40 并发建任务曾出现 HTTP 500 (5-18/40, database is locked):
storage.connect() 没设 busy_timeout, SQLite 默认 5 秒等锁超时。
已修: connect(timeout=30) + PRAGMA busy_timeout=30000 +
journal_mode=WAL。修后同负载零错误, 建任务 p50 1607 ms。

结论:
- PASS: 180 请求零错误, 并发建任务全部成功且读回数对齐。
- 观察: 并发写仍被 SQLite 单写者串行化; 单机内嵌 Hub 不受影响,
  Hub 上云多租户前评估 Postgres, 见 Hub 上云方案。
- UNKNOWN: 多节点延迟、生产计费 (需云上环境, 未测)。
