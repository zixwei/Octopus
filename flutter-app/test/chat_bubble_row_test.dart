import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/widgets/chat_bubble_row.dart';

/// 聊天气泡头像 (主人 2026-12-19): 自己右侧 Google 头像 (无登录回退
/// 占位), 队员左侧官方 logo, 未知产品回退首字母绝不挂错 logo。
void main() {
  Widget wrap(Widget child) => MaterialApp(
        home: Scaffold(body: Align(alignment: Alignment.topLeft, child: child)),
      );

  testWidgets('own bubble: avatar on the right of the bubble',
      (WidgetTester tester) async {
    await tester.pumpWidget(wrap(const SizedBox(
      width: 400,
      child: ChatBubbleRow(isOwn: true, child: Text('mine')),
    )));
    await tester.pump();
    final Finder avatar = find.byKey(const Key('own-chat-avatar'));
    expect(avatar, findsOneWidget);
    expect(find.byKey(const Key('teammate-chat-avatar')), findsNothing);
    expect(tester.getCenter(avatar).dx,
        greaterThan(tester.getCenter(find.text('mine')).dx));
    // 未登录: 人形占位, 不崩不阻塞。
    expect(find.byIcon(Icons.person_outline), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('teammate bubble: official logo avatar on the left',
      (WidgetTester tester) async {
    await tester.pumpWidget(wrap(const SizedBox(
      width: 400,
      child: ChatBubbleRow(
        isOwn: false,
        teammateVendor: 'muse',
        teammateName: 'muse',
        child: Text('reply'),
      ),
    )));
    await tester.pump();
    final Finder avatar = find.byKey(const Key('teammate-chat-avatar'));
    expect(avatar, findsOneWidget);
    expect(find.byKey(const Key('own-chat-avatar')), findsNothing);
    expect(tester.getCenter(avatar).dx,
        lessThan(tester.getCenter(find.text('reply')).dx));
    final VendorAvatar v = tester.widget<VendorAvatar>(avatar);
    expect(v.vendor, 'muse');
    expect(VENDOR_LOGOS[vendorKey(v.vendor)], 'assets/vendor/logo-muse.png');
    expect(tester.takeException(), isNull);
  });

  testWidgets('teammate vendor mapping: cue/manus/grok-bot official logos',
      (WidgetTester tester) async {
    for (final MapEntry<String, String> e in <String, String>{
      'cue': 'assets/vendor/logo-cue.png',
      'manus': 'assets/vendor/logo-manus.png',
      'grok-bot': 'assets/vendor/logo-grok-bot.png',
      'guse': 'assets/vendor/logo-muse.png',
    }.entries) {
      expect(VENDOR_LOGOS[vendorKey(e.key)], e.value, reason: e.key);
    }
    await tester.pumpWidget(wrap(const SizedBox(
      width: 400,
      child: ChatBubbleRow(
        isOwn: false,
        teammateVendor: 'cue',
        teammateName: 'Cue',
        child: Text('hi'),
      ),
    )));
    await tester.pump();
    expect(find.byKey(const Key('teammate-chat-avatar')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('unknown teammate: initials fallback, never a wrong logo',
      (WidgetTester tester) async {
    await tester.pumpWidget(wrap(const SizedBox(
      width: 400,
      child: ChatBubbleRow(
        isOwn: false,
        teammateVendor: 'no-such-product',
        teammateName: 'zuse',
        child: Text('reply'),
      ),
    )));
    await tester.pump();
    expect(find.byKey(const Key('teammate-chat-avatar')), findsOneWidget);
    expect(find.text('ZU'), findsOneWidget);
    expect(find.byType(Image), findsNothing);
    expect(tester.takeException(), isNull);
  });
}
