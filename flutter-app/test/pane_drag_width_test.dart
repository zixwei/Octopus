import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/pages/agents_page.dart';

void main() {
  group('clampPaneWidth (三栏间隙拖动调宽)', () {
    test('正常范围内原样', () {
      expect(
        clampPaneWidth(
          desired: 316,
          maxWidth: kContactsMaxWidth,
          totalWidth: 1400,
          otherWidth: 304,
          gaps: 24,
        ),
        316,
      );
    });
    test('不小于最小宽度', () {
      expect(
        clampPaneWidth(
          desired: 100,
          maxWidth: kContactsMaxWidth,
          totalWidth: 1400,
          otherWidth: 304,
          gaps: 24,
        ),
        kPaneMinWidth,
      );
    });
    test('不大于各自最大宽度', () {
      expect(
        clampPaneWidth(
          desired: 900,
          maxWidth: kContactsMaxWidth,
          totalWidth: 2000,
          otherWidth: 304,
          gaps: 24,
        ),
        kContactsMaxWidth,
      );
      expect(
        clampPaneWidth(
          desired: 900,
          maxWidth: kBoardMaxWidth,
          totalWidth: 2000,
          otherWidth: 316,
          gaps: 24,
        ),
        kBoardMaxWidth,
      );
    });
    test('不挤占中间主聊保底宽度', () {
      // 总宽 1100, 另一侧 304, 间隙 24, 中间保底 360 -> 上限 412。
      expect(
        clampPaneWidth(
          desired: 480,
          maxWidth: kContactsMaxWidth,
          totalWidth: 1100,
          otherWidth: 304,
          gaps: 24,
        ),
        412,
      );
    });
    test('窗口极窄时回退最小宽度不崩', () {
      expect(
        clampPaneWidth(
          desired: 316,
          maxWidth: kContactsMaxWidth,
          totalWidth: 700,
          otherWidth: 304,
          gaps: 24,
        ),
        kPaneMinWidth,
      );
    });
  });

  group('resolvePaneWidths 组合 (F1: 损坏存储值不破中栏保底)', () {
    ({double contacts, double board}) resolve({
      double total = 1100,
      double? contacts,
      double? board,
      bool boardOpen = true,
    }) =>
        resolvePaneWidths(
          totalWidth: total,
          gaps: 24,
          boardOpen: boardOpen,
          contactsOverride: contacts,
          boardOverride: board,
          defaultContacts: 316,
          defaultBoard: 304,
        );

    test('wuse 反例: contacts=100, board=520, total=1100 -> 中栏 >= 360', () {
      final r = resolve(contacts: 100, board: 520);
      expect(r.contacts, kPaneMinWidth);
      expect(r.board, 496);
      expect(1100 - r.contacts - r.board - 24,
          greaterThanOrEqualTo(kCenterMinWidth));
    });
    test('contacts 为 0 / 负数 / NaN / 无穷同类不破保底', () {
      for (final double bad in <double>[
        0,
        -500,
        double.nan,
        double.infinity,
        double.negativeInfinity,
      ]) {
        final r = resolve(contacts: bad, board: 520);
        expect(1100 - r.contacts - r.board - 24,
            greaterThanOrEqualTo(kCenterMinWidth),
            reason: 'contacts=$bad');
        expect(r.contacts, greaterThanOrEqualTo(kPaneMinWidth));
        expect(r.board, lessThanOrEqualTo(kBoardMaxWidth));
      }
    });
    test('两侧都存最大值, 窄宽 980 仍保中栏', () {
      final r = resolve(total: 980, contacts: 480, board: 520);
      expect(980 - r.contacts - r.board - 24,
          greaterThanOrEqualTo(kCenterMinWidth));
    });
    test('正常存储值原样保留', () {
      final r = resolve(total: 1400, contacts: 350, board: 400);
      expect(r.contacts, 350);
      expect(r.board, 400);
    });
    test('board 关闭时 contacts 对 0 钳制', () {
      final r = resolve(total: 900, contacts: 480, boardOpen: false);
      expect(900 - r.contacts - 24,
          greaterThanOrEqualTo(kCenterMinWidth));
    });
  });

  group('parsePaneWidths 形状矩阵', () {
    test('正常对象只取两键', () {
      expect(parsePaneWidths('{"contacts":316,"board":304,"x":1}'),
          <String, double>{'contacts': 316, 'board': 304});
    });
    test('非对象顶层 / 坏 JSON / 空 -> 空', () {
      for (final String? raw in <String?>[
        null,
        '',
        'not json',
        '[316,304]',
        '"316"',
        '316',
        'true',
        '{"contacts":316',
      ]) {
        expect(parsePaneWidths(raw), isEmpty, reason: '$raw');
      }
    });
    test('字符串/数组/布尔/嵌套/null 值丢弃, 合法键保留', () {
      expect(
        parsePaneWidths(
            '{"contacts":"316","board":304}'),
        <String, double>{'board': 304},
      );
      expect(parsePaneWidths('{"contacts":[316],"board":true}'), isEmpty);
      expect(
          parsePaneWidths('{"contacts":{"w":316},"board":null}'), isEmpty);
    });
  });
}
