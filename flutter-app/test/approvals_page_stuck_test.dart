// 2026-12-19 真机: 权限页整页转圈后报网络失败, 列表出来后点
// 批准确认无反应。根因: /agents 经 Funnel 22-41s, 串行阻塞已
// 到手的审批渲染; 批准无进行中状态且成功只靠 SSE 刷新。
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/approvals_page.dart';

Approval _pending() => Approval(
      approvalId: 'ap-1',
      operation: 'rest.send_task',
      target: 'muse',
      status: 'pending',
      requestedBy: 'muse',
      createdAt: DateTime.utc(2026, 12, 19, 12, 34),
    );

class _SlowAgentsClient extends ApiClient {
  _SlowAgentsClient() : super(authStore: AuthStore());

  final Completer<List<Agent>> agentsGate = Completer<List<Agent>>();
  final Completer<Approval> approveGate = Completer<Approval>();
  int approveCalls = 0;
  bool decided = false;

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async => <Approval>[
        decided
            ? Approval(
                approvalId: 'ap-1',
                operation: 'rest.send_task',
                target: 'muse',
                status: 'granted',
                requestedBy: 'muse',
                createdAt: DateTime.utc(2026, 12, 19, 12, 34),
              )
            : _pending(),
      ];

  @override
  Future<List<Agent>> listAgents() => agentsGate.future;

  @override
  Future<Approval> approveApproval(String approvalId, String reason) {
    approveCalls++;
    return approveGate.future;
  }

  @override
  Future<List<ApprovalGrant>> listApprovalGrants() async =>
      <ApprovalGrant>[];
}

class _TimeoutClient extends ApiClient {
  @override
  Future<List<ApprovalGrant>> listApprovalGrants() async =>
      <ApprovalGrant>[];
  _TimeoutClient() : super(authStore: AuthStore());

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async =>
      throw ApiException.timeout();

  @override
  Future<List<Agent>> listAgents() async => <Agent>[];
}

Approval _apOp(String id, String status, String operation) => Approval(
      approvalId: id,
      operation: operation,
      target: 'muse',
      status: status,
      requestedBy: 'muse',
      createdAt: DateTime.utc(2026, 12, 19, 12, 34),
    );

Approval _ap(String id, String status) => Approval(
      approvalId: id,
      operation: 'rest.send_task',
      target: 'muse',
      status: status,
      requestedBy: 'muse',
      createdAt: DateTime.utc(2026, 12, 19, 12, 34),
    );

/// 每次调用一个 Completer, 测试乱序完成编排竞态。
class _ScriptedClient extends ApiClient {
  _ScriptedClient() : super(authStore: AuthStore());

  final List<Completer<List<Approval>>> approvalCalls =
      <Completer<List<Approval>>>[];
  final List<Completer<List<Agent>>> agentCalls =
      <Completer<List<Agent>>>[];
  Future<Approval> Function(String id)? onApprove;
  Future<Approval> Function(String id)? onDeny;
  Future<Approval> Function(String id)? onAlwaysAllow;
  List<ApprovalGrant> grants = <ApprovalGrant>[];
  int approveCalls = 0;
  int denyCalls = 0;
  int alwaysAllowCalls = 0;
  int revokeCalls = 0;
  int bulkCalls = 0;
  int bulkApproved = 0;
  int bulkRemaining = 0;
  ApiException? bulkError;
  FleetBoard fleetBoard = FleetBoard.empty;
  final List<String> reviewedTaskIds = <String>[];

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) {
    listApprovalsCalls++;
    if (repeatFullPage && status == 'pending') {
      return Future<List<Approval>>.value(List<Approval>.generate(
          200, (int i) => _ap('ap-$i', 'pending')));
    }
    // Page fetches pending then recent; scripted tests drive one load
    // generation, so both calls share the generation completer.
    if (offset > 0) return Future<List<Approval>>.value(<Approval>[]);
    if (status == null && approvalCalls.isNotEmpty) {
      return approvalCalls.last.future;
    }
    final Completer<List<Approval>> c = Completer<List<Approval>>();
    approvalCalls.add(c);
    return c.future;
  }

  int pendingCountValue = 0;
  Completer<int>? pendingCountGate;
  final List<Completer<int>> pendingCountGates = <Completer<int>>[];
  bool queuePendingCounts = false;
  bool repeatFullPage = false;
  int listApprovalsCalls = 0;

  @override
  Future<int> pendingApprovalCount() {
    if (queuePendingCounts) {
      final Completer<int> gate = Completer<int>();
      pendingCountGates.add(gate);
      return gate.future;
    }
    final Completer<int>? gate = pendingCountGate;
    if (gate != null) return gate.future;
    return Future<int>.value(pendingCountValue);
  }

  @override
  Future<List<Agent>> listAgents() {
    final Completer<List<Agent>> c = Completer<List<Agent>>();
    agentCalls.add(c);
    return c.future;
  }

  @override
  Future<Approval> approveApproval(String approvalId, String reason) {
    approveCalls++;
    return onApprove!(approvalId);
  }

  @override
  Future<Approval> denyApproval(String approvalId, String reason) {
    denyCalls++;
    return onDeny!(approvalId);
  }

  @override
  Future<Approval> alwaysAllowApproval(String approvalId) {
    alwaysAllowCalls++;
    return onAlwaysAllow!(approvalId);
  }

  @override
  Future<Map<String, dynamic>> approveAllRoutineApprovals() async {
    bulkCalls++;
    if (bulkError != null) throw bulkError!;
    return <String, dynamic>{
      'approved': bulkApproved,
      'remaining_pending': bulkRemaining,
    };
  }

  @override
  Future<FleetBoard> getFleetBoard() async => fleetBoard;

  @override
  Future<Map<String, dynamic>> reviewFleetTask(
      String taskId, bool accept) async {
    reviewedTaskIds.add(taskId);
    fleetBoard = FleetBoard(
      tasks: fleetBoard.tasks
          .where((FleetTask t) => t.taskId != taskId)
          .toList(),
    );
    return <String, dynamic>{'task_id': taskId, 'status': 'done'};
  }

  @override
  Future<List<ApprovalGrant>> listApprovalGrants() async => grants;

  @override
  Future<void> revokeApprovalGrant(String grantId) async {
    revokeCalls++;
    grants = grants.where((g) => g.grantId != grantId).toList();
  }
}

Widget _wrap(ApiClient client) {
  return ProviderScope(
    overrides: <Override>[apiClientProvider.overrideWithValue(client)],
    child: const MaterialApp(home: Scaffold(body: ApprovalsPage())),
  );
}

void main() {
  testWidgets('审批先渲染, 慢 /agents 不阻塞整页', (WidgetTester tester) async {
    final _SlowAgentsClient client = _SlowAgentsClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // agentsGate 永不完成, 审批仍须可见可点。
    expect(find.text('rest.send_task'), findsOneWidget);
    expect(find.text('批准'), findsOneWidget);
    client.agentsGate.complete(<Agent>[]);
    await tester.pump();
  });

  testWidgets('批准进行中禁用防重复点, 成功即时更新本行',
      (WidgetTester tester) async {
    final _SlowAgentsClient client = _SlowAgentsClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    client.agentsGate.complete(<Agent>[]);
    await tester.pump();

    await tester.tap(find.text('批准'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    // 批准不弹原因框, 直接进入处理中动画。
    expect(find.text('原因 (可留空)'), findsNothing);
    expect(find.text('处理中…'), findsOneWidget);
    final FilledButton approveBtn =
        tester.widget(find.widgetWithText(FilledButton, '处理中…'));
    expect(approveBtn.onPressed, isNull);
    expect(client.approveCalls, 1);

    client.decided = true;
    client.approveGate.complete(Approval(
      approvalId: 'ap-1',
      operation: 'rest.send_task',
      target: 'muse',
      status: 'granted',
      requestedBy: 'muse',
      createdAt: DateTime.utc(2026, 12, 19, 12, 34),
    ));
    await tester.pump();
    // 成功动画约 650ms 后行才更新。
    await tester.pump(const Duration(milliseconds: 700));
    expect(find.text('处理中…'), findsNothing);
    expect(find.text('批准'), findsNothing);
  });

  testWidgets('加载超时说清 Hub 慢, 不笼统让查网络',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(_TimeoutClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.textContaining('Hub 响应太慢'), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);
  });

  testWidgets('counts 挂起不挡首屏渲染', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.pendingCountGate = Completer<int>();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('待批准'), findsWidgets);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('counts 挂起一键批准即时弹, gate 完成标题更新',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onApprove = (String id) async => _ap(id, 'granted');
    client.pendingCountGate = Completer<int>();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single
        .complete(<Approval>[_ap('ap-1', 'pending'), _ap('ap-2', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.tap(find.text('一键批准 (2)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('已批准 2 项'), findsOneWidget);
    client.pendingCountGate!.complete(7);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1]
          .complete(<Approval>[_ap('ap-1', 'granted'), _ap('ap-2', 'granted')]);
    }
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('7 项'), findsWidgets);
  });

  testWidgets('旧 counts 迟到不覆盖新标题数', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.queuePendingCounts = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    // 批准触发第二代静默 reload, 新 counts 先到, 旧 counts 迟到。
    client.onApprove = (String id) async => _ap(id, 'granted');
    await tester.tap(find.text('批准'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    client.approvalCalls[1].complete(<Approval>[_ap('ap-1', 'granted')]);
    await tester.pump();
    client.pendingCountGates[1].complete(3);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    client.pendingCountGates[0].complete(9);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('9 项'), findsNothing);
  });

  testWidgets('分页零新 id 断环不无限翻页', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.repeatFullPage = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(client.listApprovalsCalls, lessThanOrEqualTo(4));
    expect(find.textContaining('待批准'), findsWidgets);
  });

  // B1 回归: 成员未 settled 时不得宣称全部处理完/暂无审批。
  testWidgets('零审批但成员加载中: 不宣称全部处理完, settled 后才宣称',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('全部处理完了'), findsNothing);
    expect(find.text('暂无审批'), findsNothing);
    expect(find.textContaining('还不能确认全部处理完'), findsOneWidget);
    expect(find.text('待接入成员加载中…'), findsOneWidget);

    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('全部处理完了'), findsOneWidget);
    expect(find.text('暂无审批'), findsOneWidget);
  });

  testWidgets('成员加载失败: 不宣称全部处理完, 重试只重成员',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[]);
    await tester.pump();
    client.agentCalls.single.completeError(ApiException.network());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('全部处理完了'), findsNothing);
    expect(find.text('暂无审批'), findsNothing);
    expect(find.textContaining('待接入成员没拉到'), findsWidgets);

    await tester.tap(find.widgetWithText(FilledButton, '重试'));
    await tester.pump();
    // 只重成员: 审批不重拉, 已渲染数据不丢。
    expect(client.agentCalls.length, 2);
    expect(client.approvalCalls.length, 1);
    client.agentCalls[1].complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('全部处理完了'), findsOneWidget);
  });

  testWidgets('批准超时: 结果未知文案 + 刷新核对后才恢复按钮',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onApprove =
        (String id) async => throw ApiException.timeout();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();

    await tester.tap(find.text('批准'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('结果未知'), findsOneWidget);
    // 刷新核对在路上: 按钮仍禁用 (KL2)。
    expect(client.approvalCalls.length, 2);
    final FilledButton btn =
        tester.widget(find.widgetWithText(FilledButton, '处理中…'));
    expect(btn.onPressed, isNull);

    // 服务端未落: 刷新后仍待处理, 文案依然成立, 按钮恢复可再点。
    client.approvalCalls[1].complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    if (client.agentCalls.length > 1 &&
        !client.agentCalls[1].isCompleted) {
      client.agentCalls[1].complete(<Agent>[]);
    }
    await tester.pump();
    final FilledButton btn2 =
        tester.widget(find.widgetWithText(FilledButton, '批准'));
    expect(btn2.onPressed, isNotNull);
    expect(find.text('处理中…'), findsNothing);
  });

  // 代次: approve 成功路径 unawaited reload, 两次 decide 的 reload
  // 并发, 旧 reload 后到不得覆盖新结果。
  testWidgets('代次守卫: 旧 reload 后到不覆盖新结果',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.bulkApproved = 2;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single
        .complete(<Approval>[_ap('ap-1', 'pending'), _ap('ap-2', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();

    // 批准 ap-1 -> reload B 挂起 (approvalCalls[1])。
    await tester.tap(find.text('批准').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    expect(client.approvalCalls.length, 2);

    // 批准 ap-2 -> reload C 先回新数据 (两条都 granted)。
    await tester.tap(find.text('批准'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    expect(client.approvalCalls.length, 3);
    client.approvalCalls[2]
        .complete(<Approval>[_ap('ap-1', 'granted'), _ap('ap-2', 'granted')]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('批准'), findsNothing);

    // 旧 reload B 后回旧数据 (两条 pending), 必须被丢弃。
    client.approvalCalls[1]
        .complete(<Approval>[_ap('ap-1', 'pending'), _ap('ap-2', 'pending')]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('批准'), findsNothing);
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  testWidgets('拒绝进行中禁用, 成功即时更新本行',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    final Completer<Approval> denyGate = Completer<Approval>();
    client.onDeny = (String id) => denyGate.future;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();

    await tester.tap(find.text('拒绝'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('处理中…'), findsOneWidget);
    final OutlinedButton denyBtn =
        tester.widget(find.widgetWithText(OutlinedButton, '拒绝'));
    expect(denyBtn.onPressed, isNull);
    expect(client.denyCalls, 1);

    denyGate.complete(_ap('ap-1', 'denied'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('处理中…'), findsNothing);
    expect(find.text('拒绝'), findsNothing);
    expect(find.text('批准'), findsNothing);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1].complete(<Approval>[_ap('ap-1', 'denied')]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  // loaded 后静默刷新成员失败: 成员卡保留, 不降级 failed 假报没拉到。
  testWidgets('成员 settled 后刷新失败: 卡保留, 只标陈旧',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onApprove = (String id) async => _ap(id, 'granted');
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[
      const Agent(agentId: 'newbie', name: 'Newbie', status: 'pending'),
    ]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('成员准入'), findsOneWidget);

    // 批准触发静默 reload: 审批 granted, 成员刷新失败。
    await tester.tap(find.text('批准'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    client.approvalCalls[1].complete(<Approval>[_ap('ap-1', 'granted')]);
    await tester.pump();
    client.agentCalls[1].completeError(ApiException.network());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('成员准入'), findsOneWidget);
    expect(find.textContaining('待接入成员没拉到'), findsNothing);
    expect(find.textContaining('列表可能不是最新'), findsOneWidget);
  });

  testWidgets('一键批准: 全部成功后按钮消失', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.bulkApproved = 2;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single
        .complete(<Approval>[_ap('ap-1', 'pending'), _ap('ap-2', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    expect(find.text('一键批准 (2)'), findsOneWidget);

    await tester.tap(find.text('一键批准 (2)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // 服务端一请求批量, 不再逐条 POST。
    expect(client.bulkCalls, 1);
    expect(client.approveCalls, 0);
    expect(find.text('批准'), findsNothing);
    expect(find.textContaining('已批准 2 项'), findsOneWidget);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1]
          .complete(<Approval>[_ap('ap-1', 'granted'), _ap('ap-2', 'granted')]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  testWidgets('一键批准: 老Hub404回退逐条, 部分失败保留卡片并如实报',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.bulkError =
        const ApiException(statusCode: 404, message: 'not found');
    client.onApprove = (String id) async {
      if (id == 'ap-2') throw ApiException.network();
      return _ap(id, 'granted');
    };
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single
        .complete(<Approval>[_ap('ap-1', 'pending'), _ap('ap-2', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();

    await tester.tap(find.text('一键批准 (2)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('失败 1 项'), findsOneWidget);
    // 失败项仍待处理可再点, 成功项已批准。
    expect(find.text('批准'), findsOneWidget);
    expect(find.text('一键批准 (1)'), findsOneWidget);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1]
          .complete(<Approval>[_ap('ap-1', 'granted'), _ap('ap-2', 'pending')]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  testWidgets('始终允许: 设置后授权列表可见可撤销', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onAlwaysAllow = (String id) async {
      client.grants = <ApprovalGrant>[
        const ApprovalGrant(
          grantId: 'g-1',
          requestedBy: 'muse',
          operation: 'rest.send_task',
        ),
      ];
      return _ap(id, 'granted');
    };
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[_ap('ap-1', 'pending')]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    expect(find.text('始终允许'), findsOneWidget);

    await tester.tap(find.text('始终允许'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 700));
    expect(client.alwaysAllowCalls, 1);
    expect(find.textContaining('已设为始终允许'), findsOneWidget);
    expect(find.text('撤销'), findsOneWidget);

    await tester.tap(find.text('撤销'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(client.revokeCalls, 1);
    expect(find.text('撤销'), findsNothing);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1].complete(<Approval>[_ap('ap-1', 'granted')]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  testWidgets('空列表: 无一键批准按钮', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('一键批准'), findsNothing);
  });
  // B1 variant 1: routine + action card -> bulk counts 1, card untouched.
  testWidgets('一键批准 B1: 操作卡不进批量', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.bulkApproved = 1;
    client.bulkRemaining = 1;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[
      _ap('ap-1', 'pending'),
      _apOp('ap-2', 'pending', 'fleet.action_card'),
    ]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    expect(find.text('一键批准 (1)'), findsOneWidget);
    expect(find.textContaining('须逐项审看'), findsOneWidget);

    await tester.tap(find.text('一键批准 (1)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.bulkCalls, 1);
    expect(client.approveCalls, 0);
    // Action card still pending with its own approve button.
    expect(find.text('批准'), findsOneWidget);
    expect(find.textContaining('一键批准 ('), findsNothing);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1].complete(<Approval>[
        _ap('ap-1', 'granted'),
        _apOp('ap-2', 'pending', 'fleet.action_card'),
      ]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  // B1 variant 2: budget + workflow only -> no bulk button.
  testWidgets('一键批准 B1: 预算工作流无批量按钮', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onApprove = (String id) async => _ap(id, 'granted');
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[
      _apOp('ap-1', 'pending', 'budget.limit.set'),
      _apOp('ap-2', 'pending', 'workflow.step.review'),
    ]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('一键批准 ('), findsNothing);
    expect(find.text('批准'), findsNWidgets(2));
  });

  // B1 variant 3: legit baseline, 3 routine ops all bulk-approved.
  testWidgets('一键批准 B1: 三例行全批', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.bulkApproved = 3;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[
      _apOp('ap-1', 'pending', 'rest.send_task'),
      _apOp('ap-2', 'pending', 'mcp.group_send'),
      _apOp('ap-3', 'pending', 'rest.update_task_status'),
    ]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    expect(find.text('一键批准 (3)'), findsOneWidget);
    await tester.tap(find.text('一键批准 (3)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.bulkCalls, 1);
    expect(client.approveCalls, 0);
    expect(find.textContaining('已批准 3 项'), findsOneWidget);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1].complete(<Approval>[
        _ap('ap-1', 'granted'),
        _ap('ap-2', 'granted'),
        _ap('ap-3', 'granted'),
      ]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  // B1 variant 4: partial failure, R-01 untouched, M5 names requester.
  testWidgets('一键批准 B1: 部分失败不碰R-01', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    final List<String> approved = <String>[];
    client.bulkError =
        const ApiException(statusCode: 404, message: 'not found');
    client.onApprove = (String id) async {
      approved.add(id);
      if (id == 'ap-2') throw ApiException.network();
      return _ap(id, 'granted');
    };
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[
      _ap('ap-1', 'pending'),
      _ap('ap-2', 'pending'),
      _apOp('ap-3', 'pending', 'fleet.action_card'),
    ]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    expect(find.text('一键批准 (2)'), findsOneWidget);
    await tester.tap(find.text('一键批准 (2)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(approved, <String>['ap-1', 'ap-2']);
    expect(find.textContaining('失败 1 项'), findsOneWidget);
    expect(find.textContaining('muse · ap-2'), findsOneWidget);
    if (client.approvalCalls.length > 1 &&
        !client.approvalCalls[1].isCompleted) {
      client.approvalCalls[1].complete(<Approval>[
        _ap('ap-1', 'granted'),
        _ap('ap-2', 'pending'),
        _apOp('ap-3', 'pending', 'fleet.action_card'),
      ]);
    }
    for (final Completer<List<Agent>> c in client.agentCalls) {
      if (!c.isCompleted) c.complete(<Agent>[]);
    }
    await tester.pump();
  });

  // B1 variant 5: spelling variants stay out of bulk (exact set).
  testWidgets('一键批准 B1: 拼写变体不进批量', (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.onApprove = (String id) async => _ap(id, 'granted');
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[
      _apOp('ap-1', 'pending', 'MCP.SEND_TASK'),
      _apOp('ap-2', 'pending', 'mcp.send_task2'),
    ]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.textContaining('一键批准 ('), findsNothing);
    expect(client.approveCalls, 0);
  });

  testWidgets('决策收件箱: 任务待审同屏, 一键验收只收主人卡',
      (WidgetTester tester) async {
    final _ScriptedClient client = _ScriptedClient();
    client.fleetBoard = const FleetBoard(tasks: <FleetTask>[
      FleetTask(
        taskId: 'cw-mine',
        title: '主人验收的卡',
        status: 'in_review',
        dispatcher: 'wuse',
        reviewer: 'user',
        holder: 'xuse',
      ),
      FleetTask(
        taskId: 'cw-theirs',
        title: '别人验收的卡',
        status: 'in_review',
        dispatcher: 'wuse',
        reviewer: 'antigravity',
        holder: 'xuse',
      ),
    ]);
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    client.approvalCalls.single.complete(<Approval>[]);
    await tester.pump();
    client.agentCalls.single.complete(<Agent>[]);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('任务验收待审 (2)'), findsOneWidget);
    expect(find.text('一键验收 (1)'), findsOneWidget);
    expect(find.text('等 antigravity 验收'), findsOneWidget);
    // 只有主人卡有验收按钮。
    expect(find.text('验收通过'), findsOneWidget);

    await tester.tap(find.text('一键验收 (1)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('全部验收通过'), findsOneWidget);
    expect(find.textContaining('主人验收的卡'), findsWidgets);
    await tester.tap(find.text('全部验收通过'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.reviewedTaskIds, <String>['cw-mine']);
    expect(find.textContaining('已验收 1 张'), findsOneWidget);
  });
}
