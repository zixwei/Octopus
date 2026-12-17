import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connectable_agents.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:octopus/core/vendor_logos.dart';

void main() {
  test('可连接 agent 目录: 按厂商列出, 指引与形态齐全', () {
    expect(
      connectableAgentCatalog.map((ConnectableAgentDef d) => d.id),
      <String>['gemini', 'antigravity', 'manus', 'cue', 'grok', 'grok-bot', 'cursor', 'perplexity', 'claude', 'chatgpt', 'codex', 'muse'],
    );
    for (final ConnectableAgentDef def in connectableAgentCatalog) {
      expect(def.name, isNotEmpty, reason: def.id);
      expect(def.vendorLabel, isNotEmpty, reason: def.id);
      expect(def.form, isNotEmpty, reason: def.id);
      expect(def.guide, contains('连接码'), reason: def.id);
      expect(def.guide, contains('Active'), reason: def.id);
      expect(def.docPath, startsWith('docs/'), reason: def.id);
      // 官方 logo 走 vendor 表, 自报名能识别。
      expect(VENDOR_LOGOS[def.id], isNotNull, reason: def.id);
      expect(VENDOR_LOGOS[def.id], startsWith('assets/vendor/logo-'),
          reason: def.id);
      expect(vendorKey(def.name), def.id, reason: def.id);
    }
    // Muse 与其他 agent 同等目录位置 (不置顶、不特殊排序):
    // 本体引导未握手, 自报未验真, 不称已适配本体。
    final ConnectableAgentDef muse = connectableAgentById('muse')!;
    expect(connectableAgentCatalog.first.id, isNot('muse'));
    expect(muse.vendorLabel, 'Meta');
    expect(muse.bodyStatus, 'body-guide-unverified');
    expect(muse.nativeOnly, isFalse);
    expect(muse.form, contains('未握手'));
    expect(muse.guide, contains('复制完整指令包'));
    expect(muse.guide, contains('不称已适配本体'));
    expect(muse.guide, contains('历史会话'));
    expect(muse.docPath, 'docs/muse-connect.md');
    expect(VENDOR_LOGOS['muse'], 'assets/vendor/logo-muse.png');
    expect(connectableAgentById('gemini')!.vendorLabel, 'Google');
    expect(connectableAgentById('antigravity')!.vendorLabel, 'Google');
    expect(connectableAgentById('cue')!.vendorLabel, 'Manus');
    // 最高指令审计线 B: Gemini 本体未支持, 旧 API 密钥入口只留清理;
    // Antigravity/Manus/Cue 是本体引导但无握手, 不得称已适配本体。
    expect(connectableAgentById('gemini')!.bodyStatus, 'unsupported');
    expect(connectableAgentById('gemini')!.form, contains('本体未支持'));
    expect(connectableAgentById('gemini')!.guide, contains('本体未支持'));
    expect(connectableAgentById('gemini')!.guide, contains('历史会话'));
    expect(
        connectableAgentById('gemini')!.hasLegacyApiKeyCleanup, isTrue);
    for (final String id in <String>['antigravity', 'manus', 'cue']) {
      expect(connectableAgentById(id)!.bodyStatus,
          'body-guide-unverified',
          reason: id);
      expect(connectableAgentById(id)!.form, contains('未握手'),
          reason: id);
      expect(connectableAgentById(id)!.guide, contains('不称已适配本体'),
          reason: id);
      expect(connectableAgentById(id)!.hasLegacyApiKeyCleanup, isFalse,
          reason: id);
    }
    expect(connectableAgentById('grok')!.vendorLabel, 'xAI');
    expect(connectableAgentById('grok')!.guide, contains('不是普通轮询成员'));
    expect(connectableAgentById('grok')!.guide, contains('grok.com/connectors'));
    expect(connectableAgentById('grok')!.guide, contains('remote MCP'));
    expect(connectableAgentById('grok')!.guide, contains('不要混填'));
    expect(connectableAgentById('grok-bot')!.guide, contains('不是普通轮询成员'));
    expect(connectableAgentById('grok-bot')!.guide, contains('UNKNOWN'));
    expect(connectableAgentById('grok-bot')!.guide, contains('Connect apps'));
    expect(connectableAgentById('cursor')!.guide, contains('不是普通轮询成员'));
    expect(connectableAgentById('cursor')!.guide, contains('.cursor/mcp.json'));
    expect(connectableAgentById('cursor')!.guide, contains('Cloud Agents'));
    expect(VENDOR_LOGOS['cursor'], 'assets/vendor/logo-cursor.png');
    expect(connectableAgentById('perplexity')!.guide,
        contains('api.perplexity.ai/mcp'));
    expect(VENDOR_LOGOS['perplexity'],
        'assets/vendor/logo-perplexity.png');
    expect(connectableAgentById('claude')!.vendorLabel, 'Anthropic');
    expect(connectableAgentById('claude')!.guide, contains('Claude Code'));
    expect(connectableAgentById('claude')!.guide, contains('.mcp.json'));
    expect(connectableAgentById('claude')!.guide, contains('云端'));
    expect(connectableAgentById('claude')!.guide, contains('不要混填'));
    expect(VENDOR_LOGOS['claude'], 'assets/vendor/logo-claude.png');
    expect(connectableAgentById('chatgpt')!.vendorLabel, 'OpenAI');
    expect(connectableAgentById('chatgpt')!.guide, contains('不是普通轮询成员'));
    expect(connectableAgentById('chatgpt')!.guide, contains('OAuth'));
    expect(connectableAgentById('chatgpt')!.guide, contains('人工兜底'));
    expect(connectableAgentById('codex')!.vendorLabel, 'OpenAI');
    expect(connectableAgentById('codex')!.guide, contains('不是普通轮询成员'));
    expect(connectableAgentById('codex')!.guide, contains('bearer_token_env_var'));
    expect(connectableAgentById('codex')!.guide, contains('SDK/app-server'));
    expect(VENDOR_LOGOS['codex'], 'assets/vendor/logo-chatgpt.png');
  });

  test('agent 不进连接器目录, 连接器页只留第三方应用', () {
    expect(
      thirdPartyConnectorCatalog.map((ThirdPartyConnectorDef d) => d.id).toSet(),
      <String>{
        'github',
        'google-workspace',
        'gmail',
        'notion',
        'slack',
        'crosswalk',
      },
    );
    for (final ConnectableAgentDef def in connectableAgentCatalog) {
      expect(thirdPartyDefById(def.id), isNull, reason: def.id);
    }
  });

  test('本体五家 nativeOnly, 无握手不算已连接', () {
    expect(
      connectableAgentCatalog
          .where((ConnectableAgentDef d) => d.nativeOnly)
          .map((ConnectableAgentDef d) => d.id)
          .toSet(),
      <String>{'grok', 'grok-bot', 'cursor', 'chatgpt', 'codex'},
    );
    for (final ConnectableAgentDef def in connectableAgentCatalog) {
      if (!def.nativeOnly) continue;
      // 本体入口不带模型 API 密钥区 (旧 hasApiKeyOption 已被
      // hasLegacyApiKeyCleanup 取代, Gemini 亦仅清理), 不冒充 API 聊天窗口。
      expect(def.hasLegacyApiKeyCleanup, isFalse, reason: def.id);
      expect(def.guide, contains('不是普通轮询成员'), reason: def.id);
    }
    final Agent pending = Agent.fromJson(<String, dynamic>{
      'agent_id': 'chatgpt',
      'product': 'ChatGPT',
      'native_handshake': <String, dynamic>{
        'state': 'pending',
        'hub_can_wake': false,
      },
    });
    expect(pending.isNativePending, isTrue);
    expect(pending.isNativeVerified, isFalse);
    expect(pending.nativeHubCanWake, isFalse);
    final Agent verified = Agent.fromJson(<String, dynamic>{
      'agent_id': 'codex',
      'product': 'Codex',
      'native_handshake': <String, dynamic>{
        'state': 'verified',
        'hub_can_wake': true,
      },
    });
    expect(verified.isNativeVerified, isTrue);
    expect(verified.nativeHubCanWake, isTrue);
    // 旧 Hub 缺字段: 不误判本体状态。
    final Agent legacy =
        Agent.fromJson(<String, dynamic>{'agent_id': 'xuse'});
    expect(legacy.isNativePending, isFalse);
    expect(legacy.isNativeVerified, isFalse);
  });

  test('现有指引内容迁移保留', () {
    expect(connectableAgentById('gemini')!.guide, contains('Gemini CLI'));
    expect(connectableAgentById('gemini')!.guide, contains('本体未支持'));
    expect(connectableAgentById('antigravity')!.guide, contains('MCP'));
    expect(connectableAgentById('antigravity')!.guide, contains('本机'));
    expect(connectableAgentById('manus')!.guide, contains('Custom MCP'));
    expect(connectableAgentById('cue')!.guide, contains('cue.im'));
  });

  test('本体未支持守卫: 五入口同口径不发码 (PR297 B1)', () {
    // 目录入口: Gemini/Perplexity 标 unsupported, 不给添加成员。
    for (final String id in <String>['gemini', 'perplexity']) {
      final ConnectableAgentDef def = connectableAgentById(id)!;
      expect(def.bodyStatus, 'unsupported', reason: id);
      expect(def.canGenerateConnectCode, isFalse, reason: id);
      expect(def.guide, contains('不生成连接码'), reason: id);
      expect(def.guide, isNot(contains('点下方「添加成员」生成连接码')),
          reason: id);
    }
    // 通用注册/一键/main 弹窗: 名字命中即拦 (含折叠变体)。
    for (final String name in <String>[
      'Gemini', 'gemini', 'Google Gemini', 'Gemini CLI', 'Gernini',
      'gemin1', 'Ｇｅｍｉｎｉ', 'Perplexity', 'Perplexity AI',
      'PerpIexity', 'Perp1exity', 'perp|exity',
    ]) {
      expect(canGenerateConnectCodeFor(name: name), isFalse, reason: name);
      expect(isBodyUnsupportedSlug(name), isTrue, reason: name);
    }
    // 空名 fail-closed; 合法通用名放行。
    expect(canGenerateConnectCodeFor(), isFalse);
    expect(canGenerateConnectCodeFor(name: ''), isFalse);
    expect(canGenerateConnectCodeFor(name: 'xuse'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Ernest'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Gernot'), isTrue);
    // vendor 入口: 已知未支持/未知 vendor 拦, 已知可用放行。
    expect(canGenerateConnectCodeFor(vendor: 'gemini'), isFalse);
    expect(canGenerateConnectCodeFor(vendor: 'Perplexity'), isFalse);
    expect(canGenerateConnectCodeFor(vendor: 'no-such-vendor'), isFalse);
    expect(canGenerateConnectCodeFor(vendor: 'muse', name: 'xuse'), isTrue);
    // approvals 已知产品: product 命中拦。
    expect(
        canGenerateConnectCodeFor(
            agentId: 'a1', name: 'a1', product: 'Gemini'),
        isFalse);
    expect(
        canGenerateConnectCodeFor(
            agentId: 'a1', name: 'a1', product: 'Perplexity'),
        isFalse);
    expect(
        canGenerateConnectCodeFor(agentId: 'xuse', name: 'xuse', product: 'Muse'),
        isTrue);
    // nativeOnly 指令包拦截判定。
    expect(isNativeOnlyProduct('ChatGPT'), isTrue);
    expect(isNativeOnlyProduct('codex'), isTrue);
    expect(isNativeOnlyProduct('Muse'), isFalse);
    expect(isNativeOnlyProduct(''), isFalse);
    expect(isNativeOnlyProduct(null), isFalse);
  });
}
