import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';

class AgentsPage extends ConsumerStatefulWidget {
  const AgentsPage({super.key});

  @override
  ConsumerState<AgentsPage> createState() => _AgentsPageState();
}

class _AgentsPageState extends ConsumerState<AgentsPage> {
  static const Duration _pollInterval = Duration(seconds: 5);
  Timer? _pollTimer;
  List<Agent> _agents = <Agent>[];
  bool _isLoading = true;
  String? _errorMessage;
  String? _expandedAgentId;
  final Set<String> _busyAgentIds = <String>{};

  @override
  void initState() {
    super.initState();
    _fetchAgents(showLoading: true);
    _pollTimer = Timer.periodic(_pollInterval, (_) {
      _fetchAgents(showLoading: false);
    });
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  Future<void> _fetchAgents({required bool showLoading}) async {
    if (showLoading) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
    }
    try {
      final ApiClient apiClient = ref.read(apiClientProvider);
      final List<Agent> agents = await apiClient.listAgents();
      if (!mounted) return;
      setState(() {
        _agents = agents;
        _isLoading = false;
        _errorMessage = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _isLoading = false;
        _errorMessage = _messageFor(error);
      });
    }
  }

  String _messageFor(Object error) {
    if (error is ApiException) {
      return error.message;
    }
    return '加载 Agent 列表失败, 请重试';
  }

  Future<bool> _confirm(String title, String content) async {
    final bool? result = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text(title),
          content: Text(content),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('确认'),
            ),
          ],
        );
      },
    );
    return result ?? false;
  }

  Future<void> _approve(Agent agent) async {
    final bool confirmed = await _confirm(
      '批准 Agent',
      '确认批准 Agent「${agent.name}」(${agent.agentId}) 吗?',
    );
    if (!confirmed) return;
    await _runAction(agent.agentId, () async {
      final ApiClient apiClient = ref.read(apiClientProvider);
      await apiClient.approveAgent(agent.agentId);
    });
  }

  Future<void> _suspend(Agent agent) async {
    final bool confirmed = await _confirm(
      '暂停 Agent',
      '确认暂停 Agent「${agent.name}」(${agent.agentId}) 吗?',
    );
    if (!confirmed) return;
    await _runAction(agent.agentId, () async {
      final ApiClient apiClient = ref.read(apiClientProvider);
      await apiClient.suspendAgent(agent.agentId);
    });
  }

  Future<void> _runAction(String agentId, Future<void> Function() action) async {
    setState(() {
      _busyAgentIds.add(agentId);
    });
    try {
      await action();
      await _fetchAgents(showLoading: false);
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_messageFor(error))),
      );
    } finally {
      if (mounted) {
        setState(() {
          _busyAgentIds.remove(agentId);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(child: _buildBody(context)),
    );
  }

  Widget _buildBody(BuildContext context) {
    if (_isLoading && _agents.isEmpty && _errorMessage == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_errorMessage != null && _agents.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(_errorMessage!, style: Theme.of(context).textTheme.bodyMedium),
            const SizedBox(height: 12),
            OutlinedButton(
              onPressed: () => _fetchAgents(showLoading: true),
              child: const Text('重试'),
            ),
          ],
        ),
      );
    }
    if (_agents.isEmpty) {
      return Center(
        child: Text('暂无 Agent', style: Theme.of(context).textTheme.bodyMedium),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (_errorMessage != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
            child: Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    _errorMessage!,
                    style: Theme.of(context).textTheme.bodySmall?.copyWith(
                          color: Theme.of(context).colorScheme.error,
                        ),
                  ),
                ),
                TextButton(
                  onPressed: () => _fetchAgents(showLoading: true),
                  child: const Text('重试'),
                ),
              ],
            ),
          ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
          child: Text('Agents', style: Theme.of(context).textTheme.titleMedium),
        ),
        Expanded(
          child: ListView.separated(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            itemCount: _agents.length,
            separatorBuilder: (_, __) => const SizedBox(height: 8),
            itemBuilder: (BuildContext context, int index) {
              final Agent agent = _agents[index];
              return _AgentCard(
                agent: agent,
                expanded: _expandedAgentId == agent.agentId,
                busy: _busyAgentIds.contains(agent.agentId),
                onTap: () {
                  setState(() {
                    _expandedAgentId =
                        _expandedAgentId == agent.agentId ? null : agent.agentId;
                  });
                },
                onApprove: () => _approve(agent),
                onSuspend: () => _suspend(agent),
              );
            },
          ),
        ),
      ],
    );
  }
}

class _AgentCard extends StatelessWidget {
  const _AgentCard({
    required this.agent,
    required this.expanded,
    required this.busy,
    required this.onTap,
    required this.onApprove,
    required this.onSuspend,
  });

  final Agent agent;
  final bool expanded;
  final bool busy;
  final VoidCallback onTap;
  final VoidCallback onApprove;
  final VoidCallback onSuspend;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.large),
        side: BorderSide(color: colorScheme.outlineVariant),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          InkWell(
            onTap: onTap,
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(agent.name, style: Theme.of(context).textTheme.titleSmall),
                        const SizedBox(height: 4),
                        Text(
                          agent.agentId,
                          style: Theme.of(context).textTheme.bodySmall?.copyWith(
                                color: colorScheme.onSurfaceVariant,
                              ),
                        ),
                      ],
                    ),
                  ),
                  _StatusChip(label: agent.status),
                  const SizedBox(width: 8),
                  _StatusChip(label: agent.presence),
                  const SizedBox(width: 8),
                  Text('能力 ${agent.capabilities.length}',
                      style: Theme.of(context).textTheme.bodySmall),
                  const SizedBox(width: 8),
                  Icon(expanded ? Icons.expand_less : Icons.expand_more),
                ],
              ),
            ),
          ),
          if (expanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Divider(color: colorScheme.outlineVariant),
                  const SizedBox(height: 12),
                  _DetailRow(label: 'Endpoint', value: agent.endpoint),
                  const SizedBox(height: 8),
                  _DetailRow(
                    label: 'Last Seen',
                    value: agent.lastSeenAt?.toIso8601String() ?? '',
                  ),
                  const SizedBox(height: 8),
                  Text('Capabilities', style: Theme.of(context).textTheme.bodySmall),
                  const SizedBox(height: 4),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: agent.capabilities
                        .map((String capability) => Chip(label: Text(capability)))
                        .toList(),
                  ),
                  const SizedBox(height: 16),
                  Row(
                    children: <Widget>[
                      FilledButton(
                        onPressed: busy ? null : onApprove,
                        child: busy
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : const Text('批准'),
                      ),
                      const SizedBox(width: 12),
                      OutlinedButton(
                        onPressed: busy ? null : onSuspend,
                        child: const Text('暂停'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(AppRadius.small),
      ),
      child: Text(label, style: Theme.of(context).textTheme.labelSmall),
    );
  }
}

class _DetailRow extends StatelessWidget {
  const _DetailRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SizedBox(
          width: 96,
          child: Text(
            label,
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
          ),
        ),
        Expanded(
          child: Text(value.isEmpty ? '-' : value,
              style: Theme.of(context).textTheme.bodySmall),
        ),
      ],
    );
  }
}
