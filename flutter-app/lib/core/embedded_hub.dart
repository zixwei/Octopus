import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'account_profile.dart';
import 'l10n.dart';
import 'app_log.dart';

/// 内嵌 Hub 预置的租户, 与 fleet-kit/start_hub.py 的 TENANT 一致。
const String kEmbeddedTenantId = 'demo-tenant';

/// 与 fleet-kit/embedded_hub.py 的 EXIT_ALREADY_RUNNING 一致:
/// 同一数据目录已有 Hub 在跑, 新启动器什么都不做直接退出。
const int kHubExitAlreadyRunning = 75;

/// 公开版关停内置 Hub: CI 构建带
/// --dart-define=OCTOPUS_DISABLE_EMBEDDED_HUB=true 时为 true,
/// 内置 Hub 不启动、切换入口不显示; 本地自托管构建不带此
/// define, 入口只在高级设置里 (二次确认)。
const bool kEmbeddedHubDisabled =
    bool.fromEnvironment('OCTOPUS_DISABLE_EMBEDDED_HUB');

/// Hub 连接方式: 远程云端 (默认) 或内嵌 (高级自托管)。
enum HubMode { embedded, remote }

HubMode? parseHubMode(String? value) => switch (value) {
      'embedded' => HubMode.embedded,
      'remote' => HubMode.remote,
      _ => null,
    };

bool isLoopbackHubUrl(String? url) {
  final Uri? uri = Uri.tryParse((url ?? '').trim());
  if (uri == null || uri.host.isEmpty) return false;
  final String host = uri.host.toLowerCase();
  return host == 'localhost' || host == '127.0.0.1' || host == '::1';
}

/// 首次运行 (还没存过连接方式) 的判定 (2026-12-23 主人定版:
/// 默认云端, 本地 Hub 藏进高级自托管):
/// - 非本机地址 = 自托管远程证据, 保持远程;
/// - legacy loopback key+url = 存量本地用户, 保持内嵌
///   (公开版关停内置 Hub 时除外, 转远程恢复);
/// - 其余 (全新安装无证据) 一律远程云端, 落云端表单,
///   不启动内置 Hub。
HubMode decideInitialHubMode({
  String? savedTenantKey,
  String? savedHubUrl,
  bool embeddedDisabled = kEmbeddedHubDisabled,
}) {
  final bool hasKey = savedTenantKey != null && savedTenantKey.trim().isNotEmpty;
  final bool hasUrl = savedHubUrl != null && savedHubUrl.trim().isNotEmpty;
  // Non-loopback url alone is remote evidence even if the key was
  // lost in an update: stay remote and prompt recovery, never
  // silently fall back to an empty embedded Hub.
  if (hasUrl && !isLoopbackHubUrl(savedHubUrl)) return HubMode.remote;
  if (hasKey && hasUrl && isLoopbackHubUrl(savedHubUrl)) {
    return embeddedDisabled ? HubMode.remote : HubMode.embedded;
  }
  return HubMode.remote;
}

/// 解析 scripts/gen_keys.py export_lines 写出的 `export NAME=value` 行
/// (值按 shlex.quote 规则可能带单引号)。
Map<String, String> parseExportLines(String text) {
  final Map<String, String> out = <String, String>{};
  for (final String raw in const LineSplitter().convert(text)) {
    final String line = raw.trim();
    if (!line.startsWith('export ')) continue;
    final String rest = line.substring('export '.length);
    final int eq = rest.indexOf('=');
    if (eq <= 0) continue;
    final String name = rest.substring(0, eq).trim();
    final String? value = _shellUnquote(rest.substring(eq + 1).trim());
    if (name.isNotEmpty && value != null) out[name] = value;
  }
  return out;
}

String? _shellUnquote(String value) {
  final StringBuffer out = StringBuffer();
  int i = 0;
  while (i < value.length) {
    final String c = value[i];
    if (c == "'" || c == '"') {
      final int end = value.indexOf(c, i + 1);
      if (end < 0) return null; // 引号不闭合: 视为坏行
      out.write(value.substring(i + 1, end));
      i = end + 1;
    } else if (c == ' ' || c == '\t') {
      break; // shlex 只取第一个词
    } else {
      out.write(c);
      i++;
    }
  }
  return out.toString();
}

/// <数据目录>/hub.json: 启动器写的运行时信息 (无密钥)。
class HubRuntimeState {
  const HubRuntimeState({required this.pid, required this.port, required this.instance});

  final int pid;
  final int port;
  final String instance;

  static HubRuntimeState? tryParse(String text) {
    try {
      final Object? data = jsonDecode(text);
      if (data is! Map<String, dynamic>) return null;
      final Object? pid = data['pid'];
      final Object? port = data['port'];
      final Object? instance = data['instance'];
      if (pid is! int || port is! int || port <= 0 || port > 65535) return null;
      return HubRuntimeState(pid: pid, port: port, instance: instance is String ? instance : '');
    } on FormatException {
      return null;
    }
  }
}

/// 内嵌 Hub 就绪后的连接信息, 只在内存里, 不写安全存储, 不显示给用户。
class EmbeddedHubCredentials {
  const EmbeddedHubCredentials({required this.hubUrl, required this.tenantKey, required this.tenantId});

  final String hubUrl;
  final String tenantKey;
  final String tenantId;

  @override
  String toString() => 'EmbeddedHubCredentials(tenantId: $tenantId)'; // 不含密钥
}

/// 安装目录与数据目录布局 (见 flutter-app/windows/build_hub_payload.ps1):
///   <安装目录>\hub\python\pythonw.exe          内嵌 CPython
///   <安装目录>\hub\fleet-kit\embedded_hub.py   启动器
///   %APPDATA%\Octopus\hub\                      旧版单账号数据目录
///   %APPDATA%\Octopus\accounts\<id>\hub\        多账号: 每账号一份
///                                               (见 account_profile.dart)
class EmbeddedHubPaths {
  const EmbeddedHubPaths({required this.hubDir, required this.dataDir, this.profile});

  final String hubDir;
  final String dataDir;

  /// 数据目录所属的账号档案; null = 旧版单账号布局。
  final AccountProfileId? profile;

  String get pythonw => '$hubDir\\python\\pythonw.exe';
  String get fleetKitDir => '$hubDir\\fleet-kit';
  String get launcher => '$fleetKitDir\\embedded_hub.py';
  String get keysFile => '$dataDir\\hub-keys.env';
  String get stateFile => '$dataDir\\hub.json';
  String get logDir => '$dataDir\\logs';
  String get logFile => '$logDir\\hub.log';

  bool get payloadPresent => File(pythonw).existsSync() && File(launcher).existsSync();

  /// 数据目录的预期根 (%APPDATA%\Octopus): 传给启动器做
  /// resolved 必须落在根内的复核 (F2 Python 侧)。路径里没有
  /// Octopus 组件 (开发/测试目录) 时退回数据目录的父目录。
  String get dataRoot {
    final String separator = dataDir.contains('\\') ? '\\' : '/';
    final List<String> parts = dataDir.split(separator);
    final int anchor = parts.lastIndexOf('Octopus');
    if (anchor >= 0) return parts.sublist(0, anchor + 1).join(separator);
    return parts.sublist(0, parts.length - 1).join(separator);
  }

  /// OCTOPUS_HUB_DIR 只给开发调试用 (flutter run 的 Debug 目录里没有载荷)。
  ///
  /// [profile] 给定时数据目录落在该账号自己的
  /// %APPDATA%\Octopus\accounts\<id>\hub, 与其他账号完全分开;
  /// 不给 (null) 时沿用旧版 %APPDATA%\Octopus\hub, 已装用户的
  /// 数据原地不动。两条路径不做自动迁移: 把旧数据搬进某个账号
  /// 目录必须由明确的迁移步骤决定归属, 不能猜。
  /// [environment] 只给测试注入 APPDATA / OCTOPUS_HUB_DIR。
  static EmbeddedHubPaths? resolve({
    AccountProfileId? profile,
    Map<String, String>? environment,
  }) {
    final Map<String, String> env = environment ?? Platform.environment;
    final String? rawAppData = env['APPDATA'];
    final String appData = (rawAppData ?? '').trim();
    if (appData.isEmpty || appData.contains('\x00')) return null;
    final String? override = env['OCTOPUS_HUB_DIR'];
    final String hubDir = override != null && override.trim().isNotEmpty
        ? override.trim()
        : '${File(Platform.resolvedExecutable).parent.path}\\hub';
    final String dataDir = profile == null
        ? '$appData\\Octopus\\hub'
        : AccountDataLayout(appDataDir: appData, profile: profile).hubDataDir;
    return EmbeddedHubPaths(hubDir: hubDir, dataDir: dataDir, profile: profile);
  }
}

enum EmbeddedHubPhase { idle, starting, ready, restarting, failed, stopped }

String embeddedHubPhaseLabel(EmbeddedHubPhase phase) => switch (phase) {
      EmbeddedHubPhase.idle => tr('未启动'),
      EmbeddedHubPhase.starting => tr('启动中'),
      EmbeddedHubPhase.ready => tr('运行中'),
      EmbeddedHubPhase.restarting => tr('重启中'),
      EmbeddedHubPhase.failed => tr('启动失败'),
      EmbeddedHubPhase.stopped => tr('已停止'),
    };

typedef HubProcessStarter = Future<Process> Function(
  String executable,
  List<String> arguments, {
  String? workingDirectory,
});

Future<Process> _startProcess(String executable, List<String> arguments, {String? workingDirectory}) =>
    Process.start(executable, arguments, workingDirectory: workingDirectory);

/// 内嵌 Hub 的进程生命周期:
/// - start(): 幂等。拉起 pythonw + embedded_hub.py, 等 hub.json (实例令牌匹配)
///   → /health → 带密钥 GET /agents 通过才算就绪。
/// - 启动器退出码 75 (数据目录锁被占 = 已有 Hub 在跑): 不重复启动, 接管它;
///   正在退出的旧 Hub 会在几秒内放锁, 期间重试。
/// - 就绪后子进程意外退出 / 接管的 Hub 失联: 自动重启一次并提示; 再次退出报错。
/// - stop(): 关 stdin (Hub 收到 EOF 优雅退出), 超时再强杀。App 被强杀时 Hub
///   也会因 stdin EOF / 父进程退出自行停止。
class EmbeddedHubController extends ChangeNotifier {
  EmbeddedHubController({
    EmbeddedHubPaths? Function()? resolvePaths,
    HubProcessStarter? starter,
    Dio? dio,
    this.startTimeout = const Duration(seconds: 90),
    this.pollInterval = const Duration(milliseconds: 250),
    this.stopTimeout = const Duration(seconds: 8),
    this.alreadyRunningWait = const Duration(seconds: 10),
    this.adoptedHealthInterval = const Duration(seconds: 5),
    this.embeddedDisabled = kEmbeddedHubDisabled,
  })  : _customResolvePaths = resolvePaths,
        _starter = starter ?? _startProcess,
        _dio = dio ??
            Dio(BaseOptions(
              connectTimeout: const Duration(seconds: 2),
              receiveTimeout: const Duration(seconds: 5),
            ));

  /// 测试注入的路径解析; 为空时按当前账号档案解析 (见 [switchProfile])。
  final EmbeddedHubPaths? Function()? _customResolvePaths;
  final HubProcessStarter _starter;

  EmbeddedHubPaths? _resolvePaths() =>
      _customResolvePaths?.call() ??
      EmbeddedHubPaths.resolve(profile: _profile);
  final Dio _dio;
  final Duration startTimeout;
  final Duration pollInterval;
  final Duration stopTimeout;
  final Duration alreadyRunningWait;
  final Duration adoptedHealthInterval;

  /// 当前连接方式; AuthStore.setHubMode 同步更新。
  HubMode mode = HubMode.embedded;

  /// 公开版关停内置 Hub 的门 (#409): 生产只在构造时由
  /// [kEmbeddedHubDisabled] 定值; 可写仅为测试模拟 define 开
  /// 后切账号。门下沉在 [_startOnce] 根层, start / restart /
  /// 自动重启 / switchProfile 所有启动路径同一道门。
  bool embeddedDisabled;

  EmbeddedHubPhase _phase = EmbeddedHubPhase.idle;
  EmbeddedHubCredentials? _credentials;
  EmbeddedHubPaths? _paths;

  /// 当前账号档案; null = 旧版单账号布局。切账号走 [switchProfile]。
  AccountProfileId? _profile;

  /// 当前会话期望的账号档案 (App 在登录变化时同步设置, 见
  /// [expectProfile])。与 [_profile] 不一致或切换进行中时,
  /// [credentials] 一律为 null: ApiClient / EventStream /
  /// AuthStore / 身份绑定全部经凭据取 Hub, 中央 gate 保证
  /// 新账号的流量与绑定落不到上一个账号的 Hub 上 (F1)。
  AccountProfileId? _expectedProfile;

  /// 进行中的切账号操作, 串行化并发切换, 防止两次切换交叉停/启。
  Future<void>? _switching;
  String? _error;
  String? _notice;
  Process? _process;
  Timer? _adoptedMonitor;
  Future<void>? _starting;
  bool _stopping = false;
  bool _autoRestartUsed = false;

  EmbeddedHubPhase get phase => _phase;

  /// 就绪凭据, 但只在 Hub 档案与当前会话期望档案一致且不在
  /// 切换中时才给。档案不一致时返回 null (fail-closed),
  /// 调用方按 Hub 未就绪处理, 不发请求、不绑身份。
  EmbeddedHubCredentials? get credentials =>
      (_profile == _expectedProfile && !isSwitchingProfile)
          ? _credentials
          : null;

  /// 该档案现在能不能用这个 Hub: 档案匹配 + 不在切换 + 就绪。
  bool isUsableFor(AccountProfileId active) =>
      _profile == active &&
      _expectedProfile == active &&
      !isSwitchingProfile &&
      _credentials != null &&
      _phase == EmbeddedHubPhase.ready;

  /// 同步当前会话期望的档案。登录 / 退出 / 切账号时 App 必须
  /// 在触发任何 Hub 使用之前调用, 旧 Hub 的凭据立即失效。
  void expectProfile(AccountProfileId? profile) {
    if (_expectedProfile == profile) return;
    _expectedProfile = profile;
    notifyListeners();
  }

  /// 当前账号档案; null = 旧版单账号布局。
  AccountProfileId? get profile => _profile;

  /// 是否正在切账号 (停旧 Hub / 换目录 / 起新 Hub 期间)。
  bool get isSwitchingProfile => _switching != null;
  String? get error => _error;
  String? get logFile => _paths?.logFile;
  String? get logDir => _paths?.logDir;

  /// 一次性提示 (如"已自动重启"), 取走即清。
  String? takeNotice() {
    final String? n = _notice;
    _notice = null;
    return n;
  }

  Future<void> start() async {
    // 公开版关停: 内置 Hub 永不启动 (入口亦隐藏)。
    if (embeddedDisabled) return;
    // 切账号期间不许抢跑: 等切换完成再按新档案的目录启动,
    // 免得请求落到上一个账号的 Hub / 数据目录上。
    final Future<void>? switching = _switching;
    if (switching != null) {
      try {
        await switching;
      } catch (_swE, _swSt) { logSwallowed('embedded_hub.dart', _swE, _swSt);
        // 上一次切换失败不堵本次启动 (M-switch-queue)。
      }
    }
    if (_phase == EmbeddedHubPhase.ready) return;
    await (_starting ??= _startOnce().whenComplete(() => _starting = null));
  }

  /// 切到另一个账号档案: 停掉当前 Hub, 清掉内存里的凭据与路径,
  /// 之后 start() 在新账号自己的数据目录里拉起 Hub。两个账号的
  /// 数据库 / 密钥 / 日志从此互不可见; 旧账号目录原样保留,
  /// 切回来数据还在。原来在跑 (ready/starting) 时切完自动在
  /// 新目录重启; 本来没跑则只换档案, 不擅自启动。
  /// 并发调用串行执行, 后到者等先到者完成再切。
  Future<void> switchProfile(AccountProfileId? next) {
    // 排队在抛错的切换之后也要跑 (minor): 前一个失败不堵死
    // 队列, 否则档案卡在旧值、gate fail-closed 无限启动页。
    final Future<void> run = (_switching ?? Future<void>.value()).then(
      (_) => _switchProfileOnce(next),
      onError: (Object _) => _switchProfileOnce(next),
    );
    // F4b: whenComplete 返回新 Future, 必须捕获它再比较,
    // 否则 identical 恒假, _switching 永不清、isSwitchingProfile
    // 恒为 true。
    late final Future<void> tracked;
    tracked = run.whenComplete(() {
      if (identical(_switching, tracked)) _switching = null;
    });
    _switching = tracked;
    return tracked;
  }

  Future<void> _switchProfileOnce(AccountProfileId? next) async {
    if (next == _profile) return;
    // failed 也算要重启 (minor): 旧账号 Hub 失败后切到新账号,
    // 应在新目录重新拉起, 不能停在无限启动页无重试。
    final bool wasRunning = _phase == EmbeddedHubPhase.ready ||
        _phase == EmbeddedHubPhase.starting ||
        _phase == EmbeddedHubPhase.restarting ||
        _phase == EmbeddedHubPhase.failed;
    await stop();
    final Future<void>? inFlight = _starting;
    if (inFlight != null) {
      try {
        await inFlight;
      } catch (_swE, _swSt) { logSwallowed('embedded_hub.dart', _swE, _swSt);
        // 被 stop 打断的旧启动失败不阻止换档案。
      }
    }
    _profile = next;
    _paths = null;
    _credentials = null;
    _error = null;
    _autoRestartUsed = false;
    notifyListeners();
    if (wasRunning && mode == HubMode.embedded) {
      await (_starting ??= _startOnce().whenComplete(() => _starting = null));
    }
  }

  /// 手动重启 (设置 > 高级设置 / 错误页"重试"): 重置自动重启额度。
  Future<void> restart() async {
    _autoRestartUsed = false;
    await stop();
    final Future<void>? inFlight = _starting;
    if (inFlight != null) await inFlight; // 让被 stop() 打断的那次启动先收尾
    await start();
  }

  Future<void> stop() async {
    _stopping = true;
    _adoptedMonitor?.cancel();
    _adoptedMonitor = null;
    final Process? process = _process;
    if (process != null) {
      try {
        await process.stdin.close();
      } catch (_swE, _swSt) { logSwallowed('embedded_hub.dart', _swE, _swSt);
        // 管道已断: Hub 已经在退出。
      }
      await process.exitCode.timeout(stopTimeout, onTimeout: () {
        process.kill();
        return -1;
      });
    }
    _process = null;
    _credentials = null;
    if (_phase != EmbeddedHubPhase.idle) _setPhase(EmbeddedHubPhase.stopped);
  }

  Future<void> _startOnce() async {
    // #409 门下沉根层: _starter 唯一调用点在此函数内,
    // _switchProfileOnce 直调本函数也过同一道门, 公开版
    // (define 开) 任何入口都不 spawn 内置 Hub。
    if (embeddedDisabled) return;
    _stopping = false;
    _error = null;
    _setPhase(_credentials == null ? EmbeddedHubPhase.starting : EmbeddedHubPhase.restarting);
    final EmbeddedHubPaths? paths = _paths ??= _resolvePaths();
    if (paths == null) {
      _fail(tr('无法确定应用数据目录 (APPDATA 未设置)。'));
      return;
    }
    if (!paths.payloadPresent) {
      _fail(tr('未找到内置 Hub 组件, 请重新安装 Octopus。'));
      return;
    }
    // F2: 启动前逐组件查链接 (Octopus/accounts 到账号 hub),
    // 有链接拒启报错, 不跟随到别的账号目录。Python 启动器
    // 再以 --expected-root 复核 resolved 落点。
    if (await hasLinkInOctopusChain(paths.dataDir) ||
        await hasLinkInHubInternalFiles(paths.dataDir)) {
      _fail(tr('账号数据目录包含链接, 已拒绝启动本地 Hub, 请移除链接后重试。'));
      return;
    }

    final DateTime deadline = DateTime.now().add(startTimeout);
    final DateTime adoptDeadline = DateTime.now().add(alreadyRunningWait);
    spawn:
    while (!_stopping) {
      final String instance = _newInstanceToken();
      final Process process;
      try {
        process = await _starter(
          paths.pythonw,
          <String>[
            '-B', '-X', 'utf8', paths.launcher,
            '--data-dir', paths.dataDir,
            '--expected-root', paths.dataRoot,
            '--parent-pid', '$pid',
            '--instance', instance,
            '--stop-on-stdin-eof',
          ],
          workingDirectory: paths.fleetKitDir,
        );
      } on ProcessException catch (e) {
        _fail(trf('无法启动本地 Hub: {0}', <Object?>[e.message]));
        return;
      }
      if (_stopping) {
        // 拉起期间 stop() 已经返回: 关掉 stdin, 新进程收到 EOF 自行退出。
        unawaited(process.stdin.close().catchError((Object _) {}));
        return;
      }
      // Hub 自己写日志文件; 管道只需排空, 否则缓冲区写满会卡住子进程。
      unawaited(process.stdout.drain<void>().catchError((Object _) {}));
      unawaited(process.stderr.drain<void>().catchError((Object _) {}));
      _process = process;
      int? exited;
      unawaited(process.exitCode.then((int code) {
        exited = code;
        _onProcessExit(process, code);
      }));

      while (!_stopping) {
        final int? code = exited;
        if (code != null) {
          if (code == kHubExitAlreadyRunning) {
            final EmbeddedHubCredentials? existing = await _probeExisting(paths);
            if (existing != null) {
              _adopt(existing);
              return;
            }
            if (DateTime.now().isAfter(adoptDeadline)) {
              _fail(trf('已有本地 Hub 占用数据目录但无法连接, 请稍后重试。\n日志: {0}', <Object?>[paths.logFile]));
              return;
            }
            await Future<void>.delayed(pollInterval * 2);
            continue spawn; // 旧 Hub 可能正在退出: 等它放锁后重新拉起
          }
          _fail(trf('本地 Hub 启动失败 (退出码 {0})。\n日志: {1}', <Object?>[code, paths.logFile]));
          return;
        }
        final HubRuntimeState? state = await _readState(paths);
        if (state != null && state.instance == instance) {
          final EmbeddedHubCredentials? creds = await _verify(paths, state.port);
          if (creds != null) {
            _credentials = creds;
            _error = null;
            _setPhase(EmbeddedHubPhase.ready);
            return;
          }
        }
        if (DateTime.now().isAfter(deadline)) {
          process.kill();
          _fail(trf('本地 Hub 启动超时。\n日志: {0}', <Object?>[paths.logFile]));
          return;
        }
        await Future<void>.delayed(pollInterval);
      }
    }
  }

  void _adopt(EmbeddedHubCredentials creds) {
    _process = null; // 不是我们拉起的进程: 不杀它, 只盯健康状态
    _credentials = creds;
    _error = null;
    _setPhase(EmbeddedHubPhase.ready);
    int failures = 0;
    _adoptedMonitor?.cancel();
    _adoptedMonitor = Timer.periodic(adoptedHealthInterval, (Timer timer) async {
      if (_stopping || _process != null || _phase != EmbeddedHubPhase.ready) {
        timer.cancel();
        return;
      }
      try {
        await _dio.get<dynamic>('${creds.hubUrl}/health');
        failures = 0;
      } on DioException {
        if (++failures >= 2) {
          timer.cancel();
          _handleUnexpectedExit(tr('连接中断'));
        }
      }
    });
  }

  void _onProcessExit(Process process, int code) {
    if (!identical(process, _process)) return;
    _process = null;
    if (_stopping) return; // stop() 收尾
    if (_phase != EmbeddedHubPhase.ready) return; // 启动阶段的退出由 _startOnce 处理
    _handleUnexpectedExit(trf('退出码 {0}', <Object?>[code]));
  }

  void _handleUnexpectedExit(String detail) {
    if (_autoRestartUsed) {
      _fail(trf('本地 Hub 再次意外退出 ({0})。可在 设置 > 高级设置 中重启。\n日志: {1}', <Object?>[detail, _paths?.logFile ?? '-']));
      return;
    }
    _autoRestartUsed = true;
    _notice = trf('本地 Hub 意外退出 ({0}), 正在自动重启…', <Object?>[detail]);
    _setPhase(EmbeddedHubPhase.restarting);
    unawaited(start().then((_) {
      if (_phase == EmbeddedHubPhase.ready) {
        _notice = tr('本地 Hub 已自动重启');
        notifyListeners();
      }
    }));
  }

  Future<HubRuntimeState?> _readState(EmbeddedHubPaths paths) async {
    try {
      final File f = File(paths.stateFile);
      if (!await f.exists()) return null;
      return HubRuntimeState.tryParse(await f.readAsString());
    } on FileSystemException {
      return null; // 启动器正在原子替换
    }
  }

  Future<EmbeddedHubCredentials?> _probeExisting(EmbeddedHubPaths paths) async {
    final HubRuntimeState? state = await _readState(paths);
    return state == null ? null : _verify(paths, state.port);
  }

  /// /health 无鉴权, 端口上也可能是别人的服务: 再用本机密钥读一次 /agents,
  /// 200 才说明是我们自己的 Hub。
  Future<EmbeddedHubCredentials?> _verify(EmbeddedHubPaths paths, int port) async {
    final String url = 'http://127.0.0.1:$port';
    try {
      final Response<dynamic> health = await _dio.get<dynamic>('$url/health');
      final dynamic body = health.data;
      if (body is! Map || body['status'] != 'ok') return null;
      final String? key = await _readTenantKey(paths);
      if (key == null) return null;
      await _dio.get<dynamic>(
        '$url/agents',
        options: Options(headers: <String, String>{'X-API-Key': key}),
      );
      return EmbeddedHubCredentials(hubUrl: url, tenantKey: key, tenantId: kEmbeddedTenantId);
    } on DioException {
      return null;
    }
  }

  Future<String?> _readTenantKey(EmbeddedHubPaths paths) async {
    try {
      final String text = await File(paths.keysFile).readAsString();
      final String? key = parseExportLines(text)['FLEET_API_KEY'];
      return key != null && key.length >= 24 ? key : null;
    } on FileSystemException {
      return null;
    }
  }

  void _fail(String message) {
    _error = message;
    _setPhase(EmbeddedHubPhase.failed);
  }

  void _setPhase(EmbeddedHubPhase phase) {
    _phase = phase;
    notifyListeners();
  }

  static String _newInstanceToken() {
    final Random rng = Random.secure();
    return List<int>.generate(16, (_) => rng.nextInt(256))
        .map((int b) => b.toRadixString(16).padLeft(2, '0'))
        .join();
  }
}

/// 全应用唯一的内嵌 Hub (与 main.dart 的 appPrefs 一样是全局单例)。
final EmbeddedHubController embeddedHub = EmbeddedHubController();
