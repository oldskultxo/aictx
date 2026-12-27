---
title: "AICTX 8.1 quickstart"
description: "Install the development branch, verify a handoff without a model and enable a coding client."
redirect_from:
  - /QUICK-START.html
  - /INSTALLATION.html
---

# AICTX 8.1 quickstart

Use Git and Python 3.11+ in a POSIX shell. Start in an empty directory. These instructions install the **8.1 development branch**. The 8.0 PyPI release lacks setup and discovery. [Upgrading from 7.x?](UPGRADE.md)

## 1. Install in an isolated environment

```sh
git clone --branch feat/8.1 --single-branch https://github.com/oldskultxo/aictx.git
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ./aictx
aictx --version
```

Check for 8.1.0. Keep the environment active when launching your client. If you already have this branch checked out, install with `python -m pip install .` from its root instead.

## 2. Verify a handoff without an AI account

Stay beside the cloned directory. This creates a separate disposable project. Claude and Codex are labels here.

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

For your own trusted Git project, change to its root and run `aictx setup` once to detect installed clients, or select them explicitly with `--client codex`, `--client claude` or `--client copilot`. Review Git changes including untracked files, then restart and approve each client. Ask it to **“Save this decision and the next step for the next session”** before switching. Automatic edit observations alone cannot capture intent.

## If nothing happens

- Run `aictx diagnose`. Check the executable is on the client’s PATH and compare `starts_last_30_days` before and after a fresh session. Files on disk alone prove only configuration.
- If discovery is empty, check the project and try `aictx discover` without a sender. The filter uses the latest reporting agent. Pass the same `--agent-id` on checks to preserve the label.
- If several tasks match, choose by ID. If inputs changed, inspect the diff and rerun checks. Hooks cover supported edits only. Shell writes can bypass reservations.
- Use `aictx activity --days 7` for local counts. Use `aictx setup --remove` in the project to remove managed integration entries. Private state remains.

[Client settings and visibility](ASSIST.md) · [Team reservations](TEAM.md) · [What we measured](BENCHMARKS.md)
