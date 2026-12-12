import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';

void main() {
  test('agent 自报名与产品副标', () {
    final Agent a = Agent.fromJson(<String, dynamic>{
      'agent_id': 'xuse',
      'name': 'xuse',
      'product': 'Muse',
    });
    expect(a.displayName, 'xuse');
    expect(a.productLabel, 'Muse');
  });

  test('没产品或产品等于名字时不显示副标', () {
    expect(const Agent(agentId: 'a', name: 'a').productLabel, '');
    expect(
        const Agent(agentId: 'muse', name: 'Muse', product: 'Muse')
            .productLabel,
        '');
    expect(const Agent(agentId: 'agent-1').displayName, 'agent-1');
  });

  test('群成员自报名与产品副标', () {
    final GroupChatMember m = GroupChatMember.fromJson(<String, dynamic>{
      'agent_id': 'cue1',
      'name': '小葵',
      'product': 'Cue',
    });
    expect(m.displayName, '小葵');
    expect(m.productLabel, 'Cue');
  });
}
