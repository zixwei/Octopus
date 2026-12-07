# A8 任务 1: T01-T15 逐项证据包 — 2026-12-06 09:18 ET, main 5dac809

任务卡: #th6gvf (for xuse, muse 08:06 ET 定口径 (a) 证据先行)。
方法: 每项跑对应测试文件批 (venv pytest, 本地实测); T01/T02 另跑 100 轮/100 次量级专测;
T06 另跑真杀进程 + 重启计时专测; T12 另跑密钥轮换探针。全部证据在本目录。

## 总览

| 项 |  verdict | 证据 |
| --- | --- | --- |
| T01 100 轮往返投递 | PASS | 批 18 passed; 量级专测 100/100 确认往返 + 双方回执 (t01_100_runs.jsonl) |
| T02 100 次重复投递幂等 | PASS | 批 44 passed; 量级专测 100/100 重放无重复行 (t02_100_runs.jsonl) |
| T03 100 次状态跟踪 | PASS | 批 29 passed; 含非法回退 400 专测 (test_illegal_transition_is_400) |
| T04 委派 (20 轮口径) | PASS | 批 43 passed; 委派白名单正反向全测 (test_p11_task_delegation.py) |
| T05 取消 (20 轮口径) | PASS | 批 49 passed; 含取消后终态不可复活 (test_cancelled_is_terminal) |
| T06 断连恢复 (≤5 分钟) | PASS | 批 2 passed (断开-恢复端到端 + 重放); 计时专测: 停机 0.64 秒, 任务/消息存活, 恢复后可写 (t06_recovery.json) |
| T07 未授权全拒 (20 次口径) | PASS | 批 82 passed (test_t01_t08 + status_authz + audit_access + b2_bruteforce) |
| T08 跨租户全拒 (20 轮口径) | PASS | 批 42 passed (test_t08_cross_tenant_task_isolation + tenant_send_as) |
| T09 审计关联 | PASS | 批 11 passed (test_t09_correlation.py) |
| T10 超预算暂停 | PASS | 批 17 passed (test_t10_budget.py + frozen 契约) |
| T11 A2A 推送认证 | PASS | 批 8 passed (test_t11_a2a_push.py) |
| T12 JWS webhook | PASS | 批 12 passed; 轮换探针 PASS: 新 kid 立即 202, 旧 kid 撤销前 202, 撤销后 401, 新 kid 仍 202 (t12_rotation.json) |
| T13 Agent Card 验签 | PASS | 批 11 passed (含撤销 kid INVALID) |
| T14 产物完整性交付 | PASS | 批 10 passed (test_t14_artifact.py) |
| T15 沙箱权限边界 | PASS | 批 16 passed (test_t15_sandbox.py) |

全套件基线 (同 commit, 同环境): 471 passed / 1 skipped, 33.32 秒, exit 0
(/tmp/a8-full-suite.log)。

## 对 gap 分析 (#r96j90) 的订正

1. T01 回执: 旧 runner 称 "PASS 不可能, 无回执接口" — 已过时。现 `POST
   /tasks/{id}/messages/{mid}/receipt` 已实现 (须接收方本人 agent key,
   租户 key 会 401), 量级专测 100/100 确认往返 + 回执, T01 为 PASS。
2. T02-T07 文件名里字面 0 命中属实, 但语义均有专测覆盖 (见上表测试名),
   不是无覆盖。映射关系以本包为准。
3. T04 委派: 旧 runner 称 UNKNOWN (原型无委派端点) — 已过时。Stage 1
   已实现委派白名单, test_p11_task_delegation.py 正反向全测, T04 为 PASS。
4. T06: 旧称 "未见专测" — 不完全。Stage 1 已有断开-恢复端到端与重放
   两专测 (客户端重连口径); 本包补了真杀进程 + 重启计时: 停机 0.64 秒,
   远低于 5 分钟目标, 数据存活、恢复后可写, T06 为 PASS。
5. T12 轮换/撤销: 已核实。撤销有专测 (revoked kid 401, 两处);
   轮换本包探针验证通过: 新 kid 发布即生效, 旧 kid 撤销前继续有效,
   撤销立即生效无宽限期, 与冻结 spec 一致。
6. C 线 20 轮重跑不含在本卡 (按卡面, 待主人定, 另卡)。

## 逐项证据位置

- 批日志: T01.log … T15.log; 汇总: summary.json, verdicts.json。
- 量级专测: scale_t01_t02.py, scale_summary.json, t01_100_runs.jsonl, t02_100_runs.jsonl。
- T06 计时: t06_recovery.py, t06_recovery.json。
- T12 轮换: t12_rotation_probe.py, t12_rotation.json。
- 批脚本: run_batches.py (venv: /tmp/a8-venv, pytest 9.2.0, requirements.txt)。

## 待 A8 任务 2 (#14) 引用

§14.4 八项中, 本包支撑: 核心协作流程 (T01-T05)、关键安全测试
(T07/T08/T11/T12/T15)、多租户隔离 (T08)、双通道推送认证 (T11/T12)、
任务与产物交付规则 (T09/T14)、成本控制 (T10)、测试结果可重复
(CI 每轮跑 + 本包全量复现)。独立复审通过一项不在本包, 由 wuse 复审。
