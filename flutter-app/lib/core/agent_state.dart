import 'models.dart';
import 'l10n.dart';

/// 两端统一的四种 agent 状态 (§4.3), 全 app 单一规则 (#hm5vqj):
/// 成员行文字/状态点/计数/项目看板 chip 都从这里派生, 不许各写一份。
enum AgentState { running, idle, waiting, offline }

String agentStateLabel(AgentState s) {
  switch (s) {
    case AgentState.running:
      return tr('运行中');
    case AgentState.idle:
      return tr('空闲');
    case AgentState.waiting:
      return tr('等批准');
    case AgentState.offline:
      return tr('离线');
  }
}

/// 只用 GET /agents、/tasks、/approvals 派生 (§4.3)。
AgentState deriveAgentState(
  Agent agent,
  List<TaskItem> tasks,
  List<Approval> approvals,
) {
  final String status = agent.status.toLowerCase();
  if (status == 'suspended') return AgentState.offline;
  final bool hasPendingApproval = approvals.any(
    (Approval a) => a.status == 'pending' && a.target == agent.agentId,
  );
  if (status == 'pending' || hasPendingApproval) return AgentState.waiting;
  if (status != 'active') return AgentState.offline;
  // Hub presence decides online/offline everywhere. An Active agent whose
  // presence is offline/lease_expired is offline, never counted idle while
  // its row says 离线. Old Hub (no presence_state) falls back to the legacy
  // presence field, then to task-derived state.
  if (agent.presenceState == 'offline' ||
      agent.presenceState == 'lease_expired' ||
      (agent.presenceState.isEmpty && agent.presence == 'offline')) {
    return AgentState.offline;
  }
  final bool working = tasks.any(
    (TaskItem t) => t.agentId == agent.agentId && t.status == 'working',
  );
  if (working) return AgentState.running;
  // 队员在自己会话/Crosswalk 忙时没有 Hub working 任务, 靠 fleet 心跳
  // (G-35 working/blocked, 最长 30 分钟一报) 和未到期租约判定忙碌,
  // 否则三人都在干活却全显示空闲。心跳过期不算忙, 防旧状态冒充。
  final String hb = agent.heartbeatStatus.toLowerCase();
  if (hb == 'working' || hb == 'blocked') {
    final DateTime? at = agent.heartbeatAt;
    if (at == null ||
        DateTime.now().toUtc().difference(at.toUtc()) <=
            const Duration(minutes: 35)) {
      return AgentState.running;
    }
  }
  if (agent.leaseTaskId.isNotEmpty &&
      (agent.leaseExpiresAt == null ||
          agent.leaseExpiresAt!.isAfter(DateTime.now()))) {
    return AgentState.running;
  }
  return AgentState.idle;
}
