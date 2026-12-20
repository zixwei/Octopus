import 'package:flutter/material.dart';

import '../core/l10n.dart';
import '../core/quota_display.dart';

/// 卡4 (#m3anys 段B): 单账号额度紧凑行。
/// 百分比条 + 剩余/上限+单位 + 重置倒计时 + 状态 + 来源。
/// 无可信 ratio 时条为空轨 (不动画不假装进度), 数字区显示未知。
/// 本行无任何合并额度/自动切号入口 (卡面红线)。
class QuotaSnapshotRow extends StatelessWidget {
  const QuotaSnapshotRow({super.key, required this.view, this.now});

  final QuotaSnapshotView view;

  /// 测试可注入; 为空用当前时间算重置倒计时。
  final DateTime? now;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final double? ratio = view.ratio;
    final Color barColor = switch (view.status) {
      QuotaDisplayStatus.fresh => theme.colorScheme.primary,
      QuotaDisplayStatus.exhausted => theme.colorScheme.error,
      _ => theme.disabledColor,
    };
    return Semantics(
      label: view.compactLine(now: now),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 3),
        child: Row(
          children: <Widget>[
            SizedBox(
              width: 72,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(3),
                child: LinearProgressIndicator(
                  // null ratio 用 0 占位空轨, 不用 indeterminate 动画。
                  value: ratio ?? 0,
                  minHeight: 6,
                  color: barColor,
                  backgroundColor:
                      theme.colorScheme.surfaceContainerHighest,
                ),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                view.compactLine(now: now),
                style: theme.textTheme.bodySmall,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// 成员全部账号的额度行组; 无快照时不渲染 (不显假未知行占位)。
class QuotaSnapshotList extends StatelessWidget {
  const QuotaSnapshotList({super.key, required this.views, this.now});

  final List<QuotaSnapshotView> views;
  final DateTime? now;

  @override
  Widget build(BuildContext context) {
    if (views.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(tr('官方额度'),
            style: Theme.of(context).textTheme.labelMedium),
        for (final QuotaSnapshotView view in views)
          QuotaSnapshotRow(view: view, now: now),
      ],
    );
  }
}
