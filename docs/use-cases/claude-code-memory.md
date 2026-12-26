---
title: "Claude Code Memory with AICTX"
description: "Use AICTX as repo-local Claude Code memory for work state, handoffs, failure memory, and operational continuity across coding sessions."
---

# Claude Code Memory with AICTX

Pass a stable ID to the next session in the same checkout. Use `aictx transfer resume ID` and review any drift. The classic workflow below remains available. [Task transfer guide](../TRANSFERS.md)

Use AICTX with Claude Code when handoffs, failures, decisions, and active work should live with the repository rather than a single chat. AICTX writes project instructions and preserves operational continuity in repo-local artifacts.

AICTX does not replace Claude Code. It gives Claude-aware coding workflows a local memory layer for handoffs, Work State, failures, decisions, and execution summaries.

## What AICTX adds to Claude Code workflows

AICTX focuses on the operational facts that matter between sessions:

- what task was active;
- what should happen next;
- which files or areas were relevant;
- what failed before;
- what decisions and handoffs should be preserved.

This is different from relying only on a long prompt or prior chat transcript.

## Claude Code handoffs and continuity

A Claude Code session can use AICTX continuity artifacts to resume from a factual handoff. The next session can inspect Work State, known failures, and prior decisions without requiring a hidden service.

## Start using Claude Code memory

- [Quickstart](/QUICKSTART.html)
- [Installation](/INSTALLATION.html)
- [Technical overview](/TECHNICAL_OVERVIEW.html)
- [Work State](/WORK_STATE.html)
- [Handoffs](/HANDOFFS.html)
- [Official AICTX project identity](/OFFICIAL_PROJECT.html)
