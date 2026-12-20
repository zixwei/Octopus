// 全 OEWN 词条派生扫查 (B13.2/B-TEST-R12): 68,845 词条 x
// -liness/-ly/-lier/-liest, degraded 清单写 /tmp/scan_<tag>.txt,
// 父子头各跑一次比对回归 Δ (新头降级而父头照显须 =0)。
// 用法: SCAN_TAG=new flutter test tool/lemma_scan_test.dart
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/quota_attested_tables.dart';
import 'package:octopus/core/quota_display.dart';

void main() {
  test('lemma derivation scan', () {
    final List<String> lemmas = quotaAttestedLemmas().toList()..sort();
    final List<String> degraded = <String>[];
    int cases = 0;
    for (final String w in lemmas) {
      for (final String suffix in <String>['liness', 'ly', 'lier', 'liest']) {
        cases++;
        final QuotaSnapshotView v = parseQuotaSnapshots(<String, dynamic>{
          'snapshots': <dynamic>[
            <String, dynamic>{
              'agent_id': 'xuse',
              'account_ref': 'password $w$suffix',
              'provider': 'manus',
              'source': 'official-api',
              'status': 'fresh',
              'degraded': false,
              'error': null,
              'remaining_ratio': 0.4,
              'last_remaining_ratio': 0.4,
              'remaining': 400,
              'limit': 1000,
              'unit': 'credits',
              'reset_at': '2026-12-21T02:00:00Z',
              'observed_at': '2026-12-19T01:00:00Z',
              'age_hours': 1.0,
            }
          ],
        }).single;
        if (v.status == QuotaDisplayStatus.degraded) {
          degraded.add('$w$suffix');
        }
      }
    }
    final String tag = Platform.environment['SCAN_TAG'] ?? 'cur';
    File('/tmp/scan_$tag.txt').writeAsStringSync(degraded.join('\n'));
    // ignore: avoid_print
    print('SCAN tag=$tag cases=$cases degraded=${degraded.length}');
  }, timeout: const Timeout(Duration(minutes: 20)));
}
