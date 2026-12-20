import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';
import 'package:octopus/pages/group_chat_pane.dart';

/// #pbluyv 乐观上屏滚底残留: 长会话 (100 条) 发送乐观追加+无条件滚底,
/// 群聊乐观气泡按 client id 对账不重复, 失败回滚为失败气泡可重试。
/// 发送用 Completer 卡住 Hub 确认, 断言的是确认前的本地上屏。

class _TestAuthStore extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'http://127.0.0.1:8000';

  @override
  Future<String?> readTenantKey() async => 'test-tenant-key';

  // F4 游标走内存: 不碰真实安全存储平台通道 (测试里无响应会挂死
  // SSE 首连与 dispose flush)。
  final Map<String, int> _cursors = <String, int>{};

  @override
  Future<String?> readTenantId() async => 'test-tenant';

  @override
  Future<int?> readEventCursor(String storageKey) async =>
      _cursors[storageKey];

  @override
  Future<void> writeEventCursor(String storageKey, int seq) async {
    _cursors[storageKey] = seq;
  }
}

class _FakeApiClient extends ApiClient {
  _FakeApiClient({required List<TaskMessage> initialMessages})
      : messages = List<TaskMessage>.of(initialMessages),
        super(authStore: _TestAuthStore());

  final List<TaskMessage> messages;
  int sendCalls = 0;

  /// 卡住单聊投递, 模拟 Hub 未确认。
  Completer<void>? sendGate;

  final List<GroupTimelineEntry> groupEntries = <GroupTimelineEntry>[];
  final List<String> groupSendKeys = <String>[];
  Completer<void>? groupSendGate;
  bool groupFailNext = false;
  int _groupSent = 0;

  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async =>
      const <ProjectItem>[];

  @override
  Future<BlackboardData> listBlackboard({
    int limit = 30,
    bool pinnedOnly = false,
    String? projectId,
  }) async =>
      const BlackboardData(
        posts: <BlackboardPost>[],
        consensusProgress: <BlackboardPost>[],
        taskNotices: <BlackboardPost>[],
        count: 0,
      );

  @override
  Future<List<Agent>> listAgents() async => const <Agent>[
        Agent(
          agentId: 'alice',
          name: 'Alice Agent',
          endpoint: 'http://127.0.0.1:9000',
          capabilities: <String>['execute'],
          status: 'Active',
          presence: 'online',
        ),
        Agent(
          agentId: 'bob',
          name: 'Bob Agent',
          endpoint: 'http://127.0.0.1:9001',
          capabilities: <String>['execute'],
          status: 'Active',
          presence: 'online',
        ),
      ];

  @override
  Future<List<TaskItem>> listTasks({String? groupId}) async => <TaskItem>[
        TaskItem(
          taskId: 'task-1',
          agentId: 'alice',
          title: '长会话',
          status: 'working',
          taskClass: 'REQUIRED',
          createdAt: DateTime.utc(2026, 12, 15, 7, 0),
          updatedAt: DateTime.utc(2026, 12, 15, 7, 0),
        ),
      ];

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async => <Approval>[];

  @override
  Future<List<GroupChat>> listGroupChats() async => <GroupChat>[];

  @override
  Future<Map<String, dynamic>> getAgentSubscription(String agentId) async =>
      <String, dynamic>{'subscription': null};

  @override
  Future<FleetBoard> getFleetBoard() async => FleetBoard.empty;

  @override
  Future<Map<String, dynamic>> getQuota() async =>
      <String, dynamic>{'agents': <dynamic>[]};

  @override
  Future<List<TaskMessage>> listTaskMessages(String taskId) async =>
      List<TaskMessage>.of(messages);

  @override
  Future<TaskMessage> sendTaskMessage(
    String taskId,
    Map<String, dynamic> body,
  ) async {
    sendCalls++;
    if (sendGate != null) await sendGate!.future;
    final Map<String, dynamic> payload =
        Map<String, dynamic>.from(body['payload'] as Map<String, dynamic>);
    final TaskMessage msg = TaskMessage(
      messageId: 'sent-$sendCalls',
      taskId: taskId,
      senderAgentId: 'console',
      recipientAgentId: 'alice',
      eventType: 'task.body',
      payload: payload,
      idempotencyKey: body['idempotency_key'] as String?,
      createdAt: DateTime.utc(2026, 12, 15, 9, sendCalls),
    );
    messages.add(msg);
    return msg;
  }

  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(String chatId,
          {int? limit}) async =>
      List<GroupTimelineEntry>.of(groupEntries);

  @override
  Future<GroupMessageSendResult> sendGroupMessage(
    String chatId, {
    required String text,
    List<String>? mentions,
    required String clientIdempotencyKey,
  }) async {
    groupSendKeys.add(clientIdempotencyKey);
    if (groupFailNext) {
      groupFailNext = false;
      throw const ApiException(statusCode: 400, message: 'Hub 拒绝测试');
    }
    if (groupSendGate != null) await groupSendGate!.future;
    _groupSent++;
    final String gmId = 'gm-sent-$_groupSent';
    groupEntries.add(GroupTimelineEntry(
      kind: 'message',
      entryId: gmId,
      groupMessageId: gmId,
      clientIdempotencyKey: clientIdempotencyKey,
      text: text,
      mentions: mentions ?? const <String>[],
      createdAt: DateTime.utc(2026, 12, 15, 9, _groupSent),
    ));
    return GroupMessageSendResult(groupMessageId: gmId);
  }
}

TaskMessage _msg(int idx, {String sender = 'console'}) => TaskMessage(
      messageId: 'm-$idx',
      taskId: 'task-1',
      senderAgentId: sender,
      recipientAgentId: sender == 'console' ? 'alice' : 'console',
      eventType: sender == 'console' ? 'task.body' : 'reply',
      payload: <String, dynamic>{'text': '历史消息 #$idx 内容占位文本, 撑高列表'},
      createdAt: DateTime.utc(2026, 12, 15, 7, 0, idx),
    );

Widget _wrap(Widget child, ApiClient api) => ProviderScope(
      overrides: <Override>[
        apiClientProvider.overrideWithValue(api),
        authStoreProvider.overrideWithValue(_TestAuthStore()),
      ],
      child: MaterialApp(home: Scaffold(body: child)),
    );

const GroupChat _chat = GroupChat(
  chatId: 'gc-1',
  name: '测试群',
  status: 'active',
  members: <GroupChatMember>[
    GroupChatMember(
        agentId: 'alice', name: 'ALICE', status: 'member', agentStatus: 'Active'),
    GroupChatMember(
        agentId: 'bob', name: 'BOB', status: 'member', agentStatus: 'Active'),
  ],
);

Widget _groupPane(ApiClient api) => _wrap(
      GroupChatPane(
        chat: _chat,
        agents: const <Agent>[],
        vendorFor: (_) => null,
        refreshTick: 0,
        fallbackPolling: false,
        onChanged: () {},
        onDeleted: () {},
      ),
      api,
    );

void main() {
  group('reconcileGroupLocalSends (#pbluyv 群聊回声去重)', () {
    GroupTimelineEntry echo({String? key, String? gmId, String text = 'hi'}) =>
        GroupTimelineEntry(
          kind: 'message',
          entryId: gmId ?? '',
          groupMessageId: gmId,
          clientIdempotencyKey: key,
          text: text,
        );

    test('client key 对上就撤本地气泡', () {
      final GroupLocalSend local = GroupLocalSend(localId: 'k1', text: 'hi');
      expect(
          reconcileGroupLocalSends(
              <GroupLocalSend>[local], <GroupTimelineEntry>[echo(key: 'k1')]),
          isEmpty);
    });

    test('已确认 group_message_id 对上就撤 (旧 Hub 无 client key 兜底)', () {
      final GroupLocalSend local = GroupLocalSend(localId: 'k2', text: 'hi')
        ..serverGroupMessageId = 'gm-9'
        ..state = LocalSendState.sent;
      expect(
          reconcileGroupLocalSends(
              <GroupLocalSend>[local], <GroupTimelineEntry>[echo(gmId: 'gm-9')]),
          isEmpty);
    });

    test('同文案不同键不误撤; 失败气泡被回声收走', () {
      final GroupLocalSend a = GroupLocalSend(localId: 'ka', text: 'hi');
      final GroupLocalSend b = GroupLocalSend(localId: 'kb', text: 'hi')
        ..state = LocalSendState.failed;
      expect(
          reconcileGroupLocalSends(
              <GroupLocalSend>[a, b], <GroupTimelineEntry>[echo(key: 'ka')]),
          <GroupLocalSend>[b]);
      expect(
          reconcileGroupLocalSends(
              <GroupLocalSend>[b], <GroupTimelineEntry>[echo(key: 'kb')]),
          isEmpty);
    });

    test('GroupTimelineEntry 解析 client_idempotency_key', () {
      final GroupTimelineEntry e =
          GroupTimelineEntry.fromJson(<String, dynamic>{
        'kind': 'message',
        'group_message_id': 'gm-1',
        'client_idempotency_key': 'k1',
        'text': 'hi',
      });
      expect(e.clientIdempotencyKey, 'k1');
      expect(
          GroupTimelineEntry.fromJson(
                  <String, dynamic>{'kind': 'message'})
              .clientIdempotencyKey,
          isNull);
    });
  });

  testWidgets('长会话 100 条: 滚回顶部后发送, 乐观气泡上屏并无条件滚到底',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final StreamController<List<int>> sse = StreamController<List<int>>();
    final EventStream stream = EventStream(
      authStore: _TestAuthStore(),
      streamOpener: (Uri uri, Map<String, String> headers) async => sse.stream,
      idleTimeout: Duration.zero,
    );
    addTearDown(() async {
      await stream.dispose();
      await sse.close();
    });

    final _FakeApiClient api = _FakeApiClient(
      initialMessages: List<TaskMessage>.generate(
        100,
        (int i) => _msg(i + 1, sender: i.isEven ? 'console' : 'alice'),
      ),
    );
    api.sendGate = Completer<void>();

    await tester.pumpWidget(_wrap(AgentsPage(eventStream: stream), api));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('Alice Agent').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();

    final ScrollController ctrl = tester
        .widget<ListView>(find.byKey(const Key('conversation-message-list')))
        .controller!;
    expect(ctrl.position.maxScrollExtent, greaterThan(1000));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));

    // 用户滚回顶部翻历史, 此时发送: 乐观气泡立即上屏且无条件滚到底,
    // 不等 Hub 确认 (sendGate 还没放行)。
    ctrl.jumpTo(0.0);
    await tester.pump();
    expect(ctrl.offset, 0.0);

    await tester.enterText(find.byType(TextField).last, '长会话新发一条 #101');
    await tester.tap(find.text('发送'));
    await tester.pump();
    await tester.pump();
    await tester.pump();
    await tester.pump();
    await tester.pump();

    expect(api.sendCalls, 1);
    expect(find.text('长会话新发一条 #101'), findsOneWidget);
    expect(find.textContaining('发送中'), findsOneWidget);
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));

    // Hub 确认后回声对账: 只剩服务端一条, 不双显。
    api.sendGate!.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();
    await tester.pump();
    expect(find.text('长会话新发一条 #101'), findsOneWidget);
    expect(find.textContaining('发送中'), findsNothing);
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));
  });

  testWidgets('群聊: 发送乐观上屏滚底, 回声按 client key 对账不重复',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeApiClient api = _FakeApiClient(initialMessages: <TaskMessage>[]);
    api.groupEntries.addAll(List<GroupTimelineEntry>.generate(
      30,
      (int i) => GroupTimelineEntry(
        kind: 'message',
        entryId: 'gm-$i',
        groupMessageId: 'gm-$i',
        text: '群历史 #$i 内容占位文本, 撑高列表',
        createdAt: DateTime.utc(2026, 12, 15, 7, i),
      ),
    ));
    api.groupSendGate = Completer<void>();

    await tester.pumpWidget(_groupPane(api));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();

    final ScrollController ctrl = tester
        .widget<ListView>(find.byKey(const Key('group-message-list')))
        .controller!;
    expect(ctrl.position.maxScrollExtent, greaterThan(0));
    ctrl.jumpTo(0.0);
    await tester.pump();

    await tester.enterText(find.byType(TextField).last, '群里新发一条');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await tester.pump();
    await tester.pump();
    await tester.pump();
    await tester.pump();
    await tester.pump();

    // Hub 未确认: 气泡已上屏 (发送中), 输入框已清空, 已滚到底。
    expect(find.text('群里新发一条'), findsOneWidget);
    expect(find.textContaining('发送中'), findsOneWidget);
    expect(
        tester.widget<TextField>(find.byType(TextField).last).controller!.text,
        isEmpty);
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));

    api.groupSendGate!.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();
    await tester.pump();

    // 回声对账撤本地气泡: 全屏只有一条, 状态行消失。
    expect(find.text('群里新发一条'), findsOneWidget);
    expect(find.textContaining('发送中'), findsNothing);
    expect(api.groupSendKeys, hasLength(1));
  });

  testWidgets('群聊: 发送失败回滚为失败气泡, 重试同 client key 成功不重复',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeApiClient api = _FakeApiClient(initialMessages: <TaskMessage>[])
      ..groupFailNext = true;

    await tester.pumpWidget(_groupPane(api));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    await tester.enterText(find.byType(TextField).last, '会失败的一条');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();

    expect(find.text('会失败的一条'), findsOneWidget);
    expect(find.textContaining('发送失败'), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);

    await tester.tap(find.text('重试'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();
    await tester.pump();

    expect(find.text('会失败的一条'), findsOneWidget);
    expect(find.text('重试'), findsNothing);
    expect(api.groupSendKeys, hasLength(2));
    expect(api.groupSendKeys[0], api.groupSendKeys[1]);
  });
}
