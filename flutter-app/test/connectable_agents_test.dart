import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connectable_agents.dart';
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
      expect(def.guide, contains('连接码'), reason: def.id);
      expect(def.guide, contains('Active'), reason: def.id);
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

  test('现有指引内容迁移保留', () {
    expect(connectableAgentById('gemini')!.guide, contains('Gemini CLI'));
    expect(connectableAgentById('gemini')!.guide, contains('本体未支持'));
    expect(connectableAgentById('antigravity')!.guide, contains('MCP'));
    expect(connectableAgentById('antigravity')!.guide, contains('本机'));
    expect(connectableAgentById('manus')!.guide, contains('Custom MCP'));
    expect(connectableAgentById('cue')!.guide, contains('cue.im'));
  });
}
