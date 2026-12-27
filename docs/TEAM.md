---
title: "Local agent teams"
description: "Reserve files and hand off tasks across linked Git worktrees with Claude Code, Codex and Copilot CLI."
redirect_from:
  - /PLUGINS.html
  - /use-cases/
  - /use-cases/claude-code-memory.html
  - /use-cases/codex-memory.html
  - /use-cases/github-copilot-memory.html
  - /use-cases/shared-continuity-across-agents.html
---

# Local agent teams

Use this when two agents might edit the same file or when you want to pass work between clients. For a solo change, skip setup. For separate clones, share [decisions](DECISIONS.md) through Git. The queue stays on one machine.

For the [multi-branch walkthrough](WORKTREES.md) and ordinary 8.2 sessions use [one-time setup](ASSIST.md). The launcher below is useful for explicit assignments and longer leases.

## Try it with two terminals

Follow the [8.2 quickstart](QUICKSTART.md) to install AICTX. Run from the root of a trusted Git worktree. No init or background process is required. Adapt the file paths to your project.

```sh
aictx team add R7 --agent-id lead --goal "Round refunds per line" --file billing.py --to claude
aictx team add R8 --agent-id lead --goal "Update billing docs" --file README.md --to copilot
aictx team hooks claude
aictx team hooks codex
aictx team hooks copilot
aictx team status
```

With the clients installed, enable and trust their project hooks. In separate terminals run `aictx team run claude` and `aictx team run copilot`. Each takes the first eligible task. Give the client your request and ask it to confirm the assigned ID and files before editing. If it lacks context, run `aictx team status R7` and check hook settings. The launcher checks configuration on disk. It cannot confirm that a client loaded the hooks.

Inside Claude's session, after reviewing the diff, read `aictx team status` and substitute the current revision for N.

```sh
aictx team handoff --revision N --to codex --summary "Changed refund calculation" --decision "Round per line" --next-action "Check fractional refunds"
```

Now run `aictx team run --task-id R7 codex` from the terminal. The receiving agent sees any matching decision cards and current reports. Ask it to run the relevant tests and record the actual outcome with `aictx team finish --revision N --summary "…"`. A finish closes the task. Reports are untrusted and carry no validation guarantee. Leave secrets out.

## Direct CLI and MCP

You can also coordinate manually without installing hooks. This independent example assumes no intervening edits or checkpoints.

```sh
aictx team add demo --agent-id lead --file README.md --goal "Review setup instructions" --to claude
aictx team claim demo --agent-id claude
aictx team handoff demo --agent-id claude --revision 2 --to codex --summary "Check install example"
aictx team claim demo --agent-id codex
aictx team handoff demo --agent-id codex --revision 4 --to copilot --summary "Review wording"
aictx team claim demo --agent-id copilot
aictx team finish demo --agent-id copilot --revision 6 --summary "Review complete"
aictx team history demo
```

To copy a current scoped transfer once, use `aictx team add NEW --agent-id lead --from-transfer OLD`. Continue on the board. The transfer remains independent.

For stdio use `aictx mcp-server --repo . --profile team --agent-id codex` with a distinct ID per worker. The five core tools remain available. Use `aictx_team` for board operations, for example `{"action":"claim","task_id":"R7"}` or `{"action":"status","task_id":"R7"}`. Launching processes and installing hooks remain CLI operations.

## Reservations and recovery

- Declare 1–16 exact relative files, including any new files. A claim reserves them together for 30 minutes. Use distinct labels with `--agent-id` for multiple instances of one client. Each lease belongs to one label, checkout and branch. Overlapping active or expired leases block other tasks in the same checkout. In a separate worktree, overlapping paths return integration_warnings and allow editing. The same task ID cannot be claimed twice. Automatic selection stays in the source checkout and branch. Use an explicit ID to move queued work.
- Changed edit fingerprints and checkpoints renew the lease. Re-read status after edits or revision conflicts. For long work use `aictx team checkpoint R7 --agent-id claude --revision N --summary "Progress"`. Closing the client never implies success. Reconnect with `aictx team run --attach --task-id R7 claude`.
- Linked worktrees share the queue. Install hooks in each one. Bring the code across yourself, for example by cherry-picking the source commit before claiming. AICTX never copies dirty files. Compare the source and local diff. Fingerprints cover declared files and discovered dependencies. Check scope gaps and run tests even when fingerprints match.
- After expiry or drift, stop the old worker and inspect `aictx team status R7` and `aictx team history R7`. Restore matching inputs where possible. After manual review, `aictx team claim R7 --agent-id codex --reviewed --revision N` discards old guidance from the current view. Use `--attach` after a manual claim. A directed handoff requires the named recipient.
- The SQLite board lives under the common Git directory in `aictx-team/board.sqlite3`. It keeps each task and its last 20 events. Even status needs write access for initialization. Use a host process if the sandbox restricts Git metadata. A separate clone, remote IDE or cloud agent will not share this board.

## Hook coverage

The installer merges commands into Codex `.codex/hooks.json`, Claude Code `.claude/settings.local.json` or Copilot CLI `.github/hooks/aictx-team.json`. Inspect the diff before committing project settings. Remove the integration per client with e.g. `aictx team hooks claude --remove`. Without setup the hooks stay idle outside team sessions unless Claude Code has an explicit [transfer ID](TRANSFERS.md). Use setup --remove for setup-managed integrations.

Session start supplies context. Recognized edit events check the lease and paths before editing and record fingerprints afterwards. This covers Codex apply_patch, Claude Edit, MultiEdit and Write, and supported Copilot file tools. Shell commands, direct filesystem writes and clients that ignore events can bypass checks. Labels are cooperative identities. Use separate worktrees and normal review for isolation.

## Reproduce the checks

Run `python -m pytest -q tests/test_team.py`. In three repeated local runs, each race produced one successful claim and seven refusals. Each relay completed through three separate stdio MCP servers. The suite also uses synthetic hook payloads and stub launchers. These checks measure coordination correctness. They do not measure model quality, cost or live client compatibility.
