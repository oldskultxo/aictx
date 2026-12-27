"""AICTX command-line entry point."""

import argparse
import json
from pathlib import Path

from . import __version__, decisions_cli, team_cli, transfer_cli
from .mcp import server
from .scaffold import init_transfer_scaffold


def initialize(args):
    try:
        created = init_transfer_scaffold(Path(args.repo).resolve())
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps({"created": created}))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="aictx")
    parser.add_argument("--version", action="version", version=f"aictx {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Initialize private transfers in this checkout")
    init.add_argument("--repo", default=".")
    init.set_defaults(func=initialize)
    for module in (decisions_cli, transfer_cli, team_cli, server):
        module.register(sub)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)
