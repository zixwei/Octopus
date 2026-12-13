import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart' show AssetBundle, rootBundle;

import 'google_oauth.dart'
    show
        BrowserLauncher,
        LoopbackReceiver,
        codeChallengeS256,
        generateCodeVerifier,
        launchSystemBrowser,
        randomUrlToken;

/// Outlook 邮箱连接 (Microsoft 身份平台, 桌面公共客户端):
/// 系统浏览器打开 Microsoft 授权页 -> 本机 loopback 收授权码 ->
/// PKCE (S256) 换 token (公共客户端无 client_secret) -> 令牌包只存
/// 本机安全存储, 绝不发给 Hub。
///
/// 申请权限只读起步: openid profile email offline_access User.Read
/// Mail.Read。offline_access 拿 refresh_token 续期, 不用反复登录。
///
/// client_id 从 assets/oauth_config.json 的 microsoft 段读 (仓库里只
/// 放占位符, CI 打包时从仓库 Secrets 注入)。未配置时一键登录不可用,
/// 页面保留粘贴 Microsoft Graph 访问令牌的备路, 并如实说明。

const String microsoftScope =
    'openid profile email offline_access User.Read Mail.Read';

const String microsoftAuthorizeUrl =
    'https://login.microsoftonline.com/common/oauth2/v2.0/authorize';
const String microsoftTokenUrl =
    'https://login.microsoftonline.com/common/oauth2/v2.0/token';
const String microsoftGraphMeUrl = 'https://graph.microsoft.com/v1.0/me';

class MicrosoftSignInException implements Exception {
  const MicrosoftSignInException(this.message);

  /// 面向用户的中文文案, 不含令牌与响应原文。
  final String message;

  @override
  String toString() => message;
}

class MicrosoftOAuthConfig {
  const MicrosoftOAuthConfig({required this.clientId});

  static const String assetPath = 'assets/oauth_config.json';
  static const MicrosoftOAuthConfig empty = MicrosoftOAuthConfig(clientId: '');

  final String clientId;

  bool get isConfigured =>
      clientId.trim().isNotEmpty && !clientId.contains('REPLACE_WITH');

  factory MicrosoftOAuthConfig.fromJsonString(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map) return empty;
      final dynamic section = decoded['microsoft'];
      if (section is! Map) return empty;
      final dynamic id = section['client_id'];
      return MicrosoftOAuthConfig(
        clientId: id is String ? id.trim() : '',
      );
    } on FormatException {
      return empty;
    }
  }

  static Future<MicrosoftOAuthConfig> loadFromAssets(
      {AssetBundle? bundle}) async {
    try {
      final String raw = await (bundle ?? rootBundle).loadString(assetPath);
      return MicrosoftOAuthConfig.fromJsonString(raw);
    } catch (_) {
      return empty;
    }
  }
}

/// Microsoft 授权页 URL: prompt=select_account 让多账号用户每次选
/// 连哪个 Microsoft 账号。
Uri buildMicrosoftAuthorizationUrl({
  required String clientId,
  required String redirectUri,
  required String codeChallenge,
  required String state,
  String scope = microsoftScope,
}) {
  return Uri.parse(microsoftAuthorizeUrl).replace(
    queryParameters: <String, String>{
      'client_id': clientId,
      'response_type': 'code',
      'redirect_uri': redirectUri,
      'response_mode': 'query',
      'scope': scope,
      'code_challenge': codeChallenge,
      'code_challenge_method': 'S256',
      'state': state,
      'prompt': 'select_account',
    },
  );
}

/// Outlook 登录拿到的一包令牌。序列化后存进连接器账号密钥位。
class MicrosoftTokens {
  const MicrosoftTokens({
    required this.accessToken,
    this.refreshToken,
    this.expiresAt,
    this.scope = '',
    this.email,
  });

  final String accessToken;
  final String? refreshToken;
  final DateTime? expiresAt;
  final String scope;
  final String? email;

  bool get expired => expiresAt != null && DateTime.now().isAfter(expiresAt!);

  String toJsonString() => jsonEncode(<String, Object?>{
        'kind': 'microsoft_oauth',
        'access_token': accessToken,
        if (refreshToken != null) 'refresh_token': refreshToken,
        if (expiresAt != null) 'expires_at': expiresAt!.toIso8601String(),
        'scope': scope,
        if (email != null) 'email': email,
      });

  static MicrosoftTokens? tryParse(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['kind'] != 'microsoft_oauth') {
        return null;
      }
      final dynamic access = decoded['access_token'];
      if (access is! String || access.isEmpty) return null;
      String? text(String k) {
        final dynamic v = decoded[k];
        return v is String && v.isNotEmpty ? v : null;
      }

      return MicrosoftTokens(
        accessToken: access,
        refreshToken: text('refresh_token'),
        expiresAt: DateTime.tryParse(text('expires_at') ?? ''),
        scope: text('scope') ?? '',
        email: text('email'),
      );
    } on FormatException {
      return null;
    }
  }
}

/// 从 token 端点响应组装令牌包; 缺 access_token 抛中文错误。
MicrosoftTokens microsoftTokensFromResponse(
  Map<String, dynamic> tokens, {
  String? email,
  DateTime? now,
  String? fallbackRefreshToken,
}) {
  final dynamic access = tokens['access_token'];
  if (access is! String || access.isEmpty) {
    throw const MicrosoftSignInException('Microsoft 没有返回访问令牌, 请重试');
  }
  final dynamic expiresIn = tokens['expires_in'];
  final dynamic refresh = tokens['refresh_token'];
  final dynamic scope = tokens['scope'];
  return MicrosoftTokens(
    accessToken: access,
    refreshToken: refresh is String && refresh.isNotEmpty
        ? refresh
        : fallbackRefreshToken,
    expiresAt: expiresIn is num
        ? (now ?? DateTime.now()).add(Duration(seconds: expiresIn.toInt()))
        : null,
    scope: scope is String ? scope : '',
    email: email,
  );
}

/// Graph /me 响应 -> 邮箱 (mail 优先, 个人账号 mail 可能为空用
/// userPrincipalName)。
String? microsoftAccountLabel(Object? data) {
  if (data is Map) {
    for (final String field in <String>['mail', 'userPrincipalName']) {
      final Object? value = data[field];
      if (value is String && value.trim().isNotEmpty) return value.trim();
    }
  }
  return null;
}

class MicrosoftSignIn {
  MicrosoftSignIn({
    Future<MicrosoftOAuthConfig> Function()? loadConfig,
    BrowserLauncher? launchBrowser,
    Dio? dio,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
    DateTime Function()? clock,
  })  : _loadConfig = loadConfig ?? MicrosoftOAuthConfig.loadFromAssets,
        _launchBrowser = launchBrowser ?? launchSystemBrowser,
        _dio = dio ?? Dio(),
        _timeout = timeout,
        _random = random,
        _clock = clock ?? DateTime.now;

  final Future<MicrosoftOAuthConfig> Function() _loadConfig;
  final BrowserLauncher _launchBrowser;
  final Dio _dio;
  final Duration _timeout;
  final Random? _random;
  final DateTime Function() _clock;

  LoopbackReceiver? _receiver;

  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  void cancel() => unawaited(_receiver?.close());

  /// 打开系统浏览器登录, 返回令牌包 (含邮箱)。多账号靠
  /// prompt=select_account 每次选账号, 调用方按邮箱分条目保存。
  Future<MicrosoftTokens> signIn() async {
    if (_receiver != null) {
      throw const MicrosoftSignInException('登录进行中');
    }
    final MicrosoftOAuthConfig config = await _loadConfig();
    if (!config.isConfigured) {
      throw const MicrosoftSignInException(
          'Outlook 一键登录尚未配置 (缺 Microsoft 应用 client_id), '
          '请先粘贴令牌连接');
    }
    final String verifier = generateCodeVerifier(_random);
    final String state = randomUrlToken(_random);
    final LoopbackReceiver receiver =
        await LoopbackReceiver.start(redirectHost: 'localhost');
    _receiver = receiver;
    try {
      final Future<Map<String, String>> callback =
          receiver.waitForCallback(expectedState: state);
      final Uri url = buildMicrosoftAuthorizationUrl(
        clientId: config.clientId,
        redirectUri: receiver.redirectUri,
        codeChallenge: codeChallengeS256(verifier),
        state: state,
      );
      try {
        await _launchBrowser(url);
      } catch (_) {
        callback.ignore();
        throw const MicrosoftSignInException('无法打开系统浏览器, 请检查默认浏览器设置');
      }
      final Map<String, String> params;
      try {
        params = await callback.timeout(_timeout);
      } on TimeoutException {
        throw const MicrosoftSignInException('等待 Microsoft 登录超时, 请重试');
      }
      final String? error = params['error'];
      if (error != null) {
        if (error == 'access_denied') {
          throw const MicrosoftSignInException('已取消 Microsoft 登录');
        }
        throw MicrosoftSignInException('Microsoft 登录未完成 ($error)');
      }
      final String code = params['code'] ?? '';
      if (code.isEmpty) {
        throw const MicrosoftSignInException('Microsoft 没有返回授权码, 请重试');
      }
      final Map<String, dynamic> tokens = await _postToken(<String, String>{
        'client_id': config.clientId,
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': receiver.redirectUri,
        'code_verifier': verifier,
        'scope': microsoftScope,
      });
      final String accessToken =
          microsoftTokensFromResponse(tokens, now: _clock()).accessToken;
      final String? email = await _fetchEmail(accessToken);
      return microsoftTokensFromResponse(tokens, email: email, now: _clock());
    } finally {
      _receiver = null;
      await receiver.close();
    }
  }

  /// access_token 过期后用 refresh_token 续期。
  Future<MicrosoftTokens> refresh(MicrosoftTokens current) async {
    final String? refreshToken = current.refreshToken;
    if (refreshToken == null || refreshToken.isEmpty) {
      throw const MicrosoftSignInException(
          '这个 Outlook 账号的令牌已过期, 请重新用 Microsoft 登录连接');
    }
    final MicrosoftOAuthConfig config = await _loadConfig();
    final Map<String, dynamic> tokens = await _postToken(<String, String>{
      'client_id': config.clientId,
      'grant_type': 'refresh_token',
      'refresh_token': refreshToken,
      'scope': microsoftScope,
    });
    return microsoftTokensFromResponse(
      tokens,
      email: current.email,
      now: _clock(),
      fallbackRefreshToken: refreshToken,
    );
  }

  Future<Map<String, dynamic>> _postToken(Map<String, String> data) async {
    final Response<dynamic> response;
    try {
      response = await _dio.post<dynamic>(
        microsoftTokenUrl,
        data: data,
        options: Options(
          contentType: Headers.formUrlEncodedContentType,
          responseType: ResponseType.json,
          sendTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 15),
          validateStatus: (int? status) => status != null && status < 500,
        ),
      );
    } on DioException {
      throw const MicrosoftSignInException('无法连接 Microsoft, 请检查网络后重试');
    }
    if (response.statusCode != 200 || response.data is! Map) {
      throw const MicrosoftSignInException('Microsoft 令牌换取失败, 请重试');
    }
    return Map<String, dynamic>.from(response.data as Map);
  }

  Future<String?> _fetchEmail(String accessToken) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        microsoftGraphMeUrl,
        options: Options(
          headers: <String, String>{'Authorization': 'Bearer $accessToken'},
          sendTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 15),
          validateStatus: (int? status) => status != null,
        ),
      );
      if (response.statusCode != 200) return null;
      return microsoftAccountLabel(response.data);
    } on DioException {
      return null;
    }
  }
}
