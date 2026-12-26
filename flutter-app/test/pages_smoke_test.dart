import 'dart:async';
import 'dart:convert';

import 'package:octopus/core/agent_sort.dart';
import 'package:octopus/core/api_client.dart';
import 'package:octopus/core/event_stream.dart';
import 'package:octopus/theme/app_theme.dart' show GlassPanel;
import 'package:octopus/main.dart'
    show ConnectCodeNameDialog, SettingsPanel, UpdateService;
import 'package:octopus/core/auth_store.dart';
import 'package:octopus/core/errors.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/vendor_logos.dart';
import 'package:octopus/pages/agents_page.dart';
import 'package:octopus/pages/approvals_page.dart';
import 'package:octopus/pages/budget_page.dart';
import 'package:octopus/pages/connectors_page.dart';
import 'package:octopus/pages/login_page.dart';
import 'package:octopus/pages/task_detail_page.dart';
import 'package:octopus/pages/tasks_page.dart';
import 'package:octopus/pages/workflows_page.dart';
import 'package:flutter/gestures.dart' show kSecondaryButton;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';

class _FakeApiClient extends ApiClient {
  @override
  Future<BootstrapSnapshot> fetchBootstrap() async =>
      const BootstrapSnapshot();

  _FakeApiClient() : super(authStore: AuthStore());

  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      const Agent(
        agentId: 'alice',
        name: 'Alice Agent',
        endpoint: 'http://127.0.0.1:9000',
        capabilities: <String>['tasks', 'messages'],
        status: 'Active',
        presence: 'online',
      ),
    ];
  }

  // 群聊 v0.1: Agents 页会单独拉群聊列表; 这里没有群聊。
  @override
  Future<List<GroupChat>> listGroupChats() async => <GroupChat>[];

  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async => const <ProjectItem>[];

  @override
  Future<BlackboardData> listBlackboard({
    int limit = 30,
    bool pinnedOnly = false,
    String? projectId,
  }) async =>
      const BlackboardData(
        posts: <BlackboardPost>[],
        consensusProgress: <BlackboardPost>[],
        taskNotices: <BlackboardPost>[],
        count: 0,
      );


  @override
  Future<Map<String, dynamic>> getCostSummary() async {
    return <String, dynamic>{
      'agents': <dynamic>[
        <String, dynamic>{
          'agent_id': 'alice',
          'name': 'Alice Agent',
          'hub_measured_cents': 300,
          'self_reported_cents': 100,
          'subscription_fixed_cents': 2000,
          'quota_remaining_cents': 600,
          'avg_cents_per_task': 400,
          'has_quota': true,
          'has_data': true,
          'unit': '美元',
          'product': 'claude',
        },
      ],
    };
  }

  @override
  Future<Map<String, dynamic>> getQuota() async {
    return <String, dynamic>{
      'agents': <dynamic>[
        <String, dynamic>{
          'agent_id': 'alice',
          'quota_remaining_cents': 600,
          'quota_used_cents': 400,
          'quota_period': 'month',
          'can_accept': true,
          'capabilities': <String>['tasks'],
        },
      ],
    };
  }

  @override
  Future<List<Connector>> listConnectors() async {
    return <Connector>[
      const Connector(
        connectorId: 'conn-1',
        vendor: 'test-vendor',
        apiType: 'REST',
        protocolVersion: '1.0',
        sdkVersion: '2.0',
        connectorVersion: '0.1.0',
        authMethod: 'api-key',
        endpoint: 'https://example.invalid/v1',
        testEvidence: 'smoke',
        knownLimits: 'none',
        status: 'Active',
      ),
    ];
  }

  @override
  Future<List<TaskItem>> listTasks({String? groupId}) async {
    return <TaskItem>[
      TaskItem(
        taskId: 'task-1',
        agentId: 'alice',
        title: '测试任务',
        status: 'submitted',
        taskClass: 'REQUIRED',
        createdAt: DateTime.utc(2026, 12, 7, 7, 0),
        updatedAt: DateTime.utc(2026, 12, 7, 7, 0),
      ),
    ];
  }

  @override
  Future<TaskItem> getTask(String id) async {
    return TaskItem(
      taskId: 'task-1',
      agentId: 'alice',
      title: '测试任务',
      status: 'submitted',
      taskClass: 'REQUIRED',
      traceId: 'trace-1',
      createdAt: DateTime.utc(2026, 12, 7, 7, 0),
      updatedAt: DateTime.utc(2026, 12, 7, 7, 0),
    );
  }

  @override
  Future<List<TaskMessage>> listTaskMessages(String taskId) async {
    return <TaskMessage>[
      TaskMessage(
        messageId: 'msg-1',
        taskId: 'task-1',
        senderAgentId: 'console',
        recipientAgentId: 'console',
        eventType: 'task.body',
        payload: const <String, dynamic>{'text': '做这件事'},
        createdAt: DateTime.utc(2026, 12, 7, 7, 0, 10),
      ),
    ];
  }

  @override
  Future<List<ArtifactMeta>> listTaskArtifacts(String taskId) async {
    return <ArtifactMeta>[
      const ArtifactMeta(
        artifactId: 'art-1',
        taskId: 'task-1',
        contentType: 'text/plain',
        totalSize: 12,
        receivedSize: 12,
        chunkCount: 1,
        lastChunkReceived: true,
        status: 'COMPLETED',
      ),
    ];
  }

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async {
    return <Approval>[
      Approval(
        approvalId: 'ap-1',
        operation: 'budget.limit.set',
        target: 'tenant-1',
        status: 'pending',
        requestedBy: 'agent-a',
        createdAt: DateTime.utc(2026, 12, 7, 7, 0),
      ),
    ];
  }

  @override
  Future<BudgetSummary> getBudgetSummary(String tenantId) async {
    return const BudgetSummary(
      tenantId: 'tenant-1',
      usageCents: 1234,
      limitCents: 10000,
      remainingCents: 8766,
    );
  }

  @override
  Future<Map<String, dynamic>> listBudgetEvents(String tenantId) async {
    return <String, dynamic>{
      'tenant_id': 'tenant-1',
      'usage_cents': 1234,
      'limit_cents': 10000,
      'events': <dynamic>[],
    };
  }

  @override
  Future<List<WorkflowTemplate>> listWorkflows() async {
    return <WorkflowTemplate>[
      const WorkflowTemplate(
        workflowId: 'comic-4step',
        name: '4 步漫剧：剧本 -> 分镜 -> 视频 -> 配音',
        version: 1,
        steps: <WorkflowStepDef>[
          WorkflowStepDef(order: 1, name: '剧本', role: 'writer'),
          WorkflowStepDef(order: 2, name: '分镜', role: 'storyboard'),
          WorkflowStepDef(order: 3, name: '视频', role: 'video', paid: true),
          WorkflowStepDef(order: 4, name: '配音', role: 'voice', paid: true),
        ],
      ),
    ];
  }

  @override
  Future<List<WorkflowRun>> listWorkflowRuns() async {
    return <WorkflowRun>[
      const WorkflowRun(
        runId: 'run-1',
        workflowId: 'comic-4step',
        workflowName: '4 步漫剧',
        goal: '做一部关于猫的短片',
        status: 'failed',
        statusReason: '第 2 步「分镜」失败（已试 2 次）：验收未通过',
        currentStepIndex: 1,
        budget: BudgetSummary(
          tenantId: 'tenant-1',
          usageCents: 1234,
          limitCents: 10000,
          remainingCents: 8766,
        ),
        steps: <WorkflowStepRun>[
          WorkflowStepRun(
            order: 1,
            name: '剧本',
            role: 'writer',
            agentId: 'console',
            status: 'passed',
            attempt: 1,
            maxAttempts: 2,
            acceptancePassed: true,
            artifacts: <WorkflowArtifactLink>[
              WorkflowArtifactLink(
                artifactId: 'art-1',
                taskId: 'task-1',
                sha256: '0123456789abcdef0123',
                link: '/tasks/task-1/artifacts/art-1',
              ),
            ],
          ),
          WorkflowStepRun(
            order: 2,
            name: '分镜',
            role: 'storyboard',
            agentId: 'console',
            status: 'failed',
            attempt: 2,
            maxAttempts: 2,
            failureReason: '验收未通过',
            acceptancePassed: false,
          ),
        ],
      ),
    ];
  }
}

/// 第 1 步机械验收已通过、停在等待复核的 run (spec §3 reviewer)。
class _ReviewFakeApiClient extends _FakeApiClient {
  @override
  Future<List<WorkflowRun>> listWorkflowRuns() async {
    return <WorkflowRun>[
      const WorkflowRun(
        runId: 'run-2',
        workflowId: 'pilot-research-produce',
        workflowName: '2 步试点',
        goal: '研究猫',
        status: 'needs_approval',
        statusReason: '第 1 步「研究」机械验收通过，等待复核（复核 Agent rev）',
        currentStepIndex: 0,
        steps: <WorkflowStepRun>[
          WorkflowStepRun(
            order: 1,
            name: '研究',
            role: 'researcher',
            agentId: 'console',
            status: 'awaiting_review',
            attempt: 1,
            maxAttempts: 2,
            reviewerRole: 'reviewer',
            reviewerAgentId: 'rev',
            reviewStatus: 'pending',
          ),
          WorkflowStepRun(
            order: 2,
            name: '产出',
            role: 'producer',
            agentId: 'console',
            status: 'pending',
            maxAttempts: 2,
            reviewerRole: 'reviewer',
            reviewerAgentId: 'rev',
          ),
        ],
      ),
    ];
  }
}

/// 无付费步的模板 (#lc3st2 负例: 卡片与弹窗都不应出现付费提示)。
class _UnpaidFakeApiClient extends _FakeApiClient {
  @override
  Future<List<WorkflowTemplate>> listWorkflows() async {
    return <WorkflowTemplate>[
      const WorkflowTemplate(
        workflowId: 'pilot-research-produce',
        name: '2 步试点：研究 -> 产出',
        version: 1,
        steps: <WorkflowStepDef>[
          WorkflowStepDef(order: 1, name: '研究', role: 'researcher'),
          WorkflowStepDef(order: 2, name: '产出', role: 'producer'),
        ],
      ),
    ];
  }
}

/// P0 任务板: 一个待审任务、一个租约中任务、两行心跳 (一行超时)、一张操作卡。
class _MixedApprovalsFakeApiClient extends _FakeApiClient {
  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async {
    return <Approval>[
      Approval(
        approvalId: 'ap-pending',
        operation: 'budget.limit.set',
        target: 'tenant-1',
        status: 'pending',
        requestedBy: 'agent-a',
        createdAt: DateTime.utc(2026, 12, 7, 7, 0),
      ),
      Approval(
        approvalId: 'ap-granted',
        operation: 'already.granted.op',
        target: 'tenant-1',
        status: 'granted',
        requestedBy: 'agent-a',
        createdAt: DateTime.utc(2026, 12, 7, 6, 0),
      ),
    ];
  }
}

class _FleetFakeApiClient extends _FakeApiClient {
  Map<String, dynamic>? createdFleet;
  String? reviewedTask;
  bool? reviewedAccept;

  @override
  Future<Map<String, dynamic>> createFleetTask({
    required String taskId,
    required String title,
    String? hubTaskId,
    String? assignee,
    String? reviewer,
    String acceptance = '',
  }) async {
    createdFleet = <String, dynamic>{
      'task_id': taskId, 'title': title, 'hub_task_id': hubTaskId,
      'assignee': assignee, 'reviewer': reviewer, 'acceptance': acceptance,
    };
    return <String, dynamic>{'task_id': taskId};
  }

  @override
  Future<Map<String, dynamic>> reviewFleetTask(String taskId, bool accept) async {
    reviewedTask = taskId;
    reviewedAccept = accept;
    return <String, dynamic>{'task_id': taskId};
  }

  @override
  Future<FleetBoard> getFleetBoard() async {
    return FleetBoard.fromJson(<String, dynamic>{
      'tasks': <dynamic>[
        <String, dynamic>{
          'task_id': 'T-042',
          'title': '七工具报告',
          'status': 'in_review',
          'hub_status': 'working',
          'holder': 'researcher',
          'current_attempt': 'T-042#3',
          'snapshot': <String, dynamic>{'goal': 'g', 'blocker': 'none'},
        },
        <String, dynamic>{
          'task_id': 'T-043',
          'title': '迁移表',
          'status': 'in_progress',
          'hub_status': 'working',
          'holder': 'coder',
          'current_attempt': 'T-043#1',
          'lease_expires': DateTime.now()
              .toUtc()
              .add(const Duration(minutes: 45))
              .toIso8601String(),
          'lease_minutes': 60,
          'snapshot': <String, dynamic>{'goal': 'g', 'blocker': 'Q-007'},
        },
        <String, dynamic>{
          'task_id': 'T-044',
          'title': '交接卡',
          'status': 'pending_handoff',
          'status_label': '待接手',
          'assignee': 'wuse',
          'dispatcher': 'user',
          'reviewer': 'muse',
          'snapshot': <String, dynamic>{'goal': 'g', 'blocker': 'none'},
        },
        <String, dynamic>{
          'task_id': 'T-045',
          'title': '待领卡',
          'status': 'open',
          'snapshot': <String, dynamic>{'goal': 'g', 'blocker': 'none'},
        },
      ],
      'heartbeats': <dynamic>[
        <String, dynamic>{
          'role': 'coder',
          'status': 'working',
          'attempt_id': 'T-043#1',
          'overdue': true,
          'progress': '',
        },
        <String, dynamic>{
          'role': 'researcher',
          'status': 'done',
          'overdue': false
        },
      ],
      'action_cards': <dynamic>[
        <String, dynamic>{
          'card_id': 'A-001',
          'approval_id': 'ap-card',
          'kind': 'irreversible',
          'action': 'merge feat/x into main',
          'proposed_by': 'coder',
          'status': 'pending',
        },
      ],
      'in_review': <dynamic>['T-042'],
    });
  }

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async {
    return <Approval>[
      Approval(
        approvalId: 'ap-card',
        operation: 'fleet.action_card',
        target: 'A-001',
        status: 'pending',
        requestedBy: 'coder',
        reason: '[irreversible] merge feat/x into main',
        createdAt: DateTime.utc(2026, 12, 11, 8, 0),
      ),
    ];
  }
}

/// 新建任务弹窗的 Agent 列表走 getList('/agents'): suspended 在前、
/// active 其次、pending 最后, 用来验放行与过滤。
class _SuspendedFakeApiClient extends _FakeApiClient {
  @override
  Future<List<dynamic>> getList(String path,
      {Map<String, dynamic>? queryParameters}) async {
    if (path != '/agents') return <dynamic>[];
    return <dynamic>[
      <String, dynamic>{
        'agent_id': 'sus',
        'name': 'Sus Agent',
        'status': 'Suspended',
      },
      <String, dynamic>{
        'agent_id': 'alice',
        'name': 'Alice Agent',
        'status': 'Active',
      },
      // 种子不进指派下拉。
      <String, dynamic>{
        'agent_id': 'console',
        'name': 'console',
        'status': 'Active',
      },
      <String, dynamic>{
        'agent_id': 'pend',
        'name': 'Pend Agent',
        'status': 'Pending',
      },
    ];
  }
}

/// 只有内嵌 Hub 预置种子 (console/orchestrator/worker), 没有真实成员。
class _SeedOnlyFakeApiClient extends _FakeApiClient {
  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      const Agent(agentId: 'console', name: 'console', status: 'Active'),
      const Agent(
          agentId: 'orchestrator', name: 'orchestrator', status: 'Active'),
      const Agent(agentId: 'worker', name: 'worker', status: 'Active'),
    ];
  }

  @override
  Future<List<TaskItem>> listTasks({String? groupId}) async => <TaskItem>[];

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async => <Approval>[];

  @override
  Future<List<dynamic>> getList(String path,
      {Map<String, dynamic>? queryParameters}) async {
    if (path != '/agents') return <dynamic>[];
    return <dynamic>[
      <String, dynamic>{
        'agent_id': 'console',
        'name': 'console',
        'status': 'Active',
      },
      <String, dynamic>{
        'agent_id': 'orchestrator',
        'name': 'orchestrator',
        'status': 'Active',
      },
      <String, dynamic>{
        'agent_id': 'worker',
        'name': 'worker',
        'status': 'Active',
      },
    ];
  }
}

/// 种子 + 一个真实成员: 只显示真实成员, 计数只算它。
class _SeedPlusMemberFakeApiClient extends _SeedOnlyFakeApiClient {
  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      ...await super.listAgents(),
      const Agent(agentId: 'alice', name: 'Alice Agent', status: 'Active'),
    ];
  }
}

/// 种子-only + 已完成任务: 转交弹窗不得把种子当目标 Agent。
class _SeedOnlyCompletedFakeApiClient extends _SeedOnlyFakeApiClient {
  @override
  Future<TaskItem> getTask(String id) async {
    return TaskItem(
      taskId: 'task-1',
      agentId: 'alice',
      title: '测试任务',
      status: 'completed',
      taskClass: 'REQUIRED',
      createdAt: DateTime.utc(2026, 12, 7, 7, 0),
      updatedAt: DateTime.utc(2026, 12, 7, 7, 0),
    );
  }
}

/// PR #415 B1: 项目外已连接成员 alice, 项目内 bob。
class _ProjectOutsideConnectedFakeApiClient extends _FakeApiClient {
  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      const Agent(agentId: 'alice', name: 'Alice Agent', status: 'Active'),
      const Agent(agentId: 'bob', name: 'Bob Agent', status: 'Active'),
    ];
  }

  @override
  Future<List<ProjectItem>> listProjects({bool includeArchived = false}) async {
    return const <ProjectItem>[
      ProjectItem(
        projectId: 'p1',
        name: 'Proj',
        memberAgentIds: <String>['bob'],
      ),
    ];
  }
}

/// 主聊槽位指向 suspended 成员: 默认选中必须跳过被拦项。
class _FakeVendorStore extends VendorStore {
  @override
  Future<String> readMainSlot() async => 'sus';

  @override
  Future<void> setVendor(String id, String vendor) async {}

  @override
  Future<void> setRole(String id, String role) async {}
}

/// 主聊槽位指向 alice (#bs6lfl 右键菜单测试)。
class _MainAliceVendorStore extends VendorStore {
  @override
  Future<String> readMainSlot() async => 'alice';

  @override
  Future<void> setVendor(String id, String vendor) async {}

  @override
  Future<void> setRole(String id, String role) async {}
}

/// 连接 agent 表单: 捕获 POST /agents 的请求体。
class _ConnectFakeApiClient extends _SeedOnlyFakeApiClient {
  Map<String, dynamic>? lastPostBody;
  String? lastPostPath;

  @override
  Future<Map<String, dynamic>> post(String path,
      {Object? data, bool retryable = false}) async {
    lastPostPath = path;
    lastPostBody = (data as Map).cast<String, dynamic>();
    return <String, dynamic>{'agent_id': lastPostBody!['agent_id']};
  }
}

/// 批准页待接入: 本体未支持成员不得生成连接码 (计数 createConnectCode)。
class _PendingUnsupportedFakeApiClient extends _FakeApiClient {
  int connectCodeCalls = 0;

  @override
  Future<List<Agent>> listAgents() async {
    return <Agent>[
      const Agent(agentId: 'gemini', name: 'Gemini', status: 'Pending'),
      const Agent(
          agentId: 'perplexity', name: 'Perplexity', status: 'Pending'),
      const Agent(
          agentId: 'alice2',
          name: 'Alice Two',
          status: 'Pending',
          product: 'Gemini'),
    ];
  }

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) async => <Approval>[];

  @override
  Future<Map<String, dynamic>> createConnectCode({
    String agentId = '',
    String name = '',
    String vendor = '',
  }) async {
    connectCodeCalls++;
    return <String, dynamic>{'code': 'should-not-happen'};
  }
}

/// 新建连接器: 捕获提交的 payload。
class _CreateConnectorFakeApiClient extends _FakeApiClient {
  Map<String, dynamic>? lastBody;

  @override
  Future<Connector> createConnector(Map<String, dynamic> body) async {
    lastBody = body;
    return Connector(
      connectorId: body['connector_id'] as String,
      vendor: body['vendor'] as String,
      apiType: body['api_type'] as String,
      protocolVersion: body['protocol_version'] as String,
      sdkVersion: body['sdk_version'] as String,
      connectorVersion: body['connector_version'] as String,
      authMethod: body['auth_method'] as String,
      endpoint: body['endpoint'] as String,
      testEvidence: '',
      knownLimits: '',
      status: 'Active',
    );
  }
}

class _FakeAuthStore extends AuthStore {
  @override
  Future<String?> readTenantId() async => 'tenant-1';
}


/// PR #341 B-TEST-R4: SSE 页面接线实测用的假流与计数 client。
/// 事件经页面自己的 listen -> _scheduleRefresh, 断言先失效缓存
/// 再触发刷新重拉, 不是直调 invalidateGetCache。
class _FakeEventStream extends EventStream {
  _FakeEventStream() : super(authStore: AuthStore());

  final StreamController<HubEvent> controller =
      StreamController<HubEvent>.broadcast();

  @override
  Stream<HubEvent> get events => controller.stream;

  @override
  Stream<EventStreamStatus> get status =>
      const Stream<EventStreamStatus>.empty();

  @override
  void connect({List<String>? tasks, int? since}) {}

  @override
  Future<void> dispose() async {
    await controller.close();
  }
}

class _SseCountingApiClient extends _FakeApiClient {
  int invalidateCount = 0;
  int listAgentsCount = 0;
  int listApprovalsCount = 0;

  @override
  void invalidateGetCache() {
    invalidateCount++;
    super.invalidateGetCache();
  }

  @override
  Future<List<Agent>> listAgents() {
    listAgentsCount++;
    return super.listAgents();
  }

  @override
  Future<List<Approval>> listApprovals({String? status, int limit = 200, int offset = 0}) {
    listApprovalsCount++;
    return super.listApprovals();
  }
}

// Agents 页目录变高后底部内容在默认首屏外, 相关测试用高视口一屏看全。
void _tallView(WidgetTester tester) {
  tester.view.physicalSize = const Size(1400, 3000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

Widget _wrap(Widget page, ApiClient client) {
  return ProviderScope(
    overrides: <Override>[
      apiClientProvider.overrideWithValue(client),
    ],
    // 重建后的页面本身不带 Scaffold, 靠主壳 (main.dart) 的 Scaffold 提供
    // Material 祖先; 测试里同样包一层 Scaffold, 否则 TextField 报
    // "No Material widget found"。
    child: MaterialApp(home: Scaffold(body: page)),
  );
}

void main() {
  for (final Size size in <Size>[const Size(1280, 720), const Size(1920, 1080)]) {
    testWidgets('SettingsPanel fits ${size.width}x${size.height} without overflow',
        (WidgetTester tester) async {
      tester.view.physicalSize = size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: <Override>[
            apiClientProvider.overrideWithValue(_SeedOnlyFakeApiClient()),
          ],
          child: MaterialApp(
            home: Scaffold(
              body: SettingsPanel(
                streamStatus: EventStreamStatus.connected,
                streamError: null,
                updates: UpdateService(),
                onRepair: () {},
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull);
      final Size dialog = tester.getSize(find.byType(GlassPanel).first);
      expect(dialog.width, lessThanOrEqualTo(size.width * 0.9 + 1));
      expect(dialog.height, lessThanOrEqualTo(size.height * 0.9 + 1));
      // 底部按钮固定可见, 不被内容顶出屏幕。
      final Rect done = tester.getRect(find.text('完成'));
      expect(done.bottom, lessThanOrEqualTo(size.height));
      // 订阅区不列种子。
      expect(find.text('console'), findsNothing);
    });
  }

  testWidgets('AccountAvatar falls back to letter when image fails',
      (WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: Scaffold(
        body: AccountAvatar(
          initial: 'Z',
          imageUrl: 'https://example.invalid/avatar.png',
        ),
      ),
    ));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Z'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('AccountAvatar shows local cached bytes without network',
      (WidgetTester tester) async {
    // 1x1 透明 PNG。
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: AccountAvatar(initial: 'Z', imageBytes: base64Decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=')),
      ),
    ));
    await tester.pump();
    expect(find.byType(Image), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('AgentsPage renders the agent list', (WidgetTester tester) async {
    _tallView(tester);
    await tester.pumpWidget(_wrap(const AgentsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 默认自动打开首屏会话, 避免中间主版面空置。
    expect(find.text('点左侧成员打开会话'), findsNothing);
    expect(find.textContaining('Alice Agent'), findsAtLeastNWidgets(1));
    // 重建后的成员行只显示名字、角色与四态状态, 不再显示原始 agentId / status /
    // presence / 能力数 (§4.1 四态: Active 且无进行中任务、无待批准 = 空闲)。
    expect(find.textContaining('角色未知'), findsAtLeastNWidgets(1));
    expect(find.text('空闲'), findsAtLeastNWidgets(1));
    // 点击行依然保持打开该成员的会话面板, 显示当前 submitted 任务与消息。
    await tester.tap(find.text('Alice Agent').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('当前任务: 测试任务 · 待处理'), findsOneWidget);
    expect(find.textContaining('做这件事'), findsOneWidget);
  });

  testWidgets('PR #415 B1: 项目外已连接成员打开后切项目/刷新不关面板',
      (WidgetTester tester) async {
    _tallView(tester);
    await tester.pumpWidget(
        _wrap(const AgentsPage(), _ProjectOutsideConnectedFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('Alice Agent').first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('当前任务: 测试任务 · 待处理'), findsOneWidget);
    // 切到 alice 不在成员名单的项目: _ensureDefaultSelection 不得踢掉
    // 已连接成员的已打开会话 (刷新走同一函数)。
    await tester.tap(find.byKey(const Key('project-pill-p1')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('当前任务: 测试任务 · 待处理'), findsOneWidget);
    expect(find.textContaining('Alice Agent'), findsAtLeastNWidgets(1));
  });

  testWidgets('AgentsPage 主聊卡片右键出成员菜单 (#bs6lfl)',
      (WidgetTester tester) async {
    _tallView(tester);
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(_FakeApiClient()),
          vendorStoreProvider.overrideWithValue(_MainAliceVendorStore()),
        ],
        child: const MaterialApp(home: Scaffold(body: AgentsPage())),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 主聊卡片在列表顶部, 第一个 Alice Agent 即主聊槽位; 右键应出与
    // 下方 agent 卡片一致的成员菜单。
    await tester.tap(find.text('Alice Agent').first,
        buttons: kSecondaryButton);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('编辑成员'), findsOneWidget);
    expect(find.text('设为主聊'), findsOneWidget);
    expect(find.text('唤醒方式'), findsOneWidget);
    expect(find.text('标为未读'), findsOneWidget);
  });

  testWidgets('AgentsPage 可连接的 agent 入口: 列出各家, 点开指引可添加成员',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1280, 1000);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const AgentsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 已连接成员照常成员行; 可连接的 agent 默认收起只留入口
    // (主人 2026-12-22), 点开才列各家, 只显示产品名不带公司名。
    expect(find.textContaining('Alice Agent'), findsAtLeastNWidgets(1));
    expect(find.textContaining('可连接的 agent ('), findsOneWidget);
    expect(find.text('Gemini'), findsNothing);
    await tester.tap(
        find.byKey(const ValueKey<String>('connectable-agents-entry')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    for (final String label in <String>[
      'Gemini',
      'Antigravity',
      'Manus',
      'Cue',
      'Grok',
      'Grok Bot',
      'Cursor',
      'Perplexity',
      'Claude',
    ]) {
      await tester.scrollUntilVisible(find.text(label), 120,
          scrollable: find.byType(Scrollable).first);
      expect(find.text(label), findsOneWidget, reason: label);
    }
    expect(find.text('Gemini · Google'), findsNothing);
    expect(find.text('Grok · xAI'), findsNothing);
    // 点开 Gemini 指引: 本体未支持如实标注, 无 API 密钥填入口。
    await tester.scrollUntilVisible(find.text('Gemini'), -120,
        scrollable: find.byType(Scrollable).first);
    await tester.tap(find.text('Gemini'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 Gemini'), findsOneWidget);
    expect(find.textContaining('本体未支持'), findsWidgets);
    expect(find.text('Gemini API 密钥 (可选, 模型能力)'), findsNothing);
    expect(find.text('校验并保存密钥'), findsNothing);
    // 本体未支持: 指引里没有添加成员入口, 不生成连接码 (真机回归)。
    expect(find.widgetWithText(FilledButton, '添加成员'), findsNothing);
    expect(find.textContaining('不生成连接码'), findsWidgets);
    await tester.tap(find.widgetWithText(TextButton, '关闭'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 Gemini'), findsNothing);
    // Perplexity 指引同口径: 本体未支持, 无添加成员/连接码入口。
    await tester.scrollUntilVisible(find.text('Perplexity'), 120,
        scrollable: find.byType(Scrollable).first);
    await tester.tap(find.text('Perplexity'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 Perplexity'), findsOneWidget);
    expect(find.textContaining('本体未支持'), findsWidgets);
    expect(find.widgetWithText(FilledButton, '添加成员'), findsNothing);
    expect(find.textContaining('不生成连接码'), findsWidgets);
    await tester.tap(find.widgetWithText(TextButton, '关闭'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 Perplexity'), findsNothing);
  });

  testWidgets('AgentsPage seed-only shows empty state, no fake members',
      (WidgetTester tester) async {
    _tallView(tester);
    final semantics = tester.ensureSemantics();
    await tester
        .pumpWidget(_wrap(const AgentsPage(), _SeedOnlyFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 种子不冒充成员, 计数为 0, 大圆说未连接, 有添加成员入口。
    expect(find.text('console'), findsNothing);
    expect(find.text('orchestrator'), findsNothing);
    expect(find.text('worker'), findsNothing);
    expect(find.text('muse'), findsNothing);
    expect(find.text('未注册'), findsNothing);
    // 主聊名走 TextEffect 逐字渲染, 整词在 Semantics label 上。
    expect(find.bySemanticsLabel(RegExp('未连接')), findsWidgets);
    expect(find.text('还没有连接 agent'), findsNWidgets(2));
    expect(find.text('0 运行中 · 0 空闲 · 0 等批准 · 0 离线'), findsOneWidget);
    expect(find.text('添加成员'), findsOneWidget);
    semantics.dispose();
  });

  testWidgets('连接 agent: 中文名自动生成 agent_id, 请求不带空 endpoint',
      (WidgetTester tester) async {
    _tallView(tester);
    final _ConnectFakeApiClient client = _ConnectFakeApiClient();
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(client),
          vendorStoreProvider.overrideWithValue(_FakeVendorStore()),
        ],
        child: const MaterialApp(home: Scaffold(body: AgentsPage())),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('添加成员'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('连接 agent'), findsOneWidget);
    expect(find.text('注册成员'), findsNothing);
    // 连接表单不选角色也不选厂商: agent 连上后自报产品。
    expect(find.text('角色'), findsNothing);
    expect(find.text('厂商'), findsNothing);
    expect(find.textContaining('自报产品'), findsOneWidget);
    await tester.enterText(find.byType(TextField).last, '测试');
    await tester.pump();
    // 中文名预览自动生成 agent-<短码>, 不再提示需含字母数字。
    expect(find.textContaining('agent_id: agent-'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, '创建成员并生成连接码'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.lastPostPath, '/agents');
    expect(client.lastPostBody!['name'], '测试');
    expect(client.lastPostBody!['agent_id'], startsWith('agent-'));
    // 回归: 此前传 endpoint: '' 被 Hub min_length=1 拦下报英文 422。
    expect(client.lastPostBody!.containsKey('endpoint'), isFalse);
    expect(find.textContaining('String should have'), findsNothing);
  });

  testWidgets('连接 agent: 种子名本地拦截, 给中文改名提示不发请求',
      (WidgetTester tester) async {
    _tallView(tester);
    final _ConnectFakeApiClient client = _ConnectFakeApiClient();
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(client),
          vendorStoreProvider.overrideWithValue(_FakeVendorStore()),
        ],
        child: const MaterialApp(home: Scaffold(body: AgentsPage())),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('添加成员'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.enterText(find.byType(TextField).last, 'Worker');
    await tester.pump();
    await tester.tap(find.widgetWithText(FilledButton, '创建成员并生成连接码'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('这个名字是系统预留的, 换个名字再连接'), findsOneWidget);
    expect(find.textContaining('already registered'), findsNothing);
    expect(client.lastPostPath, isNull);
  });

  for (final String blockedName in <String>['Gemini', 'Perplexity']) {
    testWidgets('通用注册输入 $blockedName 被堵, 不发请求不生成码',
        (WidgetTester tester) async {
      _tallView(tester);
      final _ConnectFakeApiClient client = _ConnectFakeApiClient();
      await tester.pumpWidget(
        ProviderScope(
          overrides: <Override>[
            apiClientProvider.overrideWithValue(client),
            vendorStoreProvider.overrideWithValue(_FakeVendorStore()),
          ],
          child: const MaterialApp(home: Scaffold(body: AgentsPage())),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      await tester.tap(find.text('添加成员'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.enterText(find.byType(TextField).last, blockedName);
      await tester.pump();
      // slug 命中: 显示不支持说明, 创建成员按钮消失, 无请求发出。
      expect(find.textContaining('本体未支持: 这里不建成员档案'),
          findsOneWidget);
      expect(find.widgetWithText(FilledButton, '创建成员'), findsNothing);
      expect(find.widgetWithText(FilledButton, '创建成员并生成连接码'),
          findsNothing);
      expect(find.widgetWithText(FilledButton, '生成连接码'), findsNothing);
      expect(client.lastPostPath, isNull);
    });
  }

  testWidgets('设置页连接码弹窗: 空名与本体未支持名字都堵, 合法名字放行',
      (WidgetTester tester) async {
    String? result;
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (BuildContext context) => FilledButton(
            onPressed: () async {
              result = await showDialog<String>(
                context: context,
                builder: (_) => const ConnectCodeNameDialog(hint: 'hint'),
              );
            },
            child: const Text('open'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // 空名: 必填提示, 弹窗不关 (堵空名自报)。
    await tester.tap(find.widgetWithText(FilledButton, '生成'));
    await tester.pump();
    expect(find.text('请填写成员名称'), findsOneWidget);
    expect(find.text('连接 agent'), findsOneWidget);
    expect(result, isNull);
    // Gemini / Perplexity: 不支持说明, 弹窗不关。
    for (final String blockedName in <String>['Gemini', 'Perplexity AI']) {
      await tester.enterText(find.byType(TextField), blockedName);
      await tester.pump();
      await tester.tap(find.widgetWithText(FilledButton, '生成'));
      await tester.pump();
      expect(find.text('本体未支持: 这里不建成员档案、不生成连接码'),
          findsOneWidget, reason: blockedName);
      expect(find.text('连接 agent'), findsOneWidget);
      expect(result, isNull);
    }
    // 合法名字放行并返回。
    await tester.enterText(find.byType(TextField), 'xuse');
    await tester.pump();
    await tester.tap(find.widgetWithText(FilledButton, '生成'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(result, 'xuse');
    expect(find.text('连接 agent'), findsNothing);
  });

  testWidgets('批准页待接入本体未支持成员: 说明不支持, 按钮禁用不发码',
      (WidgetTester tester) async {
    _tallView(tester);
    final _PendingUnsupportedFakeApiClient client =
        _PendingUnsupportedFakeApiClient();
    await tester.pumpWidget(_wrap(const ApprovalsPage(), client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.textContaining('成员准入 · Gemini'), findsOneWidget);
    expect(find.textContaining('成员准入 · Perplexity'), findsOneWidget);
    expect(find.textContaining('本体未支持: 这里不建成员档案'),
        findsNWidgets(3));
    final Iterable<FilledButton> buttons = tester
        .widgetList<FilledButton>(
            find.widgetWithText(FilledButton, '生成连接码'));
    expect(buttons.length, 3);
    expect(buttons.every((FilledButton b) => b.onPressed == null), isTrue);
    expect(client.connectCodeCalls, 0);
  });

  testWidgets('AgentsPage hides seeds when a real member exists',
      (WidgetTester tester) async {
    _tallView(tester);
    await tester
        .pumpWidget(_wrap(const AgentsPage(), _SeedPlusMemberFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.textContaining('Alice Agent'), findsAtLeastNWidgets(1));
    expect(find.text('console'), findsNothing);
    expect(find.text('orchestrator'), findsNothing);
    expect(find.text('worker'), findsNothing);
    expect(find.text('0 运行中 · 1 空闲 · 0 等批准 · 0 离线'), findsOneWidget);
    // 添加成员入口不丢 (底部行)。
    expect(find.text('添加成员'), findsOneWidget);
    // muse 2026-12-26 两行头: 计数+排序下拉同一行, 搜索+只看
    // 未读同一行, 无三段式; 主卡紧凑同高保留置顶标记。
    expect(find.byType(SegmentedButton<AgentSortMode>), findsNothing);
    final double countDy =
        tester.getCenter(find.byKey(const Key('agent-count-summary'))).dy;
    final double sortDy =
        tester.getCenter(find.byKey(const Key('agent-sort-dropdown'))).dy;
    expect((sortDy - countDy).abs(), lessThan(20));
    final double searchDy =
        tester.getCenter(find.byKey(const Key('agent-search-field'))).dy;
    final double chipDy =
        tester.getCenter(find.byKey(const Key('only-unread-chip'))).dy;
    expect(searchDy, greaterThan(countDy));
    expect((chipDy - searchDy).abs(), lessThan(24));
    expect(find.byKey(const Key('main-slot-pin')), findsOneWidget);
    expect(
      tester.getSize(find.byKey(const Key('main-slot-card'))).height,
      lessThanOrEqualTo(58),
    );
  });

  testWidgets('ConnectorsPage renders the connector list',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const ConnectorsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('test-vendor'), findsOneWidget);
    expect(find.text('conn-1'), findsOneWidget);
    expect(find.text('REST'), findsOneWidget);
    expect(find.text('新建连接器'), findsOneWidget);
    // 展开详情行: protocol 与 endpoint。
    await tester.tap(find.text('test-vendor'));
    await tester.pump();
    expect(find.text('https://example.invalid/v1'), findsOneWidget);
  });

  testWidgets('新建连接器: 中文标签, 高级选项默认折叠, 只填必填可提交', (WidgetTester tester) async {
    final _CreateConnectorFakeApiClient client =
        _CreateConnectorFakeApiClient();
    await tester.pumpWidget(_wrap(const ConnectorsPage(), client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新建连接器'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // 对话框标题与入口同为连接器。
    expect(find.text('新建连接器'), findsNWidgets(2));
    expect(find.text('名称 *'), findsOneWidget);
    expect(find.text('厂商 *'), findsOneWidget);
    expect(find.text('类型 *'), findsOneWidget);
    expect(find.text('地址 *'), findsOneWidget);
    expect(find.text('Connector ID *'), findsNothing);
    expect(find.text('高级选项'), findsOneWidget);
    // 高级字段默认折叠, 不可见。
    expect(find.text('协议版本'), findsNothing);
    expect(find.text('测试说明'), findsNothing);
    final Finder fields = find.byType(TextFormField);
    await tester.enterText(fields.at(0), 'my-connector');
    await tester.enterText(fields.at(1), 'Muse');
    await tester.enterText(fields.at(2), 'REST');
    await tester.enterText(fields.at(3), 'https://example.invalid/v1');
    await tester.tap(find.widgetWithText(FilledButton, '创建'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(client.lastBody?['connector_id'], 'my-connector');
    // 高级字段留空带默认值, 不会被 Hub 非空校验拦下。
    expect(client.lastBody?['protocol_version'], '1.0');
    expect(client.lastBody?['auth_method'], 'api-key');
  });

  testWidgets('TasksPage renders the task list and opens the detail',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const TasksPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('测试任务'), findsOneWidget);
    expect(find.text('新建任务'), findsOneWidget);
    expect(find.text('+ 新建任务'), findsNothing);
    await tester.tap(find.text('测试任务'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('art-1'), findsOneWidget);
    expect(find.textContaining('做这件事'), findsOneWidget);
    expect(find.text('产出物'), findsOneWidget);
  });

  testWidgets('New task dialog shows suspended agent with block reason',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(_SuspendedFakeApiClient()),
          vendorStoreProvider.overrideWithValue(_FakeVendorStore()),
        ],
        child: const MaterialApp(home: Scaffold(body: TasksPage())),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新建任务'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(milliseconds: 300));
    // 默认选中跳过 suspended 的主聊槽位, 落到 active 成员。
    expect(find.textContaining('Alice Agent'), findsAtLeastNWidgets(1));
    expect(find.text('console'), findsNothing);
    // 任务类别中文标签, 值仍是 REQUIRED。
    expect(find.text('必需'), findsOneWidget);
    expect(find.text('REQUIRED'), findsNothing);
    await tester.tap(find.byType(DropdownButtonFormField<String>).first);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    // suspended 进下拉并带拦截原因; pending 仍被滤掉。
    expect(find.textContaining('Sus Agent (该成员已暂停'), findsOneWidget);
    expect(find.textContaining('Pend Agent'), findsNothing);
  });

  testWidgets('New task dialog seed-only prompts to connect an agent',
      (WidgetTester tester) async {
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(_SeedOnlyFakeApiClient()),
          vendorStoreProvider.overrideWithValue(_FakeVendorStore()),
        ],
        child: const MaterialApp(home: Scaffold(body: TasksPage())),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('新建任务'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('还没有连接 agent, 先连接一个再派任务'), findsOneWidget);
    expect(find.text('console'), findsNothing);
    expect(find.text('orchestrator'), findsNothing);
    expect(find.text('worker'), findsNothing);
    final FilledButton create =
        tester.widget(find.widgetWithText(FilledButton, '创建并派发'));
    expect(create.onPressed, isNull);
  });

  testWidgets('ApprovalsPage renders pending approvals and filters',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const ApprovalsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('budget.limit.set'), findsOneWidget);
    expect(find.text('待处理'), findsWidgets);
    expect(find.text('批准'), findsOneWidget);
    expect(find.text('拒绝'), findsOneWidget);
    await tester.tap(find.text('已批准'));
    await tester.pump();
    expect(find.text('暂无审批'), findsOneWidget);
  });

  testWidgets('ApprovalsPage defaults to pending tab on entry',
      (WidgetTester tester) async {
    await tester.pumpWidget(
        _wrap(const ApprovalsPage(), _MixedApprovalsFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 默认待处理: 只见 pending 项, 已批准项不在列表里。
    expect(find.text('budget.limit.set'), findsOneWidget);
    expect(find.text('already.granted.op'), findsNothing);
    // 切到全部后两项都在, tab 切换仍可用。
    await tester.tap(find.text('全部'));
    await tester.pump();
    expect(find.text('already.granted.op'), findsOneWidget);
  });

  testWidgets('BudgetPage renders summary cards', (WidgetTester tester) async {
    final fakeClient = _FakeApiClient();
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          apiClientProvider.overrideWithValue(fakeClient),
          authStoreProvider.overrideWithValue(_FakeAuthStore()),
        ],
        child: const MaterialApp(home: BudgetPage()),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('\$12.34'), findsOneWidget);
    expect(find.text('\$100.00'), findsOneWidget);
    expect(find.text('\$87.66'), findsOneWidget);
    expect(find.text('设置限额'), findsOneWidget);
    expect(find.textContaining('Hub 实测'), findsOneWidget);
    expect(find.textContaining('自报未核'), findsOneWidget);
  });

  testWidgets('WorkflowsPage shows runs, the stuck step and step details',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(const WorkflowsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('4 步漫剧'), findsOneWidget);
    expect(find.text('已停止(失败)'), findsOneWidget);
    expect(find.text('当前步: 第 2/2 步「分镜」 · 失败'), findsOneWidget);
    expect(find.text('卡点: 第 2 步「分镜」失败（已试 2 次）：验收未通过'), findsOneWidget);
    expect(find.text('预算剩余 \$87.66 / 限额 \$100.00'), findsOneWidget);
    expect(find.text('+ 新建运行'), findsOneWidget);
    await tester.tap(find.text('4 步漫剧'));
    await tester.pump();
    expect(find.text('2. 分镜 · 失败 · console · 第 2/2 次'), findsOneWidget);
    expect(find.text('原因: 验收未通过'), findsOneWidget);
    expect(find.text('产物 /tasks/task-1/artifacts/art-1 · sha256 0123456789ab…'),
        findsOneWidget);
  });

  testWidgets('WorkflowsPage template card one-click preselects template',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const WorkflowsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('模板（一键添加）'), findsOneWidget);
    expect(find.text('用这个模板'), findsOneWidget);
    await tester.tap(find.text('用这个模板'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 对话框预选该模板, 目标可改, 角色按模板出现。
    expect(find.text('新建工作流运行'), findsOneWidget);
    expect(find.text('一句话目标'), findsOneWidget);
    expect(find.text('剧本 由谁执行'), findsOneWidget);
  });

  testWidgets('WorkflowsPage marks paid steps on card and start dialog',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const WorkflowsPage(), _FakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 模板卡片: 付费步带标记, 并提示执行前需批准 (#lc3st2)。
    expect(find.text('剧本 -> 分镜 -> 视频（付费） -> 配音（付费）'),
        findsOneWidget);
    expect(find.text('含付费步骤: 视频、配音 · 执行前需批准'), findsOneWidget);
    await tester.tap(find.text('用这个模板'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 新建运行弹窗: 明细到第几步, 并提示未批准不会执行。
    expect(find.text('新建工作流运行'), findsOneWidget);
    expect(
        find.text('付费步骤: 第 3 步「视频」、第 4 步「配音」 · 执行前需批准, 未批准不会执行。'),
        findsOneWidget);
  });

  testWidgets('WorkflowsPage shows no paid notice without paid steps',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester
        .pumpWidget(_wrap(const WorkflowsPage(), _UnpaidFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('研究 -> 产出'), findsOneWidget);
    expect(find.textContaining('付费'), findsNothing);
    await tester.tap(find.text('用这个模板'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('新建工作流运行'), findsOneWidget);
    expect(find.textContaining('付费'), findsNothing);
  });

  testWidgets('WorkflowsPage shows a step waiting for review',
      (WidgetTester tester) async {
    await tester
        .pumpWidget(_wrap(const WorkflowsPage(), _ReviewFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('等待复核'), findsOneWidget); // run 状态徽章
    expect(find.text('当前步: 第 1/2 步「研究」 · 等待复核'), findsOneWidget);
    expect(find.text('卡点: 第 1 步「研究」机械验收通过，等待复核（复核 Agent rev）'), findsOneWidget);
    await tester.tap(find.text('2 步试点'));
    await tester.pump();
    expect(find.text('1. 研究 · 等待复核 · console · 第 1/2 次'), findsOneWidget);
    expect(find.text('复核: rev'), findsNWidgets(2));
    expect(find.text('验收: 机械验收通过, 等待复核'), findsOneWidget);
  });

  testWidgets('TasksPage shows P0 in-review and leased fleet tasks',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1400, 3000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const TasksPage(), _FleetFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    // 五视图默认折叠 (2026-12-22): 点入口展开。
    await tester.tap(find.textContaining('任务板 (agent 视图)'));
    await tester.pump(const Duration(milliseconds: 200));
    // taskflow 第 3 步五视图 (宽屏五列): 旧四分区口径作废。
    expect(find.text('待审 1'), findsOneWidget);
    expect(find.text('七工具报告'), findsOneWidget);
    expect(find.text('进行中 1'), findsOneWidget);
    expect(find.text('迁移表'), findsOneWidget);
    expect(find.textContaining('尝试: T-043#1'), findsOneWidget);
    expect(find.textContaining('租约剩'), findsOneWidget);
    // fake board 无 pending_handoff 字段: 派生兜底加 stale 点 (B-2)。
    expect(find.text('待接手 1•'), findsOneWidget);
    expect(find.text('交接卡'), findsOneWidget);
    expect(find.textContaining('-> wuse'), findsOneWidget);
    // fake board 无 claimable 字段: 待领徽标显 ? 不显 0 (B7)。
    expect(find.text('待领 ?'), findsOneWidget);
    expect(find.text('待领卡'), findsOneWidget);
    expect(find.text('卡点: Q-007'), findsOneWidget);
    // Hub 任务列表照常显示。
    expect(find.text('测试任务'), findsOneWidget);
    expect(find.text('验收通过'), findsOneWidget);
    expect(find.text('新建任务卡'), findsOneWidget);
  });

  testWidgets('fleet card dialog defaults reviewer to user and creates',
      (WidgetTester tester) async {
    final _FleetFakeApiClient api = _FleetFakeApiClient();
    await tester.pumpWidget(_wrap(const TasksPage(), api));
    await tester.pumpAndSettle();
    await tester.tap(find.text('新建任务卡'));
    await tester.pumpAndSettle();
    expect(find.text('验收标准 (可空)'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, '新卡标题');
    await tester.tap(find.text('建卡'));
    await tester.pumpAndSettle();
    expect(api.createdFleet?['title'], '新卡标题');
    expect(api.createdFleet?['reviewer'], 'user');
  });

  testWidgets('AgentsPage shows the P0 heartbeat table with overdue rows',
      (WidgetTester tester) async {
    // 可连接 agent 目录变高后心跳表在默认首屏外, 用高视口一屏看全。
    tester.view.physicalSize = const Size(1400, 2600);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(_wrap(const AgentsPage(), _FleetFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('心跳表'), findsOneWidget);
    expect(find.text('心跳 coder · 工作中 · T-043#1 · 心跳超时'), findsOneWidget);
    expect(find.text('心跳 researcher · 完成'), findsOneWidget);
  });

  testWidgets('ApprovalsPage shows a P0 action card as a normal approval',
      (WidgetTester tester) async {
    await tester
        .pumpWidget(_wrap(const ApprovalsPage(), _FleetFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('操作卡 · 不可逆'), findsOneWidget);
    expect(find.textContaining('coder 可以执行一次「merge feat/x into main」'),
        findsOneWidget);
    // 同一个批准/拒绝按钮, 不是另一套审批。
    expect(find.text('批准'), findsOneWidget);
    expect(find.text('拒绝'), findsOneWidget);
  });

  test('FleetBoard parses leases, labels and an old Hub without the route', () {
    // B-P1-R2: degraded 板 ({}) 抛 bad_format 走 stale, 不冒充空板;
    // 老 Hub 404 归空板在 getFleetBoard, 不经 fromJson。
    expect(() => FleetBoard.fromJson(<String, dynamic>{}),
        throwsA(isA<ApiException>()));
    final FleetBoard empty = FleetBoard.fromJson(
        <String, dynamic>{'tasks': <dynamic>[]});
    expect(empty.tasks, isEmpty);
    expect(fleetHeartbeatLabel('lost'), '失联');
    expect(fleetTaskStatusLabel('in_review'), '待审');
    expect(fleetTaskStatusLabel('pending_handoff'), '待接手');
    expect(fleetTaskStatusLabel('open'), '待领');
    expect(fleetTaskStatusLabel('claimed'), '已领');
    expect(fleetTaskStatusLabel('in_progress'), '进行中');
    expect(fleetTaskStatusLabel('blocked'), '卡住');
    expect(fleetTaskStatusLabel('done'), '完成');
    expect(fleetTaskStatusLabel('suspended'), '挂起');
    expect(fleetTaskStatusLabel('void'), '作废');
    final DateTime now = DateTime.utc(2026, 12, 11, 8, 0);
    expect(fleetLeaseText(null, now: now), '无租约');
    expect(fleetLeaseText(now.subtract(const Duration(minutes: 1)), now: now),
        '租约已过期');
    expect(
        fleetLeaseText(now.add(const Duration(minutes: 59, seconds: 30)),
            now: now),
        '租约剩 59 分钟');
    expect(fleetLeaseText(now.add(const Duration(hours: 4)), now: now),
        '租约剩 4 小时 0 分');
  });

  test('WorkflowTemplate roles include the reviewer role', () {
    final WorkflowTemplate template =
        WorkflowTemplate.fromJson(<String, dynamic>{
      'id': 'pilot-research-produce',
      'name': '2 步试点',
      'version': 1,
      'steps': <dynamic>[
        <String, dynamic>{
          'order': 1,
          'name': '研究',
          'role': 'researcher',
          'acceptance': <String, dynamic>{'reviewer': 'reviewer'},
        },
        <String, dynamic>{
          'order': 2,
          'name': '产出',
          'role': 'producer',
          'acceptance': <String, dynamic>{'reviewer': 'reviewer'},
        },
      ],
    });
    expect(template.roles, <String>['researcher', 'producer', 'reviewer']);
    expect(template.hasPaidSteps, isFalse);
    expect(template.paidSteps, isEmpty);
    expect(template.rolesReviewedBy('reviewer'),
        <String>['researcher', 'producer']);
    final WorkflowStepRun step = WorkflowStepRun.fromJson(<String, dynamic>{
      'order': 1,
      'status': 'awaiting_review',
      'reviewer_role': 'reviewer',
      'reviewer_agent_id': 'rev',
      'acceptance': <String, dynamic>{
        'passed': null,
        'mechanical_passed': true,
        'review': <String, dynamic>{'status': 'pending'},
      },
    });
    expect(step.reviewerAgentId, 'rev');
    expect(step.reviewStatus, 'pending');
    expect(step.acceptancePassed, isNull);
    expect(stepStatusLabel('awaiting_review'), '等待复核');
    expect(runStatusLabel('needs_approval'), '等待审批');
    expect(
        runStatusLabel('needs_approval', currentStepStatus: 'awaiting_review'),
        '等待复核');
  });

  test('WorkflowStepDef parses budget_guard.paid (#lc3st2)', () {
    final WorkflowTemplate comic =
        WorkflowTemplate.fromJson(<String, dynamic>{
      'id': 'comic-4step',
      'name': '4 步漫剧：剧本 -> 分镜 -> 视频 -> 配音',
      'version': 1,
      'steps': <dynamic>[
        <String, dynamic>{
          'order': 1,
          'name': '剧本',
          'role': 'writer',
          'budget_guard': <String, dynamic>{'paid': false},
        },
        <String, dynamic>{
          'order': 3,
          'name': '视频',
          'role': 'video',
          'budget_guard': <String, dynamic>{'paid': true},
        },
        <String, dynamic>{
          'order': 4,
          'name': '配音',
          'role': 'voice',
          'budget_guard': <String, dynamic>{'paid': true},
        },
        // budget_guard 缺失按未付费, 不崩。
        <String, dynamic>{'order': 5, 'name': '收尾', 'role': 'producer'},
      ],
    });
    expect(comic.steps.map((WorkflowStepDef s) => s.paid).toList(),
        <bool>[false, true, true, false]);
    expect(comic.hasPaidSteps, isTrue);
    expect(comic.paidSteps.map((WorkflowStepDef s) => s.name).toList(),
        <String>['视频', '配音']);
  });

  testWidgets('WorkflowsPage start-run seed-only cannot bind seeds',
      (WidgetTester tester) async {
    await tester
        .pumpWidget(_wrap(const WorkflowsPage(), _SeedOnlyFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    await tester.tap(find.text('+ 新建运行'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('没有 Active 的 Agent, 无法绑定角色。'), findsOneWidget);
    expect(find.text('console'), findsNothing);
    expect(find.text('orchestrator'), findsNothing);
    expect(find.text('worker'), findsNothing);
    final FilledButton start =
        tester.widget(find.widgetWithText(FilledButton, '开始'));
    expect(start.onPressed, isNull);
  });

  testWidgets('TaskDetail relay seed-only has no target agent',
      (WidgetTester tester) async {
    await tester.pumpWidget(_wrap(
        const TaskDetailPage(taskId: 'task-1'),
        _SeedOnlyCompletedFakeApiClient()));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.text('转交'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('暂无可用 Agent, 无法转交'), findsOneWidget);
    expect(find.text('转交任务'), findsNothing);
    expect(find.text('console'), findsNothing);
    expect(find.text('orchestrator'), findsNothing);
    expect(find.text('worker'), findsNothing);
  });

  testWidgets('SSE 接线 agents: 事件先失效缓存再刷新重拉 (B-TEST-R4)',
      (WidgetTester tester) async {
    _tallView(tester);
    final _SseCountingApiClient client = _SseCountingApiClient();
    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    await tester.pumpWidget(
        _wrap(AgentsPage(eventStream: stream), client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    final int agentsBefore = client.listAgentsCount;
    expect(agentsBefore, greaterThanOrEqualTo(1));
    expect(client.invalidateCount, 0);
    stream.controller
        .add(const HubEvent(type: 'agent.updated', data: <String, dynamic>{}));
    await tester.pump();
    // Invalidation happens on the event, before the debounce fires.
    expect(client.invalidateCount, greaterThanOrEqualTo(1));
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pump(const Duration(milliseconds: 200));
    expect(client.listAgentsCount, greaterThan(agentsBefore));
  });

  testWidgets('SSE 接线 approvals: 事件先失效缓存再刷新重拉 (B-TEST-R4)',
      (WidgetTester tester) async {
    final _SseCountingApiClient client = _SseCountingApiClient();
    final _FakeEventStream stream = _FakeEventStream();
    addTearDown(stream.dispose);
    await tester.pumpWidget(
        _wrap(ApprovalsPage(eventStream: stream), client));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    final int approvalsBefore = client.listApprovalsCount;
    expect(approvalsBefore, greaterThanOrEqualTo(1));
    expect(client.invalidateCount, 0);
    stream.controller.add(const HubEvent(
        type: 'approval.requested', data: <String, dynamic>{}));
    await tester.pump();
    expect(client.invalidateCount, greaterThanOrEqualTo(1));
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pump(const Duration(milliseconds: 200));
    expect(client.listApprovalsCount, greaterThan(approvalsBefore));
  });
}
