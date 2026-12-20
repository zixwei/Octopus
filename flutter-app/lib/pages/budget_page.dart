import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/event_stream_fallback.dart';
import '../core/models.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../core/l10n.dart';

class BudgetPage extends ConsumerStatefulWidget {
  const BudgetPage({super.key, this.visitGeneration = 0});

  /// 顶层导航 visit 代际 (壳层切回本页时 +1): 保活后切回靠
  /// didUpdateWidget 察觉代际变化静默重拉, 不转圈不丢 State。
  final int visitGeneration;

  @override
  ConsumerState<BudgetPage> createState() => _BudgetPageState();
}

class _BudgetPageState extends ConsumerState<BudgetPage> {
  String? _tenantId;
  bool _checkingTenant = true;
  BudgetSummary? _summary;
  List<dynamic> _events = const [];
  List<dynamic> _costAgents = const [];
  Map<String, dynamic> _costTotalsByUnit = const {};
  bool _loading = true;
  String? _error;
  int _loadSeq = 0;
  bool _hasLoaded = false;
  final TextEditingController _limitController = TextEditingController();
  bool _saving = false;
  String? _saveError;
  // SSE 驱动刷新; 断开超阈值后 30s 降级轮询, UI 标"离线-轮询中"。
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _refreshDebounce;
  bool _fallbackPolling = false;
  late final EventStreamFallback _fallback = EventStreamFallback(
    onPoll: () => _load(silent: true),
    onPollingChanged: (bool polling) {
      if (mounted) setState(() => _fallbackPolling = polling);
    },
  );
  // 待执行的限额审批: 内嵌面板 (非模态), 审批 ID 常驻本页状态,
  // 收起后仍可从一行摘要恢复, 不会因关弹窗丢掉。
  Approval? _pendingApproval;
  int? _pendingLimitCents;
  double? _pendingDollars;
  bool _pendingPanelVisible = true;
  bool _pendingRefreshing = false;
  bool _pendingExecuting = false;
  String? _pendingError;

  @override
  void initState() {
    super.initState();
    _init();
  }

  @override
  void didUpdateWidget(BudgetPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.visitGeneration != widget.visitGeneration) {
      unawaited(_load(silent: true));
    }
  }

  Future<void> _init() async {
    final tenantId = await ref.read(authStoreProvider).readTenantId();
    if (!mounted) return;
    setState(() {
      _tenantId = tenantId;
      _checkingTenant = false;
    });
    if (tenantId != null && tenantId.isNotEmpty) {
      await _load();
      if (!mounted) return;
      _startEventStream();
    }
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallback.dispose();
    unawaited(_eventSubscription?.cancel());
    unawaited(_statusSubscription?.cancel());
    unawaited(_eventStream?.dispose());
    _limitController.dispose();
    super.dispose();
  }
  void _startEventStream() {
    final EventStream stream = EventStream(
      authStore: ref.read(authStoreProvider),
    );
    _eventStream = stream;
    _eventSubscription = stream.events.listen((HubEvent event) {
      // 预算用量随任务计费变化; 限额审批状态随 approval.* 变化。
      if (event.type.startsWith('budget.') ||
          event.type.startsWith('task.') ||
          event.type == 'resync') {
        _scheduleRefresh();
      }
      // PR #51 P2-2: resync 时中间的 approval.* 可能整段丢失, 待执行审批也要重拉。
      if ((event.type.startsWith('approval.') || event.type == 'resync') &&
          _pendingApproval != null) {
        _refreshPendingApproval();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      _fallback.onStatus(status);
    });
    stream.connect();
  }

  void _scheduleRefresh() {
    ref.read(apiClientProvider).invalidateGetCache();
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _load(silent: true);
    });
  }

  Future<void> _load({bool silent = false}) async {
    final tenantId = _tenantId;
    if (tenantId == null || tenantId.isEmpty) return;
    final int seq = ++_loadSeq;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final client = ref.read(apiClientProvider);
      final summary = await client.getBudgetSummary(tenantId);
      final eventsData = await client.listBudgetEvents(tenantId);
      final events = eventsData['events'];
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _summary = summary;
        _events = events is List ? events : const [];
        _loading = false;
        _error = null;
        _hasLoaded = true;
      });
      // 成本账单独拉, 不挡预算主体; 旧 Hub 没这接口时该区显示暂无。
      unawaited(_loadCostAgents());
    } catch (e) {
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        // 静默重拉失败保留旧预算, 不进错误屏。
        if (!silent || !_hasLoaded) {
          _error = e is ApiException ? e.message : tr('加载预算信息失败');
        }
      });
    }
  }

  Future<void> _loadCostAgents() async {
    try {
      final costData = await ref.read(apiClientProvider).getCostSummary();
      final agents = costData['agents'];
      final totals = costData['totals'];
      if (!mounted) return;
      setState(() {
        _costAgents = agents is List ? agents : const [];
        final byUnit = totals is Map ? totals['usage_by_unit'] : null;
        _costTotalsByUnit =
            byUnit is Map<String, dynamic> ? byUnit : const {};
      });
    } catch (_) {
      // 旧 Hub 没有成本账接口, 保持暂无。
    }
  }

  String _formatCents(int? cents) {
    if (cents == null) return tr('未设置');
    return '\$${(cents / 100).toStringAsFixed(2)}';
  }

  int? _readInt(Map<String, dynamic> map, String key) {
    final value = map[key];
    if (value is int) return value;
    if (value is num) return value.toInt();
    if (value is String) return int.tryParse(value);
    return null;
  }

  String _readString(Map<String, dynamic> map, String key) {
    final value = map[key];
    if (value == null) return '-';
    return value.toString();
  }

  String _approvalStatusLabel(String status) {
    switch (status) {
      case 'granted':
        return tr('已批准');
      case 'denied':
        return tr('已拒绝');
      case 'pending':
      default:
        return tr('待处理');
    }
  }

  Future<void> _saveLimit() async {
    final tenantId = _tenantId;
    if (tenantId == null || tenantId.isEmpty) return;
    final text = _limitController.text.trim();
    final dollars = double.tryParse(text);
    if (dollars == null || dollars < 0) {
      setState(() => _saveError = tr('请输入合法的金额'));
      return;
    }
    final limitCents = (dollars * 100).round();
    final reasonAmount = dollars.toStringAsFixed(2);
    setState(() {
      _saving = true;
      _saveError = null;
    });
    try {
      final client = ref.read(apiClientProvider);
      final approval = await client.createApproval({
        'operation': 'budget.limit.set',
        'target': tenantId,
        'reason': trf('设置预算限额 \${0}', <Object?>[reasonAmount]),
      });
      if (!mounted) return;
      setState(() {
        _saving = false;
        _pendingApproval = approval;
        _pendingLimitCents = limitCents;
        _pendingDollars = dollars;
        _pendingPanelVisible = true;
        _pendingError = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _saveError = e is ApiException ? e.message : tr('创建审批失败');
      });
    }
  }

  Future<void> _refreshPendingApproval() async {
    final approval = _pendingApproval;
    if (approval == null) return;
    setState(() {
      _pendingRefreshing = true;
      _pendingError = null;
    });
    try {
      final client = ref.read(apiClientProvider);
      final updated = await client.getApproval(approval.approvalId);
      if (!mounted) return;
      setState(() {
        _pendingApproval = updated;
        _pendingRefreshing = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _pendingRefreshing = false;
        _pendingError = e is ApiException ? e.message : tr('刷新状态失败');
      });
    }
  }

  Future<void> _executePendingLimit() async {
    final approval = _pendingApproval;
    final tenantId = _tenantId;
    final limitCents = _pendingLimitCents;
    final dollars = _pendingDollars;
    if (approval == null ||
        tenantId == null ||
        limitCents == null ||
        dollars == null) {
      return;
    }
    setState(() {
      _pendingExecuting = true;
      _pendingError = null;
    });
    try {
      final client = ref.read(apiClientProvider);
      await client.setBudgetLimit(tenantId, limitCents, approval.approvalId);
      if (!mounted) return;
      setState(() {
        _pendingApproval = null;
        _pendingLimitCents = null;
        _pendingDollars = null;
        _pendingPanelVisible = true;
        _pendingExecuting = false;
        _pendingError = null;
      });
      await _load();
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(trf('限额已设置为 \${0}', <Object?>[dollars.toStringAsFixed(2)]))),
      );
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _pendingExecuting = false;
        _pendingError = e is ApiException && e.statusCode == 403
            ? tr('审批未通过或已被使用, 请重新申请')
            : e is ApiException
                ? e.message
                : tr('执行设置失败');
      });
    }
  }

  Widget _buildPendingApprovalCard(ThemeData theme) {
    final approval = _pendingApproval!;
    final canExecute =
        approval.status == 'granted' && !_pendingExecuting;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(tr('待执行的限额审批'), style: theme.textTheme.titleMedium),
            const SizedBox(height: AppSpacing.sm),
            Text(trf('审批 ID: {0}', <Object?>[approval.approvalId])),
            const SizedBox(height: AppSpacing.xs),
            Text(trf('当前状态: {0}', <Object?>[_approvalStatusLabel(approval.status)])),
            const SizedBox(height: AppSpacing.xs),
            Text(trf('限额: \${0}', <Object?>[(_pendingDollars ?? 0).toStringAsFixed(2)])),
            const SizedBox(height: AppSpacing.xs),
            Text(tr('请到批准页批准这条审批, 批准后点执行设置')),
            if (_pendingError != null) ...[
              const SizedBox(height: AppSpacing.sm),
              Text(_pendingError!,
                  style: TextStyle(color: theme.colorScheme.error)),
            ],
            const SizedBox(height: AppSpacing.sm),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: _pendingRefreshing || _pendingExecuting
                      ? null
                      : _refreshPendingApproval,
                  child: _pendingRefreshing
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : Text(tr('刷新状态')),
                ),
                const SizedBox(width: AppSpacing.sm),
                FilledButton(
                  onPressed: canExecute ? _executePendingLimit : null,
                  child: _pendingExecuting
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : Text(tr('执行设置')),
                ),
                const SizedBox(width: AppSpacing.sm),
                TextButton(
                  onPressed: () =>
                      setState(() => _pendingPanelVisible = false),
                  child: Text(tr('收起')),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildPendingApprovalCollapsed(ThemeData theme) {
    final approval = _pendingApproval!;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Row(
          children: [
            Expanded(
              child: Text(
                trf('待执行的限额审批: {0} ', <Object?>[approval.approvalId]) +
                '(${_approvalStatusLabel(approval.status)})',
              ),
            ),
            TextButton(
              onPressed: () =>
                  setState(() => _pendingPanelVisible = true),
              child: Text(tr('查看')),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_checkingTenant) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    if (_tenantId == null || _tenantId!.isEmpty) {
      return Scaffold(
        body: Center(
          child: Text(tr('请先在设置里填写租户 ID'), style: theme.textTheme.bodyLarge),
        ),
      );
    }
    return Scaffold(
      body: _loading && _summary == null
          ? const Center(child: CircularProgressIndicator())
          : (_error != null && _summary == null)
              ? Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(_error!,
                          style: TextStyle(color: theme.colorScheme.error)),
                      const SizedBox(height: AppSpacing.sm),
                      FilledButton(
                        onPressed: () => _load(),
                        child: Text(tr('重试')),
                      ),
                    ],
                  ),
                )
              : SingleChildScrollView(
                  padding: PageHeader.pagePadding,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      PageHeader(title: tr('预算')),
                      const SizedBox(height: AppSpacing.md),
                      if (_fallbackPolling) ...[
                        Text(tr('离线-轮询中'), style: theme.textTheme.labelMedium),
                        const SizedBox(height: AppSpacing.sm),
                      ],
                      if (_error != null) ...[
                        Text(_error!,
                            style: TextStyle(color: theme.colorScheme.error)),
                        const SizedBox(height: AppSpacing.sm),
                        Text(tr('显示的是上次成功加载的数据'),
                            style: theme.textTheme.bodySmall),
                        const SizedBox(height: AppSpacing.md),
                      ],
                      Row(
                        children: [
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              tr('已用'),
                              _formatCents(_summary?.usageCents),
                            ),
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              tr('限额'),
                              _formatCents(_summary?.limitCents),
                            ),
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              tr('剩余'),
                              _formatCents(_summary?.remainingCents),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: AppSpacing.lg),
                      Text(tr('成本账 (派活前看谁有额度、谁便宜)'),
                          style: theme.textTheme.titleMedium),
                      const SizedBox(height: AppSpacing.sm),
                      _buildCostAgents(theme),
                      const SizedBox(height: AppSpacing.lg),
                      Text(tr('使用记录'), style: theme.textTheme.titleMedium),
                      const SizedBox(height: AppSpacing.sm),
                      _buildEventsList(theme),
                      const SizedBox(height: AppSpacing.lg),
                      Text(tr('设置限额'), style: theme.textTheme.titleMedium),
                      const SizedBox(height: AppSpacing.sm),
                      _buildLimitForm(theme),
                      if (_pendingApproval != null) ...[
                        const SizedBox(height: AppSpacing.lg),
                        _pendingPanelVisible
                            ? _buildPendingApprovalCard(theme)
                            : _buildPendingApprovalCollapsed(theme),
                      ],
                    ],
                  ),
                ),
    );
  }

  Widget _buildSummaryCard(ThemeData theme, String label, String value) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: theme.textTheme.bodySmall),
            const SizedBox(height: AppSpacing.xs),
            Text(value, style: theme.textTheme.headlineSmall),
          ],
        ),
      ),
    );
  }

  Widget _buildCostAgents(ThemeData theme) {
    if (_costAgents.isEmpty) {
      return Text(tr('暂无成本记录'), style: theme.textTheme.bodyMedium);
    }
    final String totalsLine = _costTotalsByUnit.entries
        .map((e) => e.key == '美元'
            ? trf('美元 \${0}', <Object?>[(((e.value as num?) ?? 0) / 100).toStringAsFixed(2)])
            : '${e.value} ${e.key}')
        .join(' · ');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (totalsLine.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(bottom: AppSpacing.sm),
            child: Text(trf('汇总 (分单位): {0}', <Object?>[totalsLine]),
                style: theme.textTheme.bodySmall),
          ),
        ..._costAgents.map((raw) {
        final a = raw is Map<String, dynamic> ? raw : <String, dynamic>{};
        final name = _readString(a, 'name');
        // 美分字段永远是美元, 不许贴 token/积分标签冒充用量 (#206 打回)。
        String fmt(int? cents) => _formatCents(cents);
        final metered = fmt(_readInt(a, 'hub_measured_cents'));
        final reported = fmt(_readInt(a, 'self_reported_cents'));
        final fixed = fmt(_readInt(a, 'subscription_fixed_cents'));
        final int fixedCents =
            _readInt(a, 'subscription_fixed_cents') ?? 0;
        final remaining = _readInt(a, 'quota_remaining_cents');
        final avg = _readInt(a, 'avg_cents_per_task');
        final hasQuota = a['has_quota'] != false;
        final bool hasData = a['has_data'] == true;
        final String unit = _readString(a, 'unit');
        final String product = _readString(a, 'product');
        final dynamic usageRaw = a['usage_by_unit'];
        final String usageLine = usageRaw is Map
            ? usageRaw.entries
                .map((e) => e.key == '美元'
                    ? '\$${(((e.value as num?) ?? 0) / 100).toStringAsFixed(2)}'
                    : '${e.value} ${e.key}')
                .join(' · ')
            : '';
        final String agentId = _readString(a, 'agent_id');
        return Card(
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppRadius.md),
          ),
          margin: const EdgeInsets.only(bottom: AppSpacing.sm),
          child: Padding(
            padding: const EdgeInsets.all(AppSpacing.md),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    VendorAvatar(
                        vendor: product == '-' || product.isEmpty ? agentId : product,
                        name: name,
                        size: 28),
                    const SizedBox(width: AppSpacing.sm),
                    Expanded(
                      child: Text(
                          hasQuota ? name : trf('{0} (额度已用完)', <Object?>[name]),
                          style: theme.textTheme.bodyMedium),
                    ),
                    if (unit != '-')
                      Text(trf('单位: {0}', <Object?>[unit]), style: theme.textTheme.bodySmall),
                  ],
                ),
                const SizedBox(height: AppSpacing.xs),
                Text(
                  hasData
                      ? trf('用量 {0} · ', <Object?>[usageLine.isEmpty ? tr('暂无') : usageLine]) +
                          trf('Hub 实测 {0} · 自报未核 {1} · ', <Object?>[metered, reported]) +
                          trf('订阅固定 {0}/月', <Object?>[fixed])
                      : fixedCents > 0
                          ? trf('暂无用量数据 · 订阅固定 {0}/月', <Object?>[fixed])
                          : tr('暂无数据 (还没有真实用量记录)'),
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: AppSpacing.xs),
                Text(
                  trf('额度剩余 {0}', <Object?>[remaining == null ? tr('未设额度') : _formatCents(remaining)]) +
                  trf(' · 单均 {0}', <Object?>[avg == null ? tr('暂无') : _formatCents(avg)]),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
        );
        }),
      ],
    );
  }

  Widget _buildEventsList(ThemeData theme) {
    if (_events.isEmpty) {
      return Text(tr('暂无使用记录'), style: theme.textTheme.bodyMedium);
    }
    return Column(
      children: _events.map((raw) {
        final event = raw is Map<String, dynamic> ? raw : <String, dynamic>{};
        final eventType = _readString(event, 'event_type');
        final amountCents = _readInt(event, 'amount_cents');
        final taskId = _readString(event, 'task_id');
        final createdAt = _readString(event, 'created_at');
        return Card(
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppRadius.md),
          ),
          margin: const EdgeInsets.only(bottom: AppSpacing.sm),
          child: Padding(
            padding: const EdgeInsets.all(AppSpacing.md),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(eventType, style: theme.textTheme.bodyMedium),
                      const SizedBox(height: AppSpacing.xs),
                      Text(trf('任务: {0}', <Object?>[taskId]), style: theme.textTheme.bodySmall),
                      const SizedBox(height: AppSpacing.xs),
                      Text(createdAt, style: theme.textTheme.bodySmall),
                    ],
                  ),
                ),
                Text(_formatCents(amountCents),
                    style: theme.textTheme.titleMedium),
              ],
            ),
          ),
        );
      }).toList(),
    );
  }

  Widget _buildLimitForm(ThemeData theme) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: _limitController,
              keyboardType:
                  const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(
                labelText: tr('限额 (美元)'),
                prefixText: '\$ ',
              ),
            ),
            if (_saveError != null) ...[
              const SizedBox(height: AppSpacing.sm),
              Text(_saveError!,
                  style: TextStyle(color: theme.colorScheme.error)),
            ],
            const SizedBox(height: AppSpacing.sm),
            Align(
              alignment: Alignment.centerRight,
              child: FilledButton(
                onPressed: _saving ? null : _saveLimit,
                child: _saving
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Text(tr('保存限额')),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
