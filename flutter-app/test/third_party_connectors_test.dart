import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/connectable_agents.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:octopus/pages/third_party_connectors_section.dart';

class _MemorySecretStore implements SecretStore {
  final Map<String, String> values = <String, String>{};

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async {
    values[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    values.remove(key);
  }

  @override
  Future<List<String>> keys() async => values.keys.toList();
}


/// 官方校验的假 HTTP 层: 按 host+path 脚本化响应, 记录请求
/// (方法/地址/头), 断言校验打的是官方端点且密钥只进该进的地方。
class _ScriptedAdapter implements HttpClientAdapter {
  _ScriptedAdapter(this.routes);

  /// key = host + path, value = (状态码, 响应体); 体可以是
  /// Map/List/String, 测 200 身份未确认的各种形状。
  final Map<String, (int, Object?)> routes;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final (int, Object?) route =
        routes['${options.uri.host}${options.uri.path}'] ??
        (404, <String, Object?>{});
    final Object? body = route.$2;
    return ResponseBody.fromString(
      body is String ? body : jsonEncode(body),
      route.$1,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[
          body is String ? 'text/html' : Headers.jsonContentType,
        ],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}
ThirdPartyVerifiedAccount _v(
  String? label, [
  List<String> identities = const <String>[],
]) => ThirdPartyVerifiedAccount(label: label, identities: identities);


/// 记录请求并按脚本回 JSON 的假适配器 (校验官方接口形状, 不联网)。
class _RecordingAdapter implements HttpClientAdapter {
  _RecordingAdapter(this.responder);

  final ({int status, Object? body}) Function(RequestOptions options)
      responder;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final ({int status, Object? body}) r = responder(options);
    return ResponseBody.fromString(
      jsonEncode(r.body),
      r.status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Dio _scriptedDio(_ScriptedAdapter adapter) {
  return Dio(
    BaseOptions(validateStatus: (int? status) => status != null),
  )..httpClientAdapter = adapter;
}

/// 原始响应体假适配器 (XML / 重复键 / 深嵌套 JSON 等真实解码
/// 路径探针用, 不联网)。
class _RawAdapter implements HttpClientAdapter {
  _RawAdapter(this.responder);

  final ({int status, String body, String contentType}) Function(
    RequestOptions options,
  ) responder;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    final ({int status, String body, String contentType}) r =
        responder(options);
    return ResponseBody.fromString(
      r.body,
      r.status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[r.contentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Dio _dioWith(HttpClientAdapter adapter) =>
    Dio(BaseOptions(validateStatus: (int? status) => status != null))
      ..httpClientAdapter = adapter;

void main() {
  group('目录', () {
    test('目录: 旧 6 家 + 通讯 7 家 + 第 2/3/4/5/6 批共 52 家, 模型 API 真连, 社交/Canva/Runway/Suno 即将支持', () {
      final Map<String, ThirdPartyConnectorDef> byId =
          <String, ThirdPartyConnectorDef>{
        for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog)
          def.id: def,
      };
      expect(byId['github']!.canConnect, isTrue);
      expect(byId['crosswalk']!.canConnect, isTrue);
      expect(byId['google-workspace']!.canConnect, isTrue);
      expect(byId['notion']!.canConnect, isTrue);
      expect(byId['slack']!.canConnect, isTrue);
      // agent 产品不在连接器目录: Gemini/Antigravity/Manus/Cue 移到
      // Agents 页「可连接的 agent」入口。连接器页只留第三方应用。
      expect(byId.keys.toSet(), <String>{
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
        // 第 4 批: 数据与支付。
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
      });
      expect(thirdPartyConnectorCatalog.length, 52);
      // 构造级目录扫描 (wuse #317 R1 根治): 每 def 单 id 且
      // 全目录 id 无重复, 通讯 7 + 第 3 批 7 + 第 4 批 7
      // 三批并集逐项在场 (防合并时 def 边界丢失/整批掉队)。
      final List<String> catalogIds = <String>[
        for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog)
          def.id,
      ];
      expect(catalogIds.toSet().length, catalogIds.length);
      expect(
        catalogIds.toSet(),
        containsAll(<String>[
          'discord', 'telegram', 'whatsapp', 'zoom',
          'microsoft-365', 'outlook', 'microsoft-teams',
          'salesforce', 'hubspot', 'vercel', 'aws', 'azure',
          'gcp', 'sentry',
          'postgresql', 'mongodb', 'supabase', 'firebase',
          'stripe', 'shopify', 'paypal',
        ]),
      );
      // 通讯类第 1 批: 全部官方路真连, 无即将支持占位;
      for (final String id in <String>[
        'discord',
        'telegram',
        'whatsapp',
        'zoom',
        'microsoft-365',
        'outlook',
        'microsoft-teams',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
      }
      expect(byId['discord']!.keyHelp, contains('discord.com/developers'));
      expect(byId['discord']!.keyHelp, contains('不要粘贴个人账号 token'));
      expect(byId['telegram']!.keyHelp, contains('@BotFather'));
      expect(byId['telegram']!.keyHelp, contains('连的是 Bot 不是个人账号'));
      expect(byId['whatsapp']!.keyHelp, contains('Meta 官方 WhatsApp Cloud API'));
      expect(byId['whatsapp']!.keyHelp, contains('不是个人 WhatsApp'));
      expect(
        byId['whatsapp']!.keyHint,
        'phone_number_id:access_token',
      );
      expect(byId['zoom']!.keyHelp, contains('marketplace.zoom.us'));
      expect(byId['zoom']!.keyHelp, contains('user:read:admin'));
      expect(byId['zoom']!.keyHelp, contains('user:read:user'));
      expect(byId['microsoft-365']!.keyHelp, contains('User.Read'));
      // B3: 探针只证明 Mail.ReadBasic, 文案不宣称能读正文。
      expect(byId['outlook']!.keyHint, contains('Mail.ReadBasic'));
      expect(byId['outlook']!.keyHelp, contains('Mail.ReadBasic'));
      expect(byId['outlook']!.keyHelp, contains('不证明能读邮件正文'));
      expect(byId['microsoft-teams']!.keyHelp, contains('Team.ReadBasic.All'));
      expect(byId['microsoft-teams']!.keyHelp, contains('工作/学校账号'));
      // 第6批模型 API: 只是模型凭据, 不是 agent 本体, 可真连校验。
      for (final String id in <String>[
        'openai-api',
        'anthropic-api',
        'grok-api',
        'perplexity-api',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.description, contains('非 agent 本体'), reason: id);
        expect(byId[id]!.keyHelp, contains('不带历史会话与任务'), reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
      }
      // YouTube 复用 Google 官方 OAuth 只读登录。
      expect(byId['youtube']!.canConnect, isTrue);
      expect(byId['youtube']!.googleSignIn, isTrue);
      expect(byId['youtube']!.googleScope, contains('youtube.readonly'));
      expect(byId['youtube']!.googleScope, isNot(contains('gmail')));
      // 社交无官方自带密钥直连路: comingSoon + 官方 OAuth 标注。
      for (final String id in <String>[
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
      ]) {
        expect(byId[id]!.canConnect, isFalse, reason: id);
        expect(byId[id]!.authKind, ThirdPartyAuthKind.comingSoon, reason: id);
        expect(byId[id]!.description, contains('官方 OAuth'), reason: id);
        expect(byId[id]!.keyHelp, contains('不接受粘贴账号密码'), reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
      }
      for (final String id in <String>[
        'postgresql',
        'mongodb',
        'supabase',
        'firebase',
        'stripe',
        'shopify',
        'paypal',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
        expect(byId[id]!.keyHelp, contains('只做连接与账号状态'), reason: id);
      }
      expect(byId['stripe']!.keyHelp, contains('rk_'));
      expect(byId['shopify']!.keyHelp, contains('myshopify.com|shpat_'));
      expect(byId['paypal']!.keyHelp, contains('live|'));
      expect(byId['supabase']!.keyHelp, contains('sbp_'));
      expect(byId['mongodb']!.keyHelp, contains('mongodb+srv:// 暂不支持'));
      // 第 2 批协作: 官方 API + 自带令牌可真连; Canva 官方只走
      // OAuth 且需注册应用, 无个人密钥路, 标即将支持不收密钥。
      for (final String id in <String>[
        'dropbox',
        'airtable',
        'jira',
        'linear',
        'asana',
        'trello',
        'gitlab',
        'figma',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
      }
      expect(byId['canva']!.canConnect, isFalse);
      expect(byId['canva']!.authKind, ThirdPartyAuthKind.comingSoon);
      expect(byId['canva']!.logoAsset, isNotNull);
      expect(byId['canva']!.keyHelp, contains('OAuth'));
      expect(byId['canva']!.keyHelp, contains('client secret'));
      // 第 3 批 CRM/云/DevOps: 官方 API 可真连, 无官方合规
      for (final String id in <String>[
        'salesforce',
        'hubspot',
        'vercel',
        'aws',
        'azure',
        'gcp',
        'sentry',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
      }
      expect(byId['gcp']!.keyHelp, contains('不要粘贴服务账号 JSON'));
      expect(byId['aws']!.keyHelp, contains('access_key_id'));
      expect(byId['azure']!.keyHelp, contains('subscription_id'));
      expect(byId['salesforce']!.keyHelp, contains('instance_url'));
      // 第 5 批 AI 媒体: 四家官方 API 可真连; Suno 无官方公开
      // API 占位, Runway 官方无稳定账号 id 占位 (额度不当身份)。
      for (final String id in <String>[
        'elevenlabs',
        'kling',
        'replicate',
        'hugging-face',
      ]) {
        expect(byId[id]!.canConnect, isTrue, reason: id);
        expect(byId[id]!.keyHelp, contains('加密存入云端 Hub 密钥库'), reason: id);
        expect(byId[id]!.logoAsset, isNotNull, reason: id);
      }
      expect(byId['runway']!.canConnect, isFalse);
      expect(byId['runway']!.authKind, ThirdPartyAuthKind.comingSoon);
      expect(byId['runway']!.logoAsset, isNotNull);
      expect(byId['runway']!.keyHelp, contains('稳定账号标识'));
      expect(byId['suno']!.canConnect, isFalse);
      expect(byId['suno']!.authKind, ThirdPartyAuthKind.comingSoon);
      expect(byId['suno']!.logoAsset, isNotNull);
      expect(byId['suno']!.keyHelp, contains('platform.suno.com'));
      expect(byId['suno']!.keyHelp, contains('不接非官方逆向接口'));
      expect(byId['kling']!.keyHint, 'AccessKey:SecretKey');
      expect(byId['dropbox']!.keyHelp, contains('developers/apps'));
      expect(byId['airtable']!.keyHelp, contains('create/tokens'));
      expect(byId['jira']!.keyHelp, contains('atlassian.net|'));
      expect(byId['linear']!.keyHelp, contains('Security & access'));
      expect(byId['asana']!.keyHelp, contains('Manage Developer Apps'));
      expect(byId['trello']!.keyHelp, contains('API Key|Token'));
      expect(byId['gitlab']!.keyHelp, contains('personal_access_tokens'));
      expect(byId['figma']!.keyHelp, contains('Personal access tokens'));
      // Gmail: 网页 OAuth 一键登录 + 官方 logo + 只读明示。
      expect(byId['gmail']!.googleSignIn, isTrue);
      expect(byId['gmail']!.googleScope, contains('gmail.readonly'));
      expect(byId['gmail']!.googleScope, isNot(contains('drive')));
      expect(byId['gmail']!.logoAsset, 'assets/connectors/logo-gmail.png');
      expect(byId['gmail']!.keyHelp, contains('只申请 Gmail 只读'));
      expect(byId['gmail']!.keyHelp, contains('agent 还不能经 Octopus 读邮件'));
      for (final String agentId in <String>[
        'gemini',
        'antigravity',
        'manus',
        'cue',
      ]) {
        expect(byId.containsKey(agentId), isFalse, reason: agentId);
        expect(connectableAgentById(agentId), isNotNull, reason: agentId);
      }
      // Gemini API 密钥旧定义只留已存密钥清理, 不进目录, 不是本体连接。
      expect(geminiApiKeyDef.canConnect, isTrue);
      expect(geminiApiKeyDef.labelIsIdentity, isFalse);
      expect(byId['youtube']!.labelIsIdentity, isFalse);
      expect(geminiApiKeyDef.logoAsset, 'assets/vendor/logo-gemini.png');
      expect(byId['google-workspace']!.canConnect, isTrue);
      expect(byId['notion']!.canConnect, isTrue);
      expect(byId['slack']!.canConnect, isTrue);
      expect(byId['notion']!.keyHelp, contains('my-integrations'));
      expect(byId['slack']!.keyHelp, contains('api.slack.com/apps'));
      expect(byId['google-workspace']!.keyHelp, contains('OAuth'));
    });
  });

  test('已移除连接器的本机残留密钥被清理', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.magpie.accounts'] =
        '[{"id":"acct-1","label":"3 个模型"}]';
    secrets.values['third_party_connector.magpie.account.acct-1.key'] = 'k1';
    secrets.values['third_party_connector.magpie.key'] = 'legacy-k';
    secrets.values['third_party_connector.magpie.base_url'] =
        'http://127.0.0.1:8321';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
    );
    final List<ThirdPartyConnection> list = await store.listConnections();
    expect(list.map((c) => c.def.id), isNot(contains('magpie')));
    expect(
      secrets.values.keys.where((k) => k.contains('magpie')),
      isEmpty,
    );
  });

  test('已移除连接器索引损坏时孤儿密钥也被清理', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.magpie.accounts'] = '[{"id":';
    secrets.values['third_party_connector.magpie.account.acct-1.key'] = 'k1';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
    );
    await store.listConnections();
    expect(
      secrets.values.keys.where((k) => k.contains('magpie')),
      isEmpty,
    );
  });

  group('连接与断开', () {
    test('校验通过才落盘, 状态可见, 断开删密钥', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(
              label: def.id == 'crosswalk' ? 'fleet-room' : null,
            ),
      );
      final ThirdPartyConnectorDef crosswalk = thirdPartyDefById('crosswalk')!;

      List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'crosswalk').connected,
        isFalse,
      );

      final ThirdPartyConnection connected = await store.connect(
        crosswalk,
        '  test-key-123  ',
      );
      expect(connected.connected, isTrue);
      expect(connected.accountLabel, 'fleet-room');
      expect(await store.readKey('crosswalk'), 'test-key-123');

      list = await store.listConnections();
      final ThirdPartyConnection shown = list.firstWhere(
        (c) => c.def.id == 'crosswalk',
      );
      expect(shown.connected, isTrue);
      expect(shown.accountLabel, 'fleet-room');
      expect(shown.connectedAt, isNotNull);

      await store.disconnect(crosswalk);
      expect(await store.readKey('crosswalk'), isNull);
      expect(
        secrets.values.keys.where((k) => k.contains('crosswalk')),
        isEmpty,
      );
      list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'crosswalk').connected,
        isFalse,
      );
    });

    test('校验失败不保存密钥, 报错不带密钥', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async {
          throw const ThirdPartyConnectException('Crosswalk 拒绝了这个密钥');
        },
      );
      await expectLater(
        store.connect(thirdPartyDefById('crosswalk')!, 'secret-xyz'),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('secret-xyz')),
          ),
        ),
      );
      expect(secrets.values, isEmpty);
    });

    test('空密钥拒绝连接', () async {
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: _MemorySecretStore(),
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(),
      );
      await expectLater(
        store.connect(thirdPartyDefById('github')!, '   '),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });

    test('同一连接器多账号: 第二个不覆盖第一个, 独立断开', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final Map<String, String> labels = <String, String>{
        'key-a': 'octo-a',
        'key-b': 'octo-b',
        'key-a2': 'octo-a',
      };
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(label: labels[key]),
      );
      final ThirdPartyConnectorDef github = thirdPartyDefById('github')!;
      await store.connect(github, 'key-a');
      ThirdPartyConnection conn = await store.connect(github, 'key-b');
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts.map((a) => a.accountLabel),
        containsAll(<String>['octo-a', 'octo-b']),
      );
      final String idA =
          conn.accounts.firstWhere((a) => a.accountLabel == 'octo-a').accountId;
      final String idB =
          conn.accounts.firstWhere((a) => a.accountLabel == 'octo-b').accountId;
      expect(await store.readKey('github', accountId: idA), 'key-a');
      expect(await store.readKey('github', accountId: idB), 'key-b');

      // 同一账号重连只更新自己的密钥, 不新增条目。
      conn = await store.connect(github, 'key-a2');
      expect(conn.accounts.length, 2);
      expect(await store.readKey('github', accountId: idA), 'key-a2');
      expect(await store.readKey('github', accountId: idB), 'key-b');

      // 独立断开一个, 另一个还在。
      await store.disconnectAccount(github, idA);
      final List<ThirdPartyConnection> list = await store.listConnections();
      final ThirdPartyConnection shown =
          list.firstWhere((c) => c.def.id == 'github');
      expect(shown.accounts.single.accountLabel, 'octo-b');
      expect(await store.readKey('github', accountId: idA), isNull);
      expect(await store.readKey('github'), 'key-b');
    });

    test('旧单账号记录迁移为一个账号, 再连第二个不丢旧的', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.github.key'] = 'legacy-key';
      secrets.values['third_party_connector.github.label'] = 'old-octo';
      secrets.values['third_party_connector.github.connected_at'] =
          DateTime.now().toIso8601String();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(label: 'new-octo'),
      );
      List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list
            .firstWhere((c) => c.def.id == 'github')
            .accounts
            .single
            .accountLabel,
        'old-octo',
      );
      expect(await store.readKey('github'), 'legacy-key');
      final ThirdPartyConnection conn =
          await store.connect(thirdPartyDefById('github')!, 'new-key');
      expect(conn.accounts.length, 2);
      expect(await store.readKey('github', accountId: 'legacy'), 'legacy-key');
      list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'github').accounts.length,
        2,
      );
    });
  });

  test('模型 API 多账号: 同模型数不同密钥不覆盖, 同密钥模型数变化不重复 (F1)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, String> labels = <String, String>{
      'key-a': '可用模型 3 个',
      'key-b': '可用模型 3 个',
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v(labels[key]),
    );
    final ThirdPartyConnectorDef openai = thirdPartyDefById('openai-api')!;
    await store.connect(openai, 'key-a');
    ThirdPartyConnection conn = await store.connect(openai, 'key-b');
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('openai-api', accountId: ids[0]),
        await store.readKey('openai-api', accountId: ids[1]),
      ],
      containsAll(<String>['key-a', 'key-b']),
    );
    labels['key-a'] = '可用模型 5 个';
    conn = await store.connect(openai, 'key-a');
    expect(conn.accounts.length, 2);
    expect(
      conn.accounts.map((a) => a.accountLabel),
      containsAll(<String>['可用模型 5 个', '可用模型 3 个']),
    );
  });

  test('YouTube 一键登录: 无 readonly scope 或校验失败零落盘 (F2)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    bool failVerify = false;
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async {
        if (failVerify) {
          throw const ThirdPartyConnectException('校验失败');
        }
        return _v('My Channel', <String>['youtube-channel:UC-mine']);
      },
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    await expectLater(
      store.connectGoogleTokens(
        youtube,
        accessToken: 'tok',
        secretValue: 'bundle',
        label: 'a@example.com',
        grantedScope: 'openid email profile',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
    failVerify = true;
    await expectLater(
      store.connectGoogleTokens(
        youtube,
        accessToken: 'tok',
        secretValue: 'bundle',
        label: 'a@example.com',
        grantedScope:
            'openid https://www.googleapis.com/auth/youtube.readonly',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
    failVerify = false;
    final ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok',
      secretValue: 'bundle',
      label: 'a@example.com',
      grantedScope:
          'openid https://www.googleapis.com/auth/youtube.readonly',
    );
    expect(conn.connected, isTrue);
    expect(conn.accountLabel, 'a@example.com');
  });

  test('YouTube 粘贴去重认频道 id: 同名不同账号不覆盖, 改名不重复 (F1-a)',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-acct1': _v('Same Name', <String>['youtube-channel:UC-1']),
      'tok-acct2': _v('Same Name', <String>['youtube-channel:UC-2']),
      'tok-acct1-new': _v('Renamed', <String>['youtube-channel:UC-1']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    await store.connect(youtube, 'tok-acct1');
    ThirdPartyConnection conn = await store.connect(youtube, 'tok-acct2');
    // A7: 同名不同频道双存, 第一把令牌不被静默覆盖。
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((ThirdPartyAccount a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('youtube', accountId: ids[0]),
        await store.readKey('youtube', accountId: ids[1]),
      ],
      containsAll(<String>['tok-acct1', 'tok-acct2']),
    );
    // A7b: 同频道改名 + 令牌轮换只更新自己, 不新增死条目。
    conn = await store.connect(youtube, 'tok-acct1-new');
    expect(conn.accounts.length, 2);
    final ThirdPartyAccount renamed = conn.accounts.firstWhere(
      (ThirdPartyAccount a) =>
          a.identities.contains('youtube-channel:UC-1'),
    );
    expect(renamed.accountLabel, 'Renamed');
    expect(
      await store.readKey('youtube', accountId: renamed.accountId),
      'tok-acct1-new',
    );
  });

  test('YouTube 一键 email 为空认频道 id: 同名不同账号不覆盖 (F1-a A7c)',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-1': _v('Same Name', <String>['youtube-channel:UC-1']),
      'tok-2': _v('Same Name', <String>['youtube-channel:UC-2']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    const String scope =
        'openid https://www.googleapis.com/auth/youtube.readonly';
    await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-1',
      secretValue: 'bundle1',
      label: null,
      grantedScope: scope,
    );
    final ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-2',
      secretValue: 'bundle2',
      label: '',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 2);
    final List<String> ids =
        conn.accounts.map((ThirdPartyAccount a) => a.accountId).toList();
    expect(
      <String?>[
        await store.readKey('youtube', accountId: ids[0]),
        await store.readKey('youtube', accountId: ids[1]),
      ],
      containsAll(<String>['bundle1', 'bundle2']),
    );
  });

  test('YouTube 旧条目无身份: 同令牌重连回填频道 id, 身份定不了新增不覆盖',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    // 旧粘贴条目: 只有频道名 label, 无 identities。
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-old","label":"Old Name"}]';
    secrets.values['third_party_connector.youtube.account.acct-old.key'] =
        'tok-old';
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-old': _v('Old Name', <String>['youtube-channel:UC-old']),
      'tok-unknown': _v('Old Name'),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    ThirdPartyConnection conn = await store.connect(youtube, 'tok-old');
    expect(conn.accounts.length, 1);
    expect(
      conn.accounts.single.identities,
      contains('youtube-channel:UC-old'),
    );
    // 身份定不了 (无频道 id) 且令牌不同: 新增, 不覆盖旧条目。
    conn = await store.connect(youtube, 'tok-unknown');
    expect(conn.accounts.length, 2);
    expect(
      await store.readKey('youtube', accountId: 'acct-old'),
      'tok-old',
    );
  });

  test('YouTube 旧一键 email 条目回填频道 id, 跨路同频道合并 (m4)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-old","label":"a@example.com"}]';
    secrets.values['third_party_connector.youtube.account.acct-old.key'] =
        'bundle-old';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v('My Channel', <String>['youtube-channel:UC-1']),
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok',
      secretValue: 'bundle-new',
      label: 'a@example.com',
      grantedScope:
          'openid https://www.googleapis.com/auth/youtube.readonly',
    );
    expect(conn.accounts.length, 1);
    expect(
      conn.accounts.single.identities,
      containsAll(<String>[
        'email:a@example.com',
        'youtube-channel:UC-1',
      ]),
    );
    // 粘贴路同频道再连: 按频道 id 合并, 不跨路重复。
    conn = await store.connect(youtube, 'tok-paste');
    expect(conn.accounts.length, 1);
    expect(await store.readKey('youtube'), 'tok-paste');
  });

  test('YouTube 同邮箱不同频道一键双存双保, 邮箱不越频道冲突 (A18)',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-1': _v('Brand One', <String>['youtube-channel:UC-1']),
      'tok-2': _v('Brand Two', <String>['youtube-channel:UC-2']),
      'tok-1b': _v('Brand One', <String>['youtube-channel:UC-1']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    const String scope =
        'openid https://www.googleapis.com/auth/youtube.readonly';
    Future<ThirdPartyConnection> oneClick(String tok, String bundle) =>
        store.connectGoogleTokens(
          youtube,
          accessToken: tok,
          secretValue: bundle,
          label: 'a@example.com',
          grantedScope: scope,
        );
    await oneClick('tok-1', 'bundle-brand1');
    ThirdPartyConnection conn = await oneClick('tok-2', 'bundle-brand2');
    // A18: 同一 Google 邮箱下两个品牌频道是两个条目,
    // 第一把令牌包不被邮箱相交静默覆盖。
    expect(conn.accounts.length, 2);
    final ThirdPartyAccount brand1 = conn.accounts.firstWhere(
      (ThirdPartyAccount a) =>
          a.identities.contains('youtube-channel:UC-1'),
    );
    final ThirdPartyAccount brand2 = conn.accounts.firstWhere(
      (ThirdPartyAccount a) =>
          a.identities.contains('youtube-channel:UC-2'),
    );
    expect(
      brand1.identities,
      isNot(contains('youtube-channel:UC-2')),
    );
    expect(
      brand2.identities,
      isNot(contains('youtube-channel:UC-1')),
    );
    expect(
      await store.readKey('youtube', accountId: brand1.accountId),
      'bundle-brand1',
    );
    expect(
      await store.readKey('youtube', accountId: brand2.accountId),
      'bundle-brand2',
    );
    // UC-1 重连只更新自己, 不累积冲突频道 id, UC-2 不受影响。
    conn = await oneClick('tok-1b', 'bundle-brand1b');
    expect(conn.accounts.length, 2);
    expect(
      await store.readKey('youtube', accountId: brand1.accountId),
      'bundle-brand1b',
    );
    expect(
      await store.readKey('youtube', accountId: brand2.accountId),
      'bundle-brand2',
    );
  });

  test('YouTube 粘贴 UC-1 后一键 UC-2 同邮箱不合并 (A19)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-1': _v('Brand One', <String>['youtube-channel:UC-1']),
      'tok-2': _v('Brand Two', <String>['youtube-channel:UC-2']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    await store.connect(youtube, 'tok-1');
    final ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-2',
      secretValue: 'bundle-brand2',
      label: 'a@example.com',
      grantedScope:
          'openid https://www.googleapis.com/auth/youtube.readonly',
    );
    expect(conn.accounts.length, 2);
    expect(
      conn.accounts.map((ThirdPartyAccount a) => a.accountId).toSet().length,
      2,
    );
  });

  test('YouTube 频道未知邮箱命中双频道不猜合并, 后续只更新认准频道',
      () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-1","label":"a@example.com",'
        '"identities":["youtube-channel:UC-1","email:a@example.com"]},'
        '{"id":"acct-2","label":"a@example.com",'
        '"identities":["youtube-channel:UC-2","email:a@example.com"]}]';
    secrets.values['third_party_connector.youtube.account.acct-1.key'] =
        'bundle-1';
    secrets.values['third_party_connector.youtube.account.acct-2.key'] =
        'bundle-2';
    ThirdPartyVerifiedAccount verified = _v('Unknown Channel');
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async => verified,
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    const String scope =
        'openid https://www.googleapis.com/auth/youtube.readonly';
    // 频道定不了时邮箱同时命中 UC-1/UC-2: 不猜, 新增条目,
    // 两把令牌包都保住。
    ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-x',
      secretValue: 'bundle-x',
      label: 'a@example.com',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 3);
    expect(await store.readKey('youtube', accountId: 'acct-1'), 'bundle-1');
    expect(await store.readKey('youtube', accountId: 'acct-2'), 'bundle-2');
    // 之后 UC-1 一键: 只更新 UC-1; 邮箱条目到底是哪个频道
    // 定不了 (同邮箱另有 UC-2), 不猜合并, 三把令牌都保住。
    verified = _v('Brand One', <String>['youtube-channel:UC-1']);
    conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-1',
      secretValue: 'bundle-1b',
      label: 'a@example.com',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 3);
    expect(await store.readKey('youtube', accountId: 'acct-1'), 'bundle-1b');
    expect(await store.readKey('youtube', accountId: 'acct-2'), 'bundle-2');
    expect(
      conn.accounts
          .firstWhere(
            (ThirdPartyAccount a) =>
                a.identities.contains('youtube-channel:UC-1'),
          )
          .identities,
      isNot(contains('youtube-channel:UC-2')),
    );
  });

  test('YouTube 冲突身份并集自愈 + 同密钥不越频道冲突', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    // 修复前 A18 攒下的冲突条目: 一条里累积 UC-1 与 UC-2。
    secrets.values['third_party_connector.youtube.accounts'] =
        '[{"id":"acct-old","label":"a@example.com",'
        '"identities":["youtube-channel:UC-1","email:a@example.com",'
        '"youtube-channel:UC-2"]}]';
    secrets.values['third_party_connector.youtube.account.acct-old.key'] =
        'bundle-old';
    final Map<String, ThirdPartyVerifiedAccount> byToken =
        <String, ThirdPartyVerifiedAccount>{
      'tok-1': _v('Brand One', <String>['youtube-channel:UC-1']),
      'tok-2': _v('Brand Two', <String>['youtube-channel:UC-2']),
    };
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          byToken[key],
    );
    final ThirdPartyConnectorDef youtube = thirdPartyDefById('youtube')!;
    const String scope =
        'openid https://www.googleapis.com/auth/youtube.readonly';
    ThirdPartyConnection conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-1',
      secretValue: 'bundle-1',
      label: 'a@example.com',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 1);
    expect(
      conn.accounts.single.identities,
      containsAll(<String>['youtube-channel:UC-1', 'email:a@example.com']),
    );
    expect(
      conn.accounts.single.identities,
      isNot(contains('youtube-channel:UC-2')),
    );
    // 同一把密钥字符串也不能越过频道冲突合并 UC-2。
    conn = await store.connectGoogleTokens(
      youtube,
      accessToken: 'tok-2',
      secretValue: 'bundle-1',
      label: 'a@example.com',
      grantedScope: scope,
    );
    expect(conn.accounts.length, 2);
  });

  test('身份规范化: 坏形状丢弃, 邮箱小写统一, 合法不误拦', () {
    expect(cleanThirdPartyIdentities(null), isEmpty);
    expect(cleanThirdPartyIdentities('email:a@example.com'), isEmpty);
    expect(
      cleanThirdPartyIdentities(<Object?>[
        'email:A@Example.COM',
        'email:a@example.com',
        'email:not-an-email',
        'email:a@b',
        'youtube-channel:UC-1',
        'youtube-channel: UC-2',
        'youtube-channel:UC\u200B3',
        'nocolon',
        ':UC-4',
        'youtube-channel:',
        42,
        <String>['email:b@example.com'],
        null,
      ]),
      <String>['email:a@example.com', 'youtube-channel:UC-1'],
    );
    // 频道 id 坏形状: 身份为空不猜, 合法 id 不误拦。
    for (final Object? badId in <Object?>[
      42,
      <String, String>{'id': 'UC-1'},
      '',
      '   ',
      'UC\u200B1',
      'UC 1',
    ]) {
      expect(
        youtubeVerifiedAccount(<String, Object?>{
          'items': <Object?>[
            <String, Object?>{'id': badId},
          ],
        }).identities,
        isEmpty,
        reason: '$badId',
      );
    }
    expect(
      youtubeVerifiedAccount(<String, Object?>{
        'items': <Object?>[
          <String, Object?>{'id': 'UC-1'},
        ],
      }).identities,
      <String>['youtube-channel:UC-1'],
    );
  });

  test('connectVerified 对 YouTube 抛错零落盘 (m1)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store =
        ThirdPartyConnectorStore(secrets: secrets);
    expect(
      () => store.connectVerified(
        thirdPartyDefById('youtube')!,
        'bundle',
        label: 'a@example.com',
      ),
      throwsA(isA<ThirdPartyConnectException>()),
    );
    expect(secrets.values, isEmpty);
  });

  test('已迁移空 label legacy 同密钥重连不重复 (F1-b)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    // 已迁移: 索引含 legacy 条目 (label 空), 密钥在 per-account
    // 槽, 旧单账号槽已清。
    secrets.values['third_party_connector.crosswalk.accounts'] =
        '[{"id":"legacy"}]';
    secrets.values['third_party_connector.crosswalk.account.legacy.key'] =
        'same-key';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async => _v(null),
    );
    final ThirdPartyConnection conn = await store.connect(
      thirdPartyDefById('crosswalk')!,
      'same-key',
    );
    expect(conn.accounts.length, 1);
    expect(conn.accounts.single.accountId, 'legacy');
    expect(await store.readKey('crosswalk'), 'same-key');
  });

  test('同密钥重复条目重连清理为一条 (m3)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    secrets.values['third_party_connector.openai-api.accounts'] =
        '[{"id":"acct-1","label":"可用模型 3 个"},'
        '{"id":"acct-2","label":"可用模型 3 个"}]';
    secrets.values['third_party_connector.openai-api.account.acct-1.key'] =
        'dup-key';
    secrets.values['third_party_connector.openai-api.account.acct-2.key'] =
        'dup-key';
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          _v('可用模型 5 个'),
    );
    final ThirdPartyConnection conn = await store.connect(
      thirdPartyDefById('openai-api')!,
      'dup-key',
    );
    expect(conn.accounts.length, 1);
    expect(conn.accounts.single.accountLabel, '可用模型 5 个');
    expect(
      secrets.values.keys.where(
        (String k) => k.contains('openai-api.account.'),
      ),
      hasLength(1),
    );
  });

  test('Gemini 移出目录后已存密钥仍读得回 (readKey 回退)', () async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          const ThirdPartyVerifiedIdentity(label: '可用模型 3 个'),
    );
    expect(thirdPartyDefById('gemini'), isNull);
    await store.connect(geminiApiKeyDef, 'gemini-test-key');
    expect(await store.readKey('gemini'), 'gemini-test-key');
    expect((await store.connectionFor(geminiApiKeyDef)).connected, isTrue);
    await store.disconnect(geminiApiKeyDef);
    expect(await store.readKey('gemini'), isNull);
  });

  group('Gemini 旧密钥清理: 索引损坏仍可达可删 (F1)', () {
    // 每种坏索引都种一把 per-account 密钥 + 旧单账号键: 清理判定
    // (hasStoredResidue) 必须为真, disconnect 后 gemini 键清零。
    final Map<String, String> corruptIndexes = <String, String>{
      '截断 JSON': '[{"id":"acct-1","label":"a"',
      '非 List 字符串': '"acct-1"',
      '非 List 数字': '123',
      '非 List 对象': '{"id":"acct-1"}',
      'List 全非 Map': '["x", 1, null]',
      '空 List 但有孤儿密钥': '[]',
    };
    corruptIndexes.forEach((String name, String rawIndex) {
      test(name, () async {
        final _MemorySecretStore secrets = _MemorySecretStore();
        secrets.values['third_party_connector.gemini.accounts'] = rawIndex;
        secrets.values['third_party_connector.gemini.account.acct-1.key'] =
            'orphan-key';
        secrets.values['third_party_connector.gemini.key'] = 'legacy-key';
        secrets.values['third_party_connector.gemini.label'] = 'old';
        final ThirdPartyConnectorStore store =
            ThirdPartyConnectorStore(secrets: secrets);
        final ThirdPartyConnection conn =
            await store.connectionFor(geminiApiKeyDef);
        expect(conn.connected, isFalse, reason: name);
        expect(conn.hasStoredResidue, isTrue, reason: name);
        await store.disconnect(geminiApiKeyDef);
        expect(
          secrets.values.keys.where((String k) => k.contains('gemini')),
          isEmpty,
          reason: name,
        );
        final ThirdPartyConnection after =
            await store.connectionFor(geminiApiKeyDef);
        expect(after.hasStoredResidue, isFalse, reason: name);
      });
    });

    test('List 含非 Map 但有有效账号: 已连接, disconnect 清零', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.gemini.accounts'] =
          '["x", {"id":"acct-1","label":"a"}, 1]';
      secrets.values['third_party_connector.gemini.account.acct-1.key'] = 'k1';
      secrets.values['third_party_connector.gemini.account.acct-9.key'] =
          'orphan';
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      final ThirdPartyConnection conn =
          await store.connectionFor(geminiApiKeyDef);
      expect(conn.connected, isTrue);
      expect(conn.accounts.single.accountId, 'acct-1');
      await store.disconnect(geminiApiKeyDef);
      expect(
        secrets.values.keys.where((String k) => k.contains('gemini')),
        isEmpty,
      );
    });

    test('无任何记录: 无残留, 清理区不显示', () async {
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: _MemorySecretStore());
      final ThirdPartyConnection conn =
          await store.connectionFor(geminiApiKeyDef);
      expect(conn.connected, isFalse);
      expect(conn.hasStoredResidue, isFalse);
    });
  });

  group('账号标识解析', () {
    test('GitHub login / Crosswalk 字段', () {
      expect(githubAccountLabel(<String, Object>{'login': 'octo'}), 'octo');
      expect(githubAccountLabel(<String, Object>{'id': 1}), isNull);
      expect(githubAccountLabel('nope'), isNull);
      expect(
        crosswalkAccountLabel(<String, Object>{'account': 'fleet'}),
        'fleet',
      );
      expect(
        crosswalkAccountLabel(<String, Object>{
          'user': <String, Object>{'name': 'zixwei'},
        }),
        'zixwei',
      );
      expect(crosswalkAccountLabel(<String, Object>{'text': 'hi'}), isNull);
    });

    test('Notion / Slack / Google 标识解析', () {
      expect(
        notionAccountLabel(<String, Object>{'name': 'Fleet Bot'}),
        'Fleet Bot',
      );
      expect(
        notionAccountLabel(<String, Object>{
          'bot': <String, Object>{'workspace_name': 'My WS'},
        }),
        'My WS',
      );
      expect(
        slackAccountLabel(<String, Object>{
          'ok': true,
          'team': 'Fleet',
          'user': 'octo',
        }),
        'Fleet · octo',
      );
      expect(
        slackAccountLabel(<String, Object>{'ok': false, 'error': 'x'}),
        isNull,
      );
      expect(
        googleAccountLabel(<String, Object>{'email': 'a@example.com'}),
        'a@example.com',
      );
    });

    test('通讯类标识解析 (Discord/Telegram/WhatsApp/Zoom/Microsoft)', () {
      expect(
        discordAccountLabel(<String, Object>{
          'id': '123456789',
          'username': 'fleetbot',
          'bot': true,
        }),
        'fleetbot',
      );
      // B1: 个人账号形状 (bot:false/缺失) 与 Bearer 前缀一律拒绝。
      expect(
        discordAccountLabel(<String, Object>{
          'id': '123456789',
          'username': 'realperson',
          'bot': false,
        }),
        isNull,
      );
      expect(
        discordAccountLabel(
            <String, Object>{'id': '123456789', 'username': 'realperson'}),
        isNull,
      );
      expect(discordAuthorization('tok'), 'Bot tok');
      expect(discordAuthorization('Bot tok'), 'Bot tok');
      expect(discordAuthorization('bot tok'), 'Bot tok');
      expect(discordAuthorization('Bot bot tok'), 'Bot tok');
      expect(
        () => discordAuthorization('Bot'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(normalizeBearerToken('Bearer'), '');
      expect(
        () => discordAuthorization('Bearer tok'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        () => discordAuthorization('bearer tok'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        telegramAccountLabel(<String, Object>{
          'ok': true,
          'result': <String, Object>{
            'id': 123456,
            'is_bot': true,
            'username': 'fleet_bot',
          },
        }),
        '@fleet_bot',
      );
      expect(
        telegramAccountLabel(<String, Object>{'ok': false}),
        isNull,
      );
      expect(
        whatsappAccountLabel(
          <String, Object>{
            'id': '1234567890',
            'verified_name': 'Fleet Shop',
            'display_phone_number': '+1 555-0100',
          },
          expectedPhoneNumberId: '1234567890',
        ),
        'Fleet Shop · +1 555-0100',
      );
      // 返回 id 与请求不一致 = 账号错绑, 拒绝。
      expect(
        whatsappAccountLabel(
          <String, Object>{
            'id': '9999999999',
            'display_phone_number': '+1 555-0100',
          },
          expectedPhoneNumberId: '1234567890',
        ),
        isNull,
      );
      expect(
        zoomAccountLabel(
            <String, Object>{'id': 'z1', 'email': 'a@example.com'}),
        'a@example.com',
      );
      // Zoom 只有 id 无 email 应成功, label 回退 id。
      expect(zoomAccountLabel(<String, Object>{'id': 'z1'}), 'z1');
      expect(
        microsoftAccountLabel(<String, Object?>{
          'id': 'u1',
          'mail': null,
          'userPrincipalName': 'a@contoso.com',
          'displayName': 'A',
        }),
        'a@contoso.com',
      );
    });

    test('WhatsApp 复合凭据解析: 数字 ID + 令牌, 格式不对拒绝', () {
      final ({String phoneNumberId, String accessToken})? parsed =
          parseWhatsAppCredential('1234567890:EAA-token');
      expect(parsed!.phoneNumberId, '1234567890');
      expect(parsed.accessToken, 'EAA-token');
      expect(parseWhatsAppCredential('EAA-token'), isNull);
      expect(parseWhatsAppCredential('abc:EAA-token'), isNull);
      expect(parseWhatsAppCredential('1234567890:'), isNull);
      expect(parseWhatsAppCredential(':EAA-token'), isNull);
      expect(
        parseWhatsAppCredential('1234567890:Bearer EAA-token')!.accessToken,
        'EAA-token',
      );
      expect(parseWhatsAppCredential('1234567890:EAA\ntoken'), isNull);
    });
  });

  group('官方校验 (假 HTTP 层)', () {
    test('Discord: Bot 前缀打官方 /users/@me', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'discord.com/api/v10/users/@me': (
            200,
            <String, Object?>{
              'id': '123456789',
              'username': 'fleetbot',
              'bot': true,
            },
          ),
        },
      );
      final ThirdPartyVerifiedIdentity identity = await verifyThirdPartyKey(
        thirdPartyDefById('discord')!,
        'discord-secret',
        dio: _scriptedDio(adapter),
      );
      expect(identity.label, 'fleetbot');
      expect(identity.stableId, 'discord:user:123456789');
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bot discord-secret',
      );
    });

    test('Telegram: 官方 Bot API getMe, 格式不对不发请求', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.telegram.org/bot123456:AA-secret/getMe': (
            200,
            <String, Object?>{
              'ok': true,
              'result': <String, Object>{
                'id': 123456,
                'is_bot': true,
                'username': 'fleet_bot',
              },
            },
          ),
        },
      );
      final ThirdPartyVerifiedIdentity identity = await verifyThirdPartyKey(
        thirdPartyDefById('telegram')!,
        '123456:AA-secret',
        dio: _scriptedDio(adapter),
      );
      expect(identity.label, '@fleet_bot');
      expect(identity.stableId, 'telegram:bot:123456');
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('telegram')!,
          'not a token',
          dio: _scriptedDio(adapter),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(adapter.requests.length, 1);
    });

    test('WhatsApp: Cloud API 号码节点, 令牌只进 Bearer 头', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.facebook.com/v26.0/1234567890': (
            200,
            <String, Object?>{
              'id': '1234567890',
              'verified_name': 'Fleet Shop',
              'display_phone_number': '+1 555-0100',
            },
          ),
        },
      );
      final ThirdPartyVerifiedIdentity identity = await verifyThirdPartyKey(
        thirdPartyDefById('whatsapp')!,
        '1234567890:EAA-secret',
        dio: _scriptedDio(adapter),
      );
      expect(identity.label, 'Fleet Shop · +1 555-0100');
      expect(identity.stableId, 'whatsapp:phone-number-id:1234567890');
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bearer EAA-secret',
      );
      expect(
        adapter.requests.single.uri.toString(),
        isNot(contains('EAA-secret')),
      );
      // 格式不对: 不发请求, 报错不回显输入。
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('whatsapp')!,
          'EAA-secret',
          dio: _scriptedDio(adapter),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('EAA-secret')),
          ),
        ),
      );
      expect(adapter.requests.length, 1);
    });

    test('Zoom: OAuth Bearer 打 /v2/users/me, 401 报过期', () async {
      final _ScriptedAdapter ok = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (
            200,
            <String, Object?>{'id': 'z1', 'email': 'a@example.com'},
          ),
        },
      );
      final ThirdPartyVerifiedIdentity zoomIdentity =
          await verifyThirdPartyKey(
        thirdPartyDefById('zoom')!,
        'zoom-secret',
        dio: _scriptedDio(ok),
      );
      expect(zoomIdentity.label, 'a@example.com');
      expect(zoomIdentity.stableId, 'zoom:user:z1');
      expect(ok.requests.single.headers['Authorization'], 'Bearer zoom-secret');
      final _ScriptedAdapter expired = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (401, <String, Object?>{}),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'zoom-secret',
          dio: _scriptedDio(expired),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(contains('1 小时过期'), isNot(contains('zoom-secret'))),
          ),
        ),
      );
    });

    test('Microsoft 365/Outlook/Teams: Graph /me + 服务权限探针', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (
            200,
            <String, Object?>{'id': 'inbox1', 'displayName': 'Inbox'},
          ),
          'graph.microsoft.com/v1.0/me/joinedTeams': (
            200,
            <String, Object?>{'value': <Object?>[]},
          ),
        },
      );
      for (final String id in <String>[
        'microsoft-365',
        'outlook',
        'microsoft-teams',
      ]) {
        final ThirdPartyVerifiedIdentity identity =
            await verifyThirdPartyKey(
          thirdPartyDefById(id)!,
          'graph-secret',
          dio: _scriptedDio(adapter),
        );
        expect(identity.label, 'a@contoso.com', reason: id);
        expect(identity.stableId, 'microsoft:user:u1', reason: id);
      }
      final List<String> paths = adapter.requests
          .map((RequestOptions r) => r.uri.path)
          .toList();
      expect(paths, contains('/v1.0/me/mailFolders/inbox'));
      expect(paths, contains('/v1.0/me/joinedTeams'));
      // 只有 User.Read 的令牌连 Outlook: 探针 403, 报缺 Mail.ReadBasic。
      final _ScriptedAdapter noMail = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (
            403,
            <String, Object?>{},
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('outlook')!,
          'graph-secret',
          dio: _scriptedDio(noMail),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(
              contains('Mail.ReadBasic'),
              isNot(contains('graph-secret')),
            ),
          ),
        ),
      );
    });

    test('B1/B2: 200 身份未确认一律拒绝且不落盘 (7 家)', () async {
      // 每家给一组 200 坏形状: 空对象/数组/HTML/error/类型错。
      final Map<String, List<Object?>> badBodies =
          <String, List<Object?>>{
        'discord': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>login</html>',
          <String, Object?>{
            'id': '1',
            'username': 'realperson',
            'bot': false,
          },
          <String, Object?>{'id': '1', 'username': 'x'},
          <String, Object?>{'username': 'x', 'bot': true},
          <String, Object?>{'id': 1, 'username': 'x', 'bot': true},
          <String, Object?>{
            'message': '401: Unauthorized',
            'code': 0,
          },
        ],
        'telegram': <Object?>[
          <String, Object?>{'ok': true, 'result': 'fleet_bot'},
          <String, Object?>{'ok': true, 'result': <String, Object?>{}},
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{
              'id': 1,
              'is_bot': false,
              'username': 'x',
            },
          },
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{'is_bot': true, 'username': 'x'},
          },
          <String, Object?>{
            'ok': true,
            'result': <String, Object?>{
              'id': '1',
              'is_bot': true,
              'username': 'x',
            },
          },
          <Object?>[],
          '<html>oops</html>',
        ],
        'whatsapp': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{
            'error': <String, Object?>{'code': 190, 'message': 'bad'},
          },
          // id 与请求号码不一致 (错绑)。
          <String, Object?>{
            'id': '9999999999',
            'display_phone_number': '+1 555-0100',
          },
          // id 一致但无展示字段。
          <String, Object?>{'id': '1234567890'},
          <String, Object?>{
            'id': 1234567890,
            'display_phone_number': '+1 555-0100',
          },
        ],
        'zoom': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{'code': 124, 'message': 'Invalid token'},
          <String, Object?>{'email': 'a@example.com'},
          <String, Object?>{'id': ''},
          <String, Object?>{'id': 42, 'email': 'a@example.com'},
        ],
        'microsoft-365': <Object?>[
          <String, Object?>{},
          <Object?>[],
          '<html>oops</html>',
          <String, Object?>{
            'error': <String, Object?>{'code': 'InvalidAuthenticationToken'},
          },
          <String, Object?>{'mail': 'a@contoso.com'},
          <String, Object?>{'id': 'u1'},
          <String, Object?>{'id': 1, 'mail': 'a@contoso.com'},
        ],
      };
      final Map<String, String> routes = <String, String>{
        'discord': 'discord.com/api/v10/users/@me',
        'telegram': 'api.telegram.org/bot123456:AA-secret/getMe',
        'whatsapp': 'graph.facebook.com/v26.0/1234567890',
        'zoom': 'api.zoom.us/v2/users/me',
        'microsoft-365': 'graph.microsoft.com/v1.0/me',
      };
      final Map<String, String> keys = <String, String>{
        'discord': 'discord-secret',
        'telegram': '123456:AA-secret',
        'whatsapp': '1234567890:EAA-secret',
        'zoom': 'zoom-secret',
        'microsoft-365': 'graph-secret',
      };
      for (final MapEntry<String, List<Object?>> entry in badBodies.entries) {
        for (final Object? body in entry.value) {
          final _ScriptedAdapter adapter =
              _ScriptedAdapter(<String, (int, Object?)>{
            routes[entry.key]!: (200, body),
          });
          await expectLater(
            verifyThirdPartyKey(
              thirdPartyDefById(entry.key)!,
              keys[entry.key]!,
              dio: _scriptedDio(adapter),
            ),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '${entry.key} body=$body',
          );
        }
      }
      // Outlook/Teams: /me 合法但探针 200 坏形状同样拒绝。
      for (final Object? probeBody in <Object?>[
        <String, Object?>{},
        <Object?>[],
        '<html>oops</html>',
        <String, Object?>{
          'error': <String, Object?>{'code': 'ErrorAccessDenied'},
        },
        <String, Object?>{'displayName': 'Inbox'},
        <String, Object?>{'id': 'inbox1'},
      ]) {
        final _ScriptedAdapter adapter =
            _ScriptedAdapter(<String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/mailFolders/inbox': (200, probeBody),
        });
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById('outlook')!,
            'graph-secret',
            dio: _scriptedDio(adapter),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: 'outlook probe=$probeBody',
        );
      }
      for (final Object? probeBody in <Object?>[
        <String, Object?>{},
        <Object?>[],
        '<html>oops</html>',
        <String, Object?>{
          'error': <String, Object?>{'code': 'ErrorAccessDenied'},
        },
        <String, Object?>{'value': 'team'},
        <String, Object?>{
          'value': <Object?>[42],
        },
      ]) {
        final _ScriptedAdapter adapter =
            _ScriptedAdapter(<String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
          'graph.microsoft.com/v1.0/me/joinedTeams': (200, probeBody),
        });
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById('microsoft-teams')!,
            'graph-secret',
            dio: _scriptedDio(adapter),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: 'teams probe=$probeBody',
        );
      }
      // 身份未确认不落盘: store 连接失败后密钥库为空。
      final _MemorySecretStore secrets = _MemorySecretStore();
      final _ScriptedAdapter adapter =
          _ScriptedAdapter(<String, (int, Object?)>{
        'discord.com/api/v10/users/@me': (
          200,
          <String, Object?>{
            'id': '1',
            'username': 'realperson',
            'bot': false,
          },
        ),
      });
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) =>
            verifyThirdPartyKey(def, key, dio: _scriptedDio(adapter)),
      );
      await expectLater(
        store.connect(thirdPartyDefById('discord')!, 'discord-secret'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);
    });

    test('次要: 令牌归一化/控制字符/Zoom 403/WhatsApp 190/label 净化', () async {
      // Discord Bearer 前缀不发请求直接拒绝。
      final _ScriptedAdapter discord = _ScriptedAdapter(
        <String, (int, Object?)>{},
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('discord')!,
          'Bearer personal-token',
          dio: _scriptedDio(discord),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(discord.requests, isEmpty);
      // 控制字符显式预检, 不发请求。
      for (final (String, String) c in <(String, String)>[
        ('discord', 'tok\nen'),
        ('zoom', 'tok\ren'),
        ('microsoft-365', 'tok\x00en'),
        ('whatsapp', '1234567890:EAA\ntoken'),
      ]) {
        final _ScriptedAdapter a =
            _ScriptedAdapter(<String, (int, Object?)>{});
        await expectLater(
          verifyThirdPartyKey(
            thirdPartyDefById(c.$1)!,
            c.$2,
            dio: _scriptedDio(a),
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: c.$1,
        );
        expect(a.requests, isEmpty, reason: c.$1);
      }
      // Zoom/MS 误粘 Bearer 前缀归一化, 不叠前缀。
      final _ScriptedAdapter zoom = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (
            200,
            <String, Object?>{'id': 'z1'},
          ),
        },
      );
      expect(
        (await verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'bearer zoom-secret',
          dio: _scriptedDio(zoom),
        ))
            .label,
        'z1',
      );
      expect(zoom.requests.single.headers['Authorization'], 'Bearer zoom-secret');
      final _ScriptedAdapter graph = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.microsoft.com/v1.0/me': (
            200,
            <String, Object?>{'id': 'u1', 'mail': 'a@contoso.com'},
          ),
        },
      );
      await verifyThirdPartyKey(
        thirdPartyDefById('microsoft-365')!,
        'Bearer graph-secret',
        dio: _scriptedDio(graph),
      );
      expect(
        graph.requests.single.headers['Authorization'],
        'Bearer graph-secret',
      );
      // Zoom 403 报缺 scope, 不误报过期。
      final _ScriptedAdapter zoom403 = _ScriptedAdapter(
        <String, (int, Object?)>{
          'api.zoom.us/v2/users/me': (403, <String, Object?>{}),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('zoom')!,
          'zoom-secret',
          dio: _scriptedDio(zoom403),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(
              contains('user:read:admin'),
              contains('user:read:user'),
              isNot(contains('1 小时过期')),
            ),
          ),
        ),
      );
      // WhatsApp 400 code 190 指向令牌无效/过期。
      final _ScriptedAdapter wa190 = _ScriptedAdapter(
        <String, (int, Object?)>{
          'graph.facebook.com/v26.0/1234567890': (
            400,
            <String, Object?>{
              'error': <String, Object?>{'code': 190, 'message': 'expired'},
            },
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('whatsapp')!,
          '1234567890:EAA-secret',
          dio: _scriptedDio(wa190),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            allOf(contains('令牌无效或已过期'), isNot(contains('EAA-secret'))),
          ),
        ),
      );
      // label 净化: 控制字符/RTL override 去掉, 超长截断 80。
      expect(sanitizeAccountLabel('a\x00b\u202Ec\u2066d'), 'a bcd');
      expect(sanitizeAccountLabel('\u202E\x01'), isNull);
      expect(sanitizeAccountLabel('x' * 200)!.length, 80);
      expect(
        discordAccountLabel(<String, Object>{
          'id': '1',
          'username': 'bot\u202Ename',
          'bot': true,
        }),
        'botname',
      );
    });

    test('Slack 已有核对: auth.test ok:false 即拒绝 (HTTP 200 也不放行)', () async {
      final _ScriptedAdapter adapter = _ScriptedAdapter(
        <String, (int, Object?)>{
          'slack.com/api/auth.test': (
            200,
            <String, Object?>{'ok': false, 'error': 'invalid_auth'},
          ),
        },
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('slack')!,
          'xoxb-secret',
          dio: _scriptedDio(adapter),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('xoxb-secret')),
          ),
        ),
      );
      expect(
        adapter.requests.single.headers['Authorization'],
        'Bearer xoxb-secret',
      );
    });

    test('R1 随修变体矩阵: m3 Slack 空身份/m5 Cf 全集/m6 code190 形态', () async {
      // m5: Cf 格式控制符全集 (具名 200B/2060 + 兄弟变体)
      // 在三处规范化入口同口径: label 剥净为空, stable 拒绝,
      // sanitize 剥净为空; 混在可见字符里只剥 Cf 不拒连接。
      const List<String> cfOnly = <String>[
        '\u200B', '\u200C', '\u200D', '\u200E', '\u200F',
        '\u2060', '\u2061', '\u2064', '\u2066', '\u2069', '\u206F',
        '\u202A', '\u202E', '\uFEFF', '\u00AD', '\u061C', '\u180E',
        '\uFFF9', '\uFFFB', '\u200B\u2060\uFEFF',
        // m7 补全段 (wuse 四审探针漏检 19 码点 + 兄弟):
        '\u0600', '\u0605', '\u06DD', '\u070F', '\u0890',
        '\u0891', '\u08E2', '\u2065',
        '\u{110BD}', '\u{110CD}', '\u{13430}', '\u{1343F}',
        '\u{1BCA0}', '\u{1BCA3}', '\u{1D173}', '\u{1D17A}',
        '\u{E0001}', '\u{E0020}', '\u{E007F}',
      ];
      for (final String cf in cfOnly) {
        expect(cleanThirdPartyLabel(cf), isNull, reason: cf.codeUnits.toString());
        expect(sanitizeAccountLabel(cf), isNull, reason: cf.codeUnits.toString());
        expect(cleanThirdPartyStableId('id${cf}x'), isNull,
            reason: cf.codeUnits.toString());
        expect(hasBadCredentialChars('tok${cf}en'), isTrue,
            reason: cf.codeUnits.toString());
      }
      expect(cleanThirdPartyLabel('张\u200B三\u2060'), '张 三');
      expect(sanitizeAccountLabel('张\u200B三\u2060'), '张三');
      expect(sanitizeAccountLabel('a\u0085b\u2028c'), 'a b c');
      // 合法路径零误拦: 中文/阿拉伯/希伯来名与普通 stable id 原样。
      expect(cleanThirdPartyLabel('张三'), '张三');
      expect(sanitizeAccountLabel('أحمد'), 'أحمد');
      expect(sanitizeAccountLabel('דוד'), 'דוד');
      expect(cleanThirdPartyStableId('T1|U1'), 'T1|U1');
      expect(hasBadCredentialChars('xoxb-123-abc'), isFalse);

      // m3: Slack ok:true 但 label/stable 皆空 (含零宽-only
      // 字段) 拒绝不落盘; 任一在场放行 (合法零误拦)。
      Future<ThirdPartyVerifiedIdentity> slackVerify(
        Map<String, Object?> body,
      ) => verifyThirdPartyKey(
            thirdPartyDefById('slack')!,
            'xoxb-secret',
            dio: _scriptedDio(_ScriptedAdapter(
              <String, (int, Object?)>{
                'slack.com/api/auth.test': (200, body),
              },
            )),
          );
      for (final Map<String, Object?> body in <Map<String, Object?>>[
        <String, Object?>{'ok': true},
        <String, Object?>{'ok': true, 'team': '', 'user': '  '},
        <String, Object?>{'ok': true, 'team': '\u200B', 'user': '\u2060'},
        <String, Object?>{'ok': true, 'team_id': 'T1'},
        <String, Object?>{'ok': true, 'user_id': 'U1'},
        <String, Object?>{
          'ok': true, 'team': 123, 'user': true,
          'team_id': 123, 'user_id': null,
        },
      ]) {
        await expectLater(
          slackVerify(body),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: body.toString(),
        );
      }
      final ThirdPartyVerifiedIdentity labelOnly = await slackVerify(
        <String, Object?>{'ok': true, 'team': 'Acme', 'user': 'alice'},
      );
      expect(labelOnly.label, 'Acme · alice');
      expect(labelOnly.stableId, isNull);
      final ThirdPartyVerifiedIdentity stableOnly = await slackVerify(
        <String, Object?>{
          'ok': true, 'team': '\u200B', 'team_id': 'T1', 'user_id': 'U1',
        },
      );
      expect(stableOnly.label, isNull);
      expect(stableOnly.stableId, 'T1|U1');
      final ThirdPartyVerifiedIdentity both = await slackVerify(
        <String, Object?>{
          'ok': true, 'team': 'Acme', 'user': 'alice',
          'team_id': 'T1', 'user_id': 'U1',
        },
      );
      expect(both.label, 'Acme · alice');
      expect(both.stableId, 'T1|U1');

      // m6: WhatsApp code 190 的 int/double/字符串形态都
      // 指向令牌无效; 其他 code/畸形形状落通用文案不误判。
      Future<String> waMessage(Object? code) async {
        try {
          await verifyThirdPartyKey(
            thirdPartyDefById('whatsapp')!,
            '1234567890:EAA-secret',
            dio: _scriptedDio(_ScriptedAdapter(
              <String, (int, Object?)>{
                'graph.facebook.com/v26.0/1234567890': (
                  400,
                  <String, Object?>{
                    'error': <String, Object?>{'code': code},
                  },
                ),
              },
            )),
          );
          return 'NO-THROW';
        } on ThirdPartyConnectException catch (e) {
          return e.message;
        }
      }
      for (final Object? code in <Object?>[190, 190.0, '190', ' 190 ', '190.0']) {
        expect(await waMessage(code), contains('令牌无效或已过期'),
            reason: '$code');
      }
      for (final Object? code in <Object?>[4, '80004', 'abc', null, true]) {
        final String msg = await waMessage(code);
        expect(msg, contains('Phone Number ID'), reason: '$code');
        expect(msg, isNot(contains('EAA-secret')), reason: '$code');
      }
    });

    test('合 main 变体: connect 归一化/稳定去重/Slack stableId', () async {
      // 归一化层: 误粘 Bot/Bearer 前缀经 connect 入口剥掉,
      // 不被空白门误拒, 存的也是归一化凭据。
      expect(normalizeThirdPartyCredential('discord', 'Bot tok'), 'tok');
      expect(normalizeThirdPartyCredential('discord', 'bot bot tok'), 'tok');
      expect(normalizeThirdPartyCredential('zoom', 'Bearer tok'), 'tok');
      expect(
        normalizeThirdPartyCredential('whatsapp', '123:Bearer tok'),
        '123:tok',
      );
      expect(
        normalizeThirdPartyCredential('github', 'Bearer tok'),
        'Bearer tok',
      );
      expect(
        () => normalizeThirdPartyCredential('discord', 'Bearer tok'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      final _MemorySecretStore secrets = _MemorySecretStore();
      final List<String> seenKeys = <String>[];
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async {
          seenKeys.add(key);
          return const ThirdPartyVerifiedIdentity(
            label: 'fleetbot',
            stableId: 'discord:user:123456789',
          );
        },
      );
      final ThirdPartyConnectorDef discord = thirdPartyDefById('discord')!;
      ThirdPartyConnection conn = await store.connect(discord, 'Bot tok-1');
      expect(seenKeys, <String>['tok-1']);
      expect(await store.readKey('discord'), 'tok-1');
      expect(conn.accounts.single.stableId, 'discord:user:123456789');
      // 同稳定 id 换令牌重连只更新自己, 不新增条目。
      conn = await store.connect(discord, 'bot tok-2');
      expect(conn.accounts.length, 1);
      expect(await store.readKey('discord'), 'tok-2');
      // 通讯类无稳定 id 不落盘 (connectVerified 显式路径同门)。
      await expectLater(
        store.connectVerified(discord, 'tok-3', label: 'fleetbot'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(await store.readKey('discord'), 'tok-2');
      // Slack: team_id|user_id 作稳定 id; 缺失时 ok:true 仍可连
      // 但 stableId 为空, 不冒充身份确认。
      expect(
        slackStableId(<String, Object>{
          'ok': true,
          'team_id': 'T1',
          'user_id': 'U1',
        }),
        'T1|U1',
      );
      expect(slackStableId(<String, Object>{'ok': true}), isNull);
      expect(
        slackStableId(<String, Object>{
          'ok': false,
          'team_id': 'T1',
          'user_id': 'U1',
        }),
        isNull,
      );
      final _ScriptedAdapter slackOk = _ScriptedAdapter(
        <String, (int, Object?)>{
          'slack.com/api/auth.test': (
            200,
            <String, Object?>{
              'ok': true,
              'team': 'Fleet',
              'user': 'bot',
              'team_id': 'T1',
              'user_id': 'U1',
            },
          ),
        },
      );
      final ThirdPartyVerifiedIdentity slackIdentity =
          await verifyThirdPartyKey(
        thirdPartyDefById('slack')!,
        'xoxb-secret',
        dio: _scriptedDio(slackOk),
      );
      expect(slackIdentity.stableId, 'T1|U1');
      expect(slackIdentity.label, isNotNull);
    });
    test('Stripe / Supabase / Firebase 标识解析', () {
      expect(
        stripeAccountLabel(<String, Object>{
          'id': 'acct_1',
          'livemode': true,
          'settings': <String, Object>{
            'dashboard': <String, Object>{'display_name': 'My Shop'},
          },
        }),
        'My Shop · live',
      );
      expect(
        stripeAccountLabel(<String, Object>{
          'id': 'acct_2',
          'livemode': false,
          'email': 'a@example.com',
        }),
        'a@example.com · test',
      );
      expect(stripeAccountLabel('nope'), isNull);
      expect(
        supabaseAccountLabel(<Object>[
          <String, Object>{'name': 'prod', 'ref': 'abc'},
          <String, Object>{'name': 'dev', 'ref': 'def'},
        ]),
        'prod 等 2 个项目',
      );
      expect(supabaseAccountLabel(<Object>[]), 'Supabase · 0 个项目');
      expect(supabaseAccountLabel(<String, Object>{}), isNull);
      expect(
        firebaseAccountLabel(<String, Object>{
          'results': <Object>[
            <String, Object>{
              'displayName': 'My App',
              'projectId': 'my-app',
            },
          ],
        }),
        'My App',
      );
      expect(
        firebaseAccountLabel(<String, Object>{'results': <Object>[]}),
        'Firebase · 0 个项目',
      );
    });

    test('Shopify 复合粘贴: 域名校验, 防令牌发去别处', () {
      final ({String domain, String token})? ok =
          parseShopifyCredential('My-Store.myshopify.com|shpat_abc');
      expect(ok?.domain, 'my-store.myshopify.com');
      expect(ok?.token, 'shpat_abc');
      expect(
        parseShopifyCredential('https://my-store.myshopify.com shpat_abc')
            ?.domain,
        'my-store.myshopify.com',
      );
      // 非 myshopify 域名一律拒绝, 不把令牌发给第三方域名。
      expect(parseShopifyCredential('evil.example.com|shpat_abc'), isNull);
      expect(
        parseShopifyCredential('my-store.myshopify.com.evil.com|shpat_abc'),
        isNull,
      );
      expect(parseShopifyCredential('shpat_abc'), isNull);
      expect(parseShopifyCredential('my-store.myshopify.com|'), isNull);
      expect(
        shopifyAccountLabel(
          <String, Object>{
            'shop': <String, Object>{'name': 'My Store'},
          },
          'my-store.myshopify.com',
        ),
        'My Store · my-store.myshopify.com',
      );
    });

    test('PayPal 复合粘贴: 环境必须显式写明', () {
      final ({String environment, String clientId, String secret})? ok =
          parsePayPalCredential('live|client-id|secret');
      expect(ok?.environment, 'live');
      expect(ok?.clientId, 'client-id');
      expect(
        parsePayPalCredential('sandbox|id|sec')?.environment,
        'sandbox',
      );
      // 不写环境不猜, 写错环境不猜。
      expect(parsePayPalCredential('client-id|secret'), isNull);
      expect(parsePayPalCredential('prod|id|sec'), isNull);
      expect(parsePayPalCredential('live|id'), isNull);
      expect(parsePayPalCredential('live|id with space|sec'), isNull);
      expect(
        paypalAccountLabel(
          <String, Object>{'app_id': 'APP-123', 'access_token': 'x'},
          'live',
        ),
        'PayPal live · APP-123',
      );
    });
  });

  test('第 2 批协作标识解析', () {
      expect(
        dropboxAccountLabel(<String, Object>{
          'email': 'a@example.com',
          'name': <String, Object>{'display_name': 'Octo'},
        }),
        'a@example.com',
      );
      expect(
        dropboxAccountLabel(<String, Object>{
          'name': <String, Object>{'display_name': 'Octo'},
        }),
        'Octo',
      );
      expect(
        airtableAccountLabel(<String, Object>{'id': 'usr1'}),
        'usr1',
      );
      expect(
        airtableAccountLabel(
          <String, Object>{'id': 'usr1', 'email': 'a@example.com'},
        ),
        'a@example.com',
      );
      expect(
        jiraAccountLabel(<String, Object>{'displayName': 'Octo'}),
        'Octo',
      );
      expect(
        linearAccountLabel(<String, Object>{
          'data': <String, Object>{
            'viewer': <String, Object>{'email': 'a@example.com'},
          },
        }),
        'a@example.com',
      );
      expect(
        linearAccountLabel(<String, Object>{
          'errors': <Object>[<String, Object>{'message': 'bad key'}],
        }),
        isNull,
      );
      expect(
        asanaAccountLabel(<String, Object>{
          'data': <String, Object>{'name': 'Octo'},
        }),
        'Octo',
      );
      expect(
        trelloAccountLabel(
          <String, Object>{'fullName': 'Octo Cat', 'username': 'octo'},
        ),
        'Octo Cat (@octo)',
      );
      expect(
        gitlabAccountLabel(<String, Object>{'username': 'octo'}),
        'octo',
      );
      expect(
        figmaAccountLabel(<String, Object>{'handle': 'octo'}),
        'octo',
      );
      expect(dropboxAccountLabel('nope'), isNull);
      expect(asanaAccountLabel(<String, Object>{'data': 'nope'}), isNull);
    });

    test('Jira/Trello 整串凭据拆解与主机白名单', () {
      final ({String site, String email, String token})? jira =
          jiraCredentialParts(
        'https://Team-1.atlassian.net/|a@example.com|tok123',
      );
      expect(jira!.site, 'team-1.atlassian.net');
      expect(jira.email, 'a@example.com');
      expect(jira.token, 'tok123');
      // 非 atlassian.net 主机拒绝, 防令牌发去任意主机。
      expect(
        jiraCredentialParts('evil.example.com|a@example.com|tok'),
        isNull,
      );
      expect(
        jiraCredentialParts('team.atlassian.net.evil.com|a@b.co|tok'),
        isNull,
      );
      expect(jiraCredentialParts('team.atlassian.net|tok'), isNull);
      expect(
        jiraCredentialParts('team.atlassian.net|not-email|tok'),
        isNull,
      );
      final ({String apiKey, String token})? trello =
          trelloCredentialParts('key123|tok456');
      expect(trello!.apiKey, 'key123');
      expect(trello.token, 'tok456');
      expect(trelloCredentialParts('onlykey'), isNull);
      expect(trelloCredentialParts('key|'), isNull);
      expect(trelloCredentialParts('a|b|c'), isNull);
  });

  group('第 2 批协作官方校验', () {
    test('各家打官方 whoami 接口, 鉴权头形状正确', () async {
      final Map<String, Object> bodies = <String, Object>{
        'api.dropboxapi.com': <String, Object>{
          'account_id': 'dbid:AAA1',
          'email': 'db@example.com',
        },
        'api.airtable.com': <String, Object>{'id': 'usr1'},
        'team.atlassian.net': <String, Object>{
          'accountId': 'jira-acct-1',
          'displayName': 'Octo',
        },
        'api.linear.app': <String, Object>{
          'data': <String, Object>{
            'viewer': <String, Object>{
              'id': 'lin-viewer-1',
              'email': 'lin@example.com',
            },
          },
        },
        'app.asana.com': <String, Object>{
          'data': <String, Object>{
            'gid': 'asana-gid-1',
            'email': 'as@example.com',
          },
        },
        'api.trello.com': <String, Object>{
          'id': 'trello-id-1',
          'username': 'octo',
        },
        'gitlab.com': <String, Object>{'id': 42, 'username': 'octo'},
        'api.figma.com': <String, Object>{
          'id': 'figma-id-1',
          'email': 'fig@example.com',
        },
      };
      final _RecordingAdapter adapter = _RecordingAdapter(
        (RequestOptions o) =>
            (status: 200, body: bodies[o.uri.host] ?? <String, Object>{}),
      );
      final Dio dio = _dioWith(adapter);
      Future<String?> verify(String id, String key) async =>
          (await verifyThirdPartyKey(thirdPartyDefById(id)!, key, dio: dio))
              .label;

      expect(await verify('dropbox', 'db-tok'), 'db@example.com');
      expect(await verify('airtable', 'pat-tok'), 'usr1');
      expect(
        await verify('jira', 'team.atlassian.net|a@example.com|jira-tok'),
        'Octo · team.atlassian.net',
      );
      expect(await verify('linear', 'lin_api_x'), 'lin@example.com');
      expect(await verify('asana', 'as-tok'), 'as@example.com');
      expect(await verify('trello', 'trello-key|trello-tok'), 'octo');
      expect(await verify('gitlab', 'glpat-x'), 'octo');
      expect(await verify('figma', 'figd_x'), 'fig@example.com');

      final Map<String, RequestOptions> byHost = <String, RequestOptions>{
        for (final RequestOptions r in adapter.requests) r.uri.host: r,
      };
      expect(
        byHost['api.dropboxapi.com']!.uri.path,
        '/2/users/get_current_account',
      );
      expect(
        byHost['api.dropboxapi.com']!.headers['Authorization'],
        'Bearer db-tok',
      );
      expect(byHost['api.airtable.com']!.uri.path, '/v0/meta/whoami');
      expect(
        byHost['team.atlassian.net']!.uri.path,
        '/rest/api/3/myself',
      );
      expect(
        byHost['team.atlassian.net']!.headers['Authorization'],
        'Basic ${base64Encode(utf8.encode('a@example.com:jira-tok'))}',
      );
      // Linear 个人密钥不加 Bearer 前缀。
      expect(
        byHost['api.linear.app']!.headers['Authorization'],
        'lin_api_x',
      );
      expect(byHost['app.asana.com']!.uri.path, '/api/1.0/users/me');
      // Trello 官方只认 key/token 查询参数。
      expect(
        byHost['api.trello.com']!.uri.queryParameters['key'],
        'trello-key',
      );
      expect(
        byHost['api.trello.com']!.uri.queryParameters['token'],
        'trello-tok',
      );
      expect(byHost['gitlab.com']!.uri.path, '/api/v4/user');
      expect(byHost['api.figma.com']!.uri.path, '/v1/me');
      expect(
        byHost['api.figma.com']!.headers['X-Figma-Token'],
        'figd_x',
      );
    });

    test('401 拒绝且报错不带密钥; Linear GraphQL errors 也拒绝', () async {
      final _RecordingAdapter unauthorized = _RecordingAdapter(
        (RequestOptions o) => (status: 401, body: <String, Object>{}),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('gitlab')!,
          'glpat-secret',
          dio: _dioWith(unauthorized),
        ),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('glpat-secret')),
          ),
        ),
      );
      final _RecordingAdapter gqlError = _RecordingAdapter(
        (RequestOptions o) => (
          status: 200,
          body: <String, Object>{
            'errors': <Object>[
              <String, Object>{'message': 'Authentication required'},
            ],
          },
        ),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('linear')!,
          'lin_api_bad',
          dio: _dioWith(gqlError),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });

    test('Jira/Trello 格式不对不发请求; Canva 不能连接不落盘', () async {
      final _RecordingAdapter adapter = _RecordingAdapter(
        (RequestOptions o) => (status: 200, body: <String, Object>{}),
      );
      final Dio dio = _dioWith(adapter);
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('jira')!,
          'just-a-token',
          dio: dio,
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('trello')!,
          'just-a-key',
          dio: dio,
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(adapter.requests, isEmpty);

      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      await expectLater(
        store.connect(thirdPartyDefById('canva')!, 'client-secret-x'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);
      final List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list.firstWhere((c) => c.def.id == 'canva').comingSoon,
        isTrue,
      );
    });
  });

  group('第 2 批 B1/B2 回归 (wuse FAIL)', () {
    // 每家合法整串凭据与只有 label 没有稳定 id 的 200 响应。
    final Map<String, ({String key, Object labelOnly})> families =
        <String, ({String key, Object labelOnly})>{
      'dropbox': (
        key: 'db-tok',
        labelOnly: <String, Object>{'email': 'db@example.com'},
      ),
      'airtable': (
        key: 'pat-tok',
        labelOnly: <String, Object>{'email': 'at@example.com'},
      ),
      'jira': (
        key: 'team.atlassian.net|a@example.com|jira-tok',
        labelOnly: <String, Object>{'displayName': 'Octo'},
      ),
      'linear': (
        key: 'lin_api_x',
        labelOnly: <String, Object>{
          'data': <String, Object>{
            'viewer': <String, Object>{'email': 'lin@example.com'},
          },
        },
      ),
      'asana': (
        key: 'as-tok',
        labelOnly: <String, Object>{
          'data': <String, Object>{'email': 'as@example.com'},
        },
      ),
      'trello': (
        key: 'trello-key|trello-tok',
        labelOnly: <String, Object>{'username': 'octo'},
      ),
      'gitlab': (
        key: 'glpat-x',
        labelOnly: <String, Object>{'username': 'octo'},
      ),
      'figma': (
        key: 'figd_x',
        labelOnly: <String, Object>{'email': 'fig@example.com'},
      ),
    };

    test('B1: 200+坏形状/只有 label 无稳定 id, 八家全拒绝且零落盘', () async {
      final List<Object?> badBodies = <Object?>[
        <String, Object>{},
        '<html>portal</html>',
        <Object>[],
        null,
        <String, Object>{
          'account_id': 1,
          'id': true,
          'accountId': 2,
          'email': 3,
          'displayName': 4,
          'username': 5,
          'handle': 6,
          'data': <String, Object>{
            'gid': 7,
            'email': 8,
            'viewer': <String, Object>{'id': 9, 'email': 10},
          },
        },
        <String, Object>{
          'account_id': '  ',
          'id': ' ',
          'accountId': '',
          'email': ' ',
          'displayName': ' ',
          'username': ' ',
          'handle': ' ',
          'data': <String, Object>{
            'gid': ' ',
            'email': ' ',
            'viewer': <String, Object>{'id': ' ', 'email': ' '},
          },
        },
      ];
      for (final MapEntry<String, ({String key, Object labelOnly})> fam
          in families.entries) {
        for (final Object? body in <Object?>[...badBodies, fam.value.labelOnly]) {
          final _MemorySecretStore secrets = _MemorySecretStore();
          final _RecordingAdapter adapter = _RecordingAdapter(
            (RequestOptions o) => (status: 200, body: body),
          );
          final Dio dio = _dioWith(adapter);
          final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
            secrets: secrets,
            verifier: (ThirdPartyConnectorDef def, String key) =>
                verifyThirdPartyKey(def, key, dio: dio),
          );
          await expectLater(
            store.connect(thirdPartyDefById(fam.key)!, fam.value.key),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '${fam.key} body=$body',
          );
          expect(secrets.values, isEmpty, reason: '${fam.key} body=$body');
        }
      }
    });

    test('B2: Jira 同名双账号不覆盖, 改名重连不重复', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final List<Object> bodies = <Object>[
        <String, Object>{'accountId': 'acct-1', 'displayName': 'Octo'},
        <String, Object>{'accountId': 'acct-2', 'displayName': 'Octo'},
        <String, Object>{'accountId': 'acct-1', 'displayName': 'Renamed'},
      ];
      int seq = 0;
      final _RecordingAdapter adapter = _RecordingAdapter(
        (RequestOptions o) => (status: 200, body: bodies[seq++]),
      );
      final Dio dio = _dioWith(adapter);
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) =>
            verifyThirdPartyKey(def, key, dio: dio),
      );
      final ThirdPartyConnectorDef jira = thirdPartyDefById('jira')!;
      await store.connect(jira, 'team.atlassian.net|a@example.com|tok-1');
      ThirdPartyConnection conn =
          await store.connect(jira, 'team.atlassian.net|b@example.com|tok-2');
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts.map((ThirdPartyAccount a) => a.stableId),
        containsAll(<String>[
          'team.atlassian.net|acct-1',
          'team.atlassian.net|acct-2',
        ]),
      );
      final String id1 = conn.accounts
          .firstWhere(
            (ThirdPartyAccount a) =>
                a.stableId == 'team.atlassian.net|acct-1',
          )
          .accountId;
      final String id2 = conn.accounts
          .firstWhere(
            (ThirdPartyAccount a) =>
                a.stableId == 'team.atlassian.net|acct-2',
          )
          .accountId;
      expect(await store.readKey('jira', accountId: id1), contains('tok-1'));
      expect(await store.readKey('jira', accountId: id2), contains('tok-2'));
      // 同账号改 displayName 后重连: 仍 2 条, label 更新, 密钥更新。
      conn =
          await store.connect(jira, 'team.atlassian.net|a@example.com|tok-1b');
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts
            .firstWhere((ThirdPartyAccount a) => a.accountId == id1)
            .accountLabel,
        'Renamed · team.atlassian.net',
      );
      expect(await store.readKey('jira', accountId: id1), contains('tok-1b'));
      expect(await store.readKey('jira', accountId: id2), contains('tok-2'));
    });

    test('B2: 旧数据迁移补稳定 id; 同名多条旧记录不乱合并', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.gitlab.accounts'] =
          '[{"id":"acct-old","label":"octo"}]';
      secrets.values['third_party_connector.gitlab.account.acct-old.key'] =
          'old-key';
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(label: 'octo', stableId: '42'),
      );
      ThirdPartyConnection conn =
          await store.connect(thirdPartyDefById('gitlab')!, 'new-key');
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.accountId, 'acct-old');
      expect(conn.accounts.single.stableId, '42');
      expect(await store.readKey('gitlab'), 'new-key');

      // 同名两条旧记录: 不猜哪条是本人, 新增带稳定 id 的条目。
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      secrets2.values['third_party_connector.gitlab.accounts'] =
          '[{"id":"a1","label":"octo"},{"id":"a2","label":"octo"}]';
      final ThirdPartyConnectorStore store2 = ThirdPartyConnectorStore(
        secrets: secrets2,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(label: 'octo', stableId: '42'),
      );
      conn = await store2.connect(thirdPartyDefById('gitlab')!, 'new-key');
      expect(conn.accounts.length, 3);
      expect(
        conn.accounts
            .where((ThirdPartyAccount a) => a.stableId == '42')
            .length,
        1,
      );
    });

    test('次要: label 清洗限长, Jira DNS/邮箱, 零宽令牌, Canva readKey', () async {
      expect(cleanThirdPartyLabel('a\nb\u200Bc\u0000d'), 'a b c d');
      final String long = cleanThirdPartyLabel('x' * 100000)!;
      expect(long.runes.length, 128);
      expect(cleanThirdPartyStableId(' \u200B'), isNull);
      expect(gitlabStableId(<String, Object>{'id': 42}), '42');
      expect(gitlabStableId(<String, Object>{'id': '42'}), isNull);
      expect(gitlabStableId(<String, Object>{'id': 4.2}), isNull);
      // Jira 站点标签 DNS 合法性与邮箱形状。
      expect(
        jiraCredentialParts('team-.atlassian.net|a@example.com|tok'),
        isNull,
      );
      expect(
        jiraCredentialParts('${'a' * 64}.atlassian.net|a@example.com|tok'),
        isNull,
      );
      expect(jiraCredentialParts('team.atlassian.net|@|tok'), isNull);
      expect(jiraCredentialParts('team.atlassian.net|a@b|tok'), isNull);
      expect(
        jiraCredentialParts('team.atlassian.net|a@example.com|tok\u200B'),
        isNull,
      );
      expect(trelloCredentialParts('key|tok\u200B'), isNull);

      // 令牌含零宽字符本地拒绝, 不落盘。
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(label: 'octo', stableId: '1'),
      );
      await expectLater(
        store.connect(thirdPartyDefById('gitlab')!, 'glpat-\u200Bx'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);

      // Canva 残留索引也读不回密钥。
      secrets.values['third_party_connector.canva.accounts'] =
          '[{"id":"acct-1","label":"x"}]';
      secrets.values['third_party_connector.canva.account.acct-1.key'] =
          'residue-key';
      expect(await store.readKey('canva'), isNull);
    });
  });

  group('第 5 批 B0/B2 回归 (wuse FAIL)', () {
    // 用真实 payload 派生展示+稳定 id, 不用合成 label。
    ThirdPartyVerifiedIdentity eleven(String userId, String tier) {
      final Map<String, Object> payload = <String, Object>{
        'user_id': userId,
        'subscription': <String, Object>{'tier': tier},
        'xi_api_key': 'sk-should-not-show',
      };
      return ThirdPartyVerifiedIdentity(
        label: elevenLabsAccountLabel(payload),
        stableId: elevenLabsStableId(payload),
      );
    }

    test('标识解析: 展示与稳定 id 拆分, 不展示密钥字段', () {
      expect(
        runwayAccountLabel(<String, Object>{'creditBalance': 1250}),
        '剩余额度 1250 credits',
      );
      expect(runwayAccountLabel(<String, Object>{}), isNull);
      expect(
        elevenLabsAccountLabel(<String, Object>{
          'subscription': <String, Object>{'tier': 'creator'},
          'xi_api_key': 'sk-should-not-show',
        }),
        '套餐 creator',
      );
      expect(
        elevenLabsStableId(<String, Object>{
          'user_id': 'user-1',
          'subscription': <String, Object>{'tier': 'free'},
        }),
        'elevenlabs:user:user-1',
      );
      // 缺 user_id / 空白 user_id: 稳定 id 为空, 上层拒绝保存。
      expect(
        elevenLabsStableId(<String, Object>{
          'subscription': <String, Object>{'tier': 'free'},
        }),
        isNull,
      );
      expect(elevenLabsStableId(<String, Object>{'user_id': '  '}), isNull);
      expect(elevenLabsStableId('nope'), isNull);
      // Replicate/HF: 显示名回退只作展示, 稳定 id 只认
      // username/name (B2: name/fullname-only 不得当身份)。
      expect(
        replicateAccountLabel(
          <String, Object>{'username': 'octo', 'name': 'Octo'},
        ),
        'octo',
      );
      expect(
        replicateAccountLabel(<String, Object>{'name': 'Octo'}),
        'Octo',
      );
      expect(
        replicateStableId(<String, Object>{'username': 'octo'}),
        'octo',
      );
      expect(
        replicateStableId(<String, Object>{'name': 'Octo'}),
        isNull,
      );
      expect(
        huggingFaceAccountLabel(
          <String, Object>{'name': 'octo-hf', 'fullname': 'Octo HF'},
        ),
        'octo-hf',
      );
      expect(
        huggingFaceAccountLabel(
          <String, Object>{'fullname': 'Octo HF', 'email': 'o@x.com'},
        ),
        'Octo HF',
      );
      expect(
        huggingFaceStableId(<String, Object>{'name': 'octo-hf'}),
        'octo-hf',
      );
      expect(
        huggingFaceStableId(
          <String, Object>{'fullname': 'Octo HF', 'email': 'o@x.com'},
        ),
        isNull,
      );
      expect(huggingFaceAccountLabel('nope'), isNull);
    });

    test('Kling 凭据拆分与官方 JWT 形状', () {
      final ({String accessKey, String secretKey})? credential =
          parseKlingCredential(' ak-test : sk-test ');
      expect(credential!.accessKey, 'ak-test');
      expect(credential.secretKey, 'sk-test');
      expect(parseKlingCredential('only-one-key'), isNull);
      expect(parseKlingCredential(':sk'), isNull);
      expect(parseKlingCredential('ak:'), isNull);
      expect(parseKlingCredential('ak\u200B:sk'), isNull);

      final String jwt =
          klingJwtToken('ak-test', 'sk-test', nowSeconds: 1700000000);
      final List<String> parts = jwt.split('.');
      expect(parts.length, 3);
      Map<String, Object?> decode(String segment) =>
          (jsonDecode(utf8.decode(
                  base64Url.decode(base64Url.normalize(segment))))
              as Map)
              .cast<String, Object?>();
      expect(decode(parts[0]), <String, Object?>{
        'alg': 'HS256',
        'typ': 'JWT',
      });
      expect(decode(parts[1]), <String, Object?>{
        'iss': 'ak-test',
        'exp': 1700001800,
        'nbf': 1699999995,
      });
      // 签名段是 32 字节 HMAC-SHA256, 且不含 SecretKey 原文。
      expect(base64Url.decode(base64Url.normalize(parts[2])).length, 32);
      expect(jwt, isNot(contains('sk-test')));
      // 稳定 id 是 AccessKey 哈希, 不含原文, 换 SK 不变。
      expect(klingStableId('ak-test:sk-1'), klingStableId('ak-test:sk-2'));
      expect(klingStableId('ak-test:sk-1'), isNot(contains('ak-test')));
    });

    test('ElevenLabs 同套餐异账号不覆盖, 同账号换套餐只更新自己', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final Map<String, ThirdPartyVerifiedIdentity> byKey =
          <String, ThirdPartyVerifiedIdentity>{
        'el-key-a': eleven('user-a', 'free'),
        'el-key-b': eleven('user-b', 'free'),
        'el-key-a2': eleven('user-a', 'creator'),
      };
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            byKey[key]!,
      );
      final ThirdPartyConnectorDef def = thirdPartyDefById('elevenlabs')!;
      await store.connect(def, 'el-key-a');
      ThirdPartyConnection conn = await store.connect(def, 'el-key-b');
      // 两个 free 账号展示相同但稳定 id 不同: 两条都在, 密钥不丢。
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts.map((a) => a.accountLabel).toSet(),
        <String>{'套餐 free'},
      );
      final String idA = conn.accounts
          .firstWhere((a) => a.stableId == 'elevenlabs:user:user-a')
          .accountId;
      final String idB = conn.accounts
          .firstWhere((a) => a.stableId == 'elevenlabs:user:user-b')
          .accountId;
      expect(await store.readKey('elevenlabs', accountId: idA), 'el-key-a');
      expect(await store.readKey('elevenlabs', accountId: idB), 'el-key-b');
      // 同 user_id 换密钥+套餐变化: 只更新自己, 不新增不覆盖别人。
      conn = await store.connect(def, 'el-key-a2');
      expect(conn.accounts.length, 2);
      expect(await store.readKey('elevenlabs', accountId: idA), 'el-key-a2');
      expect(await store.readKey('elevenlabs', accountId: idB), 'el-key-b');
      expect(
        conn.accounts.firstWhere((a) => a.accountId == idA).accountLabel,
        '套餐 creator',
      );
      // 稳定 id 落盘 (stableId 键), 重读仍在; 密钥字段不进索引。
      final List<ThirdPartyConnection> list = await store.listConnections();
      expect(
        list
            .firstWhere((c) => c.def.id == 'elevenlabs')
            .accounts
            .map((a) => a.stableId),
        containsAll(<String>[
          'elevenlabs:user:user-a',
          'elevenlabs:user:user-b',
        ]),
      );
      final String? index =
          secrets.values['third_party_connector.elevenlabs.accounts'];
      expect(index, contains('"stableId"'));
      expect(index, isNot(contains('sk-should-not-show')));
    });

    test('B2: Replicate/HF 只有显示名无稳定 id, 异密钥同名也拒绝零落盘',
        () async {
      // wuse 探针 F2/F3: name-only / fullname-only 响应下, 两把
      // 不同密钥同显示名曾互相覆盖 (count=1)。现在两把都拒绝。
      final Map<String, Object> nameOnly = <String, Object>{
        'replicate': <String, Object>{'name': 'Same Name'},
        'hugging-face': <String, Object>{
          'fullname': 'Same Name',
          'email': 'same@example.com',
        },
        'elevenlabs': <String, Object>{
          'subscription': <String, Object>{'tier': 'free'},
        },
      };
      for (final MapEntry<String, Object> fam in nameOnly.entries) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        final _RecordingAdapter adapter = _RecordingAdapter(
          (RequestOptions o) => (status: 200, body: fam.value),
        );
        final Dio dio = _dioWith(adapter);
        final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
          secrets: secrets,
          verifier: (ThirdPartyConnectorDef def, String key) =>
              verifyThirdPartyKey(def, key, dio: dio),
        );
        for (final String key in <String>['key-one', 'key-two']) {
          await expectLater(
            store.connect(thirdPartyDefById(fam.key)!, key),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '${fam.key} $key',
          );
        }
        expect(secrets.values, isEmpty, reason: fam.key);
      }
      // 显式落盘路径同样 fail-closed: 只有 label 不给 stableId。
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      final ThirdPartyConnectorStore store2 =
          ThirdPartyConnectorStore(secrets: secrets2);
      await expectLater(
        store2.connectVerified(
          thirdPartyDefById('replicate')!,
          'key-x',
          label: 'Same Name',
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets2.values, isEmpty);
    });

    test('B2: Replicate/HF 同显示名异 username/name 不覆盖', () async {
      final Map<String, List<Object>> bodies = <String, List<Object>>{
        'replicate': <Object>[
          <String, Object>{'username': 'octo-a', 'name': 'Same Name'},
          <String, Object>{'username': 'octo-b', 'name': 'Same Name'},
        ],
        'hugging-face': <Object>[
          <String, Object>{'name': 'octo-a', 'fullname': 'Same Name'},
          <String, Object>{'name': 'octo-b', 'fullname': 'Same Name'},
        ],
      };
      for (final MapEntry<String, List<Object>> fam in bodies.entries) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        int seq = 0;
        final _RecordingAdapter adapter = _RecordingAdapter(
          (RequestOptions o) => (status: 200, body: fam.value[seq++]),
        );
        final Dio dio = _dioWith(adapter);
        final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
          secrets: secrets,
          verifier: (ThirdPartyConnectorDef def, String key) =>
              verifyThirdPartyKey(def, key, dio: dio),
        );
        final ThirdPartyConnectorDef def = thirdPartyDefById(fam.key)!;
        await store.connect(def, 'key-a');
        final ThirdPartyConnection conn = await store.connect(def, 'key-b');
        expect(conn.accounts.length, 2, reason: fam.key);
        expect(
          conn.accounts.map((a) => a.stableId).toSet(),
          <String>{'octo-a', 'octo-b'},
          reason: fam.key,
        );
        final String idA = conn.accounts
            .firstWhere((a) => a.stableId == 'octo-a')
            .accountId;
        final String idB = conn.accounts
            .firstWhere((a) => a.stableId == 'octo-b')
            .accountId;
        expect(await store.readKey(fam.key, accountId: idA), 'key-a');
        expect(await store.readKey(fam.key, accountId: idB), 'key-b');
      }
    });

    test('Kling 同凭据重连不新增, 异 AccessKey 独立, 索引无原文', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(
          label: '账号',
          stableId: klingStableId(key),
        ),
      );
      final ThirdPartyConnectorDef def = thirdPartyDefById('kling')!;
      await store.connect(def, 'ak-one:sk-one');
      ThirdPartyConnection conn = await store.connect(def, 'ak-one:sk-one');
      expect(conn.accounts.length, 1);
      conn = await store.connect(def, 'ak-two:sk-two');
      expect(conn.accounts.length, 2);
      // 同 AccessKey 换 SecretKey: 更新自己那条。
      conn = await store.connect(def, 'ak-one:sk-rotated');
      expect(conn.accounts.length, 2);
      final String idOne = conn.accounts
          .firstWhere((a) => a.stableId == klingStableId('ak-one:x'))
          .accountId;
      expect(
        await store.readKey('kling', accountId: idOne),
        'ak-one:sk-rotated',
      );
      final String? index =
          secrets.values['third_party_connector.kling.accounts'];
      expect(index, isNot(contains('ak-one')));
      expect(index, isNot(contains('sk-one')));
    });

    test('旧条目收编只认凭据证明, 不按展示值合并; 重复残留回收', () async {
      // Kling: 无稳定 id 的重复旧条目, 重连收编并回收残留密钥;
      // 换 SecretKey 也靠 AccessKey 哈希收编。
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.kling.accounts'] =
          '[{"id":"acct-old1"},{"id":"acct-old2"}]';
      secrets.values['third_party_connector.kling.account.acct-old1.key'] =
          'ak-one:sk-old';
      secrets.values['third_party_connector.kling.account.acct-old2.key'] =
          'ak-one:sk-old';
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(
          label: '账号',
          stableId: klingStableId(key),
        ),
      );
      final ThirdPartyConnection conn = await store.connect(
        thirdPartyDefById('kling')!,
        'ak-one:sk-new',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.stableId, klingStableId('ak-one:x'));
      expect(
        await store.readKey('kling', accountId: conn.accounts.single.accountId),
        'ak-one:sk-new',
      );
      expect(
        secrets.values.keys
            .where((String k) => k.contains('kling.account.'))
            .length,
        1,
      );

      // ElevenLabs: 旧条目 label 同为套餐 free 但密钥不同 (换了
      // 密钥), 不按套餐合并, 新增条目且旧密钥不丢。
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      secrets2.values['third_party_connector.elevenlabs.accounts'] =
          '[{"id":"acct-old","label":"套餐 free"}]';
      secrets2.values['third_party_connector.elevenlabs.account.acct-old.key'] =
          'el-key-old';
      final ThirdPartyConnectorStore store2 = ThirdPartyConnectorStore(
        secrets: secrets2,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            eleven('user-a', 'free'),
      );
      final ThirdPartyConnection conn2 = await store2.connect(
        thirdPartyDefById('elevenlabs')!,
        'el-key-new',
      );
      expect(conn2.accounts.length, 2);
      expect(
        await store2.readKey('elevenlabs', accountId: 'acct-old'),
        'el-key-old',
      );

      // 同一把密钥重连: 凭据证明收编旧条目并补稳定 id, 不新增。
      final _MemorySecretStore secrets3 = _MemorySecretStore();
      secrets3.values['third_party_connector.elevenlabs.accounts'] =
          '[{"id":"acct-old","label":"套餐 free"}]';
      secrets3.values['third_party_connector.elevenlabs.account.acct-old.key'] =
          'el-key-a';
      final ThirdPartyConnectorStore store3 = ThirdPartyConnectorStore(
        secrets: secrets3,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            eleven('user-a', 'free'),
      );
      final ThirdPartyConnection conn3 = await store3.connect(
        thirdPartyDefById('elevenlabs')!,
        'el-key-a',
      );
      expect(conn3.accounts.length, 1);
      expect(conn3.accounts.single.accountId, 'acct-old');
      expect(conn3.accounts.single.stableId, 'elevenlabs:user:user-a');
    });

    test('旧 identity 键回退迁移: 同条目原地转 stableId, 不双份', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.elevenlabs.accounts'] =
          '[{"id":"acct-old","label":"套餐 free",'
          '"identity":"elevenlabs:user:user-a"}]';
      secrets.values['third_party_connector.elevenlabs.account.acct-old.key'] =
          'el-key-a';
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            eleven('user-a', 'creator'),
      );
      final ThirdPartyConnection conn = await store.connect(
        thirdPartyDefById('elevenlabs')!,
        'el-key-a2',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.accountId, 'acct-old');
      expect(conn.accounts.single.stableId, 'elevenlabs:user:user-a');
      expect(await store.readKey('elevenlabs'), 'el-key-a2');
      final String? index =
          secrets.values['third_party_connector.elevenlabs.accounts'];
      expect(index, contains('"stableId":"elevenlabs:user:user-a"'));
      expect(index, isNot(contains('"identity"')));
    });

    test('B3: Replicate/HF 旧 identity 展示值不当 stableId, 不覆盖旧密钥',
        () async {
      // wuse 探针 M5: 旧构建 name-only 响应把显示名 octo 写进
      // identity, 真 username 是 victim; 异账号 username octo
      // 连接不得按 identity 命中并覆盖 victim 的密钥。
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.replicate.accounts'] =
          '[{"id":"acct-old","label":"octo","identity":"octo"}]';
      secrets.values['third_party_connector.replicate.account.acct-old.key'] =
          'victim-key';
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(
          label: 'octo',
          stableId: 'octo',
        ),
      );
      ThirdPartyConnection conn = await store.connect(
        thirdPartyDefById('replicate')!,
        'other-key',
      );
      expect(conn.accounts.length, 2);
      expect(
        conn.accounts
            .firstWhere((a) => a.accountId == 'acct-old')
            .stableId,
        isNull,
      );
      expect(
        await store.readKey('replicate', accountId: 'acct-old'),
        'victim-key',
      );

      // 同一把密钥重连: 凭据证明收编旧条目并补真 stableId,
      // 不新增, 索引不再写 identity 键。
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      secrets2.values['third_party_connector.replicate.accounts'] =
          '[{"id":"acct-old","label":"octo","identity":"octo"}]';
      secrets2.values['third_party_connector.replicate.account.acct-old.key'] =
          'victim-key';
      final ThirdPartyConnectorStore store2 = ThirdPartyConnectorStore(
        secrets: secrets2,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(
          label: 'victim',
          stableId: 'victim',
        ),
      );
      conn = await store2.connect(
        thirdPartyDefById('replicate')!,
        'victim-key',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.accountId, 'acct-old');
      expect(conn.accounts.single.stableId, 'victim');
      final String? index2 =
          secrets2.values['third_party_connector.replicate.accounts'];
      expect(index2, contains('"stableId":"victim"'));
      expect(index2, isNot(contains('"identity"')));

      // wuse 探针 M5b: HF fullname-only 旧条目同理不被同名
      // 异账号 (name=octo) 覆盖。
      final _MemorySecretStore secrets3 = _MemorySecretStore();
      secrets3.values['third_party_connector.hugging-face.accounts'] =
          '[{"id":"acct-old","label":"octo","identity":"octo"}]';
      secrets3.values[
              'third_party_connector.hugging-face.account.acct-old.key'] =
          'hf-victim-key';
      final ThirdPartyConnectorStore store3 = ThirdPartyConnectorStore(
        secrets: secrets3,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(
          label: 'octo',
          stableId: 'octo',
        ),
      );
      conn = await store3.connect(
        thirdPartyDefById('hugging-face')!,
        'hf-other-key',
      );
      expect(conn.accounts.length, 2);
      expect(
        await store3.readKey('hugging-face', accountId: 'acct-old'),
        'hf-victim-key',
      );

      // wuse M6: HF email 旧 identity 不挡凭据证明收编, 同
      // 密钥重连原地补 stableId, 不产生重复条目。
      final _MemorySecretStore secrets4 = _MemorySecretStore();
      secrets4.values['third_party_connector.hugging-face.accounts'] =
          '[{"id":"acct-old","label":"o@example.com",'
          '"identity":"o@example.com"}]';
      secrets4.values[
              'third_party_connector.hugging-face.account.acct-old.key'] =
          'hf-key-a';
      final ThirdPartyConnectorStore store4 = ThirdPartyConnectorStore(
        secrets: secrets4,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            const ThirdPartyVerifiedIdentity(
          label: 'octo-hf',
          stableId: 'octo-hf',
        ),
      );
      conn = await store4.connect(
        thirdPartyDefById('hugging-face')!,
        'hf-key-a',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.accountId, 'acct-old');
      expect(conn.accounts.single.stableId, 'octo-hf');
      expect(
        secrets4.values['third_party_connector.hugging-face.accounts'],
        isNot(contains('"identity"')),
      );
    });

    test('B3: identity 回退只认本家族真稳定 id 格式', () async {
      final String klingId = klingStableId('ak-one:x')!;
      // 格式判定: 本家族前缀才认, 跨家族/展示值/畸形全不认。
      expect(
        legacyIdentityStableId('elevenlabs', 'elevenlabs:user:user-a'),
        'elevenlabs:user:user-a',
      );
      expect(legacyIdentityStableId('elevenlabs', 'elevenlabs:user:'), isNull);
      expect(legacyIdentityStableId('elevenlabs', klingId), isNull);
      expect(legacyIdentityStableId('kling', klingId), klingId);
      expect(
        legacyIdentityStableId('kling', 'kling:ak:sha256:nothex'),
        isNull,
      );
      expect(
        legacyIdentityStableId('kling', 'elevenlabs:user:user-a'),
        isNull,
      );
      expect(legacyIdentityStableId('replicate', klingId), isNull);
      expect(legacyIdentityStableId('hugging-face', 'octo'), isNull);
      expect(legacyIdentityStableId('runway', 'octo'), isNull);

      // Kling 带前缀旧 identity 仍原地迁移 (含首尾空白),
      // 换 SecretKey 只更新自己不新增。
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.kling.accounts'] = jsonEncode(
        <Map<String, String>>[
          <String, String>{'id': 'acct-old', 'identity': '  $klingId  '},
        ],
      );
      secrets.values['third_party_connector.kling.account.acct-old.key'] =
          'ak-one:sk-old';
      final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(
          label: '账号',
          stableId: klingStableId(key),
        ),
      );
      ThirdPartyConnection conn = await store.connect(
        thirdPartyDefById('kling')!,
        'ak-one:sk-new',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.accountId, 'acct-old');
      expect(conn.accounts.single.stableId, klingId);
      expect(
        await store.readKey('kling', accountId: 'acct-old'),
        'ak-one:sk-new',
      );

      // Kling 畸形 identity 不当 stableId 挡路: 同 AccessKey
      // 换 SecretKey 靠 AK 哈希凭据证明收编, 不新增。
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      secrets2.values['third_party_connector.kling.accounts'] =
          '[{"id":"acct-old","identity":"kling:ak:sha256:nothex"}]';
      secrets2.values['third_party_connector.kling.account.acct-old.key'] =
          'ak-one:sk-old';
      final ThirdPartyConnectorStore store2 = ThirdPartyConnectorStore(
        secrets: secrets2,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(
          label: '账号',
          stableId: klingStableId(key),
        ),
      );
      conn = await store2.connect(
        thirdPartyDefById('kling')!,
        'ak-one:sk-new',
      );
      expect(conn.accounts.length, 1);
      expect(conn.accounts.single.stableId, klingId);

      // 跨家族前缀冒充: Replicate 旧 identity 是 Kling 格式
      // 字符串, 同字符串 username 的异账号也不得覆盖旧密钥。
      final _MemorySecretStore secrets3 = _MemorySecretStore();
      secrets3.values['third_party_connector.replicate.accounts'] = jsonEncode(
        <Map<String, String>>[
          <String, String>{
            'id': 'acct-old',
            'label': klingId,
            'identity': klingId,
          },
        ],
      );
      secrets3.values['third_party_connector.replicate.account.acct-old.key'] =
          'victim-key';
      final ThirdPartyConnectorStore store3 = ThirdPartyConnectorStore(
        secrets: secrets3,
        verifier: (ThirdPartyConnectorDef def, String key) async =>
            ThirdPartyVerifiedIdentity(label: klingId, stableId: klingId),
      );
      conn = await store3.connect(
        thirdPartyDefById('replicate')!,
        'other-key',
      );
      expect(conn.accounts.length, 2);
      expect(
        await store3.readKey('replicate', accountId: 'acct-old'),
        'victim-key',
      );
    });

    test('Runway/Suno 即将支持: 新连拒绝不落盘, Runway 存量可列可删',
        () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      secrets.values['third_party_connector.runway.accounts'] =
          '[{"id":"acct-r1","label":"剩余额度 900 credits"}]';
      secrets.values['third_party_connector.runway.account.acct-r1.key'] =
          'runway-old-key';
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      final ThirdPartyConnectorDef runway = thirdPartyDefById('runway')!;
      await expectLater(
        store.connect(runway, 'runway-new-key'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      await expectLater(
        store.connect(thirdPartyDefById('suno')!, 'any-key'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      // 存量条目列得出、逐个删得掉; comingSoon 密钥不读回。
      expect(await store.readKey('runway'), isNull);
      final List<ThirdPartyConnection> list = await store.listConnections();
      final ThirdPartyConnection shown =
          list.firstWhere((c) => c.def.id == 'runway');
      expect(shown.comingSoon, isTrue);
      expect(shown.accounts.single.accountId, 'acct-r1');
      await store.disconnectAccount(runway, 'acct-r1');
      expect(
        secrets.values.keys.where((String k) => k.contains('runway')),
        isEmpty,
      );
      expect(
        secrets.values.keys.where((String k) => k.contains('suno')),
        isEmpty,
      );
    });

    test('官方接口形状: 鉴权头只带密钥, Kling 业务码拒绝', () async {
      final Map<String, Object> bodies = <String, Object>{
        'elevenlabs': <String, Object>{
          'user_id': 'user-1',
          'subscription': <String, Object>{'tier': 'free'},
        },
        'replicate': <String, Object>{'username': 'octo'},
        'hugging-face': <String, Object>{'name': 'octo-hf'},
        'kling': <String, Object>{'code': 0, 'data': <Object>[]},
      };
      for (final MapEntry<String, Object> fam in bodies.entries) {
        final _RecordingAdapter adapter = _RecordingAdapter(
          (RequestOptions o) => (status: 200, body: fam.value),
        );
        final ThirdPartyVerifiedIdentity identity = await verifyThirdPartyKey(
          thirdPartyDefById(fam.key)!,
          fam.key == 'kling' ? 'ak-one:sk-one' : 'key-${fam.key}',
          dio: _dioWith(adapter),
        );
        expect(identity.stableId, isNotNull, reason: fam.key);
        final RequestOptions req = adapter.requests.single;
        expect(req.uri.toString(), isNot(contains('key-')), reason: fam.key);
        expect(req.uri.toString(), isNot(contains('sk-one')), reason: fam.key);
        if (fam.key == 'elevenlabs') {
          expect(req.headers['xi-api-key'], 'key-elevenlabs');
          expect(identity.stableId, 'elevenlabs:user:user-1');
        } else if (fam.key == 'kling') {
          expect(
            (req.headers['Authorization'] as String).startsWith('Bearer '),
            isTrue,
          );
          expect(req.headers['Authorization'], isNot(contains('sk-one')));
          expect(identity.stableId, klingStableId('ak-one:sk-one'));
        } else {
          expect(req.headers['Authorization'], 'Bearer key-${fam.key}');
        }
      }
      // Kling 业务失败 HTTP 200 + code 非 0: 拒绝。
      final _RecordingAdapter badCode = _RecordingAdapter(
        (RequestOptions o) =>
            (status: 200, body: <String, Object>{'code': 1002}),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('kling')!,
          'ak-one:sk-one',
          dio: _dioWith(badCode),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      // Kling 格式不对不发请求; Runway 校验兜底不发请求。
      final _RecordingAdapter noReq = _RecordingAdapter(
        (RequestOptions o) => (status: 200, body: <String, Object>{}),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('kling')!,
          'only-one-key',
          dio: _dioWith(noReq),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      await expectLater(
        verifyThirdPartyKey(
          thirdPartyDefById('runway')!,
          'runway-key',
          dio: _dioWith(noReq),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(noReq.requests, isEmpty);
    });
  });

  testWidgets('第三方连接区: 连接后可再连接一个账号, 独立断开', (WidgetTester tester) async {
    final _MemorySecretStore secrets = _MemorySecretStore();
    int githubSeq = 0;
    final ThirdPartyConnectorStore store = ThirdPartyConnectorStore(
      secrets: secrets,
      verifier: (ThirdPartyConnectorDef def, String key) async =>
          ThirdPartyVerifiedIdentity(
            label: def.id == 'github' ? 'octo-user-${++githubSeq}' : null,
          ),
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          thirdPartyConnectorStoreProvider.overrideWithValue(store),
          customConnectorStoreProvider.overrideWithValue(
            CustomConnectorStore(secrets: _MemorySecretStore()),
          ),
        ],
        child: const MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(child: ThirdPartyConnectorsSection()),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('第三方连接'), findsOneWidget);
    // 分类分组标题 (2026-12-22): 七类都在, 通讯在最前。
    for (final String label in <String>[
      '通讯', '办公协作', '开发与云', '数据与支付', 'AI', '社交与内容', '设计',
    ]) {
      expect(find.text(label, skipOffstage: false), findsOneWidget,
          reason: label);
    }
    expect(find.text('GitHub'), findsOneWidget);
    expect(find.text('Crosswalk'), findsOneWidget);
    expect(find.text('Google Workspace'), findsOneWidget);
    expect(find.text('Notion'), findsOneWidget);
    expect(find.text('Slack'), findsOneWidget);
    expect(find.text('Discord', skipOffstage: false), findsOneWidget);
    expect(find.text('Telegram', skipOffstage: false), findsOneWidget);
    expect(find.text('WhatsApp', skipOffstage: false), findsOneWidget);
    expect(find.text('Zoom', skipOffstage: false), findsOneWidget);
    expect(find.text('Microsoft 365', skipOffstage: false), findsOneWidget);
    expect(find.text('Outlook', skipOffstage: false), findsOneWidget);
    expect(find.text('Microsoft Teams', skipOffstage: false), findsOneWidget);
    // agent 产品不在连接器页; 通讯/第2批/社交占位在目录里,
    // Canva/Runway/Suno + 社交 5 家即将支持。
    expect(find.text('Gemini'), findsNothing);
    expect(find.text('Antigravity'), findsNothing);
    expect(find.text('Manus'), findsNothing);
    expect(find.text('Cue'), findsNothing);
    expect(find.text('OpenAI API', skipOffstage: false), findsOneWidget);
    expect(find.text('YouTube', skipOffstage: false), findsOneWidget);
    expect(find.text('Dropbox', skipOffstage: false), findsOneWidget);
    expect(find.text('Canva', skipOffstage: false), findsOneWidget);
    // 第 5 批 AI 媒体在目录里, Runway/Suno 即将支持占位。
    expect(find.text('Runway', skipOffstage: false), findsOneWidget);
    expect(find.text('ElevenLabs', skipOffstage: false), findsOneWidget);
    expect(find.text('Suno', skipOffstage: false), findsOneWidget);
    expect(find.text('Kling', skipOffstage: false), findsOneWidget);
    expect(find.text('Replicate', skipOffstage: false), findsOneWidget);
    expect(find.text('Hugging Face', skipOffstage: false), findsOneWidget);
    // 即将支持共 8 家 (Canva/Runway/Suno + 社交 5 家):
    // 状态 + 按钮各一处。
    expect(find.text('即将支持', skipOffstage: false), findsNWidgets(16));
    expect(find.text('已连接'), findsNothing);

    // 连 GitHub: 分组后 GitHub 在开发与云组, 按卡片定位它的
    // "连接"按钮 (第一个连接按钮现在是通讯组的 Crosswalk)。
    final Finder githubCard = find.ancestor(
      of: find.text('GitHub'),
      matching: find.byType(Card),
    );
    await tester.ensureVisible(githubCard);
    await tester.pump();
    await tester.tap(
      find.descendant(
        of: githubCard,
        matching: find.widgetWithText(FilledButton, '连接'),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 GitHub'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField), 'ghp-test-token');
    await tester.tap(find.text('校验并连接'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(find.textContaining('octo-user-1'), findsOneWidget);
    // "已连接"只在卡片头出现一次, 账号行不重复 (主人 2026-12-13)。
    expect(find.text('已连接'), findsOneWidget);
    // 密钥不回显在页面上。
    expect(find.textContaining('ghp-test-token'), findsNothing);
    expect(await store.readKey('github'), 'ghp-test-token');

    // 再连接一个 GitHub 账号, 不覆盖第一个。
    await tester.tap(find.widgetWithText(OutlinedButton, '再连接一个').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('再连接一个 GitHub 账号'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField), 'ghp-second-token');
    await tester.tap(find.text('校验并连接'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('octo-user-1'), findsOneWidget);
    expect(find.textContaining('octo-user-2'), findsOneWidget);
    expect(find.text('已连接 2 个账号'), findsOneWidget);
    expect(find.text('已连接'), findsNothing);

    // 独立断开第一个账号, 第二个还在。
    await tester.tap(find.widgetWithText(OutlinedButton, '断开').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.widgetWithText(FilledButton, '断开'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('octo-user-1'), findsNothing);
    expect(find.textContaining('octo-user-2'), findsOneWidget);
    expect(await store.readKey('github'), 'ghp-second-token');
  });

  group('官方 logo 与自定义连接器', () {
    test('52 家全有官方 logo 且在资产目录 (2026-12-22 补齐)', () {
      // 52 家官方 logo 全覆盖, 资产必是连接器目录下官方文件,
      // 来源见 assets/connectors/SOURCES.md。
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        if (def.logoAsset != null) {
          expect(
            def.logoAsset,
            startsWith('assets/connectors/'),
            reason: def.id,
          );
        }
      }
      for (final String id in <String>[
        'github',
        'crosswalk',
        'google-workspace',
        'gmail',
        'notion',
        'slack',
      ]) {
        expect(thirdPartyDefById(id)!.logoAsset, isNotNull, reason: id);
      }
      // 全目录 52 家 logoAsset 逐个钉死: 丢图或换图都不能滑过。
      const Map<String, String?> pinnedLogos = <String, String?>{
        'github': 'assets/connectors/logo-github.png',
        'crosswalk': 'assets/connectors/logo-crosswalk.png',
        'google-workspace': 'assets/connectors/logo-google-workspace.png',
        'gmail': 'assets/connectors/logo-gmail.png',
        'notion': 'assets/connectors/logo-notion.png',
        'slack': 'assets/connectors/logo-slack.png',
        'dropbox': 'assets/connectors/logo-dropbox.png',
        'airtable': 'assets/connectors/logo-airtable.png',
        'jira': 'assets/connectors/logo-jira.png',
        'linear': 'assets/connectors/logo-linear.png',
        'asana': 'assets/connectors/logo-asana.png',
        'trello': 'assets/connectors/logo-trello.png',
        'gitlab': 'assets/connectors/logo-gitlab.png',
        'figma': 'assets/connectors/logo-figma.png',
        'canva': 'assets/connectors/logo-canva.png',
        'salesforce': 'assets/connectors/logo-salesforce.png',
        'hubspot': 'assets/connectors/logo-hubspot.png',
        'vercel': 'assets/connectors/logo-vercel.png',
        'aws': 'assets/connectors/logo-aws.png',
        'azure': 'assets/connectors/logo-azure.png',
        'gcp': 'assets/connectors/logo-gcp.png',
        'sentry': 'assets/connectors/logo-sentry.png',
        'runway': 'assets/connectors/logo-runway.png',
        'elevenlabs': 'assets/connectors/logo-elevenlabs.png',
        'suno': 'assets/connectors/logo-suno.png',
        'kling': 'assets/connectors/logo-kling.png',
        'replicate': 'assets/connectors/logo-replicate.png',
        'hugging-face': 'assets/connectors/logo-hugging-face.png',
        'openai-api': 'assets/connectors/logo-openai-api.png',
        'anthropic-api': 'assets/connectors/logo-anthropic-api.png',
        'grok-api': 'assets/connectors/logo-grok-api.png',
        'perplexity-api': 'assets/connectors/logo-perplexity-api.png',
        'youtube': 'assets/connectors/logo-youtube.png',
        'x': 'assets/connectors/logo-x.png',
        'instagram': 'assets/connectors/logo-instagram.png',
        'tiktok': 'assets/connectors/logo-tiktok.png',
        'linkedin': 'assets/connectors/logo-linkedin.png',
        'reddit': 'assets/connectors/logo-reddit.png',
        'postgresql': 'assets/connectors/logo-postgresql.png',
        'mongodb': 'assets/connectors/logo-mongodb.png',
        'supabase': 'assets/connectors/logo-supabase.png',
        'firebase': 'assets/connectors/logo-firebase.png',
        'stripe': 'assets/connectors/logo-stripe.png',
        'shopify': 'assets/connectors/logo-shopify.png',
        'paypal': 'assets/connectors/logo-paypal.png',
        'discord': 'assets/connectors/logo-discord.png',
        'telegram': 'assets/connectors/logo-telegram.png',
        'whatsapp': 'assets/connectors/logo-whatsapp.png',
        'zoom': 'assets/connectors/logo-zoom.png',
        'microsoft-365': 'assets/connectors/logo-microsoft-365.png',
        'outlook': 'assets/connectors/logo-outlook.png',
        'microsoft-teams': 'assets/connectors/logo-microsoft-teams.png',
      };
      expect(pinnedLogos.length, 52);
      expect(
        <String, String?>{
          for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog)
            def.id: def.logoAsset,
        },
        pinnedLogos,
      );
    });

    test('分类分组: 52 家每家一类, 七类计数守恒', () {
      final Map<ThirdPartyCategory, int> counts =
          <ThirdPartyCategory, int>{};
      for (final ThirdPartyConnectorDef def in thirdPartyConnectorCatalog) {
        counts[def.category] = (counts[def.category] ?? 0) + 1;
      }
      expect(counts, <ThirdPartyCategory, int>{
        ThirdPartyCategory.communication: 7,
        ThirdPartyCategory.office: 13,
        ThirdPartyCategory.development: 8,
        ThirdPartyCategory.dataPayment: 6,
        ThirdPartyCategory.ai: 10,
        ThirdPartyCategory.social: 6,
        ThirdPartyCategory.design: 2,
      });
      expect(
        counts.values.fold<int>(0, (int a, int b) => a + b),
        thirdPartyConnectorCatalog.length,
      );
      // 代表家分类钉死, 防随手挪类。
      expect(thirdPartyDefById('discord')!.category,
          ThirdPartyCategory.communication);
      expect(thirdPartyDefById('github')!.category,
          ThirdPartyCategory.development);
      expect(thirdPartyDefById('stripe')!.category,
          ThirdPartyCategory.dataPayment);
      expect(thirdPartyDefById('openai-api')!.category,
          ThirdPartyCategory.ai);
      expect(thirdPartyDefById('youtube')!.category,
          ThirdPartyCategory.social);
      expect(thirdPartyDefById('figma')!.category,
          ThirdPartyCategory.design);
      expect(thirdPartyDefById('notion')!.category,
          ThirdPartyCategory.office);
    });

    test('自定义连接器新建/连接/断开/删除, 密钥只存本机', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final CustomConnectorStore store = CustomConnectorStore(
        secrets: secrets,
      );
      final CustomConnector added = await store.add(
        name: '我的服务',
        description: '测试',
        baseUrl: 'https://api.example.com',
        key: 'custom-key-1',
      );
      expect(added.connected, isTrue);
      List<CustomConnector> list = await store.list();
      expect(list.single.name, '我的服务');
      expect(list.single.connected, isTrue);
      expect(await store.readKey(added.id), 'custom-key-1');

      await store.disconnect(added.id);
      list = await store.list();
      expect(list.single.connected, isFalse);
      expect(await store.readKey(added.id), isNull);

      await store.connect(added.id, 'custom-key-2', accountLabel: '工作账号');
      expect((await store.list()).single.connected, isTrue);
      // 再连接一个账号, 两条独立。
      await store.connect(added.id, 'custom-key-3', accountLabel: '个人账号');
      List<CustomConnector> multi = await store.list();
      expect(multi.single.accounts.length, 2);
      expect(
        multi.single.accounts.map((a) => a.accountLabel),
        containsAll(<String>['工作账号', '个人账号']),
      );
      final String firstId = multi.single.accounts.first.accountId;
      await store.disconnect(added.id, accountId: firstId);
      multi = await store.list();
      expect(multi.single.accounts.single.accountLabel, '个人账号');
      expect(await store.readKey(added.id), 'custom-key-3');

      await store.delete(added.id);
      expect(await store.list(), isEmpty);
      expect(await store.readKey(added.id), isNull);
    });

    test('自定义连接器名称必填, 图标过大拒绝', () async {
      final CustomConnectorStore store = CustomConnectorStore(
        secrets: _MemorySecretStore(),
      );
      expect(
        () => store.add(name: '  '),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(
        () => store.add(
          name: 'x',
          iconBase64: 'a' * (CustomConnectorStore.maxIconBase64Length + 1),
        ),
        throwsA(isA<ThirdPartyConnectException>()),
      );
    });
  });

  group('第 3 批 CRM/云/DevOps 稳定 id 门禁 (F4 变体矩阵)', () {
    const String sfKey = '{"instance_url":"https://acme.my.salesforce.com",'
        '"access_token":"sf-token"}';
    const String awsKey =
        '{"access_key_id":"AKIAEXAMPLE","secret_access_key":"aws-secret",'
        '"region":"cn-north-1"}';
    const String azureKey =
        '{"tenant_id":"11111111-2222-3333-4444-555555555555",'
        '"client_id":"client-1","client_secret":"azure-secret",'
        '"subscription_id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}';
    const String azureKey2 =
        '{"tenant_id":"11111111-2222-3333-4444-555555555555",'
        '"client_id":"client-1","client_secret":"azure-secret-2",'
        '"subscription_id":"bbbbbbbb-cccc-dddd-eeee-ffffffffffff"}';
    const String awsXml = '<GetCallerIdentityResponse><GetCallerIdentityResult>'
        '<Arn>arn:aws:iam::123456789012:user/octo</Arn>'
        '<Account>123456789012</Account>'
        '</GetCallerIdentityResult></GetCallerIdentityResponse>';

    // 合法形状 / 展示 label / 稳定 id / 凭据, 七家一张表。
    final Map<
        String,
        ({
          String key,
          Object? body,
          String label,
          String stableId,
        })> legal = <String,
        ({
      String key,
      Object? body,
      String label,
      String stableId,
    })>{
      'salesforce': (
        key: sfKey,
        body: <String, Object>{
          'organization_id': '00Dxx0000001gE',
          'email': 'a@example.com',
          'sub': 'https://login.salesforce.com/id/00Dxx0000001gE/005xx000001',
        },
        label: 'a@example.com',
        stableId: 'salesforce:org:00Dxx0000001gE',
      ),
      'hubspot': (
        key: 'pat-test',
        body: <String, Object>{'portalId': 12345},
        label: 'Portal 12345',
        stableId: 'hubspot:portal:12345',
      ),
      'vercel': (
        key: 'vercel-token',
        body: <String, Object>{
          'user': <String, Object>{
            'id': 'user_123',
            'username': 'octo',
            'email': 'o@example.com',
          },
        },
        label: 'octo',
        stableId: 'vercel:user:user_123',
      ),
      'aws': (
        key: awsKey,
        body: awsXml,
        label: 'arn:aws:iam::123456789012:user/octo',
        stableId: 'aws:account:123456789012',
      ),
      'azure': (
        key: azureKey,
        body: <String, Object>{
          'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
          'subscriptionId': 'AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE',
          'tenantId': '11111111-2222-3333-4444-555555555555',
          'displayName': 'Sub A',
        },
        label: 'Sub A',
        stableId: 'azure:11111111-2222-3333-4444-555555555555|'
            'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      ),
      'gcp': (
        key: 'gcp-token',
        body: <String, Object>{
          'projects': <Object>[
            <String, Object>{
              'projectId': 'my-project-1',
              'name': 'My Project',
            },
          ],
        },
        label: 'My Project',
        stableId: 'gcp:project:my-project-1',
      ),
      'sentry': (
        key: 'sentry-token',
        body: <Object>[
          <String, Object>{
            'id': '42',
            'slug': 'Fleet-Org',
            'name': 'Fleet Org'
          },
        ],
        label: 'Fleet Org',
        stableId: 'sentry:org-id:42',
      ),
    };

    _RawAdapter adapterFor(String id, Object? body, {int status = 200}) {
      return _RawAdapter((RequestOptions o) {
        if (o.uri.host == 'login.microsoftonline.com') {
          return (
            status: 200,
            body: jsonEncode(<String, Object>{
              'access_token': 'azure-access-token',
              'token_type': 'Bearer',
            }),
            contentType: Headers.jsonContentType,
          );
        }
        if (id == 'aws') {
          return (
            status: status,
            body: body is String ? body : jsonEncode(body),
            contentType: 'text/xml',
          );
        }
        return (
          status: status,
          body: body is String ? body : jsonEncode(body),
          contentType: Headers.jsonContentType,
        );
      });
    }

    ThirdPartyConnectorStore storeFor(
      _MemorySecretStore secrets,
      _RawAdapter adapter,
    ) {
      final Dio dio = _dioWith(adapter);
      return ThirdPartyConnectorStore(
        secrets: secrets,
        verifier: (ThirdPartyConnectorDef def, String key) =>
            verifyThirdPartyKey(def, key, dio: dio),
      );
    }

    test('合法形状七家全连通, 稳定 id 落盘, 请求只去官方主机', () async {
      for (final MapEntry<
          String,
          ({
            String key,
            Object? body,
            String label,
            String stableId,
          })> fam in legal.entries) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        final _RawAdapter adapter = adapterFor(fam.key, fam.value.body);
        final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
        final ThirdPartyConnection conn = await store.connect(
          thirdPartyDefById(fam.key)!,
          fam.value.key,
        );
        expect(conn.accounts.single.accountLabel, fam.value.label,
            reason: fam.key);
        expect(conn.accounts.single.stableId, fam.value.stableId,
            reason: fam.key);
        expect(await store.readKey(fam.key), fam.value.key, reason: fam.key);
        for (final RequestOptions req in adapter.requests) {
          expect(req.uri.toString(), isNot(contains('sf-token')),
              reason: fam.key);
          expect(req.uri.toString(), isNot(contains('aws-secret')),
              reason: fam.key);
          expect(req.uri.toString(), isNot(contains('azure-secret')),
              reason: fam.key);
        }
        if (fam.key == 'aws') {
          // 中国区 STS 走 .amazonaws.com.cn (F3)。
          expect(adapter.requests.single.uri.host,
              'sts.cn-north-1.amazonaws.com.cn');
        }
        if (fam.key == 'azure') {
          expect(adapter.requests.length, 2);
          expect(adapter.requests.first.uri.host, 'login.microsoftonline.com');
          expect(adapter.requests.last.uri.host, 'management.azure.com');
        }
        if (fam.key == 'salesforce') {
          expect(adapter.requests.single.uri.host, 'acme.my.salesforce.com');
        }
      }
    });

    test('200+坏形状/只有 label/嵌套捞取/凭据回声, 七家全拒绝零落盘', () async {
      // 通用坏形状: 非对象、空、HTML、数字、布尔、纯字符串。
      final List<Object?> commonBad = <Object?>[
        <String, Object>{},
        <Object>[],
        null,
        123,
        true,
        '<html>portal</html>',
        'plain-string',
      ];
      // 各家专属变体: label-only、类型混淆、空白/零宽/全角、
      // 嵌套包裹捞取、凭据包字段回声、组合变体。
      final Map<String, List<Object?>> familyBad = <String, List<Object?>>{
        'salesforce': <Object?>[
          <String, Object>{'email': 'a@example.com', 'name': 'Octo'},
          <String, Object>{'organization_id': 123, 'email': 'a@example.com'},
          <String, Object>{'organization_id': true},
          <String, Object>{'organization_id': '00D xx'},
          <String, Object>{'organization_id': '00D\u200Bxx'},
          <String, Object>{'organization_id': '００Ｄｘｘ'},
          <String, Object>{'organization_id': ''},
          <String, Object>{
            'data': <String, Object>{'organization_id': '00Dxx0000001gE'},
          },
          <String, Object>{
            'instance_url': 'https://acme.my.salesforce.com',
            'access_token': 'sf-token',
          },
          <String, Object>{'sub': 'not-a-url'},
          <String, Object>{'sub': 'https://login.salesforce.com/id/'},
          <String, Object>{'user_id': '005xx000001', 'email': 'a@example.com'},
          // F5: sub 主机/路径捞取与 org/sub 不一致。
          <String, Object>{
            'sub': 'https://evil.example/id/00DORG123/005u',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com@evil.example/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com/foo/bar/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'sub': 'https://login.salesforce.com/id/00Dxx0000001gE',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com/id/00Dxx0000001gE/id/005xx',
          },
          <String, Object>{
            'organization_id': '00Daaa000000001',
            'sub': 'https://login.salesforce.com/id/00Dbbb000000002/005xx',
          },
          <String, Object>{
            'organization_id': '00D xx',
            'sub': 'https://login.salesforce.com/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'organization_id': '00Dxx0000001gE',
            'sub': 'https://evil.example/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'sub': 'http://login.salesforce.com/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com.evil.example/id/00Dxx0000001gE/005xx',
          },
          <String, Object>{
            'sub': 'https://login.salesforce.com/id/00Dxx0000001gE/005xx/',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com/id/00Dxx0000001gE/005xx?x=1',
          },
          <String, Object>{
            'sub':
                'https://login.salesforce.com/id/%30%30Dxx0000001gE/005xx',
          },
          <String, Object>{'sub': 123, 'email': 'a@example.com'},
          <String, Object>{
            'sub': 'https://@login.salesforce.com/id/00Dxx0000001gE/005xx',
          },
        ],
        'hubspot': <Object?>[
          <String, Object>{'portalId': 'pat-test'},
          <String, Object>{'portalId': 1.5},
          <String, Object>{'portalId': 0},
          <String, Object>{'portalId': -3},
          <String, Object>{'portalId': true},
          <String, Object>{'portalId': '１２３４５'},
          <String, Object>{'portalId': '9007199254740992'},
          <String, Object>{'portalId': 9007199254740992},
          <String, Object>{'portalId': '12 345'},
          <String, Object>{
            'data': <String, Object>{'portalId': 12345},
          },
          <String, Object>{'hub_id': 12345},
          <String, Object>{'portal_id': 12345},
          <String, Object>{'portalId': '1e3'},
          <String, Object>{'portalId': '+12345'},
          <Object>[
            <String, Object>{'portalId': 12345},
          ],
        ],
        'vercel': <Object?>[
          <String, Object>{
            'user': <String, Object>{'username': 'octo', 'email': 'o@x.com'},
          },
          <String, Object>{
            'user': <String, Object>{'id': 123, 'username': 'octo'},
          },
          <String, Object>{
            'user': <String, Object>{'id': true, 'username': 'octo'},
          },
          <String, Object>{
            'user': <String, Object>{'id': 'user 123', 'username': 'octo'},
          },
          <String, Object>{
            'user': <String, Object>{'id': 'ｕｓｅｒ_123', 'username': 'octo'},
          },
          <String, Object>{
            'data': <String, Object>{
              'user': <String, Object>{'id': 'user_123'},
            },
          },
          <String, Object>{'username': 'octo', 'email': 'o@x.com'},
          <String, Object>{
            'team': <String, Object>{'name': 'Fleet', 'slug': 'fleet'},
          },
          // F7: 裸顶层 id / 在场坏 user.id 不回退 team / team 不一致。
          <String, Object>{'id': 'user_123', 'username': 'octo'},
          <String, Object>{
            'id': 'user_123',
            'user': <String, Object>{'id': 'user_123', 'username': 'octo'},
          },
          <String, Object>{
            'user': <String, Object>{'id': 123, 'username': 'octo'},
            'team': <String, Object>{'id': 'team_9'},
          },
          <String, Object>{
            'user': <String, Object>{
              'username': 'octo',
              'team': <String, Object>{'id': 'team_A'},
            },
            'team': <String, Object>{'id': 'team_B'},
          },
          <String, Object>{
            'user': <String, Object>{'username': 'octo', 'teamId': 'team_X'},
            'team': <String, Object>{'id': 'team_Y'},
          },
          <String, Object>{
            'user': <String, Object>{'id': 'user_123', 'username': 'octo'},
            'team': <String, Object>{'id': 123},
          },
          <String, Object>{
            'user': 'octo',
            'team': <String, Object>{'id': 'team_9'},
          },
          <String, Object>{
            'user': <String, Object>{'username': 'octo'},
            'team': 'team_9',
          },
          <String, Object>{'teamId': 'team_9', 'username': 'octo'},
        ],
        'aws': <Object?>[
          '<GetCallerIdentityResponse><Arn>arn:aws:iam::123456789012:user/octo</Arn></GetCallerIdentityResponse>',
          '<Account>123456789012</Account><Account>210987654321</Account>',
          '<Account>123456789012</Account><Account>123456789012</Account>',
          '<Account>12345678901a</Account>',
          '<Account>1234567890123</Account>',
          '<Account>1234&#53;6789012</Account>',
          '<Account></Account>',
          '<Account>  </Account>',
          '<ErrorResponse><Error><Code>InvalidClientTokenId</Code></Error><Account>123456789012</Account></ErrorResponse>',
          '<Arn>arn:aws:iam::210987654321:user/octo</Arn><Account>123456789012</Account>',
          '<Arn>not-an-arn</Arn><Account>123456789012</Account>',
          <String, Object>{'Account': '123456789012'},
          <String, Object>{'access_key_id': 'AKIAEXAMPLE'},
          // F6: Account 位置捞取, 无文档包装一律拒绝。
          '<Account>123456789012</Account>',
          '<!-- <Account>123456789012</Account> -->',
          '<![CDATA[<Account>123456789012</Account>]]>',
          '<html><body><Account>123456789012</Account></body></html>',
          '<GetCallerIdentityResponse><Account>123456789012</Account>'
              '</GetCallerIdentityResponse>',
          '<GetCallerIdentityResult><Account>123456789012</Account>'
              '</GetCallerIdentityResult>',
          '<GetCallerIdentityResponse xmlns="https://evil.example/doc">'
              '<GetCallerIdentityResult><Account>123456789012</Account>'
              '</GetCallerIdentityResult></GetCallerIdentityResponse>',
          '<GetCallerIdentityResponse><GetCallerIdentityResult>'
              '<Account>123456789012</Account><Extra>x</Extra>'
              '</GetCallerIdentityResult></GetCallerIdentityResponse>',
          '<GetCallerIdentityResponse><GetCallerIdentityResult>'
              '<Account>123456789012</Account></GetCallerIdentityResult>'
              '<ResponseMetadata><Account>123456789012</Account>'
              '</ResponseMetadata></GetCallerIdentityResponse>',
          '<GetCallerIdentityResponse><GetCallerIdentityResult>'
              '<!--x--><Account>123456789012</Account>'
              '</GetCallerIdentityResult></GetCallerIdentityResponse>',
        ],
        'azure': <Object?>[
          <String, Object>{'displayName': 'Sub A'},
          // 凭据包字段回声: tenant_id/subscription_id 不是服务器
          // 确认的 tenantId, 拒绝。
          <String, Object>{
            'tenant_id': '11111111-2222-3333-4444-555555555555',
            'subscription_id': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'displayName': 'Sub A',
          },
          <String, Object>{
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'displayName': 'Sub A',
          },
          <String, Object>{
            'tenantId': '11111111-2222-3333-4444-555555555555',
            'displayName': 'Sub A',
          },
          <String, Object>{
            'tenantId': 123,
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
          },
          <String, Object>{
            'tenantId': '11111111-2222-3333-4444-555555555555',
            'subscriptionId': 'bbbbbbbb-cccc-dddd-eeee-ffffffffffff',
          },
          <String, Object>{
            'tenantId': '99999999-8888-7777-6666-555555555555',
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
          },
          <String, Object>{
            'id': '/subscriptions/bbbbbbbb-cccc-dddd-eeee-ffffffffffff',
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'data': <String, Object>{
              'tenantId': '11111111-2222-3333-4444-555555555555',
              'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            },
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/extra',
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': 123,
            'subscriptionId': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          // F9: subscriptionId 在场坏形状 + 合法资源 id, 不许
          // 静默回退资源 id 落盘 (共享解析器整体拒绝)。
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': 123,
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': 'bad sub!',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': <String>[
              'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            ],
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          // F9 兄弟变体: 空串/bool/map/带空白/带斜杠同样在场
          // 坏形状, 不许越过损坏字段捞资源 id。
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': '',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': true,
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': <String, String>{
              'id': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            },
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': ' aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee ',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
          <String, Object>{
            'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'subscriptionId': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-'
                'eeeeeeeeeeee',
            'tenantId': '11111111-2222-3333-4444-555555555555',
          },
        ],
        'gcp': <Object?>[
          <String, Object>{'projects': <Object>[]},
          <String, Object>{'projects': 'my-project-1'},
          <String, Object>{},
          <Object>[
            <String, Object>{'projectId': 'my-project-1'},
          ],
          <String, Object>{
            'projects': <Object>[
              <String, Object>{'name': 'My Project'},
            ],
          },
          <String, Object>{
            'projects': <Object>[
              <String, Object>{'projectId': 123, 'name': 'My Project'},
            ],
          },
          <String, Object>{
            'projects': <Object>[
              <String, Object>{'projectId': 'projects/my-project-1'},
            ],
          },
          <String, Object>{
            'projects': <Object>[
              <String, Object>{'projectId': 'my project'},
            ],
          },
          <String, Object>{
            'projects': <Object>['my-project-1'],
          },
          // 首项坏、次项好: 不往后捞, 拒绝。
          <String, Object>{
            'projects': <Object>[
              <String, Object>{'name': 'Bad First'},
              <String, Object>{'projectId': 'my-project-1'},
            ],
          },
          <String, Object>{
            'data': <String, Object>{
              'projects': <Object>[
                <String, Object>{'projectId': 'my-project-1'},
              ],
            },
          },
        ],
        'sentry': <Object?>[
          <Object>[],
          <String, Object>{'slug': 'fleet-org', 'name': 'Fleet Org'},
          <Object>[
            <String, Object>{'name': 'Fleet Org'},
          ],
          <Object>[
            <String, Object>{'slug': 'fleet org', 'name': 'Fleet Org'},
          ],
          <Object>[
            <String, Object>{'slug': 'ｆｌｅｅｔ', 'name': 'Fleet Org'},
          ],
          <Object>[
            <String, Object>{'slug': '', 'id': ''},
          ],
          <Object>[
            <String, Object>{'slug': true, 'id': false},
          ],
          <Object>['fleet-org'],
          // F8: 在场坏 slug/id 不切换表示法。
          <Object>[
            <String, Object>{'slug': 'fleet org', 'id': '42'},
          ],
          <Object>[
            <String, Object>{'slug': 'fleet-org', 'id': 'bad'},
          ],
          <Object>[
            <String, Object>{'slug': 'fleet-org', 'id': 42.0},
          ],
          <Object>[
            <String, Object>{'slug': 'fleet-org', 'id': '9007199254740992'},
          ],
          <Object>[
            <String, Object>{'slug': 123, 'id': '42'},
          ],
          // 首项坏、次项好: 不往后捞, 拒绝。
          <Object>[
            <String, Object>{'name': 'Bad First'},
            <String, Object>{'slug': 'fleet-org', 'name': 'Fleet Org'},
          ],
        ],
      };
      int cases = 0;
      for (final MapEntry<String, List<Object?>> fam in familyBad.entries) {
        for (final Object? body in <Object?>[
          ...commonBad,
          ...fam.value,
        ]) {
          cases++;
          final _MemorySecretStore secrets = _MemorySecretStore();
          final _RawAdapter adapter = adapterFor(fam.key, body);
          final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
          await expectLater(
            store.connect(thirdPartyDefById(fam.key)!, legal[fam.key]!.key),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '${fam.key} body=$body',
          );
          expect(secrets.values, isEmpty, reason: '${fam.key} body=$body 零落盘');
        }
      }
      // 矩阵规模自证: 通用 7x7 + 各家专属变体。
      expect(cases, greaterThanOrEqualTo(110));
    });

    test('同稳定 id 改名重连不重复, 同名异账号不覆盖 (七家)', () async {
      // 第二账号形状: label 与第一账号相同, 稳定 id 不同。
      final Map<String, ({String key, Object? body, String stableId})> second =
          <String, ({String key, Object? body, String stableId})>{
        'salesforce': (
          key: sfKey,
          body: <String, Object>{
            'organization_id': '00Dyy0000002hF',
            'email': 'a@example.com',
          },
          stableId: 'salesforce:org:00Dyy0000002hF',
        ),
        'hubspot': (
          key: 'pat-test-2',
          body: <String, Object>{'portalId': '67890'},
          stableId: 'hubspot:portal:67890',
        ),
        'vercel': (
          key: 'vercel-token-2',
          body: <String, Object>{
            'user': <String, Object>{'id': 'user_456', 'username': 'octo'},
          },
          stableId: 'vercel:user:user_456',
        ),
        'aws': (
          key: awsKey,
          body: '<GetCallerIdentityResponse><GetCallerIdentityResult>'
              '<Arn>arn:aws:iam::210987654321:user/octo</Arn>'
              '<Account>210987654321</Account>'
              '</GetCallerIdentityResult></GetCallerIdentityResponse>',
          stableId: 'aws:account:210987654321',
        ),
        'azure': (
          key: azureKey2,
          body: <String, Object>{
            'subscriptionId': 'bbbbbbbb-cccc-dddd-eeee-ffffffffffff',
            'tenantId': '11111111-2222-3333-4444-555555555555',
            'displayName': 'Sub A',
          },
          stableId: 'azure:11111111-2222-3333-4444-555555555555|'
              'bbbbbbbb-cccc-dddd-eeee-ffffffffffff',
        ),
        'gcp': (
          key: 'gcp-token-2',
          body: <String, Object>{
            'projects': <Object>[
              <String, Object>{
                'projectId': 'other-project-2',
                'name': 'My Project',
              },
            ],
          },
          stableId: 'gcp:project:other-project-2',
        ),
        'sentry': (
          key: 'sentry-token-2',
          body: <Object>[
            <String, Object>{
              'id': '43',
              'slug': 'other-org',
              'name': 'Fleet Org'
            },
          ],
          stableId: 'sentry:org-id:43',
        ),
      };
      for (final String id in legal.keys) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        final List<Object?> bodies = <Object?>[
          legal[id]!.body,
          second[id]!.body,
          legal[id]!.body,
        ];
        int seq = 0;
        final _RawAdapter adapter = _RawAdapter((RequestOptions o) {
          if (o.uri.host == 'login.microsoftonline.com') {
            return (
              status: 200,
              body: jsonEncode(<String, Object>{
                'access_token': 'azure-access-token',
              }),
              contentType: Headers.jsonContentType,
            );
          }
          final Object? body = bodies[seq++];
          return (
            status: 200,
            body: body is String ? body : jsonEncode(body),
            contentType: id == 'aws' ? 'text/xml' : Headers.jsonContentType,
          );
        });
        final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
        final ThirdPartyConnectorDef def = thirdPartyDefById(id)!;
        await store.connect(def, legal[id]!.key);
        ThirdPartyConnection conn = await store.connect(def, second[id]!.key);
        expect(conn.accounts.length, 2, reason: '$id 同名异账号');
        expect(
          conn.accounts.map((ThirdPartyAccount a) => a.stableId),
          containsAll(<String>[legal[id]!.stableId, second[id]!.stableId]),
          reason: id,
        );
        // 第一账号重连: 仍 2 条, 不新增不覆盖第二账号。
        conn = await store.connect(def, legal[id]!.key);
        expect(conn.accounts.length, 2, reason: '$id 重连不重复');
      }
    });

    test('非 200 即使带合法 id 也拒绝零落盘; Azure 令牌坏形状不查订阅', () async {
      for (final String id in legal.keys) {
        for (final int status in <int>[201, 204, 301, 401, 500]) {
          final _MemorySecretStore secrets = _MemorySecretStore();
          final _RawAdapter adapter =
              adapterFor(id, legal[id]!.body, status: status);
          final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
          await expectLater(
            store.connect(thirdPartyDefById(id)!, legal[id]!.key),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: '$id HTTP $status',
          );
          expect(secrets.values, isEmpty, reason: '$id HTTP $status');
        }
      }
      // Azure 令牌响应无 access_token: 拒绝且不发订阅请求。
      final _MemorySecretStore secrets = _MemorySecretStore();
      final _RawAdapter adapter = _RawAdapter((RequestOptions o) {
        return (
          status: 200,
          body: jsonEncode(<String, Object>{'token_type': 'Bearer'}),
          contentType: Headers.jsonContentType,
        );
      });
      final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
      await expectLater(
        store.connect(thirdPartyDefById('azure')!, azureKey),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(adapter.requests.length, 1);
      expect(secrets.values, isEmpty);
    });

    test('GCP 无可见项目: 两个令牌都拒绝, 不塌缩成共享条目', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final _RawAdapter adapter = adapterFor(
        'gcp',
        <String, Object>{'projects': <Object>[]},
      );
      final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
      for (final String token in <String>['gcp-token-a', 'gcp-token-b']) {
        await expectLater(
          store.connect(thirdPartyDefById('gcp')!, token),
          throwsA(isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            contains('没有可见项目'),
          )),
        );
      }
      expect(secrets.values, isEmpty);
      expect(
          gcpAccountLabel(<String, Object>{'projects': <Object>[]}), '无可见项目');
      expect(gcpStableId(<String, Object>{'projects': <Object>[]}), isNull);
    });

    test('显式落盘路径同样 fail-closed: 只有 label 不给 stableId', () async {
      for (final String id in legal.keys) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        final ThirdPartyConnectorStore store =
            ThirdPartyConnectorStore(secrets: secrets);
        await expectLater(
          store.connectVerified(
            thirdPartyDefById(id)!,
            legal[id]!.key,
            label: legal[id]!.label,
          ),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: id,
        );
        expect(secrets.values, isEmpty, reason: id);
      }
    });

    test('深嵌套/重复键走真实 JSON 解码路径不爆栈不捞取', () async {
      // Vercel 200000 层 user 嵌套原始 JSON: 深度帽拒绝, 无原始
      // 错误逃逸, 零落盘。
      final String deep = '${'{"user":' * 200000}'
          '{"id":"user_1","username":"octo"}'
          '${'}' * 200000}';
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          storeFor(secrets, adapterFor('vercel', deep));
      await expectLater(
        store.connect(thirdPartyDefById('vercel')!, 'vercel-token'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets.values, isEmpty);
      // HubSpot portalId 藏在深层包裹里: 不深搜, 拒绝。
      final String wrapped = '${'{"data":' * 5000}'
          '{"portalId":12345}'
          '${'}' * 5000}';
      final _MemorySecretStore secrets2 = _MemorySecretStore();
      final ThirdPartyConnectorStore store2 =
          storeFor(secrets2, adapterFor('hubspot', wrapped));
      await expectLater(
        store2.connect(thirdPartyDefById('hubspot')!, 'pat-test'),
        throwsA(isA<ThirdPartyConnectException>()),
      );
      expect(secrets2.values, isEmpty);
      // 重复键: JSON 解码后键确定性取后值, 身份与 label 一致。
      final _MemorySecretStore secrets3 = _MemorySecretStore();
      final ThirdPartyConnectorStore store3 = storeFor(
        secrets3,
        adapterFor('hubspot', '{"portalId":111,"portalId":222}'),
      );
      final ThirdPartyConnection conn =
          await store3.connect(thirdPartyDefById('hubspot')!, 'pat-test');
      expect(conn.accounts.single.stableId, 'hubspot:portal:222');
      expect(conn.accounts.single.accountLabel, 'Portal 222');
    });

    test('各家 whoami 标识与稳定 id 解析 (规范化单源)', () {
      expect(salesforceAccountLabel(<String, Object>{'email': 'a@b.com'}),
          'a@b.com');
      expect(
        salesforceStableId(<String, Object>{
          'sub': 'https://login.salesforce.com/id/00Dxx0000001gE/005xx',
        }),
        'salesforce:org:00Dxx0000001gE',
      );
      expect(hubspotAccountLabel(<String, Object>{'portalId': 12345}),
          'Portal 12345');
      expect(hubspotStableId(<String, Object>{'portalId': '0042'}),
          'hubspot:portal:42');
      expect(
          vercelAccountLabel(<String, Object>{
            'user': <String, Object>{'username': 'octo'}
          }),
          'octo');
      // team 范围令牌: 无 user id 回退 team id, 不回退 label。
      expect(
        vercelStableId(<String, Object>{
          'user': <String, Object>{'username': 'octo'},
          'team': <String, Object>{'id': 'team_9', 'name': 'Fleet'},
        }),
        'vercel:team:team_9',
      );
      expect(
        vercelStableId(<String, Object>{
          'team': <String, Object>{'id': 'team_9', 'slug': 'fleet'},
        }),
        'vercel:team:team_9',
      );
      expect(
          sentryAccountLabel(<Object>[
            <String, Object>{'name': 'Fleet Org', 'slug': 'fleet'}
          ]),
          'Fleet Org');
      expect(sentryAccountLabel(<Object>[]), isNull);
      expect(
        sentryStableId(<Object>[
          <String, Object>{'id': '0042'},
        ]),
        'sentry:org-id:42',
      );
      expect(
          gcpAccountLabel(<String, Object>{
            'projects': <Object>[
              <String, Object>{'name': 'My Project', 'projectId': 'p1'}
            ]
          }),
          'My Project');
      expect(
        gcpStableId(<String, Object>{
          'projects': <Object>[
            <String, Object>{'projectId': 'My-Project-1'},
          ],
        }),
        'gcp:project:my-project-1',
      );
      expect(
          azureAccountLabel(<String, Object>{'displayName': 'Sub A'}), 'Sub A');
      expect(
        azureStableId(<String, Object>{
          'id': '/subscriptions/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE',
          'tenantId': 'contoso.onmicrosoft.com',
        }),
        'azure:contoso.onmicrosoft.com|'
        'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      );
      expect(
          awsAccountLabel(
              '<GetCallerIdentityResponse><GetCallerIdentityResult>'
              '<Arn>arn:aws:iam::123:user/octo</Arn>'
              '<Account>123</Account></GetCallerIdentityResult>'
              '</GetCallerIdentityResponse>'),
          'arn:aws:iam::123:user/octo');
      expect(
          awsStableId('<GetCallerIdentityResponse>'
              '<GetCallerIdentityResult>'
              '<Account>000000000123</Account>'
              '</GetCallerIdentityResult></GetCallerIdentityResponse>'),
          'aws:account:000000000123');
      // F6: 裸 Account 不再捞取。
      expect(awsStableId('<Account>000000000123</Account>'), isNull);
      expect(awsAccountLabel('<Account>000000000123</Account>'), isNull);
    });

    test('F5-F9 共享规则: 在场坏形状/不一致拒绝, 规范形去重', () {
      // F5: 15/18 位 org 规范形同一条目; test/force.com 主机合法。
      expect(
        salesforceStableId(<String, Object>{
          'organization_id': '00Dxx0000001gEAAAA',
        }),
        'salesforce:org:00Dxx0000001gEA',
      );
      expect(
        salesforceStableId(<String, Object>{
          'organization_id': '00Dxx0000001gEA',
          'sub':
              'https://test.salesforce.com/id/00Dxx0000001gEAAAA/005xx000001',
        }),
        'salesforce:org:00Dxx0000001gEA',
      );
      expect(
        salesforceStableId(<String, Object>{
          'sub': 'https://acme.my.force.com/id/00Dxx0000001gE/005xx000001',
        }),
        'salesforce:org:00Dxx0000001gE',
      );
      // F6: 官方 xmlns + UserId + ResponseMetadata 合法。
      expect(
        awsStableId(
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<GetCallerIdentityResponse '
            'xmlns="https://sts.amazonaws.com/doc/2011-06-15/">'
            '<GetCallerIdentityResult>'
            '<Arn>arn:aws:iam::123456789012:user/octo</Arn>'
            '<UserId>AIDAEXAMPLE</UserId>'
            '<Account>123456789012</Account>'
            '</GetCallerIdentityResult>'
            '<ResponseMetadata><RequestId>req-1</RequestId>'
            '</ResponseMetadata></GetCallerIdentityResponse>'),
        'aws:account:123456789012',
      );
      // F7: team 多处同值一致可回退; user 合法 + team 同值不拒。
      // (team 范围令牌 /v2/user 真形状未实测, UNKNOWN; 此处只
      // 固定已记录的 team.id / user.teamId 位置语义。)
      expect(
        vercelStableId(<String, Object>{
          'user': <String, Object>{'username': 'octo', 'teamId': 'team_9'},
          'team': <String, Object>{'id': 'team_9'},
        }),
        'vercel:team:team_9',
      );
      expect(
        vercelStableId(<String, Object>{
          'user': <String, Object>{
            'id': 'user_123',
            'username': 'octo',
            'team': <String, Object>{'id': 'team_9'},
          },
          'team': <String, Object>{'id': 'team_9'},
        }),
        'vercel:user:user_123',
      );
      // F8: 数字 id 规范形优先于 slug, 改 slug 不换身份;
      // slug-only 仍可用。
      expect(
        sentryStableId(<Object>[
          <String, Object>{'id': '0042', 'slug': 'renamed-org'},
        ]),
        'sentry:org-id:42',
      );
      expect(
        sentryStableId(<Object>[
          <String, Object>{'slug': 'Fleet-Org'},
        ]),
        'sentry:org:fleet-org',
      );
      // F9: subscriptionId 缺失才回退资源 id; 两处同值 (大小写
      // 折叠后一致) 合法; 在场坏形状不回退 (矩阵端到端覆盖)。
      expect(
        azureStableId(<String, Object>{
          'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
          'tenantId': '11111111-2222-3333-4444-555555555555',
        }),
        'azure:11111111-2222-3333-4444-555555555555|'
        'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      );
      expect(
        azureStableId(<String, Object>{
          'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
          'subscriptionId': 'AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE',
          'tenantId': '11111111-2222-3333-4444-555555555555',
        }),
        'azure:11111111-2222-3333-4444-555555555555|'
        'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      );
    });

    test('F9 Azure subscriptionId 缺失时回退资源 id 合法落盘', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final _RawAdapter adapter = adapterFor('azure', <String, Object>{
        'id': '/subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
        'tenantId': '11111111-2222-3333-4444-555555555555',
        'displayName': 'Sub A',
      });
      final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
      final ThirdPartyConnection conn = await store.connect(
        thirdPartyDefById('azure')!,
        azureKey,
      );
      expect(
        conn.accounts.single.stableId,
        'azure:11111111-2222-3333-4444-555555555555|'
        'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      );
      expect(await store.readKey('azure'), azureKey);
    });

    test('HubSpot portalId 坏形状 null 不抛错, num/字符串上限统一 (F1)', () {
      for (final Object? bad in <Object?>[
        double.infinity,
        double.negativeInfinity,
        double.nan,
        1.5,
        0,
        0.0,
        -3,
        true,
        false,
        'abc',
        '1.5',
        '0',
        '-3',
        '',
        '  ',
        null,
        '9007199254740992',
        '99999999999999999999999999',
        9007199254740992,
      ]) {
        expect(hubspotAccountLabel(<String, Object?>{'portalId': bad}), isNull,
            reason: '$bad');
        expect(hubspotStableId(<String, Object?>{'portalId': bad}), isNull,
            reason: '$bad');
      }
      expect(hubspotAccountLabel(<String, Object>{'portalId': 12345}),
          'Portal 12345');
      expect(hubspotAccountLabel(<String, Object>{'portalId': 12345.0}),
          'Portal 12345');
      expect(hubspotAccountLabel(<String, Object>{'portalId': '12345'}),
          'Portal 12345');
      expect(hubspotAccountLabel(<String, Object>{'portalId': ' 12345 '}),
          'Portal 12345');
      expect(hubspotStableId(<String, Object>{'portalId': '9007199254740991'}),
          'hubspot:portal:9007199254740991');
      expect(hubspotStableId(<String, Object>{'portalId': 9007199254740991}),
          'hubspot:portal:9007199254740991');
    });

    test('Vercel user 深嵌套迭代深度帽 8 超帽 null 不爆栈 (F2)', () {
      Map<String, Object?> nest(int layers) {
        Map<String, Object?> current = <String, Object?>{
          'id': 'user_1',
          'username': 'octo'
        };
        for (int i = 0; i < layers; i++) {
          current = <String, Object?>{'user': current};
        }
        return current;
      }

      expect(vercelAccountLabel(nest(1)), 'octo');
      expect(vercelAccountLabel(nest(8)), 'octo');
      expect(vercelAccountLabel(nest(9)), isNull);
      expect(vercelAccountLabel(nest(200000)), isNull);
      expect(vercelStableId(nest(8)), 'vercel:user:user_1');
      expect(vercelStableId(nest(9)), isNull);
      expect(vercelStableId(nest(200000)), isNull);
      final Map<String, Object?> cyclic = <String, Object?>{};
      cyclic['user'] = cyclic;
      expect(vercelAccountLabel(cyclic), isNull);
      expect(vercelStableId(cyclic), isNull);
    });

    test('AWS STS 端点按分区选后缀含中国区 (F3)', () {
      expect(awsStsHost('cn-north-1'), 'sts.cn-north-1.amazonaws.com.cn');
      expect(
          awsStsHost('cn-northwest-1'), 'sts.cn-northwest-1.amazonaws.com.cn');
      expect(awsStsHost('us-east-1'), 'sts.amazonaws.com');
      expect(awsStsHost('eu-west-1'), 'sts.eu-west-1.amazonaws.com');
      expect(awsStsHost('us-gov-west-1'), 'sts.us-gov-west-1.amazonaws.com');
    });

    test('Salesforce instance_url 只许官方域名拒 userinfo/非443', () {
      final ThirdPartyConnectorDef sf = thirdPartyDefById('salesforce')!;
      expect(salesforceInstanceBase(sf, 'https://acme.my.salesforce.com/'),
          'https://acme.my.salesforce.com');
      expect(salesforceInstanceBase(sf, 'https://acme.my.salesforce.com:443/'),
          'https://acme.my.salesforce.com');
      for (final String bad in <String>[
        'https://evil.example.com',
        'http://acme.my.salesforce.com',
        'https://user@acme.my.salesforce.com',
        'https://user:pass@acme.my.salesforce.com',
        'https://acme.my.salesforce.com:8443',
        'https://acme.my.salesforce.com:80',
        'https://acme.my.salesforce.com.evil.example.com',
        'https://evil-salesforce.com',
      ]) {
        expect(() => salesforceInstanceBase(sf, bad),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: bad);
      }
    });

    test('Azure tenant 拒 dot 段且入 URL 编码', () {
      expect(azureTokenUrl('contoso.onmicrosoft.com'),
          'https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/token');
      expect(azureTokenUrl('12345678-1234-1234-1234-123456789abc'),
          contains('/12345678-1234-1234-1234-123456789abc/'));
      for (final String bad in <String>[
        '..',
        '.',
        'a..b',
        '.a',
        'a.',
        'a/b',
        'a b',
        'a%2fb',
      ]) {
        expect(() => azureTokenUrl(bad),
            throwsA(isA<ThirdPartyConnectException>()),
            reason: bad);
      }
    });

    test('多字段凭据 JSON 解析与缺字段报错不带原文, 坏形状不发请求', () async {
      final ThirdPartyConnectorDef aws = thirdPartyDefById('aws')!;
      final Map<String, String> bundle = parseCredentialBundle(
        aws,
        '{"access_key_id":"AKIAX","secret_access_key":"shh"}',
        <String>['access_key_id', 'secret_access_key'],
      );
      expect(bundle['access_key_id'], 'AKIAX');
      expect(
        () => parseCredentialBundle(
            aws, '{"access_key_id":"AKIAX"}', <String>['secret_access_key']),
        throwsA(isA<ThirdPartyConnectException>().having(
          (ThirdPartyConnectException e) => e.message,
          'message',
          allOf(contains('secret_access_key'), isNot(contains('AKIAX'))),
        )),
      );
      for (final String bad in <String>[
        'not-json',
        '[]',
        '"aws-secret"',
        '123',
        'null',
        '{"access_key_id":{"nested":"AKIAX"},"secret_access_key":"shh"}',
        '{"access_key_id":123,"secret_access_key":"shh"}',
        '{"access_key_id":["AKIAX"],"secret_access_key":"shh"}',
        '{"access_key_id":"AKIA X","secret_access_key":"shh"}',
      ]) {
        expect(
          () => parseCredentialBundle(
              aws, bad, <String>['access_key_id', 'secret_access_key']),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: bad,
        );
      }
      // 凭据坏形状 / 官方域名外 / region 注入: 本地拒绝不发请求。
      final List<({String id, String key})> noRequest =
          <({String id, String key})>[
        (
          id: 'salesforce',
          key: '{"instance_url":"https://evil.example.com",'
              '"access_token":"sf-token"}',
        ),
        (
          id: 'aws',
          key: '{"access_key_id":"AKIAX","secret_access_key":"shh",'
              '"region":"us-east-1.evil.example.com"}',
        ),
        (
          id: 'azure',
          key: '{"tenant_id":"..","client_id":"c","client_secret":"s",'
              '"subscription_id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}',
        ),
      ];
      for (final ({String id, String key}) c in noRequest) {
        final _MemorySecretStore secrets = _MemorySecretStore();
        final _RawAdapter adapter = adapterFor(c.id, legal[c.id]!.body);
        final ThirdPartyConnectorStore store = storeFor(secrets, adapter);
        await expectLater(
          store.connect(thirdPartyDefById(c.id)!, c.key),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: c.id,
        );
        expect(adapter.requests, isEmpty, reason: c.id);
        expect(secrets.values, isEmpty, reason: c.id);
      }
    });

    test('AWS SigV4 签名向量', () {
      final String auth = awsSigV4Authorization(
        accessKeyId: 'AKIAEXAMPLE',
        secretAccessKey: 'test-secret',
        region: 'us-east-1',
        host: 'sts.amazonaws.com',
        body: 'Action=GetCallerIdentity&Version=2011-06-15',
        nowUtc: DateTime.utc(2026, 12, 17, 12),
      );
      expect(
          auth,
          'AWS4-HMAC-SHA256 '
          'Credential=AKIAEXAMPLE/20261217/us-east-1/sts/aws4_request, '
          'SignedHeaders=content-type;host;x-amz-date, '
          'Signature=615ce1818646aeb7dc87ed36fb2bee6a3198da4cad59762f8368498c23b4ded8');
    });
  });
  group('第6批官方校验 (假适配器, 不联网)', () {
    Future<({String? label, RequestOptions req})> runVerify(
      String id,
      Object body, {
      int status = 200,
    }) async {
      final _FakeAdapter adapter = _FakeAdapter(body, status: status);
      final Dio dio = Dio()..httpClientAdapter = adapter;
      final ThirdPartyVerifiedAccount? verified = await verifyThirdPartyKey(
        thirdPartyDefById(id)!,
        'test-secret-key',
        dio: dio,
      );
      return (label: verified?.label, req: adapter.last!);
    }

    test('模型 API 四家走官方 models 探活, 密钥只进请求头', () async {
      final Map<String, String> urls = <String, String>{
        'openai-api': 'https://api.openai.com/v1/models',
        'anthropic-api': 'https://api.anthropic.com/v1/models?limit=1000',
        'grok-api': 'https://api.x.ai/v1/models',
        'perplexity-api':
            'https://api.perplexity.ai/orchestrator/v1/models',
      };
      for (final MapEntry<String, String> e in urls.entries) {
        final ({String? label, RequestOptions req}) r = await runVerify(
          e.key,
          <String, Object?>{
            'data': <Object?>[<String, String>{'id': 'm1'}, <String, String>{'id': 'm2'}],
          },
        );
        expect(r.label, '可用模型 2 个', reason: e.key);
        expect(r.req.uri.toString(), e.value, reason: e.key);
        expect(r.req.uri.toString(), isNot(contains('test-secret-key')),
            reason: e.key);
        final String auth = e.key == 'anthropic-api'
            ? '${r.req.headers['x-api-key']}'
            : '${r.req.headers['Authorization']}';
        expect(auth, contains('test-secret-key'), reason: e.key);
      }
      final ({String? label, RequestOptions req}) a = await runVerify(
        'anthropic-api',
        <String, Object?>{'data': <Object?>[]},
      );
      expect(a.req.headers['anthropic-version'], '2023-06-01');
    });

    test('YouTube 粘贴令牌走 channels mine 校验并显示频道名', () async {
      final ({String? label, RequestOptions req}) r = await runVerify(
        'youtube',
        <String, Object?>{
          'items': <Object?>[
            <String, Object?>{
              'id': 'UC-mine',
              'snippet': <String, String>{'title': 'My Channel'},
            },
          ],
        },
      );
      expect(r.label, 'My Channel');
      expect(r.req.uri.host, 'www.googleapis.com');
      expect(r.req.uri.path, '/youtube/v3/channels');
      expect(r.req.uri.queryParameters['mine'], 'true');
      expect(r.req.headers['Authorization'], 'Bearer test-secret-key');
    });

    test('密钥被拒 (401) 抛错且文案不带密钥', () async {
      await expectLater(
        runVerify('openai-api', <String, Object?>{}, status: 401),
        throwsA(
          isA<ThirdPartyConnectException>().having(
            (ThirdPartyConnectException e) => e.message,
            'message',
            isNot(contains('test-secret-key')),
          ),
        ),
      );
    });

    test('社交 comingSoon 不能连接, 校验不发请求', () async {
      final _MemorySecretStore secrets = _MemorySecretStore();
      final ThirdPartyConnectorStore store =
          ThirdPartyConnectorStore(secrets: secrets);
      for (final String id in <String>[
        'x',
        'instagram',
        'tiktok',
        'linkedin',
        'reddit',
      ]) {
        await expectLater(
          store.connect(thirdPartyDefById(id)!, 'whatever'),
          throwsA(isA<ThirdPartyConnectException>()),
          reason: id,
        );
      }
      expect(secrets.values, isEmpty);
    });

    test('模型列表/频道响应形状不对返回 null 不抛', () {
      expect(modelListAccountLabel(<String, Object?>{'data': 'x'}), isNull);
      expect(modelListAccountLabel(null), isNull);
      expect(youtubeAccountLabel(<String, Object?>{'items': <Object?>[]}),
          isNull);
      expect(youtubeAccountLabel('x'), isNull);
      // 频道 id 是身份, 频道名只是展示; 无 id 时身份为空不猜。
      final ThirdPartyVerifiedAccount withId = youtubeVerifiedAccount(
        <String, Object?>{
          'items': <Object?>[
            <String, Object?>{
              'id': 'UC-1',
              'snippet': <String, String>{'title': 'Same Name'},
            },
          ],
        },
      );
      expect(withId.label, 'Same Name');
      expect(withId.identities, <String>['youtube-channel:UC-1']);
      expect(
        youtubeVerifiedAccount(<String, Object?>{'items': <Object?>[]})
            .identities,
        isEmpty,
      );
    });
  });
}

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this.body, {this.status = 200});

  final Object body;
  final int status;
  RequestOptions? last;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    last = options;
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}
