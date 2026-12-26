---
title: "Measuring task continuity"
description: "Reproduce CLI traffic measurements and compare matched agent runs."
---

# Measuring task continuity

## Decision checks

Run `python benchmarks/decision_guard.py` from a checkout with pytest installed. The script archives HEAD and introduces a Java static import regression only in a temporary Git repository. The selector and a manual selection using a maintained Markdown note each found the same two failing checks as the full suite. Recorded times for the regression were 4.21 seconds (median of three selected runs), 4.10 seconds (median of three manual runs) and 29.81 seconds (one full run). This measures earlier feedback through test selection. Keep full CI. See `benchmarks/results/decision-guard/` for the data, comparison assumptions and scope probes.

## Transfer protocol

Run `python benchmarks/continuity.py` from a checkout. It creates temporary repositories and homes, simulates a failed parser task, resumes it, then requests unrelated billing work. It checks recovery and isolation in both directions using Claude and Codex labels. It reports CLI stdout bytes, wall time including startup and managed AGENTS.md size. A failed invariant produces a nonzero exit.

This is a deterministic protocol exercise with variable timing and output sizes. Classic emits a broader contract. Transfer selects the task explicitly. The switch is a new task in transfer mode and a relevance query in classic mode. The script makes no model calls. Neither CLI bytes nor characters divided by four measure a provider's bill.

## Core protocol results

[Read the measured comparison, method and per-run CSV](https://github.com/oldskultxo/aictx/tree/main/benchmarks/results/core). In the AICTX fixture the median six-call CLI cycle went from 690 to 357 ms across ten matched pairs. The warm MCP cycle went from 30.54 to 28.57 ms. Saving a checkpoint took longer as the candidate also inspected dependencies. Both builds recovered the reported failure and isolated the unrelated task in every final run. Two additional integrity probes distinguish the builds.

These measurements cover local calls with scripted inputs. Model completion, native memory comparisons and billing require separate trials.

## Paired agent trials

Use the same starting commit, prompt, model version, tool permissions and time limit for every trial. Isolate homes, caches, sessions and worktrees. Randomize run order. Use at least three seeds per task. Stop the first session at a fixed milestone. Measure from restart to the first correct edit, then run hidden acceptance tests. Count repeated failed approaches against a predeclared rubric. Include failures, retries and finalization in the totals.

| Variant | Setup |
|---|---|
| `native` | Provider memory enabled, no AICTX |
| `markdown` | Same environment with maintained AGENTS.md, CURRENT_TASK.md, DECISIONS.md and PROGRESS.md |
| `classic` | Same environment with classic AICTX instructions |
| `transfer` | Same environment with an explicit transfer ID |

Include interrupted work, unrelated switches, upstream edits and repeated validation failures in Python, Java, TypeScript and Ruby projects. For cross-provider tests record the complete ordered model pair in `model`. Use an isolated copy per variant. Record actual usage and cost from the provider, including cache discounts. Do not mix flat subscription limits and API dollars.

Save one JSON object per line. This example illustrates the schema only.

```json
{"repo":"sample@commit","task":"parser","model":"provider/model-version","seed":1,"variant":"native","input_tokens":1200,"output_tokens":180,"cost_usd":0.01,"resume_seconds":8.3,"repeated_errors":1,"passed":1}
```

Run `python benchmarks/continuity.py --measurements trials.jsonl`. The aggregator requires all four variants per repository, task, model and seed. It reports arithmetic means and trial counts. Inspect individual paired deltas before drawing conclusions. Treat lower cost or faster recovery as a win only with comparable completion and review quality. No paid-agent results are bundled.
