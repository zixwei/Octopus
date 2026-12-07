import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'config.dart';

final Provider<AuthStore> authStoreProvider = Provider<AuthStore>(
  (ref) => AuthStore(),
);

/// 使用系统安全存储持久化租户凭据与 Hub 地址。
class AuthStore {
  AuthStore({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  static const String _keyTenantKey = 'tenant_key';
  static const String _keyHubUrl = 'hub_url';
  static const String _keyTenantId = 'tenant_id';

  Future<String?> readTenantKey() => _storage.read(key: _keyTenantKey);

  Future<String?> readTenantId() => _storage.read(key: _keyTenantId);

  Future<String> readHubUrl() async {
    final String? value = await _storage.read(key: _keyHubUrl);
    return (value == null || value.trim().isEmpty)
        ? AppConfig.defaultHubUrl
        : value;
  }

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

  /// 是否已存在可用凭据。
  Future<bool> hasCredentials() async {
    final String? tenantKey = await readTenantKey();
    return tenantKey != null && tenantKey.trim().isNotEmpty;
  }

  /// 清除所有已保存的凭据与 Hub 地址。
  Future<void> clear() async {
    await _storage.delete(key: _keyTenantKey);
    await _storage.delete(key: _keyHubUrl);
    await _storage.delete(key: _keyTenantId);
  }
}
