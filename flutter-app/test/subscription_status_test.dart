import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/subscription_status.dart';

void main() {
  final DateTime now = DateTime.utc(2026, 12, 11, 12);

  test('valid far future shows expiry date, no alarm', () {
    final SubscriptionReminder r = subscriptionReminder(
        'valid', DateTime.utc(2027, 6, 1), now: now);
    expect(r.level, SubscriptionReminderLevel.none);
    expect(r.text, contains('2027-06-01'));
  });

  test('valid within 7 days warns expiring soon', () {
    final SubscriptionReminder r = subscriptionReminder(
        'valid', now.add(const Duration(days: 3)), now: now);
    expect(r.level, SubscriptionReminderLevel.expiringSoon);
    expect(r.text, contains('3 天内到期'));
  });

  test('valid but past expiry reads expired', () {
    final SubscriptionReminder r = subscriptionReminder(
        'valid', now.subtract(const Duration(days: 1)), now: now);
    expect(r.level, SubscriptionReminderLevel.expired);
  });

  test('expired / pending / missing labels', () {
    expect(subscriptionReminder('expired', null, now: now).level,
        SubscriptionReminderLevel.expired);
    expect(subscriptionReminder('pending_verification', null, now: now).text,
        '订阅待核验');
    expect(subscriptionReminder('missing', null, now: now).text, '无订阅记录');
    expect(subscriptionStatusLabel('missing'), '无记录');
    expect(subscriptionStatusLabel('valid'), '有效');
  });

  test('suspended member cannot be assigned', () {
    expect(assignmentBlockReason('Suspended'), isNotNull);
    expect(assignmentBlockReason('Active'), isNull);
  });
}
