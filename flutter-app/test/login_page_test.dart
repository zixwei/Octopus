import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/login_controller.dart';
import 'package:octopus/pages/login_page.dart';

class _Flow implements GoogleSignInFlow {
  _Flow(this.configured);

  final bool configured;
  Completer<GoogleAccount>? pending;

  @override
  Future<bool> isConfigured() async => configured;

  @override
  Future<GoogleAccount> signIn() {
    pending = Completer<GoogleAccount>();
    return pending!.future;
  }

  @override
  void cancel() {
    pending?.completeError(
        const GoogleSignInException(GoogleSignInError.cancelled, '已取消 Google 登录'));
  }
}

Future<LoginController> _controller(bool configured) async {
  final LoginController c =
      LoginController(flow: _Flow(configured), storage: MemoryLoginStorage());
  await c.restore();
  return c;
}

Widget _app(LoginController c) => MaterialApp(home: LoginPage(controller: c));

void main() {
  testWidgets('shows logo, Google button and skip entry', (WidgetTester tester) async {
    final LoginController c = await _controller(true);
    await tester.pumpWidget(_app(c));
    // 统一顶栏小 logo + 登录页大 logo, 共两张。
    expect(find.byType(Image), findsNWidgets(2));
    expect(find.text('Octopus'), findsOneWidget);
    expect(find.text('使用 Google 登录'), findsOneWidget);
    expect(find.text('跳过, 先本地使用'), findsOneWidget);
    expect(find.text('Google 登录尚未配置, 可先本地使用'), findsNothing);
  });

  testWidgets('skip goes to local mode', (WidgetTester tester) async {
    final LoginController c = await _controller(true);
    await tester.pumpWidget(_app(c));
    await tester.tap(find.byKey(const Key('login-skip')));
    await tester.pump();
    expect(c.phase, LoginPhase.localOnly);
  });

  testWidgets('placeholder config: Google button disabled, skip still works',
      (WidgetTester tester) async {
    final LoginController c = await _controller(false);
    await tester.pumpWidget(_app(c));
    final ButtonStyleButton button =
        tester.widget<ButtonStyleButton>(find.byKey(const Key('login-google')));
    expect(button.onPressed, isNull);
    expect(find.text('Google 登录尚未配置, 可先本地使用'), findsOneWidget);
    await tester.tap(find.byKey(const Key('login-skip')));
    await tester.pump();
    expect(c.phase, LoginPhase.localOnly);
  });

  testWidgets('signing in shows progress + cancel; cancel returns to the choice',
      (WidgetTester tester) async {
    final LoginController c = await _controller(true);
    await tester.pumpWidget(_app(c));
    await tester.tap(find.byKey(const Key('login-google')));
    await tester.pump();
    expect(c.phase, LoginPhase.signingIn);
    expect(find.byKey(const Key('login-cancel')), findsOneWidget);
    expect(find.byKey(const Key('login-skip')), findsNothing);
    await tester.tap(find.byKey(const Key('login-cancel')));
    await tester.pump();
    await tester.pump();
    expect(c.phase, LoginPhase.needsChoice);
    expect(find.text('已取消 Google 登录'), findsOneWidget);
    expect(find.byKey(const Key('login-google')), findsOneWidget);
  });
}
