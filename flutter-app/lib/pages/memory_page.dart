import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../core/l10n.dart';

/// 共享记忆库页 (docs/shared-memory.md): 全队一本账, 分三层。
/// 共享层所有 agent 可读; 私有层默认私有只有本人; 临时层是单任务
/// 上下文, 任务结束归档。过期条目标记「已过期」排最后; agent 写的
/// 重要决定先待确认, 在这里点确认后全队才看得到。密钥不进记忆库。
class MemoryPage extends ConsumerStatefulWidget {
  const MemoryPage({super.key, this.visitGeneration = 0});

  /// 顶层导航 visit 代际 (壳层切回本页时 +1): 保活后切回靠
  /// didUpdateWidget 察觉代际变化静默重拉, 不转圈不丢 State。
  final int visitGeneration;

  @override
  ConsumerState<MemoryPage> createState() => _MemoryPageState();
}

class _MemoryPageState extends ConsumerState<MemoryPage> {
  List<MemoryEntry> _entries = const <MemoryEntry>[];
  bool _loading = true;
  String? _error;
  String _layerFilter = '';
  final Set<String> _busyIds = <String>{};
  int _loadSeq = 0;
  bool _hasLoaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(MemoryPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.visitGeneration != widget.visitGeneration) {
      unawaited(_load(silent: true));
    }
  }

  Future<void> _load({bool silent = false}) async {
    final int seq = ++_loadSeq;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final List<MemoryEntry> entries = await ref
          .read(apiClientProvider)
          .listMemories(layer: _layerFilter, includeArchived: true);
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _entries = entries;
        _loading = false;
        _error = null;
        _hasLoaded = true;
      });
    } on ApiException catch (e) {
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        // 静默重拉失败保留旧条目 (含空列表成功态), 不进错误屏。
        if (!silent || !_hasLoaded) {
          _error = e.statusCode == 404
              ? tr('当前 Hub 还没有共享记忆库, 升级 Hub 后再试')
              : e.message;
        }
      });
    } catch (_) {
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        if (!silent || !_hasLoaded) _error = tr('加载记忆失败, 请重试');
      });
    }
  }

  void _snack(String text) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _edit({MemoryEntry? entry}) async {
    final Map<String, dynamic>? body = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (BuildContext ctx) => _MemoryEditDialog(entry: entry),
    );
    if (body == null || !mounted) return;
    try {
      if (entry == null) {
        await ref.read(apiClientProvider).createMemory(body);
        _snack(tr('已记下'));
      } else {
        await ref.read(apiClientProvider).updateMemory(entry.memoryId, body);
        _snack(tr('已保存, 旧版留了历史可回滚'));
      }
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('保存失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('保存失败, 请重试'));
    }
  }

  Future<void> _import() async {
    final Map<String, dynamic>? body =
        await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (BuildContext ctx) => const _MemoryImportDialog(),
    );
    if (body == null || !mounted) return;
    try {
      final Map<String, dynamic> result =
          await ref.read(apiClientProvider).importMemories(body);
      final int errors = (result['errors'] as List<dynamic>? ?? const [])
          .length;
      _snack(trf('导入完成: 新增 {0}, 更新 {1}, ', <Object?>[result['created'], result['updated']]) +
          trf('跳过 {0}{1}', <Object?>[result['skipped'], errors > 0 ? trf(', 失败 {0}', <Object?>[errors]) : '']));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('导入失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('导入失败, 请重试'));
    }
  }

  Future<void> _export() async {
    try {
      final Map<String, dynamic> result = await ref
          .read(apiClientProvider)
          .exportMemories(layer: _layerFilter);
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (BuildContext ctx) => AlertDialog(
          title: Text(trf('导出记忆 ({0} 条)', <Object?>[result['total']])),
          content: SizedBox(
            width: 560,
            child: SingleChildScrollView(
              child: SelectableText(
                (result['markdown'] as String? ?? '').isEmpty
                    ? tr('还没有可导出的记忆')
                    : result['markdown'] as String,
              ),
            ),
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: Text(tr('关闭')),
            ),
          ],
        ),
      );
    } on ApiException catch (e) {
      if (mounted) _snack(trf('导出失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('导出失败, 请重试'));
    }
  }

  Future<void> _confirm(MemoryEntry entry) async {
    if (_busyIds.contains(entry.memoryId)) return;
    setState(() => _busyIds.add(entry.memoryId));
    try {
      await ref.read(apiClientProvider).confirmMemory(entry.memoryId);
      if (!mounted) return;
      _snack(tr('已确认, 全队都能看到了'));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('确认失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('确认失败, 请重试'));
    } finally {
      if (mounted) setState(() => _busyIds.remove(entry.memoryId));
    }
  }

  Future<void> _reject(MemoryEntry entry) async {
    if (_busyIds.contains(entry.memoryId)) return;
    setState(() => _busyIds.add(entry.memoryId));
    try {
      await ref.read(apiClientProvider).rejectMemory(entry.memoryId);
      if (!mounted) return;
      _snack(tr('已拒绝, 这条写入不会生效'));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('拒绝失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('拒绝失败, 请重试'));
    } finally {
      if (mounted) setState(() => _busyIds.remove(entry.memoryId));
    }
  }

  Future<void> _undo(MemoryEntry entry) async {
    if (_busyIds.contains(entry.memoryId)) return;
    setState(() => _busyIds.add(entry.memoryId));
    try {
      await ref.read(apiClientProvider).undoMemory(entry.memoryId);
      if (!mounted) return;
      _snack(tr('已撤销最近一次写入'));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('撤销失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('撤销失败, 请重试'));
    } finally {
      if (mounted) setState(() => _busyIds.remove(entry.memoryId));
    }
  }

  Future<void> _delete(MemoryEntry entry) async {
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (BuildContext ctx) => AlertDialog(
        title: Text(tr('删除记忆')),
        content: Text(trf('确定删除「{0}」吗? 历史版本也会一起删掉。', <Object?>[entry.title])),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(tr('取消')),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(tr('删除')),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await ref.read(apiClientProvider).deleteMemory(entry.memoryId);
      if (!mounted) return;
      _snack(tr('已删除'));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('删除失败: {0}', <Object?>[e.message]));
    } catch (_) {
      if (mounted) _snack(tr('删除失败, 请重试'));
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
              title: tr('记忆'),
              subtitle: tr('共享记忆库: 定过的事写一处, 所有 agent 开工先读。') +
                  tr('默认私有, 共享要显式选; 密钥不要放这里, 放密钥库。'),
              actions: <Widget>[
                IconButton(
                  tooltip: tr('刷新'),
                  onPressed: _loading ? null : () => _load(),
                  icon: const Icon(Icons.refresh),
                ),
                OutlinedButton.icon(
                  onPressed: _import,
                  icon: const Icon(Icons.upload_file_outlined),
                  label: Text(tr('批量导入')),
                ),
                OutlinedButton.icon(
                  onPressed: _export,
                  icon: const Icon(Icons.download_outlined),
                  label: Text(tr('导出')),
                ),
                FilledButton.icon(
                  onPressed: () => _edit(),
                  icon: const Icon(Icons.add),
                  label: Text(tr('记一条')),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            Wrap(
              spacing: AppSpacing.sm,
              children: <Widget>[
                for (final (String value, String label) in <(String, String)>[
                  ('', tr('全部')),
                  ('shared', tr('共享')),
                  ('private', tr('私有')),
                  ('ephemeral', tr('临时')),
                ])
                  ChoiceChip(
                    label: Text(label),
                    selected: _layerFilter == value,
                    onSelected: (_) {
                      setState(() => _layerFilter = value);
                      _load();
                    },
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
    if (_loading && _entries.isEmpty) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _entries.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(onPressed: () => _load(), child: Text(tr('重试'))),
          ],
        ),
      );
    }
    if (_entries.isEmpty) {
      return EmptyState(
        icon: Icons.menu_book_outlined,
        title: tr('还没有记忆'),
        hint: tr('点右上角记一条, 或让 agent 把定过的事写进来'),
      );
    }
    return ListView.separated(
      itemCount: _entries.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (BuildContext context, int index) =>
          _buildRow(theme, _entries[index]),
    );
  }

  Widget _buildRow(ThemeData theme, MemoryEntry entry) {
    final bool busy = _busyIds.contains(entry.memoryId);
    final List<String> meta = <String>[
      entry.layerLabel,
      if (entry.category.isNotEmpty) entry.category,
      trf('{0} 写的', <Object?>[entry.authorLabel]),
      if (entry.source.isNotEmpty) trf('来源: {0}', <Object?>[entry.source]),
      if (entry.verifiedAt != null) trf('核实 {0}', <Object?>[_formatTime(entry.verifiedAt!)]),
      if (entry.validUntil != null)
        trf('有效期至 {0}', <Object?>[_formatTime(entry.validUntil!)]),
      if (entry.expired) tr('已过期'),
      if (entry.status == 'pending') tr('待确认'),
      if (entry.status == 'rejected') tr('已拒绝'),
      if (entry.status == 'archived') tr('已归档'),
      if (entry.important) tr('重要'),
    ];
    return GlassPanel(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.md,
        vertical: AppSpacing.sm,
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(
            entry.layer == 'shared'
                ? Icons.groups_outlined
                : entry.layer == 'ephemeral'
                    ? Icons.timer_outlined
                    : Icons.lock_outline,
            color: entry.expired
                ? theme.colorScheme.error
                : AppColors.brandPurple,
          ),
          const SizedBox(width: AppSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  entry.title,
                  style: theme.textTheme.titleSmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 2),
                Text(
                  entry.content,
                  style: theme.textTheme.bodyMedium,
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 2),
                Text(
                  meta.join(' · '),
                  style: theme.textTheme.labelMedium,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
          ),
          if (entry.status == 'pending') ...<Widget>[
            FilledButton(
              onPressed: busy ? null : () => _confirm(entry),
              child: Text(tr('确认')),
            ),
            TextButton(
              onPressed: busy ? null : () => _reject(entry),
              child: Text(tr('拒绝')),
            ),
          ],
          if (entry.status == 'active')
            IconButton(
              tooltip: tr('撤销最近写入'),
              onPressed: busy ? null : () => _undo(entry),
              icon: const Icon(Icons.undo_outlined),
            ),
          IconButton(
            tooltip: tr('编辑'),
            onPressed: () => _edit(entry: entry),
            icon: const Icon(Icons.edit_outlined),
          ),
          IconButton(
            tooltip: tr('删除'),
            onPressed: () => _delete(entry),
            icon: const Icon(Icons.delete_outline),
          ),
        ],
      ),
    );
  }

  static String _formatTime(DateTime time) {
    final DateTime local = time.toLocal();
    String two(int value) => value.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)}';
  }
}

class _MemoryEditDialog extends StatefulWidget {
  const _MemoryEditDialog({this.entry});

  final MemoryEntry? entry;

  @override
  State<_MemoryEditDialog> createState() => _MemoryEditDialogState();
}

class _MemoryEditDialogState extends State<_MemoryEditDialog> {
  late final TextEditingController _title;
  late final TextEditingController _content;
  late final TextEditingController _category;
  late final TextEditingController _source;
  late final TextEditingController _taskId;
  late String _layer;
  late bool _important;

  @override
  void initState() {
    super.initState();
    final MemoryEntry? entry = widget.entry;
    _title = TextEditingController(text: entry?.title ?? '');
    _content = TextEditingController(text: entry?.content ?? '');
    _category = TextEditingController(text: entry?.category ?? '');
    _source = TextEditingController(text: entry?.source ?? '');
    _taskId = TextEditingController(text: entry?.taskId ?? '');
    // 新建默认私有: 共享必须显式选, 和 Hub 口径一致。
    _layer = entry?.layer ?? 'private';
    _important = entry?.important ?? false;
  }

  @override
  void dispose() {
    _title.dispose();
    _content.dispose();
    _category.dispose();
    _source.dispose();
    _taskId.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool isNew = widget.entry == null;
    return AlertDialog(
      title: Text(isNew ? tr('记一条') : tr('编辑记忆')),
      content: SizedBox(
        width: 460,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            TextField(
              controller: _title,
              decoration: InputDecoration(labelText: tr('标题')),
            ),
            const SizedBox(height: AppSpacing.sm),
            TextField(
              controller: _content,
              minLines: 3,
              maxLines: 6,
              decoration: InputDecoration(labelText: tr('内容')),
            ),
            const SizedBox(height: AppSpacing.sm),
            Row(
              children: <Widget>[
                Expanded(
                  child: TextField(
                    controller: _category,
                    decoration: InputDecoration(
                      labelText: tr('分类 (如 决定 / 分工 / 经验)'),
                    ),
                  ),
                ),
                const SizedBox(width: AppSpacing.sm),
                Expanded(
                  child: TextField(
                    controller: _source,
                    decoration: InputDecoration(labelText: tr('来源')),
                  ),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            Wrap(
              spacing: AppSpacing.sm,
              children: <Widget>[
                for (final (String value, String label) in <(String, String)>[
                  ('private', tr('私有 (只有我)')),
                  ('shared', tr('共享 (全队可读)')),
                  ('ephemeral', tr('临时 (单任务)')),
                ])
                  ChoiceChip(
                    label: Text(label),
                    selected: _layer == value,
                    onSelected: (_) => setState(() => _layer = value),
                  ),
              ],
            ),
            if (_layer == 'ephemeral') ...<Widget>[
              const SizedBox(height: AppSpacing.sm),
              TextField(
                controller: _taskId,
                decoration: InputDecoration(
                  labelText: tr('任务编号 task_id (临时层必填)'),
                  hintText: tr('如 T-123, 任务结束按它归档'),
                ),
              ),
            ],
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(tr('重要决定')),
              subtitle: Text(tr('agent 写的共享重要条目要你确认后全队才看得到')),
              value: _important,
              onChanged: (bool? value) =>
                  setState(() => _important = value ?? false),
            ),
          ],
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: () {
            if (_title.text.trim().isEmpty ||
                _content.text.trim().isEmpty) {
              return;
            }
            if (_layer == 'ephemeral' && _taskId.text.trim().isEmpty) {
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(content: Text(tr('临时层要填任务编号 task_id'))),
              );
              return;
            }
            Navigator.of(context).pop(<String, dynamic>{
              'title': _title.text.trim(),
              'content': _content.text.trim(),
              'category': _category.text.trim(),
              'source': _source.text.trim(),
              'layer': _layer,
              if (_layer == 'ephemeral') 'task_id': _taskId.text.trim(),
              if (isNew) 'important': _important,
            });
          },
          child: Text(tr('保存')),
        ),
      ],
    );
  }
}

/// 批量导入: 粘贴 Markdown (按 #/## 标题拆条) 整份导入, 同层同名
/// 幂等更新不重复。GitHub 记忆文件/MEMORY.md 直接粘进来即可。
class _MemoryImportDialog extends StatefulWidget {
  const _MemoryImportDialog();

  @override
  State<_MemoryImportDialog> createState() => _MemoryImportDialogState();
}

class _MemoryImportDialogState extends State<_MemoryImportDialog> {
  final TextEditingController _title = TextEditingController(text: tr('导入记忆'));
  final TextEditingController _markdown = TextEditingController();
  final TextEditingController _source = TextEditingController();
  String _layer = 'shared';

  @override
  void dispose() {
    _title.dispose();
    _markdown.dispose();
    _source.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(tr('批量导入记忆')),
      content: SizedBox(
        width: 560,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(tr('粘贴 Markdown, 按 #/## 标题拆成多条; ') +
                tr('同层同名只更新不重复。密钥不要放这里。')),
            const SizedBox(height: AppSpacing.sm),
            TextField(
              controller: _title,
              decoration: InputDecoration(labelText: tr('文档标题')),
            ),
            const SizedBox(height: AppSpacing.sm),
            TextField(
              controller: _source,
              decoration: InputDecoration(
                  labelText: tr('来源 (可选, 如 GitHub AI-Fleet-memories)')),
            ),
            const SizedBox(height: AppSpacing.sm),
            Wrap(
              spacing: AppSpacing.sm,
              children: <Widget>[
                for (final (String value, String label)
                    in <(String, String)>[
                  ('shared', tr('共享')),
                  ('private', tr('私有')),
                ])
                  ChoiceChip(
                    label: Text(label),
                    selected: _layer == value,
                    onSelected: (_) => setState(() => _layer = value),
                  ),
              ],
            ),
            const SizedBox(height: AppSpacing.sm),
            TextField(
              controller: _markdown,
              minLines: 8,
              maxLines: 14,
              decoration: InputDecoration(
                labelText: tr('Markdown 内容'),
                alignLabelWithHint: true,
              ),
            ),
          ],
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: () {
            if (_markdown.text.trim().isEmpty) return;
            Navigator.of(context).pop(<String, dynamic>{
              'markdown': _markdown.text,
              'title': _title.text.trim(),
              'source': _source.text.trim(),
              'layer': _layer,
            });
          },
          child: Text(tr('导入')),
        ),
      ],
    );
  }
}
