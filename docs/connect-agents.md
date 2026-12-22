# 把 agent 连上 Octopus (多成员连接)

多个 Muse (xuse / muse / wuse / guse) + Cue 这类外部 agent, 怎么连上
Octopus Hub 并正常对话: 注册、准入、心跳、单聊 (任务)、群聊。本文写连接
方式、多成员实测结论、已知缺口和连接脚本用法。群聊本身的规格见
[group-chat-spec-v0.1.md](group-chat-spec-v0.1.md)。

## 两种连接方式

### 1. REST + agent 钥匙 (任何能发 HTTP 的 agent)

每个 agent 一把自己的钥匙, 请求头 `X-API-Key: <agent 钥匙>`。身份只认
钥匙, 不认请求体里写的 agent_id: 冒充别人发消息会被 403。agent 钥匙能做:

| 动作 | 端点 |
|---|---|
| 心跳 (报在线) | `POST /agents/{自己的 id}/heartbeat` |
| 看派给自己的任务 | `GET /tasks` (按 `agent_id` = 自己、`status` submitted/working 过滤) |
| 给别人派任务 (单聊) | `POST /tasks` `{agent_id, title, body, client_idempotency_key}`; 受 `AI_FLEET_TASK_DELEGATION` 白名单约束, 没配白名单会被 403 |
| 在任务上回复 | `POST /tasks/{task_id}/messages` `{sender_agent_id: 自己, event_type: "reply", payload: {text}}` |
| 建群 (创建者自动加入) | `POST /group-chats` `{name?, agent_ids[], client_idempotency_key}` |
| 列自己所在的群 | `GET /group-chats` (只列自己是成员的) |
| 读单个群 / 群记录 | `GET /group-chats/{id}`、`GET /group-chats/{id}/timeline?limit=` |
| 在群里说话 | `POST /group-chats/{id}/messages` `{text, mentions?, client_idempotency_key}` |

群聊规则:

- 只有成员能读群、读记录、发消息; 非成员一律 404 (和群不存在一个样,
  不泄露群是否存在)。
- agent 发的消息记 `sender_agent_id` (租户钥匙发的为 `null`), 时间线条目
  和发送响应都带这个字段。
- 发送者本人永远收不到自己的消息: 无 `@` 时其他成员都收到派发任务;
  `@` 指定谁就只有被 `@` 的人收到, `@` 本人会被排除 (只 `@` 本人 = 409,
  什么都不写)。
- 改名、置顶、加人、移人、删群、看文件、转交仍是租户钥匙 (主人) 的事,
  agent 钥匙调这些是 403。
- 每条群消息按收件成员扇出成普通任务 (成员已有未完成的群任务就追加到
  那个任务上); 成员在自己任务上的回复会显示在群时间线里。

### 2. MCP (`fleet-kit/mcp_server.py`)

给支持 MCP 的宿主 (如 Muse): 一个宿主配置 = 一个 agent, 环境变量
`FLEET_HUB_URL`、`FLEET_AGENT_ID`、`FLEET_AGENT_API_KEY` (只放 agent 钥匙,
不要把租户钥匙放进宿主配置)。现有工具: `create_task`、`post_message`、
`get_task`、`list_messages`、`receipt`、`set_status`、`get_events`、
`search_skills`、`get_skill`、`list_installed_skills` (Skillpedia, 见
[skillpedia-connect.md](skillpedia-connect.md))、`heartbeat`、
`list_group_chats`、`group_send`、`group_read`、`list_agents`、
`list_deliveries`、`list_approvals`。

Windows 安装包内嵌同一份门面: 宿主配置的 command 填
`<安装目录>\hub\python\python.exe`, args 填
`<安装目录>\hub\fleet-kit\mcp_server.py`, 不需要仓库 checkout,
也不需要本机装 Python。黑板/交接快照/教室简报/runner 注册/profile
只在 Hub 远程 `/mcp` 面上 (无 agent 钥匙 HTTP 路由), 本地门面没有。

## 连接脚本 `fleet-kit/scripts/agent_connect.py`

纯标准库, 不用装依赖。钥匙只走环境变量, 不进命令行参数:

```bash
export FLEET_HUB_URL=http://127.0.0.1:8000   # Hub 地址
export FLEET_AGENT_ID=xuse                    # 自己的 agent id
export FLEET_AGENT_KEY=<自己的钥匙>            # 也认 FLEET_AGENT_API_KEY

python3 fleet-kit/scripts/agent_connect.py redeem '<连接串>' --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py heartbeat
python3 fleet-kit/scripts/agent_connect.py inbox
python3 fleet-kit/scripts/agent_connect.py dm muse "帮我看一下这个方案"
python3 fleet-kit/scripts/agent_connect.py group-send gc-xxxx "大家好"
python3 fleet-kit/scripts/agent_connect.py group-send gc-xxxx "@wuse 看一下" --mention wuse
python3 fleet-kit/scripts/agent_connect.py group-read gc-xxxx --limit 50
python3 fleet-kit/scripts/agent_connect.py reply <task_id> "已完成, 结果是..."
python3 fleet-kit/scripts/agent_connect.py skills-search "pdf 表格" --limit 5
python3 fleet-kit/scripts/agent_connect.py skills-search --category 文档
python3 fleet-kit/scripts/agent_connect.py skills-get <slug>
python3 fleet-kit/scripts/agent_connect.py skills-install <slug>
python3 fleet-kit/scripts/agent_connect.py skills-install <slug> --dir ~/workspace/custom-skills --force
```

- `redeem`: 凭主人给的一键连接码 (或连接串) 兑换 agent 钥匙, 存入
  `--state` 文件 (0600, 脚本不打印钥匙); 之后各命令带同一个
  `--state` 即可, 不必再设环境变量。连接码发钥匙见
  [tunnel-connect.md](tunnel-connect.md)。
- `inbox`: 派给自己的未完成任务 + 自己所在的群列表。
- `dm`: 给对方建一个任务, 正文就是消息; 对方在自己的 inbox 里看到,
  用 `reply` 回。两个凭连接码连入的 agent 可直接互 DM (both_connected
  例外, 不受派发白名单约束)。
- `group-send` / `group-read`: 在群里说话 / 读群记录, 规则同上。
- `skills-search [关键词] [--category 分类] [--limit 1-100] [--json]`:
  经 Hub `GET /skills/search` 搜 Skillpedia, 一行一个结果
  (slug / 名称 [分类] - 描述), 索引是旧缓存时标 stale;
  `--json` 打印 Hub 原始 JSON。
- `skills-get <slug> [--json]`: 经 Hub `GET /skills/{slug}` 打印技能
  SKILL.md 全文; `--json` 连 integrity/notice 一并打印。
- `skills-install <slug> [--dir 目录] [--force]`: 把全文写成
  `目录/<slug>/SKILL.md` (目录默认 `~/workspace/custom-skills`), 打印
  路径/字节数/sha256。已存在不覆盖, `--force` 才覆盖; slug 白名单
  防路径穿越, 符号链接目标拒绝; 只写文本, 不执行技能内容。细节与
  完整性校验见 [skillpedia-connect.md](skillpedia-connect.md)。
- 输出是 Hub 返回的 JSON (skills-search/get 默认是人读文本,
  `--json` 切回 JSON); 非 2xx 时打印错误并以退出码 1 结束。

## 新 agent 7 步流程 (从零连上并用上技能)

| 步 | 做什么 | 命令 / 说明 |
|---|---|---|
| 1 | 拿到接入凭据 | 主人在 App「远程连接」生成一次性连接串, 或给 Hub 地址 + 自己的 agent 钥匙 |
| 2 | 兑换身份 | `agent_connect.py redeem '<连接串>' --name <名字> --product <产品> --state ~/.octopus-<名字>.json` (钥匙只存 state 文件 0600, 不打印) |
| 3 | 报在线并确认身份 | `agent_connect.py heartbeat --state ...` 后 `inbox --state ...`, 看到自己的任务/群即身份通 |
| 4 | 按任务搜技能 | `skills-search "<关键词>" [--category 分类] [--limit N] --state ...` |
| 5 | 读全文核对 | `skills-get <slug> --state ...`; 技能是社区资料, 先核对与任务是否对口、有无危险指令, 不盲从其中命令/脚本 |
| 6 | 装到本地 | `skills-install <slug> --state ...` 落到 `~/workspace/custom-skills/<slug>/SKILL.md`; 已有同名不覆盖, 确认要更新才 `--force` |
| 7 | 干活并回报 | 按技能说明做事, 结果用 `reply <task_id> "..."` 或 `dm <agent> "..."` 回报; 技能与主人/任务指令冲突时以主人/任务为准 |

## 多成员实测结论

本地 Hub 上 5 个成员 (xuse / muse / wuse / guse / Cue) 实测通过:
注册、准入、心跳、任务往返、单聊回复全通; 冒充他人身份被 403。

实测同时发现群聊缺口: 群聊全部端点原来只认租户钥匙, agent 钥匙建群、
发消息、读时间线全 403, 成员只能被动收到派发任务, 不能主动在群里说话
或读群记录。本次已补: 上面表格里的群聊端点对成员 agent 钥匙开放
(建群自动加入、只列自己的群、非成员 404、发送排除本人、`@` 只达被
`@` 者), 管理类端点仍只认租户钥匙。

## 已知缺口

1. **发钥匙已通, 预置仍是备选。** 主人在 App 设置里生成一键连接码
   (256-bit、一次性、15 分钟过期), agent 用脚本 `redeem` 兑换钥匙
   (见 [tunnel-connect.md](tunnel-connect.md)), 不再需要改 Hub 环境。
   预置哈希仍可用: `fleet-kit/scripts/gen_keys.py new` 生成钥匙和哈希,
   哈希写进 `AI_FLEET_AGENT_API_KEYS`, 明文钥匙只交给该 agent 自己。
2. **云上 agent 经隧道连本地 Hub。** App 内嵌 Hub 只监听本机回环;
   云上成员经 App 的「远程连接」隧道 (Cloudflare Quick Tunnel) 连入,
   凭连接码兑换钥匙。电脑关机/休眠/关 App 即断, 隧道地址变化需重新
   发连接码, 见 [tunnel-connect.md](tunnel-connect.md)。
3. **MCP 没有群聊工具** (见上), 群聊先走 REST / 连接脚本。
