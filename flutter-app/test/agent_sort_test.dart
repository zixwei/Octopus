import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/agent_sort.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/core/vendor_logos.dart';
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

  testWidgets('排序小下拉: 当前模式可见, 菜单点选回调模式',
      (WidgetTester tester) async {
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
    // 三段式已收成小下拉: 无 SegmentedButton, 只显当前模式。
    expect(find.byType(SegmentedButton<AgentSortMode>), findsNothing);
    expect(find.byKey(const Key('agent-sort-dropdown')), findsOneWidget);
    expect(find.byKey(const Key('agent-sort-current')), findsOneWidget);
    expect(find.text('手动'), findsOneWidget);
    expect(find.text('状态'), findsNothing);

    await tester.tap(find.byKey(const Key('agent-sort-dropdown')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('agent-sort-manual')), findsOneWidget);
    expect(find.byKey(const Key('agent-sort-status')), findsOneWidget);
    expect(find.byKey(const Key('agent-sort-connected')), findsOneWidget);
    await tester.tap(find.byKey(const Key('agent-sort-status')),
        warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(picked, AgentSortMode.status);

    await tester.tap(find.byKey(const Key('agent-sort-dropdown')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('agent-sort-connected')),
        warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(picked, AgentSortMode.connected);
  });

  testWidgets('排序小下拉: 菜单勾选当前模式', (WidgetTester tester) async {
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
    expect(find.text('连接时间'), findsOneWidget);
    await tester.tap(find.byKey(const Key('agent-sort-dropdown')));
    await tester.pumpAndSettle();
    final List<CheckedPopupMenuItem<AgentSortMode>> items = tester
        .widgetList<CheckedPopupMenuItem<AgentSortMode>>(
            find.byType(CheckedPopupMenuItem<AgentSortMode>))
        .toList();
    expect(items.length, 3);
    expect(
      items
          .where((CheckedPopupMenuItem<AgentSortMode> i) => i.checked)
          .single
          .value,
      AgentSortMode.connected,
    );
  });

  testWidgets('排序小下拉: 窄栏 120px 不溢出', (WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 120,
            child: AgentSortSelector(
              mode: AgentSortMode.connected,
              onChanged: (_) {},
            ),
          ),
        ),
      ),
    );
    expect(tester.takeException(), isNull);
    expect(find.byKey(const Key('agent-sort-current')), findsOneWidget);
  });

  group('拖动手柄与整卡长按 (主人 2026-12-26)', () {
    Widget harness({
      required bool manual,
      required void Function(int, int) onReorder,
      required void Function(String) onTap,
    }) {
      final List<String> names = <String>['a', 'b', 'c'];
      Widget row(int i) => GestureDetector(
            onTap: () => onTap(names[i]),
            child: Container(
              height: 60,
              color: Colors.white,
              child: Row(
                children: <Widget>[
                  Expanded(child: Text(names[i])),
                  if (manual) MemberDragHandle(index: i),
                ],
              ),
            ),
          );
      return MaterialApp(
        home: Scaffold(
          body: manual
              ? ReorderableListView.builder(
                  buildDefaultDragHandles: false,
                  itemCount: names.length,
                  onReorder: onReorder,
                  itemBuilder: (BuildContext context, int i) =>
                      ReorderableDelayedDragStartListener(
                    key: ValueKey<String>(names[i]),
                    index: i,
                    child: row(i),
                  ),
                )
              : Column(
                  children: <Widget>[for (int i = 0; i < 3; i++) row(i)],
                ),
        ),
      );
    }

    testWidgets('手柄热区 32x40, 图标放大', (WidgetTester tester) async {
      await tester.pumpWidget(harness(
        manual: true,
        onReorder: (_, __) {},
        onTap: (_) {},
      ));
      expect(
        tester.getSize(find.byKey(const Key('member-drag-handle')).first),
        const Size(32, 40),
      );
      final Icon icon = tester.widget(
        find.byIcon(Icons.drag_indicator).first,
      );
      expect(icon.size, greaterThanOrEqualTo(22));
    });

    testWidgets('整卡长按拖触发 reorder', (WidgetTester tester) async {
      final List<List<int>> moves = <List<int>>[];
      await tester.pumpWidget(harness(
        manual: true,
        onReorder: (int o, int n) => moves.add(<int>[o, n]),
        onTap: (_) {},
      ));
      final TestGesture gesture =
          await tester.startGesture(tester.getCenter(find.text('a')));
      await tester.pump(const Duration(milliseconds: 600));
      await gesture.moveBy(const Offset(0, 130));
      await tester.pump();
      await gesture.up();
      await tester.pumpAndSettle();
      expect(moves, isNotEmpty);
      expect(moves.first.first, 0);
    });

    testWidgets('普通点击只选中不拖', (WidgetTester tester) async {
      final List<List<int>> moves = <List<int>>[];
      String? tapped;
      await tester.pumpWidget(harness(
        manual: true,
        onReorder: (int o, int n) => moves.add(<int>[o, n]),
        onTap: (String n) => tapped = n,
      ));
      await tester.tap(find.text('b'));
      await tester.pumpAndSettle();
      expect(tapped, 'b');
      expect(moves, isEmpty);
    });

    testWidgets('非手动模式无手柄, 长按不 reorder', (WidgetTester tester) async {
      final List<List<int>> moves = <List<int>>[];
      await tester.pumpWidget(harness(
        manual: false,
        onReorder: (int o, int n) => moves.add(<int>[o, n]),
        onTap: (_) {},
      ));
      expect(find.byIcon(Icons.drag_indicator), findsNothing);
      await tester.longPress(find.text('a'));
      await tester.pumpAndSettle();
      expect(moves, isEmpty);
    });
  });

  group('选人行 logo+命名+产品 (主人 2026-12-26)', () {
    test('文案: 产品不同显示, 相同/空只显命名, 不重复', () {
      expect(agentIdentityLabel('xuse', 'Muse'), 'xuse · Muse');
      expect(agentIdentityLabel('xuse', 'xuse'), 'xuse');
      expect(agentIdentityLabel('xuse', ''), 'xuse');
      expect(agentIdentityLabel('xuse · Muse', 'Muse'), 'xuse · Muse');
      expect(agentIdentityLabel(' xuse ', ' Muse '), 'xuse · Muse');
    });

    testWidgets('行含 logo 与命名产品, 无 name (name) 重复',
        (WidgetTester tester) async {
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: AgentIdentityRow(name: 'xuse', product: 'Muse'),
          ),
        ),
      );
      expect(find.byType(VendorAvatar), findsOneWidget);
      expect(find.text('xuse · Muse'), findsOneWidget);
      expect(find.textContaining('(xuse)'), findsNothing);
    });

    testWidgets('产品与命名相同只显一次, 无 logo 露中性占位非字母',
        (WidgetTester tester) async {
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: AgentIdentityRow(name: 'xuse', product: 'xuse'),
          ),
        ),
      );
      expect(find.text('xuse'), findsOneWidget);
      expect(find.textContaining('·'), findsNothing);
      // xuse 别名映射 Muse 官方 logo; 未知厂商才露中性占位。
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: AgentIdentityRow(name: 'someone', product: 'UnknownCo'),
          ),
        ),
      );
      expect(find.byIcon(Icons.smart_toy_outlined), findsOneWidget);
      expect(find.text('SO'), findsNothing);
    });
  });
}
