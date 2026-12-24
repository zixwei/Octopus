import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter/services.dart' show AssetBundle, rootBundle;
import 'l10n.dart';
import 'app_log.dart';

/// Google 登录 (Windows 桌面, docs/google-login.md):
/// 系统浏览器打开 Google 授权页 -> 本机 loopback
/// (http://127.0.0.1:<随机端口>/callback) 收授权码 -> PKCE (S256) 换 token
/// -> 只取 id_token 里的 sub / email / picture, 其余 token 用完即丢, 不发给 Hub。
///
/// 不新增依赖: 浏览器用 rundll32 拉起, 回调用 dart:io HttpServer,
/// 换 token 用一个独立的 Dio (不带 ApiClient 的租户密钥拦截器)。

/// 失败分类: 登录页按类别给文案, 取消不算错误。
enum GoogleSignInError {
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

class GoogleSignInException implements Exception {
  const GoogleSignInException(this.error, this.message);

  final GoogleSignInError error;

  /// 面向用户的中文文案。
  final String message;

  @override
  String toString() => 'GoogleSignInException($error, $message)';
}

/// 从 flutter-app/assets/oauth_config.json 读的客户端配置 (桌面应用类型)。
/// 仓库里只放占位符, 主人在自己的 Google Cloud 项目里建好 OAuth 客户端后填入。
class GoogleOAuthConfig {
  const GoogleOAuthConfig({required this.clientId, required this.clientSecret});

  static const String assetPath = 'assets/oauth_config.json';
  static const GoogleOAuthConfig empty =
      GoogleOAuthConfig(clientId: '', clientSecret: '');

  final String clientId;

  /// 桌面应用类型的 client secret: 随安装包分发, 按 Google 的说明桌面应用是
  /// public client, 不视为机密, 安全性靠 PKCE + loopback。Google 文档把桌面
  /// 应用换 token 时的 client_secret 列为可选: 填了就带上, 留占位符就不带。
  final String clientSecret;

  /// client_id 是占位符 (含 REPLACE_WITH) 或空值 = 未配置: 登录按钮置灰, 本地模式照常。
  bool get isConfigured =>
      _isReal(clientId) && clientId.trim().endsWith('.apps.googleusercontent.com');

  bool get hasClientSecret => _isReal(clientSecret);

  static bool _isReal(String value) =>
      value.trim().isNotEmpty && !value.contains('REPLACE_WITH');

  /// 解析失败一律按未配置处理, 不抛异常 (配置坏了也要能"跳过, 先本地使用")。
  factory GoogleOAuthConfig.fromJsonString(String raw,
      {String section = 'google'}) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map) return empty;
      final dynamic google = decoded[section];
      if (google is! Map) return empty;
      final dynamic id = google['client_id'];
      final dynamic secret = google['client_secret'];
      return GoogleOAuthConfig(
        clientId: id is String ? id.trim() : '',
        clientSecret: secret is String ? secret.trim() : '',
      );
    } on FormatException {
      return empty;
    }
  }

  static Future<GoogleOAuthConfig> loadFromAssets({AssetBundle? bundle}) async {
    try {
      final String raw = await (bundle ?? rootBundle).loadString(assetPath);
      return GoogleOAuthConfig.fromJsonString(raw);
    } catch (_swE, _swSt) { logSwallowed('google_oauth.dart', _swE, _swSt);
      return empty;
    }
  }

  /// Google Workspace 连接器专用客户端 (同一项目 octopus-517503 的
  /// Octopus Workspace 桌面客户端), 配置在 oauth_config.json 的
  /// google_workspace 段, 与 Octopus 本体登录客户端分开。
  static Future<GoogleOAuthConfig> loadWorkspaceFromAssets(
      {AssetBundle? bundle}) async {
    try {
      final String raw = await (bundle ?? rootBundle).loadString(assetPath);
      return GoogleOAuthConfig.fromJsonString(raw, section: 'google_workspace');
    } catch (_swE, _swSt) { logSwallowed('google_oauth.dart', _swE, _swSt);
      return empty;
    }
  }
}

// --- PKCE (RFC 7636) ---------------------------------------------------------

const String _unreserved =
    'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~';

/// 64 位 code_verifier (RFC 7636 要求 43-128 位 unreserved 字符)。
String generateCodeVerifier([Random? random]) {
  final Random r = random ?? Random.secure();
  return List<String>.generate(
    64,
    (_) => _unreserved[r.nextInt(_unreserved.length)],
  ).join();
}

/// code_challenge = BASE64URL(SHA256(ASCII(code_verifier))), 去掉 '='。
String codeChallengeS256(String verifier) =>
    base64Url.encode(sha256.convert(ascii.encode(verifier)).bytes).replaceAll('=', '');

/// state / nonce 用的随机串 (32 字节, base64url 无填充)。
String randomUrlToken([Random? random]) {
  final Random r = random ?? Random.secure();
  final List<int> bytes = List<int>.generate(32, (_) => r.nextInt(256));
  return base64Url.encode(bytes).replaceAll('=', '');
}

const String googleAuthorizationHost = 'accounts.google.com';
const String googleAuthorizationPath = '/o/oauth2/v2/auth';

/// openid + email + profile: 稳定的 sub、本地头像首字母邮箱、头像 picture。
Uri buildGoogleAuthorizationUrl({
  required String clientId,
  required String redirectUri,
  required String codeChallenge,
  required String state,
  required String nonce,
  String scope = 'openid email profile',
  bool offlineAccess = false,
}) {
  return Uri.https(googleAuthorizationHost, googleAuthorizationPath, <String, String>{
    'client_id': clientId,
    'redirect_uri': redirectUri,
    'response_type': 'code',
    'scope': scope,
    'code_challenge': codeChallenge,
    'code_challenge_method': 'S256',
    'state': state,
    'nonce': nonce,
    // offline 时带 consent 才能拿到 refresh_token; select_account 让
    // 多账号用户每次能选连哪个 Google 账号。
    'prompt': offlineAccess ? 'select_account consent' : 'select_account',
    if (offlineAccess) 'access_type': 'offline',
  });
}

/// Workspace 连接器申请的权限: 只读起步, 表单里明示给用户。
const String googleWorkspaceScope = 'openid email profile '
    'https://www.googleapis.com/auth/drive.readonly ' +
    'https://www.googleapis.com/auth/gmail.readonly ' +
    'https://www.googleapis.com/auth/calendar.readonly';

/// Gmail 连接器申请的权限: 只读起步, 表单里明示给用户。复用
/// Workspace 桌面客户端, 只申请 Gmail 一项, 不连带 Drive/Calendar。
const String googleGmailScope = 'openid email profile '
    'https://www.googleapis.com/auth/gmail.readonly';

// --- loopback 回调 -------------------------------------------------------------

/// 只监听 127.0.0.1 的随机端口, 只认 GET /callback 且 state 匹配的请求;
/// 其余请求回 404 / 400 并继续等 (本机其他程序乱打回调地址不会中断登录)。
class LoopbackReceiver {
  LoopbackReceiver._(this._server, this._host, this._providerName);

  static const String callbackPath = '/callback';

  final HttpServer _server;

  /// 重定向 URI 里的主机名。Google 用 127.0.0.1; Notion 要求回调地址
  /// 与登记的逐字一致 (固定端口 + localhost)。监听仍绑 127.0.0.1。
  final String _host;

  /// 服务名, 取消/失败文案按它区分 (Google / Notion)。
  final String _providerName;
  StreamSubscription<HttpRequest>? _sub;
  bool _closed = false;

  static Future<LoopbackReceiver> start(
      {int port = 0, String host = '127.0.0.1', String providerName = 'Google'}) async {
    final HttpServer server =
        await HttpServer.bind(InternetAddress.loopbackIPv4, port);
    return LoopbackReceiver._(server, host, providerName);
  }

  int get port => _server.port;

  String get redirectUri => 'http://$_host:$port$callbackPath';

  /// 等第一个 state 匹配的回调, 返回它的查询参数 (code 或 error)。
  /// close() 先于回调发生时以 cancelled 结束。
  Completer<Map<String, String>>? _pending;

  Future<Map<String, String>> waitForCallback({required String expectedState}) {
    final Completer<Map<String, String>> completer = Completer<Map<String, String>>();
    _pending = completer;
    _sub = _server.listen(
      (HttpRequest request) async {
        if (request.method != 'GET' || request.uri.path != callbackPath) {
          request.response.statusCode = HttpStatus.notFound;
          await request.response.close();
          return;
        }
        final Map<String, String> params =
            Map<String, String>.of(request.uri.queryParameters);
        if (params['state'] != expectedState) {
          request.response.statusCode = HttpStatus.badRequest;
          await request.response.close();
          return;
        }
        final bool ok = (params['code'] ?? '').isNotEmpty;
        request.response
          ..statusCode = HttpStatus.ok
          ..headers.contentType = ContentType.html
          ..headers.set(HttpHeaders.cacheControlHeader, 'no-store')
          ..write(_resultPage(ok));
        await request.response.close();
        if (!completer.isCompleted) completer.complete(params);
      },
      onError: (Object _) {
        if (!completer.isCompleted) {
          completer.completeError(GoogleSignInException(
              GoogleSignInError.authFailed, tr('本机登录回调出错, 请重试')));
        }
      },
      onDone: () {
        if (!completer.isCompleted) {
          completer.completeError(GoogleSignInException(
              GoogleSignInError.cancelled, trf('已取消 {0} 登录', <Object?>[_providerName])));
        }
      },
    );
    return completer.future;
  }

  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    // 先结束等待者: 只关 server 时 onDone 不保证触发 (订阅随后被取消),
    // 等待者会一直挂到超时。xuse 本地测试实测 cancel 变 timeout。
    final Completer<Map<String, String>>? pending = _pending;
    if (pending != null && !pending.isCompleted) {
      pending.completeError(GoogleSignInException(
          GoogleSignInError.cancelled, trf('已取消 {0} 登录', <Object?>[_providerName])));
    }
    await _server.close(force: true);
    await _sub?.cancel();
  }

  String _resultPage(bool ok) {
    final String title = ok ? tr('登录完成') : tr('登录未完成');
    final String body = ok
        ? tr('可以关闭此页面, 返回 Octopus。')
        : _providerName == 'Google'
            ? tr('没有拿到授权, 请回到 Octopus 重试或选择"跳过, 先本地使用"。')
            : tr('没有拿到授权, 请回到 Octopus 重试。');
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<title>Octopus · $title</title></head>' +
        '<body style="font-family:sans-serif;text-align:center;padding-top:15vh">' +
        '<h2>$title</h2><p>$body</p></body></html>';
  }
}

// --- token 交换 ----------------------------------------------------------------

abstract class GoogleTokenClient {
  /// 用授权码 + code_verifier 换 token, 返回 Google token 端点的 JSON。
  Future<Map<String, dynamic>> exchangeCode({
    required String code,
    required String codeVerifier,
    required String redirectUri,
    required GoogleOAuthConfig config,
  });
}

class DioGoogleTokenClient implements GoogleTokenClient {
  /// 独立的 Dio: 不能用 ApiClient 那个 (它会给每个请求附上租户密钥)。
  DioGoogleTokenClient({Dio? dio}) : _dio = dio ?? Dio();

  static const String tokenEndpoint = 'https://oauth2.googleapis.com/token';

  final Dio _dio;

  @override
  Future<Map<String, dynamic>> exchangeCode({
    required String code,
    required String codeVerifier,
    required String redirectUri,
    required GoogleOAuthConfig config,
  }) async {
    final Response<dynamic> response;
    try {
      response = await _dio.post<dynamic>(
        tokenEndpoint,
        data: <String, String>{
          'code': code,
          'client_id': config.clientId,
          if (config.hasClientSecret) 'client_secret': config.clientSecret,
          'redirect_uri': redirectUri,
          'grant_type': 'authorization_code',
          'code_verifier': codeVerifier,
        },
        options: Options(
          contentType: Headers.formUrlEncodedContentType,
          responseType: ResponseType.json,
          sendTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 15),
          validateStatus: (int? status) => status != null && status < 500,
        ),
      );
    } on DioException {
      throw GoogleSignInException(
          GoogleSignInError.network, tr('无法连接 Google, 请检查网络后重试'));
    }
    if (response.statusCode != 200) {
      throw GoogleSignInException(GoogleSignInError.tokenExchangeFailed,
          trf('Google 拒绝了本次登录 (HTTP {0}), 请重试', <Object?>[response.statusCode]));
    }
    dynamic data = response.data;
    if (data is String) {
      try {
        data = jsonDecode(data);
      } on FormatException {
        data = null;
      }
    }
    if (data is! Map) {
      throw GoogleSignInException(
          GoogleSignInError.tokenExchangeFailed, tr('Google 返回的数据无法识别'));
    }
    return Map<String, dynamic>.from(data);
  }
}

// --- id_token ------------------------------------------------------------------

class GoogleAccount {
  const GoogleAccount({required this.sub, this.email, this.pictureUrl});

  /// Google 账号的稳定 ID (不会随改名 / 改邮箱变化)。只在内存里用来算哈希。
  final String sub;

  /// 只用于本地头像首字母与打码显示, 不发给 Hub。
  final String? email;

  /// Google 头像 URL (id_token picture claim)。只存本地 secure storage
  /// 显示头像, 不发给 Hub; 非 https 或缺失为 null, 回退字母占位。
  final String? pictureUrl;
}

/// 头像 URL 只接受 https, 其余一律当没有 (回退字母占位)。
String? validAvatarUrl(dynamic value) {
  if (value is! String || value.isEmpty) return null;
  final Uri? uri = Uri.tryParse(value);
  if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
  if (uri.userInfo.isNotEmpty) return null;
  return value;
}

/// 头像本地缓存上限: s96 头像只有几 KB, 超过 512KB 一律不缓存。
const int kMaxAvatarBytes = 512 * 1024;

/// 登录时 (或启动补抓时) 把 picture 头像抓成本地字节, 显示时不再依赖
/// 头像 CDN 当场可达 (真机网络/代理下 lh3.googleusercontent.com 常打不开,
/// 而登录换 token 那一刻 Google 是通的)。失败/非图片/过大一律返回 null,
/// 调用方回退字母占位, 不影响登录。
Future<Uint8List?> fetchAvatarBytes(String url, {Dio? dio}) async {
  if (validAvatarUrl(url) == null) return null;
  try {
    final Response<List<int>> response = await (dio ?? Dio()).get<List<int>>(
      url,
      options: Options(
        responseType: ResponseType.bytes,
        sendTimeout: const Duration(seconds: 10),
        receiveTimeout: const Duration(seconds: 10),
        validateStatus: (int? status) => status == 200,
      ),
    );
    final List<int>? data = response.data;
    if (data == null || data.isEmpty || data.length > kMaxAvatarBytes) {
      return null;
    }
    final String contentType =
        response.headers.value(Headers.contentTypeHeader) ?? '';
    if (!contentType.startsWith('image/')) return null;
    return Uint8List.fromList(data);
  } catch (_swE, _swSt) { logSwallowed('google_oauth.dart', _swE, _swSt);
    return null;
  }
}

const Set<String> googleIssuers = <String>{
  'https://accounts.google.com',
  'accounts.google.com',
};

/// 解析并校验 id_token 的 iss / aud / exp / nonce / sub。
///
/// 不验签名: id_token 是本进程直接从 Google token 端点经 TLS 拿到的
/// (OpenID Connect Core 3.1.3.7 第 6 条; Google "OpenID Connect" 文档同此
/// 说明), 不是第三方转交的。
GoogleAccount parseGoogleIdToken(
  String idToken, {
  required String clientId,
  required String nonce,
  DateTime? now,
}) {
  GoogleSignInException invalid = GoogleSignInException(
      GoogleSignInError.invalidIdToken, tr('Google 返回的身份信息无效, 请重试'));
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
  if (!googleIssuers.contains(claims['iss'])) throw invalid;
  final dynamic aud = claims['aud'];
  final bool audOk = aud is String
      ? aud == clientId
      : aud is List && aud.contains(clientId);
  if (!audOk) throw invalid;
  final dynamic exp = claims['exp'];
  final int nowSeconds = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
  // 5 分钟时钟偏差余量。
  if (exp is! num || exp.toInt() + 300 < nowSeconds) throw invalid;
  if (claims['nonce'] != nonce) throw invalid;
  final dynamic sub = claims['sub'];
  if (sub is! String || sub.isEmpty) throw invalid;
  final dynamic email = claims['email'];
  return GoogleAccount(
    sub: sub,
    email: email is String && email.isNotEmpty ? email : null,
    pictureUrl: validAvatarUrl(claims['picture']),
  );
}

// --- 系统浏览器 ----------------------------------------------------------------

typedef BrowserLauncher = Future<void> Function(Uri url);

/// Windows: rundll32 url.dll,FileProtocolHandler (不经 cmd, URL 里的 & 不会被
/// shell 截断); 其他平台给开发调试用。
Future<void> launchSystemBrowser(Uri url) async {
  final String target = url.toString();
  if (Platform.isWindows) {
    await Process.start('rundll32', <String>['url.dll,FileProtocolHandler', target],
        mode: ProcessStartMode.detached);
  } else if (Platform.isMacOS) {
    await Process.start('open', <String>[target], mode: ProcessStartMode.detached);
  } else {
    await Process.start('xdg-open', <String>[target], mode: ProcessStartMode.detached);
  }
}

// --- 登录流程 ------------------------------------------------------------------

/// 登录状态机只依赖这个接口; 测试里换成假实现, 不连 Google。
abstract class GoogleSignInFlow {
  Future<bool> isConfigured();

  Future<GoogleAccount> signIn();

  /// 取消进行中的登录 (关闭 loopback), signIn 以 cancelled 结束。
  void cancel();
}

class GoogleDesktopSignIn implements GoogleSignInFlow {
  GoogleDesktopSignIn({
    Future<GoogleOAuthConfig> Function()? loadConfig,
    GoogleTokenClient? tokenClient,
    BrowserLauncher? launchBrowser,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
    DateTime Function()? clock,
  })  : _loadConfig = loadConfig ?? GoogleOAuthConfig.loadFromAssets,
        _tokenClient = tokenClient ?? DioGoogleTokenClient(),
        _launchBrowser = launchBrowser ?? launchSystemBrowser,
        _timeout = timeout,
        _random = random,
        _clock = clock ?? DateTime.now;

  final Future<GoogleOAuthConfig> Function() _loadConfig;
  final GoogleTokenClient _tokenClient;
  final BrowserLauncher _launchBrowser;
  final Duration _timeout;
  final Random? _random;
  final DateTime Function() _clock;

  GoogleOAuthConfig? _config;
  LoopbackReceiver? _receiver;
  bool _cancelled = false;

  Future<GoogleOAuthConfig> _cfg() async => _config ??= await _loadConfig();

  @override
  Future<bool> isConfigured() async => (await _cfg()).isConfigured;

  @override
  void cancel() {
    _cancelled = true;
    unawaited(_receiver?.close());
  }

  @override
  Future<GoogleAccount> signIn() async {
    if (_receiver != null) {
      throw GoogleSignInException(GoogleSignInError.inProgress, tr('登录进行中'));
    }
    final GoogleOAuthConfig config = await _cfg();
    if (!config.isConfigured) {
      throw GoogleSignInException(GoogleSignInError.notConfigured,
          tr('Google 登录尚未配置 (见 docs/google-login.md)'));
    }
    _cancelled = false;
    final String verifier = generateCodeVerifier(_random);
    final String state = randomUrlToken(_random);
    final String nonce = randomUrlToken(_random);
    final LoopbackReceiver receiver = await LoopbackReceiver.start();
    _receiver = receiver;
    try {
      // 先开始监听, 再拉起浏览器, 回调不会早于监听到达。
      final Future<Map<String, String>> callback =
          receiver.waitForCallback(expectedState: state);
      final Uri url = buildGoogleAuthorizationUrl(
        clientId: config.clientId,
        redirectUri: receiver.redirectUri,
        codeChallenge: codeChallengeS256(verifier),
        state: state,
        nonce: nonce,
      );
      try {
        await _launchBrowser(url);
      } catch (_swE, _swSt) { logSwallowed('google_oauth.dart', _swE, _swSt);
        // 回调 future 随 finally 里的 close() 以错误结束, 这里没人等它了。
        callback.ignore();
        throw GoogleSignInException(
            GoogleSignInError.browserFailed, tr('无法打开系统浏览器, 请检查默认浏览器设置'));
      }
      final Map<String, String> params;
      try {
        params = await callback.timeout(_timeout);
      } on TimeoutException {
        throw GoogleSignInException(
            GoogleSignInError.timeout, tr('等待 Google 登录超时, 请重试'));
      }
      final String? error = params['error'];
      if (error != null) {
        if (error == 'access_denied') {
          throw GoogleSignInException(
              GoogleSignInError.cancelled, tr('已取消 Google 登录'));
        }
        throw GoogleSignInException(
            GoogleSignInError.authFailed, trf('Google 登录未完成 ({0})', <Object?>[error]));
      }
      final String code = params['code'] ?? '';
      if (code.isEmpty) {
        throw GoogleSignInException(
            GoogleSignInError.authFailed, tr('Google 没有返回授权码, 请重试'));
      }
      final Map<String, dynamic> tokens = await _tokenClient.exchangeCode(
        code: code,
        codeVerifier: verifier,
        redirectUri: receiver.redirectUri,
        config: config,
      );
      if (_cancelled) {
        throw GoogleSignInException(GoogleSignInError.cancelled, tr('已取消 Google 登录'));
      }
      final dynamic idToken = tokens['id_token'];
      if (idToken is! String || idToken.isEmpty) {
        throw GoogleSignInException(
            GoogleSignInError.invalidIdToken, tr('Google 没有返回身份信息, 请重试'));
      }
      // access_token / refresh_token / id_token 到此为止: 不保存、不外传。
      return parseGoogleIdToken(idToken,
          clientId: config.clientId, nonce: nonce, now: _clock());
    } finally {
      _receiver = null;
      await receiver.close();
    }
  }
}

// --- Google Workspace 连接器一键登录 -------------------------------------------
//
// 与 Octopus 本体登录的区别: 这里要长期用 Drive/Gmail/Calendar 只读权限,
// 所以申请 offline access 拿 refresh_token, 令牌包只存本机安全存储
// (连接器账号密钥位), 绝不发给 Hub。access_token 过期用 refresh_token
// 续期, 不用用户重新登录。

/// Workspace 登录拿到的一包令牌。序列化后存进连接器账号密钥位。
class GoogleWorkspaceTokens {
  const GoogleWorkspaceTokens({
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

  bool get expired =>
      expiresAt != null && DateTime.now().isAfter(expiresAt!);

  String toJsonString() => jsonEncode(<String, Object?>{
        'kind': 'google_workspace_oauth',
        'access_token': accessToken,
        if (refreshToken != null) 'refresh_token': refreshToken,
        if (expiresAt != null) 'expires_at': expiresAt!.toIso8601String(),
        'scope': scope,
        if (email != null) 'email': email,
      });

  /// 解析存下的令牌包; 不是令牌包 (如用户粘贴的裸 access token) 返回 null。
  static GoogleWorkspaceTokens? tryParse(String raw) {
    try {
      final dynamic decoded = jsonDecode(raw);
      if (decoded is! Map || decoded['kind'] != 'google_workspace_oauth') {
        return null;
      }
      final dynamic access = decoded['access_token'];
      if (access is! String || access.isEmpty) return null;
      String? text(String k) {
        final dynamic v = decoded[k];
        return v is String && v.isNotEmpty ? v : null;
      }

      return GoogleWorkspaceTokens(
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
GoogleWorkspaceTokens workspaceTokensFromResponse(
  Map<String, dynamic> tokens, {
  String? email,
  DateTime? now,
  String? fallbackRefreshToken,
}) {
  final dynamic access = tokens['access_token'];
  if (access is! String || access.isEmpty) {
    throw GoogleSignInException(
        GoogleSignInError.tokenExchangeFailed, tr('Google 没有返回访问令牌, 请重试'));
  }
  final dynamic expiresIn = tokens['expires_in'];
  final dynamic refresh = tokens['refresh_token'];
  final dynamic scope = tokens['scope'];
  return GoogleWorkspaceTokens(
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

class GoogleWorkspaceSignIn {
  GoogleWorkspaceSignIn({
    Future<GoogleOAuthConfig> Function()? loadConfig,
    GoogleTokenClient? tokenClient,
    BrowserLauncher? launchBrowser,
    Dio? dio,
    Duration timeout = const Duration(minutes: 5),
    Random? random,
    DateTime Function()? clock,
    String scope = googleWorkspaceScope,
  })  : _scope = scope,
        _loadConfig = loadConfig ?? GoogleOAuthConfig.loadWorkspaceFromAssets,
        _tokenClient = tokenClient ?? DioGoogleTokenClient(),
        _launchBrowser = launchBrowser ?? launchSystemBrowser,
        _dio = dio ?? Dio(),
        _timeout = timeout,
        _random = random,
        _clock = clock ?? DateTime.now;

  final Future<GoogleOAuthConfig> Function() _loadConfig;
  final GoogleTokenClient _tokenClient;
  final BrowserLauncher _launchBrowser;
  final Dio _dio;
  final Duration _timeout;
  final Random? _random;
  final DateTime Function() _clock;

  /// 申请的权限范围: Workspace 全套只读, Gmail 连接器只申请 Gmail。
  final String _scope;

  LoopbackReceiver? _receiver;

  Future<bool> isConfigured() async => (await _loadConfig()).isConfigured;

  void cancel() => unawaited(_receiver?.close());

  /// 打开系统浏览器登录, 返回令牌包 (含邮箱)。多账号靠
  /// prompt=select_account 每次选账号, 调用方按邮箱分条目保存。
  Future<GoogleWorkspaceTokens> signIn() async {
    if (_receiver != null) {
      throw GoogleSignInException(GoogleSignInError.inProgress, tr('登录进行中'));
    }
    final GoogleOAuthConfig config = await _loadConfig();
    if (!config.isConfigured) {
      throw GoogleSignInException(GoogleSignInError.notConfigured,
          tr('Google 一键登录尚未配置, 请先粘贴令牌连接'));
    }
    final String verifier = generateCodeVerifier(_random);
    final String state = randomUrlToken(_random);
    final String nonce = randomUrlToken(_random);
    final LoopbackReceiver receiver = await LoopbackReceiver.start();
    _receiver = receiver;
    try {
      final Future<Map<String, String>> callback =
          receiver.waitForCallback(expectedState: state);
      final Uri url = buildGoogleAuthorizationUrl(
        clientId: config.clientId,
        redirectUri: receiver.redirectUri,
        codeChallenge: codeChallengeS256(verifier),
        state: state,
        nonce: nonce,
        scope: _scope,
        offlineAccess: true,
      );
      try {
        await _launchBrowser(url);
      } catch (_swE, _swSt) { logSwallowed('google_oauth.dart', _swE, _swSt);
        callback.ignore();
        throw GoogleSignInException(
            GoogleSignInError.browserFailed, tr('无法打开系统浏览器, 请检查默认浏览器设置'));
      }
      final Map<String, String> params;
      try {
        params = await callback.timeout(_timeout);
      } on TimeoutException {
        throw GoogleSignInException(
            GoogleSignInError.timeout, tr('等待 Google 登录超时, 请重试'));
      }
      final String? error = params['error'];
      if (error != null) {
        if (error == 'access_denied') {
          throw GoogleSignInException(
              GoogleSignInError.cancelled, tr('已取消 Google 登录'));
        }
        throw GoogleSignInException(
            GoogleSignInError.authFailed, trf('Google 登录未完成 ({0})', <Object?>[error]));
      }
      final String code = params['code'] ?? '';
      if (code.isEmpty) {
        throw GoogleSignInException(
            GoogleSignInError.authFailed, tr('Google 没有返回授权码, 请重试'));
      }
      final Map<String, dynamic> tokens = await _tokenClient.exchangeCode(
        code: code,
        codeVerifier: verifier,
        redirectUri: receiver.redirectUri,
        config: config,
      );
      String? email;
      final dynamic idToken = tokens['id_token'];
      if (idToken is String && idToken.isNotEmpty) {
        email = parseGoogleIdToken(idToken,
                clientId: config.clientId, nonce: nonce, now: _clock())
            .email;
      }
      return workspaceTokensFromResponse(tokens, email: email, now: _clock());
    } finally {
      _receiver = null;
      await receiver.close();
    }
  }

  /// access_token 过期后用 refresh_token 续期; 没 refresh_token 或
  /// Google 拒绝时抛中文错误, 调用方提示重新登录连接。
  Future<GoogleWorkspaceTokens> refresh(GoogleWorkspaceTokens current) async {
    final String? refreshToken = current.refreshToken;
    if (refreshToken == null || refreshToken.isEmpty) {
      throw GoogleSignInException(GoogleSignInError.tokenExchangeFailed,
          tr('这个 Google 账号的令牌已过期, 请重新用 Google 登录连接'));
    }
    final GoogleOAuthConfig config = await _loadConfig();
    final Response<dynamic> response;
    try {
      response = await _dio.post<dynamic>(
        DioGoogleTokenClient.tokenEndpoint,
        data: <String, String>{
          'client_id': config.clientId,
          if (config.hasClientSecret) 'client_secret': config.clientSecret,
          'grant_type': 'refresh_token',
          'refresh_token': refreshToken,
        },
        options: Options(
          contentType: Headers.formUrlEncodedContentType,
          responseType: ResponseType.json,
          sendTimeout: const Duration(seconds: 15),
          receiveTimeout: const Duration(seconds: 15),
          validateStatus: (int? status) => status != null && status < 500,
        ),
      );
    } on DioException {
      throw GoogleSignInException(
          GoogleSignInError.network, tr('无法连接 Google, 请检查网络后重试'));
    }
    if (response.statusCode != 200 || response.data is! Map) {
      throw GoogleSignInException(GoogleSignInError.tokenExchangeFailed,
          tr('Google 令牌续期失败, 请重新用 Google 登录连接'));
    }
    return workspaceTokensFromResponse(
      Map<String, dynamic>.from(response.data as Map),
      email: current.email,
      now: _clock(),
      fallbackRefreshToken: refreshToken,
    );
  }
}
