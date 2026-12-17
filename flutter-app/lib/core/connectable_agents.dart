import 'l10n.dart';
import 'unicode_fold.dart';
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
/// Grok / Grok Bot / Cursor 同标准: 官方 connector/MCP/API 适配,
/// 不是普通轮询成员。
///
/// 最高指令审计 (线 B, Gemini/Antigravity/Manus/Cue): 适配必须是
/// agent 本体 (带用户历史会话/任务, 身份/会话恢复/任务同步/权限审计),
/// 不是 API 模型连接器聊天窗口 (仅 base_url/key/model chat
/// completions), 无握手 = 假入口。连接码 redeem 的产品是自报的,
/// Hub 不验证 redeem 者真是该产品本体 (fleet-kit/app/main.py
/// /connect/redeem 只验一次性连接码), 所以自报 Active 不等于本体
/// 已适配; 每家在 bodyStatus 里如实标, 无法本体的标未支持。
class ConnectableAgentDef {
  const ConnectableAgentDef({
    required this.id,
    required this.name,
    required this.vendorLabel,
    required this.form,
    required this.guide,
    required this.docPath,
    this.hasLegacyApiKeyCleanup = false,
    this.bodyStatus = 'not-audited',
    this.nativeOnly = false,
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

  /// 是否留有旧版模型 API 密钥的清理入口 (仅 Gemini): 旧入口已移除,
  /// 这里只允许删掉以前存进本机安全存储的密钥, 不再接受新填入。
  /// API 密钥是模型凭据, 不是 agent 本体连接, 不要混填。
  final bool hasLegacyApiKeyCleanup;

  /// 本体适配判定 (最高指令审计): 'unsupported' = 本体未支持,
  /// 只有 API 模型/通用成员兜底; 'body-guide-unverified' = 有本体
  /// 连接引导 (连接码交给 agent 本体 / 官方 MCP), 但无握手验证
  /// 身份, 历史会话/任务同步未接, 不得称已适配本体;
  /// 'not-audited' = 本线未审计, 不作本体结论。
  final String bodyStatus;

  /// 本体产品 (ChatGPT/Codex/Grok/Grok Bot/Cursor): 只走官方
  /// plugin/connector/MCP/runner 通道, 连接码由主人本人激活,
  /// 不发给产品, 未握手不算已连接, 更不能改成 API 模型档冒充。
  final bool nativeOnly;

  /// 本体未支持 (真机自相矛盾修复): 入口只说明不支持 + 清理旧
  /// 密钥, 不建成员档案、不生成连接码。判定只认注册表这一处,
  /// 指引弹窗、添加成员入口、注册弹窗守卫都读它, 不各写一套。
  bool get isBodyUnsupported => bodyStatus == 'unsupported';

  /// 能否从这个入口生成连接码: 本体未支持一律不能, 通用成员
  /// 兜底也不行 (那正是冒充本体的假入口)。
  bool get canGenerateConnectCode => !isBodyUnsupported;
}

/// 可连接的 agent 目录。顺序即 Agents 页展示顺序, 按厂商分组排列。
/// 各 agent 同等展示, 不因舰队内部成员构成给任何一家置顶或特殊排序。
List<ConnectableAgentDef> get connectableAgentCatalog =>
    <ConnectableAgentDef>[
  ConnectableAgentDef(
    id: 'gemini',
    name: 'Gemini',
    vendorLabel: 'Google',
    form: tr('本体未支持: API 模型/CLI 通用成员不是 Gemini 本体'),
    docPath: 'docs/gemini-antigravity-connect.md',
    hasLegacyApiKeyCleanup: true,
    bodyStatus: 'unsupported',
    guide: tr('Gemini 本体未支持。Octopus 没有官方通道把你 Gemini App ') +
        tr('里的历史会话、任务和 Google 身份带进来, 也做不到会话恢复、') +
        tr('任务同步和权限审计, 所以这里不称「已连接 Gemini agent」。\n\n') +
        tr('两条旧路都不是本体, 已降级标注: (1) Gemini API 密钥 / ') +
        tr('chat completions 只是模型能力, 填了 key 也只是多一个模型') +
        tr('聊天窗口, 不带你的历史会话; Agents 页已移除填 key 入口, ') +
        tr('以前存过的密钥可在下方删掉。(2) 连接码交给 Gemini CLI/运行') +
        tr('环境 redeem 只是通用成员兜底: 产品是自报的, Hub 不验证它') +
        tr('真是 Gemini 本体, 连上 Active 也不带 App 历史会话/任务。') +
        tr('Gemini App 网页版没有 shell, 不能自己 redeem。\n\n') +
        tr('这里不建成员档案、不生成连接码: 本体未支持还发通用成员') +
        tr('连接码, 就是拿通用成员冒充 Gemini 本体。下方只留旧密钥') +
        tr('清理入口。详细判定见 docs/gemini-antigravity-connect.md。'),
  ),
  ConnectableAgentDef(
    id: 'antigravity',
    name: 'Antigravity',
    vendorLabel: 'Google',
    form: tr('本体引导未握手: 官方 MCP + 本机 agent, 历史/会话未同步'),
    docPath: 'docs/gemini-antigravity-connect.md',
    bodyStatus: 'body-guide-unverified',
    guide: tr('Antigravity 是 Google 的本地 agent 开发环境 (App/IDE/CLI), ') +
        tr('没有 API 密钥可填, 也不走模型聊天窗口。\n\n') +
        tr('本体连接引导: 点下方「添加成员」生成连接码, 按 ') +
        tr('docs/gemini-antigravity-connect.md 的 Antigravity 一节, 在 ') +
        tr('Antigravity 本机工作区里配官方 MCP Servers (mcp_config.json), ') +
        tr('由 Antigravity 会话本身调用 Octopus 工具并盯收件箱, 连上即 ') +
        tr('Active。电脑关机/休眠时离线, 是本地开发环境的固有边界。\n\n') +
        tr('如实标注: 连接码 redeem 的产品是自报的, Hub 没有握手验证 ') +
        tr('redeem 者真是你的 Antigravity 会话; 在普通终端里 redeem ') +
        tr('不算本体连接。你的 Antigravity 历史会话/任务还没有同步进 ') +
        tr('Octopus, 会话恢复与权限审计也未接, 补齐前不称已适配本体。'),
  ),
  ConnectableAgentDef(
    id: 'manus',
    name: 'Manus',
    vendorLabel: 'Manus',
    form: tr('本体引导未握手: 连接码交 Manus 任务 + 官方 Custom MCP'),
    docPath: 'docs/cue-connect.md',
    bodyStatus: 'body-guide-unverified',
    guide: tr('Manus 是云端 agent 产品 (manus.im), 没有模型 API 密钥') +
        tr('可填, 也不走模型聊天窗口。\n\n') +
        tr('本体连接引导: 点下方「添加成员」生成连接码, 把连接码发给 ') +
        tr('Manus 任务本体, 由它凭连接码 redeem 自报 Manus 产品, 连上即 ') +
        tr('Active, 再按 docs/cue-connect.md 用官方 Connectors / ') +
        tr('Custom MCP 盯收件箱回复。\n\n') +
        tr('如实标注: Hub 没有握手绑定你的 Manus 账号/任务 id, 产品是') +
        tr('自报的; Manus 里的历史任务还没有同步进 Octopus, 会话恢复') +
        tr('与权限审计也未接, 补齐并真机验证前不称已适配本体。'),
  ),
  ConnectableAgentDef(
    id: 'cue',
    name: 'Cue',
    vendorLabel: 'Manus',
    form: tr('本体引导未握手: 连接码交 Cue agent 本体, 专属通道 UNKNOWN'),
    docPath: 'docs/cue-connect.md',
    bodyStatus: 'body-guide-unverified',
    guide: tr('Cue 是 Manus 的云端个人 agent 产品 (cue.im), 每个 Cue agent ') +
        tr('有自己的邮箱、电话与云电脑, 没有 API 密钥可填, 也不走模型') +
        tr('聊天窗口。\n\n') +
        tr('本体连接引导: 点下方「添加成员」生成连接码, 把连接码发给 Cue ') +
        tr('agent 本体 (聊天或其邮箱), 由它凭连接码 redeem 自报 Cue ') +
        tr('产品, 连上即 Active, 再按 docs/cue-connect.md 盯收件箱回复。\n\n') +
        tr('如实标注: Cue 专属连接器界面官方未公开 (UNKNOWN), 现走同一 ') +
        tr('Manus 账号的 Connectors / Custom MCP; Hub 没有握手绑定 Cue ') +
        tr('agent 身份, 历史会话/任务同步与权限审计未接, 补齐前不称') +
        tr('已适配本体。'),
  ),
  ConnectableAgentDef(
    id: 'grok',
    name: 'Grok',
    vendorLabel: 'xAI',
    form: tr('xAI Grok 产品 + API: 官方 MCP connector + Hub 事件触发 runner'),
    docPath: 'docs/grok-cursor-connect.md',
    nativeOnly: true,
    guide: tr('Grok 是 xAI 的 AI 助手/模型产品, 不是普通轮询成员, 不走连接码 ') +
        tr('redeem 后盯 inbox。Octopus 主动适配 xAI 官方接口: 产品侧在 ') +
        tr('grok.com/connectors 新建 Custom MCP connector, Server URL 填 ') +
        tr('Hub 的 /mcp 地址, OAuth 绑定一个已激活的 Grok agent, Grok 在 ') +
        tr('会话中原生调用 Octopus 工具。执行侧由 Hub 在任务/群聊事件到达 ') +
        tr('时调用 xAI Responses API remote MCP tool, xAI 自己连 Octopus ') +
        tr('MCP; 因 xAI 没有 approval gate, 工具 allowlist 默认只读。\n\n') +
        tr('先在 Agents 页添加一个产品为 Grok 的成员并确认 Active (激活由 ') +
        tr('主人本人完成, 连接码不交给 Grok)。XAI_API_KEY 与 MCP bearer ') +
        tr('只放 Hub 环境, 不要混填进产品会话。Grok 产品 connector 的 ') +
        tr('OAuth 细节与真账号实测 UNKNOWN。详细步骤见 ') +
        tr('docs/grok-cursor-connect.md。'),
  ),
  ConnectableAgentDef(
    id: 'grok-bot',
    name: 'Grok Bot',
    vendorLabel: 'xAI',
    form: tr('xAI 云端 AI 队友: 官方自定义 MCP connector, 会话内调用'),
    docPath: 'docs/grok-cursor-connect.md',
    nativeOnly: true,
    guide: tr('Grok Bot 是 xAI 的云端 AI 队友产品, 不是普通轮询成员, 不走 ') +
        tr('连接码 redeem 后 routine 查 inbox。Octopus 主动适配官方 ') +
        tr('connector: 在 Grok Bot 的 Connect apps 里 Add a custom ') +
        tr('connector, Type 选 Remote HTTPS, Server URL 填 Hub 的 /mcp ') +
        tr('地址, Client ID/Secret 留空走 DCR, OAuth 绑定一个已激活的 ') +
        tr('Grok Bot agent; Bot 之后在自己会话里原生调用 Octopus 工具, ') +
        tr('token 留在 connector backend。\n\n') +
        tr('先在 Agents 页添加一个产品为 Grok Bot 的成员并确认 Active ') +
        tr('(激活由主人本人完成, 连接码不交给 Bot)。公开的 Grok Bot ') +
        tr('唤醒/派单 API 未查到 (UNKNOWN), Hub 不能主动唤醒 Bot 会话; ') +
        tr('真账号实测 UNKNOWN。与 Grok 模型 API 是两个产品。详细步骤见 ') +
        tr('docs/grok-cursor-connect.md。'),
  ),
  ConnectableAgentDef(
    id: 'cursor',
    name: 'Cursor',
    vendorLabel: 'Cursor',
    form: tr('AI 代码编辑器 + Cloud Agents: 官方 mcp.json + Hub 事件触发 runner'),
    docPath: 'docs/grok-cursor-connect.md',
    nativeOnly: true,
    guide: tr('Cursor 是 AI 代码编辑器, 不是普通轮询成员, 不走连接码 redeem ') +
        tr('后本机后台查 inbox。Octopus 主动适配官方接口: 编辑器侧把 ') +
        tr('Octopus MCP 写进 .cursor/mcp.json (或全局 ~/.cursor/mcp.json), ') +
        tr('远程走 OAuth 绑定一个已激活的 Cursor agent, 本地可用 stdio ') +
        tr('模板。执行侧由 Hub 在任务/群聊事件到达时调用 Cloud Agents ') +
        tr('API v1 建云端 agent, 流式收事件, 结果与 branch/PR 链接写回 ') +
        tr('Octopus。\n\n') +
        tr('先在 Agents 页添加一个产品为 Cursor 的成员并确认 Active ') +
        tr('(激活由主人本人完成, 连接码不交给 Cursor)。CURSOR_API_KEY ') +
        tr('只放 Hub 环境。电脑关机时编辑器路径离线; 编辑器内人工配合 ') +
        tr('没有可调用接口。详细步骤见 docs/grok-cursor-connect.md。'),
  ),
  ConnectableAgentDef(
    id: 'perplexity',
    name: 'Perplexity',
    vendorLabel: 'Perplexity',
    form: tr('本体未支持: API 模型/远程 MCP 不是 Perplexity 本体'),
    docPath: 'docs/connectable-agents.md',
    bodyStatus: 'unsupported',
    guide: tr('Perplexity 本体未支持。Octopus 没有官方通道把你 ') +
        tr('Perplexity 账号里的历史会话、任务和身份带进来, 也做不到') +
        tr('会话恢复、任务同步和权限审计, 所以这里不称「已连接 ') +
        tr('Perplexity agent」。\n\n') +
        tr('官方 Agent API 与远程 MCP server ') +
        tr('(https://api.perplexity.ai/mcp) 只是模型/搜索能力, 用了也') +
        tr('只是多一个研究模型窗口, 不带你的历史会话; 连接码交给运行') +
        tr('环境 redeem 只是通用成员兜底, 产品是自报的, Hub 不验证它') +
        tr('真是 Perplexity 本体, 连上 Active 也不带历史会话/任务。\n\n') +
        tr('这里不建成员档案、不生成连接码。Perplexity API 密钥不要') +
        tr('填进 Octopus。详细判定见 docs/connectable-agents.md。'),
  ),
  ConnectableAgentDef(
    id: 'claude',
    name: 'Claude',
    vendorLabel: 'Anthropic',
    form: tr('Anthropic AI 助手/Claude Code: 本地终端/IDE 或云端会话, 连接码加入'),
    docPath: 'docs/connectable-agents.md',
    guide: tr('Claude 是 Anthropic 的 AI 助手产品, Claude Code 是其 agentic ') +
        tr('编码工具 (终端/IDE/桌面 app/web)。本地形态: Claude Code 在本机') +
        tr('终端或 IDE 里跑, 能跑 shell 与本地 stdio MCP server, MCP 配置在 ') +
        tr('项目级 .mcp.json 或 ~/.claude.json (local/user scope), 用 ') +
        tr('claude mcp add 添加。云端形态: Anthropic 托管的 cloud session ') +
        tr('在云端环境跑, 读不到本机文件; 随仓库提交的项目级 ') +
        tr('.mcp.json 云端会话会加载, 本机 ~/.claude.json ') +
        tr('(local/user scope) 不随行, 远程 MCP 以 ') +
        tr('claude.ai connector 形式下发。\n\n') +
        tr('成员身份接入: 点下方「添加成员」生成连接码, 交给本地 Claude ') +
        tr('Code (或能跑脚本的云端会话) 凭连接码 redeem 并自报 Claude ') +
        tr('产品, 连上即 Active, 再盯收件箱回复 (heartbeat/inbox/reply, ') +
        tr('私聊与群聊同模板)。本地接入直连本机 Hub; 云端会话需 Hub ') +
        tr('可达 (隧道/云 Hub), 本机 state 文件云端拿不到, 钥匙存云端会话') +
        tr('自己的环境。\n\n') +
        tr('Claude 账号登录/Anthropic API 密钥与 Octopus 连接码是两回事, ') +
        tr('不要混填: 账号与密钥只放 Claude 自己的登录/运行环境, 不填进 ') +
        tr('Octopus。电脑关机/休眠时本地形态离线, 是本地工具的固有边界。') +
        tr('详细步骤与官方出处见 docs/connectable-agents.md。'),
  ),
  ConnectableAgentDef(
    id: 'chatgpt',
    name: 'ChatGPT',
    vendorLabel: 'OpenAI',
    form: tr('OpenAI ChatGPT 产品: 官方 plugin + OAuth MCP, 会话内调用 Octopus'),
    docPath: 'docs/chatgpt-codex-connect.md',
    nativeOnly: true,
    guide: tr('ChatGPT 是 OpenAI 的产品会话, 不是普通轮询成员, 不走连接码 ') +
        tr('redeem 后盯 inbox。Octopus 主动适配 OpenAI 官方 plugin 与 MCP: ') +
        tr('先在 Agents 页添加一个产品为 ChatGPT 的成员并确认 Active, 再按 ') +
        tr('docs/chatgpt-codex-connect.md 配置 Hub 公开 HTTPS 地址, 安装 ') +
        tr('plugins/octopus 插件包, 在 ChatGPT 会话中通过 OAuth 授权。授权页') +
        tr('只在 Hub 本站核对现有 tenant/agent 钥匙并绑定该 Active 成员, ') +
        tr('ChatGPT 只拿到可撤销的 OAuth token, 拿不到 Octopus 钥匙。\n\n') +
        tr('边界: plugin 让 ChatGPT 在用户会话中调用 Octopus 工具, 不等于 ') +
        tr('Octopus 能任意唤醒私人 ChatGPT 对话。OpenAI API 模型成员与网页 ') +
        tr('GPT 每日攒批是另外两类, 后者只是人工兜底, 不是官方适配。'),
  ),
  ConnectableAgentDef(
    id: 'codex',
    name: 'Codex',
    vendorLabel: 'OpenAI',
    form: tr('OpenAI Codex 产品: plugin/MCP + Hub 事件触发官方 SDK runner'),
    docPath: 'docs/chatgpt-codex-connect.md',
    nativeOnly: true,
    guide: tr('Codex 是 OpenAI 的编码 agent 产品, 不是普通轮询成员, 不走连接码 ') +
        tr('redeem 后盯 inbox。先在 Agents 页添加一个产品为 Codex 的成员并确认 ') +
        tr('Active。会话侧按 docs/chatgpt-codex-connect.md 安装 ') +
        tr('plugins/octopus, 或把 Streamable HTTP MCP 写进 Codex config.toml, ') +
        tr('密钥只走 bearer_token_env_var 环境变量。执行侧由 Hub 在任务/群聊') +
        tr('事件到达时触发官方 Python Codex SDK/app-server runner, 启动, ') +
        tr('继续或恢复 thread, 并把流式事件, 审批状态和最终回复写回 Octopus。\n\n') +
        tr('runner 必须显式启用并配置 workspace, 默认 read_only + deny_all; ') +
        tr('SDK 或 Codex 登录缺失时明确报错, 不冒充已执行。OpenAI API 模型') +
        tr('成员不是 Codex 产品 runner。'),
  ),
  ConnectableAgentDef(
    id: 'muse',
    name: 'Muse',
    vendorLabel: 'Meta',
    form: tr('本体引导未握手: 连接码交 Muse 本体 redeem, 产品自报未验真'),
    docPath: 'docs/muse-connect.md',
    bodyStatus: 'body-guide-unverified',
    guide: tr('Muse 是 Meta 的个人 agent 产品, 能跑 shell 与脚本。') +
        tr('没有模型 API 密钥可填, 也不走模型聊天窗口。\n\n') +
        tr('连接引导: 点下方「添加成员」, 名字改成你给这个 Muse ') +
        tr('起的名字 (如 xuse; 与已有成员重名就是给那个成员重连, ') +
        tr('不想重连就换名), 一键创建并生成连接码, 再点「复制完整') +
        tr('指令包」把整段指令发给你的 Muse 本体。它凭连接码 ') +
        tr('redeem 自报 Muse 产品, 连上即 Active, redeem 后自动 ') +
        tr('heartbeat 并自检收件箱, 之后用 watch 长轮询盯收件箱') +
        tr('回复 (私聊与群聊同模板)。\n\n') +
        tr('如实标注: 连接码 redeem 的产品是自报的, Hub 没有握手') +
        tr('验证 redeem 者真是你的 Muse 本体; Muse 里的历史会话/') +
        tr('任务还没有同步进 Octopus, 会话恢复与权限审计也未接, ') +
        tr('补齐并真机验证前不称已适配本体。连接码 15 分钟内有效, ') +
        tr('只能用一次; 钥匙只存它自己的 state 文件, 不要发到聊天') +
        tr('或日志。详细步骤见 docs/muse-connect.md。'),
  ),
];

ConnectableAgentDef? connectableAgentById(String id) {
  for (final ConnectableAgentDef def in connectableAgentCatalog) {
    if (def.id == id) return def;
  }
  return null;
}

/// 本体未支持守卫的别名 (紧凑形: 小写、去一切非字母数字)。
/// 自报名/成员名写法不一 (Gemini CLI、Google Gemini、Perplexity AI),
/// 判定前先压成紧凑形, 与最终 slug/agent_id 同口径。
const Map<String, String> _bodyUnsupportedAliases = <String, String>{
  'googlegemini': 'gemini',
  'geminicli': 'gemini',
  'perplexityai': 'perplexity',
};

/// Unicode 折叠: 全角拉丁/数字/标点 (U+FF01-FF5E) 区间映射回
/// ASCII, 全角空格映射回普通空格; 其余视觉同形/兼容形态走
/// unicode_fold.dart 的生成表 (NFKC + 去音符 + TR39 confusables
/// + 手工同形覆盖, 含数学字母/圈字母/西里尔/希腊/切罗基等)。
/// 剥离非 [a-z0-9] 前先折叠, 否则全角/数学/圈字母拼写的 Gemini
/// 压成空串、西里尔 м 混写的 Gemini 压成 geini, 都会绕过守卫
/// 拿到连接码 (wuse F1/F2)。
String _foldUnicodeOnce(String raw) {
  final StringBuffer out = StringBuffer();
  for (final int rune in raw.runes) {
    if (rune >= 0xFF01 && rune <= 0xFF5E) {
      out.writeCharCode(rune - 0xFEE0);
    } else if (rune == 0x3000) {
      out.writeCharCode(0x20);
    } else {
      out.write(unicodeFoldMap[rune] ?? String.fromCharCode(rune));
    }
  }
  return out.toString();
}

/// 折叠迭代到不动点 (wuse F1/F2 修复要求): 折叠产物若仍含可折
/// 码点 (如组合序列/嵌套兼容形), 继续折, 上限 4 轮防环。
String _foldUnicode(String raw) {
  String current = raw;
  for (int i = 0; i < 4; i++) {
    final String next = _foldUnicodeOnce(current);
    if (next == current) break;
    current = next;
  }
  return current;
}

String _compactSlug(String? raw) => _foldUnicode(raw ?? '')
    .trim()
    .toLowerCase()
    .replaceAll(RegExp(r'[^a-z0-9]'), '');

/// ASCII 内部视觉等价折叠 (wuse F1/F2): sans-serif UI 字体下
/// 相邻 `rn` 极易读作 `m` (Gernini 读作 Gemini), 大写 I / 小写
/// l / 数字 1 同为无点竖笔互混淆 (PerpIexity、Perp1exity、
/// gemin1)。单字符同形表只处理非 ASCII 码点, 覆盖不到这两类,
/// 故紧凑形匹配前再折一层: `rn` -> `m`, `l`/`1` -> `i`,
/// `0` -> `o` (竖线类 |/¦/｜/❘ 等已在折叠表折 l)。
/// 候选与目标 (目录 id/名字/别名) 同口径折叠后再比, 合法
/// rn 名字 (Ernest、Gernot) 折叠后不拼作目标名, 照常放行。
String _equivalenceFold(String compact) {
  String current = compact;
  for (int i = 0; i < 4; i++) {
    final String next = current
        .replaceAll('rn', 'm')
        .replaceAll('l', 'i')
        .replaceAll('1', 'i')
        .replaceAll('0', 'o');
    if (next == current) break;
    current = next;
  }
  return current;
}

/// 最终 slug/agent_id/名字是否命中本体未支持产品 (Gemini/Perplexity)。
/// 按紧凑形判定: 等于目录 id/别名, 或以 id 开头 (gemini2、
/// gemini-agent、perplexity-ai 的 slug 都命中), 分隔符/大小写
/// 变体绕不过。null/空不命中: 空名由 canGenerateConnectCodeFor
/// 与各弹窗的名字必填单独 fail-closed, 不在这里误报「不支持」。
bool isBodyUnsupportedSlug(String? raw) {
  final String compact = _equivalenceFold(_compactSlug(raw));
  if (compact.isEmpty) return false;
  for (final String alias in _bodyUnsupportedAliases.keys) {
    if (_equivalenceFold(_compactSlug(alias)) == compact) return true;
  }
  for (final ConnectableAgentDef def in connectableAgentCatalog) {
    if (def.isBodyUnsupported &&
        compact.startsWith(_equivalenceFold(_compactSlug(def.id)))) {
      return true;
    }
  }
  return false;
}

ConnectableAgentDef? _defForVendor(String vendor) {
  final String compact = _equivalenceFold(_compactSlug(vendor));
  String? alias;
  for (final MapEntry<String, String> entry
      in _bodyUnsupportedAliases.entries) {
    if (_equivalenceFold(_compactSlug(entry.key)) == compact) {
      alias = entry.value;
      break;
    }
  }
  for (final ConnectableAgentDef def in connectableAgentCatalog) {
    if (_equivalenceFold(_compactSlug(def.id)) == compact ||
        _equivalenceFold(_compactSlug(def.name)) == compact ||
        def.id == alias) {
      return def;
    }
  }
  return null;
}

/// 生成连接码的单一入口守卫: 所有入口 (指引弹窗、通用注册弹窗
/// 含已注册分支、设置页连接码弹窗、批准页待接入成员) 发请求前
/// 都按最终 vendor/agentId/name/product 调它, 任一命中本体未
/// 支持即不发请求。fail-closed: 显式给了 vendor 却不在目录里
/// (未知 vendor) 不放行; vendor/agentId/name/product 全空
/// (空名自报) 不放行。vendor 为空但名字/slug 明确的通用成员
/// 照常放行 (如 xuse), 名字命中 Gemini/Perplexity 才拦。
bool canGenerateConnectCodeFor({
  String? vendor,
  String? agentId,
  String? name,
  String? product,
}) {
  final String v = (vendor ?? '').trim();
  if (v.isNotEmpty) {
    final ConnectableAgentDef? def = _defForVendor(v);
    if (def == null || !def.canGenerateConnectCode) return false;
  }
  if (isBodyUnsupportedSlug(agentId) ||
      isBodyUnsupportedSlug(name) ||
      isBodyUnsupportedSlug(product)) {
    return false;
  }
  final bool hasIdentity = v.isNotEmpty ||
      (agentId ?? '').trim().isNotEmpty ||
      (name ?? '').trim().isNotEmpty ||
      (product ?? '').trim().isNotEmpty;
  return hasIdentity;
}

/// 名字/产品是否命中本体产品 (nativeOnly): 这类产品连接码由主人
/// 本人激活, 不发指令包给产品 (main/approvals 指令包调用点拦截)。
bool isNativeOnlyProduct(String? raw) {
  final String compact = _equivalenceFold(_compactSlug(raw));
  if (compact.isEmpty) return false;
  for (final ConnectableAgentDef def in connectableAgentCatalog) {
    if (def.nativeOnly &&
        (compact == _equivalenceFold(_compactSlug(def.id)) ||
            compact == _equivalenceFold(_compactSlug(def.name)))) {
      return true;
    }
  }
  return false;
}
