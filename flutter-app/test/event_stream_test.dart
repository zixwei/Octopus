import 'dart:async';
import 'dart:convert';

import 'package:agent_fleet/core/auth_store.dart';
import 'package:agent_fleet/core/event_stream.dart';
import 'package:flutter_test/flutter_test.dart';

// 直接覆盖读凭据的两个方法, 不碰 FlutterSecureStorage 的方法签名
// (换版本时签名可能变, 这里不依赖它)。
class _FakeAuthStore extends AuthStore {
  @override
  Future<String?> readTenantKey() async => 'tenant-key-for-test';

  @override
  Future<String> readHubUrl() async => 'http://127.0.0.1:8000';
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
}
