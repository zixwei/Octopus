import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/google_oauth.dart';
import '../core/microsoft_oauth.dart';
import '../core/third_party_connectors.dart';
import '../theme/app_theme.dart';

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
        _error = '读不到本机连接记录, 请重试';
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
    final ({String key, String baseUrl, String accountLabel, bool googleLogin, bool microsoftLogin})?
        result = await showDialog<
            ({String key, String baseUrl, String accountLabel, bool googleLogin, bool microsoftLogin})>(
          context: context,
          builder: (BuildContext dialogContext) =>
              _ConnectDialog(def: connection.def, again: connection.connected),
        );
    if (result == null || !mounted) return;
    setState(() => _busyIds.add(connection.def.id));
    try {
      if (result.microsoftLogin) {
        // 微软一键登录: 浏览器选账号 -> 令牌包存本机, 按邮箱分条目,
        // 再连第二个微软账号不会覆盖第一个。邮箱只读 (Mail.Read)。
        final MicrosoftOutlookTokens tokens =
            await MicrosoftOutlookSignIn().signIn();
        await ref.read(thirdPartyConnectorStoreProvider).connectVerified(
              connection.def,
              tokens.toJsonString(),
              label: tokens.email,
            );
      } else if (result.googleLogin) {
        // Google 一键登录: 浏览器选账号 -> 令牌包存本机, 按邮箱分条目,
        // 再连第二个 Google 账号不会覆盖第一个。
        final GoogleWorkspaceTokens tokens =
            await GoogleWorkspaceSignIn().signIn();
        await ref.read(thirdPartyConnectorStoreProvider).connectVerified(
              connection.def,
              tokens.toJsonString(),
              label: tokens.email,
            );
      } else {
        await ref
            .read(thirdPartyConnectorStoreProvider)
            .connect(connection.def, result.key, baseUrl: result.baseUrl);
      }
      await _load();
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('${connection.def.name} 已连接')));
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException
                ? error.message
                : error is GoogleSignInException
                    ? error.message
                    : error is MicrosoftSignInException
                        ? error.message
                        : '连接失败, 请重试',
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
          title: Text('断开 ${connection.def.name} · ${account.displayLabel}'),
          content: const Text(
            '断开后会删掉这个账号存在这台电脑上的密钥, '
            '其他账号不受影响, 需要时重新粘贴即可。',
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('断开'),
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
          .showSnackBar(const SnackBar(content: Text('断开失败, 请重试')));
    } finally {
      if (mounted) setState(() => _busyIds.remove(connection.def.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text('第三方连接', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 4),
        Text(
          '连上后 agent 可以用这些服务干活。密钥只存在这台电脑的安全存储里, 不会发给 Hub。',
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
              TextButton(onPressed: _load, child: const Text('重试')),
            ],
          )
        else
          for (final ThirdPartyConnection connection
              in _connections) ...<Widget>[
            _ThirdPartyCard(
              connection: connection,
              busy: _busyIds.contains(connection.def.id),
              onConnect: () => _connect(connection),
              onDisconnectAccount: (ThirdPartyAccount account) =>
                  _disconnect(connection, account),
            ),
            const SizedBox(height: 8),
          ],
        if (!_loading && _error == null) ...<Widget>[
          const SizedBox(height: 16),
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  '自定义连接器',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              OutlinedButton.icon(
                onPressed: _addCustom,
                icon: const Icon(Icons.add, size: 18),
                label: const Text('新建自定义连接器'),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '自己加的服务: 填名称、服务地址和密钥, 密钥只存在这台电脑的安全存储里。',
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 12),
          if (_custom.isEmpty)
            Text(
              '还没有自定义连接器',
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
          .showSnackBar(SnackBar(content: Text('${result.name} 已添加')));
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException ? error.message : '添加失败, 请重试',
          ),
        ),
      );
    }
  }

  Future<void> _connectCustom(CustomConnector custom) async {
    final ({String key, String baseUrl, String accountLabel, bool googleLogin, bool microsoftLogin})?
        result = await showDialog<
            ({String key, String baseUrl, String accountLabel, bool googleLogin, bool microsoftLogin})>(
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
                    : error is MicrosoftSignInException
                        ? error.message
                        : '连接失败, 请重试',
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
      keyHint: '密钥 / 令牌',
      keyHelp: '粘贴 ${custom.name} 的密钥。密钥只存在这台电脑的安全存储里, 不会发给 Hub。',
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
          title: Text('删除 ${custom.name}'),
          content: const Text('删除后这个自定义连接器和存在这台电脑上的密钥都会删掉。'),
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
    if (connection.comingSoon) return '即将支持';
    if (!connection.connected) return '未连接';
    return connection.accounts.length > 1
        ? '已连接 ${connection.accounts.length} 个账号'
        : '已连接';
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
                  const OutlinedButton(onPressed: null, child: Text('即将支持'))
                else if (connection.connected)
                  OutlinedButton.icon(
                    onPressed: busy ? null : onConnect,
                    icon: const Icon(Icons.add, size: 18),
                    label: const Text('再连接一个'),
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
                        : const Text('连接'),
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
              label,
              style: Theme.of(context).textTheme.bodyMedium,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          // 状态只在卡片头显示, 账号行不重复"已连接" (主人 2026-12-13)。
          OutlinedButton(
            onPressed: busy ? null : onDisconnect,
            child: const Text('断开'),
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
  late final TextEditingController _urlController = TextEditingController(
    text: widget.def.defaultBaseUrl,
  );
  bool _obscure = true;

  @override
  void dispose() {
    _keyController.dispose();
    _labelController.dispose();
    _urlController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(
        widget.again ? '再连接一个 ${widget.def.name} 账号' : '连接 ${widget.def.name}',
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
                    ? '${widget.def.keyHelp}\n这是新增一个账号, 已连接的账号不会被覆盖。'
                    : widget.def.keyHelp,
                style: Theme.of(context).textTheme.bodySmall,
              ),
              if (widget.def.googleSignIn) ...<Widget>[
                const SizedBox(height: 16),
                FilledButton.icon(
                  onPressed: () => Navigator.of(context).pop((
                    key: '',
                    baseUrl: '',
                    accountLabel: '',
                    googleLogin: true,
                    microsoftLogin: false,
                  )),
                  icon: const Icon(Icons.login, size: 18),
                  label: const Text('用 Google 登录连接'),
                ),
                const SizedBox(height: 12),
                const Row(
                  children: <Widget>[
                    Expanded(child: Divider()),
                    Padding(
                      padding: EdgeInsets.symmetric(horizontal: 8),
                      child: Text('或粘贴令牌'),
                    ),
                    Expanded(child: Divider()),
                  ],
                ),
              ],
              if (widget.def.microsoftSignIn) ...<Widget>[
                const SizedBox(height: 16),
                FilledButton.icon(
                  onPressed: () => Navigator.of(context).pop((
                    key: '',
                    baseUrl: '',
                    accountLabel: '',
                    googleLogin: false,
                    microsoftLogin: true,
                  )),
                  icon: const Icon(Icons.login, size: 18),
                  label: const Text('用微软登录连接'),
                ),
                const SizedBox(height: 12),
                const Row(
                  children: <Widget>[
                    Expanded(child: Divider()),
                    Padding(
                      padding: EdgeInsets.symmetric(horizontal: 8),
                      child: Text('或粘贴令牌'),
                    ),
                    Expanded(child: Divider()),
                  ],
                ),
              ],
              if (widget.askAccountLabel) ...<Widget>[
                const SizedBox(height: 12),
                TextFormField(
                  controller: _labelController,
                  decoration: const InputDecoration(
                    labelText: '账号备注名 (可选)',
                    hintText: '如 工作账号 / 个人账号',
                  ),
                ),
              ],
              if (widget.def.hasBaseUrl) ...<Widget>[
                const SizedBox(height: 12),
                TextFormField(
                  controller: _urlController,
                  keyboardType: TextInputType.url,
                  decoration: const InputDecoration(
                    labelText: '服务地址',
                    hintText: 'http://127.0.0.1:8321',
                  ),
                  validator: (String? value) {
                    if (value == null || value.trim().isEmpty) {
                      return '请填服务地址';
                    }
                    return widget.def.loopbackOnly
                        ? loopbackBaseUrlError(value)
                        : null;
                  },
                ),
              ],
              const SizedBox(height: 12),
              TextFormField(
                controller: _keyController,
                obscureText: _obscure,
                autocorrect: false,
                enableSuggestions: false,
                decoration: InputDecoration(
                  labelText: widget.def.keyHint,
                  suffixIcon: IconButton(
                    icon: Icon(
                      _obscure ? Icons.visibility : Icons.visibility_off,
                    ),
                    onPressed: () => setState(() => _obscure = !_obscure),
                  ),
                ),
                validator: (String? value) =>
                    (!widget.def.keyOptional &&
                        (value == null || value.trim().isEmpty))
                    ? '请先粘贴密钥'
                    : null,
              ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: () {
            if (!_formKey.currentState!.validate()) return;
            Navigator.of(context).pop((
              key: _keyController.text,
              baseUrl: _urlController.text.trim(),
              accountLabel: _labelController.text.trim(),
              googleLogin: false,
              microsoftLogin: false,
            ));
          },
          child: const Text('校验并连接'),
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
    return parts.isEmpty ? '自定义连接器' : parts.join(' · ');
  }

  String get _statusLabel {
    if (!custom.connected) return '未连接';
    return custom.accounts.length > 1
        ? '已连接 ${custom.accounts.length} 个账号'
        : '已连接';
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
                    label: const Text('再连接一个'),
                  )
                else
                  FilledButton(
                    onPressed: busy ? null : onConnect,
                    child: const Text('连接'),
                  ),
                IconButton(
                  tooltip: '删除',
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
      setState(() => _iconError = '图标图片太大了, 换一张小一点的');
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
      title: const Text('新建自定义连接器'),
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
                      label: Text(_iconBytes == null ? '上传图标' : '换图标'),
                    ),
                    if (_iconBytes != null)
                      TextButton(
                        onPressed: () => setState(() => _iconBytes = null),
                        child: const Text('用默认图标'),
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
                  decoration: const InputDecoration(labelText: '名称'),
                  validator: (String? value) =>
                      (value == null || value.trim().isEmpty)
                      ? '请先填连接器名称'
                      : null,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _descController,
                  decoration: const InputDecoration(
                    labelText: '说明 (可选)',
                    hintText: '这个服务是干什么的',
                  ),
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _urlController,
                  decoration: const InputDecoration(
                    labelText: '服务地址 (可选)',
                    hintText: 'https://api.example.com',
                  ),
                  keyboardType: TextInputType.url,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _labelController,
                  decoration: const InputDecoration(
                    labelText: '账号备注名 (可选)',
                    hintText: '如 工作账号 / 个人账号',
                  ),
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _keyController,
                  obscureText: true,
                  autocorrect: false,
                  enableSuggestions: false,
                  decoration: const InputDecoration(
                    labelText: '密钥 / 令牌 (可选)',
                    hintText: '填了即已连接, 只存在这台电脑的安全存储里',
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
          child: const Text('取消'),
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
          child: const Text('添加'),
        ),
      ],
    );
  }
}
