# Gemini 与 Antigravity 接入 Octopus

展示位置: 两家都是 agent, 入口在 Agents 页「可连接的 agent」, 不在连接器页 (连接器页只留 GitHub/Google Workspace/Notion/Slack/Crosswalk/Magpie/自定义)。

两者不是一类产品, 适配分开做, 不要套同一个模板:

| | Gemini | Antigravity |
|---|---|---|
| 产品形态 | Google 的 AI 助手/模型产品 (Gemini App、Gemini API、Gemini CLI) | Google 的本地 agent 开发环境 (Antigravity App/IDE/CLI) |
| 身份 | Google 账号 / Gemini API 密钥 (AI Studio 生成) | 本机登录的 Google 账号, 无 API 密钥 |
| 能力入口 | API 调用、Gemini CLI (shell + MCP) | IDE/App 内的 agent、MCP Servers、工作区 |
| 接入 Octopus | Agents 页入口指引里填 API 密钥校验; 成员身份靠连接码 redeem | 不填密钥; 成员身份靠连接码在本机 redeem + MCP 配置 |
| 盯收件箱 | Gemini CLI/运行环境定时查 inbox | 本机 Antigravity 后台任务/计划任务查 inbox |
| 自报 | `--name Gemini --product Gemini` | `--name Antigravity --product Antigravity` |
| 显示 | Gemini 官方 logo | Antigravity 官方 logo |

共同底座: 成员身份都走连接码 redeem (`fleet-kit/scripts/agent_connect.py`,
纯标准库), 钥匙只存 state 文件 (0600), 不打印、不进聊天。redeem 后即
Active, 能 heartbeat、inbox、reply、dm、group-send/group-read。

## Gemini (AI 助手/模型产品)

两种接入, 互不替代:

1. **模型能力接入 (Agents 页入口)**: Octopus Agents 页「可连接的 agent」Gemini 入口指引里填 Gemini
   API 密钥, 向 Google 官方接口校验后只存本机安全存储, 不发给 Hub。
   这是给 Octopus 用 Gemini 模型能力, 不是成员身份。
2. **成员身份接入 (连接码)**: 主人在 Agents 页添加成员 (名字填
   `Gemini`), 生成连接码 (15 分钟, 名字必须填, 空名会被防冒充拦 409),
   交给 Gemini CLI/运行环境执行:

```bash
python3 agent_connect.py redeem '<连接码>' --name Gemini --product Gemini \
  --state ~/.octopus-gemini.json
python3 agent_connect.py heartbeat --state ~/.octopus-gemini.json
python3 agent_connect.py inbox --state ~/.octopus-gemini.json
python3 agent_connect.py reply <task_id> '收到' --state ~/.octopus-gemini.json
```

盯守: Gemini CLI/运行环境每分钟查 `inbox`, 有新任务处理并 `reply`。
Hub 地址在连接码里 (远程连接的隧道/云地址); 地址变了重新生成带名
连接码再 redeem。

可选 MCP: Gemini CLI 把 Octopus MCP server 写进 `~/.gemini/settings.json`
的 `mcpServers` (模板 `fleet-kit/templates/gemini-settings.json`),
环境变量只放 agent 钥匙。MCP 已内置 `heartbeat` / `list_group_chats` / `group_send` / `group_read` 工具, 并自动兼容云端 Hub 系统代理 (本机仍直连)。

注意: Gemini API 密钥与 Octopus 连接码是两回事, 不要混填;
Gemini App 网页版没有 shell, 不能自己 redeem, 成员接入走 Gemini CLI
或能跑脚本的运行环境。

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
开发环境的固有边界, 与 Gemini 的运行环境盯守不同。

## 卡点与边界

- Gemini 成员真连需 Gemini CLI/运行环境拿到连接码实测; 网页版做不到。
- Antigravity 真连需在主人电脑上 redeem + MCP Restart 实测; CI 只能
  验脚本、模板与 logo 映射。
- 两家都不拿租户钥匙; 只用各自连接码兑换的 agent 钥匙。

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
