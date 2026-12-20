import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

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

class _ChatFakeApiClient extends ApiClient {

  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async => const <ProjectItem>[];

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

  _ChatFakeApiClient({
    required this.taskStatus,
    required List<TaskMessage> initialMessages,
  })  : messages = List<TaskMessage>.of(initialMessages),
        super(authStore: _TestAuthStore());

  String taskStatus;
  final List<TaskMessage> messages;
  int sendCalls = 0;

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
      ];

  @override
  Future<List<TaskItem>> listTasks({String? groupId}) async => <TaskItem>[
        TaskItem(
          taskId: 'task-1',
          agentId: 'alice',
          title: '通讯测试',
          status: taskStatus,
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
    final Map<String, dynamic> payload =
        Map<String, dynamic>.from(body['payload'] as Map<String, dynamic>);
    final TaskMessage msg = TaskMessage(
      messageId: 'sent-$sendCalls',
      taskId: taskId,
      senderAgentId: body['sender_agent_id'] as String? ?? 'console',
      recipientAgentId: body['recipient_agent_id'] as String? ?? 'alice',
      eventType: body['event_type'] as String? ?? 'task.body',
      payload: payload,
      createdAt: DateTime.utc(2026, 12, 15, 7, 10, sendCalls),
    );
    messages.add(msg);
    return msg;
  }
}

TaskMessage _msg(int idx, {String sender = 'console', String? text}) =>
    TaskMessage(
      messageId: 'm-$idx',
      taskId: 'task-1',
      senderAgentId: sender,
      recipientAgentId: sender == 'console' ? 'alice' : 'console',
      eventType: sender == 'console' ? 'task.body' : 'reply',
      payload: <String, dynamic>{'text': text ?? '消息 #$idx 内容占位文本'},
      createdAt: DateTime.utc(2026, 12, 15, 7, 0, idx),
    );

Widget _wrapApp(Widget child, ApiClient api) => ProviderScope(
      overrides: <Override>[
        apiClientProvider.overrideWithValue(api),
        authStoreProvider.overrideWithValue(_TestAuthStore()),
      ],
      child: MaterialApp(home: Scaffold(body: child)),
    );

void main() {
  testWidgets(
      '单聊会话打开与 SSE 新回复到达自动滚到底部，上滑翻看历史时不强行拉回',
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

    final List<TaskMessage> initial = List<TaskMessage>.generate(
      18,
      (int i) => _msg(i + 1, sender: i.isEven ? 'console' : 'alice'),
    );
    final _ChatFakeApiClient api = _ChatFakeApiClient(
      taskStatus: 'working',
      initialMessages: initial,
    );

    await tester.pumpWidget(_wrapApp(AgentsPage(eventStream: stream), api));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    // 点开成员进入单聊会话，打开即自动滚到底部看到最新一条消息。
    await tester.tap(find.text('Alice Agent').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();

    final Finder messageList = find.byKey(const Key('conversation-message-list'));
    final ScrollController ctrl =
        tester.widget<ListView>(messageList).controller!;
    expect(ctrl.hasClients, isTrue);
    expect(ctrl.position.maxScrollExtent, greaterThan(0));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));
    expect(find.textContaining('消息 #18'), findsOneWidget);

    // 模拟云端 SSE 推来新回复：在底部附近时自动滚到新底部。
    final double prevMax = ctrl.position.maxScrollExtent;
    api.messages.add(_msg(19, sender: 'alice', text: '新到达的回复 #19'));
    sse.add(utf8.encode(
      'id: 101\nevent: task.message\ndata: {"task_id":"task-1"}\n\n',
    ));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();

    expect(ctrl.position.maxScrollExtent, greaterThan(prevMax));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));
    expect(find.text('新到达的回复 #19'), findsOneWidget);

    // 用户主动滚回顶部翻看历史，此时新消息到达不应把用户强行拉回底部。
    ctrl.jumpTo(0.0);
    await tester.pump();
    expect(ctrl.offset, 0.0);

    api.messages.add(_msg(20, sender: 'alice', text: '后台新消息 #20'));
    sse.add(utf8.encode(
      'id: 102\nevent: task.message\ndata: {"task_id":"task-1"}\n\n',
    ));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump(const Duration(milliseconds: 200));

    expect(ctrl.offset, 0.0);
  });

  testWidgets(
      '发消息即时刷新并显示等待接收/正在处理中提示，收到回复后提示消失',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 620);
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

    final _ChatFakeApiClient api = _ChatFakeApiClient(
      taskStatus: 'submitted',
      initialMessages: <TaskMessage>[
        _msg(1, sender: 'console', text: '通讯测试'),
        _msg(2, sender: 'alice', text: '收到测试'),
      ],
    );

    await tester.pumpWidget(_wrapApp(AgentsPage(eventStream: stream), api));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    await tester.tap(find.text('Alice Agent').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    // 最新一条是 agent 的回复，不应显示等待提示。
    expect(find.textContaining('等待 Alice Agent 接收'), findsNothing);
    expect(find.textContaining('正在处理中'), findsNothing);

    // 主人发送新消息：无需等 SSE，立即刷新出气泡并显示「等待接收」。
    await tester.enterText(find.byType(TextField).last, '你是否可以操作我的本机电脑？');
    await tester.tap(find.text('发送'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(api.sendCalls, 1);
    expect(find.text('你是否可以操作我的本机电脑？'), findsOneWidget);
    expect(find.text('已发送，等待 Alice Agent 接收…'), findsOneWidget);

    // 后端把任务状态切为 working 并经 SSE 推送：立刻切为「正在处理中…」。
    api.taskStatus = 'working';
    sse.add(utf8.encode(
      'id: 201\nevent: task.status.changed\ndata: {"task_id":"task-1"}\n\n',
    ));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('Alice Agent 正在处理中…'), findsOneWidget);
    expect(find.text('已发送，等待 Alice Agent 接收…'), findsNothing);

    // agent 回复落库经 SSE 推送：气泡出现且处理中提示消失。
    api.messages.add(
      TaskMessage(
        messageId: 'm-reply-3',
        taskId: 'task-1',
        senderAgentId: 'alice',
        recipientAgentId: 'console',
        eventType: 'reply',
        payload: const <String, dynamic>{'text': '可以，我在本机待命。'},
        createdAt: DateTime.utc(2026, 12, 15, 7, 10, 5),
      ),
    );
    sse.add(utf8.encode(
      'id: 202\nevent: task.message\ndata: {"task_id":"task-1"}\n\n',
    ));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('可以，我在本机待命。'), findsOneWidget);
    expect(find.text('Alice Agent 正在处理中…'), findsNothing);
    expect(find.text('已发送，等待 Alice Agent 接收…'), findsNothing);
  });
}
