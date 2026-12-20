// Octopus #342 硬化: 单一纯函数裁决管线 (设计 v1-v1.4 + wuse 有条件定版 C1-C4)。
// 纯函数: 无 IO、无时钟、无随机。采集/执行/落盘在管线外, 本模块只裁决与声明 fallback。
// 出处编号: v1 §1.3 A0-A10、v1.1 N1-N7、v1.2 M1/S1-S3、v1.3 M1-1..M1-3/S3-1、
// v1.4 M1-1b clearedStamp 水位、wuse 定版条件 C2/C3。冲突以新版为准。

/// 服务端戳 (同域可比, v1.4 前提; 本模块不读墙钟)。
typedef ServerStamp = int;

/// 身份字段 (v1 §2: 排他命名空间 stableId/channel, 邮箱相同不构成同一身份)。
/// 对齐聚类在采集层完成; 本模块只用它做意图/动作归属与重查 (iii) 精确比较。
class IdentityFields {
  const IdentityFields({
    this.stableId,
    this.channel,
    this.email,
    this.identities = const <String>[],
  });

  final String? stableId;
  final String? channel;
  final String? email;

  /// 全部带命名空间身份 (如 youtube-channel:/email:/stable:),
  /// 重查 (iii) 身份字段变化以全集精确比较, 不只抽三字段。
  final List<String> identities;

  @override
  bool operator ==(Object other) =>
      other is IdentityFields &&
      other.stableId == stableId &&
      other.channel == channel &&
      other.email == email &&
      _stringListEquals(other.identities, identities);

  @override
  int get hashCode =>
      Object.hash(stableId, channel, email, Object.hashAll(identities));

  @override
  String toString() =>
      'IdentityFields(stableId: $stableId, channel: $channel, email: $email)';
}

bool _stringListEquals(List<String> a, List<String> b) {
  if (a.length != b.length) return false;
  for (var i = 0; i < a.length; i++) {
    if (a[i] != b[i]) return false;
  }
  return true;
}

/// 本机条目快照。connectedAt 只展示、不进裁决, 故不入本类型 (v1 §1.1)。
class LocalEntry {
  const LocalEntry({
    required this.identity,
    required this.fingerprint,
    this.accountId,
    this.cloudFingerprint,
  });

  final IdentityFields identity;
  final String? accountId;

  /// 本机密钥指纹。
  final String fingerprint;

  /// 基线: 上次已确认的云端指纹, 可空 (v1 §1.4)。
  final String? cloudFingerprint;

  String? get baseline => cloudFingerprint;
}

/// 云端凭据条目快照。
class CloudEntry {
  const CloudEntry({
    required this.identity,
    required this.fingerprint,
    required this.serverStamp,
    this.accountId,
    this.expired = false,
    this.hasGrant = true,
    this.badShape = false,
  });

  final IdentityFields identity;
  final String? accountId;
  final String fingerprint;
  final ServerStamp serverStamp;
  final bool expired;
  final bool hasGrant;
  final bool badShape;

  /// 不可用原因; null 表示可用 (A6/A9 展示分流)。
  DegradedReason? get unusableReason {
    if (badShape) return DegradedReason.badShape;
    if (expired) return DegradedReason.expired;
    if (!hasGrant) return DegradedReason.noGrant;
    return null;
  }

  bool get usable => unusableReason == null;
}

/// clearedStamp 种类 (v1.4): real=真实清除水位, migrationFence=backfill 围栏。
enum ClearedKind { real, migrationFence }

/// 墓碑对 (v1.4 M1-1b + 架构补充双记录口径): 存储为双记录
/// (tombstone 条目 + cleared 水位记录), 输入含 pairKnown 标志。
/// pairKnown=false 表示两记录皆 absent = eff 未知 (遗留消失/非法删);
/// pairKnown=true 且 tomb/cleared 皆 null = eff=null 已知, A8 补推照常。
/// migrationFence 同未知格。effKnown = pairKnown 且非 migrationFence;
/// eff 未知走 C2 前置守卫 (零 Push、不 DeleteLocal、降级计数),
/// A2 显式保存除外 (手势 Push 照常, 登记 observed=null)。
class TombstonePair {
  const TombstonePair({
    this.tombStamp,
    this.clearedStamp,
    this.clearedKind,
    this.pairKnown = true,
  });

  /// 已知无墓碑无水位 (v1.4 新建身份初值)。
  const TombstonePair.knownEmpty()
      : tombStamp = null,
        clearedStamp = null,
        clearedKind = null,
        pairKnown = true;

  /// 两记录皆 absent: eff 未知, 严禁读作 eff=null 已知 (架构补充)。
  const TombstonePair.absent()
      : tombStamp = null,
        clearedStamp = null,
        clearedKind = null,
        pairKnown = false;

  /// backfill 围栏: 现戳空, 水位=backfillStamp, eff 未决 (v1.4 格 9)。
  const TombstonePair.migrationFence(ServerStamp backfillStamp)
      : tombStamp = null,
        clearedStamp = backfillStamp,
        clearedKind = ClearedKind.migrationFence,
        pairKnown = true;

  final ServerStamp? tombStamp;
  final ServerStamp? clearedStamp;
  final ClearedKind? clearedKind;

  /// 双记录是否在场可读; false = 两记录皆 absent, eff 未知。
  final bool pairKnown;

  /// eff 是否已决: pairKnown 且非 migrationFence 未决。
  bool get effKnown =>
      pairKnown && clearedKind != ClearedKind.migrationFence;

  @override
  bool operator ==(Object other) =>
      other is TombstonePair &&
      other.tombStamp == tombStamp &&
      other.clearedStamp == clearedStamp &&
      other.clearedKind == clearedKind &&
      other.pairKnown == pairKnown;

  @override
  int get hashCode =>
      Object.hash(tombStamp, clearedStamp, clearedKind, pairKnown);

  @override
  String toString() => 'TombstonePair(tomb: $tombStamp, '
      'cleared: $clearedStamp, kind: $clearedKind, pairKnown: $pairKnown)';
}

/// effTombStamp 单点定义 (v1.4): max(tombStamp, clearedStamp), null 按 -inf。
/// A4/A5/A8/保留格 ClearTombstone/I13 的墓碑输入一律读此值, 不直读现戳;
/// effKnown=false 时调用方必须先走未知守卫, 不得把返回值当已证实水位判死/放行。
ServerStamp? effTombStamp(TombstonePair pair) {
  final tomb = pair.tombStamp;
  final cleared = pair.clearedStamp;
  if (tomb == null) return cleared;
  if (cleared == null) return tomb;
  return tomb > cleared ? tomb : cleared;
}

/// tombstoneSuppresses 单点定义 (v1 §1.5 + v1.4 eff 输入):
/// eff 非空且 (cloud 空或 eff > credStamp) 才压制; 等戳凭据胜。
bool tombstoneSuppresses(ServerStamp? eff, CloudEntry? cloud) {
  if (eff == null) return false;
  if (cloud == null) return true;
  return eff > cloud.serverStamp;
}

enum IntentKind { delete, repush }

/// repush 来源 (v1.1 N1): explicitSave 强制推语义, recovery 套基线规则。
enum RepushOrigin { explicitSave, recovery }

/// 未结算意图 (v1.1 N1 结构定版)。上下文登记时写一次, 重试逐字保留 (I14)。
class SyncIntent {
  const SyncIntent({
    required this.kind,
    required this.qid,
    required this.identity,
    this.targetFingerprint,
    this.observedTombStamp,
    this.origin,
  });

  /// 旧版队列遗留 delete: 无 target, 按 null 核 (R-LEGACY 安全侧)。
  const SyncIntent.legacyDelete({
    required this.qid,
    required this.identity,
  })  : kind = IntentKind.delete,
        targetFingerprint = null,
        observedTombStamp = null,
        origin = null;

  /// 旧版队列遗留 repush: 按 recovery + observed=null 核 (R-LEGACY)。
  const SyncIntent.legacyRepush({
    required this.qid,
    required this.identity,
  })  : kind = IntentKind.repush,
        targetFingerprint = null,
        observedTombStamp = null,
        origin = RepushOrigin.recovery;

  final IntentKind kind;
  final int qid;
  final IdentityFields identity;

  /// 仅 delete: 登记时已知云凭据指纹, 可空。
  final String? targetFingerprint;

  /// 仅 repush: 登记时所见 effTombStamp (v1.4 改 eff), 可空。
  final ServerStamp? observedTombStamp;

  /// 仅 repush; 缺省按 recovery 读 (遗留意图安全侧)。
  final RepushOrigin? origin;

  RepushOrigin get effectiveOrigin => origin ?? RepushOrigin.recovery;

  @override
  bool operator ==(Object other) =>
      other is SyncIntent &&
      other.kind == kind &&
      other.qid == qid &&
      other.identity == identity &&
      other.targetFingerprint == targetFingerprint &&
      other.observedTombStamp == observedTombStamp &&
      other.origin == origin;

  @override
  int get hashCode => Object.hash(
        kind,
        qid,
        identity,
        targetFingerprint,
        observedTombStamp,
        origin,
      );

  @override
  String toString() => 'SyncIntent($kind, qid: $qid, '
      'target: $targetFingerprint, observed: $observedTombStamp, '
      'origin: $origin)';
}

/// 新意图登记草案: qid 由执行器在队列锁内分配 (N7 单调 + M1-3(a) 复核),
/// 管线只声明 kind 与上下文, 不分配 qid。
class IntentDraft {
  const IntentDraft({
    required this.kind,
    required this.identity,
    this.targetFingerprint,
    this.observedTombStamp,
    this.origin,
  });

  final IntentKind kind;
  final IdentityFields identity;
  final String? targetFingerprint;
  final ServerStamp? observedTombStamp;
  final RepushOrigin? origin;

  @override
  bool operator ==(Object other) =>
      other is IntentDraft &&
      other.kind == kind &&
      other.identity == identity &&
      other.targetFingerprint == targetFingerprint &&
      other.observedTombStamp == observedTombStamp &&
      other.origin == origin;

  @override
  int get hashCode => Object.hash(
        kind,
        identity,
        targetFingerprint,
        observedTombStamp,
        origin,
      );

  @override
  String toString() => 'IntentDraft($kind, target: $targetFingerprint, '
      'observed: $observedTombStamp, origin: $origin)';
}

/// 本轮显式用户动作 (N3: 仅 P1 保存手势 / P3 断开手势两处可置)。
enum ExplicitAction { save, disconnect }

/// 单身份裁决输入快照 (v1 §1.1, v1.4 墓碑对)。字段须同一次采集:
/// 云 snapshot -> 本机读 -> 队列读 (N2 三读顺序)。
class AccountInput {
  AccountInput({
    required this.identity,
    this.local,
    this.cloud,
    this.tombstonePair = const TombstonePair.knownEmpty(),
    this.rawIntents = const <SyncIntent>[],
    this.explicit,
    this.cloudOk = true,
    Set<int>? rawIntentQids,
  }) : rawIntentQids = rawIntentQids ??
            rawIntents.map((intent) => intent.qid).toSet();

  final IdentityFields identity;
  final LocalEntry? local;
  final CloudEntry? cloud;
  final TombstonePair tombstonePair;

  /// 队列原始意图 (未规范化); adjudicate 入口先过 normalizeIntents (N7)。
  final List<SyncIntent> rawIntents;
  final ExplicitAction? explicit;

  /// 云快照是否可信; false 走 A0 (零云写、零判死, N6)。
  final bool cloudOk;

  /// 快照该身份原始 qid 集 (规范化前), 重查 (ii) 比对基准 (N2)。
  final Set<int> rawIntentQids;
}

enum BaselineVerdict { equal, localRotated, cloudWins }

/// baselineRule 单点定义 (v1 §1.4, A5/A7 共用): 墙钟永不参与,
/// baseline 空且指纹不等永远 cloudWins, 不猜。
BaselineVerdict baselineRule(LocalEntry local, CloudEntry cloud) {
  if (local.fingerprint == cloud.fingerprint) return BaselineVerdict.equal;
  final baseline = local.baseline;
  if (baseline != null && cloud.fingerprint == baseline) {
    return BaselineVerdict.localRotated;
  }
  return BaselineVerdict.cloudWins;
}

/// normalizeIntents 详细结果 (计数供执行器记日志, N7)。
class NormalizeResult {
  const NormalizeResult({
    required this.intent,
    required this.droppedCount,
    required this.duplicateQidConflict,
  });

  final SyncIntent? intent;
  final int droppedCount;
  final bool duplicateQidConflict;
}

/// 意图取代/去重单点 (v1.1 N7): explicit 取代同身份旧意图 (本轮 explicit
/// 直接裁决, 旧意图由结算清除或新登记覆盖); 无 explicit 保留 qid 最大者;
/// 同 qid 冲突条目全部丢弃 (安全侧), 其余再取最大。
NormalizeResult normalizeIntentsDetailed(
  List<SyncIntent> rawIntents,
  ExplicitAction? explicit,
) {
  if (rawIntents.isEmpty) {
    return const NormalizeResult(
      intent: null,
      droppedCount: 0,
      duplicateQidConflict: false,
    );
  }
  if (explicit != null) {
    return NormalizeResult(
      intent: null,
      droppedCount: rawIntents.length,
      duplicateQidConflict: false,
    );
  }
  final qidCounts = <int, int>{};
  for (final intent in rawIntents) {
    qidCounts[intent.qid] = (qidCounts[intent.qid] ?? 0) + 1;
  }
  final survivors = rawIntents
      .where((intent) => qidCounts[intent.qid] == 1)
      .toList(growable: false);
  final duplicateConflict = survivors.length != rawIntents.length;
  if (survivors.isEmpty) {
    return NormalizeResult(
      intent: null,
      droppedCount: rawIntents.length,
      duplicateQidConflict: duplicateConflict,
    );
  }
  var best = survivors.first;
  for (final intent in survivors.skip(1)) {
    if (intent.qid > best.qid) best = intent;
  }
  return NormalizeResult(
    intent: best,
    droppedCount: rawIntents.length - 1,
    duplicateQidConflict: duplicateConflict,
  );
}

/// normalizeIntents 单点入口 (N7 签名): 返回至多一条意图 (I7)。
SyncIntent? normalizeIntents(
  List<SyncIntent> rawIntents,
  ExplicitAction? explicit,
) =>
    normalizeIntentsDetailed(rawIntents, explicit).intent;

/// 八种写动作词表 (v1.1 N4 定版)。
enum WriteActionKind {
  pushCredential,
  clearTombstone,
  writeTombstoneAndDeleteCredential,
  writeTombstoneOnly,
  deleteCredentialOnly,
  deleteLocal,
  setBaseline,
  setIntent,
}

/// Push 来源格 (M1 否决处置分格 + fallback 分行)。
enum PushSource { a2ExplicitSave, a5Intent, a7a8Recovery }

/// 写动作失败 fallback 种类 (N4 表 + S2/S3-1 增行)。
enum FallbackKind {
  /// 无 fallback (不应出现于写动作, 保留给完整性)。
  none,

  /// 登记新意图草案 (受 M1-3(a) 登记前复核约束)。
  registerDraft,

  /// 原意图逐字保留重试 (上下文不刷新, I14)。
  retainIntentVerbatim,

  /// 不登记意图, 下一轮同格/保留格重试 (ClearTombstone、SetBaseline、A4 DeleteLocal)。
  retryNextRoundNoIntent,

  /// 去重孤儿保留清理清单下一轮重试并计数 (N4 孤儿行)。
  retainOrphanForRetry,

  /// SetIntent 落盘失败: 报持久化错误并计数, 下一轮按队列实况重裁决。
  reportPersistenceError,
}

/// 管线预声明的失败 fallback: 执行器只照表落盘, 不自带裁决 (N4)。
class FallbackDeclaration {
  const FallbackDeclaration({
    required this.kind,
    required this.code,
    this.draft,
  });

  final FallbackKind kind;

  /// 出处代码, 如 'N4:push-A2'、'S2:deleteLocal-A1'。
  final String code;

  /// kind=registerDraft 时的新意图草案。
  final IntentDraft? draft;

  @override
  String toString() => 'Fallback($code, $kind, draft: $draft)';
}

/// 一条写动作。清单顺序钉死: 云写 -> DeleteLocal -> SetBaseline -> SetIntent (N4)。
class SyncAction {
  const SyncAction({
    required this.kind,
    required this.identity,
    required this.cell,
    required this.fallback,
    this.baselineFingerprint,
    this.intentDraft,
    this.pushSource,
    this.unconditional = false,
    this.requiresSuccessOf = const <WriteActionKind>{},
  });

  final WriteActionKind kind;
  final IdentityFields identity;

  /// 裁决表出处格, 如 'A2'、'A3(ii)'、'A5-expired'。
  final String cell;
  final FallbackDeclaration fallback;

  /// kind=setBaseline 时的新基线指纹。
  final String? baselineFingerprint;

  /// kind=setIntent 时: 非空=登记草案, 空=清除意图 SetIntent(null)。
  final IntentDraft? intentDraft;

  /// kind=pushCredential 时的来源格 (M1 分格)。
  final PushSource? pushSource;

  /// DeleteLocal 是否无条件执行 (A1/A0 显式断开手势语义, N4/N6);
  /// 其余 DeleteLocal 依赖前置云写成功 (I5)。
  final bool unconditional;

  /// 本动作执行前须成功的同清单前置动作种类 (结算依赖, N4)。
  /// SetBaseline/SetIntent 彼此不互阻 (恒尝试), 但受此集约束:
  /// 如 A2 两者均须 Push 成功, Push 失败改走 fallback 登记。
  final Set<WriteActionKind> requiresSuccessOf;

  bool get isCloudWrite =>
      kind == WriteActionKind.pushCredential ||
      kind == WriteActionKind.clearTombstone ||
      kind == WriteActionKind.writeTombstoneAndDeleteCredential ||
      kind == WriteActionKind.writeTombstoneOnly ||
      kind == WriteActionKind.deleteCredentialOnly;

  bool get isSetIntentClear =>
      kind == WriteActionKind.setIntent && intentDraft == null;

  @override
  String toString() => 'SyncAction($cell, $kind, fallback: ${fallback.code})';
}

/// 降级展示原因 (v1 §1.2 + M1-3(b) identityChanged + v1.4 tombstoneAmbiguous
/// + M1-3(a) supersededByNewIntent)。
enum DegradedReason {
  cloudWins,
  expired,
  noGrant,
  badShape,
  pendingSync,
  tombstoneAmbiguous,
  identityChanged,
  supersededByNewIntent,
}

/// 展示类输出 (N4: 与写动作分离, 无结算、无 fallback, 永不触发意图变更)。
enum DisplayKind { keepLocalDegraded, cloudOnly, normal }

class DisplayAction {
  const DisplayAction({
    required this.kind,
    required this.identity,
    this.reason,
  });

  final DisplayKind kind;
  final IdentityFields identity;

  /// keepLocalDegraded 必有; cloudOnly 不可用时有; normal 为空。
  final DegradedReason? reason;

  @override
  String toString() => 'DisplayAction($kind, reason: $reason)';
}

/// adjudicate 输出: 写动作清单 (已按 N4 顺序) + 展示类 + 规范化信息。
class AdjudicationResult {
  const AdjudicationResult({
    required this.cell,
    required this.writes,
    required this.displays,
    required this.normalizedIntent,
    required this.droppedIntentCount,
    required this.duplicateQidConflict,
    this.countTombstoneAmbiguous = false,
  });

  /// 命中的裁决格 (组合格如 'A3(i)->A6')。
  final String cell;
  final List<SyncAction> writes;
  final List<DisplayAction> displays;
  final SyncIntent? normalizedIntent;
  final int droppedIntentCount;
  final bool duplicateQidConflict;

  /// 未知格计数信号 (C2/架构补充): 执行器据此记 tombstoneAmbiguous 计数。
  final bool countTombstoneAmbiguous;

  bool hasKind(WriteActionKind kind) =>
      writes.any((action) => action.kind == kind);

  SyncAction? firstOfKind(WriteActionKind kind) {
    for (final action in writes) {
      if (action.kind == kind) return action;
    }
    return null;
  }

  bool get hasCloudWrite => writes.any((action) => action.isCloudWrite);
}

// ---------------------------------------------------------------------------
// 内部构造助手 (fallback 声明逐行对应 N4 表 + S2/S3-1)
// ---------------------------------------------------------------------------

FallbackDeclaration _registerFallback(IntentDraft draft, String code) =>
    FallbackDeclaration(
      kind: FallbackKind.registerDraft,
      code: code,
      draft: draft,
    );

FallbackDeclaration _retainFallback(String code) => FallbackDeclaration(
      kind: FallbackKind.retainIntentVerbatim,
      code: code,
    );

FallbackDeclaration _retryFallback(String code) => FallbackDeclaration(
      kind: FallbackKind.retryNextRoundNoIntent,
      code: code,
    );

IntentDraft _deleteDraft(IdentityFields identity, String? target) =>
    IntentDraft(
      kind: IntentKind.delete,
      identity: identity,
      targetFingerprint: target,
    );

IntentDraft _repushDraft(
  IdentityFields identity,
  RepushOrigin origin,
  ServerStamp? observed,
) =>
    IntentDraft(
      kind: IntentKind.repush,
      identity: identity,
      observedTombStamp: observed,
      origin: origin,
    );

SyncAction _pushAction(
  AccountInput input,
  String cell,
  PushSource source,
  FallbackDeclaration fallback,
) =>
    SyncAction(
      kind: WriteActionKind.pushCredential,
      identity: input.identity,
      cell: cell,
      fallback: fallback,
      pushSource: source,
    );

SyncAction _clearTombstoneAction(AccountInput input, String cell) =>
    SyncAction(
      kind: WriteActionKind.clearTombstone,
      identity: input.identity,
      cell: cell,
      // N4: Clear 失败无意图登记, 墓碑保留, 下一轮保留格重输出; fold 语义 v1.4。
      fallback: _retryFallback('N4:clearTombstone'),
    );

SyncAction _deleteLocalAction(
  AccountInput input,
  String cell,
  FallbackDeclaration fallback, {
  bool unconditional = false,
  Set<WriteActionKind> requiresSuccessOf = const <WriteActionKind>{},
}) =>
    SyncAction(
      kind: WriteActionKind.deleteLocal,
      identity: input.identity,
      cell: cell,
      fallback: fallback,
      unconditional: unconditional,
      requiresSuccessOf: requiresSuccessOf,
    );

SyncAction _setBaselineAction(
  AccountInput input,
  String cell,
  String fingerprint, {
  Set<WriteActionKind> requiresSuccessOf = const <WriteActionKind>{},
}) =>
    SyncAction(
      kind: WriteActionKind.setBaseline,
      identity: input.identity,
      cell: cell,
      // N4: SetBaseline 失败基线保持旧值, 无新意图, 下一轮相等格重输出。
      fallback: _retryFallback('N4:setBaseline'),
      baselineFingerprint: fingerprint,
      requiresSuccessOf: requiresSuccessOf,
    );

SyncAction _setIntentAction(
  AccountInput input,
  String cell,
  IntentDraft? draft, {
  Set<WriteActionKind> requiresSuccessOf = const <WriteActionKind>{},
}) =>
    SyncAction(
      kind: WriteActionKind.setIntent,
      identity: input.identity,
      cell: cell,
      // N4: SetIntent 落盘失败报持久化错误并计数, 不静默吞错。
      fallback: const FallbackDeclaration(
        kind: FallbackKind.reportPersistenceError,
        code: 'N4:setIntent',
      ),
      intentDraft: draft,
      requiresSuccessOf: requiresSuccessOf,
    );

DisplayAction _degraded(AccountInput input, DegradedReason reason) =>
    DisplayAction(
      kind: DisplayKind.keepLocalDegraded,
      identity: input.identity,
      reason: reason,
    );

DisplayAction _normal(AccountInput input) => DisplayAction(
      kind: DisplayKind.normal,
      identity: input.identity,
    );

DisplayAction _cloudOnly(AccountInput input, DegradedReason? reason) =>
    DisplayAction(
      kind: DisplayKind.cloudOnly,
      identity: input.identity,
      reason: reason,
    );

int _actionRank(WriteActionKind kind) {
  switch (kind) {
    case WriteActionKind.pushCredential:
    case WriteActionKind.clearTombstone:
    case WriteActionKind.writeTombstoneAndDeleteCredential:
    case WriteActionKind.writeTombstoneOnly:
    case WriteActionKind.deleteCredentialOnly:
      return 0; // 云写
    case WriteActionKind.deleteLocal:
      return 1;
    case WriteActionKind.setBaseline:
      return 2;
    case WriteActionKind.setIntent:
      return 3;
  }
}

/// N4 顺序钉死: 云写 -> DeleteLocal -> SetBaseline -> SetIntent (稳定排序)。
List<SyncAction> _ordered(List<SyncAction> writes) {
  final indexed = <MapEntry<int, SyncAction>>[
    for (var i = 0; i < writes.length; i++) MapEntry(i, writes[i]),
  ];
  indexed.sort((a, b) {
    final rank = _actionRank(a.value.kind).compareTo(_actionRank(b.value.kind));
    return rank != 0 ? rank : a.key.compareTo(b.key);
  });
  return indexed.map((entry) => entry.value).toList(growable: false);
}

AdjudicationResult _result(
  String cell,
  List<SyncAction> writes,
  List<DisplayAction> displays, {
  SyncIntent? normalizedIntent,
  int droppedIntentCount = 0,
  bool duplicateQidConflict = false,
  bool countTombstoneAmbiguous = false,
}) =>
    AdjudicationResult(
      cell: cell,
      writes: _ordered(writes),
      displays: displays,
      normalizedIntent: normalizedIntent,
      droppedIntentCount: droppedIntentCount,
      duplicateQidConflict: duplicateQidConflict,
      countTombstoneAmbiguous: countTombstoneAmbiguous,
    );

/// 真实压制证据 (eff 未知时仍可判死): 现戳压制或 real 水位压制 (v1.4 格 9/11/12)。
/// migrationFence 水位不是真实压制, 不在此列。
bool _realSuppression(TombstonePair pair, CloudEntry? cloud) {
  final tomb = pair.tombStamp;
  if (tomb != null && tombstoneSuppresses(tomb, cloud)) return true;
  final cleared = pair.clearedStamp;
  if (pair.clearedKind == ClearedKind.real &&
      cleared != null &&
      tombstoneSuppresses(cleared, cloud)) {
    return true;
  }
  return false;
}

/// 已证实的压制: eff 已知按 eff 判 (v1.4 单点), eff 未知只认真实压制证据。
bool _provenSuppression(AccountInput input) {
  final pair = input.tombstonePair;
  if (pair.effKnown) {
    return tombstoneSuppresses(effTombStamp(pair), input.cloud);
  }
  return _realSuppression(pair, input.cloud);
}

/// 保留格 ClearTombstone 输出条件 (N5 + v1.4): cloud 非空、eff 非空、
/// credStamp >= eff 才输出 (等戳凭据胜); 现戳在场或 fence 待 fold 转 real 时输出,
/// 已 fold 的 real 水位 (现戳空) 不重复输出。执行为 fold 原子写 (v1.4)。
bool _shouldClearTombstone(AccountInput input) {
  final cloud = input.cloud;
  if (cloud == null) return false;
  final eff = effTombStamp(input.tombstonePair);
  if (eff == null) return false;
  if (cloud.serverStamp < eff) return false;
  return input.tombstonePair.tombStamp != null ||
      input.tombstonePair.clearedKind == ClearedKind.migrationFence;
}

List<SyncAction> _maybeClear(AccountInput input, String cell) =>
    _shouldClearTombstone(input)
        ? <SyncAction>[_clearTombstoneAction(input, cell)]
        : const <SyncAction>[];

// ---------------------------------------------------------------------------
// 裁决管线 adjudicate (A0-A10 全格, 优先级自上而下首个命中)
// ---------------------------------------------------------------------------

/// 单一裁决管线纯函数。输入同一次采集快照, 输出动作清单 + 展示类。
AdjudicationResult adjudicate(AccountInput input) {
  final normalized = normalizeIntentsDetailed(
    input.rawIntents,
    input.explicit,
  );
  final intent = normalized.intent;

  AdjudicationResult finish(
    String cell,
    List<SyncAction> writes,
    List<DisplayAction> displays, {
    bool countTombstoneAmbiguous = false,
  }) =>
      _result(
        cell,
        writes,
        displays,
        normalizedIntent: intent,
        droppedIntentCount: normalized.droppedCount,
        duplicateQidConflict: normalized.duplicateQidConflict,
        countTombstoneAmbiguous: countTombstoneAmbiguous,
      );

  // A0: cloudOk=false (N6 定版)。零云写、零裁决判死; 显式断开删本机为唯一例外。
  if (!input.cloudOk) {
    if (input.explicit == ExplicitAction.disconnect) {
      final local = input.local;
      final target = local?.cloudFingerprint ?? local?.fingerprint;
      final draft = _deleteDraft(input.identity, target);
      return finish(
        'A0-disconnect',
        <SyncAction>[
          if (local != null)
            _deleteLocalAction(
              input,
              'A0',
              // S2: A0 DeleteLocal 失败保留/登记同一 delete 意图。
              _registerFallback(draft, 'S2:deleteLocal-A0'),
              unconditional: true,
            ),
          _setIntentAction(input, 'A0', draft),
        ],
        const <DisplayAction>[],
      );
    }
    if (input.explicit == ExplicitAction.save) {
      if (input.local == null) {
        // G4: explicit=save + local 空采集层拒绝, 管线防御性零写降级。
        return finish(
          'A0-save-noLocal',
          const <SyncAction>[],
          <DisplayAction>[_degraded(input, DegradedReason.pendingSync)],
        );
      }
      // G2/N6: 离线显式保存登记 repush (observed=null, R-D 安全侧), 基线不动。
      return finish(
        'A0-save',
        <SyncAction>[
          _setIntentAction(
            input,
            'A0',
            _repushDraft(input.identity, RepushOrigin.explicitSave, null),
          ),
        ],
        <DisplayAction>[_degraded(input, DegradedReason.pendingSync)],
      );
    }
    // 无 explicit: 意图只增不减 (不清除), 本地/意图在场才降级展示 (I9)。
    final showDegraded = input.local != null || intent != null;
    return finish(
      'A0',
      const <SyncAction>[],
      showDegraded
          ? <DisplayAction>[_degraded(input, DegradedReason.pendingSync)]
          : const <DisplayAction>[],
    );
  }

  // A1: explicit=disconnect。云写传播删除 + DeleteLocal 无条件 (手势语义, N4);
  // 成功 SetIntent(null) 取代旧意图, 任一失败登记 delete (target=快照 cloud.fp)。
  if (input.explicit == ExplicitAction.disconnect) {
    final draft = _deleteDraft(input.identity, input.cloud?.fingerprint);
    final cloudWrite = SyncAction(
      kind: WriteActionKind.writeTombstoneAndDeleteCredential,
      identity: input.identity,
      cell: 'A1',
      fallback: _registerFallback(draft, 'N4:writeTombstone-A1'),
    );
    final requires = <WriteActionKind>{
      WriteActionKind.writeTombstoneAndDeleteCredential,
      if (input.local != null) WriteActionKind.deleteLocal,
    };
    return finish(
      'A1',
      <SyncAction>[
        cloudWrite,
        if (input.local != null)
          _deleteLocalAction(
            input,
            'A1',
            // S2: A1 DeleteLocal 失败登记同一 delete, 不 SetIntent(null)。
            _registerFallback(draft, 'S2:deleteLocal-A1'),
            unconditional: true,
          ),
        _setIntentAction(input, 'A1', null, requiresSuccessOf: requires),
      ],
      const <DisplayAction>[],
    );
  }

  // A2: explicit=save 且 local 非空。无条件 Push 压云值/墓碑 (用户意图语义, N3);
  // ClearTombstone 延下一轮保留格 (N4-iv), 本轮只 SetBaseline + SetIntent(null)。
  // observed 登记取快照 eff (v1.4); eff 未知 (pairKnown=false/migrationFence)
  // 时 observed=null, 次轮以新快照 eff 核 (架构补充救回格)。
  // C3(iii): 重跑须重采快照重登记 observed, 执行器职责, 本函数只读本轮快照。
  if (input.explicit == ExplicitAction.save) {
    final local = input.local;
    if (local == null) {
      // G4 防御格: 采集层保证不可达。
      return finish(
        'A2-noLocal',
        const <SyncAction>[],
        <DisplayAction>[_degraded(input, DegradedReason.badShape)],
      );
    }
    final eff = input.tombstonePair.effKnown
        ? effTombStamp(input.tombstonePair)
        : null;
    return finish(
      'A2',
      <SyncAction>[
        _pushAction(
          input,
          'A2',
          PushSource.a2ExplicitSave,
          _registerFallback(
            _repushDraft(input.identity, RepushOrigin.explicitSave, eff),
            'N4:push-A2',
          ),
        ),
        _setBaselineAction(
          input,
          'A2',
          local.fingerprint,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
        _setIntentAction(
          input,
          'A2',
          null,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
      ],
      <DisplayAction>[_normal(input)],
      countTombstoneAmbiguous: !input.tombstonePair.effKnown,
    );
  }

  // A3: intent=delete, explicit 空 (N1 五格)。
  if (intent != null && intent.kind == IntentKind.delete) {
    final cloud = input.cloud;
    // 格 (i): cloud 非空且 fp != target (含 target 空) -> 过期, 转无意图裁决
    // (含 A4, S1), 不跳格; SetIntent(null) 须子裁决主写成功才落 (I5/I13)。
    if (cloud != null && cloud.fingerprint != intent.targetFingerprint) {
      final sub = _adjudicateNoIntent(input);
      final mainKinds = sub.writes
          .where(
            (action) =>
                action.isCloudWrite ||
                action.kind == WriteActionKind.deleteLocal,
          )
          .map((action) => action.kind)
          .toSet();
      return finish(
        'A3(i)->${sub.cell}',
        <SyncAction>[
          ...sub.writes,
          _setIntentAction(
            input,
            'A3(i)',
            null,
            requiresSuccessOf: mainKinds,
          ),
        ],
        sub.displays,
        // 子裁决计数信号不得被包装层吞掉 (A7/A8 未知格)。
        countTombstoneAmbiguous: sub.countTombstoneAmbiguous,
      );
    }
    if (cloud != null) {
      // fp == target: 压制已成只删凭据 (iii), 未压制写墓碑+删凭据 (ii, 等戳重写拿新戳)。
      final suppressed = _provenSuppression(input);
      final cloudKind = suppressed
          ? WriteActionKind.deleteCredentialOnly
          : WriteActionKind.writeTombstoneAndDeleteCredential;
      final cell = suppressed ? 'A3(iii)' : 'A3(ii)';
      final requires = <WriteActionKind>{
        cloudKind,
        if (input.local != null) WriteActionKind.deleteLocal,
      };
      return finish(
        cell,
        <SyncAction>[
          SyncAction(
            kind: cloudKind,
            identity: input.identity,
            cell: cell,
            fallback: _retainFallback('N4:deleteCloud-A3'),
          ),
          if (input.local != null)
            _deleteLocalAction(
              input,
              cell,
              _retainFallback('N4:deleteLocal-A3'),
              requiresSuccessOf: <WriteActionKind>{cloudKind},
            ),
          _setIntentAction(input, cell, null, requiresSuccessOf: requires),
        ],
        const <DisplayAction>[],
      );
    }
    // cloud 空: 墓碑在场已达成不重写 (iv); 无墓碑只写墓碑传播 (v)。
    // v1.4: A3 (iv)/(v) 分流按现戳, 水位不改分流。
    if (input.tombstonePair.tombStamp != null) {
      return finish(
        'A3(iv)',
        <SyncAction>[
          if (input.local != null)
            _deleteLocalAction(
              input,
              'A3(iv)',
              _retainFallback('N4:deleteLocal-A3'),
            ),
          _setIntentAction(
            input,
            'A3(iv)',
            null,
            requiresSuccessOf: input.local != null
                ? const <WriteActionKind>{WriteActionKind.deleteLocal}
                : const <WriteActionKind>{},
          ),
        ],
        const <DisplayAction>[],
      );
    }
    final requires = <WriteActionKind>{
      WriteActionKind.writeTombstoneOnly,
      if (input.local != null) WriteActionKind.deleteLocal,
    };
    return finish(
      'A3(v)',
      <SyncAction>[
        SyncAction(
          kind: WriteActionKind.writeTombstoneOnly,
          identity: input.identity,
          cell: 'A3(v)',
          fallback: _retainFallback('N4:writeTombstoneOnly-A3'),
        ),
        if (input.local != null)
          _deleteLocalAction(
            input,
            'A3(v)',
            _retainFallback('N4:deleteLocal-A3'),
            requiresSuccessOf: const <WriteActionKind>{
              WriteActionKind.writeTombstoneOnly,
            },
          ),
        _setIntentAction(input, 'A3(v)', null, requiresSuccessOf: requires),
      ],
      const <DisplayAction>[],
    );
  }

  // A5: intent=repush, explicit 空 (N1 核 + v1.4 eff 核 + C2 未知守卫)。
  if (intent != null && intent.kind == IntentKind.repush) {
    return _adjudicateRepush(input, intent, finish);
  }

  // A4-A10: 无意图无 explicit。
  final sub = _adjudicateNoIntent(input);
  return finish(
    sub.cell,
    sub.writes,
    sub.displays,
    // 子裁决计数信号不得被包装层吞掉 (A7/A8 未知格)。
    countTombstoneAmbiguous: sub.countTombstoneAmbiguous,
  );
}

/// A5 repush 核与分流。判定式 (C2): eff 已知时过期当且仅当 eff > observed;
/// eff 未知 (absent/migrationFence 未决) 走前置守卫零 Push 不 DeleteLocal,
/// 未知格不 DeleteLocal 为特定覆盖, 优先于 A5 cloud 空 DeleteLocal (wuse 次要项)。
AdjudicationResult _adjudicateRepush(
  AccountInput input,
  SyncIntent intent,
  AdjudicationResult Function(
    String,
    List<SyncAction>,
    List<DisplayAction>, {
    bool countTombstoneAmbiguous,
  }) finish,
) {
  final pair = input.tombstonePair;
  final eff = effTombStamp(pair);
  final observed = intent.observedTombStamp;
  final cloud = input.cloud;
  final local = input.local;

  // 真实过期证据: 现戳新于 observed (含 observed 空现戳非空), eff 未知亦成立。
  final tomb = pair.tombStamp;
  final realExpired =
      tomb != null && (observed == null || tomb > observed);
  // eff 未知 (pairKnown=false 或 migrationFence) 一律前置守卫, 无例外放行 (C2)。
  final effDecidable = pair.effKnown;

  if (!realExpired && !effDecidable) {
    // 未知守卫 (C2/格 9): 不判未过期、零 Push、不 DeleteLocal;
    // 清意图 + 降级 tombstoneAmbiguous + 计数 (执行器记计数)。
    // 格 9 A5 分支按 cloud 空/非空拆格 (wuse 次要项), 处置同为 fail-closed。
    final cell = cloud == null ? 'A5-unknown-cloudEmpty' : 'A5-unknown-cloudNonEmpty';
    return finish(
      cell,
      <SyncAction>[_setIntentAction(input, cell, null)],
      <DisplayAction>[
        if (local != null)
          _degraded(input, DegradedReason.tombstoneAmbiguous)
        else if (cloud != null)
          _cloudOnly(input, DegradedReason.tombstoneAmbiguous),
      ],
      countTombstoneAmbiguous: true,
    );
  }

  final expired = realExpired ||
      (eff != null && (observed == null || eff > observed));
  if (expired) {
    // 过期: SetIntent(null) 转 A4 裁决 (格 b/格 1), 零 Push (I13)。
    // 压制成立 (含 cloud 空 eff 非空) 判死 DeleteLocal; credStamp >= eff
    // 凭据胜则保留展示 + ClearTombstone, 本轮不 Push (C3(ii) 前提 eff>credStamp)。
    if (_provenSuppression(input) || cloud == null) {
      return finish(
        'A5-expired-A4',
        <SyncAction>[
          if (local != null)
            _deleteLocalAction(
              input,
              'A5-expired',
              _retainFallback('N4:deleteLocal-A5'),
            ),
          _setIntentAction(
            input,
            'A5-expired',
            null,
            requiresSuccessOf: local != null
                ? const <WriteActionKind>{WriteActionKind.deleteLocal}
                : const <WriteActionKind>{},
          ),
        ],
        const <DisplayAction>[],
      );
    }
    final clear = _maybeClear(input, 'A5-expired-retained');
    final equal = local != null && local.fingerprint == cloud.fingerprint;
    return finish(
      'A5-expired-retained',
      <SyncAction>[
        ...clear,
        if (equal)
          _setBaselineAction(input, 'A5-expired-retained', cloud.fingerprint),
        _setIntentAction(
          input,
          'A5-expired-retained',
          null,
          requiresSuccessOf: clear.isEmpty
              ? const <WriteActionKind>{}
              : const <WriteActionKind>{WriteActionKind.clearTombstone},
        ),
      ],
      <DisplayAction>[
        if (local != null)
          equal
              ? (cloud.usable
                  ? _normal(input)
                  : _degraded(input, cloud.unusableReason!))
              : _degraded(input, DegradedReason.cloudWins)
        else
          _cloudOnly(input, cloud.unusableReason),
      ],
    );
  }

  // 未过期。local 空: 意图无对象, 清除 (N1); 压制时不展示云端。
  if (local == null) {
    final suppressed = _provenSuppression(input);
    return finish(
      'A5-noLocal',
      <SyncAction>[_setIntentAction(input, 'A5-noLocal', null)],
      <DisplayAction>[
        if (cloud != null && !suppressed)
          _cloudOnly(input, cloud.unusableReason),
      ],
    );
  }

  // 墓碑压制且 cloud 非空 (observed 已见此 eff): 不 Push, 删本机后清意图 (N1)。
  if (cloud != null && _provenSuppression(input)) {
    return finish(
      'A5-suppressed',
      <SyncAction>[
        _deleteLocalAction(
          input,
          'A5-suppressed',
          _retainFallback('N4:deleteLocal-A5'),
        ),
        _setIntentAction(
          input,
          'A5-suppressed',
          null,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.deleteLocal,
          },
        ),
      ],
      const <DisplayAction>[],
    );
  }

  // cloud 空: Push 恢复 (墓碑清除延下一轮, N4-iv); 失败保留原意图逐字 (I14)。
  if (cloud == null) {
    return finish(
      'A5-cloudEmpty',
      <SyncAction>[
        _pushAction(
          input,
          'A5',
          PushSource.a5Intent,
          _retainFallback('N4:push-A5'),
        ),
        _setBaselineAction(
          input,
          'A5',
          local.fingerprint,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
        _setIntentAction(
          input,
          'A5',
          null,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
      ],
      <DisplayAction>[_normal(input)],
    );
  }

  // cloud 非空未压制: explicitSave 强制推 (格 d, 只压云值/基线不压 eff 核),
  // recovery 套 baselineRule 单点。
  if (intent.effectiveOrigin == RepushOrigin.explicitSave) {
    return finish(
      'A5-explicitSave',
      <SyncAction>[
        _pushAction(
          input,
          'A5',
          PushSource.a5Intent,
          _retainFallback('N4:push-A5'),
        ),
        _setBaselineAction(
          input,
          'A5',
          local.fingerprint,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
        _setIntentAction(
          input,
          'A5',
          null,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
      ],
      <DisplayAction>[_normal(input)],
    );
  }

  switch (baselineRule(local, cloud)) {
    case BaselineVerdict.equal:
      return finish(
        'A5-equal',
        <SyncAction>[
          ..._maybeClear(input, 'A5-equal'),
          _setBaselineAction(input, 'A5-equal', cloud.fingerprint),
          _setIntentAction(input, 'A5-equal', null),
        ],
        <DisplayAction>[
          cloud.usable
              ? _normal(input)
              : _degraded(input, cloud.unusableReason!),
        ],
      );
    case BaselineVerdict.localRotated:
      return finish(
        'A5-localRotated',
        <SyncAction>[
          _pushAction(
            input,
            'A5',
            PushSource.a5Intent,
            _retainFallback('N4:push-A5'),
          ),
          _setBaselineAction(
            input,
            'A5',
            local.fingerprint,
            requiresSuccessOf: const <WriteActionKind>{
              WriteActionKind.pushCredential,
            },
          ),
          _setIntentAction(
            input,
            'A5',
            null,
            requiresSuccessOf: const <WriteActionKind>{
              WriteActionKind.pushCredential,
            },
          ),
        ],
        <DisplayAction>[_normal(input)],
      );
    case BaselineVerdict.cloudWins:
      return finish(
        'A5-cloudWins',
        <SyncAction>[
          ..._maybeClear(input, 'A5-cloudWins'),
          _setIntentAction(input, 'A5-cloudWins', null),
        ],
        <DisplayAction>[_degraded(input, DegradedReason.cloudWins)],
      );
  }
}

/// A4-A10 无意图裁决 (delete 过期转入亦走此, S1 含 A4)。
AdjudicationResult _adjudicateNoIntent(AccountInput input) {
  final local = input.local;
  final cloud = input.cloud;
  final pair = input.tombstonePair;
  final eff = effTombStamp(pair);

  // A4: 已证实压制 (eff 输入单点, v1.4; 未知只认真实压制)。
  // DeleteLocal (若有) + 不展示云端, 墓碑/水位保留。格 11/12 压制分支前提 eff>credStamp。
  if (_provenSuppression(input)) {
    return _result(
      'A4',
      <SyncAction>[
        if (local != null)
          _deleteLocalAction(
            input,
            'A4',
            _retryFallback('N4:deleteLocal-A4'),
          ),
      ],
      const <DisplayAction>[],
    );
  }

  // A6/A7: local 与 cloud 均非空。
  if (local != null && cloud != null) {
    if (local.fingerprint == cloud.fingerprint) {
      // A6: 指纹相等 SetBaseline + 保留格 ClearTombstone (N5)。
      final ambiguous = !pair.effKnown &&
          eff != null &&
          cloud.serverStamp < eff &&
          !_shouldClearTombstone(input);
      return _result(
        'A6',
        <SyncAction>[
          ..._maybeClear(input, 'A6'),
          _setBaselineAction(input, 'A6', cloud.fingerprint),
        ],
        <DisplayAction>[
          if (ambiguous)
            _degraded(input, DegradedReason.tombstoneAmbiguous)
          else if (cloud.usable)
            _normal(input)
          else
            _degraded(input, cloud.unusableReason!),
        ],
      );
    }
    // A7: 基线规则单点。
    if (baselineRule(local, cloud) == BaselineVerdict.localRotated) {
      if (!pair.effKnown) {
        // 未知格 fail-closed: 零 Push、不 DeleteLocal、降级计数 (C2 同族)。
        return _result(
          'A7-unknown',
          const <SyncAction>[],
          <DisplayAction>[
            _degraded(input, DegradedReason.tombstoneAmbiguous),
          ],
          countTombstoneAmbiguous: true,
        );
      }
      return _result(
        'A7-localRotated',
        <SyncAction>[
          _pushAction(
            input,
            'A7',
            PushSource.a7a8Recovery,
            _registerFallback(
              _repushDraft(input.identity, RepushOrigin.recovery, eff),
              'N4:push-A7A8',
            ),
          ),
          _setBaselineAction(
            input,
            'A7',
            local.fingerprint,
            requiresSuccessOf: const <WriteActionKind>{
              WriteActionKind.pushCredential,
            },
          ),
        ],
        <DisplayAction>[_normal(input)],
      );
    }
    return _result(
      'A7-cloudWins',
      _maybeClear(input, 'A7-cloudWins'),
      <DisplayAction>[_degraded(input, DegradedReason.cloudWins)],
    );
  }

  // A8: local 非空、cloud 空、无已证实压制。未知格零 Push 降级不判死 (格 9)。
  if (local != null && cloud == null) {
    if (!pair.effKnown) {
      return _result(
        'A8-unknown',
        const <SyncAction>[],
        <DisplayAction>[
          _degraded(input, DegradedReason.tombstoneAmbiguous),
        ],
        countTombstoneAmbiguous: true,
      );
    }
    return _result(
      'A8',
      <SyncAction>[
        _pushAction(
          input,
          'A8',
          PushSource.a7a8Recovery,
          _registerFallback(
            _repushDraft(input.identity, RepushOrigin.recovery, eff),
            'N4:push-A7A8',
          ),
        ),
        _setBaselineAction(
          input,
          'A8',
          local.fingerprint,
          requiresSuccessOf: const <WriteActionKind>{
            WriteActionKind.pushCredential,
          },
        ),
      ],
      <DisplayAction>[_normal(input)],
    );
  }

  // A9: local 空、cloud 非空、无压制。云端恢复展示, 不写本机密钥。
  if (local == null && cloud != null) {
    final ambiguous = !pair.effKnown &&
        eff != null &&
        cloud.serverStamp < eff &&
        !_shouldClearTombstone(input);
    return _result(
      'A9',
      _maybeClear(input, 'A9'),
      <DisplayAction>[
        _cloudOnly(
          input,
          ambiguous
              ? DegradedReason.tombstoneAmbiguous
              : cloud.unusableReason,
        ),
      ],
    );
  }

  // A10: 全空/仅墓碑 (已证实压制已在 A4 处理; 未知 fence 全空无展示无写)。
  return _result('A10', const <SyncAction>[], const <DisplayAction>[]);
}

/// §2 去重孤儿清理动作 (对齐层产生, 进同一动作清单统一结算):
/// 只删云凭据不写墓碑, 失败保留清单重试不登记意图 (N4 孤儿行)。
SyncAction orphanCleanupAction(IdentityFields identity) => SyncAction(
      kind: WriteActionKind.deleteCredentialOnly,
      identity: identity,
      cell: 'orphan-cleanup',
      fallback: const FallbackDeclaration(
        kind: FallbackKind.retainOrphanForRetry,
        code: 'N4:deleteCredentialOnly-orphan',
      ),
    );

/// §3.4 ClearTombstone 成功后凭据已消失的补墓碑动作:
/// 只写墓碑, 失败登记 delete target=null 作重试载体 (N4/S3-1 统一口径)。
SyncAction writeTombstoneOnlyAfterClearAction(IdentityFields identity) =>
    SyncAction(
      kind: WriteActionKind.writeTombstoneOnly,
      identity: identity,
      cell: 'clear-aftermath',
      fallback: _registerFallback(
        _deleteDraft(identity, null),
        'N4:writeTombstoneOnly-afterClear',
      ),
    );

// ---------------------------------------------------------------------------
// 执行前重查否决谓词 (N2 本机 i/ii/iii + M1 云端 iv/v/vi/vii, 纯比较)
// ---------------------------------------------------------------------------

enum VetoReason {
  /// (i) 本机条目存在性或指纹变化。
  localExistenceOrFingerprintChanged,

  /// (ii) 该身份原始 qid 集变化 (期望外新增/消失)。
  rawQidSetChanged,

  /// (iii) 本机条目身份字段变化。
  identityFieldsChanged,

  /// (iv) 云凭据存在性变化。
  cloudExistenceChanged,

  /// (v) 云凭据指纹变化。
  cloudFingerprintChanged,

  /// (vi) 云详情重读失败/分量缺失 (含 cloudOk 翻转、撕裂对读)。
  cloudRereadFailed,

  /// (vii) 墓碑对逐分量变化 (tombStamp/clearedStamp/clearedKind/pairKnown)。
  tombstonePairChanged,
}

/// 执行前本机重读快照 (只读本机条目与队列, N2)。
class LocalRecheck {
  const LocalRecheck({this.local, this.rawIntentQids = const <int>{}});

  final LocalEntry? local;
  final Set<int> rawIntentQids;
}

/// 执行前云详情重读三元组 (凭据存在性+fp+墓碑对, M1-1/v1.4 一次读返回)。
/// readOk=false 或 tombstonePair 为空按 (vi) 否决, 不得只比读到的分量。
class CloudRecheck {
  const CloudRecheck({
    required this.readOk,
    this.cloud,
    this.tombstonePair,
  });

  const CloudRecheck.failed()
      : readOk = false,
        cloud = null,
        tombstonePair = null;

  final bool readOk;
  final CloudEntry? cloud;
  final TombstonePair? tombstonePair;
}

class VetoResult {
  const VetoResult(this.reasons);

  final Set<VetoReason> reasons;

  bool get vetoed => reasons.isNotEmpty;
  bool get allowed => reasons.isEmpty;
}

bool _setEquals(Set<int> a, Set<int> b) =>
    a.length == b.length && a.containsAll(b);

/// 本机三谓词 (N2): expectedRawIntentQids 为含本轮执行器自身 SetIntent
/// 变化的期望集, 缺省用快照 rawIntentQids; 他身份 qid 变化不入此集不阻塞。
Set<VetoReason> localVetoReasons(
  AccountInput snapshot,
  LocalRecheck reread, {
  Set<int>? expectedRawIntentQids,
}) {
  final reasons = <VetoReason>{};
  final before = snapshot.local;
  final after = reread.local;
  if ((before == null) != (after == null) ||
      (before != null &&
          after != null &&
          before.fingerprint != after.fingerprint)) {
    reasons.add(VetoReason.localExistenceOrFingerprintChanged);
  }
  if (!_setEquals(
    reread.rawIntentQids,
    expectedRawIntentQids ?? snapshot.rawIntentQids,
  )) {
    reasons.add(VetoReason.rawQidSetChanged);
  }
  if (before != null && after != null && before.identity != after.identity) {
    reasons.add(VetoReason.identityFieldsChanged);
  }
  if (before == null && after != null && after.identity != snapshot.identity) {
    reasons.add(VetoReason.identityFieldsChanged);
  }
  return reasons;
}

/// Push 云端四谓词 (M1-1 + v1.4 (vii) 墓碑对逐分量)。
Set<VetoReason> cloudPushVetoReasons(
  AccountInput snapshot,
  CloudRecheck reread,
) {
  if (!reread.readOk || reread.tombstonePair == null) {
    return <VetoReason>{VetoReason.cloudRereadFailed};
  }
  final reasons = <VetoReason>{};
  final before = snapshot.cloud;
  final after = reread.cloud;
  if ((before == null) != (after == null)) {
    reasons.add(VetoReason.cloudExistenceChanged);
  } else if (before != null &&
      after != null &&
      before.fingerprint != after.fingerprint) {
    reasons.add(VetoReason.cloudFingerprintChanged);
  }
  if (reread.tombstonePair != snapshot.tombstonePair) {
    reasons.add(VetoReason.tombstonePairChanged);
  }
  return reasons;
}

/// Push 执行门 (I16): 本机三谓词与云端四谓词任一否决即放弃本轮 Push。
VetoResult pushVeto(
  AccountInput snapshot,
  LocalRecheck localReread,
  CloudRecheck cloudReread, {
  Set<int>? expectedRawIntentQids,
}) =>
    VetoResult(<VetoReason>{
      ...localVetoReasons(
        snapshot,
        localReread,
        expectedRawIntentQids: expectedRawIntentQids,
      ),
      ...cloudPushVetoReasons(snapshot, cloudReread),
    });

/// 破坏性本机/云删动作重查 (N2 适用动作): 只读本机三谓词。
VetoResult destructiveVeto(
  AccountInput snapshot,
  LocalRecheck localReread, {
  Set<int>? expectedRawIntentQids,
}) =>
    VetoResult(
      localVetoReasons(
        snapshot,
        localReread,
        expectedRawIntentQids: expectedRawIntentQids,
      ),
    );

/// ClearTombstone 执行前重查 (C2 + v1.4): 本机三谓词 + 墓碑对整对比较;
/// 重读失败 (vi) 放弃清除重跑, 不只比现戳。
VetoResult clearTombstoneVeto(
  AccountInput snapshot,
  LocalRecheck localReread,
  CloudRecheck cloudReread, {
  Set<int>? expectedRawIntentQids,
}) {
  final reasons = localVetoReasons(
    snapshot,
    localReread,
    expectedRawIntentQids: expectedRawIntentQids,
  );
  if (!cloudReread.readOk || cloudReread.tombstonePair == null) {
    reasons.add(VetoReason.cloudRereadFailed);
  } else if (cloudReread.tombstonePair != snapshot.tombstonePair) {
    reasons.add(VetoReason.tombstonePairChanged);
  }
  return VetoResult(reasons);
}

enum PushVetoDispositionKind {
  notVetoed,

  /// A2 否决: 登记 repush explicitSave (observed=快照 eff) 后重跑 (M1)。
  registerExplicitSaveAndRerun,

  /// A5 否决: 原意图逐字保留重跑 (I14)。
  retainIntentVerbatimAndRerun,

  /// A7/A8 否决: 不登记意图直接重跑 (否决未发生云写)。
  noIntentRerun,

  /// A2 (iii) 身份变化: 旧/新身份均不登记, 降级 identityChanged 重跑 (M1-3(b))。
  noRegisterIdentityChangedRerun,
}

class PushVetoDisposition {
  const PushVetoDisposition({
    required this.kind,
    this.draft,
    this.displayReason,
  });

  final PushVetoDispositionKind kind;

  /// registerExplicitSaveAndRerun 时的登记草案 (仍受 M1-3(a) 复核)。
  final IntentDraft? draft;
  final DegradedReason? displayReason;

  bool get rerun => kind != PushVetoDispositionKind.notVetoed;
}

/// Push 否决处置分格纯函数 (M1 表 + M1-3(b) 例外)。
/// 否决时不执行 SetBaseline、不执行 SetIntent(null), 基线不动 (执行器职责)。
PushVetoDisposition pushVetoDisposition(
  PushSource source,
  AccountInput snapshot,
  VetoResult veto,
) {
  if (veto.allowed) {
    return const PushVetoDisposition(
      kind: PushVetoDispositionKind.notVetoed,
    );
  }
  switch (source) {
    case PushSource.a2ExplicitSave:
      if (veto.reasons.contains(VetoReason.identityFieldsChanged)) {
        return const PushVetoDisposition(
          kind: PushVetoDispositionKind.noRegisterIdentityChangedRerun,
          displayReason: DegradedReason.identityChanged,
        );
      }
      return PushVetoDisposition(
        kind: PushVetoDispositionKind.registerExplicitSaveAndRerun,
        draft: _repushDraft(
          snapshot.identity,
          RepushOrigin.explicitSave,
          snapshot.tombstonePair.effKnown
              ? effTombStamp(snapshot.tombstonePair)
              : null,
        ),
      );
    case PushSource.a5Intent:
      return const PushVetoDisposition(
        kind: PushVetoDispositionKind.retainIntentVerbatimAndRerun,
      );
    case PushSource.a7a8Recovery:
      return const PushVetoDisposition(
        kind: PushVetoDispositionKind.noIntentRerun,
      );
  }
}

/// 新意图登记前复核纯谓词 (M1-3(a) 断开胜): 锁内当前 raw qid 集出现
/// 期望外新增原始意图时不登记本轮意图、不分配 qid, 新增意图原样保留。
/// 适用于一切新登记点 (A2 否决/真失败、A7/A8 recovery、S3-1 载体等);
/// 保留原意图逐字的 A5/A3 失败行不新登记, 不在此列。
bool canRegisterNewIntent({
  required Set<int> expectedRawIntentQids,
  required Set<int> currentRawIntentQids,
}) =>
    currentRawIntentQids.difference(expectedRawIntentQids).isEmpty;

enum ClearAftermathKind {
  /// 凭据仍在: 无后续动作。
  none,

  /// 凭据已消失: 补 WriteTombstoneOnly (v1 §3.4)。
  writeTombstoneOnly,

  /// 重读失败: 登记 delete target=null 重试载体替代计划 SetIntent(null) (S3-1)。
  registerDeleteCarrier,
}

class ClearAftermath {
  const ClearAftermath({required this.kind, this.draft});

  final ClearAftermathKind kind;
  final IntentDraft? draft;
}

/// ClearTombstone 成功后重读处置纯函数 (S3-1 定版, 取代 v1.2 S3 不登记句)。
/// 登记载体仍受 canRegisterNewIntent 复核; 复核不过不覆盖新意图 (M1-3(a))。
ClearAftermath clearTombstoneAftermath(
  IdentityFields identity, {
  required bool rereadOk,
  required bool cloudExists,
}) {
  if (!rereadOk) {
    return ClearAftermath(
      kind: ClearAftermathKind.registerDeleteCarrier,
      draft: _deleteDraft(identity, null),
    );
  }
  if (!cloudExists) {
    return const ClearAftermath(kind: ClearAftermathKind.writeTombstoneOnly);
  }
  return const ClearAftermath(kind: ClearAftermathKind.none);
}
