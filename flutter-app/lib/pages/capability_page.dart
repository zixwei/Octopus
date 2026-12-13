import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';

/// 静态能力表页 (docs/capability-table.md, #164): 谁能干什么, 主人
/// 手工维护。agent 注册时自报的能力单独标「自报, 未核实」, 不和
/// 表里条目混; 派活按这张表, 不按自报。
class CapabilityPage extends ConsumerStatefulWidget {
  const CapabilityPage({super.key});

  @override
  ConsumerState<CapabilityPage> createState() => _CapabilityPageState();
}

class _CapabilityPageState extends ConsumerState<CapabilityPage> {
  List<CapabilityAgent> _agents = const <CapabilityAgent>[];
  bool _loading = true;
  String? _error;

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
      final List<CapabilityAgent> agents =
          await ref.read(apiClientProvider).listCapabilityTable();
      if (!mounted) return;
      setState(() {
        _agents = agents;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e.statusCode == 404
            ? '当前 Hub 还没有能力表, 升级 Hub 后再试'
            : e.message;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '加载能力表失败, 请重试';
      });
    }
  }

  void _snack(String text) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _edit(CapabilityAgent agent) async {
    final List<CapabilityEntry>? entries =
        await showDialog<List<CapabilityEntry>>(
      context: context,
      builder: (BuildContext ctx) => _CapabilityEditDialog(agent: agent),
    );
    if (entries == null || !mounted) return;
    try {
      await ref
          .read(apiClientProvider)
          .replaceCapabilityEntries(agent.agentId, entries);
      _snack('已保存 ${agent.displayName} 的能力');
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack('保存失败: ${e.message}');
    } catch (_) {
      if (mounted) _snack('保存失败, 请重试');
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return Scaffold(
      body: Padding(
        padding: PageHeader.pagePadding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            PageHeader(
              title: '能力表',
              subtitle: '谁能干什么, 你手工维护, 派活按这张表。'
                  '成员自报的能力未核实, 只作对照。',
              actions: <Widget>[
                IconButton(
                  tooltip: '刷新',
                  onPressed: _loading ? null : _load,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            Expanded(child: _buildBody(theme)),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(ThemeData theme) {
    if (_loading && _agents.isEmpty) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _agents.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(onPressed: _load, child: const Text('重试')),
          ],
        ),
      );
    }
    if (_agents.isEmpty) {
      return const EmptyState(
        icon: Icons.table_chart_outlined,
        title: '还没有成员',
        hint: '先连接成员, 再回来给他们记能力',
      );
    }
    return ListView.separated(
      itemCount: _agents.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (BuildContext context, int index) =>
          _buildRow(theme, _agents[index]),
    );
  }

  Widget _buildRow(ThemeData theme, CapabilityAgent agent) {
    final List<String> meta = <String>[
      if (agent.product.isNotEmpty) agent.product,
      if (agent.role.isNotEmpty) agent.role,
      agent.presence == 'online' ? '在线' : '离线',
    ];
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    agent.displayName,
                    style: theme.textTheme.titleMedium,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                Text(meta.join(' · '), style: theme.textTheme.bodySmall),
                IconButton(
                  tooltip: '编辑能力',
                  onPressed: () => _edit(agent),
                  icon: const Icon(Icons.edit_outlined),
                ),
              ],
            ),
            if (agent.entries.isEmpty)
              Text('还没记能力, 点右边铅笔填',
                  style: theme.textTheme.bodySmall)
            else
              Wrap(
                spacing: AppSpacing.sm,
                runSpacing: AppSpacing.sm,
                children: <Widget>[
                  for (final CapabilityEntry entry in agent.entries)
                    Chip(
                      label: Text(
                        '${entry.capability} · ${entry.levelLabel}'
                        '${entry.note.isEmpty ? '' : ' (${entry.note})'}',
                      ),
                      visualDensity: VisualDensity.compact,
                    ),
                ],
              ),
            if (agent.selfReported.isNotEmpty) ...<Widget>[
              const SizedBox(height: AppSpacing.sm),
              Text(
                '自报, 未核实: ${agent.selfReported.join('、')}',
                style: theme.textTheme.bodySmall
                    ?.copyWith(color: theme.colorScheme.outline),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _EntryDraft {
  _EntryDraft(CapabilityEntry? entry)
      : capability = TextEditingController(text: entry?.capability ?? ''),
        note = TextEditingController(text: entry?.note ?? ''),
        level = entry?.level ?? 'secondary';

  final TextEditingController capability;
  final TextEditingController note;
  String level;

  void dispose() {
    capability.dispose();
    note.dispose();
  }
}

class _CapabilityEditDialog extends StatefulWidget {
  const _CapabilityEditDialog({required this.agent});

  final CapabilityAgent agent;

  @override
  State<_CapabilityEditDialog> createState() => _CapabilityEditDialogState();
}

class _CapabilityEditDialogState extends State<_CapabilityEditDialog> {
  late final List<_EntryDraft> _drafts;

  @override
  void initState() {
    super.initState();
    _drafts = widget.agent.entries.map(_EntryDraft.new).toList();
    if (_drafts.isEmpty) _drafts.add(_EntryDraft(null));
  }

  @override
  void dispose() {
    for (final _EntryDraft draft in _drafts) {
      draft.dispose();
    }
    super.dispose();
  }

  void _save() {
    final List<CapabilityEntry> entries = <CapabilityEntry>[
      for (final _EntryDraft draft in _drafts)
        if (draft.capability.text.trim().isNotEmpty)
          CapabilityEntry(
            capability: draft.capability.text.trim(),
            level: draft.level,
            note: draft.note.text.trim(),
          ),
    ];
    Navigator.of(context).pop(entries);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('${widget.agent.displayName} 的能力'),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              for (int i = 0; i < _drafts.length; i++) ...<Widget>[
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Expanded(
                      flex: 3,
                      child: TextField(
                        controller: _drafts[i].capability,
                        decoration: const InputDecoration(
                          labelText: '能力',
                          hintText: '如 代码开发',
                        ),
                      ),
                    ),
                    const SizedBox(width: AppSpacing.sm),
                    DropdownButton<String>(
                      value: _drafts[i].level,
                      items: const <DropdownMenuItem<String>>[
                        DropdownMenuItem(value: 'primary', child: Text('擅长')),
                        DropdownMenuItem(
                            value: 'secondary', child: Text('能做')),
                        DropdownMenuItem(
                            value: 'excluded', child: Text('不接')),
                      ],
                      onChanged: (String? value) {
                        if (value != null) {
                          setState(() => _drafts[i].level = value);
                        }
                      },
                    ),
                    IconButton(
                      tooltip: '删这一项',
                      onPressed: () => setState(() {
                        _drafts.removeAt(i).dispose();
                      }),
                      icon: const Icon(Icons.delete_outline),
                    ),
                  ],
                ),
                TextField(
                  controller: _drafts[i].note,
                  decoration: const InputDecoration(
                    labelText: '备注 (可空)',
                    hintText: '如 只接 Windows 端',
                  ),
                ),
                const SizedBox(height: AppSpacing.md),
              ],
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: () =>
                      setState(() => _drafts.add(_EntryDraft(null))),
                  icon: const Icon(Icons.add),
                  label: const Text('加一项'),
                ),
              ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _save, child: const Text('保存')),
      ],
    );
  }
}
