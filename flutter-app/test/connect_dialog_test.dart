import 'package:octopus/core/errors.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('friendlyErrorMessage', () {
    test('subscription_missing 翻成人话并给连接码下一步', () {
      final String? msg = friendlyErrorMessage('subscription_missing');
      expect(msg, isNotNull);
      expect(msg, contains('连接码'));
      expect(msg, isNot(contains('subscription_missing')));
    });

    test('ApiException 不再把裸英文码当 message', () {
      final ApiException e = ApiException.fromStatusCode(
        statusCode: 403,
        backendMessage: 'subscription_missing',
      );
      expect(e.message, contains('还没有绑定订阅'));
    });

    test('未知码返回 null 走原文', () {
      expect(friendlyErrorMessage('something_new'), isNull);
      expect(friendlyErrorMessage(null), isNull);
    });
  });
}
