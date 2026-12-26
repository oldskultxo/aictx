---
title: "AICTX Safety and Secret Handling"
description: "Learn AICTX safety boundaries, repo-local artifact behavior, portable continuity redaction, and secret-handling expectations."
---

# Safety

Use trusted worktrees. Never blindly run a saved string. Only the local `transfer check` wrapper starts a caller-supplied process with your permissions. It stores a label and exit evidence. Protect task text, database files and backups as sensitive project data. [Task transfer guide](TRANSFERS.md)

AICTX is repo-local, inspectable, and conservative. It is designed to preserve operational continuity without pretending to sandbox agents, replace review, or hide state from users.

Git-portable continuity is opt-in. Portable allowlisting alone is not enough to keep secrets out of Git, so AICTX redacts secret-like values before writing portable artifacts.

This redaction is best-effort and built-in:
- scope: only the portable `.aictx/` subset;
- action: automatic redaction before persistence;

Review `.aictx/` changes before committing because portable artifacts may still contain operational context even when secret values are scrubbed.

---

## Default behavior

`aictx init` creates or updates repo-local artifacts and managed instruction blocks.

`aictx install` prepares AICTX global/runtime state. If `~/.codex/` already exists, AICTX treats Codex as installed and installs/updates only AICTX-managed global Codex entries by default (`--yes`) or after confirmation in interactive mode. If `~/.codex/` does not exist, global Codex setup is only forced with:

```bash
aictx install --install-codex-global
```

---

## Files AICTX may create or update

```text
.aictx/
AGENTS.md
CLAUDE.md
.claude/settings.json
.claude/hooks/aictx_session_start.py
.claude/hooks/aictx_user_prompt_submit.py
.claude/hooks/aictx_pre_tool_use.py
.gitignore entries for AICTX runtime paths
```

Contract compliance history, when available, is stored repo-locally under:

```text
.aictx/metrics/contract_compliance.jsonl
```

---

## Managed blocks

Markdown sections are bounded by:

```md
<!-- AICTX:START -->
...
<!-- AICTX:END -->
```

Cleanup should remove only AICTX-managed content.

---

## Contract compliance safety posture

Contract compliance is audit-only.

It evaluates observed execution signals against the latest compatible resume contract, but it does not sandbox the agent, block edits, block commands, or guarantee that the resulting code is correct.

If observable execution evidence is missing, AICTX should report compliance as `not_evaluated` rather than inventing conclusions.

---

## Safety posture

AICTX does not guarantee productivity or token savings, autonomously repair repositories, replace human review, hide cloud memory, or infer missing facts as truth.

It keeps missing data empty, `unknown`, or `not_evaluated` depending on the surface.

## MCP safety boundaries

AICTX MCP is local-first. It exposes no arbitrary shell command, generic file read/write, git push/commit, hosted service, account flow, API key requirement, or cloud sync. Write tools validate repo paths, bound payload sizes, and persist only AICTX continuity artifacts.
