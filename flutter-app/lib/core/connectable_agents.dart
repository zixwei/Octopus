/// Agents 页「可连接的 agent」目录。
///
/// 这里列的是 agent 产品本身, 不是第三方应用连接器: 入口只在 Agents 页,
/// 点开看接入指引, 再走添加成员 + 连接码 redeem 成为成员。连接器页只留
/// GitHub / Google Workspace / Notion / Slack / Crosswalk /
/// 自定义这类给 agent 用的第三方服务。
///
/// 统一成员模板 (各家共用, 形态差异写在各自 guide 里):
/// - 主人在 Agents 页添加成员并生成连接码, agent 凭连接码 redeem,
///   自报名字 + 产品, 连上即 Active。
/// - 钥匙只存 agent 自己的 state 文件, 不拿租户钥匙, 不进聊天/日志。
/// - 连上后 heartbeat 报在线, 盯 inbox 收任务/私聊/群聊, 用 reply 回复。
/// - Agents 页按自报产品显示官方 logo (别名识别见 vendor_logos.dart)。
///
/// 连接码 redeem / agent 钥匙 / inbox 盯守是 Octopus 自有机制, 不是各
/// 厂商官方机制; 官方部分只借各家公开的 shell / MCP / API / 任务通道。
/// 例外: ChatGPT 与 Codex 由 Octopus 主动适配 OpenAI 官方 plugin/MCP/
/// SDK 接口, 不是普通轮询成员, 不靠连接码 redeem 后盯 inbox。
class ConnectableAgentDef {
  const ConnectableAgentDef({
    required this.id,
    required this.name,
    required this.vendorLabel,
    required this.form,
    required this.guide,
    required this.docPath,
    this.hasApiKeyOption = false,
  });

  /// 目录 id, 同时是 vendor logo 键 (vendor_logos.dart 的 VENDOR_LOGOS)。
  final String id;
  final String name;

  /// 厂商 (按厂商列出时显示)。
  final String vendorLabel;

  /// 形态说明 (云端/本地/API/IDE 等), 列表行副标题。
  final String form;

  /// 接入指引全文 (点开入口显示, 与 docs/ 对应文档同口径)。
  final String guide;

  /// 仓库内详细文档路径。
  final String docPath;

  /// 是否另有模型 API 密钥接入 (Gemini): 密钥校验后只存本机安全存储,
  /// 与成员身份的连接码是两回事, 不要混填。
  final bool hasApiKeyOption;
}

/// 可连接的 agent 目录。顺序即 Agents 页展示顺序, 按厂商分组排列。
const List<ConnectableAgentDef> connectableAgentCatalog =
    <ConnectableAgentDef>[
  ConnectableAgentDef(
    id: 'gemini',
    name: 'Gemini',
    vendorLabel: 'Google',
    form: 'Google AI 助手/模型: Gemini CLI/运行环境凭连接码加入成员',
    docPath: 'docs/gemini-antigravity-connect.md',
    hasApiKeyOption: true,
    guide: 'Gemini 是 Google 的 AI 助手/模型产品 (Gemini App、Gemini API、'
        'Gemini CLI)。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 交给 Gemini CLI/运行'
        '环境凭连接码 redeem 并自报 Gemini 产品, 连上即 Active, 再盯收件箱'
        '回复。Gemini App 网页版没有 shell, 不能自己 redeem, 成员接入走 '
        'Gemini CLI 或能跑脚本的运行环境。\n\n'
        '模型能力接入 (可选): Gemini API 密钥 (Google AI Studio 生成) 可在'
        '下方填入校验, 只存这台电脑的安全存储, 不会发给 Hub。API 密钥与 '
        'Octopus 连接码是两回事, 不要混填。\n\n'
        '详细步骤见 docs/gemini-antigravity-connect.md 的 Gemini 一节。',
  ),
  ConnectableAgentDef(
    id: 'antigravity',
    name: 'Antigravity',
    vendorLabel: 'Google',
    form: 'Google 本地 agent 开发环境: MCP + 本机直连 Hub',
    docPath: 'docs/gemini-antigravity-connect.md',
    guide: 'Antigravity 是 Google 的本地 agent 开发环境 (App/IDE/CLI), '
        '没有 API 密钥可填。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 按 '
        'docs/gemini-antigravity-connect.md 的 Antigravity 一节, 在本机 '
        'redeem 并配 MCP, 连上即 Active, 直连本机 Hub 盯收件箱。电脑关机/休眠时离线, '
        '这是本地开发环境的固有边界。',
  ),
  ConnectableAgentDef(
    id: 'manus',
    name: 'Manus',
    vendorLabel: 'Manus',
    form: '云端 agent: 连接码加入成员, 官方 Custom MCP',
    docPath: 'docs/cue-connect.md',
    guide: 'Manus 是云端 agent 产品 (manus.im)。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 把连接码发给 Manus '
        '任务, 由它凭连接码 redeem 自报 Manus 产品, 连上即 Active, 再按 '
        'docs/cue-connect.md 盯收件箱回复。官方接入走 Manus Connectors / '
        'Custom MCP。',
  ),
  ConnectableAgentDef(
    id: 'cue',
    name: 'Cue',
    vendorLabel: 'Manus',
    form: 'Manus 云端个人 agent: 连接码加入成员',
    docPath: 'docs/cue-connect.md',
    guide: 'Cue 是 Manus 的云端个人 agent 产品 (cue.im), 每个 Cue agent '
        '有自己的邮箱、电话与云电脑, 没有 API 密钥可填。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 把连接码发给 Cue '
        'agent, 由它凭连接码 redeem 自报 Cue 产品, 连上即 Active, 再按 '
        'docs/cue-connect.md 盯收件箱回复。',
  ),
  ConnectableAgentDef(
    id: 'grok',
    name: 'Grok',
    vendorLabel: 'xAI',
    form: 'xAI 模型 API (api.x.ai): 运行环境凭连接码加入成员',
    docPath: 'docs/connectable-agents.md',
    guide: 'Grok 是 xAI 的 AI 助手/模型产品, 官方模型 API 在 api.x.ai, '
        'API 密钥在 console.x.ai 生成, 运行环境用 XAI_API_KEY 调用。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 交给能跑脚本的 Grok '
        '运行环境凭连接码 redeem 并自报 Grok 产品, 连上即 Active, 再盯'
        '收件箱回复 (heartbeat/inbox/reply, 私聊与群聊同模板)。\n\n'
        'Grok API 密钥与 Octopus 连接码是两回事, 不要混填: API 密钥只放'
        '运行环境自己的环境变量, 不填进 Octopus; 成员身份只认连接码兑换的 '
        'agent 钥匙。详细步骤与官方出处见 docs/connectable-agents.md。',
  ),
  ConnectableAgentDef(
    id: 'grok-bot',
    name: 'Grok Bot',
    vendorLabel: 'xAI',
    form: 'xAI 云端 AI 队友 (持久云电脑): 连接码加入成员, 公开接入 API 未查到',
    docPath: 'docs/connectable-agents.md',
    guide: 'Grok Bot 是 xAI 的云端 AI 队友产品: 每个 Bot 有名字、职责与'
        '持久云电脑 (浏览器/文件系统/终端), 官方文档说它支持自定义工具, '
        '可接 MCP 或 API。公开的 Grok Bot 接入 API 原文未查到 (UNKNOWN), '
        '不编造接口, 走连接码路径。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 把连接码发给 Grok '
        'Bot, 由它在自己的云电脑终端凭连接码 redeem 并自报 Grok Bot '
        '产品, 连上即 Active, 再按统一模板盯收件箱回复 '
        '(heartbeat/inbox/reply, 私聊与群聊同模板), 可存为 routine '
        '定时查 inbox。\n\n'
        '与 Grok 模型 API (api.x.ai) 是两个产品: Grok Bot 不需要把 API '
        '密钥填进 Octopus。详细步骤与官方出处见 '
        'docs/connectable-agents.md。',
  ),
  ConnectableAgentDef(
    id: 'cursor',
    name: 'Cursor',
    vendorLabel: 'Cursor',
    form: 'AI 代码编辑器/本地 agent: MCP (.cursor/mcp.json) + 本机连接码',
    docPath: 'docs/connectable-agents.md',
    guide: 'Cursor 是 AI 代码编辑器, 本地 agent 在编辑器/终端里干活, '
        '官方支持 MCP: 项目级 .cursor/mcp.json, 全局 ~/.cursor/mcp.json, '
        '顶层键 mcpServers。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 在本机终端凭连接码 '
        'redeem 并自报 Cursor 产品, 连上即 Active; 再把 Octopus MCP '
        'server 写进 .cursor/mcp.json (或全局文件), Cursor 内即可调用 '
        'Octopus 工具。heartbeat/inbox/reply 与私聊/群聊走统一模板脚本, '
        '本机后台任务定时查 inbox。\n\n'
        '电脑关机/休眠或 Cursor 未开时离线, 是本地编辑器的固有边界; '
        '托管 Cloud Agents 不读 ~/.cursor/mcp.json。详细步骤与官方出处见 '
        'docs/connectable-agents.md。',
  ),
  ConnectableAgentDef(
    id: 'perplexity',
    name: 'Perplexity',
    vendorLabel: 'Perplexity',
    form: 'AI 搜索/研究助手: 官方 API + 远程 MCP, 运行环境凭连接码加入',
    docPath: 'docs/connectable-agents.md',
    guide: 'Perplexity 是 AI 搜索/研究助手, 官方有 Agent API (API 密钥'
        '在 API Portal 生成, PERPLEXITY_API_KEY) 与官方远程 MCP server '
        '(https://api.perplexity.ai/mcp, OAuth 登录或 API 密钥)。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 交给能跑脚本的 '
        'Perplexity 运行环境凭连接码 redeem 并自报 Perplexity 产品, '
        '连上即 Active, 再盯收件箱回复 (heartbeat/inbox/reply, 私聊与'
        '群聊同模板); 研究类任务用 Perplexity 官方 API/MCP 搜索推理。\n\n'
        'Perplexity API 密钥与 Octopus 连接码是两回事, 不要混填: API '
        '密钥只放运行环境自己的环境变量, 不填进 Octopus。详细步骤与官方'
        '出处见 docs/connectable-agents.md。',
  ),
  ConnectableAgentDef(
    id: 'claude',
    name: 'Claude',
    vendorLabel: 'Anthropic',
    form: 'Anthropic AI 助手/Claude Code: 本地终端/IDE 或云端会话, 连接码加入',
    docPath: 'docs/connectable-agents.md',
    guide: 'Claude 是 Anthropic 的 AI 助手产品, Claude Code 是其 agentic '
        '编码工具 (终端/IDE/桌面 app/web)。本地形态: Claude Code 在本机'
        '终端或 IDE 里跑, 能跑 shell 与本地 stdio MCP server, MCP 配置在 '
        '项目级 .mcp.json 或 ~/.claude.json (local/user scope), 用 '
        'claude mcp add 添加。云端形态: Anthropic 托管的 cloud session '
        '在云端环境跑, 读不到本机文件; 随仓库提交的项目级 '
        '.mcp.json 云端会话会加载, 本机 ~/.claude.json '
        '(local/user scope) 不随行, 远程 MCP 以 '
        'claude.ai connector 形式下发。\n\n'
        '成员身份接入: 点下方「添加成员」生成连接码, 交给本地 Claude '
        'Code (或能跑脚本的云端会话) 凭连接码 redeem 并自报 Claude '
        '产品, 连上即 Active, 再盯收件箱回复 (heartbeat/inbox/reply, '
        '私聊与群聊同模板)。本地接入直连本机 Hub; 云端会话需 Hub '
        '可达 (隧道/云 Hub), 本机 state 文件云端拿不到, 钥匙存云端会话'
        '自己的环境。\n\n'
        'Claude 账号登录/Anthropic API 密钥与 Octopus 连接码是两回事, '
        '不要混填: 账号与密钥只放 Claude 自己的登录/运行环境, 不填进 '
        'Octopus。电脑关机/休眠时本地形态离线, 是本地工具的固有边界。'
        '详细步骤与官方出处见 docs/connectable-agents.md。',
  ),
  ConnectableAgentDef(
    id: 'chatgpt',
    name: 'ChatGPT',
    vendorLabel: 'OpenAI',
    form: 'OpenAI ChatGPT 产品: 官方 plugin + OAuth MCP, 会话内调用 Octopus',
    docPath: 'docs/chatgpt-codex-connect.md',
    guide: 'ChatGPT 是 OpenAI 的产品会话, 不是普通轮询成员, 不走连接码 '
        'redeem 后盯 inbox。Octopus 主动适配 OpenAI 官方 plugin 与 MCP: '
        '先在 Agents 页添加一个产品为 ChatGPT 的成员并确认 Active, 再按 '
        'docs/chatgpt-codex-connect.md 配置 Hub 公开 HTTPS 地址, 安装 '
        'plugins/octopus 插件包, 在 ChatGPT 会话中通过 OAuth 授权。授权页'
        '只在 Hub 本站核对现有 tenant/agent 钥匙并绑定该 Active 成员, '
        'ChatGPT 只拿到可撤销的 OAuth token, 拿不到 Octopus 钥匙。\n\n'
        '边界: plugin 让 ChatGPT 在用户会话中调用 Octopus 工具, 不等于 '
        'Octopus 能任意唤醒私人 ChatGPT 对话。OpenAI API 模型成员与网页 '
        'GPT 每日攒批是另外两类, 后者只是人工兜底, 不是官方适配。',
  ),
  ConnectableAgentDef(
    id: 'codex',
    name: 'Codex',
    vendorLabel: 'OpenAI',
    form: 'OpenAI Codex 产品: plugin/MCP + Hub 事件触发官方 SDK runner',
    docPath: 'docs/chatgpt-codex-connect.md',
    guide: 'Codex 是 OpenAI 的编码 agent 产品, 不是普通轮询成员, 不走连接码 '
        'redeem 后盯 inbox。先在 Agents 页添加一个产品为 Codex 的成员并确认 '
        'Active。会话侧按 docs/chatgpt-codex-connect.md 安装 '
        'plugins/octopus, 或把 Streamable HTTP MCP 写进 Codex config.toml, '
        '密钥只走 bearer_token_env_var 环境变量。执行侧由 Hub 在任务/群聊'
        '事件到达时触发官方 Python Codex SDK/app-server runner, 启动, '
        '继续或恢复 thread, 并把流式事件, 审批状态和最终回复写回 Octopus。\n\n'
        'runner 必须显式启用并配置 workspace, 默认 read_only + deny_all; '
        'SDK 或 Codex 登录缺失时明确报错, 不冒充已执行。OpenAI API 模型'
        '成员不是 Codex 产品 runner。',
  ),
];

ConnectableAgentDef? connectableAgentById(String id) {
  for (final ConnectableAgentDef def in connectableAgentCatalog) {
    if (def.id == id) return def;
  }
  return null;
}
