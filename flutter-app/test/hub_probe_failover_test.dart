import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/thin_client.dart';

void main() {
  test('failover_decision_within_15s_fake_clock', () {
    // Fake clock: advance by the budgeted durations, no real waiting.
    var elapsed = Duration.zero;
    final f = ProbeFailover();
    elapsed += ProbeFailover.perEntryTimeout; // round 1, parallel entries
    expect(f.recordRound(anyEntryOk: false), isFalse);
    elapsed += ProbeFailover.roundBackoff;
    elapsed += ProbeFailover.perEntryTimeout; // round 2
    expect(f.recordRound(anyEntryOk: false), isTrue);
    elapsed += ProbeFailover.connectBudget;
    expect(elapsed, const Duration(seconds: 15));
    expect(ProbeFailover.worstDecisionTime,
        lessThanOrEqualTo(const Duration(seconds: 15)));
  });

  test('probe_timeout_3s_per_entry_parallel', () {
    expect(ProbeFailover.perEntryTimeout, const Duration(seconds: 3));
    // Parallel: one round costs one timeout, not one per entry.
    final f = ProbeFailover();
    expect(f.recordRound(anyEntryOk: true), isFalse);
    expect(f.shouldSwitch, isFalse);
  });
}
