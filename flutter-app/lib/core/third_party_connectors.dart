import 'dart:convert';

import 'package:flutter/foundation.dart' show debugPrint;

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'api_client.dart';
import 'config.dart';
import 'connector_cloud_sync.dart';
import 'connector_sync_pipeline.dart';
import 'data_pay_probes.dart';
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
/// - 数据与支付 (第 4 批): Stripe/Supabase/Firebase 走官方 HTTPS
///   接口验令牌; Shopify/PayPal 复合粘贴 (域名/环境写在同一格里,
///   校验域名与环境); PostgreSQL/MongoDB 手写 SCRAM-SHA-256
///   探活真连真认证 (见 data_pay_probes.dart), 不支持的形态
///   (mongodb+srv 等) 如实报错。全部只做连接与账号状态, agent
///   还不能经 Octopus 读写这些服务的数据, 文案如实标注。
/// - 邮箱连接器当前只做连接与账号状态: 令牌不发 Hub, agent 还不能
///   经 Octopus 读邮件, 页面文案如实标注, 不冒充已打通。
/// - 通讯类 (Discord / Telegram / WhatsApp / Zoom / Microsoft 365 /
///   Outlook / Teams, Slack 已有) 只走官方 API / OAuth: Discord 与
///   Telegram 是官方 Bot API (连 Bot, 不是个人账号, 不碰 self-bot /
///   逆向协议), WhatsApp 是 Meta 官方 Cloud API (Business 平台,
///   不是个人 WhatsApp), Zoom 是官方 OAuth 访问令牌, Microsoft
///   三家是 Microsoft Graph 访问令牌。当前只做连接与账号状态,
///   agent 还不能经 Octopus 收发消息, 文案如实标注。
/// - 品牌 logo (2026-12-22 主人令补齐): 52 家全有官方 logo,
///   取自各家官方域名声明的站点图标文件/官方品牌 CDN, 不改色
///   不重绘, 来源逐家记 assets/connectors/SOURCES.md; azure/jira
///   为母品牌站点图标, salesforce 为官方 32px favicon。通讯类校验必须同时解析到
///   label 与稳定账号 id 才落盘 (200 坏形状 fail-closed), 去重
///   以稳定 id 为键, 与第 2/5 批同口径。
/// - 第 2 批协作 (Dropbox/Airtable/Jira/Linear/Asana/Trello/GitLab/
///   Figma) 走各家官方 API + 用户自带令牌校验; Jira 需站点+邮箱+
///   令牌、Trello 需 API Key+Token, 按 keyHelp 的格式整串粘贴,
///   整串只存本机安全存储。Canva 官方 Connect API/MCP 只走 OAuth
///   且需先注册 Developer Portal 应用, 无个人密钥自带路, 标
///   comingSoon, 不收 client secret。第 2 批 8 家校验必须解析到
///   稳定账号 id 才落盘 (200+坏形状 fail-closed), 去重以稳定 id
///   为键, label 只作展示 (同名不覆盖, 改名不重复)。
/// - 第 3 批 CRM/云/DevOps (Salesforce/HubSpot/Vercel/AWS/Azure/
///   GCP/Sentry) 同样必须解析到服务器确认的稳定 id 才落盘
///   (organization_id / portalId / user 或 team id / STS Account /
///   服务器返回的 tenantId+subscriptionId / 首个可见 projectId /
///   org 数字 id/slug), 200+坏形状一律拒绝且零落盘, label 只作展示;
///   GCP 无可见项目无法区分账号, 拒绝保存不合成共享身份。
///   多字段凭据 (Salesforce/AWS/Azure) 按 keyHelp 的 JSON 整串
///   粘贴, 整串只存本机安全存储。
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
///   是不同条目, 邮箱相交不得越过频道冲突合并)。

/// 工具页分类分组 (主人 2026-12-22: 三方工具缺少分类)。
/// 顺序即工具页分组展示顺序; 每家连接器必须归一类, 不留无分类。
enum ThirdPartyCategory {
  communication,
  office,
  development,
  dataPayment,
  ai,
  social,
  design;

  String get label => switch (this) {
        ThirdPartyCategory.communication => tr('通讯'),
        ThirdPartyCategory.office => tr('办公协作'),
        ThirdPartyCategory.development => tr('开发与云'),
        ThirdPartyCategory.dataPayment => tr('数据与支付'),
        ThirdPartyCategory.ai => tr('AI'),
        ThirdPartyCategory.social => tr('社交与内容'),
        ThirdPartyCategory.design => tr('设计'),
      };
}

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
    this.category = ThirdPartyCategory.office,
    this.keyHint = '',
    this.keyHelp = '',
    this.logoAsset,
    this.googleSignIn = false,
    this.notionSignIn = false,
    this.googleScope = '',
    this.labelIsIdentity = true,
    this.keyFields = const <ConnectorKeyField>[],
    this.keyJoin = ConnectorKeyJoin.pipe,
    this.tokenTtl,
  });

  final String id;
  final String name;
  final String description;
  final ThirdPartyAuthKind authKind;

  /// 工具页分类分组; 目录内每家显式指定, 默认值只给自定义工具。
  final ThirdPartyCategory category;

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

  /// 复合凭据的多字段表单定义 (第 8 条连接简化): 非空时连接弹窗
  /// 按字段逐格填, 提交时拼回历史整串格式再走原校验/存储,
  /// 存量整串与云端同步格式不变。空 = 单格粘贴。
  final List<ConnectorKeyField> keyFields;

  /// 多字段拼回整串的方式: 竖线 / 冒号 / JSON 对象。
  final ConnectorKeyJoin keyJoin;

  /// 粘贴令牌的大致有效期 (短命 OAuth 访问令牌才标): 健康状态
  /// 按 connectedAt + tokenTtl 提醒可能过期。一键登录可刷新
  /// 的家不标 (null = 不按时间判过期)。只是提醒口径, 不是
  /// 对方服务器的过期裁决, 文案一律说「可能」。
  final Duration? tokenTtl;

  bool get canConnect => authKind == ThirdPartyAuthKind.apiKey;

  /// 有一键登录 (已有官方 OAuth, 不新注册) 时粘贴降为高级折叠。
  bool get hasOneClickLogin => googleSignIn || notionSignIn;
}

/// 复合凭据的一个表单字段。label 是已翻译的展示名;
/// secret 字段用密码框遮蔽; optional 可留空 (拼 JSON 时省略)。
class ConnectorKeyField {
  const ConnectorKeyField(
    this.label, {
    this.secret = true,
    this.optional = false,
    this.jsonKey,
    this.hint,
  });

  final String label;
  final bool secret;
  final bool optional;

  /// JSON 拼串时的键名 (keyJoin == json 时必填)。
  final String? jsonKey;

  /// 输入框提示 (如环境填 live / sandbox)。
  final String? hint;
}

enum ConnectorKeyJoin { pipe, colon, json }

/// 多字段值拼回历史整串: 逐格 trim, 竖线/冒号直拼,
/// JSON 省略空的可选字段。校验与存储仍认整串, 不迁移存量。
String composeConnectorKey(
  ThirdPartyConnectorDef def,
  List<String> values,
) {
  final List<String> trimmed = <String>[
    for (final String v in values) v.trim(),
  ];
  switch (def.keyJoin) {
    case ConnectorKeyJoin.pipe:
      return trimmed.join('|');
    case ConnectorKeyJoin.colon:
      return trimmed.join(':');
    case ConnectorKeyJoin.json:
      final Map<String, String> obj = <String, String>{};
      for (int i = 0; i < def.keyFields.length && i < trimmed.length; i++) {
        final ConnectorKeyField field = def.keyFields[i];
        if (trimmed[i].isEmpty && field.optional) continue;
        obj[field.jsonKey ?? field.label] = trimmed[i];
      }
      return jsonEncode(obj);
  }
}

/// 整串粘贴自动拆格 (老用户照旧格式整串粘进第一格时):
/// 竖线/冒号按前 n-1 个分隔符拆 (末格可含分隔符),
/// JSON 按 jsonKey 取值。拆不出返回 null, 不猜。
List<String>? splitConnectorKey(ThirdPartyConnectorDef def, String whole) {
  final String text = whole.trim();
  if (def.keyFields.isEmpty || text.isEmpty) return null;
  if (def.keyJoin == ConnectorKeyJoin.json) {
    try {
      final Object? decoded = jsonDecode(text);
      if (decoded is! Map) return null;
      // 必填键必须全在且为非空字符串才拆: {} / 无关 JSON / 缺
      // 必填 / 数值型一律不拆, 免得全空结果把各格清掉 (B3)。
      // 可选键可缺; 在场也必须是字符串 (空串按未填)。
      final List<String> parts = <String>[];
      for (final ConnectorKeyField f in def.keyFields) {
        final Object? value = decoded[f.jsonKey ?? f.label];
        if (value == null) {
          if (!f.optional) return null;
          parts.add('');
        } else if (value is String) {
          if (!f.optional && value.trim().isEmpty) return null;
          parts.add(value.trim());
        } else {
          return null;
        }
      }
      return parts;
    } catch (_) {
      return null;
    }
  }
  final String sep = def.keyJoin == ConnectorKeyJoin.pipe ? '|' : ':';
  if (!text.contains(sep)) return null;
  final List<String> parts = <String>[];
  String rest = text;
  for (int i = 0; i < def.keyFields.length - 1; i++) {
    final int at = rest.indexOf(sep);
    if (at < 0) return null;
    parts.add(rest.substring(0, at).trim());
    rest = rest.substring(at + 1);
  }
  parts.add(rest.trim());
  if (parts.any((String v) => v.isEmpty)) return null;
  return parts;
}

/// 连接器账号健康状态 (第 8 条): 只用已有可见字段判定,
/// 不探活不发请求。过期是按 TTL 的提醒口径 (可能过期)。
enum ConnectorAccountHealth {
  ok,
  expiringSoon,
  likelyExpired,
  degraded,
  pendingSync,
}

/// 单账号健康: 云端降级/待同步是已知事实优先于时间推测;
/// 无 connectedAt 或无 TTL 不按时间判, 如实 ok。
ConnectorAccountHealth connectorAccountHealth(
  ThirdPartyConnectorDef def,
  ThirdPartyAccount account, {
  required DateTime now,
}) {
  if (account.cloudDegraded) return ConnectorAccountHealth.degraded;
  if (account.cloudPendingSync) return ConnectorAccountHealth.pendingSync;
  final Duration? ttl = def.tokenTtl;
  final DateTime? at = account.connectedAt;
  if (ttl == null || at == null) return ConnectorAccountHealth.ok;
  final DateTime expiresAt = at.add(ttl);
  if (!now.isBefore(expiresAt)) return ConnectorAccountHealth.likelyExpired;
  // 剩最后 1/4 有效期 (至少提前 15 分钟) 就提醒。
  final Duration quarter =
      Duration(milliseconds: ttl.inMilliseconds ~/ 4);
  final Duration warnWindow = quarter > const Duration(minutes: 15)
      ? quarter
      : const Duration(minutes: 15);
  if (expiresAt.difference(now) <= warnWindow) {
    return ConnectorAccountHealth.expiringSoon;
  }
  return ConnectorAccountHealth.ok;
}

/// 一家连接器的汇总健康: 任一账号可能过期最优先提醒,
/// 其次即将过期, 再其次全降级; 无账号返回 null (未连接)。
ConnectorAccountHealth? connectorHealth(
  ThirdPartyConnection connection, {
  required DateTime now,
}) {
  if (connection.accounts.isEmpty) return null;
  final List<ConnectorAccountHealth> all = <ConnectorAccountHealth>[
    for (final ThirdPartyAccount a in connection.accounts)
      connectorAccountHealth(connection.def, a, now: now),
  ];
  if (all.contains(ConnectorAccountHealth.likelyExpired)) {
    return ConnectorAccountHealth.likelyExpired;
  }
  if (all.contains(ConnectorAccountHealth.expiringSoon)) {
    return ConnectorAccountHealth.expiringSoon;
  }
  if (all.every((ConnectorAccountHealth h) =>
      h == ConnectorAccountHealth.degraded)) {
    return ConnectorAccountHealth.degraded;
  }
  if (all.contains(ConnectorAccountHealth.pendingSync)) {
    return ConnectorAccountHealth.pendingSync;
  }
  return ConnectorAccountHealth.ok;
}

/// 可添加的第三方连接目录。页面按 category 分组展示, 组内保持此顺序。
/// agent 产品 (Gemini/Antigravity/Manus/Cue 等) 不在这里, 见
/// connectable_agents.dart 的 Agents 页目录。
List<ThirdPartyConnectorDef> get thirdPartyConnectorCatalog =>
    <ThirdPartyConnectorDef>[
  ThirdPartyConnectorDef(
    id: 'github',
    category: ThirdPartyCategory.development,
    logoAsset: 'assets/connectors/logo-github.png',
    name: 'GitHub',
    description: tr('仓库、Issue 与 PR'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Personal Access Token',
    keyHelp: tr('在 GitHub 设置里生成 Personal Access Token 后粘贴到这里。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'crosswalk',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-crosswalk.png',
    name: 'Crosswalk',
    description: tr('消息板、任务与共享文件'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Crosswalk API 密钥'),
    keyHelp: tr('在 Crosswalk 的密钥页生成 API 密钥后粘贴到这里。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'google-workspace',
    category: ThirdPartyCategory.office,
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
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'gmail',
    category: ThirdPartyCategory.office,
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
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读邮件。'),
  ),
  ThirdPartyConnectorDef(
    id: 'notion',
    category: ThirdPartyCategory.office,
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
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'slack',
    category: ThirdPartyCategory.communication,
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
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'discord',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-discord.png',
    name: 'Discord',
    description: tr('服务器频道消息 (Bot)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'Discord Bot Token',
    keyHelp:
        tr('在 discord.com/developers/applications 新建应用, 在 Bot 页复制 Bot Token 粘贴到这里, 并把 Bot 邀请进服务器。') +
        tr('不要粘贴个人账号 token。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'telegram',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-telegram.png',
    name: 'Telegram',
    description: tr('Bot 消息 (官方 Bot API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Telegram Bot Token (@BotFather)'),
    keyHelp:
        tr('在 Telegram 里找 @BotFather 用 /newbot 建 Bot, 复制它给的 Bot Token 粘贴到这里。') +
        tr('这是官方 Bot API, 连的是 Bot 不是个人账号。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'whatsapp',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-whatsapp.png',
    name: 'WhatsApp',
    description: tr('WhatsApp Business (Meta Cloud API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'phone_number_id:access_token',
    keyJoin: ConnectorKeyJoin.colon,
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField('Phone Number ID', secret: false),
      ConnectorKeyField('Access Token'),
    ],
    keyHelp:
        tr('走 Meta 官方 WhatsApp Cloud API (Business 平台), 不是个人 WhatsApp 账号。') +
        tr('在 Meta 开发者后台 WhatsApp > API Setup 拿到 Phone Number ID 和访问令牌 (建议系统用户长期令牌, 权限 whatsapp_business_messaging / whatsapp_business_management), 按 phone_number_id:access_token 格式粘贴。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'zoom',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-zoom.png',
    name: 'Zoom',
    description: tr('会议与用户 (OAuth)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Zoom OAuth 访问令牌'),
    tokenTtl: const Duration(hours: 1),
    keyHelp:
        tr('在 marketplace.zoom.us 建 Server-to-Server OAuth 或 OAuth 应用, 用它换到的 OAuth 访问令牌粘贴到这里。') +
        tr('应用需带读用户权限: Server-to-Server 用 user:read:admin, 用户级 OAuth 用 user:read:user。') +
        tr('访问令牌约 1 小时过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'microsoft-365',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-microsoft-365.png',
    name: 'Microsoft 365',
    description: tr('Microsoft Graph 账号'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (User.Read)'),
    tokenTtl: const Duration(hours: 1),
    keyHelp:
        tr('粘贴 Microsoft Graph 访问令牌 (至少 User.Read), 可在 Microsoft Entra 应用或 Graph Explorer 里获取。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'outlook',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-outlook.png',
    name: 'Outlook',
    description: tr('Microsoft 邮箱 (Graph)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (Mail.ReadBasic)'),
    tokenTtl: const Duration(hours: 1),
    keyHelp:
        tr('粘贴带 Mail.ReadBasic 和 User.Read 的 Microsoft Graph 访问令牌, 可在 Microsoft Entra 应用或 Graph Explorer 里获取。') +
        tr('连接校验只探收件箱文件夹, 只证明 Mail.ReadBasic, 不证明能读邮件正文或附件。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读邮件。'),
  ),
  ThirdPartyConnectorDef(
    id: 'microsoft-teams',
    category: ThirdPartyCategory.communication,
    logoAsset: 'assets/connectors/logo-microsoft-teams.png',
    name: 'Microsoft Teams',
    description: tr('团队与频道 (Graph)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Microsoft Graph 访问令牌 (Team.ReadBasic.All)'),
    tokenTtl: const Duration(hours: 1),
    keyHelp:
        tr('粘贴带 Team.ReadBasic.All 和 User.Read 的 Microsoft Graph 访问令牌, 需要工作/学校账号。') +
        tr('令牌会过期, 过期后重新粘贴; 官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 收发消息。'),
  ),
  ThirdPartyConnectorDef(
    id: 'openai-api',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-openai-api.png',
    name: 'OpenAI API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('OpenAI API 密钥'),
    keyHelp: tr('在 platform.openai.com 的 API keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'anthropic-api',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-anthropic-api.png',
    name: 'Anthropic API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Anthropic API 密钥'),
    keyHelp: tr('在 console.anthropic.com 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'grok-api',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-grok-api.png',
    name: 'Grok API (xAI)',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Grok API 密钥'),
    keyHelp: tr('在 console.x.ai 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'perplexity-api',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-perplexity-api.png',
    name: 'Perplexity API',
    description: tr('模型 API 凭据 (非 agent 本体)'),
    authKind: ThirdPartyAuthKind.apiKey,
    labelIsIdentity: false,
    keyHint: tr('Perplexity API 密钥'),
    keyHelp: tr('在 console.perplexity.ai 的 API Keys 页生成密钥后粘贴到这里。') +
        tr('这是模型 API 凭据, 不是 agent 本体连接, 不带历史会话与任务。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'youtube',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-youtube.png',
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
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'x',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-x.png',
    name: 'X',
    description: tr('帖子与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'instagram',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-instagram.png',
    name: 'Instagram',
    description: tr('帖子与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'tiktok',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-tiktok.png',
    name: 'TikTok',
    description: tr('视频与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'linkedin',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-linkedin.png',
    name: 'LinkedIn',
    description: tr('动态与账号 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'reddit',
    category: ThirdPartyCategory.social,
    logoAsset: 'assets/connectors/logo-reddit.png',
    name: 'Reddit',
    description: tr('帖子与社区 (官方 OAuth, 即将支持)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('官方接入走 OAuth 授权, 需要先注册开发者应用并完成审核, ') +
        tr('还不能连接; 不接受粘贴账号密码或非官方令牌。'),
  ),
  ThirdPartyConnectorDef(
    id: 'postgresql',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-postgresql.png',
    name: 'PostgreSQL',
    description: tr('数据库 (连接串探活)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('PostgreSQL 连接串'),
    keyHelp:
        tr('粘贴完整连接串, 如 postgresql://用户:密码@主机:5432/数据库。') +
        tr('连接时会真连一次并完成 SCRAM-SHA-256 认证, 通了才保存; ') +
        tr('不会执行任何查询。建议用只读账号, 并加 ?sslmode=require。') +
        tr('连接串加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 查这个数据库。'),
  ),
  ThirdPartyConnectorDef(
    id: 'mongodb',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-mongodb.png',
    name: 'MongoDB',
    description: tr('数据库 (连接串探活)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('MongoDB 连接串'),
    keyHelp:
        tr('粘贴标准连接串, 如 mongodb://用户:密码@主机:27017/数据库。') +
        tr('带用户时真连一次并完成 SCRAM-SHA-256 认证, 通了才保存; ') +
        tr('不带用户只验连通, 标签会标 unauthenticated。') +
        tr('不会读任何数据。mongodb+srv:// 暂不支持 (需要 DNS 查询), ') +
        tr('请在 Atlas 的 Connect 里选标准连接串 (standard connection string), ') +
        tr('并按需加 ?tls=true 与 authSource (探活只认 tls/ssl 与 authSource, ') +
        tr('其他连接选项会被忽略, 证书校验不会因此关闭)。建议用只读账号。') +
        tr('连接串加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 查这个数据库。'),
  ),
  ThirdPartyConnectorDef(
    id: 'supabase',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-supabase.png',
    name: 'Supabase',
    description: tr('项目与数据库'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Supabase Personal Access Token'),
    keyHelp:
        tr('在 supabase.com/dashboard/account/tokens 生成 Personal ') +
        tr('Access Token (sbp_ 开头) 粘贴到这里, 用官方 Management API 校验。') +
        tr('项目的 anon / service_role 密钥不是这个, 不要粘贴那些。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读写 Supabase。'),
  ),
  ThirdPartyConnectorDef(
    id: 'firebase',
    category: ThirdPartyCategory.development,
    logoAsset: 'assets/connectors/logo-firebase.png',
    name: 'Firebase',
    description: tr('Google Firebase 项目'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Google OAuth 访问令牌 (备路)'),
    tokenTtl: const Duration(hours: 1),
    keyHelp:
        tr('粘贴 Google OAuth 访问令牌 (access token) 连接: 可用 ') +
        tr('gcloud auth print-access-token 获取, 用官方 Firebase ') +
        tr('Management API 校验。有效期较短, 过期后重新粘贴; ') +
        tr('官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 读写 Firebase。'),
  ),
  ThirdPartyConnectorDef(
    id: 'stripe',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-stripe.png',
    name: 'Stripe',
    description: tr('支付与账单'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Stripe 受限密钥 (rk_ 开头)'),
    keyHelp:
        tr('在 Stripe Dashboard 的 Developers > API keys 里新建 ') +
        tr('Restricted key (rk_ 开头), 只给读权限, 粘贴到这里, ') +
        tr('用官方接口校验账号。不要粘贴 pk_ 公开密钥 (校验不了), ') +
        tr('也尽量不要用 sk_ 全权密钥。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 操作 Stripe。'),
  ),
  ThirdPartyConnectorDef(
    id: 'shopify',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-shopify.png',
    name: 'Shopify',
    description: tr('店铺与订单'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('店铺域名|Admin API 令牌'),
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField(tr('店铺域名'),
          secret: false, hint: 'my-store.myshopify.com'),
      ConnectorKeyField('Admin API Token'),
    ],
    keyHelp:
        tr('按「店铺域名|令牌」一格粘贴, 如 my-store.myshopify.com|shpat_xxx。') +
        tr('令牌在店铺后台 Settings > Apps and sales channels > ') +
        tr('Develop apps 里新建自定义应用, 只给需要的读权限后生成 ') +
        tr('Admin API access token。连接时校验域名并真连店铺接口。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 操作 Shopify。'),
  ),
  ThirdPartyConnectorDef(
    id: 'paypal',
    category: ThirdPartyCategory.dataPayment,
    logoAsset: 'assets/connectors/logo-paypal.png',
    name: 'PayPal',
    description: tr('支付与收款'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('live|Client ID|Secret'),
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField(tr('环境'), secret: false, hint: 'live / sandbox'),
      ConnectorKeyField('Client ID', secret: false),
      ConnectorKeyField('Secret'),
    ],
    keyHelp:
        tr('按「环境|Client ID|Secret」一格粘贴, 环境必须写明 live 或 ') +
        tr('sandbox, 如 live|你的ClientID|你的Secret。凭据在 ') +
        tr('developer.paypal.com 的 Apps & Credentials 里创建应用后获取; ') +
        tr('连接时用官方 OAuth 接口换一次令牌校验, 不做任何交易。') +
        tr('凭据加密存入云端 Hub 密钥库, 本机只作缓存; ') +
        tr('目前只做连接与账号状态, agent 还不能经 Octopus 操作 PayPal。'),
  ),
  ThirdPartyConnectorDef(
    id: 'dropbox',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-dropbox.png',
    name: 'Dropbox',
    description: tr('文件与共享文件夹'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Dropbox 访问令牌'),
    tokenTtl: const Duration(hours: 4),
    keyHelp:
        tr('在 dropbox.com/developers/apps 新建 app, 在 app 的 Settings ') +
        tr('页用 Generated access token 生成访问令牌后粘贴到这里。') +
        tr('这种令牌短期有效 (约 4 小时), 过期后重新生成再粘贴; ') +
        tr('官方 OAuth 一键登录需要先注册应用, 后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'airtable',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-airtable.png',
    name: 'Airtable',
    description: tr('表格数据库与记录'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Airtable Personal Access Token'),
    keyHelp:
        tr('在 airtable.com/create/tokens 创建 Personal Access Token, ') +
        tr('勾选需要的权限和 base (建议含 user.email:read, 连上显示邮箱) ') +
        tr('后粘贴到这里。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'jira',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-jira.png',
    name: 'Jira',
    description: tr('项目、Issue 与看板 (Jira Cloud)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('站点|邮箱|API 令牌'),
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField(tr('站点'),
          secret: false, hint: 'your-site.atlassian.net'),
      ConnectorKeyField(tr('邮箱'), secret: false),
      ConnectorKeyField('API Token'),
    ],
    keyHelp:
        tr('在 id.atlassian.com/manage-profile/security/api-tokens ') +
        tr('创建 API 令牌, 按「站点|邮箱|API 令牌」格式粘贴, 如 ') +
        tr('your-site.atlassian.net|you@example.com|令牌。') +
        tr('只支持 Jira Cloud (atlassian.net 站点); ') +
        tr('整串加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'linear',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-linear.png',
    name: 'Linear',
    description: tr('Issue、项目与周期'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Linear Personal API Key'),
    keyHelp:
        tr('在 Linear 的 Settings > Account > Security & access ') +
        tr('里创建 Personal API Key 后粘贴到这里。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'asana',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-asana.png',
    name: 'Asana',
    description: tr('任务与项目'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Asana Personal Access Token'),
    keyHelp:
        tr('在 Asana 的 My settings > Apps > Manage Developer Apps ') +
        tr('里 Create new token, 复制 Personal Access Token 粘贴到这里。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'trello',
    category: ThirdPartyCategory.office,
    logoAsset: 'assets/connectors/logo-trello.png',
    name: 'Trello',
    description: tr('看板、列表与卡片'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('API Key|Token'),
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField('API Key'),
      ConnectorKeyField('Token'),
    ],
    keyHelp:
        tr('在 trello.com/power-ups/admin 新建 Power-Up 拿到 API Key, ') +
        tr('再在同一页生成 Token, 按「API Key|Token」格式粘贴。') +
        tr('校验时按 Trello 官方方式把 Key 与 Token 发给 api.trello.com; ') +
        tr('整串加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'gitlab',
    category: ThirdPartyCategory.development,
    logoAsset: 'assets/connectors/logo-gitlab.png',
    name: 'GitLab',
    description: tr('仓库、Issue 与 MR (gitlab.com)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('GitLab Personal Access Token'),
    keyHelp:
        tr('在 gitlab.com/-/user_settings/personal_access_tokens ') +
        tr('创建 Personal Access Token (建议勾 read_api) 后粘贴到这里。') +
        tr('只支持 gitlab.com, 自建实例后续支持。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'figma',
    category: ThirdPartyCategory.design,
    logoAsset: 'assets/connectors/logo-figma.png',
    name: 'Figma',
    description: tr('设计文件与评论'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Figma Personal Access Token'),
    keyHelp:
        tr('在 Figma 的 Settings > Security > Personal access tokens ') +
        tr('里生成令牌 (建议勾 current_user:read) 后粘贴到这里。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'canva',
    category: ThirdPartyCategory.design,
    logoAsset: 'assets/connectors/logo-canva.png',
    name: 'Canva',
    description: tr('设计与品牌模板 (官方 OAuth 待接入)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp:
        tr('Canva 官方 Connect API 与 MCP 只走 OAuth, 没有个人 API ') +
        tr('密钥自带路; 需要先在 Developer Portal 注册应用并配置回调 ') +
        tr('才能一键登录, 接入前还不能连接, 不要把 client secret 填进来。'),
  ),
  // CRM/云/DevOps 第 3 批: 只走官方 API 校验。
      ThirdPartyConnectorDef(
        id: 'salesforce',
        category: ThirdPartyCategory.office,
        logoAsset: 'assets/connectors/logo-salesforce.png',
        name: 'Salesforce',
        description: tr('CRM 客户与商机'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('Salesforce 凭据 JSON'),
        tokenTtl: const Duration(hours: 2),
        keyJoin: ConnectorKeyJoin.json,
        keyFields: <ConnectorKeyField>[
          ConnectorKeyField('Instance URL',
              secret: false,
              jsonKey: 'instance_url',
              hint: 'https://your-domain.my.salesforce.com'),
          ConnectorKeyField('Access Token', jsonKey: 'access_token'),
        ],
        keyHelp: tr('Salesforce 官方 OAuth 没有单把密钥: 访问令牌必须和实例地址成对。') +
            tr('粘贴一行 JSON: {"instance_url":"https://你的域名.my.salesforce.com",') +
            tr('"access_token":"..."}。令牌在 Salesforce 官方 OAuth 流程里获取, ') +
            tr('有效期较短, 过期后重新粘贴。官方 OAuth 一键登录需要先注册 Connected App, 后续支持。') +
            tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'hubspot',
        category: ThirdPartyCategory.office,
        logoAsset: 'assets/connectors/logo-hubspot.png',
        name: 'HubSpot',
        description: tr('CRM 联系人与营销'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('HubSpot Private App 令牌'),
        keyHelp:
            tr('在 HubSpot 设置的 Integrations > Private Apps 里新建 private app, ') +
                tr('勾上 account-info 读取权限, 复制 access token (pat- 开头) 粘贴到这里。') +
                tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'vercel',
        category: ThirdPartyCategory.development,
        logoAsset: 'assets/connectors/logo-vercel.png',
        name: 'Vercel',
        description: tr('部署与项目'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('Vercel Access Token'),
        keyHelp: tr('在 Vercel 的 Account Settings > Tokens 里新建 token 后粘贴到这里。') +
            tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'aws',
        category: ThirdPartyCategory.development,
        logoAsset: 'assets/connectors/logo-aws.png',
        name: 'AWS',
        description: tr('云服务与基础设施'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('AWS 凭据 JSON'),
        keyJoin: ConnectorKeyJoin.json,
        keyFields: <ConnectorKeyField>[
          ConnectorKeyField('Access Key ID',
              secret: false, jsonKey: 'access_key_id'),
          ConnectorKeyField('Secret Access Key',
              jsonKey: 'secret_access_key'),
          ConnectorKeyField(tr('Session Token (可选)'),
              optional: true, jsonKey: 'session_token'),
          ConnectorKeyField(tr('Region (可选)'),
              secret: false, optional: true, jsonKey: 'region',
              hint: 'us-east-1'),
        ],
        keyHelp: tr('AWS 没有单把密钥: Access Key 与 Secret 必须成对, 优先用短期凭据。') +
            tr('粘贴一行 JSON: {"access_key_id":"AKIA...","secret_access_key":"...",') +
            tr('"session_token":"可选","region":"us-east-1"}。校验只向官方 STS 问一次身份, ') +
            tr('不创建不修改任何资源。密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'azure',
        category: ThirdPartyCategory.development,
        logoAsset: 'assets/connectors/logo-azure.png',
        name: 'Azure',
        description: tr('云服务与订阅'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('Azure 服务主体 JSON'),
        keyJoin: ConnectorKeyJoin.json,
        keyFields: <ConnectorKeyField>[
          ConnectorKeyField('Tenant ID', secret: false, jsonKey: 'tenant_id'),
          ConnectorKeyField('Client ID', secret: false, jsonKey: 'client_id'),
          ConnectorKeyField('Client Secret', jsonKey: 'client_secret'),
          ConnectorKeyField('Subscription ID',
              secret: false, jsonKey: 'subscription_id'),
        ],
        keyHelp: tr('Azure 没有单把密钥: 服务主体需要租户、应用、密钥与订阅四项。') +
            tr('粘贴一行 JSON: {"tenant_id":"...","client_id":"...",') +
            tr('"client_secret":"...","subscription_id":"..."}。') +
            tr('校验先向 Microsoft 官方登录服务换令牌, 再只读查一次订阅。') +
            tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'gcp',
        category: ThirdPartyCategory.development,
        logoAsset: 'assets/connectors/logo-gcp.png',
        name: 'Google Cloud',
        description: tr('云服务与项目'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('Google Cloud OAuth 访问令牌'),
        tokenTtl: const Duration(hours: 1),
        keyHelp: tr('粘贴 Google OAuth 访问令牌 (access token) 连接: ') +
            tr('可用 gcloud auth print-access-token 获取, 有效期较短, 过期后重新粘贴。') +
            tr('服务账号 JSON 密钥需要签名换令牌, 即将支持, 现在不要粘贴服务账号 JSON。') +
            tr('令牌需要至少能看到一个项目才能区分账号。') +
            tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      ThirdPartyConnectorDef(
        id: 'sentry',
        category: ThirdPartyCategory.development,
        logoAsset: 'assets/connectors/logo-sentry.png',
        name: 'Sentry',
        description: tr('错误监控与问题'),
        authKind: ThirdPartyAuthKind.apiKey,
        keyHint: tr('Sentry Auth Token'),
        keyHelp:
            tr('在 Sentry 的 Settings 里新建 Auth Token, 勾上 org:read 权限后粘贴到这里。') +
                tr('目前只连 sentry.io 云端, 自托管实例即将支持。') +
                tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
      ),
      // AI 媒体第 5 批: 只走官方 API 探活校验。
  // Runway 官方 organization 响应没有稳定账号 id, 剩余额度是可变
  // 业务属性不能当账号身份 (多账号会互相覆盖/重复), 官方给出
  // 稳定 id 前先占位即将支持; 已存条目仍可列出逐个删除 (见 _connection)。
  ThirdPartyConnectorDef(
    id: 'runway',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-runway.png',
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
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-elevenlabs.png',
    name: 'ElevenLabs',
    description: tr('AI 配音与语音生成 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('ElevenLabs API 密钥'),
    keyHelp: tr('在 elevenlabs.io 的 API Keys 页生成密钥后粘贴到这里, ') +
        tr('连接时用官方 user 接口校验。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'suno',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-suno.png',
    name: 'Suno',
    description: tr('AI 音乐生成 (官方公开 API 未开放)'),
    authKind: ThirdPartyAuthKind.comingSoon,
    keyHelp: tr('Suno 官方 API 目前只有 platform.suno.com 合作方内测, ') +
        tr('没有公开文档和自助密钥, 这里先占位; ') +
        tr('不接非官方逆向接口, 官方公开后再开放连接。'),
  ),
  ThirdPartyConnectorDef(
    id: 'kling',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-kling.png',
    name: 'Kling',
    description: tr('AI 视频生成 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: 'AccessKey:SecretKey',
    keyJoin: ConnectorKeyJoin.colon,
    keyFields: <ConnectorKeyField>[
      ConnectorKeyField('Access Key'),
      ConnectorKeyField('Secret Key'),
    ],
    keyHelp: tr('在 Kling 开发者后台拿到 Access Key 和 Secret Key 后, ') +
        tr('按 AccessKey:SecretKey 的格式粘贴到这里 (中间一个英文冒号), ') +
        tr('连接时本机按官方规则签 JWT 再校验, 不发给第三方。') +
        tr('密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'replicate',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-replicate.png',
    name: 'Replicate',
    description: tr('AI 模型运行平台 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Replicate API 令牌'),
    keyHelp: tr('在 replicate.com 的 API tokens 页生成令牌后粘贴到这里, ') +
        tr('连接时用官方 account 接口校验并显示账号名。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
  ),
  ThirdPartyConnectorDef(
    id: 'hugging-face',
    category: ThirdPartyCategory.ai,
    logoAsset: 'assets/connectors/logo-hugging-face.png',
    name: 'Hugging Face',
    description: tr('模型与数据集平台 (官方 API)'),
    authKind: ThirdPartyAuthKind.apiKey,
    keyHint: tr('Hugging Face 访问令牌'),
    keyHelp: tr('在 huggingface.co/settings/tokens 生成访问令牌后粘贴到这里, ') +
        tr('只读任务用 Read 令牌即可, 连接时用官方 whoami 接口校验。') +
        tr('令牌加密存入云端 Hub 密钥库, 本机只作缓存。'),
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
    this.cloudOnly = false,
    this.cloudDegraded = false,
    this.cloudFingerprint,
    this.cloudPendingSync = false,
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

  /// 只在云端密钥库有凭据, 本机无密钥 (切 Hub/换设备恢复条目)。
  final bool cloudOnly;

  /// 云端条目降级: 过期/零授权/值形状坏/云端版本更新于本机。
  /// 展示如实标降级, 不冒充已连可用 (B-DEGRADED)。
  final bool cloudDegraded;

  /// 上次与云端对齐的密钥指纹 (本机索引, 非密钥): 轮换裁决
  /// 基线。云端指纹==基线且本机变了 = 本机轮换可推; 本机==
  /// 基线且云端变了 = 云端轮换不覆盖; 不靠墙钟比大小。
  final String? cloudFingerprint;

  /// 删除意图已落本地待删队列, 云端还没刷完 (Hub 宕机/墓碑
  /// PUT 失败): UI 如实标待同步, 不静默 (B-RESURRECT-R2 d)。
  final bool cloudPendingSync;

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
// m7 补全 (wuse #317 四审): BMP 段 0600-0605/06DD/070F/
// 0890-0891/08E2/2065 进字符类; 星平面段 (110BD/110CD/
// 13430-1343F/1BCA0-1BCA3/1D173-1D17A/E0001/E0020-E007F)
// 用代理对序列做交替分支 (字符类里写代理对只会拆成两个
// 独立码元, 误伤同高位代理的合法星平面字符), 与
// _isFormatControlRune 的 rune 口径逐段对应。
const String _formatControlBmpPattern =
    connectorFormatControlBmpPattern;
const String _formatControlAstralPattern =
    connectorFormatControlAstralPattern;

final RegExp _labelBadChars = RegExp(
  r'[\u0000-\u001F\u007F-\u009F' +
      _formatControlBmpPattern +
      r']|' +
      _formatControlAstralPattern,
);
final RegExp _stableBadChars = connectorStableBadChars;

bool _isFormatControlRune(int rune) =>
    rune == 0x00AD ||
    (rune >= 0x0600 && rune <= 0x0605) ||
    rune == 0x061C ||
    rune == 0x06DD ||
    rune == 0x070F ||
    rune == 0x0890 ||
    rune == 0x0891 ||
    rune == 0x08E2 ||
    rune == 0x180E ||
    (rune >= 0x200B && rune <= 0x200F) ||
    (rune >= 0x202A && rune <= 0x202E) ||
    (rune >= 0x2060 && rune <= 0x206F) ||
    rune == 0xFEFF ||
    (rune >= 0xFFF9 && rune <= 0xFFFB) ||
    rune == 0x110BD ||
    rune == 0x110CD ||
    (rune >= 0x13430 && rune <= 0x1343F) ||
    (rune >= 0x1BCA0 && rune <= 0x1BCA3) ||
    (rune >= 0x1D173 && rune <= 0x1D17A) ||
    rune == 0xE0001 ||
    (rune >= 0xE0020 && rune <= 0xE007F);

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
String? cleanThirdPartyStableId(String? raw) =>
    cleanConnectorStableId(raw);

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
List<String> cleanThirdPartyIdentities(Object? raw) =>
    cleanConnectorIdentities(raw);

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
  ThirdPartyConnectorStore({
    SecretStore? secrets,
    ThirdPartyVerifier? verifier,
    ConnectorCloudSync? cloudSync,
  }) : _secrets = secrets ?? FlutterSecureSecretStore(),
       _verifier = verifier ?? verifyThirdPartyKey,
       _cloud = cloudSync;

  final SecretStore _secrets;
  final ThirdPartyVerifier _verifier;

  /// 云端同步 (Hub 密钥库为准, 本机只缓存); 为空 = 纯本机 (测试)。
  final ConnectorCloudSync? _cloud;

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
                  cloudFingerprint: text('cloudFingerprint'),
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
                if (a.cloudFingerprint != null)
                  'cloudFingerprint': a.cloudFingerprint,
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

  /// 身份命中 (B-IDENTITY-R2): 排他命名空间冲突否决优先于
  /// 一切命中 (含 accountId 相同): 双方排他身份 (stable:/
  /// youtube-channel:) 都有且不相交 = 不同账号, 邮箱等非排他
  /// 相交不得越过, 否则同邮箱不同频道 A 的密钥会写进 B 的
  /// 云端条目、A 墓碑误杀 B、去重误删 B。与本机去重共用
  /// _identityNamespacesConflict 同一裁决; match/墓碑/去重/
  /// 认领四处共用本函数。无冲突时: accountId 相同, 或
  /// stableId 双方都有且相同, 或 identities 相交。
  static bool _sameCloudIdentity({
    required String accountId,
    required String? stableId,
    required List<String> identities,
    required String otherAccountId,
    required String? otherStableId,
    required List<String> otherIdentities,
  }) {
    final List<String> mine = <String>[
      ...identities,
      if (stableId != null) 'stable:$stableId',
    ];
    final List<String> other = <String>[
      ...otherIdentities,
      if (otherStableId != null) 'stable:$otherStableId',
    ];
    if (_identityNamespacesConflict(mine, other)) return false;
    if (accountId.isNotEmpty && accountId == otherAccountId) return true;
    if (stableId != null && otherStableId != null && stableId == otherStableId) {
      return true;
    }
    return identities.toSet().intersection(otherIdentities.toSet()).isNotEmpty;
  }

  // 本地待删队列 (B-RESURRECT-R2 c/d): Hub 宕机或墓碑 PUT
  // 失败时删除意图落本机, 快照恢复时刷; 刷完前 UI 标待同步。
  // accountId='*' = 批量断开时云端独有条目未知, 刷时展开
  // (本机仍有同 id 条目 = 已重连, 跳过不误杀)。
  static const String _pendingDeletesKey =
      'third_party_connector.pending_cloud_deletes';

  // 队列 JSON 损坏不静默丢弃: 以 corrupt 哨兵条目保留,
  // UI 标待同步, 刷队列时原样留存不执行 (不知删谁不乱删)。
  static const Map<String, Object?> _pendingCorruptEntry =
      <String, Object?>{
    'connectorId': '*',
    'accountId': '*',
    'corrupt': true,
  };

  // 待删队列读-改-写串行化 (B-DELETE-R4): 入队/取消与刷队列
  // 尾部合并写共用一条 Future 链, 重读->写之间不被本进程
  // 另一路入队/取消插队覆盖。刷队列主体不持锁 (期间入队/
  // 取消照常落盘, 靠合并写与逐条在队重查收敛)。
  Future<void> _pendingQueueTail = Future<void>.value();

  Future<T> _withPendingQueueLock<T>(Future<T> Function() fn) {
    final Future<T> run = _pendingQueueTail.then((_) => fn());
    _pendingQueueTail = run.then((_) {}, onError: (_) {});
    return run;
  }

  Future<List<Map<String, Object?>>> _readPendingDeletes() async {
    final String? raw = await _secrets.read(_pendingDeletesKey);
    if (raw == null || raw.trim().isEmpty) return <Map<String, Object?>>[];
    try {
      final Object? decoded = jsonDecode(raw);
      if (decoded is! List) {
        return <Map<String, Object?>>[
          Map<String, Object?>.of(_pendingCorruptEntry),
        ];
      }
      final List<Map<String, Object?>> queue = decoded
          .whereType<Map>()
          .map((Map<dynamic, dynamic> m) => m.map(
                (dynamic k, dynamic v) =>
                    MapEntry<String, Object?>(k.toString(), v),
              ))
          .where((Map<String, Object?> m) =>
              m['connectorId'] is String && m['accountId'] is String)
          .toList();
      // 条目形状坏到被过滤且原队列非空 = 损坏, 同样标哨兵。
      if (queue.isEmpty && decoded.isNotEmpty) {
        return <Map<String, Object?>>[
          Map<String, Object?>.of(_pendingCorruptEntry),
        ];
      }
      return queue;
    } catch (_) {
      return <Map<String, Object?>>[
        Map<String, Object?>.of(_pendingCorruptEntry),
      ];
    }
  }

  // ---------------------------------------------------------------------
  // #342 硬化: 五路径切单一管线。采集 (三读) + 身份聚类在本层,
  // 裁决只走 connector_sync_pipeline.adjudicate, 本层只执行动作清单、
  // 执行前重查、fallback 落盘与展示映射, 不自带裁决分支。
  // 删表: _flushPendingDeletes / repushIfReconnected (含 tombstoneThreat /
  // addRepushIntent / stillQueued) 裁决代码删除, 语义由管线 A3/A5 +
  // 执行器承接; _cancelPendingDeletesFor / _enqueuePendingDelete /
  // _enqueuePendingRepush / _clearPendingRepushFor / _clearPendingRepush
  // 改为下方意图登记/清除原语 (带上下文), 不再各自裁决。
  // ---------------------------------------------------------------------

  /// 计数日志 (无密钥值、无身份值): tombstoneAmbiguous /
  /// supersededByNewIntent / identityChanged / persistenceError /
  /// retainOrphanForRetry。文件现行无日志设施, 用 debugPrint。
  final Map<String, int> _syncCounters = <String, int>{};

  void _countSync(String name) {
    final int next = (_syncCounters[name] ?? 0) + 1;
    _syncCounters[name] = next;
    debugPrint('[connector-sync] counter $name=$next');
  }

  /// qid 解析: 新条目 int; 遗留 'micros-seq' 解析 micros*1000+seq;
  /// 'q1' 类解析尾数; 纯数字串解析自身; 无 qid/不可解析遗留条目用
  /// 整条 JSON 哈希合成负数 (同条目跨重读稳定, 供 raw qid 集比对与
  /// 合并写结算, 不落盘)。
  static int _parseQid(Map<String, Object?> m) {
    final Object? raw = m['qid'];
    if (raw is int) return raw;
    if (raw is String) {
      final String s = raw.trim();
      final RegExpMatch? microsSeq =
          RegExp(r'^(\d+)-(\d+)$').firstMatch(s);
      if (microsSeq != null) {
        final int? micros = int.tryParse(microsSeq.group(1)!);
        final int? seq = int.tryParse(microsSeq.group(2)!);
        if (micros != null && seq != null) return micros * 1000 + seq;
      }
      final RegExpMatch? tail = RegExp(r'(\d+)$').firstMatch(s);
      if (tail != null) {
        final int? value = int.tryParse(tail.group(1)!);
        if (value != null) return value;
      }
    }
    return -((jsonEncode(m).hashCode & 0x3fffffff) + 1);
  }

  static _IntentEntry _parseIntentEntry(Map<String, Object?> m) {
    final Object? observed = m['observedTombStamp'];
    return _IntentEntry(
      raw: m,
      qid: _parseQid(m),
      // kind 缺省/未知按 delete 读 (遗留条目形状, 安全侧)。
      kind: m['kind'] == 'repush' ? 'repush' : 'delete',
      connectorId: m['connectorId'] as String,
      accountId: m['accountId'] as String,
      label: m['label'] is String ? m['label'] as String : null,
      stableId: m['stableId'] is String ? m['stableId'] as String : null,
      identities: cleanThirdPartyIdentities(m['identities']),
      targetFingerprint: m['targetFingerprint'] is String
          ? m['targetFingerprint'] as String
          : null,
      observedTombStamp: observed is int
          ? observed
          : (observed is num ? observed.toInt() : null),
      origin: m['origin'] is String ? m['origin'] as String : null,
      corrupt: m['corrupt'] == true,
    );
  }

  /// IdentityFields 适配单点: stableId 单独字段, identities 传排序后
  /// 原始全集 (不含 stable: 派生, 全队一致), channel/email 从
  /// identities 抽 youtube-channel:/email: 首条。
  static IdentityFields _identityFields(
    String? stableId,
    List<String> identities,
  ) {
    final List<String> sorted = <String>[...identities]..sort();
    String? channel;
    String? email;
    for (final String e in sorted) {
      if (channel == null && e.startsWith('youtube-channel:')) {
        channel = e.substring('youtube-channel:'.length);
      }
      if (email == null && e.startsWith('email:')) {
        email = e.substring('email:'.length);
      }
    }
    return IdentityFields(
      stableId: stableId,
      channel: channel,
      email: email,
      identities: sorted,
    );
  }

  static SyncIntent _toSyncIntent(_IntentEntry e) {
    return SyncIntent(
      kind: e.kind == 'repush' ? IntentKind.repush : IntentKind.delete,
      qid: e.qid,
      identity: _identityFields(e.stableId, e.identities),
      targetFingerprint: e.targetFingerprint,
      observedTombStamp: e.observedTombStamp,
      // 遗留 repush 无 origin: 传 null, 管线按 recovery 读 (安全侧)。
      origin: e.origin == 'explicitSave'
          ? RepushOrigin.explicitSave
          : (e.origin == 'recovery' ? RepushOrigin.recovery : null),
    );
  }

  Future<void> _writePendingDeletes(
    List<Map<String, Object?>> queue,
  ) async {
    if (queue.isEmpty) {
      await _secrets.delete(_pendingDeletesKey);
    } else {
      await _secrets.write(_pendingDeletesKey, jsonEncode(queue));
    }
  }

  static bool _entryMatchesCluster(_IntentEntry e, _Cluster c) {
    if (e.corrupt || e.connectorId != c.def.id || e.accountId == '*') {
      return false;
    }
    return _sameCloudIdentity(
      accountId: c.accountId,
      stableId: c.stableId,
      identities: c.identities,
      otherAccountId: e.accountId,
      otherStableId: e.stableId,
      otherIdentities: e.identities,
    );
  }

  /// 意图登记原语 (取代 _enqueuePendingDelete/_enqueuePendingRepush):
  /// 锁内重读, 先过 canRegisterNewIntent 复核 (期望外新增意图不登记,
  /// 断开胜, 记 supersededByNewIntent), 同上下文已存在不重复堆积,
  /// qid 锁内单调分配 max(队列现存解析值, nowMicros)+1。
  /// 返回新/已有 qid; 复核不过返回 null。
  Future<int?> _registerIntentDraft({
    required _Cluster cluster,
    required IntentDraft draft,
    required Set<int> expectedQids,
  }) {
    return _withPendingQueueLock(() async {
      final List<Map<String, Object?>> queue =
          await _readPendingDeletes();
      final List<_IntentEntry> entries =
          queue.map(_parseIntentEntry).toList();
      final Set<int> current = <int>{};
      for (final _IntentEntry e in entries) {
        if (e.corrupt || e.connectorId != cluster.def.id) continue;
        if (e.accountId == '*') {
          // 快照后新出现的通配断开同样算期望外新增。
          if (!cluster.wildcardQids.contains(e.qid)) current.add(e.qid);
        } else if (_entryMatchesCluster(e, cluster)) {
          current.add(e.qid);
        }
      }
      if (!canRegisterNewIntent(
        expectedRawIntentQids: expectedQids,
        currentRawIntentQids: current,
      )) {
        _countSync('supersededByNewIntent');
        return null;
      }
      final String kindName =
          draft.kind == IntentKind.repush ? 'repush' : 'delete';
      for (final _IntentEntry e in entries) {
        if (e.kind == kindName &&
            _entryMatchesCluster(e, cluster) &&
            e.targetFingerprint == draft.targetFingerprint &&
            e.observedTombStamp == draft.observedTombStamp &&
            e.origin == draft.origin?.name) {
          return e.qid;
        }
      }
      int maxQid = DateTime.now().microsecondsSinceEpoch;
      for (final _IntentEntry e in entries) {
        if (e.qid > maxQid) maxQid = e.qid;
      }
      final int qid = maxQid + 1;
      queue.add(<String, Object?>{
        'qid': qid,
        'kind': kindName,
        'connectorId': cluster.def.id,
        'accountId': cluster.accountId,
        if (cluster.label != null) 'label': cluster.label,
        if (cluster.stableId != null) 'stableId': cluster.stableId,
        if (cluster.identities.isNotEmpty)
          'identities': cluster.identities,
        if (draft.targetFingerprint != null)
          'targetFingerprint': draft.targetFingerprint,
        if (draft.observedTombStamp != null)
          'observedTombStamp': draft.observedTombStamp,
        if (draft.origin != null) 'origin': draft.origin!.name,
      });
      await _writePendingDeletes(queue);
      return qid;
    });
  }

  /// 意图清除原语 (SetIntent(null) 落盘): 锁内合并写, 只结算快照
  /// qid 集, 期间入队的新条目原样保留 (B-DELETE-R4 语义保留)。
  Future<void> _clearIntentQids(String connectorId, Set<int> qids) {
    if (qids.isEmpty) return Future<void>.value();
    return _withPendingQueueLock(() async {
      final List<Map<String, Object?>> queue =
          await _readPendingDeletes();
      final int before = queue.length;
      queue.removeWhere((Map<String, Object?> m) {
        final _IntentEntry e = _parseIntentEntry(m);
        return !e.corrupt &&
            e.connectorId == connectorId &&
            qids.contains(e.qid);
      });
      if (queue.length != before) await _writePendingDeletes(queue);
    });
  }

  /// 手势取代原语 (取代 _cancelPendingDeletesFor /
  /// _clearPendingRepushFor): 保存手势清同身份 delete 意图, 断开
  /// 手势清同身份 repush 意图; 通配与 corrupt 不动。kind 为 null
  /// 时清该家全部该 kind 意图 (批量断开)。
  Future<void> _supersedeIntents({
    required String connectorId,
    required String kind,
    String? accountId,
    String? stableId,
    List<String> identities = const <String>[],
  }) {
    return _withPendingQueueLock(() async {
      final List<Map<String, Object?>> queue =
          await _readPendingDeletes();
      final int before = queue.length;
      queue.removeWhere((Map<String, Object?> m) {
        final _IntentEntry e = _parseIntentEntry(m);
        if (e.corrupt ||
            e.connectorId != connectorId ||
            e.kind != kind ||
            e.accountId == '*') {
          return false;
        }
        if (accountId == null) return true;
        return _sameCloudIdentity(
          accountId: accountId,
          stableId: stableId,
          identities: identities,
          otherAccountId: e.accountId,
          otherStableId: e.stableId,
          otherIdentities: e.identities,
        );
      });
      if (queue.length != before) await _writePendingDeletes(queue);
    });
  }

  /// 离线批量断开通配意图登记 (遗留形状 {accountId:'*'},
  /// target=null, 恢复后按 R-LEGACY 展开规则展开)。
  Future<void> _registerWildcardDelete(String connectorId) {
    return _withPendingQueueLock(() async {
      final List<Map<String, Object?>> queue =
          await _readPendingDeletes();
      final List<_IntentEntry> entries =
          queue.map(_parseIntentEntry).toList();
      final bool exists = entries.any((_IntentEntry e) =>
          !e.corrupt &&
          e.connectorId == connectorId &&
          e.accountId == '*' &&
          e.kind == 'delete');
      if (exists) return;
      int maxQid = DateTime.now().microsecondsSinceEpoch;
      for (final _IntentEntry e in entries) {
        if (e.qid > maxQid) maxQid = e.qid;
      }
      queue.add(<String, Object?>{
        'qid': maxQid + 1,
        'kind': 'delete',
        'connectorId': connectorId,
        'accountId': '*',
      });
      await _writePendingDeletes(queue);
    });
  }

  static TombstonePair _pairOf(CloudConnectorTombstone t) {
    return TombstonePair(
      tombStamp: t.tombStamp,
      clearedStamp: t.clearedStamp,
      clearedKind: t.clearedKind == 'real'
          ? ClearedKind.real
          : (t.clearedKind == 'migrationFence'
              ? ClearedKind.migrationFence
              : null),
      pairKnown: t.pairKnown,
    );
  }

  /// 身份聚类: local/cloud/墓碑对/intent 按 _sameCloudIdentity
  /// 单点对齐成簇。cloud 同身份多条取最高 version, 其余进
  /// orphanClouds 待 orphanCleanupAction; 墓碑对多条取 eff 最大
  /// (pairKnown=false 的未知对排最前, 安全侧); 通配 delete 意图
  /// 按 R-LEGACY 展开规则展开: 只展开云端独有且本机无同身份
  /// 带密钥者, target=该云 fingerprint, 本机已重连者不展开
  /// (防遗留通配误杀重连, 见 integration_notes 歧义)。
  List<_Cluster> _buildClusters({
    required ThirdPartyConnectorDef def,
    required List<({ThirdPartyAccount account, String? key})> locals,
    required CloudConnectorSnapshot? snap,
    required List<Map<String, Object?>> queue,
  }) {
    final bool cloudOk = snap != null && snap.ok;
    final List<_IntentEntry> entries =
        queue.map(_parseIntentEntry).toList();
    final bool corrupt = entries.any((_IntentEntry e) => e.corrupt);
    final Set<int> wildcardQids = entries
        .where((_IntentEntry e) =>
            !e.corrupt && e.connectorId == def.id && e.accountId == '*')
        .map((_IntentEntry e) => e.qid)
        .toSet();
    final List<_Cluster> clusters = <_Cluster>[];

    _Cluster? findCluster(
      String accountId,
      String? stableId,
      List<String> identities,
    ) {
      for (final _Cluster c in clusters) {
        for (final ({String id, String? stable, List<String> ids}) m
            in c.members) {
          if (_sameCloudIdentity(
            accountId: accountId,
            stableId: stableId,
            identities: identities,
            otherAccountId: m.id,
            otherStableId: m.stable,
            otherIdentities: m.ids,
          )) {
            return c;
          }
        }
      }
      return null;
    }

    _Cluster clusterFor(
      String accountId,
      String? stableId,
      List<String> identities,
    ) {
      final _Cluster? found = findCluster(accountId, stableId, identities);
      if (found != null) {
        found.members
            .add((id: accountId, stable: stableId, ids: identities));
        return found;
      }
      final _Cluster created = _Cluster(
        def: def,
        cloudOk: cloudOk,
        corrupt: corrupt,
        wildcardQids: wildcardQids,
      );
      created.members
          .add((id: accountId, stable: stableId, ids: identities));
      clusters.add(created);
      return created;
    }

    for (final ({ThirdPartyAccount account, String? key}) local
        in locals) {
      final ThirdPartyAccount a = local.account;
      final _Cluster c = clusterFor(a.accountId, a.stableId, a.identities);
      if (c.localAccount == null) {
        c.localAccount = a;
        c.localKey = local.key;
      } else {
        // 同身份重复本机条目: 管线只收一条 local, 其余只展示
        // 不写 (见 integration_notes 歧义)。
        c.extraLocals.add(a);
      }
    }
    if (cloudOk) {
      final List<CloudConnectorAccount> clouds = <CloudConnectorAccount>[
        ...(snap.accounts[def.id] ?? const <CloudConnectorAccount>[]),
      ]..sort((CloudConnectorAccount x, CloudConnectorAccount y) =>
          y.version.compareTo(x.version));
      for (final CloudConnectorAccount cloud in clouds) {
        final _Cluster c =
            clusterFor(cloud.accountId, cloud.stableId, cloud.identities);
        if (c.cloud == null) {
          c.cloud = cloud;
        } else {
          c.orphanClouds.add(cloud);
        }
      }
      for (final CloudConnectorTombstone t
          in snap.tombstones[def.id] ??
              const <CloudConnectorTombstone>[]) {
        final _Cluster c =
            clusterFor(t.accountId, t.stableId, t.identities);
        c.pairRecords.add(t);
      }
    }
    for (final _IntentEntry e in entries) {
      if (e.corrupt || e.connectorId != def.id || e.accountId == '*') {
        continue;
      }
      final _Cluster c = clusterFor(e.accountId, e.stableId, e.identities);
      c.rawEntries.add(e);
    }
    // 通配展开 (R-LEGACY): 见上方注释。
    if (cloudOk) {
      for (final _IntentEntry e in entries) {
        if (e.corrupt ||
            e.connectorId != def.id ||
            e.accountId != '*' ||
            e.kind != 'delete') {
          continue;
        }
        for (final _Cluster c in clusters) {
          final CloudConnectorAccount? cloud = c.cloud;
          if (cloud == null) continue;
          final bool localKeyed =
              c.localKey != null && c.localKey!.isNotEmpty;
          if (localKeyed) continue;
          c.fromWildcardQids.add(e.qid);
          c.rawIntents.add(SyncIntent(
            kind: IntentKind.delete,
            qid: e.qid,
            identity: _identityFields(cloud.stableId, cloud.identities),
            targetFingerprint: cloud.fingerprint,
          ));
        }
      }
    }
    for (final _Cluster c in clusters) {
      c.finalize();
    }
    return clusters;
  }

  /// 三读采集单家: cloud snapshot -> 本机 -> 队列 (N2 顺序)。
  Future<({List<_Cluster> clusters, bool cloudOk})> _collectClusters(
    ThirdPartyConnectorDef def, {
    bool forceSnapshot = false,
  }) async {
    final CloudConnectorSnapshot? snap =
        await _cloud?.snapshot(force: forceSnapshot);
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    final List<({ThirdPartyAccount account, String? key})> locals =
        <({ThirdPartyAccount account, String? key})>[];
    for (final ThirdPartyAccount a in accounts) {
      locals.add((account: a, key: await _storedSecret(def, a)));
    }
    final List<Map<String, Object?>> queue = await _readPendingDeletes();
    return (
      clusters: _buildClusters(
        def: def,
        locals: locals,
        snap: snap,
        queue: queue,
      ),
      cloudOk: snap != null && snap.ok,
    );
  }

  _Cluster? _findClusterFor(
    List<_Cluster> clusters, {
    required String accountId,
    String? stableId,
    List<String> identities = const <String>[],
  }) {
    for (final _Cluster c in clusters) {
      if (c.members.any(
          (({String id, String? stable, List<String> ids}) m) =>
              m.id == accountId)) {
        return c;
      }
      if (_sameCloudIdentity(
        accountId: accountId,
        stableId: stableId,
        identities: identities,
        otherAccountId: c.accountId,
        otherStableId: c.stableId,
        otherIdentities: c.identities,
      )) {
        return c;
      }
    }
    return null;
  }

  _Cluster _syntheticCluster({
    required ThirdPartyConnectorDef def,
    required String accountId,
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    ThirdPartyAccount? localAccount,
    String? localKey,
    required bool cloudOk,
    bool corrupt = false,
    Set<int> wildcardQids = const <int>{},
  }) {
    final _Cluster c = _Cluster(
      def: def,
      cloudOk: cloudOk,
      corrupt: corrupt,
      wildcardQids: wildcardQids,
    );
    c.members.add((id: accountId, stable: stableId, ids: identities));
    c.localAccount = localAccount;
    c.localKey = localKey;
    c.syntheticLabel = label;
    c.syntheticStableId = stableId;
    c.syntheticIdentities = identities;
    c.syntheticAccountId = accountId;
    c.finalize();
    return c;
  }

  /// 执行前本机重查: 重读本机条目 + 队列该身份 raw qid 集
  /// (含快照后新出现的通配 qid)。
  Future<LocalRecheck> _localRecheck(_Cluster cluster) async {
    final List<ThirdPartyAccount> accounts =
        await _readAccounts(cluster.def);
    ThirdPartyAccount? found;
    for (final ThirdPartyAccount a in accounts) {
      if (cluster.localAccount != null &&
          a.accountId == cluster.localAccount!.accountId) {
        found = a;
        break;
      }
    }
    if (found == null && cluster.localAccount == null) {
      for (final ThirdPartyAccount a in accounts) {
        if (_sameCloudIdentity(
          accountId: cluster.accountId,
          stableId: cluster.stableId,
          identities: cluster.identities,
          otherAccountId: a.accountId,
          otherStableId: a.stableId,
          otherIdentities: a.identities,
        )) {
          found = a;
          break;
        }
      }
    }
    LocalEntry? entry;
    if (found != null) {
      final String? key = await _storedSecret(cluster.def, found);
      if (key != null && key.isNotEmpty) {
        entry = LocalEntry(
          identity: _identityFields(found.stableId, found.identities),
          accountId: found.accountId,
          fingerprint: ConnectorCloudSync.fingerprintOf(key),
          cloudFingerprint: found.cloudFingerprint,
        );
      }
    }
    final List<Map<String, Object?>> queue = await _readPendingDeletes();
    final Set<int> qids = <int>{};
    for (final Map<String, Object?> m in queue) {
      final _IntentEntry e = _parseIntentEntry(m);
      if (e.corrupt || e.connectorId != cluster.def.id) continue;
      if (e.accountId == '*') {
        if (!cluster.wildcardQids.contains(e.qid)) qids.add(e.qid);
      } else if (_entryMatchesCluster(e, cluster)) {
        qids.add(e.qid);
      }
    }
    // 通配展开的合成意图 qid 在快照期望集内, 重读集补回已展开者。
    qids.addAll(cluster.fromWildcardQids);
    return LocalRecheck(local: entry, rawIntentQids: qids);
  }

  /// 执行前云端重查: detailTriple 一次读凭据+墓碑对。
  Future<CloudRecheck> _cloudRecheck(_Cluster cluster) async {
    final ConnectorCloudSync? cloud = _cloud;
    if (cloud == null) return const CloudRecheck.failed();
    final String detailId = cluster.cloud?.accountId ??
        cluster.pairAccountId ??
        cluster.accountId;
    final CloudDetailTriple triple =
        await cloud.detailTriple(cluster.def.id, detailId);
    if (!triple.readOk) return const CloudRecheck.failed();
    final CloudEntry? entry = triple.exists
        ? CloudEntry(
            identity: cluster.identityFields,
            accountId: detailId,
            fingerprint: triple.fingerprint ?? '',
            serverStamp:
                triple.credStamp ?? cluster.cloud?.version ?? 0,
            badShape: triple.fingerprint == null,
          )
        : null;
    return CloudRecheck(
      readOk: true,
      cloud: entry,
      tombstonePair: triple.pair,
    );
  }

  /// 否决比对用快照: 墓碑对换成 detail 目标 accountId 自己的对
  /// (簇内多 accountId 时 eff 最大对可能属另一 id, 直比会恒否决;
  /// 见 integration_notes 歧义)。
  AccountInput _vetoSnapshot(_Cluster cluster, AccountInput input) {
    final String detailId = cluster.cloud?.accountId ??
        cluster.pairAccountId ??
        cluster.accountId;
    final TombstonePair? ownPair = cluster.pairByAccountId[detailId];
    if (ownPair == null || ownPair == input.tombstonePair) return input;
    return AccountInput(
      identity: input.identity,
      local: input.local,
      cloud: input.cloud,
      tombstonePair: ownPair,
      rawIntents: input.rawIntents,
      explicit: input.explicit,
      cloudOk: input.cloudOk,
      rawIntentQids: input.rawIntentQids,
    );
  }

  Future<bool> _deleteLocalEntry(_Cluster cluster) async {
    final ThirdPartyAccount? local = cluster.localAccount;
    if (local == null) return true;
    try {
      await _secrets.delete(_accountKeyKey(cluster.def.id, local.accountId));
      if (local.accountId == 'legacy') await _clearLegacy(cluster.def);
      final List<ThirdPartyAccount> accounts =
          await _readAccounts(cluster.def);
      accounts.removeWhere(
          (ThirdPartyAccount a) => a.accountId == local.accountId);
      if (accounts.isEmpty) {
        await _secrets.delete(_accountsKey(cluster.def.id));
        await _clearLegacy(cluster.def);
      } else {
        await _writeAccounts(cluster.def, accounts);
      }
      return true;
    } catch (_) {
      _countSync('persistenceError');
      return false;
    }
  }

  Future<bool> _setBaselineEntry(
    _Cluster cluster,
    String fingerprint,
  ) async {
    final ThirdPartyAccount? local = cluster.localAccount;
    if (local == null) return false;
    try {
      final List<ThirdPartyAccount> accounts =
          await _readAccounts(cluster.def);
      bool found = false;
      for (int i = 0; i < accounts.length; i++) {
        if (accounts[i].accountId != local.accountId) continue;
        found = true;
        final ThirdPartyAccount a = accounts[i];
        accounts[i] = ThirdPartyAccount(
          accountId: a.accountId,
          accountLabel: a.accountLabel,
          stableId: a.stableId,
          identities: a.identities,
          connectedAt: a.connectedAt,
          baseUrl: a.baseUrl,
          cloudFingerprint: fingerprint,
        );
      }
      if (!found) return false;
      await _writeAccounts(cluster.def, accounts);
      return true;
    } catch (_) {
      _countSync('persistenceError');
      return false;
    }
  }

  /// fallback 落盘照 FallbackDeclaration: registerDraft 登记新意图
  /// 带上下文 (受 canRegisterNewIntent 复核), retainIntentVerbatim
  /// 不动队列, retryNextRoundNoIntent 不登记,
  /// reportPersistenceError 计数日志不吞错 (outcome 标失败)。
  Future<void> _applyFallback(
    _Cluster cluster,
    SyncAction action,
    Set<int> expectedQids,
  ) async {
    final FallbackDeclaration fallback = action.fallback;
    switch (fallback.kind) {
      case FallbackKind.registerDraft:
        final IntentDraft? draft = fallback.draft;
        if (draft == null) {
          _countSync('persistenceError');
          return;
        }
        try {
          final int? qid = await _registerIntentDraft(
            cluster: cluster,
            draft: draft,
            expectedQids: expectedQids,
          );
          if (qid != null) expectedQids.add(qid);
        } catch (_) {
          _countSync('persistenceError');
        }
        return;
      case FallbackKind.retainIntentVerbatim:
      case FallbackKind.retryNextRoundNoIntent:
      case FallbackKind.none:
        return;
      case FallbackKind.retainOrphanForRetry:
        _countSync('retainOrphanForRetry');
        return;
      case FallbackKind.reportPersistenceError:
        _countSync('persistenceError');
        return;
    }
  }

  /// 去重孤儿清理执行: orphanCleanupAction 只删云凭据不写身份
  /// 墓碑, 执行前本机重查, 失败保留计数下一轮重试。
  Future<void> _executeOrphanCleanup(
    _Cluster cluster,
    String orphanAccountId,
    AccountInput input,
    Set<int>? expectedQids,
  ) async {
    final SyncAction action = orphanCleanupAction(cluster.identityFields);
    final ConnectorCloudSync? cloud = _cloud;
    if (cloud == null) return;
    final LocalRecheck reread = await _localRecheck(cluster);
    final Set<int> expected = expectedQids ?? reread.rawIntentQids;
    final VetoResult veto = destructiveVeto(
      input,
      reread,
      expectedRawIntentQids: expected,
    );
    if (veto.vetoed) {
      await _applyFallback(cluster, action, expected);
      return;
    }
    final bool ok =
        await cloud.deleteCredentialOnly(cluster.def.id, orphanAccountId);
    if (!ok) await _applyFallback(cluster, action, expected);
  }

  /// 执行器: 动作按清单序, requiresSuccessOf 依赖跳过; 破坏性/
  /// Push 执行前本机重查, Push 另加云 detailTriple 否决并按
  /// pushVetoDisposition 分格, ClearTombstone 执行前 C2 整对
  /// 比对 + 成功后 clearTombstoneAftermath; 否决标记重跑一轮
  /// (重采快照+队列再裁决该身份, 至多一轮防循环)。
  Future<_ExecOutcome> _executeCluster(
    _Cluster cluster, {
    ExplicitAction? explicit,
    bool allowRerun = true,
  }) async {
    final AccountInput input = cluster.toInput(explicit);
    final AdjudicationResult result = adjudicate(input);
    if (result.countTombstoneAmbiguous) {
      _countSync('tombstoneAmbiguous');
    }
    if (result.duplicateQidConflict) {
      _countSync('supersededByNewIntent');
    }
    final Set<int> expectedQids = <int>{...input.rawIntentQids};
    final Set<WriteActionKind> succeeded = <WriteActionKind>{};
    bool allOk = true;
    bool deletedLocal = false;
    bool cloudDeleted = false;
    bool identityChanged = false;
    String? baseline;
    bool rerun = false;
    final ConnectorCloudSync? cloud = _cloud;
    final int nowMs = DateTime.now().millisecondsSinceEpoch;

    // 去重孤儿先清: 与主写独立, 本机重查保护重连竞态。
    for (final CloudConnectorAccount orphan in cluster.orphanClouds) {
      await _executeOrphanCleanup(
        cluster,
        orphan.accountId,
        input,
        expectedQids,
      );
    }
    for (final SyncAction action in result.writes) {
      if (!action.requiresSuccessOf.every(succeeded.contains)) {
        allOk = false;
        continue;
      }
      bool ok = false;
      bool vetoed = false;
      bool alreadyHandled = false;
      switch (action.kind) {
        case WriteActionKind.pushCredential:
          final LocalRecheck localReread = await _localRecheck(cluster);
          final CloudRecheck cloudReread = await _cloudRecheck(cluster);
          final VetoResult veto = pushVeto(
            _vetoSnapshot(cluster, input),
            localReread,
            cloudReread,
            expectedRawIntentQids: expectedQids,
          );
          if (veto.vetoed) {
            vetoed = true;
            final PushSource source =
                action.pushSource ?? PushSource.a7a8Recovery;
            final PushVetoDisposition disposition =
                pushVetoDisposition(source, input, veto);
            switch (disposition.kind) {
              case PushVetoDispositionKind.registerExplicitSaveAndRerun:
                // A2 登记 explicitSave, observed=快照 eff/未知 null
                // (草案由管线分格给出)。
                final IntentDraft? draft = disposition.draft;
                if (draft != null) {
                  try {
                    final int? qid = await _registerIntentDraft(
                      cluster: cluster,
                      draft: draft,
                      expectedQids: expectedQids,
                    );
                    if (qid != null) expectedQids.add(qid);
                  } catch (_) {
                    _countSync('persistenceError');
                  }
                }
                break;
              case PushVetoDispositionKind.retainIntentVerbatimAndRerun:
                // A5 保留逐字, 不动队列。
                break;
              case PushVetoDispositionKind.noIntentRerun:
                // A7/A8 不登记。
                break;
              case PushVetoDispositionKind
                    .noRegisterIdentityChangedRerun:
                // (iii) identityChanged 降级计数, 旧/新身份均不登记。
                identityChanged = true;
                _countSync('identityChanged');
                break;
              case PushVetoDispositionKind.notVetoed:
                break;
            }
            break;
          }
          final ThirdPartyAccount? local = cluster.localAccount;
          final String? key = local == null
              ? null
              : await _storedSecret(cluster.def, local);
          if (cloud == null ||
              local == null ||
              key == null ||
              key.isEmpty) {
            ok = false;
          } else {
            ok = await cloud.pushAccount(
              connectorId: cluster.def.id,
              accountId: cluster.cloud?.accountId ?? local.accountId,
              key: key,
              label: local.accountLabel ?? cluster.cloud?.label,
              stableId: local.stableId ?? cluster.cloud?.stableId,
              identities: local.identities.isNotEmpty
                  ? local.identities
                  : (cluster.cloud?.identities ?? local.identities),
              connectedAt: local.connectedAt ?? cluster.cloud?.connectedAt,
              baseUrl: local.baseUrl ?? cluster.cloud?.baseUrl,
              version: nowMs,
            );
          }
          break;
        case WriteActionKind.clearTombstone:
          final LocalRecheck localReread = await _localRecheck(cluster);
          final CloudRecheck cloudReread = await _cloudRecheck(cluster);
          final VetoResult veto = clearTombstoneVeto(
            _vetoSnapshot(cluster, input),
            localReread,
            cloudReread,
            expectedRawIntentQids: expectedQids,
          );
          if (veto.vetoed) {
            vetoed = true;
            break;
          }
          final String clearId = cluster.pairAccountId ??
              cluster.cloud?.accountId ??
              cluster.accountId;
          ok = cloud != null &&
              (await cloud.clearTombstone(cluster.def.id, clearId));
          if (ok) {
            // S3-1 aftermath: 重读失败登记 delete target=null 载体,
            // 凭据消失补 WriteTombstoneOnly, 仍在无动作; 登记受
            // canRegisterNewIntent 复核 (在登记原语内)。
            final CloudDetailTriple triple =
                await cloud.detailTriple(cluster.def.id, clearId);
            final ClearAftermath aftermath = clearTombstoneAftermath(
              cluster.identityFields,
              rereadOk: triple.readOk,
              cloudExists: triple.exists,
            );
            switch (aftermath.kind) {
              case ClearAftermathKind.none:
                break;
              case ClearAftermathKind.registerDeleteCarrier:
                final IntentDraft? draft = aftermath.draft;
                if (draft != null) {
                  try {
                    final int? qid = await _registerIntentDraft(
                      cluster: cluster,
                      draft: draft,
                      expectedQids: expectedQids,
                    );
                    if (qid != null) expectedQids.add(qid);
                  } catch (_) {
                    _countSync('persistenceError');
                  }
                }
                break;
              case ClearAftermathKind.writeTombstoneOnly:
                final SyncAction supplementAction =
                    writeTombstoneOnlyAfterClearAction(
                        cluster.identityFields);
                final bool supplementOk = await cloud.writeTombstoneOnly(
                  cluster.def.id,
                  clearId,
                  label: cluster.label,
                  stableId: cluster.stableId,
                  identities: cluster.identities,
                );
                if (!supplementOk) {
                  allOk = false;
                  await _applyFallback(cluster, supplementAction, expectedQids);
                }
                break;
            }
          }
          break;
        case WriteActionKind.writeTombstoneAndDeleteCredential:
        case WriteActionKind.writeTombstoneOnly:
        case WriteActionKind.deleteCredentialOnly:
          if (!action.unconditional) {
            final LocalRecheck localReread =
                await _localRecheck(cluster);
            final VetoResult veto = destructiveVeto(
              input,
              localReread,
              expectedRawIntentQids: expectedQids,
            );
            if (veto.vetoed) {
              vetoed = true;
              if (explicit != null) {
                // 显式断开云写被否决: 登记 delete target=快照
                // cloud fp (fallback 草案), DeleteLocal 无条件
                // 照常执行, 不重跑丢手势。
                allOk = false;
                alreadyHandled = true;
                await _applyFallback(cluster, action, expectedQids);
                break;
              }
              break;
            }
          }
          if (cloud == null) {
            ok = false;
          } else if (action.kind ==
              WriteActionKind.writeTombstoneAndDeleteCredential) {
            ok = await cloud.removeAccount(
              cluster.def.id,
              cluster.cloud?.accountId ?? cluster.accountId,
              label: cluster.label,
              stableId: cluster.stableId,
              identities: cluster.identities,
              version: nowMs,
            );
            if (ok) cloudDeleted = true;
          } else if (action.kind == WriteActionKind.writeTombstoneOnly) {
            ok = await cloud.writeTombstoneOnly(
              cluster.def.id,
              cluster.cloud?.accountId ?? cluster.accountId,
              label: cluster.label,
              stableId: cluster.stableId,
              identities: cluster.identities,
            );
          } else {
            ok = await cloud.deleteCredentialOnly(
              cluster.def.id,
              cluster.cloud?.accountId ?? cluster.accountId,
            );
            if (ok) cloudDeleted = true;
          }
          break;
        case WriteActionKind.deleteLocal:
          if (!action.unconditional) {
            final LocalRecheck localReread =
                await _localRecheck(cluster);
            final VetoResult veto = destructiveVeto(
              input,
              localReread,
              expectedRawIntentQids: expectedQids,
            );
            if (veto.vetoed) {
              vetoed = true;
              break;
            }
          }
          ok = await _deleteLocalEntry(cluster);
          if (ok) deletedLocal = true;
          break;
        case WriteActionKind.setBaseline:
          final String? fp = action.baselineFingerprint;
          ok = fp != null && await _setBaselineEntry(cluster, fp);
          if (ok) baseline = fp;
          break;
        case WriteActionKind.setIntent:
          try {
            final IntentDraft? draft = action.intentDraft;
            if (draft == null) {
              // 清快照 raw qid 集 (合并写保留期间入队);
              // 通配 qid 不在此清, 全部展开簇结算后统一清。
              final Set<int> toClear = expectedQids
                  .intersection(input.rawIntentQids)
                  .difference(cluster.fromWildcardQids);
              await _clearIntentQids(cluster.def.id, toClear);
              expectedQids.removeAll(toClear);
            } else {
              final int? qid = await _registerIntentDraft(
                cluster: cluster,
                draft: draft,
                expectedQids: expectedQids,
              );
              if (qid != null) expectedQids.add(qid);
            }
            ok = true;
          } catch (_) {
            _countSync('persistenceError');
            ok = false;
          }
          break;
      }
      // 破坏性云写 aftermath 救回 (R4-3/R5-1/R5-2): 快照时
      // 本机无条目、云写进行中重连保存本机落盘时, 执行前重查
      // 已错过该落盘, 若照计划结算 delete 意图, 新本机条目
      // 下一轮会被墓碑判死。写后重读本机, 见新条目即登记
      // repush explicitSave (observed=写后 eff, eff 已知才
      // 登记; 期望外新意图已在队列时不重复登记) 并重跑一轮
      // 由 A5 裁决。显式断开手势不救回, 不逆手势语义。
      if (!vetoed &&
          !alreadyHandled &&
          explicit == null &&
          allowRerun &&
          input.local == null &&
          (action.kind ==
                  WriteActionKind.writeTombstoneAndDeleteCredential ||
              action.kind == WriteActionKind.writeTombstoneOnly ||
              action.kind == WriteActionKind.deleteCredentialOnly)) {
        final LocalRecheck afterLocal = await _localRecheck(cluster);
        if (afterLocal.local != null) {
          final CloudRecheck afterCloud = await _cloudRecheck(cluster);
          final TombstonePair? afterPair = afterCloud.tombstonePair;
          if (afterCloud.readOk &&
              afterPair != null &&
              afterPair.effKnown) {
            final bool hasNewIntent = afterLocal.rawIntentQids
                .difference(expectedQids)
                .isNotEmpty;
            if (!hasNewIntent) {
              try {
                final int? qid = await _registerIntentDraft(
                  cluster: cluster,
                  draft: IntentDraft(
                    kind: IntentKind.repush,
                    identity: cluster.identityFields,
                    observedTombStamp: effTombStamp(afterPair),
                    origin: RepushOrigin.explicitSave,
                  ),
                  expectedQids: expectedQids,
                );
                if (qid != null) expectedQids.add(qid);
              } catch (_) {
                _countSync('persistenceError');
              }
            }
            if (!ok) {
              allOk = false;
              await _applyFallback(cluster, action, expectedQids);
            } else {
              succeeded.add(action.kind);
            }
            rerun = true;
            break;
          }
        }
      }
      if (alreadyHandled) continue;
      if (vetoed) {
        allOk = false;
        rerun = allowRerun;
        break;
      }
      if (ok) {
        succeeded.add(action.kind);
      } else {
        allOk = false;
        await _applyFallback(cluster, action, expectedQids);
      }
    }

    if (rerun) {
      // 重跑一轮: 重采快照+队列再裁决该身份 (explicit 清空,
      // A2 已登记 explicitSave 意图由 A5 承接)。
      final ({List<_Cluster> clusters, bool cloudOk}) freshCollected =
          await _collectClusters(cluster.def);
      final List<_Cluster> fresh = freshCollected.clusters;
      final _Cluster? again = _findClusterFor(
        fresh,
        accountId: cluster.accountId,
        stableId: cluster.stableId,
        identities: cluster.identities,
      );
      if (again != null) {
        final _ExecOutcome rerunOutcome = await _executeCluster(
          again,
          allowRerun: false,
        );
        return _ExecOutcome(
          cluster: again,
          displays: rerunOutcome.displays,
          deletedLocal: deletedLocal || rerunOutcome.deletedLocal,
          cloudDeleted: cloudDeleted || rerunOutcome.cloudDeleted,
          allOk: rerunOutcome.allOk,
          identityChanged:
              identityChanged || rerunOutcome.identityChanged,
          baseline: rerunOutcome.baseline ?? baseline,
          cell: rerunOutcome.cell,
        );
      }
    }

    // 云已删而本机只剩无密钥条目: 索引一并清, 不留幽灵条目。
    if (!deletedLocal &&
        cloudDeleted &&
        cluster.localAccount != null &&
        (cluster.localKey == null || cluster.localKey!.isEmpty) &&
        result.displays.isEmpty) {
      deletedLocal = await _deleteLocalEntry(cluster);
    }

    return _ExecOutcome(
      cluster: cluster,
      displays: result.displays,
      deletedLocal: deletedLocal,
      cloudDeleted: cloudDeleted,
      allOk: allOk,
      identityChanged: identityChanged,
      baseline: baseline,
      cell: result.cell,
    );
  }

  /// 保存手势入口: explicit 置位点之一 (保存)。先取代同身份
  /// delete 意图, 再三读采集单身份管线轮; cloud 不可达或
  /// _cloud==null 时 cloudOk=false 走 A0 登记 repush
  /// explicitSave observed=null。
  Future<_ExecOutcome> _explicitSaveRound(
    ThirdPartyConnectorDef def,
    ThirdPartyAccount account,
    String key,
  ) async {
    await _supersedeIntents(
      connectorId: def.id,
      kind: 'delete',
      accountId: account.accountId,
      stableId: account.stableId,
      identities: account.identities,
    );
    // 保存手势探活绕退避: 离线保存失败不毒化恢复后首轮 list。
    final List<_Cluster> clusters =
        (await _collectClusters(def, forceSnapshot: true)).clusters;
    final _Cluster cluster = _findClusterFor(
          clusters,
          accountId: account.accountId,
          stableId: account.stableId,
          identities: account.identities,
        ) ??
        _syntheticCluster(
          def: def,
          accountId: account.accountId,
          label: account.accountLabel,
          stableId: account.stableId,
          identities: account.identities,
          localAccount: account,
          localKey: key,
          cloudOk: false,
        );
    return _executeCluster(cluster, explicit: ExplicitAction.save);
  }

  /// 断开手势入口: explicit 置位点之一 (断开)。逐身份管线轮
  /// (含云端独有), DeleteLocal 无条件 (A1/A0), 失败 fallback
  /// 登记 delete target=快照 cloud fp。
  Future<_ExecOutcome> _explicitDisconnectRound(
    ThirdPartyConnectorDef def, {
    required String accountId,
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    ThirdPartyAccount? localAccount,
    _Cluster? precollected,
  }) async {
    if (precollected == null) {
      await _supersedeIntents(
        connectorId: def.id,
        kind: 'repush',
        accountId: accountId,
        stableId: stableId,
        identities: identities,
      );
    }
    final ({List<_Cluster> clusters, bool cloudOk}) collected =
        precollected == null
            ? await _collectClusters(def)
            : (clusters: <_Cluster>[], cloudOk: false);
    final List<_Cluster> clusters = collected.clusters;
    final _Cluster cluster = precollected ??
        _findClusterFor(
          clusters,
          accountId: accountId,
          stableId: stableId,
          identities: identities,
        ) ??
        _syntheticCluster(
          def: def,
          accountId: accountId,
          label: label,
          stableId: stableId,
          identities: identities,
          localAccount: localAccount,
          cloudOk: collected.cloudOk,
        );
    final _ExecOutcome outcome =
        await _executeCluster(cluster, explicit: ExplicitAction.disconnect);
    // 无密钥本机条目管线 local 为空不输出 DeleteLocal, 手势
    // 语义仍无条件删本机条目。
    if (!outcome.deletedLocal && cluster.localAccount != null) {
      await _deleteLocalEntry(cluster);
    }
    return outcome;
  }

  /// 目录里每家的当前状态 (含各自的账号列表)。
  ///
  /// 三读顺序 cloud snapshot -> 本机 -> 队列, 按身份聚类,
  /// explicit 为空逐簇 adjudicate 后执行器执行; 展示类映射
  /// ThirdPartyAccount (normal/degraded/cloudOnly),
  /// cloudPendingSync=执行后该身份仍有意图或 corrupt。
  Future<List<ThirdPartyConnection>> listConnections() async {
    await _purgeRemovedConnectors();
    final CloudConnectorSnapshot? snap = await _cloud?.snapshot();
    final Map<String, List<({ThirdPartyAccount account, String? key})>>
        localsByDef =
        <String, List<({ThirdPartyAccount account, String? key})>>{};
    for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
      final List<ThirdPartyAccount> accounts = await _readAccounts(def);
      final List<({ThirdPartyAccount account, String? key})> locals =
          <({ThirdPartyAccount account, String? key})>[];
      for (final ThirdPartyAccount a in accounts) {
        locals.add((account: a, key: await _storedSecret(def, a)));
      }
      localsByDef[def.id] = locals;
    }
    final List<Map<String, Object?>> queue = await _readPendingDeletes();

    final List<ThirdPartyConnection> out = <ThirdPartyConnection>[];
    for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
      final List<_Cluster> clusters = _buildClusters(
        def: def,
        locals: localsByDef[def.id] ??
            const <({ThirdPartyAccount account, String? key})>[],
        snap: snap,
        queue: queue,
      );
      final List<_ExecOutcome> outcomes = <_ExecOutcome>[];
      // 意图簇按最早 qid 序执行 (队列刷序, B-DELETE-R4):
      // 刷序外执行会让后入队意图抢先于先入队者, 期间取消/
      // 重连的交错语义失效。无意图簇保持采集序在其后。
      final List<int> order = <int>[
        for (int i = 0; i < clusters.length; i++) i,
      ]..sort((int x, int y) {
          int earliest(_Cluster c) => c.rawIntents.isEmpty
              ? 1 << 62
              : c.rawIntents
                  .map((SyncIntent e) => e.qid)
                  .reduce((int a, int b) => a < b ? a : b);
          final int byQid = earliest(clusters[x])
              .compareTo(earliest(clusters[y]));
          return byQid != 0 ? byQid : x.compareTo(y);
        });
      for (final int i in order) {
        outcomes.add(await _executeCluster(clusters[i]));
      }
      // 通配结算: 全部展开簇都已结算 (执行成功且无残留意图)
      // 或无展开对象时清通配条目; 任一失败保留逐字下一轮重试。
      final Set<int> wildcardQids = queue
          .map(_parseIntentEntry)
          .where((_IntentEntry e) =>
              !e.corrupt && e.connectorId == def.id && e.accountId == '*')
          .map((_IntentEntry e) => e.qid)
          .toSet();
      if (snap != null && snap.ok && wildcardQids.isNotEmpty) {
        final List<Map<String, Object?>> afterQueue =
            await _readPendingDeletes();
        final List<_IntentEntry> afterEntries =
            afterQueue.map(_parseIntentEntry).toList();
        for (final int wqid in wildcardQids) {
          final List<_ExecOutcome> expanded = outcomes
              .where((_ExecOutcome o) =>
                  o.cluster.fromWildcardQids.contains(wqid))
              .toList();
          final bool settled = expanded.every((_ExecOutcome o) =>
              o.allOk &&
              !afterEntries.any((_IntentEntry e) =>
                  e.qid != wqid && _entryMatchesCluster(e, o.cluster)));
          if (settled) {
            await _clearIntentQids(def.id, <int>{wqid});
          }
        }
      }
      final List<Map<String, Object?>> finalQueue =
          await _readPendingDeletes();
      final List<_IntentEntry> finalEntries =
          finalQueue.map(_parseIntentEntry).toList();
      final bool corrupt =
          finalEntries.any((_IntentEntry e) => e.corrupt);
      bool pendingFor(_Cluster c) =>
          corrupt ||
          finalEntries.any((_IntentEntry e) =>
              e.connectorId == def.id &&
              (e.accountId == '*' || _entryMatchesCluster(e, c)));

      final List<ThirdPartyAccount> merged = <ThirdPartyAccount>[];
      for (final _ExecOutcome outcome in outcomes) {
        final _Cluster c = outcome.cluster;
        final bool pending = pendingFor(c);
        for (final ThirdPartyAccount extra in c.extraLocals) {
          merged.add(ThirdPartyAccount(
            accountId: extra.accountId,
            accountLabel: extra.accountLabel,
            stableId: extra.stableId,
            identities: extra.identities,
            connectedAt: extra.connectedAt,
            baseUrl: extra.baseUrl,
            cloudDegraded: true,
            cloudFingerprint: extra.cloudFingerprint,
            cloudPendingSync: pending,
          ));
        }
        if (outcome.displays.isEmpty) {
          // 删除格无展示; 执行失败/否决后本机条目仍在则降级
          // 展示不静默消失。
          final ThirdPartyAccount? local = c.localAccount;
          if (local != null && !outcome.deletedLocal && !outcome.allOk) {
            merged.add(ThirdPartyAccount(
              accountId: local.accountId,
              accountLabel: local.accountLabel,
              stableId: local.stableId,
              identities: local.identities,
              connectedAt: local.connectedAt,
              baseUrl: local.baseUrl,
              cloudDegraded: true,
              cloudFingerprint: outcome.baseline ?? local.cloudFingerprint,
              cloudPendingSync: pending,
            ));
          } else if (local != null &&
              !outcome.deletedLocal &&
              c.cloud == null &&
              (c.localKey == null || c.localKey!.isEmpty)) {
            // 无密钥本机残留条目 (无云无墓碑): 保留可见可删。
            merged.add(ThirdPartyAccount(
              accountId: local.accountId,
              accountLabel: local.accountLabel,
              stableId: local.stableId,
              identities: local.identities,
              connectedAt: local.connectedAt,
              baseUrl: local.baseUrl,
              cloudFingerprint: local.cloudFingerprint,
              cloudPendingSync: pending,
            ));
          }
          continue;
        }
        final DisplayAction display = outcome.displays.first;
        final ThirdPartyAccount? local = c.localAccount;
        if (display.kind == DisplayKind.cloudOnly && local == null) {
          final CloudConnectorAccount? cloud = c.cloud;
          if (cloud == null || outcome.cloudDeleted) continue;
          merged.add(ThirdPartyAccount(
            accountId: cloud.accountId,
            accountLabel: cloud.label ?? tr('云端已存'),
            stableId: cloud.stableId,
            identities: cloud.identities,
            connectedAt: cloud.connectedAt,
            baseUrl: cloud.baseUrl,
            cloudOnly: true,
            cloudDegraded: display.reason != null || !cloud.usable,
            cloudPendingSync: pending,
          ));
        } else if (local != null && !outcome.deletedLocal) {
          final bool degraded = outcome.identityChanged ||
              !outcome.allOk ||
              (display.kind == DisplayKind.keepLocalDegraded &&
                  display.reason != DegradedReason.pendingSync) ||
              (display.kind == DisplayKind.cloudOnly &&
                  display.reason != null);
          merged.add(ThirdPartyAccount(
            accountId: local.accountId,
            accountLabel: local.accountLabel,
            stableId: local.stableId,
            identities: local.identities,
            connectedAt: local.connectedAt,
            baseUrl: local.baseUrl,
            cloudDegraded: c.cloudOk && degraded,
            cloudFingerprint: outcome.baseline ?? local.cloudFingerprint,
            cloudPendingSync: pending,
          ));
        } else if (c.cloud != null && !outcome.cloudDeleted) {
          final CloudConnectorAccount cloud = c.cloud!;
          merged.add(ThirdPartyAccount(
            accountId: cloud.accountId,
            accountLabel: cloud.label ?? tr('云端已存'),
            stableId: cloud.stableId,
            identities: cloud.identities,
            connectedAt: cloud.connectedAt,
            baseUrl: cloud.baseUrl,
            cloudOnly: true,
            cloudDegraded: display.reason != null || !cloud.usable,
            cloudPendingSync: pending,
          ));
        }
      }
      out.add(ThirdPartyConnection(
        def: def,
        accounts: merged,
        hasStoredResidue: await _hasStoredResidue(
          def,
          merged
              .where((ThirdPartyAccount a) => !a.cloudOnly)
              .toList(),
        ),
      ));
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

  /// 第 3 批七家 + 第 5 批四家 + 通讯类 7 家: 展示值 (邮箱/组织名/
  /// 套餐/显示名/全名/Bot 名) 不是身份, 必须带稳定 id 才落盘,
  /// 旧条目只认凭据证明收编, 不走 label 合并。
  static const Set<String> _stableIdentityConnectorIds = <String>{
    'salesforce',
    'hubspot',
    'vercel',
    'aws',
    'azure',
    'gcp',
    'sentry',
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
    // 本机无命中时认领云端同身份条目的 accountId (B-DISCONNECT):
    // 切 Hub 后重连同一真实账号不生成新 id 与云端幽灵双份,
    // 云端授权名单也随同名保留。快照读失败则退回新 id,
    // 列表合并时再按身份去重清理。
    String? adoptedCloudId;
    if (survivor < 0 && _cloud != null) {
      // 保存手势探活绕退避, 同 _explicitSaveRound 口径。
      final CloudConnectorSnapshot snap =
          await _cloud.snapshot(force: true);
      if (snap.ok) {
        for (final CloudConnectorAccount c
            in snap.accounts[def.id] ?? const <CloudConnectorAccount>[]) {
          if (_sameCloudIdentity(
            accountId: '',
            stableId: cleanStableId,
            identities: cleanIdentities,
            otherAccountId: c.accountId,
            otherStableId: c.stableId,
            otherIdentities: c.identities,
          )) {
            adoptedCloudId = c.accountId;
            break;
          }
        }
      }
    }
    final String accountId = survivor >= 0
        ? accounts[survivor].accountId
        : adoptedCloudId ??
              'acct-${now.microsecondsSinceEpoch.toRadixString(36)}';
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
      // 基线只在 push 成功后推进 (B-ROTATE-R3 P1): 先保留
      // 幸存者旧基线落盘, 宕机期保存轮换 push 失败时基线
      // 不毒化, 恢复后 list 靠旧基线判定本机轮换重试传播;
      // 无幸存者基线为 null, 由下方 push 成功后建立。
      cloudFingerprint: key.isEmpty
          ? null
          : (survivor >= 0 ? accounts[survivor].cloudFingerprint : null),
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
    // 保存后单身份管线轮: key 非空走保存手势入口 (基线只在
    // Push 成功后由管线 SetBaseline 推进; cloud 不可达或
    // _cloud==null 走 A0 登记 repush explicitSave observed=null);
    // key 空走断开手势入口 (explicit disconnect 语义)。
    // 去重孤儿 removedIds 走 orphanCleanupAction 执行
    // (DeleteCredentialOnly, 失败保留计数, 不写身份墓碑)。
    final _ExecOutcome outcome;
    if (key.isEmpty) {
      outcome = await _explicitDisconnectRound(
        def,
        accountId: accountId,
        label: account.accountLabel,
        stableId: account.stableId,
        identities: account.identities,
        localAccount: account,
      );
    } else {
      outcome = await _explicitSaveRound(def, account, key);
    }
    for (final String removedId in removedIds) {
      if (removedId == accountId) continue;
      await _executeOrphanCleanup(
        outcome.cluster,
        removedId,
        outcome.cluster.toInput(null),
        null,
      );
    }
    final List<ThirdPartyAccount> current = await _readAccounts(def);
    return ThirdPartyConnection(def: def, accounts: current);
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
  /// 走断开手势入口逐身份管线轮 (含云端独有条目)。
  Future<void> disconnectAccount(
    ThirdPartyConnectorDef def,
    String accountId,
  ) async {
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    ThirdPartyAccount? target;
    for (final ThirdPartyAccount a in accounts) {
      if (a.accountId == accountId) target = a;
    }
    await _explicitDisconnectRound(
      def,
      accountId: accountId,
      label: target?.accountLabel,
      stableId: target?.stableId,
      identities: target?.identities ?? const <String>[],
      localAccount: target,
    );
    // 本机条目无条件清 (含无密钥残留/索引残留)。
    await _secrets.delete(_accountKeyKey(def.id, accountId));
    if (accountId == 'legacy') await _clearLegacy(def);
    final List<ThirdPartyAccount> rest = await _readAccounts(def);
    rest.removeWhere((ThirdPartyAccount a) => a.accountId == accountId);
    if (rest.isEmpty) {
      await _secrets.delete(_accountsKey(def.id));
      await _clearLegacy(def);
    } else {
      await _writeAccounts(def, rest);
    }
  }

  /// 断开这家全部账号 (兼容旧调用)。逐身份断开手势管线轮
  /// (含云端独有); 离线时云端独有未知, 通配意图保留遗留形状
  /// {accountId:'*'} 待展开 (target=null)。索引损坏枚举不到
  /// 账号时也 best-effort 按前缀删 per-account 密钥键, 再删
  /// 索引与旧键, 不留删不掉的孤儿密钥。
  Future<void> disconnect(ThirdPartyConnectorDef def) async {
    await _supersedeIntents(connectorId: def.id, kind: 'repush');
    final ({List<_Cluster> clusters, bool cloudOk}) collected =
        await _collectClusters(def);
    final List<_Cluster> clusters = collected.clusters;
    final bool cloudOk = collected.cloudOk;
    bool anyLocal = false;
    for (final _Cluster cluster in clusters) {
      final bool hasTarget = cluster.localAccount != null ||
          cluster.cloud != null ||
          cluster.rawEntries.isNotEmpty;
      if (!hasTarget) continue;
      if (cluster.localAccount != null) anyLocal = true;
      await _explicitDisconnectRound(
        def,
        accountId: cluster.accountId,
        label: cluster.label,
        stableId: cluster.stableId,
        identities: cluster.identities,
        localAccount: cluster.localAccount,
        precollected: cluster,
      );
    }
    if (!cloudOk && _cloud != null) {
      // Hub 宕机: 云端独有条目未知, 通配落队列恢复后展开。
      await _registerWildcardDelete(def.id);
    } else if (!cloudOk && _cloud == null && anyLocal) {
      // 纯本机模式无云端独有概念, 不登记通配; 各身份 A0
      // delete 意图已由管线登记, 日后启用云同步时承接。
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

/// 队列意图条目解析形 (#342 新结构): {qid:int(新)/string(遗留),
/// kind:'delete'|'repush'(缺省 delete 遗留), connectorId,
/// accountId, label?, stableId?, identities?, targetFingerprint?,
/// observedTombStamp?, origin?}。
class _IntentEntry {
  const _IntentEntry({
    required this.raw,
    required this.qid,
    required this.kind,
    required this.connectorId,
    required this.accountId,
    required this.label,
    required this.stableId,
    required this.identities,
    required this.targetFingerprint,
    required this.observedTombStamp,
    required this.origin,
    required this.corrupt,
  });

  final Map<String, Object?> raw;
  final int qid;
  final String kind;
  final String connectorId;
  final String accountId;
  final String? label;
  final String? stableId;
  final List<String> identities;
  final String? targetFingerprint;
  final int? observedTombStamp;
  final String? origin;
  final bool corrupt;
}

/// 单身份采集簇: local/cloud/墓碑对/intent 对齐结果, 供
/// adjudicate 输入与执行器上下文 (登记身份字段/展示映射)。
class _Cluster {
  _Cluster({
    required this.def,
    required this.cloudOk,
    required this.corrupt,
    required this.wildcardQids,
  });

  final ThirdPartyConnectorDef def;
  final bool cloudOk;
  final bool corrupt;
  final Set<int> wildcardQids;
  final List<({String id, String? stable, List<String> ids})> members =
      <({String id, String? stable, List<String> ids})>[];
  ThirdPartyAccount? localAccount;
  String? localKey;
  final List<ThirdPartyAccount> extraLocals = <ThirdPartyAccount>[];
  CloudConnectorAccount? cloud;
  final List<CloudConnectorAccount> orphanClouds =
      <CloudConnectorAccount>[];
  final List<CloudConnectorTombstone> pairRecords =
      <CloudConnectorTombstone>[];
  final List<_IntentEntry> rawEntries = <_IntentEntry>[];
  final List<SyncIntent> rawIntents = <SyncIntent>[];
  final Set<int> fromWildcardQids = <int>{};
  String? syntheticAccountId;
  String? syntheticLabel;
  String? syntheticStableId;
  List<String> syntheticIdentities = const <String>[];

  String accountId = '';
  String? label;
  String? stableId;
  List<String> identities = const <String>[];
  IdentityFields identityFields = const IdentityFields();
  TombstonePair pair = const TombstonePair.knownEmpty();
  String? pairAccountId;
  final Map<String, TombstonePair> pairByAccountId =
      <String, TombstonePair>{};

  void finalize() {
    for (final CloudConnectorTombstone t in pairRecords) {
      pairByAccountId[t.accountId] =
          ThirdPartyConnectorStore._pairOf(t);
    }
    if (pairRecords.isNotEmpty) {
      final List<CloudConnectorTombstone> sorted =
          <CloudConnectorTombstone>[...pairRecords]
            ..sort((CloudConnectorTombstone x, CloudConnectorTombstone y) {
              // eff 最大对; pairKnown=false 未知对排最前 (安全侧)。
              if (x.pairKnown != y.pairKnown) {
                return x.pairKnown ? 1 : -1;
              }
              return (y.eff ?? -1).compareTo(x.eff ?? -1);
            });
      pair = ThirdPartyConnectorStore._pairOf(sorted.first);
      pairAccountId = sorted.first.accountId;
    } else if (cloudOk) {
      // 云快照在场但该身份无墓碑对记录: pairKnown=false 未知
      // (双记录皆 absent), 不读作 known-empty。仅本机/意图簇
      // 且云端从未见过该身份时同样未知, 管线 C2 守卫承接;
      // 显式保存 A2 不受守卫挡。
      pair = const TombstonePair.absent();
    }
    final ThirdPartyAccount? local = localAccount;
    final CloudConnectorAccount? cloudAccount = cloud;
    accountId = syntheticAccountId ??
        local?.accountId ??
        cloudAccount?.accountId ??
        pairAccountId ??
        (rawEntries.isNotEmpty
            ? rawEntries.first.accountId
            : (members.isNotEmpty ? members.first.id : ''));
    if (local != null) {
      label = local.accountLabel;
      stableId = local.stableId;
      identities = local.identities;
    } else if (cloudAccount != null) {
      label = cloudAccount.label;
      stableId = cloudAccount.stableId;
      identities = cloudAccount.identities;
    } else if (pairRecords.isNotEmpty) {
      final CloudConnectorTombstone t = pairRecords.firstWhere(
        (CloudConnectorTombstone e) => e.accountId == pairAccountId,
        orElse: () => pairRecords.first,
      );
      label = t.label;
      stableId = t.stableId;
      identities = t.identities;
    } else if (rawEntries.isNotEmpty) {
      label = rawEntries.first.label;
      stableId = rawEntries.first.stableId;
      identities = rawEntries.first.identities;
    } else {
      label = syntheticLabel;
      stableId = syntheticStableId;
      identities = syntheticIdentities;
    }
    identityFields =
        ThirdPartyConnectorStore._identityFields(stableId, identities);
    for (final _IntentEntry e in rawEntries) {
      rawIntents.add(ThirdPartyConnectorStore._toSyncIntent(e));
    }
  }

  AccountInput toInput(ExplicitAction? explicit) {
    final ThirdPartyAccount? local = localAccount;
    LocalEntry? localEntry;
    if (local != null && localKey != null && localKey!.isNotEmpty) {
      localEntry = LocalEntry(
        identity: ThirdPartyConnectorStore._identityFields(
          local.stableId,
          local.identities,
        ),
        accountId: local.accountId,
        fingerprint: ConnectorCloudSync.fingerprintOf(localKey!),
        cloudFingerprint: local.cloudFingerprint,
      );
    }
    CloudEntry? cloudEntry;
    final CloudConnectorAccount? c = cloud;
    if (c != null && cloudOk) {
      cloudEntry = CloudEntry(
        identity: ThirdPartyConnectorStore._identityFields(
          c.stableId,
          c.identities,
        ),
        accountId: c.accountId,
        fingerprint: c.fingerprint ?? '',
        serverStamp: c.version,
        expired: c.expired,
        hasGrant: c.agentIds.isNotEmpty,
        badShape:
            !c.usable && !c.expired && c.agentIds.isNotEmpty,
      );
    }
    return AccountInput(
      identity: identityFields,
      local: localEntry,
      cloud: cloudEntry,
      tombstonePair: pair,
      rawIntents: rawIntents,
      explicit: explicit,
      cloudOk: cloudOk,
    );
  }
}

/// 执行器一轮结果 (展示映射与手势入口共用)。
class _ExecOutcome {
  const _ExecOutcome({
    required this.cluster,
    required this.displays,
    required this.deletedLocal,
    required this.cloudDeleted,
    required this.allOk,
    required this.identityChanged,
    required this.baseline,
    required this.cell,
  });

  final _Cluster cluster;
  final List<DisplayAction> displays;
  final bool deletedLocal;
  final bool cloudDeleted;
  final bool allOk;
  final bool identityChanged;
  final String? baseline;
  final String cell;
}


final Provider<ThirdPartyConnectorStore> thirdPartyConnectorStoreProvider =
    Provider<ThirdPartyConnectorStore>(
      (ref) => ThirdPartyConnectorStore(
        cloudSync: ConnectorCloudSync(ref.read(apiClientProvider)),
      ),
    );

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

/// Stripe /v1/account 响应 -> 账号名 (带 live/test 后缀区分环境)。
String? stripeAccountLabel(Object? data) {
  if (data is! Map) return null;
  String? name;
  final Object? settings = data['settings'];
  if (settings is Map && settings['dashboard'] is Map) {
    final Object? display = (settings['dashboard'] as Map)['display_name'];
    if (display is String && display.trim().isNotEmpty) name = display.trim();
  }
  if (name == null && data['business_profile'] is Map) {
    final Object? biz = (data['business_profile'] as Map)['name'];
    if (biz is String && biz.trim().isNotEmpty) name = biz.trim();
  }
  if (name == null) {
    for (final String field in <String>['email', 'id']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) {
        name = value.trim();
        break;
      }
    }
  }
  if (name == null) return null;
  final Object? live = data['livemode'];
  if (live == true) return '$name · live';
  if (live == false) return '$name · test';
  return name;
}

/// Shopify 复合粘贴解析: 「域名|令牌」(也接受空格/换行分隔)。
/// 域名必须是 *.myshopify.com, 否则返回 null (防把令牌发去别处)。
({String domain, String token})? parseShopifyCredential(String raw) {
  final List<String> parts = raw
      .trim()
      .split(RegExp(r'[|\s]+'))
      .where((String part) => part.isNotEmpty)
      .toList();
  if (parts.length != 2) return null;
  String domain = parts[0].toLowerCase();
  domain = domain.replaceFirst(RegExp(r'^https?://'), '');
  if (domain.endsWith('/')) domain = domain.substring(0, domain.length - 1);
  if (!RegExp(r'^[a-z0-9][a-z0-9-]*\.myshopify\.com$').hasMatch(domain)) {
    return null;
  }
  if (parts[1].isEmpty) return null;
  return (domain: domain, token: parts[1]);
}

/// Shopify shop.json 响应 -> 「店名 · 域名」。
String? shopifyAccountLabel(Object? data, String domain) {
  if (data is Map && data['shop'] is Map) {
    final Object? name = (data['shop'] as Map)['name'];
    if (name is String && name.trim().isNotEmpty) {
      return '${name.trim()} · $domain';
    }
  }
  return domain;
}

/// PayPal 复合粘贴解析: 「live|sandbox 必须写明|Client ID|Secret」。
/// 环境不写明或写错返回 null, 不猜 (猜错会拿正式凭据打沙盒或反之)。
({String environment, String clientId, String secret})? parsePayPalCredential(
  String raw,
) {
  final List<String> parts = raw
      .trim()
      .split('|')
      .map((String part) => part.trim())
      .toList();
  if (parts.length != 3) return null;
  final String environment = parts[0].toLowerCase();
  if (environment != 'live' && environment != 'sandbox') return null;
  if (parts[1].isEmpty || parts[2].isEmpty) return null;
  if (parts[1].contains(RegExp(r'\s')) || parts[2].contains(RegExp(r'\s'))) {
    return null;
  }
  return (environment: environment, clientId: parts[1], secret: parts[2]);
}

/// PayPal OAuth 令牌响应 -> 「PayPal live · app_id」。
String? paypalAccountLabel(Object? data, String environment) {
  if (data is Map) {
    final Object? appId = data['app_id'];
    if (appId is String && appId.trim().isNotEmpty) {
      return 'PayPal $environment · ${appId.trim()}';
    }
  }
  return 'PayPal $environment';
}

/// Supabase Management API /v1/projects 响应 (项目列表) -> 标识。
String? supabaseAccountLabel(Object? data) {
  if (data is! List) return null;
  if (data.isEmpty) return trf('Supabase · {0} 个项目', <Object?>[0]);
  String? first;
  final Object? head = data.first;
  if (head is Map) {
    for (final String field in <String>['name', 'ref', 'id']) {
      final Object? value = head[field];
      if (value is String && value.trim().isNotEmpty) {
        first = value.trim();
        break;
      }
    }
  }
  if (first == null) {
    return trf('Supabase · {0} 个项目', <Object?>[data.length]);
  }
  if (data.length == 1) return first;
  return trf('{0} 等 {1} 个项目', <Object?>[first, data.length]);
}

/// Firebase Management API projects 响应 -> 标识。
String? firebaseAccountLabel(Object? data) {
  if (data is! Map || data['results'] is! List) return null;
  final List<dynamic> results = data['results'] as List<dynamic>;
  if (results.isEmpty) return trf('Firebase · {0} 个项目', <Object?>[0]);
  String? first;
  final Object? head = results.first;
  if (head is Map) {
    for (final String field in <String>['displayName', 'projectId']) {
      final Object? value = head[field];
      if (value is String && value.trim().isNotEmpty) {
        first = value.trim();
        break;
      }
    }
  }
  if (first == null) {
    return trf('Firebase · {0} 个项目', <Object?>[results.length]);
  }
  if (results.length == 1) return first;
  return trf('{0} 等 {1} 个项目', <Object?>[first, results.length]);
}

/// 数据库探活错误 -> 界面文案 (不带连接串与服务器原文)。
ThirdPartyConnectException dataPayProbeFailure(
  ThirdPartyConnectorDef def,
  DataPayProbeError error,
) {
  final String message = switch (error) {
    DataPayProbeError.invalidFormat => trf(
      '{0} 连接串格式不对, 请按上面的格式粘贴完整连接串',
      <Object?>[def.name],
    ),
    DataPayProbeError.srvUnsupported => tr(
      'mongodb+srv:// 暂不支持, 请改用标准连接串 mongodb://主机:端口/数据库',
    ),
    DataPayProbeError.authRejected => trf(
      '{0} 拒绝了这个连接串, 请确认用户、密码与数据库没填错',
      <Object?>[def.name],
    ),
    DataPayProbeError.unsupportedAuth => trf(
      '{0} 的认证方式暂不支持, 需要 SCRAM-SHA-256',
      <Object?>[def.name],
    ),
    DataPayProbeError.cleartextRefused => tr(
      '服务器要求明文密码但连接未加密, 已拒绝发送; 请加 sslmode=require',
    ),
    DataPayProbeError.md5Refused => tr(
      '服务器要求 MD5 密码响应但连接未加密, 已拒绝发送; 请加 sslmode=require',
    ),
    DataPayProbeError.tlsUnsupported => trf(
      '{0} 服务器不支持 TLS, 已拒绝明文连接; 确认要明文请显式写 sslmode=disable',
      <Object?>[def.name],
    ),
    DataPayProbeError.unreachable => trf('连不上 {0}, 请检查主机、端口与网络后重试', <Object?>[
      def.name,
    ]),
    DataPayProbeError.serverError => trf('{0} 校验失败, 请稍后重试', <Object?>[
      def.name,
    ]),
  };
  return ThirdPartyConnectException(message);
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
  // m8 纵深防御: 判清洗后 label 非空, 不只判入参非 null。
  final String? cleanLabel = sanitizeAccountLabel(label);
  if (cleanLabel == null || cleanStableId == null) {
    throw ThirdPartyConnectException(
      trf('{0} 校验失败: 没确认到账号身份, 请确认令牌没填错后重试', <Object?>[def.name]),
    );
  }
  return ThirdPartyVerifiedIdentity(
    label: cleanLabel,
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

/// 第 3 批稳定 id 规范化层: 所有 label/stableId 都从同一组解析
/// 函数派生 (解码后的形状判定 -> 大小写折叠 -> 字符集判定 ->
/// cleanThirdPartyStableId), 不在各入口逐变体打补丁。只认官方
/// 文档形状的字段位置, 不深搜、不捞嵌套/包裹形状里的 id, 也不
/// 把凭据包里自带的值回声当服务器确认。形状不对一律 null,
/// 由 _requireStableIdentity 拒绝落盘。
String? _stableToken(
  Object? value,
  RegExp pattern, {
  bool lowerCase = false,
}) {
  if (value is! String) return null;
  final String folded = lowerCase ? value.toLowerCase() : value;
  if (!pattern.hasMatch(folded)) return null;
  return cleanThirdPartyStableId(folded);
}

/// 共享身份判定规则 (F5-F9, 规范化层单管线): 身份字段在场
/// (键存在且非 null) 但形状坏 -> 拒绝, 回退只许发生在字段
/// 缺失时, 绝不越过损坏字段去捞下一个; 同类身份值出现多处
/// 且不一致 -> 拒绝, 绝不静默挑一个。各家解析都走这一处,
/// 不逐变体打补丁。
bool _hasIdentityField(Map<dynamic, dynamic> map, String key) =>
    map.containsKey(key) && map[key] != null;

({bool present, String? value}) _identityCandidate(
  Map<dynamic, dynamic> map,
  String key,
  RegExp pattern, {
  bool lowerCase = false,
  String? Function(String token)? canonicalize,
}) {
  if (!_hasIdentityField(map, key)) {
    return (present: false, value: null);
  }
  String? value = _stableToken(map[key], pattern, lowerCase: lowerCase);
  if (value != null && canonicalize != null) value = canonicalize(value);
  return (present: true, value: value);
}

/// 同类候选归一: ok=false 表示有在场坏形状或多值不一致
/// (调用方必须整体拒绝, 不能回退别类); ok=true 且 value=null
/// 表示全部缺失 (才许回退); value 非空为唯一一致值。
({bool ok, String? value}) _resolveIdentityCandidates(
  List<({bool present, String? value})> candidates,
) {
  String? result;
  for (final ({bool present, String? value}) candidate in candidates) {
    if (!candidate.present) continue;
    if (candidate.value == null) return (ok: false, value: null);
    if (result != null && result != candidate.value) {
      return (ok: false, value: null);
    }
    result = candidate.value;
  }
  return (ok: true, value: result);
}

/// Salesforce userinfo 响应 -> 邮箱 (或姓名, 只作展示)。
String? salesforceAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>[
      'email',
      'preferred_username',
      'name',
    ]) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

/// Salesforce org id 规范形: 18 位形 = 15 位 + 3 位大小写校验
/// 后缀, 规范形取前 15 位, 15/18 两种写法去重到同一条目;
/// 其余长度原样 (形状判定在调用方)。
String _salesforceOrgCanonical(String org) =>
    org.length == 18 ? org.substring(0, 15) : org;

/// Salesforce sub 官方形态解析: 只认 https + salesforce.com /
/// force.com 家族主机 (含 login/test/实例主机) + 无 userinfo +
/// 路径恰为 /id/<orgId>/<userId> (两段均 id 形状, 原始路径段
/// 不许百分号编码) + 无 query/fragment。任一不符返回 null,
/// 不从任意 URL 里捞 org 段。
String? _salesforceSubOrg(Object? sub) {
  if (sub is! String) return null;
  final Uri? uri = Uri.tryParse(sub);
  if (uri == null || uri.scheme != 'https') return null;
  final String host = uri.host.toLowerCase();
  final bool officialHost = host == 'salesforce.com' ||
      host.endsWith('.salesforce.com') ||
      host == 'force.com' ||
      host.endsWith('.force.com');
  if (!officialHost) return null;
  // authority 必须恰为主机或主机:443, userinfo (含空 userinfo
  // 的 @, Uri 规范化会吞掉, 须看原文) 与非 443 端口一律拒绝。
  if (uri.authority != host && uri.authority != '$host:443') return null;
  final int schemeEnd = sub.indexOf('://');
  if (schemeEnd < 0) return null;
  final int rawPathStart = sub.indexOf('/', schemeEnd + 3);
  if (rawPathStart < 0) return null;
  if (sub.substring(schemeEnd + 3, rawPathStart).contains('@')) {
    return null;
  }
  if (uri.hasQuery || uri.hasFragment) return null;
  // 原始路径段判定: Uri.path 会把 %30 这类百分号编码规范化
  // 成明文, 必须看 sub 原文里 authority 之后的原始路径。
  final List<String> rawSegments =
      sub.substring(rawPathStart).split('/');
  if (rawSegments.length != 4 ||
      rawSegments[0].isNotEmpty ||
      rawSegments[1] != 'id') {
    return null;
  }
  final RegExp idShape = RegExp(r'^[A-Za-z0-9_-]+$');
  if (!idShape.hasMatch(rawSegments[2]) ||
      !idShape.hasMatch(rawSegments[3])) {
    return null;
  }
  return _salesforceOrgCanonical(rawSegments[2]);
}

/// Salesforce 稳定 id: organization_id 与 sub 两处同类身份走
/// 共享规则 — 任一在场但形状坏、或两处 org 规范形不一致,
/// 整体拒绝; 只在缺失时才靠另一处。邮箱/姓名只是展示。
String? salesforceStableId(Object? data) {
  if (data is! Map) return null;
  final ({bool present, String? value}) orgField = _identityCandidate(
    data,
    'organization_id',
    RegExp(r'^[A-Za-z0-9_-]+$'),
    canonicalize: _salesforceOrgCanonical,
  );
  final ({bool present, String? value}) subField = (
    present: _hasIdentityField(data, 'sub'),
    value: _salesforceSubOrg(data['sub']),
  );
  final ({bool ok, String? value}) resolved =
      _resolveIdentityCandidates(<({bool present, String? value})>[
    orgField,
    subField,
  ]);
  if (!resolved.ok || resolved.value == null) return null;
  return 'salesforce:org:${resolved.value}';
}

/// HubSpot portalId 规范化: 只接受有限正整数 (数字或纯数字
/// 字符串), num 与字符串统一上限 2^53-1 (以上 double 已不能
/// 精确表示整数), 前导零折叠。Infinity/NaN/小数/0/负数/布尔/
/// 全角数字等坏形状一律 null, 不截断、不合成, 也不让 toInt
/// 抛错逃逸。label 与 stableId 共用这一处判定。
int? hubspotPortalId(Object? data) {
  if (data is! Map) return null;
  const int cap = 9007199254740991; // 2^53-1
  final Object? portalId = data['portalId'];
  if (portalId is num) {
    if (portalId.isFinite &&
        portalId > 0 &&
        portalId <= cap &&
        portalId == portalId.truncate()) {
      return portalId.toInt();
    }
    return null;
  }
  if (portalId is String) {
    final String trimmed = portalId.trim();
    if (RegExp(r'^[0-9]+$').hasMatch(trimmed)) {
      // 先用 BigInt 比上限, 超长数字串不靠 int 解析溢出判定。
      final BigInt? parsed = BigInt.tryParse(trimmed);
      if (parsed != null &&
          parsed > BigInt.zero &&
          parsed <= BigInt.from(cap)) {
        return parsed.toInt();
      }
    }
  }
  return null;
}

/// HubSpot account-info 响应 -> portal 展示标识。
String? hubspotAccountLabel(Object? data) {
  final int? portalId = hubspotPortalId(data);
  return portalId == null ? null : trf('Portal {0}', <Object?>[portalId]);
}

/// HubSpot 稳定 id: 规范化后的 portalId。
String? hubspotStableId(Object? data) {
  final int? portalId = hubspotPortalId(data);
  return portalId == null ? null : 'hubspot:portal:$portalId';
}

/// Vercel /v2/user 响应 user 嵌套迭代展开, 深度帽 8 (最多展开
/// 8 层 user), 超帽/自引用/user 在场但非对象返回 null, 深嵌套
/// 不递归爆栈。返回从顶层到最内层 user 的整条路径, label 与
/// stableId 共用; 身份候选从整条路径收集, 中间层藏的同类 id
/// 与最内层不一致同样拒绝, 不静默挑一层。
List<Map<dynamic, dynamic>>? _vercelUserPath(Object? data) {
  if (data is! Map) return null;
  final List<Map<dynamic, dynamic>> path = <Map<dynamic, dynamic>>[data];
  Map<dynamic, dynamic> current = data;
  while (_hasIdentityField(current, 'user')) {
    if (path.length - 1 == 8) return null;
    final Object? user = current['user'];
    if (user is! Map) return null;
    current = user;
    path.add(current);
  }
  return path;
}

/// Vercel /v2/user 响应 -> 用户名 (或邮箱/姓名, 只作展示);
/// 只有 team 形状时回退 team 名/slug 展示。
String? vercelAccountLabel(Object? data) {
  final List<Map<dynamic, dynamic>>? path = _vercelUserPath(data);
  if (path == null) return null;
  final Map<dynamic, dynamic> userMap = path.last;
  for (final String field in <String>['username', 'email', 'name']) {
    final Object? value = userMap[field];
    if (value is String && value.trim().isNotEmpty) return value.trim();
  }
  for (final Map<dynamic, dynamic> map in path) {
    final Object? team = map['team'];
    if (team is Map) {
      for (final String field in <String>['name', 'slug']) {
        final Object? value = team[field];
        if (value is String && value.trim().isNotEmpty) return value.trim();
      }
    }
  }
  return null;
}

/// Vercel 稳定 id (官方 /v2/user 形状 {"user": {...}}; team
/// 范围令牌的真形状未实测, UNKNOWN, 只按已记录的 team.id /
/// user.teamId 位置回退): user 身份只认 user 位置内的 id,
/// 顶层裸 id / 顶层 teamId 不是文档位置, 在场即拒绝。共享
/// 规则: user.id 在场但形状坏拒绝, 不回退 team; team 候选
/// (各层 team.id 与 user 层 teamId) 任一在场坏形状或多值
/// 不一致拒绝, 即使 user id 合法也不静默挑; team 回退只在
/// user id 缺失时。user 与 team 用不同前缀, 同串不跨类碰撞。
String? vercelStableId(Object? data) {
  final List<Map<dynamic, dynamic>>? path = _vercelUserPath(data);
  if (path == null) return null;
  final Map<dynamic, dynamic> top = path.first;
  if (_hasIdentityField(top, 'id') || _hasIdentityField(top, 'teamId')) {
    return null;
  }
  final RegExp idShape = RegExp(r'^[A-Za-z0-9_-]+$');
  final ({bool ok, String? value}) user = _resolveIdentityCandidates(
    <({bool present, String? value})>[
      for (final Map<dynamic, dynamic> map in path.skip(1))
        _identityCandidate(map, 'id', idShape),
    ],
  );
  if (!user.ok) return null;
  final List<({bool present, String? value})> teamCandidates =
      <({bool present, String? value})>[];
  for (int i = 0; i < path.length; i++) {
    final Map<dynamic, dynamic> map = path[i];
    if (_hasIdentityField(map, 'team')) {
      final Object? team = map['team'];
      if (team is! Map) return null;
      teamCandidates.add(_identityCandidate(team, 'id', idShape));
    }
    if (i > 0) {
      teamCandidates.add(_identityCandidate(map, 'teamId', idShape));
    }
  }
  final ({bool ok, String? value}) team =
      _resolveIdentityCandidates(teamCandidates);
  if (!team.ok) return null;
  if (user.value != null) return 'vercel:user:${user.value}';
  if (team.value != null) return 'vercel:team:${team.value}';
  return null;
}

/// Sentry organizations 首个组织 (列表形状门: 非列表/空列表/
/// 首项非对象一律 null, 不往后捞后面的组织凑身份)。
Map<dynamic, dynamic>? _sentryFirstOrg(Object? data) {
  if (data is List && data.isNotEmpty && data.first is Map) {
    return data.first as Map<dynamic, dynamic>;
  }
  return null;
}

/// Sentry organizations 响应 (列表) -> 第一个组织名 (或 slug,
/// 只作展示)。
String? sentryAccountLabel(Object? data) {
  final Map<dynamic, dynamic>? first = _sentryFirstOrg(data);
  if (first != null) {
    for (final String field in <String>['name', 'slug']) {
      final Object? value = first[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
    return trf('{0} 个组织', <Object?>[(data as List).length]);
  }
  return null;
}

/// Sentry 组织数字 id 规范化: 正整数或纯数字字符串, 前导零
/// 折叠, num/字符串统一上限 2^53-1。坏形状 null。
String? _sentryOrgNumericId(Object? id) {
  const int cap = 9007199254740991; // 2^53-1
  if (id is int) {
    return id > 0 && id <= cap ? id.toString() : null;
  }
  if (id is String && RegExp(r'^[0-9]+$').hasMatch(id)) {
    final BigInt? parsed = BigInt.tryParse(id);
    if (parsed != null &&
        parsed > BigInt.zero &&
        parsed <= BigInt.from(cap)) {
      return parsed.toString();
    }
  }
  return null;
}

/// Sentry 稳定 id: 每组织单一规范身份 — 数字 id 在场且合法
/// 时用数字 id (改名不换身份), slug 只在 id 缺失时用 (小写
/// 折叠)。共享规则: slug/id 任一在场但形状坏整体拒绝, 不
/// 切换表示法凑身份 (同一组织绝不产生两个稳定 id)。非列表/
/// 空列表拒绝, 组织名只是展示绝不当身份。
String? sentryStableId(Object? data) {
  final Map<dynamic, dynamic>? first = _sentryFirstOrg(data);
  if (first == null) return null;
  final ({bool present, String? value}) slug = _identityCandidate(
    first,
    'slug',
    RegExp(r'^[a-z0-9][a-z0-9_-]*$'),
    lowerCase: true,
  );
  if (slug.present && slug.value == null) return null;
  final bool idPresent = _hasIdentityField(first, 'id');
  final String? numericId =
      idPresent ? _sentryOrgNumericId(first['id']) : null;
  if (idPresent && numericId == null) return null;
  if (numericId != null) return 'sentry:org-id:$numericId';
  if (slug.value != null) return 'sentry:org:${slug.value}';
  return null;
}

/// GCP projects 首个项目 (形状门: 响应非对象、projects 非
/// 列表/空列表、首项非对象一律 null, 不往后捞项目凑身份)。
Map<dynamic, dynamic>? _gcpFirstProject(Object? data) {
  if (data is Map && data['projects'] is List) {
    final List<dynamic> projects = data['projects'] as List<dynamic>;
    if (projects.isNotEmpty && projects.first is Map) {
      return projects.first as Map<dynamic, dynamic>;
    }
  }
  return null;
}

/// Google Cloud projects 响应 -> 第一个项目名 (或项目数,
/// 只作展示; 无可见项目只作展示文案, 不是身份)。
String? gcpAccountLabel(Object? data) {
  if (data is Map && data['projects'] is List) {
    final List<dynamic> projects = data['projects'] as List<dynamic>;
    if (projects.isEmpty) return tr('无可见项目');
    final Map<dynamic, dynamic>? first = _gcpFirstProject(data);
    if (first != null) {
      for (final String field in <String>['name', 'projectId']) {
        final Object? value = first[field];
        if (value is String && value.trim().isNotEmpty) return value.trim();
      }
    }
    return trf('{0} 个项目', <Object?>[projects.length]);
  }
  return null;
}

/// GCP 稳定 id: 服务器返回的首个可见 projectId (小写折叠)。
/// projects 形状不对或无可见项目返回 null 拒绝落盘: 两个不同
/// 令牌绝不塌缩成同一条「无可见项目」条目, 也不拿凭据包里
/// 自带的项目字符串回声当身份 (凭据只有令牌, 无项目字段)。
String? gcpStableId(Object? data) {
  final Map<dynamic, dynamic>? first = _gcpFirstProject(data);
  if (first == null) return null;
  final String? projectId = _stableToken(
    first['projectId'],
    RegExp(r'^[a-z0-9][a-z0-9_-]*$'),
    lowerCase: true,
  );
  return projectId == null ? null : 'gcp:project:$projectId';
}

/// Azure subscription 响应 -> 订阅名 (只作展示)。
String? azureAccountLabel(Object? data) {
  if (data is Map) {
    final Object? name = data['displayName'];
    if (name is String && name.trim().isNotEmpty) return name.trim();
    final Object? id = data['subscriptionId'];
    if (id is String && id.trim().isNotEmpty) return id.trim();
  }
  return null;
}

/// Azure 稳定 id: 只认订阅响应里服务器确认的 tenantId +
/// subscriptionId (小写折叠), 绝不拿凭据包 tenant_id 回声当
/// 身份。subscriptionId 与资源 id (/subscriptions/<id>) 是
/// 同类订阅身份的两个服务器来源, 一起走共享解析器: 任一
/// 在场但形状坏、或两处不一致都整体拒绝, 回退到资源 id
/// 只许发生在 subscriptionId 缺失时 (F9)。服务器订阅与
/// 凭据包请求的订阅不一致、或凭据包 tenant 是 GUID 且与
/// 服务器 tenantId 不一致时同样拒绝 (防代理/串话把别的
/// 账号存进来)。
String? azureStableId(
  Object? data, {
  String? bundleTenantId,
  String? bundleSubscriptionId,
}) {
  if (data is! Map) return null;
  final RegExp idShape = RegExp(r'^[a-z0-9][a-z0-9._-]*$');
  final String? tenantId = _stableToken(
    data['tenantId'],
    idShape,
    lowerCase: true,
  );
  if (tenantId == null ||
      tenantId.split('.').any((String segment) => segment.isEmpty)) {
    return null;
  }
  // 资源 id 候选: 在场 (键存在且非 null) 但不是官方形态
  // /subscriptions/<subscriptionId> 时 value=null, 由共享
  // 解析器整体拒绝, 不靠另一来源蒙混过关。
  String? fromResource;
  final Object? resourceId = data['id'];
  if (resourceId is String) {
    final List<String> segments = resourceId.split('/');
    if (segments.length == 3 &&
        segments[0].isEmpty &&
        segments[1].toLowerCase() == 'subscriptions') {
      fromResource = _stableToken(
        segments[2],
        idShape,
        lowerCase: true,
      );
    }
  }
  final ({bool ok, String? value}) resolved =
      _resolveIdentityCandidates(<({bool present, String? value})>[
    _identityCandidate(data, 'subscriptionId', idShape, lowerCase: true),
    (
      present: _hasIdentityField(data, 'id'),
      value: fromResource,
    ),
  ]);
  if (!resolved.ok || resolved.value == null) return null;
  final String subscriptionId = resolved.value!;
  if (bundleSubscriptionId != null &&
      bundleSubscriptionId.toLowerCase() != subscriptionId) {
    return null;
  }
  if (bundleTenantId != null &&
      RegExp(
        r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
      ).hasMatch(bundleTenantId) &&
      bundleTenantId.toLowerCase() != tenantId) {
    return null;
  }
  return 'azure:$tenantId|$subscriptionId';
}

/// AWS STS GetCallerIdentity 文档形状解析 (规范化层单管线):
/// 只认 GetCallerIdentityResponse/GetCallerIdentityResult
/// 包装 (xmlns 只许官方 STS 命名空间或缺失), Result 内只许
/// Arn/UserId/Account 各至多一个纯文本元素, 其后只许
/// ResponseMetadata/RequestId。裸 Account、注释/CDATA/HTML
/// 包裹、包装外或 Result 外的 Account、未知元素、实体转义、
/// 错误响应一律 null, 不在任意字符串里捞 Account 标签。
({String account, String? arn})? _awsCallerIdentity(Object? data) {
  if (data is! String) return null;
  if (data.contains('<!--') ||
      data.contains('<![CDATA[') ||
      data.contains('<!DOCTYPE') ||
      data.contains('<Error') ||
      data.contains('ErrorResponse')) {
    return null;
  }
  final RegExpMatch? wrapper = RegExp(
    r'^\s*(?:<\?xml[^>]*\?>\s*)?'
    r'<GetCallerIdentityResponse'
    r'(?:\s+xmlns="https://sts\.amazonaws\.com/doc/2011-06-15/")?>'
    r'\s*<GetCallerIdentityResult>(.*?)</GetCallerIdentityResult>'
    r'\s*(?:<ResponseMetadata>\s*'
    r'(?:<RequestId>[^<&]*</RequestId>\s*)?'
    r'</ResponseMetadata>\s*)?'
    r'</GetCallerIdentityResponse>\s*$',
    dotAll: true,
  ).firstMatch(data);
  if (wrapper == null) return null;
  String rest = wrapper.group(1)!;
  final Map<String, String> fields = <String, String>{};
  for (final String tag in <String>['Arn', 'UserId', 'Account']) {
    final List<RegExpMatch> matches =
        RegExp('<$tag>([^<&]*)</$tag>').allMatches(rest).toList();
    if (matches.length > 1) return null;
    if (matches.length == 1) {
      fields[tag] = matches.single.group(1)!.trim();
      rest = rest.replaceFirst(matches.single.group(0)!, '');
    }
  }
  // Result 内除已认元素外只许空白, 未知/嵌套元素拒绝。
  if (rest.trim().isNotEmpty) return null;
  final String? account = fields['Account'];
  if (account == null || !RegExp(r'^[0-9]{1,12}$').hasMatch(account)) {
    return null;
  }
  final String? arn = fields['Arn'];
  if (arn != null) {
    final RegExpMatch? arnAccount = RegExp(
      r'^arn:[^:\s]+:[^:\s]*:[^:\s]*:([0-9]{1,12}):\S+$',
    ).firstMatch(arn);
    if (arnAccount == null || arnAccount.group(1) != account) return null;
  }
  return (account: account, arn: arn);
}

/// AWS STS GetCallerIdentity XML 响应 -> ARN (或账号, 只作
/// 展示; 与稳定 id 共用同一文档形状解析, 包装外不捞)。
String? awsAccountLabel(Object? data) {
  final ({String account, String? arn})? identity =
      _awsCallerIdentity(data);
  if (identity == null) return null;
  return identity.arn ?? identity.account;
}

/// AWS 稳定 id: 文档包装内唯一的 Account (纯数字, 至多 12
/// 位, 前导零保留), Arn 账号段交叉核对。不拿 Arn 单独凑
/// 身份, 也不拿凭据包 access_key_id 当身份。
String? awsStableId(Object? data) {
  final ({String account, String? arn})? identity =
      _awsCallerIdentity(data);
  return identity == null ? null : 'aws:account:${identity.account}';
}

/// 解析多字段凭据 JSON (Salesforce / AWS / Azure): 必须是 JSON
/// 对象, [required] 字段齐全且为非空字符串, 字段值不许带空白/
/// 控制/零宽字符。非对象/嵌套/非字符串字段一律拒绝, 报错不带
/// 凭据原文。
Map<String, String> parseCredentialBundle(
  ThirdPartyConnectorDef def,
  String key,
  List<String> required,
) {
  Object? decoded;
  try {
    decoded = jsonDecode(key);
  } catch (_) {
    throw ThirdPartyConnectException(
      trf('{0} 凭据不是有效的 JSON, 请按说明粘贴一行 JSON', <Object?>[def.name]),
    );
  }
  if (decoded is! Map) {
    throw ThirdPartyConnectException(
      trf('{0} 凭据不是有效的 JSON, 请按说明粘贴一行 JSON', <Object?>[def.name]),
    );
  }
  final Map<String, String> out = <String, String>{};
  for (final MapEntry<dynamic, dynamic> entry in decoded.entries) {
    if (entry.key is String && entry.value is String) {
      out[entry.key as String] = (entry.value as String).trim();
    }
  }
  for (final String field in required) {
    if ((out[field] ?? '').isEmpty) {
      throw ThirdPartyConnectException(
        trf('{0} 凭据缺少 {1} 字段, 请按说明补齐', <Object?>[def.name, field]),
      );
    }
  }
  for (final MapEntry<String, String> entry in out.entries) {
    const Set<String> credentialFields = <String>{
      'instance_url',
      'access_token',
      'access_key_id',
      'secret_access_key',
      'session_token',
      'region',
      'tenant_id',
      'client_id',
      'client_secret',
      'subscription_id',
    };
    if ((required.contains(entry.key) ||
            credentialFields.contains(entry.key)) &&
        hasBadCredentialChars(entry.value)) {
      throw ThirdPartyConnectException(
        trf('{0} 凭据不是有效的 JSON, 请按说明粘贴一行 JSON', <Object?>[def.name]),
      );
    }
  }
  return out;
}

/// Salesforce instance_url 校验: 只许 https 的 salesforce.com /
/// force.com 官方域名, 防把令牌发去任意地址; userinfo 与非 443
/// 端口明确拒绝, 不靠规范化悄悄吞掉。
String salesforceInstanceBase(ThirdPartyConnectorDef def, String raw) {
  final Uri? uri = Uri.tryParse(raw.trim());
  final String host = uri?.host.toLowerCase() ?? '';
  final bool official = host == 'salesforce.com' ||
      host.endsWith('.salesforce.com') ||
      host == 'force.com' ||
      host.endsWith('.force.com');
  if (uri == null ||
      uri.scheme != 'https' ||
      !official ||
      uri.userInfo.isNotEmpty ||
      (uri.hasPort && uri.port != 443)) {
    throw ThirdPartyConnectException(
      tr('Salesforce instance_url 必须是 https 的 salesforce.com 或 force.com 官方地址'),
    );
  }
  return 'https://$host';
}

/// AWS STS 区域端点主机名, 按分区选后缀: 中国区 (cn-*) 是
/// amazonaws.com.cn, 其余 amazonaws.com; us-east-1 用全球端点。
String awsStsHost(String region) {
  if (region.startsWith('cn-')) return 'sts.$region.amazonaws.com.cn';
  if (region == 'us-east-1') return 'sts.amazonaws.com';
  return 'sts.$region.amazonaws.com';
}

/// Azure 令牌端点 URL: tenant 只许字母/数字/连字符/点, 且不许
/// 空点段 (`.`、`..`、`a..b` 等会被 Uri 规范化改路径), 入 URL
/// 前再 encodeComponent 一次。
String azureTokenUrl(String tenant) {
  if (!RegExp(r'^[A-Za-z0-9.-]+$').hasMatch(tenant) ||
      tenant.split('.').any((String segment) => segment.isEmpty)) {
    throw ThirdPartyConnectException(tr('Azure tenant_id 格式不对'));
  }
  return 'https://login.microsoftonline.com/'
      '${Uri.encodeComponent(tenant)}/oauth2/v2.0/token';
}

String _awsAmzDate(DateTime utc) {
  String two(int n) => n.toString().padLeft(2, '0');
  return '${utc.year}${two(utc.month)}${two(utc.day)}T'
      '${two(utc.hour)}${two(utc.minute)}${two(utc.second)}Z';
}

List<int> _hmacSha256(List<int> key, String data) =>
    Hmac(sha256, key).convert(utf8.encode(data)).bytes;

/// AWS SigV4 Authorization 头 (STS GetCallerIdentity 专用形态):
/// 纯函数, [nowUtc] 注入便于测试对官方签名向量。
String awsSigV4Authorization({
  required String accessKeyId,
  required String secretAccessKey,
  String? sessionToken,
  required String region,
  required String host,
  required String body,
  required DateTime nowUtc,
}) {
  final String amzDate = _awsAmzDate(nowUtc);
  final String dateStamp = amzDate.substring(0, 8);
  final Map<String, String> headers = <String, String>{
    'content-type': 'application/x-www-form-urlencoded',
    'host': host,
    'x-amz-date': amzDate,
    if (sessionToken != null && sessionToken.isNotEmpty)
      'x-amz-security-token': sessionToken,
  };
  final List<String> names = headers.keys.toList()..sort();
  final String canonicalHeaders =
      names.map((String n) => '$n:${headers[n]}\n').join();
  final String signedHeaders = names.join(';');
  final String payloadHash = sha256.convert(utf8.encode(body)).toString();
  final String canonicalRequest =
      'POST\n/\n\n$canonicalHeaders\n$signedHeaders\n$payloadHash';
  final String scope = '$dateStamp/$region/sts/aws4_request';
  final String stringToSign = 'AWS4-HMAC-SHA256\n$amzDate\n$scope\n'
      '${sha256.convert(utf8.encode(canonicalRequest))}';
  List<int> signingKey =
      _hmacSha256(utf8.encode('AWS4$secretAccessKey'), dateStamp);
  signingKey = _hmacSha256(signingKey, region);
  signingKey = _hmacSha256(signingKey, 'sts');
  signingKey = _hmacSha256(signingKey, 'aws4_request');
  final String signature =
      Hmac(sha256, signingKey).convert(utf8.encode(stringToSign)).toString();
  return 'AWS4-HMAC-SHA256 Credential=$accessKeyId/$scope, '
      'SignedHeaders=$signedHeaders, Signature=$signature';
}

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

/// 第 2 批 8 家 + 第 3 批 7 家 + 第 5 批 4 家: 稳定 id 解析不到
/// 就拒绝落盘, HTTP 200 也不例外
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
      case 'postgresql':
        try {
          return _labelIdentity(await probePostgres(key));
        } on DataPayProbeException catch (e) {
          throw dataPayProbeFailure(def, e.error);
        }
      case 'mongodb':
        try {
          return _labelIdentity(await probeMongo(key));
        } on DataPayProbeException catch (e) {
          throw dataPayProbeFailure(def, e.error);
        }
      case 'supabase':
        if (!key.startsWith('sbp_')) {
          throw ThirdPartyConnectException(
            tr('这是项目 anon/service_role 密钥, 不是 Personal Access Token (sbp_ 开头)'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.supabase.com/v1/projects',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(supabaseAccountLabel(resp.data));
      case 'firebase':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://firebase.googleapis.com/v1beta1/projects',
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
        return _labelIdentity(firebaseAccountLabel(resp.data));
      case 'stripe':
        if (key.startsWith('pk_')) {
          throw ThirdPartyConnectException(
            tr('这是 pk_ 公开密钥, 校验不了账号; 请用 rk_ 受限密钥'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.stripe.com/v1/account',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(stripeAccountLabel(resp.data));
      case 'shopify':
        final ({String domain, String token})? credential =
            parseShopifyCredential(key);
        if (credential == null) {
          throw ThirdPartyConnectException(
            tr('格式不对: 请按「店铺域名|令牌」粘贴, 域名须是 *.myshopify.com'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://${credential.domain}/admin/api/2024-10/shop.json',
          options: Options(
            headers: <String, String>{
              'X-Shopify-Access-Token': credential.token,
            },
          ),
        );
        if (resp.statusCode == 404) {
          throw ThirdPartyConnectException(tr('找不到这个店铺, 请确认店铺域名没填错'));
        }
        _throwForStatus(def, resp.statusCode);
        return _labelIdentity(shopifyAccountLabel(resp.data, credential.domain));
      case 'paypal':
        final ({String environment, String clientId, String secret})?
        credential = parsePayPalCredential(key);
        if (credential == null) {
          throw ThirdPartyConnectException(
            tr('格式不对: 请按「live|Client ID|Secret」粘贴, 环境写 live 或 sandbox'),
          );
        }
        final String host = credential.environment == 'live'
            ? 'api-m.paypal.com'
            : 'api-m.sandbox.paypal.com';
        final String basic = base64Encode(
          utf8.encode('${credential.clientId}:${credential.secret}'),
        );
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://$host/v1/oauth2/token',
          data: <String, String>{'grant_type': 'client_credentials'},
          options: Options(
            contentType: Headers.formUrlEncodedContentType,
            headers: <String, String>{'Authorization': 'Basic $basic'},
          ),
        );
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('PayPal 拒绝了这组凭据, 请确认 Client ID、Secret 与环境 (live/sandbox) 对得上'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        if (resp.data is! Map ||
            (resp.data as Map)['access_token'] is! String) {
          throw ThirdPartyConnectException(tr('PayPal 校验失败, 请稍后重试'));
        }
        return _labelIdentity(paypalAccountLabel(resp.data, credential.environment));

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
      case 'salesforce':
        final Map<String, String> bundle = parseCredentialBundle(
          def,
          key,
          <String>['instance_url', 'access_token'],
        );
        final String base =
            salesforceInstanceBase(def, bundle['instance_url']!);
        final Response<dynamic> resp = await client.get<dynamic>(
          '$base/services/oauth2/userinfo',
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer ${bundle['access_token']}',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          salesforceAccountLabel(resp.data),
          salesforceStableId(resp.data),
        );
      case 'hubspot':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.hubapi.com/account-info/v3/details',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        if (resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('HubSpot 拒绝了这个令牌, 请确认 private app 勾上了 account-info 读取权限'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          hubspotAccountLabel(resp.data),
          hubspotStableId(resp.data),
        );
      case 'vercel':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://api.vercel.com/v2/user',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          vercelAccountLabel(resp.data),
          vercelStableId(resp.data),
        );
      case 'sentry':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://sentry.io/api/0/organizations/',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          sentryAccountLabel(resp.data),
          sentryStableId(resp.data),
        );
      case 'gcp':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://cloudresourcemanager.googleapis.com/v1/projects',
          options: Options(
            headers: <String, String>{'Authorization': 'Bearer $key'},
          ),
        );
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          throw ThirdPartyConnectException(
            tr('Google Cloud 拒绝了这个令牌, 访问令牌可能已过期, 请重新获取后粘贴'),
          );
        }
        _throwForStatus(def, resp.statusCode);
        // 无可见项目: 令牌可能有效, 但没有服务器确认的身份可
        // 区分账号, 拒绝保存, 绝不合成共享的「无可见项目」条目。
        final Object? gcpData = resp.data;
        if (gcpData is Map &&
            gcpData['projects'] is List &&
            (gcpData['projects'] as List).isEmpty) {
          throw ThirdPartyConnectException(
            tr('Google Cloud 令牌没有可见项目, 无法区分账号, 本次没有保存; 请换一个能看到项目的令牌'),
          );
        }
        return _requireStableIdentity(
          def,
          gcpAccountLabel(resp.data),
          gcpStableId(resp.data),
        );
      case 'aws':
        final Map<String, String> bundle = parseCredentialBundle(
          def,
          key,
          <String>['access_key_id', 'secret_access_key'],
        );
        final String region =
            (bundle['region'] ?? '').isEmpty ? 'us-east-1' : bundle['region']!;
        if (!RegExp(r'^[a-z]{2}(-gov)?-[a-z]+-\d$').hasMatch(region)) {
          throw ThirdPartyConnectException(
            tr('AWS region 格式不对, 如 us-east-1'),
          );
        }
        final String host = awsStsHost(region);
        const String body = 'Action=GetCallerIdentity&Version=2011-06-15';
        final DateTime nowUtc = DateTime.now().toUtc();
        final String? sessionToken = bundle['session_token'];
        final Response<dynamic> resp = await client.post<dynamic>(
          'https://$host/',
          data: body,
          options: Options(
            headers: <String, String>{
              'Content-Type': 'application/x-www-form-urlencoded',
              'X-Amz-Date': _awsAmzDate(nowUtc),
              if (sessionToken != null && sessionToken.isNotEmpty)
                'X-Amz-Security-Token': sessionToken,
              'Authorization': awsSigV4Authorization(
                accessKeyId: bundle['access_key_id']!,
                secretAccessKey: bundle['secret_access_key']!,
                sessionToken: sessionToken,
                region: region,
                host: host,
                body: body,
                nowUtc: nowUtc,
              ),
            },
            responseType: ResponseType.plain,
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          awsAccountLabel(resp.data),
          awsStableId(resp.data),
        );
      case 'azure':
        final Map<String, String> bundle = parseCredentialBundle(
          def,
          key,
          <String>[
            'tenant_id',
            'client_id',
            'client_secret',
            'subscription_id',
          ],
        );
        final String tenant = bundle['tenant_id']!;
        final Response<dynamic> tokenResp = await client.post<dynamic>(
          azureTokenUrl(tenant),
          data: <String, String>{
            'grant_type': 'client_credentials',
            'client_id': bundle['client_id']!,
            'client_secret': bundle['client_secret']!,
            'scope': 'https://management.azure.com/.default',
          },
          options: Options(
            contentType: Headers.formUrlEncodedContentType,
          ),
        );
        _throwForStatus(def, tokenResp.statusCode);
        final Object? tokenData = tokenResp.data;
        final Object? accessToken =
            tokenData is Map ? tokenData['access_token'] : null;
        if (accessToken is! String ||
            accessToken.isEmpty ||
            hasBadCredentialChars(accessToken)) {
          throw ThirdPartyConnectException(
            tr('Azure 没有返回访问令牌, 请确认服务主体配置'),
          );
        }
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://management.azure.com/subscriptions/'
          '${Uri.encodeComponent(bundle['subscription_id']!)}'
          '?api-version=2022-12-01',
          options: Options(
            headers: <String, String>{
              'Authorization': 'Bearer $accessToken',
            },
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return _requireStableIdentity(
          def,
          azureAccountLabel(resp.data),
          azureStableId(
            resp.data,
            bundleTenantId: bundle['tenant_id'],
            bundleSubscriptionId: bundle['subscription_id'],
          ),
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
      throw ThirdPartyConnectException(tr('请先填工具名称'));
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
      throw ThirdPartyConnectException(tr('这个自定义工具不存在了'));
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
