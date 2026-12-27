---
title: "AICTX CLI Usage"
description: "Public AICTX commands for setup, agent lifecycle, diagnostics, inspection, and cleanup."
---

[Local agent teams](TEAM.md) use the optional `team` MCP profile (core plus `aictx_team`) or CLI. The board lives in the common Git directory under `aictx-team/board.sqlite3`. Client hooks require explicit installation in each checkout.

# Usage

## Shared decisions

Use `aictx decision add ID --why TEXT --file PATH --test PATH`, `decision show --file PATH` and `decision check --base REV` without init. See [running focused checks](DECISIONS.md).

## Task transfers

Run `aictx init --workflow transfer` to install compact guidance. All transfer actions accept `--repo PATH` and print JSON. The CLI and MCP share one local store. Read the [complete protocol](TRANSFERS.md).

| Command | Effect |
|---|---|
| `aictx transfer list [--offset N]` | List up to ten task IDs |
| `aictx transfer start ID --goal TEXT` | Create a task, optionally with repeated `--depends-on ID` |
| `aictx transfer resume --goal TEXT` | Find one matching unfinished task or return `continuity: false` |
| `aictx transfer observe ID --file PATH` | Record an unreviewed edit for recovery. Refresh the revision before checkpointing |
| `aictx transfer resume ID [--brief or --full]` | Inspect the current task and drift |
| `aictx transfer checkpoint ID --revision N` | Update progress with `--status`, `--summary`, `--next-action`, `--decision`, `--failure` or repeated `--file` |
| `aictx transfer check ID --revision N --label NAME -- COMMAND` | Capture a local process exit against scoped files |
| `aictx transfer finish ID --revision N --status success\|failure --summary TEXT` | Record an outcome |
| `aictx transfer history ID [--revision N]` | List revisions or inspect one historical snapshot |

Supply `--agent-id NAME` on writes. Use `--help` on an action for exact parameters.

## Classic reference

Select `aictx init --workflow classic` for the following resume/finalize workflow. Setup and cleanup commands are shared.

## Main commands

| Command | Audience | Purpose |
|---|---|---|
| `aictx install` | human/setup | Prepare AICTX runtime/global integration. |
| `aictx init` | human/setup | Initialize one repository and generated agent guidance. |
| `aictx resume --repo . --task "<goal>" --json` | agent | Build the repo-local continuity capsule before work. |
| `aictx finalize --repo . --status success|failure --summary "<summary>" --json` | agent | Persist factual evidence after work. |
| `aictx doctor --repo . --json` | human/CI | Inspect health and recommended repair actions. |
| `aictx view --repo .` | human/agent | Generate local Markdown/Mermaid continuity reports. |
| `aictx clean --repo .` | human | Remove AICTX-managed repo files/blocks. |

## Normal setup

```bash
pip install aictx
aictx install
aictx init
```

For scripts or CI:

```bash
aictx install --yes
aictx init --repo . --yes
```

For first-run details, see [Quickstart](QUICK-START.md) and [Installation](INSTALLATION.md).

## Agent lifecycle

At task startup, agents should pass only the work goal to `--task`:

```bash
aictx resume --repo . --task "fix the parser recovery bug" --json
```

Do not include metrics schemas, benchmark instructions, final-answer format rules, or unrelated prompt wrapper text in `--task`.

After meaningful work:

```bash
aictx finalize --repo . --status success --summary "Fixed parser recovery and ran focused parser tests" --json
```

Use failure status when work did not complete:

```bash
aictx finalize --repo . --status failure --summary "Blocked by failing dependency install; no repo files changed" --json
```

## Inspect and diagnose

```bash
aictx doctor --repo . --json
aictx view --repo .
aictx view --repo . --json
```

`doctor` is read-only. It checks install/init state, runner files, RepoMap status, capture quality, contract compliance health, lifecycle gaps, and stale or obsolete continuity.

`view` writes:

```text
.aictx/reports/continuity-view.md
.aictx/reports/continuity-map.mmd
```

## Advanced supported commands

These commands are supported for inspection, setup variants, and diagnostics. They are not part of the first-run path:

```bash
aictx mcp status --repo .
aictx mcp install --repo .
aictx portability status --repo . --json
aictx portability compact --repo . --apply --json
aictx map status
aictx map refresh
aictx map query "startup banner"
aictx guard ...
aictx steer ...
```

See:

- [MCP](MCP.md)
- [Portability](PORTABILITY.md)
- [RepoMap](REPOMAP.md)
- [Continuity Guard](CONTINUITY_GUARD.md)
- [Steer Guard](STEER_GUARD.md)

## Legacy/internal compatibility

These surfaces are compatibility-only or internal. They are not part of the normal product path and should not be presented as onboarding commands:

- `suggest`, `reuse`, `next`, `reflect`
- task-memory and message-memory commands
- broad `internal ...` commands
- memory-graph and old wrapper scripts
- old report variants not covered by the main `doctor` / `view` flow

They may remain temporarily for compatibility, diagnostics, or migration work, but new users and supported agents should use the main lifecycle commands above.

Do not run exploratory AICTX commands during normal agent startup. Use exactly one continuity query, then finalize at the end.

## Cleanup

Remove repo-local AICTX-managed files and blocks:

```bash
aictx clean --repo .
```

Remove global AICTX-managed setup:

```bash
aictx uninstall
```

For file details, see [What AICTX writes](WHAT-AICTX-WRITES.md).
