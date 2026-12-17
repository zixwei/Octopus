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

/// fleet 心跳是否新鲜: 状态 working/blocked 且时间在
/// [-5min, 35min] 内 (容忍小幅时钟偏差)。时间缺失/解析失败
/// (models 层转 null)/未来过头一律不新鲜, 不许 fail-open 判忙。
/// 派生与状态行标签共用本谓词, 不许各写一份 (wuse #321 B1/B2)。
bool hasFreshHeartbeat(Agent agent, {DateTime? now}) {
  final String hb = agent.heartbeatStatus.toLowerCase();
  if (hb != 'working' && hb != 'blocked') return false;
  final DateTime? at = agent.heartbeatAt;
  if (at == null) return false;
  final Duration age = (now ?? DateTime.now()).toUtc().difference(at.toUtc());
  return age >= const Duration(minutes: -5) &&
      age <= const Duration(minutes: 35);
}

/// 是否持有未到期租约: 须有任务且到期时间存在且未到期。
/// 到期时间缺失/解析失败不算持有, 不许 fail-open 判忙。
bool hasActiveLease(Agent agent, {DateTime? now}) {
  final DateTime? expiry = agent.leaseExpiresAt;
  return agent.leaseTaskId.isNotEmpty &&
      expiry != null &&
      expiry.isAfter(now ?? DateTime.now());
}

/// 只用 GET /agents、/tasks、/approvals 派生 (§4.3)。
AgentState deriveAgentState(
  Agent agent,
  List<TaskItem> tasks,
  List<Approval> approvals, {
  DateTime? now,
}) {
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
  // 心跳不新鲜时下沉到租约分支, 不得直接判 running。
  if (hasFreshHeartbeat(agent, now: now)) return AgentState.running;
  if (hasActiveLease(agent, now: now)) return AgentState.running;
  return AgentState.idle;
}
