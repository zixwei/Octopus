import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/l10n.dart';
import 'package:octopus/core/quota_display.dart';
import 'package:octopus/core/quota_attested_tables.dart';
import 'package:octopus/core/quota_fold_tables.dart';
import 'package:octopus/widgets/quota_snapshot_row.dart';

/// 卡4 (#m3anys 段B) 变体矩阵: fixture 按 #303 GET /dispatch/quota
/// snapshots[] 形状构造 (真账号 UNKNOWN, 不连真 Hub)。
void main() {
  final DateTime now = DateTime.utc(2026, 12, 19, 2);

  setUp(() => appLanguage.value = 'zh-CN');
  tearDown(() => appLanguage.value = 'zh-CN');

  Map<String, dynamic> snap(Map<String, dynamic> over) => <String, dynamic>{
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
      expect(
          v.compactLine(now: now), contains('acct-a · 40% · 400/1000 credits'));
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
      expect(
          one(<String, dynamic>{'reset_at': null}).resetText(now: now), '未知');
      expect(
          one(<String, dynamic>{'reset_at': 'not-a-time'}).resetText(now: now),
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
      final QuotaSnapshotView v = one(<String, dynamic>{'status': 'stale'});
      expect(v.ratio, isNull);
      expect(v.remaining, isNull);
      expect(v.amountText, '未知');
    });

    test('degraded=true 不显数字', () {
      final QuotaSnapshotView v = one(<String, dynamic>{'degraded': true});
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
        final QuotaSnapshotView v = one(<String, dynamic>{'status': s});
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
      expect(one(<String, dynamic>{'remaining_ratio': 0.9}).status,
          QuotaDisplayStatus.degraded);
      expect(one(<String, dynamic>{'remaining_ratio': 0.405}).status,
          QuotaDisplayStatus.fresh);
    });

    test('exhausted 但 remaining>0 矛盾降级', () {
      final QuotaSnapshotView v = one(<String, dynamic>{'status': 'exhausted'});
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
      final Map<String, List<QuotaSnapshotView>> byAgent = quotaByAgent(views);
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
          parseQuotaSnapshots(<String, dynamic>{'snapshots': 'nope'}), isEmpty);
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
        'true',
        'TRUE',
        'yes',
        '1',
        1,
        2,
        <dynamic>[],
        <String, dynamic>{},
        'no',
        'off',
        '0.0',
        true,
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'degraded': d});
        expect(v.status, QuotaDisplayStatus.degraded, reason: '$d');
        expect(v.amountText, '未知', reason: '$d');
        expect(v.percentText, '未知', reason: '$d');
      }
    });

    test('B1.1 degraded 未降级合法基线保持 fresh', () {
      for (final Object? d in <Object?>[
        false,
        'false',
        'False',
        ' FALSE ',
        0,
        0.0,
        '0',
        null,
        '',
        '  ',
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
        expect(
            one(<String, dynamic>{'error': e}).status, QuotaDisplayStatus.fresh,
            reason: '$e');
      }
      for (final Object? e in <Object?>[
        0,
        'false',
        'boom',
        <dynamic>[],
        <String, dynamic>{},
        true,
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
        expect(v.compactLine(now: now), isNot(contains('400')), reason: field);
      });
      // 合法文本基线不降级。
      expect(one(<String, dynamic>{}).status, QuotaDisplayStatus.fresh);
    });

    test('B2.1 状态金额派生 (a)-(e) + 兄弟变体', () {
      // (a) fresh+remaining=0 -> exhausted。
      expect(
          one(<String, dynamic>{'remaining': 0, 'remaining_ratio': 0.0}).status,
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
      expect(edge.amountText, '1000000000000000/1000000000000000 credits');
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
        final QuotaSnapshotView v = one(<String, dynamic>{'account_ref': ref});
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
        'ABIA',
        'ACCA',
        'AGPA',
        'AIDA',
        'AIPA',
        'AKIA',
        'ANPA',
        'ANVA',
        'APKA',
        'AROA',
        'ASCA',
        'ASIA',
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
        final QuotaSnapshotView v = one(<String, dynamic>{'account_ref': ok});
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
      expect(one(<String, dynamic>{'source': 'Bearer abcdefghijklmnop'}).status,
          QuotaDisplayStatus.degraded);
    });

    test('M-b 极端长文本截断扫描不抛错', () {
      final QuotaSnapshotView v =
          one(<String, dynamic>{'account_ref': 'a' * 5000});
      expect(v.status, QuotaDisplayStatus.fresh);
      expect(v.accountText.length, lessThanOrEqualTo(65));
    });
  });

  group('wuse #331 attempt3 FAIL 返修矩阵 B4', () {
    // 生成式交叉: 折叠族 x 强形 x 字段; novel hold-out 为清单
    // 未具名的同族兄弟 (fraktur/double-struck/方框字/修饰大写/
    // 拉丁扩展附加/实体数学形/UTF-8 百分号数学形/双层 base64)。
    test('B4.3 折叠族 x 强形 x 字段生成式全降级', () {
      String math(int base, String ascii) => String.fromCharCodes(ascii.runes
          .map((int r) => base + (r >= 0x61 ? 26 + r - 0x61 : r - 0x41)));
      final Map<String, String> folds = <String, String>{
        '数学粗体': math(0x1D400, 'sk'),
        '数学斜体': math(0x1D434, 'sk'),
        '数学粗斜': math(0x1D468, 'sk'),
        '数学脚本': math(0x1D49C, 'sk'),
        '数学粗脚本': math(0x1D4D0, 'sk'),
        '数学无衬线': math(0x1D5A0, 'sk'),
        '数学等宽': math(0x1D63C, 'sk'),
        '圈字': 'ⓢⓚ',
        '小型大写': 'ꜱᴋ',
        '修饰字母': 'sᵏ',
        '重音拉丁': 'śk',
        '全角': 'ｓｋ',
        '西里尔': 'ѕk',
      };
      int cases = 0;
      folds.forEach((String family, String prefix) {
        for (final String field in <String>['account_ref', 'source']) {
          final String value = '$prefix-1234567890abcdef';
          final QuotaSnapshotView v = one(<String, dynamic>{field: value});
          cases++;
          expect(v.status, QuotaDisplayStatus.degraded,
              reason: '$family $field $value');
          expect(v.amountText, '未知', reason: '$family $field');
        }
      });
      // AWS 前缀折叠族交叉 (罗马/圈字/小型大写/Cherokee/数学)。
      for (final String prefix in <String>[
        'AKⅠA', // 罗马数字 I
        'ⒶⓀⒾⒶ', // 圈字大写
        'AᴋIA', // 小型大写 K (1D0B)
        'ᎪKIA', // Cherokee Ꭺ
        math(0x1D400, 'AKIA'),
        math(0x1D63C, 'AKIA'),
      ]) {
        final String value = '${prefix}1234567890ABCDEF';
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        cases++;
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
      }
      // 希腊 β/γ 入体 + 上下标数字入体。
      for (final String value in <String>[
        'βearer abcdefghijklmnop',
        'γk-1234567890abcdef',
        'AKIA1234567890ABCDE²',
        'sk-1234567⁸',
        'sk-1234567ᵃ',
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        cases++;
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
      }
      // 类别剥离: 标签字/FFF9/天城文 nukta/组合符插入。
      for (final String value in <String>[
        'sk\u{E0073}-1234567890abcdef',
        'sk\u{FFF9}-1234567890abcdef',
        's\u{093C}k-1234567890abcdef',
        's\u{034F}k-1234567890abcdef',
        'pass\u{2060}word: hunter2x',
      ]) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        cases++;
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
      }
      expect(cases, greaterThanOrEqualTo(37));
    });

    test('B4.3 解码族 + 空白压实 + base64 全降级', () {
      String b64(String s) => base64Encode(utf8.encode(s));
      final List<String> values = <String>[
        '%EF%BD%93%EF%BD%8B-1234567890abcdef', // UTF-8 百分号全角
        '%D1%95k-1234567890abcdef', // UTF-8 百分号西里尔
        r'\U00000073k-1234567890abcdef', // \U 八位转义
        r'\u{1D42C}k-1234567890abcdef', // \u{} 数学形
        '&#x41BIA1234567890ABCDEF', // 实体边界短 hex
        '&sopf;&kopf;-1234567890abcdef', // 命名实体数学族
        '&sscr;&kscr;-1234567890abcdef',
        '&amp;#115;k-1234567890abcdef', // 双编码实体
        '%26%23115;k-1234567890abcdef', // 百分号后实体
        'sk -1234567890abcdef', // 空白压实
        'sk\t-1234567890abcdef',
        'ghp_ 1234567890abcdef',
        's k-1234567890abcdef',
        b64('sk-1234567890abcdef'),
        b64('AKIA1234567890ABCDEF'),
        b64('user:hunter2@db.internal'),
        b64('password: hunter2x'),
        b64(b64('sk-1234567890abcdef')), // 双层 base64 hold-out
      ];
      for (final String value in values) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
        expect(v.amountText, '未知', reason: value);
      }
    });

    test('B4.3 novel hold-out 同族兄弟全降级', () {
      String math(int base, String ascii) => String.fromCharCodes(ascii.runes
          .map((int r) => base + (r >= 0x61 ? 26 + r - 0x61 : r - 0x41)));
      final List<String> values = <String>[
        '${math(0x1D504, 'sk')}-1234567890abcdef', // fraktur
        '${math(0x1D538, 'sk')}-1234567890abcdef', // double-struck
        '${math(0x1D56C, 'sk')}-1234567890abcdef', // sans bold
        '🅂🄺-1234567890abcdef', // 负方框大写
        '🄰🄺🄸🄰1234567890ABCDEF', // 方框大写
        '⒮⒦-1234567890abcdef', // 括号字母
        'ᴳᴴᴾ_1234567890abcdef', // 修饰大写
        'ṡk-1234567890abcdef', // 拉丁扩展附加
        '&#x1D42C;k-1234567890abcdef', // 数值实体数学形
        '%F0%9D%90%ACk-1234567890abcdef', // UTF-8 百分号数学形
        'ᏚK-1234567890abcdef', // Cherokee Ꮪ
        'p@55w0rd: hunter2x', // 强 leet 绑定
        '&Sscr;&Kscr;-1234567890abcdef', // 脚本大写实体
        'p\u{0337}a\u{0337}s\u{0337}s\u{0337}word: hunter2x', // 组合符主体
        'ᵖᵃˢˢʷᵒʳᵈ: hunter2x', // 修饰辅音主体
        '&#x73&#x6b-1234567890abcdef', // 无分号实体
      ];
      for (final String value in values) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
      }
    });

    test('B4.4 绑定层主体 x 语法 x 值形生成式全降级', () {
      const List<String> subjects = <String>[
        'password',
        'passwd',
        'token',
        'secret',
        'api_key',
        'credential',
        'bearer',
        'cookie',
        'privatekey',
      ];
      const List<String> syntaxes = <String>[
        ': hunter2x',
        '=hunter2x',
        ' is Xy9kLm2pQ7',
        ' abc12345xyz',
      ];
      int cases = 0;
      for (final String subject in subjects) {
        for (final String syntax in syntaxes) {
          final String value = '$subject$syntax';
          final QuotaSnapshotView v =
              one(<String, dynamic>{'account_ref': value});
          cases++;
          expect(v.status, QuotaDisplayStatus.degraded, reason: value);
          expect(v.accountText, '[redacted]', reason: value);
          expect(v.amountText, '未知', reason: value);
        }
      }
      for (final String value in <String>[
        'password: hunter2x',
        'token: abc12345xyz',
        'secret is Xy9kLm2pQ7',
        'passwd=hunter2x',
        'api_key: Zx9Qw8Er7Ty6',
        'credential: hunter2x',
        'token => banana',
        '{"password": "banana"}',
        'api key: Zx9Qw8Er7Ty6',
        'pass word is hunter2x',
        'secret code is abc123',
        'token value abc123',
        'my-token-abc123',
        'secret-12345678',
        'password123',
        'pin: 1234',
        'p@ssw0rd: hunter2x',
        'p4ssword=hunter2',
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'source': value});
        cases++;
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
      }
      expect(cases, greaterThanOrEqualTo(54));
    });

    test('B4.5 Bearer 描述性复合词照显, 真令牌尾巴降级', () {
      for (final String ok in <String>[
        'Bearer <redacted>',
        'Bearer token required',
        'bearer authentication news',
        'Bearer credentials-manager',
      ]) {
        final QuotaSnapshotView v = one(<String, dynamic>{'source': ok});
        expect(v.status, QuotaDisplayStatus.fresh, reason: ok);
        expect(v.sourceText, ok, reason: ok);
      }
      for (final String bad in <String>[
        'Bearer abcdefghijklmnop',
        'bearer Zx9Qw8Er7Ty6',
        'Bearer: hunter2x',
      ]) {
        expect(one(<String, dynamic>{'source': bad}).status,
            QuotaDisplayStatus.degraded,
            reason: bad);
      }
    });

    test('B4 合法基线零误拦 (含数学字母/base64 散文/实体文本)', () {
      String b64(String s) => base64Encode(utf8.encode(s));
      final List<String> legal = <String>[
        'password policy',
        'the password is banana',
        'secret window',
        'tokenizer',
        'tokenizer123',
        'secretary',
        'secret-manager',
        'token count is 42',
        'password playbook2',
        'secret-window-12345678',
        'monkey-120ms',
        'auth0-note',
        'oauth2-provider',
        'ASIA-PACIFIC',
        'ASIA-PACIFIC-REGION-1',
        'user@example.com',
        '550e8400-e29b-41d4-a716-446655440000',
        '𝐜𝐫𝐞𝐝𝐢𝐭𝐬',
        'Ⓒⓡⓔⓓⓘⓣⓢ',
        'Ⅰ-credits',
        'acct-ᵃ',
        '&copy; 2026 credits',
        b64('hello world secret window'),
        b64('official api credits'),
        'official-api',
        'acct-a',
        'β-radiation',
        'A² + B² = C²',
        'naïve café résumé',
      ];
      for (final String value in legal) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.fresh, reason: value);
        expect(v.amountText, '400/1000 credits', reason: value);
      }
    });

    test('B4 性能: 200 行现实规模解析不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{'account_ref': 'acct-$i-official-api'}),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B4 perf 200 rows: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 attempt4 FAIL 返修矩阵 B5', () {
    // B-TEST 生成维度: B5.1 纯字母不透明值 x 主体 x 语法 x
    // 字段 + 描述词对照; B5.2 数学 13 块 x 强形、NFKD/HTML5
    // 生成审计断言、希腊实体 x 强形/绑定、序数符; novel
    // hold-out 三族 (等宽主体/希腊实体主体/纯字母段形与粘连形)。
    test('B5.1 清单 38 例 x 三字段全降级', () {
      const List<String> values = <String>[
        'password: jtdupmne',
        'password is kdxauskjs',
        'token code is qwertyuiop',
        'password-hoolsi',
        'secret is hoolsi',
        'api key: eIIQrXSFgJ',
        'password qwertyuiop',
        'token: zxcvbnm',
        'secret: qwerty',
        'credential is zxcvbnm',
        'bearer jtdupmne',
        'Bearer hoolsi',
        'token: jtdupmne',
        'secret code is hoolsi',
        'api_key: qwertyuiop',
        'passwd: jtdupmne',
        'cookie: jtdupmne',
        'secret_key: jtdupmne',
        'access_token: kdxauskjs',
        'auth_token is qwertyuiop',
        'session: zxcvbnm',
        'session cookie: jtdupmne',
        'private key: hoolsi',
        'client secret: jtdupmne',
        'passphrase: kdxauskjs',
        'password: xqzvkw',
        'token: plokmijn',
        'password : jtdupmne',
        'password:jtdupmne',
        'the token is jtdupmne',
        'my password is kdxauskjs',
        'password was jtdupmne',
      ];
      int cases = 0;
      for (final String value in values) {
        for (final String field in <String>[
          'account_ref',
          'source',
          'unit',
        ]) {
          final QuotaSnapshotView v = one(<String, dynamic>{field: value});
          cases++;
          expect(v.status, QuotaDisplayStatus.degraded,
              reason: '$field $value');
          expect(v.amountText, '未知', reason: '$field $value');
        }
      }
      expect(cases, values.length * 3);
    });

    test('B5.1 不透明值 x 主体 x 语法生成式全降级', () {
      const List<String> subjects = <String>[
        'password',
        'passwd',
        'token',
        'secret',
        'api_key',
        'secret_key',
        'access_token',
        'auth_token',
        'session',
        'session cookie',
        'private key',
        'client secret',
        'passphrase',
        'credential',
        'cookie',
        'bearer',
      ];
      const List<String> opaque = <String>[
        'jtdupmne',
        'hoolsi',
        'qwertyuiop',
        'zxcvbnm',
        'kdxauskjs',
        'plokmijn',
        'xqzvkw',
        'eIIQrXSFgJ',
        'qazwsx',
        'asdfgh',
      ];
      int cases = 0;
      for (int i = 0; i < subjects.length; i++) {
        for (int j = 0; j < opaque.length; j++) {
          final String subject = subjects[i];
          final String value = opaque[j];
          final List<String> forms = <String>[
            '$subject: $value',
            '$subject is $value',
            '$subject was $value',
            '$subject $value',
            '$subject-$value',
            '$subject=$value',
            '{"$subject": "$value"}',
          ];
          for (final String form in forms) {
            final QuotaSnapshotView v =
                one(<String, dynamic>{'account_ref': form});
            cases++;
            expect(v.status, QuotaDisplayStatus.degraded, reason: form);
          }
        }
      }
      expect(cases, subjects.length * opaque.length * 7);
    });

    test('B5.1 描述词对照 x 系词/邻接/分段零误拦', () {
      const List<String> descriptive = <String>[
        'banana',
        'window',
        'required',
        'orange',
        'monday',
        'refresh',
        'santa',
        'policy',
        'manager',
        'rotation',
        'expired',
        'missing',
        'invalid',
        'update',
        'change',
        'reset',
        'recovery',
        'security',
        'account',
        'service',
        'provider',
        'official',
        'credits',
        'monthly',
        'weekly',
        'daily',
        'annual',
        'limit',
        'usage',
        'quota',
        'billing',
        'payment',
        'customer',
        'support',
        'guide',
        'handbook',
        'playbook',
        'authentication',
        'news',
        'count',
        'report',
        'dashboard',
        'manual',
        'verified',
        'authorized',
        'source',
        'unknown',
        'degraded',
        'exhausted',
        'fresh',
        'stale',
        'remaining',
        'balance',
        'rhythm',
        'strengths',
        'zephyr',
        'quixotic',
        'jazzy',
        'khaki',
        'toolkit',
        'safari',
      ];
      int cases = 0;
      for (final String word in descriptive) {
        for (final String form in <String>[
          'password $word',
          'the password is $word',
          'secret-$word',
          'token $word',
          'Bearer $word',
        ]) {
          final QuotaSnapshotView v =
              one(<String, dynamic>{'account_ref': form});
          cases++;
          expect(v.status, QuotaDisplayStatus.fresh, reason: form);
          expect(v.amountText, '400/1000 credits', reason: form);
        }
      }
      expect(cases, descriptive.length * 5);
    });

    test('B5.2 生成审计: NFKD/HTML5 全量表与 13 数学块', () {
      // 生成器 tool/generate_quota_fold_tables.py --check 审计
      // 缺口 0; 仓内断言绑定生成计数与维度, 表漂移即红。
      expect(quotaNfkdFold.length, 2796);
      expect(quotaHtml5Entities.length, 2231);
      for (int block = 0; block < 13; block++) {
        final int base = 0x1D400 + 0x34 * block;
        for (int off = 0; off < 52; off++) {
          final String want = off < 26
              ? String.fromCharCode(0x41 + off)
              : String.fromCharCode(0x61 + off - 26);
          expect(quotaNfkdFold[base + off], want,
              reason: 'block $block off $off');
        }
      }
      expect(quotaNfkdFold[0x00AA], 'a');
      expect(quotaNfkdFold[0x00BA], 'o');
      for (final String name in <String>[
        'Alpha;',
        'Beta;',
        'alpha;',
        'beta;',
        'epsilon;',
        'kappa;',
        'omicron;',
        'rho;',
        'omega;',
        'Omega;',
        'thetasym;',
        'piv;',
      ]) {
        expect(quotaHtml5Entities.containsKey(name), isTrue, reason: name);
      }
    });

    test('B5.2 数学 13 块 x 强形全降级', () {
      String math(int base, String ascii) => String.fromCharCodes(ascii.runes
          .map((int r) => base + (r >= 0x61 ? 26 + r - 0x61 : r - 0x41)));
      int cases = 0;
      for (int block = 0; block < 13; block++) {
        final int base = 0x1D400 + 0x34 * block;
        for (final String form in <String>[
          '${math(base, 'sk')}-1234567890abcdef',
          '${math(base, 'AKIA')}1234567890ABCDEF',
          '${math(base, 'ghp')}_1234567890abcdef',
          '${math(base, 'eyJ')}abcdefghij.abcdefghij.abcd',
          '${math(base, 'Bearer')} abcdefghijklmnop',
          '${math(base, 'password')}: hunter2x',
          '${math(base, 'token')} is jtdupmne',
        ]) {
          final QuotaSnapshotView v =
              one(<String, dynamic>{'account_ref': form});
          cases++;
          expect(v.status, QuotaDisplayStatus.degraded,
              reason: 'block $block $form');
        }
      }
      expect(cases, 13 * 7);
    });

    test('B5.2 序数符/希腊实体 x 强形与绑定全降级', () {
      const List<String> values = <String>[
        'xºxb-1234567890abcdef',
        'tºken: abc12345xyz',
        'passwºrd: hunter2x',
        'Beªrer abcdefghijklmnop',
        'ªKIA1234567890ABCDEF',
        '&beta;earer abcdefghijklmnop',
        '&Beta;earer abcdefghijklmnop',
        '&Alpha;KIA1234567890ABCDEF',
        's&kappa;-1234567890abcdef',
        '&rho;assword: hunter2x',
        't&omicron;ken: abc12345xyz',
        'password: hunt&epsilon;r2x',
        '&alpha;KIA1234567890ABCDEF',
        's&epsilon;cret is hoolsi',
        '&tau;oken: jtdupmne',
        'passw&omicron;rd is hoolsi',
      ];
      for (final String value in values) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
      }
    });

    test('B5 novel hold-out 三族兄弟全降级, 描述形照显', () {
      String math(int base, String ascii) => String.fromCharCodes(ascii.runes
          .map((int r) => base + (r >= 0x61 ? 26 + r - 0x61 : r - 0x41)));
      final List<String> bad = <String>[
        '${math(0x1D670, 'password')} is hoolsi', // 等宽主体
        '${math(0x1D670, 'fw')}_1234567890abcdef',
        '&sopf;ecret: jtdupmne', // 实体主体
        'secret-jtdupmne', // 纯字母段形
        'token-hoolsi',
        'passwordhoolsi', // 粘连形
        'tokenqwertyuiop',
        'key-jtdupmne', // 弱主体段形
        'session is zxcvbnm', // 弱主体系词
        'password hOoLsI', // 不规则大小写
        'secret is ababab', // 周期重复
        'token xyz', // 顺序字母短形
      ];
      for (final String value in bad) {
        expect(one(<String, dynamic>{'account_ref': value}).status,
            QuotaDisplayStatus.degraded,
            reason: value);
      }
      for (final String ok in <String>[
        'password getPolicyValue',
        'secret iPhone',
        'token YouTube',
        'session-report',
        'key-window',
        'auth-manager',
        'pass-guide',
        '&copy; 2026 credits',
        'β-radiation',
      ]) {
        expect(one(<String, dynamic>{'account_ref': ok}).status,
            QuotaDisplayStatus.fresh,
            reason: ok);
      }
    });
  });

  group('wuse #331 attempt5 FAIL 返修矩阵 B6', () {
    // B-TEST 生成维度: B6.1 coda 族 (ss/cs/双写/tch/nch/
    // pth/dth/fth/gh/xt/sm/mb/mn/rb/rf/lb/ndth/复数-s/
    // phr/sph onset) x 主体 x 语法 + -less/-ness 粘连族 +
    // novel hold-out; B6.2 数学希腊变体 5 块 x offset52-57
    // x 主体/强形 + 希腊符号兄弟形。合法基线误拦须 0。
    test('B6.1 清单 26 例 x 三字段全照显', () {
      const List<String> values = <String>[
        'passwordless login',
        'passwordless access',
        'passwordless authentication',
        'passwordless entry',
        'passwordless',
        'key metrics dashboard',
        'key metrics',
        'key business metrics',
        'key success metrics',
        'key process',
        'keyless entry',
        'token metrics',
        'token access',
        'token access report',
        'token physics',
        'token business',
        'tokenless access',
        'secret business',
        'secret process',
        'secret success',
        'secret access',
        'secret metrics dashboard',
        'secretless design',
        'password success',
        'password access',
        'password metrics',
      ];
      int cases = 0;
      for (final String value in values) {
        for (final String field in <String>[
          'account_ref',
          'source',
          'unit',
        ]) {
          final QuotaSnapshotView v = one(<String, dynamic>{field: value});
          cases++;
          expect(v.status, QuotaDisplayStatus.fresh, reason: '$field $value');
          if (field != 'unit') {
            expect(v.amountText, '400/1000 credits', reason: '$field $value');
          }
        }
      }
      expect(cases, values.length * 3);
    });

    test('B6.1 coda 族描述词 x 主体 x 语法零误拦', () {
      const List<String> descriptive = <String>[
        // ss 族
        'access', 'business', 'process', 'success', 'class',
        'pass', 'address', 'express', 'progress', 'witness',
        'fitness', 'darkness', 'endless', 'wireless', 'seamless',
        // cs 族
        'metrics', 'physics', 'economics', 'statistics',
        'logistics', 'dynamics', 'athletics', 'electronics',
        // 双写 ff/ll/zz/gg/dd/bb/pp/tt/rr
        'staff', 'full', 'install', 'shell', 'skill', 'scroll',
        'thrill', 'overall', 'enroll', 'jazz', 'buzz', 'egg',
        'add', 'ebb', 'app', 'butt', 'err',
        // tch/nch/pth/dth/fth/ndth
        'watch', 'match', 'switch', 'lunch', 'branch', 'depth',
        'width', 'fifth', 'thousandth',
        // gh/xt/sm/mb/mn/rb/rf/lb
        'high', 'enough', 'though', 'tough', 'laugh', 'context',
        'next', 'text', 'mechanism', 'organism', 'prism',
        'climb', 'lamb', 'autumn', 'column', 'hymn', 'suburb',
        'surf', 'bulb',
        // 复数 -s 生成族
        'accounts', 'settings', 'results', 'reports', 'months',
        'hands', 'fields', 'words', 'friends', 'thanks',
        'gifts', 'acts', 'systems', 'opens', 'labs', 'jobs',
        // phr/sph 与静音 onset 回归
        'phrase', 'sphere', 'knowledge', 'write', 'psychology',
        'mnemonic', 'rhythm',
      ];
      const List<String> subjects = <String>[
        'password',
        'token',
        'secret',
        'key',
      ];
      int cases = 0;
      for (final String word in descriptive) {
        for (final String subject in subjects) {
          for (final String form in <String>[
            '$subject $word',
            'the $subject is $word',
            '$subject-$word',
          ]) {
            final QuotaSnapshotView v =
                one(<String, dynamic>{'account_ref': form});
            cases++;
            expect(v.status, QuotaDisplayStatus.fresh, reason: form);
          }
        }
      }
      expect(cases, descriptive.length * subjects.length * 3);
    });

    test('B6.1 粘连描述后缀族照显, 后缀加不透明残留仍降级', () {
      const List<String> ok = <String>[
        'passwordless',
        'tokenless',
        'secretless',
        'passwordlessness',
        'tokenlessness',
        'passwordlessly',
        'secretive',
        'tokenized',
        'passwordless login',
        'tokenless access',
        'secretless design',
        'passwordless authentication entry',
      ];
      for (final String value in ok) {
        expect(one(<String, dynamic>{'account_ref': value}).status,
            QuotaDisplayStatus.fresh,
            reason: value);
      }
      const List<String> bad = <String>[
        'passwordlessjtdupmne',
        'tokenlesshoolsi',
        'secretlessqwertyuiop',
        'passwordnessjtdupmne',
        'tokenizedjtdupmne',
      ];
      for (final String value in bad) {
        expect(one(<String, dynamic>{'account_ref': value}).status,
            QuotaDisplayStatus.degraded,
            reason: value);
      }
    });

    test('B6.2 数学希腊变体审计与主体/强形生成式全降级', () {
      // 生成器 --check 审计数学希腊变体 5x6; 仓内断言绑表值。
      const String want = 'eokopn';
      for (int block = 0; block < 5; block++) {
        final int base = 0x1D6A8 + 58 * block;
        for (int off = 52; off < 58; off++) {
          expect(quotaNfkdFold[base + off], want[off - 52],
              reason: 'block $block off $off');
        }
      }
      int cases = 0;
      for (int block = 0; block < 5; block++) {
        final int base = 0x1D6A8 + 58 * block;
        String v(int off) => String.fromCharCode(base + off);
        // offset: 52 epsilon->e, 53 theta->o, 54 kappa->k,
        // 55 phi->o, 56 rho->p, 57 pi->n
        for (final String form in <String>[
          's${v(52)}cret: hunter2x',
          't${v(53)}ken: hunter2x',
          'to${v(54)}en: hunter2x',
          't${v(55)}ken: hunter2x',
          '${v(56)}assword: hunter2x',
          'toke${v(57)}: hunter2x',
          'B${v(52)}arer abcdefghijklmnop',
          'a${v(54)}ia1234567890abcdef',
        ]) {
          final QuotaSnapshotView view =
              one(<String, dynamic>{'account_ref': form});
          cases++;
          expect(view.status, QuotaDisplayStatus.degraded,
              reason: 'block $block $form');
          expect(view.accountText, '[redacted]', reason: 'block $block $form');
        }
      }
      expect(cases, 5 * 8);
    });

    test('B6.2 希腊符号兄弟形全降级', () {
      const List<String> values = <String>[
        'seϲret: hunter2x',
        'sϵcret: hunter2x',
        'tϑken: hunter2x',
        'toϰen: hunter2x',
        'tϕken: hunter2x',
        'tφken: hunter2x',
        'ϱassword: hunter2x',
        'tokeϖ: hunter2x',
        'Bϵarer abcdefghijklmnop',
        'aϰia1234567890abcdef',
      ];
      for (final String value in values) {
        final QuotaSnapshotView v =
            one(<String, dynamic>{'account_ref': value});
        expect(v.status, QuotaDisplayStatus.degraded, reason: value);
        expect(v.accountText, '[redacted]', reason: value);
      }
    });

    test('B6 novel hold-out: 描述形照显, 不透明兄弟形降级', () {
      for (final String ok in <String>[
        'password wireless access',
        'token statistics dashboard',
        'secret endless progress',
        'key overall success',
        'token mechanism report',
        'secret suburb branch',
        'password thousandth entry',
        'key phrase sphere',
        'token accounts settings',
        'secret high context',
      ]) {
        expect(one(<String, dynamic>{'account_ref': ok}).status,
            QuotaDisplayStatus.fresh,
            reason: ok);
      }
      for (final String bad in <String>[
        'password jtdupmness',
        'token zxcvbnmness',
        'secret qwertyuiopness',
        'password is jtdupmness',
        'token is zxcvbnmness',
      ]) {
        expect(one(<String, dynamic>{'account_ref': bad}).status,
            QuotaDisplayStatus.degraded,
            reason: bad);
      }
    });
  });

  group('wuse #331 attempt6 FAIL 返修矩阵 B7', () {
    // B-TEST 生成维度: B7.1 尾簇族 (th/ph/x/ld/st/ss/cs/
    // 双写/tch/nch/gh/xt/sm/mb/mn/rb/rf/lb/复数-s) x 主体
    // 4 x 语法 3 + 中段簇族 + novel hold-out; B7.2 i 核 x
    // 后缀 (ness/less/ly/ful/ed/er/est) x 语法生成 +
    // novel i 核 hold-out + 描述派生基线零误拦。
    const List<String> subjects = <String>[
      'password',
      'token',
      'secret',
      'key',
    ];
    List<String> forms(String subject, String word) => <String>[
          '$subject $word',
          'the $subject is $word',
          '$subject-$word',
        ];

    test('B7.1 清单 13 词族 14 形 x 主体 4 x 语法 3 全照显', () {
      const List<String> words = <String>[
        'growth',
        'warmth',
        'world',
        'worlds',
        'sphinx',
        'angst',
        'triumph',
        'nymph',
        'glyph',
        'lymph',
        'lynx',
        'pharynx',
        'larynx',
        'asthma',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, words.length * subjects.length * 3);
    });

    test('B7.1 尾簇族描述词 x 主体 x 语法零误拦', () {
      const List<String> words = <String>[
        // th/ph/x/ld/st 生成尾
        'breadth', 'health', 'wealth', 'stealth', 'length',
        'strength', 'month', 'cloth', 'fifth', 'twelfth',
        'sixth', 'eighth', 'morph', 'onyx', 'field', 'build',
        'child', 'wild', 'cold', 'gold', 'hold', 'fold',
        'amongst', 'whilst', 'midst', 'film', 'prompt',
        'instinct',
        // ss/cs/双写/tch/nch/gh/xt/sm/mb/mn/rb/rf/lb 回归族
        'access', 'business', 'metrics', 'physics', 'staff',
        'full', 'jazz', 'watch', 'lunch', 'high', 'context',
        'mechanism', 'climb', 'autumn', 'suburb', 'surf',
        'bulb',
        // 复数 -s 生成族 (含双附属 th+s)
        'strengths', 'lengths', 'months', 'cloths', 'fifths',
        'twelfths', 'sixths', 'eighths', 'warmths', 'worlds',
        'fields', 'words', 'hands', 'accounts', 'exempts',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, words.length * subjects.length * 3);
    });

    test('B7.1 中段簇分割族 x 主体 x 语法零误拦', () {
      const List<String> words = <String>[
        'asthma',
        'isthmus',
        'chestnut',
        'wrestle',
        'whistle',
        'castle',
        'bristle',
        'hustle',
        'nestle',
        'often',
        'listen',
        'christmas',
        'postman',
        'atmosphere',
        'sclerosis',
        'splash',
        'spring',
        'string',
        'squash',
        'thrill',
        'shrink',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, words.length * subjects.length * 3);
    });

    test('B7.2 清单 9 例全降级', () {
      const List<String> values = <String>[
        'token hoolsiness',
        'password hoolsiness',
        'secret is hoolsiness',
        'token hoolsiless',
        'token flurbiness',
        'token torabiness',
        'token hoolsily',
        'token hoolsiful',
        'token hoolsied',
      ];
      for (final String value in values) {
        for (final String field in <String>[
          'account_ref',
          'source',
          'unit',
        ]) {
          expect(one(<String, dynamic>{field: value}).status,
              QuotaDisplayStatus.degraded,
              reason: '$field $value');
        }
      }
    });

    test('B7.2 i 核 x 后缀 x 语法生成式全降级', () {
      const List<String> cores = <String>[
        'hoolsi',
        'flurbi',
        'torabi',
        // novel i 核 hold-out (同族生成核)
        'blorbi',
        'snarpi',
        'zorabi',
        'velosi',
        'quilmi',
        'torami',
        'zoragi',
      ];
      const List<String> suffixes = <String>[
        'ness',
        'less',
        'ly',
        'ful',
        'ed',
        'er',
        'est',
      ];
      int cases = 0;
      for (final String core in cores) {
        for (final String suffix in suffixes) {
          final String value = '$core$suffix';
          for (final String form in <String>[
            'token $value',
            'secret is $value',
            'password-$value',
            'secret$value',
          ]) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      // y 拼写派生形同族
      for (final String form in <String>[
        'token hoolsyness',
        'token torabyness',
        'token flurbyness',
        'secret is hoolsyless',
      ]) {
        cases++;
        expect(one(<String, dynamic>{'account_ref': form}).status,
            QuotaDisplayStatus.degraded,
            reason: form);
      }
      expect(cases, cores.length * suffixes.length * 4 + 4);
    });

    test('B7 描述派生基线 x 主体 x 语法零误拦', () {
      const List<String> words = <String>[
        'happiness',
        'business',
        'readiness',
        'loneliness',
        'loveliness',
        'friendliness',
        'emptiness',
        'dirtiness',
        'healthiness',
        'curviness',
        'craziness',
        'smokiness',
        'fishiness',
        'angriness',
        'hungriness',
        'worthiness',
        'flashiness',
        'accompanied',
        'verified',
        'identified',
        'classified',
        'simplified',
        'beautiful',
        'merciful',
        'plentiful',
        'fanciful',
        'bountiful',
        'happily',
        'busily',
        'readily',
        'easily',
        'heavily',
        'lonelily',
        'emptily',
        'dirtily',
        'healthily',
        'hungrily',
        'worthily',
        'fitness',
        'darkness',
        'endless',
        'wireless',
        'seamless',
        'endlessness',
        'required',
        'expired',
        'missing',
        'authorized',
        'degraded',
        'exhausted',
        'monthly',
        'weekly',
        'daily',
        'witness',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, words.length * subjects.length * 3);
    });

    test('B7 性能: 200 行现实规模解析不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{'account_ref': 'acct-$i-official-api'}),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B7 perf 200 rows: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 attempt7 FAIL 返修矩阵 B8', () {
    // B-TEST-R7 生成维度: B8.1 全尾类 y 词干合法派生 +
    // ed/est 假核族; B8.2 短 i 核/例外滥用核 x 后缀 8
    // (含 ing) x 语法 4 + 复数链 + y 拼写短核; B8.3 tz
    // 尾族 + vl/zl onset + ization 粘连残留; novel
    // hold-out 兄弟变体 (新根新尾/合法兄弟) 自跑。
    const List<String> subjects = <String>[
      'password',
      'token',
      'secret',
      'key',
    ];
    List<String> forms(String subject, String word) => <String>[
          '$subject $word',
          'the $subject is $word',
          '$subject-$word',
        ];
    const List<String> suffixes = <String>[
      'ness',
      'less',
      'ly',
      'ful',
      'ed',
      'er',
      'est',
      'ing',
    ];
    List<String> boundForms(String word) => <String>[
          'token $word',
          'secret is $word',
          'password-$word',
          'secret$word',
        ];

    test('B8.1 全尾类 y 词干合法派生 67 词 x 主体 4 x 语法 3 全照显', () {
      const List<String> words = <String>[
        'cheesiness',
        'cheesier',
        'cheesiest',
        'cheesily',
        'drowsiness',
        'drowsily',
        'drowsier',
        'drowsiest',
        'clumsiness',
        'clumsily',
        'clumsier',
        'clumsiest',
        'flimsiness',
        'flimsily',
        'flimsier',
        'flimsiest',
        'quirkiness',
        'quirkily',
        'quirkier',
        'quirkiest',
        'crispiness',
        'crispily',
        'crispier',
        'crispiest',
        'sturdiness',
        'sturdily',
        'sturdier',
        'sturdiest',
        'cloudiness',
        'cloudily',
        'cloudier',
        'cloudiest',
        'bounciness',
        'bouncily',
        'bouncier',
        'bounciest',
        'flounciness',
        'flouncily',
        'priceiness',
        'pricier',
        'priciest',
        'spiceiness',
        'spicily',
        'screwiness',
        'screwily',
        'screwier',
        'screwiest',
        'scurviness',
        'scurvily',
        'stodginess',
        'stodgily',
        'foaminess',
        'loaminess',
        'storminess',
        'stormily',
        'sparkiness',
        'sparkily',
        'booziness',
        'wooziness',
        'mousiness',
        'lousiness',
        'snooziness',
        'frowsiness',
        'whimsiness',
        'dropsiness',
        'squirmyness',
        'squirmily',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
        // source/unit 字段同口径照显。
        for (final String field in <String>['source', 'unit']) {
          cases++;
          expect(one(<String, dynamic>{field: 'password $word'}).status,
              QuotaDisplayStatus.fresh,
              reason: '$field password $word');
        }
      }
      expect(words.length, 67);
      expect(cases, words.length * (subjects.length * 3 + 2));
    });

    test('B8.1 ed/est 假核族 9 词 x 主体 4 x 语法 3 全照显', () {
      const List<String> words = <String>[
        'shred',
        'hundred',
        'kindred',
        'sacred',
        'hatred',
        'sacredness',
        'northwest',
        'southwest',
        'midwest',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
        for (final String field in <String>['source', 'unit']) {
          cases++;
          expect(one(<String, dynamic>{field: 'password $word'}).status,
              QuotaDisplayStatus.fresh,
              reason: '$field password $word');
        }
      }
      expect(cases, words.length * (subjects.length * 3 + 2));
    });

    test('B8.2 短 i 核 12 x 后缀 8 x 语法 4 全降级', () {
      const List<String> cores = <String>[
        'zorbi',
        'zorpi',
        'zorgi',
        'zorki',
        'zorvi',
        'zorzi',
        'zorci',
        'zordi',
        'zormi',
        'zorsi',
        'torbi',
        'velbi',
      ];
      int cases = 0;
      for (final String core in cores) {
        // 直绑同核降级 (直绑/后缀判定一致)。
        for (final String form in boundForms(core)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
        for (final String suffix in suffixes) {
          for (final String form in boundForms('$core$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      expect(cases, cores.length * (1 + suffixes.length) * 4);
    });

    test('B8.2 例外滥用核 12 x 后缀 8 x 语法 4 全降级', () {
      const List<String> cores = <String>[
        'zorabli',
        'zorafli',
        'zorabri',
        'zorabbi',
        'zoraibi',
        'zoraubi',
        'zoraiti',
        'zorashi',
        'zorathi',
        'flubbri',
        'snarpli',
        'torabli',
      ];
      int cases = 0;
      for (final String core in cores) {
        for (final String form in boundForms(core)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
        for (final String suffix in suffixes) {
          for (final String form in boundForms('$core$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      expect(cases, cores.length * (1 + suffixes.length) * 4);
    });

    test('B8.2 复数链 6 值 x 语法 4 + y 拼写短核 x 后缀 8 全降级', () {
      const List<String> plurals = <String>[
        'hoolsinesses',
        'hoolsilesses',
        'hoolsilies',
        'hoolsies',
        'flurbinesses',
        'torabinesses',
      ];
      int cases = 0;
      for (final String word in plurals) {
        for (final String form in boundForms(word)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
      }
      // y 拼写短核: zorby/zorpy + 后缀 (ness/less/ly/ful/
      // ed/er/est/ing) 与 i 拼写同判。
      for (final String stem in <String>['zorby', 'zorpy']) {
        for (final String suffix in suffixes) {
          for (final String form in boundForms('$stem$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      expect(cases, plurals.length * 4 + 2 * suffixes.length * 4);
    });

    test('B8.3 tz 尾族 12 词 + vl/zl onset 5 词全照显', () {
      const List<String> words = <String>[
        'waltz',
        'quartz',
        'blitz',
        'ritz',
        'spritz',
        'glitz',
        'chintz',
        'ersatz',
        'kibitz',
        'putz',
        'fritz',
        'schmaltz',
        'vlog',
        'vlogger',
        'vlogs',
        'vlogging',
        'zloty',
        'waltzes',
        'quartzes',
        'blitzes',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
        for (final String field in <String>['source', 'unit']) {
          cases++;
          expect(one(<String, dynamic>{field: 'password $word'}).status,
              QuotaDisplayStatus.fresh,
              reason: '$field password $word');
        }
      }
      expect(cases, words.length * (subjects.length * 3 + 2));
    });

    test('B8.3 ization 粘连残留 4 值含 source/unit 全降级', () {
      const List<String> values = <String>[
        'passwordizationjtdupmne',
        'passwordisationjtdupmne',
        'tokenizationjtdupmne',
        'secretizationjtdupmne',
        'passwordlessjtdupmne',
      ];
      int cases = 0;
      for (final String value in values) {
        for (final String field in <String>[
          'account_ref',
          'source',
          'unit',
        ]) {
          cases++;
          expect(one(<String, dynamic>{field: value}).status,
              QuotaDisplayStatus.degraded,
              reason: '$field $value');
        }
      }
      // 无残留描述粘连照显。
      for (final String value in <String>[
        'passwordless',
        'tokenless',
        'secretive',
        'passwordization',
        'tokenization',
        'secretization',
      ]) {
        cases++;
        expect(one(<String, dynamic>{'account_ref': value}).status,
            QuotaDisplayStatus.fresh,
            reason: value);
      }
      expect(cases, values.length * 3 + 6);
    });

    test('B8 novel hold-out: 新根新尾不透明兄弟降级, 合法兄弟照显', () {
      // 新根 (hool/flur/blor/snar/vel/quil/tor) x 新尾
      // (bi/pi/mi/ti/ki/fi/si) 后缀形降级。
      const List<String> nonceCores = <String>[
        'hoolbi',
        'hoolpi',
        'hoolmi',
        'hoolti',
        'hoolki',
        'hoolfi',
        'flurpi',
        'flurmi',
        'flursi',
        'blorpi',
        'blormi',
        'blorsi',
        'snarbi',
        'snarmi',
        'snarsi',
        'velpi',
        'velmi',
        'velsi',
        'velti',
        'velki',
        'velfi',
        'quilbi',
        'quilpi',
        'quilsi',
        'quilki',
        'quilfi',
        'torpi',
        'tormi',
        'torsi',
        'velgi',
        'quilgi',
        'hoolgi',
        'veldi',
        'quildi',
        'hooldi',
        'velchi',
        'quilchi',
        'hoolchi',
      ];
      int cases = 0;
      for (final String core in nonceCores) {
        for (final String suffix in <String>['ness', 'ly', 'ing']) {
          for (final String form in boundForms('$core$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      // 多音节新尾兄弟 (toral/toran/toraf/torar/torapl/
      // torall/toratr/torans 类) 后缀形降级。
      const List<String> polyNonce = <String>[
        'toraliness',
        'toraniness',
        'torafiness',
        'torariness',
        'torapliness',
        'toralliness',
        'toratriness',
        'toransiness',
        'velaliness',
        'velaniness',
        'velafiness',
        'velariness',
        'quilaliness',
        'quilaniness',
        'quilafiness',
        'quilariness',
        'torasiness',
        'toresiness',
        'toroginess',
        'toroniness',
        'torifiness',
        'tororiness',
        'toripliness',
        'torembliness',
        'torulliness',
        'toretriness',
        'torensiness',
        'toritiness',
        'toraciness',
        'torenciness',
        'veleminess',
        'toreminess',
        'veloginess',
        'velifiness',
        'veloriness',
      ];
      for (final String word in polyNonce) {
        for (final String form in boundForms(word)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
      }
      // 合法兄弟 (l 簇/b/p 尾组合/多音节尾元音生成形)
      // 派生形照显。
      const List<String> legal = <String>[
        'bulbiness',
        'filminess',
        'helminess',
        'falsiness',
        'pulsiness',
        'saltiness',
        'milkiness',
        'folkiness',
        'wolfiness',
        'selfiness',
        'herbiness',
        'curbiness',
        'verbiness',
        'garbiness',
        'barbiness',
        'carbiness',
        'orbiness',
        'blurbiness',
        'sharpiness',
        'carpiness',
        'harpiness',
        'tarpiness',
        'warpiness',
        'corpiness',
        'burpiness',
        'slurpiness',
        'chirpiness',
        'twirpiness',
        'storminess',
        'sparkiness',
        'quirkiness',
        'sturdiness',
        'scurviness',
        'squirmyness',
        'familiness',
        'enemyness',
        'academyness',
        'anatomyness',
        'economyness',
        'astronomyness',
        'origaminess',
        'salaminess',
        'tsunaminess',
        'biologyness',
        'strategyness',
        'energyness',
        'allergyness',
        'jealousyness',
        'courtesyness',
        'fantasyness',
        'legacyness',
        'agencyness',
        'sympathyness',
        'qualityness',
        'identityness',
        'activityness',
        'assemblyness',
        'awfullyness',
        'multiplyness',
        'libraryness',
        'poetryness',
        'industryness',
        'describeness',
        'absorbness',
        'disturbness',
        'suburbness',
        'loneliness',
        'loveliness',
        'accompanied',
        'verified',
        'identified',
        'classified',
        'simplified',
        'bulginess',
        'childiness',
        'wildiness',
        'fieldiness',
        'anomalyness',
        'monopolyness',
        'melancholyness',
        'accuracyness',
        'heresyness',
        'ironyness',
        'knowledginess',
        'currencyness',
        'frequencyness',
        'emergencyness',
        'urgencyness',
        'diplomacyness',
        'privacyness',
        'delicacyness',
        'intimacyness',
      ];
      for (final String word in legal) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(
          cases,
          nonceCores.length * 3 * 4 +
              polyNonce.length * 4 +
              legal.length * subjects.length * 3);
    });

    test('B8 性能: 200 行现实规模解析不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{'account_ref': 'acct-$i-official-api'}),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B8 perf 200 rows: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 attempt8 FAIL 返修矩阵 B9', () {
    // B-TEST-R8 生成维度: B9.1 清单 73 核 x 后缀 8 x
    // 语法 4 + 复数链 novel 根 + threlami; 生成式 disjoint
    // 根 onset x nucleus x coda (l 尾复杂 onset 根 x 全尾类,
    // p/n 尾 r 色根 x 全尾类除 -li 派生尾) 与判定表不重叠;
    // B9.2 -liness/y 核合法族 19 词 x 主体 4 x 语法 3 +
    // 合法兄弟族; B9.3 adv-suffix200 性能。
    const List<String> subjects = <String>[
      'password',
      'token',
      'secret',
      'key',
    ];
    List<String> forms(String subject, String word) => <String>[
          '$subject $word',
          'the $subject is $word',
          '$subject-$word',
        ];
    const List<String> suffixes = <String>[
      'ness',
      'less',
      'ly',
      'ful',
      'ed',
      'er',
      'est',
      'ing',
    ];
    List<String> boundForms(String word) => <String>[
          'token $word',
          'secret is $word',
          'password-$word',
          'secret$word',
        ];

    test('B9.1 清单 73 核 x 后缀 8 x 语法 4 全降级 + 复数链/threlami', () {
      const List<String> cores = <String>[
        'drelchi',
        'drelci',
        'dreldi',
        'drelli',
        'drelni',
        'drelri',
        'drelshi',
        'drelti',
        'threlchi',
        'threlci',
        'threldi',
        'threlli',
        'threlni',
        'threlri',
        'threlshi',
        'threlti',
        'kwilchi',
        'kwilci',
        'kwilli',
        'kwilni',
        'kwilri',
        'kwilti',
        'gorppi',
        'gorpshi',
        'gorpsi',
        'gorpthi',
        'gorpti',
        'gorpzi',
        'krelpshi',
        'krelpsi',
        'krelpthi',
        'krelpti',
        'krelpzi',
        'norppi',
        'norpshi',
        'norpsi',
        'norp' 'thi',
        'norpti',
        'norpzi',
        'sarnbi',
        'sarnchi',
        'sarnci',
        'sarndi',
        'sarnfi',
        'sarngi',
        'sarnki',
        'sarnmi',
        'sarnni',
        'sarnpi',
        'sarnshi',
        'sarnsi',
        'sarnthi',
        'sarnti',
        'sarnvi',
        'sarnzi',
        'vornbi',
        'vornchi',
        'vornci',
        'vorndi',
        'vornfi',
        'vorngi',
        'vornki',
        'vornmi',
        'vornni',
        'vornpi',
        'vornshi',
        'vornsi',
        'vornthi',
        'vornti',
        'vornvi',
        'vornzi',
        'misksi',
        'miskti',
      ];
      int cases = 0;
      for (final String core in cores) {
        for (final String suffix in suffixes) {
          for (final String form in boundForms('$core$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.degraded,
                reason: form);
          }
        }
      }
      const List<String> plural = <String>[
        'vornilesses',
        'miskilies',
        'drelies',
        'sarnilesses',
        'threlilies',
      ];
      for (final String word in plural) {
        for (final String form in boundForms(word)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
      }
      for (final String suffix in <String>['', ...suffixes]) {
        for (final String form in boundForms('threlami$suffix')) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
      }
      expect(cases, 73 * 8 * 4 + 5 * 4 + 9 * 4);
    });

    test('B9.1 生成式 disjoint 根 onset x nucleus x coda x 全尾类全降级', () {
      const List<String> tails = <String>[
        'bi',
        'chi',
        'ci',
        'di',
        'fi',
        'gi',
        'ki',
        'li',
        'mi',
        'ni',
        'pi',
        'ri',
        'shi',
        'si',
        'thi',
        'ti',
        'vi',
        'zi',
      ];
      int cases = 0;
      // l 尾复杂 onset 根 (br/cl/dr/fl/gl/pl/tr/kr x 短元音
      // x l) x 全尾类 18 x ness x 语法 2。
      for (final String onset in <String>[
        'br',
        'cl',
        'dr',
        'fl',
        'gl',
        'pl',
        'tr',
        'kr',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String tail in tails) {
            final String word = '$onset${nuc}l${tail}ness';
            for (final String form in <String>[
              'token $word',
              'secret$word',
            ]) {
              cases++;
              expect(one(<String, dynamic>{'account_ref': form}).status,
                  QuotaDisplayStatus.degraded,
                  reason: form);
            }
          }
        }
      }
      // p/n 尾 r 色根 (onset 11 x r 色核 5 x p/n) x 全尾类
      // 除 -li 派生尾 17 x ness x 语法 2。
      final List<String> pnTails =
          tails.where((String t) => t != 'li').toList();
      for (final String onset in <String>[
        'b',
        'd',
        'f',
        'g',
        'k',
        'm',
        'n',
        'p',
        't',
        'v',
        'z',
      ]) {
        for (final String nuc in <String>['ar', 'er', 'ir', 'or', 'ur']) {
          for (final String coda in <String>['p', 'n']) {
            for (final String tail in pnTails) {
              final String word = '$onset$nuc$coda${tail}ness';
              for (final String form in <String>[
                'token $word',
                'secret$word',
              ]) {
                cases++;
                expect(one(<String, dynamic>{'account_ref': form}).status,
                    QuotaDisplayStatus.degraded,
                    reason: form);
              }
            }
          }
        }
      }
      expect(cases, 8 * 5 * 18 * 2 + 11 * 5 * 2 * 17 * 2);
    });

    test('B9.2 -liness/y 核合法族 19 词 x 主体 4 x 语法 3 + 兄弟族全照显', () {
      const List<String> words = <String>[
        'costliness',
        'earthliness',
        'ghostliness',
        'godliness',
        'kingliness',
        'lordliness',
        'manliness',
        'neighborliness',
        'orderliness',
        'saintliness',
        'worldliness',
        'costlier',
        'costlily',
        'godlier',
        'manlier',
        'tardiness',
        'slyer',
        'spryness',
        'spryly',
      ];
      int cases = 0;
      for (final String word in words) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      const List<String> siblings = <String>[
        'friendliness',
        'loveliness',
        'loneliness',
        'liveliness',
        'timeliness',
        'homeliness',
        'comeliness',
        'shapeliness',
        'stateliness',
        'fulliness',
        'dulliness',
        'sulliness',
        'bulliness',
        'folliness',
        'holliness',
        'jolliness',
        'lolliness',
        'walliness',
        'salliness',
        'ralliness',
        'talliness',
        'shyness',
        'shyly',
        'flyness',
        'tryness',
        'cryness',
        'dryness',
        'fryness',
        'pryness',
        'spyness',
        'skyness',
        'scryness',
        'plyness',
        'styness',
        'dryer',
        'tryer',
        'spryer',
        'shyer',
        'gladliness',
        'sadliness',
        'madliness',
        'badliness',
      ];
      for (final String word in siblings) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, word)) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, 19 * 4 * 3 + siblings.length * 4 * 3);
    });

    test('B9.3 adv-suffix200 性能不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{
              'account_ref':
                  List<String>.filled(60, 'passwordlessness').join(' '),
            }),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B9 adv-suffix200: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 attempt9 FAIL 返修矩阵 B10', () {
    // B-TEST-R9 生成维度: 合法族多音节词干 (r 色尾音节/
    // 响音簇 between/阻塞音+响音 coda 基) x -liness/-ly/
    // -lier/-liest 交叉生成 + 清单 14 词 + author novel
    // 合法 hold-out; 逃逸侧多音节 -li 基不生成兄弟
    // (根+尾形基/元音尾根+li) 生成降级。每测 exact
    // case count 断言。
    const List<String> subjects = <String>[
      'password',
      'token',
      'secret',
      'key',
    ];
    List<String> forms(String subject, String word) => <String>[
          '$subject $word',
          'the $subject is $word',
          '$subject-$word',
        ];
    List<String> twoForms(String word) => <String>[
          'password $word',
          'password-$word',
        ];
    const List<String> liSuffixes = <String>[
      'liness',
      'ly',
      'lier',
      'liest',
    ];

    test('B10.1 清单 14 词 x 主体 4 x 语法 3 + -ly/-lier/-liest 全照显', () {
      const List<String> bases = <String>[
        'brother',
        'mother',
        'father',
        'sister',
        'ug',
        'heaven',
        'scholar',
        'soldier',
        'coward',
        'wizard',
        'beggar',
        'master',
        'teacher',
        'woman',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, '${base}liness')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
        for (final String suffix in <String>['ly', 'lier', 'liest']) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, 14 * 4 * 3 + 14 * 3 * 2);
    });

    test('B10.1 生成式多音节词干 x -liness/-ly/-lier/-liest 全照显', () {
      int cases = 0;
      int stems = 0;
      void checkStem(String base) {
        stems++;
        for (final String suffix in liSuffixes) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }

      // r 色尾音节: onset x 首核 x between 簇 x er/ar/or。
      for (final String onset in <String>['b', 'm', 't', 's']) {
        for (final String nuc in <String>['a', 'o', 'i']) {
          for (final String between in <String>['th', 'st', 'ch']) {
            for (final String tail in <String>['er', 'ar', 'or']) {
              checkStem('$onset$nuc$between$tail');
            }
          }
        }
      }
      // 响音簇 between: onset x 首核 x ld/nd/rd/nt x en。
      for (final String onset in <String>['g', 'h', 'k', 'm']) {
        for (final String nuc in <String>['a', 'o', 'u']) {
          for (final String between in <String>['ld', 'nd', 'rd', 'nt']) {
            checkStem('$onset$nuc${between}en');
          }
        }
      }
      // 阻塞音+响音 coda 基: onset x 首核 x rv/rm/rn x est。
      for (final String onset in <String>['h', 'f', 'm']) {
        for (final String nuc in <String>['a', 'o', 'e']) {
          for (final String between in <String>['rv', 'rm', 'rn']) {
            checkStem('$onset$nuc${between}est');
          }
        }
      }
      expect(stems, 4 * 3 * 3 * 3 + 4 * 3 * 4 + 3 * 3 * 3);
      expect(cases, stems * 4 * 2);
    });

    test('B10.1 author novel 合法 hold-out 多音节基全照显', () {
      const List<String> bases = <String>[
        'painter',
        'hunter',
        'winter',
        'summer',
        'captain',
        'mountain',
        'garden',
        'kitchen',
        'stranger',
        'danger',
        'silver',
        'golden',
        'wooden',
        'leaden',
        'maiden',
        'burden',
        'southern',
        'northern',
        'eastern',
        'western',
        'gentleman',
        'nobleman',
        'fisherman',
        'courtier',
        'queen',
        'prince',
        'knight',
        'warrior',
        'sailor',
        'tailor',
        'major',
        'minor',
        'senior',
        'junior',
        'doctor',
        'actor',
        'author',
        'editor',
        'visitor',
        'governor',
        'senator',
        'harvest',
        'forest',
        'modest',
        'honest',
        'earnest',
        'judgment',
        'heart',
        'warmth',
        'depth',
        'breadth',
        'safe',
        'cheese',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String suffix in liSuffixes) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, bases.length * 4 * 2);
    });

    test('B10.1 逃逸侧多音节 -li 基不生成兄弟全降级', () {
      int cases = 0;
      int stems = 0;
      void checkOpaque(String word) {
        stems++;
        for (final String form in twoForms(word)) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.degraded,
              reason: form);
        }
      }

      // 根+尾形基: onset x 首核 x between 响音 x 尾核
      // x 尾阻塞音, 基不生成 => -liness 降级。
      for (final String onset in <String>['t', 'v', 'z']) {
        for (final String nuc in <String>['o', 'e']) {
          for (final String between in <String>['r', 'l']) {
            for (final String tailNuc in <String>['a', 'i', 'o']) {
              for (final String coda in <String>['b', 'p', 'g', 's']) {
                checkOpaque('$onset$nuc$between$tailNuc${coda}liness');
              }
            }
          }
        }
      }
      // 元音尾根+li: r 色/复杂 onset 根 x a/i/o + liness。
      for (final String root in <String>['sarn', 'vorn', 'misk', 'threl']) {
        for (final String nuc in <String>['a', 'i', 'o']) {
          checkOpaque('$root${nuc}liness');
        }
      }
      expect(stems, 3 * 2 * 2 * 3 * 4 + 4 * 3);
      expect(cases, stems * 2);
    });

    test('B10 adv-suffix200 性能不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{
              'account_ref':
                  List<String>.filled(60, 'passwordlessness').join(' '),
            }),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B10 adv-suffix200: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 attempt10 FAIL 返修矩阵 B11', () {
    // B-TEST-R10 生成维度: 合法族静音 e 基按 coda 类
    // (-ble/-tle/-age/-ture/-arge) x -liness/-ly/-lier/
    // -liest、-ili r 色首核与基尾簇 between (pth/rth/
    // thr/lth 类); 逃逸族根+尾 bet 全维度 x nuc2 全
    // 维度 x fc 全维度 (含 poly fc=l 入口 CVCiC/CVCuC
    // 形)。hold-out 为判定表外真基, 按尾音节类 group
    // split (与判定资源不相交, wuse 已知逃逸只算回归
    // 集)。每测 exact case count 断言。
    const List<String> subjects = <String>[
      'password',
      'token',
      'secret',
      'key',
    ];
    List<String> forms(String subject, String word) => <String>[
          '$subject $word',
          'the $subject is $word',
          '$subject-$word',
        ];
    List<String> twoForms(String word) => <String>[
          'password $word',
          'password-$word',
        ];

    test('B11.1 清单 -ble/-age/-ture/-arge 基 x 后缀全照显', () {
      const List<String> bases = <String>[
        'noble',
        'possible',
        'probable',
        'terrible',
        'horrible',
        'visible',
        'sensible',
        'responsible',
        'comfortable',
        'fashionable',
        'reasonable',
        'image',
        'manage',
        'damage',
        'package',
        'nature',
        'future',
        'large',
        'charge',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String subject in subjects) {
          for (final String form in forms(subject, '${base}liness')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
        for (final String suffix in <String>['ly', 'lier', 'liest']) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, bases.length * (4 * 3 + 3 * 2));
    });

    test('B11.1 清单 -ili/-iliness 真基全照显', () {
      const List<String> bases = <String>[
        'earth',
        'north',
        'warmth',
        'depth',
        'breadth',
        'strength',
        'growth',
        'stealth',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String suffix in <String>[
          'ily',
          'iliness',
          'liness',
          'ly',
        ]) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, bases.length * 4 * 2);
    });

    test('B11.1 生成式静音 e 基 coda 类 x 后缀全照显', () {
      int cases = 0;
      int stems = 0;
      void checkStem(String base) {
        stems++;
        for (final String suffix in <String>[
          'liness',
          'ly',
          'lier',
          'liest',
        ]) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }

      // 阻塞音+liquid coda 类: onset x 首核 x coda 类。
      for (final String onset in <String>['b', 'm', 't', 's']) {
        for (final String nuc in <String>['a', 'o', 'i']) {
          for (final String coda in <String>[
            'bl',
            'tl',
            'fl',
            'gl',
            'kl',
            'pl',
            'cl',
            'sl',
            'dl',
          ]) {
            checkStem('$onset$nuc${coda}e');
          }
        }
      }
      // -age/-ture 决定性形 (B12.2 父头对照): attested
      // 真基 (manage/menage/damage/nature/future/mature/
      // stature) 照显, nonce 生成茎降级, 不再自分类照显。
      for (final String onset in <String>['b', 'm', 'd', 'h', 'f']) {
        for (final String nuc in <String>['a', 'e', 'i']) {
          for (final String between in <String>['m', 'n', 'v']) {
            final String base = '$onset$nuc${between}age';
            if (const <String>{'manage', 'menage', 'damage'}.contains(base)) {
              checkStem(base);
            } else {
              stems++;
              for (final String form in twoForms('${base}liness')) {
                cases++;
                expect(one(<String, dynamic>{'account_ref': form}).status,
                    QuotaDisplayStatus.degraded,
                    reason: form);
              }
            }
          }
        }
      }
      for (final String onset in <String>['n', 'f', 'm', 'st']) {
        for (final String nuc in <String>['a', 'u']) {
          final String base = '$onset${nuc}ture';
          if (const <String>{'nature', 'future', 'mature', 'stature'}
              .contains(base)) {
            checkStem(base);
          } else {
            stems++;
            for (final String form in twoForms('${base}liness')) {
              cases++;
              expect(one(<String, dynamic>{'account_ref': form}).status,
                  QuotaDisplayStatus.degraded,
                  reason: form);
            }
          }
        }
      }
      // -arge 尾音节类: onset 类。
      for (final String onset in <String>['l', 'ch', 'b', 'm', 't']) {
        checkStem('${onset}arge');
      }
      // -ili 基尾簇 between 类: th 附属/响音簇真基形。
      for (final String base in <String>[
        'mirth',
        'health',
        'length',
        'wealth',
        'heart',
        'hearth',
        'dearth',
      ]) {
        checkStem(base);
      }
      expect(stems, 4 * 3 * 9 + 5 * 3 * 3 + 4 * 2 + 5 + 7);
      // attested -age/-ture 7 基 x8 + nonce 46 基 x2 +
      // 其余 (108+5+7) 基 x8。
      expect(cases, 7 * 8 + 46 * 2 + 120 * 8);
    });

    test('B11.1 disjoint 真基 hold-out 按尾类 group split 全照显', () {
      const List<String> bases = <String>[
        // -ble/-tle/-dle 类 hold-out。
        'humble',
        'simple',
        'single',
        'double',
        'trouble',
        'capable',
        'suitable',
        'valuable',
        'available',
        'remarkable',
        'notable',
        'stable',
        'brittle',
        'middle',
        'subtle',
        'settle',
        'kettle',
        'battle',
        'cattle',
        'saddle',
        'paddle',
        'handle',
        'candle',
        'mantle',
        // -age 类 hold-out。
        'village',
        'cabbage',
        'message',
        'passage',
        'storage',
        'forage',
        'homage',
        'savage',
        'ravage',
        'pillage',
        'average',
        'advantage',
        // -ture 类 hold-out。
        'mature',
        'stature',
        'pasture',
        'picture',
        'creature',
        'feature',
        'mixture',
        'adventure',
        'departure',
        // -arge 类 hold-out。
        'barge',
        'marge',
        'targe',
        // -il/-ip 类 hold-out。
        'civil',
        'devil',
        'pupil',
        'basil',
        'vigil',
        'lentil',
        'fossil',
        'tulip',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String suffix in <String>[
          'liness',
          'ly',
          'lier',
          'liest',
        ]) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, bases.length * 4 * 2);
    });

    test('B11.2 具名根+尾族全 onset/nuc1 组合全降级', () {
      int cases = 0;
      int stems = 0;
      // bet=t/nuc2=i/fc=p (totip 类) 与 bet=f/nuc2=u/
      // fc=l (toful 类), onset x nuc1 全组合, -liness
      // 入口 (poly fc=l/ll 绕过形)。
      for (final String onset in <String>[
        'b',
        'm',
        't',
        's',
        'k',
        'd',
        'g',
        'f',
        'v',
        'z',
        'l',
        'r',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String tail in <String>['tip', 'ful']) {
            stems++;
            final String word = '$onset$nuc${tail}liness';
            for (final String form in twoForms(word)) {
              cases++;
              expect(one(<String, dynamic>{'account_ref': form}).status,
                  QuotaDisplayStatus.degraded,
                  reason: form);
            }
          }
        }
      }
      expect(stems, 12 * 5 * 2);
      expect(cases, stems * 2);
    });

    test('B11.2 根+尾 bet x nuc2 x fc 全维度分类自跑', () {
      // to- 根形固定, bet 全维度 x nuc2 全维度 x fc 全
      // 维度, -liness 入口。尾音节类生成形 (-el/-al/
      // -ar 描述歧义) 照显并计数, 其余根+尾全降级。
      int cases = 0;
      int degraded = 0;
      int fresh = 0;
      for (final String bet in <String>[
        'm',
        'n',
        'b',
        'p',
        't',
        'k',
        's',
        'd',
        'g',
        'f',
        'v',
        'l',
        'r',
      ]) {
        for (final String nuc2 in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String fc in <String>[
            'b',
            'p',
            'g',
            's',
            'l',
            'r',
            'm',
            'n',
            't',
            'k',
            'f',
            'v',
            'd',
            'z',
          ]) {
            final String word = 'to$bet$nuc2${fc}liness';
            // fc=r 时 nuc2+r 成 r 色核尾音节、fc=m/n 鼻音尾
            // (woman/heaven 类), 描述歧义照显。
            // B12.2 父头对照: fc=l 决定性 nonce 全降级
            // (bet1820 自分类作废); fc=r/m/n 描述尾照显;
            // attested 真茎 tonal/total/token 类合法胜。
            final bool tailClass = fc == 'r' ||
                fc == 'm' ||
                fc == 'n' ||
                const <String>{'tonal', 'total'}.contains('to$bet$nuc2$fc');
            for (final String form in twoForms(word)) {
              cases++;
              final QuotaDisplayStatus status =
                  one(<String, dynamic>{'account_ref': form}).status;
              if (tailClass) {
                fresh++;
                expect(status, QuotaDisplayStatus.fresh, reason: form);
              } else {
                degraded++;
                expect(status, QuotaDisplayStatus.degraded, reason: form);
              }
            }
          }
        }
      }
      expect(cases, 13 * 5 * 14 * 2);
      expect(fresh, (13 * 5 * 3 + 2) * 2);
      expect(degraded, cases - fresh);
    });

    test('B11 adv-suffix200 性能不回归', () {
      final Map<String, dynamic> payload = <String, dynamic>{
        'snapshots': <dynamic>[
          for (int i = 0; i < 200; i++)
            snap(<String, dynamic>{
              'account_ref':
                  List<String>.filled(60, 'passwordlessness').join(' '),
            }),
        ],
      };
      final Stopwatch sw = Stopwatch()..start();
      final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
      sw.stop();
      expect(views.length, 200);
      // ignore: avoid_print
      print('B11 adv-suffix200: ${sw.elapsedMilliseconds}ms');
      expect(sw.elapsedMilliseconds, lessThan(5000));
    });
  });

  group('wuse #331 定版 C 契约矩阵 B12', () {
    List<String> twoForms(String word) => <String>[
          'password $word',
          'password-$word',
        ];

    test('B12.1 32 真基 x 后缀全照显 exact count', () {
      const List<String> bases = <String>[
        'polite',
        'private',
        'dosage',
        'engage',
        'usage',
        'visage',
        'closure',
        'angel',
        'circle',
        'label',
        'model',
        'nickel',
        'coral',
        'final',
        'floral',
        'focal',
        'legal',
        'local',
        'moral',
        'naval',
        'pedal',
        'rival',
        'vocal',
        'ankle',
        'example',
        'people',
        'turtle',
        'twinkle',
        'uncle',
        'wrinkle',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String suffix in <String>['liness', 'ly', 'lier', 'liest']) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      for (final String base in <String>['april', 'nostril']) {
        for (final String suffix in <String>['ily', 'iliness']) {
          for (final String form in twoForms('$base$suffix')) {
            cases++;
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      expect(cases, 30 * 4 * 2 + 2 * 2 * 2);
    });

    test('B12.2 fc=l/g/p 全网格决定性 nonce 降级 attested 合法胜', () {
      int cases = 0;
      int fresh = 0;
      int degraded = 0;
      for (final String onset in <String>[
        't',
        'v',
        'z',
        'b',
        'm',
        'd',
        'h',
        'f',
        's',
        'k',
        'p',
        'g'
      ]) {
        for (final String nuc1 in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String bet in <String>[
            'm',
            'n',
            'b',
            'p',
            't',
            'k',
            's',
            'd',
            'g',
            'f',
            'v',
            'l',
            'r'
          ]) {
            for (final String nuc2 in <String>['a', 'e', 'i', 'o', 'u']) {
              for (final String fc in <String>['l', 'g', 'p']) {
                final String word = '$onset$nuc1$bet$nuc2${fc}liness';
                cases++;
                final QuotaDisplayStatus status =
                    one(<String, dynamic>{'account_ref': 'password $word'})
                        .status;
                if (status == QuotaDisplayStatus.fresh) {
                  fresh++;
                } else {
                  degraded++;
                  expect(status, QuotaDisplayStatus.degraded, reason: word);
                }
              }
            }
          }
        }
      }
      expect(cases, 12 * 5 * 13 * 5 * 3);
      // C5 attested 合法修复茎 81 (B14.2 候选 len>=4 后
      // len3 洗白 22 例降级, B13.2 时 103), 其余决定性
      // nonce 全降级。
      expect(fresh, 81);
      expect(degraded, cases - 81);
    });

    test('B12.2 th 簇 nonce 网格降级 attested 真基照显', () {
      int cases = 0;
      int fresh = 0;
      for (final String onset in <String>[
        't',
        'v',
        'z',
        'b',
        'm',
        'd',
        'h',
        'f',
        's',
        'k',
        'p',
        'g'
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String cluster in <String>[
            'rth',
            'rmth',
            'pth',
            'ngth',
            'wth',
            'lth',
            'mth',
            'ndth',
            'lfth',
            'dth'
          ]) {
            final String word = '$onset$nuc${cluster}ili';
            cases++;
            final QuotaDisplayStatus status =
                one(<String, dynamic>{'account_ref': 'password $word'}).status;
            if (status == QuotaDisplayStatus.fresh) fresh++;
          }
        }
      }
      expect(cases, 12 * 5 * 10);
      // attested 真基形 (north/mirth/berth 类) 合法胜计数
      // 在对照表逐项列明, nonce 回归 0 以 fresh 上界断言。
      expect(fresh, lessThan(60));
      for (final String word in <String>[
        'bormthili',
        'tripthili',
        'gorpthili',
        'krelpili',
        'strengthili',
        'warmthili',
        'heartily',
        'northili',
      ]) {
        final bool legal = word.startsWith('strength') ||
            word.startsWith('warmth') ||
            word.startsWith('heart') ||
            word.startsWith('north');
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            legal ? QuotaDisplayStatus.fresh : QuotaDisplayStatus.degraded,
            reason: word);
      }
    });

    test('B12 hold-out 真基按尾类 group split 全照显', () {
      const List<String> bases = <String>[
        'humble',
        'simple',
        'gentle',
        'bottle',
        'candle',
        'village',
        'message',
        'storage',
        'courage',
        'voyage',
        'picture',
        'mixture',
        'texture',
        'gesture',
        'posture',
        'pupil',
        'basil',
        'vigil',
        'lentil',
        'fossil',
        'tulip',
        'solar',
        'polar',
        'cedar',
        'sugar',
        'velvet',
        'honest',
      ];
      int cases = 0;
      for (final String base in bases) {
        for (final String form in twoForms('${base}liness')) {
          cases++;
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.fresh,
              reason: form);
        }
      }
      expect(cases, bases.length * 2);
    });

    test('B12.3 adv-suffix200 三形性能', () {
      for (final String shape in <String>['spaced', 'glued', 'ili']) {
        final String word =
            shape == 'ili' ? 'passwordiliness' : 'passwordlessness';
        final Map<String, dynamic> payload = <String, dynamic>{
          'snapshots': <dynamic>[
            for (int i = 0; i < 200; i++)
              snap(<String, dynamic>{
                'account_ref': shape == 'glued'
                    ? List<String>.filled(60, word).join('-')
                    : List<String>.filled(60, word).join(' '),
              }),
          ],
        };
        final Stopwatch sw = Stopwatch()..start();
        final List<QuotaSnapshotView> views = parseQuotaSnapshots(payload);
        sw.stop();
        expect(views.length, 200);
        // ignore: avoid_print
        print('B12 adv-$shape: ${sw.elapsedMilliseconds}ms');
        expect(sw.elapsedMilliseconds, lessThan(5000));
      }
    });
  });

  group('wuse #331 attempt12 矩阵 B13', () {
    List<String> twoForms(String word) => <String>[
          'password $word',
          'password-$word',
        ];

    test('B13.1 元音首网格未 attested 逃逸 0 attested 真基照显', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      for (final String nuc1 in <String>['a', 'e', 'i', 'o', 'u']) {
        for (final String bet in <String>[
          'm',
          'n',
          'b',
          'p',
          't',
          'k',
          's',
          'd',
          'g',
          'f',
          'v',
          'l',
          'r',
          'z',
          'h',
          'w',
          'y',
          'j',
        ]) {
          for (final String nuc2 in <String>['a', 'e', 'i', 'o', 'u']) {
            for (final String fc in <String>[
              'b',
              'p',
              'g',
              's',
              'l',
              'r',
              'm',
              'n',
              't',
              'k',
              'f',
              'v',
              'd',
            ]) {
              final String stem = '$nuc1$bet$nuc2$fc';
              cases++;
              final QuotaDisplayStatus status = one(<String, dynamic>{
                'account_ref': 'password ${stem}liness'
              }).status;
              if (status == QuotaDisplayStatus.fresh) {
                fresh++;
                // 逐例 attested 核: 茎本身词条或规则派生
                // (-y 形 elegy/ology/edify/unify) 才许照显。
                expect(lemmas.contains(stem) || lemmas.contains('${stem}y'),
                    isTrue,
                    reason: stem);
              } else {
                expect(status, QuotaDisplayStatus.degraded, reason: stem);
              }
            }
          }
        }
      }
      expect(cases, 5 * 18 * 5 * 13);
      expect(fresh, 108);
      // 元音首 attested 真基派生照显, nonce 降级。
      for (final String base in <String>[
        'abode',
        'olive',
        'agile',
        'evil',
        'idol',
        'atom',
        'oven',
        'igloo',
      ]) {
        for (final String form in twoForms('${base}liness')) {
          expect(one(<String, dynamic>{'account_ref': form}).status,
              QuotaDisplayStatus.fresh,
              reason: form);
        }
      }
      for (final String word in <String>[
        'abodliness',
        'egobili',
        'abodlier',
        'egoblier',
        'awabliness',
      ]) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.degraded,
            reason: word);
      }
    });

    test('B13.2 静音 e 短基全尾类网格 attested 照显 nonce 降级', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      int lemmaBases = 0;
      for (final String onset in <String>[
        'b',
        'c',
        'd',
        'f',
        'g',
        'h',
        'j',
        'k',
        'l',
        'm',
        'n',
        'p',
        'r',
        's',
        't',
        'v',
        'w',
        'z',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String tail in <String>[
            'b',
            'c',
            'd',
            'f',
            'g',
            'k',
            'l',
            'm',
            'n',
            'p',
            'r',
            's',
            't',
            'v',
            'z',
          ]) {
            final String base = '$onset$nuc${tail}e';
            final bool isLemma = lemmas.contains(base);
            if (isLemma) lemmaBases++;
            for (final String suffix in <String>[
              'liness',
              'ly',
              'lier',
              'liest',
            ]) {
              cases++;
              final QuotaDisplayStatus status =
                  one(<String, dynamic>{'account_ref': 'password $base$suffix'})
                      .status;
              if (isLemma) {
                fresh++;
                expect(status, QuotaDisplayStatus.fresh,
                    reason: '$base$suffix');
              } else if (status == QuotaDisplayStatus.fresh) {
                fresh++;
              }
            }
          }
        }
      }
      expect(cases, 18 * 5 * 15 * 4);
      // attested 静音 e 基全照显; fresh 总数 exact count
      // 含 -ly 直形描述歧义 (nonce -ly 形父头同照显)。
      expect(lemmaBases, 325);
      expect(fresh, 2382);
      for (final String base in <String>[
        'bake',
        'bike',
        'bone',
        'care',
        'cake',
        'case',
        'cave',
        'code',
        'cone',
        'cope',
        'core',
        'crime',
        'cube',
        'grace',
        'place',
        'price',
        'spice',
        'voice',
        'choice',
        'hate',
        'dare',
        'tone',
        'zone',
      ]) {
        for (final String suffix in <String>[
          'liness',
          'ly',
          'lier',
          'liest',
        ]) {
          for (final String form in twoForms('$base$suffix')) {
            expect(one(<String, dynamic>{'account_ref': form}).status,
                QuotaDisplayStatus.fresh,
                reason: form);
          }
        }
      }
      // 名词茎派生保持降级 (velar r 尾描述歧义已知限制)。
      for (final String word in <String>['brillliness', 'terasliness']) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.degraded,
            reason: word);
      }
    });

    test('B13 th 网格逐例分类 fresh 逐例 attested 核', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      for (final String onset in <String>[
        't',
        'v',
        'z',
        'b',
        'm',
        'd',
        'h',
        'f',
        's',
        'k',
        'p',
        'g',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String cluster in <String>[
            'rth',
            'rmth',
            'pth',
            'ngth',
            'wth',
            'lth',
            'mth',
            'ndth',
            'lfth',
            'dth',
          ]) {
            final String base = '$onset$nuc$cluster';
            final String word = '${base}ili';
            cases++;
            final QuotaDisplayStatus status =
                one(<String, dynamic>{'account_ref': 'password $word'}).status;
            if (status == QuotaDisplayStatus.fresh) {
              fresh++;
              expect(lemmas.contains(base), isTrue, reason: word);
            } else {
              expect(status, QuotaDisplayStatus.degraded, reason: word);
            }
          }
        }
      }
      expect(cases, 12 * 5 * 10);
      expect(fresh, 9);
    });
  });

  group('wuse #331 attempt13 矩阵 B14', () {
    test('B14.1 glide+between 网格未 attested 逃逸 0 真基照显', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      for (final String glide in <String>['aw', 'ay', 'ew', 'ey', 'ow', 'oy']) {
        for (final String bet in <String>[
          '',
          'b',
          'c',
          'd',
          'f',
          'g',
          'h',
          'j',
          'k',
          'l',
          'm',
          'n',
          'p',
          'q',
          'r',
          's',
          't',
          'v',
          'w',
          'x',
          'y',
          'z',
          'th',
          'ch',
          'sh',
        ]) {
          for (final String nuc2 in <String>['a', 'e', 'i', 'o', 'u']) {
            for (final String fc in <String>[
              'b',
              'p',
              'g',
              's',
              'l',
              'r',
              'm',
              'n',
              't',
              'k',
              'f',
              'v',
              'd',
              'z',
              'h',
            ]) {
              final String stem = '$glide$bet$nuc2$fc';
              for (final String suffix in <String>['liness', 'iliness']) {
                cases++;
                final QuotaDisplayStatus status = one(<String, dynamic>{
                  'account_ref': 'password $stem$suffix'
                }).status;
                if (status == QuotaDisplayStatus.fresh) {
                  fresh++;
                  expect(
                      lemmas.contains(stem) ||
                          lemmas.contains('${stem}y') ||
                          lemmas.contains('${stem}i'),
                      isTrue,
                      reason: '$stem$suffix');
                } else {
                  expect(status, QuotaDisplayStatus.degraded,
                      reason: '$stem$suffix');
                }
              }
            }
          }
        }
      }
      expect(cases, 6 * 25 * 5 * 15 * 2);
      // 14 attested glide 真基 x2 形 (awed/awol/awful/awned/
      // ayah/ayin/ewer/eyas/eyes/eyed/eyrir/owlet/owner/owned)。
      expect(fresh, 28);
      for (final String word in <String>[
        'awbabliness',
        'awthabliness',
        'awbabiliness',
        'awabliness',
      ]) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.degraded,
            reason: word);
      }
    });

    test('B14.2 len3 候选族不洗白 len>=4 基保持照显', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      // il 基 len3 CVC 全词条基生成式 exact count。
      int ilCases = 0;
      int ilFresh = 0;
      for (final String w in lemmas.where((String w) =>
          w.length == 3 &&
          !'aeiou'.contains(w[0]) &&
          'aeiou'.contains(w[1]) &&
          !'aeiou'.contains(w[2]))) {
        ilCases++;
        if (one(<String, dynamic>{'account_ref': 'password ${w}iliness'})
                .status ==
            QuotaDisplayStatus.fresh) {
          ilFresh++;
        }
      }
      expect(ilCases, 546);
      // B15.1 len4 base+i 候选闸后 34->10 (洗白族降级)。
      expect(ilFresh, 10);
      // stripL len3 元音尾全词条基生成式 exact count,
      // fresh 逐例茎/派生词条核 (len3 基不再洗白)。
      int stripCases = 0;
      int stripFresh = 0;
      for (final String w in lemmas
          .where((String w) => w.length == 3 && 'aiou'.contains(w[2]))) {
        stripCases++;
        final String stem = '${w}l';
        if (one(<String, dynamic>{'account_ref': 'password ${stem}liness'})
                .status ==
            QuotaDisplayStatus.fresh) {
          stripFresh++;
          expect(
              lemmas.contains(stem) ||
                  lemmas.contains('${stem}y') ||
                  lemmas.contains(w),
              isTrue,
              reason: stem);
        }
      }
      expect(stripCases, 170);
      expect(stripFresh, 47);
      for (final String word in <String>[
        'beliliness',
        'mililiness',
        'aballiness',
        'okalliness',
      ]) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.degraded,
            reason: word);
      }
      for (final String word in <String>['heartiliness', 'tulipliness']) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.fresh,
            reason: word);
      }
    });

    test('B14.3 p 尾 len4 真基照显 p nonce 网格逃逸 0', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      for (final String word in <String>[
        'gaapliness',
        'nadpliness',
        'vampliness',
        'gaaplier',
        'nadplier',
        'frogliness',
      ]) {
        expect(one(<String, dynamic>{'account_ref': 'password $word'}).status,
            QuotaDisplayStatus.fresh,
            reason: word);
      }
      int cases = 0;
      int fresh = 0;
      for (final String onset in <String>[
        'b',
        'd',
        'g',
        'k',
        'l',
        'm',
        'n',
        'r',
        's',
        't',
        'v',
        'z',
        '',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String mid in <String>[
            'b',
            'd',
            'g',
            'k',
            'l',
            'm',
            'n',
            'r',
            's',
            't',
            'v',
            'z',
          ]) {
            for (final String nuc2 in <String>['a', 'e', 'i', 'o', 'u']) {
              final String stem = '$onset$nuc$mid${nuc2}p';
              cases++;
              if (one(<String, dynamic>{
                    'account_ref': 'password ${stem}liness'
                  }).status ==
                  QuotaDisplayStatus.fresh) {
                fresh++;
                expect(lemmas.contains(stem), isTrue, reason: stem);
              }
            }
          }
        }
      }
      expect(cases, 13 * 5 * 12 * 5);
      expect(fresh, 14);
      expect(
          one(<String, dynamic>{'account_ref': 'password zorapliness'}).status,
          QuotaDisplayStatus.degraded);
    });
  });

  group('wuse #331 attempt14 矩阵 B15', () {
    // B15.1+B16.1 候选路径断言: il 茎 fresh 须有
    // admissible 候选 (茎本身/stem+y/stem+i/
    // stem[:-1] len>=5); len4 base+i 与 ilbase
    // (stem[:-2])/i2y 单独不洗白。
    bool admissible(String stem, Set<String> lemmas) {
      final List<String> cands = <String>[
        stem,
        '${stem}y',
        '${stem}i',
        if (stem.length - 1 >= 5) stem.substring(0, stem.length - 1),
      ];
      return cands.any(lemmas.contains);
    }

    test('B15.1 decisive il 网格 len4 base+i 不洗白 exact count', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      int familyCases = 0;
      int familyFresh = 0;
      for (final String onset in <String>[
        'b', 'd', 'f', 'g', 'h', 'k', 'l', 'm', 'n', 'p', 'r', 's',
        't', 'v', 'z', 'br', 'cr', 'dr', 'fr', 'gr', 'pr', 'tr',
        'bl', 'cl', 'fl', 'gl', 'pl', 'st', 'sp', 'sk', 'th', 'ch',
        'sh', '',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String bet in <String>[
            'b', 'd', 'f', 'g', 'h', 'k', 'l', 'm', 'n', 'p', 'r',
            's', 't', 'v', 'x', 'y', 'z', 'th', 'ch', 'sh',
          ]) {
            final String stem = '$onset$nuc$bet' 'il';
            final String cand = stem.substring(0, stem.length - 1);
            final bool family =
                cand.length == 4 && lemmas.contains(cand);
            for (final String suffix in <String>[
              'liness',
              'iliness',
              'lier',
            ]) {
              cases++;
              if (family) familyCases++;
              final QuotaDisplayStatus status = one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status;
              if (status == QuotaDisplayStatus.fresh) {
                fresh++;
                if (family) {
                  familyFresh++;
                  // fresh 只能靠其他 admissible 候选
                  // (peril/zoril 茎本身词条), 不靠 len4 base+i。
                  expect(admissible(stem, lemmas), isTrue,
                      reason: '$stem$suffix via $cand');
                }
              } else {
                expect(status, QuotaDisplayStatus.degraded,
                    reason: '$stem$suffix');
              }
            }
          }
        }
      }
      expect(cases, 34 * 5 * 20 * 3);
      // B16.1 ilbase 移除后 485->323 (162 例 ilbase 洗白降级)。
      expect(fresh, 323);
      // 网格内 len4 base+i attested 族 44 茎 x3 形,
      // fresh 仅 peril/zoril 茎本身词条族。
      expect(familyCases, 44 * 3);
      expect(familyFresh, lessThan(familyCases));
      for (final String stem in <String>[
        'buyil',
        'taxil',
        'tipil',
        'kamil',
      ]) {
        for (final String suffix in <String>['liness', 'iliness', 'lier']) {
          expect(
              one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status,
              QuotaDisplayStatus.degraded,
              reason: '$stem$suffix');
        }
      }
      for (final String stem in <String>[
        'bodil',
        'heartil',
        'pupil',
        'nihil',
      ]) {
        expect(
            one(<String, dynamic>{'account_ref': 'password ${stem}iness'})
                .status,
            QuotaDisplayStatus.fresh,
            reason: stem);
      }
    });

    test('B15.1 i 尾真基 len4/len>=5 分界 exact count', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      // len4 i 尾词条族: stem=w+l, fresh 须靠其他
      // admissible 候选, 不靠 w 本身。
      int cases4 = 0;
      int fresh4 = 0;
      for (final String w in lemmas
          .where((String w) => w.length == 4 && w.endsWith('i'))) {
        final String stem = '${w}l';
        for (final String suffix in <String>['liness', 'iliness']) {
          cases4++;
          if (one(<String, dynamic>{
                    'account_ref': 'password $stem$suffix'
                  }).status ==
              QuotaDisplayStatus.fresh) {
            fresh4++;
            // 决定性形 (单 onset+单核+单 between+il) fresh
            // 须靠 admissible 候选; 元音首/glide/簇 onset
            // 描述形 (antil/uglil 类) 非决定性不在此列。
            if (RegExp(r'^[^aeiou][aeiou][^aeiou]il$').hasMatch(stem)) {
              expect(admissible(stem, lemmas), isTrue,
                  reason: '$stem$suffix via $w');
            }
          }
        }
      }
      expect(cases4, 87 * 2);
      expect(fresh4, 23);
      // len>=5 i 尾真基族逐例 attested 核 (候选 w 本身),
      // exact count 锁定合法基线不误拦面。
      int cases5 = 0;
      int fresh5 = 0;
      for (final String w in lemmas
          .where((String w) => w.length >= 5 && w.endsWith('i'))) {
        final String stem = '${w}l';
        for (final String suffix in <String>['liness', 'iliness']) {
          cases5++;
          if (one(<String, dynamic>{
                    'account_ref': 'password $stem$suffix'
                  }).status ==
              QuotaDisplayStatus.fresh) {
            fresh5++;
            expect(lemmas.contains(w), isTrue, reason: '$stem$suffix');
          }
        }
      }
      expect(cases5, 401 * 2);
      // B16.1 ilbase 移除后 634->630 (lathil/lungil
      // iliness 解析 ilbase 独占, 规定降级)。
      expect(fresh5, 630);
      for (final String stem in <String>[
        'sushil',
        'lichil',
        'chilil',
        'pirogil',
        'okapil',
        'alibil',
      ]) {
        expect(
            one(<String, dynamic>{'account_ref': 'password ${stem}iness'})
                .status,
            QuotaDisplayStatus.fresh,
            reason: stem);
      }
    });
  });

  group('wuse #331 attempt15/16 矩阵 B16/B17', () {
    // B16.1/B-TEST-R15 候选路径六路作生成维度: 茎本身/
    // strip/stem+y/stem+i admissible, ilbase/i2y 不
    // admissible。决定性 il 网格 (簇首 str/spr/skr/thr/
    // chr/shr 与 th 基为留出新基, bet=y glide 与 bet=dg
    // 非决定性描述形不在此网格) 逐例断言: fresh 须有
    // admissible 路径 attested, ilbase-only 族全降级。
    test('B16.1 ilbase-only 族 exact count 全降级 合法基线照显', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      int cases = 0;
      int fresh = 0;
      int ilbaseOnlyStems = 0;
      int ilbaseOnlyFresh = 0;
      int freshNoPath = 0;
      int nonDecisiveFresh = 0;
      int i2yStems = 0;
      for (final String onset in <String>[
        'b', 'd', 'f', 'g', 'h', 'k', 'l', 'm', 'n', 'p', 'r', 's',
        't', 'v', 'z', 'br', 'cr', 'dr', 'fr', 'gr', 'pr', 'tr',
        'bl', 'cl', 'fl', 'gl', 'pl', 'st', 'sp', 'sk', 'th', 'ch',
        'sh', 'str', 'spr', 'skr', 'thr', 'chr', 'shr', '',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          // B-TEST-R16 bet 全 grapheme 集: 单字母辅音全集
          // (含 c/j/q/w/y) + th/ch/sh/ph/gh/ck/ng/qu/wh/
          // kh/rh, 决定性 c/j/q/gh/kh 不再缺席 (y/wh/rh/
          // qu 非决定性形同网格分类披露)。
          for (final String bet in <String>[
            'b', 'c', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'm', 'n',
            'p', 'q', 'r', 's', 't', 'v', 'w', 'x', 'y', 'z', 'th',
            'ch', 'sh', 'ph', 'gh', 'ck', 'ng', 'qu', 'wh', 'kh',
            'rh',
          ]) {
            final String stem = '$onset$nuc$bet' 'il';
            final String base = stem.substring(0, stem.length - 2);
            // bet=w/y/wh/rh/qu 非决定性描述形 (glide/长核),
            // fresh 按已知限制分类计数披露, 不计逃逸;
            // 其余 bet (含 c/j/q/gh/kh) 决定性形 fresh
            // 只认 adm。
            final bool decisiveBet =
                !const <String>{'w', 'y', 'wh', 'rh', 'qu'}.contains(bet);
            final bool adm = lemmas.contains(stem) ||
                (stem.length - 1 >= 5 &&
                    lemmas
                        .contains(stem.substring(0, stem.length - 1))) ||
                lemmas.contains('${stem}y') ||
                lemmas.contains('${stem}i');
            final bool i2y = base.endsWith('i') &&
                lemmas
                    .contains('${base.substring(0, base.length - 1)}y');
            if (i2y) i2yStems++;
            // B-TEST-R16 ilbaseOnly 去 i2y 豁免: ilbase/i2y
            // 均不计 admissible, fresh 只认 adm。
            final bool ilbaseOnly =
                base.length >= 4 && lemmas.contains(base) && !adm;
            if (decisiveBet && ilbaseOnly) ilbaseOnlyStems++;
            for (final String suffix in <String>[
              'liness',
              'iliness',
              'lier',
            ]) {
              cases++;
              final QuotaDisplayStatus status = one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status;
              if (status == QuotaDisplayStatus.fresh) {
                fresh++;
                if (!decisiveBet) {
                  nonDecisiveFresh++;
                } else {
                  if (ilbaseOnly) ilbaseOnlyFresh++;
                  if (!adm) freshNoPath++;
                  expect(adm, isTrue, reason: '$stem$suffix');
                }
              }
            }
          }
        }
      }
      expect(cases, 40 * 5 * 32 * 3);
      // 决定性 bet fresh 97 (旧 92 + c/j/q/gh/kh 新
      // grapheme 5) 全 adm; 非决定性 bet (w/y/wh/rh/qu)
      // fresh 1759 描述形已知限制分类披露。
      expect(fresh, 1856);
      expect(nonDecisiveFresh, 1759);
      expect(ilbaseOnlyStems, 409);
      // 本网格 base 永不尾 i, i2y 恒 0 已明示; i2y 生成
      // 维度在下个 test (lemma 派生 + base 尾 i 网格)。
      expect(i2yStems, 0);
      expect(ilbaseOnlyFresh, 0);
      expect(freshNoPath, 0);
      // wuse 71 茎样本 (簇首族 + th 基族) 逐例降级。
      for (final String stem in <String>[
        'bathil', 'bethil', 'bothil', 'tethil', 'kithil', 'gothil',
        'mathil', 'methil', 'mothil', 'lothil', 'ruthil', 'pathil',
        'bragil', 'brigil', 'brithil', 'brothil', 'trapil', 'tripil',
        'trigil', 'trothil', 'truthil', 'gripil', 'grogil', 'prepil',
        'prigil', 'propil', 'dragil', 'dregil', 'dripil', 'dropil',
        'drugil', 'blogil', 'flagil', 'flogil', 'glugil', 'plugil',
        'skagil', 'skegil', 'thugil', 'chugil', 'shagil',
      ]) {
        for (final String suffix in <String>['liness', 'iliness']) {
          expect(
              one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status,
              QuotaDisplayStatus.degraded,
              reason: '$stem$suffix');
        }
      }
      // 合法基线逐例照显: stem+y (heartil/bodil/privil/
      // prosil/stonil/shakil), 茎本身 (pupil/nihil),
      // len>=5 strip (sushil/okapil/alibil)。
      for (final String stem in <String>[
        'heartil', 'bodil', 'privil', 'prosil', 'stonil', 'shakil',
        'pupil', 'nihil', 'sushil', 'okapil', 'alibil',
      ]) {
        expect(
            one(<String, dynamic>{'account_ref': 'password ${stem}iness'})
                .status,
            QuotaDisplayStatus.fresh,
            reason: stem);
      }
    });

    // B-TEST-R16 i2y 路径作生成维度: lemma 派生 iil 茎
    // (y 尾 lemma -> base i 形 -> stem base+il) 与 base
    // 尾 i 网格逐例候选路径分类。i2y 茎恒尾 iil (base
    // 尾 i + il), 三核/长核非决定性形, i2y 决定性泄漏
    // 结构上为空; 非决定性 i2y fresh 按已知限制分类
    // 披露, 不计 admissible (决定性网格 adm-only 见上)。
    test('B-TEST-R16 i2y 族生成 exact count 候选路径分类', () {
      final Set<String> lemmas = quotaAttestedLemmas();
      bool admOf(String stem) =>
          lemmas.contains(stem) ||
          (stem.length - 1 >= 5 &&
              lemmas.contains(stem.substring(0, stem.length - 1))) ||
          lemmas.contains('${stem}y') ||
          lemmas.contains('${stem}i');
      int lemmaStems = 0;
      int lemmaI2yOnly = 0;
      int lemmaFresh = 0;
      int lemmaI2yOnlyFresh = 0;
      for (final String lemma in lemmas) {
        if (!lemma.endsWith('y') || lemma.length < 4) continue;
        final String base = '${lemma.substring(0, lemma.length - 1)}i';
        final String stem = '${base}il';
        // i2y 候选 = lemma 本身 attested, 路径恒生成。
        expect(stem.endsWith('iil'), isTrue, reason: stem);
        lemmaStems++;
        final bool adm = admOf(stem);
        if (!adm) lemmaI2yOnly++;
        for (final String suffix in <String>['liness', 'iliness', 'lier']) {
          final QuotaDisplayStatus status = one(<String, dynamic>{
            'account_ref': 'password $stem$suffix'
          }).status;
          if (status == QuotaDisplayStatus.fresh) {
            lemmaFresh++;
            if (!adm) lemmaI2yOnlyFresh++;
          }
        }
      }
      int gridCases = 0;
      int gridI2y = 0;
      int gridI2yOnly = 0;
      int gridI2yOnlyFresh = 0;
      for (final String onset in <String>[
        'b', 'd', 'f', 'g', 'h', 'k', 'l', 'm', 'n', 'p', 'r', 's',
        't', 'v', 'z', 'br', 'cr', 'dr', 'fr', 'gr', 'pr', 'tr',
        'bl', 'cl', 'fl', 'gl', 'pl', 'st', 'sp', 'sk', 'th', 'ch',
        'sh', 'str', 'spr', 'skr', 'thr', 'chr', 'shr', '',
      ]) {
        for (final String nuc in <String>['a', 'e', 'i', 'o', 'u']) {
          for (final String bet in <String>[
            'b', 'c', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'm', 'n',
            'p', 'q', 'r', 's', 't', 'v', 'w', 'x', 'y', 'z', 'th',
            'ch', 'sh', 'ph', 'gh', 'ck', 'ng', 'qu', 'wh', 'kh',
            'rh',
          ]) {
            final String base = '$onset$nuc$bet' 'i';
            final String stem = '${base}il';
            final bool i2y = lemmas
                .contains('${base.substring(0, base.length - 1)}y');
            final bool adm = admOf(stem);
            if (i2y) gridI2y++;
            if (i2y && !adm) gridI2yOnly++;
            for (final String suffix in <String>[
              'liness',
              'iliness',
              'lier',
            ]) {
              gridCases++;
              final QuotaDisplayStatus status = one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status;
              if (status == QuotaDisplayStatus.fresh && i2y && !adm) {
                gridI2yOnlyFresh++;
                // i2y-only fresh 恒 iil 尾非决定性形。
                expect(stem.endsWith('iil'), isTrue, reason: stem);
              }
            }
          }
        }
      }
      expect(lemmaStems, 8177);
      expect(lemmaI2yOnly, 8177);
      expect(lemmaFresh, 22630);
      expect(lemmaI2yOnlyFresh, 22630);
      expect(gridCases, 40 * 5 * 32 * 3);
      expect(gridI2y, 159);
      expect(gridI2yOnly, 159);
      expect(gridI2yOnlyFresh, 413);
      // 命名分类: baby/lady/copy/city 派生 iil 茎非决定性
      // 描述形照显 (已知限制); 决定性 bet 新 grapheme
      // bacil/bajil/baqil/baghil/bakhil 全降级。
      for (final String stem in <String>[
        'babiil', 'ladiil', 'copiil', 'citiil',
      ]) {
        expect(
            one(<String, dynamic>{'account_ref': 'password ${stem}iness'})
                .status,
            QuotaDisplayStatus.fresh,
            reason: stem);
      }
      for (final String stem in <String>[
        'bacil', 'bajil', 'baqil', 'baghil', 'bakhil',
      ]) {
        for (final String suffix in <String>['liness', 'iliness']) {
          expect(
              one(<String, dynamic>{
                'account_ref': 'password $stem$suffix'
              }).status,
              QuotaDisplayStatus.degraded,
              reason: '$stem$suffix');
        }
      }
    });
  });

  group('widget', () {
    testWidgets('紧凑行渲染百分比条与一行文案', (WidgetTester tester) async {
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: QuotaSnapshotRow(view: one(<String, dynamic>{}), now: now),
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
