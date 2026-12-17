import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connect_instruction.dart';
import 'package:octopus/core/l10n.dart';

void main() {
  setUp(() => appLanguage.value = 'zh-CN');

  test('Muse 指令包: 连接串+redeem 全参数+watch/wake+脚本来源', () {
    final String pack = buildConnectInstructionPack(
      connectString: 'octopus-connect:v1:abc123',
      agentId: 'xuse',
      name: 'xuse',
      product: 'Muse',
    );
    expect(pack, contains('octopus-connect:v1:abc123'));
    expect(
        pack,
        contains("python3 agent_connect.py redeem "
            "'octopus-connect:v1:abc123' --name xuse --product Muse "
            '--state ~/.octopus-xuse.json'));
    expect(pack, contains('fleet-kit/scripts/agent_connect.py'));
    expect(pack, contains('zixwei/Octopus'));
    expect(pack, contains('heartbeat'));
    expect(pack, contains('watch --loop --ack'));
    expect(pack, contains('wake-register'));
    expect(pack, contains('15 分钟'));
    expect(pack, contains('只能用一次'));
    expect(pack, contains('不用重新 redeem'));
  });

  test('名字带空格 shell 引用, 无名无产品走自报', () {
    final String quoted = buildConnectInstructionPack(
      connectString: 'octopus-connect:v1:abc123',
      agentId: 'agent-1',
      name: "my agent's",
      product: 'Muse',
    );
    expect(quoted, contains(r"--name 'my agent'\''s'"));

    final String bare = buildConnectInstructionPack(
      connectString: 'octopus-connect:v1:abc123',
      agentId: 'agent',
    );
    expect(bare, isNot(contains('--name xuse')));
    expect(bare, contains('--state ~/.octopus-agent.json'));
    expect(bare, contains('自报'));
  });

  test('英文模式指令包无中文残留', () {
    appLanguage.value = 'en';
    final String pack = buildConnectInstructionPack(
      connectString: 'octopus-connect:v1:abc123',
      agentId: 'xuse',
      name: 'xuse',
      product: 'Muse',
    );
    expect(pack, isNot(contains(RegExp(r'[\u4e00-\u9fff]'))));
    expect(pack, contains('--product Muse'));
    appLanguage.value = 'zh-CN';
  });
}
