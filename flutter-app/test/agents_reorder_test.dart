import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

void main() {
  group('reorderVisibleIds (#yta086 拖动落位)', () {
    test('向下拖: newIndex 是移除前坐标', () {
      expect(reorderVisibleIds(<String>['a', 'b', 'c', 'd'], 0, 3),
          <String>['b', 'c', 'a', 'd']);
      expect(reorderVisibleIds(<String>['a', 'b', 'c'], 0, 3),
          <String>['b', 'c', 'a']);
    });
    test('向上拖与原地不动', () {
      expect(reorderVisibleIds(<String>['a', 'b', 'c'], 2, 0),
          <String>['c', 'a', 'b']);
      expect(reorderVisibleIds(<String>['a', 'b', 'c'], 1, 1),
          <String>['a', 'b', 'c']);
      expect(reorderVisibleIds(<String>['a', 'b', 'c'], 1, 2),
          <String>['a', 'b', 'c']);
    });
    test('越界不崩', () {
      expect(reorderVisibleIds(<String>['a'], 5, 0), <String>['a']);
      expect(reorderVisibleIds(<String>['a', 'b'], 0, 99),
          <String>['b', 'a']);
    });
  });

  group('mergeReorderedIds (主聊槽位不动)', () {
    test('可见段换位, 不可见成员占原槽', () {
      expect(
        mergeReorderedIds(
          <String>['main', 'a', 'b', 'c'],
          <String>['a', 'b', 'c'],
          <String>['c', 'a', 'b'],
        ),
        <String>['main', 'c', 'a', 'b'],
      );
      expect(
        mergeReorderedIds(
          <String>['a', 'main', 'b'],
          <String>['a', 'b'],
          <String>['b', 'a'],
        ),
        <String>['b', 'main', 'a'],
      );
    });
  });

  test('Agent sort_order 解析: 有值/缺失/浮点', () {
    expect(Agent.fromJson(<String, dynamic>{
      'agent_id': 'a',
      'sort_order': 2,
    }).sortOrder, 2);
    expect(Agent.fromJson(<String, dynamic>{'agent_id': 'a'}).sortOrder,
        isNull);
    expect(Agent.fromJson(<String, dynamic>{
      'agent_id': 'a',
      'sort_order': null,
    }).sortOrder, isNull);
  });
}
