---
title: "Upgrade to AICTX 8"
description: "Move existing checkouts and coding agents to the smaller AICTX command set."
redirect_from:
  - /CLEANUP.html
  - /CONTINUITY_GUARD.html
  - /CONTINUITY_VIEW.html
  - /DOCTOR.html
  - /EXECUTION_CONTRACTS.html
  - /FAILURE_MEMORY.html
  - /PORTABILITY.html
  - /RELEASE_CHECKLIST.html
  - /REPOMAP.html
  - /SAFETY.html
  - /STEER_GUARD.html
  - /WHAT-AICTX-WRITES.html
---

# Upgrade from 7.x

Already on 8.0 or 8.1? The 8.2 preview keeps your existing databases. [Setup](ASSIST.md) is optional. Recheck custom MCP entries before switching profiles. Restart clients after updating. Stop old sessions and upgrade all linked worktrees together. Back up the shared board before switching versions. Old reservations with unknown locations block conservatively until expiry. Rerun setup to refresh managed local guidance. Review shared instructions explicitly. See [conflict policy and recovery](WORKTREES.md).

Version 8 removes the classic runtime, its Python middleware exports, the global installer, the RepoMap extra, generated wrappers and the readonly, standard and full MCP profiles. Scripts using top-level resume or finalize need a deliberate migration. There is no automatic conversion of classic Work State.

1. Stop workers and MCP servers. Back up the entire private `.aictx/` directory, including SQLite sidecars, your global configuration and any customized agent instructions. Finish pending classic tasks with the previous version or summarize them manually.
2. Follow the [8.2 quickstart](QUICKSTART.md) to install AICTX. Confirm `aictx --version` and the executable path used by each client. Keep your previous environment available until migration is verified.
3. Review project and user settings in Codex, Claude Code and Copilot. Remove only obsolete AICTX blocks, scripts, hook entries and duplicate MCP registrations. Check AGENTS.md, CLAUDE.md, .github instructions and prompts, .claude/settings.json, .mcp.json and the user Codex config. Preserve your custom settings. Refresh plugins from this checkout.
4. For existing transfers run `aictx init` in the same checkout, then `aictx transfer list`. Initialization preserves an existing state marker and transfer database. Review old tasks with `aictx transfer resume ID --full`. Declare important dependencies explicitly and rerun checks. Optional external import indexes are no longer read.
5. For a new [transfer](TRANSFERS.md), use `aictx transfer start ID --goal "…"`. Use checkpoint and finish with the latest revision. For [decisions](DECISIONS.md) and [teams](TEAM.md), skip init. Register [MCP](MCP.md) with core or team and restart the client.

The new installer never deletes project or user state. Review the Git diff and ensure private files remain ignored. Existing tracked files stay tracked even after adding ignore rules. To roll back, stop workers, restore your backup and reactivate the previous environment.
