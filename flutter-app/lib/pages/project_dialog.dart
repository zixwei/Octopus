import 'package:flutter/material.dart';

import '../core/models.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../core/l10n.dart';

/// 项目编辑弹窗返回值。
class ProjectFormResult {
  const ProjectFormResult({
    required this.name,
    required this.description,
    required this.agentIds,
    this.deleteRequested = false,
  });

  final String name;
  final String description;
  final List<String> agentIds;
  final bool deleteRequested;
}

/// 项目快速派单弹窗返回值。
class ProjectTaskFormResult {
  const ProjectTaskFormResult({
    required this.agentId,
    required this.title,
    required this.body,
  });

  final String agentId;
  final String title;
  final String body;
}

/// 新建或编辑自定义项目及其 Agent 成员列表。
Future<ProjectFormResult?> showProjectEditorDialog(
  BuildContext context, {
  ProjectItem? existing,
  required List<Agent> allAgents,
}) {
  return showDialog<ProjectFormResult>(
    context: context,
    builder: (BuildContext context) => _ProjectEditorDialog(
      existing: existing,
      allAgents: allAgents,
    ),
  );
}

class _ProjectEditorDialog extends StatefulWidget {
  const _ProjectEditorDialog({
    required this.existing,
    required this.allAgents,
  });

  final ProjectItem? existing;
  final List<Agent> allAgents;

  @override
  State<_ProjectEditorDialog> createState() => _ProjectEditorDialogState();
}

class _ProjectEditorDialogState extends State<_ProjectEditorDialog> {
  late final TextEditingController _nameCtrl;
  late final TextEditingController _descCtrl;
  late final Set<String> _selectedIds;
  String? _error;

  @override
  void initState() {
    super.initState();
    _nameCtrl = TextEditingController(text: widget.existing?.name ?? '');
    _descCtrl = TextEditingController(text: widget.existing?.description ?? '');
    _selectedIds = Set<String>.from(
      widget.existing?.memberAgentIds ?? const <String>[],
    );
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    _descCtrl.dispose();
    super.dispose();
  }

  void _save() {
    final String name = _nameCtrl.text.trim();
    if (name.isEmpty) {
      setState(() => _error = tr('请输入项目名称'));
      return;
    }
    Navigator.of(context).pop(ProjectFormResult(
      name: name,
      description: _descCtrl.text.trim(),
      agentIds: _selectedIds.toList(),
    ));
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final bool isEdit = widget.existing != null;
    return AlertDialog(
      title: Text(isEdit ? tr('编辑项目与成员') : tr('新建项目')),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              TextField(
                key: const Key('project-name-input'),
                controller: _nameCtrl,
                autofocus: !isEdit,
                decoration: InputDecoration(
                  labelText: tr('项目名称'),
                  hintText: tr('例如：Octopus 更新维护、YPP 项目、X 项目'),
                  errorText: _error,
                ),
              ),
              const SizedBox(height: AppSpacing.md),
              TextField(
                key: const Key('project-desc-input'),
                controller: _descCtrl,
                maxLines: 2,
                decoration: InputDecoration(
                  labelText: tr('项目简介（可选）'),
                  hintText: tr('简述项目目标或协作范围'),
                ),
              ),
              const SizedBox(height: AppSpacing.md),
              Row(
                children: <Widget>[
                  Text(
                    trf('项目成员（已选 {0} 位）', <Object?>[_selectedIds.length]),
                    style: theme.textTheme.titleSmall,
                  ),
                  const Spacer(),
                  TextButton(
                    onPressed: () => setState(() {
                      _selectedIds.addAll(
                        widget.allAgents.map((Agent a) => a.agentId),
                      );
                    }),
                    child: Text(tr('全选')),
                  ),
                  TextButton(
                    onPressed: () => setState(() => _selectedIds.clear()),
                    child: Text(tr('清空')),
                  ),
                ],
              ),
              const SizedBox(height: AppSpacing.xs),
              if (widget.allAgents.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: AppSpacing.sm),
                  child: Text(
                    tr('当前暂无已连接 Agent，可先建项目，后续随时编辑添加成员。'),
                    style: theme.textTheme.labelMedium,
                  ),
                )
              else
                ConstrainedBox(
                  constraints: const BoxConstraints(maxHeight: 220),
                  child: ListView.builder(
                    shrinkWrap: true,
                    itemCount: widget.allAgents.length,
                    itemBuilder: (BuildContext context, int i) {
                      final Agent a = widget.allAgents[i];
                      final bool checked = _selectedIds.contains(a.agentId);
                      return CheckboxListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        value: checked,
                        title: AgentIdentityRow(
                          name: a.displayName,
                          product: a.product,
                        ),
                        subtitle: a.role.isNotEmpty
                            ? Text(a.role,
                                maxLines: 1, overflow: TextOverflow.ellipsis)
                            : null,
                        onChanged: (bool? v) {
                          setState(() {
                            if (v == true) {
                              _selectedIds.add(a.agentId);
                            } else {
                              _selectedIds.remove(a.agentId);
                            }
                          });
                        },
                      );
                    },
                  ),
                ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        if (isEdit)
          TextButton(
            onPressed: () => Navigator.of(context).pop(ProjectFormResult(
              name: widget.existing!.name,
              description: widget.existing!.description,
              agentIds: widget.existing!.memberAgentIds,
              deleteRequested: true,
            )),
            style: TextButton.styleFrom(foregroundColor: AppColors.error),
            child: Text(tr('删除项目')),
          ),
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          key: const Key('project-save-button'),
          onPressed: _save,
          child: Text(isEdit ? tr('保存更改') : tr('创建项目')),
        ),
      ],
    );
  }
}


/// 已建项目更名弹窗。返回修剪后的新名称；取消或未改动返回 null。
Future<String?> showProjectRenameDialog(
  BuildContext context, {
  required ProjectItem project,
}) {
  return showDialog<String>(
    context: context,
    builder: (BuildContext context) => _ProjectRenameDialog(project: project),
  );
}

class _ProjectRenameDialog extends StatefulWidget {
  const _ProjectRenameDialog({required this.project});

  final ProjectItem project;

  @override
  State<_ProjectRenameDialog> createState() => _ProjectRenameDialogState();
}

class _ProjectRenameDialogState extends State<_ProjectRenameDialog> {
  late final TextEditingController _nameCtrl;
  String? _error;

  @override
  void initState() {
    super.initState();
    _nameCtrl = TextEditingController(text: widget.project.name);
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  void _save() {
    final String name = _nameCtrl.text.trim();
    if (name.isEmpty) {
      setState(() => _error = tr('请输入项目名称'));
      return;
    }
    if (name.length > 120) {
      setState(() => _error = tr('项目名称不能超过 120 个字符'));
      return;
    }
    Navigator.of(context).pop(name == widget.project.name ? null : name);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(tr('项目更名')),
      content: SizedBox(
        width: 400,
        child: TextField(
          key: const Key('project-rename-input'),
          controller: _nameCtrl,
          autofocus: true,
          maxLength: 120,
          decoration: InputDecoration(
            labelText: tr('项目名称'),
            errorText: _error,
          ),
          onSubmitted: (_) => _save(),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          key: const Key('project-rename-save-button'),
          onPressed: _save,
          child: Text(tr('保存新名称')),
        ),
      ],
    );
  }
}

/// 在项目看板内快速发布项目任务（默认限定本项目成员）。
Future<ProjectTaskFormResult?> showProjectQuickTaskDialog(
  BuildContext context, {
  required ProjectItem? project,
  required List<Agent> candidateAgents,
}) {
  return showDialog<ProjectTaskFormResult>(
    context: context,
    builder: (BuildContext context) => _ProjectQuickTaskDialog(
      project: project,
      candidateAgents: candidateAgents,
    ),
  );
}

class _ProjectQuickTaskDialog extends StatefulWidget {
  const _ProjectQuickTaskDialog({
    required this.project,
    required this.candidateAgents,
  });

  final ProjectItem? project;
  final List<Agent> candidateAgents;

  @override
  State<_ProjectQuickTaskDialog> createState() =>
      _ProjectQuickTaskDialogState();
}

class _ProjectQuickTaskDialogState extends State<_ProjectQuickTaskDialog> {
  final TextEditingController _titleCtrl = TextEditingController();
  final TextEditingController _bodyCtrl = TextEditingController();
  String? _selectedAgentId;
  String? _error;

  @override
  void initState() {
    super.initState();
    if (widget.candidateAgents.isNotEmpty) {
      _selectedAgentId = widget.candidateAgents.first.agentId;
    }
  }

  @override
  void dispose() {
    _titleCtrl.dispose();
    _bodyCtrl.dispose();
    super.dispose();
  }

  void _submit() {
    final String title = _titleCtrl.text.trim();
    if (_selectedAgentId == null || _selectedAgentId!.isEmpty) {
      setState(() => _error = tr('请先选择接收任务的 Agent 成员'));
      return;
    }
    if (title.isEmpty) {
      setState(() => _error = tr('请输入任务标题'));
      return;
    }
    Navigator.of(context).pop(ProjectTaskFormResult(
      agentId: _selectedAgentId!,
      title: title,
      body: _bodyCtrl.text.trim(),
    ));
  }

  @override
  Widget build(BuildContext context) {
    final String projName = widget.project?.name ?? tr('全局工作台');
    return AlertDialog(
      title: Text(trf('发布任务 · {0}', <Object?>[projName])),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            DropdownButtonFormField<String>(
              key: const Key('project-task-agent-dropdown'),
              initialValue: _selectedAgentId,
              decoration: InputDecoration(labelText: tr('指派给成员')),
              items: widget.candidateAgents
                  .map((Agent a) => DropdownMenuItem<String>(
                        value: a.agentId,
                        child: AgentIdentityRow(
                          name: a.displayName,
                          product: a.product,
                        ),
                      ))
                  .toList(),
              onChanged: (String? v) => setState(() => _selectedAgentId = v),
            ),
            const SizedBox(height: AppSpacing.md),
            TextField(
              key: const Key('project-task-title-input'),
              controller: _titleCtrl,
              autofocus: true,
              decoration: InputDecoration(
                labelText: tr('任务标题'),
                hintText: tr('一句话说明目标'),
                errorText: _error,
              ),
            ),
            const SizedBox(height: AppSpacing.md),
            TextField(
              key: const Key('project-task-body-input'),
              controller: _bodyCtrl,
              maxLines: 3,
              decoration: InputDecoration(
                labelText: tr('详细要求（可选）'),
                hintText: tr('补充交付物与验收标准'),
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
          key: const Key('project-task-submit-button'),
          onPressed: _submit,
          child: Text(tr('发布任务')),
        ),
      ],
    );
  }
}
