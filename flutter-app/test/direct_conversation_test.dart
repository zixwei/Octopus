import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

void main() {
  test('third-party shared task is not a direct conversation', () {
    const TaskItem ledger = TaskItem(
      taskId: 't1',
      agentId: 'muse',
      title: 'ledger',
      status: 'submitted',
      createdByAgentId: 'guse',
    );
    const TaskItem own = TaskItem(
      taskId: 't2',
      agentId: 'muse',
      title: 'chat',
      status: 'submitted',
      createdByAgentId: 'console',
    );
    expect(isDirectConversationTask(ledger, 'muse'), isFalse);
    expect(isDirectConversationTask(own, 'muse'), isTrue);
  });

  test('direct messages keep only console and the agent', () {
    const List<TaskMessage> msgs = <TaskMessage>[
      TaskMessage(messageId: '1', senderAgentId: 'console'),
      TaskMessage(messageId: '2', senderAgentId: 'muse'),
      TaskMessage(messageId: '3', senderAgentId: 'guse'),
    ];
    expect(
      directConversationMessages(msgs, 'muse')
          .map((TaskMessage m) => m.messageId)
          .toList(),
      <String>['1', '2'],
    );
  });
}
