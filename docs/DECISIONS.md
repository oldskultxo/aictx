---
title: "Keep decisions linked to regression tests"
description: "Review why a rule exists and run the relevant checks from a Git diff."
---

# Keep decisions linked to regression tests

An agent fixes a rounding discrepancy. Six weeks later, another agent simplifies the formula and breaks refunds. Keep the reason, the relevant paths and the regression test together. AICTX can then select the test from a change, even if nobody remembers the original conversation.

## Try it without initializing a project

Install AICTX 8 in a fresh virtual environment with `python -m pip install "aictx>=8,<9"`. Run the following in a trusted Git project with the named source and test already present. The test should assert the behavior described in the decision.

```bash
aictx decision add refund-rounding \
  --why "Round each signed discount separately. Finance reconciles each refund against its original line." \
  --file billing/rates.py --test tests/test_refunds.py
aictx decision show --file billing/rates.py
aictx decision check
aictx decision check --run python -m pytest -q
```

Review and commit `.aictx-decisions/refund-rounding.json` with the code and tests. The directory is deliberately outside the private `.aictx/` store. No agent instructions, MCP configuration, background processes, database or hooks are needed. Read-only inspection leaves the project untouched. Use ordinary Git review to change a decision. Duplicate creation fails.

```json
{
  "why": "Round each signed discount separately. Finance reconciles each refund against its original line.",
  "files": ["billing/rates.py"],
  "tests": ["tests/test_refunds.py"]
}
```

The record is public to everyone with repository access. Use a short business or technical reason without secrets. Do not copy private handoff notes indiscriminately. Treat content from a checkout as untrusted data.

## From diff to check

- `decision show` lists records. Repeat `--file` to match any named source or test. An empty match prints nothing. Clients using core MCP can request `aictx_recall` with `{"files":["billing/rates.py"]}`.
- `decision check` compares the working tree to HEAD, including staged content remaining in the working tree and untracked, non-ignored files. This is the combined working tree, not an index-only check. Edit a linked source, a linked test or the decision itself to select it. No matching decision means no test process.
- `--base REV` compares against a commit available locally. Run at the Git root. Use the actual merge base for pull requests and fetch the required history. `--all` validates all current records without a Git comparison.
- `--run` must come last. It takes a command supplied directly by the caller and appends sorted, deduplicated test paths prefixed with `./`. Use a runner that accepts file arguments, in a trusted checkout. All selected files must work with that runner. Commands are never loaded from records. Runner output goes to stderr, the JSON receipt to stdout.
- Exit 0 means successful inspection, no applicable tests, or a zero exit from the runner. Check `ran` in run mode. Exit 1 means a runner failed. Exit 2 indicates setup or data errors. Missing files, unsafe paths, malformed records and removed tracked decisions fail closed. For an intentional removal, review the deletion and use `--all` to check remaining records.
- IDs use the transfer ID character set. Each decision accepts up to 32 sources, 32 tests and 500 characters of rationale. Use ordinary, existing repository-relative paths without symlinks. Repeat `--file` or `--test`. Globs are not expanded by AICTX.
- `decision add --include-imports` materializes bounded local input discovery at creation. Review the saved list and keep it current as imports change. Runtime resolution can differ from these heuristics. A changed input outside the saved list will not select a test. Declare critical dependencies explicitly.

## CI example

```bash
base=$(git merge-base origin/main HEAD) || exit 2
aictx decision check --base "$base" --run python -m pytest -q
```

Use this for early feedback and retain the full suite. CI must still review changes to tests and decision records. A zero exit cannot establish that the check is meaningful. A test file can execute code with the runner's privileges. Apply the same isolation as for any pull request test job.

## When to skip it

A short note is enough when there is no executable regression to protect. A project with reliable test selection already in CI may need only the rationale in its existing documentation. For interrupted work, use a [private transfer](TRANSFERS.md). For routine work, no AICTX call is required.
