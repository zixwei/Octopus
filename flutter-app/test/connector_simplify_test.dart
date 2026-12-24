import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';
import 'package:octopus/pages/third_party_connectors_section.dart';

ThirdPartyConnectorDef defOf(String id) =>
    thirdPartyConnectorCatalog.firstWhere(
        (ThirdPartyConnectorDef d) => d.id == id);

void main() {
  group('复合凭据多字段拼串 (第 8 条)', () {
    test('竖线格式拼回原整串并 trim', () {
      expect(
        composeConnectorKey(
            defOf('shopify'), <String>[' my.myshopify.com ', ' shpat_x ']),
        'my.myshopify.com|shpat_x',
      );
      expect(
        composeConnectorKey(
            defOf('jira'), <String>['s.atlassian.net', 'a@b.com', 'tok']),
        's.atlassian.net|a@b.com|tok',
      );
      expect(
        composeConnectorKey(
            defOf('paypal'), <String>['live', 'cid', 'secret']),
        'live|cid|secret',
      );
    });

    test('冒号格式拼回原整串', () {
      expect(
        composeConnectorKey(defOf('whatsapp'), <String>['123', 'tok']),
        '123:tok',
      );
      expect(
        composeConnectorKey(defOf('kling'), <String>['ak', 'sk']),
        'ak:sk',
      );
    });

    test('JSON 格式拼对象, 空可选字段省略', () {
      final Object? aws = jsonDecode(composeConnectorKey(
          defOf('aws'), <String>['AKIA', 'secret', '', '']));
      expect(aws, <String, String>{
        'access_key_id': 'AKIA',
        'secret_access_key': 'secret',
      });
      final Object? azure = jsonDecode(composeConnectorKey(
          defOf('azure'), <String>['t', 'c', 's', 'sub']));
      expect((azure! as Map)['subscription_id'], 'sub');
    });

    test('整串粘贴自动拆格, 末格可含分隔符', () {
      expect(splitConnectorKey(defOf('trello'), 'key|tok'),
          <String>['key', 'tok']);
      expect(splitConnectorKey(defOf('whatsapp'), '123:to:k'),
          <String>['123', 'to:k']);
      expect(
        splitConnectorKey(defOf('salesforce'),
            '{"instance_url":"https://x.my.salesforce.com","access_token":"t"}'),
        <String>['https://x.my.salesforce.com', 't'],
      );
      expect(splitConnectorKey(defOf('shopify'), 'no-separator'), isNull);
      expect(splitConnectorKey(defOf('github'), 'a|b'), isNull);
    });

    test('目录复合家全有字段定义, 一键登录家可折叠粘贴', () {
      for (final String id in <String>[
        'whatsapp',
        'shopify',
        'paypal',
        'jira',
        'trello',
        'kling',
        'salesforce',
        'aws',
        'azure',
      ]) {
        expect(defOf(id).keyFields.length, greaterThan(1), reason: id);
      }
      expect(defOf('google-workspace').hasOneClickLogin, isTrue);
      expect(defOf('notion').hasOneClickLogin, isTrue);
      expect(defOf('github').hasOneClickLogin, isFalse);
    });
  });

  group('连接器健康与过期提醒 (第 8 条)', () {
    final DateTime now = DateTime.utc(2026, 12, 24, 12);
    ThirdPartyAccount account({DateTime? at, bool degraded = false}) =>
        ThirdPartyAccount(
          accountId: 'a1',
          connectedAt: at,
          cloudDegraded: degraded,
        );

    test('短命令牌按 TTL 判可能过期/即将过期', () {
      final ThirdPartyConnectorDef zoom = defOf('zoom');
      expect(
        connectorAccountHealth(
            zoom, account(at: now.subtract(const Duration(minutes: 30))),
            now: now),
        ConnectorAccountHealth.ok,
      );
      expect(
        connectorAccountHealth(
            zoom, account(at: now.subtract(const Duration(minutes: 50))),
            now: now),
        ConnectorAccountHealth.expiringSoon,
      );
      expect(
        connectorAccountHealth(
            zoom, account(at: now.subtract(const Duration(hours: 2))),
            now: now),
        ConnectorAccountHealth.likelyExpired,
      );
    });

    test('无 TTL / 无连接时间不按时间判, 降级优先于时间推测', () {
      expect(
        connectorAccountHealth(defOf('github'),
            account(at: now.subtract(const Duration(days: 365))),
            now: now),
        ConnectorAccountHealth.ok,
      );
      expect(
        connectorAccountHealth(defOf('zoom'), account(), now: now),
        ConnectorAccountHealth.ok,
      );
      expect(
        connectorAccountHealth(
            defOf('zoom'),
            account(
                at: now.subtract(const Duration(hours: 5)), degraded: true),
            now: now),
        ConnectorAccountHealth.degraded,
      );
    });

    test('汇总健康: 任一过期优先, 无账号为 null', () {
      final ThirdPartyConnection expired = ThirdPartyConnection(
        def: defOf('dropbox'),
        accounts: <ThirdPartyAccount>[
          account(at: now.subtract(const Duration(hours: 1))),
          account(at: now.subtract(const Duration(hours: 9))),
        ],
      );
      expect(connectorHealth(expired, now: now),
          ConnectorAccountHealth.likelyExpired);
      expect(
          connectorHealth(
              ThirdPartyConnection(def: defOf('dropbox')), now: now),
          isNull);
    });
  });

  group('wuse FAIL 6501536802 B1-B3', () {
    test('B3 JSON 必填不全/数值/无关一律不拆, 可选可缺', () {
      final ThirdPartyConnectorDef aws = defOf('aws');
      expect(splitConnectorKey(aws, '{}'), isNull);
      expect(splitConnectorKey(aws, '{"foo":"bar"}'), isNull);
      expect(splitConnectorKey(aws, '{"access_key_id":"AKIA"}'), isNull);
      expect(
        splitConnectorKey(
            aws, '{"access_key_id":123,"secret_access_key":"s"}'),
        isNull,
      );
      expect(
        splitConnectorKey(
            aws, '{"access_key_id":"  ","secret_access_key":"s"}'),
        isNull,
      );
      expect(
        splitConnectorKey(
            aws, '{"access_key_id":"AKIA","secret_access_key":"s"}'),
        <String>['AKIA', 's', '', ''],
      );
    });

    test('B2 Google 取消不展开, Notion 失败展开', () {
      expect(
        oneClickFailureShouldExpandPaste(const GoogleSignInException(
            GoogleSignInError.cancelled, '已取消 Google 登录')),
        isFalse,
      );
      // Notion 取消同型同码, 同样不展开。
      expect(
        oneClickFailureShouldExpandPaste(const GoogleSignInException(
            GoogleSignInError.cancelled, '已取消 Notion 登录')),
        isFalse,
      );
      // Notion 非取消失败: 同型 authFailed 与别型异常都展开。
      expect(
        oneClickFailureShouldExpandPaste(const GoogleSignInException(
            GoogleSignInError.authFailed, 'Notion 登录未完成')),
        isTrue,
      );
      expect(
        oneClickFailureShouldExpandPaste(StateError('notion store failed')),
        isTrue,
      );
    });

    Future<void> pumpDialog(WidgetTester tester, String id) async {
      tester.view.physicalSize = const Size(1200, 1600);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(body: ConnectorConnectDialog(def: defOf(id))),
      ));
      await tester.pump();
    }

    List<String> fieldTexts(WidgetTester tester) => <String>[
          for (final EditableText e
              in tester.widgetList<EditableText>(find.byType(EditableText)))
            e.controller.text,
        ];

    testWidgets('B1 Trello 密钥首格粘整串自动拆', (WidgetTester tester) async {
      await pumpDialog(tester, 'trello');
      await tester.enterText(find.byType(TextFormField).first, 'key|tok');
      await tester.pump();
      expect(fieldTexts(tester), <String>['key', 'tok']);
    });

    testWidgets('B1 Kling 密钥首格粘整串自动拆', (WidgetTester tester) async {
      await pumpDialog(tester, 'kling');
      await tester.enterText(find.byType(TextFormField).first, 'ak:sk');
      await tester.pump();
      expect(fieldTexts(tester), <String>['ak', 'sk']);
    });

    testWidgets('B3 手工编辑后格后改首格不覆盖', (WidgetTester tester) async {
      await pumpDialog(tester, 'trello');
      await tester.enterText(find.byType(TextFormField).first, 'key|tok');
      await tester.pump();
      expect(fieldTexts(tester), <String>['key', 'tok']);
      await tester.enterText(find.byType(TextFormField).at(1), 'manual');
      await tester.pump();
      await tester.enterText(
          find.byType(TextFormField).first, 'key2|tok2');
      await tester.pump();
      expect(fieldTexts(tester), <String>['key2|tok2', 'manual']);
    });
  });
}
