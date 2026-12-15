# Buildathon Nexus 证明 (12-18, #b9f7g0)

12-18 里程碑「结果 + 审计页 + Nexus 证明」里 Nexus 一半的接入与留证说明。
代码侧接入点已留好 (`fleet-kit/app/nexus_proof.py` + `scripts/nexus_proof.py`),
默认关; coupon 到位后按下面三步跑通即可, 不需要改代码。凭据不进本文件、
不进仓库、不进帖子, 只走安全通道给实际操作的人。

## coupon 到后三步

1. **同邮箱注册**: 用主人本人邮箱 (与 Buildathon 报名同一邮箱) 注册 Nexus,
   保存注册成功页截图。注册是主人本人的账号动作 (R-01), agent 只备步骤与留证;
   coupon 走安全通道给操作人。
2. **最小调用**: 把 Nexus 的 base URL 与 API key 经环境/密钥库注入 Hub
   (key 只进环境变量, 不落盘不进仓库), 跑一次最小调用验证可用:

   ```bash
   cd fleet-kit
   AI_FLEET_NEXUS_ENABLED=1 \
   AI_FLEET_NEXUS_BASE_URL=https://api.fireworks.ai/inference/v1 \
   AI_FLEET_NEXUS_CALL_PATH=/chat/completions \
   AI_FLEET_NEXUS_MODEL=<GET /models 里的 Nexus Auto 模型 id> \
   AI_FLEET_NEXUS_API_KEY=<密钥库取> \
   AI_FLEET_NEXUS_PROOF_PATH=<仓库外路径>/nexus-proof.json \
   python3 scripts/nexus_proof.py
   ```

   脚本发一次最小请求 (路径/方法可用 `AI_FLEET_NEXUS_CALL_PATH` /
   `AI_FLEET_NEXUS_CALL_METHOD` 按 Nexus 文档调整; 路径以
   `/chat/completions` 结尾时自动发 OpenAI 兼容最小 chat 体
   (messages ping + max_tokens 8, 模型取 `AI_FLEET_NEXUS_MODEL`),
   证明记录含请求模型与响应报告的实际服务模型名, 不含响应原文), 把证明日志写到
   `AI_FLEET_NEXUS_PROOF_PATH`: 只含时间、host、状态码、延迟与响应哈希,
   不含 key 与响应原文。退出码 0 = 2xx 跑通; 1 = 已调用但非 2xx (日志照写);
   2 = 未配置 (打印剩余步骤, 不写日志)。Hub 侧同一组环境变量生效后,
   `GET /nexus/status` 与审计页 Nexus 区自动显示「证明已留存」。
3. **留证**: 截图三件 (注册成功页、最小调用成功页、用量页) + 证明日志
   存主人设备证据夹 (不进仓库), 执行日期与结果记 Crosswalk 卡 #b9f7g0 卡面。

## 截图 / 日志留存位置

| # | 证据 | 留存位置 | 命名 |
| --- | --- | --- | --- |
| 1 | Nexus 注册成功截图 | 主人设备本地证据夹 (不进仓库) | `nexus-registration.png` |
| 2 | 最小调用成功截图 | 同上 | `nexus-minimal-call.png` |
| 3 | 证明日志 (脚本输出 JSON) | 同上 (`AI_FLEET_NEXUS_PROOF_PATH` 指向处) | `nexus-proof.json` |
| 4 | 用量页截图 | 同上 | `nexus-usage.png` |
| 5 | 本清单执行记录 (日期/结果) | Crosswalk 卡 #b9f7g0 卡面 | 卡面更新一行 |

证据原件只存主人设备; 提交时按赛事要求上传, 仓库里只留本清单与接入代码。

## demo 引用方式

- 12-19 demo 视频: 审计页镜头之后切 Nexus 证明镜头, 展示证据 1+2 与
  审计页 Nexus 区的「证明已留存」, 口播一句注册邮箱与最小调用结果
  (不展示任何凭据)。
- 提交材料: 引用证据文件名与执行日期; 审计页镜头引用
  `GET /fleet/tasks/{id}/audit-page` 的链状态、尝试与成本三档。
- 未到位时的诚实口径: coupon 未到则 demo 只展示接入点与本清单,
  审计页 Nexus 区明示「未配置 (coupon 待到)」, 不造假截图。

## 接入点状态 (2026-12-14 ET)

- `fleet-kit/app/nexus_proof.py`: env 配置位 (`AI_FLEET_NEXUS_*`, 默认关),
  `nexus_status()` 只报开关/配置/证明状态 (不含 key 与地址),
  `run_minimal_call()` 真调一次并产出证明记录 (响应只留哈希)。
- `fleet-kit/scripts/nexus_proof.py`: 上面第 2 步的一键脚本。
- coupon 截至 2026-12-14 ET 未到 (guse 盯邮箱), 不阻塞 12-18 审计页切片;
  到位后补跑三步即可。
