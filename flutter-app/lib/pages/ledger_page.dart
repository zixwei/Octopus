import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/l10n.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import 'budget_page.dart';

/// 账本一级入口 (第 11 条): 概览 (预算/成本汇总, 复用 BudgetPage) /
/// 流水 (GET /costs) / 审计 (GET /audit 全局列表) / 推送健康
/// (成员心跳 + GET /agents/{id}/wake 的最近唤醒结果与预算)。
/// 数据只来自 Hub 接口; 拉不到如实显示失败/未知, 不编数。
class LedgerPage extends ConsumerStatefulWidget {
  const LedgerPage({
    super.key,
    this.initialTab = 0,
    this.visitGeneration = 0,
    this.streamStatus = EventStreamStatus.connecting,
    this.costLoader,
    this.auditLoader,
    this.pushLoader,
  });

  /// 0 = 概览, 1 = 流水, 2 = 审计, 3 = 推送健康
  final int initialTab;

  /// 顶层导航 visit 代际: 切回时静默重拉 (B-FRESH)。
  final int visitGeneration;

  /// 主壳 SSE 状态, 推送健康页签顶部显示实时连接是否通。
  final EventStreamStatus streamStatus;

  /// 测试接缝: 非空时用它们取数, 不走 apiClientProvider。
  final Future<List<Map<String, dynamic>>> Function()? costLoader;
  final Future<List<Map<String, dynamic>>> Function()? auditLoader;
  final Future<List<PushHealthRow>> Function()? pushLoader;

  @override
  ConsumerState<LedgerPage> createState() => _LedgerPageState();
}

/// 推送健康一行: 成员 + 其唤醒通道 (通道拉取失败时 channel 为 null,
/// 判定为未知, 不猜)。
class PushHealthRow {
  const PushHealthRow({required this.agent, this.channel});

  final Agent agent;
  final AgentWakeChannel? channel;
}

enum PushHealth { healthy, attention, notRegistered, unknown }

/// 推送健康判定 (纯函数, 可测): 只看 Hub 已记录的事实。
/// - 通道拉不到 -> 未知
/// - 没登记邮箱/webhook 且 Hub 不能直唤 -> 未登记唤醒
/// - 最近唤醒失败/部分送达/发信未配置/预算用完 -> 需关注
/// - 其余 (通道已登记且最近结果正常或还没唤醒过) -> 健康
PushHealth pushHealthVerdict(PushHealthRow row) {
  final AgentWakeChannel? channel = row.channel;
  if (channel == null) return PushHealth.unknown;
  if (!channel.hasAny && !row.agent.nativeHubCanWake) {
    return PushHealth.notRegistered;
  }
  final String status = (channel.lastStatus ?? '').toLowerCase();
  final bool emailOnly = (channel.email?.isNotEmpty ?? false) &&
      !(channel.webhookUrl?.isNotEmpty ?? false);
  if (status == 'partial' ||
      status == 'failed' ||
      status == 'no_channel' ||
      status.startsWith('http_') ||
      status.startsWith('email_') ||
      (channel.lastError?.isNotEmpty ?? false) ||
      (emailOnly && channel.emailDelivery == 'not_configured') ||
      channel.wakeBudgetRemaining == 0) {
    return PushHealth.attention;
  }
  return PushHealth.healthy;
}

class _LedgerPageState extends ConsumerState<LedgerPage> {
  late int _tab;
  List<Map<String, dynamic>>? _costs;
  List<Map<String, dynamic>>? _audit;
  List<PushHealthRow>? _push;
  String? _costError;
  String? _auditError;
  String? _pushError;
  bool _loading = false;
  int _loadSeq = 0;

  @override
  void initState() {
    super.initState();
    _tab = widget.initialTab.clamp(0, 3);
    unawaited(_load());
  }

  @override
  void didUpdateWidget(LedgerPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.initialTab != widget.initialTab) {
      _tab = widget.initialTab.clamp(0, 3);
    }
    if (oldWidget.visitGeneration != widget.visitGeneration) {
      unawaited(_load(silent: true));
    }
  }

  Future<List<Map<String, dynamic>>> _fetchCosts() {
    final Future<List<Map<String, dynamic>>> Function()? loader =
        widget.costLoader;
    if (loader != null) return loader();
    return ref.read(apiClientProvider).listCostEntries();
  }

  Future<List<Map<String, dynamic>>> _fetchAudit() {
    final Future<List<Map<String, dynamic>>> Function()? loader =
        widget.auditLoader;
    if (loader != null) return loader();
    return ref.read(apiClientProvider).listAuditEntries();
  }

  Future<List<PushHealthRow>> _fetchPush() async {
    final Future<List<PushHealthRow>> Function()? loader = widget.pushLoader;
    if (loader != null) return loader();
    final ApiClient api = ref.read(apiClientProvider);
    final List<Agent> agents = await api.listAgents();
    // 每成员一条唤醒通道; 单个失败只标该行未知, 不拖垮整页。
    return Future.wait(<Future<PushHealthRow>>[
      for (final Agent agent in agents)
        () async {
          try {
            final AgentWakeChannel channel =
                await api.getAgentWake(agent.agentId);
            return PushHealthRow(agent: agent, channel: channel);
          } catch (_) {
            return PushHealthRow(agent: agent);
          }
        }(),
    ]);
  }

  Future<void> _load({bool silent = false}) async {
    final int seq = ++_loadSeq;
    if (!silent && mounted) setState(() => _loading = true);
    Future<void> costs() async {
      try {
        final List<Map<String, dynamic>> rows = await _fetchCosts();
        if (mounted && seq == _loadSeq) {
          setState(() {
            _costs = rows;
            _costError = null;
          });
        }
      } catch (e) {
        if (mounted && seq == _loadSeq && _costs == null) {
          setState(() => _costError =
              e is ApiException ? e.message : tr('加载账本失败, 请重试'));
        }
      }
    }

    Future<void> audit() async {
      try {
        final List<Map<String, dynamic>> rows = await _fetchAudit();
        if (mounted && seq == _loadSeq) {
          setState(() {
            _audit = rows;
            _auditError = null;
          });
        }
      } catch (e) {
        if (mounted && seq == _loadSeq && _audit == null) {
          setState(() => _auditError =
              e is ApiException ? e.message : tr('加载账本失败, 请重试'));
        }
      }
    }

    Future<void> push() async {
      try {
        final List<PushHealthRow> rows = await _fetchPush();
        if (mounted && seq == _loadSeq) {
          setState(() {
            _push = rows;
            _pushError = null;
          });
        }
      } catch (e) {
        if (mounted && seq == _loadSeq && _push == null) {
          setState(() => _pushError =
              e is ApiException ? e.message : tr('加载推送健康失败, 请重试'));
        }
      }
    }

    await Future.wait(<Future<void>>[costs(), audit(), push()]);
    if (mounted && seq == _loadSeq) setState(() => _loading = false);
  }

  @override
  Widget build(BuildContext context) {
    final List<String> tabs = <String>[
      tr('概览'),
      tr('流水'),
      tr('审计'),
      tr('推送健康'),
    ];
    final Widget body = switch (_tab) {
      1 => _costList(context),
      2 => _auditList(context),
      3 => _pushList(context),
      _ => BudgetPage(visitGeneration: widget.visitGeneration),
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.fromLTRB(
              AppSpacing.lg, AppSpacing.md, AppSpacing.lg, 0),
          child: Row(
            children: <Widget>[
              for (int i = 0; i < tabs.length; i++) ...<Widget>[
                if (i > 0) const SizedBox(width: AppSpacing.sm),
                ChoiceChip(
                  key: Key('ledger-tab-$i'),
                  label: Text(tabs[i]),
                  selected: _tab == i,
                  onSelected: (_) => setState(() => _tab = i),
                ),
              ],
              const Spacer(),
              IconButton(
                key: const Key('ledger-refresh-button'),
                tooltip: tr('刷新'),
                onPressed: _loading ? null : () => unawaited(_load()),
                icon: _loading
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.refresh),
              ),
            ],
          ),
        ),
        Expanded(child: body),
      ],
    );
  }

  Widget _emptyOrError(String? error, String emptyText) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Text(error ?? emptyText),
          if (error != null) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            FilledButton(
              onPressed: () => unawaited(_load()),
              child: Text(tr('重试')),
            ),
          ],
        ],
      ),
    );
  }

  String _fmtTime(Object? raw) {
    if (raw == null) return tr('未知');
    final DateTime? parsed = DateTime.tryParse(raw.toString());
    if (parsed == null) return raw.toString();
    return parsed.toLocal().toString().substring(0, 19);
  }

  String _tierLabel(Object? tier) => switch (tier?.toString()) {
        'hub_measured' => tr('Hub 实测'),
        'self_reported' => tr('自报未核'),
        'subscription' => tr('订阅'),
        _ => tier?.toString() ?? tr('未知'),
      };

  Widget _costList(BuildContext context) {
    final List<Map<String, dynamic>>? rows = _costs;
    if (rows == null) {
      return _costError == null
          ? const Center(child: CircularProgressIndicator())
          : _emptyOrError(_costError, tr('暂无成本流水'));
    }
    if (rows.isEmpty) return _emptyOrError(null, tr('暂无成本流水'));
    return ListView.builder(
      padding: PageHeader.pagePadding,
      itemCount: rows.length,
      itemBuilder: (BuildContext context, int i) {
        final Map<String, dynamic> row = rows[i];
        // B-1: 金额缺失/脏型是未知, 不编 $0.00 (真 0 仍显 $0.00)。
        final num? cents =
            row['amount_cents'] is num ? row['amount_cents'] as num : null;
        final String agentLabel =
            (row['agent_id']?.toString().isNotEmpty ?? false)
                ? row['agent_id'].toString()
                : tr('未知');
        final bool verified = row['verified'] == true;
        return Card(
          child: ListTile(
            leading: Icon(
              verified ? Icons.verified_outlined : Icons.help_outline,
              color: verified ? AppColors.statusGreen : AppColors.statusAmber,
            ),
            title: Text(
              '$agentLabel · '
              '${cents == null ? tr('金额未知') : '\$${(cents / 100).toStringAsFixed(2)}'} · '
              '${_tierLabel(row['tier'])}',
            ),
            subtitle: Text(
              '${_fmtTime(row['created_at'])}'
              '${row['task_id'] == null || row['task_id'].toString().isEmpty ? '' : ' · ${row['task_id']}'}'
              '${row['note'] == null || row['note'].toString().isEmpty ? '' : ' · ${row['note']}'}'
              ' · ${verified ? tr('已核实') : tr('未核实')}',
            ),
          ),
        );
      },
    );
  }

  Widget _auditList(BuildContext context) {
    final List<Map<String, dynamic>>? rows = _audit;
    if (rows == null) {
      return _auditError == null
          ? const Center(child: CircularProgressIndicator())
          : _emptyOrError(_auditError, tr('暂无审计记录'));
    }
    if (rows.isEmpty) return _emptyOrError(null, tr('暂无审计记录'));
    return ListView.builder(
      padding: PageHeader.pagePadding,
      itemCount: rows.length,
      itemBuilder: (BuildContext context, int i) {
        final Map<String, dynamic> row = rows[i];
        return Card(
          child: ListTile(
            leading: const Icon(Icons.fact_check_outlined),
            title: Text(
                (row['action']?.toString().isNotEmpty ?? false)
                    ? row['action'].toString()
                    : tr('未知')),
            subtitle: Text(
              '${_fmtTime(row['created_at'])}'
              '${row['target'] == null || row['target'].toString().isEmpty ? '' : ' · ${row['target']}'}'
              '${row['seq'] == null ? '' : ' · seq ${row['seq']}'}',
            ),
          ),
        );
      },
    );
  }

  (String, Color) _verdictView(PushHealth verdict) => switch (verdict) {
        PushHealth.healthy => (tr('健康'), AppColors.statusGreen),
        PushHealth.attention => (tr('需关注'), AppColors.statusRed),
        PushHealth.notRegistered => (tr('未登记唤醒'), AppColors.statusAmber),
        PushHealth.unknown => (tr('状态未知'), AppColors.statusAmber),
      };

  String _channelSummary(AgentWakeChannel? channel,
      {bool nativeHubCanWake = false}) {
    if (channel == null) return tr('状态未知');
    final List<String> parts = <String>[
      // B-1: Hub 直唤与判定同口径, 摘要不再自相矛盾报未登记。
      if (nativeHubCanWake) tr('Hub 直唤'),
      if (channel.webhookUrl?.isNotEmpty ?? false)
        '${tr('Webhook 唤醒')}: ${Uri.tryParse(channel.webhookUrl!)?.host ?? tr('已配置')}',
      if (channel.email?.isNotEmpty ?? false)
        // 发信状态只认 enabled/not_configured, 其余未知不编已配置。
        '${tr('邮箱唤醒')}: ${switch (channel.emailDelivery) {
          'enabled' => tr('已配置'),
          'not_configured' => tr('发信未配置'),
          _ => tr('未知'),
        }}',
    ];
    return parts.isEmpty ? tr('未登记唤醒') : parts.join(' · ');
  }

  Widget _pushList(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final (String sseLabel, Color sseColor) =
        switch (widget.streamStatus) {
      EventStreamStatus.connected => (tr('已连接'), AppColors.statusGreen),
      EventStreamStatus.connecting => (tr('连接中'), AppColors.statusAmber),
      EventStreamStatus.disconnected => (tr('已断开'), AppColors.statusRed),
    };
    final List<PushHealthRow>? rows = _push;
    final Widget header = Padding(
      padding: const EdgeInsets.fromLTRB(
          AppSpacing.lg, AppSpacing.md, AppSpacing.lg, 0),
      child: Row(
        children: <Widget>[
          Icon(Icons.circle, size: 12, color: sseColor),
          const SizedBox(width: AppSpacing.sm),
          Text('${tr('实时连接')}: $sseLabel',
              style: theme.textTheme.bodyMedium),
          if (rows != null) ...<Widget>[
            const SizedBox(width: AppSpacing.md),
            Expanded(
              child: Text(
                trf(
                    '{0} 名成员健康, {1} 名需关注, {2} 名未登记唤醒, {3} 名状态未知',
                    <Object?>[
                      rows
                          .where((PushHealthRow r) =>
                              pushHealthVerdict(r) == PushHealth.healthy)
                          .length,
                      rows
                          .where((PushHealthRow r) =>
                              pushHealthVerdict(r) == PushHealth.attention)
                          .length,
                      rows
                          .where((PushHealthRow r) =>
                              pushHealthVerdict(r) ==
                              PushHealth.notRegistered)
                          .length,
                      // B-1: 未知单列计数, 全未知不显 0/0/0 失真。
                      rows
                          .where((PushHealthRow r) =>
                              pushHealthVerdict(r) == PushHealth.unknown)
                          .length,
                    ]),
                style: theme.textTheme.bodySmall,
              ),
            ),
          ],
        ],
      ),
    );
    if (rows == null) {
      return Column(
        children: <Widget>[
          header,
          Expanded(
            child: _pushError == null
                ? const Center(child: CircularProgressIndicator())
                : _emptyOrError(_pushError, tr('暂无成员')),
          ),
        ],
      );
    }
    if (rows.isEmpty) {
      return Column(
        children: <Widget>[
          header,
          Expanded(child: _emptyOrError(null, tr('暂无成员'))),
        ],
      );
    }
    return Column(
      children: <Widget>[
        header,
        Expanded(
          child: ListView.builder(
            padding: PageHeader.pagePadding,
            itemCount: rows.length,
            itemBuilder: (BuildContext context, int i) {
              final PushHealthRow row = rows[i];
              final Agent agent = row.agent;
              final AgentWakeChannel? channel = row.channel;
              final (String label, Color color) =
                  _verdictView(pushHealthVerdict(row));
              final List<String> lines = <String>[
                _channelSummary(channel,
                    nativeHubCanWake: agent.nativeHubCanWake),
                '${tr('心跳')}: ${agent.heartbeatStatus.isEmpty ? tr('未知') : agent.heartbeatStatus}'
                    ' · ${tr('最近在线')}: ${agent.lastSeenAt == null ? tr('未知') : _fmtTime(agent.lastSeenAt!.toIso8601String())}',
                // B-1: 通道拉不到是未知, 拉到且无记录才说从未唤醒。
                '${tr('最近唤醒')}: ${channel == null ? tr('未知') : channel.lastWakeAt == null ? tr('从未唤醒') : _fmtTime(channel.lastWakeAt!.toIso8601String())}'
                    '${channel?.lastStatus == null ? '' : ' · ${tr('最近状态')}: ${channel!.lastStatus}'}',
                if (channel?.wakeBudgetMax != null)
                  '${tr('唤醒预算')}: ${trf('窗口内已用 {0} / 上限 {1}', <Object?>[channel!.wakeBudgetUsed ?? tr('未知'), channel.wakeBudgetMax])}'
                      '${channel.minIntervalSeconds == null ? '' : ' · ${trf('最小间隔 {0} 秒', <Object?>[channel.minIntervalSeconds])}'}',
                if (channel?.lastError?.isNotEmpty ?? false)
                  channel!.lastError!,
              ];
              return Card(
                child: ListTile(
                  leading: Icon(Icons.circle, size: 14, color: color),
                  title: Text('${agent.displayName} · $label'),
                  subtitle: Text(lines.join('\n')),
                  isThreeLine: true,
                ),
              );
            },
          ),
        ),
      ],
    );
  }
}
