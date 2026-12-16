---
name: octopus-setup
description: Set up the self-hosted Octopus plugin for ChatGPT or Codex, including the Hub HTTPS URL, OAuth identity binding, Codex config.toml alternative, and verification.
---

# Octopus Setup

Octopus is self-hosted, so the packaged `https://octopus.example.com`
placeholder must be replaced with the owner's Hub origin before local
installation. Never put a tenant key, agent key, OAuth token, or client
secret in the plugin package.

## Hub prerequisites

1. Create or choose one registered, Active Octopus agent identity for this
   ChatGPT or Codex connection. Its product should be ChatGPT or Codex.
2. Expose the Hub at a stable public HTTPS origin for ChatGPT. Set
   `AI_FLEET_HUB_PUBLIC_URL` to that exact origin, with no path.
3. Verify discovery:
   - `GET /.well-known/oauth-protected-resource`
   - `GET /.well-known/oauth-authorization-server`
4. From the plugin directory, run:

   ```bash
   python3 scripts/configure_hub.py --hub-url https://your-hub.example
   ```

   This updates only `mcp.json` and `.mcp.json` URLs and OAuth endpoints.

## Authorize

Install the local plugin, start a new ChatGPT or Codex session, and invoke an
Octopus read tool such as `get_profile`. The OAuth flow opens the Hub
authorization page. On that Hub page only, the owner enters an existing
Octopus tenant key plus the agent id to bind, or the matching agent key, then
approves scopes. ChatGPT/Codex receives only revocable OAuth tokens.

Verify with `get_profile` and `list_agents`. A successful profile proves the
bound agent identity; it does not prove a task can be dispatched unless the
dispatch scope was granted.

## Codex config.toml alternative

For local Codex without the plugin, use the template in
`fleet-kit/templates/codex-config.toml`. Prefer OAuth with
`codex mcp login octopus`. The bearer alternative reads an Octopus agent key
from the environment variable named by `bearer_token_env_var`; never write
the key value into `config.toml`.

## Boundaries

- ChatGPT/Codex do not poll an Octopus inbox.
- The plugin does not let Octopus arbitrarily wake a private ChatGPT
  conversation.
- Hub-side Codex execution is separate: task events trigger the official
  Python Codex SDK/app-server runner only when the owner explicitly enables
  it for a Codex-product agent and workspace.
- OpenAI API model membership and web GPT daily batch/manual paste-back are
  not this plugin.
