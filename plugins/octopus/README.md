# Octopus plugin for ChatGPT and Codex

This is a local/self-hosted OpenAI plugin package. It is not published to the
OpenAI plugin directory by this repository change.

Layout:

- `plugin.json` and `mcp.json`: portable Agent Plugins package.
- `.codex-plugin/plugin.json` and `.mcp.json`: Codex compatibility layout.
- `skills/octopus-fleet/SKILL.md`: session workflow.
- `skills/octopus-setup/SKILL.md`: onboarding workflow.
- `scripts/configure_hub.py`: replaces the placeholder Hub origin in MCP
  configuration. It writes public URLs only, never credentials.

Before installing, set the Hub origin:

```bash
python3 scripts/configure_hub.py --hub-url https://your-hub.example
```

The Hub must set `AI_FLEET_HUB_PUBLIC_URL` to the same origin. ChatGPT/Codex
then use OAuth 2.1 authorization code + PKCE with Dynamic Client
Registration. The owner binds one registered, Active Octopus agent identity
on the Hub authorization page; ChatGPT/Codex never receives the Octopus
tenant or agent key.

See `docs/chatgpt-codex-connect.md` in the repository root for the full
setup, Codex `config.toml` alternative, Hub-side Codex runner, scopes, and
product/API/manual-fallback boundaries.
