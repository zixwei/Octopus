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
