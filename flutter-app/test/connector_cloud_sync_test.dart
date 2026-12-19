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

class _FakeApi extends ApiClient {
  _FakeApi() : super(authStore: AuthStore());
  final Map<String, String> vault = <String, String>{};
  @override
  Future<List<SecretEntry>> listSecrets() async =>
      vault.keys.map((String n) => SecretEntry(name: n)).toList();
  @override
  Future<SecretEntry> putSecret({
    required String name,
    required String value,
    List<String>? agentIds,
    bool keepSensitiveFields = false,
    int? validityDays,
    bool validityTouched = false,
  }) async {
    vault[name] = value;
    return SecretEntry(name: name);
  }

  @override
  Future<void> deleteSecret(String name) async => vault.remove(name);
}

void main() {
  test('secret name round trip', () {
    expect(ConnectorCloudSync.secretName('github', 'a1'),
        'connector.github.a1');
    final parsed = ConnectorCloudSync.parseSecretName('connector.github.a1');
    expect(parsed?.connectorId, 'github');
    expect(parsed?.accountId, 'a1');
    expect(ConnectorCloudSync.parseSecretName('other.github.a1'), isNull);
  });

  test('cloud-only account restores connected after hub switch', () async {
    final _FakeApi api = _FakeApi();
    api.vault['connector.github.a1'] = '{"key":"x"}';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: _MemorySecretStore(),
      cloudSync: ConnectorCloudSync(api),
    );
    final List<ThirdPartyConnection> list = await store.listConnections();
    final ThirdPartyConnection github =
        list.firstWhere((ThirdPartyConnection c) => c.def.id == 'github');
    expect(github.connected, isTrue);
    expect(github.accounts.single.accountId, 'a1');
  });

  test('local account backfills to cloud, disconnect removes cloud',
      () async {
    final _FakeApi api = _FakeApi();
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.data['third_party_connector.github.accounts'] =
        '[{"id":"a1","label":"me"}]';
    secrets.data['third_party_connector.github.account.a1.key'] = 'tok';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      cloudSync: ConnectorCloudSync(api),
    );
    await store.listConnections();
    expect(api.vault.containsKey('connector.github.a1'), isTrue);
    final ThirdPartyConnectorDef def = thirdPartyDefById('github')!;
    await store.disconnect(def);
    expect(api.vault.containsKey('connector.github.a1'), isFalse);
    expect(secrets.data.isEmpty, isTrue);
  });

  test('fresh install stays disconnected', () async {
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: _MemorySecretStore(),
      cloudSync: ConnectorCloudSync(_FakeApi()),
    );
    final List<ThirdPartyConnection> list = await store.listConnections();
    expect(list.every((ThirdPartyConnection c) => !c.connected), isTrue);
  });
}
