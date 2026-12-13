import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/vendor_logos.dart';

void main() {
  test('Gemini/Antigravity 产品自报名映射到官方 logo', () {
    expect(vendorKey('Gemini'), 'gemini');
    expect(vendorKey('Google Gemini'), 'gemini');
    expect(vendorKey('Gemini CLI'), 'gemini');
    expect(vendorKey('Antigravity'), 'antigravity');
    expect(vendorKey('Google Antigravity'), 'antigravity');
    expect(VENDOR_LOGOS['antigravity'], 'assets/vendor/logo-antigravity.png');
    expect(vendorKey('Grok'), 'grok');
    expect(vendorKey('xAI Grok'), 'grok');
    expect(vendorKey('Grok Bot'), 'grok-bot');
    expect(VENDOR_LOGOS['grok-bot'], 'assets/vendor/logo-grok-bot.png');
    expect(VENDOR_LOGOS['grok'], 'assets/vendor/logo-grok.png');
    expect(vendorKey('Cursor'), 'cursor');
    expect(vendorKey('Cursor AI'), 'cursor');
    expect(vendorKey('Perplexity'), 'perplexity');
    expect(vendorKey('Perplexity AI'), 'perplexity');
    expect(vendorKey('Claude'), 'claude');
    expect(vendorKey('Claude Code'), 'claude');
    expect(vendorKey('Anthropic Claude'), 'claude');
    expect(vendorKey('unknown'), isNull);
  });
}
