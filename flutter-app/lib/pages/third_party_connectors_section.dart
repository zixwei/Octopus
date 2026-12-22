import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/google_oauth.dart';
import '../core/notion_oauth.dart';
import '../core/third_party_connectors.dart';
import '../theme/app_theme.dart';
import '../widgets/password_field.dart';
import '../core/l10n.dart';

/// 连接器页顶部的"第三方连接"区: 每家填密钥/令牌真连, 同一家可连
/// 多个账号, 每账号独立条目独立断开。密钥只进本机安全存储,
/// 页面不回显明文。
class ThirdPartyConnectorsSection extends ConsumerStatefulWidget {
  const ThirdPartyConnectorsSection({super.key});

  @override
  ConsumerState<ThirdPartyConnectorsSection> createState() =>
      _ThirdPartyConnectorsSectionState();
}

class _ThirdPartyConnectorsSectionState
    extends ConsumerState<ThirdPartyConnectorsSection> {
  List<ThirdPartyConnection> _connections = <ThirdPartyConnection>[];
  bool _loading = true;
  String? _error;
  final Set<String> _busyIds = <String>{};
  List<CustomConnector> _custom = <CustomConnector>[];
  // 横排分类标签: null = 全部 (默认显热门 5); 搜索跨分类。
  ThirdPartyCategory? _category;
  String _query = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final List<ThirdPartyConnection> connections = await ref
          .read(thirdPartyConnectorStoreProvider)
          .listConnections();
      if (!mounted) return;
      setState(() {
        _connections = connections;
        _loading = false;
        _error = null;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = tr('读不到本机连接记录, 请重试');
      });
    }
    // 自定义连接器后补, 读不到不挡第三方目录。
    try {
      final List<CustomConnector> custom = await ref
          .read(customConnectorStoreProvider)
          .list();
      if (!mounted) return;
      setState(() => _custom = custom);
    } catch (_) {}
  }

  Future<void> _connect(ThirdPartyConnection connection) async {
    final ({String key, String accountLabel, bool googleLogin, bool notionLogin})?
        result = await showDialog<
            ({String key, String accountLabel, bool googleLogin, bool notionLogin})>(
          context: context,
          builder: (BuildContext dialogContext) =>
              _ConnectDialog(def: connection.def, again: connection.connected),
        );
    if (result == null || !mounted) return;
    setState(() => _busyIds.add(connection.def.id));
    try {
      if (result.notionLogin) {
        // Notion 一键登录: 浏览器选工作区 -> 令牌包存本机, 按工作区名
        // 分条目, 再连第二个工作区不会覆盖第一个; 旧粘贴令牌条目保留。
        final NotionTokens tokens = await NotionSignIn().signIn();
        await ref.read(thirdPartyConnectorStoreProvider).connectVerified(
              connection.def,
              tokens.toJsonString(),
              label: tokens.workspaceName,
            );
      } else if (result.googleLogin) {
        // Google 一键登录: 浏览器选账号 -> 令牌包存本机, 按邮箱分条目,
        // 再连第二个 Google 账号不会覆盖第一个。Gmail 只申请 Gmail
        // 只读, Workspace 申请 Drive/Gmail/Calendar 只读。
        final GoogleWorkspaceTokens tokens = await GoogleWorkspaceSignIn(
          scope: connection.def.googleScope.isEmpty
              ? googleWorkspaceScope
              : connection.def.googleScope,
        ).signIn();
        await ref
            .read(thirdPartyConnectorStoreProvider)
            .connectGoogleTokens(
              connection.def,
              accessToken: tokens.accessToken,
              secretValue: tokens.toJsonString(),
              label: tokens.email,
              grantedScope: tokens.scope,
            );
      } else {
        await ref
            .read(thirdPartyConnectorStoreProvider)
            .connect(connection.def, result.key);
      }
      await _load();
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(trf('{0} 已连接', <Object?>[connection.def.name]))));
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException
                ? error.message
                : error is GoogleSignInException
                    ? error.message
                    : tr('连接失败, 请重试'),
          ),
        ),
      );
    } finally {
      if (mounted) setState(() => _busyIds.remove(connection.def.id));
    }
  }

  Future<void> _disconnect(
    ThirdPartyConnection connection,
    ThirdPartyAccount account,
  ) async {
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text(trf('断开 {0} · {1}', <Object?>[connection.def.name, account.displayLabel])),
          content: Text(
            tr('断开后会删掉这个账号存在这台电脑上的密钥, ') +
            tr('其他账号不受影响, 需要时重新粘贴即可。'),
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: Text(tr('取消')),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: Text(tr('断开')),
            ),
          ],
        );
      },
    );
    if (confirmed != true || !mounted) return;
    setState(() => _busyIds.add(connection.def.id));
    try {
      await ref
          .read(thirdPartyConnectorStoreProvider)
          .disconnectAccount(connection.def, account.accountId);
      await _load();
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(tr('断开失败, 请重试'))));
    } finally {
      if (mounted) setState(() => _busyIds.remove(connection.def.id));
    }
  }


  /// 默认热门 5: 已连接优先, 其次预置目录序 (调用量无数据不编)。
  List<ThirdPartyConnection> get _visible {
    final String q = _query.trim().toLowerCase();
    if (q.isNotEmpty) {
      return _connections
          .where((ThirdPartyConnection c) =>
              c.def.name.toLowerCase().contains(q) ||
              c.def.id.toLowerCase().contains(q))
          .toList();
    }
    if (_category != null) {
      return _connections
          .where((ThirdPartyConnection c) => c.def.category == _category)
          .toList();
    }
    final List<ThirdPartyConnection> sorted =
        List<ThirdPartyConnection>.of(_connections);
    sorted.sort((ThirdPartyConnection a, ThirdPartyConnection b) {
      if (a.connected != b.connected) return a.connected ? -1 : 1;
      return _connections.indexOf(a).compareTo(_connections.indexOf(b));
    });
    return sorted.take(5).toList();
  }

  Widget _buildCategoryBar(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: <Widget>[
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: ChoiceChip(
                  label: Text('${tr('全部')} (${_connections.length})'),
                  selected: _category == null,
                  onSelected: (_) => setState(() => _category = null),
                ),
              ),
              for (final ThirdPartyCategory category
                  in ThirdPartyCategory.values)
                if (_connections.any(
                    (ThirdPartyConnection c) => c.def.category == category))
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      label: Text(
                          '${category.label} (${_connections.where((ThirdPartyConnection c) => c.def.category == category).length})'),
                      selected: _category == category,
                      onSelected: (_) =>
                          setState(() => _category = category),
                    ),
                  ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          decoration: InputDecoration(
            hintText: tr('搜索连接器'),
            prefixIcon: const Icon(Icons.search, size: 18),
            isDense: true,
            border: const OutlineInputBorder(),
          ),
          onChanged: (String v) => setState(() => _query = v),
        ),
        if (_category == null && _query.trim().isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(tr('热门连接器'),
                style: Theme.of(context).textTheme.titleSmall),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(tr('第三方连接'), style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 4),
        Text(
          tr('连上后 agent 可以用这些服务干活。密钥加密存入云端 Hub 密钥库, 本机只作缓存。'),
          style: Theme.of(context).textTheme.bodySmall
              ?.copyWith(color: Theme.of(context).colorScheme.onSurfaceVariant),
        ),
        const SizedBox(height: 12),
        if (_loading)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 16),
            child: Center(child: CircularProgressIndicator()),
          )
        else if (_error != null)
          Row(
            children: <Widget>[
              Expanded(child: Text(_error!)),
              TextButton(onPressed: _load, child: Text(tr('重试'))),
            ],
          )
        else
          // 横排分类标签 + 默认热门 5 (2026-12-22 主人定):
          // 全部 = 热门 5 (已连接优先, 其次预置目录序, 调用量
          // 无数据不编); 点分类只显该类; 搜索跨分类全库匹配。
          _buildCategoryBar(context),
          const SizedBox(height: 8),
          for (final ThirdPartyConnection connection in _visible)
            ...<Widget>[
              _ThirdPartyCard(
                connection: connection,
                busy: _busyIds.contains(connection.def.id),
                onConnect: () => _connect(connection),
                onDisconnectAccount: (ThirdPartyAccount account) =>
                    _disconnect(connection, account),
              ),
              const SizedBox(height: 8),
            ],
          if (_visible.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 16),
              child: Text(tr('这一类暂无连接器')),
            ),
        if (!_loading && _error == null) ...<Widget>[
          const SizedBox(height: 16),
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  tr('自定义连接器'),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              OutlinedButton.icon(
                onPressed: _addCustom,
                icon: const Icon(Icons.add, size: 18),
                label: Text(tr('新建自定义连接器')),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            tr('自己加的服务: 填名称、服务地址和密钥, 密钥只存在这台电脑的安全存储里。'),
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 12),
          if (_custom.isEmpty)
            Text(
              tr('还没有自定义连接器'),
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final CustomConnector custom in _custom) ...<Widget>[
              _CustomCard(
                custom: custom,
                busy: _busyIds.contains(custom.id),
                onConnect: () => _connectCustom(custom),
                onDisconnectAccount: (ThirdPartyAccount account) =>
                    _disconnectCustom(custom, account),
                onDelete: () => _deleteCustom(custom),
              ),
              const SizedBox(height: 8),
            ],
        ],
      ],
    );
  }

  Future<void> _addCustom() async {
    final _CustomFormResult? result = await showDialog<_CustomFormResult>(
      context: context,
      builder: (BuildContext dialogContext) => const _CustomConnectorDialog(),
    );
    if (result == null || !mounted) return;
    try {
      await ref
          .read(customConnectorStoreProvider)
          .add(
            name: result.name,
            description: result.description,
            baseUrl: result.baseUrl,
            iconBase64: result.iconBase64,
            key: result.key,
            accountLabel: result.accountLabel,
          );
      await _load();
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(trf('{0} 已添加', <Object?>[result.name]))));
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException ? error.message : tr('添加失败, 请重试'),
          ),
        ),
      );
    }
  }

  Future<void> _connectCustom(CustomConnector custom) async {
    final ({String key, String accountLabel, bool googleLogin, bool notionLogin})?
        result = await showDialog<
            ({String key, String accountLabel, bool googleLogin, bool notionLogin})>(
          context: context,
          builder: (BuildContext dialogContext) =>
              _ConnectDialog(def: _customDef(custom), askAccountLabel: true),
        );
    if (result == null || !mounted) return;
    setState(() => _busyIds.add(custom.id));
    try {
      await ref
          .read(customConnectorStoreProvider)
          .connect(custom.id, result.key, accountLabel: result.accountLabel);
      await _load();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException
                ? error.message
                : error is GoogleSignInException
                    ? error.message
                    : tr('连接失败, 请重试'),
          ),
        ),
      );
    } finally {
      if (mounted) setState(() => _busyIds.remove(custom.id));
    }
  }

  ThirdPartyConnectorDef _customDef(CustomConnector custom) {
    return ThirdPartyConnectorDef(
      id: custom.id,
      name: custom.name,
      description: custom.description,
      authKind: ThirdPartyAuthKind.apiKey,
      keyHint: tr('密钥 / 令牌'),
      keyHelp: trf('粘贴 {0} 的密钥。密钥加密存入云端 Hub 密钥库, 本机只作缓存。', <Object?>[custom.name]),
    );
  }

  Future<void> _disconnectCustom(
    CustomConnector custom,
    ThirdPartyAccount account,
  ) async {
    setState(() => _busyIds.add(custom.id));
    try {
      await ref
          .read(customConnectorStoreProvider)
          .disconnect(custom.id, accountId: account.accountId);
      await _load();
    } finally {
      if (mounted) setState(() => _busyIds.remove(custom.id));
    }
  }

  Future<void> _deleteCustom(CustomConnector custom) async {
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text(trf('删除 {0}', <Object?>[custom.name])),
          content: Text(tr('删除后这个自定义连接器和存在这台电脑上的密钥都会删掉。')),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: Text(tr('取消')),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: Text(tr('删除')),
            ),
          ],
        );
      },
    );
    if (confirmed != true || !mounted) return;
    await ref.read(customConnectorStoreProvider).delete(custom.id);
    await _load();
  }
}

class _ThirdPartyCard extends StatelessWidget {
  const _ThirdPartyCard({
    required this.connection,
    required this.busy,
    required this.onConnect,
    required this.onDisconnectAccount,
  });

  final ThirdPartyConnection connection;
  final bool busy;
  final VoidCallback onConnect;
  final void Function(ThirdPartyAccount account) onDisconnectAccount;

  String get _statusLabel {
    if (connection.comingSoon) return tr('即将支持');
    if (!connection.connected) return tr('未连接');
    if (connection.accounts.every(
      (ThirdPartyAccount a) => a.cloudDegraded,
    )) {
      return tr('云端降级');
    }
    return connection.accounts.length > 1
        ? trf('已连接 {0} 个账号', <Object?>[connection.accounts.length])
        : tr('已连接');
  }

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.large),
        side: BorderSide(color: colorScheme.outlineVariant),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                _ConnectorLogo(logoAsset: connection.def.logoAsset),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        connection.def.name,
                        style: Theme.of(context).textTheme.titleSmall,
                      ),
                      const SizedBox(height: 4),
                      Text(
                        connection.def.description,
                        style: Theme.of(context).textTheme.bodySmall
                            ?.copyWith(color: colorScheme.onSurfaceVariant),
                      ),
                    ],
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                  decoration: BoxDecoration(
                    color: connection.connected
                        ? colorScheme.primaryContainer
                        : colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(AppRadius.small),
                  ),
                  child: Text(
                    _statusLabel,
                    style: Theme.of(context).textTheme.labelSmall,
                  ),
                ),
                const SizedBox(width: 12),
                if (connection.comingSoon)
                  OutlinedButton(onPressed: null, child: Text(tr('即将支持')))
                else if (connection.connected)
                  OutlinedButton.icon(
                    onPressed: busy ? null : onConnect,
                    icon: const Icon(Icons.add, size: 18),
                    label: Text(tr('再连接一个')),
                  )
                else
                  FilledButton(
                    onPressed: busy ? null : onConnect,
                    child: busy
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Text(tr('连接')),
                  ),
              ],
            ),
            for (final ThirdPartyAccount account
                in connection.accounts) ...<Widget>[
              const SizedBox(height: 10),
              _AccountRow(
                account: account,
                busy: busy,
                onDisconnect: () => onDisconnectAccount(account),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// 已连接账号一行: 头像首字 + 账号名 + 独立断开。
class _AccountRow extends StatelessWidget {
  const _AccountRow({
    required this.account,
    required this.busy,
    required this.onDisconnect,
  });

  final ThirdPartyAccount account;
  final bool busy;
  final VoidCallback onDisconnect;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    final String label = account.displayLabel;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: colorScheme.surfaceContainerHighest.withValues(alpha: 0.5),
        borderRadius: BorderRadius.circular(AppRadius.small),
      ),
      child: Row(
        children: <Widget>[
          CircleAvatar(
            radius: 14,
            backgroundColor: colorScheme.primaryContainer,
            child: Text(
              label.isEmpty ? '?' : label.characters.first.toUpperCase(),
              style: Theme.of(context).textTheme.labelMedium,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              account.cloudPendingSync
                  ? '$label · ${tr('待同步')}'
                  : account.cloudDegraded
                      ? '$label · ${tr('云端降级')}'
                      : label,
              style: Theme.of(context).textTheme.bodyMedium,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          // 状态只在卡片头显示, 账号行不重复"已连接" (主人 2026-12-13)。
          OutlinedButton(
            onPressed: busy ? null : onDisconnect,
            child: Text(tr('断开')),
          ),
        ],
      ),
    );
  }
}

class _ConnectDialog extends StatefulWidget {
  const _ConnectDialog({
    required this.def,
    this.again = false,
    this.askAccountLabel = false,
  });

  final ThirdPartyConnectorDef def;

  /// 已有账号时再连一个, 标题明示不会覆盖已有账号。
  final bool again;

  /// 自定义连接器没有探活标识, 让用户给账号起备注名。
  final bool askAccountLabel;

  @override
  State<_ConnectDialog> createState() => _ConnectDialogState();
}

class _ConnectDialogState extends State<_ConnectDialog> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _keyController = TextEditingController();
  final TextEditingController _labelController = TextEditingController();

  @override
  void dispose() {
    _keyController.dispose();
    _labelController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(
        widget.again ? trf('再连接一个 {0} 账号', <Object?>[widget.def.name]) : trf('连接 {0}', <Object?>[widget.def.name]),
      ),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                widget.again
                    ? trf('{0}\n这是新增一个账号, 已连接的账号不会被覆盖。', <Object?>[widget.def.keyHelp])
                    : widget.def.keyHelp,
                style: Theme.of(context).textTheme.bodySmall,
              ),
              if (widget.def.googleSignIn || widget.def.notionSignIn) ...<Widget>[
                const SizedBox(height: 16),
                FilledButton.icon(
                  onPressed: () => Navigator.of(context).pop((
                    key: '',
                    accountLabel: '',
                    googleLogin: widget.def.googleSignIn,
                    notionLogin: widget.def.notionSignIn,
                  )),
                  icon: const Icon(Icons.login, size: 18),
                  label: Text(widget.def.notionSignIn
                      ? tr('用 Notion 登录连接')
                      : tr('用 Google 登录连接')),
                ),
                const SizedBox(height: 12),
                Row(
                  children: <Widget>[
                    Expanded(child: Divider()),
                    Padding(
                      padding: EdgeInsets.symmetric(horizontal: 8),
                      child: Text(tr('或粘贴令牌')),
                    ),
                    Expanded(child: Divider()),
                  ],
                ),
              ],
              if (widget.askAccountLabel) ...<Widget>[
                const SizedBox(height: 12),
                TextFormField(
                  controller: _labelController,
                  decoration: InputDecoration(
                    labelText: tr('账号备注名 (可选)'),
                    hintText: tr('如 工作账号 / 个人账号'),
                  ),
                ),
              ],
              const SizedBox(height: 12),
              PasswordTextFormField(
                controller: _keyController,
                labelText: widget.def.keyHint,
                validator: (String? value) =>
                    (value == null || value.trim().isEmpty)
                    ? tr('请先粘贴密钥')
                    : null,
              ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: () {
            if (!_formKey.currentState!.validate()) return;
            Navigator.of(context).pop((
              key: _keyController.text,
              accountLabel: _labelController.text.trim(),
              googleLogin: false,
              notionLogin: false,
            ));
          },
          child: Text(tr('校验并连接')),
        ),
      ],
    );
  }
}

/// 官方 logo 瓦片: 44px 圆角, 深色底可辨; 无 logo 时用插头图标。
class _ConnectorLogo extends StatelessWidget {
  const _ConnectorLogo({this.logoAsset, this.iconBytes});

  final String? logoAsset;
  final Uint8List? iconBytes;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    Widget child;
    if (iconBytes != null) {
      child = Image.memory(iconBytes!, fit: BoxFit.cover);
    } else if (logoAsset != null) {
      child = Padding(
        padding: const EdgeInsets.all(6),
        child: Image.asset(logoAsset!, fit: BoxFit.contain),
      );
    } else {
      // 自定义连接器默认专属图标。
      child = Icon(
        Icons.extension,
        size: 24,
        color: colorScheme.onPrimaryContainer,
      );
    }
    return Container(
      width: 44,
      height: 44,
      decoration: BoxDecoration(
        color: colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(AppRadius.small),
      ),
      clipBehavior: Clip.antiAlias,
      child: child,
    );
  }
}

class _CustomCard extends StatelessWidget {
  const _CustomCard({
    required this.custom,
    required this.busy,
    required this.onConnect,
    required this.onDisconnectAccount,
    required this.onDelete,
  });

  final CustomConnector custom;
  final bool busy;
  final VoidCallback onConnect;
  final void Function(ThirdPartyAccount account) onDisconnectAccount;
  final VoidCallback onDelete;

  Uint8List? get _iconBytes {
    final String? icon = custom.iconBase64;
    if (icon == null) return null;
    try {
      return base64Decode(icon);
    } catch (_) {
      return null;
    }
  }

  String get _subtitle {
    final List<String> parts = <String>[
      if (custom.description.isNotEmpty) custom.description,
      if (custom.baseUrl.isNotEmpty) custom.baseUrl,
    ];
    return parts.isEmpty ? tr('自定义连接器') : parts.join(' · ');
  }

  String get _statusLabel {
    if (!custom.connected) return tr('未连接');
    return custom.accounts.length > 1
        ? trf('已连接 {0} 个账号', <Object?>[custom.accounts.length])
        : tr('已连接');
  }

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.large),
        side: BorderSide(color: colorScheme.outlineVariant),
      ),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                _ConnectorLogo(iconBytes: _iconBytes),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        custom.name,
                        style: Theme.of(context).textTheme.titleSmall,
                      ),
                      const SizedBox(height: 4),
                      Text(
                        _subtitle,
                        style: Theme.of(context).textTheme.bodySmall
                            ?.copyWith(color: colorScheme.onSurfaceVariant),
                      ),
                    ],
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                  decoration: BoxDecoration(
                    color: custom.connected
                        ? colorScheme.primaryContainer
                        : colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(AppRadius.small),
                  ),
                  child: Text(
                    _statusLabel,
                    style: Theme.of(context).textTheme.labelSmall,
                  ),
                ),
                const SizedBox(width: 12),
                if (custom.connected)
                  OutlinedButton.icon(
                    onPressed: busy ? null : onConnect,
                    icon: const Icon(Icons.add, size: 18),
                    label: Text(tr('再连接一个')),
                  )
                else
                  FilledButton(
                    onPressed: busy ? null : onConnect,
                    child: Text(tr('连接')),
                  ),
                IconButton(
                  tooltip: tr('删除'),
                  onPressed: busy ? null : onDelete,
                  icon: const Icon(Icons.delete_outline),
                ),
              ],
            ),
            for (final ThirdPartyAccount account
                in custom.accounts) ...<Widget>[
              const SizedBox(height: 10),
              _AccountRow(
                account: account,
                busy: busy,
                onDisconnect: () => onDisconnectAccount(account),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _CustomFormResult {
  const _CustomFormResult({
    required this.name,
    required this.description,
    required this.baseUrl,
    required this.key,
    this.iconBase64,
    this.accountLabel = '',
  });

  final String name;
  final String description;
  final String baseUrl;
  final String key;
  final String? iconBase64;
  final String accountLabel;
}

/// 新建自定义连接器表单: 名称必填, 说明/服务地址/密钥可选,
/// 图标可上传图片, 不上传用默认专属图标。
class _CustomConnectorDialog extends StatefulWidget {
  const _CustomConnectorDialog();

  @override
  State<_CustomConnectorDialog> createState() => _CustomConnectorDialogState();
}

class _CustomConnectorDialogState extends State<_CustomConnectorDialog> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _nameController = TextEditingController();
  final TextEditingController _descController = TextEditingController();
  final TextEditingController _urlController = TextEditingController();
  final TextEditingController _keyController = TextEditingController();
  final TextEditingController _labelController = TextEditingController();
  Uint8List? _iconBytes;
  String? _iconError;

  @override
  void dispose() {
    _nameController.dispose();
    _descController.dispose();
    _urlController.dispose();
    _keyController.dispose();
    _labelController.dispose();
    super.dispose();
  }

  Future<void> _pickIcon() async {
    final FilePickerResult? picked = await FilePicker.platform.pickFiles(
      type: FileType.image,
      withData: true,
    );
    final Uint8List? bytes = picked?.files.single.bytes;
    if (bytes == null || !mounted) return;
    if (base64Encode(bytes).length > CustomConnectorStore.maxIconBase64Length) {
      setState(() => _iconError = tr('图标图片太大了, 换一张小一点的'));
      return;
    }
    setState(() {
      _iconBytes = bytes;
      _iconError = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(tr('新建自定义连接器')),
      content: SizedBox(
        width: 440,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    _ConnectorLogo(iconBytes: _iconBytes),
                    const SizedBox(width: 12),
                    OutlinedButton.icon(
                      onPressed: _pickIcon,
                      icon: const Icon(Icons.image_outlined, size: 18),
                      label: Text(_iconBytes == null ? tr('上传图标') : tr('换图标')),
                    ),
                    if (_iconBytes != null)
                      TextButton(
                        onPressed: () => setState(() => _iconBytes = null),
                        child: Text(tr('用默认图标')),
                      ),
                  ],
                ),
                if (_iconError != null) ...<Widget>[
                  const SizedBox(height: 6),
                  Text(
                    _iconError!,
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                TextFormField(
                  controller: _nameController,
                  decoration: InputDecoration(labelText: tr('名称')),
                  validator: (String? value) =>
                      (value == null || value.trim().isEmpty)
                      ? tr('请先填连接器名称')
                      : null,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _descController,
                  decoration: InputDecoration(
                    labelText: tr('说明 (可选)'),
                    hintText: tr('这个服务是干什么的'),
                  ),
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _urlController,
                  decoration: InputDecoration(
                    labelText: tr('服务地址 (可选)'),
                    hintText: 'https://api.example.com',
                  ),
                  keyboardType: TextInputType.url,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _labelController,
                  decoration: InputDecoration(
                    labelText: tr('账号备注名 (可选)'),
                    hintText: tr('如 工作账号 / 个人账号'),
                  ),
                ),
                const SizedBox(height: 12),
                PasswordTextFormField(
                  controller: _keyController,
                  labelText: tr('密钥 / 令牌 (可选)'),
                  hintText: tr('填了即已连接, 只存在这台电脑的安全存储里'),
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
          onPressed: () {
            if (!_formKey.currentState!.validate()) return;
            Navigator.of(context).pop(
              _CustomFormResult(
                name: _nameController.text.trim(),
                description: _descController.text.trim(),
                baseUrl: _urlController.text.trim(),
                key: _keyController.text.trim(),
                iconBase64: _iconBytes == null
                    ? null
                    : base64Encode(_iconBytes!),
                accountLabel: _labelController.text.trim(),
              ),
            );
          },
          child: Text(tr('添加')),
        ),
      ],
    );
  }
}
