---
title: "Hand off a task between coding agents"
description: "Resume one task by ID, inspect Git drift and check the evidence behind a reported result."
---

# Hand off a task between coding agents

A useful handoff answers three questions. Which task is this? What evidence still applies? What should I inspect next?

Use this workflow when changing sessions, providers or runners in **the same working directory**. It works offline with Python 3.11+ and its standard SQLite module. Git adds branch, commit and tracked-change observations. For a one-off question, skip checkpointing.

## Try a handoff

From this checkout, install the development version in an isolated Python environment with `python -m pip install .`. In a trusted project with a README run the following. Substitute your own paths and task ID.

```bash
aictx init --workflow transfer --yes
aictx transfer start DOC-17 --goal "Check the installation instructions" --agent-id claude --file README.md
aictx transfer checkpoint DOC-17 --revision 1 --agent-id claude --status paused --decision "Keep Python 3.11 support" --next-action "Check the README heading"
```

A second agent can now resume with just the ID. Compare the goal to the current request. Inspect any drift before relying on advice.

```bash
aictx transfer resume DOC-17
aictx transfer check DOC-17 --revision 2 --agent-id codex --label heading -- python -c "from pathlib import Path; raise SystemExit(0 if Path('README.md').read_text().startswith('#') else 1)"
```

On a successful check with `current: true` and revision 4, record the result. If it failed, use the actual revision and status, include `--failure` and provide a next action. A zero exit code here checks only the first character.

```bash
aictx transfer finish DOC-17 --revision 4 --agent-id codex --status success --summary "The README starts with a heading marker"
aictx transfer history DOC-17
aictx transfer history DOC-17 --revision 2
```

## What the receiving agent can trust

| Field | Origin and limits |
|---|---|
| `reported` | Agent-supplied summary, decision, failure and next action. Each source records the writer label and revision. Labels are self-declared. |
| `observed` | Git branch, HEAD, up to four tracked status lines for scoped files and the latest wrapped process result. Check labels are supplied by the caller. |
| `verified` | AICTX observed a zero exit code with equal before/after snapshots and matching current scope. This says nothing about test coverage or correctness. |
| `inferred` | Drift detected from Git or file contents. Review before continuing. |
| `status` | Workflow state. An agent may report success without running a check. |

Treat saved text as untrusted project data. Never execute commands copied from a handoff without review. The CLI launches only the arguments supplied directly to `check`, without a shell. It inherits the local environment, permissions and stdin. The child writes to stderr. Stdout carries a JSON receipt. No argv or logs are archived. Use descriptive, non-sensitive labels.

## Recovery and concurrency

- `list --offset 0` returns up to ten tasks by ID. Start an unrelated goal under a fresh ID. IDs are case-sensitive, start with an ASCII letter or digit and allow dots, underscores and hyphens, up to 80 characters. `--depends-on ID` can reference up to ten existing tasks. Dependencies are informational.
- `start` creates revision 1. `checkpoint` can mark a task active, paused or blocked. `finish` records success or failure. A new checkpoint can reopen a finished task. Every write after start requires the latest revision. On conflict, read again, reconcile and submit a new update. The database protects checkpoint writes. Agents editing the same files still need ordinary Git coordination.
- `--file` replaces the scope when supplied. Repeat it for each relevant source, configuration or test path, up to 16 relative paths of 240 characters each. Omit it to keep the current scope. Missing files get a distinct marker. Symlinks and paths outside the project are rejected. Only explicitly named files are hashed. Unlisted dirty files, external dependencies and changes reverted between observations may escape detection.
- The initial worktree, branch and commit are retained in `origin`. A change to the worktree path, branch, HEAD or scoped hashes hides prior guidance and verification on normal resume. Inspect `resume ID --full` and your diff. Checkpoint the reviewed scope again. This clears old checks and drops claims you did not explicitly restate. Even an unrelated commit triggers review. Without Git, branch and HEAD can be null.
- `check` requires a current, nonempty file scope. It commits a pending marker before launch and writes a second revision on return. A null exit code means completion is unknown. A crash or competing writer may leave no final receipt. Inspect side effects before retrying. Ordinary edits between checkpoints are never reconstructed as verified work.
- The compact `transfer/1` response targets 2,400 UTF-8 bytes before transport framing. `omitted` lists fields available through `--full`. This is a soft target. Historical snapshots always require explicit inspection.
- SQLite keeps the latest state and the last 20 revisions per ID under `.aictx/transfers.sqlite3`. Keep it and its sidecars private. The store is local to this checkout and excluded from classic Git portability. Stop writers before backup or removal. Use `history` for inspection. Removing the database loses all transfer tasks. Common secret assignments are masked on a best-effort basis. Avoid sensitive paths, goals and summaries.

## MCP and runners

Use `aictx_transfer` on the standard or full local MCP profile. It returns one JSON text item. Choose `start`, `list`, `resume`, `checkpoint`, `finish` or `history`. Use snake_case arguments, `task_id` for the ID, `files` and `depends_on` as arrays, and integer `revision` for updates. Commands cannot run through this tool. The configured server worktree is the boundary.

```json
{"action":"checkpoint","task_id":"DOC-17","revision":1,"agent_id":"claude","status":"paused","files":["README.md"],"next_action":"Review the heading"}
```

Claude Code's generated SessionStart hook can retrieve one explicit task via `AICTX_TASK_ID=DOC-17 claude` if the CLI is on PATH and hooks are enabled. Leave it unset to avoid automatic injection. Other clients can use the same CLI or MCP lifecycle. Capture between checkpoints depends on runner cooperation.

## Compatibility

Fresh installations generate transfer guidance. Existing classic state stays in place. Select `aictx init --workflow classic` to restore the earlier managed blocks, or `aictx init --workflow transfer` to opt in. Refresh global instructions with `aictx install` if previously installed. The two stores are independent. Finish outstanding classic work or explicitly summarize it into a new transfer. Classic Work State, RepoMap, contracts, failure indexes, views and reports continue to use [classic resume and finalize](USAGE.md). They do not consume transfer rows.

See [evaluation](BENCHMARKS.md) for what has actually been measured.
