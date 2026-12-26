import 'package:flutter/material.dart';

import '../core/errors.dart';
import '../core/fleet_board_views.dart';
import '../core/l10n.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';

/// taskflow 第 3 步前端任务板五视图 (设计 v2 窄补 B1-B8)。
/// 窄屏分段切换单列, 宽屏 (>=1100) 五列并排, 同一数据源同一
/// 卡组件。数据/决议/验收动作由 TasksPage 注入, 本组件只呈现
/// 与本地视图状态 (默认落点只首次, 手动锁定, SSE 不拽视图 B3)。
class FleetBoardPane extends StatefulWidget {
  const FleetBoardPane({
    super.key,
    required this.board,
    required this.loaded,
    required this.now,
    this.stale = false,
    this.staleFields = const <String>{},
    this.retainedFields = const <String>{},
    this.clockCalibrated = true,
    this.initialView,
    this.reviewingIds = const <String>{},
    this.bulkReviewing = false,
    this.onReview,
    this.onBulkReview,
    this.resolvingIds = const <String>{},
    this.resolveUnsupported = false,
    this.onResolve,
    this.onOpenNamedAcks,
    this.onOpenHubTask,
    this.onViewChanged,
  });

  final FleetBoard board;

  /// 首块 board 是否已到达 (默认落点只在首次到达时应用)。
  final bool loaded;

  /// 校准时钟 now (B6), 页面每 30 秒推进重建。
  final DateTime now;

  /// 整板 stale (拉取失败保留旧板)。
  final bool stale;

  /// 单字段坏形状 stale 集与已保留上次好数据集 (B7)。
  final Set<String> staleFields;
  final Set<String> retainedFields;
  final bool clockCalibrated;

  /// 深链视图 (优先于默认落点)。
  final FleetBoardView? initialView;
  final Set<String> reviewingIds;
  final bool bulkReviewing;
  final void Function(FleetTask task, bool accept)? onReview;
  final VoidCallback? onBulkReview;
  final Set<String> resolvingIds;

  /// 老 Hub 无决议接口 (404): 选项禁用只读 (B4)。
  final bool resolveUnsupported;
  final void Function(FleetQuestion question, String option)? onResolve;
  final VoidCallback? onOpenNamedAcks;
  final void Function(String hubTaskId)? onOpenHubTask;
  final void Function(FleetBoardView view)? onViewChanged;

  @override
  State<FleetBoardPane> createState() => _FleetBoardPaneState();
}

class _FleetBoardPaneState extends State<FleetBoardPane> {
  FleetBoardView _view = FleetBoardView.inProgress;
  bool _manual = false;
  bool _defaultApplied = false;
  final Map<FleetBoardView, ScrollController> _controllers =
      <FleetBoardView, ScrollController>{
    for (final FleetBoardView v in FleetBoardView.values) v: ScrollController(),
  };

  @override
  void initState() {
    super.initState();
    if (widget.initialView != null) {
      _view = widget.initialView!;
      _manual = true;
      _defaultApplied = true;
    } else if (widget.loaded) {
      _applyDefault();
    }
  }

  @override
  void didUpdateWidget(FleetBoardPane oldWidget) {
    super.didUpdateWidget(oldWidget);
    // B3: 默认落点只许首次; 之后刷新/计数变化/新 Q 都不拽视图。
    if (!_defaultApplied && !_manual && widget.loaded) {
      _applyDefault();
    }
  }

  void _applyDefault() {
    final FleetBoardViews views = FleetBoardViews.of(widget.board);
    _view =
        views.ownerBadge > 0 ? FleetBoardView.owner : FleetBoardView.inProgress;
    _defaultApplied = true;
  }

  @override
  void dispose() {
    for (final ScrollController c in _controllers.values) {
      c.dispose();
    }
    super.dispose();
  }

  void _select(FleetBoardView view) {
    setState(() {
      _view = view;
      _manual = true;
      _defaultApplied = true;
    });
    widget.onViewChanged?.call(view);
  }

  String _viewLabel(FleetBoardView view) => switch (view) {
        FleetBoardView.claimable => tr('待领'),
        FleetBoardView.inProgress => tr('进行中'),
        FleetBoardView.pendingHandoff => tr('待接手'),
        FleetBoardView.inReview => tr('待审'),
        FleetBoardView.owner => tr('待主人决定'),
      };

  /// 徽标文案 (B7): 正常显数字 (含真 0), 缺失显「?」, 坏形状
  /// 保留上次数字加 stale 点, 无上次好数据显「!」。
  String _badgeText(FleetBoardView view, FleetBoardViews views) {
    final String? field = switch (view) {
      FleetBoardView.claimable => 'claimable',
      FleetBoardView.pendingHandoff => 'pending_handoff',
      FleetBoardView.inReview => 'in_review',
      FleetBoardView.owner => 'questions',
      FleetBoardView.inProgress => null,
    };
    if (field == null) return '${views.badgeFor(view)}';
    final FleetFieldState state = widget.board.fieldState(field);
    if (state == FleetFieldState.missing) return '?';
    if (state == FleetFieldState.bad) {
      // B-2: 保留上次好数据或 tasks 派生兜底的字段显数字加
      // stale 点; 无兜底才显「!」。
      final bool derived =
          field == 'pending_handoff' || field == 'in_review';
      return (derived || widget.retainedFields.contains(field))
          ? '${views.badgeFor(view)}•'
          : '!';
    }
    return '${views.badgeFor(view)}';
  }

  @override
  Widget build(BuildContext context) {
    final FleetBoardViews views = FleetBoardViews.of(widget.board);
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool wide = constraints.maxWidth >= 1100;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            _statusBar(context, views),
            const SizedBox(height: AppSpacing.xs),
            _presenceStrip(context),
            const SizedBox(height: AppSpacing.sm),
            if (wide)
              Expanded(child: _wideColumns(context, views))
            else ...<Widget>[
              _segmented(context, views),
              const SizedBox(height: AppSpacing.sm),
              Expanded(child: _viewList(context, views, _view)),
            ],
          ],
        );
      },
    );
  }

  Widget _statusBar(BuildContext context, FleetBoardViews views) {
    final FleetBoard board = widget.board;
    final FleetFieldState namedState = board.fieldState('named_acks');
    final String namedText;
    if (namedState == FleetFieldState.missing) {
      namedText = tr('未回 未知 (Hub 版本过旧)');
    } else if (namedState == FleetFieldState.bad &&
        !widget.retainedFields.contains('named_acks')) {
      namedText = tr('未回 数据异常');
    } else {
      final int count = board.namedAcksOpen ?? 0;
      final int? oldest = board.namedAcksOldestSeconds;
      final String oldestText = (count > 0 && oldest != null)
          ? trf(', 最老 {0}', <Object?>[
              fleetWaitingText(
                widget.now.subtract(Duration(seconds: oldest)),
                widget.now,
              )
            ])
          : '';
      namedText = trf('未回 {0}{1}{2}', <Object?>[
        count,
        oldestText,
        namedState == FleetFieldState.bad ? '•' : '',
      ]);
    }
    return Wrap(
      spacing: AppSpacing.sm,
      runSpacing: AppSpacing.xs,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: <Widget>[
        ActionChip(
          key: const ValueKey<String>('fleet-named-acks-chip'),
          avatar: const Icon(Icons.mark_email_unread_outlined, size: 16),
          label: Text(namedText),
          onPressed: widget.onOpenNamedAcks,
        ),
        ActionChip(
          label: Text(trf(
              '待主人决定 {0}', <Object?>[_badgeText(FleetBoardView.owner, views)])),
          onPressed: () => _select(FleetBoardView.owner),
        ),
        ActionChip(
          label: Text(trf('已完成 {0}', <Object?>[views.done.length])),
          onPressed: () => _showReadOnlyList(context, tr('已完成'), views.done),
        ),
        ActionChip(
          label: Text(trf('已作废 {0}', <Object?>[views.voided.length])),
          onPressed: () => _showReadOnlyList(context, tr('已作废'), views.voided),
        ),
        if (widget.stale)
          Chip(
            avatar: const Icon(Icons.cloud_off_outlined, size: 16),
            label: Text(tr('任务验收待审没拉到, 可能还有待处理事项')),
          ),
        // B-2: action_cards 单区 stale 点渲染在状态条。
        if (widget.staleFields.contains('action_cards') ||
            board.fieldState('action_cards') == FleetFieldState.bad)
          Chip(
            key: const ValueKey<String>('fleet-stale-action-cards'),
            avatar: const Icon(Icons.cloud_off_outlined, size: 16),
            label: Text('${tr('动作卡数据没拉到最新')}•'),
          ),
        if (!widget.clockCalibrated)
          Chip(
            avatar: const Icon(Icons.schedule_outlined, size: 16),
            label: Text(tr('时钟未校准')),
          ),
      ],
    );
  }

  void _showReadOnlyList(
      BuildContext context, String title, List<FleetTask> tasks) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (BuildContext sheetContext) => SafeArea(
        child: SizedBox(
          height: MediaQuery.of(sheetContext).size.height * 0.6,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Padding(
                padding: const EdgeInsets.all(AppSpacing.md),
                child: Row(children: <Widget>[
                  Expanded(
                    child: Text(
                        trf('{0} ({1})', <Object?>[title, tasks.length]),
                        style:
                            Theme.of(sheetContext).textTheme.titleMedium),
                  ),
                  IconButton(
                    key: const Key('fleet-sheet-close-readonly'),
                    icon: const Icon(Icons.close),
                    tooltip: tr('关闭'),
                    onPressed: () => Navigator.of(sheetContext).pop(),
                  ),
                ]),
              ),
              Expanded(
                child: tasks.isEmpty
                    ? Center(child: Text(tr('暂无')))
                    : ListView.builder(
                        itemCount: tasks.length,
                        itemBuilder: (BuildContext c, int i) => ListTile(
                          title: Text(tasks[i].title.isEmpty
                              ? tasks[i].taskId
                              : tasks[i].title),
                          subtitle: Text(tasks[i].taskId),
                        ),
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _presenceStrip(BuildContext context) {
    final FleetBoard board = widget.board;
    final FleetFieldState state = board.fieldState('presence');
    if (state == FleetFieldState.missing) {
      return Text(tr('在场状态未知 (Hub 版本过旧)'),
          style: Theme.of(context).textTheme.bodySmall);
    }
    if (state == FleetFieldState.bad &&
        !widget.retainedFields.contains('presence')) {
      return Text(tr('在场状态数据异常'), style: Theme.of(context).textTheme.bodySmall);
    }
    final List<FleetPresenceEntry> all = <FleetPresenceEntry>[
      ...board.presenceCore,
      ...board.presenceOthers,
    ];
    if (all.isEmpty) {
      return Text(tr('暂无在场数据'), style: Theme.of(context).textTheme.bodySmall);
    }
    // core 六人固定序加 others 全显 (Wrap 不横滑藏人, B5)。
    return Wrap(
      spacing: AppSpacing.sm,
      runSpacing: AppSpacing.xs,
      children: <Widget>[
        for (final FleetPresenceEntry e in all)
          Chip(
            avatar:
                Icon(Icons.circle, size: 10, color: _presenceColor(e.state)),
            label: Text(
              '${e.name.isEmpty ? e.agentId : e.name} '
              '${fleetPresenceLabel(e.state)} · '
              '${e.at == null ? tr('从未上报') : fleetRelativeText(e.at!, widget.now)}',
            ),
          ),
      ],
    );
  }

  Color _presenceColor(String state) => switch (state) {
        'working' || 'idle' => Colors.green,
        'blocked' => Colors.amber,
        'lost' || 'not_connected' => Colors.red,
        _ => Colors.grey,
      };

  Widget _segmented(BuildContext context, FleetBoardViews views) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: SegmentedButton<FleetBoardView>(
        segments: <ButtonSegment<FleetBoardView>>[
          for (final FleetBoardView v in FleetBoardView.values)
            ButtonSegment<FleetBoardView>(
              value: v,
              label: Text('${_viewLabel(v)} ${_badgeText(v, views)}'),
            ),
        ],
        selected: <FleetBoardView>{_view},
        onSelectionChanged: (Set<FleetBoardView> s) => _select(s.first),
      ),
    );
  }

  Widget _wideColumns(BuildContext context, FleetBoardViews views) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        for (final FleetBoardView v in FleetBoardView.values)
          Expanded(
            child: Padding(
              padding: const EdgeInsets.only(right: AppSpacing.sm),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    '${_viewLabel(v)} ${_badgeText(v, views)}',
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  Expanded(child: _viewList(context, views, v)),
                ],
              ),
            ),
          ),
      ],
    );
  }

  /// 单视图列表: 分节标题与卡混排, ListView.builder 懒加载。
  Widget _viewList(
      BuildContext context, FleetBoardViews views, FleetBoardView view) {
    final List<Widget Function()> items = _viewItems(context, views, view);
    return ListView.builder(
      key: PageStorageKey<String>('fleet-view-${fleetViewName(view)}'),
      controller: _controllers[view],
      itemCount: items.length,
      itemBuilder: (BuildContext context, int i) => Padding(
        padding: const EdgeInsets.only(bottom: AppSpacing.sm),
        child: items[i](),
      ),
    );
  }

  Widget _section(String text) => Padding(
        padding: const EdgeInsets.only(top: AppSpacing.xs),
        child: Text(text, style: const TextStyle(fontWeight: FontWeight.w600)),
      );

  Widget _banner(String text) => Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Text(text),
        ),
      );

  Widget _empty(String text) => Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Text(text),
      );

  FleetTaskCard _card(FleetTask task, {String? extraMark}) {
    return FleetTaskCard(
      task: task,
      board: widget.board,
      now: widget.now,
      extraMark: extraMark,
      reviewing:
          widget.bulkReviewing || widget.reviewingIds.contains(task.taskId),
      onReview: widget.onReview,
      onOpenHubTask: widget.onOpenHubTask,
    );
  }

  List<Widget Function()> _viewItems(
      BuildContext context, FleetBoardViews views, FleetBoardView view) {
    final FleetBoard board = widget.board;
    switch (view) {
      case FleetBoardView.claimable:
        final FleetFieldState state = board.fieldState('claimable');
        final List<Widget Function()> items = <Widget Function()>[];
        if (state == FleetFieldState.missing) {
          items.add(() => _banner(tr('可领状态未知 (Hub 版本过旧), 下面是全部待领卡')));
          final List<FleetTask> open = board.tasks
              .where((FleetTask t) => t.status == 'open')
              .toList()
            ..sort((FleetTask a, FleetTask b) => a.taskId.compareTo(b.taskId));
          for (final FleetTask t in open) {
            items.add(() => _card(t, extraMark: tr('可领状态未知')));
          }
          if (open.isEmpty) items.add(() => _empty(tr('暂无待领卡')));
          return items;
        }
        if (state == FleetFieldState.bad &&
            !widget.retainedFields.contains('claimable')) {
          items.add(() => _banner(tr('可领数据异常, 下面是全部待领卡')));
          final List<FleetTask> open = board.tasks
              .where((FleetTask t) => t.status == 'open')
              .toList()
            ..sort((FleetTask a, FleetTask b) => a.taskId.compareTo(b.taskId));
          for (final FleetTask t in open) {
            items.add(() => _card(t, extraMark: tr('可领状态未知')));
          }
          if (open.isEmpty) items.add(() => _empty(tr('暂无待领卡')));
          return items;
        }
        if (state == FleetFieldState.bad) {
          items.add(() => _banner(tr('可领数据没拉到最新, 显示上次数据')));
        }
        items.add(() =>
            _section(trf('可领 ({0})', <Object?>[views.claimableTasks.length])));
        if (views.claimableTasks.isEmpty) {
          items.add(() => _empty(tr('暂无可领卡')));
        }
        for (final FleetTask t in views.claimableTasks) {
          items.add(() => _card(t));
        }
        items.add(() =>
            _section(trf('暂不可领 ({0})', <Object?>[views.unclaimable.length])));
        if (views.unclaimable.isEmpty) {
          items.add(() => _empty(tr('暂无暂不可领卡')));
        }
        for (final UnclaimableCard c in views.unclaimable) {
          final String mark = switch (c.reason) {
            UnclaimableReason.frozen => tr('暂不可领: 领取冻结'),
            UnclaimableReason.blockingRelease =>
              trf('暂不可领: 堵版, 等 {0}', <Object?>[c.blockingId]),
            UnclaimableReason.waitingQuestion => tr('暂不可领: 等决议 Q'),
            UnclaimableReason.waitingDependency => c.dependencyKnown
                ? trf('暂不可领: 等依赖 {0}', <Object?>[c.dependencyId])
                : trf('暂不可领: 依赖未知 {0}', <Object?>[c.dependencyId]),
            UnclaimableReason.backendExcluded => tr('暂不可领 (后端未列入 claimable)'),
          };
          items.add(() => _card(c.task, extraMark: mark));
        }
        return items;
      case FleetBoardView.inProgress:
        final List<Widget Function()> items = <Widget Function()>[];
        // B-2: heartbeats 单区 stale 点渲染在进行中视图顶部。
        if (widget.staleFields.contains('heartbeats') ||
            board.fieldState('heartbeats') == FleetFieldState.bad) {
          items.add(() => Card(
                key: const ValueKey<String>('fleet-stale-heartbeats'),
                margin: EdgeInsets.zero,
                child: Padding(
                  padding: const EdgeInsets.all(AppSpacing.md),
                  child: Text('${tr('心跳数据没拉到最新')}•'),
                ),
              ));
        }
        if (views.inProgress.isEmpty && views.unknownStatus.isEmpty) {
          items.add(() => _empty(tr('暂无进行中卡')));
        }
        for (final FleetTask t in views.inProgress) {
          items.add(() => _card(t));
        }
        if (views.unknownStatus.isNotEmpty) {
          items.add(() => _section(
              trf('未知状态 ({0})', <Object?>[views.unknownStatus.length])));
          for (final FleetTask t in views.unknownStatus) {
            items.add(() =>
                _card(t, extraMark: trf('未知状态: {0}', <Object?>[t.status])));
          }
        }
        return items;
      case FleetBoardView.pendingHandoff:
        if (views.pendingHandoff.isEmpty) {
          return <Widget Function()>[() => _empty(tr('暂无待接手卡'))];
        }
        return <Widget Function()>[
          for (final FleetTask t in views.pendingHandoff) () => _card(t),
        ];
      case FleetBoardView.inReview:
        final List<Widget Function()> items = <Widget Function()>[];
        final int bulkCount = views.inReview
            .where((FleetTask t) =>
                t.ownerCanReview && !widget.reviewingIds.contains(t.taskId))
            .length;
        if (bulkCount > 0 && widget.onBulkReview != null) {
          items.add(() => Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.tonal(
                  onPressed: widget.bulkReviewing ? null : widget.onBulkReview,
                  child: Text(widget.bulkReviewing
                      ? tr('验收中…')
                      : trf('一键验收 ({0})', <Object?>[bulkCount])),
                ),
              ));
        }
        if (views.inReview.isEmpty) {
          items.add(() => _empty(tr('暂无待审卡')));
        }
        for (final FleetTask t in views.inReview) {
          items.add(() => _card(t));
        }
        return items;
      case FleetBoardView.owner:
        final FleetFieldState state = board.fieldState('questions');
        if (state == FleetFieldState.missing) {
          return <Widget Function()>[
            () => _banner(tr('待主人决定未知 (Hub 版本过旧)')),
          ];
        }
        if (state == FleetFieldState.bad &&
            !widget.retainedFields.contains('questions')) {
          return <Widget Function()>[() => _banner(tr('待主人决定数据异常'))];
        }
        final List<Widget Function()> items = <Widget Function()>[];
        if (state == FleetFieldState.bad) {
          items.add(() => _banner(tr('待主人决定没拉到最新, 显示上次数据')));
        }
        if (widget.resolveUnsupported) {
          items.add(() => _banner(tr('Hub 版本不支持决议, 请升级 Hub 后再决议')));
        }
        if (views.ownerQuestions.isEmpty) {
          items.add(() => _empty(tr('暂无待主人决定的事')));
        }
        for (final FleetQuestion q in views.ownerQuestions) {
          items.add(() => FleetQuestionCard(
                question: q,
                now: widget.now,
                resolving: widget.resolvingIds.contains(q.questionId),
                unsupported: widget.resolveUnsupported,
                onResolve: widget.onResolve,
              ));
        }
        return items;
    }
  }
}

/// 舰队任务卡 (五视图共用): holder/attempt/租约/心跳/category/
/// 交接/结论标齐; 点卡开详情抽屉 (snapshot/events/attempts)。
class FleetTaskCard extends StatelessWidget {
  const FleetTaskCard({
    super.key,
    required this.task,
    required this.board,
    required this.now,
    this.extraMark,
    this.reviewing = false,
    this.onReview,
    this.onOpenHubTask,
  });

  final FleetTask task;
  final FleetBoard board;
  final DateTime now;
  final String? extraMark;
  final bool reviewing;
  final void Function(FleetTask task, bool accept)? onReview;
  final void Function(String hubTaskId)? onOpenHubTask;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final FleetHeartbeat? hb = fleetHeartbeatFor(board, task);
    final FleetLeaseView lease = fleetLeaseView(
      task,
      now: now,
      backendLeaseExpired: hb?.leaseExpired ?? false,
      hasHeartbeat: hb != null,
    );
    final Color? leaseColor = switch (lease.state) {
      FleetLeaseState.expired => theme.colorScheme.error,
      FleetLeaseState.dueAwaitingBackend => Colors.amber.shade800,
      FleetLeaseState.dueNoHeartbeat => Colors.amber.shade800,
      _ => null,
    };
    final String? category = fleetCategoryLabel(task.category);
    final List<String> marks = <String>[
      if (extraMark != null) extraMark!,
      if (task.claimFrozen) tr('领取冻结'),
      if (task.status == 'blocked') tr('卡住'),
      if (task.status == 'suspended') tr('挂起'),
      if (task.reassignedFrom.isNotEmpty)
        trf('已改派 (原 {0})', <Object?>[task.reassignedFrom.join(', ')]),
      if (task.conclusionStale) tr('结论已过期'),
    ];
    return Card(
      margin: EdgeInsets.zero,
      child: InkWell(
        onTap: () => _showDetail(context),
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                      task.title.isEmpty ? task.taskId : task.title,
                      style: theme.textTheme.titleMedium,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  if (category != null)
                    Chip(
                      label: Text(category),
                      backgroundColor: theme.colorScheme.errorContainer,
                    ),
                  Chip(
                    label: Text(
                        task.statusLabel ?? fleetTaskStatusLabel(task.status)),
                  ),
                ],
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                trf('舰队 {0} · 持有人: {1} · 尝试: {2}', <Object?>[
                  task.taskId,
                  task.holder ?? tr('无持有者'),
                  task.currentAttempt ?? '-',
                ]),
                style: theme.textTheme.bodySmall,
              ),
              Text(
                lease.text,
                style: theme.textTheme.bodySmall?.copyWith(color: leaseColor),
              ),
              if (hb != null && hb.line.isNotEmpty)
                Text(
                  hb.overdue
                      ? trf('心跳: {0} (超时未报)', <Object?>[hb.line])
                      : trf('心跳: {0}', <Object?>[hb.line]),
                  style: theme.textTheme.bodySmall,
                )
              else if (task.holder != null && task.holder!.isNotEmpty)
                Text(tr('无心跳记录'), style: theme.textTheme.bodySmall),
              if (task.status == 'pending_handoff') ...<Widget>[
                Text(
                  trf('交接: {0} -> {1}', <Object?>[
                    task.handoffFrom ?? '-',
                    task.assignee ?? '-',
                  ]),
                  style: theme.textTheme.bodySmall,
                ),
                Text(
                  task.handoffAt == null
                      ? fleetAckStageLabel(task.ackStage)
                      : '${fleetWaitingText(task.handoffAt!, now)} · '
                          '${fleetAckStageLabel(task.ackStage)}',
                  style: theme.textTheme.bodySmall,
                ),
              ],
              if (task.dispatcher != null || task.reviewer != null)
                Text(
                  trf('派单: {0} · 验收: {1}', <Object?>[
                    task.dispatcher ?? '-',
                    task.reviewer ?? '-',
                  ]),
                  style: theme.textTheme.bodySmall,
                ),
              if (task.conclusionHead != null || task.conclusionVerdict != null)
                Text(
                  trf('结论: {0} {1}', <Object?>[
                    task.conclusionVerdict ?? '',
                    task.conclusionHead ?? '',
                  ]),
                  style: theme.textTheme.bodySmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              for (final String mark in marks)
                Text(mark,
                    style: theme.textTheme.bodySmall
                        ?.copyWith(color: theme.colorScheme.error)),
              if (task.blocker.isNotEmpty && task.blocker != 'none')
                Text(trf('卡点: {0}', <Object?>[task.blocker]),
                    style: theme.textTheme.bodySmall),
              if (task.status == 'in_review' &&
                  onReview != null &&
                  task.ownerCanReview)
                Row(children: <Widget>[
                  FilledButton(
                    onPressed: reviewing ? null : () => onReview!(task, true),
                    child: Text(tr('验收通过')),
                  ),
                  const SizedBox(width: AppSpacing.sm),
                  OutlinedButton(
                    onPressed: reviewing ? null : () => onReview!(task, false),
                    child: Text(tr('退回')),
                  ),
                ])
              else if (task.status == 'in_review')
                Text(
                  trf('等 {0} 验收',
                      <Object?>[task.reviewer ?? task.dispatcher ?? '-']),
                  style: theme.textTheme.bodySmall,
                ),
            ],
          ),
        ),
      ),
    );
  }

  void _showDetail(BuildContext context) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (BuildContext sheetContext) => SafeArea(
        child: SizedBox(
          height: MediaQuery.of(sheetContext).size.height * 0.75,
          child: ListView(
            padding: const EdgeInsets.all(AppSpacing.md),
            children: <Widget>[
              Row(children: <Widget>[
                Expanded(
                  child: Text(task.title.isEmpty ? task.taskId : task.title,
                      style: Theme.of(sheetContext).textTheme.titleMedium),
                ),
                IconButton(
                  key: const Key('fleet-sheet-close-detail'),
                  icon: const Icon(Icons.close),
                  tooltip: tr('关闭'),
                  onPressed: () => Navigator.of(sheetContext).pop(),
                ),
              ]),
              Text(trf('舰队 {0} · {1}', <Object?>[
                task.taskId,
                task.statusLabel ?? fleetTaskStatusLabel(task.status),
              ])),
              if (task.hubTaskId != null && onOpenHubTask != null)
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.tonal(
                    onPressed: () {
                      Navigator.of(sheetContext).pop();
                      onOpenHubTask!(task.hubTaskId!);
                    },
                    child: Text(tr('打开关联 Hub 任务')),
                  ),
                ),
              const SizedBox(height: AppSpacing.sm),
              Text(tr('快照'),
                  style: Theme.of(sheetContext).textTheme.titleSmall),
              if (task.snapshot.isEmpty) Text(tr('暂无快照')),
              for (final MapEntry<String, dynamic> e in task.snapshot.entries)
                if (e.value != null && '${e.value}'.isNotEmpty)
                  Text('${e.key}: ${e.value}'),
              const SizedBox(height: AppSpacing.sm),
              Text(trf('尝试 ({0})', <Object?>[task.attempts.length]),
                  style: Theme.of(sheetContext).textTheme.titleSmall),
              for (final Map<String, dynamic> a in task.attempts)
                Text('${a['attempt_id'] ?? ''} · ${a['role'] ?? ''} · '
                    '${a['status'] ?? ''}'),
              const SizedBox(height: AppSpacing.sm),
              Text(trf('事件 ({0})', <Object?>[task.events.length]),
                  style: Theme.of(sheetContext).textTheme.titleSmall),
              for (final Map<String, dynamic> e in task.events)
                Text('${e['at'] ?? ''} ${e['role'] ?? ''} '
                    '${e['verb'] ?? ''} ${e['detail'] ?? ''}'),
            ],
          ),
        ),
      ),
    );
  }
}

/// 待主人决定 Q 卡: 选项按钮/推荐/不可逆/到期默认倒计时/
/// escalated/default_executed 标齐; 不可逆先二次确认 (B4)。
class FleetQuestionCard extends StatelessWidget {
  const FleetQuestionCard({
    super.key,
    required this.question,
    required this.now,
    this.resolving = false,
    this.unsupported = false,
    this.onResolve,
  });

  final FleetQuestion question;
  final DateTime now;

  /// 提交中: 全部选项禁用加进度标, 同一 Q 只发一次在途请求。
  final bool resolving;
  final bool unsupported;
  final void Function(FleetQuestion question, String option)? onResolve;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final FleetQuestion q = question;
    final List<String> marks = <String>[
      if (!q.reversible) tr('不可逆'),
      if (q.escalated) tr('已升级'),
      if (q.defaultExecuted) tr('已按默认执行'),
    ];
    String? defaultText;
    if (q.defaultOption != null && q.defaultAt != null) {
      final String label = q.options[q.defaultOption] ?? q.defaultOption!;
      final Duration left = q.defaultAt!.toUtc().difference(now.toUtc());
      defaultText = left > Duration.zero
          ? trf('到期默认: {0} ({1} 后)', <Object?>[
              label,
              fleetWaitingText(now, q.defaultAt!).replaceFirst(tr('已等 '), ''),
            ])
          : trf('到期默认: {0} (已到期)', <Object?>[label]);
    }
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(q.text, style: theme.textTheme.titleMedium),
            if (marks.isNotEmpty)
              Text(marks.join(' · '),
                  style: theme.textTheme.bodySmall
                      ?.copyWith(color: theme.colorScheme.error)),
            if (defaultText != null)
              Text(defaultText, style: theme.textTheme.bodySmall),
            if (resolving)
              Row(children: <Widget>[
                const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
                const SizedBox(width: AppSpacing.sm),
                Text(tr('提交中…')),
              ]),
            const SizedBox(height: AppSpacing.sm),
            Wrap(
              spacing: AppSpacing.sm,
              runSpacing: AppSpacing.sm,
              children: <Widget>[
                for (final MapEntry<String, String> option in q.options.entries)
                  FilledButton.tonal(
                    onPressed: (resolving || unsupported || onResolve == null)
                        ? null
                        : () => _pick(context, option),
                    child: Text(
                      q.recommendation == option.key
                          ? trf('{0} (推荐)', <Object?>[
                              option.value.isEmpty ? option.key : option.value
                            ])
                          : (option.value.isEmpty ? option.key : option.value),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _pick(
      BuildContext context, MapEntry<String, String> option) async {
    if (!question.reversible) {
      final bool? ok = await showDialog<bool>(
        context: context,
        builder: (BuildContext dialogContext) => AlertDialog(
          title: Text(tr('确认决定')),
          content: Text(trf('选择「{0}」。不可逆, 提交后不能改。', <Object?>[
            option.value.isEmpty ? option.key : option.value,
          ])),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: Text(tr('取消')),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: Text(tr('确认提交')),
            ),
          ],
        ),
      );
      if (ok != true) return;
    }
    onResolve?.call(question, option.key);
  }
}

/// 未回清单抽屉 (B8): tenant 身份查全部, 只读无 ack/void 入口,
/// 403 显无权不显空清单, 渲染上限 100 条展开不丢条, 计数以
/// board.named_acks_open 为准不一致明示。
Future<void> showFleetNamedAcksSheet(
  BuildContext context, {
  required Future<List<FleetNamedAck>> Function() loader,
  required int? expectedCount,
  required DateTime now,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    builder: (BuildContext sheetContext) => _NamedAcksSheet(
      loader: loader,
      expectedCount: expectedCount,
      now: now,
    ),
  );
}

class _NamedAcksSheet extends StatefulWidget {
  const _NamedAcksSheet({
    required this.loader,
    required this.expectedCount,
    required this.now,
  });

  final Future<List<FleetNamedAck>> Function() loader;
  final int? expectedCount;
  final DateTime now;

  @override
  State<_NamedAcksSheet> createState() => _NamedAcksSheetState();
}

class _NamedAcksSheetState extends State<_NamedAcksSheet> {
  late Future<List<FleetNamedAck>> _future;
  bool _expanded = false;

  @override
  void initState() {
    super.initState();
    _future = widget.loader();
  }

  void _reload() {
    setState(() {
      _future = widget.loader();
      _expanded = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: SizedBox(
        height: MediaQuery.of(context).size.height * 0.7,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.all(AppSpacing.md),
              child: Row(children: <Widget>[
                Expanded(
                  child: Text(tr('未回清单'),
                      style: Theme.of(context).textTheme.titleMedium),
                ),
                IconButton(
                  icon: const Icon(Icons.refresh),
                  tooltip: tr('刷新'),
                  onPressed: _reload,
                ),
                IconButton(
                  key: const Key('fleet-sheet-close-acks'),
                  icon: const Icon(Icons.close),
                  tooltip: tr('关闭'),
                  onPressed: () => Navigator.of(context).pop(),
                ),
              ]),
            ),
            Expanded(
              child: FutureBuilder<List<FleetNamedAck>>(
                future: _future,
                builder: (BuildContext context,
                    AsyncSnapshot<List<FleetNamedAck>> snapshot) {
                  if (snapshot.connectionState == ConnectionState.waiting) {
                    return const Center(child: CircularProgressIndicator());
                  }
                  if (snapshot.hasError) {
                    final Object error = snapshot.error!;
                    final bool forbidden =
                        error is ApiException && error.statusCode == 403;
                    return Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: <Widget>[
                          Text(forbidden ? tr('无权查看未回清单') : tr('未回清单没拉到, 请重试')),
                          const SizedBox(height: AppSpacing.sm),
                          FilledButton(
                            onPressed: _reload,
                            child: Text(tr('重试')),
                          ),
                        ],
                      ),
                    );
                  }
                  final List<FleetNamedAck> rows =
                      snapshot.data ?? const <FleetNamedAck>[];
                  final int shown =
                      _expanded || rows.length <= 100 ? rows.length : 100;
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      if (widget.expectedCount != null &&
                          widget.expectedCount != rows.length)
                        Padding(
                          padding: const EdgeInsets.symmetric(
                              horizontal: AppSpacing.md),
                          child: Text(
                            trf('清单 {0} 条与计数 {1} 不一致, 以计数为准',
                                <Object?>[rows.length, widget.expectedCount]),
                            style: Theme.of(context).textTheme.bodySmall,
                          ),
                        ),
                      Expanded(
                        child: rows.isEmpty
                            ? Center(child: Text(tr('暂无未回')))
                            : ListView.builder(
                                itemCount: shown,
                                itemBuilder: (BuildContext context, int i) {
                                  final FleetNamedAck r = rows[i];
                                  final List<String> marks = <String>[
                                    if (r.remindedAt != null) tr('已提醒'),
                                    if (r.escalatedAt != null) tr('已升级'),
                                  ];
                                  return ListTile(
                                    title: Text(trf('{0} 未回', <Object?>[
                                      r.namedFor.isEmpty
                                          ? tr('未知')
                                          : r.namedFor,
                                    ])),
                                    subtitle: Text(
                                      trf('来自 {0} · {1} · {2}{3}', <Object?>[
                                        r.sender.isEmpty ? tr('未知') : r.sender,
                                        r.channel.isEmpty
                                            ? tr('未知渠道')
                                            : r.channel,
                                        r.createdAt == null
                                            ? tr('等待时长未知')
                                            : fleetWaitingText(
                                                r.createdAt!, widget.now),
                                        marks.isEmpty
                                            ? ''
                                            : ' · ${marks.join(' · ')}',
                                      ]),
                                    ),
                                  );
                                },
                              ),
                      ),
                      if (!_expanded && rows.length > 100)
                        Padding(
                          padding: const EdgeInsets.all(AppSpacing.md),
                          child: FilledButton.tonal(
                            onPressed: () => setState(() => _expanded = true),
                            child: Text(trf('还有 {0} 条, 点开全部',
                                <Object?>[rows.length - 100])),
                          ),
                        ),
                    ],
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
}
