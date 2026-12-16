import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

void main() {
  group('AgentWakeChannel.fromJson', () {
    test('parses registered channel, secret never present', () {
      final AgentWakeChannel c = AgentWakeChannel.fromJson(<String, dynamic>{
        'email': 'g1@example.com',
        'webhook_url': 'https://example.com/wake',
        'has_webhook_secret': true,
        'email_delivery': 'not_configured',
        'last_status': 'delivered',
      });
      expect(c.email, 'g1@example.com');
      expect(c.webhookUrl, 'https://example.com/wake');
      expect(c.hasWebhookSecret, isTrue);
      expect(c.emailDelivery, 'not_configured');
      expect(c.hasAny, isTrue);
    });

    test('empty channel has nothing registered', () {
      final AgentWakeChannel c = AgentWakeChannel.fromJson(<String, dynamic>{});
      expect(c.hasAny, isFalse);
      expect(c.hasWebhookSecret, isFalse);
    });
  });

  testWidgets('wake dialog loads, shows email honesty, saves edits',
      (WidgetTester tester) async {
    String? savedEmail;
    String? savedWebhook;
    String? savedSecret;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: WakeChannelDialog(
            agentName: 'g1',
            load: () async => const AgentWakeChannel(
              email: 'old@example.com',
              webhookUrl: 'https://example.com/wake',
              hasWebhookSecret: true,
              emailDelivery: 'not_configured',
              lastStatus: 'delivered',
            ),
            save: (String? email, String? webhook, String? secret) async {
              savedEmail = email;
              savedWebhook = webhook;
              savedSecret = secret;
              return AgentWakeChannel(
                email: email,
                webhookUrl: webhook,
                hasWebhookSecret: true,
                emailDelivery: 'not_configured',
              );
            },
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('g1 的唤醒方式'), findsOneWidget);
    expect(find.text('https://example.com/wake'), findsOneWidget);
    expect(find.text('old@example.com'), findsOneWidget);
    // Email is registered-only until the Hub has SMTP configured;
    // the dialog must say so instead of implying mail is sent.
    expect(find.textContaining('还没配发信账号'), findsOneWidget);
    expect(find.textContaining('唤醒发信 (SMTP)'), findsOneWidget);
    expect(find.textContaining('上次唤醒: delivered'), findsOneWidget);

    await tester.enterText(
        find.widgetWithText(TextField, '唤醒邮箱'), 'new@example.com');
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();

    expect(savedEmail, 'new@example.com');
    expect(savedWebhook, 'https://example.com/wake');
    // Secret left blank = keep the existing one (null, not empty).
    expect(savedSecret, isNull);
    expect(find.text('已保存'), findsOneWidget);
  });

  testWidgets('clearing both fields saves nulls', (WidgetTester tester) async {
    bool called = false;
    String? savedEmail = 'sentinel';
    String? savedWebhook = 'sentinel';
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: WakeChannelDialog(
            agentName: 'g1',
            load: () async => const AgentWakeChannel(
              email: 'old@example.com',
              webhookUrl: 'https://example.com/wake',
              emailDelivery: 'not_configured',
            ),
            save: (String? email, String? webhook, String? secret) async {
              called = true;
              savedEmail = email;
              savedWebhook = webhook;
              return const AgentWakeChannel(emailDelivery: 'not_configured');
            },
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, '唤醒邮箱'), '');
    await tester.enterText(find.widgetWithText(TextField, 'Webhook 地址'), '');
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(called, isTrue);
    expect(savedEmail, isNull);
    expect(savedWebhook, isNull);
    expect(find.text('已清除, 不再唤醒'), findsOneWidget);
  });
}
