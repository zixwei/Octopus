import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/embedded_hub.dart';

/// Regression: after an app update the user landed on an empty
/// embedded Hub (no agents, task board 0) because unreadable /
/// incomplete secure config silently fell back to embedded and the
/// guess was persisted over the remote evidence.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const MethodChannel channel =
      MethodChannel('plugins.it_nomads.com/flutter_secure_storage');
  final Map<String, String> store = <String, String>{};
  bool throwOnRead = false;
  late Directory tmp;
  late String mirror;

  setUp(() async {
    store.clear();
    throwOnRead = false;
    tmp = await Directory.systemTemp.createTemp('hub_persist_');
    mirror = '${tmp.path}/hub-connection.json';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (MethodCall call) async {
      final Map<dynamic, dynamic> args =
          (call.arguments as Map?) ?? <dynamic, dynamic>{};
      switch (call.method) {
        case 'read':
          if (throwOnRead) throw PlatformException(code: 'unavailable');
          return store[args['key']];
        case 'write':
          store[args['key'] as String] = args['value'] as String;
          return null;
        case 'delete':
          store.remove(args['key']);
          return null;
        case 'readAll':
          return store;
        case 'deleteAll':
          store.clear();
          return null;
      }
      return null;
    });
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
    await tmp.delete(recursive: true);
  });

  AuthStore newStore() => AuthStore(mirrorFilePath: mirror);

  Future<void> saveRemote(AuthStore s) async {
    await s.saveCredentials(
        tenantKey: 'secret-key-123',
        hubUrl: 'https://hub.example.com',
        tenantId: 'demo-tenant');
    await s.setHubMode(HubMode.remote);
  }

  test('snapshot mirror contains no secret', () async {
    await saveRemote(newStore());
    final String raw = await File(mirror).readAsString();
    expect(raw, contains('hub.example.com'));
    expect(raw, isNot(contains('secret-key-123')));
  });

  test('simulated update: secure storage wiped, mirror keeps remote',
      () async {
    await saveRemote(newStore());
    store.clear(); // update lost secure storage
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.confident, isFalse);
    expect(r.snapshot?.hubUrl, 'https://hub.example.com');
  });

  test('one-click restore rewrites mode/url, key missing reported',
      () async {
    await saveRemote(newStore());
    store.clear();
    final AuthStore s = newStore();
    expect(await s.restoreFromSnapshot(), isFalse); // key gone
    expect(store['hub_mode'], 'remote');
    expect(store['hub_url'], 'https://hub.example.com');
    expect(store['tenant_id'], 'demo-tenant');
  });

  test('restore with key still present fully restores', () async {
    await saveRemote(newStore());
    store.remove('hub_mode');
    store.remove('hub_url');
    final AuthStore s = newStore();
    expect(await s.restoreFromSnapshot(), isTrue);
    final HubModeResolution r = await s.resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isFalse);
  });

  test('secure storage throws: remote evidence wins, no embedded',
      () async {
    await saveRemote(newStore());
    throwOnRead = true;
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.storageError, isTrue);
  });

  test('corrupt mode + remote url alone stays remote', () async {
    store['hub_mode'] = 'garbage';
    store['hub_url'] = 'https://hub.example.com';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
  });

  test('fresh install resolves embedded confidently', () async {
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
    expect(r.confident, isTrue);
  });

  test('explicit embedded stays embedded', () async {
    await newStore().setHubMode(HubMode.embedded);
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
  });
}
