import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/secrets_page.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(authStore: AuthStore());

  String? putName;
  List<String>? putAgentIds;
  bool putValueSeen = false;
  String? grantsName;
  List<String>? grantsAgentIds;
  String? deletedName;

  @override
  Future<List<SecretEntry>> listSecrets() async {
    return <SecretEntry>[
      SecretEntry(
        name: 'demo-api-key',
        agentIds: const <String>['xuse'],
        updatedAt: DateTime.utc(2026, 12, 13, 8),
      ),
      const SecretEntry(name: 'ungranted-key'),
    ];
  }

  @override
  Future<List<Agent>> listAgents() async {
    return const <Agent>[
      Agent(agentId: 'xuse', name: 'xuse', status: 'Active'),
      Agent(agentId: 'muse', name: 'muse', status: 'Active'),
    ];
  }

  @override
  Future<SecretEntry> putSecret({
    required String name,
    required String value,
    List<String>? agentIds,
  }) async {
    putName = name;
    putAgentIds = agentIds;
    putValueSeen = value.isNotEmpty;
    return SecretEntry(name: name, agentIds: agentIds ?? const <String>[]);
  }

  @override
  Future<SecretEntry> setSecretGrants(
    String name,
    List<String> agentIds,
  ) async {
    grantsName = name;
    grantsAgentIds = agentIds;
    return SecretEntry(name: name, agentIds: agentIds);
  }

  @override
  Future<void> deleteSecret(String name) async {
    deletedName = name;
  }
}

Widget _wrap(ApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: const MaterialApp(home: Scaffold(body: SecretsPage())),
  );
}

void main() {
  test('SecretEntry.fromJson parses name and grants, carries no value', () {
    final SecretEntry entry = SecretEntry.fromJson(<String, dynamic>{
      'name': 'demo-api-key',
      'agent_ids': <String>['xuse', 'muse'],
      'created_at': '2026-12-13T08:00:00+00:00',
      'updated_at': '2026-12-13T09:00:00+00:00',
    });
    expect(entry.name, 'demo-api-key');
    expect(entry.agentIds, <String>['xuse', 'muse']);
    expect(entry.updatedAt, isNotNull);
  });

  testWidgets('SecretsPage shows names and grants only',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(_FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('密钥库'), findsOneWidget);
    expect(find.text('demo-api-key'), findsOneWidget);
    expect(find.text('ungranted-key'), findsOneWidget);
    expect(find.text('xuse'), findsOneWidget); // granted chip
    expect(find.text('还没授权给任何成员, 谁都取不到。'), findsOneWidget);
    expect(find.text('新增密钥'), findsOneWidget);
  });

  testWidgets('add dialog saves name, value and grants',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新增密钥'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final Finder fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'new-key');
    await tester.enterText(fields.at(1), 'fake-test-value');
    await tester.tap(find.text('muse'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pump();
    // 等对话框退出动画 + 控制器延迟释放 (400ms) 走完, 否则
    // fake async 报 Timer still pending。
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'new-key');
    expect(client.putValueSeen, isTrue);
    expect(client.putAgentIds, <String>['muse']);
  });

  testWidgets('grants dialog replaces the grant set',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('授权').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // xuse starts checked; uncheck it, check muse instead.
    await tester.tap(find.text('xuse').last);
    await tester.pump();
    await tester.tap(find.text('muse'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.grantsName, 'demo-api-key');
    expect(client.grantsAgentIds, <String>['muse']);
  });
}
