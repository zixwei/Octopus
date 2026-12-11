import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:flutter_test/flutter_test.dart';

// 直接覆盖读凭据的两个方法, 不碰 FlutterSecureStorage 的方法签名
// (换版本时签名可能变, 这里不依赖它)。
class _FakeAuthStore extends AuthStore {
  @override
  Future<String?> readTenantKey() async => 'tenant-key-for-test';

  @override
  Future<String> readHubUrl() async => 'http://127.0.0.1:8000';
}

// 按指定 Hub 地址返回凭据, 供黑洞服务端测试用。
class _UrlAuthStore extends AuthStore {
  _UrlAuthStore(this.url);

  final String url;

  @override
  Future<String?> readTenantKey() async => 'tenant-key-for-test';

  @override
  Future<String> readHubUrl() async => url;
}

void main() {
  group('SseParser', () {
    test('单帧: id/event/data 一次解析', () {
      final SseParser parser = SseParser();
      final List<HubEvent> events = parser.add(
        'id: 42\nevent: task.message\n'
        'data: {"task_id":"t1","sender_agent_id":"a","event_type":"note"}\n\n',
      );
      expect(events, hasLength(1));
      expect(events.single.type, 'task.message');
      expect(events.single.seq, 42);
      expect(events.single.data['task_id'], 't1');
      expect(events.single.data['event_type'], 'note');
    });

    test('帧被拆成多段仍能拼出', () {
      final SseParser parser = SseParser();
      expect(parser.add('id: 7\nevent: task.status'), isEmpty);
      expect(parser.add('.changed\ndata: {"task_id":"t2","from":"working"'), isEmpty);
      final List<HubEvent> events =
          parser.add(',"to":"completed"}\n\n');
      expect(events, hasLength(1));
      expect(events.single.type, 'task.status.changed');
      expect(events.single.seq, 7);
      expect(events.single.data['to'], 'completed');
    });

    test('心跳注释行被忽略, 不产生事件', () {
      final SseParser parser = SseParser();
      expect(parser.add(': ping\n\n'), isEmpty);
      expect(parser.add(': ping\n\nid: 9\nevent: resync\n'
          'data: {"reason":"replay_overflow","latest_seq":9}\n\n'),
          hasLength(1));
    });

    test('resync 帧没有 id, seq 为 null, data 带 latest_seq', () {
      final SseParser parser = SseParser();
      final List<HubEvent> events = parser.add(
        'event: resync\ndata: {"reason":"replay_overflow","latest_seq":128}\n\n',
      );
      expect(events.single.type, 'resync');
      expect(events.single.seq, isNull);
      expect(events.single.data['latest_seq'], 128);
    });

    test('多个 data 行按换行拼接', () {
      final SseParser parser = SseParser();
      final List<HubEvent> events = parser.add(
        'event: task.message\ndata: {"a":1}\ndata: {"b":2}\n\n',
      );
      // 第二个 data 行不是合法的完整 JSON 拼接目标: 解析失败时 data 置空,
      // 事件本身仍派发, 页面按 REST 全量刷新, 不丢更新。
      expect(events, hasLength(1));
      expect(events.single.type, 'task.message');
    });

    test('data 不是合法 JSON 时事件仍派发, data 置空', () {
      final SseParser parser = SseParser();
      final List<HubEvent> events =
          parser.add('id: 3\nevent: task.message\ndata: not-json\n\n');
      expect(events, hasLength(1));
      expect(events.single.seq, 3);
      expect(events.single.data, isEmpty);
    });

    test('CRLF 行尾也能解析', () {
      final SseParser parser = SseParser();
      final List<HubEvent> events = parser.add(
        'id: 5\r\nevent: artifact.completed\r\n'
        'data: {"task_id":"t9"}\r\n\r\n',
      );
      expect(events.single.type, 'artifact.completed');
      expect(events.single.seq, 5);
    });
  });

  group('EventStream', () {
    test('收到事件并更新 lastSeq; 断开后用 since 重连', () async {
      final List<Uri> opened = <Uri>[];
      int calls = 0;
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        opened.add(uri);
        calls++;
        expect(headers['X-API-Key'], 'tenant-key-for-test');
        expect(headers['Accept'], 'text/event-stream');
        if (calls == 1) {
          return Stream<List<int>>.fromIterable(<List<int>>[
            utf8.encode('id: 10\nevent: task.message\n'
                'data: {"task_id":"t1"}\n\n'),
          ]);
        }
        // 第二次连接: 只发一条心跳后保持打开, 让测试能断言 since 参数。
        final StreamController<List<int>> controller =
            StreamController<List<int>>();
        controller.add(utf8.encode(': ping\n\n'));
        return controller.stream;
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        reconnectBase: const Duration(milliseconds: 10),
        reconnectMax: const Duration(milliseconds: 20),
      );
      final List<HubEvent> received = <HubEvent>[];
      final List<EventStreamStatus> statuses = <EventStreamStatus>[];
      stream.events.listen(received.add);
      stream.status.listen(statuses.add);
      stream.connect(tasks: <String>['t1']);
      await Future<void>.delayed(const Duration(milliseconds: 300));
      await stream.dispose();

      expect(received, hasLength(1));
      expect(received.single.type, 'task.message');
      expect(received.single.seq, 10);
      expect(stream.lastSeq, 10);
      expect(calls, greaterThanOrEqualTo(2));
      expect(opened.first.queryParameters['tasks'], 't1');
      expect(opened.first.queryParameters.containsKey('since'), isFalse);
      // 重连带上 since=10 补齐。
      expect(opened.last.queryParameters['since'], '10');
      expect(statuses, contains(EventStreamStatus.connected));
    });

    test('401 致命错误: 停连, 不反复重连', () async {
      int calls = 0;
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        calls++;
        throw EventStreamHttpException(401);
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        reconnectBase: const Duration(milliseconds: 10),
      );
      final List<EventStreamStatus> statuses = <EventStreamStatus>[];
      stream.status.listen(statuses.add);
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 200));
      await stream.dispose();

      expect(calls, 1);
      expect(stream.lastError, contains('401'));
      expect(statuses.last, EventStreamStatus.disconnected);
    });

    test('resync 事件更新 lastSeq 到 latest_seq', () async {
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        final StreamController<List<int>> controller =
            StreamController<List<int>>();
        controller.add(utf8.encode(
            'event: resync\ndata: {"reason":"replay_overflow","latest_seq":99}\n\n'));
        return controller.stream;
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        reconnectBase: const Duration(milliseconds: 10),
      );
      final List<HubEvent> received = <HubEvent>[];
      stream.events.listen(received.add);
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 200));
      await stream.dispose();

      expect(received.single.type, 'resync');
      expect(stream.lastSeq, 99);
    });
  });

  // PR #51 P2-3 / P2-4 / P2-5
  group('EventStream PR #51 修复', () {
    test('P2-3: EventStreamHttpException.isRetryable 只放行 5xx/408/429', () {
      for (final int s in <int>[500, 502, 503, 504, 408, 429]) {
        expect(EventStreamHttpException(s).isRetryable, isTrue, reason: '$s');
      }
      for (final int s in <int>[400, 401, 403, 404, 422]) {
        expect(EventStreamHttpException(s).isRetryable, isFalse, reason: '$s');
      }
    });

    test('P2-3: 503 退避重连, 恢复后 connected', () async {
      int calls = 0;
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        calls++;
        if (calls <= 2) throw EventStreamHttpException(503);
        return StreamController<List<int>>().stream;
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        reconnectBase: const Duration(milliseconds: 10),
        reconnectMax: const Duration(milliseconds: 20),
      );
      final List<EventStreamStatus> statuses = <EventStreamStatus>[];
      stream.status.listen(statuses.add);
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 200));
      await stream.dispose();
      expect(calls, greaterThanOrEqualTo(3));
      expect(statuses, contains(EventStreamStatus.connected));
    });

    test('P2-4: connect(since: 0) 首连即带 since=0', () async {
      final List<Uri> opened = <Uri>[];
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        opened.add(uri);
        return StreamController<List<int>>().stream;
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
      );
      stream.connect(tasks: <String>['t1'], since: 0);
      await Future<void>.delayed(const Duration(milliseconds: 50));
      await stream.dispose();
      expect(opened.first.queryParameters['since'], '0');
      expect(opened.first.queryParameters['tasks'], 't1');
    });

    test('P2-5: 静默超 idleTimeout 判断开并重连', () async {
      int calls = 0;
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        calls++;
        return StreamController<List<int>>().stream; // 永不发数据、永不关闭
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        reconnectBase: const Duration(milliseconds: 10),
        reconnectMax: const Duration(milliseconds: 20),
        idleTimeout: const Duration(milliseconds: 50),
      );
      final List<EventStreamStatus> statuses = <EventStreamStatus>[];
      stream.status.listen(statuses.add);
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 300));
      await stream.dispose();
      expect(calls, greaterThanOrEqualTo(2));
      expect(statuses, contains(EventStreamStatus.disconnected));
    });

    test('P2-5: 心跳持续到达时不触发看门狗', () async {
      int calls = 0;
      Future<Stream<List<int>>> opener(
          Uri uri, Map<String, String> headers) async {
        calls++;
        return Stream<List<int>>.periodic(
          const Duration(milliseconds: 20),
          (_) => utf8.encode(': ping\n\n'),
        );
      }

      final EventStream stream = EventStream(
        authStore: _FakeAuthStore(),
        streamOpener: opener,
        idleTimeout: const Duration(milliseconds: 80),
      );
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 300));
      expect(stream.currentStatus, EventStreamStatus.connected);
      await stream.dispose();
      expect(calls, 1);
    });
  });

  // PR #66 复审 (3): Future.timeout 不取消原异步操作, 迟到响应无显式处理。
  // 修前: 超时后循环重试, 但悬空的建流尝试 (卡住的 getUrl / 等响应头)
  // 一直留着, 每个重试周期多一个悬空连接。修后: 每次建流用独占 client,
  // 超时即关掉, 悬空连接真正结束。
  group('EventStream PR #66 复审', () {
    test('建流超时后悬空的连接尝试被真正关掉', () async {
      // 黑洞服务端: 接受连接但永远不发响应头。
      final ServerSocket server =
          await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      final List<Socket> accepted = <Socket>[];
      final List<Completer<void>> closed = <Completer<void>>[];
      server.listen((Socket socket) {
        accepted.add(socket);
        final Completer<void> done = Completer<void>();
        closed.add(done);
        // 必须挂 listener, 否则 Dart 不派发 socket 的关闭事件。
        socket.listen((List<int> _) {}, onDone: () {
          if (!done.isCompleted) done.complete();
        });
      });

      final EventStream stream = EventStream(
        authStore: _UrlAuthStore('http://127.0.0.1:${server.port}'),
        reconnectBase: const Duration(milliseconds: 10),
        reconnectMax: const Duration(milliseconds: 20),
        idleTimeout: const Duration(milliseconds: 100),
      );
      stream.connect();
      await Future<void>.delayed(const Duration(milliseconds: 600));
      // 在 dispose() 之前断言: dispose 本来就会关 client, 放之后查
      // 会把 bug 掩盖掉。修前首个 socket 在此仍开着。
      expect(accepted.length, greaterThanOrEqualTo(2));
      final bool firstClosed = await closed.first.future
          .then((_) => true)
          .timeout(const Duration(seconds: 1), onTimeout: () => false);
      expect(firstClosed, isTrue, reason: '首个悬空连接在超时后仍开着');
      await stream.dispose();
      for (final Socket socket in accepted) {
        socket.destroy();
      }
      await server.close();
    });
  });
}
