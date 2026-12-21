import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';
import 'package:octopus/theme/app_theme.dart';

Agent agent(String presence) => Agent(
      agentId: 'wuse',
      name: 'wuse',
      status: 'Active',
      presenceState: presence,
    );

void main() {
  test('presence offline is offline everywhere, not idle', () {
    expect(deriveAgentState(agent('offline'), const [], const []),
        AgentState.offline);
    expect(deriveAgentState(agent('lease_expired'), const [], const []),
        AgentState.offline);
  });
  test('presence online idle, working running', () {
    expect(
        deriveAgentState(agent('online'), const [], const []), AgentState.idle);
    final task =
        TaskItem(taskId: 't1', agentId: 'wuse', title: 'x', status: 'working');
    expect(deriveAgentState(agent('online'), [task], const []),
        AgentState.running);
    // Stale working task cannot resurrect an offline agent.
    expect(deriveAgentState(agent('offline'), [task], const []),
        AgentState.offline);
  });
  test('empty presence falls back for old Hub', () {
    expect(deriveAgentState(agent(''), const [], const []), AgentState.idle);
    const legacyOff = Agent(
        agentId: 'wuse', name: 'wuse', status: 'Active', presence: 'offline');
    expect(deriveAgentState(legacyOff, const [], const []), AgentState.offline);
  });
  test('fleet heartbeat working/blocked is running without Hub task', () {
    final now = DateTime.now().toUtc();
    for (final hb in ['working', 'blocked']) {
      final a = Agent(
          agentId: 'xuse',
          name: 'xuse',
          status: 'Active',
          presenceState: 'online',
          heartbeatStatus: hb,
          heartbeatAt: now);
      expect(deriveAgentState(a, const [], const []), AgentState.running);
    }
    // Stale heartbeat must not fake busy.
    final stale = Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'online',
        heartbeatStatus: 'working',
        heartbeatAt: now.subtract(const Duration(hours: 2)));
    expect(deriveAgentState(stale, const [], const []), AgentState.idle);
    // Offline still wins over heartbeat.
    final off = Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'offline',
        heartbeatStatus: 'working',
        heartbeatAt: now);
    expect(deriveAgentState(off, const [], const []), AgentState.offline);
  });
  test('held unexpired lease is running, expired is not', () {
    final held = Agent(
        agentId: 'guse',
        name: 'guse',
        status: 'Active',
        presenceState: 'online',
        leaseTaskId: 'T-1',
        leaseAttemptId: 'T-1#1',
        leaseExpiresAt: DateTime.now().add(const Duration(minutes: 30)));
    expect(deriveAgentState(held, const [], const []), AgentState.running);
    final expired = Agent(
        agentId: 'guse',
        name: 'guse',
        status: 'Active',
        presenceState: 'online',
        leaseTaskId: 'T-1',
        leaseAttemptId: 'T-1#1',
        leaseExpiresAt: DateTime.now().subtract(const Duration(minutes: 1)));
    expect(deriveAgentState(expired, const [], const []), AgentState.idle);
    expect(hasActiveLease(expired), isFalse);
  });
  test('heartbeat fields parse from Hub json', () {
    final a = Agent.fromJson(<String, dynamic>{
      'agent_id': 'muse',
      'status': 'Active',
      'presence_state': 'online',
      'heartbeat_status': 'working',
      'heartbeat_at': '2026-12-17T15:25:00Z',
    });
    expect(a.heartbeatStatus, 'working');
    expect(a.heartbeatAt, isNotNull);
  });
  test('suspended/pending never online despite heartbeat', () {
    final susp = Agent(
        agentId: 'wuse',
        name: 'wuse',
        status: 'Suspended',
        presenceState: 'online',
        heartbeatStatus: 'working',
        heartbeatAt: DateTime.now().toUtc());
    expect(deriveAgentState(susp, const [], const []), AgentState.offline);
    const pend = Agent(
        agentId: 'wuse',
        name: 'wuse',
        status: 'Pending',
        presenceState: 'online');
    expect(deriveAgentState(pend, const [], const []), AgentState.waiting);
  });

  test('heartbeat fail-closed: null/future/unparseable never running (B1)', () {
    final now = DateTime.utc(2026, 12, 17, 12);
    Agent hbAgent(DateTime? at, {String hb = 'working'}) => Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'online',
        heartbeatStatus: hb,
        heartbeatAt: at);
    // at=null (含 Hub 空值/解析失败转 null) 不判忙。
    expect(deriveAgentState(hbAgent(null), const [], const [], now: now),
        AgentState.idle);
    expect(hasFreshHeartbeat(hbAgent(null), now: now), isFalse);
    // 未来过头不判忙; 5 分钟内时钟偏差容忍; 边界含 -5/35 分钟。
    expect(
        deriveAgentState(
            hbAgent(now.add(const Duration(days: 365))), const [], const [],
            now: now),
        AgentState.idle);
    expect(
        deriveAgentState(
            hbAgent(now.add(const Duration(minutes: 6))), const [], const [],
            now: now),
        AgentState.idle);
    expect(
        deriveAgentState(
            hbAgent(now.add(const Duration(minutes: 5))), const [], const [],
            now: now),
        AgentState.running);
    expect(
        deriveAgentState(hbAgent(now.subtract(const Duration(minutes: 35))),
            const [], const [],
            now: now),
        AgentState.running);
    expect(
        deriveAgentState(hbAgent(now.subtract(const Duration(minutes: 36))),
            const [], const [],
            now: now),
        AgentState.idle);
    // 非 String / 非法 / 超大 heartbeat_at 解析转 null 后不判忙。
    for (final Object bad in <Object>[
      1766000000,
      <String, Object>{'at': '2026-12-17T12:00:00Z'},
      <String>['2026-12-17T12:00:00Z'],
      true,
      'not-a-date',
      '999999999999999999999999999999999999999999999999999999',
    ]) {
      final a = Agent.fromJson(<String, dynamic>{
        'agent_id': 'xuse',
        'status': 'Active',
        'presence_state': 'online',
        'heartbeat_status': 'working',
        'heartbeat_at': bad,
      });
      expect(a.heartbeatAt, isNull, reason: '$bad');
      expect(deriveAgentState(a, const [], const [], now: now), AgentState.idle,
          reason: '$bad');
    }
    // heartbeat_status 非 String 转空串, 不判忙。
    for (final Object bad in <Object>[
      1,
      true,
      <String>['working']
    ]) {
      final a = Agent.fromJson(<String, dynamic>{
        'agent_id': 'xuse',
        'status': 'Active',
        'presence_state': 'online',
        'heartbeat_status': bad,
        'heartbeat_at': '2026-12-17T12:00:00Z',
      });
      expect(deriveAgentState(a, const [], const [], now: now), AgentState.idle,
          reason: '$bad');
    }
  });
  test('lease fail-closed: null/unparseable expiry never running (B1)', () {
    final now = DateTime.utc(2026, 12, 17, 12);
    const noExpiry = Agent(
        agentId: 'guse',
        name: 'guse',
        status: 'Active',
        presenceState: 'online',
        leaseTaskId: 'T-1',
        leaseAttemptId: 'T-1#1');
    expect(deriveAgentState(noExpiry, const [], const [], now: now),
        AgentState.idle);
    expect(hasActiveLease(noExpiry, now: now), isFalse);
    for (final Object bad in <Object>[1766000000, 'junk', true]) {
      final a = Agent.fromJson(<String, dynamic>{
        'agent_id': 'guse',
        'status': 'Active',
        'presence_state': 'online',
        'lease_task_id': 'T-1',
        'lease_attempt_id': 'T-1#1',
        'lease_expires_at': bad,
      });
      expect(a.leaseExpiresAt, isNull, reason: '$bad');
      expect(deriveAgentState(a, const [], const [], now: now), AgentState.idle,
          reason: '$bad');
    }
    // 到期时刻本身不算持有 (isAfter 严格)。
    final atExpiry = Agent(
        agentId: 'guse',
        name: 'guse',
        status: 'Active',
        presenceState: 'online',
        leaseTaskId: 'T-1',
        leaseAttemptId: 'T-1#1',
        leaseExpiresAt: now);
    expect(hasActiveLease(atExpiry, now: now), isFalse);
  });
  test('stale blocked + valid lease: running by lease, label predicate (B2)',
      () {
    final now = DateTime.utc(2026, 12, 17, 12);
    final a = Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'online',
        heartbeatStatus: 'blocked',
        heartbeatAt: now.subtract(const Duration(hours: 2)),
        leaseTaskId: 'T-9',
        leaseAttemptId: 'T-9#1',
        leaseExpiresAt: now.add(const Duration(minutes: 30)));
    expect(
        deriveAgentState(a, const [], const [], now: now), AgentState.running);
    // 标签分支靠这两个谓词: 新鲜 blocked 为假 -> 不标卡住待解,
    // 有效租约真 -> 标持有租约。
    expect(hasFreshHeartbeat(a, now: now), isFalse);
    expect(hasActiveLease(a, now: now), isTrue);
    // 新鲜 blocked 才标卡住待解。
    final freshBlocked = Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'online',
        heartbeatStatus: 'blocked',
        heartbeatAt: now);
    expect(hasFreshHeartbeat(freshBlocked, now: now), isTrue);
    // 心跳不新鲜且无租约 -> idle, 不冒充忙。
    final staleOnly = Agent(
        agentId: 'xuse',
        name: 'xuse',
        status: 'Active',
        presenceState: 'online',
        heartbeatStatus: 'blocked',
        heartbeatAt: now.subtract(const Duration(hours: 2)));
    expect(deriveAgentState(staleOnly, const [], const [], now: now),
        AgentState.idle);
  });

  test('member self-report labels: runtime and model, unreported honest', () {
    const cloud = Agent(
      agentId: 'guse',
      runtimeLocation: 'cloud',
      modelName: 'Muse Spark',
      modelProvider: 'Meta',
    );
    expect(cloud.runtimeLabel, '云端常驻');
    expect(cloud.modelLabel, 'Muse Spark · Meta');
    const local = Agent(agentId: 'cursor', runtimeLocation: 'local');
    expect(local.runtimeLabel, '本地');
    expect(local.modelLabel, '未上报');
    const silent = Agent(agentId: 'old');
    expect(silent.runtimeLabel, '未上报');
    expect(silent.modelLabel, '未上报');
    final parsed = Agent.fromJson(<String, dynamic>{
      'agent_id': 'guse',
      'runtime_location': 'cloud',
      'model_name': 'Muse Spark',
      'model_provider': 'Meta',
    });
    expect(parsed.runtimeLocation, 'cloud');
    expect(parsed.modelName, 'Muse Spark');
  });

  test('status light colors: idle green, running yellow, offline red', () {
    expect(agentStateColor(AgentState.idle), AppColors.statusGreen);
    expect(agentStateColor(AgentState.running), AppColors.statusYellow);
    expect(agentStateColor(AgentState.offline), AppColors.statusRed);
    expect(agentStateColor(AgentState.waiting), AppColors.statusAmber);
    expect(AppColors.statusYellow, isNot(AppColors.statusAmber));
  });
}
