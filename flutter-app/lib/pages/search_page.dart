import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import 'files_page.dart';
import 'group_chat_pane.dart';
import 'task_detail_page.dart';
import '../core/l10n.dart';

/// 全局搜索: 一个搜索框搜任务 (标题+正文)、任务消息、群聊消息、
/// 共享文件 (按文件名), 结果按类型分组, 点一条进对应详情
/// (任务详情 / 群聊 / 文件页)。
/// 数据走 Hub GET /search (X-API-Key 自动带), 隔离在 Hub 侧做。
class SearchPage extends ConsumerStatefulWidget {
  const SearchPage({super.key});

  @override
  ConsumerState<SearchPage> createState() => _SearchPageState();
}

class _SearchPageState extends ConsumerState<SearchPage> {
  final TextEditingController _queryController = TextEditingController();

  bool _searching = false;
  bool _searched = false;
  String? _error;
  GlobalSearchResult? _result;
  Timer? _debounce;

  /// 搜索竞态: 只认最后一次请求的结果, 慢的旧请求回来不覆盖新结果。
  int _requestSeq = 0;

  @override
  void dispose() {
    _debounce?.cancel();
    _queryController.dispose();
    super.dispose();
  }

  void _onQueryChanged(String value) {
    _debounce?.cancel();
    if (value.trim().isEmpty) {
      _requestSeq++;
      setState(() {
        _searching = false;
        _searched = false;
        _error = null;
        _result = null;
      });
      return;
    }
    _debounce = Timer(const Duration(milliseconds: 300), () => _search());
  }

  Future<void> _search() async {
    final String query = _queryController.text.trim();
    if (query.isEmpty) return;
    final int seq = ++_requestSeq;
    setState(() {
      _searching = true;
      _error = null;
    });
    try {
      final GlobalSearchResult result =
          await ref.read(apiClientProvider).globalSearch(query: query);
      if (!mounted || seq != _requestSeq) return;
      setState(() {
        _result = result;
        _searched = true;
        _searching = false;
      });
    } catch (e) {
      if (!mounted || seq != _requestSeq) return;
      setState(() {
        _error = globalSearchErrorText(e);
        _searched = true;
        _searching = false;
      });
    }
  }

  void _clear() {
    _debounce?.cancel();
    _requestSeq++;
    _queryController.clear();
    setState(() {
      _searching = false;
      _searched = false;
      _error = null;
      _result = null;
    });
  }

  void _openHit(SearchHit hit) {
    if ((hit.type == 'task' || hit.type == 'task_message') &&
        hit.taskId.isNotEmpty) {
      unawaited(Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => TaskDetailPage(taskId: hit.taskId),
        ),
      ));
    } else if (hit.type == 'group_message' && hit.chatId.isNotEmpty) {
      unawaited(Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) =>
              GroupChatDetailPage(chatId: hit.chatId, title: hit.title),
        ),
      ));
    } else if (hit.type == 'file' && hit.fileId.isNotEmpty) {
      // 文件页是共享文件库列表 (按时间倒序), 命中文件在列表里可下载/删除。
      unawaited(Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => const Scaffold(body: SafeArea(child: FilesPage())),
        ),
      ));
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return Padding(
      padding: PageHeader.pagePadding,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          PageHeader(
            title: tr('搜索'),
            subtitle: tr('一个框搜全部: 任务、任务消息、群聊消息、文件, 点结果进详情。'),
          ),
          const SizedBox(height: AppSpacing.md),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Expanded(
                child: TextField(
                  key: const Key('global-search-input'),
                  controller: _queryController,
                  autofocus: true,
                  decoration: InputDecoration(
                    labelText: tr('关键词'),
                    hintText: tr('比如: 报表、华东区、方案'),
                    prefixIcon: Icon(Icons.search),
                  ),
                  textInputAction: TextInputAction.search,
                  onChanged: _onQueryChanged,
                  onSubmitted: (_) => _search(),
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              FilledButton(
                onPressed: _searching ? null : () => _search(),
                child: _searching
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Text(tr('搜索')),
              ),
              const SizedBox(width: AppSpacing.sm),
              TextButton(
                onPressed: _clear,
                child: Text(tr('清空')),
              ),
            ],
          ),
          const SizedBox(height: AppSpacing.md),
          Expanded(child: _buildBody(theme)),
        ],
      ),
    );
  }

  Widget _buildBody(ThemeData theme) {
    if (_searching && _result == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && (_result == null || _result!.isEmpty)) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const Icon(Icons.cloud_off_outlined, size: 40),
            const SizedBox(height: AppSpacing.md),
            Text(_error!, textAlign: TextAlign.center),
            const SizedBox(height: AppSpacing.md),
            FilledButton(onPressed: () => _search(), child: Text(tr('重试'))),
          ],
        ),
      );
    }
    if (!_searched) {
      return Center(
        child: Text(
          tr('输入关键词开始搜, 任务标题、正文和消息内容都能搜到。'),
          style: theme.textTheme.bodyMedium,
          textAlign: TextAlign.center,
        ),
      );
    }
    final GlobalSearchResult result = _result!;
    if (result.isEmpty) {
      return Center(
        child: Text(
          trf('没有搜到「{0}」。换个关键词试试。', <Object?>[result.query]),
          style: theme.textTheme.bodyMedium,
          textAlign: TextAlign.center,
        ),
      );
    }
    return ListView(
      children: <Widget>[
        if (_error != null) ...<Widget>[
          Text(_error!, style: theme.textTheme.bodySmall),
          const SizedBox(height: AppSpacing.sm),
        ],
        for (final MapEntry<String, List<SearchHit>> group
            in result.grouped) ...<Widget>[
          Padding(
            padding: const EdgeInsets.only(
              top: AppSpacing.md,
              bottom: AppSpacing.xs,
            ),
            child: Row(
              children: <Widget>[
                Icon(_iconFor(group.key), size: 18),
                const SizedBox(width: AppSpacing.xs),
                Text(
                  '${searchTypeLabel(group.key)} (${group.value.length})',
                  style: theme.textTheme.titleSmall,
                ),
                if (result.hasMore[group.key] == true) ...<Widget>[
                  const SizedBox(width: AppSpacing.sm),
                  Text(
                    tr('还有更多, 把关键词写细一点'),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ],
            ),
          ),
          for (final SearchHit hit in group.value)
            Card(
              child: ListTile(
                key: Key('search-hit-${hit.type}-${hit.id}'),
                title: Text(
                  hit.displayTitle,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                subtitle: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    if (hit.snippet.isNotEmpty)
                      Text(
                        hit.snippet,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                    Text(
                      _metaLine(hit),
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => _openHit(hit),
              ),
            ),
        ],
      ],
    );
  }

  IconData _iconFor(String type) {
    switch (type) {
      case 'task':
        return Icons.checklist_outlined;
      case 'task_message':
        return Icons.chat_bubble_outline;
      case 'group_message':
        return Icons.groups_outlined;
      case 'file':
        return Icons.insert_drive_file_outlined;
      default:
        return Icons.search;
    }
  }

  String _metaLine(SearchHit hit) {
    final List<String> parts = <String>[];
    if (hit.senderAgentId.isNotEmpty) parts.add(hit.senderAgentId);
    if (hit.status.isNotEmpty) parts.add(hit.status);
    final DateTime? at = hit.createdAt?.toLocal();
    if (at != null) {
      String two(int v) => v.toString().padLeft(2, '0');
      parts.add(trf('{0}月{1}日 {2}:{3}', <Object?>[at.month, at.day, two(at.hour), two(at.minute)]));
    }
    return parts.join(' · ');
  }
}

/// 从搜索结果点进群聊的详情页: 拉群信息和成员后嵌现有的群会话面板,
/// 与 Agents 页打开群聊是同一块面板, 不另做一套。
class GroupChatDetailPage extends ConsumerStatefulWidget {
  const GroupChatDetailPage({super.key, required this.chatId, this.title = ''});

  final String chatId;
  final String title;

  @override
  ConsumerState<GroupChatDetailPage> createState() =>
      _GroupChatDetailPageState();
}

class _GroupChatDetailPageState extends ConsumerState<GroupChatDetailPage> {
  GroupChat? _chat;
  List<Agent> _agents = const <Agent>[];
  String? _error;
  bool _loading = true;
  int _refreshTick = 0;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final ApiClient api = ref.read(apiClientProvider);
      final GroupChat chat = await api.getGroupChat(widget.chatId);
      List<Agent> agents = const <Agent>[];
      try {
        agents = await api.listAgents();
      } catch (_) {
        // 成员名单拉不到不挡看群聊: 面板用群成员信息兜底显示。
        agents = const <Agent>[];
      }
      if (!mounted) return;
      setState(() {
        _chat = chat;
        _agents = agents;
        _loading = false;
        _refreshTick++;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = globalSearchErrorText(e);
        _loading = false;
      });
    }
  }

  String? _vendorFor(String agentId) {
    for (final Agent a in _agents) {
      if (a.agentId == agentId && a.product.isNotEmpty) return a.product;
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final GroupChat? chat = _chat;
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(
            pageTitle: chat?.name.isNotEmpty == true
                ? chat!.name
                : (widget.title.isEmpty ? tr('群聊') : widget.title),
            leading: IconButton(
              tooltip: tr('返回'),
              icon: const Icon(Icons.arrow_back, size: 18),
              onPressed: () => Navigator.of(context).maybePop(),
            ),
          ),
          Expanded(
            // 刷新 (改名/成员变化) 时保留面板不闪加载, 输入不丢。
            child: _loading && chat == null
                ? const Center(child: CircularProgressIndicator())
                : chat == null
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: <Widget>[
                            Text(_error ?? tr('这个群聊打不开了。')),
                            const SizedBox(height: AppSpacing.md),
                            FilledButton(
                              onPressed: () => _load(),
                              child: Text(tr('重试')),
                            ),
                          ],
                        ),
                      )
                    : Padding(
                        padding: const EdgeInsets.all(AppSpacing.lg),
                        child: GlassPanel(
                          padding: EdgeInsets.zero,
                          child: GroupChatPane(
                            key: ValueKey<String>(chat.chatId),
                            chat: chat,
                            agents: _agents,
                            vendorFor: _vendorFor,
                            refreshTick: _refreshTick,
                            fallbackPolling: false,
                            onChanged: () => unawaited(_load()),
                            onDeleted: () => Navigator.of(context).maybePop(),
                          ),
                        ),
                      ),
          ),
        ],
      ),
    );
  }
}
