import 'package:flutter/material.dart';
import 'package:window_manager/window_manager.dart';

import '../theme/app_theme.dart';
import 'window_controls.dart';
import '../core/l10n.dart';

/// 统一顶栏 (PR-A 顶栏重做): 全应用同一条 36px 顶栏, 不再各页各排。
///
/// 布局固定为一行同线:
/// - 左: (可选返回按钮) logo + Octopus + 分隔线 + 当前页标题;
/// - 中: 整段空白都是拖动区 (DragToMoveArea), 无边框窗口靠它拖动;
/// - 右: SSE 状态胶囊常显 (主壳/任务详情传入真实状态时), 其后给
///   MaterialApp.builder 覆盖层的窗口按钮 (最小化/最大化/关闭) 留位,
///   胶囊与三按钮同高同线、不重叠。
///
/// 登录/启动/报错等尚无 SSE 连接的页面不传 [sseLabel]: 不伪造连接
/// 状态, 但品牌、页标题、拖动区与窗口按钮留位与主壳完全一致。
/// 底部一条发丝线与下方内容区衔接, 各页不再自带 AppBar 叠第二层。
class AppTopBar extends StatelessWidget {
  const AppTopBar({
    super.key,
    this.pageTitle,
    this.orgName,
    this.sseLabel,
    this.sseColor,
    this.leading,
    this.actions,
  });

  /// 当前页标题 (如 '任务'); 为空时只显示品牌。
  final String? pageTitle;

  /// 用户给 agent 组织取的显示名 (设置-个性化, prefs displayName);
  /// 非空时显示在品牌旁, 不再只藏在设置里。为空不占位。
  final String? orgName;

  /// SSE 状态文案 (已连接/重连中/已断开); 为空时不显示胶囊。
  final String? sseLabel;

  /// SSE 状态点颜色, 与 [sseLabel] 同传。
  final Color? sseColor;

  /// 左侧附加按钮 (如任务详情的返回), 放在 logo 之前。
  final Widget? leading;

  /// 右侧附加操作 (如主壳的全局搜索按钮), 放在 SSE 胶囊之前。
  final Widget? actions;

  /// 顶栏高与窗口按钮同高, 保证右端同线。
  static const double height = WindowControls.height;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final String? title = pageTitle;
    final String org = (orgName ?? '').trim();
    return Container(
      key: const Key('app-top-bar'),
      height: height,
      child: Row(
        children: <Widget>[
          if (leading != null) leading!,
          Expanded(
            child: DragToMoveArea(
              child: Padding(
                padding: EdgeInsets.only(
                  left: leading == null ? AppSpacing.lg : AppSpacing.xs,
                ),
                child: Row(
                  children: <Widget>[
                    // 新 LOGO 落统一顶栏: 26px 在顶栏内居中,
                    // 顶栏高 = WindowControls.height, 与窗口按钮同线。
                    ClipRRect(
                      borderRadius: BorderRadius.circular(7),
                      child: Image.asset(
                        AppColors.logoAsset(context),
                        width: 26,
                        height: 26,
                      ),
                    ),
                    const SizedBox(width: AppSpacing.sm),
                    Text('Octopus', style: theme.textTheme.labelMedium),
                    if (org.isNotEmpty) ...<Widget>[
                      const SizedBox(width: AppSpacing.md),
                      Container(
                        width: 1,
                        height: 14,
                        color: theme.dividerColor,
                      ),
                      const SizedBox(width: AppSpacing.md),
                      Flexible(
                        child: Text(
                          org,
                          key: const Key('org-name'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.labelMedium?.copyWith(
                            // 小字用文本安全紫 (AA 4.5), 不用 accent。
                            color: theme.brightness == Brightness.dark
                                ? AppColors.accentTextDark
                                : AppColors.accentTextLight,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ],
                    if (title != null && title.isNotEmpty) ...<Widget>[
                      const SizedBox(width: AppSpacing.md),
                      Container(
                        width: 1,
                        height: 14,
                        color: theme.dividerColor,
                      ),
                      const SizedBox(width: AppSpacing.md),
                      Flexible(
                        child: Text(
                          title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.labelMedium?.copyWith(
                            color: theme.colorScheme.onSurface,
                          ),
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
          if (actions != null) actions!,
          if (sseLabel != null)
            SseStatusPill(label: sseLabel!, color: sseColor ?? AppColors.accent),
          // 给右上角窗口按钮覆盖层留位: SSE 胶囊常显且不被三按钮遮挡,
          // 左侧与中部 DragToMoveArea 拖拽区不受影响。
          const SizedBox(width: WindowControls.totalWidth + AppSpacing.sm),
        ],
      ),
    );
  }
}

/// SSE 状态胶囊: 状态点 + 'SSE <状态>', 主壳与任务详情共用同一外观。
class SseStatusPill extends StatelessWidget {
  const SseStatusPill({super.key, required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final bool dark = Theme.of(context).brightness == Brightness.dark;
    return Tooltip(
      message: tr('真实连接状态'),
      child: Container(
        key: const Key('sse-status-pill'),
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.md,
          vertical: AppSpacing.xs,
        ),
        decoration: BoxDecoration(
          color: dark ? AppColors.glassFillDark : AppColors.lightSurface,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: dark ? AppColors.glassBorderDark : AppColors.lightBorder,
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: 8,
              height: 8,
              decoration: BoxDecoration(shape: BoxShape.circle, color: color),
            ),
            const SizedBox(width: AppSpacing.xs),
            Text(
              'SSE $label',
              style: Theme.of(context).textTheme.labelMedium,
            ),
          ],
        ),
      ),
    );
  }
}

/// 各页标题区统一件: 大标题 (titleLarge) + 可选副标题 + 右侧操作,
/// 与顶栏的页标题衔接。各页外边距统一用 [pagePadding], 标题字号、
/// 操作间距不再各页各定 (此前连接器 titleMedium、预算无标题等)。
class PageHeader extends StatelessWidget {
  const PageHeader({
    super.key,
    required this.title,
    this.subtitle,
    this.titleTrailing,
    this.actions = const <Widget>[],
  });

  final String title;
  final String? subtitle;

  /// 紧跟标题右侧的小件 (如任务页的连接模式文字)。
  final Widget? titleTrailing;

  /// 右侧操作按钮, 间距统一 AppSpacing.sm。
  final List<Widget> actions;

  /// 页面内容区统一外边距。
  static const EdgeInsets pagePadding = EdgeInsets.all(AppSpacing.lg);

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    // 被 push 打开的页 (Skillpedia/搜索等顶栏入口) 必须有返回键:
    // 主壳 tab 页 canPop=false 不显示, push 页自动显示, 不靠各页记得加。
    final bool canPop = Navigator.of(context).canPop();
    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: <Widget>[
        if (canPop) ...<Widget>[
          IconButton(
            key: const Key('page-header-back'),
            tooltip: tr('返回'),
            icon: const Icon(Icons.arrow_back),
            onPressed: () => Navigator.of(context).maybePop(),
          ),
          const SizedBox(width: AppSpacing.sm),
        ],
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Flexible(
                    child: Text(
                      title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.titleLarge,
                    ),
                  ),
                  if (titleTrailing != null) ...<Widget>[
                    const SizedBox(width: AppSpacing.sm),
                    titleTrailing!,
                  ],
                ],
              ),
              if (subtitle != null) ...<Widget>[
                const SizedBox(height: AppSpacing.xs),
                Text(subtitle!, style: theme.textTheme.labelMedium),
              ],
            ],
          ),
        ),
        for (int i = 0; i < actions.length; i++) ...<Widget>[
          if (i > 0) const SizedBox(width: AppSpacing.sm),
          actions[i],
        ],
      ],
    );
  }
}
