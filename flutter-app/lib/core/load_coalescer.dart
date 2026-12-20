import 'dart:async';

/// 在途加载合并 (聊天转圈根修, 2026-12-20):
///
/// 慢链路 (用户在中国大陆经洛杉矶 VPN 连俄勒冈 Hub) 下, 一次 timeline
/// 拉取可达数秒。SSE 事件 / 发送回声 / 切页都会再触发加载, 若每次都
/// 新发一个 GET, 慢读叠慢读占满每主机连接池, 发送 POST 也排在读
/// 后面, 消息一直转圈、点哪都卡。
///
/// 语义:
/// - 同时只跑一个任务; 在途期间的重复请求只标 dirty, 不新发。
/// - 在途任务结束后若 dirty, 立刻再跑一次 (只补一次, 不管期间来了
///   多少次请求), 保证最终拿到最新数据。
/// - 每次实际执行带递增 generation; 任务 await 回来后用 [isCurrent]
///   自查: 期间有更新请求 (dirty) 或已有更新一代在跑时, 本次结果
///   已旧, 必须丢弃, 不得覆盖新数据 (旧响应晚到)。
/// - 所有调用方的 Future 都在最终那次执行结束后才完成; 任务抛错
///   时全部调用方收到同一个错误, 且 coalescer 复位可再用。
class LoadCoalescer {
  bool _inFlight = false;
  bool _dirty = false;
  int _generation = 0;
  final List<Completer<void>> _waiters = <Completer<void>>[];

  bool get inFlight => _inFlight;
  int get generation => _generation;

  /// [generation] 是否仍是最新一代且期间没有更新请求。
  bool isCurrent(int generation) => generation == _generation && !_dirty;

  Future<void> run(Future<void> Function(int generation) task) {
    final Completer<void> waiter = Completer<void>();
    _waiters.add(waiter);
    if (_inFlight) {
      _dirty = true;
      return waiter.future;
    }
    _inFlight = true;
    unawaited(_drain(task));
    return waiter.future;
  }

  Future<void> _drain(Future<void> Function(int generation) task) async {
    Object? error;
    StackTrace? stackTrace;
    do {
      _dirty = false;
      final int generation = ++_generation;
      try {
        await task(generation);
        error = null;
        stackTrace = null;
      } catch (e, st) {
        // 本次失败但期间已有更新请求: 仍补跑一次, 不让旧失败吞掉
        // 新请求; 补跑成功则错误清掉。
        error = e;
        stackTrace = st;
      }
    } while (_dirty);
    _finish(error, stackTrace);
  }

  void _finish(Object? error, StackTrace? stackTrace) {
    _inFlight = false;
    _dirty = false;
    final List<Completer<void>> waiters = List<Completer<void>>.of(_waiters);
    _waiters.clear();
    for (final Completer<void> waiter in waiters) {
      if (error == null) {
        waiter.complete();
      } else {
        waiter.completeError(error, stackTrace);
      }
    }
  }
}
