import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/config.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/event_stream_fallback.dart';

// #yrqyzz: 30s 回退阈值单测。阈值逻辑用等比缩小的时长实跑
// (150ms/50ms, 与 event_stream_test.dart 同风格, 不引 fake_async
// 新依赖), 真实默认值另用常量断言钉死 30s。正向断言用 waitUntil
// 轮询等条件成立 (带超时), 不靠固定 sleep 猜时序, 降 CI flaky;
// 负向/不重启断言保留固定等待, 余量 >= 40ms。
void main() {
  Future<void> waitUntil(
    bool Function() condition, {
    Duration timeout = const Duration(seconds: 2),
  }) async {
    final Stopwatch sw = Stopwatch()..start();
    while (!condition() && sw.elapsed < timeout) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    expect(
      condition(),
      isTrue,
      reason: 'waitUntil 超时 ${timeout.inMilliseconds}ms',
    );
  }

  group('EventStreamFallback 默认阈值', () {
    test('断开等待与轮询间隔都是 30s', () {
      expect(AppConfig.eventStreamFallbackAfter, const Duration(seconds: 30));
      expect(
        EventStreamFallback.defaultPollInterval,
        const Duration(seconds: 30),
      );
    });

    test('非正时长构造即 assert, 防轮询风暴', () {
      expect(
        () => EventStreamFallback(onPoll: () {}, pollInterval: Duration.zero),
        throwsAssertionError,
      );
      expect(
        () => EventStreamFallback(onPoll: () {}, fallbackAfter: Duration.zero),
        throwsAssertionError,
      );
    });
  });

  group('EventStreamFallback 阈值逻辑 (等比缩小)', () {
    EventStreamFallback make({
      required void Function() onPoll,
      void Function(bool)? onPollingChanged,
    }) {
      return EventStreamFallback(
        onPoll: onPoll,
        onPollingChanged: onPollingChanged,
        fallbackAfter: const Duration(milliseconds: 150),
        pollInterval: const Duration(milliseconds: 50),
      );
    }

    test('断开未满阈值不轮询, 满阈值后开始轮询', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 70));
      expect(fb.polling, isFalse, reason: '未满阈值不应进入轮询');
      expect(polls, 0);
      await waitUntil(() => fb.polling);
      expect(changes, <bool>[true]);
      await waitUntil(() => polls >= 2);
      fb.dispose();
    });

    test('阈值内重连成功: 不启动轮询, 不发通知', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 70));
      fb.onStatus(EventStreamStatus.connected);
      await Future<void>.delayed(const Duration(milliseconds: 180));
      expect(fb.polling, isFalse);
      expect(polls, 0);
      expect(changes, isEmpty);
      fb.dispose();
    });

    test('反复断开不重启截止时间 (P2-6)', () async {
      final EventStreamFallback fb = make(onPoll: () {});
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 90));
      // 第二次 disconnected 若重启定时器, 轮询要到 90+150=240ms;
      // 不重启则在首次断开后 150ms 即启动, 180ms 时应已轮询。
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 90));
      expect(fb.polling, isTrue, reason: '截止应从首次断开算起, 不被反复断开推迟');
      fb.dispose();
    });

    test('轮询中重连成功: 停轮询并通知', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await waitUntil(() => fb.polling);
      fb.onStatus(EventStreamStatus.connected);
      expect(fb.polling, isFalse);
      expect(changes, <bool>[true, false]);
      final int pollsAtStop = polls;
      await Future<void>.delayed(const Duration(milliseconds: 120));
      expect(polls, pollsAtStop, reason: '停轮询后不应再触发刷新');
      fb.dispose();
    });

    test('connecting 不动作, 等待期不清截止', () async {
      final EventStreamFallback idle = make(onPoll: () {});
      idle.onStatus(EventStreamStatus.connecting);
      await Future<void>.delayed(const Duration(milliseconds: 200));
      expect(idle.polling, isFalse);
      idle.dispose();

      final EventStreamFallback fb = make(onPoll: () {});
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      fb.onStatus(EventStreamStatus.connecting);
      // connecting 若清/重启截止, 150ms 截止会被推到 200ms 后;
      // 180ms 时应已轮询。
      await Future<void>.delayed(const Duration(milliseconds: 130));
      expect(fb.polling, isTrue, reason: 'connecting 不应清掉或推迟等待截止');
      fb.dispose();
    });

    test('dispose 在等待期: 不启动, 不通知, 重复 dispose 安全', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      fb.dispose();
      fb.dispose();
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 220));
      expect(fb.polling, isFalse);
      expect(polls, 0);
      expect(changes, isEmpty);
    });

    test('dispose 在轮询期: 静默停, 不回调 false', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await waitUntil(() => polls >= 1);
      fb.dispose();
      // 页面 dispose 内回调 setState 会抛错, 故不通知 false。
      expect(changes, <bool>[true]);
      expect(fb.polling, isFalse);
      final int pollsAtDispose = polls;
      await Future<void>.delayed(const Duration(milliseconds: 120));
      expect(polls, pollsAtDispose);
    });

    test('轮询中再断开不重复通知; 停后再次断开可重新进入', () async {
      int polls = 0;
      final List<bool> changes = <bool>[];
      final EventStreamFallback fb = make(
        onPoll: () => polls++,
        onPollingChanged: changes.add,
      );
      fb.onStatus(EventStreamStatus.disconnected);
      await waitUntil(() => polls >= 1);
      fb.onStatus(EventStreamStatus.disconnected);
      fb.onStatus(EventStreamStatus.disconnected);
      await Future<void>.delayed(const Duration(milliseconds: 120));
      expect(fb.polling, isTrue);
      expect(changes, <bool>[true], reason: '轮询中再断开不应重复通知');
      fb.onStatus(EventStreamStatus.connected);
      expect(changes, <bool>[true, false]);
      fb.onStatus(EventStreamStatus.disconnected);
      await waitUntil(() => fb.polling);
      expect(changes, <bool>[true, false, true]);
      fb.dispose();
    });
  });
}
