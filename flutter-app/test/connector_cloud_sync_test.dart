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

  static const Set<String> _echo = <String>{
    'label',
    'stable_id',
    'identities',
    'connected_at',
    'base_url',
    'version',
    'fingerprint',
    'deleted',
  };

  @override
  Future<List<SecretEntry>> listSecrets() async {
    listCalls++;
    onList?.call();
    if (down) throw Exception('hub down');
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
    final String? raw = vault[name];
    if (raw == null) throw Exception('not found');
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
            (e.value is String || e.value is int || e.value is bool))
          e.key as String: e.value as Object?,
    };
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
    serverNow = serverNow.add(const Duration(seconds: 1));
    updatedAt[name] = serverNow;
    vault[name] = value;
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
    if (vault.remove(name) == null) {
      throw ApiException.fromStatusCode(statusCode: 404);
    }
    grants.remove(name);
    updatedAt.remove(name);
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
    final List<ThirdPartyConnection> list = await store.listConnections();
    final ThirdPartyConnection yt =
        list.firstWhere((ThirdPartyConnection c) => c.def.id == 'youtube');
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
    // 新进程/退避过后恢复: 同一本机存储, 新同步实例首推。
    await _store(secrets2, api2).listConnections();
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
    expect(
      api.vault.containsKey('connector-tombstone.github.a1'),
      isFalse,
    );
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
          },
          <String, Object?>{
            'qid': 'q2',
            'connectorId': 'github',
            'accountId': 'a2',
            'stableId': 'gh-99',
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
      },
      <String, Object?>{
        'qid': 'q2',
        'connectorId': 'github',
        'accountId': 'a2',
        'stableId': 'gh-99',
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
      expect(
          api.vault.containsKey('connector-tombstone.github.a1'), isFalse,
          reason: 'wildcard=$wildcard tombstone cleared by repush gate');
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
      },
    ]);
    api.onPut = (String name) {
      if (name == 'connector-tombstone.github.a1') {
        api.onPut = null;
        _seedLocal(secrets, key: 'tok-back', stableId: 'gh-42');
        secrets.nullAfterReads[
            'third_party_connector.github.account.a1.key'] = 1;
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
    // dead 面: 只有墓碑, 意图自由补推恢复并清墓碑。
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
      },
    ]);
    await _github(_store(secrets3, api3));
    expect(api3.vault['connector.github.a1'], contains('tok-back'),
        reason: 'dead tombstone free repush restores');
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
    // 变体 b: 保存落在刷队列 remove 之后、裁决之前 (意图
    // 不在 pending 快照), 判死前重读队列核到意图不误杀。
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
      },
    ]);
    int lists = 0;
    api2.onList = () {
      lists++;
      if (lists == 2) {
        // 刷后快照重读时保存落地: 本机条目 + push 失败
        // 登记的意图 (pending 快照仍是刷尾空队列)。
        _seedLocal(secrets2, key: 'tok-back', stableId: 'gh-42');
        secrets2.data['third_party_connector.pending_cloud_deletes'] =
            jsonEncode(<Map<String, Object?>>[
          <String, Object?>{
            'qid': 'q2',
            'kind': 'repush',
            'connectorId': 'github',
            'accountId': 'a1',
            'stableId': 'gh-42',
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
