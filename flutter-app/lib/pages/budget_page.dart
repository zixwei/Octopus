import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';

class BudgetPage extends ConsumerStatefulWidget {
  const BudgetPage({super.key});

  @override
  ConsumerState<BudgetPage> createState() => _BudgetPageState();
}

class _BudgetPageState extends ConsumerState<BudgetPage> {
  String? _tenantId;
  bool _checkingTenant = true;
  BudgetSummary? _summary;
  List<dynamic> _events = const [];
  bool _loading = true;
  String? _error;
  final TextEditingController _limitController = TextEditingController();
  bool _saving = false;
  String? _saveError;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _init();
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
      _timer = Timer.periodic(
        const Duration(seconds: 10),
        (_) => _load(silent: true),
      );
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    _limitController.dispose();
    super.dispose();
  }

  Future<void> _load({bool silent = false}) async {
    final tenantId = _tenantId;
    if (tenantId == null || tenantId.isEmpty) return;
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
      if (!mounted) return;
      setState(() {
        _summary = summary;
        _events = events is List ? events : const [];
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e is ApiException ? e.message : '加载预算信息失败';
      });
    }
  }

  String _formatCents(int? cents) {
    if (cents == null) return '未设置';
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
        return '已批准';
      case 'denied':
        return '已拒绝';
      case 'pending':
      default:
        return '待处理';
    }
  }

  Future<void> _saveLimit() async {
    final tenantId = _tenantId;
    if (tenantId == null || tenantId.isEmpty) return;
    final text = _limitController.text.trim();
    final dollars = double.tryParse(text);
    if (dollars == null || dollars < 0) {
      setState(() => _saveError = '请输入合法的金额');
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
        'reason': '设置预算限额 \$$reasonAmount',
      });
      if (!mounted) return;
      setState(() => _saving = false);
      await _showApprovalDialog(approval, tenantId, limitCents, dollars);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _saveError = e is ApiException ? e.message : '创建审批失败';
      });
    }
  }

  Future<void> _showApprovalDialog(
    Approval approval,
    String tenantId,
    int limitCents,
    double dollars,
  ) async {
    Approval current = approval;
    bool refreshing = false;
    bool executing = false;
    String? dialogError;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) {
        return StatefulBuilder(
          builder: (innerContext, setDialogState) {
            final canExecute = current.status == 'granted' && !executing;
            return AlertDialog(
              title: const Text('等待审批'),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('审批 ID: ${current.approvalId}'),
                  const SizedBox(height: AppSpacing.sm),
                  Text('当前状态: ${_approvalStatusLabel(current.status)}'),
                  const SizedBox(height: AppSpacing.sm),
                  const Text('请到批准页批准这条审批, 批准后点执行设置'),
                  if (dialogError != null) ...[
                    const SizedBox(height: AppSpacing.sm),
                    Text(
                      dialogError!,
                      style: TextStyle(
                        color: Theme.of(innerContext).colorScheme.error,
                      ),
                    ),
                  ],
                ],
              ),
              actions: [
                TextButton(
                  onPressed: refreshing || executing
                      ? null
                      : () async {
                          setDialogState(() {
                            refreshing = true;
                            dialogError = null;
                          });
                          try {
                            final client = ref.read(apiClientProvider);
                            final updated =
                                await client.getApproval(current.approvalId);
                            setDialogState(() {
                              current = updated;
                              refreshing = false;
                            });
                          } catch (e) {
                            setDialogState(() {
                              refreshing = false;
                              dialogError =
                                  e is ApiException ? e.message : '刷新状态失败';
                            });
                          }
                        },
                  child: refreshing
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('刷新状态'),
                ),
                TextButton(
                  onPressed: canExecute
                      ? () async {
                          setDialogState(() {
                            executing = true;
                            dialogError = null;
                          });
                          try {
                            final client = ref.read(apiClientProvider);
                            await client.setBudgetLimit(
                              tenantId,
                              limitCents,
                              current.approvalId,
                            );
                            if (!mounted) return;
                            Navigator.of(dialogContext).pop();
                            await _load();
                            if (!mounted) return;
                            ScaffoldMessenger.of(context).showSnackBar(
                              SnackBar(
                                content: Text(
                                  '限额已设置为 \$${dollars.toStringAsFixed(2)}',
                                ),
                              ),
                            );
                          } catch (e) {
                            setDialogState(() {
                              executing = false;
                              dialogError = e is ApiException &&
                                      e.statusCode == 403
                                  ? '审批未通过或已被使用, 请重新申请'
                                  : e is ApiException
                                      ? e.message
                                      : '执行设置失败';
                            });
                          }
                        }
                      : null,
                  child: executing
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('执行设置'),
                ),
                TextButton(
                  onPressed: () => Navigator.of(dialogContext).pop(),
                  child: const Text('关闭'),
                ),
              ],
            );
          },
        );
      },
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
          child: Text('请先在设置里填写租户 ID', style: theme.textTheme.bodyLarge),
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
                        child: const Text('重试'),
                      ),
                    ],
                  ),
                )
              : SingleChildScrollView(
                  padding: const EdgeInsets.all(AppSpacing.md),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              '已用',
                              _formatCents(_summary?.usageCents),
                            ),
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              '限额',
                              _formatCents(_summary?.limitCents),
                            ),
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Expanded(
                            child: _buildSummaryCard(
                              theme,
                              '剩余',
                              _formatCents(_summary?.remainingCents),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: AppSpacing.lg),
                      Text('使用记录', style: theme.textTheme.titleMedium),
                      const SizedBox(height: AppSpacing.sm),
                      _buildEventsList(theme),
                      const SizedBox(height: AppSpacing.lg),
                      Text('设置限额', style: theme.textTheme.titleMedium),
                      const SizedBox(height: AppSpacing.sm),
                      _buildLimitForm(theme),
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

  Widget _buildEventsList(ThemeData theme) {
    if (_events.isEmpty) {
      return Text('暂无使用记录', style: theme.textTheme.bodyMedium);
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
                      Text('任务: $taskId', style: theme.textTheme.bodySmall),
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
              decoration: const InputDecoration(
                labelText: '限额 (美元)',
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
                    : const Text('保存限额'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
