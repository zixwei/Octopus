import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/memory_page.dart';

/// 假 Hub 记忆接口: 只顶替记忆方法, 记录确认。
class _FakeMemoryApiClient extends ApiClient {
  _FakeMemoryApiClient() : super(authStore: AuthStore());

  List<MemoryEntry> entries = const <MemoryEntry>[
    MemoryEntry(
      memoryId: 'm-1',
      layer: 'shared',
      category: '分工',
      title: '分工',
      content: 'xuse 管 Octopus',
      authorKind: 'agent',
      authorAgentId: 'xuse',
    ),
    MemoryEntry(
      memoryId: 'm-2',
      layer: 'shared',
      title: '重要决定',
      content: '等用户确认',
      authorKind: 'agent',
      authorAgentId: 'muse',
      important: true,
      status: 'pending',
    ),
    MemoryEntry(
      memoryId: 'm-3',
      layer: 'shared',
      title: '旧事实',
      content: '已过期',
      expired: true,
    ),
  ];
  final List<String> confirmedIds = <String>[];
  final List<Map<String, dynamic>> createdBodies = <Map<String, dynamic>>[];

  @override
  Future<MemoryEntry> createMemory(Map<String, dynamic> body) async {
    createdBodies.add(body);
    return const MemoryEntry(memoryId: 'm-new');
  }

  @override
  Future<List<MemoryEntry>> listMemories({
    String layer = '',
    String query = '',
    bool includeArchived = false,
  }) async {
    return entries;
  }

  @override
  Future<MemoryEntry> confirmMemory(String memoryId) async {
    confirmedIds.add(memoryId);
    entries = entries
        .map((MemoryEntry e) => e.memoryId == memoryId
            ? MemoryEntry(
                memoryId: e.memoryId,
                layer: e.layer,
                title: e.title,
                content: e.content,
                status: 'active',
              )
            : e)
        .toList();
    return entries.firstWhere((MemoryEntry e) => e.memoryId == memoryId);
  }
}

Widget _wrap(_FakeMemoryApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: const MaterialApp(home: Scaffold(body: MemoryPage())),
  );
}

void main() {
  testWidgets('记忆页: 三层条目、待确认与过期标记可见', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1280, 720);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final _FakeMemoryApiClient client = _FakeMemoryApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();

    expect(find.text('记忆'), findsWidgets);
    expect(find.text('xuse 管 Octopus'), findsOneWidget);
    expect(find.textContaining('待确认'), findsWidgets);
    expect(find.textContaining('已过期'), findsWidgets);
    expect(find.text('确认'), findsOneWidget);

    await tester.tap(find.text('确认'));
    await tester.pumpAndSettle();
    expect(client.confirmedIds, <String>['m-2']);
  });

  testWidgets('新建临时层: 必填 task_id 且随保存发出', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1280, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final _FakeMemoryApiClient client = _FakeMemoryApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();

    await tester.tap(find.text('记一条'));
    await tester.pumpAndSettle();
    await tester.enterText(
        find.widgetWithText(TextField, '标题'), '任务上下文');
    await tester.enterText(find.widgetWithText(TextField, '内容'), '临时内容');
    await tester.tap(find.text('临时 (单任务)'));
    await tester.pumpAndSettle();
    // 选了临时层才出现 task_id 输入; 不填保存被拦下。
    expect(find.textContaining('task_id'), findsWidgets);
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(client.createdBodies, isEmpty);
    expect(find.text('临时层要填任务编号 task_id'), findsOneWidget);

    await tester.enterText(
        find.byType(TextField).last, 'T-123');
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(client.createdBodies, hasLength(1));
    expect(client.createdBodies.single['layer'], 'ephemeral');
    expect(client.createdBodies.single['task_id'], 'T-123');
  });
}
