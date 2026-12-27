"""Local team commands and a single opt-in MCP tool."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from .team import execute
from .team_hooks import CONFIG, EVENTS, configure, configured, hook
from .transfer import FIELDS

ACTIONS = ("add", "claim", "checkpoint", "handoff", "finish", "history", "status")
ARGS = {
    "action": {"enum": list(ACTIONS)},
    "revision": {"type": "integer", "minimum": 1},
    "files": {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "maxItems": 16,
    },
    "session": {"type": "string"},
    "reviewed": {"type": "boolean"},
    **{k: {"type": "string"} for k in ("task_id", "agent_id", "goal", "to", *FIELDS)},
}
TOOL = {
    "description": "Local team queue. Add task_id, goal and files. Claim next or by ID. Include session from the startup hook to bind edits. Status reads latest revision. Checkpoint, handoff (to, summary) or finish (summary) with owner agent_id and revision. Review drift manually.",
    "inputSchema": {
        "type": "object",
        "properties": ARGS,
        "required": ["action"],
        "additionalProperties": False,
    },
}


def call(repo, opts, agent):
    if set(opts) - ARGS.keys() or opts.get("action") not in ACTIONS:
        return {"error": "Invalid team request"}
    opts = dict(opts)
    bound = os.getenv("AICTX_TEAM_AGENT") or agent
    if bound and opts.get("agent_id", bound) != bound:
        return {"error": "Different configured agent"}
    opts.setdefault("agent_id", bound)
    try:
        return execute(repo, **opts)
    except (
        ValueError,
        TypeError,
        RuntimeError,
        OSError,
        OverflowError,
        sqlite3.Error,
    ) as exc:
        return {"error": str(exc)}


def dispatch(args):
    opts = vars(args).copy()
    for k in ("func", "command", "banner", "no_banner"):
        opts.pop(k, None)
    repo = Path(opts.pop("repo", ".")).resolve()
    action = opts.pop("action")
    try:
        if action == "hook":
            result = hook(args.client, args.phase)
        elif action == "hooks":
            result = configure(repo, args.client, args.remove)
        elif action == "run":
            actor = args.agent_id or args.client
            if not shutil.which(args.client) or not shutil.which("aictx"):
                raise ValueError(f"Both {args.client} and aictx must be on PATH")
            if not configured(repo, args.client):
                raise ValueError(f"Install hooks first: aictx team hooks {args.client}")
            if args.attach:
                if not args.task_id:
                    raise ValueError("Supply --task-id to attach")
                job = execute(repo, "status", task_id=args.task_id)
                execute(
                    repo,
                    "before",
                    task_id=args.task_id,
                    agent_id=actor,
                    files=job["files"],
                )
            else:
                job = execute(repo, "claim", task_id=args.task_id, agent_id=actor)
            if "id" not in job:
                raise ValueError("No available task")
            env = dict(
                os.environ,
                AICTX_TEAM_TASK=job["id"],
                AICTX_TEAM_AGENT=actor,
                AICTX_TEAM_CLIENT=args.client,
                AICTX_TEAM_ROOT=str(repo),
            )
            env.pop("AICTX_TASK_ID", None)
            print(json.dumps(job, ensure_ascii=False), file=sys.stderr, flush=True)
            return subprocess.run(
                [args.client, *args.argv], cwd=repo, env=env, check=False
            ).returncode
        else:
            opts = {k: v for k, v in opts.items() if v is not None}
            if os.getenv("AICTX_TEAM_AGENT"):
                if (
                    opts.setdefault("agent_id", os.environ["AICTX_TEAM_AGENT"])
                    != os.environ["AICTX_TEAM_AGENT"]
                ):
                    raise ValueError("Different configured agent")
                if action not in {"add", "claim"} and os.getenv("AICTX_TEAM_TASK"):
                    opts.setdefault("task_id", os.environ["AICTX_TEAM_TASK"])
            if action == "add" and opts.get("from_transfer"):
                from .transfer import perform

                task = perform(repo, "resume", task_id=opts.pop("from_transfer"))
                if any(
                    k in task for k in ("inferred", "recovery", "omitted")
                ) or not task.get("files"):
                    raise ValueError(
                        "Review and checkpoint a current, scoped transfer first"
                    )
                if set(opts).intersection({"goal", "files", *FIELDS}):
                    raise ValueError("Do not override imported transfer data")
                opts.update(goal=task["goal"], files=task["files"], **task["reported"])
            result = execute(repo, action, **opts)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except (ValueError, TypeError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


def register(sub):
    root = sub.add_parser(
        "team", help="Coordinate local coding agents across Git worktrees"
    )
    actions = root.add_subparsers(dest="action", required=True)
    for name in (*ACTIONS, "hooks", "hook", "run"):
        p = actions.add_parser(name)
        p.set_defaults(func=dispatch)
        if name == "hook":
            p.add_argument("client", choices=CONFIG)
            p.add_argument("phase", choices=EVENTS.values())
            continue
        p.add_argument("--repo", default=".")
        if name == "hooks":
            p.add_argument("client", choices=CONFIG)
            p.add_argument("--remove", action="store_true")
            continue
        if name == "run":
            p.add_argument("--agent-id")
            p.add_argument("--task-id")
            p.add_argument("--attach", action="store_true")
            p.add_argument("client", choices=CONFIG)
            p.add_argument("argv", nargs=argparse.REMAINDER)
            continue
        p.add_argument("task_id", nargs=None if name == "add" else "?")
        if name not in ("status", "history"):
            p.add_argument("--agent-id")
        if name == "add":
            p.add_argument("--file", action="append", dest="files")
            p.add_argument("--goal")
            p.add_argument("--from-transfer")
        if name in ("handoff", "add"):
            p.add_argument("--to", required=name == "handoff")
        if name == "claim":
            p.add_argument("--session")
            p.add_argument("--reviewed", action="store_true")
        if name not in ("add", "status"):
            p.add_argument(
                "--revision",
                type=int,
                required=name in ("checkpoint", "handoff", "finish"),
            )
        if name in ("add", "checkpoint", "handoff", "finish"):
            for field in FIELDS:
                p.add_argument(
                    "--" + field.replace("_", "-"),
                    required=field == "summary" and name in ("handoff", "finish"),
                )
