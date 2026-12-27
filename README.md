# AICTX 8

[![CI](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml/badge.svg)](https://github.com/oldskultxo/aictx/actions/workflows/ci.yml) · [Documentation](https://aictx.org/) · [Upgrading from 7](docs/UPGRADE.md)

**Keep decisions tied to tests and pass work between coding agents.** AICTX runs locally with Python 3.11+ and the standard library. Git carries shared decisions and coordinates linked worktrees. No account or background service is required.

| When | Start here | Stored in |
|---|---|---|
| A change could break an old decision | [Decision checks](docs/DECISIONS.md) | Reviewed JSON in Git |
| A new session needs a specific task | [Task transfers](docs/TRANSFERS.md) | Private SQLite in the checkout |
| Two agents might edit the same file | [Local teams](docs/TEAM.md) | SQLite in the common Git directory |

## Try a decision in this checkout

Use a virtual environment. Install from this checkout for version 8. Check the version before using the examples.

```sh
python -m pip install . pytest
aictx --version
aictx decision show --file src/aictx/scope.py
aictx decision check --all --run python -m pytest -q
```

In your own repository, link a rationale to existing source and test paths. Commit the resulting file under `.aictx-decisions/`. Use a trusted runner and keep your full test suite in CI.

```sh
aictx decision add refund --why "Round each line before summing" --file billing.py --test tests/test_billing.py
aictx decision check --base HEAD --run python -m pytest -q
```

## Hand off a task

```sh
aictx init
aictx transfer start R7 --goal "Check refund rounding" --agent-id claude --file billing.py
aictx transfer resume R7 --brief
```

Review changed inputs and rerun checks when needed. A saved report alone cannot verify a result. For a self-contained request you can skip AICTX.

## Coordinate clients

From a trusted Git root, install project hooks for your chosen client. Enable them in the client before starting. Replace billing.py with your own path.

```sh
aictx team hooks codex
aictx team add R8 --agent-id lead --goal "Review rounding" --file billing.py --to codex
aictx team run codex
```

Claude Code and Copilot CLI use `claude` and `copilot`. Reservations are cooperative. Shell writes can bypass edit hooks. Different clones have independent queues. See [what was tested](docs/BENCHMARKS.md).

[Local MCP setup](docs/MCP.md) · [Agent integrations](integrations/) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
