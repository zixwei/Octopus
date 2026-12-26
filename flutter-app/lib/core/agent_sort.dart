import 'agent_state.dart';
import 'models.dart';

/// 成员列表排序模式 (主人 2026-12-26 派单): 手动 = Hub sort_order
/// 拖动序; 状态 = 空闲 -> 等批准 -> 运行 -> 离线; 连接时间 =
/// Hub agents.created_at 升序 (最早连上的在前)。非手动模式禁拖,
/// 拖动落位只在手动模式有语义, 不许把状态/时间序写回 Hub。
enum AgentSortMode { manual, status, connected }

/// 持久化字符串 (不存 enum index, 枚举重排不串位); 未知/损坏
/// 一律回退手动, 不崩不猜。
AgentSortMode parseAgentSortMode(String? raw) {
  switch (raw?.trim().toLowerCase()) {
    case 'status':
      return AgentSortMode.status;
    case 'connected':
      return AgentSortMode.connected;
    case 'manual':
    default:
      return AgentSortMode.manual;
  }
}

String agentSortModeName(AgentSortMode mode) {
  switch (mode) {
    case AgentSortMode.manual:
      return 'manual';
    case AgentSortMode.status:
      return 'status';
    case AgentSortMode.connected:
      return 'connected';
  }
}

/// 状态组序: 空闲最前, 离线最后; 等批准介于空闲与运行之间
/// (它在线但卡在主人批准, 不与运行中混排, 也不沉到离线)。
int agentStateSortRank(AgentState state) {
  switch (state) {
    case AgentState.idle:
      return 0;
    case AgentState.waiting:
      return 1;
    case AgentState.running:
      return 2;
    case AgentState.offline:
      return 3;
  }
}

/// 按模式排成员, 返回新列表不改入参。同组/同刻保持入参原序
/// (Hub 手动序): Dart List.sort 不保证稳定, 显式带原始下标做
/// 次级键。连接时间只认 createdAt (Hub created_at), 缺失/解析
/// 失败为 null 的排最后, 绝不用 lastSeenAt 冒充连接时间。
List<Agent> sortAgentsForMode(
  List<Agent> agents,
  AgentSortMode mode,
  AgentState Function(Agent agent) stateOf,
) {
  if (mode == AgentSortMode.manual || agents.length < 2) {
    return List<Agent>.of(agents);
  }
  final List<(int, Agent)> indexed = <(int, Agent)>[
    for (int i = 0; i < agents.length; i++) (i, agents[i]),
  ];
  indexed.sort(((int, Agent) x, (int, Agent) y) {
    int c = 0;
    if (mode == AgentSortMode.status) {
      c = agentStateSortRank(stateOf(x.$2))
          .compareTo(agentStateSortRank(stateOf(y.$2)));
    } else {
      final DateTime? a = x.$2.createdAt;
      final DateTime? b = y.$2.createdAt;
      if (a == null && b == null) {
        c = 0;
      } else if (a == null) {
        c = 1;
      } else if (b == null) {
        c = -1;
      } else {
        c = a.compareTo(b);
      }
    }
    return c != 0 ? c : x.$1.compareTo(y.$1);
  });
  return <Agent>[for (final (int, Agent) e in indexed) e.$2];
}

/// 是否允许拖动排序: 只有手动模式、无搜索过滤、非只看未读、
/// 且多于一名成员时才给拖。单一判定, UI 与落位回调共用,
/// 防非手动模式长按仍触发写 Hub。
bool canReorderAgents({
  required AgentSortMode mode,
  required String query,
  required bool onlyUnread,
  required int count,
}) {
  return mode == AgentSortMode.manual &&
      query.trim().isEmpty &&
      !onlyUnread &&
      count > 1;
}
