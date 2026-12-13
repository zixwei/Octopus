import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/microsoft_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';

void main() {
  group('Gmail 连接器', () {
    test('只申请 Gmail 只读, 不连带 Drive/Calendar', () {
      expect(googleGmailScope, contains('gmail.readonly'));
      expect(googleGmailScope, isNot(contains('drive')));
      expect(googleGmailScope, isNot(contains('calendar')));
      final ThirdPartyConnectorDef def = thirdPartyDefById('gmail')!;
      expect(def.googleScope, googleGmailScope);
    });

    test('profile 响应取邮箱', () {
      expect(
        gmailAccountLabel(<String, Object?>{'emailAddress': 'a@example.com'}),
        'a@example.com',
      );
      expect(gmailAccountLabel(<String, Object?>{}), isNull);
      expect(gmailAccountLabel(null), isNull);
    });
  });

  group('Outlook 连接器', () {
    test('授权 URL: 公共客户端 PKCE + select_account + 只读 scope', () {
      final Uri url = buildMicrosoftAuthorizationUrl(
        clientId: 'client-123',
        redirectUri: 'http://localhost:49152/callback',
        codeChallenge: 'challenge',
        state: 'state-1',
      );
      expect(url.host, 'login.microsoftonline.com');
      expect(url.queryParameters['client_id'], 'client-123');
      expect(url.queryParameters['response_type'], 'code');
      expect(url.queryParameters['code_challenge_method'], 'S256');
      expect(url.queryParameters['prompt'], 'select_account');
      expect(url.queryParameters['scope'], contains('Mail.Read'));
      expect(url.queryParameters['scope'], contains('offline_access'));
      expect(url.queryParameters.containsKey('client_secret'), isFalse);
    });

    test('配置占位符 = 未配置', () {
      expect(
        MicrosoftOAuthConfig.fromJsonString(
          '{"microsoft":{"client_id":"REPLACE_WITH_YOUR_CLIENT_ID"}}',
        ).isConfigured,
        isFalse,
      );
      expect(
        MicrosoftOAuthConfig.fromJsonString(
          '{"microsoft":{"client_id":"abc-123"}}',
        ).isConfigured,
        isTrue,
      );
      expect(
          MicrosoftOAuthConfig.fromJsonString('坏 json').isConfigured, isFalse);
    });

    test('令牌包往返, 裸令牌不误判', () {
      final MicrosoftTokens tokens = microsoftTokensFromResponse(
        <String, dynamic>{
          'access_token': 'at',
          'refresh_token': 'rt',
          'expires_in': 3600,
          'scope': microsoftScope,
        },
        email: 'a@outlook.com',
        now: DateTime(2026, 12, 13),
      );
      final MicrosoftTokens? parsed =
          MicrosoftTokens.tryParse(tokens.toJsonString());
      expect(parsed, isNotNull);
      expect(parsed!.email, 'a@outlook.com');
      expect(parsed.refreshToken, 'rt');
      expect(MicrosoftTokens.tryParse('裸令牌'), isNull);
    });

    test('Graph /me 取邮箱: mail 优先, 个人账号用 UPN', () {
      expect(
        outlookAccountLabel(<String, Object?>{
          'mail': 'a@outlook.com',
          'userPrincipalName': 'a@outlook.com',
        }),
        'a@outlook.com',
      );
      expect(
        outlookAccountLabel(<String, Object?>{
          'mail': null,
          'userPrincipalName': 'b@outlook.com',
        }),
        'b@outlook.com',
      );
      expect(microsoftAccountLabel(<String, Object?>{}), isNull);
    });
  });
}
