import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/load_coalescer.dart';
import 'package:octopus/core/models.dart';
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
  int _sent = 0;

  @override
  Future<List<GroupTimelineEntry>> getGroupTimeline(
    String chatId, {
    int? limit,
  }) async {
    timelineCalls++;
    if (timelineGate != null) await timelineGate!.future;
    return List<GroupTimelineEntry>.of(entries);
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
}
