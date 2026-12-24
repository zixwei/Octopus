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
    test('整 header 不透明: Authorization 其他 scheme', () {
      expect(sanitizeLogText('Authorization: Negotiate credvalue123'),
          isNot(contains('credvalue123')));
      expect(sanitizeLogText('Proxy-Authorization: Negotiate proxysecret123'),
          isNot(contains('proxysecret123')));
      expect(sanitizeLogText('Authorization : Negotiate spacesecret123'),
          isNot(contains('spacesecret123')));
    });
    test('整 header 不透明: Digest response 与 AWS Signature', () {
      expect(
          sanitizeLogText(
              'Authorization: Digest username="u", realm="r", response="respsecret123"'),
          isNot(contains('respsecret123')));
      expect(
          sanitizeLogText(
              'Authorization: AWS4-HMAC-SHA256 Credential=AKID/2026, SignedHeaders=host, Signature=sigsecret123'),
          isNot(contains('sigsecret123')));
      expect(
          sanitizeLogText('Digest username="u", response="bareresponse123"'),
          isNot(contains('bareresponse123')));
    });
    test('整 header 不透明: Cookie/Set-Cookie 后对', () {
      expect(sanitizeLogText('Cookie: session=abc123; custom=cookiesecret123'),
          isNot(contains('cookiesecret123')));
      expect(
          sanitizeLogText(
              'Set-Cookie: id=setsecret123; Path=/; custom=later123'),
          isNot(contains('later123')));
    });
    test('引号 JSON header 值整段脱且保留其余字段', () {
      final String s = sanitizeLogText(
          '{"Authorization":"Negotiate jsonsecret123","status":401}');
      expect(s, isNot(contains('jsonsecret123')));
      expect(s, contains('"status":401'));
    });
    test('转义 JSON 敏感键与 header', () {
      expect(sanitizeLogText(r'{\"hub_token\":\"escapedsecret123\"}'),
          isNot(contains('escapedsecret123')));
      expect(sanitizeLogText(r'{\"Cookie\":\"a=1; custom=esccookie123\"}'),
          isNot(contains('esccookie123')));
    });
    test('token list 整段脱', () {
      final String s =
          sanitizeLogText('{"tokens":["firstsecret","secondsecret"]}');
      expect(s, isNot(contains('firstsecret')));
      expect(s, isNot(contains('secondsecret')));
    });
    test('敏感键词干 passphrase/signature/otp/csrf', () {
      expect(sanitizeLogText('{"passphrase":"phrasesecret123"}'),
          isNot(contains('phrasesecret123')));
      expect(sanitizeLogText('{"signature":"sigjson123"}'),
          isNot(contains('sigjson123')));
      expect(sanitizeLogText('{"otp":"otpsecret123"}'),
          isNot(contains('otpsecret123')));
      expect(sanitizeLogText('{"csrf":"csrfsecret123"}'),
          isNot(contains('csrfsecret123')));
      expect(sanitizeLogText('{"totp":"totpsecret123"}'),
          isNot(contains('totpsecret123')));
      expect(sanitizeLogText('{"xsrf":"xsrfsecret123"}'),
          isNot(contains('xsrfsecret123')));
    });
    test('ApiKey scheme 与 X-Api-Key 与 PEM', () {
      expect(sanitizeLogText('ApiKey apikeysecret123'),
          isNot(contains('apikeysecret123')));
      expect(sanitizeLogText('X-Api-Key: xapikeysecret123'),
          isNot(contains('xapikeysecret123')));
      expect(
          sanitizeLogText(
              '-----BEGIN RSA PRIVATE KEY----- pemsecret123'),
          isNot(contains('pemsecret123')));
    });
    test('非敏感外层键不吞内层敏感键', () {
      expect(sanitizeLogText('error:token=nestedsecret123'),
          isNot(contains('nestedsecret123')));
      expect(sanitizeLogText('data: {"hub_token":"innersecret123"}'),
          isNot(contains('innersecret123')));
    });
    test('正常错误文本不变基线', () {
      expect(sanitizeLogText('connection timed out after 30s, retrying'),
          'connection timed out after 30s, retrying');
      expect(sanitizeLogText('footprint=large design=ok shipping=fast'),
          'footprint=large design=ok shipping=fast');
    });
    test('三轮: WWW-Authenticate 整值', () {
      expect(sanitizeLogText('WWW-Authenticate: Negotiate wwwsecret123'),
          isNot(contains('wwwsecret123')));
      expect(
          sanitizeLogText(
              'WWW-Authenticate: Digest realm="r", nonce="noncesecret123"'),
          isNot(contains('noncesecret123')));
      final String s = sanitizeLogText(
          '{"WWW-Authenticate":"Negotiate jsonwww123","status":401}');
      expect(s, isNot(contains('jsonwww123')));
      expect(s, contains('"status":401'));
    });
    test('三轮: 空格分隔 header 与敏感键', () {
      expect(sanitizeLogText('Authorization Negotiate spacescheme123'),
          isNot(contains('spacescheme123')));
      expect(sanitizeLogText('Authorization Bearer spacebearer123'),
          isNot(contains('spacebearer123')));
      expect(sanitizeLogText('Cookie session=abc; custom=spacecookie123'),
          isNot(contains('spacecookie123')));
      expect(sanitizeLogText('pwd spacepwd123'),
          isNot(contains('spacepwd123')));
      expect(sanitizeLogText('sig spacesig123'),
          isNot(contains('spacesig123')));
      expect(sanitizeLogText('assertion spaceassert123'),
          isNot(contains('spaceassert123')));
    });
    test('三轮: 裸 Negotiate/NTLM', () {
      expect(sanitizeLogText('Negotiate barenegotiate123'),
          isNot(contains('barenegotiate123')));
      expect(sanitizeLogText('NTLM barentlm123'),
          isNot(contains('barentlm123')));
    });
    test('三轮: pwd/sig/assertion/jwt/digest/hmac/nonce 键', () {
      expect(sanitizeLogText('{"pwd":"pwdjson123"}'),
          isNot(contains('pwdjson123')));
      expect(sanitizeLogText('GET /cb?sig=sigquery123&x=1'),
          isNot(contains('sigquery123')));
      expect(sanitizeLogText('assertion=assertform123&x=1'),
          isNot(contains('assertform123')));
      expect(sanitizeLogText('{"jwt":"jwtjson123"}'),
          isNot(contains('jwtjson123')));
      expect(sanitizeLogText('{"digest":"digestjson123"}'),
          isNot(contains('digestjson123')));
      expect(sanitizeLogText('{"hmac":"hmacjson123"}'),
          isNot(contains('hmacjson123')));
      expect(sanitizeLogText('{"nonce":"noncejson123"}'),
          isNot(contains('noncejson123')));
    });
    test('三轮: 双重/三重转义 JSON', () {
      expect(
          sanitizeLogText(r'{\\\"hub_token\\\":\\\"doublesecret123\\\"}'),
          isNot(contains('doublesecret123')));
      expect(
          sanitizeLogText(
              r'{\\\\\\\"hub_token\\\\\\\":\\\\\\\"triplesecret123\\\\\\\"}'),
          isNot(contains('triplesecret123')));
      expect(
          sanitizeLogText(r'{\\\"Cookie\\\":\\\"a=1; custom=dblcookie123\\\"}'),
          isNot(contains('dblcookie123')));
    });
    test('三轮: 编码形态与兜底长串', () {
      expect(
          sanitizeLogText(
              r'{\u0022hub_token\u0022:\u0022unicodesecret123\u0022}'),
          isNot(contains('unicodesecret123')));
      expect(
          sanitizeLogText(
              '{&quot;hub_token&quot;:&quot;entitysecret123&quot;}'),
          isNot(contains('entitysecret123')));
      expect(sanitizeLogText('bare abcdef1234567890abcdef1234567890abcd end'),
          isNot(contains('abcdef1234567890abcdef1234567890abcd')));
    });
    test('三轮: 基线不误伤 author/keyboard/signal', () {
      expect(sanitizeLogText('author=zixwei keyboard=us signal=strong'),
          'author=zixwei keyboard=us signal=strong');
    });

  });
}
