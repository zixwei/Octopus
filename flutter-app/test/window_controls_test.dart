import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/theme/app_theme.dart';
import 'package:octopus/widgets/window_controls.dart';

Widget _host({
  VoidCallback? onMinimize,
  VoidCallback? onToggleMaximize,
  VoidCallback? onClose,
}) {
  return MaterialApp(
    theme: AppTheme.dark,
    home: Scaffold(
      body: Align(
        alignment: Alignment.topRight,
        child: WindowControls(
          onMinimize: onMinimize,
          onToggleMaximize: onToggleMaximize,
          onClose: onClose,
        ),
      ),
    ),
  );
}

void main() {
  testWidgets('右上角三按钮齐全且可点', (WidgetTester tester) async {
    int minimized = 0;
    int toggled = 0;
    int closed = 0;
    await tester.pumpWidget(_host(
      onMinimize: () => minimized++,
      onToggleMaximize: () => toggled++,
      onClose: () => closed++,
    ));
    expect(find.bySemanticsLabel('最小化'), findsOneWidget);
    expect(find.bySemanticsLabel('最大化'), findsOneWidget);
    expect(find.bySemanticsLabel('关闭'), findsOneWidget);
    expect(find.byIcon(Icons.remove), findsOneWidget);
    expect(find.byIcon(Icons.crop_square), findsOneWidget);
    expect(find.byIcon(Icons.close), findsOneWidget);

    await tester.tap(find.bySemanticsLabel('最小化'));
    await tester.tap(find.bySemanticsLabel('最大化'));
    await tester.tap(find.bySemanticsLabel('关闭'));
    expect(minimized, 1);
    expect(toggled, 1);
    expect(closed, 1);
  });

  testWidgets('关闭按钮悬停变红, 其余悬停浅色高亮', (WidgetTester tester) async {
    await tester.pumpWidget(_host(onClose: () {}, onMinimize: () {}));

    final TestGesture gesture =
        await tester.createGesture(kind: PointerDeviceKind.mouse);
    await gesture.addPointer(location: Offset.zero);
    addTearDown(gesture.removePointer);

    Future<Color?> hoverBackground(String tooltip) async {
      await gesture.moveTo(tester.getCenter(find.bySemanticsLabel(tooltip)));
      await tester.pump();
      final Container container = tester.widget<Container>(
        find
            .descendant(
              of: find.bySemanticsLabel(tooltip),
              matching: find.byType(Container),
            )
            .first,
      );
      return container.color;
    }

    expect(await hoverBackground('关闭'), const Color(0xFFE81123));
    expect(await hoverBackground('最小化'), const Color(0x33FFFFFF));
  });

  testWidgets('悬浮不弹 Tooltip 遮挡块', (WidgetTester tester) async {
    await tester.pumpWidget(_host());
    // 窗口按钮不包 Tooltip: 真机悬浮时 Tooltip 在按钮下方绘制深色块
    // 遮挡 (2026-12-13 v0.1.30 截图)。无障碍标签走 Semantics。
    expect(
      find.descendant(
        of: find.byType(WindowControls),
        matching: find.byType(Tooltip),
      ),
      findsNothing,
    );
    final TestGesture gesture =
        await tester.createGesture(kind: PointerDeviceKind.mouse);
    await gesture.addPointer(location: Offset.zero);
    addTearDown(gesture.removePointer);
    await gesture.moveTo(tester.getCenter(find.bySemanticsLabel('关闭')));
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    expect(find.text('关闭'), findsNothing);
    expect(find.text('最大化'), findsNothing);
  });

  testWidgets('按钮区尺寸固定, 标题栏可按 totalWidth 留位',
      (WidgetTester tester) async {
    await tester.pumpWidget(_host());
    final Size size = tester.getSize(find.byType(WindowControls));
    expect(size.width, WindowControls.totalWidth);
    expect(size.height, WindowControls.height);
  });
}
