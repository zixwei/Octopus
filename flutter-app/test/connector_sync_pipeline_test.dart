// Octopus #342 硬化: 生成式矩阵测试 (flutter_test 风格)。
// 期望由不变量 I3/I4/I5/I6/I8/I9/I13/I16 与设计格语义推出, 不逐格抄裁决表。
// 管线模块: flutter-app/lib/core/connector_sync_pipeline.dart。
import 'package:flutter_test/flutter_test.dart';

import 'package:octopus/core/connector_sync_pipeline.dart';

const IdentityFields id = IdentityFields(stableId: 'stable-1', channel: 'ch-1');
const IdentityFields otherId =
    IdentityFields(stableId: 'stable-2', channel: 'ch-1');

LocalEntry mkLocal({
  String fp = 'fp-local',
  String? baseline = 'fp-base',
  IdentityFields identity = id,
}) =>
    LocalEntry(identity: identity, fingerprint: fp, cloudFingerprint: baseline);

CloudEntry mkCloud({
  String fp = 'fp-cloud',
  int stamp = 10,
  bool expired = false,
  bool hasGrant = true,
  bool badShape = false,
}) =>
    CloudEntry(
      identity: id,
      fingerprint: fp,
      serverStamp: stamp,
      expired: expired,
      hasGrant: hasGrant,
      badShape: badShape,
    );

AccountInput mk({
  LocalEntry? local,
  CloudEntry? cloud,
  TombstonePair pair = const TombstonePair.knownEmpty(),
  List<SyncIntent> intents = const <SyncIntent>[],
  ExplicitAction? explicit,
  bool cloudOk = true,
}) =>
    AccountInput(
      identity: id,
      local: local,
      cloud: cloud,
      tombstonePair: pair,
      rawIntents: intents,
      explicit: explicit,
      cloudOk: cloudOk,
    );

SyncIntent deleteIntent({String? target = 'fp-cloud', int qid = 1}) =>
    SyncIntent(
      kind: IntentKind.delete,
      qid: qid,
      identity: id,
      targetFingerprint: target,
    );

SyncIntent repushIntent({
  RepushOrigin origin = RepushOrigin.recovery,
  int? observed,
  int qid = 1,
}) =>
    SyncIntent(
      kind: IntentKind.repush,
      qid: qid,
      identity: id,
      observedTombStamp: observed,
      origin: origin,
    );

TombstonePair tombPair(int tomb) => TombstonePair(tombStamp: tomb);

TombstonePair waterPair(int cleared) => TombstonePair(
      clearedStamp: cleared,
      clearedKind: ClearedKind.real,
    );

bool has(AdjudicationResult r, WriteActionKind kind) => r.hasKind(kind);

bool hasDisplay(
  AdjudicationResult r,
  DisplayKind kind, [
  DegradedReason? reason,
]) =>
    r.displays.any(
      (d) => d.kind == kind && (reason == null || d.reason == reason),
    );

int rankOf(WriteActionKind kind) {
  // N4 顺序: 云写 -> DeleteLocal -> SetBaseline -> SetIntent。
  if (kind == WriteActionKind.deleteLocal) return 1;
  if (kind == WriteActionKind.setBaseline) return 2;
  if (kind == WriteActionKind.setIntent) return 3;
  return 0;
}

void expectOrdered(AdjudicationResult r) {
  for (var i = 1; i < r.writes.length; i++) {
    expect(
      rankOf(r.writes[i].kind) >= rankOf(r.writes[i - 1].kind),
      isTrue,
      reason: 'N4 order violated in ${r.cell}: ${r.writes}',
    );
  }
}

void main() {
  group('单点函数: baselineRule / tombstoneSuppresses / effTombStamp', () {
    test('baselineRule 三判, baseline 空永不猜 (v1 1.4)', () {
      expect(
        baselineRule(mkLocal(fp: 'x'), mkCloud(fp: 'x')),
        BaselineVerdict.equal,
      );
      expect(
        baselineRule(
          mkLocal(fp: 'new', baseline: 'old'),
          mkCloud(fp: 'old'),
        ),
        BaselineVerdict.localRotated,
      );
      expect(
        baselineRule(
          mkLocal(fp: 'new', baseline: 'old'),
          mkCloud(fp: 'other'),
        ),
        BaselineVerdict.cloudWins,
      );
      expect(
        baselineRule(mkLocal(fp: 'new', baseline: null), mkCloud(fp: 'old')),
        BaselineVerdict.cloudWins,
      );
    });

    test('等戳凭据胜, 严格大于才压制 (I8)', () {
      expect(tombstoneSuppresses(10, mkCloud(stamp: 10)), isFalse);
      expect(tombstoneSuppresses(11, mkCloud(stamp: 10)), isTrue);
      expect(tombstoneSuppresses(10, null), isTrue);
      expect(tombstoneSuppresses(null, null), isFalse);
    });

    test('eff = max(tomb, cleared), pairKnown/fence 未决 (v1.4+架构补充)', () {
      expect(effTombStamp(const TombstonePair.knownEmpty()), isNull);
      expect(const TombstonePair.knownEmpty().effKnown, isTrue);
      expect(
        effTombStamp(
          const TombstonePair(
            tombStamp: 5,
            clearedStamp: 9,
            clearedKind: ClearedKind.real,
          ),
        ),
        9,
      );
      expect(const TombstonePair.absent().pairKnown, isFalse);
      expect(const TombstonePair.absent().effKnown, isFalse);
      expect(const TombstonePair.migrationFence(99).pairKnown, isTrue);
      expect(const TombstonePair.migrationFence(99).effKnown, isFalse);
    });

    test('normalizeIntents: explicit 取代 / qid 最大 / 同 qid 全丢 (N7/I7)', () {
      final raw = <SyncIntent>[
        deleteIntent(qid: 1),
        repushIntent(qid: 3),
        deleteIntent(qid: 2),
      ];
      expect(normalizeIntents(raw, null)?.qid, 3);
      expect(normalizeIntents(raw, ExplicitAction.save), isNull);
      expect(normalizeIntents(raw, ExplicitAction.disconnect), isNull);
      final dup = normalizeIntentsDetailed(
        <SyncIntent>[
          deleteIntent(qid: 2),
          repushIntent(qid: 2),
          repushIntent(qid: 1),
        ],
        null,
      );
      expect(dup.intent?.qid, 1);
      expect(dup.duplicateQidConflict, isTrue);
      expect(dup.droppedCount, 2);
      expect(
        normalizeIntents(
          <SyncIntent>[deleteIntent(qid: 2), repushIntent(qid: 2)],
          null,
        ),
        isNull,
      );
    });
  });

  group('A0/A1/A2', () {
    test('A0 无 explicit: 零写零判死, 意图保留, 降级 pendingSync (N6/I9)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(),
          intents: <SyncIntent>[repushIntent()],
          cloudOk: false,
        ),
      );
      expect(r.writes, isEmpty);
      expect(hasDisplay(r, DisplayKind.keepLocalDegraded,
          DegradedReason.pendingSync), isTrue);
    });

    test('A0 离线断开: DeleteLocal + delete 意图 target=基线 (N6/S2)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          explicit: ExplicitAction.disconnect,
          cloudOk: false,
        ),
      );
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expect(r.hasCloudWrite, isFalse);
      final setIntent = r.firstOfKind(WriteActionKind.setIntent)!;
      expect(setIntent.intentDraft?.kind, IntentKind.delete);
      expect(setIntent.intentDraft?.targetFingerprint, 'fp-base');
      final deleteLocal = r.firstOfKind(WriteActionKind.deleteLocal)!;
      expect(deleteLocal.unconditional, isTrue);
      expect(deleteLocal.fallback.kind, FallbackKind.registerDraft);
      expectOrdered(r);
    });

    test('A0 离线断开 local 空: 只登记 target=null (R-OFFLINE)', () {
      final r = adjudicate(
        mk(explicit: ExplicitAction.disconnect, cloudOk: false),
      );
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
      expect(
        r.firstOfKind(WriteActionKind.setIntent)?.intentDraft
            ?.targetFingerprint,
        isNull,
      );
    });

    test('A0 离线保存: 登记 explicitSave observed=null, 基线不动 (G2)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          explicit: ExplicitAction.save,
          cloudOk: false,
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.setBaseline), isFalse);
      final draft =
          r.firstOfKind(WriteActionKind.setIntent)?.intentDraft;
      expect(draft?.origin, RepushOrigin.explicitSave);
      expect(draft?.observedTombStamp, isNull);
    });

    test('A1 在线断开: 云写+无条件 DeleteLocal+成功清意图, 失败登记 delete', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(fp: 'fp-cloud'),
          intents: <SyncIntent>[repushIntent(qid: 7)],
          explicit: ExplicitAction.disconnect,
        ),
      );
      expect(
        has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
        isTrue,
      );
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      final setIntent = r.firstOfKind(WriteActionKind.setIntent)!;
      expect(setIntent.isSetIntentClear, isTrue);
      expect(
        setIntent.requiresSuccessOf,
        containsAll(<WriteActionKind>[
          WriteActionKind.writeTombstoneAndDeleteCredential,
          WriteActionKind.deleteLocal,
        ]),
      );
      final cloudWrite = r.firstOfKind(
        WriteActionKind.writeTombstoneAndDeleteCredential,
      )!;
      expect(cloudWrite.fallback.draft?.targetFingerprint, 'fp-cloud');
      expect(r.normalizedIntent, isNull); // explicit 取代旧 repush (N7)
      expectOrdered(r);
    });

    test('A2 显式保存: Push 压墓碑, 不含同轮 Clear, fallback observed=eff', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 10),
          pair: tombPair(20),
          explicit: ExplicitAction.save,
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isTrue);
      expect(has(r, WriteActionKind.clearTombstone), isFalse); // N4-iv 延轮
      final push = r.firstOfKind(WriteActionKind.pushCredential)!;
      expect(push.pushSource, PushSource.a2ExplicitSave);
      expect(push.fallback.draft?.origin, RepushOrigin.explicitSave);
      expect(push.fallback.draft?.observedTombStamp, 20);
      expect(
        r.firstOfKind(WriteActionKind.setBaseline)?.requiresSuccessOf,
        contains(WriteActionKind.pushCredential),
      );
      expect(
        r.firstOfKind(WriteActionKind.setIntent)?.requiresSuccessOf,
        contains(WriteActionKind.pushCredential),
      );
      expectOrdered(r);
    });

    test('A2 local 空防御格零写 (G4 不可达)', () {
      final r = adjudicate(mk(cloud: mkCloud(), explicit: ExplicitAction.save));
      expect(r.writes, isEmpty);
    });

    test('架构补充: A2 未知格 Push 照常, observed=null, 计数信号', () {
      for (final pair in <TombstonePair>[
        const TombstonePair.absent(),
        const TombstonePair.migrationFence(99),
      ]) {
        final r = adjudicate(
          mk(
            local: mkLocal(),
            cloud: mkCloud(),
            pair: pair,
            explicit: ExplicitAction.save,
          ),
        );
        expect(has(r, WriteActionKind.pushCredential), isTrue, reason: '$pair');
        expect(has(r, WriteActionKind.deleteLocal), isFalse);
        final push = r.firstOfKind(WriteActionKind.pushCredential)!;
        expect(push.fallback.draft?.observedTombStamp, isNull);
        expect(push.fallback.draft?.origin, RepushOrigin.explicitSave);
        expect(r.countTombstoneAmbiguous, isTrue);
      }
    });
  });

  group('A3 delete 五格 (N1) 与格 a 过期', () {
    test('格 a/(i): cloud fp != target 过期转无意图, 零云删 (I13)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new'),
          cloud: mkCloud(fp: 'fp-new'),
          intents: <SyncIntent>[deleteIntent(target: 'fp-old')],
        ),
      );
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isFalse);
      expect(has(r, WriteActionKind.deleteCredentialOnly), isFalse);
      expect(has(r, WriteActionKind.writeTombstoneOnly), isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
      expect(r.firstOfKind(WriteActionKind.setIntent)?.isSetIntentClear,
          isTrue);
      expect(has(r, WriteActionKind.setBaseline), isTrue); // A6 相等
    });

    test('S1: delete 过期 x 墓碑压制首轮进 A4 判死, 不跳格', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(fp: 'fp-new', stamp: 10),
          pair: tombPair(20),
          intents: <SyncIntent>[deleteIntent(target: 'fp-old')],
        ),
      );
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isFalse);
    });

    test('(ii) fp==target 未压制: 写墓碑删凭据 -> DeleteLocal -> 清意图', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 10),
          pair: tombPair(10), // 等戳凭据胜, 重写拿严格更新戳
          intents: <SyncIntent>[deleteIntent(target: 'fp-cloud')],
        ),
      );
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isTrue);
      expect(has(r, WriteActionKind.deleteCredentialOnly), isFalse);
      final deleteLocal = r.firstOfKind(WriteActionKind.deleteLocal)!;
      expect(
        deleteLocal.requiresSuccessOf,
        contains(WriteActionKind.writeTombstoneAndDeleteCredential),
      );
      expect(deleteLocal.fallback.kind, FallbackKind.retainIntentVerbatim);
      expectOrdered(r);
    });

    test('(iii) fp==target 已压制: 只删凭据不重写墓碑', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 10),
          pair: tombPair(20),
          intents: <SyncIntent>[deleteIntent(target: 'fp-cloud')],
        ),
      );
      expect(has(r, WriteActionKind.deleteCredentialOnly), isTrue);
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
    });

    test('(iv) cloud 空墓碑在场: 已达成不重写, DeleteLocal+清意图', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          pair: tombPair(20),
          intents: <SyncIntent>[deleteIntent()],
        ),
      );
      expect(r.hasCloudWrite, isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expect(r.firstOfKind(WriteActionKind.setIntent)?.isSetIntentClear,
          isTrue);
    });

    test('(v) cloud 空无墓碑: 只写墓碑传播 + DeleteLocal + 清意图', () {
      final r = adjudicate(
        mk(local: mkLocal(), intents: <SyncIntent>[deleteIntent()]),
      );
      expect(has(r, WriteActionKind.writeTombstoneOnly), isTrue);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expectOrdered(r);
    });

    test('遗留 delete target=null x cloud 非空: 过期不误杀 (R-LEGACY)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud'),
          intents: const <SyncIntent>[
            SyncIntent.legacyDelete(qid: 1, identity: id),
          ],
        ),
      );
      expect(r.hasCloudWrite, isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
    });
  });

  group('A5 repush 核 (N1 格 b/d + C2 未知守卫)', () {
    test('格 b: eff > observed 过期零 Push 判死 (I6/I13)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave, observed: 10),
          ],
          pair: waterPair(20),
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
      expect(has(r, WriteActionKind.setBaseline), isFalse);
    });

    test('格 d: explicitSave 未过期强制推, 不被 CloudWins 丢弃', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          cloud: mkCloud(fp: 'fp-other'),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave),
          ],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isTrue);
      final push = r.firstOfKind(WriteActionKind.pushCredential)!;
      expect(push.fallback.kind, FallbackKind.retainIntentVerbatim);
    });

    test('recovery 三判: Equal 清意图+基线 / Rotated Push / CloudWins 降级', () {
      final equal = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud'),
          intents: <SyncIntent>[repushIntent()],
        ),
      );
      expect(has(equal, WriteActionKind.pushCredential), isFalse);
      expect(has(equal, WriteActionKind.setBaseline), isTrue);
      expect(equal.firstOfKind(WriteActionKind.setIntent)?.isSetIntentClear,
          isTrue);

      final rotated = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud'),
          intents: <SyncIntent>[repushIntent()],
        ),
      );
      expect(has(rotated, WriteActionKind.pushCredential), isTrue);

      final cloudWins = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          cloud: mkCloud(fp: 'fp-other'),
          intents: <SyncIntent>[repushIntent()],
        ),
      );
      expect(has(cloudWins, WriteActionKind.pushCredential), isFalse);
      expect(has(cloudWins, WriteActionKind.setBaseline), isFalse);
      expect(
        hasDisplay(cloudWins, DisplayKind.keepLocalDegraded,
            DegradedReason.cloudWins),
        isTrue,
      );
    });

    test('A5 cloud 空未过期 Push 恢复; local 空清意图; 压制删本机', () {
      final push = adjudicate(
        mk(local: mkLocal(), intents: <SyncIntent>[repushIntent()]),
      );
      expect(has(push, WriteActionKind.pushCredential), isTrue);

      final noLocal = adjudicate(
        mk(cloud: mkCloud(), intents: <SyncIntent>[repushIntent()]),
      );
      expect(has(noLocal, WriteActionKind.pushCredential), isFalse);
      expect(noLocal.firstOfKind(WriteActionKind.setIntent)?.isSetIntentClear,
          isTrue);
      expect(hasDisplay(noLocal, DisplayKind.cloudOnly), isTrue);

      final suppressed = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(stamp: 10),
          pair: tombPair(20),
          intents: <SyncIntent>[repushIntent(observed: 20)],
        ),
      );
      expect(has(suppressed, WriteActionKind.pushCredential), isFalse);
      expect(has(suppressed, WriteActionKind.deleteLocal), isTrue);
      expect(
        suppressed.firstOfKind(WriteActionKind.setIntent)
            ?.requiresSuccessOf,
        contains(WriteActionKind.deleteLocal),
      );
    });

    test('C2/格9 拆格: 未知 x cloud 空/非空零 Push 不 DeleteLocal 清意图降级', () {
      for (final pair in <TombstonePair>[
        const TombstonePair.absent(),
        const TombstonePair.migrationFence(99),
      ]) {
        for (final cloud in <CloudEntry?>[null, mkCloud()]) {
          final r = adjudicate(
            mk(
              local: mkLocal(),
              cloud: cloud,
              pair: pair,
              intents: <SyncIntent>[repushIntent(observed: 10)],
            ),
          );
          expect(has(r, WriteActionKind.pushCredential), isFalse,
              reason: '${r.cell}');
          expect(has(r, WriteActionKind.deleteLocal), isFalse,
              reason: '${r.cell}');
          expect(has(r, WriteActionKind.setBaseline), isFalse);
          expect(r.countTombstoneAmbiguous, isTrue);
          expect(
            hasDisplay(r, DisplayKind.keepLocalDegraded,
                DegradedReason.tombstoneAmbiguous),
            isTrue,
          );
          expect(r.firstOfKind(WriteActionKind.setIntent)?.isSetIntentClear,
              isTrue);
          expect(r.cell, contains(cloud == null ? 'cloudEmpty' : 'cloudNonEmpty'));
        }
      }
    });

    test('过期但 credStamp >= eff 凭据胜: 保留+Clear, 本轮零 Push (C3ii)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          cloud: mkCloud(fp: 'fp-other', stamp: 30),
          pair: tombPair(20),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
      expect(has(r, WriteActionKind.clearTombstone), isTrue);
    });
  });

  group('A4/A6-A10 与 N5 保留格 ClearTombstone', () {
    test('A4 eff 压制判死; 等戳保留清墓碑 (I8/N5)', () {
      final dead = adjudicate(
        mk(local: mkLocal(), cloud: mkCloud(stamp: 10), pair: tombPair(20)),
      );
      expect(has(dead, WriteActionKind.deleteLocal), isTrue);
      expect(has(dead, WriteActionKind.clearTombstone), isFalse);
      expect(dead.displays, isEmpty);

      final equalStamp = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 10),
          pair: tombPair(10),
        ),
      );
      expect(has(equalStamp, WriteActionKind.deleteLocal), isFalse);
      expect(has(equalStamp, WriteActionKind.clearTombstone), isTrue);
      expect(has(equalStamp, WriteActionKind.setBaseline), isTrue);
      expect(hasDisplay(equalStamp, DisplayKind.normal), isTrue);
    });

    test('A6 不可用降级原因 expired/noGrant/badShape', () {
      for (final entry in <MapEntry<CloudEntry, DegradedReason>>[
        MapEntry(mkCloud(fp: 'fp-local', expired: true),
            DegradedReason.expired),
        MapEntry(mkCloud(fp: 'fp-local', hasGrant: false),
            DegradedReason.noGrant),
        MapEntry(mkCloud(fp: 'fp-local', badShape: true),
            DegradedReason.badShape),
      ]) {
        final r = adjudicate(mk(local: mkLocal(), cloud: entry.key));
        expect(
          hasDisplay(r, DisplayKind.keepLocalDegraded, entry.value),
          isTrue,
        );
        expect(has(r, WriteActionKind.pushCredential), isFalse);
      }
    });

    test('A7 Rotated Push fallback recovery observed=eff; CloudWins 不推不动基线', () {
      final rotated = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
          pair: tombPair(20),
        ),
      );
      expect(has(rotated, WriteActionKind.pushCredential), isTrue);
      final push = rotated.firstOfKind(WriteActionKind.pushCredential)!;
      expect(push.pushSource, PushSource.a7a8Recovery);
      expect(push.fallback.draft?.origin, RepushOrigin.recovery);
      expect(push.fallback.draft?.observedTombStamp, 20);
      expect(has(rotated, WriteActionKind.clearTombstone), isFalse);

      final cloudWins = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          cloud: mkCloud(fp: 'fp-other', stamp: 30),
          pair: tombPair(20),
        ),
      );
      expect(has(cloudWins, WriteActionKind.pushCredential), isFalse);
      expect(has(cloudWins, WriteActionKind.setBaseline), isFalse);
      expect(has(cloudWins, WriteActionKind.clearTombstone), isTrue);
    });

    test('A8 已知 eff=null 补推; 未知零 Push 降级不判死 (架构补充/格9)', () {
      final known = adjudicate(mk(local: mkLocal()));
      expect(has(known, WriteActionKind.pushCredential), isTrue);

      for (final pair in <TombstonePair>[
        const TombstonePair.absent(),
        const TombstonePair.migrationFence(99),
      ]) {
        final r = adjudicate(mk(local: mkLocal(), pair: pair));
        expect(has(r, WriteActionKind.pushCredential), isFalse);
        expect(has(r, WriteActionKind.deleteLocal), isFalse);
        expect(r.countTombstoneAmbiguous, isTrue);
        expect(
          hasDisplay(r, DisplayKind.keepLocalDegraded,
              DegradedReason.tombstoneAmbiguous),
          isTrue,
        );
      }

      // A7 未知格与 A3(i) 过期转入子裁决的计数信号同样
      // 不得被 adjudicate 包装层吞掉 (#342 返修锁)。
      final a7Unknown = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
          pair: const TombstonePair.absent(),
        ),
      );
      expect(has(a7Unknown, WriteActionKind.pushCredential), isFalse);
      expect(a7Unknown.countTombstoneAmbiguous, isTrue);
      final a3Unknown = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
          pair: const TombstonePair.absent(),
          intents: <SyncIntent>[deleteIntent(target: 'fp-other')],
        ),
      );
      expect(has(a3Unknown, WriteActionKind.pushCredential), isFalse);
      expect(a3Unknown.countTombstoneAmbiguous, isTrue);
    });

    test('A9 cloudOnly + Clear; A10 全空无动作', () {
      final cloudOnly = adjudicate(
        mk(cloud: mkCloud(stamp: 30), pair: tombPair(20)),
      );
      expect(hasDisplay(cloudOnly, DisplayKind.cloudOnly), isTrue);
      expect(has(cloudOnly, WriteActionKind.clearTombstone), isTrue);
      expect(has(cloudOnly, WriteActionKind.pushCredential), isFalse);
      expect(has(cloudOnly, WriteActionKind.setBaseline), isFalse);

      final empty = adjudicate(mk());
      expect(empty.writes, isEmpty);
      expect(empty.displays, isEmpty);
    });

    test('孤儿清理与补墓碑动作 fallback (N4)', () {
      final orphan = orphanCleanupAction(id);
      expect(orphan.kind, WriteActionKind.deleteCredentialOnly);
      expect(orphan.fallback.kind, FallbackKind.retainOrphanForRetry);
      final aftermath = writeTombstoneOnlyAfterClearAction(id);
      expect(aftermath.kind, WriteActionKind.writeTombstoneOnly);
      expect(aftermath.fallback.draft?.kind, IntentKind.delete);
      expect(aftermath.fallback.draft?.targetFingerprint, isNull);
    });
  });

  group('v1.4 矩阵格 1-12 + C3 三钉', () {
    test('格1 主格: 写 T2 再清 x observed=T1 x cloud 空零 Push 判死', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(20),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.setBaseline), isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
    });

    test('格2 良性消失: observed=T1 水位=T1 未过期 Push', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(10),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isTrue);
    });

    test('格3+C3(i): 保存介于写戳与清除之间 observed=T2 清后不误杀', () {
      // 保存时现戳 T2 在场: A2 fallback observed=T2。
      final save = adjudicate(
        mk(
          local: mkLocal(),
          pair: tombPair(20),
          explicit: ExplicitAction.save,
        ),
      );
      expect(
        save.firstOfKind(WriteActionKind.pushCredential)?.fallback.draft
            ?.observedTombStamp,
        20,
      );
      // 清除后 eff=T2 (水位), 意图 observed=T2 未过期强制推。
      final next = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(20),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave, observed: 20),
          ],
        ),
      );
      expect(has(next, WriteActionKind.pushCredential), isTrue);
      expect(has(next, WriteActionKind.deleteLocal), isFalse);
    });

    test('格4 A0 格: observed=null x 仅水位过期零 Push', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(20),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave),
          ],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
    });

    test('格5 (vii) 良性清除窗内否决, 次轮核放行', () {
      final snapshot = mk(
        local: mkLocal(),
        pair: tombPair(10),
        intents: <SyncIntent>[repushIntent(observed: 10)],
      );
      final veto = pushVeto(
        snapshot,
        LocalRecheck(local: mkLocal(), rawIntentQids: const <int>{1}),
        CloudRecheck(readOk: true, tombstonePair: waterPair(10)),
      );
      expect(veto.reasons, contains(VetoReason.tombstonePairChanged));
      expect(
        pushVetoDisposition(PushSource.a5Intent, snapshot, veto).kind,
        PushVetoDispositionKind.retainIntentVerbatimAndRerun,
      );
      final next = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(10),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(next, WriteActionKind.pushCredential), isTrue);
    });

    test('格6 (vii) 写后清窗内否决, 次轮 A5/A8 均零 Push', () {
      final snapshot = mk(local: mkLocal());
      final veto = pushVeto(
        snapshot,
        LocalRecheck(local: mkLocal()),
        CloudRecheck(readOk: true, tombstonePair: waterPair(20)),
      );
      expect(veto.vetoed, isTrue);
      expect(
        pushVetoDisposition(PushSource.a7a8Recovery, snapshot, veto).kind,
        PushVetoDispositionKind.noIntentRerun,
      );
      final a5 = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(20),
          intents: <SyncIntent>[repushIntent()],
        ),
      );
      expect(has(a5, WriteActionKind.pushCredential), isFalse);
      final a8 = adjudicate(mk(local: mkLocal(), pair: waterPair(20)));
      expect(has(a8, WriteActionKind.pushCredential), isFalse);
      expect(has(a8, WriteActionKind.deleteLocal), isTrue);
    });

    test('格7 戳变旧未过期; 兄弟格水位新证据过期', () {
      final old = adjudicate(
        mk(
          local: mkLocal(),
          pair: tombPair(5),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(old, WriteActionKind.pushCredential), isTrue);
      final water = adjudicate(
        mk(
          local: mkLocal(),
          pair: const TombstonePair(
            tombStamp: 5,
            clearedStamp: 20,
            clearedKind: ClearedKind.real,
          ),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(water, WriteActionKind.pushCredential), isFalse);
      expect(has(water, WriteActionKind.deleteLocal), isTrue);
    });

    test('格8 重读失败 (vi) 三来源分格处置, 零 Push 前提', () {
      final snapshot = mk(local: mkLocal(), pair: tombPair(10));
      final veto = pushVeto(
        snapshot,
        LocalRecheck(local: mkLocal()),
        const CloudRecheck.failed(),
      );
      expect(veto.reasons, contains(VetoReason.cloudRereadFailed));
      expect(
        pushVetoDisposition(PushSource.a2ExplicitSave, snapshot, veto)
            .draft
            ?.observedTombStamp,
        10,
      );
      expect(
        pushVetoDisposition(PushSource.a5Intent, snapshot, veto).kind,
        PushVetoDispositionKind.retainIntentVerbatimAndRerun,
      );
      expect(
        pushVetoDisposition(PushSource.a7a8Recovery, snapshot, veto).kind,
        PushVetoDispositionKind.noIntentRerun,
      );
    });

    test('格9 legacy 救回: A2 Push 后新快照已知 eff 保留格 fold 转 real 计划', () {
      // 未知格 A2 救回 Push (observed=null) 见 A2 未知格用例;
      // Push 成功后凭据戳胜 fence, 保留格输出 ClearTombstone fold (执行层转 real)。
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 100),
          pair: const TombstonePair.migrationFence(99),
        ),
      );
      expect(has(r, WriteActionKind.clearTombstone), isTrue);
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
      // fold 执行后 kind=real (服务端救回, vault 端到端测试钉):
      // 次轮 pair 已知 real, 本机轮换走 A7 正常 Push, 不重复 Clear。
      final rescued = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 100),
          pair: waterPair(99),
        ),
      );
      expect(has(rescued, WriteActionKind.pushCredential), isTrue);
      expect(
        rescued.firstOfKind(WriteActionKind.pushCredential)!.pushSource,
        PushSource.a7a8Recovery,
      );
      expect(has(rescued, WriteActionKind.clearTombstone), isFalse);
      expect(has(rescued, WriteActionKind.deleteLocal), isFalse);
      // Push 失败登记 observed=null 后次轮仍未知: 清意图降级不判死, 重新显式保存救回。
      final next = adjudicate(
        mk(
          local: mkLocal(),
          pair: const TombstonePair.migrationFence(99),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave),
          ],
        ),
      );
      expect(has(next, WriteActionKind.pushCredential), isFalse);
      expect(has(next, WriteActionKind.deleteLocal), isFalse);
      expect(next.countTombstoneAmbiguous, isTrue);
    });

    test('格10 fold 计划面: Clear fallback 重试 + 对变否决 (写层单调在管线外)', () {
      final snapshot = mk(
        local: mkLocal(fp: 'fp-cloud'),
        cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
        pair: tombPair(20),
      );
      final r = adjudicate(snapshot);
      final clear = r.firstOfKind(WriteActionKind.clearTombstone)!;
      expect(clear.fallback.kind, FallbackKind.retryNextRoundNoIntent);
      final veto = clearTombstoneVeto(
        snapshot,
        LocalRecheck(local: mkLocal(fp: 'fp-cloud')),
        CloudRecheck(
          readOk: true,
          cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
          tombstonePair: tombPair(25),
        ),
      );
      expect(veto.reasons, contains(VetoReason.tombstonePairChanged));
    });

    test('格11+C3(ii): 水位压制前提 eff>credStamp; 对照已知空 A8 Push', () {
      final dead = adjudicate(
        mk(local: mkLocal(), cloud: mkCloud(stamp: 10), pair: waterPair(20)),
      );
      expect(has(dead, WriteActionKind.deleteLocal), isTrue);
      expect(has(dead, WriteActionKind.pushCredential), isFalse);
      final alive = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 30),
          pair: waterPair(20),
        ),
      );
      expect(has(alive, WriteActionKind.deleteLocal), isFalse);
      final knownEmpty = adjudicate(mk(local: mkLocal()));
      expect(has(knownEmpty, WriteActionKind.pushCredential), isTrue);
    });

    test('格12 cloud 非空水位压制零 Push 不 Clear; cred>=eff 保留 Clear', () {
      final suppressed = adjudicate(
        mk(local: mkLocal(), cloud: mkCloud(stamp: 10), pair: waterPair(20)),
      );
      expect(has(suppressed, WriteActionKind.pushCredential), isFalse);
      expect(has(suppressed, WriteActionKind.clearTombstone), isFalse);
      final retained = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 20),
          pair: tombPair(20),
        ),
      );
      expect(has(retained, WriteActionKind.clearTombstone), isTrue);
      expect(has(retained, WriteActionKind.deleteLocal), isFalse);
    });

    test('C3(iii) A2 重跑重采重登记: 新快照 eff 决定 observed', () {
      final stale = adjudicate(
        mk(local: mkLocal(), pair: tombPair(10),
            explicit: ExplicitAction.save),
      );
      expect(
        stale.firstOfKind(WriteActionKind.pushCredential)?.fallback.draft
            ?.observedTombStamp,
        10,
      );
      // 重跑轮重采快照 eff=20 后重新裁决登记, 不沿用旧 observed。
      final rerun = adjudicate(
        mk(local: mkLocal(), pair: tombPair(20),
            explicit: ExplicitAction.save),
      );
      expect(
        rerun.firstOfKind(WriteActionKind.pushCredential)?.fallback.draft
            ?.observedTombStamp,
        20,
      );
    });
  });

  group('M1 执行前重查否决分格 (i-iii + iv/v/vi/vii)', () {
    AccountInput snapshot() => mk(
          local: mkLocal(),
          cloud: mkCloud(),
          pair: tombPair(10),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        );

    LocalRecheck sameLocal() =>
        LocalRecheck(local: mkLocal(), rawIntentQids: const <int>{1});

    CloudRecheck sameCloud() => CloudRecheck(
          readOk: true,
          cloud: mkCloud(),
          tombstonePair: tombPair(10),
        );

    test('一致放行; 每类变异逐一否决 (I16)', () {
      expect(pushVeto(snapshot(), sameLocal(), sameCloud()).allowed, isTrue);

      final mutations = <MapEntry<VetoReason, VetoResult>>[
        MapEntry(
          VetoReason.localExistenceOrFingerprintChanged,
          pushVeto(
            snapshot(),
            LocalRecheck(
              local: mkLocal(fp: 'fp-changed'),
              rawIntentQids: const <int>{1},
            ),
            sameCloud(),
          ),
        ),
        MapEntry(
          VetoReason.rawQidSetChanged,
          pushVeto(
            snapshot(),
            LocalRecheck(local: mkLocal(), rawIntentQids: const <int>{1, 9}),
            sameCloud(),
          ),
        ),
        MapEntry(
          VetoReason.identityFieldsChanged,
          pushVeto(
            snapshot(),
            LocalRecheck(
              local: mkLocal(identity: otherId),
              rawIntentQids: const <int>{1},
            ),
            sameCloud(),
          ),
        ),
        MapEntry(
          VetoReason.cloudExistenceChanged,
          pushVeto(
            snapshot(),
            sameLocal(),
            CloudRecheck(readOk: true, tombstonePair: tombPair(10)),
          ),
        ),
        MapEntry(
          VetoReason.cloudFingerprintChanged,
          pushVeto(
            snapshot(),
            sameLocal(),
            CloudRecheck(
              readOk: true,
              cloud: mkCloud(fp: 'fp-changed'),
              tombstonePair: tombPair(10),
            ),
          ),
        ),
        MapEntry(
          VetoReason.cloudRereadFailed,
          pushVeto(snapshot(), sameLocal(), const CloudRecheck.failed()),
        ),
        MapEntry(
          VetoReason.tombstonePairChanged,
          pushVeto(
            snapshot(),
            sameLocal(),
            CloudRecheck(
              readOk: true,
              cloud: mkCloud(),
              tombstonePair: const TombstonePair(
                tombStamp: 10,
                clearedStamp: 10,
                clearedKind: ClearedKind.real,
              ),
            ),
          ),
        ),
      ];
      for (final entry in mutations) {
        expect(entry.value.vetoed, isTrue, reason: '${entry.key}');
        expect(entry.value.reasons, contains(entry.key));
        // 任一否决: A5 保留 / A7A8 不登记 / A2 登记 explicitSave (iii 除外)。
        expect(
          pushVetoDisposition(PushSource.a5Intent, snapshot(), entry.value)
              .kind,
          PushVetoDispositionKind.retainIntentVerbatimAndRerun,
        );
        expect(
          pushVetoDisposition(
                  PushSource.a7a8Recovery, snapshot(), entry.value)
              .kind,
          PushVetoDispositionKind.noIntentRerun,
        );
      }
    });

    test('A2 (iii) 身份变化不登记 + identityChanged (M1-3b)', () {
      final veto = pushVeto(
        snapshot(),
        LocalRecheck(
          local: mkLocal(identity: otherId),
          rawIntentQids: const <int>{1},
        ),
        sameCloud(),
      );
      final disposition =
          pushVetoDisposition(PushSource.a2ExplicitSave, snapshot(), veto);
      expect(
        disposition.kind,
        PushVetoDispositionKind.noRegisterIdentityChangedRerun,
      );
      expect(disposition.draft, isNull);
      expect(disposition.displayReason, DegradedReason.identityChanged);
    });

    test('登记前复核断开胜: 期望外新增 qid 不登记 (M1-3a)', () {
      expect(
        canRegisterNewIntent(
          expectedRawIntentQids: const <int>{1},
          currentRawIntentQids: const <int>{1},
        ),
        isTrue,
      );
      expect(
        canRegisterNewIntent(
          expectedRawIntentQids: const <int>{1},
          currentRawIntentQids: const <int>{1, 9},
        ),
        isFalse,
      );
    });

    test('S3-1 Clear 后重读三态处置', () {
      expect(
        clearTombstoneAftermath(id, rereadOk: false, cloudExists: false).kind,
        ClearAftermathKind.registerDeleteCarrier,
      );
      expect(
        clearTombstoneAftermath(id, rereadOk: false, cloudExists: true)
            .draft
            ?.targetFingerprint,
        isNull,
      );
      expect(
        clearTombstoneAftermath(id, rereadOk: true, cloudExists: false).kind,
        ClearAftermathKind.writeTombstoneOnly,
      );
      expect(
        clearTombstoneAftermath(id, rereadOk: true, cloudExists: true).kind,
        ClearAftermathKind.none,
      );
    });
  });

  group('不变量生成式断言', () {
    test('I9: cloudOk=false 全组合零云写, DeleteLocal 仅显式断开, 不清意图', () {
      for (final explicit in <ExplicitAction?>[
        null,
        ExplicitAction.save,
        ExplicitAction.disconnect,
      ]) {
        for (final local in <LocalEntry?>[null, mkLocal()]) {
          for (final intents in <List<SyncIntent>>[
            const <SyncIntent>[],
            <SyncIntent>[deleteIntent()],
            <SyncIntent>[repushIntent()],
          ]) {
            for (final pair in <TombstonePair>[
              const TombstonePair.knownEmpty(),
              tombPair(20),
              const TombstonePair.migrationFence(99),
              const TombstonePair.absent(),
            ]) {
              final r = adjudicate(
                mk(
                  local: local,
                  cloud: mkCloud(),
                  pair: pair,
                  intents: intents,
                  explicit: explicit,
                  cloudOk: false,
                ),
              );
              expect(r.hasCloudWrite, isFalse, reason: r.cell);
              expect(has(r, WriteActionKind.setBaseline), isFalse);
              if (has(r, WriteActionKind.deleteLocal)) {
                expect(explicit, ExplicitAction.disconnect);
                expect(local, isNotNull);
              }
              for (final action in r.writes) {
                expect(action.isSetIntentClear, isFalse, reason: r.cell);
              }
              expectOrdered(r);
            }
          }
        }
      }
    });

    test('I3/I4: 无 explicit 无意图时基线只随 Push/相等, Push 只 Rotated/cloud 空', () {
      final pairs = <TombstonePair>[
        const TombstonePair.knownEmpty(),
        tombPair(5),
        tombPair(20),
        waterPair(20),
        const TombstonePair.migrationFence(99),
        const TombstonePair.absent(),
      ];
      for (final pair in pairs) {
        for (final local in <LocalEntry>[
          mkLocal(fp: 'fp-cloud'),
          mkLocal(fp: 'fp-new', baseline: 'fp-cloud'),
          mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          mkLocal(fp: 'fp-local', baseline: null),
        ]) {
          for (final cloud in <CloudEntry?>[
            null,
            mkCloud(fp: 'fp-cloud', stamp: 10),
            mkCloud(fp: 'fp-cloud', stamp: 30),
          ]) {
            final r = adjudicate(mk(local: local, cloud: cloud, pair: pair));
            if (has(r, WriteActionKind.setBaseline)) {
              final equal =
                  cloud != null && local.fingerprint == cloud.fingerprint;
              expect(
                has(r, WriteActionKind.pushCredential) || equal,
                isTrue,
                reason: 'I3 ${r.cell}',
              );
            }
            if (has(r, WriteActionKind.pushCredential)) {
              final rotated = cloud != null &&
                  baselineRule(local, cloud) ==
                      BaselineVerdict.localRotated;
              expect(cloud == null || rotated, isTrue,
                  reason: 'I4 ${r.cell}');
              expect(pair.effKnown, isTrue, reason: 'unknown push ${r.cell}');
            }
            expectOrdered(r);
          }
        }
      }
    });

    test('I5: 结算依赖与 fallback 保留/登记逐格', () {
      // A3(ii) 云写失败保留意图, DeleteLocal 依赖云写成功。
      final a3 = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(),
          intents: <SyncIntent>[deleteIntent()],
        ),
      );
      expect(
        a3
            .firstOfKind(WriteActionKind.writeTombstoneAndDeleteCredential)
            ?.fallback
            .kind,
        FallbackKind.retainIntentVerbatim,
      );
      // A5 压制 DeleteLocal 失败保留, 清意图依赖 DeleteLocal。
      final a5 = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(stamp: 10),
          pair: tombPair(20),
          intents: <SyncIntent>[repushIntent(observed: 20)],
        ),
      );
      expect(
        a5.firstOfKind(WriteActionKind.deleteLocal)?.fallback.kind,
        FallbackKind.retainIntentVerbatim,
      );
      // A1 DeleteLocal 无条件但 fallback 登记 delete (S2)。
      final a1 = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(),
          explicit: ExplicitAction.disconnect,
        ),
      );
      final a1Delete = a1.firstOfKind(WriteActionKind.deleteLocal)!;
      expect(a1Delete.unconditional, isTrue);
      expect(a1Delete.fallback.kind, FallbackKind.registerDraft);
    });

    test('I6: disconnect 结算后他机判死/不展示, 旧 repush 不复活', () {
      for (final cloud in <CloudEntry?>[null, mkCloud(stamp: 10)]) {
        final r = adjudicate(
          mk(local: mkLocal(), cloud: cloud, pair: waterPair(20)),
        );
        expect(has(r, WriteActionKind.pushCredential), isFalse);
        expect(has(r, WriteActionKind.deleteLocal), isTrue);
      }
      final stale = adjudicate(
        mk(
          local: mkLocal(),
          pair: waterPair(20),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave, observed: 10),
          ],
        ),
      );
      expect(has(stale, WriteActionKind.pushCredential), isFalse);
    });

    test('I8: 戳关系生成式双向 (保留 Clear / 压制不 Clear)', () {
      for (final eff in <int>[5, 10, 20]) {
        for (final cred in <int>[5, 10, 20]) {
          final r = adjudicate(
            mk(
              local: mkLocal(fp: 'fp-cloud'),
              cloud: mkCloud(fp: 'fp-cloud', stamp: cred),
              pair: tombPair(eff),
            ),
          );
          if (eff > cred) {
            expect(has(r, WriteActionKind.deleteLocal), isTrue,
                reason: 'eff=$eff cred=$cred');
            expect(has(r, WriteActionKind.clearTombstone), isFalse);
          } else {
            expect(has(r, WriteActionKind.deleteLocal), isFalse,
                reason: 'eff=$eff cred=$cred');
            expect(has(r, WriteActionKind.clearTombstone), isTrue,
                reason: 'eff=$eff cred=$cred');
          }
        }
      }
    });

    test('I13: delete 过期零云删 / repush 过期零 Push 生成式', () {
      for (final pair in <TombstonePair>[
        const TombstonePair.knownEmpty(),
        tombPair(20),
        waterPair(20),
      ]) {
        final del = adjudicate(
          mk(
            local: mkLocal(fp: 'fp-new', baseline: 'fp-new'),
            cloud: mkCloud(fp: 'fp-new', stamp: 30),
            pair: pair,
            intents: <SyncIntent>[deleteIntent(target: 'fp-old')],
          ),
        );
        expect(
          has(del, WriteActionKind.writeTombstoneAndDeleteCredential),
          isFalse,
        );
        expect(has(del, WriteActionKind.deleteCredentialOnly), isFalse);
        expect(has(del, WriteActionKind.writeTombstoneOnly), isFalse);

        for (final cloud in <CloudEntry?>[
          null,
          mkCloud(stamp: 10),
          mkCloud(stamp: 30),
        ]) {
          final rep = adjudicate(
            mk(
              local: mkLocal(),
              cloud: cloud,
              pair: pair.tombStamp == null && pair.clearedStamp == null
                  ? waterPair(20)
                  : pair,
              intents: <SyncIntent>[repushIntent(observed: 10)],
            ),
          );
          expect(has(rep, WriteActionKind.pushCredential), isFalse,
              reason: rep.cell);
        }
      }
    });

    test('I16: 否决处置不含 SetBaseline/SetIntent(null) 语义 (草案面)', () {
      final snapshot = mk(local: mkLocal(), cloud: mkCloud(), pair: tombPair(10));
      final veto = pushVeto(
        snapshot,
        LocalRecheck(local: mkLocal()),
        const CloudRecheck.failed(),
      );
      for (final source in PushSource.values) {
        final disposition = pushVetoDisposition(source, snapshot, veto);
        expect(disposition.rerun, isTrue);
        // 处置只可能是登记 explicitSave 草案 / 保留 / 不登记, 永不清意图。
        if (disposition.draft != null) {
          expect(disposition.draft?.kind, IntentKind.repush);
          expect(disposition.draft?.origin, RepushOrigin.explicitSave);
        }
      }
    });
  });

  group('留出集: intent x explicit x 等戳交叉 (注释标留出, 不进开发矩阵口径)', () {
    // 留出组合: 等戳 cred==tomb==10 下意图与 explicit 三方交叉,
    // 期望只由 I5/I6/I8/I13 与 explicit 语义推出。
    test('留出: explicit save x 旧 delete x 等戳 -> Push 取代', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(stamp: 10),
          pair: tombPair(10),
          intents: <SyncIntent>[deleteIntent()],
          explicit: ExplicitAction.save,
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isTrue);
      expect(r.droppedIntentCount, 1);
    });

    test('留出: explicit disconnect x repush x 等戳 -> 删除传播不 Push', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(stamp: 10),
          pair: tombPair(10),
          intents: <SyncIntent>[repushIntent(observed: 10)],
          explicit: ExplicitAction.disconnect,
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isTrue);
      expect(has(r, WriteActionKind.deleteLocal), isTrue);
    });

    test('留出: repush explicitSave x 等戳未压制 -> 强制推', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-local', baseline: 'fp-base'),
          cloud: mkCloud(fp: 'fp-other', stamp: 10),
          pair: tombPair(10),
          intents: <SyncIntent>[
            repushIntent(origin: RepushOrigin.explicitSave, observed: 10),
          ],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isTrue);
      expect(has(r, WriteActionKind.deleteLocal), isFalse);
    });

    test('留出: repush recovery 相等 x 等戳 -> 基线+清意图+Clear 不 Push', () {
      final r = adjudicate(
        mk(
          local: mkLocal(fp: 'fp-cloud'),
          cloud: mkCloud(fp: 'fp-cloud', stamp: 10),
          pair: tombPair(10),
          intents: <SyncIntent>[repushIntent(observed: 10)],
        ),
      );
      expect(has(r, WriteActionKind.pushCredential), isFalse);
      expect(has(r, WriteActionKind.setBaseline), isTrue);
      expect(has(r, WriteActionKind.clearTombstone), isTrue);
    });

    test('留出: delete target 命中 x 等戳 -> 重写墓碑格 (ii) 不走 (iii)', () {
      final r = adjudicate(
        mk(
          local: mkLocal(),
          cloud: mkCloud(stamp: 10),
          pair: tombPair(10),
          intents: <SyncIntent>[deleteIntent()],
        ),
      );
      expect(has(r, WriteActionKind.writeTombstoneAndDeleteCredential),
          isTrue);
      expect(has(r, WriteActionKind.deleteCredentialOnly), isFalse);
    });
  });
}
