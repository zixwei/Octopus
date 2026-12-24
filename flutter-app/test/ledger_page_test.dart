import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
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
}
