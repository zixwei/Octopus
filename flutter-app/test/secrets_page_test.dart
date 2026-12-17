import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';
import 'dart:convert';

import 'package:octopus/pages/secrets_page.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient() : super(authStore: AuthStore());

  String? putName;
  List<String>? putAgentIds;
  bool putValueSeen = false;
  String? putValue;
  bool? putKeepSensitiveFields;
  bool withSmtp = false;
  bool detailFails = false;
  // degraded-200 (#mcmor2 F1-R): detail 成功但 fields 不完整。
  // 经 SecretDetail.fromJson 走真实解析, 非对象 fields 折成空 map;
  // password_set 故意 false, 验 passwordSaved 靠 detailFailed 兜底。
  bool smtpFieldsOverride = false;
  Object? smtpFields;
  bool smtpPasswordSet = false;
  String? grantsName;
  List<String>? grantsAgentIds;
  String? deletedName;

  @override
  Future<List<SecretEntry>> listSecrets() async {
    return <SecretEntry>[
      if (withSmtp) const SecretEntry(name: 'octopus-wake-smtp'),
      SecretEntry(
        name: 'demo-api-key',
        agentIds: const <String>['xuse'],
        updatedAt: DateTime.utc(2026, 12, 13, 8),
      ),
      const SecretEntry(name: 'ungranted-key'),
    ];
  }

  @override
  Future<List<Agent>> listAgents() async {
    return const <Agent>[
      Agent(agentId: 'xuse', name: 'xuse', status: 'Active'),
      Agent(agentId: 'muse', name: 'muse', status: 'Active'),
    ];
  }

  @override
  @override
  Future<SecretDetail> getSecretDetail(String name) async {
    if (detailFails) throw Exception('405');
    if (name == 'octopus-wake-smtp' && smtpFieldsOverride) {
      return SecretDetail.fromJson(<String, dynamic>{
        'name': 'octopus-wake-smtp',
        'structured': true,
        'fields': smtpFields,
        'sensitive_field_names': <String>['password'],
        'password_set': smtpPasswordSet,
      });
    }
    if (name == 'octopus-wake-smtp') {
      return const SecretDetail(
        name: 'octopus-wake-smtp',
        structured: true,
        fields: <String, Object?>{
          'host': 'smtp.example.com',
          'port': 465,
          'username': 'old@example.com',
          'from': 'old@example.com',
          'use_ssl': true,
          'use_tls': true,
          'hub_url': 'https://hub.example.com',
        },
        sensitiveFieldNames: <String>['password'],
        passwordSet: true,
      );
    }
    return SecretDetail(
      name: name,
      structured: true,
      fields: const <String, Object?>{'username': 'demo-user'},
      sensitiveFieldNames: const <String>['password'],
      passwordSet: true,
    );
  }

  @override
  Future<SecretEntry> putSecret({
    required String name,
    required String value,
    List<String>? agentIds,
    bool keepSensitiveFields = false,
  }) async {
    putName = name;
    putAgentIds = agentIds;
    putValue = value;
    putKeepSensitiveFields = keepSensitiveFields;
    putValueSeen = value.isNotEmpty;
    return SecretEntry(name: name, agentIds: agentIds ?? const <String>[]);
  }

  @override
  Future<SecretEntry> setSecretGrants(
    String name,
    List<String> agentIds,
  ) async {
    grantsName = name;
    grantsAgentIds = agentIds;
    return SecretEntry(name: name, agentIds: agentIds);
  }

  @override
  Future<void> deleteSecret(String name) async {
    deletedName = name;
  }
}

Widget _wrap(ApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: const MaterialApp(home: Scaffold(body: SecretsPage())),
  );
}

void main() {
  test('SecretEntry.fromJson parses name and grants, carries no value', () {
    final SecretEntry entry = SecretEntry.fromJson(<String, dynamic>{
      'name': 'demo-api-key',
      'agent_ids': <String>['xuse', 'muse'],
      'created_at': '2026-12-13T08:00:00+00:00',
      'updated_at': '2026-12-13T09:00:00+00:00',
    });
    expect(entry.name, 'demo-api-key');
    expect(entry.agentIds, <String>['xuse', 'muse']);
    expect(entry.updatedAt, isNotNull);
  });

  testWidgets('SecretsPage shows names and grants only',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(_FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('密钥库'), findsOneWidget);
    expect(find.text('demo-api-key'), findsOneWidget);
    expect(find.text('ungranted-key'), findsOneWidget);
    expect(find.text('xuse'), findsOneWidget); // granted chip
    expect(find.text('还没授权给任何成员, 谁都取不到。'), findsOneWidget);
    expect(find.text('新增密钥'), findsOneWidget);
  });

  testWidgets('add dialog saves name, value and grants',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新增密钥'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final Finder fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'new-key');
    await tester.enterText(fields.at(1), 'fake-test-value');
    await tester.tap(find.text('muse'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pump();
    // 等对话框退出动画 + 控制器延迟释放 (400ms) 走完, 否则
    // fake async 报 Timer still pending。
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'new-key');
    expect(client.putValueSeen, isTrue);
    expect(client.putAgentIds, <String>['muse']);
  });

  testWidgets('grants dialog replaces the grant set',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('授权').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // xuse starts checked; uncheck it, check muse instead.
    await tester.tap(find.text('xuse').last);
    await tester.pump();
    await tester.tap(find.text('muse'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.grantsName, 'demo-api-key');
    expect(client.grantsAgentIds, <String>['muse']);
  });

  test('SecretDetail.fromJson keeps fields, carries no password', () {
    final SecretDetail detail = SecretDetail.fromJson(<String, dynamic>{
      'name': 'octopus-wake-smtp',
      'structured': true,
      'fields': <String, dynamic>{
        'host': 'smtp.example.com',
        'port': 465,
        'username': 'old@example.com',
        'use_ssl': true,
      },
      'sensitive_field_names': <String>['password'],
      'password_set': true,
    });
    expect(detail.fieldText('host'), 'smtp.example.com');
    expect(detail.fieldText('port'), '465');
    expect(detail.fieldBool('use_ssl'), isTrue);
    expect(detail.passwordSet, isTrue);
    expect(detail.fields.containsKey('password'), isFalse);
  });

  testWidgets(
      'saved SMTP item echoes non-password fields, password blank, '
      'changing account keeps password', (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()..withSmtp = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('更新发信账号'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('smtp.example.com'), findsOneWidget);
    expect(find.text('old@example.com'), findsNWidgets(2));
    expect(find.text('已设置, 留空不修改'), findsOneWidget);
    final Finder fields = find.byType(TextField);
    final TextField passwordField = tester.widget<TextField>(fields.at(3));
    expect(passwordField.controller!.text, isEmpty);
    expect(passwordField.obscureText, isTrue);
    await tester.enterText(fields.at(2), 'new@example.com');
    await tester.enterText(fields.at(4), 'new@example.com');
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'octopus-wake-smtp');
    expect(client.putKeepSensitiveFields, isTrue);
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent['username'], 'new@example.com');
    expect(sent['password'], '');
    expect(sent['host'], 'smtp.example.com');
    // 详情成功时照旧送全字段, intentional clear 语义不回归。
    expect(sent['port'], 465);
    expect(sent['use_ssl'], isTrue);
    expect(sent['use_tls'], isTrue);
    expect(sent['hub_url'], 'https://hub.example.com');
  });

  testWidgets('saved generic item shows fields, blank save keeps value',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('demo-api-key'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('username: demo-user'), findsOneWidget);
    expect(find.textContaining('密码字段已设置'), findsOneWidget);
    await tester.tap(find.text('保存'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, isNull);
  });

  testWidgets(
      'SMTP card tap still opens edit when detail fetch fails (old Hub), '
      'blank password keeps saved', (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..detailFails = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('唤醒发信 (SMTP)'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('暂时拉不到'), findsOneWidget);
    final Finder fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'smtp.example.com');
    await tester.enterText(fields.at(2), 'new@example.com');
    await tester.enterText(fields.at(4), 'new@example.com');
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'octopus-wake-smtp');
    expect(client.putKeepSensitiveFields, isTrue);
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent['username'], 'new@example.com');
    // wuse PR #293 F1: detailFailed 时留空/没改的字段省略不送,
    // Hub merge 保留已存值; 送 '' 会清账号密码与 Hub 地址,
    // 送默认 port/SSL 会覆盖已存非默认配置。
    expect(sent.containsKey('password'), isFalse);
    expect(sent.containsKey('port'), isFalse);
    expect(sent.containsKey('use_ssl'), isFalse);
    expect(sent.containsKey('use_tls'), isFalse);
    expect(sent.containsKey('hub_url'), isFalse);
  });

  testWidgets(
      'detailFailed save with only host/from sends no overwriting fields',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..detailFails = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('更新发信账号'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final Finder fields = find.byType(TextField);
    // 只填 host/from; username/password/hub_url 留空,
    // port 465 与 SSL/STARTTLS 开都是未改动的默认值。
    await tester.enterText(fields.at(0), 'smtp.example.com');
    await tester.enterText(fields.at(4), 'sender@example.com');
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'octopus-wake-smtp');
    expect(client.putKeepSensitiveFields, isTrue);
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent.keys.toSet(), <String>{'host', 'from'});
    expect(sent['host'], 'smtp.example.com');
    expect(sent['from'], 'sender@example.com');
  });

  testWidgets(
      'detailFailed save sends only fields the user actually edited',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..detailFails = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('更新发信账号'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final Finder fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'smtp.example.com');
    await tester.enterText(fields.at(1), '587');
    // 只改密码不填账号: 省略 username 保留已存账号, 新密码照送。
    await tester.enterText(fields.at(3), 'new-app-password');
    await tester.enterText(fields.at(4), 'sender@example.com');
    await tester.enterText(fields.at(5), 'https://hub.example.com');
    await tester.ensureVisible(find.byType(Switch).first);
    await tester.tap(find.byType(Switch).first);
    await tester.pump();
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent['port'], 587);
    expect(sent['password'], 'new-app-password');
    expect(sent['hub_url'], 'https://hub.example.com');
    expect(sent['use_ssl'], isFalse);
    expect(sent.containsKey('username'), isFalse);
    // 没碰过的 STARTTLS 仍省略, 不以默认值覆盖已存配置。
    expect(sent.containsKey('use_tls'), isFalse);
  });

  testWidgets('generic card tap opens when detail fetch fails, blank keeps',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()..detailFails = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('demo-api-key'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('暂时拉不到'), findsOneWidget);
    await tester.tap(find.text('保存'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, isNull);
  });

  // #mcmor2 F1-R: detail 200 但 fields 不完整 (降级响应) 时必须
  // 按 detailFailed 省略分支保存, 不能全量 payload 清掉已存
  // SMTP 账号密码。四种不完整形状逐一验: payload keys 恰
  // {host, from} 且 keepSensitiveFields=true。
  final Map<String, Object?> degradedCases = <String, Object?>{
    'missing username key': <String, Object?>{
      'host': 'smtp.example.com',
      'port': 587,
      'from': 'sender@example.com',
      'use_ssl': false,
      'use_tls': true,
      'hub_url': '',
    },
    'empty fields map': <String, Object?>{},
    'empty username': <String, Object?>{
      'host': 'smtp.example.com',
      'port': 465,
      'username': '',
      'from': 'sender@example.com',
      'use_ssl': true,
      'use_tls': true,
      'hub_url': '',
    },
    'non-object fields': 'not-an-object',
  };
  for (final MapEntry<String, Object?> degraded in degradedCases.entries) {
    testWidgets(
        'degraded-200 SMTP detail (${degraded.key}) saves host/from only, '
        'keeps saved account and password', (WidgetTester tester) async {
      final _FakeApiClient client = _FakeApiClient()
        ..withSmtp = true
        ..smtpFieldsOverride = true
        ..smtpFields = degraded.value;
      await tester.pumpWidget(_wrap(client));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      await tester.tap(find.text('更新发信账号'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      // 降级提示 + passwordSaved 靠 detailFailed 兜底 (fake 的
      // password_set=false): 密码框仍显示留空保留。
      expect(find.textContaining('暂时拉不到'), findsOneWidget);
      expect(find.text('已设置, 留空不修改'), findsOneWidget);
      final Finder fields = find.byType(TextField);
      await tester.enterText(fields.at(0), 'smtp.example.com');
      await tester.enterText(fields.at(4), 'sender@example.com');
      await tester.ensureVisible(find.text('保存到密钥库'));
      await tester.tap(find.text('保存到密钥库'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(client.putName, 'octopus-wake-smtp');
      expect(client.putKeepSensitiveFields, isTrue);
      final Map<String, dynamic> sent =
          jsonDecode(client.putValue!) as Map<String, dynamic>;
      expect(sent.keys.toSet(), <String>{'host', 'from'});
      expect(sent['host'], 'smtp.example.com');
      expect(sent['from'], 'sender@example.com');
    });
  }

  testWidgets(
      'complete SMTP detail intentional clear still sends full payload',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()..withSmtp = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('更新发信账号'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('暂时拉不到'), findsNothing);
    final Finder fields = find.byType(TextField);
    // 完整详情下主动清空账号、密码留空 = intentional clear,
    // 全量 payload 照送空 username/password, 不被降级逻辑吞掉。
    await tester.enterText(fields.at(2), '');
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'octopus-wake-smtp');
    expect(client.putKeepSensitiveFields, isTrue);
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent.keys.toSet(), <String>{
      'host',
      'port',
      'username',
      'password',
      'from',
      'use_ssl',
      'use_tls',
      'hub_url',
    });
    expect(sent['username'], '');
    expect(sent['password'], '');
    expect(sent['host'], 'smtp.example.com');
    expect(sent['hub_url'], 'https://hub.example.com');
  });

  testWidgets(
      'complete SMTP detail with empty hub_url is not degraded',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..smtpFieldsOverride = true
      ..smtpPasswordSet = true
      ..smtpFields = <String, Object?>{
        'host': 'smtp.example.com',
        'port': 465,
        'username': 'old@example.com',
        'from': 'old@example.com',
        'use_ssl': true,
        'use_tls': true,
        'hub_url': '',
      };
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('更新发信账号'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // hub_url 键存在且为空字符串是完整详情, 不降级。
    expect(find.textContaining('暂时拉不到'), findsNothing);
    await tester.ensureVisible(find.text('保存到密钥库'));
    await tester.tap(find.text('保存到密钥库'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    final Map<String, dynamic> sent =
        jsonDecode(client.putValue!) as Map<String, dynamic>;
    expect(sent['username'], 'old@example.com');
    expect(sent['hub_url'], '');
    expect(sent['port'], 465);
  });
}
