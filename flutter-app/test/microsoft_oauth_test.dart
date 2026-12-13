import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/core/microsoft_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';

const String kClientId = '11111111-2222-3333-4444-555555555555';
const String kTenant = '9188040d-6c67-4c5b-b112-36a304b66dad';

String _b64(Map<String, dynamic> json) =>
    base64Url.encode(utf8.encode(jsonEncode(json))).replaceAll('=', '');

String fakeIdToken(Map<String, dynamic> claims) =>
    '${_b64(<String, dynamic>{'alg': 'none'})}.${_b64(claims)}.sig';

Map<String, dynamic> goodClaims({String nonce = 'n-1', DateTime? now}) {
  final int t = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
  return <String, dynamic>{
    'iss': 'https://login.microsoftonline.com/$kTenant/v2.0',
    'aud': kClientId,
    'sub': 'microsoft-sub-1',
    'preferred_username': 'owner@outlook.com',
    'nonce': nonce,
    'exp': t + 3600,
  };
}

class _FakeMicrosoftFlow implements MicrosoftSignInFlow {
  _FakeMicrosoftFlow({this.configured = true});

  bool configured;
  int cancelCalls = 0;

  @override
  Future<bool> isConfigured() async => configured;

  @override
  Future<MicrosoftAccount> signIn() async =>
      const MicrosoftAccount(sub: 'microsoft-sub-1', email: 'owner@outlook.com');

  @override
  void cancel() => cancelCalls++;
}

class _FakeGoogleFlow implements GoogleSignInFlow {
  @override
  Future<bool> isConfigured() async => false;

  @override
  Future<GoogleAccount> signIn() async =>
      throw const GoogleSignInException(
          GoogleSignInError.notConfigured, '未配置');

  @override
  void cancel() {}
}

void main() {
  group('MicrosoftOAuthConfig', () {
    test('占位符未配置, 真 client_id 已配置', () {
      expect(
          MicrosoftOAuthConfig.fromJsonString(
                  '{"microsoft":{"client_id":"REPLACE_WITH_YOUR_MICROSOFT_CLIENT_ID"}}')
              .isConfigured,
          isFalse);
      expect(
          MicrosoftOAuthConfig.fromJsonString(
                  '{"microsoft":{"client_id":"$kClientId"}}')
              .isConfigured,
          isTrue);
      expect(MicrosoftOAuthConfig.fromJsonString('坏 json').isConfigured,
          isFalse);
      expect(MicrosoftOAuthConfig.fromJsonString('{}').isConfigured, isFalse);
    });
  });

  group('buildMicrosoftAuthorizationUrl', () {
    test('common 租户 + PKCE + 只读 scope', () {
      final Uri url = buildMicrosoftAuthorizationUrl(
        clientId: kClientId,
        redirectUri: 'http://127.0.0.1:12345/callback',
        codeChallenge: 'challenge',
        state: 'state-1',
        nonce: 'nonce-1',
      );
      expect(url.host, 'login.microsoftonline.com');
      expect(url.path, '/common/oauth2/v2.0/authorize');
      expect(url.queryParameters['client_id'], kClientId);
      expect(url.queryParameters['response_type'], 'code');
      expect(url.queryParameters['code_challenge_method'], 'S256');
      expect(url.queryParameters['scope'], microsoftLoginScope);
      expect(microsoftLoginScope, contains('User.Read'));
      expect(microsoftOutlookScope, contains('Mail.Read'));
      expect(microsoftOutlookScope, isNot(contains('Mail.Send')));
    });
  });

  group('parseMicrosoftIdToken', () {
    test('合法 claims 取 sub 与 preferred_username 邮箱', () {
      final MicrosoftAccount account = parseMicrosoftIdToken(
          fakeIdToken(goodClaims()),
          clientId: kClientId,
          nonce: 'n-1');
      expect(account.sub, 'microsoft-sub-1');
      expect(account.email, 'owner@outlook.com');
    });

    test('iss/aud/nonce/exp 不对一律拒绝', () {
      for (final Map<String, dynamic> claims in <Map<String, dynamic>>[
        goodClaims()..['iss'] = 'https://accounts.google.com',
        goodClaims()..['aud'] = '别的客户端',
        goodClaims()..['nonce'] = '别的 nonce',
        goodClaims()
          ..['exp'] =
              DateTime.now().millisecondsSinceEpoch ~/ 1000 - 7200,
        goodClaims()..remove('sub'),
      ]) {
        expect(
          () => parseMicrosoftIdToken(fakeIdToken(claims),
              clientId: kClientId, nonce: 'n-1'),
          throwsA(isA<MicrosoftSignInException>()),
        );
      }
    });
  });

  group('MicrosoftOutlookTokens', () {
    test('令牌包序列化往返, 裸令牌不误判', () {
      final MicrosoftOutlookTokens tokens = outlookTokensFromResponse(
        <String, dynamic>{
          'access_token': 'at-1',
          'refresh_token': 'rt-1',
          'expires_in': 3600,
          'scope': microsoftOutlookScope,
        },
        email: 'owner@outlook.com',
        now: DateTime.utc(2026, 12, 13),
      );
      final MicrosoftOutlookTokens? parsed =
          MicrosoftOutlookTokens.tryParse(tokens.toJsonString());
      expect(parsed?.accessToken, 'at-1');
      expect(parsed?.refreshToken, 'rt-1');
      expect(parsed?.email, 'owner@outlook.com');
      expect(MicrosoftOutlookTokens.tryParse('裸令牌'), isNull);
    });
  });

  group('Outlook 连接器定义', () {
    test('目录里有 outlook, 支持微软一键登录, 标签取邮箱', () {
      final ThirdPartyConnectorDef? def = thirdPartyDefById('outlook');
      expect(def, isNotNull);
      expect(def!.microsoftSignIn, isTrue);
      expect(def.canConnect, isTrue);
      expect(
          outlookAccountLabel(<String, dynamic>{
            'mail': 'owner@outlook.com',
            'userPrincipalName': 'owner@contoso.com',
          }),
          'owner@outlook.com');
      expect(
          outlookAccountLabel(
              <String, dynamic>{'userPrincipalName': 'owner@contoso.com'}),
          'owner@contoso.com');
      expect(outlookAccountLabel(<String, dynamic>{}), isNull);
    });
  });

  group('LoginController 微软登录', () {
    test('登录成功存 vendor=microsoft 身份, 重启可恢复', () async {
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = LoginController(
        flow: _FakeGoogleFlow(),
        microsoftFlow: _FakeMicrosoftFlow(),
        storage: storage,
        clock: () => DateTime.utc(2026, 12, 13, 16),
        avatarFetcher: (_) async => null,
      );
      await c.restore();
      expect(c.microsoftConfigured, isTrue);
      await c.signInWithMicrosoft();
      expect(c.phase, LoginPhase.signedIn);
      expect(c.identity?.vendor, kLoginVendorMicrosoft);
      expect(c.identity?.maskedEmail, 'o***@outlook.com');
      expect(c.needsAvatarRefresh, isFalse);

      final LoginController again = LoginController(
        flow: _FakeGoogleFlow(),
        microsoftFlow: _FakeMicrosoftFlow(),
        storage: storage,
        avatarFetcher: (_) async => null,
      );
      await again.restore();
      expect(again.phase, LoginPhase.signedIn);
      expect(again.identity?.vendor, kLoginVendorMicrosoft);
    });

    test('未配置时不登录, 给文案', () async {
      final LoginController c = LoginController(
        flow: _FakeGoogleFlow(),
        microsoftFlow: _FakeMicrosoftFlow(configured: false),
        storage: MemoryLoginStorage(),
        avatarFetcher: (_) async => null,
      );
      await c.restore();
      await c.signInWithMicrosoft();
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.message, contains('尚未配置'));
    });
  });
}
