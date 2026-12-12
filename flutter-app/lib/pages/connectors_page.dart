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
import '../widgets/app_top_bar.dart';
import 'third_party_connectors_section.dart';

class ConnectorsPage extends ConsumerStatefulWidget {
  const ConnectorsPage({super.key});

  @override
  ConsumerState<ConnectorsPage> createState() => _ConnectorsPageState();
}

class _ConnectorsPageState extends ConsumerState<ConnectorsPage> {
  // SSE 驱动刷新; 断开超阈值后 30s 降级轮询, UI 标"离线-轮询中"。
  static const Duration _fallbackPollInterval = Duration(seconds: 30);
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _fallbackTimer;
  Timer? _pollTimer;
  Timer? _refreshDebounce;
  bool _fallbackPolling = false;
  List<Connector> _connectors = <Connector>[];
  bool _isLoading = true;
  String? _errorMessage;
  String? _expandedConnectorId;
  final Set<String> _busyConnectorIds = <String>{};

  @override
  void initState() {
    super.initState();
    _fetchConnectors(showLoading: true);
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
      if (event.type.startsWith('connector.') || event.type == 'resync') {
        _scheduleRefresh();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      if (status == EventStreamStatus.connected) {
        _stopFallbackPolling();
      } else if (status == EventStreamStatus.disconnected) {
        // PR #51 P2-6: 截止时间从首次断开算起, 直到流重连; 反复断开不重启定时器。
        _fallbackTimer ??= Timer(AppConfig.eventStreamFallbackAfter, () {
          _fallbackTimer = null;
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
      _fetchConnectors(showLoading: false);
    });
  }

  void _startFallbackPolling() {
    _pollTimer ??= Timer.periodic(_fallbackPollInterval, (_) {
      _fetchConnectors(showLoading: false);
    });
    if (mounted) setState(() => _fallbackPolling = true);
  }

  void _stopFallbackPolling() {
    _fallbackTimer?.cancel();
    _fallbackTimer = null;
    _pollTimer?.cancel();
    _pollTimer = null;
    if (mounted && _fallbackPolling) setState(() => _fallbackPolling = false);
  }

  Future<void> _fetchConnectors({required bool showLoading}) async {
    if (showLoading) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
    }
    try {
      final ApiClient apiClient = ref.read(apiClientProvider);
      final List<Connector> connectors = await apiClient.listConnectors();
      if (!mounted) return;
      setState(() {
        _connectors = connectors;
        _isLoading = false;
        _errorMessage = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _isLoading = false;
        _errorMessage = _messageFor(error);
      });
    }
  }

  String _messageFor(Object error) {
    if (error is ApiException) {
      return error.message;
    }
    return '加载连接器列表失败, 请重试';
  }

  Future<bool> _confirm(String title, String content) async {
    final bool? result = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) {
        return AlertDialog(
          title: Text(title),
          content: Text(content),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(false),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              child: const Text('确认'),
            ),
          ],
        );
      },
    );
    return result ?? false;
  }

  Future<void> _enable(Connector connector) async {
    final bool confirmed = await _confirm(
      '启用连接器',
      '确认启用连接器「${connector.vendor}」(${connector.connectorId}) 吗?',
    );
    if (!confirmed) return;
    await _runAction(connector.connectorId, () async {
      final ApiClient apiClient = ref.read(apiClientProvider);
      await apiClient.enableConnector(connector.connectorId);
    });
  }

  Future<void> _disable(Connector connector) async {
    final bool confirmed = await _confirm(
      '停用连接器',
      '确认停用连接器「${connector.vendor}」(${connector.connectorId}) 吗?',
    );
    if (!confirmed) return;
    await _runAction(connector.connectorId, () async {
      final ApiClient apiClient = ref.read(apiClientProvider);
      await apiClient.disableConnector(connector.connectorId);
    });
  }

  Future<void> _runAction(
      String connectorId, Future<void> Function() action) async {
    setState(() {
      _busyConnectorIds.add(connectorId);
    });
    try {
      await action();
      await _fetchConnectors(showLoading: false);
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_messageFor(error))),
      );
    } finally {
      if (mounted) {
        setState(() {
          _busyConnectorIds.remove(connectorId);
        });
      }
    }
  }

  Future<void> _openCreateDialog() async {
    final Map<String, String>? payload = await showDialog<Map<String, String>>(
      context: context,
      builder: (BuildContext dialogContext) => const _CreateConnectorDialog(),
    );
    if (payload == null) return;
    try {
      final ApiClient apiClient = ref.read(apiClientProvider);
      await apiClient.createConnector(payload);
      if (!mounted) return;
      await _fetchConnectors(showLoading: true);
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_messageFor(error))),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.fromLTRB(
                  AppSpacing.lg, AppSpacing.lg, AppSpacing.lg, AppSpacing.md),
              child: PageHeader(
                title: '连接器',
                titleTrailing: _fallbackPolling
                    ? Text('离线-轮询中',
                        style: Theme.of(context).textTheme.labelMedium)
                    : null,
                actions: <Widget>[
                  FilledButton.icon(
                    onPressed: _openCreateDialog,
                    icon: const Icon(Icons.add),
                    label: const Text('新建连接器'),
                  ),
                ],
              ),
            ),
            if (_errorMessage != null && _connectors.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                child: Row(
                  children: <Widget>[
                    Expanded(
                      child: Text(
                        _errorMessage!,
                        style: Theme.of(context).textTheme.bodySmall?.copyWith(
                              color: Theme.of(context).colorScheme.error,
                            ),
                      ),
                    ),
                    TextButton(
                      onPressed: () => _fetchConnectors(showLoading: true),
                      child: const Text('重试'),
                    ),
                  ],
                ),
              ),
            Expanded(child: _buildBody(context)),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const ThirdPartyConnectorsSection(),
          const SizedBox(height: 16),
          Text('Hub 连接器', style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: 12),
          _buildHubConnectors(context),
        ],
      ),
    );
  }

  Widget _buildHubConnectors(BuildContext context) {
    if (_isLoading && _connectors.isEmpty && _errorMessage == null) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 24),
        child: Center(child: CircularProgressIndicator()),
      );
    }
    if (_errorMessage != null && _connectors.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Text(_errorMessage!,
                  style: Theme.of(context).textTheme.bodyMedium),
              const SizedBox(height: 12),
              OutlinedButton(
                onPressed: () => _fetchConnectors(showLoading: true),
                child: const Text('重试'),
              ),
            ],
          ),
        ),
      );
    }
    if (_connectors.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Center(
          child:
              Text('暂无连接器', style: Theme.of(context).textTheme.bodyMedium),
        ),
      );
    }
    return Column(
      children: <Widget>[
        for (final Connector connector in _connectors) ...<Widget>[
          _ConnectorCard(
            connector: connector,
            expanded: _expandedConnectorId == connector.connectorId,
            busy: _busyConnectorIds.contains(connector.connectorId),
            onTap: () {
              setState(() {
                _expandedConnectorId =
                    _expandedConnectorId == connector.connectorId
                        ? null
                        : connector.connectorId;
              });
            },
            onEnable: () => _enable(connector),
            onDisable: () => _disable(connector),
          ),
          const SizedBox(height: 8),
        ],
      ],
    );
  }
}

class _ConnectorCard extends StatelessWidget {
  const _ConnectorCard({
    required this.connector,
    required this.expanded,
    required this.busy,
    required this.onTap,
    required this.onEnable,
    required this.onDisable,
  });

  final Connector connector;
  final bool expanded;
  final bool busy;
  final VoidCallback onTap;
  final VoidCallback onEnable;
  final VoidCallback onDisable;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.large),
        side: BorderSide(color: colorScheme.outlineVariant),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          InkWell(
            onTap: onTap,
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(connector.vendor,
                            style: Theme.of(context).textTheme.titleSmall),
                        const SizedBox(height: 4),
                        Text(
                          connector.connectorId,
                          style:
                              Theme.of(context).textTheme.bodySmall?.copyWith(
                                    color: colorScheme.onSurfaceVariant,
                                  ),
                        ),
                      ],
                    ),
                  ),
                  Text(connector.apiType,
                      style: Theme.of(context).textTheme.bodySmall),
                  const SizedBox(width: 8),
                  _StatusChip(label: connector.status),
                  const SizedBox(width: 8),
                  Icon(expanded ? Icons.expand_less : Icons.expand_more),
                ],
              ),
            ),
          ),
          if (expanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Divider(color: colorScheme.outlineVariant),
                  const SizedBox(height: 12),
                  _DetailRow(label: '协议版本', value: connector.protocolVersion),
                  const SizedBox(height: 8),
                  _DetailRow(label: 'SDK 版本', value: connector.sdkVersion),
                  const SizedBox(height: 8),
                  _DetailRow(label: '连接器版本', value: connector.connectorVersion),
                  const SizedBox(height: 8),
                  _DetailRow(label: '认证方式', value: connector.authMethod),
                  const SizedBox(height: 8),
                  _DetailRow(label: '地址', value: connector.endpoint),
                  const SizedBox(height: 8),
                  _DetailRow(label: '测试说明', value: connector.testEvidence),
                  const SizedBox(height: 8),
                  _DetailRow(label: '已知限制', value: connector.knownLimits),
                  const SizedBox(height: 16),
                  Row(
                    children: <Widget>[
                      FilledButton(
                        onPressed: busy ? null : onEnable,
                        child: busy
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child:
                                    CircularProgressIndicator(strokeWidth: 2),
                              )
                            : const Text('启用'),
                      ),
                      const SizedBox(width: 12),
                      OutlinedButton(
                        onPressed: busy ? null : onDisable,
                        child: const Text('停用'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    final ColorScheme colorScheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(AppRadius.small),
      ),
      child: Text(label, style: Theme.of(context).textTheme.labelSmall),
    );
  }
}

class _DetailRow extends StatelessWidget {
  const _DetailRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        SizedBox(
          width: 140,
          child: Text(
            label,
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
          ),
        ),
        Expanded(
          child: Text(value.isEmpty ? '-' : value,
              style: Theme.of(context).textTheme.bodySmall),
        ),
      ],
    );
  }
}

class _CreateConnectorDialog extends StatefulWidget {
  const _CreateConnectorDialog();

  @override
  State<_CreateConnectorDialog> createState() => _CreateConnectorDialogState();
}

class _CreateConnectorDialogState extends State<_CreateConnectorDialog> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _connectorIdController = TextEditingController();
  final TextEditingController _vendorController = TextEditingController();
  final TextEditingController _apiTypeController = TextEditingController();
  final TextEditingController _protocolVersionController =
      TextEditingController();
  final TextEditingController _sdkVersionController = TextEditingController();
  final TextEditingController _connectorVersionController =
      TextEditingController();
  final TextEditingController _authMethodController = TextEditingController();
  final TextEditingController _endpointController = TextEditingController();
  final TextEditingController _testEvidenceController = TextEditingController();
  final TextEditingController _knownLimitsController = TextEditingController();

  @override
  void dispose() {
    _connectorIdController.dispose();
    _vendorController.dispose();
    _apiTypeController.dispose();
    _protocolVersionController.dispose();
    _sdkVersionController.dispose();
    _connectorVersionController.dispose();
    _authMethodController.dispose();
    _endpointController.dispose();
    _testEvidenceController.dispose();
    _knownLimitsController.dispose();
    super.dispose();
  }

  String? _requiredValidator(String? value) {
    if (value == null || value.trim().isEmpty) {
      return '必填项';
    }
    return null;
  }

  void _submit() {
    if (!_formKey.currentState!.validate()) return;
    final Map<String, String> payload = <String, String>{};
    void putIfNotEmpty(String key, String value) {
      final trimmed = value.trim();
      if (trimmed.isNotEmpty) payload[key] = trimmed;
    }

    putIfNotEmpty('connector_id', _connectorIdController.text);
    putIfNotEmpty('vendor', _vendorController.text);
    putIfNotEmpty('api_type', _apiTypeController.text);
    // 高级字段默认折叠, 留空时给默认值 (Hub 要求非空), 用户不用填。
    String orDefault(TextEditingController c, String fallback) =>
        c.text.trim().isEmpty ? fallback : c.text.trim();
    payload['protocol_version'] = orDefault(_protocolVersionController, '1.0');
    payload['sdk_version'] = orDefault(_sdkVersionController, '1.0');
    payload['connector_version'] =
        orDefault(_connectorVersionController, '0.1.0');
    payload['auth_method'] = orDefault(_authMethodController, 'api-key');
    putIfNotEmpty('endpoint', _endpointController.text);
    putIfNotEmpty('test_evidence', _testEvidenceController.text);
    putIfNotEmpty('known_limits', _knownLimitsController.text);
    Navigator.of(context).pop(payload);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('新建连接器'),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                TextFormField(
                  controller: _connectorIdController,
                  decoration: const InputDecoration(
                    labelText: '名称 *',
                    hintText: '给连接器起个名字, 如 my-connector',
                  ),
                  validator: _requiredValidator,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _vendorController,
                  decoration: const InputDecoration(
                    labelText: '厂商 *',
                    hintText: '如 Muse / OpenAI',
                  ),
                  validator: _requiredValidator,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _apiTypeController,
                  decoration: const InputDecoration(
                    labelText: '类型 *',
                    hintText: '如 REST / MCP',
                  ),
                  validator: _requiredValidator,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _endpointController,
                  decoration: const InputDecoration(
                    labelText: '地址 *',
                    hintText: 'https://...',
                  ),
                  validator: _requiredValidator,
                ),
                const SizedBox(height: 12),
                ExpansionTile(
                  title: const Text('高级选项'),
                  tilePadding: EdgeInsets.zero,
                  childrenPadding: EdgeInsets.zero,
                  children: <Widget>[
                    TextFormField(
                      controller: _protocolVersionController,
                      decoration: const InputDecoration(
                        labelText: '协议版本',
                        hintText: '不填默认 1.0',
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _sdkVersionController,
                      decoration: const InputDecoration(
                        labelText: 'SDK 版本',
                        hintText: '不填默认 1.0',
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _connectorVersionController,
                      decoration: const InputDecoration(
                        labelText: '连接器版本',
                        hintText: '不填默认 0.1.0',
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _authMethodController,
                      decoration: const InputDecoration(
                        labelText: '认证方式',
                        hintText: '不填默认 api-key',
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _testEvidenceController,
                      decoration: const InputDecoration(labelText: '测试说明'),
                      maxLines: 2,
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _knownLimitsController,
                      decoration: const InputDecoration(labelText: '已知限制'),
                      maxLines: 2,
                    ),
                    const SizedBox(height: 12),
                  ],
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
          onPressed: _submit,
          child: const Text('创建'),
        ),
      ],
    );
  }
}
