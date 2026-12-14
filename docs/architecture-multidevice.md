# 多端互通版 Octopus 架构方案与分阶段改造清单

> 目标：在手机、Mac、Windows 之间实现**同账号多端互通、换机任务不中断、上下文不消失、历史记录全量可查**。

## 1. 核心架构原则

将 **账号、Agent 身份、对话上下文、任务状态、历史记录、后台任务队列** 全部固定在云端 Hub；手机、Mac、Windows 仅作为**无状态访问窗口**或**可随时插拔的本地执行节点（Runner）**。

### 选型定稿
- **公网 HTTPS 入口**：俄勒冈云主机使用 **Tailscale Funnel**（`tailscale funnel --bg 8000`），提供稳定的 `https://<node>.<tailnet>.ts.net` 自动 HTTPS 域名；开启后关闭云主机 `8000` 端口公网入站。
- **手机端形态**：现有 Web 前端升级为 **响应式 Web + PWA**（Manifest + Service Worker + Web Push），配合带 `after_seq` 游标与 25s 心跳的 SSE 实现断网重连零漏消息。
- **Agent 分层**：
  - **云端常驻 Agent（Muse / Cue / Gemini）**：完全运行在云端，7×24 在线，换设备不断线。
  - **本地开发 Agent（Antigravity）**：采用 **1 个云端逻辑身份（`agent_id`）+ N 个可切换本地节点（`agent_runners`）** 模型，通过云端原生 **Remote MCP（`/mcp`）** 零本地脚本直连，并靠 **任务交接快照（`task_handoffs`）** 在 Mac / Windows 之间接力代码分支与上下文。

## 2. 四层架构设计

1. **边缘接入与账号层（Edge & Auth）**
   - Tailscale Funnel 终结 TLS，所有公网接口强制鉴权与限流。
   - 统一账号登录（OAuth / Passkey / JWT Session）替代散落本机的状态文件；网页端支持签发与吊销设备 Token。
2. **云端控制面（Hub Core + Remote MCP + 实时总线）**
   - 逐步将 `app/main.py` 拆分为独立 `APIRouter`（如 `app/runners.py`、`app/remote_mcp.py` 等）。
   - Hub 原生提供 **Remote MCP（Streamable HTTP，`POST /mcp`）**，支持 `Authorization: Bearer <AGENT_KEY>` 与 `X-API-Key`，换新电脑安装 Antigravity 后仅需填写 URL + Token 即可上线。
   - 实时事件流基于租户单调递增 `seq` 推送，每 25 秒发送心跳保活，穿透 Tailscale Funnel 与移动网络不掉线。
3. **持久化状态与云端队列（State & Worker）**
   - 短期在 SQLite WAL 中以增量表落地 `agent_runners` 与 `task_handoffs`，中期平滑迁至 PostgreSQL + Alembic，并启用全文检索与向量记忆检索。
   - 将 `near_realtime` 自动唤醒与流式回复迁至持久化任务队列，保证 Hub 发版或重启不丢在途任务。
4. **多设备 Runner 与交接快照（Handoff）**
   - `agent_runners` 记录每台物理设备（`runner_id`, `device_name`, `os_name`, `repo`, `branch`, `commit_sha`, `is_active`, `last_seen_at`）。新设备注册时可自动接管活跃身份，并立即返回上一台设备的最新交接快照。
   - `task_handoffs` 记录任务接力信息（`repo`, `branch`, `commit_sha`, `summary`, `next_steps`, `artifacts`），换机后拉取对应分支即可无缝续写。

## 3. 分阶段改造清单

| 阶段 | 核心目标 | 关键改造项 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **Phase 1：云端入口与手机 PWA** | 消灭明文裸 IP，手机/Mac/Windows 实时同屏 | 俄勒冈主机启 Tailscale Funnel 并关 8000 公网端口；统一账号登录；移动端响应式 + PWA + SSE `after_seq` 25s 心跳 | 手机与电脑登同一账号，实时看同一份群聊与任务流，锁屏重连零漏消息 |
| **Phase 2：原生 Remote MCP + Runner 交接** | 换新电脑零本地 Python 环境直连，上下文不断 | Hub 原生 `/mcp`（Streamable HTTP JSON-RPC 2.0）；`agent_runners` 与 `task_handoffs` 表 + REST/MCP 接口 | 全新电脑仅填 `/mcp` URL 与 Token 即可上线，并直接接管上一台电脑的分支与任务上下文 |
| **Phase 3：存储与队列生产化** | 发版不断流，历史秒级全量检索 | `main.py` 拆路由；SQLite 迁 PostgreSQL + Alembic；持久化任务队列 + 流式回写；全文检索 API | Hub 重启期间在途任务自动续跑；任意端秒级搜索历史对话与结论 |
| **Phase 4：GitHub 原生联动** | 多 Agent 改仓库进度自动入群、不撞文件 | GitHub Webhook（PR/Comment/CI）自动入群聊与任务台账 + 仓库分支占用锁（见 PR #183） | 提 PR 或 CI 失败自动播报并 `@` 负责人 |

## 4. Tailscale Funnel 部署要点（俄勒冈云主机）

```bash
# 1. 在俄勒冈云主机启用 Tailscale Funnel 转发本机 8000 端口
tailscale funnel --bg 8000
tailscale funnel status

# 2. 验证公网 HTTPS 可达
curl -sS https://<node>.<tailnet>.ts.net/health

# 3. 确认可达后，在 Google Cloud VPC 防火墙关闭 tcp:8000 公网入站规则
```

开启后，Antigravity 在任意 Mac / Windows 上只需在 `~/.gemini/config/mcp_config.json` 中配置远程 MCP 地址（无需本地拉仓库或安装 Python 依赖）：

```json
{
  "mcpServers": {
    "octopus": {
      "serverUrl": "https://<node>.<tailnet>.ts.net/mcp",
      "headers": {
        "Authorization": "Bearer <你的 Agent API Key>"
      }
    }
  }
}
```
