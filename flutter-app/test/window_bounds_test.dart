import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/window_bounds.dart';

void main() {
  test('默认与最小窗口都是 16:9', () {
    expect(kDefaultWindowSize, const Size(1280, 720));
    expect(kDefaultWindowSize.width / kDefaultWindowSize.height,
        closeTo(16 / 9, 0.001));
    expect(kMinimumWindowSize.width / kMinimumWindowSize.height,
        closeTo(16 / 9, 0.001));
    // 1366x768 笔记本放得下默认窗口。
    expect(kDefaultWindowSize.width, lessThanOrEqualTo(1366));
    expect(kDefaultWindowSize.height, lessThanOrEqualTo(768));
  });

  test('尺寸位置最大化状态存取往返', () {
    const WindowBounds bounds = WindowBounds(
      rect: Rect.fromLTWH(120, 80, 1600, 900),
      maximized: true,
    );
    final WindowBounds? decoded = WindowBounds.decode(bounds.encode());
    expect(decoded?.rect, bounds.rect);
    expect(decoded?.maximized, isTrue);
  });

  test('损坏或越界存档回退 null, 过小尺寸钳到最小值', () {
    expect(WindowBounds.decode(null), isNull);
    expect(WindowBounds.decode(''), isNull);
    expect(WindowBounds.decode('not json'), isNull);
    expect(
      WindowBounds.decode('{"left":99999,"top":0,"width":1280,"height":720}'),
      isNull,
    );
    final WindowBounds? small = WindowBounds.decode(
        '{"left":0,"top":0,"width":300,"height":200,"maximized":false}');
    expect(small?.rect.size, kMinimumWindowSize);
    expect(small?.maximized, isFalse);
  });

  // wuse 复核 B2: 拔掉第二屏后不能恢复到屏幕外。
  group('clampToVisibleAreas 显示器可见区校验', () {
    // 主屏工作区 (1920x1080 扣任务栏), 第二屏在右侧。
    const Rect primary = Rect.fromLTWH(0, 0, 1920, 1040);
    const Rect secondary = Rect.fromLTWH(1920, 0, 1920, 1040);

    test('在主屏内原样保留', () {
      const WindowBounds bounds =
          WindowBounds(rect: Rect.fromLTWH(120, 80, 1280, 720));
      expect(bounds.clampToVisibleAreas(<Rect>[primary])?.rect, bounds.rect);
    });

    test('第二屏还在时其上位置原样保留, 含左侧负坐标副屏', () {
      const WindowBounds right =
          WindowBounds(rect: Rect.fromLTWH(2100, 100, 1280, 720));
      expect(
        right.clampToVisibleAreas(<Rect>[primary, secondary],
            primaryArea: primary)?.rect,
        right.rect,
      );
      const Rect leftScreen = Rect.fromLTWH(-1920, 0, 1920, 1040);
      const WindowBounds left =
          WindowBounds(rect: Rect.fromLTWH(-1700, 100, 1280, 720));
      expect(
        left.clampToVisibleAreas(<Rect>[primary, leftScreen],
            primaryArea: primary)?.rect,
        left.rect,
      );
    });

    test('拔掉第二屏后钳回主屏内, 最大化状态保留', () {
      const WindowBounds bounds = WindowBounds(
        rect: Rect.fromLTWH(2100, 100, 1280, 720),
        maximized: true,
      );
      final WindowBounds? clamped =
          bounds.clampToVisibleAreas(<Rect>[primary], primaryArea: primary);
      // 右边缘贴主屏工作区右边缘, 整窗可见。
      expect(clamped?.rect, const Rect.fromLTWH(640, 100, 1280, 720));
      expect(clamped!.rect.left, greaterThanOrEqualTo(primary.left));
      expect(clamped.rect.top, greaterThanOrEqualTo(primary.top));
      expect(clamped.rect.right, lessThanOrEqualTo(primary.right));
      expect(clamped.rect.bottom, lessThanOrEqualTo(primary.bottom));
      expect(clamped.maximized, isTrue);
    });

    test('拔掉左侧副屏后负坐标钳回主屏左边缘', () {
      const WindowBounds bounds =
          WindowBounds(rect: Rect.fromLTWH(-1700, -500, 1280, 720));
      expect(
        bounds.clampToVisibleAreas(<Rect>[primary], primaryArea: primary)?.rect,
        const Rect.fromLTWH(0, 0, 1280, 720),
      );
    });

    test('半截在屏外拉回全可见; 跨两屏钳进交叠大的那块', () {
      const WindowBounds halfOff =
          WindowBounds(rect: Rect.fromLTWH(1600, 900, 1280, 720));
      expect(
        halfOff.clampToVisibleAreas(<Rect>[primary])?.rect,
        const Rect.fromLTWH(640, 320, 1280, 720),
      );
      // 大半在第二屏: 钳进第二屏而不是主屏。
      const WindowBounds straddle =
          WindowBounds(rect: Rect.fromLTWH(1700, 100, 1280, 720));
      expect(
        straddle.clampToVisibleAreas(<Rect>[primary, secondary],
            primaryArea: primary)?.rect,
        const Rect.fromLTWH(1920, 100, 1280, 720),
      );
    });

    test('无交叠时钳进主屏而非列表第一块; 窗口比可见区大则缩到放得下', () {
      const WindowBounds bounds =
          WindowBounds(rect: Rect.fromLTWH(-3000, 2000, 2560, 1440));
      expect(
        bounds.clampToVisibleAreas(<Rect>[secondary, primary],
            primaryArea: primary)?.rect,
        primary,
      );
    });

    test('拿不到显示器信息回退 null (默认居中), 不冒屏外险', () {
      const WindowBounds bounds =
          WindowBounds(rect: Rect.fromLTWH(2100, 100, 1280, 720));
      expect(bounds.clampToVisibleAreas(<Rect>[]), isNull);
      expect(
        bounds.clampToVisibleAreas(<Rect>[Rect.zero]),
        isNull,
      );
    });
  });
}
