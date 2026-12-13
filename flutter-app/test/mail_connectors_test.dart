import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/google_oauth.dart';
import 'package:octopus/core/third_party_connectors.dart';

void main() {
  group('Gmail 连接器', () {
    test('只申请 Gmail 只读, 不连带 Drive/Calendar', () {
      expect(googleGmailScope, contains('gmail.readonly'));
      expect(googleGmailScope, isNot(contains('drive')));
      expect(googleGmailScope, isNot(contains('calendar')));
      final ThirdPartyConnectorDef def = thirdPartyDefById('gmail')!;
      expect(def.googleScope, googleGmailScope);
    });

    test('profile 响应取邮箱', () {
      expect(
        gmailAccountLabel(<String, Object?>{'emailAddress': 'a@example.com'}),
        'a@example.com',
      );
      expect(gmailAccountLabel(<String, Object?>{}), isNull);
      expect(gmailAccountLabel(null), isNull);
    });
  });

}
