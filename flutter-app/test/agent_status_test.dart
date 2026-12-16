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
