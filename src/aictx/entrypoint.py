"""AICTX command-line entry point."""

import json
import sys
from pathlib import Path

from . import __version__
from .scaffold import init_transfer_scaffold


def initialize(args):
    try:
        repo = Path(args.repo).resolve()
        if (repo / ".git").exists():
            from . import exclusions
            from .setup import write

            with exclusions.locked(repo) as ignore:
                exclusions.tracked(repo, set())
                data = ignore.read_bytes() if ignore.exists() else b""
                if b"/.aictx/" not in data.splitlines():
                    write(ignore, exclusions.private_rule(data))
                created = init_transfer_scaffold(repo, update_gitignore=False)
                exclusions.verify(repo, set())
        else:
            created = init_transfer_scaffold(repo)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps({"created": created}))
    return 0


def build_parser():
    import argparse

    from . import assist, decisions_cli, team_cli, transfer_cli
    from .mcp import server

    parser = argparse.ArgumentParser(prog="aictx")
    parser.add_argument("--version", action="version", version=f"aictx {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Initialize private transfers in this checkout")
    init.add_argument("--repo", default=".")
    init.set_defaults(func=initialize)
    for module in (assist, decisions_cli, transfer_cli, team_cli, server):
        module.register(sub)
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    # Native hooks start a new process per event. Skip unrelated parsers here.
    if len(argv) == 4 and argv[:2] == ["team", "hook"]:
        from .team_hooks import CONFIG, EVENTS, hook

        if argv[2] in CONFIG and argv[3] in EVENTS.values():
            result = hook(argv[2], argv[3])
            if result is not None:
                print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            return 0
    args = build_parser().parse_args(argv)
    return args.func(args)
