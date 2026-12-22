# 05 · MCP 门面

## 为什么要 MCP

MCP 是「Agent → 工具」的垂直插座。各家宿主（Cursor、Claude Code、Codex…）已经会连 MCP Server。  
Fleet Kit 不发明新宿主协议，只把 Hub 的 HTTP 收成一组工具，让「会 MCP 的程序」变成协作参与方。

## 进程模型

每个 MCP 配置启动 **一个** `mcp_server.py` 子进程，环境变量决定身份：

| 变量 | 含义 |
| --- | --- |
| `FLEET_HUB_URL` | Hub 根地址，如 `http://127.0.0.1:8765` |
| `FLEET_AGENT_API_KEY` | 本宿主的 Agent Key：所有工具都用它 |
| `FLEET_AGENT_ID` | 默认 `sender_agent_id` |

编排方与执行方应使用 **两份** MCP 配置（两套 Agent Key），见 `fleet-kit/mcp-host.example.json`。**不要**把租户管理员 Key（`FLEET_API_KEY`）放进宿主配置；注册/审批/挂起 Agent 故意不做成工具。

Windows 安装包内嵌同一份门面：command 填 `<安装目录>\hub\python\python.exe`、args 填 `<安装目录>\hub\fleet-kit\mcp_server.py` 即可，不需要仓库 checkout 与本机 Python（载荷构建见 `flutter-app/windows/build_hub_payload.ps1`，CI smoke 做 initialize/tools/list/tools/call 握手）。黑板、交接快照、教室简报、runner 注册、profile 只在 Hub 远程 `/mcp` 面上，本地门面没有对应 agent-key HTTP 路由。

## 工具 ↔ HTTP

| MCP 工具 | Hub |
| --- | --- |
| `create_task(agent_id, title, body, client_idempotency_key)` | `POST /tasks`：异步派发（§7.3，#k0v13z）。返回即表示派发已被接受、状态 `submitted`，**不得等待终态**；`body` 与任务同一事务落库；超时重试复用同一个 `client_idempotency_key` 会拿回原任务（`stored=false`），重新派发用新键。调用方记为创建者，之后可取消 |
| `post_message(task_id, event_type, payload_json, …, idempotency_key, correlation_id, trace_id)` | `POST /tasks/{id}/messages`；超时重试时复用同一个 `idempotency_key`，不会产生第二条消息；回复时 `correlation_id` 填被回复的 `message_id`；`trace_id` 留空即沿用任务的 |
| `get_task(task_id)` | `GET /tasks/{id}` |
| `list_messages(task_id)` | `GET /tasks/{id}/messages` |
| `receipt(task_id, message_id)` | `POST .../receipt`（必须 Agent Key） |
| `set_status(task_id, status)` | `POST /tasks/{id}/status`（执行方推进；创建方只能取消；`409` = 被别人抢先改了） |
| `get_events(since, tasks, limit)` | `GET /events?since=&tasks=&limit=` 单次补查（默认 100、上限 500）；返回 `{events, latest_seq, has_more, resync}`，调用方自存 `latest_seq` 作下次 `since`。工具内不循环、不等待、不订阅 |
| `search_skills` / `get_skill` / `list_installed_skills` | Skillpedia 只读搜/取/已装列表 |
| `heartbeat` | `POST /agents/{id}/heartbeat` 单次心跳 + 待投递 |
| `list_group_chats` / `group_send` / `group_read` | 群聊列表/发（@mention）/读时间线 |
| `list_agents` | `GET /agents`：派单前查真实 agent_id 与状态 |
| `list_deliveries(status, limit)` | `GET /deliveries/mine`：自己的收件投递 |
| `list_approvals(status, limit)` | `GET /approvals`：只读查 CONFIRM 审批状态，批准本身不做成工具 |

返回值是 JSON 字符串：`{ok, status, data|error}`，便于宿主展示。

## Resource 与 Prompt

除工具外，MCP facade 还提供 1 个 Resource 与 1 个 Prompt。它们都是只读辅助，不是工具；注册、审批、暂停 agent 仍有意不暴露。

### Resource：`task://{task_id}`

- 处理函数：`get_task_resource(task_id)`
- 行为：使用 agent key 调用 `GET /tasks/{task_id}`，把任务以 JSON 字符串返回，形状与 `get_task` 工具相同。
- 只读，不修改任何状态。

### Prompt：`task-brief`

- 处理函数：`task_brief(task_id)`
- 行为：返回一段静态指令字符串，不调用 Hub 本身：

- 即（#k0v13z）：先单次调用 `get_events`（从上次的 `latest_seq` 起，`tasks={task_id}`）取自上次以来的事件，只在需要时再单次 `get_task` / `list_messages`，然后汇报状态、最新一条消息与下一步；不等待、不轮询。

### 身份

Resource 与 Prompt 使用与工具相同的 agent-key 身份（`FLEET_AGENT_API_KEY`）。实现代码见 `fleet-kit/mcp_server.py`：

```python
@mcp.resource("task://{task_id}")
def get_task_resource(task_id: str) -> str:
    """Read a task as a resource."""
    with _client() as c:
        r = c.get(f"/tasks/{task_id}", headers=_headers())
    return json.dumps(_json(r), ensure_ascii=False)

@mcp.prompt(name="task-brief")
def task_brief(task_id: str) -> str:
    """Brief on one task: status, latest message, next step."""
    ...  # 见 fleet-kit/mcp_server.py: 先 get_events 单次补查, 再按需单次 get_task / list_messages
```

## 门面不做的事

- 不在本地再存一份任务状态（无状态）  
- 不解析「消息里写我是 admin」  
- 不实现 A2A JSON-RPC  
- 不推送、不等待：派发后立即返回；宿主在下一轮调用一次 `get_events` 拿回结果（单次补查，不是轮询）。没有也不会有 `wait_for_completion` 一类阻塞工具
