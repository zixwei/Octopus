import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'embedded_hub.dart';

/// 远程连接隧道 (docs/tunnel-connect.md): 备选链自动切换。
/// 1) Cloudflare Quick Tunnel (trycloudflare), 免账号免域名,
///    cloudflared 随安装包打包; 主人真机实测在中国大陆网络开通被拒。
/// 2) Pinggy SSH 隧道 (ssh -p 443 free@a.pinggy.io, Windows 自带
///    OpenSSH), 免账号, 免费 60 分钟到期自动重连 (地址会变)。
/// 3) Serveo SSH 隧道 (ssh -p 443 octopus@serveo.net), 免账号,
///    匿名隧道官方口径 10 分钟到期, 重连后地址会变 (见
///    docs/tunnel-connect.md)。
/// 隧道只暴露内嵌 Hub 的本机端口; 全部接口仍需钥匙鉴权, 租户钥匙
/// 不离开本机, 外部 agent 凭一次性连接码领自己的 agent key。

enum TunnelPhase { off, starting, connected, reconnecting, failed }

enum TunnelProvider { cloudflare, pinggy, serveo }

String tunnelPhaseLabel(TunnelPhase phase) => switch (phase) {
      TunnelPhase.off => '已关闭',
      TunnelPhase.starting => '正在连接…',
      TunnelPhase.connected => '已连接',
      TunnelPhase.reconnecting => '掉线重连中…',
      TunnelPhase.failed => '连接失败',
    };

String tunnelProviderLabel(TunnelProvider provider) => switch (provider) {
      TunnelProvider.cloudflare => 'Cloudflare 隧道',
      TunnelProvider.pinggy => 'Pinggy 隧道 (SSH 443 端口)',
      TunnelProvider.serveo => 'Serveo 隧道 (SSH 443 端口)',
    };

/// SSH 隧道主机钥匙固定 (pinning): 不再 accept-new 盲信首次连接的钥匙。
/// 下列公钥 2026-12-12 实测取得 (ssh 协商各 HostKeyAlgorithms 后记录):
/// - pinggy a.pinggy.io:443 只提供 RSA, 指纹
///   SHA256:nFd5rfJMGuZXvfeRzJ/BtT3TfksAxTWMajcrHRcI7AM
/// - serveo serveo.net:443 提供 ED25519 与 RSA (与 22 端口同一把
///   主机钥匙, 2026-12-12 以固定条目实连 443 校验通过), 指纹
///   SHA256:GnmVK+70U6GqbupoV+gg7LnHHUsW1IjrK0cLqvDJxIk (与 serveo.net/docs
///   官方公布一致) 与 SHA256:07jcXlJ4SkBnyTmaVnmTpXuBiRx2+Q2adxbttO9gt0M
/// 连接时把固定条目写入 Octopus 自己的 known_hosts 并开
/// StrictHostKeyChecking=yes: 对方钥匙与固定指纹不符 (含中间人换钥匙)
/// ssh 直接拒绝连接。对方正常轮换钥匙时需更新这里的固定条目发新版,
/// 不自动接受新钥匙。
const Map<TunnelProvider, List<String>> pinnedHostKeys =
    <TunnelProvider, List<String>>{
  TunnelProvider.pinggy: <String>[
    '[a.pinggy.io]:443 ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQDF0YJigZJU62vn4rsKGRjIRTtMe/suc3d4YDe0iIvFzLMuaN78oxhWn9Uqefe1gN++dYVssspsgsvTXTTBcxxo3WoFeNr1z/+osJ45+Yxoa0pbaJdAwbr8CqjDa96r9/AhAXHoKncAByEOSiXfdWCXf84YC+Hu48/gZOqSZ3VqPz+nNGFByJcqYJ+jSELSqCNWVLWFxx7vH270Kymw2XkdOW47zzDNO7X4uByxHfaZMgI6phoaNglGizM0VNMQPL5GbspVGejFQE85QJbX3oF8vuCYnM+OMkwopHG+muh6Tro8+fm6G/fcmu34YJNbU3oaTdW1YPqvcKFX1AuIY9CA5lLZR9A1rOJ+fd4JEYaoTxwUN2ZPcrf7JEnvHmcV9hmupTSllJzLk4smDpl5PSknDm68/h/z/ZmaDlunGsHnn397fwCwS7sO9Q1yIuZ+Bri0td7+N2EK1mvM/qsnrSauOymcmqYVy6TLiejHdoVl8+lKqatkTxyFf/3MP8ylCKSoP0SJZratcU1n+0EciG+IjEzdPZ/1tuJZhBWqOUbYfUl+WgovH+J+AQKtoNzPP+fLtLNcmLEhx99N2y5l7A8IOlyy41Minq4N7V5X8Q7QHhEoocatNNn5JRYe/25P9aQelF0ItMD0PEmf8rIHWMqbwnwQ8pVVdDhE6mwhDskBIw==',
  ],
  TunnelProvider.serveo: <String>[
    '[serveo.net]:443 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGX8CMtRKSA58fmA3I6oat6+7Z6VUwGbzYUE5FVrA3g1',
    '[serveo.net]:443 ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQDxYGqSKVwJpQD1F0YIhz+bd5lpl7YesKjtrn1QD1RjQcSj724lJdCwlv4J8PcLuFFtlAA8AbGQju7qWdMN9ihdHvRcWf0tSjZ+bzwYkxaCydq4JnCrbvLJPwLFaqV1NdcOzY2NVLuX5CfY8VTHrps49LnO0QpGaavqrbk+wTWDD9MHklNfJ1zSFpQAkSQnSNSYi/M2J3hX7P0G2R7dsUvNov+UgNKpc4n9+Lq5Vmcqjqo2KhFyHP0NseDLpgjaqGJq2Kvit3QowhqZkK4K77AA65CxZjdDfpjwZSuX075F9vNi0IFpFkGJW9KlrXzI4lIzSAjPZBURhUb8nZSiPuzj',
  ],
};

/// 只允许协商已固定的钥匙类型, 不给未固定类型留口子。
const Map<TunnelProvider, String> _pinnedHostKeyAlgorithms =
    <TunnelProvider, String>{
  TunnelProvider.pinggy: 'rsa-sha2-512,rsa-sha2-256',
  TunnelProvider.serveo: 'ssh-ed25519,rsa-sha2-512,rsa-sha2-256',
};

/// 写入 known_hosts 文件的固定条目全文 (每行一条)。
String pinnedKnownHostsContent() =>
    '${pinnedHostKeys.values.expand((List<String> lines) => lines).join('\n')}\n';

/// 校验一把主机公钥是否就是该隧道固定的那把; 不符一律拒绝。
bool isPinnedHostKey(
    TunnelProvider provider, String keyType, String base64Key) {
  final List<String>? lines = pinnedHostKeys[provider];
  if (lines == null) return false;
  return lines.any((String line) {
    final List<String> parts = line.split(' ');
    return parts.length >= 3 && parts[1] == keyType && parts[2] == base64Key;
  });
}

/// ssh 输出表明主机钥匙与固定指纹不符时, 返回给用户看的拒绝原因;
/// 不是主机钥匙问题返回 null。
String? hostKeyFailureReason(String line) {
  if (line.contains('REMOTE HOST IDENTIFICATION HAS CHANGED') ||
      line.contains('Host key verification failed') ||
      line.contains('you have requested strict checking')) {
    return 'SSH 主机钥匙与固定指纹不符, 已拒绝连接 (防中间人换钥匙)。'
        '若对方确已轮换钥匙, 需更新 Octopus 固定指纹后再连';
  }
  return null;
}

final Map<TunnelProvider, RegExp> _urlPatterns = <TunnelProvider, RegExp>{
  TunnelProvider.cloudflare:
      RegExp(r'https://[a-z0-9-]+\.trycloudflare\.com'),
  // pinggy 同时打两个地址, 优先 run.pinggy-free.link。
  TunnelProvider.pinggy:
      RegExp(r'https://[a-z0-9-]+\.run\.pinggy-free\.link'),
  TunnelProvider.serveo:
      RegExp(r'https://[a-z0-9-]+\.serveousercontent\.com'),
};

final RegExp _pinggyFallbackPattern =
    RegExp(r'https://[a-z0-9-]+\.free\.pinggy\.net');

/// 从隧道进程输出里解析公网地址 (各家打在 stdout/stderr 横幅里)。
/// pinggy 同时打两个地址, 先认 run.pinggy-free.link, 只打备用域名
/// free.pinggy.net 时也要认 (生产调用带 provider, 不能只在无
/// provider 时回退)。
String? parseTunnelUrl(String text, [TunnelProvider? provider]) {
  if (provider != null) {
    final String? url = _urlPatterns[provider]!.firstMatch(text)?.group(0);
    if (url != null) return url;
    if (provider == TunnelProvider.pinggy) {
      return _pinggyFallbackPattern.firstMatch(text)?.group(0);
    }
    return null;
  }
  for (final RegExp pattern in _urlPatterns.values) {
    final String? url = pattern.firstMatch(text)?.group(0);
    if (url != null) return url;
  }
  return _pinggyFallbackPattern.firstMatch(text)?.group(0);
}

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
    String? Function()? resolveSshExe,
    int? Function()? resolvePort,
    String Function()? resolveKnownHostsPath,
    this.maxRestarts = 5,
    this.restartDelay = const Duration(seconds: 3),
    this.attemptTimeout = const Duration(seconds: 25),
    this.providers = const <TunnelProvider>[
      TunnelProvider.cloudflare,
      TunnelProvider.pinggy,
      TunnelProvider.serveo,
    ],
  })  : _starter = starter ??
            ((String exe, List<String> args) => Process.start(exe, args)),
        _resolveExe = resolveExe ?? _defaultExe,
        _resolveSshExe = resolveSshExe ?? _defaultSshExe,
        _resolvePort = resolvePort ?? _defaultPort,
        _resolveKnownHostsPath = resolveKnownHostsPath ?? _knownHostsPath;

  final TunnelProcessStarter _starter;
  final String? Function() _resolveExe;
  final String? Function() _resolveSshExe;
  final int? Function() _resolvePort;
  final String Function() _resolveKnownHostsPath;
  final int maxRestarts;
  final Duration restartDelay;

  /// 单条隧道等地址的上限, 超时切下一条。
  final Duration attemptTimeout;
  final List<TunnelProvider> providers;

  TunnelPhase _phase = TunnelPhase.off;
  TunnelProvider? _provider;
  String? _url;
  String? _error;
  String? _notice;
  Process? _process;
  bool _wantOn = false;
  int _restarts = 0;
  int _providerIndex = 0;
  Timer? _restartTimer;
  Timer? _attemptTimer;
  final List<String> _failures = <String>[];

  TunnelPhase get phase => _phase;
  TunnelProvider? get provider => _provider;
  String? get url => _url;
  String? get error => _error;

  /// 地址变化提示: 旧连接码作废, 需重新生成。
  String? get notice => _notice;
  bool get isConnected => _phase == TunnelPhase.connected && _url != null;

  static String? _defaultExe() {
    final EmbeddedHubPaths? paths = EmbeddedHubPaths.resolve();
    if (paths == null) return null;
    final String exe = '${paths.hubDir}\\cloudflared.exe';
    return File(exe).existsSync() ? exe : null;
  }

  static String? _defaultSshExe() {
    // Windows 10/11 自带 OpenSSH 客户端。找不到就 fail-closed 返回
    // null (与 cloudflared 的 _defaultExe 一致), 不回退裸 ssh 走
    // PATH, 免得跑到来历不明的 ssh。
    const String winSsh = r'C:\Windows\System32\OpenSSH\ssh.exe';
    return File(winSsh).existsSync() ? winSsh : null;
  }

  static String _knownHostsPath() {
    final String? appData = Platform.environment['APPDATA'];
    final String dir = appData != null ? '$appData\\Octopus' : Directory.systemTemp.path;
    try {
      Directory(dir).createSync(recursive: true);
    } catch (_) {}
    return '$dir\\tunnel_known_hosts';
  }

  static int? _defaultPort() {
    final String? hubUrl = embeddedHub.credentials?.hubUrl;
    return hubUrl == null ? null : Uri.tryParse(hubUrl)?.port;
  }

  /// 每次连接前把固定主机钥匙条目覆写进 Octopus 自己的 known_hosts
  /// (旧版 accept-new 记录的条目一并清掉)。写不进去返回 null,
  /// 调用方拒绝连接, 绝不退回盲信。
  String? _writePinnedKnownHosts() {
    final String path = _resolveKnownHostsPath();
    try {
      File(path).writeAsStringSync(pinnedKnownHostsContent(), flush: true);
    } catch (_) {
      return null;
    }
    return path;
  }

  List<String>? _sshArgs(TunnelProvider provider, int port) {
    final String? knownHosts = _writePinnedKnownHosts();
    if (knownHosts == null) return null;
    final List<String> base = <String>[
      // -F none: 不读用户 ~/.ssh/config, config 里的 ForwardAgent /
      // LocalForward / ProxyJump 等不能扩大暴露面。
      '-F', 'none',
      '-T',
      // 只认写死的固定主机钥匙: 指纹不符 ssh 直接拒绝 (见 pinnedHostKeys)。
      '-o', 'StrictHostKeyChecking=yes',
      '-o', 'UserKnownHostsFile=$knownHosts',
      '-o', 'GlobalKnownHostsFile=none',
      '-o', 'CheckHostIP=no',
      '-o', 'HostKeyAlgorithms=${_pinnedHostKeyAlgorithms[provider] ?? ''}',
      // 不向第三方隧道提供用户默认公钥, 不转发 agent / X11。
      '-o', 'IdentitiesOnly=yes',
      '-o', 'PubkeyAuthentication=no',
      '-o', 'ForwardAgent=no',
      '-o', 'ForwardX11=no',
      '-o', 'ConnectTimeout=10',
      '-o', 'ServerAliveInterval=15',
      '-o', 'ServerAliveCountMax=3',
      '-o', 'ExitOnForwardFailure=yes',
    ];
    return switch (provider) {
      // 只转发 Hub 本机端口。显式 free@ 用户, 不把 Windows 用户名
      // 发给第三方; pinggy 匿名认证不需交互, BatchMode=yes 实测可通。
      TunnelProvider.pinggy => <String>[
          ...base,
          '-o', 'BatchMode=yes',
          '-p', '443', '-R', '0:127.0.0.1:$port', 'free@a.pinggy.io',
        ],
      // Serveo 匿名认证走 keyboard-interactive: BatchMode=yes 实测
      // 被拒 (Permission denied), 故只对 serveo 关 BatchMode 并限定
      // 认证方式; 其余硬化参数与 pinggy 一致。显式 octopus@ 用户,
      // 不把 Windows 用户名发给第三方。443 端口与 HTTPS 同端口,
      // 大陆网络相对 22 端口更不易被拦, 主机钥匙与 22 端口同一把。
      TunnelProvider.serveo => <String>[
          ...base,
          '-o', 'BatchMode=no',
          '-o', 'PreferredAuthentications=keyboard-interactive',
          '-o', 'PasswordAuthentication=no',
          '-p', '443', '-R', '80:127.0.0.1:$port', 'octopus@serveo.net',
        ],
      TunnelProvider.cloudflare => base,
    };
  }

  /// 打开远程连接。Hub 没就绪时等它就绪 (调用方在 Hub ready 后再调,
  /// 或开关打开时先确保 Hub 已启动)。
  Future<void> start() async {
    if (_wantOn && _process != null) return;
    _wantOn = true;
    _restarts = 0;
    _providerIndex = 0;
    _failures.clear();
    await _spawn();
  }

  Future<void> stop() async {
    _wantOn = false;
    _restartTimer?.cancel();
    _restartTimer = null;
    _attemptTimer?.cancel();
    _attemptTimer = null;
    final Process? process = _process;
    _process = null;
    _url = null;
    _notice = null;
    _setPhase(TunnelPhase.off);
    if (process != null) {
      process.kill();
      await process.exitCode
          .timeout(const Duration(seconds: 5), onTimeout: () => -1);
    }
  }

  Future<void> _spawn() async {
    if (!_wantOn) return;
    final int? port = _resolvePort();
    if (port == null) {
      _fail('本地 Hub 还没就绪, 稍后再开远程连接。');
      return;
    }
    final TunnelProvider provider = providers[_providerIndex];
    _provider = provider;
    final String? exe = provider == TunnelProvider.cloudflare
        ? _resolveExe()
        : _resolveSshExe();
    if (exe == null) {
      _advance(provider, provider == TunnelProvider.cloudflare
          ? '未找到 cloudflared 组件'
          : '未找到 Windows 自带 ssh 客户端');
      return;
    }
    final List<String>? args = provider == TunnelProvider.cloudflare
        ? <String>[
            'tunnel', '--no-autoupdate', '--protocol', 'http2',
            '--url', 'http://127.0.0.1:$port',
          ]
        : _sshArgs(provider, port);
    if (args == null) {
      _advance(provider, '无法写入固定主机钥匙文件, 已拒绝连接 (不盲信主机钥匙)');
      return;
    }
    _error = null;
    _setPhase(_restarts == 0 && _failures.isEmpty
        ? TunnelPhase.starting
        : TunnelPhase.reconnecting);
    final Process process;
    try {
      process = await _starter(exe, args);
    } on ProcessException catch (e) {
      _advance(provider, '无法启动: ${e.message}');
      return;
    }
    if (!_wantOn) {
      process.kill();
      return;
    }
    _process = process;
    bool gotUrl = false;
    String lastReason = '';
    void onLine(String line) {
      if (!identical(process, _process)) return;
      if (line.contains('provisioning failed')) {
        // Cloudflare 拒绝开通 (主人网络实测): 不等进程退出, 直接切备选。
        lastReason = 'Cloudflare 拒绝开通隧道 (provisioning failed)';
        _killAndAdvance(process, provider, lastReason);
        return;
      }
      final String? hostKeyReason = hostKeyFailureReason(line);
      if (hostKeyReason != null) {
        // 指纹不符: ssh 已拒绝连接, 进程随即退出, 原因带进失败汇总。
        lastReason = hostKeyReason;
      }
      if (line.contains('Permission denied') ||
          line.contains('Connection refused') ||
          line.contains('Connection timed out') ||
          line.contains('Could not resolve hostname')) {
        lastReason = line.trim();
      }
      final String? url = parseTunnelUrl(line, provider);
      if (url != null) {
        gotUrl = true;
        _attemptTimer?.cancel();
        if (_url != null && _url != url) {
          _notice = '隧道地址已变化, 之前生成的连接码已作废, 请重新生成连接码发给 agent。';
        }
        _url = url;
        _restarts = 0;
        _failures.clear();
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
    _attemptTimer?.cancel();
    _attemptTimer = Timer(attemptTimeout, () {
      if (!gotUrl && identical(process, _process) && _wantOn) {
        _killAndAdvance(process, provider,
            lastReason.isEmpty ? '${attemptTimeout.inSeconds} 秒内没拿到隧道地址' : lastReason);
      }
    });
    unawaited(process.exitCode.then((int code) {
      if (!identical(process, _process)) return;
      _process = null;
      _attemptTimer?.cancel();
      if (!_wantOn) return;
      if (!gotUrl) {
        // 还没连上就退出: 切下一条备选。
        _url = null;
        _advance(provider,
            lastReason.isEmpty ? '进程退出 (退出码 $code)' : lastReason);
        return;
      }
      // 已连上后掉线 (含 pinggy 免费 60 分钟到期): 先重连同一条。
      if (_restarts >= maxRestarts) {
        _url = null;
        _fail('${tunnelProviderLabel(provider)} 多次掉线 (退出码 $code), 已停止重连。关掉再打开远程连接重试。');
        return;
      }
      _restarts++;
      _setPhase(TunnelPhase.reconnecting);
      _restartTimer = Timer(restartDelay, () => unawaited(_spawn()));
    }));
  }

  void _killAndAdvance(Process process, TunnelProvider provider, String reason) {
    if (!identical(process, _process)) return;
    _process = null;
    _attemptTimer?.cancel();
    process.kill();
    _advance(provider, reason);
  }

  /// 当前隧道失败, 切下一条; 全失败报真实原因汇总。
  void _advance(TunnelProvider provider, String reason) {
    if (!_wantOn) return;
    _failures.add('${tunnelProviderLabel(provider)}: $reason');
    if (_providerIndex + 1 < providers.length) {
      _providerIndex++;
      _error = '${_failures.last}, 正在换 ${tunnelProviderLabel(providers[_providerIndex])}…';
      _setPhase(TunnelPhase.reconnecting);
      unawaited(_spawn());
      return;
    }
    _url = null;
    _fail('所有隧道都连不上。${_failures.join('; ')}。关掉再打开远程连接重试。');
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
