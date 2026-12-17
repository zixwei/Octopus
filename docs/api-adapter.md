# API 适配器 + 身份喂入 + 网页类攒批日询 (实时通讯第 4 步, 0.1.68)

合入序: #172 账本+ACK -> #173 长轮询+唤醒分级 -> #174 成本账三档 -> 本 PR。
前三步解决"消息送得到、叫得醒、账算得清"; 这一步解决"叫不醒的成员怎么办":
身份住 Hub, 执行的身体可以换。

## 响应等级三档 (Agents 页可见可设)

| 档 | 值 | 谁 | 怎么执行 |
|---|---|---|---|
| 实时 | `realtime` | 有自己进程的成员 | 推送/长轮询唤醒 (第 2 步); 适配器调用直接拒绝, 不冒充 |
| 准实时 | `near_realtime` | API 模型成员 (含 OpenAI API) | Hub 直调 OpenAI 兼容 API, 身份包喂入, 同步出结果; 不是 ChatGPT 产品 plugin, 也不是 Codex 产品 runner; 同理不是 Gemini/Manus/Cue 等任何 agent 本体, 命名不得冒充本体 |
| 日询 | `daily` | 网页类成员 (网页 GPT/Gemini 等) | 人工兜底: 消息攒批摘要, 到点/手动一次性领取, 逐条回填结果; 不是官方适配, 不是 agent 本体 |

等级存在 Hub `agent_adapters.response_tier`, `GET /agents` 每行带
`response_tier` + `response_tier_label`, Agents 页成员行显示"响应: 实时/准实时/日询",
编辑成员弹窗可改 (PATCH /agents/{id} 的 `response_tier`, 只改等级不洗身份字段)。
没配过适配器的成员默认实时档, 如实标注。

## 身份住 Hub

每个成员一份身份资料存 Hub, 主人可查可编, 成员只能读自己的:

- 记忆摘要 `memory_summary`、能力表 `capabilities` (静态, 主人维护, 成员不能自报)、
  权限边界 `permissions`、任务上下文 `task_context`、身份说明 `instructions`;
- 执行时组装身份包: 名字/产品/职责 + 上面五项 + 本次任务 (标题/正文/调用方上下文)
  + 记忆 (共享层 active + 自己私人层 + 本任务临时层; 别人的私人层、未确认的共享层不进包)。

接口: `GET /agents/{id}/hub-identity` (身份行 + 身份包预览),
`PUT /agents/{id}/adapter` (主人写), `GET /capabilities` (全员能力表 + 等级)。
CLI: `agent_connect.py identity`。

## API 适配器 (准实时档)

`POST /agents/{id}/invoke` (主人调, 因为花主人的钱):

1. 组装身份包作 system prompt, Hub 直调 `{base_url}/chat/completions`
   (OpenAI 兼容), 以该成员身份执行;
2. 密钥走密钥库 (授权给该成员的 `secret_name`) 或环境配置 (`key_source=env`
   + `env_var` 变量名, 只认 `OCTOPUS_AGENT_KEY_` 前缀的专用变量, Hub 自身
   变量读不到); `base_url` 不能指向内网/本机地址 (本机模型用 localhost);
   配置里只存引用, 密钥值不落表、不回显、不进日志/报错;
   未配置 (缺模型/接口地址/密钥) 时运行记录明说"未配置…不冒充这个成员执行",
   服务商一次都不调;
3. 结果回账本: 运行记录 `adapter_runs` + 任务账本事件
   `adapter_started` / `adapter_completed` / `adapter_failed` (带 run_id);
4. 成本记 `hub_measured` 实数 (第 3 步三档): token 用服务商返回的 usage,
   金额 = token x 主人配的单价 (`price_in/out_cents_per_1k`); 没配单价只记
   token 实数、金额 0 并注明, 不编价格;
5. 预算封顶超限停: 适配器 `budget_cap_cents` (对 Hub 实测累计) 和第 3 步
   额度档案 (实测+自报累计) 任一到顶, 调用前就停, 不先花再说。

### 事件自动唤醒 (准实时档)

当 `near_realtime` 成员已启用、配置完整且密钥就绪时, Hub 在收到以下事件后会自动在后台线程触发 `invoke_agent` 并把模型回复写回对应任务/群聊时间线 (可通过 `AI_FLEET_ADAPTER_AUTO_WAKE=0` 关闭):

- `POST /tasks` 给该成员派发新任务 (不含 `notice` 级别或自发任务);
- `POST /group-chats/{chat_id}/messages` 在群聊中 `@` 该成员或广播到该成员 (不含自发消息或 `notice` 级别)。
- 同一 `(tenant, agent, task)` 并发去重, 避免重复调用或循环唤醒。

## 网页类攒批日询 (日询档, 人工兜底)

网页会话没有进程可叫醒, 就不假装实时, 也不称官方适配。ChatGPT/Codex
产品路径见 chatgpt-codex-connect.md:

- `invoke` 到日询档只攒批 (`status=batched`), 账本记 `adapter_batched`;
- `GET /agents/{id}/digest`: 攒批摘要 (条数/每条首行/run_id) + 身份包 +
  `due` (是否已到 `daily_batch_time`, UTC); CLI `digest`;
- `POST /agents/{id}/digest/collect`: 一次性领取 (batched -> delivered,
  CAS 只领一次, 再领为空); 到点后手动或成员领取都走这条 (无自动领取机制); CLI `digest-collect`;
- 贴进网页会话处理完, `POST /adapter/runs/{run_id}/result` 逐条回填,
  账本记 `adapter_completed (via=daily_batch)`; CLI `adapter-result`。

## 边界

- 真机 UNKNOWN: 本 PR 只在本地测试里用假服务商验证; 真实服务商调用、
  网页会话粘贴流程待主人真机验。
- 能力表是静态主人维护, 不做探活验证 (外部成员进来后再说)。
