import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/billing_purchase.dart';

/// 服务端真实形 fixture (fleet-kit/app/billing.py plans()):
/// {billing_enabled, mode, channels, plans: [{plan, stripe_price_configured}]}
Map<String, dynamic> serverPlans({
  bool enabled = true,
  bool monthlyConfigured = true,
  bool yearlyConfigured = true,
}) =>
    <String, dynamic>{
      'billing_enabled': enabled,
      'mode': enabled ? 'test' : 'disabled',
      'channels': <String, dynamic>{'stripe': true, 'paypal': false},
      'plans': <dynamic>[
        <String, dynamic>{
          'plan': 'monthly',
          'stripe_price_configured': monthlyConfigured,
        },
        <String, dynamic>{
          'plan': 'yearly',
          'stripe_price_configured': yearlyConfigured,
        },
      ],
    };

void main() {
  test('contract: server plans() shape parses plan field (B1)', () {
    final BillingPlans p = parseBillingPlans(serverPlans());
    expect(p.enabled, isTrue);
    expect(p.plans.map((BillingPlan e) => e.id),
        <String>['monthly', 'yearly']);
    expect(p.plans.every((BillingPlan e) => e.purchasable), isTrue);
    final BillingPurchaseState s =
        BillingPurchaseMachine.plansLoaded(const BillingPurchaseState(), p);
    expect(s.gateOpen, isTrue);
    expect(s.selectedPlanId, 'monthly');
  });

  test('contract: stripe_price_configured=false plan disabled alone (B1)', () {
    final BillingPlans p =
        parseBillingPlans(serverPlans(monthlyConfigured: false));
    expect(p.plans.first.purchasable, isFalse);
    expect(p.plans.last.purchasable, isTrue);
    final BillingPurchaseState s =
        BillingPurchaseMachine.plansLoaded(const BillingPurchaseState(), p);
    // 默认选第一个可购套餐, 门仍开。
    expect(s.selectedPlanId, 'yearly');
    expect(s.gateOpen, isTrue);
    // 选中不可购套餐时不能建会话。
    final BillingPurchaseState bad = s.copyWith(selectedPlanId: 'monthly');
    expect(
        BillingPurchaseMachine.startCheckout(bad,
                newIdempotencyKey: () => 'k1')
            .phase,
        BillingPurchasePhase.idle);
    // 全部未配置价格时门关。
    final BillingPurchaseState none = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(),
        parseBillingPlans(
            serverPlans(monthlyConfigured: false, yearlyConfigured: false)));
    expect(none.gateOpen, isFalse);
    expect(none.selectedPlanId, isNull);
  });

  test('gate missing or false is closed (fail-closed)', () {
    expect(parseBillingPlans(<String, dynamic>{'plans': <dynamic>[]}).enabled,
        isFalse);
    final BillingPurchaseState s = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(),
        parseBillingPlans(serverPlans(enabled: false)));
    expect(s.gateOpen, isFalse);
    expect(
        BillingPurchaseMachine.startCheckout(s, newIdempotencyKey: () => 'k')
            .phase,
        BillingPurchasePhase.idle);
  });

  test('contract: CheckoutIn request shape, https return urls (B2)', () {
    final Map<String, dynamic> body = buildCheckoutRequest(
      plan: 'monthly',
      successUrl: 'https://hub.example.com/billing/return?status=success',
      cancelUrl: 'https://hub.example.com/billing/return?status=cancel',
      idempotencyKey: 'checkout-1',
    );
    expect(body.keys.toSet(), <String>{
      'plan',
      'success_url',
      'cancel_url',
      'idempotency_key',
    });
    expect(body['plan'], 'monthly');
    expect(
        () => buildCheckoutRequest(
              plan: 'monthly',
              successUrl: 'http://hub.example.com/billing/return',
              cancelUrl: 'https://hub.example.com/billing/return',
              idempotencyKey: 'checkout-1',
            ),
        throwsArgumentError);
    // Hub 非 https 不拼回跳址 (fail-closed)。
    expect(billingReturnUrls('http://127.0.0.1:8000'), isNull);
    expect(billingReturnUrls('httpsfoo://hub.example.com'), isNull);
    final ({String successUrl, String cancelUrl})? urls =
        billingReturnUrls('https://hub.example.com/');
    expect(urls?.successUrl,
        'https://hub.example.com/billing/return?status=success');
    expect(urls?.cancelUrl,
        'https://hub.example.com/billing/return?status=cancel');
  });

  test('idempotency key persists per attempt, rotates on plan change (B2)',
      () {
    int n = 0;
    String gen() => 'key-${++n}';
    BillingPurchaseState s = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(), parseBillingPlans(serverPlans()));
    s = BillingPurchaseMachine.startCheckout(s, newIdempotencyKey: gen);
    expect(s.idempotencyKey, 'key-1');
    // 响应丢失失败后同套餐重试: 复用同键。
    s = BillingPurchaseMachine.failed(s, 'network');
    s = BillingPurchaseMachine.retry(s);
    s = BillingPurchaseMachine.startCheckout(s, newIdempotencyKey: gen);
    expect(s.idempotencyKey, 'key-1');
    // 换套餐: 换键。
    s = BillingPurchaseMachine.failed(s, 'network');
    s = BillingPurchaseMachine.retry(s).copyWith(selectedPlanId: 'yearly');
    s = BillingPurchaseMachine.startCheckout(s, newIdempotencyKey: gen);
    expect(s.idempotencyKey, 'key-2');
    // 成功建会话后清键, 下次购买新键。
    s = BillingPurchaseMachine.sessionCreated(
        s,
        const CheckoutSession(
            id: 'cs_1', checkoutUrl: 'https://example.com/pay'));
    expect(s.idempotencyKey, isNull);
  });

  test('credit snapshot: renewal unpaid does not fake credit (B3)', () {
    final DateTime expiry = DateTime.utc(2027, 1, 1);
    final BillingCreditSnapshot before =
        BillingCreditSnapshot(<String, DateTime?>{'a1': expiry});
    // 购买前已 valid, 未付款核验到期未变: 不报到账。
    expect(before.isCredited(<String, DateTime?>{'a1': expiry}), isFalse);
    // 到期延长: 到账。
    expect(
        before.isCredited(<String, DateTime?>{
          'a1': expiry.add(const Duration(days: 30)),
        }),
        isTrue);
    // 新增 valid 成员: 到账。
    expect(
        before.isCredited(<String, DateTime?>{'a1': expiry, 'a2': expiry}),
        isTrue);
    // 首次购买 (快照无 valid) 后出现 valid: 到账; 仍无: 不报。
    const BillingCreditSnapshot empty =
        BillingCreditSnapshot(<String, DateTime?>{});
    expect(empty.isCredited(<String, DateTime?>{'a1': expiry}), isTrue);
    expect(empty.isCredited(const <String, DateTime?>{}), isFalse);
  });

  test('checkout url must be https', () {
    expect(
        parseCheckoutSession(<String, dynamic>{
          'id': 'cs_1',
          'url': 'http://example.com/pay',
        }),
        isNull);
    expect(
        parseCheckoutSession(<String, dynamic>{
          'id': 'cs_1',
          'url': 'https://example.com/pay',
        })?.id,
        'cs_1');
  });

  test('state machine: loading, redirect, credit, timeout, retry', () {
    BillingPurchaseState s = const BillingPurchaseState();
    s = BillingPurchaseMachine.startLoading(s);
    expect(s.phase, BillingPurchasePhase.loadingPlans);
    s = BillingPurchaseMachine.plansLoaded(
        s, parseBillingPlans(serverPlans()));
    expect(s.gateOpen, isTrue);
    s = BillingPurchaseMachine.startCheckout(s,
        newIdempotencyKey: () => 'key-1',
        creditSnapshot: const BillingCreditSnapshot(<String, DateTime?>{}));
    expect(s.phase, BillingPurchasePhase.creatingSession);
    s = BillingPurchaseMachine.sessionCreated(
        s,
        const CheckoutSession(
            id: 'cs_1', checkoutUrl: 'https://example.com/pay'));
    expect(s.phase, BillingPurchasePhase.awaitingRedirect);
    final DateTime now = DateTime.utc(2026, 12, 24, 12);
    s = BillingPurchaseMachine.markPaid(s, now: now);
    expect(s.phase, BillingPurchasePhase.awaitingCredit);
    s = BillingPurchaseMachine.tick(s,
        now: now.add(const Duration(minutes: 11)));
    expect(s.phase, BillingPurchasePhase.failed);
    s = BillingPurchaseMachine.retry(s);
    expect(s.phase, BillingPurchasePhase.idle);
    expect(s.session, isNull);
  });

  // B3' 接线: 快照源必须是购买时 fresh 拉取, 不是面板陈旧列表。
  test('fresh snapshot: credited elsewhere while panel open, no fake (B3-prime)',
      () async {
    final DateTime expiry = DateTime.utc(2027, 1, 1);
    BillingPurchaseState s = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(), parseBillingPlans(serverPlans()));
    int fetches = 0;
    // 面板打开时 a1 未 valid (陈旧表为空); 久开期间他处购买到账,
    // 购买时 fresh 拉取里 a1 已 valid。seed 成员不算 display。
    s = await startCheckoutWithFreshSnapshot<
        ({String id, String status, DateTime? expires, bool display})>(
      s,
      fetchAgents: () async {
        fetches++;
        return <({String id, String status, DateTime? expires, bool display})>[
          (id: 'a1', status: 'valid', expires: expiry, display: true),
          (id: 'seed', status: 'valid', expires: expiry, display: false),
          (id: 'a2', status: 'expired', expires: expiry, display: true),
        ];
      },
      include: (a) => a.display,
      agentId: (a) => a.id,
      subscriptionStatus: (a) => a.status,
      subscriptionExpiresAt: (a) => a.expires,
      newIdempotencyKey: () => 'key-fresh',
    );
    expect(fetches, 1);
    expect(s.phase, BillingPurchasePhase.creatingSession);
    expect(s.creditSnapshot?.validExpiryByAgent,
        <String, DateTime?>{'a1': expiry});
    // 本次未付款核验: 到期未变不假报到账; 真延长才报。
    expect(s.creditSnapshot?.isCredited(<String, DateTime?>{'a1': expiry}),
        isFalse);
    expect(
        s.creditSnapshot?.isCredited(<String, DateTime?>{
          'a1': expiry.add(const Duration(days: 30)),
        }),
        isTrue);
  });

  test('fresh snapshot: fetch failure fail-closed, no session (B3-prime)',
      () async {
    final BillingPurchaseState s = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(), parseBillingPlans(serverPlans()));
    await expectLater(
      startCheckoutWithFreshSnapshot<String>(
        s,
        fetchAgents: () async => throw StateError('hub down'),
        include: (_) => true,
        agentId: (String a) => a,
        subscriptionStatus: (_) => 'valid',
        subscriptionExpiresAt: (_) => null,
        newIdempotencyKey: () => 'key-x',
      ),
      throwsStateError,
    );
    // 原状态未进 creatingSession, 无快照可误报到账。
    expect(s.phase, BillingPurchasePhase.idle);
    expect(s.creditSnapshot, isNull);
  });

  test('fresh snapshot: gate closed does not fetch (B3-prime)', () async {
    final BillingPurchaseState s = BillingPurchaseMachine.plansLoaded(
        const BillingPurchaseState(),
        parseBillingPlans(serverPlans(enabled: false)));
    int fetches = 0;
    final BillingPurchaseState next =
        await startCheckoutWithFreshSnapshot<String>(
      s,
      fetchAgents: () async {
        fetches++;
        return <String>[];
      },
      include: (_) => true,
      agentId: (String a) => a,
      subscriptionStatus: (_) => 'valid',
      subscriptionExpiresAt: (_) => null,
      newIdempotencyKey: () => 'key-x',
    );
    expect(fetches, 0);
    expect(next.phase, BillingPurchasePhase.idle);
  });
}
