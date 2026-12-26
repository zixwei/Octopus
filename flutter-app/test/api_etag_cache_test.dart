import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';

/// #jty691 M5 client ETag variants: conditional revalidation after
/// TTL expiry serves stale body on 304; 429 honors Retry-After and
/// retries. Zero-304 fix (2026-12-25): write/SSE invalidation
/// retains body+ETag unverified (never served without a server
/// 304), errors never replay it, eviction drops body+ETag.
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

  test('etag revalidation: 304 serves stale, write keeps etag',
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
    // Zero-304 fix: a write no longer clears the ETag. The next
    // GET revalidates with If-None-Match; the unchanged server
    // answers 304 and the retained body is served.
    await c.post('/tasks', data: <String, dynamic>{});
    expect((await c.get('/agents'))['v'], 1);
    expect(adapter.requests.last.headers['If-None-Match'], 'W/"abc"');
  });

  test('zero-304: write then INM, changed server 200 replaces, '
      'SSE invalidation then INM 304 serves retained', () async {
    int v = 1;
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      if (o.method == 'POST') {
        v = 2;
        return _json(<String, dynamic>{}, 200);
      }
      final String etag = 'W/"v$v"';
      if (o.headers['If-None-Match'] == etag) {
        return ResponseBody.fromString('', 304,
            headers: <String, List<String>>{
              'etag': <String>[etag]
            });
      }
      return _json(<String, dynamic>{'v': v}, 200,
          <String, List<String>>{
            'etag': <String>[etag]
          });
    });
    final ApiClient c = make(adapter);
    expect((await c.get('/agents'))['v'], 1);
    await c.post('/tasks', data: <String, dynamic>{});
    // Post-write GET carries the old ETag; server changed, so
    // 200 with the new body replaces body+ETag.
    expect((await c.get('/agents'))['v'], 2);
    expect(adapter.requests.last.headers['If-None-Match'], 'W/"v1"');
    // SSE invalidation: retained body is unverified, so the
    // next GET hits the network with the new ETag (not served
    // directly), 304 serves the retained v2 body...
    final int before = adapter.requests.length;
    c.invalidateGetCache();
    expect((await c.get('/agents'))['v'], 2);
    expect(adapter.requests.length, before + 1);
    expect(adapter.requests.last.headers['If-None-Match'], 'W/"v2"');
    // ...and the 304 refreshed the TTL: immediate re-read is a
    // cache hit with no new request.
    expect((await c.get('/agents'))['v'], 2);
    expect(adapter.requests.length, before + 1);
  });

  test('zero-304: 401/403/5xx never replay retained body or '
      'refresh TTL', () async {
    for (final int status in <int>[401, 403, 500]) {
      int mode = 200;
      final _Adapter adapter = _Adapter((RequestOptions o) async {
        if (mode != 200) {
          return _json(<String, dynamic>{'detail': 'no'}, mode);
        }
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
      expect((await c.get('/agents'))['v'], 1, reason: '$status');
      c.invalidateGetCache();
      mode = status;
      await expectLater(c.get('/agents'),
          throwsA(isA<ApiException>()), reason: '$status');
      // The error did not refresh the TTL or drop the ETag: the
      // next read revalidates over the network with If-None-Match
      // and only the server 304 serves the retained body.
      mode = 200;
      final int before = adapter.requests.length;
      expect((await c.get('/agents'))['v'], 1, reason: '$status');
      expect(adapter.requests.length, before + 1, reason: '$status');
      expect(adapter.requests.last.headers['If-None-Match'],
          'W/"abc"', reason: '$status');
    }
  });

  test('zero-304: stale-generation 200 neither refills cache '
      'nor stores its ETag', () async {
    final Completer<void> gate = Completer<void>();
    bool first = true;
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      if (first) {
        first = false;
        await gate.future;
      }
      return _json(<String, dynamic>{'v': 1}, 200,
          <String, List<String>>{
            'etag': <String>['W/"abc"']
          });
    });
    final ApiClient c = make(adapter);
    final Future<Map<String, dynamic>> pending = c.get('/agents');
    await Future<void>.delayed(Duration.zero);
    c.invalidateGetCache();
    gate.complete();
    expect((await pending)['v'], 1);
    // Discarded: next read is a fresh unconditional network GET,
    // not a cache hit and not an If-None-Match revalidation.
    expect((await c.get('/agents'))['v'], 1);
    expect(adapter.requests.length, 2);
    expect(adapter.requests.last.headers['If-None-Match'], isNull);
  });

  test('zero-304: eviction drops body and ETag together',
      () async {
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      return _json(<String, dynamic>{'p': o.path}, 200,
          <String, List<String>>{
            'etag': <String>['W/"${o.path}"']
          });
    });
    final ApiClient c = make(adapter);
    for (int i = 0; i < 130; i++) {
      await c.get('/agents/$i');
    }
    // /agents/0 was evicted past the 128-entry cap: its ETag
    // went with the body, so re-reading it is unconditional.
    await c.get('/agents/0');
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

  test('bootstrap revalidates with If-None-Match, 304 serves stale',
      () async {
    // #jty691 INM0 fix: fetchBootstrap used to ignore the
    // retained etag, so the main refresh route never 304'd.
    final _Adapter adapter = _Adapter((RequestOptions o) async {
      if (o.headers['If-None-Match'] == 'W/"boot1"') {
        return ResponseBody.fromString('', 304,
            headers: <String, List<String>>{
              'etag': <String>['W/"boot1"']
            });
      }
      return _json(<String, dynamic>{
        'agents': <dynamic>[],
        'tasks': <dynamic>[],
        'group_chats': <dynamic>[],
        'needs_you': <String, dynamic>{},
        'errors': <String, dynamic>{},
      }, 200, <String, List<String>>{
        'etag': <String>['W/"boot1"']
      });
    });
    final ApiClient c = make(adapter);
    final BootstrapSnapshot first = await c.fetchBootstrap();
    expect(first.agents, isEmpty);
    expect(adapter.requests.single.headers['If-None-Match'], isNull);
    await Future<void>.delayed(const Duration(seconds: 6));
    final BootstrapSnapshot second = await c.fetchBootstrap();
    expect(second.agents, isEmpty);
    expect(adapter.requests.last.path, '/bootstrap');
    expect(adapter.requests.last.headers['If-None-Match'],
        'W/"boot1"');
  });
}
