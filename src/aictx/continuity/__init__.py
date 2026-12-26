from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..adapters import resolve_entrypoint_arbiter_wrapper
from ..contract_compliance import compact_previous_contract_result, persist_resume_contract
from ..context_planner import build_structural_entry_points
from ..failures import FAILURE_PATTERNS_PATH, lookup_failures
from ..lifecycle import build_lifecycle_status
from ..portability import append_portable_jsonl, write_portable_json, write_portable_jsonl
from ..repo_map.config import is_repomap_enabled
from ..report import build_repo_map_report
from ..runtime_contract import resolve_effective_preferences
from ..runner_contract import build_guard_triggers, build_runner_contract, build_validation_policy
from ..state import (
    REPO_CONTINUITY_DIR,
    REPO_CONTINUITY_SESSION_PATH,
    REPO_MEMORY_DIR,
    read_json,
    read_jsonl,
    touch_session_identity,
    write_json,
)
from ..strategy_memory import load_strategies, select_strategy, strategy_reuse_confidence
from ..work_state import compact_work_state_for_prepare, load_active_work_state_checked, load_recent_inactive_work_state
from .explain import build_loaded_context_metadata

HANDOFF_PATH = REPO_CONTINUITY_DIR / "handoff.json"
HANDOFFS_HISTORY_PATH = REPO_CONTINUITY_DIR / "handoffs.jsonl"
DECISIONS_PATH = REPO_CONTINUITY_DIR / "decisions.jsonl"
SEMANTIC_REPO_PATH = REPO_CONTINUITY_DIR / "semantic_repo.json"
SEMANTIC_REPO_SHARDS_DIR = REPO_CONTINUITY_DIR / "semantic_repo"
DEDUPE_REPORT_PATH = REPO_CONTINUITY_DIR / "dedupe_report.json"
STALENESS_PATH = REPO_CONTINUITY_DIR / "staleness.json"
CONTINUITY_METRICS_PATH = REPO_CONTINUITY_DIR / "continuity_metrics.json"
LAST_EXECUTION_SUMMARY_PATH = REPO_CONTINUITY_DIR / "last_execution_summary.md"
RESUME_CAPSULE_MARKDOWN_PATH = REPO_CONTINUITY_DIR / "resume_capsule.md"
RESUME_CAPSULE_JSON_PATH = REPO_CONTINUITY_DIR / "resume_capsule.json"
CONTINUITY_VIEW_MARKDOWN_PATH = Path(".aictx") / "reports" / "continuity-view.md"
CONTINUITY_VIEW_MERMAID_PATH = Path(".aictx") / "reports" / "continuity-map.mmd"
AICTX_TEXT_SEPARATOR = "────────────────────────────────"
ENTRYPOINT_ARBITER_TIMEOUT_SECONDS = 2.0
PUBLIC_RESUME_JSON_CONTRACT = {
    "schema_version": "1.0",
    "stable_fields": [
        "schema_version",
        "public_json_contract",
        "generated_at",
        "mode",
        "repo",
        "request",
        "agent_id",
        "adapter_id",
        "agent_identity",
        "startup_banner_text",
        "startup_banner_render_payload",
        "startup_banner_policy",
        "runtime_text_policy",
        "startup_guard",
        "continuity_match",
        "structural_context",
        "execution_contract",
        "runner_contract",
        "guard_triggers",
        "task_state",
        "capsule",
        "continuity_quality",
        "lifecycle_status",
        "lifecycle_gaps",
        "loaded_context",
        "warnings",
        "contract_ref",
    ],
    "diagnostic_fields": [
        "budget",
        "sources",
        "previous_contract_result",
        "written_files",
        "carryover_gaps",
        "structural_entry_points",
    ],
    "compatibility": "New fields may be added; stable fields keep their meaning within schema_version 1.x.",
}


def append_aictx_text_separator(text: str) -> str:
    cleaned = str(text or "").rstrip()
    if not cleaned:
        return ""
    if cleaned.endswith(AICTX_TEXT_SEPARATOR):
        return f"{cleaned}\n\n"
    return f"{cleaned}\n\n{AICTX_TEXT_SEPARATOR}\n\n"


def _read_optional_json(repo_root: Path, relative_path: Path, expected_type: type, warnings: list[str]) -> Any:
    path = repo_root / relative_path
    if not path.exists():
        return {} if expected_type is dict else []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        warnings.append(f"malformed:{relative_path.as_posix()}")
        return {} if expected_type is dict else []
    if not isinstance(payload, expected_type):
        warnings.append(f"invalid_type:{relative_path.as_posix()}")
        return {} if expected_type is dict else []
    return payload


def _read_optional_jsonl(repo_root: Path, relative_path: Path, warnings: list[str]) -> list[dict[str, Any]]:
    path = repo_root / relative_path
    if not path.exists():
        return []
    rows = read_jsonl(path)
    invalid_lines = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        warnings.append(f"unreadable:{relative_path.as_posix()}")
        return rows
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            invalid_lines += 1
            continue
        if not isinstance(payload, dict):
            invalid_lines += 1
    if invalid_lines:
        warnings.append(f"invalid_jsonl_lines:{relative_path.as_posix()}:{invalid_lines}")
    return rows


def _session_from_payload(session_identity: dict[str, Any] | None, repo_root: Path, warnings: list[str]) -> dict[str, Any]:
    if isinstance(session_identity, dict):
        session = session_identity.get("session")
        if isinstance(session, dict):
            extra_warnings = session_identity.get("warnings")
            if isinstance(extra_warnings, list):
                warnings.extend(str(item) for item in extra_warnings if str(item).strip())
            return dict(session)
    return _read_optional_json(repo_root, REPO_CONTINUITY_SESSION_PATH, dict, warnings)


def _session_summary_parts(session: dict[str, Any], repo_root: Path) -> tuple[str, int]:
    runtime = str(session.get("runtime") or "agent").strip() or "agent"
    repo_id = str(session.get("repo_id") or repo_root.name).strip() or repo_root.name
    agent_label = str(session.get("agent_label") or f"{runtime}@{repo_id}").strip() or f"{runtime}@{repo_id}"
    try:
        session_count = int(session.get("session_count") or 0)
    except (TypeError, ValueError):
        session_count = 0
    return agent_label, max(session_count, 0)


def _canonical_banner_header(agent_label: str, session_count: int) -> str:
    return f"{agent_label} · session #{session_count} · awake"


def _banner_header(agent_label: str, session_count: int) -> str:
    return _canonical_banner_header(agent_label, session_count)


def _compact_banner_text(text: str, *, max_len: int = 88) -> str:
    compact = " ".join(str(text or "").strip().split()).rstrip(". ")
    for prefix in (
        "Phase 1 complete:",
        "Phase 1 completed:",
        "Phase 2 complete:",
        "Phase 2 completed:",
        "Phase 3 complete:",
        "Phase 3 completed:",
        "Phase 4 complete:",
        "Phase 4 completed:",
        "Final phase executed:",
    ):
        if compact.startswith(prefix):
            compact = compact[len(prefix):].strip().rstrip(". ")
            break
    if len(compact) <= max_len:
        return compact
    shortened = compact[: max_len - 1].rsplit(" ", 1)[0].strip()
    return (shortened or compact[: max_len - 1].strip()) + "…"


def _compact_topic(row: dict[str, Any]) -> str:
    for key in ("reason", "summary", "task_type"):
        value = _compact_banner_text(str(row.get(key) or ""), max_len=120)
        if value:
            return value
    return "previous work"


def _compact_progress(row: dict[str, Any]) -> str:
    items = [_compact_banner_text(item, max_len=220) for item in _clean_string_list(row.get("completed"), limit=3)]
    items = [item for item in items if item]
    if items:
        return ", ".join(items)
    return _compact_banner_text(str(row.get("summary") or ""), max_len=240) or "previous work"


def _compact_blocker(row: dict[str, Any]) -> str:
    items = [_compact_banner_text(item, max_len=88) for item in _clean_string_list(row.get("blocked"), limit=2)]
    items = [item for item in items if item]
    if items:
        return ", ".join(items)
    return _compact_banner_text(str(row.get("summary") or ""), max_len=120) or "previous work"


def _next_focus(row: dict[str, Any]) -> str:
    for key in ("next_steps", "open_items", "blocked"):
        items = _clean_string_list(row.get(key), limit=1)
        if items:
            return items[0]
    return ""


def _entry_point_focus(row: dict[str, Any]) -> str:
    points = _clean_string_list(row.get("recommended_starting_points"), limit=1)
    return points[0] if points else ""


def _entry_point_is_redundant(row: dict[str, Any], entry_point: str) -> bool:
    if not entry_point:
        return False
    points = _clean_string_list(row.get("recommended_starting_points"), limit=2)
    if len(points) != 1:
        return False
    topic = _compact_topic(row)
    progress = _compact_progress(row)
    needle = entry_point.casefold()
    return needle in topic.casefold() or needle in progress.casefold()


def _resume_discarded_hypotheses(active: dict[str, Any], recent: dict[str, Any], *, full: bool = False, brief: bool = False) -> list[dict[str, Any]]:
    limit = 1 if brief else (5 if full else 3)
    items: list[dict[str, Any]] = []
    for state in (active, recent):
        source = state.get("discarded_hypotheses") if isinstance(state.get("discarded_hypotheses"), list) else []
        for item in source:
            if not isinstance(item, dict):
                continue
            payload = {
                "hypothesis": str(item.get("hypothesis") or "").strip()[:240],
                "reason": str(item.get("reason") or "").strip()[:240],
                "evidence": str(item.get("evidence") or "").strip()[:160],
                "confidence": str(item.get("confidence") or "unknown").strip(),
                "related_paths": _clean_string_list(item.get("related_paths"), limit=3),
            }
            if full and str(item.get("created_at") or "").strip():
                payload["created_at"] = str(item.get("created_at") or "").strip()
            payload = {key: value for key, value in payload.items() if value not in ("", [], None)}
            if payload and payload not in items:
                items.append(payload)
            if len(items) >= limit:
                return items
    return items


def _resume_strategy_hint(strategy: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    if not isinstance(strategy, dict) or not strategy:
        return {}
    if not any(str(strategy.get(key) or "").strip() for key in ("why_it_worked", "reuse_when", "avoid_when", "evidence_quality")):
        return {}
    payload: dict[str, Any] = {
        "task_id": str(strategy.get("task_id") or ""),
        "why_it_worked": str(strategy.get("why_it_worked") or "")[:280],
        "reuse_when": str(strategy.get("reuse_when") or "")[:240],
        "avoid_when": str(strategy.get("avoid_when") or "")[:240],
        "evidence_quality": str(strategy.get("evidence_quality") or "unknown"),
        "reuse_confidence": str(strategy.get("reuse_confidence") or strategy_reuse_confidence(strategy)),
        "selection_reason": str(strategy.get("selection_reason") or "")[:240],
    }
    if full and isinstance(strategy.get("discarded_hypotheses"), list):
        payload["discarded_hypotheses"] = [item for item in strategy.get("discarded_hypotheses", []) if isinstance(item, dict)][:3]
    return {key: value for key, value in payload.items() if value not in ("", [], None)}


def _active_work_state_payload(context: dict[str, Any]) -> dict[str, str]:
    state = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    if not state:
        return {}
    goal = _compact_banner_text(str(state.get("goal") or state.get("task_id") or ""), max_len=96)
    next_action = _compact_banner_text(str(state.get("next_action") or ""), max_len=96)
    if not goal:
        return {}
    return {"goal": goal, "next_action": next_action}


def _active_work_state_line(context: dict[str, Any]) -> str:
    payload = _active_work_state_payload(context)
    if not payload:
        return ""
    line = f"Active task: {payload['goal']}."
    if payload.get("next_action"):
        line += f" Next: {payload['next_action']}."
    return line


def render_continuity_summary(context: dict[str, Any], repo_root: Path) -> str:
    session = context.get("session") if isinstance(context.get("session"), dict) else {}
    loaded = context.get("loaded") if isinstance(context.get("loaded"), dict) else {}
    agent_label, session_count = _session_summary_parts(session, repo_root)
    lines = [
        _banner_header(agent_label, session_count),
        "",
        "Loaded:",
        f"- handoff: {'yes' if loaded.get('handoff') else 'no'}",
        f"- decisions: {'yes' if loaded.get('decisions') else 'no'}",
        f"- failures: {'yes' if loaded.get('failures') else 'no'}",
        f"- preferences: {'yes' if loaded.get('preferences') else 'no'}",
        f"- semantic_repo: {'yes' if loaded.get('semantic_repo') else 'no'}",
        f"- procedural_reuse: {'yes' if loaded.get('procedural_reuse') else 'no'}",
    ]
    if "work_state" in loaded:
        lines.append(f"- work_state: {'yes' if loaded.get('work_state') else 'no'}")
    return "\n".join(lines)


def build_startup_banner_render_payload(context: dict[str, Any], repo_root: Path) -> dict[str, Any]:
    session = context.get("session") if isinstance(context.get("session"), dict) else {}
    agent_label, session_count = _session_summary_parts(session, repo_root)
    header = _banner_header(agent_label, session_count)
    latest = context.get("handoff") if isinstance(context.get("handoff"), dict) and context.get("handoff") else latest_handoff_record(repo_root)
    active = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    recent = context.get("recent_work_state") if isinstance(context.get("recent_work_state"), dict) else {}
    request_profile = (
        context.get("request_profile")
        if isinstance(context.get("request_profile"), dict)
        else _resume_task_profile(str(context.get("request_text") or ""))
    )
    lines: list[dict[str, Any]] = []
    if not latest:
        lines.append({
            "kind": "no_previous_handoff",
            "canonical_text": "No previous handoff to resume.",
            "message": "No previous handoff to resume.",
        })
    else:
        topic = _compact_topic(latest)
        status = str(latest.get("status") or "").strip().lower()
        handoff_entry = _resume_entry(
            _clean_string_list(latest.get("recommended_starting_points"), limit=1)[0]
            if _clean_string_list(latest.get("recommended_starting_points"), limit=1)
            else "",
            "previous handoff starting point",
        )
        handoff_relevance, _ = _resume_handoff_relevance(
            handoff_entry,
            handoff=latest,
            profile=request_profile,
            repo_map_paths=set(),
            strategy_paths=_resume_collect_strategy_paths(context.get("procedural_reuse") if isinstance(context.get("procedural_reuse"), dict) else {}),
            active_paths=_resume_collect_work_state_paths(active),
            recent_paths=_resume_collect_work_state_paths(recent),
        )
        show_handoff_operational_focus = True
        if active:
            lines.append({
                "kind": "resuming",
                "canonical_text": f"Resuming: {topic}.",
                "topic": topic,
            })
        elif (
            bool(context.get("request_sensitive_banner"))
            and str(context.get("request_text") or "").strip()
            and status in {"resolved", "completed", "success"}
            and handoff_relevance in {"unrelated", "low_relevance"}
        ):
            show_handoff_operational_focus = False
            lines.append({
                "kind": "background_continuity",
                "canonical_text": f"Background continuity: {topic}.",
                "topic": topic,
                "request_relevance": handoff_relevance,
            })
        else:
            lines.append({
                "kind": "resuming",
                "canonical_text": f"Resuming: {topic}.",
                "topic": topic,
            })
        if status in {"failed", "unresolved", "blocked"}:
            blocker = _compact_blocker(latest)
            lines.append({
                "kind": "blocked",
                "canonical_text": f"Blocked: {blocker}.",
                "status": status or "blocked",
                "blocker": blocker,
            })
        else:
            progress = _compact_progress(latest)
            lines.append({
                "kind": "last_progress",
                "canonical_text": f"Last progress: {progress}.",
                "progress": progress,
            })
        if show_handoff_operational_focus:
            next_focus = _next_focus(latest)
            if next_focus:
                lines.append({
                    "kind": "next",
                    "canonical_text": f"Next: {next_focus}",
                    "items": [next_focus],
                })
            else:
                entry_point = _entry_point_focus(latest)
                if entry_point and not _entry_point_is_redundant(latest, entry_point):
                    lines.append({
                        "kind": "entry_point",
                        "canonical_text": f"Entry point: {entry_point}",
                        "paths": [entry_point],
                    })
    work_payload = _active_work_state_payload(context)
    if work_payload:
        work_line = f"Active task: {work_payload['goal']}."
        if work_payload.get("next_action"):
            work_line += f" Next: {work_payload['next_action']}."
        lines.append({
            "kind": "active_task",
            "canonical_text": work_line,
            "goal": work_payload["goal"],
            "next_action": work_payload.get("next_action", ""),
        })
    rendered_lines = lines[:4]
    return {
        "header": {
            "agent_label": agent_label,
            "session_count": session_count,
            "canonical_text": header,
        },
        "lines": rendered_lines,
        "canonical_text": append_aictx_text_separator(
            header + "\n\n" + "\n".join(str(item.get("canonical_text") or "") for item in rendered_lines)
        ),
    }


def render_startup_banner(context: dict[str, Any], repo_root: Path) -> str:
    payload = build_startup_banner_render_payload(context, repo_root)
    return append_aictx_text_separator(str(payload.get("canonical_text") or ""))


def _summary_next_points(summary: dict[str, Any], *, limit: int = 2) -> list[str]:
    handoff = summary.get("handoff_payload") if isinstance(summary.get("handoff_payload"), dict) else {}
    points = handoff.get("recommended_starting_points")
    if not isinstance(points, list):
        points = handoff.get("next_steps", [])
    return _clean_string_list(points, limit=limit)


def render_last_execution_summary_markdown(summary: dict[str, Any]) -> str:
    reused = "yes" if summary.get("strategy_reused") else "no"
    reason = str(summary.get("selection_reason") or "").strip() or "none"
    strategy_points = summary.get("strategy_entry_points") if isinstance(summary.get("strategy_entry_points"), list) else []
    avoided = summary.get("avoided") if isinstance(summary.get("avoided"), list) else []
    continuity_value = summary.get("continuity_value") if isinstance(summary.get("continuity_value"), dict) else {}
    repo_map = summary.get("repo_map_status") if isinstance(summary.get("repo_map_status"), dict) else {}
    lines = [
        "# AICTX Execution Summary",
        "",
        "## Continuity",
        f"- Prepared task type: {str(summary.get('prepared_task_type') or 'unknown')}",
        f"- Final task type: {str(summary.get('final_task_type') or 'unknown')}",
        f"- Effective task type: {str(summary.get('effective_task_type') or 'unknown')}",
        f"- Prepared area: {str(summary.get('prepared_area_id') or 'unknown')}",
        f"- Final area: {str(summary.get('final_area_id') or 'unknown')}",
        f"- Effective area: {str(summary.get('effective_area_id') or 'unknown')}",
        f"- Reused strategy: {reused}",
        f"- Strategy reason: {reason}",
        f"- Strategy entry points: {', '.join(str(item) for item in strategy_points[:4]) if strategy_points else 'none'}",
        f"- Reuse confidence: {str(summary.get('reuse_confidence') or 'low')}",
        f"- Handoff stored: {'yes' if summary.get('handoff_stored') else 'no'}",
        f"- Decision stored: {'yes' if summary.get('decision_stored') else 'no'}",
        f"- Failure pattern recorded: {'yes' if summary.get('failure_recorded') else 'no'}",
    ]
    if avoided:
        lines.append(f"- Avoided issues: {', '.join(str(item) for item in avoided[:4])}")
    if continuity_value:
        loaded_sources = continuity_value.get("loaded_sources") if isinstance(continuity_value.get("loaded_sources"), list) else []
        if loaded_sources:
            lines.append(f"- AICTX value sources: {', '.join(str(item) for item in loaded_sources[:6])}")
    if repo_map:
        lines.append(
            f"- RepoMap: enabled={'yes' if repo_map.get('enabled') else 'no'}, used={'yes' if repo_map.get('used') else 'no'}, status={str(repo_map.get('refresh_status') or 'unknown')}"
        )
    work_state_updated = summary.get("work_state_updated") if isinstance(summary.get("work_state_updated"), dict) else {}
    if work_state_updated.get("updated"):
        task_id = str(work_state_updated.get("task_id") or "").strip() or "unknown"
        fields = work_state_updated.get("fields") if isinstance(work_state_updated.get("fields"), list) else []
        field_text = ", ".join(str(item) for item in fields[:5]) if fields else "none"
        lines.append(f"- Work state updated: {task_id} ({field_text})")
    next_guidance = summary.get("next_guidance") if isinstance(summary.get("next_guidance"), dict) else {}
    if next_guidance:
        lines.extend(["", "## AICTX next", ""])
        rendered = render_next_text(next_guidance)
        lines.extend(rendered.splitlines()[1:] if rendered.startswith("AICTX next") else rendered.splitlines())
    observed_lines: list[str] = []
    files_observed = int(summary.get('files_opened', 0) or 0)
    if files_observed:
        observed_lines.append(f"- Files observed: {files_observed}")
    tests = summary.get("tests_observed") if isinstance(summary.get("tests_observed"), list) else []
    if tests:
        observed_lines.append("- Tests observed:")
        observed_lines.extend([f"  - {item}" for item in _clean_string_list(tests, limit=8)])
    if observed_lines:
        lines.extend(["", "## Observed execution"])
        lines.extend(observed_lines)
    lines.extend(["", "## Next session", "", "Recommended starting points:"])
    points = _summary_next_points(summary, limit=5)
    if points:
        lines.extend([f"- {item}" for item in points])
    else:
        lines.append("- none")
    raw_lines = [
        f"- Learning stored: {'yes' if summary.get('learning_persisted') else 'no'}",
        f"- Strategy stored: {'yes' if summary.get('strategy_persisted') else 'no'}",
    ]
    commands_count = len(summary.get('commands_observed', [])) if isinstance(summary.get('commands_observed'), list) else 0
    reopened_count = int(summary.get('reopened_files', 0) or 0)
    if commands_count:
        raw_lines.append(f"- Commands observed: {commands_count}")
    if reopened_count:
        raw_lines.append(f"- Reopened files: {reopened_count}")
    lines.extend(["", "## Raw details", ""] + raw_lines)
    return "\n".join(lines) + "\n"


def write_last_execution_summary(repo_root: Path, summary: dict[str, Any]) -> dict[str, Any]:
    path = repo_root / LAST_EXECUTION_SUMMARY_PATH
    write_text = render_last_execution_summary_markdown(summary)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(write_text, encoding="utf-8")
    return {"path": path.as_posix(), "bytes": len(write_text.encode("utf-8"))}


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    payload = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows if isinstance(row, dict))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((payload + "\n") if payload else "", encoding="utf-8")


def _normalize_handoff_history_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "execution_id": str(row.get("execution_id") or "").strip(),
        "timestamp": str(row.get("timestamp") or "").strip(),
        "summary": str(row.get("summary") or "").strip(),
        "status": str(row.get("status") or "").strip(),
        "reason": str(row.get("reason") or "").strip(),
        "task_type": str(row.get("task_type") or "").strip(),
        "completed": _clean_string_list(row.get("completed"), limit=5),
        "next_steps": _clean_string_list(row.get("next_steps"), limit=5),
        "blocked": _clean_string_list(row.get("blocked"), limit=5),
        "risks": _clean_string_list(row.get("risks"), limit=5),
        "recommended_starting_points": _clean_string_list(row.get("recommended_starting_points"), limit=5),
        "files_observed": int(row.get("files_observed", 0) or 0),
        "tests_observed": _clean_string_list(row.get("tests_observed"), limit=8),
        "agent_id": str(row.get("agent_id") or "").strip(),
        "adapter_id": str(row.get("adapter_id") or "").strip(),
        "session_id": str(row.get("session_id") or "").strip(),
        "evidence_quality": str(row.get("evidence_quality") or "").strip(),
    }


def load_handoff_history(repo_root: Path, limit: int = 10) -> list[dict[str, Any]]:
    rows = read_jsonl(repo_root / HANDOFFS_HISTORY_PATH)
    normalized = [_normalize_handoff_history_row(row) for row in rows if isinstance(row, dict)]
    cap = max(0, int(limit or 0))
    return normalized[-cap:] if cap else normalized


def append_handoff_history(repo_root: Path, handoff_record: dict[str, Any], limit: int = 10) -> dict[str, Any]:
    path = repo_root / HANDOFFS_HISTORY_PATH
    append_portable_jsonl(repo_root, path, _normalize_handoff_history_row(handoff_record))
    return {"path": path.as_posix(), "count": len(load_handoff_history(repo_root, limit=limit))}


def latest_handoff_record(repo_root: Path) -> dict[str, Any]:
    rows = load_handoff_history(repo_root, limit=1)
    if rows:
        return rows[-1]
    fallback = read_json(repo_root / HANDOFF_PATH, {})
    if not isinstance(fallback, dict) or not fallback:
        return {}
    return {
        "execution_id": str(fallback.get("source_execution_id") or "").strip(),
        "timestamp": str(fallback.get("updated_at") or "").strip(),
        "summary": str(fallback.get("summary") or "").strip(),
        "status": "resolved",
        "reason": "",
        "task_type": "",
        "completed": _clean_string_list(fallback.get("completed"), limit=5),
        "next_steps": _clean_string_list(fallback.get("next_steps"), limit=5),
        "blocked": _clean_string_list(fallback.get("blocked") or fallback.get("open_items"), limit=5),
        "recommended_starting_points": _clean_string_list(fallback.get("recommended_starting_points"), limit=5),
        "files_observed": 0,
        "tests_observed": [],
    }


def _current_handoff(repo_root: Path, warnings: list[str] | None = None) -> dict[str, Any]:
    handoff = (
        _read_optional_json(repo_root, HANDOFF_PATH, dict, warnings)
        if warnings is not None
        else read_json(repo_root / HANDOFF_PATH, {})
    )
    if isinstance(handoff, dict) and handoff:
        return handoff
    latest = latest_handoff_record(repo_root)
    if not latest:
        return {}
    return {
        "summary": str(latest.get("summary") or ""),
        "status": str(latest.get("status") or ""),
        "reason": str(latest.get("reason") or ""),
        "task_type": str(latest.get("task_type") or ""),
        "completed": _clean_string_list(latest.get("completed"), limit=8),
        "next_steps": _clean_string_list(latest.get("next_steps"), limit=8),
        "blocked": _clean_string_list(latest.get("blocked"), limit=8),
        "open_items": _clean_string_list(latest.get("blocked"), limit=8),
        "risks": _clean_string_list(latest.get("risks"), limit=8),
        "recommended_starting_points": _clean_string_list(latest.get("recommended_starting_points"), limit=8),
        "updated_at": str(latest.get("timestamp") or ""),
        "source_execution_id": str(latest.get("execution_id") or ""),
    }


def _clean_string_list(values: Any, *, limit: int = 8) -> list[str]:
    if not isinstance(values, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = str(value or "").strip()
        if not item or item in seen:
            continue
        cleaned.append(item)
        seen.add(item)
        if len(cleaned) >= limit:
            break
    return cleaned


def _decision_signature(decision: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(decision.get("decision") or "").strip(),
        str(decision.get("rationale") or "").strip(),
        tuple(_clean_string_list(decision.get("alternatives"), limit=8)),
        tuple(_clean_string_list(decision.get("constraints"), limit=8)),
        tuple(_clean_string_list(decision.get("risks"), limit=8)),
        tuple(_clean_string_list(decision.get("related_paths"), limit=8)),
        str(decision.get("subsystem") or "").strip(),
    )


def _dedupe_exact_rows(rows: list[dict[str, Any]], *, signature_fn: Any) -> tuple[list[dict[str, Any]], int]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    removed = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        signature = signature_fn(row)
        if signature in seen:
            removed += 1
            continue
        seen.add(signature)
        deduped.append(row)
    return deduped, removed


def _failure_signature_value(row: dict[str, Any]) -> str:
    return str(row.get("failure_signature") or row.get("signature") or "").strip()


def _merge_failure_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = [dict(row) for row in rows if isinstance(row, dict)]
    ordered.sort(key=lambda row: str(row.get("timestamp") or ""))
    base = ordered[0] if ordered else {}
    merged = dict(base)
    merged["symptoms"] = _merge_unique(*(row.get("symptoms") for row in ordered), limit=8)  # type: ignore[arg-type]
    merged["failed_attempts"] = _merge_unique(*(row.get("failed_attempts") for row in ordered), limit=8)  # type: ignore[arg-type]
    merged["ineffective_commands"] = _merge_unique(*(row.get("ineffective_commands") for row in ordered), limit=8)  # type: ignore[arg-type]
    merged["related_paths"] = _merge_unique(*(row.get("related_paths") for row in ordered), limit=12)  # type: ignore[arg-type]
    merged["files_involved"] = _merge_unique(*(row.get("files_involved") for row in ordered), limit=12)  # type: ignore[arg-type]
    merged["occurrences"] = sum(int(row.get("occurrences", 1) or 1) for row in ordered)
    latest = max(ordered, key=lambda row: str(row.get("timestamp") or ""))
    merged["timestamp"] = str(latest.get("timestamp") or merged.get("timestamp") or "")
    merged["last_execution_id"] = str(latest.get("last_execution_id") or merged.get("last_execution_id") or "")
    if any(str(row.get("status") or "") == "resolved" for row in ordered):
        resolved = max(
            (row for row in ordered if str(row.get("status") or "") == "resolved"),
            key=lambda row: str(row.get("timestamp") or ""),
        )
        merged["status"] = "resolved"
        merged["resolved_by_execution_id"] = str(resolved.get("resolved_by_execution_id") or resolved.get("resolved_by") or "")
        merged["resolved_by"] = str(resolved.get("resolved_by") or resolved.get("resolved_by_execution_id") or "")
    return merged


def _merge_unique(*value_groups: Any, limit: int = 12) -> list[str]:
    combined: list[str] = []
    for group in value_groups:
        combined.extend(_clean_string_list(group, limit=limit))
    return _clean_string_list(combined, limit=limit)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _age_days(value: Any, *, now: datetime) -> int | None:
    timestamp = _parse_iso(value)
    if not timestamp:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return max(0, int((now - timestamp).total_seconds() // 86400))


def _path_exists(repo_root: Path, relative_path: str) -> bool:
    path = str(relative_path or "").strip()
    if not path:
        return False
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate.exists()
    return (repo_root / candidate).exists()


def _missing_paths(repo_root: Path, paths: Any) -> list[str]:
    return [path for path in _clean_string_list(paths, limit=16) if not _path_exists(repo_root, path)]


def _decision_ref(decision: dict[str, Any], index: int) -> str:
    execution_id = str(decision.get("execution_id") or "").strip()
    decision_text = str(decision.get("decision") or "").strip()
    return f"{execution_id}:{decision_text}" if execution_id or decision_text else f"index:{index}"


def _stale_decision_refs(staleness: dict[str, Any]) -> set[str]:
    rows = staleness.get("decisions") if isinstance(staleness.get("decisions"), list) else []
    return {str(row.get("ref") or "") for row in rows if isinstance(row, dict) and bool(row.get("stale"))}


def _stale_strategy_ids(staleness: dict[str, Any]) -> list[str]:
    rows = staleness.get("strategies") if isinstance(staleness.get("strategies"), list) else []
    return [str(row.get("task_id") or "") for row in rows if isinstance(row, dict) and bool(row.get("stale")) and str(row.get("task_id") or "").strip()]


def _stale_subsystem_names(staleness: dict[str, Any]) -> set[str]:
    semantic = staleness.get("semantic_repo") if isinstance(staleness.get("semantic_repo"), dict) else {}
    rows = semantic.get("subsystems") if isinstance(semantic.get("subsystems"), list) else []
    return {str(row.get("name") or "") for row in rows if isinstance(row, dict) and bool(row.get("stale"))}


def _handoff_is_stale(staleness: dict[str, Any]) -> bool:
    handoff = staleness.get("handoff") if isinstance(staleness.get("handoff"), dict) else {}
    return bool(handoff.get("stale"))


def _observed_files(prepared: dict[str, Any]) -> list[str]:
    log = prepared.get("last_execution_log") if isinstance(prepared.get("last_execution_log"), dict) else {}
    observation = prepared.get("execution_observation") if isinstance(prepared.get("execution_observation"), dict) else {}
    candidates: list[str] = []
    for source in (log, observation):
        for key in ("files_edited", "files_opened"):
            value = source.get(key)
            if isinstance(value, list):
                candidates.extend(str(item) for item in value)
    return _clean_string_list(candidates, limit=8)


def resolve_evidence_quality(execution_log: dict[str, Any]) -> str:
    log = execution_log if isinstance(execution_log, dict) else {}
    observed = 0
    files_edited = _clean_string_list(log.get("files_edited"), limit=1)
    for key in ("files_opened", "files_edited", "commands_executed", "tests_executed", "notable_errors"):
        if _clean_string_list(log.get(key), limit=1):
            observed += 1
    if files_edited and not (_clean_string_list(log.get("commands_executed"), limit=1) or _clean_string_list(log.get("tests_executed"), limit=1)):
        return "low"
    if observed >= 3:
        return "high"
    if observed >= 1:
        return "medium"
    return "low"


def _compact_sentence(text: Any, limit: int = 200) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    for sep in [". ", "; ", ", "]:
        candidate = cleaned[:limit].rsplit(sep, 1)[0].strip()
        if len(candidate) >= 40:
            return candidate.rstrip(".;,") + "."
    return cleaned[:limit].rstrip()


def _has_nonempty_list(payload: dict[str, Any], key: str) -> bool:
    value = payload.get(key)
    return isinstance(value, list) and any(str(item or "").strip() for item in value)


def is_nontrivial_handoff_candidate(
    prepared: dict[str, Any],
    result: dict[str, Any],
    *,
    strategy_stored: bool = False,
    failure_recorded: bool = False,
    learning_stored: bool = False,
) -> bool:
    log = prepared.get("last_execution_log") if isinstance(prepared.get("last_execution_log"), dict) else {}
    observation = prepared.get("execution_observation") if isinstance(prepared.get("execution_observation"), dict) else {}
    for payload in (log, observation):
        if any(_has_nonempty_list(payload, key) for key in ("files_edited", "commands_executed", "tests_executed", "notable_errors")):
            return True
    if strategy_stored or failure_recorded or learning_stored:
        return True
    summary = str(result.get("result_summary") or "").strip()
    return bool(summary)


def persist_handoff_memory(
    repo_root: Path,
    prepared: dict[str, Any],
    result: dict[str, Any],
    *,
    timestamp: str,
    strategy_stored: bool = False,
    failure_recorded: bool = False,
    learning_stored: bool = False,
) -> dict[str, Any] | None:
    if not is_nontrivial_handoff_candidate(
        prepared,
        result,
        strategy_stored=strategy_stored,
        failure_recorded=failure_recorded,
        learning_stored=learning_stored,
    ):
        return None
    handoff_payload = result.get("handoff") if isinstance(result.get("handoff"), dict) else {}
    summary = _compact_sentence(handoff_payload.get("summary") or result.get("result_summary") or "", limit=200)
    if not summary:
        return None
    session = prepared.get("continuity_context", {}).get("session", {}) if isinstance(prepared.get("continuity_context"), dict) else {}
    try:
        source_session = int(session.get("session_count") or 0) if isinstance(session, dict) else 0
    except (TypeError, ValueError):
        source_session = 0
    source_execution_id = str(prepared.get("envelope", {}).get("execution_id") or "") if isinstance(prepared.get("envelope"), dict) else ""
    envelope = prepared.get("envelope", {}) if isinstance(prepared.get("envelope"), dict) else {}
    agent_id = str(envelope.get("agent_id") or prepared.get("agent_id") or "")
    adapter_id = str(envelope.get("adapter_id") or prepared.get("adapter_id") or agent_id or "")
    session_id = str((prepared.get("resume_contract") if isinstance(prepared.get("resume_contract"), dict) else {}).get("session_id") or source_execution_id)
    execution_log = prepared.get("last_execution_log") if isinstance(prepared.get("last_execution_log"), dict) else {}
    evidence_quality = resolve_evidence_quality(execution_log)
    tests_observed = _clean_string_list(
        list(prepared.get("last_execution_log", {}).get("tests_executed", []))
        if isinstance(prepared.get("last_execution_log"), dict) and isinstance(prepared.get("last_execution_log", {}).get("tests_executed"), list)
        else [],
        limit=8,
    )
    status = "resolved" if bool(result.get("success")) else ("failed" if failure_recorded else "unresolved")
    task_type = str(prepared.get("effective_task_type") or prepared.get("resolved_task_type") or "")
    reason = str(prepared.get("envelope", {}).get("user_request") or "") if isinstance(prepared.get("envelope"), dict) else ""
    files_observed = len(_observed_files(prepared))
    completed = [_compact_sentence(item, 80) for item in _clean_string_list(handoff_payload.get("completed"), limit=8)] or [summary]
    next_steps = [_compact_sentence(item, 80) for item in _clean_string_list(handoff_payload.get("next_steps"), limit=8)]
    blocked = [_compact_sentence(item, 80) for item in _clean_string_list(handoff_payload.get("blocked") or handoff_payload.get("open_items"), limit=8)]
    risks = [_compact_sentence(item, 80) for item in _clean_string_list(handoff_payload.get("risks"), limit=8)]
    recommended = _clean_string_list(handoff_payload.get("recommended_starting_points"), limit=8) or _observed_files(prepared)
    handoff = {
        "summary": summary,
        "completed": completed,
        "next_steps": next_steps,
        "blocked": blocked,
        "open_items": blocked,
        "risks": risks,
        "recommended_starting_points": recommended,
        "updated_at": timestamp,
        "source_session": source_session,
        "source_execution_id": source_execution_id,
        "agent_id": agent_id,
        "adapter_id": adapter_id,
        "session_id": session_id,
        "evidence_quality": evidence_quality,
    }
    details = str(handoff_payload.get("details") or "").strip()
    if details:
        handoff["details"] = details
    write_json(repo_root / HANDOFF_PATH, handoff)
    history = append_handoff_history(
        repo_root,
        {
            "execution_id": source_execution_id,
            "timestamp": timestamp,
            "summary": summary,
            "completed": completed,
            "next_steps": next_steps,
            "blocked": blocked,
            "risks": risks,
            "status": status,
            "reason": reason,
            "task_type": task_type,
            "recommended_starting_points": handoff.get("recommended_starting_points", []),
            "files_observed": files_observed,
            "tests_observed": tests_observed,
            "agent_id": agent_id,
            "adapter_id": adapter_id,
            "session_id": session_id,
            "evidence_quality": evidence_quality,
        },
        limit=10,
    )
    return {"path": (repo_root / HANDOFF_PATH).as_posix(), "handoff": handoff, "history": history}


def _significant_decision(decision: dict[str, Any]) -> bool:
    if not str(decision.get("decision") or "").strip():
        return False
    if str(decision.get("rationale") or "").strip():
        return True
    return any(_clean_string_list(decision.get(key), limit=1) for key in ("alternatives", "constraints", "risks", "related_paths"))


def _session_count_from_prepared(prepared: dict[str, Any]) -> int:
    session = prepared.get("continuity_context", {}).get("session", {}) if isinstance(prepared.get("continuity_context"), dict) else {}
    try:
        return int(session.get("session_count") or 0) if isinstance(session, dict) else 0
    except (TypeError, ValueError):
        return 0


def persist_decision_memory(
    repo_root: Path,
    prepared: dict[str, Any],
    result: dict[str, Any],
    *,
    timestamp: str,
) -> list[dict[str, Any]]:
    raw_decisions = result.get("decisions")
    if not isinstance(raw_decisions, list):
        return []
    session_count = _session_count_from_prepared(prepared)
    execution_id = str(prepared.get("envelope", {}).get("execution_id") or "") if isinstance(prepared.get("envelope"), dict) else ""
    persisted: list[dict[str, Any]] = []
    for raw in raw_decisions:
        if not isinstance(raw, dict):
            continue
        if not _significant_decision(raw):
            continue
        entry = {
            "decision": str(raw.get("decision") or "").strip(),
            "rationale": str(raw.get("rationale") or "").strip(),
            "alternatives": _clean_string_list(raw.get("alternatives"), limit=8),
            "constraints": _clean_string_list(raw.get("constraints"), limit=8),
            "risks": _clean_string_list(raw.get("risks"), limit=8),
            "related_paths": _clean_string_list(raw.get("related_paths"), limit=8),
            "subsystem": str(raw.get("subsystem") or "").strip(),
            "timestamp": timestamp,
            "session": session_count,
            "execution_id": execution_id,
        }
        append_portable_jsonl(repo_root, repo_root / DECISIONS_PATH, entry)
        persisted.append(entry)
    return persisted


def _normalize_subsystem_update(raw: dict[str, Any], observed_files: list[str], observed_tests: list[str]) -> dict[str, Any] | None:
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    key_paths = _merge_unique(raw.get("key_paths"), observed_files)
    relevant_tests = _merge_unique(raw.get("relevant_tests"), observed_tests)
    return {
        "name": name,
        "description": str(raw.get("description") or "").strip(),
        "key_paths": key_paths,
        "entry_points": _clean_string_list(raw.get("entry_points"), limit=8),
        "relevant_tests": relevant_tests,
        "fragile_areas": _clean_string_list(raw.get("fragile_areas"), limit=8),
    }


def _semantic_session(prepared: dict[str, Any]) -> int:
    session = prepared.get("continuity_context", {}).get("session", {}) if isinstance(prepared.get("continuity_context"), dict) else {}
    try:
        return int(session.get("session_count") or 0) if isinstance(session, dict) else 0
    except (TypeError, ValueError):
        return 0


def _semantic_shard_name(name: str) -> str:
    raw = str(name or "subsystem").strip().strip("/")
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw)
    slug = (cleaned or "subsystem").strip("-._") or "subsystem"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:84]}--{digest}"


def _normalize_semantic_subsystem(raw: dict[str, Any]) -> dict[str, Any] | None:
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    return {
        "name": name,
        "description": str(raw.get("description") or "").strip(),
        "key_paths": _clean_string_list(raw.get("key_paths"), limit=12),
        "entry_points": _clean_string_list(raw.get("entry_points"), limit=8),
        "relevant_tests": _clean_string_list(raw.get("relevant_tests"), limit=12),
        "fragile_areas": _clean_string_list(raw.get("fragile_areas"), limit=8),
    }


def _load_semantic_repo_payload(repo_root: Path, warnings: list[str] | None = None) -> dict[str, Any]:
    snapshot = (
        _read_optional_json(repo_root, SEMANTIC_REPO_PATH, dict, warnings)
        if warnings is not None
        else read_json(repo_root / SEMANTIC_REPO_PATH, {})
    )
    if not isinstance(snapshot, dict):
        snapshot = {}
    by_name: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for raw in snapshot.get("subsystems", []) if isinstance(snapshot.get("subsystems"), list) else []:
        if not isinstance(raw, dict):
            continue
        normalized = _normalize_semantic_subsystem(raw)
        if not normalized:
            continue
        by_name[normalized["name"]] = normalized
        order.append(normalized["name"])
    shards_dir = repo_root / SEMANTIC_REPO_SHARDS_DIR
    if shards_dir.exists():
        for path in sorted(shards_dir.glob("*.json")):
            raw = read_json(path, {})
            if not isinstance(raw, dict):
                continue
            normalized = _normalize_semantic_subsystem(raw)
            if not normalized:
                continue
            if normalized["name"] not in by_name:
                order.append(normalized["name"])
            by_name[normalized["name"]] = normalized
    if not by_name:
        return {}
    return {
        "repo_id": str(snapshot.get("repo_id") or repo_root.name),
        "subsystems": [by_name[name] for name in order if name in by_name],
        "updated_at": str(snapshot.get("updated_at") or ""),
        "source_session": snapshot.get("source_session"),
    }


def _write_semantic_repo_shards(repo_root: Path, payload: dict[str, Any]) -> None:
    for subsystem in payload.get("subsystems", []) if isinstance(payload.get("subsystems"), list) else []:
        if not isinstance(subsystem, dict):
            continue
        normalized = _normalize_semantic_subsystem(subsystem)
        if not normalized:
            continue
        write_portable_json(repo_root, repo_root / SEMANTIC_REPO_SHARDS_DIR / f"{_semantic_shard_name(normalized['name'])}.json", normalized)


def migrate_portable_continuity_snapshots(repo_root: Path) -> dict[str, Any]:
    migrated: list[str] = []
    handoff = read_json(repo_root / HANDOFF_PATH, {})
    if isinstance(handoff, dict) and handoff and not load_handoff_history(repo_root, limit=1):
        append_handoff_history(
            repo_root,
            {
                "execution_id": str(handoff.get("source_execution_id") or ""),
                "timestamp": str(handoff.get("updated_at") or ""),
                "summary": str(handoff.get("summary") or ""),
                "status": "resolved",
                "completed": _clean_string_list(handoff.get("completed"), limit=5),
                "next_steps": _clean_string_list(handoff.get("next_steps"), limit=5),
                "blocked": _clean_string_list(handoff.get("blocked") or handoff.get("open_items"), limit=5),
                "recommended_starting_points": _clean_string_list(handoff.get("recommended_starting_points"), limit=5),
            },
        )
        migrated.append(HANDOFFS_HISTORY_PATH.as_posix())
    semantic = _load_semantic_repo_payload(repo_root)
    if semantic.get("subsystems"):
        _write_semantic_repo_shards(repo_root, semantic)
        migrated.append(SEMANTIC_REPO_SHARDS_DIR.as_posix())
    return {"migrated": sorted(dict.fromkeys(migrated))}


def persist_semantic_repo_memory(
    repo_root: Path,
    prepared: dict[str, Any],
    result: dict[str, Any],
    *,
    timestamp: str,
) -> dict[str, Any] | None:
    raw_updates = result.get("semantic_repo")
    if not isinstance(raw_updates, list):
        return None
    observation = prepared.get("execution_observation") if isinstance(prepared.get("execution_observation"), dict) else {}
    observed_files = _clean_string_list(
        list(observation.get("files_edited", []) or []) + list(observation.get("files_opened", []) or []),
        limit=12,
    )
    observed_tests = _clean_string_list(observation.get("tests_executed", []), limit=12)
    updates = [item for item in (_normalize_subsystem_update(raw, observed_files, observed_tests) for raw in raw_updates if isinstance(raw, dict)) if item]
    if not updates:
        return None
    path = repo_root / SEMANTIC_REPO_PATH
    existing = _load_semantic_repo_payload(repo_root)
    existing_subsystems = existing.get("subsystems") if isinstance(existing.get("subsystems"), list) else []
    by_name: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for raw in existing_subsystems:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        by_name[name] = {
            "name": name,
            "description": str(raw.get("description") or "").strip(),
            "key_paths": _clean_string_list(raw.get("key_paths"), limit=12),
            "entry_points": _clean_string_list(raw.get("entry_points"), limit=8),
            "relevant_tests": _clean_string_list(raw.get("relevant_tests"), limit=12),
            "fragile_areas": _clean_string_list(raw.get("fragile_areas"), limit=8),
        }
        order.append(name)
    for update in updates:
        name = update["name"]
        current = by_name.get(name)
        if current:
            current["description"] = update["description"] or current.get("description", "")
            current["key_paths"] = _merge_unique(current.get("key_paths"), update.get("key_paths"), limit=12)
            current["entry_points"] = _merge_unique(current.get("entry_points"), update.get("entry_points"), limit=8)
            current["relevant_tests"] = _merge_unique(current.get("relevant_tests"), update.get("relevant_tests"), limit=12)
            current["fragile_areas"] = _merge_unique(current.get("fragile_areas"), update.get("fragile_areas"), limit=8)
        else:
            by_name[name] = update
            order.append(name)
    payload = {
        "repo_id": str(existing.get("repo_id") or repo_root.name),
        "subsystems": [by_name[name] for name in order if name in by_name],
        "updated_at": timestamp,
        "source_session": _semantic_session(prepared),
    }
    write_json(path, payload)
    _write_semantic_repo_shards(repo_root, payload)
    return {"path": path.as_posix(), "subsystems_updated": [item["name"] for item in updates], "semantic_repo": payload}


def _write_jsonl_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    repo_root = path.parents[2]
    write_portable_jsonl(repo_root, path, rows)


def maintain_continuity_hygiene(repo_root: Path) -> dict[str, Any]:
    report = {
        "handoff": {"canonical": True, "duplicates_removed": 0},
        "decisions": {"before": 0, "after": 0, "duplicates_removed": 0},
        "failure_patterns": {"before": 0, "after": 0, "merged_groups": 0, "duplicates_removed": 0},
        "semantic_repo": {"subsystems_touched": 0, "strings_deduped": 0},
    }

    decisions = read_jsonl(repo_root / DECISIONS_PATH)
    deduped_decisions, removed_decisions = _dedupe_exact_rows(decisions, signature_fn=_decision_signature)
    report["decisions"] = {
        "before": len(decisions),
        "after": len(deduped_decisions),
        "duplicates_removed": removed_decisions,
    }
    if removed_decisions:
        _write_jsonl_rows(repo_root / DECISIONS_PATH, deduped_decisions)

    failures = read_jsonl(repo_root / FAILURE_PATTERNS_PATH)
    grouped_failures: dict[str, list[dict[str, Any]]] = {}
    ordered_signatures: list[str] = []
    passthrough_failures: list[dict[str, Any]] = []
    for row in failures:
        signature = _failure_signature_value(row)
        if not signature:
            passthrough_failures.append(row)
            continue
        if signature not in grouped_failures:
            grouped_failures[signature] = []
            ordered_signatures.append(signature)
        grouped_failures[signature].append(row)
    merged_failures = list(passthrough_failures)
    merged_groups = 0
    duplicates_removed = 0
    for signature in ordered_signatures:
        group = grouped_failures[signature]
        if len(group) == 1:
            merged_failures.append(group[0])
            continue
        merged_failures.append(_merge_failure_group(group))
        merged_groups += 1
        duplicates_removed += len(group) - 1
    report["failure_patterns"] = {
        "before": len(failures),
        "after": len(merged_failures),
        "merged_groups": merged_groups,
        "duplicates_removed": duplicates_removed,
    }
    if merged_groups:
        _write_jsonl_rows(repo_root / FAILURE_PATTERNS_PATH, merged_failures)

    semantic_path = repo_root / SEMANTIC_REPO_PATH
    raw_semantic_payload = read_json(semantic_path, {})
    if isinstance(raw_semantic_payload, dict) and isinstance(raw_semantic_payload.get("subsystems"), list):
        semantic_payload = raw_semantic_payload
    else:
        semantic_payload = _load_semantic_repo_payload(repo_root)
    if isinstance(semantic_payload, dict) and isinstance(semantic_payload.get("subsystems"), list):
        touched = 0
        strings_deduped = 0
        normalized_subsystems: list[dict[str, Any]] = []
        for raw in semantic_payload.get("subsystems", []):
            if not isinstance(raw, dict):
                continue
            before_counts = {
                "key_paths": len(raw.get("key_paths", [])) if isinstance(raw.get("key_paths"), list) else 0,
                "entry_points": len(raw.get("entry_points", [])) if isinstance(raw.get("entry_points"), list) else 0,
                "relevant_tests": len(raw.get("relevant_tests", [])) if isinstance(raw.get("relevant_tests"), list) else 0,
                "fragile_areas": len(raw.get("fragile_areas", [])) if isinstance(raw.get("fragile_areas"), list) else 0,
            }
            normalized = {
                "name": str(raw.get("name") or "").strip(),
                "description": str(raw.get("description") or "").strip(),
                "key_paths": _clean_string_list(raw.get("key_paths"), limit=12),
                "entry_points": _clean_string_list(raw.get("entry_points"), limit=8),
                "relevant_tests": _clean_string_list(raw.get("relevant_tests"), limit=12),
                "fragile_areas": _clean_string_list(raw.get("fragile_areas"), limit=8),
            }
            after_counts = {
                "key_paths": len(normalized["key_paths"]),
                "entry_points": len(normalized["entry_points"]),
                "relevant_tests": len(normalized["relevant_tests"]),
                "fragile_areas": len(normalized["fragile_areas"]),
            }
            removed_here = sum(before_counts[key] - after_counts[key] for key in before_counts)
            if removed_here:
                touched += 1
                strings_deduped += removed_here
            normalized_subsystems.append(normalized)
        if strings_deduped:
            semantic_payload = dict(semantic_payload)
            semantic_payload["subsystems"] = normalized_subsystems
            write_json(semantic_path, semantic_payload)
            _write_semantic_repo_shards(repo_root, semantic_payload)
        report["semantic_repo"] = {
            "subsystems_touched": touched,
            "strings_deduped": strings_deduped,
        }

    write_json(repo_root / DEDUPE_REPORT_PATH, report)
    return {"path": (repo_root / DEDUPE_REPORT_PATH).as_posix(), "report": report}


def refresh_staleness(
    repo_root: Path,
    *,
    now: datetime | None = None,
    handoff_max_age_days: int = 14,
    subsystem_max_age_days: int = 60,
    persist: bool = True,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    report: dict[str, Any] = {
        "updated_at": current.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "handoff": {"stale": False, "reasons": []},
        "decisions": [],
        "semantic_repo": {"subsystems": []},
        "strategies": [],
    }

    handoff = _current_handoff(repo_root)
    if isinstance(handoff, dict) and handoff:
        reasons: list[str] = []
        missing = _missing_paths(repo_root, handoff.get("recommended_starting_points"))
        if missing:
            reasons.append("missing_paths:" + ",".join(missing[:5]))
        age = _age_days(handoff.get("updated_at"), now=current)
        if age is not None and age > handoff_max_age_days:
            reasons.append(f"age_days:{age}")
        report["handoff"] = {"stale": bool(reasons), "reasons": reasons}

    decisions = read_jsonl(repo_root / DECISIONS_PATH)
    latest_by_subsystem: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, decision in enumerate(decisions):
        subsystem = str(decision.get("subsystem") or "").strip()
        if not subsystem:
            continue
        latest_by_subsystem[subsystem] = (index, decision)
    decision_rows: list[dict[str, Any]] = []
    for index, decision in enumerate(decisions):
        reasons = []
        missing = _missing_paths(repo_root, decision.get("related_paths"))
        if missing:
            reasons.append("missing_paths:" + ",".join(missing[:5]))
        subsystem = str(decision.get("subsystem") or "").strip()
        latest = latest_by_subsystem.get(subsystem) if subsystem else None
        if latest and latest[0] > index:
            reasons.append(f"superseded_by:{_decision_ref(latest[1], latest[0])}")
        if reasons:
            decision_rows.append({
                "ref": _decision_ref(decision, index),
                "execution_id": str(decision.get("execution_id") or ""),
                "subsystem": subsystem,
                "stale": True,
                "reasons": reasons,
            })
    report["decisions"] = decision_rows

    semantic = _load_semantic_repo_payload(repo_root)
    if isinstance(semantic, dict) and isinstance(semantic.get("subsystems"), list):
        subsystem_rows: list[dict[str, Any]] = []
        for subsystem in semantic.get("subsystems", []):
            if not isinstance(subsystem, dict):
                continue
            name = str(subsystem.get("name") or "").strip()
            reasons = []
            key_paths = _clean_string_list(subsystem.get("key_paths"), limit=12)
            missing = _missing_paths(repo_root, key_paths)
            if key_paths and len(missing) == len(key_paths):
                reasons.append("all_key_paths_missing:" + ",".join(missing[:5]))
            age = _age_days(semantic.get("updated_at"), now=current)
            if age is not None and age > subsystem_max_age_days:
                reasons.append(f"not_observed_days:{age}")
            if reasons:
                subsystem_rows.append({"name": name, "stale": True, "reasons": reasons})
        report["semantic_repo"] = {"subsystems": subsystem_rows}

    strategy_rows: list[dict[str, Any]] = []
    for strategy in load_strategies(repo_root):
        task_id = str(strategy.get("task_id") or "").strip()
        paths = _clean_string_list(
            list(strategy.get("files_used", []) or []) + list(strategy.get("entry_points", []) or []),
            limit=16,
        )
        missing = _missing_paths(repo_root, paths)
        if task_id and paths and len(missing) == len(paths):
            strategy_rows.append({"task_id": task_id, "stale": True, "reasons": ["all_paths_missing:" + ",".join(missing[:5])]})
    report["strategies"] = strategy_rows

    if persist:
        write_json(repo_root / STALENESS_PATH, report)
    return {"path": (repo_root / STALENESS_PATH).as_posix(), "staleness": report}


def update_continuity_metrics(
    repo_root: Path,
    prepared: dict[str, Any],
    telemetry_entry: dict[str, Any],
) -> dict[str, Any]:
    existing = read_json(repo_root / CONTINUITY_METRICS_PATH, {})
    if not isinstance(existing, dict):
        existing = {}
    continuity = prepared.get("continuity_context", {}) if isinstance(prepared.get("continuity_context"), dict) else {}
    loaded = continuity.get("loaded", {}) if isinstance(continuity.get("loaded"), dict) else {}
    reuse = continuity.get("procedural_reuse", {}) if isinstance(continuity.get("procedural_reuse"), dict) else {}
    cross_memory = reuse.get("cross_memory_reuse", {}) if isinstance(reuse.get("cross_memory_reuse"), dict) else {}
    payload = {
        "strategy_reuse_count": int(existing.get("strategy_reuse_count", 0) or 0),
        "non_reuse_count": int(existing.get("non_reuse_count", 0) or 0),
        "handoff_load_count": int(existing.get("handoff_load_count", 0) or 0),
        "decision_load_count": int(existing.get("decision_load_count", 0) or 0),
        "failure_match_count": int(existing.get("failure_match_count", 0) or 0),
        "semantic_memory_load_count": int(existing.get("semantic_memory_load_count", 0) or 0),
        "repeated_failure_avoidance_count": int(existing.get("repeated_failure_avoidance_count", 0) or 0),
    }
    if bool(telemetry_entry.get("used_strategy")):
        payload["strategy_reuse_count"] += 1
    else:
        payload["non_reuse_count"] += 1
    if bool(loaded.get("handoff")):
        payload["handoff_load_count"] += 1
    if bool(loaded.get("decisions")):
        payload["decision_load_count"] += 1
    if bool(loaded.get("failures")):
        payload["failure_match_count"] += 1
    if bool(loaded.get("semantic_repo")):
        payload["semantic_memory_load_count"] += 1
    if bool(cross_memory.get("known_failure_avoidance")) or (bool(loaded.get("failures")) and bool(telemetry_entry.get("success"))):
        payload["repeated_failure_avoidance_count"] += 1
    payload["updated_at"] = _now_iso()
    write_json(repo_root / CONTINUITY_METRICS_PATH, payload)
    return {"path": (repo_root / CONTINUITY_METRICS_PATH).as_posix(), "metrics": payload}


def _load_semantic_repo(
    repo_root: Path,
    warnings: list[str],
    *,
    request_text: str,
    files: list[str],
    area_id: str,
    stale_subsystems: set[str] | None = None,
    max_full_subsystems: int = 4,
    max_relevant_subsystems: int = 3,
) -> dict[str, Any]:
    payload = _load_semantic_repo_payload(repo_root, warnings)
    if not payload:
        return {}
    subsystems = payload.get("subsystems") if isinstance(payload.get("subsystems"), list) else []
    normalized: list[dict[str, Any]] = []
    stale_names = stale_subsystems or set()
    for raw in subsystems:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        if name in stale_names:
            continue
        normalized.append({
            "name": name,
            "description": str(raw.get("description") or "").strip(),
            "key_paths": _clean_string_list(raw.get("key_paths"), limit=12),
            "entry_points": _clean_string_list(raw.get("entry_points"), limit=8),
            "relevant_tests": _clean_string_list(raw.get("relevant_tests"), limit=12),
            "fragile_areas": _clean_string_list(raw.get("fragile_areas"), limit=8),
        })
    compact = len(normalized) <= max_full_subsystems
    if compact:
        return {
            "repo_id": str(payload.get("repo_id") or repo_root.name),
            "subsystems": normalized,
            "updated_at": str(payload.get("updated_at") or ""),
            "source_session": payload.get("source_session"),
        }
    tokens = {token for token in str(request_text or "").lower().replace("/", " ").replace("_", " ").split() if len(token) > 2}
    file_set = set(files or [])
    ranked: list[tuple[int, dict[str, Any]]] = []
    for subsystem in normalized:
        score = 0
        name = subsystem["name"].lower()
        description = subsystem["description"].lower()
        score += len(tokens.intersection(set(name.replace("_", " ").split()))) * 3
        score += len(tokens.intersection(set(description.replace("_", " ").split())))
        key_paths = subsystem.get("key_paths", []) if isinstance(subsystem.get("key_paths"), list) else []
        if file_set.intersection(set(key_paths)):
            score += 4
        if area_id and any(str(path).startswith(area_id) for path in key_paths):
            score += 3
        entry_points = subsystem.get("entry_points", []) if isinstance(subsystem.get("entry_points"), list) else []
        score += len(tokens.intersection(set(" ".join(entry_points).lower().replace("_", " ").split())))
        if score > 0:
            ranked.append((score, subsystem))
    ranked.sort(key=lambda item: (-item[0], item[1]["name"]))
    selected = [subsystem for _, subsystem in ranked[:max_relevant_subsystems]]
    return {
        "repo_id": str(payload.get("repo_id") or repo_root.name),
        "subsystems": selected,
        "updated_at": str(payload.get("updated_at") or ""),
        "source_session": payload.get("source_session"),
    }


def _strategy_paths(strategy: dict[str, Any]) -> list[str]:
    return _clean_string_list(
        list(strategy.get("files_used", []) or [])
        + list(strategy.get("entry_points", []) or [])
        + list(strategy.get("files_edited", []) or []),
        limit=16,
    )


def _continuity_reuse_files(
    *,
    files: list[str],
    handoff: dict[str, Any],
    decisions: list[dict[str, Any]],
    semantic_repo: dict[str, Any],
) -> list[str]:
    candidates: list[str] = list(files)
    candidates.extend(_clean_string_list(handoff.get("recommended_starting_points"), limit=8))
    for decision in decisions:
        candidates.extend(_clean_string_list(decision.get("related_paths"), limit=6))
    for subsystem in semantic_repo.get("subsystems", []) if isinstance(semantic_repo.get("subsystems"), list) else []:
        if not isinstance(subsystem, dict):
            continue
        candidates.extend(_clean_string_list(subsystem.get("key_paths"), limit=6))
        candidates.extend(_clean_string_list(subsystem.get("entry_points"), limit=4))
    return _clean_string_list(candidates, limit=20)


def _request_tokens(text: str) -> set[str]:
    return {token for token in str(text or "").lower().replace("/", " ").replace("_", " ").replace("-", " ").split() if len(token) > 2}


def _live_paths(repo_root: Path, paths: Any, *, limit: int = 8) -> list[str]:
    return [path for path in _clean_string_list(paths, limit=limit) if _path_exists(repo_root, path)]


def _rank_text_score(tokens: set[str], *texts: Any) -> int:
    if not tokens:
        return 0
    haystack = " ".join(str(text or "").lower().replace("_", " ") for text in texts)
    return min(20, len(tokens.intersection(set(haystack.split()))) * 4)


def _ranked_item(
    *,
    kind: str,
    item_id: str,
    title: str,
    score: int,
    reasons: list[str],
    paths: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": item_id,
        "title": title[:160],
        "score": int(score),
        "reasons": _clean_string_list(reasons, limit=8),
        "paths": _clean_string_list(paths or [], limit=8),
        "metadata": metadata or {},
    }


def build_ranked_continuity_items(
    repo_root: Path,
    *,
    request_text: str,
    files: list[str],
    handoff: dict[str, Any],
    decisions: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    semantic_repo: dict[str, Any],
    procedural_reuse: dict[str, Any],
    staleness: dict[str, Any],
) -> list[dict[str, Any]]:
    tokens = _request_tokens(request_text)
    target_files = set(_clean_string_list(files, limit=20))
    items: list[dict[str, Any]] = []

    items.extend(_repo_map_ranked_items(repo_root, request_text=request_text, files=list(files or [])))

    if handoff:
        paths = _clean_string_list(handoff.get("recommended_starting_points"), limit=8)
        live = _live_paths(repo_root, paths, limit=8)
        score = 35 + len(set(live).intersection(target_files)) * 20 + len(live) * 3
        reasons = ["handoff_loaded"]
        if live:
            reasons.append("live_starting_points")
        if _handoff_is_stale(staleness):
            score -= 40
            reasons.append("stale_penalty")
        items.append(_ranked_item(
            kind="handoff",
            item_id=str(handoff.get("source_execution_id") or "handoff"),
            title=str(handoff.get("summary") or "handoff"),
            score=score,
            reasons=reasons,
            paths=live or paths,
        ))

    for index, decision in enumerate(decisions):
        paths = _clean_string_list(decision.get("related_paths"), limit=8)
        live = _live_paths(repo_root, paths, limit=8)
        score = 25 + _rank_text_score(tokens, decision.get("decision"), decision.get("rationale"), decision.get("subsystem"))
        if live:
            score += 10 + len(set(live).intersection(target_files)) * 20
        if paths and not live:
            score -= 15
        reasons = ["recent_decision"]
        if live:
            reasons.append("live_related_paths")
        items.append(_ranked_item(
            kind="decision",
            item_id=_decision_ref(decision, index),
            title=str(decision.get("decision") or "decision"),
            score=score,
            reasons=reasons,
            paths=live or paths,
            metadata={"subsystem": str(decision.get("subsystem") or "")},
        ))

    for index, failure in enumerate(failures):
        paths = _clean_string_list(list(failure.get("related_paths", []) or []) + list(failure.get("files_involved", []) or []), limit=8)
        live = _live_paths(repo_root, paths, limit=8)
        score = 30 + _rank_text_score(tokens, failure.get("signature"), failure.get("failure_signature"), failure.get("error_text"))
        if live:
            score += 8
        reasons = ["relevant_failure"]
        if live:
            reasons.append("live_failure_paths")
        items.append(_ranked_item(
            kind="failure",
            item_id=str(failure.get("failure_id") or failure.get("signature") or f"failure:{index}"),
            title=str(failure.get("signature") or failure.get("failure_signature") or "failure"),
            score=score,
            reasons=reasons,
            paths=live or paths,
        ))

    for subsystem in semantic_repo.get("subsystems", []) if isinstance(semantic_repo.get("subsystems"), list) else []:
        if not isinstance(subsystem, dict):
            continue
        paths = _clean_string_list(subsystem.get("key_paths"), limit=8)
        live = _live_paths(repo_root, paths, limit=8)
        score = 20 + _rank_text_score(tokens, subsystem.get("name"), subsystem.get("description"), " ".join(subsystem.get("entry_points", []) or []))
        if live:
            score += 8 + len(set(live).intersection(target_files)) * 20
        if paths and not live:
            score -= 20
        reasons = ["semantic_repo_match"]
        if live:
            reasons.append("live_key_paths")
        items.append(_ranked_item(
            kind="semantic_repo",
            item_id=str(subsystem.get("name") or "subsystem"),
            title=str(subsystem.get("name") or "subsystem"),
            score=score,
            reasons=reasons,
            paths=live or paths,
            metadata={"entry_points": _clean_string_list(subsystem.get("entry_points"), limit=4)},
        ))

    if procedural_reuse:
        paths = _strategy_paths(procedural_reuse)
        live = _live_paths(repo_root, paths, limit=8)
        confidence = strategy_reuse_confidence(procedural_reuse)
        base = {"high": 50, "medium": 35, "low": 20}.get(confidence, 20)
        score = base + int(procedural_reuse.get("score", 0) or 0) // 100
        reasons = ["procedural_reuse", f"confidence:{confidence}"]
        if live:
            reasons.append("live_strategy_paths")
        items.append(_ranked_item(
            kind="strategy",
            item_id=str(procedural_reuse.get("task_id") or "strategy"),
            title=str(procedural_reuse.get("task_text") or procedural_reuse.get("selection_reason") or "strategy"),
            score=score,
            reasons=reasons,
            paths=live or paths,
            metadata={
                "reuse_confidence": confidence,
                "selection_reason": str(procedural_reuse.get("selection_reason") or ""),
            },
        ))

    return _bounded_ranked_items(items, limit=12, repo_map_limit=3)


def _repo_map_ranked_items(repo_root: Path, *, request_text: str, files: list[str]) -> list[dict[str, Any]]:
    if not str(request_text or "").strip() and not _clean_string_list(files, limit=20):
        return []
    try:
        from ..repo_map.config import load_repomap_config
        from ..repo_map.query import query_repo_map

        config = load_repomap_config(repo_root)
        if not bool(config.get("enabled", False)):
            return []
        active_files = _clean_string_list(files, limit=20)
        query_text = str(request_text or "").strip() or " ".join(active_files)
        raw_items = query_repo_map(repo_root, query_text, files=active_files, limit=8)
        return _continuity_repo_map_items(raw_items, active_files=active_files, limit=3)
    except Exception:
        return []


def _continuity_repo_map_items(items: list[dict[str, Any]], *, active_files: list[str], limit: int) -> list[dict[str, Any]]:
    if not items:
        return []
    strong_kinds = {"function", "class", "entrypoint"}
    weak_context_kinds = {"heading", "config_key", "file", "module", "import", "constant"}
    has_strong = any(
        str((item.get("metadata") if isinstance(item.get("metadata"), dict) else {}).get("symbol_kind") or "") in strong_kinds
        for item in items
        if isinstance(item, dict)
    )
    active = set(_clean_string_list(active_files, limit=20))
    filtered: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        symbol_kind = str(metadata.get("symbol_kind") or "")
        paths = _clean_string_list(item.get("paths"), limit=4)
        if has_strong and symbol_kind in weak_context_kinds and not active.intersection(paths):
            continue
        bounded = dict(item)
        original_score = int(bounded.get("score", 0) or 0)
        score_cap = 44 if active.intersection(paths) else 34
        bounded["score"] = min(original_score, score_cap)
        reasons = _clean_string_list(bounded.get("reasons"), limit=8)
        if original_score > bounded["score"] and "repo_map:continuity_capped" not in reasons:
            reasons.append("repo_map:continuity_capped")
        bounded["reasons"] = reasons
        filtered.append(bounded)
    filtered.sort(key=lambda item: (-int(item.get("score", 0)), str(item.get("id") or ""), str(item.get("path") or "")))
    return filtered[: max(0, int(limit))]


def _bounded_ranked_items(items: list[dict[str, Any]], *, limit: int, repo_map_limit: int) -> list[dict[str, Any]]:
    ranked = sorted(items, key=lambda item: (-int(item.get("score", 0)), str(item.get("kind") or ""), str(item.get("id") or "")))
    selected: list[dict[str, Any]] = []
    repo_map_count = 0
    for item in ranked:
        if str(item.get("kind") or "") == "repo_map":
            if repo_map_count >= repo_map_limit:
                continue
            repo_map_count += 1
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def _why_loaded_from_items(
    *,
    loaded: dict[str, Any],
    ranked_items: list[dict[str, Any]],
    staleness: dict[str, Any],
) -> dict[str, list[str]]:
    by_kind: dict[str, list[str]] = {}
    for item in ranked_items:
        kind = str(item.get("kind") or "")
        reasons = item.get("reasons") if isinstance(item.get("reasons"), list) else []
        by_kind.setdefault(kind, [])
        for reason in reasons:
            text = str(reason or "").strip()
            if text and text not in by_kind[kind]:
                by_kind[kind].append(text)
    why = {
        "handoff": by_kind.get("handoff", ["not_loaded"] if not loaded.get("handoff") else ["handoff_loaded"]),
        "decisions": by_kind.get("decision", ["not_loaded"] if not loaded.get("decisions") else ["recent_decisions_loaded"]),
        "failures": by_kind.get("failure", ["not_loaded"] if not loaded.get("failures") else ["relevant_failures_loaded"]),
        "semantic_repo": by_kind.get("semantic_repo", ["not_loaded"] if not loaded.get("semantic_repo") else ["semantic_repo_loaded"]),
        "procedural_reuse": by_kind.get("strategy", ["not_loaded"] if not loaded.get("procedural_reuse") else ["strategy_loaded"]),
        "repo_map": by_kind.get("repo_map", ["not_loaded"] if not loaded.get("repo_map") else ["repo_map_loaded"]),
    }
    if _handoff_is_stale(staleness) and "stale_excluded" not in why["handoff"]:
        why["handoff"] = ["stale_excluded"]
    return why


def build_continuity_brief(
    *,
    ranked_items: list[dict[str, Any]],
    handoff: dict[str, Any],
    decisions: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    semantic_repo: dict[str, Any],
    procedural_reuse: dict[str, Any],
    why_loaded: dict[str, list[str]],
    active_work_state: dict[str, Any] | None = None,
    recent_work_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    probable_paths: list[str] = []
    for item in ranked_items:
        probable_paths.extend(_clean_string_list(item.get("paths"), limit=4))
    probable_paths.extend(_clean_string_list(handoff.get("recommended_starting_points"), limit=6))
    commands = _clean_string_list(
        _clean_string_list(procedural_reuse.get("related_commands"), limit=5)
        + _clean_string_list(procedural_reuse.get("commands_executed"), limit=5),
        limit=5,
    )
    tests = _clean_string_list(
        _clean_string_list(procedural_reuse.get("related_tests"), limit=5)
        + _clean_string_list(procedural_reuse.get("tests_executed"), limit=5),
        limit=5,
    )
    risks: list[str] = []
    risks.extend(_clean_string_list(handoff.get("risks"), limit=4))
    for decision in decisions:
        risks.extend(_clean_string_list(decision.get("risks"), limit=2))
    for failure in failures:
        risks.append(str(failure.get("signature") or failure.get("failure_signature") or failure.get("failure_id") or "").strip())
    for subsystem in semantic_repo.get("subsystems", []) if isinstance(semantic_repo.get("subsystems"), list) else []:
        if isinstance(subsystem, dict):
            risks.extend(_clean_string_list(subsystem.get("fragile_areas"), limit=2))
    active_state = compact_work_state_for_prepare(active_work_state or {})
    recent_state = compact_work_state_for_prepare(recent_work_state or {}) if not active_state else {}
    discarded = _resume_discarded_hypotheses(active_state, recent_state, brief=True)
    strategy_hint = _resume_strategy_hint(procedural_reuse)
    where = _clean_string_list(handoff.get("next_steps"), limit=3) or _clean_string_list(handoff.get("recommended_starting_points"), limit=3)
    if active_state.get("next_action"):
        where = [str(active_state.get("next_action"))]
    elif active_state.get("active_files"):
        where = _clean_string_list(active_state.get("active_files"), limit=3)
    elif not where and recent_state.get("next_action"):
        where = [str(recent_state.get("next_action"))]
    elif not where and recent_state.get("active_files"):
        where = _clean_string_list(recent_state.get("active_files"), limit=3)
    if not where:
        where = _clean_string_list(probable_paths, limit=3)
    commands = _clean_string_list(
        _clean_string_list(active_state.get("recommended_commands"), limit=5)
        + _clean_string_list(recent_state.get("recommended_commands"), limit=3)
        + commands,
        limit=5,
    )
    return {
        "version": 2,
        "where_to_continue": where,
        "active_work_state": {
            key: value for key, value in {
                "task_id": active_state.get("task_id", ""),
                "goal": active_state.get("goal", ""),
                "current_hypothesis": active_state.get("current_hypothesis", ""),
                "next_action": active_state.get("next_action", ""),
                "recommended_commands": list(active_state.get("recommended_commands", [])),
            }.items() if value not in ("", [], None)
        },
        "recent_work_state": {
            key: value for key, value in {
                "task_id": recent_state.get("task_id", ""),
                "status": recent_state.get("status", ""),
                "goal": recent_state.get("goal", ""),
                "current_hypothesis": recent_state.get("current_hypothesis", ""),
                "next_action": recent_state.get("next_action", ""),
                "recommended_commands": list(recent_state.get("recommended_commands", [])),
            }.items() if value not in ("", [], None)
        },
        "active_decisions": _clean_string_list([row.get("decision") for row in decisions if isinstance(row, dict)], limit=5),
        "probable_paths": _clean_string_list(probable_paths, limit=8),
        "known_risks": _clean_string_list(risks, limit=8),
        "recommended_commands": commands,
        "recommended_tests": tests,
        "reuse_confidence": strategy_reuse_confidence(procedural_reuse),
        "discarded_hypotheses": discarded,
        "strategy_hint": strategy_hint,
        "top_ranked_items": ranked_items[:5],
        "why_loaded": why_loaded,
    }


def render_next_text(brief: dict[str, Any]) -> str:
    if not isinstance(brief, dict) or not brief:
        return "AICTX next\n\nNo actionable continuity context available."
    lines = ["AICTX next"]
    active_work_state = brief.get("active_work_state") if isinstance(brief.get("active_work_state"), dict) else {}
    recent_work_state = brief.get("recent_work_state") if isinstance(brief.get("recent_work_state"), dict) else {}
    where = _clean_string_list(brief.get("where_to_continue"), limit=3)
    paths = _clean_string_list(brief.get("probable_paths"), limit=5)
    decisions = _clean_string_list(brief.get("active_decisions"), limit=2)
    risks = _clean_string_list(brief.get("known_risks"), limit=2)
    commands = _clean_string_list(brief.get("recommended_commands"), limit=3)
    tests = _clean_string_list(brief.get("recommended_tests"), limit=3)
    confidence = str(brief.get("reuse_confidence") or "").strip()

    if active_work_state:
        lines.extend(["", "Active work:"])
        goal = str(active_work_state.get("goal") or active_work_state.get("task_id") or "").strip()
        hypothesis = str(active_work_state.get("current_hypothesis") or "").strip()
        next_action = str(active_work_state.get("next_action") or "").strip()
        if goal:
            lines.append(f"- Goal: {goal}")
        if hypothesis:
            lines.append(f"- Hypothesis: {hypothesis}")
        if next_action:
            lines.append(f"- Next: {next_action}")
        verify = _clean_string_list(active_work_state.get("recommended_commands"), limit=2)
        if verify:
            lines.extend([f"- Verify: {item}" for item in verify])
    elif recent_work_state:
        lines.extend(["", "Recent paused/blocked work:"])
        goal = str(recent_work_state.get("goal") or recent_work_state.get("task_id") or "").strip()
        status = str(recent_work_state.get("status") or "").strip()
        hypothesis = str(recent_work_state.get("current_hypothesis") or "").strip()
        next_action = str(recent_work_state.get("next_action") or "").strip()
        if goal:
            suffix = f" ({status})" if status else ""
            lines.append(f"- Goal: {goal}{suffix}")
        if hypothesis:
            lines.append(f"- Hypothesis: {hypothesis}")
        if next_action:
            lines.append(f"- Next: {next_action}")
    if where:
        lines.extend(["", "Continue:"])
        lines.extend([f"- {item}" for item in where])
    elif paths:
        lines.extend(["", "Continue:"])
        lines.extend([f"- {item}" for item in paths[:3]])

    why_loaded = brief.get("why_loaded") if isinstance(brief.get("why_loaded"), dict) else {}
    why_lines: list[str] = []
    for source in ("handoff", "decisions", "semantic_repo", "procedural_reuse", "failures", "repo_map"):
        reasons = _clean_string_list(why_loaded.get(source), limit=2)
        reasons = [reason for reason in reasons if reason != "not_loaded"]
        if reasons:
            why_lines.append(f"{source}: {', '.join(reasons)}")
    if confidence:
        why_lines.append(f"reuse confidence: {confidence}")
    if why_lines:
        lines.extend(["", "Why:"])
        lines.extend([f"- {item}" for item in why_lines[:5]])

    if paths:
        lines.extend(["", "Paths:"])
        lines.extend([f"- {item}" for item in paths])

    if decisions:
        lines.extend(["", "Decisions:"])
        lines.extend([f"- {item}" for item in decisions])
    if risks:
        lines.extend(["", "Risks:"])
        lines.extend([f"- {item}" for item in risks])
    if commands or tests:
        lines.extend(["", "Run:"])
        lines.extend([f"- {item}" for item in _clean_string_list(commands + tests, limit=5)])
    return "\n".join(lines)


def _append_signal(strategy: dict[str, Any], signal: str) -> None:
    matched = strategy.get("matched_signals")
    if not isinstance(matched, list):
        matched = []
    if signal not in matched:
        matched.append(signal)
    strategy["matched_signals"] = matched
    strategy["selection_reason"] = "; ".join(str(item) for item in matched if str(item).strip())


def _enrich_reuse_with_continuity(
    strategy: dict[str, Any],
    *,
    handoff: dict[str, Any],
    decisions: list[dict[str, Any]],
    failures: list[dict[str, Any]],
    semantic_repo: dict[str, Any],
) -> dict[str, Any]:
    if not strategy:
        return strategy
    enriched = dict(strategy)
    strategy_paths = set(_strategy_paths(enriched))
    breakdown = dict(enriched.get("similarity_breakdown") if isinstance(enriched.get("similarity_breakdown"), dict) else {})
    flags = {
        "handoff_match": False,
        "recent_decision_support": False,
        "known_failure_avoidance": False,
        "semantic_subsystem_match": False,
    }
    avoidance_warnings: list[str] = []

    handoff_paths = set(_clean_string_list(handoff.get("recommended_starting_points"), limit=12))
    handoff_overlap = sorted(strategy_paths.intersection(handoff_paths))
    if handoff_overlap:
        flags["handoff_match"] = True
        _append_signal(enriched, "handoff_match:" + ",".join(handoff_overlap[:3]))
        breakdown["handoff_match"] = len(handoff_overlap)

    for decision in decisions:
        decision_paths = set(_clean_string_list(decision.get("related_paths"), limit=12))
        if strategy_paths.intersection(decision_paths):
            flags["recent_decision_support"] = True
            decision_signal = str(decision.get("subsystem") or decision.get("execution_id") or "recent_decision").strip()
            _append_signal(enriched, f"recent_decision_support:{decision_signal}")
            breakdown["recent_decision_support"] = int(breakdown.get("recent_decision_support", 0) or 0) + 1
            break

    for subsystem in semantic_repo.get("subsystems", []) if isinstance(semantic_repo.get("subsystems"), list) else []:
        if not isinstance(subsystem, dict):
            continue
        semantic_paths = set(
            _clean_string_list(subsystem.get("key_paths"), limit=12)
            + _clean_string_list(subsystem.get("entry_points"), limit=8)
        )
        if strategy_paths.intersection(semantic_paths):
            flags["semantic_subsystem_match"] = True
            _append_signal(enriched, f"semantic_subsystem_match:{subsystem.get('name')}")
            breakdown["semantic_subsystem_match"] = int(breakdown.get("semantic_subsystem_match", 0) or 0) + 1
            break

    for failure in failures:
        failure_paths = set(
            _clean_string_list(failure.get("related_paths"), limit=12)
            + _clean_string_list(failure.get("files_involved"), limit=12)
        )
        if strategy_paths.intersection(failure_paths):
            flags["known_failure_avoidance"] = True
            failure_id = str(failure.get("failure_id") or failure.get("failure_signature") or failure.get("signature") or "failure").strip()
            _append_signal(enriched, f"known_failure_avoidance:{failure_id}")
            avoidance_warnings.append(f"avoid_known_failure:{failure_id}")
            break

    if flags["known_failure_avoidance"]:
        breakdown["known_failure_avoidance"] = 0
    enriched["similarity_breakdown"] = breakdown
    enriched["cross_memory_reuse"] = flags
    enriched["avoidance_warnings"] = avoidance_warnings
    return enriched


def load_continuity_context(
    repo_root: Path,
    *,
    session_identity: dict[str, Any] | None = None,
    task_type: str = "",
    request_text: str = "",
    files: list[str] | None = None,
    primary_entry_point: str | None = None,
    commands: list[str] | None = None,
    tests: list[str] | None = None,
    errors: list[str] | None = None,
    area_id: str = "",
    max_decisions: int = 5,
    max_failures: int = 5,
    request_sensitive_banner: bool = False,
) -> dict[str, Any]:
    warnings: list[str] = []
    session = _session_from_payload(session_identity, repo_root, warnings)
    preferences = _read_optional_json(repo_root, REPO_MEMORY_DIR / "user_preferences.json", dict, warnings)
    staleness = _read_optional_json(repo_root, STALENESS_PATH, dict, warnings)
    handoff = _current_handoff(repo_root, warnings)
    if _handoff_is_stale(staleness):
        handoff = {}
    stale_decisions = _stale_decision_refs(staleness)
    raw_decisions = _read_optional_jsonl(repo_root, DECISIONS_PATH, warnings)
    decisions = [
        decision
        for index, decision in enumerate(raw_decisions)
        if _decision_ref(decision, index) not in stale_decisions
    ][-max_decisions:]
    semantic_repo = _load_semantic_repo(
        repo_root,
        warnings,
        request_text=request_text,
        files=list(files or []),
        area_id=str(area_id or ""),
        stale_subsystems=_stale_subsystem_names(staleness),
    )
    failures = lookup_failures(
        repo_root,
        task_type=str(task_type or ""),
        text=str(request_text or ""),
        files=list(files or []),
        area_id=str(area_id or ""),
        limit=max_failures,
    )
    reuse_files = _continuity_reuse_files(
        files=list(files or []),
        handoff=handoff,
        decisions=decisions,
        semantic_repo=semantic_repo,
    )
    procedural_reuse = select_strategy(
        repo_root,
        str(task_type or "") or None,
        files=reuse_files,
        primary_entry_point=primary_entry_point,
        request_text=request_text,
        commands=list(commands or []),
        tests=list(tests or []),
        errors=list(errors or []),
        area_id=area_id,
        exclude_task_ids=_stale_strategy_ids(staleness),
    ) or {}
    procedural_reuse = _enrich_reuse_with_continuity(
        procedural_reuse,
        handoff=handoff,
        decisions=decisions,
        failures=failures,
        semantic_repo=semantic_repo,
    )
    loaded = {
        "session": bool(session),
        "handoff": bool(handoff),
        "decisions": bool(decisions),
        "failures": bool(failures),
        "preferences": bool(preferences),
        "semantic_repo": bool(semantic_repo),
        "procedural_reuse": bool(procedural_reuse),
    }
    ranked_items = build_ranked_continuity_items(
        repo_root,
        request_text=request_text,
        files=list(files or []),
        handoff=handoff,
        decisions=decisions,
        failures=failures,
        semantic_repo=semantic_repo,
        procedural_reuse=procedural_reuse,
        staleness=staleness,
    )
    if any(str(item.get("kind") or "") == "repo_map" for item in ranked_items if isinstance(item, dict)):
        loaded["repo_map"] = True
    why_loaded = _why_loaded_from_items(loaded=loaded, ranked_items=ranked_items, staleness=staleness)
    checked_work_state = load_active_work_state_checked(repo_root)
    active_work_state = compact_work_state_for_prepare(checked_work_state.get("active_work_state", {}))
    work_state_git_status = dict(checked_work_state.get("work_state_git_status", {})) if isinstance(checked_work_state.get("work_state_git_status"), dict) else {}
    skipped_work_state = dict(checked_work_state.get("skipped_work_state", {})) if isinstance(checked_work_state.get("skipped_work_state"), dict) else {}
    if active_work_state:
        loaded["work_state"] = True
    recent_work_state = {}
    if not active_work_state:
        recent_work_state = compact_work_state_for_prepare(load_recent_inactive_work_state(repo_root))
    continuity_brief = build_continuity_brief(
        ranked_items=ranked_items,
        handoff=handoff,
        decisions=decisions,
        failures=failures,
        semantic_repo=semantic_repo,
        procedural_reuse=procedural_reuse,
        why_loaded=why_loaded,
        active_work_state=active_work_state,
        recent_work_state=recent_work_state,
    )
    context = {
        "agent_identity": session,
        "session": session,
        "loaded": loaded,
        "handoff": handoff,
        "decisions": decisions,
        "failures": failures,
        "semantic_repo": semantic_repo,
        "preferences": preferences,
        "procedural_reuse": procedural_reuse,
        "staleness": staleness,
        "ranked_items": ranked_items,
        "why_loaded": why_loaded,
        "continuity_brief": continuity_brief,
        "active_work_state": active_work_state,
        "recent_work_state": recent_work_state,
        "work_state_git_status": work_state_git_status,
        "skipped_work_state": skipped_work_state,
        "request_text": str(request_text or ""),
        "request_sensitive_banner": bool(request_sensitive_banner),
        "warnings": warnings,
    }
    context["startup_banner_render_payload"] = build_startup_banner_render_payload(context, repo_root)
    context["startup_banner_text"] = render_startup_banner(context, repo_root)
    context["continuity_summary_text"] = render_continuity_summary(context, repo_root)
    return context


def _resume_source(relative_path: Path, repo_root: Path) -> str:
    return relative_path.as_posix() if (repo_root / relative_path).exists() else ""


def _resume_continuity_view_status(repo_root: Path) -> dict[str, Any]:
    markdown_path = repo_root / CONTINUITY_VIEW_MARKDOWN_PATH
    payload: dict[str, Any] = {
        "exists": markdown_path.exists(),
        "markdown_path": CONTINUITY_VIEW_MARKDOWN_PATH.as_posix(),
        "mermaid_path": CONTINUITY_VIEW_MERMAID_PATH.as_posix(),
    }
    if markdown_path.exists():
        try:
            payload["generated_at"] = datetime.fromtimestamp(markdown_path.stat().st_mtime, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except OSError:
            payload["generated_at"] = ""
    return payload


def _resume_item_text(item: dict[str, Any]) -> str:
    title = str(item.get("title") or item.get("id") or "").strip()
    reasons = _clean_string_list(item.get("reasons"), limit=2)
    if reasons:
        return f"{title} ({', '.join(reasons)})" if title else ", ".join(reasons)
    return title


def _resume_entry(path: str, reason: str) -> dict[str, str]:
    return {"path": str(path or "").strip(), "reason": str(reason or "").strip() or "relevant continuity signal"}


def _resume_is_action_path(path: str) -> bool:
    normalized = str(path or "").strip().replace("\\", "/")
    return bool(normalized) and normalized != ".aictx" and not normalized.startswith(".aictx/")


_RESUME_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into", "is", "it", "of", "on", "or", "the", "to", "with",
    "this", "that", "these", "those", "current", "previous", "task", "work", "file", "files", "please", "run", "execute",
}


def _resume_request_terms(text: str) -> set[str]:
    terms = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return {term for term in terms if len(term) > 2 and term not in _RESUME_STOPWORDS}


def _resume_path_terms(path: str) -> set[str]:
    return _resume_request_terms(str(path or "").replace("/", " ").replace("_", " ").replace("-", " "))


def _resume_task_profile(request_text: str) -> dict[str, Any]:
    haystack = str(request_text or "").lower()
    categories: dict[str, tuple[str, ...]] = {
        "implementation": (
            "fix", "bug", "implement", "change", "add", "update behavior", "refactor", "function", "module", "code",
        ),
        "testing": (
            "validate", "test", "tests", "pytest", "coverage", "edge case", "edge cases", "failing test",
        ),
        "documentation": (
            "readme", "docs", "documentation", "quickstart", "usage guide", "copy", "markdown", "instructions",
        ),
        "config": (
            "config", "configuration", "pyproject", "package", "dependency", "dependencies", "ci", "workflow", "github actions", "build", "lint", "ruff", "pytest config",
        ),
        "release": (
            "release", "version", "changelog", "tag", "publish", "pypi", "packaging",
        ),
        "analysis": (
            "metrics", "report", "usage report", "codex_usage", "session metrics", "demo metrics", "analysis", "analyze", "compare", "benchmark", "token usage",
        ),
    }
    scores = {category: sum(1 for signal in signals if signal in haystack) for category, signals in categories.items()}
    best_category = "unknown"
    best_score = 0
    for category in ("analysis", "release", "config", "documentation", "testing", "implementation"):
        score = scores.get(category, 0)
        if score > best_score:
            best_category = category
            best_score = score
    return {
        "task_category": best_category,
        "request_terms": _resume_request_terms(request_text),
        "explicit_metrics": scores.get("analysis", 0) > 0,
        "explicit_continuation": any(
            phrase in haystack
            for phrase in (
                "continue previous task",
                "continue prior task",
                "pick up previous task",
                "resume previous task",
            )
        ),
    }


def _resume_path_category(path: str) -> str:
    normalized = str(path or "").strip().replace("\\", "/").lower()
    name = normalized.rsplit("/", 1)[-1]
    if normalized == ".aictx" or normalized.startswith(".aictx/"):
        return "runtime_internal"
    if name in {"resume_capsule.md", "resume_capsule.json"} or normalized.endswith("/resume_capsule.md") or normalized.endswith("/resume_capsule.json"):
        return "generated_artifact"
    if (
        normalized.startswith(".demo_metrics/")
        or normalized.startswith("demo_metrics/")
        or normalized.startswith(".demo_results/")
        or normalized.startswith("demo_results/")
        or name.startswith("codex_usage") and name.endswith(".json")
        or "usage_report" in name and name.endswith(".json")
        or re.fullmatch(r"session_[^/]*_metrics\.json", name)
        or name.endswith("_metrics.json")
    ):
        return "telemetry_metrics"
    if normalized.startswith("tests/") or "/tests/" in f"/{normalized}":
        return "tests"
    if normalized.startswith("src/") or "/src/" in f"/{normalized}":
        return "source"
    if normalized == "readme.md" or normalized.startswith("docs/") or name.endswith(".md"):
        return "docs"
    if normalized.startswith(".github/workflows/"):
        return "ci"
    if name in {"pyproject.toml", "setup.cfg", "setup.py", "tox.ini", "pytest.ini", "ruff.toml", ".pre-commit-config.yaml"}:
        return "config"
    if normalized.startswith("examples/"):
        return "examples"
    return "unknown"


def _resume_path_score(entry: dict[str, str], *, profile: dict[str, Any], index: int, repo_root: Path | None = None) -> int:
    path = str(entry.get("path") or "").strip()
    if not _resume_is_action_path(path):
        return -10000
    category = str(profile.get("task_category") or "unknown")
    path_category = _resume_path_category(path)
    terms = profile.get("request_terms") if isinstance(profile.get("request_terms"), set) else set()
    searchable = " ".join([path, path.replace("/", " ").replace("_", " ").replace("-", " "), str(entry.get("reason") or "")]).lower()
    overlap = sum(1 for term in terms if term in searchable)
    score = 100 - index
    score += overlap * 8
    if repo_root is not None and _path_exists(repo_root, path):
        score += 5

    reason = str(entry.get("reason") or "").lower()
    if "active work state" in reason:
        score += 25
    elif "previous handoff" in reason:
        relevance = str(entry.get("request_relevance") or "").strip().lower()
        if relevance == "high_relevance":
            score += 12
        elif relevance == "medium_relevance":
            score += 6
        elif relevance == "low_relevance":
            score -= 6
        elif relevance == "unrelated":
            score -= 24
        else:
            score += 4
    elif "repo_map" in reason or "repomap" in reason:
        score += 10
    elif "probable continuity" in reason:
        score += 5

    if category == "testing":
        score += {"tests": 35, "source": 24, "config": 4, "ci": 4, "docs": -18, "examples": -4}.get(path_category, 0)
    elif category == "implementation":
        score += {"source": 34, "tests": 30, "config": 4, "ci": 4, "docs": -18, "examples": -4}.get(path_category, 0)
    elif category == "documentation":
        score += {"docs": 35, "examples": 10, "source": -6, "tests": -8}.get(path_category, 0)
    elif category == "config":
        score += {"config": 35, "ci": 32, "source": -2, "tests": -4, "docs": -8}.get(path_category, 0)
    elif category == "release":
        score += {"config": 16, "docs": 12, "ci": 8, "source": -4, "tests": -6}.get(path_category, 0)
    elif category == "analysis":
        score += {"telemetry_metrics": 35, "docs": 8, "source": -8, "tests": -8}.get(path_category, 0)

    if path_category == "runtime_internal":
        score -= 10000
    elif path_category == "generated_artifact":
        score -= 90
    elif path_category == "telemetry_metrics" and not bool(profile.get("explicit_metrics")):
        score -= 90
    elif path_category == "telemetry_metrics":
        score += 15
    if category in {"implementation", "testing"} and path_category == "docs":
        score -= 12
    return score


def _resume_rank_entries(entries: list[dict[str, str]], *, profile: dict[str, Any], limit: int, repo_root: Path | None = None) -> list[dict[str, str]]:
    cleaned = _resume_clean_entries(entries, limit=max(len(entries), limit))
    indexed = [(index, entry) for index, entry in enumerate(cleaned)]
    indexed.sort(key=lambda row: (-_resume_path_score(row[1], profile=profile, index=row[0], repo_root=repo_root), row[0]))
    return [entry for _, entry in indexed[:limit]]


def _resume_clean_entries(entries: list[dict[str, str]], *, limit: int) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        path = str(entry.get("path") or "").strip()
        if not _resume_is_action_path(path) or path in seen:
            continue
        cleaned.append(entry)
        seen.add(path)
        if len(cleaned) >= limit:
            break
    return cleaned


def _resume_collect_repo_map_paths(ranked_items: list[dict[str, Any]]) -> set[str]:
    paths: set[str] = set()
    for item in ranked_items:
        if not isinstance(item, dict) or str(item.get("kind") or "") != "repo_map":
            continue
        for path in _clean_string_list(item.get("paths"), limit=4):
            if _resume_is_action_path(path):
                paths.add(path)
    return paths


def _resume_collect_strategy_paths(strategy: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    for path in (
        _clean_string_list(strategy.get("entry_points"), limit=5)
        + _clean_string_list(strategy.get("files_used"), limit=5)
        + _clean_string_list(strategy.get("tests_executed"), limit=5)
    ):
        if _resume_is_action_path(path):
            paths.add(path)
    return paths


def _resume_collect_work_state_paths(state: dict[str, Any]) -> set[str]:
    return {
        path
        for path in _clean_string_list(state.get("active_files"), limit=6)
        if _resume_is_action_path(path)
    }


def _resume_entrypoint_arbiter_env_names(*, adapter_id: str = "", agent_id: str = "") -> list[str]:
    prefixes: list[str] = []
    for raw in (adapter_id, agent_id):
        value = str(raw or "").strip().lower()
        if not value:
            continue
        if value in {"codex", "claude", "generic"}:
            prefixes.append(value)
        elif "codex" in value:
            prefixes.append("codex")
        elif "claude" in value:
            prefixes.append("claude")
    if not prefixes:
        prefixes.append("generic")
    names = [f"AICTX_{prefix.upper().replace('-', '_')}_ENTRYPOINT_ARBITER_COMMAND" for prefix in prefixes]
    names.append("AICTX_ENTRYPOINT_ARBITER_COMMAND")
    return _clean_string_list(names, limit=4)


def _resume_entrypoint_arbiter_raw_command(*, adapter_id: str = "", agent_id: str = "") -> str:
    for env_name in _resume_entrypoint_arbiter_env_names(adapter_id=adapter_id, agent_id=agent_id):
        raw = str(os.environ.get(env_name, "")).strip()
        if raw:
            return raw
    return ""


def _resume_entrypoint_arbiter_enabled(*, adapter_id: str = "", agent_id: str = "") -> bool:
    return bool(_resume_entrypoint_arbiter_raw_command(adapter_id=adapter_id, agent_id=agent_id))


def _resume_entrypoint_arbiter_command(*, repo_root: Path | None = None, adapter_id: str = "", agent_id: str = "") -> list[str]:
    raw = _resume_entrypoint_arbiter_raw_command(adapter_id=adapter_id, agent_id=agent_id)
    if not raw:
        return []
    wrapper = resolve_entrypoint_arbiter_wrapper(adapter_id, agent_id=agent_id, repo_root=repo_root)
    if wrapper:
        return [wrapper.as_posix()]
    return shlex.split(raw)


def _resume_should_call_arbiter(
    *,
    profile: dict[str, Any],
    relevance: str,
    active_paths: set[str],
    repo_map_paths: set[str],
    candidate_path: str,
    repo_root: Path | None = None,
    adapter_id: str = "",
    agent_id: str = "",
) -> bool:
    if not _resume_entrypoint_arbiter_enabled(adapter_id=adapter_id, agent_id=agent_id):
        return False
    if not _resume_entrypoint_arbiter_command(repo_root=repo_root, adapter_id=adapter_id, agent_id=agent_id):
        return False
    if not candidate_path or candidate_path in active_paths:
        return False
    if relevance == "high_relevance":
        return False
    if bool(profile.get("explicit_continuation")):
        return True
    if relevance in {"medium_relevance", "low_relevance"}:
        return True
    return relevance == "unrelated" and bool(repo_map_paths)


def _normalize_arbiter_relation(value: str) -> str:
    relation = str(value or "").strip().lower()
    if relation in {"continuation", "adjacent", "unrelated"}:
        return relation
    return ""


def _normalize_arbiter_priority(value: str) -> str:
    priority = str(value or "").strip().lower()
    if priority in {"keep", "demote", "ignore"}:
        return priority
    return ""


def _resume_call_entrypoint_arbiter(
    *,
    repo_root: Path,
    request_text: str,
    profile: dict[str, Any],
    handoff: dict[str, Any],
    candidate: dict[str, str],
    heuristic_relevance: str,
    heuristic_signals: list[str],
    repo_map_paths: set[str],
    strategy_paths: set[str],
    active_paths: set[str],
    recent_paths: set[str],
    adapter_id: str,
    agent_id: str,
) -> dict[str, Any]:
    command = _resume_entrypoint_arbiter_command(repo_root=repo_root, adapter_id=adapter_id, agent_id=agent_id)
    if not command:
        return {}
    payload = {
        "version": 1,
        "task": {
            "request_text": request_text,
            "task_category": str(profile.get("task_category") or "unknown"),
            "request_terms": sorted(profile.get("request_terms") if isinstance(profile.get("request_terms"), set) else []),
            "explicit_continuation": bool(profile.get("explicit_continuation")),
        },
        "candidate": {
            "path": str(candidate.get("path") or ""),
            "reason": str(candidate.get("reason") or ""),
            "heuristic_relevance": heuristic_relevance,
            "heuristic_signals": list(heuristic_signals),
            "path_category": _resume_path_category(str(candidate.get("path") or "")),
            "in_repo_map": str(candidate.get("path") or "") in repo_map_paths,
            "in_strategy": str(candidate.get("path") or "") in strategy_paths,
            "in_active_work_state": str(candidate.get("path") or "") in active_paths,
            "in_recent_work_state": str(candidate.get("path") or "") in recent_paths,
        },
        "handoff": {
            "status": str(handoff.get("status") or ""),
            "summary": str(handoff.get("summary") or ""),
            "completed": _clean_string_list(handoff.get("completed"), limit=4),
            "next_steps": _clean_string_list(handoff.get("next_steps"), limit=4),
            "recommended_starting_points": _clean_string_list(handoff.get("recommended_starting_points"), limit=4),
            "tests_observed": _clean_string_list(handoff.get("tests_observed"), limit=4),
        },
        "instruction": {
            "goal": "Decide whether the handoff candidate is a true continuation entrypoint for the current task.",
            "output_schema": {
                "relation": "continuation|adjacent|unrelated",
                "confidence": "0..1 float",
                "recommended_priority": "keep|demote|ignore",
                "reason_short": "short string",
            },
            "rules": [
                "Prefer continuation only when the current task is truly a follow-up to the handoff.",
                "Use adjacent when the area overlaps but the task intent is different.",
                "Use unrelated when the current task should not start from this handoff entrypoint.",
                "Keep answers compact and deterministic.",
            ],
        },
    }
    try:
        completed = subprocess.run(
            command,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            cwd=repo_root,
            timeout=ENTRYPOINT_ARBITER_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if completed.returncode != 0:
        return {}
    try:
        response = json.loads(str(completed.stdout or "").strip() or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(response, dict):
        return {}
    relation = _normalize_arbiter_relation(str(response.get("relation") or ""))
    recommended_priority = _normalize_arbiter_priority(str(response.get("recommended_priority") or ""))
    if not relation or not recommended_priority:
        return {}
    try:
        confidence = float(response.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(confidence, 1.0))
    return {
        "relation": relation,
        "confidence": confidence,
        "recommended_priority": recommended_priority,
        "reason_short": str(response.get("reason_short") or "").strip(),
        "provider": "command",
    }


def _resume_apply_arbiter_decision(relevance: str, signals: list[str], arbiter: dict[str, Any]) -> tuple[str, list[str]]:
    if not arbiter:
        return relevance, signals
    updated = list(signals)
    relation = str(arbiter.get("relation") or "")
    decision = str(arbiter.get("recommended_priority") or "")
    confidence = float(arbiter.get("confidence") or 0.0)
    if confidence < 0.55:
        updated.append("llm_arbiter_low_confidence")
        return relevance, updated
    updated.append(f"llm_arbiter:{decision}")
    updated.append(f"llm_relation:{relation}")
    if decision == "keep":
        if relation == "continuation":
            return "high_relevance", updated
        if relation == "adjacent" and relevance in {"low_relevance", "unrelated"}:
            return "medium_relevance", updated
    if decision == "demote":
        if relation == "unrelated":
            return "unrelated", updated
        if relevance == "high_relevance":
            return "medium_relevance", updated
        return "low_relevance", updated
    if decision == "ignore":
        return "unrelated", updated
    return relevance, updated


def _resume_handoff_relevance(
    entry: dict[str, str],
    *,
    handoff: dict[str, Any],
    profile: dict[str, Any],
    repo_map_paths: set[str],
    strategy_paths: set[str],
    active_paths: set[str],
    recent_paths: set[str],
) -> tuple[str, list[str]]:
    terms = profile.get("request_terms") if isinstance(profile.get("request_terms"), set) else set()
    if not handoff:
        return "low_relevance", []

    path = str(entry.get("path") or "").strip()
    path_terms = _resume_path_terms(path)
    searchable = " ".join(
        [
            path,
            str(entry.get("reason") or ""),
            str(handoff.get("summary") or ""),
            " ".join(_clean_string_list(handoff.get("completed"), limit=4)),
            " ".join(_clean_string_list(handoff.get("next_steps"), limit=4)),
            " ".join(_clean_string_list(handoff.get("recommended_starting_points"), limit=4)),
            " ".join(_clean_string_list(handoff.get("tests_observed"), limit=4)),
        ]
    ).lower()

    overlap_terms = sorted(term for term in terms if term in searchable)
    path_overlap_terms = sorted(term for term in terms if term in path_terms)
    score = 0
    signals: list[str] = []
    if overlap_terms:
        score += min(len(overlap_terms), 3) * 2
        signals.append("handoff_term_overlap")
    if path_overlap_terms:
        score += min(len(path_overlap_terms), 2) * 2
        signals.append("handoff_path_overlap")
    if path in repo_map_paths:
        score += 3
        signals.append("task_driven_repomap")
    if path in strategy_paths:
        score += 2
        signals.append("strategy_overlap")
    if path in active_paths:
        score += 4
        signals.append("active_work_state")
    elif path in recent_paths:
        score += 2
        signals.append("recent_work_state")

    task_category = str(profile.get("task_category") or "unknown")
    path_category = _resume_path_category(path)
    if task_category == "documentation" and path_category == "docs":
        score += 1
    elif task_category == "config" and path_category in {"config", "ci"}:
        score += 1
    elif task_category == "testing" and path_category in {"tests", "source"}:
        score += 1
    elif task_category == "implementation" and path_category in {"source", "tests"}:
        score += 1

    if score >= 7:
        return "high_relevance", signals
    if score >= 4:
        return "medium_relevance", signals
    if score >= 1:
        return "low_relevance", signals
    return "unrelated", signals


def _resume_entry_reason(candidate: dict[str, str], relevance: str, signals: list[str]) -> str:
    reason = str(candidate.get("reason") or "").strip() or "relevant continuity signal"
    if "previous handoff" not in reason.lower():
        return reason
    signal_text = ", ".join(
        signal
        for signal in signals
        if signal in {
            "handoff_term_overlap",
            "active_work_state",
            "task_driven_repomap",
            "llm_arbiter:keep",
            "llm_arbiter:demote",
            "llm_arbiter:ignore",
            "llm_relation:continuation",
            "llm_relation:adjacent",
            "llm_relation:unrelated",
        }
    )
    if relevance == "unrelated":
        suffix = f" [{signal_text}]" if signal_text else ""
        return f"{reason}; demoted for current request (handoff_demoted_unrelated){suffix}"
    if relevance:
        labels = {
            "high_relevance": "high relevance",
            "medium_relevance": "medium relevance",
            "low_relevance": "low relevance",
        }
        reason = f"{reason}; {labels.get(relevance, relevance.replace('_', ' '))}"
    if signal_text:
        reason = f"{reason} [{signal_text}]"
    return reason


def _resume_collect_entry_points(repo_root: Path, context: dict[str, Any], *, limit: int, profile: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str]]:
    warnings: list[str] = []
    ranked = context.get("ranked_items") if isinstance(context.get("ranked_items"), list) else []
    handoff = context.get("handoff") if isinstance(context.get("handoff"), dict) else {}
    active = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    recent = context.get("recent_work_state") if isinstance(context.get("recent_work_state"), dict) else {}
    continuity_brief = context.get("continuity_brief") if isinstance(context.get("continuity_brief"), dict) else {}
    strategy = context.get("procedural_reuse") if isinstance(context.get("procedural_reuse"), dict) else {}
    repo_map_paths = _resume_collect_repo_map_paths(ranked)
    strategy_paths = _resume_collect_strategy_paths(strategy)
    active_paths = _resume_collect_work_state_paths(active)
    recent_paths = _resume_collect_work_state_paths(recent)
    handoff_status = str(handoff.get("status") or "").strip().lower()
    handoff_completed = handoff_status in {"resolved", "completed", "success"}
    request_text = str(context.get("request_text") or "")
    adapter_id = str(context.get("adapter_id") or "")
    agent_id = str(context.get("agent_id") or "")

    candidates: list[dict[str, str]] = []
    for path in _clean_string_list(active.get("active_files"), limit=5):
        candidates.append(_resume_entry(path, "active Work State file"))
    for path in _clean_string_list(handoff.get("recommended_starting_points"), limit=5):
        candidates.append(_resume_entry(path, "previous handoff starting point"))
    for item in ranked:
        if not isinstance(item, dict):
            continue
        reason = str(item.get("kind") or "continuity")
        for path in _clean_string_list(item.get("paths"), limit=3):
            candidates.append(_resume_entry(path, f"{reason}: {_resume_item_text(item)}"))
    for path in _clean_string_list(continuity_brief.get("probable_paths"), limit=8):
        candidates.append(_resume_entry(path, "probable continuity path"))

    live: list[dict[str, str]] = []
    fallback: list[dict[str, str]] = []
    seen: set[str] = set()
    for candidate in candidates:
        path = candidate["path"]
        if not _resume_is_action_path(path) or path in seen:
            continue
        seen.add(path)
        relevance = ""
        signals: list[str] = []
        if "previous handoff" in str(candidate.get("reason") or "").lower():
            relevance, signals = _resume_handoff_relevance(
                candidate,
                handoff=handoff,
                profile=profile,
                repo_map_paths=repo_map_paths,
                strategy_paths=strategy_paths,
                active_paths=active_paths,
                recent_paths=recent_paths,
            )
            if _resume_should_call_arbiter(
                profile=profile,
                relevance=relevance,
                active_paths=active_paths,
                repo_map_paths=repo_map_paths,
                candidate_path=path,
                repo_root=repo_root,
                adapter_id=adapter_id,
                agent_id=agent_id,
            ):
                arbiter = _resume_call_entrypoint_arbiter(
                    repo_root=repo_root,
                    request_text=request_text,
                    profile=profile,
                    handoff=handoff,
                    candidate=candidate,
                    heuristic_relevance=relevance,
                    heuristic_signals=signals,
                    repo_map_paths=repo_map_paths,
                    strategy_paths=strategy_paths,
                    active_paths=active_paths,
                    recent_paths=recent_paths,
                    adapter_id=adapter_id,
                    agent_id=agent_id,
                )
                relevance, signals = _resume_apply_arbiter_decision(relevance, signals, arbiter)
                if arbiter:
                    candidate["arbiter"] = arbiter
            candidate["request_relevance"] = relevance
            candidate["reason"] = _resume_entry_reason(candidate, relevance, signals)
        if _path_exists(repo_root, path):
            if handoff_completed and relevance in {"unrelated", "low_relevance"}:
                fallback.append(candidate)
            else:
                live.append(candidate)
        else:
            if "previous handoff" in candidate["reason"]:
                warnings.append(f"missing_entry_point:{path}")
                continue
            fallback.append(candidate)
        if len(live) >= limit and len(fallback) >= limit:
            break
    return (
        _resume_rank_entries(live, profile=profile, limit=limit, repo_root=repo_root),
        _resume_rank_entries(fallback, profile=profile, limit=limit, repo_root=repo_root),
        _clean_string_list(warnings, limit=5),
    )


def _resume_repo_map_slice(context: dict[str, Any], *, limit: int, profile: dict[str, Any], repo_root: Path | None = None) -> dict[str, list[dict[str, str]]]:
    ranked = context.get("ranked_items") if isinstance(context.get("ranked_items"), list) else []
    repo_items = [item for item in ranked if isinstance(item, dict) and str(item.get("kind") or "") == "repo_map"]
    candidates: list[dict[str, str]] = []
    for item in repo_items[: max(limit * 2, 1)]:
        reason = ", ".join(_clean_string_list(item.get("reasons"), limit=3)) or "RepoMap match"
        for path in _clean_string_list(item.get("paths"), limit=2):
            if not _resume_is_action_path(path):
                continue
            candidates.append(_resume_entry(path, reason))
    rows = _resume_rank_entries(candidates, profile=profile, limit=limit, repo_root=repo_root)
    return {"primary": rows[:1], "secondary": rows[1:], "avoid": []}

def _resume_startup_guard() -> dict[str, Any]:
    return {
        "resume_is_self_contained": True,
        "do_not_read_runtime_files": True,
        "do_not_inspect_aictx_installation": True,
        "allowed_aictx_commands_before_first_task_action": ["resume"],
        "allowed_aictx_commands_after_task_action": ["finalize"],
        "forbidden_normal_flow": [
            "aictx internal execution finalize",
            "direct shell calls to finalize_execution",
        ],
        "forbidden_before_first_task_action": [
            ".aictx/agent_runtime.md",
            ".aictx/**",
            "local/global AICTX installation files",
            "aictx -h",
            "aictx internal",
            "aictx reuse",
            "aictx suggest",
            "aictx next",
            "aictx task",
            "aictx messages",
            "aictx report",
            "aictx reflect",
        ],
        "exceptions": [
            "user explicitly asks for AICTX diagnostics",
            "current task is about AICTX itself",
            "resume output is missing/corrupt/contradictory",
            "finalization/update lifecycle requires it",
        ],
    }


def _resume_first_action(
    *,
    entry_points: list[dict[str, str]],
    fallback_entry_points: list[dict[str, str]],
    repo_map: dict[str, list[dict[str, str]]],
) -> dict[str, str]:
    arbiter_keep = next(
        (
            entry
            for entry in entry_points
            if "previous handoff" in str(entry.get("reason") or "").lower() and "llm_arbiter:keep" in str(entry.get("reason") or "")
        ),
        None,
    )
    if isinstance(arbiter_keep, dict) and _resume_clean_entries([arbiter_keep], limit=1):
        first = arbiter_keep
        return {"type": "open_file", "path": first["path"], "binding": "must_open_first", "reason": first["reason"]}
    candidates: list[dict[str, str]] = []
    candidates.extend(list(repo_map.get("primary") or []))
    candidates.extend(entry_points)
    candidates.extend(list(repo_map.get("secondary") or []))
    candidates.extend(fallback_entry_points)
    cleaned = _resume_clean_entries(candidates, limit=1)
    if cleaned:
        first = cleaned[0]
        return {"type": "open_file", "path": first["path"], "binding": "must_open_first", "reason": first["reason"]}
    return {
        "type": "inspect_entry_points",
        "path": "",
        "binding": "must_inspect_listed_entry_points_only",
        "reason": "No single high-confidence entry point was available; inspect the listed primary entry points.",
    }


def _resume_pytest_project(repo_root: Path) -> bool:
    if (repo_root / "pytest.ini").exists() or (repo_root / "tox.ini").exists():
        return True
    pyproject = repo_root / "pyproject.toml"
    if pyproject.exists():
        try:
            text = pyproject.read_text(encoding="utf-8")
        except OSError:
            return True
        return "pytest" in text or "[tool.pytest" in text
    return (repo_root / "tests").exists()


def _command_looks_like_test(command: str) -> bool:
    lowered = command.lower()
    return any(token in lowered for token in ("pytest", "make test", "tox", "unittest"))


def _select_canonical_test_command(repo_root: Path, context: dict[str, Any]) -> dict[str, str]:
    handoff = context.get("handoff") if isinstance(context.get("handoff"), dict) else {}
    strategy = context.get("procedural_reuse") if isinstance(context.get("procedural_reuse"), dict) else {}
    brief = context.get("continuity_brief") if isinstance(context.get("continuity_brief"), dict) else {}
    for source_name, values in (
        ("previous_successful_command", strategy.get("commands_executed")),
        ("previous_successful_command", strategy.get("related_commands")),
        ("previous_successful_command", handoff.get("tests_observed")),
        ("previous_successful_command", brief.get("commands")),
        ("previous_successful_command", brief.get("tests")),
    ):
        for command in _clean_string_list(values, limit=5):
            if _command_looks_like_test(command):
                return {
                    "command": command,
                    "source": source_name,
                    "policy": "Do not try alternative test commands unless this command fails.",
                }
    if (repo_root / "Makefile").exists():
        return {"command": "make test", "source": "makefile", "policy": "Do not try alternative test commands unless this command fails."}
    if _resume_pytest_project(repo_root):
        if (repo_root / ".venv/bin/python").exists():
            return {
                "command": ".venv/bin/python -m pytest -q",
                "source": "project_convention",
                "policy": "Do not try alternative test commands unless this command fails.",
            }
        return {
            "command": "python -m pytest -q",
            "source": "project_convention",
            "policy": "Do not try alternative test commands unless this command fails.",
        }
    return {"command": "pytest -q", "source": "fallback", "policy": "Do not try alternative test commands unless this command fails."}


def _resume_all_contract_paths(
    *,
    first_action: dict[str, str],
    entry_points: list[dict[str, str]],
    fallback_entry_points: list[dict[str, str]],
    repo_map: dict[str, list[dict[str, str]]],
) -> list[str]:
    paths: list[str] = []
    if first_action.get("path"):
        paths.append(str(first_action.get("path") or ""))
    for entry in entry_points + list(repo_map.get("primary") or []) + list(repo_map.get("secondary") or []) + fallback_entry_points:
        if isinstance(entry, dict):
            paths.append(str(entry.get("path") or ""))
    return _clean_string_list(paths, limit=12)


def _infer_edit_scope(
    repo_root: Path,
    *,
    first_action: dict[str, str],
    entry_points: list[dict[str, str]],
    fallback_entry_points: list[dict[str, str]],
    repo_map: dict[str, list[dict[str, str]]],
) -> dict[str, list[str]]:
    primary = _clean_string_list([first_action.get("path")] if first_action.get("path") else [], limit=3)
    all_paths = _resume_all_contract_paths(
        first_action=first_action,
        entry_points=entry_points,
        fallback_entry_points=fallback_entry_points,
        repo_map=repo_map,
    )
    secondary = [path for path in all_paths if path not in set(primary) and _resume_path_category(path) in {"source", "tests", "docs", "config", "ci"}]
    avoid = ["README.md", "docs/**", "examples/**"]
    if primary and primary[0] == "README.md":
        avoid.remove("README.md")
    if primary and _resume_path_category(primary[0]) == "docs":
        avoid = [item for item in avoid if item != "docs/**"]
    for candidate in ("summary/**", "src/**/summary.py"):
        if not any(fnmatch.fnmatch(path, candidate) for path in primary + secondary):
            avoid.append(candidate)
    return {
        "primary": primary,
        "secondary_if_needed": _clean_string_list(secondary, limit=4),
        "avoid": _clean_string_list(avoid, limit=6),
    }


def _resume_forbidden_before_first_edit(first_action: dict[str, str]) -> list[str]:
    forbidden = [
        "git status for orientation",
        "git diff for orientation",
        "ls",
        "find",
        "repo-wide grep",
        "read README.md",
        "read docs/**",
        "read examples/**",
        "read Makefile",
        "read pyproject.toml",
        "manual Python probes",
        "test command before first edit",
        "alternative test command discovery",
        "inspect .aictx/**",
        "inspect local/global AICTX installation files",
    ]
    path = str(first_action.get("path") or "")
    if path == "README.md":
        forbidden.remove("read README.md")
    if _resume_path_category(path) == "docs":
        forbidden = [item for item in forbidden if item != "read docs/**"]
    return forbidden


def _resume_entry_overlap(entry: dict[str, str], terms: set[str]) -> int:
    searchable = " ".join(
        [
            str(entry.get("path") or ""),
            str(entry.get("path") or "").replace("/", " ").replace("_", " ").replace("-", " "),
            str(entry.get("reason") or ""),
        ]
    ).lower()
    return sum(1 for term in terms if term in searchable)


def _resume_continuity_match(
    *,
    context: dict[str, Any],
    task_state: dict[str, str],
    profile: dict[str, Any],
    first_action: dict[str, str],
    entry_points: list[dict[str, str]],
    repo_map: dict[str, list[dict[str, str]]],
    broken: list[str],
) -> dict[str, Any]:
    terms = profile.get("request_terms") if isinstance(profile.get("request_terms"), set) else set()
    active = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    recent = context.get("recent_work_state") if isinstance(context.get("recent_work_state"), dict) else {}
    handoff = context.get("handoff") if isinstance(context.get("handoff"), dict) else {}
    strategy = context.get("procedural_reuse") if isinstance(context.get("procedural_reuse"), dict) else {}
    score = 0
    signals: list[str] = []

    if active:
        score += 6
        signals.append("active_work_state")
    if str(recent.get("status") or "").strip().lower() in {"blocked", "paused"}:
        score += 4
        signals.append("recent_work_state_blocked_or_paused")
    if bool(profile.get("explicit_continuation")) and (handoff or entry_points):
        score += 2
        signals.append("explicit_continuation_request")

    first_overlap = _resume_entry_overlap(first_action, terms)
    if first_overlap >= 2:
        score += 4
        signals.append("first_action_term_overlap")
    elif first_overlap == 1:
        score += 2
        signals.append("first_action_partial_overlap")

    first_reason = str(first_action.get("reason") or "").lower()
    if "active work state" in first_reason:
        score += 3
        signals.append("first_action_from_active_work_state")
    elif "previous handoff" in first_reason:
        score += 2
        signals.append("first_action_from_handoff")
        if "handoff_term_overlap" in first_reason:
            score += 1
            signals.append("handoff_term_overlap")
    if "handoff_demoted_unrelated" in first_reason:
        score -= 2
        signals.append("handoff_demoted_unrelated")
    if "task_driven_repomap" in first_reason:
        score += 1
        signals.append("task_driven_repomap")

    category = str(profile.get("task_category") or "")
    first_category = _resume_path_category(str(first_action.get("path") or ""))
    if category == "testing" and first_category == "tests" and first_overlap >= 1:
        score += 2
        signals.append("testing_task_test_entrypoint")

    repo_entries = list(repo_map.get("primary") or []) + list(repo_map.get("secondary") or [])
    if any(_resume_entry_overlap(entry, terms) > 0 for entry in repo_entries):
        score += 2
        signals.append("repomap_term_overlap")
    elif repo_entries:
        score += 1
        signals.append("repomap_candidate")

    if strategy and strategy_reuse_confidence(strategy) == "high":
        score += 3
        signals.append("high_confidence_strategy_reuse")

    handoff_status = str(handoff.get("status") or "resolved").strip().lower() if handoff else ""
    has_overlap = first_overlap > 0 or any(_resume_entry_overlap(entry, terms) > 0 for entry in entry_points + repo_entries)
    if task_state.get("status") == "completed" and handoff_status in {"resolved", "completed", "success"} and not has_overlap:
        score -= 4
        signals.append("completed_handoff_without_task_overlap")
    if broken:
        score -= 2
        signals.append("missing_entry_points")

    if score >= 7:
        level = "high"
        strength = "strict"
    elif score >= 3:
        level = "medium"
        strength = "soft"
    else:
        level = "low"
        strength = "exploratory"
    reason = f"score={score}; " + (", ".join(signals) if signals else "no strong continuity signal")
    return {
        "level": level,
        "contract_strength": strength,
        "score": score,
        "reason": reason,
        "signals": signals,
    }


def _build_execution_contract(
    repo_root: Path,
    *,
    task_goal: str,
    context: dict[str, Any],
    continuity_match: dict[str, Any],
    first_action: dict[str, str],
    entry_points: list[dict[str, str]],
    fallback_entry_points: list[dict[str, str]],
    repo_map: dict[str, list[dict[str, str]]],
    structural_entry_points: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    strength = str(continuity_match.get("contract_strength") or "soft")
    first = dict(first_action)
    if strength == "exploratory":
        first = {
            "type": "inspect_entry_points",
            "path": "",
            "binding": "must_inspect_listed_entry_points_only",
            "reason": "Continuity match was low; use task-driven minimal discovery instead of binding to prior files.",
        }
        edit_scope = {
            "primary": [],
            "secondary_if_needed": [],
            "avoid": [".aictx/**", "local/global AICTX installation files"],
        }
        first_action_policy = {
            "must_follow": False,
            "if_uncertain": "Perform minimal task-driven discovery; do not bind to previous-task files.",
            "allowed_before_first_edit": [
                "minimal_task_driven_discovery",
                "open:fallback_entry_points_only_if_task_relevant",
            ],
        }
    else:
        edit_scope = _infer_edit_scope(
            repo_root,
            first_action=first,
            entry_points=entry_points,
            fallback_entry_points=fallback_entry_points,
            repo_map=repo_map,
        )
        first_action_policy = {
            "must_follow": strength == "strict",
            "if_uncertain": (
                "Inspect only fallback_entry_points; do not perform repo-wide orientation."
                if strength == "strict"
                else "Open first_action first; if it does not match the task, inspect fallback_entry_points only."
            ),
            "allowed_before_first_edit": [
                "open:first_action.path",
                "open:paired_source_or_test_if_needed",
                "open:fallback_entry_points_only_if_first_action_is_missing_or_invalid",
            ],
        }
    if first.get("type") == "open_file" and first.get("path"):
        first["binding"] = "must_open_first"
    else:
        first["binding"] = "must_inspect_listed_entry_points_only"
        first.setdefault("type", "inspect_entry_points")
        first.setdefault("path", "")
        first.setdefault("reason", "No single high-confidence entry point was available.")
    forbidden = (
        ["inspect .aictx/**", "inspect local/global AICTX installation files"]
        if strength == "exploratory"
        else _resume_forbidden_before_first_edit(first)
    )
    expected_first_files = _clean_string_list(
        [str(item.get("path") or "") for item in structural_entry_points or [] if isinstance(item, dict)],
        limit=3,
    )
    contract = {
        "mode": "closed_loop",
        "task_goal": task_goal,
        "continuity_match": continuity_match,
        "contract_strength": strength,
        "first_action": first,
        "first_action_policy": first_action_policy,
        "forbidden_before_first_edit": forbidden,
        "edit_scope": edit_scope,
        "test_command": _select_canonical_test_command(repo_root, context),
        "finalize_command": 'aictx finalize --repo . --status success|failure --summary "<what changed and what passed>" --json',
    }
    if expected_first_files:
        contract["expected_first_files"] = expected_first_files
        contract["expected_first_files_source"] = "repo_map"
    return contract


def _build_contract_checks(contract: dict[str, Any]) -> dict[str, Any]:
    test_command = contract.get("test_command") if isinstance(contract.get("test_command"), dict) else {}
    return {
        "expected_first_action": "open:first_action.path",
        "expected_test_command": str(test_command.get("command") or ""),
        "expected_final_command": "aictx finalize",
        "violations_to_report": [
            "repo_wide_orientation_before_first_edit",
            "git_status_before_first_edit",
            "git_diff_before_first_edit",
            "ls_or_find_before_first_edit",
            "read_docs_before_first_edit",
            "read_examples_before_first_edit",
            "manual_probe_before_first_edit",
            "alternative_test_command_before_canonical_test",
            "missing_finalize",
        ],
    }


def _resume_task_state(repo_root: Path, context: dict[str, Any], request_text: str, entry_points: list[dict[str, str]], broken: list[str]) -> dict[str, str]:
    active = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    recent = context.get("recent_work_state") if isinstance(context.get("recent_work_state"), dict) else {}
    handoff = context.get("handoff") if isinstance(context.get("handoff"), dict) else {}
    ranked = context.get("ranked_items") if isinstance(context.get("ranked_items"), list) else []

    status = "unknown"
    reason = "No active Work State or handoff status available."
    strongest_gap = active.get("strongest_contract_gap") if isinstance(active.get("strongest_contract_gap"), dict) else recent.get("strongest_contract_gap") if isinstance(recent.get("strongest_contract_gap"), dict) else {}
    if active:
        status = "active"
        reason = "Active Work State is present."
    elif str(recent.get("status") or "").strip() in {"blocked", "paused"}:
        status = "blocked"
        reason = f"Recent Work State is {recent.get('status')}."
    elif handoff:
        handoff_status = str(handoff.get("status") or "resolved").strip().lower()
        if handoff_status in {"resolved", "completed", "success"}:
            status = "completed"
            reason = "Previous handoff is completed; use as background."
        elif handoff_status in {"failed", "unresolved", "blocked"}:
            status = "blocked"
            reason = f"Previous handoff status is {handoff_status}."
        else:
            status = "unknown"
            reason = f"Previous handoff status is {handoff_status or 'unknown'}."

    confidence = "low"
    if active and (active.get("next_action") or entry_points):
        confidence = "high"
    elif entry_points or ranked:
        confidence = "medium"
    if broken:
        confidence = "low" if not entry_points else "medium"
        reason += " Some prior entry points are missing."
    if strongest_gap:
        severity = str(strongest_gap.get("severity") or "info")
        reason += f" Strongest carried contract gap is {severity}."
    if request_text and status == "completed":
        confidence = "medium" if entry_points or ranked else "low"
        reason += " Current request wins over completed prior work."
    if active and entry_points and not _path_exists(repo_root, str(entry_points[0].get("path") or "")):
        confidence = "medium"
    return {"status": status, "confidence": confidence, "reason": reason.strip()}


def _resume_strategy_text(strategy: dict[str, Any]) -> str:
    if not strategy:
        return "None relevant"
    confidence = strategy_reuse_confidence(strategy)
    reason = str(strategy.get("selection_reason") or "").strip()
    points = _resume_clean_entries(
        [_resume_entry(path, "strategy path") for path in (
            _clean_string_list(strategy.get("entry_points"), limit=4)
            + _clean_string_list(strategy.get("files_used"), limit=4)
            + _clean_string_list(strategy.get("tests_executed"), limit=4)
        )],
        limit=3,
    )
    starting = ", ".join(entry["path"] for entry in points)
    if starting:
        return f"Start from {starting}; matched prior successful work ({confidence} confidence: {reason or 'strategy reuse'})."
    return f"Reuse confidence {confidence}. {reason or 'Prior successful strategy matched.'}".strip()


def _resume_structural_context(repo_root: Path, structural_entry_points: list[dict[str, Any]]) -> dict[str, Any]:
    enabled = False
    status: dict[str, Any] = {}
    try:
        enabled = is_repomap_enabled(repo_root)
        status = build_repo_map_report(repo_root)
    except Exception:
        enabled = False
        status = {}
    count = len(structural_entry_points)
    return {
        "enabled": bool(enabled),
        "available": bool(status.get("query_available") or count),
        "provider_available": bool(status.get("provider_available")),
        "index_available": bool(status.get("index_available") or count),
        "query_available": bool(status.get("query_available") or count),
        "refresh_available": bool(status.get("refresh_available")),
        "last_refresh_status": str(status.get("last_refresh_status") or "never"),
        "files_indexed": int(status.get("files_indexed") or 0),
        "symbols_indexed": int(status.get("symbols_indexed") or 0),
        "used": bool(count),
        "source": "repo_map",
        "entry_point_count": count,
    }


def _render_structural_entry_points(entries: list[dict[str, Any]], *, full: bool = False) -> list[str]:
    if not entries:
        return []
    lines = ["", "Structural entry points"]
    for item in entries[: (8 if full else 5)]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        lines.append(f"- {path}")
        symbols = _clean_string_list(item.get("symbols"), limit=5)
        reasons = _clean_string_list(item.get("reasons"), limit=5)
        if symbols:
            lines.append(f"  symbols: {', '.join(symbols)}")
        if reasons:
            lines.append(f"  reasons: {', '.join(reasons)}")
    return lines


def _compact_brief_resume_payload(payload: dict[str, Any]) -> dict[str, Any]:
    contract = payload.get("execution_contract") if isinstance(payload.get("execution_contract"), dict) else {}
    handoff = payload.get("capsule") if isinstance(payload.get("capsule"), dict) else {}
    quality = payload.get("continuity_quality") if isinstance(payload.get("continuity_quality"), dict) else {}
    issues = quality.get("issues") if isinstance(quality.get("issues"), list) else []
    decisions = _clean_string_list(handoff.get("decisions"), limit=3)
    brief_contract = {
        "contract_strength": str(contract.get("contract_strength") or ""),
        "first_action": contract.get("first_action") if isinstance(contract.get("first_action"), dict) else {},
        "edit_scope": contract.get("edit_scope") if isinstance(contract.get("edit_scope"), dict) else {},
        "validation_policy": contract.get("validation_policy") if isinstance(contract.get("validation_policy"), dict) else {},
    }
    return {
        "schema_version": str(payload.get("schema_version") or "1.0"),
        "generated_at": str(payload.get("generated_at") or ""),
        "mode": "brief",
        "failures": _clean_string_list(handoff.get("failures"), limit=2),
        "repo": str(payload.get("repo") or ""),
        "request": str(payload.get("request") or ""),
        "active_task": payload.get("active_task") if isinstance(payload.get("active_task"), dict) else {},
        "handoff": {
            "summary": str(handoff.get("last_progress") or handoff.get("resuming") or "")[:240],
            "next_steps": _clean_string_list([handoff.get("next_action")], limit=1),
        },
        "startup_banner_text": str(payload.get("startup_banner_text") or ""),
        "startup_banner_render_payload": payload.get("startup_banner_render_payload") if isinstance(payload.get("startup_banner_render_payload"), dict) else {},
        "startup_banner_policy": payload.get("startup_banner_policy") if isinstance(payload.get("startup_banner_policy"), dict) else {},
        "communication_policy": payload.get("communication_policy") if isinstance(payload.get("communication_policy"), dict) else {},
        "execution_contract": brief_contract,
        "runner_contract": payload.get("runner_contract") if isinstance(payload.get("runner_contract"), dict) else {},
        "guard_triggers": payload.get("guard_triggers") if isinstance(payload.get("guard_triggers"), list) else [],
        "carryover_gaps": [gap for gap in payload.get("carryover_gaps", []) if isinstance(gap, dict)][:5] if isinstance(payload.get("carryover_gaps"), list) else [],
        "discarded_hypotheses": [item for item in payload.get("discarded_hypotheses", []) if isinstance(item, dict)][:1] if isinstance(payload.get("discarded_hypotheses"), list) else [],
        "strategy_hint": payload.get("strategy_hint") if isinstance(payload.get("strategy_hint"), dict) else {},
        "lifecycle_gaps": [gap for gap in payload.get("lifecycle_gaps", []) if isinstance(gap, dict)][:5] if isinstance(payload.get("lifecycle_gaps"), list) else [],
        "decisions": decisions,
        "continuity_quality": {
            "score": quality.get("score", 0),
            "status": str(quality.get("status") or ""),
            "issue_codes": _clean_string_list([item.get("code") for item in issues if isinstance(item, dict)], limit=8),
        },
        "written_files": payload.get("written_files") if isinstance(payload.get("written_files"), dict) else {},
        "contract_ref": payload.get("contract_ref") if isinstance(payload.get("contract_ref"), dict) else {},
    }


def _render_resume_capsule_markdown(payload: dict[str, Any], *, full: bool = False) -> str:
    capsule = payload.get("capsule") if isinstance(payload.get("capsule"), dict) else {}
    task_state = payload.get("task_state") if isinstance(payload.get("task_state"), dict) else {}
    sources = payload.get("sources") if isinstance(payload.get("sources"), dict) else {}
    written = payload.get("written_files") if isinstance(payload.get("written_files"), dict) else {}
    continuity_view = payload.get("continuity_view") if isinstance(payload.get("continuity_view"), dict) else {}
    contract = payload.get("execution_contract") if isinstance(payload.get("execution_contract"), dict) else {}
    previous_contract = payload.get("previous_contract_result") if isinstance(payload.get("previous_contract_result"), dict) else {}
    first_action = capsule.get("first_action") if isinstance(capsule.get("first_action"), dict) else {}
    startup_banner_text = str(payload.get("startup_banner_text") or "").strip()
    lines = [
        "AICTX continuity capsule",
    ]
    runner_contract = payload.get("runner_contract") if isinstance(payload.get("runner_contract"), dict) else {}
    guard_triggers = payload.get("guard_triggers") if isinstance(payload.get("guard_triggers"), list) else []
    if runner_contract:
        lines.extend(
            [
                "",
                "Runner contract",
                "- AICTX required.",
                "- Prefer MCP tools; use CLI fallback if unavailable.",
                "- Verify MCP tools once per session.",
            ]
        )
    if guard_triggers:
        lines.extend(["", "Guard triggers"])
        for trigger in guard_triggers[:5]:
            if isinstance(trigger, dict):
                lines.append(f"- {trigger.get('condition')} -> {trigger.get('tool')}")
    if contract:
        contract_first = contract.get("first_action") if isinstance(contract.get("first_action"), dict) else {}
        continuity_match = contract.get("continuity_match") if isinstance(contract.get("continuity_match"), dict) else {}
        edit_scope = contract.get("edit_scope") if isinstance(contract.get("edit_scope"), dict) else {}
        test_command = contract.get("test_command") if isinstance(contract.get("test_command"), dict) else {}
        primary = ", ".join(_clean_string_list(edit_scope.get("primary"), limit=4)) or "None"
        secondary = ", ".join(_clean_string_list(edit_scope.get("secondary_if_needed"), limit=4)) or "None"
        avoid = ", ".join(_clean_string_list(edit_scope.get("avoid"), limit=6)) or "None"
        action_path = str(contract_first.get("path") or "").strip()
        finalize_command = str(
            contract.get("finalize_command")
            or 'aictx finalize --repo . --status success|failure --summary "<what changed and what passed>" --json'
        )
        if action_path:
            action_line = action_path
        else:
            action_line = "listed entry_points/fallback_entry_points only"
        lines.extend([
            "",
            "Execution contract",
            f"Continuity match: {continuity_match.get('level') or 'unknown'}",
            f"Contract strength: {contract.get('contract_strength') or continuity_match.get('contract_strength') or 'unknown'}",
            "Contract modes: strict=binding, soft=guided with fallback, exploratory=guardrails plus minimal task-driven discovery.",
            f"1. Open first action: {action_line}",
            "2. Do not perform repo-wide orientation before first edit.",
            "   Safety checks are allowed: git status for safety, and git diff to protect user changes on scoped files.",
            "   Do not use git status/git diff for orientation, or run ls/find, README/examples/docs reads, manual probes, or alternative test discovery unless explicitly allowed by this contract.",
            "   If continuity match is low, perform minimal task-driven discovery instead of binding to prior files.",
            f"3. Edit scope: Primary: {primary}; Secondary if needed: {secondary}; Avoid: {avoid}",
            f"4. Validate with: {test_command.get('command') or 'pytest -q'}",
            "   Do not try alternatives unless it fails.",
            f"5. Finalize with: {finalize_command}",
        ])
        previous_summary = str(previous_contract.get("compact_summary") or "").strip()
        if previous_summary and str(previous_contract.get("status") or "") != "unknown":
            lines.append(f"Previous contract: {previous_summary.removeprefix('Contract: ').strip()}")
    lines.extend([
        "",
        "Startup rule",
        "This capsule is the operational brief for this task.",
        "Do not read `.aictx/agent_runtime.md` during normal startup.",
        "Do not inspect `.aictx/**`.",
        "Do not inspect local/global AICTX installation files.",
        "Do not inspect AICTX source unless the current user task is about AICTX itself.",
        "Run no further AICTX discovery commands before opening the first action target.",
        'After completing the task, use `aictx finalize --repo . --status success|failure --summary "<what happened>" --json`.',
        "",
        "First action",
    ])
    if first_action:
        action_type = str(first_action.get("type") or "inspect_entry_points")
        action_path = str(first_action.get("path") or "").strip()
        if action_type == "open_file" and action_path:
            lines.append(f"Open {action_path}.")
        elif action_type == "follow_current_request":
            lines.append("Follow the current user request.")
        elif action_type == "ask_clarification":
            lines.append("Ask the user for clarification.")
        else:
            lines.append("Inspect the listed primary entry points.")
        lines.extend(["", "Reason", str(first_action.get("reason") or "No reason provided.")])
    else:
        lines.extend(["Inspect the listed primary entry points.", "", "Reason", "No first action was provided."])
    lines.extend([
        "",
        "Current request",
        str(capsule.get("current_request") or "None provided"),
        "",
        "Startup banner to render",
    ])
    if startup_banner_text:
        lines.extend(startup_banner_text.splitlines())
    else:
        lines.append("- None")
    lines.extend([
        "",
        "Task state",
        f"status: {task_state.get('status', 'unknown')}",
        f"confidence: {task_state.get('confidence', 'low')}",
        f"reason: {task_state.get('reason', 'unknown')}",
    ])
    quality = payload.get("continuity_quality") if isinstance(payload.get("continuity_quality"), dict) else {}
    if quality and (full or str(quality.get("status") or "ok") != "ok"):
        lines.extend([
            "",
            "Continuity quality",
            f"score: {quality.get('score', 0)}/100",
            f"status: {quality.get('status', 'unknown')}",
        ])
        visible_issues = [
            item for item in quality.get("issues", [])
            if isinstance(item, dict) and str(item.get("severity") or "info") in {"warning", "error"}
        ]
        for item in visible_issues[:3]:
            lines.append(f"- {item.get('summary')}: {item.get('reason') or item.get('recommendation') or item.get('code')}")
    lines.extend([
        "",
        "Resuming",
        str(capsule.get("resuming") or "No active continuation selected."),
        "",
        "Last progress",
        str(capsule.get("last_progress") or "None available"),
        "",
        "Next action",
        str(capsule.get("next_action") or "Use the current request and entry points below."),
        "",
        "Entry points",
    ])
    entry_points = list(capsule.get("entry_points") or []) + list(capsule.get("fallback_entry_points") or [])
    if entry_points:
        for index, item in enumerate(entry_points[: (8 if full else 5)], start=1):
            if isinstance(item, dict):
                lines.append(f"{index}. {item.get('path')} — {item.get('reason')}")
    else:
        lines.append("- None identified")

    repo_map = capsule.get("repo_map") if isinstance(capsule.get("repo_map"), dict) else {}
    lines.extend(["", "Relevant RepoMap"])
    repo_rows = list(repo_map.get("primary") or []) + list(repo_map.get("secondary") or [])
    if repo_rows:
        for item in repo_rows[: (8 if full else 4)]:
            if isinstance(item, dict):
                lines.append(f"- {item.get('path')}: {item.get('reason')}")
    else:
        lines.append("- None relevant")

    lines.extend(_render_structural_entry_points(payload.get("structural_entry_points") if isinstance(payload.get("structural_entry_points"), list) else [], full=full))

    for title, key in (
        ("Already validated", "validated"),
        ("Relevant failures", "failures"),
        ("Relevant decisions", "decisions"),
    ):
        lines.extend(["", title])
        values = _clean_string_list(capsule.get(key), limit=(8 if full else 3))
        lines.extend([f"- {item}" for item in values] if values else ["- None relevant"])

    lines.extend(["", "Strategy", str(capsule.get("strategy") or "None relevant"), "", "Avoid"])
    for item in _clean_string_list(capsule.get("avoid"), limit=(10 if full else 6)):
        lines.append(f"- {item}")

    lines.extend(["", "Continuity View"])
    view_path = str(continuity_view.get("markdown_path") or CONTINUITY_VIEW_MARKDOWN_PATH.as_posix())
    if continuity_view.get("exists"):
        lines.append(f"- Before making changes, inspect: {view_path}")
    else:
        lines.append(f"- Not generated yet. Run `aictx view` to create: {view_path}")

    lines.extend(["", "Source index"])
    source_lines = [
        ("Full capsule", written.get("markdown")),
        ("Structured capsule", written.get("json")),
        ("Handoff", sources.get("handoff")),
        ("Last summary", sources.get("last_execution_summary")),
        ("Work state", sources.get("work_state")),
        ("RepoMap", sources.get("repo_map")),
    ]
    for label, value in source_lines:
        if value:
            lines.append(f"- {label}: {value}")
    warnings = _clean_string_list(payload.get("warnings"), limit=8)
    if warnings:
        lines.extend(["", "Warnings"])
        lines.extend([f"- {warning}" for warning in warnings])
    return "\n".join(lines).rstrip() + "\n"


def _resume_with_budget(payload: dict[str, Any], *, full: bool, max_chars: int) -> tuple[str, dict[str, Any]]:
    rendered = _render_resume_capsule_markdown(payload, full=full)
    if full or len(rendered) <= max_chars:
        return rendered, payload
    compact = json.loads(json.dumps(payload))
    capsule = compact.get("capsule") if isinstance(compact.get("capsule"), dict) else {}
    capsule["validated"] = _clean_string_list(capsule.get("validated"), limit=2)
    capsule["failures"] = _clean_string_list(capsule.get("failures"), limit=2)
    capsule["decisions"] = _clean_string_list(capsule.get("decisions"), limit=2)
    capsule["fallback_entry_points"] = list(capsule.get("fallback_entry_points") or [])[:1]
    compact.setdefault("warnings", []).append("budget_trimmed")
    rendered = _render_resume_capsule_markdown(compact, full=False)
    return rendered[:max_chars].rstrip() + "\n", compact


def build_resume_capsule(
    repo_root: Path,
    request_text: str = "",
    *,
    full: bool = False,
    brief: bool = False,
    task_type: str = "",
    agent_id: str = "",
    adapter_id: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    repo_root = Path(repo_root).expanduser().resolve()
    request = str(request_text or "").strip()
    session_identity = touch_session_identity(
        repo_root,
        agent_id=agent_id,
        adapter_id=adapter_id or agent_id,
        session_id=session_id,
    )
    context = load_continuity_context(
        repo_root,
        session_identity=session_identity,
        request_text=request,
        task_type=task_type,
        max_decisions=8 if full else 5,
        max_failures=8 if full else 5,
        request_sensitive_banner=True,
    )
    context["agent_id"] = str(agent_id or "")
    context["adapter_id"] = str(adapter_id or agent_id or "")
    limit = 8 if full else 4
    profile = _resume_task_profile(request)
    # A stalled task is urgent only within its own scope. In particular,
    # recency and a suggested path are correlated, not two relevance votes.
    previous = context.get("active_work_state") or context.get("recent_work_state") or {}
    prior = context.get("handoff") or {}
    terms = profile["request_terms"] - {"add", "fix", "update", "change", "implement", "support", "test", "tests", "src"}
    prior_terms = _resume_request_terms(" ".join(str(item or "") for item in (
        previous.get("goal"), previous.get("active_files"), prior.get("summary"),
        prior.get("recommended_starting_points"),
    )))
    stalled = previous.get("status") in {"paused", "blocked"} or prior.get("status") in {"failed", "blocked", "unresolved"}
    unrelated = (stalled and terms and not terms.intersection(prior_terms)
                 and not profile["explicit_continuation"] and "continue" not in terms and "resume" not in terms)
    if unrelated:
        context = dict(context, recent_work_state={}, active_work_state={}, handoff={},
                       continuity_brief={}, procedural_reuse={}, failures=[], ranked_items=[])
    entry_points, fallback_entry_points, entry_warnings = _resume_collect_entry_points(repo_root, context, limit=limit, profile=profile)
    repo_map = _resume_repo_map_slice(context, limit=limit, profile=profile, repo_root=repo_root)
    structural_entry_points = build_structural_entry_points(
        repo_root,
        request,
        files=[str(item.get("path") or "") for item in entry_points + fallback_entry_points if isinstance(item, dict)],
        limit=5,
    )
    structural_context = _resume_structural_context(repo_root, structural_entry_points)
    task_state = _resume_task_state(repo_root, context, request, entry_points, entry_warnings)

    active = context.get("active_work_state") if isinstance(context.get("active_work_state"), dict) else {}
    recent = context.get("recent_work_state") if isinstance(context.get("recent_work_state"), dict) else {}
    handoff = context.get("handoff") if isinstance(context.get("handoff"), dict) else {}
    continuity_brief = context.get("continuity_brief") if isinstance(context.get("continuity_brief"), dict) else {}
    strategy = context.get("procedural_reuse") if isinstance(context.get("procedural_reuse"), dict) else {}

    if active:
        resuming = str(active.get("goal") or active.get("task_id") or "active Work State").strip()
    elif task_state["status"] == "completed":
        resuming = "Previous task is completed; treat continuity as background for the current request."
    elif recent:
        resuming = str(recent.get("goal") or recent.get("task_id") or "recent paused/blocked Work State").strip()
    else:
        resuming = str(handoff.get("summary") or "No active previous task detected.").strip()

    last_progress = "; ".join(_clean_string_list(handoff.get("completed"), limit=3)) or str(handoff.get("summary") or "").strip()
    next_action = str(active.get("next_action") or recent.get("next_action") or "").strip()
    if not next_action and not (task_state["status"] == "completed" and request):
        next_action = _clean_string_list(handoff.get("next_steps"), limit=1)[0] if _clean_string_list(handoff.get("next_steps"), limit=1) else ""
    if not next_action and task_state["status"] == "completed" and request and entry_points:
        next_action = f"Use current request; start from {entry_points[0]['path']}"
    if not next_action and not (task_state["status"] == "completed" and request):
        where = _clean_string_list(continuity_brief.get("where_to_continue"), limit=1)
        next_action = where[0] if where and _resume_is_action_path(where[0]) else ""
    if not next_action and task_state["status"] == "completed" and request:
        next_action = "Use the current request; previous task is background."
    first_action = _resume_first_action(entry_points=entry_points, fallback_entry_points=fallback_entry_points, repo_map=repo_map)
    continuity_match = _resume_continuity_match(
        context=context,
        task_state=task_state,
        profile=profile,
        first_action=first_action,
        entry_points=entry_points,
        repo_map=repo_map,
        broken=entry_warnings,
    )
    if unrelated or (continuity_match["level"] == "low" and
                     "handoff_demoted_unrelated" in continuity_match["signals"]):
        first_action = _resume_first_action(entry_points=[], fallback_entry_points=[], repo_map={})
        fallback_entry_points = [] if unrelated else fallback_entry_points
        entry_points = []
    if unrelated:
        continuity_match = {"level": "low", "score": 0, "contract_strength": "exploratory",
                            "signals": ["unrelated_stalled_task"], "reason": "No shared task terms"}
    previous_contract_result = compact_previous_contract_result(repo_root)
    execution_contract = _build_execution_contract(
        repo_root,
        task_goal=request,
        context=context,
        continuity_match=continuity_match,
        first_action=first_action,
        entry_points=entry_points,
        fallback_entry_points=fallback_entry_points,
        repo_map=repo_map,
        structural_entry_points=structural_entry_points,
    )
    validation_policy = build_validation_policy(task_type, str(execution_contract.get("contract_strength") or ""))
    execution_contract["validation_policy"] = validation_policy
    runner_contract = build_runner_contract(agent_id=agent_id, adapter_id=adapter_id or agent_id)
    guard_triggers = build_guard_triggers(execution_contract, task_type=task_type)

    validated = _clean_string_list(
        list(active.get("verified", []) or [])
        + list(recent.get("verified", []) or []),
        limit=8 if full else 3,
    )
    failures = []
    for failure in context.get("failures", []) if isinstance(context.get("failures"), list) else []:
        if isinstance(failure, dict):
            text = str(failure.get("error_text") or failure.get("signature") or failure.get("failure_signature") or failure.get("failure_id") or "").strip()
            if text:
                failures.append(text)
    decisions = []
    for decision in context.get("decisions", []) if isinstance(context.get("decisions"), list) else []:
        if isinstance(decision, dict):
            text = str(decision.get("decision") or "").strip()
            if text:
                decisions.append(text)
    avoid = [
        "Do not inspect `.aictx/` during normal task execution.",
        "Do not run exploratory AICTX commands.",
        "Do not run `aictx internal` during normal task startup.",
        "Do not run `aictx -h`, `aictx reuse`, `aictx suggest`, `aictx next`, `aictx task`, `aictx messages`, or `aictx report` during normal task startup.",
    ]
    avoid.extend(f"Do not rely on missing prior entry point: {item.split(':', 1)[-1]}" for item in entry_warnings)

    sources = {
        "handoff": _resume_source(HANDOFF_PATH, repo_root),
        "last_execution_summary": _resume_source(LAST_EXECUTION_SUMMARY_PATH, repo_root),
        "work_state": ".aictx/tasks/active.json" if active else "",
        "repo_map": _resume_source(Path(".aictx/repo_map/index.json"), repo_root),
        "startup_banner": "load_continuity_context.startup_banner_text",
        "final_summary": "finalize_execution.agent_summary_text",
    }
    session = context.get("session") if isinstance(context.get("session"), dict) else {}
    session_key = str(session.get("session_id") or "")
    banner_already_shown = bool(session_key and str(session.get("banner_shown_session_id") or "") == session_key)
    startup_banner_text = "" if banner_already_shown else str(context.get("startup_banner_text") or "")
    startup_banner_render_payload = context.get("startup_banner_render_payload") if isinstance(context.get("startup_banner_render_payload"), dict) else {}
    carryover_gaps = []
    for state in (active, recent):
        if isinstance(state, dict) and isinstance(state.get("contract_gaps"), list):
            carryover_gaps.extend([gap for gap in state.get("contract_gaps", []) if isinstance(gap, dict)])
    carryover_gaps = carryover_gaps[:8]
    discarded_hypotheses = _resume_discarded_hypotheses(active, recent, full=full, brief=False)
    strategy_hint = _resume_strategy_hint(strategy, full=full)
    loaded_context = build_loaded_context_metadata(
        repo_root,
        request_text=request,
        task_type=task_type,
        area_id=str(strategy.get("area_id") or first_action.get("path") or ""),
        continuity_context=context,
        capsule={
            "entry_points": entry_points,
            "repo_map": repo_map,
        },
        selected_strategy=strategy,
        repo_map_items=repo_map.get("primary", []) + repo_map.get("secondary", []) if isinstance(repo_map, dict) else [],
        first_action_path=str(first_action.get("path") or ""),
        full=full,
    )
    continuity_view_status = _resume_continuity_view_status(repo_root)
    quality_context = {
        **context,
        "loaded_context": loaded_context,
        "execution_contract": execution_contract,
        "runner_contract": runner_contract,
        "guard_triggers": guard_triggers,
        "task_state": task_state,
        "carryover_gaps": carryover_gaps,
        "structural_context": structural_context,
        "continuity_view": continuity_view_status,
        "capsule": {"validated": validated},
    }
    from .quality import build_continuity_quality_report

    continuity_quality = build_continuity_quality_report(
        repo_root,
        request_text=request,
        task_type=task_type,
        context=quality_context,
    )
    lifecycle_status = build_lifecycle_status(repo_root, request_text=request, session_id=session_key)
    lifecycle_warnings = [
        str(item.get("summary") or item.get("code") or "").strip()
        for item in lifecycle_status.get("warnings", [])
        if isinstance(item, dict) and str(item.get("summary") or item.get("code") or "").strip()
    ]
    resolved_preferences = resolve_effective_preferences(repo_root)
    effective_preferences = resolved_preferences.get("effective_preferences") if isinstance(resolved_preferences.get("effective_preferences"), dict) else {}
    communication_policy = effective_preferences.get("communication") if isinstance(effective_preferences.get("communication"), dict) else {}
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "public_json_contract": PUBLIC_RESUME_JSON_CONTRACT,
        "generated_at": _now_iso(),
        "mode": "agent_brief",
        "repo": repo_root.as_posix(),
        "request": request,
        "agent_id": str(agent_id or ""),
        "adapter_id": str(adapter_id or agent_id or ""),
        "agent_identity": {
            "agent_id": str(agent_id or ""),
            "adapter_id": str(adapter_id or agent_id or ""),
            "agent_label": str(session.get("agent_label") or ""),
            "session_id": str(session.get("session_id") or ""),
        },
        "startup_banner_text": startup_banner_text,
        "startup_banner_render_payload": startup_banner_render_payload,
        "startup_banner_policy": {
            "source": "resume",
            "show_in_first_user_visible_response": bool(startup_banner_text.strip()),
            "already_shown": banner_already_shown,
            "render_payload_field": "startup_banner_render_payload",
            "data_source": "load_continuity_context",
            "does_not_replace_prepare_execution": True,
            "instruction": "Render this startup banner in the current user language at the top of the first substantive user-visible response. Prefer startup_banner_render_payload when available and use startup_banner_text only as fallback. Preserve exact facts, paths, commands, flags, package names, test names, code identifiers, and link targets. Do not satisfy this requirement only with a transient progress/status message that will be omitted from the final task response; if unsure, preserve the banner at the top of the final response.",
        },
        "communication_policy": communication_policy,
        "runtime_text_policy": {
            "communication": communication_policy,
            "sources": resolved_preferences.get("sources") if isinstance(resolved_preferences.get("sources"), dict) else {},
            "applies_to_agent_communication": True,
            "does_not_modify_startup_banner": True,
            "does_not_modify_agent_summary": True,
        },
        "startup_guard": _resume_startup_guard(),
        "continuity_match": continuity_match,
        "structural_context": structural_context,
        "structural_entry_points": structural_entry_points,
        "execution_contract": execution_contract,
        "runner_contract": runner_contract,
        "guard_triggers": guard_triggers,
        "contract_checks": _build_contract_checks(execution_contract),
        "previous_contract_result": previous_contract_result,
        "budget": {"target_tokens": 1200, "estimated_tokens": 0, "chars": 0},
        "task_state": task_state,
        "carryover_gaps": carryover_gaps,
        "strongest_carryover_gap": (active.get("strongest_contract_gap") if isinstance(active.get("strongest_contract_gap"), dict) and active.get("strongest_contract_gap") else recent.get("strongest_contract_gap") if isinstance(recent.get("strongest_contract_gap"), dict) else {}),
        "discarded_hypotheses": discarded_hypotheses,
        "strategy_hint": strategy_hint,
        "capsule": {
            "current_request": request,
            "first_action": first_action,
            "resuming": resuming,
            "last_progress": last_progress,
            "next_action": next_action,
            "entry_points": entry_points,
            "fallback_entry_points": fallback_entry_points,
            "repo_map": repo_map,
            "reported": _clean_string_list(handoff.get("completed"), limit=3),
            "observed_tests": _clean_string_list(handoff.get("tests_observed"), limit=3),
            "validated": validated,
            "failures": _clean_string_list(failures, limit=8 if full else 3),
            "decisions": _clean_string_list(decisions, limit=8 if full else 3),
            "strategy": _resume_strategy_text(strategy),
            "avoid": avoid,
        },
        "sources": sources,
        "continuity_view": continuity_view_status,
        "continuity_quality": continuity_quality,
        "lifecycle_status": lifecycle_status,
        "lifecycle_gaps": [
            {
                "code": str(item.get("code") or ""),
                "severity": str(item.get("severity") or "warning"),
                "summary": str(item.get("summary") or ""),
                "suggested_next_action": str(item.get("suggested_next_action") or ""),
            }
            for item in lifecycle_status.get("warnings", [])
            if isinstance(item, dict)
        ][:5],
        "written_files": {
            "markdown": RESUME_CAPSULE_MARKDOWN_PATH.as_posix(),
            "json": RESUME_CAPSULE_JSON_PATH.as_posix(),
        },
        "loaded_context": loaded_context,
        "warnings": _clean_string_list(list(context.get("warnings", []) or []) + entry_warnings + lifecycle_warnings, limit=12),
    }
    max_chars = 12000 if full else 6000
    contract_ref = persist_resume_contract(repo_root, payload, session_id=session_key, agent_id=str(session.get("agent_id") or ""))
    if contract_ref:
        payload["contract_ref"] = contract_ref
    if brief:
        payload = _compact_brief_resume_payload(payload)
    markdown, payload = _resume_with_budget(payload, full=full, max_chars=max_chars)
    payload["budget"] = {
        "target_tokens": 2400 if full else 1200,
        "estimated_tokens": max(1, len(markdown) // 4),
        "chars": len(markdown),
    }
    json_path = repo_root / RESUME_CAPSULE_JSON_PATH
    markdown_path = repo_root / RESUME_CAPSULE_MARKDOWN_PATH
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.write_text(markdown, encoding="utf-8")
    write_json(json_path, payload)
    return payload


def render_resume_capsule(payload: dict[str, Any], *, full: bool = False) -> str:
    return _render_resume_capsule_markdown(payload, full=full)
