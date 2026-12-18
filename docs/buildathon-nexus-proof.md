# Buildathon Nexus 证明 v2 (2026-12-18, #b9f7g0)

Nexus 真跑已成立, 不是待办。本文件记录真实调用证据、接入点与复现方法。
凭据不进本文件、不进仓库、不进帖子; key 只经环境/密钥库注入运行时。

## 真实调用留证 (auto 路由)

请求一律 `model: "auto"`, 由 Nexus 自动挑服务模型; 下表是响应报告的
实际服务模型, 不是我们写死的模型 id。

| # | 时间 (ET) | 请求模型 | Nexus 实际服务模型 | 结果 | 留证 |
| --- | --- | --- | --- | --- | --- |
| 1 | 2026-12-15 00:42:59 | `auto` | `glm-5p3-flash` | HTTP 200, 1658 ms | 审计 seq 1906; 证明 sha `09145316…`; 证据夹 `buildathon/b9f7g0-10/` |
| 2 | 2026-12-17 | `auto` | `deepseek-v4p1-flash-1214-ultrafast` | 1875 ms (记录调用) | demo 审计轨迹第二条记录调用 |
| 3 | 2026-12-18 08:41:28 | `auto` | `deepseek-v4p1-flash-1214-ultrafast` | HTTP 200, 1799 ms | 响应 sha256 `cdc0ffbb…a04a93a`; 本文件 v2 更新时实调 |

三条都是真实调用: 第 1 条在 demo 审计页可见 (seq 1906), 第 2 条与
提交说明的 recorded-calls 口径一致, 第 3 条为本文件更新当天的复跑。
未记录的调用不宣称; 截图原件 (注册/用量页) 存主人设备证据夹,
不进仓库, 提交时按赛事要求上传 (UNKNOWN: 截图本体不在仓内, 以主人
设备实物为准)。

## 为什么 Nexus 是核心, 不是配角

Octopus 解决跨厂商 agent 的协作与共享上下文; agent 干活时的模型推理
(分类、二读复核、变体生成) 跑在 Nexus auto 路由上。发 `auto`、由
Nexus 按调用挑服务模型, 舰队不写死任何一家模型 id, 不依赖单一
供应商始终可用。没有这层共享推理, Octopus 只剩消息总线,
agent 无处思考 — demo 里审计轨迹的模型调用全部经 Nexus 完成,
这正是提交说明 "How Nexus was used" 的 recorded path 口径。

## 接入点 (已入仓, 非计划)

- `fleet-kit/app/nexus_proof.py`: env 配置位 (`AI_FLEET_NEXUS_*`, 默认关),
  `nexus_status()` 只报开关/配置/证明状态 (不含 key 与地址),
  `run_minimal_call()` 真调一次并产出证明记录 (响应只留哈希);
  `validate_registration()` 只收白名单字段 (时间/host/状态码/延迟/
  服务模型/哈希), key 与响应原文一律拒绝存储。
- `fleet-kit/scripts/nexus_proof.py`: 一键复跑脚本 (见下)。
- Hub 接口: `GET /nexus/status` (证明状态, 无密钥)、
  `POST /nexus/proof` (已连接 agent 登记证明记录)。
- 审计页 `fleet-kit/app/audit_page.py`: Nexus 证明状态与任务链、
  尝试、成本三档同页展示, demo 镜头直接引用。

## 复现 (一次最小调用)

```bash
cd fleet-kit
AI_FLEET_NEXUS_ENABLED=1 \
AI_FLEET_NEXUS_BASE_URL=https://api.fireworks.ai/inference/v1 \
AI_FLEET_NEXUS_CALL_PATH=/chat/completions \
AI_FLEET_NEXUS_MODEL=auto \
AI_FLEET_NEXUS_API_KEY=<密钥库取, 不落盘> \
AI_FLEET_NEXUS_PROOF_PATH=<仓库外路径>/nexus-proof.json \
python3 scripts/nexus_proof.py
```

脚本发一次最小请求 (messages ping + max_tokens 8), 证明日志只含
时间、host、状态码、延迟、请求/服务模型与响应哈希。退出码
0 = 2xx 跑通; 1 = 已调用但非 2xx (日志照写); 2 = 未配置
(打印剩余步骤, 不写日志)。

## demo 引用方式

- demo 视频: 审计页镜头展示 seq 1906 记录调用与 Nexus 证明状态,
  口播只讲 recorded calls 口径 (两条 demo 记录调用 + 服务模型),
  不展示任何凭据, 不宣称未记录的调用。
- 提交材料: 引用本文件与审计页; 数字逐项对上表, 不外推。

## 状态沿革

- 2026-12-14: 接入点入仓, coupon 未到, 本文件为待办口径 (v1)。
- 2026-12-15: Nexus 真跑成立 (上表 #1), PR #198 合入; 注册接口
  #213 合入, 真机 Hub 升级后盯守自动登记。
- 2026-12-18: 本文件更新 v2, 补 #2/#3 留证与核心定位说明;
  README 同步补 Nexus 核心接入段。
