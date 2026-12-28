---
title: "Use AICTX in a normal agent session"
description: "Configure local hooks, discover unfinished work, tune notices and inspect a private activity report."
---

# Use AICTX in a normal agent session

## Enable 8.2 once per trusted checkout

Start with the [8.2 quickstart](QUICKSTART.md). Confirm `aictx --version` prints 8.2.0 and make sure the clients can find the same executable on PATH. At the root of your project run:

```sh
aictx setup
aictx diagnose
```

On first setup, AICTX detects codex, claude and copilot on PATH. To choose clients explicitly, use `aictx setup --client claude --client codex --client copilot`. Configure each linked worktree separately. Restart each client and review the project, hooks and MCP server before trusting them. A config file on disk cannot prove that a client loaded it.

## Local or shared installation

**Local by default.** From 8.1.1, `aictx setup` creates missing guidance, hooks and [team MCP settings](MCP.md). It excludes the new files using anchored paths in Git’s local info/exclude. It leaves .gitignore alone. Review the files listed under `changed` directly, since Git normally hides them. Existing project files appear under `skipped`. Review skipped paths carefully. A skipped hook, instruction or MCP file may leave that feature unavailable.

**Shared by choice.** Run `aictx setup --shared` to allow merging into existing files, including tracked ones. This also removes this checkout’s integration exclusions, including those for previously configured clients. Review `git status -uall` and the file contents before staging individual files. Keep personal settings and credentials private. AICTX never stages or commits files. Existing ignore rules still apply.

Git info/exclude applies across linked worktrees. AICTX keeps separate blocks per checkout and skips paths already visible as untracked files in another linked checkout. A new file at the same path in a sibling worktree can also be ignored. Check with `git check-ignore -v AGENTS.md`. Another checkout’s local block can keep a shared path hidden. Remove local integrations before switching to a branch that tracks those paths.

**Adding worker cleanup to an existing installation.** After installing a build with this fix, rerun `aictx setup` in each managed checkout with your original options (including `--shared` or `--no-mcp` if used). For standalone hooks rerun `aictx team hooks claude` or `aictx team hooks codex`. Review skipped files, restart the clients and approve any hook changes. For setup-managed clients, `aictx diagnose` reports incomplete hooks until the new entries are present. Old worker reservations without a session mapping can take up to five minutes to expire.

**Upgrading from 8.1.0.** Existing files and .gitignore entries stay in place. To recreate integrations locally, review old changes, run `aictx setup --remove` then `aictx setup`. Removal of managed entries in tracked files requires `aictx setup --remove --shared`.

| Client | Guidance | Hooks | MCP |
|---|---|---|---|
| Codex | AGENTS.md | .codex/hooks.json | .codex/config.toml |
| Claude Code | CLAUDE.md | .claude/settings.local.json | .mcp.json |
| Copilot CLI | .github/copilot-instructions.md | .github/hooks/aictx-team.json | .mcp.json |

Setup refuses linked settings. Shared merges reject malformed files and incompatible aictx MCP definitions. Use `--no-mcp` to manage the server yourself. Repeating setup preserves your visibility choice. Use `aictx setup --remove` to remove integrations added by setup in this checkout. Review customized blocks first. Removal drops this checkout’s integration exclusions. Private data, its /.aictx/ exclusion and separately installed hooks remain. Use `aictx init` alone if you only need private transfers.

## Ask the agent

| Request | Expected action |
|---|---|
| “Continue the refund work Claude left.” | Discover by sender and relevant goal words or files. Ask if more than one task matches. |
| “Save our rounding decision and hand this to Codex.” | Record the rationale, files and next action explicitly. Use a directed team handoff for a claimed task. |
| “Tell me only when something needs review.” | Set visibility to silent and keep warnings. |
| “What did AICTX do over the last week?” | Read activity for seven days and explain the counts. |

The coding agent interprets the request. AICTX provides deterministic operations. Clients decide which tools to invoke and what appears in chat. You can also use these commands directly.

```sh
aictx discover --sender claude --query refund
aictx discover --file billing.py
aictx visibility smart
aictx activity --days 7
```

Discovery searches local transfers and team work for this checkout and branch. Use [overview](WORKTREES.md) to locate other worktrees and explicit team IDs. It compares the last reporting agent, exact goal words (case-insensitive) and any supplied file. Agent labels must be supplied when recording work. A unique match is checked for drift. Multiple matches return up to ten candidates. No match implies no handoff. Discovery never claims a job. For a known ID use [transfer resume](TRANSFERS.md) or [team status](TEAM.md).

Without goal words, discovery also returns up to ten recent file observations, filtered from the latest 100. These are leads for reviewing a diff. Observations are filtered to the current branch and worktree. A pending observation may only be an attempted edit. If only observations match, the outcome is partial. Matching hashes tell you nothing about intent, ownership today or test outcomes.

## During edits

Ordinary sessions need no launcher after setup. Supported pre-edit events reserve all requested files together for five minutes on the local Git board. Other sessions in the same checkout must wait or choose another file. In another linked worktree, overlapping paths produce a warning and editing can continue. When the client sends `SessionEnd`, AICTX releases the automatic reservations of the parent and its workers in this checkout, including any workers whose stop event was missed. Other sessions, other clients and explicit team leases keep their reservations. A crash without either event leaves the reservations to expire.

### One worker per request

With [Claude Code](https://code.claude.com/docs/en/hooks#subagentstop), worker A reserves `billing.py` on its first edit. Worker B cannot edit it while A holds the reservation. When `SubagentStop` identifies A, B can retry immediately. The parent and other workers keep their files.

[Codex](https://developers.openai.com/codex/hooks/) documents the parent session ID for subagents and an `agent_id` on `SubagentStop`. Its `PreToolUse` contract does not guarantee an `agent_id`. When edit events omit it, siblings and the parent share one identity. AICTX cannot block overlapping edits between them or safely release that shared reservation on a worker stop. Use separate sessions or worktrees for parallel edits in that case. A stop without a worker ID never frees the parent. Copilot hooks are unchanged.

Releasing a reservation preserves observations. An observed edit records a path, fingerprint, time and pseudonymous owner. Only new fingerprints count as observations. Older records age out of discovery after 30 days and are pruned on edit activity.

Explicit [team tasks](TEAM.md) keep their own 30-minute lease and reviewed recovery rules. If there is unfinished team work at startup, the hook supplies a session label. The agent can pass it to `aictx team claim ID --agent-id NAME --session LABEL` or the equivalent MCP call to bind the session to that scope. Closing the session never finishes the task. Without a startup label use `aictx team run` or its attach option. A missing session identifier blocks automatic reservations on recognized edits. For long-running work use explicit tasks.

The client must deliver usable session IDs and tool events and permit writes to the common Git directory. Agents sharing a session and agent ID share a reservation identity. Shell writes, unsupported tools and clients with disabled hooks can bypass the guard. Use distinct worktrees for isolation. Existing tools may charge for their own context and model calls.

## Visibility and evidence

- **smart** is the default. Routine starts and unrelated edits produce no informational hook output. Matching decisions, useful reads and saved handoffs give the agent concise notices.
- **silent** suppresses informational presentation requests. Decisions remain available as context. Conflicts and review warnings remain active.
- **verbose** adds diagnostic context on supported events. It does not record transcripts.

Ask the agent to explain notices in your language. If a client omits the message, inspect `aictx diagnose` and `aictx activity`. Diagnose reports configuration and observed starts by client over 30 days. Start counts also include resumed sessions.

The checkout journal in `.aictx/activity.sqlite3` stores timestamps, event names and counts only. Settings live in `.aictx/assistant.json`. Activity defaults to 30 days, accepts 1–90 days and shows the ten latest entries. Older entries are removed on the next recorded event. If logging fails AICTX reports the error separately and keeps completed writes.

| Metric | What counts |
|---|---|
| integration_warnings | Overlaps reported across worktrees. Repeated events count again. |
| reservation_conflicts | Explicit conflicts and denied overlapping automatic reservations. Retries count separately. |
| decision_matches | Matching records returned by lookups or selected for hook context. Repeated matches can count again. |
| file_observations | New post-edit fingerprints for automatic reservations. The first observed fingerprint counts even if contents were unchanged. |
| transfer_reads, transfer_review_reads, stale_pass_reads | Resume reads and review cases. Stale passes are a subset of review cases. |
| team_handoff, transfer_checkpoint | Recorded operations. A handoff does not establish that the recipient resumed. |
| test_paths_submitted, checks_completed | Paths submitted to a decision runner and completed transfer checks. Consult the actual exit status. |

The report measures activity in one checkout. It cannot infer hours saved, prevented bugs, costs, token savings or whether a model used the advice.
