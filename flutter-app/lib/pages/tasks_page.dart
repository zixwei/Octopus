import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/event_stream_fallback.dart';
import '../core/models.dart';
import '../core/subscription_status.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import 'agents_page.dart' show kSeedAgentIds;
import 'task_detail_page.dart';
import '../core/l10n.dart';

class TasksPage extends ConsumerStatefulWidget {
  const TasksPage({super.key});

  @override
  ConsumerState<TasksPage> createState() => _TasksPageState();
}

class _TasksPageState extends ConsumerState<TasksPage> {
  List<TaskItem> _tasks = [];
  // #wff3cu: 分类筛选 (默认未完成) + 排序 + Agent 筛选 + 批量选择。
  _TaskFilter _filter = _TaskFilter.open;
  String _sort = 'newest';
  String? _agentFilter;
  bool _selecting = false;
  final Set<String> _selected = <String>{};
  // P0 舰队: 心跳表 / 租约 / 待审 (GET /fleet/board); 拉取失败不挡任务列表。
  FleetBoard _fleet = FleetBoard.empty;
  // B-P1-R2 肢3: 与 approvals 页同形代次守卫 + stale 标记, 慢旧
  // GET 后到不得覆盖新板复活已验收卡。
  int _fleetGeneration = 0;
  bool _fleetStale = false;
  bool _bulkReviewing = false;
  // P4: 单卡验收 in-flight 集, 与批量互斥查在途, 防双入口并发。
  final Set<String> _reviewingTaskIds = <String>{};
  bool _loading = true;
  String? _errorMessage;

  // 实时推送: 收到任务相关事件即刷新列表; 30s 轮询只在 SSE 断开超过
  // AppConfig.eventStreamFallbackAfter 未恢复时才启用 (回退)。
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _refreshDebounce;
  bool _streamLive = false;
  bool _fallbackPolling = false;
  late final EventStreamFallback _fallback = EventStreamFallback(
    onPoll: () => _loadTasks(showSpinner: false),
    onPollingChanged: (bool polling) {
      if (mounted) setState(() => _fallbackPolling = polling);
    },
  );

  @override
  void initState() {
    super.initState();
    _loadTasks(showSpinner: true);
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallback.dispose();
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
          event.type.startsWith('fleet.') ||
          event.type == 'resync') {
        _scheduleRefresh();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      setState(() {
        _streamLive = status == EventStreamStatus.connected;
      });
      _fallback.onStatus(status);
    });
    stream.connect();
  }

  void _scheduleRefresh() {
    ref.read(apiClientProvider).invalidateGetCache();
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _loadTasks(showSpinner: false);
    });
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
      unawaited(_loadFleet());
    } catch (e) {
      if (!mounted) return;
      final message = e is ApiException ? e.message : tr('加载任务列表失败, 请重试');
      setState(() {
        _loading = false;
        _errorMessage = message;
      });
    }
  }

  /// 任务板单独拉: 失败保留旧数据并标 stale (界面提示没拉到),
  /// 不挡任务列表 (Hub 未升级 404 时为空板, 不标 stale)。
  Future<void> _loadFleet() async {
    final int generation = ++_fleetGeneration;
    try {
      final FleetBoard board =
          await ref.read(apiClientProvider).getFleetBoard();
      if (!mounted || generation != _fleetGeneration) return;
      setState(() {
        _fleet = board;
        _fleetStale = false;
      });
    } catch (_) {
      if (!mounted || generation != _fleetGeneration) return;
      setState(() => _fleetStale = true);
    }
  }

  Future<List<Map<String, dynamic>>> _loadAgents() async {
    final apiClient = ref.read(apiClientProvider);
    final rawList = await apiClient.getList('/agents');
    // 派活前可见额度/能力: 单独拉, 失败不挡派活 (额度未知不冒充不足)。
    Map<String, Map<String, dynamic>> quota =
        <String, Map<String, dynamic>>{};
    try {
      final Map<String, dynamic> q = await apiClient.getQuota();
      for (final dynamic a in (q['agents'] as List<dynamic>? ?? <dynamic>[])) {
        if (a is Map && a['agent_id'] != null) {
          quota[a['agent_id'].toString()] = Map<String, dynamic>.from(a);
        }
      }
    } catch (_) {}
    return rawList.map((e) {
      final Map<String, dynamic> m = Map<String, dynamic>.from(e as Map);
      final Map<String, dynamic>? q = quota[m['agent_id']?.toString()];
      if (q != null) m['quota'] = q;
      return m;
    }).where((m) {
      // Hub 预置种子不是用户连接的成员, 不进指派下拉 (同 Agents 页)。
      if (kSeedAgentIds.contains(m['agent_id']?.toString())) return false;
      final String s = (m['status'] as String?)?.toLowerCase() ?? '';
      // suspended 也放行进弹窗, 显示拦截原因 (校验会拦下派发)。
      return s == 'active' || s == 'suspended';
    }).toList();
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
      final message = e is ApiException ? e.message : tr('加载 Agent 列表失败, 请重试');
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(message)));
      return;
    }
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pop();
    // 指派给默认当前主聊成员 (§4.11)。
    final String mainSlot = await ref.read(vendorStoreProvider).readMainSlot();
    if (!mounted) return;
    final result = await showDialog<_NewTaskFormResult>(
      context: context,
      builder: (_) => _NewTaskDialog(agents: agents, defaultAgentId: mainSlot),
    );
    if (result == null) return;
    await _submitNewTask(result);
  }

  /// #k0v13z: 每次表单提交一个派发键 (uuid v4), 重试复用同一个,
  /// Hub 以 (租户, 键) 去重, 超时重试不会建出第二个任务。
  static String _newDispatchKey() {
    final Random rnd = Random.secure();
    final List<int> b = List<int>.generate(16, (_) => rnd.nextInt(256));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    String h(int i) => b[i].toRadixString(16).padLeft(2, '0');
    final String s = List<String>.generate(16, h).join();
    return '${s.substring(0, 8)}-${s.substring(8, 12)}-${s.substring(12, 16)}-'
        '${s.substring(16, 20)}-${s.substring(20)}';
  }

  /// #k0v13z (白皮书 v1.1 §7.3): 一次调用异步派发。POST /tasks 带 body 与
  /// client_idempotency_key, 任务与正文在 Hub 同一事务落库; 成功即关弹窗、
  /// 打开详情页, 不等待终态、不手动刷新列表 (新行由 task.created 推来)。
  /// 超时/断网: 结果未知, 用同一个键单次重试确认 (pending-confirmation),
  /// 仍未知则提示待确认, 绝不判失败、不取消任务。
  Future<void> _submitNewTask(_NewTaskFormResult form) async {
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: CircularProgressIndicator()),
    );
    final apiClient = ref.read(apiClientProvider);
    final String dispatchKey = _newDispatchKey();
    final Map<String, dynamic> request = <String, dynamic>{
      'agent_id': form.agentId,
      'title': form.title,
      'task_class': form.taskClass,
      'client_idempotency_key': dispatchKey,
      if (form.body.isNotEmpty) 'body': form.body,
    };
    TaskItem? created;
    String? errorText;
    for (int attempt = 0; attempt < 2 && created == null; attempt++) {
      try {
        created = await apiClient.createTask(request);
      } on ApiException catch (e) {
        if (e.statusCode != null) {
          // Hub 明确拒绝 (403 门禁/预算、400 等): 未建任何东西, 直接报错。
          errorText = e.message;
          break;
        }
        // 超时/断网: 结果未知, 下一轮用同一键重试一次确认, 不会重复派发。
        errorText = tr('派发结果未知 (同一派发键可安全重试), 请稍后在任务列表确认');
      } catch (_) {
        errorText = tr('派发结果未知 (同一派发键可安全重试), 请稍后在任务列表确认');
      }
    }
    if (!mounted) return;
    Navigator.of(context, rootNavigator: true).pop();
    if (created == null) {
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(errorText ?? tr('派发任务失败, 请重试'))));
      return;
    }
    final String newTaskId = created.taskId;
    // 详情页订阅 tasks=<id>, 过程消息与完成/失败由推送送达。
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => TaskDetailPage(taskId: newTaskId),
      ),
    );
  }

  Future<void> _reviewFleetTask(FleetTask task, bool accept) async {
    if (_bulkReviewing || _reviewingTaskIds.contains(task.taskId)) return;
    setState(() => _reviewingTaskIds.add(task.taskId));
    try {
      await ref.read(apiClientProvider).reviewFleetTask(task.taskId, accept);
      await _loadTasks(showSpinner: false);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(trf('验收操作失败: {0}', <Object?>[e]))));
      }
    } finally {
      if (mounted) {
        setState(() => _reviewingTaskIds.remove(task.taskId));
      }
    }
  }

  /// 一键验收: 只收主人本人能验收的待审卡 (ownerCanReview),
  /// 确认清单后逐卡走原 review 端点; 他人验收的卡不碰。
  Future<void> _acceptAllOwnerReview() async {
    if (_bulkReviewing) return;
    final List<FleetTask> tasks = _fleet.inReviewTasks
        .where((FleetTask t) =>
            t.ownerCanReview && !_reviewingTaskIds.contains(t.taskId))
        .toList();
    if (tasks.isEmpty) return;
    final List<String> lines = <String>[
      for (final FleetTask t in tasks.take(20))
        '· ${t.title.isEmpty ? t.taskId : t.title}',
      if (tasks.length > 20)
        trf('…另有 {0} 张', <Object?>[tasks.length - 20]),
    ];
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(trf('一键验收 ({0})', <Object?>[tasks.length])),
        content: SingleChildScrollView(
          child: Text(
            tr('只验收下面这些由你验收的待审任务; 验收人是别人的和高风险动作不在内。') +
                '\n\n' +
                lines.join('\n'),
          ),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: Text(tr('取消'))),
          FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: Text(tr('全部验收通过'))),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() {
      _bulkReviewing = true;
      _reviewingTaskIds.addAll(tasks.map((FleetTask t) => t.taskId));
    });
    int done = 0;
    final List<String> failed = <String>[];
    for (final FleetTask task in tasks) {
      if (!mounted) return;
      try {
        await ref.read(apiClientProvider).reviewFleetTask(task.taskId, true);
        done++;
      } catch (_) {
        failed.add(task.taskId);
      }
    }
    if (!mounted) return;
    setState(() {
      _bulkReviewing = false;
      _reviewingTaskIds
          .removeAll(tasks.map((FleetTask t) => t.taskId));
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(failed.isNotEmpty
            ? trf('已验收 {0} 张, 失败 {1} 张: {2}',
                <Object?>[done, failed.length, failed.join(', ')])
            : trf('已验收 {0} 张', <Object?>[done])),
      ),
    );
    await _loadTasks(showSpinner: false);
  }

  Future<void> _openNewFleetCardDialog() async {
    final titleCtl = TextEditingController();
    final acceptanceCtl = TextEditingController();
    final idCtl = TextEditingController(
        text: 'T-${DateTime.now().millisecondsSinceEpoch % 100000}');
    String? hubTaskId;
    String? assignee;
    String? reviewer = 'user';
    final members = <String>{
      for (final h in _fleet.heartbeats) h.role,
      'muse', 'xuse', 'wuse', 'guse',
    }.toList();
    final ok = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (context, setLocal) => AlertDialog(
          title: Text(tr('新建任务卡')),
          content: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              TextField(controller: titleCtl, decoration: InputDecoration(labelText: tr('标题'))),
              TextField(controller: acceptanceCtl, decoration: InputDecoration(labelText: tr('验收标准 (可空)'))),
              TextField(controller: idCtl, decoration: InputDecoration(labelText: tr('卡号 (如 T-101)'))),
              DropdownButtonFormField<String?>(
                value: hubTaskId,
                decoration: InputDecoration(labelText: tr('关联 Hub 任务 (可空)')),
                items: [
                  DropdownMenuItem<String?>(value: null, child: Text(tr('不关联'))),
                  for (final t in _tasks)
                    DropdownMenuItem<String?>(value: t.taskId, child: Text(t.title.isEmpty ? t.taskId : t.title, overflow: TextOverflow.ellipsis)),
                ],
                onChanged: (v) => setLocal(() => hubTaskId = v),
              ),
              DropdownButtonFormField<String?>(
                value: assignee,
                decoration: InputDecoration(labelText: tr('指派给')),
                items: [
                  DropdownMenuItem<String?>(value: null, child: Text(tr('待领池'))),
                  for (final m in members) DropdownMenuItem<String?>(value: m, child: Text(m)),
                ],
                onChanged: (v) => setLocal(() => assignee = v),
              ),
              DropdownButtonFormField<String?>(
                value: reviewer,
                decoration: InputDecoration(labelText: tr('验收人')),
                items: [
                  DropdownMenuItem<String?>(value: 'user', child: Text(tr('主人'))),
                  for (final m in members) DropdownMenuItem<String?>(value: m, child: Text(m)),
                ],
                onChanged: (v) => setLocal(() => reviewer = v),
              ),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: Text(tr('取消'))),
            FilledButton(onPressed: () => Navigator.pop(dialogContext, true), child: Text(tr('建卡'))),
          ],
        ),
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await ref.read(apiClientProvider).createFleetTask(
            taskId: idCtl.text.trim(),
            title: titleCtl.text.trim(),
            hubTaskId: hubTaskId,
            assignee: assignee,
            reviewer: reviewer,
            acceptance: acceptanceCtl.text.trim(),
          );
      await _loadTasks(showSpinner: false);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(tr('任务卡已建'))));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(trf('建卡失败: {0}', <Object?>[e]))));
      }
    }
  }

  int _countFor(_TaskFilter f) =>
      _tasks.where((TaskItem t) => _matches(t, f)).length;

  bool _matches(TaskItem t, _TaskFilter f) {
    switch (f) {
      case _TaskFilter.open:
        return !t.isArchived &&
            (t.status == 'submitted' || t.status == 'working');
      case _TaskFilter.submitted:
        return !t.isArchived && t.status == 'submitted';
      case _TaskFilter.working:
        return !t.isArchived && t.status == 'working';
      case _TaskFilter.completed:
        return !t.isArchived && t.status == 'completed';
      case _TaskFilter.failed:
        return !t.isArchived && t.status == 'failed';
      case _TaskFilter.cancelled:
        return !t.isArchived && t.status == 'cancelled';
      case _TaskFilter.archived:
        return t.isArchived;
      case _TaskFilter.all:
        return true;
    }
  }

  List<TaskItem> get _visibleTasks {
    final List<TaskItem> list = _tasks
        .where((TaskItem t) => _matches(t, _filter))
        .where((TaskItem t) =>
            _agentFilter == null || t.agentId == _agentFilter)
        .toList();
    int byTime(DateTime? a, DateTime? b) =>
        (a ?? DateTime(1970)).compareTo(b ?? DateTime(1970));
    switch (_sort) {
      case 'oldest':
        list.sort((a, b) => byTime(a.createdAt, b.createdAt));
        break;
      case 'updated':
        list.sort((a, b) => byTime(b.updatedAt, a.updatedAt));
        break;
      default:
        // #wff3cu F3: terminal tabs sort by completion (updated_at) desc.
        if (_filter == _TaskFilter.completed ||
            _filter == _TaskFilter.failed ||
            _filter == _TaskFilter.cancelled) {
          list.sort((a, b) => byTime(b.updatedAt, a.updatedAt));
        } else {
          list.sort((a, b) => byTime(b.createdAt, a.createdAt));
        }
    }
    return list;
  }

  Future<bool> _confirm(String title, String body) async {
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(title),
        content: Text(body),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: Text(tr('取消'))),
          FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: Text(tr('确定'))),
        ],
      ),
    );
    return ok == true;
  }

  Future<void> _archiveOne(TaskItem task, bool archived) async {
    if (!await _confirm(archived ? tr('归档任务') : tr('取消归档'),
        archived ? tr('归档后任务移出未完成列表, 可在已归档里找回。') : tr('任务将回到原分类。'))) {
      return;
    }
    try {
      await ref.read(apiClientProvider).archiveTask(task.taskId,
          archived: archived);
      await _loadTasks(showSpinner: false);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(trf('操作失败: {0}', <Object?>[e]))));
      }
    }
  }

  Future<void> _deleteOne(TaskItem task) async {
    if (!await _confirm(tr('删除任务'), trf('删除后任务和它的消息一起没了, 不能恢复。确定删除「{0}」?', <Object?>[task.title]))) {
      return;
    }
    try {
      await ref.read(apiClientProvider).deleteTask(task.taskId);
      await _loadTasks(showSpinner: false);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(trf('删除失败: {0}', <Object?>[e]))));
      }
    }
  }

  Future<void> _batch(bool delete) async {
    final List<String> ids = _selected.toList();
    if (ids.isEmpty) return;
    final bool archived = _filter != _TaskFilter.archived;
    if (!await _confirm(
        delete ? tr('批量删除') : (archived ? tr('批量归档') : tr('批量取消归档')),
        delete
            ? trf('删除选中的 {0} 个任务? 不能恢复。', <Object?>[ids.length])
            : trf('对选中的 {0} 个任务执行{1}?', <Object?>[ids.length, archived ? tr('归档') : tr('取消归档')]))) {
      return;
    }
    try {
      final api = ref.read(apiClientProvider);
      if (delete) {
        await api.batchDeleteTasks(ids);
      } else {
        await api.batchArchiveTasks(ids, archived: archived);
      }
      setState(() {
        _selected.clear();
        _selecting = false;
      });
      await _loadTasks(showSpinner: false);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(trf('批量操作失败: {0}', <Object?>[e]))));
      }
    }
  }

  Widget _buildToolbar() {
    final List<String> agents =
        _tasks.map((TaskItem t) => t.agentId).toSet().toList()..sort();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(children: [
            for (final _TaskFilter f in _TaskFilter.values)
              Padding(
                padding: const EdgeInsets.only(right: AppSpacing.sm),
                child: ChoiceChip(
                  label: Text('${f.label} (${_countFor(f)})'),
                  selected: _filter == f,
                  onSelected: (_) => setState(() { _filter = f; _selected.clear(); }),
                ),
              ),
          ]),
        ),
        const SizedBox(height: AppSpacing.sm),
        Row(children: [
          DropdownButton<String>(
            value: _sort,
            items: [
              DropdownMenuItem(value: 'newest', child: Text(tr('最新优先'))),
              DropdownMenuItem(value: 'oldest', child: Text(tr('最旧优先'))),
              DropdownMenuItem(value: 'updated', child: Text(tr('最近更新'))),
            ],
            onChanged: (v) => setState(() => _sort = v ?? 'newest'),
          ),
          const SizedBox(width: AppSpacing.md),
          DropdownButton<String?>(
            value: _agentFilter,
            hint: Text(tr('全部 Agent')),
            items: [
              DropdownMenuItem<String?>(
                  value: null, child: Text(tr('全部 Agent'))),
              for (final String a in agents)
                DropdownMenuItem<String?>(value: a, child: Text(a)),
            ],
            onChanged: (v) => setState(() => _agentFilter = v),
          ),
          const Spacer(),
          if (!_selecting)
            OutlinedButton(
              onPressed: () => setState(() => _selecting = true),
              child: Text(tr('批量操作')),
            ),
        ]),
        if (_selecting)
          Row(children: [
            Text(trf('已选 {0} 个', <Object?>[_selected.length])),
            const SizedBox(width: AppSpacing.sm),
            FilledButton(
              onPressed: _selected.isEmpty ? null : () => _batch(false),
              child: Text(_filter == _TaskFilter.archived ? tr('取消归档') : tr('归档')),
            ),
            const SizedBox(width: AppSpacing.sm),
            OutlinedButton(
              onPressed: _selected.isEmpty ? null : () => _batch(true),
              child: Text(tr('删除')),
            ),
            const SizedBox(width: AppSpacing.sm),
            TextButton(
              onPressed: () => setState(() {
                _selecting = false;
                _selected.clear();
              }),
              child: Text(tr('取消')),
            ),
          ]),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Padding(
        padding: PageHeader.pagePadding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            PageHeader(
              title: tr('任务'),
              // 连接模式指示: 实时 = 事件驱动; 离线-轮询中 = SSE 断开超 30s 的回退。
              titleTrailing: Text(
                _streamLive
                    ? tr('实时')
                    : (_fallbackPolling ? tr('离线-轮询中') : tr('重连中')),
                style: Theme.of(context).textTheme.bodySmall,
              ),
              actions: <Widget>[
                OutlinedButton.icon(
                  onPressed: _openNewFleetCardDialog,
                  icon: const Icon(Icons.assignment_add),
                  label: Text(tr('新建任务卡')),
                ),
                FilledButton.icon(
                  onPressed: _openNewTaskDialog,
                  icon: const Icon(Icons.add),
                  label: Text(tr('新建任务')),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            _buildToolbar(),
            if (_fleetStale) ...[
              const SizedBox(height: AppSpacing.xs),
              Text(tr('任务验收待审没拉到, 可能还有待处理事项'),
                  style: Theme.of(context).textTheme.bodySmall),
            ],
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
              child: Text(tr('重试')),
            ),
          ],
        ),
      );
    }
    final List<FleetTask> inReview = _fleet.inReviewTasks;
    final List<FleetTask> pendingHandoff = _fleet.pendingHandoffTasks;
    final List<FleetTask> leased = _fleet.leasedTasks;
    final List<FleetTask> otherFleet = _fleet.otherTasks;
    final bool hasFleet = _fleet.tasks.isNotEmpty;
    if (_tasks.isEmpty && !hasFleet) {
      return EmptyState(icon: Icons.task_alt_outlined, title: tr('暂无任务'), hint: tr('连接 agent 后, 在这里派任务'));
    }
    final List<TaskItem> visible = _visibleTasks;
    final List<Widget> fleetRows = <Widget>[
      if (inReview.isNotEmpty) ...<Widget>[
        Row(children: <Widget>[
          Expanded(
            child: _FleetSectionLabel(
                trf('待审 ({0})', <Object?>[inReview.length])),
          ),
          // B-P4-R2: 计数排除在途, 与批量集同口径; 批量集为空
          // 隐藏按钮 (全在途点后无反应不再出现)。
          if (inReview.any((FleetTask t) =>
              t.ownerCanReview && !_reviewingTaskIds.contains(t.taskId)))
            FilledButton.tonal(
              onPressed: _bulkReviewing ? null : _acceptAllOwnerReview,
              child: Text(_bulkReviewing
                  ? tr('验收中…')
                  : trf('一键验收 ({0})', <Object?>[
                      inReview
                          .where((FleetTask t) =>
                              t.ownerCanReview &&
                              !_reviewingTaskIds.contains(t.taskId))
                          .length
                    ])),
            ),
        ]),
        for (final FleetTask t in inReview)
          _FleetTaskRow(
            task: t,
            onReview: _reviewFleetTask,
            reviewing: _bulkReviewing || _reviewingTaskIds.contains(t.taskId),
          ),
      ],
      if (pendingHandoff.isNotEmpty) ...<Widget>[
        _FleetSectionLabel(trf('待接手 ({0})', <Object?>[pendingHandoff.length])),
        for (final FleetTask t in pendingHandoff) _FleetTaskRow(task: t),
      ],
      if (leased.isNotEmpty) ...<Widget>[
        _FleetSectionLabel(tr('租约中')),
        for (final FleetTask t in leased) _FleetTaskRow(task: t),
      ],
      if (otherFleet.isNotEmpty) ...<Widget>[
        _FleetSectionLabel(trf('任务卡 ({0})', <Object?>[otherFleet.length])),
        for (final FleetTask t in otherFleet) _FleetTaskRow(task: t),
      ],
      if (hasFleet && visible.isNotEmpty) _FleetSectionLabel(tr('全部任务')),
    ];
    if (visible.isEmpty && fleetRows.isEmpty) {
      return EmptyState(
          icon: Icons.task_alt_outlined, title: tr('这一类暂无任务'), hint: tr('换个分类看看'));
    }
    return ListView.separated(
      itemCount: fleetRows.length + visible.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (context, index) {
        if (index < fleetRows.length) return fleetRows[index];
        final task = visible[index - fleetRows.length];
        return _TaskListItem(
          task: task,
          selecting: _selecting,
          selected: _selected.contains(task.taskId),
          onSelect: (bool? v) => setState(() {
            if (v == true) {
              _selected.add(task.taskId);
            } else {
              _selected.remove(task.taskId);
            }
          }),
          onArchive: () => _archiveOne(task, !task.isArchived),
          onDelete: () => _deleteOne(task),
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

enum _TaskFilter {
  open,
  submitted,
  working,
  completed,
  failed,
  cancelled,
  archived,
  all;

  String get label => switch (this) {
        _TaskFilter.open => tr('未完成'),
        _TaskFilter.submitted => tr('待处理'),
        _TaskFilter.working => tr('进行中'),
        _TaskFilter.completed => tr('已完成'),
        _TaskFilter.failed => tr('失败'),
        _TaskFilter.cancelled => tr('已取消'),
        _TaskFilter.archived => tr('已归档'),
        _TaskFilter.all => tr('全部'),
      };
}

class _FleetSectionLabel extends StatelessWidget {
  const _FleetSectionLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: AppSpacing.xs),
      child: Text(text, style: Theme.of(context).textTheme.labelMedium),
    );
  }
}

/// P0 舰队任务一行: 状态、持有人与当前尝试、租约到期。只读。
class _FleetTaskRow extends StatelessWidget {
  const _FleetTaskRow({required this.task, this.onReview, this.reviewing = false});

  final FleetTask task;
  final void Function(FleetTask, bool)? onReview;

  /// P4: 验收在途 (单卡或批量) 时行按钮禁用。
  final bool reviewing;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final String holder = task.holder == null
        ? (task.assignee == null ? tr('持有人: 无 · ') : trf('待接手: {0} · ', <Object?>[task.assignee]))
        : trf('持有人: {0} · {1} · ', <Object?>[task.holder, task.currentAttempt ?? '-']);
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    task.title.isEmpty ? task.taskId : task.title,
                    style: theme.textTheme.titleMedium,
                  ),
                ),
                Chip(
                    label: Text(task.statusLabel ??
                        fleetTaskStatusLabel(task.status))),
              ],
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(
              trf('舰队 {0} · {1}{2}', <Object?>[task.taskId, holder, fleetLeaseText(task.leaseExpires)]),
              style: theme.textTheme.bodySmall,
            ),
            if (task.leaseExpires != null)
              Text(
                trf('租约到期: {0}', <Object?>[task.leaseExpires!.toLocal().toString().substring(0, 16)]),
                style: theme.textTheme.bodySmall,
              ),
            if (task.dispatcher != null || task.reviewer != null)
              Text(
                trf('派单: {0} · 验收: {1}', <Object?>[task.dispatcher ?? '-', task.reviewer ?? '-']),
                style: theme.textTheme.bodySmall,
              ),
            if (task.status == 'in_review' &&
                onReview != null &&
                task.ownerCanReview)
              Row(children: [
                FilledButton(
                    onPressed: reviewing ? null : () => onReview!(task, true),
                    child: Text(tr('验收通过'))),
                const SizedBox(width: AppSpacing.sm),
                OutlinedButton(
                    onPressed: reviewing ? null : () => onReview!(task, false),
                    child: Text(tr('退回'))),
              ])
            else if (task.status == 'in_review')
              Text(
                trf('等 {0} 验收',
                    <Object?>[task.reviewer ?? task.dispatcher ?? '-']),
                style: theme.textTheme.bodySmall,
              ),
            if (task.blocker.isNotEmpty && task.blocker != 'none')
              Text(trf('卡点: {0}', <Object?>[task.blocker]), style: theme.textTheme.bodySmall),
          ],
        ),
      ),
    );
  }
}

class _TaskListItem extends StatelessWidget {
  const _TaskListItem({
    required this.task,
    required this.onTap,
    this.selecting = false,
    this.selected = false,
    this.onSelect,
    this.onArchive,
    this.onDelete,
  });

  final TaskItem task;
  final VoidCallback onTap;
  final bool selecting;
  final bool selected;
  final ValueChanged<bool?>? onSelect;
  final VoidCallback? onArchive;
  final VoidCallback? onDelete;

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
                  if (selecting)
                    Checkbox(value: selected, onChanged: onSelect),
                  Expanded(
                    child: Text(task.title,
                        style: Theme.of(context).textTheme.titleMedium),
                  ),
                  Chip(
                      label: Text(task.isArchived
                          ? tr('已归档')
                          : task.statusLabel)),
                  PopupMenuButton<String>(
                    onSelected: (String v) {
                      if (v == 'archive') onArchive?.call();
                      if (v == 'delete') onDelete?.call();
                    },
                    itemBuilder: (_) => [
                      PopupMenuItem<String>(
                        value: 'archive',
                        child: Text(task.isArchived ? tr('取消归档') : tr('归档')),
                      ),
                      PopupMenuItem<String>(
                        value: 'delete',
                        child: Text(tr('删除')),
                      ),
                    ],
                  ),
                ],
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(trf('任务ID: {0}', <Object?>[task.taskId]),
                  style: Theme.of(context).textTheme.bodySmall),
              Text('Agent: ${task.agentId}',
                  style: Theme.of(context).textTheme.bodySmall),
              Text(trf('重试次数: {0}', <Object?>[task.attemptCount]),
                  style: Theme.of(context).textTheme.bodySmall),
              if (task.failureReason != null && task.failureReason!.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.xs),
                  child: Text(
                    trf('失败原因: {0}', <Object?>[task.failureReason]),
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

/// 下拉框选项: agent_id 安全转字符串, 空的跳过, 重复 id 以第一个为准, name 取不到时用 id。
List<MapEntry<String, String>> _agentOptions(
    List<Map<String, dynamic>> agents) {
  final Map<String, String> out = <String, String>{};
  for (final Map<String, dynamic> agent in agents) {
    final String? id = agent['agent_id']?.toString();
    if (id == null || id.isEmpty || out.containsKey(id)) continue;
    final String? name = agent['name']?.toString();
    final String label = (name == null || name.isEmpty) ? id : name;
    final String? blocked =
        assignmentBlockReason(agent['status']?.toString() ?? '');
    final List<dynamic> caps =
        agent['capabilities'] as List<dynamic>? ?? <dynamic>[];
    final Map<String, dynamic>? q =
        agent['quota'] as Map<String, dynamic>?;
    final String extra = <String>[
      if (caps.isNotEmpty) trf('能力: {0}', <Object?>[caps.join('/')]),
      if (q != null && q['quota_remaining_cents'] != null)
        trf('额度剩 {0} 分', <Object?>[q['quota_remaining_cents']]),
      if (q != null && q['can_accept'] == false)
        trf('不可接活: {0}', <Object?>[q['accept_block_reason'] ?? tr('额度不足')]),
    ].join(' · ');
    final String full = extra.isEmpty ? label : '$label ($extra)';
    out[id] = blocked == null ? full : '$full ($blocked)';
  }
  return out.entries.toList();
}

class _NewTaskDialog extends StatefulWidget {
  const _NewTaskDialog({required this.agents, this.defaultAgentId});

  final List<Map<String, dynamic>> agents;
  final String? defaultAgentId;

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
    final List<MapEntry<String, String>> options = _agentOptions(widget.agents);
    final bool slotActive = options
        .any((MapEntry<String, String> o) => o.key == widget.defaultAgentId);
    bool blocked(String id) => widget.agents.any((Map<String, dynamic> a) =>
        a['agent_id']?.toString() == id &&
        assignmentBlockReason(a['status']?.toString() ?? '') != null);
    if (slotActive && !blocked(widget.defaultAgentId!)) {
      _selectedAgentId = widget.defaultAgentId;
    } else {
      for (final MapEntry<String, String> o in options) {
        if (!blocked(o.key)) {
          _selectedAgentId = o.key;
          break;
        }
      }
      _selectedAgentId ??= options.isEmpty ? null : options.first.key;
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
    if (widget.agents.isEmpty) {
      return AlertDialog(
        title: Text(tr('新建任务')),
        content: Text(tr('还没有连接 agent, 先连接一个再派任务')),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: Text(tr('取消')),
          ),
          FilledButton(
            onPressed: null,
            child: Text(tr('创建并派发')),
          ),
        ],
      );
    }
    return AlertDialog(
      title: Text(tr('新建任务')),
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
                  // suspended 标签带拦截原因较长, 不展开会溢出。
                  isExpanded: true,
                  initialValue: _selectedAgentId,
                  decoration: InputDecoration(labelText: tr('指派给')),
                  items: <DropdownMenuItem<String>>[
                    for (final MapEntry<String, String> o
                        in _agentOptions(widget.agents))
                      DropdownMenuItem<String>(
                          value: o.key, child: Text(o.value)),
                  ],
                  onChanged: (value) =>
                      setState(() => _selectedAgentId = value),
                  validator: (value) {
                    if (value == null || value.isEmpty) return tr('请选择 Agent');
                    for (final Map<String, dynamic> a in widget.agents) {
                      if (a['agent_id']?.toString() == value) {
                        final String? blocked = assignmentBlockReason(
                            a['status']?.toString() ?? '');
                        if (blocked != null) return blocked;
                        final Map<String, dynamic>? q =
                            a['quota'] as Map<String, dynamic>?;
                        if (q != null && q['can_accept'] == false) {
                          return tr('额度不足/不可接活: ') +
                              trf('{0}, ', <Object?>[q['accept_block_reason'] ?? tr('额度已用完')]) +
                              tr('换个成员或先调额度');
                        }
                        return null;
                      }
                    }
                    return null;
                  },
                ),
                const SizedBox(height: AppSpacing.md),
                TextFormField(
                  controller: _titleController,
                  decoration: InputDecoration(labelText: tr('任务标题')),
                  validator: (value) =>
                      (value == null || value.trim().isEmpty) ? tr('请输入标题') : null,
                ),
                const SizedBox(height: AppSpacing.md),
                DropdownButtonFormField<String>(
                  initialValue: _taskClass,
                  decoration: InputDecoration(labelText: tr('任务类别')),
                  items: [
                    DropdownMenuItem(value: 'REQUIRED', child: Text(tr('必需'))),
                    DropdownMenuItem(
                        value: 'NON_ESSENTIAL', child: Text(tr('非必需'))),
                  ],
                  onChanged: (value) {
                    if (value != null) setState(() => _taskClass = value);
                  },
                ),
                const SizedBox(height: AppSpacing.md),
                TextFormField(
                  controller: _bodyController,
                  decoration: InputDecoration(labelText: tr('任务正文')),
                  maxLines: 5,
                  validator: (value) => (value == null || value.trim().isEmpty)
                      ? tr('请输入任务正文')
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
          child: Text(tr('取消')),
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
          child: Text(tr('创建并派发')),
        ),
      ],
    );
  }
}
