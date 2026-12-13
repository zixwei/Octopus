import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/core/microsoft_oauth.dart';
import 'package:octopus/pages/login_page.dart';

class _GoogleFlow implements GoogleSignInFlow {
  @override
  Future<bool> isConfigured() async => true;

  @override
  Future<GoogleAccount> signIn() =>
      throw const GoogleSignInException(GoogleSignInError.cancelled, '已取消');

  @override
  void cancel() {}
}

class _MicrosoftFlow implements MicrosoftSignInFlow {
  _MicrosoftFlow(this.configured);

  final bool configured;
  bool cancelled = false;

  @override
  Future<bool> isConfigured() async => configured;

  @override
  Future<MicrosoftAccount> signInAccount() async => const MicrosoftAccount(
    id: 'ms-oid-123',
    email: 'zixwei@outlook.com',
    displayName: 'Zixing Wei',
  );

  @override
  void cancel() => cancelled = true;
}

String _idToken(Map<String, Object?> claims) {
  String part(Object? v) =>
      base64Url.encode(utf8.encode(jsonEncode(v))).replaceAll('=', '');
  return '${part(<String, String>{'alg': 'none'})}.${part(claims)}.sig';
}

void main() {
  test('microsoftAccountFromIdToken reads oid/name/email', () {
    final MicrosoftAccount? account = microsoftAccountFromIdToken(
      _idToken(<String, Object?>{
        'oid': 'oid-1',
        'name': 'Zixing Wei',
        'preferred_username': 'zixwei@outlook.com',
      }),
    );
    expect(account?.id, 'oid-1');
    expect(account?.displayName, 'Zixing Wei');
    expect(account?.email, 'zixwei@outlook.com');
    expect(microsoftAccountFromIdToken('junk'), isNull);
  });

  test(
    'microsoft sign-in persists identity; restore keeps signed in',
    () async {
      final MemoryLoginStorage storage = MemoryLoginStorage();
      final LoginController c = LoginController(
        flow: _GoogleFlow(),
        microsoftFlow: _MicrosoftFlow(true),
        storage: storage,
      );
      await c.restore();
      expect(c.microsoftConfigured, isTrue);
      await c.signInWithMicrosoft();
      expect(c.phase, LoginPhase.signedIn);
      expect(c.identity?.vendor, kLoginVendorMicrosoft);
      expect(c.identity?.displayName, 'Zixing Wei');
      expect(c.identity?.maskedEmail, 'z***@outlook.com');
      expect(c.identity?.accountRefHash, accountRefHashOf('ms-oid-123'));

      final LoginController restored = LoginController(
        flow: _GoogleFlow(),
        microsoftFlow: _MicrosoftFlow(true),
        storage: storage,
      );
      await restored.restore();
      expect(restored.phase, LoginPhase.signedIn);
      expect(restored.identity?.vendor, kLoginVendorMicrosoft);

      await restored.signOut();
      expect(restored.phase, LoginPhase.needsChoice);
      expect(restored.identity, isNull);
    },
  );

  test('unconfigured microsoft login says so and stays on choice', () async {
    final LoginController c = LoginController(
      flow: _GoogleFlow(),
      microsoftFlow: _MicrosoftFlow(false),
      storage: MemoryLoginStorage(),
    );
    await c.restore();
    expect(c.microsoftConfigured, isFalse);
    await c.signInWithMicrosoft();
    expect(c.phase, LoginPhase.needsChoice);
    expect(c.message, contains('尚未配置'));
  });

  test('cancelling microsoft sign-in says Microsoft, not Google', () async {
    late final MicrosoftSignIn signIn;
    signIn = MicrosoftSignIn(
      loadConfig: () async =>
          const MicrosoftOAuthConfig(clientId: 'test-client-id'),
      launchBrowser: (Uri url) async {
        // 浏览器已拉起、loopback 在等回调时用户点取消 (等回调 future
        // 被 await 上再取消, 与真机点取消按钮的时序一致)。
        Future<void>.delayed(
            const Duration(milliseconds: 50), signIn.cancel);
      },
    );
    await expectLater(
      signIn.signInAccount(),
      throwsA(isA<MicrosoftSignInException>().having(
          (MicrosoftSignInException e) => e.message,
          'message',
          '已取消 Microsoft 登录')),
    );
  });

  testWidgets('login page shows microsoft button; disabled when unconfigured', (
    WidgetTester tester,
  ) async {
    final LoginController c = LoginController(
      flow: _GoogleFlow(),
      microsoftFlow: _MicrosoftFlow(false),
      storage: MemoryLoginStorage(),
    );
    await c.restore();
    await tester.pumpWidget(MaterialApp(home: LoginPage(controller: c)));
    expect(find.text('用微软账号登录'), findsOneWidget);
    expect(find.text('微软登录尚未配置, 可先本地使用'), findsOneWidget);
    final ButtonStyleButton button = tester.widget<ButtonStyleButton>(
      find.byKey(const Key('login-microsoft')),
    );
    expect(button.onPressed, isNull);
    expect(find.text('跳过, 先本地使用'), findsOneWidget);
  });
}
