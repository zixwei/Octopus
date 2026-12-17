import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/skillpedia_page.dart';

/// 假 Hub 技能接口: 只顶替 /skills/* 三个方法, 记录搜索参数。
class _FakeSkillApiClient extends ApiClient {
  _FakeSkillApiClient() : super(authStore: AuthStore());

  SkillIndexStatus status = const SkillIndexStatus(count: 2);
  SkillSearchResult searchResult = const SkillSearchResult(
    total: 2,
    results: <SkillEntry>[
      SkillEntry(
        slug: 'video-editing',
        name: 'Video Editing',
        description: '剪视频的技能',
        category: 'video',
        tags: <String>['ffmpeg'],
        risk: 'unreviewed',
        stars: 42,
      ),
      SkillEntry(
        slug: 'stock-options',
        name: 'Stock Options',
        description: '期权技能',
        category: 'finance',
        risk: 'high',
        dangerous: true,
      ),
    ],
    index: SkillIndexStatus(count: 2),
  );
  SkillDetail detail = const SkillDetail(
    skill: SkillEntry(
      slug: 'video-editing',
      name: 'Video Editing',
      risk: 'unreviewed',
      stars: 42,
    ),
    content: '# Video Editing\n\n全文内容在这里。',
  );

  int installCalls = 0;
  bool? lastAllAgents;
  bool? lastAck;
  String? lastInstallSlug;

  Object? statusError;
  Object? searchError;
  Object? detailError;
  Completer<SkillSearchResult>? searchGate;

  String? lastQuery;
  String? lastCategory;
  String? lastSlug;
  int searchCalls = 0;

  SkillIndexStatus checkStatus = const SkillIndexStatus(count: 2);
  SkillIndexStatus refreshStatus = const SkillIndexStatus(count: 2);
  Object? refreshError;
  int checkCalls = 0;
  int refreshCalls = 0;

  @override
  Future<SkillIndexStatus> getSkillpediaStatus({bool check = false}) async {
    if (check) {
      checkCalls++;
      return checkStatus;
    }
    if (statusError != null) throw statusError!;
    return status;
  }

  @override
  Future<SkillIndexStatus> refreshSkillpedia() async {
    refreshCalls++;
    if (refreshError != null) throw refreshError!;
    return refreshStatus;
  }

  @override
  Future<SkillSearchResult> searchSkills({
    String query = '',
    String? category,
    int limit = 30,
  }) async {
    searchCalls++;
    lastQuery = query;
    lastCategory = category;
    if (searchGate != null) return searchGate!.future;
    if (searchError != null) throw searchError!;
    return searchResult;
  }

  @override
  Future<SkillDetail> getSkill(String slug) async {
    lastSlug = slug;
    if (detailError != null) throw detailError!;
    return detail;
  }

  @override
  Future<List<SkillInstallRecord>> installSkill(
    String slug, {
    String? agentId,
    bool allAgents = false,
    bool acknowledgeRisk = false,
  }) async {
    installCalls++;
    lastInstallSlug = slug;
    lastAllAgents = allAgents;
    lastAck = acknowledgeRisk;
    return const <SkillInstallRecord>[
      SkillInstallRecord(agentId: 'agent-a', slug: 'video-editing'),
      SkillInstallRecord(agentId: 'agent-b', slug: 'video-editing'),
    ];
  }
}

Widget _wrap(_FakeSkillApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    child: const MaterialApp(home: Scaffold(body: SkillpediaPage())),
  );
}

void main() {
  group('模型解析 (Hub /skills/* 形状)', () {
    test('search 响应: 条目/总数/index 状态', () {
      final SkillSearchResult r = SkillSearchResult.fromJson(
        <String, dynamic>{
          'query': 'ffmpeg',
          'category': 'video',
          'total': 1,
          'results': <dynamic>[
            <String, dynamic>{
              'slug': 'video-editing',
              'name': 'Video Editing',
              'description': '剪视频',
              'category': 'video',
              'tags': <dynamic>['ffmpeg', 'cut'],
              'score': 40,
              'risk': 'high',
              'stars': 42,
              'dangerous': true,
            },
            <String, dynamic>{'slug': ''}, // 无 slug 的坏条目丢掉
          ],
          'index': <String, dynamic>{'count': 1234, 'stale': true},
        },
      );
      expect(r.total, 1);
      expect(r.results.single.slug, 'video-editing');
      expect(r.results.single.tags, <String>['ffmpeg', 'cut']);
      expect(r.results.single.stars, 42);
      expect(r.results.single.dangerous, isTrue);
      expect(skillStarsText(r.results.single), contains('42'));
      expect(skillRiskText(r.results.single), contains('风险: 高'));
      // 无星标数据明说暂无, 不显示 0
      expect(skillStarsText(const SkillEntry(slug: 'x')), contains('暂无'));
      expect(skillStarsNotice, contains('不是安全信号'));
      expect(r.index.count, 1234);
      expect(r.index.stale, isTrue);
    });

    test('全文响应: content/stale/notice, 缺字段不崩', () {
      final SkillDetail d = SkillDetail.fromJson(<String, dynamic>{
        'skill': <String, dynamic>{'slug': 'a-skill'},
        'content': '# A',
        'stale': true,
        'notice': '社区资料, 核对后再用',
        'index': <String, dynamic>{'count': 3, 'stale': false},
      });
      expect(d.skill.displayName, 'a-skill');
      expect(d.content, '# A');
      expect(d.stale, isTrue);
      expect(d.notice, contains('核对'));
      expect(SkillDetail.fromJson(<String, dynamic>{}).content, '');
    });

    test('大白话: 状态与失败都不甩术语/英文报错', () {
      expect(skillpediaStatusText(const SkillIndexStatus(count: 5)),
          contains('共 5 个技能'));
      expect(
        skillpediaStatusText(
            const SkillIndexStatus(count: 5, stale: true)),
        contains('旧清单'),
      );
      expect(
        skillpediaErrorText(const ApiException(
            statusCode: 502, message: 'cannot fetch skillpedia index')),
        contains('暂时连不上'),
      );
      expect(
        skillpediaErrorText(
            const ApiException(statusCode: 401, message: 'unauthorized')),
        contains('没权限'),
      );
      expect(
        skillpediaErrorText(
            const ApiException(statusCode: 404, message: 'not found')),
        contains('找不到了'),
      );
      expect(skillpediaErrorText(ApiException.timeout()), contains('等太久'));
      expect(skillpediaErrorText(Exception('boom')), contains('重试'));
    });
  });

  testWidgets('加载中 -> 列表 + 状态, 点开在程序内看全文',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..searchGate = Completer<SkillSearchResult>();
    await tester.pumpWidget(_wrap(client));
    await tester.pump();
    expect(find.textContaining('正在打开技能库'), findsOneWidget);

    client.searchGate!.complete(client.searchResult);
    client.searchGate = null;
    await tester.pumpAndSettle();

    expect(find.text('Skillpedia'), findsOneWidget);
    expect(find.textContaining('共 2 个技能'), findsOneWidget);
    expect(find.text('Video Editing'), findsOneWidget);
    expect(find.text('Stock Options'), findsOneWidget);
    expect(find.textContaining('找到 2 个技能'), findsOneWidget);

    await tester.tap(find.text('Video Editing'));
    await tester.pumpAndSettle();
    expect(client.lastSlug, 'video-editing');
    expect(find.textContaining('全文内容在这里'), findsOneWidget);
  });

  testWidgets('关键词 + 分类搜索把参数传给 Hub',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();

    await tester.enterText(
        find.widgetWithText(TextField, '关键词'), 'ffmpeg');
    await tester.enterText(
        find.widgetWithText(TextField, '分类 (不填 = 全部)'), 'video');
    await tester.tap(find.text('搜索'));
    await tester.pumpAndSettle();
    expect(client.lastQuery, 'ffmpeg');
    expect(client.lastCategory, 'video');

    // 点分类标签也按分类搜。
    await tester.tap(find.widgetWithText(ActionChip, 'finance'));
    await tester.pumpAndSettle();
    expect(client.lastCategory, 'finance');
  });

  testWidgets('空结果给大白话提示', (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..searchResult = const SkillSearchResult(
        total: 0,
        results: <SkillEntry>[],
        index: SkillIndexStatus(count: 2),
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.textContaining('没找到这样的技能'), findsOneWidget);
  });

  testWidgets('失败给大白话 + 重试能恢复', (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..statusError =
          const ApiException(statusCode: 502, message: 'cannot fetch')
      ..searchError =
          const ApiException(statusCode: 502, message: 'cannot fetch');
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.textContaining('技能库暂时连不上'), findsOneWidget);
    expect(find.textContaining('cannot fetch'), findsNothing);

    client.statusError = null;
    client.searchError = null;
    await tester.tap(find.text('重试'));
    await tester.pumpAndSettle();
    expect(find.text('Video Editing'), findsOneWidget);
  });

  testWidgets('旧清单 (stale) 明说不是最新, 列表照常看',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..status = const SkillIndexStatus(count: 2, stale: true)
      ..checkStatus = const SkillIndexStatus(count: 2, stale: true)
      ..searchResult = const SkillSearchResult(
        total: 1,
        results: <SkillEntry>[
          SkillEntry(slug: 'video-editing', name: 'Video Editing'),
        ],
        index: SkillIndexStatus(count: 2, stale: true),
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.textContaining('现在看的是旧清单'), findsWidgets);
    expect(find.text('Video Editing'), findsOneWidget);
  });

  testWidgets('全文旧版本 / 全文失败都在页内说明',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..detail = const SkillDetail(
        skill: SkillEntry(slug: 'video-editing', name: 'Video Editing'),
        content: '# 旧全文',
        stale: true,
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Video Editing'));
    await tester.pumpAndSettle();
    expect(find.textContaining('旧版本'), findsOneWidget);
    expect(find.textContaining('旧全文'), findsOneWidget);

    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    client.detailError =
        const ApiException(statusCode: 404, message: 'skill not in index');
    await tester.tap(find.text('Video Editing'));
    await tester.pumpAndSettle();
    expect(find.textContaining('这个技能找不到了'), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);
  });

  testWidgets('打开页面自动查新, 有新清单悄悄刷新列表',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..checkStatus = const SkillIndexStatus(
        count: 3,
        generatedAt: '2026-12-13T00:00:00Z',
        updated: true,
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(client.checkCalls, 1);
    expect(client.searchCalls, greaterThanOrEqualTo(2));
    expect(find.textContaining('共 3 个技能'), findsOneWidget);
    expect(find.textContaining('清单更新于'), findsOneWidget);
  });

  testWidgets('手动刷新失败保留旧列表并中文提示',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..refreshError =
          const ApiException(statusCode: 502, message: 'cannot fetch');
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.refresh));
    await tester.pumpAndSettle();
    expect(client.refreshCalls, 1);
    expect(find.textContaining('刷新失败, 先用旧清单'), findsOneWidget);
    expect(find.text('Video Editing'), findsOneWidget);
  });

  testWidgets('列表看星标与风险, 详情一键装到全舰队',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient();
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    expect(find.textContaining('星标 42'), findsOneWidget);
    expect(find.textContaining('星标: 暂无数据'), findsOneWidget);
    expect(find.textContaining('风险: 高'), findsOneWidget);
    expect(find.textContaining('不是安全信号'), findsWidgets);

    await tester.tap(find.text('Video Editing'));
    await tester.pumpAndSettle();
    expect(find.text('一键装到全舰队'), findsOneWidget);
    await tester.tap(find.text('一键装到全舰队'));
    await tester.pumpAndSettle();
    expect(find.textContaining('装到全舰队: Video Editing'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, '装到全舰队'));
    await tester.pumpAndSettle();
    expect(client.installCalls, 1);
    expect(client.lastInstallSlug, 'video-editing');
    expect(client.lastAllAgents, isTrue);
    expect(client.lastAck, isFalse);
    expect(find.textContaining('已装到 2 个 agent'), findsOneWidget);
  });

  testWidgets('危险技能安装须勾选确认才放行',
      (WidgetTester tester) async {
    final _FakeSkillApiClient client = _FakeSkillApiClient()
      ..detail = const SkillDetail(
        skill: SkillEntry(
          slug: 'stock-options',
          name: 'Stock Options',
          risk: 'high',
          stars: 9999,
          dangerous: true,
        ),
        content: '# Stock Options',
      );
    await tester.pumpWidget(_wrap(client));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Stock Options'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('一键装到全舰队'));
    await tester.pumpAndSettle();
    expect(find.textContaining('危险等级技能, 默认拦截'), findsOneWidget);
    // 未勾选: 确认按钮禁用, 点了也不装
    final FilledButton confirm = tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, '装到全舰队'),
    );
    expect(confirm.onPressed, isNull);
    await tester.tap(find.text('我看过风险, 仍然安装'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, '装到全舰队'));
    await tester.pumpAndSettle();
    expect(client.installCalls, 1);
    expect(client.lastAck, isTrue);
  });
}
