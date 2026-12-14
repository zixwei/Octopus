import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/config.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/models.dart';
import '../core/tunnel.dart';
import 'agents_page.dart' show kSeedAgentIds;
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';

enum _ApprovalFilter { all, pending, granted, denied }

class ApprovalsPage extends ConsumerStatefulWidget {
  const ApprovalsPage({super.key});

  @override
  ConsumerState<ApprovalsPage> createState() => _ApprovalsPageState();
}

class _ApprovalsPageState extends ConsumerState<ApprovalsPage> {
  List<Approval> _approvals = [];
  // 待接入成员 (Pending) 没有审批记录, 单独列出, 免得 Agents 页
  // 显示等批准、批准页却说全部处理完了 (真机 2026-12-12 23:44 ET)。
  List<Agent> _pendingMembers = [];
  // P0 操作卡 (fleet.action_card) 走同一个审批流; 这里只用来补卡片详情。
  FleetBoard _fleet = FleetBoard.empty;
  bool _loading = true;
  String? _error;
  _ApprovalFilter _filter = _ApprovalFilter.all;
  String? _expandedId;

  // SSE 驱动刷新 (#yrqyzz); 仅在 SSE 断开超过 eventStreamFallbackAfter
  // 仍未恢复时启用 30s 降级轮询, UI 标"离线-轮询中", 恢复即停。
  static const Duration _fallbackPollInterval = Duration(seconds: 30);
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _fallbackTimer;
  Timer? _pollTimer;
  Timer? _refreshDebounce;
  bool _fallbackPolling = false;

  @override
  void initState() {
    super.initState();
    _load();
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallbackTimer?.cancel();
    _pollTimer?.cancel();
    unawaited(_eventSubscription?.cancel());
    unawaited(_statusSubscription?.cancel());
    unawaited(_eventStream?.dispose());
    super.dispose();
  }
  void _startEventStream() {
    final EventStream stream = EventStream(
      authStore: ref.read(authStoreProvider),
    );
    _eventStream = stream;
    _eventSubscription = stream.events.listen((HubEvent event) {
      if (event.type.startsWith('approval.') ||
          event.type.startsWith('agent.') ||
          event.type == 'fleet.decision_needed' ||
          event.type == 'resync') {
        _scheduleRefresh();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      if (status == EventStreamStatus.connected) {
        _stopFallbackPolling();
      } else if (status == EventStreamStatus.disconnected) {
        // PR #51 P2-6: 截止时间从首次断开算起, 直到流重连; 反复断开不重启定时器。
        _fallbackTimer ??= Timer(AppConfig.eventStreamFallbackAfter, () {
          _fallbackTimer = null;
          if (!mounted) return;
          if (_eventStream?.currentStatus == EventStreamStatus.connected) {
            return;
          }
          _startFallbackPolling();
        });
      }
    });
    stream.connect();
  }

  void _scheduleRefresh() {
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _load(silent: true);
    });
  }

  void _startFallbackPolling() {
    _pollTimer ??= Timer.periodic(_fallbackPollInterval, (_) {
      _load(silent: true);
    });
    if (mounted) setState(() => _fallbackPolling = true);
  }

  void _stopFallbackPolling() {
    _fallbackTimer?.cancel();
    _fallbackTimer = null;
    _pollTimer?.cancel();
    _pollTimer = null;
    if (mounted && _fallbackPolling) setState(() => _fallbackPolling = false);
  }


  Future<void> _load({bool silent = false}) async {
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final client = ref.read(apiClientProvider);
      final approvals = await client.listApprovals();
      List<Agent> pendingMembers = const <Agent>[];
      try {
        pendingMembers = (await client.listAgents())
            .where((Agent a) =>
                a.status.toLowerCase() == 'pending' &&
                !kSeedAgentIds.contains(a.agentId))
            .toList();
      } catch (_) {
        // 成员列表拿不到时仍显示审批记录, 不整页报错。
      }
      if (!mounted) return;
      setState(() {
        _approvals = approvals;
        _pendingMembers = pendingMembers;
        _loading = false;
        _error = null;
      });
      if (approvals.any((Approval a) => a.operation == _actionCardOperation)) {
        unawaited(_loadFleet());
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e is ApiException ? e.message : '加载审批列表失败';
      });
    }
  }

  static const String _actionCardOperation = 'fleet.action_card';

  Future<void> _loadFleet() async {
    try {
      final FleetBoard board = await ref.read(apiClientProvider).getFleetBoard();
      if (!mounted) return;
      setState(() => _fleet = board);
    } catch (_) {
      // 卡片详情拿不到时仍按普通审批显示。
    }
  }

  List<Approval> get _filtered {
    switch (_filter) {
      case _ApprovalFilter.all:
        return _approvals;
      case _ApprovalFilter.pending:
        return _approvals.where((a) => a.status == 'pending').toList();
      case _ApprovalFilter.granted:
        return _approvals.where((a) => a.status == 'granted').toList();
      case _ApprovalFilter.denied:
        return _approvals.where((a) => a.status == 'denied').toList();
    }
  }

  Future<void> _decide(Approval approval, bool approve) async {
    final reason = await _promptReason(approve ? '批准审批' : '拒绝审批');
    if (reason == null) return;
    try {
      final client = ref.read(apiClientProvider);
      if (approve) {
        await client.approveApproval(approval.approvalId, reason);
      } else {
        await client.denyApproval(approval.approvalId, reason);
      }
      // SSE 在线时靠 approval.* 事件刷新; 断线时补一次单发刷新 (非轮询)。
      if (_eventStream?.currentStatus != EventStreamStatus.connected) {
        await _load(silent: true);
      }
    } catch (e) {
      if (!mounted) return;
      final message =
          e is ApiException ? e.message : (approve ? '批准失败' : '拒绝失败');
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(message)),
      );
    }
  }

  Future<String?> _promptReason(String title) async {
    final controller = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          title: Text(title),
          content: TextField(
            controller: controller,
            decoration: const InputDecoration(labelText: '原因 (可留空)'),
            maxLines: 3,
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(controller.text),
              child: const Text('确认'),
            ),
          ],
        );
      },
    );
  }

  String _statusLabel(String status) {
    switch (status) {
      case 'pending':
        return '待处理';
      case 'granted':
        return '已批准';
      case 'denied':
        return '已拒绝';
      default:
        return status;
    }
  }

  String _kindLabel(String? kind) {
    switch (kind) {
      case 'irreversible':
        return '不可逆';
      case 'spend':
        return '花钱';
      case 'overreach':
        return '越权';
      default:
        return '高风险动作';
    }
  }

  String _formatDateTime(DateTime? dt) {
    if (dt == null) return '-';
    final DateTime local = dt.toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} ${two(local.hour)}:${two(local.minute)}';
  }

  /// 大白话后果说明: 只覆盖已知操作, 其余按"操作 + 目标"如实描述, 不编后果。
  String _consequence(Approval a) {
    switch (a.operation) {
      case 'budget.limit.set':
        return '批准后, 可以把租户 ${a.target} 的预算限额改成申请里的金额。';
      case _actionCardOperation:
        final FleetActionCard? card = _fleet.cardForApproval(a.approvalId);
        final String what = card?.action ?? a.reason;
        return '操作卡 ${a.target}: 批准后, ${a.requestedBy} 可以执行一次「$what」。'
            '只有你能批准; 卡片只是记录。';
      default:
        return '批准后, 将允许对「${a.target}」执行「${a.operation}」。';
    }
  }

  int get _pendingCount =>
      _approvals.where((Approval a) => a.status == 'pending').length +
      _pendingMembers.length;

  bool get _showPendingMembers =>
      _filter == _ApprovalFilter.all || _filter == _ApprovalFilter.pending;

  Future<void> _makeCodeFor(Agent agent) async {
    try {
      final Map<String, dynamic> res =
          await ref.read(apiClientProvider).createConnectCode(
                agentId: agent.agentId,
                name: agent.displayName,
              );
      if (!mounted) return;
      final String connectString =
          buildConnectString((await ref.read(authStoreProvider).connectHubUrl(tunnel.url))!, res['code'] as String);
      await showDialog<void>(
        context: context,
        builder: (BuildContext ctx) => AlertDialog(
          title: Text('把这串发给 ${agent.displayName}'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              const Text('15 分钟内有效, 只能用一次。它凭这串连进来就会自动接入, 不用再批准。'),
              const SizedBox(height: AppSpacing.sm),
              SelectableText(connectString),
            ],
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: connectString));
                if (ctx.mounted) Navigator.of(ctx).pop();
              },
              child: const Text('复制并关闭'),
            ),
          ],
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(e is ApiException ? e.message : '生成连接码失败')));
    }
  }

  Widget _buildPendingMemberCard(ThemeData theme, Agent agent) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Text('成员准入 · ${agent.displayName}',
                      style: theme.textTheme.titleMedium),
                ),
                const Chip(label: Text('还没连上')),
              ],
            ),
            const SizedBox(height: AppSpacing.xs),
            const Text('档案已建好, 它还没连进来。不用批准接入: '
                '生成连接码发给它, 它凭连接码连进来就会自动接入。'),
            const SizedBox(height: AppSpacing.sm),
            ListenableBuilder(
              listenable: tunnel,
              builder: (BuildContext context, _) => Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  if (!tunnel.isConnected && !ref.read(authStoreProvider).isRemote)
                    const Expanded(
                        child: Text('远程连接还没打开: 先到设置里打开「远程连接」。')),
                  FilledButton(
                    onPressed:
                        (tunnel.isConnected || ref.read(authStoreProvider).isRemote) ? () => _makeCodeFor(agent) : null,
                    child: const Text('生成连接码'),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final items = _filtered;
    return Scaffold(
      body: Padding(
        padding: PageHeader.pagePadding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            PageHeader(
              title: _pendingCount > 0
                  ? '待批准、$_pendingCount 项 · 需你处理'
                  : '待批准',
              subtitle: (!_loading && _error == null && _pendingCount == 0)
                  ? '全部处理完了'
                  : null,
            ),
            const SizedBox(height: AppSpacing.md),
            Wrap(
              spacing: AppSpacing.sm,
              children: [
                _buildFilterChip('全部', _ApprovalFilter.all),
                _buildFilterChip('待处理', _ApprovalFilter.pending),
                _buildFilterChip('已批准', _ApprovalFilter.granted),
                _buildFilterChip('已拒绝', _ApprovalFilter.denied),
                if (_fallbackPolling)
                  Text('离线-轮询中', style: theme.textTheme.labelMedium),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            Expanded(child: _buildBody(theme, items)),
          ],
        ),
      ),
    );
  }

  Widget _buildFilterChip(String label, _ApprovalFilter value) {
    final selected = _filter == value;
    return ChoiceChip(
      label: Text(label),
      selected: selected,
      onSelected: (_) => setState(() => _filter = value),
    );
  }

  Widget _buildBody(ThemeData theme, List<Approval> items) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(
              onPressed: () => _load(),
              child: const Text('重试'),
            ),
          ],
        ),
      );
    }
    final List<Agent> members =
        _showPendingMembers ? _pendingMembers : const <Agent>[];
    if (items.isEmpty && members.isEmpty) {
      return const Center(
        child: EmptyState(icon: Icons.verified_outlined, title: '暂无审批', hint: '需要你批准的事项会出现在这里'),
      );
    }
    return ListView.separated(
      itemCount: members.length + items.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (context, index) => index < members.length
          ? _buildPendingMemberCard(theme, members[index])
          : _buildApprovalCard(theme, items[index - members.length]),
    );
  }

  Widget _buildApprovalCard(ThemeData theme, Approval approval) {
    final expanded = _expandedId == approval.approvalId;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            InkWell(
              onTap: () => setState(() {
                _expandedId = expanded ? null : approval.approvalId;
              }),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                            approval.operation == _actionCardOperation
                                ? '操作卡 · ${_kindLabel(_fleet.cardForApproval(approval.approvalId)?.kind)}'
                                : approval.operation,
                            style: theme.textTheme.titleMedium),
                        const SizedBox(height: AppSpacing.xs),
                        Text(approval.target, style: theme.textTheme.bodySmall),
                      ],
                    ),
                  ),
                  Chip(label: Text(_statusLabel(approval.status))),
                ],
              ),
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(
              '申请人: ${approval.requestedBy}  ·  ${_formatDateTime(approval.createdAt)}',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(_consequence(approval), style: theme.textTheme.bodyMedium),
            if (expanded) ...[
              const SizedBox(height: AppSpacing.sm),
              const Divider(),
              const SizedBox(height: AppSpacing.sm),
              Text(
                '原因: ${approval.reason.isNotEmpty ? approval.reason : '无'}',
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                '决策人: ${approval.decidedBy.isEmpty ? '-' : approval.decidedBy}',
              ),
              const SizedBox(height: AppSpacing.xs),
              Text('决策时间: ${_formatDateTime(approval.decidedAt)}'),
              const SizedBox(height: AppSpacing.xs),
              Text('是否已使用: ${approval.used ? '是' : '否'}'),
            ],
            if (approval.status == 'pending') ...[
              const SizedBox(height: AppSpacing.sm),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  OutlinedButton(
                    onPressed: () => _decide(approval, false),
                    child: const Text('拒绝'),
                  ),
                  const SizedBox(width: AppSpacing.sm),
                  FilledButton(
                    onPressed: () => _decide(approval, true),
                    child: const Text('批准'),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}
