import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/connector_cloud_sync.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/third_party_connectors.dart';

class _MemorySecretStore implements SecretStore {
  final Map<String, String> data = <String, String>{};

  /// 读空竞态模拟: key 前 N 次读正常, 之后读空 (B-REPUSH-R5)。
  final Map<String, int> nullAfterReads = <String, int>{};
  final Map<String, int> _readCounts = <String, int>{};
  @override
  Future<String?> read(String key) async {
    final int count = (_readCounts[key] ?? 0) + 1;
    _readCounts[key] = count;
    final int? limit = nullAfterReads[key];
    if (limit != null && count > limit) return null;
    return data[key];
  }
  @override
  Future<void> write(String key, String value) async => data[key] = value;
  @override
  Future<void> delete(String key) async => data.remove(key);
  @override
  Future<List<String>> keys() async => data.keys.toList();
}

/// 假 Hub 密钥库: 值存原文, 详情按服务端白名单回显元数据,
/// key 只报 passwordSet 不回显 (镜像 secret_vault 语义)。
/// #342 双记录镜像 (v1.4 + 服务端 C1/C4): PUT 凭据/墓碑 ensure
/// cleared marker, PUT 墓碑服务端赋 tomb_stamp, DELETE 墓碑
/// fold 成水位, DELETE cleared 拒绝, 凭据详情 join 墓碑对,
/// backfillDone=false 时首次连接器访问 fence/real 化遗留身份。
class _FakeApi extends ApiClient {
  _FakeApi() : super(authStore: AuthStore());
  final Map<String, String> vault = <String, String>{};
  final Map<String, List<String>> grants = <String, List<String>>{};
  final Set<String> expiredNames = <String>{};
  bool down = false;
  int listCalls = 0;
  int putCalls = 0;

  /// 服务端时钟: 每次 PUT 推进 1 秒并记 updated_at (版本权威)。
  DateTime serverNow = DateTime.utc(2026, 12, 19);
  final Map<String, DateTime> updatedAt = <String, DateTime>{};
  final Set<String> failPutNames = <String>{};
  final Set<String> failDeleteNames = <String>{};
  void Function(String name)? onPut;
  void Function()? onList;

  /// backfill 完成标记 (C4): 默认 true = 新服务端已封口,
  /// 直种条目按 ensure-on-put 口径补 marker (见 listSecrets)。
  /// 置 false 模拟遗留库: 首次连接器访问 (列表含连接器记录 /
  /// 连接器名 PUT/DELETE/详情) 触发 backfill, 凭据身份 fence、
  /// 墓碑身份 real 化, 之后置 true; 纯普通密钥访问不触发不封口。
  bool backfillDone = true;

  /// 最近一次 backfill 的 fence 戳, 供测试断言; 未跑过为 null。
  int? lastBackfillStamp;

  static const Set<String> _echo = <String>{
    'label',
    'stable_id',
    'identities',
    'connected_at',
    'base_url',
    'version',
    'fingerprint',
    'deleted',
    // 墓碑对 join/回显字段 (C1): 凭据详情 join 与 pair 记录
    // 自身详情都回显, 显式 null 也是分量 (known-null marker)。
    'tomb_stamp',
    'cleared_stamp',
    'cleared_kind',
    'pair_known',
  };

  /// 允许回显显式 null 的字段: 其余字段 null 不进 fields,
  /// 与现行回显口径一致; pair 四字段 null 必须可见, 客户端
  /// 靠 containsKey('pair_known') 判 join 在场、靠显式 null
  /// 区分 known-null 与字段缺失。
  static const Set<String> _nullEcho = <String>{
    'tomb_stamp',
    'cleared_stamp',
    'cleared_kind',
    'pair_known',
  };

  /// 连接器三类名本地解析: kind + 身份键 (转义段原样拼接,
  /// fake 不反转义, 同身份三记录共享 pairKey)。
  static ({String kind, String pairKey})? _parseConnectorName(
    String name,
  ) {
    final List<String> parts = name.split('.');
    if (parts.length != 3) return null;
    final String? kind = switch (parts.first) {
      'connector' => 'credential',
      'connector-tombstone' => 'tombstone',
      'connector-cleared' => 'cleared',
      _ => null,
    };
    if (kind == null) return null;
    return (kind: kind, pairKey: '${parts[1]}.${parts[2]}');
  }

  static String _tombstoneNameFor(String pairKey) =>
      'connector-tombstone.$pairKey';

  static String _clearedNameFor(String pairKey) =>
      'connector-cleared.$pairKey';

  static Map<String, Object?>? _decodeMap(String? raw) {
    if (raw == null) return null;
    Object? decoded;
    try {
      decoded = jsonDecode(raw);
    } catch (_) {
      return null;
    }
    if (decoded is! Map) return null;
    return <String, Object?>{
      for (final MapEntry<dynamic, dynamic> e in decoded.entries)
        '${e.key}': e.value as Object?,
    };
  }

  /// 身份字段同步: 只覆写来源里在场的字符串值, 不擦除旧值
  /// (服务端 ensure/fold 只同步身份字段, 水位不动, C1)。
  static void _syncIdentity(
    Map<String, Object?> target,
    Map<String, Object?>? source,
  ) {
    if (source == null) return;
    for (final String key in const <String>[
      'label',
      'stable_id',
      'identities',
    ]) {
      final Object? value = source[key];
      if (value is String) target[key] = value;
    }
  }

  /// ensure cleared marker (C1): cleared absent 同事务建
  /// known-null marker; 已有水位永不覆盖, 只同步身份字段。
  void _ensureClearedMarker(
    String pairKey,
    Map<String, Object?>? identitySource,
  ) {
    final String name = _clearedNameFor(pairKey);
    final Map<String, Object?>? existing = _decodeMap(vault[name]);
    if (existing != null) {
      _syncIdentity(existing, identitySource);
      vault[name] = jsonEncode(existing);
      return;
    }
    if (vault.containsKey(name)) return; // 损坏行不覆盖, fail-closed 归服务端。
    final Map<String, Object?> marker = <String, Object?>{
      'cleared_stamp': null,
      'cleared_kind': null,
    };
    _syncIdentity(marker, identitySource);
    vault[name] = jsonEncode(marker);
    updatedAt[name] = serverNow;
  }

  /// 抬升水位 (fold/入参戳): cleared = max(旧水位, stamp),
  /// kind 按入参 (fold 传 real); stamp 为 null 时只 ensure。
  void _raiseCleared(
    String pairKey,
    int? stamp,
    String? kind,
    Map<String, Object?>? identitySource,
  ) {
    final String name = _clearedNameFor(pairKey);
    final Map<String, Object?> cleared =
        _decodeMap(vault[name]) ??
        <String, Object?>{'cleared_stamp': null, 'cleared_kind': null};
    final Object? oldStamp = cleared['cleared_stamp'];
    if (stamp != null && (oldStamp is! int || stamp > oldStamp)) {
      cleared['cleared_stamp'] = stamp;
    }
    if (cleared['cleared_stamp'] is int && kind != null) {
      // real 不回退 fence 的反向 (fence 覆 real) 在 fake 不发生:
      // 调用方只传 real; 已有 real 时保持 real。
      if (cleared['cleared_kind'] != 'real' || kind == 'real') {
        cleared['cleared_kind'] = kind;
      }
    }
    _syncIdentity(cleared, identitySource);
    vault[name] = jsonEncode(cleared);
    updatedAt.putIfAbsent(name, () => serverNow);
  }

  /// fold (C1): cleared 升 max(旧水位, 被清 tomb_stamp) 且
  /// kind=real, 删墓碑行, eff 证据不丢。tomb_stamp 缺失的直种
  /// 墓碑回退行 updated_at ms (服务端不变量 tomb_stamp ==
  /// updated_at); 两者皆缺时水位保持旧值/marker, 不编戳。
  void _foldTombstone(String pairKey) {
    final String tombName = _tombstoneNameFor(pairKey);
    final Map<String, Object?>? tomb = _decodeMap(vault[tombName]);
    final Object? rawStamp = tomb?['tomb_stamp'];
    final int? tombStamp = rawStamp is int
        ? rawStamp
        : updatedAt[tombName]?.millisecondsSinceEpoch;
    _raiseCleared(pairKey, tombStamp, 'real', tomb);
    vault.remove(tombName);
    grants.remove(tombName);
    updatedAt.remove(tombName);
    expiredNames.remove(tombName);
  }

  /// backfill (C4 懒触发): backfillDone 已 true 直接返回;
  /// force=false (列表) 时库中无连接器记录不触发不封口,
  /// force=true (连接器名 PUT/DELETE/详情) 必触发封口。
  /// 分格: 墓碑在场无 cleared -> {tomb_stamp, real} (凭据同
  /// 在场亦此格, eff 不变); 仅凭据在场无 cleared ->
  /// {backfillStamp, migrationFence}; cleared 已在场不动
  /// (fake 不镜像原地规范化清 grants/expiry)。
  /// backfillStamp = max(serverNow ms, 全库 updated_at 最大
  /// ms + 1), 严格大于一切 backfill 前可观测戳; serverNow
  /// 推进到该戳, 后续 PUT 戳严格大于 fence。
  void _maybeBackfill({required bool force}) {
    if (backfillDone) return;
    final Set<String> pairKeys = <String>{};
    for (final String name in vault.keys) {
      final parsed = _parseConnectorName(name);
      if (parsed != null) pairKeys.add(parsed.pairKey);
    }
    if (pairKeys.isEmpty && !force) return;
    int stamp = serverNow.millisecondsSinceEpoch;
    for (final DateTime at in updatedAt.values) {
      final int candidate = at.millisecondsSinceEpoch + 1;
      if (candidate > stamp) stamp = candidate;
    }
    lastBackfillStamp = stamp;
    final DateTime stampTime = DateTime.fromMillisecondsSinceEpoch(
      stamp,
      isUtc: true,
    );
    if (stampTime.isAfter(serverNow)) serverNow = stampTime;
    for (final String pairKey in pairKeys) {
      final String clearedName = _clearedNameFor(pairKey);
      if (vault.containsKey(clearedName)) continue;
      final String tombName = _tombstoneNameFor(pairKey);
      if (vault.containsKey(tombName)) {
        final Map<String, Object?>? tomb = _decodeMap(vault[tombName]);
        final Object? rawStamp = tomb?['tomb_stamp'];
        final int? tombStamp = rawStamp is int
            ? rawStamp
            : updatedAt[tombName]?.millisecondsSinceEpoch;
        _raiseCleared(pairKey, tombStamp, 'real', tomb);
      } else {
        final Map<String, Object?>? cred = _decodeMap(
          vault['connector.$pairKey'],
        );
        final Map<String, Object?> fence = <String, Object?>{
          'cleared_stamp': stamp,
          'cleared_kind': 'migrationFence',
        };
        _syncIdentity(fence, cred);
        vault[clearedName] = jsonEncode(fence);
        updatedAt[clearedName] = stampTime;
      }
    }
    backfillDone = true;
  }

  /// 直种凭据补 marker: 既有测试直种 vault 凭据条目绕过 PUT,
  /// backfillDone=true 下列表时为缺 cleared 记录的凭据身份
  /// ensure known-null marker, 模拟服务端 ensure-on-put (C1),
  /// 否则直种身份会被新客户端读作 pair 未知 fail-closed。
  /// 直种 tombstone 无 cleared 不补: pairKnown 靠 tombstone
  /// 在场 (客户端快照口径), eff = tombStamp 不受影响。
  void _ensureSeededCredentialMarkers() {
    for (final String name in vault.keys.toList()) {
      final parsed = _parseConnectorName(name);
      if (parsed == null || parsed.kind != 'credential') continue;
      if (!vault.containsKey(_clearedNameFor(parsed.pairKey))) {
        _ensureClearedMarker(parsed.pairKey, _decodeMap(vault[name]));
      }
    }
  }

  @override
  Future<List<SecretEntry>> listSecrets() async {
    listCalls++;
    onList?.call();
    if (down) throw Exception('hub down');
    // 服务端列表含连接器记录时触发 backfill 并重列, 本次响应
    // 即带 cleared 记录 (C4); 已封口则直种凭据补 marker。
    _maybeBackfill(force: false);
    if (backfillDone) _ensureSeededCredentialMarkers();
    return vault.keys
        .map(
          (String n) => SecretEntry(
            name: n,
            agentIds: grants[n] ?? const <String>[],
            expired: expiredNames.contains(n),
            updatedAt: updatedAt[n],
          ),
        )
        .toList();
  }

  @override
  Future<SecretDetail> getSecretDetail(String name) async {
    if (down) throw Exception('hub down');
    final parsed = _parseConnectorName(name);
    if (parsed != null) _maybeBackfill(force: true);
    final String? raw = vault[name];
    if (raw == null) {
      // 镜像真实 ApiClient: 不存在带 404 状态码, 客户端
      // detailTriple 靠它区分 absent 与读失败 (M1-1)。
      throw ApiException.fromStatusCode(statusCode: 404);
    }
    Object? decoded;
    try {
      decoded = jsonDecode(raw);
    } catch (_) {
      decoded = null;
    }
    if (decoded is! Map) {
      return SecretDetail(name: name, passwordSet: true);
    }
    final Map<String, Object?> fields = <String, Object?>{
      for (final MapEntry<dynamic, dynamic> e in decoded.entries)
        if (_echo.contains(e.key) &&
            (e.value is String ||
                e.value is int ||
                e.value is bool ||
                (e.value == null && _nullEcho.contains(e.key))))
          e.key as String: e.value as Object?,
    };
    if (parsed != null && parsed.kind == 'tombstone') {
      // 直种墓碑缺 tomb_stamp 时按服务端不变量
      // (行 updated_at == tomb_stamp) 补回显, 模拟服务端形状。
      if (fields['tomb_stamp'] is! int && updatedAt[name] != null) {
        fields['tomb_stamp'] =
            updatedAt[name]!.millisecondsSinceEpoch;
      }
    }
    if (parsed != null && parsed.kind == 'credential') {
      // 详情 join 墓碑对 (C1): 四字段显式 null 一次返回,
      // pair_known = 任一 pair 记录在场。
      final String tombName = _tombstoneNameFor(parsed.pairKey);
      final String clearedName = _clearedNameFor(parsed.pairKey);
      final bool tombPresent = vault.containsKey(tombName);
      final bool clearedPresent = vault.containsKey(clearedName);
      final Object? rawTombStamp = _decodeMap(vault[tombName])?['tomb_stamp'];
      final Map<String, Object?>? cleared = _decodeMap(vault[clearedName]);
      final Object? rawClearedStamp = cleared?['cleared_stamp'];
      final Object? rawClearedKind = cleared?['cleared_kind'];
      fields['tomb_stamp'] = !tombPresent
          ? null
          : rawTombStamp is int
          ? rawTombStamp
          : updatedAt[tombName]?.millisecondsSinceEpoch;
      fields['cleared_stamp'] = rawClearedStamp is int
          ? rawClearedStamp
          : null;
      fields['cleared_kind'] =
          (rawClearedKind == 'real' ||
              rawClearedKind == 'migrationFence')
          ? rawClearedKind
          : null;
      fields['pair_known'] = tombPresent || clearedPresent;
    }
    return SecretDetail(
      name: name,
      structured: true,
      fields: fields,
      passwordSet: decoded['key'] is String &&
          (decoded['key'] as String).isNotEmpty,
    );
  }

  @override
  Future<SecretEntry> putSecret({
    required String name,
    required String value,
    List<String>? agentIds,
    bool keepSensitiveFields = false,
    int? validityDays,
    bool validityTouched = false,
  }) async {
    if (down || failPutNames.contains(name)) {
      throw Exception('hub down');
    }
    putCalls++;
    final parsed = _parseConnectorName(name);
    // 连接器写先 backfill 再处理本次写 (C4): 新身份不被
    // fence 抢跑, PUT 后 ensure 的是 known-null marker。
    if (parsed != null) _maybeBackfill(force: true);
    serverNow = serverNow.add(const Duration(seconds: 1));
    updatedAt[name] = serverNow;
    if (parsed != null && parsed.kind == 'tombstone') {
      final Map<String, Object?>? map = _decodeMap(value);
      if (map != null && map['deleted'] == false) {
        // PUT tombstone deleted=false 同 fold (C1): 入参
        // cleared_stamp 参与 max, 墓碑行删, 列表无此行。
        final Object? inputStamp = map['cleared_stamp'];
        if (inputStamp is int) {
          _raiseCleared(parsed.pairKey, inputStamp, 'real', map);
        }
        if (vault.containsKey(name)) {
          _foldTombstone(parsed.pairKey);
        } else {
          _ensureClearedMarker(parsed.pairKey, map);
          updatedAt.remove(name);
        }
      } else if (map != null) {
        // 服务端赋戳: tomb_stamp = 行 updated_at ms,
        // version 同步为 tomb_stamp, 客户端入参戳不采信。
        // (真实服务端为 max(now, eff+1); fake 每 PUT 推进
        // 1 秒, 连续写天然严格递增, 口径见文末差异。)
        final int stamp = serverNow.millisecondsSinceEpoch;
        map['deleted'] = true;
        map['tomb_stamp'] = stamp;
        map['version'] = stamp;
        vault[name] = jsonEncode(map);
        _ensureClearedMarker(parsed.pairKey, map);
      } else {
        vault[name] = value;
        _ensureClearedMarker(parsed.pairKey, null);
      }
    } else if (parsed != null && parsed.kind == 'credential') {
      vault[name] = value;
      _ensureClearedMarker(parsed.pairKey, _decodeMap(value));
    } else {
      // 普通密钥与直写 cleared 原样存: 直写 cleared 非客户端
      // 路径, fake 不镜像服务端单调拒绝 (差异见文末)。
      vault[name] = value;
    }
    onPut?.call(name);
    if (agentIds != null) grants[name] = agentIds;
    return SecretEntry(name: name, agentIds: grants[name] ?? const <String>[]);
  }

  @override
  Future<void> deleteSecret(String name) async {
    if (down || failDeleteNames.contains(name)) {
      // 镜像真实 ApiClient: 非 404 错误带状态码 (B-DELETE-RETRY-R5)。
      throw ApiException.fromStatusCode(statusCode: 500);
    }
    final parsed = _parseConnectorName(name);
    if (parsed != null) _maybeBackfill(force: true);
    if (parsed != null && parsed.kind == 'cleared') {
      // cleared 行禁删 (C1): 水位记录服务端管理, 拒绝删除,
      // 不冒充 404 不存在。
      throw ApiException.fromStatusCode(statusCode: 409);
    }
    if (parsed != null && parsed.kind == 'tombstone') {
      if (!vault.containsKey(name)) {
        throw ApiException.fromStatusCode(statusCode: 404);
      }
      // DELETE 墓碑 fold 化 (C1): 旧客户端裸删也留水位。
      _foldTombstone(parsed.pairKey);
      return;
    }
    if (vault.remove(name) == null) {
      throw ApiException.fromStatusCode(statusCode: 404);
    }
    grants.remove(name);
    updatedAt.remove(name);
    expiredNames.remove(name);
  }
}

ThirdPartyConnectorStore _store(_MemorySecretStore secrets, _FakeApi api) {
  return ThirdPartyConnectorStore(
    secrets: secrets,
    cloudSync: ConnectorCloudSync(api),
  );
}

void _seedLocal(
  _MemorySecretStore secrets, {
  String connector = 'github',
  String accountId = 'a1',
  String key = 'tok-old',
  String? label = 'me',
  String? stableId,
  String at = '2026-12-19T00:00:00.000',
  List<String> identities = const <String>[],
  String? cloudFingerprint,
}) {
  secrets.data['third_party_connector.$connector.accounts'] = jsonEncode(
    <Map<String, Object?>>[
      <String, Object?>{
        'id': accountId,
        if (label != null) 'label': label,
        if (stableId != null) 'stableId': stableId,
        if (identities.isNotEmpty) 'identities': identities,
        if (cloudFingerprint != null)
          'cloudFingerprint': cloudFingerprint,
        'at': at,
      },
    ],
  );
  secrets.data['third_party_connector.$connector.account.$accountId.key'] =
      key;
}

/// #342 迁移 fixture: 直种 cleared known-null marker, 模拟
/// 服务端已知的身份 (ensure-on-put 已建 marker, 凭据良性
/// 缺席)。无 marker 的纯本机身份 pair absent 未知, list
/// 零 Push 降级, 须显式保存救回 (行为变更 3), 不再靠
/// list 首推; 旧测试靠首推建云条目的前置改由此模拟新世界。
void _seedKnownNullMarker(
  _FakeApi api, {
  String connector = 'github',
  String accountId = 'a1',
  String? stableId,
  List<String> identities = const <String>[],
}) {
  api.vault[ConnectorCloudSync.clearedName(connector, accountId)] =
      jsonEncode(<String, Object?>{
    'cleared_stamp': null,
    'cleared_kind': null,
    if (stableId != null) 'stable_id': stableId,
    if (identities.isNotEmpty) 'identities': identities.join('\n'),
  });
}

Future<ThirdPartyConnection> _github(ThirdPartyConnectorStore store) async {
  final List<ThirdPartyConnection> list = await store.listConnections();
  return list.firstWhere((ThirdPartyConnection c) => c.def.id == 'github');
}

void main() {
  test('secret name round trip incl dotted ids (B-COPY)', () {
    expect(
      ConnectorCloudSync.secretName('github', 'a1'),
      'connector.github.a1',
    );
    for (final (String, String) pair in <(String, String)>[
      ('my.conn', 'a1'),
      ('github', 'a.b'),
      ('my_conn', 'a_d'),
      ('a.b_c', 'x.y_z'),
    ]) {
      final String name = ConnectorCloudSync.secretName(pair.$1, pair.$2);
      expect(name.split('.').length, 3, reason: name);
      final parsed = ConnectorCloudSync.parseSecretName(name);
      expect(parsed?.connectorId, pair.$1);
      expect(parsed?.accountId, pair.$2);
      expect(parsed?.tombstone, isFalse);
    }
    expect(ConnectorCloudSync.parseSecretName('other.github.a1'), isNull);
    expect(
      ConnectorCloudSync.parseSecretName(
        ConnectorCloudSync.tombstoneName('github', 'a.b'),
      )?.tombstone,
      isTrue,
    );
  });

  test('cloud-only account restores with identity, degraded w/o grant',
      () async {
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    final ThirdPartyConnection github =
        await _github(_store(_MemorySecretStore(), api));
    expect(github.connected, isTrue);
    expect(github.accounts.single.accountId, 'a1');
    expect(github.accounts.single.accountLabel, 'me');
    expect(github.accounts.single.stableId, 'gh-42');
    expect(github.accounts.single.cloudOnly, isTrue);
    // 零授权如实降级, 不冒充可用 (B-DEGRADED)。
    expect(github.accounts.single.cloudDegraded, isTrue);
    api.grants['connector.github.a1'] = <String>['guse'];
    final ThirdPartyConnection granted =
        await _github(_store(_MemorySecretStore(), api));
    expect(granted.accounts.single.cloudDegraded, isFalse);
  });

  test('expired and bad-shape cloud entries degraded (B-DEGRADED)',
      () async {
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok',
      label: 'me',
      version: 1000,
    );
    api.grants['connector.github.a1'] = <String>['guse'];
    api.expiredNames.add('connector.github.a1');
    ThirdPartyConnection github =
        await _github(_store(_MemorySecretStore(), api));
    expect(github.accounts.single.cloudDegraded, isTrue);
    // 坏值形状: 非 JSON 值。
    api.vault['connector.github.a1'] = 'not-json';
    api.expiredNames.clear();
    github = await _github(_store(_MemorySecretStore(), api));
    expect(github.accounts.single.cloudDegraded, isTrue);
  });

  test('local backfill, rotate pushes by fingerprint (B-ROTATE)', () async {
    final _FakeApi api = _FakeApi();
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets);
    final ThirdPartyConnectorStore store = _store(secrets, api);
    // #342 新语义锁: pair absent 未知格 list 零 Push 不删
    // 本机, 降级展示; marker 在场 (known eff=null) 才补推。
    final ThirdPartyConnection unknown = await _github(store);
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(api.putCalls, 0);
    expect(unknown.accounts.single.accountId, 'a1');
    expect(unknown.accounts.single.cloudDegraded, isTrue);
    expect(
      secrets.data['third_party_connector.github.account.a1.key'],
      'tok-old',
    );
    _seedKnownNullMarker(api);
    await store.listConnections();
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    expect(api.vault['connector.github.a1'], contains('tok-old'));
    // 本机轮换新密钥且版本更新: 名字已存在也必须重推。
    _seedLocal(
      secrets,
      key: 'tok-new',
      at: '2026-12-19T12:00:00.000',
      cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-old'),
    );
    await store.listConnections();
    expect(api.vault['connector.github.a1'], contains('tok-new'));
    // 指纹相同不重复推。
    final int puts = api.putCalls;
    await store.listConnections();
    expect(api.putCalls, puts);
  });

  test('cloud newer than local is not overwritten, degraded', () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-cloud-new',
      label: 'me',
      version: DateTime.parse('2026-12-19T12:00:00.000')
          .millisecondsSinceEpoch,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(
      secrets,
      key: 'tok-local-old',
      cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-local-old'),
    );
    final ThirdPartyConnection github = await _github(_store(secrets, api));
    expect(api.vault['connector.github.a1'], contains('tok-cloud-new'));
    expect(github.accounts.single.cloudDegraded, isTrue);
  });

  test('tombstone stops stale device resurrecting (B-RESURRECT P2)',
      () async {
    final _FakeApi api = _FakeApi();
    final _MemorySecretStore secretsA = _MemorySecretStore();
    _seedLocal(secretsA, stableId: 'gh-42');
    // #342 迁移: known-null marker 模拟服务端已知身份,
    // list 补推建云条目 (未知格零 Push 见 B-ROTATE 锁)。
    _seedKnownNullMarker(api, stableId: 'gh-42');
    final ThirdPartyConnectorStore storeA = _store(secretsA, api);
    await storeA.listConnections();
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    // A 设备断开: 墓碑 + 删凭据。
    await storeA.disconnectAccount(thirdPartyDefById('github')!, 'a1');
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isTrue,
    );
    // B 设备陈旧本机条目: 列表不得补推复活, 本机收敛删除。
    final _MemorySecretStore secretsB = _MemorySecretStore();
    _seedLocal(secretsB, stableId: 'gh-42');
    final ThirdPartyConnection github =
        await _github(_store(secretsB, api));
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(github.accounts, isEmpty);
    expect(
      secretsB.data.keys.any((String k) => k.endsWith('.key')),
      isFalse,
    );
  });

  test('batch disconnect covers cloud-only entries (B-RESURRECT P4)',
      () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'cloud1',
      key: 'tok',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    final ThirdPartyConnectorStore store =
        _store(_MemorySecretStore(), api);
    await store.disconnect(thirdPartyDefById('github')!);
    expect(api.vault.containsKey('connector.github.cloud1'), isFalse);
    expect(
      api.vault.containsKey('connector-tombstone.github.cloud1'),
      isTrue,
    );
  });

  test('duplicate cloud identity keeps newest, cleans ghost (P3/P5)',
      () async {
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'old1',
      key: 'tok-old',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'new1',
      key: 'tok-new',
      label: 'me',
      stableId: 'gh-42',
      version: 2000,
    );
    final ThirdPartyConnection github =
        await _github(_store(_MemorySecretStore(), api));
    expect(github.accounts.length, 1);
    expect(github.accounts.single.accountId, 'new1');
    expect(api.vault.containsKey('connector.github.old1'), isFalse);
  });

  test('reconnect adopts cloud accountId, no double (B-DISCONNECT)',
      () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'cloud1',
      key: 'tok-old',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    final ThirdPartyConnectorStore store =
        _store(_MemorySecretStore(), api);
    final ThirdPartyConnection conn = await store.connectVerified(
      thirdPartyDefById('github')!,
      'tok-new',
      label: 'me',
      stableId: 'gh-42',
    );
    expect(conn.accounts.single.accountId, 'cloud1');
    expect(api.vault.containsKey('connector.github.cloud1'), isTrue);
    expect(api.vault['connector.github.cloud1'], contains('tok-new'));
    final ThirdPartyConnection github = await _github(store);
    expect(github.accounts.length, 1);
  });

  test('save pushes immediately without list (B-SCOPE P10)', () async {
    final _FakeApi api = _FakeApi();
    final ThirdPartyConnectorStore store =
        _store(_MemorySecretStore(), api);
    await store.connectVerified(
      thirdPartyDefById('github')!,
      'tok',
      label: 'me',
      stableId: 'gh-42',
    );
    expect(
      api.vault.keys.any((String k) => k.startsWith('connector.github.')),
      isTrue,
    );
  });

  test('hub down: no backfill storm, local shown, backoff (B-PERF P9)',
      () async {
    final _FakeApi api = _FakeApi()..down = true;
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets);
    DateTime now = DateTime.parse('2026-12-19T12:00:00.000');
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      cloudSync: ConnectorCloudSync(api, now: () => now),
    );
    final ThirdPartyConnection github = await _github(store);
    expect(github.accounts.single.accountId, 'a1');
    expect(api.putCalls, 0);
    final int lists = api.listCalls;
    await store.listConnections();
    // 退避期内不发请求。
    expect(api.listCalls, lists);
    now = now.add(const Duration(minutes: 2));
    await store.listConnections();
    expect(api.listCalls, lists + 1);
    expect(api.putCalls, 0);
  });

  test('dotted connector id converges, no repeat push (B-COPY P7)',
      () async {
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'my.conn',
      accountId: 'a.b',
      key: 'tok',
      version: 1000,
    );
    final CloudConnectorSnapshot snap = await sync.snapshot();
    expect(snap.ok, isTrue);
    expect(snap.accounts['my.conn']?.single.accountId, 'a.b');
  });


  test('A18 cloud: same email diff channel no cross-write/kill '
      '(B-IDENTITY-R2)', () async {
    final _FakeApi api = _FakeApi();
    // 云端 B: 同邮箱, 频道 UC-B。
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'youtube',
      accountId: 'b1',
      key: 'tok-b',
      label: 'same@example.com',
      identities: const <String>[
        'email:same@example.com',
        'youtube-channel:UC-B',
      ],
      version: 1000,
    );
    // 本机 A: 同邮箱, 频道 UC-A。列表不得把 A 密钥写进 B 条目。
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(
      secrets,
      connector: 'youtube',
      accountId: 'a1',
      key: 'tok-a',
      label: 'same@example.com',
      identities: const <String>[
        'email:same@example.com',
        'youtube-channel:UC-A',
      ],
    );
    final ThirdPartyConnectorStore store = _store(secrets, api);
    // #342 新语义锁: A 身份 pair absent 未知, list 零 Push
    // 不删本机, B 云条目不受影响; marker 在场后才补推 A。
    List<ThirdPartyConnection> list = await store.listConnections();
    ThirdPartyConnection yt =
        list.firstWhere((ThirdPartyConnection c) => c.def.id == 'youtube');
    expect(yt.accounts.length, 2);
    expect(api.vault.containsKey('connector.youtube.a1'), isFalse);
    expect(api.vault['connector.youtube.b1'], contains('tok-b'));
    expect(
      secrets.data['third_party_connector.youtube.account.a1.key'],
      'tok-a',
    );
    _seedKnownNullMarker(
      api,
      connector: 'youtube',
      identities: const <String>[
        'email:same@example.com',
        'youtube-channel:UC-A',
      ],
    );
    list = await store.listConnections();
    yt = list.firstWhere((ThirdPartyConnection c) => c.def.id == 'youtube');
    expect(yt.accounts.length, 2);
    expect(api.vault['connector.youtube.b1'], contains('tok-b'));
    expect(api.vault['connector.youtube.a1'], contains('tok-a'));
    // A 墓碑不得误杀 B: 断开 A 后 B 云条目仍在且展示。
    await store.disconnectAccount(thirdPartyDefById('youtube')!, 'a1');
    expect(api.vault.containsKey('connector.youtube.b1'), isTrue);
    final List<ThirdPartyConnection> after = await store.listConnections();
    final ThirdPartyConnection ytAfter =
        after.firstWhere((ThirdPartyConnection c) => c.def.id == 'youtube');
    expect(
      ytAfter.accounts.map((ThirdPartyAccount a) => a.accountId),
      contains('b1'),
    );
    expect(
      ytAfter.accounts.map((ThirdPartyAccount a) => a.accountId),
      isNot(contains('a1')),
    );
  });

  test('same stable diff email matches, email-only matches '
      '(B-IDENTITY-R2 variants)', () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'cloud1',
      key: 'tok',
      label: 'old@example.com',
      stableId: 'gh-42',
      identities: const <String>['email:old@example.com'],
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(
      secrets,
      key: 'tok',
      stableId: 'gh-42',
      identities: const <String>['email:new@example.com'],
    );
    final ThirdPartyConnection github = await _github(_store(secrets, api));
    expect(github.accounts.length, 1);
  });

  test('fast-clock stale device cannot resurrect (B-RESURRECT-R2 a)',
      () async {
    final _FakeApi api = _FakeApi();
    final _MemorySecretStore secretsA = _MemorySecretStore();
    _seedLocal(secretsA, stableId: 'gh-42');
    final ThirdPartyConnectorStore storeA = _store(secretsA, api);
    await storeA.listConnections();
    await storeA.disconnectAccount(thirdPartyDefById('github')!, 'a1');
    // B 设备时钟快一年: connectedAt 远未来也不得压过墓碑。
    final _MemorySecretStore secretsB = _MemorySecretStore();
    _seedLocal(
      secretsB,
      stableId: 'gh-42',
      at: '2027-12-19T00:00:00.000',
    );
    final ThirdPartyConnection github =
        await _github(_store(secretsB, api));
    expect(github.accounts, isEmpty);
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
  });

  test('concurrent remove tombstone not erased by push '
      '(B-RESURRECT-R2 b)', () async {
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    // push 写凭据期间并发 remove 落墓碑 (服务端戳更新)。
    api.onPut = (String name) {
      if (name == 'connector.github.a1') {
        api.onPut = null;
        api.serverNow = api.serverNow.add(const Duration(seconds: 10));
        api.updatedAt['connector-tombstone.github.a1'] = api.serverNow;
        api.vault['connector-tombstone.github.a1'] =
            '{"deleted":true,"version":1}';
      }
    };
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok',
      version: 1000,
    );
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isTrue,
    );
  });

  test('tombstone PUT failure keeps credential, queue flushes '
      '(B-RESURRECT-R2 c)', () async {
    final _FakeApi api = _FakeApi();
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets, stableId: 'gh-42');
    // #342 迁移: known-null marker 模拟服务端已知身份补推。
    _seedKnownNullMarker(api, stableId: 'gh-42');
    final ThirdPartyConnectorStore store = _store(secrets, api);
    await store.listConnections();
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    api.failPutNames.add('connector-tombstone.github.a1');
    await store.disconnectAccount(thirdPartyDefById('github')!, 'a1');
    // 墓碑没落: 云凭据不删, 意图在待删队列。
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    expect(
      secrets.data.keys.any((String k) => k.contains('pending')),
      isTrue,
    );
    api.failPutNames.clear();
    final ThirdPartyConnection github = await _github(store);
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(github.accounts, isEmpty);
  });

  test('hub-down disconnect cloud-only does not reappear '
      '(B-RESURRECT-R2 d)', () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'cloud1',
      key: 'tok',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    DateTime now = DateTime.parse('2026-12-19T12:00:00.000');
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      cloudSync: ConnectorCloudSync(api, now: () => now),
    );
    api.down = true;
    await store.disconnect(thirdPartyDefById('github')!);
    expect(
      secrets.data.keys.any((String k) => k.contains('pending')),
      isTrue,
    );
    api.down = false;
    now = now.add(const Duration(minutes: 2));
    final ThirdPartyConnection github = await _github(store);
    expect(github.accounts, isEmpty);
    expect(api.vault.containsKey('connector.github.cloud1'), isFalse);
  });

  test('fresh install stays disconnected', () async {
    final ThirdPartyConnectorStore store =
        _store(_MemorySecretStore(), _FakeApi());
    final List<ThirdPartyConnection> list = await store.listConnections();
    expect(list.every((ThirdPartyConnection c) => !c.connected), isTrue);
  });

  // ---- attempt3 R3 五族生成式矩阵 ----
  // 维度: 宕机时点 x 重连身份形 x 时钟偏移 x 基线有无。
  // 合法基线误拦计数: 基线在且本机轮换必须推 (不误拦),
  // 基线在且云端轮换必须不覆盖 (不误推), 逐格计数断言。

  test('R3-1 outage save-rotation retries after recovery '
      '(B-ROTATE-R3 P1 matrix)', () async {
    int legitPushed = 0;
    int legitBlocked = 0;
    for (final String outageAt in <String>['save', 'list']) {
      final _FakeApi api = _FakeApi();
      await ConnectorCloudSync(api).pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok-old',
        label: 'me',
        stableId: 'gh-42',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      _seedLocal(
        secrets,
        stableId: 'gh-42',
        cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-old'),
      );
      final ThirdPartyConnectorStore store = _store(secrets, api);
      if (outageAt == 'save') {
        api.down = true;
        await store.connectVerified(
          thirdPartyDefById('github')!,
          'tok-new',
          label: 'me',
          stableId: 'gh-42',
        );
        // 基线未毒化: 索引里仍是旧基线, 不是新密钥指纹。
        final String index =
            secrets.data['third_party_connector.github.accounts']!;
        expect(
          index,
          contains(ConnectorCloudSync.fingerprintOf('tok-old')),
          reason: outageAt,
        );
        expect(
          index,
          isNot(contains(ConnectorCloudSync.fingerprintOf('tok-new'))),
          reason: outageAt,
        );
        api.down = false;
      } else {
        // list 时点宕机: 本机已轮换 (基线旧), push 失败降级
        // 且基线保留, 恢复后重试。
        _seedLocal(
          secrets,
          key: 'tok-new',
          stableId: 'gh-42',
          cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-old'),
        );
        api.failPutNames.add('connector.github.a1');
        final ThirdPartyConnection during = await _github(store);
        expect(during.accounts.single.cloudDegraded, isTrue);
        expect(api.vault['connector.github.a1'], contains('tok-old'));
        api.failPutNames.clear();
      }
      final ThirdPartyConnection github = await _github(store);
      if ((api.vault['connector.github.a1'] ?? '').contains('tok-new')) {
        legitPushed++;
      } else {
        legitBlocked++;
      }
      expect(api.vault['connector.github.a1'], contains('tok-new'),
          reason: outageAt);
      expect(github.accounts.single.cloudDegraded, isFalse,
          reason: outageAt);
      // 恢复后基线推进到新指纹, 再 list 不重复推。
      final int puts = api.putCalls;
      await store.listConnections();
      expect(api.putCalls, puts, reason: outageAt);
    }
    expect(legitPushed, 2);
    expect(legitBlocked, 0);
    // 兄弟变体: 宕机期全新账号保存, 恢复后首推 (无云端条目)。
    final _FakeApi api2 = _FakeApi()..down = true;
    final _MemorySecretStore secrets2 = _MemorySecretStore();
    final ThirdPartyConnectorStore store2 = _store(secrets2, api2);
    await store2.connectVerified(
      thirdPartyDefById('github')!,
      'tok-fresh',
      label: 'me',
      stableId: 'gh-42',
    );
    api2.down = false;
    // #342 迁移+新语义锁: 离线保存 observed=null, 恢复后
    // pair absent 未知格零 Push 不删本机, 意图结算降级,
    // 须重新显式保存救回 (行为变更 2/3), 不再靠 list 首推。
    final ThirdPartyConnection held =
        await _github(_store(secrets2, api2));
    expect(
      api2.vault.values.any((String v) => v.contains('tok-fresh')),
      isFalse,
    );
    expect(held.accounts.single.cloudDegraded, isTrue);
    expect(
      secrets2.data.values.any((String v) => v == 'tok-fresh'),
      isTrue,
    );
    expect(
      secrets2.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    await _store(secrets2, api2).connectVerified(
      thirdPartyDefById('github')!,
      'tok-fresh',
      label: 'me',
      stableId: 'gh-42',
    );
    expect(
      api2.vault.values.any((String v) => v.contains('tok-fresh')),
      isTrue,
    );
  });

  test('R3-2 pending-delete cancelled by reconnect '
      '(B-DELETE-R3 P3 matrix)', () async {
    for (final String shape in <String>['same-id', 'identity-new-id']) {
      final _FakeApi api = _FakeApi();
      final _MemorySecretStore secrets = _MemorySecretStore();
      _seedLocal(secrets, stableId: 'gh-42');
      // #342 迁移: known-null marker 模拟服务端已知身份补推。
      _seedKnownNullMarker(api, stableId: 'gh-42');
      final ThirdPartyConnectorStore store = _store(secrets, api);
      await store.listConnections();
      api.failPutNames.add('connector-tombstone.github.a1');
      await store.disconnectAccount(thirdPartyDefById('github')!, 'a1');
      expect(api.vault.containsKey('connector.github.a1'), isTrue,
          reason: shape);
      api.failPutNames.clear();
      if (shape == 'identity-new-id') {
        // 待删条目改记旧 accountId, 重连认领云端 a1:
        // 身份 (stableId) 命中也必须取消, 不只 accountId。
        secrets.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'connectorId': 'github',
            'accountId': 'old-x',
            'stableId': 'gh-42',
          },
        ]);
      }
      await store.connectVerified(
        thirdPartyDefById('github')!,
        'tok-back',
        label: 'me',
        stableId: 'gh-42',
      );
      final ThirdPartyConnection github = await _github(store);
      expect(github.accounts.length, 1, reason: shape);
      expect(api.vault['connector.github.a1'], contains('tok-back'),
          reason: shape);
      expect(
        api.vault.containsKey('connector-tombstone.github.a1'),
        isFalse,
        reason: shape,
      );
    }
    // 留出: 绕过保存路径的本机重连条目 (恢复/种子) + 待删
    // 队列, 刷队列身份级跳过不误杀。
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      label: 'me',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(
      secrets,
      accountId: 'new-local',
      key: 'tok-old',
      stableId: 'gh-42',
      cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-old'),
    );
    secrets.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
      },
    ]);
    final ThirdPartyConnection github =
        await _github(_store(secrets, api));
    expect(github.accounts.length, 1);
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
  });

  test('R3-3 wildcard flush skips identity reconnect '
      '(B-DELETE-R3 P4 matrix)', () async {
    for (final String shape in <String>['online', 'outage']) {
      final _FakeApi api = _FakeApi();
      final ConnectorCloudSync seed = ConnectorCloudSync(api);
      await seed.pushAccount(
        connectorId: 'github',
        accountId: 'cloud1',
        key: 'tok-old',
        label: 'me',
        stableId: 'gh-42',
        version: 1000,
      );
      await seed.pushAccount(
        connectorId: 'github',
        accountId: 'cloud2',
        key: 'tok-other',
        label: 'other',
        stableId: 'gh-99',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      DateTime now = DateTime.parse('2026-12-19T12:00:00.000');
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        cloudSync: ConnectorCloudSync(api, now: () => now),
      );
      api.down = true;
      await store.disconnect(thirdPartyDefById('github')!);
      // 通配待删已落队列。
      expect(
        secrets.data.values.any((String v) => v.contains('"*"')),
        isTrue,
        reason: shape,
      );
      if (shape == 'outage') {
        // 宕机期以新 accountId 同 stableId 重连。
        await store.connectVerified(
          thirdPartyDefById('github')!,
          'tok-back',
          label: 'me',
          stableId: 'gh-42',
        );
        api.down = false;
        now = now.add(const Duration(minutes: 5));
      } else {
        api.down = false;
        now = now.add(const Duration(minutes: 5));
        await store.connectVerified(
          thirdPartyDefById('github')!,
          'tok-back',
          label: 'me',
          stableId: 'gh-42',
        );
      }
      final ThirdPartyConnection github = await _github(store);
      // 重连身份存活 (通配只按 accountId 跳过会误杀),
      // 另一云端独有条目照删。
      expect(
        github.accounts
            .any((ThirdPartyAccount a) => a.stableId == 'gh-42'),
        isTrue,
        reason: shape,
      );
      expect(api.vault.containsKey('connector.github.cloud1'), isTrue,
          reason: shape);
      expect(api.vault.containsKey('connector.github.cloud2'), isFalse,
          reason: shape);
    }
  });

  test('R3-4 tomb gate server-vs-server, fast clock '
      '(B-TOMB-GATE-R3 P5 matrix)', () async {
    final int fastAssigned =
        DateTime.utc(2027, 12, 19).millisecondsSinceEpoch;
    for (final int assigned in <int>[1000, fastAssigned]) {
      final _FakeApi api = _FakeApi();
      final ConnectorCloudSync sync = ConnectorCloudSync(api);
      api.onPut = (String name) {
        if (name == 'connector.github.a1') {
          api.onPut = null;
          // 并发 remove 在凭据 PUT 之后落墓碑: 服务端戳更新。
          api.serverNow = api.serverNow.add(const Duration(seconds: 10));
          api.updatedAt['connector-tombstone.github.a1'] = api.serverNow;
          api.vault['connector-tombstone.github.a1'] =
              '{"deleted":true,"version":1}';
        }
      };
      await sync.pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok',
        version: assigned,
      );
      expect(
        api.vault.containsKey('connector-tombstone.github.a1'),
        isTrue,
        reason: 'assigned=$assigned',
      );
    }
    // 合法重连: 墓碑服务端戳早于凭据戳 -> 删墓碑 (不误拦)。
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.removeAccount('github', 'a1', stableId: 'gh-42');
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isTrue,
    );
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-back',
      stableId: 'gh-42',
      version: 1000,
    );
    // #342 迁移+新语义锁: Push 原语不链式删墓碑 (旧墓碑门
    // 已删, 防并发 remove 墓碑被抹), 墓碑由下一轮保留格
    // ClearTombstone fold 清除, 凭据不被误杀。
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isTrue,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(
      secrets,
      key: 'tok-back',
      stableId: 'gh-42',
      cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-back'),
    );
    await _github(_store(secrets, api));
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isFalse,
    );
    expect(api.vault['connector.github.a1'], contains('tok-back'));
    // 留出: 凭据服务端戳缺失 -> 不删墓碑 (无法证明先后)。
    final _FakeApi api2 = _FakeApi();
    api2.vault['connector-tombstone.github.a1'] =
        '{"deleted":true,"version":1}';
    api2.updatedAt['connector-tombstone.github.a1'] =
        DateTime.utc(2026, 12, 19);
    api2.onPut = (String name) {
      if (name == 'connector.github.a1') {
        api2.updatedAt.remove(name);
      }
    };
    await ConnectorCloudSync(api2).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok',
      version: fastAssigned,
    );
    expect(
      api2.vault.containsKey('connector-tombstone.github.a1'),
      isTrue,
    );
  });

  test('R3-5 no-baseline skew never rolls back cloud rotation '
      '(B-ROTATE-R3 P2 matrix)', () async {
    int cloudKept = 0;
    int legitPushed = 0;
    for (final String at in <String>[
      '2025-12-19T00:00:00.000',
      '2026-12-19T00:00:00.000',
      '2027-12-19T00:00:00.000',
    ]) {
      final _FakeApi api = _FakeApi();
      await ConnectorCloudSync(api).pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok-cloud-rotated',
        label: 'me',
        stableId: 'gh-42',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      // 无基线 + 本机旧密钥, connectedAt 任意偏移都不覆盖。
      _seedLocal(secrets, key: 'tok-revoked', stableId: 'gh-42', at: at);
      final ThirdPartyConnection github =
          await _github(_store(secrets, api));
      if ((api.vault['connector.github.a1'] ?? '')
          .contains('tok-cloud-rotated')) {
        cloudKept++;
      }
      expect(api.vault['connector.github.a1'],
          contains('tok-cloud-rotated'),
          reason: at);
      expect(github.accounts.single.cloudDegraded, isTrue, reason: at);
    }
    expect(cloudKept, 3);
    // 合法基线不误拦: 基线=云端旧指纹, 本机轮换照推;
    // 基线=本机指纹, 云端轮换不覆盖; 双变云端为准。
    for (final (String, String, String, bool) cell
        in <(String, String, String, bool)>[
      ('tok-old', 'tok-new', 'tok-old', true),
      ('tok-old', 'tok-old', 'tok-cloud', false),
      ('tok-old', 'tok-new', 'tok-cloud', false),
    ]) {
      final _FakeApi api = _FakeApi();
      await ConnectorCloudSync(api).pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: cell.$3,
        label: 'me',
        stableId: 'gh-42',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      _seedLocal(
        secrets,
        key: cell.$2,
        stableId: 'gh-42',
        at: '2027-12-19T00:00:00.000',
        cloudFingerprint: ConnectorCloudSync.fingerprintOf(cell.$1),
      );
      await _github(_store(secrets, api));
      final bool pushed =
          (api.vault['connector.github.a1'] ?? '').contains(cell.$2) &&
              cell.$2 != cell.$3;
      if (cell.$4) {
        expect(pushed, isTrue, reason: '$cell');
        legitPushed++;
      } else {
        expect(api.vault['connector.github.a1'], contains(cell.$3),
            reason: '$cell');
      }
    }
    expect(legitPushed, 1);
  });

  test('R3 hold-out: corrupt pending queue marked, snapshot '
      'identities cleaned', () async {
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok',
      label: 'me',
      stableId: 'gh-42',
      identities: const <String>[
        'email:ME@Example.COM',
        'bad namespace:x',
        'email:not-an-email',
        'stable:gh-42',
      ],
      version: 1000,
    );
    final CloudConnectorSnapshot snap =
        await ConnectorCloudSync(api).snapshot();
    expect(snap.accounts['github']!.single.identities,
        <String>['email:me@example.com', 'stable:gh-42']);
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets, stableId: 'gh-42');
    secrets.data['third_party_connector.pending_cloud_deletes'] =
        'not-json{';
    final ThirdPartyConnection github =
        await _github(_store(secrets, api));
    // 损坏不静默: 标待同步, 且不乱删云端条目。
    expect(github.accounts.single.cloudPendingSync, isTrue);
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
  });

  test('R4-1 equal-stamp tie: credential wins everywhere '
      '(B-TOMB-TIE-R4 matrix)', () async {
    int legitSurvived = 0;
    int legitBlocked = 0;
    // 等戳 x {本机+云端凭据, 云端独有} x 墓碑戳 {早, 等, 晚}:
    // 墓碑严格更新才判死, 等戳凭据赢平局 (与删墓碑门 >= 同规)。
    for (final int deltaSeconds in <int>[-10, 0, 10]) {
      for (final bool local in <bool>[true, false]) {
        final _FakeApi api = _FakeApi();
        await ConnectorCloudSync(api).pushAccount(
          connectorId: 'github',
          accountId: 'a1',
          key: 'tok-back',
          label: 'me',
          stableId: 'gh-42',
          version: 1000,
        );
        final DateTime credStamp =
            api.updatedAt['connector.github.a1']!;
        api.vault['connector-tombstone.github.a1'] =
            '{"deleted":true,"stable_id":"gh-42","version":1}';
        api.updatedAt['connector-tombstone.github.a1'] =
            credStamp.add(Duration(seconds: deltaSeconds));
        final _MemorySecretStore secrets = _MemorySecretStore();
        if (local) {
          _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
        }
        final ThirdPartyConnection github =
            await _github(_store(secrets, api));
        final bool alive = github.accounts
            .any((ThirdPartyAccount a) => a.accountId == 'a1');
        if (deltaSeconds > 0) {
          expect(alive, isFalse, reason: 'delta=$deltaSeconds local=$local');
          if (local) {
            expect(
              secrets.data[
                  'third_party_connector.github.account.a1.key'],
              isNull,
              reason: 'newer tombstone propagates delete',
            );
          }
        } else {
          if (alive) {
            legitSurvived++;
          } else {
            legitBlocked++;
          }
          expect(alive, isTrue, reason: 'delta=$deltaSeconds local=$local');
          expect(api.vault.containsKey('connector.github.a1'), isTrue,
              reason: 'delta=$deltaSeconds local=$local');
          if (local) {
            expect(
              secrets.data[
                  'third_party_connector.github.account.a1.key'],
              'tok-back',
              reason: 'equal-stamp reconnect key not cleared',
            );
          }
        }
      }
    }
    expect(legitSurvived, 4);
    expect(legitBlocked, 0);
    // 无凭据条目 (match 为空): 墓碑仍判死, 不因平局规则复活。
    final _FakeApi api = _FakeApi();
    api.vault['connector-tombstone.github.a1'] =
        '{"deleted":true,"stable_id":"gh-42","version":1}';
    api.updatedAt['connector-tombstone.github.a1'] =
        DateTime.utc(2026, 12, 19);
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets, key: 'tok-stale', stableId: 'gh-42');
    final ThirdPartyConnection github =
        await _github(_store(secrets, api));
    expect(github.accounts, isEmpty);
  });

  test('R4-2 gate delete-tombstone failure at equal stamps '
      '(B-TOMB-TIE-R4 Q1)', () async {
    // 合法重连: 门判定凭据赢平局但 deleteSecret 失败被吞,
    // push 仍 true、墓碑留存; 下一轮列表不得清本机密钥。
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.removeAccount('github', 'a1', stableId: 'gh-42');
    api.failDeleteNames.add('connector-tombstone.github.a1');
    api.onPut = (String name) {
      if (name == 'connector.github.a1') {
        // ms 截断平局: 墓碑戳与新凭据戳相等。
        api.updatedAt['connector-tombstone.github.a1'] =
            api.updatedAt[name]!;
      }
    };
    final bool pushed = await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-back',
      stableId: 'gh-42',
      version: 1000,
    );
    expect(pushed, isTrue);
    expect(api.vault.containsKey('connector-tombstone.github.a1'), isTrue);
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
    final ThirdPartyConnection github =
        await _github(_store(secrets, api));
    expect(github.accounts.single.accountId, 'a1');
    expect(
      secrets.data['third_party_connector.github.account.a1.key'],
      'tok-back',
    );
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
  });

  test('R4-3 flush interleave: save/enqueue/cancel during flush '
      '(B-DELETE-R4 matrix)', () async {
    // 保存落在检查与 remove 之间 (非通配): 重连补推存活。
    for (final bool wildcard in <bool>[false, true]) {
      final _FakeApi api = _FakeApi();
      final ConnectorCloudSync sync = ConnectorCloudSync(api);
      await sync.pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok-old',
        stableId: 'gh-42',
        version: 1000,
      );
      await sync.pushAccount(
        connectorId: 'github',
        accountId: 'a2',
        key: 'tok-other',
        stableId: 'gh-99',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.data['third_party_connector.pending_cloud_deletes'] =
          jsonEncode(<Map<String, Object?>>[
        <String, Object?>{
          'qid': 'q1',
          'connectorId': 'github',
          'accountId': wildcard ? '*' : 'a1',
          if (!wildcard) 'stableId': 'gh-42',
          // #342 迁移: 新世界 delete 意图带 target 上下文,
          // 遗留 target=null 对云非空按过期不误杀 (R-LEGACY)。
          if (!wildcard)
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-old'),
        },
      ]);
      api.onPut = (String name) {
        if (name == 'connector-tombstone.github.a1') {
          api.onPut = null;
          // remove 进行中用户重连 a1 (本机落盘)。
          _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
        }
      };
      final ThirdPartyConnection github =
          await _github(_store(secrets, api));
      expect(api.vault.containsKey('connector.github.a1'), isTrue,
          reason: 'wildcard=$wildcard reconnect survives flush');
      expect(
        github.accounts
            .any((ThirdPartyAccount a) => a.accountId == 'a1'),
        isTrue,
        reason: 'wildcard=$wildcard',
      );
      if (wildcard) {
        expect(api.vault.containsKey('connector.github.a2'), isFalse,
            reason: 'wildcard still deletes cloud-only a2');
      }
    }
    // 刷队列期间新入队待删: 合并写保留, 下一轮照刷。
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-1',
      stableId: 'gh-42',
      version: 1000,
    );
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a2',
      key: 'tok-2',
      stableId: 'gh-99',
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-1'),
      },
    ]);
    api.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api.onPut = null;
        // 刷 a1 期间新删除意图 a2 入队 (另一路落盘)。
        secrets.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'qid': 'q1',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-1'),
          },
          <String, Object?>{
            'qid': 'q2',
            'connectorId': 'github',
            'accountId': 'a2',
            'stableId': 'gh-99',
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-2'),
          },
        ]);
      }
    };
    await _github(_store(secrets, api));
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(api.vault.containsKey('connector.github.a2'), isTrue,
        reason: 'mid-flush enqueue not executed this round');
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      contains('q2'),
      reason: 'mid-flush enqueue survives merge-on-write',
    );
    await _github(_store(secrets, api));
    expect(api.vault.containsKey('connector.github.a2'), isFalse,
        reason: 'preserved enqueue flushes next round');
    // 刷队列期间取消待删: 被取消条目不执行。
    final _FakeApi api2 = _FakeApi();
    final ConnectorCloudSync sync2 = ConnectorCloudSync(api2);
    await sync2.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-1',
      stableId: 'gh-42',
      version: 1000,
    );
    await sync2.pushAccount(
      connectorId: 'github',
      accountId: 'a2',
      key: 'tok-2',
      stableId: 'gh-99',
      version: 1000,
    );
    final _MemorySecretStore secrets2 = _MemorySecretStore();
    secrets2.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-1'),
      },
      <String, Object?>{
        'qid': 'q2',
        'connectorId': 'github',
        'accountId': 'a2',
        'stableId': 'gh-99',
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-2'),
      },
    ]);
    api2.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api2.onPut = null;
        // 刷 a1 期间 a2 待删被重连取消。
        secrets2.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'qid': 'q1',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-1'),
          },
        ]);
      }
    };
    await _github(_store(secrets2, api2));
    expect(api2.vault.containsKey('connector.github.a1'), isFalse);
    expect(api2.vault.containsKey('connector.github.a2'), isTrue,
        reason: 'cancelled mid-flush entry not executed');
    // 留出: 同 JSON 新 qid 重入队不被本轮结算误删。
    final _FakeApi api3 = _FakeApi();
    await ConnectorCloudSync(api3).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-1',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets3 = _MemorySecretStore();
    secrets3.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q-old',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-1'),
      },
    ]);
    api3.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api3.onPut = null;
        secrets3.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'qid': 'q-new',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-1'),
          },
        ]);
      }
    };
    await _github(_store(secrets3, api3));
    expect(
      secrets3.data['third_party_connector.pending_cloud_deletes'],
      contains('q-new'),
      reason: 'identical re-enqueue with new qid preserved',
    );
  });

  test('R5-1 repush failure keeps reconnect alive until converge '
      '(B-REPUSH-R5 matrix)', () async {
    // C1 窗口 x {非通配, 通配}: 保存 PUT 落在 remove 删凭据
    // 前, 补推 PUT 瞬时失败。同轮裁决不得判死本机密钥,
    // 补推意图留队; 失败清除后下一轮收敛。
    for (final bool wildcard in <bool>[false, true]) {
      final _FakeApi api = _FakeApi();
      final ConnectorCloudSync sync = ConnectorCloudSync(api);
      await sync.pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok-old',
        stableId: 'gh-42',
        version: 1000,
      );
      await sync.pushAccount(
        connectorId: 'github',
        accountId: 'a2',
        key: 'tok-other',
        stableId: 'gh-99',
        version: 1000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.data['third_party_connector.pending_cloud_deletes'] =
          jsonEncode(<Map<String, Object?>>[
        <String, Object?>{
          'qid': 'q1',
          'connectorId': 'github',
          'accountId': wildcard ? '*' : 'a1',
          if (!wildcard) 'stableId': 'gh-42',
          // #342 迁移: 新世界 delete 意图带 target 上下文。
          if (!wildcard)
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-old'),
        },
      ]);
      api.onPut = (String name) {
        if (name == 'connector-tombstone.github.a1') {
          api.onPut = null;
          // 重连保存本机落盘 + 云端 PUT 已落地, 随后 remove
          // 删掉云端凭据, 补推 PUT 瞬时失败。
          _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
          api.vault['connector.github.a1'] =
              '{"key":"tok-back","stable_id":"gh-42","version":2,'
              '"fingerprint":"${ConnectorCloudSync.fingerprintOf('tok-back')}"}';
          api.updatedAt['connector.github.a1'] = api.serverNow;
          api.failPutNames.add('connector.github.a1');
        }
      };
      final ThirdPartyConnection during =
          await _github(_store(secrets, api));
      expect(
        during.accounts.any((ThirdPartyAccount a) =>
            a.accountId == 'a1' && a.cloudPendingSync),
        isTrue,
        reason: 'wildcard=$wildcard same-round adjudication survives',
      );
      expect(
        secrets.data['third_party_connector.github.account.a1.key'],
        'tok-back',
        reason: 'wildcard=$wildcard local key not cleared',
      );
      expect(api.vault.containsKey('connector.github.a1'), isFalse,
          reason: 'wildcard=$wildcard remove deleted cloud credential');
      expect(
        secrets.data['third_party_connector.pending_cloud_deletes'],
        contains('repush'),
        reason: 'wildcard=$wildcard repush intent persisted',
      );
      if (wildcard) {
        expect(api.vault.containsKey('connector.github.a2'), isFalse,
            reason: 'wildcard still deletes cloud-only a2');
      }
      api.failPutNames.clear();
      final ThirdPartyConnection after =
          await _github(_store(secrets, api));
      expect(api.vault['connector.github.a1'], contains('tok-back'),
          reason: 'wildcard=$wildcard repush converges next round');
      // #342 迁移: Push 不链清墓碑, 下一轮保留格 fold 清除。
      expect(
          api.vault.containsKey('connector-tombstone.github.a1'), isTrue,
          reason: 'wildcard=$wildcard push does not chain-clear');
      await _github(_store(secrets, api));
      expect(
          api.vault.containsKey('connector-tombstone.github.a1'), isFalse,
          reason: 'wildcard=$wildcard tombstone cleared next round');
      expect(
        secrets.data['third_party_connector.pending_cloud_deletes'],
        isNull,
        reason: 'wildcard=$wildcard intent settled after success',
      );
      expect(
        after.accounts.any((ThirdPartyAccount a) =>
            a.accountId == 'a1' && !a.cloudPendingSync),
        isTrue,
        reason: 'wildcard=$wildcard',
      );
    }
    // 密钥读空变体: liveLocal 见到密钥, 紧接着 _storedSecret
    // 读空。不得静默放弃结算, 意图留队同轮存活后收敛。
    final _FakeApi api = _FakeApi();
    await ConnectorCloudSync(api).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        // #342 迁移: 新世界 delete 意图带 target 上下文。
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-old'),
      },
    ]);
    api.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api.onPut = null;
        _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
        // #342 重校准: aftermath 救回重读 + 重跑采集各读
        // 一次密钥, 第 3 次 (Push 执行前重查) 读空。
        secrets.nullAfterReads[
            'third_party_connector.github.account.a1.key'] = 2;
      }
    };
    final ThirdPartyConnection during =
        await _github(_store(secrets, api));
    expect(
      during.accounts.any((ThirdPartyAccount a) => a.accountId == 'a1'),
      isTrue,
      reason: 'key-read-empty same-round survives',
    );
    expect(
      secrets.data['third_party_connector.github.account.a1.key'],
      'tok-back',
    );
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      contains('repush'),
    );
    secrets.nullAfterReads.clear();
    await _github(_store(secrets, api));
    expect(api.vault['connector.github.a1'], contains('tok-back'),
        reason: 'key readable again repush converges');
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
  });

  test('R5-2 equal-stamp credential delete failure retries '
      '(B-DELETE-RETRY-R5 matrix)', () async {
    // 单元面: 删凭据 500 返回 false, 404 视为成功。
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    api.failDeleteNames.add('connector.github.a1');
    expect(await sync.removeAccount('github', 'a1', stableId: 'gh-42'),
        isFalse);
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    api.failDeleteNames.clear();
    expect(await sync.removeAccount('github', 'a1', stableId: 'gh-42'),
        isTrue);
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(await sync.removeAccount('github', 'a9'), isTrue,
        reason: 'credential 404 is delete success');
    // 队列面: 等戳 + 删凭据瞬时失败, 条目留队; 重试重 PUT
    // 墓碑拿严格更新戳后删除收敛, 意图不丢失。
    final _FakeApi api2 = _FakeApi();
    await ConnectorCloudSync(api2).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        // #342 迁移: 新世界 delete 意图带 target 上下文,
        // 遗留 target=null 对云非空过期不执行删除。
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-old'),
      },
    ]);
    api2.failDeleteNames.add('connector.github.a1');
    api2.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        // ms 截断等戳: 墓碑戳与凭据戳相等, 平局凭据赢,
        // 删凭据失败时账号暂存活但删除意图必须留队。
        api2.updatedAt[name] = api2.updatedAt['connector.github.a1']!;
      }
    };
    await _github(_store(secrets, api2));
    expect(api2.vault.containsKey('connector.github.a1'), isTrue,
        reason: 'equal-stamp credential survives failed delete');
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      contains('q1'),
      reason: 'delete intent retained for retry',
    );
    api2.failDeleteNames.clear();
    api2.onPut = null;
    final ThirdPartyConnection after =
        await _github(_store(secrets, api2));
    expect(api2.vault.containsKey('connector.github.a1'), isFalse,
        reason: 'retry re-PUT tombstone and deletes credential');
    expect(after.accounts, isEmpty);
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    // 留出兄弟面: remove 删凭据失败期间重连, 补推成功结算
    // 待删条目, 重连不被等戳墓碑杀。
    final _FakeApi api3 = _FakeApi();
    await ConnectorCloudSync(api3).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets3 = _MemorySecretStore();
    secrets3.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        // #342 迁移: 新世界 delete 意图带 target 上下文,
        // 遗留 target=null 对云非空过期不执行删除。
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-old'),
      },
    ]);
    api3.failDeleteNames.add('connector.github.a1');
    api3.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api3.onPut = null;
        _seedLocal(secrets3, key: 'tok-back', stableId: 'gh-42');
        api3.vault['connector.github.a1'] =
            '{"key":"tok-back","stable_id":"gh-42","version":2,'
            '"fingerprint":"${ConnectorCloudSync.fingerprintOf('tok-back')}"}';
        api3.updatedAt['connector.github.a1'] = api3.serverNow;
      }
    };
    final ThirdPartyConnection held =
        await _github(_store(secrets3, api3));
    expect(
      held.accounts.any((ThirdPartyAccount a) => a.accountId == 'a1'),
      isTrue,
    );
    expect(api3.vault['connector.github.a1'], contains('tok-back'));
    expect(
      secrets3.data['third_party_connector.pending_cloud_deletes'],
      isNull,
      reason: 'repush success settles despite remove failure',
    );
  });

  test('R6-1 repush intent never rolls back other-device rotation '
      '(B-REPUSH-ROTATE-R6 matrix)', () async {
    // 意图在场 x 基线 {旧指纹, 空} x 云端 {他机轮换, 本机
    // 轮换面, 墓碑 dead}: 他机轮换云胜+意图清+降级; 本机
    // 轮换 (云==基线) 合法补推不误拦; dead 自由补推恢复。
    int cloudWon = 0;
    int legitPushed = 0;
    for (final bool withBaseline in <bool>[true, false]) {
      final _FakeApi api = _FakeApi();
      await ConnectorCloudSync(api).pushAccount(
        connectorId: 'github',
        accountId: 'a1',
        key: 'tok-rotated',
        stableId: 'gh-42',
        version: 2000,
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      _seedLocal(
        secrets,
        key: 'tok-old',
        stableId: 'gh-42',
        cloudFingerprint: withBaseline
            ? ConnectorCloudSync.fingerprintOf('tok-old')
            : null,
      );
      secrets.data['third_party_connector.pending_cloud_deletes'] =
          jsonEncode(<Map<String, Object?>>[
        <String, Object?>{
          'qid': 'q1',
          'kind': 'repush',
          'connectorId': 'github',
          'accountId': 'a1',
          'stableId': 'gh-42',
        },
      ]);
      final ThirdPartyConnection github =
          await _github(_store(secrets, api));
      expect(api.vault['connector.github.a1'], contains('tok-rotated'),
          reason: 'baseline=$withBaseline cloud rotation not rolled back');
      expect(
        secrets.data['third_party_connector.pending_cloud_deletes'],
        isNull,
        reason: 'baseline=$withBaseline intent settled cloud-wins',
      );
      expect(github.accounts.single.cloudDegraded, isTrue,
          reason: 'baseline=$withBaseline local marked degraded');
      expect(
        secrets.data['third_party_connector.github.account.a1.key'],
        'tok-old',
        reason: 'baseline=$withBaseline local key kept',
      );
      cloudWon++;
    }
    expect(cloudWon, 2);
    // 合法面: 云==基线, 本机已轮换, 意图补推必须推。
    final _FakeApi api2 = _FakeApi();
    await ConnectorCloudSync(api2).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets2 = _MemorySecretStore();
    _seedLocal(
      secrets2,
      key: 'tok-new',
      stableId: 'gh-42',
      cloudFingerprint: ConnectorCloudSync.fingerprintOf('tok-old'),
    );
    secrets2.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'kind': 'repush',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
      },
    ]);
    final ThirdPartyConnection rotated =
        await _github(_store(secrets2, api2));
    expect(api2.vault['connector.github.a1'], contains('tok-new'),
        reason: 'local rotation with intent still pushes');
    expect(rotated.accounts.single.cloudDegraded, isFalse);
    expect(
      secrets2.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    legitPushed++;
    // #342 新语义锁: 遗留 repush observed=null 安全侧,
    // 墓碑 eff 非空即过期判死零 Push, 不再 dead 面自由
    // 补推 (行为变更 1); 新意图带 observed 才恢复 (下)。
    final _FakeApi apiLegacy = _FakeApi();
    final ConnectorCloudSync syncLegacy = ConnectorCloudSync(apiLegacy);
    await syncLegacy.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    await syncLegacy.removeAccount('github', 'a1', stableId: 'gh-42');
    final _MemorySecretStore secretsLegacy = _MemorySecretStore();
    _seedLocal(secretsLegacy, key: 'tok-back', stableId: 'gh-42');
    secretsLegacy.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'kind': 'repush',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
      },
    ]);
    final ThirdPartyConnection legacyHeld =
        await _github(_store(secretsLegacy, apiLegacy));
    expect(apiLegacy.vault.containsKey('connector.github.a1'), isFalse,
        reason: 'legacy repush observed=null expires on tombstone');
    expect(legacyHeld.accounts, isEmpty);
    expect(
      secretsLegacy.data['third_party_connector.github.account.a1.key'],
      isNull,
    );
    expect(
      secretsLegacy.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    // dead 面: 只有墓碑, 新世界意图带 observed=eff 与
    // origin 上下文补推恢复, 墓碑下一轮保留格清除。
    final _FakeApi api3 = _FakeApi();
    final ConnectorCloudSync sync3 = ConnectorCloudSync(api3);
    await sync3.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    await sync3.removeAccount('github', 'a1', stableId: 'gh-42');
    final _MemorySecretStore secrets3 = _MemorySecretStore();
    _seedLocal(secrets3, key: 'tok-back', stableId: 'gh-42');
    secrets3.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'kind': 'repush',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        // #342 迁移: 意图登记时已见墓碑 eff, observed 不过期。
        'observedTombStamp': api3
            .updatedAt['connector-tombstone.github.a1']!
            .millisecondsSinceEpoch,
        'origin': 'explicitSave',
      },
    ]);
    await _github(_store(secrets3, api3));
    expect(api3.vault['connector.github.a1'], contains('tok-back'),
        reason: 'dead tombstone repush with observed restores');
    // Push 不链清墓碑, 下一轮保留格 fold 清除。
    expect(
        api3.vault.containsKey('connector-tombstone.github.a1'), isTrue);
    await _github(_store(secrets3, api3));
    expect(
        api3.vault.containsKey('connector-tombstone.github.a1'), isFalse);
    expect(
      secrets3.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    legitPushed++;
    expect(legitPushed, 2);
  });

  test('R6-2 save push failure registers intent, survives tombstone '
      '(B-REPUSH-SAVE-R6 matrix)', () async {
    // 变体 a: 他机墓碑在先, 离线重连保存 push 失败登记意图;
    // 同轮裁决存活, 恢复后补推收敛。
    final _FakeApi api = _FakeApi();
    final ConnectorCloudSync sync = ConnectorCloudSync(api);
    await sync.pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    await sync.removeAccount('github', 'a1', stableId: 'gh-42');
    final _MemorySecretStore secrets = _MemorySecretStore();
    _seedLocal(secrets, key: 'tok-old', stableId: 'gh-42');
    final ThirdPartyConnectorStore store = _store(secrets, api);
    api.failPutNames.add('connector.github.a1');
    await store.connectVerified(
      thirdPartyDefById('github')!,
      'tok-back',
      label: 'me',
      stableId: 'gh-42',
    );
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      contains('repush'),
      reason: 'save push failure registers repush intent',
    );
    final ThirdPartyConnection during = await _github(store);
    expect(
      during.accounts.any((ThirdPartyAccount a) => a.cloudPendingSync),
      isTrue,
      reason: 'offline reconnect survives other-device tombstone',
    );
    expect(
      secrets.data.values.any((String v) => v == 'tok-back'),
      isTrue,
      reason: 'local key not cleared by tombstone',
    );
    api.failPutNames.clear();
    await _github(store);
    expect(api.vault.values.any((String v) => v.contains('tok-back')),
        isTrue,
        reason: 'repush converges after recovery');
    expect(
      secrets.data['third_party_connector.pending_cloud_deletes'],
      isNull,
      reason: 'intent settled after convergence',
    );
    // 变体 b: 保存落在采集 snapshot 期间 (三读序后两读
    // 见到本机+意图), explicitSave 意图不被待删误杀。
    final _FakeApi api2 = _FakeApi();
    await ConnectorCloudSync(api2).pushAccount(
      connectorId: 'github',
      accountId: 'a1',
      key: 'tok-old',
      stableId: 'gh-42',
      version: 1000,
    );
    final _MemorySecretStore secrets2 = _MemorySecretStore();
    secrets2.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
        // #342 迁移: 新世界 delete 意图带 target 上下文。
        'targetFingerprint':
            ConnectorCloudSync.fingerprintOf('tok-old'),
      },
    ]);
    int lists = 0;
    api2.onList = () {
      lists++;
      if (lists == 1) {
        // #342 迁移: 单一管线三读序 snapshot->本机->队列,
        // 保存落在 snapshot 期间即被本机/队列读见到 (旧双
        // 快照刷后重读时序已不存在); 意图带 origin 上下文,
        // eff known-null 时 observed=null 不过期。
        _seedLocal(secrets2, key: 'tok-back', stableId: 'gh-42');
        secrets2.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'qid': 'q1',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
            'targetFingerprint':
                ConnectorCloudSync.fingerprintOf('tok-old'),
          },
          <String, Object?>{
            'qid': 'q2',
            'kind': 'repush',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
            'origin': 'explicitSave',
          },
        ]);
        api2.failPutNames.add('connector.github.a1');
      }
    };
    final ThirdPartyConnection held =
        await _github(_store(secrets2, api2));
    api2.onList = null;
    expect(
      held.accounts.any((ThirdPartyAccount a) => a.accountId == 'a1'),
      isTrue,
      reason: 'save during flush survives via queue re-read',
    );
    expect(
      secrets2.data['third_party_connector.github.account.a1.key'],
      'tok-back',
    );
    expect(
      secrets2.data['third_party_connector.pending_cloud_deletes'],
      contains('repush'),
      reason: 'intent retained while push still failing',
    );
    api2.failPutNames.clear();
    await _github(_store(secrets2, api2));
    expect(api2.vault['connector.github.a1'], contains('tok-back'),
        reason: 'converges next round');
    expect(
      secrets2.data['third_party_connector.pending_cloud_deletes'],
      isNull,
    );
    // 留出兄弟面: 保存 push 成功清同身份旧意图。
    final _FakeApi api3 = _FakeApi();
    final _MemorySecretStore secrets3 = _MemorySecretStore();
    secrets3.data['third_party_connector.pending_cloud_deletes'] =
        jsonEncode(<Map<String, Object?>>[
      <String, Object?>{
        'qid': 'q1',
        'kind': 'repush',
        'connectorId': 'github',
        'accountId': 'a1',
        'stableId': 'gh-42',
      },
    ]);
    await _store(secrets3, api3).connectVerified(
      thirdPartyDefById('github')!,
      'tok-back',
      label: 'me',
      stableId: 'gh-42',
    );
    expect(
      secrets3.data['third_party_connector.pending_cloud_deletes'],
      isNull,
      reason: 'save push success clears stale repush intent',
    );
  });
}
