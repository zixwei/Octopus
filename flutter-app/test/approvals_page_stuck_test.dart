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
  Future<List<Approval>> listApprovals() async => <Approval>[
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
}

class _TimeoutClient extends ApiClient {
  _TimeoutClient() : super(authStore: AuthStore());

  @override
  Future<List<Approval>> listApprovals() async =>
      throw ApiException.timeout();

  @override
  Future<List<Agent>> listAgents() async => <Agent>[];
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
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('处理中…'), findsOneWidget);
    final FilledButton approveBtn =
        tester.widget(find.widgetWithText(FilledButton, '批准'));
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
    await tester.pump(const Duration(milliseconds: 300));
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
}
