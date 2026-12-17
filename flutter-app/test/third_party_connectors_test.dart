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

ThirdPartyVerifiedAccount _v(
  String? label, [
  List<String> identities = const <String>[],
]) => ThirdPartyVerifiedAccount(label: label, identities: identities);

void main() {
  group('目录', () {
    test('目录: 模型 API 真连, 社交官方 OAuth 占位, agent 产品不进', () {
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
        'openai-api',
        'anthropic-api',
        'grok-api',
        'perplexity-api',
        'youtube',
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
      });
      // 第6批模型 API: 只是模型凭据, 不是 agent 本体, 可真连校验。
      for (final String id in <String>[
        'openai-api',
        'anthropic-api',
        'grok-api',
        'perplexity-api',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.description, contains('非 agent 本体'), reason: id);
        expect(byId[id]!.keyHelp, contains('不带历史会话与任务'), reason: id);
        expect(byId[id]!.keyHelp, contains('不会发给 Hub'), reason: id);
        // 无合规官方 logo 资产就不放, 不借 agent 产品 logo。
        expect(byId[id]!.logoAsset, isNull, reason: id);
      }
      // YouTube 复用 Google 官方 OAuth 只读登录。
      expect(byId['youtube']!.canConnect, isTrue);
      expect(byId['youtube']!.googleSignIn, isTrue);
      expect(byId['youtube']!.googleScope, contains('youtube.readonly'));
      expect(byId['youtube']!.googleScope, isNot(contains('gmail')));
      // 社交无官方自带密钥直连路: comingSoon + 官方 OAuth 标注。
      for (final String id in <String>[
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
      ]) {
        expect(byId[id]!.canConnect, isFalse, reason: id);
        expect(byId[id]!.authKind, ThirdPartyAuthKind.comingSoon, reason: id);
        expect(byId[id]!.description, contains('官方 OAuth'), reason: id);
        expect(byId[id]!.keyHelp, contains('不接受粘贴账号密码'), reason: id);
        expect(byId[id]!.logoAsset, isNull, reason: id);
      }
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
      expect(geminiApiKeyDef.labelIsIdentity, isFalse);
      expect(byId['youtube']!.labelIsIdentity, isFalse);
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
            def.id == 'crosswalk' ? _v('fleet-room') : null,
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
            _v(labels[key]),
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
            _v('new-octo'),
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

  test('模型 API 多账号: 同模型数不同密钥不覆盖, 同密钥模型数变化不重复 (F1)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, String> labels = <String, String>{
      'key-a': '可用模型 3 个',
      'key-b': '可用模型 3 个',
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v(labels[key]),
    );
    final ThirdPartyConnectorDef openai = thirdPartyDefById('openai-api')!;
    await store.connect(openai, 'key-a');
    ThirdPartyConnection conn = await store.connect(openai, 'key-b');
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('openai-api', accountId: ids[0]),
        await store.readKey('openai-api', accountId: ids[1]),
      ],
      containsAll(<String>['key-a', 'key-b']),
    );
    labels['key-a'] = '可用模型 5 个';
    conn = await store.connect(openai, 'key-a');
    expect(conn.accounts.length, 2);
    expect(
      conn.accounts.map((a) => a.accountLabel),
      containsAll(<String>['可用模型 5 个', '可用模型 3 个']),
    );
  });

  test('YouTube 一键登录: 无 readonly scope 或校验失败零落盘 (F2)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    bool failVerify = false;
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async {
        if (failVerify) {
          throw const ThirdPartyConnectException('校验失败');
        }
        return _v('My Channel', <String>['youtube-channel:UC-mine']);
      },
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    await expectLater(
      store.connectGoogleTokens(
        youtube,
        accessToken: 'tok',
        secretValue: 'bundle',
        label: 'a@example.com',
        grantedScope: 'openid email profile',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
    failVerify = true;
    await expectLater(
      store.connectGoogleTokens(
        youtube,
        accessToken: 'tok',
        secretValue: 'bundle',
        label: 'a@example.com',
        grantedScope:
            'openid https://www.googleapis.com/auth/youtube.readonly',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
    failVerify = false;
    final ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok',
      secretValue: 'bundle',
      label: 'a@example.com',
      grantedScope:
          'openid https://www.googleapis.com/auth/youtube.readonly',
    );
    expect(conn.connected, isTrue);
    expect(conn.accountLabel, 'a@example.com');
  });

  test('YouTube 粘贴去重认频道 id: 同名不同账号不覆盖, 改名不重复 (F1-a)',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-acct1': _v('Same Name', <String>['youtube-channel:UC-1']),
      'tok-acct2': _v('Same Name', <String>['youtube-channel:UC-2']),
      'tok-acct1-new': _v('Renamed', <String>['youtube-channel:UC-1']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    await store.connect(youtube, 'tok-acct1');
    ThirdPartyConnection conn = await store.connect(youtube, 'tok-acct2');
    // A7: 同名不同频道双存, 第一把令牌不被静默覆盖。
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((ThirdPartyAccount a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('youtube', accountId: ids[0]),
        await store.readKey('youtube', accountId: ids[1]),
      ],
      containsAll(<String>['tok-acct1', 'tok-acct2']),
    );
    // A7b: 同频道改名 + 令牌轮换只更新自己, 不新增死条目。
    conn = await store.connect(youtube, 'tok-acct1-new');
    expect(conn.accounts.length, 2);
    final ThirdPartyAccount renamed = conn.accounts.firstWhere(
      (ThirdPartyAccount a) =>
          a.identities.contains('youtube-channel:UC-1'),
    );
    expect(renamed.accountLabel, 'Renamed');
    expect(
      await store.readKey('youtube', accountId: renamed.accountId),
      'tok-acct1-new',
    );
  });

  test('YouTube 一键 email 为空认频道 id: 同名不同账号不覆盖 (F1-a A7c)',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-1': _v('Same Name', <String>['youtube-channel:UC-1']),
      'tok-2': _v('Same Name', <String>['youtube-channel:UC-2']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    const String scope =
        'openid https://www.googleapis.com/auth/youtube.readonly';
    await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-1',
      secretValue: 'bundle1',
      label: null,
      grantedScope: scope,
    );
    final ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-2',
      secretValue: 'bundle2',
      label: '',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((ThirdPartyAccount a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('youtube', accountId: ids[0]),
        await store.readKey('youtube', accountId: ids[1]),
      ],
      containsAll(<String>['bundle1', 'bundle2']),
    );
  });

  test('YouTube 旧条目无身份: 同令牌重连回填频道 id, 身份定不了新增不覆盖',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    // 旧粘贴条目: 只有频道名 label, 无 identities。
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-old","label":"Old Name"}]';
    secrets.values['third_party_connector.youtube.account.acct-old.key'] =
        'tok-old';
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-old': _v('Old Name', <String>['youtube-channel:UC-old']),
      'tok-unknown': _v('Old Name'),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    ThirdPartyConnection conn = await store.connect(youtube, 'tok-old');
    expect(conn.accounts.length, 1);
    expect(
      conn.accounts.single.identities,
      contains('youtube-channel:UC-old'),
    );
    // 身份定不了 (无频道 id) 且令牌不同: 新增, 不覆盖旧条目。
    conn = await store.connect(youtube, 'tok-unknown');
    expect(conn.accounts.length, 2);
    expect(
      await store.readKey('youtube', accountId: 'acct-old'),
      'tok-old',
    );
  });

  test('YouTube 旧一键 email 条目回填频道 id, 跨路同频道合并 (m4)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-old","label":"a@example.com"}]';
    secrets.values['third_party_connector.youtube.account.acct-old.key'] =
        'bundle-old';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v('My Channel', <String>['youtube-channel:UC-1']),
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok',
      secretValue: 'bundle-new',
      label: 'a@example.com',
      grantedScope:
          'openid https://www.googleapis.com/auth/youtube.readonly',
    );
    expect(conn.accounts.length, 1);
    expect(
      conn.accounts.single.identities,
      containsAll(<String>[
        'email:a@example.com',
        'youtube-channel:UC-1',
      ]),
    );
    // 粘贴路同频道再连: 按频道 id 合并, 不跨路重复。
    conn = await store.connect(youtube, 'tok-paste');
    expect(conn.accounts.length, 1);
    expect(await store.readKey('youtube'), 'tok-paste');
  });

  test('connectVerified 对 YouTube 抛错零落盘 (m1)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store =
        ThirdPartyConnectorStore(secrets: secrets);
    expect(
      () => store.connectVerified(
        thirdPartyDefById('youtube')!,
        'bundle',
        label: 'a@example.com',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
  });

  test('已迁移空 label legacy 同密钥重连不重复 (F1-b)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    // 已迁移: 索引含 legacy 条目 (label 空), 密钥在 per-account
    // 槽, 旧单账号槽已清。
    secrets.values['third_party_connector.crosswalk.accounts'] =
        '[{"id":"legacy"}]';
    secrets.values['third_party_connector.crosswalk.account.legacy.key'] =
        'same-key';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async => _v(null),
    );
    final ThirdPartyConnection conn = await store.connect(
      thirdPartyDefById('crosswalk')!,
      'same-key',
    );
    expect(conn.accounts.length, 1);
    expect(conn.accounts.single.accountId, 'legacy');
    expect(await store.readKey('crosswalk'), 'same-key');
  });

  test('同密钥重复条目重连清理为一条 (m3)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.openai-api.accounts'] =
        '[{"id":"acct-1","label":"可用模型 3 个"},'
        '{"id":"acct-2","label":"可用模型 3 个"}]';
    secrets.values['third_party_connector.openai-api.account.acct-1.key'] =
        'dup-key';
    secrets.values['third_party_connector.openai-api.account.acct-2.key'] =
        'dup-key';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v('可用模型 5 个'),
    );
    final ThirdPartyConnection conn = await store.connect(
      thirdPartyDefById('openai-api')!,
      'dup-key',
    );
    expect(conn.accounts.length, 1);
    expect(conn.accounts.single.accountLabel, '可用模型 5 个');
    expect(
      secrets.values.keys.where(
        (String k) => k.contains('openai-api.account.'),
      ),
      hasLength(1),
    );
  });

  test('Gemini 移出目录后已存密钥仍读得回 (readKey 回退)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v('可用模型 3 个'),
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

  testWidgets('第三方连接区: 连接后可再连接一个账号, 独立断开', (WidgetTester tester) async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    int githubSeq = 0;
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          def.id == 'github' ? _v('octo-user-${++githubSeq}') : null,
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
    // agent 产品不在连接器页; 社交官方 OAuth 占位显示即将支持。
    expect(find.text('Gemini'), findsNothing);
    expect(find.text('Antigravity'), findsNothing);
    expect(find.text('Manus'), findsNothing);
    expect(find.text('Cue'), findsNothing);
    expect(find.text('OpenAI API'), findsOneWidget);
    expect(find.text('YouTube'), findsOneWidget);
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
    test('目录 logo 只用官方资产, 无合规资产不放', () {
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        if (def.logoAsset != null) {
          expect(def.logoAsset, startsWith('assets/connectors/'),
              reason: def.id);
        }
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
  group('第6批官方校验 (假适配器, 不联网)', () {
    Future<({String? label, RequestOptions req})> runVerify(
      String id,
      Object body, {
      int status = 200,
    }) async {
      final _FakeAdapter adapter = _FakeAdapter(body, status: status);
      final Dio dio = Dio()..httpClientAdapter = adapter;
      final ThirdPartyVerifiedAccount? verified = await verifyThirdPartyKey(
        thirdPartyDefById(id)!,
        'test-secret-key',
        dio: dio,
      );
      return (label: verified?.label, req: adapter.last!);
    }

    test('模型 API 四家走官方 models 探活, 密钥只进请求头', () async {
      final Map<String, String> urls = <String, String>{
        'openai-api': 'https://api.openai.com/v1/models',
        'anthropic-api': 'https://api.anthropic.com/v1/models?limit=1000',
        'grok-api': 'https://api.x.ai/v1/models',
        'perplexity-api':
            'https://api.perplexity.ai/orchestrator/v1/models',
      };
      for (final MapEntry<String, String> e in urls.entries) {
        final ({String? label, RequestOptions req}) r = await runVerify(
          e.key,
          <String, Object?>{
            'data': <Object?>[<String, String>{'id': 'm1'}, <String, String>{'id': 'm2'}],
          },
        );
        expect(r.label, '可用模型 2 个', reason: e.key);
        expect(r.req.uri.toString(), e.value, reason: e.key);
        expect(r.req.uri.toString(), isNot(contains('test-secret-key')),
            reason: e.key);
        final String auth = e.key == 'anthropic-api'
            ? '${r.req.headers['x-api-key']}'
            : '${r.req.headers['Authorization']}';
        expect(auth, contains('test-secret-key'), reason: e.key);
      }
      final ({String? label, RequestOptions req}) a = await runVerify(
        'anthropic-api',
        <String, Object?>{'data': <Object?>[]},
      );
      expect(a.req.headers['anthropic-version'], '2023-06-01');
    });

    test('YouTube 粘贴令牌走 channels mine 校验并显示频道名', () async {
      final ({String? label, RequestOptions req}) r = await runVerify(
        'youtube',
        <String, Object?>{
          'items': <Object?>[
            <String, Object?>{
              'id': 'UC-mine',
              'snippet': <String, String>{'title': 'My Channel'},
            },
          ],
        },
      );
      expect(r.label, 'My Channel');
      expect(r.req.uri.host, 'www.googleapis.com');
      expect(r.req.uri.path, '/youtube/v3/channels');
      expect(r.req.uri.queryParameters['mine'], 'true');
      expect(r.req.headers['Authorization'], 'Bearer test-secret-key');
    });

    test('密钥被拒 (401) 抛错且文案不带密钥', () async {
      await expectLater(
        runVerify('openai-api', <String, Object?>{}, status: 401),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('test-secret-key')),
          ),
        ),
      );
    });

    test('社交 comingSoon 不能连接, 校验不发请求', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      for (final String id in <String>[
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
      ]) {
        await expectLater(
          store.connect(thirdPartyDefById(id)!, 'whatever'),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: id,
        );
      }
      expect(secrets.values, isEmpty);
    });

    test('模型列表/频道响应形状不对返回 null 不抛', () {
      expect(modelListAccountLabel(<String, Object?>{'data': 'x'}), isNull);
      expect(modelListAccountLabel(null), isNull);
      expect(youtubeAccountLabel(<String, Object?>{'items': <Object?>[]}),
          isNull);
      expect(youtubeAccountLabel('x'), isNull);
      // 频道 id 是身份, 频道名只是展示; 无 id 时身份为空不猜。
      final ThirdPartyVerifiedAccount withId = youtubeVerifiedAccount(
        <String, Object?>{
          'items': <Object?>[
            <String, Object?>{
              'id': 'UC-1',
              'snippet': <String, String>{'title': 'Same Name'},
            },
          ],
        },
      );
      expect(withId.label, 'Same Name');
      expect(withId.identities, <String>['youtube-channel:UC-1']);
      expect(
        youtubeVerifiedAccount(<String, Object?>{'items': <Object?>[]})
            .identities,
        isEmpty,
      );
    });
  });
}

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this.body, {this.status = 200});

  final Object body;
  final int status;
  RequestOptions? last;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    last = options;
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}
