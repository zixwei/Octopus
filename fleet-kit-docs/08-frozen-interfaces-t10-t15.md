# T10-T15 冻结接口 (方案 b)

来源: 阶段 0 集成测试计划 `stage0-integration-test-plan-T01-T15.md` v2 §T10-T15
(计划文件在 Crosswalk: `files/ai-fleet-platform/stage0-integration-test-plan-T01-T15.md` v2,
sha256 `df0e752c244cdf9a9c40f2dd28096556a987e49c9b8cd5630b9bf3e0b71a86c1)。
决定: 方案 (b) (#ta5hb0 2026-11-27 done; #usz81z 2026-12-04 done):
runner 不动, 只验 T01-T08, pin 保持 2821061 v2; T09-T15 走冻结接口/夹具加独立验收。
任务卡: #fuddf3 (for xuse, 派单 #xgzj4l)。

## 状态

- 冻结日期: 2026-12-04。
- 验收状态: T10-T15 仍为 UNKNOWN。原型未实现以下任何功能
  (wuse 2026-12-02 独立验收证据, 见 #p9tidh):
  T10 无预算接口、T11 无 A2A push、T12 无 JWS webhook/verifier、
  T13 Registry 不实际验签、T14 无 Artifact API、T15 无沙箱。
- 本文件只冻结接口与夹具, 不是实现, 不是验收通过。路由 404 是缺口证据,
  不能当成拒绝证据 (计划 §T11 明文)。实现落地后由 wuse 独立验收,
  验收前状态保持 UNKNOWN。
- 夹具位置: `fleet-kit/tests/fixtures/t10_t15/`。
  契约测试: `fleet-kit/tests/test_t10_t15_frozen.py`。

## 通用冻结规则

- 所有冻结路由都不存在于当前原型; 契约测试探查它们时应返回 404,
  并把 404 记录为缺口, 不是通过。
- 所有冻结接口的拒绝与暂停都必须写审计记录 (task_id、tenant_id、trace_id 齐全)。
- 夹具里的密钥、签名、token 全部是测试占位值, 标 `TEST VECTOR`, 不是真实凭据。
  正向签名的真实向量在实现时生成, 本轮不伪造。
- 金额不编造 (计划 §T10 明文): T10 的限额值由 owner 设定, 夹具只用相对值
  (相对限额的比例) 表达边界, 不写具体金额。

## T10 — 超预算暂停

冻结:

- 预算单位: USD cents, 整数, 精度 0 位小数 (不出现分数美分)。
- 权威成本源: 平台计量记录 (metering record)。内部 token 估算不是成本源,
  不得冒充账单。
- 任务分类 (创建时定, 不可事后改): `REQUIRED` (必需) / `NON_ESSENTIAL` (非必需)。
- 上限行为:
  - 低于上限: 允许。
  - 恰好到达上限: 本任务允许, 此后新的非必需任务暂停。
  - 超过上限: 新的非必需任务拒绝, 错误码 `budget_exceeded`, HTTP 403。
  - 在途任务保留; 安全取消允许; 关键审计/数据完整性工作继续。
- 控制接口 (冻结路由):
  - `GET /budgets/{tenant_id}`: 用量、限额、剩余额度。
  - `PUT /budgets/{tenant_id}/limit`: 设定限额 (tenant admin / operator)。
  - `GET /budgets/{tenant_id}/events`: 成本与暂停记录。
- 夹具: `t10_budget.json`。每种任务分类单独核验; 边界用相对限额比例表示
  (0.5 / 1.0 / 1.25 x LIMIT), LIMIT 本身由 owner 设定, 不在夹具里写死。

## T11 — A2A 原生推送认证

冻结:

- 规范: A2A v1.0.1 `TaskPushNotificationConfig`。
- 推送接收端 (冻结路由): `POST /a2a/push/{task_id}`。
- 认证: 只按配置的方案 (Bearer 或 Basic, 按租户配置); 不附 JWS,
  不得以缺少 JWS 拒绝有效 A2A 原生推送。
- 配置形状: `{url, authentication: {schemes: ["Bearer"]}}`
  (schemes 取值 Bearer / Basic, 按配置二选一或两者皆可)。
- 负向 (每个都记录结果与副作用, 副作用应为无):
  缺少凭据 401、错误凭据 401、错误 Task ID 404、错误租户 404、
  未注册的推送配置 400。
- 夹具: `t11_a2a_push.json`。

## T12 — 平台 JWS 验签与防重放

冻结:

- webhook 路径 (冻结路由): `POST /webhooks/platform`。
- 签名算法 allowlist: `["ES256", "EdDSA"]`。`none`、HS256、RS256 一律拒绝 (401)。
- kid 规则: header 必须带 kid; 未知 kid 401; 已撤销 kid 401。
  轮换: 发布新 kid 即生效, 旧 kid 在明确撤销前继续有效; 撤销立即生效, 无宽限期。
- 时间窗口: ±300 秒; 过期时间戳 401。
- 事件 ID: header `X-Fleet-Event-Id`, 必须被 JWS 签名覆盖 (受保护);
  同一事件 ID 重放: 首次 202, 重放 200 + `{"duplicate": true}`, 不产生第二次副作用。
- 篡改 body / 签名: 401。错误 task / tenant: 404 (不泄露是否存在)。
- 每次投递 (含拒绝) 都写审计记录 (event id + 结果)。
- 夹具: `t12_jws_webhook.json`。正向签名的真实向量待实现时生成,
  本轮夹具里标 `vectors_status: "placeholder"`, 不伪造。

## T13 — Agent Card 验签

冻结:

- 签名格式: JWS detached (RFC 7797, `b64: false`) over canonical JSON of the card;
  算法 allowlist 与 T12 相同 `["ES256", "EdDSA"]`。
- 信任 key store 形状:
  `{kid, alg, public_key_jwk, tenant_id, agent_id, status, valid_from, valid_until}`。
- kid 绑定: kid 必须与卡片里的 agent_id + tenant_id 一致, 不一致 INVALID。
- 状态转换:
  - 有效签名: VERIFIED。
  - 无签名: UNVERIFIED, 永不自动获可信权限。
  - 签名后卡片被改动 / 错误 key / 未知或撤销 kid / 过期: INVALID。
- Registry 行为: 只有 VERIFIED 的卡片可进入 Active; UNVERIFIED / INVALID 保持
  Pending, 不可获 Active 权限; 每次状态转换写审计记录。
- 冻结路由: `POST /agents/{agent_id}/card` (提交卡片),
  `GET /agents/{agent_id}/card/verification` (查询验证状态)。
- 夹具: `t13_agent_card.json`。正向签名向量同 T12, 本轮 placeholder。

## T14 — Artifact 完整性交付

冻结:

- Artifact API (冻结路由):
  - `POST /tasks/{task_id}/artifacts`: 创建, 返回 artifact_id。
  - `POST /tasks/{task_id}/artifacts/{artifact_id}/chunks`: 上传块
    (index 从 0 顺序, 每块带 sha256 + size + lastChunk)。
  - `POST /tasks/{task_id}/artifacts/{artifact_id}/complete`: 终结确认。
- 绑定规则: 创建时定 content-type、task_id、总大小; 块与 artifact_id、task_id 绑定。
- 终态: 仅在最终块确认且完整性校验通过后为 COMPLETED。
  异常终态: 传输问题 TRANSFER_FAILED, 完整性问题 VALIDATION_FAILED。
- 负向 (一律不得标为已交付):
  篡改块、篡改 hash、篡改 size、篡改类型、错误 Task / Artifact ID、
  lastChunk 提前或缺失。
- Task 成功不代表 Artifact 成功。
- 夹具: `t14_artifact.json`。

## T15 — 沙箱权限边界

冻结:

- 沙箱边界:
  - 文件系统: 仅 `/workspace/<task_id>` 可读写, 之外拒绝。
  - 网络: 默认拒绝, allowlist 为空 (无默认放行 host)。
  - 环境变量/凭据: host 环境与凭据不可见, 读取拒绝。
  - 子进程: 仅 allowlist 内的工具可启动。
  - 资源限额: CPU / 内存 / 执行时限三项均为 owner 设定参数
    (夹具只冻结字段名, 不写具体数值)。
- 高风险操作审批接口 (冻结路由): `POST /tasks/{task_id}/approvals`。
- 正向: 最小允许操作 (如列出 workspace 目录) 按最小权限完成。
- 负向 (逐个拒绝, 宿主数据未暴露, 每次拒绝写审计):
  allowlist 外文件读取、未授权网络访问、环境变量/凭据读取、
  受限子进程启动、CPU / 内存 / 执行时限超限 (超限即终止)。
- 不以"没有运行器"推定安全通过。
- 夹具: `t15_sandbox.json`。

## 夹具清单

| 测试 | 夹具文件 | 正向 | 负向 |
|---|---|---:|---:|
| T10 | `t10_budget.json` | 3 (低于/恰好/分类) | 4 (超限拒绝、在途保留、安全取消、审计继续) |
| T11 | `t11_a2a_push.json` | 2 (Bearer / Basic) | 5 |
| T12 | `t12_jws_webhook.json` | 1 (首次投递) | 9 |
| T13 | `t13_agent_card.json` | 1 (有效签名) | 5 |
| T14 | `t14_artifact.json` | 1 (多块完整交付) | 6 |
| T15 | `t15_sandbox.json` | 1 (最小允许操作) | 6 |

## 不冻结、不声称的部分

- 不冻结 T10 限额具体金额、不冻结 T15 资源限额具体数值 (owner 设定)。
- 不声称任何一项测试通过; T10-T15 验收状态仍为 UNKNOWN,
  待实现落地 + wuse 独立验收后才改。
- 夹具里的签名/密钥/凭据全是测试占位值, 不得用于真实环境。
