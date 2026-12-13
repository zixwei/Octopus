import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart' show AssetBundle, rootBundle;

import 'google_oauth.dart';

/// 微软登录 + Outlook 连接器 (Windows 桌面, docs/microsoft-login.md):
/// 与 Google 登录同形态: 系统浏览器打开 Microsoft identity platform
/// 授权页 (common = 个人账号 + 工作/学校账号) -> 本机 loopback
/// (http://127.0.0.1:<随机端口>/callback) 收授权码 -> PKCE (S256)
/// 公开客户端换 token (无 client_secret)。
///
/// - 本体登录只取 id_token 里的 sub / email, 其余 token 用完即丢,
///   不发给 Hub (Hub 只收 vendor=microsoft + SHA-256(sub))。
/// - Outlook 连接器申请 Mail.Read 只读 + offline_access, 令牌包只存
///   本机安全存储 (连接器账号密钥位), 绝不发给 Hub; 发邮件
///   (Mail.Send) 本期不申请, 连接器只读。

enum MicrosoftSignInError {
  notConfigured,
  inProgress,
  cancelled,
  timeout,
  browserFailed,
  authFailed,
  tokenExchangeFailed,
  invalidIdToken,
  network,
}

class MicrosoftSignInException implements Exception {
  const MicrosoftSignInException(this.error, this.message);

  final MicrosoftSignInError error;

  /// 面向用户的中文文案。
  final String message;

  @override
  String toString() => 'MicrosoftSignInException($error, $message)';
}

/// 从 flutter-app/assets/oauth_config.json 的 microsoft 段读的客户端配置。
/// 仓库里只放占位符, 主人在 Microsoft Entra 应用注册建好公开客户端
/// (移动和桌面应用程序平台, 重定向 URI http://localhost) 后填入
/// client_id (docs/microsoft-login.md)。公开客户端没有 client_secret。
class MicrosoftOAuthConfig {
  const MicrosoftOAuthConfig({required this.clientId});

  static const String assetPath = 'assets/oauth_config.json';
  static const MicrosoftOAuthConfig empty = MicrosoftOAuthConfig(clientId: '');

  final String clientId;

  /// client_id 是占位符 (含 REPLACE_WITH) 或空值 = 未配置:
  /// 微软登录/Outlook 一键连接按钮置灰, 本地模式与粘贴令牌照常。
  bool get isConfigured =>
      clientId.trim().isNotEmpty && !clientId.contains('REPLACE_WITH');

  /// 解析失败一律按未配置处理, 不抛异常。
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

/// common: 个人 Microsoft 账号 (Outlook.com 等) 与工作/学校账号都能登。
const String microsoftAuthorityHost = 'login.microsoftonline.com';
const String microsoftTenant = 'common';
const String microsoftAuthorizePath = '/$microsoftTenant/oauth2/v2.0/authorize';
const String microsoftTokenEndpoint =
    'https://$microsoftAuthorityHost/$microsoftTenant/oauth2/v2.0/token';

/// 本体登录权限: 只读起步, 只为确认"你是谁"。
const String microsoftLoginScope = 'openid profile email User.Read';

/// Outlook 连接器权限: 只读起步 (Mail.Read), 不申请 Mail.Send,
/// 本期不能发邮件; offline_access 拿 refresh_token 续期。
const String microsoftOutlookScope =
    'openid profile email offline_access User.Read Mail.Read';

Uri buildMicrosoftAuthorizationUrl({
  required String clientId,
  required String redirectUri,
  required String codeChallenge,
  required String state,
  required String nonce,
  String scope = microsoftLoginScope,
}) {
  return Uri.https(
      microsoftAuthorityHost, microsoftAuthorizePath, <String, String>{
    'client_id': clientId,
    'response_type': 'code',
    'redirect_uri': redirectUri,
    'response_mode': 'query',
    'scope': scope,
    'code_challenge': codeChallenge,
    'code_challenge_method': 'S256',
    'state': state,
    'nonce': nonce,
    // 每次可选账号, 多账号用户能选连哪个微软账号。
    'prompt': 'select_account',
  });
}

// --- token 交换 ----------------------------------------------------------------

abstract class MicrosoftTokenClient {
  Future<Map<String, dynamic>> exchangeCode({
    required String code,
    required String codeVerifier,
    required String redirectUri,
    required MicrosoftOAuthConfig config,
    required String scope,
  });

  Future<Map<String, dynamic>> refresh({
    required String refreshToken,
    required MicrosoftOAuthConfig config,
    required String scope,
  });
}

class DioMicrosoftTokenClient implements MicrosoftTokenClient {
  /// 独立的 Dio: 不能用 ApiClient 那个 (它会给每个请求附上租户密钥)。
  DioMicrosoftTokenClient({Dio? dio}) : _dio = dio ?? Dio();

  final Dio _dio;

  Future<Map<String, dynamic>> _post(Map<String, String> data) async {
    final Response<dynamic> response;
    try {
      response = await _dio.post<dynamic>(
        microsoftTokenEndpoint,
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
      throw const MicrosoftSignInException(
          MicrosoftSignInError.network, '无法连接微软, 请检查网络后重试');
    }
    if (response.statusCode != 200) {
      throw MicrosoftSignInException(MicrosoftSignInError.tokenExchangeFailed,
          '微软拒绝了本次登录 (HTTP ${response.statusCode}), 请重试');
    }
    dynamic body = response.data;
    if (body is String) {
      try {
        body = jsonDecode(body);
      } on FormatException {
        body = null;
      }
    }
    if (body is! Map) {
      throw const MicrosoftSignInException(
          MicrosoftSignInError.tokenExchangeFailed, '微软返回的数据无法识别');
    }
    return Map<String, dynamic>.from(body);
  }

  @override
  Future<Map<String, dynamic>> exchangeCode({
    required String code,
    required String codeVerifier,
    required String redirectUri,
    required MicrosoftOAuthConfig config,
    required String scope,
  }) {
    // 公开客户端: 不带 client_secret, 安全性靠 PKCE + loopback。
    return _post(<String, String>{
      'client_id': config.clientId,
      'grant_type': 'authorization_code',
      'code': code,
      'redirect_uri': redirectUri,
      'code_verifier': codeVerifier,
      'scope': scope,
    });
  }

  @override
  Future<Map<String, dynamic>> refresh({
    required String refreshToken,
    required MicrosoftOAuthConfig config,
    required String scope,
  }) {
    return _post(<String, String>{
      'client_id': config.clientId,
      'grant_type': 'refresh_token',
      'refresh_token': refreshToken,
      'scope': scope,
    });
  }
}

// --- id_token ------------------------------------------------------------------

class MicrosoftAccount {
  const MicrosoftAccount({required this.sub, this.email});

  /// 微软账号的稳定 ID (id_token sub)。只在内存里用来算哈希。
  final String sub;

  /// 只用于本地头像首字母与打码显示, 不发给 Hub。
  final String? email;
}

final RegExp _microsoftIssuerPattern = RegExp(
    r'^https://login\.microsoftonline\.com/[0-9a-fA-F-]{36}/v2\.0$');

/// 解析并校验 id_token 的 iss / aud / exp / nonce / sub。
///
/// 不验签名: id_token 是本进程直接从微软 token 端点经 TLS 拿到的
/// (与 Google 登录同一口径), 不是第三方转交的。iss 里的租户 id
/// 随账号所在租户变化 (个人账号是固定消费者租户), 只校验形状。
MicrosoftAccount parseMicrosoftIdToken(
  String idToken, {
  required String clientId,
  required String nonce,
  DateTime? now,
}) {
  const MicrosoftSignInException invalid = MicrosoftSignInException(
      MicrosoftSignInError.invalidIdToken, '微软返回的身份信息无效, 请重试');
  final List<String> parts = idToken.split('.');
  if (parts.length != 3) throw invalid;
  final Map<String, dynamic> claims;
  try {
    final dynamic decoded =
        jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(parts[1]))));
    if (decoded is! Map) throw invalid;
    claims = Map<String, dynamic>.from(decoded);
  } on FormatException {
    throw invalid;
  }
  final dynamic iss = claims['iss'];
  if (iss is! String || !_microsoftIssuerPattern.hasMatch(iss)) throw invalid;
  final dynamic aud = claims['aud'];
  final bool audOk = aud is String
      ? aud == clientId
      : aud is List && aud.contains(clientId);
  if (!audOk) throw invalid;
  final dynamic exp = claims['exp'];
  final int nowSeconds =
      (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
  // 5 分钟时钟偏差余量。
  if (exp is! num || exp.toInt() + 300 < nowSeconds) throw invalid;
  if (claims['nonce'] != nonce) throw invalid;
  final dynamic sub = claims['sub'];
  if (sub is! String || sub.isEmpty) throw invalid;
  // 邮箱优先 email claim, 没有时 preferred_username 常是邮箱形 UPN。
  String? email;
  for (final String field in <String>['email', 'preferred_username']) {
    final dynamic value = claims[field];
    if (value is String && value.contains('@')) {
      email = value;
      break;
    }
  }
  return MicrosoftAccount(sub: sub, email: email);
}

// --- 登录流程 ------------------------------------------------------------------

abstract class MicrosoftSignInFlow {
  Future<bool> isConfigured();

  Future<MicrosoftAccount> signIn();

  void cancel();
}

/// 浏览器 loopback 授权码流程的共用骨架 (本体登录与 Outlook 连接器
/// 只差 scope 与拿到 token 后怎么处理)。
class _MicrosoftBrowserFlow {
  _MicrosoftBrowserFlow({
    required Future<MicrosoftOAuthConfig> Function() loadConfig,
    required MicrosoftTokenClient tokenClient,
    required BrowserLauncher launchBrowser,
    required Duration timeout,
    required Random? random,
  })  : _loadConfig = loadConfig,
        _tokenClient = tokenClient,
        _launchBrowser = launchBrowser,
        _timeout = timeout,
        _random = random;

  final Future<MicrosoftOAuthConfig> Function() _loadConfig;
  final MicrosoftTokenClient _tokenClient;
  final BrowserLauncher _launchBrowser;
  final Duration _timeout;
  final Random? _random;

  LoopbackReceiver? _receiver;

  bool get inProgress => _receiver != null;

  void cancel() => unawaited(_receiver?.close());

  Future<({Map<String, dynamic> tokens, String nonce})> run(
      String scope) async {
    if (_receiver != null) {
      throw const MicrosoftSignInException(
          MicrosoftSignInError.inProgress, '登录进行中');
    }
    final MicrosoftOAuthConfig config = await _loadConfig();
    if (!config.isConfigured) {
      throw const MicrosoftSignInException(MicrosoftSignInError.notConfigured,
          '微软登录尚未配置 (见 docs/microsoft-login.md)');
    }
    final String verifier = generateCodeVerifier(_random);
    final String state = randomUrlToken(_random);
    final String nonce = randomUrlToken(_random);
    final LoopbackReceiver receiver = await LoopbackReceiver.start();
    _receiver = receiver;
    try {
      final Future<Map<String, String>> callback =
          receiver.waitForCallback(expectedState: state);
      final Uri url = buildMicrosoftAuthorizationUrl(
        clientId: config.clientId,
        redirectUri: receiver.redirectUri,
        codeChallenge: codeChallengeS256(verifier),
        state: state,
        nonce: nonce,
        scope: scope,
      );
      try {
        await _launchBrowser(url);
      } catch (_) {
        callback.ignore();
        throw const MicrosoftSignInException(
            MicrosoftSignInError.browserFailed, '无法打开系统浏览器, 请检查默认浏览器设置');
      }
      final Map<String, String> params;
      try {
        params = await callback.timeout(_timeout);
      } on TimeoutException {
        throw const MicrosoftSignInException(
            MicrosoftSignInError.timeout, '等待微软登录超时, 请重试');
      } on GoogleSignInException {
        // LoopbackReceiver 的取消错误文案写的是 Google, 在这里换成微软。
        throw const MicrosoftSignInException(
            MicrosoftSignInError.cancelled, '已取消微软登录');
      }
      final String? error = params['error'];
      if (error != null) {
        if (error == 'access_denied') {
          throw const MicrosoftSignInException(
              MicrosoftSignInError.cancelled, '已取消微软登录');
        }
        throw MicrosoftSignInException(
            MicrosoftSignInError.authFailed, '微软登录未完成 ($error)');
      }
      final String code = params['code'] ?? '';
      if (code.isEmpty) {
        throw const MicrosoftSignInException(
            MicrosoftSignInError.authFailed, '微软没有返回授权码, 请重试');
      }
      final Map<String, dynamic> tokens = await _tokenClient.exchangeCode(
        code: code,
        codeVerifier: verifier,
        redirectUri: receiver.redirectUri,
        config: config,
        scope: scope,
      );
      return (tokens: tokens, nonce: nonce);
    } finally {
      _receiver = null;
      await receiver.close();
    }
  }
}

class MicrosoftDesktopSignIn implements MicrosoftSignInFlow {
  MicrosoftDesktopSignIn({
    Future<MicrosoftOAuthConfig> Function()? loadConfig,
    MicrosoftTokenClient? tokenClient,
    BrowserLauncher? launchBrowser,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
    DateTime Function()? clock,
  })  : _loadConfig = loadConfig ?? MicrosoftOAuthConfig.loadFromAssets,
        _clock = clock ?? DateTime.now,
        _flow = _MicrosoftBrowserFlow(
          loadConfig: loadConfig ?? MicrosoftOAuthConfig.loadFromAssets,
          tokenClient: tokenClient ?? DioMicrosoftTokenClient(),
          launchBrowser: launchBrowser ?? launchSystemBrowser,
          timeout: timeout,
          random: random,
        );

  final Future<MicrosoftOAuthConfig> Function() _loadConfig;
  final DateTime Function() _clock;
  final _MicrosoftBrowserFlow _flow;

  @override
  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  @override
  void cancel() => _flow.cancel();

  @override
  Future<MicrosoftAccount> signIn() async {
    final ({Map<String, dynamic> tokens, String nonce}) result =
        await _flow.run(microsoftLoginScope);
    final MicrosoftOAuthConfig config = await _loadConfig();
    final dynamic idToken = result.tokens['id_token'];
    if (idToken is! String || idToken.isEmpty) {
      throw const MicrosoftSignInException(
          MicrosoftSignInError.invalidIdToken, '微软没有返回身份信息, 请重试');
    }
    // access_token / refresh_token / id_token 到此为止: 不保存、不外传。
    return parseMicrosoftIdToken(idToken,
        clientId: config.clientId, nonce: result.nonce, now: _clock());
  }
}

// --- Outlook 连接器一键登录 ----------------------------------------------------
//
// 与本体登录的区别: 这里要长期用 Mail.Read 只读权限, 所以申请
// offline_access 拿 refresh_token, 令牌包只存本机安全存储
// (连接器账号密钥位), 绝不发给 Hub。access_token 过期用
// refresh_token 续期, 不用用户重新登录。

/// Outlook 登录拿到的一包令牌。序列化后存进连接器账号密钥位。
class MicrosoftOutlookTokens {
  const MicrosoftOutlookTokens({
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
        'kind': 'microsoft_outlook_oauth',
        'access_token': accessToken,
        if (refreshToken != null) 'refresh_token': refreshToken,
        if (expiresAt != null) 'expires_at': expiresAt!.toIso8601String(),
        'scope': scope,
        if (email != null) 'email': email,
      });

  /// 解析存下的令牌包; 不是令牌包 (如用户粘贴的裸 access token) 返回 null。
  static MicrosoftOutlookTokens? tryParse(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['kind'] != 'microsoft_outlook_oauth') {
        return null;
      }
      final dynamic access = decoded['access_token'];
      if (access is! String || access.isEmpty) return null;
      String? text(String k) {
        final dynamic v = decoded[k];
        return v is String && v.isNotEmpty ? v : null;
      }

      return MicrosoftOutlookTokens(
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
MicrosoftOutlookTokens outlookTokensFromResponse(
  Map<String, dynamic> tokens, {
  String? email,
  DateTime? now,
  String? fallbackRefreshToken,
}) {
  final dynamic access = tokens['access_token'];
  if (access is! String || access.isEmpty) {
    throw const MicrosoftSignInException(
        MicrosoftSignInError.tokenExchangeFailed, '微软没有返回访问令牌, 请重试');
  }
  final dynamic expiresIn = tokens['expires_in'];
  final dynamic refresh = tokens['refresh_token'];
  final dynamic scope = tokens['scope'];
  return MicrosoftOutlookTokens(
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

class MicrosoftOutlookSignIn {
  MicrosoftOutlookSignIn({
    Future<MicrosoftOAuthConfig> Function()? loadConfig,
    MicrosoftTokenClient? tokenClient,
    BrowserLauncher? launchBrowser,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
    DateTime Function()? clock,
  })  : _loadConfig = loadConfig ?? MicrosoftOAuthConfig.loadFromAssets,
        _tokenClient = tokenClient ?? DioMicrosoftTokenClient(),
        _clock = clock ?? DateTime.now,
        _flow = _MicrosoftBrowserFlow(
          loadConfig: loadConfig ?? MicrosoftOAuthConfig.loadFromAssets,
          tokenClient: tokenClient ?? DioMicrosoftTokenClient(),
          launchBrowser: launchBrowser ?? launchSystemBrowser,
          timeout: timeout,
          random: random,
        );

  final Future<MicrosoftOAuthConfig> Function() _loadConfig;
  final MicrosoftTokenClient _tokenClient;
  final DateTime Function() _clock;
  final _MicrosoftBrowserFlow _flow;

  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  void cancel() => _flow.cancel();

  /// 打开系统浏览器登录, 返回令牌包 (含邮箱)。多账号靠
  /// prompt=select_account 每次选账号, 调用方按邮箱分条目保存。
  Future<MicrosoftOutlookTokens> signIn() async {
    final ({Map<String, dynamic> tokens, String nonce}) result =
        await _flow.run(microsoftOutlookScope);
    final MicrosoftOAuthConfig config = await _loadConfig();
    String? email;
    final dynamic idToken = result.tokens['id_token'];
    if (idToken is String && idToken.isNotEmpty) {
      email = parseMicrosoftIdToken(idToken,
              clientId: config.clientId, nonce: result.nonce, now: _clock())
          .email;
    }
    return outlookTokensFromResponse(result.tokens,
        email: email, now: _clock());
  }

  /// access_token 过期后用 refresh_token 续期; 没 refresh_token 或
  /// 微软拒绝时抛中文错误, 调用方提示重新登录连接。
  Future<MicrosoftOutlookTokens> refresh(
      MicrosoftOutlookTokens current) async {
    final String? refreshToken = current.refreshToken;
    if (refreshToken == null || refreshToken.isEmpty) {
      throw const MicrosoftSignInException(
          MicrosoftSignInError.tokenExchangeFailed,
          '这个微软账号的令牌已过期, 请重新用微软登录连接');
    }
    final MicrosoftOAuthConfig config = await _loadConfig();
    final Map<String, dynamic> tokens = await _tokenClient.refresh(
      refreshToken: refreshToken,
      config: config,
      scope: microsoftOutlookScope,
    );
    return outlookTokensFromResponse(
      tokens,
      email: current.email,
      now: _clock(),
      fallbackRefreshToken: refreshToken,
    );
  }
}
