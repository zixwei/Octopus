# OAuth 转 Hub 盘点/切换/回滚计划 (P3 #b3lnso)

旧 secret 真轮换/重置属 R-01: 本文件只写计划, 不执行; 执行时另请
主人批准. 旧令牌失效与否分别实测, 不假设.

## 盘点面 (扫描规则见 fleet-kit/app/secret_scan.py)
| 面 | 现状 | 处置 |
|---|---|---|
| 安装包 oauth_config.json | Notion secret 曾随包注入 | 新包停注入 (workflow 已改), 扫描钉断言 |
| CI 产物/更新资产/缓存下载 | 同上历史包 | 旧包视为已暴露, 窗口后重置旧 secret (R-01) |
| GitHub Secrets | NOTION_OAUTH_CLIENT_SECRET 仍在 | Hub env 改用 OCTOPUS_OAUTH_NOTION_CLIENT_SECRET; 旧条目窗口后删 (R-01) |
| 日志 | 回调 query 曾可能入日志 | Hub 回调不记 code/token/state; 反代日志对 /oauth/*/callback 脱敏 query |
| 文档 | docs/notion-oauth.md 描述随包分发 | 切换完成后更新为 Hub 流程 |
| Google 段 | 桌面 PKCE + secret 随包 | Arena 判定可接受; Hub google 段同查 PKCE S256 |

## 切换顺序
1. Hub 上线本 PR 端点, env 配 OCTOPUS_OAUTH_NOTION_CLIENT_ID /
   CLIENT_SECRET / REDIRECT_URI 与 OCTOPUS_OAUTH_MASTER_KEYS.
2. 新包停注入 Notion secret (本 PR), 粘贴令牌备路 (只读, 24h) 兜底.
3. 公告粘贴备路与重新绑定路径; 观察绑定/刷新成功率.
4. 72h 单 secret 切换窗口: 窗口内失败可回滚到窗口内有效旧 secret;
   窗口外旧 secret 不可回滚 (oauth_hub.rollback_allowed 钉).
5. 窗口后重置/删除旧 secret 并分别实测旧令牌失效 (R-01 另批).

## 回滚
- 窗口内: Hub env 切回旧 secret, 绑定表不动 (envelope 与 provider
  secret 无关), 已绑 token 继续可用.
- 窗口外: 不回滚旧 secret; 走重新授权 + 粘贴备路.
- 本 PR 代码回滚: 端点下线不影响既有 secret_vault/连接器路径;
  oauth_* 表保留不删 (tombstone 不回滚, G1).
