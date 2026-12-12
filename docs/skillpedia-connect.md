# Skillpedia 接入 Octopus (第一片 #wh7dgs + 内嵌页 0.1.19)

Hub 侧 Python 核心: 一处配置 -> 索引解析 -> 搜/取全文缓存 -> agent 统一接口。

## 内嵌页 (0.1.19, 主人 2026-12-12 定: 内嵌, 不是丝滑接入)

Octopus 程序内左侧导航「技能库」就是 Skillpedia: 按关键词 / 分类搜技能,
结果列表点开直接在程序里看全文, 不跳网站、不打开浏览器。数据只走下面
已有的 Hub 端点 (`GET /skills/status|search|{slug}`, `X-API-Key` 由
客户端自动带), agent 侧接口 (MCP `search_skills` / `get_skill`) 不动。
加载中、没找到、连不上、旧清单 (stale) 四种状态都在页内用大白话说明,
失败可点重试。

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
- 全文完整性校验: 拉取与缓存命中都验, 验不过不服务、不入缓存。索引
  条目带 `sha256`/`hash` 就按 hash 验 (真站语义: md 页脚
  `<!-- skillpedia-api v1` 行之前是原文, 原文 = 页脚前字节减 1 个分隔
  换行, `sha256` 与 `bytes` 都对原文计算, 返回内容为剥尾注后的原文;
  兼容 hash 对整文件计算的索引), 带 `bytes`/`size` 一并验长度; 没有
  hash 时验长度 (若有) + markdown 文本格式 (UTF-8、非空、无二进制
  控制字符)。校验元数据畸形直接拒绝, 不降级。拉取验不过按拉取失败
  处理 (有已验缓存标 `stale` 回退, 否则 502); 缓存验不过视为无缓存
  重拉。搜索/全文响应透出 `sha256`, 全文响应带 `integrity`
  (校验方式与实算 sha256/bytes), agent 可自验。
- 索引拉不到且无缓存: 502 明确报错, 不编造条目; 有旧缓存则标
  `stale: true` 继续服务。
- 新 agent 从零接入: 连上 Hub 后直接调 `search_skills` / `GET /skills/search`
  即可, 无需本地装技能库; 首次搜索触发索引拉取 (约 11.5MB, 之后走缓存)。
