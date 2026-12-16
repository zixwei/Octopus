import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/theme/app_theme.dart';
import 'package:octopus/widgets/app_top_bar.dart';
import 'package:octopus/widgets/window_controls.dart';
import 'package:window_manager/window_manager.dart';

/// 按生产结构搭宿主: 顶栏在内容流里, 窗口按钮以覆盖层固定右上角
/// (MaterialApp.builder 的做法), 验证三者同线常显。
Widget _host({String? sseLabel, String? orgName}) {
  return MaterialApp(
    theme: AppTheme.dark,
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
}
