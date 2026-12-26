---
title: "AICTX Quickstart"
description: "Install, initialize, and inspect AICTX repo-local continuity for coding agents in the first five minutes."
---

# Quickstart

## Choose the smallest workflow

For a durable rule and its regression test, start with [decisions](DECISIONS.md). No init is required. Use the transfer workflow below only when another session needs context that the code cannot supply.

## Hand off a task in one checkout

Install the development version with `python -m pip install .` from the source checkout. In the project where the agents will work, run the following.

```bash
aictx init --workflow transfer --yes
aictx transfer start demo --goal "Review setup instructions" --agent-id claude
aictx transfer checkpoint demo --revision 1 --agent-id claude --file README.md --status paused --next-action "Check Python version"
```

Open a second session in the same directory.

```bash
aictx transfer list
aictx transfer resume demo
```

Check the goal, inspect file drift and complete the review. Use the actual revision returned by resume. If the review succeeded, record your conclusion.

```bash
aictx transfer finish demo --revision 2 --agent-id codex --status success --summary "Reviewed setup instructions"
```

A summary records what you reported. To capture a process result see [the check example](TRANSFERS.md). Use the five [core MCP tools](MCP.md) in compatible clients or use the CLI directly. There is no need to run both.

## Existing users

Run `aictx init --workflow classic` for the previous resume/finalize instructions. Existing classic repositories retain that mode on ordinary reinitialization. See [Upgrade](UPGRADE.md).

## What to read next

- [Installation](INSTALLATION.md): setup options.
- [What AICTX writes](WHAT-AICTX-WRITES.md): files and local/portable behavior.
- [Usage](USAGE.md): command reference.
- [Continuity View](CONTINUITY_VIEW.md): inspect current continuity.
- [Docs map](../README.md): main, advanced, and legacy/internal docs tiers.
