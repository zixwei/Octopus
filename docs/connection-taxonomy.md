# Connection taxonomy (2026-12-18, owner decision)

Octopus is an agent communication tool. It supports no model itself:
no inference, no model entry, no model billing. Connections are
classified by instance, not by brand.

## Classes

| Class | Test | Examples | In the app |
|---|---|---|---|
| Member (agent body) | Own identity, memory, tasks; can be dispatched and woken | Muse, Grok Bot, Manus, Cue (cloud); Antigravity, Cursor, Claude Code (local) | Workbench member list, chat, task cards, leases |
| Tool | Never replies to anything; only called by a member | GitHub, Gmail, Notion, Runway, model API keys lent to members | Tools entry; no chat box, no @, no dispatch; status, permissions, call log only |
| Channel | Only carries messages in/out | WhatsApp, wake email, notifications | Settings; no home entry |

Cloud vs local is an attribute of a member, not a class: the member
card shows a cloud-resident or local badge plus online state. A local
member connects outbound to the cloud Hub through a thin connector;
offline members are greyed out and their tasks queue in the cloud.

A model is an attribute of a member, never an Octopus asset. Members
self-report `runtime_location` (`cloud`/`local`), `model_name`, and
`model_provider` on heartbeat (`POST /agents/{id}/heartbeat`, all
optional). The status card shows "not reported" until a member
reports; Octopus never guesses. Model API keys a user lends to
members are tools, called from the member side.

## Home navigation (merged)

Six entries: Workbench, Tasks, Tools, Permissions, Skillpedia,
Resources. Member roster management lives in the Workbench (add,
remove, online state, status card on the member). Search is in the
top bar; memory is a Resources tab. There is no Members entry, no
Model entry, and no mixed Connectors list.

## Compatibility

Hub protocol changes are additive only: new heartbeat fields are
optional, old clients keep working, and existing members stay
connected. Cloud slimming (cutting the local layer) triggers only
after the fleet has moved into Octopus.
