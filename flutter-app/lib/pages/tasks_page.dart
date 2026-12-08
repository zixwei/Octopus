import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/config.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import 'task_detail_page.dart';

class TasksPage extends ConsumerStatefulWidget {
  const TasksPage({super.key});

  @override
  ConsumerState<TasksPage> createState() => _TasksPageState();
}

class _TasksPageState extends ConsumerState<TasksPage> {
  List<TaskItem> _tasks = [];
  bool _loading = true;
  String? _errorMessage;

  // 实时推送: 收到任务相关事件即刷新列表; 5s 轮询只在 SSE 断开超过
  // AppConfig.eventStreamFallbackAfter 未恢复时才启用 (回退)。
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _fallbackTimer;
  Timer? _pollTimer;
  Timer? _refreshDebounce;
  bool _streamLive = false;

  @override
  void initState() {
    super.initState();
    _loadTasks(showSpinner: true);
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallbackTimer?.cancel();
    _pollTimer?.cancel();
    unawaited(_eventSubscription?.cancel());
    unawaited(_statusSubscription?.cancel());
    unawaited(_eventStream?.dispose());
    super.dispose();
  }

  void _startEventStream() {
    final EventStream stream = EventStream(
      authStore: ref.read(authStoreProvider),
    );
    _eventStream = stream;
    _eventSubscription = stream.events.listen((HubEvent event) {
      // 任务/产出物相关事件都可能改变列表 (新建、状态变、转交):
      // 防抖后刷新一次。审批/Agent 事件与本页无关, 忽略。
      if (event.type.startsWith('task.') ||
          event.type.startsWith('artifact.') ||
          event.type == 'resync') {
        _scheduleRefresh();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      setState(() {
        _streamLive = status == EventStreamStatus.connected;
      });
      if (status == EventStreamStatus.connected) {
        _stopFallbackPolling();
      } else if (status == EventStreamStatus.disconnected) {
        _fallbackTimer?.cancel();
        _fallbackTimer = Timer(AppConfig.eventStreamFallbackAfter, () {
          if (!mounted) return;
          if (_eventStream?.currentStatus == EventStreamStatus.connected) {
            return;
          }
          _startFallbackPolling();
        });
      }
    });
    stream.connect();
  }

  void _scheduleRefresh() {
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _loadTasks(showSpinner: false);
    });
  }

  void _startFallbackPolling() {
    // 回退轮询沿用本页原来的 5s 间隔。
    _pollTimer ??= Timer.periodic(const Duration(seconds: 5), (_) {
      _loadTasks(showSpinner: false);
    });
  }

  void _stopFallbackPolling() {
    _fallbackTimer?.cancel();
    _pollTimer?.cancel();
    _pollTimer = null;
  }

  Future<void> _loadTasks({required bool showSpinner}) async {
    if (showSpinner) {
      setState(() {
        _loading = true;
        _errorMessage = null;
      });
    }
    try {
      final apiClient = ref.read(apiClientProvider);
      final tasks = await apiClient.listTasks();
      if (!mounted) return;
      setState(() {
        _tasks = tasks;
        _loading = false;
        _errorMessage = null;
      });
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : '加载任务列表失败, 请重试';
      setState(() {
        _loading = false;
        _errorMessage = message;
      });
    }
  }

  Future<List<Map<String, dynamic>>> _loadAgents() async {
    final apiClient = ref.read(apiClientProvider);
    final rawList = await apiClient.getList('/agents');
    return rawList
        .map((e) => Map<String, dynamic>.from(e as Map))
        .where((m) => (m['status'] as String?)?.toLowerCase() == 'active')
        .toList();
  }

  Future<void> _openNewTaskDialog() async {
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
      final message = e is ApiException ? e.message : '加载 Agent 列表失败, 请重试';
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      return;
    }
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pop();
    if (agents.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('暂无可用 Agent, 无法创建任务')),
      );
      return;
    }
    final result = await showDialog<_NewTaskFormResult>(
      context: context,
      builder: (_) => _NewTaskDialog(agents: agents),
    );
    if (result == null) return;
    await _submitNewTask(result);
  }

  /// 正文发送失败时悄悄取消已建任务, 不留无正文的孤儿任务。
  Future<void> _cancelCreatedTask(String taskId, String reason) async {
    try {
      await ref.read(apiClientProvider).setTaskStatus(taskId, {
        'status': 'cancelled',
        'reason': reason,
      });
    } catch (_) {
      // 取消失败也不再报错, 正文发送的报错才是主错误。
    }
  }

  Future<void> _submitNewTask(_NewTaskFormResult form) async {
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: CircularProgressIndicator()),
    );
    final apiClient = ref.read(apiClientProvider);
    String? createdTaskId;
    try {
      final created = await apiClient.createTask({
        'agent_id': form.agentId,
        'title': form.title,
        'task_class': form.taskClass,
      });
      createdTaskId = created.taskId;
    } catch (e) {
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      final message = e is ApiException ? e.message : '创建任务失败, 请重试';
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      return;
    }
    // 正文用 sender console 单独发: Hub 租户密钥的 send-as 白名单
    // (AI_FLEET_TENANT_SEND_AS) 缺省 console 会 403, 此时必须取消已建任务。
    final String newTaskId = createdTaskId;
    try {
      await apiClient.sendTaskMessage(newTaskId, {
        'sender_agent_id': 'console',
        'event_type': 'task.body',
        'payload': {'text': form.body},
      });
    } on ApiException catch (e) {
      await _cancelCreatedTask(
        newTaskId,
        '正文发送失败: ${e.message}',
      );
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      final message = e.statusCode == 403
          ? '任务正文发送失败: Hub 未把 console 列入租户 send-as 白名单 '
              '(AI_FLEET_TENANT_SEND_AS), 该任务已取消, 请联系管理员'
          : '任务正文发送失败: ${e.message}, 该任务已取消';
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      return;
    } catch (e) {
      // 超时/断网: 发送结果未知, 正文可能已落地, 不取消任务。
      if (!mounted) return;
      Navigator.of(context, rootNavigator: true).pop();
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('任务正文发送结果未知, 请检查任务状态')),
      );
      return;
    }
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pop();
    await _loadTasks(showSpinner: true);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Padding(
        padding: const EdgeInsets.all(AppSpacing.lg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Row(
                  children: [
                    Text('任务', style: Theme.of(context).textTheme.titleLarge),
                    const SizedBox(width: AppSpacing.sm),
                    // 连接模式指示: 实时 = 事件驱动, 轮询 = SSE 已断开超 30s 的回退。
                    Text(
                      _streamLive ? '实时' : '轮询',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ],
                ),
                FilledButton.icon(
                  onPressed: _openNewTaskDialog,
                  icon: const Icon(Icons.add),
                  label: const Text('新建任务'),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            Expanded(child: _buildBody()),
          ],
        ),
      ),
    );
  }

  Widget _buildBody() {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_errorMessage != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_errorMessage!),
            const SizedBox(height: AppSpacing.md),
            FilledButton(
              onPressed: () => _loadTasks(showSpinner: true),
              child: const Text('重试'),
            ),
          ],
        ),
      );
    }
    if (_tasks.isEmpty) {
      return const Center(child: Text('暂无任务'));
    }
    return ListView.separated(
      itemCount: _tasks.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (context, index) {
        final task = _tasks[index];
        return _TaskListItem(
          task: task,
          onTap: () async {
            await Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => TaskDetailPage(taskId: task.taskId),
              ),
            );
            _loadTasks(showSpinner: false);
          },
        );
      },
    );
  }
}

class _TaskListItem extends StatelessWidget {
  const _TaskListItem({required this.task, required this.onTap});

  final TaskItem task;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: EdgeInsets.zero,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(task.title,
                        style: Theme.of(context).textTheme.titleMedium),
                  ),
                  Chip(label: Text(task.status)),
                ],
              ),
              const SizedBox(height: AppSpacing.xs),
              Text('任务ID: ${task.taskId}',
                  style: Theme.of(context).textTheme.bodySmall),
              Text('Agent: ${task.agentId}',
                  style: Theme.of(context).textTheme.bodySmall),
              Text('重试次数: ${task.attemptCount}',
                  style: Theme.of(context).textTheme.bodySmall),
              if (task.failureReason != null && task.failureReason!.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xs),
                  child: Text(
                    '失败原因: ${task.failureReason}',
                    style: Theme.of(context)
                        .textTheme
                        .bodySmall
                        ?.copyWith(color: Theme.of(context).colorScheme.error),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NewTaskFormResult {
  _NewTaskFormResult({
    required this.agentId,
    required this.title,
    required this.taskClass,
    required this.body,
  });

  final String agentId;
  final String title;
  final String taskClass;
  final String body;
}

class _NewTaskDialog extends StatefulWidget {
  const _NewTaskDialog({required this.agents});

  final List<Map<String, dynamic>> agents;

  @override
  State<_NewTaskDialog> createState() => _NewTaskDialogState();
}

class _NewTaskDialogState extends State<_NewTaskDialog> {
  final _formKey = GlobalKey<FormState>();
  final _titleController = TextEditingController();
  final _bodyController = TextEditingController();
  String? _selectedAgentId;
  String _taskClass = 'REQUIRED';

  @override
  void initState() {
    super.initState();
    if (widget.agents.isNotEmpty) {
      _selectedAgentId = widget.agents.first['agent_id'] as String?;
    }
  }

  @override
  void dispose() {
    _titleController.dispose();
    _bodyController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('新建任务'),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                DropdownButtonFormField<String>(
                  initialValue: _selectedAgentId,
                  decoration: const InputDecoration(labelText: 'Agent'),
                  items: widget.agents.map((agent) {
                    final id = agent['agent_id'] as String;
                    final name = (agent['name'] as String?) ?? id;
                    return DropdownMenuItem(value: id, child: Text(name));
                  }).toList(),
                  onChanged: (value) =>
                      setState(() => _selectedAgentId = value),
                  validator: (value) =>
                      (value == null || value.isEmpty) ? '请选择 Agent' : null,
                ),
                const SizedBox(height: AppSpacing.md),
                TextFormField(
                  controller: _titleController,
                  decoration: const InputDecoration(labelText: '标题'),
                  validator: (value) =>
                      (value == null || value.trim().isEmpty) ? '请输入标题' : null,
                ),
                const SizedBox(height: AppSpacing.md),
                DropdownButtonFormField<String>(
                  initialValue: _taskClass,
                  decoration: const InputDecoration(labelText: '任务类别'),
                  items: const [
                    DropdownMenuItem(
                        value: 'REQUIRED', child: Text('REQUIRED')),
                    DropdownMenuItem(
                        value: 'NON_ESSENTIAL', child: Text('NON_ESSENTIAL')),
                  ],
                  onChanged: (value) {
                    if (value != null) setState(() => _taskClass = value);
                  },
                ),
                const SizedBox(height: AppSpacing.md),
                TextFormField(
                  controller: _bodyController,
                  decoration: const InputDecoration(labelText: '任务正文'),
                  maxLines: 5,
                  validator: (value) => (value == null || value.trim().isEmpty)
                      ? '请输入任务正文'
                      : null,
                ),
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: () {
            if (!(_formKey.currentState?.validate() ?? false)) return;
            Navigator.of(context).pop(
              _NewTaskFormResult(
                agentId: _selectedAgentId!,
                title: _titleController.text.trim(),
                taskClass: _taskClass,
                body: _bodyController.text.trim(),
              ),
            );
          },
          child: const Text('创建'),
        ),
      ],
    );
  }
}
