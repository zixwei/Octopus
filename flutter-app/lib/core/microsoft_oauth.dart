import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart' show AssetBundle, rootBundle;

import 'google_oauth.dart'
    show
        BrowserLauncher,
        GoogleSignInError,
        GoogleSignInException,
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

/// Octopus 本体微软登录申请的权限: 只拿身份 (名字/邮箱/头像),
/// 不申请 Mail.Read, 不拿 refresh_token (登录态靠本地身份记录)。
const String microsoftLoginScope = 'openid profile email User.Read';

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

/// 微软登录拿到的账号身份。id 只在内存里用来算哈希, 不发给 Hub 原文。
class MicrosoftAccount {
  const MicrosoftAccount({
    required this.id,
    this.email,
    this.displayName = '',
    this.avatarBytes,
  });

  /// Microsoft 账号稳定 ID (id_token oid, 缺失时 Graph id)。
  final String id;
  final String? email;
  final String displayName;

  /// Graph 头像字节 (尽力而为, 没有为 null, 回退首字母)。
  final Uint8List? avatarBytes;
}

/// 登录状态机只依赖这个接口; 测试里换成假实现, 不连 Microsoft。
abstract class MicrosoftSignInFlow {
  @override
  Future<bool> isConfigured();

  Future<MicrosoftAccount> signInAccount();

  void cancel();
}

/// 解析 id_token 的 oid/sub/name/preferred_username (不验签名:
/// 与 Google 登录同理, id_token 是本进程直接从 Microsoft token
/// 端点经 TLS 拿到的)。解析不出稳定 ID 返回 null。
MicrosoftAccount? microsoftAccountFromIdToken(String idToken) {
  final List<String> parts = idToken.split('.');
  if (parts.length != 3) return null;
  try {
    final dynamic decoded =
        jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(parts[1]))));
    if (decoded is! Map) return null;
    String? text(String k) {
      final dynamic v = decoded[k];
      return v is String && v.trim().isNotEmpty ? v.trim() : null;
    }

    final String? id = text('oid') ?? text('sub');
    if (id == null) return null;
    return MicrosoftAccount(
      id: id,
      email: text('email') ?? text('preferred_username'),
      displayName: text('name') ?? '',
    );
  } on FormatException {
    return null;
  }
}

class MicrosoftSignIn implements MicrosoftSignInFlow {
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

  @override
  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  @override
  void cancel() => unawaited(_receiver?.close());

  /// 打开系统浏览器登录, 返回令牌包 (含邮箱)。多账号靠
  /// prompt=select_account 每次选账号, 调用方按邮箱分条目保存。
  Future<MicrosoftTokens> signIn() async {
    final Map<String, dynamic> tokens = await _authorize(microsoftScope);
    final String accessToken =
        microsoftTokensFromResponse(tokens, now: _clock()).accessToken;
    final String? email = await _fetchEmail(accessToken);
    return microsoftTokensFromResponse(tokens, email: email, now: _clock());
  }

  /// Octopus 本体微软登录: 只申请身份权限, token 用完即丢不保存,
  /// 只带回账号 ID/邮箱/名字/头像。
  @override
  Future<MicrosoftAccount> signInAccount() async {
    final Map<String, dynamic> tokens = await _authorize(microsoftLoginScope);
    final String accessToken =
        microsoftTokensFromResponse(tokens, now: _clock()).accessToken;
    MicrosoftAccount? account;
    final dynamic idToken = tokens['id_token'];
    if (idToken is String && idToken.isNotEmpty) {
      account = microsoftAccountFromIdToken(idToken);
    }
    final Map<String, dynamic>? me = await _fetchMe(accessToken);
    final String? graphId =
        me?['id'] is String && (me!['id'] as String).isNotEmpty
            ? me['id'] as String
            : null;
    final String? id = account?.id ?? graphId;
    if (id == null) {
      throw const MicrosoftSignInException(
          'Microsoft 没有返回账号身份信息, 请重试');
    }
    final String displayName = (me?['displayName'] is String &&
            (me!['displayName'] as String).trim().isNotEmpty)
        ? (me['displayName'] as String).trim()
        : (account?.displayName ?? '');
    final Uint8List? avatar = await _fetchPhoto(accessToken);
    return MicrosoftAccount(
      id: id,
      email: microsoftAccountLabel(me) ?? account?.email,
      displayName: displayName,
      avatarBytes: avatar,
    );
  }

  Future<Map<String, dynamic>> _authorize(String scope) async {
    if (_receiver != null) {
      throw const MicrosoftSignInException('登录进行中');
    }
    final MicrosoftOAuthConfig config = await _loadConfig();
    if (!config.isConfigured) {
      throw MicrosoftSignInException(scope == microsoftScope
          ? 'Outlook 一键登录尚未配置 (缺 Microsoft 应用 client_id), '
              '请先粘贴令牌连接'
          : '微软登录尚未配置 (缺 Microsoft 应用 client_id), 可先本地使用');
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
        scope: scope,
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
      } on GoogleSignInException catch (e) {
        // LoopbackReceiver 的取消/回调错误文案写的是 Google, 在这里
        // 换成 Microsoft 文案, 不把 Google 字样露给微软登录用户。
        if (e.error == GoogleSignInError.cancelled) {
          throw const MicrosoftSignInException('已取消 Microsoft 登录');
        }
        throw const MicrosoftSignInException('本机登录回调出错, 请重试');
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
      return await _postToken(<String, String>{
        'client_id': config.clientId,
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': receiver.redirectUri,
        'code_verifier': verifier,
        'scope': scope,
      });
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

  Future<String?> _fetchEmail(String accessToken) async =>
      microsoftAccountLabel(await _fetchMe(accessToken));

  Future<Map<String, dynamic>?> _fetchMe(String accessToken) async {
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
      if (response.statusCode != 200 || response.data is! Map) return null;
      return Map<String, dynamic>.from(response.data as Map);
    } on DioException {
      return null;
    }
  }

  /// Graph 头像: 没设头像时 404, 尽力而为返回 null 回退首字母。
  Future<Uint8List?> _fetchPhoto(String accessToken) async {
    try {
      final Response<List<int>> response = await _dio.get<List<int>>(
        '$microsoftGraphMeUrl/photo/\$value',
        options: Options(
          headers: <String, String>{'Authorization': 'Bearer $accessToken'},
          responseType: ResponseType.bytes,
          sendTimeout: const Duration(seconds: 10),
          receiveTimeout: const Duration(seconds: 10),
          validateStatus: (int? status) => status == 200,
        ),
      );
      final List<int>? data = response.data;
      if (data == null || data.isEmpty || data.length > 512 * 1024) {
        return null;
      }
      return Uint8List.fromList(data);
    } catch (_) {
      return null;
    }
  }
}
