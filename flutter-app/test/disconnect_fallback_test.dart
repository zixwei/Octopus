import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';

class _FakeAuthStore extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'http://hub.test';

  @override
  Future<String?> readTenantKey() async => 'tenant-key';
}

/// 记录请求路径, 按脚本回响应: 旧 Hub 没有 /disconnect 路由。
class _ScriptedAdapter implements HttpClientAdapter {
  _ScriptedAdapter(this.disconnectDetail);

  final String disconnectDetail;
  final List<String> paths = <String>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    paths.add(options.path);
    if (options.path.endsWith('/disconnect')) {
      return ResponseBody.fromString(
        jsonEncode(<String, dynamic>{'detail': disconnectDetail}),
        404,
        headers: <String, List<String>>{
          Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        },
      );
    }
    if (options.path.endsWith('/connect/revoke')) {
      return ResponseBody.fromString(
        jsonEncode(<String, dynamic>{'agent_id': 'cue', 'revoked': 1}),
        200,
        headers: <String, List<String>>{
          Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        },
      );
    }
    // suspend
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{
        'agent_id': 'cue',
        'name': 'Cue',
        'status': 'Suspended',
      }),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

ApiClient _client(_ScriptedAdapter adapter) {
  final Dio dio = Dio()..httpClientAdapter = adapter;
  return ApiClient(authStore: _FakeAuthStore(), dio: dio);
}

void main() {
  test('旧 Hub 断开路由 404 时回退吊销+暂停', () async {
    final _ScriptedAdapter adapter = _ScriptedAdapter('Not Found');
    final agent = await _client(adapter).disconnectAgent('cue');
    expect(agent.status, 'Suspended');
    expect(adapter.paths, <String>[
      '/agents/cue/disconnect',
      '/agents/cue/connect/revoke',
      '/agents/cue/suspend',
    ]);
  });

  test('成员不存在 404 不回退, 原样报错', () async {
    final _ScriptedAdapter adapter = _ScriptedAdapter('agent not found');
    await expectLater(
      _client(adapter).disconnectAgent('cue'),
      throwsA(isA<ApiException>()),
    );
    expect(adapter.paths, <String>['/agents/cue/disconnect']);
  });
}
