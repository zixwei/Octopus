import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/agent_sort.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

Agent _agent(String id, {String? createdAt, String? lastSeenAt}) {
  return Agent.fromJson(<String, dynamic>{
    'agent_id': id,
    'status': 'Active',
    if (createdAt != null) 'created_at': createdAt,
    if (lastSeenAt != null) 'last_seen_at': lastSeenAt,
  });
}

List<String> _ids(List<Agent> agents) =>
    agents.map((Agent a) => a.agentId).toList();

void main() {
  group('AgentSortMode 持久化字符串', () {
    test('三模式往返, 未知/损坏回退手动', () {
      for (final AgentSortMode mode in AgentSortMode.values) {
        expect(parseAgentSortMode(agentSortModeName(mode)), mode);
      }
      expect(parseAgentSortMode(null), AgentSortMode.manual);
      expect(parseAgentSortMode(''), AgentSortMode.manual);
      expect(parseAgentSortMode('bogus'), AgentSortMode.manual);
      expect(parseAgentSortMode(' STATUS '), AgentSortMode.status);
    });
  });

  group('sortAgentsForMode', () {
    final Map<String, AgentState> states = <String, AgentState>{
      'run1': AgentState.running,
      'idle1': AgentState.idle,
      'off1': AgentState.offline,
      'wait1': AgentState.waiting,
      'idle2': AgentState.idle,
      'run2': AgentState.running,
    };
    AgentState stateOf(Agent a) => states[a.agentId] ?? AgentState.offline;

    test('手动模式原样保持 Hub 序, 不改入参', () {
      final List<Agent> input = <Agent>[
        _agent('run1'),
        _agent('idle1'),
        _agent('off1'),
      ];
      final List<Agent> out = sortAgentsForMode(
        input,
        AgentSortMode.manual,
        stateOf,
      );
      expect(_ids(out), <String>['run1', 'idle1', 'off1']);
      expect(identical(out, input), isFalse);
    });

    test('状态模式: 空闲 -> 等批准 -> 运行 -> 离线, 同组保原序', () {
      final List<Agent> input = <Agent>[
        _agent('off1'),
        _agent('run1'),
        _agent('idle1'),
        _agent('wait1'),
        _agent('run2'),
        _agent('idle2'),
      ];
      expect(
        _ids(sortAgentsForMode(input, AgentSortMode.status, stateOf)),
        <String>['idle1', 'idle2', 'wait1', 'run1', 'run2', 'off1'],
      );
      // 幂等: 排两次结果同。
      final List<Agent> once = sortAgentsForMode(
        input,
        AgentSortMode.status,
        stateOf,
      );
      expect(
        _ids(sortAgentsForMode(once, AgentSortMode.status, stateOf)),
        _ids(once),
      );
    });

    test('连接时间模式: created_at 升序, 不用 last_seen 冒充', () {
      final List<Agent> input = <Agent>[
        // last_seen 最新但 created_at 最晚: 若误用 last_seen 会排前。
        _agent(
          'late',
          createdAt: '2026-12-20T00:00:00Z',
          lastSeenAt: '2026-12-26T00:00:00Z',
        ),
        _agent(
          'early',
          createdAt: '2026-12-01T00:00:00Z',
          lastSeenAt: '2026-12-02T00:00:00Z',
        ),
        _agent('mid', createdAt: '2026-12-10T00:00:00Z'),
      ];
      expect(
        _ids(sortAgentsForMode(input, AgentSortMode.connected, stateOf)),
        <String>['early', 'mid', 'late'],
      );
    });

    test('连接时间缺失/非法排最后且保原序, 同刻保原序', () {
      final List<Agent> input = <Agent>[
        _agent('none1'),
        _agent('bad', createdAt: 'not-a-date'),
        _agent('same1', createdAt: '2026-12-05T00:00:00Z'),
        _agent('same2', createdAt: '2026-12-05T00:00:00Z'),
        _agent('none2'),
      ];
      expect(
        _ids(sortAgentsForMode(input, AgentSortMode.connected, stateOf)),
        <String>['same1', 'same2', 'none1', 'bad', 'none2'],
      );
      expect(_agent('bad', createdAt: 'not-a-date').createdAt, isNull);
    });

    test('空列表与单元素不崩', () {
      expect(
        sortAgentsForMode(<Agent>[], AgentSortMode.status, stateOf),
        isEmpty,
      );
      expect(
        _ids(
          sortAgentsForMode(
            <Agent>[_agent('idle1')],
            AgentSortMode.connected,
            stateOf,
          ),
        ),
        <String>['idle1'],
      );
    });
  });

  group('canReorderAgents 禁拖判定', () {
    test('只有手动+无过滤+多于一人可拖', () {
      expect(
        canReorderAgents(
          mode: AgentSortMode.manual,
          query: '',
          onlyUnread: false,
          count: 3,
        ),
        isTrue,
      );
      expect(
        canReorderAgents(
          mode: AgentSortMode.status,
          query: '',
          onlyUnread: false,
          count: 3,
        ),
        isFalse,
      );
      expect(
        canReorderAgents(
          mode: AgentSortMode.connected,
          query: '',
          onlyUnread: false,
          count: 3,
        ),
        isFalse,
      );
      expect(
        canReorderAgents(
          mode: AgentSortMode.manual,
          query: 'x',
          onlyUnread: false,
          count: 3,
        ),
        isFalse,
      );
      expect(
        canReorderAgents(
          mode: AgentSortMode.manual,
          query: '',
          onlyUnread: true,
          count: 3,
        ),
        isFalse,
      );
      expect(
        canReorderAgents(
          mode: AgentSortMode.manual,
          query: '',
          onlyUnread: false,
          count: 1,
        ),
        isFalse,
      );
    });
  });

  test('Agent created_at 解析与 toJson 对称, 缺失为 null', () {
    final Agent a = _agent('a', createdAt: '2026-12-01T08:00:00Z');
    expect(a.createdAt, DateTime.utc(2026, 12, 1, 8));
    expect(a.toJson()['created_at'], '2026-12-01T08:00:00.000Z');
    expect(_agent('b').createdAt, isNull);
    expect(_agent('b').toJson()['created_at'], isNull);
  });

  testWidgets('排序切换控件: 三段可见, 点选回调模式', (WidgetTester tester) async {
    AgentSortMode? picked;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: AgentSortSelector(
            mode: AgentSortMode.manual,
            onChanged: (AgentSortMode m) => picked = m,
          ),
        ),
      ),
    );
    expect(find.byKey(const Key('agent-sort-manual')), findsOneWidget);
    expect(find.byKey(const Key('agent-sort-status')), findsOneWidget);
    expect(find.byKey(const Key('agent-sort-connected')), findsOneWidget);
    expect(find.text('手动'), findsOneWidget);
    expect(find.text('状态'), findsOneWidget);
    expect(find.text('连接时间'), findsOneWidget);

    await tester.tap(find.byKey(const Key('agent-sort-status')));
    await tester.pump();
    expect(picked, AgentSortMode.status);

    await tester.tap(find.byKey(const Key('agent-sort-connected')));
    await tester.pump();
    expect(picked, AgentSortMode.connected);
  });

  testWidgets('排序切换控件: 当前模式为选中段', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: AgentSortSelector(
            mode: AgentSortMode.connected,
            onChanged: (_) {},
          ),
        ),
      ),
    );
    final SegmentedButton<AgentSortMode> button = tester.widget(
      find.byType(SegmentedButton<AgentSortMode>),
    );
    expect(button.selected, <AgentSortMode>{AgentSortMode.connected});
  });

  testWidgets('排序切换控件: 窄栏 200px 不溢出', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 200,
            child: AgentSortSelector(
              mode: AgentSortMode.manual,
              onChanged: (_) {},
            ),
          ),
        ),
      ),
    );
    expect(tester.takeException(), isNull);
    expect(find.text('连接时间'), findsOneWidget);
  });
}
