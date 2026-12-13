import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/capability_page.dart';

/// 假 Hub 能力表接口: 记录整表替换。
class _FakeCapabilityApiClient extends ApiClient {
  _FakeCapabilityApiClient() : super(authStore: AuthStore());

  List<CapabilityAgent> agents = const <CapabilityAgent>[
    CapabilityAgent(
      agentId: 'xuse',
      name: 'xuse',
      product: 'Muse',
      presence: 'online',
      selfReported: <String>['代码开发', '吹牛能力'],
      entries: <CapabilityEntry>[
        CapabilityEntry(capability: '代码开发', level: 'primary'),
        CapabilityEntry(capability: '独立复核', level: 'excluded'),
      ],
    ),
    CapabilityAgent(agentId: 'wuse', name: 'wuse'),
  ];
  String? replacedAgentId;
  List<CapabilityEntry>? replacedEntries;

  @override
  Future<List<CapabilityAgent>> listCapabilityTable() async => agents;

  @override
  Future<CapabilityAgent> replaceCapabilityEntries(
    String agentId,
    List<CapabilityEntry> entries,
  ) async {
    replacedAgentId = agentId;
    replacedEntries = entries;
    return CapabilityAgent(agentId: agentId, entries: entries);
  }
}

void main() {
  testWidgets('能力表: 表内条目与自报分开显示, 没填的成员也在',
      (WidgetTester tester) async {
    final _FakeCapabilityApiClient fake = _FakeCapabilityApiClient();
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(fake),
        ],
        child: const MaterialApp(home: CapabilityPage()),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('能力表'), findsWidgets);
    expect(find.text('代码开发 · 擅长'), findsOneWidget);
    expect(find.text('独立复核 · 不接'), findsOneWidget);
    expect(find.textContaining('自报, 未核实: 代码开发、吹牛能力'),
        findsOneWidget);
    expect(find.text('还没记能力, 点右边铅笔填'), findsOneWidget);
  });

  testWidgets('编辑保存走整表替换', (WidgetTester tester) async {
    final _FakeCapabilityApiClient fake = _FakeCapabilityApiClient();
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(fake),
        ],
        child: const MaterialApp(home: CapabilityPage()),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.byIcon(Icons.edit_outlined).first);
    await tester.pumpAndSettle();
    expect(find.text('xuse 的能力'), findsOneWidget);

    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(fake.replacedAgentId, 'xuse');
    expect(fake.replacedEntries!.length, 2);
    expect(fake.replacedEntries!.first.capability, '代码开发');
    expect(fake.replacedEntries!.first.level, 'primary');
  });
}
