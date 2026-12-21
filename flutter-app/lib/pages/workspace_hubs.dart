import 'package:flutter/material.dart';

import '../theme/app_theme.dart';
import 'budget_page.dart';
import 'connectors_page.dart';
import 'files_page.dart';
import 'memory_page.dart';
import 'secrets_page.dart';
import 'tasks_page.dart';
import 'workflows_page.dart';
import '../core/l10n.dart';

/// 任务聚合页: 「任务列表」+「工作流」同属任务编排域, 零删减一键切换。
class TasksHubPage extends StatefulWidget {
  const TasksHubPage(
      {super.key, this.initialTab = 0, this.visitGeneration = 0});

  /// 0 = 任务, 1 = 工作流
  final int initialTab;

  /// 顶层导航 visit 代际, 转交当前子页 (工作流) 静默重拉。
  final int visitGeneration;

  @override
  State<TasksHubPage> createState() => _TasksHubPageState();
}

class _TasksHubPageState extends State<TasksHubPage> {
  late int _tab;

  @override
  void initState() {
    super.initState();
    _tab = widget.initialTab.clamp(0, 1);
  }

  @override
  void didUpdateWidget(TasksHubPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.initialTab != widget.initialTab) {
      _tab = widget.initialTab.clamp(0, 1);
    }
  }

  @override
  Widget build(BuildContext context) {
    final Widget body = switch (_tab) {
      1 => WorkflowsPage(visitGeneration: widget.visitGeneration),
      _ => const TasksPage(),
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _HubTabBar(
          tabs: <String>[tr('任务'), tr('工作流')],
          selected: _tab,
          onSelected: (int i) => setState(() => _tab = i),
        ),
        Expanded(child: body),
      ],
    );
  }
}

/// 资源聚合页: 仅包含「文件」「记忆」两项资源页 (默认打开「文件」), 不混入工作流。
class AssetsHubPage extends StatefulWidget {
  const AssetsHubPage(
      {super.key, this.initialTab = 0, this.visitGeneration = 0});

  /// 0 = 文件, 1 = 记忆
  final int initialTab;

  /// 顶层导航 visit 代际, 转交当前子页 (文件/记忆) 静默重拉。
  final int visitGeneration;

  @override
  State<AssetsHubPage> createState() => _AssetsHubPageState();
}

class _AssetsHubPageState extends State<AssetsHubPage> {
  late int _tab;

  @override
  void initState() {
    super.initState();
    _tab = widget.initialTab.clamp(0, 1);
  }

  @override
  void didUpdateWidget(AssetsHubPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.initialTab != widget.initialTab) {
      _tab = widget.initialTab.clamp(0, 1);
    }
  }

  @override
  Widget build(BuildContext context) {
    final Widget body = switch (_tab) {
      1 => MemoryPage(visitGeneration: widget.visitGeneration),
      _ => FilesPage(visitGeneration: widget.visitGeneration),
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _HubTabBar(
          tabs: <String>[tr('文件'), tr('记忆')],
          selected: _tab,
          onSelected: (int i) => setState(() => _tab = i),
        ),
        Expanded(child: body),
      ],
    );
  }
}

/// 工具聚合页 (2026-12-18 合并版):「工具」「预算」「密钥库」三页。
/// 工具不会回复任何问题, 不能 @ 不能派单, 只能被队员调用。
class AdminHubPage extends StatefulWidget {
  const AdminHubPage(
      {super.key, this.initialTab = 0, this.visitGeneration = 0});

  /// 0 = 工具, 1 = 预算, 2 = 密钥库
  final int initialTab;

  /// 顶层导航 visit 代际, 转交当前子页 (工具/预算/密钥库) 静默重拉。
  final int visitGeneration;

  @override
  State<AdminHubPage> createState() => _AdminHubPageState();
}

class _AdminHubPageState extends State<AdminHubPage> {
  late int _tab;

  @override
  void initState() {
    super.initState();
    _tab = widget.initialTab.clamp(0, 2);
  }

  @override
  void didUpdateWidget(AdminHubPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.initialTab != widget.initialTab) {
      _tab = widget.initialTab.clamp(0, 2);
    }
  }

  @override
  Widget build(BuildContext context) {
    final Widget body = switch (_tab) {
      1 => BudgetPage(visitGeneration: widget.visitGeneration),
      2 => SecretsPage(visitGeneration: widget.visitGeneration),
      _ => ConnectorsPage(visitGeneration: widget.visitGeneration),
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _HubTabBar(
          tabs: <String>[tr('工具'), tr('预算'), tr('密钥库')],
          selected: _tab,
          onSelected: (int i) => setState(() => _tab = i),
        ),
        Expanded(child: body),
      ],
    );
  }
}

class _HubTabBar extends StatelessWidget {
  const _HubTabBar({
    required this.tabs,
    required this.selected,
    required this.onSelected,
  });

  final List<String> tabs;
  final int selected;
  final ValueChanged<int> onSelected;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(
          AppSpacing.lg, AppSpacing.md, AppSpacing.lg, 0),
      child: Row(
        children: <Widget>[
          for (int i = 0; i < tabs.length; i++) ...<Widget>[
            if (i > 0) const SizedBox(width: AppSpacing.sm),
            InkWell(
              borderRadius: BorderRadius.circular(AppRadius.small),
              onTap: () => onSelected(i),
              child: Container(
                padding: const EdgeInsets.symmetric(
                    horizontal: AppSpacing.md, vertical: 7),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(AppRadius.small),
                  color: selected == i
                      ? AppColors.accent
                      : theme.colorScheme.surface.withValues(alpha: 0.45),
                  border: Border.all(
                    color: selected == i
                        ? AppColors.accent
                        : theme.dividerColor,
                  ),
                ),
                child: Text(
                  tabs[i],
                  style: theme.textTheme.labelMedium?.copyWith(
                    color: selected == i
                        ? Colors.white
                        : theme.textTheme.bodyMedium?.color,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
