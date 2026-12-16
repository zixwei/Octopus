import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/theme/app_theme.dart';

// 日间/夜间模式 (主人 2026-12-13 定): 日间米白主体, 主按钮紫罗兰,
// 次要按钮米白深一号底 + 深色字悬停边框变紫, logo 随模式切换。
void main() {
  test('日间主题米白主体 + 紫罗兰主按钮', () {
    final ThemeData light = AppTheme.light;
    expect(light.brightness, Brightness.light);
    // 背景只在根节点画一次, Scaffold 透明, 不与顶栏/侧栏硬切。
    expect(light.scaffoldBackgroundColor, Colors.transparent);
    expect(light.colorScheme.primary, AppColors.accent);
    expect(light.colorScheme.secondary, AppColors.accentCyan);
    final ButtonStyle? filled = light.filledButtonTheme.style;
    expect(filled?.backgroundColor?.resolve(<WidgetState>{}),
        AppColors.accent);
  });

  test('日间次要按钮米白深一号底, 悬停边框变紫', () {
    final ButtonStyle? outlined = AppTheme.light.outlinedButtonTheme.style;
    expect(outlined?.backgroundColor?.resolve(<WidgetState>{}),
        AppColors.secondaryButtonLight);
    expect(
        outlined?.side?.resolve(<WidgetState>{WidgetState.hovered})?.color,
        AppColors.accent);
    expect(outlined?.side?.resolve(<WidgetState>{})?.color,
        AppColors.lightBorder);
  });

  test('夜间主题保持深色', () {
    expect(AppTheme.dark.brightness, Brightness.dark);
    expect(AppTheme.dark.scaffoldBackgroundColor, Colors.transparent);
    expect(AppTheme.dark.appBarTheme.backgroundColor, Colors.transparent);
    expect(AppTheme.dark.navigationRailTheme.backgroundColor,
        Colors.transparent);
  });

  testWidgets('夜间毛玻璃卡片低透明渐变, 与背景融合不突兀',
      (WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.dark,
      home: const Scaffold(body: GlassPanel(child: Text('用量'))),
    ));
    final DecoratedBox box = tester.widget<DecoratedBox>(
      find.descendant(
        of: find.byType(GlassPanel),
        matching: find.byType(DecoratedBox),
      ),
    );
    final BoxDecoration deco = box.decoration as BoxDecoration;
    final LinearGradient gradient = deco.gradient! as LinearGradient;
    // 渐变只做色调 (alpha <= 0x1F), 全饱和只留按钮/进度等小面积。
    for (final Color c in gradient.colors) {
      expect(c.a, lessThanOrEqualTo(0x1F / 255));
    }
    expect((deco.border! as Border).top.color, AppColors.glassBorderDark);
  });

  testWidgets('logo 资产随亮度切换', (WidgetTester tester) async {
    String? darkAsset;
    String? lightAsset;
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.dark,
      home: Builder(builder: (BuildContext context) {
        darkAsset = AppColors.logoAsset(context);
        return const SizedBox.shrink();
      }),
    ));
    await tester.pumpWidget(MaterialApp(
      key: const ValueKey<String>('light'),
      theme: AppTheme.light,
      home: Builder(builder: (BuildContext context) {
        lightAsset = AppColors.logoAsset(context);
        return const SizedBox.shrink();
      }),
    ));
    expect(darkAsset, 'assets/octopus-mark.png');
    expect(lightAsset, 'assets/octopus-mark-day.png');
  });

  test('日间次字最坏叠加对比度达 WCAG AA 4.5', () {
    // 最坏口径: 日间渐变暗角 #F1E9DA + 四团光晕全峰值叠加
    // (main.dart _colorsLight) + 毛玻璃卡片紫端 0x0F8B5CFF。
    // 旧次字 #6B6580 在此口径约 3.25 (wuse 网格矩阵 3.89), 不达 AA。
    Color over(Color fg, Color bg) => Color.from(
          alpha: 1,
          red: fg.a * fg.r + (1 - fg.a) * bg.r,
          green: fg.a * fg.g + (1 - fg.a) * bg.g,
          blue: fg.a * fg.b + (1 - fg.a) * bg.b,
        );
    double luminance(Color c) {
      double channel(double v) =>
          v <= 0.03928 ? v / 12.92 : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
      return 0.2126 * channel(c.r) +
          0.7152 * channel(c.g) +
          0.0722 * channel(c.b);
    }

    double contrast(Color a, Color b) {
      final double la = luminance(a);
      final double lb = luminance(b);
      return (math.max(la, lb) + 0.05) / (math.min(la, lb) + 0.05);
    }

    Color bg = const Color(0xFFF1E9DA);
    for (final Color glow in const <Color>[
      Color(0x1F8B5CFF),
      Color(0x1438BDF8),
      Color(0x178B5CFF),
      Color(0x0F38BDF8),
    ]) {
      bg = over(glow, bg);
    }
    final Color card = over(const Color(0x0F8B5CFF), bg);
    expect(contrast(AppColors.textSecondaryLight, card),
        greaterThanOrEqualTo(4.5));
    expect(contrast(AppColors.textSecondaryLight, bg),
        greaterThanOrEqualTo(4.5));
  });
}
