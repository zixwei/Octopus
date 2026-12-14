import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';

void main() {
  group('TaskTimeline.fromJson', () {
    test('parses a full timeline payload', () {
      final TaskTimeline tl = TaskTimeline.fromJson(<String, dynamic>{
        'task_id': 't1',
        'fleet_task_id': 'T-1',
        'hub_task_id': 't1',
        'entries': <dynamic>[
          <String, dynamic>{
            'seq': 1,
            'at': '2026-12-14T12:00:00+00:00',
            'event_type': 'dispatched',
            'category': 'dispatch',
            'label': '派活',
            'actor': 'console',
            'recipient': 'coder',
            'detail': <String, dynamic>{'title': 'job'},
          },
          <String, dynamic>{
            'seq': 2,
            'at': '2026-12-14T12:00:12+00:00',
            'event_type': 'skill_selected',
            'category': 'router',
            'label': '技能选中',
            'actor': 'router',
            'recipient': '',
            'detail': <String, dynamic>{
              'slug': 'ui',
              'score': 0.9,
              'reason': 'best fit',
            },
          },
        ],
        'lease': <String, dynamic>{
          'holder': 'coder',
          'current_attempt': 'T-1#1',
          'lease_expires': '2026-12-14T13:00:00+00:00',
          'lease_minutes': 60,
          'lease_state': 'active',
          'seconds_remaining': 1800.0,
        },
        'attempts': <dynamic>[
          <String, dynamic>{
            'attempt_id': 'T-1#1',
            'role': 'coder',
            'status': 'running',
            'started_at': '2026-12-14T12:00:05+00:00',
            'ended_at': null,
            'note': '',
          },
        ],
        'heartbeat_current': <String, dynamic>{
          'role': 'coder',
          'status': 'working',
          'attempt_id': 'T-1#1',
          'at': '2026-12-14T12:10:00+00:00',
          'lease_expires': '2026-12-14T13:00:00+00:00',
          'progress': 'halfway',
          'overdue': false,
          'lease_expired': false,
          'presence_state': 'online',
        },
        'heartbeat_history': <dynamic>[
          <String, dynamic>{
            'seq': 1,
            'at': '2026-12-14T12:00:05+00:00',
            'role': 'coder',
            'status': 'working',
            'status_label': '工作中',
            'attempt_id': 'T-1#1',
            'task_id': 'T-1',
            'lease_expires': '2026-12-14T13:00:00+00:00',
            'progress': 'claimed',
          },
          <String, dynamic>{
            'seq': 2,
            'at': '2026-12-14T12:10:00+00:00',
            'role': 'coder',
            'status': 'working',
            'status_label': '工作中',
            'attempt_id': 'T-1#1',
            'task_id': 'T-1',
            'lease_expires': '2026-12-14T13:10:00+00:00',
            'progress': 'halfway',
          },
        ],
        'ack_summary': <String, dynamic>{
          'total': 1,
          'acked': 1,
          'pending': 0,
          'undelivered': 0,
          'first_ack_latency_seconds': 12.0,
          'deliveries': <dynamic>[],
        },
        'result': <String, dynamic>{
          'event_type': null,
          'label': null,
          'at': null,
          'actor': null,
          'detail': <String, dynamic>{},
          'status': 'running',
          'status_label': '进行中',
          'snapshot': null,
        },
        'audit_summary': <String, dynamic>{
          'count': 1,
          'latest_seq': 7,
          'latest_at': '2026-12-14T12:00:05+00:00',
          'latest_hash': 'abc',
          'actions': <dynamic>['fleet.claim'],
          'entries': <dynamic>[],
        },
        'cost_summary': <String, dynamic>{
          'total_cents': 200,
          'by_tier': <String, dynamic>{'self_reported': 200},
          'count': 1,
        },
        'gaps': <dynamic>['heartbeat_history_missing'],
      });

      expect(tl.taskId, 't1');
      expect(tl.fleetTaskId, 'T-1');
      expect(tl.entries.length, 2);
      expect(tl.entries[0].label, '派活');
      expect(tl.entries[0].detailSummary, 'job');
      expect(tl.entries[1].category, 'router');
      expect(tl.entries[1].detailSummary, 'ui · best fit');
      expect(tl.lease.holder, 'coder');
      expect(tl.lease.leaseState, 'active');
      expect(tl.lease.secondsRemaining, 1800.0);
      expect(tl.attempts.single.attemptId, 'T-1#1');
      expect(tl.heartbeatCurrent?.progress, 'halfway');
      expect(tl.heartbeatHistory.length, 2);
      expect(tl.heartbeatHistory.first.summary, '工作中 · claimed');
      expect(tl.heartbeatHistory.last.seq, 2);
      expect(tl.heartbeatHistory.last.attemptId, 'T-1#1');
      expect(tl.heartbeatHistory.last.taskId, 'T-1');
      expect(tl.ackSummary.firstAckLatencySeconds, 12.0);
      expect(tl.result.statusLabel, '进行中');
      expect(tl.auditSummary.latestSeq, 7);
      expect(tl.costSummary.totalLabel, r'$2.00');
      expect(tl.gaps, contains('heartbeat_history_missing'));
    });

    test('heartbeat beat summary falls back to raw status', () {
      final TimelineHeartbeatBeat beat =
          TimelineHeartbeatBeat.fromJson(<String, dynamic>{
        'seq': 'bad',
        'status': 'lost',
        'progress': '',
      });
      expect(beat.seq, 0);
      expect(beat.summary, 'lost');
      expect(beat.attemptId, isNull);
    });

    test('tolerates missing and mistyped fields', () {
      final TaskTimeline tl = TaskTimeline.fromJson(<String, dynamic>{
        'task_id': 't2',
        'entries': 'nope',
        'lease': null,
        'ack_summary': <String, dynamic>{'total': 'x'},
        'cost_summary': <String, dynamic>{
          'by_tier': <String, dynamic>{'self_reported': 'bad'},
        },
      });
      expect(tl.entries, isEmpty);
      expect(tl.lease.leaseState, 'none');
      expect(tl.ackSummary.total, 0);
      expect(tl.costSummary.byTier, isEmpty);
      expect(tl.heartbeatCurrent, isNull);
      expect(tl.heartbeatHistory, isEmpty);
      expect(tl.gaps, isEmpty);
    });
  });
}
