import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'api_client.dart';
import 'errors.dart';
import 'models.dart';

/// 身份清洗规范化层 (本机与云端快照同口径, 单一入口):
/// third_party_connectors 的 cleanThirdParty* 委托到这里,
/// 快照 identities/stable_id 进裁决前先过同一清洗, 坏形状
/// 丢弃、email 小写, 不让云端坏身份与本机去重键分叉。
const String connectorFormatControlBmpPattern =
    r'\u00AD\u0600-\u0605\u061C\u06DD\u070F\u0890\u0891\u08E2'
    r'\u180E\u200B-\u200F\u202A-\u202E\u2060-\u206F'
    r'\uFEFF\uFFF9-\uFFFB';
const String connectorFormatControlAstralPattern =
    r'\uD804\uDCBD|\uD804\uDCCD|\uD80D[\uDC30-\uDC3F]|'
    r'\uD82F[\uDCA0-\uDCA3]|\uD834[\uDD73-\uDD7A]|'
    r'\uDB40\uDC01|\uDB40[\uDC20-\uDC7F]';

final RegExp connectorStableBadChars = RegExp(
  r'[\s\u0000-\u001F\u007F-\u009F' +
      connectorFormatControlBmpPattern +
      r']|' +
      connectorFormatControlAstralPattern,
);

String? cleanConnectorStableId(String? raw) {
  if (raw == null) return null;
  if (raw.isEmpty || raw.length > 256) return null;
  if (raw.contains(connectorStableBadChars)) return null;
  return raw;
}

List<String> cleanConnectorIdentities(Object? raw) {
  if (raw is! List) return const <String>[];
  final List<String> out = <String>[];
  for (final Object? item in raw) {
    if (item is! String) continue;
    final String? clean = cleanConnectorStableId(item);
    if (clean == null) continue;
    final int colon = clean.indexOf(':');
    if (colon <= 0 || colon == clean.length - 1) continue;
    final String namespace = clean.substring(0, colon);
    if (!RegExp(r'^[a-z][a-z0-9-]*$').hasMatch(namespace)) continue;
    String value = clean.substring(colon + 1);
    if (namespace == 'email') {
      value = value.toLowerCase();
      if (!RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(value)) {
        continue;
      }
    }
    final String identity = '$namespace:$value';
    if (!out.contains(identity)) out.add(identity);
  }
  return out;
}

/// 连接器凭据云端同步 (用户 2026-12-19 定: 连接器/密钥/文件全走云,
/// 公测所有用户数据全上云)。
///
/// 规范化层 (wuse attempt1 FAIL 返工, 唯一裁决处):
/// - 名字 connector.<转义连接器id>.<转义账号id>, 墓碑
///   connector-tombstone.<转义连接器id>.<转义账号id>。生成/解析
///   同一对转义函数, 点号 id 安全往返, 不重复补推。
/// - 值 JSON {key,label,stable_id,identities,connected_at,
///   base_url,version,fingerprint}。fingerprint = 密钥 sha256。
///   元数据经 Hub 详情接口回显 (secret_vault
///   NON_SENSITIVE_FIELDS), key 永不回管理端。
/// - 版本权威是服务端戳 (vault updated_at), 不是客户端墙钟
///   (B-RESURRECT-R2): 快照 version 取 entry.updatedAt, 客户端
///   version 字段只作无服务端戳时的回退与 max-seen 单调推进
///   (nextVersion = max(请求版本, 已见最大版本+1))。慢钟设备
///   墓碑不输给快钟 connectedAt, 轮换 LWW 不被时钟偏移回滚。
/// - 合并裁决键: 身份 (排他命名空间冲突否决优先, 见
///   third_party_connectors _sameCloudIdentity) + 服务端版本。
/// - 云端读失败与真空分开: 失败快照 ok=false, 调用方不补推,
///   退避熔断, 宕机不放大请求。
/// 全部 best-effort: 云端不可达不挡本机连接, 不记密钥值。
class ConnectorCloudSync {
  ConnectorCloudSync(this._api, {DateTime Function()? now})
    : _now = now ?? DateTime.now;

  final ApiClient _api;
  final DateTime Function() _now;

  int _failures = 0;
  DateTime? _nextRetryAt;

  /// 已见最大版本 (服务端戳/客户端版本): 新写版本单调推进,
  /// 不因本机慢钟写出比已见墓碑更旧的版本。
  int _maxSeenVersion = 0;

  int nextVersion(int? requested) {
    final int candidate = requested ?? _nowMs();
    final int version =
        candidate > _maxSeenVersion ? candidate : _maxSeenVersion + 1;
    _maxSeenVersion = version;
    return version;
  }

  static const String _prefix = 'connector';
  static const String _tombstonePrefix = 'connector-tombstone';

  /// 段转义: '_' -> '__', '.' -> '_d', 其余非 [A-Za-z0-9-] 字符
  /// -> '_u<hex>_'。结果只含密钥名合法字符且不含点号分隔符。
  static String escapeSegment(String raw) {
    final StringBuffer out = StringBuffer();
    for (final int unit in raw.codeUnits) {
      final String ch = String.fromCharCode(unit);
      if (ch == '_') {
        out.write('__');
      } else if (ch == '.') {
        out.write('_d');
      } else if (RegExp(r'^[A-Za-z0-9-]$').hasMatch(ch)) {
        out.write(ch);
      } else {
        out.write('_u${unit.toRadixString(16)}_');
      }
    }
    return out.toString();
  }

  static String? unescapeSegment(String escaped) {
    final StringBuffer out = StringBuffer();
    int i = 0;
    while (i < escaped.length) {
      final String ch = escaped[i];
      if (ch != '_') {
        out.write(ch);
        i++;
        continue;
      }
      if (i + 1 >= escaped.length) return null;
      final String next = escaped[i + 1];
      if (next == '_') {
        out.write('_');
        i += 2;
      } else if (next == 'd') {
        out.write('.');
        i += 2;
      } else if (next == 'u') {
        final int end = escaped.indexOf('_', i + 2);
        if (end < 0) return null;
        final int? unit = int.tryParse(
          escaped.substring(i + 2, end),
          radix: 16,
        );
        if (unit == null) return null;
        out.writeCharCode(unit);
        i = end + 1;
      } else {
        return null;
      }
    }
    final String value = out.toString();
    return value.isEmpty ? null : value;
  }

  static String secretName(String connectorId, String accountId) =>
      '$_prefix.${escapeSegment(connectorId)}.${escapeSegment(accountId)}';

  static String tombstoneName(String connectorId, String accountId) =>
      '$_tombstonePrefix.${escapeSegment(connectorId)}'
      '.${escapeSegment(accountId)}';

  static ({String connectorId, String accountId, bool tombstone})?
  parseSecretName(String name) {
    final List<String> parts = name.split('.');
    if (parts.length != 3) return null;
    final bool tombstone = parts.first == _tombstonePrefix;
    if (!tombstone && parts.first != _prefix) return null;
    final String? connectorId = unescapeSegment(parts[1]);
    final String? accountId = unescapeSegment(parts[2]);
    if (connectorId == null || accountId == null) return null;
    return (
      connectorId: connectorId,
      accountId: accountId,
      tombstone: tombstone,
    );
  }

  static String fingerprintOf(String key) =>
      sha256.convert(utf8.encode(key)).toString();

  int _nowMs() => _now().millisecondsSinceEpoch;

  /// 保存即推 (B-SCOPE): 写凭据并清同账号墓碑 (重连复活合法)。
  /// 删墓碑门服务端对服务端 (B-TOMB-GATE-R3): 同一次
  /// listSecrets 读回本条凭据 entry.updatedAt 与墓碑
  /// updatedAt 比较, 凭据戳 >= 墓碑戳才删 (平局凭据赢,
  /// B-TOMB-TIE-R4 单一规则: 列表裁决同为墓碑严格更新
  /// 才判死, 门删墓碑失败留下的等戳墓碑不杀合法重连);
  /// 本机墙钟派生的
  /// assigned 版本永不参与裁决, 快钟设备抹不掉其凭据 PUT
  /// 之后并发 remove 落的墓碑。任一服务端戳缺失即不删
  /// (无法证明先后, 宁留墓碑靠版本裁决)。返回写成功与否。
  Future<bool> pushAccount({
    required String connectorId,
    required String accountId,
    required String key,
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    DateTime? connectedAt,
    String? baseUrl,
    int? version,
  }) async {
    final int assigned = nextVersion(version);
    try {
      await _api.putSecret(
        name: secretName(connectorId, accountId),
        value: jsonEncode(<String, Object?>{
          'key': key,
          if (label != null) 'label': label,
          if (stableId != null) 'stable_id': stableId,
          if (identities.isNotEmpty) 'identities': identities.join('\n'),
          if (connectedAt != null)
            'connected_at': connectedAt.toIso8601String(),
          if (baseUrl != null) 'base_url': baseUrl,
          'version': assigned,
          'fingerprint': fingerprintOf(key),
        }),
      );
      try {
        final String credName = secretName(connectorId, accountId);
        final String tombName = tombstoneName(connectorId, accountId);
        final List<SecretEntry> entries = await _api.listSecrets();
        int? credStamp;
        int? tombStamp;
        bool tombPresent = false;
        for (final SecretEntry entry in entries) {
          final int? stamp = entry.updatedAt?.millisecondsSinceEpoch;
          if (stamp != null && stamp > _maxSeenVersion) {
            _maxSeenVersion = stamp;
          }
          if (entry.name == credName) credStamp = stamp;
          if (entry.name == tombName) {
            tombPresent = true;
            tombStamp = stamp;
          }
        }
        if (tombPresent &&
            credStamp != null &&
            tombStamp != null &&
            credStamp >= tombStamp) {
          await _api.deleteSecret(tombName);
        }
      } catch (_) {
        // 重读失败不删墓碑: 宁留墓碑靠版本裁决, 不误删并发删除。
      }
      return true;
    } catch (_) {
      // 云端不可达: 本机缓存仍在, 下次列表补推。
      return false;
    }
  }

  /// 删除传播 (B-RESURRECT): 先写墓碑再删凭据, 陈旧设备靠墓碑
  /// 版本裁决, 不得补推复活。墓碑 PUT 失败不删凭据并返回
  /// false (B-RESURRECT-R2 c), 调用方落本地待删队列重试。
  /// 删凭据失败同理 (B-DELETE-RETRY-R5): 404 = 凭据本就
  /// 不在, 删除成立; 其余错误返回 false 落待删队列, 重试
  /// 重 PUT 墓碑拿严格更新的服务端戳收敛。等戳 (ms 截断)
  /// 时平局凭据赢, 吞掉删凭据失败会让墓碑永不严格更新,
  /// 删除意图永久丢失, 故不得恒返回 true。
  Future<bool> removeAccount(
    String connectorId,
    String accountId, {
    String? label,
    String? stableId,
    List<String> identities = const <String>[],
    int? version,
  }) async {
    final int assigned = nextVersion(version);
    try {
      await _api.putSecret(
        name: tombstoneName(connectorId, accountId),
        value: jsonEncode(<String, Object?>{
          'deleted': true,
          if (label != null) 'label': label,
          if (stableId != null) 'stable_id': stableId,
          if (identities.isNotEmpty) 'identities': identities.join('\n'),
          'version': assigned,
        }),
      );
    } catch (_) {
      return false;
    }
    try {
      await _api.deleteSecret(secretName(connectorId, accountId));
    } on ApiException catch (e) {
      if (e.statusCode != 404) return false;
      // 404: 凭据本就不存在, 墓碑已落, 删除传播成立。
    } catch (_) {
      return false;
    }
    return true;
  }

  /// 只删凭据不写墓碑: 同身份重复条目清理与墓碑后残留清理用。
  /// 带身份的墓碑会误杀同身份幸存者, 故与 removeAccount 分开。
  Future<void> deleteCredentialOnly(
    String connectorId,
    String accountId,
  ) async {
    try {
      await _api.deleteSecret(secretName(connectorId, accountId));
    } catch (_) {}
  }

  /// 云端快照: 凭据条目 + 墓碑, 按 connectorId 分组。
  /// 读失败 ok=false (与真空分开), 退避期内不发请求。
  Future<CloudConnectorSnapshot> snapshot() async {
    final DateTime now = _now();
    final DateTime? retryAt = _nextRetryAt;
    if (retryAt != null && now.isBefore(retryAt)) {
      return const CloudConnectorSnapshot(ok: false);
    }
    final List<SecretEntry> entries;
    try {
      entries = await _api.listSecrets();
    } catch (_) {
      _failures++;
      final int backoffSeconds = _failures >= 4 ? 300 : 30 << (_failures - 1);
      _nextRetryAt = now.add(Duration(seconds: backoffSeconds));
      return const CloudConnectorSnapshot(ok: false);
    }
    _failures = 0;
    _nextRetryAt = null;
    final Map<String, List<CloudConnectorAccount>> accounts =
        <String, List<CloudConnectorAccount>>{};
    final Map<String, List<CloudConnectorTombstone>> tombstones =
        <String, List<CloudConnectorTombstone>>{};
    for (final SecretEntry entry in entries) {
      final parsed = parseSecretName(entry.name);
      if (parsed == null) continue;
      Map<String, Object?> fields = const <String, Object?>{};
      bool detailOk = false;
      bool passwordSet = false;
      try {
        final SecretDetail detail = await _api.getSecretDetail(entry.name);
        fields = detail.fields;
        passwordSet = detail.passwordSetKnown && detail.passwordSet;
        detailOk = detail.structured;
      } catch (_) {
        detailOk = false;
      }
      String? text(String k) {
        final Object? v = fields[k];
        return v is String && v.trim().isNotEmpty ? v.trim() : null;
      }

      // 版本权威: 服务端 updated_at 优先, 客户端 version 只回退。
      final int version = entry.updatedAt?.millisecondsSinceEpoch ??
          (fields['version'] is int ? fields['version'] as int : null) ??
          0;
      if (version > _maxSeenVersion) _maxSeenVersion = version;
      final List<String> identities = cleanConnectorIdentities(
        (text('identities') ?? '')
            .split('\n')
            .where((String e) => e.isNotEmpty)
            .toList(),
      );
      if (parsed.tombstone) {
        tombstones
            .putIfAbsent(parsed.connectorId, () => <CloudConnectorTombstone>[])
            .add(
              CloudConnectorTombstone(
                connectorId: parsed.connectorId,
                accountId: parsed.accountId,
                label: text('label'),
                stableId: cleanConnectorStableId(text('stable_id')),
                identities: identities,
                version: version,
              ),
            );
      } else {
        final String? fingerprint = text('fingerprint');
        // 降级判定 (B-DEGRADED): 过期 / 零授权 / 值形状坏
        // (详情不可读、无密码字段、无指纹) 都不标已连可用。
        final bool usable =
            detailOk &&
            passwordSet &&
            fingerprint != null &&
            !entry.expired &&
            entry.agentIds.isNotEmpty;
        accounts
            .putIfAbsent(parsed.connectorId, () => <CloudConnectorAccount>[])
            .add(
              CloudConnectorAccount(
                connectorId: parsed.connectorId,
                accountId: parsed.accountId,
                label: text('label'),
                stableId: cleanConnectorStableId(text('stable_id')),
                identities: identities,
                connectedAt: DateTime.tryParse(text('connected_at') ?? ''),
                baseUrl: text('base_url'),
                version: version,
                fingerprint: fingerprint,
                expired: entry.expired,
                agentIds: entry.agentIds,
                usable: usable,
              ),
            );
      }
    }
    return CloudConnectorSnapshot(
      ok: true,
      accounts: accounts,
      tombstones: tombstones,
    );
  }
}

/// 云端一条连接器凭据的可见元数据 (不含密钥原文)。
class CloudConnectorAccount {
  const CloudConnectorAccount({
    required this.connectorId,
    required this.accountId,
    this.label,
    this.stableId,
    this.identities = const <String>[],
    this.connectedAt,
    this.baseUrl,
    this.version = 0,
    this.fingerprint,
    this.expired = false,
    this.agentIds = const <String>[],
    this.usable = false,
  });

  final String connectorId;
  final String accountId;
  final String? label;
  final String? stableId;
  final List<String> identities;
  final DateTime? connectedAt;
  final String? baseUrl;
  final int version;
  final String? fingerprint;
  final bool expired;
  final List<String> agentIds;

  /// 真实可用: 未过期、有授权、值形状完好。false = 降级展示。
  final bool usable;
}

/// 删除墓碑: 版本裁决后不可复活。
class CloudConnectorTombstone {
  const CloudConnectorTombstone({
    required this.connectorId,
    required this.accountId,
    this.label,
    this.stableId,
    this.identities = const <String>[],
    this.version = 0,
  });

  final String connectorId;
  final String accountId;
  final String? label;
  final String? stableId;
  final List<String> identities;
  final int version;
}

class CloudConnectorSnapshot {
  const CloudConnectorSnapshot({
    required this.ok,
    this.accounts = const <String, List<CloudConnectorAccount>>{},
    this.tombstones = const <String, List<CloudConnectorTombstone>>{},
  });

  /// false = 云端读失败/退避中, 与云端真空严格分开:
  /// 调用方此时只展示本机, 不补推、不删本机。
  final bool ok;
  final Map<String, List<CloudConnectorAccount>> accounts;
  final Map<String, List<CloudConnectorTombstone>> tombstones;
}
