# AICTX

**Keep coding agents from undoing each other’s work.**

[![PyPI version](https://img.shields.io/pypi/v/aictx)](https://pypi.org/project/aictx/)
[![Downloads per month](https://img.shields.io/pypi/dm/aictx)](https://pypistats.org/packages/aictx)
[![8.0.0 wheel size](https://img.shields.io/badge/8.0.0_wheel-31.1_KiB-26765d)](https://pypi.org/project/aictx/8.0.0/#files)
[![CI](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml/badge.svg)](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml)

Claude Code is changing how refunds round. Codex picks up a second task touching the same file. AICTX flags the overlap before Codex starts, while Copilot CLI can work on the docs. When Claude hands over the task, Codex can see why rounding happens per line and which test protects it.

[![Claude reserves billing.py, Codex gets a conflict and Copilot takes README.md. Claude then hands the task to Codex.](https://raw.githubusercontent.com/oldskultxo/aictx/main/docs/images/agent-team.svg)](https://aictx.org/TEAM.html)

**Local CLI and MCP · Python 3.11+ · No runtime dependencies or model calls by AICTX**

## New in 8.1 · development branch

Install this checkout in a virtual environment with `python -m pip install .`. In a trusted Git project run `aictx setup`, review the generated files, then restart your clients and approve the integrations. The PyPI example below also works on 8.0.

Now ask **“Continue the refund work Claude left”** or **“What did AICTX do this week?”** The agent can discover tasks and report local activity. Supported edits reserve files automatically. AICTX records fingerprints and leaves decisions and verified outcomes to explicit actions. Normal edits stay quiet in smart mode.

[Setup, visibility and limits](docs/ASSIST.md) · `aictx diagnose` · `aictx activity --days 7`

## Try a collision

Use a virtual environment and Git. [Upgrading from 7.x?](https://aictx.org/UPGRADE.html) Review the breaking changes first.

```sh
python -m pip install aictx
```

Run in a disposable directory. The agent names below are labels. You can try the whole exchange without installing any coding clients.

```sh
git init -q
aictx team add R7 --agent-id lead --goal "Round refunds per line" --file billing.py
aictx team add R8 --agent-id lead --goal "Review tax" --file billing.py
aictx team claim R7 --agent-id claude
aictx team claim R8 --agent-id codex
```

The last command exits with code 2 and identifies the owner.

```json
{"error": "Scope reserved by claude on R7"}
```

Pass the original task to Codex. These revisions assume no intervening edits.

```sh
aictx team handoff R7 --agent-id claude --revision 2 --to codex --summary "Review rounding" --decision "Round per line"
aictx team claim R7 --agent-id codex
```

The final claim returns the decision. In a real session, read `aictx team status R7` for the latest revision. [Set up client hooks](https://aictx.org/TEAM.html) to check supported edits. Reservations are cooperative and shell writes can bypass them.

## What changes in your workflow?

| Situation | Without AICTX | With AICTX |
|---|---|---|
| Two tasks touch one file | Compare task scopes or coordinate in chat | [Team mode](https://aictx.org/TEAM.html) rejects overlapping claims across linked Git worktrees on one machine |
| A dependency changed after a check | Compare the handoff with the current diff | [A transfer](https://aictx.org/TRANSFERS.html) flags detected drift and retires stale evidence in the same checkout |
| A change could undo a decision | Find the rationale and relevant test by hand | [A decision](https://aictx.org/DECISIONS.html) links Git paths to a reason and regression tests |

Use each feature independently. For a self-contained request you can skip AICTX. Separate clones share committed decisions through Git. Private task databases stay local.

## Check a decision in your own repository

Use existing paths. Commit the new JSON record under `.aictx-decisions/`. In a trusted project with pytest installed, run the matching tests for your changes.

```sh
aictx decision add refund --why "Round each line before summing" --file billing.py --test tests/test_billing.py
aictx decision check --base HEAD --run python -m pytest -q
```

## What we measured

In three local runs, eight CLI processes competed for one file under eight different task IDs. **Each run accepted one claim and refused seven.** The experiment measures reservation behavior. It makes no prediction about model costs, productivity or client compliance.

[Reproduce the experiment](https://aictx.org/BENCHMARKS.html) · [Raw CSV](https://github.com/oldskultxo/aictx/blob/main/benchmarks/results/reservations.csv) · [MCP](https://aictx.org/MCP.html) · [Contributing](https://github.com/oldskultxo/aictx/blob/main/CONTRIBUTING.md) · [Changelog](https://github.com/oldskultxo/aictx/blob/main/CHANGELOG.md)
