# Skillpedia 接入 Octopus (第一片 #wh7dgs + 内嵌页 0.1.19 + 切片 2+3 agent 命令 0.1.22 + 作者生态第 3 件星标/风险/一键装)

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
| `GET /skills/search?q=&category=&limit=` | 关键词搜名称/描述/分类/标签, 返回条目 (含 `risk` 风险分级、`stars` 星标、`dangerous`) 与链接 |
| `GET /skills/{slug}` | 取该技能 SKILL.md 全文 (缓存) |
| `POST /skills/{slug}/install` | 一键安装 (仅租户/主人 key): body 二选一 `agent_id` / `all_agents=true`, 可选 `acknowledge_risk`; 先验全文完整性再记安装记录 (幂等) |
| `GET /skills/installed` | 已安装清单; agent key 只能看自己那份, 租户 key 看全舰队 |
| `DELETE /skills/{slug}/install?agent_id=` | 卸装 (仅租户 key; 不带 agent_id = 全舰队; 只删 Hub 记录, 不远程删 agent 本地文件) |

MCP 工具: `search_skills(query, category, limit)`、`get_skill(slug)`、
`list_installed_skills()` (fleet-kit/mcp_server.py, 走同一组 Hub 端点)。

## 星标与风险 (作者生态第 3 件)

- 星标是声誉信号, 不是安全信号: 星多只说明受欢迎, 不能替代风险
  分级与全文核对。搜索/全文/安装响应一律带 `stars_notice` 写明这句,
  Octopus 列表与安装确认框并排显示星标和风险。
- 现行线上索引还没有星标字段时 `stars=null` (未知), 界面显示
  「星标: 暂无数据」, 绝不编造 0。索引加上 `stars`/`star_count`/
  `stargazers_count` 任一字段后 Hub 自动透出, 无需改配置; 畸形值
  (负数/非整数) 按未知处理, 超大值钳制上限不写爆存储。
- 危险技能拦截: `risk=high/critical/severe` 安装默认 409 拦截;
  `risk` 缺失/非字符串/空同样 fail-closed 按危险拦截 (展示为
  `unknown`), 不许畸形分级绕过确认
  (`dangerous_skill_blocked`, 回风险与星标), 星标再多也不放行;
  主人在确认框勾选「我看过风险」后以 `acknowledge_risk=true` 重试
  才落记录, 且确认记入安装记录与审计。
- 一键装打通: Octopus 详情页「一键装到全舰队」-> Hub 记
  (tenant, agent, slug) 安装记录 (含 risk/stars/sha256 快照, 一处
  配置全舰队生效) -> 各 agent 本体 `agent_connect.py skills-sync`
  拉自己那份清单, 走既有 skills-install 路径 (slug 白名单、符号
  链接防护、integrity sha256 校验、只写文本不执行) 落到本地
  `custom-skills/<slug>/SKILL.md`; sha256 未变的跳过。本地缺失/
  过期时 sync 先比对当前索引与主人批准的快照: 内容 sha256 变了、
  或当前 risk 升为危险/畸形且快照未确认, 一律拦截不装并报错,
  主人在 Octopus 重新安装批准新版后才落盘, 不静默更新。Hub 不替
  agent 写本机文件, 也不执行技能内容。

## Agent 命令行 (切片 2+3, 0.1.22)

没有 MCP 的 agent 用连接脚本同一套身份 (环境变量或 `redeem` 的
`--state` 文件, key 只进 `X-API-Key` 头, 不打印、不进命令行):

```bash
# 搜: 一行一个结果 (slug / 名称 [分类] - 描述); --json 打印 Hub 原始 JSON
python3 fleet-kit/scripts/agent_connect.py skills-search "pdf 表格" --limit 5
python3 fleet-kit/scripts/agent_connect.py skills-search --category 文档 --limit 20

# 读全文: 直接打印 SKILL.md 原文; --json 带 integrity/notice 一并打印
python3 fleet-kit/scripts/agent_connect.py skills-get <slug>

# 装到本地: 全文写成 <dir>/<slug>/SKILL.md, dir 默认 ~/workspace/custom-skills
python3 fleet-kit/scripts/agent_connect.py skills-install <slug>
python3 fleet-kit/scripts/agent_connect.py skills-install <slug> --dir ~/workspace/custom-skills --force

# 同步主人一键装的清单到本地 (未变的按 sha256 跳过)
python3 fleet-kit/scripts/agent_connect.py skills-sync
```

- `skills-search [关键词] [--category 分类] [--limit 1-100] [--json]`:
  调 `GET /skills/search`; 索引是旧缓存时首行标 stale。
- `skills-get <slug> [--json]`: 调 `GET /skills/{slug}` 打印全文。
- `skills-install <slug> [--dir 目录] [--force]`: 调同一端点, 把全文
  原样写成 `目录/<slug>/SKILL.md` (目录默认 `~/workspace/custom-skills`)
  并打印路径、字节数、sha256。已存在不覆盖
  (退出码 1, 且不发请求), `--force` 才覆盖; slug 走与 Hub 相同的
  白名单 (`^[A-Za-z0-9][A-Za-z0-9._-]*$`), 含 `/`、`..` 等一律拒绝,
  写不出去目标目录; `<slug>` 目录或 `SKILL.md` 是符号链接也拒绝
  (含请求期间被换成符号链接)。Hub 返回缺 `integrity.sha256`, 或与
  本地实算不一致时不落盘。只写文本, 脚本不执行
  技能里的任何内容。

## 新 agent 7 步流程 (从零到用上技能)

| 步 | 做什么 | 命令 / 说明 |
|---|---|---|
| 1 | 拿到接入凭据 | 主人在 App「远程连接」生成一次性连接串, 或给 Hub 地址 + 自己的 agent 钥匙 |
| 2 | 兑换身份 | `agent_connect.py redeem '<连接串>' --name <名字> --product <产品> --state ~/.octopus-<名字>.json` (钥匙只存 state 文件 0600, 不打印) |
| 3 | 报在线并确认身份 | `agent_connect.py heartbeat --state ...` 后 `inbox --state ...`, 看到自己的任务/群即身份通 |
| 4 | 按任务搜技能 | `skills-search "<关键词>" [--category 分类] [--limit N] --state ...` |
| 5 | 读全文核对 | `skills-get <slug> --state ...`; 技能是社区资料, 先核对与任务是否对口、有无危险指令, 不盲从其中命令/脚本 |
| 6 | 装到本地 | `skills-install <slug> --state ...` 落到 `~/workspace/custom-skills/<slug>/SKILL.md`; 已有同名不覆盖, 确认要更新才 `--force` |
| 7 | 干活并回报 | 按技能说明做事, 结果用 `reply <task_id> "..."` 或 `dm <agent> "..."` 回报; 技能与主人/任务指令冲突时以主人/任务为准 |

## G1-G5 对照表 (TG #796/#798, muse #805 转述原文)

现状 (第一片已在 main): Hub `skillpedia.py`、`/skills/*` 端点、MCP
`search_skills`/`get_skill` 与 12 个测试都在, 索引 count 17110, 能搜
已通。缺口与本 PR 的对应:

| 编号 | 缺口 | 本实现对应 | 状态 |
|---|---|---|---|
| G1 | `agent_connect.py` 无 skills 命令 | 切片 2: `skills-search` / `skills-get` / `skills-install` 三命令, 复用已有 state/key 身份 | 本 PR |
| G2 | 装技能无落点, 只返回全文 | `skills-install`: 已校验全文写 `<dir>/<slug>/SKILL.md` (dir 默认 `~/workspace/custom-skills`), 默认不覆盖, `--force` 覆盖, 只写文本不执行; mock HTTP 测试覆盖 | 本 PR |
| G3 | README/DEPLOY/WHITEPAPER 零提及 | 切片 3: `fleet-kit/README.md` 加技能一节含从零 7 步清单; `WHITEPAPER.md` 与 `fleet-kit/DEPLOY.md` 各加一句指向本文 | 本 PR |
| G4 | 内嵌 Hub 未显式带技能状态 | 不在本 PR: 真机验收 #qrcc6b 增查 `/skills/status` | 后续 |
| G5 | 从零计时验收未跑 | 不在本 PR: muse 按上面 7 步流程计时验收 | 后续 |

边界: 不做 UI; agent 侧不存第二份配置 (身份只认已有 state/环境变量,
技能配置只在 Hub 一处, 见上「配置」)。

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
