import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/connect_instruction.dart';
import '../core/connectable_agents.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/event_stream_fallback.dart';
import '../core/models.dart';
import '../core/tunnel.dart';
import 'agents_page.dart' show kSeedAgentIds;
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../core/l10n.dart';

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
  // 正在批准/拒绝的审批 id: 按钮禁用+转圈, 防重复点, 也让用户
  // 看见请求在路上 (Hub 经 Funnel 慢时确认后曾长时间无反应)。
  final Set<String> _decidingIds = <String>{};
  // 加载代次: 旧请求后到不得覆盖新结果 (SSE 刷新与手动重试竞态)。
  int _loadGeneration = 0;

  // SSE 驱动刷新 (#yrqyzz); 仅在 SSE 断开超过 eventStreamFallbackAfter
  // 仍未恢复时启用 30s 降级轮询, UI 标"离线-轮询中", 恢复即停。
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

  @override
  void initState() {
    super.initState();
    _load();
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallback.dispose();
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
      _fallback.onStatus(status);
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

  Future<void> _load({bool silent = false}) async {
    final int generation = ++_loadGeneration;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final client = ref.read(apiClientProvider);
      final approvals = await client.listApprovals();
      if (!mounted || generation != _loadGeneration) return;
      // 审批到手先渲染。待接入成员是补充信息, 后台加载:
      // /agents 经 Funnel 实测 22-41s, 串行等它曾让已到手的
      // 审批列表整页转圈近一分钟 (2026-12-19 真机)。
      setState(() {
        _approvals = approvals;
        _loading = false;
        _error = null;
      });
      unawaited(_loadPendingMembers(generation));
      if (approvals.any((Approval a) => a.operation == _actionCardOperation)) {
        unawaited(_loadFleet());
      }
    } catch (e) {
      if (!mounted || generation != _loadGeneration) return;
      setState(() {
        _loading = false;
        _error = _loadErrorMessage(e);
      });
    }
  }

  Future<void> _loadPendingMembers(int generation) async {
    try {
      final List<Agent> pendingMembers =
          (await ref.read(apiClientProvider).listAgents())
              .where((Agent a) =>
                  a.status.toLowerCase() == 'pending' &&
                  !kSeedAgentIds.contains(a.agentId))
              .toList();
      if (!mounted || generation != _loadGeneration) return;
      setState(() => _pendingMembers = pendingMembers);
    } catch (_) {
      // 成员列表拿不到时仍显示审批记录, 不整页报错。
    }
  }

  /// 说清真因: 超时是 Hub/中继慢 (SSE 可能仍连着), 不是让用户查网络。
  String _loadErrorMessage(Object e) {
    if (e is ApiException && e.code == 'timeout') {
      return tr('Hub 响应太慢, 加载超时。连接可能仍在, 点重试再拉一次');
    }
    if (e is ApiException && e.code == 'network_error') {
      return tr('连不上 Hub, 审批列表没拉到。点重试再拉一次');
    }
    return e is ApiException ? e.message : tr('加载审批列表失败');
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
    if (_decidingIds.contains(approval.approvalId)) return;
    final reason = await _promptReason(approve ? tr('批准审批') : tr('拒绝审批'));
    if (reason == null || !mounted) return;
    setState(() => _decidingIds.add(approval.approvalId));
    try {
      final client = ref.read(apiClientProvider);
      final Approval updated = approve
          ? await client.approveApproval(approval.approvalId, reason)
          : await client.denyApproval(approval.approvalId, reason);
      if (!mounted) return;
      // 成功即时更新本行+提示, 不只靠 SSE 事件 (事件漏收曾表现为
      // 点了确认无反应); 再静默全量刷新对齐徽标与待接入成员。
      setState(() {
        _approvals = _approvals
            .map((Approval a) =>
                a.approvalId == updated.approvalId ? updated : a)
            .toList();
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(approve ? tr('已批准') : tr('已拒绝'))),
      );
      unawaited(_load(silent: true));
    } catch (e) {
      if (!mounted) return;
      final bool timedOut = e is ApiException && e.code == 'timeout';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(timedOut
              ? tr('Hub 响应太慢, 结果未知。已刷新列表核对, 还在待处理再点一次')
              : (e is ApiException
                  ? e.message
                  : (approve ? tr('批准失败') : tr('拒绝失败')))),
        ),
      );
      // 超时结果未知: 刷新核对真实状态, 免得重复批准已生效的。
      if (timedOut) unawaited(_load(silent: true));
    } finally {
      if (mounted) {
        setState(() => _decidingIds.remove(approval.approvalId));
      }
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
            decoration: InputDecoration(labelText: tr('原因 (可留空)')),
            maxLines: 3,
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: Text(tr('取消')),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(controller.text),
              child: Text(tr('确认')),
            ),
          ],
        );
      },
    );
  }

  String _statusLabel(String status) {
    switch (status) {
      case 'pending':
        return tr('待处理');
      case 'granted':
        return tr('已批准');
      case 'denied':
        return tr('已拒绝');
      default:
        return status;
    }
  }

  String _kindLabel(String? kind) {
    switch (kind) {
      case 'irreversible':
        return tr('不可逆');
      case 'spend':
        return tr('花钱');
      case 'overreach':
        return tr('越权');
      default:
        return tr('高风险动作');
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
        return trf('批准后, 可以把租户 {0} 的预算限额改成申请里的金额。', <Object?>[a.target]);
      case _actionCardOperation:
        final FleetActionCard? card = _fleet.cardForApproval(a.approvalId);
        final String what = card?.action ?? a.reason;
        return trf('操作卡 {0}: 批准后, {1} 可以执行一次「{2}」。', <Object?>[a.target, a.requestedBy, what]) +
            tr('只有你能批准; 卡片只是记录。');
      default:
        return trf('批准后, 将允许对「{0}」执行「{1}」。', <Object?>[a.target, a.operation]);
    }
  }

  int get _pendingCount =>
      _approvals.where((Approval a) => a.status == 'pending').length +
      _pendingMembers.length;

  bool get _showPendingMembers =>
      _filter == _ApprovalFilter.all || _filter == _ApprovalFilter.pending;

  /// 待接入成员是否本体未支持 (按最终 agentId/名字/自报产品判定)。
  bool _codeBlockedFor(Agent agent) => !canGenerateConnectCodeFor(
        agentId: agent.agentId,
        name: agent.displayName,
        product: agent.product,
      );

  Future<void> _makeCodeFor(Agent agent) async {
    if (_codeBlockedFor(agent)) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(tr('本体未支持: 这里不建成员档案、不生成连接码'))));
      return;
    }
    try {
      final Map<String, dynamic> res =
          await ref.read(apiClientProvider).createConnectCode(
                agentId: agent.agentId,
                name: agent.displayName,
                // 已知产品就预填 vendor, redeem 落库 product 不靠自报。
                vendor: agent.product,
              );
      if (!mounted) return;
      final String connectString =
          buildConnectString((await ref.read(authStoreProvider).connectHubUrl(tunnel.url))!, res['code'] as String);
      // 完整指令包替代只复制不透明串 (同 Agents 页连接弹窗口径);
      // 本体产品 (nativeOnly) 连接码由主人本人激活, 不发指令包。
      final bool nativeOnly = isNativeOnlyProduct(agent.product) ||
          isNativeOnlyProduct(agent.displayName);
      final String instructionPack = nativeOnly
          ? connectString
          : buildConnectInstructionPack(
              connectString: connectString,
              agentId: agent.agentId,
              name: agent.displayName,
              product: agent.product.isEmpty ? null : agent.product,
            );
      await showDialog<void>(
        context: context,
        builder: (BuildContext ctx) => AlertDialog(
          title: Text(trf('把这段指令发给 {0}', <Object?>[agent.displayName])),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(tr('15 分钟内有效, 只能用一次。它照指令连进来就会自动接入, 不用再批准。')),
                const SizedBox(height: AppSpacing.sm),
                SelectableText(instructionPack),
              ],
            ),
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: connectString));
                if (ctx.mounted) Navigator.of(ctx).pop();
              },
              child: Text(tr('只复制连接码')),
            ),
            if (!nativeOnly)
              FilledButton(
                onPressed: () async {
                  await Clipboard.setData(ClipboardData(text: instructionPack));
                  if (ctx.mounted) Navigator.of(ctx).pop();
                },
                child: Text(tr('复制完整指令包')),
              ),
          ],
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(e is ApiException ? e.message : tr('生成连接码失败'))));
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
                  child: Text(trf('成员准入 · {0}', <Object?>[agent.displayName]),
                      style: theme.textTheme.titleMedium),
                ),
                Chip(label: Text(tr('还没连上'))),
              ],
            ),
            const SizedBox(height: AppSpacing.xs),
            if (_codeBlockedFor(agent))
              Text(tr('本体未支持: 这里不建成员档案、不生成连接码。') +
                  tr('API 模型成员只是模型自动应答, 不是本体, ') +
                  tr('不带你的历史会话/任务。'))
            else
              Text(tr('档案已建好, 它还没连进来。不用批准接入: ') +
                  tr('生成连接码发给它, 它凭连接码连进来就会自动接入。')),
            const SizedBox(height: AppSpacing.sm),
            ListenableBuilder(
              listenable: tunnel,
              builder: (BuildContext context, _) => Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  if (!tunnel.isConnected && !ref.read(authStoreProvider).isRemote)
                    Expanded(
                        child: Text(tr('远程连接还没打开: 先到设置里打开「远程连接」。'))),
                  FilledButton(
                    onPressed: (!_codeBlockedFor(agent) &&
                            (tunnel.isConnected ||
                                ref.read(authStoreProvider).isRemote))
                        ? () => _makeCodeFor(agent)
                        : null,
                    child: Text(tr('生成连接码')),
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
                  ? trf('待批准、{0} 项 · 需你处理', <Object?>[_pendingCount])
                  : tr('待批准'),
              subtitle: (!_loading && _error == null && _pendingCount == 0)
                  ? tr('全部处理完了')
                  : null,
            ),
            const SizedBox(height: AppSpacing.md),
            Wrap(
              spacing: AppSpacing.sm,
              children: [
                _buildFilterChip(tr('全部'), _ApprovalFilter.all),
                _buildFilterChip(tr('待处理'), _ApprovalFilter.pending),
                _buildFilterChip(tr('已批准'), _ApprovalFilter.granted),
                _buildFilterChip(tr('已拒绝'), _ApprovalFilter.denied),
                if (_fallbackPolling)
                  Text(tr('离线-轮询中'), style: theme.textTheme.labelMedium),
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
              child: Text(tr('重试')),
            ),
          ],
        ),
      );
    }
    final List<Agent> members =
        _showPendingMembers ? _pendingMembers : const <Agent>[];
    if (items.isEmpty && members.isEmpty) {
      return Center(
        child: EmptyState(icon: Icons.verified_outlined, title: tr('暂无审批'), hint: tr('需要你批准的事项会出现在这里')),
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
                                ? trf('操作卡 · {0}', <Object?>[_kindLabel(_fleet.cardForApproval(approval.approvalId)?.kind)])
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
              trf('申请人: {0}  ·  {1}', <Object?>[approval.requestedBy, _formatDateTime(approval.createdAt)]),
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(_consequence(approval), style: theme.textTheme.bodyMedium),
            if (expanded) ...[
              const SizedBox(height: AppSpacing.sm),
              const Divider(),
              const SizedBox(height: AppSpacing.sm),
              Text(
                trf('原因: {0}', <Object?>[approval.reason.isNotEmpty ? approval.reason : tr('无')]),
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                trf('决策人: {0}', <Object?>[approval.decidedBy.isEmpty ? '-' : approval.decidedBy]),
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(trf('决策时间: {0}', <Object?>[_formatDateTime(approval.decidedAt)])),
              const SizedBox(height: AppSpacing.xs),
              Text(trf('是否已使用: {0}', <Object?>[approval.used ? tr('是') : tr('否')])),
            ],
            if (approval.status == 'pending') ...[
              const SizedBox(height: AppSpacing.sm),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  if (_decidingIds.contains(approval.approvalId)) ...[
                    const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    ),
                    const SizedBox(width: AppSpacing.sm),
                    Text(tr('处理中…'), style: theme.textTheme.bodySmall),
                    const SizedBox(width: AppSpacing.sm),
                  ],
                  OutlinedButton(
                    onPressed: _decidingIds.contains(approval.approvalId)
                        ? null
                        : () => _decide(approval, false),
                    child: Text(tr('拒绝')),
                  ),
                  const SizedBox(width: AppSpacing.sm),
                  FilledButton(
                    onPressed: _decidingIds.contains(approval.approvalId)
                        ? null
                        : () => _decide(approval, true),
                    child: Text(tr('批准')),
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
