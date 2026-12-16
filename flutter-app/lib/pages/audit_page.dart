import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../core/l10n.dart';

/// 结果 + 审计独立页 (Buildathon #b9f7g0 attempt 4, 12-18 切片):
/// 结果列表 + 审计链状态卡 + 成本三档卡。数据来自
/// GET /tasks/{id}/audit-page; 无数据如实标注缺口, 自报成本明示未核。
class AuditPage extends ConsumerStatefulWidget {
  const AuditPage({super.key, required this.taskId, this.taskTitle,
      this.loader});

  final String taskId;
  final String? taskTitle;

  /// 测试接缝: 非空时用它取数, 不走 apiClientProvider。
  final Future<TaskAuditPage> Function()? loader;

  @override
  ConsumerState<AuditPage> createState() => _AuditPageState();
}

class _AuditPageState extends ConsumerState<AuditPage> {
  TaskAuditPage? _page;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final page = widget.loader != null
          ? await widget.loader!()
          : await ref.read(apiClientProvider).getTaskAuditPage(widget.taskId);
      if (!mounted) return;
      setState(() {
        _page = page;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e is ApiException ? e.message : tr('加载结果与审计失败, 请重试');
        _loading = false;
      });
    }
  }

  Future<void> _copyExport() async {
    final TaskAuditPage? page = _page;
    if (page == null || page.exportText.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: page.exportText));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(tr('已复制审计摘要'))),
    );
  }

  String _fmtTime(DateTime? value) {
    if (value == null) return '';
    return value.toLocal().toString().substring(0, 19);
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.taskTitle == null || widget.taskTitle!.isEmpty
            ? tr('结果与审计')
            : trf('结果与审计 · {0}', <Object?>[widget.taskTitle])),
        actions: [
          IconButton(
            icon: const Icon(Icons.copy_outlined),
            tooltip: tr('复制审计摘要'),
            onPressed: _page == null ? null : _copyExport,
          ),
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: tr('刷新'),
            onPressed: _loading ? null : _load,
          ),
        ],
      ),
      body: _buildBody(theme),
    );
  }

  Widget _buildBody(ThemeData theme) {
    if (_loading && _page == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _page == null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_error!, style: theme.textTheme.bodyMedium),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(onPressed: _load, child: Text(tr('重试'))),
          ],
        ),
      );
    }
    final TaskAuditPage page = _page!;
    return ListView(
      padding: const EdgeInsets.all(AppSpacing.md),
      children: [
        _buildChainCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildResultsCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildAttemptsCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildDeliveriesCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildEventsCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildCostsCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildAuditEntriesCard(theme, page),
        const SizedBox(height: AppSpacing.md),
        _buildNexusCard(theme, page),
        if (page.gaps.isNotEmpty) ...[
          const SizedBox(height: AppSpacing.md),
          _buildGapsCard(theme, page),
        ],
      ],
    );
  }

  Widget _card(ThemeData theme, String title, List<Widget> children) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(title, style: theme.textTheme.titleMedium),
            const SizedBox(height: AppSpacing.sm),
            ...children,
          ],
        ),
      ),
    );
  }

  Widget _buildChainCard(ThemeData theme, TaskAuditPage page) {
    final ColorScheme scheme = theme.colorScheme;
    final AuditChainStatus chain = page.chain;
    final Color statusColor = chain.ok == true
        ? scheme.primary
        : chain.ok == false
            ? scheme.error
            : scheme.outline;
    final String hash = chain.latestHash == null
        ? tr('暂无')
        : (chain.latestHash!.length > 16
            ? '${chain.latestHash!.substring(0, 16)}…'
            : chain.latestHash!);
    return _card(theme, tr('审计链状态'), [
      Row(
        children: [
          Icon(
            chain.ok == true
                ? Icons.verified_outlined
                : chain.ok == false
                    ? Icons.error_outline
                    : Icons.help_outline,
            color: statusColor,
          ),
          const SizedBox(width: AppSpacing.sm),
          Text(chain.statusLabel,
              style: theme.textTheme.titleSmall
                  ?.copyWith(color: statusColor, fontWeight: FontWeight.w600)),
        ],
      ),
      const SizedBox(height: AppSpacing.xs),
      Text(
        trf('校验范围: {0} · 本任务审计条目 {1} 条', <Object?>[chain.scopeLabel, chain.taskEntryCount]) +
        trf('{0}', <Object?>[chain.latestSeq == null ? '' : ' · 最新 seq ${chain.latestSeq}']) +
        '${chain.latestAt == null ? '' : ' · ${_fmtTime(chain.latestAt)}'}',
        style: theme.textTheme.bodySmall,
      ),
      Text(trf('最新条目哈希: {0}', <Object?>[hash]), style: theme.textTheme.bodySmall),
      Text(
        trf('本任务条目哈希校验: {0}', <Object?>[chain.entriesHashOk ? tr('通过') : tr('未通过/无条目')]),
        style: theme.textTheme.bodySmall,
      ),
      if (chain.ok == false)
        Text(tr('链已断: 历史可能被改动, 请联系主人核查 (平台明细在运维校验)。'),
            style: theme.textTheme.bodySmall?.copyWith(color: scheme.error)),
    ]);
  }

  Widget _buildResultsCard(ThemeData theme, TaskAuditPage page) {
    final List<Widget> head = <Widget>[
      if (page.statusLabel != null && page.statusLabel!.isNotEmpty)
        Text(trf('当前状态: {0}', <Object?>[page.statusLabel]),
            style: theme.textTheme.bodyMedium),
      for (final String done in page.snapshotDone)
        Text(trf('已完成: {0}', <Object?>[done]), style: theme.textTheme.bodySmall),
      for (final String next in page.snapshotNextSteps)
        Text(trf('下一步: {0}', <Object?>[next]), style: theme.textTheme.bodySmall),
    ];
    if (page.results.isEmpty) {
      return _card(theme, tr('结果列表'), [
        ...head,
        Text(tr('暂无结果事件 (尚未交付)。'), style: theme.textTheme.bodySmall),
      ]);
    }
    return _card(theme, tr('结果列表'), [
      ...head,
      for (final AuditResultEntry r in page.results)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.xs),
          child: Text(
            '${r.label}' +
            '${r.actor.isEmpty ? '' : ' · ${r.actor}'}' +
            ' · ${_fmtTime(r.at)}' +
            '${r.detailSummary.isEmpty ? '' : '\n${r.detailSummary}'}',
            style: theme.textTheme.bodyMedium,
          ),
        ),
    ]);
  }

  Widget _buildDeliveriesCard(ThemeData theme, TaskAuditPage page) {
    final AuditDeliveries d = page.deliveries;
    return _card(theme, tr('投递结果'), [
      Text(
        trf('共 {0} 条 · 已确认 {1} · 待确认 {2} · 未送达 {3}', <Object?>[d.total, d.acked, d.pending, d.undelivered]),
        style: theme.textTheme.bodyMedium,
      ),
      for (final TimelineDelivery item in d.items)
        Padding(
          padding: const EdgeInsets.only(top: AppSpacing.xs),
          child: Text(
            '${item.recipientAgentId} · ${item.terminalLabel}' +
            trf(' · 尝试 {0}/{1}', <Object?>[item.attempts, item.maxAttempts]) +
            trf('{0}', <Object?>[item.ackedAt == null ? '' : ' · 确认于 ${_fmtTime(item.ackedAt)}']),
            style: theme.textTheme.bodySmall?.copyWith(
              color: item.terminalState == 'undelivered'
                  ? theme.colorScheme.error
                  : null,
            ),
          ),
        ),
    ]);
  }

  Widget _buildCostsCard(ThemeData theme, TaskAuditPage page) {
    final ColorScheme scheme = theme.colorScheme;
    final AuditCosts costs = page.costs;
    return _card(theme, tr('成本三档'), [
      Text(trf('总计 {0} ({1} 条)', <Object?>[costs.totalLabel, costs.count]),
          style: theme.textTheme.bodyMedium),
      const SizedBox(height: AppSpacing.xs),
      for (final AuditCostTier tier in costs.tiers)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.xs),
          child: Row(
            children: [
              Expanded(
                child: Text(trf('{0} · {1} 条', <Object?>[tier.label, tier.count]),
                    style: theme.textTheme.bodySmall),
              ),
              Text(tier.totalLabel, style: theme.textTheme.bodySmall),
              if (!tier.verified && tier.count > 0) ...[
                const SizedBox(width: AppSpacing.xs),
                Chip(
                  label: Text(tr('未核'), style: theme.textTheme.labelSmall),
                  visualDensity: VisualDensity.compact,
                ),
              ],
            ],
          ),
        ),
      if (costs.tiers.any((t) => t.tier == 'self_reported' && t.count > 0))
        Text(tr('成员自报成本未经主人核实, 不计入已核总额口径时请单独看。'),
            style: theme.textTheme.bodySmall?.copyWith(color: scheme.outline)),
      for (final AuditCostEntry e in costs.entries)
        Padding(
          padding: const EdgeInsets.only(top: AppSpacing.xs),
          child: Text(
            '${e.agentId ?? '-'} · ${e.amountLabel}' +
            trf('{0}', <Object?>[e.verified ? tr(' · 已核') : tr(' · 未核')]) +
            '${e.model.isEmpty ? '' : ' · ${e.model}'}' +
            ' · ${_fmtTime(e.createdAt)}',
            style: theme.textTheme.bodySmall,
          ),
        ),
    ]);
  }

  Widget _buildAuditEntriesCard(ThemeData theme, TaskAuditPage page) {
    if (page.auditEntries.isEmpty) {
      return _card(theme, tr('审计条目'), [
        Text(tr('暂无审计条目。'), style: theme.textTheme.bodySmall),
      ]);
    }
    return _card(theme, trf('审计条目 (最近 {0} 条)', <Object?>[page.auditEntries.length]), [
      for (final TimelineAuditEntry e in page.auditEntries)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.xs),
          child: Row(
            children: [
              Icon(
                e.hashOk == true
                    ? Icons.check_circle_outline
                    : e.hashOk == false
                        ? Icons.cancel_outlined
                        : Icons.remove_circle_outline,
                size: 16,
                color: e.hashOk == true
                    ? theme.colorScheme.primary
                    : e.hashOk == false
                        ? theme.colorScheme.error
                        : theme.colorScheme.outline,
              ),
              const SizedBox(width: AppSpacing.xs),
              Expanded(
                child: Text(
                  '#${e.seq} ${e.action} · ${_fmtTime(e.at)}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            ],
          ),
        ),
    ]);
  }

  Widget _buildAttemptsCard(ThemeData theme, TaskAuditPage page) {
    if (page.attempts.isEmpty) {
      return _card(theme, tr('尝试记录'), [
        Text(tr('暂无尝试记录。'), style: theme.textTheme.bodySmall),
      ]);
    }
    return _card(theme, tr('尝试记录'), [
      for (final TimelineAttempt a in page.attempts)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.xs),
          child: Text(
            '${a.attemptId} · ${a.role} · ${a.status}' +
            ' · ${_fmtTime(a.startedAt)} -> ' +
            trf('{0}', <Object?>[a.endedAt == null ? tr('进行中') : _fmtTime(a.endedAt)]) +
            '${a.note.isEmpty ? '' : '\n${a.note}'}',
            style: theme.textTheme.bodySmall,
          ),
        ),
    ]);
  }

  Widget _buildEventsCard(ThemeData theme, TaskAuditPage page) {
    final ColorScheme scheme = theme.colorScheme;
    if (page.events.isEmpty) {
      return _card(theme, tr('事件全量'), [
        Text(tr('暂无事件。'), style: theme.textTheme.bodySmall),
      ]);
    }
    Color dotColor(TimelineEntry e) {
      if (e.eventType == 'risk_blocked' || e.category == 'block') {
        return scheme.error;
      }
      switch (e.category) {
        case 'router':
          return scheme.tertiary;
        case 'ack':
          return scheme.primary;
        case 'dispatch':
          return scheme.secondary;
        default:
          return scheme.outline;
      }
    }

    return _card(
        theme, trf('事件全量 (共 {0} 条, ', <Object?>[page.events.length]) +
        trf('路由器 {0} 条)', <Object?>[page.routerEvents.length]), [
      for (final TimelineEntry e in page.events)
        Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.xs),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 5),
                child: Container(
                  width: 8,
                  height: 8,
                  decoration: BoxDecoration(
                    color: dotColor(e),
                    shape: BoxShape.circle,
                  ),
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                child: Text(
                  '${e.label}' +
                  '${e.actor.isEmpty ? '' : ' · ${e.actor}'}' +
                  ' · ${_fmtTime(e.at)}' +
                  '${e.detailSummary.isEmpty ? '' : '\n${e.detailSummary}'}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: e.eventType == 'risk_blocked'
                        ? scheme.error
                        : null,
                    fontWeight: e.eventType == 'risk_blocked'
                        ? FontWeight.w600
                        : null,
                  ),
                ),
              ),
              if (e.category == 'router')
                Chip(
                  label: Text(tr('路由器'), style: theme.textTheme.labelSmall),
                  visualDensity: VisualDensity.compact,
                ),
            ],
          ),
        ),
    ]);
  }

  Widget _buildNexusCard(ThemeData theme, TaskAuditPage page) {
    final ColorScheme scheme = theme.colorScheme;
    final NexusProofStatus nexus = page.nexus;
    return _card(theme, tr('Nexus 证明'), [
      Row(
        children: [
          Icon(
            nexus.proofRecorded
                ? Icons.verified_outlined
                : nexus.configured
                    ? Icons.schedule_outlined
                    : Icons.info_outline,
            color: nexus.proofRecorded ? scheme.primary : scheme.outline,
          ),
          const SizedBox(width: AppSpacing.sm),
          Text(nexus.statusLabel,
              style: theme.textTheme.titleSmall
                  ?.copyWith(fontWeight: FontWeight.w600)),
        ],
      ),
      if (nexus.proofRecorded) ...[
        const SizedBox(height: AppSpacing.xs),
        Text(
          trf('证明时间 {0} · 证明哈希 {1}', <Object?>[_fmtTime(nexus.proofAt), nexus.proofHashShort]),
          style: theme.textTheme.bodySmall,
        ),
        if (nexus.proofSourceAgent != null &&
            nexus.proofSourceAgent!.isNotEmpty) ...[
          const SizedBox(height: AppSpacing.xs),
          Text(
            trf('登记来源 {0} · ', <Object?>[nexus.proofSourceAgent]) +
            trf('登记时间 {0}', <Object?>[_fmtTime(nexus.proofRegisteredAt)]),
            style: theme.textTheme.bodySmall,
          ),
        ],
      ],
      const SizedBox(height: AppSpacing.xs),
      Text(
        tr('coupon 到后按 docs/buildathon-nexus-proof.md 三步留证 ') +
        tr('(同邮箱注册 -> 最小调用 -> 截图/日志), 本页自动显示证明状态。'),
        style: theme.textTheme.bodySmall?.copyWith(color: scheme.outline),
      ),
    ]);
  }

  Widget _buildGapsCard(ThemeData theme, TaskAuditPage page) {
    final Map<String, String> labels = <String, String>{
      'no_audit_entries': tr('暂无审计条目'),
      'no_deliveries': tr('暂无投递记录'),
      'no_cost_entries': tr('暂无成本记录'),
      'no_results': tr('暂无结果事件'),
      'audit_entry_hash_mismatch': tr('有审计条目哈希对不上'),
      'nexus_not_configured': tr('Nexus 未配置 (coupon 待到)'),
      'nexus_proof_missing': tr('Nexus 已配置但证明未留存'),
      'no_router_events': tr('暂无路由器事件'),
      'no_fleet_task': tr('未关联任务卡'),
      'heartbeat_history_missing': tr('心跳无历史序列'),
    };
    return _card(theme, tr('数据缺口'), [
      for (final String gap in page.gaps)
        Text(labels[gap] ?? gap, style: theme.textTheme.bodySmall),
    ]);
  }
}
