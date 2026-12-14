# GitHub 原生联动 (P3)

Hub 直接接 GitHub 事件, 不再靠成员手动在群里播报进度。

## 配置 (环境变量)

| 变量 | 说明 |
|---|---|
| `AI_FLEET_GITHUB_WEBHOOK_SECRET` | GitHub webhook secret, 只走环境变量, 不落库不回显。未设置时入口 503 (fail-closed) |
| `AI_FLEET_GITHUB_TENANT` | 事件归属租户, 默认部署租户 |
| `AI_FLEET_GITHUB_CHAT_ID` | 事件入哪个群聊的时间线。未设置则只记台账 |
| `AI_FLEET_GITHUB_AGENT_MAP` | JSON: GitHub login -> agent_id, CI 失败找负责人的兜底 |

GitHub 仓库 Settings -> Webhooks: Payload URL `https://<hub>/webhooks/github`,
Content type `application/json`, Secret 与上表一致, 事件勾
Pull requests / Issue comments / Check runs。

## Webhook 行为

- 签名: `X-Hub-Signature-256` HMAC-SHA256 校验原始 body, 不对 401。
- 幂等: 按 `X-GitHub-Delivery` 去重, 重放回 `duplicate: true`, 不重复发群消息/台账。
- 事件: `pull_request` / `issue_comment` / `check_run` 入群聊时间线 +
  任务台账 (有关联舰队卡就记进那张卡的台账链, 否则记 `github:<repo>#<pr>` 链)。
  其他事件记为 ignored 回 202, 不让 GitHub 重试风暴。
- 普通事件是 notice 级: 只进时间线, 不派任务不唤醒任何人。
- CI 失败 (`check_run` completed + failure/timed_out/startup_failure):
  紧急群消息 @ 负责人。负责人顺序: PR 关联的 agent -> 该分支的仓库锁持有者
  -> `AI_FLEET_GITHUB_AGENT_MAP` 按 login 映射。
- PR 合入: 关联舰队卡若在待审 (in_review), 由卡上登记的复核/派单方
  (永不是执行者本人) 自动验收关闭; 不在待审只记录不强关
  (G-05/G-10: 执行者不能自己标完成, 自动化不绕门禁)。
  合入同时释放该分支的仓库锁。

## 关联 PR 与任务

```
POST /github/pr-links  {"repo": "owner/name", "pr_number": 42,
                        "fleet_task_id": "T-900", "agent_id": "xuse",
                        "branch": "feat/x"}
```

开 PR 时登记一次即可; webhook 的 PR 事件会自动刷新分支信息。

## 仓库/分支锁

```
POST /github/locks              {"repo": "owner/name", "branch": "feat/x",
                                 "paths": ["fleet-kit/app"], "note": "...",
                                 "ttl_minutes": 240}
GET  /github/locks?repo=owner/name
POST /github/locks/{id}/release
```

- agent 用自己的 key 登记 (锁在自己名下), 默认 4 小时过期, 最长 24 小时;
  同一锁重复登记是续期不叠加。
- 与其他成员的活锁同仓库、分支相同 (或任一为空) 且路径范围重叠
  (空路径 = 全仓) 时, 响应带 `conflicts` + 中文提醒。登记永不阻断,
  只提醒, 协调在群里完成。
- 只有持有者能释放自己的锁; 租户 key 可释放任意锁。
