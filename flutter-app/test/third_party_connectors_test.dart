import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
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
}

void main() {
  group('目录', () {
    test('GitHub 与 Crosswalk 可真连, 其余标即将支持', () {
      final Map<String, ThirdPartyConnectorDef> byId =
          <String, ThirdPartyConnectorDef>{
        for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog)
          def.id: def,
      };
      expect(byId['github']!.canConnect, isTrue);
      expect(byId['crosswalk']!.canConnect, isTrue);
      expect(byId['google-workspace']!.canConnect, isFalse);
      expect(byId['notion']!.canConnect, isFalse);
      expect(byId['slack']!.canConnect, isFalse);
      // Gemini 云端 agent: API 密钥可真连校验; Antigravity 本地 agent
      // 走本机直连指引, 不填密钥。
      expect(byId['gemini']!.canConnect, isTrue);
      expect(byId['gemini']!.logoAsset, 'assets/connectors/logo-gemini.png');
      expect(byId['antigravity']!.canConnect, isFalse);
      expect(byId['antigravity']!.logoAsset,
          'assets/connectors/logo-antigravity.png');
      expect(byId['cue']!.logoAsset, 'assets/connectors/logo-cue.png');
      expect(byId['manus']!.logoAsset, 'assets/connectors/logo-manus.png');
      expect(byId['magpie']!.canConnect, isTrue);
      expect(byId['magpie']!.defaultBaseUrl, 'http://127.0.0.1:8321');
      expect(byId['magpie']!.keyOptional, isTrue);
    });
  });

  group('连接与断开', () {
    test('校验通过才落盘, 状态可见, 断开删密钥', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key, {String baseUrl = ''}) async =>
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
        verifier: (ThirdPartyConnectorDef def, String key, {String baseUrl = ''}) async {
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

    test('空密钥与即将支持的厂商都拒绝连接', () async {
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: _MemorySecretStore(),
        verifier: (ThirdPartyConnectorDef def, String key, {String baseUrl = ''}) async => null,
      );
      await expectLater(
        store.connect(thirdPartyDefById('github')!, '   '),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      await expectLater(
        store.connect(thirdPartyDefById('google-workspace')!, 'whatever'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });
  });

  group('Magpie 本机网关', () {
    test('无密钥可连, 显示模型数, 地址可改, 断开删记录', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      String? seenUrl;
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key,
            {String baseUrl = ''}) async {
          seenUrl = baseUrl;
          return magpieAccountLabel(<String, Object>{
            'data': <Object>[1, 2, 3],
          });
        },
      );
      final ThirdPartyConnection connected = await store.connect(
        thirdPartyDefById('magpie')!,
        '',
        baseUrl: 'http://127.0.0.1:9000',
      );
      expect(seenUrl, 'http://127.0.0.1:9000');
      expect(connected.connected, isTrue);
      expect(connected.accountLabel, '3 个模型');
      expect(connected.baseUrl, 'http://127.0.0.1:9000');
      final List<ThirdPartyConnection> list = await store.listConnections();
      expect(list.firstWhere((c) => c.def.id == 'magpie').connected, isTrue);
      await store.disconnect(thirdPartyDefById('magpie')!);
      expect(
        secrets.values.keys.where((k) => k.contains('magpie')),
        isEmpty,
      );
    });

    test('非回环地址拒绝连接, 不校验不落盘', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      bool verifierCalled = false;
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key,
            {String baseUrl = ''}) async {
          verifierCalled = true;
          return null;
        },
      );
      for (final String bad in <String>[
        'http://evil.example.com:8321',
        'http://192.168.1.10:8321',
        'http://127.0.0.1.evil.example.com:8321',
        'http://127.0.0.1@evil.example.com:8321',
        'ftp://127.0.0.1:8321',
      ]) {
        await expectLater(
          store.connect(thirdPartyDefById('magpie')!, 'k', baseUrl: bad),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: bad,
        );
      }
      expect(verifierCalled, isFalse);
      expect(secrets.values, isEmpty);
      // 默认校验路径同样拒非回环, 且不发请求。
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('magpie')!,
          'k',
          baseUrl: 'http://evil.example.com:8321',
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });

    test('回环地址校验: 三种本机写法可过, 端口可改', () {
      expect(loopbackBaseUrlError('http://127.0.0.1:8321'), isNull);
      expect(loopbackBaseUrlError('http://localhost:9000'), isNull);
      expect(loopbackBaseUrlError('http://[::1]:8321'), isNull);
      expect(loopbackBaseUrlError('https://LOCALHOST:8321/v1'), isNull);
      expect(loopbackBaseUrlError('127.0.0.1:8321'), isNotNull);
      expect(loopbackBaseUrlError(''), isNotNull);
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
  });

  testWidgets('第三方连接区: 真连入口与即将支持并存, 连接后状态变已连接', (WidgetTester tester) async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key,
              {String baseUrl = ''}) async =>
          def.id == 'github' ? 'octo-user' : null,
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
    // 即将支持: 状态徽标 + 禁用按钮, 不造假已连接。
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

    expect(find.text('已连接'), findsOneWidget);
    expect(find.textContaining('octo-user'), findsOneWidget);
    // 密钥不回显在页面上。
    expect(find.textContaining('ghp-test-token'), findsNothing);
    expect(await store.readKey('github'), 'ghp-test-token');

    // 断开删密钥。
    await tester.tap(find.widgetWithText(OutlinedButton, '断开'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.widgetWithText(FilledButton, '断开'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('已连接'), findsNothing);
    expect(await store.readKey('github'), isNull);
  });

  group('官方 logo 与自定义连接器', () {
    test('目录每家都有官方 logo 资产', () {
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        expect(def.logoAsset, isNotNull, reason: def.id);
        expect(def.logoAsset, startsWith('assets/connectors/'));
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

      await store.connect(added.id, 'custom-key-2');
      expect((await store.list()).single.connected, isTrue);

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
