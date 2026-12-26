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

## Focused reads

Use `aictx transfer resume ID --brief` for an explicit handoff. It omits routine metadata, keeps warnings and leaves provenance in normal resume. It cannot be combined with `--full`. Skip the lifecycle for tasks the current project already explains. Share durable rules through [decisions](DECISIONS.md).

## Finding a task

Prefer an explicit ID. `aictx transfer resume --goal "Check the installation instructions"` matches exactly after case folding and whitespace normalization. A unique match in this checkout can resume unless it succeeded or needs review. Missing, ambiguous or stale matches return `continuity: false`. Check the ID before acting. A failed task remains eligible for follow-up.

## Recovery and concurrency

- `list --offset 0` returns up to ten tasks by ID. Start an unrelated goal under a fresh ID. IDs are case-sensitive, start with an ASCII letter or digit and allow dots, underscores and hyphens, up to 80 characters. `--depends-on ID` can reference up to ten existing tasks. Dependencies are informational.
- `start` creates revision 1. `checkpoint` can mark a task active, paused or blocked. `finish` records success or failure. A new checkpoint can reopen a finished task. Every write after start requires the latest revision. On conflict, read again, reconcile and submit a new update. The database protects checkpoint writes. Agents editing the same files still need ordinary Git coordination.
- `--file` replaces the scope when supplied. Repeat it for each relevant source, configuration or test path, up to 16 relative paths of 240 characters each. Omit it to keep the current scope. Missing files get a distinct marker. Symlinks and paths outside the project are rejected. Ordinary checkpoints discover up to two import edges and rehash saved paths on resume. Checks and reads with check evidence follow the reachable graph within limits. Discovery covers Python imports and literal import_module or __import__ calls, relative JS/TS imports, the @/ to src/ convention, Ruby require_relative and lib/ requires, Java static imports and capitalized sibling references and selected project configs. A locally enabled RepoMap can supply additional module names. Dynamic imports, aliases, external packages, environment and transient edits may escape detection. Declare critical inputs explicitly.
- The initial worktree, branch and commit are retained in `origin`. Worktree, branch or scoped content changes require review. When HEAD moves, Git compares the two commits for scoped paths. An unrelated commit can retain evidence. An unavailable diff triggers review. Inspect `resume ID --full` and your diff. Checkpoint the reviewed scope again. This clears old checks and drops claims you did not explicitly restate. Large or unreadable sources and discovery limits can prevent a check. Limits include 96 additional files, 5,000 candidates and 512,000 bytes per parsed source. A reported failure may remain visible with incomplete scope. Without Git, branch and HEAD can be null.
- `check` requires a current, nonempty file scope. It commits a pending marker before launch and writes a second revision on return. A null exit code means completion is unknown. A crash or competing writer may leave no final receipt. Inspect side effects before retrying. Ordinary edits between checkpoints are never reconstructed as verified work.
- The compact `transfer/1` response targets 2,400 UTF-8 bytes before transport framing. `omitted` lists fields available through `--full`. This is a soft target. Historical snapshots always require explicit inspection.
- SQLite keeps the latest state and the last 20 revisions per ID under `.aictx/transfers.sqlite3`. Keep it and its sidecars private. The store is local to this checkout and excluded from classic Git portability. Stop writers before backup or removal. Use `history` for inspection. Removing the database loses all transfer tasks. Common secret assignments are masked on a best-effort basis. Avoid sensitive paths, goals and summaries.

## MCP and runners

Use the [five core tools](MCP.md) by default. Revision zero creates a task. For compatibility, use `aictx_transfer` on the standard or full local MCP profile. It returns one JSON text item. Choose `start`, `list`, `resume`, `checkpoint`, `finish` or `history`. Use snake_case arguments, `task_id` for the ID, `files` and `depends_on` as arrays, and integer `revision` for updates. Commands cannot run through this tool. The configured server worktree is the boundary.

```json
{"action":"checkpoint","task_id":"DOC-17","revision":1,"agent_id":"claude","status":"paused","files":["README.md"],"next_action":"Review the heading"}
```

Claude Code's generated SessionStart hook can retrieve one explicit task via `AICTX_TASK_ID=DOC-17 claude` if the CLI is on PATH and hooks are enabled. The PostToolUse hook for Write, Edit and MultiEdit records paths and hashes for up to 16 edits via `transfer observe`. It discards prior check evidence and increments the revision for changed observations. It saves no file contents. Leave the variable unset to disable both hooks. Bash and other clients need explicit checkpoints. After an interrupted check or observed edit, inspect the diff and side effects, resume by ID and checkpoint with the latest revision and explicit `--file` scope. Restate any applicable claims. Other clients can use the same CLI or MCP lifecycle. Capture between checkpoints depends on runner cooperation.

## Compatibility

Fresh installations generate transfer guidance. Existing classic state stays in place. Select `aictx init --workflow classic` to restore the earlier managed blocks, or `aictx init --workflow transfer` to opt in. Refresh global instructions with `aictx install` if previously installed. The stores are independent. Transfers can read optional local RepoMap imports. Finish outstanding classic work or explicitly summarize it into a new transfer. Classic Work State, RepoMap, contracts, failure indexes, views and reports continue to use [classic resume and finalize](USAGE.md). They do not consume transfer rows.

See [evaluation](BENCHMARKS.md) for what has actually been measured.
