import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/google_oauth.dart' show BrowserLauncher, launchSystemBrowser;
import '../core/l10n.dart';

/// Minimal Markdown renderer for skill detail pages (owner 2026-12-14):
/// headings (h1-h6), tables, code blocks, lists, quotes, bold/code inline.
/// Links are tappable in paragraphs, lists, quotes, tables and headings:
/// tap opens http/https in the system browser, long-press copies the URL.
/// Other schemes (javascript:, file:, data:, relative paths, ...) are never
/// opened; tapping them copies the URL instead (#kud2r6).
/// No new package; unknown syntax falls back to plain text.
class MarkdownView extends StatelessWidget {
  const MarkdownView({super.key, required this.markdown, this.linkLauncher});

  final String markdown;

  /// Opens a tapped http/https link. Defaults to [launchSystemBrowser]
  /// (the existing no-new-dependency browser path); tests inject a fake.
  final BrowserLauncher? linkLauncher;

  @override
  Widget build(BuildContext context) {
    final ThemeData theme = Theme.of(context);
    final List<Widget> blocks = <Widget>[];
    final List<String> lines = markdown.split('\n');
    int i = 0;
    while (i < lines.length) {
      final String line = lines[i];
      final String trimmed = line.trim();
      if (trimmed.isEmpty) {
        i++;
        continue;
      }
      if (trimmed.startsWith('```')) {
        final List<String> code = <String>[];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith('```')) {
          code.add(lines[i]);
          i++;
        }
        i++;
        blocks.add(Container(
          width: double.infinity,
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: theme.colorScheme.surfaceContainerHighest,
            borderRadius: BorderRadius.circular(8),
          ),
          child: SelectableText(code.join('\n'),
              style: const TextStyle(fontFamily: 'monospace', fontSize: 13)),
        ));
        continue;
      }
      if (_isTableRow(trimmed) &&
          i + 1 < lines.length &&
          _isTableSeparator(lines[i + 1].trim())) {
        final List<List<String>> rows = <List<String>>[_cells(trimmed)];
        i += 2;
        while (i < lines.length && _isTableRow(lines[i].trim())) {
          rows.add(_cells(lines[i].trim()));
          i++;
        }
        blocks.add(_table(context, theme, rows));
        continue;
      }
      final RegExpMatch? heading =
          RegExp(r'^(#{1,6})\s+(.*)$').firstMatch(trimmed);
      if (heading != null) {
        final int level = heading.group(1)!.length;
        final TextStyle? style = _headingStyle(theme, level);
        blocks.add(Padding(
          padding: EdgeInsets.only(top: level <= 2 ? 16 : 12, bottom: 6),
          child: SelectableText.rich(
            TextSpan(children: _linkSpans(context, heading.group(2)!, style)),
            style: style,
          ),
        ));
        i++;
        continue;
      }
      if (trimmed.startsWith('- ') ||
          trimmed.startsWith('* ') ||
          RegExp(r'^\d+[.)]\s').hasMatch(trimmed)) {
        final String marker = RegExp(r'^\d+').hasMatch(trimmed) ? '' : '• ';
        final TextStyle? style = theme.textTheme.bodyMedium;
        blocks.add(Padding(
          padding: const EdgeInsets.only(left: 16, bottom: 4),
          child: SelectableText.rich(
            TextSpan(children: <InlineSpan>[
              if (marker.isNotEmpty) TextSpan(text: marker, style: style),
              ..._linkSpans(
                  context,
                  trimmed.replaceFirst(RegExp(r'^([-*]|\d+[.)])\s+'), ''),
                  style),
            ]),
            style: style,
          ),
        ));
        i++;
        continue;
      }
      if (trimmed.startsWith('> ')) {
        final TextStyle? style =
            theme.textTheme.bodyMedium?.copyWith(fontStyle: FontStyle.italic);
        blocks.add(Padding(
          padding: const EdgeInsets.only(left: 16, bottom: 6),
          child: SelectableText.rich(
            TextSpan(
                children: _linkSpans(context, trimmed.substring(2), style)),
            style: style,
          ),
        ));
        i++;
        continue;
      }
      if (trimmed == '---' || trimmed == '***') {
        blocks.add(const Divider(height: 24));
        i++;
        continue;
      }
      final TextStyle? style =
          theme.textTheme.bodyMedium?.copyWith(height: 1.5);
      blocks.add(Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: SelectableText.rich(
          TextSpan(children: _linkSpans(context, trimmed, style)),
          style: style,
        ),
      ));
      i++;
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: blocks,
    );
  }

  /// h1-h3 keep the theme styles; h4-h6 step down from titleMedium so
  /// every level is visually distinct (#kud2r6).
  TextStyle? _headingStyle(ThemeData theme, int level) {
    final TextStyle? base = theme.textTheme.titleMedium;
    return switch (level) {
      1 => theme.textTheme.headlineSmall,
      2 => theme.textTheme.titleLarge,
      3 => base,
      4 => base?.copyWith(fontSize: 15.5),
      5 => base?.copyWith(fontSize: 14.5),
      _ => base?.copyWith(
          fontSize: 13.5, color: theme.colorScheme.onSurfaceVariant),
    };
  }

  bool _isTableRow(String line) => line.contains('|') && line.length > 2;

  bool _isTableSeparator(String line) =>
      _isTableRow(line) && RegExp(r'^[\|\s:\-]+$').hasMatch(line);

  /// Raw cell text (trimmed only); inline markers and links are handled
  /// by [_linkSpans] when the cell is rendered.
  List<String> _cells(String line) => line
      .replaceFirst(RegExp(r'^\|'), '')
      .replaceFirst(RegExp(r'\|$'), '')
      .split('|')
      .map((String c) => c.trim())
      .toList();

  Widget _table(
      BuildContext context, ThemeData theme, List<List<String>> rows) {
    final int cols = rows
        .map((List<String> r) => r.length)
        .reduce((int a, int b) => a > b ? a : b);
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Table(
        border: TableBorder.all(color: theme.dividerColor),
        children: <TableRow>[
          for (int r = 0; r < rows.length; r++)
            TableRow(
              decoration: r == 0
                  ? BoxDecoration(
                      color: theme.colorScheme.surfaceContainerHighest)
                  : null,
              children: <Widget>[
                for (int c = 0; c < cols; c++)
                  Padding(
                    padding: const EdgeInsets.all(8),
                    child: _tableCell(context, theme, rows, r, c),
                  ),
              ],
            ),
        ],
      ),
    );
  }

  Widget _tableCell(BuildContext context, ThemeData theme,
      List<List<String>> rows, int r, int c) {
    final TextStyle? style = theme.textTheme.bodySmall
        ?.copyWith(fontWeight: r == 0 ? FontWeight.bold : FontWeight.normal);
    return SelectableText.rich(
      TextSpan(
          children:
              _linkSpans(context, c < rows[r].length ? rows[r][c] : '', style)),
      style: style,
    );
  }

  /// Inline spans with tappable links: tap opens http/https, long-press
  /// copies. Non-http/https targets are never opened; tap copies instead.
  List<InlineSpan> _linkSpans(
      BuildContext context, String text, TextStyle? baseStyle) {
    final List<InlineSpan> spans = <InlineSpan>[];
    final RegExp linkRe = RegExp(r'\[([^\]]+)\]\(([^)]+)\)');
    int last = 0;
    for (final RegExpMatch m in linkRe.allMatches(text)) {
      if (m.start > last) {
        spans.add(TextSpan(
            text: _inlineText(text.substring(last, m.start)),
            style: baseStyle));
      }
      final String url = _linkTarget(m.group(2)!);
      // WidgetSpan + GestureDetector: a TextSpan recognizer cannot carry
      // both tap-open and long-press-copy, and SelectableText's own
      // selection gestures cancel span recognizers on hold.
      spans.add(WidgetSpan(
        alignment: PlaceholderAlignment.baseline,
        baseline: TextBaseline.alphabetic,
        child: MouseRegion(
          cursor: SystemMouseCursors.click,
          child: GestureDetector(
            onTap: () => _openLink(context, url),
            onLongPress: () => _copyLink(context, url),
            child: Text(
              _inlineText(m.group(1)!),
              style: (baseStyle ?? const TextStyle()).copyWith(
                color: Theme.of(context).colorScheme.primary,
                decoration: TextDecoration.underline,
              ),
            ),
          ),
        ),
      ));
      last = m.end;
    }
    if (last < text.length) {
      spans.add(
          TextSpan(text: _inlineText(text.substring(last)), style: baseStyle));
    }
    return spans;
  }

  /// Link target without the optional `"title"` part or `<...>` wrapping.
  String _linkTarget(String raw) {
    String target = raw.trim().split(RegExp(r'\s+')).first;
    if (target.startsWith('<') && target.endsWith('>') && target.length > 2) {
      target = target.substring(1, target.length - 1);
    }
    return target;
  }

  /// Only http/https URLs with a host may leave the app.
  Uri? _openableUri(String url) {
    final Uri? uri = Uri.tryParse(url);
    if (uri == null || uri.host.isEmpty) {
      return null;
    }
    if (uri.scheme != 'http' && uri.scheme != 'https') {
      return null;
    }
    return uri;
  }

  Future<void> _openLink(BuildContext context, String url) async {
    final ScaffoldMessengerState messenger = ScaffoldMessenger.of(context);
    final Uri? uri = _openableUri(url);
    if (uri == null) {
      await Clipboard.setData(ClipboardData(text: url));
      messenger.showSnackBar(SnackBar(content: Text(trf('不支持打开此链接, 已复制: {0}', <Object?>[url]))));
      return;
    }
    try {
      await (linkLauncher ?? launchSystemBrowser)(uri);
    } catch (_) {
      await Clipboard.setData(ClipboardData(text: url));
      messenger.showSnackBar(SnackBar(content: Text(trf('打开失败, 链接已复制: {0}', <Object?>[url]))));
    }
  }

  Future<void> _copyLink(BuildContext context, String url) async {
    final ScaffoldMessengerState messenger = ScaffoldMessenger.of(context);
    await Clipboard.setData(ClipboardData(text: url));
    messenger.showSnackBar(SnackBar(content: Text(trf('链接已复制: {0}', <Object?>[url]))));
  }

  /// Strip inline markers, keep link text with its URL visible.
  String _inlineText(String text) => text
      .replaceAllMapped(RegExp(r'\[([^\]]+)\]\(([^)]+)\)'),
          (Match m) => '${m.group(1)} (${m.group(2)})')
      .replaceAll('**', '')
      .replaceAll('__', '')
      .replaceAll('`', '');
}
