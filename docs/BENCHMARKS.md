---
title: "AICTX measurements"
description: "Reproduce local handoff checks, file contention, hook latency and targeted regression tests."
---

# AICTX measurements

## 8.2 · Three branches and two provider switches

With Git and Python 3.11+ in an empty directory, run the following commands.

```sh
git clone --branch v8.2.0 --single-branch https://github.com/oldskultxo/aictx.git
cd aictx
python3 benchmarks/worktrees.py
python3 benchmarks/assistant.py
```

The fixture creates two linked worktrees, edits the same path under active reservations, interrupts one edit and opens a third branch. A fresh stdio MCP server handles each tool call. All assertions must pass before a row is printed.

| Switch | Saved task | Missing post-edit event | Third branch with matching inputs | Changed inputs |
|---|---|---|---|---|
| Claude → Codex | found | partial | hint returned | review_required |
| Codex → Claude | found | partial | hint returned | review_required |

Each direction also checks same-checkout denial, cross-worktree warnings, isolation of dirty files, reviewed release and a revision update by the recipient. The first worker saved a checkpoint before interruption. The second left only a pre-edit event. These are deterministic protocol cases with simulated client events. They do not measure quota detection, agent compliance or productivity.

In a separate ten-round synthetic hook run on Linux with CPython 3.12, median process time was 75.7 ms before and 75.5 ms after an edit. All ten competing edits were denied. Hardware load and process startup affect timings. Do not infer a speedup from comparisons with older runs.

[Switch results](https://github.com/oldskultxo/aictx/blob/v8.2.0/benchmarks/results/worktrees.csv) · [Hook samples](https://github.com/oldskultxo/aictx/blob/v8.2.0/benchmarks/results/assistant.csv) · [Walkthrough](WORKTREES.md)

## 8.1 baseline

**The clearest benefit is catching a conflicting claim or an outdated handoff.** If you already know which tests to run, direct pytest was faster in this sample. For a self-contained task with one agent, skipping setup can make sense.

Measured on 27 December 2026 on Linux with CPython 3.12.16 using [8.1 source 895ed95](https://github.com/oldskultxo/aictx/commit/895ed95286eda8b11738814bb736608291cdf84b). [Raw CSVs](https://github.com/oldskultxo/aictx/tree/v8.1.0/benchmarks/results) · [Scripts](https://github.com/oldskultxo/aictx/tree/v8.1.0/benchmarks)

## What survives a session switch?

One disposable Git project, five successive states. Each write and lookup uses a fresh team MCP process over stdio. The writer and reader use Claude and Codex labels. The reader filters by sender without knowing a task ID.

| State | Discovery | Decision returned | Passing check returned |
|---|---|---|---|
| Empty project | none | No | No |
| R7 saved | found | Yes | No |
| CLI assertion passed | found | Yes | Yes |
| Imported rates.py changed | review_required | No | No |
| Second open task from the same sender | ambiguous | No | No |

The assertion reads a rate through billing.py. Only billing.py is declared on the task. Changing the imported module invalidated the result. A plain handoff can also carry a decision. This probe tests automatic withdrawal for one detectable dependency. It says nothing about dynamic imports or whether a model follows the warning.

## Can two processes take the same file?

In three fresh repositories, eight CLI processes each requested billing.py under different task IDs. Each round accepted **one claim** and returned **seven conflicts** naming the winner. This covers cooperating local processes. Shell writes and clients that ignore hooks can still edit the file.

## How much does a quiet edit cost?

Ten rounds replayed synthetic Claude Write and Codex apply_patch events through 50 fresh CLI processes. All ten competing pre-edit requests returned a denial. The 40 routine events wrote zero stdout bytes. Median elapsed time including startup was **87.7 ms before** and **105.5 ms after** the edit. These are separate medians. Client startup, model inference and network time are excluded. Smart visibility still costs time.

## Does targeted testing catch a regression?

The fixture disables the static dependency branch in scope.py, then restores it with a whitespace change to keep the file in the diff. The manual baseline runs the two known test files directly. AICTX reads the checked-in decision and selects those files from the diff. Both methods include process startup. Neither includes the cost of maintaining the mapping.

| Method | Tests | Broken code | Restored code |
|---|---:|---:|---:|
| Direct pytest, known files | 24 | 2 failed · 4.50 s | 24 passed · 5.35 s |
| AICTX decision check | 24 | 2 failed · 4.67 s | 24 passed · 5.70 s |
| Full pytest | 75 | 2 failed · 13.71 s | 75 passed · 21.25 s |

Targeted times are medians of three executions per state. Full suite times are single observations. Order was shuffled with a fixed seed. All methods caught the two failures in this fixture. AICTX adds selection overhead and spares the user from remembering the mapping. A missing link can hide a regression. Keep full CI.

## Reproduce

Activate the environment from the [quickstart](QUICKSTART.md) and run these commands in an empty directory. The final script archives the measured commit, so keep its Git history available. Omit the hash to evaluate HEAD with its current test count. Each script prints CSV to stdout.

```sh
git clone --branch v8.1.0 https://github.com/oldskultxo/aictx.git
cd aictx
python -m pip install pytest==9.2.0
python benchmarks/handoffs.py
python benchmarks/reservations.py
python benchmarks/assistant.py
python benchmarks/decision_guard.py 895ed95286eda8b11738814bb736608291cdf84b
```

## What remains unmeasured

Codex CLI could not start its sandbox in the evaluation environment. Claude Code and Copilot CLI were unavailable. There were **zero completed model sessions** in this run. The [natural-language examples](ASSIST.md) depend on client behavior. No token, cost, productivity or live interoperability claim follows from these results. A model comparison needs identical tasks with and without AICTX, including the cost of preparing handoffs and a maintained note as a control.
