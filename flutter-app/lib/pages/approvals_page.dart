import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth_store.dart';
import '../core/connect_instruction.dart';
import '../core/connectable_agents.dart';
import '../core/errors.dart';
import '../core/event_stream.dart';
import '../core/event_stream_fallback.dart';
import '../core/models.dart';
import '../core/tunnel.dart';
import 'agents_page.dart' show kSeedAgentIds;
import '../theme/app_theme.dart';
import '../widgets/app_top_bar.dart';
import '../core/l10n.dart';
import '../core/app_log.dart';

enum _ApprovalFilter { all, pending, granted, denied }

/// 待接入成员加载状态: 只有成功加载过才算 settled。未 settled 时
/// 不得宣称「全部处理完了/暂无审批」——成员准入还未知 (B1)。
enum _MembersState { loading, loaded, failed }

// 批准成功相位: 短暂展示对勾+已批准, 供 AnimatedSwitcher 形变切换。
// 空闲/处理中由 _decidingIds 表达, 不设未用枚举值 (analyze unused_field)。
enum _ApprovePhase { success }

class ApprovalsPage extends ConsumerStatefulWidget {
  const ApprovalsPage({super.key, this.eventStream});

  /// 测试注入假 SSE 流 (与 AgentsPage 同形); 为空时自建真流。
  final EventStream? eventStream;

  @override
  ConsumerState<ApprovalsPage> createState() => _ApprovalsPageState();
}

class _ApprovalsPageState extends ConsumerState<ApprovalsPage> {
  List<Approval> _approvals = [];
  // 待接入成员 (Pending) 没有审批记录, 单独列出, 免得 Agents 页
  // 显示等批准、批准页却说全部处理完了 (真机 2026-12-12 23:44 ET)。
  List<Agent> _pendingMembers = [];
  // P0 操作卡 (fleet.action_card) 走同一个审批流; 这里只用来补卡片详情。
  FleetBoard _fleet = FleetBoard.empty;
  // P1: fleet 拉取代次 + settled/陈旧标记。拉取失败不得宣称
  // 「全部处理完了」(任务待审未知), 旧响应后到不得覆盖新结果。
  int _fleetGeneration = 0;
  bool _fleetLoadedOnce = false;
  bool _fleetStale = false;
  bool _loading = true;
  String? _error;
  // 点「权限」导航默认进待批准 (用户 2026-12-19 定); 页面每次进入
  // 重建 state, 默认 pending 即每次都落在待处理 tab。
  _ApprovalFilter _filter = _ApprovalFilter.pending;
  String? _expandedId;
  // 正在批准/拒绝的审批 id: 按钮禁用+转圈, 防重复点, 也让用户
  // 看见请求在路上 (Hub 经 Funnel 慢时确认后曾长时间无反应)。
  final Set<String> _decidingIds = <String>{};
  // 加载代次: 旧请求后到不得覆盖新结果 (SSE 刷新与手动重试竞态)。
  int _loadGeneration = 0;
  _MembersState _membersState = _MembersState.loading;
  // 成员加载独立代次: 成员重试只重成员, 不打回已渲染的审批。
  int _membersGeneration = 0;
  // 审批是否成功加载过 + 静默刷新失败后数据陈旧标记: 陈旧时
  // 不宣称「全部处理完了」, 也不整页报错盖住已渲染数据 (KL1)。
  bool _approvalsLoadedOnce = false;
  bool _approvalsStale = false;
  bool _membersStale = false;
  // 一键批准进行中: 防重入 + 禁用单个按钮, 免得批内混入手动操作。
  bool _bulkApproving = false;
  int _bulkDone = 0;
  int _bulkTotal = 0;
  // 一键验收进行中 + 正在验收的任务卡 id (决策收件箱任务分组)。
  bool _bulkReviewing = false;
  final Set<String> _reviewingTaskIds = <String>{};
  // 批准按钮动画相位: success 态短暂展示约 650ms 后清除。
  final Map<String, _ApprovePhase> _approvePhase = <String, _ApprovePhase>{};
  // 已生效的 always-allow 授权, 权限页展示并可撤销。
  List<ApprovalGrant> _grants = <ApprovalGrant>[];
  // 正在撤销的授权 id: 防重复点。
  final Set<String> _revokingGrantIds = <String>{};
  // 授权列表拉取失败标记 (M6): 显示陈旧提示, 不静默装空。
  bool _grantsStale = false;
  // 服务端待审总数 (counts 口径); null 时回退已载长度。
  int? _serverPendingCount;

  // SSE 驱动刷新 (#yrqyzz); 仅在 SSE 断开超过 eventStreamFallbackAfter
  // 仍未恢复时启用 30s 降级轮询, UI 标"离线-轮询中", 恢复即停。
  EventStream? _eventStream;
  StreamSubscription<HubEvent>? _eventSubscription;
  StreamSubscription<EventStreamStatus>? _statusSubscription;
  Timer? _refreshDebounce;
  bool _fallbackPolling = false;
  late final EventStreamFallback _fallback = EventStreamFallback(
    onPoll: () => _load(silent: true),
    onPollingChanged: (bool polling) {
      if (mounted) setState(() => _fallbackPolling = polling);
    },
  );

  @override
  void initState() {
    super.initState();
    _load();
    _startEventStream();
  }

  @override
  void dispose() {
    _refreshDebounce?.cancel();
    _fallback.dispose();
    unawaited(_eventSubscription?.cancel());
    unawaited(_statusSubscription?.cancel());
    if (widget.eventStream == null) {
      unawaited(_eventStream?.dispose());
    }
    super.dispose();
  }
  void _startEventStream() {
    final EventStream stream = widget.eventStream ??
        EventStream(
          authStore: ref.read(authStoreProvider),
        );
    _eventStream = stream;
    _eventSubscription = stream.events.listen((HubEvent event) {
      if (event.type.startsWith('approval.') ||
          event.type.startsWith('agent.') ||
          event.type == 'fleet.decision_needed' ||
          event.type == 'resync') {
        _scheduleRefresh();
      }
    });
    _statusSubscription = stream.status.listen((EventStreamStatus status) {
      if (!mounted) return;
      _fallback.onStatus(status);
    });
    stream.connect();
  }

  void _scheduleRefresh() {
    ref.read(apiClientProvider).invalidateGetCache();
    _refreshDebounce?.cancel();
    _refreshDebounce = Timer(const Duration(milliseconds: 300), () {
      if (!mounted) return;
      _load(silent: true);
    });
  }

  Future<void> _load({bool silent = false}) async {
    final int generation = ++_loadGeneration;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final client = ref.read(apiClientProvider);
      final List<Approval> pending = <Approval>[];
      final Set<String> pendingIds = <String>{};
      for (int page = 0;; page++) {
        final List<Approval> batch = await client.listApprovals(
            status: 'pending', limit: 200, offset: page * 200);
        int added = 0;
        for (final Approval a in batch) {
          if (pendingIds.add(a.approvalId)) {
            pending.add(a);
            added++;
          }
        }
        if (batch.length < 200 || added == 0) break;
      }
      // counts 只校标题数字, 不挡首屏: 后台拉, 到手再刷标题。
      unawaited(() async {
        try {
          final int n = await client.pendingApprovalCount();
          if (mounted && generation == _loadGeneration) {
            setState(() => _serverPendingCount = n);
          }
        } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);}
      }());
      final List<Approval> rest = await client.listApprovals(limit: 200);
      final Set<String> seen = pending.map((Approval a) => a.approvalId).toSet();
      final List<Approval> approvals = <Approval>[
        ...pending,
        ...rest.where((Approval a) => !seen.contains(a.approvalId)),
      ];
      if (!mounted || generation != _loadGeneration) return;
      // 审批到手先渲染。待接入成员是补充信息, 后台加载:
      // /agents 经 Funnel 实测 22-41s, 串行等它曾让已到手的
      // 审批列表整页转圈近一分钟 (2026-12-19 真机)。
      setState(() {
        _approvals = approvals;
        _loading = false;
        _error = null;
        _approvalsLoadedOnce = true;
        _approvalsStale = false;
        // 每轮重启成员加载; 已 settled 的保留上次成功结论防闪烁,
        // 未 settled 的回到 loading (失败不是 settled)。
        if (_membersState != _MembersState.loaded) {
          _membersState = _MembersState.loading;
        }
      });
      unawaited(_loadPendingMembers());
      unawaited(_loadGrants());
      // 决策收件箱: 任务验收待审与权限批准同屏 (操作卡详情也靠它)。
      unawaited(_loadFleet());
    } catch (e) {
      if (!mounted || generation != _loadGeneration) return;
      setState(() {
        _loading = false;
        if (silent && _approvalsLoadedOnce) {
          // 静默刷新失败保留已渲染数据, 只标陈旧 (KL1)。
          _approvalsStale = true;
        } else {
          _error = _loadErrorMessage(e);
        }
      });
    }
  }

  Future<void> _loadPendingMembers() async {
    final int generation = ++_membersGeneration;
    try {
      final List<Agent> pendingMembers =
          (await ref.read(apiClientProvider).listAgents())
              .where((Agent a) =>
                  a.status.toLowerCase() == 'pending' &&
                  !kSeedAgentIds.contains(a.agentId))
              .toList();
      if (!mounted || generation != _membersGeneration) return;
      setState(() {
        _pendingMembers = pendingMembers;
        _membersState = _MembersState.loaded;
        _membersStale = false;
      });
    } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
      if (!mounted || generation != _membersGeneration) return;
      // 成员列表拿不到时仍显示审批记录, 不整页报错; 但未 settled
      // 不得宣称全部处理完。已 settled 的刷新失败保留成员卡,
      // 只标陈旧, 不降级成 failed 与可见卡片矛盾。
      setState(() {
        if (_membersState == _MembersState.loaded) {
          _membersStale = true;
        } else {
          _membersState = _MembersState.failed;
        }
      });
    }
  }

  /// 成员加载失败时只重成员, 不打回已渲染的审批列表。
  void _retryMembers() {
    setState(() => _membersState = _MembersState.loading);
    unawaited(_loadPendingMembers());
  }

  /// 「全部处理完了」只在审批与成员都 settled 且数据不陈旧时成立。
  bool get _allDoneClaimable =>
      !_loading &&
      _error == null &&
      _pendingCount == 0 &&
      _ownerReviewTasks.isEmpty &&
      _membersState == _MembersState.loaded &&
      _fleetLoadedOnce &&
      !_fleetStale &&
      !_approvalsStale &&
      !_membersStale;

  String? get _subtitle {
    if (_loading || _error != null) return null;
    if (_allDoneClaimable) return tr('全部处理完了');
    if (_fleetStale) {
      return tr('任务验收待审没拉到, 可能还有待处理事项');
    }
    if (!_fleetLoadedOnce && _pendingCount == 0) {
      return tr('任务验收待审加载中, 还不能确认全部处理完');
    }
    switch (_membersState) {
      case _MembersState.loading:
        return _pendingCount == 0
            ? tr('待接入成员加载中, 还不能确认全部处理完')
            : tr('待接入成员加载中, 待处理计数可能还会增加');
      case _MembersState.failed:
        return tr('待接入成员没拉到, 可能还有待处理事项');
      case _MembersState.loaded:
        return (_approvalsStale || _membersStale)
            ? tr('列表可能不是最新, 刷新成功后自动更新')
            : null;
    }
  }

  /// 说清真因: 超时是 Hub/中继慢 (SSE 可能仍连着), 不是让用户查网络。
  String _loadErrorMessage(Object e) {
    if (e is ApiException && e.code == 'timeout') {
      return tr('Hub 响应太慢, 加载超时。连接可能仍在, 点重试再拉一次');
    }
    if (e is ApiException && e.code == 'network_error') {
      return tr('连不上 Hub, 审批列表没拉到。点重试再拉一次');
    }
    return e is ApiException ? e.message : tr('加载审批列表失败');
  }

  static const String _actionCardOperation = 'fleet.action_card';

  Future<void> _loadFleet() async {
    final int generation = ++_fleetGeneration;
    try {
      final FleetBoard board = await ref.read(apiClientProvider).getFleetBoard();
      if (!mounted || generation != _fleetGeneration) return;
      setState(() {
        _fleet = board;
        _fleetLoadedOnce = true;
        _fleetStale = false;
      });
    } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
      if (!mounted || generation != _fleetGeneration) return;
      // P1: 失败标陈旧, 保留已渲染分组, 阻断 all-done 宣称。
      setState(() => _fleetStale = true);
    }
  }

  List<Approval> get _filtered {
    switch (_filter) {
      case _ApprovalFilter.all:
        return _approvals;
      case _ApprovalFilter.pending:
        return _approvals.where((a) => a.status == 'pending').toList();
      case _ApprovalFilter.granted:
        return _approvals.where((a) => a.status == 'granted').toList();
      case _ApprovalFilter.denied:
        return _approvals.where((a) => a.status == 'denied').toList();
    }
  }

  // 一键批准唯一谓词 (B1): 只有例行 8 类动作可批量批准, 与
  // always-allow 同一集合。操作卡/预算/工作流等 R-01 项必须逐项
  // 审看, 绝不进一键批准。计数/标签/批量循环/按钮显隐全走此谓词。
  // 精确集合成员判定: 拼写变体 (MCP.SEND_TASK 等) 不进批量,
  // fail-safe; 后端对真实行做规范化, 无合法项损失。
  bool _bulkEligible(Approval a) =>
      a.status == 'pending' && _alwaysAllowOperations.contains(a.operation);

  // 一键批准的 N: 只数可批量项 (不含 R-01, 不含待接入成员)。
  int get _pendingApprovalCount => _approvals.where(_bulkEligible).length;

  // 须逐项审看的待处理项数 (R-01 等), 按钮旁提示。
  int get _individualReviewCount => _approvals
      .where((Approval a) => a.status == 'pending' && !_bulkEligible(a))
      .length;

  Future<void> _decide(Approval approval, bool approve) async {
    // 防重复点 + 一键批准进行中不允许手动插队。
    if (_decidingIds.contains(approval.approvalId) || _bulkApproving) return;
    // 批准不再弹原因框 (用户 2026-12-19 定: 审批不需要原因);
    // 拒绝保留原因框, 拒绝理由对申请人更有价值。
    String reason = '';
    if (!approve) {
      final String? input = await _promptReason(tr('拒绝审批'));
      if (input == null || !mounted) return;
      reason = input;
    }
    setState(() => _decidingIds.add(approval.approvalId));
    try {
      final client = ref.read(apiClientProvider);
      final Approval updated = approve
          ? await client.approveApproval(approval.approvalId, reason)
          : await client.denyApproval(approval.approvalId, reason);
      if (!mounted) return;
      if (approve) {
        // 先播约 650ms 成功动画 (对勾+已批准), 再把行更新为已批准,
        // 让用户确认点击生效, 免得行立刻变化把动画截断。
        setState(() =>
            _approvePhase[approval.approvalId] = _ApprovePhase.success);
        await Future<void>.delayed(const Duration(milliseconds: 650));
        if (!mounted) return;
      }
      // 成功即时更新本行+提示, 不只靠 SSE 事件 (事件漏收曾表现为
      // 点了确认无反应); 再静默全量刷新对齐徽标与待接入成员。
      setState(() {
        _approvals = _approvals
            .map((Approval a) =>
                a.approvalId == updated.approvalId ? updated : a)
            .toList();
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(approve ? tr('已批准') : tr('已拒绝'))),
      );
      unawaited(_load(silent: true));
    } catch (e) {
      if (!mounted) return;
      final bool timedOut = e is ApiException && e.code == 'timeout';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(timedOut
              ? tr('Hub 响应太慢, 结果未知。正在刷新核对, 还在待处理再点一次')
              : (e is ApiException
                  ? e.message
                  : (approve ? tr('批准失败') : tr('拒绝失败')))),
        ),
      );
      if (timedOut) {
        // 超时结果未知: 等刷新核对完才恢复按钮 (KL2), 免得重复
        // 批准已生效的; 刷新本身也慢时封顶等待, 不无限禁用。
        try {
          await _load(silent: true).timeout(const Duration(seconds: 30));
        } on TimeoutException {
          // 刷新未在封顶内回来: 恢复按钮, 陈旧标记已由 _load 处理。
        }
      } else {
        // 非超时错误也后台刷新对齐 (KL5), 如已被别处处理。
        unawaited(_load(silent: true));
      }
    } finally {
      if (mounted) {
        setState(() {
          _decidingIds.remove(approval.approvalId);
          _approvePhase.remove(approval.approvalId);
        });
      }
    }
  }


  // 一键批准例行权限: 服务端一请求批量 (B1 谓词同集合), 不弹框;
  // R-01 项不碰。老 Hub 无批量端点 (404) 回退逐条顺序批准,
  // 单项失败不中断整批, 失败项留在待处理。
  Future<void> _approveAll() async {
    if (_bulkApproving) return;
    final List<Approval> pending = _approvals.where(_bulkEligible).toList();
    if (pending.isEmpty) return;
    setState(() {
      _bulkApproving = true;
      _bulkDone = 0;
      _bulkTotal = pending.length;
    });
    final client = ref.read(apiClientProvider);
    try {
      final Map<String, dynamic> result =
          await client.approveAllRoutineApprovals();
      if (!mounted) return;
      // P2/B-P2-R2: degraded 响应 (数字缺失/非数字/非整数/超快照/
      // 负数) 按结果未知处理: 不 toInt 截断伪造数字, 不乐观标记
      // (计数相等不证集合相等, 快照外新到项会被误标), 只靠刷新
      // 对齐真实集合。
      final Object? okRaw = result['approved'];
      final Object? remainingRaw = result['remaining_pending'];
      final num? okNum = okRaw is num ? okRaw : null;
      final num? remainingNum =
          remainingRaw is num ? remainingRaw : null;
      bool isCount(num? v) =>
          v != null && v.isFinite && v == v.truncate();
      final bool degraded = !isCount(okNum) ||
          !isCount(remainingNum) ||
          okNum! < 0 ||
          remainingNum! < 0 ||
          okNum > pending.length;
      if (degraded) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
                tr('Hub 响应太慢, 结果未知。正在刷新核对, 还在待处理再点一次')),
          ),
        );
        return;
      }
      final int ok = okNum.toInt();
      final int remaining = remainingNum.toInt();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(remaining > 0
              ? trf('已批准 {0} 项, 仍有 {1} 项待审需逐项处理',
                  <Object?>[ok, remaining])
              : trf('已批准 {0} 项', <Object?>[ok])),
        ),
      );
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.statusCode == 404) {
        await _approveAllLegacy(pending);
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(e.code == 'timeout'
                ? tr('Hub 响应太慢, 结果未知。正在刷新核对, 还在待处理再点一次')
                : e.message),
          ),
        );
      }
    } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(tr('批准失败'))),
      );
    } finally {
      if (mounted) {
        setState(() => _bulkApproving = false);
        unawaited(_load(silent: true));
      }
    }
  }

  /// 老 Hub 回退: 逐条顺序批准 (原一键批准实现)。
  Future<void> _approveAllLegacy(List<Approval> pending) async {
    final client = ref.read(apiClientProvider);
    int ok = 0;
    final List<String> failed = <String>[];
    for (final Approval approval in pending) {
      if (!mounted) return;
      setState(() => _decidingIds.add(approval.approvalId));
      try {
        final Approval updated =
            await client.approveApproval(approval.approvalId, '');
        if (!mounted) return;
        setState(() {
          _approvals = _approvals
              .map((Approval a) =>
                  a.approvalId == updated.approvalId ? updated : a)
              .toList();
        });
        ok++;
      } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
        failed.add('${approval.operation} · ${approval.requestedBy} · '
            '${approval.approvalId.length > 8 ? approval.approvalId.substring(0, 8) : approval.approvalId}');
      } finally {
        if (mounted) {
          setState(() {
            _decidingIds.remove(approval.approvalId);
            _bulkDone++;
          });
        }
      }
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(failed.isNotEmpty
            ? trf('已批准 {0} 项, 失败 {1} 项: {2}',
                <Object?>[ok, failed.length, failed.join(', ')])
            : trf('已批准 {0} 项', <Object?>[ok])),
      ),
    );
  }

  // ---- 决策收件箱: 任务验收待审分组 ----
  // 与权限批准同屏但不混批: 验收绑交付证据, 只收主人本人能验收
  // 的卡 (ownerCanReview); 他人验收的只显示等谁, 不给按钮。
  List<FleetTask> get _inReviewTasks => _fleet.inReviewTasks;
  List<FleetTask> get _ownerReviewTasks =>
      _inReviewTasks.where((FleetTask t) => t.ownerCanReview).toList();

  Future<void> _reviewFleetTask(FleetTask task, bool accept) async {
    if (_reviewingTaskIds.contains(task.taskId) || _bulkReviewing) return;
    setState(() => _reviewingTaskIds.add(task.taskId));
    try {
      await ref.read(apiClientProvider).reviewFleetTask(task.taskId, accept);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(accept ? tr('验收通过') : tr('已退回'))),
      );
      unawaited(_loadFleet());
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
            content:
                Text(trf('验收操作失败: {0}', <Object?>[e]))),
      );
    } finally {
      if (mounted) {
        setState(() => _reviewingTaskIds.remove(task.taskId));
      }
    }
  }

  Future<void> _acceptAllOwnerReview() async {
    if (_bulkReviewing) return;
    // P4: 批量查在途集, 单卡验收进行中的卡不进批量 (防双入口
    // 并发重复提交; 后端 in_review 守卫是第二道)。
    final List<FleetTask> tasks = _ownerReviewTasks
        .where((FleetTask t) => !_reviewingTaskIds.contains(t.taskId))
        .toList();
    if (tasks.isEmpty) return;
    final List<String> lines = <String>[
      for (final FleetTask t in tasks.take(20))
        '· ${t.title.isEmpty ? t.taskId : t.title}',
      if (tasks.length > 20)
        trf('…另有 {0} 张', <Object?>[tasks.length - 20]),
    ];
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (BuildContext dialogContext) => AlertDialog(
        title: Text(trf('一键验收 ({0})', <Object?>[tasks.length])),
        content: SingleChildScrollView(
          child: Text(
            tr('只验收下面这些由你验收的待审任务; 验收人是别人的和高风险动作不在内。') +
                '\n\n' +
                lines.join('\n'),
          ),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: Text(tr('取消'))),
          FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: Text(tr('全部验收通过'))),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() {
      _bulkReviewing = true;
      _reviewingTaskIds.addAll(tasks.map((FleetTask t) => t.taskId));
    });
    int done = 0;
    final List<String> failed = <String>[];
    for (final FleetTask task in tasks) {
      if (!mounted) return;
      try {
        await ref
            .read(apiClientProvider)
            .reviewFleetTask(task.taskId, true);
        done++;
      } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
        failed.add(task.taskId);
      }
    }
    if (!mounted) return;
    setState(() {
      _bulkReviewing = false;
      _reviewingTaskIds
          .removeAll(tasks.map((FleetTask t) => t.taskId));
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(failed.isNotEmpty
            ? trf('已验收 {0} 张, 失败 {1} 张: {2}',
                <Object?>[done, failed.length, failed.join(', ')])
            : trf('已验收 {0} 张', <Object?>[done])),
      ),
    );
    unawaited(_loadFleet());
  }

  Widget _buildFleetReviewCard(ThemeData theme) {
    final List<FleetTask> tasks = _inReviewTasks;
    final int mine = _ownerReviewTasks
        .where((FleetTask t) => !_reviewingTaskIds.contains(t.taskId))
        .length;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(children: <Widget>[
              Expanded(
                child: Text(trf('任务验收待审 ({0})', <Object?>[tasks.length]),
                    style: theme.textTheme.titleMedium),
              ),
              if (mine > 0)
                FilledButton.tonal(
                  onPressed: _bulkReviewing ? null : _acceptAllOwnerReview,
                  child: Text(_bulkReviewing
                      ? tr('验收中…')
                      : trf('一键验收 ({0})', <Object?>[mine])),
                ),
            ]),
            const SizedBox(height: AppSpacing.xs),
            Text(
              tr('验收看交付成果, 与上面的权限批准分开; 只一键验收由你验收的卡。'),
              style: theme.textTheme.bodySmall,
            ),
            for (final FleetTask t in tasks) ...<Widget>[
              const SizedBox(height: AppSpacing.sm),
              Row(children: <Widget>[
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(t.title.isEmpty ? t.taskId : t.title),
                      Text(
                        trf('舰队 {0} · 派单: {1} · 验收: {2}', <Object?>[
                          t.taskId,
                          t.dispatcher ?? '-',
                          t.reviewer ?? '-',
                        ]),
                        style: theme.textTheme.bodySmall,
                      ),
                    ],
                  ),
                ),
                if (t.ownerCanReview) ...<Widget>[
                  FilledButton(
                    onPressed: (_bulkReviewing ||
                            _reviewingTaskIds.contains(t.taskId))
                        ? null
                        : () => _reviewFleetTask(t, true),
                    child: Text(tr('验收通过')),
                  ),
                  const SizedBox(width: AppSpacing.sm),
                  OutlinedButton(
                    onPressed: (_bulkReviewing ||
                            _reviewingTaskIds.contains(t.taskId))
                        ? null
                        : () => _reviewFleetTask(t, false),
                    child: Text(tr('退回')),
                  ),
                ] else
                  Text(
                    trf('等 {0} 验收',
                        <Object?>[t.reviewer ?? t.dispatcher ?? '-']),
                    style: theme.textTheme.bodySmall,
                  ),
              ]),
            ],
          ],
        ),
      ),
    );
  }

  // always-allow 授权列表: 拉取失败不打断主流程, 但标陈旧 (M6),
  // 页面提示列表可能不是最新, 不静默装空误导撤销判断。
  Future<void> _loadGrants() async {
    try {
      final List<ApprovalGrant> grants =
          await ref.read(apiClientProvider).listApprovalGrants();
      if (!mounted) return;
      setState(() {
        _grants = grants;
        _grantsStale = false;
      });
    } catch (_swE, _swSt) { logSwallowed('approvals_page.dart', _swE, _swSt);
      if (!mounted) return;
      setState(() => _grantsStale = true);
    }
  }

  // 始终允许: 批准这一项, 并给同一申请人+同一动作类型设持久授权,
  // 以后同类申请自动放行; 权限页授权列表里可撤销。
  Future<void> _alwaysAllow(Approval approval) async {
    if (_decidingIds.contains(approval.approvalId) || _bulkApproving) return;
    setState(() => _decidingIds.add(approval.approvalId));
    try {
      final Approval updated = await ref
          .read(apiClientProvider)
          .alwaysAllowApproval(approval.approvalId);
      if (!mounted) return;
      setState(() =>
          _approvePhase[approval.approvalId] = _ApprovePhase.success);
      await Future<void>.delayed(const Duration(milliseconds: 650));
      if (!mounted) return;
      setState(() {
        _approvals = _approvals
            .map((Approval a) =>
                a.approvalId == updated.approvalId ? updated : a)
            .toList();
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(trf('已设为始终允许: {0} 的 {1}',
              <Object?>[approval.requestedBy, approval.operation])),
        ),
      );
      unawaited(_loadGrants());
      unawaited(_load(silent: true));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
              e is ApiException ? e.message : tr('设置始终允许失败')),
        ),
      );
    } finally {
      if (mounted) {
        setState(() {
          _decidingIds.remove(approval.approvalId);
          _approvePhase.remove(approval.approvalId);
        });
      }
    }
  }

  Future<void> _revokeGrant(ApprovalGrant grant) async {
    if (_revokingGrantIds.contains(grant.grantId)) return;
    setState(() => _revokingGrantIds.add(grant.grantId));
    try {
      await ref.read(apiClientProvider).revokeApprovalGrant(grant.grantId);
      if (!mounted) return;
      setState(() =>
          _grants = _grants.where((g) => g.grantId != grant.grantId).toList());
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(trf('已撤销始终允许: {0} 的 {1}',
              <Object?>[grant.requestedBy, grant.operation])),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(e is ApiException ? e.message : tr('撤销失败')),
        ),
      );
    } finally {
      if (mounted) {
        setState(() => _revokingGrantIds.remove(grant.grantId));
      }
    }
  }

  // 与后端 ALWAYS_ALLOW_OPERATIONS 对齐: 只有例行消息/状态动作可
  // 始终允许, 操作卡/预算/工作流/花钱删除类不出现此按钮。
  static const Set<String> _alwaysAllowOperations = <String>{
    'rest.send_task',
    'rest.send_message',
    'rest.group_send',
    'rest.post_blackboard',
    'rest.update_task_status',
    'mcp.send_task',
    'mcp.send_message',
    'mcp.group_send',
    'mcp.post_blackboard',
    'mcp.update_task_status',
  };

  Widget _buildGrantsCard(ThemeData theme) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(tr('始终允许'), style: theme.textTheme.titleMedium),
            const SizedBox(height: AppSpacing.xs),
            Text(
              tr('以下申请人+动作以后自动放行, 不限目标与内容, 不再逐项批准。撤销后恢复审批。'),
              style: theme.textTheme.bodySmall,
            ),
            for (final ApprovalGrant grant in _grants)
              Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                        trf('{0} · {1}',
                            <Object?>[grant.requestedBy, grant.operation]),
                        style: theme.textTheme.bodyMedium),
                  ),
                  TextButton(
                    onPressed: _revokingGrantIds.contains(grant.grantId)
                        ? null
                        : () => _revokeGrant(grant),
                    child: _revokingGrantIds.contains(grant.grantId)
                        ? const SizedBox(
                            width: 14,
                            height: 14,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Text(tr('撤销')),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }

  Future<String?> _promptReason(String title) async {
    final controller = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          title: Text(title),
          content: TextField(
            controller: controller,
            decoration: InputDecoration(labelText: tr('原因 (可留空)')),
            maxLines: 3,
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: Text(tr('取消')),
            ),
            FilledButton(
              onPressed: () => Navigator.of(dialogContext).pop(controller.text),
              child: Text(tr('确认')),
            ),
          ],
        );
      },
    );
  }

  String _statusLabel(String status) {
    switch (status) {
      case 'pending':
        return tr('待处理');
      case 'granted':
        return tr('已批准');
      case 'denied':
        return tr('已拒绝');
      default:
        return status;
    }
  }

  String _kindLabel(String? kind) {
    switch (kind) {
      case 'irreversible':
        return tr('不可逆');
      case 'spend':
        return tr('花钱');
      case 'overreach':
        return tr('越权');
      default:
        return tr('高风险动作');
    }
  }

  String _formatDateTime(DateTime? dt) {
    if (dt == null) return '-';
    final DateTime local = dt.toLocal();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} ${two(local.hour)}:${two(local.minute)}';
  }

  /// 大白话后果说明: 只覆盖已知操作, 其余按"操作 + 目标"如实描述, 不编后果。
  String _consequence(Approval a) {
    switch (a.operation) {
      case 'budget.limit.set':
        return trf('批准后, 可以把租户 {0} 的预算限额改成申请里的金额。', <Object?>[a.target]);
      case _actionCardOperation:
        final FleetActionCard? card = _fleet.cardForApproval(a.approvalId);
        final String what = card?.action ?? a.reason;
        return trf('操作卡 {0}: 批准后, {1} 可以执行一次「{2}」。', <Object?>[a.target, a.requestedBy, what]) +
            tr('只有你能批准; 卡片只是记录。');
      default:
        return trf('批准后, 将允许对「{0}」执行「{1}」。', <Object?>[a.target, a.operation]);
    }
  }

  int get _pendingCount =>
      (_serverPendingCount ??
          _approvals.where((Approval a) => a.status == 'pending').length) +
      _pendingMembers.length;

  bool get _showPendingMembers =>
      _filter == _ApprovalFilter.all || _filter == _ApprovalFilter.pending;

  /// 待接入成员是否本体未支持 (按最终 agentId/名字/自报产品判定)。
  bool _codeBlockedFor(Agent agent) => !canGenerateConnectCodeFor(
        agentId: agent.agentId,
        name: agent.displayName,
        product: agent.product,
      );

  Future<void> _makeCodeFor(Agent agent) async {
    if (_codeBlockedFor(agent)) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(tr('本体未支持: 这里不建成员档案、不生成连接码'))));
      return;
    }
    try {
      final Map<String, dynamic> res =
          await ref.read(apiClientProvider).createConnectCode(
                agentId: agent.agentId,
                name: agent.displayName,
                // 已知产品就预填 vendor, redeem 落库 product 不靠自报。
                vendor: agent.product,
              );
      if (!mounted) return;
      final String connectString =
          buildConnectString((await ref.read(authStoreProvider).connectHubUrl(tunnel.url))!, res['code'] as String);
      // 完整指令包替代只复制不透明串 (同 Agents 页连接弹窗口径);
      // 本体产品 (nativeOnly) 连接码由主人本人激活, 不发指令包。
      final bool nativeOnly = isNativeOnlyProduct(agent.product) ||
          isNativeOnlyProduct(agent.displayName);
      final String instructionPack = nativeOnly
          ? connectString
          : buildConnectInstructionPack(
              connectString: connectString,
              agentId: agent.agentId,
              name: agent.displayName,
              product: agent.product.isEmpty ? null : agent.product,
            );
      await showDialog<void>(
        context: context,
        builder: (BuildContext ctx) => AlertDialog(
          title: Text(trf('把这段指令发给 {0}', <Object?>[agent.displayName])),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(tr('15 分钟内有效, 只能用一次。它照指令连进来就会自动接入, 不用再批准。')),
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
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(e is ApiException ? e.message : tr('生成连接码失败'))));
    }
  }

  Widget _buildPendingMemberCard(ThemeData theme, Agent agent) {
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Text(trf('成员准入 · {0}', <Object?>[agent.displayName]),
                      style: theme.textTheme.titleMedium),
                ),
                Chip(label: Text(tr('还没连上'))),
              ],
            ),
            const SizedBox(height: AppSpacing.xs),
            if (_codeBlockedFor(agent))
              Text(tr('本体未支持: 这里不建成员档案、不生成连接码。') +
                  tr('API 模型成员只是模型自动应答, 不是本体, ') +
                  tr('不带你的历史会话/任务。'))
            else
              Text(tr('档案已建好, 它还没连进来。不用批准接入: ') +
                  tr('生成连接码发给它, 它凭连接码连进来就会自动接入。')),
            const SizedBox(height: AppSpacing.sm),
            ListenableBuilder(
              listenable: tunnel,
              builder: (BuildContext context, _) => Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  if (!tunnel.isConnected && !ref.read(authStoreProvider).isRemote)
                    Expanded(
                        child: Text(tr('远程连接还没打开: 先到设置里打开「远程连接」。'))),
                  FilledButton(
                    onPressed: (!_codeBlockedFor(agent) &&
                            (tunnel.isConnected ||
                                ref.read(authStoreProvider).isRemote))
                        ? () => _makeCodeFor(agent)
                        : null,
                    child: Text(tr('生成连接码')),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final items = _filtered;
    return Scaffold(
      body: Padding(
        padding: PageHeader.pagePadding,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            PageHeader(
              title: _pendingCount > 0
                  ? trf('待批准、{0} 项 · 需你处理', <Object?>[_pendingCount])
                  : tr('待批准'),
              subtitle: _subtitle,
            ),
            const SizedBox(height: AppSpacing.md),
            Wrap(
              spacing: AppSpacing.sm,
              children: [
                _buildFilterChip(tr('全部'), _ApprovalFilter.all),
                _buildFilterChip(tr('待处理'), _ApprovalFilter.pending),
                _buildFilterChip(tr('已批准'), _ApprovalFilter.granted),
                _buildFilterChip(tr('已拒绝'), _ApprovalFilter.denied),
                if (_fallbackPolling)
                  Text(tr('离线-轮询中'), style: theme.textTheme.labelMedium),
              ],
            ),
            if (_pendingApprovalCount > 0) ...[
              const SizedBox(height: AppSpacing.sm),
              FilledButton.tonal(
                onPressed: _bulkApproving ? null : _approveAll,
                child: _bulkApproving
                    ? Row(
                        mainAxisSize: MainAxisSize.min,
                        children: <Widget>[
                          const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                          const SizedBox(width: AppSpacing.sm),
                          Text(_bulkDone == 0
                              ? tr('批准中…')
                              : trf('批准中 {0}/{1}',
                                  <Object?>[_bulkDone, _bulkTotal])),
                        ],
                      )
                    : Text(trf(
                        '一键批准 ({0})', <Object?>[_pendingApprovalCount])),
              ),
            ],
            if (_pendingApprovalCount > 0) ...[
              const SizedBox(height: AppSpacing.xs),
              Text(
                tr('一键批准全部待处理的例行权限 (含刚到的); 操作卡等高风险逐项审看。'),
                style: theme.textTheme.bodySmall,
              ),
            ],
            if (_individualReviewCount > 0) ...[
              const SizedBox(height: AppSpacing.xs),
              Text(
                trf('另有 {0} 项须逐项审看, 不在一键批准内',
                    <Object?>[_individualReviewCount]),
                style: theme.textTheme.bodySmall,
              ),
            ],
            if ((_filter == _ApprovalFilter.pending ||
                    _filter == _ApprovalFilter.all) &&
                _inReviewTasks.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.sm),
              _buildFleetReviewCard(theme),
            ],
            if (_fleetStale) ...[
              const SizedBox(height: AppSpacing.xs),
              Text(tr('任务验收待审没拉到, 可能还有待处理事项'),
                  style: theme.textTheme.bodySmall),
            ],
            if (_grantsStale) ...[
              const SizedBox(height: AppSpacing.xs),
              Text(tr('始终允许列表没拉到, 可能不是最新'),
                  style: theme.textTheme.bodySmall),
            ],
            if (_grants.isNotEmpty) ...[
              const SizedBox(height: AppSpacing.sm),
              _buildGrantsCard(theme),
            ],
            const SizedBox(height: AppSpacing.md),
            Expanded(child: _buildBody(theme, items)),
          ],
        ),
      ),
    );
  }

  Widget _buildFilterChip(String label, _ApprovalFilter value) {
    final selected = _filter == value;
    return ChoiceChip(
      label: Text(label),
      selected: selected,
      onSelected: (_) => setState(() => _filter = value),
    );
  }

  Widget _buildBody(ThemeData theme, List<Approval> items) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            const SizedBox(height: AppSpacing.sm),
            FilledButton(
              onPressed: () => _load(),
              child: Text(tr('重试')),
            ),
          ],
        ),
      );
    }
    final List<Agent> members =
        _showPendingMembers ? _pendingMembers : const <Agent>[];
    if (items.isEmpty && members.isEmpty && _inReviewTasks.isNotEmpty) {
      // 决策收件箱: 只有任务待审时上方分组已展示, 不再报暂无审批。
      return const SizedBox.shrink();
    }
    if (items.isEmpty && members.isEmpty) {
      // 筛选已批准/已拒绝时成员本就不显示, 空态与成员状态无关;
      // 全部/待处理筛选下成员未 settled 不得宣称暂无审批 (B1)。
      if (_showPendingMembers &&
          _membersState == _MembersState.loading) {
        return Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const CircularProgressIndicator(),
              const SizedBox(height: AppSpacing.sm),
              Text(tr('待接入成员加载中…')),
            ],
          ),
        );
      }
      // B-P1-R2 肢1: fleet 首拉未 settled 不得宣称暂无审批,
      // 正文显示加载中; stale 时下方空态 hint 改没拉到。
      if (_showPendingMembers && !_fleetLoadedOnce && !_fleetStale) {
        return Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const CircularProgressIndicator(),
              const SizedBox(height: AppSpacing.sm),
              Text(tr('任务验收待审加载中…')),
            ],
          ),
        );
      }
      if (_showPendingMembers && _membersState == _MembersState.failed) {
        return Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(tr('待接入成员没拉到, 可能还有待处理事项')),
              const SizedBox(height: AppSpacing.sm),
              FilledButton(
                onPressed: _retryMembers,
                child: Text(tr('重试')),
              ),
            ],
          ),
        );
      }
      return Center(
        child: EmptyState(
          icon: Icons.verified_outlined,
          title: tr('暂无审批'),
          hint: _fleetStale
              ? tr('任务验收待审没拉到, 可能还有待处理事项')
              : (_approvalsStale || _membersStale)
                  ? tr('列表可能不是最新, 刷新成功后自动更新')
                  : tr('需要你批准的事项会出现在这里'),
        ),
      );
    }
    return ListView.separated(
      itemCount: members.length + items.length,
      separatorBuilder: (_, __) => const SizedBox(height: AppSpacing.sm),
      itemBuilder: (context, index) => index < members.length
          ? _buildPendingMemberCard(theme, members[index])
          : _buildApprovalCard(theme, items[index - members.length]),
    );
  }

  Widget _buildApprovalCard(ThemeData theme, Approval approval) {
    final expanded = _expandedId == approval.approvalId;
    return Card(
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
      ),
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            InkWell(
              onTap: () => setState(() {
                _expandedId = expanded ? null : approval.approvalId;
              }),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                            approval.operation == _actionCardOperation
                                ? trf('操作卡 · {0}', <Object?>[_kindLabel(_fleet.cardForApproval(approval.approvalId)?.kind)])
                                : approval.operation,
                            style: theme.textTheme.titleMedium),
                        const SizedBox(height: AppSpacing.xs),
                        Text(approval.target, style: theme.textTheme.bodySmall),
                      ],
                    ),
                  ),
                  Chip(label: Text(_statusLabel(approval.status))),
                ],
              ),
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(
              trf('申请人: {0}  ·  {1}', <Object?>[approval.requestedBy, _formatDateTime(approval.createdAt)]),
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: AppSpacing.xs),
            Text(_consequence(approval), style: theme.textTheme.bodyMedium),
            if (expanded) ...[
              const SizedBox(height: AppSpacing.sm),
              const Divider(),
              const SizedBox(height: AppSpacing.sm),
              Text(
                trf('原因: {0}', <Object?>[approval.reason.isNotEmpty ? approval.reason : tr('无')]),
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(
                trf('决策人: {0}', <Object?>[approval.decidedBy.isEmpty ? '-' : approval.decidedBy]),
              ),
              const SizedBox(height: AppSpacing.xs),
              Text(trf('决策时间: {0}', <Object?>[_formatDateTime(approval.decidedAt)])),
              const SizedBox(height: AppSpacing.xs),
              Text(trf('是否已使用: {0}', <Object?>[approval.used ? tr('是') : tr('否')])),
            ],
            if (approval.status == 'pending') ...[
              const SizedBox(height: AppSpacing.sm),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  OutlinedButton(
                    onPressed:
                        (_decidingIds.contains(approval.approvalId) ||
                                _bulkApproving)
                            ? null
                            : () => _decide(approval, false),
                    child: Text(tr('拒绝')),
                  ),
                  if (_alwaysAllowOperations
                      .contains(approval.operation)) ...[
                    const SizedBox(width: AppSpacing.sm),
                    OutlinedButton(
                      onPressed:
                          (_decidingIds.contains(approval.approvalId) ||
                                  _bulkApproving)
                              ? null
                              : () => _alwaysAllow(approval),
                      child: Text(tr('始终允许')),
                    ),
                  ],
                  const SizedBox(width: AppSpacing.sm),
                  // 批准按钮形变: 批准 -> 处理中…(转圈) -> 已批准(对勾),
                  // AnimatedSwitcher 过渡, 让用户确认点击生效。
                  AnimatedSwitcher(
                    duration: const Duration(milliseconds: 200),
                    child: _approvePhase[approval.approvalId] ==
                            _ApprovePhase.success
                        ? FilledButton(
                            key: const ValueKey<String>('approved'),
                            onPressed: null,
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: <Widget>[
                                const Icon(Icons.check, size: 18),
                                const SizedBox(width: AppSpacing.sm),
                                Text(tr('已批准')),
                              ],
                            ),
                          )
                        : FilledButton(
                            key: const ValueKey<String>('decide'),
                            onPressed:
                                (_decidingIds.contains(approval.approvalId) ||
                                        _bulkApproving)
                                    ? null
                                    : () => _decide(approval, true),
                            child: _decidingIds.contains(approval.approvalId)
                                ? Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: <Widget>[
                                      const SizedBox(
                                        width: 16,
                                        height: 16,
                                        child: CircularProgressIndicator(
                                            strokeWidth: 2),
                                      ),
                                      const SizedBox(width: AppSpacing.sm),
                                      Text(tr('处理中…')),
                                    ],
                                  )
                                : Text(tr('批准')),
                          ),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}
