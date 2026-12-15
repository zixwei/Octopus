import 'package:octopus/core/config.dart';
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

  group('远程连接超时 (2026-12-15 guse 建成员误报)', () {
    test('连接/接收超时够远程 Funnel 跨境建连', () {
      expect(AppConfig.connectTimeout.inSeconds, greaterThanOrEqualTo(20));
      expect(AppConfig.receiveTimeout.inSeconds, greaterThanOrEqualTo(30));
    });

    test('超时提示告诉用户可再点一次且不会重复建', () {
      final ApiException e = ApiException.timeout();
      expect(e.code, 'timeout');
      expect(e.message, contains('再点一次'));
      expect(e.message, contains('不会重复建'));
    });
  });
}
