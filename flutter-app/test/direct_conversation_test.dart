import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

TaskItem task({
  String agentId = 'muse',
  String? creator,
  List<String>? parts,
}) =>
    TaskItem(
      taskId: 't',
      agentId: agentId,
      title: 'x',
      status: 'submitted',
      createdByAgentId: creator,
      participantAgentIds: parts,
    );

TaskMessage msg(String from, String to, [String event = 'task.body']) =>
    TaskMessage(messageId: '$from>$to', senderAgentId: from, recipientAgentId: to, eventType: event);

void main() {
  group('isDirectConversationTask participants', () {
    test('pure pair is direct', () {
      expect(isDirectConversationTask(task(parts: ['console', 'muse']), 'muse'), isTrue);
    });
    test('agent pulled third party is shared', () {
      expect(isDirectConversationTask(task(creator: 'muse', parts: ['console', 'muse', 'guse']), 'muse'), isFalse);
    });
    test('console pulled third party is shared', () {
      expect(isDirectConversationTask(task(creator: 'console', parts: ['console', 'muse', 'wuse']), 'muse'), isFalse);
    });
    test('ledger created by third party is shared', () {
      expect(isDirectConversationTask(task(creator: 'guse', parts: ['guse', 'muse']), 'muse'), isFalse);
    });
    test('old hub creator fallback', () {
      expect(isDirectConversationTask(task(creator: 'console'), 'muse'), isTrue);
      expect(isDirectConversationTask(task(creator: 'muse'), 'muse'), isTrue);
      expect(isDirectConversationTask(task(creator: 'guse'), 'muse'), isFalse);
      expect(isDirectConversationTask(task(), 'muse'), isTrue);
    });
    test('creator exact match, no case or space folding', () {
      expect(isDirectConversationTask(task(creator: 'MUSE'), 'muse'), isFalse);
      expect(isDirectConversationTask(task(creator: ' muse'), 'muse'), isFalse);
      expect(isDirectConversationTask(task(creator: ''), 'muse'), isFalse);
    });
    test('empty or agent-less participants not direct', () {
      expect(isDirectConversationTask(task(parts: []), 'muse'), isFalse);
      expect(isDirectConversationTask(task(parts: ['console']), 'muse'), isFalse);
    });
    test('empty agentId and mismatched assignee rejected', () {
      expect(isDirectConversationTask(task(parts: ['console', 'muse']), ''), isFalse);
      expect(isDirectConversationTask(task(agentId: 'wuse', parts: ['console', 'wuse']), 'muse'), isFalse);
    });
  });

  group('directConversationMessages pair判定', () {
    test('keeps pair directions and self-addressed legacy', () {
      final msgs = [msg('console', 'muse'), msg('muse', 'console'), msg('muse', 'muse')];
      expect(directConversationMessages(msgs, 'muse').length, 3);
    });
    test('drops third party, system envelope, empty recipient', () {
      final msgs = [
        msg('guse', 'muse'),
        msg('muse', 'guse'),
        msg('console', 'console', 'system.envelope'),
        msg('muse', ''),
        msg('', 'muse'),
        msg('system', 'muse'),
      ];
      expect(directConversationMessages(msgs, 'muse'), isEmpty);
    });
    test('legacy console self task.body kept', () {
      expect(directConversationMessages([msg('console', 'console')], 'muse').length, 1);
    });
    test('order and duplicates preserved', () {
      final msgs = [msg('muse', 'console'), msg('console', 'muse'), msg('muse', 'console')];
      expect(directConversationMessages(msgs, 'muse').length, 3);
    });
  });

  group('malformed participant_agent_ids fail-closed', () {
    for (final Object? bad in <Object?>[
      'muse',
      42,
      <String, String>{'a': 'muse'},
      <Object?>[<Object?>['muse']],
      <Object?>['console', 42],
    ]) {
      test('malformed $bad not direct', () {
        final TaskItem t = TaskItem.fromJson(<String, dynamic>{
          'task_id': 't',
          'agent_id': 'muse',
          'status': 'submitted',
          'created_by_agent_id': 'console',
          'participant_agent_ids': bad,
        });
        expect(isDirectConversationTask(t, 'muse'), isFalse);
      });
    }
  });

  group('hasThirdPartyMessage send recheck', () {
    test('pure pair passes', () {
      expect(hasThirdPartyMessage([msg('console', 'muse'), msg('muse', 'console')], 'muse'), isFalse);
    });
    test('third party joined blocks', () {
      expect(hasThirdPartyMessage([msg('console', 'muse'), msg('guse', 'muse')], 'muse'), isTrue);
      expect(hasThirdPartyMessage([msg('muse', 'wuse')], 'muse'), isTrue);
    });
  });
}
