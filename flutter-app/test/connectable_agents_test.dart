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
    expect(muse.docPath, 'docs/muse-connect.md');
    expect(VENDOR_LOGOS['muse'], 'assets/vendor/logo-muse.png');
    expect(isNativeOnlyProduct('ChatGPT'), isTrue);
    expect(isNativeOnlyProduct('codex'), isTrue);
    expect(isNativeOnlyProduct('Muse'), isFalse);
    expect(isNativeOnlyProduct(''), isFalse);
    expect(isNativeOnlyProduct(null), isFalse);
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
        'discord',
        'telegram',
        'whatsapp',
        'zoom',
        'microsoft-365',
        'outlook',
        'microsoft-teams',
        // 第6批: 模型 API 凭据 (非 agent 本体) + YouTube + 社交 OAuth 占位。
        'openai-api',
        'anthropic-api',
        'grok-api',
        'perplexity-api',
        'youtube',
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
        // 第 4 批: 数据与支付 (第三方应用, 不是 agent)。
        'postgresql',
        'mongodb',
        'supabase',
        'firebase',
        'stripe',
        'shopify',
        'paypal',
        'dropbox',
        'airtable',
        'jira',
        'linear',
        'asana',
        'trello',
        'gitlab',
        'figma',
        'canva',
        'salesforce',
        'hubspot',
        'vercel',
        'aws',
        'azure',
        'gcp',
        'sentry',
        'runway',
        'elevenlabs',
        'suno',
        'kling',
        'replicate',
        'hugging-face',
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
      'Pe\u0393plexity', // 希腊 Γ 作 r (γ 已改折 TR39 骨架 y, 见下)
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
      '\uA7A1emini', 'gemi\uA7A5i', 'perp\uA749exity',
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
      // wuse FAIL 257bd8d F1 NFKD 变体: 预组合带音符希腊/西里尔
      // 基字已折叠, 字符本身同折 (预组合/分解等价)。
      'g\u0388mini', // Έ epsilon tonos -> e
      'g\u0400mini', // Ѐ ie grave -> e
      'g\u04D7mini', // ӗ ie breve -> e
      'g\u1F18mini', // Ἐ epsilon psili -> e
      'g\u01EFmini', // ǯ ezh caron, 基字 ʒ -> e
      'g\u03ADmini', // έ epsilon tonos -> e
      // F2 NFKC 链: 数学希腊/修饰字母/lunate sigma 入口码点入表。
      'gemi\u0149i', // ŉ NFKC ʼn -> n
      'pe\u02B4plexity', // ʴ NFKC ɹ -> r
      'g\u03F9mini', // Ϲ NFKC Σ -> e
      'g\u{1D6C6}mini', // 𝛆 math epsilon -> e
      'gemi\u{1D702}i', // 𝜂 math eta -> η -> n
      // F3 TR39 骨架全量: 修饰 script g 等骨架单字母全入表。
      '\u1DA2emini', // ᶢ skeleton g
      // F4 竖线类 i/l 位: |/¦/｜/❘/❙/❚ 折 l。
      'gem|ni', 'gem\u00A6ni', 'gem\uFF5Cni',
      'gem\u2758ni', 'gem\u2759ni', 'gem\u275Ani',
      'perp|exity', 'gem|n|',
      // F5 错折纠正 TR39 骨架: þ/ƿ->p, γ/ɣ->y。
      '\u00FEerplexity', '\u01BFerplexity',
      'perplexit\u03B3', 'perplexit\u0263',
      // rn 组合连带: rn 变体 + 新缺口组合仍命中。
      'GeR\u03AEini', // R + ή (eta tonos -> n) 读作 m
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

  test('折叠闭包全矩阵门禁: 单替换 + rn/I-l-1 组合', () {
    // wuse FAIL 257bd8d 修法要求 6: TR39 骨架等价单替换矩阵 +
    // NFKD/NFKC 变体矩阵 + rn/I-l-1 组合矩阵。下方码点串为
    // 闭包生成时相关字母 (gemini/perplexity 字母) 的全部折叠
    // 码点, 逐个替换进目标名对应位置必须全部拦截; 表里删任一
    // 条目此门禁即红。
    const Map<String, String> matrix = <String, String>{
      'g':
          '\u{11C}\u{11D}\u{11E}\u{11F}\u{120}\u{121}\u{122}\u{123}\u{18D}\u{193}' +
          '\u{1E4}\u{1E5}\u{1E6}\u{1E7}\u{1F4}\u{1F5}\u{260}\u{261}\u{262}\u{29B}' +
          '\u{50C}\u{50D}\u{581}\u{13C0}\u{13F3}\u{13FB}\u{1D33}\u{1D4D}\u{1D83}' +
          '\u{1DA2}\u{1E20}\u{1E21}\u{210A}\u{24A2}\u{24BC}\u{24D6}\u{A4D6}\u{A7A0}' +
          '\u{A7A1}\u{AB90}\u{10792}\u{10793}\u{10794}\u{1CCDC}\u{1D406}\u{1D420}' +
          '\u{1D43A}\u{1D454}\u{1D46E}\u{1D488}\u{1D4A2}\u{1D4D6}\u{1D4F0}\u{1D50A}' +
          '\u{1D524}\u{1D53E}\u{1D558}\u{1D572}\u{1D58C}\u{1D5A6}\u{1D5C0}\u{1D5DA}' +
          '\u{1D5F4}\u{1D60E}\u{1D628}\u{1D642}\u{1D65C}\u{1D676}\u{1D690}\u{1DF30}' +
          '\u{1DF45}\u{1F116}\u{1F136}\u{1F156}\u{1F176}\u{1F1EC}',
      'e':
          '\u{C8}\u{C9}\u{CA}\u{CB}\u{E8}\u{E9}\u{EA}\u{EB}\u{112}\u{113}\u{114}' +
          '\u{115}\u{116}\u{117}\u{118}\u{119}\u{11A}\u{11B}\u{1A7}\u{1A8}\u{1A9}' +
          '\u{1AA}\u{1B7}\u{1B8}\u{1B9}\u{1BA}\u{1BB}\u{1BC}\u{1BD}\u{1BE}\u{1EE}' +
          '\u{1EF}\u{204}\u{205}\u{206}\u{207}\u{228}\u{229}\u{246}\u{247}\u{259}' +
          '\u{25A}\u{283}\u{285}\u{286}\u{292}\u{293}\u{388}\u{395}\u{39E}\u{3A3}' +
          '\u{3AD}\u{3B5}\u{3E9}\u{3F5}\u{3F6}\u{3F9}\u{400}\u{401}\u{415}\u{42D}' +
          '\u{435}\u{437}\u{44D}\u{450}\u{451}\u{454}\u{4BD}\u{4BF}\u{4D6}\u{4D7}' +
          '\u{4DF}\u{4EC}\u{4ED}\u{13AC}\u{1D07}\u{1D24}\u{1D31}\u{1D49}\u{1D4A}' +
          '\u{1D4C}\u{1D92}\u{1D95}\u{1D9F}\u{1DB4}\u{1DBE}\u{1E14}\u{1E15}\u{1E16}' +
          '\u{1E17}\u{1E18}\u{1E19}\u{1E1A}\u{1E1B}\u{1E1C}\u{1E1D}\u{1EB8}\u{1EB9}' +
          '\u{1EBA}\u{1EBB}\u{1EBC}\u{1EBD}\u{1EBE}\u{1EBF}\u{1EC0}\u{1EC1}\u{1EC2}' +
          '\u{1EC3}\u{1EC4}\u{1EC5}\u{1EC6}\u{1EC7}\u{1F10}\u{1F11}\u{1F12}\u{1F13}' +
          '\u{1F14}\u{1F15}\u{1F18}\u{1F19}\u{1F1A}\u{1F1B}\u{1F1C}\u{1F1D}\u{1F72}' +
          '\u{1F73}\u{1FC8}\u{1FC9}\u{2091}\u{2094}\u{2107}\u{2108}\u{212E}\u{212F}' +
          '\u{2130}\u{2140}\u{2147}\u{2211}\u{222B}\u{22FF}\u{24A0}\u{24BA}\u{24D4}' +
          '\u{2630}\u{2C78}\u{2C9D}\u{2CB6}\u{2D39}\u{2D49}\u{A4F0}\u{A5CB}\u{A645}' +
          '\u{AB32}\u{AB33}\u{AB34}\u{AB4D}\u{AB7C}\u{10286}\u{118A6}\u{118AE}' +
          '\u{1CCDA}\u{1D404}\u{1D41E}\u{1D438}\u{1D452}\u{1D46C}\u{1D486}\u{1D4D4}' +
          '\u{1D4EE}\u{1D508}\u{1D522}\u{1D53C}\u{1D556}\u{1D570}\u{1D58A}\u{1D5A4}' +
          '\u{1D5BE}\u{1D5D8}\u{1D5F2}\u{1D60C}\u{1D626}\u{1D640}\u{1D65A}\u{1D674}' +
          '\u{1D68E}\u{1D6AC}\u{1D6B5}\u{1D6BA}\u{1D6C6}\u{1D6DC}\u{1D6E6}\u{1D6EF}' +
          '\u{1D6F4}\u{1D700}\u{1D716}\u{1D720}\u{1D729}\u{1D72E}\u{1D73A}\u{1D750}' +
          '\u{1D75A}\u{1D763}\u{1D768}\u{1D774}\u{1D78A}\u{1D794}\u{1D79D}\u{1D7A2}' +
          '\u{1D7AE}\u{1D7C4}\u{1DF43}\u{1DF81}\u{1E035}\u{1E037}\u{1E048}\u{1E056}' +
          '\u{1E058}\u{1F114}\u{1F134}\u{1F154}\u{1F174}\u{1F1EA}',
      'm':
          '\u{26F}\u{270}\u{271}\u{39C}\u{3FA}\u{41C}\u{43C}\u{4CD}\u{57A}\u{1223}' +
          '\u{13B7}\u{15F0}\u{16D6}\u{1D0D}\u{1D39}\u{1D50}\u{1D5A}\u{1D6F}\u{1D86}' +
          '\u{1DAC}\u{1DAD}\u{1E3E}\u{1E3F}\u{1E40}\u{1E41}\u{1E42}\u{1E43}\u{2098}' +
          '\u{2133}\u{216F}\u{217F}\u{24A8}\u{24C2}\u{24DC}\u{2C6E}\u{2C98}\u{A4DF}' +
          '\u{AB3A}\u{102B0}\u{10311}\u{10C21}\u{1CCE2}\u{1D40C}\u{1D426}\u{1D440}' +
          '\u{1D45A}\u{1D474}\u{1D48E}\u{1D4C2}\u{1D4DC}\u{1D4F6}\u{1D510}\u{1D52A}' +
          '\u{1D544}\u{1D55E}\u{1D578}\u{1D592}\u{1D5AC}\u{1D5C6}\u{1D5E0}\u{1D5FA}' +
          '\u{1D614}\u{1D62E}\u{1D648}\u{1D662}\u{1D67C}\u{1D696}\u{1D6B3}\u{1D6ED}' +
          '\u{1D727}\u{1D761}\u{1D79B}\u{1DF4A}\u{1E03B}\u{1F11C}\u{1F13C}\u{1F15C}' +
          '\u{1F17C}\u{1F1F2}',
      'i':
          '\u{A1}\u{CC}\u{CD}\u{CE}\u{CF}\u{EC}\u{ED}\u{EE}\u{EF}\u{128}\u{129}' +
          '\u{12A}\u{12B}\u{12C}\u{12D}\u{12E}\u{12F}\u{130}\u{131}\u{196}\u{197}' +
          '\u{1CF}\u{1D0}\u{208}\u{209}\u{20A}\u{20B}\u{268}\u{269}\u{26A}\u{38A}' +
          '\u{390}\u{399}\u{3AA}\u{3AF}\u{3B9}\u{3CA}\u{406}\u{407}\u{456}\u{457}' +
          '\u{582}\u{13A5}\u{1D35}\u{1D62}\u{1D7B}\u{1D7C}\u{1D96}\u{1DA4}\u{1DA5}' +
          '\u{1DA6}\u{1DA7}\u{1E2C}\u{1E2D}\u{1E2E}\u{1E2F}\u{1EC8}\u{1EC9}\u{1ECA}' +
          '\u{1ECB}\u{1F30}\u{1F31}\u{1F32}\u{1F33}\u{1F34}\u{1F35}\u{1F36}\u{1F37}' +
          '\u{1F38}\u{1F39}\u{1F3A}\u{1F3B}\u{1F3C}\u{1F3D}\u{1F3E}\u{1F3F}\u{1F76}' +
          '\u{1F77}\u{1FBE}\u{1FD0}\u{1FD1}\u{1FD2}\u{1FD3}\u{1FD6}\u{1FD7}\u{1FD8}' +
          '\u{1FD9}\u{1FDA}\u{1FDB}\u{2071}\u{2110}\u{2111}\u{2139}\u{2148}\u{2160}' +
          '\u{2170}\u{2373}\u{2378}\u{24A4}\u{24BE}\u{24D8}\u{2C93}\u{A647}\u{AB75}' +
          '\u{118C3}\u{1D408}\u{1D422}\u{1D43C}\u{1D456}\u{1D470}\u{1D48A}\u{1D4BE}' +
          '\u{1D4D8}\u{1D4F2}\u{1D526}\u{1D540}\u{1D55A}\u{1D574}\u{1D58E}\u{1D5A8}' +
          '\u{1D5C2}\u{1D5DC}\u{1D5F6}\u{1D610}\u{1D62A}\u{1D644}\u{1D65E}\u{1D678}' +
          '\u{1D692}\u{1D6A4}\u{1D6CA}\u{1D704}\u{1D73E}\u{1D778}\u{1D7B2}\u{1DF1A}' +
          '\u{1E04C}\u{1E068}\u{1F118}\u{1F138}\u{1F158}\u{1F178}\u{1F1EE}',
      'n':
          '\u{D1}\u{F1}\u{143}\u{144}\u{145}\u{146}\u{147}\u{148}\u{149}\u{14A}' +
          '\u{14B}\u{19D}\u{19E}\u{1F8}\u{1F9}\u{220}\u{235}\u{272}\u{273}\u{274}' +
          '\u{376}\u{39D}\u{3A0}\u{3AE}\u{3B7}\u{3C0}\u{3D6}\u{40D}\u{418}\u{419}' +
          '\u{41F}\u{43B}\u{43F}\u{48A}\u{4C6}\u{4E2}\u{4E4}\u{572}\u{578}\u{57C}' +
          '\u{1D28}\u{1D2B}\u{1D3A}\u{1D51}\u{1D70}\u{1D87}\u{1DAE}\u{1DAF}\u{1DB0}' +
          '\u{1E44}\u{1E45}\u{1E46}\u{1E47}\u{1E48}\u{1E49}\u{1E4A}\u{1E4B}\u{1F20}' +
          '\u{1F21}\u{1F22}\u{1F23}\u{1F24}\u{1F25}\u{1F26}\u{1F27}\u{1F74}\u{1F75}' +
          '\u{1F90}\u{1F91}\u{1F92}\u{1F93}\u{1F94}\u{1F95}\u{1F96}\u{1F97}\u{1FC2}' +
          '\u{1FC3}\u{1FC4}\u{1FC6}\u{1FC7}\u{207F}\u{2099}\u{2115}\u{213C}\u{213F}' +
          '\u{220F}\u{24A9}\u{24C3}\u{24DD}\u{2C9A}\u{2C9B}\u{2CA0}\u{2CA1}\u{A4E0}' +
          '\u{A6A1}\u{A6DB}\u{A790}\u{A791}\u{A7A4}\u{A7A5}\u{AB3B}\u{AB3C}' +
          '\u{1018E}\u{10425}\u{1050D}\u{10513}\u{10517}\u{11ABE}\u{16EA6}\u{16EC1}' +
          '\u{1CCE3}\u{1D20B}\u{1D40D}\u{1D427}\u{1D441}\u{1D45B}\u{1D475}\u{1D48F}' +
          '\u{1D4A9}\u{1D4C3}\u{1D4DD}\u{1D4F7}\u{1D511}\u{1D52B}\u{1D55F}\u{1D579}' +
          '\u{1D593}\u{1D5AD}\u{1D5C7}\u{1D5E1}\u{1D5FB}\u{1D615}\u{1D62F}\u{1D649}' +
          '\u{1D663}\u{1D67D}\u{1D697}\u{1D6B4}\u{1D6B7}\u{1D6C8}\u{1D6D1}\u{1D6E1}' +
          '\u{1D6EE}\u{1D6F1}\u{1D702}\u{1D70B}\u{1D71B}\u{1D728}\u{1D72B}\u{1D73C}' +
          '\u{1D745}\u{1D755}\u{1D762}\u{1D765}\u{1D776}\u{1D77F}\u{1D78F}\u{1D79C}' +
          '\u{1D79F}\u{1D7B0}\u{1D7B9}\u{1D7C9}\u{1DF14}\u{1DF27}\u{1DF4D}\u{1DF4E}' +
          '\u{1DF4F}\u{1E03A}\u{1E03D}\u{1E05B}\u{1E05D}\u{1F11D}\u{1F13D}\u{1F15D}' +
          '\u{1F17D}\u{1F1F3}',
      'p':
          '\u{FE}\u{1A4}\u{1A5}\u{1BF}\u{3A1}\u{3C1}\u{3F1}\u{3F8}\u{420}\u{440}' +
          '\u{13E2}\u{146D}\u{1476}\u{1477}\u{1486}\u{1D18}\u{1D29}\u{1D3E}\u{1D56}' +
          '\u{1D68}\u{1D71}\u{1D7D}\u{1D88}\u{1E54}\u{1E55}\u{1E56}\u{1E57}\u{1FE4}' +
          '\u{1FE5}\u{1FEC}\u{209A}\u{2119}\u{2374}\u{24AB}\u{24C5}\u{24DF}\u{2C63}' +
          '\u{2CA2}\u{2CA3}\u{2CCE}\u{2CCF}\u{A4D1}\u{A750}\u{A751}\u{A752}\u{A753}' +
          '\u{A754}\u{A755}\u{ABB2}\u{10295}\u{1CCE5}\u{1D40F}\u{1D429}\u{1D443}' +
          '\u{1D45D}\u{1D477}\u{1D491}\u{1D4AB}\u{1D4C5}\u{1D4DF}\u{1D4F9}\u{1D513}' +
          '\u{1D52D}\u{1D561}\u{1D57B}\u{1D595}\u{1D5AF}\u{1D5C9}\u{1D5E3}\u{1D5FD}' +
          '\u{1D617}\u{1D631}\u{1D64B}\u{1D665}\u{1D67F}\u{1D699}\u{1D6B8}\u{1D6D2}' +
          '\u{1D6E0}\u{1D6F2}\u{1D70C}\u{1D71A}\u{1D72C}\u{1D746}\u{1D754}\u{1D766}' +
          '\u{1D780}\u{1D78E}\u{1D7A0}\u{1D7BA}\u{1D7C8}\u{1E03E}\u{1F11F}\u{1F13F}' +
          '\u{1F15F}\u{1F17F}\u{1F1F5}',
      'r':
          '\u{154}\u{155}\u{156}\u{157}\u{158}\u{159}\u{1A6}\u{210}\u{211}\u{212}' +
          '\u{213}\u{24C}\u{24D}\u{279}\u{27A}\u{27B}\u{27C}\u{27D}\u{27E}\u{27F}' +
          '\u{280}\u{281}\u{2B3}\u{2B4}\u{2B5}\u{2B6}\u{393}\u{403}\u{413}\u{42F}' +
          '\u{433}\u{44F}\u{453}\u{490}\u{491}\u{492}\u{493}\u{13A1}\u{13B1}' +
          '\u{13D2}\u{14A5}\u{14AE}\u{14AF}\u{1586}\u{1587}\u{15B7}\u{18E8}\u{1D26}' +
          '\u{1D3F}\u{1D63}\u{1D72}\u{1D73}\u{1D89}\u{1E58}\u{1E59}\u{1E5A}\u{1E5B}' +
          '\u{1E5C}\u{1E5D}\u{1E5E}\u{1E5F}\u{211B}\u{211C}\u{211D}\u{2129}\u{213E}' +
          '\u{24AD}\u{24C7}\u{24E1}\u{2C64}\u{2C84}\u{2C85}\u{A4E3}\u{A75B}\u{A7A6}' +
          '\u{A7A7}\u{A7C2}\u{A7C3}\u{A7E2}\u{A7FB}\u{A7FC}\u{A7FD}\u{A7FF}\u{AB45}' +
          '\u{AB46}\u{AB47}\u{AB48}\u{AB49}\u{AB71}\u{AB81}\u{ABA2}\u{104B4}' +
          '\u{1050F}\u{107A6}\u{107A8}\u{107A9}\u{107AA}\u{16A19}\u{16F07}\u{16F35}' +
          '\u{1CCE7}\u{1D216}\u{1D230}\u{1D411}\u{1D42B}\u{1D445}\u{1D45F}\u{1D479}' +
          '\u{1D493}\u{1D4C7}\u{1D4E1}\u{1D4FB}\u{1D52F}\u{1D563}\u{1D57D}\u{1D597}' +
          '\u{1D5B1}\u{1D5CB}\u{1D5E5}\u{1D5FF}\u{1D619}\u{1D633}\u{1D64D}\u{1D667}' +
          '\u{1D681}\u{1D69B}\u{1D6AA}\u{1D6E4}\u{1D71E}\u{1D758}\u{1D792}\u{1DF16}' +
          '\u{1DF28}\u{1DF35}\u{1DF36}\u{1DF37}\u{1E033}\u{1E054}\u{1E067}\u{1F121}' +
          '\u{1F12C}\u{1F141}\u{1F161}\u{1F181}\u{1F1F7}',
      'l':
          '\u{7C}\u{A6}\u{139}\u{13A}\u{13B}\u{13C}\u{13D}\u{13E}\u{13F}\u{140}' +
          '\u{141}\u{142}\u{19A}\u{19B}\u{1C0}\u{234}\u{23D}\u{26B}\u{26C}\u{26D}' +
          '\u{26E}\u{29F}\u{2C8}\u{2E1}\u{39B}\u{3BB}\u{4C0}\u{4CF}\u{5C0}\u{5D5}' +
          '\u{5DF}\u{5F1}\u{622}\u{623}\u{625}\u{627}\u{661}\u{673}\u{6F1}\u{7CA}' +
          '\u{964}\u{104A}\u{13DE}\u{14AA}\u{14B6}\u{14B7}\u{16C1}\u{16C5}\u{16D0}' +
          '\u{1D0C}\u{1D38}\u{1D85}\u{1DA9}\u{1DAA}\u{1DAB}\u{1E36}\u{1E37}\u{1E38}' +
          '\u{1E39}\u{1E3A}\u{1E3B}\u{1E3C}\u{1E3D}\u{2097}\u{2112}\u{2113}\u{216C}' +
          '\u{217C}\u{21BF}\u{2223}\u{2224}\u{23D0}\u{23FD}\u{24A7}\u{24C1}\u{24DB}' +
          '\u{2502}\u{2503}\u{254E}\u{254F}\u{2551}\u{257D}\u{257F}\u{2758}\u{2759}' +
          '\u{275A}\u{296E}\u{2AFE}\u{2C60}\u{2C61}\u{2C62}\u{2C92}\u{2C96}\u{2CD0}' +
          '\u{2CD1}\u{2D4A}\u{2D4F}\u{A4E1}\u{A4F2}\u{A56F}\u{A717}\u{A746}\u{A747}' +
          '\u{A748}\u{A749}\u{A781}\u{A78E}\u{A7AD}\u{A7AE}\u{A7B1}\u{A7C0}\u{A7C1}' +
          '\u{A7DB}\u{A7FE}\u{A830}\u{A8CE}\u{AA5D}\u{AB37}\u{AB38}\u{AB39}\u{AB5D}' +
          '\u{AB5E}\u{ABAE}\u{FB35}\u{FB4B}\u{FD3C}\u{FD3D}\u{FE31}\u{FE81}\u{FE82}' +
          '\u{FE83}\u{FE84}\u{FE87}\u{FE88}\u{FE8D}\u{FE8E}\u{FF5C}\u{FFE4}\u{FFE8}' +
          '\u{1028A}\u{10309}\u{10320}\u{1041B}\u{10443}\u{104DB}\u{1050E}\u{10526}' +
          '\u{1079B}\u{1079C}\u{1079D}\u{1079E}\u{107B6}\u{10926}\u{10C3E}\u{10CA5}' +
          '\u{10CFA}\u{11047}\u{110C0}\u{11141}\u{111C5}\u{113D4}\u{1144B}\u{115C5}' +
          '\u{11641}\u{118A3}\u{118B2}\u{11C41}\u{11DDA}\u{11DE1}\u{16AE4}\u{16D63}' +
          '\u{16EAA}\u{16F16}\u{16F28}\u{1CCDE}\u{1CCE1}\u{1CCF1}\u{1D100}\u{1D22A}' +
          '\u{1D377}\u{1D40B}\u{1D425}\u{1D43F}\u{1D459}\u{1D473}\u{1D48D}\u{1D4C1}' +
          '\u{1D4DB}\u{1D4F5}\u{1D50F}\u{1D529}\u{1D543}\u{1D55D}\u{1D577}\u{1D591}' +
          '\u{1D5AB}\u{1D5C5}\u{1D5DF}\u{1D5F9}\u{1D613}\u{1D62D}\u{1D647}\u{1D661}' +
          '\u{1D67B}\u{1D695}\u{1D6B0}\u{1D6B2}\u{1D6CC}\u{1D6EA}\u{1D6EC}\u{1D706}' +
          '\u{1D724}\u{1D726}\u{1D740}\u{1D75E}\u{1D760}\u{1D77A}\u{1D798}\u{1D79A}' +
          '\u{1D7B4}\u{1DF04}\u{1DF11}\u{1DF13}\u{1DF26}\u{1DF6E}\u{1E050}\u{1E141}' +
          '\u{1E8C7}\u{1ED01}\u{1EE00}\u{1EE80}\u{1F11B}\u{1F13B}\u{1F15B}\u{1F17B}' +
          '\u{1F1F1}',
      'x':
          '\u{D7}\u{2E3}\u{3A7}\u{3C7}\u{425}\u{445}\u{4B2}\u{1541}\u{157D}\u{166D}' +
          '\u{166E}\u{16B7}\u{1763}\u{1BEC}\u{1CF5}\u{1D61}\u{1D6A}\u{1D8D}\u{1E8A}' +
          '\u{1E8B}\u{1E8C}\u{1E8D}\u{2093}\u{2169}\u{2179}\u{24B3}\u{24CD}\u{24E7}' +
          '\u{2573}\u{292B}\u{292C}\u{2A2F}\u{2A30}\u{2CAC}\u{2CAD}\u{2D5D}\u{A4EB}' +
          '\u{A7B3}\u{AB53}\u{AB54}\u{AB55}\u{AB56}\u{AB57}\u{AB58}\u{AB59}' +
          '\u{10196}\u{10290}\u{102B4}\u{10317}\u{10322}\u{10527}\u{10C13}\u{10C82}' +
          '\u{10CC2}\u{10CFC}\u{118EC}\u{1CCED}\u{1D417}\u{1D431}\u{1D44B}\u{1D465}' +
          '\u{1D47F}\u{1D499}\u{1D4B3}\u{1D4CD}\u{1D4E7}\u{1D501}\u{1D51B}\u{1D535}' +
          '\u{1D54F}\u{1D569}\u{1D583}\u{1D59D}\u{1D5B7}\u{1D5D1}\u{1D5EB}\u{1D605}' +
          '\u{1D61F}\u{1D639}\u{1D653}\u{1D66D}\u{1D687}\u{1D6A1}\u{1D6BE}\u{1D6D8}' +
          '\u{1D6F8}\u{1D712}\u{1D732}\u{1D74C}\u{1D76C}\u{1D786}\u{1D7A6}\u{1D7C0}' +
          '\u{1DF3D}\u{1DF54}\u{1E043}\u{1E061}\u{1F127}\u{1F147}\u{1F167}\u{1F187}' +
          '\u{1F1FD}',
      't':
          '\u{162}\u{163}\u{164}\u{165}\u{166}\u{167}\u{1AB}\u{1AC}\u{1AD}\u{1AE}' +
          '\u{21A}\u{21B}\u{236}\u{23E}\u{287}\u{288}\u{3A4}\u{3C4}\u{422}\u{442}' +
          '\u{4AC}\u{4AD}\u{7E0}\u{13A2}\u{13BF}\u{1D1B}\u{1D40}\u{1D57}\u{1D75}' +
          '\u{1DB5}\u{1E6A}\u{1E6B}\u{1E6C}\u{1E6D}\u{1E6E}\u{1E6F}\u{1E70}\u{1E71}' +
          '\u{1E97}\u{209C}\u{20AE}\u{22A4}\u{2361}\u{24AF}\u{24C9}\u{24E3}\u{27D9}' +
          '\u{2C66}\u{2CA6}\u{2CA7}\u{3112}\u{4E05}\u{A4D4}\u{A50B}\u{A68C}\u{A68D}' +
          '\u{AB72}\u{10297}\u{102B1}\u{10315}\u{107AF}\u{118BC}\u{16F0A}\u{1CCE9}' +
          '\u{1D373}\u{1D413}\u{1D42D}\u{1D447}\u{1D461}\u{1D47B}\u{1D495}\u{1D4AF}' +
          '\u{1D4C9}\u{1D4E3}\u{1D4FD}\u{1D517}\u{1D531}\u{1D54B}\u{1D565}\u{1D57F}' +
          '\u{1D599}\u{1D5B3}\u{1D5CD}\u{1D5E7}\u{1D601}\u{1D61B}\u{1D635}\u{1D64F}' +
          '\u{1D669}\u{1D683}\u{1D69D}\u{1D6BB}\u{1D6D5}\u{1D6F5}\u{1D70F}\u{1D72F}' +
          '\u{1D749}\u{1D769}\u{1D783}\u{1D7A3}\u{1D7BD}\u{1DF09}\u{1DF2A}\u{1E040}' +
          '\u{1F123}\u{1F143}\u{1F163}\u{1F183}\u{1F1F9}\u{1F768}',
      'y':
          '\u{A5}\u{DD}\u{FD}\u{FF}\u{176}\u{177}\u{178}\u{1B3}\u{1B4}\u{232}' +
          '\u{233}\u{24E}\u{24F}\u{263}\u{28E}\u{28F}\u{2B8}\u{2E0}\u{38E}\u{3A5}' +
          '\u{3A8}\u{3AB}\u{3B3}\u{3D2}\u{3D3}\u{3D4}\u{40E}\u{423}\u{443}\u{45E}' +
          '\u{470}\u{4AE}\u{4AF}\u{4B0}\u{4B1}\u{4EE}\u{4EF}\u{4F0}\u{4F1}\u{4F2}' +
          '\u{4F3}\u{7CC}\u{10E7}\u{13A9}\u{13BD}\u{16D8}\u{1D5E}\u{1D67}\u{1D8C}' +
          '\u{1E8E}\u{1E8F}\u{1E99}\u{1EF2}\u{1EF3}\u{1EF4}\u{1EF5}\u{1EF6}\u{1EF7}' +
          '\u{1EF8}\u{1EF9}\u{1EFE}\u{1EFF}\u{1F59}\u{1F5B}\u{1F5D}\u{1F5F}\u{1FE8}' +
          '\u{1FE9}\u{1FEA}\u{1FEB}\u{213D}\u{24B4}\u{24CE}\u{24E8}\u{2CA8}\u{2CA9}' +
          '\u{2CAE}\u{311A}\u{4E2B}\u{A4EC}\u{A6B2}\u{AB5A}\u{FFE5}\u{102B2}' +
          '\u{102B5}\u{104D1}\u{107A0}\u{107B2}\u{10C20}\u{118A4}\u{118C4}\u{118DC}' +
          '\u{16F43}\u{1CCEE}\u{1D418}\u{1D432}\u{1D44C}\u{1D466}\u{1D480}\u{1D49A}' +
          '\u{1D4B4}\u{1D4CE}\u{1D4E8}\u{1D502}\u{1D51C}\u{1D536}\u{1D550}\u{1D56A}' +
          '\u{1D584}\u{1D59E}\u{1D5B8}\u{1D5D2}\u{1D5EC}\u{1D606}\u{1D620}\u{1D63A}' +
          '\u{1D654}\u{1D66E}\u{1D688}\u{1D6A2}\u{1D6BC}\u{1D6BF}\u{1D6C4}\u{1D6F6}' +
          '\u{1D6F9}\u{1D6FE}\u{1D730}\u{1D733}\u{1D738}\u{1D76A}\u{1D76D}\u{1D772}' +
          '\u{1D7A4}\u{1D7A7}\u{1D7AC}\u{1DF31}\u{1DF55}\u{1E041}\u{1E04F}\u{1E05F}' +
          '\u{1E06D}\u{1F128}\u{1F148}\u{1F168}\u{1F188}\u{1F1FE}',
    };
    const Map<String, String> templates = <String, String>{
      'g': 'gemini',
      'e': 'gemini',
      'm': 'gemini',
      'i': 'gemini',
      'n': 'gemini',
      'p': 'perplexity',
      'r': 'perplexity',
      'l': 'perplexity',
      'x': 'perplexity',
      't': 'perplexity',
      'y': 'perplexity',
    };
    matrix.forEach((String letter, String runes) {
      final String template = templates[letter]!;
      final int pos = template.indexOf(letter);
      for (final int rune in runes.runes) {
        final String word = template.substring(0, pos) +
            String.fromCharCode(rune) +
            template.substring(pos + 1);
        expect(isBodyUnsupportedSlug(word), isTrue,
            reason: '$letter U+${rune.toRadixString(16)} $word');
        expect(canGenerateConnectCodeFor(name: word), isFalse,
            reason: word);
      }
    });
    // rn 组合矩阵: rn 变体 (含希腊 eta/划线 r/eng) 充 m 位,
    // 与 i/l/1/竖线变体双替换组合。
    const List<String> rnVariants = <String>[
      'rn', 'RN', 'r\u03B7', '\u024Dn', 'r\u014B', '\uA7A7n',
      'r\u1DB0', '\u0280n',
    ];
    const List<String> iVariants = <String>[
      'i', 'I', 'l', '1', '|', '\u00A6', '\uFF5C', '\u2758',
      '\u0456', '\u03B9',
    ];
    for (final String rn in rnVariants) {
      expect(isBodyUnsupportedSlug('Ge${rn}ini'), isTrue, reason: rn);
      for (final String i in iVariants) {
        expect(isBodyUnsupportedSlug('Ge${rn}${i}n${i}'), isTrue,
            reason: '$rn $i');
        expect(isBodyUnsupportedSlug('perp${i}ex${i}ty'), isTrue,
            reason: i);
      }
    }
    // 合法名字在矩阵下仍放行。
    for (final String ok in <String>[
      'Ernest', 'Gernot', 'S\u00F8ren', '\u0141ukasz', 'Caf\u00E9',
      '\u0395\u03BB\u03AD\u03BD\u03B7', // Ελένη
    ]) {
      expect(isBodyUnsupportedSlug(ok), isFalse, reason: ok);
      expect(canGenerateConnectCodeFor(name: ok), isTrue, reason: ok);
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
