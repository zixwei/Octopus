import 'package:agent_fleet/core/api_client.dart';
import 'package:agent_fleet/core/auth_store.dart';
import 'package:agent_fleet/core/models.dart';
import 'package:agent_fleet/pages/agents_page.dart';
import 'package:agent_fleet/pages/connectors_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(authStore: AuthStore());

  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      const Agent(
        agentId: 'console',
        name: 'Console Agent',
        endpoint: 'http://127.0.0.1:9000',
        capabilities: <String>['tasks', 'messages'],
        status: 'Active',
        presence: 'online',
      ),
    ];
  }

  @override
  Future<List<Connector>> listConnectors() async {
    return <Connector>[
      const Connector(
        connectorId: 'conn-1',
        vendor: 'test-vendor',
        apiType: 'REST',
        protocolVersion: '1.0',
        sdkVersion: '2.0',
        connectorVersion: '0.1.0',
        authMethod: 'api-key',
        endpoint: 'https://example.invalid/v1',
        testEvidence: 'smoke',
        knownLimits: 'none',
        status: 'Active',
      ),
    ];
  }
}

Widget _wrap(Widget page, ApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: MaterialApp(home: page),
  );
}

void main() {
  testWidgets('AgentsPage renders the agent list', (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('Console Agent'), findsOneWidget);
    expect(find.text('console'), findsOneWidget);
    expect(find.text('Active'), findsOneWidget);
    expect(find.text('online'), findsOneWidget);
    expect(find.text('能力 2'), findsOneWidget);
    // 展开详情行: endpoint 与 capabilities chips。
    await tester.tap(find.text('Console Agent'));
    await tester.pump();
    expect(find.text('http://127.0.0.1:9000'), findsOneWidget);
    expect(find.text('tasks'), findsOneWidget);
    expect(find.text('messages'), findsOneWidget);
  });

  testWidgets('ConnectorsPage renders the connector list',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const ConnectorsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('test-vendor'), findsOneWidget);
    expect(find.text('conn-1'), findsOneWidget);
    expect(find.text('REST'), findsOneWidget);
    expect(find.text('新建连接器'), findsOneWidget);
    // 展开详情行: protocol 与 endpoint。
    await tester.tap(find.text('test-vendor'));
    await tester.pump();
    expect(find.text('https://example.invalid/v1'), findsOneWidget);
  });
}
