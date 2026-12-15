import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

TaskMessage serverMsg({
  String id = 'm1',
  String? idempotencyKey,
  String text = 'hi',
}) =>
    TaskMessage(
      messageId: id,
      senderAgentId: 'console',
      eventType: 'task.body',
      payload: <String, dynamic>{'text': text},
      idempotencyKey: idempotencyKey,
    );

void main() {
  group('reconcileLocalSends (#udc1vb 回声去重)', () {
    test('发消息回声: idempotency_key 对上就撤本地气泡', () {
      final LocalSend local = LocalSend(
          localId: 'k1', text: 'hi', dispatchNewTask: false, taskId: 't1');
      expect(reconcileLocalSends(<LocalSend>[local], <TaskMessage>[
        serverMsg(idempotencyKey: 'k1'),
      ]), isEmpty);
    });

    test('派发新任务回声: dispatch:<key>:body 对上就撤', () {
      final LocalSend local =
          LocalSend(localId: 'k2', text: 'hi', dispatchNewTask: true);
      expect(reconcileLocalSends(<LocalSend>[local], <TaskMessage>[
        serverMsg(idempotencyKey: 'dispatch:k2:body'),
      ]), isEmpty);
    });

    test('已确认 message_id 对上就撤; 无回声保留 (含失败待重试)', () {
      final LocalSend confirmed = LocalSend(
          localId: 'k3', text: 'a', dispatchNewTask: false, taskId: 't1')
        ..serverMessageId = 'm9'
        ..state = LocalSendState.sent;
      final LocalSend failed = LocalSend(
          localId: 'k4', text: 'b', dispatchNewTask: false, taskId: 't1')
        ..state = LocalSendState.failed;
      final List<LocalSend> kept = reconcileLocalSends(
        <LocalSend>[confirmed, failed],
        <TaskMessage>[serverMsg(id: 'm9', text: 'a')],
      );
      expect(kept, <LocalSend>[failed]);
    });

    test('同文案不同键不误撤 (连发两条一样的话)', () {
      final LocalSend a = LocalSend(
          localId: 'ka', text: 'hi', dispatchNewTask: false, taskId: 't1');
      final LocalSend b = LocalSend(
          localId: 'kb', text: 'hi', dispatchNewTask: false, taskId: 't1');
      final List<LocalSend> kept = reconcileLocalSends(
        <LocalSend>[a, b],
        <TaskMessage>[serverMsg(idempotencyKey: 'ka')],
      );
      expect(kept, <LocalSend>[b]);
    });

    // Hub 复合键 tenant:sender:task:event:client_key, 各段
    // percent-encode (messaging.idempotency_key), list 原样返回。
    test('复合键发消息回声: 末段对上 localId 就撤', () {
      final LocalSend local = LocalSend(
          localId: 'k1c', text: 'hi', dispatchNewTask: false, taskId: 't1');
      expect(reconcileLocalSends(<LocalSend>[local], <TaskMessage>[
        serverMsg(
            idempotencyKey: 'tenant-1:console:task-1:task.body:k1c'),
      ]), isEmpty);
    });

    test('复合键派发回声: 末段 dispatch%3A<key>%3Abody 解码后撤', () {
      final LocalSend local =
          LocalSend(localId: 'k2c', text: 'hi', dispatchNewTask: true);
      expect(reconcileLocalSends(<LocalSend>[local], <TaskMessage>[
        serverMsg(
            idempotencyKey:
                'tenant-1:console:task-1:task.body:dispatch%3Ak2c%3Abody'),
      ]), isEmpty);
    });

    test('超时标失败但已落 Hub: 复合键回声同样收走失败气泡', () {
      final LocalSend failed = LocalSend(
          localId: 'k3c', text: 'hi', dispatchNewTask: true)
        ..state = LocalSendState.failed;
      expect(reconcileLocalSends(<LocalSend>[failed], <TaskMessage>[
        serverMsg(
            idempotencyKey:
                'tenant-1:console:task-1:task.body:dispatch%3Ak3c%3Abody'),
      ]), isEmpty);
    });

    test('复合键不同 localId 不误撤', () {
      final LocalSend a = LocalSend(
          localId: 'ka', text: 'hi', dispatchNewTask: false, taskId: 't1');
      final LocalSend b =
          LocalSend(localId: 'kb', text: 'hi', dispatchNewTask: true);
      final List<LocalSend> kept = reconcileLocalSends(
        <LocalSend>[a, b],
        <TaskMessage>[
          serverMsg(
              id: 'm1',
              idempotencyKey: 'tenant-1:console:task-1:task.body:ka'),
          serverMsg(
              id: 'm2',
              idempotencyKey:
                  'tenant-1:console:task-2:task.body:dispatch%3Akx%3Abody'),
        ],
      );
      expect(kept, <LocalSend>[b]);
    });
  });

  test('TaskMessage 解析 idempotency_key', () {
    final TaskMessage m = TaskMessage.fromJson(<String, dynamic>{
      'message_id': 'm1',
      'idempotency_key': 'k1',
      'payload': <String, dynamic>{'text': 'hi'},
    });
    expect(m.idempotencyKey, 'k1');
    expect(
        TaskMessage.fromJson(<String, dynamic>{'message_id': 'm2'})
            .idempotencyKey,
        isNull);
  });
}
