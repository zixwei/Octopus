import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/audit_page.dart';

Map<String, dynamic> _payload() => <String, dynamic>{
      'task_id': 'T-AP',
      'fleet_task_id': 'T-AP',
      'generated_at': '2026-12-14T12:00:00+00:00',
      'chain': <String, dynamic>{
        'ok': true,
        'scope': 'tenant_chain',
        'task_entry_count': 2,
        'latest_seq': 9,
        'latest_at': '2026-12-14T12:01:00+00:00',
        'latest_hash': 'abcdef0123456789',
        'broken_at_seq': null,
        'entries_hash_ok': true,
      },
      'results': <dynamic>[
        <String, dynamic>{
          'seq': 3,
          'at': '2026-12-14T12:00:30+00:00',
          'event_type': 'delivered',
          'label': '交付',
          'actor': 'coder',
          'recipient': '',
          'detail': <String, dynamic>{'output_ref': 'out-1'},
        },
      ],
      'result_status': <String, dynamic>{
        'status': 'in_review',
        'status_label': '待审',
        'snapshot': <String, dynamic>{
          'goal': 'demo',
          'done': <String>['时间线'],
          'blocker': 'none',
          'next_steps': <String>['等验收'],
        },
      },
      'attempts': <dynamic>[
        <String, dynamic>{
          'attempt_id': 'T-AP#1',
          'role': 'coder',
          'status': 'delivered',
          'started_at': '2026-12-14T12:00:05+00:00',
          'ended_at': '2026-12-14T12:00:30+00:00',
          'note': '',
        },
      ],
      'deliveries': <String, dynamic>{
        'total': 1,
        'acked': 1,
        'pending': 0,
        'undelivered': 0,
        'items': <dynamic>[
          <String, dynamic>{
            'delivery_id': 'd1',
            'kind': 'task',
            'recipient_agent_id': 'coder',
            'level': 'normal',
            'status': 'acked',
            'terminal': 'acked',
            'attempts': 1,
            'max_attempts': 5,
            'acked_at': '2026-12-14T12:00:10+00:00',
          },
        ],
      },
      'audit_entries': <dynamic>[
        <String, dynamic>{
          'seq': 9,
          'action': 'task.status',
          'target': 'T-AP',
          'at': '2026-12-14T12:01:00+00:00',
          'principal': <String, dynamic>{'kind': 'agent', 'agent_id': 'coder'},
          'hash_ok': true,
        },
      ],
      'costs': <String, dynamic>{
        'total_cents': 120,
        'count': 1,
        'tiers': <dynamic>[
          <String, dynamic>{
            'tier': 'hub_measured',
            'total_cents': 0,
            'count': 0,
            'verified': true,
          },
          <String, dynamic>{
            'tier': 'self_reported',
            'total_cents': 120,
            'count': 1,
            'verified': false,
          },
          <String, dynamic>{
            'tier': 'subscription',
            'total_cents': 0,
            'count': 0,
            'verified': false,
          },
        ],
        'entries': <dynamic>[
          <String, dynamic>{
            'entry_id': 'c1',
            'agent_id': 'coder',
            'tier': 'self_reported',
            'verified': false,
            'amount_cents': 120,
            'tokens_in': 100,
            'tokens_out': 50,
            'model': 'demo-model',
            'created_at': '2026-12-14T12:00:40+00:00',
          },
        ],
      },
      'events': <dynamic>[
        <String, dynamic>{
          'seq': 1,
          'at': '2026-12-14T12:00:01+00:00',
          'event_type': 'skill_selected',
          'category': 'router',
          'label': '技能选中',
          'actor': 'router',
          'recipient': '',
          'detail': <String, dynamic>{'slug': 'ui', 'score': 0.9},
        },
        <String, dynamic>{
          'seq': 2,
          'at': '2026-12-14T12:00:02+00:00',
          'event_type': 'risk_blocked',
          'category': 'router',
          'label': '风险拦截',
          'actor': 'router',
          'recipient': '',
          'detail': <String, dynamic>{'slug': 'evil', 'risk': 'high'},
        },
      ],
      'router_events': <dynamic>[
        <String, dynamic>{
          'seq': 1,
          'at': '2026-12-14T12:00:01+00:00',
          'event_type': 'skill_selected',
          'category': 'router',
          'label': '技能选中',
          'actor': 'router',
          'recipient': '',
          'detail': <String, dynamic>{'slug': 'ui', 'score': 0.9},
        },
      ],
      'nexus': <String, dynamic>{
        'enabled': false,
        'configured': false,
        'proof_recorded': false,
        'proof_at': null,
        'proof_hash': null,
      },
      'gaps': <String>['nexus_not_configured'],
      'export_text': 'Octopus task audit summary\nTask: T-AP',
    };

void main() {
  group('TaskAuditPage.fromJson', () {
    test('parses attempts, events, nexus and export text', () {
      final TaskAuditPage page = TaskAuditPage.fromJson(_payload());
      expect(page.taskId, 'T-AP');
      expect(page.chain.ok, isTrue);
      expect(page.chain.entriesHashOk, isTrue);
      expect(page.statusLabel, '待审');
      expect(page.snapshotDone, <String>['时间线']);
      expect(page.snapshotNextSteps, <String>['等验收']);
      expect(page.attempts.single.attemptId, 'T-AP#1');
      expect(page.deliveries.items.single.terminalState, 'acked');
      expect(page.deliveries.items.single.terminalLabel, '已确认');
      expect(page.auditEntries.single.hashOk, isTrue);
      expect(page.events.length, 2);
      expect(page.routerEvents.single.eventType, 'skill_selected');
      expect(page.events.first.detailSummary, contains('ui'));
      expect(page.nexus.statusLabel, '未配置 (coupon 待到)');
      expect(page.exportText, contains('Octopus task audit summary'));
      expect(page.gaps, contains('nexus_not_configured'));
    });

    test('tolerates a minimal payload', () {
      final TaskAuditPage page =
          TaskAuditPage.fromJson(<String, dynamic>{'task_id': 'x'});
      expect(page.chain.ok, isNull);
      expect(page.attempts, isEmpty);
      expect(page.events, isEmpty);
      expect(page.nexus.configured, isFalse);
      expect(page.exportText, '');
    });

    test('delivery terminal derives without server terminal field', () {
      final TimelineDelivery d = TimelineDelivery.fromJson(<String, dynamic>{
        'delivery_id': 'd9',
        'status': 'undelivered',
      });
      expect(d.terminalState, 'undelivered');
      expect(d.terminalLabel, '未送达');
    });
  });

  testWidgets('AuditPage renders sections and copy action',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: AuditPage(
            taskId: 'T-AP',
            loader: () async => TaskAuditPage.fromJson(_payload()),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(find.text('审计链状态'), findsOneWidget);
    expect(find.text('审计链完整'), findsOneWidget);
    expect(find.text('结果列表'), findsOneWidget);
    expect(find.textContaining('当前状态: 待审'), findsOneWidget);
    expect(find.text('尝试记录'), findsOneWidget);
    expect(find.textContaining('T-AP#1'), findsOneWidget);
    expect(find.text('投递结果'), findsOneWidget);
    // ListView 只建可见区: 滚到事件卡再断言下半页。
    await tester.scrollUntilVisible(find.textContaining('事件全量'), 200);
    await tester.pump();
    expect(find.textContaining('事件全量'), findsOneWidget);
    expect(find.textContaining('技能选中'), findsWidgets);
    expect(find.textContaining('风险拦截'), findsOneWidget);
    expect(find.text('路由器'), findsWidgets);
    await tester.scrollUntilVisible(find.text('Nexus 证明'), 200);
    await tester.pump();
    expect(find.text('成本三档'), findsOneWidget);
    expect(find.text('未核'), findsWidgets);
    expect(find.text('Nexus 证明'), findsOneWidget);
    expect(find.text('未配置 (coupon 待到)'), findsOneWidget);
    expect(find.byTooltip('复制审计摘要'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('AuditPage shows retry on load failure',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: AuditPage(
            taskId: 'T-AP',
            loader: () async => throw Exception('boom'),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('重试'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
