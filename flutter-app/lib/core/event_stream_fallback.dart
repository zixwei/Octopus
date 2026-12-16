import 'dart:async';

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
class EventStreamFallback {
  EventStreamFallback({
    required void Function() onPoll,
    void Function(bool polling)? onPollingChanged,
    Duration fallbackAfter = AppConfig.eventStreamFallbackAfter,
    Duration pollInterval = defaultPollInterval,
  }) : assert(fallbackAfter > Duration.zero, 'fallbackAfter must be positive'),
       assert(pollInterval > Duration.zero, 'pollInterval must be positive'),
       _onPoll = onPoll,
       _onPollingChanged = onPollingChanged,
       _fallbackAfter = fallbackAfter,
       _pollInterval = pollInterval;

  /// 默认轮询间隔。单测直接钉此常量, 防改小导致刷新风暴。
  static const Duration defaultPollInterval = Duration(seconds: 30);

  final void Function() _onPoll;
  final void Function(bool polling)? _onPollingChanged;
  final Duration _fallbackAfter;
  final Duration _pollInterval;

  Timer? _fallbackTimer;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  /// 是否已进入回退轮询 (页面据此显示「离线-轮询中」等状态)。
  bool get polling => _polling;

  /// 喂入 SSE 状态变化。页面在 status 订阅里调用。
  void onStatus(EventStreamStatus status) {
    if (_disposed) return;
    if (status == EventStreamStatus.connected) {
      _stop(notify: true);
    } else if (status == EventStreamStatus.disconnected) {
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
    _pollTimer = Timer.periodic(_pollInterval, (_) => _onPoll());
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
    _stop(notify: false);
  }
}
