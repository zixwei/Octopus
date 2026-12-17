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
      // wuse F1 兄弟变体: 西里尔/希腊/拉丁扩展同形混写。
      'Ge\u043Cini', // 西里尔 м 作 m
      'Perp\u04C0exity', // 西里尔 palochka Ӏ 作 l
      'Perplexi\u0442y', // 西里尔 т 作 t
      'Gemi\u03B7i', // 希腊 η 作 n
      'Pe\u03B3plexity', // 希腊 γ 作 r
      '\u0261emini', // 拉丁 ɡ 作 g
      // wuse F2 NFKC 类: 数学字母/圈字母拼写。
      '\u{1D420}\u{1D41E}\u{1D426}\u{1D422}\u{1D427}\u{1D422}',
      '\u24BC\u24D4\u24DC\u24D8\u24DD\u24D8',
      '\u{1D429}\u{1D41E}\u{1D42B}\u{1D429}\u{1D425}\u{1D41E}'
          '\u{1D431}\u{1D422}\u{1D42D}\u{1D432}', // 数学粗体 perplexity
      '\u24DF\u24D4\u24E1\u24DF\u24DB\u24D4\u24E7\u24D8\u24E3\u24E8',
      // 兄弟矩阵: 其余数学样式/方框/区域指示/括号/小大写/修饰字母。
      '\u{1D5DA}\u{1D5F2}\u{1D5FA}\u{1D5F6}\u{1D5FB}\u{1D5F6}',
      '\u{1D676}\u{1D68E}\u{1D696}\u{1D692}\u{1D697}\u{1D692}',
      '\u{1D4A2}\u212F\u{1D4C2}\u{1D4BE}\u{1D4C3}\u{1D4BE}',
      '\u{1D50A}\u{1D522}\u{1D52A}\u{1D526}\u{1D52B}\u{1D526}',
      '\u{1F136}\u{1F134}\u{1F13C}\u{1F138}\u{1F13D}\u{1F138}',
      '\u{1F1EC}\u{1F1EA}\u{1F1F2}\u{1F1EE}\u{1F1F3}\u{1F1EE}',
      '\u24A2\u24A0\u24A8\u24A4\u24A9\u24A4',
      '\u0262\u1D07\u1D0D\u026A\u0274\u026A',
      '\u1D4D\u1D49\u1D50\u2071\u207F\u2071',
      // 其他文字同形混写 + 带音符/零宽/组合字符。
      '\u13C0\u13AC\u13B7\u13A5n\u13A5', // 切罗基混写
      'ge\u2C98\u2C93\u2C9A\u2C93', // 科普特混写
      '\uA4D6\uA4F0\uA4DFi\uA4E0i', // 傈僳混写
      'G\u00E9m\u00EFn\u00EF', // 带音符拉丁
      'gem\u200Bini', // 零宽空格插入
      'ge\u0301mini', // 组合重音插入
      // wuse F1 多字符视觉混淆 rn->m: Gernini 读作 Gemini。
      'Gernini', 'GERNINI', 'gernini-agent', 'Gernini CLI',
      // wuse F2 I/l/1 等价类: 大写 I/数字 1 冒充小写 l/i。
      'PerpIexity', 'Perp1exity', 'Perplex1ty', 'gemin1', 'gem1ni',
      // wuse F1 预组合 stroke/bar 字母: 折回基字母而非剥离。
      'Ge\u024Dnini', // ɍ->r, 再 rn->m 命中 gemini
      'pe\u024Dplexity', 'perp\u0142exity', 'perplexi\u0167y',
      'perplexit\u024F', 'gemi\u014Bi',
      'GE\u024CNINI', 'PERP\u0141EXITY',
      // 分解形与预组合形同口径 (字母 + 组合划线)。
      'Ger\u0335nini', 'Perpl\u0338exity', 'Perplexit\u0335y',
      'Perplexity\u0335', 'Gemi\u006E\u0329i',
      // wuse F1 Latin 变体系统扫: stroke/hook/curl/belt/tilde/
      // middle-dot/descender/oblique/flourish 变体折回基字母。
      '\uA7A0emini', // Ꞡ G with oblique stroke
      'g\u1D92mini', // ᶒ e with retroflex hook
      'ge\u1D6Fini', // ᵯ m with middle tilde
      'gemi\u0235i', // ȵ n with curl
      'perp\u0140exity', // ŀ l with middle dot
      'perplexi\u0236y', // ȶ t with curl
      '\uA750erplexity', // Ꝑ P with stroke through descender
      '\uA752erplexity', // Ꝓ P with flourish
      'pe\uA7A7plexity', // ꞧ r with oblique stroke (旧折 h 已纠正)
      'GeR\u0220ini', // rn + Ƞ (N with long right leg) 组合
      'ge\uA7A1mini', 'gemi\uA7A5i', 'perp\uA749exity',
      // small-capital 词序变体 + 命名等价 (CHI->x)。
      'gem\u1DA6ni', 'perp\u1DABexity', 'gemi\u1DB0i',
      'perple\uAB53ity', 'perple\u1D61ity',
      // wuse F2 enclosed 全串: parenthesized / negative circled /
      // negative squared 不剥空, 折回基字母命中。
      '\u{1F116}\u{1F114}\u{1F11C}\u{1F118}\u{1F11D}\u{1F118}',
      '\u{1F156}\u{1F154}\u{1F15C}\u{1F158}\u{1F15D}\u{1F158}',
      '\u{1F176}\u{1F174}\u{1F17C}\u{1F178}\u{1F17D}\u{1F178}',
      '\u{1F11F}\u{1F114}\u{1F121}\u{1F11F}\u{1F11B}\u{1F114}'
          '\u{1F127}\u{1F118}\u{1F123}\u{1F128}',
      '\u{1F17F}\u{1F174}\u{1F181}\u{1F17F}\u{1F17B}\u{1F174}'
          '\u{1F187}\u{1F178}\u{1F183}\u{1F188}',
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
    // 合法西里尔/希腊名字不误拦 (折叠后不拼作 gemini/perplexity)。
    expect(canGenerateConnectCodeFor(name: 'Москва'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Михаил'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Αθήνα'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Ελένη'), isTrue);
    expect(isBodyUnsupportedSlug('Москва'), isFalse);
    expect(isBodyUnsupportedSlug('Ελένη'), isFalse);
    // 合法 rn 名字不误拦: rn->m 折叠后不拼作 gemini/perplexity。
    expect(canGenerateConnectCodeFor(name: 'Ernest'), isTrue);
    expect(canGenerateConnectCodeFor(name: 'Gernot'), isTrue);
    expect(isBodyUnsupportedSlug('Ernest'), isFalse);
    expect(isBodyUnsupportedSlug('Gernot'), isFalse);
    // 合法 stroke 字母名字不误拦 (折叠后不拼作目标名)。
    expect(canGenerateConnectCodeFor(name: 'S\u00F8ren'), isTrue);
    expect(canGenerateConnectCodeFor(name: '\u0141ukasz'), isTrue);
    expect(isBodyUnsupportedSlug('S\u00F8ren'), isFalse);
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
