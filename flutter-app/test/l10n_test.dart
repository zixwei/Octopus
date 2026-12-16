import 'dart:io';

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


  // F4 守卫 (PR #286 复核): 静态扫描 lib 全部 tr/trf 首参字符串,
  // 断言用键 ⊆ 字典键集。缺译、转义错位 (如 \\${0} / \\n) 在 CI 直接红,
  // 不靠人工对清单。扫描器按 Dart 字符串语义反转义: \$ 是字面美元,
  // \n 是换行, ${0} 插值整数 0; 与运行时 tr() 拿到的键一致。
  test('守卫: 全部 tr/trf 静态用键都在字典里', () {
    final Map<String, String> used = _usedTrKeys();
    expect(used.length, greaterThan(1000),
        reason: '扫描应覆盖全 lib, 实际只扫到 ${used.length} 个用键');
    final List<String> missing = <String>[
      for (final MapEntry<String, String> e in used.entries)
        if (!kEnglishStrings.containsKey(e.key)) '${e.key} @ ${e.value}',
    ];
    expect(missing, isEmpty,
        reason: '缺译 ${missing.length} 键:\n${missing.take(30).join('\n')}');
    // 字典值不许含字面反斜杠转义残片 (运行时会原样显示 \n / \${)。
    final List<String> badEscape = <String>[
      for (final MapEntry<String, String> e in kEnglishStrings.entries)
        if (e.value.contains(r'\n') || e.value.contains(r'\${'))
          '${e.key} -> ${e.value}',
    ];
    expect(badEscape, isEmpty,
        reason: '字典值含字面转义残片:\n${badEscape.take(20).join('\n')}');
  });

  // F2 回归: 预算四处金额模板单反斜杠 \${0}, 中英双模式金额都显示,
  // 不许出现字面 \0 或未替换的 {0}。
  test('预算金额模板中英双模式都显示金额', () {
    const List<String> templates = <String>[
      '设置预算限额 \${0}',
      '限额已设置为 \${0}',
      '限额: \${0}',
      '美元 \${0}',
    ];
    for (final String lang in <String>['zh-CN', 'en']) {
      appLanguage.value = lang;
      for (final String template in templates) {
        final String s = trf(template, <Object?>['12.34']);
        expect(s, contains(r'$12.34'), reason: '$lang $template -> $s');
        expect(s, isNot(contains(r'\0')), reason: '$lang $template -> $s');
        expect(s, isNot(contains('{0}')), reason: '$lang $template -> $s');
        if (lang == 'en') {
          expect(s, isNot(contains(RegExp(r'[\u4e00-\u9fff]'))),
              reason: '$lang $template -> $s');
        }
      }
    }
    appLanguage.value = 'en';
    expect(trf('美元 \${0}', <Object?>['12.34']), 'USD \$12.34');
    // F1 转义对齐: \n 是真换行, 英文值不许显字面 \n。
    final String hub = trf('本地 Hub 启动超时。\n日志: {0}', <Object?>['hub.log']);
    expect(hub, contains('\nLog: hub.log'));
    expect(hub, isNot(contains(r'\n')));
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

/// 一段 Dart 字符串字面量的解析结果: 运行时值、结束下标、是否静态
/// (含变量插值则非静态, 守卫跳过; 整数插值 ${0} 按运行时求值)。
class _ParsedString {
  const _ParsedString(this.value, this.end, this.isStatic);

  final String value;
  final int end;
  final bool isStatic;
}

bool _isIdentChar(String c) {
  final int u = c.codeUnitAt(0);
  return (u >= 0x41 && u <= 0x5a) ||
      (u >= 0x61 && u <= 0x7a) ||
      (u >= 0x30 && u <= 0x39) ||
      c == '_';
}

bool _isSpace(String c) => c == ' ' || c == '\t' || c == '\n' || c == '\r';

bool _isStringStart(String s, int i) {
  if (i >= s.length) return false;
  if (s[i] == "'" || s[i] == '"') return true;
  return s[i] == 'r' &&
      i + 1 < s.length &&
      (s[i + 1] == "'" || s[i + 1] == '"');
}

/// 从 s[start] 解析一个 Dart 字符串字面量 (单/双引号、raw、三引号、
/// 转义与插值), 返回运行时值。只供守卫测试扫描源码用。
_ParsedString _parseDartString(String s, int start) {
  int i = start;
  bool raw = false;
  if (s[i] == 'r') {
    raw = true;
    i++;
  }
  final String quote = s[i];
  if (s.startsWith(quote * 3, i)) {
    final int close = s.indexOf(quote * 3, i + 3);
    final int end = close < 0 ? s.length : close + 3;
    final String body =
        s.substring(i + 3, close < 0 ? s.length : close);
    // 三引号内仍有转义/插值; 本仓 tr 首参未用三引号, 保守按非静态处理
    // 除非是 raw 或不含反斜杠与美元。
    final bool isStatic = raw || (!body.contains(r'\') && !body.contains(r'$'));
    return _ParsedString(body, end, isStatic);
  }
  i++;
  final StringBuffer buf = StringBuffer();
  bool isStatic = true;
  while (i < s.length) {
    final String c = s[i];
    if (!raw && c == r'\' && i + 1 < s.length) {
      final String n = s[i + 1];
      if (n == 'n') {
        buf.write('\n');
        i += 2;
      } else if (n == 'r') {
        buf.write('\r');
        i += 2;
      } else if (n == 't') {
        buf.write('\t');
        i += 2;
      } else if (n == 'u' && i + 2 < s.length && s[i + 2] == '{') {
        final int close = s.indexOf('}', i + 3);
        if (close < 0) break;
        buf.writeCharCode(
            int.parse(s.substring(i + 3, close), radix: 16));
        i = close + 1;
      } else if (n == 'u' && i + 5 < s.length) {
        buf.writeCharCode(int.parse(s.substring(i + 2, i + 6), radix: 16));
        i += 6;
      } else {
        // \\ \' \" \$ 等: 字面字符本身。
        buf.write(n);
        i += 2;
      }
      continue;
    }
    if (!raw && c == r'$') {
      if (i + 1 < s.length && s[i + 1] == '{') {
        int depth = 1;
        int j = i + 2;
        while (j < s.length && depth > 0) {
          if (s[j] == '{') depth++;
          if (s[j] == '}') depth--;
          j++;
        }
        final String expr = s.substring(i + 2, j - 1).trim();
        if (RegExp(r'^\d+$').hasMatch(expr)) {
          buf.write(expr);
        } else {
          isStatic = false;
        }
        i = j;
        continue;
      }
      if (i + 1 < s.length && _isIdentChar(s[i + 1])) {
        isStatic = false;
        i += 2;
        while (i < s.length && _isIdentChar(s[i])) {
          i++;
        }
        continue;
      }
      buf.write(c);
      i++;
      continue;
    }
    if (c == quote) {
      return _ParsedString(buf.toString(), i + 1, isStatic);
    }
    buf.write(c);
    i++;
  }
  return _ParsedString(buf.toString(), i, false);
}

/// 扫描 lib 下全部 .dart (字典文件除外) 的 tr/trf 静态首参,
/// 返回 用键 -> 首次出现位置 (文件:行)。
Map<String, String> _usedTrKeys() {
  Directory libDir = Directory('lib');
  if (!libDir.existsSync()) libDir = Directory('flutter-app/lib');
  final List<File> files = libDir
      .listSync(recursive: true)
      .whereType<File>()
      .where((File f) =>
          f.path.endsWith('.dart') && !f.path.endsWith('l10n_en.dart'))
      .toList()
    ..sort((File a, File b) => a.path.compareTo(b.path));
  final Map<String, String> used = <String, String>{};
  for (final File file in files) {
    final String s = file.readAsStringSync();
    int i = 0;
    while (i < s.length) {
      if (s.startsWith('//', i)) {
        final int nl = s.indexOf('\n', i);
        i = nl < 0 ? s.length : nl + 1;
        continue;
      }
      if (s.startsWith('/*', i)) {
        final int close = s.indexOf('*/', i + 2);
        i = close < 0 ? s.length : close + 2;
        continue;
      }
      if (_isStringStart(s, i) &&
          (i == 0 || !_isIdentChar(s[i - 1]))) {
        i = _parseDartString(s, i).end;
        continue;
      }
      final bool isTrf = s.startsWith('trf', i);
      final bool isTr = isTrf || s.startsWith('tr', i);
      if (isTr && (i == 0 || !_isIdentChar(s[i - 1]))) {
        int j = i + (isTrf ? 3 : 2);
        while (j < s.length && _isSpace(s[j])) {
          j++;
        }
        if (j < s.length && s[j] == '(') {
          int k = j + 1;
          while (k < s.length && _isSpace(s[k])) {
            k++;
          }
          if (_isStringStart(s, k)) {
            // 相邻字符串拼接按一个键。
            final StringBuffer key = StringBuffer();
            bool isStatic = true;
            while (_isStringStart(s, k)) {
              final _ParsedString parsed = _parseDartString(s, k);
              key.write(parsed.value);
              isStatic = isStatic && parsed.isStatic;
              k = parsed.end;
              while (k < s.length && _isSpace(s[k])) {
                k++;
              }
            }
            if (isStatic) {
              final int line =
                  '\n'.allMatches(s.substring(0, i)).length + 1;
              used.putIfAbsent(
                  key.toString(), () => '${file.path}:$line');
            }
          }
        }
        // 只跳过函数名, 继续扫参数内部, 嵌套 tr() 也能扫到。
        i += isTrf ? 3 : 2;
        continue;
      }
      i++;
    }
  }
  return used;
}
