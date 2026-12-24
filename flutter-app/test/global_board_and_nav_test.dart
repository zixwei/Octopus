import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/vendor_logos.dart' show VendorAvatar;
import 'package:octopus/pages/files_page.dart';
import 'package:octopus/pages/global_board_pane.dart';
import 'package:octopus/pages/memory_page.dart';
import 'package:octopus/pages/project_dialog.dart';
import 'package:octopus/pages/secrets_page.dart';
import 'package:octopus/pages/workspace_hubs.dart';
import 'package:octopus/theme/app_theme.dart';

class _FakeBoardApiClient extends ApiClient {
  _FakeBoardApiClient({this.notFound = false}) : super(authStore: AuthStore());

  final bool notFound;
  final List<BlackboardPost> posts = <BlackboardPost>[
    const BlackboardPost(
      postId: 'bb-1',
      author: 'owner',
      title: '派单门禁红线',
      content: '任何 @点名 唤醒都必须经过派单门禁校验。',
      kind: 'rule',
      pinned: true,
    ),
    const BlackboardPost(
      postId: 'bb-2',
      author: 'guse',
      title: '',
      content: '@muse 请跟进 Windows 三栏布局。',
      kind: 'task_notice',
      mentions: <String>['muse'],
    ),
  ];

  int pinCalls = 0;
  int createCalls = 0;
  String? lastCreatedKind;
  String? lastListProjectId;
  String? lastPostProjectId;

  // Mirrors server VALID_KINDS in fleet-kit/app/blackboard.py.
  static const Set<String> validKinds = <String>{
    'fact',
    'task_notice',
    'rule',
    'handoff_note',
  };

  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async => const <ProjectItem>[];

  @override
  Future<BlackboardData> listBlackboard({
    int limit = 30,
    bool pinnedOnly = false,
    String? projectId,
  }) async {
    lastListProjectId = projectId;
    if (notFound) {
      throw ApiException.fromStatusCode(
        statusCode: 404,
        code: 'not_found',
        backendMessage: 'Not Found',
      );
    }
    final List<BlackboardPost> consensus =
        posts.where((BlackboardPost p) => p.kind != 'task_notice').toList();
    final List<BlackboardPost> notices =
        posts.where((BlackboardPost p) => p.kind == 'task_notice').toList();
    return BlackboardData(
      posts: List<BlackboardPost>.from(posts),
      consensusProgress: consensus,
      taskNotices: notices,
      count: posts.length,
    );
  }

  @override
  Future<Map<String, dynamic>> createBlackboardPost({
    String title = '',
    required String content,
    String kind = 'fact',
    List<String> mentions = const <String>[],
    bool pinned = false,
    String? taskId,
    String? projectId,
    bool notifyMentioned = true,
    String? clientIdempotencyKey,
  }) async {
    if (!validKinds.contains(kind)) {
      throw ApiException.fromStatusCode(
        statusCode: 400,
        code: 'invalid_kind',
        backendMessage: 'kind must be one of ${validKinds.join(', ')}',
      );
    }
    createCalls++;
    lastCreatedKind = kind;
    lastPostProjectId = projectId;
    final BlackboardPost created = BlackboardPost(
      postId: 'bb-new-$createCalls',
      author: 'owner',
      title: title,
      content: content,
      kind: kind,
      mentions: mentions,
      pinned: pinned,
      projectId: projectId ?? '',
    );
    posts.insert(0, created);
    return <String, dynamic>{'post_id': created.postId};
  }

  @override
  Future<BlackboardPost> pinBlackboardPost(
    String postId, {
    required bool pinned,
  }) async {
    pinCalls++;
    final int idx = posts.indexWhere((BlackboardPost p) => p.postId == postId);
    final BlackboardPost old = posts[idx];
    final BlackboardPost updated = BlackboardPost(
      postId: old.postId,
      author: old.author,
      title: old.title,
      content: old.content,
      kind: old.kind,
      mentions: old.mentions,
      pinned: pinned,
    );
    posts[idx] = updated;
    return updated;
  }

  @override
  Future<List<WorkflowTemplate>> listWorkflows() async =>
      const <WorkflowTemplate>[];

  @override
  Future<List<WorkflowRun>> listWorkflowRuns() async => const <WorkflowRun>[];

  @override
  Future<SharedFilesSnapshot> listSharedFiles({String? projectId}) async =>
      const SharedFilesSnapshot();

  @override
  Future<List<MemoryEntry>> listMemories({
    String layer = '',
    String query = '',
    bool includeArchived = false,
  }) async =>
      const <MemoryEntry>[];

  @override
  Future<List<Connector>> listConnectors() async => const <Connector>[];

  @override
  Future<BudgetSummary> getBudgetSummary(String tenantId) async =>
      const BudgetSummary(
        tenantId: 'demo-tenant',
        usageCents: 1200,
        limitCents: 10000,
        remainingCents: 8800,
      );

  @override
  Future<Map<String, dynamic>> getCostSummary() async =>
      const <String, dynamic>{'agents': <dynamic>[]};

  @override
  Future<Map<String, dynamic>> getQuota() async =>
      const <String, dynamic>{'agents': <dynamic>[]};

  @override
  Future<List<SecretEntry>> listSecrets() async => const <SecretEntry>[];

  @override
  Future<List<Agent>> listAgents() async => const <Agent>[];
}

Widget _wrap(Widget child, ApiClient api) {
  return ProviderScope(
    overrides: <Override>[apiClientProvider.overrideWithValue(api)],
    child: MaterialApp(
      theme: AppTheme.dark,
      home: Scaffold(body: child),
    ),
  );
}

void main() {
  test('BlackboardData parses two-zone sections response', () {
    final BlackboardData data = BlackboardData.fromJson(<String, dynamic>{
      'count': 2,
      'posts': <Map<String, dynamic>>[
        <String, dynamic>{
          'post_id': 'p1',
          'author': 'owner',
          'title': '规范',
          'content': '保持零删减',
          'kind': 'rule',
          'pinned': true,
        },
        <String, dynamic>{
          'post_id': 'p2',
          'author': 'muse',
          'title': '',
          'content': '@guse 复审',
          'kind': 'task_notice',
          'mentions': <String>['guse'],
        },
      ],
      'sections': <String, dynamic>{
        'consensus_progress': <Map<String, dynamic>>[
          <String, dynamic>{
            'post_id': 'p1',
            'author': 'owner',
            'title': '规范',
            'content': '保持零删减',
            'kind': 'rule',
            'pinned': true,
          },
        ],
        'task_board': <Map<String, dynamic>>[
          <String, dynamic>{
            'post_id': 'p2',
            'author': 'muse',
            'title': '',
            'content': '@guse 复审',
            'kind': 'task_notice',
            'mentions': <String>['guse'],
          },
        ],
      },
    });
    expect(data.consensusProgress.length, 1);
    expect(data.consensusProgress.first.kindLabel, '规范');
    expect(
      const BlackboardPost(
        postId: 'p3',
        author: 'xuse',
        title: '',
        content: '交接说明',
        kind: 'handoff_note',
      ).kindLabel,
      '交接',
    );
    expect(data.taskNotices.length, 1);
    expect(data.taskNotices.first.mentions, <String>['guse']);
  });

  testWidgets('GlobalBoardPane renders consensus & task zones and posts',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();
    final List<TaskItem> tasks = <TaskItem>[
      const TaskItem(
        taskId: 't-1',
        agentId: 'muse',
        title: '完成 Windows 16:9 看板抽屉',
        status: 'submitted',
      ),
      const TaskItem(
        taskId: 't-2',
        agentId: 'guse',
        title: '已完成旧任务',
        status: 'completed',
      ),
    ];

    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 320,
        height: 600,
        child: GlobalBoardPane(tasks: tasks, onClose: () {}),
      ),
      api,
    ));
    await tester.pumpAndSettle();

    expect(find.text('全局看板'), findsOneWidget);
    expect(find.text('派单门禁红线'), findsOneWidget);

    await tester.tap(find.byKey(const Key('board-composer-open')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('交接'));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const Key('board-composer-input')),
      '先做好 Windows 桌面端再迁入舰队',
    );
    await tester.tap(find.byKey(const Key('board-composer-submit')));
    await tester.pumpAndSettle();
    expect(api.createCalls, 1);
    expect(api.lastCreatedKind, 'handoff_note');
    expect(_FakeBoardApiClient.validKinds.contains(api.lastCreatedKind),
        isTrue);
    expect(find.text('先做好 Windows 桌面端再迁入舰队'), findsOneWidget);

    await tester.tap(find.byKey(const Key('board-zone-tasks')));
    await tester.pumpAndSettle();
    expect(find.text('完成 Windows 16:9 看板抽屉'), findsOneWidget);
    expect(find.text('已完成旧任务'), findsNothing);
  });

  testWidgets('GlobalBoardPane degrades gracefully on 404 older Hub',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient(notFound: true);
    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 320,
        height: 600,
        child: GlobalBoardPane(tasks: const <TaskItem>[], onClose: () {}),
      ),
      api,
    ));
    await tester.pumpAndSettle();

    expect(find.textContaining('暂不支持全局看板接口'), findsOneWidget);
  });

  testWidgets('TasksHubPage, AssetsHubPage, and AdminHubPage expose all preserved tabs',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();
    await tester.pumpWidget(_wrap(const TasksHubPage(initialTab: 1), api));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('任务'), findsOneWidget);
    expect(find.text('工作流'), findsAtLeastNWidgets(1));

    await tester.pumpWidget(_wrap(const AssetsHubPage(), api));
    // 默认密钥区加载中转圈不 settle, 定时 pump。
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('密钥'), findsAtLeastNWidgets(1));
    expect(find.text('文件'), findsAtLeastNWidgets(1));
    expect(find.text('记忆'), findsOneWidget);
    expect(find.text('工作流'), findsNothing);

    await tester.pumpWidget(_wrap(const AdminHubPage(), api));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('连接器'), findsAtLeastNWidgets(1));
    expect(find.text('工具'), findsNothing);
    // 预算已迁账本一级入口概览, 连接器页不再有预算页签。
    expect(find.text('预算'), findsNothing);
    expect(find.text('密钥库'), findsNothing);
  });

  testWidgets('AssetsHubPage initialTab maps 0=secrets 1=files 2=memory (#398 B-1)',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();

    await tester.pumpWidget(_wrap(const AssetsHubPage(initialTab: 0), api));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.byType(SecretsPage), findsOneWidget);
    expect(find.byType(FilesPage), findsNothing);
    expect(find.byType(MemoryPage), findsNothing);

    await tester.pumpWidget(_wrap(const AssetsHubPage(initialTab: 1), api));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.byType(FilesPage), findsOneWidget);
    expect(find.byType(SecretsPage), findsNothing);
    expect(find.byType(MemoryPage), findsNothing);

    await tester.pumpWidget(_wrap(const AssetsHubPage(initialTab: 2), api));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.byType(MemoryPage), findsOneWidget);
    expect(find.byType(SecretsPage), findsNothing);
    expect(find.byType(FilesPage), findsNothing);
  });

  test('ProjectItem.fromJson parses members and metadata', () {
    final ProjectItem proj = ProjectItem.fromJson(<String, dynamic>{
      'project_id': 'proj-oct',
      'name': 'Octopus 更新维护',
      'description': '舰队协同中心迭代',
      'member_agent_ids': <String>['guse', 'muse', 'xuse'],
      'member_count': 3,
      'sort_order': 2,
    });
    expect(proj.projectId, 'proj-oct');
    expect(proj.name, 'Octopus 更新维护');
    expect(proj.memberAgentIds, <String>['guse', 'muse', 'xuse']);
    expect(proj.sortOrder, 2);
  });

  testWidgets('GlobalBoardPane scopes queries, posts, and tasks to project',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();
    const ProjectItem ypp = ProjectItem(
      projectId: 'proj-ypp',
      name: 'YPP 项目',
      memberAgentIds: <String>['guse'],
    );
    final List<TaskItem> tasks = <TaskItem>[
      const TaskItem(
        taskId: 't-ypp',
        agentId: 'guse',
        title: 'YPP 专属任务',
        status: 'submitted',
        projectId: 'proj-ypp',
      ),
      const TaskItem(
        taskId: 't-oct',
        agentId: 'muse',
        title: 'Octopus 专属任务',
        status: 'submitted',
        projectId: 'proj-oct',
      ),
    ];

    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 320,
        height: 600,
        child: GlobalBoardPane(
          tasks: tasks,
          project: ypp,
          projectAgents: const <Agent>[
            Agent(agentId: 'guse', name: 'guse', presence: 'online'),
          ],
          onClose: () {},
        ),
      ),
      api,
    ));
    await tester.pumpAndSettle();

    expect(find.text('项目看板 · YPP 项目'), findsOneWidget);
    expect(api.lastListProjectId, 'proj-ypp');

    await tester.tap(find.byKey(const Key('board-composer-open')));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const Key('board-composer-input')),
      'YPP 本周聚焦内容上线',
    );
    await tester.tap(find.byKey(const Key('board-composer-submit')));
    await tester.pumpAndSettle();
    expect(api.lastPostProjectId, 'proj-ypp');

    await tester.tap(find.byKey(const Key('board-zone-tasks')));
    await tester.pumpAndSettle();
    expect(find.text('YPP 专属任务'), findsOneWidget);
    expect(find.text('Octopus 专属任务'), findsNothing);
  });

  testWidgets('GlobalBoardPane 项目看板显示参与成员头像/名字/在线状态 (#zni0y5)',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();
    const ProjectItem proj = ProjectItem(
      projectId: 'proj-oct',
      name: 'Octopus 项目',
      memberAgentIds: <String>['guse', 'wuse'],
    );
    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 360,
        height: 600,
        child: GlobalBoardPane(
          tasks: const <TaskItem>[],
          project: proj,
          projectAgents: const <Agent>[
            // product 为空, 头像只能靠 vendorFor 本地映射出官方 logo。
            Agent(
                agentId: 'guse',
                name: 'guse',
                status: 'Active',
                presenceState: 'online'),
            Agent(
                agentId: 'wuse',
                name: 'wuse',
                status: 'Active',
                presenceState: 'offline'),
            // 心跳在线但已暂停: 单一规则判离线, 不显绿在线。
            Agent(
                agentId: 'susp',
                name: 'susp',
                status: 'Suspended',
                presenceState: 'online'),
            Agent(
                agentId: 'pend',
                name: 'pend',
                status: 'Pending',
                presenceState: 'online'),
            Agent(
                agentId: 'lease',
                name: 'lease',
                status: 'Active',
                presenceState: 'lease_expired'),
            // 旧 Hub 只有 legacy presence。
            Agent(
                agentId: 'legacy',
                name: 'legacy',
                status: 'Active',
                presence: 'offline'),
            Agent(
                agentId:
                    'verylongmembernamethatmightoverflowthenarrowboard',
                name: 'verylongmembernamethatmightoverflowthenarrowboard',
                status: 'Active',
                presenceState: 'online'),
          ],
          vendorFor: (String id) => id == 'guse' ? 'Muse' : null,
          onClose: () {},
        ),
      ),
      api,
    ));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('project-board-members')), findsOneWidget);
    expect(find.text('guse'), findsOneWidget);
    expect(find.text('wuse'), findsOneWidget);
    // guse + 长名在线; wuse/legacy 离线; 其余各一。
    expect(find.text('在线'), findsNWidgets(2));
    expect(find.text('离线'), findsNWidgets(2));
    expect(find.text('已暂停'), findsOneWidget);
    expect(find.text('还没连上'), findsOneWidget);
    expect(find.text('租约到期'), findsOneWidget);
    // F1: vendorFor 映射的官方 logo 真渲染 (Image), 不是字母圆。
    final Finder guseAvatar = find.ancestor(
        of: find.text('guse'), matching: find.byType(Row));
    expect(
        find.descendant(of: guseAvatar, matching: find.byType(VendorAvatar)),
        findsOneWidget);
    expect(find.descendant(of: guseAvatar, matching: find.byType(Image)),
        findsOneWidget);
    // 长名省略不溢出。
    expect(tester.takeException(), isNull);

    // 无成员时显空态, 不留白。
    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 360,
        height: 600,
        child: GlobalBoardPane(
          tasks: const <TaskItem>[],
          project: proj,
          onClose: () {},
        ),
      ),
      api,
    ));
    await tester.pumpAndSettle();
    expect(find.text('暂无参与成员'), findsOneWidget);
  });

  testWidgets('project rename entry: board pencil and dialog validation',
      (WidgetTester tester) async {
    final _FakeBoardApiClient api = _FakeBoardApiClient();
    const ProjectItem ypp = ProjectItem(
      projectId: 'proj-ypp',
      name: 'YPP项目',
      memberAgentIds: <String>['guse'],
    );
    int renameCalls = 0;
    await tester.pumpWidget(_wrap(
      SizedBox(
        width: 320,
        height: 600,
        child: GlobalBoardPane(
          tasks: const <TaskItem>[],
          project: ypp,
          onRenameProject: () => renameCalls++,
          onClose: () {},
        ),
      ),
      api,
    ));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('project-rename-button')), findsOneWidget);
    await tester.tap(find.byKey(const Key('project-rename-button')));
    expect(renameCalls, 1);

    String? result = 'unset';
    await tester.pumpWidget(_wrap(
      Builder(
        builder: (BuildContext context) => TextButton(
          onPressed: () async {
            result = await showProjectRenameDialog(context, project: ypp);
          },
          child: const Text('open-rename'),
        ),
      ),
      api,
    ));
    await tester.tap(find.text('open-rename'));
    await tester.pumpAndSettle();
    await tester.enterText(
        find.byKey(const Key('project-rename-input')), '   ');
    await tester.tap(find.byKey(const Key('project-rename-save-button')));
    await tester.pumpAndSettle();
    expect(find.text('请输入项目名称'), findsOneWidget);
    await tester.enterText(
        find.byKey(const Key('project-rename-input')), '  YPP 项目  ');
    await tester.tap(find.byKey(const Key('project-rename-save-button')));
    await tester.pumpAndSettle();
    expect(result, 'YPP 项目');
  });
}
