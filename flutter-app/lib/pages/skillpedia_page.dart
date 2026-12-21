import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../widgets/markdown_view.dart';
import '../core/l10n.dart';

/// Skillpedia 技能库, 内嵌在 Octopus 里 (主人 2026-12-12: 不是丝滑接入,
/// 是内嵌)。搜技能、看列表、点开看全文全在本页完成, 不跳网站;
/// 数据走 Hub 已有 GET /skills/status|search|{slug} (X-API-Key 自动带)。
class SkillpediaPage extends ConsumerStatefulWidget {
  const SkillpediaPage({super.key, this.visitGeneration = 0});

  /// 顶层导航 visit 代际 (壳层切回本页时 +1): 保活后切回靠
  /// didUpdateWidget 察觉代际变化静默重拉, 不转圈不丢 State。
  final int visitGeneration;

  @override
  ConsumerState<SkillpediaPage> createState() => _SkillpediaPageState();
}

class _SkillpediaPageState extends ConsumerState<SkillpediaPage> {
  final TextEditingController _queryController = TextEditingController();
  final TextEditingController _categoryController = TextEditingController();

  bool _loading = true;
  bool _searching = false;
  String? _error;
  SkillIndexStatus? _status;
  List<SkillEntry> _results = const <SkillEntry>[];
  int _total = 0;
  bool _searched = false;
  bool _refreshing = false;
  String? _refreshNote;

  /// 自动推荐勾选 (默认不勾选): 勾选后派单时平台自动搜 Skillpedia
  /// 把技能推荐给被指令的 agent, 危险技能带警告标注; 不勾选不推荐。
  bool _autoRecommend = false;
  bool _autoRecommendSaving = false;

  /// 搜索竞态: 只认最后一次请求的结果, 慢的旧请求回来不覆盖新结果。
  int _requestSeq = 0;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void didUpdateWidget(SkillpediaPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.visitGeneration != widget.visitGeneration) {
      unawaited(_load(silent: true));
    }
  }

  @override
  void dispose() {
    _queryController.dispose();
    _categoryController.dispose();
    super.dispose();
  }

  /// 先拿状态 (共几个技能 / 是不是旧清单), 再搜一页默认列表。
  /// 状态拉不到不挡搜索: 搜索响应里也带 index 状态, 以它兜底。
  Future<void> _load({bool silent = false}) async {
    final int seq = ++_requestSeq;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    SkillIndexStatus? status;
    try {
      status = await ref.read(apiClientProvider).getSkillpediaStatus();
    } catch (_) {
      status = null; // 下面搜索成功会补上状态; 都失败才报错。
    }
    if (!mounted || seq != _requestSeq) return;
    if (status != null) setState(() => _status = status);
    unawaited(_loadAutoRecommend());
    await _search(seq: seq, firstLoad: true, silent: silent);
    // 打开页面自动查新: 后台条件请求, 有新清单再悄悄刷新列表,
    // 不打断正在看的搜索结果。
    unawaited(_checkForUpdates());
  }

  Future<void> _loadAutoRecommend() async {
    try {
      final bool enabled =
          await ref.read(apiClientProvider).getAutoRecommend();
      if (mounted) setState(() => _autoRecommend = enabled);
    } catch (_) {
      // 拉不到就按默认不勾选显示, 不挡搜技能。
    }
  }

  Future<void> _setAutoRecommend(bool value) async {
    if (_autoRecommendSaving) return;
    setState(() {
      _autoRecommend = value;
      _autoRecommendSaving = true;
    });
    try {
      final bool saved =
          await ref.read(apiClientProvider).setAutoRecommend(value);
      if (mounted) setState(() => _autoRecommend = saved);
    } catch (_) {
      if (mounted) {
        setState(() => _autoRecommend = !value);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(tr('自动推荐设置没保存上, 请重试。'))),
        );
      }
    } finally {
      if (mounted) setState(() => _autoRecommendSaving = false);
    }
  }

  Future<void> _checkForUpdates() async {
    if (_refreshing) return;
    setState(() => _refreshing = true);
    try {
      final SkillIndexStatus status = await ref
          .read(apiClientProvider)
          .getSkillpediaStatus(check: true);
      if (!mounted) return;
      setState(() {
        _status = status;
        _refreshNote = status.stale
            ? tr('查新失败, 先用旧清单, 能正常搜和看。稍后点刷新再试。')
            : null;
      });
      if (status.updated) {
        await _search();
        if (mounted) setState(() => _status = status);
      }
    } catch (_) {
      if (!mounted) return;
      setState(() => _refreshNote = tr('查新失败, 先用旧清单, 能正常搜和看。'));
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Future<void> _manualRefresh() async {
    if (_refreshing) return;
    setState(() {
      _refreshing = true;
      _refreshNote = null;
    });
    try {
      final SkillIndexStatus status = await ref
          .read(apiClientProvider)
          .refreshSkillpedia();
      if (!mounted) return;
      setState(() {
        _status = status;
        _refreshNote = status.stale
            ? tr('刷新失败, 先用旧清单, 能正常搜和看。稍后再试。')
            : (status.updated ? tr('已更新到最新清单。') : tr('已经是最新清单。'));
      });
      await _search();
      if (mounted) setState(() => _status = status);
    } catch (_) {
      if (!mounted) return;
      setState(() => _refreshNote = tr('刷新失败, 先用旧清单, 能正常搜和看。'));
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Future<void> _search(
      {int? seq, bool firstLoad = false, bool silent = false}) async {
    final int mySeq = seq ?? ++_requestSeq;
    if (!firstLoad) {
      setState(() {
        _searching = true;
        _error = null;
      });
    }
    try {
      final SkillSearchResult result = await ref
          .read(apiClientProvider)
          .searchSkills(
            query: _queryController.text,
            category: _categoryController.text,
          );
      if (!mounted || mySeq != _requestSeq) return;
      setState(() {
        _results = result.results;
        _total = result.total;
        _status = result.index;
        _searched = true;
        _loading = false;
        _searching = false;
        _error = null;
      });
    } catch (e) {
      if (!mounted || mySeq != _requestSeq) return;
      setState(() {
        _loading = false;
        _searching = false;
        // 静默重拉失败保留旧结果 (含空结果成功态), 不进错误屏。
        if (!silent || !_searched) _error = skillpediaErrorText(e);
      });
    }
  }

  void _clear() {
    _queryController.clear();
    _categoryController.clear();
    unawaited(_search());
  }

  void _pickCategory(String category) {
    _categoryController.text = category;
    unawaited(_search());
  }

  void _openSkill(SkillEntry entry) {
    unawaited(
      Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (BuildContext context) => SkillDetailPage(entry: entry),
        ),
      ),
    );
  }

  List<String> get _knownCategories {
    final Set<String> seen = <String>{};
    for (final SkillEntry e in _results) {
      if (e.category.isNotEmpty) seen.add(e.category);
    }
    return seen.toList()..sort();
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
            title: 'Skillpedia',
            subtitle: tr('不用跳网站, 在 Octopus 里直接搜技能、看星标和风险、点开看全文、一键装到全舰队。'),
            actions: <Widget>[
              IconButton(
                tooltip: tr('刷新清单'),
                onPressed: _loading || _refreshing
                    ? null
                    : () => _manualRefresh(),
                icon: _refreshing
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.refresh),
              ),
            ],
          ),
          if (_status != null) ...<Widget>[
            const SizedBox(height: AppSpacing.xs),
            Text(
              skillpediaStatusText(_status!),
              style: theme.textTheme.bodySmall,
            ),
          ],
          const SizedBox(height: AppSpacing.xs),
          Text(skillStarsNotice, style: theme.textTheme.bodySmall),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
            value: _autoRecommend,
            onChanged: _autoRecommendSaving
                ? null
                : (bool? value) => _setAutoRecommend(value ?? false),
            title: Text(tr('自动推荐技能')),
            subtitle: Text(tr(
                '勾选后, 你在 Octopus 发指令时平台会自动搜索技能并推荐给被指令的 agent; 危险技能会带警告标注, 安装仍要你确认风险。不勾选则不自动推荐。')),
          ),
          if (_refreshNote != null) ...<Widget>[
            const SizedBox(height: AppSpacing.xs),
            Text(_refreshNote!, style: theme.textTheme.bodySmall),
          ],
          if (_status?.stale == true) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            _StaleBanner(
              text:
                  tr('现在看的是旧清单: 新的暂时拉不到, 内容可能不是最新。') +
                  tr('不影响搜和看, 稍后点右上角刷新再试。'),
            ),
          ],
          const SizedBox(height: AppSpacing.md),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Expanded(
                flex: 3,
                child: TextField(
                  controller: _queryController,
                  decoration: InputDecoration(
                    labelText: tr('关键词'),
                    hintText: tr('比如: 视频、期权、ffmpeg'),
                    prefixIcon: Icon(Icons.search),
                  ),
                  textInputAction: TextInputAction.search,
                  onSubmitted: (_) => _search(),
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _categoryController,
                  decoration: InputDecoration(
                    labelText: tr('分类 (不填 = 全部)'),
                    hintText: tr('比如: video'),
                  ),
                  textInputAction: TextInputAction.search,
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
                onPressed: _searching ? null : _clear,
                child: Text(tr('清空')),
              ),
            ],
          ),
          if (_knownCategories.isNotEmpty) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            Wrap(
              spacing: AppSpacing.sm,
              runSpacing: AppSpacing.xs,
              children: <Widget>[
                for (final String category in _knownCategories)
                  ActionChip(
                    label: Text(category),
                    onPressed: () => _pickCategory(category),
                  ),
              ],
            ),
          ],
          const SizedBox(height: AppSpacing.md),
          Expanded(child: _buildBody(theme)),
        ],
      ),
    );
  }

  Widget _buildBody(ThemeData theme) {
    if (_loading) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            CircularProgressIndicator(),
            SizedBox(height: AppSpacing.md),
            Text(tr('正在打开技能库, 第一次可能要等一会儿...')),
          ],
        ),
      );
    }
    if (_error != null && _results.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const Icon(Icons.cloud_off_outlined, size: 40),
            const SizedBox(height: AppSpacing.md),
            Text(_error!, textAlign: TextAlign.center),
            const SizedBox(height: AppSpacing.md),
            FilledButton(onPressed: () => _load(), child: Text(tr('重试'))),
          ],
        ),
      );
    }
    if (_searched && _results.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Icon(Icons.search_off_outlined, size: 40),
            SizedBox(height: AppSpacing.md),
            Text(tr('没找到这样的技能。换个关键词, 或把分类清空再搜。'), textAlign: TextAlign.center),
          ],
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (_error != null) ...<Widget>[
          Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
          Text(tr('下面显示的是上次搜到的结果。')),
          const SizedBox(height: AppSpacing.sm),
        ],
        Text(
          trf('找到 {0} 个技能, 下面显示 {1} 个, 点开看全文。', <Object?>[_total, _results.length]),
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: AppSpacing.sm),
        Expanded(
          child: ListView.builder(
            itemCount: _results.length,
            itemBuilder: (BuildContext context, int i) {
              final SkillEntry entry = _results[i];
              return Card(
                margin: const EdgeInsets.only(bottom: AppSpacing.sm),
                child: ListTile(
                  title: Text(
                    entry.displayName,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                  subtitle: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      if (entry.description.isNotEmpty)
                        Text(
                          entry.description,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                      const SizedBox(height: AppSpacing.xs),
                      Text(
                        <String>[
                          if (entry.category.isNotEmpty) entry.category,
                          entry.slug,
                          if (entry.tags.isNotEmpty)
                            entry.tags.take(4).join(' / '),
                        ].join(' · '),
                        style: theme.textTheme.bodySmall,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      const SizedBox(height: AppSpacing.xs),
                      Row(
                        children: <Widget>[
                          Icon(
                            Icons.star_outline,
                            size: 14,
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                          const SizedBox(width: 2),
                          Text(
                            skillStarsText(entry),
                            style: theme.textTheme.bodySmall,
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Icon(
                            entry.dangerous
                                ? Icons.warning_amber_outlined
                                : Icons.shield_outlined,
                            size: 14,
                            color: entry.dangerous
                                ? theme.colorScheme.error
                                : theme.colorScheme.onSurfaceVariant,
                          ),
                          const SizedBox(width: 2),
                          Text(
                            skillRiskText(entry),
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: entry.dangerous
                                  ? theme.colorScheme.error
                                  : null,
                              fontWeight:
                                  entry.dangerous ? FontWeight.w600 : null,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => _openSkill(entry),
                ),
              );
            },
          ),
        ),
      ],
    );
  }
}

/// 旧清单 / 旧全文的提醒条: 说清后果, 不说 stale 术语。
class _StaleBanner extends StatelessWidget {
  const _StaleBanner({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(AppSpacing.sm),
      decoration: BoxDecoration(
        color: AppColors.statusAmber.withValues(alpha: 0.15),
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(color: AppColors.statusAmber),
      ),
      child: Row(
        children: <Widget>[
          const Icon(Icons.history, color: AppColors.statusAmber),
          const SizedBox(width: AppSpacing.sm),
          Expanded(child: Text(text)),
        ],
      ),
    );
  }
}

/// 技能全文页 (程序内打开, 不跳网站): GET /skills/{slug}。
/// 全文只当资料显示, 不执行其中任何内容。
class SkillDetailPage extends ConsumerStatefulWidget {
  const SkillDetailPage({super.key, required this.entry});

  final SkillEntry entry;

  @override
  ConsumerState<SkillDetailPage> createState() => _SkillDetailPageState();
}

class _SkillDetailPageState extends ConsumerState<SkillDetailPage> {
  bool _loading = true;
  String? _error;
  SkillDetail? _detail;
  bool _installing = false;
  String? _installNote;
  int? _installedAgents;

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
      final SkillDetail detail = await ref
          .read(apiClientProvider)
          .getSkill(widget.entry.slug);
      if (!mounted) return;
      setState(() {
        _detail = detail;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = skillpediaErrorText(e);
      });
    }
  }

  /// 一键装到全舰队: 先弹确认 (星标口径 + 风险分级), 危险等级
  /// 必须勾选「我看过风险」才放行, 与 Hub 的 acknowledge_risk 对应;
  /// Hub 仍会 409 拦截未确认的危险技能, 界面不绕过。
  Future<void> _installToFleet() async {
    final SkillEntry entry = _detail?.skill ?? widget.entry;
    bool ack = false;
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext context) {
        return StatefulBuilder(
          builder: (BuildContext context, StateSetter setLocal) {
            return AlertDialog(
              title: Text(trf('装到全舰队: {0}', <Object?>[entry.displayName])),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text('${skillStarsText(entry)} · ${skillRiskText(entry)}'),
                  const SizedBox(height: AppSpacing.sm),
                  Text(skillStarsNotice),
                  const SizedBox(height: AppSpacing.sm),
                  Text(tr('装好后每个 agent 同步一次就能用 (一处配置全舰队生效)。')),
                  if (entry.dangerous) ...<Widget>[
                    const SizedBox(height: AppSpacing.sm),
                    Text(
                      tr('这是危险等级技能, 默认拦截。确认你看过全文和风险, 再勾选放行。'),
                      style: TextStyle(
                        color: Theme.of(context).colorScheme.error,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    CheckboxListTile(
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                      value: ack,
                      onChanged: (bool? v) =>
                          setLocal(() => ack = v ?? false),
                      title: Text(tr('我看过风险, 仍然安装')),
                    ),
                  ],
                ],
              ),
              actions: <Widget>[
                TextButton(
                  onPressed: () => Navigator.of(context).pop(false),
                  child: Text(tr('取消')),
                ),
                FilledButton(
                  onPressed: entry.dangerous && !ack
                      ? null
                      : () => Navigator.of(context).pop(true),
                  child: Text(tr('装到全舰队')),
                ),
              ],
            );
          },
        );
      },
    );
    if (confirmed != true || !mounted) return;
    setState(() {
      _installing = true;
      _installNote = null;
    });
    try {
      final List<SkillInstallRecord> installs = await ref
          .read(apiClientProvider)
          .installSkill(
            entry.slug,
            allAgents: true,
            acknowledgeRisk: entry.dangerous && ack,
          );
      if (!mounted) return;
      setState(() {
        _installedAgents = installs.length;
        _installNote = trf(
          '已装到 {0} 个 agent, 他们同步一次就能用。',
          <Object?>[installs.length],
        );
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _installNote = skillpediaErrorText(e));
    } finally {
      if (mounted) setState(() => _installing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final SkillDetail? detail = _detail;
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(
            pageTitle: widget.entry.displayName,
            leading: IconButton(
              tooltip: tr('返回'),
              icon: const Icon(Icons.arrow_back, size: 18),
              onPressed: () => Navigator.of(context).maybePop(),
            ),
          ),
          Expanded(
            child: _loading
                ? Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        CircularProgressIndicator(),
                        SizedBox(height: AppSpacing.md),
                        Text(tr('正在打开这个技能的全文...')),
                      ],
                    ),
                  )
                : _error != null
                ? Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        const Icon(Icons.cloud_off_outlined, size: 40),
                        const SizedBox(height: AppSpacing.md),
                        Text(_error!, textAlign: TextAlign.center),
                        const SizedBox(height: AppSpacing.md),
                        FilledButton(
                          onPressed: () => _load(),
                          child: Text(tr('重试')),
                        ),
                      ],
                    ),
                  )
                : SingleChildScrollView(
                    padding: const EdgeInsets.all(AppSpacing.md),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          <String>[
                            if (widget.entry.category.isNotEmpty)
                              widget.entry.category,
                            widget.entry.slug,
                          ].join(' · '),
                          style: theme.textTheme.bodySmall,
                        ),
                        if (detail?.stale == true ||
                            detail?.index.stale == true) ...<Widget>[
                          const SizedBox(height: AppSpacing.sm),
                          _StaleBanner(
                            text:
                                tr('现在看的是上次存好的旧版本: 新的暂时拉不到, ') +
                                tr('内容可能不是最新。稍后回来再打开一次。'),
                          ),
                        ],
                        if (detail != null &&
                            detail.notice.isNotEmpty) ...<Widget>[
                          const SizedBox(height: AppSpacing.sm),
                          Text(detail.notice, style: theme.textTheme.bodySmall),
                        ],
                        const SizedBox(height: AppSpacing.sm),
                        Text(
                          '${skillStarsText(detail?.skill ?? widget.entry)} · '
                          '${skillRiskText(detail?.skill ?? widget.entry)}',
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: (detail?.skill ?? widget.entry).dangerous
                                ? theme.colorScheme.error
                                : null,
                            fontWeight:
                                (detail?.skill ?? widget.entry).dangerous
                                    ? FontWeight.w600
                                    : null,
                          ),
                        ),
                        const SizedBox(height: AppSpacing.xs),
                        Text(skillStarsNotice,
                            style: theme.textTheme.bodySmall),
                        const SizedBox(height: AppSpacing.sm),
                        Row(
                          children: <Widget>[
                            FilledButton.icon(
                              onPressed:
                                  _installing ? null : _installToFleet,
                              icon: _installing
                                  ? const SizedBox(
                                      width: 16,
                                      height: 16,
                                      child: CircularProgressIndicator(
                                          strokeWidth: 2),
                                    )
                                  : const Icon(Icons.download_outlined),
                              label: Text(_installedAgents == null
                                  ? tr('一键装到全舰队')
                                  : tr('已装, 再装一次更新')),
                            ),
                            if (_installNote != null) ...<Widget>[
                              const SizedBox(width: AppSpacing.sm),
                              Expanded(child: Text(_installNote!)),
                            ],
                          ],
                        ),
                        const SizedBox(height: AppSpacing.md),
                        if (detail == null || detail.content.trim().isEmpty)
                          Text(tr('这个技能暂时没有全文内容, 回列表看别的技能。'))
                        else
                          MarkdownView(markdown: detail.content),
                      ],
                    ),
                  ),
          ),
        ],
      ),
    );
  }
}
