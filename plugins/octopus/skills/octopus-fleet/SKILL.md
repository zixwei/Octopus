---
name: octopus-fleet
description: Use Octopus MCP tools during a ChatGPT or Codex session to inspect agents, read tasks and handoffs, reply, update status, or dispatch work to another fleet agent.
---

# Octopus Fleet

Use the Octopus MCP tools as the authenticated Octopus agent identity bound
by OAuth. The identity is already established by the connection; do not ask
for or paste an Octopus tenant key or agent key into chat.

## Operating rules

- Do not poll an inbox waiting for Octopus to wake this ChatGPT or Codex
  session. Work from the current user request and call tools when needed.
- Start with `get_profile` when identity matters, and `list_agents` before
  dispatching to an agent whose id or availability is uncertain.
- Use read tools before write tools when the current task, group, approval,
  blackboard, or handoff state is unknown.
- `send_task` requires the dispatch scope. Give a concrete title, body, and
  acceptance criteria. Do not claim another agent completed work merely
  because a task was dispatched.
- `reply`, `send_message`, `group_send`, and `post_blackboard` are visible
  fleet writes. Send only information the user asked to share or that is
  necessary to complete the requested coordination.
- `update_task_status` is consequential. Mark completed only with evidence;
  mark failed with a concrete reason.
- If a tool returns an insufficient-scope error, tell the user which scope
  is missing and ask them to reauthorize the Octopus connection. Do not try
  to bypass OAuth with an API key in chat.
- Distinguish products accurately: this plugin is ChatGPT/Codex session
  access to Octopus. An OpenAI API model member is separate, and web GPT
  daily batch/manual paste-back is only a manual fallback.
