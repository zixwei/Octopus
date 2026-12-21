import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/load_coalescer.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';
import 'package:octopus/pages/group_chat_pane.dart';

/// 聊天转圈根修 (2026-12-20 用户实报: 群聊第二条一直发送中, 点哪都卡;
/// 用户在中国大陆经洛杉矶 VPN 连俄勒冈 Hub)。
/// 根因: 群聊 _deliver 在串行发送链内 await timeline 拉取, 上一条
/// POST 成功后要等慢 timeline 回来下一条才发; _load 无在途合并,
/// SSE 重复触发慢读叠慢读占满连接池。
/// 钉: (1) 第二条 POST 在第一条 timeline 未完成时已发出;
/// (2) _load 连调 5 次只发 1+1 次; (3) 旧响应晚到被丢弃。

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(authStore: AuthStore());

  final List<GroupTimelineEntry> entries = <GroupTimelineEntry>[];
  final List<String> sentTexts = <String>[];
  int timelineCalls = 0;

  /// 卡住 timeline 拉取, 模拟慢链路。
  Completer<void>? timelineGate;

  /// 只卡住下一次 timeline 拉取 (逐次 gate, 承重钉用: 卡住补跑那次,
  /// 在中间帧断言旧快照/旧错误没有落屏)。
  Completer<void>? nextTimelineGate;

  /// 下一次 timeline 拉取在 gate 放行后抛此错 (只抛一次)。
  Object? nextTimelineError;
  int _sent = 0;

  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(
    String chatId, {
    int? limit,
  }) async {
    timelineCalls++;
    // 调用时快照: 返回调用时刻的 entries 副本, 在途期间 entries
    // 变了也不影响本次响应 (旧响应晚到的真实形状, 守卫钉靠它承重)。
    final List<GroupTimelineEntry> snapshot =
        List<GroupTimelineEntry>.of(entries);
    final Completer<void>? gate = nextTimelineGate ?? timelineGate;
    nextTimelineGate = null;
    final Object? error = nextTimelineError;
    nextTimelineError = null;
    if (gate != null) await gate.future;
    if (error != null) throw error;
    return snapshot;
  }

  @override
  Future<GroupMessageSendResult> sendGroupMessage(
    String chatId, {
    required String text,
    List<String>? mentions,
    required String clientIdempotencyKey,
  }) async {
    sentTexts.add(text);
    _sent++;
    final String gmId = 'gm-$_sent';
    entries.add(
      GroupTimelineEntry(
        kind: 'message',
        entryId: gmId,
        groupMessageId: gmId,
        clientIdempotencyKey: clientIdempotencyKey,
        text: text,
        mentions: mentions ?? const <String>[],
        createdAt: DateTime.utc(2026, 12, 20, 13, _sent),
      ),
    );
    return GroupMessageSendResult(groupMessageId: gmId);
  }
}

const GroupChat _chat = GroupChat(
  chatId: 'gc-1',
  name: '测试群',
  status: 'active',
  members: <GroupChatMember>[
    GroupChatMember(
      agentId: 'alice',
      name: 'ALICE',
      status: 'member',
      agentStatus: 'Active',
    ),
  ],
);

GroupTimelineEntry _entry(String id, String text, int minute) =>
    GroupTimelineEntry(
      kind: 'message',
      entryId: id,
      groupMessageId: id,
      text: text,
      createdAt: DateTime.utc(2026, 12, 20, 13, minute),
    );

Widget _groupPane(_FakeApiClient api, int refreshTick) => ProviderScope(
      overrides: <Override>[apiClientProvider.overrideWithValue(api)],
      child: MaterialApp(
        home: Scaffold(
          body: GroupChatPane(
            chat: _chat,
            agents: const <Agent>[],
            vendorFor: (_) => null,
            refreshTick: refreshTick,
            fallbackPolling: false,
            onChanged: () {},
            onDeleted: () {},
          ),
        ),
      ),
    );

Future<void> _frames(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 200));
  await tester.pump();
  await tester.pump();
}

/// 单聊面板承重钉的假件: 任务列表可变 (切任务), 消息按任务存,
/// listTaskMessages 调用时快照 + 逐次 gate。
class _TestAuthStore extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'http://127.0.0.1:8000';

  @override
  Future<String?> readTenantKey() async => 'test-tenant-key';

  final Map<String, int> _cursors = <String, int>{};

  @override
  Future<String?> readTenantId() async => 'test-tenant';

  @override
  Future<int?> readEventCursor(String storageKey) async => _cursors[storageKey];

  @override
  Future<void> writeEventCursor(String storageKey, int seq) async {
    _cursors[storageKey] = seq;
  }
}

class _FakeEventStream extends EventStream {
  _FakeEventStream() : super(authStore: _TestAuthStore());

  final StreamController<HubEvent> _events =
      StreamController<HubEvent>.broadcast();
  final StreamController<EventStreamStatus> _status =
      StreamController<EventStreamStatus>.broadcast();

  @override
  Stream<HubEvent> get events => _events.stream;

  @override
  Stream<EventStreamStatus> get status => _status.stream;

  @override
  EventStreamStatus get currentStatus => EventStreamStatus.connected;

  @override
  void connect({List<String>? tasks, int? since}) {}

  @override
  Future<void> dispose() async {
    await _events.close();
    await _status.close();
  }

  void emitRefresh() => _events
      .add(const HubEvent(type: 'agent.updated', data: <String, dynamic>{}));
}

class _FakeAgentsApiClient extends ApiClient {
  _FakeAgentsApiClient() : super(authStore: _TestAuthStore());

  final List<TaskItem> tasks = <TaskItem>[];
  final Map<String, List<TaskMessage>> messagesByTask =
      <String, List<TaskMessage>>{};
  final List<String> messageCalls = <String>[];
  int sendCalls = 0;

  /// 只卡住下一次 listTaskMessages (逐次 gate)。
  Completer<void>? nextMessageGate;

  /// 发送成功后才武装的 gate: 卡住发送后的回声拉取, 不卡发送前的
  /// _taskBecameShared 复核拉取。
  Completer<void>? echoGate;

  /// 下一次 listTaskMessages 在 gate 放行后抛此错 (只抛一次)。
  Object? nextMessageError;

  /// 发送成功后才武装的抛错: 卡住回声拉取时抛 (同 echoGate 口径)。
  Object? echoError;

  @override
  Future<BootstrapSnapshot> fetchBootstrap() async => const BootstrapSnapshot();

  @override
  Future<List<ProjectItem>> listProjects(
          {bool includeArchived = false}) async =>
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
  Future<List<TaskItem>> listTasks({String? groupId}) async =>
      List<TaskItem>.of(tasks);

  @override
  Future<List<Approval>> listApprovals(
          {String? status, int limit = 200, int offset = 0}) async =>
      <Approval>[];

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
  Future<List<TaskMessage>> listTaskMessages(String taskId) async {
    messageCalls.add(taskId);
    // 调用时快照 (同群聊假件口径)。
    final List<TaskMessage> snapshot =
        List<TaskMessage>.of(messagesByTask[taskId] ?? const <TaskMessage>[]);
    final Completer<void>? gate = nextMessageGate;
    nextMessageGate = null;
    final Object? error = nextMessageError;
    nextMessageError = null;
    if (gate != null) await gate.future;
    if (error != null) throw error;
    return snapshot;
  }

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
      senderAgentId: 'console',
      recipientAgentId: 'alice',
      eventType: 'task.body',
      payload: payload,
      idempotencyKey: body['idempotency_key'] as String?,
      createdAt: DateTime.utc(2026, 12, 20, 14, sendCalls),
    );
    (messagesByTask[taskId] ??= <TaskMessage>[]).add(msg);
    if (echoGate != null) {
      nextMessageGate = echoGate;
      echoGate = null;
    }
    if (echoError != null) {
      nextMessageError = echoError;
      echoError = null;
    }
    return msg;
  }
}

TaskItem _task(String id, String title, int hour) => TaskItem(
      taskId: id,
      agentId: 'alice',
      title: title,
      status: 'working',
      taskClass: 'REQUIRED',
      createdAt: DateTime.utc(2026, 12, 20, hour),
      updatedAt: DateTime.utc(2026, 12, 20, hour),
    );

List<TaskMessage> _msgs(String taskId, String label, int count) =>
    List<TaskMessage>.generate(
      count,
      (int i) => TaskMessage(
        messageId: '$taskId-m-${i + 1}',
        taskId: taskId,
        senderAgentId: i.isEven ? 'console' : 'alice',
        recipientAgentId: i.isEven ? 'alice' : 'console',
        eventType: i.isEven ? 'task.body' : 'reply',
        payload: <String, dynamic>{'text': '$label #${i + 1} 内容占位文本, 撑高列表'},
        createdAt: DateTime.utc(2026, 12, 20, 7, 0, i),
      ),
    );

Widget _agentsPage(_FakeAgentsApiClient api, EventStream stream) =>
    ProviderScope(
      overrides: <Override>[
        apiClientProvider.overrideWithValue(api),
        authStoreProvider.overrideWithValue(_TestAuthStore()),
      ],
      child: MaterialApp(home: Scaffold(body: AgentsPage(eventStream: stream))),
    );

ScrollController _conversationScroll(WidgetTester tester) => tester
    .widget<ListView>(find.byKey(const Key('conversation-message-list')))
    .controller!;

void main() {
  group('LoadCoalescer', () {
    test('在途连调 5 次只跑 1+1 次, 全部调用方等最终那次', () async {
      final LoadCoalescer coalescer = LoadCoalescer();
      final Completer<void> gate = Completer<void>();
      int runs = 0;
      Future<void> task(int generation) async {
        runs++;
        if (runs == 1) await gate.future;
      }

      final List<Future<void>> futures = <Future<void>>[
        coalescer.run(task),
        for (int i = 0; i < 5; i++) coalescer.run(task),
      ];
      await Future<void>.delayed(Duration.zero);
      expect(runs, 1, reason: '在途期间重复请求不新发');

      gate.complete();
      await Future.wait(futures);
      expect(runs, 2, reason: 'dirty 只补跑一次');
      expect(coalescer.inFlight, isFalse);
    });

    test('旧一代在有更新请求时 isCurrent 为假 (旧响应丢弃)', () async {
      final LoadCoalescer coalescer = LoadCoalescer();
      final Completer<void> gate = Completer<void>();
      final List<bool> currentAtResume = <bool>[];
      int runs = 0;
      Future<void> task(int generation) async {
        runs++;
        if (runs == 1) {
          await gate.future;
          currentAtResume.add(coalescer.isCurrent(generation));
        } else {
          currentAtResume.add(coalescer.isCurrent(generation));
        }
      }

      final Future<void> first = coalescer.run(task);
      final Future<void> second = coalescer.run(task);
      gate.complete();
      await Future.wait(<Future<void>>[first, second]);
      expect(currentAtResume, <bool>[false, true]);
    });

    test('无重复请求时只跑一次且 isCurrent 为真', () async {
      final LoadCoalescer coalescer = LoadCoalescer();
      int runs = 0;
      bool? current;
      await coalescer.run((int generation) async {
        runs++;
        current = coalescer.isCurrent(generation);
      });
      expect(runs, 1);
      expect(current, isTrue);
    });

    test('任务抛错: 调用方收到错误, 复位后可再跑; dirty 时补跑成功清错', () async {
      final LoadCoalescer coalescer = LoadCoalescer();
      await expectLater(
        coalescer.run((int generation) async => throw StateError('boom')),
        throwsStateError,
      );
      expect(coalescer.inFlight, isFalse);

      final Completer<void> gate = Completer<void>();
      int runs = 0;
      Future<void> flaky(int generation) async {
        runs++;
        if (runs == 1) {
          await gate.future;
          throw StateError('first fails');
        }
      }

      final Future<void> first = coalescer.run(flaky);
      final Future<void> second = coalescer.run(flaky);
      gate.complete();
      await Future.wait(<Future<void>>[first, second]);
      expect(runs, 2);
    });
  });

  testWidgets('群聊: timeline 卡住时第二条照样发出, 拉取只补跑一次', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeApiClient api = _FakeApiClient()
      ..timelineGate = Completer<void>();

    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[apiClientProvider.overrideWithValue(api)],
        child: MaterialApp(
          home: Scaffold(
            body: GroupChatPane(
              chat: _chat,
              agents: const <Agent>[],
              vendorFor: (_) => null,
              refreshTick: 0,
              fallbackPolling: false,
              onChanged: () {},
              onDeleted: () {},
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(api.timelineCalls, 1, reason: '首载 timeline 在途被卡住');

    await tester.enterText(find.byType(TextField).last, '第一条');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();

    await tester.enterText(find.byType(TextField).last, '第二条');
    await tester.tap(find.widgetWithText(FilledButton, '发送'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();

    // 关键钉: timeline 还没回来, 两条 POST 都已发出 (旧代码第二条
    // 会排在 await _load() 后面一直转圈); timeline 没叠发。
    expect(api.sentTexts, <String>['第一条', '第二条']);
    expect(api.timelineCalls, 1);

    api.timelineGate!.complete();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();
    await tester.pump();

    // dirty 补跑一次拿到两条回声, 本地气泡对账撤掉不双显。
    expect(api.timelineCalls, 2);
    expect(find.text('第一条'), findsOneWidget);
    expect(find.text('第二条'), findsOneWidget);
    expect(find.textContaining('发送中'), findsNothing);
  });

  // B-TEST-R1 群聊成功支守卫承重钉: 首拉在途时数据已更新并二次触发,
  // 补跑被 gate 卡住的中间帧里旧快照绝不落屏。删 _loadOnce 成功支
  // 守卫 (isCurrent 检查) 则旧快照在中间帧上屏, findsNothing 变红。
  testWidgets('群聊守卫: 在途二次触发后旧快照不落屏, 补跑拿新快照', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeApiClient api = _FakeApiClient();
    api.entries.add(_entry('gm-old', '旧快照消息', 1));
    final Completer<void> gate1 = Completer<void>();
    api.nextTimelineGate = gate1;

    await tester.pumpWidget(_groupPane(api, 0));
    await _frames(tester);
    expect(api.timelineCalls, 1, reason: '首拉在途被卡住, 快照只有旧消息');
    expect(find.text('旧快照消息'), findsNothing);

    // 在途期间服务端数据更新, 且 SSE 二次触发 (refreshTick 变):
    // 只标 dirty, 不新发; 补跑那次用 gate2 卡住看中间帧。
    api.entries
      ..clear()
      ..add(_entry('gm-new', '新快照消息', 2));
    final Completer<void> gate2 = Completer<void>();
    api.nextTimelineGate = gate2;
    await tester.pumpWidget(_groupPane(api, 1));
    await tester.pump();
    expect(api.timelineCalls, 1, reason: '在途二次触发只标 dirty');

    gate1.complete();
    await _frames(tester);
    expect(api.timelineCalls, 2, reason: '旧请求结束后补跑一次');
    // 承重断言: 补跑还没回来, 旧快照不得先落屏 (删守卫此处变红:
    // 旧快照 setState 上屏, findsOneWidget)。
    expect(find.text('旧快照消息'), findsNothing);
    expect(find.text('新快照消息'), findsNothing);

    gate2.complete();
    await _frames(tester);
    expect(find.text('新快照消息'), findsOneWidget);
    expect(find.text('旧快照消息'), findsNothing);
  });

  // B-TEST-R1 群聊错误支守卫承重钉: 旧请求抛错且已有 dirty 补跑时,
  // 错误 banner 不得闪现, 补跑成功后错误清掉。删 _loadOnce 错误支
  // 守卫则中间帧 banner 上屏, findsNothing 变红 (最终帧成功清错
  // 掩盖不了中间帧断言)。
  testWidgets('群聊守卫: 旧请求抛错不闪错误 banner, 补跑成功清错', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeApiClient api = _FakeApiClient();
    api.entries.add(_entry('gm-new', '补跑拿到的消息', 2));
    final Completer<void> gate1 = Completer<void>();
    api.nextTimelineGate = gate1;
    api.nextTimelineError = StateError('旧请求失败');

    await tester.pumpWidget(_groupPane(api, 0));
    await _frames(tester);
    expect(api.timelineCalls, 1);

    final Completer<void> gate2 = Completer<void>();
    api.nextTimelineGate = gate2;
    await tester.pumpWidget(_groupPane(api, 1));
    await tester.pump();
    expect(api.timelineCalls, 1, reason: '在途二次触发只标 dirty');

    gate1.complete();
    await _frames(tester);
    expect(api.timelineCalls, 2, reason: '旧请求抛错后仍补跑一次');
    // 承重断言: 补跑在途, 旧错误不得闪 banner (删错误支守卫此处
    // 变红: _error 被 setState, 空列表下 banner 上屏)。
    expect(find.text('加载群消息失败, 请重试'), findsNothing);
    expect(find.text('补跑拿到的消息'), findsNothing);

    gate2.complete();
    await _frames(tester);
    expect(find.text('补跑拿到的消息'), findsOneWidget);
    expect(find.text('加载群消息失败, 请重试'), findsNothing);
  });

  // B-TEST-R1 单聊守卫承重钉: 旧任务首拉在途时切到新任务, 旧任务
  // 响应晚到不得落屏、不得滚底 (不误设初始滚底的可见面: 中间帧
  // 列表仍空、offset 仍 0)。删 _loadMessagesOnce 成功支守卫则旧
  // 消息在中间帧上屏且 forceScroll 滚到底, 两条断言都变红。
  testWidgets('单聊守卫: 切任务后旧任务响应晚到不落屏不滚底', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _FakeAgentsApiClient api = _FakeAgentsApiClient();
    api.tasks.add(_task('task-old', '旧任务', 7));
    api.messagesByTask['task-old'] = _msgs('task-old', '旧任务消息', 30);
    api.messagesByTask['task-new'] = _msgs('task-new', '新任务消息', 30);
    final Completer<void> gate1 = Completer<void>();
    api.nextMessageGate = gate1;

    await tester.pumpWidget(_agentsPage(api, stream));
    await _frames(tester);
    await tester.tap(find.text('Alice Agent').first);
    await _frames(tester);
    expect(api.messageCalls, <String>['task-old'], reason: '旧任务首拉在途被卡住');

    // 在途期间新任务出现并成为当前任务 (createdAt 更新), SSE 刷新
    // 触发 didUpdateWidget 切任务: 只标 dirty, 补跑用 gate2 卡住。
    api.tasks.add(_task('task-new', '新任务', 8));
    final Completer<void> gate2 = Completer<void>();
    api.nextMessageGate = gate2;
    stream.emitRefresh();
    await tester.pump(const Duration(milliseconds: 400));
    await _frames(tester);
    expect(api.messageCalls, <String>['task-old'],
        reason: '切任务触发只标 dirty, 不叠发');

    gate1.complete();
    await _frames(tester);
    expect(api.messageCalls, <String>['task-old', 'task-new'],
        reason: '旧响应回来后补跑拉新任务');
    // 承重断言: 补跑在途的中间帧, 旧任务消息不得落屏, 也不得
    // 因旧响应的 forceScroll 滚底 (删守卫此处变红)。
    expect(find.textContaining('旧任务消息'), findsNothing);
    expect(find.textContaining('新任务消息'), findsNothing);
    expect(_conversationScroll(tester).offset, 0.0);

    gate2.complete();
    await _frames(tester);
    expect(find.textContaining('新任务消息'), findsWidgets);
    expect(find.textContaining('旧任务消息'), findsNothing);
    final ScrollController ctrl = _conversationScroll(tester);
    expect(ctrl.position.maxScrollExtent, greaterThan(0));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0),
        reason: '补跑落屏后初始滚底');
  });

  // B-TEST-R1 单聊 forceScroll 交还承重钉: 发送回声拉取
  // (forceScroll: true) 在途时被 SSE 刷新 (forceScroll: false)
  // 标 dirty 而丢弃, 滚底意图必须交还补跑。隔离掩盖项: 初始滚底
  // 已完成 (_hasInitialScroll 为真), 用户已滚回顶部 (wasNearBottom
  // 为假), 补跑唯一滚底理由就是交还的 forceScroll。删成功支
  // _pendingForceScroll 交还行则补跑不滚底, offset 停在 0 变红。
  testWidgets('单聊交还: 首轮丢弃后补跑仍滚底 (forceScroll 不丢)', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _FakeAgentsApiClient api = _FakeAgentsApiClient();
    api.tasks.add(_task('task-1', '长会话', 7));
    api.messagesByTask['task-1'] = _msgs('task-1', '历史消息', 100);

    await tester.pumpWidget(_agentsPage(api, stream));
    await _frames(tester);
    await tester.tap(find.text('Alice Agent').first);
    await _frames(tester);
    final ScrollController ctrl = _conversationScroll(tester);
    expect(ctrl.position.maxScrollExtent, greaterThan(1000));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0),
        reason: '初始滚底已完成');

    // 用户滚回顶部翻历史; 发送一条, 回声拉取 (forceScroll: true)
    // 被 echoGate 卡住在途。
    ctrl.jumpTo(0.0);
    await tester.pump();
    final Completer<void> gateA = Completer<void>();
    api.echoGate = gateA;
    await tester.enterText(find.byType(TextField).last, '交还滚底一条');
    await tester.tap(find.text('发送'));
    await _frames(tester);
    expect(api.sendCalls, 1);
    // 调用序: 首拉, 发送前共享复核, 回声拉取 (在途)。
    expect(api.messageCalls, <String>['task-1', 'task-1', 'task-1']);

    // 回声拉取在途期间用户又滚回顶部, SSE 刷新触发
    // forceScroll: false 的二次加载, 只标 dirty; 补跑用 gateB 卡住。
    ctrl.jumpTo(0.0);
    await tester.pump();
    expect(ctrl.offset, 0.0);
    final Completer<void> gateB = Completer<void>();
    api.nextMessageGate = gateB;
    stream.emitRefresh();
    await tester.pump(const Duration(milliseconds: 400));
    await _frames(tester);
    expect(api.messageCalls, hasLength(3), reason: '二次触发只标 dirty');

    gateA.complete();
    await _frames(tester);
    expect(api.messageCalls, hasLength(4), reason: '首轮丢弃后补跑一次');
    expect(ctrl.offset, 0.0, reason: '被丢弃的首轮不落屏不滚底');
    // 此刻在顶部, 底部气泡不在 ListView 构建范围内, 不在此断言文案。

    gateB.complete();
    await _frames(tester);
    // 承重断言: 补跑靠交还的 forceScroll 滚到底 (删交还行此处
    // 变红: offset 停在 0)。
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));
    expect(find.text('交还滚底一条'), findsOneWidget);
    expect(find.textContaining('发送中'), findsNothing);
  });

  // B-TEST-R2 单聊 catch 守卫承重钉: 首拉 (forceScroll) 在途被
  // SSE 刷新标 dirty, 首轮抛错, 补跑 gate 卡住的中间帧错误
  // banner 不得落屏 (空列表下 banner 本会整屏显示)。删 catch
  // 守卫块则 _error 被 setState, 中间帧 banner 上屏变红; 补跑
  // 成功后清错落屏。
  testWidgets('单聊守卫: 旧请求抛错不闪错误 banner, 补跑成功清错', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _FakeAgentsApiClient api = _FakeAgentsApiClient();
    api.tasks.add(_task('task-1', '空会话', 7));
    api.messagesByTask['task-1'] = <TaskMessage>[];
    final Completer<void> gate1 = Completer<void>();
    api.nextMessageGate = gate1;
    api.nextMessageError = StateError('旧请求失败');

    await tester.pumpWidget(_agentsPage(api, stream));
    await _frames(tester);
    await tester.tap(find.text('Alice Agent').first);
    await _frames(tester);
    expect(api.messageCalls, <String>['task-1'], reason: '首拉在途被卡住');

    // 在途期间补跑数据就绪, SSE 刷新只标 dirty, 补跑 gate 卡住。
    api.messagesByTask['task-1'] = _msgs('task-1', '补跑消息', 3);
    final Completer<void> gate2 = Completer<void>();
    api.nextMessageGate = gate2;
    stream.emitRefresh();
    await tester.pump(const Duration(milliseconds: 400));
    await _frames(tester);
    expect(api.messageCalls, <String>['task-1'], reason: '二次触发只标 dirty');

    gate1.complete();
    await _frames(tester);
    expect(api.messageCalls, <String>['task-1', 'task-1'],
        reason: '旧请求抛错后仍补跑一次');
    // 承重断言: 补跑在途, 旧错误不得闪 banner (删 catch 守卫
    // 此处变红)。
    expect(find.text('加载消息失败, 请重试'), findsNothing);
    expect(find.textContaining('补跑消息'), findsNothing);

    gate2.complete();
    await _frames(tester);
    expect(find.textContaining('补跑消息'), findsWidgets);
    expect(find.text('加载消息失败, 请重试'), findsNothing);
  });

  // B-TEST-R2 单聊 catch 交还承重钉: 发送回声拉取
  // (forceScroll: true) 在途被 SSE 刷新标 dirty, 首轮抛错被
  // catch 丢弃, 滚底意图必须交还补跑。隔离掩盖同成功支交还
  // 例: 初始滚底已完成, 用户在顶部 (wasNearBottom 假), 补跑
  // 唯一滚底理由是 catch 交还的 forceScroll。删 catch 交还行
  // (或整块守卫) 则补跑不滚底, offset 停在 0 变红。
  testWidgets('单聊交还: 首轮抛错丢弃后补跑仍滚底 (catch 交还)', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1100, 520);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    final _FakeAgentsApiClient api = _FakeAgentsApiClient();
    api.tasks.add(_task('task-1', '长会话', 7));
    api.messagesByTask['task-1'] = _msgs('task-1', '历史消息', 100);

    await tester.pumpWidget(_agentsPage(api, stream));
    await _frames(tester);
    await tester.tap(find.text('Alice Agent').first);
    await _frames(tester);
    final ScrollController ctrl = _conversationScroll(tester);
    expect(ctrl.position.maxScrollExtent, greaterThan(1000));
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0),
        reason: '初始滚底已完成');

    ctrl.jumpTo(0.0);
    await tester.pump();
    final Completer<void> gateA = Completer<void>();
    api.echoGate = gateA;
    api.echoError = StateError('回声拉取失败');
    await tester.enterText(find.byType(TextField).last, '抛错交还一条');
    await tester.tap(find.text('发送'));
    await _frames(tester);
    expect(api.sendCalls, 1);
    expect(api.messageCalls, <String>['task-1', 'task-1', 'task-1']);

    ctrl.jumpTo(0.0);
    await tester.pump();
    expect(ctrl.offset, 0.0);
    final Completer<void> gateB = Completer<void>();
    api.nextMessageGate = gateB;
    stream.emitRefresh();
    await tester.pump(const Duration(milliseconds: 400));
    await _frames(tester);
    expect(api.messageCalls, hasLength(3), reason: '二次触发只标 dirty');

    gateA.complete();
    await _frames(tester);
    expect(api.messageCalls, hasLength(4), reason: '首轮抛错丢弃后补跑一次');
    expect(ctrl.offset, 0.0, reason: '被丢弃的首轮不滚底');
    expect(find.text('加载消息失败, 请重试'), findsNothing);

    gateB.complete();
    await _frames(tester);
    // 承重断言: 补跑靠 catch 交还的 forceScroll 滚到底 (删
    // catch 交还行此处变红: offset 停在 0)。
    expect(ctrl.offset, closeTo(ctrl.position.maxScrollExtent, 1.0));
    expect(find.text('抛错交还一条'), findsOneWidget);
    expect(find.textContaining('发送中'), findsNothing);
    expect(find.text('加载消息失败, 请重试'), findsNothing);
  });
}
