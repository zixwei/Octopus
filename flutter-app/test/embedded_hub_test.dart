import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/account_profile.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/embedded_hub.dart';

const String _key = 'k-0123456789abcdefghijklmnopqrstuvwxyzABCDEF';

/// 测试用布局: 用 POSIX 路径, 并假定载荷存在 (CI 的 analyze-test 跑在 Linux)。
class _TestPaths extends EmbeddedHubPaths {
  _TestPaths(String dir) : super(hubDir: dir, dataDir: dir);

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

/// 假子进程: stdin 关闭 = 优雅退出 (退出码 0), 与 embedded_hub.py 一致。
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

/// 假 Hub: /health 无鉴权, /agents 只认 [key]。
Future<HttpServer> _fakeHub({String key = _key}) async {
  final HttpServer server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
  server.listen((HttpRequest req) async {
    req.response.headers.contentType = ContentType.json;
    if (req.uri.path == '/health') {
      req.response.write(jsonEncode(<String, String>{'status': 'ok'}));
    } else if (req.uri.path == '/agents' && req.headers.value('X-API-Key') == key) {
      req.response.write('[]');
    } else {
      req.response.statusCode = HttpStatus.unauthorized;
      req.response.write('{}');
    }
    await req.response.close();
  });
  return server;
}

void _writeHubFiles(String dir, {required int port, required String instance}) {
  File('$dir/hub-keys.env').writeAsStringSync(
      "export FLEET_API_KEY=$_key\nexport AI_FLEET_TENANT_API_KEYS='{\"sha256:x\": \"demo-tenant\"}'\n");
  File('$dir/hub.json').writeAsStringSync(
      jsonEncode(<String, Object>{'pid': 1, 'port': port, 'instance': instance}));
}

String _arg(List<String> args, String name) => args[args.indexOf(name) + 1];

Future<void> _until(bool Function() done) async {
  final DateTime end = DateTime.now().add(const Duration(seconds: 10));
  while (!done()) {
    if (DateTime.now().isAfter(end)) fail('condition not reached');
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
}

void main() {
  group('pure helpers', () {
    test('parseExportLines reads gen_keys.export_lines output', () {
      final Map<String, String> v = parseExportLines(
          "export FLEET_API_KEY=abc-DEF_123\n"
          "export AI_FLEET_TENANT_API_KEYS='{\"sha256:aa\": \"demo-tenant\"}'\n"
          "# comment\nexport BROKEN='x\n");
      expect(v['FLEET_API_KEY'], 'abc-DEF_123');
      expect(v['AI_FLEET_TENANT_API_KEYS'], '{"sha256:aa": "demo-tenant"}');
      expect(v.containsKey('BROKEN'), isFalse);
    });

    test('decideInitialHubMode keeps self-hosted remote users on remote', () {
      // 默认云端: fresh 无证据走远程, 不启内置 Hub。
      expect(decideInitialHubMode(), HubMode.remote);
      expect(decideInitialHubMode(savedTenantKey: 'k', savedHubUrl: 'http://127.0.0.1:8000'),
          HubMode.embedded);
      expect(decideInitialHubMode(savedTenantKey: 'k', savedHubUrl: 'http://localhost:9000'),
          HubMode.embedded);
      expect(decideInitialHubMode(savedTenantKey: 'k', savedHubUrl: 'https://hub.example.com'),
          HubMode.remote);
      expect(decideInitialHubMode(savedHubUrl: 'https://hub.example.com'), HubMode.remote); // url alone = remote evidence, key lost -> recovery not embedded
      // 公开版关停内置 Hub: legacy loopback 也转远程。
      expect(
          decideInitialHubMode(
              savedTenantKey: 'k',
              savedHubUrl: 'http://127.0.0.1:8000',
              embeddedDisabled: true),
          HubMode.remote);
      expect(decideInitialHubMode(savedHubUrl: 'http://127.0.0.1:8000'),
          HubMode.remote); // loopback url alone is not local evidence
    });

    test('HubRuntimeState.tryParse rejects malformed state', () {
      expect(HubRuntimeState.tryParse('{"pid": 7, "port": 8001, "instance": "a"}')!.port, 8001);
      expect(HubRuntimeState.tryParse('{"pid": 7, "port": 0}'), isNull);
      expect(HubRuntimeState.tryParse('not json'), isNull);
      expect(HubRuntimeState.tryParse('[]'), isNull);
    });

    test('credentials never print the key', () {
      const EmbeddedHubCredentials c = EmbeddedHubCredentials(
          hubUrl: 'http://127.0.0.1:1', tenantKey: _key, tenantId: 'demo-tenant');
      expect(c.toString(), isNot(contains(_key)));
    });
  });

  group('EmbeddedHubController', () {
    late Directory dir;
    late HttpServer hub;
    late List<_FakeProcess> spawned;
    late List<List<String>> argv;

    EmbeddedHubController controller({
      int exitImmediately = 0,
      Duration startTimeout = const Duration(seconds: 5),
      bool writeFiles = true,
      bool embeddedDisabled = false,
    }) {
      final EmbeddedHubController c = EmbeddedHubController(
        embeddedDisabled: embeddedDisabled,
        resolvePaths: () => _TestPaths(dir.path),
        starter: (String exe, List<String> args, {String? workingDirectory}) async {
          final _FakeProcess p = _FakeProcess();
          spawned.add(p);
          argv.add(args);
          if (exitImmediately != 0) {
            scheduleMicrotask(() => p.exitWith(exitImmediately));
          } else if (writeFiles) {
            _writeHubFiles(dir.path, port: hub.port, instance: _arg(args, '--instance'));
          }
          return p;
        },
        startTimeout: startTimeout,
        pollInterval: const Duration(milliseconds: 10),
        stopTimeout: const Duration(seconds: 2),
        alreadyRunningWait: const Duration(milliseconds: 300),
        adoptedHealthInterval: const Duration(milliseconds: 20),
      );
      // 收尾: 停掉健康监控和假进程, 不让上个用例的异步工作串到下个用例。
      addTearDown(c.stop);
      return c;
    }

    setUp(() async {
      dir = Directory.systemTemp.createTempSync('octopus-hub-test');
      hub = await _fakeHub();
      spawned = <_FakeProcess>[];
      argv = <List<String>>[];
    });

    tearDown(() async {
      await hub.close(force: true);
      dir.deleteSync(recursive: true);
    });

    test('start is idempotent and becomes ready after the key check', () async {
      final EmbeddedHubController c = controller();
      await Future.wait(<Future<void>>[c.start(), c.start()]);
      await c.start();
      expect(spawned, hasLength(1));
      expect(c.phase, EmbeddedHubPhase.ready);
      expect(c.credentials!.hubUrl, 'http://127.0.0.1:${hub.port}');
      expect(c.credentials!.tenantId, 'demo-tenant');
      expect(argv.single, containsAll(<String>['--stop-on-stdin-eof', '--parent-pid', '--data-dir']));

      final AuthStore auth = AuthStore(embeddedHub: c);
      expect(await auth.readHubUrl(), 'http://127.0.0.1:${hub.port}');
      expect(await auth.readTenantKey(), _key);
      expect(await auth.readTenantId(), 'demo-tenant');
    });

    test('a crash restarts once with a notice, a second crash fails', () async {
      final EmbeddedHubController c = controller();
      await c.start();
      spawned.last.exitWith(1);
      await _until(() => spawned.length == 2 && c.phase == EmbeddedHubPhase.ready);
      expect(c.takeNotice(), '本地 Hub 已自动重启');
      spawned.last.exitWith(1);
      await _until(() => c.phase == EmbeddedHubPhase.failed);
      expect(spawned, hasLength(2));
      expect(c.error, contains('再次意外退出'));
    });

    test('stop closes stdin and does not count as a crash', () async {
      final EmbeddedHubController c = controller();
      await c.start();
      await c.stop();
      expect(await spawned.single.exitCode, 0);
      expect(c.phase, EmbeddedHubPhase.stopped);
      expect(c.credentials, isNull);
      expect(spawned, hasLength(1));
    });

    test('a Hub already running on the data dir is adopted, not duplicated', () async {
      _writeHubFiles(dir.path, port: hub.port, instance: 'started-earlier');
      final EmbeddedHubController c = controller(exitImmediately: kHubExitAlreadyRunning);
      await c.start();
      expect(c.phase, EmbeddedHubPhase.ready);
      expect(c.credentials!.hubUrl, 'http://127.0.0.1:${hub.port}');
      expect(spawned, hasLength(1));
    });

    test('a Hub that rejects our key never counts as ready', () async {
      await hub.close(force: true);
      hub = await _fakeHub(key: 'some-other-key-0000000000000000');
      final EmbeddedHubController c = controller(startTimeout: const Duration(milliseconds: 400));
      await c.start();
      expect(c.phase, EmbeddedHubPhase.failed);
      expect(c.error, contains('超时'));
      expect(await spawned.single.exitCode, -1); // killed
    });

    // #409 变体矩阵: 门在根层, 所有启动入口同一道门。
    test('disabled gate: start and restart never spawn', () async {
      final EmbeddedHubController c = controller(embeddedDisabled: true);
      await c.start();
      await c.restart();
      expect(spawned, isEmpty);
      expect(c.credentials, isNull);
      expect(c.error, isNull);
    });

    test('disabled gate: profile switch after ready never respawns', () async {
      final EmbeddedHubController c = controller();
      await c.start();
      expect(c.phase, EmbeddedHubPhase.ready);
      expect(spawned, hasLength(1));
      // 模拟公开版 define 开: 切账号走 _switchProfileOnce
      // 直调 _startOnce, 根层门必须拦住第二次 spawn。
      c.embeddedDisabled = true;
      await c.switchProfile(AccountProfileId.local);
      expect(spawned, hasLength(1));
      expect(c.profile, AccountProfileId.local);
      expect(c.phase, EmbeddedHubPhase.stopped);
      expect(c.credentials, isNull);
      expect(c.isSwitchingProfile, isFalse);
    });

    test('disabled gate: switch from idle never spawns', () async {
      final EmbeddedHubController c = controller(embeddedDisabled: true);
      await c.switchProfile(AccountProfileId.local);
      expect(spawned, isEmpty);
      expect(c.profile, AccountProfileId.local);
      expect(c.credentials, isNull);
    });

    test('a launcher failure is reported with the log location', () async {
      final EmbeddedHubController c = controller(exitImmediately: 3);
      await c.start();
      expect(c.phase, EmbeddedHubPhase.failed);
      expect(c.error, contains('退出码 3'));
      expect(c.error, contains('hub.log'));
    });
  });

  test('embedded mode never falls back to stored remote credentials', () async {
    // Hub 还没就绪时: 不读安全存储 (测试里也没有插件), 不会把请求发往旧的远程地址。
    final AuthStore auth = AuthStore(embeddedHub: EmbeddedHubController());
    expect(await auth.readTenantKey(), isNull);
    expect(await auth.readTenantId(), isNull);
    // F1 fail-closed: 未就绪/档案不一致时地址为空, 不回落默认
    // 8000 (那里可能正跑着上一个账号的 Hub)。
    expect(await auth.readHubUrl(), '');
    expect(await auth.hasCredentials(), isFalse);
  });
}
