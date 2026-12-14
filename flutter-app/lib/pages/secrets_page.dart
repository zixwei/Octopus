import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/models.dart';
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';

/// 密钥库管理页 (docs/secret-vault.md): 新增 / 更新值 / 删除 /
/// 授权给哪些 agent。页面只显示密钥名字与授权名单, 从不显示原文 --
/// Hub 也不把原文发给管理端, 只有被授权的 agent 能取用。
class SecretsPage extends ConsumerStatefulWidget {
  const SecretsPage({super.key});

  @override
  ConsumerState<SecretsPage> createState() => _SecretsPageState();
}

class _SecretsPageState extends ConsumerState<SecretsPage> {
  List<SecretEntry> _secrets = const <SecretEntry>[];
  List<Agent> _agents = const <Agent>[];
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
      final ApiClient api = ref.read(apiClientProvider);
      final List<SecretEntry> secrets = await api.listSecrets();
      final List<Agent> agents = await api.listAgents();
      if (!mounted) return;
      setState(() {
        _secrets = secrets;
        _agents = agents;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = e is ApiException ? e.message : '密钥库加载失败, 点重试再试。';
      });
    }
  }

  String _agentLabel(String agentId) {
    for (final Agent agent in _agents) {
      if (agent.agentId == agentId) return agent.displayName;
    }
    return agentId;
  }

  String _formatTime(DateTime? time) {
    if (time == null) return '';
    final DateTime local = time.toLocal();
    String two(int v) => v.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} '
        '${two(local.hour)}:${two(local.minute)}';
  }

  void _showError(Object e) {
    if (!mounted) return;
    final String message =
        e is ApiException ? e.message : '操作失败, 请稍后重试。';
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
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
              title: '密钥库',
              subtitle: '密钥加密存在 Hub 里, 只显示名字; 只有你授权的成员能取用。',
              actions: <Widget>[
                IconButton(
                  tooltip: '刷新',
                  onPressed: _loading ? null : _load,
                  icon: const Icon(Icons.refresh),
                ),
                FilledButton.icon(
                  onPressed: _loading ? null : () => _openAddDialog(),
                  icon: const Icon(Icons.add),
                  label: const Text('新增密钥'),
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
            FilledButton(onPressed: _load, child: const Text('重试')),
          ],
        ),
      );
    }
    if (_secrets.isEmpty) {
      return const EmptyState(
        icon: Icons.key_outlined,
        title: '还没有密钥',
        hint: '点右上角「新增密钥」, 存好后授权给需要用的成员。',
      );
    }
    return ListView.separated(
      itemCount: _secrets.length,
      separatorBuilder: (BuildContext context, int index) =>
          const SizedBox(height: AppSpacing.sm),
      itemBuilder: (BuildContext context, int index) =>
          _buildSecretCard(theme, _secrets[index]),
    );
  }

  Widget _buildSecretCard(ThemeData theme, SecretEntry secret) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                const Icon(Icons.key_outlined, size: 20),
                const SizedBox(width: AppSpacing.sm),
                Expanded(
                  child: Text(secret.name,
                      style: theme.textTheme.titleMedium,
                      overflow: TextOverflow.ellipsis),
                ),
                if (secret.updatedAt != null)
                  Text('更新于 ${_formatTime(secret.updatedAt)}',
                      style: theme.textTheme.bodySmall),
              ],
            ),
            const SizedBox(height: AppSpacing.sm),
            if (secret.agentIds.isEmpty)
              Text('还没授权给任何成员, 谁都取不到。',
                  style: theme.textTheme.bodySmall)
            else
              Wrap(
                spacing: AppSpacing.sm,
                runSpacing: AppSpacing.xs,
                children: <Widget>[
                  for (final String agentId in secret.agentIds)
                    Chip(
                      avatar: const Icon(Icons.smart_toy_outlined, size: 16),
                      label: Text(_agentLabel(agentId)),
                    ),
                ],
              ),
            const SizedBox(height: AppSpacing.sm),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: <Widget>[
                TextButton(
                  onPressed: () => _openGrantsDialog(secret),
                  child: const Text('授权'),
                ),
                TextButton(
                  onPressed: () => _openUpdateValueDialog(secret),
                  child: const Text('更新值'),
                ),
                TextButton(
                  onPressed: () => _confirmDelete(secret),
                  child: Text('删除',
                      style: TextStyle(color: theme.colorScheme.error)),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  /// 成员勾选列表, 新增与授权两个对话框共用。
  Widget _agentCheckboxes(Set<String> selected, StateSetter setDialogState) {
    if (_agents.isEmpty) {
      return const Text('还没有接入的成员, 先在 Agents 页接入, 再回来授权。');
    }
    final bool allSelected =
        _agents.every((Agent a) => selected.contains(a.agentId));
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        CheckboxListTile(
          dense: true,
          contentPadding: EdgeInsets.zero,
          title: Text(allSelected ? '全不选' : '全选'),
          value: allSelected,
          onChanged: (bool? checked) {
            setDialogState(() {
              if (checked ?? false) {
                selected.addAll(_agents.map((Agent a) => a.agentId));
              } else {
                selected.clear();
              }
            });
          },
        ),
        const Divider(height: 1),
        for (final Agent agent in _agents)
          CheckboxListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            title: Text(agent.displayName),
            subtitle: agent.status == 'Active'
                ? null
                : Text('状态: ${agent.status}'),
            value: selected.contains(agent.agentId),
            onChanged: (bool? checked) {
              setDialogState(() {
                if (checked ?? false) {
                  selected.add(agent.agentId);
                } else {
                  selected.remove(agent.agentId);
                }
              });
            },
          ),
      ],
    );
  }

  Future<void> _openAddDialog() async {
    final TextEditingController nameController = TextEditingController();
    final TextEditingController valueController = TextEditingController();
    final Set<String> selected = <String>{};
    String? dialogError;
    bool saving = false;
    await showDialog<void>(
      context: context,
      builder: (BuildContext dialogContext) {
        return StatefulBuilder(
          builder: (BuildContext context, StateSetter setDialogState) {
            return AlertDialog(
              title: const Text('新增密钥'),
              content: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    TextField(
                      controller: nameController,
                      decoration: const InputDecoration(
                        labelText: '名字',
                        hintText: '如 groq-api-key',
                      ),
                    ),
                    const SizedBox(height: AppSpacing.sm),
                    TextField(
                      controller: valueController,
                      obscureText: true,
                      decoration: const InputDecoration(
                        labelText: '密钥内容',
                        hintText: '只写入, 存好后不再显示',
                      ),
                    ),
                    const SizedBox(height: AppSpacing.md),
                    const Text('授权给哪些成员取用'),
                    _agentCheckboxes(selected, setDialogState),
                    if (dialogError != null) ...<Widget>[
                      const SizedBox(height: AppSpacing.sm),
                      Text(dialogError!,
                          style: TextStyle(
                              color: Theme.of(context).colorScheme.error)),
                    ],
                  ],
                ),
              ),
              actions: <Widget>[
                TextButton(
                  onPressed:
                      saving ? null : () => Navigator.of(dialogContext).pop(),
                  child: const Text('取消'),
                ),
                FilledButton(
                  onPressed: saving
                      ? null
                      : () async {
                          final String name = nameController.text.trim();
                          if (!RegExp(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
                              .hasMatch(name)) {
                            setDialogState(() => dialogError =
                                '名字不合法: 用字母或数字开头, 只用字母、数字、点、下划线、连字符 (如 test-key)。');
                            return;
                          }
                          if (valueController.text.isEmpty) {
                            setDialogState(
                                () => dialogError = '密钥内容不能为空。');
                            return;
                          }
                          setDialogState(() {
                            saving = true;
                            dialogError = null;
                          });
                          try {
                            await ref.read(apiClientProvider).putSecret(
                                  name: name,
                                  value: valueController.text,
                                  agentIds: selected.toList(),
                                );
                            if (dialogContext.mounted) {
                              Navigator.of(dialogContext).pop();
                            }
                            await _load();
                          } catch (e) {
                            if (!dialogContext.mounted) return;
                            setDialogState(() {
                              saving = false;
                              dialogError = e is ApiException
                                  ? e.message
                                  : '保存失败, 请稍后重试。';
                            });
                          }
                        },
                  child: const Text('保存'),
                ),
              ],
            );
          },
        );
      },
    );
    // showDialog 的 Future 在 pop 时就完成, 但退出动画还会重建
    // 对话框里的 TextField; 立即 dispose 会报 used after disposed。
    // 等动画结束再释放 (值也随之清掉)。
    unawaited(Future<void>.delayed(const Duration(milliseconds: 400), () {
      nameController.dispose();
      valueController.dispose();
    }));
  }

  Future<void> _openUpdateValueDialog(SecretEntry secret) async {
    final TextEditingController valueController = TextEditingController();
    String? dialogError;
    bool saving = false;
    await showDialog<void>(
      context: context,
      builder: (BuildContext dialogContext) {
        return StatefulBuilder(
          builder: (BuildContext context, StateSetter setDialogState) {
            return AlertDialog(
              title: Text('更新 ${secret.name}'),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Text('写入新值后, 被授权的成员下次取到的就是新值; '
                      '授权名单不变。旧值不显示、找不回。'),
                  const SizedBox(height: AppSpacing.sm),
                  TextField(
                    controller: valueController,
                    obscureText: true,
                    decoration: const InputDecoration(labelText: '新密钥内容'),
                  ),
                  if (dialogError != null) ...<Widget>[
                    const SizedBox(height: AppSpacing.sm),
                    Text(dialogError!,
                        style: TextStyle(
                            color: Theme.of(context).colorScheme.error)),
                  ],
                ],
              ),
              actions: <Widget>[
                TextButton(
                  onPressed:
                      saving ? null : () => Navigator.of(dialogContext).pop(),
                  child: const Text('取消'),
                ),
                FilledButton(
                  onPressed: saving
                      ? null
                      : () async {
                          setDialogState(() {
                            saving = true;
                            dialogError = null;
                          });
                          try {
                            await ref.read(apiClientProvider).putSecret(
                                  name: secret.name,
                                  value: valueController.text,
                                );
                            if (dialogContext.mounted) {
                              Navigator.of(dialogContext).pop();
                            }
                            await _load();
                          } catch (e) {
                            setDialogState(() {
                              saving = false;
                              dialogError = e is ApiException
                                  ? e.message
                                  : '保存失败, 请稍后重试。';
                            });
                          }
                        },
                  child: const Text('保存'),
                ),
              ],
            );
          },
        );
      },
    );
    unawaited(Future<void>.delayed(const Duration(milliseconds: 400), () {
      valueController.dispose();
    }));
  }

  Future<void> _openGrantsDialog(SecretEntry secret) async {
    final Set<String> selected = secret.agentIds.toSet();
    bool saving = false;
    await showDialog<void>(
      context: context,
      builder: (BuildContext dialogContext) {
        return StatefulBuilder(
          builder: (BuildContext context, StateSetter setDialogState) {
            return AlertDialog(
              title: Text('授权 ${secret.name}'),
              content: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    const Text('勾选的成员能取用这条密钥; 取消勾选立即收回。'),
                    const SizedBox(height: AppSpacing.sm),
                    _agentCheckboxes(selected, setDialogState),
                  ],
                ),
              ),
              actions: <Widget>[
                TextButton(
                  onPressed:
                      saving ? null : () => Navigator.of(dialogContext).pop(),
                  child: const Text('取消'),
                ),
                FilledButton(
                  onPressed: saving
                      ? null
                      : () async {
                          setDialogState(() => saving = true);
                          try {
                            await ref
                                .read(apiClientProvider)
                                .setSecretGrants(
                                    secret.name, selected.toList());
                            if (dialogContext.mounted) {
                              Navigator.of(dialogContext).pop();
                            }
                            await _load();
                          } catch (e) {
                            setDialogState(() => saving = false);
                            _showError(e);
                          }
                        },
                  child: const Text('保存'),
                ),
              ],
            );
          },
        );
      },
    );
  }

  Future<void> _confirmDelete(SecretEntry secret) async {
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text('删除 ${secret.name}?'),
          content: const Text('删掉后被授权的成员也取不到了, 找不回来。'),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('删除'),
            ),
          ],
        );
      },
    );
    if (confirmed != true) return;
    try {
      await ref.read(apiClientProvider).deleteSecret(secret.name);
      await _load();
    } catch (e) {
      _showError(e);
    }
  }
}
