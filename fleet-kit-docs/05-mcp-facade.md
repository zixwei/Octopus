# 05 · MCP 门面

## 为什么要 MCP

MCP 是「Agent → 工具」的垂直插座。各家宿主（Cursor、Claude Code、Codex…）已经会连 MCP Server。  
Fleet Kit 不发明新宿主协议，只把 Hub 的 HTTP 收成六个工具，让「会 MCP 的程序」变成协作参与方。

## 进程模型

每个 MCP 配置启动 **一个** `mcp_server.py` 子进程，环境变量决定身份：

| 变量 | 含义 |
| --- | --- |
| `FLEET_HUB_URL` | Hub 根地址，如 `http://127.0.0.1:8765` |
| `FLEET_AGENT_API_KEY` | 本宿主的 Agent Key：所有工具都用它 |
| `FLEET_AGENT_ID` | 默认 `sender_agent_id` |

编排方与执行方应使用 **两份** MCP 配置（两套 Agent Key），见 `fleet-kit/mcp-host.example.json`。**不要**把租户管理员 Key（`FLEET_API_KEY`）放进宿主配置；注册/审批/挂起 Agent 故意不做成工具。

## 工具 ↔ HTTP

| MCP 工具 | Hub |
| --- | --- |
| `create_task(agent_id, title)` | `POST /tasks`（调用方记为创建者，之后可取消） |
| `post_message(task_id, event_type, payload_json, …, idempotency_key, correlation_id, trace_id)` | `POST /tasks/{id}/messages`；超时重试时复用同一个 `idempotency_key`，不会产生第二条消息；回复时 `correlation_id` 填被回复的 `message_id`；`trace_id` 留空即沿用任务的 |
| `get_task(task_id)` | `GET /tasks/{id}` |
| `list_messages(task_id)` | `GET /tasks/{id}/messages` |
| `receipt(task_id, message_id)` | `POST .../receipt`（必须 Agent Key） |
| `set_status(task_id, status)` | `POST /tasks/{id}/status`（执行方推进；创建方只能取消；`409` = 被别人抢先改了） |

返回值是 JSON 字符串：`{ok, status, data|error}`，便于宿主展示。

## Resource 与 Prompt

除 6 个工具外，MCP facade 还提供 1 个 Resource 与 1 个 Prompt。它们都是只读辅助，不是工具；注册、审批、暂停 agent 仍有意不暴露。

### Resource：`task://{task_id}`

- 处理函数：`get_task_resource(task_id)`
- 行为：使用 agent key 调用 `GET /tasks/{task_id}`，把任务以 JSON 字符串返回，形状与 `get_task` 工具相同。
- 只读，不修改任何状态。

### Prompt：`task-brief`

- 处理函数：`task_brief(task_id)`
- 行为：返回一段静态指令字符串，不调用 Hub 本身：

> "Brief on task {task_id}: call get_task and list_messages for task {task_id}, then report its status, its latest message, and the next step."

- 即：先调用 `get_task` 与 `list_messages` 读取该任务，再汇报它的状态、最新一条消息与下一步。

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
    return (
        f"Brief on task {task_id}: call get_task and list_messages for "
        f"task {task_id}, then report its status, its latest message, "
        "and the next step."
    )
```

## 门面不做的事

- 不在本地再存一份任务状态（无状态）  
- 不解析「消息里写我是 admin」  
- 不实现 A2A JSON-RPC  
- 不推送；宿主必须再调 `list_messages` / `get_task` 才能看见更新
