import 'dart:async';
import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/event_stream_fallback.dart';
import '../core/models.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../widgets/chat_bubble_row.dart';
import 'agents_page.dart' show kSeedAgentIds;
import 'audit_page.dart';
import '../core/l10n.dart';

class TaskDetailPage extends ConsumerStatefulWidget {
  const TaskDetailPage({super.key, required this.taskId});

  final String taskId;

  @override
  ConsumerState<TaskDetailPage> createState() => _TaskDetailPageState();
}

class _TaskDetailPageState extends ConsumerState<TaskDetailPage> {
  TaskItem? _task;
  String? _taskError;
  bool _loadingTask = true;
  List<TaskMessage> _messages = [];
  TaskTimeline? _timeline;
  String? _messagesError;
  List<ArtifactMeta> _artifacts = [];
  String? _artifactsError;
  final _messageController = TextEditingController();
  bool _sending = false;

  // 实时推送: 收到本任务的事件即刷新; 30s 轮询只在 SSE 断开超过
  // AppConfig.eventStreamFallbackAfter 未恢复时才启用 (回退)。
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _refreshDebounce;
  bool _streamLive = false;
  bool _fallbackPolling = false;
  late final EventStreamFallback _fallback = EventStreamFallback(
    onPoll: () {
      _loadTaskDetail(showSpinner: false);
      _loadMessages();
      _loadTimeline();
      _loadArtifacts();
    },
    onPollingChanged: (bool polling) {
      if (mounted) setState(() => _fallbackPolling = polling);
    },
  );

  @override
  void initState() {
    super.initState();
    _loadTaskDetail(showSpinner: true);
    _loadMessages();
    _loadTimeline();
    _loadArtifacts();
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallback.dispose();
    unawaited(_eventSubscription?.cancel());
    unawaited(_statusSubscription?.cancel());
    unawaited(_eventStream?.dispose());
    _messageController.dispose();
    super.dispose();
  }

  void _startEventStream() {
    final EventStream stream = EventStream(
      authStore: ref.read(authStoreProvider),
    );
    _eventStream = stream;
    _eventSubscription = stream.events.listen((HubEvent event) {
      // 本连接已按 tasks=<本任务> 过滤, 任何事件 (含 resync) 都说明
      // 本任务有新动态: 防抖后全量刷新一次, 不逐条拼增量。
      _scheduleRefresh();
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      setState(() {
        _streamLive = status == EventStreamStatus.connected;
      });
      _fallback.onStatus(status);
    });
    // PR #51 P2-4: initState 里 REST 快照先于建流, 两者之间变化的事件
    // 原先会丢。以 since=0 建立续传游标: Hub 先登记订阅再回放本任务的
    // 全部事件 (超 500 条发 resync), 回放触发一次防抖刷新, 覆盖快照之后、
    // 订阅生效之前的空窗。
    stream.connect(tasks: <String>[widget.taskId], since: 0);
  }

  void _scheduleRefresh() {
    ref.read(apiClientProvider).invalidateGetCache();
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _loadTaskDetail(showSpinner: false);
      _loadMessages();
      _loadTimeline();
      _loadArtifacts();
    });
  }

  Future<void> _loadTaskDetail({required bool showSpinner}) async {
    if (showSpinner) {
      setState(() {
        _loadingTask = true;
        _taskError = null;
      });
    }
    try {
      final apiClient = ref.read(apiClientProvider);
      final task = await apiClient.getTask(widget.taskId);
      if (!mounted) return;
      setState(() {
        _task = task;
        _loadingTask = false;
        _taskError = null;
      });
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('加载任务详情失败, 请重试');
      setState(() {
        _loadingTask = false;
        _taskError = message;
      });
    }
  }

  Future<void> _loadMessages() async {
    try {
      final apiClient = ref.read(apiClientProvider);
      final messages = await apiClient.listTaskMessages(widget.taskId);
      messages.sort(
        (a, b) => (a.createdAt ?? DateTime.fromMillisecondsSinceEpoch(0))
            .compareTo(b.createdAt ?? DateTime.fromMillisecondsSinceEpoch(0)),
      );
      if (!mounted) return;
      setState(() {
        _messages = messages;
        _messagesError = null;
      });
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('加载消息失败, 请重试');
      setState(() => _messagesError = message);
    }
  }

  Future<void> _loadTimeline() async {
    try {
      final apiClient = ref.read(apiClientProvider);
      final timeline = await apiClient.getTaskTimeline(widget.taskId);
      if (!mounted) return;
      setState(() => _timeline = timeline);
    } catch (_) {
      // 时间线是辅助区: 拉不到不挡任务详情本身。
    }
  }

  Future<void> _loadArtifacts() async {
    try {
      final apiClient = ref.read(apiClientProvider);
      final artifacts = await apiClient.listTaskArtifacts(widget.taskId);
      if (!mounted) return;
      setState(() {
        _artifacts = artifacts;
        _artifactsError = null;
      });
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('加载产出物失败, 请重试');
      setState(() => _artifactsError = message);
    }
  }

  Future<void> _sendMessage() async {
    final text = _messageController.text.trim();
    if (text.isEmpty || _task == null) return;
    setState(() => _sending = true);
    try {
      final apiClient = ref.read(apiClientProvider);
      await apiClient.sendTaskMessage(widget.taskId, {
        'sender_agent_id': 'console',
        'recipient_agent_id': _task!.agentId,
        'event_type': 'task.message',
        'payload': {'text': text},
      });
      _messageController.clear();
      await _loadMessages();
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('发送消息失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  Future<List<Map<String, dynamic>>> _loadAgents() async {
    final apiClient = ref.read(apiClientProvider);
    final rawList = await apiClient.getList('/agents');
    return rawList
        .map((e) => Map<String, dynamic>.from(e as Map))
        .where((m) =>
            (m['status'] as String?)?.toLowerCase() == 'active' &&
            !kSeedAgentIds.contains(m['agent_id']?.toString()))
        .toList();
  }

  Future<void> _openRelayDialog() async {
    List<Map<String, dynamic>> agents;
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: CircularProgressIndicator()),
    );
    try {
      agents = await _loadAgents();
    } catch (e) {
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      final message = e is ApiException ? e.message : tr('加载 Agent 列表失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      return;
    }
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pop();
    if (agents.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(tr('暂无可用 Agent, 无法转交'))),
      );
      return;
    }
    final result = await showDialog<_RelayFormResult>(
      context: context,
      builder: (_) => _RelayDialog(agents: agents),
    );
    if (result == null) return;
    if (!mounted) return;
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: CircularProgressIndicator()),
    );
    try {
      final apiClient = ref.read(apiClientProvider);
      final body = <String, dynamic>{'agent_id': result.agentId};
      if (result.title != null && result.title!.isNotEmpty) {
        body['title'] = result.title;
      }
      await apiClient.relayTask(widget.taskId, body);
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      final message = e is ApiException ? e.message : tr('转交任务失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    }
  }

  Future<void> _openCancelDialog() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (_) => AlertDialog(
        title: Text(tr('取消任务')),
        content: Text(tr('确定要取消这个任务吗?')),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(tr('不取消')),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(tr('确定取消')),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      final apiClient = ref.read(apiClientProvider);
      await apiClient.setTaskStatus(widget.taskId, {
        'status': 'cancelled',
        'reason': tr('控制台取消'),
      });
      await _loadTaskDetail(showSpinner: false);
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('取消任务失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    }
  }

  String _extensionForContentType(String contentType) {
    switch (contentType) {
      case 'text/plain':
        return '.txt';
      case 'application/json':
        return '.json';
      case 'text/markdown':
        return '.md';
      case 'text/csv':
        return '.csv';
      default:
        return '';
    }
  }

  Future<void> _saveArtifactToFile(String artifactId, String contentType, String data) async {
    try {
      final bytes = base64Decode(data);
      final fileName = '$artifactId${_extensionForContentType(contentType)}';
      final path = await FilePicker.platform.saveFile(
        dialogTitle: tr('保存产出物'),
        fileName: fileName,
        bytes: bytes,
      );
      if (!mounted) return;
      if (path != null && path.isNotEmpty) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(trf('已保存到 {0}', <Object?>[path]))),
        );
      }
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('保存产出物失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    }
  }

  Future<void> _openArtifact(ArtifactMeta artifact) async {
    try {
      final apiClient = ref.read(apiClientProvider);
      final raw =
          await apiClient.readTaskArtifact(widget.taskId, artifact.artifactId);
      if (!mounted) return;
      final contentType =
          (raw['content_type'] as String?) ?? artifact.contentType;
      final status = (raw['status'] as String?) ?? artifact.status;
      final data = raw['data'] as String?;
      final sha256 = raw['sha256'] as String?;
      final canSave = status == 'COMPLETED' && data != null;
      if (status == 'COMPLETED' &&
          contentType.startsWith('text/') &&
          data != null) {
        final text = utf8.decode(base64Decode(data));
        await showDialog<void>(
          context: context,
          builder: (_) => AlertDialog(
            title: Text(trf('产出物内容: {0}', <Object?>[artifact.artifactId])),
            content: SizedBox(
              width: 480,
              child: SingleChildScrollView(child: SelectableText(text)),
            ),
            actions: [
              if (canSave)
                TextButton(
                  onPressed: () =>
                      _saveArtifactToFile(artifact.artifactId, contentType, data),
                  child: Text(tr('保存到文件')),
                ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: Text(tr('关闭')),
              ),
            ],
          ),
        );
      } else {
        await showDialog<void>(
          context: context,
          builder: (_) => AlertDialog(
            title: Text(trf('产出物信息: {0}', <Object?>[artifact.artifactId])),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(trf('内容类型: {0}', <Object?>[contentType])),
                Text(trf('大小: {0}/{1}', <Object?>[artifact.receivedSize, artifact.totalSize])),
                Text(trf('SHA256: {0}', <Object?>[sha256 ?? tr('未知')])),
              ],
            ),
            actions: [
              if (canSave)
                TextButton(
                  onPressed: () =>
                      _saveArtifactToFile(artifact.artifactId, contentType, data),
                  child: Text(tr('保存到文件')),
                ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: Text(tr('关闭')),
              ),
            ],
          ),
        );
      }
    } catch (e) {
      if (!mounted) return;
      if (e is ApiException && e.statusCode == 409) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(tr('产出物尚未完成, 暂不可读'))),
        );
        return;
      }
      final message = e is ApiException ? e.message : tr('读取产出物失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Column(
        children: <Widget>[
          // 统一顶栏替代系统 AppBar: 不再与窗口按钮覆盖层叠第二层,
          // 返回 + 品牌 + 任务标题 + SSE 胶囊 + 窗口按钮同一行。
          // 连接模式: 实时 = SSE 已连接; 轮询回退 = 已断开超 30s。
          AppTopBar(
            pageTitle: _task?.title ?? tr('任务详情'),
            leading: IconButton(
              tooltip: tr('返回'),
              icon: const Icon(Icons.arrow_back, size: 18),
              onPressed: () => Navigator.of(context).maybePop(),
            ),
            sseLabel: _streamLive
                ? tr('已连接')
                : (_fallbackPolling ? tr('连接异常') : tr('重连中')),
            // 与 hubStatusView 同语义: 正常绿; 降级轮询/重连中 =
            // 已连接但异常, 黄 (页面仍可工作, 不是未连接的红)。
            sseColor: _streamLive
                ? AppColors.statusGreen
                : AppColors.statusAmber,
          ),
          Expanded(
            child: _loadingTask
                ? const Center(child: CircularProgressIndicator())
                : _taskError != null && _task == null
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: <Widget>[
                            Text(_taskError!),
                            const SizedBox(height: AppSpacing.md),
                            FilledButton(
                              onPressed: () =>
                                  _loadTaskDetail(showSpinner: true),
                              child: Text(tr('重试')),
                            ),
                          ],
                        ),
                      )
                    : _buildContent(),
          ),
        ],
      ),
    );
  }

  Widget _buildContent() {
    final task = _task!;
    return Padding(
      padding: const EdgeInsets.all(AppSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(AppSpacing.md),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(task.title,
                            style: Theme.of(context).textTheme.titleLarge),
                      ),
                      Chip(label: Text(task.statusLabel)),
                    ],
                  ),
                  const SizedBox(height: AppSpacing.xs),
                  // A2: 中文状态 + identity row; Trace/内部 ID 收起。
                  AgentIdentityRow(
                    name: task.agentId.isEmpty ? tr('未指派') : task.agentId,
                    vendor: task.agentId,
                    logoSize: 20,
                  ),
                  ExpansionTile(
                    tilePadding: EdgeInsets.zero,
                    childrenPadding: EdgeInsets.zero,
                    title: Text(tr('技术详情'),
                        style: Theme.of(context).textTheme.bodySmall),
                    children: <Widget>[
                      Align(
                        alignment: Alignment.centerLeft,
                        child: Text(
                            trf('负责人编号: {0}', <Object?>[task.agentId])),
                      ),
                      Align(
                        alignment: Alignment.centerLeft,
                        child: Text(trf('追踪编号: {0}',
                            <Object?>[task.traceId ?? '-'])),
                      ),
                    ],
                  ),
                  if (task.failureReason != null &&
                      task.failureReason!.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: AppSpacing.xs),
                      child: Text(
                        trf('失败原因: {0}', <Object?>[task.failureReason]),
                        style: TextStyle(
                            color: Theme.of(context).colorScheme.error),
                      ),
                    ),
                  const SizedBox(height: AppSpacing.sm),
                  Row(
                    children: [
                      OutlinedButton(
                        // 转交要求源任务已完成 (Hub 未完成会 400)。
                        onPressed: task.status == 'completed'
                            ? _openRelayDialog
                            : null,
                        child: Text(tr('转交')),
                      ),
                      const SizedBox(width: AppSpacing.sm),
                      OutlinedButton(
                        // 已取消/已完成的任务不可再取消。
                        onPressed: task.status != 'cancelled' &&
                                task.status != 'completed'
                            ? _openCancelDialog
                            : null,
                        child: Text(tr('取消')),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: AppSpacing.md),
          Expanded(
            flex: 3,
            child: _buildMessages(),
          ),
          if (_timeline != null) ...[
            const SizedBox(height: AppSpacing.md),
            Row(
              children: [
                Expanded(
                  child: Text(tr('派单时间线'),
                      style: Theme.of(context).textTheme.titleMedium),
                ),
                TextButton.icon(
                  icon: const Icon(Icons.fact_check_outlined, size: 18),
                  label: Text(tr('结果与审计')),
                  onPressed: () {
                    Navigator.of(context).push(
                      MaterialPageRoute<void>(
                        builder: (context) => AuditPage(
                          taskId: widget.taskId,
                          taskTitle: _task?.title,
                        ),
                      ),
                    );
                  },
                ),
              ],
            ),
            if (_timeline!.entries.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.sm),
              _buildTimeline(_timeline!),
            ],
          ],
          const SizedBox(height: AppSpacing.md),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _messageController,
                  decoration: InputDecoration(hintText: tr('发送消息...')),
                  onSubmitted: (_) => _sending ? null : _sendMessage(),
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              FilledButton(
                onPressed: _sending ? null : _sendMessage,
                child: Text(tr('发送')),
              ),
            ],
          ),
          const SizedBox(height: AppSpacing.md),
          Text(tr('产出物'), style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: AppSpacing.sm),
          Expanded(
            flex: 2,
            child: _buildArtifacts(),
          ),
        ],
      ),
    );
  }

  // 派单时间线 (Buildathon #b9f7g0): 租约横幅 + 竖向事件流 +
  // ACK/结果/审计/成本摘要。数据缺口 (心跳无历史等) 如实标注, 不造假。
  Widget _buildTimeline(TaskTimeline tl) {
    final ThemeData theme = Theme.of(context);
    final ColorScheme scheme = theme.colorScheme;
    final TimelineLease lease = tl.lease;
    final bool leaseExpired = lease.leaseState == 'expired';
    String leaseText;
    if (lease.leaseState == 'none' || lease.holder == null) {
      leaseText = tr('暂无持有者');
    } else {
      final String attempt =
          lease.currentAttempt == null ? '' : ' · ${lease.currentAttempt}';
      final String until = lease.leaseExpires == null
          ? ''
          : trf(' · 租约至 {0}', <Object?>[_fmtTime(lease.leaseExpires)]);
      final String left = lease.secondsRemaining == null
          ? ''
          : leaseExpired
              ? tr(' · 已过期')
              : trf(' · 剩 {0} 分钟', <Object?>[(lease.secondsRemaining! / 60).ceil()]);
      leaseText = trf('持有 {0}{1}{2}{3}', <Object?>[lease.holder, attempt, until, left]);
    }
    final TimelineAckSummary ack = tl.ackSummary;
    final String latency = ack.firstAckLatencySeconds == null
        ? ''
        : trf(' · 首个 ACK {0}s', <Object?>[ack.firstAckLatencySeconds!.toStringAsFixed(0)]);
    final List<String> summary = <String>[
      trf('ACK {0}/{1} 已确认 · 待确认 {2} · 未送达 {3}{4}', <Object?>[ack.acked, ack.total, ack.pending, ack.undelivered, latency]),
      if (tl.result.label != null)
        trf('结果: {0}{1}', <Object?>[tl.result.label, tl.result.statusLabel == null ? '' : ' · ${tl.result.statusLabel}']),
      if (tl.auditSummary.count > 0)
        trf('审计 {0} 条 · 最新 seq {1}', <Object?>[tl.auditSummary.count, tl.auditSummary.latestSeq ?? '-']),
      if (tl.costSummary.count > 0)
        trf('成本 {0} ({1} 条)', <Object?>[tl.costSummary.totalLabel, tl.costSummary.count]),
      if (tl.heartbeatCurrent != null)
        trf('心跳: {0} {1}', <Object?>[tl.heartbeatCurrent!.role, tl.heartbeatCurrent!.status]) +
            '${tl.heartbeatCurrent!.progress.isEmpty ? '' : ' · ${tl.heartbeatCurrent!.progress}'}' +
            ' · ${_fmtTime(tl.heartbeatCurrent!.at)}',
      if (tl.heartbeatHistory.isNotEmpty)
        trf('心跳历史 {0} 条 · 最新 ', <Object?>[tl.heartbeatHistory.length]) +
            '${tl.heartbeatHistory.last.summary} · ' +
            '${_fmtTime(tl.heartbeatHistory.last.at)}',
    ];
    final List<String> gapNotes = <String>[
      if (tl.gaps.contains('heartbeat_history_missing'))
        tr('心跳暂只有当前状态, 无历史序列 (历史记录上线前的任务)'),
      if (tl.gaps.contains('no_router_events')) tr('暂无路由器事件'),
    ];
    return Container(
      padding: const EdgeInsets.all(AppSpacing.sm),
      decoration: BoxDecoration(
        color: scheme.surfaceContainerHighest.withValues(alpha: 0.35),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(leaseText,
              style: theme.textTheme.labelMedium?.copyWith(
                  color: leaseExpired ? scheme.error : scheme.primary,
                  fontWeight: FontWeight.w600)),
          if (tl.attempts.isNotEmpty) ...[
            const SizedBox(height: AppSpacing.xs),
            Wrap(
              spacing: AppSpacing.xs,
              runSpacing: AppSpacing.xs,
              children: [
                for (final TimelineAttempt a in tl.attempts)
                  Chip(
                    label: Text('${a.attemptId} ${a.role} ${a.status}',
                        style: theme.textTheme.labelSmall),
                    visualDensity: VisualDensity.compact,
                  ),
              ],
            ),
          ],
          const SizedBox(height: AppSpacing.sm),
          SizedBox(
            height: 200,
            child: ListView.builder(
              itemCount: tl.entries.length,
              itemBuilder: (context, index) {
                final TimelineEntry e = tl.entries[index];
                final bool blocked = e.eventType == 'risk_blocked' ||
                    e.category == 'block';
                final String detail = e.detailSummary;
                return Padding(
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
                            shape: BoxShape.circle,
                            color: _categoryColor(scheme, e.category),
                          ),
                        ),
                      ),
                      const SizedBox(width: AppSpacing.sm),
                      Expanded(
                        child: Text(
                          '${e.label}' +
                          '${e.actor.isEmpty ? '' : ' · ${e.actor}'}' +
                          '${e.recipient.isEmpty ? '' : ' → ${e.recipient}'}' +
                          ' · ${_fmtTime(e.at)}' +
                          '${detail.isEmpty ? '' : '\n$detail'}',
                          style: theme.textTheme.labelMedium?.copyWith(
                              color: blocked ? scheme.error : null),
                        ),
                      ),
                    ],
                  ),
                );
              },
            ),
          ),
          for (final String line in summary)
            Padding(
              padding: const EdgeInsets.only(top: AppSpacing.xs),
              child: Text(line, style: theme.textTheme.labelSmall),
            ),
          for (final String note in gapNotes)
            Padding(
              padding: const EdgeInsets.only(top: AppSpacing.xs),
              child: Text(note,
                  style: theme.textTheme.labelSmall
                      ?.copyWith(color: scheme.outline)),
            ),
        ],
      ),
    );
  }

  Color _categoryColor(ColorScheme scheme, String category) {
    switch (category) {
      case 'dispatch':
        return scheme.primary;
      case 'ack':
        return scheme.tertiary;
      case 'claim':
      case 'lease':
        return scheme.secondary;
      case 'heartbeat':
        return scheme.secondaryContainer;
      case 'router':
        return scheme.primaryContainer;
      case 'result':
      case 'review':
        return scheme.tertiaryContainer;
      case 'block':
        return scheme.error;
      default:
        return scheme.outline;
    }
  }

  String _fmtTime(DateTime? value) {
    if (value == null) return '';
    return value.toLocal().toString().substring(0, 19);
  }

  Widget _buildMessages() {
    if (_messagesError != null && _messages.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_messagesError!),
            const SizedBox(height: AppSpacing.md),
            FilledButton(onPressed: _loadMessages, child: Text(tr('重试'))),
          ],
        ),
      );
    }
    if (_messages.isEmpty) {
      return Center(child: Text(tr('暂无消息')));
    }
    final ThemeData theme = Theme.of(context);
    // 会话渲染 (§4.4): 正文取 payload.text; 推理过程 / 结果 / 派发等其余字段
    // 按 Hub 返回原样逐项列出, 不猜键名; 步骤数 / 时长取 Hub meta, 无 meta 不显示。
    return ListView.builder(
      itemCount: _messages.length,
      itemBuilder: (context, index) {
        final message = _messages[index];
        final bool fromUser = message.senderAgentId == 'console';
        final dynamic text = message.payload['text'];
        final Map<String, dynamic> extra =
            Map<String, dynamic>.of(message.payload)
              ..remove('text')
              ..remove('steps')
              ..remove('duration_seconds');
        return Align(
          alignment: fromUser ? Alignment.centerRight : Alignment.centerLeft,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 600),
            child: ChatBubbleRow(
              isOwn: fromUser,
              teammateVendor: message.senderAgentId,
              teammateName: message.senderAgentId,
              child: Container(
              margin: const EdgeInsets.only(bottom: AppSpacing.sm),
              padding: const EdgeInsets.all(AppSpacing.md),
              decoration: BoxDecoration(
                color: fromUser ? AppColors.accentMuted : AppColors.glassFill(context),
                borderRadius: BorderRadius.circular(AppRadius.md),
                border: Border.all(color: AppColors.glassBorder(context)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Tooltip(
                    message: '${message.senderAgentId} → ' +
                        trf('{0}', <Object?>[message.recipientAgentId.isEmpty ? tr('全部') : message.recipientAgentId]) +
                        ' · ${message.eventLabel}' +
                        '${message.timestampLabel() == null ? '' : ' · ${message.timestampLabel()}'}',
                    child: Text(
                      <String>[
                        fromUser ? tr('我') : message.senderAgentId,
                        message.eventLabel,
                        if (message.timestampLabel() != null)
                          message.timestampLabel()!,
                      ].join(' · '),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.labelMedium,
                    ),
                  ),
                  if (text != null) SelectableText(text.toString()),
                  for (final e in extra.entries)
                    Text(
                      '${e.key}: ${e.value is String ? e.value : jsonEncode(e.value)}',
                      style: theme.textTheme.labelMedium,
                    ),
                  if (!fromUser && message.metaLine != null)
                    Text(message.metaLine!, style: theme.textTheme.labelMedium),
                ],
              ),
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildArtifacts() {
    if (_artifactsError != null && _artifacts.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_artifactsError!),
            const SizedBox(height: AppSpacing.md),
            FilledButton(onPressed: _loadArtifacts, child: Text(tr('重试'))),
          ],
        ),
      );
    }
    if (_artifacts.isEmpty) {
      return Center(child: Text(tr('暂无产出物')));
    }
    return ListView.separated(
      itemCount: _artifacts.length,
      separatorBuilder: (_, __) => const Divider(height: 1),
      itemBuilder: (context, index) {
        final artifact = _artifacts[index];
        return ListTile(
          dense: true,
          title: Text(artifact.artifactId),
          subtitle: Text(
              '${artifact.contentType} · ${artifact.status} · ${artifact.receivedSize}/${artifact.totalSize}'),
          onTap: () => _openArtifact(artifact),
        );
      },
    );
  }
}

class _RelayFormResult {
  _RelayFormResult({required this.agentId, this.title});

  final String agentId;
  final String? title;
}

/// 下拉框选项: agent_id 安全转字符串, 空的跳过, 重复 id 以第一个为准, name 取不到时用 id。
List<MapEntry<String, String>> _agentOptions(List<Map<String, dynamic>> agents) {
  final Map<String, String> out = <String, String>{};
  for (final Map<String, dynamic> agent in agents) {
    final String? id = agent['agent_id']?.toString();
    if (id == null || id.isEmpty || out.containsKey(id)) continue;
    if (kSeedAgentIds.contains(id)) continue;
    final String? name = agent['name']?.toString();
    out[id] = (name == null || name.isEmpty) ? id : name;
  }
  return out.entries.toList();
}

class _RelayDialog extends StatefulWidget {
  const _RelayDialog({required this.agents});

  final List<Map<String, dynamic>> agents;

  @override
  State<_RelayDialog> createState() => _RelayDialogState();
}

class _RelayDialogState extends State<_RelayDialog> {
  final _titleController = TextEditingController();
  String? _selectedAgentId;

  @override
  void initState() {
    super.initState();
    final List<MapEntry<String, String>> options = _agentOptions(widget.agents);
    if (options.isNotEmpty) {
      _selectedAgentId = options.first.key;
    }
  }

  @override
  void dispose() {
    _titleController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(tr('转交任务')),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            DropdownButtonFormField<String>(
              initialValue: _selectedAgentId,
              decoration: InputDecoration(labelText: tr('目标 Agent')),
              items: <DropdownMenuItem<String>>[
                for (final MapEntry<String, String> o in _agentOptions(widget.agents))
                  DropdownMenuItem<String>(value: o.key, child: Text(o.value)),
              ],
              onChanged: (value) => setState(() => _selectedAgentId = value),
            ),
            const SizedBox(height: AppSpacing.md),
            TextField(
              controller: _titleController,
              decoration: InputDecoration(labelText: tr('标题 (可空)')),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: _selectedAgentId == null
              ? null
              : () {
                  Navigator.of(context).pop(
                    _RelayFormResult(
                      agentId: _selectedAgentId!,
                      title: _titleController.text.trim().isEmpty
                          ? null
                          : _titleController.text.trim(),
                    ),
                  );
                },
          child: Text(tr('确认转交')),
        ),
      ],
    );
  }
}
