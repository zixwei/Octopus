import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/main.dart';

void main() {
  testWidgets('A5: 无 logo 头像露中性占位, 不露首字母', (tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: Scaffold(
        body: VendorAvatar(vendor: 'unknown-vendor', name: 'zuse', size: 40),
      ),
    ));
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('ZU'), findsNothing);
    expect(find.text('Z'), findsNothing);
  });

  testWidgets('A1: push 的连接远程服务器页有返回/取消, Esc 退出',
      (tester) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Builder(
            builder: (BuildContext context) => Scaffold(
              body: TextButton(
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute<void>(
                      builder: (_) => const SettingsPage()),
                ),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.arrow_back), findsOneWidget);
    expect(find.text('取消'), findsOneWidget);
    expect(find.text('连接远程服务器'), findsWidgets);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(find.text('open'), findsOneWidget);
    expect(find.byIcon(Icons.arrow_back), findsNothing);
  });
}
