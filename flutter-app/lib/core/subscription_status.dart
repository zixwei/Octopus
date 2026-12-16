import 'l10n.dart';
/// #c98gun part 2: 客户端订阅状态文案与到期提醒 (纯逻辑, 可单测)。
/// 状态口径以 Hub 为准: valid / pending_verification / expired /
/// revoked / missing。提醒规则: 有效但 7 天内到期 -> 黄色提醒;
/// 已过期 -> 红色; 无记录/待核验 -> 灰色说明。
enum SubscriptionReminderLevel { none, expiringSoon, expired, attention }

class SubscriptionReminder {
  const SubscriptionReminder(this.level, this.text);
  final SubscriptionReminderLevel level;

  /// 追加在成员行后面的短文案, 空串表示不显示。
  final String text;
}

String subscriptionStatusLabel(String s) {
  switch (s) {
    case 'valid':
      return tr('有效');
    case 'missing':
      return tr('无记录');
    case 'expired':
      return tr('已过期');
    case 'pending_verification':
      return tr('待核验');
    case 'revoked':
      return tr('已撤销');
    case '':
      return tr('未知');
    default:
      return trf('待核验 ({0})', <Object?>[s]);
  }
}

/// [now] 可注入以便测试。到期日只显示日期 (本地时区)。
SubscriptionReminder subscriptionReminder(
  String status,
  DateTime? expiresAt, {
  DateTime? now,
}) {
  final DateTime at = now ?? DateTime.now();
  String dateText(DateTime d) {
    final DateTime l = d.toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${l.year}-${two(l.month)}-${two(l.day)}';
  }

  switch (status) {
    case 'valid':
      if (expiresAt == null) {
        return SubscriptionReminder(
            SubscriptionReminderLevel.none, tr('订阅有效'));
      }
      final Duration left = expiresAt.difference(at);
      if (left.isNegative) {
        return SubscriptionReminder(SubscriptionReminderLevel.expired,
            trf('订阅已过期 ({0})', <Object?>[dateText(expiresAt)]));
      }
      if (left <= const Duration(days: 7)) {
        final int days = left.inHours <= 24 ? 1 : (left.inHours / 24).ceil();
        return SubscriptionReminder(SubscriptionReminderLevel.expiringSoon,
            trf('订阅 {0} 天内到期 ({1})', <Object?>[days, dateText(expiresAt)]));
      }
      return SubscriptionReminder(SubscriptionReminderLevel.none,
          trf('订阅有效至 {0}', <Object?>[dateText(expiresAt)]));
    case 'expired':
      return SubscriptionReminder(
          SubscriptionReminderLevel.expired,
          expiresAt == null
              ? tr('订阅已过期')
              : trf('订阅已过期 ({0})', <Object?>[dateText(expiresAt)]));
    case 'pending_verification':
      return SubscriptionReminder(
          SubscriptionReminderLevel.attention, tr('订阅待核验'));
    case 'revoked':
      return SubscriptionReminder(
          SubscriptionReminderLevel.attention, tr('订阅已撤销'));
    case 'missing':
      return SubscriptionReminder(
          SubscriptionReminderLevel.attention, tr('无订阅记录'));
    default:
      return const SubscriptionReminder(SubscriptionReminderLevel.none, '');
  }
}

/// 已暂停成员不可派任务的原因文案; 可派时返回 null。
String? assignmentBlockReason(String agentStatus) {
  if (agentStatus.toLowerCase() == 'suspended') {
    return tr('该成员已暂停, 不能派任务');
  }
  return null;
}
