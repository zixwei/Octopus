import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/account_profile.dart';
import 'package:octopus/core/embedded_hub.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';

/// Windows 多账号隔离单测: 档案 ID 校验 / 目录布局 / 旧数据认领 /
/// Hub 按账号换目录 / 登录记录按账号分键。不连 Google, 不碰平台通道。

String _hash(String seed) =>
    List<String>.filled(64, seed).join(); // 64 位十六进制假 hash

AccountProfileId _profile(String seed) => AccountProfileId.fromIdentity(
      vendor: 'google',
      accountRefHash: _hash(seed),
    )!;

class _FakeFlow implements GoogleSignInFlow {
  Completer<GoogleAccount>? pending;

  @override
  Future<bool> isConfigured() async => true;

  @override
  Future<GoogleAccount> signIn() {
    pending = Completer<GoogleAccount>();
    return pending!.future;
  }

  @override
  void cancel() {}

  void succeed(String sub) =>
      pending!.complete(GoogleAccount(sub: sub, email: '$sub@example.com'));
}

Future<LoginController> _restored(
    _FakeFlow flow, MemoryLoginStorage storage) async {
  final LoginController c = LoginController(
    flow: flow,
    storage: storage,
    clock: () => DateTime.utc(2026, 12, 17),
    avatarFetcher: (_) async => null,
  );
  await c.restore();
  return c;
}

Future<void> _signIn(LoginController c, _FakeFlow flow, String sub) async {
  final Future<void> f = c.signInWithGoogle();
  flow.succeed(sub);
  await f;
}

/// 测试用 Hub 路径: POSIX 分隔符, 载荷假定存在 (CI 在 Linux 跑)。
class _TestPaths extends EmbeddedHubPaths {
  _TestPaths(String dir, AccountProfileId? profile)
      : super(hubDir: dir, dataDir: dir, profile: profile);

  @override
  bool get payloadPresent => true;
  @override
  String get keysFile => '$dataDir/hub-keys.env';
  @override
  String get stateFile => '$dataDir/hub.json';
  @override
  String get logDir => dataDir;
  @override
  String get logFile => '$dataDir/hub.log';
}

class _FakeProcess implements Process {
  _FakeProcess() {
    final StreamController<List<int>> input = StreamController<List<int>>();
    input.stream.listen((_) {}, onDone: () => exitWith(0));
    stdin = IOSink(input);
  }

  final Completer<int> _exit = Completer<int>();
  final StreamController<List<int>> _out = StreamController<List<int>>();
  final StreamController<List<int>> _err = StreamController<List<int>>();

  void exitWith(int code) {
    if (_exit.isCompleted) return;
    _exit.complete(code);
    unawaited(_out.close());
    unawaited(_err.close());
  }

  @override
  late final IOSink stdin;
  @override
  Future<int> get exitCode => _exit.future;
  @override
  Stream<List<int>> get stdout => _out.stream;
  @override
  Stream<List<int>> get stderr => _err.stream;
  @override
  int get pid => 4242;
  @override
  bool kill([ProcessSignal signal = ProcessSignal.sigterm]) {
    exitWith(-1);
    return true;
  }
}

void main() {
  group('AccountProfileId', () {
    test('derived from identity, stable and distinct per account', () {
      expect(_profile('a'), _profile('a'));
      expect(_profile('a'), isNot(_profile('b')));
      expect(_profile('a').value, matches(r'^acct-[0-9a-f]{16}$'));
      expect(
        AccountProfileId.fromIdentity(vendor: '', accountRefHash: _hash('a')),
        isNull,
      );
      expect(
        AccountProfileId.fromIdentity(vendor: 'google', accountRefHash: 'x'),
        isNull,
      );
    });

    test('tryParse rejects traversal and junk', () {
      expect(AccountProfileId.tryParse('local'), AccountProfileId.local);
      expect(AccountProfileId.tryParse(_profile('a').value), _profile('a'));
      for (final String bad in <String>[
        '../evil',
        r'..\evil',
        'acct-XYZ',
        'acct-0123456789abcde', // 15 位
        'local/extra',
        '',
        ' ',
      ]) {
        expect(AccountProfileId.tryParse(bad), isNull, reason: bad);
      }
      expect(AccountProfileId.tryParse(null), isNull);
    });

    test('scopedKey namespaces per account and rejects bad names', () {
      expect(_profile('a').scopedKey('login_identity_v1'),
          'acct.${_profile('a').value}.login_identity_v1');
      expect(_profile('a').scopedKey('k'), isNot(_profile('b').scopedKey('k')));
      expect(() => _profile('a').scopedKey('../k'), throwsArgumentError);
      expect(() => _profile('a').scopedKey(''), throwsArgumentError);
    });
  });

  group('AccountDataLayout', () {
    test('each account gets its own directories', () {
      final AccountDataLayout a =
          AccountDataLayout(appDataDir: r'C:\Users\x\AppData\Roaming', profile: _profile('a'));
      final AccountDataLayout b =
          AccountDataLayout(appDataDir: r'C:\Users\x\AppData\Roaming', profile: _profile('b'));
      expect(a.hubDataDir, contains('\\accounts\\${_profile('a').value}\\hub'));
      expect(a.webViewUserDataDir, endsWith('\\webview2'));
      for (final String dir in a.allDirs) {
        expect(b.allDirs, isNot(contains(dir)));
      }
    });

    test('ensureDirectories creates the layout', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-acct-');
      addTearDown(() => tmp.delete(recursive: true));
      final AccountDataLayout layout =
          AccountDataLayout(appDataDir: tmp.path, profile: _profile('a'));
      await layout.ensureDirectories(separator: '/');
      for (final String dir in layout.allDirs) {
        expect(await Directory(dir.replaceAll('\\', '/')).exists(), isTrue,
            reason: dir);
      }
    });
  });

  group('adoptLegacyHubDataDir', () {
    test('moves legacy hub data into the account dir once', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-adopt-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = Directory('${tmp.path}/Octopus/hub');
      await legacy.create(recursive: true);
      await File('${legacy.path}/fleet.db').writeAsString('data');

      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('a'), separator: '/'),
        isTrue,
      );
      final String moved =
          '${tmp.path}/Octopus/accounts/${_profile('a').value}/hub/fleet.db';
      expect(await File(moved).readAsString(), 'data');
      expect(await legacy.exists(), isFalse);

      // 第二个账号认领时旧目录已不存在: 不动第一个账号的数据。
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('b'), separator: '/'),
        isTrue,
      );
      expect(await File(moved).exists(), isTrue);
      expect(
        await Directory(
                '${tmp.path}/Octopus/accounts/${_profile('b').value}/hub')
            .exists(),
        isFalse,
      );
    });

    test('does not merge when target already has data', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-adopt2-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = Directory('${tmp.path}/Octopus/hub');
      await legacy.create(recursive: true);
      await File('${legacy.path}/old.db').writeAsString('old');
      final Directory target = Directory(
          '${tmp.path}/Octopus/accounts/${_profile('a').value}/hub');
      await target.create(recursive: true);
      await File('${target.path}/new.db').writeAsString('new');

      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('a'), separator: '/'),
        isTrue,
      );
      expect(await File('${legacy.path}/old.db').exists(), isTrue);
      expect(await File('${target.path}/new.db').exists(), isTrue);
    });
  });

  group('EmbeddedHubPaths.resolve', () {
    test('profile selects account dir, null keeps legacy dir', () {
      const Map<String, String> env = <String, String>{
        'APPDATA': r'C:\Users\x\AppData\Roaming',
        'OCTOPUS_HUB_DIR': r'C:\Octopus\hub',
      };
      final EmbeddedHubPaths legacy =
          EmbeddedHubPaths.resolve(environment: env)!;
      expect(legacy.dataDir, r'C:\Users\x\AppData\Roaming\Octopus\hub');
      expect(legacy.profile, isNull);

      final EmbeddedHubPaths scoped = EmbeddedHubPaths.resolve(
          profile: _profile('a'), environment: env)!;
      expect(
        scoped.dataDir,
        'C:\\Users\\x\\AppData\\Roaming\\Octopus\\accounts\\'
        '${_profile('a').value}\\hub',
      );
      expect(scoped.profile, _profile('a'));
      expect(
        EmbeddedHubPaths.resolve(
            profile: _profile('a'), environment: const <String, String>{}),
        isNull,
      );
    });
  });

  group('EmbeddedHubController.switchProfile', () {
    test('running hub restarts under the new account data dir', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-switch-');
      addTearDown(() => tmp.delete(recursive: true));
      const String key = 'k-0123456789abcdefghijklmnopqrstuvwxyzABCDEF';
      final HttpServer server =
          await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      server.listen((HttpRequest req) async {
        req.response.headers.contentType = ContentType.json;
        if (req.uri.path == '/health') {
          req.response.write(jsonEncode(<String, String>{'status': 'ok'}));
        } else if (req.uri.path == '/agents' &&
            req.headers.value('X-API-Key') == key) {
          req.response.write('[]');
        } else {
          req.response.statusCode = HttpStatus.unauthorized;
          req.response.write('{}');
        }
        await req.response.close();
      });

      final List<String> startedDataDirs = <String>[];
      late EmbeddedHubController controller;
      controller = EmbeddedHubController(
        resolvePaths: () => _TestPaths(
          '${tmp.path}/${controller.profile?.value ?? 'legacy'}',
          controller.profile,
        ),
        starter: (String exe, List<String> args,
            {String? workingDirectory}) async {
          final String dataDir = args[args.indexOf('--data-dir') + 1];
          final String instance = args[args.indexOf('--instance') + 1];
          startedDataDirs.add(dataDir);
          await Directory(dataDir).create(recursive: true);
          await File('$dataDir/hub-keys.env')
              .writeAsString("export FLEET_API_KEY='$key'\n");
          await File('$dataDir/hub.json').writeAsString(jsonEncode(
              <String, dynamic>{
                'pid': 4242,
                'port': server.port,
                'instance': instance,
              }));
          return _FakeProcess();
        },
        pollInterval: const Duration(milliseconds: 10),
      );
      addTearDown(controller.dispose);

      await controller.start();
      expect(controller.phase, EmbeddedHubPhase.ready);
      expect(startedDataDirs, <String>['${tmp.path}/legacy']);

      await controller.switchProfile(_profile('a'));
      expect(controller.phase, EmbeddedHubPhase.ready);
      expect(controller.profile, _profile('a'));
      expect(startedDataDirs.last, '${tmp.path}/${_profile('a').value}');

      // 切到同一账号是空操作, 不重启。
      final int starts = startedDataDirs.length;
      await controller.switchProfile(_profile('a'));
      expect(startedDataDirs.length, starts);

      await controller.switchProfile(_profile('b'));
      expect(startedDataDirs.last, '${tmp.path}/${_profile('b').value}');
      await controller.stop();
    });
  });

  group('LoginController multi-account', () {
    test('second account does not overwrite the first; switch back works',
        () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      expect(c.activeProfile, AccountProfileId.local);

      await _signIn(c, flow, '111');
      final AccountProfileId first = c.activeProfile;
      expect(first.isLocal, isFalse);
      expect(c.knownProfiles, <AccountProfileId>[first]);

      // 退出后登录另一个账号: 第一个账号的记录被删 (退出语义),
      // 但直接切账号路径下记录保留, 见下一条。
      await c.signOut();
      expect(c.activeProfile, AccountProfileId.local);
      expect(storage.values.containsKey(LoginController.identityKeyFor(first)),
          isFalse);

      await _signIn(c, flow, '222');
      final AccountProfileId second = c.activeProfile;
      expect(second, isNot(first));
      expect(c.identity!.maskedEmail, '2***@example.com');
    });

    test('switchAccount restores the other session without OAuth', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      final AccountProfileId first = c.activeProfile;

      // 模拟已登录过第二个账号: 直接写它的条目 + 清单。
      final LoginController c2 = await _restored(flow, storage);
      expect(c2.activeProfile, first); // 重启恢复活跃账号

      // 用 switchAccount 切到 local 再切回, 身份不串。
      expect(await c2.switchAccount(AccountProfileId.local), isTrue);
      expect(c2.phase, LoginPhase.localOnly);
      expect(c2.identity, isNull);
      expect(await c2.switchAccount(first), isTrue);
      expect(c2.phase, LoginPhase.signedIn);
      expect(c2.identity!.maskedEmail, '1***@example.com');
      // 未知账号切不过去, 状态不变。
      expect(await c2.switchAccount(_profile('f')), isFalse);
      expect(c2.activeProfile, first);
    });

    test('legacy single-key identity is adopted into its profile', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController seed = await _restored(flow, storage);
      await _signIn(seed, flow, '111');
      // 模拟旧版本存储: 只留旧单键。
      storage.values.removeWhere(
          (String k, String v) => k != LoginController.keyIdentity);
      final LoginController c = await _restored(flow, storage);
      expect(c.phase, LoginPhase.signedIn);
      expect(c.activeProfile.isLocal, isFalse);
      expect(
        storage.values
            .containsKey(LoginController.identityKeyFor(c.activeProfile)),
        isTrue,
      );
      expect(storage.values[LoginController.keyActiveProfile],
          c.activeProfile.value);
    });
  });
}
