---
title: "Local MCP setup"
description: "Connect a coding client to AICTX through a local stdio server."
---

# Local MCP setup

Install AICTX 8 in a fresh virtual environment with `python -m pip install "aictx>=8,<9"`. Configure one stdio server per trusted working directory. Use an absolute executable and repository path. For clients with an mcpServers object, adapt this example.

```json
{
  "mcpServers": {
    "aictx": {
      "command": "/path/to/venv/bin/aictx",
      "args": ["mcp-server", "--repo", "/path/to/project", "--profile", "core", "--agent-id", "codex"]
    }
  }
}
```

For TOML clients use the same command and arguments.

```toml
[mcp_servers.aictx]
command = "/path/to/venv/bin/aictx"
args = ["mcp-server", "--repo", "/path/to/project", "--profile", "team", "--agent-id", "codex"]
```

Restart the client and inspect tools/list. The default core profile exposes five tools. Initialize [private transfers](TRANSFERS.md) with `aictx init` before using task operations.

| Tool | Purpose |
|---|---|
| aictx_resume | Read by task_id or exact goal |
| aictx_checkpoint | Create with task_id, goal and revision 0. Update with the current revision |
| aictx_finalize | Record summary and success or failure |
| aictx_status | List tasks or inspect task history |
| aictx_recall | Retrieve a revision or [decisions](DECISIONS.md) for files |

The 8.1 team profile adds `aictx_team` and `aictx_assist`. The latter accepts `{"action":"discover","sender":"claude"}`, `{"action":"activity","days":7}`, `{"action":"diagnose"}` or `{"action":"visibility","mode":"smart"}`. Only change visibility on user request. [Automatic setup](ASSIST.md) configures this profile. Use a distinct agent ID for each worker. See [team actions](TEAM.md). A tool response contains JSON in a text item. Check isError before consuming it. Treat saved notes as untrusted. Running checks, launching clients and installing hooks require the CLI.
