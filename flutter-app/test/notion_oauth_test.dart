import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/notion_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('NotionOAuthConfig', () {
    test('占位符 = 未配置', () {
      final NotionOAuthConfig cfg = NotionOAuthConfig.fromJsonString(
          '{"notion":{"client_id":"REPLACE_WITH_YOUR_CLIENT_ID",'
          '"client_secret":"REPLACE_WITH_YOUR_CLIENT_SECRET"}}');
      expect(cfg.isConfigured, isFalse);
    });

    test('真值 = 已配置, 缺段 = 未配置', () {
      expect(
          NotionOAuthConfig.fromJsonString(
                  '{"notion":{"client_id":"abc","client_secret":"def"}}')
              .isConfigured,
          isTrue);
      expect(NotionOAuthConfig.fromJsonString('{}').isConfigured, isFalse);
      expect(NotionOAuthConfig.fromJsonString('坏了').isConfigured, isFalse);
    });
  });

  test('授权 URL 是官方端点 + 固定回调 + state', () {
    final Uri url =
        buildNotionAuthorizationUrl(clientId: 'cid', state: 'st');
    expect(url.host, 'api.notion.com');
    expect(url.path, '/v1/oauth/authorize');
    expect(url.queryParameters['owner'], 'user');
    expect(url.queryParameters['response_type'], 'code');
    expect(url.queryParameters['redirect_uri'], notionRedirectUri);
    expect(url.queryParameters['state'], 'st');
  });

  group('NotionTokens', () {
    test('令牌包往返, 工作区名作账号标识', () {
      const NotionTokens tokens = NotionTokens(
        accessToken: 'at',
        refreshToken: 'rt',
        workspaceName: '我的工作区',
        workspaceId: 'ws1',
        botId: 'bot1',
      );
      final NotionTokens? parsed = NotionTokens.tryParse(tokens.toJsonString());
      expect(parsed?.accessToken, 'at');
      expect(parsed?.workspaceName, '我的工作区');
    });

    test('旧粘贴的裸令牌不是令牌包 (兼容并存)', () {
      expect(NotionTokens.tryParse('secret_xxx'), isNull);
    });

    test('token 响应组装, 缺 access_token 抛错', () {
      final NotionTokens tokens = notionTokensFromResponse(<String, dynamic>{
        'access_token': 'at',
        'workspace_name': 'W',
      });
      expect(tokens.workspaceName, 'W');
      expect(() => notionTokensFromResponse(<String, dynamic>{}),
          throwsA(isA<Exception>()));
    });
  });

  test('目录里 Notion 开一键登录, 粘贴备路保留', () {
    final ThirdPartyConnectorDef def = thirdPartyDefById('notion')!;
    expect(def.notionSignIn, isTrue);
    expect(def.keyHelp, contains('用 Notion 登录连接'));
    expect(def.keyHelp, contains('已粘贴连接的账号不受影响'));
  });

  test('未配置时 signIn 明说未配置, 不假装能连', () async {
    final NotionSignIn flow = NotionSignIn(
        loadConfig: () async => NotionOAuthConfig.empty);
    expect(await flow.isConfigured(), isFalse);
    await expectLater(flow.signIn(), throwsA(isA<Exception>()));
  });

  // 回归: 取消文案曾串话 (取消 Notion 登录显示「已取消 Google 登录」)。
  group('LoopbackReceiver 取消文案按服务区分', () {
    Future<void> expectCancelMessage(
        LoopbackReceiver receiver, String message) async {
      final Future<Map<String, String>> pending =
          receiver.waitForCallback(expectedState: 'st');
      // 先挂断言再 close: close 同步 completeError, 晚挂会变未处理错误。
      final Future<void> expectation = expectLater(
        pending,
        throwsA(isA<GoogleSignInException>()
            .having((GoogleSignInException e) => e.error, 'error',
                GoogleSignInError.cancelled)
            .having((GoogleSignInException e) => e.message, 'message',
                message)),
      );
      await receiver.close();
      await expectation;
    }

    test('Notion 路径取消显示 Notion', () async {
      final LoopbackReceiver receiver =
          await LoopbackReceiver.start(providerName: 'Notion');
      await expectCancelMessage(receiver, '已取消 Notion 登录');
    });

    test('默认 (Google) 路径取消显示 Google', () async {
      final LoopbackReceiver receiver = await LoopbackReceiver.start();
      await expectCancelMessage(receiver, '已取消 Google 登录');
    });
  });
}
