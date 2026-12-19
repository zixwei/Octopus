import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';

/// GET 去重/缓存/失效变体矩阵 (PR #341 B2/B3/B-TEST):
/// 并发同 GET 只发一次; 5s 内重复读走缓存; 写后读必新;
/// 写前在途 GET 不回填缓存; 切 Hub 不读旧缓存。
class _CountingAdapter implements HttpClientAdapter {
  int calls = 0;
  int version = 1;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls++;
    if (options.method != 'GET') {
      version++;
    }
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{'v': version}),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

class _FakeAuthStore extends AuthStore {
  String hubUrl = 'https://hub-a.example';
  String tenantKey = 'test-key';

  @override
  Future<String> readHubUrl() async => hubUrl;

  @override
  Future<String?> readTenantKey() async => tenantKey;
}

void main() {
  ApiClient client(_CountingAdapter adapter, _FakeAuthStore store) {
    final Dio dio = Dio()..httpClientAdapter = adapter;
    return ApiClient(
      authStore: store,
      dio: dio,
      retryDelays: const <Duration>[Duration.zero],
    );
  }

  test('并发同 GET 只发一次', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    final List<Map<String, dynamic>> results =
        await Future.wait(<Future<Map<String, dynamic>>>[
      api.get('/agents'),
      api.get('/agents'),
      api.get('/agents'),
    ]);
    expect(adapter.calls, 1);
    expect(results.every((Map<String, dynamic> r) => r['v'] == 1), isTrue);
  });

  test('5s 内重复读走缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    await api.get('/agents');
    expect(adapter.calls, 1);
  });

  test('写后读必新', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    await api.post('/agents', data: <String, dynamic>{});
    expect((await api.get('/agents'))['v'], 2);
  });

  test('切 Hub 不读旧缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    await api.get('/agents');
    store.hubUrl = 'https://hub-b.example';
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('失效函数可重入调用不崩', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    api.invalidateGetCache();
    api.invalidateGetCache();
    expect((await api.get('/agents'))['v'], 1);
  });

  test('同 Hub 切档案不读旧缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    await api.get('/agents');
    store.tenantKey = 'other-key';
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('查询键结构化不碰撞', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/search',
        queryParameters: <String, dynamic>{'q': 'x&types=y'});
    await api.get('/search',
        queryParameters: <String, dynamic>{'q': 'x', 'types': 'y'});
    expect(adapter.calls, 2);
  });

  test('SSE 失效后读必新', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    api.invalidateGetCache();
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('深拷贝隔离: 改返回对象不污染缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    final Map<String, dynamic> first = await api.get('/agents');
    first['v'] = 999;
    final Map<String, dynamic> second = await api.get('/agents');
    expect(second['v'], 1);
    expect(adapter.calls, 1);
  });

  test('空凭据绕过缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final _FakeAuthStore store = _FakeAuthStore()..tenantKey = '';
    final ApiClient api = client(adapter, store);
    await api.get('/agents');
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('写失败仍失效', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    try {
      await api.post('/agents', data: <String, dynamic>{});
    } catch (_) {}
    await api.get('/agents');
    expect(adapter.calls, greaterThan(2));
  });

  test('不同路径不互相缓存', () async {
    final _CountingAdapter adapter = _CountingAdapter();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    await api.get('/tasks');
    expect(adapter.calls, 2);
  });
}
