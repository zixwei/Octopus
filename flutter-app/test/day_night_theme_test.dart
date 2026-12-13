import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/theme/app_theme.dart';

// 日间/夜间模式 (主人 2026-12-13 定): 日间米白主体, 主按钮紫罗兰,
// 次要按钮米白深一号底 + 深色字悬停边框变紫, logo 随模式切换。
void main() {
  test('日间主题米白主体 + 紫罗兰主按钮', () {
    final ThemeData light = AppTheme.light;
    expect(light.brightness, Brightness.light);
    expect(light.scaffoldBackgroundColor, const Color(0xFFF7F3EA));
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
    expect(AppTheme.dark.scaffoldBackgroundColor, AppColors.darkBackground);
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
}
