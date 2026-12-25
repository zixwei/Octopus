import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';

/// #jty691 M5 client ETag variants: conditional revalidation after
/// TTL expiry serves stale body on 304; write clears ETags; 429
/// honors Retry-After and retries.
typedef _Handler = Future<ResponseBody> Function(RequestOptions options);

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);
  final _Handler handler;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(RequestOptions options,
      Stream<Uint8List>? requestStream, Future<void>? cancelFuture) {
    requests.add(options);
    return handler(options);
  }

  @override
  void close({bool force = false}) {}
}

class _Store extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'https://hub.example';
  @override
  Future<String?> readTenantKey() async => 'key-a';
}

ResponseBody _json(Object body, int status,
    [Map<String, List<String>> extra = const {}]) {
  return ResponseBody.fromString(jsonEncode(body), status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        ...extra,
      });
}

void main() {
  ApiClient make(_Adapter a) => ApiClient(
        authStore: _Store(),
        dio: Dio()..httpClientAdapter = a,
        retryDelays: const <Duration>[Duration.zero],
      );

  test('etag revalidation: 304 serves stale, write clears etag',
      () async {
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      if (o.method == 'POST') return _json(<String, dynamic>{}, 200);
      if (o.headers['If-None-Match'] == 'W/"abc"') {
        return ResponseBody.fromString('', 304,
            headers: <String, List<String>>{
              'etag': <String>['W/"abc"']
            });
      }
      return _json(<String, dynamic>{'v': 1}, 200,
          <String, List<String>>{
            'etag': <String>['W/"abc"']
          });
    });
    final ApiClient c = make(adapter);
    expect((await c.get('/agents'))['v'], 1);
    // Within TTL: cache hit, no second request.
    expect((await c.get('/agents'))['v'], 1);
    expect(adapter.requests.length, 1);
    // After TTL: conditional request, 304 serves stale body.
    await Future<void>.delayed(const Duration(seconds: 6));
    expect((await c.get('/agents'))['v'], 1);
    expect(adapter.requests.last.headers['If-None-Match'], 'W/"abc"');
    // Write clears ETags: next GET is unconditional.
    await c.post('/tasks', data: <String, dynamic>{});
    await c.get('/agents');
    expect(adapter.requests.last.headers['If-None-Match'], isNull);
  });

  test('task messages: If-None-Match revalidation, 304 stale',
      () async {
    // /tasks/{id}/messages pattern route: first pull stores the
    // ETag, the unchanged re-poll after TTL sends If-None-Match
    // and a 304 serves the cached list (only changes pull body).
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      expect(o.path, '/tasks/task-1/messages');
      if (o.headers['If-None-Match'] == 'W/"msg1"') {
        return ResponseBody.fromString('', 304,
            headers: <String, List<String>>{
              'etag': <String>['W/"msg1"']
            });
      }
      return _json(
          <Map<String, dynamic>>[
            <String, dynamic>{
              'message_id': 'm1',
              'task_id': 'task-1',
              'sender_agent_id': 'agent-a',
              'event_type': 'note',
              'payload': <String, dynamic>{'text': 'hi'},
            }
          ],
          200,
          <String, List<String>>{
            'etag': <String>['W/"msg1"']
          });
    });
    final ApiClient c = make(adapter);
    final List<TaskMessage> first = await c.listTaskMessages('task-1');
    expect(first.single.messageId, 'm1');
    expect(adapter.requests.single.headers['If-None-Match'], isNull);
    await Future<void>.delayed(const Duration(seconds: 6));
    final List<TaskMessage> second =
        await c.listTaskMessages('task-1');
    expect(second.single.messageId, 'm1');
    expect(adapter.requests.last.headers['If-None-Match'],
        'W/"msg1"');
  });

  test('429 honors Retry-After and retries once', () async {
    int calls = 0;
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      calls++;
      if (calls == 1) {
        return _json(<String, dynamic>{'detail': 'slow down'}, 429,
            <String, List<String>>{
              'retry-after': <String>['0']
            });
      }
      return _json(<String, dynamic>{'v': 2}, 200);
    });
    final ApiClient c = make(adapter);
    expect((await c.get('/agents'))['v'], 2);
    expect(calls, 2);
  });
}
