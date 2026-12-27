# AICTX

[![PyPI](https://img.shields.io/pypi/v/aictx.svg)](https://pypi.org/project/aictx/)
[![CI](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml/badge.svg)](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/pypi/pyversions/aictx.svg)](https://pypi.org/project/aictx/)
[![Website](https://img.shields.io/badge/website-aictx.org-94b41e)](https://aictx.org)

**Keep the reason for a code change next to the test that protects it.**

When an agent touches the refund calculation, which decision matters and which test should run? AICTX links a short rationale to source and test paths. Git carries that mapping across clones. Your CI runner can act on it without a model call.

[Decision guide](docs/DECISIONS.md) · [Local agent teams](docs/TEAM.md) · [Task transfers](docs/TRANSFERS.md) · [Measurements](docs/BENCHMARKS.md) · [Compatibility](docs/UPGRADE.md)

Running Claude Code, Codex or Copilot CLI side by side? Use [team mode](docs/TEAM.md) to reserve files across linked Git worktrees, pass decisions to the next agent and flag changed inputs before work resumes.

## Try a decision

From this development checkout, install the package in a Python 3.11+ environment with pytest. This repository includes a real decision about stale validation. No `init` is needed.

```bash
python -m pip install .
aictx decision show --file src/aictx/scope.py
aictx decision check --all --run python -m pytest -q
```

In your own repository, use `decision add` to link an existing test to a decision. Commit the small JSON file in `.aictx-decisions/`. Run `aictx decision check --base REV` to inspect affected decisions, or append `--run python -m pytest -q` for focused feedback. Keep the full suite in CI. For a self-contained request you can skip AICTX entirely.

## Try a transfer

This is the development branch. Install from this checkout until a release includes `aictx transfer`. Requires Python 3.11+ with SQLite. The core has no third-party runtime dependencies.

```bash
python -m pip install .
# Inside a trusted project
aictx init --workflow transfer --yes
aictx transfer start API-42 --goal "Handle empty input" --agent-id claude
aictx transfer checkpoint API-42 --revision 1 --agent-id claude --status blocked --file parser.py --failure "Empty strings raise ValueError" --next-action "Add an empty-input test"
```

Open a different agent in the same working directory.

```bash
aictx transfer resume API-42
aictx transfer start VAT-9 --goal "Add VAT to invoices" --agent-id codex
```

The first command returns the parser checkpoint. The second creates an independent task. Run `aictx transfer list` to find known IDs. With a unique unfinished goal, `aictx transfer resume --goal "Handle empty input"` can look up the task. Ambiguity or stale context requires an explicit choice. The default [MCP profile](docs/MCP.md) exposes five tools for this workflow.

## What survives a switch

- **Task state.** Stable IDs, goals, dependencies, latest author and 20 revisions per task. Conflicting writes fail instead of silently overwriting another agent.
- **Evidence.** A reported success stays separate from a recorded process exit. The CLI `transfer check` wrapper saves a pending marker before execution.
- **Drift.** AICTX checks the worktree, branch, scoped files and discovered dependencies. Unrelated commits can leave a check valid. Inspect the old snapshot on demand.
- **Context.** Normal reads return a compact JSON brief. There is no required startup banner or closing report in transfer mode.

AICTX stores checkpoints locally under `.aictx/`. Agents save progress explicitly. With `AICTX_TASK_ID` set, Claude Code hooks can flag interrupted edits for review. Work after the last checkpoint may be lost. There is no automatic cloud sync, model call, task scheduler or guarantee of lower cost. [Measure it](docs/BENCHMARKS.md) with your own tasks.

## Earlier transfer benchmark

Across 40 scripted runs per build, both versions recovered the parser failure and kept its path out of the billing task. The difference showed up when the repository changed. AICTX now withdrew a passing result after an imported file changed and kept it after a documentation-only commit. The [full results](benchmarks/results/core/README.md) include slower MCP writes, timing distributions and reproduction steps.

## Existing installations

Fresh repositories use transfer guidance. Existing classic workflows keep `aictx resume`, `aictx finalize`, Work State, failure memory, contracts, RepoMap, Git portability and Continuity View. Select `aictx init --workflow classic` to use those managed instructions. The two workflows store separate state. [Read the migration guide](docs/UPGRADE.md) before switching.

## Documentation

Start here:

- [Quickstart](docs/QUICK-START.md)
- [Installation](docs/INSTALLATION.md)
- [Usage](docs/USAGE.md)
- [What AICTX writes](docs/WHAT-AICTX-WRITES.md)
- [Continuity View](docs/CONTINUITY_VIEW.md)
- [Doctor diagnostics](docs/DOCTOR.md)

Core concepts:

- [Technical overview](docs/TECHNICAL_OVERVIEW.md)
- [Work State](docs/WORK_STATE.md)
- [Handoffs and Decisions](docs/HANDOFFS.md)
- [Failure Memory](docs/FAILURE_MEMORY.md)
- [Execution Summary](docs/EXECUTION_SUMMARY.md)
- [Execution Contracts](docs/EXECUTION_CONTRACTS.md)

Advanced:

- [MCP](docs/MCP.md)
- [RepoMap](docs/REPOMAP.md)
- [Portability](docs/PORTABILITY.md)
- [Continuity Guard](docs/CONTINUITY_GUARD.md)
- [Steer Guard](docs/STEER_GUARD.md)
- [Cleanup](docs/CLEANUP.md)
- [Safety](docs/SAFETY.md)
- [Limitations](docs/LIMITATIONS.md)

Legacy/internal compatibility surfaces are intentionally kept out of the first-run path; see [Usage](docs/USAGE.md) for the split between supported advanced commands and compatibility-only commands.

For the full command reference, see [Usage](docs/USAGE.md).

## Project links

- Website: https://aictx.org
- PyPI: https://pypi.org/project/aictx/
- CLI: `aictx`
- Official identity: [docs/OFFICIAL_PROJECT.md](docs/OFFICIAL_PROJECT.md)
