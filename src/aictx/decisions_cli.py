"""Portable decisions with explicit review scope and regression tests.

No init, local database, shell interpolation or repository-defined executable.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .transfer import clean, identifier

DIRECTORY = ".aictx-decisions"


def checked_path(repo, value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 512
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("Invalid path")
    path = Path(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or not path.parts
        or ".." in path.parts
        or path.parts[0] in {DIRECTORY, ".aictx", ".git"}
        or "\\" in value
        or (repo / path).resolve() != repo / path
        or not (repo / path).is_file()
    ):
        raise ValueError(f"Expected an existing ordinary project file: {value}")
    return value


def validate(repo, card):
    if not isinstance(card, dict) or set(card) != {"why", "files", "tests"}:
        raise ValueError("Expected why, files and tests")
    why = clean(card["why"], 500, True)
    result = {"why": why}
    for key in ("files", "tests"):
        values = card[key]
        if not isinstance(values, list) or not 1 <= len(values) <= 32:
            raise ValueError(f"Expected 1-32 {key}")
        result[key] = sorted({checked_path(repo, v) for v in values})
    return result


def directory(repo):
    base = repo / DIRECTORY
    if base.is_symlink() or base.exists() and not base.is_dir():
        raise ValueError("Invalid decision directory")
    return base


def add(repo, key, why, files, tests, *, include_imports=False):
    import tempfile

    key = identifier(key)
    card = validate(repo, {"why": why, "files": files, "tests": tests})
    if include_imports:
        from .scope import discover
        from .transfer import fingerprint

        roots = {k: fingerprint(repo, k) for k in card["files"]}
        paths, gaps = discover(repo, roots, fingerprint, exhaustive=True)
        if gaps:
            raise ValueError(f"Declare inputs explicitly. Discovery incomplete: {gaps}")
        card = validate(repo, {**card, "files": list(paths)})
    base = directory(repo)
    base.mkdir(exist_ok=True)
    target = base / (key + ".json")
    # Publish a complete record without clobbering a concurrent writer.
    with tempfile.NamedTemporaryFile(
        dir=base, mode="w", encoding="utf-8", delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(card, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.close()
            os.link(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return {"created": target.relative_to(repo).as_posix()}


def load_cards(repo):
    base = directory(repo)
    cards = {}
    if not base.exists():
        return cards
    for path in sorted(p for p in base.iterdir() if p.name.endswith(".json")):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000:
            raise ValueError(f"Invalid record: {path.name}")
        cards[identifier(path.stem)] = validate(repo, json.loads(path.read_bytes()))
    return cards


def changes(repo, base):
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-C", str(repo), *args],
            stderr=subprocess.PIPE,
            timeout=15,
        )

    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("Use the Git repository root")
    revision = (
        git("rev-parse", "--verify", "--end-of-options", base + "^{commit}")
        .decode()
        .strip()
    )
    tracked = git(
        "diff",
        "--name-only",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "-z",
        revision,
        "--",
    )
    new = git("ls-files", "--others", "--exclude-standard", "-z")
    paths = {os.fsdecode(p) for p in (tracked + new).split(b"\0") if p}
    for path in paths:
        if (
            path.startswith(DIRECTORY + "/")
            and path.endswith(".json")
            and not (repo / path).is_file()
        ):
            raise ValueError(
                f"Removed decision needs explicit review: {path}. After review use --all."
            )
    return paths


def select(cards, paths):
    result = []
    for key, card in cards.items():
        matches = paths.intersection(
            card["files"] + card["tests"] + [f"{DIRECTORY}/{key}.json"]
        )
        if matches:
            result.append(
                {
                    "id": key,
                    "why": card["why"],
                    "matches": sorted(matches),
                    "tests": card["tests"],
                }
            )
    return result


def inspect(repo, files=None, base=None, runner=None):
    cards = load_cards(repo)
    if files:
        paths = {checked_path(repo, f) for f in files}
    elif base is not None:
        paths = changes(repo, base)
    else:
        paths = {p for card in cards.values() for p in card["files"]}
    affected = select(cards, paths)
    from .activity import record

    record(repo, "decision_matches", len(affected))
    if runner is None:
        return affected, 0
    if not runner:
        raise ValueError("Supply the runner and its arguments after --run")
    tests = sorted({path for item in affected for path in item["tests"]})
    if not tests:
        return {"ran": False, "tests": []}, 0
    proc = subprocess.run(
        [*runner, *("./" + p for p in tests)], cwd=repo, stdout=sys.stderr, check=False
    )
    record(repo, "test_paths_submitted", len(tests))
    return {
        "ran": True,
        "tests": tests,
        "exit_code": proc.returncode,
        "decisions": [i["id"] for i in affected],
    }, int(proc.returncode != 0)


def dispatch(args):
    repo = Path(args.repo).resolve()
    try:
        if args.operation == "add":
            result, code = (
                add(
                    repo,
                    args.id,
                    args.why,
                    args.file,
                    args.test,
                    include_imports=args.include_imports,
                ),
                0,
            )
        elif args.operation == "show":
            result, code = inspect(repo, files=args.file)
        else:
            result, code = inspect(
                repo, base=None if args.all else args.base, runner=args.run
            )
        if result:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return code
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


def register(sub):
    root = sub.add_parser(
        "decision", help="Link project decisions to files and regression tests"
    )
    actions = root.add_subparsers(dest="operation", required=True)
    for name in ("add", "show", "check"):
        parser = actions.add_parser(name)
        parser.add_argument("--repo", default=".")
        parser.set_defaults(func=dispatch)
        if name == "add":
            parser.add_argument("id")
            parser.add_argument("--why", required=True)
            parser.add_argument(
                "--include-imports",
                action="store_true",
                help="Save discovered inputs as explicit paths for review",
            )
            parser.add_argument("--test", action="append", required=True)
        if name in {"show", "add"}:
            parser.add_argument("--file", action="append", required=name == "add")
        if name == "check":
            group = parser.add_mutually_exclusive_group()
            group.add_argument("--base", default="HEAD")
            group.add_argument("--all", action="store_true")
            parser.add_argument(
                "--run",
                nargs=argparse.REMAINDER,
                help="Caller-supplied test runner. Selected file paths are appended.",
            )
