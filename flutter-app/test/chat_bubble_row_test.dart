import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/widgets/account_avatar.dart';
import 'package:octopus/widgets/chat_bubble_row.dart';

/// 聊天气泡头像 (主人 2026-12-19): 自己右侧 Google 头像 (无登录回退
/// 占位), 队员左侧官方 logo, 未知产品回退中性占位绝不挂错 logo。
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

  // 主人 2026-12-20 截图: 自己头像在中间不靠右。根因 Row 撑满
  // ConstrainedBox maxWidth, 头像贴气泡右侧留空。几何钉死: 短/长/
  // 窄三形头像右缘都贴容器右缘, 气泡右缘+间距=头像左缘。
  testWidgets('own avatar pinned to far right (short/long/narrow)',
      (WidgetTester tester) async {
    Future<void> pump(double pane, String text) async {
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: pane,
            child: Align(
              alignment: Alignment.centerRight,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 560),
                child: ChatBubbleRow(
                  isOwn: true,
                  child: Container(
                    key: const Key('own-bubble'),
                    padding: const EdgeInsets.all(12),
                    child: Text(text),
                  ),
                ),
              ),
            ),
          ),
        ),
      ));
      await tester.pump();
      final Finder avatar = find.byKey(const Key('own-chat-avatar'));
      final Finder bubble = find.byKey(const Key('own-bubble'));
      expect(tester.getTopRight(avatar).dx, pane,
          reason: 'pane=$pane avatar must hug far right');
      expect(tester.getTopRight(bubble).dx + 8,
          tester.getTopLeft(avatar).dx,
          reason: 'pane=$pane bubble adjacent to avatar');
      expect(tester.takeException(), isNull);
    }

    await pump(800, '通讯测试,收到请回复');
    await pump(800, 'long message ' * 40);
    await pump(320, 'hi');
    await pump(320, 'long message ' * 40);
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

  testWidgets('unknown teammate: neutral placeholder, never a wrong logo',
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
    // A5: 无 logo 露中性占位, 不拿首字母当 logo。
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('ZU'), findsNothing);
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
    tester.view.devicePixelRatio = 2;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(wrap(OwnChatAvatar(controller: c)));
    await tester.pump();
    expect(find.byType(Image), findsOneWidget);
    expect(find.byIcon(Icons.person_outline), findsNothing);
    // cacheWidth/cacheHeight 是构造参数, 落在 ResizeImage provider 上,
    // Image widget 本身无此 getter。radius=16, DPR=2 => cachePx=64。
    final Image img = tester.widget<Image>(find.byType(Image));
    expect(img.image, isA<ResizeImage>());
    final ResizeImage resized = img.image as ResizeImage;
    expect(resized.width, 64);
    expect(resized.height, 64);
    expect(tester.takeException(), isNull);
  });

  testWidgets('bad bytes: errorBuilder truly fires (letter / url takeover)',
      (WidgetTester tester) async {
    // 字母 fallback 恒在 Stack 底层, find.text('Z') 恒真不算证据;
    // 真证据是 codec 出错后 errorBuilder 的产物出现。codec 是真
    // 异步, 用 runAsync 刷到产物出现为止 (上限约 2 秒)。
    final Finder shrinkInOval = find.descendant(
      of: find.byType(ClipOval),
      matching: find.byWidgetPredicate(
          (Widget w) => w is SizedBox && w.width == 0 && w.height == 0),
    );
    Future<void> flushUntil(bool Function() done) async {
      for (int i = 0; i < 40 && !done(); i++) {
        await tester.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 50)));
        await tester.pump();
      }
    }

    // 无 URL: errorBuilder 给 SizedBox.shrink, 字母露出来, 无异常
    // 上抛。shrink 只可能来自 errorBuilder (结构里别处没有), 它
    // 出现即真证据; codec 出错快慢不定 (CI 首帧即出错), 不断言
    // 出错前的中间态。
    await tester.pumpWidget(wrap(AccountAvatar(
      initial: 'Z',
      imageBytes: Uint8List.fromList(<int>[1, 2, 3]),
    )));
    await tester.pump();
    await flushUntil(() => shrinkInOval.evaluate().isNotEmpty);
    expect(shrinkInOval, findsOneWidget);
    expect(find.text('Z'), findsOneWidget);
    expect(tester.takeException(), isNull);

    // 有 URL: errorBuilder 的 network Image 接管后 Image 数变 2
    // 且含 NetworkImage (接管前只有 memory 一张; 出错快慢不定,
    // 只断言接管后的终态)。
    await tester.pumpWidget(wrap(AccountAvatar(
      initial: 'Z',
      imageBytes: Uint8List.fromList(<int>[1, 2, 3]),
      imageUrl: 'https://example.com/a.png',
    )));
    await tester.pump();
    await flushUntil(() => find.byType(Image).evaluate().length == 2);
    expect(find.byType(Image), findsNWidgets(2));
    final List<Image> images =
        tester.widgetList<Image>(find.byType(Image)).toList();
    expect(
      images.any((Image i) =>
          i.image is ResizeImage &&
          (i.image as ResizeImage).imageProvider is NetworkImage),
      isTrue,
    );
    // 网络图在测试环境取不到, 其 errorBuilder 同样兜底, 不上抛。
    await flushUntil(() => shrinkInOval.evaluate().isNotEmpty);
    expect(shrinkInOval, findsOneWidget);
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

    // A5: 无 logo 一律中性占位, 不显首字母/CJK/?。
    await pump(null, 'muse');
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('MU'), findsNothing);
    await pump('', 'xuse');
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('XU'), findsNothing);
    await pump('wuse (Muse)', 'wuse');
    expect(find.byType(Image), findsOneWidget);
    expect(find.byIcon(Icons.smart_toy_outlined), findsNothing);
    await pump('no-such', '小明');
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('小'), findsNothing);
    await pump(null, '');
    expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
    expect(find.text('?'), findsNothing);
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

  // ---- attempt3 残差矩阵 (wuse B-TEST 残差缺口) ----
  test('cache A->B->A switch-back and same-hash image change', () {
    LoginIdentity.debugClearAvatarBytesCache();
    final String b64B = base64Encode(<int>[9, 8, 7]);
    final LoginIdentity a = ident('a' * 64, png1x1);
    final LoginIdentity b = ident('b' * 64, b64B);
    final Uint8List? aFirst = a.avatarBytes;
    expect(aFirst, base64Decode(png1x1));
    expect(b.avatarBytes, <int>[9, 8, 7]);
    // A->B->A 切回: 内容仍是 A 的图, 不串 B (单条缓存已淘汰,
    // 允许重新解码出新实例, 只断言内容正确)。
    expect(a.avatarBytes, base64Decode(png1x1));
    expect(a.avatarBytes, isNot(<int>[9, 8, 7]));
    // 同 hash 换图: 内容键失效, 给新图不给旧图。
    final LoginIdentity aNew = ident('a' * 64, b64B);
    expect(aNew.avatarBytes, <int>[9, 8, 7]);
    expect(identical(aFirst, aNew.avatarBytes), isFalse);
    // 再换回旧图同样正确。
    expect(a.avatarBytes, base64Decode(png1x1));
    LoginIdentity.debugClearAvatarBytesCache();
  });

  test('base64 exactly 512KB legal, 512KB+1 rejected', () {
    // 524288 字节编码长 699052 (带一个 =); 524289 字节编码长同为
    // 699052 (无填充), 靠解码后字节数拦。两边都断言。
    final String exact = base64Encode(Uint8List(kMaxAvatarBytes));
    expect(exact.length, 699052);
    expect(validAvatarBase64(exact), exact);
    expect(ident('a' * 64, exact).avatarBytes?.length, kMaxAvatarBytes);
    final String over = base64Encode(Uint8List(kMaxAvatarBytes + 1));
    expect(over.length, 699052);
    expect(validAvatarBase64(over), '');
    LoginIdentity.debugClearAvatarBytesCache();
    expect(ident('a' * 64, over).avatarBytes, isNull);
    // 编码长超上限 (699056) 在解码前就拦, getter 同样拦。
    final String tooLong = 'A' * 699056;
    expect(validAvatarBase64(tooLong), '');
    expect(ident('a' * 64, tooLong).avatarBytes, isNull);
    LoginIdentity.debugClearAvatarBytesCache();
  });

  testWidgets('DPR extremes clamp cachePx to [1, 512]',
      (WidgetTester tester) async {
    addTearDown(tester.view.reset);
    Future<int> cachePxAt(double dpr) async {
      tester.view.devicePixelRatio = dpr;
      await tester.pumpWidget(wrap(AccountAvatar(
        initial: 'Z',
        imageBytes: base64Decode(png1x1),
      )));
      await tester.pump();
      final Image img = tester.widget<Image>(find.byType(Image));
      return (img.image as ResizeImage).width!;
    }

    // radius=18: 极小 DPR (36*0.01=0.36 -> 0) clamp 到 1;
    // 极大 DPR (36*100=3600) clamp 到 512; 常规 DPR=2 给 72。
    expect(await cachePxAt(0.01), 1);
    expect(await cachePxAt(100), 512);
    expect(await cachePxAt(2), 72);
    expect(tester.takeException(), isNull);
  });

  test('task_detail wiring: senderAgentId feeds teammateVendor', () {
    // 接线级断言 (源码) + 上面的 ChatBubbleRow 级队员变体 widget
    // 测试合起来覆盖: task_detail 把 message.senderAgentId 同时
    // 传给 teammateVendor 与 teammateName, 不传固定值/空值。
    final String src =
        File('lib/pages/task_detail_page.dart').readAsStringSync();
    expect(src, contains('teammateVendor: message.senderAgentId'));
    expect(src, contains('teammateName: message.senderAgentId'));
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
}
