import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart' show SharedFile;

/// GET 去重/缓存/失效变体矩阵 (PR #341 attempt5):
/// B4-R3 探针并发时序; B2-R3c upload finally; B2-R3d 凭据快照;
/// B-CI-R4 空凭据; B-TEST-R4 写竞态/SSE 失效/upload+delete/
/// 快照不一致/hubUrl 竞态/容量/不可编码 query/深拷贝 join 者/
/// 写失败真抛错。SSE 页面接线实测在 pages_smoke_test。
typedef _Handler = Future<ResponseBody> Function(RequestOptions options);

class _ScriptedAdapter implements HttpClientAdapter {
  _ScriptedAdapter(this.handler);

  final _Handler handler;
  final List<RequestOptions> requests = <RequestOptions>[];

  int get calls => requests.length;

  int callsTo(String method, String path) => requests
      .where((RequestOptions o) => o.method == method && o.path == path)
      .length;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) {
    requests.add(options);
    return handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _json(Object body, [int status = 200]) {
  return ResponseBody.fromString(
    jsonEncode(body),
    status,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>[Headers.jsonContentType],
    },
  );
}

DioException _boom(RequestOptions options, {int status = 500}) {
  return DioException(
    requestOptions: options,
    type: DioExceptionType.badResponse,
    response: Response<dynamic>(
      requestOptions: options,
      statusCode: status,
      data: <String, dynamic>{'detail': 'boom'},
    ),
  );
}

class _FakeAuthStore extends AuthStore {
  String hubUrl = 'https://hub-a.example';
  String tenantKey = 'key-a';

  @override
  Future<String> readHubUrl() async => hubUrl;

  @override
  Future<String?> readTenantKey() async => tenantKey;
}

void main() {
  ApiClient client(_ScriptedAdapter adapter, _FakeAuthStore store) {
    final Dio dio = Dio()..httpClientAdapter = adapter;
    return ApiClient(
      authStore: store,
      dio: dio,
      retryDelays: const <Duration>[Duration.zero],
    );
  }

  /// versioned server: GET returns {'v': version}; any write bumps.
  _ScriptedAdapter versioned({int version = 1}) {
    int v = version;
    return _ScriptedAdapter((RequestOptions o) async {
      if (o.method != 'GET') v++;
      return _json(<String, dynamic>{'v': v});
    });
  }

  test('并发同 GET 只发一次', () async {
    final _ScriptedAdapter adapter = versioned();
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
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    await api.get('/agents');
    expect(adapter.calls, 1);
  });

  test('写后读必新', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    await api.post('/agents', data: <String, dynamic>{});
    expect((await api.get('/agents'))['v'], 2);
  });

  test('切 Hub 不读旧缓存', () async {
    final _ScriptedAdapter adapter = versioned();
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    await api.get('/agents');
    store.hubUrl = 'https://hub-b.example';
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('失效函数可重入调用不崩', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    api.invalidateGetCache();
    api.invalidateGetCache();
    expect((await api.get('/agents'))['v'], 1);
  });

  test('同 Hub 切档案不读旧缓存', () async {
    final _ScriptedAdapter adapter = versioned();
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    await api.get('/agents');
    store.tenantKey = 'key-b';
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('查询键结构化不碰撞', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/search',
        queryParameters: <String, dynamic>{'q': 'x&types=y'});
    await api.get('/search',
        queryParameters: <String, dynamic>{'q': 'x', 'types': 'y'});
    expect(adapter.calls, 2);
  });

  test('SSE 失效后读必新 (直调; 页面接线见 pages_smoke)', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    api.invalidateGetCache();
    await api.get('/agents');
    expect(adapter.calls, 2);
  });

  test('深拷贝隔离: 改返回对象不污染缓存', () async {
    final _ScriptedAdapter adapter = _ScriptedAdapter(
      (RequestOptions o) async => _json(<String, dynamic>{
        'v': 1,
        'nested': <String, dynamic>{'x': 1},
      }),
    );
    final ApiClient api = client(adapter, _FakeAuthStore());
    final Map<String, dynamic> first = await api.get('/agents');
    first['v'] = 999;
    (first['nested'] as Map<String, dynamic>)['x'] = 999;
    final Map<String, dynamic> second = await api.get('/agents');
    expect(second['v'], 1);
    expect((second['nested'] as Map<String, dynamic>)['x'], 1);
    expect(adapter.calls, 1);
  });

  test('深拷贝 join 者隔离: 首发者改动不污染 join 者与缓存', () async {
    final Completer<void> gate = Completer<void>();
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      await gate.future;
      return _json(<String, dynamic>{
        'v': 1,
        'nested': <String, dynamic>{'x': 1},
      });
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    final Future<Map<String, dynamic>> firstFuture = api.get('/agents');
    final Future<Map<String, dynamic>> joinerFuture = api.get('/agents');
    // Let both callers key + join before releasing the response.
    await Future<void>.delayed(Duration.zero);
    gate.complete();
    final Map<String, dynamic> first = await firstFuture;
    final Map<String, dynamic> joiner = await joinerFuture;
    expect(adapter.calls, 1);
    first['v'] = 999;
    (first['nested'] as Map<String, dynamic>)['x'] = 999;
    expect(joiner['v'], 1);
    expect((joiner['nested'] as Map<String, dynamic>)['x'], 1);
    final Map<String, dynamic> cached = await api.get('/agents');
    expect(cached['v'], 1);
    expect((cached['nested'] as Map<String, dynamic>)['x'], 1);
    expect(adapter.calls, 1);
  });

  test('B-CI-R4 空凭据: 先填充缓存再置空, 抛 ApiException 且不发网络',
      () async {
    final _ScriptedAdapter adapter = versioned();
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    expect((await api.get('/agents'))['v'], 1);
    final int callsBefore = adapter.calls;
    store.tenantKey = '';
    await expectLater(api.get('/agents'), throwsA(isA<ApiException>()));
    expect(adapter.calls, callsBefore);
    // Empty hubUrl is gated the same way, cache still not served.
    store.tenantKey = 'key-a';
    store.hubUrl = '';
    await expectLater(api.get('/agents'), throwsA(isA<ApiException>()));
    expect(adapter.calls, callsBefore);
  });

  test('写失败仍失效 (真失败 adapter 抛 DioException)', () async {
    int v = 1;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.method != 'GET') {
        v++; // server may have accepted before the failure surfaced
        throw _boom(o);
      }
      return _json(<String, dynamic>{'v': v});
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    await expectLater(
      api.post('/agents', data: <String, dynamic>{}),
      throwsA(isA<ApiException>()),
    );
    expect((await api.get('/agents'))['v'], 2);
    expect(adapter.callsTo('GET', '/agents'), 2);
  });

  test('写进行中竞态: 写中 GET 不读旧缓存且不落地, 写后读必新', () async {
    int v = 1;
    final Completer<void> writeGate = Completer<void>();
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.method == 'POST') {
        await writeGate.future;
        v = 2; // write applies only when it completes
        return _json(<String, dynamic>{'ok': true});
      }
      return _json(<String, dynamic>{'v': v});
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    final Future<Map<String, dynamic>> write =
        api.post('/agents', data: <String, dynamic>{});
    await Future<void>.delayed(Duration.zero);
    // Mid-write read: must hit network (pre-write cache dropped at
    // write start), sees pre-write server state v=1...
    expect((await api.get('/agents'))['v'], 1);
    expect(adapter.callsTo('GET', '/agents'), 2);
    writeGate.complete();
    await write;
    // ...but that mid-write v=1 must not have landed: the
    // completion advance in finally forces a fresh read.
    expect((await api.get('/agents'))['v'], 2);
    expect(adapter.callsTo('GET', '/agents'), 3);
  });

  test('B2-R3c upload 失败后读必新 (finally 完成推进, 真抛错)', () async {
    int v = 1;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.method == 'POST' && o.path == '/files') {
        v++; // upload may have been accepted server-side
        throw _boom(o);
      }
      return _json(<String, dynamic>{'v': v});
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    await expectLater(
      api.uploadSharedFile(
        name: 'a.txt',
        bytes: Uint8List.fromList(<int>[1, 2, 3]),
        contentType: 'text/plain',
      ),
      throwsA(isA<ApiException>()),
    );
    expect((await api.get('/agents'))['v'], 2);
    expect(adapter.callsTo('GET', '/agents'), 2);
  });

  test('upload 成功后读必新', () async {
    int v = 1;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.method == 'POST' && o.path == '/files') {
        v++;
        return _json(<String, dynamic>{'file_id': 'f1', 'name': 'a.txt'});
      }
      return _json(<String, dynamic>{'v': v});
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    final SharedFile file = await api.uploadSharedFile(
      name: 'a.txt',
      bytes: Uint8List.fromList(<int>[1]),
      contentType: 'text/plain',
    );
    expect(file.fileId, 'f1');
    expect((await api.get('/agents'))['v'], 2);
  });

  test('deleteSharedFile 成功与失败后读必新', () async {
    int v = 1;
    bool failDelete = false;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.method == 'DELETE') {
        v++;
        if (failDelete) throw _boom(o);
        return _json(<String, dynamic>{'ok': true});
      }
      return _json(<String, dynamic>{'v': v});
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    expect((await api.get('/agents'))['v'], 1);
    await api.deleteSharedFile('f1');
    expect((await api.get('/agents'))['v'], 2);
    failDelete = true;
    await expectLater(
      api.deleteSharedFile('f2'),
      throwsA(isA<ApiException>()),
    );
    expect((await api.get('/agents'))['v'], 3);
  });

  test('B2-R3d 凭据延迟翻转: 组键后切档案不落地异档案数据', () async {
    final Completer<void> gate = Completer<void>();
    bool firstGet = true;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      final String key = o.headers['X-API-Key'] as String;
      if (firstGet) {
        firstGet = false;
        await gate.future; // profile flips while A request in flight
      }
      return _json(<String, dynamic>{'who': key});
    });
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    final Future<Map<String, dynamic>> aFuture = api.get('/agents');
    await Future<void>.delayed(Duration.zero);
    store.tenantKey = 'key-b'; // switch after A keying, before send lands
    gate.complete();
    // Request must have gone out with the captured A snapshot.
    expect((await aFuture)['who'], 'key-a');
    expect(adapter.requests.single.headers['X-API-Key'], 'key-a');
    // B read: fresh network, B data, not A's cache entry.
    expect((await api.get('/agents'))['who'], 'key-b');
    expect(adapter.calls, 2);
    // Back to A: A's own cached data, not poisoned by B.
    store.tenantKey = 'key-a';
    expect((await api.get('/agents'))['who'], 'key-a');
    expect(adapter.calls, 2);
  });

  test('hubUrl 延迟竞态: 组键后切 Hub 请求仍去捕获的 Hub', () async {
    final Completer<void> gate = Completer<void>();
    bool firstGet = true;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      final String base = o.baseUrl;
      if (firstGet) {
        firstGet = false;
        await gate.future;
      }
      return _json(<String, dynamic>{'hub': base});
    });
    final _FakeAuthStore store = _FakeAuthStore();
    final ApiClient api = client(adapter, store);
    final Future<Map<String, dynamic>> aFuture = api.get('/agents');
    await Future<void>.delayed(Duration.zero);
    store.hubUrl = 'https://hub-b.example';
    gate.complete();
    expect((await aFuture)['hub'], 'https://hub-a.example');
    expect(adapter.requests.single.baseUrl, 'https://hub-a.example');
    expect((await api.get('/agents'))['hub'], 'https://hub-b.example');
    expect(adapter.calls, 2);
    store.hubUrl = 'https://hub-a.example';
    expect((await api.get('/agents'))['hub'], 'https://hub-a.example');
    expect(adapter.calls, 2);
  });

  test('容量边界: 128 条上限, 第 129 条淘汰最旧', () async {
    final _ScriptedAdapter adapter = _ScriptedAdapter(
      (RequestOptions o) async =>
          _json(<String, dynamic>{'path': o.path}),
    );
    final ApiClient api = client(adapter, _FakeAuthStore());
    for (int i = 0; i < 128; i++) {
      await api.get('/p$i');
    }
    expect(adapter.calls, 128);
    await api.get('/p0'); // still cached at exactly 128
    expect(adapter.calls, 128);
    await api.get('/p128'); // 129th evicts oldest (/p0)
    expect(adapter.calls, 129);
    await api.get('/p128'); // newest cached
    expect(adapter.calls, 129);
    await api.get('/p0'); // evicted: network again
    expect(adapter.calls, 130);
  });

  test('不可编码 query 绕过缓存 (每次都发网络)', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    // DateTime has no toJson: cache-key JSON encoding throws,
    // so the read bypasses cache read/write entirely.
    final Map<String, dynamic> q = <String, dynamic>{
      'at': DateTime.utc(2026, 12, 19),
    };
    await api.get('/search', queryParameters: q);
    await api.get('/search', queryParameters: q);
    expect(adapter.calls, 2);
  });

  test('不同路径不互相缓存', () async {
    final _ScriptedAdapter adapter = versioned();
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.get('/agents');
    await api.get('/tasks');
    expect(adapter.calls, 2);
  });

  test('B4-R3 Hub 不可达时序: 探针挂起不拖 approvals 与回退', () async {
    final Completer<ResponseBody> bootstrapGate = Completer<ResponseBody>();
    final List<String> started = <String>[];
    bool approvalsDone = false;
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      started.add(o.path);
      switch (o.path) {
        case '/bootstrap':
          return bootstrapGate.future; // Hub unreachable: hangs
        case '/approvals?limit=200&offset=0':
          approvalsDone = true;
          return _json(<dynamic>[]);
        default:
          return _json(<dynamic>[]);
      }
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    final Stopwatch sw = Stopwatch()..start();
    final AgentsHomeData home = await api.loadAgentsHome(
      probeTimeout: const Duration(milliseconds: 100),
    );
    sw.stop();
    // Fallback completed on probe timeout, not on probe completion.
    expect(sw.elapsed, lessThan(const Duration(seconds: 2)));
    expect(bootstrapGate.isCompleted, isFalse);
    // Approvals started concurrently with the probe, not after it.
    expect(started.take(2), containsAll(<String>['/bootstrap', '/approvals?limit=200&offset=0']));
    expect(approvalsDone, isTrue);
    // Per-section fallback hit the single endpoints.
    expect(adapter.callsTo('GET', '/agents'), 1);
    expect(adapter.callsTo('GET', '/tasks?limit=200'), 1);
    expect(home.agents, isEmpty);
    expect(home.tasks, isEmpty);
    expect(home.approvals, isEmpty);
    // Single probe attempt, no retry chain.
    expect(adapter.callsTo('GET', '/bootstrap'), 1);
    bootstrapGate.complete(_json(<String, dynamic>{}));
    await Future<void>.delayed(Duration.zero);
  });

  test('B4-R3 探针失败单次不重试, 分区逐区回退', () async {
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.path == '/bootstrap') {
        throw DioException(
          requestOptions: o,
          type: DioExceptionType.connectionError,
        );
      }
      return _json(<dynamic>[]);
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    final AgentsHomeData home = await api.loadAgentsHome();
    expect(adapter.callsTo('GET', '/bootstrap'), 1);
    expect(adapter.callsTo('GET', '/approvals?limit=200&offset=0'), 1);
    expect(adapter.callsTo('GET', '/agents'), 1);
    expect(adapter.callsTo('GET', '/tasks?limit=200'), 1);
    expect(home.approvals, isEmpty);
  });

  test('B4-R3 分区 null 只回退该区, 有值区不打单端点', () async {
    final _ScriptedAdapter adapter =
        _ScriptedAdapter((RequestOptions o) async {
      if (o.path == '/bootstrap') {
        return _json(<String, dynamic>{
          'agents': <dynamic>[],
          'tasks': null,
          'group_chats': <dynamic>[],
          'needs_you': <String, dynamic>{},
        });
      }
      return _json(<dynamic>[]);
    });
    final ApiClient api = client(adapter, _FakeAuthStore());
    await api.loadAgentsHome();
    expect(adapter.callsTo('GET', '/agents'), 0);
    expect(adapter.callsTo('GET', '/tasks?limit=200'), 1);
    expect(adapter.callsTo('GET', '/approvals?limit=200&offset=0'), 1);
  });
}

