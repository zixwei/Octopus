import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'embedded_hub.dart';

/// 远程连接隧道 (docs/tunnel-connect.md): Cloudflare Quick Tunnel
/// (trycloudflare), 免账号免域名。cloudflared 随安装包打包在
/// <安装目录>\hub\cloudflared.exe (CI 固定版本 + SHA-256 校验下载)。
/// 隧道只暴露内嵌 Hub 的本机端口; 全部接口仍需钥匙鉴权, 租户钥匙
/// 不离开本机, 外部 agent 凭一次性连接码领自己的 agent key。

enum TunnelPhase { off, starting, connected, reconnecting, failed }

String tunnelPhaseLabel(TunnelPhase phase) => switch (phase) {
      TunnelPhase.off => '已关闭',
      TunnelPhase.starting => '正在连接…',
      TunnelPhase.connected => '已连接',
      TunnelPhase.reconnecting => '掉线重连中…',
      TunnelPhase.failed => '连接失败',
    };

final RegExp _tunnelUrlPattern =
    RegExp(r'https://[a-z0-9-]+\.trycloudflare\.com');

/// 从 cloudflared 输出里解析隧道地址 (它打在 stderr 的横幅里)。
String? parseTunnelUrl(String text) => _tunnelUrlPattern.firstMatch(text)?.group(0);

/// 一键连接串: agent 凭它向 Hub 领自己的钥匙 (fleet-kit/scripts/
/// agent_connect.py redeem)。含隧道地址 + 一次性短时效连接码。
String buildConnectString(String tunnelUrl, String code) {
  final String payload = base64Url.encode(
      utf8.encode(jsonEncode(<String, String>{'hub': tunnelUrl, 'code': code})));
  return 'octopus-connect:v1:$payload';
}

typedef TunnelProcessStarter = Future<Process> Function(
  String executable,
  List<String> arguments,
);

class TunnelController extends ChangeNotifier {
  TunnelController({
    TunnelProcessStarter? starter,
    String? Function()? resolveExe,
    int? Function()? resolvePort,
    this.maxRestarts = 5,
    this.restartDelay = const Duration(seconds: 3),
  })  : _starter = starter ??
            ((String exe, List<String> args) => Process.start(exe, args)),
        _resolveExe = resolveExe ?? _defaultExe,
        _resolvePort = resolvePort ?? _defaultPort;

  final TunnelProcessStarter _starter;
  final String? Function() _resolveExe;
  final int? Function() _resolvePort;
  final int maxRestarts;
  final Duration restartDelay;

  TunnelPhase _phase = TunnelPhase.off;
  String? _url;
  String? _error;
  Process? _process;
  bool _wantOn = false;
  int _restarts = 0;
  Timer? _restartTimer;

  TunnelPhase get phase => _phase;
  String? get url => _url;
  String? get error => _error;
  bool get isConnected => _phase == TunnelPhase.connected && _url != null;

  static String? _defaultExe() {
    final EmbeddedHubPaths? paths = EmbeddedHubPaths.resolve();
    if (paths == null) return null;
    final String exe = '${paths.hubDir}\\cloudflared.exe';
    return File(exe).existsSync() ? exe : null;
  }

  static int? _defaultPort() {
    final String? hubUrl = embeddedHub.credentials?.hubUrl;
    return hubUrl == null ? null : Uri.tryParse(hubUrl)?.port;
  }

  /// 打开远程连接。Hub 没就绪时等它就绪 (调用方在 Hub ready 后再调,
  /// 或开关打开时先确保 Hub 已启动)。
  Future<void> start() async {
    if (_wantOn && _process != null) return;
    _wantOn = true;
    _restarts = 0;
    await _spawn();
  }

  Future<void> stop() async {
    _wantOn = false;
    _restartTimer?.cancel();
    _restartTimer = null;
    final Process? process = _process;
    _process = null;
    _url = null;
    _setPhase(TunnelPhase.off);
    if (process != null) {
      process.kill();
      await process.exitCode
          .timeout(const Duration(seconds: 5), onTimeout: () => -1);
    }
  }

  Future<void> _spawn() async {
    if (!_wantOn) return;
    final String? exe = _resolveExe();
    if (exe == null) {
      _fail('未找到隧道组件, 请重新安装 Octopus。');
      return;
    }
    final int? port = _resolvePort();
    if (port == null) {
      _fail('本地 Hub 还没就绪, 稍后再开远程连接。');
      return;
    }
    _error = null;
    _setPhase(_restarts == 0 ? TunnelPhase.starting : TunnelPhase.reconnecting);
    final Process process;
    try {
      process = await _starter(exe, <String>[
        'tunnel', '--no-autoupdate', '--url', 'http://127.0.0.1:$port',
      ]);
    } on ProcessException catch (e) {
      _fail('无法启动隧道: ${e.message}');
      return;
    }
    if (!_wantOn) {
      process.kill();
      return;
    }
    _process = process;
    void onLine(String line) {
      if (line.contains('provisioning failed')) {
        _error = '隧道开通被拒绝, 请检查网络后重试。';
      }
      final String? url = parseTunnelUrl(line);
      if (url != null && identical(process, _process)) {
        _url = url;
        _restarts = 0;
        _setPhase(TunnelPhase.connected);
      }
    }

    process.stdout
        .transform(utf8.decoder)
        .transform(const LineSplitter())
        .listen(onLine, onError: (_) {});
    process.stderr
        .transform(utf8.decoder)
        .transform(const LineSplitter())
        .listen(onLine, onError: (_) {});
    unawaited(process.exitCode.then((int code) {
      if (!identical(process, _process)) return;
      _process = null;
      _url = null;
      if (!_wantOn) return;
      if (_restarts >= maxRestarts) {
        _fail('隧道多次掉线 (退出码 $code), 已停止重连。关掉再打开远程连接重试。');
        return;
      }
      _restarts++;
      _setPhase(TunnelPhase.reconnecting);
      _restartTimer = Timer(restartDelay, () => unawaited(_spawn()));
    }));
  }

  void _fail(String message) {
    _error = message;
    _setPhase(TunnelPhase.failed);
  }

  void _setPhase(TunnelPhase phase) {
    _phase = phase;
    notifyListeners();
  }
}

/// 全应用唯一的隧道 (与 embeddedHub 一样是全局单例)。
final TunnelController tunnel = TunnelController();
