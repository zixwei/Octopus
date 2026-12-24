import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/app_log.dart';

void main() {
  group('sanitizeLogText 脱敏', () {
    test('JSON 冒号双引号', () {
      final String s = sanitizeLogText('{"hub_token":"abc123secret"}');
      expect(s, isNot(contains('abc123secret')));
      expect(s, contains('<redacted>'));
    });
    test('JSON 冒号空格与单引号', () {
      expect(sanitizeLogText("{'password': 'hunter2secret'}"),
          isNot(contains('hunter2secret')));
      expect(sanitizeLogText('"accessToken": "tokvalue123"'),
          isNot(contains('tokvalue123')));
    });
    test('等号裸值与 query token', () {
      expect(sanitizeLogText('GET /cb?code=authcode123&x=1'),
          isNot(contains('authcode123')));
      expect(sanitizeLogText('api_key = keyvalue123'),
          isNot(contains('keyvalue123')));
    });
    test('auth scheme 变体', () {
      for (final String scheme in <String>['Bearer', 'Basic', 'Token']) {
        expect(sanitizeLogText('Authorization: $scheme credvalue123'),
            isNot(contains('credvalue123')), reason: scheme);
      }
    });
    test('URL userinfo', () {
      final String s =
          sanitizeLogText('connect https://user:pass123@hub.example failed');
      expect(s, isNot(contains('pass123')));
      expect(s, contains('https://<redacted>@hub.example'));
    });
    test('已知密钥前缀与 JWT', () {
      expect(sanitizeLogText('key ghp_abcdefgh12345678 leaked'),
          isNot(contains('abcdefgh12345678')));
      expect(
          sanitizeLogText(
              'jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart'),
          isNot(contains('signaturepart')));
    });
    test('正常错误文本不变基线', () {
      expect(sanitizeLogText('connection timed out after 30s, retrying'),
          'connection timed out after 30s, retrying');
    });
  });
}
