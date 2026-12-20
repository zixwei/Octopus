/// 侧栏角标刷新信号 (壳层单一刷新入口, #340 B1-R2)。
///
/// 本地变更 (markRead/markUnread/归档/取消归档/删除/批量/
/// 批准/拒绝等) 不产生 SSE 事件, 页内只刷自己的列表时侧栏
/// 角标会挂旧数直到切页。修法在共享层: ApiClient 的计数相关
/// 变更成功后发本信号, 主壳监听后统一刷新角标与待批准数;
/// 各页不复制刷新逻辑, 导航切换刷新保留作兜底。
class BadgeRefreshSignal {
  final Set<void Function()> _listeners = <void Function()>{};
  int _requests = 0;

  /// 累计请求次数 (测试断言用)。
  int get requests => _requests;

  void addListener(void Function() listener) => _listeners.add(listener);

  void removeListener(void Function() listener) =>
      _listeners.remove(listener);

  /// 发一次刷新请求。单个监听者抛错不影响其他监听者, 也不
  /// 回传给已成功的变更调用方 (变更已生效, 不能因角标刷新
  /// 失败被误报为变更失败)。
  void request() {
    _requests++;
    for (final void Function() listener
        in List<void Function()>.of(_listeners)) {
      try {
        listener();
      } catch (_) {
        // 角标刷新失败保留旧值, 与拉取失败口径一致。
      }
    }
  }
}

/// 全局单例: ApiClient 发信号, 主壳监听。
final BadgeRefreshSignal badgeRefreshSignal = BadgeRefreshSignal();

/// 计数相关本地变更成功后调用 (ApiClient 共享层统一发)。
void requestBadgeRefresh() => badgeRefreshSignal.request();
