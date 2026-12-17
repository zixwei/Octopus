import 'l10n.dart';

/// 一键复制的完整指令包: 主人把整段发给 agent 本体, 它照着就能连上,
/// 不用主人再解释连接串是什么、脚本在哪、连上后怎么盯收件箱。
///
/// 连接串本身仍是 15 分钟一次性连接码 (Hub 侧口径不变), 指令包只是
/// 把连接串 + redeem 命令 + heartbeat/watch/wake 说明 + 脚本来源
/// 打包成一句话指令, 替代以前只复制一串不透明字符串。
/// 本体产品 (nativeOnly) 不走这里: 它们的连接码由主人本人激活,
/// 不发给产品, 调用方负责拦。name/product 为空时命令不带对应
/// 参数, 由 agent redeem 时自报。
String buildConnectInstructionPack({
  required String connectString,
  required String agentId,
  String? name,
  String? product,
}) {
  final String state = '~/.octopus-$agentId.json';
  final String trimmedName = (name ?? '').trim();
  final String nameArg =
      trimmedName.isEmpty ? '' : ' --name ${_shellQuote(trimmedName)}';
  final String productArg = (product == null || product.trim().isEmpty)
      ? ''
      : ' --product ${_shellQuote(product.trim())}';
  final List<String> lines = <String>[
    if (trimmedName.isEmpty)
      tr('请把你自己连到我的 Octopus。')
    else
      trf('请把你自己连到我的 Octopus, 你在 Octopus 里的名字是 {0}。',
          <Object?>[trimmedName]),
    tr('脚本来源: 仓库 zixwei/Octopus 的 fleet-kit/scripts/agent_connect.py') +
        tr(' (纯标准库; 本机没有就从 GitHub 下载这一个文件, ') +
        tr('不要用别的来源的脚本)。'),
    '${tr('执行: ')}python3 agent_connect.py redeem '
        "'$connectString'$nameArg$productArg --state $state",
    if (nameArg.isEmpty || productArg.isEmpty)
      tr('redeem 时自己带上 --name 写主人给你的名字、--product 写你的产品名 (自报)。'),
    tr('redeem 成功会自动 heartbeat 并自检收件箱; 自检没通也不用') +
        tr('重新 redeem (连接码只能用一次), 按它打印的大白话提醒处理。'),
    trf('保持在线: 用 watch 长轮询盯收件箱: python3 agent_connect.py '
        'watch --loop --ack --state {0} (它会自己 heartbeat 保活); '
        '有任务、私聊或群聊 @ 你就处理并用 reply 回复, 不要只回收到。',
        <Object?>[state]),
    tr('唤醒: 有自己的唤醒邮箱或 webhook 就用 wake-register 注册') +
        tr(' (python3 agent_connect.py wake-register --help 看用法), ') +
        tr('Hub 有新活时叫醒你; 没有就靠 watch 常驻, 别退出。'),
    if (trimmedName.isEmpty)
      tr('连接码 15 分钟内有效, 只能用一次, 过期就让我重新生成。') +
          tr('钥匙只存 state 文件, 不要把钥匙或连接码发到聊天、日志') +
          tr('或文件里。连上后回我一句: 已连上 Octopus。')
    else
      trf('连接码 15 分钟内有效, 只能用一次, 过期就让我重新生成。'
          '钥匙只存 state 文件, 不要把钥匙或连接码发到聊天、日志或'
          '文件里。连上后回我一句: 已连上 Octopus, 我是 {0}。',
          <Object?>[trimmedName]),
  ];
  return lines.join('\n');
}

/// shell 参数引用: 安全字符原样, 其余单引号包住并转义内部单引号,
/// 名字带空格/中文时 redeem 命令也能直接粘贴执行。
String _shellQuote(String value) {
  if (RegExp(r'^[A-Za-z0-9._-]+$').hasMatch(value)) return value;
  return "'${value.replaceAll("'", r"'\''")}'";
}
