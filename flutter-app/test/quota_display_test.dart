import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/l10n.dart';
import 'package:octopus/core/quota_display.dart';
import 'package:octopus/widgets/quota_snapshot_row.dart';

/// 卡4 (#m3anys 段B) 变体矩阵: fixture 按 #303 GET /dispatch/quota
/// snapshots[] 形状构造 (真账号 UNKNOWN, 不连真 Hub)。
void main() {
  final DateTime now = DateTime.utc(2026, 12, 19, 2);

  setUp(() => appLanguage.value = 'zh-CN');
  tearDown(() => appLanguage.value = 'zh-CN');

  Map<String, dynamic> snap(Map<String, dynamic> over) =>
      <String, dynamic>{
        'agent_id': 'xuse',
        'account_ref': 'acct-a',
        'provider': 'manus',
        'source': 'official-api',
        'status': 'fresh',
        'degraded': false,
        'error': null,
        'remaining_ratio': 0.4,
        'last_remaining_ratio': 0.4,
        'remaining': 400,
        'limit': 1000,
        'unit': 'credits',
        'reset_at': '2026-12-21T02:00:00Z',
        'observed_at': '2026-12-19T01:00:00Z',
        'age_hours': 1.0,
        ...over,
      };

  QuotaSnapshotView one(Map<String, dynamic> over) =>
      parseQuotaSnapshots(<String, dynamic>{
        'snapshots': <dynamic>[snap(over)],
      }).single;

  group('正常与逐字段未知', () {
    test('fresh 全字段: 百分比/剩余上限单位/倒计时/状态/来源', () {
      final QuotaSnapshotView v = one(<String, dynamic>{});
      expect(v.status, QuotaDisplayStatus.fresh);
      expect(v.percentText, '40%');
      expect(v.amountText, '400/1000 credits');
      expect(v.resetText(now: now), '2天0小时后重置');
      expect(v.compactLine(now: now),
          contains('acct-a · 40% · 400/1000 credits'));
      expect(v.compactLine(now: now), contains('来源 official-api'));
    });

    test('ratio 缺失只未知百分比, 绝对数照显不反推', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'remaining_ratio': null});
      expect(v.percentText, '未知');
      expect(v.amountText, '400/1000 credits');
    });

    test('remaining/limit 缺失逐项未知, 百分比照显', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining': null,
        'limit': null,
      });
      expect(v.percentText, '40%');
      expect(v.amountText, '未知/未知 credits');
    });

    test('unit/source/account 缺失显未知不编', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'unit': '',
        'source': null,
        'account_ref': '',
      });
      expect(v.amountText, contains('未知单位'));
      expect(v.sourceText, '未知');
      expect(v.accountText, '未知账号');
    });

    test('reset 缺失/不可解析未知, 已过明示', () {
      expect(one(<String, dynamic>{'reset_at': null}).resetText(now: now),
          '未知');
      expect(
          one(<String, dynamic>{'reset_at': 'not-a-time'})
              .resetText(now: now),
          '未知');
      expect(
          one(<String, dynamic>{'reset_at': '2026-12-18T02:00:00Z'})
              .resetText(now: now),
          '重置时间已过');
    });

    test('倒计时小时/分钟档', () {
      expect(
          one(<String, dynamic>{'reset_at': '2026-12-19T05:30:00Z'})
              .resetText(now: now),
          '3小时30分后重置');
      expect(
          one(<String, dynamic>{'reset_at': '2026-12-19T02:45:00Z'})
              .resetText(now: now),
          '45分后重置');
    });

    test('fresh remaining=0 合法显 0 不误伤', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining': 0,
        'remaining_ratio': 0.0,
      });
      expect(v.status, QuotaDisplayStatus.fresh);
      expect(v.amountText, '0/1000 credits');
      expect(v.percentText, '0%');
    });

    test('exhausted 数字齐全照显', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'status': 'exhausted',
        'remaining': 0,
        'remaining_ratio': 0.0,
      });
      expect(v.status, QuotaDisplayStatus.exhausted);
      expect(v.amountText, '0/1000 credits');
    });
  });

  group('不可信状态不显数字', () {
    test('stale: 数字清掉, 显数据年龄, last ratio 不渲染', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'status': 'stale',
        'remaining': null,
        'remaining_ratio': null,
        'last_remaining_ratio': 0.4,
        'age_hours': 26.0,
      });
      expect(v.status, QuotaDisplayStatus.stale);
      expect(v.ratio, isNull);
      expect(v.percentText, '未知');
      expect(v.amountText, '未知');
      expect(v.compactLine(now: now), contains('数据 26 小时前'));
      expect(v.compactLine(now: now), isNot(contains('40%')));
    });

    test('stale 即使带数字也清掉 (旧 Hub/直连数据防误导)', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'status': 'stale'});
      expect(v.ratio, isNull);
      expect(v.remaining, isNull);
      expect(v.amountText, '未知');
    });

    test('degraded=true 不显数字', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'degraded': true});
      expect(v.status, QuotaDisplayStatus.degraded);
      expect(v.percentText, '未知');
      expect(v.amountText, '未知');
    });

    test('error 非空按降级', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'error': 'observed_at unparseable'});
      expect(v.status, QuotaDisplayStatus.degraded);
      expect(v.amountText, '未知');
    });

    test('unknown/空/未知状态词不猜新鲜', () {
      for (final String s in <String>['unknown', '', 'weird', 'FRESH ']) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'status': s});
        if (s == 'FRESH ') {
          expect(v.status, QuotaDisplayStatus.fresh, reason: s);
        } else {
          expect(v.status, QuotaDisplayStatus.unknown, reason: s);
          expect(v.amountText, '未知', reason: s);
        }
      }
    });
  });

  group('数据不一致降级 (与 #303 _view 同口径)', () {
    test('remaining>limit 降级', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining': 1200,
        'remaining_ratio': 1.0,
      });
      expect(v.status, QuotaDisplayStatus.degraded);
      expect(v.amountText, '未知');
    });

    test('ratio 与 remaining/limit 差 >0.01 降级, 容差内照显', () {
      expect(
          one(<String, dynamic>{'remaining_ratio': 0.9}).status,
          QuotaDisplayStatus.degraded);
      expect(
          one(<String, dynamic>{'remaining_ratio': 0.405}).status,
          QuotaDisplayStatus.fresh);
    });

    test('exhausted 但 remaining>0 矛盾降级', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'status': 'exhausted'});
      expect(v.status, QuotaDisplayStatus.degraded);
    });

    test('ratio 越界/负 remaining/limit=0 逐项未知不崩', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining_ratio': 1.5,
        'remaining': -5,
        'limit': 0,
      });
      expect(v.percentText, '未知');
      expect(v.amountText, '未知/未知 credits');
    });

    test('字符串数字可解析, 垃圾字符串未知', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining': '400',
        'limit': '1000',
        'remaining_ratio': '0.4',
      });
      expect(v.amountText, '400/1000 credits');
      final QuotaSnapshotView bad = one(<String, dynamic>{
        'remaining': 'lots',
        'remaining_ratio': 'high',
      });
      expect(bad.percentText, '未知');
      expect(bad.amountText, contains('未知/1000'));
    });
  });

  group('多账号与形状防御', () {
    test('多账号逐行不合并, 按 agent/account 排序', () {
      final List<QuotaSnapshotView> views =
          parseQuotaSnapshots(<String, dynamic>{
        'snapshots': <dynamic>[
          snap(<String, dynamic>{'account_ref': 'acct-b'}),
          snap(<String, dynamic>{'account_ref': 'acct-a'}),
          snap(<String, dynamic>{
            'agent_id': 'wuse',
            'account_ref': 'acct-c',
          }),
        ],
      });
      expect(views.length, 3);
      expect(views.map((QuotaSnapshotView v) => v.accountRef).toList(),
          <String>['acct-c', 'acct-a', 'acct-b']);
      final Map<String, List<QuotaSnapshotView>> byAgent =
          quotaByAgent(views);
      expect(byAgent['xuse']!.length, 2);
      // 无合并行: 每行金额仍是单账号 400/1000, 不是 800/2000。
      for (final QuotaSnapshotView v in byAgent['xuse']!) {
        expect(v.amountText, '400/1000 credits');
      }
    });

    test('响应形状不对返回空表不抛错', () {
      expect(parseQuotaSnapshots(null), isEmpty);
      expect(parseQuotaSnapshots('x'), isEmpty);
      expect(parseQuotaSnapshots(<String, dynamic>{}), isEmpty);
      expect(
          parseQuotaSnapshots(
              <String, dynamic>{'snapshots': 'nope'}),
          isEmpty);
      expect(
          parseQuotaSnapshots(<String, dynamic>{
            'snapshots': <dynamic>[42, 'x', null],
          }),
          isEmpty);
    });

    test('secret-shaped 文本脱敏不回显', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'account_ref': 'sk-1234567890abcdef',
        'source': 'Bearer abcdefghijklmnop',
        'unit': 'ghp_1234567890abcdef',
      });
      expect(v.accountText, '[redacted]');
      expect(v.sourceText, '[redacted]');
      expect(v.amountText, contains('[redacted]'));
      expect(v.compactLine(now: now), isNot(contains('sk-')));
    });

    test('无合并/切号文案', () {
      final String line = one(<String, dynamic>{}).compactLine(now: now);
      for (final String banned in <String>['合并', '切号', '自动切换', '挪用']) {
        expect(line, isNot(contains(banned)));
      }
    });
  });

  group('widget', () {
    testWidgets('紧凑行渲染百分比条与一行文案', (WidgetTester tester) async {
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: QuotaSnapshotRow(
              view: one(<String, dynamic>{}), now: now),
        ),
      ));
      expect(find.byType(LinearProgressIndicator), findsOneWidget);
      final LinearProgressIndicator bar =
          tester.widget(find.byType(LinearProgressIndicator));
      expect(bar.value, 0.4);
      expect(find.textContaining('40%'), findsOneWidget);
      expect(find.textContaining('400/1000 credits'), findsOneWidget);
    });

    testWidgets('degraded 条为空轨且无数字', (WidgetTester tester) async {
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: QuotaSnapshotRow(
              view: one(<String, dynamic>{'degraded': true}), now: now),
        ),
      ));
      final LinearProgressIndicator bar =
          tester.widget(find.byType(LinearProgressIndicator));
      expect(bar.value, 0);
      expect(find.textContaining('400'), findsNothing);
      expect(find.textContaining('数据降级'), findsOneWidget);
    });

    testWidgets('空表不渲染占位', (WidgetTester tester) async {
      await tester.pumpWidget(const MaterialApp(
        home: Scaffold(body: QuotaSnapshotList(views: <QuotaSnapshotView>[])),
      ));
      expect(find.text('官方额度'), findsNothing);
    });
  });
}
