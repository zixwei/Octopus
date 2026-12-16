#!/usr/bin/env python3
"""Point the self-hosted Octopus plugin at one Hub origin.

Only public URLs are written. Credentials and OAuth tokens are never read or
stored by this script.
"""
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse


def validate_hub_url(raw: str) -> str:
    value = raw.strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise SystemExit("Hub URL must not contain credentials, query, or fragment")
    if parsed.path not in ("", "/"):
        raise SystemExit("Hub URL must be an origin with no path")
    loopback = (parsed.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme == "https" and parsed.hostname:
        return value
    if parsed.scheme == "http" and loopback:
        return value
    raise SystemExit("Hub URL must be HTTPS, or HTTP on loopback for local Codex")


def update_file(path: Path, hub_url: str) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"]["octopus"]
    server["url"] = f"{hub_url}/mcp"
    auth = server["extensions"]["com.openai"]["auth"]
    auth["authorizationUrl"] = f"{hub_url}/oauth/authorize"
    auth["tokenUrl"] = f"{hub_url}/oauth/token"
    auth["registrationUrl"] = f"{hub_url}/oauth/register"
    auth["resource"] = f"{hub_url}/mcp"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub-url", required=True, help="Hub origin, e.g. https://hub.example")
    args = parser.parse_args()
    hub_url = validate_hub_url(args.hub_url)
    root = Path(__file__).resolve().parents[1]
    update_file(root / "mcp.json", hub_url)
    update_file(root / ".mcp.json", hub_url)
    print(f"Octopus plugin MCP URL set to {hub_url}/mcp")


if __name__ == "__main__":
    main()
