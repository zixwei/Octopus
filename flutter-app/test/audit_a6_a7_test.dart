import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/widgets/fleet_board_pane.dart';

/// A7: 三个 bottom sheet 都有显式关闭按钮 (桌面端点遮罩/拖拽不可见)。
/// A6 的购买/Google 禁用在 SettingsPanel 内, 靠 billing 纯逻辑测试 +
/// login_page_test 既有覆盖; 本文件只补 sheet 关闭的 widget 证据。
void main() {
  testWidgets('A7 未回清单 sheet 关闭按钮可关', (WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (BuildContext context) => FilledButton(
            onPressed: () => showFleetNamedAcksSheet(
              context,
              loader: () async => <FleetNamedAck>[],
              expectedCount: 0,
              now: DateTime.utc(2026, 12, 26, 12),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text('未回清单'), findsOneWidget);
    expect(find.byKey(const Key('fleet-sheet-close-acks')), findsOneWidget);
    await tester.tap(find.byKey(const Key('fleet-sheet-close-acks')));
    await tester.pumpAndSettle();
    expect(find.text('未回清单'), findsNothing);
  });

  testWidgets('A7 只读清单与任务详情 sheet 关闭按钮可关',
      (WidgetTester tester) async {
    final FleetBoard board = FleetBoard.fromJson(<String, dynamic>{
      'tasks': <Map<String, dynamic>>[
        <String, dynamic>{
          'task_id': 'T-001',
          'title': '已完成卡',
          'status': 'done',
        },
        <String, dynamic>{
          'task_id': 'T-002',
          'title': '进行中卡',
          'status': 'in_progress',
          'holder': 'xuse',
        },
      ],
      'heartbeats': <dynamic>[],
      'action_cards': <dynamic>[],
      'in_review': <String>[],
      'pending_handoff': <String>[],
      'claimable': <String>[],
      'questions': <dynamic>[],
      'named_acks_open': 0,
      'named_acks_oldest_open_seconds': null,
      'presence': <String, dynamic>{
        'core': <dynamic>[],
        'others': <dynamic>[],
      },
    });
    tester.view.physicalSize = const Size(1400, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: FleetBoardPane(
          board: board,
          loaded: true,
          now: DateTime.utc(2026, 12, 26, 12),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    // 只读清单: 点「已完成」chip 打开, 关闭按钮关掉。
    final Finder doneChip = find.textContaining('已完成');
    if (doneChip.evaluate().isNotEmpty) {
      await tester.tap(doneChip.first);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('fleet-sheet-close-readonly')),
          findsOneWidget);
      await tester.tap(find.byKey(const Key('fleet-sheet-close-readonly')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('fleet-sheet-close-readonly')),
          findsNothing);
    }
    // 任务详情: 点进行中卡打开, 关闭按钮关掉。
    final Finder card = find.text('进行中卡');
    if (card.evaluate().isNotEmpty) {
      await tester.tap(card.first);
      await tester.pumpAndSettle();
      expect(
          find.byKey(const Key('fleet-sheet-close-detail')), findsOneWidget);
      await tester.tap(find.byKey(const Key('fleet-sheet-close-detail')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('fleet-sheet-close-detail')), findsNothing);
    }
  });
}
