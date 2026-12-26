"""Small JSON interface shared with agent integrations."""

import json
import sqlite3
import sys
from pathlib import Path

from .transfer import FIELDS, perform, run_check


def register(sub):
    root = sub.add_parser("transfer", help="Hand off one task across agents")
    actions = root.add_subparsers(dest="action", required=True)
    for name in ("list", "start", "resume", "history", "checkpoint", "check", "finish"):
        p = actions.add_parser(name)
        p.set_defaults(func=dispatch)
        p.add_argument("--repo", default=".")
        if name == "list":
            p.add_argument("--offset", type=int, default=0)
            continue
        p.add_argument("task_id")
        if name == "history":
            p.add_argument("--revision", type=int)
            continue
        if name == "resume":
            p.add_argument("--full", action="store_true")
            continue
        p.add_argument("--agent-id", default="unknown")
        if name == "start":
            p.add_argument("--goal", required=True)
            p.add_argument("--depends-on", action="append")
        else:
            p.add_argument("--revision", type=int, required=True)
        if name == "check":
            p.add_argument("--label", required=True)
            p.add_argument("argv", nargs="*")
            continue
        p.add_argument("--file", dest="files", action="append")
        if name == "finish":
            p.add_argument("--status", choices=["success", "failure"], required=True)
        elif name == "checkpoint":
            p.add_argument("--status", choices=["active", "blocked", "paused"])
        for field in FIELDS:
            p.add_argument(
                "--" + field.replace("_", "-"),
                required=name == "finish" and field == "summary",
            )


def dispatch(args):
    opts = vars(args).copy()
    repo = Path(opts.pop("repo")).resolve()
    for k in ("func", "banner", "no_banner", "command"):
        opts.pop(k, None)
    try:
        if args.action == "check":
            data = run_check(
                repo, args.task_id, args.revision, args.agent_id, args.label, args.argv
            )
        else:
            data = perform(repo, **opts)
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return data.get("exit_code", 0)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
