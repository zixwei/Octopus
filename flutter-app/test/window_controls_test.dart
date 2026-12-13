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
    expect(find.byTooltip('最小化'), findsOneWidget);
    expect(find.byTooltip('最大化'), findsOneWidget);
    expect(find.byTooltip('关闭'), findsOneWidget);
    expect(find.byIcon(Icons.remove), findsOneWidget);
    expect(find.byIcon(Icons.crop_square), findsOneWidget);
    expect(find.byIcon(Icons.close), findsOneWidget);

    await tester.tap(find.byTooltip('最小化'));
    await tester.tap(find.byTooltip('最大化'));
    await tester.tap(find.byTooltip('关闭'));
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
      await gesture.moveTo(tester.getCenter(find.byTooltip(tooltip)));
      await tester.pump();
      final Container container = tester.widget<Container>(
        find
            .descendant(
              of: find.byTooltip(tooltip),
              matching: find.byType(Container),
            )
            .first,
      );
      return container.color;
    }

    expect(await hoverBackground('关闭'), const Color(0xFFE81123));
    expect(await hoverBackground('最小化'), const Color(0x33FFFFFF));
  });

  testWidgets('悬浮提示是深色底, 不弹白框', (WidgetTester tester) async {
    await tester.pumpWidget(_host());
    // 主题层锁定: tooltipTheme 底色必须是深色 surface, 不是 M3 默认
    // inverseSurface (深色主题下为浅色, 真机悬浮最大化按钮弹白框)。
    final TooltipThemeData tooltipTheme =
        Theme.of(tester.element(find.byType(WindowControls))).tooltipTheme;
    final BoxDecoration decoration =
        tooltipTheme.decoration! as BoxDecoration;
    expect(decoration.color, AppColors.darkSurface);
    expect(tooltipTheme.textStyle?.color, AppColors.textPrimaryDark);

    // 行为层: 鼠标悬浮最大化按钮, 提示文字出现且底色深色。
    final TestGesture gesture =
        await tester.createGesture(kind: PointerDeviceKind.mouse);
    await gesture.addPointer(location: Offset.zero);
    addTearDown(gesture.removePointer);
    await gesture.moveTo(tester.getCenter(find.byTooltip('最大化')));
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    expect(find.text('最大化'), findsOneWidget);
    final Container tip = tester.widget<Container>(
      find
          .ancestor(of: find.text('最大化'), matching: find.byType(Container))
          .first,
    );
    expect((tip.decoration! as BoxDecoration).color, AppColors.darkSurface);
  });

  testWidgets('按钮区尺寸固定, 标题栏可按 totalWidth 留位',
      (WidgetTester tester) async {
    await tester.pumpWidget(_host());
    final Size size = tester.getSize(find.byType(WindowControls));
    expect(size.width, WindowControls.totalWidth);
    expect(size.height, WindowControls.height);
  });
}
