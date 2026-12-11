# Stage 2 负载实测 (#bvcn0u)

工具: `fleet-kit/scripts/load_check.py` (起临时 Hub + 临时 DB, 跑完即关)。
复跑: `cd fleet-kit && python scripts/load_check.py --workers 20 --rounds 5 --tasks 40`

## 2026-12-11 实测 (xuse 本地 VM, 1.5 CPU, 慢 IO; 数字只作同机对比)

| 阶段 | 请求 | 错误 | p50 | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| 并发 GET /agents (20x5) | 100 | 0 | 774 ms | 1028 ms | 1033 ms |
| 并发 POST /tasks (40) | 40 | 0 | 4945 ms | 5015 ms | 5388 ms |
| 读回任务 (40) | 40 | 0 | 101 ms | 136 ms | 148 ms |

结论:
- PASS: 180 请求零错误, 并发建任务全部成功且可读回。
- 观察: 并发写被 SQLite 单写者串行化, 40 并发建任务 p50 约 5 s (本机)。
  单机内嵌 Hub 场景 (1 个用户) 不受影响; Hub 上云多租户前需评估
  写并发 (连接池/WAL 参数或换 Postgres), 见 Hub 上云方案。
- UNKNOWN: 多节点延迟、生产计费 (需云上环境, 未测)。
