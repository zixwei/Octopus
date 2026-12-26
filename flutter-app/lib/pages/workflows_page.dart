import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import 'agents_page.dart' show isDisplayMember;
import 'task_detail_page.dart';
import '../core/l10n.dart';

/// 工作流看板 (workflow-spec-v0.1 §5)。
///
/// 一屏只读查看: run 列表、当前步、卡在哪步及原因、每步状态、预算剩余、产物链接、
/// 验收结果。只被动查询: 进页面查一次, 点「刷新」再查; 不轮询、不推送、不发日报。
/// 推进、验收、预算护栏全部在 Hub; 新建运行只把目标和角色绑定交给 Hub,
/// 本页不持有也不传任何密钥。
class WorkflowsPage extends ConsumerStatefulWidget {
  const WorkflowsPage({super.key, this.visitGeneration = 0});

  /// 顶层导航 visit 代际 (壳层切回本页时 +1): 保活后切回靠
  /// didUpdateWidget 察觉代际变化静默重拉, 不转圈不丢 State。
  final int visitGeneration;

  @override
  ConsumerState<WorkflowsPage> createState() => _WorkflowsPageState();
}

class _WorkflowsPageState extends ConsumerState<WorkflowsPage> {
  List<WorkflowRun> _runs = <WorkflowRun>[];
  List<WorkflowTemplate> _templates = <WorkflowTemplate>[];
  bool _loading = true;
  String? _error;
  String? _expandedRunId;
  int _loadSeq = 0;
  bool _hasLoaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(WorkflowsPage oldWidget) {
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
      final ApiClient client = ref.read(apiClientProvider);
      final List<WorkflowRun> runs = await client.listWorkflowRuns();
      final List<WorkflowTemplate> templates = await client.listWorkflows();
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _runs = runs;
        _templates = templates;
        _loading = false;
        _error = null;
        _hasLoaded = true;
      });
    } catch (e) {
      if (!mounted || seq != _loadSeq) return;
      setState(() {
        _loading = false;
        // 静默重拉失败保留旧看板, 不进错误屏。
        if (!silent || !_hasLoaded) {
          _error = e is ApiException ? e.message : tr('加载工作流失败');
        }
      });
    }
  }

  /// 一键加模板: 点模板卡片的「用这个模板」, 对话框预选该模板,
  /// 目标和角色绑定仍可改, 确认后才建运行。
  Future<void> _startRunFromTemplate(WorkflowTemplate template) =>
      _startRun(preselected: template);

  Future<void> _startRun({WorkflowTemplate? preselected}) async {
    List<Agent> agents;
    try {
      agents = await ref.read(apiClientProvider).listAgents();
    } catch (e) {
      if (!mounted) return;
      _toast(e is ApiException ? e.message : tr('加载 Agent 列表失败'));
      return;
    }
    if (!mounted) return;
    final List<Agent> active =
        agents
            .where((Agent a) => a.status == 'Active' && isDisplayMember(a))
            .toList();
    final _StartRunRequest? request = await showDialog<_StartRunRequest>(
      context: context,
      builder: (BuildContext dialogContext) => _StartRunDialog(
        templates: _templates,
        agents: active,
        initialWorkflowId: preselected?.workflowId,
      ),
    );
    if (request == null || !mounted) return;
    await _submit(request);
  }

  /// 提交新建运行。失败时可「重试」, 重试沿用同一个幂等键, Hub 不会建第二个 run。
  Future<void> _submit(_StartRunRequest request) async {
    try {
      final WorkflowRun run = await ref.read(apiClientProvider).createWorkflowRun(
            request.workflowId,
            <String, dynamic>{
              'goal': request.goal,
              'agents': request.agents,
              'client_idempotency_key': request.idempotencyKey,
            },
          );
      if (!mounted) return;
      setState(() => _expandedRunId = run.runId);
      await _load(silent: true);
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(e is ApiException ? e.message : tr('新建运行失败')),
          action: SnackBarAction(
            label: tr('重试'),
            onPressed: () => _submit(request),
          ),
        ),
      );
    }
  }

  /// 选模板文件 (.json/.txt), 读文本后走与粘贴相同的导入路。
  Future<String?> _pickTemplateFile() async {
    final FilePickerResult? picked;
    try {
      picked = await FilePicker.platform.pickFiles(
        allowMultiple: false,
        withData: true,
        type: FileType.custom,
        allowedExtensions: <String>['json', 'txt'],
      );
    } catch (_) {
      if (mounted) _toast(tr('无法打开文件选择'));
      return null;
    }
    if (picked == null || picked.files.isEmpty) return null;
    final List<int>? bytes = picked.files.single.bytes;
    if (bytes == null) {
      if (mounted) _toast(tr('读不到文件内容, 未添加'));
      return null;
    }
    try {
      return utf8.decode(bytes);
    } catch (_) {
      if (mounted) _toast(tr('文件不是文本, 未添加'));
      return null;
    }
  }

  /// 添加模板: 粘贴 JSON 或选文件, 一键进列表 (同一条导入路)。
  Future<void> _addTemplate() async {
    final TextEditingController controller = TextEditingController();
    final String? text = await showDialog<String>(
      context: context,
      builder: (BuildContext dialogContext) => AlertDialog(
        title: Text(tr('添加模板')),
        content: TextField(
          controller: controller,
          maxLines: 10,
          decoration: InputDecoration(
            hintText: tr('粘贴模板 JSON: {"name": "...", "steps": [{"name": "...", "role": "maker", "prompt": "...", "checklist": ["..."]}]}'),
          ),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: Text(tr('取消')),
          ),
          OutlinedButton(
            onPressed: () async {
              final String? picked = await _pickTemplateFile();
              if (picked != null && dialogContext.mounted) {
                Navigator.pop(dialogContext, picked);
              }
            },
            child: Text(tr('选文件')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text),
            child: Text(tr('添加')),
          ),
        ],
      ),
    );
    if (text == null || text.trim().isEmpty || !mounted) return;
    try {
      final dynamic decoded = jsonDecode(text);
      if (decoded is! Map) throw FormatException(tr('模板须是 JSON 对象'));
      await ref.read(apiClientProvider).addWorkflowTemplate(
            Map<String, dynamic>.from(decoded),
          );
      await _load(silent: true);
      _toast(tr('模板已添加'));
    } catch (e) {
      _toast(e is ApiException ? e.message : tr('模板格式不对, 未添加'));
    }
  }

  Future<void> _deleteTemplate(WorkflowTemplate template) async {
    try {
      await ref
          .read(apiClientProvider)
          .deleteWorkflowTemplate(template.workflowId);
      await _load(silent: true);
    } catch (e) {
      _toast(e is ApiException ? e.message : tr('删除模板失败'));
    }
  }

  void _toast(String message) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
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
              title: tr('工作流'),
              subtitle: tr('查看工作流运行进度, 点右上角刷新看最新状态。'),
              actions: <Widget>[
                IconButton(
                  tooltip: tr('刷新'),
                  onPressed: _loading ? null : () => _load(),
                  icon: const Icon(Icons.refresh),
                ),
                OutlinedButton(
                  onPressed: _loading ? null : _addTemplate,
                  child: Text(tr('添加模板')),
                ),
                const SizedBox(width: AppSpacing.sm),
                FilledButton(
                  onPressed: _loading || _templates.isEmpty ? null : _startRun,
                  child: Text(tr('+ 新建运行')),
                ),
              ],
            ),
            const SizedBox(height: AppSpacing.md),
            if (!_loading && _error == null && _templates.isNotEmpty) ...<Widget>[
              _buildTemplateStrip(theme),
              const SizedBox(height: AppSpacing.md),
            ],
            Expanded(child: _buildBody(theme)),
          ],
        ),
      ),
    );
  }

  /// 模板一键添加区: 每张卡一个模板, 点「用这个模板」预选打开新建对话框。
  Widget _buildTemplateStrip(ThemeData theme) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(tr('模板（一键添加）'), style: theme.textTheme.titleSmall),
        const SizedBox(height: AppSpacing.sm),
        Wrap(
          spacing: AppSpacing.sm,
          runSpacing: AppSpacing.sm,
          children: <Widget>[
            for (final WorkflowTemplate template in _templates)
              Card(
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(AppRadius.md),
                ),
                child: Padding(
                  padding: const EdgeInsets.all(AppSpacing.md),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: <Widget>[
                      Text(template.name, style: theme.textTheme.titleSmall),
                      const SizedBox(height: AppSpacing.xs),
                      Text(
                        template.steps
                            .map(
                              (WorkflowStepDef s) =>
                                  s.paid ? trf('{0}（付费）', <Object?>[s.name]) : s.name,
                            )
                            .join(' -> '),
                        style: theme.textTheme.bodySmall,
                      ),
                      if (template.hasPaidSteps)
                        Padding(
                          padding: const EdgeInsets.only(top: AppSpacing.xs),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: <Widget>[
                              Icon(
                                Icons.warning_amber_outlined,
                                size: 16,
                                color: theme.colorScheme.error,
                              ),
                              const SizedBox(width: AppSpacing.xs),
                              Flexible(
                                child: Text(
                                  tr('含付费步骤: ') +
                                  '${template.paidSteps.map((WorkflowStepDef s) => s.name).join(listSeparator)}' +
                                  tr(' · 执行前需批准'),
                                  style: theme.textTheme.bodySmall?.copyWith(
                                    color: theme.colorScheme.error,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      const SizedBox(height: AppSpacing.sm),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: <Widget>[
                          FilledButton.tonal(
                            onPressed: () => _startRunFromTemplate(template),
                            child: Text(tr('用这个模板')),
                          ),
                          if (template.isUserTemplate)
                            IconButton(
                              tooltip: tr('删除模板'),
                              onPressed: () => _deleteTemplate(template),
                              icon: const Icon(Icons.delete_outline),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ],
    );
  }

  Widget _buildBody(ThemeData theme) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(
              onPressed: () => _load(),
              child: Text(tr('重试')),
            ),
          ],
        ),
      );
    }
    if (_runs.isEmpty) {
      return EmptyState(icon: Icons.account_tree_outlined, title: tr('还没有工作流运行'), hint: tr('点右上角新建运行, 进度会显示在这里'));
    }
    return ListView.separated(
      itemCount: _runs.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (BuildContext context, int index) =>
          _buildRunCard(theme, _runs[index]),
    );
  }

  Widget _buildRunCard(ThemeData theme, WorkflowRun run) {
    final bool expanded = _expandedRunId == run.runId;
    final WorkflowStepRun? current = run.currentStep;
    final String stuck = run.statusReason ?? '';
    final bool blocked = run.status == 'failed' || run.status == 'needs_approval';
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            InkWell(
              onTap: () => setState(() {
                _expandedRunId = expanded ? null : run.runId;
              }),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(run.workflowName, style: theme.textTheme.titleMedium),
                        const SizedBox(height: AppSpacing.xs),
                        Text(run.goal, style: theme.textTheme.bodySmall),
                      ],
                    ),
                  ),
                  Chip(
                    label: Text(
                      runStatusLabel(run.status, currentStepStatus: current?.status),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: AppSpacing.xs),
            if (current != null)
              Text(
                trf('当前步: 第 {0}/{1} 步「{2}」', <Object?>[current.order, run.steps.length, current.name]) +
                ' · ${stepStatusLabel(current.status)}',
                style: theme.textTheme.bodyMedium,
              ),
            if (stuck.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: AppSpacing.xs),
                child: Text(
                  blocked ? trf('卡点: {0}', <Object?>[stuck]) : stuck,
                  style: blocked
                      ? TextStyle(color: theme.colorScheme.error)
                      : theme.textTheme.bodySmall,
                ),
              ),
            Padding(
              padding: const EdgeInsets.only(top: AppSpacing.xs),
              child: Text(_budgetLine(run.budget), style: theme.textTheme.bodySmall),
            ),
            if (expanded) ...<Widget>[
              const SizedBox(height: AppSpacing.sm),
              const Divider(),
              for (final WorkflowStepRun step in run.steps) _buildStep(theme, step),
              Text('run: ${run.runId}', style: theme.textTheme.labelSmall),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildStep(ThemeData theme, WorkflowStepRun step) {
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.sm),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '${step.order}. ${step.name} · ${stepStatusLabel(step.status)}' +
            trf(' · {0} · 第 {1}/{2} 次', <Object?>[step.agentId, step.attempt, step.maxAttempts]),
            style: theme.textTheme.titleSmall,
          ),
          if (step.reviewerAgentId != null && step.reviewerAgentId!.isNotEmpty)
            Text(
              trf('复核: {0}', <Object?>[step.reviewerAgentId]),
              style: theme.textTheme.bodySmall,
            ),
          if (step.failureReason != null && step.failureReason!.isNotEmpty)
            Text(
              trf('原因: {0}', <Object?>[step.failureReason]),
              style: TextStyle(color: theme.colorScheme.error),
            ),
          if (step.reviewStatus == 'pending')
            Text(
              tr('验收: 机械验收通过, 等待复核'),
              style: theme.textTheme.bodySmall,
            )
          else if (step.acceptancePassed != null)
            Text(
              step.acceptancePassed! ? tr('验收: 通过') : tr('验收: 未通过'),
              style: theme.textTheme.bodySmall,
            ),
          for (final WorkflowChecklistResult c in step.checklist)
            Text(
              '${c.passed ? '✓' : '✗'} ${c.item}${c.note.isEmpty ? '' : ' (${c.note})'}',
              style: theme.textTheme.bodySmall,
            ),
          for (final WorkflowArtifactLink a in step.artifacts)
            Row(
              children: <Widget>[
                Expanded(
                  child: SelectableText(
                    trf('产物 {0} · sha256 {1}', <Object?>[a.link, _shortSha(a.sha256)]),
                    style: theme.textTheme.bodySmall,
                  ),
                ),
                TextButton(
                  onPressed: () => _openTask(a.taskId),
                  child: Text(tr('打开任务')),
                ),
              ],
            ),
          if (step.artifacts.isEmpty && step.currentTaskId != null)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => _openTask(step.currentTaskId!),
                child: Text(tr('打开任务')),
              ),
            ),
        ],
      ),
    );
  }

  Future<void> _openTask(String taskId) async {
    if (taskId.isEmpty) return;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => TaskDetailPage(taskId: taskId),
      ),
    );
  }
}

String _shortSha(String sha) => sha.length > 12 ? '${sha.substring(0, 12)}…' : sha;

String _budgetLine(BudgetSummary? budget) {
  if (budget == null) return tr('预算: -');
  final int? remaining = budget.remainingCents;
  if (budget.limitCents == null || remaining == null) {
    return trf('预算: 未设限额 · 已用 {0}', <Object?>[_usd(budget.usageCents)]);
  }
  return trf('预算剩余 {0} / 限额 {1}', <Object?>[_usd(remaining), _usd(budget.limitCents!)]);
}

String _usd(int cents) {
  final String sign = cents < 0 ? '-' : '';
  final int abs = cents.abs();
  return '$sign\$${abs ~/ 100}.${(abs % 100).toString().padLeft(2, '0')}';
}

/// run 状态的中文标签; 未知值原样显示, 不编造含义。
/// run 停在 needs_approval 且当前步在等复核时显示「等待复核」。
String runStatusLabel(String status, {String? currentStepStatus}) {
  switch (status) {
    case 'running':
      return tr('进行中');
    case 'completed':
      return tr('已完成');
    case 'failed':
      return tr('已停止(失败)');
    case 'paused':
      return tr('已转人工');
    case 'needs_approval':
      return currentStepStatus == 'awaiting_review' ? tr('等待复核') : tr('等待审批');
    default:
      return status;
  }
}

/// 步骤状态的中文标签; 未知值原样显示。
String stepStatusLabel(String status) {
  switch (status) {
    case 'pending':
      return tr('未开始');
    case 'needs_approval':
      return tr('等待审批');
    case 'dispatched':
      return tr('执行中');
    case 'awaiting_review':
      return tr('等待复核');
    case 'passed':
      return tr('已通过');
    case 'failed':
      return tr('失败');
    default:
      return status;
  }
}

class _StartRunRequest {
  const _StartRunRequest({
    required this.workflowId,
    required this.goal,
    required this.agents,
    required this.idempotencyKey,
  });

  final String workflowId;
  final String goal;
  final Map<String, String> agents;
  final String idempotencyKey;
}

String _newIdempotencyKey() {
  final Random random = Random.secure();
  final String suffix = List<String>.generate(
    4,
    (_) => random.nextInt(1 << 16).toRadixString(16).padLeft(4, '0'),
  ).join();
  return 'wf-${DateTime.now().toUtc().microsecondsSinceEpoch}-$suffix';
}

Map<String, String> get _roleLabels => <String, String>{
  'researcher': tr('研究'),
  'producer': tr('产出'),
  'writer': tr('剧本'),
  'storyboard': tr('分镜'),
  'video': tr('视频'),
  'voice': tr('配音'),
  'planner': tr('需求拆解'),
  'coder': tr('编码'),
  'tester': tr('测试'),
  'outliner': tr('选题大纲'),
  'author': tr('成稿'),
  'illustrator': tr('配图'),
  'collector': tr('采集'),
  'analyst': tr('分析'),
  'reporter': tr('报告'),
  'triage': tr('问题归类'),
  'drafter': tr('回复草稿'),
  'followup': tr('跟进确认'),
  'reviewer': tr('复核'),
};

class _StartRunDialog extends StatefulWidget {
  const _StartRunDialog({
    required this.templates,
    required this.agents,
    this.initialWorkflowId,
  });

  final List<WorkflowTemplate> templates;
  final List<Agent> agents;

  /// 一键加模板时预选的模板 id; 为空或不在列表里时选第一个。
  final String? initialWorkflowId;

  @override
  State<_StartRunDialog> createState() => _StartRunDialogState();
}

class _StartRunDialogState extends State<_StartRunDialog> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _goalController = TextEditingController();
  late String _workflowId;
  final Map<String, String> _agents = <String, String>{};
  // 每次打开对话框生成一次; 同一次提交的重试沿用它。
  final String _idempotencyKey = _newIdempotencyKey();

  @override
  void initState() {
    super.initState();
    final String? initial = widget.initialWorkflowId;
    _workflowId = widget.templates.any(
      (WorkflowTemplate t) => t.workflowId == initial,
    )
        ? initial!
        : widget.templates.first.workflowId;
  }

  @override
  void dispose() {
    _goalController.dispose();
    super.dispose();
  }

  WorkflowTemplate get _template => widget.templates.firstWhere(
        (WorkflowTemplate t) => t.workflowId == _workflowId,
        orElse: () => widget.templates.first,
      );

  @override
  Widget build(BuildContext context) {
    final WorkflowTemplate template = _template;
    return AlertDialog(
      title: Text(tr('新建工作流运行')),
      content: SizedBox(
        width: 460,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                DropdownButtonFormField<String>(
                  initialValue: _workflowId,
                  decoration: InputDecoration(labelText: tr('模板')),
                  items: <DropdownMenuItem<String>>[
                    for (final WorkflowTemplate t in widget.templates)
                      DropdownMenuItem<String>(
                        value: t.workflowId,
                        child: Text(t.name),
                      ),
                  ],
                  onChanged: (String? value) {
                    if (value == null) return;
                    setState(() {
                      _workflowId = value;
                      _agents.clear();
                    });
                  },
                ),
                if (template.hasPaidSteps) ...<Widget>[
                  const SizedBox(height: AppSpacing.md),
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Icon(
                        Icons.warning_amber_outlined,
                        size: 18,
                        color: Theme.of(context).colorScheme.error,
                      ),
                      const SizedBox(width: AppSpacing.xs),
                      Expanded(
                        child: Text(
                          tr('付费步骤: ') +
                          template.paidSteps.map((WorkflowStepDef s) => trf('第 {0} 步「{1}」', <Object?>[s.order, s.name])).join(tr('、')) +
                          tr(' · 执行前需批准, 未批准不会执行。'),
                          style: Theme.of(context)
                              .textTheme
                              .bodySmall
                              ?.copyWith(
                                color: Theme.of(context).colorScheme.error,
                              ),
                        ),
                      ),
                    ],
                  ),
                ],
                const SizedBox(height: AppSpacing.md),
                TextFormField(
                  controller: _goalController,
                  decoration: InputDecoration(labelText: tr('一句话目标')),
                  maxLines: 2,
                  validator: (String? value) =>
                      (value == null || value.trim().isEmpty) ? tr('请输入目标') : null,
                ),
                const SizedBox(height: AppSpacing.md),
                if (widget.agents.isEmpty)
                  Text(tr('没有 Active 的 Agent, 无法绑定角色。')),
                for (final String role in template.roles)
                  Padding(
                    padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                    child: DropdownButtonFormField<String>(
                      key: ValueKey<String>('${template.workflowId}:$role'),
                      initialValue: _agents[role],
                      decoration: InputDecoration(
                        labelText: template.rolesReviewedBy(role).isEmpty
                            ? trf('{0} 由谁执行', <Object?>[_roleLabels[role] ?? role])
                            : trf('{0} 由谁负责', <Object?>[_roleLabels[role] ?? role]),
                      ),
                      items: <DropdownMenuItem<String>>[
                        for (final Agent a in widget.agents)
                          DropdownMenuItem<String>(
                            value: a.agentId,
                            child: AgentIdentityRow(name: a.displayName, product: a.product),
                          ),
                      ],
                      onChanged: (String? value) {
                        if (value != null) setState(() => _agents[role] = value);
                      },
                      validator: (String? value) {
                        if (value == null || value.isEmpty) return tr('请选择 Agent');
                        // 与 Hub 校验一致: 复核 Agent 不能复核自己执行的步骤。
                        final bool reviewsOwnStep = template
                            .rolesReviewedBy(role)
                            .any((String executor) => _agents[executor] == value);
                        return reviewsOwnStep ? tr('复核 Agent 不能是被复核步骤的执行 Agent') : null;
                      },
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: widget.agents.isEmpty
              ? null
              : () {
                  if (!(_formKey.currentState?.validate() ?? false)) return;
                  Navigator.of(context).pop(
                    _StartRunRequest(
                      workflowId: template.workflowId,
                      goal: _goalController.text.trim(),
                      agents: <String, String>{
                        for (final String role in template.roles) role: _agents[role]!,
                      },
                      idempotencyKey: _idempotencyKey,
                    ),
                  );
                },
          child: Text(tr('开始')),
        ),
      ],
    );
  }
}
