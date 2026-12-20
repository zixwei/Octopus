import 'dart:async';

import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';
import 'package:octopus/pages/group_chat_pane.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

/// 群聊 v0.1 (docs/group-chat-spec-v0.1.md §7 Flutter) 的 widget / 模型测试。
/// 真机项 (SSE 推入、两端同步、Files sha 对得上) 见 PR 验收清单, 这里覆盖:
/// "+" 菜单、创建对话框过滤与禁用、群聊分区置顶在前、右键 / 长按与 "..." 菜单、
/// 只剩 1 个成员时移出禁用、"转交给…" 只对 completed 可点、@ 选成员、
/// 单聊面板不再把群任务当当前会话、模型防御式解析。

const Agent _console = Agent(agentId: 'console', name: 'Console', status: 'Active');
const Agent _alice = Agent(agentId: 'alice', name: 'ALICE', status: 'Active');
const Agent _bob = Agent(agentId: 'bob', name: 'BOB', status: 'Active');
const Agent _pending = Agent(agentId: 'pend', name: 'PEND', status: 'Pending');
const Agent _suspended = Agent(agentId: 'sus', name: 'SUS', status: 'Suspended');
const List<Agent> _agents = <Agent>[_console, _alice, _bob, _pending, _suspended];

GroupChatMember _member(String id, String name) => GroupChatMember(
      agentId: id,
      name: name,
      status: 'member',
      agentStatus: 'Active',
    );

final GroupChat _pinned = GroupChat(
  chatId: 'gc-1',
  name: '置顶群',
  status: 'active',
  pinnedAt: DateTime.utc(2026, 12, 10, 9),
  members: <GroupChatMember>[_member('alice', 'ALICE'), _member('bob', 'BOB')],
  taskIds: const <String>['gt-1', 'gt-2'],
  openTaskCount: 1,
);

final GroupChat _normal = GroupChat(
  chatId: 'gc-2',
  name: '普通群',
  status: 'active',
  members: <GroupChatMember>[_member('alice', 'ALICE'), _member('bob', 'BOB')],
);

class _GroupFakeApiClient extends ApiClient {
  @override
  Future<BootstrapSnapshot> fetchBootstrap() async =>
      const BootstrapSnapshot();


  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async => const <ProjectItem>[];

  int agentCalls = 0;

  @override
  Future<BlackboardData> listBlackboard({
    int limit = 30,
    bool pinnedOnly = false,
    String? projectId,
  }) async {
    return const BlackboardData(
        posts: <BlackboardPost>[],
        consensusProgress: <BlackboardPost>[],
        taskNotices: <BlackboardPost>[],
        count: 0,
      );
  }

  _GroupFakeApiClient({this.unreadByAgent = const <String, int>{}})
      : super(authStore: AuthStore());

  final Map<String, int> unreadByAgent;
  final List<String> markedReadIds = <String>[];
  List<String>? lastMentions;
  String? lastText;
  String? lastKey;

  @override
  Future<Map<String, dynamic>> getUnread() async {
    int total = 0;
    final List<Map<String, dynamic>> agents = <Map<String, dynamic>>[];
    unreadByAgent.forEach((String id, int count) {
      total += count;
      agents.add(<String, dynamic>{
        'agent_id': id,
        'unread': count,
        'high_priority': 0,
      });
    });
    return <String, dynamic>{'total': total, 'agents': agents};
  }

  @override
  Future<Map<String, dynamic>> markRead(String agentId) async {
    markedReadIds.add(agentId);
    return <String, dynamic>{'ok': true};
  }

  @override
  Future<List<Agent>> listAgents() async {
    agentCalls++;
    return _agents;
  }

  @override
  Future<List<TaskItem>> listTasks({String? groupId}) async => <TaskItem>[
        // alice 只有一个群任务: 单聊面板不能把它当当前会话。
        TaskItem(
          taskId: 'gt-1',
          agentId: 'alice',
          title: '置顶群 · 大家好',
          status: 'submitted',
          groupId: 'gc-1',
          createdAt: DateTime.utc(2026, 12, 10, 9, 5),
        ),
        // bob: 一个已删群留下的群任务 (列表里没有映射, 靠 gc- 前缀兜底) +
        // 一个普通单聊任务。
        TaskItem(
          taskId: 'gt-old',
          agentId: 'bob',
          title: '旧群任务',
          status: 'working',
          groupId: 'gc-deleted',
          createdAt: DateTime.utc(2026, 12, 10, 9, 9),
        ),
        TaskItem(
          taskId: 'task-b',
          agentId: 'bob',
          title: '普通任务',
          status: 'submitted',
          createdAt: DateTime.utc(2026, 12, 10, 9, 1),
        ),
      ];

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async => <Approval>[];

  @override
  Future<Map<String, dynamic>> getAgentSubscription(String agentId) async =>
      <String, dynamic>{'subscription': null};

  @override
  Future<List<TaskMessage>> listTaskMessages(String taskId) async =>
      <TaskMessage>[];

  @override
  Future<List<GroupChat>> listGroupChats() async => <GroupChat>[_pinned, _normal];

  @override
  Future<GroupChat> getGroupChat(String chatId) async =>
      chatId == _pinned.chatId ? _pinned : _normal;

  @override
  Future<List<GroupFile>> listGroupFiles(String chatId) async => <GroupFile>[];

  final List<(String, String)> renameCalls = <(String, String)>[];

  @override
  Future<GroupChat> renameGroupChat(String chatId, String name) async {
    renameCalls.add((chatId, name));
    final GroupChat base = chatId == _pinned.chatId ? _pinned : _normal;
    // 空名 = 后端恢复默认名 (成员名拼接), fake 同规则。
    final String effective = name.isEmpty
        ? base.members.map((GroupChatMember m) => m.displayName).join(', ')
        : name;
    return GroupChat(
      chatId: base.chatId,
      name: effective,
      status: base.status,
      pinnedAt: base.pinnedAt,
      members: base.members,
      taskIds: base.taskIds,
      openTaskCount: base.openTaskCount,
    );
  }

  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(String chatId,
          {int? limit}) async =>
      <GroupTimelineEntry>[
        GroupTimelineEntry(
          kind: 'message',
          entryId: 'gm-1',
          groupMessageId: 'gm-1',
          text: '大家好, 帮我看看',
          createdAt: DateTime.utc(2026, 12, 10, 9, 5),
          awaitingReplyAgentIds: const <String>['bob'],
          deliveries: const <GroupDelivery>[
            GroupDelivery(agentId: 'alice', mode: 'dispatched', taskId: 'gt-1'),
            GroupDelivery(agentId: 'bob', mode: 'dispatched', taskId: 'gt-2'),
          ],
        ),
        GroupTimelineEntry(
          kind: 'reply',
          entryId: 'm-1',
          agentId: 'alice',
          agentName: 'ALICE',
          text: '第一部分看完了',
          taskId: 'gt-1',
          taskStatus: 'completed',
          inReplyTo: 'gm-1',
          createdAt: DateTime.utc(2026, 12, 10, 9, 6),
        ),
        GroupTimelineEntry(
          kind: 'reply',
          entryId: 'm-2',
          agentId: 'bob',
          agentName: 'BOB',
          text: '我还在看',
          taskId: 'gt-2',
          taskStatus: 'working',
          inReplyTo: 'gm-1',
          createdAt: DateTime.utc(2026, 12, 10, 9, 7),
        ),
        GroupTimelineEntry(
          kind: 'system',
          entryId: 'gt-3:failed',
          agentId: 'bob',
          agentName: 'BOB',
          status: 'failed',
          failureReason: '宿主超时',
          createdAt: DateTime.utc(2026, 12, 10, 9, 8),
        ),
      ];

  @override
  Future<GroupMessageSendResult> sendGroupMessage(
    String chatId, {
    required String text,
    List<String>? mentions,
    required String clientIdempotencyKey,
  }) async {
    lastText = text;
    lastMentions = mentions;
    lastKey = clientIdempotencyKey;
    return const GroupMessageSendResult(groupMessageId: 'gm-2');
  }
}

class _AckFakeApiClient extends _GroupFakeApiClient {
  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(String chatId,
          {int? limit}) async =>
      <GroupTimelineEntry>[
        GroupTimelineEntry(
          kind: 'message',
          entryId: 'gm-1',
          groupMessageId: 'gm-1',
          text: '大家好, 以后我们在这里一起工作好吗?',
          createdAt: DateTime.utc(2026, 12, 20, 18, 35),
          ackedAgentIds: const <String>['alice', 'bob'],
        ),
        GroupTimelineEntry(
          kind: 'reply',
          entryId: 'm-ack-1',
          agentId: 'alice',
          agentName: 'ALICE',
          text: '收到, ALICE 在线, 已接。实质处理随后跟上。— ALICE (自动ack)',
          isAck: true,
          taskId: 'gt-1',
          taskStatus: 'working',
          inReplyTo: 'gm-1',
          createdAt: DateTime.utc(2026, 12, 20, 18, 35),
        ),
        GroupTimelineEntry(
          kind: 'message',
          entryId: 'gm-ack',
          groupMessageId: 'gm-ack',
          text: '收到 2026-12-20 13:35:26 ET ack entry gm-1',
          isAck: true,
          createdAt: DateTime.utc(2026, 12, 20, 18, 35),
        ),
        GroupTimelineEntry(
          kind: 'message',
          entryId: 'gm-2',
          groupMessageId: 'gm-2',
          text: '我先说一下分工',
          senderAgentId: 'bob',
          senderName: 'BOB',
          createdAt: DateTime.utc(2026, 12, 20, 18, 36),
        ),
        GroupTimelineEntry(
          kind: 'reply',
          entryId: 'm-2',
          agentId: 'alice',
          agentName: 'ALICE',
          text: '好的, 我负责第一部分',
          taskId: 'gt-1',
          taskStatus: 'working',
          inReplyTo: 'gm-1',
          createdAt: DateTime.utc(2026, 12, 20, 18, 37),
        ),
      ];
}

Widget _wrap(Widget child, ApiClient client) {
  return ProviderScope(
    overrides: <Override>[apiClientProvider.overrideWithValue(client)],
    child: MaterialApp(home: Scaffold(body: child)),
  );
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  await tester.pump(const Duration(milliseconds: 300));
}


class _FakeEventStream extends EventStream {
  _FakeEventStream() : super(authStore: AuthStore());

  final StreamController<HubEvent> _fakeEvents =
      StreamController<HubEvent>.broadcast();
  final StreamController<EventStreamStatus> _fakeStatus =
      StreamController<EventStreamStatus>.broadcast();

  @override
  Stream<HubEvent> get events => _fakeEvents.stream;

  @override
  Stream<EventStreamStatus> get status => _fakeStatus.stream;

  @override
  EventStreamStatus get currentStatus => EventStreamStatus.connected;

  @override
  void connect({List<String>? tasks, int? since}) {}

  @override
  Future<void> dispose() async {
    await _fakeEvents.close();
    await _fakeStatus.close();
  }

  void emit(HubEvent event) => _fakeEvents.add(event);
}

void main() {
  testWidgets('"+" offers 添加成员 / 创建群聊, 添加成员 still opens connect dialog',
      (WidgetTester tester) async {
    // 可连接 agent 目录变高后底部行更靠下, 用高视口一屏看全。
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    // 列表底部 "添加成员" 行是 ListView 懒加载: 有群聊时列表变长,
    // 该行在首屏外不会被构建; 先把成员列表往上拖一段让它建出来, 再开菜单断言。
    // 不用 scrollUntilVisible: 页内多个 Scrollable (搜索框里也有一个),
    // 默认取第一个会拖错地方; 直接拖成员列表本身 (探针验证过)。
    await tester.drag(find.byType(ListView).first, const Offset(0, -500));
    await _settle(tester);
    await _settle(tester);
    await tester.tap(find.byTooltip('添加成员 / 创建群聊'));
    await _settle(tester);
    expect(find.text('创建群聊'), findsOneWidget);
    // 菜单项 + 列表底部原有的 "添加成员" 行。
    expect(find.text('添加成员'), findsNWidgets(2));
    expect(find.text('创建 Agent'), findsNothing);
    await tester.tap(find.text('添加成员').last);
    await _settle(tester);
    expect(find.text('连接 agent'), findsOneWidget);
  });

  testWidgets('"+" → 创建群聊 opens the create dialog',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    await tester.tap(find.byTooltip('添加成员 / 创建群聊'));
    await _settle(tester);
    await tester.tap(find.text('创建群聊'));
    await _settle(tester);
    expect(find.text('群名 (可空)'), findsOneWidget);
  });

  testWidgets('create dialog: no console / Pending / Suspended, 创建 disabled at 0',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(
        const CreateGroupChatDialog(agents: _agents), _GroupFakeApiClient()));
    await tester.pump();
    expect(find.text('ALICE'), findsOneWidget);
    expect(find.text('BOB'), findsOneWidget);
    expect(find.text('Console'), findsNothing);
    expect(find.text('PEND'), findsNothing);
    expect(find.text('SUS'), findsNothing);
    FilledButton button() =>
        tester.widget<FilledButton>(find.widgetWithText(FilledButton, '创建'));
    expect(button().onPressed, isNull);
    await tester.tap(find.text('ALICE').first);
    await tester.pump();
    expect(button().onPressed, isNotNull);
    await tester.tap(find.text('ALICE').first);
    await tester.pump();
    expect(button().onPressed, isNull);
  });

  testWidgets('群聊 section sits above 成员, pinned first',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    expect(find.text('群聊'), findsOneWidget);
    expect(find.text('成员'), findsOneWidget);
    double y(Finder f) => tester.getTopLeft(f).dy;
    expect(y(find.text('群聊')), lessThan(y(find.text('置顶群').first)));
    expect(y(find.text('置顶群').first), lessThan(y(find.text('普通群').first)));
    expect(y(find.text('普通群').first), lessThan(y(find.text('成员'))));
    expect(y(find.text('成员')), lessThan(y(find.text('ALICE').first)));
    expect(find.byTooltip('已置顶'), findsOneWidget);
  });

  testWidgets('right-click a group: 改名 / Unpin / 删除群聊',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    await tester.tap(find.text('置顶群').first,
        buttons: kSecondaryButton, kind: PointerDeviceKind.mouse);
    await _settle(tester);
    expect(find.text('改名'), findsOneWidget);
    expect(find.text('Unpin'), findsOneWidget);
    expect(find.text('删除群聊'), findsOneWidget);
  });

  testWidgets('long-press a group (touch) shows the same menu with Pin',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    await tester.longPress(find.text('普通群').first);
    await _settle(tester);
    expect(find.text('改名'), findsOneWidget);
    expect(find.text('Pin'), findsOneWidget);
    expect(find.text('删除群聊'), findsOneWidget);
  });

  testWidgets('group pane: timeline, "..." menu and 转交给… only for completed',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    expect(find.text('大家好, 帮我看看'), findsOneWidget);
    expect(find.text('第一部分看完了'), findsOneWidget);
    expect(find.text('已投递未回复: BOB'), findsOneWidget);
    expect(find.textContaining('BOB 的任务失败: 宿主超时'), findsOneWidget);
    expect(find.text('将投递给 2 个成员'), findsOneWidget);

    await tester.tap(find.byTooltip('更多'));
    await _settle(tester);
    expect(find.text('群聊信息'), findsOneWidget);
    expect(find.text('删除群聊'), findsOneWidget);
    await tester.tapAt(const Offset(5, 5));
    await _settle(tester);

    PopupMenuItem<String> handoffItem() => tester.widget<PopupMenuItem<String>>(
        find.ancestor(
            of: find.text('转交给…'),
            matching: find.byType(PopupMenuItem<String>)));
    await tester.tap(find.byTooltip('回复菜单').first); // ALICE: completed
    await _settle(tester);
    expect(handoffItem().enabled, isTrue);
    await tester.tapAt(const Offset(5, 5));
    await _settle(tester);
    await tester.tap(find.byTooltip('回复菜单').last); // BOB: working
    await _settle(tester);
    expect(handoffItem().enabled, isFalse);
  });

  testWidgets('group pane header: visible rename button renames in place',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(const AgentsPage(), api));
    await _settle(tester);
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    // 页头有可见改名入口, 不用右键左侧列表。
    expect(find.byKey(const Key('group-rename-button')), findsOneWidget);
    await tester.tap(find.byKey(const Key('group-rename-button')));
    await _settle(tester);
    await tester.enterText(
        find.descendant(
            of: find.byType(AlertDialog), matching: find.byType(TextField)),
        '新群名');
    await tester.tap(find.widgetWithText(FilledButton, '保存'));
    await _settle(tester);
    expect(api.renameCalls, <(String, String)>[('gc-2', '新群名')]);
    // 页头标题本地立即更新, 不等列表刷新 / SSE。
    final Text header =
        tester.widget<Text>(find.byKey(const Key('group-header-name')));
    expect(header.data, '新群名');
  });

  // B-LOCAL-STALE (修法 (a) 追平清除): 本地改名后, 外层推回同新名但成员
  // 已变的 widget.chat 时, 本地整对象遮蔽必须作废; 否则页头成员行与
  // @ 候选冻结在改名那一刻的成员面。删掉追平清除子句本例须红:
  // 页头仍是 2 个成员 ALICE、BOB, @ 候选里没有 CAROL / DAVE。
  testWidgets(
      'rename then outer pushes same new name with changed members: '
      'header row and @ candidates follow the pushed members',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    Widget pane(GroupChat chat) => _wrap(
          GroupChatPane(
            chat: chat,
            agents: _agents,
            vendorFor: (_) => null,
            refreshTick: 0,
            fallbackPolling: false,
            onChanged: () {},
            onDeleted: () {},
          ),
          api,
        );
    await tester.pumpWidget(pane(_normal));
    await _settle(tester);
    await tester.tap(find.byKey(const Key('group-rename-button')));
    await _settle(tester);
    await tester.enterText(
        find.descendant(
            of: find.byType(AlertDialog), matching: find.byType(TextField)),
        '新群名');
    await tester.tap(find.widgetWithText(FilledButton, '保存'));
    await _settle(tester);
    expect(api.renameCalls, <(String, String)>[('gc-2', '新群名')]);
    expect(
        tester
            .widget<Text>(find.byKey(const Key('group-header-name')))
            .data,
        '新群名');
    expect(find.text('2 个成员 · ALICE、BOB'), findsOneWidget);

    // 外层追平新名, 且成员已变: BOB 移出, CAROL / DAVE 加入。
    await tester.pumpWidget(pane(GroupChat(
      chatId: 'gc-2',
      name: '新群名',
      status: 'active',
      members: <GroupChatMember>[
        _member('alice', 'ALICE'),
        _member('carol', 'CAROL'),
        _member('dave', 'DAVE'),
      ],
    )));
    await _settle(tester);
    // 标题仍是新名, 页头成员行与投递人数反映推回的新成员面, 不冻结。
    expect(
        tester
            .widget<Text>(find.byKey(const Key('group-header-name')))
            .data,
        '新群名');
    expect(find.text('3 个成员 · ALICE、CAROL、DAVE'), findsOneWidget);
    expect(find.text('将投递给 3 个成员'), findsOneWidget);
    // @ 候选同样反映新成员面: 有 CAROL / DAVE, 没有已移出的 BOB。
    await tester.tap(find.byTooltip('@ 选成员'));
    await _settle(tester);
    expect(find.widgetWithText(SimpleDialogOption, 'CAROL'), findsOneWidget);
    expect(find.widgetWithText(SimpleDialogOption, 'DAVE'), findsOneWidget);
    expect(find.widgetWithText(SimpleDialogOption, 'BOB'), findsNothing);
  });

  // B-LOCAL-STALE 竞态例: 改名 A→B 后外层先推回改名前旧名对象,
  // 本地结果不清, 标题仍是本地新名, 不闪回旧名。
  testWidgets(
      'rename then outer first pushes pre-rename old-name chat: '
      'header keeps the local new name',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    Widget pane(GroupChat chat) => _wrap(
          GroupChatPane(
            chat: chat,
            agents: _agents,
            vendorFor: (_) => null,
            refreshTick: 0,
            fallbackPolling: false,
            onChanged: () {},
            onDeleted: () {},
          ),
          api,
        );
    await tester.pumpWidget(pane(_normal));
    await _settle(tester);
    await tester.tap(find.byKey(const Key('group-rename-button')));
    await _settle(tester);
    await tester.enterText(
        find.descendant(
            of: find.byType(AlertDialog), matching: find.byType(TextField)),
        '新群名');
    await tester.tap(find.widgetWithText(FilledButton, '保存'));
    await _settle(tester);
    expect(api.renameCalls, <(String, String)>[('gc-2', '新群名')]);

    // 外层还没追平, 先推回改名前旧名对象 (新实例, 名字仍是普通群)。
    await tester.pumpWidget(pane(GroupChat(
      chatId: 'gc-2',
      name: '普通群',
      status: 'active',
      members: <GroupChatMember>[
        _member('alice', 'ALICE'),
        _member('bob', 'BOB'),
      ],
    )));
    await _settle(tester);
    expect(
        tester
            .widget<Text>(find.byKey(const Key('group-header-name')))
            .data,
        '新群名');
  });

  testWidgets('group pane "..." menu offers 改名; cancel calls no API',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(const AgentsPage(), api));
    await _settle(tester);
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    await tester.tap(find.byTooltip('更多'));
    await _settle(tester);
    expect(find.byKey(const Key('group-menu-rename')), findsOneWidget);
    await tester.tap(find.byKey(const Key('group-menu-rename')));
    await _settle(tester);
    await tester.tap(find.widgetWithText(TextButton, '取消'));
    await _settle(tester);
    expect(api.renameCalls, isEmpty);
    final Text header =
        tester.widget<Text>(find.byKey(const Key('group-header-name')));
    expect(header.data, '普通群');
  });

  testWidgets(
      'info dialog: rename updates the dialog name; empty restores default',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(
      GroupChatInfoDialog(
          chat: _normal, agents: _agents, vendorFor: (_) => null),
      api,
    ));
    await _settle(tester);
    expect(find.byKey(const Key('group-info-rename-button')), findsOneWidget);
    await tester.tap(find.byKey(const Key('group-info-rename-button')));
    await _settle(tester);
    await tester.enterText(
        find.descendant(
            of: find.byType(AlertDialog).last,
            matching: find.byType(TextField)),
        '信息里改的名');
    await tester.tap(find.widgetWithText(FilledButton, '保存'));
    await _settle(tester);
    expect(api.renameCalls, <(String, String)>[('gc-2', '信息里改的名')]);
    final Text infoName =
        tester.widget<Text>(find.byKey(const Key('group-info-name')));
    expect(infoName.data, '信息里改的名');

    // 空名保存 = 恢复默认名, 照常调 API (后端同规则)。
    await tester.tap(find.byKey(const Key('group-info-rename-button')));
    await _settle(tester);
    await tester.enterText(
        find.descendant(
            of: find.byType(AlertDialog).last,
            matching: find.byType(TextField)),
        '');
    await tester.tap(find.widgetWithText(FilledButton, '保存'));
    await _settle(tester);
    expect(api.renameCalls.last, ('gc-2', ''));
    final Text restored =
        tester.widget<Text>(find.byKey(const Key('group-info-name')));
    expect(restored.data, 'ALICE, BOB');
  });

  testWidgets('@ picks a member: only the mentioned get the message',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(const AgentsPage(), api));
    await _settle(tester);
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    await tester.tap(find.byTooltip('@ 选成员'));
    await _settle(tester);
    await tester.tap(find.widgetWithText(SimpleDialogOption, 'ALICE'));
    await _settle(tester);
    expect(find.text('@ALICE'), findsOneWidget);
    expect(find.text('将投递给 1 个成员'), findsOneWidget);
    await tester.enterText(find.byType(TextField).last, '只问 alice');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await _settle(tester);
    expect(api.lastText, '只问 alice');
    expect(api.lastMentions, <String>['alice']);
    expect(api.lastKey, isNotEmpty);
    expect(find.text('@ALICE'), findsNothing);
  });

  testWidgets('@全体 picks all: sends the all sentinel, count is expanded',
      (WidgetTester tester) async {
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(const AgentsPage(), api));
    await _settle(tester);
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    await tester.tap(find.byTooltip('@ 选成员'));
    await _settle(tester);
    await tester.tap(
        find.widgetWithText(SimpleDialogOption, '@全体 (urgent 唤醒全员)'));
    await _settle(tester);
    expect(find.text('@全体'), findsOneWidget);
    expect(find.text('将投递给 2 个成员'), findsOneWidget);
    await tester.enterText(find.byType(TextField).last, '全员确认');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await _settle(tester);
    expect(api.lastText, '全员确认');
    expect(api.lastMentions, <String>['all']);
  });

  testWidgets('info dialog: 移出 disabled when only one member is left',
      (WidgetTester tester) async {
    final GroupChat solo = GroupChat(
      chatId: 'gc-3',
      name: '单人群',
      members: <GroupChatMember>[_member('alice', 'ALICE')],
    );
    await tester.pumpWidget(_wrap(
      GroupChatInfoDialog(
          key: const ValueKey<String>('solo'),
          chat: solo,
          agents: _agents,
          vendorFor: (_) => null),
      _GroupFakeApiClient(),
    ));
    await _settle(tester);
    expect(
        tester.widget<TextButton>(find.widgetWithText(TextButton, '移出')).onPressed,
        isNull);
    expect(find.text('暂无已完成的产物'), findsOneWidget);
    await tester.pumpWidget(_wrap(
      GroupChatInfoDialog(
          key: const ValueKey<String>('normal'),
          chat: _normal,
          agents: _agents,
          vendorFor: (_) => null),
      _GroupFakeApiClient(),
    ));
    await _settle(tester);
    expect(
        tester
            .widget<TextButton>(find.widgetWithText(TextButton, '移出').first)
            .onPressed,
        isNotNull);
  });

  testWidgets('single-chat pane never treats a group task as the conversation',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const AgentsPage(), _GroupFakeApiClient()));
    await _settle(tester);
    // 有群聊时成员列表变长, ALICE/BOB 可能在首屏外 (ListView 懒加载):
    // 点之前先滚到可见, 否则 tap 落在窗口外打不开会话。
    await tester.ensureVisible(find.text('ALICE').first);
    await _settle(tester);
    await tester.tap(find.text('ALICE').first);
    await _settle(tester);
    expect(find.text('暂无进行中任务'), findsOneWidget);
    await tester.ensureVisible(find.text('BOB').first);
    await _settle(tester);
    await tester.tap(find.text('BOB').first);
    await _settle(tester);
    // 较新的 gt-old 是已删群留下的群任务, 也不能当当前会话。
    expect(find.text('当前任务: 普通任务 · 待处理'), findsOneWidget);
  });


  testWidgets(
      'PR #249 F1: searching a non-matching term while in a group chat does not kick user out on refresh',
      (WidgetTester tester) async {
    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    await tester.pumpWidget(
        _wrap(AgentsPage(eventStream: stream), _GroupFakeApiClient()));
    await _settle(tester);

    // 打开普通群。
    await tester.tap(find.text('普通群').first);
    await _settle(tester);
    expect(find.byType(GroupChatPane), findsOneWidget);
    expect(find.text('大家好, 帮我看看'), findsOneWidget);

    // 在左侧搜索框输入与当前群名不匹配的关键词。
    final Finder searchBox = find.byWidgetPredicate(
      (Widget w) => w is TextField && w.decoration?.hintText == '搜索名字或角色',
    );
    expect(searchBox, findsOneWidget);
    await tester.enterText(searchBox, '绝不匹配的搜索词');
    await _settle(tester);

    // 触发 SSE 刷新并等待 300ms 防抖完成。
    stream.emit(const HubEvent(type: 'agent.updated', data: <String, dynamic>{}));
    await tester.pump(const Duration(milliseconds: 400));
    await _settle(tester);

    // 正在阅读的群聊仍保持打开，不能被踢回主聊槽位或别的会话。
    expect(find.byType(GroupChatPane), findsOneWidget);
    expect(find.text('大家好, 帮我看看'), findsOneWidget);
  });

  testWidgets(
      'PR #249 bonus: auto-opening an agent with unread messages triggers markRead',
      (WidgetTester tester) async {
    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _GroupFakeApiClient api =
        _GroupFakeApiClient(unreadByAgent: const <String, int>{'alice': 2});
    await tester.pumpWidget(_wrap(AgentsPage(eventStream: stream), api));
    await _settle(tester);

    expect(api.markedReadIds, contains('alice'));
  });

  testWidgets('blackboard.* SSE event triggers AgentsPage refresh',
      (WidgetTester tester) async {
    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _GroupFakeApiClient api = _GroupFakeApiClient();
    await tester.pumpWidget(_wrap(AgentsPage(eventStream: stream), api));
    await _settle(tester);
    final int baseline = api.agentCalls;
    expect(baseline, greaterThan(0));

    // Unrelated event types stay filtered out: no refresh.
    stream.emit(
        const HubEvent(type: 'unknown.thing', data: <String, dynamic>{}));
    await tester.pump(const Duration(milliseconds: 400));
    await _settle(tester);
    expect(api.agentCalls, baseline);

    // blackboard.posted/pinned/unpinned now pass the filter and the
    // debounced refresh re-reads the page data.
    stream.emit(const HubEvent(
        type: 'blackboard.posted', data: <String, dynamic>{}));
    await tester.pump(const Duration(milliseconds: 400));
    await _settle(tester);
    expect(api.agentCalls, greaterThan(baseline));
  });

  test('group models parse defensively', () {
    final GroupChat chat = GroupChat.fromJson(<String, dynamic>{
      'chat_id': 'gc-9',
      'name': 7,
      'pinned_at': 'not-a-date',
      'members': 'oops',
      'task_ids': <dynamic>['t1', 2],
      'open_task_count': '3',
      'last_message_preview': <String, dynamic>{'who': 'ALICE', 'text': 'hi'},
    });
    expect(chat.chatId, 'gc-9');
    expect(chat.name, '');
    expect(chat.isPinned, isFalse);
    expect(chat.members, isEmpty);
    expect(chat.taskIds, <String>['t1', '2']);
    expect(chat.openTaskCount, 3);
    expect(chat.preview, 'ALICE: hi');

    final GroupTimelineEntry entry = GroupTimelineEntry.fromJson(<String, dynamic>{
      'kind': 'message',
      'mentions': null,
      'deliveries': <dynamic>[
        <String, dynamic>{'agent_id': 'bob', 'mode': 'skipped', 'reason': 'member is Suspended'},
        'garbage',
      ],
      'member_removed': 1,
    });
    expect(entry.isMessage, isTrue);
    expect(entry.mentions, isEmpty);
    expect(entry.deliveries.first.skipped, isTrue);
    expect(entry.deliveries.length, 2);
    expect(entry.memberRemoved, isTrue);

    final GroupFile file = GroupFile.fromJson(<String, dynamic>{
      'artifact_id': 'a1',
      'task_id': 't1',
      'total_size': 'x',
    });
    expect(file.totalSize, 0);
    final GroupMessageSendResult sent =
        GroupMessageSendResult.fromJson(<String, dynamic>{'stored': 'no'});
    expect(sent.stored, isTrue);
    expect(isGroupEligible(_console), isFalse);
    expect(isGroupEligible(_suspended), isFalse);
    expect(isGroupEligible(_alice), isTrue);
  });

  test('ack 字段解析: is_ack / acked / sender, 旧 Hub 缺字段兜底', () {
    final GroupTimelineEntry ack = GroupTimelineEntry.fromJson(<String, dynamic>{
      'kind': 'reply',
      'is_ack': true,
      'agent_id': 'muse',
      'agent_name': 'muse',
      'text': '收到, muse 在线, 已接。实质处理随后跟上。— muse (自动ack)',
    });
    expect(ack.isAck, isTrue);
    expect(ack.ackDisplayName, 'muse');
    final GroupTimelineEntry msg = GroupTimelineEntry.fromJson(<String, dynamic>{
      'kind': 'message',
      'acked_agent_ids': <dynamic>['muse', 'guse'],
      'awaiting_reply_agent_ids': <dynamic>['xuse'],
      'sender_agent_id': 'bob',
      'sender_name': 'BOB',
    });
    expect(msg.ackedAgentIds, <String>['muse', 'guse']);
    expect(msg.isOwnMessage, isFalse);
    expect(msg.senderDisplayName, 'BOB');
    final GroupTimelineEntry legacy =
        GroupTimelineEntry.fromJson(<String, dynamic>{'kind': 'message'});
    expect(legacy.isAck, isFalse);
    expect(legacy.ackedAgentIds, isEmpty);
    expect(legacy.isOwnMessage, isTrue);
  });

  test('groupAckRuns: 连续 ack 折叠一组, 实质条目各自一组', () {
    GroupTimelineEntry e(String id, {bool ack = false}) => GroupTimelineEntry(
          kind: ack ? 'reply' : 'message',
          entryId: id,
          isAck: ack,
        );
    final List<List<GroupTimelineEntry>> runs = groupAckRuns(<GroupTimelineEntry>[
      e('m1'), e('a1', ack: true), e('a2', ack: true), e('r1'), e('a3', ack: true),
    ]);
    expect(runs.map((List<GroupTimelineEntry> r) => r.length), <int>[1, 2, 1, 1]);
    expect(groupAckRuns(const <GroupTimelineEntry>[]), isEmpty);
  });

  testWidgets('ack 不进气泡: 折叠状态行 + 已接页脚, 成员消息不显我',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(
      GroupChatPane(
        chat: _pinned,
        agents: _agents,
        vendorFor: (String id) => null,
        refreshTick: 0,
        fallbackPolling: false,
        onChanged: () {},
        onDeleted: () {},
      ),
      _AckFakeApiClient(),
    ));
    await _settle(tester);
    // 原消息在, 页脚已接名单在。
    expect(find.text('大家好, 以后我们在这里一起工作好吗?'), findsOneWidget);
    expect(find.text('已接: ALICE、BOB'), findsOneWidget);
    // 两条 ack 折叠成一行状态标记, ack 正文不出现。
    expect(find.textContaining('ALICE 已接'), findsOneWidget);
    expect(find.textContaining('自动ack'), findsNothing);
    expect(find.textContaining('ack entry'), findsNothing);
    // 成员发的群消息带发送者名, 不显示成主人。
    expect(find.text('我先说一下分工'), findsOneWidget);
    expect(find.textContaining('BOB · 全员'), findsOneWidget);
    // 实质回复照常气泡。
    expect(find.text('好的, 我负责第一部分'), findsOneWidget);
  });
}
