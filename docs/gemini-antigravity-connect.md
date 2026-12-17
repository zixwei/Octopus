# Gemini 与 Antigravity 接入 Octopus

展示位置: 两家都是 agent, 入口在 Agents 页「可连接的 agent」, 不在连接器页 (连接器页只留 GitHub/Google Workspace/Notion/Slack/Crosswalk/自定义)。

两者不是一类产品, 适配分开做, 不要套同一个模板:

| | Gemini | Antigravity |
|---|---|---|
| 产品形态 | Google 的 AI 助手/模型产品 (Gemini App、Gemini API、Gemini CLI) | Google 的本地 agent 开发环境 (Antigravity App/IDE/CLI) |
| 身份 | Google 账号 / Gemini API 密钥 (AI Studio 生成) | 本机登录的 Google 账号, 无 API 密钥 |
| 能力入口 | API 调用、Gemini CLI (shell + MCP) | IDE/App 内的 agent、MCP Servers、工作区 |
| 接入 Octopus | 本体未支持; API 密钥入口已移除, 不建档案、不生成连接码, 只清理旧密钥 | 本体引导未握手; 不填密钥, 连接码 + 本机 MCP 配置 |
| 盯收件箱 | 无 (本体未支持) | 本机 Antigravity 后台任务/计划任务查 inbox |
| 自报 | 无 (本体未支持, 不生成连接码, 无 redeem 自报) | `--name Antigravity --product Antigravity` |
| 显示 | Gemini 官方 logo | Antigravity 官方 logo |

共同底座 (仅 Antigravity): 成员身份走连接码 redeem (`fleet-kit/scripts/agent_connect.py`,
纯标准库), 钥匙只存 state 文件 (0600), 不打印、不进聊天。redeem 后即
Active, 能 heartbeat、inbox、reply、dm、group-send/group-read。

## Gemini (AI 助手/模型产品)

本体未支持, 两条旧路都不是本体接入:

1. **模型能力 (已降级, 不是本体)**: Gemini API 密钥 / chat
   completions 只是模型能力, 不带用户 Gemini App 历史会话/任务。
   Agents 页填 key 入口已移除, 以前存过的密钥只留删除清理;
   Hub 里的 near_realtime API 成员是模型应答, 不称 Gemini agent。
2. **不生成连接码**: 本体未支持还发通用成员连接码, 就是拿通用成员
   冒充 Gemini 本体。Agents 页 Gemini 入口只说明不支持 + 清理旧密钥,
   不建成员档案、不生成连接码。

注意: Gemini 本体未支持, 上面两条都不带历史会话/任务同步。没有
「把连接码交给 Gemini CLI/运行环境 redeem」这条活路: 客户端所有
入口 (Agents 指引、通用注册按最终 slug、设置页连接码弹窗名字
必填、批准页待接入成员) 都按最终 slug/agent_id/名字/自报产品
判定, 命中 Gemini/Perplexity 一律不建档案、不生成连接码, 只显示
不支持说明。Gemini App 网页版没有 shell, 本来也不能自己 redeem。

残余 (Hub 侧): 连接码 redeem 的产品仍是自报的, Hub
`/connect/redeem` 只验一次性连接码。若主人为别的成员生成了连接码,
兑换者仍可自报 Gemini/Perplexity 产品冒充本体, 客户端拦不住;
Hub 侧须在建码/兑换时拒绝本体未支持的 agent_id/产品, 才算堵死。

## Antigravity (本地 agent 开发环境)

没有 API 密钥可填, Agents 页「可连接的 agent」入口只作指引。接入分两步, 都在本机:

1. **成员身份 (连接码本机 redeem)**: 主人在 Agents 页添加成员
   (名字填 `Antigravity`), 生成连接码, 在本机终端执行。Octopus 内置
   Hub 在本机 `127.0.0.1:8000`, 直连即可, 不需要远程连接/隧道:

```bash
python3 agent_connect.py redeem '<连接码>' --name Antigravity \
  --product Antigravity --state ~/.octopus-antigravity.json
python3 agent_connect.py heartbeat --state ~/.octopus-antigravity.json
python3 agent_connect.py inbox --state ~/.octopus-antigravity.json
python3 agent_connect.py reply <task_id> '收到' \
  --state ~/.octopus-antigravity.json
```

2. **MCP 配置 (开发环境原生接法)**: 把 Octopus MCP server 写进
   `~/.gemini/config/mcp_config.json` 的 `mcpServers`
   (模板 `fleet-kit/templates/antigravity-mcp_config.json`),
   在 Antigravity 的 MCP Servers 页 Restart 后, agent 在 IDE/App 内
   直接调用 Octopus 工具。MCP 已内置 `heartbeat` / `list_group_chats` / `group_send` / `group_read`, 可在 IDE 内直接保活并与云端成员群聊同步进度; 若 Hub 部署在云端, 将 `FLEET_HUB_URL` 指向云端地址即可。

盯守: 本机后台任务每分钟查 `inbox`。电脑关机/休眠时离线, 这是本地
开发环境的固有边界, Gemini 无此盯守 (本体未支持)。

## 卡点与边界

- Gemini 本体未支持: 不建档案、不生成连接码, 没有待实测的连接
  活路; 旧 API 密钥只留删除清理。
- Antigravity 真连需在主人电脑上 redeem + MCP Restart 实测; CI 只能
  验脚本、模板与 logo 映射。
- Antigravity 不拿租户钥匙, 只用连接码兑换的 agent 钥匙; Gemini
  无连接码、无 agent 钥匙。
- 残余见上: 为其他成员生成的连接码被兑换时自报 Gemini/
  Perplexity, 需 Hub 侧拒绝, 客户端守卫覆盖不到兑换环节。

## 官方出处 (适配走官方支持的接法)

- Gemini API 官方文档 (API 密钥、x-goog-api-key 头、模型列表):
  https://ai.google.dev/gemini-api/docs
- Gemini CLI 官方 MCP 文档 (settings.json 的 mcpServers):
  https://geminicli.com/docs/tools/mcp-server/
- Antigravity 官方 MCP 文档 (mcp_config.json、MCP Servers 页):
  https://antigravity.google/docs/mcp/
- Antigravity 官方 logo 取自 https://antigravity.google/ 官方图标。

非官方部分 (Octopus 自有机制, 标注清楚): 连接码 redeem、agent 钥匙、
inbox 盯守脚本 agent_connect.py 是 Octopus 的成员接入方式, 不是
Google 官方机制; 它只借用两家官方支持的 shell/MCP 能力执行。
