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

/// 记录请求并按脚本回 JSON 的假适配器 (校验官方接口形状, 不联网)。
class _RecordingAdapter implements HttpClientAdapter {
  _RecordingAdapter(this.responder);

  final ({int status, Object body}) Function(RequestOptions options)
      responder;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final ({int status, Object body}) r = responder(options);
    return ResponseBody.fromString(
      jsonEncode(r.body),
      r.status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Dio _dioWith(_RecordingAdapter adapter) =>
    Dio(BaseOptions(validateStatus: (int? status) => status != null))
      ..httpClientAdapter = adapter;

void main() {
  group('目录', () {
    test('目录: 旧 6 家 + 第 2 批协作 8 家可真连, Canva 即将支持', () {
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
        'dropbox',
        'airtable',
        'jira',
        'linear',
        'asana',
        'trello',
        'gitlab',
        'figma',
        'canva',
      });
      // 第 2 批协作: 官方 API + 自带令牌可真连; Canva 官方只走
      // OAuth 且需注册应用, 无个人密钥路, 标即将支持不收密钥。
      for (final String id in <String>[
        'dropbox',
        'airtable',
        'jira',
        'linear',
        'asana',
        'trello',
        'gitlab',
        'figma',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        // 品牌 logo 未逐家核准官方合规资产前不放, 页面用默认图标。
        expect(byId[id]!.logoAsset, isNull, reason: id);
        expect(byId[id]!.keyHelp, contains('不会发给 Hub'), reason: id);
      }
      expect(byId['canva']!.canConnect, isFalse);
      expect(byId['canva']!.authKind, ThirdPartyAuthKind.comingSoon);
      expect(byId['canva']!.logoAsset, isNull);
      expect(byId['canva']!.keyHelp, contains('OAuth'));
      expect(byId['canva']!.keyHelp, contains('client secret'));
      expect(byId['dropbox']!.keyHelp, contains('developers/apps'));
      expect(byId['airtable']!.keyHelp, contains('create/tokens'));
      expect(byId['jira']!.keyHelp, contains('atlassian.net|'));
      expect(byId['linear']!.keyHelp, contains('Security & access'));
      expect(byId['asana']!.keyHelp, contains('Manage Developer Apps'));
      expect(byId['trello']!.keyHelp, contains('API Key|Token'));
      expect(byId['gitlab']!.keyHelp, contains('personal_access_tokens'));
      expect(byId['figma']!.keyHelp, contains('Personal access tokens'));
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
  });

test('第 2 批协作标识解析', () {
      expect(
        dropboxAccountLabel(<String, Object>{
          'email': 'a@example.com',
          'name': <String, Object>{'display_name': 'Octo'},
        }),
        'a@example.com',
      );
      expect(
        dropboxAccountLabel(<String, Object>{
          'name': <String, Object>{'display_name': 'Octo'},
        }),
        'Octo',
      );
      expect(
        airtableAccountLabel(<String, Object>{'id': 'usr1'}),
        'usr1',
      );
      expect(
        airtableAccountLabel(
          <String, Object>{'id': 'usr1', 'email': 'a@example.com'},
        ),
        'a@example.com',
      );
      expect(
        jiraAccountLabel(<String, Object>{'displayName': 'Octo'}),
        'Octo',
      );
      expect(
        linearAccountLabel(<String, Object>{
          'data': <String, Object>{
            'viewer': <String, Object>{'email': 'a@example.com'},
          },
        }),
        'a@example.com',
      );
      expect(
        linearAccountLabel(<String, Object>{
          'errors': <Object>[<String, Object>{'message': 'bad key'}],
        }),
        isNull,
      );
      expect(
        asanaAccountLabel(<String, Object>{
          'data': <String, Object>{'name': 'Octo'},
        }),
        'Octo',
      );
      expect(
        trelloAccountLabel(
          <String, Object>{'fullName': 'Octo Cat', 'username': 'octo'},
        ),
        'Octo Cat (@octo)',
      );
      expect(
        gitlabAccountLabel(<String, Object>{'username': 'octo'}),
        'octo',
      );
      expect(
        figmaAccountLabel(<String, Object>{'handle': 'octo'}),
        'octo',
      );
      expect(dropboxAccountLabel('nope'), isNull);
      expect(asanaAccountLabel(<String, Object>{'data': 'nope'}), isNull);
    });

    test('Jira/Trello 整串凭据拆解与主机白名单', () {
      final ({String site, String email, String token})? jira =
          jiraCredentialParts(
        'https://Team-1.atlassian.net/|a@example.com|tok123',
      );
      expect(jira!.site, 'team-1.atlassian.net');
      expect(jira.email, 'a@example.com');
      expect(jira.token, 'tok123');
      // 非 atlassian.net 主机拒绝, 防令牌发去任意主机。
      expect(
        jiraCredentialParts('evil.example.com|a@example.com|tok'),
        isNull,
      );
      expect(
        jiraCredentialParts('team.atlassian.net.evil.com|a@b.co|tok'),
        isNull,
      );
      expect(jiraCredentialParts('team.atlassian.net|tok'), isNull);
      expect(
        jiraCredentialParts('team.atlassian.net|not-email|tok'),
        isNull,
      );
      final ({String apiKey, String token})? trello =
          trelloCredentialParts('key123|tok456');
      expect(trello!.apiKey, 'key123');
      expect(trello.token, 'tok456');
      expect(trelloCredentialParts('onlykey'), isNull);
      expect(trelloCredentialParts('key|'), isNull);
      expect(trelloCredentialParts('a|b|c'), isNull);
    });
  });

  group('第 2 批协作官方校验', () {
    test('各家打官方 whoami 接口, 鉴权头形状正确', () async {
      final Map<String, Object> bodies = <String, Object>{
        'api.dropboxapi.com': <String, Object>{'email': 'db@example.com'},
        'api.airtable.com': <String, Object>{'id': 'usr1'},
        'team.atlassian.net': <String, Object>{'displayName': 'Octo'},
        'api.linear.app': <String, Object>{
          'data': <String, Object>{
            'viewer': <String, Object>{'email': 'lin@example.com'},
          },
        },
        'app.asana.com': <String, Object>{
          'data': <String, Object>{'email': 'as@example.com'},
        },
        'api.trello.com': <String, Object>{'username': 'octo'},
        'gitlab.com': <String, Object>{'username': 'octo'},
        'api.figma.com': <String, Object>{'email': 'fig@example.com'},
      };
      final _RecordingAdapter adapter = _RecordingAdapter(
        (RequestOptions o) =>
            (status: 200, body: bodies[o.uri.host] ?? <String, Object>{}),
      );
      final Dio dio = _dioWith(adapter);
      Future<String?> verify(String id, String key) =>
          verifyThirdPartyKey(thirdPartyDefById(id)!, key, dio: dio);

      expect(await verify('dropbox', 'db-tok'), 'db@example.com');
      expect(await verify('airtable', 'pat-tok'), 'usr1');
      expect(
        await verify('jira', 'team.atlassian.net|a@example.com|jira-tok'),
        'Octo · team.atlassian.net',
      );
      expect(await verify('linear', 'lin_api_x'), 'lin@example.com');
      expect(await verify('asana', 'as-tok'), 'as@example.com');
      expect(await verify('trello', 'trello-key|trello-tok'), 'octo');
      expect(await verify('gitlab', 'glpat-x'), 'octo');
      expect(await verify('figma', 'figd_x'), 'fig@example.com');

      final Map<String, RequestOptions> byHost = <String, RequestOptions>{
        for (final RequestOptions r in adapter.requests) r.uri.host: r,
      };
      expect(
        byHost['api.dropboxapi.com']!.uri.path,
        '/2/users/get_current_account',
      );
      expect(
        byHost['api.dropboxapi.com']!.headers['Authorization'],
        'Bearer db-tok',
      );
      expect(byHost['api.airtable.com']!.uri.path, '/v0/meta/whoami');
      expect(
        byHost['team.atlassian.net']!.uri.path,
        '/rest/api/3/myself',
      );
      expect(
        byHost['team.atlassian.net']!.headers['Authorization'],
        'Basic ${base64Encode(utf8.encode('a@example.com:jira-tok'))}',
      );
      // Linear 个人密钥不加 Bearer 前缀。
      expect(
        byHost['api.linear.app']!.headers['Authorization'],
        'lin_api_x',
      );
      expect(byHost['app.asana.com']!.uri.path, '/api/1.0/users/me');
      // Trello 官方只认 key/token 查询参数。
      expect(
        byHost['api.trello.com']!.uri.queryParameters['key'],
        'trello-key',
      );
      expect(
        byHost['api.trello.com']!.uri.queryParameters['token'],
        'trello-tok',
      );
      expect(byHost['gitlab.com']!.uri.path, '/api/v4/user');
      expect(byHost['api.figma.com']!.uri.path, '/v1/me');
      expect(
        byHost['api.figma.com']!.headers['X-Figma-Token'],
        'figd_x',
      );
    });

    test('401 拒绝且报错不带密钥; Linear GraphQL errors 也拒绝', () async {
      final _RecordingAdapter unauthorized = _RecordingAdapter(
        (RequestOptions o) => (status: 401, body: <String, Object>{}),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('gitlab')!,
          'glpat-secret',
          dio: _dioWith(unauthorized),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('glpat-secret')),
          ),
        ),
      );
      final _RecordingAdapter gqlError = _RecordingAdapter(
        (RequestOptions o) => (
          status: 200,
          body: <String, Object>{
            'errors': <Object>[
              <String, Object>{'message': 'Authentication required'},
            ],
          },
        ),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('linear')!,
          'lin_api_bad',
          dio: _dioWith(gqlError),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });

    test('Jira/Trello 格式不对不发请求; Canva 不能连接不落盘', () async {
      final _RecordingAdapter adapter = _RecordingAdapter(
        (RequestOptions o) => (status: 200, body: <String, Object>{}),
      );
      final Dio dio = _dioWith(adapter);
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('jira')!,
          'just-a-token',
          dio: dio,
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('trello')!,
          'just-a-key',
          dio: dio,
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(adapter.requests, isEmpty);

      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      await expectLater(
        store.connect(thirdPartyDefById('canva')!, 'client-secret-x'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);
      final List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'canva').comingSoon,
        isTrue,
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
    // agent 产品不在连接器页; 第 2 批协作在目录里, Canva 即将支持。
    expect(find.text('Gemini'), findsNothing);
    expect(find.text('Antigravity'), findsNothing);
    expect(find.text('Manus'), findsNothing);
    expect(find.text('Cue'), findsNothing);
    expect(find.text('Dropbox'), findsOneWidget);
    expect(find.text('Canva'), findsOneWidget);
    expect(find.text('即将支持'), findsWidgets);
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
    test('旧 6 家有官方 logo; 新家 logo 未核准前不放, 有则须在资产目录', () {
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        if (def.logoAsset != null) {
          expect(
            def.logoAsset,
            startsWith('assets/connectors/'),
            reason: def.id,
          );
        }
      }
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
