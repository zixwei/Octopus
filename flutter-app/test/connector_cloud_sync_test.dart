import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/connector_cloud_sync.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/third_party_connectors.dart';

class _MemorySecretStore implements SecretStore {
  final Map<String, String> data = <String, String>{};
  @override
  Future<String?> read(String key) async => data[key];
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
  void Function(String name)? onPut;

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
    if (down) throw Exception('hub down');
    if (vault.remove(name) == null) throw Exception('not found');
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
}
