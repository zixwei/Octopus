import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:window_manager/window_manager.dart';

import 'core/api_client.dart';
import 'core/auth_store.dart';
import 'core/errors.dart';
import 'pages/agents_page.dart';
import 'pages/approvals_page.dart';
import 'pages/budget_page.dart';
import 'pages/connectors_page.dart';
import 'pages/tasks_page.dart';
import 'theme/app_theme.dart';

final GlobalKey<ScaffoldMessengerState> rootScaffoldMessengerKey =
    GlobalKey<ScaffoldMessengerState>();

/// 全局错误提示, 供任意位置调用。
void showGlobalError(String message) {
  final ScaffoldMessengerState? messenger =
      rootScaffoldMessengerKey.currentState;
  messenger?.showSnackBar(SnackBar(content: Text(message)));
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await windowManager.ensureInitialized();
  const WindowOptions windowOptions = WindowOptions(
    size: Size(1280, 800),
    minimumSize: Size(1120, 720),
    title: 'Agent Fleet',
    center: true,
  );
  await windowManager.waitUntilReadyToShow(windowOptions, () async {
    await windowManager.show();
    await windowManager.focus();
  });
  runApp(const ProviderScope(child: AgentFleetApp()));
}

class AgentFleetApp extends StatelessWidget {
  const AgentFleetApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Agent Fleet',
      debugShowCheckedModeBanner: false,
      scaffoldMessengerKey: rootScaffoldMessengerKey,
      theme: AppTheme.light,
      darkTheme: AppTheme.dark,
      themeMode: ThemeMode.dark,
      home: const RootGate(),
    );
  }
}

/// 根据是否存在凭据决定进入设置页或主壳。
class RootGate extends ConsumerStatefulWidget {
  const RootGate({super.key});

  @override
  ConsumerState<RootGate> createState() => _RootGateState();
}

class _RootGateState extends ConsumerState<RootGate> {
  bool _loading = true;
  bool _hasCredentials = false;

  @override
  void initState() {
    super.initState();
    _checkCredentials();
  }

  Future<void> _checkCredentials() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    final bool hasCredentials = await authStore.hasCredentials();
    if (!mounted) {
      return;
    }
    setState(() {
      _hasCredentials = hasCredentials;
      _loading = false;
    });
  }

  void _onCredentialsChanged() {
    setState(() {
      _loading = true;
    });
    _checkCredentials();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
        body: Center(child: CircularProgressIndicator()),
      );
    }
    if (!_hasCredentials) {
      return SettingsPage(onCredentialsSaved: _onCredentialsChanged);
    }
    return MainShell(onCredentialsCleared: _onCredentialsChanged);
  }
}

/// 设置页: 填写 Hub 地址与租户密钥, 保存后用带密钥的 /agents 校验, 支持清除凭据。
class SettingsPage extends ConsumerStatefulWidget {
  const SettingsPage({super.key, this.onCredentialsSaved});

  final VoidCallback? onCredentialsSaved;

  @override
  ConsumerState<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends ConsumerState<SettingsPage> {
  final TextEditingController _hubUrlController = TextEditingController();
  final TextEditingController _tenantKeyController = TextEditingController();
  final TextEditingController _tenantIdController = TextEditingController();
  bool _verifying = false;

  @override
  void initState() {
    super.initState();
    _hubUrlController.addListener(() {
      if (mounted) setState(() {});
    });
    _loadCurrent();
  }

  /// 明文 http 且非本机: 租户密钥将明文传输。
  bool get _isPlainHttpNonLoopback {
    final uri = Uri.tryParse(_hubUrlController.text.trim());
    if (uri == null || uri.scheme != 'http') return false;
    final host = uri.host.toLowerCase();
    return host != 'localhost' && host != '127.0.0.1' && host != '[::1]';
  }

  Future<void> _loadCurrent() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    final String hubUrl = await authStore.readHubUrl();
    final String? tenantId = await authStore.readTenantId();
    if (!mounted) {
      return;
    }
    setState(() {
      _hubUrlController.text = hubUrl;
      _tenantIdController.text = tenantId ?? '';
    });
  }

  @override
  void dispose() {
    _hubUrlController.dispose();
    _tenantKeyController.dispose();
    _tenantIdController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final String hubUrl = _hubUrlController.text.trim();
    final String tenantKey = _tenantKeyController.text.trim();
    if (hubUrl.isEmpty || tenantKey.isEmpty) {
      showGlobalError('请填写 Hub 地址和租户密钥');
      return;
    }
    setState(() {
      _verifying = true;
    });
    final AuthStore authStore = ref.read(authStoreProvider);
    final String tenantId = _tenantIdController.text.trim();
    await authStore.saveCredentials(
      tenantKey: tenantKey,
      hubUrl: hubUrl,
      tenantId: tenantId.isEmpty ? null : tenantId,
    );
    try {
      final ApiClient apiClient = ref.read(apiClientProvider);
      // 用带密钥的 /agents 校验: /health 无鉴权, 错密钥也能过。
      await apiClient.getList('/agents');
      if (!mounted) {
        return;
      }
      widget.onCredentialsSaved?.call();
    } on ApiException catch (error) {
      await authStore.clear();
      if (!mounted) {
        return;
      }
      showGlobalError(error.message);
    } finally {
      if (mounted) {
        setState(() {
          _verifying = false;
        });
      }
    }
  }

  Future<void> _clear() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    await authStore.clear();
    _tenantKeyController.clear();
    _tenantIdController.clear();
    if (!mounted) {
      return;
    }
    widget.onCredentialsSaved?.call();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Text('连接 Hub', style: Theme.of(context).textTheme.titleLarge),
                const SizedBox(height: 16),
                TextField(
                  controller: _hubUrlController,
                  decoration: const InputDecoration(labelText: 'Hub 地址'),
                ),
                if (_isPlainHttpNonLoopback) ...[
                  const SizedBox(height: 8),
                  Text(
                    '注意: 该地址为明文 http 且非本机, 租户密钥将明文传输, '
                    '建议使用 https 或本机地址。',
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                TextField(
                  controller: _tenantKeyController,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: '租户密钥'),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _tenantIdController,
                  decoration: const InputDecoration(
                    labelText: '租户 ID (预算页用, 可空)',
                  ),
                ),
                const SizedBox(height: 20),
                ElevatedButton(
                  onPressed: _verifying ? null : _save,
                  child: _verifying
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('保存并验证'),
                ),
                const SizedBox(height: 8),
                TextButton(
                  onPressed: _verifying ? null : _clear,
                  child: const Text('清除凭据'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// 主壳: 左侧导航栏 + 右侧内容区, 各页先给空态占位。
class MainShell extends StatefulWidget {
  const MainShell({super.key, this.onCredentialsCleared});

  final VoidCallback? onCredentialsCleared;

  @override
  State<MainShell> createState() => _MainShellState();
}

class _MainShellState extends State<MainShell> {
  int _selectedIndex = 0;

  static const List<_NavEntry> _entries = <_NavEntry>[
    _NavEntry(label: 'Agents', icon: Icons.smart_toy_outlined),
    _NavEntry(label: '连接器', icon: Icons.cable_outlined),
    _NavEntry(label: '任务', icon: Icons.checklist_outlined),
    _NavEntry(label: '批准', icon: Icons.fact_check_outlined),
    _NavEntry(label: '预算', icon: Icons.account_balance_wallet_outlined),
    _NavEntry(label: '设置', icon: Icons.settings_outlined),
  ];

  @override
  Widget build(BuildContext context) {
    final bool isSettings = _selectedIndex == _entries.length - 1;
    final Widget page;
    if (isSettings) {
      page = SettingsPage(onCredentialsSaved: widget.onCredentialsCleared);
    } else if (_selectedIndex == 0) {
      page = const AgentsPage();
    } else if (_selectedIndex == 1) {
      page = const ConnectorsPage();
    } else if (_selectedIndex == 2) {
      page = const TasksPage();
    } else if (_selectedIndex == 3) {
      page = const ApprovalsPage();
    } else if (_selectedIndex == 4) {
      page = const BudgetPage();
    } else {
      page = _EmptyPlaceholder(label: _entries[_selectedIndex].label);
    }
    return Scaffold(
      body: Row(
        children: <Widget>[
          NavigationRail(
            selectedIndex: _selectedIndex,
            onDestinationSelected: (int index) {
              setState(() {
                _selectedIndex = index;
              });
            },
            labelType: NavigationRailLabelType.all,
            destinations: _entries
                .map(
                  (_NavEntry entry) => NavigationRailDestination(
                    icon: Icon(entry.icon),
                    label: Text(entry.label),
                  ),
                )
                .toList(),
          ),
          const VerticalDivider(width: 0.5, thickness: 0.5),
          Expanded(child: page),
        ],
      ),
    );
  }
}

class _NavEntry {
  const _NavEntry({required this.label, required this.icon});

  final String label;
  final IconData icon;
}

class _EmptyPlaceholder extends StatelessWidget {
  const _EmptyPlaceholder({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Text(
        '$label 暂无数据',
        style: Theme.of(context).textTheme.bodyMedium,
      ),
    );
  }
}
