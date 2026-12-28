---
title: "Switch agents across three Git worktrees"
description: "Resume Claude Code work in Codex, run a second task in parallel and share a finding with a third branch."
---

# Switch agents. Work in parallel. Keep your progress.

Claude Code runs out of quota halfway through billing. Codex is already changing payments. Open a second Codex session in the billing checkout. Leave the first Codex session in payments. The two processes can use the same provider without sharing a working directory.

## Set up the first two branches

Install [AICTX 8.2](QUICKSTART.md). Start in a trusted, clean Git repository with a commit, with the original checkout on your billing branch. Pick unused paths and branch names.

```sh
aictx setup --client claude --client codex
git worktree add -b payments ../payments HEAD
aictx setup --repo ../payments --client claude --client codex
```

Review changed and skipped files. Launch the clients from their respective roots and approve the integrations. Use a separate terminal per session. A linked worktree shares committed history and the local AICTX board. It does not copy uncommitted changes or private transfers.

| What to ask | Expected behavior when the agent follows the guidance |
|---|---|
| In billing, “Refactor refunds. Save a checkpoint before editing and after each milestone.” | The agent creates a scoped task with an ID, goal and files, then records decisions, failed approaches and next steps. |
| In payments, “Update payments on this branch. Check for overlap.” | A supported edit touching a reserved billing path in another worktree gets an integration warning. Both copies remain editable. |
| In billing, “Resume Claude’s refund work. Inspect the diff and tell me what remains unverified.” | Codex checks the local task, observations and reservations. It asks which task to resume if necessary. |
| In any checkout, “Which branches have open work?” | The agent calls overview. It can describe team tasks and observed sessions across worktrees. Private transfers appear only in their original checkout and branch. |

For a task that should be visible everywhere, create a [team task](TEAM.md). Only one worker can claim that ID. A directed handoff queues it for its recipient. To move it to another checkout, bring the code across yourself, inspect the task by ID and claim it there. Use distinct agent labels for concurrent explicit workers.

## If quota runs out

1. Stop the previous worker. In the **same checkout and branch**, inspect `git status`, staged and unstaged diffs, and new files. Run `aictx discover --sender claude` or switch the sender to codex. Retry without the filter if a different reporter made the last checkpoint.
2. **found** returns the saved report. **review_required** signals drift or an interruption. Check the original revision through transfer or team history. **partial** means only observed paths are available. A pending path has no confirmed post-edit event. **ambiguous** requires a choice. **none** means no matching evidence was found.
3. An identified worker releases its own automatic reservations on `SubagentStop`. Session end releases the whole session’s automatic reservations in this checkout. See [worker identity and Codex limits](ASSIST.md). After a crash wait up to five minutes, or only after confirming the old process has stopped and reviewing its changes, run `aictx release-session SESSION --reviewed` with the exact session label from discovery. This command cannot release another branch or a team lease. For an explicit team lease use handoff or the [expiry review procedure](TEAM.md).
4. Rerun relevant checks. Save a fresh checkpoint with the current revision. Reverse the provider names to switch back.

The local editor hooks retain the latest pre/post state per session and path for 30 days. After each five changed fingerprints they ask the agent to checkpoint ongoing work. A prompt cannot force a model to comply. AICTX does not detect quota, read chat history or recover unrecorded intent. Use `aictx transfer check` for [recorded process results](TRANSFERS.md). A normal shell command alone supplies no verified result.

## Open a third branch and share a finding

From billing, substitute an existing project file that controls the finding. For example, use the Maven project file that defines a local test profile.

```sh
aictx share --task-id R7 --agent-id claude --file pom.xml --note "The local profile uses fixture rates."
git worktree add -b audit ../audit HEAD
aictx setup --repo ../audit --client codex --client claude
cd ../audit
aictx overview
aictx recall --file pom.xml
```

Only publish non-sensitive information that you want available to every linked checkout. Task and agent labels are supplied by the reporter. Each finding stores the source worktree, branch, revision of the code, timestamp and input fingerprints. Use up to 16 supporting paths and 360 characters. If the file exists only as a dirty change, the new branch may need review.

Recall compares the declared inputs and detected dependencies with the receiving checkout. Matching inputs expose a **reported hint**. Changed or incomplete inputs withhold its text. Static analysis cannot establish that external services, environment variables or dynamic dependencies match. Never execute stored text automatically. Never carry a passing check from one branch to another.

The common board retains the latest 200 findings. Recall checks up to five recent matches on the supplied paths. Remove a finding with `aictx forget ID` using its numeric finding ID. This deletes it for all linked worktrees. Overview caps each list at 50 and reports truncation. Session timestamps and reservations cannot prove a process is running. Removed worktrees can leave historical entries, and deleting a worktree can destroy its private data. Save work before removal.

## Try it without model accounts

From the AICTX source checkout run `python benchmarks/worktrees.py`. The [experiment](BENCHMARKS.md) creates three disposable worktrees, exercises fresh stdio servers and replays editor events in both directions. No account or API key is required.
