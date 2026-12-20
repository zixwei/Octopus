import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/widgets/lazy_keep_alive_stack.dart';
import 'package:octopus/widgets/nav_badge.dart';

void main() {
  group('BadgeRefreshThrottle (nav-switch badge refresh)', () {
    test('first acquire passes, inside window blocked, boundary passes', () {
      final BadgeRefreshThrottle t = BadgeRefreshThrottle();
      final DateTime t0 = DateTime(2026, 12, 20, 12);
      expect(t.tryAcquire(t0), isTrue);
      expect(t.tryAcquire(t0.add(const Duration(seconds: 14))), isFalse);
      expect(
          t.tryAcquire(
              t0.add(const Duration(seconds: 15) - const Duration(milliseconds: 1))),
          isFalse);
      expect(t.tryAcquire(t0.add(const Duration(seconds: 15))), isTrue);
    });

    test('stamp from SSE path blocks a nav refresh right after', () {
      final BadgeRefreshThrottle t = BadgeRefreshThrottle();
      final DateTime t0 = DateTime(2026, 12, 20, 12);
      t.stamp(t0);
      expect(t.tryAcquire(t0.add(const Duration(seconds: 3))), isFalse);
      expect(t.tryAcquire(t0.add(const Duration(seconds: 16))), isTrue);
    });

    test('clock going backwards does not throttle forever', () {
      final BadgeRefreshThrottle t = BadgeRefreshThrottle();
      final DateTime t0 = DateTime(2026, 12, 20, 12);
      expect(t.tryAcquire(t0), isTrue);
      expect(t.tryAcquire(t0.subtract(const Duration(hours: 1))), isTrue);
    });
  });

  group('shouldFetchPendingList', () {
    test('baseline missing or notify fetches, steady state counts only', () {
      expect(shouldFetchPendingList(hasBaseline: false, notify: false), isTrue);
      expect(shouldFetchPendingList(hasBaseline: false, notify: true), isTrue);
      expect(shouldFetchPendingList(hasBaseline: true, notify: true), isTrue);
      expect(shouldFetchPendingList(hasBaseline: true, notify: false), isFalse);
    });
  });

  group('LazyKeepAliveStack', () {
    testWidgets('unvisited pages never build; visited keep state',
        (WidgetTester tester) async {
      final List<int> builds = <int>[0, 0, 0];
      Widget page(int i) {
        builds[i]++;
        return _CounterPage(label: 'p$i');
      }

      Widget host(int index) => MaterialApp(
            home: LazyKeepAliveStack(
              index: index,
              builders: <Widget Function()>[
                () => page(0),
                () => page(1),
                () => page(2),
              ],
            ),
          );

      await tester.pumpWidget(host(0));
      expect(builds, <int>[1, 0, 0]);
      await tester.tap(find.text('p0:0'));
      await tester.pump();
      expect(find.text('p0:1'), findsOneWidget);

      await tester.pumpWidget(host(1));
      expect(builds[1], 1);
      expect(builds[2], 0);

      // Back to page 0: state kept (counter still 1), no rebuild
      // of the page widget itself beyond config update.
      await tester.pumpWidget(host(0));
      expect(find.text('p0:1'), findsOneWidget);
      expect(builds[2], 0);
    });
  });

  group('ApiClient.activeTaskCount', () {
    test('uses /tasks/counts only, no full list', () async {
      final _RoutingAdapter adapter = _RoutingAdapter(<String, Object>{
        '/tasks/counts': <String, dynamic>{'active': 7, 'submitted': 3, 'working': 4},
      });
      final ApiClient client = _client(adapter);
      expect(await client.activeTaskCount(), 7);
      expect(adapter.paths, <String>['/tasks/counts']);
    });

    test('old hub 404 falls back to list once, then negative-cached',
        () async {
      final _RoutingAdapter adapter = _RoutingAdapter(
        <String, Object>{
          '/tasks': <dynamic>[
            <String, dynamic>{'task_id': '1', 'status': 'submitted'},
            <String, dynamic>{'task_id': '2', 'status': 'working'},
            <String, dynamic>{
              'task_id': '3',
              'status': 'submitted',
              'archived_at': '2026-12-20T00:00:00Z',
            },
            <String, dynamic>{'task_id': '4', 'status': 'completed'},
          ],
        },
        notFound: <String>{'/tasks/counts'},
      );
      final ApiClient client = _client(adapter);
      expect(await client.activeTaskCount(), 2);
      expect(adapter.paths, <String>['/tasks/counts', '/tasks']);
      client.invalidateGetCache();
      expect(await client.activeTaskCount(), 2);
      // No second probe of the missing endpoint.
      expect(adapter.paths, <String>['/tasks/counts', '/tasks', '/tasks']);
    });

    test('non-404 counts error propagates, no silent list fallback', () async {
      final _RoutingAdapter adapter = _RoutingAdapter(
        <String, Object>{},
        serverError: <String>{'/tasks/counts'},
      );
      final ApiClient client = _client(adapter);
      await expectLater(client.activeTaskCount(), throwsA(anything));
      expect(adapter.paths, <String>['/tasks/counts']);
    });
  });

  group('shell wiring (source)', () {
    test('main uses lazy keep-alive + counts + throttle', () {
      final String main = File('lib/main.dart').readAsStringSync();
      expect(main, contains('LazyKeepAliveStack('));
      expect(main, contains('api.activeTaskCount()'));
      expect(main, contains('_navBadgeThrottle.tryAcquire'));
      expect(main, contains('shouldFetchPendingList('));
      // The old serial full-list badge path is gone from the shell.
      expect(main, isNot(contains('await api.listTasks()')));
    });
  });
}

class _CounterPage extends StatefulWidget {
  const _CounterPage({required this.label});
  final String label;
  @override
  State<_CounterPage> createState() => _CounterPageState();
}

class _CounterPageState extends State<_CounterPage> {
  int _n = 0;
  @override
  Widget build(BuildContext context) => TextButton(
        onPressed: () => setState(() => _n++),
        child: Text('${widget.label}:$_n'),
      );
}

class _RoutingAdapter implements HttpClientAdapter {
  _RoutingAdapter(this.bodies,
      {this.notFound = const <String>{}, this.serverError = const <String>{}});

  final Map<String, Object> bodies;
  final Set<String> notFound;
  final Set<String> serverError;
  final List<String> paths = <String>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    paths.add(options.path);
    final int status = notFound.contains(options.path)
        ? 404
        : serverError.contains(options.path)
            ? 500
            : 200;
    return ResponseBody.fromString(
      jsonEncode(bodies[options.path] ?? <String, dynamic>{'detail': 'x'}),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

class _Auth extends AuthStore {
  @override
  Future<String> readHubUrl() async => 'https://hub.example';
  @override
  Future<String?> readTenantKey() async => 'test-key';
}

ApiClient _client(_RoutingAdapter adapter) {
  final Dio dio = Dio()..httpClientAdapter = adapter;
  return ApiClient(
    authStore: _Auth(),
    dio: dio,
    retryDelays: const <Duration>[Duration.zero, Duration.zero],
  );
}
