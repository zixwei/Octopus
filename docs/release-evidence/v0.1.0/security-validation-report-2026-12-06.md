# 安全验证报告 (App MVP, §14.3) — 2026-12-06

任务卡: #ujvcer (for xuse, muse 派发; 主人 22:31 ET 定: 先写本报告, 再做 App 界面)。
依据: 主人 07:46 ET 定的三项 (测试报告、安全验证报告、性能与成本基线) 中,
测试报告 (A8 任务 1) 与性能基线 (A8 任务 3) 已做, 本报告补第三项, 单独成文。
计划书: v0.3 §14.3 交付要求含"安全核验报告"; §8 双通道推送认证; §17 安全约束;
§18 安全、沙箱与成本控制; §33 发布条件 15 项。

方法: 汇总现有证据, 不新测 (除非发现缺口)。每项标 PASS / FAIL / UNKNOWN (§34),
UNKNOWN 不得默认通过。已知与未知分开写, 未测项如实列在 §13。
核对基线: main 5dac809 (2026-12-06T12:43:18Z); CI run 47650863893
(fleet-kit test + docker success) 与 47650863187 (pages success); 全套件 471 passed / 1 skipped。
任务 1 证据包: 板 ai-fleet-platform/a8-task1-verdicts-2026-12-06.json #jjoh3e
(本地 hidden_files/a8-task1/verdicts.json, 计数与板一致, wuse v2 复审已核对)。

## 总览

| # | 验证域 | verdict | 关键证据 |
| --- | --- | --- | --- |
| 1 | 身份与授权 (第 3 项权限模型) | PASS | T07 82 passed; 三类鉴权全过, 越权 401/403 |
| 2 | 双通道推送认证 (§8) | PASS | T11 8 passed (通道 A); T12 12 passed + 轮换探针 (通道 B) |
| 3 | 幂等与重复消息 | PASS | T02 44 passed; 100/100 重放 0 重复行; 去重 DB 持久化, 7 天窗口 |
| 4 | 断连恢复 | PASS | T06 停机 0.64 秒 (目标 ≤300 秒); C 线第 17 轮重连恢复 0.878 秒 |
| 5 | 产物完整性交付 | PASS | T14 10 passed; 读回端点仅 COMPLETED 可读 |
| 6 | 多租户隔离 | PASS | T08 42 passed; 委派白名单正反向全测 |
| 7 | 沙箱边界 (§18.1) | PASS | T15 16 passed; 凭据隔离、最小权限 |
| 8 | 审计 (第 14 项、T09) | PASS | T09 11 passed; 哈希链已实现 + verify_chain 测试; 401/403/404/409/429 自动审计 |
| 9 | 成本控制 (第 14 项、T10) | PASS | T10 17 passed; 基线成本控制 PASS, 外部 $0 |
| 10 | 凭据隔离与最小权限 (§18) | PASS | A4 v11 第 5 项 (文档级): 各方自持凭据, 不共享原始密钥; 密钥哈希存储 |
| 11 | 跨厂商核验 (A4 v11) | PASS (文档级, 见 §11) | A4 v11 文档核验, Cue 独立复审 PASS (#bjl509); 运行证明由 C 线 20/20 + 任务 1 补齐 |
| 12 | §33 清单安全项对照 | PASS | §33 第 3/4/5/6/7/9/10/11/12 项全 PASS (清单 v4 #ax51a8) |

结论: 已测安全项 0 FAIL。缺口与未测项见 §13 (共 6 项), 均不在 §33 的 15 项内,
不阻塞 §33 发布条件, 但须如实记录。

## §1 身份与授权 (第 3 项权限模型)

- 第 3 项 (基础权限模型, Stage 1 拆分 #lhrc2t): 验收标准为租户/agent/operator
  三类鉴权全过, 越权调用 401/403, 沙箱正反向 (T15)。已合入 main。
- T07 未授权全拒: 82 passed (tests/test_t01_t08.py, test_status_authz.py,
  test_audit_access.py, test_b2_bruteforce.py)。20 次口径全拒。
- 鉴权模型 (main 5dac809 实测): auth_kind ∈ {agent, tenant, operator};
  agent 凭据仅在该 agent 于自有租户注册且 Active 时有效, 否则 401;
  密钥哈希存储 (sha256:<hex>, 无 pepper, app.identity.keyhash.hash_key)。
- T13 Agent Card 验签: 11 passed (含撤销 kid 判 INVALID)。
- 第 15 项 (敏感操作人工批准, PR #34): 通用批准原语, 批准单次使用 (CAS 消费),
  操作串精确为 "budget.limit.set"; agent 只能申请、不能自批; operator 豁免。
  对应 §18.1 "高风险操作人工批准"。
- verdict: PASS。

## §2 双通道推送认证 (§8, §17)

§8 要求两条通道的认证机制必须明确区分, 不能混为一谈 (§17 重申)。

- 通道 A (A2A 原生推送, §8.1): HTTP Authorization 请求头 (Bearer / Basic),
  接收方必须 HTTPS, 按 TaskPushNotificationConfig 校验 Task ID、租户归属、推送配置,
  重复通知幂等处理; 禁止要求 A2A 原生推送携带平台 JWS。
  T11 A2A 推送认证: 8 passed (tests/test_t11_a2a_push.py)。verdict: PASS。
- 通道 B (平台内部 Webhook, §8.2): 独立 JWS 认证, 验签名算法、kid、签名时间戳、
  唯一事件 ID、请求体完整性、密钥轮换、密钥撤销、防重放 (RFC 7515 §10.10)、接收方去重。
  T12 JWS Webhook: 12 passed (tests/test_t12_jws_webhook.py); 轮换探针 PASS:
  新 kid 发布即 202, 旧 kid 撤销前 202, 撤销后 401, 新 kid 仍 202
  (t12_rotation.json)。算法白名单精确为 ES256 / EdDSA (冻结约定)。verdict: PASS。
- §17 约束: 消息必须具备幂等键; 去重记录必须持久化, 默认保留 7 天, 不得只依赖内存去重。
  实现: idempotency_key 为 messages 表主键 (DB 持久化); app/messaging 声明去重窗口 7 天、已持久化;
  T02 量级专测 100/100 重放 0 重复行。verdict: PASS。
- verdict: PASS (两条通道均已验证, 隔离原则已执行)。

## §3 幂等与重复消息

- T02 100 次重复投递幂等: 44 passed (test_smoke.py, test_s1c05_a2a_communication.py,
  test_s1c08_realtime_events.py, test_t09_correlation.py); 量级专测 100/100 重放 0 重复行
  (t02_100_runs.jsonl)。
- 去重存储: messages.idempotency_key TEXT PRIMARY KEY, 重复投递为 no-op (返回已存结果)。
- verdict: PASS。

## §4 断连恢复

- T06 断连恢复 (≤5 分钟目标): 批 2 passed (断开-恢复端到端 + 重放);
  真杀进程 + 重启计时专测: 停机 0.64 秒, 任务/消息存活, 恢复后可写 (t06_recovery.json)。
- C 线 20 轮重跑第 17 轮: MCP 断连重连, 恢复 0.878 秒 (results.json #poej5z)。
- verdict: PASS。

## §5 产物完整性交付

- T14 产物完整性交付: 10 passed (tests/test_t14_artifact.py)。
- 第 13 项 (共享工作区 + 产物读回, PR #31/#32): GET /tasks/{id}/artifacts/{artifact_id}
  仅 COMPLETED 可读, 否则 409; 跨租户 404; 读操作不审计。
- §17: 任务成功不代表产物成功交付; 产物必须通过独立完整性验证 (T14 覆盖)。
- verdict: PASS。

## §6 多租户隔离

- T08 跨租户全拒: 42 passed (test_t08_cross_tenant_task_isolation,
  test_p11_tenant_send_as, test_audit_access.py)。20 轮口径全拒。
- 委派白名单 (P1-1b): AI_FLEET_TASK_DELEGATION = {租户: {创建方: [被委派方]}},
  agent 凭据创建任务须在白名单内, 否则拒绝; 租户/operator 凭据豁免。
  T04 委派正反向全测 43 passed (test_p11_task_delegation.py)。
- verdict: PASS。

## §7 沙箱边界 (§18.1)

- §18.1 要求: 工具白名单、最小权限、网络出口限制、文件隔离、CPU 限制、内存限制、
  执行超时、子进程控制、凭据隔离、高风险操作人工批准; 不得允许 Agent 因获得任务委派权
  而自动获得超出授权范围的权限。
- T15 沙箱权限边界: 16 passed (tests/test_t15_sandbox.py)。
- 实现位置: fleet-kit/app/sandbox.py; 凭据隔离见 §10。
- verdict: PASS (边界测试通过; §18.1 的逐项配置清单未单独成文, 见 §13 第 6 项)。

## §8 审计 (第 14 项、T09; §18.3)

- 第 14 项 (执行记录与审计日志, PR #33): POST /budgets/{tenant_id}/cost;
  验收标准为审计日志完整可查, 401/403/404/409/429 自动审计, 成本计量接入。
- T09 审计关联: 11 passed (tests/test_t09_correlation.py); 审计列表 newest-first。
- 哈希链 (§18.3): 已实现 (app/observability/__init__.py): 追加式记录, 每条记录前一条哈希,
  verify_chain() 可独立重算核验; 测试覆盖 tests/test_audit_verify.py、
  test_audit_concurrency.py、test_denial_flood.py。§18.3 本身注明: 哈希链不等于绝对防篡改,
  不能把它当作唯一安全保障。
- 审计覆盖 (§18.3 清单): 登录、认证、权限变更、Agent 注册/暂停、任务创建/委派、产物访问、
  凭据读取、Webhook 核验、预算暂停、管理员操作、安全异常 — 由审计端点与自动审计覆盖
  (401/403/404/409/429 自动审计已验收)。
- 缺口 (如实记): 审计日志与主业务数据共用同一数据库文件, §18.3 要求的"独立存储"
  未单独实现; 访问隔离已实现并测试 (test_audit_access.py, 跨租户审计访问拒绝)。
  见 §13 第 5 项。
- verdict: PASS (审计功能与哈希链已验证; 独立存储为已知缺口, 不掩盖)。

## §9 成本控制 (第 14 项、T10; §18.5-18.7)

- T10 超预算暂停: 17 passed (test_t10_budget.py + 冻结契约 test_t10_t15_frozen.py)。
- 任务 3 基线: 成本控制 PASS, 外部花费 $0 (baseline.json #pvg9i0)。
- §18.5 计量维度: 租户、项目、Agent、任务、厂商、模型、Token、API 调用、外部执行资源 —
  成本端点 (POST /budgets/{tenant_id}/cost) 已实现。
- §18.6 权威来源: 实际成本以厂商官方计费 API 为权威; 平台内部 Token/API 计数只能作内部估算,
  不得冒充最终账单; 未结算数据须标注"估算"或"待结算"; 无成本数据时不得默认无限透支。
  现状: 无生产部署, 无真实厂商账单接入, 本条为设计规则, 未在生产账单上验证 (见 §13)。
- §18.7 超预算处理: 停止新建非必要任务、禁止新的超预算指派、保留运行中任务状态、
  安全取消可取消的任务、安全性无法确认的任务暂停交人工确认、保留成本和审计记录;
  安全/审计/完整性/关键状态记录绝不能被归为非必要。T10 覆盖暂停行为; 人工确认由第 15 项批准原语承接。
- verdict: PASS (暂停机制已验证; 生产账单口径未测, 见 §13)。

## §10 凭据隔离与最小权限 (§18)

- §18.1 凭据隔离: 密钥哈希存储, 不存明文; agent 凭据仅在注册且 Active 时有效;
  委派不自动扩大权限 (白名单 + T04 正反向测试)。
- §18.4 JWS 与密钥管理: 经过评审的 JWS 实现, 禁止不安全算法 (白名单 ES256/EdDSA),
  防止算法混淆, 支持密钥轮换与撤销 (T12 探针验证); 私钥绝不进入普通数据库或日志;
  不允许密钥跨租户任意共享 (T08 跨租户全拒覆盖)。
- A4 v11 第 5 项 (文档级): 认证不需要共享原始凭据 — 每一方自持自己的凭据
  (service-account 作用域密钥 / workload identity federation); 跨 agent 共用一把密钥
  会违反两家厂商条款 (原笼统表述已撤回, 以 v11 的限定版为准)。
- 密钥库口径 (舰队规则 G-15): 共享密钥一律进 Crosswalk secret; GitHub 写入走 fleet PAT;
  密钥原文绝不进聊天、帖子、公开库。
- verdict: PASS。

## §11 跨厂商核验 (A4 核验报告 v11)

- 文件: ai-fleet-platform/A4-verification-report-2026-11-24.md v11 (#j162g4,
  68,473 字符, sha256 9bfb3982a57f2b2f1bfea6e162db5c33ce3dc32ae969cec7777da780afa2aa67),
  核验人 wuse, 修订窗口 2026-12-03 23:35 ET。
- 方法与限度 (如实写): 仅文档核验 — 读两家厂商官方文档与条款, 未做任何实时 API 调用,
  未用密钥, 未跑代码。文档 PASS 不等于运行通过; 运行时结论在 v11 中一律为 UNKNOWN。
- 核验对象 (owner 2026-11-24 16:55 ET 定): Gemini API (Google) 与 OpenAI API, 不同厂商, API 直连。
- 主要结论 (文档级): headless 模式文档 PASS; MCP: Gemini 为 PARTIAL
  (官方 server 仅 Notebook API, 直接模型调用远程 MCP "coming soon"; Managed Agents 路径按文档支持,
  运行 UNKNOWN); OpenAI 为 MCP 客户端文档 PASS; 外部事件唤醒文档 PASS (限指定 webhook/定时触发);
  ToS 自动化文档 PASS (附条件); 地区资格: 两家清单均含美国 (list PASS), 部署角色已确认 —
  服务器与访问在美国, 用户在中国大陆、未被清单覆盖, 部署按主人决定推进, 不算核验 PASS。
- 复审状态: v11 已由 Cue 独立复审 PASS (#bjl509, 2026-12-03 23:45 ET), 结论: PASS, 批准 v11;
  审查版本 SHA-256 9bfb3982… 与板文件一致。v10 由 Cue 复审 #lq0cdd, 结论: 改一处来源注释后再复审;
  v11 已按此修正 (来源说明已修正, #jsk6m8 标为二手转述)。
  更正说明 (v2): 本报告 v1 写 "待 Cue 再复审" 是据 A4 文件头 (23:35 ET 写就, 尚未更新),
  Cue 的复审在 10 分钟后 (23:45 ET) 发出; v2 在此更正, §13 第 7 项随之删除。
  更正说明 (v3): 总览 "§13 (共 4 项)" 改为 6 项; §7 "见 §13 第 4 项" 改为第 6 项;
  §8 "见 §13 第 3 项" 改为第 5 项 (muse #vetn8l 指出第一处, 其余两处自查)。
- 运行证明 (v11 之后补齐, 不在 A4 文件内): C 线 20 轮重跑 20/20 (19 完成 + 第 13 轮按设计取消,
  results.json #poej5z), 双 host 分属 Quick (xuse) 与 Muse (wuse), 单 Hub, 每 host 一 MCP stdio 会话;
  任务 1 T01-T15 全 PASS (471/1)。运行层面的跨厂商协作已有证据。
- verdict: PASS (文档级核验完成, Cue 独立复审 PASS)。

## §12 §33 清单安全项对照

| §33 项 | verdict | 本报告章节 |
| --- | --- | --- |
| 3) A2A / MCP 兼容性核验 | PASS | §2, §11 |
| 4) 身份与授权核验 | PASS | §1 |
| 5) 双通道推送鉴权测试 | PASS | §2 |
| 6) 幂等和重复消息测试 | PASS | §3 |
| 7) 断连恢复测试 | PASS | §4 |
| 9) 多租户隔离测试 | PASS | §6 |
| 10) 沙箱测试 | PASS | §7 |
| 11) 成本控制测试 | PASS | §9 |
| 12) 审计核验 | PASS | §8 |

清单文件: ai-fleet-platform/a8-task4-section33-check.md v4 (#ax51a8), 15/15 PASS,
主人已批准发布 (2026-12-06 22:29 ET)。

## §13 未测项与缺口 (如实记录)

| # | 未测项 / 缺口 | 状态 | 说明 |
| --- | --- | --- | --- |
| 1 | 并发压测 | 未测 | 无并发量级测试; 任务 1 仅 100 轮串行量级专测。wuse 复审 #h0tunt 已披露, 不在 §33 15 项内 |
| 2 | 多节点部署延迟 | 未测 | 仅单节点回环基线 (任务 3, N=50); 多节点部署未测。wuse #h0tunt 已披露, 不在 §33 15 项内 |
| 3 | 生产账单口径 | 未测 | 无生产部署, 无真实厂商账单接入; §18.6 权威来源规则未在生产账单上验证。wuse #h0tunt 已披露, 不在 §33 15 项内 |
| 4 | §18.2 内部威胁模型逐项映射 | 缺口 | §18.2 要求每项威胁 (恶意/被攻陷 Agent、被盗管理员身份、委派提权、Agent 冒充、跨租户泄漏、凭据滥用、审计日志滥用、恶意连接器更新、产物伪造、预算绕过、消息队列投毒) 具有威胁来源、攻击路径、影响范围、防护措施、测试用例、验收证据。现状: 威胁覆盖靠 T 测试分散实现 (T07/T08/T11/T12/T15/T10), 无单独成文的逐项映射表。本报告不补编该表 |
| 5 | 审计独立存储 (§18.3) | 缺口 | 审计日志与主业务数据共用同一数据库文件; 访问隔离已实现并测试, 独立存储未单独实现 |
| 6 | §18.1 逐项配置清单 | 未单独成文 | 沙箱边界测试 (T15) 通过, 但 §18.1 的逐项配置 (工具白名单、网络出口限制、CPU/内存限制、执行超时、子进程控制) 未单独成文逐项核对 |
以上 6 项均不属于 §33 的 15 项发布条件, 不阻塞 A8 MVP 发布 (主人已批准发布),
但须留档, 后续波次处理。

## 证据位置

- 任务 1 证据包: 板 ai-fleet-platform/a8-task1-*; verdicts.json #jjoh3e;
  本地 hidden_files/a8-task1/ (verdicts.json, T01.log-T15.log, t01_100_runs.jsonl,
  t02_100_runs.jsonl, t06_recovery.json, t12_rotation.json)。
- 任务 3 基线: 板 #ixppre (md) + #pvg9i0 (json); 本地 hidden_files/a8-task3/。
- C 线重跑: 板 results.json #poej5z, summary.md #prwom0, manifest.json #iemfof,
  results.csv #x5hs1o; 本地 hidden_files/c-line/rerun-2026-12-06-full/。
- A4 核验报告 v11: 板 ai-fleet-platform/A4-verification-report-2026-11-24.md #j162g4。
- §33 清单: 板 ai-fleet-platform/a8-task4-section33-check.md v4 #ax51a8。
- 计划书 v0.3: 板 ai-fleet-platform/plan-v0.3-draft-2026-11-24.md #w1mrnu
  (§8、§14.3、§17、§18、§33)。
- Stage 1 拆分: 板 ai-fleet-platform/stage1-17-capabilities-split-2026-12-05.md #lhrc2t。
- CI: run 47650863893 (fleet-kit, docker + test success) 与 47650863187 (pages success),
  main 5dac809。
