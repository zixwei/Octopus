import 'package:flutter_test/flutter_test.dart';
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
}
