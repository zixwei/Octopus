import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';

// 只用 test() (不用 testWidgets): testWidgets 的绑定会把 HttpClient 换成
// 一律回 400 的假实现, 这里要真的打本机 loopback 回调。不连 Google。

const String kClientId = '1234567890-abc.apps.googleusercontent.com';
const GoogleOAuthConfig kConfig =
    GoogleOAuthConfig(clientId: kClientId, clientSecret: 'test-desktop-secret');

String _b64(Map<String, dynamic> json) =>
    base64Url.encode(utf8.encode(jsonEncode(json))).replaceAll('=', '');

String fakeIdToken(Map<String, dynamic> claims) =>
    '${_b64(<String, dynamic>{'alg': 'none'})}.${_b64(claims)}.sig';

Map<String, dynamic> goodClaims({required String nonce, DateTime? now}) {
  final int t = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
  return <String, dynamic>{
    'iss': 'https://accounts.google.com',
    'aud': kClientId,
    'sub': '109876543210987654321',
    'email': 'xuse@example.com',
    'nonce': nonce,
    'iat': t,
    'exp': t + 3600,
  };
}

/// 假的 Google token 端点: 校验 PKCE (verifier 的 S256 必须等于授权页 URL
/// 里的 challenge) 与 redirect_uri, 返回带 nonce 的 id_token。
class _FakeTokenClient implements GoogleTokenClient {
  Uri? authorizationUrl;
  String? seenCode;
  String? seenVerifier;
  int calls = 0;
  Object? throwThis;
  Map<String, dynamic> Function(String nonce)? claimsFor;

  @override
  Future<Map<String, dynamic>> exchangeCode({
    required String code,
    required String codeVerifier,
    required String redirectUri,
    required GoogleOAuthConfig config,
  }) async {
    calls++;
    seenCode = code;
    seenVerifier = codeVerifier;
    final Object? t = throwThis;
    if (t != null) throw t;
    final Map<String, String> q = authorizationUrl!.queryParameters;
    expect(codeChallengeS256(codeVerifier), q['code_challenge']);
    expect(redirectUri, q['redirect_uri']);
    expect(config.clientId, kClientId);
    final String nonce = q['nonce']!;
    final Map<String, dynamic> Function(String) make =
        claimsFor ?? (String n) => goodClaims(nonce: n);
    return <String, dynamic>{
      'access_token': 'ya29.never-stored',
      'refresh_token': '1//never-stored',
      'id_token': fakeIdToken(make(nonce)),
    };
  }
}

Future<int> _get(Uri uri) async {
  final HttpClient client = HttpClient();
  try {
    final HttpClientRequest req = await client.getUrl(uri);
    final HttpClientResponse resp = await req.close();
    await resp.drain<void>();
    return resp.statusCode;
  } finally {
    client.close(force: true);
  }
}

/// 假浏览器: 记下授权页 URL, 然后按脚本模拟 Google 重定向回 loopback。
class _FakeBrowser {
  _FakeBrowser(this.tokens, this.script);

  final _FakeTokenClient tokens;
  final Future<void> Function(Uri auth, Uri redirect, String state, _FakeBrowser b) script;
  final List<int> statuses = <int>[];
  int launches = 0;

  Future<void> launch(Uri url) async {
    launches++;
    tokens.authorizationUrl = url;
    final Uri redirect = Uri.parse(url.queryParameters['redirect_uri']!);
    final String state = url.queryParameters['state']!;
    unawaited(script(url, redirect, state, this));
  }

  Future<void> hit(Uri redirect, Map<String, String> query, {String? path}) async {
    statuses.add(await _get(redirect.replace(
        path: path ?? redirect.path, queryParameters: query)));
  }
}

GoogleDesktopSignIn _flow(_FakeTokenClient tokens, _FakeBrowser browser,
    {GoogleOAuthConfig config = kConfig, Duration timeout = const Duration(seconds: 10)}) {
  return GoogleDesktopSignIn(
    loadConfig: () async => config,
    tokenClient: tokens,
    launchBrowser: browser.launch,
    timeout: timeout,
  );
}

void main() {
  group('PKCE', () {
    test('S256 matches RFC 7636 appendix B', () {
      expect(codeChallengeS256('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'),
          'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
    });

    test('verifier is 64 unreserved chars and random', () {
      final String a = generateCodeVerifier();
      final String b = generateCodeVerifier();
      expect(a.length, 64);
      expect(RegExp(r'^[A-Za-z0-9\-._~]+$').hasMatch(a), isTrue);
      expect(a, isNot(b));
      expect(generateCodeVerifier(Random(1)), generateCodeVerifier(Random(1)));
    });

    test('authorization URL carries code + S256 + state + nonce, scope openid email profile', () {
      final Uri u = buildGoogleAuthorizationUrl(
        clientId: kClientId,
        redirectUri: 'http://127.0.0.1:5555/callback',
        codeChallenge: 'chal',
        state: 'st',
        nonce: 'nn',
      );
      expect(u.scheme, 'https');
      expect(u.host, 'accounts.google.com');
      expect(u.path, '/o/oauth2/v2/auth');
      final Map<String, String> q = u.queryParameters;
      expect(q['response_type'], 'code');
      expect(q['code_challenge_method'], 'S256');
      expect(q['code_challenge'], 'chal');
      expect(q['redirect_uri'], 'http://127.0.0.1:5555/callback');
      expect(q['scope'], 'openid email profile');
      expect(q['state'], 'st');
      expect(q['nonce'], 'nn');
      expect(q.containsKey('client_secret'), isFalse);
    });
  });

  group('config', () {
    test('placeholders and garbage are "not configured"', () {
      expect(GoogleOAuthConfig.fromJsonString('{"google":{"client_id":'
              '"REPLACE_WITH_YOUR_CLIENT_ID.apps.googleusercontent.com",'
              '"client_secret":"REPLACE_WITH_YOUR_CLIENT_SECRET"}}')
          .isConfigured, isFalse);
      expect(GoogleOAuthConfig.fromJsonString('not json').isConfigured, isFalse);
      expect(GoogleOAuthConfig.fromJsonString('[]').isConfigured, isFalse);
      expect(GoogleOAuthConfig.fromJsonString('{"google":{"client_id":"x",'
              '"client_secret":"y"}}')
          .isConfigured, isFalse);
      expect(kConfig.isConfigured, isTrue);
      expect(kConfig.hasClientSecret, isTrue);
    });

    test('client secret is optional (desktop clients are public clients)', () {
      final GoogleOAuthConfig c = GoogleOAuthConfig.fromJsonString('{"google":{"client_id":'
          '"$kClientId","client_secret":"REPLACE_WITH_YOUR_CLIENT_SECRET"}}');
      expect(c.isConfigured, isTrue);
      expect(c.hasClientSecret, isFalse);
    });

    test('bundled assets/oauth_config.json has the expected shape', () {
      final String raw = File('assets/oauth_config.json').readAsStringSync();
      final Map<String, dynamic> decoded = jsonDecode(raw) as Map<String, dynamic>;
      final Map<String, dynamic> google = decoded['google'] as Map<String, dynamic>;
      expect(google['client_id'], isA<String>());
      expect(google['client_secret'], isA<String>());
    });
  });

  group('id_token', () {
    test('valid token yields sub + email', () {
      final GoogleAccount a = parseGoogleIdToken(fakeIdToken(goodClaims(nonce: 'n1')),
          clientId: kClientId, nonce: 'n1');
      expect(a.sub, '109876543210987654321');
      expect(a.email, 'xuse@example.com');
    });

    test('picture claim is parsed, non-https picture is dropped', () {
      final Map<String, dynamic> c = goodClaims(nonce: 'n1')
        ..['picture'] = 'https://lh3.googleusercontent.com/a/photo=s96-c';
      expect(parseGoogleIdToken(fakeIdToken(c), clientId: kClientId, nonce: 'n1').pictureUrl,
          'https://lh3.googleusercontent.com/a/photo=s96-c');
      final Map<String, dynamic> bad = goodClaims(nonce: 'n1')
        ..['picture'] = 'http://evil.example/photo.png';
      expect(parseGoogleIdToken(fakeIdToken(bad), clientId: kClientId, nonce: 'n1').pictureUrl,
          isNull);
      expect(parseGoogleIdToken(fakeIdToken(goodClaims(nonce: 'n1')),
              clientId: kClientId, nonce: 'n1')
          .pictureUrl, isNull);
    });

    test('aud as list is accepted', () {
      final Map<String, dynamic> c = goodClaims(nonce: 'n1')
        ..['aud'] = <String>['other', kClientId];
      expect(parseGoogleIdToken(fakeIdToken(c), clientId: kClientId, nonce: 'n1').sub,
          isNotEmpty);
    });

    void rejects(Map<String, dynamic> c, {String nonce = 'n1'}) {
      expect(
        () => parseGoogleIdToken(fakeIdToken(c), clientId: kClientId, nonce: nonce),
        throwsA(isA<GoogleSignInException>().having(
            (GoogleSignInException e) => e.error, 'error', GoogleSignInError.invalidIdToken)),
      );
    }

    test('wrong iss / aud / nonce / expired / no sub are rejected', () {
      rejects(goodClaims(nonce: 'n1')..['iss'] = 'https://evil.example');
      rejects(goodClaims(nonce: 'n1')..['aud'] = 'someone-else.apps.googleusercontent.com');
      rejects(goodClaims(nonce: 'n1'), nonce: 'other-nonce');
      rejects(goodClaims(nonce: 'n1', now: DateTime.now().subtract(const Duration(hours: 3))));
      rejects(goodClaims(nonce: 'n1')..remove('sub'));
    });

    test('malformed token is rejected', () {
      expect(() => parseGoogleIdToken('a.b', clientId: kClientId, nonce: 'n'),
          throwsA(isA<GoogleSignInException>()));
      expect(() => parseGoogleIdToken('a.%%%.c', clientId: kClientId, nonce: 'n'),
          throwsA(isA<GoogleSignInException>()));
    });
  });

  group('desktop flow (mock OAuth callback)', () {
    test('happy path: loopback receives code, PKCE verified, tokens discarded', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        expect(redirect.scheme, 'http');
        expect(redirect.host, '127.0.0.1');
        expect(redirect.path, '/callback');
        expect(redirect.port, greaterThan(0));
        await b.hit(redirect, <String, String>{'code': 'auth-code-1', 'state': state});
      });
      final GoogleAccount account = await _flow(tokens, browser).signIn();
      expect(account.sub, '109876543210987654321');
      expect(account.email, 'xuse@example.com');
      expect(tokens.seenCode, 'auth-code-1');
      expect(browser.statuses, <int>[200]);
      expect(browser.launches, 1);
    });

    test('each sign-in uses a fresh random port, state and verifier', () async {
      final List<Uri> urls = <Uri>[];
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        urls.add(auth);
        await b.hit(redirect, <String, String>{'code': 'c', 'state': state});
      });
      final GoogleDesktopSignIn flow = _flow(tokens, browser);
      await flow.signIn();
      final String v1 = tokens.seenVerifier!;
      await flow.signIn();
      expect(tokens.seenVerifier, isNot(v1));
      expect(urls[0].queryParameters['state'], isNot(urls[1].queryParameters['state']));
      expect(urls[0].queryParameters['nonce'], isNot(urls[1].queryParameters['nonce']));
    });

    test('wrong state and wrong path are refused and the flow keeps waiting', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        await b.hit(redirect, <String, String>{'code': 'evil', 'state': 'forged'});
        await b.hit(redirect, <String, String>{'code': 'evil', 'state': state},
            path: '/other');
        await b.hit(redirect, <String, String>{'code': 'good', 'state': state});
      });
      await _flow(tokens, browser).signIn();
      expect(browser.statuses, <int>[400, 404, 200]);
      expect(tokens.seenCode, 'good');
      expect(tokens.calls, 1);
    });

    test('user denies consent -> cancelled, no token exchange', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        await b.hit(redirect, <String, String>{'error': 'access_denied', 'state': state});
      });
      await expectLater(
        _flow(tokens, browser).signIn(),
        throwsA(isA<GoogleSignInException>().having(
            (GoogleSignInException e) => e.error, 'error', GoogleSignInError.cancelled)),
      );
      expect(tokens.calls, 0);
    });

    test('no callback -> timeout, loopback port released', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      Uri? redirectSeen;
      final _FakeBrowser browser = _FakeBrowser(tokens,
          (Uri auth, Uri redirect, String state, _FakeBrowser b) async {
        redirectSeen = redirect;
      });
      await expectLater(
        _flow(tokens, browser, timeout: const Duration(milliseconds: 200)).signIn(),
        throwsA(isA<GoogleSignInException>().having(
            (GoogleSignInException e) => e.error, 'error', GoogleSignInError.timeout)),
      );
      // The receiver is closed: nothing listens on that port any more.
      await expectLater(_get(redirectSeen!), throwsA(isA<SocketException>()));
    });

    test('cancel() while waiting -> cancelled', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens,
          (Uri auth, Uri redirect, String state, _FakeBrowser b) async {});
      final GoogleDesktopSignIn flow = _flow(tokens, browser);
      final Future<GoogleAccount> pending = flow.signIn();
      await Future<void>.delayed(const Duration(milliseconds: 50));
      flow.cancel();
      await expectLater(
        pending,
        throwsA(isA<GoogleSignInException>().having(
            (GoogleSignInException e) => e.error, 'error', GoogleSignInError.cancelled)),
      );
      expect(tokens.calls, 0);
    });

    test('not configured -> no browser, no listener', () async {
      final _FakeTokenClient tokens = _FakeTokenClient();
      final _FakeBrowser browser = _FakeBrowser(tokens,
          (Uri auth, Uri redirect, String state, _FakeBrowser b) async {});
      final GoogleDesktopSignIn flow =
          _flow(tokens, browser, config: GoogleOAuthConfig.empty);
      expect(await flow.isConfigured(), isFalse);
      await expectLater(
        flow.signIn(),
        throwsA(isA<GoogleSignInException>().having(
            (GoogleSignInException e) => e.error, 'error', GoogleSignInError.notConfigured)),
      );
      expect(browser.launches, 0);
    });

    test('token endpoint failure surfaces as tokenExchangeFailed', () async {
      final _FakeTokenClient tokens = _FakeTokenClient()
        ..throwThis = const GoogleSignInException(
            GoogleSignInError.tokenExchangeFailed, 'Google 拒绝了本次登录 (HTTP 400), 请重试');
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        await b.hit(redirect, <String, String>{'code': 'c', 'state': state});
      });
      await expectLater(
        _flow(tokens, browser).signIn(),
        throwsA(isA<GoogleSignInException>().having((GoogleSignInException e) => e.error,
            'error', GoogleSignInError.tokenExchangeFailed)),
      );
    });

    test('id_token with a replayed nonce is rejected', () async {
      final _FakeTokenClient tokens = _FakeTokenClient()
        ..claimsFor = (String nonce) => goodClaims(nonce: 'replayed-$nonce');
      final _FakeBrowser browser = _FakeBrowser(tokens, (Uri auth, Uri redirect, String state,
          _FakeBrowser b) async {
        await b.hit(redirect, <String, String>{'code': 'c', 'state': state});
      });
      await expectLater(
        _flow(tokens, browser).signIn(),
        throwsA(isA<GoogleSignInException>().having((GoogleSignInException e) => e.error,
            'error', GoogleSignInError.invalidIdToken)),
      );
    });
  });
}
