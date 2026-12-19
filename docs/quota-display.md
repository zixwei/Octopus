# 成员官方额度/重置显示 (卡4 #m3anys)

思路来源: ldjx7/multi-agent-account-manager「叠号」(Apache-2.0) 仅机制
借鉴 (额度/重置紧凑显示), 本仓为独立重写, 不搬其代码, 不用其
逆向协议/cookie 导入/代理轮换读额度。

## 数据通路 (唯一)

显示层只读 #303 的 `GET /dispatch/quota` snapshots[] (官方/授权接口
同步结果, 字段 agent_id/account_ref/provider/source/status/degraded/
error/remaining_ratio/last_remaining_ratio/remaining/limit/unit/
reset_at/observed_at/age_hours)。本卡不重复实现 quota_sync 数据层,
不调用任何 provider, 不嗅探不逆向。#303 合入前的 Hub 无此接口,
客户端拉取失败保持无显示, 不显假未知行。

## 显示口径

- 每账号一行紧凑显示: 百分比条 + 剩余/上限+单位 + 重置倒计时 +
  状态 + 来源; 多账号逐行, 不合并、不求和、无合并额度/自动切号入口。
- 只有 fresh/exhausted 显示数字; stale/degraded/unknown 显示未知
  不显数字 (stale 另显数据年龄), last_remaining_ratio 不渲染。
- 字段逐个判缺: 缺失/不可解析显示未知, 不估算不编数, 不用 ratio
  反推绝对数。
- degraded=true、error 非空、remaining>limit、ratio 与
  remaining/limit 差 >0.01、exhausted 但 remaining>0 按降级处理
  (与 #303 _view 同口径)。
- 文本字段 secret-shaped 时脱敏, 显示层永不回显凭据形状的值。

实现: `flutter-app/lib/core/quota_display.dart` (纯逻辑) +
`flutter-app/lib/widgets/quota_snapshot_row.dart`, 成员状态卡内渲染;
变体矩阵 `flutter-app/test/quota_display_test.dart` (fixture 按 #303
形状构造, 真账号 UNKNOWN)。

secret 筛查规范化层: 折叠表 `quota_fold_tables.dart` 由
`flutter-app/tool/generate_quota_fold_tables.py` 按 Unicode NFKD
全量 + HTML5 命名实体全集程序化生成 (审计 `--check` 缺口 0),
不手写子集表; 显式绑定按路径分离判据 (赋值/JSON/冒号直接拦,
系词/邻接/分段经不透明词形判定, 描述词放行)。

## 段A 官方接口核查表 (2026-12-18 ET 核, 只认官方出处)

| 成员/provider | 官方额度/重置接口 | 判定 |
|---|---|---|
| OpenAI API / ChatGPT·Codex 订阅 | API 限额头 + Admin 项目限额 API; 订阅只有 Settings>Usage 页面 | API 可查, 本体订阅未知 |
| Anthropic API / Claude 订阅 | API ratelimit 头 + Rate Limits API (Admin); 订阅只有 Usage 页面 | API 可查, 本体订阅未知 |
| Gemini API / Antigravity | 无公开剩余配额 API, 只有 AI Studio/Cloud Monitoring 与 App 内页面 | 未知 (不嗅探) |
| Grok / Grok Bot (xAI) | 只有 dashboard usage 页面与 Console, 无公开剩余配额 REST | 未知 |
| Cursor | Admin API 仅 Enterprise 查花费 (非剩余百分比) | Enterprise 可查花费, 其余未知 |
| Manus / Cue | Manus 官方 GET /v2/usage.availableCredits 字段齐全; Cue 无公开接口 | Manus 可查, Cue 未知 |
| Perplexity | 只有 Console Billing 页, 429 无剩余头 | 未知 |
| Muse (Meta) | 无公开额度/重置接口查到 | 未知 |

出处 URL 全表见 Crosswalk 帖 #mpoeoc。拿不到的一律显示未知,
不估数不编数; 真账号额度实测 UNKNOWN。
