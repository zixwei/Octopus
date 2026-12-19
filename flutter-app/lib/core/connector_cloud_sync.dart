import 'dart:convert';

import 'api_client.dart';

/// 连接器凭据云端同步 (用户 2026-12-19 定: 连接器/密钥/文件全走云)。
///
/// 云端为准: 凭据写进 Hub 密钥库 (AES-256-GCM, 见
/// fleet-kit/app/secret_vault.py), 名字 connector.<连接器id>.<账号id>,
/// 值 JSON {key,label,at,baseUrl}。本机安全存储只作缓存, 切 Hub
/// 地址/换设备时靠云端名字清单恢复已连接状态; 密钥原文 Hub 不回
/// 管理端, 队员 agent 经授权从密钥库读。
/// 全部 best-effort: 云端不可达不挡本机连接, 失败静默 (不记值)。
class ConnectorCloudSync {
  ConnectorCloudSync(this._api);

  final ApiClient _api;

  static String secretName(String connectorId, String accountId) =>
      'connector.$connectorId.$accountId';

  static ({String connectorId, String accountId})? parseSecretName(
    String name,
  ) {
    final List<String> parts = name.split('.');
    if (parts.length != 3 || parts.first != 'connector') return null;
    if (parts[1].isEmpty || parts[2].isEmpty) return null;
    return (connectorId: parts[1], accountId: parts[2]);
  }

  Future<void> pushAccount({
    required String connectorId,
    required String accountId,
    required String key,
    String? label,
    DateTime? connectedAt,
    String? baseUrl,
  }) async {
    try {
      await _api.putSecret(
        name: secretName(connectorId, accountId),
        value: jsonEncode(<String, Object?>{
          'key': key,
          if (label != null) 'label': label,
          if (connectedAt != null) 'at': connectedAt.toIso8601String(),
          if (baseUrl != null) 'baseUrl': baseUrl,
        }),
      );
    } catch (_) {
      // 云端不可达: 本机缓存仍在, 下次连接/列表时再补推。
    }
  }

  Future<void> removeAccount(String connectorId, String accountId) async {
    try {
      await _api.deleteSecret(secretName(connectorId, accountId));
    } catch (_) {}
  }

  /// 云端已存的连接器账号: connectorId -> accountId 集合。
  /// 读不到返回空 (按本机状态展示, 不误报断开)。
  Future<Map<String, Set<String>>> cloudAccounts() async {
    try {
      final entries = await _api.listSecrets();
      final Map<String, Set<String>> out = <String, Set<String>>{};
      for (final entry in entries) {
        final parsed = parseSecretName(entry.name);
        if (parsed == null) continue;
        out.putIfAbsent(parsed.connectorId, () => <String>{}).add(
              parsed.accountId,
            );
      }
      return out;
    } catch (_) {
      return <String, Set<String>>{};
    }
  }
}
