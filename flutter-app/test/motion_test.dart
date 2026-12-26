import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/widgets/motion.dart';

Widget _wrap(Widget child) => MaterialApp(home: Scaffold(body: child));

void main() {
  testWidgets('liquid metal surface renders and settles', (tester) async {
    await tester.pumpWidget(_wrap(const LiquidMetalSurface(
      child: Padding(padding: EdgeInsets.all(12), child: Text('全部项目')),
    )));
    expect(find.text('全部项目'), findsOneWidget);
    await tester.pumpAndSettle();
  });

  testWidgets('breathing dot and stagger settle', (tester) async {
    await tester.pumpWidget(_wrap(const Column(children: <Widget>[
      BreathingDot(color: Colors.green),
      StaggerIn(index: 2, child: Text('成员')),
    ])));
    expect(find.text('成员'), findsOneWidget);
    await tester.pumpAndSettle();
  });

  testWidgets('page enter replays on active flip', (tester) async {
    await tester.pumpWidget(_wrap(const PageEnter(active: false, child: Text('页'))));
    await tester.pumpWidget(_wrap(const PageEnter(active: true, child: Text('页'))));
    await tester.pumpAndSettle();
    expect(find.text('页'), findsOneWidget);
  });

  testWidgets('text effect truncates long name in narrow width (B2)',
      (tester) async {
    await tester.pumpWidget(_wrap(const SizedBox(
      width: 80,
      child: TextEffect('a-very-long-agent-name-that-overflows'),
    )));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.text('…'), findsOneWidget);
  });

  testWidgets('six-library replicas render and settle', (tester) async {
    await tester.pumpWidget(_wrap(const Column(children: <Widget>[
      Magnet(child: LiquidMetalSurface(child: ShinyText('新建项目'))),
      MovingBorder(child: Text('主卡')),
      BorderBeam(child: Text('搜索')),
      TextEffect('muse'),
      DockItem(index: 1, child: Text('Octopus')),
      SlidingNumber(138),
    ])));
    expect(find.text('新建项目'), findsOneWidget);
    expect(find.text('138'), findsNothing); // 逐位渲染
    await tester.pumpAndSettle();
  });
}
