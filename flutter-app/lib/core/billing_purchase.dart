import 'l10n.dart';

/// 订阅购买入口纯逻辑 (可单测): 套餐解析 + 购买状态机。
/// 服务端契约 (fleet-kit/app/billing.py plans() + main.py CheckoutIn):
/// GET /billing/plans -> {billing_enabled, mode, channels,
///   plans: [{plan: monthly|yearly, stripe_price_configured: bool}]}
/// POST /billing/checkout-session 必填 plan/success_url/cancel_url/
///   idempotency_key, 回跳址须 https, 返回 {id, url}。
/// 门关/字段缺失 fail-closed, 按钮禁用并写"收款未开放";
/// stripe_price_configured 非 true 的套餐单独禁用。
/// 本端不真收款、不打开支付页、不本地授予任何权益;
/// 到账只认 Hub 订阅相对购买前快照的变化。
enum BillingPurchasePhase {
  idle,
  loadingPlans,
  creatingSession,
  awaitingRedirect,
  awaitingCredit,
  failed,
}

class BillingPlan {
  const BillingPlan({
    required this.id,
    required this.label,
    this.priceText = '',
    this.purchasable = false,
  });
  final String id;
  final String label;
  final String priceText;

  /// 服务端 stripe_price_configured 为 true 才可购; 缺失/非 true
  /// 一律不可购 (fail-closed), 该套餐单独禁用不拖累其它套餐。
  final bool purchasable;

  String get display {
    final String base =
        priceText.isEmpty
            ? label
            : trf('{0} · {1}', <Object?>[label, priceText]);
    return purchasable
        ? base
        : trf('{0} ({1})', <Object?>[base, tr('价格未配置')]);
  }
}

class BillingPlans {
  const BillingPlans({required this.enabled, required this.plans});
  final bool enabled;
  final List<BillingPlan> plans;

  BillingPlan? get firstPlan => plans.isEmpty ? null : plans.first;
  BillingPlan? get firstPurchasable {
    for (final BillingPlan p in plans) {
      if (p.purchasable) return p;
    }
    return null;
  }
}

String? _str(Map<String, dynamic> m, List<String> keys) {
  for (final String k in keys) {
    final Object? v = m[k];
    if (v is String && v.trim().isNotEmpty) return v.trim();
    if (v is num) return v.toString();
  }
  return null;
}

bool _gate(Map<String, dynamic> m) {
  for (final String k in <String>[
    'enabled',
    'payment_enabled',
    'checkout_enabled',
    'billing_enabled',
  ]) {
    final Object? v = m[k];
    if (v is bool) return v;
  }
  // 门字段缺失一律关 (fail-closed), 不猜测开放。
  return false;
}

BillingPlans parseBillingPlans(Map<String, dynamic> data) {
  final Object? raw = data['plans'] ?? data['items'];
  final List<BillingPlan> plans = <BillingPlan>[];
  if (raw is List) {
    for (final Object? item in raw) {
      if (item is! Map) continue;
      final Map<String, dynamic> m =
          item.map((Object? k, Object? v) => MapEntry<String, dynamic>('$k', v));
      final String? id = _str(m, <String>['plan', 'id', 'plan_id', 'code']);
      if (id == null) continue;
      final String label =
          _str(m, <String>['label', 'name', 'plan_label', 'title']) ??
              (id == 'monthly'
                  ? tr('月付')
                  : id == 'yearly'
                      ? tr('年付')
                      : id);
      String price = _str(m, <String>['price_text', 'price_label']) ?? '';
      if (price.isEmpty) {
        final String? amount = _str(m, <String>['price', 'amount']);
        final String? currency = _str(m, <String>['currency']);
        if (amount != null) {
          price = currency == null ? amount : '$currency $amount';
        }
      }
      plans.add(BillingPlan(
        id: id,
        label: label,
        priceText: price,
        purchasable: m['stripe_price_configured'] == true,
      ));
    }
  }
  return BillingPlans(enabled: _gate(data), plans: plans);
}

/// CheckoutIn 真实请求形: 只发 plan/success_url/cancel_url/
/// idempotency_key 四字段; 回跳址须 https, 否则抛错不发请求。
Map<String, dynamic> buildCheckoutRequest({
  required String plan,
  required String successUrl,
  required String cancelUrl,
  required String idempotencyKey,
}) {
  for (final String url in <String>[successUrl, cancelUrl]) {
    final Uri? uri = Uri.tryParse(url);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) {
      throw ArgumentError('return urls must be https');
    }
  }
  if (plan.trim().isEmpty || idempotencyKey.trim().isEmpty) {
    throw ArgumentError('plan and idempotency_key required');
  }
  return <String, dynamic>{
    'plan': plan,
    'success_url': successUrl,
    'cancel_url': cancelUrl,
    'idempotency_key': idempotencyKey,
  };
}

/// 由 Hub 地址拼 https 回跳址; Hub 非 https 返回 null (fail-closed,
/// 调用方不发请求)。严格解析 URI, 不认前缀伪装。
({String successUrl, String cancelUrl})? billingReturnUrls(String hubUrl) {
  final Uri? uri = Uri.tryParse(hubUrl.trim());
  if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
  String base = hubUrl.trim();
  while (base.endsWith('/')) {
    base = base.substring(0, base.length - 1);
  }
  return (
    successUrl: '$base/billing/return?status=success',
    cancelUrl: '$base/billing/return?status=cancel',
  );
}

/// 购买前订阅快照: valid 成员 -> 到期日。到账只认相对快照的变化
/// (新增 valid 成员, 或已有成员到期日延长); 续费用户购买前已
/// valid 且到期未变, 未付款核验不假报到账。
class BillingCreditSnapshot {
  const BillingCreditSnapshot(this.validExpiryByAgent);
  final Map<String, DateTime?> validExpiryByAgent;

  bool isCredited(Map<String, DateTime?> currentValidExpiryByAgent) {
    for (final MapEntry<String, DateTime?> e
        in currentValidExpiryByAgent.entries) {
      if (!validExpiryByAgent.containsKey(e.key)) return true;
      final DateTime? before = validExpiryByAgent[e.key];
      final DateTime? after = e.value;
      if (before != null && after != null && after.isAfter(before)) {
        return true;
      }
    }
    return false;
  }
}

class CheckoutSession {
  const CheckoutSession({required this.id, required this.checkoutUrl});
  final String id;
  final String checkoutUrl;
}

/// checkout_url 只认 https, 其它 scheme 一律拒绝 (防钓鱼跳转)。
CheckoutSession? parseCheckoutSession(Map<String, dynamic> data) {
  final String? url =
      _str(data, <String>['checkout_url', 'url', 'redirect_url']);
  if (url == null) return null;
  final Uri? uri = Uri.tryParse(url);
  if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
  final String id = _str(data, <String>['session_id', 'id']) ?? '';
  return CheckoutSession(id: id, checkoutUrl: url);
}

class BillingPurchaseState {
  const BillingPurchaseState({
    this.phase = BillingPurchasePhase.idle,
    this.plans,
    this.selectedPlanId,
    this.session,
    this.error,
    this.creditDeadline,
    this.idempotencyKey,
    this.attemptPlanId,
    this.creditSnapshot,
  });

  final BillingPurchasePhase phase;
  final BillingPlans? plans;
  final String? selectedPlanId;
  final CheckoutSession? session;
  final String? error;
  final DateTime? creditDeadline;

  /// 幂等键按购买尝试持久: 同套餐同尝试重试 (含响应丢失) 复用
  /// 同键防重复会话; 成功建会话后清键, 换套餐换键。
  final String? idempotencyKey;
  final String? attemptPlanId;
  final BillingCreditSnapshot? creditSnapshot;

  BillingPlan? get selectedPlan {
    for (final BillingPlan p in plans?.plans ?? const <BillingPlan>[]) {
      if (p.id == selectedPlanId) return p;
    }
    return null;
  }

  bool get gateOpen =>
      plans?.enabled == true && plans?.firstPurchasable != null;
  bool get busy =>
      phase == BillingPurchasePhase.loadingPlans ||
      phase == BillingPurchasePhase.creatingSession;

  BillingPurchaseState copyWith({
    BillingPurchasePhase? phase,
    BillingPlans? plans,
    String? selectedPlanId,
    CheckoutSession? session,
    String? error,
    DateTime? creditDeadline,
    String? idempotencyKey,
    String? attemptPlanId,
    BillingCreditSnapshot? creditSnapshot,
    bool clearError = false,
    bool clearSession = false,
    bool clearAttempt = false,
  }) {
    return BillingPurchaseState(
      phase: phase ?? this.phase,
      plans: plans ?? this.plans,
      selectedPlanId: selectedPlanId ?? this.selectedPlanId,
      session: clearSession ? null : (session ?? this.session),
      error: clearError ? null : (error ?? this.error),
      creditDeadline: creditDeadline ?? this.creditDeadline,
      idempotencyKey:
          clearAttempt ? null : (idempotencyKey ?? this.idempotencyKey),
      attemptPlanId:
          clearAttempt ? null : (attemptPlanId ?? this.attemptPlanId),
      creditSnapshot: creditSnapshot ?? this.creditSnapshot,
    );
  }
}

/// 状态机转移 (纯函数): 加载 -> 待回跳 -> 待到账 -> 完成/失败重试。
class BillingPurchaseMachine {
  static const Duration creditTimeout = Duration(minutes: 10);

  static BillingPurchaseState startLoading(BillingPurchaseState s) =>
      s.copyWith(phase: BillingPurchasePhase.loadingPlans, clearError: true);

  static BillingPurchaseState plansLoaded(
      BillingPurchaseState s, BillingPlans plans) {
    return s.copyWith(
      phase: BillingPurchasePhase.idle,
      plans: plans,
      selectedPlanId: plans.plans.any(
              (BillingPlan p) => p.id == s.selectedPlanId && p.purchasable)
          ? s.selectedPlanId
          : plans.firstPurchasable?.id,
      clearError: true,
    );
  }

  static BillingPurchaseState failed(BillingPurchaseState s, String error) =>
      s.copyWith(phase: BillingPurchasePhase.failed, error: error);

  /// 门关/所选套餐不可购/忙碌时不允许创建会话, 原样返回。
  /// 同套餐同尝试复用幂等键, 换套餐或新尝试才生成新键;
  /// 同时记购买前快照供到账核验比对。
  static BillingPurchaseState startCheckout(
    BillingPurchaseState s, {
    required String Function() newIdempotencyKey,
    BillingCreditSnapshot? creditSnapshot,
  }) {
    if (!s.gateOpen || s.busy || s.selectedPlan?.purchasable != true) {
      return s;
    }
    final bool reuse = s.idempotencyKey != null &&
        s.idempotencyKey!.isNotEmpty &&
        s.attemptPlanId == s.selectedPlanId;
    return s.copyWith(
      phase: BillingPurchasePhase.creatingSession,
      clearError: true,
      idempotencyKey: reuse ? s.idempotencyKey : newIdempotencyKey(),
      attemptPlanId: s.selectedPlanId,
      creditSnapshot: creditSnapshot ?? s.creditSnapshot,
    );
  }

  static BillingPurchaseState sessionCreated(
      BillingPurchaseState s, CheckoutSession session) {
    return s.copyWith(
      phase: BillingPurchasePhase.awaitingRedirect,
      session: session,
      clearError: true,
      // 会话已建成, 本次尝试结束; 下次购买生成新幂等键。
      clearAttempt: true,
    );
  }

  /// 用户称已完成支付: 只转待到账等 Hub 核验, 不本地授予权益。
  static BillingPurchaseState markPaid(BillingPurchaseState s,
      {DateTime? now}) {
    if (s.phase != BillingPurchasePhase.awaitingRedirect) return s;
    return s.copyWith(
      phase: BillingPurchasePhase.awaitingCredit,
      creditDeadline: (now ?? DateTime.now()).add(creditTimeout),
      clearError: true,
    );
  }

  static BillingPurchaseState creditConfirmed(BillingPurchaseState s) =>
      s.copyWith(
          phase: BillingPurchasePhase.idle,
          clearError: true,
          clearSession: true);

  /// 待到账超时 -> 失败, 可重试核验/重新购买。
  static BillingPurchaseState tick(BillingPurchaseState s, {DateTime? now}) {
    if (s.phase == BillingPurchasePhase.awaitingCredit &&
        s.creditDeadline != null &&
        (now ?? DateTime.now()).isAfter(s.creditDeadline!)) {
      return failed(s, tr('待到账超时, 请重试核验'));
    }
    return s;
  }

  static BillingPurchaseState retry(BillingPurchaseState s) => s.copyWith(
      phase: BillingPurchasePhase.idle, clearError: true, clearSession: true);
}

/// 购买时 fresh 快照接线 (B3'): 点购买时现拉成员表建快照, 不认
/// 面板打开时加载的陈旧列表——面板久开期间他处到账/续费的
/// valid 成员必须进快照, 否则本次未付款核验会假报到账。
/// 门关/忙碌/所选不可购: 不拉取, 原样返回 (同 startCheckout)。
/// 拉取抛错: 上抛, 调用方转 failed 且不建会话 (fail-closed);
/// 绝不吞错成空快照继续, 空快照会把已有 valid 误判为新增到账。
Future<BillingPurchaseState> startCheckoutWithFreshSnapshot<T>(
  BillingPurchaseState s, {
  required Future<List<T>> Function() fetchAgents,
  required bool Function(T agent) include,
  required String Function(T agent) agentId,
  required String Function(T agent) subscriptionStatus,
  required DateTime? Function(T agent) subscriptionExpiresAt,
  required String Function() newIdempotencyKey,
}) async {
  if (!s.gateOpen || s.busy || s.selectedPlan?.purchasable != true) {
    return s;
  }
  final List<T> fresh = await fetchAgents();
  final BillingCreditSnapshot snapshot = BillingCreditSnapshot(
      <String, DateTime?>{
        for (final T a in fresh)
          if (include(a) && subscriptionStatus(a) == 'valid')
            agentId(a): subscriptionExpiresAt(a),
      });
  return BillingPurchaseMachine.startCheckout(
    s,
    creditSnapshot: snapshot,
    newIdempotencyKey: newIdempotencyKey,
  );
}
