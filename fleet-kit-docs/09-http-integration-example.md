# 09 · HTTP 集成示例 (quickstart)

## 它证明了什么

本示例用 7 步跑通一条最小的 HTTP 集成路径：先检查 Hub 健康状态，再用租户 key 注册并审批 orchestrator 与 worker 两个 agent，接着用租户 key 创建一个指派给 worker 的任务，由 orchestrator 发一条 `task.assign` 消息，worker 回执该消息，然后 worker 把任务状态先后改为 `working` 与 `completed`，最后由租户读回任务并确认其状态为 `completed`。全部通过后打印 `QUICKSTART PASS` 并以 0 退出。

## 前置条件

- Python 3.12。
- 不需要模型 key。
- 需要一个正在运行的 Hub。

## 启动一个用于示例的 Hub

在 `fleet-kit/` 目录下执行：

```bash
eval "$(python3 scripts/gen_keys.py demo --shell)"
AI_FLEET_DB="sqlite:////tmp/quickstart.db" python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8766
```

注意：数据库 URL 需要四个斜杠。配置会去掉 `sqlite:///` 前缀，因此写三个斜杠会变成相对路径；不要使用三个斜杠。

## 运行示例

密钥已由上面的 `eval` 导出，直接运行：

```bash
FLEET_HUB_URL=http://127.0.0.1:8766 python3 examples/http_quickstart.py
```

预期最后一行：

```text
QUICKSTART PASS
```

## 每一步证明了什么

| 步骤 | 证明内容 |
| --- | --- |
| 注册 / 审批 agent | 注册与审批需要租户 key（`FLEET_API_KEY`）；agent key 只有在注册并审批后才生效，审批前返回 401 是预期行为，不是 bug |
| 创建任务 | 用租户 key 创建任务可以避开委托白名单；用 agent key 创建任务需要委托白名单，新开发者一般尚未配置 |
| 发消息 | orchestrator 的 agent key（`FLEET_AGENT_A_KEY`）可以向 worker 发送 `task.assign` 消息 |
| 回执 | 回执需要接收方的 agent key（`FLEET_AGENT_B_KEY`），而不是租户 key |
| 改状态 | 只有被指派者（assignee）可以把任务改为 `working` / `completed`；创建方 agent (orchestrator) 不能改（403，只能取消）；租户 key 可以改（tenant/operator 恒可） |
| 读回任务 | 租户 key 可以读回任务并确认其最终状态为 `completed` |

## 相关文档

- [03-message-flow.md](03-message-flow.md)
- [04-identity-tenancy.md](04-identity-tenancy.md)
- [05-mcp-facade.md](05-mcp-facade.md)
- [fleet-kit/DEPLOY.md](../fleet-kit/DEPLOY.md)
