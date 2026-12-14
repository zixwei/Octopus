import 'package:flutter/material.dart';

/// Minimal Markdown renderer for skill detail pages (owner 2026-12-14):
/// headings, tables, code blocks, lists, quotes, bold/code inline.
/// No new package; unknown syntax falls back to plain text.
class MarkdownView extends StatelessWidget {
  const MarkdownView({super.key, required this.markdown});

  final String markdown;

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
        blocks.add(_table(theme, rows));
        continue;
      }
      final RegExpMatch? heading =
          RegExp(r'^(#{1,6})\s+(.*)$').firstMatch(trimmed);
      if (heading != null) {
        final int level = heading.group(1)!.length;
        blocks.add(Padding(
          padding: EdgeInsets.only(top: level <= 2 ? 16 : 12, bottom: 6),
          child: Text(_inlineText(heading.group(2)!),
              style: level == 1
                  ? theme.textTheme.headlineSmall
                  : level == 2
                      ? theme.textTheme.titleLarge
                      : theme.textTheme.titleMedium),
        ));
        i++;
        continue;
      }
      if (trimmed.startsWith('- ') ||
          trimmed.startsWith('* ') ||
          RegExp(r'^\d+[.)]\s').hasMatch(trimmed)) {
        final String marker =
            RegExp(r'^\d+').hasMatch(trimmed) ? '' : '• ';
        blocks.add(Padding(
          padding: const EdgeInsets.only(left: 16, bottom: 4),
          child: SelectableText(
              '$marker${_inlineText(trimmed.replaceFirst(RegExp(r"^([-*]|\d+[.)])\s+"), ""))}',
              style: theme.textTheme.bodyMedium),
        ));
        i++;
        continue;
      }
      if (trimmed.startsWith('> ')) {
        blocks.add(Padding(
          padding: const EdgeInsets.only(left: 16, bottom: 6),
          child: SelectableText(_inlineText(trimmed.substring(2)),
              style: theme.textTheme.bodyMedium
                  ?.copyWith(fontStyle: FontStyle.italic)),
        ));
        i++;
        continue;
      }
      if (trimmed == '---' || trimmed == '***') {
        blocks.add(const Divider(height: 24));
        i++;
        continue;
      }
      blocks.add(Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: SelectableText(_inlineText(trimmed),
            style: theme.textTheme.bodyMedium?.copyWith(height: 1.5)),
      ));
      i++;
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: blocks,
    );
  }

  bool _isTableRow(String line) =>
      line.startsWith('|') && line.endsWith('|') && line.length > 2;

  bool _isTableSeparator(String line) =>
      _isTableRow(line) && RegExp(r'^[\|\s:\-]+$').hasMatch(line);

  List<String> _cells(String line) => line
      .substring(1, line.length - 1)
      .split('|')
      .map((String c) => _inlineText(c.trim()))
      .toList();

  Widget _table(ThemeData theme, List<List<String>> rows) {
    final int cols = rows.map((List<String> r) => r.length).reduce(
        (int a, int b) => a > b ? a : b);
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
                    child: SelectableText(
                      c < rows[r].length ? rows[r][c] : '',
                      style: theme.textTheme.bodySmall?.copyWith(
                          fontWeight:
                              r == 0 ? FontWeight.bold : FontWeight.normal),
                    ),
                  ),
              ],
            ),
        ],
      ),
    );
  }

  /// Strip inline markers, keep link text with its URL visible.
  String _inlineText(String text) => text
      .replaceAllMapped(RegExp(r'\[([^\]]+)\]\(([^)]+)\)'),
          (Match m) => '${m.group(1)} (${m.group(2)})')
      .replaceAll('**', '')
      .replaceAll('__', '')
      .replaceAll('`', '');
}
