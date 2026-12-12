import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/third_party_connectors.dart';
import '../theme/app_theme.dart';

/// 连接器页顶部的"第三方连接"区: GitHub / Crosswalk 填密钥真连,
/// 其余明确标"即将支持"。密钥只进本机安全存储, 页面不回显明文。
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
  }

  Future<void> _connect(ThirdPartyConnection connection) async {
    final String? key = await showDialog<String>(
      context: context,
      builder: (BuildContext dialogContext) =>
          _ConnectDialog(def: connection.def),
    );
    if (key == null || !mounted) return;
    setState(() => _busyIds.add(connection.def.id));
    try {
      await ref
          .read(thirdPartyConnectorStoreProvider)
          .connect(connection.def, key);
      await _load();
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('${connection.def.name} 已连接')));
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            error is ThirdPartyConnectException ? error.message : '连接失败, 请重试',
          ),
        ),
      );
    } finally {
      if (mounted) setState(() => _busyIds.remove(connection.def.id));
    }
  }

  Future<void> _disconnect(ThirdPartyConnection connection) async {
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text('断开 ${connection.def.name}'),
          content: const Text('断开后会删掉存在这台电脑上的密钥, 需要时重新粘贴即可。'),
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
          .disconnect(connection.def);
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
              onDisconnect: () => _disconnect(connection),
            ),
            const SizedBox(height: 8),
          ],
      ],
    );
  }
}

class _ThirdPartyCard extends StatelessWidget {
  const _ThirdPartyCard({
    required this.connection,
    required this.busy,
    required this.onConnect,
    required this.onDisconnect,
  });

  final ThirdPartyConnection connection;
  final bool busy;
  final VoidCallback onConnect;
  final VoidCallback onDisconnect;

  String get _statusLabel {
    if (connection.comingSoon) return '即将支持';
    return connection.connected ? '已连接' : '未连接';
  }

  String get _subtitle {
    final String base = connection.def.description;
    if (!connection.connected) return base;
    final String? label = connection.accountLabel;
    return label == null || label.isEmpty ? base : '$base · $label';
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
        child: Row(
          children: <Widget>[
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
                    _subtitle,
                    style: Theme.of(context).textTheme.bodySmall
                        ?.copyWith(color: colorScheme.onSurfaceVariant),
                  ),
                ],
              ),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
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
              OutlinedButton(
                onPressed: busy ? null : onDisconnect,
                child: const Text('断开'),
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
      ),
    );
  }
}

class _ConnectDialog extends StatefulWidget {
  const _ConnectDialog({required this.def});

  final ThirdPartyConnectorDef def;

  @override
  State<_ConnectDialog> createState() => _ConnectDialogState();
}

class _ConnectDialogState extends State<_ConnectDialog> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _keyController = TextEditingController();
  bool _obscure = true;

  @override
  void dispose() {
    _keyController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('连接 ${widget.def.name}'),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                widget.def.keyHelp,
                style: Theme.of(context).textTheme.bodySmall,
              ),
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
                    (value == null || value.trim().isEmpty) ? '请先粘贴密钥' : null,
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
            Navigator.of(context).pop(_keyController.text);
          },
          child: const Text('校验并连接'),
        ),
      ],
    );
  }
}
