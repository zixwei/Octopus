# Skillpedia 接入 Octopus (第一片, #wh7dgs)

Hub 侧 Python 核心: 一处配置 -> 索引解析 -> 搜/取全文缓存 -> agent 统一接口。
UI 后置, 本片不改 Flutter。

## 配置 (一处)

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `AI_FLEET_SKILLPEDIA_INDEX_URL` | `https://zixwei.github.io/Skillpedia/api/index.json` | Skillpedia 静态 agent API 索引 (schema `skillpedia-index/1`) |
| `AI_FLEET_SKILLPEDIA_CACHE_DIR` | Hub 数据库同目录下 `skillpedia-cache/` | 索引与全文的本地文件缓存 |
| `AI_FLEET_SKILLPEDIA_TTL_SECONDS` | `3600` | 缓存新鲜期; 过期刷新, 刷新失败用旧缓存并标 `stale` |

## Agent 接口

全部要 `X-API-Key` (agent key 或租户 key 均可):

| 端点 | 说明 |
|---|---|
| `GET /skills/status` | 索引条目数、生成时间、是否旧缓存 |
| `GET /skills/search?q=&category=&limit=` | 关键词搜名称/描述/分类/标签, 返回条目与链接 |
| `GET /skills/{slug}` | 取该技能 SKILL.md 全文 (缓存) |

MCP 工具: `search_skills(query, category, limit)`、`get_skill(slug)`
(fleet-kit/mcp_server.py, 走同一组 Hub 端点)。

## 边界

- 只读文本: 技能内容是社区资料, Hub 不执行其中任何内容, 返回带索引的
  notice 提醒核对后再用。
- 全文地址只允许与索引同源, 索引里指向站外的 md 一律拒绝 (防 SSRF)。
- 索引拉不到且无缓存: 502 明确报错, 不编造条目; 有旧缓存则标
  `stale: true` 继续服务。
- 新 agent 从零接入: 连上 Hub 后直接调 `search_skills` / `GET /skills/search`
  即可, 无需本地装技能库; 首次搜索触发索引拉取 (约 11.5MB, 之后走缓存)。
