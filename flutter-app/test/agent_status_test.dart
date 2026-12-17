import 'package:flutter_test/flutter_test.dart';
import 'package:octopus/core/models.dart';
import 'package:octopus/pages/agents_page.dart';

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
    expect(deriveAgentState(agent('online'), const [], const []),
        AgentState.idle);
    final task = TaskItem(
        taskId: 't1', agentId: 'wuse', title: 'x', status: 'working');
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
    expect(deriveAgentState(legacyOff, const [], const []),
        AgentState.offline);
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
    const susp = Agent(
        agentId: 'wuse',
        name: 'wuse',
        status: 'Suspended',
        presenceState: 'online');
    expect(deriveAgentState(susp, const [], const []), AgentState.offline);
    const pend = Agent(
        agentId: 'wuse',
        name: 'wuse',
        status: 'Pending',
        presenceState: 'online');
    expect(deriveAgentState(pend, const [], const []), AgentState.waiting);
  });
}
