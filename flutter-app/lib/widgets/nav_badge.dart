import 'package:flutter/material.dart';

import '../core/models.dart';

/// 根据 [count] 生成导航角标文本。
///
/// 当 [count] 小于等于 0 时返回 null（角标隐藏）；
/// 当 [count] 大于 99 时返回 '99+'（上限封顶）；
/// 否则返回对应的数字字符串。
String? navBadgeLabel(int count) {
  if (count <= 0) return null;
  if (count > 99) return '99+';
  return '$count';
}

/// 统计未归档且状态为 'submitted' 或 'working' 的任务数量。
int activeTaskCount(Iterable<TaskItem> tasks) {
  return tasks
      .where((t) => !t.isArchived)
      .where((t) => t.status == 'submitted' || t.status == 'working')
      .length;
}

/// 从未读数据 Map 中读取总数，缺失或负数一律返回 0。
int unreadTotalCount(Map<String, dynamic> data) {
  final total = (data['total'] as num?)?.toInt() ?? 0;
  if (total < 0) return 0;
  return total;
}

/// 导航栏角标组件。
///
/// 当 [count] 小于等于 0 时不显示角标；
/// 大于 99 时显示 '99+'。
/// 深色模式下使用灰色背景，浅色模式下使用红色背景，文字均为白色以保证可读性。
class NavCountBadge extends StatelessWidget {
  const NavCountBadge({super.key, required this.count, required this.child});

  final int count;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final label = navBadgeLabel(count);
    if (label == null) return child;

    final isDark = Theme.of(context).brightness == Brightness.dark;
    final badgeColor =
        isDark ? const Color(0xFF6B7280) : const Color(0xFFE5484D);

    return Badge(
      backgroundColor: badgeColor,
      textColor: Colors.white,
      label: Text(
        label,
        style: const TextStyle(
          fontSize: 10,
          fontWeight: FontWeight.w600,
          height: 1,
        ),
      ),
      padding: const EdgeInsets.symmetric(horizontal: 4),
      alignment: const Alignment(1.15, -1.15),
      child: child,
    );
  }
}
