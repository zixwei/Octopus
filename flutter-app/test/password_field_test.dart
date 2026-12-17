import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/widgets/password_field.dart';

void main() {
  testWidgets('#o7kqvu password field hidden by default, eye toggles',
      (WidgetTester tester) async {
    final TextEditingController c = TextEditingController(text: 's3cret');
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: PasswordTextField(controller: c, labelText: '密码'),
      ),
    ));
    TextField field() => tester.widget<TextField>(find.byType(TextField));
    expect(field().obscureText, isTrue);
    // 图标表示当前状态: 隐藏中闭眼斜杠, 显示中睁眼。
    expect(find.byIcon(Icons.visibility_off), findsOneWidget);
    expect(find.byIcon(Icons.visibility), findsNothing);
    await tester.tap(find.byIcon(Icons.visibility_off));
    await tester.pump();
    expect(field().obscureText, isFalse);
    expect(find.byIcon(Icons.visibility), findsOneWidget);
    await tester.tap(find.byIcon(Icons.visibility));
    await tester.pump();
    expect(field().obscureText, isTrue);
  });

  testWidgets('#o7kqvu password form field hidden by default, eye toggles',
      (WidgetTester tester) async {
    final TextEditingController c = TextEditingController(text: 'token');
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Form(
          child: PasswordTextFormField(controller: c, labelText: '密钥'),
        ),
      ),
    ));
    // TextFormField 内部的 EditableText 承载 obscureText。
    bool obscured() =>
        tester.widget<EditableText>(find.byType(EditableText)).obscureText;
    expect(obscured(), isTrue);
    expect(find.byIcon(Icons.visibility_off), findsOneWidget);
    await tester.tap(find.byIcon(Icons.visibility_off));
    await tester.pump();
    expect(obscured(), isFalse);
  });
}
