import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connectable_agents.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:octopus/pages/third_party_connectors_section.dart';

class _MemorySecretStore implements SecretStore {
  final Map<String, String> values = <String, String>{};

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async {
    values[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    values.remove(key);
  }

  @override
  Future<List<String>> keys() async => values.keys.toList();
}


/// 官方校验的假 HTTP 层: 按 host+path 脚本化响应, 记录请求
/// (方法/地址/头), 断言校验打的是官方端点且密钥只进该进的地方。
class _ScriptedAdapter implements HttpClientAdapter {
  _ScriptedAdapter(this.routes);

  /// key = host + path, value = (状态码, 响应体); 体可以是
  /// Map/List/String, 测 200 身份未确认的各种形状。
  final Map<String, (int, Object?)> routes;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final (int, Object?) route =
        routes['${options.uri.host}${options.uri.path}'] ??
        (404, <String, Object?>{});
    final Object? body = route.$2;
    return ResponseBody.fromString(
      body is String ? body : jsonEncode(body),
      route.$1,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[
          body is String ? 'text/html' : Headers.jsonContentType,
        ],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Dio _scriptedDio(_ScriptedAdapter adapter) {
  return Dio(
    BaseOptions(validateStatus: (int? status) => status != null),
  )..httpClientAdapter = adapter;
}

void main() {
  group('目录', () {
    test('目录全部可真连 (令牌直连), 无即将支持', () {
      final Map<String, ThirdPartyConnectorDef> byId =
          <String, ThirdPartyConnectorDef>{
        for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog)
          def.id: def,
      };
      expect(byId['github']!.canConnect, isTrue);
      expect(byId['crosswalk']!.canConnect, isTrue);
      expect(byId['google-workspace']!.canConnect, isTrue);
      expect(byId['notion']!.canConnect, isTrue);
      expect(byId['slack']!.canConnect, isTrue);
      // agent 产品不在连接器目录: Gemini/Antigravity/Manus/Cue 移到
      // Agents 页「可连接的 agent」入口。连接器页只留第三方应用。
      expect(byId.keys.toSet(), <String>{
        'github',
        'google-workspace',
        'gmail',
        'notion',
        'slack',
        'crosswalk',
        'discord',
        'telegram',
        'whatsapp',
        'zoom',
        'microsoft-365',
        'outlook',
        'microsoft-teams',
      });
      // 通讯类第 1 批: 全部官方路真连, 无即将支持占位;
      // 没有合规官方 logo 资产就不放 (页面默认图标)。
      for (final String id in <String>[
        'discord',
        'telegram',
        'whatsapp',
        'zoom',
        'microsoft-365',
        'outlook',
        'microsoft-teams',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.logoAsset, isNull, reason: id);
        expect(byId[id]!.keyHelp, contains('不会发给 Hub'), reason: id);
      }
      expect(byId['discord']!.keyHelp, contains('discord.com/developers'));
      expect(byId['discord']!.keyHelp, contains('不要粘贴个人账号 token'));
      expect(byId['telegram']!.keyHelp, contains('@BotFather'));
      expect(byId['telegram']!.keyHelp, contains('连的是 Bot 不是个人账号'));
      expect(byId['whatsapp']!.keyHelp, contains('Meta 官方 WhatsApp Cloud API'));
      expect(byId['whatsapp']!.keyHelp, contains('不是个人 WhatsApp'));
      expect(
        byId['whatsapp']!.keyHint,
        'phone_number_id:access_token',
      );
      expect(byId['zoom']!.keyHelp, contains('marketplace.zoom.us'));
      expect(byId['zoom']!.keyHelp, contains('user:read:admin'));
      expect(byId['zoom']!.keyHelp, contains('user:read:user'));
      expect(byId['microsoft-365']!.keyHelp, contains('User.Read'));
      // B3: 探针只证明 Mail.ReadBasic, 文案不宣称能读正文。
      expect(byId['outlook']!.keyHint, contains('Mail.ReadBasic'));
      expect(byId['outlook']!.keyHelp, contains('Mail.ReadBasic'));
      expect(byId['outlook']!.keyHelp, contains('不证明能读邮件正文'));
      expect(byId['microsoft-teams']!.keyHelp, contains('Team.ReadBasic.All'));
      expect(byId['microsoft-teams']!.keyHelp, contains('工作/学校账号'));
      // Gmail: 网页 OAuth 一键登录 + 官方 logo + 只读明示。
      expect(byId['gmail']!.googleSignIn, isTrue);
      expect(byId['gmail']!.googleScope, contains('gmail.readonly'));
      expect(byId['gmail']!.googleScope, isNot(contains('drive')));
      expect(byId['gmail']!.logoAsset, 'assets/connectors/logo-gmail.png');
      expect(byId['gmail']!.keyHelp, contains('只申请 Gmail 只读'));
      expect(byId['gmail']!.keyHelp, contains('agent 还不能经 Octopus 读邮件'));
      for (final String agentId in <String>[
        'gemini',
        'antigravity',
        'manus',
        'cue',
      ]) {
        expect(byId.containsKey(agentId), isFalse, reason: agentId);
        expect(connectableAgentById(agentId), isNotNull, reason: agentId);
      }
      // Gemini API 密钥旧定义只留已存密钥清理, 不进目录, 不是本体连接。
      expect(geminiApiKeyDef.canConnect, isTrue);
      expect(geminiApiKeyDef.logoAsset, 'assets/vendor/logo-gemini.png');
      expect(byId['google-workspace']!.canConnect, isTrue);
      expect(byId['notion']!.canConnect, isTrue);
      expect(byId['slack']!.canConnect, isTrue);
      expect(byId['notion']!.keyHelp, contains('my-integrations'));
      expect(byId['slack']!.keyHelp, contains('api.slack.com/apps'));
      expect(byId['google-workspace']!.keyHelp, contains('OAuth'));
    });
  });

  test('已移除连接器的本机残留密钥被清理', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.magpie.accounts'] =
        '[{"id":"acct-1","label":"3 个模型"}]';
    secrets.values['third_party_connector.magpie.account.acct-1.key'] = 'k1';
    secrets.values['third_party_connector.magpie.key'] = 'legacy-k';
    secrets.values['third_party_connector.magpie.base_url'] =
        'http://127.0.0.1:8321';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
    );
    final List<ThirdPartyConnection> list = await store.listConnections();
    expect(list.map((c) => c.def.id), isNot(contains('magpie')));
    expect(
      secrets.values.keys.where((k) => k.contains('magpie')),
      isEmpty,
    );
  });

  test('已移除连接器索引损坏时孤儿密钥也被清理', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.magpie.accounts'] = '[{"id":';
    secrets.values['third_party_connector.magpie.account.acct-1.key'] = 'k1';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
    );
    await store.listConnections();
    expect(
      secrets.values.keys.where((k) => k.contains('magpie')),
      isEmpty,
    );
  });

  group('连接与断开', () {
    test('校验通过才落盘, 状态可见, 断开删密钥', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            def.id == 'crosswalk' ? 'fleet-room' : null,
      );
      final ThirdPartyConnectorDef crosswalk = thirdPartyDefById('crosswalk')!;

      List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'crosswalk').connected,
        isFalse,
      );

      final ThirdPartyConnection connected = await store.connect(
        crosswalk,
        '  test-key-123  ',
      );
      expect(connected.connected, isTrue);
      expect(connected.accountLabel, 'fleet-room');
      expect(await store.readKey('crosswalk'), 'test-key-123');

      list = await store.listConnections();
      final ThirdPartyConnection shown = list.firstWhere(
        (c) => c.def.id == 'crosswalk',
      );
      expect(shown.connected, isTrue);
      expect(shown.accountLabel, 'fleet-room');
      expect(shown.connectedAt, isNotNull);

      await store.disconnect(crosswalk);
      expect(await store.readKey('crosswalk'), isNull);
      expect(
        secrets.values.keys.where((k) => k.contains('crosswalk')),
        isEmpty,
      );
      list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'crosswalk').connected,
        isFalse,
      );
    });

    test('校验失败不保存密钥, 报错不带密钥', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async {
          throw const ThirdPartyConnectException('Crosswalk 拒绝了这个密钥');
        },
      );
      await expectLater(
        store.connect(thirdPartyDefById('crosswalk')!, 'secret-xyz'),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('secret-xyz')),
          ),
        ),
      );
      expect(secrets.values, isEmpty);
    });

    test('空密钥拒绝连接', () async {
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: _MemorySecretStore(),
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            null,
      );
      await expectLater(
        store.connect(thirdPartyDefById('github')!, '   '),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });

    test('同一连接器多账号: 第二个不覆盖第一个, 独立断开', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final Map<String, String> labels = <String, String>{
        'key-a': 'octo-a',
        'key-b': 'octo-b',
        'key-a2': 'octo-a',
      };
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            labels[key],
      );
      final ThirdPartyConnectorDef github = thirdPartyDefById('github')!;
      await store.connect(github, 'key-a');
      ThirdPartyConnection conn = await store.connect(github, 'key-b');
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts.map((a) => a.accountLabel),
        containsAll(<String>['octo-a', 'octo-b']),
      );
      final String idA =
          conn.accounts.firstWhere((a) => a.accountLabel == 'octo-a').accountId;
      final String idB =
          conn.accounts.firstWhere((a) => a.accountLabel == 'octo-b').accountId;
      expect(await store.readKey('github', accountId: idA), 'key-a');
      expect(await store.readKey('github', accountId: idB), 'key-b');

      // 同一账号重连只更新自己的密钥, 不新增条目。
      conn = await store.connect(github, 'key-a2');
      expect(conn.accounts.length, 2);
      expect(await store.readKey('github', accountId: idA), 'key-a2');
      expect(await store.readKey('github', accountId: idB), 'key-b');

      // 独立断开一个, 另一个还在。
      await store.disconnectAccount(github, idA);
      final List<ThirdPartyConnection> list = await store.listConnections();
      final ThirdPartyConnection shown =
          list.firstWhere((c) => c.def.id == 'github');
      expect(shown.accounts.single.accountLabel, 'octo-b');
      expect(await store.readKey('github', accountId: idA), isNull);
      expect(await store.readKey('github'), 'key-b');
    });

    test('旧单账号记录迁移为一个账号, 再连第二个不丢旧的', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.github.key'] = 'legacy-key';
      secrets.values['third_party_connector.github.label'] = 'old-octo';
      secrets.values['third_party_connector.github.connected_at'] =
          DateTime.now().toIso8601String();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            'new-octo',
      );
      List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list
            .firstWhere((c) => c.def.id == 'github')
            .accounts
            .single
            .accountLabel,
        'old-octo',
      );
      expect(await store.readKey('github'), 'legacy-key');
      final ThirdPartyConnection conn =
          await store.connect(thirdPartyDefById('github')!, 'new-key');
      expect(conn.accounts.length, 2);
      expect(await store.readKey('github', accountId: 'legacy'), 'legacy-key');
      list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'github').accounts.length,
        2,
      );
    });
  });

  test('Gemini 移出目录后已存密钥仍读得回 (readKey 回退)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          '可用模型 3 个',
    );
    expect(thirdPartyDefById('gemini'), isNull);
    await store.connect(geminiApiKeyDef, 'gemini-test-key');
    expect(await store.readKey('gemini'), 'gemini-test-key');
    expect((await store.connectionFor(geminiApiKeyDef)).connected, isTrue);
    await store.disconnect(geminiApiKeyDef);
    expect(await store.readKey('gemini'), isNull);
  });

  group('Gemini 旧密钥清理: 索引损坏仍可达可删 (F1)', () {
    // 每种坏索引都种一把 per-account 密钥 + 旧单账号键: 清理判定
    // (hasStoredResidue) 必须为真, disconnect 后 gemini 键清零。
    final Map<String, String> corruptIndexes = <String, String>{
      '截断 JSON': '[{"id":"acct-1","label":"a"',
      '非 List 字符串': '"acct-1"',
      '非 List 数字': '123',
      '非 List 对象': '{"id":"acct-1"}',
      'List 全非 Map': '["x", 1, null]',
      '空 List 但有孤儿密钥': '[]',
    };
    corruptIndexes.forEach((String name, String rawIndex) {
      test(name, () async {
        final _MemorySecretStore secrets = _MemorySecretStore();
        secrets.values['third_party_connector.gemini.accounts'] = rawIndex;
        secrets.values['third_party_connector.gemini.account.acct-1.key'] =
            'orphan-key';
        secrets.values['third_party_connector.gemini.key'] = 'legacy-key';
        secrets.values['third_party_connector.gemini.label'] = 'old';
        final ThirdPartyConnectorStore store =
            ThirdPartyConnectorStore(secrets: secrets);
        final ThirdPartyConnection conn =
            await store.connectionFor(geminiApiKeyDef);
        expect(conn.connected, isFalse, reason: name);
        expect(conn.hasStoredResidue, isTrue, reason: name);
        await store.disconnect(geminiApiKeyDef);
        expect(
          secrets.values.keys.where((String k) => k.contains('gemini')),
          isEmpty,
          reason: name,
        );
        final ThirdPartyConnection after =
            await store.connectionFor(geminiApiKeyDef);
        expect(after.hasStoredResidue, isFalse, reason: name);
      });
    });

    test('List 含非 Map 但有有效账号: 已连接, disconnect 清零', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.gemini.accounts'] =
          '["x", {"id":"acct-1","label":"a"}, 1]';
      secrets.values['third_party_connector.gemini.account.acct-1.key'] = 'k1';
      secrets.values['third_party_connector.gemini.account.acct-9.key'] =
          'orphan';
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      final ThirdPartyConnection conn =
          await store.connectionFor(geminiApiKeyDef);
      expect(conn.connected, isTrue);
      expect(conn.accounts.single.accountId, 'acct-1');
      await store.disconnect(geminiApiKeyDef);
      expect(
        secrets.values.keys.where((String k) => k.contains('gemini')),
        isEmpty,
      );
    });

    test('无任何记录: 无残留, 清理区不显示', () async {
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: _MemorySecretStore());
      final ThirdPartyConnection conn =
          await store.connectionFor(geminiApiKeyDef);
      expect(conn.connected, isFalse);
      expect(conn.hasStoredResidue, isFalse);
    });
  });

  group('账号标识解析', () {
    test('GitHub login / Crosswalk 字段', () {
      expect(githubAccountLabel(<String, Object>{'login': 'octo'}), 'octo');
      expect(githubAccountLabel(<String, Object>{'id': 1}), isNull);
      expect(githubAccountLabel('nope'), isNull);
      expect(
        crosswalkAccountLabel(<String, Object>{'account': 'fleet'}),
        'fleet',
      );
      expect(
        crosswalkAccountLabel(<String, Object>{
          'user': <String, Object>{'name': 'zixwei'},
        }),
        'zixwei',
      );
      expect(crosswalkAccountLabel(<String, Object>{'text': 'hi'}), isNull);
    });

    test('Notion / Slack / Google 标识解析', () {
      expect(
        notionAccountLabel(<String, Object>{'name': 'Fleet Bot'}),
        'Fleet Bot',
      );
      expect(
        notionAccountLabel(<String, Object>{
          'bot': <String, Object>{'workspace_name': 'My WS'},
        }),
        'My WS',
      );
      expect(
        slackAccountLabel(<String, Object>{
          'ok': true,
          'team': 'Fleet',
          'user': 'octo',
        }),
        'Fleet · octo',
      );
      expect(
        slackAccountLabel(<String, Object>{'ok': false, 'error': 'x'}),
        isNull,
      );
      expect(
        googleAccountLabel(<String, Object>{'email': 'a@example.com'}),
        'a@example.com',
      );
    });

    test('通讯类标识解析 (Discord/Telegram/WhatsApp/Zoom/Microsoft)', () {
      expect(
        discordAccountLabel(<String, Object>{
          'id': '123456789',
          'username': 'fleetbot',
          'bot': true,
        }),
        'fleetbot',
      );
      // B1: 个人账号形状 (bot:false/缺失) 与 Bearer 前缀一律拒绝。
      expect(
        discordAccountLabel(<String, Object>{
          'id': '123456789',
          'username': 'realperson',
          'bot': false,
        }),
        isNull,
      );
      expect(
        discordAccountLabel(
            <String, Object>{'id': '123456789', 'username': 'realperson'}),
        isNull,
      );
      expect(discordAuthorization('tok'), 'Bot tok');
      expect(discordAuthorization('Bot tok'), 'Bot tok');
      expect(discordAuthorization('bot tok'), 'Bot tok');
      expect(discordAuthorization('Bot bot tok'), 'Bot tok');
      expect(
        () => discordAuthorization('Bot'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(normalizeBearerToken('Bearer'), '');
      expect(
        () => discordAuthorization('Bearer tok'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        () => discordAuthorization('bearer tok'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        telegramAccountLabel(<String, Object>{
          'ok': true,
          'result': <String, Object>{
            'id': 123456,
            'is_bot': true,
            'username': 'fleet_bot',
          },
        }),
        '@fleet_bot',
      );
      expect(
        telegramAccountLabel(<String, Object>{'ok': false}),
        isNull,
      );
      expect(
        whatsappAccountLabel(
          <String, Object>{
            'id': '1234567890',
            'verified_name': 'Fleet Shop',
            'display_phone_number': '+1 555-0100',
          },
          expectedPhoneNumberId: '1234567890',
        ),
        'Fleet Shop · +1 555-0100',
      );
      // 返回 id 与请求不一致 = 账号错绑, 拒绝。
      expect(
        whatsappAccountLabel(
          <String, Object>{
            'id': '9999999999',
            'display_phone_number': '+1 555-0100',
          },
          expectedPhoneNumberId: '1234567890',
        ),
        isNull,
      );
      expect(
        zoomAccountLabel(
            <String, Object>{'id': 'z1', 'email': 'a@example.com'}),
        'a@example.com',
      );
      // Zoom 只有 id 无 email 应成功, label 回退 id。
      expect(zoomAccountLabel(<String, Object>{'id': 'z1'}), 'z1');
      expect(
        microsoftAccountLabel(<String, Object?>{
          'id': 'u1',
          'mail': null,
          'userPrincipalName': 'a@contoso.com',
          'displayName': 'A',
        }),
        'a@contoso.com',
      );
    });

    test('WhatsApp 复合凭据解析: 数字 ID + 令牌, 格式不对拒绝', () {
      final ({String phoneNumberId, String accessToken})? parsed =
          parseWhatsAppCredential('1234567890:EAA-token');
      expect(parsed!.phoneNumberId, '1234567890');
      expect(parsed.accessToken, 'EAA-token');
      expect(parseWhatsAppCredential('EAA-token'), isNull);
      expect(parseWhatsAppCredential('abc:EAA-token'), isNull);
      expect(parseWhatsAppCredential('1234567890:'), isNull);
      expect(parseWhatsAppCredential(':EAA-token'), isNull);
      expect(
        parseWhatsAppCredential('1234567890:Bearer EAA-token')!.accessToken,
        'EAA-token',
      );
      expect(parseWhatsAppCredential('1234567890:EAA\ntoken'), isNull);
    });
  });

  group('官方校验 (假 HTTP 层)', () {
    test('Discord: Bot 前缀打官方 /users/@me', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'discord.com/api/v10/users/@me': (
            200,
            <String, Object?>{
              'id': '123456789',
              'username': 'fleetbot',
              'bot': true,
            },
          ),
        },
      );
      final String? label = await verifyThirdPartyKey(
        thirdPartyDefById('discord')!,
        'discord-secret',
        dio: _scriptedDio(adapter),
      );
      expect(label, 'fleetbot');
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bot discord-secret',
      );
    });

    test('Telegram: 官方 Bot API getMe, 格式不对不发请求', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.telegram.org/bot123456:AA-secret/getMe': (
            200,
            <String, Object?>{
              'ok': true,
              'result': <String, Object>{
                'id': 123456,
                'is_bot': true,
                'username': 'fleet_bot',
              },
            },
          ),
        },
      );
      final String? label = await verifyThirdPartyKey(
        thirdPartyDefById('telegram')!,
        '123456:AA-secret',
        dio: _scriptedDio(adapter),
      );
      expect(label, '@fleet_bot');
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('telegram')!,
          'not a token',
          dio: _scriptedDio(adapter),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(adapter.requests.length, 1);
    });

    test('WhatsApp: Cloud API 号码节点, 令牌只进 Bearer 头', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.facebook.com/v26.0/1234567890': (
            200,
            <String, Object?>{
              'id': '1234567890',
              'verified_name': 'Fleet Shop',
              'display_phone_number': '+1 555-0100',
            },
          ),
        },
      );
      final String? label = await verifyThirdPartyKey(
        thirdPartyDefById('whatsapp')!,
        '1234567890:EAA-secret',
        dio: _scriptedDio(adapter),
      );
      expect(label, 'Fleet Shop · +1 555-0100');
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bearer EAA-secret',
      );
      expect(
        adapter.requests.single.uri.toString(),
        isNot(contains('EAA-secret')),
      );
      // 格式不对: 不发请求, 报错不回显输入。
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('whatsapp')!,
          'EAA-secret',
          dio: _scriptedDio(adapter),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('EAA-secret')),
          ),
        ),
      );
      expect(adapter.requests.length, 1);
    });

    test('Zoom: OAuth Bearer 打 /v2/users/me, 401 报过期', () async {
      final _ScriptedAdapter ok = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (
            200,
            <String, Object?>{'id': 'z1', 'email': 'a@example.com'},
          ),
        },
      );
      expect(
        await verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'zoom-secret',
          dio: _scriptedDio(ok),
        ),
        'a@example.com',
      );
      expect(ok.requests.single.headers['Authorization'], 'Bearer zoom-secret');
      final _ScriptedAdapter expired = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (401, <String, Object?>{}),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'zoom-secret',
          dio: _scriptedDio(expired),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(contains('1 小时过期'), isNot(contains('zoom-secret'))),
          ),
        ),
      );
    });

    test('Microsoft 365/Outlook/Teams: Graph /me + 服务权限探针', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (
            200,
            <String, Object?>{'id': 'inbox1', 'displayName': 'Inbox'},
          ),
          'graph.microsoft.com/v1.0/me/joinedTeams': (
            200,
            <String, Object?>{'value': <Object?>[]},
          ),
        },
      );
      for (final String id in <String>[
        'microsoft-365',
        'outlook',
        'microsoft-teams',
      ]) {
        expect(
          await verifyThirdPartyKey(
            thirdPartyDefById(id)!,
            'graph-secret',
            dio: _scriptedDio(adapter),
          ),
          'a@contoso.com',
          reason: id,
        );
      }
      final List<String> paths = adapter.requests
          .map((RequestOptions r) => r.uri.path)
          .toList();
      expect(paths, contains('/v1.0/me/mailFolders/inbox'));
      expect(paths, contains('/v1.0/me/joinedTeams'));
      // 只有 User.Read 的令牌连 Outlook: 探针 403, 报缺 Mail.ReadBasic。
      final _ScriptedAdapter noMail = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (
            403,
            <String, Object?>{},
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('outlook')!,
          'graph-secret',
          dio: _scriptedDio(noMail),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(
              contains('Mail.ReadBasic'),
              isNot(contains('graph-secret')),
            ),
          ),
        ),
      );
    });

    test('B1/B2: 200 身份未确认一律拒绝且不落盘 (7 家)', () async {
      // 每家给一组 200 坏形状: 空对象/数组/HTML/error/类型错。
      final Map<String, List<Object?>> badBodies =
          <String, List<Object?>>{
        'discord': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>login</html>',
          <String, Object?>{
            'id': '1',
            'username': 'realperson',
            'bot': false,
          },
          <String, Object?>{'id': '1', 'username': 'x'},
          <String, Object?>{'username': 'x', 'bot': true},
          <String, Object?>{'id': 1, 'username': 'x', 'bot': true},
          <String, Object?>{
            'message': '401: Unauthorized',
            'code': 0,
          },
        ],
        'telegram': <Object?>[
          <String, Object?>{'ok': true, 'result': 'fleet_bot'},
          <String, Object?>{'ok': true, 'result': <String, Object?>{}},
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{
              'id': 1,
              'is_bot': false,
              'username': 'x',
            },
          },
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{'is_bot': true, 'username': 'x'},
          },
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{
              'id': '1',
              'is_bot': true,
              'username': 'x',
            },
          },
          <Object?>[],
          '<html>oops</html>',
        ],
        'whatsapp': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{
            'error': <String, Object?>{'code': 190, 'message': 'bad'},
          },
          // id 与请求号码不一致 (错绑)。
          <String, Object?>{
            'id': '9999999999',
            'display_phone_number': '+1 555-0100',
          },
          // id 一致但无展示字段。
          <String, Object?>{'id': '1234567890'},
          <String, Object?>{
            'id': 1234567890,
            'display_phone_number': '+1 555-0100',
          },
        ],
        'zoom': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{'code': 124, 'message': 'Invalid token'},
          <String, Object?>{'email': 'a@example.com'},
          <String, Object?>{'id': ''},
          <String, Object?>{'id': 42, 'email': 'a@example.com'},
        ],
        'microsoft-365': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{
            'error': <String, Object?>{'code': 'InvalidAuthenticationToken'},
          },
          <String, Object?>{'mail': 'a@contoso.com'},
          <String, Object?>{'id': 'u1'},
          <String, Object?>{'id': 1, 'mail': 'a@contoso.com'},
        ],
      };
      final Map<String, String> routes = <String, String>{
        'discord': 'discord.com/api/v10/users/@me',
        'telegram': 'api.telegram.org/bot123456:AA-secret/getMe',
        'whatsapp': 'graph.facebook.com/v26.0/1234567890',
        'zoom': 'api.zoom.us/v2/users/me',
        'microsoft-365': 'graph.microsoft.com/v1.0/me',
      };
      final Map<String, String> keys = <String, String>{
        'discord': 'discord-secret',
        'telegram': '123456:AA-secret',
        'whatsapp': '1234567890:EAA-secret',
        'zoom': 'zoom-secret',
        'microsoft-365': 'graph-secret',
      };
      for (final MapEntry<String, List<Object?>> entry in badBodies.entries) {
        for (final Object? body in entry.value) {
          final _ScriptedAdapter adapter =
              _ScriptedAdapter(<String, (int, Object?)>{
            routes[entry.key]!: (200, body),
          });
          await expectLater(
            verifyThirdPartyKey(
              thirdPartyDefById(entry.key)!,
              keys[entry.key]!,
              dio: _scriptedDio(adapter),
            ),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '${entry.key} body=$body',
          );
        }
      }
      // Outlook/Teams: /me 合法但探针 200 坏形状同样拒绝。
      for (final Object? probeBody in <Object?>[
        <String, Object?>{},
        <Object?>[],
        '<html>oops</html>',
        <String, Object?>{
          'error': <String, Object?>{'code': 'ErrorAccessDenied'},
        },
        <String, Object?>{'displayName': 'Inbox'},
        <String, Object?>{'id': 'inbox1'},
      ]) {
        final _ScriptedAdapter adapter =
            _ScriptedAdapter(<String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (200, probeBody),
        });
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById('outlook')!,
            'graph-secret',
            dio: _scriptedDio(adapter),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: 'outlook probe=$probeBody',
        );
      }
      for (final Object? probeBody in <Object?>[
        <String, Object?>{},
        <Object?>[],
        '<html>oops</html>',
        <String, Object?>{
          'error': <String, Object?>{'code': 'ErrorAccessDenied'},
        },
        <String, Object?>{'value': 'team'},
        <String, Object?>{
          'value': <Object?>[42],
        },
      ]) {
        final _ScriptedAdapter adapter =
            _ScriptedAdapter(<String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/joinedTeams': (200, probeBody),
        });
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById('microsoft-teams')!,
            'graph-secret',
            dio: _scriptedDio(adapter),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: 'teams probe=$probeBody',
        );
      }
      // 身份未确认不落盘: store 连接失败后密钥库为空。
      final _MemorySecretStore secrets = _MemorySecretStore();
      final _ScriptedAdapter adapter =
          _ScriptedAdapter(<String, (int, Object?)>{
        'discord.com/api/v10/users/@me': (
          200,
          <String, Object?>{
            'id': '1',
            'username': 'realperson',
            'bot': false,
          },
        ),
      });
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) =>
            verifyThirdPartyKey(def, key, dio: _scriptedDio(adapter)),
      );
      await expectLater(
        store.connect(thirdPartyDefById('discord')!, 'discord-secret'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);
    });

    test('次要: 令牌归一化/控制字符/Zoom 403/WhatsApp 190/label 净化', () async {
      // Discord Bearer 前缀不发请求直接拒绝。
      final _ScriptedAdapter discord = _ScriptedAdapter(
        <String, (int, Object?)>{},
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('discord')!,
          'Bearer personal-token',
          dio: _scriptedDio(discord),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(discord.requests, isEmpty);
      // 控制字符显式预检, 不发请求。
      for (final (String, String) c in <(String, String)>[
        ('discord', 'tok\nen'),
        ('zoom', 'tok\ren'),
        ('microsoft-365', 'tok\x00en'),
        ('whatsapp', '1234567890:EAA\ntoken'),
      ]) {
        final _ScriptedAdapter a =
            _ScriptedAdapter(<String, (int, Object?)>{});
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById(c.$1)!,
            c.$2,
            dio: _scriptedDio(a),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: c.$1,
        );
        expect(a.requests, isEmpty, reason: c.$1);
      }
      // Zoom/MS 误粘 Bearer 前缀归一化, 不叠前缀。
      final _ScriptedAdapter zoom = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (
            200,
            <String, Object?>{'id': 'z1'},
          ),
        },
      );
      expect(
        await verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'bearer zoom-secret',
          dio: _scriptedDio(zoom),
        ),
        'z1',
      );
      expect(zoom.requests.single.headers['Authorization'], 'Bearer zoom-secret');
      final _ScriptedAdapter graph = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
        },
      );
      await verifyThirdPartyKey(
        thirdPartyDefById('microsoft-365')!,
        'Bearer graph-secret',
        dio: _scriptedDio(graph),
      );
      expect(
        graph.requests.single.headers['Authorization'],
        'Bearer graph-secret',
      );
      // Zoom 403 报缺 scope, 不误报过期。
      final _ScriptedAdapter zoom403 = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (403, <String, Object?>{}),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'zoom-secret',
          dio: _scriptedDio(zoom403),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(
              contains('user:read:admin'),
              contains('user:read:user'),
              isNot(contains('1 小时过期')),
            ),
          ),
        ),
      );
      // WhatsApp 400 code 190 指向令牌无效/过期。
      final _ScriptedAdapter wa190 = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.facebook.com/v26.0/1234567890': (
            400,
            <String, Object?>{
              'error': <String, Object?>{'code': 190, 'message': 'expired'},
            },
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('whatsapp')!,
          '1234567890:EAA-secret',
          dio: _scriptedDio(wa190),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(contains('令牌无效或已过期'), isNot(contains('EAA-secret'))),
          ),
        ),
      );
      // label 净化: 控制字符/RTL override 去掉, 超长截断 80。
      expect(sanitizeAccountLabel('a\x00b\u202Ec\u2066d'), 'a bcd');
      expect(sanitizeAccountLabel('\u202E\x01'), isNull);
      expect(sanitizeAccountLabel('x' * 200)!.length, 80);
      expect(
        discordAccountLabel(<String, Object>{
          'id': '1',
          'username': 'bot\u202Ename',
          'bot': true,
        }),
        'botname',
      );
    });

    test('Slack 已有核对: auth.test ok:false 即拒绝 (HTTP 200 也不放行)', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'slack.com/api/auth.test': (
            200,
            <String, Object?>{'ok': false, 'error': 'invalid_auth'},
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('slack')!,
          'xoxb-secret',
          dio: _scriptedDio(adapter),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('xoxb-secret')),
          ),
        ),
      );
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bearer xoxb-secret',
      );
    });
  });

  testWidgets('第三方连接区: 连接后可再连接一个账号, 独立断开', (WidgetTester tester) async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    int githubSeq = 0;
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          def.id == 'github' ? 'octo-user-${++githubSeq}' : null,
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          thirdPartyConnectorStoreProvider.overrideWithValue(store),
          customConnectorStoreProvider.overrideWithValue(
            CustomConnectorStore(secrets: _MemorySecretStore()),
          ),
        ],
        child: const MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(child: ThirdPartyConnectorsSection()),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('第三方连接'), findsOneWidget);
    expect(find.text('GitHub'), findsOneWidget);
    expect(find.text('Crosswalk'), findsOneWidget);
    expect(find.text('Google Workspace'), findsOneWidget);
    expect(find.text('Notion'), findsOneWidget);
    expect(find.text('Slack'), findsOneWidget);
    expect(find.text('Discord'), findsOneWidget);
    expect(find.text('Telegram'), findsOneWidget);
    expect(find.text('WhatsApp'), findsOneWidget);
    expect(find.text('Zoom'), findsOneWidget);
    expect(find.text('Microsoft 365'), findsOneWidget);
    expect(find.text('Outlook'), findsOneWidget);
    expect(find.text('Microsoft Teams'), findsOneWidget);
    // agent 产品不在连接器页, 目录里也没有即将支持占位。
    expect(find.text('Gemini'), findsNothing);
    expect(find.text('Antigravity'), findsNothing);
    expect(find.text('Manus'), findsNothing);
    expect(find.text('Cue'), findsNothing);
    expect(find.text('即将支持'), findsNothing);
    expect(find.text('已连接'), findsNothing);

    // 连 GitHub: 点第一个"连接", 填令牌, 校验并连接。
    await tester.tap(find.widgetWithText(FilledButton, '连接').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 GitHub'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField), 'ghp-test-token');
    await tester.tap(find.text('校验并连接'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(find.textContaining('octo-user-1'), findsOneWidget);
    // "已连接"只在卡片头出现一次, 账号行不重复 (主人 2026-12-13)。
    expect(find.text('已连接'), findsOneWidget);
    // 密钥不回显在页面上。
    expect(find.textContaining('ghp-test-token'), findsNothing);
    expect(await store.readKey('github'), 'ghp-test-token');

    // 再连接一个 GitHub 账号, 不覆盖第一个。
    await tester.tap(find.widgetWithText(OutlinedButton, '再连接一个').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('再连接一个 GitHub 账号'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField), 'ghp-second-token');
    await tester.tap(find.text('校验并连接'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('octo-user-1'), findsOneWidget);
    expect(find.textContaining('octo-user-2'), findsOneWidget);
    expect(find.text('已连接 2 个账号'), findsOneWidget);
    expect(find.text('已连接'), findsNothing);

    // 独立断开第一个账号, 第二个还在。
    await tester.tap(find.widgetWithText(OutlinedButton, '断开').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.widgetWithText(FilledButton, '断开'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('octo-user-1'), findsNothing);
    expect(find.textContaining('octo-user-2'), findsOneWidget);
    expect(await store.readKey('github'), 'ghp-second-token');
  });

  group('官方 logo 与自定义连接器', () {
    test('logo: 有资产必是连接器目录下官方资产, 无合规资产不放', () {
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        if (def.logoAsset != null) {
          expect(def.logoAsset, startsWith('assets/connectors/'),
              reason: def.id);
        }
      }
      // 原有六家官方 logo 不回退; 通讯类新条目暂无 logo (默认图标)。
      for (final String id in <String>[
        'github',
        'crosswalk',
        'google-workspace',
        'gmail',
        'notion',
        'slack',
      ]) {
        expect(thirdPartyDefById(id)!.logoAsset, isNotNull, reason: id);
      }
    });

    test('自定义连接器新建/连接/断开/删除, 密钥只存本机', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final CustomConnectorStore store = CustomConnectorStore(
        secrets: secrets,
      );
      final CustomConnector added = await store.add(
        name: '我的服务',
        description: '测试',
        baseUrl: 'https://api.example.com',
        key: 'custom-key-1',
      );
      expect(added.connected, isTrue);
      List<CustomConnector> list = await store.list();
      expect(list.single.name, '我的服务');
      expect(list.single.connected, isTrue);
      expect(await store.readKey(added.id), 'custom-key-1');

      await store.disconnect(added.id);
      list = await store.list();
      expect(list.single.connected, isFalse);
      expect(await store.readKey(added.id), isNull);

      await store.connect(added.id, 'custom-key-2', accountLabel: '工作账号');
      expect((await store.list()).single.connected, isTrue);
      // 再连接一个账号, 两条独立。
      await store.connect(added.id, 'custom-key-3', accountLabel: '个人账号');
      List<CustomConnector> multi = await store.list();
      expect(multi.single.accounts.length, 2);
      expect(
        multi.single.accounts.map((a) => a.accountLabel),
        containsAll(<String>['工作账号', '个人账号']),
      );
      final String firstId = multi.single.accounts.first.accountId;
      await store.disconnect(added.id, accountId: firstId);
      multi = await store.list();
      expect(multi.single.accounts.single.accountLabel, '个人账号');
      expect(await store.readKey(added.id), 'custom-key-3');

      await store.delete(added.id);
      expect(await store.list(), isEmpty);
      expect(await store.readKey(added.id), isNull);
    });

    test('自定义连接器名称必填, 图标过大拒绝', () async {
      final CustomConnectorStore store = CustomConnectorStore(
        secrets: _MemorySecretStore(),
      );
      expect(
        () => store.add(name: '  '),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        () => store.add(
          name: 'x',
          iconBase64: 'a' * (CustomConnectorStore.maxIconBase64Length + 1),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });
  });
}
