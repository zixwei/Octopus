import 'dart:async';

import 'package:flutter/widgets.dart';

import 'config.dart';
import 'event_stream.dart';

/// SSE 断开回退轮询控制器 (#yrqyzz)。
///
/// 六个页面此前各复制一份相同逻辑: 断开后等
/// [AppConfig.eventStreamFallbackAfter] (30s) 仍未恢复才开始轮询,
/// 轮询间隔 30s, 重连成功即停。抽到这里统一实现并可单测,
/// 页面只传刷新回调与状态变化回调。
///
/// 语义与原页面实现一致:
/// - 截止时间从首次断开算起 (PR #51 P2-6), 反复收到 disconnected
///   不重启等待定时器;
/// - 等待期间重连成功, 取消等待, 不启动轮询;
/// - 已在轮询时重连成功, 停轮询; 轮询中再收到 disconnected 不动作;
/// - connecting 状态不动作 (原页面只处理 connected/disconnected),
///   等待期收到 connecting 不清截止, 到期照常进入轮询;
/// - dispose 静默停: 不回调 onPollingChanged。页面在自身 dispose
///   里调用本方法时 mounted 仍为 true, 回调里 setState 会抛错,
///   故 dispose 路径不通知 (与原页面 dispose 只 cancel 定时器一致)。
///
/// 回调约定: [onPoll] 与 onPollingChanged 不得同步抛错, 控制器不
/// 吞异常 (与原页面 Timer.periodic 直调刷新一致); 异步刷新失败由
/// 页面自己的 load 方法处理。
class EventStreamFallback with WidgetsBindingObserver {
  EventStreamFallback({
    required void Function() onPoll,
    void Function(bool polling)? onPollingChanged,
    Duration fallbackAfter = AppConfig.eventStreamFallbackAfter,
    Duration pollInterval = defaultPollInterval,
    Duration visiblePollInterval = defaultVisiblePollInterval,
  }) : assert(fallbackAfter > Duration.zero, 'fallbackAfter must be positive'),
       assert(pollInterval > Duration.zero, 'pollInterval must be positive'),
       assert(
         visiblePollInterval > Duration.zero,
         'visiblePollInterval must be positive',
       ),
       _onPoll = onPoll,
       _onPollingChanged = onPollingChanged,
       _fallbackAfter = fallbackAfter,
       _pollInterval = pollInterval,
       _visiblePollInterval = visiblePollInterval {
    // B6: lifecycle signal source. resumed = visible; anything else
    // (paused/hidden/inactive/detached) counts as not visible.
    // No binding yet (plain unit tests, headless use): skip observer
    // registration, onVisibilityChanged still works when fed manually.
    try {
      final WidgetsBinding binding = WidgetsBinding.instance;
      // M4: initial visibility from lifecycle, not恒 true.
      final AppLifecycleState? state = binding.lifecycleState;
      _visible = state == null || state == AppLifecycleState.resumed;
      binding.addObserver(this);
      _observerRegistered = true;
      // M5: desktop focus signal wired, not just defined.
      FocusManager.instance.addListener(_onFocusManagerChanged);
    } catch (_) {
      // Binding not initialized (plain test/headless): manual
      // onVisibilityChanged still works.
      _observerRegistered = false;
    }
  }

  /// 默认轮询间隔。单测直接钉此常量, 防改小导致刷新风暴。
  static const Duration defaultPollInterval = Duration(seconds: 30);

  /// SSE 断开且页面可见时的轮询间隔 (B6 状态机)。
  static const Duration defaultVisiblePollInterval = Duration(seconds: 5);

  final void Function() _onPoll;
  final void Function(bool polling)? _onPollingChanged;
  final Duration _fallbackAfter;
  final Duration _pollInterval;
  final Duration _visiblePollInterval;
  bool _visible = true;
  bool _sseConnected = false;
  bool _observerRegistered = false;

  /// 当前是否可见 (测试与页面状态展示用)。
  bool get visible => _visible;

  /// 当前生效的轮询间隔: 断开+可见 5s, 断开+不可见 30s。
  Duration get currentPollInterval =>
      _visible ? _visiblePollInterval : _pollInterval;

  Timer? _fallbackTimer;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  /// 是否已进入回退轮询 (页面据此显示「离线-轮询中」等状态)。
  bool get polling => _polling;

  /// 喂入 SSE 状态变化。页面在 status 订阅里调用。
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    onVisibilityChanged(state == AppLifecycleState.resumed);
  }

  /// M5: 窗口焦点信号 (桌面): 获得焦点视为可见并立即刷新 (断开时),
  /// 失去焦点不改可见性 (窗口仍可能可见, 轮询间隔不变)。
  void _onFocusManagerChanged() {
    onFocusChanged(FocusManager.instance.primaryFocus != null);
  }

  void onFocusChanged(bool focused) {
    if (focused) onVisibilityChanged(true);
  }

  /// 可见性变化 (B6): 恢复可见立即刷新一次并按可见间隔重排轮询;
  /// 转不可见按 30s 重排。SSE 连通时不轮询, 只记状态。
  void onVisibilityChanged(bool visible) {
    if (_disposed || visible == _visible) return;
    _visible = visible;
    if (_polling) {
      _restartPollTimer();
      if (visible) _onPoll();
    } else if (visible && !_sseConnected) {
      // B9: 断开时恢复可见一律立即刷新, 含 fallback 等待窗口内。
      _onPoll();
    }
  }

  void _restartPollTimer() {
    _pollTimer?.cancel();
    _pollTimer = Timer.periodic(currentPollInterval, (_) => _onPoll());
  }

  void onStatus(EventStreamStatus status) {
    if (_disposed) return;
    if (status == EventStreamStatus.connected) {
      _sseConnected = true;
      _stop(notify: true);
    } else if (status == EventStreamStatus.disconnected) {
      _sseConnected = false;
      // 已在轮询时不重排等待定时器, 避免冗余 Timer 到期空转。
      if (_polling) return;
      // ??= : 截止从首次断开算起, 反复断开不重启 (P2-6)。
      _fallbackTimer ??= Timer(_fallbackAfter, () {
        _fallbackTimer = null;
        if (_disposed) return;
        _startPolling();
      });
    }
    // connecting: 不动作, 不清等待截止, 不停轮询。
  }

  void _startPolling() {
    if (_disposed || _pollTimer != null) return;
    // 先置齐状态再回调: 回调里重入 dispose/onStatus 时状态一致。
    // 注: 首个 onPoll 在进入轮询后一个 pollInterval 才触发,
    // 与原页面一致 (2026-12-16 核六页 _startFallbackPolling 原文:
    // 均为 Timer.periodic, 进入轮询时不立即刷新)。
    _pollTimer = Timer.periodic(currentPollInterval, (_) => _onPoll());
    _polling = true;
    _onPollingChanged?.call(true);
  }

  void _stop({required bool notify}) {
    _fallbackTimer?.cancel();
    _fallbackTimer = null;
    _pollTimer?.cancel();
    _pollTimer = null;
    if (_polling) {
      _polling = false;
      if (notify) _onPollingChanged?.call(false);
    }
  }

  /// 页面 dispose 时调用; 静默停, 不回调; 之后 onStatus 不再动作。
  /// 重复调用安全。
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    if (_observerRegistered) {
      try {
        FocusManager.instance.removeListener(_onFocusManagerChanged);
        WidgetsBinding.instance.removeObserver(this);
      } catch (_) {
        // binding 已消失, 无需注销。
      }
      _observerRegistered = false;
    }
    _stop(notify: false);
  }
}
