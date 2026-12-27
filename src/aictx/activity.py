"""Private per-checkout counters. Never store commands, prompts, goals or paths."""

import json
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

MODES = ("silent", "smart", "verbose")
DAYS = 90


def local(repo, name):
    path = Path(repo).resolve() / ".aictx" / name
    if path.resolve() != path:
        raise ValueError("Linked AICTX settings or state")
    return path


def settings(repo):
    path = local(repo, "assistant.json")
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if (
        not isinstance(data, dict)
        or data.get("visibility") not in MODES
        or not isinstance(data.get("clients"), list)
        or any(c not in ("codex", "claude", "copilot") for c in data["clients"])
    ):
        raise ValueError("Invalid assistant settings. Inspect .aictx/assistant.json")
    return data


@contextmanager
def journal(repo):
    path = local(repo, "activity.sqlite3")
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS activity(at INTEGER,kind TEXT,n INTEGER)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON activity(at)")
        yield db


def record(repo, kind, n=1):
    if not n:
        return
    try:
        if not (Path(repo) / ".aictx/assistant.json").is_file() or not settings(repo):
            return
        now = int(time.time())
        with journal(repo) as db:
            db.execute("DELETE FROM activity WHERE at < ?", (now - DAYS * 86400,))
            db.execute("INSERT INTO activity VALUES(?,?,?)", (now, kind, n))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        # A failed log must never turn a committed revision into a failed write.
        print(f"AICTX activity unavailable: {exc}", file=sys.stderr)


def report(repo, days=30):
    if type(days) is not int or not 1 <= days <= DAYS:
        raise ValueError("Choose 1 to 90 days")
    config = settings(repo)
    if not config:
        raise ValueError("Run aictx setup to enable local activity")
    now = int(time.time())
    with journal(repo) as db:
        totals = dict(
            db.execute(
                "SELECT kind,SUM(n) FROM activity WHERE at BETWEEN ? AND ? GROUP BY kind ORDER BY kind",
                (now - days * 86400, now),
            )
        )
        last = [
            {"at": t, "event": k, "count": n}
            for t, k, n in db.execute(
                "SELECT at,kind,n FROM activity WHERE at BETWEEN ? AND ? ORDER BY at DESC,rowid DESC LIMIT 10",
                (now - days * 86400, now),
            )
        ]
    return {
        "days": days,
        "scope": "checkout",
        "visibility": config["visibility"],
        "counts": totals,
        "recent": last,
    }


def notice(repo, result, event, *, essential=False, detail=False):
    """Add presentation advice to structured replies, never alter hook permissions."""
    if not (Path(repo) / ".aictx/assistant.json").is_file():
        return
    try:
        mode = settings(repo)["visibility"]
    except (ValueError, RuntimeError, OSError):
        return
    if essential or mode == "verbose" or (mode == "smart" and not detail):
        result["notice"] = {
            "event": event,
            "priority": "warning" if essential else "info",
            "instruction": "Summarize once in the user's language.",
        }
