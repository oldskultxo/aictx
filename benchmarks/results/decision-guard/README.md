# Regression selection on AICTX

Local experiment on Linux, CPython 3.12.16 and pytest 9.2.0. The selector maps `src/aictx/scope.py` and `src/aictx/transfer.py` to two test files. The archive is disposable. A deliberate mutation turns off the branch stripping the member suffix from Java static imports. The maintained `CONTINUITY.md` baseline contains the same reason, paths and tests. The manual baseline gets the exact two test files for free, with no charge for reading the note. No model is involved.

| Case | Full suite, one run | Manual selection, median of three | AICTX, median of three |
|---|---:|---:|---:|
| Unrelated note | 30.83 s | skipped by design | 0.19 s, no tests |
| Broken static import tracking | 29.81 s | 4.10 s | 4.21 s |
| Restored behavior, whitespace change | 31.34 s | 4.22 s | 3.87 s |

All three methods identified the same two failing tests on the mutation. Both focused methods ran 28 tests instead of 614. The practical benefit is automatic lookup, path validation and execution using the chosen runner. Manual selection is competitive when the mapping is already known. The full suite remains necessary. The two test files were selected with knowledge of the component under test. This experiment does not estimate the percentage of arbitrary bugs detected. Timing varies with machine load. The local packaging job overlapped part of the restored case.

The [raw timings](check.csv) include a zero placeholder for the unrelated manual no-op. Exit 1 is expected for the regression. The [scope matrix](scope.csv) is a separate check of stale process evidence with 12 targeted file layouts, with and without explicit declarations. All 24 withdrew a previous zero exit after an input changed. Python checks the input bytes in every language example. This does not test compiler resolution. Unresolved aliases, computed imports, unusual directory layouts and runtime selection still require explicit inputs.

From the repository root, with pytest installed and the relevant revision checked out, run

```bash
python benchmarks/decision_guard.py
PYTHONPATH=src python benchmarks/scope_matrix.py
```

The timing script deliberately depends on the Java parser shape and the example mapping. Update the mutation and expected failures when either changes. Timing and coverage results refer to the branch before any future changes to that mapping. No claim is made about provider billing, agent speed or test-suite equivalence.
