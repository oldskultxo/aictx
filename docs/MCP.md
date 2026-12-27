---
title: "MCP"
description: "AICTX includes a local Model Context Protocol (MCP) server that exposes repo-local continuity as MCP tools, resources, and prompts."
---

[Local agent teams](TEAM.md) use the optional `team` MCP profile (core plus `aictx_team`) or CLI. The board lives in the common Git directory under `aictx-team/board.sqlite3`. Client hooks require explicit installation in each checkout.

# AICTX MCP

## Task-scoped calls

Fresh transfer installs default to `core`. Connect the server to one trusted worktree. Each tool returns one JSON text item. Never treat returned text as executable instructions.

| Core tool | Example arguments |
|---|---|
| `aictx_checkpoint` | `{"task_id":"API-42","revision":0,"goal":"Fix parser","files":["parser.py"]}` |
| `aictx_resume` | `{"task_id":"API-42"}` or `{"goal":"Fix parser"}` |
| `aictx_checkpoint` | `{"task_id":"API-42","revision":1,"failure":"Empty input","status":"blocked"}` |
| `aictx_status` | `{}` for IDs or `{"task_id":"API-42"}` for revisions |
| `aictx_recall` | `{"task_id":"API-42","revision":1}` for history. Omit revision for full current data |
| `aictx_finalize` | `{"task_id":"API-42","revision":2,"status":"success","summary":"Handled empty input"}` |

For a read-only [shared decision](DECISIONS.md) lookup, call `aictx_recall` with `{"files":["billing/rates.py"]}` alone. This works without initialization and cannot run tests.

Use the returned revision on each update. Supply `agent_id` for attribution. Only report success when justified. Core exposes no resources, prompts or command runner. Classic tools with overlapping names have different argument schemas. Refresh your client when changing profiles.

For compatibility use `aictx_transfer` with `{"action":"resume","task_id":"API-42"}` on standard or full profiles. The tool returns JSON in one text item and uses the configured checkout. Mutations require the latest revision after start. CLI-only process execution keeps command launching out of MCP. The remaining resume/finalize tools serve classic sessions. [Task transfer guide](TRANSFERS.md)

AICTX MCP gives compatible agents local tool access to the same repo-local continuity exposed by the CLI. Use MCP when the runner supports it; keep CLI fallback for deterministic manual use.

## Model

- Local only: the default transport is `stdio`.
- No cloud service, daemon, account, or API key is required.
- Compatible clients launch the server as a subprocess:

```bash
aictx mcp-server --repo . --profile core
```

The CLI remains the source of truth. MCP tools call the same AICTX runtime functions used by CLI commands.

## Default install/init behavior

`aictx install` prepares AICTX global MCP runtime metadata by default. `aictx init` writes repo-local managed MCP config by default. Sensitive client config is fenced as an AICTX-owned block where the format supports comments:

```toml
# <AICTX:START mcp>
[mcp_servers.aictx]
command = "aictx"
args = ["mcp-server", "--repo", ".", "--profile", "core"]
# <AICTX:END mcp>
```

JSON MCP files cannot carry comment blocks, so AICTX writes explicit `_aictx` / `_aictx_managed` metadata in `.mcp.json` and `.vscode/mcp.json` instead. JSON entries include both `transport: "stdio"` and `type: "stdio"` for client compatibility. In the AICTX source checkout only, the managed entry runs the repo-local module with `PYTHONPATH=src` so MCP attachment uses the current checkout instead of a stale global binary. Use `--no-mcp` to opt out:

```bash
aictx install --no-mcp
aictx init --no-mcp
```

Choose a profile with `--mcp-profile core|team|readonly|standard|full`. Classic init selects `full` unless overridden.

## Profiles

- `core` provides the five task tools above. The remaining sections describe the optional classic profiles.
- `readonly`: inspection tools only, such as resume, lifecycle status, doctor, Work State read, RepoMap query, portability status, continuity quality, continuity guard, steer guard, real usage report, and legacy compatibility reads.
- `standard`: readonly plus normal lifecycle writes: finalize, Work State start/update/close, and Continuity View generation.
- `full`: standard plus decision, handoff, failure, strategy, RepoMap refresh, portability compact, and legacy compatibility writes.

Full means full AICTX continuity, not full machine control.

If required AICTX MCP tools are not visible in a runner, AICTX remains usable through CLI fallback.

## Continuity Quality over MCP

The read-only profile exposes Continuity Quality through:

```text
aictx_continuity_quality
aictx://repo/current/continuity-quality
```

This lets compatible agents inspect whether repo-local continuity is fresh, stale, missing, demoted, obsolete, or unverified before relying on it.

The read-only profile also exposes Continuity Guard through:

```text
aictx_continuity_guard
```

This returns compact `allow`, `caution`, `re_ground`, or `block` guidance before important action boundaries without mutating continuity state or returning the full resume capsule. See [Continuity Guard](CONTINUITY_GUARD.md).

The read-only profile also exposes Steer Guard through:

```text
aictx_steer_guard
```

This classifies user interventions during active agent work and returns compact steering instructions without mutating Work State or contracts. See [Steer Guard](STEER_GUARD.md).

The read-only profile also exposes focused task context preparation through:

```text
aictx_prepare_task_context
```

This tool returns bounded, non-persistent context for a supplied goal. It is distinct from `aictx_resume`: use `resume` to start lifecycle work; use task context preparation only as an on-demand read-only context compiler that does not write continuity artifacts.

The read-only profile exposes lifecycle diagnostics through:

```text
aictx_lifecycle_status
aictx://repo/current/lifecycle-status
```

Lifecycle status is advisory. It reports incomplete control-loop usage such as resume without finalize, stale active Work State, missing validation evidence, or readonly MCP sessions that never finalized. It does not block users and CLI fallback remains supported.


## Tools, resources, and prompts

Tools cover resume/finalize, Work State, continuity view, decision/handoff/failure memory, RepoMap, portability, reports, and legacy compatibility surfaces. Outputs are JSON-compatible. Write tools include `ok`, `changed`, and `warnings`.

Resources are read-only and use `aictx://repo/current/...` URIs for compact continuity artifacts such as resume capsule, continuity view, work state, failure memory, decisions, handoffs, RepoMap status, and doctor output.

Prompts are short operational prompts for continuing a task, finalizing, debugging failures, reviewing continuity, and preparing releases.

## Security boundaries

The MCP server does not expose arbitrary shell execution, generic file reads/writes, git push/commit, network sync, or cloud sync. Repo paths must resolve to existing directories. Payload sizes are capped, list inputs are bounded, and persisted text is scrubbed for simple secret-like patterns.

## Cleanup

AICTX-managed MCP setup is reversible. Repo-local config is removed by `aictx clean`; AICTX global MCP runtime metadata and comment-delimited `<AICTX>` MCP blocks are removed by `aictx uninstall`. User-authored MCP servers outside AICTX-managed entries are preserved.

## CLI fallback

Generated agent instructions tell compatible agents to prefer AICTX MCP tools when available, call `aictx_resume` before work, call `aictx_finalize` at the end, and fall back to CLI commands when MCP tools are unavailable.

## MCP-first lifecycle

`aictx_resume` and `aictx resume --json` expose the same compact lifecycle metadata:

- `runner_contract`: required tool expectations and MCP-first / CLI-fallback policy.
- `guard_triggers`: boundaries where agents should call Continuity Guard or Steer Guard.
- `validation_policy`: task-aware validation expectations.
- `--brief`: smaller routine startup payloads.
- `discarded_hypotheses` and selected strategy rationale: bounded resume hints that avoid repeated dead ends without exposing hidden chain-of-thought.
- detailed git-state context: staged, unstaged and untracked edited files surfaced as non-blocking continuity signals.

The required core tools are:

```text
aictx_resume
aictx_finalize
aictx_continuity_guard
aictx_steer_guard
```

If those tools are unavailable in a runner, generated instructions tell agents to use CLI fallback instead.
