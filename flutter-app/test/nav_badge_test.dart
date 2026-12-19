import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/widgets/nav_badge.dart';

void main() {
  group('navBadgeLabel', () {
    test('returns null for zero and negative counts', () {
      expect(navBadgeLabel(0), isNull);
      expect(navBadgeLabel(-1), isNull);
    });

    test('returns the number for small counts', () {
      expect(navBadgeLabel(1), '1');
      expect(navBadgeLabel(99), '99');
    });

    test('caps at 99+', () {
      expect(navBadgeLabel(100), '99+');
    });
  });

  group('activeTaskCount', () {
    TaskItem t(String id, String status, {DateTime? archivedAt}) => TaskItem(
          taskId: id,
          status: status,
          archivedAt: archivedAt,
        );

    test('counts submitted and working non-archived tasks', () {
      final tasks = [
        t('1', 'submitted'),
        t('2', 'working'),
        t('3', 'done'),
        t('4', 'submitted'),
      ];
      expect(activeTaskCount(tasks), 3);
    });

    test('ignores archived tasks', () {
      final tasks = [
        t('1', 'submitted', archivedAt: DateTime(2026)),
        t('2', 'working'),
      ];
      expect(activeTaskCount(tasks), 1);
    });

    test('returns zero for empty input', () {
      expect(activeTaskCount(const <TaskItem>[]), 0);
    });
  });

  group('unreadTotalCount', () {
    test('reads total from map', () {
      expect(unreadTotalCount({'total': 12}), 12);
    });

    test('returns 0 when total missing', () {
      expect(unreadTotalCount(<String, dynamic>{}), 0);
    });

    test('clamps negative totals to 0', () {
      expect(unreadTotalCount({'total': -5}), 0);
    });
  });

  group('badgeRefreshOnEvent (B1 trigger coverage)', () {
    test('covers agents-page unread source set incl approval/fleet', () {
      for (final String type in <String>[
        'agent.status.changed',
        'task.created',
        'task.status.changed',
        'approval.requested',
        'approval.decided',
        'group.message',
        'blackboard.posted',
        'fleet.decision_needed',
        'resync',
      ]) {
        expect(badgeRefreshOnEvent(type), isTrue, reason: type);
      }
    });

    test('rejects unrelated and near-miss types', () {
      for (final String type in <String>[
        '',
        'connector.connected',
        'budget.updated',
        'approval', // no dot: not a prefixed event
        'fleetx.decision_needed',
        'resync.done',
        'TASK.created',
      ]) {
        expect(badgeRefreshOnEvent(type), isFalse, reason: type);
      }
    });

    test('prefix list is the single source both shells consume', () {
      final String main = File('lib/main.dart').readAsStringSync();
      final String agents =
          File('lib/pages/agents_page.dart').readAsStringSync();
      expect(main, contains('badgeRefreshOnEvent(event.type)'));
      expect(agents, contains('badgeRefreshOnEvent(event.type)'));
      // No hand-copied prefix list left in either shell to drift.
      expect(agents, isNot(contains("startsWith('fleet.')")));
      expect(main, isNot(contains("startsWith('blackboard.')")));
    });

    test('nav switch refreshes badges (local markRead/archive/delete)',
        () {
      final String main = File('lib/main.dart').readAsStringSync();
      expect(main, contains('onDestinationSelected: _selectNav'));
      final int start = main.indexOf('void _selectNav');
      expect(start, greaterThanOrEqualTo(0));
      final String body = main.substring(start, start + 300);
      expect(body, contains('_refreshBadges()'));
      expect(body, contains('_refreshApprovals()'));
    });
  });

  group('BadgeRefreshGate', () {
    test('only latest generation accepted (slow old response dropped)', () {
      final BadgeRefreshGate gate = BadgeRefreshGate();
      final int first = gate.begin();
      final int second = gate.begin();
      expect(gate.accept(first), isFalse);
      expect(gate.accept(second), isTrue);
      final int third = gate.begin();
      expect(gate.accept(second), isFalse);
      expect(gate.accept(third), isTrue);
    });
  });

  group('NavCountBadge', () {
    Future<void> pumpBadge(
      WidgetTester tester, {
      required int count,
      Brightness brightness = Brightness.light,
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: ThemeData(brightness: brightness),
          home: Scaffold(
            body: Center(
              child: NavCountBadge(
                count: count,
                child: const Icon(Icons.home),
              ),
            ),
          ),
        ),
      );
    }

    testWidgets('hides badge when count is 0', (tester) async {
      await pumpBadge(tester, count: 0);
      expect(find.text('0'), findsNothing);
      expect(find.byType(Badge), findsNothing);
    });

    testWidgets('shows count when positive', (tester) async {
      await pumpBadge(tester, count: 5);
      expect(find.text('5'), findsOneWidget);
    });

    testWidgets('caps display at 99+', (tester) async {
      await pumpBadge(tester, count: 150);
      expect(find.text('99+'), findsOneWidget);
    });

    testWidgets('uses red background in light mode', (tester) async {
      await pumpBadge(tester, count: 3, brightness: Brightness.light);
      final badge = tester.widget<Badge>(find.byType(Badge));
      expect(badge.backgroundColor, const Color(0xFFE5484D));
    });

    testWidgets('uses grey background in dark mode', (tester) async {
      await pumpBadge(tester, count: 3, brightness: Brightness.dark);
      final badge = tester.widget<Badge>(find.byType(Badge));
      expect(badge.backgroundColor, const Color(0xFF6B7280));
    });
  });
}
