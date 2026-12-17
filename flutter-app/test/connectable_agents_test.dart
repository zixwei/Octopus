import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connectable_agents.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:octopus/core/vendor_logos.dart';

void main() {
  test('可连接 agent 目录: 按厂商列出, 指引与形态齐全', () {
    expect(
      connectableAgentCatalog.map((ConnectableAgentDef d) => d.id),
      <String>['gemini', 'antigravity', 'manus', 'cue', 'grok', 'grok-bot', 'cursor', 'perplexity', 'claude', 'chatgpt', 'codex'],
    );
    for (final ConnectableAgentDef def in connectableAgentCatalog) {
      expect(def.name, isNotEmpty, reason: def.id);
      expect(def.vendorLabel, isNotEmpty, reason: def.id);
      expect(def.form, isNotEmpty, reason: def.id);
      if (def.isBodyUnsupported) {
        // 本体未支持: 不建档案、不生成连接码, 指引不得再引导添加成员。
        expect(def.canGenerateConnectCode, isFalse, reason: def.id);
        expect(def.guide, contains('不生成连接码'), reason: def.id);
        expect(def.guide, isNot(contains('点下方「添加成员」')),
            reason: def.id);
      } else {
        expect(def.canGenerateConnectCode, isTrue, reason: def.id);
        expect(def.guide, contains('连接码'), reason: def.id);
        expect(def.guide, contains('Active'), reason: def.id);
      }
      expect(def.docPath, startsWith('docs/'), reason: def.id);
      // 官方 logo 走 vendor 表, 自报名能识别。
      expect(VENDOR_LOGOS[def.id], isNotNull, reason: def.id);
      expect(VENDOR_LOGOS[def.id], startsWith('assets/vendor/logo-'),
          reason: def.id);
      expect(vendorKey(def.name), def.id, reason: def.id);
    }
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
    // Perplexity 同类: API/MCP 只是模型能力, 本体未支持, 不发连接码。
    expect(connectableAgentById('perplexity')!.bodyStatus, 'unsupported');
    expect(connectableAgentById('perplexity')!.form, contains('本体未支持'));
    expect(connectableAgentById('perplexity')!.guide,
        contains('api.perplexity.ai/mcp'));
    expect(connectableAgentById('perplexity')!.guide,
        contains('不生成连接码'));
    expect(
        connectableAgentCatalog
            .where((ConnectableAgentDef d) => d.isBodyUnsupported)
            .map((ConnectableAgentDef d) => d.id)
            .toSet(),
        <String>{'gemini', 'perplexity'});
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

  test('连接码守卫按最终 slug/agentId 判定, 旁路全堵', () {
    // 通用注册 slug / main 弹窗名字 / 批准页 agentId 同一守卫。
    for (final String raw in <String>[
      'gemini', 'Gemini', 'GEMINI', 'gemini-cli', 'Gemini CLI',
      'Google Gemini', 'gemini2', 'gemini.agent', 'Gemini助手',
      'perplexity', 'Perplexity', 'Perplexity AI', 'perplexity-ai',
      // Unicode 变体 (wuse F1): 全角拉丁拼写折叠后命中。
      '\uFF27\uFF45\uFF4D\uFF49\uFF4E\uFF49', // 全角 Gemini
      '\uFF30\uFF45\uFF52\uFF50\uFF4C\uFF45\uFF58\uFF49\uFF54\uFF59',
      // 西里尔同形字母混写: G + 西里尔 е (U+0435) + mini。
      'G\u0435mini',
      // 希腊同形字母混写: P + 希腊 ε (U+03B5) + rplexity。
      'P\u03B5rplexity',
    ]) {
      expect(isBodyUnsupportedSlug(raw), isTrue, reason: raw);
      expect(canGenerateConnectCodeFor(name: raw), isFalse, reason: raw);
      expect(canGenerateConnectCodeFor(agentId: raw), isFalse, reason: raw);
      expect(canGenerateConnectCodeFor(product: raw), isFalse, reason: raw);
      expect(canGenerateConnectCodeFor(vendor: raw), isFalse, reason: raw);
    }
    // 已注册分支: vendor 为空, 最终 agent_id 命中照样堵 (_makeCode)。
    expect(
        canGenerateConnectCodeFor(agentId: 'gemini', name: 'Gemini'), isFalse);
    expect(canGenerateConnectCodeFor(agentId: 'perplexity', name: 'P'),
        isFalse);
    // fail-closed: 空名自报、未知 vendor 不放行。
    expect(canGenerateConnectCodeFor(), isFalse);
    expect(canGenerateConnectCodeFor(name: '  '), isFalse);
    expect(canGenerateConnectCodeFor(vendor: 'unknown-vendor', name: 'xuse'),
        isFalse);
    expect(isBodyUnsupportedSlug(null), isFalse);
    expect(isBodyUnsupportedSlug(''), isFalse);
    // 合法通用成员与支持的入口照常放行。
    expect(canGenerateConnectCodeFor(name: 'xuse'), isTrue);
    expect(canGenerateConnectCodeFor(agentId: 'alice', name: 'Alice Agent'),
        isTrue);
    expect(canGenerateConnectCodeFor(vendor: 'claude', name: 'Claude'),
        isTrue);
    expect(canGenerateConnectCodeFor(vendor: 'antigravity'), isTrue);
    expect(canGenerateConnectCodeFor(name: '测试'), isTrue);
  });

  test('现有指引内容迁移保留', () {
    expect(connectableAgentById('gemini')!.guide, contains('Gemini CLI'));
    expect(connectableAgentById('gemini')!.guide, contains('本体未支持'));
    expect(connectableAgentById('antigravity')!.guide, contains('MCP'));
    expect(connectableAgentById('antigravity')!.guide, contains('本机'));
    expect(connectableAgentById('manus')!.guide, contains('Custom MCP'));
    expect(connectableAgentById('cue')!.guide, contains('cue.im'));
  });
}
