"""Small assistant surface shared by the CLI and team MCP profile."""

import json
import sqlite3
import sys
from pathlib import Path

from . import workspace
from .activity import MODES, record, report, settings
from .automatic import recent
from .setup import setup, visibility
from .team import board, branch_id, local_snapshot, execute, paths_for
from .team_hooks import CONFIG, configured
from .transfer import clean, normalized_goal, perform

TOOL = {
    "description": "Discover unfinished tasks without an ID by sender, goal words or files. Ask before choosing ambiguous matches. Review observed edits separately. Use overview for linked worktrees, recall with files for reusable findings. Only share a non-sensitive note with task_id, agent_id and supporting files on user request. Get local activity counts, inspect setup or change visibility only on user request.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["action"],
        "properties": {
            "action": {
                "enum": [
                    "discover",
                    "overview",
                    "share",
                    "recall",
                    "activity",
                    "visibility",
                    "diagnose",
                ]
            },
            "agent_id": {"type": "string"},
            "task_id": {"type": "string"},
            "note": {"type": "string", "maxLength": 360},
            "sender": {"type": "string"},
            "query": {"type": "string"},
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 16,
            },
            "days": {"type": "integer", "minimum": 1, "maximum": 90},
            "mode": {"enum": list(MODES)},
        },
    },
}


def candidates(repo):
    branch = branch_id(repo)
    for row in workspace.transfers(repo, branch):
        yield "transfer", row, row["agent"], list(row["snapshot"]["files"])
    with board(repo) as db:
        for (raw,) in db.execute("SELECT data FROM jobs WHERE state!='done'"):
            row = json.loads(raw)
            if row["state"] == "active" and (
                row.get("worktree") != str(repo) or row.get("branch") != branch
            ):
                continue
            snap = row.get("snapshot", {})
            if row["state"] == "queued" and not local_snapshot(repo, branch, snap):
                continue
            yield "team", row, row.get("author"), row["files"]


def discover(repo, sender=None, query=None, files=None):
    if sender is not None:
        sender = clean(sender, 64, True).casefold()
    words = (
        set(normalized_goal(clean(query, 240, True)).split())
        if query is not None
        else set()
    )
    if files is not None:
        files = paths_for(repo, files)
    matches = []
    for kind, row, author, paths in candidates(repo):
        if sender and (author or "").casefold() != sender:
            continue
        if files and not set(files).intersection(paths):
            continue
        if not words.issubset(set(normalized_goal(row["goal"]).split())):
            continue
        matches.append(
            {
                "kind": kind,
                "id": row["id"],
                "goal": row["goal"],
                "sender": author,
                "revision": row["revision"],
            }
        )
        if len(matches) == 11:
            break
    result = {"visibility": settings(repo).get("visibility", "smart")}
    if len(matches) == 1:
        hit = matches[0]
        if hit["kind"] == "team":
            task = execute(repo, "status", task_id=hit["id"])
        else:
            task = perform(repo, "resume", task_id=hit["id"])
        review = any(
            task.get(k)
            for k in (
                "inferred",
                "recovery",
                "review_required",
                "review_interruption",
                "unreviewed_edits",
            )
        )
        result.update(
            kind=hit["kind"],
            task=task,
            outcome="review_required" if review else "found",
        )
    else:
        result.update(
            outcome="ambiguous" if matches else "none",
            candidates=matches[:10],
            more=len(matches) > 10,
        )
    if not words:
        result["observations"] = recent(repo, sender, files)
        if not matches and result["observations"]:
            result["outcome"] = "partial"
            result["instruction"] = (
                "Review the diff and current reservations. No confirmed task, intent or test result."
            )
    if files:
        result.update(workspace.recall(repo, files=files))
    if matches:
        record(repo, "discovery_" + result["outcome"])
    return result


def diagnose(repo):
    config = settings(repo)
    counts = report(repo)["counts"] if config else {}
    return {
        "visibility": config.get("visibility"),
        "hooks_on_disk": {
            c: configured(repo, c, require_end=True) for c in config.get("clients", [])
        },
        "starts_last_30_days": {
            c: counts.get("hook_start_" + c, 0) for c in config.get("clients", [])
        },
        "runtime": "Check activity for observed hook events. Trust and permissions are controlled by each client.",
    }


def call(repo, opts):
    repo = Path(repo).resolve()
    opts = dict(opts)
    action = opts.pop("action", None)
    try:
        if action in ("overview", "share", "recall"):
            if set(opts) - {"task_id", "agent_id", "note", "files"}:
                return {"error": "Invalid finding arguments"}
            return getattr(workspace, action)(repo, **opts)
        if action == "activity":
            return report(repo, **opts)
        if action == "visibility":
            return visibility(repo, **opts)
        if action == "discover":
            return discover(repo, **opts)
        if action == "diagnose" and not opts:
            return diagnose(repo)
        return {"error": "Invalid assistant action"}
    except (
        ValueError,
        TypeError,
        RuntimeError,
        OSError,
        sqlite3.Error,
        OverflowError,
    ) as exc:
        return {"error": str(exc)}


def dispatch(args):
    opts = vars(args).copy()
    opts.pop("func")
    repo = Path(opts.pop("repo")).resolve()
    action = opts.pop("command")
    if action in ("setup", "release-session", "forget"):
        try:
            if action == "forget":
                with board(repo) as db:
                    result = {
                        "removed": db.execute(
                            "DELETE FROM findings WHERE id=?", (opts["finding_id"],)
                        ).rowcount
                    }
            elif action == "release-session":
                result = workspace.release_stopped(repo, **opts)
            else:
                result = setup(repo, **opts)
        except (ValueError, TypeError, RuntimeError, OSError, sqlite3.Error) as exc:
            result = {"error": str(exc)}
    else:
        result = call(repo, dict(action=action, **opts))
    print(
        json.dumps(result, ensure_ascii=False),
        file=sys.stderr if "error" in result else sys.stdout,
    )
    return 2 if "error" in result else 0


def register(sub):
    def command(name, help_text):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--repo", default=".")
        parser.set_defaults(func=dispatch)
        return parser

    p = command("setup", "Configure a trusted Git checkout for local clients")
    p.add_argument("--client", dest="clients", action="append", choices=CONFIG)
    p.add_argument("--visibility", dest="mode", choices=MODES)
    p.add_argument(
        "--shared",
        action="store_true",
        help="Allow edits to existing settings and leave integrations visible to Git",
    )
    p.add_argument("--no-mcp", action="store_true")
    p.add_argument(
        "--remove",
        action="store_true",
        help="Remove all setup integrations, keep private data",
    )
    command("visibility", "Set local notice policy").add_argument("mode", choices=MODES)
    command("activity", "Read local event counts").add_argument(
        "--days", type=int, default=30
    )
    command("diagnose", "Check client hook entries on disk")
    p = command("discover", "Find open work and unverified edit observations")
    p.add_argument("--sender")
    p.add_argument("--query")
    p.add_argument("--file", action="append", dest="files")

    command("overview", "Show open team tasks and recent sessions across worktrees")
    p = command("share", "Publish a non-sensitive finding to linked worktrees")
    p.add_argument("--task-id", required=True)
    p.add_argument("--agent-id", required=True)
    p.add_argument("--note", required=True)
    p.add_argument("--file", action="append", dest="files", required=True)
    p = command("recall", "Check findings against local inputs")
    p.add_argument("--file", action="append", dest="files", required=True)
    command("forget", "Delete one shared finding").add_argument("finding_id", type=int)
    p = command(
        "release-session", "Release automatic reservations after stopping a session"
    )
    p.add_argument("session")
    p.add_argument("--reviewed", action="store_true", required=True)
