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
    );
    await c.start();
    expect(c.provider, TunnelProvider.cloudflare);
    procs[0].err.add(utf8.encode(
        'ERR failed to request quick Tunnel: provisioning failed\n'));
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(procs.length, 2);
    expect(c.provider, TunnelProvider.pinggy);
    expect(calls[1], contains('a.pinggy.io'));
    expect(calls[1], contains('443'));
    expect(calls[1].join(' '), contains('0:127.0.0.1:8000'));
    expect(calls[1].join(' '), contains('StrictHostKeyChecking=accept-new'));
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
}
