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
}
