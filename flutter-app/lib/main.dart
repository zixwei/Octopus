import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:dio/dio.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:screen_retriever/screen_retriever.dart';
import 'package:window_manager/window_manager.dart';

import 'core/api_client.dart';
import 'core/billing_purchase.dart';
import 'core/account_profile.dart';
import 'core/auth_store.dart';
import 'core/badge_refresh.dart';
import 'core/connect_instruction.dart';
import 'core/connectable_agents.dart';
import 'core/embedded_hub.dart';
import 'core/errors.dart';
import 'core/event_stream.dart';
import 'core/identity_binding.dart';
import 'core/login_controller.dart';
import 'core/models.dart';
import 'core/subscription_status.dart';
import 'core/vendor_logos.dart';
import 'core/thin_client.dart';
import 'core/tunnel.dart';
import 'core/window_bounds.dart';
import 'pages/agents_page.dart';
import 'pages/approvals_page.dart';
import 'pages/login_page.dart';
import 'pages/search_page.dart';
import 'pages/ledger_page.dart';
import 'pages/skillpedia_page.dart';
import 'pages/workspace_hubs.dart';
import 'theme/app_theme.dart';
import 'widgets/app_top_bar.dart';
import 'widgets/lazy_keep_alive_stack.dart';
import 'widgets/nav_badge.dart';
import 'widgets/password_field.dart';
import 'widgets/window_controls.dart';
import 'core/l10n.dart';
import 'core/app_log.dart';

final GlobalKey<ScaffoldMessengerState> rootScaffoldMessengerKey =
    GlobalKey<ScaffoldMessengerState>();

/// 全局错误提示, 供任意位置调用。
void showGlobalError(String message) {
  final ScaffoldMessengerState? messenger =
      rootScaffoldMessengerKey.currentState;
  messenger?.showSnackBar(SnackBar(content: Text(message)));
}

/// 当前版本: 与 pubspec.yaml 的 version 一致 (本补丁不改版本号)。
const String kAppVersion = String.fromEnvironment(
  'APP_VERSION',
  defaultValue: '0.1.0',
);

/// 版本清单 URL (Windows 与 Chrome 共用, §4.12 / §9 第 4 条)。
/// 清单尚未建立: 留空 = "未找到版本清单"; xuse 建好后只改这一处。
const String kUpdateManifestUrl = 'https://raw.githubusercontent.com/zixwei/Octopus/main/update-manifest.json';

/// raw 域不可达/503 时的清单备用源 (jsDelivr 镜像同一文件)。
/// 只在主源失败时用; 版本比较防降级, 安装包仍由清单 sha256 校验。
const String kUpdateManifestFallbackUrl =
    'https://cdn.jsdelivr.net/gh/zixwei/Octopus@main/update-manifest.json';

/// 设置面板各组 (§4.6) 的默认值, 键名与 Chrome storage.js 的 DEFAULT_PREFS 一致。
const Map<String, dynamic> kDefaultPrefs = <String, dynamic>{
  'language': 'zh-CN',
  'timeFormat': '24h',
  'timezone': 'America/New_York',
  'theme': 'dark',
  'glass': true,
  'reduceMotion': false,
  'compactList': false,
  'permReadFiles': true,
  'permApproveCommands': true,
  'permNetwork': true,
  'permLocation': false,
  'permDiagnostics': false,
  'notifyNewApprovals': true,
  'notifyTaskCompleted': true,
  'notifyOnlyWhenIdle': false,
  'displayName': '',
  'startPage': 'agents',
  'restoreLastSession': true,
  'desktopNotifications': true,
  'sound': false,
  'autoUpdate': true,
  'remoteTunnel': false,
};

/// 类型安全读字符串偏好: 非字符串 (坏存储/旧版本写错类型) 一律
/// 回退空串, 不抛 TypeError。主壳顶栏与设置页共用。
String prefString(Map<String, dynamic> prefs, String key) {
  final dynamic v = prefs[key];
  return v is String ? v : '';
}

/// 设置真实存取 (flutter_secure_storage), 与凭据分键。
class PrefsStore {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _key = 'app_prefs';
  static const String _keyPendingInstaller = 'pending_installer';
  static const String _keyPendingInstallerVersion = 'pending_installer_version';
  static const String _keyPendingInstallerSha256 = 'pending_installer_sha256';
  static const String _keyLastLaunchedUpdate = 'last_launched_update_version';
  static const String _keyLastLaunchedUpdateAt = 'last_launched_update_at';
  static const String _keyLastUpdateError = 'last_update_error';
  static const String _keyWindowBounds = 'window_bounds';

  static Future<Map<String, dynamic>> read() async {
    final Map<String, dynamic> out = Map<String, dynamic>.of(kDefaultPrefs);
    try {
      final String? raw = await _storage.read(key: _key);
      if (raw != null && raw.isNotEmpty) {
        final dynamic decoded = jsonDecode(raw);
        if (decoded is Map) {
          // 类型过滤: 存储被写坏 (如 displayName 存成数字/数组/对象)
          // 时只接受与默认值同类型的值, 其余保留默认。否则主壳每帧
          // build 里的 `as String?` 铸造会抛 TypeError 崩整个界面。
          decoded.forEach((dynamic k, dynamic v) {
            final String key = k.toString();
            final dynamic fallback = kDefaultPrefs[key];
            if (fallback == null || v.runtimeType == fallback.runtimeType) {
              out[key] = v;
            }
          });
        }
      }
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 损坏按默认值处理。
    }
    return out;
  }

  static Future<void> write(Map<String, dynamic> prefs) =>
      _storage.write(key: _key, value: jsonEncode(prefs));

  static Future<String?> readPendingInstaller() async {
    try {
      return await _storage.read(key: _keyPendingInstaller);
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      return null;
    }
  }

  static Future<void> writePendingInstaller(String? path,
      [String? version, String? sha256]) async {
    if (path == null) {
      await clearPendingInstaller();
      return;
    }
    await _storage.write(key: _keyPendingInstaller, value: path);
    if (version != null) {
      await _storage.write(key: _keyPendingInstallerVersion, value: version);
    }
    if (sha256 != null) {
      await _storage.write(
          key: _keyPendingInstallerSha256, value: sha256.toLowerCase());
    } else {
      await _storage.delete(key: _keyPendingInstallerSha256);
    }
  }

  static Future<void> clearPendingInstaller() async {
    await _storage.delete(key: _keyPendingInstaller);
    await _storage.delete(key: _keyPendingInstallerVersion);
    await _storage.delete(key: _keyPendingInstallerSha256);
  }

  static Future<String?> readPendingInstallerVersion() =>
      _storage.read(key: _keyPendingInstallerVersion);

  static Future<String?> readPendingInstallerSha256() async {
    try {
      return await _storage.read(key: _keyPendingInstallerSha256);
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      return null;
    }
  }

  static Future<void> markUpdateLaunched(String version) async {
    await _storage.write(key: _keyLastLaunchedUpdate, value: version);
    await _storage.write(
        key: _keyLastLaunchedUpdateAt,
        value: DateTime.now().toUtc().toIso8601String());
  }

  static Future<bool> wasUpdateLaunched(String version) async =>
      await _storage.read(key: _keyLastLaunchedUpdate) == version;

  /// 上次拉起安装器的版本与时间 (#jfkinx): 安装没成时靠它决定多久后
  /// 自动重试, 不再像旧逻辑那样同版本永久不再自动下载。
  static Future<({String? version, DateTime? at})> readLastUpdateLaunch() async {
    try {
      final String? version = await _storage.read(key: _keyLastLaunchedUpdate);
      final String? at = await _storage.read(key: _keyLastLaunchedUpdateAt);
      return (version: version, at: at == null ? null : DateTime.tryParse(at));
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      return (version: null, at: null);
    }
  }

  /// 启动时 pending 安装失败的原因, 主壳读到后提示一次再清掉,
  /// 不再静默吞错 (#jfkinx)。
  static Future<void> writeLastUpdateError(String message) =>
      _storage.write(key: _keyLastUpdateError, value: message);

  static Future<String?> takeLastUpdateError() async {
    try {
      final String? v = await _storage.read(key: _keyLastUpdateError);
      if (v != null) await _storage.delete(key: _keyLastUpdateError);
      return v;
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      return null;
    }
  }

  static Future<WindowBounds?> readWindowBounds() async {
    try {
      return WindowBounds.decode(await _storage.read(key: _keyWindowBounds));
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      return null;
    }
  }

  static Future<void> writeWindowBounds(WindowBounds bounds) =>
      _storage.write(key: _keyWindowBounds, value: bounds.encode());
}

/// 原生窗口边框跟随应用主题, 不跟 Windows 系统主题: 系统浅色 + 应用深色
/// 时旧逻辑把 8px 缩放边框涂白, 左右两条白边。通道在 runner 里实现,
/// 测试/非 Windows 环境没有实现时静默跳过。
const MethodChannel _windowFrameChannel =
    MethodChannel('octopus/window_frame');
bool? _lastFrameDark;

void syncWindowFrameTheme(bool dark) {
  if (_lastFrameDark == dark) return;
  _lastFrameDark = dark;
  () async {
    try {
      await _windowFrameChannel.invokeMethod<void>('setDark', dark);
      await windowManager.setBackgroundColor(
          dark ? AppColors.darkBackground : AppColors.lightBackground);
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 无原生实现 (测试) 不影响界面; 清掉标记, 下次 build 再试,
      // 免得通道瞬时失败后边框颜色永远停在旧值。
      if (_lastFrameDark == dark) _lastFrameDark = null;
    }
  }();
}

/// 读上次窗口位置并按当前显示器可见区校验: 第二屏拔掉后坐标落在不存在的
/// 屏上时钳回主屏内, 不让窗口恢复到屏幕外。拿不到显示器信息时回退 null
/// (默认 16:9 居中), 同样不冒开到屏外的险。
Future<WindowBounds?> readValidatedWindowBounds() async {
  final WindowBounds? saved = await PrefsStore.readWindowBounds();
  if (saved == null) return null;
  Rect visibleAreaOf(Display display) => Rect.fromLTWH(
        display.visiblePosition?.dx ?? 0,
        display.visiblePosition?.dy ?? 0,
        display.visibleSize?.width ?? display.size.width,
        display.visibleSize?.height ?? display.size.height,
      );
  try {
    final List<Rect> areas =
        (await screenRetriever.getAllDisplays()).map(visibleAreaOf).toList();
    Rect? primaryArea;
    try {
      primaryArea = visibleAreaOf(await screenRetriever.getPrimaryDisplay());
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 主屏拿不到就钳进第一块可见区 (clampToVisibleAreas 内回退)。
    }
    return saved.clampToVisibleAreas(areas, primaryArea: primaryArea);
  } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
    return null;
  }
}

/// 记住窗口尺寸/位置/最大化, 下次启动恢复; 最大化时保留还原尺寸。
class _RememberWindowBounds with WindowListener {
  _RememberWindowBounds(this._lastNormal);

  Rect? _lastNormal;
  Timer? _debounce;

  void _schedule() {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 500), _save);
  }

  Future<void> _save() async {
    try {
      if (await windowManager.isMinimized() ||
          await windowManager.isFullScreen()) {
        return;
      }
      final bool maximized = await windowManager.isMaximized();
      if (!maximized) {
        _lastNormal = await windowManager.getBounds();
      }
      final Rect? rect = _lastNormal;
      if (rect == null) return;
      await PrefsStore.writeWindowBounds(
          WindowBounds(rect: rect, maximized: maximized));
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 存不上不影响使用, 下次回退默认尺寸。
    }
  }

  @override
  void onWindowResized() => _schedule();

  @override
  void onWindowMoved() => _schedule();

  @override
  void onWindowMaximize() => _schedule();

  @override
  void onWindowUnmaximize() => _schedule();
}

final ValueNotifier<Map<String, dynamic>> appPrefs =
    ValueNotifier<Map<String, dynamic>>(Map<String, dynamic>.of(kDefaultPrefs));

/// 先改内存再写存储; 写入失败时把该键恢复成旧值并抛出, 由调用方提示。
Future<void> updatePref(String key, dynamic value) async {
  final bool hadOld = appPrefs.value.containsKey(key);
  final dynamic old = appPrefs.value[key];
  final Map<String, dynamic> next = Map<String, dynamic>.of(appPrefs.value)
    ..[key] = value;
  appPrefs.value = next;
  if (key == 'language') appLanguage.value = value as String;
  try {
    await PrefsStore.write(next);
  } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
    final Map<String, dynamic> restored = Map<String, dynamic>.of(appPrefs.value);
    if (hadOld) {
      restored[key] = old;
    } else {
      restored.remove(key);
    }
    appPrefs.value = restored;
    if (key == 'language') {
      appLanguage.value = restored['language'] as String? ?? 'zh-CN';
    }
    rethrow;
  }
}

final FlutterLocalNotificationsPlugin notifications =
    FlutterLocalNotificationsPlugin();

/// 点系统通知跳批准页: 主壳监听这个通知器。
final ValueNotifier<int?> notificationNavTarget = ValueNotifier<int?>(null);

/// 首启登录 (docs/google-login.md): 全局一个, 用法同 embeddedHub。
/// Client ID / Secret 只从 assets/oauth_config.json 读, 代码里没有任何密钥。
final LoginController loginController = sharedLoginController;

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await windowManager.ensureInitialized();
  // 关窗 (标题栏 ×、Alt+F4、安装器 / 系统要求关闭) 先停内置 Hub 再退出。
  await windowManager.setPreventClose(true);
  windowManager.addListener(_StopHubOnClose());
  appPrefs.value = await PrefsStore.read();
  appLanguage.value =
      appPrefs.value['language'] == 'en' ? 'en' : 'zh-CN';
  // F5: 上次程序内升级安装失败的哨兵转存 last_update_error,
  // 主壳读到后显示一次再清 (takeLastUpdateError); 哨兵本身读完即删。
  final String? sentinelError = await takeUpdateErrorSentinel();
  if (sentinelError != null) {
    await PrefsStore.writeLastUpdateError(sentinelError);
  }
  // 自动更新: 上次已下载好的安装包, 本次启动时安装 (§4.12 "重启时安装")。
  final String? pending = await PrefsStore.readPendingInstaller();
  final String? pendingVersion =
      await PrefsStore.readPendingInstallerVersion();
  final String? pendingSha256 =
      await PrefsStore.readPendingInstallerSha256();
  if (pending != null && pending.isNotEmpty) {
    final bool newer = pendingVersion == null || pendingVersion.isEmpty
        ? true
        : UpdateService.compareVersions(pendingVersion, kAppVersion) > 0;
    if (!newer) {
      await PrefsStore.clearPendingInstaller();
    } else if (!File(pending).existsSync()) {
      await PrefsStore.clearPendingInstaller();
      await PrefsStore.writeLastUpdateError(
          tr('已下载的更新包不见了 (可能被清理软件删掉), 请在设置里重新检查更新'));
    } else if (await installerSha256Error(File(pending), pendingSha256) !=
        null) {
      // 下载后到重启前文件可能被替换: 启动复验哈希, 不一致/
      // 缺失/格式错一律删文件清 pending, 不 launch (fail-closed)。
      try {
        await File(pending).delete();
      } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
      await PrefsStore.clearPendingInstaller();
      await PrefsStore.writeLastUpdateError(
          tr('已下载的更新包哈希校验失败, 已删除, 请在设置里重新检查更新'));
    } else {
      try {
        if (pendingVersion != null && pendingVersion.isNotEmpty) {
          await PrefsStore.markUpdateLaunched(pendingVersion);
        }
        // 等本进程退出、AppMutex 释放后再起安装器 (#jfkinx 根因):
        // 旧逻辑先起安装器再 exit, 安装器查到互斥体还在就静默退出。
        await launchInstallerAfterExit(pending);
        await PrefsStore.clearPendingInstaller();
        exit(0);
      } catch (e) {
        // 不清 pending: 下次启动重试; 原因记下来由主壳提示, 不静默。
        await PrefsStore.writeLastUpdateError(trf('启动更新安装包失败: {0}, 下次启动会重试', <Object?>[e]));
      }
    }
  }
  try {
    await notifications.initialize(
      settings: const InitializationSettings(
        // 暂定: appUserModelId / guid 需与 MSIX/安装器身份一致, 待 xuse 核定。
        windows: WindowsInitializationSettings(
          appName: 'Octopus',
          appUserModelId: 'AgentFleet.Desktop',
          guid: '6f1c2a8e-3b4d-4e5f-9a7b-1c2d3e4f5a6b',
        ),
      ),
      onDidReceiveNotificationResponse: (NotificationResponse r) async {
        if (r.payload == 'approvals') notificationNavTarget.value = 2;
        await windowManager.show();
        await windowManager.focus();
      },
    );
  } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
    // 通知通道不可用不影响主流程。
  }
  // 默认 16:9 (1280x720); 有上次尺寸/位置就恢复, 最大化状态一并恢复。
  final WindowBounds? savedBounds = await readValidatedWindowBounds();
  windowManager.addListener(_RememberWindowBounds(savedBounds?.rect));
  final WindowOptions windowOptions = WindowOptions(
    // 窗口底色与深色界面底色一致, 消除边缘白线 (含 DPI 缩放 1px 缝)。
    backgroundColor: AppColors.darkBackground,
    size: savedBounds?.rect.size ?? kDefaultWindowSize,
    minimumSize: kMinimumWindowSize,
    title: 'Octopus',
    center: savedBounds == null,
    // 不用 TitleBarStyle.hidden: window_manager 插件在 hidden 模式下
    // 故意保留左右下各 8px 非客户区边框 (给缩放用), DWM 按 Windows
    // 系统主题涂色, 系统浅色时就是左右两条白边, 且插件的窗口过程
    // delegate 先于 runner 处理 WM_NCCALCSIZE, 原生侧改客户区根本
    // 轮不到执行 (前两轮修复无效的根因)。改走 setAsFrameless:
    // 插件让客户区等于整窗, 缩放靠 runner 的 WM_NCHITTEST 手动边缘,
    // 拖动靠顶栏 DragToMoveArea, 自绘标题栏 (§4.1 / §4.9) 不变。
  );
  await windowManager.waitUntilReadyToShow(windowOptions, () async {
    await windowManager.setAsFrameless();
    if (savedBounds != null) {
      await windowManager.setPosition(savedBounds.rect.topLeft);
      if (savedBounds.maximized) {
        await windowManager.maximize();
      }
    }
    await windowManager.show();
    await windowManager.focus();
  });
  // 读本地登录记录 (只读安全存储, 不连 Google): 已登录 / 已选本地使用则不弹登录页。
  await loginController.restore();
  runApp(const ProviderScope(child: AgentFleetApp()));
}

/// 窗口关闭时停掉内置 Hub 子进程, 再销毁窗口 (main.cpp: 关窗即退出)。
class _StopHubOnClose with WindowListener {
  bool _closing = false;

  @override
  void onWindowClose() async {
    if (_closing) return;
    _closing = true;
    try {
      await tunnel.stop();
      await embeddedHub.stop();
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 停不掉也要退出: Hub 会因 stdin EOF / 父进程退出自行停止。
    }
    await windowManager.destroy();
  }
}

class AgentFleetApp extends StatelessWidget {
  const AgentFleetApp({super.key});

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<Map<String, dynamic>>(
      valueListenable: appPrefs,
      builder: (BuildContext context, Map<String, dynamic> prefs, _) {
        final String theme = prefs['theme'] as String? ?? 'dark';
        return MaterialApp(
          title: 'Octopus',
          debugShowCheckedModeBanner: false,
          // 仅适配简体中文与英文: 显式传 zh-Hans-CN 给 Skia/DirectWrite 排版器,
          // 防止 Windows 非中文区域下共享汉字落到日文或繁体字形。
          locale: prefs['language'] == 'en'
              ? const Locale('en', 'US')
              : const Locale.fromSubtags(
                  languageCode: 'zh',
                  scriptCode: 'Hans',
                  countryCode: 'CN',
                ),
          supportedLocales: const <Locale>[
            Locale.fromSubtags(
              languageCode: 'zh',
              scriptCode: 'Hans',
              countryCode: 'CN',
            ),
            Locale('en', 'US'),
          ],
          localizationsDelegates: const <LocalizationsDelegate<dynamic>>[
            _ZhHansMaterialLocalizationsDelegate(),
            _ZhHansCupertinoLocalizationsDelegate(),
            _ZhHansWidgetsLocalizationsDelegate(),
          ],
          scaffoldMessengerKey: rootScaffoldMessengerKey,
          theme: AppTheme.light,
          darkTheme: AppTheme.dark,
          themeMode: theme == 'system'
              ? ThemeMode.system
              : theme == 'light'
                  ? ThemeMode.light
                  : ThemeMode.dark,
          builder: (BuildContext context, Widget? child) {
            // 边框跟应用主题走: 深色界面配深色边框, 不管系统是浅是深。
            // 必须在 MaterialApp.builder 里同步: 这里的 context 已在
            // MediaQuery/Theme 之下, Theme.brightness 已按
            // light/dark/system 解析完 (含系统亮度实时翻转)。在
            // MaterialApp 之上取 MediaQuery.of 必抛 FlutterError,
            // theme=system 时首帧即崩且持久化后无法自救 (wuse 复核 B1)。
            syncWindowFrameTheme(
                Theme.of(context).brightness == Brightness.dark);
            return GlassScope(
              glass: prefs['glass'] != false,
              reduceMotion: prefs['reduceMotion'] == true,
              compact: prefs['compactList'] == true,
              // 无边框窗口: 最小化/最大化/关闭以覆盖层固定右上角,
              // 登录、启动、报错等无标题栏页面也有关窗按钮。
              // WindowControls 的 Tooltip 需要 Overlay 祖先; builder 层
              // 在 Navigator 之外, 须自带一个 Overlay, 否则首帧断言抛错。
              child: Stack(
                children: <Widget>[
                  // 统一背景只画这一处: 全窗底色渐变 + 光晕, 顶栏/
                  // 侧栏/内容区都透明叠在上面, 不再深浅两截硬切。
                  const Positioned.fill(child: _AuroraBackground()),
                  child ?? const SizedBox.shrink(),
                  Positioned(
                    top: 0,
                    right: 0,
                    width: WindowControls.totalWidth,
                    height: WindowControls.height,
                    child: Overlay(
                      initialEntries: <OverlayEntry>[
                        OverlayEntry(
                          builder: (BuildContext context) =>
                              const WindowControls(),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            );
          },
          home: const RootGate(),
        );
      },
    );
  }
}

/// 启动门: 默认 (内嵌) 先拉起本机内置 Hub, 就绪后直接进主壳, 用户不填任何
/// 连接信息; 远程模式 (高级设置) 沿用原来的"有凭据进主壳, 否则进连接表单"。
class RootGate extends ConsumerStatefulWidget {
  const RootGate({super.key});

  @override
  ConsumerState<RootGate> createState() => _RootGateState();
}

class _RootGateState extends ConsumerState<RootGate> {
  bool _loading = true;
  bool _hasCredentials = false;
  HubMode _mode = HubMode.embedded;

  /// Remote config lost/unreadable after update: show recovery,
  /// never silently start the empty embedded Hub.
  HubModeResolution? _configLost;

  /// 本次运行已同步过绑定的身份 (account_ref_hash), 避免每次重建都请求 Hub。
  String? _identitySyncedFor;

  /// 上次见到的活跃档案; 档案一变就重置绑定同步标记 (F1),
  /// 新账号必须在自己的 Hub 上重新绑定, 不能被旧标记抑制。
  AccountProfileId? _lastSeenProfile;

  /// 旧数据认领被推迟 (搬移失败/链接/标记损坏): Hub 保持
  /// 停机, 界面给重试入口, 不在旧目录以新身份重启 (F1)。
  bool _hubProfileDeferred = false;

  @override
  void initState() {
    super.initState();
    embeddedHub.addListener(_onEmbeddedHubChanged);
    loginController.addListener(_onLoginChanged);
    loginController.onIdentityReady = _bindIdentity;
    _bootstrap();
  }

  @override
  void dispose() {
    embeddedHub.removeListener(_onEmbeddedHubChanged);
    loginController.removeListener(_onLoginChanged);
    loginController.onIdentityReady = null;
    super.dispose();
  }

  void _onEmbeddedHubChanged() {
    // 远程连接开关开着时, Hub 一就绪 (含自动重启后) 就对账拉起隧道。
    // 旧逻辑只在启动 then 里拉一次, Hub 当时没就绪/后来重启就再没人拉,
    // 开关开着状态却"已关闭" (真机 0.1.15)。
    // F1: 档案不一致/切换中不拉隧道, 隧道不能指向旧账号 Hub。
    if (embeddedHub.isUsableFor(loginController.activeProfile) &&
        appPrefs.value['remoteTunnel'] == true &&
        (tunnel.phase == TunnelPhase.off ||
            tunnel.phase == TunnelPhase.failed)) {
      unawaited(tunnel.ensureStarted());
    }
    if (mounted) setState(() {});
  }

  void _onLoginChanged() {
    final AccountProfileId active = loginController.activeProfile;
    if (_lastSeenProfile != active) {
      _lastSeenProfile = active;
      _identitySyncedFor = null; // 档案变了: 必须在新 Hub 重绑。
    }
    if (!loginController.isSignedIn) _identitySyncedFor = null;
    // F1: 先同步期望档案, 旧 Hub 凭据立即失效, 并发触发的
    // syncIdentity / API / SSE 流量落不到上一个账号的 Hub。
    embeddedHub.expectProfile(active);
    // 多账号隔离: 登录 / 退出 / 切账号后, 内嵌 Hub 换到该账号
    // 自己的数据目录, 上一个账号的单聊与数据不串台。
    unawaited(_applyAccountProfile());
    if (mounted) setState(() {});
  }

  bool _applyingProfile = false;
  bool _profileApplyPending = false;

  /// 把内嵌 Hub 切到当前活跃账号档案的数据目录。切换前停 Hub
  /// 并认领旧版单账号数据 (首次启用时整目录搬进属主账号目录,
  /// 归属首次记录后不可重归属)。认领被推迟 (搬移失败 / 路径
  /// 含链接 / 归属标记损坏) 时 Hub 保持停机并给重试入口,
  /// 绝不在旧目录以新账号身份重启写数据 (F1); 旧数据属于
  /// 别的账号时原样保留, 本账号在自己目录启动。
  Future<void> _applyAccountProfile() async {
    if (_applyingProfile) {
      _profileApplyPending = true;
      return;
    }
    _applyingProfile = true;
    try {
      do {
        _profileApplyPending = false;
        final AccountProfileId target = loginController.activeProfile;
        embeddedHub.expectProfile(target);
        if (target == embeddedHub.profile && !_hubProfileDeferred) {
          if (_profileApplyPending) continue;
          break;
        }
        // failed 也要在新账号目录重试启动 (minor), 不能切完
        // 账号停在无限启动页。
        final bool wasRunning =
            embeddedHub.phase == EmbeddedHubPhase.ready ||
                embeddedHub.phase == EmbeddedHubPhase.starting ||
                embeddedHub.phase == EmbeddedHubPhase.restarting ||
                embeddedHub.phase == EmbeddedHubPhase.failed;
        final bool shouldStart = embeddedHub.mode == HubMode.embedded &&
            (wasRunning || _hubProfileDeferred);
        await embeddedHub.stop();
        final String? appData = Platform.environment['APPDATA']?.trim();
        // APPDATA 未设置时 Hub 路径解析本身会失败拒启, 没有
        // 数据会写错地方; 按 ready 走到启动失败提示即可。
        LegacyAdoption adoption = LegacyAdoption.ready;
        if (appData != null && appData.isNotEmpty) {
          adoption = await adoptLegacyHubDataDir(
            appDataDir: appData,
            profile: target,
            legacyOwner: loginController.legacyHubOwner,
            legacyOwnerUnknown: loginController.legacyHubOwner == null,
          );
          if (adoption == LegacyAdoption.ready) {
            try {
              // 建齐该账号目录 (含 webview2/session/cache/logs,
              // M2); 含链接时抛错, 按推迟处理拒启 (F2)。
              await AccountDataLayout(appDataDir: appData, profile: target)
                  .ensureDirectories();
            } catch (e) {
              debugPrint('account directories refused for $target: $e');
              adoption = LegacyAdoption.deferred;
            }
          }
        }
        if (adoption == LegacyAdoption.deferred) {
          debugPrint('account profile switch deferred for $target: '
              'hub stays stopped');
          _hubProfileDeferred = true;
          if (mounted) setState(() {});
          if (_profileApplyPending) continue;
          break;
        }
        _hubProfileDeferred = false;
        await embeddedHub.switchProfile(target);
        if (shouldStart) {
          unawaited(embeddedHub.start());
        }
      } while (_profileApplyPending);
    } finally {
      _applyingProfile = false;
    }
  }

  bool get _hubUsable {
    if (_mode == HubMode.remote) return _hasCredentials;
    // F1: 档案匹配 + 不在切换 + 就绪, 缺一不可用。
    return embeddedHub.isUsableFor(loginController.activeProfile);
  }

  /// 登录身份 -> 成员订阅绑定 (尽力而为)。Hub 还没就绪时什么也不做,
  /// 等主壳出现时 build 里再触发一次。
  Future<void> _bindIdentity(LoginIdentity identity) async {
    // F1: 只绑当前活跃档案自己的身份, 且 Hub 档案必须匹配;
    // 切换期间并发触发的绑定直接跳过, 等新 Hub 就绪再绑。
    if (LoginController.profileOf(identity) !=
        loginController.activeProfile) {
      return;
    }
    if (!_hubUsable || _identitySyncedFor == identity.accountRefHash) return;
    _identitySyncedFor = identity.accountRefHash;
    final ApiClient api = ref.read(apiClientProvider);
    final IdentityBindingReport report = await bindIdentityToMembers(
      identity,
      listAgents: api.listAgents,
      bind: api.bindAgentIdentity,
      stillCurrent: () =>
          LoginController.profileOf(identity) ==
              loginController.activeProfile &&
          _hubUsable,
    );
    if (report.listFailed ||
        report.aborted ||
        LoginController.profileOf(identity) !=
            loginController.activeProfile ||
        !_hubUsable) {
      // 绑定途中切了账号: 清标记, 在正确的 Hub 上重新绑定。
      _identitySyncedFor = null;
      return;
    }
    if (report.conflicts > 0) {
      showGlobalError(trf('有 {0} 个成员的订阅已绑定到其他 Google 账号, 未作改动', <Object?>[report.conflicts]));
    }
  }

  void _maybeSyncIdentity() {
    final LoginIdentity? identity = loginController.identity;
    if (!loginController.isSignedIn ||
        identity == null ||
        _identitySyncedFor == identity.accountRefHash) {
      return;
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      unawaited(loginController.syncIdentity());
    });
  }

  Future<void> _bootstrap() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    // 默认云端: 解析前不预设内嵌, 失败也停恢复页不降本地。
    HubMode mode = HubMode.remote;
    _configLost = null;
    try {
      final HubModeResolution resolution = await authStore.resolveHubMode();
      mode = resolution.mode;
      embeddedHub.mode = mode;
      if (resolution.configLost) {
        // 配置丢失/读不到: 停在恢复页, 不启动本地空 Hub,
        // 也不把猜测的模式持久化覆盖掉远程证据。
        if (mounted) {
          setState(() {
            _mode = mode;
            _configLost = resolution;
            _hasCredentials = false;
            _loading = false;
          });
        }
        return;
      }
      if (resolution.confident) {
        // 持久化首次判定 + 快照镜像, 更新后仍可证明远程。
        await authStore.setHubMode(mode);
      }
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 安全存储不可用且无镜像证据: 恢复页重试/明确选本地,
      // 绝不静默回落本地空 Hub。
      if (mounted) {
        setState(() {
          _mode = HubMode.remote;
          _configLost = const HubModeResolution(
              mode: HubMode.remote, configLost: true,
              confident: false, storageError: true);
          _hasCredentials = false;
          _loading = false;
        });
      }
      return;
    }
    bool hasCredentials = false;
    embeddedHub.expectProfile(loginController.activeProfile);
    _lastSeenProfile = loginController.activeProfile;
    if (mode == HubMode.remote) {
      hasCredentials = await authStore.hasCredentials();
    }
    // thin-client destination 门: 只有 local 才启内置 Hub;
    // cloud/unset/configLost 一律 stop, 云端失败不自动降本地。
    // 启动时尚未 probe 云端, 用 success 只作本地门判定输入,
    // 远程分支本身不依赖它决定去向。
    final HubDestination destination = decideHubDestination(
      hubModeStateForResolution(
        isEmbedded: mode == HubMode.embedded,
        configLost: false,
        hasCredentials: hasCredentials,
      ),
      ProbeResult.success,
    );
    if (!shouldStartEmbeddedHub(destination)) {
      unawaited(embeddedHub.stop());
      // 远程首启也先记录旧数据归属 (不搬移), 免得之后第一个
      // 登录的账号把旧数据认领走 (F1 remote 首 apply)。
      final String? appData = Platform.environment['APPDATA']?.trim();
      if (appData != null && appData.isNotEmpty) {
        await recordLegacyHubOwner(
          appDataDir: appData,
          owner: loginController.legacyHubOwner,
        );
      }
    } else {
      // 先按活跃账号档案定数据目录再拉 Hub, 免得先在旧目录
      // 启动又切换。loginController.restore() 已在 main() 完成。
      await _applyAccountProfile();
      if (_hubProfileDeferred) {
        // 认领推迟: Hub 保持停机, 界面给重试, 不在旧目录启动。
        if (mounted) {
          setState(() {
            _mode = mode;
            _hasCredentials = hasCredentials;
            _loading = false;
          });
        }
        return;
      }
      unawaited(embeddedHub.start().then((_) {
        if (appPrefs.value['remoteTunnel'] == true &&
            embeddedHub.phase == EmbeddedHubPhase.ready) {
          unawaited(tunnel.ensureStarted());
        }
      }));
    }
    if (!mounted) {
      return;
    }
    setState(() {
      _mode = mode;
      _hasCredentials = hasCredentials;
      _loading = false;
    });
  }

  void _onCredentialsChanged() {
    setState(() {
      _loading = true;
    });
    _bootstrap();
  }

  Future<void> _useEmbedded() async {
    // 公开版无此入口; 本地自托管切内嵌须二次确认。
    if (kEmbeddedHubDisabled) return;
    if (!await confirmUseEmbeddedHub(context)) return;
    await ref.read(authStoreProvider).setHubMode(HubMode.embedded);
    _onCredentialsChanged();
  }

  Future<void> _openRemoteForm() async {
    await Navigator.of(context).push(MaterialPageRoute<void>(
      builder: (BuildContext ctx) => SettingsPage(
        onCredentialsSaved: () {
          Navigator.of(ctx).pop();
          _onCredentialsChanged();
        },
      ),
    ));
  }

  @override
  Widget build(BuildContext context) {
    if (_loading || loginController.phase == LoginPhase.restoring) {
      return const Scaffold(
        body: Center(child: CircularProgressIndicator()),
      );
    }
    // 首启 / 退出登录后: 先选登录方式。内置 Hub 已在后台启动, 选完通常已就绪。
    if (loginController.showsLoginPage) {
      return LoginPage(controller: loginController);
    }
    if (_configLost != null) {
      return _HubConfigRecoveryPage(
        snapshot: _configLost!.snapshot,
        onRestore: () async {
          final bool restored =
              await ref.read(authStoreProvider).restoreFromSnapshot();
          if (restored) {
            _onCredentialsChanged();
          } else {
            await _openRemoteForm();
          }
        },
        onRetry: _onCredentialsChanged,
        onUseEmbedded: _useEmbedded,
      );
    }
    if (_mode == HubMode.remote) {
      if (!_hasCredentials) {
        return SettingsPage(
          onCredentialsSaved: _onCredentialsChanged,
          onUseEmbedded: _useEmbedded,
        );
      }
      _maybeSyncIdentity();
      return MainShell(onCredentialsCleared: _onCredentialsChanged);
    }
    final EmbeddedHubPhase phase = embeddedHub.phase;
    if (_hubProfileDeferred) {
      return _EmbeddedHubErrorPage(
        message: tr('旧版数据认领未完成或账号目录包含链接, 本机服务已保持停止, '
            '避免数据串到其他账号。请关闭占用旧目录的程序或移除链接后重试。'),
        onRetry: () => unawaited(_applyAccountProfile()),
        onUseRemote: _openRemoteForm,
      );
    }
    if (phase == EmbeddedHubPhase.failed) {
      return _EmbeddedHubErrorPage(
        message: embeddedHub.error ?? tr('本机服务启动失败'),
        onRetry: () => unawaited(embeddedHub.restart()),
        onUseRemote: _openRemoteForm,
      );
    }
    // 崩溃后自动重启期间 (restarting) 保留主壳, 只在标题栏显示重连。
    // F1: 档案不一致或切换中不进主壳, 流量不能落到旧账号 Hub。
    final bool usable = embeddedHub.credentials != null &&
        embeddedHub.profile == loginController.activeProfile &&
        !embeddedHub.isSwitchingProfile &&
        (phase == EmbeddedHubPhase.ready || phase == EmbeddedHubPhase.restarting);
    if (usable) {
      _maybeSyncIdentity();
      return MainShell(onCredentialsCleared: _onCredentialsChanged);
    }
    return const _EmbeddedHubStartingPage();
  }
}

class _EmbeddedHubStartingPage extends StatelessWidget {
  const _EmbeddedHubStartingPage();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(pageTitle: tr('启动')),
          Expanded(
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  ClipRRect(
                    borderRadius: BorderRadius.circular(24),
                    child: Image.asset(AppColors.logoAsset(context),
                        width: 96, height: 96),
                  ),
                  const SizedBox(height: 20),
                  const CircularProgressIndicator(),
                  const SizedBox(height: 16),
                  Text(tr('正在启动 Octopus…'), style: Theme.of(context).textTheme.titleMedium),
                  const SizedBox(height: 4),
                  Text(tr('首次启动需要多等几秒')),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _EmbeddedHubErrorPage extends StatelessWidget {
  const _EmbeddedHubErrorPage({
    required this.message,
    required this.onRetry,
    required this.onUseRemote,
  });

  final String message;
  final VoidCallback onRetry;
  final VoidCallback onUseRemote;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(pageTitle: tr('本机服务')),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 480),
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      Text(tr('本机服务未能启动'), style: Theme.of(context).textTheme.titleLarge),
                      const SizedBox(height: 12),
                      SelectableText(message),
                      const SizedBox(height: 20),
                      FilledButton(onPressed: onRetry, child: Text(tr('重试'))),
                      const SizedBox(height: 8),
                      TextButton(
                        onPressed: onUseRemote,
                        child: Text(tr('改为连接远程服务器 (高级)')),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// 切到本地内置 Hub 的二次确认 (高级自托管): 本地数据与云端
/// 不互通, 确认后才切换。公开版入口隐藏, 不会走到这里。
Future<bool> confirmUseEmbeddedHub(BuildContext context) async {
  final bool? ok = await showDialog<bool>(
    context: context,
    builder: (BuildContext ctx) => AlertDialog(
      title: Text(tr('改用本机服务?')),
      content: Text(tr(
          '本地 Hub 是高级自托管方式: 数据只存在这台电脑上, 与云端不互通, 云上的成员和任务不会出现在这里。确定要切换吗?')),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(ctx).pop(false),
          child: Text(tr('取消')),
        ),
        FilledButton(
          onPressed: () => Navigator.of(ctx).pop(true),
          child: Text(tr('确定改用本机服务')),
        ),
      ],
    ),
  );
  return ok ?? false;
}

/// 连接远程服务器 (高级设置, 给自托管远程 Hub 的用户): 填写 Hub 地址与租户密钥,
/// 保存后切到远程模式并用带密钥的 /agents 校验, 失败则恢复原连接方式; 支持清除凭据。
/// 默认的内置 Hub 不经过这个表单。
class SettingsPage extends ConsumerStatefulWidget {
  const SettingsPage({super.key, this.onCredentialsSaved, this.onUseEmbedded});

  final VoidCallback? onCredentialsSaved;

  /// 非空时显示"使用内置 Hub"按钮 (远程模式下还没有凭据时)。
  final VoidCallback? onUseEmbedded;

  @override
  ConsumerState<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends ConsumerState<SettingsPage> {
  final TextEditingController _hubUrlController = TextEditingController();
  final TextEditingController _tenantKeyController = TextEditingController();
  final TextEditingController _tenantIdController = TextEditingController();
  bool _verifying = false;

  @override
  void initState() {
    super.initState();
    _hubUrlController.addListener(() {
      if (mounted) setState(() {});
    });
    _loadCurrent();
  }

  /// 明文 http 且非本机: 访问密钥将明文传输。
  bool get _isPlainHttpNonLoopback {
    final uri = Uri.tryParse(_hubUrlController.text.trim());
    if (uri == null || uri.scheme != 'http') return false;
    final host = uri.host.toLowerCase();
    return host != 'localhost' && host != '127.0.0.1' && host != '[::1]';
  }

  Future<void> _loadCurrent() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    final String hubUrl = await authStore.readHubUrl();
    final String? tenantId = await authStore.readTenantId();
    if (!mounted) {
      return;
    }
    setState(() {
      _hubUrlController.text = hubUrl;
      _tenantIdController.text = tenantId ?? '';
    });
  }

  @override
  void dispose() {
    _hubUrlController.dispose();
    _tenantKeyController.dispose();
    _tenantIdController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final String hubUrl = _hubUrlController.text.trim();
    final String tenantKey = _tenantKeyController.text.trim();
    if (hubUrl.isEmpty || tenantKey.isEmpty) {
      showGlobalError(tr('请填写服务器地址和访问密钥'));
      return;
    }
    setState(() {
      _verifying = true;
    });
    final AuthStore authStore = ref.read(authStoreProvider);
    final String tenantId = _tenantIdController.text.trim();
    final HubMode previousMode = await authStore.readHubMode();
    final previousCreds = await authStore.readRawRemoteCredentials();
    await authStore.saveCredentials(
      tenantKey: tenantKey,
      hubUrl: hubUrl,
      tenantId: tenantId.isEmpty ? null : tenantId,
    );
    // 先切到远程, 下面的校验请求才会发往刚填的地址 (而不是内置 Hub)。
    await authStore.setHubMode(HubMode.remote);
    try {
      final ApiClient apiClient = ref.read(apiClientProvider);
      // 用带密钥的 /agents 校验: /health 无鉴权, 错密钥也能过。
      await apiClient.getList('/agents');
      if (!mounted) {
        return;
      }
      widget.onCredentialsSaved?.call();
    } on ApiException catch (error) {
      // Roll back to previous good credentials; never clear() here,
      // that would destroy a working remote config on a typo.
      if (previousCreds.key != null && previousCreds.url != null) {
        await authStore.saveCredentials(
          tenantKey: previousCreds.key!, hubUrl: previousCreds.url!,
          tenantId: previousCreds.tenantId);
      } else {
        await authStore.clear();
      }
      await authStore.setHubMode(previousMode);
      if (!mounted) {
        return;
      }
      showGlobalError(error.message);
    } finally {
      if (mounted) {
        setState(() {
          _verifying = false;
        });
      }
    }
  }

  Future<void> _clear() async {
    final AuthStore authStore = ref.read(authStoreProvider);
    await authStore.clear();
    _tenantKeyController.clear();
    _tenantIdController.clear();
    if (!mounted) {
      return;
    }
    widget.onCredentialsSaved?.call();
  }

  /// A1: push 进来的连接页必须能退回去 (返回/取消/Esc);
  /// 根页面 (远程无凭据) canPop 为假, 不显返回也不退。
  void _cancel() {
    if (_verifying) return;
    if (Navigator.of(context).canPop()) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final bool canPop = Navigator.of(context).canPop();
    return CallbackShortcuts(
      bindings: <ShortcutActivator, VoidCallback>{
        const SingleActivator(LogicalKeyboardKey.escape): _cancel,
      },
      child: Focus(
        autofocus: true,
        child: Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(
            pageTitle: tr('连接远程服务器'),
            leading: canPop
                ? IconButton(
                    icon: const Icon(Icons.arrow_back),
                    tooltip: tr('返回'),
                    onPressed: _verifying ? null : _cancel,
                  )
                : null,
          ),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      Text(tr('连接远程服务器'), style: Theme.of(context).textTheme.titleLarge),
                      const SizedBox(height: 4),
                      Text(tr('默认连接云端。高级自托管可填写自己的服务器地址与访问密钥。')),
                      const SizedBox(height: 16),
                      TextField(
                        controller: _hubUrlController,
                        decoration: InputDecoration(labelText: tr('服务器地址')),
                      ),
                      if (_isPlainHttpNonLoopback) ...[
                        const SizedBox(height: 8),
                        Text(
                          tr('注意: 该地址为明文 http 且非本机, 访问密钥将明文传输, ') +
                          tr('建议使用 https 或本机地址。'),
                          style: TextStyle(
                            color: Theme.of(context).colorScheme.error,
                          ),
                        ),
                      ],
                      const SizedBox(height: 12),
                      PasswordTextField(
                        controller: _tenantKeyController,
                        labelText: tr('访问密钥'),
                      ),
                      const SizedBox(height: 12),
                      TextField(
                        controller: _tenantIdController,
                        decoration: InputDecoration(
                          labelText: tr('团队编号 (可空)'),
                        ),
                      ),
                      const SizedBox(height: 20),
                      ElevatedButton(
                        onPressed: _verifying ? null : _save,
                        child: _verifying
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : Text(tr('保存并验证')),
                      ),
                      if (canPop) ...<Widget>[
                        const SizedBox(height: 8),
                        TextButton(
                          onPressed: _verifying ? null : _cancel,
                          child: Text(tr('取消')),
                        ),
                      ],
                      const SizedBox(height: 8),
                      TextButton(
                        onPressed: _verifying ? null : _clear,
                        child: Text(tr('清除凭据')),
                      ),
                      if (!kEmbeddedHubDisabled &&
                          widget.onUseEmbedded != null)
                        TextButton(
                          onPressed: _verifying ? null : widget.onUseEmbedded,
                          child: Text(tr('高级: 改用本机服务')),
                        ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
        ),
      ),
    );
  }
}

/// 主壳: 统一顶栏 (AppTopBar: 品牌 + 当前页 + SSE + 窗口按钮同线)
/// + 左侧窄图标栏 + 内容区 + 光斑背景。
class MainShell extends ConsumerStatefulWidget {
  const MainShell({super.key, this.onCredentialsCleared});

  final VoidCallback? onCredentialsCleared;

  @override
  ConsumerState<MainShell> createState() => _MainShellState();
}

class _MainShellState extends ConsumerState<MainShell> {
  static const int _approvalsNavIndex = 2;
  static List<_NavEntry> get _entries => <_NavEntry>[
    _NavEntry(label: tr('工作台'), icon: Icons.forum_outlined),
    _NavEntry(label: tr('任务'), icon: Icons.checklist_outlined),
    _NavEntry(label: tr('权限'), icon: Icons.front_hand_outlined),
    // 第 11 条: 账本/审计升一级入口, Skillpedia 降顶栏按钮。
    _NavEntry(label: tr('账本'), icon: Icons.receipt_long_outlined),
    _NavEntry(label: tr('存储'), icon: Icons.folder_copy_outlined),
    // 合并版导航 (2026-12-18 用户定): 主页只剩 6 个入口。队员
    // 名单管理并入工作台, 连接器改名工具 (工具不会回复, 只能被
    // 队员调用), 不设模型入口 (Octopus 不支持任何模型, 模型是
    // 队员属性), 搜索走顶栏, 记忆在资源页签里。
    _NavEntry(label: tr('连接器'), icon: Icons.electrical_services_outlined),
  ];

  late int _selectedIndex;
  int _tasksInitialTab = 0;
  int _assetsInitialTab = 0;
  int _ledgerInitialTab = 0;

  // 主壳级 SSE: 供标题栏胶囊、Hub 状态行、配对状态、待批准角标、系统通知共用。
  EventStream? _stream;
  StreamSubscription<HubEvent>? _eventSub;
  StreamSubscription<EventStreamStatus>? _statusSub;
  EventStreamStatus _status = EventStreamStatus.connecting;
  Timer? _approvalDebounce;
  Timer? _badgeDebounce;
  int _pendingCount = 0;
  int _unreadCount = 0;
  int _taskCount = 0;
  final BadgeRefreshGate _badgeGate = BadgeRefreshGate();
  final BadgeRefreshGate _approvalGate = BadgeRefreshGate();
  final BadgeRefreshThrottle _navBadgeThrottle = BadgeRefreshThrottle();

  /// 每顶层页的 visit 代际: 切回已保活页时 +1, 无 SSE 页靠
  /// 代际变化静默重拉 (B-FRESH), 不转圈不丢 State。
  final List<int> _visitGenerations = List<int>.filled(6, 0);
  Set<String>? _seenPending;

  final UpdateService _updates = UpdateService();
  Timer? _updateTimer;
  String? _dismissedBannerKey;
  String? _embeddedHubUrl;

  @override
  void initState() {
    super.initState();
    _embeddedHubUrl = embeddedHub.credentials?.hubUrl;
    embeddedHub.addListener(_onEmbeddedHubChanged);
    final String start = appPrefs.value['startPage'] as String? ?? 'agents';
    switch (start) {
      case 'tasks':
        _selectedIndex = 1;
        _tasksInitialTab = 0;
      case 'approvals':
        _selectedIndex = _approvalsNavIndex;
      case 'skillpedia':
        // Skillpedia 已降顶栏按钮, 旧偏好落回工作台。
        _selectedIndex = 0;
      case 'ledger':
      case 'budget':
      case 'budgets':
        _selectedIndex = 3;
        _ledgerInitialTab = 0;
      case 'audit':
        _selectedIndex = 3;
        _ledgerInitialTab = 2;
      case 'push-health':
        _selectedIndex = 3;
        _ledgerInitialTab = 3;
      case 'workflows':
        _selectedIndex = 1;
        _tasksInitialTab = 1;
      case 'files':
        _selectedIndex = 4;
        // 存储三分区 0=密钥/1=文件/2=记忆 (#398 B-1)。
        _assetsInitialTab = 1;
      case 'connectors':
      case 'tools':
        _selectedIndex = 5;
      case 'secrets':
        // 密钥管理集成在存储里 (2026-12-22 主人定)。
        _selectedIndex = 4;
        _assetsInitialTab = 0;
      case 'search':
        // 搜索入口已砍, 全局搜索在顶栏; 旧偏好落回工作台。
        _selectedIndex = 0;
      case 'memory':
        // 记忆在存储页签里。
        _selectedIndex = 4;
        _assetsInitialTab = 2;
      default:
        _selectedIndex = 0;
    }
    notificationNavTarget.addListener(_onNotificationNav);
    badgeRefreshSignal.addListener(_onBadgeRefreshRequested);
    _connectStream();
    _refreshApprovals();
    _refreshBadges();
    _updates.addListener(_onUpdateChanged);
    unawaited(_updates.check(autoDownload: appPrefs.value['autoUpdate'] == true));
    // 长开不重启也要查 (#jfkinx): 旧逻辑只在启动查一次, manifest
    // 发布后开着的应用永远不知道。每 30 分钟复查, 开关以当时设置为准。
    _updateTimer = Timer.periodic(kUpdateCheckInterval, (_) {
      unawaited(
          _updates.check(autoDownload: appPrefs.value['autoUpdate'] == true));
    });
    unawaited(() async {
      final String? lastError = await PrefsStore.takeLastUpdateError();
      if (lastError != null && lastError.isNotEmpty && mounted) {
        showGlobalError(lastError);
      }
    }());
  }

  @override
  void dispose() {
    notificationNavTarget.removeListener(_onNotificationNav);
    badgeRefreshSignal.removeListener(_onBadgeRefreshRequested);
    embeddedHub.removeListener(_onEmbeddedHubChanged);
    _updates.removeListener(_onUpdateChanged);
    _updateTimer?.cancel();
    _approvalDebounce?.cancel();
    _badgeDebounce?.cancel();
    unawaited(_eventSub?.cancel());
    unawaited(_statusSub?.cancel());
    unawaited(_stream?.dispose());
    super.dispose();
  }

  void _onUpdateChanged() {
    if (mounted) setState(() {});
  }

  /// 内置 Hub 崩溃自动重启: 提示用户; 重启后端口可能变了, 立即重连 SSE。
  void _onEmbeddedHubChanged() {
    final String? notice = embeddedHub.takeNotice();
    if (notice != null) showGlobalError(notice);
    if (embeddedHub.mode != HubMode.embedded) return;
    // F1: 切换/档案不一致期间凭据为 null, SSE 读不到密钥会
    // 断开并退出重连循环; 清掉记下的 URL, 新 Hub 就绪后即使
    // 端口相同也重连, 不把断开的流留在旧账号上。
    final String? url = embeddedHub.credentials?.hubUrl;
    if (url == null) {
      _embeddedHubUrl = null;
      return;
    }
    if (embeddedHub.phase != EmbeddedHubPhase.ready) return;
    if (url != _embeddedHubUrl ||
        _status == EventStreamStatus.disconnected) {
      _embeddedHubUrl = url;
      _connectStream();
      _refreshApprovals();
      _refreshBadges();
    }
  }

  void _onNotificationNav() {
    final int? target = notificationNavTarget.value;
    if (target == null || !mounted) return;
    _selectNav(target);
    notificationNavTarget.value = null;
  }

  /// 本地变更成功后壳层统一刷新 (#340 B1-R2): ApiClient 共享层
  /// 发 badgeRefreshSignal, 同页不切页角标也对齐; 防抖合并
  /// 连续变更 (批量/连点), 与 SSE 路径共用同一防抖计时器。
  void _onBadgeRefreshRequested() {
    if (!mounted) return;
    _badgeDebounce?.cancel();
    _badgeDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _refreshBadges();
      _refreshApprovals();
    });
  }

  /// 导航切换刷新角标: 本地 markRead/markUnread/归档/删除不发
  /// SSE 事件, 切页时对齐计数作兜底, 不挂旧数。
  void _selectNav(int index) {
    // 切回保活页代际+1 静默重拉 (B-FRESH); 角标兜底 15s 节流。
    setState(() {
      if (index != _selectedIndex) _visitGenerations[index]++;
      _selectedIndex = index;
    });
    if (_navBadgeThrottle.tryAcquire(DateTime.now())) {
      _refreshBadges();
      _refreshApprovals();
    }
  }

  void _connectStream() {
    unawaited(_eventSub?.cancel());
    unawaited(_statusSub?.cancel());
    unawaited(_stream?.dispose());
    final EventStream stream = EventStream(authStore: ref.read(authStoreProvider));
    _stream = stream;
    _eventSub = stream.events.listen(_onEvent);
    _statusSub = stream.status.listen((EventStreamStatus s) {
      if (mounted) setState(() => _status = s);
    });
    stream.connect();
  }

  void _onEvent(HubEvent event) {
    ref.read(apiClientProvider).invalidateGetCache();
    // 侧栏角标实时刷新: 触发集与 agents 页未读刷新同源
    // (badgeRefreshOnEvent, 含 approval./fleet.)。
    if (badgeRefreshOnEvent(event.type)) {
      _badgeDebounce?.cancel();
      _badgeDebounce = Timer(const Duration(milliseconds: 300), _refreshBadges);
    }
    if (event.type.startsWith('approval.') || event.type == 'resync') {
      _approvalDebounce?.cancel();
      _approvalDebounce = Timer(const Duration(milliseconds: 300), () {
        _refreshApprovals(notify: event.type == 'approval.requested');
      });
    }
    if (event.type == 'task.status.changed' &&
        event.data['status'] == 'completed' &&
        appPrefs.value['notifyTaskCompleted'] == true) {
      final dynamic title = event.data['title'];
      unawaited(_notify(tr('任务完成'), title is String && title.isNotEmpty
          ? title
          : '${event.data['task_id'] ?? ''}', 'tasks'));
    }
  }

  /// 角标 = GET /approvals 里 pending 条数; 新出现的 pending 在后台时弹系统通知。
  Future<void> _refreshApprovals({bool notify = false}) async {
    _navBadgeThrottle.stamp(DateTime.now());
    final int generation = _approvalGate.begin();
    try {
      final api = ref.read(apiClientProvider);
      // 高延迟优化: 平时只拉 counts 小请求; 首次基线/新
      // pending 通知才拉 list, 且与 counts 并发不再串行等。
      final bool fetchList = shouldFetchPendingList(
          hasBaseline: _seenPending != null, notify: notify);
      final Future<int?> countFuture = () async {
        try {
          return await api.pendingApprovalCount();
        } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
          return null;
        }
      }();
      final Future<List<Approval>?> listFuture = () async {
        if (!fetchList) return null;
        try {
          return await api.listApprovals(status: 'pending', limit: 100);
        } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
          return null;
        }
      }();
      final int? counted = await countFuture;
      final List<Approval>? list = await listFuture;
      if (!_approvalGate.accept(generation)) return;
      final List<Approval> pending = (list ?? const <Approval>[])
          .where((Approval a) => a.status == 'pending')
          .toList();
      final int? totalPending = counted ?? (list == null ? null : pending.length);
      if (totalPending == null) return; // 都失败: 保留旧值
      final Set<String>? seen = _seenPending;
      if (list != null) {
        _seenPending = pending.map((Approval a) => a.approvalId).toSet();
      }
      if (mounted) setState(() => _pendingCount = totalPending);
      if (!notify || seen == null || appPrefs.value['notifyNewApprovals'] != true) {
        return;
      }
      for (final Approval a in pending.where((Approval a) => !seen.contains(a.approvalId))) {
        await _notify(tr('新的待批准项'), '${a.operation} · ${a.target}', 'approvals');
      }
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 角标拉取失败: 保留旧值, 不弹错。
    }
  }

  /// 侧栏角标计数: 工作台 = 未读总数 (/inbox/unread total),
  /// 任务 = 未归档 submitted+working, 权限 = pending 审批
  /// (见 _refreshApprovals)。拉取失败保留旧值, 不弹错。
  Future<void> _refreshBadges() async {
    _navBadgeThrottle.stamp(DateTime.now());
    final int generation = _badgeGate.begin();
    final ApiClient api = ref.read(apiClientProvider);
    // 高延迟优化: 未读与任务计数并发, 任务只拉 counts 不拉
    // 全量 list; 任一失败保留该项旧值, 不拖另一项。
    final Future<void> unreadFuture = () async {
      try {
        final Map<String, dynamic> unread = await api.getUnread();
        if (mounted && _badgeGate.accept(generation)) {
          setState(() => _unreadCount = unreadTotalCount(unread));
        }
      } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
    }();
    final Future<void> taskFuture = () async {
      try {
        final int count = await api.activeTaskCount();
        if (mounted && _badgeGate.accept(generation)) {
          setState(() => _taskCount = count);
        }
      } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
    }();
    await Future.wait(<Future<void>>[unreadFuture, taskFuture]);
  }

  int _badgeCountFor(int index) => switch (index) {
        0 => _unreadCount,
        1 => _taskCount,
        _approvalsNavIndex => _pendingCount,
        _ => 0,
      };

  /// 只在应用最小化或挂后台时弹 (§4.13); "仅在空闲时通知" 按"窗口未聚焦"判定。
  Future<void> _notify(String title, String body, String payload) async {
    if (appPrefs.value['desktopNotifications'] != true) return;
    final bool minimized = await windowManager.isMinimized();
    final bool focused = await windowManager.isFocused();
    if (!minimized && focused) return;
    if (appPrefs.value['notifyOnlyWhenIdle'] == true && focused) return;
    try {
      await notifications.show(
        id: Random().nextInt(1 << 30),
        title: title,
        body: body,
        notificationDetails: const NotificationDetails(),
        payload: payload,
      );
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      // 通知通道不可用: 静默, 角标仍在。
    }
  }

  Future<void> _openSettings() async {
    await showDialog<void>(
      context: context,
      builder: (_) => SettingsPanel(
        streamStatus: _status,
        streamError: _stream?.lastError,
        updates: _updates,
        hubMode: embeddedHub.mode,
        // 远程: 重新配对; 内嵌: 改连远程 Hub。保存成功后由启动门按新方式重进。
        onRepair: () async {
          Navigator.of(context, rootNavigator: true).pop();
          await Navigator.of(context).push(MaterialPageRoute<void>(
            builder: (BuildContext ctx) => SettingsPage(
              onCredentialsSaved: () {
                Navigator.of(ctx).pop();
                widget.onCredentialsCleared?.call();
              },
            ),
          ));
        },
        onUseEmbedded: kEmbeddedHubDisabled
            ? null
            : () async {
                if (!await confirmUseEmbeddedHub(context)) return;
                if (!context.mounted) return;
                Navigator.of(context, rootNavigator: true).pop();
                await ref
                    .read(authStoreProvider)
                    .setHubMode(HubMode.embedded);
                widget.onCredentialsCleared?.call();
              },
        onRestartEmbedded: () {
          Navigator.of(context, rootNavigator: true).pop();
          unawaited(embeddedHub.restart());
        },
      ),
    );
  }

  Widget? _updateBanner() {
    final UpdateInfo? info = _updates.available;
    final bool failed = _updates.state == UpdateState.failed;
    if (info == null && !failed) return null;
    // 按版本/错误关横条: 关掉这一版不挡下一版, 新错误也会再出现。
    final String bannerKey =
        info?.version ?? 'failed:${_updates.error ?? ''}';
    if (_dismissedBannerKey == bannerKey) return null;
    final String size = info?.sizeMb == null ? tr('未知') : '${info!.sizeMb}';
    final String text;
    if (info == null) {
      text = trf('检查更新失败: {0}', <Object?>[_updates.error ?? tr('未知原因')]);
    } else if (_updates.state == UpdateState.ready) {
      text = trf('新版本 v{0} 已下载, 重启应用时自动安装; 也可以现在立即更新。', <Object?>[info.version]);
    } else if (failed) {
      text = trf('更新到 v{0} 失败: {1} (当前版本未受影响)', <Object?>[info.version, _updates.error ?? tr('未知原因')]);
    } else if (_updates.error != null) {
      text = trf('有新版本 v{0} 可用。{1}', <Object?>[info.version, _updates.error]);
    } else {
      text = trf('有新版本 v{0} 可用, 应用内直接更新, 不用再重新下载安装包。', <Object?>[info.version]) +
          trf('更新包约 {0} MB, 装好后重启生效。', <Object?>[size]);
    }
    return GlassPanel(
      child: Row(
        children: <Widget>[
          Icon(
            failed && info == null
                ? Icons.error_outline
                : Icons.system_update_alt,
            color: AppColors.accent,
          ),
          const SizedBox(width: AppSpacing.md),
          Expanded(
            child: Text(text, maxLines: 3, overflow: TextOverflow.ellipsis),
          ),
          if (info == null)
            FilledButton(
              onPressed: () => unawaited(_updates.check(
                  autoDownload: appPrefs.value['autoUpdate'] == true)),
              child: Text(tr('重试')),
            )
          else
            FilledButton(
              onPressed: () => showUpdateDialog(context, _updates),
              child: Text(failed ? tr('重试更新') : tr('立即更新')),
            ),
          TextButton(
            onPressed: () =>
                setState(() => _dismissedBannerKey = bannerKey),
            child: Text(tr('关闭')),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    // 高延迟优化: 懒保活, 切回已访问页不重拉不转圈, 未访问
    // 页不 build 不发请求 (见 LazyKeepAliveStack)。
    final Widget page = LazyKeepAliveStack(
      index: _selectedIndex,
      builders: <Widget Function()>[
        () => AgentsPage(topBanner: _updateBanner()),
        () => TasksHubPage(
            initialTab: _tasksInitialTab,
            visitGeneration: _visitGenerations[1]),
        () => const ApprovalsPage(),
        () => LedgerPage(
            initialTab: _ledgerInitialTab,
            visitGeneration: _visitGenerations[3],
            streamStatus: _status),
        () => AssetsHubPage(
            initialTab: _assetsInitialTab,
            visitGeneration: _visitGenerations[4]),
() => AdminHubPage(visitGeneration: _visitGenerations[5]),
      ],
    );
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Stack(
        children: <Widget>[
          Column(
            children: <Widget>[
              // SSE 胶囊与 Hub 状态灯同一套三色判定 (绿/黄/红)。
              ListenableBuilder(
                listenable: Listenable.merge(
                    <Listenable>[embeddedHub, tunnel, appPrefs]),
                builder: (BuildContext context, Widget? child) {
                  final (String label, Color color, String _) =
                      hubStatusView(
                    sse: _status,
                    hubMode: embeddedHub.mode,
                    hubPhase: embeddedHub.phase,
                    tunnelOn: appPrefs.value['remoteTunnel'] == true,
                    tunnelPhase: tunnel.phase,
                  );
                  return AppTopBar(
                    pageTitle: _entries[_selectedIndex].label,
                    orgName:
                        prefString(appPrefs.value, 'displayName'),
                    sseLabel: label,
                    sseColor: color,
                    // 全局搜索入口放顶栏: 左侧栏在最小窗口高 (630) 下
                    // 塞不下第 8 个目的地 (实测溢出约 62px), 顶栏按钮
                    // 任何页面都能点, 才是全局入口。
                    actions: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        // 日间/夜间切换 (主人 2026-12-13 定): 点一下翻转,
                        // 选择记进 prefs['theme'], 设置面板同步。
                        IconButton(
                          key: const Key('theme-toggle-button'),
                          tooltip: Theme.of(context).brightness ==
                                  Brightness.dark
                              ? tr('切换到日间模式')
                              : tr('切换到夜间模式'),
                          iconSize: 20,
                          onPressed: () {
                            final bool dark = Theme.of(context).brightness ==
                                Brightness.dark;
                            updatePref('theme', dark ? 'light' : 'dark')
                                .catchError((Object _) =>
                                    showGlobalError(tr('保存设置失败')));
                          },
                          icon: Icon(
                            Theme.of(context).brightness == Brightness.dark
                                ? Icons.light_mode_outlined
                                : Icons.dark_mode_outlined,
                          ),
                        ),
                        IconButton(
                          key: const Key('skillpedia-button'),
                          tooltip: 'Skillpedia',
                          iconSize: 20,
                          onPressed: () => Navigator.of(context).push(
                            MaterialPageRoute<void>(
                              builder: (_) => const Scaffold(
                                body: SafeArea(child: SkillpediaPage()),
                              ),
                            ),
                          ),
                          icon: const Icon(Icons.auto_stories_outlined),
                        ),
                        IconButton(
                          key: const Key('memory-button'),
                          tooltip: tr('共享记忆库'),
                          iconSize: 20,
                          color: _selectedIndex == 4 &&
                                  _assetsInitialTab == 2
                              ? AppColors.accent
                              : null,
                          onPressed: () {
                            _assetsInitialTab = 2;
                            _selectNav(4);
                          },
                          icon: const Icon(Icons.menu_book_outlined),
                        ),
                        IconButton(
                          key: const Key('global-search-button'),
                          tooltip: tr('全局搜索'),
                          iconSize: 20,
                          onPressed: () => Navigator.of(context).push(
                            MaterialPageRoute<void>(
                              builder: (_) => const SearchPage(),
                            ),
                          ),
                          icon: const Icon(Icons.search),
                        ),
                      ],
                    ),
                  );
                },
              ),
              Expanded(
                child: Row(
                  children: <Widget>[
                    NavigationRail(
                      // 放宽到 Hub 状态文字能完整显示, 不截断成省略号。
                      minWidth: 92,
                      backgroundColor: Colors.transparent,
                      selectedIndex: _selectedIndex,
                      onDestinationSelected: _selectNav,
                      labelType: NavigationRailLabelType.all,
                      destinations: <NavigationRailDestination>[
                        for (int i = 0; i < _entries.length; i++)
                          NavigationRailDestination(
                            // 未读/待办/待批准: 图标右上角小标计数
                            // (2026-12-19 用户定), 0 隐藏, 99+ 封顶,
                            // 深色灰标 / 浅色红标 (见 NavCountBadge)。
                            icon: NavCountBadge(
                              count: _badgeCountFor(i),
                              child: _navIcon(_entries[i]),
                            ),
                            label: Text(_entries[i].label,
                                maxLines: 1, overflow: TextOverflow.ellipsis),
                          ),
                      ],
                      trailing: Expanded(
                        child: Align(
                          alignment: Alignment.bottomCenter,
                          child: Padding(
                            padding: const EdgeInsets.only(bottom: AppSpacing.lg),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: <Widget>[
                                ListenableBuilder(
                                  listenable: loginController,
                                  builder: (BuildContext context, Widget? child) {
                                    final LoginIdentity? identity =
                                        loginController.identity;
                                    return Tooltip(
                                      message: identity == null
                                          ? tr('未登录 (本地模式)')
                                          : (identity.maskedEmail.isEmpty
                                              ? tr('已用 Google 登录')
                                              : identity.maskedEmail),
                                      child: InkWell(
                                        customBorder: const CircleBorder(),
                                        onTap: _openSettings,
                                        child: AccountAvatar(
                                          initial: identity?.avatarInitial,
                                          imageUrl: identity?.avatarUrl,
                                          imageBytes: identity?.avatarBytes,
                                          radius: 14,
                                        ),
                                      ),
                                    );
                                  },
                                ),
                                const SizedBox(height: AppSpacing.sm),
                                _HubStatusLine(status: _status),
                                const SizedBox(height: AppSpacing.sm),
                                IconButton(
                                  tooltip: tr('设置'),
                                  onPressed: _openSettings,
                                  icon: const Icon(Icons.settings_outlined),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
                    Expanded(child: page),
                  ],
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Hub 状态灯三态 (主人 2026-12-13 定, 2026-12-15 补):
/// 绿 = 已连接且正常, 后面备注连的是什么 (云端 Hub/隧道/本地 Hub),
/// 不管连隧道还是云, 正常一律绿灯; 红 = 未连接 (Hub 没起来/已停/
/// 启动失败); 黄 = 已连接但无法正常使用 (SSE 重连/断开、Hub 重启中、
/// 隧道异常)。云端模式直连云端 Hub, 本地隧道开关与相位一律不参与
/// 判定 (上云后隧道未启动是正常状态, 不能报黄)。
(String, Color, String) hubStatusView({
  required EventStreamStatus sse,
  required HubMode hubMode,
  required EmbeddedHubPhase hubPhase,
  required bool tunnelOn,
  required TunnelPhase tunnelPhase,
}) {
  final bool hubDown = hubMode == HubMode.embedded &&
      (hubPhase == EmbeddedHubPhase.failed ||
          hubPhase == EmbeddedHubPhase.stopped ||
          hubPhase == EmbeddedHubPhase.idle);
  if (hubDown) {
    return (tr('未连接'), AppColors.statusRed, trf('未连接: {0}', <Object?>[embeddedHubPhaseLabel(hubPhase)]));
  }
  // 连的是什么: 云端直连 / 本地 Hub 经隧道对外 / 纯本地 Hub。
  final String via = hubMode == HubMode.remote
      ? tr('云端')
      : (tunnelOn && tunnelPhase == TunnelPhase.connected ? tr('隧道') : tr('本机服务'));
  if (sse == EventStreamStatus.disconnected) {
    // Hub 在跑但实时连接断了: 已连接但无法正常使用 -> 黄灯。
    return (tr('连接异常'), AppColors.statusAmber, trf('{0} 实时连接已断开', <Object?>[via]));
  }
  if (sse == EventStreamStatus.connecting ||
      (hubMode == HubMode.embedded &&
          (hubPhase == EmbeddedHubPhase.restarting ||
              hubPhase == EmbeddedHubPhase.starting))) {
    return (tr('连接中'), AppColors.statusAmber, trf('{0} 连接中, 请稍等', <Object?>[via]));
  }
  // 隧道判定只管本地模式: 云端模式不跑本地隧道, 开关残留 true
  // 也不能把正常云端直连报成「隧道未启动」黄灯。
  final bool tunnelMatters = hubMode == HubMode.embedded && tunnelOn;
  if (tunnelMatters && tunnelPhase == TunnelPhase.starting) {
    return (tr('隧道连接中'), AppColors.statusAmber, tr('已连接, 远程隧道正在连接'));
  }
  if (tunnelMatters && tunnelPhase == TunnelPhase.off) {
    // 开关开着但隧道没跑起来 (tunnelStatusLabel 的「未启动」):
    // 已连接但外部 agent 进不来, 黄灯, 不能报一切正常。
    return (tr('隧道未启动'), AppColors.statusAmber, tr('已连接, 但远程隧道未启动, 外部队员连不上'));
  }
  if (tunnelMatters &&
      (tunnelPhase == TunnelPhase.failed ||
          tunnelPhase == TunnelPhase.reconnecting)) {
    return (tr('隧道异常'), AppColors.statusAmber, tr('已连接, 但远程隧道异常, 外部队员可能连不上'));
  }
  return (trf('已连接 · {0}', <Object?>[via]), AppColors.statusGreen, trf('已连接 {0}, 一切正常', <Object?>[via]));
}

class _HubStatusLine extends StatelessWidget {
  const _HubStatusLine({required this.status});

  final EventStreamStatus status;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: Listenable.merge(<Listenable>[embeddedHub, tunnel]),
      builder: (BuildContext context, Widget? child) {
        final (String label, Color color, String tip) = hubStatusView(
          sse: status,
          hubMode: embeddedHub.mode,
          hubPhase: embeddedHub.phase,
          tunnelOn: appPrefs.value['remoteTunnel'] == true,
          tunnelPhase: tunnel.phase,
        );
        return Tooltip(
          message: tip,
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Container(
                width: 8,
                height: 8,
                decoration:
                    BoxDecoration(shape: BoxShape.circle, color: color),
              ),
              const SizedBox(width: AppSpacing.xs),
              Flexible(
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(label,
                      maxLines: 1,
                      softWrap: false,
                      style: Theme.of(context).textTheme.labelMedium),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 五团彩色光斑缓慢漂移 + 细磨砂颗粒; 减少动态时静止。
class _AuroraBackground extends StatefulWidget {
  const _AuroraBackground();

  @override
  State<_AuroraBackground> createState() => _AuroraBackgroundState();
}

class _AuroraBackgroundState extends State<_AuroraBackground>
    with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(
    vsync: this,
    duration: const Duration(seconds: 40),
  );

  // 紫罗兰 + 青蓝光晕 (主人选定配色); 日间米白底上降透明度,
  // 只留淡淡点缀, 不抢主体。
  static const List<Color> _colorsDark = <Color>[
    Color(0x335B4DFF),
    Color(0x2438BDF8),
    Color(0x2B8B5CFF),
    Color(0x1738BDF8),
  ];
  static const List<Color> _colorsLight = <Color>[
    Color(0x1F8B5CFF),
    Color(0x1438BDF8),
    Color(0x178B5CFF),
    Color(0x0F38BDF8),
  ];

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool reduce = GlassScope.of(context).reduceMotion;
    if (reduce) {
      _c.stop();
    } else if (!_c.isAnimating) {
      _c.repeat();
    }
    final bool dark = Theme.of(context).brightness == Brightness.dark;
    return AnimatedBuilder(
      animation: _c,
      builder: (BuildContext context, _) => CustomPaint(
        painter: _AuroraPainter(
            reduce ? 0 : _c.value, dark ? _colorsDark : _colorsLight, dark),
      ),
    );
  }
}

class _AuroraPainter extends CustomPainter {
  _AuroraPainter(this.t, this.colors, this.dark);

  final double t;
  final List<Color> colors;
  final bool dark;

  @override
  void paint(Canvas canvas, Size size) {
    // 基底先铺满整窗对角渐变 (带紫调, 非纯黑), 光晕再叠; 下半窗
    // 不再是无光晕的纯平黑, 与上半窗之间没有可感知的分界线。
    final Rect full = Offset.zero & size;
    canvas.drawRect(
      full,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: dark
              ? const <Color>[Color(0xFF0B0E20), Color(0xFF070812)]
              : const <Color>[Color(0xFFF9F5EC), Color(0xFFF1E9DA)],
        ).createShader(full),
    );
    // 光晕中心上下交错铺满全高, 半径按长边算, 宽窗也不在中线收口。
    const List<double> centerY = <double>[0.16, 0.84, 0.34, 0.68];
    for (int i = 0; i < colors.length; i++) {
      final double phase = t * 2 * pi + i * 1.26;
      final Offset center = Offset(
        size.width * (0.12 + 0.25 * i + 0.05 * sin(phase)),
        size.height * (centerY[i] + 0.05 * cos(phase)),
      );
      final double r = size.longestSide * 0.52;
      canvas.drawCircle(
        center,
        r,
        Paint()
          ..shader = RadialGradient(colors: <Color>[colors[i], const Color(0x00000000)])
              .createShader(Rect.fromCircle(center: center, radius: r)),
      );
    }
    // 细磨砂颗粒: 固定种子, 不随帧变化。
    final Random rnd = Random(7);
    final Paint grain = Paint()
      ..color = dark ? const Color(0x08FFFFFF) : const Color(0x0A241E33);
    for (int i = 0; i < 500; i++) {
      canvas.drawRect(
        Rect.fromLTWH(rnd.nextDouble() * size.width, rnd.nextDouble() * size.height, 1, 1),
        grain,
      );
    }
  }

  @override
  bool shouldRepaint(_AuroraPainter old) => old.t != t || old.dark != dark;
}

/// 版本清单 (§4.12)。清单格式由 xuse 建立; 本端只读这几个键,
/// 键名为暂定, 须与实际清单对齐: version / notes / windows_url / windows_size_mb。
class UpdateInfo {
  const UpdateInfo({required this.version, required this.notes, required this.url, this.sizeMb, this.sha256});

  final String version;
  final String notes;
  final String url;
  final String? sizeMb;
  final String? sha256;
}

enum UpdateState { idle, checking, upToDate, available, notFound, downloading, ready, failed }

/// 长开不重启时的复查间隔 (#jfkinx): manifest 发布后至多一个间隔
/// 内自动发现; 自动下载/横条随之触发。
const Duration kUpdateCheckInterval = Duration(minutes: 30);

/// 同版本安装器拉起后多久内不自动重下 (防安装失败时每次启动循环
/// 下载); 横条与手动"立即更新"不受此限, 过了这个时间自动重试。
const Duration kUpdateAutoRetryAfter = Duration(hours: 24);

/// manifest 地址带时间戳防 CDN/代理缓存旧清单 (#jfkinx)。
String updateManifestUrlAt(DateTime now) {
  final String sep = kUpdateManifestUrl.contains('?') ? '&' : '?';
  return '$kUpdateManifestUrl${sep}t=${now.millisecondsSinceEpoch}';
}

/// 检查更新的清单地址链: 带 cache-bust 的 raw -> 不带参数的 raw
/// (cache-bust 被代理拒/503 时走 CDN 缓存) -> jsDelivr 镜像。
/// 任一路拿到可解析且字段齐的清单即停; 全失败才报最后一路的错。
List<String> updateManifestUrlsAt(DateTime now) => <String>[
      updateManifestUrlAt(now),
      kUpdateManifestUrl,
      kUpdateManifestFallbackUrl,
    ];

bool shouldAutoDownloadUpdate({
  required String version,
  required String? launchedVersion,
  required DateTime? launchedAt,
  required DateTime now,
}) {
  if (launchedVersion != version) return true;
  if (launchedAt == null) return true;
  return now.difference(launchedAt) >= kUpdateAutoRetryAfter;
}

/// 安装失败哨兵文件 (F5): 批处理查到安装器非零退出时写它,
/// 下次启动读到就转存 last_update_error 显示给用户再清除。
/// 放系统临时目录 (与安装器/bat 同处, 必可写; 安装目录可能在
/// Program Files 不可写)。固定文件名, 启动侧才找得到。
String updateErrorSentinelPath() =>
    '${Directory.systemTemp.path}${Platform.pathSeparator}'
    'octopus-update-failed.txt';

/// 读并清除安装失败哨兵, 返回给用户看的原因; 没有哨兵返回 null。
/// 哨兵内容是批处理写的 `exit_code=<n>` 一行; 内容坏了也清除并
/// 给通用原因, 不让坏哨兵每次启动重复弹。
Future<String?> takeUpdateErrorSentinel({String? path}) async {
  final File file = File(path ?? updateErrorSentinelPath());
  try {
    if (!await file.exists()) return null;
    final String raw = await file.readAsString();
    await file.delete();
    final RegExpMatch? match =
        RegExp(r'exit_code=(-?\d+)').firstMatch(raw);
    final String code = match?.group(1) ?? tr('未知');
    return trf('上次自动安装失败 (安装器退出码 {0}), 已保留当前版本, 请在设置里重新检查更新',
        <Object?>[code]);
  } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
    try {
      await file.delete();
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
    return tr('上次自动安装失败, 已保留当前版本, 请在设置里重新检查更新');
  }
}

/// 等应用退出后再跑安装器的批处理 (#jfkinx 根因): 安装器带
/// AppMutex 检查, 应用还活着时它查到互斥体就静默退出, 旧逻辑
/// "先起安装器再 exit(0)" 是竞态且经常输。延时 2 秒让进程与
/// 内置 Hub 子进程都退干净、文件锁释放, 再静默安装。
///
/// F5: 安装器跑完立即查 errorlevel。旧逻辑不查, 安装失败时应用
/// 已退出、没人重开、也没人告诉用户, 看起来像应用凭空消失。
/// 现在失败就写哨兵文件并重开旧版 exe; 重开的旧版启动时读哨兵
/// 转存 last_update_error 显示原因。成功路径不变 (安装器自带
/// 拉起新版)。路径一律带引号 (空格/& 安全) 且 % 转义为 %%。
String updateInstallerBatch(
  String installerPath, {
  String? appExePath,
  String? sentinelPath,
}) {
  String esc(String p) => p.replaceAll('%', '%%');
  final StringBuffer bat = StringBuffer()
    ..write('@echo off\r\n')
    ..write('ping -n 3 127.0.0.1 >nul\r\n')
    ..write('"${esc(installerPath)}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART\r\n')
    // 立即存 errorlevel: 后面任何命令都会改写它; 用 goto 分支避开
    // 括号块内 %VAR% 解析时机问题。
    ..write('set OCTO_ERR=%ERRORLEVEL%\r\n')
    ..write('if "%OCTO_ERR%"=="0" goto done\r\n');
  if (sentinelPath != null && sentinelPath.isNotEmpty) {
    bat.write('> "${esc(sentinelPath)}" echo exit_code=%OCTO_ERR%\r\n');
  }
  if (appExePath != null && appExePath.isNotEmpty) {
    // start 第一对引号是窗口标题占位, 不写会被当成标题吞掉 exe 路径。
    bat.write('start "" "${esc(appExePath)}"\r\n');
  }
  bat
    ..write(':done\r\n')
    ..write('del "%~f0"\r\n');
  return bat.toString();
}

Future<void> launchInstallerAfterExit(String installerPath) async {
  if (!Platform.isWindows) {
    await Process.start(installerPath, <String>['/VERYSILENT'],
        mode: ProcessStartMode.detached);
    return;
  }
  // 先清旧哨兵: 本次安装的结果只由本次批处理写, 不拿上次的
  // 失败冒充这次的 (启动侧本应已消费, 这里再兜一层)。
  try {
    final File stale = File(updateErrorSentinelPath());
    if (await stale.exists()) await stale.delete();
  } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
  final String bat =
      '${Directory.systemTemp.path}${Platform.pathSeparator}' +
      'octopus-update-${DateTime.now().millisecondsSinceEpoch}.bat';
  await File(bat).writeAsString(updateInstallerBatch(
    installerPath,
    appExePath: Platform.resolvedExecutable,
    sentinelPath: updateErrorSentinelPath(),
  ));
  await Process.start('cmd.exe', <String>['/c', bat],
      mode: ProcessStartMode.detached);
}

/// manifest sha256 必须是 64 位 hex; 缺失/格式错一律拒绝安装,
/// 不再用大小兜底放行。
bool isValidSha256(String? value) =>
    value != null &&
    RegExp(r'^[0-9a-fA-F]{64}$').hasMatch(value.trim());

/// 校验安装器文件与期望 sha256: 通过返回 null, 否则返回原因。
/// 下载后与 pending 启动复验共用同一判定。
Future<String?> installerSha256Error(File file, String? expected) async {
  if (!isValidSha256(expected)) {
    return tr('更新清单缺少有效的 sha256 校验信息, 拒绝安装');
  }
  if (!await file.exists()) return tr('下载的文件不存在');
  final String actual = sha256.convert(await file.readAsBytes()).toString();
  if (actual.toLowerCase() != expected!.trim().toLowerCase()) {
    return tr('安装器哈希校验失败, 文件可能被篡改或下载不完整');
  }
  return null;
}

class UpdateService extends ChangeNotifier {
  UpdateState state = UpdateState.idle;
  UpdateInfo? available;
  String? error;
  double? progress;

  static int _cmp(String a, String b) {
    final List<String> sa = a.trim().split('+').first.split('-');
    final List<String> sb = b.trim().split('+').first.split('-');
    final List<int> pa = sa.first.split('.').map((String s) => int.tryParse(s) ?? 0).toList();
    final List<int> pb = sb.first.split('.').map((String s) => int.tryParse(s) ?? 0).toList();
    for (int i = 0; i < max(pa.length, pb.length); i++) {
      final int x = i < pa.length ? pa[i] : 0;
      final int y = i < pb.length ? pb[i] : 0;
      if (x != y) return x.compareTo(y);
    }
    final bool preA = sa.length > 1;
    final bool preB = sb.length > 1;
    if (preA == preB) return 0;
    return preA ? -1 : 1;
  }

  static int compareVersions(String a, String b) => _cmp(a, b);

  final Dio _dio = Dio(
    BaseOptions(
      connectTimeout: const Duration(seconds: 15),
      sendTimeout: const Duration(seconds: 15),
      receiveTimeout: const Duration(seconds: 120),
    ),
  );

  void _set(UpdateState s) {
    state = s;
    notifyListeners();
  }

  Future<void> check({bool autoDownload = false}) async {
    // 定时复查与手动检查撞上时不并发跑两遍, 也不打断下载中。
    if (state == UpdateState.checking || state == UpdateState.downloading) {
      return;
    }
    error = null;
    if (kUpdateManifestUrl.isEmpty) {
      available = null;
      _set(UpdateState.notFound);
      return;
    }
    _set(UpdateState.checking);
    try {
      // 逐路试清单地址: 网络错 (含 503) 与 200 但内容不可解析/
      // 字段缺失都走下一路, 不让单点失败卡死更新。
      Map<String, dynamic>? manifest;
      Object? lastError;
      for (final String manifestUrl in updateManifestUrlsAt(DateTime.now())) {
        try {
          final Response<dynamic> res = await _dio.get<dynamic>(
            manifestUrl,
            options: Options(
              connectTimeout: const Duration(seconds: 10),
              receiveTimeout: const Duration(seconds: 15),
              headers: <String, String>{
                'Cache-Control': 'no-cache',
                'Pragma': 'no-cache',
              },
            ),
          );
          final Map<String, dynamic> parsed = asJsonMap(
              res.data is String ? jsonDecode(res.data as String) : res.data);
          final String? v = readString(parsed, 'version');
          final String? u = readString(parsed, 'windows_url');
          if (v == null || v.isEmpty || u == null || u.isEmpty) {
            throw const FormatException('manifest missing version/windows_url');
          }
          manifest = parsed;
          break;
        } on DioException catch (e) {
          lastError = e;
        } on FormatException catch (e) {
          lastError = e;
        }
      }
      if (manifest == null) {
        throw lastError ?? const FormatException('manifest unavailable');
      }
      final Map<String, dynamic> m = manifest;
      final String version = readString(m, 'version')!;
      final String url = readString(m, 'windows_url')!;
      if (_cmp(version, kAppVersion) <= 0) {
        available = null;
        _set(UpdateState.upToDate);
        return;
      }
      final dynamic size = m['windows_size_mb'];
      available = UpdateInfo(
        version: version,
        notes: readString(m, 'notes') ?? '',
        url: url,
        sizeMb: size?.toString(),
        sha256: readString(m, 'windows_sha256'),
      );
      _set(UpdateState.available);
      if (autoDownload) {
        final ({String? version, DateTime? at}) launched =
            await PrefsStore.readLastUpdateLaunch();
        if (!shouldAutoDownloadUpdate(
          version: version,
          launchedVersion: launched.version,
          launchedAt: launched.at,
          now: DateTime.now().toUtc(),
        )) {
          // 上次拉起过安装器但还停在旧版 = 安装没成。旧逻辑在这里
          // 静默 return 且同版本永久不再自动下; 现在横条明说并给
          // 一键重试, 24 小时后自动重试。
          error = tr('上次自动安装未完成, 点"立即更新"重试');
          notifyListeners();
          return;
        }
        await download(installNow: false);
      }
    } on DioException catch (e) {
      // 检查失败保留已知的 available, 横条/手动重试不被一次网络
      // 抖动抹掉 (#jfkinx 失败可见可重试)。
      error = e.type == DioExceptionType.connectionTimeout ||
              e.type == DioExceptionType.receiveTimeout ||
              e.type == DioExceptionType.sendTimeout
          ? tr('检查更新超时, 请检查网络后重试')
          : trf('网络错误: {0}', <Object?>[e.message ?? e.type.name]);
      _set(UpdateState.failed);
    } on FormatException catch (e) {
      error = trf('更新清单格式错误: {0}', <Object?>[e.message]);
      _set(UpdateState.failed);
    } catch (e) {
      error = e.toString();
      _set(UpdateState.failed);
    }
  }

  /// 下载安装包; installNow = 下载完立即运行安装器并退出 (重启生效),
  /// 否则记下路径, 下次启动时安装。失败保留旧版、报原因、不自动重试。
  Future<void> download({required bool installNow, VoidCallback? beforeInstall}) async {
    final UpdateInfo? info = available;
    if (info == null) return;
    _set(UpdateState.downloading);
    String? path;
    try {
      final String name = Uri.parse(info.url).pathSegments.isEmpty
          ? 'agent_fleet_setup.exe'
          : Uri.parse(info.url).pathSegments.last;
      path = '${Directory.systemTemp.path}${Platform.pathSeparator}$name';
      final Response<dynamic> res = await _dio.download(
        info.url,
        path,
        onReceiveProgress: (int r, int t) {
          progress = t > 0 ? r / t : null;
          notifyListeners();
        },
      );
      final String? bad = await _verifyInstaller(File(path), info, res);
      if (bad != null) {
        await _deleteQuietly(path);
        error = bad;
        _set(UpdateState.failed);
        return;
      }
      if (installNow) {
        await PrefsStore.markUpdateLaunched(info.version);
        beforeInstall?.call();
        // 让安装提示先画出一帧, 再起安装器退出; 否则提示根本来不及显示。
        await Future<void>.delayed(const Duration(milliseconds: 1200));
        // 内置 Hub 的文件在安装目录里: 先停掉它, 安装器才能覆盖, 不靠
        // Restart Manager 去关一个没有窗口的进程。
        await tunnel.stop();
        await embeddedHub.stop();
        try {
          // 等本进程退出、AppMutex 释放后再起安装器 (#jfkinx)。
          await launchInstallerAfterExit(path);
        } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
          if (embeddedHub.mode == HubMode.embedded) {
            unawaited(embeddedHub.start());
          }
          rethrow;
        }
        exit(0);
      }
      await PrefsStore.writePendingInstaller(path, info.version, info.sha256);
      _set(UpdateState.ready);
    } on DioException catch (e) {
      await _deleteQuietly(path);
      error = e.type == DioExceptionType.connectionTimeout ||
              e.type == DioExceptionType.receiveTimeout ||
              e.type == DioExceptionType.sendTimeout
          ? tr('下载超时, 请检查网络后重试')
          : trf('下载失败: {0}', <Object?>[e.message ?? e.type.name]);
      _set(UpdateState.failed);
    } catch (e) {
      await _deleteQuietly(path);
      error = e.toString();
      _set(UpdateState.failed);
    }
  }

  Future<void> _deleteQuietly(String? path) async {
    if (path == null || path.isEmpty) return;
    try {
      final File f = File(path);
      if (await f.exists()) await f.delete();
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);}
  }

  /// 校验下载的安装器: 内容类型不得是 text/html; sha256 必填
  /// 且须 64 位 hex 并与文件一致, 缺失/格式错/不一致一律拒绝,
  /// 不再用大小兜底。返回 null 表示通过, 否则返回失败原因。
  Future<String?> _verifyInstaller(
      File file, UpdateInfo info, Response<dynamic> res) async {
    final String? contentType =
        res.headers.value(Headers.contentTypeHeader);
    if (contentType != null &&
        contentType.toLowerCase().contains('text/html')) {
      return tr('下载的文件是网页不是安装器, 请检查更新地址');
    }
    return installerSha256Error(file, info.sha256);
  }
}

/// 安装前提示: 正在安装更新, 应用将退出, 安装完成后自动重新打开。
void _noticeInstalling() {
  rootScaffoldMessengerKey.currentState?.showSnackBar(
    SnackBar(
      content: Text(tr('正在安装更新, 应用将退出, 安装完成后自动重新打开')),
      duration: Duration(seconds: 3),
    ),
  );
}

Future<void> showUpdateDialog(BuildContext context, UpdateService updates) {
  return showDialog<void>(
    context: context,
    builder: (BuildContext ctx) => ListenableBuilder(
      listenable: updates,
      builder: (BuildContext ctx, _) {
        final UpdateInfo? info = updates.available;
        return AlertDialog(
          title: Text(info == null ? tr('软件更新') : trf('更新到 v{0}', <Object?>[info.version])),
          content: SizedBox(
            width: 420,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(info == null || info.notes.isEmpty ? tr('更新内容: 未知') : info.notes),
                if (updates.state == UpdateState.downloading) ...<Widget>[
                  const SizedBox(height: AppSpacing.md),
                  LinearProgressIndicator(value: updates.progress),
                ],
                if (updates.state == UpdateState.failed) ...<Widget>[
                  const SizedBox(height: AppSpacing.md),
                  Text(trf('更新失败, 已保留当前版本: {0}', <Object?>[updates.error ?? tr('未知原因')]),
                      style: TextStyle(color: Theme.of(ctx).colorScheme.error)),
                ],
              ],
            ),
          ),
          actions: <Widget>[
            TextButton(onPressed: () => Navigator.of(ctx).pop(), child: Text(tr('关闭'))),
            FilledButton(
              onPressed: info == null || updates.state == UpdateState.downloading
                  ? null
                  : () => updates.download(
                        installNow: true,
                        beforeInstall: _noticeInstalling,
                      ),
              child: Text(tr('立即更新')),
            ),
          ],
        );
      },
    ),
  );
}

/// 美东时间显示 (无时区库: 按美国 DST 规则, 3 月第二个周日 ~ 11 月第一个周日)。
String formatEt(DateTime? utc) {
  if (utc == null) return tr('未知');
  final DateTime u = utc.toUtc();
  DateTime nthSunday(int year, int month, int n) {
    DateTime d = DateTime.utc(year, month, 1);
    while (d.weekday != DateTime.sunday) {
      d = d.add(const Duration(days: 1));
    }
    return d.add(Duration(days: 7 * (n - 1)));
  }

  final DateTime dstStart = nthSunday(u.year, 3, 2).add(const Duration(hours: 7));
  final DateTime dstEnd = nthSunday(u.year, 11, 1).add(const Duration(hours: 6));
  final bool dst = !u.isBefore(dstStart) && u.isBefore(dstEnd);
  final DateTime et = u.subtract(Duration(hours: dst ? 4 : 5));
  String two(int n) => n.toString().padLeft(2, '0');
  return '${et.year}-${two(et.month)}-${two(et.day)} ${two(et.hour)}:${two(et.minute)} ET';
}

/// 设置面板 (§4.6): 语言 / 外观 / 权限 / 通知 / 个性化 / 订阅 / 软件更新 / 高级设置。
/// "连接 Hub" 移进高级设置: 默认内置 Hub 不显示地址 / 密钥 / 租户 ID。
class SettingsPanel extends ConsumerStatefulWidget {
  const SettingsPanel({
    super.key,
    required this.streamStatus,
    required this.streamError,
    required this.updates,
    required this.onRepair,
    this.hubMode = HubMode.remote,
    this.onUseEmbedded,
    this.onRestartEmbedded,
  });

  final EventStreamStatus streamStatus;
  final String? streamError;
  final UpdateService updates;

  /// 远程: 重新配对; 内嵌: 打开"连接远程服务器"表单。
  final VoidCallback onRepair;
  final HubMode hubMode;
  final VoidCallback? onUseEmbedded;
  final VoidCallback? onRestartEmbedded;

  @override
  ConsumerState<SettingsPanel> createState() => _SettingsPanelState();
}

class _SettingsPanelState extends ConsumerState<SettingsPanel> {
  String _hubUrl = '';
  String _tenantId = '';
  List<Agent>? _agents;
  String? _agentsError;
  BillingPurchaseState _billing = const BillingPurchaseState();
  // 购买时 fresh 拉成员表建快照期间的双击守卫: 拉取未完成前
  // phase 仍是 idle, 不守卫会重复建会话。
  bool _billingSnapshotLoading = false;
  late final TextEditingController _displayName = TextEditingController(
      text: prefString(appPrefs.value, 'displayName'));

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _displayName.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    // 内置 Hub 的地址 / 租户 ID 不展示, 只有远程模式才读。
    if (widget.hubMode == HubMode.remote) {
      final AuthStore auth = ref.read(authStoreProvider);
      final String hub = await auth.readHubUrl();
      final String? tenant = await auth.readTenantId();
      if (mounted) setState(() {
        _hubUrl = hub;
        _tenantId = tenant ?? '';
      });
    }
    try {
      final List<Agent> agents = await ref.read(apiClientProvider).listAgents();
      // Hub 预置种子不是成员, 订阅区不列 (同 Agents 页)。
      if (mounted) {
        setState(() => _agents = agents.where(isDisplayMember).toList());
      }
    } catch (e) {
      if (mounted) {
        setState(() => _agentsError = e is ApiException ? e.message : tr('加载订阅失败'));
      }
    }
    await _loadBillingPlans();
  }

  Future<void> _loadBillingPlans() async {
    if (mounted) {
      setState(() => _billing = BillingPurchaseMachine.startLoading(_billing));
    }
    try {
      final Map<String, dynamic> data =
          await ref.read(apiClientProvider).getBillingPlans();
      if (mounted) {
        setState(() => _billing =
            BillingPurchaseMachine.plansLoaded(_billing, parseBillingPlans(data)));
      }
    } catch (e) {
      if (mounted) {
        setState(() => _billing = BillingPurchaseMachine.failed(
            _billing, e is ApiException ? e.message : tr('加载套餐失败, 重试')));
      }
    }
  }

  Future<void> _startCheckout() async {
    if (_billingSnapshotLoading) return;
    setState(() => _billingSnapshotLoading = true);
    try {
      // 购买前快照必须取购买时 fresh 数据 (B3'): 面板 init 时的
      // _agents 可能已陈旧, 久开期间他处到账/续费不在旧表内,
      // 用旧表建快照会假报到账。现拉 listAgents (同
      // isDisplayMember 过滤) 建快照; 拉取失败 fail-closed
      // 转 failed, 不建会话、不报到账。
      final BillingPurchaseState next =
          await startCheckoutWithFreshSnapshot<Agent>(
        _billing,
        fetchAgents: () async {
          final List<Agent> agents =
              await ref.read(apiClientProvider).listAgents();
          if (mounted) {
            setState(() =>
                _agents = agents.where(isDisplayMember).toList());
          }
          return agents;
        },
        include: isDisplayMember,
        agentId: (Agent a) => a.agentId,
        subscriptionStatus: (Agent a) => a.subscriptionStatus,
        subscriptionExpiresAt: (Agent a) => a.subscriptionExpiresAt,
        newIdempotencyKey: () =>
            'checkout-${DateTime.now().microsecondsSinceEpoch}-'
            '${Random.secure().nextInt(1 << 31)}',
      );
      if (!mounted) return;
      if (next.phase != BillingPurchasePhase.creatingSession) return;
      setState(() => _billing = next);
      final String planId = _billing.selectedPlanId ?? '';
      final Map<String, dynamic> data = await ref
          .read(apiClientProvider)
          .createBillingCheckoutSession(
              planId, _billing.idempotencyKey ?? '');
      final CheckoutSession? session = parseCheckoutSession(data);
      if (!mounted) return;
      setState(() => _billing = session == null
          ? BillingPurchaseMachine.failed(_billing, tr('支付会话无效, 重试'))
          : BillingPurchaseMachine.sessionCreated(_billing, session));
    } catch (e) {
      // fresh 拉取失败与建会话失败同走这里: 转 failed, 不建会话。
      if (mounted) {
        setState(() => _billing = BillingPurchaseMachine.failed(
            _billing, e is ApiException ? e.message : tr('创建支付会话失败, 重试')));
      }
    } finally {
      if (mounted) setState(() => _billingSnapshotLoading = false);
    }
  }

  /// 待回跳 -> 待到账: 只刷新 Hub 订阅核验, 不本地授予权益。
  Future<void> _verifyCredit() async {
    if (_billing.phase == BillingPurchasePhase.awaitingRedirect) {
      setState(() => _billing = BillingPurchaseMachine.markPaid(_billing));
    }
    try {
      final List<Agent> agents = await ref.read(apiClientProvider).listAgents();
      if (!mounted) return;
      final List<Agent> shown = agents.where(isDisplayMember).toList();
      // 只认相对购买前快照的变化; 无快照不报到账 (fail-closed)。
      final bool credited = _billing.creditSnapshot?.isCredited(
              <String, DateTime?>{
                for (final Agent a in shown)
                  if (a.subscriptionStatus == 'valid')
                    a.agentId: a.subscriptionExpiresAt,
              }) ??
          false;
      setState(() {
        _agents = shown;
        _billing = credited
            ? BillingPurchaseMachine.creditConfirmed(_billing)
            : BillingPurchaseMachine.tick(_billing);
      });
      showGlobalError(credited ? tr('订阅已到账') : tr('尚未到账, 请稍后再核验'));
    } catch (e) {
      if (mounted) {
        setState(() => _billing = BillingPurchaseMachine.failed(
            _billing, e is ApiException ? e.message : tr('购买失败, 重试')));
      }
    }
  }

  Widget _billingPurchase() {
    final BillingPurchaseState b = _billing;
    final List<Widget> children = <Widget>[];
    // A6: 收款未开放时套餐下拉收起, 只留禁用按钮说明。
    if (b.gateOpen && b.plans != null && b.plans!.plans.isNotEmpty) {
      children.add(Row(
        children: <Widget>[
          Expanded(child: Text(tr('选择套餐'))),
          DropdownButton<String>(
            value: b.selectedPlanId,
            items: <DropdownMenuItem<String>>[
              for (final BillingPlan plan in b.plans!.plans)
                DropdownMenuItem<String>(
                    value: plan.id,
                    enabled: plan.purchasable,
                    child: Text(plan.display)),
            ],
            onChanged: b.gateOpen && !b.busy && !_billingSnapshotLoading
                ? (String? v) => setState(
                    () => _billing = b.copyWith(selectedPlanId: v))
                : null,
          ),
        ],
      ));
    }
    switch (b.phase) {
      case BillingPurchasePhase.loadingPlans:
        children.add(FilledButton(
            onPressed: null, child: Text(tr('加载套餐中'))));
      case BillingPurchasePhase.creatingSession:
        children.add(FilledButton(
            onPressed: null, child: Text(tr('创建支付会话中'))));
      case BillingPurchasePhase.awaitingRedirect:
        children.add(Text(tr('支付会话已创建, 完成支付后点下方核验')));
        children.add(FilledButton(
            onPressed: _verifyCredit, child: Text(tr('我已完成支付, 核验到账'))));
      case BillingPurchasePhase.awaitingCredit:
        children.add(Text(tr('待到账核验中')));
        children.add(FilledButton(
            onPressed: _verifyCredit, child: Text(tr('再次核验'))));
      case BillingPurchasePhase.failed:
        if (b.error != null) children.add(Text(b.error!));
        if (b.plans != null && !b.gateOpen) {
          // A6: 已知收款未开放, 不再显可点的购买重试。
          children.add(FilledButton(
              onPressed: null, child: Text(tr('收款未开放'))));
        } else {
          children.add(FilledButton(
              onPressed: () {
                setState(
                    () => _billing = BillingPurchaseMachine.retry(_billing));
                _loadBillingPlans();
              },
              child: Text(tr('重新加载套餐'))));
        }
      case BillingPurchasePhase.idle:
        children.add(FilledButton(
          onPressed:
              b.gateOpen && !_billingSnapshotLoading ? _startCheckout : null,
          child: Text(b.gateOpen ? tr('购买') : tr('收款未开放')),
        ));
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        for (final Widget c in children) ...<Widget>[
          c,
          const SizedBox(height: AppSpacing.sm),
        ],
      ],
    );
  }

  Widget _group(String title, List<Widget> children) {
    return Padding(
      padding: const EdgeInsets.only(bottom: AppSpacing.lg),
      child: GlassPanel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Text(title, style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: AppSpacing.md),
            ...children,
          ],
        ),
      ),
    );
  }

  Widget _switch(String label, String key) {
    return SwitchListTile(
      contentPadding: EdgeInsets.zero,
      title: Text(label),
      value: appPrefs.value[key] == true,
      onChanged: (bool v) async {
        try {
          await updatePref(key, v);
        } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
          showGlobalError(tr('保存设置失败, 已恢复原值'));
        }
        // 刚打开自动更新就立刻查一次, 不等下个定时复查 (#jfkinx)。
        if (key == 'autoUpdate' && v) {
          unawaited(widget.updates.check(autoDownload: true));
        }
        if (mounted) setState(() {});
      },
    );
  }

  Widget _choice(String label, String key, List<MapEntry<String, String>> options) {
    return Row(
      children: <Widget>[
        Expanded(child: Text(label)),
        DropdownButton<String>(
          value: appPrefs.value[key] as String?,
          items: <DropdownMenuItem<String>>[
            for (final MapEntry<String, String> o in options)
              DropdownMenuItem<String>(value: o.key, child: Text(o.value)),
          ],
          onChanged: (String? v) async {
            if (v == null) return;
            try {
              await updatePref(key, v);
            } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
              showGlobalError(tr('保存设置失败, 已恢复原值'));
            }
            if (mounted) setState(() {});
          },
        ),
      ],
    );
  }

  Future<void> _showSubscription(Agent agent) async {
    await showDialog<void>(
      context: context,
      builder: (BuildContext ctx) => FutureBuilder<Map<String, dynamic>>(
        future: ref.read(apiClientProvider).getAgentSubscription(agent.agentId),
        builder: (BuildContext ctx, AsyncSnapshot<Map<String, dynamic>> snap) {
          Widget body;
          if (snap.connectionState != ConnectionState.done) {
            body = const Center(child: CircularProgressIndicator());
          } else if (snap.hasError) {
            final Object? e = snap.error;
            body = Text(e is ApiException ? e.message : tr('加载订阅详情失败'));
          } else {
            final Map<String, dynamic> data = snap.data!;
            final Map<String, dynamic> sub = asJsonMap(data['subscription']);
            final String status = readString(data, 'subscription_status') ?? '';
            body = Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(trf('当前套餐: {0}', <Object?>[readString(sub, 'plan_label') ?? tr('未知')])),
                Text(trf('有效期: {0}', <Object?>[formatEt(DateTime.tryParse(readString(sub, 'expires_at') ?? ''))])),
                Text(trf('订阅状态: {0}', <Object?>[subscriptionStatusLabel(status)])),
                if (data['subscription'] == null) Text(tr('该成员暂无订阅记录')),
              ],
            );
          }
          return AlertDialog(
            title: Text(trf('{0} 的订阅', <Object?>[agent.name.isEmpty ? agent.agentId : agent.name])),
            content: SizedBox(width: 360, child: body),
            actions: <Widget>[
              TextButton(onPressed: () => Navigator.of(ctx).pop(), child: Text(tr('关闭'))),
            ],
          );
        },
      ),
    );
  }

  String get _pairingText {
    switch (widget.streamStatus) {
      case EventStreamStatus.connected:
        return tr('已配对 · SSE 长连接正常');
      case EventStreamStatus.connecting:
        return tr('连接中');
      case EventStreamStatus.disconnected:
        final String? err = widget.streamError;
        return err == null || err.isEmpty ? tr('未配对') : trf('连接失败: {0}', <Object?>[err]);
    }
  }

  Future<void> _openHubLogs() async {
    final String? dir = embeddedHub.logDir;
    if (dir == null) return;
    try {
      await Process.start('explorer.exe', <String>[dir]);
    } catch (_swE, _swSt) { logSwallowed('main.dart', _swE, _swSt);
      showGlobalError(trf('无法打开日志文件夹: {0}', <Object?>[dir]));
    }
  }

  /// 账号: 已登录显示 Google 头像 (失败回退首字母) + 打码邮箱 + 退出登录。
  Widget _accountGroup() {
    return ListenableBuilder(
      listenable: loginController,
      builder: (BuildContext context, Widget? child) {
        final LoginIdentity? identity = loginController.identity;
        if (loginController.isSignedIn && identity != null) {
          return _group(tr('账号'), <Widget>[
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: AccountAvatar(
                  initial: identity.avatarInitial,
                  imageUrl: identity.avatarUrl,
                  imageBytes: identity.avatarBytes),
              title: Text(identity.maskedEmail.isEmpty ? tr('Google 账号') : identity.maskedEmail,
                  overflow: TextOverflow.ellipsis),
              subtitle: Text(loginController.needsAvatarRefresh
                  ? tr('已用 Google 登录 · 头像还没同步, 重新登录一次即可显示')
                  : tr('已用 Google 登录 · 成员订阅与该账号绑定')),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: Wrap(
                spacing: AppSpacing.sm,
                children: <Widget>[
                  if (loginController.needsAvatarRefresh)
                    FilledButton(
                      // A6: Google 登录未配置时禁用, 不先关设置再扑空。
                      onPressed: loginController.configured
                          ? () {
                              Navigator.of(context).pop();
                              unawaited(loginController.signInWithGoogle());
                            }
                          : null,
                      child: Text(tr('重新登录刷新头像')),
                    ),
                  if (loginController.needsAvatarBackfill)
                    OutlinedButton(
                      onPressed: () =>
                          unawaited(loginController.retryAvatarBackfill()),
                      child: Text(tr('重试获取头像')),
                    ),
                  OutlinedButton(
                    onPressed: () {
                      Navigator.of(context).pop();
                      unawaited(loginController.signOut());
                    },
                    child: Text(tr('退出登录')),
                  ),
                ],
              ),
            ),
          ]);
        }
        return _group(tr('账号'), <Widget>[
          Text(tr('未登录 · 本地模式 (本机服务不需要登录)')),
          const SizedBox(height: AppSpacing.sm),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              key: const Key('settings-google-login'),
              // A6: Google 登录未配置时禁用收起, 下面给用户话说明。
              onPressed: loginController.configured
                  ? () {
                      Navigator.of(context).pop();
                      unawaited(loginController.openLoginPage());
                    }
                  : null,
              child: Text(tr('使用 Google 登录…')),
            ),
          ),
          if (!loginController.configured) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            Text(tr('Google 登录尚未配置, 可先本地使用')),
          ],
        ]);
      },
    );
  }

  /// 远程连接 (隧道): 打开后云上的 agent 凭一次性连接码连进来。
  /// 电脑关机/休眠即断; 隧道地址每次打开可能变化, 已连接的 agent
  /// 凭自己的钥匙 + 新地址重连 (重新生成连接码即可)。
  Widget _remoteGroup() {
    return ListenableBuilder(
      listenable: tunnel,
      builder: (BuildContext context, _) {
        final bool on = appPrefs.value['remoteTunnel'] == true;
        return _group(tr('远程连接'), <Widget>[
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(tr('允许云上的 agent 连进来')),
            subtitle: Text(tr('打开后生成连接码发给 agent, 它就能连上这台电脑里的 Octopus。电脑关机或休眠就会断开。')),
            value: on,
            onChanged: (bool v) async {
              await updatePref('remoteTunnel', v);
              if (v) {
                await embeddedHub.start();
                await tunnel.start();
              } else {
                await tunnel.stop();
              }
              if (mounted) setState(() {});
            },
          ),
          Text(trf('隧道状态: {0}', <Object?>[tunnelStatusLabel(switchOn: on, phase: tunnel.phase)]) +
              '${tunnel.provider != null && tunnel.phase != TunnelPhase.off ? ' (${tunnelProviderLabel(tunnel.provider!)})' : ''}'),
          if (on && tunnel.phase == TunnelPhase.off)
            Text(tr('开关已开但隧道还没启动, 点重新连接即可。')),
          if (tunnel.url != null)
            SelectableText(trf('隧道地址: {0}', <Object?>[tunnel.url])),
          if (tunnel.notice != null) Text(tunnel.notice!),
          if (tunnel.error != null) Text(tunnel.error!),
          const SizedBox(height: AppSpacing.sm),
          Align(
            alignment: Alignment.centerLeft,
            child: Wrap(
              spacing: AppSpacing.sm,
              children: <Widget>[
                FilledButton(
                  onPressed: tunnel.isConnected ? _showConnectCodeDialog : null,
                  child: Text(tr('生成连接码')),
                ),
                if (on &&
                    (tunnel.phase == TunnelPhase.off ||
                        tunnel.phase == TunnelPhase.failed))
                  OutlinedButton(
                    onPressed: () async {
                      await embeddedHub.start();
                      await tunnel.ensureStarted();
                      if (mounted) setState(() {});
                    },
                    child: Text(tr('重新连接')),
                  ),
              ],
            ),
          ),
        ]);
      },
    );
  }

  Future<void> _showConnectCodeDialog() async {
    final String? entered = await showDialog<String>(
      context: context,
      builder: (BuildContext ctx) =>
          ConnectCodeNameDialog(hint: connectCodeHint(tunnel.provider)),
    );
    if (entered == null || !mounted) return;
    final String agentName = entered.trim();
    // 弹窗内已校验, 发请求前再按最终名字/agent_id 复核一道:
    // 空名不发 (防空名码自报本体), Gemini/Perplexity 不发。
    final String derivedId =
        RegExp(r'^[a-z0-9][a-z0-9._-]{0,63}$').hasMatch(agentName.toLowerCase())
            ? agentName.toLowerCase()
            : '';
    if (!canGenerateConnectCodeFor(agentId: derivedId, name: agentName)) {
      showGlobalError(agentName.isEmpty
          ? tr('请填写成员名称')
          : tr('本体未支持: 这里不建成员档案、不生成连接码'));
      return;
    }
    try {
      final Map<String, dynamic> res =
          await ref.read(apiClientProvider).createConnectCode(
                // 中文名等不能作 agent_id 时留空, Hub 兑换时再定 id,
                // 预填名字照样优先显示。名字必填且已过本体守卫。
                agentId: derivedId,
                name: agentName,
              );
      final String connectString =
          buildConnectString((await ref.read(authStoreProvider).connectHubUrl(tunnel.url))!, res['code'] as String);
      if (!mounted) return;
      // 本体产品 (nativeOnly) 连接码由主人本人激活, 不发指令包
      // 给产品; 其余给完整指令包替代只复制不透明串。
      final bool nativeOnly = isNativeOnlyProduct(agentName);
      final String instructionPack = nativeOnly
          ? connectString
          : buildConnectInstructionPack(
              connectString: connectString,
              agentId: derivedId.isEmpty ? 'agent' : derivedId,
              name: agentName,
            );
      await showDialog<void>(
        context: context,
        builder: (BuildContext ctx) => AlertDialog(
          title: Text(trf('把这段指令发给 {0}', <Object?>[agentName])),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(tr('15 分钟内有效, 只能用一次。它照指令领自己的钥匙连进来, 连上后自动显示它的名字。')),
                const SizedBox(height: AppSpacing.sm),
                SelectableText(instructionPack),
              ],
            ),
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: connectString));
                if (ctx.mounted) Navigator.of(ctx).pop();
              },
              child: Text(tr('只复制连接码')),
            ),
            if (!nativeOnly)
              FilledButton(
                onPressed: () async {
                  await Clipboard.setData(ClipboardData(text: instructionPack));
                  if (ctx.mounted) Navigator.of(ctx).pop();
                },
                child: Text(tr('复制完整指令包')),
              ),
          ],
        ),
      );
    } catch (e) {
      showGlobalError(e is ApiException ? e.message : tr('生成连接码失败'));
    }
  }

  /// 高级设置: 连接方式。内嵌只显示状态与操作, 不显示地址 / 密钥 / 租户 ID。
  Widget _advancedGroup() {
    final bool embedded = widget.hubMode == HubMode.embedded;
    return _group(tr('高级设置'), <Widget>[
      Text(embedded ? tr('连接方式: 本机服务 (高级自托管)') : tr('连接方式: 云端 (默认)')),
      if (embedded)
        ListenableBuilder(
          listenable: embeddedHub,
          builder: (BuildContext context, _) =>
              Text(trf('本机服务: {0}', <Object?>[embeddedHubPhaseLabel(embeddedHub.phase)])),
        )
      else ...<Widget>[
        Text(trf('服务器地址: {0}', <Object?>[_hubUrl]), overflow: TextOverflow.ellipsis),
        Text(trf('团队编号: {0}', <Object?>[_tenantId.isEmpty ? tr('未填写') : _tenantId]),
            overflow: TextOverflow.ellipsis),
      ],
      Tooltip(
        message: _pairingText,
        child: Text(trf('配对状态: {0}', <Object?>[_pairingText]),
            maxLines: 2, overflow: TextOverflow.ellipsis),
      ),
      const SizedBox(height: AppSpacing.sm),
      Wrap(
        spacing: AppSpacing.sm,
        runSpacing: AppSpacing.sm,
        children: <Widget>[
          if (embedded && widget.onRestartEmbedded != null)
            OutlinedButton(
              onPressed: widget.onRestartEmbedded,
              child: Text(tr('重启本机服务')),
            ),
          if (embedded)
            TextButton(onPressed: _openHubLogs, child: Text(tr('打开日志文件夹'))),
          OutlinedButton(
            onPressed: widget.onRepair,
            child: Text(embedded ? tr('连接远程服务器…') : tr('重新配对')),
          ),
          if (!kEmbeddedHubDisabled &&
              !embedded &&
              widget.onUseEmbedded != null)
            FilledButton(
              onPressed: widget.onUseEmbedded,
              child: Text(tr('高级: 改用本机服务')),
            ),
        ],
      ),
    ]);
  }

  String _updateStateText(UpdateService u) {
    switch (u.state) {
      case UpdateState.idle:
      case UpdateState.checking:
        return tr('正在检查…');
      case UpdateState.upToDate:
        return tr('已是最新版本');
      case UpdateState.notFound:
        return tr('未找到版本清单');
      case UpdateState.available:
        return trf('有新版本 v{0}', <Object?>[u.available?.version]);
      case UpdateState.downloading:
        return tr('正在下载…');
      case UpdateState.ready:
        return tr('新版本已下载, 重启时安装');
      case UpdateState.failed:
        return trf('更新失败: {0}', <Object?>[u.error ?? tr('未知原因')]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final List<Agent> agents = _agents ?? <Agent>[];
    final int members = agents
        .where((Agent a) =>
            a.status.toLowerCase() == 'active' && a.subscriptionStatus == 'valid')
        .length;
    final Size window = MediaQuery.sizeOf(context);
    return Dialog(
      backgroundColor: Colors.transparent,
      insetPadding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
      child: ConstrainedBox(
        // 响应式上限: 宽不超过 560/窗口 90%, 高不超过 720/窗口 90%,
        // 内容区滚动、底部按钮固定可见 (DPI 缩放下逻辑高度变小也不贴边)。
        constraints: BoxConstraints(
          maxWidth: min(560.0, window.width * 0.9),
          maxHeight: min(720.0, window.height * 0.9),
        ),
        child: GlassPanel(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Text(tr('设置'), style: Theme.of(context).textTheme.titleLarge),
              const SizedBox(height: AppSpacing.md),
              Expanded(
                child: ListView(
                  children: <Widget>[
                    _accountGroup(),
                    _group(tr('语言'), <Widget>[
                      // 简中/英文真切换: tr() 字典 + appLanguage, 即时生效并持久化。
                      _choice(tr('界面语言'), 'language', <MapEntry<String, String>>[
                        MapEntry<String, String>('zh-CN', tr('简体中文')),
                        MapEntry<String, String>('en', 'English'),
                      ]),
                      _choice(tr('日期与时间'), 'timeFormat', <MapEntry<String, String>>[
                        MapEntry<String, String>('24h', tr('24 小时')),
                        MapEntry<String, String>('12h', tr('12 小时')),
                      ]),
                      _choice(tr('时区显示'), 'timezone', <MapEntry<String, String>>[
                        MapEntry<String, String>('America/New_York', tr('美东 ET')),
                        MapEntry<String, String>('system', tr('跟随系统')),
                        MapEntry<String, String>('UTC', 'UTC'),
                      ]),
                    ]),
                    _group(tr('外观'), <Widget>[
                      _choice(tr('主题'), 'theme', <MapEntry<String, String>>[
                        MapEntry<String, String>('dark', tr('夜间模式')),
                        MapEntry<String, String>('light', tr('日间模式')),
                        MapEntry<String, String>('system', tr('跟随系统')),
                      ]),
                      _switch(tr('毛玻璃'), 'glass'),
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(tr('强调色')),
                        trailing: Text(tr('紫罗兰 #8B5CFF'), style: TextStyle(color: AppColors.accent)),
                      ),
                      _switch(tr('减少动态'), 'reduceMotion'),
                      _switch(tr('紧凑列表'), 'compactList'),
                    ]),
                    _group(tr('权限'), <Widget>[
                      _switch(tr('读取本机文件'), 'permReadFiles'),
                      _switch(tr('执行命令前先批准'), 'permApproveCommands'),
                      _switch(tr('联网访问'), 'permNetwork'),
                      _switch(tr('位置信息'), 'permLocation'),
                      _switch(tr('共享诊断数据'), 'permDiagnostics'),
                    ]),
                    _group(tr('通知'), <Widget>[
                      _switch(tr('新的待批准项弹系统通知'), 'notifyNewApprovals'),
                      _switch(tr('任务完成通知'), 'notifyTaskCompleted'),
                      _switch(tr('仅在空闲时通知'), 'notifyOnlyWhenIdle'),
                    ]),
                    _group(tr('个性化设置'), <Widget>[
                      // 显式标签在输入框上方: 浮动标签上浮会压进
                      // 分区标题叠字 (用户截图), 不再用 labelText。
                      Text(tr('组织显示名称')),
                      const SizedBox(height: AppSpacing.xs),
                      TextField(
                        key: const Key('org-name-field'),
                        controller: _displayName,
                        decoration: InputDecoration(
                          hintText: tr('例如 Fleet, 显示在顶栏 Octopus 旁'),
                          floatingLabelBehavior:
                              FloatingLabelBehavior.never,
                        ),
                        onChanged: (String v) => updatePref('displayName', v)
                            .catchError((Object _) => showGlobalError(tr('保存设置失败'))),
                      ),
                      const SizedBox(height: AppSpacing.sm),
                      _choice(tr('启动时打开'), 'startPage', <MapEntry<String, String>>[
                        MapEntry<String, String>('agents', tr('工作台 (Agents)')),
                        MapEntry<String, String>('tasks', tr('任务')),
                        MapEntry<String, String>('approvals', tr('批准')),
                        MapEntry<String, String>('ledger', tr('账本')),
                        MapEntry<String, String>('workflows', tr('工作流')),
                        MapEntry<String, String>('secrets', tr('密钥库')),
                        MapEntry<String, String>('files', tr('文件')),
                        MapEntry<String, String>('tools', tr('连接器')),
                      ]),
                      _switch(tr('恢复上次会话'), 'restoreLastSession'),
                      _switch(tr('桌面通知'), 'desktopNotifications'),
                      _switch(tr('提示音'), 'sound'),
                    ]),
                    _group(tr('订阅'), <Widget>[
                      if (_agentsError != null)
                        Text(_agentsError!)
                      else if (_agents == null)
                        const LinearProgressIndicator()
                      else ...<Widget>[
                        // 用户视角: 我的套餐 / 到期日 / 成员上限已用 / 续费入口。
                        // 成员上限 Hub 未下发时显示未知, 不编数。
                        Builder(builder: (BuildContext _) {
                          final List<Agent> valid = agents
                              .where((Agent a) => a.subscriptionStatus == 'valid')
                              .toList();
                          DateTime? expiry;
                          for (final Agent a in valid) {
                            final DateTime? e = a.subscriptionExpiresAt;
                            if (e != null && (expiry == null || e.isBefore(expiry))) {
                              expiry = e;
                            }
                          }
                          return Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: <Widget>[
                              Text(trf('我的套餐: {0}', <Object?>[
                                valid.isEmpty ? tr('无有效订阅') : tr('有效')
                              ])),
                              Text(trf('到期日: {0}', <Object?>[
                                expiry == null ? tr('未知') : formatEt(expiry)
                              ])),
                              Text(trf('成员数: 已用 {0} / 上限 {1}',
                                  <Object?>[members, tr('未知')])),
                              const SizedBox(height: AppSpacing.sm),
                              FilledButton(
                                onPressed: agents.isEmpty
                                    ? null
                                    : () => _showSubscription(
                                        valid.isEmpty ? agents.first : valid.first),
                                child: Text(tr('查看订阅详情')),
                              ),
                              const SizedBox(height: AppSpacing.sm),
                              _billingPurchase(),
                            ],
                          );
                        }),
                        ExpansionTile(
                          tilePadding: EdgeInsets.zero,
                          title: Text(tr('高级: 成员订阅明细')),
                          children: <Widget>[
                            for (final Agent a in agents)
                              ListTile(
                                contentPadding: EdgeInsets.zero,
                                dense: true,
                                title: AgentIdentityRow(
                                    name: a.displayName, product: a.product),
                                trailing: Builder(builder: (BuildContext _) {
                                  final SubscriptionReminder r = subscriptionReminder(
                                      a.subscriptionStatus, a.subscriptionExpiresAt);
                                  final Color? c = switch (r.level) {
                                    SubscriptionReminderLevel.expiringSoon =>
                                      Colors.amber,
                                    SubscriptionReminderLevel.expired => Colors.red,
                                    _ => null,
                                  };
                                  return Text(
                                      r.text.isEmpty
                                          ? subscriptionStatusLabel(a.subscriptionStatus)
                                          : r.text,
                                      style: TextStyle(color: c));
                                }),
                                onTap: () => _showSubscription(a),
                              ),
                          ],
                        ),
                      ],
                    ]),
                    ListenableBuilder(
                      listenable: widget.updates,
                      builder: (BuildContext context, _) => _group(tr('软件更新'), <Widget>[
                        Text(trf('当前版本: v{0}', <Object?>[kAppVersion])),
                        Text(_updateStateText(widget.updates)),
                        if ((widget.updates.available?.notes ?? '').isNotEmpty)
                          Text(trf('新版本说明: {0}', <Object?>[widget.updates.available!.notes])),
                        _switch(tr('自动更新'), 'autoUpdate'),
                        Wrap(
                          spacing: AppSpacing.sm,
                          children: <Widget>[
                            OutlinedButton(
                              onPressed: () => widget.updates.check(
                                  autoDownload:
                                      appPrefs.value['autoUpdate'] == true),
                              child: Text(tr('检查更新')),
                            ),
                            FilledButton(
                              onPressed: widget.updates.available == null
                                  ? null
                                  : () => showUpdateDialog(context, widget.updates),
                              child: Text(tr('立即更新')),
                            ),
                          ],
                        ),
                      ]),
                    ),
                    if (widget.hubMode == HubMode.embedded) _remoteGroup(),
                    _advancedGroup(),
                  ],
                ),
              ),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  TextButton(
                    onPressed: () async {
                      appPrefs.value = Map<String, dynamic>.of(kDefaultPrefs);
                      await PrefsStore.write(appPrefs.value);
                      _displayName.text = '';
                      if (mounted) setState(() {});
                    },
                    child: Text(tr('恢复默认')),
                  ),
                  const SizedBox(width: AppSpacing.sm),
                  FilledButton(
                    onPressed: () => Navigator.of(context).pop(),
                    child: Text(tr('完成')),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NavEntry {
  const _NavEntry({required this.label, required this.icon});

  final String label;
  final IconData icon;
}

Widget _navIcon(_NavEntry entry) => Icon(entry.icon);

class _ZhHansMaterialLocalizationsDelegate
    extends LocalizationsDelegate<MaterialLocalizations> {
  const _ZhHansMaterialLocalizationsDelegate();

  @override
  bool isSupported(Locale locale) =>
      locale.languageCode == 'zh' || locale.languageCode == 'en';

  @override
  Future<MaterialLocalizations> load(Locale locale) =>
      DefaultMaterialLocalizations.load(locale);

  @override
  bool shouldReload(_ZhHansMaterialLocalizationsDelegate old) => false;
}

class _ZhHansCupertinoLocalizationsDelegate
    extends LocalizationsDelegate<CupertinoLocalizations> {
  const _ZhHansCupertinoLocalizationsDelegate();

  @override
  bool isSupported(Locale locale) =>
      locale.languageCode == 'zh' || locale.languageCode == 'en';

  @override
  Future<CupertinoLocalizations> load(Locale locale) =>
      DefaultCupertinoLocalizations.load(locale);

  @override
  bool shouldReload(_ZhHansCupertinoLocalizationsDelegate old) => false;
}

class _ZhHansWidgetsLocalizationsDelegate
    extends LocalizationsDelegate<WidgetsLocalizations> {
  const _ZhHansWidgetsLocalizationsDelegate();

  @override
  bool isSupported(Locale locale) =>
      locale.languageCode == 'zh' || locale.languageCode == 'en';

  @override
  Future<WidgetsLocalizations> load(Locale locale) =>
      DefaultWidgetsLocalizations.load(locale);

  @override
  bool shouldReload(_ZhHansWidgetsLocalizationsDelegate old) => false;
}

/// 设置页生成连接码的名字弹窗: 名字必填, 本体未支持
/// (Gemini/Perplexity) 在弹窗内就拦下并说明, 不关闭、不发请求。
/// 返回校验通过的名字, 取消返回 null。
class ConnectCodeNameDialog extends StatefulWidget {
  const ConnectCodeNameDialog({super.key, required this.hint});

  final String hint;

  @override
  State<ConnectCodeNameDialog> createState() => _ConnectCodeNameDialogState();
}

class _ConnectCodeNameDialogState extends State<ConnectCodeNameDialog> {
  final TextEditingController _name = TextEditingController();
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _submit() {
    final String agentName = _name.text.trim();
    if (agentName.isEmpty) {
      setState(() => _error = tr('请填写成员名称'));
      return;
    }
    if (!canGenerateConnectCodeFor(name: agentName)) {
      setState(
          () => _error = tr('本体未支持: 这里不建成员档案、不生成连接码'));
      return;
    }
    Navigator.of(context).pop(agentName);
  }

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    return AlertDialog(
      title: Text(tr('连接 agent')),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          TextField(
            controller: _name,
            decoration: InputDecoration(
                labelText: tr('agent 名字 (必填)'),
                hintText: tr('填成员名字, 如 xuse')),
            onChanged: (_) {
              if (_error != null) setState(() => _error = null);
            },
            onSubmitted: (_) => _submit(),
          ),
          const SizedBox(height: AppSpacing.sm),
          Text(tr('不用选产品, 但名字必填: agent 连上时会自报产品, 界面自动显示。') +
              tr('Gemini / Perplexity 本体未支持, 填这两个名字不会生成连接码。')),
          if (_error != null) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
          ],
          const SizedBox(height: AppSpacing.sm),
          Text(widget.hint),
        ],
      ),
      actions: <Widget>[
        TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: Text(tr('取消'))),
        FilledButton(onPressed: _submit, child: Text(tr('生成'))),
      ],
    );
  }
}

/// 远程 Hub 配置丢失恢复页: 更新后安全存储读不到/不全时停在这里,
/// 一键恢复快照或重新填写, 明确点选才用本地 Hub。
class _HubConfigRecoveryPage extends StatelessWidget {
  const _HubConfigRecoveryPage({
    required this.snapshot,
    required this.onRestore,
    required this.onRetry,
    required this.onUseEmbedded,
  });

  final HubConnectionSnapshot? snapshot;
  final Future<void> Function() onRestore;
  final VoidCallback onRetry;
  final Future<void> Function() onUseEmbedded;

  @override
  Widget build(BuildContext context) {
    final String? url = snapshot?.hubUrl;
    return Scaffold(
      body: Column(
        children: <Widget>[
          AppTopBar(pageTitle: tr('连接远程服务器')),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 480),
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      Text(tr('远程连接配置读不到'),
                          style: Theme.of(context).textTheme.titleLarge),
                      const SizedBox(height: 12),
                      SelectableText(url != null && url.isNotEmpty
                          ? trf('更新后没能读到已保存的远程连接配置, 已停在这里, 没有切换到本机空服务。上次连接的服务器: {0}', <Object?>[url])
                          : tr('更新后没能读到已保存的连接配置, 已停在这里, 没有切换到本机空服务。')),
                      const SizedBox(height: 20),
                      FilledButton(
                        onPressed: () => unawaited(onRestore()),
                        child: Text(tr('一键恢复上次的远程连接')),
                      ),
                      const SizedBox(height: 8),
                      TextButton(onPressed: onRetry, child: Text(tr('重试读取配置'))),
                      if (!kEmbeddedHubDisabled)
                        TextButton(
                          onPressed: () => unawaited(onUseEmbedded()),
                          child: Text(tr('高级: 改用本机服务')),
                        ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
