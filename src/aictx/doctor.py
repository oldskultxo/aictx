from __future__ import annotations

from pathlib import Path
from typing import Any

from ._version import __version__
from .contract_compliance import load_contract_compliance_history, summarize_contract_compliance_history
from .continuity.quality import build_continuity_quality_report
from .failures import load_failures
from .lifecycle import build_lifecycle_status
from .report import build_repo_map_report, read_jsonl
from .runner_integrations import (
    AICTX_END,
    AICTX_START,
    COPILOT_FINALIZE_PROMPT_PATH,
    COPILOT_INSTRUCTIONS_PATH,
    COPILOT_PATH_INSTRUCTIONS_PATH,
    COPILOT_RESUME_PROMPT_PATH,
)
from .state import REPO_METRICS_DIR, REPO_STRATEGY_MEMORY_DIR


def _check(name: str, status: str, summary: str, *, details: dict[str, Any] | None = None, recommended_action: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": str(name or ""),
        "status": status if status in {"ok", "warning", "error"} else "warning",
        "summary": str(summary or ""),
        "details": details or {},
    }
    if recommended_action:
        payload["recommended_action"] = recommended_action
    return payload


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError:
        return ""


def _aggregate_status(checks: list[dict[str, Any]]) -> str:
    statuses = {str(item.get("status") or "warning") for item in checks}
    if "error" in statuses:
        return "error"
    if "warning" in statuses:
        return "warning"
    return "ok"


def _quality_issue_action(issue: dict[str, Any]) -> dict[str, Any]:
    code = str(issue.get("code") or "")
    source_id = str(issue.get("source_id") or "")
    related_paths = list(issue.get("related_paths", []) or []) if isinstance(issue.get("related_paths"), list) else []
    if code == "missing_continuity_view":
        return {
            "code": code,
            "action": "regenerate_continuity_view",
            "command": "aictx view --repo .",
            "reason": str(issue.get("summary") or ""),
            "related_paths": related_paths,
            "safe": True,
        }
    if code == "missing_repomap":
        return {
            "code": code,
            "action": "refresh_repomap_if_enabled",
            "command": "aictx map refresh --repo . --json",
            "reason": str(issue.get("summary") or ""),
            "related_paths": related_paths,
            "safe": True,
        }
    if code in {"missing_linked_file", "obsolete_decision", "stale_handoff", "stale_continuity_view"} or code.endswith("_loaded_context"):
        return {
            "code": code,
            "source_id": source_id,
            "action": "verify_or_demote_stale_continuity",
            "command": "aictx doctor --repo . --json",
            "reason": str(issue.get("reason") or issue.get("summary") or ""),
            "related_paths": related_paths,
            "safe": True,
            "cleanup_note": "Review with `aictx view --repo .`; avoid hand-editing `.aictx/`. Use `aictx clean --repo .` only for an intentional full repo reset.",
        }
    if code == "missing_validation_evidence":
        return {
            "code": code,
            "action": "run_expected_validation",
            "command": str(issue.get("recommendation") or "record validation in the next aictx finalize"),
            "reason": str(issue.get("summary") or ""),
            "related_paths": related_paths,
            "safe": True,
        }
    return {
        "code": code,
        "action": "inspect_issue",
        "command": "aictx doctor --repo . --json",
        "reason": str(issue.get("summary") or ""),
        "related_paths": related_paths,
        "safe": True,
    }


def _build_action_plan(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(action: dict[str, Any]) -> None:
        key = (
            str(action.get("code") or action.get("action") or ""),
            str(action.get("source_id") or ""),
            str(action.get("command") or ""),
        )
        if key in seen:
            return
        seen.add(key)
        actions.append(action)

    for check in checks:
        recommended = str(check.get("recommended_action") or "").strip()
        if recommended:
            add({
                "code": str(check.get("name") or ""),
                "action": "run_recommended_action",
                "command": recommended,
                "reason": str(check.get("summary") or ""),
                "safe": True,
            })
        if check.get("name") == "continuity_quality":
            details = check.get("details") if isinstance(check.get("details"), dict) else {}
            for issue in details.get("issues", []) if isinstance(details.get("issues"), list) else []:
                if isinstance(issue, dict):
                    add(_quality_issue_action(issue))
        if check.get("name") == "lifecycle_status":
            details = check.get("details") if isinstance(check.get("details"), dict) else {}
            for warning in details.get("warnings", []) if isinstance(details.get("warnings"), list) else []:
                if not isinstance(warning, dict):
                    continue
                add({
                    "code": str(warning.get("code") or "lifecycle_warning"),
                    "action": "close_open_lifecycle",
                    "command": 'aictx finalize --repo . --status success|failure --summary "<what happened>" --json',
                    "reason": str(warning.get("summary") or ""),
                    "safe": True,
                })
    return actions[:20]


def _copilot_integration_snapshot(repo: Path) -> dict[str, Any]:
    repo_file = repo / COPILOT_INSTRUCTIONS_PATH
    path_file = repo / COPILOT_PATH_INSTRUCTIONS_PATH
    resume_prompt = repo / COPILOT_RESUME_PROMPT_PATH
    finalize_prompt = repo / COPILOT_FINALIZE_PROMPT_PATH
    repo_text = _read_text(repo_file)
    path_text = _read_text(path_file)
    repo_block = ""
    if AICTX_START in repo_text and AICTX_END in repo_text:
        start = repo_text.index(AICTX_START)
        end = repo_text.index(AICTX_END, start) + len(AICTX_END)
        repo_block = repo_text[start:end]
    return {
        "best_effort_instruction_based": True,
        "repo_instructions": repo_file.exists(),
        "repo_instructions_managed": AICTX_START in repo_text and AICTX_END in repo_text,
        "repo_instructions_block_chars": len(repo_block),
        "repo_instructions_block_within_code_review_limit": bool(repo_block) and len(repo_block) <= 4000,
        "repo_resume_command": "aictx transfer resume" in repo_block or "--agent-id copilot" in repo_text and "--adapter-id copilot-vscode" in repo_text and "aictx resume" in repo_text,
        "repo_finalize_command": "aictx transfer finish" in repo_block or "--agent-id copilot" in repo_text and "--adapter-id copilot-vscode" in repo_text and "aictx finalize" in repo_text,
        "path_instructions": path_file.exists(),
        "path_instructions_apply_to_all": 'applyTo: "**/*"' in path_text or "applyTo: '**/*'" in path_text,
        "path_instructions_managed": AICTX_START in path_text and AICTX_END in path_text,
        "resume_prompt": resume_prompt.exists(),
        "finalize_prompt": finalize_prompt.exists(),
        "verification_hint": "In Copilot Chat, expand response References and confirm .github/copilot-instructions.md is listed.",
    }


def _capture_quality_snapshot(repo: Path) -> dict[str, Any]:
    logs = read_jsonl(repo / REPO_METRICS_DIR / "execution_logs.jsonl")
    feedback = read_jsonl(repo / REPO_METRICS_DIR / "execution_feedback.jsonl")
    capture_fields = ["files_opened", "files_edited", "commands_executed", "tests_executed", "notable_errors", "error_events"]
    coverage = {
        field: sum(1 for row in logs if isinstance(row.get(field), list) and bool(row.get(field)))
        for field in capture_fields
    }
    ratios: list[float] = []
    for row in feedback:
        summary = row.get("agent_summary") if isinstance(row.get("agent_summary"), dict) else {}
        quality = summary.get("capture_quality") if isinstance(summary.get("capture_quality"), dict) else {}
        ratio = quality.get("coverage_ratio") if isinstance(quality, dict) else None
        if isinstance(ratio, (int, float)):
            ratios.append(float(ratio))
    return {
        "avg_capture_quality": round(sum(ratios) / len(ratios), 4) if ratios else None,
        "capture_coverage": coverage,
    }


def _memory_hygiene_snapshot(repo: Path) -> dict[str, Any]:
    strategies = read_jsonl(repo / REPO_STRATEGY_MEMORY_DIR / "strategies.jsonl")
    failures = load_failures(repo)
    seen_strategies: set[tuple[Any, ...]] = set()
    duplicate_strategies = 0
    for row in strategies:
        key = (
            row.get("task_type"),
            tuple(row.get("files_used", []) if isinstance(row.get("files_used"), list) else []),
            tuple(row.get("commands_executed", []) if isinstance(row.get("commands_executed"), list) else []),
        )
        if key in seen_strategies:
            duplicate_strategies += 1
        seen_strategies.add(key)
    seen_failures: set[str] = set()
    duplicate_failures = 0
    for row in failures:
        signature = str(row.get("signature") or "")
        if signature and signature in seen_failures:
            duplicate_failures += 1
        seen_failures.add(signature)
    return {
        "stale_strategy_candidates": max(0, len(strategies) - 50),
        "duplicate_strategy_candidates": duplicate_strategies,
        "duplicate_failure_candidates": duplicate_failures,
    }


def build_doctor_report(repo_root: Path, *, release_readiness: bool = False) -> dict[str, Any]:
    """Build a read-only diagnostic report.

    Default mode is a general user-repo health check. ``release_readiness``
    enables stricter checks that are specific to this aictx repository release
    gate, such as Makefile/CI contract enforcement.
    """
    repo = Path(repo_root).expanduser().resolve()
    checks: list[dict[str, Any]] = []
    recommended_actions: list[str] = []

    checks.append(_check("cli_version", "ok", f"aictx {__version__}", details={"version": __version__}))

    initialized = (repo / ".aictx").is_dir()
    checks.append(_check(
        "repo_initialized",
        "ok" if initialized else "error",
        "repo-local .aictx scaffold is present" if initialized else "repo-local .aictx scaffold is missing",
        recommended_action="run aictx init --repo ." if not initialized else "",
    ))

    runner_files = {
        "AGENTS.md": (repo / "AGENTS.md").exists(),
        "CLAUDE.md": (repo / "CLAUDE.md").exists(),
        ".claude/settings.json": (repo / ".claude" / "settings.json").exists(),
        ".github/copilot-instructions.md": (repo / COPILOT_INSTRUCTIONS_PATH).exists(),
        ".github/instructions/aictx.instructions.md": (repo / COPILOT_PATH_INSTRUCTIONS_PATH).exists(),
    }
    present_count = sum(1 for value in runner_files.values() if value)
    checks.append(_check(
        "runner_files_present",
        "ok" if present_count else "warning",
        f"{present_count}/{len(runner_files)} runner integration files present",
        details=runner_files,
        recommended_action="run aictx init --repo . to refresh runner integrations" if not present_count else "",
    ))

    copilot = _copilot_integration_snapshot(repo)
    copilot_required = [
        "repo_instructions",
        "repo_instructions_managed",
        "repo_instructions_block_within_code_review_limit",
        "repo_resume_command",
        "repo_finalize_command",
        "path_instructions",
        "path_instructions_apply_to_all",
        "path_instructions_managed",
        "resume_prompt",
        "finalize_prompt",
    ]
    copilot_ok = all(bool(copilot.get(key)) for key in copilot_required)
    checks.append(_check(
        "copilot_instruction_hardening",
        "ok" if copilot_ok else "warning",
        "Copilot AICTX instruction hardening is present" if copilot_ok else "Copilot AICTX instruction hardening is incomplete",
        details=copilot,
        recommended_action="run aictx init --repo . to refresh Copilot instruction files" if not copilot_ok else "",
    ))

    makefile = _read_text(repo / "Makefile")
    ci_workflow = _read_text(repo / ".github" / "workflows" / "ci.yml")
    lifecycle_details = {
        "makefile_present": bool(makefile),
        "uses_task_flag": "--task" in makefile,
        "uses_request_flag": "--request" in makefile,
        "ci_delegates_to_make_ci": "make ci" in ci_workflow,
    }
    lifecycle_has_old_request = bool(makefile) and lifecycle_details["uses_request_flag"]
    lifecycle_ok = bool(makefile) and lifecycle_details["uses_task_flag"] and not lifecycle_has_old_request
    if release_readiness or bool(makefile):
        checks.append(_check(
            "lifecycle_smoke_compatibility",
            "ok" if lifecycle_ok else ("error" if release_readiness else "warning"),
            "smoke lifecycle uses --task" if lifecycle_ok else (
                "smoke lifecycle is not aligned with --task" if bool(makefile) else "Makefile smoke lifecycle is not present"
            ),
            details=lifecycle_details,
            recommended_action="update Makefile smoke lifecycle to use aictx resume --task and remove --request" if bool(makefile) and not lifecycle_ok else "",
        ))
    if release_readiness:
        make_ci_ok = bool(makefile) and "ci:" in makefile and "make ci" in ci_workflow
        checks.append(_check(
            "makefile_ci_compatibility",
            "ok" if make_ci_ok else "warning",
            "CI delegates release gate to make ci" if make_ci_ok else "make ci is not clearly the canonical CI/release gate",
            details={"makefile_has_ci_target": "ci:" in makefile, "workflow_mentions_make_ci": "make ci" in ci_workflow},
            recommended_action="make GitHub Actions call make ci and keep release readiness in Makefile" if not make_ci_ok else "",
        ))

    repo_map = build_repo_map_report(repo)
    repo_map_ok = bool(repo_map.get("query_available")) or not bool(repo_map.get("enabled"))
    checks.append(_check(
        "repomap_status",
        "ok" if repo_map_ok else "warning",
        "RepoMap query path is available" if repo_map.get("query_available") else "RepoMap has no queryable index",
        details=repo_map,
        recommended_action="run aictx map refresh --repo . --json" if bool(repo_map.get("enabled")) and not bool(repo_map.get("query_available")) else "",
    ))

    capture = _capture_quality_snapshot(repo)
    capture_quality = capture.get("avg_capture_quality")
    capture_coverage = capture.get("capture_coverage") if isinstance(capture.get("capture_coverage"), dict) else {}
    capture_status = "ok" if isinstance(capture_quality, (int, float)) and capture_quality >= 0.5 else "warning"
    checks.append(_check(
        "capture_quality",
        capture_status,
        f"average capture quality: {capture_quality}" if capture_quality is not None else "capture quality has insufficient samples",
        details={"avg_capture_quality": capture_quality, "capture_coverage": capture_coverage},
        recommended_action="run normal lifecycle with explicit capture fields or wrapper capture enabled" if capture_status == "warning" else "",
    ))

    contract = summarize_contract_compliance_history(load_contract_compliance_history(repo, limit=500))
    violated = int(contract.get("violated") or 0)
    partial = int(contract.get("partial") or 0)
    evaluated = int(contract.get("evaluated") or 0)
    contract_status = "ok" if evaluated > 0 and violated == 0 and partial == 0 else "warning"
    checks.append(_check(
        "contract_compliance_health",
        contract_status,
        "contract compliance history is healthy" if contract_status == "ok" else "contract compliance has gaps or insufficient evaluated history",
        details=contract,
        recommended_action="inspect recent contract gaps and ensure finalize observes first action, scope, and canonical test" if contract_status == "warning" else "",
    ))

    hygiene = _memory_hygiene_snapshot(repo)
    stale_count = int(hygiene.get("stale_strategy_candidates") or 0)
    duplicate_count = int(hygiene.get("duplicate_strategy_candidates") or 0) + int(hygiene.get("duplicate_failure_candidates") or 0)
    hygiene_status = "ok" if stale_count == 0 and duplicate_count == 0 else "warning"
    checks.append(_check(
        "stale_duplicate_memory",
        hygiene_status,
        "no stale or duplicate memory reported" if hygiene_status == "ok" else "stale or duplicate memory needs cleanup",
        details=hygiene,
        recommended_action="run maintenance/compaction diagnostics before release" if hygiene_status == "warning" else "",
    ))

    lifecycle_status = build_lifecycle_status(repo)
    lifecycle_warnings = lifecycle_status.get("warnings") if isinstance(lifecycle_status.get("warnings"), list) else []
    checks.append(_check(
        "lifecycle_status",
        "warning" if lifecycle_warnings else "ok",
        "lifecycle warnings found" if lifecycle_warnings else "lifecycle control loop has no open warnings",
        details=lifecycle_status,
        recommended_action="resume or finalize open AICTX lifecycle sessions before starting unrelated work" if lifecycle_warnings else "",
    ))

    continuity_quality = build_continuity_quality_report(repo)
    quality_score = int(continuity_quality.get("score") or 0)
    quality_status = str(continuity_quality.get("status") or "warning")
    checks.append(_check(
        "continuity_quality",
        quality_status if quality_status in {"ok", "warning", "error"} else "warning",
        f"continuity quality: {quality_score}/100",
        details=continuity_quality,
        recommended_action="inspect continuity quality warnings before relying on repo-local memory" if quality_status != "ok" else "",
    ))

    for item in checks:
        action = str(item.get("recommended_action") or "").strip()
        if action and action not in recommended_actions:
            recommended_actions.append(action)
    action_plan = _build_action_plan(checks)

    return {
        "status": _aggregate_status(checks),
        "repo": repo.as_posix(),
        "version": __version__,
        "mode": "release_readiness" if release_readiness else "general",
        "checks": checks,
        "recommended_actions": recommended_actions,
        "action_plan": action_plan,
    }
