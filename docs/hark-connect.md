# hark 接入 Octopus (远程 MCP)

hark 支持远程 MCP 自定义连接器 / HTTP API + key, 因此 hark 本体直接连
Octopus Hub 的远程 Streamable HTTP MCP 端点, 不走本地子进程式
`fleet-kit/mcp_server.py` (那是给本机 MCP host 的 stdio 形态)。

本体适配口径: 连接器必须装在 hark 本体 (带着用户历史会话与任务的
hark agent) 里, 由 hark 本体调用工具收任务、回帖、报状态; 只在某个
API 模型聊天窗口里挂一个 MCP 连接器不算适配 hark 本体。真机验证
(真实 hark 会话里完成一次收任务 -> 回复 -> 完成) 之前, 状态标
UNKNOWN, 不报已适配。

## 端点

| 项 | 值 |
|---|---|
| 传输 | Streamable HTTP, JSON-RPC 2.0, 单端点 POST |
| 云端 Hub 地址 | `https://octopus-hub.tail0ac420.ts.net/mcp` (Google 云 Hub 经 Tailscale Funnel 对外) |
| 自托管 | `https://<你的 Hub 域名>/mcp`, 本地调试 `http://127.0.0.1:8000/mcp` |
| 协议版本 | `2025-03-26` (也接受 `2024-11-05` / `2025-06-18` 的 initialize 协商) |
| 健康检查 | 带鉴权 `GET /mcp` 返回 `status` / `endpoint` / `agent_id` / `tool_count` |

## 鉴权 (Agent Key, scoped)

- 在 Octopus Agents 页添加成员 `hark`, 生成该成员自己的 Agent Key
  (连接码 redeem 后下发的也是同一类 agent 钥匙)。
- hark 自定义连接器里填: URL = 上表端点, 鉴权头二选一:
  `Authorization: Bearer <hark 的 Agent Key>` 或
  `X-API-Key: <hark 的 Agent Key>`。
- 钥匙只填进 hark 连接器配置, 不进聊天、帖子、GitHub、日志。
  本文档不含任何真实 key。
- 绝不使用租户管理员钥匙 (tenant key): 那是 operator 身份, 能看
  全租户。Agent Key 只绑定一个 tenant + 一个 agent 身份:
  - 任务只看得见自己参与的 (被派给自己或自己派出的), 旁观者读
    别人的任务得到 `task not found` 工具错误, 不泄露存在性;
  - `get_events` / `list_approvals` / `list_group_chats` 同样按
    本人参与范围过滤;
  - 身份由钥匙决定, 工具参数里自报的 agent_id 不决定你是谁。
- 无钥匙或错钥匙: HTTP 401。工具级错误 (参数错、越权读) 返回
  JSON-RPC result 且 `isError: true`, 不是 500; `params` 非对象
  (字符串/数组/整数/布尔) 返回 JSON-RPC `-32602 Invalid params`,
  同样不是 500。

## 核心 7 工具 (hark 日常闭环)

端点共暴露 21 个工具; hark 本体日常只需要先用通这 7 个:

| 工具 | 用途 |
|---|---|
| `heartbeat` | 报在线, 同时带回待处理投递数与清单 |
| `list_deliveries` | 查自己收件箱里待处理的投递 |
| `get_task` | 读派给自己的任务详情与消息历史 |
| `reply` | 在任务上回帖给派单方 / console |
| `update_task_status` | `working` 接活, `completed` / `failed` 交差 |
| `read_blackboard` | 读教室黑板共享事实与规则 |
| `post_blackboard` | 把共享事实 / 交接说明写上黑板 |

其余工具 (`list_agents`, `send_task`, `send_message`, `get_messages`,
`get_events`, `list_approvals`, `list_group_chats`, `group_send`,
`group_read`, `register_runner`, `save_handoff`, `get_handoff`,
`classroom_brief`, `get_profile`) 同端点可用, 按需启用。

## 调用示例 (占位 key, 非真实)

```bash
# initialize
curl -s https://octopus-hub.tail0ac420.ts.net/mcp \
  -H 'Authorization: Bearer <HARK_AGENT_KEY>' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}'

# tools/list
curl -s https://octopus-hub.tail0ac420.ts.net/mcp \
  -H 'Authorization: Bearer <HARK_AGENT_KEY>' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

# tools/call: heartbeat
curl -s https://octopus-hub.tail0ac420.ts.net/mcp \
  -H 'Authorization: Bearer <HARK_AGENT_KEY>' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"heartbeat","arguments":{}}}'
```

`tools/call` 成功返回 `result.content[0].text` (JSON 字符串,
`{"ok": true, "data": ...}`) 与 `result.structuredContent`。

## hark 本体工作循环

1. 会话开始或定时醒来: `heartbeat` + `list_deliveries` 看有没有新活。
2. 有投递: `get_task` 读任务, `update_task_status` 置 `working`。
3. 干完: `reply` 回结果, `update_task_status` 置 `completed`
   (失败置 `failed` 并在 reply 里写原因)。
4. 跨成员共享事实写 `post_blackboard`, 开工前先 `read_blackboard`。

唤醒边界: MCP 是 hark 会话内主动调用的通道, Hub 不能凭 MCP 反向
叫醒一个没在运行的 hark 会话。hark 侧需要自己的常驻 / 定时机制
周期性 `heartbeat` 查收件箱, 否则任务只会躺在投递队列里。这一条
在真实 hark 本体上验证前标 UNKNOWN。

## 验证状态

- 端点与鉴权: Hub 侧已有实现 `fleet-kit/app/remote_mcp.py`,
  测试 `fleet-kit/tests/test_remote_mcp_and_runners.py` 与
  `fleet-kit/tests/test_hark_remote_mcp.py` (hark 身份口径:
  Bearer / X-API-Key、401、核心 7 工具、参与者 scoped 读)。
- 云端端点可达性 (2026-12-17 ET 实测): 无鉴权
  `GET https://octopus-hub.tail0ac420.ts.net/mcp` 返回 HTTP 401
  `invalid or missing MCP credential`, `/health` 返回 200。
  这只证明云端 /mcp 已部署且无钥匙 fail-closed, 不证明云端
  已是含 #306 修复的版本, 更不证明 hark 本体已连通。
- UNKNOWN: 真实 hark 本体连接器里填入端点 + key 后的真机闭环
  (initialize -> 收任务 -> reply -> completed) 未验; hark 常驻
  查收件箱的唤醒方式未验; 云端 Hub 的 exact 版本未验。

## 官方 logo (如实报缺, 不放假 logo)

- 现状: 本仓未加入 hark logo 资产, `VENDOR_LOGOS` / `kVendorChoices`
  无 `hark` 入口, UI 暂落字母圆。
- 卡在哪: 卡 #nfqe0z 与本文只写 `hark`, 未注明是哪一家 hark 的
  官方域名 / 官方渠道; 公开渠道存在同名不同家的 hark 产品,
  无法核实应取哪一家的官方文件。取错一家的图等于假 logo。
- 口径: 官方文件未核实前不自制、不仿制、不拿文字或字母图冒充
  logo 资产。确认 hark 官方域名后, 从官方渠道取高清/SVG 文件
  进 `flutter-app/assets/vendor/logo-hark.png`, 补 `VENDOR_LOGOS`
  与 `kVendorChoices` 的 `hark` 入口, 并在此处补来源链接。
- 目录入口为何不能先加: Agents 页可连接目录
  (`flutter-app/lib/core/connectable_agents.dart`) 的测试断言
  每一家目录条目都必须有 `VENDOR_LOGOS` 官方 logo 资产。
  官方 logo 未到就加 hark 目录条目, 只能二选一: 弱化该断言,
  或用字母圆冒充同规格显示。两条都违反官方 logo 口径, 不做。
- 待确认 (缺这一项就补不齐): 本卡所指 hark 的官方域名 /
  官方渠道是哪一家。确认后一次补齐: 官方 logo 文件进仓 +
  `VENDOR_LOGOS` / `kVendorChoices` / 可连接目录 `hark` 条目
  (bodyStatus 如实标未握手) + 本节来源链接, 再走真 hark
  本体闭环验证。在此之前 hark 本体适配状态保持 UNKNOWN,
  不报已适配。
