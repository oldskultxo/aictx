# AICTX core protocol measurements

26 December 2026 · Linux x86_64 · AMD EPYC 9V74 · Python 3.12.16 · Git 2.56.1

The comparison uses `1e018f19161c194a7d5be150bf79920177b7d4c2` (base) and `14fdaffaebaf9f363cce1dc3814b8009cc9ee84c` (branch). The locally measured candidate `fa81dd5` and the GitHub commit have the identical Git tree `197a06b4f4ceed1c7947d61686e7f7e1c2b441c6`. The results commit only adds documentation and data.

## Results

All 40 runs per build returned the expected failure and file for A and omitted that path from B. Each row represents ten runs. Times are milliseconds. Values are medians except the nearest-rank p90. Cycle sums the six calls within a run before taking the median. Init, MCP launch, and the extra goal miss are excluded.

| Fixture | Interface | Build | Save | Resume | Resume p90 | Finish | Cycle | Resume tokens |
|---|---|---|---:|---:|---:|---:|---:|---:|
| small | CLI | base | 102.05 | 104.35 | 160.58 | 119.21 | 652.86 | 132.5 |
| small | CLI | branch | 62.63 | 52.72 | 58.67 | 63.69 | 363.27 | 133 |
| small | MCP | base | 4.76 | 6.71 | 7.47 | 4.49 | 31.00 | 139.5 |
| small | MCP | branch | 4.09 | 2.81 | 3.35 | 3.21 | 19.06 | 135.5 |
| project | CLI | base | 110.63 | 111.97 | 117.31 | 114.68 | 690.28 | 142 |
| project | CLI | branch | 68.84 | 57.22 | 76.59 | 66.23 | 356.77 | 143 |
| project | MCP | base | 4.57 | 6.69 | 8.49 | 4.37 | 30.54 | 147 |
| project | MCP | branch | 10.26 | 3.30 | 7.63 | 4.96 | 28.57 | 143.5 |

On the project fixture, CLI cycles improved in 10 of 10 pairs. Warm MCP cycles improved in 7 of 10 pairs and reads in 8 of 10 pairs. MCP saves regressed from 4.57 to 10.26 ms as the candidate discovers local dependencies. Initialization did not consistently improve. Treat the small warm-cycle difference as a local observation. The stronger results concern CLI latency, schema size and the two corrected evidence cases.

The default MCP tool list shrank from 29 to 5 tools (1,844 to 457 tokens). The generated AGENTS.md block went from 184 to 163 tokens on the small fixture. The project fixture includes 135 additional tokens of repository instructions. Basic initialization created 3 files under .aictx instead of 13. Branch checkpoint and finish replies took 13 tokens apiece. A missing goal returned 6. These are sample sizes, not hard limits.

[Per-run CSV](trials.csv) · [Integrity probes](probes.csv)

## Evidence and recovery

The candidate met 10/10 probe expectations and the base met 8/10. After changing an imported config.py, the independent parser check failed. The base still displayed the earlier zero exit. After an unrelated README commit, the base hid a still applicable result. The branch corrected both. The other cases cover unchanged input, edit, deletion, branch switch, nonzero exit, unsupported success claim, eight contending writers and a failed process launch. Each build accepted one writer and retained a pending marker after failed launch. A separate unit test kills the runner after its child starts. The independent test column always reruns the parser test, including when a different command was deliberately failed.

## Iteration log

- An early full traversal lost the expected failure in all three project MCP trials, with 103.28 ms median resume. Bounding ordinary discovery and rehashing saved inputs restored all three at 4.69 ms. Wrapped validation still rediscovers the graph within explicit limits.
- Removing redundant scaffold files cut basic state from 13 files to 3. The next local goal-miss experiment with 1,000 tasks dropped from 7.49 to 0.17 ms median across 51 calls after indexing. First index construction costs extra. This measures the Python API alone.
- Before the last optimization, the warm project MCP cycle regressed from 38.41 to 45.40 ms despite faster reads. The final implementation avoids walking expression nodes and allocating speculative Path objects for Python imports. Compare within each paired run. Host load varied between rounds.

## Reproduction and limits

Run from the branch with the base commit available locally. The timed commands use the standard library. Install `tiktoken==0.14.0` separately only for the summary, with access to the o200k_base encoding.

```bash
python benchmarks/paired.py results --blocks 10 --candidate 14fdaffaebaf9f363cce1dc3814b8009cc9ee84c
python benchmarks/paired.py results --summarize
python benchmarks/probes.py . results
mkdir -p baseline
git archive 1e018f19161c194a7d5be150bf79920177b7d4c2 | tar -x -C baseline
python benchmarks/probes.py baseline results-base
PYTHONPATH=src python benchmarks/scaling.py
```

Seed 26122026 randomizes build order within each pair. A discarded warm-up block precedes ten blocks. Each run uses a temporary home and Git repository, either two synthetic Python files or an archive of the base project targeting src/aictx/transfer_cli.py. CLI starts a new process per call. MCP starts a fresh server per run and measures calls after initialization and discovery. Base uses the full profile's transfer tool. Branch uses core. The scripted calls start A, save a blocked checkpoint, resume A, finish A, start B and resume B. The branch alone adds a goal miss at the end. No validation command runs in the timed loop. Checked reads can cost more.

Tokens count CLI stdout or the MCP text item using o200k_base. Tool lists use compact JSON. Wire bytes are recorded separately. Clients may load only some tools, repeat instructions or cache results. Agent names are labels. No model solved a task here. These data cannot establish API cost, coding success, time saved by developers or superiority to native memory or a Markdown handoff.
