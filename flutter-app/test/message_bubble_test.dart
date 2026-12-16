import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';

void main() {
  group('TaskMessage bubble labels', () {
    test('maps internal event names to user language', () {
      expect(
        const TaskMessage(messageId: '1', eventType: 'task.body').eventLabel,
        '任务',
      );
      expect(
        const TaskMessage(messageId: '2', eventType: 'reply').eventLabel,
        '回复',
      );
      expect(
        const TaskMessage(messageId: '3', eventType: 'internal.only')
            .eventLabel,
        '消息',
      );
    });

    test('shows time today and date across days in local time', () {
      final DateTime now = DateTime(2026, 12, 15, 9);
      expect(
        TaskMessage(
          messageId: 'today',
          createdAt: DateTime(2026, 12, 15, 2, 8),
        ).timestampLabel(now: now),
        '02:08',
      );
      expect(
        TaskMessage(
          messageId: 'yesterday',
          createdAt: DateTime(2026, 12, 14, 23, 59),
        ).timestampLabel(now: now),
        '12月14日 23:59',
      );
      expect(
        TaskMessage(
          messageId: 'last-year',
          createdAt: DateTime(2025, 12, 31, 23, 59),
        ).timestampLabel(now: now),
        '2025年12月31日 23:59',
      );
      expect(
        const TaskMessage(messageId: 'missing').timestampLabel(now: now),
        isNull,
      );
    });

    test('keeps steps and duration meta line', () {
      expect(
        const TaskMessage(
          messageId: 'meta',
          steps: 1,
          durationSeconds: 96,
          stepsSource: 'reported',
          durationSource: 'reported',
        ).metaLine,
        '步骤 1 · 用时 1分36秒',
      );
      // #malx5y: Hub-derived counts are messages/elapsed, not steps.
      expect(
        const TaskMessage(
          messageId: 'meta2',
          steps: 3,
          durationSeconds: 96,
          stepsSource: 'messages',
          durationSource: 'elapsed',
        ).metaLine,
        '回复 3 条 · 历时 1分36秒',
      );
    });
  });
}
