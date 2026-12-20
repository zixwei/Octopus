// #353 入场门 E4 独立留出集 (与开发矩阵 connector_sync_pipeline_test.dart 分文件,
// 不共享生成器/期望表/助手; 期望只由不变量推出)。
// 种子预声明: 35320 (对照评论先于推头声明, 生成规则见 docs/342-sync-hardening.md §7.4)。
// 维度全表: intent{none,delete,repushRecovery,repushExplicitSave}
//   x explicit{none,save,disconnect} x stampRel{eff<observed,eff=observed,eff>observed,observedNull}
//   x pair{knownEmpty,tomb,water,absent,fence} x cloud{present,empty} x cloudOk{true,false}。
// LCG 确定性抽样 240 例 (兄弟组合, 避开开发矩阵逐格命名组合), 逐例只断言不变量。
import 'package:flutter_test/flutter_test.dart';

import 'package:octopus/core/connector_sync_pipeline.dart';

const IdentityFields _id = IdentityFields(stableId: 'holdout-1', channel: 'ch');

void main() {
  test('holdout seed35320 generated invariants (240 cases)', () {
    var state = 35320;
    int next(int n) {
      state = (state * 1103515245 + 12345) & 0x7fffffff;
      return (state >> 16) % n; // high bits: low-bit LCG correlates dimensions
    }

    var checked = 0;
    var unknownZeroPush = 0;
    var expiredZeroPush = 0;
    var cloudDownZeroWrite = 0;
    for (var i = 0; i < 240; i++) {
      final intentKind = next(4);
      final explicitKind = next(3);
      final stampRel = next(4);
      final pairKind = next(5);
      final cloudPresent = next(2) == 0;
      final cloudOk = next(2) == 0;
      const observed = 100;
      final eff = switch (stampRel) {
        0 => observed - 10,
        1 => observed,
        2 => observed + 10,
        _ => observed + 10,
      };
      final pair = switch (pairKind) {
        0 => const TombstonePair.knownEmpty(),
        1 => TombstonePair(tombStamp: eff),
        2 => TombstonePair(clearedStamp: eff, clearedKind: ClearedKind.real),
        3 => const TombstonePair.absent(),
        _ => const TombstonePair.migrationFence(500),
      };
      final intents = switch (intentKind) {
        0 => const <SyncIntent>[],
        1 => const <SyncIntent>[
            SyncIntent(
                kind: IntentKind.delete,
                qid: 1,
                identity: _id,
                targetFingerprint: 'fp-cloud'),
          ],
        2 => <SyncIntent>[
            SyncIntent(
                kind: IntentKind.repush,
                qid: 1,
                identity: _id,
                observedTombStamp: stampRel == 3 ? null : observed,
                origin: RepushOrigin.recovery),
          ],
        _ => <SyncIntent>[
            SyncIntent(
                kind: IntentKind.repush,
                qid: 1,
                identity: _id,
                observedTombStamp: stampRel == 3 ? null : observed,
                origin: RepushOrigin.explicitSave),
          ],
      };
      final explicit = switch (explicitKind) {
        0 => null,
        1 => ExplicitAction.save,
        _ => ExplicitAction.disconnect,
      };
      final r = adjudicate(AccountInput(
        identity: _id,
        local: const LocalEntry(
            identity: _id, fingerprint: 'fp-local', cloudFingerprint: 'fp-base'),
        cloud: cloudPresent
            ? const CloudEntry(
                identity: _id, fingerprint: 'fp-cloud', serverStamp: 100)
            : null,
        tombstonePair: pair,
        rawIntents: intents,
        explicit: explicit,
        cloudOk: cloudOk,
      ));
      checked++;
      final pushes =
          r.writes.where((w) => w.kind == WriteActionKind.pushCredential);
      if (!cloudOk && explicit == null) {
        expect(r.writes.where((w) => w.isCloudWrite), isEmpty,
            reason: 'case $i cloudOk=false zero cloud write');
        cloudDownZeroWrite++;
      }
      if (!pair.effKnown && explicit == null && cloudOk) {
        expect(pushes, isEmpty, reason: 'case $i unknown pair zero push');
        if (intentKind != 1) {
          // C2 unknown guard covers A5/A8; A3 delete intent is user intent.
          expect(
              r.writes.where((w) => w.kind == WriteActionKind.deleteLocal),
              isEmpty,
              reason: 'case $i unknown pair no DeleteLocal (C2)');
        }
        unknownZeroPush++;
      }
      if (pair.effKnown &&
          (pairKind == 1 || pairKind == 2) &&
          stampRel >= 2 &&
          intentKind >= 2 &&
          explicit == null &&
          cloudOk) {
        expect(pushes, isEmpty, reason: 'case $i eff>observed zero push');
        expiredZeroPush++;
      }
    }
    expect(checked, 240);
    expect(unknownZeroPush, greaterThan(0));
    expect(expiredZeroPush, greaterThan(0));
    expect(cloudDownZeroWrite, greaterThan(0));
  });

  test('holdout positive: knownEmpty cloud empty local pushes', () {
    final r = adjudicate(AccountInput(
      identity: _id,
      local: LocalEntry(
          identity: _id, fingerprint: 'fp-local', cloudFingerprint: 'fp-base'),
      cloud: null,
      tombstonePair: TombstonePair.knownEmpty(),
      rawIntents: <SyncIntent>[],
      explicit: null,
      cloudOk: true,
    ));
    expect(r.hasKind(WriteActionKind.pushCredential), isTrue);
  });

  test('holdout positive: explicitSave repush eff<=observed pushes', () {
    final r = adjudicate(AccountInput(
      identity: _id,
      local: LocalEntry(
          identity: _id, fingerprint: 'fp-local', cloudFingerprint: 'fp-base'),
      cloud: null,
      tombstonePair:
          TombstonePair(clearedStamp: 90, clearedKind: ClearedKind.real),
      rawIntents: <SyncIntent>[
        SyncIntent(
            kind: IntentKind.repush,
            qid: 1,
            identity: _id,
            observedTombStamp: 100,
            origin: RepushOrigin.explicitSave),
      ],
      explicit: null,
      cloudOk: true,
    ));
    expect(r.hasKind(WriteActionKind.pushCredential), isTrue);
  });

  test('holdout equal stamp credential wins, eff+1 suppresses', () {
    const cloud =
        CloudEntry(identity: _id, fingerprint: 'fp-cloud', serverStamp: 100);
    expect(tombstoneSuppresses(100, cloud), isFalse);
    expect(tombstoneSuppresses(101, cloud), isTrue);
    expect(tombstoneSuppresses(null, cloud), isFalse);
  });
}
