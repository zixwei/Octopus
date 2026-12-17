import 'dart:typed_data';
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

  void succeed(String sub, {String? pictureUrl}) => pending!.complete(
      GoogleAccount(sub: sub, email: '$sub@example.com', pictureUrl: pictureUrl));
}

/// 指定键写入可被闸门挡住的存储 (R3 交错回归)。
class _GatedStorage extends MemoryLoginStorage {
  String? gatedKey;
  Completer<void>? gate;
  Completer<void>? entered;

  @override
  Future<void> write(String key, String value) async {
    if (key == gatedKey && gate != null) {
      entered?.complete();
      await gate!.future;
    }
    return super.write(key, value);
  }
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
      final AccountDataLayout a = AccountDataLayout(
          appDataDir: r'C:\Users\x\AppData\Roaming', profile: _profile('a'));
      final AccountDataLayout b = AccountDataLayout(
          appDataDir: r'C:\Users\x\AppData\Roaming', profile: _profile('b'));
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
        LegacyAdoption.ready,
      );
      final String moved =
          '${tmp.path}/Octopus/accounts/${_profile('a').value}/hub/fleet.db';
      expect(await File(moved).readAsString(), 'data');
      expect(await legacy.exists(), isFalse);

      // 第二个账号认领时旧目录已不存在: 不动第一个账号的数据。
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('b'), separator: '/'),
        LegacyAdoption.ready,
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
      final Directory target =
          Directory('${tmp.path}/Octopus/accounts/${_profile('a').value}/hub');
      await target.create(recursive: true);
      await File('${target.path}/new.db').writeAsString('new');

      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('a'), separator: '/'),
        LegacyAdoption.ready,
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

      final EmbeddedHubPaths scoped =
          EmbeddedHubPaths.resolve(profile: _profile('a'), environment: env)!;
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
          await File('$dataDir/hub.json')
              .writeAsString(jsonEncode(<String, dynamic>{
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
      // F4b: 切换完成后 isSwitchingProfile 必须清掉。
      expect(controller.isSwitchingProfile, isFalse);
      // F1: 会话期望档案还是旧的 (null) 时凭据被 gate 扣住,
      // 新账号流量拿不到这个 Hub 的地址/密钥; 期望对齐后放行。
      expect(controller.credentials, isNull);
      expect(controller.isUsableFor(_profile('b')), isFalse);
      controller.expectProfile(_profile('a'));
      expect(controller.credentials, isNull);
      expect(controller.isUsableFor(_profile('a')), isFalse);
      controller.expectProfile(_profile('b'));
      expect(controller.credentials, isNotNull);
      expect(controller.isUsableFor(_profile('b')), isTrue);
      await controller.stop();
    });

    test('queued switch still runs after a throwing switch', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-switch-err-');
      addTearDown(() => tmp.delete(recursive: true));
      bool pathsReady = false;
      late EmbeddedHubController controller;
      controller = EmbeddedHubController(
        resolvePaths: () => pathsReady
            ? _TestPaths(
                '${tmp.path}/${controller.profile?.value ?? 'legacy'}',
                controller.profile,
              )
            : null,
        starter: (String exe, List<String> args,
            {String? workingDirectory}) async {
          throw StateError('starter boom');
        },
        pollInterval: const Duration(milliseconds: 10),
      );
      addTearDown(controller.dispose);
      // 路径解析失败先把 Hub 打到 failed; 之后切账号要重试
      // 启动 (failed 不停在无限启动页), starter 抛错使该次
      // 切换失败, 排队其后的切换仍须执行。
      await controller.start();
      expect(controller.phase, EmbeddedHubPhase.failed);
      pathsReady = true;
      final Future<void> first = controller.switchProfile(_profile('a'));
      final Future<void> second = controller.switchProfile(_profile('b'));
      await expectLater(first, throwsStateError);
      await expectLater(second, throwsStateError);
      expect(controller.profile, _profile('b'));
      expect(controller.isSwitchingProfile, isFalse);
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

  group('wuse FAIL regressions F1-F4', () {
    Future<bool> tryLink(String linkPath, String target) async {
      try {
        await Link(linkPath).create(target);
        return true;
      } on FileSystemException {
        // Windows 无开发者模式时建符号链接可能被拒; 真机
        // junction 行为记 UNKNOWN, 此处跳过不假报通过。
        markTestSkipped('cannot create link on this platform');
        return false;
      }
    }

    Future<Directory> legacyWithData(Directory tmp) async {
      final Directory legacy = Directory('${tmp.path}/Octopus/hub');
      await legacy.create(recursive: true);
      await File('${legacy.path}/fleet.db').writeAsString('legacy-data');
      return legacy;
    }

    test('F2: account dir link to another account is refused', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-link1-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      final Directory aDir =
          Directory('${tmp.path}/Octopus/accounts/${_profile('a').value}/hub');
      await aDir.create(recursive: true);
      await File('${aDir.path}/fleet.db').writeAsString('a-data');
      await Directory('${tmp.path}/Octopus/accounts').create(recursive: true);
      if (!await tryLink('${tmp.path}/Octopus/accounts/${_profile('b').value}',
          '${tmp.path}/Octopus/accounts/${_profile('a').value}')) {
        return;
      }
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('b'), separator: '/'),
        LegacyAdoption.deferred,
      );
      expect(
          await File('${legacy.path}/fleet.db').readAsString(), 'legacy-data');
      expect(await File('${aDir.path}/fleet.db').readAsString(), 'a-data');
    });

    test('F2: hub link and accounts link and legacy link are refused',
        () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-link2-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      final Directory aHub =
          Directory('${tmp.path}/Octopus/accounts/${_profile('a').value}/hub');
      await aHub.create(recursive: true);
      await Directory('${tmp.path}/Octopus/accounts/${_profile('b').value}')
          .create(recursive: true);
      if (!await tryLink(
          '${tmp.path}/Octopus/accounts/${_profile('b').value}/hub',
          aHub.path)) {
        return;
      }
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp.path, profile: _profile('b'), separator: '/'),
        LegacyAdoption.deferred,
      );
      // ensureDirectories 同样拒链接, 不在链接目标里建目录。
      await expectLater(
        AccountDataLayout(appDataDir: tmp.path, profile: _profile('b'))
            .ensureDirectories(separator: '/'),
        throwsStateError,
      );
      expect(await File('${legacy.path}/fleet.db').exists(), isTrue);
    });

    test('F1: legacy owner recorded once, foreign account cannot claim',
        () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-owner-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      // 远程首启只记归属: 属主 A。
      expect(
        await recordLegacyHubOwner(
            appDataDir: tmp.path, owner: _profile('a'), separator: '/'),
        isTrue,
      );
      // 之后 B 登录并尝试认领 (legacyOwner 已变成 B 也不重归属):
      // ready 表示 B 在自己目录启动, 旧数据原样保留给 A。
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('b'),
          legacyOwner: _profile('b'),
          separator: '/',
        ),
        LegacyAdoption.ready,
      );
      expect(
          await File('${legacy.path}/fleet.db').readAsString(), 'legacy-data');
      expect(
        await Directory(
                '${tmp.path}/Octopus/accounts/${_profile('b').value}/hub')
            .exists(),
        isFalse,
      );
      // A 回来认领成功。
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('a'),
          legacyOwner: _profile('b'),
          separator: '/',
        ),
        LegacyAdoption.ready,
      );
      expect(
        await File(
                '${tmp.path}/Octopus/accounts/${_profile('a').value}/hub/fleet.db')
            .readAsString(),
        'legacy-data',
      );
    });

    test('F1: deferred adoption is not re-attributed to local (FS12)',
        () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-deferred-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      // B 目标位置被普通文件占住: 搬移失败 -> deferred, 归属记 B。
      await Directory('${tmp.path}/Octopus/accounts').create(recursive: true);
      final File blocker =
          File('${tmp.path}/Octopus/accounts/${_profile('b').value}');
      await blocker.writeAsString('blocker');
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('b'),
          legacyOwner: _profile('b'),
          separator: '/',
        ),
        LegacyAdoption.deferred,
      );
      // 退出到 local 重试: 不能把旧数据搬进 local。
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: AccountProfileId.local,
          legacyOwner: AccountProfileId.local,
          separator: '/',
        ),
        LegacyAdoption.ready, // local 在自己目录启动, 旧数据不动。
      );
      expect(
          await File('${legacy.path}/fleet.db').readAsString(), 'legacy-data');
      expect(
        await Directory('${tmp.path}/Octopus/accounts/local/hub').exists(),
        isFalse,
      );
      // 障碍清除后 B 认领成功。
      await blocker.delete();
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('b'),
          legacyOwner: AccountProfileId.local,
          separator: '/',
        ),
        LegacyAdoption.ready,
      );
      expect(
        await File(
                '${tmp.path}/Octopus/accounts/${_profile('b').value}/hub/fleet.db')
            .readAsString(),
        'legacy-data',
      );
    });

    test('F3: invalid pointer does not resurrect legacy identity', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage seedStorage = MemoryLoginStorage();
      final LoginController seed = await _restored(flow, seedStorage);
      await _signIn(seed, flow, '111');
      final String legacyRaw = seedStorage.values[LoginController.keyIdentity]!;
      for (final String bad in <String>['garbage', '../evil', '']) {
        final MemoryLoginStorage storage = MemoryLoginStorage()
          ..values[LoginController.keyIdentity] = legacyRaw
          ..values[LoginController.keyActiveProfile] = bad;
        final LoginController c = await _restored(flow, storage);
        expect(c.phase, LoginPhase.needsChoice, reason: 'pointer=$bad');
        expect(c.identity, isNull);
        expect(c.activeProfile, AccountProfileId.local);
      }
      // 指针不存在但已知清单已存在 (非真旧版本): 同样不认领。
      final MemoryLoginStorage storage = MemoryLoginStorage()
        ..values[LoginController.keyIdentity] = legacyRaw
        ..values[LoginController.keyKnownProfiles] =
            '["${seed.activeProfile.value}"]';
      final LoginController c = await _restored(flow, storage);
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.identity, isNull);
    });

    test('F4a: pointer write failure keeps previous session', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      final AccountProfileId first = c.activeProfile;
      final String legacyRaw = storage.values[LoginController.keyIdentity]!;
      final String knownRaw = storage.values[LoginController.keyKnownProfiles]!;
      // 头像 URL 为空允许重新登录; 指针写失败时保留原会话,
      // 已写的条目/清单回滚, 旧单键不被新账号改写。
      storage.failWriteKeys.add(LoginController.keyActiveProfile);
      await _signIn(c, flow, '222');
      expect(c.phase, LoginPhase.signedIn);
      expect(c.activeProfile, first);
      expect(c.identity!.maskedEmail, '1***@example.com');
      expect(storage.values[LoginController.keyActiveProfile], first.value);
      expect(storage.values[LoginController.keyIdentity], legacyRaw);
      expect(storage.values[LoginController.keyKnownProfiles], knownRaw);
      storage.failWriteKeys.clear();
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.activeProfile, first);
      expect(restarted.legacyHubOwner, first);
    });

    test('F4a: first sign-in persist failure stays on login page', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage()
        ..failWriteKeys.add(LoginController.keyActiveProfile);
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      expect(c.phase, LoginPhase.needsChoice);
      expect(c.identity, isNull);
      expect(c.activeProfile, AccountProfileId.local);
      expect(storage.values.containsKey(LoginController.keyActiveProfile),
          isFalse);
    });

    test('R1: invalid/unreadable legacy identity defers adoption', () async {
      final _FakeFlow flow = _FakeFlow();
      for (final String bad in <String>['garbage', '', '{"vendor":"x"}']) {
        final MemoryLoginStorage storage = MemoryLoginStorage()
          ..values[LoginController.keyIdentity] = bad;
        final LoginController c = await _restored(flow, storage);
        expect(c.legacyHubOwner, isNull, reason: 'legacy=$bad');
      }
      final MemoryLoginStorage throwStorage = MemoryLoginStorage()
        ..failReadKeys.add(LoginController.keyIdentity);
      expect((await _restored(flow, throwStorage)).legacyHubOwner, isNull);
      // 真不存在才默认 local。
      expect((await _restored(flow, MemoryLoginStorage())).legacyHubOwner,
          AccountProfileId.local);
      // 属主未知: 认领推迟, 旧数据不动, 不写归属标记。
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-r1-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: AccountProfileId.local,
          legacyOwnerUnknown: true,
          separator: '/',
        ),
        LegacyAdoption.deferred,
      );
      expect(
          await File('${legacy.path}/fleet.db').readAsString(), 'legacy-data');
      expect(
          await File('${tmp.path}/Octopus/legacy-hub-owner').exists(), isFalse);
      expect(
        await recordLegacyHubOwner(
            appDataDir: tmp.path, owner: null, separator: '/'),
        isFalse,
      );
      expect(
          await File('${tmp.path}/Octopus/legacy-hub-owner').exists(), isFalse);
    });

    test('R2: sign-out record delete failure does not resurrect', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      storage.failDeleteKeys
          .add(LoginController.identityKeyFor(c.activeProfile));
      await c.signOut();
      expect(c.phase, LoginPhase.needsChoice);
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.phase, LoginPhase.needsChoice);
      expect(restarted.identity, isNull);
    });

    test('R2: sign-out commit failure keeps session', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      storage.failWriteKeys.add(LoginController.keyActiveProfile);
      await c.signOut();
      expect(c.phase, LoginPhase.signedIn);
      expect(c.identity, isNotNull);
      storage.failWriteKeys.clear();
      expect((await _restored(flow, storage)).phase, LoginPhase.signedIn);
    });

    test('R3: avatar persist interleaved with sign-out cannot resurrect',
        () async {
      final _FakeFlow flow = _FakeFlow();
      final _GatedStorage storage = _GatedStorage();
      int fetches = 0;
      final LoginController c = LoginController(
        flow: flow,
        storage: storage,
        clock: () => DateTime.utc(2026, 12, 17),
        // 登录时自动补抓先失败, 手动重试才拿到字节, 避免竞态。
        avatarFetcher: (_) async =>
            ++fetches == 1 ? null : Uint8List.fromList(<int>[137, 80, 78, 71]),
      );
      await c.restore();
      final Future<void> signIn = c.signInWithGoogle();
      flow.succeed('111',
          pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await signIn;
      expect(c.needsAvatarBackfill, isTrue);
      final AccountProfileId profile = c.activeProfile;
      // 头像落盘挡在已知清单写入处, 同时退出登录。
      storage.gatedKey = LoginController.keyKnownProfiles;
      storage.gate = Completer<void>();
      storage.entered = Completer<void>();
      final Future<void> retry = c.retryAvatarBackfill();
      await storage.entered!.future;
      final Future<void> out = c.signOut();
      storage.gate!.complete();
      storage.gate = null;
      await retry;
      await out;
      expect(c.phase, LoginPhase.needsChoice);
      expect(
          storage.values.containsKey(LoginController.identityKeyFor(profile)),
          isFalse);
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.phase, LoginPhase.needsChoice);
      expect(restarted.identity, isNull);
    });

    test('R3: avatar persist interleaved with switch cannot undo it',
        () async {
      final _FakeFlow flow = _FakeFlow();
      final _GatedStorage storage = _GatedStorage();
      int fetches = 0;
      final LoginController c = LoginController(
        flow: flow,
        storage: storage,
        clock: () => DateTime.utc(2026, 12, 17),
        avatarFetcher: (_) async =>
            ++fetches == 1 ? null : Uint8List.fromList(<int>[137, 80, 78, 71]),
      );
      await c.restore();
      final Future<void> signIn = c.signInWithGoogle();
      flow.succeed('111',
          pictureUrl: 'https://lh3.googleusercontent.com/a/photo=s96-c');
      await signIn;
      // 注入第二个账号的已登录记录。
      final MemoryLoginStorage seedStorage = MemoryLoginStorage();
      final LoginController seed = await _restored(flow, seedStorage);
      await _signIn(seed, flow, '222');
      final AccountProfileId second = seed.activeProfile;
      storage.values[LoginController.identityKeyFor(second)] =
          seedStorage.values[LoginController.identityKeyFor(second)]!;
      // 头像落盘挡在已知清单写入处, 同时切到第二个账号。
      storage.gatedKey = LoginController.keyKnownProfiles;
      storage.gate = Completer<void>();
      storage.entered = Completer<void>();
      final Future<void> retry = c.retryAvatarBackfill();
      await storage.entered!.future;
      final Future<bool> switched = c.switchAccount(second);
      storage.gate!.complete();
      storage.gate = null;
      await retry;
      expect(await switched, isTrue);
      expect(c.activeProfile, second);
      expect(c.identity!.maskedEmail, '2***@example.com');
      expect(storage.values[LoginController.keyActiveProfile], second.value);
      expect(
        LoginIdentity.tryParse(storage.values[LoginController.keyIdentity])!
            .maskedEmail,
        '2***@example.com',
      );
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.phase, LoginPhase.signedIn);
      expect(restarted.activeProfile, second);
    });

    test('F2: ancestor, accounts and legacy links are refused', () async {
      // Octopus 本身是链接 (祖先组件)。
      final Directory tmp1 =
          await Directory.systemTemp.createTemp('octopus-link-anc-');
      addTearDown(() => tmp1.delete(recursive: true));
      final Directory outside = Directory('${tmp1.path}/outside');
      await Directory('${outside.path}/hub').create(recursive: true);
      await File('${outside.path}/hub/fleet.db').writeAsString('outside');
      if (!await tryLink('${tmp1.path}/Octopus', outside.path)) return;
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp1.path, profile: _profile('a'), separator: '/'),
        LegacyAdoption.deferred,
      );
      expect(
          await File('${outside.path}/hub/fleet.db').readAsString(), 'outside');

      // accounts/ 是链接。
      final Directory tmp2 =
          await Directory.systemTemp.createTemp('octopus-link-accts-');
      addTearDown(() => tmp2.delete(recursive: true));
      await legacyWithData(tmp2);
      final Directory outside2 = Directory('${tmp2.path}/outside2');
      await outside2.create(recursive: true);
      if (!await tryLink('${tmp2.path}/Octopus/accounts', outside2.path)) {
        return;
      }
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp2.path, profile: _profile('a'), separator: '/'),
        LegacyAdoption.deferred,
      );
      expect(await outside2.list().isEmpty, isTrue);

      // legacy hub 本身是链接。
      final Directory tmp3 =
          await Directory.systemTemp.createTemp('octopus-link-legacy-');
      addTearDown(() => tmp3.delete(recursive: true));
      final Directory aHub =
          Directory('${tmp3.path}/Octopus/accounts/${_profile('a').value}/hub');
      await aHub.create(recursive: true);
      await File('${aHub.path}/fleet.db').writeAsString('a-data');
      if (!await tryLink('${tmp3.path}/Octopus/hub', aHub.path)) return;
      expect(
        await adoptLegacyHubDataDir(
            appDataDir: tmp3.path, profile: _profile('b'), separator: '/'),
        LegacyAdoption.deferred,
      );
      expect(await File('${aHub.path}/fleet.db').readAsString(), 'a-data');
    });

    test('F2: hub-internal file link is refused', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-link-inner-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      final Directory aHub =
          Directory('${tmp.path}/Octopus/accounts/${_profile('a').value}/hub');
      await aHub.create(recursive: true);
      await File('${aHub.path}/hub-keys.env').writeAsString('a-keys');
      if (!await tryLink(
          '${legacy.path}/hub-keys.env', '${aHub.path}/hub-keys.env')) {
        return;
      }
      expect(await hasLinkInHubInternalFiles(legacy.path), isTrue);
      expect(await hasLinkInHubInternalFiles(aHub.path), isFalse);
      // 属主认领不搬带内链接的旧目录, 原样保留。
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('a'),
          legacyOwner: _profile('a'),
          separator: '/',
        ),
        LegacyAdoption.deferred,
      );
      expect(
          await File('${legacy.path}/fleet.db').readAsString(), 'legacy-data');
      expect(await File('${aHub.path}/hub-keys.env').readAsString(), 'a-keys');
    });

    test('F4a: switchAccount partial failure keeps memory and disk aligned',
        () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      final AccountProfileId first = c.activeProfile;
      final String legacyRaw = storage.values[LoginController.keyIdentity]!;
      // 注入第二个账号的已登录记录。
      final MemoryLoginStorage seedStorage = MemoryLoginStorage();
      final LoginController seed = await _restored(flow, seedStorage);
      await _signIn(seed, flow, '222');
      final AccountProfileId second = seed.activeProfile;
      storage.values[LoginController.identityKeyFor(second)] =
          seedStorage.values[LoginController.identityKeyFor(second)]!;
      storage.values[LoginController.keyKnownProfiles] =
          '["${first.value}","${second.value}"]';
      final LoginController c2 = await _restored(flow, storage);
      expect(c2.activeProfile, first);

      // 指针写失败: 切换报失败, 内存/磁盘/旧单键都还是 first。
      storage.failWriteKeys.add(LoginController.keyActiveProfile);
      expect(await c2.switchAccount(second), isFalse);
      expect(c2.activeProfile, first);
      expect(c2.identity!.maskedEmail, '1***@example.com');
      expect(storage.values[LoginController.keyActiveProfile], first.value);
      expect(storage.values[LoginController.keyIdentity], legacyRaw);
      storage.failWriteKeys.clear();
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.activeProfile, first);

      // skipped 删除失败 (补充评论变体): 指针已提交, 切换成功,
      // 重启以指针为准进 second, 不分歧。
      storage.values[LoginController.keySkipped] = '1';
      storage.failDeleteKeys.add(LoginController.keySkipped);
      expect(await c2.switchAccount(second), isTrue);
      expect(c2.activeProfile, second);
      storage.failDeleteKeys.clear();
      final LoginController restarted2 = await _restored(flow, storage);
      expect(restarted2.phase, LoginPhase.signedIn);
      expect(restarted2.activeProfile, second);
    });

    test('F4a: known-list write failure rolls back the new record', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      final AccountProfileId first = c.activeProfile;
      final String legacyRaw = storage.values[LoginController.keyIdentity]!;
      storage.failWriteKeys.add(LoginController.keyKnownProfiles);
      await _signIn(c, flow, '222');
      expect(c.activeProfile, first);
      expect(storage.values[LoginController.keyIdentity], legacyRaw);
      expect(storage.values[LoginController.keyActiveProfile], first.value);
      // 新账号条目已回滚删除, 不留孤儿记录。
      final MemoryLoginStorage seedStorage = MemoryLoginStorage();
      final LoginController seed = await _restored(flow, seedStorage);
      await _signIn(seed, flow, '222');
      expect(
        storage.values
            .containsKey(LoginController.identityKeyFor(seed.activeProfile)),
        isFalse,
      );
    });

    test('M-nested: nested hub-internal link is refused', () async {
      final Directory tmp =
          await Directory.systemTemp.createTemp('octopus-nested-link-');
      addTearDown(() => tmp.delete(recursive: true));
      final Directory legacy = await legacyWithData(tmp);
      final Directory nested = Directory('${legacy.path}/sub/dir');
      await nested.create(recursive: true);
      final File outside = File('${tmp.path}/outside.txt');
      await outside.writeAsString('outside');
      if (!await tryLink('${nested.path}/evil', outside.path)) return;
      expect(await hasLinkInHubInternalFiles(legacy.path), isTrue);
      expect(
        await adoptLegacyHubDataDir(
          appDataDir: tmp.path,
          profile: _profile('a'),
          legacyOwner: _profile('a'),
          separator: '/',
        ),
        LegacyAdoption.deferred,
      );
      expect(
        await File('${legacy.path}/fleet.db').readAsString(),
        'legacy-data',
      );
    });

    test('F4a: legacy dual-write failure does not undo the commit', () async {
      final _FakeFlow flow = _FakeFlow();
      final MemoryLoginStorage storage = MemoryLoginStorage()
        ..failWriteKeys.add(LoginController.keyIdentity);
      final LoginController c = await _restored(flow, storage);
      await _signIn(c, flow, '111');
      expect(c.phase, LoginPhase.signedIn);
      expect(storage.values[LoginController.keyActiveProfile],
          c.activeProfile.value);
      expect(storage.values.containsKey(LoginController.keyIdentity), isFalse);
      storage.failWriteKeys.clear();
      final LoginController restarted = await _restored(flow, storage);
      expect(restarted.phase, LoginPhase.signedIn);
      expect(restarted.activeProfile, c.activeProfile);
    });
  });
}
