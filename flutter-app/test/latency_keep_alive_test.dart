import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/files_page.dart';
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
          '/tasks?limit=200': <dynamic>[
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
      expect(adapter.paths, <String>['/tasks/counts', '/tasks?limit=200']);
      client.invalidateGetCache();
      expect(await client.activeTaskCount(), 2);
      // No second probe of the missing endpoint.
      expect(adapter.paths, <String>['/tasks/counts', '/tasks?limit=200', '/tasks?limit=200']);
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


  group('B-FRESH visit generation', () {
    testWidgets(
        'switch away and back reloads once, state kept, same-gen rebuild does not',
        (WidgetTester tester) async {
      final List<int> loads = <int>[0, 0];
      Widget host(int index, int gen0, int gen1) => MaterialApp(
            home: LazyKeepAliveStack(
              index: index,
              builders: <Widget Function()>[
                () => _GenPage(
                    label: 'p0',
                    visitGeneration: gen0,
                    onLoad: () => loads[0]++),
                () => _GenPage(
                    label: 'p1',
                    visitGeneration: gen1,
                    onLoad: () => loads[1]++),
              ],
            ),
          );

      await tester.pumpWidget(host(0, 0, 0));
      expect(loads, <int>[1, 0]); // first visit: initState load only
      await tester.tap(find.text('p0:0'));
      await tester.pump();
      expect(find.text('p0:1'), findsOneWidget);

      // Same generation rebuild: no reload.
      await tester.pumpWidget(host(0, 0, 0));
      expect(loads, <int>[1, 0]);

      // Switch away: p1 first visit loads once, p0 untouched.
      await tester.pumpWidget(host(1, 0, 1));
      expect(loads, <int>[1, 1]);

      // Switch back with bumped generation: exactly one silent
      // reload, counter state retained.
      await tester.pumpWidget(host(0, 1, 1));
      expect(loads, <int>[2, 1]);
      expect(find.text('p0:1'), findsOneWidget);

      await tester.pumpWidget(host(0, 1, 1));
      expect(loads, <int>[2, 1]);
    });

    testWidgets(
        'FilesPage revisit silently reloads, old list stays, no spinner',
        (WidgetTester tester) async {
      final _FakeFilesApi client = _FakeFilesApi();
      Widget host(int gen) => ProviderScope(
            overrides: <Override>[
              apiClientProvider.overrideWithValue(client),
            ],
            child: MaterialApp(
              home: Scaffold(body: FilesPage(visitGeneration: gen)),
            ),
          );

      await tester.pumpWidget(host(0));
      await tester.pump();
      await tester.pump();
      expect(client.calls, 1);
      expect(find.text('old.txt'), findsOneWidget);

      // Revisit: generation bump starts one silent reload; while it
      // is in flight the old list remains and nothing spins.
      client.snapshot = const SharedFilesSnapshot(
        files: <SharedFile>[
          SharedFile(fileId: 'f-2', name: 'new.txt', size: 3),
        ],
        fileCount: 1,
        totalBytes: 3,
      );
      client.gate = Completer<void>();
      await tester.pumpWidget(host(1));
      await tester.pump();
      expect(client.calls, 2);
      expect(find.text('old.txt'), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsNothing);

      client.gate!.complete();
      client.gate = null;
      await tester.pump();
      await tester.pump();
      expect(find.text('new.txt'), findsOneWidget);
      expect(find.text('old.txt'), findsNothing);

      // Same generation rebuild does not reload again.
      await tester.pumpWidget(host(1));
      await tester.pump();
      expect(client.calls, 2);
    });

    test('all seven no-SSE pages wired for silent revisit reload', () {
      const Map<String, String> pages = <String, String>{
        'lib/pages/skillpedia_page.dart': '_load(silent: true)',
        'lib/pages/files_page.dart': '_load(silent: true)',
        'lib/pages/memory_page.dart': '_load(silent: true)',
        'lib/pages/workflows_page.dart': '_load(silent: true)',
        'lib/pages/budget_page.dart': '_load(silent: true)',
        'lib/pages/secrets_page.dart': '_load(silent: true)',
        'lib/pages/connectors_page.dart':
            '_fetchConnectors(showLoading: false)',
      };
      pages.forEach((String path, String call) {
        final String src = File(path).readAsStringSync();
        expect(src, contains('this.visitGeneration = 0'), reason: path);
        expect(
            src,
            contains(
                'oldWidget.visitGeneration != widget.visitGeneration'),
            reason: path);
        expect(src, contains('unawaited($call)'), reason: path);
      });
      final String hubs =
          File('lib/pages/workspace_hubs.dart').readAsStringSync();
      for (final String page in <String>[
        'WorkflowsPage',
        'FilesPage',
        'MemoryPage',
        'ConnectorsPage',
        'BudgetPage',
        'SecretsPage',
      ]) {
        expect(
            hubs, contains('$page(visitGeneration: widget.visitGeneration)'),
            reason: page);
      }
      final String main = File('lib/main.dart').readAsStringSync();
      expect(main, contains('_visitGenerations[index]++'));
      expect(main,
          contains('SkillpediaPage(visitGeneration: _visitGenerations[3])'));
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

class _GenPage extends StatefulWidget {
  const _GenPage(
      {required this.label,
      required this.visitGeneration,
      required this.onLoad});
  final String label;
  final int visitGeneration;
  final VoidCallback onLoad;
  @override
  State<_GenPage> createState() => _GenPageState();
}

class _GenPageState extends State<_GenPage> {
  int _n = 0;
  @override
  void initState() {
    super.initState();
    widget.onLoad();
  }

  @override
  void didUpdateWidget(_GenPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.visitGeneration != widget.visitGeneration) {
      widget.onLoad();
    }
  }

  @override
  Widget build(BuildContext context) => TextButton(
        onPressed: () => setState(() => _n++),
        child: Text('${widget.label}:$_n'),
      );
}

class _FakeFilesApi extends ApiClient {
  _FakeFilesApi() : super(authStore: AuthStore());

  int calls = 0;
  Completer<void>? gate;
  SharedFilesSnapshot snapshot = const SharedFilesSnapshot(
    files: <SharedFile>[
      SharedFile(fileId: 'f-1', name: 'old.txt', size: 3),
    ],
    fileCount: 1,
    totalBytes: 3,
  );

  @override
  Future<SharedFilesSnapshot> listSharedFiles({String? projectId}) async {
    calls++;
    final Completer<void>? g = gate;
    if (g != null) await g.future;
    return snapshot;
  }
}
