# AICTX

**Switch agents. Work in parallel. Keep your progress.**

[![PyPI version](https://img.shields.io/pypi/v/aictx)](https://pypi.org/project/aictx/)
[![Downloads per month](https://img.shields.io/pypi/dm/aictx)](https://pypistats.org/packages/aictx)
[![CI](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml/badge.svg)](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml)

Claude Code hits its usage limit halfway through a refactor. Codex is already working on another branch. Open a second Codex session in Claude’s worktree and ask it to resume. AICTX can return the last recorded decision, the next step and files that still need review.

**[Try the three-branch walkthrough](docs/WORKTREES.md)** · [See the measured results](docs/BENCHMARKS.md)

In one checkout, supported edits block on overlapping reservations. In separate linked worktrees, agents can edit independent copies and get an integration warning. The same team task always has a single owner.

[![Claude reserves billing.py, Codex gets a conflict and Copilot takes README.md. Claude then hands the task to Codex.](https://raw.githubusercontent.com/oldskultxo/aictx/main/docs/images/agent-team.svg)](docs/TEAM.md)

**Local CLI and MCP · Python 3.11+ · No runtime dependencies or model calls by AICTX**

## Quickstart · 8.2

[Install 8.2 and verify your first handoff](docs/QUICKSTART.md) · [Upgrading from 7.x](docs/UPGRADE.md)

With Git and Python 3.11+, run this in an empty directory in a POSIX shell. This preview installs from the 8.2 branch. PyPI 8.1.1 does not include these features.

```sh
python3 -m venv .venv
. .venv/bin/activate
git clone --branch feat/8.2 --single-branch https://github.com/oldskultxo/aictx.git
python -m pip install ./aictx
aictx --version
```

Try a disposable project without any model accounts. The names are labels.

```sh
mkdir refund-demo
cd refund-demo
git init -q
aictx setup --client codex
aictx diagnose
aictx transfer start R7 --agent-id claude --goal "Refund rounding" --decision "Round per line"
aictx discover --sender claude
```

Look for **found**, **R7** and **Round per line**. Launch Codex there, review and approve the integrations, then ask **“Continue the refund work Claude left. Which rounding rule was recorded?”**

In your own trusted Git project, run `aictx setup` once. New integration files stay local using Git info/exclude. Check `skipped` for existing settings, then restart your clients. Use `aictx setup --shared` only to merge and share project settings. Supported edits reserve files automatically. Ask the agent to save decisions and next steps before switching sessions. Check `aictx diagnose` for observed starts and `aictx activity --days 7` for local activity. [Client setup and limits](docs/ASSIST.md)

## Try a collision

Run in a new empty directory after installation. The agent names below are labels. You can try the whole exchange without installing any coding clients.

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

The final claim returns the decision. In a real session, read `aictx team status R7` for the latest revision. [Set up client hooks](docs/TEAM.md) to check supported edits. Reservations are cooperative and shell writes can bypass them.

## What changes in your workflow?

| Situation | Without AICTX | With AICTX |
|---|---|---|
| Two tasks touch one file | Compare task scopes or coordinate in chat | [Team mode](docs/TEAM.md) blocks overlap in one checkout and warns across linked worktrees |
| A dependency changed after a check | Compare the handoff with the current diff | [A transfer](docs/TRANSFERS.md) flags detected drift and retires stale evidence in the same checkout |
| A change could undo a decision | Find the rationale and relevant test by hand | [A decision](docs/DECISIONS.md) links Git paths to a reason and regression tests |

Use each feature independently. For a self-contained request you can skip AICTX. Separate clones share committed decisions through Git. Private task databases stay local.

## Check a decision in your own repository

Use existing paths. Commit the new JSON record under `.aictx-decisions/`. In a trusted project with pytest installed, run the matching tests for your changes.

```sh
aictx decision add refund --why "Round each line before summing" --file billing.py --test tests/test_billing.py
aictx decision check --base HEAD --run python -m pytest -q
```

## What we measured

Run `python benchmarks/worktrees.py` from the source checkout. In both switch directions, a fresh MCP process recovered a saved decision. With only a pre-edit event in another worktree it correctly reported partial progress. The test uses simulated client events and no models. A checkpoint can preserve only what an agent records.

In three local runs, eight CLI processes competed for one file under eight different task IDs. **Each run accepted one claim and refused seven.** The experiment measures reservation behavior. It makes no prediction about model costs, productivity or client compliance.

[Measurements and limits](docs/BENCHMARKS.md) · [Raw CSVs](benchmarks/results/) · [MCP](docs/MCP.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
