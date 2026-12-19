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

    test('fresh remaining=0 金额权威派生 exhausted (B2.1a)', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining': 0,
        'remaining_ratio': 0.0,
      });
      expect(v.status, QuotaDisplayStatus.exhausted);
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

    test('ratio 越界/负 remaining/limit=0 无依据 unknown 不崩 (B2.1b)', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'remaining_ratio': 1.5,
        'remaining': -5,
        'limit': 0,
      });
      expect(v.status, QuotaDisplayStatus.unknown);
      expect(v.percentText, '未知');
      expect(v.amountText, '未知');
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
      // 无 ratio 无 remaining 依据 -> unknown (B2.1b), 不显 limit 数字。
      expect(bad.status, QuotaDisplayStatus.unknown);
      expect(bad.percentText, '未知');
      expect(bad.amountText, '未知');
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

    test('secret-shaped 文本脱敏不回显且整行降级 (B1.3)', () {
      final QuotaSnapshotView v = one(<String, dynamic>{
        'account_ref': 'sk-1234567890abcdef',
        'source': 'Bearer abcdefghijklmnop',
        'unit': 'ghp_1234567890abcdef',
      });
      expect(v.status, QuotaDisplayStatus.degraded);
      expect(v.accountText, '[redacted]');
      expect(v.sourceText, '[redacted]');
      expect(v.amountText, '未知');
      expect(v.percentText, '未知');
      expect(v.compactLine(now: now), isNot(contains('sk-')));
      expect(v.compactLine(now: now), isNot(contains('400')));
    });

    test('无合并/切号文案', () {
      final String line = one(<String, dynamic>{}).compactLine(now: now);
      for (final String banned in <String>['合并', '切号', '自动切换', '挪用']) {
        expect(line, isNot(contains(banned)));
      }
    });
  });

  group('wuse #331 FAIL 返修矩阵 B1/B2', () {
    test('B1.1 degraded 非 bool 真值形状全降级', () {
      for (final Object? d in <Object?>[
        'true', 'TRUE', 'yes', '1', 1, 2, <dynamic>[], <String, dynamic>{},
        'no', 'off', '0.0', true,
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'degraded': d});
        expect(v.status, QuotaDisplayStatus.degraded, reason: '$d');
        expect(v.amountText, '未知', reason: '$d');
        expect(v.percentText, '未知', reason: '$d');
      }
    });

    test('B1.1 degraded 未降级合法基线保持 fresh', () {
      for (final Object? d in <Object?>[
        false, 'false', 'False', ' FALSE ', 0, 0.0, '0', null, '', '  ',
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'degraded': d});
        expect(v.status, QuotaDisplayStatus.fresh, reason: '$d');
        expect(v.amountText, '400/1000 credits', reason: '$d');
      }
      // 缺失键同样未降级。
      final Map<String, dynamic> noKey = snap(<String, dynamic>{})
        ..remove('degraded');
      expect(
          parseQuotaSnapshots(<String, dynamic>{
            'snapshots': <dynamic>[noKey],
          }).single.status,
          QuotaDisplayStatus.fresh);
    });

    test('B1.1/M2 error 规范化: false/null/空白无错误, 其余降级', () {
      for (final Object? e in <Object?>[false, null, '', '   ']) {
        expect(one(<String, dynamic>{'error': e}).status,
            QuotaDisplayStatus.fresh,
            reason: '$e');
      }
      for (final Object? e in <Object?>[
        0, 'false', 'boom', <dynamic>[], <String, dynamic>{}, true,
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'error': e});
        expect(v.status, QuotaDisplayStatus.degraded, reason: '$e');
        expect(v.amountText, '未知', reason: '$e');
      }
    });

    test('B1.2 exhausted 正 ratio 无金额降级, 容差内不误伤', () {
      final QuotaSnapshotView bad = one(<String, dynamic>{
        'status': 'exhausted',
        'remaining': null,
        'limit': null,
        'remaining_ratio': 0.3,
      });
      expect(bad.status, QuotaDisplayStatus.degraded);
      expect(bad.percentText, '未知');
      expect(
          one(<String, dynamic>{
            'status': 'exhausted',
            'remaining': null,
            'limit': null,
            'remaining_ratio': 0.0101,
          }).status,
          QuotaDisplayStatus.degraded);
      for (final double r in <double>[0.0, 0.005, 0.01]) {
        expect(
            one(<String, dynamic>{
              'status': 'exhausted',
              'remaining': null,
              'limit': null,
              'remaining_ratio': r,
            }).status,
            QuotaDisplayStatus.exhausted,
            reason: '$r');
      }
      // exhausted+remaining=0+ratio=0.3 有 limit 差值路径降级。
      expect(
          one(<String, dynamic>{
            'status': 'exhausted',
            'remaining': 0,
            'remaining_ratio': 0.3,
          }).status,
          QuotaDisplayStatus.degraded);
    });

    test('B1.3 五文本字段任一 secret-shaped 整行降级', () {
      const Map<String, String> cases = <String, String>{
        'agent_id': 'sk-1234567890abcdef',
        'account_ref': 'ghp_1234567890abcdef',
        'provider': 'github_pat_1234567890abcdef',
        'source': 'Bearer abcdefghijklmnop',
        'unit': 'AKIA1234567890ABCDEF',
      };
      cases.forEach((String field, String value) {
        final QuotaSnapshotView v = one(<String, dynamic>{field: value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: field);
        expect(v.amountText, '未知', reason: field);
        expect(v.compactLine(now: now), isNot(contains('400')),
            reason: field);
      });
      // 合法文本基线不降级。
      expect(one(<String, dynamic>{}).status, QuotaDisplayStatus.fresh);
    });

    test('B2.1 状态金额派生 (a)-(e) + 兄弟变体', () {
      // (a) fresh+remaining=0 -> exhausted。
      expect(
          one(<String, dynamic>{'remaining': 0, 'remaining_ratio': 0.0})
              .status,
          QuotaDisplayStatus.exhausted);
      // (b) fresh 无 ratio/remaining -> unknown 不显标签数字。
      final QuotaSnapshotView b = one(<String, dynamic>{
        'remaining': null,
        'limit': null,
        'remaining_ratio': null,
      });
      expect(b.status, QuotaDisplayStatus.unknown);
      expect(b.amountText, '未知');
      // (c) exhausted 无依据 -> unknown。
      expect(
          one(<String, dynamic>{
            'status': 'exhausted',
            'remaining': null,
            'limit': null,
            'remaining_ratio': null,
          }).status,
          QuotaDisplayStatus.unknown);
      // (d) remaining>0 无 limit ratio=0 -> 百分比未知不显假 0%。
      final QuotaSnapshotView d = one(<String, dynamic>{
        'remaining': 5,
        'limit': null,
        'remaining_ratio': 0.0,
      });
      expect(d.status, QuotaDisplayStatus.fresh);
      expect(d.percentText, '未知');
      expect(d.amountText, '5/未知 credits');
      // (e) remaining=0 无 limit ratio=0.5 -> exhausted 0%。
      final QuotaSnapshotView e = one(<String, dynamic>{
        'remaining': 0,
        'limit': null,
        'remaining_ratio': 0.5,
      });
      expect(e.status, QuotaDisplayStatus.exhausted);
      expect(e.percentText, '0%');
      // 兄弟: stale+remaining=0 保持 stale 隐藏。
      final QuotaSnapshotView stale = one(<String, dynamic>{
        'status': 'stale',
        'remaining': 0,
        'remaining_ratio': 0.0,
      });
      expect(stale.status, QuotaDisplayStatus.stale);
      expect(stale.amountText, '未知');
      // 兄弟: fresh 只有 ratio 照显; fresh ratio=0 无 remaining -> exhausted。
      expect(
          one(<String, dynamic>{
            'remaining': null,
            'limit': null,
            'remaining_ratio': 0.4,
          }).percentText,
          '40%');
      expect(
          one(<String, dynamic>{
            'remaining': null,
            'limit': null,
            'remaining_ratio': 0.0,
          }).status,
          QuotaDisplayStatus.exhausted);
      // 兄弟: remaining>0 无 limit ratio>0 百分比取 ratio。
      expect(
          one(<String, dynamic>{
            'remaining': 5,
            'limit': null,
            'remaining_ratio': 0.3,
          }).percentText,
          '30%');
    });

    test('B2.2 金额上界 1e15 恰界照显整数, 超限降级', () {
      final QuotaSnapshotView edge = one(<String, dynamic>{
        'remaining': 1000000000000000,
        'limit': 1000000000000000,
        'remaining_ratio': 1.0,
      });
      expect(edge.status, QuotaDisplayStatus.fresh);
      expect(edge.amountText,
          '1000000000000000/1000000000000000 credits');
      for (final Object amt in <Object>[
        1000000000000001,
        1e16,
        '1e16',
        '1000000000000001',
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{
          'remaining': amt,
          'limit': amt,
          'remaining_ratio': 1.0,
        });
        expect(v.status, QuotaDisplayStatus.degraded, reason: '$amt');
        expect(v.amountText, '未知', reason: '$amt');
      }
      // 仅 limit 超限同样降级。
      expect(
          one(<String, dynamic>{
            'remaining': 400,
            'limit': 1e16,
            'remaining_ratio': 0.0,
          }).status,
          QuotaDisplayStatus.degraded);
    });

    test('B2.3 合法长 account_ref 照显, 真形脱敏不回退', () {
      const String ref40 = 'aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6kM9n';
      const String ref45 = '${ref40}pQ8sT';
      expect(ref40.length, 40);
      expect(ref45.length, 45);
      for (final String ref in <String>[
        ref40,
        ref45,
        'a' * 40,
        '1234567890' * 4,
        '550e8400-e29b-41d4-a716-446655440000',
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': ref});
        expect(v.status, QuotaDisplayStatus.fresh, reason: ref);
        expect(v.accountText, ref, reason: ref);
      }
      for (final String secret in <String>[
        'sk-1234567890abcdef',
        'sk-proj-1234567890abcdef',
        'ghp_1234567890abcdef',
        'github_pat_1234567890abcdef',
        'Bearer abcdefghijklmnop',
        'bearer abcdefghijklmnop',
        'xoxb-1234567890-abcd',
        'AKIA1234567890ABCDEF',
        'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturepart',
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': secret});
        expect(v.accountText, '[redacted]', reason: secret);
        expect(v.status, QuotaDisplayStatus.degraded, reason: secret);
      }
    });
  });

  group('wuse #331 attempt2 FAIL 返修矩阵 B3', () {
    test('B3.1 无 scheme userinfo 两形降级, 合法基线不降级', () {
      for (final String field in <String>['account_ref', 'source']) {
        for (final String value in <String>[
          'user:hunter2@db.internal',
          'admin=hunter2@db.internal',
          'https://user:pass@host.example/x',
        ]) {
          final QuotaSnapshotView v = one(<String, dynamic>{field: value});
          expect(v.status, QuotaDisplayStatus.degraded,
              reason: '$field $value');
          expect(v.amountText, '未知', reason: '$field $value');
          expect(v.compactLine(now: now), isNot(contains('hunter2')),
              reason: '$field $value');
        }
      }
      for (final String ok in <String>[
        'user@example.com',
        'https://example.com/path',
        'official_api',
      ]) {
        expect(one(<String, dynamic>{'account_ref': ok}).status,
            QuotaDisplayStatus.fresh,
            reason: ok);
      }
    });

    test('B3.2 AWS 12 前缀连写/分组/拆分全降级, 描述基线照显', () {
      const List<String> prefixes = <String>[
        'ABIA', 'ACCA', 'AGPA', 'AIDA', 'AIPA', 'AKIA',
        'ANPA', 'ANVA', 'APKA', 'AROA', 'ASCA', 'ASIA',
      ];
      for (final String p in prefixes) {
        for (final String value in <String>[
          '${p}IOSFODNN7EXAMPLE',
          '$p IOSF ODNN 7EXA MPLE',
          '$p IOSFODNN 7EXAMPLE',
          '${p.split('').join('-')}IOSFODNN7EXAMPLE',
          '${p.split('').join(' ')} IOSFODNN7EXAMPLE',
        ]) {
          final QuotaSnapshotView v =
              one(<String, dynamic>{'account_ref': value});
          expect(v.status, QuotaDisplayStatus.degraded, reason: value);
          expect(v.accountText, '[redacted]', reason: value);
        }
      }
      for (final String ok in <String>[
        'ASIA-PACIFIC',
        'ASIA-PACIFIC-REGION-1',
        'AKIA-REGION',
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': ok});
        expect(v.status, QuotaDisplayStatus.fresh, reason: ok);
        expect(v.accountText, ok, reason: ok);
      }
    });

    test('B3.3 编码/同形变体规范化后筛查, 合法基线零误拦', () {
      for (final String value in <String>[
        'ｓｋ-1234567890abcdef', // 全角 sk-
        'ＧＨＰ_1234567890abcdef', // 全角 GHP_
        's\u200Bk-1234567890abcdef', // 零宽插入
        'sk\u00AD-1234567890abcdef', // 软连字符插入
        'ѕk-1234567890abcdef', // 西里尔 ѕ
        'ghр_1234567890abcdef', // 西里尔 р
        'sk%2D1234567890abcdef', // 百分号编码
        'sk%252D1234567890abcdef', // 双重百分号编码
        r'sk\u002D1234567890abcdef', // 转义
        'sk&#45;1234567890abcdef', // HTML 数值实体
        'ＡＫＩＡ1234567890ABCDEF', // 全角 AWS 前缀
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
        expect(v.amountText, '未知', reason: value);
      }
      // M-a 描述性 Bearer 文本不降级; 令牌形尾巴仍降级。
      for (final String ok in <String>[
        'Bearer token required',
        'bearer authentication news',
        'acct-ｆｕｌｌｗｉｄｔｈ',
      ]) {
        expect(one(<String, dynamic>{'source': ok}).status,
            QuotaDisplayStatus.fresh,
            reason: ok);
      }
      expect(
          one(<String, dynamic>{'source': 'Bearer abcdefghijklmnop'})
              .status,
          QuotaDisplayStatus.degraded);
    });

    test('M-b 极端长文本截断扫描不抛错', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'account_ref': 'a' * 5000});
      expect(v.status, QuotaDisplayStatus.fresh);
      expect(v.accountText.length, lessThanOrEqualTo(65));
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
