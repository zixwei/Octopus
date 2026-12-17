import 'dart:convert';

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
/// - 模型 API (OpenAI/Anthropic/Grok/Perplexity) 只是模型凭据,
///   不是 agent 本体连接, 不带历史会话/任务; Gemini 同口径且旧定义
///   只留清理, 不进目录。社交平台无官方自带密钥直连路的
///   (X/Instagram/TikTok/LinkedIn/Reddit) 只占位标注官方 OAuth
///   即将支持, 不收账号密码、不碰非官方令牌; YouTube 复用 Google
///   官方 OAuth 只读登录。无合规官方 logo 资产的新条目不放 logo。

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

  /// 校验返回的 label 是否账号身份 (登录名/邮箱/工作区名)。模型 API
  /// 的 label 只是「可用模型 N 个」展示文案, 不是身份, 去重不得用它。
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
    this.connectedAt,
    this.baseUrl,
    this.identities = const <String>[],
  });

  /// 本机生成的账号条目 id (只用于区分条目与存密钥, 不是对方账号 id)。
  final String accountId;

  /// 校验时对方返回的账号标识 (GitHub 登录名 / 工作区名 / 邮箱等),
  /// 只用于展示"连的是谁", 不是密钥。
  final String? accountLabel;
  final DateTime? connectedAt;
  final String? baseUrl;

  /// 稳定账号身份 (带命名空间, 如 youtube-channel:UC... /
  /// email:a@example.com), 只用于去重合并, 不展示。label 只是
  /// 展示文案 (频道名可重名可改名), 不得拿它当身份。
  final List<String> identities;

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

/// 校验一次的结果: label 只作展示, identities 是稳定账号身份
/// (可为空 = 身份定不了, 去重不得靠 label 猜)。
class ThirdPartyVerifiedAccount {
  const ThirdPartyVerifiedAccount({
    this.label,
    this.identities = const <String>[],
  });

  final String? label;
  final List<String> identities;
}

/// 拿密钥向对方验一次, 返回展示标识与稳定身份; 失败抛
/// [ThirdPartyConnectException]。
typedef ThirdPartyVerifier = Future<ThirdPartyVerifiedAccount?> Function(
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

                final Object? rawIdentities = m['identities'];
                final List<String> identities = rawIdentities is List
                    ? rawIdentities
                          .whereType<String>()
                          .map((String e) => e.trim())
                          .where((String e) => e.isNotEmpty)
                          .toList()
                    : <String>[];
                final String? label = text('label');
                return ThirdPartyAccount(
                  accountId: text('id') ?? '',
                  accountLabel: label,
                  connectedAt: DateTime.tryParse(text('at') ?? ''),
                  baseUrl: text('baseUrl'),
                  identities: _withDerivedIdentity(def, label, identities),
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
    final String? legacyLabel = await _secrets.read(_labelKey(def.id));
    return <ThirdPartyAccount>[
      ThirdPartyAccount(
        accountId: 'legacy',
        accountLabel: legacyLabel,
        connectedAt: DateTime.tryParse(at ?? ''),
        baseUrl: await _secrets.read(_urlKey(def.id)),
        identities: _withDerivedIdentity(
          def,
          legacyLabel,
          const <String>[],
        ),
      ),
    ];
  }

  /// 旧条目无 identities 时的身份回填派生: YouTube 旧一键条目
  /// label 是邮箱 (当时即身份), 派生 email 身份供下次校验合并
  /// 回填频道 id; 旧粘贴条目 label 是频道名, 非身份, 不派生
  /// (宁重复勿误覆盖)。
  static List<String> _withDerivedIdentity(
    ThirdPartyConnectorDef def,
    String? label,
    List<String> identities,
  ) {
    if (identities.isNotEmpty || def.id != 'youtube') return identities;
    final String clean = (label ?? '').trim().toLowerCase();
    if (RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(clean)) {
      return <String>['email:$clean'];
    }
    return identities;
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
                if (a.connectedAt != null)
                  'at': a.connectedAt!.toIso8601String(),
                if (a.baseUrl != null) 'baseUrl': a.baseUrl,
                if (a.identities.isNotEmpty) 'identities': a.identities,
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
    final List<ThirdPartyAccount> accounts =
        def.canConnect ? await _readAccounts(def) : <ThirdPartyAccount>[];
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
    final String key = rawKey.trim();
    if (key.isEmpty) {
      throw ThirdPartyConnectException(tr('请先粘贴密钥'));
    }
    final ThirdPartyVerifiedAccount? verified = await _verifier(def, key);
    return _saveAccount(
      def,
      key,
      label: verified?.label,
      identities: verified?.identities ?? const <String>[],
    );
  }

  /// 已在别处完成校验的连接直接落盘 (如 Google 一键登录拿到的令牌包:
  /// secretValue 是令牌包 JSON, label 是邮箱)。多账号规则与 connect
  /// 相同: 同标识重连只更新自己的条目, 新账号新增条目。
  Future<ThirdPartyConnection> connectVerified(
    ThirdPartyConnectorDef def,
    String secretValue, {
    required String? label,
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
      identities: identities,
    );
  }

  /// Google 一键登录落盘: YouTube 必须先断言 granted scope 含
  /// youtube.readonly, 再用 access token 走 channels?mine=true
  /// 官方校验, 验通才落盘; 失败抛错零落盘。Workspace/Gmail 沿用
  /// 既有行为 (令牌交换时已验身份)。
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
      final ThirdPartyVerifiedAccount? channel =
          await _verifier(def, accessToken.trim());
      if (cleanLabel == null || cleanLabel.trim().isEmpty) {
        cleanLabel = channel?.label;
      }
      // 身份认频道 id + 邮箱 (任一相交即同账号, 跨粘贴/一键
      // 两路可合并); 两者都定不了时 identities 为空, 新增不覆盖。
      identities = <String>[
        ...?channel?.identities,
        if (label != null && label.trim().isNotEmpty)
          'email:${label.trim().toLowerCase()}',
      ];
    }
    return _saveAccount(
      def,
      secretValue.trim(),
      label: cleanLabel,
      identities: identities,
    );
  }

  Future<ThirdPartyConnection> _saveAccount(
    ThirdPartyConnectorDef def,
    String key, {
    required String? label,
    List<String> identities = const <String>[],
  }) async {
    final String? cleanLabel = label == null || label.trim().isEmpty
        ? null
        : label.trim();
    final List<String> cleanIdentities = identities
        .map((String e) => e.trim())
        .where((String e) => e.isNotEmpty)
        .toSet()
        .toList();
    final DateTime now = DateTime.now();
    final List<ThirdPartyAccount> accounts = await _readAccounts(def);
    // 去重认三件事, label 只在它本身是身份时才算 (模型 API 的
    // 「可用模型 N 个」、YouTube 频道名都不是身份):
    // 1) 稳定身份相交 (频道 id / 邮箱); 2) 同一把密钥;
    // 3) labelIsIdentity 的 label 相同。
    // 命中的全部条目合并为一条 (顺手清同密钥/跨路重复), 其余
    // 条目与密钥槽删除; 身份定不了且无命中时新增, 不覆盖别人。
    final Set<int> identityHits = <int>{};
    final Set<int> keyHits = <int>{};
    final Set<int> labelHits = <int>{};
    for (int i = 0; i < accounts.length; i++) {
      if (cleanIdentities.isNotEmpty &&
          accounts[i].identities.any(cleanIdentities.contains)) {
        identityHits.add(i);
      }
      if (def.labelIsIdentity &&
          cleanLabel != null &&
          accounts[i].accountLabel == cleanLabel) {
        labelHits.add(i);
      }
      if (key.isNotEmpty) {
        // legacy 扫描镜像 readKey 解析序: per-account 槽优先,
        // 旧单账号槽兜底 (迁移后旧槽已清, 只读旧槽会漏判重复)。
        String? stored;
        if (accounts[i].accountId == 'legacy') {
          stored = await _secrets.read(_accountKeyKey(def.id, 'legacy'));
          stored ??= await _secrets.read(_keyKey(def.id));
        } else {
          stored = await _secrets.read(
            _accountKeyKey(def.id, accounts[i].accountId),
          );
        }
        if (stored != null && stored.trim() == key) {
          keyHits.add(i);
        }
      }
    }
    final Set<int> hits = <int>{...identityHits, ...keyHits, ...labelHits};
    // 幸存者优先身份命中, 其次同密钥, 再 label; 同级取靠前条目。
    int survivor = -1;
    for (final Set<int> tier in <Set<int>>[identityHits, keyHits, labelHits]) {
      if (tier.isNotEmpty) {
        survivor = tier.reduce((int a, int b) => a < b ? a : b);
        break;
      }
    }
    final String accountId = survivor >= 0
        ? accounts[survivor].accountId
        : 'acct-${now.microsecondsSinceEpoch.toRadixString(36)}';
    // 合并身份并集: 旧条目无身份时这次校验回填, 不丢已有身份。
    final List<String> mergedIdentities = <String>{
      if (survivor >= 0) ...accounts[survivor].identities,
      for (final int i in hits) ...accounts[i].identities,
      ...cleanIdentities,
    }.toList();
    final ThirdPartyAccount account = ThirdPartyAccount(
      accountId: accountId,
      accountLabel: cleanLabel,
      connectedAt: now,
      baseUrl: survivor >= 0 ? accounts[survivor].baseUrl : null,
      identities: mergedIdentities,
    );
    final List<ThirdPartyAccount> kept = <ThirdPartyAccount>[];
    final List<String> removedIds = <String>[];
    for (int i = 0; i < accounts.length; i++) {
      if (i == survivor) {
        kept.add(account);
      } else if (hits.contains(i)) {
        removedIds.add(accounts[i].accountId);
      } else {
        kept.add(accounts[i]);
      }
    }
    if (survivor < 0) kept.add(account);
    for (final String removedId in removedIds) {
      await _secrets.delete(_accountKeyKey(def.id, removedId));
    }
    // 旧单账号密钥搬进它自己的账号键, 再清旧键; per-account 槽
    // 已有密钥时不拿旧槽覆盖 (与 readKey 优先序一致)。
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
    if (def == null) return null;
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
    final Object? team = data['team'];
    final Object? user = data['user'];
    final List<String> parts = <String>[
      if (team is String && team.trim().isNotEmpty) team.trim(),
      if (user is String && user.trim().isNotEmpty) user.trim(),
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

/// OpenAI 兼容 models 响应 (data 列表) -> 可用模型数标识。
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
/// 身份; 无频道/id 时身份为空 (连接本身仍以 HTTP 200 为准,
/// 去重时身份定不了就新增, 不拿频道名覆盖)。
ThirdPartyVerifiedAccount youtubeVerifiedAccount(Object? data) {
  String? channelId;
  if (data is Map && data['items'] is List) {
    final List<dynamic> items = data['items'] as List<dynamic>;
    if (items.isNotEmpty && items.first is Map) {
      final Object? id = (items.first as Map)['id'];
      if (id is String && id.trim().isNotEmpty) channelId = id.trim();
    }
  }
  return ThirdPartyVerifiedAccount(
    label: youtubeAccountLabel(data),
    identities: channelId == null
        ? const <String>[]
        : <String>['youtube-channel:$channelId'],
  );
}

/// 默认校验: 直连对方官方接口, 密钥只进 Authorization 头,
/// 不进 URL、不进日志。报错文案不带密钥与响应原文。
Future<ThirdPartyVerifiedAccount?> verifyThirdPartyKey(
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
        return ThirdPartyVerifiedAccount(
          label: githubAccountLabel(resp.data),
        );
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
        return ThirdPartyVerifiedAccount(
          label: crosswalkAccountLabel(resp.data),
        );
      case 'gemini':
        final Response<dynamic> resp = await client.get<dynamic>(
          'https://generativelanguage.googleapis.com/v1beta/models',
          options: Options(
            headers: <String, String>{'x-goog-api-key': key},
          ),
        );
        _throwForStatus(def, resp.statusCode);
        return ThirdPartyVerifiedAccount(
          label: geminiAccountLabel(resp.data),
        );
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
        return ThirdPartyVerifiedAccount(
          label: gmailAccountLabel(resp.data),
        );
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
        return ThirdPartyVerifiedAccount(
          label: notionAccountLabel(resp.data),
        );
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
        return ThirdPartyVerifiedAccount(
          label: slackAccountLabel(resp.data),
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
        return ThirdPartyVerifiedAccount(
          label: googleAccountLabel(resp.data),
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
            if (a.connectedAt != null) 'at': a.connectedAt!.toIso8601String(),
            if (a.identities.isNotEmpty) 'identities': a.identities,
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
        final Object? at = item['at'];
        final Object? rawIdentities = item['identities'];
        accounts.add(
          ThirdPartyAccount(
            accountId: aid,
            accountLabel: label is String && label.trim().isNotEmpty
                ? label.trim()
                : null,
            connectedAt: DateTime.tryParse(at is String ? at : ''),
            identities: rawIdentities is List
                ? rawIdentities
                      .whereType<String>()
                      .map((String e) => e.trim())
                      .where((String e) => e.isNotEmpty)
                      .toList()
                : const <String>[],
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
            accountLabel: accountLabel.trim().isEmpty
                ? null
                : accountLabel.trim(),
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
            accountLabel: accountLabel.trim().isEmpty
                ? null
                : accountLabel.trim(),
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
