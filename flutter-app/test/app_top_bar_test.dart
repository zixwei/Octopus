import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/main.dart' show prefString;
import 'package:octopus/theme/app_theme.dart';
import 'package:octopus/widgets/app_top_bar.dart';
import 'package:octopus/widgets/window_controls.dart';
import 'package:window_manager/window_manager.dart';

/// 按生产结构搭宿主: 顶栏在内容流里, 窗口按钮以覆盖层固定右上角
/// (MaterialApp.builder 的做法), 验证三者同线常显。
Widget _host({String? sseLabel, String? orgName, ThemeData? theme}) {
  return MaterialApp(
    theme: theme ?? AppTheme.dark,
    home: Scaffold(
      body: Stack(
        children: <Widget>[
          Column(
            children: <Widget>[
              AppTopBar(
                pageTitle: '任务',
                orgName: orgName,
                sseLabel: sseLabel,
                sseColor: AppColors.accent,
              ),
              const Expanded(child: SizedBox.shrink()),
            ],
          ),
          const Positioned(
            top: 0,
            right: 0,
            width: WindowControls.totalWidth,
            height: WindowControls.height,
            child: WindowControls(),
          ),
        ],
      ),
    ),
  );
}

void main() {
  testWidgets('顶栏: 左 logo+Octopus+页标题, 右 SSE+窗口按钮同线常显',
      (WidgetTester tester) async {
    await tester.pumpWidget(_host(sseLabel: '已连接'));

    expect(find.byKey(const Key('app-top-bar')), findsOneWidget);
    expect(find.byType(Image), findsOneWidget);
    expect(find.text('Octopus'), findsOneWidget);
    expect(find.text('任务'), findsOneWidget);
    expect(find.byKey(const Key('sse-status-pill')), findsOneWidget);
    expect(find.text('SSE 已连接'), findsOneWidget);
    expect(find.bySemanticsLabel('最小化'), findsOneWidget);
    expect(find.bySemanticsLabel('关闭'), findsOneWidget);

    // 顶栏高与窗口按钮同高; 品牌、胶囊、按钮中心在同一水平线。
    expect(
      tester.getSize(find.byKey(const Key('app-top-bar'))).height,
      WindowControls.height,
    );
    final double brandY = tester.getCenter(find.text('Octopus')).dy;
    final double pillY =
        tester.getCenter(find.byKey(const Key('sse-status-pill'))).dy;
    final double closeY = tester.getCenter(find.bySemanticsLabel('关闭')).dy;
    expect(pillY, closeTo(brandY, 1));
    expect(closeY, closeTo(brandY, 1));

    // 顺序: 品牌在左, SSE 在窗口按钮左侧且不重叠。
    expect(
      tester.getRect(find.text('Octopus')).right,
      lessThan(tester.getRect(find.byKey(const Key('sse-status-pill'))).left),
    );
    expect(
      tester.getRect(find.byKey(const Key('sse-status-pill'))).right,
      lessThan(tester.getRect(find.byType(WindowControls)).left),
    );
  });

  testWidgets('顶栏保留拖动区, 无 SSE 时不伪造状态胶囊',
      (WidgetTester tester) async {
    await tester.pumpWidget(_host());
    expect(find.byType(DragToMoveArea), findsOneWidget);
    expect(find.byKey(const Key('sse-status-pill')), findsNothing);
    expect(find.text('Octopus'), findsOneWidget);
    expect(find.bySemanticsLabel('关闭'), findsOneWidget);
  });

  testWidgets('顶栏显示组织名, 空名不占位', (WidgetTester tester) async {
    await tester.pumpWidget(_host(orgName: 'Fleet'));
    expect(find.byKey(const Key('org-name')), findsOneWidget);
    expect(find.text('Fleet'), findsOneWidget);
    // 顺序: Octopus -> 组织名 -> 页标题。
    expect(tester.getRect(find.text('Octopus')).right,
        lessThan(tester.getRect(find.text('Fleet')).left));
    expect(tester.getRect(find.text('Fleet')).right,
        lessThan(tester.getRect(find.text('任务')).left));

    await tester.pumpWidget(_host(orgName: '  '));
    expect(find.byKey(const Key('org-name')), findsNothing);
    expect(find.text('Octopus'), findsOneWidget);
  });

  testWidgets('PageHeader: 标题/副标题/操作统一排布',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.dark,
        home: Scaffold(
          body: Padding(
            padding: PageHeader.pagePadding,
            child: PageHeader(
              title: '连接器',
              subtitle: '副标题',
              actions: <Widget>[
                FilledButton(onPressed: () {}, child: const Text('新建')),
              ],
            ),
          ),
        ),
      ),
    );
    expect(find.text('连接器'), findsOneWidget);
    expect(find.text('副标题'), findsOneWidget);
    expect(find.text('新建'), findsOneWidget);
    expect(
      tester.getRect(find.text('连接器')).left,
      AppSpacing.lg,
    );
  });

  test('prefString: 非字符串 displayName 不崩, 回退空串', () {
    expect(prefString(<String, dynamic>{'displayName': 'Fleet'}, 'displayName'),
        'Fleet');
    for (final dynamic bad in <dynamic>[
      42,
      3.14,
      true,
      <String>['Fleet'],
      <String, dynamic>{'name': 'Fleet'},
      null,
    ]) {
      expect(
          prefString(<String, dynamic>{'displayName': bad}, 'displayName'),
          '');
    }
    expect(prefString(<String, dynamic>{}, 'displayName'), '');
  });

  testWidgets('顶栏组织名用文本安全紫, 双主题对比度达 AA 4.5',
      (WidgetTester tester) async {
    double ratio(Color fg, Color bg) {
      final double l1 = fg.computeLuminance();
      final double l2 = bg.computeLuminance();
      final double hi = l1 > l2 ? l1 : l2;
      final double lo = l1 > l2 ? l2 : l1;
      return (hi + 0.05) / (lo + 0.05);
    }

    // 平底口径 + 顶栏带最坏叠加口径 (wuse 矩阵推得的最坏背景亮度:
    // 暗约 0.0182 / 亮约 0.7667, 用等亮度灰近似复算)。
    Color grayOfLuminance(double target) {
      // 二分找灰阶使 computeLuminance 接近 target。
      int lo = 0, hi = 255;
      while (lo < hi) {
        final int mid = (lo + hi) ~/ 2;
        final Color c = Color.fromARGB(255, mid, mid, mid);
        if (c.computeLuminance() < target) {
          lo = mid + 1;
        } else {
          hi = mid;
        }
      }
      return Color.fromARGB(255, lo, lo, lo);
    }

    expect(ratio(AppColors.accentTextDark, AppColors.darkBackground),
        greaterThanOrEqualTo(4.5));
    expect(ratio(AppColors.accentTextLight, AppColors.lightBackground),
        greaterThanOrEqualTo(4.5));
    expect(ratio(AppColors.accentTextDark, grayOfLuminance(0.0182)),
        greaterThanOrEqualTo(4.5));
    expect(ratio(AppColors.accentTextLight, grayOfLuminance(0.7667)),
        greaterThanOrEqualTo(4.5));

    await tester.pumpWidget(_host(orgName: 'Fleet'));
    final Text org = tester.widget<Text>(find.byKey(const Key('org-name')));
    expect(org.style?.color, AppColors.accentTextDark);
  });

  // 独立 testWidgets 首帧即亮主题: 同 test 内二次 pumpWidget 换主题会走
  // AnimatedTheme 200ms 过渡, 未推进动画时 brightness 仍为暗, 断言会
  // 读到暗色 accentTextDark (94ede6c CI 红因, 350 过 1 败)。
  testWidgets('顶栏组织名亮主题用深紫 accentTextLight',
      (WidgetTester tester) async {
    await tester.pumpWidget(_host(orgName: 'Fleet', theme: AppTheme.light));
    final Text org = tester.widget<Text>(find.byKey(const Key('org-name')));
    expect(org.style?.color, AppColors.accentTextLight);
  });

  testWidgets('顶栏长组织名省略不挤压 SSE 胶囊', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(800, 600);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
        _host(orgName: 'Fleet' * 40, sseLabel: '已连接'));
    expect(find.byKey(const Key('org-name')), findsOneWidget);
    expect(find.byKey(const Key('sse-status-pill')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('PageHeader push 页有返回键且能回, 根页没有',
      (WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: AppTheme.dark,
      home: Builder(
        builder: (BuildContext context) => Scaffold(
          body: Column(children: <Widget>[
            const PageHeader(title: '工作台'),
            TextButton(
              key: const Key('open-skillpedia'),
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => const Scaffold(
                    body: PageHeader(title: 'Skillpedia'),
                  ),
                ),
              ),
              child: const Text('open'),
            ),
          ]),
        ),
      ),
    ));
    expect(find.byKey(const Key('page-header-back')), findsNothing);
    await tester.tap(find.byKey(const Key('open-skillpedia')));
    await tester.pumpAndSettle();
    expect(find.text('Skillpedia'), findsOneWidget);
    expect(find.byKey(const Key('page-header-back')), findsOneWidget);
    await tester.tap(find.byKey(const Key('page-header-back')));
    await tester.pumpAndSettle();
    expect(find.text('工作台'), findsOneWidget);
  });
}
