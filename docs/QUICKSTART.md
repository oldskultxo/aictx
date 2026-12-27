---
title: "AICTX 8.2 quickstart"
description: "Install AICTX 8.2, verify a handoff without a model and enable a coding client."
redirect_from:
  - /QUICK-START.html
  - /INSTALLATION.html
---

# AICTX 8.2 quickstart

Use Git and Python 3.11+ in a POSIX shell. Start in an empty directory. See [three branches and two providers](WORKTREES.md) for a complete example. [Upgrading from 7.x?](UPGRADE.md)

## 1. Install in an isolated environment

```sh
python3 -m venv .venv
. .venv/bin/activate
git clone --branch feat/8.2 --single-branch https://github.com/oldskultxo/aictx.git
python -m pip install ./aictx
aictx --version
```

Check for 8.2.0. This guide targets the development branch. The current PyPI release is 8.1.1. Keep the environment active when launching your client. If you already have the source checked out, install with `python -m pip install .` from its root instead.

## 2. Verify a handoff without an AI account

This creates a separate disposable project. Claude and Codex are labels here.

```sh
mkdir refund-demo
cd refund-demo
git init -q
aictx setup --client codex
aictx diagnose
aictx transfer start R7 --agent-id claude --goal "Refund rounding" --decision "Round per line"
aictx discover --sender claude
```

Expect `hooks_on_disk.codex` to be true and discovery to return `outcome` **found**, task **R7** and decision **Round per line**. This verifies local storage and lookup. Zero observed starts is normal before launching a client.

## 3. Try it in a client

Launch Codex in refund-demo. Review and approve the project hooks and MCP server. Ask **“Continue the refund work Claude left. Which rounding rule was recorded?”** Expect the same decision. The client must choose to call discovery. Review its tool trace to check that it did.

For your own trusted Git project, change to its root and run `aictx setup` once to detect installed clients, or select them explicitly with `--client codex`, `--client claude` or `--client copilot`. Review `changed` and `skipped`, then restart and approve each client. Local setup leaves existing files alone and excludes new integrations through Git info/exclude. A skipped file may leave a hook, guidance or MCP unavailable. Use [shared setup](ASSIST.md) to merge settings deliberately. Ask it to **“Save this decision and the next step for the next session”** before switching. Automatic edit observations alone cannot capture intent.

## If nothing happens

- Run `aictx diagnose`. Check the executable is on the client’s PATH and compare `starts_last_30_days` before and after a fresh session. Files on disk alone prove only configuration.
- If discovery is empty, check the project and try `aictx discover` without a sender. The filter uses the latest reporting agent. Pass the same `--agent-id` on checks to preserve the label.
- If several tasks match, choose by ID. If inputs changed, inspect the diff and rerun checks. Hooks cover supported edits only. Shell writes can bypass reservations.
- Use `aictx activity --days 7` for local counts. Use `aictx setup --remove` in the project to remove managed integration entries. Private state remains.

[Client settings and visibility](ASSIST.md) · [Team reservations](TEAM.md) · [What we measured](BENCHMARKS.md)
