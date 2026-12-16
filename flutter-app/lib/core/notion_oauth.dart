import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart' show AssetBundle, rootBundle;

import 'google_oauth.dart';
import 'l10n.dart';

/// Notion 连接器一键登录 (官方 OAuth, docs/notion-oauth.md):
/// 系统浏览器打开 Notion 授权页 -> 本机固定回调
/// http://localhost:53682/callback 收授权码 -> HTTP Basic
/// (client_id:client_secret) 向 api.notion.com/v1/oauth/token 换令牌
/// -> 令牌包只存本机安全存储, 绝不发给 Hub。
///
/// 与 Google 的区别: Notion 官方 OAuth 没有 PKCE, 回调地址必须与
/// 公开连接里登记的逐字一致 (不能用随机端口), 换令牌必须带
/// client_secret。所以需要先在 Notion 开发者后台建公开连接并把
/// client_id/secret 放进仓库 Secrets (CI 注入 oauth_config.json 的
/// notion 段); 未配置时一键登录不可用, 粘贴令牌备路照常。
/// client_secret 随安装包分发 (桌面应用无处藏), 这是 Notion 官方
/// 流程的既有取舍, 文档里如实标注, 不冒充机密。

/// 登记在 Notion 公开连接里的回调地址, 逐字一致, 改这里必须同步改后台。
const String notionRedirectUri = 'http://localhost:53682/callback';
const int notionCallbackPort = 53682;

class NotionOAuthConfig {
  const NotionOAuthConfig({required this.clientId, required this.clientSecret});

  static const NotionOAuthConfig empty =
      NotionOAuthConfig(clientId: '', clientSecret: '');

  final String clientId;
  final String clientSecret;

  bool get isConfigured => _isReal(clientId) && _isReal(clientSecret);

  static bool _isReal(String value) =>
      value.trim().isNotEmpty && !value.contains('REPLACE_WITH');

  factory NotionOAuthConfig.fromJsonString(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map) return empty;
      final dynamic notion = decoded['notion'];
      if (notion is! Map) return empty;
      final dynamic id = notion['client_id'];
      final dynamic secret = notion['client_secret'];
      return NotionOAuthConfig(
        clientId: id is String ? id.trim() : '',
        clientSecret: secret is String ? secret.trim() : '',
      );
    } on FormatException {
      return empty;
    }
  }

  static Future<NotionOAuthConfig> loadFromAssets({AssetBundle? bundle}) async {
    try {
      final String raw =
          await (bundle ?? rootBundle).loadString(GoogleOAuthConfig.assetPath);
      return NotionOAuthConfig.fromJsonString(raw);
    } catch (_) {
      return empty;
    }
  }
}

Uri buildNotionAuthorizationUrl({
  required String clientId,
  required String state,
  String redirectUri = notionRedirectUri,
}) {
  return Uri.https('api.notion.com', '/v1/oauth/authorize', <String, String>{
    'owner': 'user',
    'client_id': clientId,
    'redirect_uri': redirectUri,
    'response_type': 'code',
    'state': state,
  });
}

/// Notion 登录拿到的一包令牌。序列化后存进连接器账号密钥位。
/// 旧粘贴的 Internal Integration Secret 是裸令牌, 与本包并存兼容:
/// readKey 读到什么就用什么, 不强制迁移。
class NotionTokens {
  const NotionTokens({
    required this.accessToken,
    this.refreshToken,
    this.workspaceName,
    this.workspaceId,
    this.botId,
  });

  final String accessToken;
  final String? refreshToken;
  final String? workspaceName;
  final String? workspaceId;
  final String? botId;

  String toJsonString() => jsonEncode(<String, Object?>{
        'kind': 'notion_oauth',
        'access_token': accessToken,
        if (refreshToken != null) 'refresh_token': refreshToken,
        if (workspaceName != null) 'workspace_name': workspaceName,
        if (workspaceId != null) 'workspace_id': workspaceId,
        if (botId != null) 'bot_id': botId,
      });

  static NotionTokens? tryParse(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['kind'] != 'notion_oauth') return null;
      final dynamic access = decoded['access_token'];
      if (access is! String || access.isEmpty) return null;
      String? text(String k) {
        final dynamic v = decoded[k];
        return v is String && v.isNotEmpty ? v : null;
      }

      return NotionTokens(
        accessToken: access,
        refreshToken: text('refresh_token'),
        workspaceName: text('workspace_name'),
        workspaceId: text('workspace_id'),
        botId: text('bot_id'),
      );
    } on FormatException {
      return null;
    }
  }
}

NotionTokens notionTokensFromResponse(Map<String, dynamic> data) {
  final dynamic access = data['access_token'];
  if (access is! String || access.isEmpty) {
    throw GoogleSignInException(
        GoogleSignInError.tokenExchangeFailed, tr('Notion 没有返回访问令牌, 请重试'));
  }
  String? text(String k) {
    final dynamic v = data[k];
    return v is String && v.isNotEmpty ? v : null;
  }

  return NotionTokens(
    accessToken: access,
    refreshToken: text('refresh_token'),
    workspaceName: text('workspace_name'),
    workspaceId: text('workspace_id'),
    botId: text('bot_id'),
  );
}

class NotionSignIn {
  NotionSignIn({
    Future<NotionOAuthConfig> Function()? loadConfig,
    BrowserLauncher? launchBrowser,
    Dio? dio,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
  })  : _loadConfig = loadConfig ?? NotionOAuthConfig.loadFromAssets,
        _launchBrowser = launchBrowser ?? launchSystemBrowser,
        _dio = dio ?? Dio(),
        _timeout = timeout,
        _random = random;

  static const String tokenEndpoint = 'https://api.notion.com/v1/oauth/token';

  final Future<NotionOAuthConfig> Function() _loadConfig;
  final BrowserLauncher _launchBrowser;
  final Dio _dio;
  final Duration _timeout;
  final Random? _random;

  LoopbackReceiver? _receiver;

  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  void cancel() => unawaited(_receiver?.close());

  /// 打开系统浏览器登录 Notion 并选工作区/页面, 返回令牌包。
  /// 多账号: 每次授权选一个工作区, 调用方按工作区名分条目保存,
  /// 再连第二个工作区不会覆盖第一个。
  Future<NotionTokens> signIn() async {
    if (_receiver != null) {
      throw GoogleSignInException(GoogleSignInError.inProgress, tr('登录进行中'));
    }
    final NotionOAuthConfig config = await _loadConfig();
    if (!config.isConfigured) {
      throw GoogleSignInException(GoogleSignInError.notConfigured,
          tr('Notion 一键登录尚未配置 (需先建公开连接, 见 docs/notion-oauth.md), 请先粘贴令牌连接'));
    }
    final String state = randomUrlToken(_random);
    final LoopbackReceiver receiver;
    try {
      receiver = await LoopbackReceiver.start(
          port: notionCallbackPort, host: 'localhost', providerName: 'Notion');
    } catch (_) {
      throw GoogleSignInException(GoogleSignInError.authFailed,
          trf('本机回调端口 {0} 被占用, 请关掉占用它的程序后重试', <Object?>[notionCallbackPort]));
    }
    _receiver = receiver;
    try {
      final Future<Map<String, String>> callback =
          receiver.waitForCallback(expectedState: state);
      final Uri url =
          buildNotionAuthorizationUrl(clientId: config.clientId, state: state);
      try {
        await _launchBrowser(url);
      } catch (_) {
        callback.ignore();
        throw GoogleSignInException(
            GoogleSignInError.browserFailed, tr('无法打开系统浏览器, 请检查默认浏览器设置'));
      }
      final Map<String, String> params;
      try {
        params = await callback.timeout(_timeout);
      } on TimeoutException {
        throw GoogleSignInException(
            GoogleSignInError.timeout, tr('等待 Notion 登录超时, 请重试'));
      }
      final String? error = params['error'];
      if (error != null) {
        if (error == 'access_denied') {
          throw GoogleSignInException(
              GoogleSignInError.cancelled, tr('已取消 Notion 登录'));
        }
        throw GoogleSignInException(
            GoogleSignInError.authFailed, trf('Notion 登录未完成 ({0})', <Object?>[error]));
      }
      final String code = params['code'] ?? '';
      if (code.isEmpty) {
        throw GoogleSignInException(
            GoogleSignInError.authFailed, tr('Notion 没有返回授权码, 请重试'));
      }
      return await _exchange(config, <String, String>{
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': notionRedirectUri,
      });
    } finally {
      _receiver = null;
      await receiver.close();
    }
  }

  /// access_token 失效后用 refresh_token 续期 (Notion 返回了才有)。
  Future<NotionTokens> refresh(NotionTokens current) async {
    final String? refreshToken = current.refreshToken;
    if (refreshToken == null || refreshToken.isEmpty) {
      throw GoogleSignInException(GoogleSignInError.tokenExchangeFailed,
          tr('这个 Notion 工作区的令牌已失效, 请重新用 Notion 登录连接'));
    }
    final NotionOAuthConfig config = await _loadConfig();
    final NotionTokens next = await _exchange(config, <String, String>{
      'grant_type': 'refresh_token',
      'refresh_token': refreshToken,
    });
    return NotionTokens(
      accessToken: next.accessToken,
      refreshToken: next.refreshToken ?? refreshToken,
      workspaceName: next.workspaceName ?? current.workspaceName,
      workspaceId: next.workspaceId ?? current.workspaceId,
      botId: next.botId ?? current.botId,
    );
  }

  Future<NotionTokens> _exchange(
      NotionOAuthConfig config, Map<String, String> body) async {
    final Response<dynamic> response;
    try {
      response = await _dio.post<dynamic>(
        tokenEndpoint,
        data: body,
        options: Options(
          contentType: Headers.jsonContentType,
          responseType: ResponseType.json,
          headers: <String, String>{
            'Authorization':
                'Basic ${base64Encode(utf8.encode('${config.clientId}:${config.clientSecret}'))}',
            'Notion-Version': '2022-06-28',
          },
          sendTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 15),
          validateStatus: (int? status) => status != null && status < 500,
        ),
      );
    } on DioException {
      throw GoogleSignInException(
          GoogleSignInError.network, tr('无法连接 Notion, 请检查网络后重试'));
    }
    if (response.statusCode != 200 || response.data is! Map) {
      throw GoogleSignInException(GoogleSignInError.tokenExchangeFailed,
          trf('Notion 拒绝了本次登录 (HTTP {0}), 请重试', <Object?>[response.statusCode]));
    }
    return notionTokensFromResponse(
        Map<String, dynamic>.from(response.data as Map));
  }
}
