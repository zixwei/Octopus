import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/l10n.dart';
import 'package:octopus/core/l10n_en.dart';

void main() {
  setUp(() {
    appLanguage.value = 'zh-CN';
    missingTranslations.clear();
  });
  tearDown(() => appLanguage.value = 'zh-CN');

  test('中文模式原样, 英文模式真切换', () {
    expect(tr('设置'), '设置');
    expect(tr('界面语言'), '界面语言');
    appLanguage.value = 'en';
    expect(tr('设置'), 'Settings');
    expect(tr('界面语言'), isNot(contains(RegExp(r'[\u4e00-\u9fff]'))));
    expect(tr('完成'), 'Done');
  });

  test('trf 占位符替换且英文无中文残留', () {
    appLanguage.value = 'en';
    final String s = trf('已连接 · {0}', <Object?>['Cloud Hub']);
    expect(s, contains('Cloud Hub'));
    expect(s, isNot(contains(RegExp(r'[\u4e00-\u9fff]'))));
  });

  test('缺译回退中文并记清单', () {
    appLanguage.value = 'en';
    expect(tr('这条文案不存在于字典xyz'), '这条文案不存在于字典xyz');
    expect(missingTranslations, contains('这条文案不存在于字典xyz'));
  });

  test('字典英文值不含中文 (白名单除外)', () {
    final RegExp cjk = RegExp(r'[\u4e00-\u9fff]');
    final List<String> bad = <String>[];
    kEnglishStrings.forEach((String zh, String en) {
      // 语言名本身与中文品牌词允许保留。
      if (zh == '简体中文' || zh == '繁體中文') return;
      if (cjk.hasMatch(en)) bad.add('$zh -> $en');
    });
    expect(bad, isEmpty, reason: bad.take(20).join('\n'));
  });

  testWidgets('切换语言界面即时变英文', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: ValueListenableBuilder<String>(
          valueListenable: appLanguage,
          builder: (BuildContext context, String lang, Widget? _) =>
              Scaffold(body: Text(tr('设置'))),
        ),
      ),
    );
    expect(find.text('设置'), findsOneWidget);
    appLanguage.value = 'en';
    await tester.pump();
    expect(find.text('Settings'), findsOneWidget);
    expect(find.text('设置'), findsNothing);
  });
}
