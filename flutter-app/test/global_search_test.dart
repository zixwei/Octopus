import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/pages/search_page.dart';

/// 全局搜索页: 一个搜索框, 结果按类型分组, 点进任务详情 / 群聊。
/// Hub 侧隔离与 LIKE 语义在 fleet-kit/tests/test_global_search.py 验,
/// 这里验模型解析、分组渲染、空/错状态和点进详情。

class _FakeSearchApiClient extends ApiClient {
  _FakeSearchApiClient() : super(authStore: AuthStore());

  String? lastQuery;
  Object? searchError;
  GlobalSearchResult result = GlobalSearchResult(
    query: '华东区',
    results: <SearchHit>[
      SearchHit(
        type: 'task',
        id: 'task-1',
        taskId: 'task-1',
        title: '季度报表整理',
        snippet: '请把华东区的销售数据汇总成表',
        status: 'working',
        matchedIn: 'body',
        createdAt: DateTime.utc(2026, 12, 13, 1, 30),
      ),
      SearchHit(
        type: 'task_message',
        id: 'msg-1',
        taskId: 'task-1',
        title: '季度报表整理',
        snippet: '华东区数据已经汇总好了',
        senderAgentId: 'alice',
        createdAt: DateTime.utc(2026, 12, 13, 2, 0),
      ),
      SearchHit(
        type: 'group_message',
        id: 'gm-1',
        chatId: 'gc-1',
        title: '项目群',
        snippet: '华东区的方案大家看一下',
        createdAt: DateTime.utc(2026, 12, 13, 2, 30),
      ),
    ],
    counts: const <String, int>{
      'task': 1,
      'task_message': 1,
      'group_message': 1,
      'file': 0,
    },
    hasMore: const <String, bool>{'task': true},
  );

  @override
  Future<GlobalSearchResult> globalSearch({
    required String query,
    List<String>? types,
    int limit = 20,
  }) async {
    lastQuery = query;
    if (searchError != null) throw searchError!;
    return result;
  }

  @override
  Future<TaskItem> getTask(String id) async => TaskItem(
        taskId: id,
        agentId: 'alice',
        title: '季度报表整理',
        status: 'working',
        createdAt: DateTime.utc(2026, 12, 13, 1, 30),
      );

  @override
  Future<List<TaskMessage>> listTaskMessages(String taskId) async =>
      <TaskMessage>[];

  @override
  Future<List<ArtifactMeta>> listTaskArtifacts(String taskId) async =>
      <ArtifactMeta>[];

  @override
  Future<List<Agent>> listAgents() async => <Agent>[
        const Agent(agentId: 'alice', name: 'ALICE', status: 'Active'),
      ];

  @override
  Future<GroupChat> getGroupChat(String chatId) async => GroupChat(
        chatId: chatId,
        name: '项目群',
        status: 'active',
        members: const <GroupChatMember>[
          GroupChatMember(
            agentId: 'alice',
            name: 'ALICE',
            status: 'member',
            agentStatus: 'Active',
          ),
        ],
      );

  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(String chatId,
          {int? limit}) async =>
      <GroupTimelineEntry>[
        GroupTimelineEntry(
          kind: 'message',
          entryId: 'gm-1',
          groupMessageId: 'gm-1',
          text: '华东区的方案大家看一下',
          createdAt: DateTime.utc(2026, 12, 13, 2, 30),
        ),
      ];
}

Widget _wrap(_FakeSearchApiClient client) {
  return ProviderScope(
    overrides: <Override>[apiClientProvider.overrideWithValue(client)],
    child: const MaterialApp(home: Scaffold(body: SearchPage())),
  );
}

Future<void> _searchFor(WidgetTester tester, String query) async {
  await tester.enterText(find.byKey(const Key('global-search-input')), query);
  // 防抖 300ms 后发请求, 再等结果渲染。
  await tester.pump(const Duration(milliseconds: 350));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 100));
}

void main() {
  group('模型解析 (Hub /search 形状)', () {
    test('结果/计数/has_more, 分组按固定顺序且空组不占位', () {
      final GlobalSearchResult r = GlobalSearchResult.fromJson(
        <String, dynamic>{
          'query': '华东区',
          'results': <dynamic>[
            <String, dynamic>{
              'type': 'group_message',
              'id': 'gm-1',
              'chat_id': 'gc-1',
              'title': '项目群',
              'snippet': '华东区的方案',
              'created_at': '2026-12-13T02:30:00Z',
            },
            <String, dynamic>{
              'type': 'task',
              'id': 'task-1',
              'task_id': 'task-1',
              'title': '季度报表整理',
              'snippet': '华东区数据',
              'matched_in': 'body',
              'status': 'working',
              'created_at': '2026-12-13T01:30:00Z',
            },
          ],
          'counts': <String, dynamic>{'task': 1, 'group_message': 1, 'file': 0},
          'has_more': <String, dynamic>{'task': true, 'file': false},
        },
      );
      expect(r.query, '华东区');
      expect(r.counts['file'], 0);
      expect(r.hasMore['task'], isTrue);
      expect(
        r.grouped.map((MapEntry<String, List<SearchHit>> g) => g.key),
        <String>['task', 'group_message'],
      );
      expect(r.grouped.first.value.single.matchedIn, 'body');
      expect(searchTypeLabel('file'), '文件');
      final SearchHit fileHit = SearchHit.fromJson(<String, dynamic>{
        'type': 'file',
        'id': 'file-1',
        'file_id': 'file-1',
        'title': '华东区报表.txt',
        'name': '华东区报表.txt',
      });
      expect(fileHit.fileId, 'file-1');
      expect(fileHit.displayTitle, '华东区报表.txt');
    });
  });

  testWidgets('一个搜索框: 分组显示任务/任务消息/群聊消息, 点任务进详情', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final _FakeSearchApiClient client = _FakeSearchApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();

    expect(find.textContaining('输入关键词开始搜'), findsOneWidget);
    await _searchFor(tester, '华东区');
    expect(client.lastQuery, '华东区');

    expect(find.text('任务 (1)'), findsOneWidget);
    expect(find.text('任务消息 (1)'), findsOneWidget);
    expect(find.text('群聊消息 (1)'), findsOneWidget);
    // file 组没有结果时不占位。
    expect(find.textContaining('文件 ('), findsNothing);
    expect(find.textContaining('还有更多'), findsOneWidget);
    expect(find.text('请把华东区的销售数据汇总成表'), findsOneWidget);
    expect(find.text('华东区数据已经汇总好了'), findsOneWidget);
    expect(find.text('华东区的方案大家看一下'), findsOneWidget);

    await tester.tap(find.byKey(const Key('search-hit-task-task-1')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    // 任务详情页: 顶栏与正文都带任务标题。
    expect(find.text('季度报表整理'), findsWidgets);
    // A2: 负责人走 identity row, 不再直显 Agent: id。
    expect(
        find.descendant(
            of: find.byType(AgentIdentityRow), matching: find.text('alice')),
        findsOneWidget);
  });

  testWidgets('点群聊消息进群聊详情, 能看到那条消息', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final _FakeSearchApiClient client = _FakeSearchApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await _searchFor(tester, '华东区');

    await tester.tap(find.byKey(const Key('search-hit-group_message-gm-1')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('项目群'), findsWidgets);
    expect(find.text('华东区的方案大家看一下'), findsWidgets);
  });

  testWidgets('没结果与搜索失败都有大白话提示', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 2200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final _FakeSearchApiClient client = _FakeSearchApiClient()
      ..result = const GlobalSearchResult(query: '不存在的词');
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await _searchFor(tester, '不存在的词');
    expect(find.textContaining('没有搜到'), findsOneWidget);

    client.searchError = ApiException.network();
    await _searchFor(tester, '华东区');
    expect(find.textContaining('连不上 Hub'), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);
  });
}
