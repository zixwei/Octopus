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
  bool expiredDemo = false;
  bool detailFails = false;
  // degraded-200 (#mcmor2 F1-R): detail 成功但 fields 不完整。
  // 经 SecretDetail.fromJson 走真实解析, 非对象 fields 折成空 map;
  // password_set 故意 false, 验 passwordSaved 靠 detailFailed 兜底。
  bool smtpFieldsOverride = false;
  Object? smtpFields;
  // Object? 以便验 password_set / structured 非 bool 变体。
  Object? smtpPasswordSet = false;
  Object? smtpStructured = true;
  String? grantsName;
  List<String>? grantsAgentIds;
  String? deletedName;
  int? putValidityDays;
  bool? putValidityTouched;
  String? expiryName;
  int? expiryValidityDays;
  bool expiryCalled = false;
  List<SecretExpiryReminder> reminders = const <SecretExpiryReminder>[];

  @override
  Future<List<SecretEntry>> listSecrets() async {
    return <SecretEntry>[
      if (withSmtp) const SecretEntry(name: 'octopus-wake-smtp'),
      SecretEntry(
        name: 'demo-api-key',
        agentIds: const <String>['xuse'],
        updatedAt: DateTime.utc(2026, 12, 13, 8),
        // expired with no parseable expires_at (malformed stored
        // value): the label must still say expired, never
        // "never expires", and must name renewal as the recovery.
        expired: expiredDemo,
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
        'structured': smtpStructured,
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
    int? validityDays,
    bool validityTouched = false,
  }) async {
    putName = name;
    putAgentIds = agentIds;
    putValue = value;
    putKeepSensitiveFields = keepSensitiveFields;
    putValidityDays = validityDays;
    putValidityTouched = validityTouched;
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
  Future<SecretEntry> setSecretExpiry(
    String name,
    int? validityDays,
  ) async {
    expiryCalled = true;
    expiryName = name;
    expiryValidityDays = validityDays;
    return SecretEntry(name: name, validityDays: validityDays);
  }

  @override
  Future<List<SecretExpiryReminder>> fetchSecretExpiryReminders() async {
    return reminders;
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

/// 打开 SMTP 编辑对话框, 返回字段 Finder (0 host, 1 port,
/// 2 username, 3 password, 4 from, 5 hub_url)。
Future<Finder> _openSmtpDialog(
    WidgetTester tester, _FakeApiClient client) async {
  await tester.pumpWidget(_wrap(client));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 200));
  await tester.tap(find.text('更新发信账号'));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  return find.byType(TextField);
}

Future<Map<String, dynamic>> _saveSmtpDialog(
    WidgetTester tester, _FakeApiClient client) async {
  await tester.ensureVisible(find.text('保存到密钥库'));
  await tester.tap(find.text('保存到密钥库'));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 600));
  expect(client.putName, 'octopus-wake-smtp');
  expect(client.putKeepSensitiveFields, isTrue);
  return jsonDecode(client.putValue!) as Map<String, dynamic>;
}

/// 除被测字段外其余皆完整的 SMTP fields, 单字段变体用。
Map<String, Object?> _completeSmtpFields() => <String, Object?>{
      'host': 'smtp.example.com',
      'port': 465,
      'username': 'old@example.com',
      'from': 'old@example.com',
      'use_ssl': true,
      'use_tls': true,
      'hub_url': 'https://hub.example.com',
    };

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
    expect(entry.expiresAt, isNull);
    expect(entry.expired, isFalse);
  });

  test('SecretEntry.fromJson parses expiry countdown', () {
    final SecretEntry entry = SecretEntry.fromJson(<String, dynamic>{
      'name': 'demo-api-key',
      'validity_days': 30,
      'expires_at': '2027-01-16T08:00:00+00:00',
      'expired': false,
      'days_remaining': 29,
      'next_reminder_at': '2027-01-09T08:00:00+00:00',
    });
    expect(entry.validityDays, 30);
    expect(entry.daysRemaining, 29);
    expect(entry.expired, isFalse);
    expect(entry.nextReminderAt, isNotNull);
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
    expect(detail.passwordSetKnown, isTrue);
    expect(detail.fields.containsKey('password'), isFalse);
    // password_set 非 bool: passwordSet 折成 false 但不可信。
    final SecretDetail unknown = SecretDetail.fromJson(<String, dynamic>{
      'name': 'octopus-wake-smtp',
      'structured': true,
      'fields': <String, dynamic>{},
      'password_set': 'true',
    });
    expect(unknown.passwordSet, isFalse);
    expect(unknown.passwordSetKnown, isFalse);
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

  // #msof8e F2: 非字符串字段被 fieldText toString 回填成垃圾串,
  // 省略分支只省略空字段, 垃圾非空照送覆盖已存值。回填只认
  // 类型后, 非字符串按空, 降级省略分支自然省略, 已存值保留。
  // username 全形状: int/bool/double/数组/嵌套对象。
  final Map<String, Object?> badUsernames = <String, Object?>{
    'int': 12345,
    'bool': true,
    'double': 1.5,
    'array': <String>['old@example.com'],
    'nested object': <String, String>{'value': 'old@example.com'},
  };
  for (final MapEntry<String, Object?> bad in badUsernames.entries) {
    testWidgets(
        'degraded-200 non-string username (${bad.key}) is not backfilled '
        'or sent, saved account kept', (WidgetTester tester) async {
      final _FakeApiClient client = _FakeApiClient()
        ..withSmtp = true
        ..smtpFieldsOverride = true
        ..smtpPasswordSet = true
        ..smtpFields = (_completeSmtpFields()..['username'] = bad.value);
      final Finder fields = await _openSmtpDialog(tester, client);
      expect(find.textContaining('暂时拉不到'), findsOneWidget);
      // 垃圾串不进对话框: username 框为空。
      expect(
          tester.widget<TextField>(fields.at(2)).controller!.text, isEmpty);
      expect(find.text('12345'), findsNothing);
      // 用户只改 from 保存, payload 无 username/password 键。
      await tester.enterText(fields.at(4), 'sender@example.com');
      final Map<String, dynamic> sent =
          await _saveSmtpDialog(tester, client);
      expect(sent.containsKey('username'), isFalse);
      expect(sent.containsKey('password'), isFalse);
      expect(sent['host'], 'smtp.example.com');
      expect(sent['from'], 'sender@example.com');
    });
  }

  // host 全形状同理: 非字符串按空, 保存被校验拦下 (不送垃圾),
  // 用户真填 host 后送真填的值。
  final Map<String, Object?> badHosts = <String, Object?>{
    'int': 12345,
    'bool': true,
    'array': <String>['smtp.example.com'],
    'nested object': <String, String>{'value': 'smtp.example.com'},
  };
  for (final MapEntry<String, Object?> bad in badHosts.entries) {
    testWidgets(
        'degraded-200 non-string host (${bad.key}) is not backfilled '
        'or sent', (WidgetTester tester) async {
      final _FakeApiClient client = _FakeApiClient()
        ..withSmtp = true
        ..smtpFieldsOverride = true
        ..smtpPasswordSet = true
        ..smtpFields = (_completeSmtpFields()..['host'] = bad.value);
      final Finder fields = await _openSmtpDialog(tester, client);
      expect(find.textContaining('暂时拉不到'), findsOneWidget);
      expect(
          tester.widget<TextField>(fields.at(0)).controller!.text, isEmpty);
      expect(find.text('12345'), findsNothing);
      // host 为空直接保存: 校验拦下, 不发请求, 已存 host 不被动。
      await tester.ensureVisible(find.text('保存到密钥库'));
      await tester.tap(find.text('保存到密钥库'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(client.putName, isNull);
      // 真填 host 后保存, 送真填的值而非垃圾串。
      await tester.enterText(fields.at(0), 'smtp.new.example.com');
      final Map<String, dynamic> sent =
          await _saveSmtpDialog(tester, client);
      expect(sent['host'], 'smtp.new.example.com');
    });
  }

  testWidgets(
      'degraded-200 non-string from/hub_url are not backfilled, '
      'hub_url omitted', (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..smtpFieldsOverride = true
      ..smtpPasswordSet = true
      ..smtpFields = (_completeSmtpFields()
        ..['from'] = 12345
        ..['hub_url'] =
            <String, String>{'value': 'https://hub.example.com'});
    final Finder fields = await _openSmtpDialog(tester, client);
    expect(find.textContaining('暂时拉不到'), findsOneWidget);
    expect(tester.widget<TextField>(fields.at(4)).controller!.text, isEmpty);
    expect(tester.widget<TextField>(fields.at(5)).controller!.text, isEmpty);
    expect(find.text('12345'), findsNothing);
    // from 真填后保存; hub_url 留空省略, 不送垃圾也不清已存地址。
    await tester.enterText(fields.at(4), 'sender@example.com');
    final Map<String, dynamic> sent = await _saveSmtpDialog(tester, client);
    expect(sent['from'], 'sender@example.com');
    expect(sent.containsKey('hub_url'), isFalse);
  });

  // port 坏形状: bool/double/数组/不可解析字符串/越界 int。
  // 回填默认 465, 未改动省略不送, 不覆盖已存端口。
  final Map<String, Object?> badPorts = <String, Object?>{
    'bool': true,
    'double': 465.0,
    'array': <int>[465],
    'unparsable string': 'not-a-port',
    'out of range int': 99999,
  };
  for (final MapEntry<String, Object?> bad in badPorts.entries) {
    testWidgets(
        'degraded-200 bad port (${bad.key}) shows default and is omitted '
        'when untouched', (WidgetTester tester) async {
      final _FakeApiClient client = _FakeApiClient()
        ..withSmtp = true
        ..smtpFieldsOverride = true
        ..smtpPasswordSet = true
        ..smtpFields = (_completeSmtpFields()..['port'] = bad.value);
      final Finder fields = await _openSmtpDialog(tester, client);
      expect(find.textContaining('暂时拉不到'), findsOneWidget);
      expect(tester.widget<TextField>(fields.at(1)).controller!.text, '465');
      final Map<String, dynamic> sent =
          await _saveSmtpDialog(tester, client);
      expect(sent.containsKey('port'), isFalse);
      expect(sent.containsKey('username'), isTrue);
    });
  }

  testWidgets('complete SMTP detail with string port is not degraded',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..smtpFieldsOverride = true
      ..smtpPasswordSet = true
      ..smtpFields = (_completeSmtpFields()..['port'] = '587');
    final Finder fields = await _openSmtpDialog(tester, client);
    expect(find.textContaining('暂时拉不到'), findsNothing);
    expect(tester.widget<TextField>(fields.at(1)).controller!.text, '587');
    final Map<String, dynamic> sent = await _saveSmtpDialog(tester, client);
    expect(sent['port'], 587);
    expect(sent['username'], 'old@example.com');
  });

  testWidgets(
      'degraded-200 non-bool use_ssl/use_tls omitted when untouched',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..smtpFieldsOverride = true
      ..smtpPasswordSet = true
      ..smtpFields = (_completeSmtpFields()
        ..['use_ssl'] = 1
        ..['use_tls'] = 'true'
        ..['hub_url'] = '');
    await _openSmtpDialog(tester, client);
    expect(find.textContaining('暂时拉不到'), findsOneWidget);
    final Map<String, dynamic> sent = await _saveSmtpDialog(tester, client);
    expect(sent.containsKey('use_ssl'), isFalse);
    expect(sent.containsKey('use_tls'), isFalse);
    expect(sent.containsKey('port'), isFalse);
    expect(sent.containsKey('password'), isFalse);
    expect(sent.containsKey('hub_url'), isFalse);
    expect(sent['username'], 'old@example.com');
  });

  // password_set 非 bool/缺失: 不知道有没有已存密码, 按降级
  // 省略处理, 不按「没密码」套成对校验, 密码省略保留。
  final Map<String, Object?> badPasswordSets = <String, Object?>{
    'string': 'true',
    'int': 1,
    'null': null,
  };
  for (final MapEntry<String, Object?> bad in badPasswordSets.entries) {
    testWidgets(
        'non-bool password_set (${bad.key}) degrades, password omitted',
        (WidgetTester tester) async {
      final _FakeApiClient client = _FakeApiClient()
        ..withSmtp = true
        ..smtpFieldsOverride = true
        ..smtpPasswordSet = bad.value
        ..smtpFields = (_completeSmtpFields()..['hub_url'] = '');
      await _openSmtpDialog(tester, client);
      expect(find.textContaining('暂时拉不到'), findsOneWidget);
      expect(find.text('已设置, 留空不修改'), findsOneWidget);
      final Map<String, dynamic> sent =
          await _saveSmtpDialog(tester, client);
      expect(sent.containsKey('password'), isFalse);
      expect(sent.containsKey('port'), isFalse);
      expect(sent['username'], 'old@example.com');
    });
  }

  testWidgets('non-true structured degrades even with complete fields',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..withSmtp = true
      ..smtpFieldsOverride = true
      ..smtpPasswordSet = true
      ..smtpStructured = 'true'
      ..smtpFields = (_completeSmtpFields()..['hub_url'] = '');
    await _openSmtpDialog(tester, client);
    expect(find.textContaining('暂时拉不到'), findsOneWidget);
    final Map<String, dynamic> sent = await _saveSmtpDialog(tester, client);
    expect(sent.containsKey('password'), isFalse);
    expect(sent.containsKey('port'), isFalse);
    expect(sent['username'], 'old@example.com');
  });

  testWidgets('expiry reminder banner shows claimed reminders',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()
      ..reminders = <SecretExpiryReminder>[
        SecretExpiryReminder(
          name: 'demo-api-key',
          thresholdDays: 3,
          expiresAt: DateTime.utc(2026, 12, 20, 8),
          daysRemaining: 3,
        ),
      ];
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('密钥到期提醒'), findsOneWidget);
    expect(find.textContaining('demo-api-key 还剩 3 天到期'), findsOneWidget);
  });

  testWidgets('add dialog sends entered validity days',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新增密钥'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    final Finder fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'timed-key');
    await tester.enterText(fields.at(1), 'fake-test-value');
    await tester.enterText(fields.at(2), '30');
    await tester.tap(find.text('保存'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
    expect(client.putName, 'timed-key');
    expect(client.putValidityDays, 30);
    expect(client.putValidityTouched, isTrue);
  });

  testWidgets('expired label names renewal, not value update',
      (WidgetTester tester) async {
    final _FakeApiClient client = _FakeApiClient()..expiredDemo = true;
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(
        find.text('已过期, 成员已取不到, 须填新有效期续期 (只更新值不恢复)。'),
        findsOneWidget);
    expect(find.textContaining('更新值或续期后恢复'), findsNothing);
  });
}
