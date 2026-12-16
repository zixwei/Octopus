import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/widgets/markdown_view.dart';

/// #kud2r6: 详情 Markdown 渲染残留 — 标题 h4-h6、链接点击打开
/// (段落/列表/表格)、长按复制、不安全 scheme 不打开。
void main() {
  final List<Uri> opened = <Uri>[];
  String? copied;

  Future<void> fakeLauncher(Uri url) async {
    opened.add(url);
  }

  setUp(() {
    opened.clear();
    copied = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemChannels.platform,
            (MethodCall call) async {
      if (call.method == 'Clipboard.setData') {
        copied = (call.arguments as Map<dynamic, dynamic>)['text'] as String?;
      }
      return null;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemChannels.platform, null);
  });

  Future<void> pumpMarkdown(WidgetTester tester, String markdown) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: MarkdownView(
              markdown: markdown,
              linkLauncher: fakeLauncher,
            ),
          ),
        ),
      ),
    );
    await tester.pump();
  }

  /// Tap inside the link label; [dx] skips any block prefix (list
  /// marker) in the square test font.
  Future<void> tapTextStart(WidgetTester tester, String text,
      {double dx = 24}) async {
    final Rect rect = tester.getRect(find.textContaining(text).first);
    await tester.tapAt(Offset(rect.left + dx, rect.center.dy));
    await tester.pump();
  }

  testWidgets('标题 h1-h6 六档齐全, h3>h4>h5>h6 字号递减', (tester) async {
    await pumpMarkdown(
        tester, '# H1\n## H2\n### H3\n#### H4\n##### H5\n###### H6');

    double sizeOf(String text) {
      final SelectableText widget = tester
          .widgetList<SelectableText>(find.byType(SelectableText))
          .firstWhere((SelectableText w) => w.textSpan!.toPlainText() == text);
      return widget.style!.fontSize!;
    }

    for (final String level in <String>['H1', 'H2', 'H3', 'H4', 'H5', 'H6']) {
      expect(find.text(level), findsOneWidget, reason: level);
    }
    expect(sizeOf('H3'), greaterThan(sizeOf('H4')));
    expect(sizeOf('H4'), greaterThan(sizeOf('H5')));
    expect(sizeOf('H5'), greaterThan(sizeOf('H6')));
  });

  testWidgets('段落链接 tap 打开 http/https', (tester) async {
    await pumpMarkdown(tester, '[打开示例](https://example.com/docs)');

    await tapTextStart(tester, '打开示例');

    expect(opened, <Uri>[Uri.parse('https://example.com/docs')]);
    expect(copied, isNull);
  });

  testWidgets('列表链接 tap 打开', (tester) async {
    await pumpMarkdown(tester, '- [打开示例](https://example.com/list)');

    await tapTextStart(tester, '打开示例', dx: 48);

    expect(opened, <Uri>[Uri.parse('https://example.com/list')]);
  });

  testWidgets('表格链接 tap 打开', (tester) async {
    await pumpMarkdown(
      tester,
      '| 名称 | 链接 |\n'
      '|---|---|\n'
      '| 示例 | [打开示例](https://example.com/table) |',
    );

    await tapTextStart(tester, '打开示例');

    expect(opened, <Uri>[Uri.parse('https://example.com/table')]);
  });

  testWidgets('引用链接 tap 打开', (tester) async {
    await pumpMarkdown(tester, '> [打开示例](https://example.com/quote)');

    await tapTextStart(tester, '打开示例');

    expect(opened, <Uri>[Uri.parse('https://example.com/quote')]);
  });

  testWidgets('链接长按复制, 不打开', (tester) async {
    await pumpMarkdown(tester, '[打开示例](https://example.com/docs)');

    final Rect rect = tester.getRect(find.textContaining('打开示例').first);
    await tester.longPressAt(Offset(rect.left + 24, rect.center.dy));
    await tester.pump();

    expect(copied, 'https://example.com/docs');
    expect(opened, isEmpty);
    expect(find.textContaining('链接已复制'), findsOneWidget);
    await tester.pump(const Duration(seconds: 5));
  });

  for (final String url in <String>[
    'javascript:alert',
    'file:///etc/passwd',
    'data:text/html;base64,SGVsbG8=',
    'mailto:someone@example.com',
    '/relative/path',
    'ftp://example.com/file',
  ]) {
    testWidgets('不安全 scheme 不打开, tap 只复制: $url', (tester) async {
      await pumpMarkdown(tester, '[坏链接]($url)');

      await tapTextStart(tester, '坏链接');

      expect(opened, isEmpty);
      expect(copied, url);
      expect(find.textContaining('不支持打开此链接'), findsOneWidget);
      await tester.pump(const Duration(seconds: 5));
    });
  }
}
