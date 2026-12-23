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

  test('fresh install resolves remote cloud confidently', () async {
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isFalse);
    expect(r.confident, isTrue);
  });

  test('explicit embedded stays embedded', () async {
    await newStore().setHubMode(HubMode.embedded);
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
  });

  // B-1: explicit switch to embedded must be reachable even with
  // residual remote url/key/tenant still in storage.
  test('save remote then setHubMode embedded resolves embedded twice',
      () async {
    final AuthStore s = newStore();
    await saveRemote(s);
    await s.setHubMode(HubMode.embedded);
    for (int i = 0; i < 2; i++) {
      final HubModeResolution r = await newStore().resolveHubMode();
      expect(r.mode, HubMode.embedded);
      expect(r.configLost, isFalse);
      expect(r.confident, isTrue);
    }
    final String raw = await File(mirror).readAsString();
    expect(raw, isNot(contains('hub.example.com')));
    expect(raw, isNot(contains('demo-tenant')));
  });

  test('embedded snapshot wins when mode key lost, residuals remain',
      () async {
    final AuthStore s = newStore();
    await saveRemote(s);
    await s.setHubMode(HubMode.embedded);
    store.remove('hub_mode');
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
  });

  test('embedded mirror wins when storage throws', () async {
    final AuthStore s = newStore();
    await saveRemote(s);
    await s.setHubMode(HubMode.embedded);
    throwOnRead = true;
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
    expect(r.confident, isFalse);
  });

  // B-2: lone residual key/tenant is remote evidence.
  test('key only residual stays remote configLost not confident',
      () async {
    store['tenant_key'] = 'secret-key-123';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.confident, isFalse);
  });

  test('tenant only residual stays remote configLost', () async {
    store['tenant_id'] = 'demo-tenant';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.confident, isFalse);
  });

  test('corrupt mode + key only stays remote', () async {
    store['hub_mode'] = 'garbage';
    store['tenant_key'] = 'secret-key-123';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
  });

  test('corrupt mode + tenant only stays remote', () async {
    store['hub_mode'] = 'garbage';
    store['tenant_id'] = 'demo-tenant';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
  });

  test('empty key/tenant residuals are not evidence', () async {
    store['tenant_key'] = '  ';
    store['tenant_id'] = '';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.remote); // fresh defaults to cloud
    expect(r.configLost, isFalse);
    expect(r.confident, isTrue);
  });

  test('legacy loopback key+url stays embedded', () async {
    store['tenant_key'] = 'local-key';
    store['hub_url'] = 'http://127.0.0.1:8000';
    final HubModeResolution r = await newStore().resolveHubMode();
    expect(r.mode, HubMode.embedded);
    expect(r.configLost, isFalse);
    expect(r.confident, isTrue);
  });

  test('kill switch: explicit embedded resolves remote recovery',
      () async {
    await newStore().setHubMode(HubMode.embedded);
    final HubModeResolution r =
        await AuthStore(mirrorFilePath: mirror, embeddedDisabled: true)
            .resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.confident, isFalse);
  });

  test('kill switch: legacy loopback resolves remote recovery',
      () async {
    store['tenant_key'] = 'local-key';
    store['hub_url'] = 'http://localhost:8000';
    final HubModeResolution r =
        await AuthStore(mirrorFilePath: mirror, embeddedDisabled: true)
            .resolveHubMode();
    expect(r.mode, HubMode.remote);
    expect(r.configLost, isTrue);
    expect(r.confident, isFalse);
  });
}
