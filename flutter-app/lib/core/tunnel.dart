import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'embedded_hub.dart';
import 'l10n.dart';
import 'app_log.dart';

/// 远程连接隧道 (docs/tunnel-connect.md): 备选链自动切换。
/// 0) Tailscale Funnel (首选, 用户 2026-12-13 选定): 需本机装
///    Tailscale 并由用户本人登录, 地址 https://<机器名>.<tailnet>.ts.net
///    固定不变, 连接码可长期复用。前置: 管理后台开 MagicDNS +
///    HTTPS Certificates + Funnel 权限 (首次跑 funnel 命令会给
///    批准链接)。未装/未登录/未开权限时给出中文指引并切备选。
/// 1) Pinggy SSH 隧道 (ssh -p 443 free@a.pinggy.io, Windows 自带
///    OpenSSH), 免账号, 免费 60 分钟到期自动重连 (地址会变)。
/// 2) Serveo SSH 隧道 (ssh -p 443 octopus@serveo.net), 免账号,
///    匿名隧道官方口径 10 分钟到期, 重连后地址会变 (见
///    docs/tunnel-connect.md)。
/// 3) Cloudflare Quick Tunnel (trycloudflare) 垫底, 免账号免域名,
///    cloudflared 随安装包打包。垫底原因: 2026-12-12 23:40 ET 真机
///    实测本机开通成功, 但云端 agent 出口被 Cloudflare 403 全拦
///    (Your request was blocked), 连接码 redeem 不了; SSH 两家无此
///    拦截, 故优先。
/// 隧道只暴露内嵌 Hub 的本机端口; 全部接口仍需钥匙鉴权, 租户钥匙
/// 不离开本机, 外部 agent 凭一次性连接码领自己的 agent key。

enum TunnelPhase { off, starting, connected, reconnecting, failed }

enum TunnelProvider { tailscale, cloudflare, pinggy, serveo }

/// 默认备选链顺序: Tailscale Funnel -> Pinggy -> Serveo -> Cloudflare。
const List<TunnelProvider> defaultTunnelProviders = <TunnelProvider>[
  TunnelProvider.tailscale,
  TunnelProvider.pinggy,
  TunnelProvider.serveo,
  TunnelProvider.cloudflare,
];

/// 生成连接码前的提示: 写清当前隧道商; Cloudflare 垫底连上时提醒
/// 云端 agent 可能被 Cloudflare 403 拦下连不进来。
String connectCodeHint(TunnelProvider? provider) => switch (provider) {
      TunnelProvider.tailscale =>
        tr('当前隧道: Tailscale Funnel, 地址固定不变。连接码 15 分钟内有效, ') +
            tr('只能用一次; agent 连上后钥匙长期有效, 隧道重开不用重新发码。'),
      TunnelProvider.pinggy =>
        tr('当前隧道: Pinggy。连接码 15 分钟内有效, 只能用一次, 发给 agent 即可。'),
      TunnelProvider.serveo =>
        tr('当前隧道: Serveo。连接码 15 分钟内有效, 只能用一次, 发给 agent 即可。'),
      TunnelProvider.cloudflare =>
        tr('当前隧道: Cloudflare (垫底备选)。云端 agent 可能被 Cloudflare ') +
            tr('拦截连不进来; 若 agent 连不上, 关掉再打开远程连接, 优先换 ') +
            tr('Pinggy/Serveo 后重新生成连接码。'),
      null => tr('连接码 15 分钟内有效, 只能用一次, 发给 agent 即可。'),
    };

String tunnelPhaseLabel(TunnelPhase phase) => switch (phase) {
      TunnelPhase.off => tr('已关闭'),
      TunnelPhase.starting => tr('正在连接…'),
      TunnelPhase.connected => tr('已连接'),
      TunnelPhase.reconnecting => tr('掉线重连中…'),
      TunnelPhase.failed => tr('连接失败'),
    };

/// 设置页状态文案: 开关开着但隧道没跑起来时不能写"已关闭" (与开关
/// 脱节, 真机 0.1.15 实测), 写"未启动"并由界面给重试入口。
String tunnelStatusLabel(
        {required bool switchOn, required TunnelPhase phase}) =>
    switchOn && phase == TunnelPhase.off ? tr('未启动') : tunnelPhaseLabel(phase);

String tunnelProviderLabel(TunnelProvider provider) => switch (provider) {
      TunnelProvider.tailscale => tr('Tailscale Funnel (固定地址)'),
      TunnelProvider.cloudflare => tr('Cloudflare 隧道'),
      TunnelProvider.pinggy => tr('Pinggy 隧道 (SSH 443 端口)'),
      TunnelProvider.serveo => tr('Serveo 隧道 (SSH 443 端口)'),
    };

/// SSH 隧道主机钥匙固定 (pinning): 不再 accept-new 盲信首次连接的钥匙。
/// 下列公钥 2026-12-12 实测取得 (ssh 协商各 HostKeyAlgorithms 后记录):
/// - pinggy a.pinggy.io:443 只提供 RSA, 指纹
///   SHA256:nFd5rfJMGuZXvfeRzJ/BtT3TfksAxTWMajcrHRcI7AM
/// - serveo serveo.net:443 只固定 ED25519 (与 22 端口同一把主机钥匙,
///   2026-12-12 以固定条目实连 443 校验通过), 指纹
///   SHA256:GnmVK+70U6GqbupoV+gg7LnHHUsW1IjrK0cLqvDJxIk (与 serveo.net/docs
///   官方公布一致); RSA 条目已删 (wuse 清单 R1), 不给第二把钥匙留口子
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
  ],
};

/// 只允许协商已固定的钥匙类型, 不给未固定类型留口子。
const Map<TunnelProvider, String> _pinnedHostKeyAlgorithms =
    <TunnelProvider, String>{
  TunnelProvider.pinggy: 'rsa-sha2-512,rsa-sha2-256',
  TunnelProvider.serveo: 'ssh-ed25519',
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
    return tr('SSH 主机钥匙与固定指纹不符, 已拒绝连接 (防中间人换钥匙)。') +
        tr('若对方确已轮换钥匙, 需更新 Octopus 固定指纹后再连');
  }
  return null;
}

final Map<TunnelProvider, List<RegExp>> _urlPatterns =
    <TunnelProvider, List<RegExp>>{
  TunnelProvider.tailscale: <RegExp>[
    RegExp(r'https://[a-z0-9-]+\.[a-z0-9-]+\.ts\.net'),
  ],
  TunnelProvider.cloudflare: <RegExp>[
    RegExp(r'https://[a-z0-9-]+\.trycloudflare\.com'),
  ],
  // pinggy 同时打两个地址 (实测 free.pinggy.net 先到, run.pinggy-free.link
  // 后到): 两域名都认, 先到先用, 只打一个也能连上 (wuse 清单 R3)。
  TunnelProvider.pinggy: <RegExp>[
    RegExp(r'https://[a-z0-9-]+\.run\.pinggy-free\.link'),
    RegExp(r'https://[a-z0-9-]+\.free\.pinggy\.net'),
  ],
  TunnelProvider.serveo: <RegExp>[
    RegExp(r'https://[a-z0-9-]+\.serveousercontent\.com'),
  ],
};

/// 从隧道进程输出里解析公网地址 (各家打在 stdout/stderr 横幅里)。
/// 同一段文本出现多个候选地址时取位置最靠前的 (先到先用);
/// 生产调用带 provider, pinggy 备用域名 free.pinggy.net 同样要认。
String? parseTunnelUrl(String text, [TunnelProvider? provider]) {
  final Iterable<List<RegExp>> groups = provider != null
      ? <List<RegExp>>[_urlPatterns[provider]!]
      : _urlPatterns.values;
  String? best;
  int bestStart = -1;
  for (final List<RegExp> patterns in groups) {
    for (final RegExp pattern in patterns) {
      final RegExpMatch? match = pattern.firstMatch(text);
      if (match != null && (bestStart < 0 || match.start < bestStart)) {
        best = match.group(0);
        bestStart = match.start;
      }
    }
  }
  return best;
}

/// 一键连接串: agent 凭它向 Hub 领自己的钥匙 (fleet-kit/scripts/
/// agent_connect.py redeem)。含隧道地址 + 一次性短时效连接码。
String buildConnectString(String tunnelUrl, String code) {
  final String payload = base64Url.encode(
      utf8.encode(jsonEncode(<String, String>{'hub': tunnelUrl, 'code': code})));
  return 'octopus-connect:v1:$payload';
}

/// Tailscale 输出表明未装/未登录/未开 Funnel 权限时给用户的中文指引。
String? tailscaleFailureReason(String line) {
  final String lower = line.toLowerCase();
  if (lower.contains('not logged in') || lower.contains('needslogin') ||
      lower.contains('login.tailscale.com')) {
    return tr('Tailscale 还没登录: 打开任务栏 Tailscale 图标, 用你自己的账号登录后再开远程连接 (密码只由你本人输入)');
  }
  if (lower.contains('funnel not available') ||
      lower.contains('https must be enabled') ||
      lower.contains('node attribute')) {
    return tr('Tailscale Funnel 权限还没开: 打开 login.tailscale.com 管理后台, ') +
        tr('DNS 页开启 MagicDNS 和 HTTPS Certificates, Access controls 页展开 ') +
        tr('Funnel 点 Add Funnel to policy, 然后重新打开远程连接');
  }
  return null;
}

String tailscaleInstallHint =
    tr('本机还没装 Tailscale: 到 tailscale.com/download/windows 下载安装, ') +
    tr('或在终端运行 winget install Tailscale.Tailscale, 装好登录后再开远程连接');

typedef TunnelProcessStarter = Future<Process> Function(
  String executable,
  List<String> arguments,
);

class TunnelController extends ChangeNotifier {
  TunnelController({
    TunnelProcessStarter? starter,
    String? Function()? resolveExe,
    String? Function()? resolveSshExe,
    String? Function()? resolveTailscaleExe,
    int? Function()? resolvePort,
    String Function()? resolveKnownHostsPath,
    this.maxRestarts = 5,
    this.restartDelay = const Duration(seconds: 3),
    this.attemptTimeout = const Duration(seconds: 60),
    this.providers = defaultTunnelProviders,
  })  : _starter = starter ??
            ((String exe, List<String> args) => Process.start(exe, args)),
        _resolveExe = resolveExe ?? _defaultExe,
        _resolveSshExe = resolveSshExe ?? _defaultSshExe,
        _resolveTailscaleExe = resolveTailscaleExe ?? _defaultTailscaleExe,
        _resolvePort = resolvePort ?? _defaultPort,
        _resolveKnownHostsPath = resolveKnownHostsPath ?? _knownHostsPath;

  final TunnelProcessStarter _starter;
  final String? Function() _resolveExe;
  final String? Function() _resolveSshExe;
  final String? Function() _resolveTailscaleExe;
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

  /// 用户是否打开了远程连接 (与持久化开关一致的意图)。
  bool get wantOn => _wantOn;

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

  static String? _defaultTailscaleExe() {
    for (final String exe in <String>[
      r'C:\Program Files\Tailscale\tailscale.exe',
      r'C:\Program Files (x86)\Tailscale\tailscale.exe',
    ]) {
      if (File(exe).existsSync()) return exe;
    }
    return null;
  }

  static String _knownHostsPath() {
    final String? appData = Platform.environment['APPDATA'];
    final String dir = appData != null ? '$appData\\Octopus' : Directory.systemTemp.path;
    try {
      Directory(dir).createSync(recursive: true);
    } catch (_swE, _swSt) { logSwallowed('tunnel.dart', _swE, _swSt);}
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
    } catch (_swE, _swSt) { logSwallowed('tunnel.dart', _swE, _swSt);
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
      '-o', 'ConnectTimeout=20',
      '-o', 'ServerAliveInterval=15',
      '-o', 'ServerAliveCountMax=3',
      '-o', 'ExitOnForwardFailure=yes',
    ];
    return switch (provider) {
      // 只转发 Hub 本机端口。显式 free@ 用户, 不把 Windows 用户名
      // 发给第三方。真机 (Windows OpenSSH) BatchMode=yes 被拒
      // Permission denied (publickey,password): 匿名认证走
      // keyboard-interactive 空应答, 与 serveo 同口径关 BatchMode,
      // stdin 由调用方关闭, 不会卡在密码提示。
      TunnelProvider.pinggy => <String>[
          ...base,
          '-o', 'BatchMode=no',
          '-o', 'PreferredAuthentications=keyboard-interactive',
          '-o', 'PasswordAuthentication=no',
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
      TunnelProvider.tailscale => base,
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

  /// 开关为开时确保隧道在跑 (启动/Hub 重启后对账): 已在连接/已连接/
  /// 重连中不动; 没启动 (off) 或已失败 (failed) 就 (重新) 拉起。
  /// 旧逻辑只在启动那一次 then 里拉, Hub 当时没就绪或后来自动重启,
  /// 开关开着隧道却永远是"已关闭"且无重试入口 (真机 0.1.15)。
  Future<void> ensureStarted() async {
    if (_phase == TunnelPhase.starting ||
        _phase == TunnelPhase.connected ||
        _phase == TunnelPhase.reconnecting) {
      return;
    }
    await start();
  }

  Future<void> stop() async {
    final bool wasTailscale =
        _provider == TunnelProvider.tailscale && _url != null;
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
    if (wasTailscale) {
      final String? exe = _resolveTailscaleExe();
      if (exe != null) {
        try {
          final Process off =
              await _starter(exe, <String>['funnel', '--https=443', 'off']);
          await off.exitCode
              .timeout(const Duration(seconds: 5), onTimeout: () => -1);
        } catch (_swE, _swSt) { logSwallowed('tunnel.dart', _swE, _swSt);}
      }
    }
  }

  Future<void> _spawn() async {
    if (!_wantOn) return;
    final int? port = _resolvePort();
    if (port == null) {
      _fail(tr('本地 Hub 还没就绪, 稍后再开远程连接。'));
      return;
    }
    final TunnelProvider provider = providers[_providerIndex];
    _provider = provider;
    final String? exe = switch (provider) {
      TunnelProvider.cloudflare => _resolveExe(),
      TunnelProvider.tailscale => _resolveTailscaleExe(),
      _ => _resolveSshExe(),
    };
    if (exe == null) {
      _advance(
          provider,
          switch (provider) {
            TunnelProvider.cloudflare => tr('未找到 cloudflared 组件'),
            TunnelProvider.tailscale => tailscaleInstallHint,
            _ => tr('未找到 Windows 自带 ssh 客户端'),
          });
      return;
    }
    // funnel --bg 由 Tailscale 守护进程托管, 命令本身打印固定地址后
    // 退出, 隧道继续在后台跑; 关闭时跑 funnel --https=443 off。
    final List<String>? args = switch (provider) {
      TunnelProvider.cloudflare => <String>[
          'tunnel', '--no-autoupdate', '--protocol', 'http2',
          '--url', 'http://127.0.0.1:$port',
        ],
      TunnelProvider.tailscale => <String>['funnel', '--bg', '$port'],
      _ => _sshArgs(provider, port),
    };
    if (args == null) {
      _advance(provider, tr('无法写入固定主机钥匙文件, 已拒绝连接 (不盲信主机钥匙)'));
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
      _advance(provider, trf('无法启动: {0}', <Object?>[e.message]));
      return;
    }
    if (!_wantOn) {
      process.kill();
      return;
    }
    _process = process;
    // 关 stdin: 匿名认证空应答, 不让 ssh 卡在交互提示。
    try { unawaited(process.stdin.close().catchError((_) {})); } catch (_swE, _swSt) { logSwallowed('tunnel.dart', _swE, _swSt);}
    bool gotUrl = false;
    String lastReason = '';
    void onLine(String line) {
      if (!identical(process, _process)) return;
      if (line.contains('provisioning failed')) {
        // Cloudflare 拒绝开通 (主人网络实测): 不等进程退出, 直接切备选。
        lastReason = tr('Cloudflare 拒绝开通隧道 (provisioning failed)');
        _killAndAdvance(process, provider, lastReason);
        return;
      }
      if (provider == TunnelProvider.tailscale) {
        final String? tsReason = tailscaleFailureReason(line);
        if (tsReason != null) lastReason = tsReason;
      }
      final String? hostKeyReason = hostKeyFailureReason(line);
      if (hostKeyReason != null) {
        // 指纹不符: ssh 已拒绝连接, 进程随即退出, 原因带进失败汇总。
        lastReason = hostKeyReason;
      }
      if (line.contains('Permission denied')) {
        lastReason = tr('对方拒绝匿名连接 (可能被限流, 稍后再试)');
      } else if (line.contains('Connection refused') ||
          line.contains('Connection timed out') ||
          line.contains('Could not resolve hostname')) {
        lastReason = tr('连不上对方服务器 (网络可能拦截了这条隧道)');
      }
      final String? url = parseTunnelUrl(line, provider);
      // 同一进程只认首个地址: pinggy 横幅先后打两个域名 (同一条隧道的
      // 两个主机名), 后到的那行若覆写 _url, 地址会翻转且误报连接码作废
      // (#95 跟进 R3)。真换地址只发生在重连的新进程, 那时 gotUrl 已重置。
      if (url != null && !gotUrl) {
        gotUrl = true;
        _attemptTimer?.cancel();
        if (_url != null && _url != url) {
          _notice = tr('隧道地址已变化, 之前生成的连接码已作废, 请重新生成连接码发给 agent。');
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
            lastReason.isEmpty ? trf('等了 {0} 秒对方没给地址 (网络太慢或被拦)', <Object?>[attemptTimeout.inSeconds]) : lastReason);
      }
    });
    unawaited(process.exitCode.then((int code) {
      if (!identical(process, _process)) return;
      _process = null;
      _attemptTimer?.cancel();
      if (!_wantOn) return;
      if (provider == TunnelProvider.tailscale && gotUrl && code == 0) {
        // funnel --bg 命令退出但守护进程继续托管固定地址, 保持已连接。
        return;
      }
      if (!gotUrl) {
        // 还没连上就退出: 切下一条备选。
        _url = null;
        _advance(provider,
            lastReason.isEmpty ? trf('进程退出 (退出码 {0})', <Object?>[code]) : lastReason);
        return;
      }
      // 已连上后掉线 (含 pinggy 免费 60 分钟到期): 先重连同一条。
      if (_restarts >= maxRestarts) {
        _url = null;
        _fail(trf('{0} 多次掉线 (退出码 {1}), 已停止重连。关掉再打开远程连接重试。', <Object?>[tunnelProviderLabel(provider), code]));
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
      _error = trf('{0}, 正在换 {1}…', <Object?>[_failures.last, tunnelProviderLabel(providers[_providerIndex])]);
      _setPhase(TunnelPhase.reconnecting);
      unawaited(_spawn());
      return;
    }
    _url = null;
    _fail(trf('所有隧道都连不上。{0}。关掉再打开远程连接重试。', <Object?>[_failures.join('; ')]));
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
