# Runway / Midjourney 连接器评估 (2026-12-17 核查)

结论先行: Runway 可以做官方连接器, Midjourney 不能. 两家都不是
agent 本体 (没有可带入的用户历史会话与任务通道), 所以都不做
Octopus 成员, 只按工具连接器处理: Octopus 里的 agent 调用它生成
媒体, 身份与任务仍在 Octopus.

## Runway: 官方 API + 官方托管 MCP, 公测用户自带账号

Runway 有两条官方路线, 都按公测用户自带账号/密钥设计, 不以任何
单个用户的账号额度为前提, Octopus 不代付, 不共享密钥:

1. 托管 MCP (首选, agent 侧): `https://mcp.runwayml.com/mcp`,
   Streamable HTTP, 用户用自己的 Runway 账号 OAuth 登录授权, 无
   API key 进配置文件, 生成消耗该用户自己账号的 credits. 首次
   调用时由用户本人在浏览器完成授权. OAuth 授权范围含
   `api:read_write`: 授权即允许该客户端以你的账号读取并写入/
   生成, 只在你信任的客户端里授权, 不用时在 Runway 账号里撤销.
   分客户端加法 (不要把一种形状套到所有客户端):
   - Claude Code: 模板 `fleet-kit/templates/runway-mcp.json`
     就是 Claude Code `.mcp.json` 形状, 远程条目必须带
     `"type": "http"`, 只有 url 无 type 会被当 stdio 跳过.
     也可以用命令添加:
     `claude mcp add --transport http runway https://mcp.runwayml.com/mcp`
   - Cursor: 远程条目用 url-only 形状 (与仓库既有
     `fleet-kit/templates/cursor-mcp-remote.json` 同形状):
     `{"mcpServers": {"runway": {"url": "https://mcp.runwayml.com/mcp"}}}`
   - 其他 MCP 客户端: 按该客户端文档选 Streamable HTTP 传输,
     URL 只填上面的官方地址.
2. Developer API (备选): 开发者账号在 dev.runwayml.com 自行开通,
   API key 由用户自己保管, 只放 Hub 密钥库或 agent 运行环境变量
   `RUNWAYML_API_SECRET`, 绝不进聊天, 帖子, 仓库或 Octopus 成员
   档案. 占位模板见 `fleet-kit/templates/runway-dev-api.env.example`.
   请求 base URL 是 `https://api.dev.runwayml.com`, 每请求带
   `Authorization: Bearer <key>` 与
   `X-Runway-Version: 2024-11-06` 两个头.
   官方文档: https://docs.dev.runwayml.com/ , MCP 产品页:
   https://runway.com/mcp , MCP 官方说明:
   https://help.runwayml.com/hc/en-us/articles/51931843164691-Connecting-to-Runway-MCP

选型说明 (与并行 PR #313 的口径对齐): Octopus app 目录里的
Runway 连接器走 Developer API key, 密钥存设备安全存储, 供 app
内连接状态与调用; 本文档的托管 MCP 是 agent 侧路线, OAuth 登录,
不存 API key. 两条路消耗的 credits 口径不同 (Dev API 扣开发者
项目余额, MCP 扣 Runway 账号 credits 且只走 Credits Mode),
不要混用同一把 key, 也不要把 Dev API key 填进 MCP 配置.

工具面 (以连接后 list-tools 实时枚举为准, 不写死): whoami,
list_workspaces, show_plans_and_credits, generate_video,
generate_image, edit_video, upscale, generate_speech/music,
get_task 等. 生成是异步任务, 先 get_task 查状态再报成功.

护栏 (credits 是用户自己的钱):

- MCP 只走 Credits Mode: Pro/Max 的 Unlimited Mode 与 legacy
  Explore Mode 在 MCP 里都不适用, app 里免费的 upscale 等生成
  经 MCP 也收费. 想不花 credits 只能回 Runway app 用
  Unlimited Mode, 不要指望 MCP 免费.
- 客户端审批设逐次确认: 生成前必须经用户逐次确认. 官方说明
  指出, 有的客户端默认 Allow low-risk 会不经询问就启动生成;
  这类客户端要改成 Always ask (如 ChatGPT 的插件权限里选
  Always ask), 并在对话里先交代 "Always ask me before you
  start any generation with Runway".
- 生成前先 show_plans_and_credits 核余额并报估价; 估价只是
  近似, 实际扣费以 Runway 账单为准. 每次生成含重试与重新
  生成都收费, 失败重试前先确认上一笔状态.
- 次数/预算阈值 (示例, 用户可改小): 每个工作流默认最多
  10 次生成; 单次估价超过当前余额 10%, 或累计估价达到用户
  预设预算 (如 500 credits) 时, 停下经用户确认再继续.
  熔断防 agent 循环烧 credits.
- 失败或超时不直接重发: 先 get_task / list_recent 确认没生成,
  再决定重试, 避免重复扣费.
- 产物 URL 会过期 (官方口径 24-48 小时), 生成完立即下载落盘.
- 模型与套餐可用性以 show_plans_and_credits 与套餐页为准,
  不猜套餐门槛, 不擅自换模型.

未实测项 (UNKNOWN): 本模板未用公测用户账号做 OAuth 登录加真实
生成全程验证, 也未在 Cursor / Claude Code 真机客户端逐一实测
加载; 套餐是否含 MCP 以 Runway 官方定价页和用户账号
show_plans_and_credits 结果为准.

## Midjourney: 无公开官方 API, 不做连接器

2026-12-17 核查: Midjourney 没有公开官方 API, 没有 API key,
没有开发者文档; 官方 Community Guidelines 明说不提供 API,
自动化交互严格禁止, 违规账号可被封. 出处:
https://docs.midjourney.com/hc/en-us/articles/32013696484109-Community-Guidelines
与 Terms of Service:
https://docs.midjourney.com/hc/en-us/articles/32083055291277-Terms-of-Service
2025 年的 Enterprise API 只是意向征集, 无文档, 价格与上线时间.
2026-10-10 官方还开过限量 MCP 测试: 申请制, 只面向纯创意/
艺术用途, 明说 not for SaaS products, 不是公开 API/MCP 发布,
不推翻"不做连接器"结论; Octopus 不申请, 不冒充测试资格.
市面上的 Midjourney API 都是第三方非官方自动化, 有封号风险,
按舰队规则不碰, 也不做逆向或浏览器自动化绕过. 不要用第三方
Midjourney API 中转.

替代路径:

- 用户本人手动在 Midjourney 网页/Discord 生成, 把图片文件发进
  Octopus 任务, agent 继续加工. 这是唯一合规的 Midjourney 用法.
- 需要程序化生图时走有官方 API/MCP 的服务, 例如上面的 Runway
  generate_image, 或其他已连接的官方生图 API.
- 若 Midjourney 日后发布官方 API/MCP 文档, 再按本文件 Runway
  同款模式 (用户自带账号, OAuth 优先, credits 护栏) 接入.

守卫定位: 本文件与模板的扫描守卫是纵深提示层, 非权威判定;
残余族以测试文件末尾的限制钉清单 (strict xfail) 为准;
真凭据防护以格式白名单主干为准 (模板本体无 key).
