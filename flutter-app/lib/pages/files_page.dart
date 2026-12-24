import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import 'agents_page.dart' show uploadMimeFor;
import '../core/l10n.dart';
import '../core/app_log.dart';

/// 共享文件库页: 本租户的文件列表 / 上传 / 下载 / 删除。
/// 程序端用租户 key, agent 用 agent key, 同一个库; 上限以 Hub
/// GET /files 返回为准 (单文件 25 MiB / 租户 500 MiB / 1000 个 /
/// 类型白名单), 超限时 Hub 返回中文原因, 这里原样提示。
class FilesPage extends ConsumerStatefulWidget {
  const FilesPage({super.key, this.visitGeneration = 0});

  /// 顶层导航 visit 代际 (壳层切回本页时 +1): 保活后切回靠
  /// didUpdateWidget 察觉代际变化静默重拉, 不转圈不丢 State。
  final int visitGeneration;

  @override
  ConsumerState<FilesPage> createState() => _FilesPageState();
}

class _FilesPageState extends ConsumerState<FilesPage> {
  SharedFilesSnapshot? _snapshot;
  bool _loading = true;
  String? _error;
  bool _uploading = false;
  int _loadSeq = 0;
  bool _hasLoaded = false;
  final Set<String> _busyIds = <String>{};

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(FilesPage oldWidget) {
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
      final SharedFilesSnapshot snapshot =
          await ref.read(apiClientProvider).listSharedFiles();
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _snapshot = snapshot;
        _loading = false;
        _error = null;
        _hasLoaded = true;
      });
    } on ApiException catch (e) {
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        // 静默重拉失败保留旧列表, 不进错误屏。
        if (!silent || !_hasLoaded) {
          _error = e.statusCode == 404
              ? tr('当前 Hub 还没有共享文件库, 升级 Hub 后再试')
              : e.message;
        }
      });
    } catch (_swE, _swSt) { logSwallowed('files_page.dart', _swE, _swSt);
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        if (!silent || !_hasLoaded) _error = tr('加载文件列表失败, 请重试');
      });
    }
  }

  void _snack(String text) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _upload() async {
    if (_uploading) return;
    final FilePickerResult? picked;
    try {
      picked = await FilePicker.platform
          .pickFiles(allowMultiple: false, withData: true);
    } catch (_swE, _swSt) { logSwallowed('files_page.dart', _swE, _swSt);
      if (mounted) _snack(tr('上传失败: 无法打开文件选择'));
      return;
    }
    if (picked == null || picked.files.isEmpty || !mounted) return;
    final PlatformFile file = picked.files.single;
    final SharedFilesSnapshot? snapshot = _snapshot;
    if (snapshot != null && file.size > snapshot.maxFileBytes) {
      _snack(trf('文件太大: 单个文件最多 {0}, ', <Object?>[formatFileSize(snapshot.maxFileBytes)]) +
          trf('这个文件有 {0}', <Object?>[formatFileSize(file.size)]));
      return;
    }
    final Uint8List? bytes = file.bytes;
    if (bytes == null) {
      _snack(tr('上传失败: 无法读取文件内容'));
      return;
    }
    setState(() => _uploading = true);
    try {
      final SharedFile saved = await ref.read(apiClientProvider).uploadSharedFile(
            name: file.name,
            bytes: bytes,
            contentType: uploadMimeFor(file.name),
          );
      if (!mounted) return;
      _snack(trf('已上传 {0} ({1})', <Object?>[saved.name, formatFileSize(saved.size)]));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('上传失败: {0}', <Object?>[e.message]));
    } catch (_swE, _swSt) { logSwallowed('files_page.dart', _swE, _swSt);
      if (mounted) _snack(tr('上传失败, 请重试'));
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  Future<void> _download(SharedFile file) async {
    if (_busyIds.contains(file.fileId)) return;
    setState(() => _busyIds.add(file.fileId));
    try {
      final Uint8List bytes =
          await ref.read(apiClientProvider).downloadSharedFile(file.fileId);
      if (file.sha256.isNotEmpty &&
          sha256.convert(bytes).toString() != file.sha256) {
        if (mounted) _snack(tr('下载失败: 文件校验不通过, 请重试'));
        return;
      }
      final String? path = await FilePicker.platform.saveFile(
        dialogTitle: tr('保存文件'),
        fileName: file.name,
      );
      if (path == null || !mounted) return;
      await File(path).writeAsBytes(bytes, flush: true);
      if (mounted) _snack(trf('已保存到 {0}', <Object?>[path]));
    } on ApiException catch (e) {
      if (mounted) _snack(trf('下载失败: {0}', <Object?>[e.message]));
    } catch (_swE, _swSt) { logSwallowed('files_page.dart', _swE, _swSt);
      if (mounted) _snack(tr('下载失败, 请重试'));
    } finally {
      if (mounted) setState(() => _busyIds.remove(file.fileId));
    }
  }

  Future<void> _delete(SharedFile file) async {
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (BuildContext ctx) => AlertDialog(
        title: Text(tr('删除文件')),
        content: Text(trf('确定删除「{0}」吗? 删掉后 agent 也下载不到了。', <Object?>[file.name])),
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
    setState(() => _busyIds.add(file.fileId));
    try {
      await ref.read(apiClientProvider).deleteSharedFile(file.fileId);
      if (!mounted) return;
      _snack(trf('已删除 {0}', <Object?>[file.name]));
      await _load();
    } on ApiException catch (e) {
      if (mounted) _snack(trf('删除失败: {0}', <Object?>[e.message]));
    } catch (_swE, _swSt) { logSwallowed('files_page.dart', _swE, _swSt);
      if (mounted) _snack(tr('删除失败, 请重试'));
    } finally {
      if (mounted) setState(() => _busyIds.remove(file.fileId));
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
              title: tr('文件'),
              subtitle: tr('共享文件库: 你和所有 agent 共用, 上传后 agent 能直接下载。'),
              actions: <Widget>[
                IconButton(
                  tooltip: tr('刷新'),
                  onPressed: _loading ? null : () => _load(),
                  icon: const Icon(Icons.refresh),
                ),
                FilledButton.icon(
                  onPressed: _uploading ? null : _upload,
                  icon: _uploading
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.upload_file_outlined),
                  label: Text(_uploading ? tr('上传中') : tr('上传文件')),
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
    if (_loading && _snapshot == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _snapshot == null) {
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
    final SharedFilesSnapshot snapshot = _snapshot ?? const SharedFilesSnapshot();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        _buildLimitsPanel(theme, snapshot),
        const SizedBox(height: AppSpacing.md),
        Expanded(
          child: snapshot.files.isEmpty
              ? EmptyState(
                  icon: Icons.folder_outlined,
                  title: tr('还没有文件'),
                  hint: tr('点右上角上传文件, agent 也能往这里放文件'),
                )
              : ListView.separated(
                  itemCount: snapshot.files.length,
                  separatorBuilder: (_, __) =>
                      const SizedBox(height: AppSpacing.sm),
                  itemBuilder: (BuildContext context, int index) =>
                      _buildFileRow(theme, snapshot.files[index]),
                ),
        ),
      ],
    );
  }

  Widget _buildLimitsPanel(ThemeData theme, SharedFilesSnapshot snapshot) {
    final double ratio = snapshot.maxTenantBytes <= 0
        ? 0
        : (snapshot.totalBytes / snapshot.maxTenantBytes).clamp(0.0, 1.0);
    return GlassPanel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(Icons.folder_shared_outlined,
                  color: AppColors.accentCyan),
              const SizedBox(width: AppSpacing.sm),
              Expanded(
                child: Text(
                  trf('已用 {0} / ', <Object?>[formatFileSize(snapshot.totalBytes)]) +
                  '${formatFileSize(snapshot.maxTenantBytes)} · ' +
                  trf('{0} / {1} 个文件', <Object?>[snapshot.fileCount, snapshot.maxTenantFiles]),
                  style: theme.textTheme.titleSmall,
                ),
              ),
            ],
          ),
          const SizedBox(height: AppSpacing.sm),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: ratio,
              minHeight: 6,
              backgroundColor: AppColors.accent.withValues(alpha: 0.16),
              valueColor:
                  const AlwaysStoppedAnimation<Color>(AppColors.accent),
            ),
          ),
          const SizedBox(height: AppSpacing.sm),
          Text(
            trf('单个文件最多 {0}; ', <Object?>[formatFileSize(snapshot.maxFileBytes)]) +
            tr('只允许文档、图片、文本、代码、压缩包、音频和视频, ') +
            tr('可执行文件和安装包不能上传。'),
            style: theme.textTheme.labelMedium,
          ),
        ],
      ),
    );
  }

  Widget _buildFileRow(ThemeData theme, SharedFile file) {
    final bool busy = _busyIds.contains(file.fileId);
    return GlassPanel(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.md,
        vertical: AppSpacing.sm,
      ),
      child: Row(
        children: <Widget>[
          Icon(_iconFor(file.name), color: AppColors.brandPurple),
          const SizedBox(width: AppSpacing.md),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  file.name,
                  style: theme.textTheme.titleSmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 2),
                Text(
                  trf('{0} · {1} 上传', <Object?>[formatFileSize(file.size), file.uploaderLabel]) +
                  '${file.createdAt == null ? '' : ' · ${_formatTime(file.createdAt!)}'}',
                  style: theme.textTheme.labelMedium,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
          ),
          IconButton(
            tooltip: tr('下载'),
            onPressed: busy ? null : () => _download(file),
            icon: busy
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.download_outlined),
          ),
          IconButton(
            tooltip: tr('删除'),
            onPressed: busy ? null : () => _delete(file),
            icon: const Icon(Icons.delete_outline),
          ),
        ],
      ),
    );
  }

  static IconData _iconFor(String name) {
    final int dot = name.lastIndexOf('.');
    final String ext =
        dot < 0 ? '' : name.substring(dot + 1).toLowerCase();
    return switch (ext) {
      'png' || 'jpg' || 'jpeg' || 'gif' || 'webp' || 'svg' || 'bmp' =>
        Icons.image_outlined,
      'mp3' || 'wav' || 'ogg' || 'm4a' || 'flac' => Icons.audio_file_outlined,
      'mp4' || 'mov' || 'webm' || 'mkv' => Icons.video_file_outlined,
      'zip' || 'tar' || 'gz' || 'tgz' || 'bz2' || 'xz' || '7z' || 'rar' =>
        Icons.folder_zip_outlined,
      'pdf' => Icons.picture_as_pdf_outlined,
      'csv' || 'xls' || 'xlsx' => Icons.table_chart_outlined,
      'py' || 'js' || 'ts' || 'dart' || 'html' || 'css' || 'sh' || 'json' =>
        Icons.code_outlined,
      _ => Icons.description_outlined,
    };
  }

  static String _formatTime(DateTime time) {
    final DateTime local = time.toLocal();
    String two(int value) => value.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} '
        '${two(local.hour)}:${two(local.minute)}';
  }
}
