import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:octopus/core/tunnel.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeProcess implements Process {
  final StreamController<List<int>> out = StreamController<List<int>>();
  final StreamController<List<int>> err = StreamController<List<int>>();
  final Completer<int> _exit = Completer<int>();
  bool killed = false;

  @override
  Stream<List<int>> get stdout => out.stream;
  @override
  Stream<List<int>> get stderr => err.stream;
  @override
  IOSink get stdin => throw UnimplementedError();
  @override
  int get pid => 4242;
  @override
  Future<int> get exitCode => _exit.future;
  @override
  bool kill([ProcessSignal signal = ProcessSignal.sigterm]) {
    killed = true;
    if (!_exit.isCompleted) _exit.complete(-1);
    return true;
  }
}

void main() {
  test('parseTunnelUrl 从 cloudflared 横幅解析地址', () {
    expect(
      parseTunnelUrl(
          '|  https://brave-otter-1234.trycloudflare.com  |'),
      'https://brave-otter-1234.trycloudflare.com',
    );
    expect(parseTunnelUrl('no url here'), isNull);
  });

  test('buildConnectString 可被 agent 侧解码', () {
    final String s = buildConnectString(
        'https://x.trycloudflare.com', 'code-123');
    expect(s, startsWith('octopus-connect:v1:'));
    final String payload = s.substring('octopus-connect:v1:'.length);
    final Map<String, dynamic> data = jsonDecode(
        utf8.decode(base64Url.decode(base64Url.normalize(payload))))
        as Map<String, dynamic>;
    expect(data['hub'], 'https://x.trycloudflare.com');
    expect(data['code'], 'code-123');
  });

  test('start 解析地址进入 connected, stop 杀进程', () async {
    final _FakeProcess proc = _FakeProcess();
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        expect(args, contains('http://127.0.0.1:8000'));
        return proc;
      },
      resolveExe: () => 'cloudflared.exe',
      resolvePort: () => 8000,
      providers: const <TunnelProvider>[TunnelProvider.cloudflare],
    );
    await c.start();
    expect(c.phase, TunnelPhase.starting);
    proc.err.add(utf8.encode(
        'INF | https://calm-river-99.trycloudflare.com |\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://calm-river-99.trycloudflare.com');
    await c.stop();
    expect(proc.killed, isTrue);
    expect(c.phase, TunnelPhase.off);
    expect(c.url, isNull);
  });

  test('掉线自动重连并更新地址', () async {
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolvePort: () => 8000,
      restartDelay: const Duration(milliseconds: 10),
      providers: const <TunnelProvider>[TunnelProvider.cloudflare],
    );
    await c.start();
    procs[0].err.add(utf8.encode('https://one.trycloudflare.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.url, 'https://one.trycloudflare.com');
    procs[0].kill(); // 模拟掉线退出
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(procs.length, 2);
    procs[1].err.add(utf8.encode('https://two.trycloudflare.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://two.trycloudflare.com');
    await c.stop();
  });

  test('parseTunnelUrl 解析 pinggy 与 serveo 地址', () {
    expect(
      parseTunnelUrl('https://abc-1-2-3-4.run.pinggy-free.link',
          TunnelProvider.pinggy),
      'https://abc-1-2-3-4.run.pinggy-free.link',
    );
    expect(
      parseTunnelUrl(
          'Forwarding HTTP traffic from https://deadbeef-1-2-3-4.serveousercontent.com',
          TunnelProvider.serveo),
      'https://deadbeef-1-2-3-4.serveousercontent.com',
    );
  });

  test('Cloudflare 开通被拒自动切 pinggy SSH 隧道', () async {
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final List<List<String>> calls = <List<String>>[];
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final String knownHosts = '${tmp.path}/tunnel_known_hosts';
    // 旧版 accept-new 盲信记录的条目必须被固定条目覆写清掉。
    await File(knownHosts)
        .writeAsString('[a.pinggy.io]:443 ssh-rsa ATTACKERKEY\n');
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        calls.add(<String>[exe, ...args]);
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => knownHosts,
      providers: const <TunnelProvider>[
        TunnelProvider.cloudflare,
        TunnelProvider.pinggy,
      ],
    );
    await c.start();
    expect(c.provider, TunnelProvider.cloudflare);
    procs[0].err.add(utf8.encode(
        'ERR failed to request quick Tunnel: provisioning failed\n'));
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(procs.length, 2);
    expect(c.provider, TunnelProvider.pinggy);
    expect(calls[1], contains('free@a.pinggy.io'));
    expect(calls[1], contains('443'));
    // ssh 硬化: 不读用户 config, 不提供默认公钥, 不转发 agent/X11。
    expect(calls[1].join(' '), contains('-F none'));
    expect(calls[1].join(' '), contains('BatchMode=no'));
    expect(calls[1].join(' '), contains('IdentitiesOnly=yes'));
    expect(calls[1].join(' '), contains('PubkeyAuthentication=no'));
    expect(calls[1].join(' '), contains('ForwardAgent=no'));
    expect(calls[1].join(' '), contains('ForwardX11=no'));
    expect(calls[1].join(' '), contains('0:127.0.0.1:8000'));
    // 主机钥匙固定校验: strict, 不盲信首次连接 (无 accept-new)。
    expect(calls[1].join(' '), contains('StrictHostKeyChecking=yes'));
    expect(calls[1].join(' '), isNot(contains('accept-new')));
    expect(calls[1].join(' '), contains('UserKnownHostsFile=$knownHosts'));
    expect(calls[1].join(' '),
        contains('HostKeyAlgorithms=rsa-sha2-512,rsa-sha2-256'));
    final String pinned = await File(knownHosts).readAsString();
    expect(pinned, pinnedKnownHostsContent());
    expect(pinned, contains('[a.pinggy.io]:443 ssh-rsa '));
    expect(pinned, contains('[serveo.net]:443 ssh-ed25519 '));
    expect(pinned, isNot(contains('ATTACKERKEY')));
    procs[1].out.add(
        utf8.encode('https://xy-1-2-3-4.run.pinggy-free.link\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://xy-1-2-3-4.run.pinggy-free.link');
    await c.stop();
  });

  test('全部隧道失败报真实原因汇总', () async {
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async => _FakeProcess(),
      resolveExe: () => null,
      resolveSshExe: () => null,
      resolvePort: () => 8000,
    );
    await c.start();
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(c.phase, TunnelPhase.failed);
    expect(c.error, contains('Cloudflare'));
    expect(c.error, contains('Pinggy'));
    expect(c.error, contains('Serveo'));
  });

  test('重连地址变化给出连接码作废提示', () async {
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolvePort: () => 8000,
      restartDelay: const Duration(milliseconds: 10),
      providers: const <TunnelProvider>[TunnelProvider.cloudflare],
    );
    await c.start();
    procs[0].err.add(utf8.encode('https://one.trycloudflare.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.notice, isNull);
    procs[0].kill();
    await Future<void>.delayed(const Duration(milliseconds: 50));
    procs[1].err.add(utf8.encode('https://two.trycloudflare.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.url, 'https://two.trycloudflare.com');
    expect(c.notice, contains('重新生成连接码'));
    await c.stop();
  });

  test('isPinnedHostKey 只认固定指纹, 不符拒绝', () {
    final List<String> pinggy =
        pinnedHostKeys[TunnelProvider.pinggy]!.single.split(' ');
    expect(pinggy[0], '[a.pinggy.io]:443');
    expect(isPinnedHostKey(TunnelProvider.pinggy, pinggy[1], pinggy[2]),
        isTrue);
    // 同类型但钥匙内容被换 (中间人): 拒绝。
    final String tampered =
        '${pinggy[2].substring(0, 20)}AAAA${pinggy[2].substring(24)}';
    expect(isPinnedHostKey(TunnelProvider.pinggy, pinggy[1], tampered),
        isFalse);
    // serveo 的钥匙冒充 pinggy: 拒绝。
    final List<String> serveoEd =
        pinnedHostKeys[TunnelProvider.serveo]!.first.split(' ');
    expect(serveoEd[0], '[serveo.net]:443');
    expect(
        isPinnedHostKey(TunnelProvider.serveo, serveoEd[1], serveoEd[2]),
        isTrue);
    expect(
        isPinnedHostKey(TunnelProvider.pinggy, serveoEd[1], serveoEd[2]),
        isFalse);
    // 未固定类型 / 非 SSH 隧道: 拒绝。
    expect(
        isPinnedHostKey(
            TunnelProvider.serveo, 'ecdsa-sha2-nistp256', serveoEd[2]),
        isFalse);
    expect(
        isPinnedHostKey(
            TunnelProvider.cloudflare, pinggy[1], pinggy[2]),
        isFalse);
    // 固定条目格式: pinggy 1 条 RSA, serveo ED25519 + RSA。
    expect(pinnedHostKeys[TunnelProvider.pinggy], hasLength(1));
    expect(pinnedHostKeys[TunnelProvider.serveo], hasLength(1));
    for (final String line
        in pinnedHostKeys.values.expand((List<String> l) => l)) {
      expect(line.split(' '), hasLength(3), reason: line);
    }
  });

  test('hostKeyFailureReason 识别指纹不符拒绝', () {
    expect(
        hostKeyFailureReason(
            '@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @'),
        contains('已拒绝连接'));
    expect(hostKeyFailureReason('Host key verification failed.'),
        contains('固定指纹不符'));
    expect(
        hostKeyFailureReason(
            'No ED25519 host key is known for serveo.net and you have '
            'requested strict checking.'),
        contains('已拒绝连接'));
    expect(hostKeyFailureReason('https://x.run.pinggy-free.link'), isNull);
  });

  test('主机钥匙指纹不符拒绝连接并报错', () async {
    final _FakeProcess proc = _FakeProcess();
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async => proc,
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => '${tmp.path}/tunnel_known_hosts',
      providers: const <TunnelProvider>[TunnelProvider.pinggy],
    );
    await c.start();
    proc.err.add(utf8.encode(
        '@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n'
        'Host key verification failed.\n'));
    await Future<void>.delayed(Duration.zero);
    proc.kill(); // ssh 校验失败后自行退出
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(c.phase, TunnelPhase.failed);
    expect(c.url, isNull);
    expect(c.error, contains('主机钥匙与固定指纹不符'));
    expect(c.error, contains('已拒绝连接'));
  });

  test('parseTunnelUrl pinggy 备用域名 free.pinggy.net 也认', () {
    // 只打备用域名 (生产调用带 provider): 必须认, 不能误判失败。
    expect(
      parseTunnelUrl('https://xuatq-1-2-3-4.free.pinggy.net',
          TunnelProvider.pinggy),
      'https://xuatq-1-2-3-4.free.pinggy.net',
    );
    // 两域名都认, 先到先用 (实测 free 先到): 谁先出现用谁。
    expect(
      parseTunnelUrl(
          'https://b-1-2-3-4.free.pinggy.net\n'
          'https://a-1-2-3-4.run.pinggy-free.link',
          TunnelProvider.pinggy),
      'https://b-1-2-3-4.free.pinggy.net',
    );
    expect(
      parseTunnelUrl(
          'https://a-1-2-3-4.run.pinggy-free.link '
          'https://b-1-2-3-4.free.pinggy.net',
          TunnelProvider.pinggy),
      'https://a-1-2-3-4.run.pinggy-free.link',
    );
    // 备用域名不串给其他 provider。
    expect(
      parseTunnelUrl('https://x-1-2-3-4.free.pinggy.net',
          TunnelProvider.serveo),
      isNull,
    );
  });

  test('Serveo 参数: 443 端口 + 硬化 + 固定条目 [serveo.net]:443',
      () async {
    final _FakeProcess proc = _FakeProcess();
    final List<List<String>> calls = <List<String>>[];
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final String knownHosts = '${tmp.path}/tunnel_known_hosts';
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        calls.add(<String>[exe, ...args]);
        return proc;
      },
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => knownHosts,
      providers: const <TunnelProvider>[TunnelProvider.serveo],
    );
    await c.start();
    expect(c.provider, TunnelProvider.serveo);
    final String joined = calls.single.join(' ');
    expect(calls.single, contains('-p'));
    expect(calls.single, contains('443'));
    expect(calls.single, contains('octopus@serveo.net'));
    expect(joined, contains('80:127.0.0.1:8000'));
    expect(joined, contains('-F none'));
    expect(joined, contains('IdentitiesOnly=yes'));
    expect(joined, contains('PubkeyAuthentication=no'));
    expect(joined, contains('ForwardAgent=no'));
    expect(joined, contains('ForwardX11=no'));
    expect(joined, contains('StrictHostKeyChecking=yes'));
    expect(joined, isNot(contains('accept-new')));
    // Serveo 匿名认证走 keyboard-interactive, BatchMode=yes 实测被拒。
    expect(joined, contains('BatchMode=no'));
    expect(joined, isNot(contains('BatchMode=yes')));
    expect(joined,
        contains('PreferredAuthentications=keyboard-interactive'));
    final String pinned = await File(knownHosts).readAsString();
    expect(pinned, contains('[serveo.net]:443 ssh-ed25519 '));
    // Serveo 只固定 ED25519, RSA 条目已删 (wuse 清单 R1)。
    expect(pinned, isNot(contains('[serveo.net]:443 ssh-rsa')));
    expect(joined, contains('HostKeyAlgorithms=ssh-ed25519'));
    expect(joined, isNot(contains('rsa-sha2')));
    proc.out.add(utf8.encode(
        'Forwarding HTTP traffic from '
        'https://deadbeef-1-2-3-4.serveousercontent.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://deadbeef-1-2-3-4.serveousercontent.com');
    await c.stop();
  });

  test('单条隧道超时 (默认 60 秒) 切下一条备选', () async {
    // 默认上限就是 25 秒。
    expect(TunnelController().attemptTimeout,
        const Duration(seconds: 60));
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p; // 一直不给地址, 等超时切换
      },
      resolveExe: () => 'cloudflared.exe',
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () =>
          '${Directory.systemTemp.path}/octopus-tunnel-timeout-known-hosts',
      attemptTimeout: const Duration(milliseconds: 150),
    );
    await c.start();
    expect(c.provider, TunnelProvider.pinggy);
    // 等超时切换发生 (轮询, 不睡死, 免得第二条也超时切走)。
    for (int i = 0; i < 100 && procs.length < 2; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    // 超时杀掉第一条并切到 serveo。
    expect(procs.length, 2);
    expect(procs[0].killed, isTrue);
    expect(c.provider, TunnelProvider.serveo);
    expect(c.phase, TunnelPhase.reconnecting);
    procs[1].out.add(utf8.encode(
        'Forwarding HTTP traffic from '
        'https://xy-1-2-3-4.serveousercontent.com\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    await c.stop();
  });

  test('找不到 System32 ssh 时 fail-closed, 不回退裸 ssh', () async {
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async =>
          throw StateError('不该启动任何进程: $exe'),
      resolvePort: () => 8000,
      providers: const <TunnelProvider>[TunnelProvider.pinggy],
    );
    await c.start();
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(c.phase, TunnelPhase.failed);
    expect(c.error, contains('未找到 Windows 自带 ssh'));
  }, skip: Platform.isWindows
      ? 'Windows 上 System32 ssh 存在时会真启动, 只在非 Windows 验 fail-closed'
      : false);
  test('完整链路: Pinggy 失败 -> Serveo 失败 -> Cloudflare 垫底连通',
      () async {
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final List<List<String>> calls = <List<String>>[];
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        calls.add(<String>[exe, ...args]);
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => '${tmp.path}/tunnel_known_hosts',
    );
    await c.start();
    expect(c.provider, TunnelProvider.pinggy);
    expect(calls[0], contains('free@a.pinggy.io'));
    procs[0].err.add(utf8.encode('Connection refused\n'));
    procs[0].kill();
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(procs.length, 2);
    expect(c.provider, TunnelProvider.serveo);
    expect(calls[1].join(' '), contains('-p 443'));
    expect(calls[1], contains('octopus@serveo.net'));
    procs[1].err.add(utf8.encode('Connection timed out\n'));
    procs[1].kill();
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(procs.length, 3);
    expect(c.provider, TunnelProvider.cloudflare);
    expect(calls[2], contains('cloudflared.exe'));
    procs[2].err.add(
        utf8.encode('INF | https://calm-river-99.trycloudflare.com |\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://calm-river-99.trycloudflare.com');
    await c.stop();
  });

  test('完整链路: 默认先 Pinggy, free 域名先到先连通', () async {
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => '${tmp.path}/tunnel_known_hosts',
    );
    await c.start();
    expect(c.provider, TunnelProvider.pinggy);
    procs[0].out.add(
        utf8.encode('https://bzstn-1-2-3-4.free.pinggy.net\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://bzstn-1-2-3-4.free.pinggy.net');
    await c.stop();
  });

  test('pinggy 双横幅: 地址锁定首个, 不翻转不误报作废', () async {
    final _FakeProcess proc = _FakeProcess();
    final Directory tmp =
        await Directory.systemTemp.createTemp('octopus-tunnel-test');
    addTearDown(() => tmp.delete(recursive: true));
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async => proc,
      resolveSshExe: () => 'ssh.exe',
      resolvePort: () => 8000,
      resolveKnownHostsPath: () => '${tmp.path}/tunnel_known_hosts',
      providers: const <TunnelProvider>[TunnelProvider.pinggy],
    );
    await c.start();
    // 实测横幅两行先后到 (同一条隧道的两个域名), 顺序不定。
    proc.out.add(utf8.encode(
        'https://bzstn-1-2-3-4.free.pinggy.net\n'
        'https://bzstn-1-2-3-4.run.pinggy-free.link\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    expect(c.url, 'https://bzstn-1-2-3-4.free.pinggy.net');
    expect(c.notice, isNull);
    await c.stop();
  });

  test('ensureStarted: 开关开但未启动/已失败时拉起, 已连接不重复拉', () async {
    int starts = 0;
    final List<_FakeProcess> procs = <_FakeProcess>[];
    final TunnelController c = TunnelController(
      starter: (String exe, List<String> args) async {
        starts++;
        final _FakeProcess p = _FakeProcess();
        procs.add(p);
        return p;
      },
      resolveExe: () => 'cloudflared.exe',
      resolvePort: () => 8000,
      providers: const <TunnelProvider>[TunnelProvider.cloudflare],
    );
    // 启动对账: phase off -> 拉起。
    await c.ensureStarted();
    expect(starts, 1);
    expect(c.phase, TunnelPhase.starting);
    expect(c.wantOn, isTrue);
    // 连接中再对账不重复拉。
    await c.ensureStarted();
    expect(starts, 1);
    procs.single.err.add(
        utf8.encode('INF | https://calm-river-99.trycloudflare.com |\n'));
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.connected);
    await c.ensureStarted();
    expect(starts, 1);
    // 失败后 (进程没连上就退出, 无备选) ensureStarted 可重试拉起。
    await c.stop();
    await c.ensureStarted();
    expect(starts, 2);
    procs.last.kill();
    await Future<void>.delayed(Duration.zero);
    expect(c.phase, TunnelPhase.failed);
    await c.ensureStarted();
    expect(starts, 3);
    expect(c.phase, TunnelPhase.starting);
    await c.stop();
  });

  test('tunnelStatusLabel: 开关开+未启动不写已关闭', () {
    expect(
        tunnelStatusLabel(switchOn: true, phase: TunnelPhase.off), '未启动');
    expect(
        tunnelStatusLabel(switchOn: false, phase: TunnelPhase.off), '已关闭');
    expect(tunnelStatusLabel(switchOn: true, phase: TunnelPhase.connected),
        '已连接');
    expect(tunnelStatusLabel(switchOn: true, phase: TunnelPhase.failed),
        '连接失败');
  });

  test('默认链顺序 Tailscale -> Pinggy -> Serveo -> Cloudflare 垫底', () {
    expect(defaultTunnelProviders, <TunnelProvider>[
      TunnelProvider.tailscale,
      TunnelProvider.pinggy,
      TunnelProvider.serveo,
      TunnelProvider.cloudflare,
    ]);
    expect(TunnelController().providers, defaultTunnelProviders);
  });

  test('connectCodeHint 写清当前隧道商, Cloudflare 提醒可能被拦', () {
    expect(connectCodeHint(TunnelProvider.tailscale), contains('固定'));
    expect(connectCodeHint(TunnelProvider.pinggy), contains('Pinggy'));
    expect(connectCodeHint(TunnelProvider.serveo), contains('Serveo'));
    expect(connectCodeHint(TunnelProvider.cloudflare), contains('Cloudflare'));
    expect(connectCodeHint(TunnelProvider.cloudflare), contains('拦截'));
    expect(connectCodeHint(null), contains('15 分钟'));
  });

  test('Tailscale 地址解析与失败指引', () {
    expect(
        parseTunnelUrl('Available on the internet:\nhttps://thinkbook.tail1234.ts.net',
            TunnelProvider.tailscale),
        'https://thinkbook.tail1234.ts.net');
    expect(tailscaleFailureReason('You are not logged in'), contains('登录'));
    expect(tailscaleFailureReason('Funnel not available; HTTPS must be enabled'),
        contains('MagicDNS'));
    expect(tailscaleInstallHint, contains('winget'));
  });
}
