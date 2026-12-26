import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/errors.dart';
import '../core/load_coalescer.dart';
import '../core/models.dart';
import '../core/vendor_logos.dart';
import '../theme/app_theme.dart';
import '../widgets/chat_bubble_row.dart';
import '../core/l10n.dart';
import 'agents_page.dart'
    show LocalSendState, newDispatchKey, taskStatusLabel;

/// 群聊 v0.1 (docs/group-chat-spec-v0.1.md §5) 的客户端部件。单独成文件,
/// agents_page.dart 只接入口、左侧分区与右侧面板, 少改以免冲突。
///
/// 群聊 = 主人把已有的多个成员放进同一会话; 它不是任务也不是 agent。
/// 每条群消息在 Hub 内扇出成每个成员各自一份普通任务, 这里只负责展示与操作,
/// 投递 / 幂等 / 预算 / 推送全在 Hub, 客户端不持有任何新密钥。

/// 客户端代发身份, 永远不能当群成员 (§2)。
const String kConsoleAgentId = 'console';

/// @全体 的结构化 mention 哨兵: Hub 展开为全体成员 (除发送者) 并
/// urgent 唤醒, 客户端不自己展开, 免得成员快照与 Hub 不一致。
const String kMentionAllId = 'all';

/// 每群成员上限 (§2 [Q定]), 与 Hub 一致; 超出由 Hub 返回 409。
const int kGroupMembersMax = 8;

/// 群名上限 (§2 [Q定])。
const int kGroupNameMaxLength = 64;

/// 单条群消息上限 (§2 [Q定])。
const int kGroupTextMaxLength = 4000;

/// 可以拉进群的成员: 本租户 Active, 且不是 console (不列 Pending/Suspended)。
bool isGroupEligible(Agent agent) =>
    agent.agentId != kConsoleAgentId && agent.status.toLowerCase() == 'active';

/// 自动 ack 是状态不是正文: 连续 ack 折叠成一组渲染一行状态标记,
/// 不进气泡、不顶走真实消息。每组要么是单个非 ack 条目, 要么是一串 ack。
List<List<GroupTimelineEntry>> groupAckRuns(List<GroupTimelineEntry> entries) {
  final List<List<GroupTimelineEntry>> runs = <List<GroupTimelineEntry>>[];
  for (final GroupTimelineEntry e in entries) {
    if (e.isAck && runs.isNotEmpty && runs.last.first.isAck) {
      runs.last.add(e);
    } else {
      runs.add(<GroupTimelineEntry>[e]);
    }
  }
  return runs;
}

String _formatTime(DateTime? t) {
  if (t == null) return '';
  final DateTime l = t.toLocal();
  String two(int v) => v.toString().padLeft(2, '0');
  return '${l.month}/${l.day} ${two(l.hour)}:${two(l.minute)}';
}

void _snack(BuildContext context, String text) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
}

String _errorText(Object e, String fallback) {
  if (e is ApiException) {
    if (e.message == 'budget_exceeded') return tr('预算已达限额, 未发送');
    return e.message;
  }
  return fallback;
}

/// 超时 / 网络错误 (结果未知) 时用同一个幂等键再试一次; 有状态码的错误不重试。
Future<T> _withRetry<T>(Future<T> Function() action) async {
  try {
    return await action();
  } on ApiException catch (e) {
    if (e.statusCode != null) rethrow;
    return action();
  }
}

/// 群聊乐观发送 (#pbluyv, 与单聊 #udc1vb 同口径): 点击立即本地上屏,
/// 投递串行排队保序, 渲染不等 Hub。localId 同时是 client 幂等键,
/// 重试复用同键不产生第二条; mentions 是发送那一刻的快照。
class GroupLocalSend {
  GroupLocalSend({
    required this.localId,
    required this.text,
    this.mentions = const <String>[],
  });

  final String localId;
  final String text;
  final List<String> mentions;
  LocalSendState state = LocalSendState.sending;
  String? serverGroupMessageId;
  String? error;
}

/// 群聊回声对账: 时间线 message 条目的 client_idempotency_key 等于
/// localId, 或 group_message_id 等于已确认的 serverGroupMessageId 时,
/// 本地气泡撤下, 只留服务端那条。失败但其实已落 Hub 的 (超时) 也在
/// 这里被回声收走; 同文案不同键不误撤。
List<GroupLocalSend> reconcileGroupLocalSends(
    List<GroupLocalSend> locals, List<GroupTimelineEntry> server) {
  final Set<String> echoKeys = <String>{
    for (final GroupTimelineEntry e in server)
      if (e.clientIdempotencyKey != null) e.clientIdempotencyKey!,
  };
  final Set<String> echoIds = <String>{
    for (final GroupTimelineEntry e in server)
      if (e.groupMessageId != null) e.groupMessageId!,
  };
  return locals.where((GroupLocalSend l) {
    if (echoKeys.contains(l.localId)) return false;
    if (l.serverGroupMessageId != null &&
        echoIds.contains(l.serverGroupMessageId)) {
      return false;
    }
    return true;
  }).toList();
}

/// 左侧栏 "群聊" 分区里的一行 (置顶在前由 Hub 排好)。右键 / 触屏长按出菜单。
class GroupChatRow extends StatelessWidget {
  const GroupChatRow({
    super.key,
    required this.chat,
    required this.selected,
    required this.compact,
    required this.onTap,
    required this.onMenu,
  });

  final GroupChat chat;
  final bool selected;
  final bool compact;
  final VoidCallback onTap;

  /// 右键或长按位置 (全局坐标)。
  final ValueChanged<Offset> onMenu;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final String sub = chat.preview.isEmpty
        ? trf('{0} 个成员', <Object?>[chat.members.length])
        : chat.preview;
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.xs),
      child: GestureDetector(
        onLongPressStart: (LongPressStartDetails d) => onMenu(d.globalPosition),
        child: PressScale(
          onTap: onTap,
          onSecondaryTapDown: (TapDownDetails d) => onMenu(d.globalPosition),
          child: Container(
            padding: EdgeInsets.all(compact ? AppSpacing.sm : AppSpacing.md),
            decoration: BoxDecoration(
              color: selected ? AppColors.accentMuted : Colors.transparent,
              borderRadius: BorderRadius.circular(AppRadius.md),
            ),
            child: Row(
              children: <Widget>[
                GroupAvatar(size: compact ? 32 : 40),
                const SizedBox(width: AppSpacing.md),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Row(
                        children: <Widget>[
                          Expanded(
                            // 注意: 这里不能包 Tooltip —— Tooltip 自带长按识别器,
                            // 会在手势竞技场里抢赢本行的 onLongPressStart, 导致
                            // 触屏长按只弹出名字提示、不出菜单 (group_chat_test
                            // long-press 用例曾因此失败)。
                            child: Text(
                              chat.name,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: theme.textTheme.bodyMedium
                                  ?.copyWith(fontWeight: FontWeight.w600),
                            ),
                          ),
                          if (chat.isPinned)
                            Tooltip(
                              message: tr('已置顶'),
                              child: Icon(Icons.push_pin,
                                  size: 14, color: AppColors.accent),
                            ),
                        ],
                      ),
                      // 同上: 副标题也不包 Tooltip, 否则同样抢长按。
                      Text(sub,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.labelMedium),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// 群头像: 群聊没有厂商, 用统一图标。
class GroupAvatar extends StatelessWidget {
  const GroupAvatar({super.key, this.size = 40});

  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      decoration: const BoxDecoration(
        shape: BoxShape.circle,
        color: AppColors.accentMuted,
      ),
      child: Icon(Icons.groups,
          size: size * 0.55, color: AppColors.accent),
    );
  }
}

/// 创建群聊对话框 (§5): 群名可空 + 勾选本租户 Active 成员 (不列 console /
/// Pending / Suspended); 0 个勾选时"创建"禁用; 每次打开生成一个派发键,
/// 超时重试复用。成功返回新群, 取消返回 null。
class CreateGroupChatDialog extends ConsumerStatefulWidget {
  const CreateGroupChatDialog({super.key, required this.agents});

  final List<Agent> agents;

  @override
  ConsumerState<CreateGroupChatDialog> createState() =>
      _CreateGroupChatDialogState();
}

class _CreateGroupChatDialogState extends ConsumerState<CreateGroupChatDialog> {
  final TextEditingController _name = TextEditingController();
  final List<String> _picked = <String>[];
  late final String _key = newDispatchKey();
  bool _busy = false;
  String? _error;

  List<Agent> get _eligible => widget.agents.where(isGroupEligible).toList();

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    if (_picked.isEmpty || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final GroupChat chat = await _withRetry<GroupChat>(
        () => ref.read(apiClientProvider).createGroupChat(
              name: _name.text,
              agentIds: List<String>.of(_picked),
              clientIdempotencyKey: _key,
            ),
      );
      if (!mounted) return;
      Navigator.of(context).pop(chat);
    } catch (e) {
      if (mounted) setState(() => _error = _errorText(e, tr('创建群聊失败, 请重试')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final List<Agent> eligible = _eligible;
    return AlertDialog(
      title: Text(tr('创建群聊')),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            TextField(
              controller: _name,
              maxLength: kGroupNameMaxLength,
              decoration: InputDecoration(
                labelText: tr('群名 (可空)'),
                hintText: tr('留空则用成员名拼接'),
              ),
            ),
            const SizedBox(height: AppSpacing.sm),
            Text(trf('选择成员 (最多 {0} 个, 已选 {1})', <Object?>[kGroupMembersMax, _picked.length]),
                style: theme.textTheme.labelMedium),
            if (eligible.isEmpty)
              Padding(
                padding: const EdgeInsets.all(AppSpacing.md),
                child: Text(tr('暂无可拉进群的 Active 成员'),
                    style: theme.textTheme.labelMedium),
              ),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 320),
              child: ListView(
                shrinkWrap: true,
                children: <Widget>[
                  for (final Agent a in eligible)
                    CheckboxListTile(
                      dense: true,
                      value: _picked.contains(a.agentId),
                      title: AgentIdentityRow(
                        name: a.displayName,
                        product: a.product,
                        vendor: a.product,
                      ),
                      subtitle: a.role.isNotEmpty ? Text(a.role) : null,
                      onChanged: _busy ||
                              (!_picked.contains(a.agentId) &&
                                  _picked.length >= kGroupMembersMax)
                          ? null
                          : (bool? v) => setState(() {
                                if (v == true) {
                                  _picked.add(a.agentId);
                                } else {
                                  _picked.remove(a.agentId);
                                }
                              }),
                    ),
                ],
              ),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: AppSpacing.sm),
                child: Text(_error!,
                    style: TextStyle(color: theme.colorScheme.error)),
              ),
          ],
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: _busy ? null : () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: (_picked.isEmpty || _busy) ? null : _create,
          child: Text(tr('创建')),
        ),
      ],
    );
  }
}

/// 改名对话框, 返回新名字 (取消为 null; 空串 = 恢复默认名)。
Future<String?> showRenameGroupChatDialog(
    BuildContext context, GroupChat chat) {
  return showDialog<String>(
    context: context,
    builder: (_) => _RenameGroupChatDialog(initial: chat.name),
  );
}

class _RenameGroupChatDialog extends StatefulWidget {
  const _RenameGroupChatDialog({required this.initial});

  final String initial;

  @override
  State<_RenameGroupChatDialog> createState() => _RenameGroupChatDialogState();
}

class _RenameGroupChatDialogState extends State<_RenameGroupChatDialog> {
  late final TextEditingController _name =
      TextEditingController(text: widget.initial);

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(tr('改名')),
      content: TextField(
        controller: _name,
        autofocus: true,
        maxLength: kGroupNameMaxLength,
        decoration: InputDecoration(
          labelText: tr('群名'),
          hintText: tr('留空则用成员名拼接'),
        ),
        onSubmitted: (String v) => Navigator.of(context).pop(v.trim()),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(_name.text.trim()),
          child: Text(tr('保存')),
        ),
      ],
    );
  }
}

/// 改名流程 (左侧右键、群面板页头与群信息共用)。成功返回改名后的群
/// (调用方本地立即更新标题, 不等 SSE / 列表刷新); 取消或失败返回 null。
/// 空名 = 恢复默认名 (成员名拼接), 与建群同规则, 不在前端挡。
Future<GroupChat?> renameGroupChatFlow(
    BuildContext context, WidgetRef ref, GroupChat chat) async {
  final String? name = await showRenameGroupChatDialog(context, chat);
  if (name == null || !context.mounted) return null;
  try {
    return await ref
        .read(apiClientProvider)
        .renameGroupChat(chat.chatId, name);
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, tr('改名失败, 请重试')));
    return null;
  }
}

/// Pin / Unpin 流程。
Future<bool> togglePinGroupChatFlow(
    BuildContext context, WidgetRef ref, GroupChat chat) async {
  final ApiClient api = ref.read(apiClientProvider);
  try {
    if (chat.isPinned) {
      await api.unpinGroupChat(chat.chatId);
    } else {
      await api.pinGroupChat(chat.chatId);
    }
    return true;
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, tr('操作失败, 请重试')));
    return false;
  }
}

/// 删除群聊流程 (§4): 确认框显示未完成数并给"同时取消"勾选 (默认不勾,
/// 未完成的群任务继续跑, 仍可在"任务"页看到)。删除成功返回 true。
Future<bool> deleteGroupChatFlow(
    BuildContext context, WidgetRef ref, GroupChat chat) async {
  GroupChat fresh = chat;
  try {
    fresh = await ref.read(apiClientProvider).getGroupChat(chat.chatId);
  } catch (_) {
    // 取不到最新未完成数就用列表里的值, 不挡删除。
  }
  if (!context.mounted) return false;
  final bool? cancelOpen = await showDialog<bool>(
    context: context,
    builder: (_) => DeleteGroupChatDialog(chat: fresh),
  );
  if (cancelOpen == null || !context.mounted) return false;
  try {
    await ref
        .read(apiClientProvider)
        .deleteGroupChat(chat.chatId, cancelOpenTasks: cancelOpen);
    return true;
  } catch (e) {
    if (context.mounted) _snack(context, _errorText(e, tr('删除群聊失败, 请重试')));
    return false;
  }
}

/// 删群确认框: pop(false) = 删除但不取消任务, pop(true) = 删除并取消未完成
/// 的群任务, pop(null) = 不删。
class DeleteGroupChatDialog extends StatefulWidget {
  const DeleteGroupChatDialog({super.key, required this.chat});

  final GroupChat chat;

  @override
  State<DeleteGroupChatDialog> createState() => _DeleteGroupChatDialogState();
}

class _DeleteGroupChatDialogState extends State<DeleteGroupChatDialog> {
  bool _cancelOpen = false;

  @override
  Widget build(BuildContext context) {
    final int open = widget.chat.openTaskCount;
    return AlertDialog(
      title: Text(tr('删除群聊')),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(trf('删除「{0}」? 群从列表消失; 任务、消息、产物与审计都保留。', <Object?>[widget.chat.name])),
          const SizedBox(height: AppSpacing.sm),
          Text(trf('未完成的群任务: {0} 个', <Object?>[open])),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _cancelOpen,
            onChanged: open == 0
                ? null
                : (bool? v) => setState(() => _cancelOpen = v ?? false),
            title: Text(tr('同时取消未完成的群任务')),
          ),
        ],
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('不删除')),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(_cancelOpen),
          child: Text(tr('删除')),
        ),
      ],
    );
  }
}

/// 群聊信息 (§5): 成员列表 (加成员、移出; 只剩 1 个时移出按钮禁用) 与 Files
/// (调 /group-chats/{id}/files, 下载复用读产物接口并核对 sha256)。
class GroupChatInfoDialog extends ConsumerStatefulWidget {
  const GroupChatInfoDialog({
    super.key,
    required this.chat,
    required this.agents,
    required this.vendorFor,
  });

  final GroupChat chat;
  final List<Agent> agents;
  final String? Function(String agentId) vendorFor;

  @override
  ConsumerState<GroupChatInfoDialog> createState() =>
      _GroupChatInfoDialogState();
}

class _GroupChatInfoDialogState extends ConsumerState<GroupChatInfoDialog> {
  late GroupChat _chat = widget.chat;
  List<GroupFile> _files = <GroupFile>[];
  bool _loadingFiles = true;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _loadFiles();
  }

  Future<void> _loadFiles() async {
    try {
      final List<GroupFile> files =
          await ref.read(apiClientProvider).listGroupFiles(_chat.chatId);
      if (!mounted) return;
      setState(() {
        _files = files;
        _loadingFiles = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loadingFiles = false;
        _error = _errorText(e, tr('加载 Files 失败'));
      });
    }
  }

  Future<void> _run(Future<GroupChat> Function(ApiClient api) action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final GroupChat updated = await action(ref.read(apiClientProvider));
      if (mounted) setState(() => _chat = updated);
    } catch (e) {
      if (mounted) setState(() => _error = _errorText(e, tr('操作失败, 请重试')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _rename() async {
    final String? name = await showRenameGroupChatDialog(context, _chat);
    if (name == null || !mounted) return;
    await _run((ApiClient api) => api.renameGroupChat(_chat.chatId, name));
  }

  Future<void> _download(GroupFile file) async {
    try {
      final Map<String, dynamic> raw = await ref
          .read(apiClientProvider)
          .readTaskArtifact(file.taskId, file.artifactId);
      final String? data = readString(raw, 'data');
      if (data == null) {
        if (mounted) _snack(context, tr('下载失败: Hub 未返回内容'));
        return;
      }
      final Uint8List bytes = base64Decode(data);
      final String local = sha256.convert(bytes).toString();
      final String? remote = readString(raw, 'sha256');
      if (remote != null && remote != local) {
        if (mounted) _snack(context, tr('下载失败: sha256 不一致'));
        return;
      }
      final String? path = await FilePicker.platform.saveFile(
        dialogTitle: tr('保存群文件'),
        fileName: file.artifactId,
        bytes: bytes,
      );
      if (!mounted) return;
      if (path != null && path.isNotEmpty) {
        _snack(context, trf('已保存到 {0} · sha256 {1}… 已核对', <Object?>[path, local.substring(0, 12)]));
      }
    } catch (e) {
      if (mounted) _snack(context, _errorText(e, tr('下载失败, 请重试')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final Set<String> memberIds =
        _chat.members.map((GroupChatMember m) => m.agentId).toSet();
    final List<Agent> addable = widget.agents
        .where((Agent a) => isGroupEligible(a) && !memberIds.contains(a.agentId))
        .toList();
    final bool canRemove = _chat.members.length > 1 && !_busy;
    final bool canAdd =
        !_busy && addable.isNotEmpty && _chat.members.length < kGroupMembersMax;
    return AlertDialog(
      title: Text(trf('群聊信息 · {0}', <Object?>[_chat.name])),
      content: SizedBox(
        width: 480,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Expanded(
                    child: Text(_chat.name,
                        key: const Key('group-info-name'),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.titleSmall),
                  ),
                  TextButton.icon(
                    key: const Key('group-info-rename-button'),
                    onPressed: _busy ? null : _rename,
                    icon: const Icon(Icons.edit_outlined, size: 16),
                    label: Text(tr('改名')),
                  ),
                ],
              ),
              const Divider(),
              Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                        trf('成员 ({0}/{1})', <Object?>[_chat.members.length, kGroupMembersMax]),
                        style: theme.textTheme.titleSmall),
                  ),
                  PopupMenuButton<String>(
                    tooltip: tr('加成员'),
                    enabled: canAdd,
                    onSelected: (String id) => _run(
                        (ApiClient api) => api.addGroupChatMember(_chat.chatId, id)),
                    itemBuilder: (_) => <PopupMenuEntry<String>>[
                      for (final Agent a in addable)
                        PopupMenuItem<String>(
                            value: a.agentId,
                            child: AgentIdentityRow(
                              name: a.displayName,
                              product: a.product,
                              vendor: a.product,
                            )),
                    ],
                    child: Padding(
                      padding: EdgeInsets.all(AppSpacing.sm),
                      child: Text(tr('+ 加成员'),
                          style: TextStyle(color: AppColors.accent)),
                    ),
                  ),
                ],
              ),
              for (final GroupChatMember m in _chat.members)
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: VendorAvatar(
                      vendor: widget.vendorFor(m.agentId),
                      name: m.displayName,
                      size: 32),
                  title: Text(m.productLabel.isEmpty
                      ? m.displayName
                      : '${m.displayName} · ${m.productLabel}'),
                  subtitle: Text(m.isActiveAgent
                      ? m.agentId
                      : '${m.agentId} · ${m.agentStatus}'),
                  trailing: TextButton(
                    onPressed: canRemove
                        ? () => _run((ApiClient api) =>
                            api.removeGroupChatMember(_chat.chatId, m.agentId))
                        : null,
                    child: Text(tr('移出')),
                  ),
                ),
              const Divider(),
              Text('Files', style: theme.textTheme.titleSmall),
              if (_loadingFiles)
                const Padding(
                  padding: EdgeInsets.all(AppSpacing.md),
                  child: Center(child: CircularProgressIndicator()),
                )
              else if (_files.isEmpty)
                Padding(
                  padding: const EdgeInsets.all(AppSpacing.sm),
                  child: Text(tr('暂无已完成的产物'), style: theme.textTheme.labelMedium),
                ),
              for (final GroupFile f in _files)
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.insert_drive_file_outlined),
                  title: Text(f.artifactId,
                      maxLines: 1, overflow: TextOverflow.ellipsis),
                  subtitle: Text(
                      '${f.agentName.isEmpty ? f.agentId : f.agentName} · ' +
                      '${f.contentType} · ${f.totalSize} B'),
                  trailing: IconButton(
                    tooltip: tr('下载'),
                    icon: const Icon(Icons.download),
                    onPressed: () => _download(f),
                  ),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: AppSpacing.sm),
                  child: Text(_error!,
                      style: TextStyle(color: theme.colorScheme.error)),
                ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('关闭')),
        ),
      ],
    );
  }
}

/// 群会话面板 (§5): 时间线 (主人消息、各成员回复带头像与名字、"已投递未回复"、
/// 失败系统行) + 支持 @ 选成员的输入框; 成员回复菜单里有"转交给…"
/// (只对 completed 任务可点)。v0.1 群里不发文件。
///
/// 实时: 不新开 EventStream、不新增轮询; Agents 页收到 group.* / task.*
/// 后防抖 300ms 刷新并递增 [refreshTick], 面板随之重读时间线。
class GroupChatPane extends ConsumerStatefulWidget {
  const GroupChatPane({
    super.key,
    required this.chat,
    required this.agents,
    required this.vendorFor,
    required this.refreshTick,
    required this.fallbackPolling,
    required this.onChanged,
    required this.onDeleted,
  });

  final GroupChat chat;
  final List<Agent> agents;
  final String? Function(String agentId) vendorFor;
  final int refreshTick;
  final bool fallbackPolling;

  /// 群信息有变 (改名 / 成员 / Pin), 让 Agents 页刷新群列表。
  final VoidCallback onChanged;
  final VoidCallback onDeleted;

  @override
  ConsumerState<GroupChatPane> createState() => _GroupChatPaneState();
}

class _GroupChatPaneState extends ConsumerState<GroupChatPane> {
  final TextEditingController _input = TextEditingController();
  final ScrollController _scroll = ScrollController();
  final List<String> _mentions = <String>[];
  List<GroupTimelineEntry> _entries = <GroupTimelineEntry>[];
  bool _loading = true;
  String? _error;
  // 乐观发送 (#pbluyv): 本地气泡先上屏; 投递串行排队保序, 渲染不等。
  final List<GroupLocalSend> _localSends = <GroupLocalSend>[];
  Future<void> _sendChain = Future<void>.value();
  // timeline 在途合并: SSE/回声重复触发只标 dirty 补跑一次,
  // 慢读不叠发占连接池 (聊天转圈根修)。
  final LoadCoalescer _loadCoalescer = LoadCoalescer();
  // 本地改名结果: 页头标题立即更新, 不等 SSE / 列表刷新回推。
  GroupChat? _localChat;

  GroupChat get _chat {
    final GroupChat? local = _localChat;
    return (local != null && local.chatId == widget.chat.chatId)
        ? local
        : widget.chat;
  }

  String _nameOf(String agentId) {
    if (agentId == kMentionAllId) return tr('全体');
    for (final GroupChatMember m in _chat.members) {
      if (m.agentId == agentId) return m.displayName;
    }
    for (final GroupChatMember m in _chat.removedMembers) {
      if (m.agentId == agentId) return m.displayName;
    }
    return agentId;
  }

  /// 发送前显示的收件人数: @全体 按展开后的全体 Active 现成员计,
  /// @ 了就是被 @ 的人, 否则是全部 Active 现成员
  /// (非 Active 的 Hub 会标 skipped 并写明原因)。
  int get _recipientCount =>
      _mentions.contains(kMentionAllId) || _mentions.isEmpty
          ? _chat.members.where((GroupChatMember m) => m.isActiveAgent).length
          : _mentions.length;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didUpdateWidget(GroupChatPane oldWidget) {
    super.didUpdateWidget(oldWidget);
    // 本地改名结果的作废 (单一作废点, 修法 (a) 追平清除):
    // - 换群, 或别处改名推回了不同名字: 作废, 以外层为准。
    // - 外层已追平本地新名 (widget.chat.name == _localChat.name): 作废,
    //   否则整对象遮蔽会把 members / pinnedAt / status 冻结在改名那一刻,
    //   之后同名的成员增减推送永远进不来 (@ 剪枝 / @ 候选 / 发送 targets /
    //   页头成员行全冻)。清掉后成员面以外层推回对象为准, 即正确收敛,
    //   哪怕推回的是同新名但成员较旧的对象。
    // - 竞态: 改名 A→B 后外层先推回改名前旧对象 (名字仍 A, 与本地 B 不同):
    //   不清, 标题保持本地新名不闪回旧名, 等外层追平 B 再清。
    if (oldWidget.chat.chatId != widget.chat.chatId ||
        (_localChat != null &&
            widget.chat.name != oldWidget.chat.name &&
            widget.chat.name != _localChat!.name) ||
        (_localChat != null && widget.chat.name == _localChat!.name)) {
      _localChat = null;
    }
    if (oldWidget.refreshTick != widget.refreshTick) _load();
    // 被移出的成员不能再被 @。
    final Set<String> ids =
        _chat.members.map((GroupChatMember m) => m.agentId).toSet();
    _mentions.removeWhere(
        (String id) => id != kMentionAllId && !ids.contains(id));
  }

  @override
  void dispose() {
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _scrollToBottom() {
    // 长列表 (#pbluyv): ListView 对屏外子项先估算 maxScrollExtent,
    // 跳过去后真值还会修正 (实测差 16px), 故连跳两帧落到真底部。
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      _scroll.jumpTo(_scroll.position.maxScrollExtent);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _scroll.hasClients) {
          _scroll.jumpTo(_scroll.position.maxScrollExtent);
        }
      });
    });
  }

  Future<void> _load() => _loadCoalescer.run(_loadOnce);

  Future<void> _loadOnce(int generation) async {
    final String chatId = _chat.chatId;
    try {
      final List<GroupTimelineEntry> entries =
          await ref.read(apiClientProvider).getGroupTimeline(chatId);
      // 期间有更新请求或已切群: 本次快照已旧, 丢弃等补跑,
      // 不覆盖新数据。
      if (!mounted ||
          _chat.chatId != chatId ||
          !_loadCoalescer.isCurrent(generation)) {
        return;
      }
      setState(() {
        _entries = entries;
        _loading = false;
        _error = null;
        final List<GroupLocalSend> kept =
            reconcileGroupLocalSends(_localSends, entries);
        _localSends
          ..clear()
          ..addAll(kept);
      });
      _scrollToBottom();
    } catch (e) {
      if (!mounted ||
          _chat.chatId != chatId ||
          !_loadCoalescer.isCurrent(generation)) {
        return;
      }
      setState(() {
        _loading = false;
        _error = _errorText(e, tr('加载群消息失败, 请重试'));
      });
    }
  }

  Future<void> _pickMention() async {
    final List<GroupChatMember> choices = _chat.members
        .where((GroupChatMember m) => !_mentions.contains(m.agentId))
        .toList();
    final bool canPickAll = !_mentions.contains(kMentionAllId);
    if (choices.isEmpty && !canPickAll) return;
    final String? picked = await showDialog<String>(
      context: context,
      builder: (BuildContext ctx) => SimpleDialog(
        title: Text(tr('@ 选成员')),
        children: <Widget>[
          if (canPickAll)
            SimpleDialogOption(
              onPressed: () => Navigator.of(ctx).pop(kMentionAllId),
              child: Text(tr('@全体 (urgent 唤醒全员)')),
            ),
          for (final GroupChatMember m in choices)
            SimpleDialogOption(
              onPressed: () => Navigator.of(ctx).pop(m.agentId),
              child: AgentIdentityRow(
                name: m.displayName,
                product: m.product,
                vendor: widget.vendorFor(m.agentId) ?? m.product,
              ),
            ),
        ],
      ),
    );
    if (picked == null || !mounted) return;
    setState(() => _mentions.add(picked));
  }

  /// 在输入框末尾敲 "@" 时直接弹出选人, 选中后去掉这个 "@"。
  void _onInputChanged(String value) {
    if (value.endsWith('@')) {
      _input.text = value.substring(0, value.length - 1);
      _input.selection =
          TextSelection.collapsed(offset: _input.text.length);
      _pickMention();
    }
  }

  /// 点击发送立即本地上屏 (#pbluyv): 气泡同帧出现 (发送中) 并滚到底,
  /// 输入框与 @ 立即清空可继续打字; 投递在后台串行排队, Hub 确认转
  /// 已发送, 回声按 client key 对账撤气泡, 失败标失败可重试 (同键)。
  void _send() {
    final String text = _input.text.trim();
    if (text.isEmpty) return;
    if (text.length > kGroupTextMaxLength) {
      _snack(context, trf('单条消息最多 {0} 字', <Object?>[kGroupTextMaxLength]));
      return;
    }
    final GroupLocalSend local = GroupLocalSend(
      localId: newDispatchKey(),
      text: text,
      mentions: List<String>.of(_mentions),
    );
    setState(() {
      _localSends.add(local);
      _input.clear();
      _mentions.clear();
    });
    _scrollToBottom();
    _enqueueDeliver(local);
  }

  void _retryLocal(GroupLocalSend local) {
    if (local.state != LocalSendState.failed) return;
    setState(() {
      local.state = LocalSendState.sending;
      local.error = null;
    });
    _enqueueDeliver(local);
  }

  void _enqueueDeliver(GroupLocalSend local) {
    _sendChain = _sendChain.then((_) => _deliver(local));
  }

  Future<void> _deliver(GroupLocalSend local) async {
    try {
      final GroupMessageSendResult result =
          await _withRetry<GroupMessageSendResult>(
        () => ref.read(apiClientProvider).sendGroupMessage(
              _chat.chatId,
              text: local.text,
              mentions: local.mentions,
              clientIdempotencyKey: local.localId,
            ),
      );
      if (!mounted) return;
      local.serverGroupMessageId = result.groupMessageId;
      setState(() {
        local.state = LocalSendState.sent;
        local.error = null;
        // 回声可能已先到 (SSE 刷新): 立刻对账, 不等下一次加载。
        final List<GroupLocalSend> kept =
            reconcileGroupLocalSends(_localSends, _entries);
        _localSends
          ..clear()
          ..addAll(kept);
      });
      final List<GroupDelivery> skipped =
          result.deliveries.where((GroupDelivery d) => d.skipped).toList();
      if (skipped.isNotEmpty) {
        _snack(
            context,
            trf('未投递: {0}', <Object?>[skipped.map((GroupDelivery d) => '${_nameOf(d.agentId)} (${d.reason ?? tr('不可投')})').join(listSeparator)]));
      }
      // 回声拉取不进发送链: 链只串行 POST, 下一条立即发,
      // 不等 timeline 回来 (慢链路下曾排队数秒一直转圈)。
      unawaited(_load());
    } on ApiException catch (e) {
      // 失败回滚为失败气泡 (不消失、不双显): 错误写在气泡上, 点重试
      // 复用同 client key; 若其实已落 Hub, 回声对账会收走它。
      _markLocalFailed(local, _errorText(e, tr('发送失败, 请重试')));
    } catch (_) {
      _markLocalFailed(local, tr('发送失败, 请重试'));
    }
  }

  void _markLocalFailed(GroupLocalSend local, String message) {
    if (!mounted) return;
    setState(() {
      local.state = LocalSendState.failed;
      local.error = message;
    });
  }

  Future<void> _handoff(GroupTimelineEntry reply) async {
    final String? taskId = reply.taskId;
    if (taskId == null) return;
    final List<GroupChatMember> targets = _chat.members
        .where((GroupChatMember m) =>
            m.agentId != reply.agentId && m.isActiveAgent)
        .toList();
    if (targets.isEmpty) {
      _snack(context, tr('没有可转交的其他 Active 成员'));
      return;
    }
    final _HandoffChoice? choice = await showDialog<_HandoffChoice>(
      context: context,
      builder: (_) => _HandoffDialog(from: reply, targets: targets),
    );
    if (choice == null || !mounted) return;
    final String key = newDispatchKey();
    try {
      await _withRetry<Map<String, dynamic>>(
        () => ref.read(apiClientProvider).createGroupHandoff(
              _chat.chatId,
              fromTaskId: taskId,
              toAgentId: choice.agentId,
              note: choice.note,
              clientIdempotencyKey: key,
            ),
      );
      if (!mounted) return;
      _snack(context, trf('已转交给 {0}', <Object?>[_nameOf(choice.agentId)]));
      await _load();
    } catch (e) {
      if (mounted) _snack(context, _errorText(e, tr('转交失败, 请重试')));
    }
  }

  Future<void> _openInfo() async {
    await showDialog<void>(
      context: context,
      builder: (_) => GroupChatInfoDialog(
        chat: _chat,
        agents: widget.agents,
        vendorFor: widget.vendorFor,
      ),
    );
    widget.onChanged();
  }

  Future<void> _rename() async {
    final GroupChat? updated = await renameGroupChatFlow(context, ref, _chat);
    if (updated == null || !mounted) return;
    setState(() => _localChat = updated);
    widget.onChanged();
  }

  Future<void> _onHeaderMenu(String choice) async {
    if (choice == 'rename') {
      await _rename();
    } else if (choice == 'info') {
      await _openInfo();
    } else if (choice == 'delete') {
      final bool deleted = await deleteGroupChatFlow(context, ref, _chat);
      if (deleted) widget.onDeleted();
    }
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Row(
            children: <Widget>[
              const GroupAvatar(size: 40),
              const SizedBox(width: AppSpacing.md),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Flexible(
                          child: Text(_chat.name,
                              key: const Key('group-header-name'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: theme.textTheme.titleMedium),
                        ),
                        IconButton(
                          key: const Key('group-rename-button'),
                          tooltip: tr('改名'),
                          visualDensity: VisualDensity.compact,
                          icon: const Icon(Icons.edit_outlined, size: 16),
                          onPressed: _rename,
                        ),
                      ],
                    ),
                    Text(
                      trf('{0} 个成员 · ', <Object?>[_chat.members.length]) +
                      '${_chat.members.map((GroupChatMember m) => m.displayName).join(listSeparator)}',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.labelMedium,
                    ),
                  ],
                ),
              ),
              if (widget.fallbackPolling)
                Padding(
                  padding: const EdgeInsets.only(right: AppSpacing.sm),
                  child: Text(tr('离线-轮询中'), style: theme.textTheme.labelMedium),
                ),
              PopupMenuButton<String>(
                tooltip: tr('更多'),
                icon: const Icon(Icons.more_horiz),
                onSelected: _onHeaderMenu,
                itemBuilder: (_) => <PopupMenuEntry<String>>[
                  PopupMenuItem<String>(
                      key: const Key('group-menu-rename'),
                      value: 'rename',
                      child: Text(tr('改名'))),
                  PopupMenuItem<String>(value: 'info', child: Text(tr('群聊信息'))),
                  PopupMenuItem<String>(value: 'delete', child: Text(tr('删除群聊'))),
                ],
              ),
            ],
          ),
        ),
        const Divider(),
        Expanded(
          child: _loading && _entries.isEmpty && _localSends.isEmpty
              ? const Center(child: CircularProgressIndicator())
              : (_error != null && _entries.isEmpty && _localSends.isEmpty)
                  ? Center(child: Text(_error!))
                  : _entries.isEmpty && _localSends.isEmpty
                      ? Center(
                          child: Text(tr('还没有消息, 发一条给全员或 @ 某个成员'),
                              style: theme.textTheme.labelMedium))
                      : ListView(
                          key: const Key('group-message-list'),
                          controller: _scroll,
                          padding: const EdgeInsets.all(AppSpacing.md),
                          children: <Widget>[
                            for (final List<GroupTimelineEntry> run
                                in groupAckRuns(_entries))
                              if (run.first.isAck)
                                _GroupAckStatusLine(run: run, nameOf: _nameOf)
                              else
                                _GroupEntryView(
                                  entry: run.first,
                                  nameOf: _nameOf,
                                  vendorFor: widget.vendorFor,
                                  onHandoff: () => _handoff(run.first),
                                ),
                            for (final GroupLocalSend local in _localSends)
                              _GroupLocalSendBubble(
                                key: ValueKey<String>(local.localId),
                                local: local,
                                nameOf: _nameOf,
                                onRetry: () => _retryLocal(local),
                              ),
                          ],
                        ),
        ),
        const Divider(),
        if (_mentions.isNotEmpty)
          Padding(
            padding: const EdgeInsets.fromLTRB(
                AppSpacing.md, AppSpacing.xs, AppSpacing.md, 0),
            child: Wrap(
              spacing: AppSpacing.xs,
              runSpacing: AppSpacing.xs,
              children: <Widget>[
                for (final String id in _mentions)
                  InputChip(
                    label: Text('@${_nameOf(id)}'),
                    onDeleted: () => setState(() => _mentions.remove(id)),
                  ),
              ],
            ),
          ),
        Padding(
          padding: const EdgeInsets.fromLTRB(
              AppSpacing.md, AppSpacing.xs, AppSpacing.md, 0),
          child: Text(trf('将投递给 {0} 个成员', <Object?>[_recipientCount]),
              style: theme.textTheme.labelMedium),
        ),
        Padding(
          padding: const EdgeInsets.all(AppSpacing.sm),
          child: Row(
            children: <Widget>[
              IconButton(
                tooltip: tr('@ 选成员'),
                onPressed: _pickMention,
                icon: const Icon(Icons.alternate_email),
              ),
              Expanded(
                child: TextField(
                  controller: _input,
                  minLines: 1,
                  maxLines: 4,
                  decoration: InputDecoration(
                    isDense: true,
                    hintText: trf('发到「{0}」, 输入 @ 选成员', <Object?>[_chat.name]),
                  ),
                  onChanged: _onInputChanged,
                  onSubmitted: (_) => _send(),
                ),
              ),
              const SizedBox(width: AppSpacing.sm),
              FilledButton(
                onPressed: _send,
                child: Text(tr('发送')),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// 群聊本地乐观气泡 (#pbluyv): 与服务端 message 气泡同形, 多一行状态;
/// 回声对账后撤下, 失败留气泡点重试 (同 client key)。
class _GroupLocalSendBubble extends StatelessWidget {
  const _GroupLocalSendBubble({
    super.key,
    required this.local,
    required this.nameOf,
    required this.onRetry,
  });

  final GroupLocalSend local;
  final String Function(String agentId) nameOf;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final bool failed = local.state == LocalSendState.failed;
    final String status = switch (local.state) {
      LocalSendState.sending => tr('发送中…'),
      LocalSendState.sent => tr('已发送'),
      LocalSendState.failed => trf('发送失败: {0}', <Object?>[local.error ?? tr('请重试')]),
    };
    return Align(
      alignment: Alignment.centerRight,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: ChatBubbleRow(
          isOwn: true,
          child: Container(
          margin: const EdgeInsets.only(bottom: AppSpacing.sm),
          padding: const EdgeInsets.all(AppSpacing.md),
          decoration: BoxDecoration(
            color: AppColors.accentMuted,
            borderRadius: BorderRadius.circular(AppRadius.md),
            border: Border.all(
              color: failed
                  ? theme.colorScheme.error
                  : AppColors.glassBorder(context),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                local.mentions.isEmpty
                    ? tr('我 · 全员')
                    : trf('我 · @{0}', <Object?>[local.mentions.map(nameOf).join(' @')]),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.labelMedium,
              ),
              SelectableText(local.text),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  if (local.state == LocalSendState.sending) ...<Widget>[
                    const SizedBox(
                      width: 12,
                      height: 12,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    ),
                    const SizedBox(width: AppSpacing.xs),
                  ],
                  Flexible(
                    child: Text(
                      status,
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: failed ? theme.colorScheme.error : null,
                      ),
                    ),
                  ),
                  if (failed)
                    TextButton(
                      onPressed: onRetry,
                      child: Text(tr('重试')),
                    ),
                ],
              ),
            ],
          ),
          ),
        ),
      ),
    );
  }
}

/// 自动 ack 状态行: 一行居中小字, 无气泡无头像。连续 ack 折叠成一行
/// "muse、guse 已接 · 时间"; 转发 ack 无发送者名时只显示"已接 · 时间",
/// 谁已接看原消息页脚的已接名单。
class _GroupAckStatusLine extends StatelessWidget {
  const _GroupAckStatusLine({required this.run, required this.nameOf});

  final List<GroupTimelineEntry> run;
  final String Function(String agentId) nameOf;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final List<String> names = <String>[];
    for (final GroupTimelineEntry e in run) {
      String name = e.ackDisplayName;
      if (name.isEmpty && e.agentId.isNotEmpty) name = nameOf(e.agentId);
      if (name.isEmpty && e.senderAgentId.isNotEmpty) {
        name = nameOf(e.senderAgentId);
      }
      if (name.isNotEmpty && !names.contains(name)) names.add(name);
    }
    final String time = _formatTime(run.last.createdAt);
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.sm),
      child: Center(
        child: Text(
          names.isEmpty
              ? trf('已接 · {0}', <Object?>[time])
              : trf('{0} 已接 · {1}',
                  <Object?>[names.join(listSeparator), time]),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: theme.textTheme.labelMedium
              ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
        ),
      ),
    );
  }
}

class _GroupEntryView extends StatelessWidget {
  const _GroupEntryView({
    required this.entry,
    required this.nameOf,
    required this.vendorFor,
    required this.onHandoff,
  });

  final GroupTimelineEntry entry;
  final String Function(String agentId) nameOf;
  final String? Function(String agentId) vendorFor;
  final VoidCallback onHandoff;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    if (entry.isSystem) {
      final String what = entry.status == 'failed' ? tr('任务失败') : tr('任务已取消');
      final String reason = (entry.failureReason ?? '').isEmpty
          ? ''
          : ': ${entry.failureReason}';
      return Padding(
        padding: const EdgeInsets.only(bottom: AppSpacing.sm),
        child: Center(
          child: Text(trf('{0} 的{1}{2} · {3}', <Object?>[entry.displayName, what, reason, _formatTime(entry.createdAt)]),
              style: theme.textTheme.labelMedium
                  ?.copyWith(color: AppColors.statusRed)),
        ),
      );
    }
    if (entry.isMessage) {
      final List<GroupDelivery> skipped =
          entry.deliveries.where((GroupDelivery d) => d.skipped).toList();
      // 成员发的群消息不是"我": 左显带发送者名 (旧版一律右显成主人,
      // 转发的 ack 因此看起来像主人自己在刷屏)。
      final bool own = entry.isOwnMessage;
      final String sender = own
          ? ''
          : (entry.senderDisplayName.isEmpty
              ? nameOf(entry.senderAgentId)
              : entry.senderDisplayName);
      final String header = entry.mentions.isEmpty
          ? (own
              ? trf('我 · 全员 · {0}', <Object?>[_formatTime(entry.createdAt)])
              : trf('{0} · 全员 · {1}',
                  <Object?>[sender, _formatTime(entry.createdAt)]))
          : (own
              ? trf('我 · @{0} · ', <Object?>[entry.mentions.map(nameOf).join(' @')]) +
                  '${_formatTime(entry.createdAt)}'
              : trf('{0} · @{1} · {2}', <Object?>[
                  sender,
                  entry.mentions.map(nameOf).join(' @'),
                  _formatTime(entry.createdAt),
                ]));
      return Align(
        alignment: own ? Alignment.centerRight : Alignment.centerLeft,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: ChatBubbleRow(
            isOwn: own,
            teammateVendor: own ? null : vendorFor(entry.senderAgentId),
            teammateName: own ? '' : sender,
            child: Container(
            margin: const EdgeInsets.only(bottom: AppSpacing.sm),
            padding: const EdgeInsets.all(AppSpacing.md),
            decoration: BoxDecoration(
              color: own ? AppColors.accentMuted : AppColors.glassFill(context),
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(color: AppColors.glassBorder(context)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  header,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.labelMedium,
                ),
                SelectableText(entry.text),
                if (entry.ackedAgentIds.isNotEmpty)
                  Text(
                    trf('已接: {0}', <Object?>[entry.ackedAgentIds.map(nameOf).join(listSeparator)]),
                    style: theme.textTheme.labelMedium,
                  ),
                if (entry.awaitingReplyAgentIds.isNotEmpty)
                  Text(
                    trf('已投递未回复: {0}', <Object?>[entry.awaitingReplyAgentIds.map(nameOf).join(listSeparator)]),
                    style: theme.textTheme.labelMedium,
                  ),
                for (final GroupDelivery d in skipped)
                  Text(trf('未投递 {0}: {1}', <Object?>[nameOf(d.agentId), d.reason ?? tr('不可投')]),
                      style: theme.textTheme.labelMedium
                          ?.copyWith(color: AppColors.statusAmber)),
              ],
            ),
            ),
          ),
        ),
      );
    }
    final bool canHandoff = entry.taskStatus == 'completed';
    final String header = <String>[
      entry.memberRemoved ? trf('{0} (已移出)', <Object?>[entry.displayName]) : entry.displayName,
      if (entry.taskKind == 'handoff') tr('转交任务'),
      taskStatusLabel(entry.taskStatus),
      _formatTime(entry.createdAt),
    ].join(' · ');
    return Align(
      alignment: Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: Padding(
          padding: const EdgeInsets.only(bottom: AppSpacing.sm),
          child: ChatBubbleRow(
            isOwn: false,
            teammateVendor: vendorFor(entry.agentId),
            teammateName: entry.displayName,
            child: Container(
                  padding: const EdgeInsets.all(AppSpacing.md),
                  decoration: BoxDecoration(
                    color: AppColors.glassFill(context),
                    borderRadius: BorderRadius.circular(AppRadius.md),
                    border: Border.all(color: AppColors.glassBorder(context)),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Row(
                        children: <Widget>[
                          Flexible(
                            child: Text(header,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: theme.textTheme.labelMedium),
                          ),
                          PopupMenuButton<String>(
                            tooltip: tr('回复菜单'),
                            padding: EdgeInsets.zero,
                            icon: const Icon(Icons.more_vert, size: 16),
                            onSelected: (String v) {
                              if (v == 'handoff') onHandoff();
                            },
                            itemBuilder: (_) => <PopupMenuEntry<String>>[
                              PopupMenuItem<String>(
                                value: 'handoff',
                                enabled: canHandoff,
                                child: Text(tr('转交给…')),
                              ),
                            ],
                          ),
                        ],
                      ),
                      SelectableText(entry.text),
                    ],
                  ),
                ),
          ),
        ),
      ),
    );
  }
}

class _HandoffChoice {
  const _HandoffChoice(this.agentId, this.note);

  final String agentId;
  final String note;
}

class _HandoffDialog extends StatefulWidget {
  const _HandoffDialog({required this.from, required this.targets});

  final GroupTimelineEntry from;
  final List<GroupChatMember> targets;

  @override
  State<_HandoffDialog> createState() => _HandoffDialogState();
}

class _HandoffDialogState extends State<_HandoffDialog> {
  final TextEditingController _note = TextEditingController();
  late String _target = widget.targets.first.agentId;

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(trf('转交 {0} 的结果', <Object?>[widget.from.displayName])),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            DropdownButtonFormField<String>(
              initialValue: _target,
              decoration: InputDecoration(labelText: tr('转交给')),
              items: <DropdownMenuItem<String>>[
                for (final GroupChatMember m in widget.targets)
                  DropdownMenuItem<String>(
                      value: m.agentId,
                      child: AgentIdentityRow(
                        name: m.displayName,
                        product: m.product,
                      )),
              ],
              onChanged: (String? v) => setState(() => _target = v ?? _target),
            ),
            const SizedBox(height: AppSpacing.md),
            TextField(
              controller: _note,
              maxLines: 3,
              maxLength: kGroupTextMaxLength,
              decoration: InputDecoration(labelText: tr('附言 (可空)')),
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
          onPressed: () =>
              Navigator.of(context).pop(_HandoffChoice(_target, _note.text)),
          child: Text(tr('转交')),
        ),
      ],
    );
  }
}
