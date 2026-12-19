import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/widgets/account_avatar.dart';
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

  // ---- attempt2 变体矩阵 (wuse B-TEST) ----
  const String png1x1 =
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=';
  LoginIdentity ident(String hash, String b64) => LoginIdentity(
        vendor: kLoginVendorGoogle,
        accountRefHash: hash,
        avatarInitial: 'Z',
        avatarBytesBase64: b64,
        signedInAt: DateTime.utc(2026, 12, 19),
      );

  test('B2 cache: same account+base64 decodes once, shared instance', () {
    LoginIdentity.debugClearAvatarBytesCache();
    final LoginIdentity a = ident('a' * 64, png1x1);
    final Uint8List? first = a.avatarBytes;
    expect(first, isNotNull);
    expect(identical(first, a.avatarBytes), isTrue);
    // 同账号同内容 (新字符串实例) 仍命中同一实例。
    final LoginIdentity a2 =
        ident('a' * 64, String.fromCharCodes(png1x1.codeUnits));
    expect(identical(first, a2.avatarBytes), isTrue);
    // 切账号不串图: 内容不同实例不同。
    final String other = base64Encode(<int>[1, 2, 3, 4]);
    final LoginIdentity b = ident('b' * 64, other);
    expect(b.avatarBytes, <int>[1, 2, 3, 4]);
    expect(identical(first, b.avatarBytes), isFalse);
    LoginIdentity.debugClearAvatarBytesCache();
  });

  test('base64/url boundaries', () {
    expect(validAvatarBase64(''), '');
    expect(validAvatarBase64(null), '');
    expect(validAvatarBase64('!!!not-base64!!!'), '');
    expect(validAvatarBase64(png1x1), png1x1);
    // 超 512KB 编码长度先拦, 不解码。
    expect(validAvatarBase64('A' * (((kMaxAvatarBytes + 2) ~/ 3) * 4 + 4)),
        '');
    expect(ident('a' * 64, '!!!').avatarBytes, isNull);
    expect(validAvatarUrl(''), isNull);
    expect(validAvatarUrl(null), isNull);
    expect(validAvatarUrl('http://example.com/a.png'), isNull);
    expect(validAvatarUrl('https://user:pw@example.com/a.png'), isNull);
    expect(validAvatarUrl('not a url'), isNull);
    expect(validAvatarUrl('https://example.com/a.png'),
        'https://example.com/a.png');
  });

  testWidgets('own signed-in: real avatar image renders, not letter only',
      (WidgetTester tester) async {
    LoginIdentity.debugClearAvatarBytesCache();
    final MemoryLoginStorage storage = MemoryLoginStorage();
    storage.values[LoginController.keyIdentity] =
        jsonEncode(ident('a' * 64, png1x1).toJson());
    final LoginController c = LoginController(
      flow: _FakeFlow(),
      storage: storage,
      avatarFetcher: (_) async => null,
    );
    await c.restore();
    expect(c.identity, isNotNull);
    await tester.pumpWidget(wrap(OwnChatAvatar(controller: c)));
    await tester.pump();
    expect(find.byType(Image), findsOneWidget);
    expect(find.byIcon(Icons.person_outline), findsNothing);
    final Image img = tester.widget<Image>(find.byType(Image));
    expect(img.cacheWidth, isNotNull);
    expect(img.cacheHeight, isNotNull);
    expect(tester.takeException(), isNull);
  });

  testWidgets('bad bytes fall back to letter; bad bytes+url keeps image path',
      (WidgetTester tester) async {
    await tester.pumpWidget(wrap(AccountAvatar(
      initial: 'Z',
      imageBytes: Uint8List.fromList(<int>[1, 2, 3]),
    )));
    await tester.pump();
    expect(find.text('Z'), findsOneWidget);
    await tester.pumpWidget(wrap(AccountAvatar(
      initial: 'Z',
      imageBytes: Uint8List.fromList(<int>[1, 2, 3]),
      imageUrl: 'https://example.com/a.png',
    )));
    await tester.pump();
    expect(find.byType(Image), findsWidgets);
    expect(tester.takeException(), isNull);
  });

  testWidgets('teammate null/empty/alias/CJK/empty-name variants',
      (WidgetTester tester) async {
    Future<void> pump(String? vendor, String name) async {
      await tester.pumpWidget(wrap(SizedBox(
        width: 400,
        child: ChatBubbleRow(
            isOwn: false,
            teammateVendor: vendor,
            teammateName: name,
            child: const Text('hi')),
      )));
      await tester.pump();
      expect(tester.takeException(), isNull);
    }

    await pump(null, 'muse');
    expect(find.text('MU'), findsOneWidget);
    await pump('', 'xuse');
    expect(find.text('XU'), findsOneWidget);
    await pump('wuse (Muse)', 'wuse');
    expect(find.byType(Image), findsOneWidget);
    await pump('no-such', '小明');
    expect(find.text('小'), findsOneWidget);
    await pump(null, '');
    expect(find.text('?'), findsOneWidget);
  });

  testWidgets('layout: narrow width + large text scale + long name',
      (WidgetTester tester) async {
    await tester.pumpWidget(MaterialApp(
      home: MediaQuery(
        data: const MediaQueryData(textScaler: TextScaler.linear(2)),
        child: Scaffold(
          body: SizedBox(
            width: 200,
            child: ChatBubbleRow(
              isOwn: false,
              teammateVendor: null,
              teammateName: 'a-very-long-teammate-name-here',
              child: const Text('a long message that wraps many times over'),
            ),
          ),
        ),
      ),
    ));
    await tester.pump();
    expect(find.byKey(const Key('teammate-chat-avatar')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}

class _FakeFlow implements GoogleSignInFlow {
  @override
  Future<bool> isConfigured() async => true;
  @override
  Future<GoogleAccount> signIn() =>
      Future<GoogleAccount>.error(StateError('unused'));
  @override
  void cancel() {}
