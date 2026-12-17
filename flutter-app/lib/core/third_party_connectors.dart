import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'config.dart';
import 'l10n.dart';

/// 第三方连接器 (GitHub / Crosswalk / Google Workspace 等)。
///
/// 安全边界 (硬规矩):
/// - 密钥只存本机安全存储 (flutter_secure_storage, Windows 上走
///   DPAPI), 绝不发给 Hub、绝不进日志/报错文案、绝不回显明文。
/// - 连接 = 先拿密钥向对方官方接口验一次 (whoami), 验通才落盘;
///   验不通不保存, 报错只说原因类别, 不带密钥与响应原文。
/// - 断开 = 删掉本地密钥与连接记录, 不留残留。
/// - 同一连接器可连多个账号: 每账号独立条目、独立密钥、独立断开;
///   同一账号重连只更新它自己的密钥, 不覆盖别的账号。
/// - Google Workspace / Gmail 支持官方 OAuth 一键登录 (loopback PKCE,
///   只读起步), Notion 支持官方 OAuth 一键登录 (固定 localhost 回调,
///   见 notion_oauth.dart), 令牌包只存本机; 也保留粘贴访问
///   令牌备路, 旧连接兼容不迁移。Slack 走令牌直连官方探活接口。
/// - 邮箱连接器当前只做连接与账号状态: 令牌不发 Hub, agent 还不能
///   经 Octopus 读邮件, 页面文案如实标注, 不冒充已打通。
/// - 通讯类 (Discord / Telegram / WhatsApp / Zoom / Microsoft 365 /
///   Outlook / Teams, Slack 已有) 只走官方 API / OAuth: Discord 与
///   Telegram 是官方 Bot API (连 Bot, 不是个人账号, 不碰 self-bot /
///   逆向协议), WhatsApp 是 Meta 官方 Cloud API (Business 平台,
///   不是个人 WhatsApp), Zoom 是官方 OAuth 访问令牌, Microsoft
///   三家是 Microsoft Graph 访问令牌。当前只做连接与账号状态,
///   agent 还不能经 Octopus 收发消息, 文案如实标注。
/// - 新通讯类暂不放品牌 logo (没有合规的官方资产就不放, 页面用
///   默认图标), 后续拿到官方资产再补。通讯类校验必须同时解析到
///   label 与稳定账号 id 才落盘 (200 坏形状 fail-closed), 去重
///   以稳定 id 为键, 与第 2/5 批同口径。
/// - 第 2 批协作 (Dropbox/Airtable/Jira/Linear/Asana/Trello/GitLab/
///   Figma) 走各家官方 API + 用户自带令牌校验; Jira 需站点+邮箱+
///   令牌、Trello 需 API Key+Token, 按 keyHelp 的格式整串粘贴,
///   整串只存本机安全存储。Canva 官方 Connect API/MCP 只走 OAuth
///   且需先注册 Developer Portal 应用, 无个人密钥自带路, 标
///   comingSoon, 不收 client secret。第 2 批 8 家校验必须解析到
///   稳定账号 id 才落盘 (200+坏形状 fail-closed), 去重以稳定 id
///   为键, label 只作展示 (同名不覆盖, 改名不重复)。新 9 家暂不放品牌 logo
///   (官方合规资产未逐家核准前宁可不放, 页面用默认图标)。
/// - 第 5 批 AI 媒体 (ElevenLabs/Kling/Replicate/Hugging Face)
///   同样必须解析到稳定 id 才落盘 (user_id / AccessKey 哈希 /
///   username / name), 展示名回退 (套餐/name/fullname/email)
///   只作展示绝不作身份; Runway 官方无稳定 id、Suno 无官方
///   公开 API, 均标 comingSoon, 已存条目仍可列出逐个删除。
/// - 第 6 批 AI/社交: 模型 API (OpenAI/Anthropic/Grok/Perplexity)
///   只是模型凭据, 不是 agent 本体连接, 不带历史会话/任务; Gemini
///   同口径且旧定义只留清理, 不进目录。社交平台无官方自带密钥
///   直连路的 (X/Instagram/TikTok/LinkedIn/Reddit) 只占位标注官方
///   OAuth 即将支持, 不收账号密码、不碰非官方令牌; YouTube 复用
///   Google 官方 OAuth 只读登录, 去重认频道 id (同邮箱不同频道
///   是不同条目, 邮箱相交不得越过频道冲突合并)。无合规官方
///   logo 资产的新条目不放 logo。

enum ThirdPartyAuthKind {
  /// 填密钥/令牌即可真连 (已实现校验)。
  apiKey,

  /// 入口先占位, 还不能连。
  comingSoon,
}

class ThirdPartyConnectorDef {
  const ThirdPartyConnectorDef({
    required this.id,
    required this.name,
    required this.description,
    required this.authKind,
    this.keyHint = '',
    this.keyHelp = '',
    this.logoAsset,
    this.googleSignIn = false,
    this.notionSignIn = false,
    this.googleScope = '',
    this.labelIsIdentity = true,
  });

  final String id;
  final String name;
  final String description;
  final ThirdPartyAuthKind authKind;

  /// 密钥输入框提示 (如去哪里拿密钥), 不含任何真实密钥。
  final String keyHint;
  final String keyHelp;

  /// 官方品牌 logo 资产路径 (assets/connectors/), 深色底可辨。
  final String? logoAsset;

  /// 支持「用 Google 登录连接」一键登录 (Google Workspace / Gmail)。
  final bool googleSignIn;

  /// 支持「用 Notion 登录连接」一键登录 (Notion 官方 OAuth)。
  final bool notionSignIn;

  /// Google 一键登录申请的权限范围 (空 = Workspace 全套只读;
  /// Gmail 只申请 gmail.readonly)。
  final String googleScope;

  /// 校验返回的 label 本身是不是账号身份: 模型 API 的「可用模型
  /// N 个」、YouTube 频道名都不是 (同名/改名会误覆盖或重复),
  /// 这类家去重只认稳定身份/同一把密钥, label 只作展示。
  final bool labelIsIdentity;

  bool get canConnect => authKind == ThirdPartyAuthKind.apiKey;
}

/// 可添加的第三方连接目录。顺序即页面展示顺序。
/// agent 产品 (Gemini/Antigravity/Manus/Cue 等) 不在这里, 见
/// connectable_agents.dart 的 Agents 页目录。
List<ThirdPartyConnectorDef> get thirdPartyConnectorCatalog =>
    <ThirdPartyConnectorDef>[
  ThirdPartyConnectorDef(
    id: 'github',
    logoAsset: 'assets/connectors/logo-github.png',
    name: 'GitHub',
    description: tr('仓库、Issue 与 PR'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Personal Access Token',
    keyHelp: tr('在 GitHub 设置里生成 Personal Access Token 后粘贴到这里。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'crosswalk',
    logoAsset: 'assets/connectors/logo-crosswalk.png',
    name: 'Crosswalk',
    description: tr('消息板、任务与共享文件'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Crosswalk API 密钥'),
    keyHelp: tr('在 Crosswalk 的密钥页生成 API 密钥后粘贴到这里。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'google-workspace',
    logoAsset: 'assets/connectors/logo-google-workspace.png',
    name: 'Google Workspace',
    description: tr('Gmail、Calendar 与 Drive'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Google OAuth 访问令牌 (备路)'),
    googleSignIn: true,
    keyHelp:
        tr('推荐点「用 Google 登录连接」: 在浏览器登录 Google 账号即可, ') +
        tr('申请的权限是 Drive、Gmail、Calendar 只读, 连上显示邮箱, ') +
        tr('可再连第二个 Google 账号。也可以粘贴 Google OAuth 访问令牌 ') +
        tr('(access token) 连接: 可用 gcloud auth print-access-token 获取, ') +
        tr('有效期较短, 过期后重新粘贴。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'gmail',
    logoAsset: 'assets/connectors/logo-gmail.png',
    name: 'Gmail',
    description: tr('Google 邮箱 (只读)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Google OAuth 访问令牌 (备路)'),
    googleSignIn: true,
    googleScope: 'openid email profile '
        'https://www.googleapis.com/auth/gmail.readonly',
    keyHelp:
        tr('推荐点「用 Google 登录连接」: 在浏览器登录 Google 账号即可, ') +
        tr('只申请 Gmail 只读权限, 连上显示邮箱, 可再连第二个 Google 账号。') +
        tr('也可以粘贴 Google OAuth 访问令牌 (access token) 连接, ') +
        tr('有效期较短, 过期后重新粘贴。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读邮件。'),
  ),
  ThirdPartyConnectorDef(
    id: 'notion',
    logoAsset: 'assets/connectors/logo-notion.png',
    name: 'Notion',
    description: tr('页面与数据库'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Notion Integration 令牌 (备路)'),
    notionSignIn: true,
    keyHelp:
        tr('推荐点「用 Notion 登录连接」: 在浏览器登录 Notion 并选要共享的') +
        tr('工作区和页面即可, 可再连第二个工作区。也可以粘贴令牌连接: ') +
        tr('在 notion.so/my-integrations 新建 integration, 复制 ') +
        tr('Internal Integration Secret 粘贴到这里; 再到要用的 Notion 页面 ') +
        tr('右上角「...」>「连接」里把这个 integration 加上。') +
        tr('已粘贴连接的账号不受影响, 继续可用。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'slack',
    logoAsset: 'assets/connectors/logo-slack.png',
    name: 'Slack',
    description: tr('频道消息'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Slack Bot / User 令牌'),
    keyHelp:
        tr('在 api.slack.com/apps 新建 app, 在 OAuth & Permissions ') +
        tr('里把 app 装到工作区, 复制 Bot User OAuth Token (xoxb- 开头) ') +
        tr('或 User OAuth Token 粘贴到这里。') +
        tr('官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'discord',
    name: 'Discord',
    description: tr('服务器频道消息 (Bot)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Discord Bot Token',
    keyHelp:
        tr('在 discord.com/developers/applications 新建应用, 在 Bot 页复制 Bot Token 粘贴到这里, 并把 Bot 邀请进服务器。') +
        tr('不要粘贴个人账号 token。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'telegram',
    name: 'Telegram',
    description: tr('Bot 消息 (官方 Bot API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Telegram Bot Token (@BotFather)'),
    keyHelp:
        tr('在 Telegram 里找 @BotFather 用 /newbot 建 Bot, 复制它给的 Bot Token 粘贴到这里。') +
        tr('这是官方 Bot API, 连的是 Bot 不是个人账号。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'whatsapp',
    name: 'WhatsApp',
    description: tr('WhatsApp Business (Meta Cloud API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'phone_number_id:access_token',
    keyHelp:
        tr('走 Meta 官方 WhatsApp Cloud API (Business 平台), 不是个人 WhatsApp 账号。') +
        tr('在 Meta 开发者后台 WhatsApp > API Setup 拿到 Phone Number ID 和访问令牌 (建议系统用户长期令牌, 权限 whatsapp_business_messaging / whatsapp_business_management), 按 phone_number_id:access_token 格式粘贴。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'zoom',
    name: 'Zoom',
    description: tr('会议与用户 (OAuth)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Zoom OAuth 访问令牌'),
    keyHelp:
        tr('在 marketplace.zoom.us 建 Server-to-Server OAuth 或 OAuth 应用, 用它换到的 OAuth 访问令牌粘贴到这里。') +
        tr('应用需带读用户权限: Server-to-Server 用 user:read:admin, 用户级 OAuth 用 user:read:user。') +
        tr('访问令牌约 1 小时过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'microsoft-365',
    name: 'Microsoft 365',
    description: tr('Microsoft Graph 账号'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (User.Read)'),
    keyHelp:
        tr('粘贴 Microsoft Graph 访问令牌 (至少 User.Read), 可在 Microsoft Entra 应用或 Graph Explorer 里获取。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'outlook',
    name: 'Outlook',
    description: tr('Microsoft 邮箱 (Graph)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (Mail.ReadBasic)'),
    keyHelp:
        tr('粘贴带 Mail.ReadBasic 和 User.Read 的 Microsoft Graph 访问令牌, 可在 Microsoft Entra 应用或 Graph Explorer 里获取。') +
        tr('连接校验只探收件箱文件夹, 只证明 Mail.ReadBasic, 不证明能读邮件正文或附件。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读邮件。'),
  ),
  ThirdPartyConnectorDef(
    id: 'microsoft-teams',
    name: 'Microsoft Teams',
    description: tr('团队与频道 (Graph)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (Team.ReadBasic.All)'),
    keyHelp:
        tr('粘贴带 Team.ReadBasic.All 和 User.Read 的 Microsoft Graph 访问令牌, 需要工作/学校账号。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'openai-api',
    name: 'OpenAI API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('OpenAI API 密钥'),
    keyHelp: tr('在 platform.openai.com 的 API keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'anthropic-api',
    name: 'Anthropic API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Anthropic API 密钥'),
    keyHelp: tr('在 console.anthropic.com 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'grok-api',
    name: 'Grok API (xAI)',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Grok API 密钥'),
    keyHelp: tr('在 console.x.ai 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'perplexity-api',
    name: 'Perplexity API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Perplexity API 密钥'),
    keyHelp: tr('在 console.perplexity.ai 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'youtube',
    name: 'YouTube',
    description: tr('频道与视频 (只读)'),
    authKind: ThirdPartyAuthKind.apiKey,
    // 频道名非唯一、可改名, 只是展示; 去重认频道 id / 邮箱身份。
    labelIsIdentity: false,
    keyHint: tr('Google OAuth 访问令牌 (备路)'),
    googleSignIn: true,
    googleScope: 'openid email profile '
        'https://www.googleapis.com/auth/youtube.readonly',
    keyHelp:
        tr('推荐点「用 Google 登录连接」: 在浏览器登录 Google 账号即可, ') +
        tr('只申请 YouTube 只读权限, 连上显示邮箱, 可再连第二个 Google 账号。') +
        tr('也可以粘贴 Google OAuth 访问令牌 (access token) 连接, ') +
        tr('有效期较短, 过期后重新粘贴。') +
        tr('粘贴令牌校验需要该 Google Cloud 项目已启用 YouTube Data API v3。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'x',
    name: 'X',
    description: tr('帖子与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'instagram',
    name: 'Instagram',
    description: tr('帖子与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'tiktok',
    name: 'TikTok',
    description: tr('视频与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'linkedin',
    name: 'LinkedIn',
    description: tr('动态与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'reddit',
    name: 'Reddit',
    description: tr('帖子与社区 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'dropbox',
    name: 'Dropbox',
    description: tr('文件与共享文件夹'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Dropbox 访问令牌'),
    keyHelp:
        tr('在 dropbox.com/developers/apps 新建 app, 在 app 的 Settings ') +
        tr('页用 Generated access token 生成访问令牌后粘贴到这里。') +
        tr('这种令牌短期有效 (约 4 小时), 过期后重新生成再粘贴; ') +
        tr('官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'airtable',
    name: 'Airtable',
    description: tr('表格数据库与记录'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Airtable Personal Access Token'),
    keyHelp:
        tr('在 airtable.com/create/tokens 创建 Personal Access Token, ') +
        tr('勾选需要的权限和 base (建议含 user.email:read, 连上显示邮箱) ') +
        tr('后粘贴到这里。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'jira',
    name: 'Jira',
    description: tr('项目、Issue 与看板 (Jira Cloud)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('站点|邮箱|API 令牌'),
    keyHelp:
        tr('在 id.atlassian.com/manage-profile/security/api-tokens ') +
        tr('创建 API 令牌, 按「站点|邮箱|API 令牌」格式粘贴, 如 ') +
        tr('your-site.atlassian.net|you@example.com|令牌。') +
        tr('只支持 Jira Cloud (atlassian.net 站点); ') +
        tr('整串只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'linear',
    name: 'Linear',
    description: tr('Issue、项目与周期'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Linear Personal API Key'),
    keyHelp:
        tr('在 Linear 的 Settings > Account > Security & access ') +
        tr('里创建 Personal API Key 后粘贴到这里。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'asana',
    name: 'Asana',
    description: tr('任务与项目'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Asana Personal Access Token'),
    keyHelp:
        tr('在 Asana 的 My settings > Apps > Manage Developer Apps ') +
        tr('里 Create new token, 复制 Personal Access Token 粘贴到这里。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'trello',
    name: 'Trello',
    description: tr('看板、列表与卡片'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('API Key|Token'),
    keyHelp:
        tr('在 trello.com/power-ups/admin 新建 Power-Up 拿到 API Key, ') +
        tr('再在同一页生成 Token, 按「API Key|Token」格式粘贴。') +
        tr('校验时按 Trello 官方方式把 Key 与 Token 发给 api.trello.com; ') +
        tr('整串只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'gitlab',
    name: 'GitLab',
    description: tr('仓库、Issue 与 MR (gitlab.com)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('GitLab Personal Access Token'),
    keyHelp:
        tr('在 gitlab.com/-/user_settings/personal_access_tokens ') +
        tr('创建 Personal Access Token (建议勾 read_api) 后粘贴到这里。') +
        tr('只支持 gitlab.com, 自建实例后续支持。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'figma',
    name: 'Figma',
    description: tr('设计文件与评论'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Figma Personal Access Token'),
    keyHelp:
        tr('在 Figma 的 Settings > Security > Personal access tokens ') +
        tr('里生成令牌 (建议勾 current_user:read) 后粘贴到这里。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'canva',
    name: 'Canva',
    description: tr('设计与品牌模板 (官方 OAuth 待接入)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp:
        tr('Canva 官方 Connect API 与 MCP 只走 OAuth, 没有个人 API ') +
        tr('密钥自带路; 需要先在 Developer Portal 注册应用并配置回调 ') +
        tr('才能一键登录, 接入前还不能连接, 不要把 client secret 填进来。'),
  ),
  // AI 媒体第 5 批: 只走官方 API 探活校验, 官方 logo 未合规
  // 打包前不放图, 页面用默认图标。
  // Runway 官方 organization 响应没有稳定账号 id, 剩余额度是可变
  // 业务属性不能当账号身份 (多账号会互相覆盖/重复), 官方给出
  // 稳定 id 前先占位即将支持; 已存条目仍可列出逐个删除 (见 _connection)。
  ThirdPartyConnectorDef(
    id: 'runway',
    name: 'Runway',
    description: tr('AI 视频生成 (官方 API 无稳定账号标识, 暂未开放连接)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('Runway 官方 organization 接口不返回稳定账号标识, ') +
        tr('剩余额度会变, 不能用来区分多个账号; 为免多账号互相覆盖, ') +
        tr('这里先占位, 官方提供稳定标识后再开放连接。') +
        tr('此前已连接的条目仍在下方列出, 可逐个断开删除。'),
  ),
  ThirdPartyConnectorDef(
    id: 'elevenlabs',
    name: 'ElevenLabs',
    description: tr('AI 配音与语音生成 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('ElevenLabs API 密钥'),
    keyHelp: tr('在 elevenlabs.io 的 API Keys 页生成密钥后粘贴到这里, ') +
        tr('连接时用官方 user 接口校验。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'suno',
    name: 'Suno',
    description: tr('AI 音乐生成 (官方公开 API 未开放)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('Suno 官方 API 目前只有 platform.suno.com 合作方内测, ') +
        tr('没有公开文档和自助密钥, 这里先占位; ') +
        tr('不接非官方逆向接口, 官方公开后再开放连接。'),
  ),
  ThirdPartyConnectorDef(
    id: 'kling',
    name: 'Kling',
    description: tr('AI 视频生成 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'AccessKey:SecretKey',
    keyHelp: tr('在 Kling 开发者后台拿到 Access Key 和 Secret Key 后, ') +
        tr('按 AccessKey:SecretKey 的格式粘贴到这里 (中间一个英文冒号), ') +
        tr('连接时本机按官方规则签 JWT 再校验, 不发给第三方。') +
        tr('密钥只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'replicate',
    name: 'Replicate',
    description: tr('AI 模型运行平台 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Replicate API 令牌'),
    keyHelp: tr('在 replicate.com 的 API tokens 页生成令牌后粘贴到这里, ') +
        tr('连接时用官方 account 接口校验并显示账号名。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
  ThirdPartyConnectorDef(
    id: 'hugging-face',
    name: 'Hugging Face',
    description: tr('模型与数据集平台 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Hugging Face 访问令牌'),
    keyHelp: tr('在 huggingface.co/settings/tokens 生成访问令牌后粘贴到这里, ') +
        tr('只读任务用 Read 令牌即可, 连接时用官方 whoami 接口校验。') +
        tr('令牌只存在这台电脑的安全存储里, 不会发给 Hub。'),
  ),
];

/// Gemini 模型 API 密钥旧定义 (仅清理): Gemini 本体未支持, API 密钥
/// 只是模型凭据, 不是 agent 本体连接。Agents 页已移除填 key 入口,
/// 本定义只保留给已存密钥的读回/删除, 不进连接器目录。
ThirdPartyConnectorDef geminiApiKeyDef = ThirdPartyConnectorDef(
  id: 'gemini',
  logoAsset: 'assets/vendor/logo-gemini.png',
  name: 'Gemini',
  description: tr('Gemini 本体未支持: API 密钥只是模型凭据 (旧入口仅清理)'),
  authKind: ThirdPartyAuthKind.apiKey,
  labelIsIdentity: false,
  keyHint: tr('Gemini API 密钥'),
  keyHelp: tr('Gemini API 密钥只是模型凭据, 不带历史会话/任务, ') +
      tr('不是 Gemini 本体连接。旧入口已移除, 这里只清理已存密钥。'),
);

ThirdPartyConnectorDef? thirdPartyDefById(String id) {
  for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
    if (def.id == id) return def;
  }
  return null;
}

/// 一个已连接账号的可见状态。绝不携带密钥本身。
class ThirdPartyAccount {
  const ThirdPartyAccount({
    required this.accountId,
    this.accountLabel,
    this.stableId,
    this.identities = const <String>[],
    this.connectedAt,
    this.baseUrl,
  });

  /// 本机生成的账号条目 id (只用于区分条目与存密钥, 不是对方账号 id)。
  final String accountId;

  /// 校验时对方返回的账号标识 (GitHub 登录名 / 工作区名 / 邮箱等),
  /// 只用于展示"连的是谁", 不是密钥。
  final String? accountLabel;

  /// 对方官方账号的稳定 id (如 Dropbox account_id / Jira
  /// 站点|accountId), 只作去重键, 不是密钥。旧记录可为空,
  /// 重连时按 label 唯一匹配迁移补上。
  final String? stableId;

  /// 稳定账号身份集合 (带命名空间, 如 youtube-channel:UC... /
  /// email:you@example.com): 一个账号可由多条路认出 (一键登录
  /// 认邮箱+频道, 粘贴令牌只认频道), 任一相交即同账号合并,
  /// 但排他命名空间 (youtube-channel) 双方都有且不相交时是
  /// 不同账号, 其余相交不得越过冲突合并。旧记录可为空。
  final List<String> identities;
  final DateTime? connectedAt;
  final String? baseUrl;

  String get displayLabel {
    final String? label = accountLabel;
    if (label != null && label.trim().isNotEmpty) return label.trim();
    final String? url = baseUrl;
    if (url != null && url.trim().isNotEmpty) return url.trim();
    return tr('账号');
  }
}

/// 一家第三方连接器的可见状态: 可含多个已连接账号。
class ThirdPartyConnection {
  const ThirdPartyConnection({
    required this.def,
    this.accounts = const <ThirdPartyAccount>[],
    this.hasStoredResidue = false,
  });

  final ThirdPartyConnectorDef def;
  final List<ThirdPartyAccount> accounts;

  /// 账号列表为空, 但本机仍有原始记录 (账号索引损坏/非 List, 或
  /// per-account/旧单账号密钥键残留)。清理入口必须凭它可见,
  /// 不能只看 [connected], 否则索引一坏已存密钥就删不掉。
  final bool hasStoredResidue;

  bool get connected => accounts.isNotEmpty;
  bool get comingSoon => !def.canConnect;

  /// 第一个账号的标识 (旧单账号展示兼容)。
  String? get accountLabel =>
      accounts.isEmpty ? null : accounts.first.accountLabel;
  DateTime? get connectedAt =>
      accounts.isEmpty ? null : accounts.first.connectedAt;
  String? get baseUrl => accounts.isEmpty ? null : accounts.first.baseUrl;
}

/// 连接失败 (文案可直接给用户看, 不含密钥与响应原文)。
class ThirdPartyConnectException implements Exception {
  const ThirdPartyConnectException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// 密钥存储抽象: 生产走 flutter_secure_storage, 测试用内存实现。
abstract class SecretStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);

  /// 全部键名 (只要名字, 不回值): 账号索引损坏时枚举 per-account
  /// 密钥键做清理, 否则孤儿密钥无从删除。
  Future<List<String>> keys();
}

class FlutterSecureSecretStore implements SecretStore {
  FlutterSecureSecretStore([FlutterSecureStorage? storage])
    : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);

  @override
  Future<List<String>> keys() async =>
      (await _storage.readAll()).keys.toList();
}

/// 校验通过的账号身份: [label] 只作展示, [stableId] 与
/// [identities] 作去重键 (identities 可为空 = 身份定不了,
/// 去重不得靠 label 猜)。
class ThirdPartyVerifiedIdentity {
  const ThirdPartyVerifiedIdentity({
    this.label,
    this.stableId,
    this.identities = const <String>[],
  });

  final String? label;
  final String? stableId;
  final List<String> identities;
}

/// 第 6 批校验结果的旧名 (与 [ThirdPartyVerifiedIdentity] 同一类型,
/// stableId 与 identities 两套去重键在同一规范化层共存)。
typedef ThirdPartyVerifiedAccount = ThirdPartyVerifiedIdentity;

/// Unicode Cf 格式控制符全集 (零宽/BOM/bidi/软连字符等,
/// wuse #317 m5): 规范化层一处定义, label 清洗/stable id
/// 清洗/凭据预检/通讯 label 净化共用同一集合, 不各自维护
/// 覆盖面 (漂移即漏检)。合法账号名/令牌不含 Cf; label 里
/// 剥掉只影响展示, 不拒绝连接 (合法路径零误拦)。
const String _formatControlPattern =
    r'\u00AD\u061C\u180E\u200B-\u200F\u202A-\u202E'
    r'\u2060-\u2064\u2066-\u206F\uFEFF\uFFF9-\uFFFB';

final RegExp _labelBadChars =
    RegExp(r'[\u0000-\u001F\u007F-\u009F' + _formatControlPattern + ']');
final RegExp _stableBadChars = RegExp(
  r'[\s\u0000-\u001F\u007F-\u009F' + _formatControlPattern + ']',
);

bool _isFormatControlRune(int rune) =>
    rune == 0x00AD ||
    rune == 0x061C ||
    rune == 0x180E ||
    (rune >= 0x200B && rune <= 0x200F) ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2060 && rune <= 0x2064) ||
    (rune >= 0x2066 && rune <= 0x206F) ||
    rune == 0xFEFF ||
    (rune >= 0xFFF9 && rune <= 0xFFFB);

/// label 清洗: 控制/Cf 格式字符换空格, 空白折叠, 上限 128
/// 个字符 (按 runes 截, 不劈代理对); 清完为空返回 null。
String? cleanThirdPartyLabel(String? raw) {
  if (raw == null) return null;
  String cleaned = raw.replaceAll(_labelBadChars, ' ');
  cleaned = cleaned.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (cleaned.isEmpty) return null;
  if (cleaned.runes.length > 128) {
    cleaned = String.fromCharCodes(cleaned.runes.take(128)).trim();
  }
  return cleaned.isEmpty ? null : cleaned;
}

/// 稳定 id 清洗: 空白/控制/零宽/BOM 一律视为无效 (返回 null),
/// 不做修剪后接受, 防幽灵身份与去重键分叉。
String? cleanThirdPartyStableId(String? raw) {
  if (raw == null) return null;
  if (raw.isEmpty || raw.length > 256) return null;
  if (raw.contains(_stableBadChars)) {
    return null;
  }
  return raw;
}

/// 旧构建 identity 存储键回退: 只认真稳定 id 格式。未合入的
/// 第 5 批旧构建对 Replicate/Hugging Face 把展示值 (name/
/// fullname/email) 写进了 identity, 无条件回退会让同显示名的
/// 异账号按 stableId 命中并覆盖旧条目密钥 (wuse B3)。只有
/// ElevenLabs (elevenlabs:user:<user_id>) 与 Kling
/// (kling:ak:sha256:<64 位小写 hex>) 的旧 identity 是真稳定
/// id 且带家族前缀; 其余家族/格式一律当无 stableId, 旧条目
/// 走凭据证明收编 (同密钥/AK 哈希), 换密钥则新增条目、旧
/// 条目保留可删, 不丢数据。跨家族前缀同样不认。
String? legacyIdentityStableId(String defId, String? raw) {
  final String? value = cleanThirdPartyStableId(raw);
  if (value == null) return null;
  if (defId == 'elevenlabs') {
    const String prefix = 'elevenlabs:user:';
    return value.startsWith(prefix) && value.length > prefix.length
        ? value
        : null;
  }
  if (defId == 'kling') {
    return RegExp(r'^kling:ak:sha256:[0-9a-f]{64}$').hasMatch(value)
        ? value
        : null;
  }
  return null;
}

/// 身份集合规范化 (规范化层统一判定, 读索引/校验结果/显式
/// 落盘三路共用): 每条必须是带命名空间的干净字符串
/// (namespace:value, 无空白/控制/零宽/BOM, 不修剪后接受,
/// 防幽灵身份与去重键分叉); email 身份须是邮箱形状并统一
/// 小写; 坏形状条目直接丢弃 (fail-closed, 宁重复勿误覆盖),
/// 去重保序。非 List/嵌套形状整体当无身份。
List<String> cleanThirdPartyIdentities(Object? raw) {
  if (raw is! List) return const <String>[];
  final List<String> out = <String>[];
  for (final Object? item in raw) {
    if (item is! String) continue;
    final String? clean = cleanThirdPartyStableId(item);
    if (clean == null) continue;
    final int colon = clean.indexOf(':');
    if (colon <= 0 || colon == clean.length - 1) continue;
    final String namespace = clean.substring(0, colon);
    if (!RegExp(r'^[a-z][a-z0-9-]*$').hasMatch(namespace)) continue;
    String value = clean.substring(colon + 1);
    if (namespace == 'email') {
      value = value.toLowerCase();
      if (!RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(value)) {
        continue;
      }
    }
    final String identity = '$namespace:$value';
    if (!out.contains(identity)) out.add(identity);
  }
  return out;
}

/// 排他命名空间: 一个条目在该命名空间只能是一个账号
/// (YouTube 频道; stableId 由调用方以 stable: 前缀并入)。
/// 双方都有该命名空间身份且不相交 = 不同账号, 其余相交
/// (email/label/同密钥) 不得越过冲突合并 (A18: 同邮箱
/// 不同品牌频道一键连接不得互相覆盖)。
const Set<String> _exclusiveIdentityNamespaces = <String>{
  'youtube-channel',
  'stable',
};

bool _identityNamespacesConflict(
  Iterable<String> a,
  Iterable<String> b,
) {
  for (final String namespace in _exclusiveIdentityNamespaces) {
    final Set<String> inA = a
        .where((String e) => e.startsWith('$namespace:'))
        .toSet();
    if (inA.isEmpty) continue;
    final Set<String> inB = b
        .where((String e) => e.startsWith('$namespace:'))
        .toSet();
    if (inB.isNotEmpty && inA.intersection(inB).isEmpty) return true;
  }
  return false;
}

/// 凭据里不许有空白/控制/零宽/BOM 字符 (粘贴带入的隐形字符
/// 本地就拒, 不靠服务器报错)。
bool hasBadCredentialChars(String value) =>
    value.contains(_stableBadChars);

/// 拿密钥向对方验一次, 返回账号身份; 失败抛
/// [ThirdPartyConnectException]。
typedef ThirdPartyVerifier = Future<ThirdPartyVerifiedIdentity?> Function(
  ThirdPartyConnectorDef def,
  String key,
);

class ThirdPartyConnectorStore {
  ThirdPartyConnectorStore({SecretStore? secrets, ThirdPartyVerifier? verifier})
    : _secrets = secrets ?? FlutterSecureSecretStore(),
      _verifier = verifier ?? verifyThirdPartyKey;

  final SecretStore _secrets;
  final ThirdPartyVerifier _verifier;

  // 旧单账号存储键 (迁移用, 新连接不再写)。
  static String _keyKey(String id) => 'third_party_connector.$id.key';
  static String _labelKey(String id) => 'third_party_connector.$id.label';
  static String _atKey(String id) => 'third_party_connector.$id.connected_at';
  static String _urlKey(String id) => 'third_party_connector.$id.base_url';

  // 多账号存储: 索引 JSON + 每账号一把密钥。
  static String _accountsKey(String id) => 'third_party_connector.$id.accounts';
  static String _accountKeyKey(String id, String accountId) =>
      'third_party_connector.$id.account.$accountId.key';

  Future<List<ThirdPartyAccount>> _readAccounts(
    ThirdPartyConnectorDef def,
  ) async {
    final String? raw = await _secrets.read(_accountsKey(def.id));
    if (raw != null && raw.trim().isNotEmpty) {
      try {
        final Object? decoded = jsonDecode(raw);
        if (decoded is List) {
          return decoded
              .whereType<Map>()
              .map((Map<dynamic, dynamic> m) {
                String? text(String k) {
                  final Object? v = m[k];
                  return v is String && v.trim().isNotEmpty ? v.trim() : null;
                }

                final String? label = cleanThirdPartyLabel(text('label'));
                return ThirdPartyAccount(
                  accountId: text('id') ?? '',
                  accountLabel: label,
                  // 未合入的第 5 批旧构建把身份存在 identity
                  // 键下, 但 Replicate/HF 存的是展示值: 回退只
                  // 认带家族前缀的真稳定 id (见
                  // legacyIdentityStableId), 展示值绝不当身份。
                  // 下次写入只写 stableId, 同一条目原地迁移,
                  // 不产生双份记录。
                  stableId: cleanThirdPartyStableId(text('stableId')) ??
                      legacyIdentityStableId(def.id, text('identity')),
                  identities: _withDerivedIdentity(
                    def,
                    label,
                    cleanThirdPartyIdentities(m['identities']),
                  ),
                  connectedAt: DateTime.tryParse(text('at') ?? ''),
                  baseUrl: text('baseUrl'),
                );
              })
              .where((ThirdPartyAccount a) => a.accountId.isNotEmpty)
              .toList();
        }
      } catch (_) {
        return <ThirdPartyAccount>[];
      }
      return <ThirdPartyAccount>[];
    }
    // 旧单账号迁移: 有旧记录就合成一个账号条目展示, 密钥仍在旧键下,
    // 下次连接/断开时正式落进多账号索引。
    final String? key = await _secrets.read(_keyKey(def.id));
    final String? at = await _secrets.read(_atKey(def.id));
    final bool legacy = key != null && key.trim().isNotEmpty;
    if (!legacy) return <ThirdPartyAccount>[];
    final String? legacyLabel =
        cleanThirdPartyLabel(await _secrets.read(_labelKey(def.id)));
    return <ThirdPartyAccount>[
      ThirdPartyAccount(
        accountId: 'legacy',
        accountLabel: legacyLabel,
        identities:
            _withDerivedIdentity(def, legacyLabel, const <String>[]),
        connectedAt: DateTime.tryParse(at ?? ''),
        baseUrl: await _secrets.read(_urlKey(def.id)),
      ),
    ];
  }

  /// 旧条目无 identities 时的身份回填派生: YouTube 旧一键条目
  /// label 是邮箱 (当时即身份), 派生 email 身份供下次校验合并
  /// 回填频道 id; 旧粘贴条目 label 是频道名, 非身份, 不派生
  /// (宁重复勿误覆盖)。派生走同一规范化层校验邮箱形状。
  static List<String> _withDerivedIdentity(
    ThirdPartyConnectorDef def,
    String? label,
    List<String> identities,
  ) {
    if (identities.isNotEmpty || def.id != 'youtube') return identities;
    final String clean = (label ?? '').trim().toLowerCase();
    if (clean.isEmpty) return identities;
    return cleanThirdPartyIdentities(<String>['email:$clean']);
  }

  Future<void> _writeAccounts(
    ThirdPartyConnectorDef def,
    List<ThirdPartyAccount> accounts,
  ) {
    return _secrets.write(
      _accountsKey(def.id),
      jsonEncode(
        accounts
            .map(
              (ThirdPartyAccount a) => <String, Object?>{
                'id': a.accountId,
                if (a.accountLabel != null) 'label': a.accountLabel,
                if (a.stableId != null) 'stableId': a.stableId,
                if (a.identities.isNotEmpty) 'identities': a.identities,
                if (a.connectedAt != null)
                  'at': a.connectedAt!.toIso8601String(),
                if (a.baseUrl != null) 'baseUrl': a.baseUrl,
              },
            )
            .toList(),
      ),
    );
  }

  Future<void> _clearLegacy(ThirdPartyConnectorDef def) async {
    await _secrets.delete(_keyKey(def.id));
    await _secrets.delete(_labelKey(def.id));
    await _secrets.delete(_atKey(def.id));
    await _secrets.delete(_urlKey(def.id));
  }

  static String _accountKeyPrefix(String id) =>
      'third_party_connector.$id.account.';

  /// 账号列表为空时本机是否仍有原始记录: 索引键有内容 (含损坏/非
  /// List/全非 Map), 或任一密钥键 (旧单账号/per-account) 还在。
  /// 枚举失败不挡其余判定。
  Future<bool> _hasStoredResidue(
    ThirdPartyConnectorDef def,
    List<ThirdPartyAccount> accounts,
  ) async {
    if (accounts.isNotEmpty) return false;
    final String? raw = await _secrets.read(_accountsKey(def.id));
    if (raw != null && raw.trim().isNotEmpty && raw.trim() != '[]') {
      return true;
    }
    final String? legacyKey = await _secrets.read(_keyKey(def.id));
    if (legacyKey != null && legacyKey.trim().isNotEmpty) return true;
    try {
      final String prefix = _accountKeyPrefix(def.id);
      final List<String> allKeys = await _secrets.keys();
      return allKeys.any(
        (String k) => k.startsWith(prefix) && k.endsWith('.key'),
      );
    } catch (_) {
      return false;
    }
  }

  /// 按键名前缀删这家全部 per-account 密钥键: 索引损坏枚举不到
  /// 账号时靠它清孤儿。枚举失败不挡索引/旧键的删除 (best-effort)。
  Future<void> _deleteAccountKeysByPrefix(String id) async {
    try {
      final String prefix = _accountKeyPrefix(id);
      final List<String> allKeys = await _secrets.keys();
      for (final String k in allKeys) {
        if (k.startsWith(prefix) && k.endsWith('.key')) {
          await _secrets.delete(k);
        }
      }
    } catch (_) {
      // best-effort: 调用方继续删索引与旧键。
    }
  }

  Future<ThirdPartyConnection> _connection(
    ThirdPartyConnectorDef def,
  ) async {
    // comingSoon 只挡新增连接, 不挡存量条目的展示与逐个断开
    // 删除: 降级前已存的账号 (如 Runway) 不能变成看不见删不掉
    // 的孤儿密钥。readKey 仍对 comingSoon 返回 null。
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    return ThirdPartyConnection(
      def: def,
      accounts: accounts,
      hasStoredResidue: await _hasStoredResidue(def, accounts),
    );
  }

  /// 已移除连接器 (Magpie, 主人 2026-12-15 定) 的本机残留清理:
  /// 账号索引、每账号密钥与旧单账号键一起删, 不留孤儿密钥。
  Future<void> _purgeRemovedConnectors() async {
    for (final String id in <String>['magpie']) {
      final String? raw = await _secrets.read(_accountsKey(id));
      if (raw != null && raw.trim().isNotEmpty) {
        try {
          final Object? decoded = jsonDecode(raw);
          if (decoded is List) {
            for (final Object? item in decoded) {
              if (item is Map && item['id'] is String) {
                await _secrets.delete(
                  _accountKeyKey(id, item['id'] as String),
                );
              }
            }
          }
        } catch (_) {
          // 索引损坏也继续清其余键。
        }
      }
      // 索引损坏时枚举不到账号, 再按前缀扫一遍孤儿密钥键。
      await _deleteAccountKeysByPrefix(id);
      await _secrets.delete(_accountsKey(id));
      await _secrets.delete(_keyKey(id));
      await _secrets.delete(_labelKey(id));
      await _secrets.delete(_atKey(id));
      await _secrets.delete(_urlKey(id));
    }
  }

  /// 目录里每家的当前状态 (含各自的账号列表)。
  Future<List<ThirdPartyConnection>> listConnections() async {
    await _purgeRemovedConnectors();
    final List<ThirdPartyConnection> out = <ThirdPartyConnection>[];
    for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
      out.add(await _connection(def));
    }
    return out;
  }

  /// 单个定义的当前状态 (目录外定义如 Gemini API 密钥也可用)。
  Future<ThirdPartyConnection> connectionFor(
    ThirdPartyConnectorDef def,
  ) {
    return _connection(def);
  }

  /// 校验通过才保存; 新增一个账号条目, 同一账号 (标识+地址相同)
  /// 重连只更新它自己的密钥。校验失败什么都不落盘。
  Future<ThirdPartyConnection> connect(
    ThirdPartyConnectorDef def,
    String rawKey,
  ) async {
    if (!def.canConnect) {
      throw ThirdPartyConnectException(trf('{0} 即将支持, 还不能连接', <Object?>[def.name]));
    }
    final String trimmed = rawKey.trim();
    final String key =
        trimmed.isEmpty ? trimmed : normalizeThirdPartyCredential(def.id, trimmed);
    if (key.isEmpty) {
      throw ThirdPartyConnectException(tr('请先粘贴密钥'));
    }
    if (hasBadCredentialChars(key)) {
      throw ThirdPartyConnectException(
        trf('{0} 拒绝了这个密钥, 请确认密钥没填错、没过期', <Object?>[def.name]),
      );
    }
    final ThirdPartyVerifiedIdentity? identity = await _verifier(def, key);
    return _saveAccount(
      def,
      key,
      label: identity?.label,
      stableId: identity?.stableId,
      identities: identity?.identities ?? const <String>[],
    );
  }

  /// 已在别处完成校验的连接直接落盘 (如 Google 一键登录拿到的令牌包:
  /// secretValue 是令牌包 JSON, label 是邮箱)。多账号规则与 connect
  /// 相同: 同标识重连只更新自己的条目, 新账号新增条目。
  Future<ThirdPartyConnection> connectVerified(
    ThirdPartyConnectorDef def,
    String secretValue, {
    required String? label,
    String? stableId,
    List<String> identities = const <String>[],
  }) {
    if (!def.canConnect) {
      throw ThirdPartyConnectException(trf('{0} 即将支持, 还不能连接', <Object?>[def.name]));
    }
    if (def.id == 'youtube') {
      // YouTube 必须走 connectGoogleTokens: 先断言 readonly
      // scope 并校验频道, 不许绕过校验直接落盘。
      throw ThirdPartyConnectException(
        tr('YouTube 请用 Google 登录连接, 不能直接保存令牌'),
      );
    }
    if (secretValue.trim().isEmpty) {
      throw ThirdPartyConnectException(tr('没有拿到令牌, 请重试'));
    }
    return _saveAccount(
      def,
      secretValue.trim(),
      label: label,
      stableId: stableId,
      identities: identities,
    );
  }

  /// Google 一键登录落盘: YouTube 必须先断言 granted scope 含
  /// youtube.readonly, 再用 access token 走 channels?mine=true
  /// 官方校验, 验通才落盘; 失败抛错零落盘。Workspace/Gmail 沿用
  /// 既有行为 (令牌交换时已验身份, label 邮箱即身份)。
  Future<ThirdPartyConnection> connectGoogleTokens(
    ThirdPartyConnectorDef def, {
    required String accessToken,
    required String secretValue,
    required String? label,
    required String grantedScope,
  }) async {
    if (!def.canConnect) {
      throw ThirdPartyConnectException(
        trf('{0} 即将支持, 还不能连接', <Object?>[def.name]),
      );
    }
    if (secretValue.trim().isEmpty || accessToken.trim().isEmpty) {
      throw ThirdPartyConnectException(tr('没有拿到令牌, 请重试'));
    }
    String? cleanLabel = label;
    List<String> identities = const <String>[];
    if (def.id == 'youtube') {
      final Set<String> scopes = grantedScope
          .split(RegExp(r'\s+'))
          .where((String e) => e.isNotEmpty)
          .toSet();
      if (!scopes.contains(
        'https://www.googleapis.com/auth/youtube.readonly',
      )) {
        throw ThirdPartyConnectException(
          tr('没有拿到 YouTube 只读权限, 请重新登录并允许该权限'),
        );
      }
      final ThirdPartyVerifiedIdentity? channel =
          await _verifier(def, accessToken.trim());
      if (cleanLabel == null || cleanLabel.trim().isEmpty) {
        cleanLabel = channel?.label;
      }
      // 身份认频道 id + 邮箱: 任一相交可合并跨粘贴/一键两路,
      // 但频道冲突否决邮箱合并 (同邮箱不同品牌频道是不同
      // 条目, 见 _saveAccount); 两者都定不了时 identities
      // 为空, 新增不覆盖。邮箱身份走规范化层校验形状。
      identities = cleanThirdPartyIdentities(<String>[
        ...?channel?.identities,
        if (label != null && label.trim().isNotEmpty)
          'email:${label.trim().toLowerCase()}',
      ]);
    }
    return _saveAccount(
      def,
      secretValue.trim(),
      label: cleanLabel,
      identities: identities,
    );
  }

  /// 第 5 批四家 + 通讯类 7 家: 展示值 (套餐/显示名/全名/Bot 名)
  /// 不是身份, 必须带稳定 id 才落盘, 旧条目只认凭据证明收编,
  /// 不走 label 合并。
  static const Set<String> _stableIdentityConnectorIds = <String>{
    'elevenlabs',
    'kling',
    'replicate',
    'hugging-face',
    'discord',
    'telegram',
    'whatsapp',
    'zoom',
    'microsoft-365',
    'outlook',
    'microsoft-teams',
  };

  Future<ThirdPartyConnection> _saveAccount(
    ThirdPartyConnectorDef def,
    String key, {
    required String? label,
    String? stableId,
    List<String> identities = const <String>[],
  }) async {
    // 规范化层统一判定: label/stableId/identities 三路身份
    // 在这里一次清洗, 坏形状丢弃, 不在各调用方分叉。
    final String? cleanLabel = cleanThirdPartyLabel(label);
    final String? cleanStableId = cleanThirdPartyStableId(stableId);
    final List<String> cleanIdentities =
        cleanThirdPartyIdentities(identities);
    final bool requireStableId =
        _stableIdentityConnectorIds.contains(def.id);
    if (requireStableId && cleanStableId == null) {
      // fail-closed: 无稳定 id 什么都不落盘, 绝不回退展示值
      // 作身份 (同套餐/同显示名的异账号会互相覆盖丢密钥),
      // 也不静默新增。校验层 _requireStableIdentity 已先拦,
      // 这里兜住 connectVerified 等显式落盘路径。
      throw ThirdPartyConnectException(
        trf(
          '{0} 没有返回可区分账号的稳定标识, 为免多账号互相覆盖, 本次没有保存',
          <Object?>[def.name],
        ),
      );
    }
    final DateTime now = DateTime.now();
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    // 去重命中分四档, 排他命名空间冲突一票否决:
    // 1) 排他身份命中 (stableId 相同 / youtube-channel 相交);
    // 2) 凭据证明 (同一把密钥, 或 Kling AccessKey 哈希相同);
    // 3) 非排他身份相交 (email);
    // 4) labelIsIdentity 的 label 相同 (模型 API「可用模型 N
    //    个」、YouTube 频道名不是身份, 永不走这一档)。
    // 双方排他身份都有且不相交 = 不同账号 (A18 同邮箱不同
    // 频道 / 同名不同 stableId), 其余档相交不得越过冲突
    // 合并; 命中集内部互相冲突且无更强档区分时整档不合并
    // (宁重复勿误覆盖), 身份定不了且无命中时新增。
    final List<String> incomingExclusive = <String>[
      ...cleanIdentities,
      if (cleanStableId != null) 'stable:$cleanStableId',
    ];
    List<String> exclusiveOf(ThirdPartyAccount a) => <String>[
      ...a.identities,
      if (a.stableId != null) 'stable:${a.stableId}',
    ];
    final Set<int> exclusiveHits = <int>{};
    final Set<int> keyHits = <int>{};
    final Set<int> identityHits = <int>{};
    final List<int> labelCandidates = <int>[];
    for (int i = 0; i < accounts.length; i++) {
      final ThirdPartyAccount a = accounts[i];
      if (_identityNamespacesConflict(incomingExclusive, exclusiveOf(a))) {
        continue;
      }
      final bool stableHit =
          cleanStableId != null && a.stableId == cleanStableId;
      final Set<String> shared =
          a.identities.toSet().intersection(cleanIdentities.toSet());
      final bool channelHit = shared.any(
        (String e) => e.startsWith('youtube-channel:'),
      );
      if (stableHit || channelHit) {
        exclusiveHits.add(i);
      } else if (shared.isNotEmpty) {
        identityHits.add(i);
      }
      if (key.isNotEmpty) {
        // legacy 扫描镜像 readKey 解析序 (per-account 槽优先,
        // 旧单账号槽兜底), 见 _storedSecret (F1-b)。
        final String? stored = await _storedSecret(def, a);
        if (stored != null &&
            (stored == key ||
                (def.id == 'kling' &&
                    a.stableId == null &&
                    cleanStableId != null &&
                    klingStableId(stored) == cleanStableId))) {
          keyHits.add(i);
        }
      }
      if (def.labelIsIdentity &&
          !requireStableId &&
          cleanLabel != null &&
          a.accountLabel == cleanLabel &&
          !(cleanStableId != null && a.stableId != null) &&
          !(cleanIdentities.isNotEmpty && a.identities.isNotEmpty)) {
        labelCandidates.add(i);
      }
    }
    // 带稳定身份时 label 只作旧条目唯一收编 (同名多条不猜),
    // 且已有更强档命中时不再靠 label 拉人合并。
    List<int> labelHits = labelCandidates;
    if (cleanStableId != null || cleanIdentities.isNotEmpty) {
      labelHits = labelCandidates.length == 1 &&
              exclusiveHits.isEmpty &&
              keyHits.isEmpty &&
              identityHits.isEmpty
          ? labelCandidates
          : <int>[];
    }
    bool conflictsWithAccepted(int i, Set<int> accepted) => accepted.any(
      (int j) => _identityNamespacesConflict(
        exclusiveOf(accounts[i]),
        exclusiveOf(accounts[j]),
      ),
    );
    final Set<int> accepted = <int>{};
    // 排他档与凭据档逐个收, 与已收集合冲突的留下不合并
    // (同密钥重复条目/同稳定 id 重复条目在此顺手清理)。
    for (final Set<int> tier in <Set<int>>[exclusiveHits, keyHits]) {
      for (final int i in tier) {
        if (!conflictsWithAccepted(i, accepted)) accepted.add(i);
      }
    }
    // 非排他身份档与 label 档: 先剔与已收冲突的, 剩余内部
    // 互相冲突 (如邮箱相同但频道不同且本次频道未知) 时整档
    // 不合并, 新增条目保住两边密钥。缺排他身份的旧条目
    // (只有邮箱) 若同邮箱另有与本次冲突的频道条目, 它到底
    // 是哪个品牌频道定不了, 同样不合并 (A20 单条回填不受
    // 影响, 凭据档已证明同一账号的也不受影响)。
    bool legacyAmbiguous(int i) {
      final List<String> mine = exclusiveOf(accounts[i]);
      final bool lacksIncomingExclusive = _exclusiveIdentityNamespaces.any(
        (String namespace) =>
            incomingExclusive.any(
              (String e) => e.startsWith('$namespace:'),
            ) &&
            !mine.any((String e) => e.startsWith('$namespace:')),
      );
      if (!lacksIncomingExclusive) return false;
      for (int k = 0; k < accounts.length; k++) {
        if (k == i) continue;
        if (!_identityNamespacesConflict(
          incomingExclusive,
          exclusiveOf(accounts[k]),
        )) {
          continue;
        }
        final bool sharesIdentity = accounts[k].identities
            .toSet()
            .intersection(cleanIdentities.toSet())
            .isNotEmpty;
        final bool sharesLabel =
            cleanLabel != null && accounts[k].accountLabel == cleanLabel;
        if (sharesIdentity || sharesLabel) return true;
      }
      return false;
    }

    for (final Iterable<int> tier in <Iterable<int>>[
      identityHits,
      labelHits,
    ]) {
      final List<int> rest = tier
          .where((int i) => !accepted.contains(i))
          .where((int i) => !conflictsWithAccepted(i, accepted))
          .where((int i) => !legacyAmbiguous(i))
          .toList();
      bool ambiguous = false;
      for (int x = 0; x < rest.length && !ambiguous; x++) {
        for (int y = x + 1; y < rest.length; y++) {
          if (_identityNamespacesConflict(
            exclusiveOf(accounts[rest[x]]),
            exclusiveOf(accounts[rest[y]]),
          )) {
            ambiguous = true;
            break;
          }
        }
      }
      if (!ambiguous) accepted.addAll(rest);
    }
    // 幸存者优先排他命中, 其次凭据, 再身份/label; 同级靠前。
    int survivor = -1;
    for (final Iterable<int> tier in <Iterable<int>>[
      exclusiveHits,
      keyHits,
      identityHits,
      labelHits,
    ]) {
      final List<int> inTier =
          tier.where(accepted.contains).toList()..sort();
      if (inTier.isNotEmpty) {
        survivor = inTier.first;
        break;
      }
    }
    final String accountId = survivor >= 0
        ? accounts[survivor].accountId
        : 'acct-${now.microsecondsSinceEpoch.toRadixString(36)}';
    // 合并身份并集: 旧条目无身份时这次校验回填, 不丢已有
    // 身份; 本次带排他身份时该命名空间只留本次的值, 不
    // 累积冲突 id (修复前 A18 攒下的冲突频道 id 在此自愈)。
    final Set<String> merged = <String>{
      for (final int i in accepted) ...accounts[i].identities,
      ...cleanIdentities,
    };
    for (final String namespace in _exclusiveIdentityNamespaces) {
      final Set<String> incoming = cleanIdentities
          .where((String e) => e.startsWith('$namespace:'))
          .toSet();
      if (incoming.isNotEmpty) {
        merged.removeWhere(
          (String e) =>
              e.startsWith('$namespace:') && !incoming.contains(e),
        );
      }
    }
    final ThirdPartyAccount account = ThirdPartyAccount(
      accountId: accountId,
      accountLabel: cleanLabel,
      stableId: cleanStableId ??
          (survivor >= 0 ? accounts[survivor].stableId : null),
      identities: cleanThirdPartyIdentities(merged.toList()),
      connectedAt: now,
      baseUrl: survivor >= 0 ? accounts[survivor].baseUrl : null,
    );
    final List<ThirdPartyAccount> kept = <ThirdPartyAccount>[];
    final List<String> removedIds = <String>[];
    for (int i = 0; i < accounts.length; i++) {
      if (i == survivor) {
        kept.add(account);
      } else if (accepted.contains(i)) {
        removedIds.add(accounts[i].accountId);
      } else {
        kept.add(accounts[i]);
      }
    }
    if (survivor < 0) kept.add(account);
    for (final String removedId in removedIds) {
      await _secrets.delete(_accountKeyKey(def.id, removedId));
    }
    // 旧单账号密钥搬进它自己的账号键, 再清旧键; per-account
    // 槽已有密钥时不拿旧槽覆盖 (与 readKey 优先序一致)。
    if (kept.any((ThirdPartyAccount a) => a.accountId == 'legacy') &&
        accountId != 'legacy') {
      final String? moved = await _secrets.read(
        _accountKeyKey(def.id, 'legacy'),
      );
      if (moved == null || moved.trim().isEmpty) {
        final String? legacyKey = await _secrets.read(_keyKey(def.id));
        if (legacyKey != null && legacyKey.trim().isNotEmpty) {
          await _secrets.write(
            _accountKeyKey(def.id, 'legacy'),
            legacyKey.trim(),
          );
        }
      }
    }
    if (key.isEmpty) {
      await _secrets.delete(_accountKeyKey(def.id, accountId));
    } else {
      await _secrets.write(_accountKeyKey(def.id, accountId), key);
    }
    await _writeAccounts(def, kept);
    await _clearLegacy(def);
    return ThirdPartyConnection(def: def, accounts: kept);
  }

  /// 某条目当前存的密钥 (旧单账号条目在旧键或搬家后的账号键)。
  Future<String?> _storedSecret(
    ThirdPartyConnectorDef def,
    ThirdPartyAccount account,
  ) async {
    final String? moved =
        await _secrets.read(_accountKeyKey(def.id, account.accountId));
    if (moved != null && moved.trim().isNotEmpty) return moved.trim();
    if (account.accountId == 'legacy') {
      final String? legacy = await _secrets.read(_keyKey(def.id));
      if (legacy != null && legacy.trim().isNotEmpty) return legacy.trim();
    }
    return null;
  }

  /// 断开单个账号: 只删这个账号的密钥与条目, 别的账号不受影响。
  Future<void> disconnectAccount(
    ThirdPartyConnectorDef def,
    String accountId,
  ) async {
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    accounts.removeWhere((ThirdPartyAccount a) => a.accountId == accountId);
    await _secrets.delete(_accountKeyKey(def.id, accountId));
    if (accountId == 'legacy') await _clearLegacy(def);
    if (accounts.isEmpty) {
      await _secrets.delete(_accountsKey(def.id));
      await _clearLegacy(def);
    } else {
      await _writeAccounts(def, accounts);
    }
  }

  /// 断开这家全部账号 (兼容旧调用)。索引损坏枚举不到账号时也
  /// best-effort 按前缀删 per-account 密钥键, 再删索引与旧键,
  /// 不留删不掉的孤儿密钥。
  Future<void> disconnect(ThirdPartyConnectorDef def) async {
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    for (final ThirdPartyAccount a in accounts) {
      await _secrets.delete(_accountKeyKey(def.id, a.accountId));
    }
    await _deleteAccountKeysByPrefix(def.id);
    await _secrets.delete(_accountsKey(def.id));
    await _clearLegacy(def);
  }

  /// 供本机后续调用取密钥 (只在本机进程内使用, 不外发 Hub)。
  /// 不指定账号时取第一个账号的密钥。
  Future<String?> readKey(String connectorId, {String? accountId}) async {
    // Gemini 不在连接器目录 (入口在 Agents 页), 已存密钥仍要读得回。
    final ThirdPartyConnectorDef? def = thirdPartyDefById(connectorId) ??
        (connectorId == geminiApiKeyDef.id ? geminiApiKeyDef : null);
    // comingSoon 家不读回任何残留密钥 (清理走 disconnect)。
    if (def == null || !def.canConnect) return null;
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    final String? target =
        accountId ?? (accounts.isEmpty ? null : accounts.first.accountId);
    if (target == null) return null;
    if (target == 'legacy') {
      final String? moved = await _secrets.read(
        _accountKeyKey(def.id, 'legacy'),
      );
      if (moved != null) return moved;
      return _secrets.read(_keyKey(def.id));
    }
    return _secrets.read(_accountKeyKey(def.id, target));
  }
}

final Provider<ThirdPartyConnectorStore> thirdPartyConnectorStoreProvider =
    Provider<ThirdPartyConnectorStore>((ref) => ThirdPartyConnectorStore());

/// GitHub whoami 响应 -> 登录名; 形状不对返回 null。
String? githubAccountLabel(Object? data) {
  if (data is Map) {
    final Object? login = data['login'];
    if (login is String && login.trim().isNotEmpty) return login.trim();
  }
  return null;
}

/// Crosswalk account whoami 响应 -> 账号标识。
/// 响应形状以文本/字段混合为主, 只挑明确的标识字段, 挑不到返回 null
/// (连接本身仍以 HTTP 200 为准)。
String? crosswalkAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>[
      'account',
      'name',
      'username',
      'handle',
      'email',
    ]) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
    final Object? nested = data['user'] ?? data['identity'];
    if (nested is Map) return crosswalkAccountLabel(nested);
  }
  return null;
}

/// Gemini models 响应 -> 可用模型数标识; 形状不对返回 null。
String? geminiAccountLabel(Object? data) {
  if (data is Map && data['models'] is List) {
    return trf('可用模型 {0} 个', <Object?>[(data['models'] as List).length]);
  }
  return null;
}

/// Notion /v1/users/me 响应 -> integration 名 (或 bot 所属人)。
String? notionAccountLabel(Object? data) {
  if (data is Map) {
    final Object? name = data['name'];
    if (name is String && name.trim().isNotEmpty) return name.trim();
    final Object? bot = data['bot'];
    if (bot is Map) {
      final Object? workspace = bot['workspace_name'];
      if (workspace is String && workspace.trim().isNotEmpty) {
        return workspace.trim();
      }
    }
  }
  return null;
}

/// Slack auth.test 响应 -> "工作区 · 用户"; ok 不为 true 返回 null。
String? slackAccountLabel(Object? data) {
  if (data is Map && data['ok'] == true) {
    // 逐段先清洗再拼: 零宽-only 的 team/user 清洗后为空
    // 直接丢弃, 不让分隔符 '·' 冒充 label (m3/m5 耦合,
    // 与 WhatsApp/Zoom 逐段清洗同口径)。
    final String? team =
        cleanThirdPartyLabel(data['team'] is String ? data['team'] as String : null);
    final String? user =
        cleanThirdPartyLabel(data['user'] is String ? data['user'] as String : null);
    final List<String> parts = <String>[
      if (team != null) team,
      if (user != null) user,
    ];
    return parts.isEmpty ? null : parts.join(' · ');
  }
  return null;
}

/// Google userinfo 响应 -> 邮箱 (或姓名)。
String? googleAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['email', 'name']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Gmail profile 响应 -> 邮箱地址。
String? gmailAccountLabel(Object? data) {
  if (data is Map) {
    final Object? email = data['emailAddress'];
    if (email is String && email.trim().isNotEmpty) return email.trim();
  }
  return null;
}

/// 服务端账号标识净化: 去控制字符与 Cf 格式控制符 (零宽/
/// bidi override 等, 与 cleanThirdPartyLabel 同一集合),
/// 折叠空白, 截断到 80 字。净化后为空返回 null (wuse #317 M4/m5)。
String? sanitizeAccountLabel(String? raw) {
  if (raw == null) return null;
  final StringBuffer out = StringBuffer();
  bool lastSpace = true;
  for (final int rune in raw.runes) {
    if (_isFormatControlRune(rune)) continue;
    if (rune <= 0x20 ||
        (rune >= 0x7F && rune <= 0x9F) ||
        rune == 0x2028 ||
        rune == 0x2029) {
      if (!lastSpace) {
        out.write(' ');
        lastSpace = true;
      }
      continue;
    }
    out.writeCharCode(rune);
    lastSpace = false;
  }
  String cleaned = out.toString().trim();
  if (cleaned.isEmpty) return null;
  final List<int> runes = cleaned.runes.toList();
  if (runes.length > 80) {
    cleaned = String.fromCharCodes(runes.take(80)).trim();
  }
  return cleaned.isEmpty ? null : cleaned;
}

String? _cleanField(Object? value) =>
    value is String ? sanitizeAccountLabel(value) : null;

bool _hasErrorField(Map<dynamic, dynamic> data) =>
    data.containsKey('error') && data['error'] != null;

String? _stringId(Object? value) {
  if (value is! String) return null;
  final String trimmed = value.trim();
  return trimmed.isEmpty ? null : trimmed;
}

/// 令牌归一化: 反复剥掉误粘的 Bearer 前缀 (大小写不敏感)。
/// 只剥前缀, 不改令牌本体 (wuse #317 M3)。
String normalizeBearerToken(String key) {
  String token = key.trim();
  if (token.toLowerCase() == 'bearer') return '';
  while (token.length > 7 &&
      token.substring(0, 7).toLowerCase() == 'bearer ') {
    token = token.substring(7).trim();
  }
  return token;
}

/// 连接入口凭据归一化 (规范化层统一修, 不逐入口打补丁):
/// 通讯类误粘的 Bot/Bearer 前缀先剥掉再进空白/控制字符门,
/// 存的也是归一化后的凭据; Discord 的 Bearer (个人账号令牌)
/// 仍由 discordAuthorization 明确拒绝。格式本身不对的
/// WhatsApp 整串原样返回, 交校验层给格式文案。
String normalizeThirdPartyCredential(String defId, String key) {
  switch (defId) {
    case 'discord':
      return discordAuthorization(key).substring(4);
    case 'zoom':
    case 'microsoft-365':
    case 'outlook':
    case 'microsoft-teams':
      return normalizeBearerToken(key);
    case 'whatsapp':
      final ({String phoneNumberId, String accessToken})? credential =
          parseWhatsAppCredential(key);
      return credential == null
          ? key
          : '${credential.phoneNumberId}:${credential.accessToken}';
    default:
      return key;
  }
}

/// 令牌显式格式预检: 含控制字符/空白一律拒绝, 不靠传输层头
/// 校验兜底, 也不发请求 (wuse #317 M3)。报错不回显令牌。
void _requireCleanToken(String token, String message) {
  if (token.isEmpty ||
      token.codeUnits.any((int c) => c <= 0x20 || c == 0x7F)) {
    throw ThirdPartyConnectException(message);
  }
}

/// Discord /users/@me 响应 -> Bot 用户名。身份门: 必须是 Bot
/// (bot==true) 且有 id 与 username, 否则 null (个人账号/OAuth
/// bearer 响应 bot 不为 true, 一律不认, wuse #317 B1/B2)。
String? discordAccountLabel(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  if (data['bot'] != true) return null;
  final String? id = _stringId(data['id']);
  if (id == null || !RegExp(r'^\d+$').hasMatch(id)) return null;
  return _cleanField(data['username']);
}

/// Discord Authorization 头: 只认 Bot Token, 官方 "Bot " 前缀;
/// 已带 Bot 前缀 (大小写不敏感, 可重复误粘) 归一化; Bearer
/// 前缀是个人账号/OAuth 令牌, 直接拒绝不发请求 (B1/M2)。
String discordAuthorization(String key) {
  String token = key.trim();
  while (token.length > 4 && token.substring(0, 4).toLowerCase() == 'bot ') {
    token = token.substring(4).trim();
  }
  if (token.toLowerCase() == 'bearer' ||
      (token.length > 7 && token.substring(0, 7).toLowerCase() == 'bearer ')) {
    throw ThirdPartyConnectException(
      tr('Discord 只连 Bot, 不要粘贴个人账号 token, 请粘贴 Bot 页的 Bot Token'),
    );
  }
  if (token.toLowerCase() == 'bot') {
    throw ThirdPartyConnectException(
      tr('Discord Bot Token 格式不对, 请粘贴 Bot 页的完整 Bot Token'),
    );
  }
  _requireCleanToken(
    token,
    tr('Discord Bot Token 格式不对, 请粘贴 Bot 页的完整 Bot Token'),
  );
  return 'Bot $token';
}

/// Telegram getMe 响应 -> "@Bot用户名" (或 Bot 显示名)。身份门:
/// ok==true、result 为对象、is_bot==true、有数字 id, 且有
/// username 或 first_name, 否则 null (B2)。
String? telegramAccountLabel(Object? data) {
  if (data is! Map || data['ok'] != true) return null;
  final Object? result = data['result'];
  if (result is! Map || _hasErrorField(result)) return null;
  if (result['is_bot'] != true) return null;
  final Object? id = result['id'];
  if (id is! int || id <= 0) return null;
  final String? username = _cleanField(result['username']);
  if (username != null) return sanitizeAccountLabel('@$username');
  return _cleanField(result['first_name']);
}

/// WhatsApp 复合凭据: "phone_number_id:access_token"。
/// Phone Number ID 是纯数字, 访问令牌取冒号后的全部内容
/// (误粘 Bearer 前缀归一化剥掉)。格式不对返回 null。
({String phoneNumberId, String accessToken})? parseWhatsAppCredential(
  String key,
) {
  final int sep = key.indexOf(':');
  if (sep <= 0) return null;
  final String phoneNumberId = key.substring(0, sep).trim();
  final String accessToken = normalizeBearerToken(key.substring(sep + 1));
  if (!RegExp(r'^\d+$').hasMatch(phoneNumberId) ||
      accessToken.isEmpty ||
      accessToken.codeUnits.any((int c) => c <= 0x20 || c == 0x7F)) {
    return null;
  }
  return (phoneNumberId: phoneNumberId, accessToken: accessToken);
}

/// WhatsApp Cloud API 号码节点响应 -> "认证名 · 展示号码"。
/// 身份门: 无 error、返回 id 与请求 phone_number_id 一致
/// (传 [expectedPhoneNumberId] 时), 且有展示字段, 否则 null,
/// 防账号错绑 (B2)。
String? whatsappAccountLabel(Object? data, {String? expectedPhoneNumberId}) {
  if (data is! Map || _hasErrorField(data)) return null;
  final String? id = _stringId(data['id']);
  if (id == null || !RegExp(r'^\d+$').hasMatch(id)) return null;
  if (expectedPhoneNumberId != null && id != expectedPhoneNumberId) {
    return null;
  }
  final List<String> parts = <String>[
    if (_cleanField(data['verified_name']) != null)
      _cleanField(data['verified_name'])!,
    if (_cleanField(data['display_phone_number']) != null)
      _cleanField(data['display_phone_number'])!,
  ];
  return parts.isEmpty ? null : sanitizeAccountLabel(parts.join(' · '));
}

/// Zoom /v2/users/me 响应 -> 邮箱 (或显示名, 再不行回退 id)。
/// 身份门: 无 error 且 id 在场; 只有 id 无 email 也成功 (B2)。
String? zoomAccountLabel(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  final String? id = _stringId(data['id']);
  if (id == null) return null;
  for (final String field in <String>['email', 'display_name']) {
    final String? value = _cleanField(data[field]);
    if (value != null) return value;
  }
  final List<String> parts = <String>[
    if (_cleanField(data['first_name']) != null)
      _cleanField(data['first_name'])!,
    if (_cleanField(data['last_name']) != null)
      _cleanField(data['last_name'])!,
  ];
  if (parts.isNotEmpty) return sanitizeAccountLabel(parts.join(' '));
  return sanitizeAccountLabel(id);
}

/// Microsoft Graph /me 响应 -> 邮箱 / UPN / 显示名。身份门:
/// 无 error、id 在场、且有身份字段, 否则 null (B2)。
String? microsoftAccountLabel(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  if (_stringId(data['id']) == null) return null;
  for (final String field in <String>[
    'mail',
    'userPrincipalName',
    'displayName',
  ]) {
    final String? value = _cleanField(data[field]);
    if (value != null) return value;
  }
  return null;
}

/// OpenAI 兼容 models 响应 (data 列表) -> 可用模型数标识。
/// 只是展示, 不是身份 (同模型数的不同密钥是不同条目)。
String? modelListAccountLabel(Object? data) {
  if (data is Map && data['data'] is List) {
    return trf('可用模型 {0} 个', <Object?>[(data['data'] as List).length]);
  }
  return null;
}

/// YouTube channels?mine=true 响应 -> 频道名; 无频道返回 null
/// (连接本身仍以 HTTP 200 为准)。
String? youtubeAccountLabel(Object? data) {
  if (data is Map && data['items'] is List) {
    final List<dynamic> items = data['items'] as List<dynamic>;
    if (items.isNotEmpty && items.first is Map) {
      final Object? snippet = (items.first as Map)['snippet'];
      if (snippet is Map) {
        final Object? title = snippet['title'];
        if (title is String && title.trim().isNotEmpty) return title.trim();
      }
    }
  }
  return null;
}

/// YouTube channels?mine=true 响应 -> 展示频道名 + 稳定频道 id
/// 身份; 无频道/id 或 id 坏形状时身份为空 (连接本身仍以
/// HTTP 200 为准, 去重时身份定不了就新增, 不拿频道名覆盖)。
ThirdPartyVerifiedAccount youtubeVerifiedAccount(Object? data) {
  String? channelId;
  if (data is Map && data['items'] is List) {
    final List<dynamic> items = data['items'] as List<dynamic>;
    if (items.isNotEmpty && items.first is Map) {
      final Object? id = (items.first as Map)['id'];
      if (id is String) channelId = cleanThirdPartyStableId(id.trim());
    }
  }
  return ThirdPartyVerifiedAccount(
    label: cleanThirdPartyLabel(youtubeAccountLabel(data)),
    identities: channelId == null
        ? const <String>[]
        : cleanThirdPartyIdentities(
            <String>['youtube-channel:$channelId'],
          ),
  );
}

/// Dropbox get_current_account 响应 -> 邮箱 (或姓名)。
String? dropboxAccountLabel(Object? data) {
  if (data is Map) {
    final Object? email = data['email'];
    if (email is String && email.trim().isNotEmpty) return email.trim();
    final Object? name = data['name'];
    if (name is Map) {
      final Object? display = name['display_name'];
      if (display is String && display.trim().isNotEmpty) {
        return display.trim();
      }
    }
  }
  return null;
}

/// 通讯类稳定账号 id (去重键): 与各家 label 身份门同条件,
/// 形状不对返回 null。带家族前缀, 与 label 分开, label 只作展示。
String? discordStableId(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  if (data['bot'] != true) return null;
  final String? id = _stringId(data['id']);
  if (id == null || !RegExp(r'^\d+$').hasMatch(id)) return null;
  return 'discord:user:$id';
}

String? telegramStableId(Object? data) {
  if (data is! Map || data['ok'] != true) return null;
  final Object? result = data['result'];
  if (result is! Map || _hasErrorField(result)) return null;
  if (result['is_bot'] != true) return null;
  final Object? id = result['id'];
  if (id is! int || id <= 0) return null;
  return 'telegram:bot:$id';
}

String? whatsappStableId(Object? data, {String? expectedPhoneNumberId}) {
  if (data is! Map || _hasErrorField(data)) return null;
  final String? id = _stringId(data['id']);
  if (id == null || !RegExp(r'^\d+$').hasMatch(id)) return null;
  if (expectedPhoneNumberId != null && id != expectedPhoneNumberId) {
    return null;
  }
  return 'whatsapp:phone-number-id:$id';
}

String? zoomStableId(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  final String? id = _stringId(data['id']);
  return id == null ? null : 'zoom:user:$id';
}

String? microsoftStableId(Object? data) {
  if (data is! Map || _hasErrorField(data)) return null;
  final String? id = _stringId(data['id']);
  return id == null ? null : 'microsoft:user:$id';
}

/// Slack auth.test 稳定 id: team_id|user_id 都在才认; ok:true
/// 已证明令牌有效, 两者缺失时不拦连接 (label 可空), 只失去
/// 稳定去重键, 不冒充身份确认。
String? slackStableId(Object? data) {
  if (data is! Map || data['ok'] != true) return null;
  final String? teamId = _stringId(data['team_id']);
  final String? userId = _stringId(data['user_id']);
  if (teamId == null || userId == null) return null;
  if (hasBadCredentialChars(teamId) || hasBadCredentialChars(userId)) {
    return null;
  }
  return '$teamId|$userId';
}

/// 身份未确认即拒绝: HTTP 200 但响应认不出账号 (label 或稳定
/// id 任一缺失) 时不许落盘 (wuse #317 B2, 合 main 后与稳定 id
/// 去重口径对齐)。
ThirdPartyVerifiedIdentity _requireIdentity(
  ThirdPartyConnectorDef def,
  String? label,
  String? stableId,
) {
  final String? cleanStableId = cleanThirdPartyStableId(stableId);
  if (label == null || cleanStableId == null) {
    throw ThirdPartyConnectException(
      trf('{0} 校验失败: 没确认到账号身份, 请确认令牌没填错后重试', <Object?>[def.name]),
    );
  }
  return ThirdPartyVerifiedIdentity(
    label: sanitizeAccountLabel(label),
    stableId: cleanStableId,
  );
}

/// Airtable meta/whoami 响应 -> 邮箱 (需 user.email:read) 或用户 id。
String? airtableAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['email', 'id']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Jira myself 响应 -> 显示名 (或邮箱)。
String? jiraAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['displayName', 'emailAddress']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Linear viewer 查询响应 -> 邮箱 (或姓名); GraphQL errors 时 null。
String? linearAccountLabel(Object? data) {
  if (data is Map && data['data'] is Map) {
    final Object? viewer = (data['data'] as Map)['viewer'];
    if (viewer is Map) {
      for (final String field in <String>['email', 'name']) {
        final Object? value = viewer[field];
        if (value is String && value.trim().isNotEmpty) return value.trim();
      }
    }
  }
  return null;
}

/// Asana users/me 响应 (data 包裹) -> 邮箱 (或姓名)。
String? asanaAccountLabel(Object? data) {
  if (data is Map && data['data'] is Map) {
    final Map<dynamic, dynamic> user = data['data'] as Map;
    for (final String field in <String>['email', 'name']) {
      final Object? value = user[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Trello members/me 响应 -> "全名 (@用户名)" 或其一。
String? trelloAccountLabel(Object? data) {
  if (data is Map) {
    final Object? fullName = data['fullName'];
    final Object? username = data['username'];
    final String name =
        fullName is String && fullName.trim().isNotEmpty
            ? fullName.trim()
            : '';
    final String user =
        username is String && username.trim().isNotEmpty
            ? username.trim()
            : '';
    if (name.isNotEmpty && user.isNotEmpty) return '$name (@$user)';
    if (user.isNotEmpty) return user;
    if (name.isNotEmpty) return name;
  }
  return null;
}

/// GitLab /user 响应 -> 用户名 (或姓名)。
String? gitlabAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['username', 'name']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Figma /v1/me 响应 -> 邮箱 (或 handle)。
String? figmaAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['email', 'handle']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

String? _stableStringId(Object? value) =>
    value is String ? cleanThirdPartyStableId(value) : null;

/// 各家 whoami 响应 -> 稳定账号 id; 形状不对返回 null。
/// 只有 GitLab 官方 id 是数字, 其余家非字符串一律不认。
String? dropboxStableId(Object? data) =>
    data is Map ? _stableStringId(data['account_id']) : null;

String? airtableStableId(Object? data) =>
    data is Map ? _stableStringId(data['id']) : null;

String? jiraStableId(Object? data, String site) {
  if (data is! Map) return null;
  final String? accountId = _stableStringId(data['accountId']);
  return accountId == null ? null : '$site|$accountId';
}

String? linearStableId(Object? data) {
  if (data is Map && data['data'] is Map) {
    final Object? viewer = (data['data'] as Map)['viewer'];
    if (viewer is Map) return _stableStringId(viewer['id']);
  }
  return null;
}

String? asanaStableId(Object? data) {
  if (data is Map && data['data'] is Map) {
    return _stableStringId((data['data'] as Map)['gid']);
  }
  return null;
}

String? trelloStableId(Object? data) =>
    data is Map ? _stableStringId(data['id']) : null;

String? gitlabStableId(Object? data) {
  if (data is Map) {
    final Object? id = data['id'];
    // 只认正整数; 小数/字符串/布尔都不当稳定 id。
    if (id is int && id > 0) return id.toString();
  }
  return null;
}

String? figmaStableId(Object? data) =>
    data is Map ? _stableStringId(data['id']) : null;

/// Runway organization 响应 -> 剩余额度展示; 形状不对返回 null。
/// 额度可变, 只作展示, 绝不作账号身份 (Runway 因此 comingSoon)。
String? runwayAccountLabel(Object? data) {
  if (data is Map) {
    final Object? balance = data['creditBalance'];
    if (balance is num) {
      return trf('剩余额度 {0} credits', <Object?>[balance]);
    }
  }
  return null;
}

/// ElevenLabs user 响应 -> 套餐展示标识。响应里可能带密钥字段,
/// 只挑套餐名, 绝不把密钥字段当标识展示。
String? elevenLabsAccountLabel(Object? data) {
  if (data is Map) {
    final Object? subscription = data['subscription'];
    if (subscription is Map) {
      final Object? tier = subscription['tier'];
      if (tier is String && tier.trim().isNotEmpty) {
        return trf('套餐 {0}', <Object?>[tier.trim()]);
      }
    }
  }
  return null;
}

/// ElevenLabs 稳定 id: 官方 user_id。套餐只是展示值, 两个同
/// 套餐账号靠 user_id 区分; 缺失/形状不对返回 null (拒绝保存)。
String? elevenLabsStableId(Object? data) {
  if (data is! Map) return null;
  final String? userId = _stableStringId(data['user_id']);
  return userId == null ? null : 'elevenlabs:user:$userId';
}

/// Replicate account 响应 -> 用户名 (或显示名, 只作展示)。
String? replicateAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['username', 'name']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Replicate 稳定 id: 只认 username。name 是可重名的显示名,
/// 缺 username 时返回 null 拒绝保存, 绝不拿 name 当身份
/// (同显示名的异账号会互相覆盖丢密钥)。
String? replicateStableId(Object? data) =>
    data is Map ? _stableStringId(data['username']) : null;

/// Hugging Face whoami-v2 响应 -> 用户名 (或全名/邮箱, 只作展示)。
String? huggingFaceAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['name', 'fullname', 'email']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Hugging Face 稳定 id: 只认 name (用户名)。fullname/email
/// 只作展示, 缺 name 时返回 null 拒绝保存, 绝不回退展示值。
String? huggingFaceStableId(Object? data) =>
    data is Map ? _stableStringId(data['name']) : null;

/// Kling 凭据拆分: 官方 AccessKey:SecretKey 一对, 中间一个冒号。
/// 格式不对返回 null (调用方给格式提示, 不带凭据原文)。
({String accessKey, String secretKey})? parseKlingCredential(String raw) {
  final int sep = raw.indexOf(':');
  if (sep <= 0 || sep >= raw.length - 1) return null;
  final String accessKey = raw.substring(0, sep).trim();
  final String secretKey = raw.substring(sep + 1).trim();
  if (accessKey.isEmpty || secretKey.isEmpty) return null;
  if (hasBadCredentialChars(accessKey) ||
      hasBadCredentialChars(secretKey)) {
    return null;
  }
  return (accessKey: accessKey, secretKey: secretKey);
}

/// Kling 稳定 id: AccessKey 的 SHA-256 哈希 (不存 AccessKey
/// 原文, 更不掺 SecretKey)。同 AccessKey 重连只更新自己,
/// 换 AccessKey 视为新账号。格式不对返回 null。
String? klingStableId(String rawCredential) {
  final ({String accessKey, String secretKey})? credential =
      parseKlingCredential(rawCredential);
  if (credential == null) return null;
  final String digest =
      sha256.convert(utf8.encode(credential.accessKey)).toString();
  return 'kling:ak:sha256:$digest';
}

/// Kling 官方 JWT: HS256, iss=AccessKey, exp=now+1800, nbf=now-5。
/// 只在本机生成, SecretKey 不进请求、不进日志。
String klingJwtToken(
  String accessKey,
  String secretKey, {
  required int nowSeconds,
}) {
  String segment(Object value) =>
      base64Url.encode(utf8.encode(jsonEncode(value))).replaceAll('=', '');
  final String signingInput =
      '${segment(<String, String>{'alg': 'HS256', 'typ': 'JWT'})}.'
      '${segment(<String, Object>{
        'iss': accessKey,
        'exp': nowSeconds + 1800,
        'nbf': nowSeconds - 5,
      })}';
  final List<int> signature = Hmac(
    sha256,
    utf8.encode(secretKey),
  ).convert(utf8.encode(signingInput)).bytes;
  return '$signingInput.${base64Url.encode(signature).replaceAll('=', '')}';
}

/// Jira 整串凭据「站点|邮箱|API 令牌」拆解。站点只认
/// *.atlassian.net (防把令牌发去任意主机), 格式不对返回 null。
({String site, String email, String token})? jiraCredentialParts(
  String key,
) {
  final List<String> parts = key.split('|');
  if (parts.length != 3) return null;
  String site = parts[0].trim().toLowerCase();
  site = site.replaceFirst(RegExp(r'^https?://'), '');
  site = site.replaceFirst(RegExp(r'/$'), '');
  final String email = parts[1].trim();
  final String token = parts[2].trim();
  // 站点标签须 DNS 合法: 1-63 字符, 不以连字符结尾。
  if (!RegExp(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net$')
      .hasMatch(site)) {
    return null;
  }
  if (token.isEmpty || hasBadCredentialChars(token)) return null;
  if (hasBadCredentialChars(email)) return null;
  final RegExp emailShape = RegExp(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r'[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$',
  );
  if (!emailShape.hasMatch(email)) return null;
  if (email.split('@').last.split('.').last.length < 2) return null;
  return (site: site, email: email, token: token);
}

/// Trello 整串凭据「API Key|Token」拆解, 格式不对返回 null。
({String apiKey, String token})? trelloCredentialParts(String key) {
  final List<String> parts = key.split('|');
  if (parts.length != 2) return null;
  final String apiKey = parts[0].trim();
  final String token = parts[1].trim();
  if (apiKey.isEmpty || token.isEmpty) return null;
  if (hasBadCredentialChars(apiKey) || hasBadCredentialChars(token)) {
    return null;
  }
  return (apiKey: apiKey, token: token);
}

/// 默认校验: 直连对方官方接口, 密钥只进 Authorization 头,
/// 不进 URL、不进日志。唯一例外是 Telegram 官方 Bot API:
/// 官方形式就是把 Bot Token 放在 URL 路径里
/// (https://api.telegram.org/bot<token>/getMe), 没有头形式;
/// 报错与日志仍绝不带令牌。报错文案不带密钥与响应原文。
ThirdPartyVerifiedIdentity _labelIdentity(String? label) =>
    ThirdPartyVerifiedIdentity(label: cleanThirdPartyLabel(label));

/// 第 2 批 8 家 + 第 5 批 4 家: 稳定 id 解析不到就拒绝落盘,
/// HTTP 200 也不例外
/// (强制门户/代理回 200 坏形状时未验证令牌不得存成已连接)。
ThirdPartyVerifiedIdentity _requireStableIdentity(
  ThirdPartyConnectorDef def,
  String? label,
  String? stableId,
) {
  final String? cleanStableId = cleanThirdPartyStableId(stableId);
  if (cleanStableId == null) {
    throw ThirdPartyConnectException(
      trf('{0} 拒绝了这个密钥, 请确认密钥没填错、没过期', <Object?>[def.name]),
    );
  }
  return ThirdPartyVerifiedIdentity(
    label: cleanThirdPartyLabel(label) ?? cleanStableId,
    stableId: cleanStableId,
  );
}

Future<ThirdPartyVerifiedIdentity> verifyThirdPartyKey(
  ThirdPartyConnectorDef def,
  String key, {
  Dio? dio,
}) async {
  final Dio client =
      dio ??
      Dio(
        BaseOptions(
          connectTimeout: AppConfig.connectTimeout,
          receiveTimeout: AppConfig.receiveTimeout,
          // 状态码自己判, 避免 Dio 异常里带响应体往上冒。
          validateStatus: (int? status) => status != null,
        ),
      );
  try {
    switch (def.id) {
      case 'github':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.github.com/user',
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $key',
              'Accept': 'application/vnd.github+json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(githubAccountLabel(resp.data));
      case 'crosswalk':
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://mcp.crosswalk.to/v1/account',
          data: <String, String>{'action': 'whoami'},
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $key',
              'Content-Type': 'application/json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(crosswalkAccountLabel(resp.data));
      case 'gemini':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://generativelanguage.googleapis.com/v1beta/models',
          options: Options(
            headers: <String, String>{'x-goog-api-key': key},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(geminiAccountLabel(resp.data));
      case 'gmail':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://gmail.googleapis.com/gmail/v1/users/me/profile',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('Google 拒绝了这个令牌, 访问令牌可能已过期, 请重新获取后粘贴'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(gmailAccountLabel(resp.data));
      case 'notion':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.notion.com/v1/users/me',
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $key',
              'Notion-Version': '2022-06-28',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(notionAccountLabel(resp.data));
      case 'slack':
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://slack.com/api/auth.test',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        // Slack 令牌无效也回 HTTP 200 + ok:false, 必须自己判。
        if (resp.data is! Map || (resp.data as Map)['ok'] != true) {
          throw ThirdPartyConnectException(tr('Slack 拒绝了这个令牌, 请确认令牌没填错、没过期'));
        }
        final String? slackLabel =
            cleanThirdPartyLabel(slackAccountLabel(resp.data));
        final String? slackStable = slackStableId(resp.data);
        // ok:true 但认不出任何身份 (label 与 stable 皆空,
        // 含零宽-only 字段净化后为空): 不落盘, 防重连
        // 追加无身份重复条目 (wuse #317 m3)。任一在场
        // 即放行, 官方响应必带 ids, 合法路径零误拦。
        if (slackLabel == null && slackStable == null) {
          throw ThirdPartyConnectException(
            tr('Slack 校验失败: 没确认到账号身份, 请确认令牌没填错后重试'),
          );
        }
        return ThirdPartyVerifiedIdentity(
          label: slackLabel,
          stableId: slackStable,
        );
      case 'google-workspace':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://www.googleapis.com/oauth2/v3/userinfo',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('Google 拒绝了这个令牌, 访问令牌可能已过期, 请重新获取后粘贴'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(googleAccountLabel(resp.data));
      case 'discord':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://discord.com/api/v10/users/@me',
          options: Options(
            headers: <String, String>{
              'Authorization': discordAuthorization(key),
              // Discord 官方要求带 User-Agent, 否则可能被拦。
              'User-Agent':
                  'DiscordBot (https://github.com/zixwei/Octopus, 1.0)',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireIdentity(
          def,
          discordAccountLabel(resp.data),
          discordStableId(resp.data),
        );

      case 'openai-api':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.openai.com/v1/models',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return ThirdPartyVerifiedAccount(
          label: modelListAccountLabel(resp.data),
        );
      case 'anthropic-api':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.anthropic.com/v1/models?limit=1000',
          options: Options(
            headers: <String, String>{
              'x-api-key': key,
              'anthropic-version': '2023-06-01',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return ThirdPartyVerifiedAccount(
          label: modelListAccountLabel(resp.data),
        );
      case 'grok-api':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.x.ai/v1/models',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return ThirdPartyVerifiedAccount(
          label: modelListAccountLabel(resp.data),
        );
      case 'perplexity-api':
        // 官方 Orchestrator 模型列表探活, 不发带计费的生成请求。
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.perplexity.ai/orchestrator/v1/models',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return ThirdPartyVerifiedAccount(
          label: modelListAccountLabel(resp.data),
        );
      case 'youtube':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://www.googleapis.com/youtube/v3/channels',
          queryParameters: <String, String>{
            'part': 'snippet',
            'mine': 'true',
          },
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('Google 拒绝了这个令牌, 访问令牌可能已过期, 请重新获取后粘贴'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return youtubeVerifiedAccount(resp.data);
      case 'dropbox':
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://api.dropboxapi.com/2/users/get_current_account',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          dropboxAccountLabel(resp.data),
          dropboxStableId(resp.data),
        );
      case 'airtable':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.airtable.com/v0/meta/whoami',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          airtableAccountLabel(resp.data),
          airtableStableId(resp.data),
        );
      case 'jira':
        final ({String site, String email, String token})? parts =
            jiraCredentialParts(key);
        if (parts == null) {
          throw ThirdPartyConnectException(
            tr('Jira 格式不对: 请按 站点|邮箱|API 令牌 粘贴, 如 your-site.atlassian.net|you@example.com|令牌'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://${parts.site}/rest/api/3/myself',
          options: Options(
            headers: <String, String>{
              'Authorization':
                  'Basic ${base64Encode(utf8.encode('${parts.email}:${parts.token}'))}',
              'Accept': 'application/json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        final String? label = jiraAccountLabel(resp.data);
        // 无身份不得用手填站点兜底落盘。
        return _requireStableIdentity(
          def,
          label == null ? null : '$label · ${parts.site}',
          jiraStableId(resp.data, parts.site),
        );
      case 'telegram':
        // 官方 Bot API 形式: token 在 URL 路径里 (见函数头注释)。
        // 先验格式, 避免把任意字符串拼进路径。
        _requireCleanToken(
          key,
          tr('Telegram Bot Token 格式不对, 请粘贴 @BotFather 给的完整令牌'),
        );
        if (!RegExp(r'^\d+:[A-Za-z0-9_-]+$').hasMatch(key)) {
          throw ThirdPartyConnectException(
            tr('Telegram Bot Token 格式不对, 请粘贴 @BotFather 给的完整令牌'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.telegram.org/bot$key/getMe',
        );
        if (resp.statusCode == 401 || resp.statusCode == 404) {
          throw ThirdPartyConnectException(
            tr('Telegram 拒绝了这个令牌, 请确认令牌没填错、没被 @BotFather 重置'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        if (resp.data is! Map || (resp.data as Map)['ok'] != true) {
          throw ThirdPartyConnectException(
            tr('Telegram 拒绝了这个令牌, 请确认令牌没填错、没被 @BotFather 重置'),
          );
        }
        return _requireIdentity(
          def,
          telegramAccountLabel(resp.data),
          telegramStableId(resp.data),
        );
      case 'whatsapp':
        final ({String phoneNumberId, String accessToken})? credential =
            parseWhatsAppCredential(key);
        if (credential == null) {
          throw ThirdPartyConnectException(
            tr('WhatsApp 请按 phone_number_id:access_token 格式粘贴 (Meta 官方 Cloud API)'),
          );
        }
        // Meta Graph API 版本钉 v26.0 (2026 年官方示例版);
        // Graph 版本约两年退役, 到期前升版。
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://graph.facebook.com/v26.0/${credential.phoneNumberId}',
          queryParameters: <String, String>{
            'fields': 'id,display_phone_number,verified_name',
          },
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer ${credential.accessToken}',
            },
          ),
        );
        if (resp.statusCode == 400) {
          // Graph code 190 = 令牌无效/过期, 指向令牌本身 (M5)。
          final Object? err =
              resp.data is Map ? (resp.data as Map)['error'] : null;
          final Object? errCode = err is Map ? err['code'] : null;
          // code 190 认 int/double/字符串形态 (含带空白),
          // 规范化层一处归一, 不枚举 (wuse #317 m6)。
          final bool tokenInvalid = (errCode is num && errCode == 190) ||
              (errCode is String && num.tryParse(errCode.trim()) == 190);
          if (tokenInvalid) {
            throw ThirdPartyConnectException(
              tr('WhatsApp 令牌无效或已过期, 请重新获取访问令牌后粘贴'),
            );
          }
          throw ThirdPartyConnectException(
            tr('WhatsApp 校验失败, 请确认 Phone Number ID 是这个令牌能访问的号码, 且令牌带 whatsapp_business_messaging / whatsapp_business_management 权限'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return _requireIdentity(
          def,
          whatsappAccountLabel(
            resp.data,
            expectedPhoneNumberId: credential.phoneNumberId,
          ),
          whatsappStableId(
            resp.data,
            expectedPhoneNumberId: credential.phoneNumberId,
          ),
        );
      case 'zoom':
        final String token = normalizeBearerToken(key);
        _requireCleanToken(token, tr('Zoom 访问令牌格式不对, 请重新粘贴完整令牌'));
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.zoom.us/v2/users/me',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $token'},
          ),
        );
        if (resp.statusCode == 401) {
          throw ThirdPartyConnectException(
            tr('Zoom 拒绝了这个令牌, 访问令牌约 1 小时过期, 请重新获取后粘贴'),
          );
        }
        if (resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('Zoom 令牌缺少读用户权限, Server-to-Server 应用需 user:read:admin, 用户级 OAuth 需 user:read:user'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return _requireIdentity(
          def,
          zoomAccountLabel(resp.data),
          zoomStableId(resp.data),
        );
      case 'microsoft-365':
        return await _verifyMicrosoftGraph(client, def, key);
      case 'outlook':
        // 除 /me 外再探收件箱文件夹; 该探针最低权限
        // Mail.ReadBasic, 只证明到这一级, 不宣称能读正文 (B3)。
        // 只取文件夹 id/名, 不读邮件内容。
        return await _verifyMicrosoftGraph(
          client,
          def,
          key,
          probePath: '/me/mailFolders/inbox',
          scopeHint: 'Mail.ReadBasic',
        );
      case 'microsoft-teams':
        // 除 /me 外再探已加入团队, 证明令牌真带 Team.ReadBasic.All。
        return await _verifyMicrosoftGraph(
          client,
          def,
          key,
          probePath: '/me/joinedTeams',
          scopeHint: 'Team.ReadBasic.All',
        );
      case 'linear':
        // Linear 个人 API Key 官方要求 Authorization 头直接放密钥,
        // 不加 Bearer 前缀 (Bearer 是 OAuth 令牌的写法)。
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://api.linear.app/graphql',
          data: <String, String>{
            'query': '{ viewer { id name email } }',
          },
          options: Options(
            headers: <String, String>{
              'Authorization': key,
              'Content-Type': 'application/json',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        // GraphQL 失败也可能回 HTTP 200 + errors, 必须自己判:
        // viewer.id 解析不到即拒绝。
        return _requireStableIdentity(
          def,
          linearAccountLabel(resp.data),
          linearStableId(resp.data),
        );
      case 'asana':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://app.asana.com/api/1.0/users/me',
          queryParameters: <String, String>{'opt_fields': 'gid,name,email'},
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          asanaAccountLabel(resp.data),
          asanaStableId(resp.data),
        );
      case 'trello':
        final ({String apiKey, String token})? parts =
            trelloCredentialParts(key);
        if (parts == null) {
          throw ThirdPartyConnectException(
            tr('Trello 格式不对: 请按 API Key|Token 粘贴'),
          );
        }
        // Trello 官方 REST API 只认 key/token 查询参数 (无请求头
        // 写法); 只发给 api.trello.com, 报错不透传请求细节。
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.trello.com/1/members/me',
          queryParameters: <String, String>{
            'key': parts.apiKey,
            'token': parts.token,
            'fields': 'id,username,fullName',
          },
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          trelloAccountLabel(resp.data),
          trelloStableId(resp.data),
        );
      case 'gitlab':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://gitlab.com/api/v4/user',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          gitlabAccountLabel(resp.data),
          gitlabStableId(resp.data),
        );
      case 'figma':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.figma.com/v1/me',
          options: Options(
            headers: <String, String>{'X-Figma-Token': key},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          figmaAccountLabel(resp.data),
          figmaStableId(resp.data),
        );
      case 'runway':
        // 官方 organization 响应无稳定账号 id, 剩余额度不能当
        // 身份, 开放连接前不校验不保存 (目录已降即将支持,
        // 这里兜底, 不发任何请求)。
        throw ThirdPartyConnectException(
          tr('Runway 官方接口没有稳定账号标识, 暂未开放连接'),
        );
      case 'elevenlabs':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.elevenlabs.io/v1/user',
          options: Options(
            headers: <String, String>{'xi-api-key': key},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          elevenLabsAccountLabel(resp.data),
          elevenLabsStableId(resp.data),
        );
      case 'kling':
        final ({String accessKey, String secretKey})? credential =
            parseKlingCredential(key);
        if (credential == null) {
          throw ThirdPartyConnectException(
            tr('Kling 要填 AccessKey:SecretKey, 中间一个英文冒号'),
          );
        }
        final String jwt = klingJwtToken(
          credential.accessKey,
          credential.secretKey,
          nowSeconds: DateTime.now().millisecondsSinceEpoch ~/ 1000,
        );
        // 官方任务列表查询探活 (只读, 不创建任务、不花额度)。
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.klingai.com/v1/videos/text2video',
          queryParameters: <String, Object>{'pageNum': 1, 'pageSize': 1},
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $jwt'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        // Kling 业务失败也回 HTTP 200 + code 非 0, 必须自己判。
        if (resp.data is! Map || (resp.data as Map)['code'] != 0) {
          throw ThirdPartyConnectException(
            tr('Kling 拒绝了这对密钥, 请确认 AccessKey 和 SecretKey 没填错'),
          );
        }
        // 无展示名, 身份认 AccessKey 哈希: 同凭据重连不新增。
        return _requireStableIdentity(
          def,
          tr('账号'),
          klingStableId(key),
        );
      case 'replicate':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.replicate.com/v1/account',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          replicateAccountLabel(resp.data),
          replicateStableId(resp.data),
        );
      case 'hugging-face':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://huggingface.co/api/whoami-v2',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          huggingFaceAccountLabel(resp.data),
          huggingFaceStableId(resp.data),
        );
      default:
        throw ThirdPartyConnectException(trf('{0} 即将支持, 还不能连接', <Object?>[def.name]));
    }
  } on ThirdPartyConnectException {
    rethrow;
  } on DioException {
    // 不透传 Dio 异常细节 (可能带请求头), 只给类别文案。
    throw ThirdPartyConnectException(trf('连不上 {0}, 请检查网络后重试', <Object?>[def.name]));
  }
}

void _throwForStatus(ThirdPartyConnectorDef def, int? statusCode) {
  if (statusCode == 200) return;
  if (statusCode == 401 || statusCode == 403) {
    throw ThirdPartyConnectException(trf('{0} 拒绝了这个密钥, 请确认密钥没填错、没过期', <Object?>[def.name]));
  }
  throw ThirdPartyConnectException(
    trf('{0} 校验失败 (HTTP {1}), 请稍后重试', <Object?>[def.name, statusCode ?? tr('未知')]),
  );
}

/// Microsoft Graph 校验: GET /me 拿账号标识; 带 [probePath] 时
/// 再探一个服务专属端点, 证明令牌带对应权限 ([scopeHint]),
/// 否则 Outlook/Teams 会被只有 User.Read 的令牌冒充连上。
Future<ThirdPartyVerifiedIdentity> _verifyMicrosoftGraph(
  Dio client,
  ThirdPartyConnectorDef def,
  String key, {
  String? probePath,
  String scopeHint = '',
}) async {
  final String token = normalizeBearerToken(key);
  _requireCleanToken(
    token,
    trf('{0} 访问令牌格式不对, 请重新粘贴完整令牌', <Object?>[def.name]),
  );
  final Options options = Options(
    headers: <String, String>{'Authorization': 'Bearer $token'},
  );
  final Response<dynamic> resp = await client.get<dynamic>(
    'https://graph.microsoft.com/v1.0/me',
    queryParameters: <String, String>{
      '\$select': 'id,displayName,mail,userPrincipalName',
    },
    options: options,
  );
  if (resp.statusCode == 401 || resp.statusCode == 403) {
    throw ThirdPartyConnectException(
      trf('{0} 拒绝了这个令牌, 访问令牌可能已过期, 请重新获取后粘贴', <Object?>[def.name]),
    );
  }
  _throwForStatus(def, resp.statusCode);
  // /me 身份门先过, 再探服务权限; 200 身份未确认不落盘 (B2)。
  final ThirdPartyVerifiedIdentity identity = _requireIdentity(
    def,
    microsoftAccountLabel(resp.data),
    microsoftStableId(resp.data),
  );
  if (probePath != null) {
    final Response<dynamic> probe = await client.get<dynamic>(
      'https://graph.microsoft.com/v1.0$probePath',
      queryParameters: <String, String>{'\$select': 'id,displayName'},
      options: options,
    );
    if (probe.statusCode == 401 || probe.statusCode == 403) {
      throw ThirdPartyConnectException(
        trf('{0} 令牌缺少 {1} 权限, 请换带这个权限的令牌后重试', <Object?>[
          def.name,
          scopeHint,
        ]),
      );
    }
    _throwForStatus(def, probe.statusCode);
    // 探针 200 也要验形状: Outlook 须 mailFolder id+displayName,
    // Teams 须 value 为列表 (空团队合法), error 形状一律拒绝。
    final Object? probeData = probe.data;
    bool probeOk = false;
    if (probeData is Map && !_hasErrorField(probeData)) {
      if (def.id == 'microsoft-teams') {
        final Object? value = probeData['value'];
        probeOk = value is List && value.every((Object? e) => e is Map);
      } else {
        probeOk = _stringId(probeData['id']) != null &&
            _cleanField(probeData['displayName']) != null;
      }
    }
    if (!probeOk) {
      throw ThirdPartyConnectException(
        trf('{0} 校验失败: 没确认到账号身份, 请确认令牌没填错后重试', <Object?>[def.name]),
      );
    }
  }
  return identity;
}

/// 自定义连接器: 用户自己加的服务 (名称/说明/服务地址/图标)。
/// 定义与密钥都只存本机安全存储; 图标为用户上传图片的 base64
/// (限大小), 没上传时页面用默认专属图标。
class CustomConnector {
  const CustomConnector({
    required this.id,
    required this.name,
    this.description = '',
    this.baseUrl = '',
    this.iconBase64,
    this.accounts = const <ThirdPartyAccount>[],
  });

  final String id;
  final String name;
  final String description;

  /// 服务地址 (可选, 如 https://api.example.com), 只作记录与展示。
  final String baseUrl;

  /// 用户上传图标的 base64 (png/jpg), 为空用默认图标。
  final String? iconBase64;

  /// 已连接账号列表 (可多个, 每账号独立密钥)。
  final List<ThirdPartyAccount> accounts;

  bool get connected => accounts.isNotEmpty;

  CustomConnector copyWith({List<ThirdPartyAccount>? accounts}) {
    return CustomConnector(
      id: id,
      name: name,
      description: description,
      baseUrl: baseUrl,
      iconBase64: iconBase64,
      accounts: accounts ?? this.accounts,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
    'id': id,
    'name': name,
    'description': description,
    'baseUrl': baseUrl,
    if (iconBase64 != null) 'iconBase64': iconBase64,
    'accounts': accounts
        .map(
          (ThirdPartyAccount a) => <String, Object?>{
            'id': a.accountId,
            if (a.accountLabel != null) 'label': a.accountLabel,
            if (a.stableId != null) 'stableId': a.stableId,
            if (a.identities.isNotEmpty) 'identities': a.identities,
            if (a.connectedAt != null) 'at': a.connectedAt!.toIso8601String(),
          },
        )
        .toList(),
  };

  static CustomConnector? fromJson(Object? data) {
    if (data is! Map) return null;
    final Object? id = data['id'];
    final Object? name = data['name'];
    if (id is! String || id.isEmpty || name is! String || name.isEmpty) {
      return null;
    }
    String text(Object? v) => v is String ? v : '';
    final Object? icon = data['iconBase64'];
    final Object? rawAccounts = data['accounts'];
    final List<ThirdPartyAccount> accounts = <ThirdPartyAccount>[];
    if (rawAccounts is List) {
      for (final Object? item in rawAccounts) {
        if (item is! Map) continue;
        final Object? aid = item['id'];
        if (aid is! String || aid.isEmpty) continue;
        final Object? label = item['label'];
        final Object? stableId = item['stableId'];
        final Object? at = item['at'];
        accounts.add(
          ThirdPartyAccount(
            accountId: aid,
            accountLabel:
                cleanThirdPartyLabel(label is String ? label : null),
            stableId: cleanThirdPartyStableId(
              stableId is String ? stableId : null,
            ),
            identities: cleanThirdPartyIdentities(item['identities']),
            connectedAt: DateTime.tryParse(at is String ? at : ''),
          ),
        );
      }
    }
    return CustomConnector(
      id: id,
      name: name,
      description: text(data['description']),
      baseUrl: text(data['baseUrl']),
      iconBase64: icon is String && icon.isNotEmpty ? icon : null,
      accounts: accounts,
    );
  }
}

/// 自定义连接器存储: 定义列表 + 每家一把密钥, 全在本机安全存储。
class CustomConnectorStore {
  CustomConnectorStore({SecretStore? secrets})
    : _secrets = secrets ?? FlutterSecureSecretStore();

  final SecretStore _secrets;

  static const String _defsKey = 'custom_connectors.defs';
  static String _keyKey(String id) => 'custom_connectors.$id.key';
  static String _accountKeyKey(String id, String accountId) =>
      'custom_connectors.$id.account.$accountId.key';

  /// 图标 base64 上限 (约 384KB 原图), 防安全存储塞爆。
  static const int maxIconBase64Length = 512 * 1024;

  Future<List<CustomConnector>> _readDefs() async {
    final String? raw = await _secrets.read(_defsKey);
    if (raw == null || raw.trim().isEmpty) return <CustomConnector>[];
    try {
      final Object? decoded = jsonDecode(raw);
      if (decoded is! List) return <CustomConnector>[];
      return decoded
          .map(CustomConnector.fromJson)
          .whereType<CustomConnector>()
          .toList();
    } catch (_) {
      return <CustomConnector>[];
    }
  }

  Future<void> _writeDefs(List<CustomConnector> defs) {
    return _secrets.write(
      _defsKey,
      jsonEncode(defs.map((CustomConnector d) => d.toJson()).toList()),
    );
  }

  Future<List<CustomConnector>> list() async {
    final List<CustomConnector> defs = await _readDefs();
    final List<CustomConnector> out = <CustomConnector>[];
    for (final CustomConnector def in defs) {
      if (def.accounts.isNotEmpty) {
        out.add(def);
        continue;
      }
      // 旧单账号迁移: 旧密钥合成一个账号条目。
      final String? key = await _secrets.read(_keyKey(def.id));
      if (key != null && key.trim().isNotEmpty) {
        out.add(
          def.copyWith(
            accounts: const <ThirdPartyAccount>[
              ThirdPartyAccount(accountId: 'legacy'),
            ],
          ),
        );
      } else {
        out.add(def);
      }
    }
    return out;
  }

  /// 新建自定义连接器; [key] 非空时同时保存密钥 (即已连接)。
  Future<CustomConnector> add({
    required String name,
    String description = '',
    String baseUrl = '',
    String? iconBase64,
    String key = '',
    String accountLabel = '',
  }) async {
    final String trimmedName = name.trim();
    if (trimmedName.isEmpty) {
      throw ThirdPartyConnectException(tr('请先填连接器名称'));
    }
    if (iconBase64 != null && iconBase64.length > maxIconBase64Length) {
      throw ThirdPartyConnectException(tr('图标图片太大了, 换一张小一点的'));
    }
    final List<CustomConnector> defs = await _readDefs();
    final String id =
        'custom-${DateTime.now().microsecondsSinceEpoch.toRadixString(36)}';
    final CustomConnector def = CustomConnector(
      id: id,
      name: trimmedName,
      description: description.trim(),
      baseUrl: baseUrl.trim(),
      iconBase64: iconBase64,
    );
    if (key.trim().isNotEmpty) {
      final String accountId =
          'acct-${DateTime.now().microsecondsSinceEpoch.toRadixString(36)}';
      final CustomConnector withAccount = def.copyWith(
        accounts: <ThirdPartyAccount>[
          ThirdPartyAccount(
            accountId: accountId,
            accountLabel: cleanThirdPartyLabel(accountLabel),
            connectedAt: DateTime.now(),
          ),
        ],
      );
      defs.add(withAccount);
      await _writeDefs(defs);
      await _secrets.write(_accountKeyKey(id, accountId), key.trim());
      return withAccount;
    }
    defs.add(def);
    await _writeDefs(defs);
    return def;
  }

  /// 再连接一个账号 (或第一个): 新增独立条目与密钥。
  Future<void> connect(
    String id,
    String rawKey, {
    String accountLabel = '',
  }) async {
    final String key = rawKey.trim();
    if (key.isEmpty) {
      throw ThirdPartyConnectException(tr('请先粘贴密钥'));
    }
    final List<CustomConnector> defs = await list();
    final int index = defs.indexWhere((CustomConnector d) => d.id == id);
    if (index < 0) {
      throw ThirdPartyConnectException(tr('这个自定义连接器不存在了'));
    }
    final String accountId =
        'acct-${DateTime.now().microsecondsSinceEpoch.toRadixString(36)}';
    final List<ThirdPartyAccount> accounts =
        List<ThirdPartyAccount>.of(defs[index].accounts)..add(
          ThirdPartyAccount(
            accountId: accountId,
            accountLabel: cleanThirdPartyLabel(accountLabel),
            connectedAt: DateTime.now(),
          ),
        );
    // 旧单账号密钥搬进它自己的账号键。
    if (accounts.any((ThirdPartyAccount a) => a.accountId == 'legacy')) {
      final String? legacyKey = await _secrets.read(_keyKey(id));
      if (legacyKey != null && legacyKey.trim().isNotEmpty) {
        await _secrets.write(_accountKeyKey(id, 'legacy'), legacyKey.trim());
      }
      await _secrets.delete(_keyKey(id));
    }
    defs[index] = defs[index].copyWith(accounts: accounts);
    await _writeDefs(defs);
    await _secrets.write(_accountKeyKey(id, accountId), key);
  }

  /// 断开单个账号; 不指定时断开全部。定义保留, 需要时重新粘贴。
  Future<void> disconnect(String id, {String? accountId}) async {
    final List<CustomConnector> defs = await list();
    final int index = defs.indexWhere((CustomConnector d) => d.id == id);
    if (index < 0) return;
    final List<ThirdPartyAccount> removed = accountId == null
        ? defs[index].accounts
        : defs[index].accounts
              .where((ThirdPartyAccount a) => a.accountId == accountId)
              .toList();
    for (final ThirdPartyAccount a in removed) {
      await _secrets.delete(_accountKeyKey(id, a.accountId));
    }
    if (accountId == null || accountId == 'legacy') {
      await _secrets.delete(_keyKey(id));
    }
    final List<ThirdPartyAccount> kept = accountId == null
        ? <ThirdPartyAccount>[]
        : defs[index].accounts
              .where((ThirdPartyAccount a) => a.accountId != accountId)
              .toList();
    defs[index] = defs[index].copyWith(accounts: kept);
    await _writeDefs(defs);
  }

  /// 删除: 定义与全部账号密钥一起删。
  Future<void> delete(String id) async {
    final List<CustomConnector> defs = await list();
    for (final CustomConnector d in defs.where(
      (CustomConnector d) => d.id == id,
    )) {
      for (final ThirdPartyAccount a in d.accounts) {
        await _secrets.delete(_accountKeyKey(id, a.accountId));
      }
    }
    defs.removeWhere((CustomConnector d) => d.id == id);
    await _writeDefs(defs);
    await _secrets.delete(_keyKey(id));
  }

  Future<String?> readKey(String id, {String? accountId}) async {
    if (accountId != null) {
      if (accountId == 'legacy') {
        final String? moved = await _secrets.read(_accountKeyKey(id, 'legacy'));
        if (moved != null) return moved;
        return _secrets.read(_keyKey(id));
      }
      return _secrets.read(_accountKeyKey(id, accountId));
    }
    final List<CustomConnector> defs = await list();
    for (final CustomConnector d in defs) {
      if (d.id == id && d.accounts.isNotEmpty) {
        return readKey(id, accountId: d.accounts.first.accountId);
      }
    }
    return null;
  }
}

final Provider<CustomConnectorStore> customConnectorStoreProvider =
    Provider<CustomConnectorStore>((ref) => CustomConnectorStore());
