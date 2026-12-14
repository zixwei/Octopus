import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'config.dart';
import 'embedded_hub.dart';

final Provider<AuthStore> authStoreProvider = Provider<AuthStore>(
  (ref) => AuthStore(embeddedHub: embeddedHub),
);

/// 租户凭据与 Hub 地址的唯一读取入口 (ApiClient / EventStream 每次请求现读)。
///
/// 两种连接方式 (hub_mode):
/// - 内嵌 (默认): 地址 / 密钥 / 租户 ID 来自本机内置 Hub, 只在内存里,
///   不写安全存储, 也不回落到安全存储里的远程凭据。
/// - 远程 (高级设置): 沿用原来的安全存储 (tenant_key / hub_url / tenant_id)。
class AuthStore {
  AuthStore({FlutterSecureStorage? storage, EmbeddedHubController? embeddedHub})
      : _storage = storage ?? const FlutterSecureStorage(),
        _embedded = embeddedHub;

  final FlutterSecureStorage _storage;

  /// 为空 = 只有远程模式 (测试里直接 new AuthStore() 的情形)。
  final EmbeddedHubController? _embedded;

  static const String _keyTenantKey = 'tenant_key';
  static const String _keyHubUrl = 'hub_url';
  static const String _keyTenantId = 'tenant_id';
  static const String _keyHubMode = 'hub_mode';

  bool get _isEmbedded => _embedded?.mode == HubMode.embedded;

  /// 远程模式下连接码直连远程 Hub, 不需要本机隧道。
  bool get isRemote => !_isEmbedded;

  Future<String?> readTenantKey() async {
    if (_isEmbedded) return _embedded!.credentials?.tenantKey;
    return _storage.read(key: _keyTenantKey);
  }

  Future<String?> readTenantId() async {
    if (_isEmbedded) return _embedded!.credentials?.tenantId;
    return _storage.read(key: _keyTenantId);
  }

  Future<String> readHubUrl() async {
    if (_isEmbedded) {
      return _embedded!.credentials?.hubUrl ?? AppConfig.defaultHubUrl;
    }
    final String? value = await _storage.read(key: _keyHubUrl);
    return (value == null || value.trim().isEmpty)
        ? AppConfig.defaultHubUrl
        : value;
  }

  /// 已保存的连接方式; 从没保存过时按旧凭据判定 (见 decideInitialHubMode)。
  Future<HubMode> readHubMode() async {
    final HubMode? saved = parseHubMode(await _storage.read(key: _keyHubMode));
    if (saved != null) return saved;
    return decideInitialHubMode(
      savedTenantKey: await _storage.read(key: _keyTenantKey),
      savedHubUrl: await _storage.read(key: _keyHubUrl),
    );
  }

  Future<void> setHubMode(HubMode mode) async {
    _embedded?.mode = mode;
    await _storage.write(key: _keyHubMode, value: mode.name);
  }

  /// 远程 Hub 凭据 (高级设置里的"连接远程 Hub"表单)。
  Future<void> saveCredentials({
    required String tenantKey,
    required String hubUrl,
    String? tenantId,
  }) async {
    await _storage.write(key: _keyTenantKey, value: tenantKey);
    await _storage.write(key: _keyHubUrl, value: hubUrl);
    if (tenantId != null && tenantId.isNotEmpty) {
      await _storage.write(key: _keyTenantId, value: tenantId);
    } else {
      // 租户 ID 留空 = 清除旧值, 不能静默保留。
      await _storage.delete(key: _keyTenantId);
    }
  }

  /// 连接码里写的 Hub 地址: 远程模式用远程 Hub 地址 (队员直连云端,
  /// 不经本机隧道); 内嵌模式用隧道地址。远程地址为空返回 null。
  Future<String?> connectHubUrl(String? tunnelUrl) async {
    if (!_isEmbedded) {
      final String url = await readHubUrl();
      return url.trim().isEmpty ? null : url;
    }
    return tunnelUrl;
  }

  /// 是否已存在可用凭据。
  Future<bool> hasCredentials() async {
    final String? tenantKey = await readTenantKey();
    return tenantKey != null && tenantKey.trim().isNotEmpty;
  }

  /// 清除所有已保存的远程凭据与 Hub 地址 (不动连接方式, 不影响内嵌 Hub)。
  Future<void> clear() async {
    await _storage.delete(key: _keyTenantKey);
    await _storage.delete(key: _keyHubUrl);
    await _storage.delete(key: _keyTenantId);
  }
}
