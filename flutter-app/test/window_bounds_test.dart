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
      WindowBounds.decode(
          '{"left":99999,"top":0,"width":1280,"height":720}'),
      isNull,
    );
    final WindowBounds? small = WindowBounds.decode(
        '{"left":0,"top":0,"width":300,"height":200,"maximized":false}');
    expect(small?.rect.size, kMinimumWindowSize);
    expect(small?.maximized, isFalse);
  });
}
