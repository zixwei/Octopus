import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';

void main() {
  test('#wff3cu TaskItem 解析 archived_at 与状态中文', () {
    final TaskItem archived = TaskItem.fromJson(<String, dynamic>{
      'task_id': 't1',
      'agent_id': 'xuse',
      'title': '旧任务',
      'status': 'completed',
      'archived_at': '2026-12-15T08:00:00Z',
    });
    expect(archived.isArchived, isTrue);
    expect(archived.statusLabel, '已完成');
    expect(archived.toJson()['archived_at'], isNotNull);

    final TaskItem open = TaskItem.fromJson(<String, dynamic>{
      'task_id': 't2',
      'status': 'working',
    });
    expect(open.isArchived, isFalse);
    expect(open.statusLabel, '进行中');
    expect(hubTaskStatusLabel('submitted'), '待处理');
    expect(hubTaskStatusLabel('failed'), '失败');
    expect(hubTaskStatusLabel('cancelled'), '已取消');
    expect(hubTaskStatusLabel('weird'), 'weird');
  });
}
