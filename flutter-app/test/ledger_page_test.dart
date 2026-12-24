import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/ledger_page.dart';

void main() {
  group('pushHealthVerdict', () {
    const Agent agent = Agent(agentId: 'zuse', name: 'zuse');

    test('channel load failure is unknown, never guessed', () {
      expect(pushHealthVerdict(const PushHealthRow(agent: agent)),
          PushHealth.unknown);
    });

    test('no channel registered', () {
      expect(
        pushHealthVerdict(const PushHealthRow(
            agent: agent, channel: AgentWakeChannel())),
        PushHealth.notRegistered,
      );
    });

    test('delivered webhook is healthy', () {
      expect(
        pushHealthVerdict(const PushHealthRow(
          agent: agent,
          channel: AgentWakeChannel(
            webhookUrl: 'https://example.com/wake',
            lastStatus: 'delivered',
            wakeBudgetRemaining: 3,
          ),
        )),
        PushHealth.healthy,
      );
    });

    test('failed / partial / budget exhausted need attention', () {
      for (final AgentWakeChannel channel in <AgentWakeChannel>[
        const AgentWakeChannel(
            webhookUrl: 'https://example.com/wake', lastStatus: 'failed'),
        const AgentWakeChannel(
            webhookUrl: 'https://example.com/wake', lastStatus: 'partial'),
        const AgentWakeChannel(
            webhookUrl: 'https://example.com/wake',
            lastStatus: 'delivered',
            wakeBudgetRemaining: 0),
        const AgentWakeChannel(
            email: 'a@example.com', emailDelivery: 'not_configured'),
      ]) {
        expect(
          pushHealthVerdict(PushHealthRow(agent: agent, channel: channel)),
          PushHealth.attention,
        );
      }
    });

    test('AgentWakeChannel parses push-health fields', () {
      final AgentWakeChannel channel =
          AgentWakeChannel.fromJson(<String, dynamic>{
        'email': 'a@example.com',
        'webhook_url': 'https://example.com/wake',
        'email_delivery': 'enabled',
        'webhook_delivery': 'enabled',
        'min_interval_seconds': 60,
        'wake_budget_max': 10,
        'wake_budget_window_seconds': 3600,
        'wake_budget_used': 2,
        'wake_budget_remaining': 8,
        'last_wake_at': '2026-12-24T21:00:00Z',
        'last_status': 'delivered',
      });
      expect(channel.webhookDelivery, 'enabled');
      expect(channel.minIntervalSeconds, 60);
      expect(channel.wakeBudgetUsed, 2);
      expect(channel.wakeBudgetRemaining, 8);
      expect(channel.lastWakeAt, isNotNull);
    });
  });

  testWidgets('ledger tabs show cost, audit and push health rows',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Scaffold(
            body: LedgerPage(
              initialTab: 1,
              streamStatus: EventStreamStatus.connected,
              costLoader: () async => <Map<String, dynamic>>[
                <String, dynamic>{
                  'agent_id': 'zuse',
                  'amount_cents': 123,
                  'tier': 'hub_measured',
                  'verified': true,
                  'created_at': '2026-12-24T21:00:00Z',
                },
              ],
              auditLoader: () async => <Map<String, dynamic>>[
                <String, dynamic>{
                  'action': 'cost.record',
                  'target': 'entry-1',
                  'seq': 7,
                  'created_at': '2026-12-24T21:00:00Z',
                },
              ],
              pushLoader: () async => <PushHealthRow>[
                const PushHealthRow(
                  agent: Agent(agentId: 'zuse', name: 'zuse'),
                  channel: AgentWakeChannel(
                    webhookUrl: 'https://example.com/wake',
                    lastStatus: 'delivered',
                    wakeBudgetMax: 10,
                    wakeBudgetUsed: 2,
                    wakeBudgetRemaining: 8,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('概览'), findsOneWidget);
    expect(find.text('流水'), findsOneWidget);
    expect(find.text('审计'), findsOneWidget);
    expect(find.text('推送健康'), findsOneWidget);
    expect(find.textContaining('zuse'), findsWidgets);
    expect(find.textContaining('\$1.23'), findsOneWidget);

    await tester.tap(find.byKey(const Key('ledger-tab-2')));
    await tester.pumpAndSettle();
    expect(find.text('cost.record'), findsOneWidget);

    await tester.tap(find.byKey(const Key('ledger-tab-3')));
    await tester.pumpAndSettle();
    expect(find.textContaining('实时连接'), findsOneWidget);
    expect(find.textContaining('健康'), findsWidgets);
    expect(find.textContaining('example.com'), findsOneWidget);
  });

  // B-1 五变体钉测: 未知不显示成确定事实。
  group('B-1 unknown variants', () {
    test('parseLedgerRows rejects malformed payloads, keeps valid rows', () {
      expect(() => parseLedgerRows('nope'), throwsA(isA<ApiException>()));
      expect(() => parseLedgerRows(null), throwsA(isA<ApiException>()));
      expect(() => parseLedgerRows(<dynamic>[42]),
          throwsA(isA<ApiException>()));
      expect(
          parseLedgerRows(<dynamic>[
            <String, dynamic>{'a': 1}
          ]).length,
          1);
      expect(parseLedgerRows(<dynamic>[]), isEmpty);
    });

    Future<void> pumpLedger(WidgetTester tester,
        {required int tab,
        List<Map<String, dynamic>> costs = const <Map<String, dynamic>>[],
        List<PushHealthRow> push = const <PushHealthRow>[]}) async {
      await tester.pumpWidget(ProviderScope(
        child: MaterialApp(
          home: Scaffold(
            body: LedgerPage(
              initialTab: tab,
              streamStatus: EventStreamStatus.connected,
              costLoader: () async => costs,
              auditLoader: () async => <Map<String, dynamic>>[],
              pushLoader: () async => push,
            ),
          ),
        ),
      ));
      await tester.pumpAndSettle();
    }

    testWidgets('amount missing shows unknown, not zero',
        (WidgetTester tester) async {
      await pumpLedger(tester, tab: 1, costs: <Map<String, dynamic>>[
        <String, dynamic>{'agent_id': 'zuse', 'tier': 'hub_measured'},
        <String, dynamic>{
          'agent_id': 'yuse',
          'amount_cents': 'bad',
          'tier': 'subscription'
        },
      ]);
      expect(find.textContaining('金额未知'), findsNWidgets(2));
      expect(find.textContaining('\$0.00'), findsNothing);
    });

    testWidgets('channel null is unknown never-woken, summary counts it',
        (WidgetTester tester) async {
      await pumpLedger(tester, tab: 3, push: const <PushHealthRow>[
        PushHealthRow(agent: Agent(agentId: 'zuse', name: 'zuse')),
      ]);
      expect(find.textContaining('最近唤醒: 未知'), findsOneWidget);
      expect(find.textContaining('从未唤醒'), findsNothing);
      expect(find.textContaining('1 名状态未知'), findsOneWidget);
    });

    testWidgets('budget used null shows unknown, not used 0',
        (WidgetTester tester) async {
      await pumpLedger(tester, tab: 3, push: const <PushHealthRow>[
        PushHealthRow(
          agent: Agent(agentId: 'zuse', name: 'zuse'),
          channel: AgentWakeChannel(
              webhookUrl: 'https://example.com/wake', wakeBudgetMax: 10),
        ),
      ]);
      expect(find.textContaining('窗口内已用 未知 / 上限 10'), findsOneWidget);
      expect(find.textContaining('已用 0'), findsNothing);
      // 拉到通道且无唤醒记录才可说从未唤醒。
      expect(find.textContaining('从未唤醒'), findsOneWidget);
    });

    testWidgets('native hub wake summary matches healthy verdict',
        (WidgetTester tester) async {
      await pumpLedger(tester, tab: 3, push: const <PushHealthRow>[
        PushHealthRow(
          agent: Agent(
              agentId: 'zuse', name: 'zuse', nativeHubCanWake: true),
          channel: AgentWakeChannel(),
        ),
      ]);
      expect(find.textContaining('Hub 直唤'), findsOneWidget);
      expect(find.textContaining('zuse · 健康'), findsOneWidget);
      expect(find.textContaining('0 名未登记唤醒'), findsOneWidget);
    });
  });
}
