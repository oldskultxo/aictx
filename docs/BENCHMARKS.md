---
title: "What AICTX measures"
description: "Reproduce checks for coordination, transfer evidence and decision selection."
---

# What the tests establish

## Eight tasks competing for one file

Run from the root of an AICTX checkout with Python 3.11+ and Git. The script runs the checkout code in temporary repositories. It needs no credentials.

```sh
python benchmarks/reservations.py
```

| Round | Independent task IDs | Accepted | Refused for overlap |
|---|---:|---:|---:|
| 1 | 8 | 1 | 7 |
| 2 | 8 | 1 | 7 |
| 3 | 8 | 1 | 7 |

[Raw CSV](https://github.com/oldskultxo/aictx/blob/main/benchmarks/results/reservations.csv) · [Experiment source](https://github.com/oldskultxo/aictx/blob/main/benchmarks/reservations.py)

Each process tries to claim its own task on billing.py. The experiment checks that every rejection names the winning owner and task. Any other error fails the run. These results cover the local reservation check on AICTX 8.0.0 (Linux, Python 3.12). They do not measure throughput, token savings or conflict rates in real teams.

## 8.1 native hook simulation

Run `python benchmarks/assistant.py` from the checkout. Ten rounds each start five fresh CLI processes with synthetic Claude and Codex events. Each round observes a file, checks a competing claim and ends the session. All ten conflicts were denied. Routine start, pre-edit, post-edit and end events produced zero bytes on stdout.

On Linux with Python 3.12 the median before and after costs were 66.4 and 65.9 ms respectively, including process startup. This adds latency even in quiet mode. The experiment excludes client startup, network calls and model inference. [Raw timings](https://github.com/oldskultxo/aictx/blob/feat/8.1/benchmarks/results/assistant.csv).

## Additional checks

Run `make ci` in a clean checkout with Python 3.11+ and Git. The suite validates the CLI, MCP, generated integrations and installation from a wheel. To inspect one area, use the commands below after `make venv` and activation of .venv.

| Command | Question |
|---|---|
| `python -m pytest -q tests/test_team.py` | Can eight processes claim one task twice? Can three MCP processes pass a decision along? |
| `python -m pytest -q tests/test_core.py tests/test_transfer.py` | Does changed code retire evidence? Can competing writers overwrite a revision? |
| `python -m pytest -q tests/test_decision_guard.py` | Does the Git diff select the linked regression? |
| `python -m pytest -q tests/test_v8.py` | Do initialization and the default MCP profile preserve their boundaries? |

During team development three races each produced a single successful claim and seven refusals. Three relays finished across separate stdio servers. Hook payloads and launch fixtures were simulated. See [team limitations](TEAM.md).

## Historical results

[Protocol measurements](https://github.com/oldskultxo/aictx/tree/main/benchmarks/results/core) and [test selection experiments](https://github.com/oldskultxo/aictx/tree/main/benchmarks/results/decision-guard) describe earlier code and test counts. Use the recorded revisions when reproducing them. Their timings do not establish version 8 speedups.

For a model comparison run the same tasks on isolated copies, alternate order and include the cost of writing handoffs. Record completion, failed tests, elapsed time, token use and repeated errors. Compare against the same agents without AICTX. The local correctness checks cannot establish savings or live three-client interoperability.
