import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';

class _MemorySecretStore implements SecretStore {
  final Map<String, String> data = <String, String>{};
  @override
  Future<String?> read(String key) async => data[key];
  @override
  Future<void> write(String key, String value) async => data[key] = value;
  @override
  Future<void> delete(String key) async => data.remove(key);
  @override
  Future<List<String>> keys() async => data.keys.toList();
}

void main() {
  group('Workspace OAuth 配置', () {
    test('google_workspace 段与本体登录段分开解析', () {
      final String raw = jsonEncode(<String, Object?>{
        'google': <String, String>{
          'client_id': '111-aaa.apps.googleusercontent.com',
          'client_secret': 's1',
        },
        'google_workspace': <String, String>{
          'client_id': '222-bbb.apps.googleusercontent.com',
          'client_secret': 's2',
        },
      });
      expect(GoogleOAuthConfig.fromJsonString(raw).clientId,
          '111-aaa.apps.googleusercontent.com');
      final GoogleOAuthConfig ws = GoogleOAuthConfig.fromJsonString(raw,
          section: 'google_workspace');
      expect(ws.clientId, '222-bbb.apps.googleusercontent.com');
      expect(ws.isConfigured, isTrue);
    });

    test('占位符段未配置', () {
      final GoogleOAuthConfig ws = GoogleOAuthConfig.fromJsonString(
        '{"google_workspace":{"client_id":"REPLACE_WITH_YOUR_CLIENT_ID.apps.googleusercontent.com","client_secret":"REPLACE_WITH_YOUR_CLIENT_SECRET"}}',
        section: 'google_workspace',
      );
      expect(ws.isConfigured, isFalse);
    });
  });

  group('Workspace 授权 URL', () {
    test('只读 scopes + offline + 选账号同意', () {
      final Uri url = buildGoogleAuthorizationUrl(
        clientId: '222-bbb.apps.googleusercontent.com',
        redirectUri: 'http://127.0.0.1:1234/callback',
        codeChallenge: 'challenge',
        state: 'state',
        nonce: 'nonce',
        scope: googleWorkspaceScope,
        offlineAccess: true,
      );
      final Map<String, String> q = url.queryParameters;
      expect(q['access_type'], 'offline');
      expect(q['prompt'], 'select_account consent');
      expect(q['scope'], contains('drive.readonly'));
      expect(q['scope'], contains('gmail.readonly'));
      expect(q['scope'], contains('calendar.readonly'));
      expect(q['scope'], isNot(contains('auth/drive ')));
    });

    test('本体登录 URL 不带 offline', () {
      final Uri url = buildGoogleAuthorizationUrl(
        clientId: '111-aaa.apps.googleusercontent.com',
        redirectUri: 'http://127.0.0.1:1234/callback',
        codeChallenge: 'challenge',
        state: 'state',
        nonce: 'nonce',
      );
      expect(url.queryParameters.containsKey('access_type'), isFalse);
      expect(url.queryParameters['scope'], 'openid email profile');
    });
  });

  group('Workspace 令牌包', () {
    test('组装/序列化/解析往返, 过期判断', () {
      final DateTime now = DateTime(2026, 12, 13, 3);
      final GoogleWorkspaceTokens tokens = workspaceTokensFromResponse(
        <String, dynamic>{
          'access_token': 'at-1',
          'refresh_token': 'rt-1',
          'expires_in': 3600,
          'scope': googleWorkspaceScope,
        },
        email: 'a@example.com',
        now: now,
      );
      expect(tokens.expiresAt, now.add(const Duration(hours: 1)));
      final GoogleWorkspaceTokens? parsed =
          GoogleWorkspaceTokens.tryParse(tokens.toJsonString());
      expect(parsed?.accessToken, 'at-1');
      expect(parsed?.refreshToken, 'rt-1');
      expect(parsed?.email, 'a@example.com');
      expect(
          GoogleWorkspaceTokens(
                  accessToken: 'x',
                  expiresAt: DateTime.now().subtract(const Duration(minutes: 1)))
              .expired,
          isTrue);
    });

    test('裸粘贴令牌不是令牌包; 缺 access_token 抛错', () {
      expect(GoogleWorkspaceTokens.tryParse('ya29.bare-token'), isNull);
      expect(
        () => workspaceTokensFromResponse(<String, dynamic>{}),
        throwsA(isA<GoogleSignInException>()),
      );
    });

    test('续期响应无 refresh_token 时保留旧的', () {
      final GoogleWorkspaceTokens tokens = workspaceTokensFromResponse(
        <String, dynamic>{'access_token': 'at-2', 'expires_in': 3600},
        fallbackRefreshToken: 'rt-old',
      );
      expect(tokens.refreshToken, 'rt-old');
    });
  });

  group('Workspace 多账号落盘', () {
    test('两个 Google 账号各一条目, 同邮箱重连只更新自己', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      final ThirdPartyConnectorDef def = thirdPartyDefById('google-workspace')!;
      expect(def.googleSignIn, isTrue);
      await store.connectVerified(def, 'bundle-a', label: 'a@example.com');
      await store.connectVerified(def, 'bundle-b', label: 'b@example.com');
      ThirdPartyConnection conn = (await store.listConnections())
          .firstWhere((ThirdPartyConnection c) => c.def.id == def.id);
      expect(conn.accounts.length, 2);
      await store.connectVerified(def, 'bundle-a2', label: 'a@example.com');
      conn = (await store.listConnections())
          .firstWhere((ThirdPartyConnection c) => c.def.id == def.id);
      expect(conn.accounts.length, 2);
      final ThirdPartyAccount a = conn.accounts
          .firstWhere((ThirdPartyAccount x) => x.accountLabel == 'a@example.com');
      expect(await store.readKey(def.id, accountId: a.accountId), 'bundle-a2');
      await store.disconnectAccount(def, a.accountId);
      conn = (await store.listConnections())
          .firstWhere((ThirdPartyConnection c) => c.def.id == def.id);
      expect(conn.accounts.single.accountLabel, 'b@example.com');
    });
  });
}
