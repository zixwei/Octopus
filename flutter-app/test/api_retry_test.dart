import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';

/// 远程 Hub 经 Funnel 跨境中继连接偶发被掐 (2026-12-15 真机
/// Agents 页"请求超时"红字)。幂等请求自动重试自愈; 非幂等写
/// 与有状态码的明确拒绝不重试。
class _FlakyAdapter implements HttpClientAdapter {
  _FlakyAdapter({required this.failures, required this.type});

  /// 前 failures 次请求抛错, 之后成功。
  final int failures;
  final DioExceptionType type;
  int calls = 0;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls++;
    if (calls <= failures) {
      throw DioException(requestOptions: options, type: type);
    }
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{'ok': true}),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

/// 测试里绕开安全存储平台通道。
class _FakeAuthStore extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'https://hub.example';

  @override
  Future<String?> readTenantKey() async => 'test-key';
}

ApiClient _client(_FlakyAdapter adapter) {
  final Dio dio = Dio()..httpClientAdapter = adapter;
  return ApiClient(
    authStore: _FakeAuthStore(),
    dio: dio,
    retryDelays: const <Duration>[Duration.zero, Duration.zero],
  );
}

void main() {
  test('GET 连接被掐两次后自动重试成功', () async {
    final _FlakyAdapter adapter = _FlakyAdapter(
      failures: 2,
      type: DioExceptionType.connectionError,
    );
    final Map<String, dynamic> data = await _client(adapter).get('/agents');
    expect(data['ok'], isTrue);
    expect(adapter.calls, 3);
  });

  test('GET 接收超时不重试 (服务端可能仍在算, 重试只放大慢查询)', () async {
    final _FlakyAdapter adapter = _FlakyAdapter(
      failures: 99,
      type: DioExceptionType.receiveTimeout,
    );
    await expectLater(
      _client(adapter).get('/agents'),
      throwsA(
        isA<ApiException>().having(
          (ApiException e) => e.code,
          'code',
          'timeout',
        ),
      ),
    );
    expect(adapter.calls, 1);
  });

  test('非幂等 POST 不自动重试', () async {
    final _FlakyAdapter adapter = _FlakyAdapter(
      failures: 99,
      type: DioExceptionType.connectionError,
    );
    await expectLater(
      _client(adapter).post('/tasks', data: <String, dynamic>{}),
      throwsA(isA<ApiException>()),
    );
    expect(adapter.calls, 1);
  });

  test('文件下载 GET 连接被掐后自动重试成功', () async {
    final _FlakyAdapter adapter = _FlakyAdapter(
      failures: 2,
      type: DioExceptionType.connectionError,
    );
    final Uint8List bytes =
        await _client(adapter).downloadSharedFile('file-1');
    expect(bytes, isNotEmpty);
    expect(adapter.calls, 3);
  });

  test('建成员 (幂等) 超时自动重试成功', () async {
    final _FlakyAdapter adapter = _FlakyAdapter(
      failures: 1,
      type: DioExceptionType.receiveTimeout,
    );
    final Map<String, dynamic> data =
        await _client(adapter).createConnectCode(agentId: 'muse');
    expect(data['ok'], isTrue);
    expect(adapter.calls, 2);
  });
}
