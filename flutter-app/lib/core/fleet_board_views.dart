import 'l10n.dart';
import 'models.dart';

/// taskflow 第 3 步前端任务板五视图推导 (设计 v2 窄补 B1-B8,
/// sha 9378da3e)。纯函数, widget 只呈现; 状态推导只认 board
/// 字段, 前端不二次推断后端语义。

enum FleetBoardView { claimable, inProgress, pendingHandoff, inReview, owner }

/// 深链视图名 (B3: ?view=review 等)。
String fleetViewName(FleetBoardView view) => switch (view) {
      FleetBoardView.claimable => 'claimable',
      FleetBoardView.inProgress => 'in_progress',
      FleetBoardView.pendingHandoff => 'pending_handoff',
      FleetBoardView.inReview => 'review',
      FleetBoardView.owner => 'owner',
    };

FleetBoardView? fleetViewFromName(String? name) => switch (name) {
      'claimable' => FleetBoardView.claimable,
      'in_progress' => FleetBoardView.inProgress,
      'pending_handoff' => FleetBoardView.pendingHandoff,
      'review' => FleetBoardView.inReview,
      'owner' => FleetBoardView.owner,
      _ => null,
    };

const Set<String> kFleetKnownStatuses = <String>{
  'open',
  'pending_handoff',
  'claimed',
  'in_progress',
  'blocked',
  'in_review',
  'suspended',
  'done',
  'void',
};

/// 暂不可领原因 (B2 三档, 只从 task_view 现有字段推导)。
enum UnclaimableReason {
  frozen,
  blockingRelease,
  waitingQuestion,
  waitingDependency,
  backendExcluded,
}

class UnclaimableCard {
  const UnclaimableCard(this.task, this.reason,
      [this.dependencyId, this.dependencyKnown = true, this.blockingId]);
  final FleetTask task;
  final UnclaimableReason reason;

  /// waitingDependency 时未 done 的依赖 id (不在 tasks 集时也照标,
  /// 文案加「依赖未知」由 dependencyKnown 区分)。
  final String? dependencyId;
  final bool dependencyKnown;

  /// blockingRelease 时堵版卡 id。
  final String? blockingId;
}

/// 五视图推导结果。守恒 (B1): claimableView + inProgress +
/// pendingHandoff + inReview + done + voided == board.tasks 总数。
class FleetBoardViews {
  FleetBoardViews._(this.board);

  factory FleetBoardViews.of(FleetBoard board) {
    final FleetBoardViews v = FleetBoardViews._(board);
    v._derive();
    return v;
  }

  final FleetBoard board;

  /// 待领上段「可领」: board.claimable id 序原样, 前端不重排。
  final List<FleetTask> claimableTasks = <FleetTask>[];

  /// 待领下段「暂不可领」: open 且不在 claimable 集, 按 id 序。
  final List<UnclaimableCard> unclaimable = <UnclaimableCard>[];

  /// 进行中: claimed/in_progress/blocked/suspended, lease 升序
  /// (无 lease 排后, 同刻按 id)。
  final List<FleetTask> inProgress = <FleetTask>[];

  /// 进行中末尾未知状态小节 (计入进行中徽标, 不丢卡)。
  final List<FleetTask> unknownStatus = <FleetTask>[];
  final List<FleetTask> pendingHandoff = <FleetTask>[];
  final List<FleetTask> inReview = <FleetTask>[];
  final List<FleetTask> done = <FleetTask>[];
  final List<FleetTask> voided = <FleetTask>[];

  /// 待主人决定: resolver 归一 user 且未决 (与计数同源同函数)。
  final List<FleetQuestion> ownerQuestions = <FleetQuestion>[];

  int get claimableBadge => claimableTasks.length + unclaimable.length;
  int get inProgressBadge => inProgress.length + unknownStatus.length;
  int get pendingHandoffBadge => pendingHandoff.length;
  int get inReviewBadge => inReview.length;
  int get ownerBadge => ownerQuestions.length;

  int badgeFor(FleetBoardView view) => switch (view) {
        FleetBoardView.claimable => claimableBadge,
        FleetBoardView.inProgress => inProgressBadge,
        FleetBoardView.pendingHandoff => pendingHandoffBadge,
        FleetBoardView.inReview => inReviewBadge,
        FleetBoardView.owner => ownerBadge,
      };

  /// 守恒断言用: 五视图卡数 + done + void。
  int get accountedCards =>
      claimableBadge +
      inProgressBadge +
      pendingHandoffBadge +
      inReviewBadge +
      done.length +
      voided.length;

  void _derive() {
    final Map<String, FleetTask> byId = <String, FleetTask>{
      for (final FleetTask t in board.tasks) t.taskId: t,
    };
    final Set<String> claimableIds = board.claimable.toSet();
    // 上段严格按 claimable 原序; id 不在 tasks 集或非 open 的
    // claimable 条目不渲染成卡 (后端一致性问题不编造卡), 但
    // open 卡只要 id 在 claimable 集就不进下段 (以 claimable 为准)。
    final Set<String> seenClaimable = <String>{};
    final Set<String> downshifted = <String>{};
    for (final String id in board.claimable) {
      // B-1: 重复 id 只出一张卡 (规范化层已去重, 此处防直构)。
      if (!seenClaimable.add(id)) continue;
      final FleetTask? t = byId[id];
      if (t == null || t.status != 'open') continue;
      // B2 v3: 冻结/堵版卡前端下移暂不可领, 可领段相对序不变。
      if (t.claimFrozen || _blockerFor(t) != null) {
        downshifted.add(id);
      } else {
        claimableTasks.add(t);
      }
    }
    final Set<String> doneIds = <String>{
      for (final FleetTask t in board.tasks)
        if (t.status == 'done') t.taskId,
    };
    for (final FleetTask t in board.tasks) {
      switch (t.status) {
        case 'open':
          if (!claimableIds.contains(t.taskId) ||
              downshifted.contains(t.taskId)) {
            unclaimable.add(_reasonFor(t, byId, doneIds));
          }
        case 'pending_handoff':
          pendingHandoff.add(t);
        case 'claimed':
        case 'in_progress':
        case 'blocked':
        case 'suspended':
          inProgress.add(t);
        case 'in_review':
          inReview.add(t);
        case 'done':
          done.add(t);
        case 'void':
          voided.add(t);
        default:
          unknownStatus.add(t);
      }
    }
    unclaimable.sort((UnclaimableCard a, UnclaimableCard b) =>
        a.task.taskId.compareTo(b.task.taskId));
    inProgress.sort((FleetTask a, FleetTask b) {
      final DateTime? ea = a.leaseExpires;
      final DateTime? eb = b.leaseExpires;
      if (ea == null && eb == null) return a.taskId.compareTo(b.taskId);
      if (ea == null) return 1;
      if (eb == null) return -1;
      final int c = ea.compareTo(eb);
      return c != 0 ? c : a.taskId.compareTo(b.taskId);
    });
    ownerQuestions.addAll(board.questions.where(isOwnerQuestion));
  }

  /// B2 v3 堵版判定与后端 _release_blocker 同式: 另一卡
  /// blocking_release 且 priority 更高且未 done/void; 多个取
  /// priority 最高, 同 priority 取 id 最小。
  FleetTask? _blockerFor(FleetTask t) {
    FleetTask? best;
    for (final FleetTask o in board.tasks) {
      if (o.taskId == t.taskId || !o.blockingRelease) continue;
      if (o.priority <= t.priority) continue;
      if (o.status == 'done' || o.status == 'void') continue;
      if (best == null ||
          o.priority > best.priority ||
          (o.priority == best.priority &&
              o.taskId.compareTo(best.taskId) < 0)) {
        best = o;
      }
    }
    return best;
  }

  UnclaimableCard _reasonFor(
    FleetTask t,
    Map<String, FleetTask> byId,
    Set<String> doneIds,
  ) {
    // 优先级写死 (B2 v3): 冻结 > 堵版 > 等决议 Q > 等依赖 >
    // 后端未列入。
    if (t.claimFrozen) {
      return UnclaimableCard(t, UnclaimableReason.frozen);
    }
    final FleetTask? blocker = _blockerFor(t);
    if (blocker != null) {
      return UnclaimableCard(
          t, UnclaimableReason.blockingRelease, null, true, blocker.taskId);
    }
    if (t.unresolved.isNotEmpty) {
      return UnclaimableCard(t, UnclaimableReason.waitingQuestion);
    }
    for (final String dep in t.dependsOn) {
      if (!doneIds.contains(dep)) {
        return UnclaimableCard(
            t, UnclaimableReason.waitingDependency, dep, byId.containsKey(dep));
      }
    }
    return UnclaimableCard(t, UnclaimableReason.backendExcluded);
  }
}

/// resolver 归一 (B4): trim + 小写 == 'user' 且 resolution 为空
/// (null/空串/纯空白) 才进待主人决定; 非字符串按未知不进。
/// 入视图判定与状态条计数共用此函数, 不出现计数列表对不上。
bool isOwnerQuestion(FleetQuestion q) {
  final Object? resolver = q.resolverRaw;
  if (resolver is! String) return false;
  if (resolver.trim().toLowerCase() != 'user') return false;
  final Object? resolution = q.resolutionRaw;
  if (resolution == null) return true;
  if (resolution is String) return resolution.trim().isEmpty;
  return false;
}

/// presence 六态文字标 (B5): 每点必带文字, 颜色只作辅助;
/// 未知 state 原值照显。无 offline (那是租约心跳口径)。
String fleetPresenceLabel(String state) => switch (state) {
      'working' => tr('工作中'),
      'idle' => tr('空闲'),
      'blocked' => tr('卡住'),
      'done' => tr('已交付'),
      'lost' => tr('失联'),
      'not_connected' => tr('未连接'),
      _ => state.isEmpty ? tr('未知') : state,
    };

/// ack_stage 阶梯文案, 与后端 #368 常量对齐 (constants.py:
/// 10 分再提醒 / 20 分查心跳 / 30 分改派或卡住)。
String fleetAckStageLabel(int stage) => switch (stage) {
      0 => tr('等待接手 (未到 10 分钟提醒)'),
      1 => tr('已提醒 (10 分钟档)'),
      2 => tr('查心跳中 (20 分钟档)'),
      3 => tr('已到改派档 (30 分钟)'),
      _ => trf('ack 阶梯 {0}', <Object?>[stage]),
    };

/// category 醒目标 (后端 TASK_CATEGORIES = ('', 'payment', 'r01'),
/// task_view 把 '' 呈现为 'ordinary'): 付款/R-01 标, 其余不标。
String? fleetCategoryLabel(String category) =>
    switch (category.trim().toLowerCase()) {
      'payment' => tr('付款类'),
      'r01' => 'R-01',
      _ => null,
    };

/// 服务端校准时钟 (B6): 以 board 响应 server_time/Date 头为锚,
/// 本地单调时钟流逝推进; 无锚降级设备时钟, calibrated=false
/// 页面明示「时钟未校准」。
class FleetServerClock {
  FleetServerClock(
      {DateTime Function()? deviceNow, Duration Function()? monotonic})
      : _deviceNow = deviceNow ?? DateTime.now,
        _monotonic = monotonic;

  final DateTime Function() _deviceNow;
  final Duration Function()? _monotonic;
  final Stopwatch _stopwatch = Stopwatch()..start();
  DateTime? _serverAnchor;
  Duration _monoAnchor = Duration.zero;

  bool get calibrated => _serverAnchor != null;

  Duration get _mono => _monotonic?.call() ?? _stopwatch.elapsed;

  void anchor(DateTime? serverNow) {
    if (serverNow == null) return;
    _serverAnchor = serverNow.toUtc();
    _monoAnchor = _mono;
  }

  DateTime now() {
    final DateTime? anchor = _serverAnchor;
    if (anchor == null) return _deviceNow().toUtc();
    return anchor.add(_mono - _monoAnchor);
  }
}

/// 租约呈现判定 (B6): 过期红标双条件 (校准 now >= lease_expires
/// 且后端 heartbeat lease_expired), 只有本地算到期标黄等确认;
/// 恰到期显已到期不显 0/负数; 无到期时间不倒计时。
enum FleetLeaseState {
  none,
  remaining,
  dueAwaitingBackend,
  dueNoHeartbeat,
  expired,
}

/// B6 v3 心跳匹配键写死: holder + current_attempt 与 heartbeat
/// role + attempt_id 双键相等; attempt_id 空不匹配任何卡;
/// 同键多行取 at 最新。
FleetHeartbeat? fleetHeartbeatFor(FleetBoard board, FleetTask task) {
  final String? holder = task.holder;
  final String? attempt = task.currentAttempt;
  if (holder == null || holder.isEmpty || attempt == null ||
      attempt.isEmpty) {
    return null;
  }
  FleetHeartbeat? best;
  for (final FleetHeartbeat h in board.heartbeats) {
    if (h.role != holder || h.attemptId != attempt) continue;
    if (best == null ||
        (h.at != null && (best.at == null || h.at!.isAfter(best.at!)))) {
      best = h;
    }
  }
  return best;
}

class FleetLeaseView {
  const FleetLeaseView(this.state, this.text);
  final FleetLeaseState state;
  final String text;
}

FleetLeaseView fleetLeaseView(
  FleetTask task, {
  required DateTime now,
  required bool backendLeaseExpired,
  bool hasHeartbeat = true,
}) {
  final DateTime? expires = task.leaseExpires;
  if (expires == null) {
    return FleetLeaseView(FleetLeaseState.none, tr('无租约到期时间'));
  }
  final Duration left = expires.toUtc().difference(now.toUtc());
  if (left > Duration.zero) {
    final int minutes = left.inMinutes;
    final String text = minutes < 60
        ? trf('租约剩 {0} 分钟', <Object?>[minutes])
        : trf('租约剩 {0} 小时 {1} 分', <Object?>[minutes ~/ 60, minutes % 60]);
    return FleetLeaseView(FleetLeaseState.remaining, text);
  }
  if (backendLeaseExpired ||
      (!hasHeartbeat &&
          (task.holder == null || task.holder!.isEmpty))) {
    return FleetLeaseView(FleetLeaseState.expired, tr('租约已过期'));
  }
  if (!hasHeartbeat) {
    // B6 v3 无心跳行且 holder 非空: 黄标不红, 后端未确认不误报。
    return FleetLeaseView(
      FleetLeaseState.dueNoHeartbeat,
      tr('租约到期, 无心跳记录'),
    );
  }
  return FleetLeaseView(
    FleetLeaseState.dueAwaitingBackend,
    tr('租约到期, 等后端确认'),
  );
}

/// 相对时长文案 (presence at / 等待时长共用校准时钟):
/// null 标从未上报由调用方处理; 未来时刻标刚刚不显负数 (B5)。
String fleetRelativeText(DateTime at, DateTime now) {
  final Duration d = now.toUtc().difference(at.toUtc());
  if (d <= const Duration(minutes: 1)) return tr('刚刚');
  if (d.inMinutes < 60) return trf('{0} 分钟前', <Object?>[d.inMinutes]);
  if (d.inHours < 24) return trf('{0} 小时前', <Object?>[d.inHours]);
  return trf('{0} 天前', <Object?>[d.inDays]);
}

/// 等待时长文案 (待接手/未回): 负数归零不显负。
String fleetWaitingText(DateTime since, DateTime now) {
  Duration d = now.toUtc().difference(since.toUtc());
  if (d.isNegative) d = Duration.zero;
  if (d.inMinutes < 60) return trf('已等 {0} 分钟', <Object?>[d.inMinutes]);
  if (d.inHours < 24) {
    return trf('已等 {0} 小时 {1} 分', <Object?>[d.inHours, d.inMinutes % 60]);
  }
  return trf('已等 {0} 天', <Object?>[d.inDays]);
}

/// B7 单字段 stale 合并: 新板字段 bad 时保留上次好数据并记
/// stale 字段集; missing 不保留 (显未知); ok 恢复自动清 stale。
({FleetBoard board, Set<String> staleFields, Set<String> retainedFields})
    mergeFleetBoard(
  FleetBoard? previous,
  FleetBoard next,
) {
  final Set<String> stale = <String>{};
  final Set<String> retained = <String>{};
  FleetBoard board = next;
  if (previous == null) {
    for (final MapEntry<String, FleetFieldState> e
        in next.fieldStates.entries) {
      if (e.value == FleetFieldState.bad) stale.add(e.key);
    }
    return (board: board, staleFields: stale, retainedFields: retained);
  }
  if (next.fieldState('claimable') == FleetFieldState.bad &&
      previous.fieldState('claimable') == FleetFieldState.ok) {
    board = board.copyWith(claimable: previous.claimable);
    stale.add('claimable');
    retained.add('claimable');
  } else if (next.fieldState('claimable') == FleetFieldState.bad) {
    stale.add('claimable');
  }
  if (next.fieldState('questions') == FleetFieldState.bad) {
    if (previous.fieldState('questions') == FleetFieldState.ok) {
      board = board.copyWith(questions: previous.questions);
      retained.add('questions');
    }
    stale.add('questions');
  }
  if (next.fieldState('named_acks') == FleetFieldState.bad) {
    if (previous.fieldState('named_acks') == FleetFieldState.ok) {
      board = board.copyWith(
        namedAcksOpen: previous.namedAcksOpen,
        namedAcksOldestSeconds: previous.namedAcksOldestSeconds,
      );
      retained.add('named_acks');
    }
    stale.add('named_acks');
  }
  if (next.fieldState('presence') == FleetFieldState.bad) {
    if (previous.fieldState('presence') == FleetFieldState.ok) {
      board = board.copyWith(
        presenceCore: previous.presenceCore,
        presenceOthers: previous.presenceOthers,
      );
      retained.add('presence');
    }
    stale.add('presence');
  }
  // B-2: 派生/单区字段坏形状同样进 stale 集, 界面据此渲染
  // stale 点 (in_review/pending_handoff 派生兜底, heartbeats/
  // action_cards 单区 stale), 不只写 fieldState。
  for (final String key in <String>[
    'in_review',
    'pending_handoff',
    'heartbeats',
    'action_cards',
  ]) {
    if (next.fieldState(key) == FleetFieldState.bad) stale.add(key);
  }
  return (board: board, staleFields: stale, retainedFields: retained);
}

/// B4 v3 决议错误判别 (状态码加刷新判别, 不解析英文 detail):
/// 409/404 先刷新 board 再判 Q 状态; 其余保留未决可重试。
enum FleetResolveVerdict {
  resolvedShown,
  rejectedRetry,
  gone,
  unsupported,
  failedRetry,
  identityError,
}

FleetResolveVerdict fleetResolveVerdict({
  required int? statusCode,
  required FleetBoard refreshed,
  required String questionId,

  /// 刷新是否真的拿到并应用了新板 (拉取失败保留旧板 = false)。
  required bool refreshFresh,

  /// questions 是否为保留的上次好数据 (新板该字段坏形状)。
  bool questionsRetained = false,
}) {
  if (statusCode == 401 || statusCode == 403) {
    return FleetResolveVerdict.identityError;
  }
  if (statusCode != 409 && statusCode != 404) {
    return FleetResolveVerdict.failedRetry;
  }
  // B-1: 只许在新鲜且 questions 字段完好的板上判 verdict;
  // 刷新失败的旧板/保留的旧 questions 一律 failedRetry,
  // 不误判 unsupported 关掉决议入口, 不误判 gone/resolved。
  if (!refreshFresh ||
      questionsRetained ||
      refreshed.fieldState('questions') != FleetFieldState.ok) {
    return FleetResolveVerdict.failedRetry;
  }
  FleetQuestion? q;
  for (final FleetQuestion e in refreshed.questions) {
    if (e.questionId == questionId) q = e;
  }
  if (q == null) return FleetResolveVerdict.gone;
  final Object? resolution = q.resolutionRaw;
  final bool resolved =
      resolution != null &&
      !(resolution is String && resolution.trim().isEmpty);
  if (resolved) return FleetResolveVerdict.resolvedShown;
  return statusCode == 404
      ? FleetResolveVerdict.unsupported
      : FleetResolveVerdict.rejectedRetry;
}
